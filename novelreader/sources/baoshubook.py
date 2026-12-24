"""宝书网（baoshubook）书源。"""

import re
import urllib.error
import urllib.parse
import urllib.request
from ..htmlutil import clean_text, fragment_to_text, meta_content, slice_element, strip_tags
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import SourceError, http_get

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class BaoshubookSource(BookSource):
    """baoshubook.com：GET 搜索；详情页只给首尾章节，中间章节走 getdlist 接口。"""

    key = "baoshubook"
    name = "宝书网（内置）"
    home = "https://www.baoshubook.com"
    encoding = "utf-8"
    referer = "https://www.baoshubook.com/"
    supports_paging = False
    concurrency = 4
    probe_keyword = "斗破苍穹"
    note = "GET /search.html 搜索；详情页首尾章节 + getdlist 接口补全中间目录；正文 div#chaptercontent"

    RE_TITLE = re.compile(
        r'<div class="title">.*?<a href="(/book/(\d+)/)"[^>]*>(.*?)</a>', re.S)
    RE_AUTHOR = re.compile(r'<div class="nickname">(.*?)</div>', re.S)
    RE_LATEST = re.compile(
        r'<span class="chapter">.*?<a href="([^"]+)"[^>]*>(.*?)</a>', re.S)
    RE_CHAPTER = re.compile(
        r'href="(/book/[^"]+?/read_(\d+)\.html)"[^>]*>(.*?)</a>', re.S)
    RE_JS_NUM = re.compile(r"loadzj\(\s*\d+\s*,\s*(\d+)")

    def search(self, keyword, page=1):
        url = "%s/search.html?searchkey=%s&searchtype=all" % (
            self.home, urllib.parse.quote(keyword))
        doc = http_get(url, self)
        hits = []
        seen = set()
        for block in doc.split('<div class="item">')[1:]:
            m = self.RE_TITLE.search(block)
            if not m:
                continue
            href, book_id, title = m.groups()
            if book_id in seen:
                continue
            seen.add(book_id)
            am = self.RE_AUTHOR.search(block)
            author = strip_tags(am.group(1)) if am else ""
            author = re.sub(r"\s*/\s*著\s*$", "", author)
            latest = ""
            lm = self.RE_LATEST.search(block)
            if lm:
                latest = strip_tags(lm.group(2))
            hits.append(BookHit(
                title=strip_tags(title),
                url=urllib.parse.urljoin(self.home, href),
                author=author, latest=latest,
            ))
        return SearchPage(hits, 1, 1)

    def _add_chapters(self, html, chapters, seen):
        for href, num, name in self.RE_CHAPTER.findall(html):
            url = urllib.parse.urljoin(self.home, href)
            if url in seen:
                continue
            seen.add(url)
            chapters.append(ChapterRef(strip_tags(name), url))

    def toc(self, book_url):
        doc = http_get(book_url, self)
        meta = BookMeta(source_name=self.name, book_url=book_url)
        meta.title = meta_content(doc, "og:novel:book_name")
        meta.author = meta_content(doc, "og:novel:author")
        meta.status = meta_content(doc, "og:novel:status")
        meta.update = meta_content(doc, "og:novel:update_time")
        desc = meta_content(doc, "og:description")
        if desc:
            meta.intro = clean_text(fragment_to_text(desc))[:1500]

        chapters = []
        seen = set()
        for uid in ("toplist", "lastchapter"):
            frag = slice_element(doc, r'<(ul)[^>]*id="%s"[^>]*>' % uid)
            if frag:
                self._add_chapters(frag, chapters, seen)

        id_m = re.search(r"/book/(\d+)/", book_url)
        num_m = self.RE_JS_NUM.search(doc)
        if id_m and num_m:
            api = "%s/novelsearch/novel/getdlist/?id=%s&num=%s&order=asc" % (
                self.home, id_m.group(1), num_m.group(1))
            try:
                self._add_chapters(http_get(api, self), chapters, seen)
            except SourceError:
                pass

        if len(chapters) < 3:
            # 接口失效时的兜底：分页目录 /book/chapterlist/{slug}_N.html
            sm = re.search(r"/book/([^/]+)/read_", doc)
            if sm:
                slug = sm.group(1)
                for p in range(1, 60):
                    try:
                        page_doc = http_get(
                            "%s/book/chapterlist/%s_%d.html" % (self.home, slug, p),
                            self, retries=0)
                    except SourceError:
                        break
                    before = len(chapters)
                    self._add_chapters(page_doc, chapters, seen)
                    if len(chapters) == before:
                        break
        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")
        try:
            chapters.sort(key=lambda c: int(re.search(r"read_(\d+)\.html", c.url).group(1)))
        except Exception:
            pass
        return meta, chapters

    def chapter_text(self, url):
        doc = http_get(url, self)
        frag = slice_element(doc, r'<(div)[^>]*id="chaptercontent"[^>]*>')
        if not frag:
            frag = slice_element(doc, r'<(div)[^>]*class="content"[^>]*>')
        text = clean_text(fragment_to_text(frag or ""))
        if not text:
            raise SourceError("正文为空（可能需要验证或站点结构已变化）")
        return text
