"""云轩阁小说网书源。"""

import re
import urllib.error
import urllib.parse
import urllib.request
from ..htmlutil import clean_text, fragment_to_text, slice_element, strip_tags
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import SourceError, http_get

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class YunxuangeSource(BookSource):
    """yunxuange.com：GET 搜索；目录分页 index_N.html，正文分页 _N.html。"""

    key = "yunxuange"
    name = "云轩阁小说网（内置）"
    home = "https://www.yunxuange.com"
    referer = "https://www.yunxuange.com/"
    encoding = "utf-8"
    supports_paging = False
    concurrency = 3
    probe_keyword = "完美世界"
    note = "搜索 /search.php?q=关键词；目录分页 index_N，正文分页 _N"

    RE_HIT = re.compile(
        r"<dl>\s*<dt>.*?href=\"(/files/article/html/[^\"]+/)\"[^>]*>.*?</dt>"
        r"\s*<dd><h3><a[^>]*href=\"[^\"]+\"[^>]*>(.*?)</a></h3></dd>"
        r"\s*<dd class=\"book_other\">作者：<span>(.*?)</span></dd>"
        r"(.*?)</dl>", re.S)

    def search(self, keyword, page=1):
        url = "%s/search.php?q=%s&p=%d" % (
            self.home, urllib.parse.quote(keyword), page)
        doc = http_get(url, self)
        hits = []
        for m in self.RE_HIT.finditer(doc):
            title = strip_tags(m.group(2))
            title = re.sub(r"^\[[^\]]+\]\s*", "", title).strip()
            if not title:
                continue
            body = m.group(4)
            status = ""
            sm = re.search(r"状态：([^<]+)", body)
            if sm:
                status = strip_tags(sm.group(1))
            latest = ""
            lm = re.search(r"最新章节：<a[^>]*>(.*?)</a>", body, re.S)
            if lm:
                latest = strip_tags(lm.group(1))
            hits.append(BookHit(
                title=title,
                url=urllib.parse.urljoin(self.home, m.group(1)),
                author=strip_tags(m.group(3)),
                status=status,
                latest=latest,
            ))
        if not hits and '共0条记录' not in doc and '共0条' not in doc:
            raise SourceError("搜索页解析失败，站点结构可能已变化")
        return SearchPage(hits, page, 1)

    def toc(self, book_url):
        doc = http_get(book_url, self)
        title = ""
        m = re.search(r"<h1[^>]*>(.*?)</h1>", doc, re.S)
        if m:
            title = strip_tags(m.group(1))
        author = ""
        am = re.search(r"作者：<a[^>]*>(.*?)</a>", doc, re.S)
        if am:
            author = strip_tags(am.group(1))
        status = ""
        sm = re.search(r"状态：([^<]+)", doc)
        if sm:
            status = strip_tags(sm.group(1))
        intro = ""
        area = slice_element(doc, r'<(div)[^>]*id="intro_pc"[^>]*>')
        if area:
            intro = strip_tags(area).strip()
            # 部分书籍的 intro_pc 被站点错误写入 og:image 片段，宁可留空也不展示垃圾
            if ('metaproperty' in intro.lower() or '"/><meta' in intro
                    or intro.startswith('"/>') or '推荐哦' in intro):
                intro = ""
            intro = re.sub(r'^简介[：:]\s*', '', intro)[:1500]

        base = book_url.rstrip("/") + "/"
        max_page = 1
        for n in re.findall(r"index_(\d+)\.html", doc):
            # 站点模板里的 index_99999.html 是 JS 跳页占位符，不是真实页码
            if n.isdigit() and int(n) != 99999:
                max_page = max(max_page, int(n))
        chapters = []
        seen = set()
        urls = [base] + [base + "index_%d.html" % i
                         for i in range(2, max_page + 1)]
        base_path = urllib.parse.urlparse(base).path
        pattern = re.compile(r'href="(%s(\d+)\.html)"[^>]*>(.*?)</a>'
                             % re.escape(base_path), re.S)
        for page_url in urls:
            page_doc = http_get(page_url, self)
            for href, _num, name in pattern.findall(page_doc):
                if href in seen:
                    continue
                name = strip_tags(name)
                # 首页/尾页混入的作者公告、新书推广不当作正文章节
                if any(k in name for k in ("已肥", "我的新书", "上传",
                                           "开播了", "动画在腾讯视频",
                                           "求月票", "求订阅", "请假")):
                    continue
                seen.add(href)
                chapters.append(ChapterRef(name,
                                           urllib.parse.urljoin(self.home, href)))
        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")
        # 云轩阁每页会混入最新章节/公告，且章节 ID 会重复出现；
        # 按章节 ID 升序排列才是从第一章到最后一章的阅读顺序
        try:
            chapters.sort(key=lambda c: int(re.search(r"/(\d+)\.html", c.url).group(1)))
        except Exception:
            pass
        return BookMeta(title=title or "未命名", author=author, status=status,
                        intro=intro, source_name=self.name,
                        book_url=book_url), chapters

    def chapter_text(self, url):
        parts = []
        page_url = url
        for _page in range(30):
            doc = http_get(page_url, self)
            area = slice_element(doc, r'<(article)[^>]*class="font_max"[^>]*>')
            if area:
                parts.append(fragment_to_text(area))
            base = re.sub(r"_[0-9]+\.html$", "", page_url)
            m = re.search(r'href="(%s_[0-9]+\.html)"' % re.escape(base), doc)
            if not m:
                break
            nxt = urllib.parse.urljoin(self.home, m.group(1))
            if nxt == page_url:
                break
            page_url = nxt
        text = clean_text("\n".join(parts))
        text = re.sub(r"第\(\d+/\d+\)页", "", text)
        if not text:
            raise SourceError("正文为空（云轩阁结构可能已变化）")
        return text
