"""搬山人小说网书源：从“回家的路”解析可用阅读站。"""

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from ..htmlutil import clean_text, fragment_to_text
from ..logs import log_note
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import (HTTPStatusError, RateLimitError, SourceError, host_paused_for,
                   http_get, is_access_denied)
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

    def __init__(self):
        # 这些状态放在实例上而不是类属性：多线程下载/聚合搜索同时用同一个源时不会互相踩，
        # 测试里也不必手工重置类属性。
        self._resolve_lock = threading.RLock()
        self._rotate_lock = threading.Lock()
        self._base = None
        self._base_time = 0.0
        self._known_bases = tuple(self._load_known_bases())
        self._probe_failed_at = {}  # 镜像 → 最近一次探测失败时间（避免反复试死域名）
        self._rotate = 0
        self._last_aid = ""  # 最近一次目录解析到的书号（章节 URL 没带书号时兜底）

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

    def _road_bases(self):
        """“回家的路”页面上的阅读入口（按页面顺序），打不开时返回空列表。"""
        out = []
        try:
            doc = http_get(self.road_url, self, use_cache=False, retries=1, timeout=20)
        except Exception:
            return out
        for m in self.RE_ROAD_ENTRY.finditer(doc):
            base = self._norm_base(m.group(1) or m.group(2) or "")
            if base and base not in out:
                out.append(base)
        return out

    def _candidate_bases(self):
        cands = []
        try:
            cached = SETTINGS.value("sources/banshanren/base", "", type=str)
        except Exception:
            cached = ""
        if cached:
            cands.append(cached)
        cands.extend(self._road_bases())
        for url in self.alt_homes:
            cands.append(self._norm_base(url))
        out = []
        for base in cands:
            if base and base not in out:
                out.append(base)
        return out

    def _probe_base(self, base):
        doc = http_get(base, self, use_cache=False, retries=0, timeout=15)
        return self._parse_model(doc) is not None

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
        with self._resolve_lock:
            if base in self._known_bases:
                return
            self._known_bases = tuple(self._known_bases) + (base,)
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

    def _probe_other_mirrors(self, limit=3, timeout=8):
        """目录解析成功后，顺手探一下其它镜像能不能用（下载时轮流分摊限流额度）。"""
        bases = []
        for b in list(self.alt_homes) + [self._base]:
            b = self._norm_base(b or "")
            if b and b not in bases and b != self._norm_base(self.road_url):
                bases.append(b)
        probed = 0
        now = time.time()
        for base in bases:
            if base in self._known_bases:
                continue
            if now - self._probe_failed_at.get(base, 0.0) < 1800:
                continue  # 半小时内探过且不可用，不再重复试（死域名会白等超时）
            if probed >= limit:
                break
            if host_paused_for(self._host_of(base)) > 0:
                continue
            probed += 1
            try:
                doc = http_get(base, self, use_cache=False, retries=0, timeout=timeout)
            except Exception:
                self._probe_failed_at[base] = time.time()
                continue
            if self._parse_model(doc) is not None:
                self._remember_base(base)
            else:
                self._probe_failed_at[base] = time.time()

    def _resolve_base(self, force=False):
        """返回一个当前可用的站点根地址（如 https://www.banshanren1.com/）。"""
        if not force and self._base and time.time() - self._base_time < self._BASE_TTL:
            return self._base
        with self._resolve_lock:
            if (not force and self._base
                    and time.time() - self._base_time < self._BASE_TTL):
                return self._base
            tried = []
            for base in self._candidate_bases():
                if base in tried:
                    continue
                tried.append(base)
                try:
                    if self._probe_base(base):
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
                except Exception:
                    continue
            self._base = None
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

    def _fetch_catalog_chapters(self, base, book_url, info, aid):
        """取完整目录（含全部章节标题）；都失败返回空列表。"""
        best = []
        for cand in self._catalog_candidates(base, book_url, info):
            host = self._host_of(cand)
            if host_paused_for(host) > 0:
                continue  # 该镜像正在限流冷却，别浪费一次请求
            try:
                doc = http_get(cand, self, use_cache=False, retries=0, timeout=25)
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

    def _toc_book_model(self, book_url, bid):
        """取书页 model：依次尝试当前站点/候选站点上的地址，返回 (model, base, url)。"""
        bases = []
        for b in [self._base] + self._candidate_bases():
            b = self._norm_base(b or "")
            if b and b not in bases:
                bases.append(b)
        tried = set()
        for base in bases:
            if host_paused_for(self._host_of(base)) > 0:
                continue  # 该镜像还在限流冷却
            urls = []
            if bid:
                urls.append(urllib.parse.urljoin(base, "/book/%s.html" % bid))
            if book_url:
                urls.append(self._rebase(book_url, base))
            for url in urls:
                if not url or url in tried:
                    continue
                tried.add(url)
                try:
                    doc = http_get(url, self, use_cache=False, retries=0, timeout=25)
                except RateLimitError:
                    break  # 整个域名被限流，换下一个镜像
                except HTTPStatusError as e:
                    if is_access_denied(e):
                        break  # 403：该域名在拒绝，换镜像
                    continue
                except Exception:
                    continue
                model = self._parse_model(doc)
                if model is None:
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
                return model, base, url
        return None, self._base or "", book_url

    def search(self, keyword, page=1):
        page = max(1, int(page or 1))
        query = urllib.parse.urlencode({"searchkey": keyword, "p": page})
        bases = []
        last_err = None
        try:
            base = self._resolve_base()
            if base:
                bases.append(base)
        except SourceError as e:
            last_err = e
        for b in self._reading_bases():
            if b not in bases:
                bases.append(b)
        if not bases:
            raise SourceError("搬山人站点不可用%s"
                              % ("：%s" % last_err if last_err else ""))
        model = None
        base = bases[0]
        for attempt in range(2):
            for base in bases[:2]:
                url = base + "search/?" + query
                try:
                    doc = http_get(url, self, use_cache=False, retries=1)
                except RateLimitError as e:
                    last_err = e
                    continue  # 换另一个镜像搜索
                except Exception as e:
                    last_err = e
                    continue
                model = self._parse_model(doc)
                if model is not None and not (
                        int(model.get("count") or 0) == 0
                        and int(model.get("total") or 0) == 0):
                    break
                model = None
            if model is not None:
                break
            if attempt == 0:
                # 全部镜像都失败：重新探测一遍站点再试
                try:
                    base = self._resolve_base(force=True)
                    bases = [base] + [b for b in bases if b != base]
                except SourceError as e:
                    last_err = e
                    break
                time.sleep(0.8)
        if model is None:
            raise SourceError("搬山人搜索页解析失败（站点结构可能已变化）%s"
                              % ("：%s" % last_err if last_err else ""))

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
        bid = self._book_id(book_url)
        try:
            self._resolve_base()
        except Exception:
            pass  # 解析不出来也继续：_toc_book_model 会自己遍历候选站点
        model, base, url = self._toc_book_model(book_url, bid)
        if model is None:
            raise SourceError("搬山人目录页解析失败（站点结构可能已变化）")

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
            catalog = self._fetch_catalog_chapters(base, url, info, aid_str)
            if catalog:
                if (len(catalog) >= len(chapters)
                        and self._titled_count(catalog) >= self._titled_count(chapters)):
                    chapters = catalog
                else:
                    chapters = self._merge_titles(chapters, catalog)
        chapters = self._fill_missing_titles(chapters)
        if not chapters:
            raise SourceError("目录为空，站点结构可能已变化")
        if len(self._known_bases) < 2:
            # 只有一个可用镜像时下载很容易撞限流：顺手探一下其它镜像
            self._probe_other_mirrors()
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
        blocked_hosts = set()  # 本次已确认被限流/拒绝的域名，同域名其它候选不再打
        for cand in self._chapter_candidates(url):
            host = (urllib.parse.urlsplit(cand).hostname or "").lower()
            if host in blocked_hosts:
                continue
            try:
                doc = http_get(cand, self, retries=1, timeout=25)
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
        if model is None:
            if rate_wait > 0:
                raise RateLimitError(429, "站点限流", rate_wait, url)
            if last_err is not None and is_access_denied(last_err):
                raise last_err  # 403：如实上报“站点拒绝访问”，让上层提示用户等一会儿
            raise SourceError("章节页解析失败（站点结构可能已变化）%s"
                              % ("：%s" % last_err if last_err else ""))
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
