"""笔趣阁（bqg9）书源。"""

import os
import re
import urllib.error
import urllib.parse
import urllib.request
from ..htmlutil import clean_text, fragment_to_text, slice_element, strip_tags
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import SourceError, http_get

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class Bqg9Source(BookSource):
    """bqg9.xyz：移动版负责搜索，电脑版详情页一次性提供整本目录。"""

    key = "bqg9"
    name = "笔趣阁（内置）"
    home = "https://www.bqg9.xyz"
    mobile = "https://m.bqg9.xyz"
    encoding = "gbk"
    referer = "https://www.bqg9.xyz/"
    supports_paging = True
    concurrency = 4  # 与自适应限速配合；加大并发反而会触发站点退避
    note = "搜索走移动版 /search.htm，目录取电脑版详情页整页，GBK 编码"

    # 搜索结果条目：<p class="line">[分类]<a href="/info-123/" class="blue">书名</a>/<a href="/author/xx">作者</a>
    RE_HIT = re.compile(
        r'<p class="line">\s*(?:<a[^>]*>\[(.*?)\]</a>)?\s*'
        r'<a href="(/info-\d+/)"[^>]*>(.*?)</a>'
        r'(?:\s*/\s*<a href="/author/[^"]*"[^>]*>(.*?)</a>)?', re.S)
    RE_PAGES = re.compile(r"gopage\((\d+)\)")
    RE_CANONICAL = re.compile(r'<link[^>]*rel="canonical"[^>]*href="([^"]+)"', re.I)
    RE_CHAPTER = re.compile(r"<dd>\s*<a href=['\"]([^'\"]+)['\"][^>]*>(.*?)</a>", re.S)

    def search(self, keyword, page=1):
        url = "%s/search.htm?keyword=%s&pn=%d" % (self.mobile, urllib.parse.quote(keyword), page)
        doc = http_get(url, self)
        hits = []
        seen = set()
        for m in self.RE_HIT.finditer(doc):
            cat, href, title, author = m.groups()
            title = strip_tags(title)
            if not title or href in seen:
                continue
            seen.add(href)
            hits.append(BookHit(
                title=title,
                url=urllib.parse.urljoin(self.mobile, href),
                author=strip_tags(author or ""),
                extra={"cat": strip_tags(cat or "")},
            ))
        pages = [int(x) for x in self.RE_PAGES.findall(doc)]
        total = max(pages) if pages else page
        return SearchPage(hits, page, total)

    def toc(self, book_url):
        meta = BookMeta(source_name=self.name, book_url=book_url)
        desktop_url = book_url

        # 1) 移动版详情页 → canonical 转到电脑版（电脑版目录是一整页，省几十次请求）
        if "/info-" in book_url or "wapbook-" in book_url:
            try:
                detail = http_get(book_url, self)
                m = self.RE_CANONICAL.search(detail)
                if m:
                    desktop_url = urllib.parse.urljoin(self.home, m.group(1))
                self._fill_meta_mobile(meta, detail)
            except SourceError:
                desktop_url = book_url

        # 2) 目录：优先电脑版整页；失败或为空时回退移动版分页目录
        chapters = []
        if "/info-" not in desktop_url and "wapbook-" not in desktop_url:
            try:
                doc = http_get(desktop_url, self)
                chapters = self._toc_desktop(doc, desktop_url)
                if chapters:
                    self._fill_meta(meta, doc)
            except SourceError:
                chapters = []
        if not chapters:
            chapters = self._toc_mobile(book_url)

        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")
        if not meta.title:
            meta.title = os.path.basename(desktop_url.strip("/")) or "未命名"
        return meta, chapters

    def _toc_desktop(self, doc, book_url):
        """div#list 里按 <dt> 分块：跳过"最新章节"重复块，只取正文块里的 <dd>。"""
        list_html = slice_element(doc, r'<(div)[^>]*\bid="list"[^>]*>')
        if not list_html:
            return []
        blocks = re.split(r"<dt>", list_html)
        chapters = []
        seen = set()
        for block in blocks[1:] if len(blocks) > 1 else blocks:
            head = block.split("</dt>")[0]
            if "最新章节" in head:
                continue
            body = block.split("</dt>", 1)[-1]
            for m in self.RE_CHAPTER.finditer(body):
                href, title = m.groups()
                if href in seen:
                    continue
                seen.add(href)
                chapters.append(ChapterRef(strip_tags(title),
                                           urllib.parse.urljoin(book_url, href)))
        return chapters

    def _toc_mobile(self, info_url):
        """兜底：移动版目录分页（每页 20 条）。

        注意两种排序的 URL 不同：
            正序 /wapbook-{id}_1/、/wapbook-{id}_2/ …（从第一章往后）
            倒序 /wapbook-{id}_1_1/、/wapbook-{id}_2_1/ …（从最新章往前）
        这里必须用正序，否则下载会从大结局倒着往回抓。
        """
        m = re.search(r"(?:info-|wapbook-)(\d+)", info_url)
        if not m:
            return []
        book_id = m.group(1)
        chapters = []
        seen = set()
        page_no = 1
        total_pages = 1
        while page_no <= total_pages and page_no <= 400:
            url = "%s/wapbook-%s_%d/" % (self.mobile, book_id, page_no)
            try:
                doc = http_get(url, self)
            except SourceError:
                break
            ul = slice_element(doc, r'<(ul)[^>]*class="chapter"[^>]*>')
            for m2 in re.finditer(r'<a href="(/wapbook-%s-\d+/)"[^>]*>(.*?)<span' % book_id,
                                  ul or doc, re.S):
                href, title = m2.groups()
                if href in seen:
                    continue
                seen.add(href)
                chapters.append(ChapterRef(strip_tags(title), urllib.parse.urljoin(self.mobile, href)))
            if page_no == 1:
                total = re.search(r"第\s*\d+\s*/\s*(\d+)\s*页", doc)
                if total:
                    total_pages = max(1, min(400, int(total.group(1))))
                else:
                    marks = [int(x) for x in re.findall(r"/wapbook-%s_(\d+)/" % book_id, doc)]
                    total_pages = max(marks) if marks else 1
            page_no += 1
        return chapters

    def _fill_meta_mobile(self, meta, doc):
        """移动版详情页的元信息：书名/作者/状态都在 block_txt2 里。"""
        m = re.search(r'<div class="block_txt2">(.*?)</div>', doc, re.S)
        if not m:
            return
        block = m.group(1)
        h = re.search(r"<h2>(.*?)</h2>", block, re.S)
        if h:
            meta.title = strip_tags(h.group(1))
        a = re.search(r"作者[：:]\s*(?:<a[^>]*>)?([^<\n]+)", block)
        if a:
            meta.author = strip_tags(a.group(1))
        st = re.search(r"状态[：:]\s*([^<\n]+)", block)
        if st:
            meta.status = strip_tags(st.group(1))

    def _fill_meta(self, meta, doc):
        m = re.search(r'<div id="info">.*?<h1>(.*?)</h1>(.*?)</div>', doc, re.S)
        if not m:
            return
        meta.title = strip_tags(m.group(1))
        info = m.group(2)
        a = re.search(r"作(?:&nbsp;|\s)*者[：:]\s*(?:<a[^>]*>)?([^<\n]+)", info)
        if a:
            meta.author = strip_tags(a.group(1))
        u = re.search(r"最后更新[：:]\s*([0-9\- :]+)", info)
        if u:
            meta.update = u.group(1).strip()
        intro = slice_element(doc, r'<(div)[^>]*\bid="intro"[^>]*>')
        if intro:
            meta.intro = fragment_to_text(intro)[:1200]

    def chapter_text(self, url):
        doc = http_get(url, self)
        if "wapbook-" in url:
            # 移动版正文：div#content 里先塞了一个 div.title（章节名），再是正文
            frag = slice_element(doc, r'<(div)[^>]*\bid="content"[^>]*>')
            frag = re.sub(r'<div class="title">.*?</div>', "", frag or "", flags=re.S | re.I)
        else:
            # 电脑版正文：div#content 中间穿插 gcontent 广告 div
            frag = slice_element(doc, r'<(div)[^>]*\bid="content"[^>]*>')
        frag = re.sub(r'<div[^>]*class=[\'"][^\'"]*gcontent[^\'"]*[\'"][^>]*>.*?</div>',
                      "", frag or "", flags=re.S | re.I)
        text = clean_text(fragment_to_text(frag))
        if not text:
            raise SourceError("正文为空（可能需要验证或已被删除）")
        return text
