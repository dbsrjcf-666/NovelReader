"""奇书网（qishuxia）书源。"""

import html
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from .. import CREATE_NO_WINDOW
from ..htmlutil import strip_tags
from ..models import BookFile, BookHit, BookSource, SearchPage
from ..net import HTTP_UA, SourceError, _http_session, http_get, http_post_text
from .filedownload import FileDownloadMixin

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class QishuxiaSource(FileDownloadMixin, BookSource):
    """qishuxia.com：jieqi 模板，GBK 站点，整本 TXT 直接下载。

    搜索必须 POST /modules/article/search.php 且表单值按 GBK 编码；
    首次访问会返回 403 或一页 JS 跳转挑战，带着站点下发的 Cookie
    重试一次即可拿到正常页面。书籍页里的 txtarticle.php?id=N 直接返回
    整本 TXT（服务器支持 Range），因此走整本下载而不是逐章抓取。
    """

    key = "qishuxia"
    name = "奇书网（内置）"
    home = "https://www.qishuxia.com"
    encoding = "gbk"
    referer = "https://www.qishuxia.com/"
    supports_paging = False
    concurrency = 4  # 仅用于搜索结果补抓；整本下载的并发由 download_connections 控制
    probe_keyword = "斗破苍穹"
    download_suffix = "（奇书网）"
    note = ("整本 TXT 直接下载：搜索（GBK 表单、先过站点验证页、两次搜索间隔 30 秒）"
            " → 书籍页 → TXT 附件，支持分块与断点续传")

    SEARCH_URL = "https://www.qishuxia.com/modules/article/search.php"
    RE_HIT_BLOCK = re.compile(r"<li>(.*?)</li>", re.S)
    RE_HIT_LINK = re.compile(
        r'<span class="s2">\s*<a href="([^"]*?/book/(\d+)/)"[^>]*>(.*?)</a>', re.S)
    RE_HIT_CAT = re.compile(r'<span class="s1">\[(.*?)\]</span>', re.S)
    RE_HIT_LATEST = re.compile(
        r'<span class="s3">\s*<a href="[^"]*"[^>]*>(.*?)</a>', re.S)
    RE_HIT_AUTHOR = re.compile(r'<span class="s4">(.*?)</span>', re.S)
    RE_HIT_DATE = re.compile(r'<span class="s5">(.*?)</span>', re.S)
    RE_CHALLENGE = re.compile(r'window\.location\.href\s*=\s*"([^"]*)"')

    _SEARCH_INTERVAL = 30.0  # 站点硬性限制：两次搜索至少间隔 30 秒
    _search_lock = threading.Lock()
    _last_search = None  # (时间戳, 关键词, hits)

    def _challenge(self, doc):
        """站点验证页：一页只有一行 JS 跳转，正文/目录都不可能是这种结构。"""
        if not doc or len(doc) > 4096:
            return None
        return self.RE_CHALLENGE.search(doc)

    def _get(self, url, retries=5):
        # 奇书网经常先回 403/挑战页并下发 server_name_session，再放行；
        # 必须用同一个 requests 会话重试，否则每轮都会重新拿到 403。
        session = _http_session()
        if session is not None:
            last = None
            for attempt in range(max(3, retries)):
                try:
                    resp = session.get(
                        url, headers={"User-Agent": HTTP_UA,
                                      "Referer": self.referer},
                        timeout=40, allow_redirects=True)
                    doc = resp.content.decode(self.encoding or "gbk", "ignore")
                    if resp.status_code >= 400:
                        last = SourceError("HTTP %d %s" %
                                           (resp.status_code, resp.reason or ""))
                        time.sleep(1.2 + attempt * 0.6)
                        continue
                    m = self._challenge(doc)
                    if m:
                        time.sleep(1.0)
                        target = (urllib.parse.urljoin(url, m.group(1))
                                  if m.group(1) else url)
                        url = target
                        continue
                    if doc.strip():
                        return doc
                except Exception as e:
                    last = e
                time.sleep(1.0 + attempt * 0.6)
            if last:
                raise SourceError("奇书网请求失败：%s" % last)

        last = None
        for attempt in range(retries):
            try:
                doc = http_get(url, self, retries=0, use_cache=False, timeout=40)
            except SourceError as e:
                last = e
                time.sleep(0.8 + attempt * 0.5)
                continue
            m = self._challenge(doc)
            if m:
                time.sleep(0.8)
                target = urllib.parse.urljoin(url, m.group(1)) if m.group(1) else url
                url = target
                continue
            if doc.strip():
                return doc
            time.sleep(0.6)
        raise last or SourceError("站点返回验证页，重试多次仍未通过")

    def _post_search(self, keyword, retries=4):
        last = None
        for attempt in range(retries):
            try:
                doc = http_post_text(
                    self.SEARCH_URL, {"searchkey": keyword}, self,
                    form_encoding="gbk", timeout=40)
            except SourceError as e:
                last = e
                time.sleep(0.8 + attempt * 0.5)
                continue
            if self._challenge(doc):
                time.sleep(0.8)
                continue
            if "间隔时间不得少于" in doc:
                raise SourceError("奇书网限制两次搜索至少间隔 30 秒，请稍后再试")
            if "txt-list" not in doc:
                reason = re.search(r"错误原因：\s*(.*?)<", doc, re.S)
                if reason:
                    raise SourceError("奇书网返回错误：%s" % strip_tags(reason.group(1)))
            if doc.strip():
                return doc
            time.sleep(0.6)
        raise last or SourceError("搜索请求被站点验证页拦截")

    def search(self, keyword, page=1):
        if page > 1:  # 该站搜索不分页，避免翻页时重复下载第一页
            return SearchPage([], page, 1)
        now = time.time()
        with self._search_lock:
            cached = self._last_search
        if cached and now - cached[0] < self._SEARCH_INTERVAL:
            if cached[1] == keyword:
                # 30 秒内重复搜同一个词：直接复用上次结果，少触发一次站点限流
                return SearchPage(list(cached[2]), 1, 1)
            wait = int(self._SEARCH_INTERVAL - (now - cached[0])) + 1
            raise SourceError("奇书网限制两次搜索至少间隔 30 秒，请约 %d 秒后再试" % wait)
        doc = self._post_search(keyword)
        hits = []
        seen = set()
        for block in self.RE_HIT_BLOCK.findall(doc):
            m = self.RE_HIT_LINK.search(block)
            if not m:
                continue
            href, book_id, title = m.groups()
            title = strip_tags(title)
            if not title or book_id in seen:
                continue
            seen.add(book_id)
            cat = self.RE_HIT_CAT.search(block)
            latest = self.RE_HIT_LATEST.search(block)
            author = self.RE_HIT_AUTHOR.search(block)
            date = self.RE_HIT_DATE.search(block)
            hits.append(BookHit(
                title=title,
                url="%s/book/%s/" % (self.home, book_id),
                author=strip_tags(author.group(1)) if author else "",
                latest=strip_tags(latest.group(1)) if latest else "",
                status=strip_tags(cat.group(1)) if cat else "",
                extra={
                    "cat": strip_tags(cat.group(1)) if cat else "",
                    "date": strip_tags(date.group(1)) if date else "",
                },
            ))
        if not hits and "txt-list" not in doc and "没有找到" not in doc:
            raise SourceError("搜索页解析失败，站点结构可能已变化")
        with self._search_lock:
            self._last_search = (time.time(), keyword, hits)
        return SearchPage(hits, 1, 1)

    @staticmethod
    def _og(doc, prop):
        m = re.search(r'<meta[^>]*property="%s"[^>]*content="([^"]*)"'
                      % re.escape(prop), doc, re.I)
        if not m:
            m = re.search(r'<meta[^>]*content="([^"]*)"[^>]*property="%s"'
                          % re.escape(prop), doc, re.I)
        return html.unescape(m.group(1)).strip() if m else ""

    def book_info(self, book_url):
        """书籍页 → 整本 TXT 直链（txtarticle.php?id=）。"""
        doc = self._get(book_url)
        info = BookFile(source_name=self.name, book_url=book_url)
        info.title = self._og(doc, "og:novel:book_name")
        info.author = self._og(doc, "og:novel:author")
        info.status = self._og(doc, "og:novel:status")
        info.category = self._og(doc, "og:novel:category")
        if not info.title:
            tm = re.search(r'<div class="info">.*?<h1>(.*?)</h1>', doc, re.S)
            if tm:
                info.title = strip_tags(tm.group(1))

        im = re.search(r'<div class="desc[^"]*"[^>]*>(.*?)</div>', doc, re.S)
        if not im:
            im = re.search(r'<div class="xdesc"[^>]*>(.*?)</div>', doc, re.S)
        if im:
            intro = strip_tags(im.group(1))
            intro = re.sub(r"^简介[：:]\s*", "", intro)
            if info.title:
                intro = re.sub(r"--\s*%s\s*\.{0,3}$" % re.escape(info.title),
                               "", intro).strip()
            info.intro = intro[:1500]

        fm = re.search(
            r'href="([^"]*?/modules/article/txtarticle\.php\?id=\d+[^"]*)"', doc)
        if not fm:
            raise SourceError("书籍页没有找到 TXT 下载链接（可能已下架）")
        info.file_url = urllib.parse.urljoin(self.home, html.unescape(fm.group(1)))
        info.file_name = "%s.txt" % (info.title or "未命名")
        return info

    def _txt_type(self, url):
        """HEAD 一下 TXT 直链的 Content-Type；拿不到就返回空串（交给下载引擎判断）。"""
        curl = self._curl()
        if not curl:
            return ""
        try:
            proc = subprocess.run(
                [curl, "-sS", "-I", "-L", "--connect-timeout", "15",
                 "--max-time", "30", "-A", HTTP_UA] + self._proxy_args(url) + [url],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=45, creationflags=CREATE_NO_WINDOW)
            head = proc.stdout.decode("latin-1", "ignore")
        except Exception:
            return ""
        found = re.findall(r"content-type:\s*([^\r\n;]+)", head, re.I)
        return found[-1].strip().lower() if found else ""

    def download_file(self, file_url, dest, report=None, cancelled=None):
        """奇书网 TXT 附件依赖书籍页下发的 Cookie，不能交给无 Cookie 的 curl。

        先访问书籍页取得 ``server_name_session``，再用同一个 requests 会话
        流式下载；保留 .part 断点、进度回调和取消支持。
        """
        session = _http_session()
        if session is None:
            return super().download_file(file_url, dest, report=report,
                                         cancelled=cancelled)
        bid = re.search(r"id=(\d+)", file_url)
        warm = ("%s/book/%s/" % (self.home, bid.group(1))) if bid else self.home
        headers = {"User-Agent": HTTP_UA, "Referer": self.referer}
        try:
            session.get(warm, headers=headers, timeout=40, allow_redirects=True)
        except Exception:
            pass
        tmp = dest + ".part"
        attempts = 0
        while True:
            if cancelled and cancelled():
                raise SourceError("已取消下载")
            attempts += 1
            offset = os.path.getsize(tmp) if os.path.exists(tmp) else 0
            req_headers = dict(headers)
            req_headers["Referer"] = warm
            if offset:
                req_headers["Range"] = "bytes=%d-" % offset
            try:
                resp = session.get(file_url, headers=req_headers, timeout=45,
                                   stream=True, allow_redirects=True)
                if resp.status_code not in (200, 206):
                    raise SourceError("奇书网 TXT 附件返回 HTTP %d" % resp.status_code)
                total = 0
                if not resp.headers.get("Content-Encoding"):
                    try:
                        total = int(resp.headers.get("Content-Length") or 0)
                    except ValueError:
                        total = 0
                    if resp.status_code == 206:
                        cr = resp.headers.get("Content-Range") or ""
                        if "/" in cr:
                            try:
                                total = int(cr.rsplit("/", 1)[1])
                            except ValueError:
                                pass
                mode = "ab" if (offset and resp.status_code == 206) else "wb"
                if mode == "wb":
                    offset = 0
                with open(tmp, mode) as f:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if cancelled and cancelled():
                            raise SourceError("已取消下载")
                        if not chunk:
                            continue
                        f.write(chunk)
                        offset += len(chunk)
                        if report:
                            report(offset, total)
                if total and offset < total:
                    raise SourceError("下载不完整（%d/%d 字节）" % (offset, total))
                os.replace(tmp, dest)
                return dest
            except SourceError:
                raise
            except Exception as e:
                if attempts >= 6:
                    raise SourceError("下载失败：%s" % e)
                time.sleep(min(8, attempts * 1.5))
