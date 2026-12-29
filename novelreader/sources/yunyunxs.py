"""云云小说网（yunyunxs）书源。

站点结构（GBK）：
  搜索  POST {home}/search.php  type=articlename&s=<关键词>
        → #newscontent .l ul li（span.s2 书名+链接 /works/<书号>/、span.s3 最新章、span.s4 作者）
  目录  GET  {home}/infos/<书号>/        每页 100 章，翻页 /infos/<书号>/p<页>.html
        书籍页 {home}/works/<书号>/ 给出书名/作者/状态/简介
  正文  GET  {home}/infos/<书号>/<章节号>.html → div#booktxt
        长章节拆页：<章节号>_2.html、_3.html…（rel="next" 指向下一页 / 下一章）
"""

import re
import urllib.parse
from ..htmlutil import clean_text, fragment_to_text, slice_element, strip_tags
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import SourceError, http_get, http_post_text

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class YunyunxsSource(BookSource):
    """www.yunyunxs.com：GBK 站点，搜索走 POST，目录每页 100 章。"""

    key = "yunyunxs"
    name = "云云小说网（内置）"
    home = "http://www.yunyunxs.com"
    encoding = "gbk"
    referer = "http://www.yunyunxs.com/"
    supports_paging = False
    concurrency = 3
    note = ("GBK 站点；搜索 POST /search.php，目录 /infos/<书号>/ 每页 100 章（p2.html 翻页），"
            "正文在 div#booktxt，长章节分 _2/_3 续页")

    MAX_TOC_PAGES = 60   # 目录最多翻多少页（每页 100 章）
    MAX_CHAPTER_PAGES = 20  # 一章最多拼多少续页

    RE_WORKS = re.compile(r"/works/(\d+)/")
    RE_CHAPTER_URL = re.compile(r"^/infos/(\d+)/(\d+)(?:_(\d+))?\.html$")
    RE_HIT = re.compile(
        r'<li>\s*<span class="s2">\s*<a href="([^"]+)"[^>]*>(.*?)</a>\s*</span>'
        r'(?:.*?<span class="s4">(.*?)</span>)?', re.S)

    # 站点在正文前插入的收藏提示，以及章节页上的“本章完”之类
    _NOISE = (
        re.compile(r"^提示您：.*$"),
        re.compile(r"^.*云云小说网.*$"),
    )

    # ---------- 搜索 ----------

    def search(self, keyword, page=1):
        doc = http_post_text(
            "%s/search.php" % self.home,
            {"type": "articlename", "s": keyword},
            self, form_encoding="gbk", timeout=25, encoding="gbk")
        area = slice_element(doc or "", r'<(div)[^>]*id="newscontent"[^>]*>') or doc or ""
        hits = []
        seen = set()
        for block in re.findall(r"<li>(.*?)</li>", area, re.S):
            m = re.search(r'<span class="s2">\s*<a href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            if not m:
                continue
            url = urllib.parse.urljoin(self.home, m.group(1))
            title = strip_tags(m.group(2))
            if not title or url in seen:
                continue
            seen.add(url)
            latest = self._span(block, "s3")
            author = self._span(block, "s4")
            hits.append(BookHit(title=title, url=url, author=author, latest=latest))
        return SearchPage(hits, 1, 1)

    @staticmethod
    def _span(block, cls):
        m = re.search(r'<span class="%s">(.*?)</span>' % cls, block or "", re.S)
        return strip_tags(m.group(1)) if m else ""

    # ---------- 目录 ----------

    def toc(self, book_url):
        m = self.RE_WORKS.search(book_url or "") or re.search(r"/infos/(\d+)/", book_url or "")
        if not m:
            raise SourceError("无法识别书籍编号，请从搜索结果进入")
        book_id = m.group(1)

        meta = BookMeta(source_name=self.name, book_url=book_url)
        try:
            info_doc = http_get("%s/works/%s/" % (self.home, book_id), self,
                                retries=0, timeout=20)
        except SourceError:
            info_doc = ""
        self._parse_info(meta, info_doc)

        chapters = []
        seen = set()
        for page_no in range(1, self.MAX_TOC_PAGES + 1):
            path = "/infos/%s/" % book_id if page_no == 1 else "/infos/%s/p%d.html" % (book_id, page_no)
            try:
                doc = http_get(self.home + path, self, retries=1 if page_no == 1 else 0,
                               timeout=25)
            except SourceError:
                if page_no == 1:
                    raise
                break
            added = self._parse_chapters(doc, book_id, chapters, seen)
            if not added:
                break
            if page_no > 1 and ('/infos/%s/p%d.html"' % (book_id, page_no + 1)) not in doc:
                break
        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")
        return meta, chapters

    def _parse_info(self, meta, doc):
        if not doc:
            return
        info = re.search(r'<div[^>]*id="info"[^>]*>(.*?)</div>', doc, re.S)
        block = info.group(1) if info else doc
        meta.title = strip_tags(re.search(r"<h1[^>]*>(.*?)</h1>", block, re.S).group(1)) \
            if re.search(r"<h1[^>]*>(.*?)</h1>", block, re.S) else ""
        for line in re.findall(r"<p[^>]*>(.*?)</p>", block, re.S):
            text = strip_tags(line)
            if text.startswith("作者"):
                meta.author = re.sub(r"^作者\s*[：:]\s*", "", text)
            elif text.startswith("状态"):
                meta.status = re.sub(r"^状态\s*[：:]\s*", "", text)
            elif text.startswith("日期"):
                meta.update = re.sub(r"^日期\s*[：:]\s*", "", text)
        intro = re.search(r'<div[^>]*id="intro"[^>]*>(.*?)</div>', doc, re.S)
        if intro:
            meta.intro = re.sub(r"^.*?简介\s*[：:]\s*", "", strip_tags(intro.group(1))).strip()

    def _parse_chapters(self, doc, book_id, chapters, seen):
        area = slice_element(doc or "", r'<(div)[^>]*id="list"[^>]*>') or doc or ""
        added = 0
        for href, title in re.findall(
                r'<a[^>]*href="(/infos/%s/\d+\.html)"[^>]*title="([^"]*)"' % book_id,
                area, re.S):
            url = self.home + href
            name = strip_tags(title) or href
            if url in seen:
                continue
            seen.add(url)
            chapters.append(ChapterRef(name, url))
            added += 1
        return added

    # ---------- 正文 ----------

    def chapter_text(self, url):
        parts = []
        seen = set()
        cur = url
        for _ in range(self.MAX_CHAPTER_PAGES):
            if cur in seen:
                break
            seen.add(cur)
            doc = http_get(cur, self, timeout=25)
            frag = slice_element(doc, r'<(div)[^>]*id="booktxt"[^>]*>')
            if frag is None:
                if parts:
                    break
                raise SourceError("正文解析失败，站点结构可能已变化")
            text = clean_text(fragment_to_text(frag), extra_noise=self._NOISE)
            if text:
                parts.append(text)
            nxt = self._next_page(doc, cur)
            if not nxt:
                break
            cur = nxt
        if not parts:
            raise SourceError("正文为空（可能需要验证或章节已删除）")
        return "\n\n".join(parts)

    def _next_page(self, doc, cur):
        """只有续页（同章节号 _N 递增）才继续抓；指向下一章时停止。"""
        m = re.search(r'<a[^>]*\brel="next"[^>]*>', doc or "", re.I)
        href = ""
        if m:
            hm = re.search(r'href="([^"]+)"', m.group(0))
            if hm:
                href = hm.group(1)
        if not href:
            m2 = re.search(r'<a[^>]*id="next_url"[^>]*href="([^"]+)"', doc or "", re.I)
            href = m2.group(1) if m2 else ""
        if not href:
            return ""
        nxt = urllib.parse.urljoin(cur, href)
        cur_m = self.RE_CHAPTER_URL.search(urllib.parse.urlparse(cur).path)
        nxt_m = self.RE_CHAPTER_URL.search(urllib.parse.urlparse(nxt).path)
        if not cur_m or not nxt_m:
            return ""
        cur_cid, cur_page = cur_m.group(2), int(cur_m.group(3) or 1)
        if nxt_m.group(2) != cur_cid or int(nxt_m.group(3) or 1) != cur_page + 1:
            return ""
        return nxt
