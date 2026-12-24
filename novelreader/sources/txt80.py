"""80 小说网（80txt）书源。"""

import base64
import re
import urllib.error
import urllib.parse
import urllib.request
from ..htmlutil import clean_text, fragment_to_text, slice_element, strip_tags
from ..models import BookHit, BookMeta, BookSource, ChapterRef, SearchPage
from ..net import SourceError, http_get, http_post_text

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class Txt80Source(BookSource):
    """80txt.net：POST 搜索 + 分页章节目录，正文为 base64 段落脚本。"""

    key = "80txt"
    name = "80小说网（内置）"
    home = "https://www.80txt.net"
    referer = "https://www.80txt.net/"
    # 站点 meta 写的是 gbk，但搜索页/详情页/正文实际都是 UTF-8
    encoding = "utf-8"
    supports_paging = False
    concurrency = 3
    probe_keyword = "完美世界"
    note = "POST 搜索 /search.html；正文为 base64 脚本段落，需逐页解码"

    RE_HIT = re.compile(
        r'<li>\s*<span class="s1">(.*?)</span>\s*'
        r'<span class="s2"><a href="([^"]+)"[^>]*>(.*?)</a></span>\s*'
        r'<span class="s3">(.*?)</span>.*?'
        r'<span class="s4">(.*?)</span>', re.S)

    def search(self, keyword, page=1):
        doc = http_post_text(self.home + "/search.html",
                             {"s": keyword}, self)
        hits = []
        # 新模板：<div class="item"> + <dl><dt><a>书名</a></dt><dd>简介</dd>
        # 作者/分类/日期在 <div class="btm">作者<em>分类</em><em>日期</em></div>
        for block in re.findall(
                r'<div class="item">(.*?)(?=<div class="clear">|<div class="item">|</article>)',
                doc, re.S):
            hm = re.search(r'<dt><a href="([^"]+)"[^>]*>(.*?)</a></dt>', block, re.S)
            if not hm:
                continue
            title = strip_tags(hm.group(2))
            if not title:
                continue
            author, cat, date = "", "", ""
            bm = re.search(r'<div class="btm">(.*?)</div>', block, re.S)
            if bm:
                raw = bm.group(1)
                ems = re.findall(r'<em[^>]*>(.*?)</em>', raw, re.S)
                author = strip_tags(raw.split('<em', 1)[0])
                if ems:
                    cat = strip_tags(ems[0])
                if len(ems) > 1:
                    date = strip_tags(ems[1])
            hits.append(BookHit(
                title=title,
                url=urllib.parse.urljoin(self.home, hm.group(1)),
                author=author, latest=date, status=cat,
                extra={"cat": cat},
            ))
        # 兼容旧模板（result 页偶尔会回退到 li/span 结构）
        if not hits:
            for m in self.RE_HIT.finditer(doc):
                title = strip_tags(m.group(3))
                if not title:
                    continue
                hits.append(BookHit(
                    title=title,
                    url=urllib.parse.urljoin(self.home, m.group(2)),
                    author=strip_tags(m.group(5)),
                    latest=strip_tags(re.sub(r'<[^>]+>', '', m.group(4))),
                    status=strip_tags(m.group(1)),
                    extra={"cat": strip_tags(m.group(1))},
                ))
        if not hits and '请输入搜索词' not in doc:
            raise SourceError("搜索页解析失败，站点结构可能已变化")
        return SearchPage(hits, page, 1)

    def _book_id(self, book_url):
        m = re.search(r"/html/([^/]+)\.html", book_url)
        if not m:
            raise SourceError("书籍地址不是 80小说网详情页：%s" % book_url)
        return m.group(1)

    def toc(self, book_url):
        doc = http_get(book_url, self)
        title = ""
        m = re.search(r"<h1[^>]*>(.*?)</h1>", doc, re.S)
        if m:
            title = strip_tags(m.group(1))
        desc = re.search(r'<meta name="description" content="([^"]+)"', doc, re.I)
        author = ""
        intro = ""
        if desc:
            intro = strip_tags(desc.group(1)).strip()[:1500]
            am = re.search(r"作家(.+?)的最新作品", desc.group(1))
            if am:
                author = strip_tags(am.group(1))
        book_id = self._book_id(book_url)
        list_url = urllib.parse.urljoin(
            self.home, "/html/%s/ml1.html" % book_id)
        chapters = []
        seen = set()
        current = list_url
        for _page in range(50):
            list_doc = http_get(current, self)
            for href, name in re.findall(
                    r'href="(/html/%s/[^"]+\.html)"[^>]*>(.*?)</a>'
                    % re.escape(book_id), list_doc, re.S):
                if re.search(r"/ml\d+\.html$", href):
                    continue
                if href in seen:
                    continue
                seen.add(href)
                chapters.append(ChapterRef(strip_tags(name),
                                           urllib.parse.urljoin(self.home, href)))
            nm = re.search(r'href="(/html/%s/ml\d+\.html)"[^>]*>下一页</a>'
                           % re.escape(book_id), list_doc, re.S)
            if not nm:
                break
            nxt = urllib.parse.urljoin(self.home, nm.group(1))
            if nxt == current:
                break
            current = nxt
        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")
        return BookMeta(title=title or book_id, author=author,
                        intro=intro, source_name=self.name,
                        book_url=book_url), chapters

    def chapter_text(self, url):
        parts = []
        page_url = url
        for _page in range(20):
            doc = http_get(page_url, self)
            # 80txt 正文用脚本写 base64 段落，脚本内容不能直接当正文抓
            for b64 in re.findall(r"document\.writeln\([^']*'([^']+)'", doc):
                try:
                    decoded = base64.b64decode(
                        b64 + "=" * (-len(b64) % 4)).decode("utf-8", "ignore")
                except Exception:
                    continue
                text = fragment_to_text(decoded)
                if text.strip():
                    parts.append(text)
            if not parts:
                area = slice_element(doc, r'<(div)[^>]*id="booktxt"[^>]*>')
                if area:
                    parts.append(fragment_to_text(area))
            base_page = re.sub(r"_[0-9]+\.html$", ".html", page_url)
            m = re.search(r'href="(%s_[0-9]+\.html)"' % re.escape(base_page), doc)
            if not m:
                break
            nxt = urllib.parse.urljoin(self.home, m.group(1))
            if nxt == page_url:
                break
            page_url = nxt
        text = clean_text("\n".join(parts))
        if not text:
            raise SourceError("正文为空（80小说网结构可能已变化）")
        return text
