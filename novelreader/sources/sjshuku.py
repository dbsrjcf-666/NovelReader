"""书库小说（sjshuku）书源。"""

import re
import urllib.error
import urllib.parse
import urllib.request
from ..htmlutil import clean_text, fragment_to_text, meta_content, slice_element, strip_tags
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import SourceError, http_get

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class SjshukuSource(BookSource):
    """sjshuku.com：GET 搜索；书籍页 /book/{id}/ 直出整本目录，正文 div#content1。"""

    key = "sjshuku"
    name = "书库小说（内置）"
    home = "http://www.sjshuku.com"
    encoding = "utf-8"
    referer = "http://www.sjshuku.com/"
    supports_paging = False
    concurrency = 4
    probe_keyword = "斗破苍穹"
    note = "GET /search.php?searchkey= 搜索；/book/{id}/ 整本目录；正文 div#content1"

    RE_HIT = re.compile(
        r"<li>\s*<div class=\"s\">(.*?)</div>\s*"
        r"<a href=\"([^\"]+\.html)\"[^>]*>(.*?)</a>", re.S)
    RE_CHAPTER = re.compile(r'<li><a href="(\d+\.html)">(.*?)</a></li>', re.S)

    def search(self, keyword, page=1):
        url = "%s/search.php?searchkey=%s" % (
            self.home, urllib.parse.quote(keyword))
        doc = http_get(url, self)
        hits = []
        for block, href, link_text in self.RE_HIT.findall(doc):
            text = strip_tags(link_text)
            tm = re.search(r"《(.+?)》", text)
            if not tm:
                continue
            title = tm.group(1).strip()
            author = ""
            am = re.search(r"作者：(.*?)<br", block, re.S)
            if am:
                author = strip_tags(am.group(1))
            status = ""
            sm = re.search(r"连载：(.*?)<br", block, re.S)
            if sm:
                status = strip_tags(sm.group(1))
            size = ""
            zm = re.search(r"大小：(.*?)<br", block, re.S)
            if zm:
                size = strip_tags(zm.group(1))
            latest = ""
            dm = re.search(r"更新：(.*?)<br", block, re.S)
            if dm:
                latest = "更新 " + strip_tags(dm.group(1))
            hits.append(BookHit(
                title=title, url=urllib.parse.urljoin(self.home, href),
                author=author, status=status, size=size, latest=latest,
            ))
        return SearchPage(hits, 1, 1)

    def toc(self, book_url):
        doc = http_get(book_url, self)
        id_m = re.search(r"/book/(\d+)/", book_url)
        if not id_m:
            links = re.findall(r'href=[\'"](/book/(\d+)/)[\'"][^>]*>(.*?)</a>',
                               doc, re.S)
            chosen = None
            for href, bid, text in links:
                if "在线阅读" in strip_tags(text):
                    chosen = bid
                    break
            if chosen is None and links:
                chosen = links[0][1]
            if chosen is None:
                im = re.search(r"files/article/image/\d+/(\d+)/", doc)
                if im:
                    chosen = im.group(1)
            if chosen is None:
                raise SourceError("无法识别书籍编号，请从搜索结果进入")
            id_m = re.match(r"(\d+)", chosen)
        book_id = id_m.group(1)
        book_page = "%s/book/%s/" % (self.home, book_id)
        if book_url.rstrip("/") != book_page.rstrip("/"):
            doc = http_get(book_page, self)

        meta = BookMeta(source_name=self.name, book_url=book_page)
        meta.title = meta_content(doc, "og:novel:book_name")
        meta.author = meta_content(doc, "og:novel:author")
        meta.status = meta_content(doc, "og:novel:status")
        meta.update = meta_content(doc, "og:novel:update_time")
        desc = meta_content(doc, "og:description")
        if desc:
            meta.intro = clean_text(fragment_to_text(desc))[:1500]

        area = re.search(r"》正文</p>\s*<ul>(.*?)</ul>", doc, re.S)
        if not area:
            area = re.search(r"正文</p>\s*<ul>(.*?)</ul>", doc, re.S)
        chapters = []
        seen = set()
        if area:
            base = "%s/book/%s/" % (self.home, book_id)
            for href, name in self.RE_CHAPTER.findall(area.group(1)):
                url = urllib.parse.urljoin(base, href)
                if url in seen:
                    continue
                seen.add(url)
                chapters.append(ChapterRef(strip_tags(name), url))
        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")
        return meta, chapters

    def chapter_text(self, url):
        doc = http_get(url, self)
        frag = slice_element(doc, r'<(div)[^>]*id="content1"[^>]*>')
        if not frag:
            frag = slice_element(doc, r'<(div)[^>]*id="content"[^>]*>')
        text = clean_text(fragment_to_text(frag or ""))
        if not text:
            raise SourceError("正文为空（可能需要验证或站点结构已变化）")
        return text
