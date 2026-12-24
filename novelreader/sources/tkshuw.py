"""天空书屋（tkshuw）书源。"""

import html
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from ..htmlutil import clean_text, fragment_to_text, slice_element, slice_until, strip_tags
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import SourceError, http_get

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class TkshuwSource(BookSource):
    """m.tkshuw.com：搜索单页返回，全部章节在 /nf_{id}/all.html 一页列出。"""

    key = "tkshuw"
    name = "天空书屋（内置）"
    home = "https://m.tkshuw.com"
    alt_home = "https://www.tkshuw.com"  # 备用域名，主站 503 时兜底
    _preferred_origin = None  # 记住上次成功的域名，减少无效重试
    encoding = None
    referer = "https://m.tkshuw.com/"
    supports_paging = False
    note = "搜索单页返回，全部章节在 /all.html，UTF-8（站点限流较紧，并发已压低）"
    concurrency = 3  # 该站 CDN 对突发更敏感，并发压低一些

    RE_HIT = re.compile(
        r'<div class="s_list">\s*<a href="(/nf_\d+/)"[^>]*?(?:title="([^"]*)")?[^>]*>(.*?)</a>'
        r'\s*/\s*([^<]*)</div>', re.S)
    # 电脑版 www 的搜索结果是 <table class="search-list"> 每行一本书
    RE_PC_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
    RE_PC_LINK = re.compile(r'<a[^>]*\bhref="(/nf_\d+/)"[^>]*>(.*?)</a>', re.S)
    RE_BOOK_ID = re.compile(r"/nf_(\d+)/")
    RE_PAGE_PATH = re.compile(r"/(\d+)(?:_(\d+))?\.html$")
    RE_PB_NEXT = re.compile(
        r'<a[^>]*\bid="pb_next"[^>]*\bhref="([^"]+)"'
        r'|<a[^>]*\bhref="([^"]+)"[^>]*\bid="pb_next"', re.I)

    def _parse_hits(self, doc, origin):
        hits = []
        seen = set()
        for m in self.RE_HIT.finditer(doc):
            href, tip, title, author = m.groups()
            title = strip_tags(title)
            if not title or href in seen:
                continue
            seen.add(href)
            latest = ""
            if tip and "最新章节" in tip:
                latest = tip.split("最新章节", 1)[1].lstrip("：: ")
            hits.append(BookHit(
                title=title,
                url=urllib.parse.urljoin(origin, href),
                author=strip_tags(author or ""),
                latest=latest,
            ))
        if hits:
            return hits
        table = re.search(r'<table[^>]*class="search-list"[^>]*>(.*?)</table>',
                          doc, re.S)
        if not table:
            return hits
        for tr in self.RE_PC_ROW.findall(table.group(1)):
            links = self.RE_PC_LINK.findall(tr)
            if not links:
                continue
            href, title_html = links[0]
            title = strip_tags(title_html)
            if not title or href in seen:
                continue
            seen.add(href)
            latest = strip_tags(links[1][1]) if len(links) > 1 else ""
            tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
            author = strip_tags(tds[-1]) if tds else ""
            hits.append(BookHit(
                title=title,
                url=urllib.parse.urljoin(origin, href),
                author=author,
                latest=latest,
            ))
        return hits

    def search(self, keyword, page=1):
        q = urllib.parse.quote(keyword)
        # m 站（手机版）与 www 电脑版模板不同，都会被“频率过快，请10秒后再试”
        # 的软限流页拦截；命中限流页就换站点，两个都被限流则按提示等 11 秒重试。
        for attempt in range(3):
            limited = False
            for origin in (self.home, self.alt_home):
                url = "%s/search.html?nf=%s" % (origin, q)
                try:
                    doc = http_get(url, self, use_cache=False)
                except SourceError:
                    continue
                hits = self._parse_hits(doc, origin)
                if hits:
                    return SearchPage(hits, 1, 1)
                if "频率过快" in doc:
                    limited = True
            if not limited:
                break  # 真的没有结果，而不是被限流
            if attempt < 2:
                time.sleep(11)
        return SearchPage([], 1, 1)

    def toc(self, book_url):
        m = self.RE_BOOK_ID.search(book_url)
        if not m:
            raise SourceError("无法识别书籍编号，请从搜索结果进入")
        book_id = m.group(1)
        book_page = "%s/nf_%s/" % (self.home, book_id)

        meta = BookMeta(source_name=self.name, book_url=book_page)
        try:
            # 详情页只用来取书名/作者，失败不影响下载，因此不重试
            doc = http_get(book_page, self, retries=0, timeout=20)
            meta.title = self._og(doc, "og:novel:book_name") or ""
            meta.author = self._og(doc, "og:novel:author") or ""
            meta.status = self._og(doc, "og:novel:status") or ""
            meta.update = self._og(doc, "og:novel:update_time") or ""
        except SourceError:
            doc = ""

        chapters = []
        all_doc = self._fetch_all_pages(book_id)
        if all_doc:
            area = slice_element(all_doc, r'<(div)[^>]*class="directoryArea"[^>]*>')
            for m2 in re.finditer(r'<a href="(/nf_%s/\d+\.html)"[^>]*>(.*?)</a>' % book_id,
                                  area or all_doc, re.S):
                chapters.append(ChapterRef(strip_tags(m2.group(2)),
                                           urllib.parse.urljoin(self.home, m2.group(1))))
        if not chapters and doc:
            area = slice_element(doc, r'<(div)[^>]*class="directoryArea"[^>]*>')
            for m2 in re.finditer(r'<a href="(/nf_%s/\d+\.html)"[^>]*>(.*?)</a>' % book_id,
                                  area or "", re.S):
                chapters.append(ChapterRef(strip_tags(m2.group(2)),
                                           urllib.parse.urljoin(self.home, m2.group(1))))
            if chapters:
                raise SourceError("只取到前 %d 章（全部章节页解析失败）" % len(chapters))
        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")
        return meta, chapters

    def _fetch_all_pages(self, book_id):
        """取整本目录页 /nf_{id}/all.html：主站与 www 交替尝试，最多 3 轮。"""
        path = "/nf_%s/all.html" % book_id
        origins = [self.home, self.alt_home]
        if self._preferred_origin in origins:
            origins = [self._preferred_origin] + [o for o in origins if o != self._preferred_origin]
        for attempt in range(3):
            origin = origins[attempt % len(origins)]
            try:
                doc = http_get(origin + path, self, retries=0, timeout=40)
                if 'directoryArea' in doc:
                    self._preferred_origin = origin
                    return doc
            except SourceError:
                pass
            time.sleep(1.5)  # CDN 抖动通常只有几秒，稍等再换域名
        return ""

    def _og(self, doc, prop):
        m = re.search(r'<meta[^>]*property="%s"[^>]*content="([^"]*)"' % re.escape(prop), doc, re.I)
        if not m:
            m = re.search(r'<meta[^>]*content="([^"]*)"[^>]*property="%s"' % re.escape(prop), doc, re.I)
        return html.unescape(m.group(1)).strip() if m else ""

    def _fetch_chapter_page(self, url):
        """主站与 www 站互为备份：某个域名 503/超时时立刻换另一个再试。"""
        path = url.split(".com", 1)[-1]
        origins = [self.home, self.alt_home]
        if self._preferred_origin in origins:
            origins = [self._preferred_origin] + [o for o in origins if o != self._preferred_origin]
        last_err = None
        for _round in range(2):
            for origin in origins:
                try:
                    doc = http_get(origin + path, self, retries=0, timeout=30)
                    self._preferred_origin = origin
                    return doc
                except SourceError as e:
                    last_err = e
        raise last_err or SourceError("章节页抓取失败")

    def chapter_text(self, url):
        # 长章节会拆页：23.html → 23_2.html → …，每页底部 pb_next 指向下一页，
        # 直到指向另一章（如 /nf_383935.html 或 24.html）为止。
        parts = []
        seen = set()
        cur = url
        for _ in range(60):
            if cur in seen:
                break
            seen.add(cur)
            doc = self._fetch_chapter_page(cur)
            # #htmlContent 末尾又塞了一个 .chapter-page-btn（上一章/目录/下一章），先截掉
            frag = slice_until(doc, r'<(div)[^>]*\bid="htmlContent"[^>]*>',
                               r'<div class="chapter-page-btn"')
            if frag is None:
                frag = slice_element(doc, r'<(div)[^>]*\bid="htmlContent"[^>]*>')
            text = clean_text(fragment_to_text(frag))
            if text:
                parts.append(text)
            m = self.RE_PAGE_PATH.search(urllib.parse.urlparse(cur).path or cur)
            if not m:
                break
            chapter_no = m.group(1)
            page_no = int(m.group(2) or 1)
            nm = self.RE_PB_NEXT.search(doc)
            nxt = (nm.group(1) or nm.group(2)) if nm else ""
            if not nxt:
                break
            nxt_url = urllib.parse.urljoin(cur, nxt)
            nm2 = self.RE_PAGE_PATH.search(urllib.parse.urlparse(nxt_url).path)
            if (not nm2 or nm2.group(1) != chapter_no
                    or int(nm2.group(2) or 1) != page_no + 1):
                break
            cur = nxt_url
        if not parts:
            raise SourceError("正文为空（可能需要验证）")
        return "\n\n".join(parts)
