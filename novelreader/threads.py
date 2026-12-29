"""后台线程（搜索 / 下载 / 探测 / 更新检查）与断点扫描等配套函数。"""

import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from PySide6.QtCore import QThread, Signal
from concurrent.futures import ThreadPoolExecutor, as_completed
from . import net, update
from .book import find_txt_chapters
from .book_update import (append_chapters_text, pick_search_hit, plan_new_chapters,
                          read_header_chapter_count)
from .net import RateLimitError, SourceError, check_for_update, is_access_denied
from .settings import SETTINGS
from .sources import BOOK_SOURCES, enabled_sources, get_source
from .sources.toccheck import summarize_report
from .toc_cache import cached_toc
from .utils import _load_shelf_cache, _save_shelf_cache, book_meta_path, cached_cover_png, load_book_meta, parse_book_info, safe_key, save_book_meta, scan_shelf_files

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
_orphan_threads = []

def _orphan_qthread(thread, timeout_ms=1500):
    """安全收尾一个 QThread：先等它自己结束，超时就脱离父对象转孤儿。

    Qt 在 QThread 仍在 run() 时销毁对象会直接 abort 整个进程，所以绝不能在
    wait() 超时后随窗口一起析构；这里断开信号、setParent(None)，并用全局列表
    保活到 finished，避免“关闭下载窗口把程序带走”。
    """
    if thread is None:
        return True
    try:
        thread.disconnect()  # 断开 progress/done 等所有信号，避免回调已销毁的窗口
    except Exception:
        pass
    try:
        if thread.wait(max(0, int(timeout_ms))):
            return True
    except Exception:
        pass
    try:
        thread.setParent(None)
    except Exception:
        pass
    if thread not in _orphan_threads:
        _orphan_threads.append(thread)
        try:
            thread.finished.connect(
                lambda t=thread: _orphan_threads.remove(t)
                if t in _orphan_threads else None)
        except Exception:
            pass
    return False

class SearchThread(QThread):
    """在后台执行一次网络搜索，避免搜索时整窗卡住。"""

    done = Signal(bool, object, str)
    waiting = Signal(str)  # 限流/退避等待时的提示（“站点限流，约 8 秒后重试…”）

    def __init__(self, source, keyword, page=1, parent=None):
        super().__init__(parent)
        self.source = source
        self.keyword = keyword
        self.page = page

    def run(self):
        prev = net.set_wait_callback(self.waiting.emit)
        try:
            result = self.source.search(self.keyword, self.page)
            self.done.emit(True, result, "")
        except Exception as e:
            self.done.emit(False, None, str(e))
        finally:
            net.set_wait_callback(prev)

AGGREGATE_SEARCH_TIMEOUT = 25  # 聚合搜索：等最慢书源的上限（秒），超时按失败处理

AGGREGATE_KEY = "__all__"  # 书源下拉框里“全部书源（聚合）”的取值

class SearchAllThread(QThread):
    """聚合搜索：并发查所有可用书源，慢慢返回，逐个回报结果和耗时。"""

    one = Signal(str, bool, object, str, float)  # key / 成功 / SearchPage / 错误 / 耗时
    done = Signal()
    waiting = Signal(str, str)  # key / 限流等待提示

    def __init__(self, keyword, sources=None, parent=None):
        super().__init__(parent)
        self.keyword = keyword
        self.sources = list(sources) if sources is not None else enabled_sources()
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def _run_one(self, src):
        start = time.time()
        prev = net.set_wait_callback(
            lambda msg, k=src.key: self.waiting.emit(k, msg))
        try:
            page = src.search(self.keyword, 1)
            return src.key, True, page, "", time.time() - start
        except Exception as e:
            return src.key, False, None, str(e), time.time() - start
        finally:
            net.set_wait_callback(prev)

    def run(self):
        if not self.sources:
            if not self._cancel:
                self.done.emit()
            return
        pending = [s.key for s in self.sources]
        pool = ThreadPoolExecutor(max_workers=min(6, len(self.sources)))
        try:
            futures = [pool.submit(self._run_one, s) for s in self.sources]
            deadline = time.time() + AGGREGATE_SEARCH_TIMEOUT
            iterator = as_completed(futures, timeout=max(0.1, deadline - time.time()))
            try:
                for fut in iterator:
                    if self._cancel:
                        break
                    try:
                        key, ok, page, msg, elapsed = fut.result()
                    except Exception:
                        continue
                    if key in pending:
                        pending.remove(key)
                    self.one.emit(key, ok, page, msg, elapsed)
            except Exception:
                pass  # as_completed 整体超时：剩下没回来的按超时处理
        finally:
            pool.shutdown(wait=False)
        if self._cancel:
            return
        for key in pending:
            self.one.emit(key, False, None,
                          "超时（>%d 秒）" % AGGREGATE_SEARCH_TIMEOUT,
                          float(AGGREGATE_SEARCH_TIMEOUT))
        self.done.emit()

DIAG_KEEP_HTML = 8  # 诊断时最多保留最近几个 HTML 转储文件


def _diag_home(src):
    """诊断用的“首页”：默认 home；搬山人用当前阅读站而不是“回家的路”。"""
    getter = getattr(src, "diag_home", None)
    if callable(getter):
        try:
            url = getter()
            if url:
                return str(url)
        except Exception:
            pass
    return str(getattr(src, "home", "") or "")


def _prune_diag_files(folder, keep=DIAG_KEEP_HTML):
    try:
        files = [os.path.join(folder, n) for n in os.listdir(folder)
                 if n.startswith("source_diag_") and n.endswith(".html")]
    except OSError:
        return
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for path in files[keep:]:
        try:
            os.remove(path)
        except OSError:
            pass


def dump_diag_html(key, captured):
    """把诊断期间抓到的页面存到 logs/source_diag_<书源>_<时间>.html，方便比对站点改版。"""
    from .logs import _log_folder
    folder = _log_folder()
    entries = [(u, t) for u, t in (captured or []) if t]
    if not folder or not entries:
        return ""
    safe_key = re.sub(r"[^A-Za-z0-9_\-]", "_", str(key or "source"))
    path = os.path.join(folder, "source_diag_%s_%s.html"
                        % (safe_key, time.strftime("%Y%m%d_%H%M%S")))
    try:
        with open(path, "w", encoding="utf-8") as f:
            for url, text in entries[-4:]:
                f.write("<!-- %s -->\n" % url)
                f.write(str(text)[:400000])
                f.write("\n\n")
    except OSError:
        return ""
    _prune_diag_files(folder)
    return path


def summarize_diag(steps, dump_path=""):
    """把四步诊断结果压成一句话（写进 source_health）。

    首页打不开不算不可用（搬山人的 home 是“回家的路”这类域名），
    只有搜索/目录/正文任一失败才认为是书源不可用。
    """
    steps = steps or []
    bad = [s for s in steps if not s.get("ok")]
    hard = [s for s in bad if s.get("step") != "首页"]
    if not steps:
        text = "没有结果"
    elif not bad:
        text = "正常（%d 步通过）" % len(steps)
    elif not hard:
        text = "可用（%s 打不开，不影响搜索/目录/正文）" % "、".join(
            s.get("step", "") for s in bad)
    else:
        text = "；".join("%s：%s" % (s.get("step", ""), s.get("msg", "")) for s in hard)
    if dump_path:
        text += "（HTML 已存 logs/%s）" % os.path.basename(dump_path)
    return text[:160]


class SourceDiagThread(QThread):
    """单书源四步诊断：首页 → 搜索 → 目录 → 正文。

    页面结构改版时，光看“搜索失败”不知道哪一环坏了；这里逐步回报，并把
    抓到的 HTML 存到 logs/source_diag_*.html，方便直接比对选择器/正则。
    """

    done = Signal(bool, object, str)  # 可用 / 步骤列表 / HTML 转储路径

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.source = source
        self._cancel = False
        self.search_elapsed = None  # 诊断里“搜索”这一步的耗时（秒），写健康记录用

    def cancel(self):
        self._cancel = True

    def _step(self, steps, name, ok, msg):
        steps.append({"step": name, "ok": bool(ok), "msg": str(msg)})

    def run(self):
        src = self.source
        steps = []
        net.start_capture()
        try:
            ok = self._run_steps(src, steps)
        except Exception as e:  # 诊断本身不该把界面带崩
            self._step(steps, "诊断", False, "诊断过程出错：%s" % str(e)[:120])
            ok = False
        finally:
            captured = net.stop_capture()
        if self._cancel:
            return
        dump = ""
        if not ok:
            dump = dump_diag_html(getattr(src, "key", "source"), captured)
        self.done.emit(bool(ok), steps, dump)

    def _run_steps(self, src, steps):
        keyword = getattr(src, "probe_keyword", "斗破苍穹")
        home = _diag_home(src)
        if home:
            try:
                html = net.http_get(home, source=src, use_cache=False, retries=0)
                if self._cancel:
                    return False
                if len(html or "") >= 100:
                    self._step(steps, "首页", True, "正常（%d KB）" % max(1, len(html) // 1024))
                else:
                    self._step(steps, "首页", False,
                               "返回内容过短（%d 字节），可能是跳转页或验证页" % len(html or ""))
            except Exception as e:
                self._step(steps, "首页", False, str(e)[:140])
        if self._cancel:
            return False

        hit = None
        try:
            start = time.time()
            page = src.search(keyword, 1)
            self.search_elapsed = time.time() - start
            if self._cancel:
                return False
            hits = list(getattr(page, "hits", []) or [])
            if hits:
                hit = hits[0]
                self._step(steps, "搜索", True, "返回 %d 条结果（%s）"
                           % (len(hits), hit.title or ""))
            else:
                self._step(steps, "搜索", True,
                           "能连上，但没有搜到结果（站点可能无此关键词或正在限流）")
        except Exception as e:
            self._step(steps, "搜索", False, str(e)[:140])
            return False
        if hit is None:
            return True  # 搜索通了但没结果：没法继续验证目录/正文

        if getattr(src, "supports_direct_download", False):
            # 整本文件型书源（知轩/奇书/天天）没有目录/章节页：验证书籍页能出下载链接即可
            try:
                info = src.book_info(getattr(hit, "url", "") or "")
                file_url = str(getattr(info, "file_url", "") or "")
                if file_url:
                    self._step(steps, "书籍页", True,
                               "找到整本下载链接（%s）" % os.path.basename(file_url)[:60])
                else:
                    self._step(steps, "书籍页", False, "没有解析到整本下载链接")
                    return False
            except Exception as e:
                self._step(steps, "书籍页", False, str(e)[:140])
                return False
            return not self._cancel

        chapters = []
        try:
            # 诊断要验证“现在站点解析得对不对”，必须绕过目录缓存
            meta, chapters, _cached = cached_toc(
                src, getattr(hit, "url", "") or "", refresh=True)
            if self._cancel:
                return False
            chapters = list(chapters or [])
            report = getattr(meta, "toc_report", None) or {}
            note = summarize_report(report) if report.get("incomplete") else ""
            if chapters:
                self._step(steps, "目录", True, "共 %d 章%s"
                           % (len(chapters), "（%s）" % note if note else ""))
            else:
                self._step(steps, "目录", False, "目录为空（站点结构可能已变化）")
                return False
        except Exception as e:
            self._step(steps, "目录", False, str(e)[:140])
            return False
        if self._cancel:
            return False

        url = getattr(chapters[0], "url", "") or ""
        try:
            text = src.chapter_text(url) or ""
            if self._cancel:
                return False
            body = (text or "").strip()
            if len(body) >= 50:
                self._step(steps, "正文", True, "正常（%d 字）" % len(body))
            else:
                self._step(steps, "正文", False,
                           "正文过短（%d 字），可能是占位/验证页" % len(body))
                return False
        except Exception as e:
            self._step(steps, "正文", False, str(e)[:140])
            return False
        return True

class TocRefreshThread(QThread):
    """网络搜书「刷新目录」：绕过目录缓存重抓一次，并把新目录写回缓存。"""

    done = Signal(bool, str, int, str)  # 成功 / 书名 / 章数 / 说明（失败原因或自检提示）

    def __init__(self, source, book_url, parent=None):
        super().__init__(parent)
        self.source = source
        self.book_url = str(book_url or "")
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            meta, chapters, _from_cache = cached_toc(self.source, self.book_url,
                                                     refresh=True)
        except Exception as e:
            if not self._cancel:
                self.done.emit(False, "", 0, str(e))
            return
        if self._cancel:
            return
        title = str(getattr(meta, "title", "") or "")
        note = ""
        report = getattr(meta, "toc_report", None) or {}
        if report.get("incomplete"):
            note = summarize_report(report)
        self.done.emit(True, title, len(chapters or []), note)

class UpdateCheckThread(QThread):
    """后台查 GitHub 最新 Release，避免检查更新时卡住界面。"""

    done = Signal(bool, object, str)  # 成功 / 更新信息(可为 None) / 错误

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            info = check_for_update()
        except Exception as e:
            if not self._cancel:
                self.done.emit(False, None, str(e))
            return
        if not self._cancel:
            self.done.emit(True, info, "")

class UpdateDownloadThread(QThread):
    """后台下载 Release 更新包（进度按字节回报，可取消；换下载源时回报一句说明）。"""

    progress = Signal(int, int)  # 已下载字节 / 总字节（总字节未知时为 0）
    note = Signal(str)  # 当前下载源说明（官方 / 镜像 xxx）
    done = Signal(bool, str, str)  # 成功 / 本地文件路径 / 错误

    def __init__(self, asset, dest, parent=None):
        super().__init__(parent)
        self.asset = dict(asset or {})
        self.dest = str(dest)
        self._cancel = False
        self.digest_verified = False  # 下载完成且 SHA-256 校验通过才置 True

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            path = update.download_update_asset(
                self.asset, self.dest,
                progress=lambda done, total: self.progress.emit(int(done), int(total)),
                cancel=lambda: self._cancel,
                note=lambda text: self.note.emit(str(text)))
        except Exception as e:
            # 取消时也要回报，界面才能收尾（关进度框、允许下次再下载）
            self.done.emit(False, "", str(e))
            return
        if self._cancel:
            self.done.emit(False, "", "已取消下载更新包")
            return
        self.digest_verified = bool(update.asset_sha256(self.asset))
        self.done.emit(True, path, "")

_source_health_lock = threading.Lock()


def load_source_health():
    """读取各书源上次检测结果：{key: {ok, verified, msg, time, elapsed, fails}}。"""
    try:
        raw = json.loads(SETTINGS.value("source_health", "{}"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_source_health_item(key, ok, message, verified=True, elapsed=None):
    """写入一个书源的检测结果。

    自动巡检 / 手动诊断 / 设置页检测可能同时进行：读-改-写必须串行（否则后写的
    会把别的书源刚更新的记录整条覆盖掉）。落盘走 SETTINGS（内部是临时文件 +
    os.replace 的原子写）。
    verified=False 表示“能连上但没验证到内容”（例如搜索返回 0 条），界面显示为
    黄色警示而不是可用。
    elapsed 是本次试搜耗时（秒，可选）；fails 是连续失败次数（成功即清零），
    界面用它区分“偶尔失败一次”和“连续坏了好几次”。
    """
    with _source_health_lock:
        data = load_source_health()
        prev = data.get(key) if isinstance(data.get(key), dict) else {}
        try:
            fails = int(prev.get("fails", 0) or 0)
        except Exception:
            fails = 0
        item = {"ok": bool(ok), "verified": bool(verified),
                "msg": str(message or "")[:160],
                "time": int(time.time()),
                "fails": 0 if ok else fails + 1}
        if elapsed is not None:
            try:
                item["elapsed"] = round(float(elapsed), 2)
            except Exception:
                pass
        data[key] = item
        try:
            SETTINGS.setValue("source_health", json.dumps(data, ensure_ascii=False))
        except Exception:
            pass
    return data


class SourceProbeAllThread(QThread):
    """设置页“检测全部书源”：逐个试搜一次并回报状态。

    one 的最后一个参数是 verified：True 表示搜到了结果（确实能用），False 表示
    只能连上但没搜到内容（站点限流、关键词无书或页面结构变了都可能），界面按“仅连通”
    警示，不算正常可用。
    """

    progress = Signal(str, int, int)
    timing = Signal(str, float)  # key / 本次试搜耗时（秒），先于 one 发出
    one = Signal(str, bool, str, bool)  # key / 可用 / 说明 / 是否验证到内容
    done = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.keys = [k for k, s in BOOK_SOURCES.items()
                     if getattr(s, "enabled", True)]
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        total = len(self.keys)
        for i, key in enumerate(self.keys):
            if self._cancel:
                return
            self.progress.emit(key, i, total)
            src = get_source(key)
            ok, verified, msg = False, False, ""
            start = time.time()
            try:
                page = src.search(getattr(src, "probe_keyword", "斗破苍穹"), 1)
                if page.hits:
                    ok, verified, msg = True, True, "正常，返回 %d 条结果" % len(page.hits)
                else:
                    ok, verified = True, False
                    msg = "能连上，但没有搜到结果（未验证目录/正文，可能限流或站点无此书）"
            except Exception as e:
                ok, msg = False, "失败：%s" % str(e)[:140]
            if self._cancel:
                return
            self.timing.emit(key, time.time() - start)
            self.one.emit(key, ok, msg, verified)
        if not self._cancel:
            self.done.emit()

class DownloadThread(QThread):
    """按目录顺序抓取整本书，边下边写临时文件，成功后原子替换。

    断点续传：每写完一章就把 next_index 和文件 offset 写进 .resume.json；
    取消/关闭/失败时保留 .part 与清单，下次从下一章继续。
    """

    progress = Signal(int, int, str)
    done = Signal(bool, str)

    rate_limit_retries = 3  # 被站点限流（429）时最多等几次 Retry-After
    chapter_retries = 2  # 其它临时失败（超时/断线/解析失败）最多重试几次
    MAX_CONSECUTIVE_FAILURES = 6  # 连续这么多章失败就说明站点/网络整体不可用，停下保留断点
    RESUME_WRITE_INTERVAL = 2.0  # 秒：断点清单最短写盘间隔（不用每章都重写整个 JSON）
    RESUME_WRITE_EVERY = 5  # 章：没到时间间隔时最多攒这么多章也写一次

    def __init__(self, source, book_url, title, file_path, limit=0, parent=None,
                 author=""):
        super().__init__(parent)
        self.source = source
        self.book_url = book_url
        self.title = title
        self.file_path = file_path
        self.limit = limit
        self.author = author  # 目录页取不到作者时，用搜索结果里的作者兜底
        self._stop = False
        self.failed_chapters = []
        self._missing = []  # 已跳过的章节（写完文件后写进 .missing.json 供补下）

    @staticmethod
    def missing_marker(index, title):
        """文件里缺失章节的占位标记（补下时按这个标记替换回正文）。"""
        return "【缺失#%d：%s】" % (int(index), str(title or "").strip())

    def missing_path(self):
        return self.file_path + ".missing.json"

    def _merge_missing(self, entries):
        """合并缺失清单（同一章只保留最新一条，按章号排序）。"""
        seen = {}
        for m in list(self._missing) + list(entries or []):
            if not isinstance(m, dict):
                continue
            try:
                key = int(m.get("index") or 0)
            except Exception:
                continue
            if key > 0:
                seen[key] = m
        self._missing = [seen[k] for k in sorted(seen)]
        return self._missing

    def _write_missing_sidecar(self, book_title):
        """把缺失章节清单写到 <书>.missing.json；全部补齐后删除清单。"""
        entries = self._merge_missing([])
        path = self.missing_path()
        if not entries:
            self._safe_remove(path)
            return
        payload = {
            "book_url": self.book_url,
            "source_key": getattr(self.source, "key", ""),
            "source_name": getattr(self.source, "name", ""),
            "title": book_title,
            "updated": time.time(),
            "entries": entries,
        }
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            pass

    def cancel(self):
        self._stop = True

    def _wait_seconds(self, seconds):
        """可取消的等待（取消下载时秒停）；返回 False 表示已被取消。"""
        end = time.time() + max(0.0, float(seconds or 0.0))
        while True:
            if self._stop:
                return False
            left = end - time.time()
            if left <= 0:
                return True
            time.sleep(min(0.25, left))

    @staticmethod
    def _is_rate_limited(err):
        if isinstance(err, RateLimitError):
            return True
        return "429" in str(err)

    def _chapter_with_retry(self, executor, chapter, index, total, fut=None):
        """抓一章正文，失败自己重试：限流等 Retry-After，其它错误短退避。

        fut 是预取窗口里已经提交的 future（没有就自己提交）。
        取消下载时返回 None。重试次数用尽会抛出最后一次的异常。
        """
        limited_tries = 0
        normal_tries = 0
        while True:
            if fut is None:
                fut = executor.submit(self.source.chapter_text, chapter.url)
            while not fut.done():
                if self._stop:
                    return None
                time.sleep(0.1)
            if self._stop:
                return None
            try:
                return fut.result()
            except Exception as e:
                fut = None
                if is_access_denied(e):
                    raise  # 403/451：站点明确拒绝，重试只会让封禁更久
                if self._is_rate_limited(e):
                    limited_tries += 1
                    if limited_tries > self.rate_limit_retries:
                        raise
                    wait = min(310.0, max(
                        float(getattr(e, "retry_after", 0.0) or 0.0), 5.0))
                    self.progress.emit(
                        index, total,
                        "第 %d 章被站点限流，等待 %d 秒后重试（%d/%d）…"
                        % (index + 1, int(wait), limited_tries,
                           self.rate_limit_retries))
                else:
                    normal_tries += 1
                    if normal_tries > self.chapter_retries:
                        raise
                    wait = (2.0, 5.0, 10.0)[min(normal_tries - 1, 2)]
                    self.progress.emit(
                        index, total,
                        "第 %d 章下载失败，%d 秒后重试（%d/%d）：%s"
                        % (index + 1, int(wait), normal_tries,
                           self.chapter_retries, str(e)[:80]))
                if not self._wait_seconds(wait):
                    return None

    def _write_resume(self, path, payload):
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception:
            pass

    def run(self):
        tmp_path = self.file_path + ".part"
        resume_path = self.file_path + ".resume.json"
        executor = None
        next_index = 0
        total = 0
        meta = None
        resume_ready = False  # 断点清单是否已建立（之后异常/取消时才会补写）
        try:
            self.progress.emit(0, 0, "正在解析目录…")
            meta, chapters, toc_cached = cached_toc(self.source, self.book_url)
            if toc_cached:
                self.progress.emit(0, 0, "目录来自缓存（共 %d 章），直接开始下载…"
                                   % len(chapters or []))
            toc_note = ""
            report = getattr(meta, "toc_report", None) or {}
            if report.get("incomplete"):
                toc_note = summarize_report(report)
                self.progress.emit(0, 0, "目录自检：%s（仍会继续下载）" % toc_note)
            if self.limit and self.limit > 0:
                chapters = chapters[:self.limit]
            total = len(chapters)
            if total <= 0:
                raise SourceError("目录为空，无法下载")

            book_title = meta.title or self.title or "未命名"
            start_index = 0
            offset = 0
            resume = None
            if os.path.isfile(resume_path) and os.path.isfile(tmp_path):
                try:
                    with open(resume_path, encoding="utf-8") as rf:
                        old_resume = json.load(rf)
                    if (isinstance(old_resume, dict)
                            and old_resume.get("book_url") == self.book_url
                            and int(old_resume.get("limit", 0)) == int(self.limit)
                            and int(old_resume.get("total", 0)) == total):
                        ni = int(old_resume.get("next_index", 0))
                        off = int(old_resume.get("offset", 0))
                        if 0 <= ni <= total and off > 0:
                            start_index = ni
                            offset = off
                            resume = old_resume
                            if isinstance(old_resume.get("missing"), list):
                                self._merge_missing(old_resume.get("missing"))
                except Exception:
                    resume = None

            if resume is None:
                # 没有可用的续传清单：从文件头开始，旧 .part 被覆盖
                effective_offset = 0
                mode = "w"
            else:
                file_size = os.path.getsize(tmp_path)
                if offset <= 0 or offset > file_size:
                    # 清单和 .part 对不上：按新文件处理，重写文件头
                    resume = None
                    start_index = 0
                    offset = 0
                    mode = "w"
                    effective_offset = 0
                else:
                    mode = "r+"
                    effective_offset = offset

            next_index = start_index
            resume_saved_at = time.time()
            resume_pending = 0

            def resume_payload():
                return {
                    "book_url": self.book_url, "limit": int(self.limit),
                    "total": total, "next_index": next_index,
                    "offset": offset, "title": book_title,
                    "source_key": getattr(self.source, "key", ""),
                    "source_name": getattr(self.source, "name", ""),
                    "missing": self._missing,
                }

            def save_resume(force=False):
                """写断点清单：平时按间隔/章数节流，退出（取消/失败/完成）时强制写。"""
                nonlocal resume_saved_at, resume_pending
                now = time.time()
                if not force:
                    resume_pending += 1
                    if (resume_pending < self.RESUME_WRITE_EVERY
                            and now - resume_saved_at < self.RESUME_WRITE_INTERVAL):
                        return
                self._write_resume(resume_path, resume_payload())
                resume_saved_at = now
                resume_pending = 0

            downloaded_now = 0
            with open(tmp_path, mode, encoding="utf-8") as f:
                if resume is None:
                    f.seek(0)
                    f.write("《%s》\n" % book_title)
                    if meta.author or self.author:
                        f.write("作者：%s\n" % (meta.author or self.author))
                    f.write("来源：%s\n" % self.source.name)
                    if meta.status:
                        f.write("状态：%s\n" % meta.status)
                    if meta.update:
                        f.write("更新：%s\n" % meta.update)
                    f.write("地址：%s\n" % self.book_url)
                    f.write("章节：%d\n\n" % total)
                    offset = f.tell()
                    save_resume(force=True)
                else:
                    f.seek(max(0, offset))
                    f.truncate()
                resume_ready = True

                workers = max(1, min(8, int(getattr(self.source, "concurrency", 4))))
                window = workers * 2
                executor = ThreadPoolExecutor(max_workers=workers,
                                              thread_name_prefix="novel-dl")
                futures = {}

                def submit(idx):
                    if idx < total and idx not in futures:
                        futures[idx] = executor.submit(
                            self.source.chapter_text, chapters[idx].url)

                for idx in range(start_index, min(total, start_index + window)):
                    submit(idx)

                consecutive_failures = 0
                while next_index < total:
                    if self._stop:
                        break
                    chapter = chapters[next_index]
                    fut = futures.pop(next_index, None)
                    chapter_ok = True
                    try:
                        text = self._chapter_with_retry(
                            executor, chapter, next_index, total, fut)
                    except Exception as e:
                        if is_access_denied(e):
                            # 站点整站拒绝访问（403/451）：不是某一章的问题，别写占位也别跳章
                            self.progress.emit(
                                next_index, total,
                                "站点拒绝访问，已保留断点：%s" % str(e)[:60])
                            save_resume(force=True)
                            self.done.emit(
                                False,
                                "第 %d 章《%s》被站点拒绝访问：%s\n"
                                "已保留断点（完成 %d/%d 章），等几分钟后再继续"
                                % (next_index + 1, chapter.title, str(e)[:120],
                                   next_index, total))
                            return
                        consecutive_failures += 1
                        chapter_ok = False
                        self.failed_chapters.append(
                            (next_index + 1, chapter.title, str(e)))
                        marker = self.missing_marker(next_index + 1, chapter.title)
                        self._merge_missing([{
                            "index": next_index + 1,
                            "title": chapter.title,
                            "url": chapter.url,
                            "error": str(e)[:200],
                            "marker": marker,
                        }])
                        if consecutive_failures >= self.MAX_CONSECUTIVE_FAILURES:
                            self.progress.emit(
                                next_index, total,
                                "连续 %d 章失败，已保留断点：%s"
                                % (consecutive_failures, str(e)[:60]))
                            break
                        self.progress.emit(
                            next_index, total,
                            "第 %d 章下载失败，已跳过（稍后可补下）：%s"
                            % (next_index + 1, str(e)[:60]))
                        text = marker
                    else:
                        if self._stop or text is None:
                            break
                        consecutive_failures = 0

                    f.write("%s\n\n%s\n\n" % (chapter.title, text))
                    f.flush()
                    next_index += 1
                    if chapter_ok:
                        downloaded_now += 1
                    offset = f.tell()
                    save_resume()
                    self.progress.emit(next_index, total, chapter.title)
                    submit(next_index + window - 1)

            if self._stop or next_index < total:
                save_resume(force=True)  # 取消/失败/未完成：把当前进度强制落盘
            if self._stop:
                self.done.emit(False, "已取消下载，已保留 %d/%d 章；下次继续" %
                               (next_index, total))
                return
            if self.failed_chapters and next_index < total:
                last = self.failed_chapters[-1]
                self.done.emit(
                    False,
                    "第 %d 章《%s》下载失败：%s\n已保留断点（完成 %d/%d 章），可直接重试"
                    % (last[0], last[1], last[2], next_index, total))
                return
            if next_index < total:
                self.done.emit(False, "下载未完成：%d/%d 章" % (next_index, total))
                return

            if resume is not None and effective_offset <= 0:
                raise SourceError("续传文件损坏，请重试")

            os.replace(tmp_path, self.file_path)
            try:
                os.remove(resume_path)
            except OSError:
                pass
            save_book_meta(
                self.file_path, title=book_title,
                author=meta.author or self.author,
                intro=getattr(meta, "intro", ""), status=meta.status,
                source_name=self.source.name, book_url=self.book_url,
                source_key=getattr(self.source, "key", ""))
            self._write_missing_sidecar(book_title)
            if self._missing:
                summary = ("完成：共 %d 章，其中 %d 章下载失败已跳过"
                           "（可在“未完成下载”里补下）"
                           % (total, len(self._missing)))
            elif start_index > 0:
                summary = "完成：共 %d 章（本次续传 %d 章）" % (total, downloaded_now)
            else:
                summary = "完成：%d 章" % total
            if toc_note:
                summary += "\n目录自检提示：%s" % toc_note
            self.done.emit(True, summary + "\n" + self.file_path)
        except Exception as e:
            # 已写入的章节和 resume 清单保留，避免网络/磁盘异常后从头再来
            try:
                if resume_ready:
                    save_resume(force=True)
            except Exception:
                pass
            self.done.emit(False, str(e))
        finally:
            if executor is not None:
                try:
                    executor.shutdown(wait=False, cancel_futures=True)
                except TypeError:
                    executor.shutdown(wait=False)

    @staticmethod
    def _safe_remove(path):
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

class MissingFixThread(QThread):
    """补下下载时被跳过的缺失章节：把正文替换回 .txt 里的占位标记。

    清单来自 <书>.missing.json；全部补齐后删除清单，还有失败的保留供下次再试。
    """

    progress = Signal(int, int, str)
    done = Signal(bool, str)

    def __init__(self, file_path, source, parent=None):
        super().__init__(parent)
        self.file_path = file_path
        self.missing_path = file_path + ".missing.json"
        self.source = source
        self._stop = False
        self.fixed = 0
        self.remaining = []
        self.last_error = ""   # 最后一次失败的原因（展示给用户）
        self.abort_reason = ""  # 非空表示“再试也没用，先停下”（403/限流）

    def cancel(self):
        self._stop = True

    def _read_missing(self):
        try:
            with open(self.missing_path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def _wait(self, seconds):
        end = time.time() + max(0.0, float(seconds or 0.0))
        while True:
            if self._stop:
                return False
            left = end - time.time()
            if left <= 0:
                return True
            time.sleep(min(0.25, left))

    def _fetch_chapter(self, url, index, total):
        """抓一章正文。

        站点明确拒绝（403）或被限流时立刻返回 None 并记下原因——继续把所有章节都试一遍
        只会延长封禁，用户重试也仍是失败。被取消/失败返回 None。
        """
        if not url:
            self.last_error = "这一章没有记录地址"
            return None
        for attempt in range(2):
            if self._stop:
                return None
            try:
                text = self.source.chapter_text(url)
                self.last_error = ""
                return text
            except RateLimitError as e:
                self.last_error = str(e)
                wait = max(float(getattr(e, "retry_after", 0.0) or 0.0), 5.0)
                if wait > 90:
                    # Retry-After 太长（常见 300 秒）：不在这里干等，直接告诉用户稍后再试
                    self.abort_reason = ("站点限制访问，需等待约 %d 秒后再试（HTTP 429 限流）"
                                         % int(wait))
                    return None
                self.progress.emit(index, total,
                                   "第 %d 章被站点限流，等待 %d 秒后重试…"
                                   % (index + 1, int(wait)))
                if not self._wait(wait):
                    return None
            except Exception as e:
                self.last_error = str(e)
                if is_access_denied(e):
                    self.abort_reason = ("站点暂时拒绝访问（HTTP 403），通常是刚才请求太频繁被临时封禁，"
                                         "请等几分钟后再试")
                    return None
                if attempt == 0 and not self._wait(3.0):
                    return None
        return None

    def run(self):
        data = self._read_missing()
        entries = [e for e in (data.get("entries") or []) if isinstance(e, dict)]
        if not entries:
            self.done.emit(False, "没有找到缺失章节清单")
            return
        try:
            with open(self.file_path, encoding="utf-8") as f:
                text = f.read()
        except Exception as e:
            self.done.emit(False, "读取书籍文件失败：%s" % e)
            return

        total = len(entries)
        remaining = []
        consecutive_failures = 0
        for i, entry in enumerate(entries):
            if self._stop or self.abort_reason:
                remaining.extend(entries[i:])
                break
            title = str(entry.get("title") or "")
            self.progress.emit(i, total, "正在补下：%s" % title)
            fetched = self._fetch_chapter(str(entry.get("url") or ""), i, total)
            if fetched is None:
                remaining.append(entry)
                consecutive_failures += 1
                if self.abort_reason or consecutive_failures >= 3:
                    if not self.abort_reason and self.last_error:
                        self.abort_reason = self.last_error
                    remaining.extend(entries[i + 1:])
                    break
                continue
            consecutive_failures = 0
            marker = str(entry.get("marker") or "")
            if marker and marker in text:
                text = text.replace(marker, fetched, 1)
            else:
                text += "\n%s\n\n%s\n\n" % (title, fetched)
            self.fixed += 1
            self.progress.emit(i + 1, total, "已补下：%s" % title)

        if self.fixed:
            try:
                tmp = self.file_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(text)
                os.replace(tmp, self.file_path)
            except Exception as e:
                self.done.emit(False, "写入书籍文件失败：%s" % e)
                return

        self.remaining = remaining
        if remaining:
            try:
                data["entries"] = remaining
                data["updated"] = time.time()
                tmp = self.missing_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
                os.replace(tmp, self.missing_path)
            except OSError:
                pass
            if self._stop:
                self.done.emit(False, "已取消补下：已补下 %d 章，还剩 %d 章"
                               % (self.fixed, len(remaining)))
            elif self.abort_reason:
                self.done.emit(
                    False,
                    "已补下 %d 章，还有 %d 章没补上：%s"
                    % (self.fixed, len(remaining), self.abort_reason))
            else:
                detail = ("（原因：%s）" % self.last_error) if self.last_error else ""
                self.done.emit(
                    False,
                    "已补下 %d 章，还有 %d 章失败%s，可稍后再试一次"
                    % (self.fixed, len(remaining), detail))
        else:
            try:
                os.remove(self.missing_path)
            except OSError:
                pass
            self.done.emit(True, "已补齐 %d 章缺失章节" % self.fixed)


class BookUpdateThread(QThread):
    """连载书增量更新：只抓线上新增的章节，追加到本地 TXT 末尾。

    下载到一半失败/取消时已下的部分留在 <书>.update.part + <书>.update.json，
    下次点更新会接着下（本地原文件在全部成功前不动）。
    """

    progress = Signal(int, int, str)  # 已完成 / 新增总数 / 说明
    done = Signal(bool, str, int)     # 成功 / 说明 / 新增章节数（0 = 已是最新）

    CHAPTER_RETRIES = 2

    def __init__(self, file_path, source, book_url, parent=None, meta=None):
        super().__init__(parent)
        self.file_path = str(file_path)
        self.source = source
        self.book_url = str(book_url or "")
        self.meta = dict(meta or {})
        self._stop = False
        self._saved = 0
        self._found_url = ""
        self.added = 0
        self.header_delta = 0

    def cancel(self):
        self._stop = True

    def part_paths(self):
        return self.file_path + ".update.part", self.file_path + ".update.json"

    def _wait(self, seconds):
        """可取消的等待；返回 False 表示已被取消。"""
        end = time.time() + max(0.0, float(seconds or 0.0))
        while True:
            if self._stop:
                return False
            left = end - time.time()
            if left <= 0:
                return True
            time.sleep(min(0.25, left))

    def _read_resume(self, part_path, resume_path, start, total):
        if not os.path.isfile(part_path):
            return None
        try:
            with open(resume_path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        if (str(data.get("book_url") or "") != self.book_url
                or int(data.get("start") or -1) != start
                or int(data.get("total") or -1) != total):
            return None
        try:
            nxt = int(data.get("next_index") or 0)
        except Exception:
            return None
        if nxt < start or nxt > total:
            return None
        return nxt

    def _save_resume(self, resume_path, start, total, next_index, title):
        try:
            tmp = resume_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"book_url": self.book_url,
                           "source_key": getattr(self.source, "key", ""),
                           "title": title, "start": start, "total": total,
                           "next_index": next_index, "updated": time.time()}, f,
                          ensure_ascii=False)
            os.replace(tmp, resume_path)
        except OSError:
            pass

    def _cleanup_parts(self):
        part_path, resume_path = self.part_paths()
        for p in (part_path, resume_path, resume_path + ".tmp",
                  self.file_path + ".update.tmp"):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass

    def _fetch_chapter(self, chapter, done, total_new):
        """抓一章正文：429 等 Retry-After；403 立刻失败；普通错误重试。"""
        last_err = None
        for attempt in range(self.CHAPTER_RETRIES + 1):
            if self._stop:
                return None
            try:
                return self.source.chapter_text(chapter.url)
            except RateLimitError as e:
                last_err = e
                wait = max(float(getattr(e, "retry_after", 0.0) or 0.0), 5.0)
                if wait > 90:
                    raise SourceError(
                        "站点限制访问（HTTP 429），需等待约 %d 秒后再试" % int(wait))
                self.progress.emit(
                    done, total_new,
                    "第 %d/%d 章被限流，等待 %d 秒后重试…"
                    % (done + 1, total_new, int(wait)))
                if not self._wait(wait):
                    return None
            except Exception as e:
                last_err = e
                if is_access_denied(e):
                    raise SourceError("站点暂时拒绝访问（HTTP 403），请等几分钟后再试")
                if attempt < self.CHAPTER_RETRIES:
                    if not self._wait(2.0 + attempt * 2.0):
                        return None
        raise SourceError(str(last_err) if last_err else "抓取失败")

    def _load_toc(self):
        """抓最新目录；原书地址解析不了（站点改版/换地址）时按书名搜一次再试。"""
        try:
            return cached_toc(self.source, self.book_url, refresh=True)
        except Exception as first_err:
            title = str(self.meta.get("title") or "").strip()
            if not title or not hasattr(self.source, "search"):
                raise
            self.progress.emit(0, 0, "原地址抓不到目录，按书名重新找这本书…")
            try:
                page = self.source.search(title, 1)
            except Exception:
                raise first_err
            hit = pick_search_hit(getattr(page, "hits", None) or [], title,
                                  str(self.meta.get("author") or ""))
            new_url = str(getattr(hit, "url", "") or "")
            if not hit or not new_url:
                raise first_err
            try:
                meta, chapters, cached = cached_toc(self.source, new_url,
                                                    refresh=True)
            except Exception:
                raise first_err
            self.book_url = new_url
            self._found_url = new_url
            return meta, chapters, cached

    def run(self):
        try:
            self._run()
        except Exception as e:
            if self._saved == 0:
                self._cleanup_parts()  # 一章都没下成：别留空壳临时文件
            self.done.emit(False, str(e), 0)

    def _run(self):
        part_path, resume_path = self.part_paths()
        self.progress.emit(0, 0, "正在获取最新目录…")
        meta, chapters, _from_cache = self._load_toc()
        if self._found_url:
            # 书源换了地址：把新地址写进 metadata，下次不用再搜一遍
            try:
                save_book_meta(self.file_path, book_url=self._found_url,
                               source_name=self.source.name,
                               source_key=getattr(self.source, "key", ""))
            except Exception:
                pass
        chapters = list(chapters or [])
        if not chapters:
            raise SourceError("线上目录为空，无法更新")
        total = len(chapters)
        try:
            with open(self.file_path, encoding="utf-8") as f:
                text = f.read()
        except UnicodeDecodeError:
            raise SourceError("本地文件不是 UTF-8 编码，无法按章追加更新")
        except Exception as e:
            raise SourceError("读取本地文件失败：%s" % e)

        local_titles = [t for t, _pos in find_txt_chapters(text)]
        plan = plan_new_chapters(local_titles, [c.title for c in chapters],
                                 read_header_chapter_count(text))
        if plan.get("error"):
            raise SourceError(plan["error"])
        start = int(plan["start"])
        title = str(getattr(meta, "title", "") or "")
        if plan.get("up_to_date"):
            self._cleanup_parts()
            msg = ("已是最新：本地 %d 章 / 线上 %d 章"
                   % (plan["local_count"], total))
            if plan.get("note"):
                msg += "（%s）" % plan["note"]
            self.done.emit(True, msg, 0)
            return

        total_new = total - start
        resume_next = self._read_resume(part_path, resume_path, start, total)
        if resume_next is not None:
            next_index = resume_next
        else:
            try:
                with open(part_path, "w", encoding="utf-8"):
                    pass
            except OSError as e:
                raise SourceError("无法写入临时文件：%s" % e)
            next_index = start
            self._save_resume(resume_path, start, total, start, title)
        self.progress.emit(next_index - start, total_new,
                           "发现 %d 个新章节，开始更新…" % total_new)

        with open(part_path, "a", encoding="utf-8") as out:
            for idx in range(next_index, total):
                if self._stop:
                    self.done.emit(False, "已取消更新，已更新 %d/%d 章；下次继续"
                                   % (idx - start, total_new), 0)
                    return
                chapter = chapters[idx]
                done = idx - start
                self.progress.emit(done, total_new,
                                   "正在更新：第 %d 章 %s" % (idx + 1, chapter.title))
                body = self._fetch_chapter(chapter, done, total_new)
                if body is None:
                    if self._stop:
                        self.done.emit(False, "已取消更新，已更新 %d/%d 章；下次继续"
                                       % (done, total_new), 0)
                        return
                    raise SourceError("第 %d 章《%s》抓取被中断"
                                      % (idx + 1, chapter.title))
                out.write("%s\n\n%s\n\n" % (chapter.title, body))
                out.flush()
                self._saved += 1
                self._save_resume(resume_path, start, total, idx + 1, title)
                self.progress.emit(idx + 1 - start, total_new, chapter.title)

        with open(part_path, encoding="utf-8") as f:
            appended = f.read()
        merged, self.header_delta = append_chapters_text(
            text, appended, new_total=total)
        tmp = self.file_path + ".update.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(merged)
            os.replace(tmp, self.file_path)
        except Exception as e:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise SourceError("写入书籍文件失败：%s" % e)
        self._cleanup_parts()
        self.added = total - start
        try:
            save_book_meta(
                self.file_path, title=title,
                author=str(getattr(meta, "author", "") or ""),
                intro=str(getattr(meta, "intro", "") or ""),
                status=str(getattr(meta, "status", "") or ""),
                source_name=self.source.name, book_url=self.book_url,
                source_key=getattr(self.source, "key", ""))
        except Exception:
            pass
        self.done.emit(
            True,
            "已更新 %d 章：《%s》现在共 %d 章"
            % (self.added, title or os.path.basename(self.file_path), total),
            self.added)


class BookInfoEnrichThread(QThread):
    """整本型书源搜索结果补抓：并发读取书籍页，回填 TXT 大小和状态。"""

    hit_done = Signal(int, str, str)  # 行号 / 大小 / 状态

    def __init__(self, source, hits, parent=None):
        super().__init__(parent)
        self.source = source
        self.hits = hits
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def _one(self, index, hit):
        if self._cancel.is_set():
            return None
        try:
            info = self.source.book_info(hit.url)
        except Exception:
            return None
        status = info.status or ""
        if info.proof and info.proof not in status:
            status = (status + " · " + info.proof).strip(" ·")
        return index, info.size_text or "", status

    def run(self):
        if not self.hits:
            return
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self._one, i, h)
                       for i, h in enumerate(self.hits)]
            for f in as_completed(futures):
                if self._cancel.is_set():
                    break
                try:
                    row = f.result()
                except Exception:
                    row = None
                if row:
                    self.hit_done.emit(*row)

class FileDownloadThread(QThread):
    """整本文件型书源（如知轩藏书）：读书籍页 → 流式下载 TXT，支持断点续传。"""

    progress = Signal(int, int, str)  # 已下载字节 / 总字节 / 书名
    done = Signal(bool, str)

    def __init__(self, source, book_url, title, file_path, parent=None):
        super().__init__(parent)
        self.source = source
        self.book_url = book_url
        self.title = title
        self.file_path = file_path
        self._stop = False

    def cancel(self):
        self._stop = True

    def run(self):
        try:
            self.progress.emit(0, 0, "正在读取书籍信息…")
            info = self.source.book_info(self.book_url)
            self.title = info.title or self.title
            write_download_meta(
                self.file_path,
                kind="file",
                title=self.title,
                book_url=info.book_url or self.book_url,
                source_key=getattr(self.source, "key", ""),
                source_name=getattr(self.source, "name", ""),
                resumable=bool(getattr(self.source, "resumable", True)),
            )

            def report(downloaded, total):
                self.progress.emit(downloaded, total, self.title)

            self.source.download_file(
                info.file_url, self.file_path,
                report=report, cancelled=lambda: self._stop)
            save_book_meta(
                self.file_path, title=info.title, author=info.author,
                intro=info.intro, status=info.status, proof=info.proof,
                size_text=info.size_text, words=info.words,
                category=info.category, source_name=info.source_name,
                book_url=info.book_url)

            size = os.path.getsize(self.file_path) if os.path.exists(self.file_path) else 0
            if size <= 0:
                raise SourceError("下载完成但文件为空（站点可能返回了错误页），请重试或换源")
            remove_download_meta(self.file_path)
            self.done.emit(True, "完成：%s（%.2f MB）\n%s"
                           % (self.title, size / 1048576.0, self.file_path))
        except Exception as e:
            if self._stop:
                if getattr(self.source, "resumable", True):
                    self.done.emit(False, "已取消下载（.part 断点保留，下次点下载可续传）")
                else:
                    self.done.emit(False, "已取消下载（该源不支持断点，下次会重新下载）")
            else:
                self.done.emit(False, str(e))

def download_meta_path(dest):
    return dest + ".download.json"

def write_download_meta(dest, **fields):
    """记录整本下载的目标路径/书名/来源，供“未完成下载”恢复。"""
    try:
        data = dict(fields)
        data["path"] = dest
        data["updated"] = time.time()
        path = download_meta_path(dest)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass

def remove_download_meta(dest):
    try:
        os.remove(download_meta_path(dest))
    except OSError:
        pass

def _download_tag(dest):
    return hashlib.md5(dest.encode("utf-8", "ignore")).hexdigest()[:12]

def _file_partial_paths(dest):
    """整本下载的临时文件：dest.part 和 .zxcs_<hash>.*（分块/探针/头文件）。"""
    paths = []
    part = dest + ".part"
    if os.path.isfile(part):
        paths.append(part)
    base = os.path.dirname(dest) or "."
    prefix = ".zxcs_%s" % _download_tag(dest)
    try:
        for name in os.listdir(base):
            if name.startswith(prefix):
                p = os.path.join(base, name)
                if os.path.isfile(p):
                    paths.append(p)
    except OSError:
        pass
    return paths

def source_key_for_url(url):
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    if not host:
        return ""
    for key, src in BOOK_SOURCES.items():
        urls = [getattr(src, "home", ""),
                getattr(src, "mobile", ""),
                getattr(src, "alt_home", "")]
        urls.extend(getattr(src, "alt_homes", ()) or ())
        urls.extend(getattr(src, "mirror_homes", ()) or ())
        for u in urls:
            if not u:
                continue
            try:
                shost = (urllib.parse.urlparse(u).hostname or "").lower()
            except Exception:
                continue
            if shost and (host == shost or host.endswith("." + shost)):
                return key
    return ""

def source_for_book_url(book_url, meta=None):
    """找出这本书来自哪个书源：优先 source_key，其次按域名、书源显示名匹配。"""
    meta = meta if isinstance(meta, dict) else {}
    key = str(meta.get("source_key") or "").strip()
    if key and key in BOOK_SOURCES:
        return BOOK_SOURCES[key]
    key = source_key_for_url(book_url)
    if key and key in BOOK_SOURCES:
        return BOOK_SOURCES[key]
    name = str(meta.get("source_name") or "").strip()
    if name:
        for src in BOOK_SOURCES.values():
            if str(getattr(src, "name", "") or "") == name:
                return src
    return None

def _read_json_file(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def scan_incomplete_downloads(folder):
    """扫描书架目录，返回可在“未完成下载”里恢复/删除的任务。"""
    items = []
    if not folder or not os.path.isdir(folder):
        return items
    try:
        names = os.listdir(folder)
    except OSError:
        return items

    known_parts = set()
    known_tags = set()

    def norm(path):
        return os.path.normcase(os.path.abspath(path))

    # 1) 逐章下载：resume.json + .part
    for name in names:
        if not name.endswith(".resume.json"):
            continue
        dest = os.path.join(folder, name[:-len(".resume.json")])
        part = dest + ".part"
        if not os.path.isfile(part):
            continue
        resume = os.path.join(folder, name)
        data = _read_json_file(resume)
        book_url = str(data.get("book_url") or "")
        title = str(data.get("title") or "").strip() or os.path.basename(dest)
        source_key = str(data.get("source_key") or "") or source_key_for_url(book_url)
        paths = [part, resume]
        try:
            mtime = max(os.path.getmtime(p) for p in paths)
        except OSError:
            mtime = time.time()
        items.append({
            "kind": "chapters",
            "title": title,
            "source_key": source_key,
            "book_url": book_url,
            "limit": int(data.get("limit", 0) or 0),
            "total": int(data.get("total", 0) or 0),
            "next_index": int(data.get("next_index", 0) or 0),
            "missing": len([e for e in (data.get("missing") or [])
                            if isinstance(e, dict)]),
            "dest": dest,
            "folder": folder,
            "paths": paths,
            "size": sum(os.path.getsize(p) for p in paths if os.path.isfile(p)),
            "mtime": mtime,
        })
        known_parts.add(norm(part))

    # 2) 整本下载：.download.json + 临时分块
    for name in names:
        if not name.endswith(".download.json"):
            continue
        dest = os.path.join(folder, name[:-len(".download.json")])
        meta = os.path.join(folder, name)
        if os.path.isfile(dest) and os.path.getsize(dest) > 0:
            continue  # 已完成，只是元数据没清掉
        data = _read_json_file(meta)
        paths = _file_partial_paths(dest)
        if not paths:
            continue
        paths.append(meta)
        source_key = str(data.get("source_key") or "") or source_key_for_url(
            str(data.get("book_url") or ""))
        title = str(data.get("title") or "").strip() or os.path.basename(dest)
        try:
            mtime = max(os.path.getmtime(p) for p in paths)
        except OSError:
            mtime = time.time()
        tag = _download_tag(dest)
        known_tags.add(tag)
        for p in paths:
            known_parts.add(norm(p))
        items.append({
            "kind": "file",
            "title": title,
            "source_key": source_key,
            "book_url": str(data.get("book_url") or ""),
            "dest": dest,
            "folder": folder,
            "paths": paths,
            "size": sum(os.path.getsize(p) for p in paths if os.path.isfile(p)),
            "mtime": mtime,
            "resumable": bool(data.get("resumable", True)),
        })

    # 3) 旧版 .zxcs_<hash>.*：没有 download.json，不能可靠恢复，但可删除
    groups = {}
    for name in names:
        m = re.match(r"^\.zxcs_([0-9a-f]{12})\.(?:part|probe|hdr|c\d+)$", name)
        if not m:
            continue
        tag = m.group(1)
        if tag in known_tags:
            continue
        p = os.path.join(folder, name)
        if os.path.isfile(p):
            groups.setdefault(tag, []).append(p)
            known_parts.add(norm(p))
    for tag, paths in groups.items():
        try:
            mtime = max(os.path.getmtime(p) for p in paths)
        except OSError:
            mtime = time.time()
        items.append({
            "kind": "unknown",
            "title": "未知断点（旧版）",
            "source_key": "",
            "book_url": "",
            "dest": "",
            "folder": folder,
            "paths": paths,
            "size": sum(os.path.getsize(p) for p in paths if os.path.isfile(p)),
            "mtime": mtime,
        })

    # 4) 缺失章节清单：书已经下完，但有几章下载失败被跳过（.missing.json）
    for name in names:
        if not name.endswith(".missing.json"):
            continue
        dest = os.path.join(folder, name[:-len(".missing.json")])
        mpath = os.path.join(folder, name)
        if not os.path.isfile(dest):
            continue  # 书籍文件不在了，清单没有意义
        data = _read_json_file(mpath)
        entries = [e for e in (data.get("entries") or []) if isinstance(e, dict)]
        if not entries:
            continue
        title = str(data.get("title") or "").strip() or os.path.basename(dest)
        source_key = str(data.get("source_key") or "") or source_key_for_url(
            str(data.get("book_url") or ""))
        try:
            mtime = os.path.getmtime(mpath)
        except OSError:
            mtime = time.time()
        items.append({
            "kind": "missing",
            "title": title,
            "source_key": source_key,
            "book_url": str(data.get("book_url") or ""),
            "dest": dest,
            "folder": folder,
            "paths": [mpath],
            "missing": len(entries),
            "last_error": str((entries[0].get("error") or ""))[:160],
            "size": os.path.getsize(mpath),
            "mtime": mtime,
        })
        known_parts.add(norm(mpath))

    # 5) 没有 resume/download 元数据的 .part
    for name in names:
        if not name.endswith(".part"):
            continue
        p = os.path.join(folder, name)
        if not os.path.isfile(p) or norm(p) in known_parts:
            continue
        if name.startswith(".zxcs_"):
            continue
        try:
            mtime = os.path.getmtime(p)
        except OSError:
            mtime = time.time()
        items.append({
            "kind": "unknown",
            "title": name[:-5] or "未知断点",
            "source_key": "",
            "book_url": "",
            "dest": "",
            "folder": folder,
            "paths": [p],
            "size": os.path.getsize(p),
            "mtime": mtime,
        })

    items.sort(key=lambda item: item.get("mtime", 0), reverse=True)
    return items

def remove_incomplete_download(item):
    """删除未完成任务的临时文件，不碰最终 .txt / .epub。"""
    removed = 0
    for path in item.get("paths") or []:
        try:
            if os.path.isfile(path):
                os.remove(path)
                removed += 1
        except OSError:
            pass
    return removed

class ShelfScanThread(QThread):
    """后台扫描书架并生成封面 PNG；主线程只负责建列表项。"""
    done = Signal(int, list)

    def __init__(self, folder, seq, max_files=500, parent=None):
        super().__init__(parent)
        self.folder = folder
        self.seq = seq
        self.max_files = max_files
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        files = scan_shelf_files(self.folder, self.max_files)
        old_cache = _load_shelf_cache(self.folder)
        entries = []
        new_cache = {}
        cover_cache = {}
        for path in files:
            if self._cancel:
                return
            try:
                st = os.stat(path)
            except OSError:
                continue
            try:
                sst = os.stat(book_meta_path(path))
            except OSError:
                sst = None
            key = safe_key(path)
            old = old_cache.get(key)
            unchanged = bool(
                isinstance(old, dict)
                and old.get("title")
                and int(old.get("mtime_ns", -1)) == int(st.st_mtime_ns)
                and int(old.get("size", -1)) == int(st.st_size)
                and int(old.get("side_mtime_ns", 0)) == int(sst.st_mtime_ns if sst else 0)
                and int(old.get("side_size", -1)) == int(sst.st_size if sst else -1)
            )
            if unchanged:
                title = str(old.get("title") or "").strip()
                author = str(old.get("author") or "").strip()
                category = str(old.get("category") or "").strip()
            else:
                meta = load_book_meta(path)
                title = str(meta.get("title") or "").strip()
                author = str(meta.get("author") or "").strip()
                category = str(meta.get("shelf_category") or "").strip()
                if not title:
                    title, filename_author = parse_book_info(os.path.basename(path))
                    if not author:
                        author = filename_author
                if not title:
                    title = "未命名"
            cover = cover_cache.get(title)
            if cover is None:
                cover = cached_cover_png(title)
                cover_cache[title] = cover
            entries.append({
                "path": path,
                "title": title,
                "author": author,
                "category": category,
                "cover": cover,
            })
            new_cache[key] = {
                "mtime_ns": int(st.st_mtime_ns),
                "size": int(st.st_size),
                "side_mtime_ns": int(sst.st_mtime_ns if sst else 0),
                "side_size": int(sst.st_size if sst else -1),
                "title": title,
                "author": author,
                "category": category,
            }
        if not self._cancel:
            _save_shelf_cache(self.folder, new_cache)
            self.done.emit(self.seq, entries)
