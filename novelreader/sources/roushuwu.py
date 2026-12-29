"""肉书屋（roushuwu）书源。

站点结构（GBK，手机版模板）：
  搜索  POST {home}/search.php  searchkey=<关键词>&submit=
        → div.sort_box_list > div.newbook_list（书名/作者/简介/分类，href=/book/<id>/）
  目录  GET  {home}/book/<id>/   一页 20 章，翻页 {home}/book/<id>_<n>/（页码在
        select[name=pageselect] 的 option 里），章节正文在 .catalog_list 的第二个 ul
  正文  GET  {home}/book/<id>/<cid>.html → div.chapter_content
"""

import re
import urllib.parse
from ..htmlutil import clean_text, fragment_to_text, slice_element, strip_tags
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import SourceError, http_get, http_post_text

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class RoushuwuSource(BookSource):
    """m.roushuwu.com：GBK 站点，搜索/目录/正文都是普通 HTML，无需登录。"""

    key = "roushuwu"
    name = "肉书屋（内置）"
    home = "https://m.roushuwu.com"
    encoding = "gbk"
    referer = "https://m.roushuwu.com/"
    supports_paging = False
    concurrency = 3
    note = ("GBK 站点；搜索 POST /search.php，目录 /book/<id>_<页>/ 每页 20 章，"
            "正文在 div.chapter_content（站点页面带 PHP 警告，已按容器解析）")

    RE_BOOK = re.compile(r"/book/(\d+)(?:_(\d+))?/?")
    RE_HIT_ITEM = re.compile(
        r'<div class="newbook_pic">\s*<a href="(/book/\d+/)"[^>]*>(.*?)</a>\s*</div>'
        r'\s*<div class="newbook_novel">(.*?)<div class="clear">', re.S)
    RE_OPTION = re.compile(r'<option[^>]*value="(/book/\d+_\d+/?)[^"]*"')

    # 站点把整本 txt 的开头水印塞进了正文，去掉这些采集声明
    _NOISE = (
        re.compile(r"^本书由.*整理.*$"),
        re.compile(r"^.*小说下载尽在.*$"),
        re.compile(r"^附：【本作品来自互联网.*$"),
        re.compile(r"^.*内容版权归作者所有.*$"),
        re.compile(r"^=+$"),
        re.compile(r"^本章未完.*$"),
    )

    # ---------- 搜索 ----------

    def search(self, keyword, page=1):
        doc = http_post_text(
            "%s/search.php" % self.home,
            {"searchkey": keyword, "submit": ""},
            self, form_encoding="gbk", timeout=20, encoding="gbk")
        hits = []
        for m in self.RE_HIT_ITEM.finditer(doc or ""):
            href, _pic, body = m.groups()
            title = self._first_text(body, r'<div[^>]*class="newbook_title"[^>]*>(.*?)</div>')
            if not title:
                continue
            author = self._first_text(body, r'<div[^>]*class="newbook_author"[^>]*>(.*?)</div>')
            intro = self._first_text(body, r'<div[^>]*class="newbook_intor"[^>]*>(.*?)</div>')
            status = self._first_text(body, r'<div[^>]*class="wanben_serial_novelsort"[^>]*>(.*?)</div>')
            hits.append(BookHit(
                title=title,
                url=urllib.parse.urljoin(self.home, href),
                author=author,
                status=status,
                extra={"intro": intro} if intro else None,
            ))
        return SearchPage(hits, 1, 1)

    @staticmethod
    def _first_text(text, pattern):
        m = re.search(pattern, text or "", re.S)
        return strip_tags(m.group(1)) if m else ""

    @staticmethod
    def _trim_label(text, label):
        """去掉“作者：”“更新：”这类字段前缀。"""
        return re.sub(r"^%s\s*[：:]\s*" % re.escape(label), "", text or "").strip()

    # ---------- 目录 ----------

    def toc(self, book_url):
        m = self.RE_BOOK.search(book_url or "")
        if not m:
            raise SourceError("无法识别书籍编号，请从搜索结果进入")
        book_id = m.group(1)
        book_page = "%s/book/%s/" % (self.home, book_id)

        doc = http_get(book_page, self, retries=1, timeout=20)
        meta = BookMeta(source_name=self.name, book_url=book_page)
        meta.title = self._first_text(doc, r"<h3[^>]*>(.*?)</h3>")
        meta.author = self._trim_label(
            self._first_text(doc, r'<div[^>]*class="catalog_author"[^>]*>(.*?)</div>'), "作者")
        meta.status = self._first_text(doc, r'<span class="s2">(.*?)</span>')
        meta.update = self._trim_label(
            self._first_text(doc, r'<div[^>]*class="catalog_updatetime"[^>]*>(.*?)</div>'), "更新")
        meta.intro = self._trim_label(
            self._first_text(doc, r'<div[^>]*class="catalog_intor"[^>]*>(.*?)</div>'),
            "本书简介")

        chapters = self._parse_chapters(doc, book_id)
        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")

        for page_url in self._toc_page_urls(doc, book_id):
            try:
                page_doc = http_get(page_url, self, retries=1, timeout=20)
            except SourceError:
                continue
            chapters.extend(self._parse_chapters(page_doc, book_id))
        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")
        return meta, self._dedupe(chapters)

    def _toc_page_urls(self, doc, book_id):
        """第一页之后的目录页地址（页码来自页面底部的 select 下拉框）。"""
        urls = []
        base = ("%s/book/%s" % (self.home, book_id)).rstrip("/")
        seen = {base, "%s_1" % base}  # 下拉框里第一页写作 /book/<id>_1/，已经抓过
        for path in self.RE_OPTION.findall(doc or ""):
            url = urllib.parse.urljoin(self.home, path)
            key = url.split("#", 1)[0].rstrip("/")
            if key in seen:
                continue
            seen.add(key)
            urls.append(url)
        return urls

    def _parse_chapters(self, doc, book_id):
        """只取“章节列表”那个 catalog_list（页面上还有一个“最新章节”列表）。"""
        blocks = []
        for m in re.finditer(r'<div[^>]*class="catalog_list"[^>]*>', doc or ""):
            frag = slice_element(doc[m.start():], r'<(div)[^>]*class="catalog_list"[^>]*>')
            if frag:
                blocks.append(frag)
        target = None
        for block in blocks:
            head = self._first_text(block, r'<div[^>]*class="list_title"[^>]*>(.*?)</div>')
            if "章节" in head and "最新" not in head:
                target = block
                break
        if target is None:
            for block in blocks:
                if "最新章节" not in (block or ""):
                    target = block
                    break
        if target is None and blocks:
            target = blocks[-1]
        chapters = []
        for href, title in re.findall(
                r'<a\s+href=["\'](/book/%s/\d+\.html)["\'][^>]*>(.*?)</a>' % book_id,
                target or "", re.S):
            name = strip_tags(title)
            if name:
                chapters.append(ChapterRef(name, urllib.parse.urljoin(self.home, href)))
        return chapters

    @staticmethod
    def _dedupe(chapters):
        out, seen = [], set()
        for ch in chapters:
            if ch.url in seen:
                continue
            seen.add(ch.url)
            out.append(ch)
        return out

    # ---------- 正文 ----------

    def chapter_text(self, url):
        doc = http_get(url, self, timeout=20)
        frag = slice_element(doc, r'<(div)[^>]*class="chapter_content"[^>]*>')
        if frag is None:
            raise SourceError("正文解析失败，站点结构可能已变化")
        text = clean_text(fragment_to_text(frag), extra_noise=self._NOISE)
        if not text:
            raise SourceError("正文为空（可能需要验证或章节已删除）")
        return text
