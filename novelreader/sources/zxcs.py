"""知轩藏书（zxcs）书源。"""

import html
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from .. import CREATE_NO_WINDOW
from ..htmlutil import strip_tags
from ..models import BookFile, BookHit, BookSource, SearchPage
from ..net import HTTP_UA, SourceError, _detect_encoding, http_get
from .filedownload import FileDownloadMixin

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class ZxcsSource(FileDownloadMixin, BookSource):
    """zxcs.zip：知轩藏书，精校 TXT 站，整本文件直接下载，没有章节页。"""

    key = "zxcs"
    name = "知轩藏书（内置）"
    home = "https://zxcs.zip"
    encoding = "utf-8"  # 页面是 UTF-8（下载的 TXT 是 GBK，由阅读器自动识别）
    referer = "https://zxcs.zip/"
    supports_paging = True
    timeout = 45
    extra_headers = {"Accept-Language": "zh-CN,zh;q=0.9"}
    probe_keyword = "诡秘之主"
    download_suffix = "（知轩校对版）"
    note = "精校 TXT 直接下载：搜索 → 书籍页 → 整本 TXT，不逐章抓取（站点较慢，超时已放宽）"

    RE_TILE = re.compile(r'<a[^>]*href="/book/(\d+)\.html"[^>]*>', re.S)
    RE_LINK_TEXT = re.compile(r'<span[^>]*class="link[^"]*"[^>]*>(.*?)</span>', re.S)

    def _get(self, url, timeout=40):
        """优先用 curl（站点对 Python 的 HTTP/1.1 客户端经常长时间不响应），
        curl 不存在时退回 http_get。"""
        curl = self._curl()
        if not curl:
            return http_get(url, self, retries=0, timeout=40)
        try:
            proc = subprocess.run(
                [curl, "-sS", "-L", "--compressed", "--fail",
                 "--retry", "1", "--retry-delay", "2", "--connect-timeout", "15",
                 "--max-time", str(timeout),
                 "-A", HTTP_UA,
                 "-H", "Accept-Language: zh-CN,zh;q=0.9"] + self._proxy_args(url) + [url],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=timeout * 2 + 20, creationflags=CREATE_NO_WINDOW)
        except Exception as e:
            raise SourceError("知轩藏书请求超时：%s" % e)
        raw = proc.stdout
        if proc.returncode == 0 and len(raw) > 200:
            enc = self.encoding or _detect_encoding(raw)
            return raw.decode(enc, errors="ignore")
        reasons = {6: "域名解析失败", 7: "连接失败", 28: "连接超时",
                   35: "SSL 握手失败", 52: "服务器无响应", 56: "连接被重置"}
        reason = reasons.get(proc.returncode, "curl 退出码 %s" % proc.returncode)
        try:
            # curl 不认某些系统代理/PAC，Python 会读系统代理，再试一次
            return http_get(url, self, retries=0, timeout=40)
        except Exception as e2:
            raise SourceError("知轩藏书%s（已尝试系统代理仍失败：%s）"
                              % (reason, str(e2)[:60]))

    def search(self, keyword, page=1):
        url = "%s/search?q=%s&page=%d" % (
            self.home, urllib.parse.quote(keyword), page)
        doc = self._get(url)
        return self._parse_hits(doc, page)

    def _parse_hits(self, doc, page=1):
        hits = []
        seen = set()
        starts = list(self.RE_TILE.finditer(doc))
        for i, m in enumerate(starts):
            book_id = m.group(1)
            if book_id in seen:
                continue
            end = starts[i + 1].start() if i + 1 < len(starts) else len(doc)
            seg = doc[m.end():min(end, m.end() + 2500)]
            tm = self.RE_LINK_TEXT.search(seg)
            if not tm:
                continue
            text = strip_tags(tm.group(1))
            title_m = re.search(r"《(.+?)》", text)
            if not title_m:
                continue
            title = title_m.group(1).strip()
            author = ""
            am = re.search(r"作者[：:]\s*([^\s（(]+)", text)
            if am:
                author = am.group(1).strip()
            seen.add(book_id)
            hits.append(BookHit(
                title=title,
                url="%s/book/%s.html" % (self.home, book_id),
                author=author,
                status="校对版" if "校对" in text[:100] else "",
            ))
        total = page
        for n in re.findall(r"[?&]page=(\d+)", doc):
            total = max(total, int(n))
        if len(hits) >= 10:
            total = max(total, page + 1)
        return SearchPage(hits, page, total)

    def book_info(self, book_url):
        doc = self._get(book_url)
        return self._parse_book(doc, book_url)

    def _parse_book(self, doc, book_url):
        info = BookFile(source_name=self.name, book_url=book_url)

        m = re.search(r"<h2[^>]*>.*?<a[^>]*href=\"/book/[^\"]+\"[^>]*>(.*?)</a>",
                      doc, re.S)
        line = strip_tags(m.group(1)) if m else ""
        tm = re.search(r"《(.+?)》", line)
        if tm:
            info.title = tm.group(1).strip()

        fields = (("作者", "author"), ("状态", "status"), ("TXT大小", "size_text"),
                  ("字数", "words"), ("校对", "proof"), ("分类", "category"))
        for label, attr in fields:
            fm = re.search(r"【%s】[：:](.*?)</p>" % label, doc, re.S)
            if fm:
                setattr(info, attr, strip_tags(fm.group(1)).strip())

        im = re.search(r"【内容简介】[：:](.*?)</p>", doc, re.S)
        if im:
            info.intro = strip_tags(im.group(1)).strip()[:1500]

        fm = re.search(r'href="(https://download\.zxcs\.zip/[^"]+)"', doc)
        if not fm:
            raise SourceError("书籍页没有找到 TXT 下载链接（可能已下架）")
        info.file_url = html.unescape(fm.group(1))
        info.file_name = os.path.basename(urllib.parse.unquote(info.file_url))
        if not info.title:
            info.title = os.path.splitext(info.file_name)[0]
        if not info.author:
            am = re.search(r"作者[：:]\s*([^\s（(]+)", line)
            if am:
                info.author = am.group(1).strip()
        return info
