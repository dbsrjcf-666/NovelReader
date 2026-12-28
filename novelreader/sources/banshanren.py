"""搬山人小说网书源：从“回家的路”解析可用阅读站。"""

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from ..htmlutil import clean_text, fragment_to_text
from ..logs import log_note
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import (HTTPStatusError, RateLimitError, SourceError, host_paused_for,
                   http_get, is_access_denied, mark_host_rate_limited)
from ..settings import SETTINGS

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class BanshanrenSource(BookSource):
    """搬山人小说网：站点域名会变，自动从“回家的路”挑一个能用的阅读站。

    旧站 banshanren.com 已下线。新站把搜索、目录、正文都放在页面内嵌的
    <script id="bs3-model" type="application/json"> 里，这里统一解析该 JSON；
    home 指向“回家的路”(banshanren.app)，解析出的可用站点会记住并优先复用。
    """

    key = "banshanren"
    name = "搬山人小说网（内置）"
    home = "https://www.banshanren.app/"  # “回家的路”，真正的阅读站在下面自动匹配
    road_url = "https://www.banshanren.app/"
    alt_homes = ("https://www.banshanren.com",
                 "https://www.banshanren1.com",
                 "https://www.banshanren2.com",
                 "https://www.banshanren.cc",
                 "https://www.banshanren.org")
    encoding = "utf-8"
    referer = None  # 新站不校验 Referer，不带跨站头更稳妥
    supports_paging = True
    concurrency = 2  # 站点限流很紧（约 30 次/分钟），并发压低一些
    request_interval = 1.0  # 同一域名两次请求的间隔下限（秒）
    note = ("地址自动跟随“回家的路”(banshanren.app) 匹配可用站点；"
            "搜索 /search/?searchkey=，目录/正文取自页面内嵌 bs3-model JSON，UTF-8；"
            "下载章节在多个镜像间轮流请求（各自独立限流），被 429 限流时自动等待重试")

    PAGE_SIZE = 24
    _BASE_TTL = 1800  # 已选站点 30 分钟内直接复用，不必每次重新探测
    KNOWN_BASES_KEY = "sources/banshanren/bases"  # 已验证可用的镜像（跨进程持久化）

    # 时间预算：站点偶尔超时/被限流时，绝不能让搜索/目录拖上几分钟
    PROBE_TIMEOUT = 8.0       # 单个候选站点探测超时（秒）
    ROAD_TIMEOUT = 8.0        # “回家的路”页面超时（秒）
    PAGE_TIMEOUT = 20.0       # 搜索/目录/正文页单次超时（秒）
    SEARCH_TIMEOUT = 15.0     # 单次搜索请求超时（秒）
    SEARCH_DEADLINE = 25.0    # 一次搜索的总耗时上限（秒）
    TOC_DEADLINE = 45.0       # 一次目录解析的总耗时上限（秒）
    PROBE_FAIL_TTL = 300.0    # 探测失败的域名多久内不再重复试（秒）
    PROBE_CONCURRENCY = 4     # 并发探测候选域名的数量
    BLOCKED_PAUSE = 45.0      # 收到验证/限流页面时该域名的冷却秒数

    # 200 页面里没有 bs3-model 时用来判断“这是验证/限流页而不是站点改版”的特征
    _BLOCK_HINTS = (
        "just a moment", "attention required", "checking your browser",
        "cf-browser-verification", "challenge-platform", "challenge-error",
        "captcha", "verify you are human", "enable javascript and cookies",
        "人机验证", "安全验证", "访问验证", "访问过于频繁", "请求过于频繁",
        "操作过于频繁", "访问受限", "请稍后再试", "ddos-guard",
    )

    def __init__(self):
        # 这些状态放在实例上而不是类属性：多线程下载/聚合搜索同时用同一个源时不会互相踩，
        # 测试里也不必手工重置类属性。
        self._resolve_lock = threading.RLock()
        self._rotate_lock = threading.Lock()
        self._known_lock = threading.RLock()
        self._base = self._cached_base()
        self._base_time = 0.0
        self._known_bases = tuple(self._load_known_bases())
        self._probe_failed_at = {}  # 镜像 → 最近一次探测失败时间（避免反复试死域名）
        self._rotate = 0
        self._last_aid = ""  # 最近一次目录解析到的书号（章节 URL 没带书号时兜底）

    def _cached_base(self):
        """上次记住的阅读站（sources/banshanren/base）；重启后先直接用它，不必先探测首页。"""
        try:
            raw = SETTINGS.value("sources/banshanren/base", "", type=str)
        except Exception:
            raw = ""
        base = self._norm_base(raw)
        return base or None

    def _load_known_bases(self):
        """读上次记住的可用镜像（新进程直接从这里起步，不会被死域名拖慢）。"""
        try:
            raw = SETTINGS.value(self.KNOWN_BASES_KEY, "", type=str)
            data = json.loads(raw) if raw else []
        except Exception:
            data = []
        out = []
        road = self._norm_base(self.road_url)
        for u in data if isinstance(data, list) else []:
            base = self._norm_base(u)
            if base and base != road and base not in out:
                out.append(base)
        return out

    def _save_known_bases(self):
        try:
            SETTINGS.setValue(self.KNOWN_BASES_KEY,
                              json.dumps(list(self._known_bases), ensure_ascii=False))
        except Exception:
            pass

    RE_MODEL = re.compile(
        r'<script[^>]*\bid="bs3-model"[^>]*type="application/json"[^>]*>(.*?)</script>',
        re.S | re.I)
    RE_ROAD_ENTRY = re.compile(
        r'<a[^>]*\bdata-reading-entry\b[^>]*\bhref="([^"]+)"'
        r'|<a[^>]*\bhref="([^"]+)"[^>]*\bdata-reading-entry\b', re.I)

    @classmethod
    def _parse_model(cls, doc):
        m = cls.RE_MODEL.search(doc or "")
        if not m:
            return None
        try:
            data = json.loads(m.group(1))
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    @classmethod
    def _looks_blocked_page(cls, doc):
        """页面里没有 bs3-model 时，判断这是验证/限流页而不是站点真的改版。"""
        text = str(doc or "")
        if len(text) < 600 and "bs3-model" not in text.lower():
            return True  # 空页 / 极短的错误页：多半是被拦或临时故障，不是改版
        low = text[:6000].lower()
        return any(hint in low for hint in cls._BLOCK_HINTS)

    @staticmethod
    def _norm_base(url):
        url = (url or "").strip()
        if not url:
            return ""
        if "://" not in url:
            url = "https://" + url
        try:
            parts = urllib.parse.urlsplit(url)
        except Exception:
            return ""
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return ""
        return "%s://%s/" % (parts.scheme, parts.netloc)

    def _road_bases(self, timeout=None, fetch=None):
        """“回家的路”页面上的阅读入口（按页面顺序），打不开时返回空列表。"""
        out = []
        do_get = fetch or http_get
        try:
            doc = do_get(self.road_url, self, use_cache=False, retries=0,
                         timeout=timeout or self.ROAD_TIMEOUT)
        except Exception:
            return out
        for m in self.RE_ROAD_ENTRY.finditer(doc):
            base = self._norm_base(m.group(1) or m.group(2) or "")
            if base and base not in out:
                out.append(base)
        return out

    def _probe_candidates(self):
        """按优先级列出候选阅读站（不联网）：缓存 → 当前站点 → 已验证过的镜像 → 内置候选。

        这里不再抓“回家的路”页面——那一步要联网且可能很慢，只有候选全失败后才去读。
        """
        out = []
        road = self._norm_base(self.road_url)

        def add(url):
            base = self._norm_base(url or "")
            if base and base != road and base not in out:
                out.append(base)

        try:
            cached = SETTINGS.value("sources/banshanren/base", "", type=str)
        except Exception:
            cached = ""
        add(cached)
        add(self._base)
        for b in self._known_bases:
            add(b)
        for b in self.alt_homes:
            add(b)
        return out

    def _probe_skip_reason(self, base):
        """这个候选现在不该再碰的原因：(kind, 剩余秒数)；可以直接探测返回 None。"""
        wait = host_paused_for(self._host_of(base))
        if wait > 0:
            return ("paused", wait)
        failed = self._probe_failed_at.get(base, 0.0)
        if failed and time.time() - failed < self.PROBE_FAIL_TTL:
            return ("failed", self.PROBE_FAIL_TTL - (time.time() - failed))
        return None

    def _probe_base(self, base, timeout=None, fetch=None):
        do_get = fetch or http_get
        doc = do_get(base, self, use_cache=False, retries=0,
                     timeout=timeout or self.PROBE_TIMEOUT)
        ok = self._parse_model(doc) is not None
        if ok:
            self._probe_failed_at.pop(base, None)
        return ok

    def _probe_one_safe(self, base, timeout, fetch):
        """探测一个候选站点，不抛异常；失败记入 _probe_failed_at（限流冷却由 net 统一记）。

        注意这里可能跑在探测线程池里：不能拿 _resolve_lock（解析线程正持有它等结果）。
        """
        try:
            if self._probe_base(base, timeout=timeout, fetch=fetch):
                return True
        except RateLimitError:
            return False
        except Exception:
            pass
        self._probe_failed_at[base] = time.time()
        self._forget_base(base)
        return False

    def _probe_parallel(self, bases, timeout, fetch, tried, deadline=None):
        """并发探测多个候选站点，返回第一个可用的；全部失败/超预算返回空串。"""
        bases = [b for b in bases if b]
        if not bases:
            return ""
        tried.extend(bases)
        if len(bases) == 1:
            return bases[0] if self._probe_one_safe(bases[0], timeout, fetch) else ""
        workers = min(self.PROBE_CONCURRENCY, len(bases))
        executor = ThreadPoolExecutor(max_workers=workers,
                                      thread_name_prefix="bs-probe")
        try:
            futures = {executor.submit(self._probe_one_safe, b, timeout, fetch): b
                       for b in bases}
            remaining = None
            if deadline is not None:
                remaining = max(0.05, deadline - time.time())
            try:
                for fut in as_completed(futures, timeout=remaining):
                    try:
                        ok = fut.result()
                    except Exception:
                        ok = False
                    if ok:
                        return futures[fut]
            except TimeoutError:
                pass  # 到时间预算了：还没回来的探测线程不阻塞结果
        finally:
            try:
                executor.shutdown(wait=False, cancel_futures=True)
            except TypeError:
                executor.shutdown(wait=False)
        return ""

    def _accept_base(self, base):
        changed = self._base != base
        self._base = base
        self._base_time = time.time()
        self._remember_base(base)
        try:
            SETTINGS.setValue("sources/banshanren/base", base)
        except Exception:
            pass
        if changed:
            log_note("搬山人站点已切换到 %s" % base)
        return base

    @staticmethod
    def _host_of(base):
        try:
            return (urllib.parse.urlsplit(base or "").hostname or "").lower()
        except Exception:
            return ""

    def _remember_base(self, base):
        """记住确实能用的站点；下载时多个可用镜像轮流请求，分摊限流额度。

        同时写进设置：重启后不必从可能已失效的 alt_homes（含死域名）重新试探。
        """
        base = self._norm_base(base or "")
        if not base or base == self._norm_base(self.road_url):
            return
        with self._known_lock:
            if base in self._known_bases:
                return
            self._known_bases = tuple(self._known_bases) + (base,)
            self._save_known_bases()

    def _forget_base(self, base):
        """把探测失败的站点从已验证镜像里摘掉，免得每次都先拿它去等超时。"""
        base = self._norm_base(base or "")
        if not base:
            return
        with self._known_lock:
            if base not in self._known_bases:
                return
            self._known_bases = tuple(b for b in self._known_bases if b != base)
            self._save_known_bases()

    def _reading_bases(self):
        """可用的阅读站候选（不联网）：

        优先用已验证可用的镜像（_known_bases）；一个都还没验证过时才退回 alt_homes。
        绝不把没验证过的域名塞进每章的候选列表——死域名会一路超时，下载会慢到没法用。
        """
        out = []
        road = self._norm_base(self.road_url)
        for b in [self._base] + list(self._known_bases):
            b = self._norm_base(b or "")
            if b and b not in out and b != road:
                out.append(b)
        if not out:
            for b in self.alt_homes:
                b = self._norm_base(b or "")
                if b and b not in out and b != road:
                    out.append(b)
        return out

    def _probe_other_mirrors(self, limit=2, timeout=5, deadline=None):
        """目录解析成功后，顺手探一下其它镜像能不能用（下载时轮流分摊限流额度）。

        探测很短（5 秒/个、最多 2 个）并跳过冷却/已确认失败的域名；超时就不做，
        不能为了“发现镜像”把目录请求拖成几十秒。
        """
        bases = []
        for b in [self._base] + list(self.alt_homes):
            base = self._norm_base(b or "")
            if base and base not in bases and base != self._norm_base(self.road_url):
                bases.append(base)
        fetch = http_get
        probed = 0
        for base in bases:
            if base in self._known_bases:
                continue
            if self._probe_skip_reason(base) is not None:
                continue
            if deadline is not None and time.time() >= deadline:
                break
            if probed >= limit:
                break
            probed += 1
            if self._probe_one_safe(base, timeout, fetch):
                self._remember_base(base)

    def _resolve_base(self, force=False, deadline=None):
        """返回一个当前可用的站点根地址（如 https://www.banshanren1.com/）。

        候选并发探测（单个 8 秒超时），冷却/探测失败过的域名直接跳过；整体受
        deadline 约束（默认 30 秒），不会被几个死域名串行超时拖上几分钟。
        """
        if not force and self._base and time.time() - self._base_time < self._BASE_TTL:
            return self._base
        with self._resolve_lock:
            if (not force and self._base
                    and time.time() - self._base_time < self._BASE_TTL):
                return self._base
            now = time.time()
            deadline = (now + 30.0) if deadline is None else float(deadline)
            budget = max(0.0, deadline - now)
            timeout = max(3.0, min(self.PROBE_TIMEOUT, budget / 2.0 or 3.0))
            fetch = http_get
            tried = []
            paused_left = 0.0
            usable = []
            for base in self._probe_candidates():
                reason = self._probe_skip_reason(base)
                if reason is None:
                    usable.append(base)
                    continue
                tried.append(base)
                if reason[0] == "paused":
                    paused_left = max(paused_left, reason[1])
            if usable:
                # 先单独试最高优先级那个（通常就是上次可用的站点），避免一上来就打满所有域名
                first, rest = usable[0], usable[1:]
                tried.append(first)
                if self._probe_one_safe(first, timeout, fetch):
                    return self._accept_base(first)
                if rest and time.time() < deadline:
                    base = self._probe_parallel(rest, timeout, fetch, tried, deadline=deadline)
                    if base:
                        return self._accept_base(base)
            left = deadline - time.time()
            if left > 1.0:
                road = self._road_bases(timeout=min(self.ROAD_TIMEOUT, left), fetch=fetch)
                fresh = []
                for b in road:
                    if b in tried:
                        continue
                    reason = self._probe_skip_reason(b)
                    if reason is None:
                        fresh.append(b)
                    elif reason[0] == "paused":
                        paused_left = max(paused_left, reason[1])
                if fresh and time.time() < deadline:
                    timeout2 = max(3.0, min(self.PROBE_TIMEOUT, deadline - time.time()))
                    base = self._probe_parallel(fresh, timeout2, fetch, tried,
                                                deadline=deadline)
                    if base:
                        return self._accept_base(base)
            self._base = None
            if paused_left > 0:
                raise RateLimitError(429, "站点限流冷却中", paused_left, "")
            raise SourceError(
                "搬山人站点不可用（已尝试：%s）" % ("、".join(tried) or "无候选站点"))

    @staticmethod
    def _book_id(url):
        url = url or ""
        m = re.search(r"/book/(\d+)(?:\.html)?(?:/|$)", url)
        if m:
            return m.group(1)
        m = re.search(r"(?:book-|/novel/)(\d+)", url)
        if m:
            return m.group(1)
        # banshanren2 的 slug 地址：/novel/<slug>-<id>
        m = re.search(r"/novel/(?:[^/?#]*?-)?(\d+)(?:\.html)?/?$", url)
        return m.group(1) if m else ""

    @staticmethod
    def _rebase(url, base):
        """把地址改写到当前站点（保留路径），站点换域名后旧书签仍可用。"""
        url = (url or "").strip()
        base = base or ""
        if not url or not base:
            return url
        if "://" not in url:
            return urllib.parse.urljoin(base, url)
        try:
            p = urllib.parse.urlsplit(url)
            b = urllib.parse.urlsplit(base)
            if not b.netloc:
                return url
            return urllib.parse.urlunsplit((b.scheme, b.netloc, p.path, p.query, ""))
        except Exception:
            return url

    @staticmethod
    def _chapter_cid(url):
        """取章节数字 ID：/book/7448/607737.html 或 /novel/<slug>/607737 → '607737'。"""
        try:
            path = urllib.parse.urlsplit(url or "").path
        except Exception:
            return ""
        m = re.search(r"/(\d+)(?:\.html)?/?$", path)
        return m.group(1) if m else ""

    def _chapters_from_model(self, model, base, aid=""):
        """把 model.chapters 转成 ChapterRef 列表。

        注意：详情页/阅读页里的 chapters 为了省流量只给前几章和最后一章带 t（标题），
        中间章节只有 url —— 不能因为没有标题就把它们丢掉。标题等目录页补全，补不到再
        用序号兜底。章节地址统一成 /book/{aid}/{cid}.html：这个老式路径在旧站
        （banshanren1）和新站（banshanren2，会 302 到 /novel/<slug>/{cid}）上都能打开。
        """
        out, seen = [], set()
        aid = str(aid or "")
        for ch in model.get("chapters") or []:
            if not isinstance(ch, dict):
                continue
            href = str(ch.get("url") or "").strip()
            if not href:
                continue
            full = urllib.parse.urljoin(base, href)
            cid = self._chapter_cid(href)
            if aid and cid:
                full = urllib.parse.urljoin(base, "/book/%s/%s.html" % (aid, cid))
            if full in seen:
                continue
            seen.add(full)
            out.append(ChapterRef(str(ch.get("t") or ""), full))
        return out

    @staticmethod
    def _titled_count(chapters):
        return sum(1 for ch in chapters if ch.title)

    @staticmethod
    def _merge_titles(chapters, donor):
        """用目录页的标题补全详情页里缺标题的章节（先按地址匹配，再按顺序兜底）。"""
        by_url = {ch.url: ch.title for ch in donor if ch.title}
        for i, ch in enumerate(chapters):
            if ch.title:
                continue
            title = by_url.get(ch.url, "")
            if not title and i < len(donor):
                title = donor[i].title
            if title:
                ch.title = title
        return chapters

    @staticmethod
    def _fill_missing_titles(chapters):
        for i, ch in enumerate(chapters):
            if not ch.title:
                ch.title = "第%d章" % (i + 1)
        return chapters

    def _catalog_candidates(self, base, book_url, info):
        """目录页地址：书页模型 books[aid].catalog 优先，其次按路径推导；多个镜像都试。"""
        paths = []
        if isinstance(info, dict):
            cat = info.get("catalog")
            if isinstance(cat, str) and cat.strip():
                paths.append(cat.strip())
        try:
            path = urllib.parse.urlsplit(book_url or "").path
        except Exception:
            path = ""
        m = re.search(r"/book/(\d+)(?:\.html)?/?$", path)
        if m:
            paths.append("/index/%s/" % m.group(1))
        m = re.search(r"(/novel/[^/?#]+)/?(?:catalog)?/?$", path)
        if m:
            paths.append(m.group(1) + "/catalog")
        bases = [self._norm_base(base or "")]
        for b in self._ordered_bases():
            if b not in bases:
                bases.append(b)
        out = []
        for b in bases:
            if not b:
                continue
            for p in paths:
                u = urllib.parse.urljoin(b, p)
                if u and u not in out:
                    out.append(u)
        return out

    def _fetch_catalog_chapters(self, base, book_url, info, aid, deadline=None):
        """取完整目录（含全部章节标题）；都失败返回空列表。"""
        best = []
        for cand in self._catalog_candidates(base, book_url, info):
            host = self._host_of(cand)
            if host_paused_for(host) > 0:
                continue  # 该镜像正在限流冷却，别浪费一次请求
            timeout = self.PAGE_TIMEOUT
            if deadline is not None:
                left = deadline - time.time()
                if left <= 1.0:
                    break
                timeout = max(3.0, min(self.PAGE_TIMEOUT, left))
            try:
                doc = http_get(cand, self, use_cache=False, retries=0, timeout=timeout)
            except RateLimitError:
                continue
            except Exception:
                continue
            model = self._parse_model(doc)
            if model is None:
                continue
            chapters = self._chapters_from_model(model, self._base_of_url(cand), aid)
            if not chapters:
                continue
            if self._titled_count(chapters) >= self._titled_count(best):
                best = chapters
            if self._titled_count(chapters) == len(chapters):
                break  # 全部带标题，不用再试下一个候选
        return best

    def _toc_book_model(self, book_url, bid, deadline=None):
        """取书页 model：依次尝试当前站点/已验证镜像上的地址。

        返回 (model, base, url, failure)；失败时 model 为 None，failure 记录原因：
        no_model（确实拿到了页面但没有 bs3-model）、blocked（验证/限流页）、
        paused（限流冷却剩余秒数）、err（最后一次异常）。
        """
        bases = []
        for b in [self._base] + self._reading_bases():
            b = self._norm_base(b or "")
            if b and b not in bases:
                bases.append(b)

        def recently_failed(base):
            failed = self._probe_failed_at.get(base, 0.0)
            return bool(failed) and time.time() - failed < self.PROBE_FAIL_TTL

        # 刚探测失败的域名排到后面（首页探测失败不代表书页一定打不开，仍会试，但给更短超时）
        bases.sort(key=lambda b: 1 if recently_failed(b) else 0)
        failure = {"no_model": False, "blocked": False, "paused": 0.0, "err": None}
        tried = set()
        for base in bases:
            wait = host_paused_for(self._host_of(base))
            if wait > 0:
                failure["paused"] = max(failure["paused"], wait)
                continue  # 该镜像还在限流冷却
            base_timeout = self.PROBE_TIMEOUT if recently_failed(base) else self.PAGE_TIMEOUT
            urls = []
            if bid:
                urls.append(urllib.parse.urljoin(base, "/book/%s.html" % bid))
            if book_url:
                urls.append(self._rebase(book_url, base))
            for url in urls:
                if not url or url in tried:
                    continue
                if deadline is not None and time.time() >= deadline:
                    break
                tried.add(url)
                timeout = base_timeout
                if deadline is not None:
                    timeout = max(3.0, min(base_timeout, deadline - time.time()))
                try:
                    doc = http_get(url, self, use_cache=False, retries=0, timeout=timeout)
                except RateLimitError as e:
                    failure["err"] = e
                    failure["paused"] = max(
                        failure["paused"], float(getattr(e, "retry_after", 0.0) or 0.0))
                    break  # 整个域名被限流，换下一个镜像
                except HTTPStatusError as e:
                    failure["err"] = e
                    if is_access_denied(e):
                        break  # 403：该域名在拒绝，换镜像
                    continue
                except Exception as e:
                    failure["err"] = e
                    continue
                model = self._parse_model(doc)
                if model is None:
                    if self._looks_blocked_page(doc):
                        failure["blocked"] = True
                        mark_host_rate_limited(self._host_of(base),
                                               self.BLOCKED_PAUSE, status=429)
                        break  # 该域名在给验证页，同域名其它地址不用再试
                    failure["no_model"] = True
                    log_note("搬山人目录页没有 bs3-model（%d 字节）：%s"
                             % (len(doc or ""), url))
                    continue
                self._remember_base(base)
                with self._resolve_lock:
                    if base != self._base:
                        self._base = base
                        self._base_time = time.time()
                        try:
                            SETTINGS.setValue("sources/banshanren/base", base)
                        except Exception:
                            pass
                return model, base, url, None
        return None, self._base or "", book_url, failure

    def _toc_failure_error(self, failure, url=""):
        """把 _toc_book_model 的失败原因转成对用户有意义的异常。"""
        failure = failure or {}
        if failure.get("no_model"):
            return SourceError("搬山人目录页解析失败（站点结构可能已变化）")
        if failure.get("blocked"):
            return RateLimitError(429, "站点返回了验证/限流页面，请稍后再试",
                                  self.BLOCKED_PAUSE, url)
        paused = float(failure.get("paused") or 0.0)
        if paused > 0:
            return RateLimitError(429, "站点限流冷却中", paused, url)
        err = failure.get("err")
        if isinstance(err, HTTPStatusError):
            return err
        if err is not None:
            return SourceError("搬山人目录页抓取失败：%s" % err)
        return SourceError("搬山人站点暂时不可用（目录页打不开），请稍后重试")

    def _search_bases(self, bases, query, deadline, limit=3):
        """在给定站点上尝试搜索页，返回 (model, base, empty_page, state)。

        state 记录失败原因：no_model / blocked / paused / err，供上层决定提示文案。
        """
        state = {"no_model": False, "blocked": False, "paused": 0.0, "err": None,
                 "tried": 0}
        model = None
        base = bases[0] if bases else ""
        empty_page = None  # 页面解析成功但站点说没有结果：这是空结果，不是解析失败
        for base in bases[:limit]:
            left = deadline - time.time()
            if left <= 1.0:
                break
            wait = host_paused_for(self._host_of(base))
            if wait > 0:
                state["paused"] = max(state["paused"], wait)
                continue
            url = base + "search/?" + query
            timeout = max(3.0, min(self.SEARCH_TIMEOUT, left))
            state["tried"] += 1
            try:
                doc = http_get(url, self, use_cache=False, retries=0, timeout=timeout)
            except RateLimitError as e:
                state["err"] = e
                state["paused"] = max(
                    state["paused"], float(getattr(e, "retry_after", 0.0) or 0.0))
                continue  # 换另一个镜像搜索
            except Exception as e:
                state["err"] = e
                continue
            parsed = self._parse_model(doc)
            if parsed is None:
                if self._looks_blocked_page(doc):
                    state["blocked"] = True
                    mark_host_rate_limited(self._host_of(base), self.BLOCKED_PAUSE,
                                           status=429)
                else:
                    state["no_model"] = True
                continue
            if (int(parsed.get("count") or 0) == 0
                    and int(parsed.get("total") or 0) == 0):
                empty_page = (base, parsed)
                continue
            model = parsed
            break
        return model, base, empty_page, state

    def search(self, keyword, page=1):
        page = max(1, int(page or 1))
        query = urllib.parse.urlencode({"searchkey": keyword, "p": page})
        deadline = time.time() + self.SEARCH_DEADLINE

        # 先用已知站点（上次可用的 + 已验证镜像）直接搜，不必先探测首页
        bases = self._reading_bases()
        model, base, empty_page, state = self._search_bases(bases, query, deadline)
        if model is None and empty_page is None and time.time() < deadline - 2.0:
            # 已知站点都不行：再探测一次可用站点做最后一轮
            found = ""
            try:
                found = self._resolve_base(deadline=deadline)
            except RateLimitError as e:
                state["err"] = e
                state["paused"] = max(
                    state["paused"], float(getattr(e, "retry_after", 0.0) or 0.0))
            except SourceError as e:
                state["err"] = state["err"] or e
            if found and time.time() < deadline - 1.0:
                extra = [found] + [b for b in bases if b != found]
                m2, b2, e2, s2 = self._search_bases(extra, query, deadline, limit=2)
                if m2 is not None or e2 is not None:
                    model, base, empty_page = m2, b2, e2
                for k in ("no_model", "blocked"):
                    state[k] = state[k] or s2[k]
                state["paused"] = max(state["paused"], s2["paused"])
                state["err"] = s2["err"] or state["err"]

        if model is None and empty_page is not None:
            # 所有能用的镜像都明确回了“没有结果”：当作空搜索页返回，别报成解析失败
            base, model = empty_page
        if model is None:
            if state["blocked"]:
                raise RateLimitError(429, "站点返回了验证/限流页面，请稍后再试",
                                     self.BLOCKED_PAUSE, "")
            if state["no_model"]:
                raise SourceError("搬山人搜索页解析失败（站点结构可能已变化）")
            if state["paused"] > 0:
                raise RateLimitError(429, "站点限流冷却中", state["paused"], "")
            if state["err"] is not None:
                raise SourceError("搬山人搜索失败：%s" % state["err"])
            raise SourceError("搬山人搜索失败：站点暂时不可用")

        books = model.get("books") or {}
        hits = []
        for bid in model.get("ids") or []:
            row = books.get(str(bid)) or {}
            if not isinstance(row, dict) or not row:
                continue
            title = row.get("t") or ""
            if not title:
                continue
            info = row.get("info") or ("/book/%s.html" % bid)
            hits.append(BookHit(
                title=title,
                url=urllib.parse.urljoin(base, info),
                author=row.get("a") or "",
                latest=row.get("latest") or "",
                status=row.get("s") or "",
                extra={"chapters": row.get("c") or 0,
                       "brief": (row.get("d") or "")[:80]},
            ))
        total = int(model.get("total") or 0)
        total_pages = max(1, (total + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        cur_page = int(model.get("page") or page)
        return SearchPage(hits, cur_page, total_pages)

    def toc(self, book_url):
        deadline = time.time() + self.TOC_DEADLINE
        bid = self._book_id(book_url)
        # 直接用已知站点抓书页；失败且像是网络问题（不是改版/验证页）时再探测一次
        model, base, url, failure = self._toc_book_model(book_url, bid, deadline=deadline)
        if (model is None and not failure.get("no_model") and not failure.get("blocked")
                and time.time() < deadline - 3.0):
            try:
                found = self._resolve_base(deadline=deadline)
            except Exception:
                found = ""
            if found:
                model, base, url, failure = self._toc_book_model(
                    book_url, bid, deadline=deadline)
        if model is None:
            raise self._toc_failure_error(failure, url)

        books = model.get("books") or {}
        aid = model.get("aid")
        info = books.get(str(aid)) if aid is not None else None
        if not isinstance(info, dict) or not info:
            info = next((v for v in books.values() if isinstance(v, dict)), {})
        aid_str = str(aid or info.get("i") or bid or "")
        self._last_aid = aid_str
        self._remember_base(base)
        meta = BookMeta(source_name=self.name, book_url=url)
        meta.title = str(info.get("t") or model.get("title") or "")
        meta.author = str(info.get("a") or "")
        meta.status = str(info.get("s") or "")
        meta.intro = str(info.get("d") or "")
        meta.update = str(info.get("date") or "")

        chapters = self._chapters_from_model(model, base, aid_str)
        expected = 0
        try:
            expected = int(info.get("c") or 0)
        except Exception:
            expected = 0
        meta.total_chapters = expected  # 供目录完整性自检（toccheck）比对
        # 详情页里的目录只给前几章和最后一章的标题（其余只有 url），
        # 甚至可能只给一部分；完整目录要去目录页取（全部带标题）。
        if (not chapters
                or self._titled_count(chapters) < len(chapters)
                or (expected and len(chapters) < expected)):
            catalog = self._fetch_catalog_chapters(base, url, info, aid_str,
                                                   deadline=deadline)
            if catalog:
                if (len(catalog) >= len(chapters)
                        and self._titled_count(catalog) >= self._titled_count(chapters)):
                    chapters = catalog
                else:
                    chapters = self._merge_titles(chapters, catalog)
        chapters = self._fill_missing_titles(chapters)
        if not chapters:
            raise SourceError("目录为空，站点结构可能已变化")
        if len(self._known_bases) < 2 and time.time() < deadline - 6:
            # 只有一个可用镜像时下载很容易撞限流：顺手探一下其它镜像（时间不够就不探）
            self._probe_other_mirrors(deadline=deadline)
        return meta, chapters

    def _ordered_bases(self, rotate=True):
        """阅读站候选按“轮询 + 跳过冷却中的站点”排序。

        站点限流是分域名算的（banshanren1 / banshanren2 各有独立额度），
        并发下载时把请求轮流分到多个镜像，能明显减少 429。
        rotate=False 时保持“当前站点优先”（搜索/目录用，少试错）。
        """
        bases = self._reading_bases()
        if len(bases) == 0:
            return bases
        current_first = [b for b in bases if b == self._norm_base(self._base or "")]
        others = [b for b in bases if b not in current_first]
        bases = current_first + others
        if rotate and len(bases) > 1:
            with self._rotate_lock:
                self._rotate = (self._rotate + 1) % len(bases)
                start = self._rotate
            bases = bases[start:] + bases[:start]
        # 被限流冷却中的站点排到最后（只有其它站点都失败时才会用到）
        bases.sort(key=lambda b: 0 if host_paused_for(self._host_of(b)) <= 0 else 1)
        return bases

    def diag_home(self):
        """书源诊断用的首页：当前阅读站（home 是“回家的路”，不一定是阅读站）。"""
        try:
            bases = self._ordered_bases(rotate=False)
        except Exception:
            bases = []
        return bases[0] if bases else self.home

    def _chapter_candidates(self, url):
        """章节页候选地址：原地址所在域名优先，其次其它可用镜像，最后兜底原地址。

        优先试“原始地址的域名”：断点/缺失清单里的地址来自真实抓到过的镜像，
        重启后直接从它开始，不必每个域名都等一遍超时（死域名 25 秒一次很伤）。
        正在被限流/封禁（冷却中）的域名排到最后。
        """
        out = []
        try:
            path = urllib.parse.urlsplit(url or "").path
        except Exception:
            path = ""
        cid = self._chapter_cid(url)
        m = re.search(r"/book/(\d+)/", path)
        aid = m.group(1) if m else str(getattr(self, "_last_aid", "") or "")

        url_base = self._base_of_url(url)
        bases = self._ordered_bases()
        if url_base:
            bases = [url_base] + [b for b in bases if b != url_base]
        active = [b for b in bases if host_paused_for(self._host_of(b)) <= 0]
        paused = [b for b in bases if b not in active]

        urls = []
        for base in active + paused:
            if aid and cid:
                urls.append(urllib.parse.urljoin(base, "/book/%s/%s.html" % (aid, cid)))
            urls.append(self._rebase(url, base))
        urls.append(url)  # 兜底：原始地址（可能是别的域名/旧链接）
        for u in urls:
            u = (u or "").strip()
            if u and u not in out:
                out.append(u)
        return out

    def chapter_text(self, url):
        model = None
        last_err = None
        rate_wait = 0.0
        saw_no_model = False
        saw_blocked = False
        blocked_hosts = set()  # 本次已确认被限流/拒绝的域名，同域名其它候选不再打
        for cand in self._chapter_candidates(url):
            host = (urllib.parse.urlsplit(cand).hostname or "").lower()
            if host in blocked_hosts:
                continue
            try:
                # retries=0：不要在 http_get 里为 429 自等 30 秒，直接换镜像更快
                doc = http_get(cand, self, retries=0, timeout=self.PAGE_TIMEOUT)
            except RateLimitError as e:
                last_err = e
                rate_wait = max(rate_wait, e.retry_after)
                blocked_hosts.add(host)
                continue  # 这个镜像被限流了，换下一个镜像
            except HTTPStatusError as e:
                last_err = e
                if is_access_denied(e):
                    blocked_hosts.add(host)  # 403：站点在拒绝我们，别继续打这个域名
                continue
            except Exception as e:
                last_err = e
                continue
            model = self._parse_model(doc)
            if model is not None:
                self._remember_base(self._base_of_url(cand))
                break
            model = None
            if self._looks_blocked_page(doc):
                # 拿到的不是正文页而是验证/限流页：给该域名短冷却并按限流处理（等一会儿可重试），
                # 别误报成“站点结构可能已变化”
                saw_blocked = True
                mark_host_rate_limited(host, self.BLOCKED_PAUSE, status=429)
                blocked_hosts.add(host)
            else:
                saw_no_model = True
                log_note("搬山人章节页没有 bs3-model（%d 字节）：%s"
                         % (len(doc or ""), cand))
        if model is None:
            if rate_wait > 0:
                raise RateLimitError(429, "站点限流", rate_wait, url)
            if last_err is not None and is_access_denied(last_err):
                raise last_err  # 403：如实上报“站点拒绝访问”，让上层提示用户等一会儿
            if saw_blocked:
                raise RateLimitError(429, "站点返回了验证/限流页面，请稍后再试",
                                     self.BLOCKED_PAUSE, url)
            if saw_no_model:
                raise SourceError("章节页解析失败（站点结构可能已变化）")
            raise SourceError("章节页抓取失败%s"
                              % ("：%s" % last_err if last_err is not None else ""))
        text = clean_text(fragment_to_text(model.get("text") or ""))
        if not text:
            raise SourceError("正文为空（可能需要登录）")
        return text

    def _base_of_url(self, url):
        try:
            p = urllib.parse.urlsplit(url or "")
            if p.scheme and p.netloc:
                return "%s://%s/" % (p.scheme, p.netloc)
        except Exception:
            pass
        return ""
