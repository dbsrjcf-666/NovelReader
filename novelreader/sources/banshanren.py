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
from ..net import SourceError, http_get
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
    note = ("地址自动跟随“回家的路”(banshanren.app) 匹配可用站点；"
            "搜索 /search/?searchkey=，目录/正文取自页面内嵌 bs3-model JSON，UTF-8")

    PAGE_SIZE = 24
    _BASE_TTL = 1800  # 已选站点 30 分钟内直接复用，不必每次重新探测
    _resolve_lock = threading.Lock()
    _base = None
    _base_time = 0.0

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

    def search(self, keyword, page=1):
        page = max(1, int(page or 1))
        base = self._resolve_base()
        query = urllib.parse.urlencode({"searchkey": keyword, "p": page})
        url = base + "search/?" + query
        model = None
        for attempt in range(2):
            doc = http_get(url, self, use_cache=False)
            model = self._parse_model(doc)
            if model is not None and not (
                    int(model.get("count") or 0) == 0
                    and int(model.get("total") or 0) == 0):
                break
            if attempt == 0:
                # 站点偶发返回空模型/被限流：重新挑站点再试一次
                base = self._resolve_base(force=True)
                url = base + "search/?" + query
                time.sleep(0.8)
        if model is None:
            raise SourceError("搬山人搜索页解析失败（站点结构可能已变化）")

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
        base = self._resolve_base()
        bid = self._book_id(book_url)
        url = urllib.parse.urljoin(base, "/book/%s.html" % bid) if bid else book_url
        model = self._parse_model(http_get(url, self, use_cache=False))
        if model is None and bid:
            # 旧链接的域名可能已失效：换新站点用书的数字 ID 重建地址再试
            base = self._resolve_base(force=True)
            url = urllib.parse.urljoin(base, "/book/%s.html" % bid)
            model = self._parse_model(http_get(url, self, use_cache=False))
        if model is None:
            raise SourceError("搬山人目录页解析失败（站点结构可能已变化）")

        books = model.get("books") or {}
        aid = model.get("aid")
        info = books.get(str(aid)) if aid is not None else None
        if not isinstance(info, dict) or not info:
            info = next((v for v in books.values() if isinstance(v, dict)), {})
        meta = BookMeta(source_name=self.name, book_url=url)
        meta.title = str(info.get("t") or model.get("title") or "")
        meta.author = str(info.get("a") or "")
        meta.status = str(info.get("s") or "")
        meta.intro = str(info.get("d") or "")
        meta.update = str(info.get("date") or "")

        chapters = []
        for ch in model.get("chapters") or []:
            if not isinstance(ch, dict):
                continue
            href = ch.get("url") or ""
            title = str(ch.get("t") or "").strip()
            if not href or not title:
                continue
            chapters.append(ChapterRef(title, urllib.parse.urljoin(base, href)))
        if not chapters:
            raise SourceError("目录为空，站点结构可能已变化")
        return meta, chapters

    def chapter_text(self, url):
        model = self._parse_model(http_get(url, self))
        if model is None:
            raise SourceError("章节页解析失败（站点结构可能已变化）")
        text = clean_text(fragment_to_text(model.get("text") or ""))
        if not text:
            raise SourceError("正文为空（可能需要登录）")
        return text
