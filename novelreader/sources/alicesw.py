"""爱丽丝小说网（alicesw）书源。

站点说明（实测）：
- 搜索 GET /search/?q=<关键词>&page=N，每页 12 条，`data-total` 给出总条数；
  **搜索有严格限流**：同一 IP 约 10 秒只能搜一次，超了返回 429 + Retry-After（秒）。
- 书籍页 /book/<id>.html 给出书名/作者/状态/字数/章数/简介/更新时间；
- 目录分页 /index/<id>/?page=N，每页 50 章，页脚 `<span>1 / 42</span>` 给出总页数；
- 正文页 /book/<id>/<cid>.html，按约 1000 字分页，续页是 <cid>_2.html …，
  用页内 <a id="linkNext"> 指向下一页（指向 <cid>_N.html 才是同章续页，
  指向下一个 cid 就是下一章）。正文在 div.reading-text 里。
- 章节页并发过高会被站点 nginx 直接 403（约 10 次/秒的突发），所以并发压到 2、
  同域名请求间隔调大一点；搜索 429 在 search 里自己等 Retry-After 再重试。
- 主域名 www.alicesw.cc（繁体），镜像 www.ailisi.org（简体），同一本书的 id /
  章节 id 完全一致，可以做镜像切换。
"""

import html
import re
import time
import urllib.parse
from ..htmlutil import (clean_text, fragment_to_text, meta_content, slice_element,
                        strip_tags)
from ..logs import log_note
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import RateLimitError, SourceError, http_get, notify_wait

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class AliceswSource(BookSource):
    """爱丽丝小说网：搜索严格限流（约 10 秒一次），目录分页，正文按 ~1000 字分页。"""

    key = "alicesw"
    name = "爱丽丝小说网（内置）"
    home = "https://www.alicesw.cc"
    encoding = "utf-8"
    referer = "https://www.alicesw.cc/"
    supports_paging = True
    concurrency = 2          # 章节页突发并发太高会被 nginx 403，压到 2 个并发
    request_interval = 0.45  # 同域名请求间隔下限（秒）
    timeout = 8.0            # 其它路径（如书源诊断首页）的默认请求超时
    note = ("GET /search/?q=&page= 搜索（同 IP 约 10 秒一次，429 带 Retry-After）；"
            "目录 /index/<id>/?page=（每页 50 章）；正文 /book/<id>/<cid>.html 按页拆分，"
            "续页 <cid>_2.html 需要拼起来；章节页并发压到 2 避免触发 403")

    PAGE_SIZE = 12        # 搜索结果每页条数
    TOC_PAGE_SIZE = 50    # 目录每页章数
    SEARCH_TIMEOUT = 8.0   # 单次搜索请求超时（秒）
    SEARCH_WAIT = 20.0     # 搜索 429 时最多等多久再重试（秒）
    PAGE_TIMEOUT = 12.0    # 书页 / 目录页 / 正文页单次请求超时（秒）
    MAX_TOC_PAGES = 400
    MAX_CHAPTER_PAGES = 30  # 单章最多拼接多少个续页

    RE_ARTICLE = re.compile(
        r'<article[^>]*class="bl-book[^"]*"[^>]*>(.*?)</article>', re.S)
    RE_ARTICLE_TITLE = re.compile(
        r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*title="([^"]*)"', re.S)
    RE_ARTICLE_LINK = re.compile(
        r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S)
    RE_ARTICLE_AUTHOR = re.compile(
        r'<p[^>]*class="bl-meta"[^>]*>\s*<a[^>]*>([^<]+)</a>', re.S)
    RE_ARTICLE_META = re.compile(
        r'<p[^>]*class="bl-meta"[^>]*>(.*?)</p>', re.S)
    RE_ARTICLE_INTRO = re.compile(
        r'<p[^>]*class="bl-intro[^"]*"[^>]*>(.*?)</p>', re.S)
    RE_INDEX_TOTAL_PAGES = re.compile(r"<span>\s*\d+\s*/\s*(\d+)\s*</span>")
    RE_NEXT_LINK = re.compile(r'<a\b[^>]*\bid="linkNext"[^>]*>', re.I)
    RE_HREF = re.compile(r'\bhref="([^"]+)"')

    # ---------- 通用工具 ----------

    def _home_base(self):
        return str(getattr(self, "home", "") or "").rstrip("/")

    @staticmethod
    def _rebase(url, base):
        """把地址改写到当前主域名（镜像切换后旧地址仍可用）。"""
        url = str(url or "").strip()
        base = str(base or "").strip()
        if not url:
            return url
        if "://" not in url:
            return urllib.parse.urljoin(base.rstrip("/") + "/", url)
        if not base:
            return url
        try:
            p = urllib.parse.urlsplit(url)
            b = urllib.parse.urlsplit(base)
            if b.scheme and b.netloc and p.netloc and p.netloc != b.netloc:
                return urllib.parse.urlunsplit(
                    (b.scheme, b.netloc, p.path, p.query, ""))
        except Exception:
            pass
        return url

    @staticmethod
    def _book_id(url):
        m = re.search(r"/book/(\d+)(?:\.html)?(?:/|$)", str(url or ""))
        if m:
            return m.group(1)
        m = re.search(r"/index/(\d+)", str(url or ""))
        return m.group(1) if m else ""

    @staticmethod
    def _normalize_status(text):
        text = str(text or "").strip()
        if not text:
            return ""
        if "完" in text:
            return "完结"
        if "連" in text or "连" in text:
            return "连载"
        return text

    @staticmethod
    def _chapter_key(url):
        """从 /book/<bid>/<cid>.html（或 <cid>_2.html）里取 (bid, cid)。"""
        try:
            path = urllib.parse.urlsplit(str(url or "")).path
        except Exception:
            return "", ""
        m = re.search(r"/book/(\d+)/(\d+)", path)
        if not m:
            return "", ""
        return m.group(1), m.group(2)

    # ---------- 搜索 ----------

    def _search_doc(self, url):
        """抓搜索页：429 时限流自等 Retry-After 重试一次（同 IP 约 10 秒一次）。"""
        for attempt in range(2):
            try:
                return http_get(url, self, use_cache=False, retries=0,
                                timeout=self.SEARCH_TIMEOUT)
            except RateLimitError as e:
                wait = float(getattr(e, "retry_after", 0.0) or 0.0)
                if attempt == 0 and wait <= self.SEARCH_WAIT:
                    pause = max(1.0, wait) + 0.5
                    notify_wait("站点限流（HTTP 429），约 %d 秒后重试…"
                                % max(1, int(pause + 0.999)))
                    time.sleep(pause)
                    continue
                raise
        raise SourceError("爱丽丝搜索失败：站点限流，请稍后再试")

    def search(self, keyword, page=1):
        page = max(1, int(page or 1))
        base = self._home_base()
        url = "%s/search/?%s" % (
            base, urllib.parse.urlencode({"q": keyword, "page": page}))
        doc = self._search_doc(url)
        hits = []
        for block in self.RE_ARTICLE.findall(doc or ""):
            tm = self.RE_ARTICLE_TITLE.search(block)
            if tm:
                href, title = tm.group(1), html.unescape(tm.group(2))
            else:
                tm = self.RE_ARTICLE_LINK.search(block)
                if not tm:
                    continue
                href, title = tm.group(1), strip_tags(tm.group(2))
            title = strip_tags(title)
            if not title:
                continue
            author = ""
            am = self.RE_ARTICLE_AUTHOR.search(block)
            if am:
                author = strip_tags(am.group(1))
            status = ""
            mm = self.RE_ARTICLE_META.search(block)
            if mm:
                parts = [p.strip() for p in
                         re.split(r"[·•]", strip_tags(mm.group(1))) if p.strip()]
                for part in parts:
                    st = self._normalize_status(part)
                    if st in ("连载", "完结"):
                        status = st
                        break
            intro = ""
            im = self.RE_ARTICLE_INTRO.search(block)
            if im:
                intro = strip_tags(im.group(1))[:120]
            hits.append(BookHit(
                title=title,
                url=self._rebase(urllib.parse.urljoin(base + "/", href), base),
                author=author, status=status,
                extra={"brief": intro},
            ))
        total = 0
        tm2 = re.search(r'data-total="(\d+)"', doc or "")
        if tm2:
            try:
                total = int(tm2.group(1))
            except ValueError:
                total = 0
        if total > 0:
            total_pages = max(1, (total + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        else:
            pm = self.RE_INDEX_TOTAL_PAGES.search(doc or "")
            total_pages = int(pm.group(1)) if pm else 1
            if total_pages < 1:
                total_pages = 1
        return SearchPage(hits, page, total_pages)

    # ---------- 目录 ----------

    def _parse_book_page(self, doc, url):
        meta = BookMeta(source_name=self.name, book_url=url)
        tm = re.search(r'<div[^>]*class="ref-book-title"[^>]*>\s*<h1[^>]*>(.*?)</h1>',
                       doc or "", re.S)
        if not tm:
            tm = re.search(r"<h1[^>]*>(.*?)</h1>", doc or "", re.S)
        if tm:
            meta.title = strip_tags(tm.group(1))
        am = re.search(r'<a[^>]*class="ref-book-author"[^>]*>(.*?)</a>', doc or "",
                       re.S)
        if am:
            meta.author = strip_tags(am.group(1))
        info_m = re.search(
            r'<a[^>]*href="/list/\?category=\d+"[^>]*>[^<]*</a>'
            r'((?:\s*<span>[^<]*</span>)+)', doc or "")
        expected = 0
        status = ""
        if info_m:
            for span in re.findall(r"<span>([^<]*)</span>", info_m.group(1)):
                text = html.unescape(span).strip()
                if "章" in text:
                    cm = re.search(r"\d+", text)
                    if cm:
                        expected = int(cm.group(0))
                elif self._normalize_status(text) in ("完结", "连载"):
                    status = self._normalize_status(text)
        meta.status = status
        um = re.search(r"<span>\s*更新\s*</span>\s*<strong>(.*?)</strong>",
                       doc or "", re.S)
        if um:
            meta.update = strip_tags(um.group(1))
        frag = slice_element(doc or "", r'<(div)[^>]*class="intro-prose"[^>]*>')
        if frag:
            meta.intro = clean_text(fragment_to_text(frag))[:1500]
        else:
            desc = meta_content(doc or "", "og:description")
            if desc:
                meta.intro = clean_text(fragment_to_text(desc))[:1500]
        meta.total_chapters = expected
        return meta

    def _add_index_chapters(self, doc, base, chapters, seen):
        """解析一页目录，返回被站点标记为“暂不可读”（没有链接）的章节数。"""
        grid = slice_element(doc or "", r'<(div)[^>]*class="chapter-grid"[^>]*>')
        body = grid if grid is not None else (doc or "")
        locked = 0
        for m in re.finditer(
                r'<a\b[^>]*\baria-disabled="true"[^>]*>(.*?)</a>', body, re.S):
            if re.search(r'<span[^>]*class="chapter-title"', m.group(1) or ""):
                locked += 1
        for m in re.finditer(
                r'<a[^>]*href="(/book/\d+/\d+\.html)"[^>]*>(.*?)</a>', body, re.S):
            href, inner = m.groups()
            title = ""
            tm = re.search(
                r'<span[^>]*class="chapter-title"[^>]*>(.*?)</span>', inner, re.S)
            if tm:
                title = strip_tags(tm.group(1))
            if not title:
                tm = re.search(
                    r'<span[^>]*class="chapter-title"[^>]*title="([^"]*)"', inner)
                if tm:
                    title = html.unescape(tm.group(1))
            if not title:
                title = strip_tags(inner)
            url = self._rebase(urllib.parse.urljoin(base + "/", html.unescape(href)),
                               base)
            if url in seen:
                continue
            seen.add(url)
            chapters.append(ChapterRef(title, url))
        return locked

    def toc(self, book_url):
        base = self._home_base()
        url = self._rebase(book_url, base)
        doc = http_get(url, self, use_cache=False, retries=0,
                       timeout=self.PAGE_TIMEOUT)
        meta = self._parse_book_page(doc, url)
        bid = self._book_id(url)
        if not bid:
            m = re.search(r"/index/(\d+)/", doc or "")
            bid = m.group(1) if m else ""
        if not bid:
            raise SourceError("无法识别书籍编号（站点结构可能已变化）")

        chapters = []
        seen = set()
        locked = 0
        page_no = 1
        total_pages = 1
        while page_no <= total_pages and page_no <= self.MAX_TOC_PAGES:
            page_url = "%s/index/%s/?page=%d" % (base, bid, page_no)
            page_doc = http_get(page_url, self, use_cache=False, retries=0,
                                timeout=self.PAGE_TIMEOUT)
            if page_no == 1:
                pm = self.RE_INDEX_TOTAL_PAGES.search(page_doc or "")
                if pm:
                    total_pages = max(1, int(pm.group(1)))
                elif meta.total_chapters:
                    total_pages = max(
                        1, (meta.total_chapters + self.TOC_PAGE_SIZE - 1)
                        // self.TOC_PAGE_SIZE)
            locked += self._add_index_chapters(page_doc, base, chapters, seen)
            page_no += 1
        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")
        if (locked and meta.total_chapters
                and len(chapters) + locked >= meta.total_chapters):
            # 站点把部分章节标成 aria-disabled（没有链接，正文抓不到）：
            # 这些章按“不可读”跳过，不应当让目录自检误报“不完整”（否则目录缓存也会被拒写）
            log_note("爱丽丝《%s》有 %d 章被站点标记为暂不可读（aria-disabled），已跳过"
                     % (meta.title or url, locked))
            meta.total_chapters = len(chapters)
        return meta, chapters

    # ---------- 正文 ----------

    @staticmethod
    def _reading_fragment(doc):
        return slice_element(doc or "", r'<(div)[^>]*class="reading-text"[^>]*>')

    def _next_page_url(self, doc, base, bid, cid):
        """同章续页（<cid>_N.html）的地址；指向下一章/没有下一页时返回空串。"""
        m = self.RE_NEXT_LINK.search(doc or "")
        if not m:
            return ""
        hm = self.RE_HREF.search(m.group(0))
        if not hm:
            return ""
        nxt = self._rebase(
            urllib.parse.urljoin(base + "/", html.unescape(hm.group(1))), base)
        try:
            path = urllib.parse.urlsplit(nxt).path
        except Exception:
            return ""
        if re.search(r"/book/%s/%s_\d+\.html$" % (re.escape(bid), re.escape(cid)),
                     path):
            return nxt
        return ""

    def chapter_text(self, url):
        base = self._home_base()
        first = self._rebase(url, base)
        bid, cid = self._chapter_key(first)
        parts = []
        seen = set()
        cur = first
        pages = 0
        while cur and cur not in seen and pages < self.MAX_CHAPTER_PAGES:
            seen.add(cur)
            pages += 1
            doc = http_get(cur, self, use_cache=False, retries=0,
                           timeout=self.PAGE_TIMEOUT)
            frag = self._reading_fragment(doc)
            if frag is None:
                raise SourceError("正文解析失败（站点结构可能已变化）")
            text = clean_text(fragment_to_text(frag))
            if text:
                parts.append(text)
            cur = self._next_page_url(doc, base, bid, cid)
        if not parts:
            raise SourceError("正文为空（可能需要登录或站点结构已变化）")
        return "\n".join(parts)
