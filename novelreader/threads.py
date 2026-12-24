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
from .net import RateLimitError, SourceError, check_for_update
from .settings import SETTINGS
from .sources import BOOK_SOURCES, enabled_sources, get_source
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

    def __init__(self, source, keyword, page=1, parent=None):
        super().__init__(parent)
        self.source = source
        self.keyword = keyword
        self.page = page

    def run(self):
        try:
            result = self.source.search(self.keyword, self.page)
            self.done.emit(True, result, "")
        except Exception as e:
            self.done.emit(False, None, str(e))

AGGREGATE_SEARCH_TIMEOUT = 25  # 聚合搜索：等最慢书源的上限（秒），超时按失败处理

AGGREGATE_KEY = "__all__"  # 书源下拉框里“全部书源（聚合）”的取值

class SearchAllThread(QThread):
    """聚合搜索：并发查所有可用书源，慢慢返回，逐个回报结果和耗时。"""

    one = Signal(str, bool, object, str, float)  # key / 成功 / SearchPage / 错误 / 耗时
    done = Signal()

    def __init__(self, keyword, sources=None, parent=None):
        super().__init__(parent)
        self.keyword = keyword
        self.sources = list(sources) if sources is not None else enabled_sources()
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def _run_one(self, src):
        start = time.time()
        try:
            page = src.search(self.keyword, 1)
            return src.key, True, page, "", time.time() - start
        except Exception as e:
            return src.key, False, None, str(e), time.time() - start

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

class SourceProbeThread(QThread):
    """设置页的书源连通性测试：真跑一次搜索，验证抓取与解析都通。"""

    done = Signal(str, bool)

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.source = source
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            if self._cancel:
                return
            page = self.source.search(getattr(self.source, "probe_keyword", "斗破苍穹"), 1)
            if self._cancel:
                return
            if page.hits:
                self.done.emit("连接正常，返回 %d 条结果" % len(page.hits), True)
            else:
                self.done.emit("能连上，但没有搜到结果（可能站点无此书或正在限流）", True)
        except Exception as e:
            if not self._cancel:
                self.done.emit("连接失败：%s" % e, False)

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

def load_source_health():
    """读取各书源上次检测结果：{key: {ok, msg, time}}。"""
    try:
        raw = json.loads(SETTINGS.value("source_health", "{}"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}

def save_source_health_item(key, ok, message):
    data = load_source_health()
    data[key] = {"ok": bool(ok), "msg": str(message or "")[:160],
                 "time": int(time.time())}
    try:
        SETTINGS.setValue("source_health", json.dumps(data, ensure_ascii=False))
    except Exception:
        pass
    return data

class SourceProbeAllThread(QThread):
    """设置页“检测全部书源”：逐个试搜一次并回报状态。"""

    progress = Signal(str, int, int)
    one = Signal(str, bool, str)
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
            ok, msg = False, ""
            try:
                page = src.search(getattr(src, "probe_keyword", "斗破苍穹"), 1)
                if page.hits:
                    ok, msg = True, "正常，返回 %d 条结果" % len(page.hits)
                else:
                    ok, msg = True, "能连上，但没有搜到结果（可能限流或站点无此书）"
            except Exception as e:
                ok, msg = False, "失败：%s" % str(e)[:140]
            if self._cancel:
                return
            self.one.emit(key, ok, msg)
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
        try:
            self.progress.emit(0, 0, "正在解析目录…")
            meta, chapters = self.source.toc(self.book_url)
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
                    self._write_resume(resume_path, {
                        "book_url": self.book_url, "limit": int(self.limit),
                        "total": total, "next_index": 0, "offset": offset,
                        "title": book_title,
                        "source_key": getattr(self.source, "key", ""),
                        "source_name": getattr(self.source, "name", ""),
                    })
                else:
                    f.seek(max(0, offset))
                    f.truncate()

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

                next_index = start_index
                while next_index < total:
                    if self._stop:
                        break
                    fut = futures.pop(next_index, None)
                    try:
                        text = self._chapter_with_retry(
                            executor, chapters[next_index], next_index, total, fut)
                    except Exception as e:
                        self.failed_chapters.append(
                            (next_index + 1, chapters[next_index].title, str(e)))
                        break
                    if self._stop or text is None:
                        break

                    chapter = chapters[next_index]
                    f.write("%s\n\n%s\n\n" % (chapter.title, text))
                    f.flush()
                    next_index += 1
                    downloaded_now += 1
                    offset = f.tell()
                    self._write_resume(resume_path, {
                        "book_url": self.book_url, "limit": int(self.limit),
                        "total": total, "next_index": next_index,
                        "offset": offset, "title": book_title,
                        "source_key": getattr(self.source, "key", ""),
                        "source_name": getattr(self.source, "name", ""),
                    })
                    self.progress.emit(next_index, total, chapter.title)
                    submit(next_index + window - 1)

            if self._stop:
                self.done.emit(False, "已取消下载，已保留 %d/%d 章；下次继续" %
                               (next_index, total))
                return
            if self.failed_chapters:
                first = self.failed_chapters[0]
                self.done.emit(
                    False,
                    "第 %d 章《%s》下载失败：%s\n已保留断点，可直接重试这一章"
                    % (first[0], first[1], first[2]))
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
                source_name=self.source.name, book_url=self.book_url)
            if start_index > 0:
                summary = "完成：共 %d 章（本次续传 %d 章）" % (total, downloaded_now)
            else:
                summary = "完成：%d 章" % total
            self.done.emit(True, summary + "\n" + self.file_path)
        except Exception as e:
            # 已写入的章节和 resume 清单保留，避免网络/磁盘异常后从头再来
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

    # 4) 没有 resume/download 元数据的 .part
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
