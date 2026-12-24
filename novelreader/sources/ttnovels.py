"""天天小说库（ttnovels）书源。"""

import html
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from ..htmlutil import clean_text, fragment_to_text, slice_element, strip_tags
from ..models import BookFile, BookHit, BookSource, SearchPage
from ..net import HTTP_UA, SourceError, _INSECURE_SSL, http_get
from .filedownload import FileDownloadMixin

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class TtnovelsSource(FileDownloadMixin, BookSource):
    """ttnovels.com：GET 搜索（优先 www 域）；书籍页提供整本 TXT/EPUB/MOBI 直链，走整本下载。"""

    key = "ttnovels"
    name = "天天小说库（内置）"
    home = "https://www.ttnovels.com"
    alt_home = "https://ttnovels.com"  # 裸域经常 503，旧断点/旧结果仍可能带裸域
    encoding = "utf-8"
    referer = "https://www.ttnovels.com/"
    supports_paging = False
    concurrency = 4
    probe_keyword = "斗破苍穹"
    download_suffix = "（天天小说库）"
    use_range_probe = False  # 服务器对 Range 返回整包，探针只会浪费一次下载
    download_compressed = True  # 文本可 gzip，实测 10MB 文件约 47 秒，未压缩约 135 秒
    resumable = False  # gzip 流不能按落盘字节续传
    note = "GET /search?q= 搜索（优先 www 域）；书籍页 /download/{id}/{n} 提供整本 TXT 直链（gzip、单连接）"

    RE_CARD = re.compile(r'<article class="book-card">(.*?)</article>', re.S)

    @staticmethod
    def _preferred_url(url):
        """旧结果/旧断点里的裸域统一改走 www，降低 503 概率。"""
        try:
            parts = urllib.parse.urlsplit(url)
        except Exception:
            return url
        if (parts.hostname or "").lower() == "ttnovels.com":
            return urllib.parse.urlunsplit(
                ("https", "www.ttnovels.com", parts.path,
                 parts.query, parts.fragment))
        return url

    def search(self, keyword, page=1):
        url = "%s/search?q=%s" % (self.home, urllib.parse.quote(keyword))
        doc = http_get(self._preferred_url(url), self)
        hits = []
        for block in self.RE_CARD.findall(doc):
            hm = re.search(r'<h3><a href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            if not hm:
                continue
            href, title = hm.groups()
            title = strip_tags(title).strip("《》 ")
            author = ""
            am = re.search(r'<p class="book-author">作者：(.*?)</p>', block, re.S)
            if am:
                author = strip_tags(am.group(1))
            status = ""
            sm = re.search(r'<span class="status[^"]*">(.*?)</span>', block, re.S)
            if sm:
                status = strip_tags(sm.group(1))
            summary = ""
            pm = re.search(r'<p class="book-summary">(.*?)</p>', block, re.S)
            if pm:
                summary = strip_tags(pm.group(1))[:80]
            hits.append(BookHit(
                title=title,
                url=self._preferred_url(
                    urllib.parse.urljoin(self.home, href)),
                author=author, status=status, extra={"brief": summary},
            ))
        return SearchPage(hits, 1, 1)

    @staticmethod
    def _dl(doc, label):
        m = re.search(r"<dt>%s[：:]</dt>\s*<dd>(.*?)</dd>" % re.escape(label),
                      doc, re.S)
        return strip_tags(m.group(1)) if m else ""

    def book_info(self, book_url):
        book_url = self._preferred_url(book_url)
        doc = http_get(book_url, self)
        info = BookFile(source_name=self.name, book_url=book_url)
        tm = re.search(r"<h1>(.*?)</h1>", doc, re.S)
        if tm:
            info.title = strip_tags(tm.group(1)).strip("《》 ")
        info.author = self._dl(doc, "作者")
        info.category = self._dl(doc, "分类")
        info.status = self._dl(doc, "状态")
        info.words = self._dl(doc, "字数").replace("字", "").strip()
        intro_frag = slice_element(doc, r'<(div)[^>]*class="summary-copy"[^>]*>')
        if intro_frag:
            info.intro = clean_text(fragment_to_text(intro_frag))[:1500]
        sm = re.search(r"TXT\s*全本下载</strong><span>(.*?)</span>", doc, re.S)
        if sm:
            info.size_text = strip_tags(sm.group(1))

        dm = re.search(r'href="(/download/[^"]+)"[^>]*>\s*TXT\s*免费下载',
                       doc, re.I)
        if not dm:
            dm = re.search(r'href="(/download/[^"]+)"', doc)
        if not dm:
            raise SourceError("书籍页没有找到 TXT 下载链接（可能已下架）")
        info.file_url = self._preferred_url(urllib.parse.urljoin(
            self.home, html.unescape(dm.group(1))))
        info.file_name = "%s.txt" % (info.title or "未命名")
        return info

    def _download_httpx(self, file_url, dest, report=None, cancelled=None):
        """HTTP/2 + Brotli 流式下载（可选依赖 httpx/brotli）。

        天天小说库对 HTTP/1.1 单连接限速明显，浏览器走 HTTP/2 + br 会快很多；
        装了 httpx 时优先用它，没有就返回 False 由 curl 兜底。
        """
        try:
            import httpx
        except Exception:
            return False
        tmp = dest + ".part"
        headers = {
            "User-Agent": HTTP_UA,
            "Referer": self.home,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        try:
            with httpx.Client(http2=True, follow_redirects=True,
                              verify=not _INSECURE_SSL,
                              timeout=httpx.Timeout(60.0, connect=15.0)) as client:
                with client.stream("GET", file_url, headers=headers) as resp:
                    resp.raise_for_status()
                    try:
                        total = int(resp.headers.get("content-length") or 0)
                    except ValueError:
                        total = 0
                    done = 0
                    with open(tmp, "wb") as f:
                        for chunk in resp.iter_bytes(65536):
                            if cancelled and cancelled():
                                raise SourceError("已取消下载")
                            if not chunk:
                                continue
                            f.write(chunk)
                            done += len(chunk)
                            if report:
                                report(done, total)
            os.replace(tmp, dest)
            return True
        except SourceError:
            raise
        except httpx.HTTPStatusError as e:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise SourceError("下载失败：站点返回 HTTP %s" % e.response.status_code)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            return False

    def download_file(self, file_url, dest, report=None, cancelled=None):
        if self._download_httpx(file_url, dest, report=report,
                                cancelled=cancelled):
            return dest
        return super().download_file(file_url, dest, report=report,
                                     cancelled=cancelled)
