"""网络抓取：限速、页面缓存、编码识别、HTTP 请求与更新检查。"""

import codecs
import http.cookiejar
import json
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
try:
    import requests as _requests
except Exception:
    _requests = None
from . import APP_VERSION, UPDATE_API_URL, UPDATE_RELEASES_URL, UPDATE_REPO
from .settings import SETTINGS

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
HTTP_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

REQUEST_INTERVAL = 0.35  # 同一域名两次请求的初始间隔（秒），避免被站点限流

MIN_REQUEST_INTERVAL = 0.22  # 连续成功后允许的下限

MAX_REQUEST_INTERVAL = 2.5  # 连续失败后的上限

FETCH_TIMEOUT = 25

FETCH_RETRIES = 2

CACHE_TTL = 300  # 页面缓存（秒），同一本书重复下载/翻页时省请求

_net_lock = threading.Lock()
_host_last_time = {}
_host_locks = {}
_host_interval = {}
_host_paused_until = {}  # 被限流的域名 → 冷却截止时间（time.time()）
_host_pause_status = {}  # 被限流的域名 → 触发冷却的状态码（429 限流 / 403 拒绝访问）

_capture_local = threading.local()  # 书源诊断：记录本线程最近抓到的页面

_wait_callback_local = threading.local()  # 限流/退避等待时的提示回调（按线程）


def set_wait_callback(callback):
    """设置当前线程的“等待提示”回调，返回之前的回调（便于 finally 还原）。

    回调收到一句中文说明（例如“站点限流，约 8 秒后重试…”），由搜索线程转成界面提示。
    """
    prev = getattr(_wait_callback_local, "callback", None)
    _wait_callback_local.callback = callback
    return prev


def notify_wait(message):
    """调用当前线程的等待提示回调；没设置时什么都不做。"""
    cb = getattr(_wait_callback_local, "callback", None)
    if cb is None:
        return
    try:
        cb(str(message))
    except Exception:
        pass

_response_cache = {}

_response_cache_lock = threading.Lock()

_RESPONSE_CACHE_MAX_CHARS = 6000000  # 页面缓存总量上限（字符），整本下载时不至于吃光内存

# 默认校验 HTTPS 证书；个别证书有问题的站点可在设置里显式放宽
_INSECURE_SSL = False

def set_insecure_ssl(flag):
    global _INSECURE_SSL
    _INSECURE_SSL = bool(flag)

_host_family_pref = {}  # host(lower) → socket.AF_INET / socket.AF_INET6（默认 IPv4 优先）

HOST_FAMILY_KEY = "net/host_family"  # settings.json：记住哪些域名优先用 IPv6（跨重启生效）


def load_host_family_prefs():
    """从 settings.json 读回记住的地址族偏好：重启后首个请求不必再撞一次 403。"""
    try:
        raw = SETTINGS.value(HOST_FAMILY_KEY, "", type=str)
        data = json.loads(raw) if raw else {}
    except Exception:
        data = {}
    if not isinstance(data, dict):
        return _host_family_pref
    for host, name in data.items():
        key = str(host or "").strip().lower()
        if not key:
            continue
        if str(name).lower() == "ipv6":
            _host_family_pref[key] = socket.AF_INET6
        elif str(name).lower() == "ipv4":
            _host_family_pref[key] = socket.AF_INET
    return _host_family_pref


def _save_host_family_prefs():
    try:
        payload = {host: ("ipv6" if fam == socket.AF_INET6 else "ipv4")
                   for host, fam in _host_family_pref.items()
                   if fam in (socket.AF_INET, socket.AF_INET6)}
        SETTINGS.setValue(HOST_FAMILY_KEY, json.dumps(payload, ensure_ascii=False))
    except Exception:
        pass


def _prefer_ipv4_dns():
    """让 DNS 解析结果里的 IPv4 排在 IPv6 前面（IPv6 仍保留做兜底）。

    requests / urllib / httpx 都按 getaddrinfo 返回顺序建连接；本机到部分
    Cloudflare 站点（如天空书屋）的 IPv6 线路直接 RST，而 IPv4 完全正常，
    按原顺序尝试就会整站报“连接被重置”。在函数的返回结果里把 AF_INET
    排到最前即可统一解决，且不会丢掉纯 IPv6 的站点。

    但 Cloudflare 上有些站点的 IPv4 出口被风控（403）、IPv6 正常，所以支持
    按域名切换优先地址族（见 flip_host_family）：http_get 遇到 403 会换另一个
    地址族再试一次，并把选择记在 _host_family_pref 里。
    """
    orig = socket.getaddrinfo
    if getattr(orig, "_nr_ipv4_first", False):
        return

    def ipv4_first(*args, **kwargs):
        res = orig(*args, **kwargs)
        try:
            host = args[0] if args else kwargs.get("host")
            pref = _host_family_pref.get(str(host or "").lower())
            if pref == socket.AF_INET6:
                v6 = [r for r in res if r[0] == socket.AF_INET6]
                other = [r for r in res if r[0] != socket.AF_INET6]
                if v6 and other:
                    return v6 + other
                return res
            v4 = [r for r in res if r[0] == socket.AF_INET]
            other = [r for r in res if r[0] != socket.AF_INET]
            if v4 and other:
                return v4 + other
        except Exception:
            pass
        return res

    ipv4_first._nr_ipv4_first = True
    socket.getaddrinfo = ipv4_first


def flip_host_family(host):
    """在 IPv4 / IPv6 之间切换该域名的优先地址族，返回切换后优先的地址族。

    切换结果写进 settings.json：下次启动直接用，不用再等一次 403 才翻过来。
    """
    key = str(host or "").lower()
    cur = _host_family_pref.get(key)
    nxt = socket.AF_INET6 if cur != socket.AF_INET6 else socket.AF_INET
    _host_family_pref[key] = nxt
    _save_host_family_prefs()
    return nxt


def host_family(host):
    """该域名当前优先的地址族（默认 AF_INET）。"""
    return _host_family_pref.get(str(host or "").lower(), socket.AF_INET)

_prefer_ipv4_dns()
load_host_family_prefs()

def _cache_get(url, ttl):
    """读取页面缓存；过期或不存在返回 None。加锁避免并发遍历/写入冲突。"""
    with _response_cache_lock:
        cached = _response_cache.get(url)
        if cached and time.time() - cached[0] < ttl:
            return cached[1]
    return None

def _cache_put(url, text):
    """写入页面缓存，并按“最久未用 + 总字符数”淘汰，避免只限条数时占满内存。"""
    with _response_cache_lock:
        _response_cache[url] = (time.time(), text)
        total = 0
        for _ts, cached_text in _response_cache.values():
            total += len(cached_text)
        while total > _RESPONSE_CACHE_MAX_CHARS and len(_response_cache) > 1:
            oldest = min(_response_cache.items(), key=lambda kv: kv[1][0])
            total -= len(oldest[1][1])
            _response_cache.pop(oldest[0], None)

class SourceError(Exception):
    """书源抓取/解析失败的统一异常。"""

class HTTPStatusError(SourceError):
    """站点返回了 HTTP 错误状态（404/403/503 等）——说明网络是通的，是站点拒绝。"""

    def __init__(self, status, reason="", retry_after=0.0, url=""):
        self.status = int(status or 0)
        self.reason = str(reason or "")
        self.retry_after = max(0.0, float(retry_after or 0.0))
        self.url = url or ""
        host = urllib.parse.urlparse(self.url).netloc if self.url else ""
        if self.status == 429:
            text = "HTTP 429 站点限流" + (
                "（需等待 %d 秒）" % int(self.retry_after) if self.retry_after else "")
        else:
            text = "HTTP %s %s" % (self.status, self.reason)
        if host:
            text = "请求失败：%s（%s）" % (host, text)
        super().__init__(text)

class RateLimitError(HTTPStatusError):
    """HTTP 429：站点限流，通常带 Retry-After；换镜像或等一会儿再请求。"""

RATE_LIMIT_AUTO_WAIT = 30.0  # Retry-After 不超过这个值就在 http_get 里自己等，超过则交给上层（换镜像/暂停）
_RETRY_STATUSES = (500, 502, 503, 504)  # 网关/上游偶发错误：退避重试大概率能过
ACCESS_DENIED_STATUSES = (403, 451)     # 站点明确拒绝（多为短时封禁/风控）：暂停该域名，别继续打
ACCESS_DENIED_PAUSE = 120.0             # 403 后该域名的冷却秒数

def is_access_denied(err):
    """是否是站点拒绝访问（403/451）——继续重试只会让封禁时间变长。"""
    return (isinstance(err, HTTPStatusError)
            and int(getattr(err, "status", 0) or 0) in ACCESS_DENIED_STATUSES)

def is_retryable_status(err):
    """5xx 网关错误：值得退避后重试。"""
    return (isinstance(err, HTTPStatusError)
            and int(getattr(err, "status", 0) or 0) in _RETRY_STATUSES)

def _parse_retry_after(value):
    """解析 Retry-After：既可能是秒数，也可能是 HTTP 日期。"""
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return max(0.0, float(text))
    except Exception:
        pass
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(text)
        return max(0.0, dt.timestamp() - time.time())
    except Exception:
        return 0.0

def mark_host_rate_limited(host, retry_after=0.0, status=429):
    """记住“这个域名被限流了”：后续请求到该域名前先等，且把它的请求间隔拉长。

    status 记录触发冷却的状态码：429 走限流语义（可等 Retry-After 再试），
    403/451 走“拒绝访问”语义（别重试，换镜像或稍后再说）。
    """
    wait = max(float(retry_after or 0.0), 1.0)
    with _net_lock:
        until = max(_host_paused_until.get(host, 0.0), time.time() + wait)
        _host_paused_until[host] = until
        _host_pause_status[host] = int(status or 429)
        cur = _host_interval.get(host, REQUEST_INTERVAL)
        # 限流后把该域名的请求间隔明显拉长（之后成功也会很慢地回落）
        _host_interval[host] = min(10.0, max(cur * 2.0, cur + 1.5))
    return wait

def host_paused_for(host):
    """该域名还要被限流多少秒（0 表示没有处于限流冷却）。"""
    with _net_lock:
        until = _host_paused_until.get(host, 0.0)
    return max(0.0, until - time.time())

def host_pause_status(host):
    """该域名当前冷却的原因状态码（默认 429）。"""
    with _net_lock:
        return int(_host_pause_status.get(host, 429) or 429)

def _paused_error(url):
    """域名还在冷却里就直接给出错误：所有书源统一遵守冷却，别继续打被封的域名。"""
    host = urllib.parse.urlparse(url).netloc
    paused = host_paused_for(host)
    if paused <= 0.5:
        return None
    status = host_pause_status(host)
    if status in ACCESS_DENIED_STATUSES:
        return HTTPStatusError(status, "冷却中，%d 秒后可再试" % int(paused + 0.999),
                               paused, url)
    return RateLimitError(429, "限流冷却中", paused, url)

def start_capture():
    """开始记录本线程抓到的页面（书源诊断用）；返回接收列表。"""
    items = []
    _capture_local.items = items
    return items

def stop_capture():
    """停止记录并返回本线程期间抓到的 [(url, text), ...]。"""
    items = getattr(_capture_local, "items", None) or []
    _capture_local.items = None
    return list(items)

def _record_capture(url, text):
    items = getattr(_capture_local, "items", None)
    if items is None:
        return
    try:
        items.append((str(url), str(text)))
        del items[:-8]  # 只留最近几页，避免长时间抓取吃掉内存
    except Exception:
        pass

def _throttle(host, min_interval=None):
    """同一域名限制请求的“起始频率”，但按站点表现自适应。

    连续成功时逐步缩短间隔；超时/503/429 等失败后拉长，避免加线程后
    把站点打挂。锁只在排队时持有，网络 IO 在锁外进行。
    min_interval 是书源自带的请求间隔下限（比如限流很紧的站点设大一些）。
    """
    with _net_lock:
        lock = _host_locks.get(host)
        if lock is None:
            lock = _host_locks[host] = threading.Lock()
        interval = _host_interval.get(host, REQUEST_INTERVAL)
        if min_interval:
            interval = max(interval, float(min_interval))
    with lock:
        now = time.time()
        wait = interval - (now - _host_last_time.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        _host_last_time[host] = time.time()

def _note_host_result(host, ok):
    with _net_lock:
        current = _host_interval.get(host, REQUEST_INTERVAL)
        if ok:
            # 慢慢回落：被限流过的站点不能很快又回到高频率，否则会反复 429
            current = max(MIN_REQUEST_INTERVAL, current * 0.97)
        else:
            current = min(MAX_REQUEST_INTERVAL, current * 1.45 + 0.08)
        _host_interval[host] = current

def _detect_encoding(raw, fallback="utf-8"):
    """从 <meta> / 响应头里的 charset 判断编码，兼容 GBK 系站点。

    gb2312/gbk 一律按 gb18030 解码（超集，不会丢字）；站点偶尔会写错的
    charset 名（x-user-defined 之类）先在 codecs 里校验，不认识就回退默认，
    避免 raw.decode() 抛 LookupError 把整次抓取判为失败。
    """
    head = raw[:4096]
    m = re.search(rb'charset\s*=\s*["\']?\s*([A-Za-z0-9_\-]+)', head, re.I)
    if not m:
        return fallback
    name = m.group(1).decode("ascii", "ignore").strip().lower()
    if name in ("gb2312", "gbk", "gb18030", "x-gbk", "gb_2312-80"):
        return "gb18030"
    if name in ("utf8", "utf-8"):
        return "utf-8"
    try:
        codecs.lookup(name)
    except LookupError:
        return fallback
    return name

_HTTP_SESSION_LOCAL = threading.local()

_HTTP_COOKIE_LOCAL = threading.local()

def _http_session():
    """每个抓取线程一个 requests Session，复用 TCP/TLS 连接（章节页提速）。"""
    if _requests is None:
        return None
    session = getattr(_HTTP_SESSION_LOCAL, "session", None)
    if session is None:
        session = _requests.Session()
        session.headers.clear()  # 保持与原 urllib 请求一致的最小请求头
        _HTTP_SESSION_LOCAL.session = session
    return session

def _urllib_opener():
    """urllib 兜底路径同样保留 Cookie。

    部分站点（奇书网）首次访问先返回 403/JS 挑战页并下发 Cookie，
    带着 Cookie 再请求一次才给正文；没有 Cookie 罐时下载会一直失败。
    """
    opener = getattr(_HTTP_COOKIE_LOCAL, "opener", None)
    if (opener is None
            or getattr(_HTTP_COOKIE_LOCAL, "opener_insecure", None) != _INSECURE_SSL):
        ctx = (ssl._create_unverified_context() if _INSECURE_SSL
               else ssl.create_default_context())
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            urllib.request.HTTPSHandler(context=ctx))
        _HTTP_COOKIE_LOCAL.opener = opener
        _HTTP_COOKIE_LOCAL.opener_insecure = _INSECURE_SSL
    return opener

def _fetch_bytes_requests(url, headers, timeout, method="GET", data=None):
    session = _http_session()
    if session is None:
        return None
    resp = session.request(method, url, headers=headers, data=data,
                           timeout=(min(10, timeout), timeout),
                           stream=True, allow_redirects=True,
                           verify=not _INSECURE_SSL)
    try:
        if resp.status_code >= 400:
            retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
            cls = RateLimitError if resp.status_code == 429 else HTTPStatusError
            raise cls(resp.status_code, resp.reason or "", retry_after, url)
        deadline = time.monotonic() + timeout
        chunks = []
        for chunk in resp.iter_content(65536):
            if time.monotonic() > deadline:
                raise TimeoutError("读取超时（%d 秒）" % timeout)
            if chunk:
                chunks.append(chunk)
        return b"".join(chunks)
    finally:
        resp.close()

def _fetch_bytes_urllib(url, headers, timeout, method="GET", data=None):
    """原来的 urllib 实现：用独立线程兜底，防止站点慢慢吐字节卡死。

    注意 opener 必须在调用线程创建再交给子线程：Cookie 罐是线程局部的，
    在子线程里创建会导致每次请求都丢掉上一页下发的 Cookie。
    """
    req = urllib.request.Request(url, headers=headers, data=data, method=method)
    opener = _urllib_opener()
    box = {}

    def fetch():
        try:
            with opener.open(req, timeout=timeout) as resp:
                deadline = time.monotonic() + timeout
                chunks = []
                while True:
                    if time.monotonic() > deadline:
                        raise TimeoutError("读取超时（%d 秒）" % timeout)
                    chunk = (resp.read1(65536) if hasattr(resp, "read1")
                             else resp.read(65536))
                    if not chunk:
                        break
                    chunks.append(chunk)
                box["raw"] = b"".join(chunks)
        except urllib.error.HTTPError as e:
            retry_after = _parse_retry_after(e.headers.get("Retry-After") if e.headers else "")
            cls = RateLimitError if e.code == 429 else HTTPStatusError
            box["err"] = cls(e.code, e.reason or "", retry_after, url)
        except Exception as e:
            box["err"] = e

    th = threading.Thread(target=fetch, daemon=True)
    th.start()
    th.join(timeout + 2)
    if th.is_alive():
        raise TimeoutError("请求超时（%d 秒）" % timeout)
    if "err" in box:
        raise box["err"]
    return box["raw"]

def _ssl_failure_hint(err):
    """证书校验失败时提示一次设置入口，避免用户只看到 SourceError。"""
    if _INSECURE_SSL:
        return ""
    text = str(err).lower()
    if ("certificate_verify_failed" in text
            or "certificate verify failed" in text
            or "self-signed certificate" in text
            or "self signed certificate" in text
            or "hostname mismatch" in text
            or "certificate is not yet valid" in text
            or "certificate has expired" in text):
        return "（HTTPS 证书校验失败；如确认站点可信，可在 设置 → 忽略 HTTPS 证书错误 中开启）"
    return ""

def http_get(url, source=None, encoding=None, use_cache=True, ttl=CACHE_TTL,
             retries=None, timeout=None):
    """抓取页面并解码为文本。失败抛 SourceError（含原因，便于界面提示）。"""
    if use_cache:
        cached = _cache_get(url, ttl)
        if cached is not None:
            return cached
    paused_err = _paused_error(url)
    if paused_err is not None:
        raise paused_err

    # 注意：部分站点（如天空书屋的 CDN）遇到 Accept-Language 会直接 503，
    # 所以这里只保留最小必要请求头，Referer 由各书源按需提供。
    headers = {"User-Agent": HTTP_UA}
    referer = getattr(source, "referer", None) if source is not None else None
    if referer:
        headers["Referer"] = referer
    extra = getattr(source, "extra_headers", None) if source is not None else None
    if extra:
        headers.update(extra)
    last_err = None
    total_tries = (FETCH_RETRIES if retries is None else retries) + 1
    wait_timeout = (timeout
                    or (getattr(source, "timeout", None) if source is not None else None)
                    or FETCH_TIMEOUT)
    min_interval = getattr(source, "request_interval", None) if source is not None else None
    host = urllib.parse.urlparse(url).netloc
    attempt = 0
    family_flipped = False  # 是否已换过地址族（IPv4 ↔ IPv6）重试，只换一次
    while attempt < total_tries:
        try:
            _throttle(host, min_interval=min_interval)
            raw = None
            if _requests is not None:
                try:
                    raw = _fetch_bytes_requests(url, headers, wait_timeout)
                except HTTPStatusError:
                    raise  # 已经拿到站点的有效 HTTP 响应，换 urllib 再请求一次没有意义
                except Exception:
                    raw = None  # 兼容个别拒绝 requests 默认头的站点，退回 urllib
            if raw is None:
                raw = _fetch_bytes_urllib(url, headers, wait_timeout)
            enc = encoding or (getattr(source, "encoding", None) if source else None) \
                  or _detect_encoding(raw)
            text = raw.decode(enc, errors="ignore")
            _record_capture(url, text)
            if use_cache:
                _cache_put(url, text)
            _note_host_result(host, True)
            return text
        except RateLimitError as e:
            last_err = e
            mark_host_rate_limited(host, e.retry_after, status=429)
            _note_host_result(host, False)
            # Retry-After 很长（例如 300 秒）时自己等没意义：直接抛给上层换镜像/暂停
            if attempt < total_tries - 1 and e.retry_after <= RATE_LIMIT_AUTO_WAIT:
                wait = min(RATE_LIMIT_AUTO_WAIT,
                           max(e.retry_after, 1.0 + attempt * 1.5))
                notify_wait("站点限流（HTTP 429），约 %d 秒后重试…" % _ceil_secs(wait))
                time.sleep(wait)
                attempt += 1
                continue
            raise
        except HTTPStatusError as e:
            last_err = e
            if e.status in ACCESS_DENIED_STATUSES and not family_flipped:
                # 403：Cloudflare 上常见“同一个站 IPv4 被风控、IPv6 正常”。换地址族再试一次
                # （不消耗重试次数）；不行再暂停域名并抛给上层。
                family_flipped = True
                flip_host_family(host)
                continue
            if e.status in _RETRY_STATUSES and attempt < total_tries - 1:
                # 500/502/503/504：上游抖动/网关错误，退避后重试（带 Retry-After 就按它等）
                _note_host_result(host, False)
                wait = e.retry_after if e.retry_after > 0 else min(12.0, 1.5 * (2 ** attempt))
                notify_wait("站点返回 HTTP %d，约 %d 秒后重试…"
                            % (e.status, _ceil_secs(wait)))
                time.sleep(wait)
                attempt += 1
                continue
            if e.status in ACCESS_DENIED_STATUSES:
                # 403/451：站点在拒绝我们（IP 被临时封禁/风控），暂停该域名
                mark_host_rate_limited(host, ACCESS_DENIED_PAUSE, status=e.status)
            raise  # 404/403 等：重试也不会变好，别浪费时间
        except Exception as e:
            last_err = e
            _note_host_result(host, False)
            if not family_flipped and _looks_connection_error(e):
                # 连接被重置/断开（IPv6 RST 之类）：换地址族再试一次
                family_flipped = True
                flip_host_family(host)
                continue
            if attempt < total_tries - 1:
                wait = 1.0 + attempt * 0.8
                notify_wait("请求失败，约 %d 秒后重试…" % _ceil_secs(wait))
                time.sleep(wait)
                attempt += 1
                continue
            attempt += 1
    raise SourceError("请求失败：%s（%s）%s" % (
        host, last_err, _ssl_failure_hint(last_err)))


def _looks_connection_error(err):
    text = str(err).lower()
    return any(k in text for k in ("connection", "reset", "aborted", "refused",
                                   "remote end closed", "eof", "10054", "10061"))


def _ceil_secs(seconds):
    """等待秒数向上取整（0.4 秒也显示成“约 1 秒”，免得提示 0 秒）。"""
    try:
        return max(1, int(float(seconds) + 0.999))
    except Exception:
        return 1

def http_get_json(url, source=None):
    text = http_get(url, source=source, use_cache=False)
    try:
        return json.loads(text)
    except Exception as e:
        raise SourceError("接口返回的不是合法 JSON：%s" % e)

def parse_version(text):
    """把 'v1.2.3' 之类的版本号转成可比较的元组；解析不出数字时返回 ()。"""
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(x) for x in nums[:4]) if nums else ()

def update_asset_api_url(asset_id):
    """Release 附件经 API 下载的地址（api.github.com 通常比 github.com 更好连）。"""
    return "https://api.github.com/repos/%s/releases/assets/%s" % (UPDATE_REPO, asset_id)

def check_for_update(timeout=8):
    """查询 GitHub 最新 Release。

    返回 dict(version, name, notes, url, assets) 表示有新版本；返回 None 表示已是最新；
    网络或返回异常抛 SourceError。
    """
    try:
        raw = http_get(UPDATE_API_URL, use_cache=False, retries=0, timeout=timeout)
    except Exception as e:
        raise SourceError("检查更新失败：%s" % e)
    try:
        data = json.loads(raw)
    except Exception as e:
        raise SourceError("检查更新失败：返回内容不是合法 JSON（%s）" % e)
    if not isinstance(data, dict):
        raise SourceError("检查更新失败：返回格式异常")
    tag = str(data.get("tag_name") or data.get("name") or "").strip()
    latest = parse_version(tag)
    if not latest or latest <= parse_version(APP_VERSION):
        return None
    assets = []
    for a in data.get("assets") or []:
        if not isinstance(a, dict) or not a.get("browser_download_url"):
            continue
        asset_id = int(a.get("id") or 0)
        assets.append({"name": str(a.get("name") or ""),
                       "url": str(a.get("browser_download_url") or ""),
                       "size": int(a.get("size") or 0),
                       "id": asset_id,
                       "digest": str(a.get("digest") or ""),
                       "api_url": update_asset_api_url(asset_id) if asset_id else ""})
    return {
        "version": tag,
        "name": str(data.get("name") or tag),
        "notes": str(data.get("body") or "").strip(),
        "url": str(data.get("html_url") or UPDATE_RELEASES_URL),
        "assets": assets,
    }

def http_post_text(url, form, source=None, encoding=None, timeout=None,
                   form_encoding="utf-8"):
    """POST 表单并解码为文本；供只接受 POST 搜索的书源使用。

    form_encoding 用于表单值本身的字符集（GBK 站点必须用 gbk 编码表单，
    否则服务端按 GBK 解码会得到乱码关键词）；encoding 仍只负责响应解码。
    """
    headers = {"User-Agent": HTTP_UA,
               "Content-Type": "application/x-www-form-urlencoded"}
    referer = getattr(source, "referer", None) if source is not None else None
    if referer:
        headers["Referer"] = referer
    extra = getattr(source, "extra_headers", None) if source is not None else None
    if extra:
        headers.update(extra)
    body = urllib.parse.urlencode(
        form, encoding=form_encoding, errors="ignore").encode("ascii")
    wait_timeout = timeout or getattr(source, "timeout", None) or FETCH_TIMEOUT
    host = urllib.parse.urlparse(url).netloc
    paused_err = _paused_error(url)
    if paused_err is not None:
        raise paused_err
    last_err = None
    for attempt in range(3):
        try:
            _throttle(host)
            raw = None
            if _requests is not None:
                try:
                    raw = _fetch_bytes_requests(
                        url, headers, wait_timeout, method="POST", data=body)
                except Exception:
                    raw = None
            if raw is None:
                raw = _fetch_bytes_urllib(
                    url, headers, wait_timeout, method="POST", data=body)
            enc = encoding or (getattr(source, "encoding", None) if source else None) \
                  or _detect_encoding(raw)
            _note_host_result(host, True)
            text = raw.decode(enc, errors="ignore")
            _record_capture(url, text)
            return text
        except Exception as e:
            last_err = e
            _note_host_result(host, False)
            if isinstance(e, RateLimitError):
                mark_host_rate_limited(host, e.retry_after, status=429)
            elif is_access_denied(e):
                mark_host_rate_limited(host, ACCESS_DENIED_PAUSE, status=e.status)
                break
            if attempt < 2:
                time.sleep(1.0 + attempt * 0.8)
    raise SourceError("搜索请求失败：%s%s" % (last_err, _ssl_failure_hint(last_err)))
