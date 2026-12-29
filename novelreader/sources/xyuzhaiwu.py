"""新御宅屋（xyuzhaiwu）书源。

站点结构（UTF-8）：
  搜索  POST {home}/s.php  type=articlename&s=<关键词>
        → div.common-bookele（a.articlename 书名+链接 /novel/<书号>.html、p>strong 作者）
  目录  GET  {home}/novel/<书号>.html 取书名/作者/简介/“共 N 章节”；
        全部章节在 {home}/novel/list/<书号>/1.html（一页列完）
  正文  GET  {home}/novel/<书号>/<章节号>.html → div#nr1
"""

import html as html_mod
import re
import urllib.parse
from ..htmlutil import clean_text, fragment_to_text, slice_element, strip_tags
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import SourceError, http_get, http_post_text

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class XyuzhaiwuSource(BookSource):
    """新御宅屋：UTF-8，搜索 POST /s.php，全部章节在 /novel/list/<书号>/1.html。"""

    key = "xyuzhaiwu"
    name = "新御宅屋（内置）"
    home = "https://mm.xyuzhaiwu.xyz"
    encoding = "utf-8"
    referer = "https://mm.xyuzhaiwu.xyz/"
    supports_paging = False
    concurrency = 3
    note = ("UTF-8 站点；搜索 POST /s.php，全部章节在 /novel/list/<书号>/1.html，"
            "正文在 div#nr1（有 4 个同模板镜像域名，主域名打不开会自动换）")

    MAX_TOC_PAGES = 30       # 目录最多翻多少页（一般一页就列完）
    MAX_CHAPTER_PAGES = 20   # 一章最多拼多少续页
    SEARCH_MAX_HITS = 100    # 站点一次返回全部匹配（“总裁”有 1000+ 条），截断避免列表卡死

    RE_BOOK = re.compile(r"/novel/(\d+)\.html")
    RE_CHAPTER_URL = re.compile(r"^/novel/(\d+)/(\d+)(?:_(\d+))?\.html$")

    # 正文前后的站点提示
    _NOISE = (
        re.compile(r"^第\s*\d+\s*页$"),
        re.compile(r"^.*新御宅屋.*$"),
        re.compile(r"^.*请记住本站.*$"),
    )

    # ---------- 搜索 ----------

    def search(self, keyword, page=1):
        doc = http_post_text(
            "%s/s.php" % self.home,
            {"type": "articlename", "s": keyword},
            self, timeout=20)
        hits = []
        seen = set()
        for block in re.findall(r'<div[^>]*class="common-bookele"[^>]*>(.*?)</div>', doc or "", re.S):
            m = re.search(r'<a[^>]*class="articlename"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            if not m:
                continue
            url = urllib.parse.urljoin(self.home, m.group(1))
            title = strip_tags(m.group(2))
            if not title or url in seen:
                continue
            seen.add(url)
            author = ""
            am = re.search(r"<strong>(.*?)</strong>", block, re.S)
            if am:
                author = strip_tags(am.group(1))
            category = ""
            cm = re.search(r'<p[^>]*class="lastupdate"[^>]*>(.*?)</p>', block, re.S)
            if cm:
                category = re.sub(r"^栏目\s*[：:]\s*", "", strip_tags(cm.group(1)))
            hits.append(BookHit(title=title, url=url, author=author, status=category))
            if len(hits) >= self.SEARCH_MAX_HITS:
                break
        return SearchPage(hits, 1, 1)

    # ---------- 目录 ----------

    def toc(self, book_url):
        m = self.RE_BOOK.search(book_url or "") or re.search(r"/novel/list/(\d+)/", book_url or "")
        if not m:
            raise SourceError("无法识别书籍编号，请从搜索结果进入")
        book_id = m.group(1)
        book_page = "%s/novel/%s.html" % (self.home, book_id)

        meta = BookMeta(source_name=self.name, book_url=book_page)
        try:
            doc = http_get(book_page, self, retries=1, timeout=20)
        except SourceError:
            doc = ""
        self._parse_info(meta, doc)

        chapters = []
        seen = set()
        for page_no in range(1, self.MAX_TOC_PAGES + 1):
            url = "%s/novel/list/%s/%d.html" % (self.home, book_id, page_no)
            try:
                page_doc = http_get(url, self, retries=1 if page_no == 1 else 0, timeout=20)
            except SourceError:
                if page_no == 1:
                    raise
                break
            added = self._parse_chapters(page_doc, book_id, chapters, seen)
            if not added:
                break
            nxt = "/novel/list/%s/%d.html" % (book_id, page_no + 1)
            if nxt not in page_doc:
                break
        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")
        return meta, chapters

    def _parse_info(self, meta, doc):
        if not doc:
            return
        tm = re.search(r"<h3>\s*《(.*?)》", doc, re.S)
        if tm:
            meta.title = strip_tags(tm.group(1))
        am = re.search(r"作者\s*[：:]\s*<h2[^>]*>(.*?)</h2>", doc, re.S)
        if am:
            meta.author = strip_tags(am.group(1))
        um = re.search(r"<time[^>]*>(.*?)</time>", doc, re.S)
        if um:
            meta.update = strip_tags(um.group(1))
        cm = re.search(r"共\s*(\d+)\s*章节", doc)
        if cm:
            meta.total_chapters = int(cm.group(1))
        im = re.search(r"<h3>\s*《.*?》\s*简介\s*</h3>(.*?)</div>", doc, re.S)
        if im:
            pm = re.search(r"<pre[^>]*>(.*?)</pre>", im.group(1), re.S)
            text = strip_tags(pm.group(1) if pm else im.group(1))
            meta.intro = html_mod.unescape(text).strip()

    def _parse_chapters(self, doc, book_id, chapters, seen):
        area = slice_element(doc or "", r'<(div)[^>]*style="overflow: hidden[^"]*"[^>]*>')
        added = 0
        for href, title in re.findall(
                r'<a[^>]*href="(/novel/%s/\d+\.html)"[^>]*>(.*?)</a>' % book_id,
                area or doc or "", re.S):
            url = self.home + href
            name = strip_tags(title)
            if not name or url in seen:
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
            doc = http_get(cur, self, timeout=20)
            frag = slice_element(doc, r'<(div)[^>]*\bid="nr1"[^>]*>')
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
        """只有同章节号的续页（_2/_3）才继续抓；指向下一章时停止。"""
        m = re.search(r'<a[^>]*\bid="pt_next"[^>]*href="([^"]+)"', doc or "")
        if not m:
            m = re.search(r'<a[^>]*href="([^"]+)"[^>]*\bid="pt_next"', doc or "")
        if not m:
            return ""
        nxt = urllib.parse.urljoin(cur, m.group(1))
        cur_m = self.RE_CHAPTER_URL.search(urllib.parse.urlparse(cur).path)
        nxt_m = self.RE_CHAPTER_URL.search(urllib.parse.urlparse(nxt).path)
        if not cur_m or not nxt_m:
            return ""
        cur_cid, cur_page = cur_m.group(2), int(cur_m.group(3) or 1)
        if nxt_m.group(2) != cur_cid or int(nxt_m.group(3) or 1) != cur_page + 1:
            return ""
        return nxt
