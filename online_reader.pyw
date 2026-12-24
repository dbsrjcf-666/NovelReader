#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
无边框桌面小说阅读器（含纯净模式、书架、快捷键说明、网络书源）
依赖: pip install PySide6
可选: pip install requests（复用连接，章节下载更快；未安装自动回退）
可选: pip install httpx[http2] brotli（天天小说库等文本站走 HTTP/2 + Brotli 下载更快）
可选: pip install keyboard
运行: 双击本文件，或 python online_reader.pyw [book.txt|book.epub]

双击时 Windows 用 py 启动器挑默认解释器（可能不是装了 PySide6 的那个），
文件开头有一小段引导逻辑：发现当前解释器没有 PySide6 会自动改用项目里
的 .venv 或 py -0p 里任一可用的解释器重启，找不到才弹窗说明原因。

内置书源:
    笔趣阁      https://www.bqg9.xyz          逐章抓取
    搬山人小说网 https://www.banshanren.app/  自动匹配可用站点（回家的路）
    天空书屋    https://m.tkshuw.com          逐章抓取
    知轩藏书    https://zxcs.zip              精校 TXT 整本直下（无章节页，支持断点续传）
    80小说网    https://www.80txt.net         逐章抓取（正文为 base64 段落）
    云轩阁      https://www.yunxuange.com      逐章抓取（目录/正文均分页）
    奇书网      https://www.qishuxia.com      整本 TXT 直下（无章节页，支持断点续传）
    宝书网      https://www.baoshubook.com    逐章抓取（getdlist 接口补全目录）
    书库小说    http://www.sjshuku.com         逐章抓取（详情页整本目录）
    天天小说库  https://www.ttnovels.com     已注册（裸域易 503，优先 www）
"""

import os
import subprocess
import sys

# ---------------- 启动引导（必须在 import PySide6 之前） ----------------
# 双击 .pyw 时 Windows 走 py 启动器（C:\Windows\pyw.exe），它会选“最新的”
# Python，而不是项目 .venv。默认解释器没装 PySide6 时 pythonw 不显示任何
# 错误、双击看起来就是“没反应”，所以这里先自检并换解释器重启自己。

_BOOT_FLAG = "NR_READER_BOOTSTRAPPED"
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _boot_log(message):
    """引导阶段的日志：此时还没装好 PySide6，不能依赖 Qt 和 SETTINGS。"""
    try:
        import time
        base = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
        folder = os.path.join(base, "MinimalReader", "logs")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "boot.log"), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message))
    except Exception:
        pass


def _boot_pythonw(path):
    """python.exe → 同目录 pythonw.exe，重启后不弹黑框。"""
    folder, name = os.path.split(path)
    if name.lower() in ("python.exe", "python3.exe"):
        cand = os.path.join(folder, "pythonw.exe")
        if os.path.isfile(cand):
            return cand
    return path


def _boot_has_pyside6(python):
    try:
        proc = subprocess.run(
            [python, "-c", "import PySide6"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=30, creationflags=_CREATE_NO_WINDOW)
        return proc.returncode == 0
    except Exception:
        return False


def _boot_candidates():
    """先找项目内的 venv，再问 py 启动器要一份解释器清单（新的在前）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    paths = []
    for rel in (os.path.join(".venv", "Scripts", "python.exe"),
                os.path.join("venv", "Scripts", "python.exe"),
                os.path.join(".venv", "Scripts", "pythonw.exe"),
                os.path.join("venv", "Scripts", "pythonw.exe")):
        path = os.path.join(here, rel)
        if os.path.isfile(path):
            paths.append(path)
    try:
        out = subprocess.run(["py", "-0p"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=20,
                             creationflags=_CREATE_NO_WINDOW)
        text = out.stdout.decode("utf-8", "replace")
        for line in text.splitlines():
            # 形如 " -V:3.10          C:\...\Python310\python.exe"（* 标记默认）
            parts = line.replace("*", " ").split()
            if parts and parts[-1].lower().endswith(("python.exe", "pythonw.exe")):
                paths.append(parts[-1])
    except Exception:
        pass

    seen = {os.path.normcase(os.path.abspath(sys.executable))}
    for path in paths:
        try:
            key = os.path.normcase(os.path.abspath(path))
        except Exception:
            continue
        if key in seen or not os.path.isfile(path):
            continue
        seen.add(key)
        yield path


def _boot_relaunch():
    """找一个装了 PySide6 的解释器重启自己；成功返回 True。"""
    if os.environ.get(_BOOT_FLAG):
        return False  # 子进程也缺 PySide6：别再递归启动
    script = os.path.abspath(__file__)
    for cand in _boot_candidates():
        if not _boot_has_pyside6(cand):
            continue
        exe = _boot_pythonw(cand)
        env = dict(os.environ)
        env[_BOOT_FLAG] = "1"
        try:
            subprocess.Popen([exe, script] + sys.argv[1:], env=env,
                             creationflags=_CREATE_NO_WINDOW)
        except Exception as e:
            _boot_log("用 %s 重启失败：%s" % (exe, e))
            continue
        _boot_log("当前解释器 %s 缺少 PySide6，已改用 %s 启动"
                  % (sys.executable, exe))
        return True
    return False


def _boot_fail():
    here = os.path.dirname(os.path.abspath(__file__))
    venv_py = os.path.join(here, ".venv", "Scripts", "pythonw.exe")
    message = (
        "没有找到装有 PySide6 的 Python 解释器，程序无法启动。\n\n"
        "当前解释器：%s\n\n"
        "双击 .pyw 时 Windows 使用默认 Python（py 启动器），"
        "未必是项目里装了 PySide6 的那个环境。\n\n"
        "解决办法（任选其一）：\n"
        "1. 装好依赖后直接运行项目环境：\n   \"%s\" -m pip install PySide6\n"
        "2. 或用项目自带环境启动：\n   \"%s\" \"%s\"\n"
        "3. 也可在命令行执行 py -3.10 online_reader.pyw（指定版本）\n\n"
        "诊断记录：%%APPDATA%%\\MinimalReader\\logs\\boot.log"
        % (sys.executable, sys.executable, venv_py,
           os.path.join(here, "online_reader.pyw")))
    _boot_log("启动失败：%s" % message.replace("\n", " | "))
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message,
                                             "小说阅读器无法启动", 0x10)
        except Exception:
            pass


try:
    import PySide6  # noqa: F401
except ImportError:
    if _boot_relaunch():
        raise SystemExit(0)
    _boot_fail()
    raise SystemExit(1)

import re
import json
import base64
import bisect
import codecs
import hashlib
import shutil
import subprocess
import zipfile
import urllib.error
import urllib.parse
import urllib.request
import http.cookiejar
import html
import time
import socket
import ssl
import threading
import traceback
from html.parser import HTMLParser
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    import requests as _requests
except Exception:
    _requests = None

from PySide6.QtCore import (
    Qt, QTimer, QPoint, QRect, QSettings, QEvent, Signal, QSize, QMimeData, QThread,
    QBuffer, QIODevice, QUrl, QLockFile, QStandardPaths
)
from PySide6.QtGui import (
    QFont, QTextCursor, QTextBlockFormat, QTextCharFormat, QPalette, QColor,
    QKeySequence, QShortcut, QTextDocument, QGuiApplication,
    QIcon, QPixmap, QImage, QPainter, QPen, QBrush, QCursor, QDrag,
    QDesktopServices
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QTextBrowser, QTextEdit, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QToolButton, QLineEdit, QListWidget,
    QListWidgetItem, QDialog, QFrame, QSlider, QComboBox, QSpinBox,
    QDoubleSpinBox, QFormLayout, QFileDialog, QMessageBox,
    QStackedWidget, QScrollArea, QFontComboBox, QListView, QMenu, QAbstractItemView,
    QGroupBox, QRadioButton, QProgressBar, QButtonGroup, QInputDialog, QTabWidget,
    QCheckBox, QSizePolicy
)
from PySide6.QtNetwork import QLocalServer, QLocalSocket

try:
    import keyboard

    HAS_KEYBOARD = True
except ImportError:
    HAS_KEYBOARD = False

# 默认校验 HTTPS 证书；个别证书有问题的站点可在设置里显式放宽
_INSECURE_SSL = False


def set_insecure_ssl(flag):
    global _INSECURE_SSL
    _INSECURE_SSL = bool(flag)


SETTINGS = QSettings("MinimalReader", "NovelReader")

APP_NAME = "NovelReader"
APP_VERSION = "1.2.0"

UPDATE_REPO = "dbsrjcf-666/NovelReader"
UPDATE_API_URL = "https://api.github.com/repos/%s/releases/latest" % UPDATE_REPO
UPDATE_RELEASES_URL = "https://github.com/%s/releases" % UPDATE_REPO

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def default_shelf_dir():
    """默认书架/下载目录：文档\\NovelReader（不依赖 exe 所在目录是否可写）。"""
    base = ""
    try:
        base = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
    except Exception:
        base = ""
    if not base:
        base = os.path.join(os.path.expanduser("~"), "Documents")
    return os.path.normpath(os.path.join(base, APP_NAME))

# ---------------- 网络书源（按目标站点真实结构定义） ----------------
# 三个内置书源的抓取链路：
#   笔趣阁   ← 移动版搜索 /search.htm?keyword=xx&pn=N
#              → 详情页 /info-{id}/ 里的 canonical 指向电脑版 /{分类}_{id}/
#              → 电脑版详情页 div#list（整本目录，一次请求拿全）
#              → 正文 /{分类}_{id}/{章节id}.html 的 div#content（内含广告 div，用标签配对剥离）
#   搬山人   ← 搜索 JSON 接口 /api/search?keyword=xx&page=N
#              → /novel/{slug} 页面 ul.chapter_list（整本目录，含卷标题节点）
#              → 正文 div.chapter_content_box（段尾带 count_N 统计 span，需剔除）
#   天空书屋 ← 移动版搜索 /search.html?nf=xx（单页最多 100 条，无翻页）
#              → /nf_{id}/ 详情页取元信息，/nf_{id}/all.html 取整本目录
#              → 正文 div#htmlContent（<br> 分段，正文尾部会再塞一个翻章按钮块）
#
# 所有书源共用同一套抓取/解码/清洗管线，差异只体现在下面的 BookSource 子类里，
# 站点改版时只需要改对应子类的正则，不用动下载与界面逻辑。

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
_response_cache = {}
_response_cache_lock = threading.Lock()
_RESPONSE_CACHE_MAX_CHARS = 6000000  # 页面缓存总量上限（字符），整本下载时不至于吃光内存
_orphan_threads = []


def _prefer_ipv4_dns():
    """让 DNS 解析结果里的 IPv4 排在 IPv6 前面（IPv6 仍保留做兜底）。

    requests / urllib / httpx 都按 getaddrinfo 返回顺序建连接；本机到部分
    Cloudflare 站点（如天空书屋）的 IPv6 线路直接 RST，而 IPv4 完全正常，
    按原顺序尝试就会整站报“连接被重置”。在函数的返回结果里把 AF_INET
    排到最前即可统一解决，且不会丢掉纯 IPv6 的站点。
    """
    orig = socket.getaddrinfo
    if getattr(orig, "_nr_ipv4_first", False):
        return

    def ipv4_first(*args, **kwargs):
        res = orig(*args, **kwargs)
        try:
            v4 = [r for r in res if r[0] == socket.AF_INET]
            other = [r for r in res if r[0] != socket.AF_INET]
            if v4 and other:
                return v4 + other
        except Exception:
            pass
        return res

    ipv4_first._nr_ipv4_first = True
    socket.getaddrinfo = ipv4_first


_prefer_ipv4_dns()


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


def _orphan_qthread(thread, timeout_ms=1500):
    """安全收尾一个 QThread：先等它自己结束，超时就脱离父对象转孤儿。

    Qt 在 QThread 仍在 run() 时销毁对象会直接 abort 整个进程，所以绝不能在
    wait() 超时后随窗口一起析构；这里断开信号、setParent(None)，并用全局列表
    保活到 finished，避免“关闭下载窗口把程序带走”。
    """
    if thread is None:
        return True
    try:
        thread.disconnect()  # 断开 progress/done 等所有信号，避免回调已销毁的窗口
    except Exception:
        pass
    try:
        if thread.wait(max(0, int(timeout_ms))):
            return True
    except Exception:
        pass
    try:
        thread.setParent(None)
    except Exception:
        pass
    if thread not in _orphan_threads:
        _orphan_threads.append(thread)
        try:
            thread.finished.connect(
                lambda t=thread: _orphan_threads.remove(t)
                if t in _orphan_threads else None)
        except Exception:
            pass
    return False


class SourceError(Exception):
    """书源抓取/解析失败的统一异常。"""


# ---------------- 抓取与解码 ----------------

def _throttle(host):
    """同一域名限制请求的“起始频率”，但按站点表现自适应。

    连续成功时逐步缩短间隔；超时/503/429 等失败后拉长，避免加线程后
    把站点打挂。锁只在排队时持有，网络 IO 在锁外进行。
    """
    with _net_lock:
        lock = _host_locks.get(host)
        if lock is None:
            lock = _host_locks[host] = threading.Lock()
        interval = _host_interval.get(host, REQUEST_INTERVAL)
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
            current = max(MIN_REQUEST_INTERVAL, current * 0.92)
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
            raise SourceError("HTTP %s %s" % (resp.status_code, resp.reason or ""))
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
    for attempt in range(total_tries):
        try:
            _throttle(urllib.parse.urlparse(url).netloc)
            raw = None
            if _requests is not None:
                try:
                    raw = _fetch_bytes_requests(url, headers, wait_timeout)
                except Exception:
                    raw = None  # 兼容个别拒绝 requests 默认头的站点，退回 urllib
            if raw is None:
                raw = _fetch_bytes_urllib(url, headers, wait_timeout)
            enc = encoding or (getattr(source, "encoding", None) if source else None) \
                  or _detect_encoding(raw)
            text = raw.decode(enc, errors="ignore")
            if use_cache:
                _cache_put(url, text)
            _note_host_result(urllib.parse.urlparse(url).netloc, True)
            return text
        except Exception as e:
            last_err = e
            _note_host_result(urllib.parse.urlparse(url).netloc, False)
            if attempt < total_tries - 1:
                time.sleep(1.0 + attempt * 0.8)
    raise SourceError("请求失败：%s（%s）%s" % (
        urllib.parse.urlparse(url).netloc, last_err, _ssl_failure_hint(last_err)))


def http_get_json(url, source=None):
    text = http_get(url, source=source, use_cache=False)
    try:
        return json.loads(text)
    except Exception as e:
        raise SourceError("接口返回的不是合法 JSON：%s" % e)


# ---------------- 更新检查（GitHub Releases） ----------------

def parse_version(text):
    """把 'v1.2.3' 之类的版本号转成可比较的元组；解析不出数字时返回 ()。"""
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(x) for x in nums[:4]) if nums else ()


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
        if isinstance(a, dict) and a.get("browser_download_url"):
            assets.append({"name": str(a.get("name") or ""),
                           "url": str(a.get("browser_download_url") or ""),
                           "size": int(a.get("size") or 0)})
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
            return raw.decode(enc, errors="ignore")
        except Exception as e:
            last_err = e
            _note_host_result(host, False)
            if attempt < 2:
                time.sleep(1.0 + attempt * 0.8)
    raise SourceError("搜索请求失败：%s%s" % (last_err, _ssl_failure_hint(last_err)))


# ---------------- HTML 切片与正文清洗 ----------------

_BLOCK_TAGS = ("p", "div", "h1", "h2", "h3", "h4", "li", "tr", "section", "article", "blockquote", "pre")
_VOID_TAGS = ("br", "hr")


def slice_element(text, opener_re):
    """按标签配对取出元素内部 HTML（opener_re 必须把标签名放在第 1 个分组）。

    站点正文容器里常嵌套广告 div，正则非贪婪会在第一个 </div> 处截断，
    这里用深度配对，避免"正文只抓到一个标题"的问题。
    """
    m = re.search(opener_re, text)
    if not m:
        return None
    tag = m.group(1).lower()
    start = m.end()
    depth = 1
    pat = re.compile(r"<(/?)%s\b[^>]*>" % re.escape(tag), re.I)
    for mm in pat.finditer(text, start):
        if mm.group(1):
            depth -= 1
            if depth == 0:
                return text[start:mm.start()]
        elif not mm.group(0).endswith("/>"):
            depth += 1
    return text[start:]


def slice_until(text, opener_re, stop_re):
    """取出 opener 之后、stop 之前的 HTML（stop 用于截掉正文后面的站点导航/登录框）。"""
    m = re.search(opener_re, text)
    if not m:
        return None
    start = m.end()
    sm = re.search(stop_re, text[start:])
    end = start + sm.start() if sm else len(text)
    return text[start:end]


def strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def meta_content(doc, prop):
    """读取 <meta property=...> 的 content，兼容 content 写在 property 前面。"""
    m = re.search(r'<meta[^>]*property="%s"[^>]*content="([^"]*)"'
                  % re.escape(prop), doc, re.I)
    if not m:
        m = re.search(r'<meta[^>]*content="([^"]*)"[^>]*property="%s"'
                      % re.escape(prop), doc, re.I)
    return html.unescape(m.group(1)).strip() if m else ""


def fragment_to_text(frag):
    if not frag:
        return ""
    frag = re.sub(r"<!--.*?-->", "", frag, flags=re.S)
    frag = re.sub(r"<(script|style|iframe|noscript)\b[^>]*>.*?</\1>", "", frag, flags=re.S | re.I)
    for tag in _BLOCK_TAGS:
        frag = re.sub(r"</%s>" % tag, "\n", frag, flags=re.I)
        frag = re.sub(r"<%s\b[^>]*>" % tag, "\n", frag, flags=re.I)
    for tag in _VOID_TAGS:
        frag = re.sub(r"<%s\s*/?>" % tag, "\n", frag, flags=re.I)
    frag = re.sub(r"<[^>]+>", "", frag)
    frag = html.unescape(frag).replace("\u00a0", " ")
    lines = []
    for line in frag.split("\n"):
        line = line.strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


# 站点/正文里常见的干扰行（翻章提示、站点广告、采集水印）
NOISE_PATTERNS = [re.compile(p) for p in (
    r"^本章未完.*$",
    r"^.*点击下一页继续阅读.*$",
    r"^.*请记住(本站|本书|域名).*$",
    r"^.*一秒记住.*$",
    r"^.*手机用户请.*$",
    r"^.*(章节错误|内容错误|举报).*$",
    r"^.*(加入书签|投推荐票|直达底部).*$",
    r"^.*(最新网址|最快更新|首发域名).*$",
    r"^【.*自动加载.*】$",
    r"^（本章完）$",
    r"^\(本章完\)$",
    r"^www\.[^\s]*$",
    r"^https?://[^\s]+$",
)]


def clean_text(text, extra_noise=()):
    """去掉空行与干扰行，段落之间保留单换行。"""
    if not text:
        return ""
    patterns = list(NOISE_PATTERNS)
    patterns.extend(extra_noise)
    out = []
    for line in text.split("\n"):
        line = line.replace("\u200b", "").strip()
        if not line:
            continue
        if any(p.match(line) for p in patterns):
            continue
        out.append(line)
    return "\n".join(out)


# ---------------- 数据对象 ----------------

class BookHit:
    """搜索结果条目。"""

    __slots__ = ("title", "author", "url", "latest", "status", "size", "extra",
                 "source_key")

    def __init__(self, title, url, author="", latest="", status="", size="", extra=None):
        self.title = title.strip()
        self.url = url
        self.author = author.strip()
        self.latest = latest.strip()
        self.status = status.strip()
        self.size = size.strip()
        self.extra = extra or {}
        self.source_key = ""  # 聚合搜索时标明结果来自哪个书源

    def describe(self):
        parts = [self.title]
        if self.author:
            parts.append("作者：%s" % self.author)
        if self.status:
            parts.append(self.status)
        if self.size:
            parts.append(self.size)
        if self.extra.get("chapters"):
            parts.append("%s章" % self.extra["chapters"])
        if self.latest:
            parts.append("最新：%s" % self.latest)
        return "  |  ".join(parts)


class ChapterRef:
    __slots__ = ("title", "url")

    def __init__(self, title, url):
        self.title = title.strip()
        self.url = url


class SearchPage:
    __slots__ = ("hits", "page", "total_pages")

    def __init__(self, hits, page=1, total_pages=1):
        self.hits = hits
        self.page = page
        self.total_pages = max(1, total_pages)


class BookMeta:
    __slots__ = ("title", "author", "status", "update", "intro", "source_name", "book_url")

    def __init__(self, title="", author="", status="", update="", intro="",
                 source_name="", book_url=""):
        self.title = title
        self.author = author
        self.status = status
        self.update = update
        self.intro = intro
        self.source_name = source_name
        self.book_url = book_url


class BookFile:
    """整本文件型书源（如知轩藏书）的书籍信息。"""

    __slots__ = ("title", "author", "status", "size_text", "words", "proof",
                 "category", "intro", "file_url", "file_name", "source_name",
                 "book_url")

    def __init__(self, source_name="", book_url=""):
        self.title = ""
        self.author = ""
        self.status = ""
        self.size_text = ""
        self.words = ""
        self.proof = ""
        self.category = ""
        self.intro = ""
        self.file_url = ""
        self.file_name = ""
        self.source_name = source_name
        self.book_url = book_url


# ---------------- 书源基类 ----------------

class BookSource:
    key = ""
    name = ""
    home = ""
    encoding = None  # None 表示按页面 charset 自动判断
    referer = None
    supports_paging = False
    note = ""  # 设置页展示的结构说明
    concurrency = 4  # 同时抓取的章节数；请求起始间隔由 REQUEST_INTERVAL 按域名控制
    supports_direct_download = False  # True 表示整本文件直下，没有章节页
    probe_keyword = "斗破苍穹"  # 设置页“测试当前书源”用的样例关键词
    timeout = None  # 单次请求超时（秒），None 用全局默认
    enabled = True  # 可在 sources.json 里设为 false 停用
    mirror_homes = ()  # 镜像域名候选（主域名失败时依次尝试，可用后缓存）

    def search(self, keyword, page=1):
        raise NotImplementedError

    def toc(self, book_url):
        """返回 (BookMeta, [ChapterRef...])。"""
        raise NotImplementedError

    def chapter_text(self, url):
        raise NotImplementedError


# ---------------- 笔趣阁 ----------------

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


# ---------------- 搬山人小说网 ----------------

class BanshanrenSource(BookSource):
    """搬山人小说网：站点域名会变，自动从“回家的路”挑一个能用的阅读站。

    旧站 banshanren.com 已下线。新站把搜索、目录、正文都放在页面内嵌的
    <script id="bs3-model" type="application/json"> 里，这里统一解析该 JSON；
    home 指向“回家的路”(banshanren.app)，解析出的可用站点会记住并优先复用。
    """

    key = "banshanren"
    name = "搬山人小说网（内置）"
    home = "https://www.banshanren.app/"  # “回家的路”，真正的阅读站在下面自动匹配
    road_url = "https://www.banshanren.app/"
    alt_homes = ("https://www.banshanren.com",
                 "https://www.banshanren1.com",
                 "https://www.banshanren2.com",
                 "https://www.banshanren.cc",
                 "https://www.banshanren.org")
    encoding = "utf-8"
    referer = None  # 新站不校验 Referer，不带跨站头更稳妥
    supports_paging = True
    note = ("地址自动跟随“回家的路”(banshanren.app) 匹配可用站点；"
            "搜索 /search/?searchkey=，目录/正文取自页面内嵌 bs3-model JSON，UTF-8")

    PAGE_SIZE = 24
    _BASE_TTL = 1800  # 已选站点 30 分钟内直接复用，不必每次重新探测
    _resolve_lock = threading.Lock()
    _base = None
    _base_time = 0.0

    RE_MODEL = re.compile(
        r'<script[^>]*\bid="bs3-model"[^>]*type="application/json"[^>]*>(.*?)</script>',
        re.S | re.I)
    RE_ROAD_ENTRY = re.compile(
        r'<a[^>]*\bdata-reading-entry\b[^>]*\bhref="([^"]+)"'
        r'|<a[^>]*\bhref="([^"]+)"[^>]*\bdata-reading-entry\b', re.I)

    @classmethod
    def _parse_model(cls, doc):
        m = cls.RE_MODEL.search(doc or "")
        if not m:
            return None
        try:
            data = json.loads(m.group(1))
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    @staticmethod
    def _norm_base(url):
        url = (url or "").strip()
        if not url:
            return ""
        if "://" not in url:
            url = "https://" + url
        try:
            parts = urllib.parse.urlsplit(url)
        except Exception:
            return ""
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return ""
        return "%s://%s/" % (parts.scheme, parts.netloc)

    def _road_bases(self):
        """“回家的路”页面上的阅读入口（按页面顺序），打不开时返回空列表。"""
        out = []
        try:
            doc = http_get(self.road_url, self, use_cache=False, retries=1, timeout=20)
        except Exception:
            return out
        for m in self.RE_ROAD_ENTRY.finditer(doc):
            base = self._norm_base(m.group(1) or m.group(2) or "")
            if base and base not in out:
                out.append(base)
        return out

    def _candidate_bases(self):
        cands = []
        try:
            cached = SETTINGS.value("sources/banshanren/base", "", type=str)
        except Exception:
            cached = ""
        if cached:
            cands.append(cached)
        cands.extend(self._road_bases())
        for url in self.alt_homes:
            cands.append(self._norm_base(url))
        out = []
        for base in cands:
            if base and base not in out:
                out.append(base)
        return out

    def _probe_base(self, base):
        doc = http_get(base, self, use_cache=False, retries=0, timeout=15)
        return self._parse_model(doc) is not None

    def _resolve_base(self, force=False):
        """返回一个当前可用的站点根地址（如 https://www.banshanren1.com/）。"""
        if not force and self._base and time.time() - self._base_time < self._BASE_TTL:
            return self._base
        with self._resolve_lock:
            if (not force and self._base
                    and time.time() - self._base_time < self._BASE_TTL):
                return self._base
            tried = []
            for base in self._candidate_bases():
                if base in tried:
                    continue
                tried.append(base)
                try:
                    if self._probe_base(base):
                        changed = self._base != base
                        self._base = base
                        self._base_time = time.time()
                        try:
                            SETTINGS.setValue("sources/banshanren/base", base)
                        except Exception:
                            pass
                        if changed:
                            log_note("搬山人站点已切换到 %s" % base)
                        return base
                except Exception:
                    continue
            self._base = None
            raise SourceError(
                "搬山人站点不可用（已尝试：%s）" % ("、".join(tried) or "无候选站点"))

    @staticmethod
    def _book_id(url):
        url = url or ""
        m = re.search(r"/book/(\d+)(?:\.html)?(?:/|$)", url)
        if m:
            return m.group(1)
        m = re.search(r"(?:book-|/novel/)(\d+)", url)
        if m:
            return m.group(1)
        # banshanren2 的 slug 地址：/novel/<slug>-<id>
        m = re.search(r"/novel/(?:[^/?#]*?-)?(\d+)(?:\.html)?/?$", url)
        return m.group(1) if m else ""

    def search(self, keyword, page=1):
        page = max(1, int(page or 1))
        base = self._resolve_base()
        query = urllib.parse.urlencode({"searchkey": keyword, "p": page})
        url = base + "search/?" + query
        model = None
        for attempt in range(2):
            doc = http_get(url, self, use_cache=False)
            model = self._parse_model(doc)
            if model is not None and not (
                    int(model.get("count") or 0) == 0
                    and int(model.get("total") or 0) == 0):
                break
            if attempt == 0:
                # 站点偶发返回空模型/被限流：重新挑站点再试一次
                base = self._resolve_base(force=True)
                url = base + "search/?" + query
                time.sleep(0.8)
        if model is None:
            raise SourceError("搬山人搜索页解析失败（站点结构可能已变化）")

        books = model.get("books") or {}
        hits = []
        for bid in model.get("ids") or []:
            row = books.get(str(bid)) or {}
            if not isinstance(row, dict) or not row:
                continue
            title = row.get("t") or ""
            if not title:
                continue
            info = row.get("info") or ("/book/%s.html" % bid)
            hits.append(BookHit(
                title=title,
                url=urllib.parse.urljoin(base, info),
                author=row.get("a") or "",
                latest=row.get("latest") or "",
                status=row.get("s") or "",
                extra={"chapters": row.get("c") or 0,
                       "brief": (row.get("d") or "")[:80]},
            ))
        total = int(model.get("total") or 0)
        total_pages = max(1, (total + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        cur_page = int(model.get("page") or page)
        return SearchPage(hits, cur_page, total_pages)

    def toc(self, book_url):
        base = self._resolve_base()
        bid = self._book_id(book_url)
        url = urllib.parse.urljoin(base, "/book/%s.html" % bid) if bid else book_url
        model = self._parse_model(http_get(url, self, use_cache=False))
        if model is None and bid:
            # 旧链接的域名可能已失效：换新站点用书的数字 ID 重建地址再试
            base = self._resolve_base(force=True)
            url = urllib.parse.urljoin(base, "/book/%s.html" % bid)
            model = self._parse_model(http_get(url, self, use_cache=False))
        if model is None:
            raise SourceError("搬山人目录页解析失败（站点结构可能已变化）")

        books = model.get("books") or {}
        aid = model.get("aid")
        info = books.get(str(aid)) if aid is not None else None
        if not isinstance(info, dict) or not info:
            info = next((v for v in books.values() if isinstance(v, dict)), {})
        meta = BookMeta(source_name=self.name, book_url=url)
        meta.title = str(info.get("t") or model.get("title") or "")
        meta.author = str(info.get("a") or "")
        meta.status = str(info.get("s") or "")
        meta.intro = str(info.get("d") or "")
        meta.update = str(info.get("date") or "")

        chapters = []
        for ch in model.get("chapters") or []:
            if not isinstance(ch, dict):
                continue
            href = ch.get("url") or ""
            title = str(ch.get("t") or "").strip()
            if not href or not title:
                continue
            chapters.append(ChapterRef(title, urllib.parse.urljoin(base, href)))
        if not chapters:
            raise SourceError("目录为空，站点结构可能已变化")
        return meta, chapters

    def chapter_text(self, url):
        model = self._parse_model(http_get(url, self))
        if model is None:
            raise SourceError("章节页解析失败（站点结构可能已变化）")
        text = clean_text(fragment_to_text(model.get("text") or ""))
        if not text:
            raise SourceError("正文为空（可能需要登录）")
        return text


# ---------------- 天空书屋 ----------------

class TkshuwSource(BookSource):
    """m.tkshuw.com：搜索单页返回，全部章节在 /nf_{id}/all.html 一页列出。"""

    key = "tkshuw"
    name = "天空书屋（内置）"
    home = "https://m.tkshuw.com"
    alt_home = "https://www.tkshuw.com"  # 备用域名，主站 503 时兜底
    _preferred_origin = None  # 记住上次成功的域名，减少无效重试
    encoding = None
    referer = "https://m.tkshuw.com/"
    supports_paging = False
    note = "搜索单页返回，全部章节在 /all.html，UTF-8（站点限流较紧，并发已压低）"
    concurrency = 3  # 该站 CDN 对突发更敏感，并发压低一些

    RE_HIT = re.compile(
        r'<div class="s_list">\s*<a href="(/nf_\d+/)"[^>]*?(?:title="([^"]*)")?[^>]*>(.*?)</a>'
        r'\s*/\s*([^<]*)</div>', re.S)
    # 电脑版 www 的搜索结果是 <table class="search-list"> 每行一本书
    RE_PC_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
    RE_PC_LINK = re.compile(r'<a[^>]*\bhref="(/nf_\d+/)"[^>]*>(.*?)</a>', re.S)
    RE_BOOK_ID = re.compile(r"/nf_(\d+)/")
    RE_PAGE_PATH = re.compile(r"/(\d+)(?:_(\d+))?\.html$")
    RE_PB_NEXT = re.compile(
        r'<a[^>]*\bid="pb_next"[^>]*\bhref="([^"]+)"'
        r'|<a[^>]*\bhref="([^"]+)"[^>]*\bid="pb_next"', re.I)

    def _parse_hits(self, doc, origin):
        hits = []
        seen = set()
        for m in self.RE_HIT.finditer(doc):
            href, tip, title, author = m.groups()
            title = strip_tags(title)
            if not title or href in seen:
                continue
            seen.add(href)
            latest = ""
            if tip and "最新章节" in tip:
                latest = tip.split("最新章节", 1)[1].lstrip("：: ")
            hits.append(BookHit(
                title=title,
                url=urllib.parse.urljoin(origin, href),
                author=strip_tags(author or ""),
                latest=latest,
            ))
        if hits:
            return hits
        table = re.search(r'<table[^>]*class="search-list"[^>]*>(.*?)</table>',
                          doc, re.S)
        if not table:
            return hits
        for tr in self.RE_PC_ROW.findall(table.group(1)):
            links = self.RE_PC_LINK.findall(tr)
            if not links:
                continue
            href, title_html = links[0]
            title = strip_tags(title_html)
            if not title or href in seen:
                continue
            seen.add(href)
            latest = strip_tags(links[1][1]) if len(links) > 1 else ""
            tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
            author = strip_tags(tds[-1]) if tds else ""
            hits.append(BookHit(
                title=title,
                url=urllib.parse.urljoin(origin, href),
                author=author,
                latest=latest,
            ))
        return hits

    def search(self, keyword, page=1):
        q = urllib.parse.quote(keyword)
        # m 站（手机版）与 www 电脑版模板不同，都会被“频率过快，请10秒后再试”
        # 的软限流页拦截；命中限流页就换站点，两个都被限流则按提示等 11 秒重试。
        for attempt in range(3):
            limited = False
            for origin in (self.home, self.alt_home):
                url = "%s/search.html?nf=%s" % (origin, q)
                try:
                    doc = http_get(url, self, use_cache=False)
                except SourceError:
                    continue
                hits = self._parse_hits(doc, origin)
                if hits:
                    return SearchPage(hits, 1, 1)
                if "频率过快" in doc:
                    limited = True
            if not limited:
                break  # 真的没有结果，而不是被限流
            if attempt < 2:
                time.sleep(11)
        return SearchPage([], 1, 1)

    def toc(self, book_url):
        m = self.RE_BOOK_ID.search(book_url)
        if not m:
            raise SourceError("无法识别书籍编号，请从搜索结果进入")
        book_id = m.group(1)
        book_page = "%s/nf_%s/" % (self.home, book_id)

        meta = BookMeta(source_name=self.name, book_url=book_page)
        try:
            # 详情页只用来取书名/作者，失败不影响下载，因此不重试
            doc = http_get(book_page, self, retries=0, timeout=20)
            meta.title = self._og(doc, "og:novel:book_name") or ""
            meta.author = self._og(doc, "og:novel:author") or ""
            meta.status = self._og(doc, "og:novel:status") or ""
            meta.update = self._og(doc, "og:novel:update_time") or ""
        except SourceError:
            doc = ""

        chapters = []
        all_doc = self._fetch_all_pages(book_id)
        if all_doc:
            area = slice_element(all_doc, r'<(div)[^>]*class="directoryArea"[^>]*>')
            for m2 in re.finditer(r'<a href="(/nf_%s/\d+\.html)"[^>]*>(.*?)</a>' % book_id,
                                  area or all_doc, re.S):
                chapters.append(ChapterRef(strip_tags(m2.group(2)),
                                           urllib.parse.urljoin(self.home, m2.group(1))))
        if not chapters and doc:
            area = slice_element(doc, r'<(div)[^>]*class="directoryArea"[^>]*>')
            for m2 in re.finditer(r'<a href="(/nf_%s/\d+\.html)"[^>]*>(.*?)</a>' % book_id,
                                  area or "", re.S):
                chapters.append(ChapterRef(strip_tags(m2.group(2)),
                                           urllib.parse.urljoin(self.home, m2.group(1))))
            if chapters:
                raise SourceError("只取到前 %d 章（全部章节页解析失败）" % len(chapters))
        if not chapters:
            raise SourceError("目录解析失败，站点结构可能已变化")
        return meta, chapters

    def _fetch_all_pages(self, book_id):
        """取整本目录页 /nf_{id}/all.html：主站与 www 交替尝试，最多 3 轮。"""
        path = "/nf_%s/all.html" % book_id
        origins = [self.home, self.alt_home]
        if self._preferred_origin in origins:
            origins = [self._preferred_origin] + [o for o in origins if o != self._preferred_origin]
        for attempt in range(3):
            origin = origins[attempt % len(origins)]
            try:
                doc = http_get(origin + path, self, retries=0, timeout=40)
                if 'directoryArea' in doc:
                    self._preferred_origin = origin
                    return doc
            except SourceError:
                pass
            time.sleep(1.5)  # CDN 抖动通常只有几秒，稍等再换域名
        return ""

    def _og(self, doc, prop):
        m = re.search(r'<meta[^>]*property="%s"[^>]*content="([^"]*)"' % re.escape(prop), doc, re.I)
        if not m:
            m = re.search(r'<meta[^>]*content="([^"]*)"[^>]*property="%s"' % re.escape(prop), doc, re.I)
        return html.unescape(m.group(1)).strip() if m else ""

    def _fetch_chapter_page(self, url):
        """主站与 www 站互为备份：某个域名 503/超时时立刻换另一个再试。"""
        path = url.split(".com", 1)[-1]
        origins = [self.home, self.alt_home]
        if self._preferred_origin in origins:
            origins = [self._preferred_origin] + [o for o in origins if o != self._preferred_origin]
        last_err = None
        for _round in range(2):
            for origin in origins:
                try:
                    doc = http_get(origin + path, self, retries=0, timeout=30)
                    self._preferred_origin = origin
                    return doc
                except SourceError as e:
                    last_err = e
        raise last_err or SourceError("章节页抓取失败")

    def chapter_text(self, url):
        # 长章节会拆页：23.html → 23_2.html → …，每页底部 pb_next 指向下一页，
        # 直到指向另一章（如 /nf_383935.html 或 24.html）为止。
        parts = []
        seen = set()
        cur = url
        for _ in range(60):
            if cur in seen:
                break
            seen.add(cur)
            doc = self._fetch_chapter_page(cur)
            # #htmlContent 末尾又塞了一个 .chapter-page-btn（上一章/目录/下一章），先截掉
            frag = slice_until(doc, r'<(div)[^>]*\bid="htmlContent"[^>]*>',
                               r'<div class="chapter-page-btn"')
            if frag is None:
                frag = slice_element(doc, r'<(div)[^>]*\bid="htmlContent"[^>]*>')
            text = clean_text(fragment_to_text(frag))
            if text:
                parts.append(text)
            m = self.RE_PAGE_PATH.search(urllib.parse.urlparse(cur).path or cur)
            if not m:
                break
            chapter_no = m.group(1)
            page_no = int(m.group(2) or 1)
            nm = self.RE_PB_NEXT.search(doc)
            nxt = (nm.group(1) or nm.group(2)) if nm else ""
            if not nxt:
                break
            nxt_url = urllib.parse.urljoin(cur, nxt)
            nm2 = self.RE_PAGE_PATH.search(urllib.parse.urlparse(nxt_url).path)
            if (not nm2 or nm2.group(1) != chapter_no
                    or int(nm2.group(2) or 1) != page_no + 1):
                break
            cur = nxt_url
        if not parts:
            raise SourceError("正文为空（可能需要验证）")
        return "\n\n".join(parts)


# ---------------- 知轩藏书 ----------------

# ---------------- 整本文件型书源下载引擎 ----------------

class FileDownloadMixin:
    """整本文件型书源共用的下载引擎（curl 分块、探针、断点续传）。

    子类只需实现 book_info() 给出 file_url，并设置 download_suffix；
    下载细节与知轩藏书完全一致，避免每个整本型书源各写一套。
    """

    supports_direct_download = True
    download_connections = 4  # Range 分块下载的并发连接数
    MULTI_MIN_BYTES = 1500000  # 小于约 1.5MB 不值得分块
    use_range_probe = True  # 服务器不支持 Range 时可关掉，省掉一次探针下载
    download_compressed = False  # 文本站点可开 curl --compressed，显著减少传输量
    resumable = True  # 压缩传输的源无法按字节续传

    def _proxy_args(self, url=""):
        """curl 不会自动读 Windows 系统代理，这里把系统/环境变量里的代理传给它。"""
        try:
            proxies = urllib.request.getproxies()
        except Exception:
            return []
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        for item in (proxies.get("no") or "").split(","):
            item = item.strip().lower().lstrip("*").lstrip(".")
            if item and host and (host == item or host.endswith("." + item)):
                return []
        proxy = proxies.get("https") or proxies.get("http")
        return ["-x", proxy] if proxy else []

    def _curl(self):
        path = shutil.which("curl") or shutil.which("curl.exe")
        if not path and os.name == "nt":
            # pythonw 启动时 PATH 可能不全，Windows 10+ 自带 System32\curl.exe
            fallback = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                    "System32", "curl.exe")
            if os.path.isfile(fallback):
                path = fallback
        return path

    def download_file(self, file_url, dest, report=None, cancelled=None):
        """整本 TXT 下载：有 curl 用 curl 断点续传，否则 urllib 流式。"""
        url = urllib.parse.quote(file_url, safe=":/?&=%#")
        tmp = dest + ".part"
        if self._curl():
            base, tag, ctmp, _hdr = self._curl_paths(dest)
            if not getattr(self, "use_range_probe", True):
                return self._download_curl(
                    url, dest, tmp, report, cancelled,
                    compressed=bool(getattr(self, "download_compressed", False)))
            if os.path.exists(ctmp) and not any(
                    os.path.exists(self._chunk_path(base, tag, i))
                    for i in range(self.download_connections)):
                # 旧版留下的单连接断点：继续用单连接续传
                return self._download_curl(url, dest, tmp, report, cancelled)
            ok = None
            if not os.path.exists(ctmp) or any(
                    os.path.exists(self._chunk_path(base, tag, i))
                    for i in range(self.download_connections)):
                try:
                    total, ranges = self._probe_total(url, base, tag)
                except Exception:
                    total, ranges = 0, False
                if ranges and total >= self.MULTI_MIN_BYTES:
                    ok = self._download_multi(url, dest, total, base, tag,
                                              report, cancelled)
            if ok:
                return ok
            return self._download_curl(url, dest, tmp, report, cancelled)
        attempts = 0
        while True:
            if cancelled and cancelled():
                raise SourceError("已取消下载")
            attempts += 1
            offset = os.path.getsize(tmp) if os.path.exists(tmp) else 0
            headers = {"User-Agent": HTTP_UA}
            headers.update(getattr(self, "extra_headers", {}) or {})
            if offset:
                headers["Range"] = "bytes=%d-" % offset
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=45) as resp:
                    status = getattr(resp, "status", 200)
                    total = 0
                    cl = resp.headers.get("Content-Length")
                    cr = resp.headers.get("Content-Range") or ""
                    if cr and "/" in cr:
                        try:
                            total = int(cr.rsplit("/", 1)[1])
                        except ValueError:
                            total = 0
                    if not total and cl:
                        total = int(cl) + (offset if status == 206 else 0)
                    mode = "ab" if (offset and status == 206) else "wb"
                    if mode == "wb":
                        offset = 0
                    with open(tmp, mode) as f:
                        while True:
                            if cancelled and cancelled():
                                raise SourceError("已取消下载")
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            f.write(chunk)
                            offset += len(chunk)
                            if report:
                                report(offset, total)
                if total and offset < total:
                    raise SourceError("连接提前结束（%d/%d 字节）" % (offset, total))
                os.replace(tmp, dest)
                return dest
            except SourceError:
                raise
            except Exception as e:
                if attempts >= 6:
                    raise SourceError("下载失败：%s" % e)
                time.sleep(min(8, attempts * 1.5))

    def _curl_paths(self, dest):
        base = os.path.dirname(dest) or "."
        tag = hashlib.md5(dest.encode("utf-8", "ignore")).hexdigest()[:12]
        tmp = os.path.join(base, ".zxcs_%s.part" % tag)
        return base, tag, tmp, tmp + ".hdr"

    def _chunk_path(self, base, tag, i):
        return os.path.join(base, ".zxcs_%s.c%d" % (tag, i))

    def _probe_total(self, url, base, tag):
        """用一个 1KB 的 Range 请求探总大小；不支持 Range 时返回 (总长, False)。"""
        curl = self._curl()
        hdr = os.path.join(base, ".zxcs_%s.probe" % tag)
        last = None
        for attempt in range(3):
            try:
                subprocess.run(
                    [curl, "-sS", "-L", "--fail", "-r", "0-1023",
                     "--max-filesize", "4096", "--connect-timeout", "15",
                     "--max-time", "30", "-A", HTTP_UA,
                     "-H", "Accept-Language: zh-CN,zh;q=0.9"]
                    + self._proxy_args(url)
                    + ["-D", hdr, "-o", os.devnull, url],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=45, creationflags=CREATE_NO_WINDOW)
                head = open(hdr, "rb").read(8192).decode("latin-1", "ignore")
                m = re.search(r"content-range:\s*bytes\s+\d+-\d+/(\d+)", head, re.I)
                if m:
                    return int(m.group(1)), True
                m = re.search(r"content-length:\s*(\d+)", head, re.I)
                if m:
                    last = int(m.group(1))
                    return last, False
            except Exception:
                pass
            time.sleep(2)
        return (last or 0), False

    def _download_multi(self, url, dest, total, base, tag, report=None,
                        cancelled=None):
        """把文件切成 N 段并发下载；每段带断点（.tmp/.seg），全部完成后拼接。"""
        curl = self._curl()
        n = max(1, min(int(self.download_connections), 8))
        seg_len = total // n
        segs = []
        for i in range(n):
            start = i * seg_len
            end = total - 1 if i == n - 1 else (i + 1) * seg_len - 1
            segs.append((start, end))
        attempts = {i: 0 for i in range(n)}
        active = {}
        fallback = False
        last_report = [None]

        def chunk_have(i):
            path = self._chunk_path(base, tag, i)
            return os.path.getsize(path) if os.path.exists(path) else 0

        def absorb(i, info):
            """把本次 .seg 的字节并入 .tmp；满额就并入正式块。"""
            tmp, seg = info["tmp"], info["seg"]
            if os.path.exists(seg):
                with open(seg, "rb") as src, open(tmp, "ab") as dst:
                    shutil.copyfileobj(src, dst)
                try:
                    os.remove(seg)
                except OSError:
                    pass
            start, end = segs[i]
            want = end - start + 1
            if os.path.exists(tmp) and os.path.getsize(tmp) >= want:
                if os.path.getsize(tmp) > want:
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                    return
                cfile = self._chunk_path(base, tag, i)
                with open(tmp, "rb") as src, open(cfile, "ab") as dst:
                    shutil.copyfileobj(src, dst)
                try:
                    os.remove(tmp)
                except OSError:
                    pass

        def spawn(i):
            start, end = segs[i]
            want = end - start + 1
            if chunk_have(i) >= want:
                return
            cfile = self._chunk_path(base, tag, i)
            tmp = cfile + ".tmp"
            have = chunk_have(i)
            psize = os.path.getsize(tmp) if os.path.exists(tmp) else 0
            if have + psize > want:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                psize = 0
            if have + psize >= want:
                if psize:
                    with open(tmp, "rb") as src, open(cfile, "ab") as dst:
                        shutil.copyfileobj(src, dst)
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                return
            seg = tmp + ".seg"
            try:
                os.remove(seg)
            except OSError:
                pass
            rstart = start + have + psize
            hdr = seg + ".hdr"
            proc = subprocess.Popen(
                [curl, "-sS", "-L", "--fail", "--retry", "2", "--retry-delay", "2",
                 "--connect-timeout", "15", "--max-time", "0",
                 "-r", "%d-%d" % (rstart, end),
                 "-A", HTTP_UA,
                 "-H", "Accept-Language: zh-CN,zh;q=0.9"]
                + self._proxy_args(url)
                + ["-D", hdr, "-o", seg, url],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                creationflags=CREATE_NO_WINDOW)
            active[i] = {"proc": proc, "tmp": tmp, "seg": seg,
                         "last": -1, "move": time.time()}

        for i in range(n):
            spawn(i)

        try:
            while True:
                if cancelled and cancelled():
                    for info in active.values():
                        try:
                            info["proc"].terminate()
                            info["proc"].wait(2)
                        except Exception:
                            pass
                    for i, info in active.items():
                        absorb(i, info)
                    raise SourceError("已取消下载")

                finished = []
                for i, info in list(active.items()):
                    proc = info["proc"]
                    seg_now = os.path.getsize(info["seg"]) if os.path.exists(info["seg"]) else 0
                    if proc.poll() is None:
                        if os.path.exists(info["seg"] + ".hdr"):
                            head = open(info["seg"] + ".hdr", "rb").read(2048).decode("latin-1", "ignore")
                            if re.search(r"^HTTP/\S+\s+200\b", head, re.M):
                                fallback = True
                        now = (os.path.getsize(info["tmp"]) if os.path.exists(info["tmp"]) else 0) + seg_now
                        if now != info["last"]:
                            info["last"] = now
                            info["move"] = time.time()
                        elif time.time() - info["move"] > 30:
                            proc.terminate()
                            try:
                                proc.wait(2)
                            except Exception:
                                pass
                            info["stalled"] = True
                        continue
                    finished.append(i)

                if fallback:
                    for info in active.values():
                        try:
                            info["proc"].terminate()
                            info["proc"].wait(2)
                        except Exception:
                            pass
                    active.clear()
                    self._cleanup_chunks(base, tag)
                    return None

                for i in finished:
                    info = active.pop(i)
                    code = info["proc"].returncode
                    absorb(i, info)
                    if chunk_have(i) >= segs[i][1] - segs[i][0] + 1:
                        continue
                    attempts[i] += 1
                    if attempts[i] >= 4:
                        raise SourceError("分块下载失败（第 %d 段，curl %s）" % (i + 1, code))
                    time.sleep(1.0 + attempts[i] * 0.8)
                    spawn(i)

                if report:
                    done = sum(min(chunk_have(i), segs[i][1] - segs[i][0] + 1)
                               for i in range(n))
                    for info in active.values():
                        if os.path.exists(info["tmp"]):
                            done += os.path.getsize(info["tmp"])
                        if os.path.exists(info["seg"]):
                            done += os.path.getsize(info["seg"])
                    done = min(done, total)
                    if done != last_report[0]:
                        last_report[0] = done
                        report(done, total)

                if not active:
                    have = [min(chunk_have(i), segs[i][1] - segs[i][0] + 1)
                            for i in range(n)]
                    if sum(have) != total:
                        raise SourceError("分块拼接不完整（%d/%d 字节）" % (sum(have), total))
                    break
                time.sleep(0.2)

            ctmp = os.path.join(base, ".zxcs_%s.part" % tag)
            with open(ctmp, "wb") as out:
                for i in range(n):
                    with open(self._chunk_path(base, tag, i), "rb") as src:
                        shutil.copyfileobj(src, out)
            os.replace(ctmp, dest)
            self._cleanup_chunks(base, tag)
            if report:
                report(total, total)
            return dest
        finally:
            for info in active.values():
                if info["proc"].poll() is None:
                    try:
                        info["proc"].terminate()
                    except Exception:
                        pass

    def _cleanup_tag(self, base, tag):
        """下载成功后清掉同一 tag 的所有临时文件（分块、探针、part 头、旧版 .seg 等）。

        同一个最终文件名的 tag 由目标路径哈希得到，成功落盘后这些文件都不再需要；
        失败/取消路径不要调用，保留它们用于续传。
        """
        prefix = ".zxcs_%s" % tag
        for name in os.listdir(base):
            if name.startswith(prefix):
                try:
                    os.remove(os.path.join(base, name))
                except OSError:
                    pass

    def _cleanup_chunks(self, base, tag):
        self._cleanup_tag(base, tag)

    def _download_curl(self, url, dest, tmp, report=None, cancelled=None,
                       compressed=False):
        curl = self._curl()
        # curl 在 Windows 上对中文输出路径支持不稳，断点文件改用 ASCII 名（按目标路径哈希，可跨启动续传）
        base, tag, tmp, hdr = self._curl_paths(dest)
        attempts = 0
        while True:
            attempts += 1
            args = [curl, "-sS", "-L", "--fail", "--retry", "2", "--retry-delay", "2",
                    "--connect-timeout", "15", "--max-time", "0",
                    "-A", HTTP_UA,
                    "-H", "Accept-Language: zh-CN,zh;q=0.9"]
            if compressed:
                # 压缩传输的字节和落盘字节不一致，不能再 -C - 续传；每次重试从头下
                args.append("--compressed")
            else:
                args.extend(["--continue-at", "-"])
            proc = subprocess.Popen(
                args + self._proxy_args(url) + ["-D", hdr, "-o", tmp, url],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                creationflags=CREATE_NO_WINDOW)
            total = 0
            code = -1
            stalled = False
            last_size = -1
            last_move = time.time()
            try:
                while proc.poll() is None:
                    if cancelled and cancelled():
                        proc.terminate()
                        try:
                            proc.wait(2)
                        except Exception:
                            proc.kill()
                        raise SourceError("已取消下载")
                    if total == 0 and os.path.exists(hdr):
                        head = open(hdr, "rb").read(4096).decode("latin-1", "ignore")
                        m = re.search(r"Content-Range:\s*bytes\s+\d+-\d+/(\d+)", head, re.I)
                        if not m:
                            m = re.search(r"Content-Length:\s*(\d+)", head, re.I)
                        if m:
                            total = int(m.group(1))
                    size = os.path.getsize(tmp) if os.path.exists(tmp) else 0
                    if report:
                        report(size, total)
                    if size != last_size:
                        last_size = size
                        last_move = time.time()
                    elif time.time() - last_move > 30:
                        # 站点把连接挂住时主动断开，靠 .part 续传重连
                        stalled = True
                        proc.terminate()
                        try:
                            proc.wait(2)
                        except Exception:
                            proc.kill()
                        break
                    time.sleep(0.2)
                code = -2 if stalled else proc.returncode
            finally:
                if proc.poll() is None:
                    proc.terminate()
            if code == 0:
                size = os.path.getsize(tmp) if os.path.exists(tmp) else 0
                if report:
                    report(size, total or size)
                if total and size < total:
                    if attempts >= 6:
                        raise SourceError("下载不完整（%d/%d 字节）" % (size, total))
                    time.sleep(1.5)
                    continue
                os.replace(tmp, dest)
                self._cleanup_tag(base, tag)
                return dest
            if cancelled and cancelled():
                raise SourceError("已取消下载")
            if stalled and attempts < 6:
                time.sleep(1.5)
                continue
            if code == 33 and os.path.exists(tmp):
                # 服务器不支持断点续传：丢掉旧断点，从头再来
                try:
                    os.remove(tmp)
                    os.remove(hdr)
                except OSError:
                    pass
                continue
            if attempts >= 6:
                err = b""
                try:
                    err = proc.stderr.read()[:120] if proc.stderr else b""
                except Exception:
                    pass
                raise SourceError("下载失败：curl 返回 %s %s"
                                  % (code, err.decode("utf-8", "ignore")))
            time.sleep(min(8, attempts * 1.5))


# ---------------- 知轩藏书 ----------------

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


# ---------------- 80小说网 ----------------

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


# ---------------- 云轩阁小说网 ----------------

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


# ---------------- 奇书网 ----------------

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


# ---------------- 宝书网 ----------------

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


# ---------------- 书库（sjshuku） ----------------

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


# ---------------- 天天小说库 ----------------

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


BOOK_SOURCES = {s.key: s for s in
                (Bqg9Source(), BanshanrenSource(), TkshuwSource(), ZxcsSource(),
                 Txt80Source(), YunxuangeSource(), QishuxiaSource(),
                 BaoshubookSource(), SjshukuSource(), TtnovelsSource())}


def get_source(key):
    return BOOK_SOURCES.get(key) or BOOK_SOURCES["bqg9"]


# ---------------- 书源配置（sources.json）与镜像域名自动匹配 ----------------
# 站点换域名/挂掉时不必改代码重新打包：候选域名写在 sources.json（内置默认值
# 见 DEFAULT_SOURCE_CONFIG），主域名连不上会自动切换镜像并记住可用的那个。

SOURCE_CONFIG_FILE = "sources.json"

DEFAULT_SOURCE_CONFIG = {
    "_说明": "书源域名配置。homes：候选域名，第一项为主域名，其余为镜像备选"
             "（主域名连不上会自动切换并记住可用的那个）；bqg9 的 mobile 为"
             "移动版域名；banshanren 的 homes 首项是“回家的路”，其余为阅读站候选；"
             "enabled 设为 false 可停用该书源（不参与聚合搜索/检测）。"
             "改完保存后重启阅读器生效。",
    "bqg9": {"name": "笔趣阁（内置）", "enabled": True,
             "homes": ["https://www.bqg9.xyz"], "mobile": "https://m.bqg9.xyz"},
    "banshanren": {"name": "搬山人小说网（内置）", "enabled": True,
                   "homes": ["https://www.banshanren.app/",
                             "https://www.banshanren.com",
                             "https://www.banshanren1.com",
                             "https://www.banshanren2.com",
                             "https://www.banshanren.cc",
                             "https://www.banshanren.org"]},
    "tkshuw": {"name": "天空书屋（内置）", "enabled": True,
               "homes": ["https://m.tkshuw.com", "https://www.tkshuw.com"]},
    "zxcs": {"name": "知轩藏书（内置）", "enabled": True,
             "homes": ["https://zxcs.zip"]},
    "80txt": {"name": "80小说网（内置）", "enabled": True,
              "homes": ["https://www.80txt.net"]},
    "yunxuange": {"name": "云轩阁小说网（内置）", "enabled": True,
                  "homes": ["https://www.yunxuange.com"]},
    "qishuxia": {"name": "奇书网（内置）", "enabled": True,
                 "homes": ["https://www.qishuxia.com"]},
    "baoshubook": {"name": "宝书网（内置）", "enabled": True,
                   "homes": ["https://www.baoshubook.com", "https://baoshubook.com"]},
    "sjshuku": {"name": "书库小说（内置）", "enabled": True,
                "homes": ["http://www.sjshuku.com"]},
    "ttnovels": {"name": "天天小说库（内置）", "enabled": True,
                 "homes": ["https://www.ttnovels.com", "https://ttnovels.com"]},
}


def source_short_name(src):
    """短名称：去掉“（内置）”，用于聚合搜索列表、状态栏等窄位置。"""
    name = re.sub(r"[（(]内置[）)]", "", getattr(src, "name", "") or "").strip()
    return name or getattr(src, "key", "")


def source_config_path():
    return os.path.join(_app_data_dir(), SOURCE_CONFIG_FILE)


def _clean_home_url(url):
    try:
        url = str(url).strip()
        p = urllib.parse.urlparse(url)
        if p.scheme not in ("http", "https") or not p.netloc:
            return ""
        return url
    except Exception:
        return ""


def _base_host(url):
    try:
        h = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    return h[4:] if h.startswith("www.") else h


def _same_base(a, b):
    """两个地址是否指向同一个站点（忽略末尾斜杠/协议/是否带 www）。"""
    ha, hb = _base_host(a), _base_host(b)
    return bool(ha) and ha == hb


def _dedupe_homes(homes):
    out, seen = [], set()
    for h in homes or ():
        h = _clean_home_url(h)
        if not h:
            continue
        key = (urllib.parse.urlparse(h).scheme, _base_host(h))
        if key in seen:
            continue
        seen.add(key)
        out.append(h)
    return out


def save_source_config_template(data=None):
    """把默认书源配置写到 %APPDATA%\\MinimalReader\\sources.json 供用户编辑。"""
    path = source_config_path()
    if os.path.isfile(path):
        return path
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data if data is not None else DEFAULT_SOURCE_CONFIG,
                      f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as e:
        log_note("写入 sources.json 失败：%s" % e)
    return path


def load_source_config(write_template=True):
    """内置默认值 + 用户 sources.json 覆盖（按书源合并，字段级覆盖）。"""
    data = json.loads(json.dumps(DEFAULT_SOURCE_CONFIG))
    path = source_config_path()
    user = None
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            user = loaded if isinstance(loaded, dict) else None
            if user is None:
                log_note("sources.json 顶层不是对象，忽略用户配置")
        except Exception as e:
            log_note("sources.json 解析失败，继续用内置配置：%s" % e)
    if isinstance(user, dict):
        for key, item in user.items():
            if key.startswith("_") or key not in data or not isinstance(item, dict):
                continue
            merged = data[key]
            if isinstance(item.get("name"), str) and item["name"].strip():
                merged["name"] = item["name"].strip()
            if isinstance(item.get("enabled"), bool):
                merged["enabled"] = item["enabled"]
            if isinstance(item.get("homes"), list):
                homes = _dedupe_homes(item.get("homes"))
                if homes:
                    merged["homes"] = homes
            if isinstance(item.get("mobile"), str) and _clean_home_url(item["mobile"]):
                merged["mobile"] = item["mobile"].strip()
    elif write_template:
        save_source_config_template(DEFAULT_SOURCE_CONFIG)
    return data


def set_source_home(src, new_home):
    """切换书源主域名，同时同步 referer / mobile / alt_home 等周边地址。"""
    old = getattr(src, "home", "") or ""
    src.home = new_home
    oh, nh = _base_host(old), _base_host(new_home)
    if not oh or not nh or oh == nh:
        return
    try:
        ref = getattr(src, "referer", None)
        if ref and _base_host(ref) == oh:
            rp = urllib.parse.urlparse(ref)
            np = urllib.parse.urlparse(new_home)
            src.referer = urllib.parse.urlunparse(rp._replace(netloc=np.netloc))
    except Exception:
        pass
    try:
        mob = getattr(src, "mobile", None)
        if mob:
            mp = urllib.parse.urlparse(mob)
            mh = (mp.hostname or "").lower()
            stem_old = oh[4:] if oh.startswith("www.") else oh
            stem_new = nh[4:] if nh.startswith("www.") else nh
            if mh in ("m." + stem_old, stem_old):
                new_mh = ("m." + stem_new) if mh.startswith("m.") else stem_new
                src.mobile = urllib.parse.urlunparse(mp._replace(netloc=new_mh))
    except Exception:
        pass
    try:
        alt = getattr(src, "alt_home", None)
        if alt and _base_host(alt) == nh:
            src.alt_home = old
    except Exception:
        pass


def _source_home_candidates(src):
    homes = [getattr(src, "home", "")]
    homes.extend(getattr(src, "mirror_homes", ()) or ())
    return _dedupe_homes(homes)


def apply_source_config(cfg=None):
    """把 sources.json 应用到书源实例：启停、名称、候选域名 + 上次可用的镜像。"""
    cfg = cfg if isinstance(cfg, dict) else load_source_config()
    for key, src in BOOK_SOURCES.items():
        item = cfg.get(key)
        if not isinstance(item, dict):
            continue
        src.enabled = bool(item.get("enabled", True))
        name = item.get("name")
        if isinstance(name, str) and name.strip():
            src.name = name.strip()
        homes = _dedupe_homes(item.get("homes"))
        if not homes:
            continue
        if key == "banshanren":
            # 搬山人自己从“回家的路”解析阅读站，这里只提供候选清单
            src.home = src.road_url = homes[0]
            src.alt_homes = tuple(homes[1:])
            continue
        primary = homes[0]
        chosen = primary
        try:
            cached = SETTINGS.value("sources/%s/base" % key, "", type=str)
        except Exception:
            cached = ""
        if cached:
            for h in homes:
                if _same_base(h, cached):
                    chosen = h
                    break
        src.mirror_homes = tuple(h for h in homes if not _same_base(h, chosen))
        set_source_home(src, chosen)
        mob = item.get("mobile")
        if key == "bqg9" and isinstance(mob, str) and _clean_home_url(mob):
            if _same_base(primary, chosen):
                src.mobile = mob
    return cfg


def _install_mirror_fallback(src):
    """给书源方法套一层“主域名失败自动换镜像域名重试一次”的逻辑。"""
    if getattr(src, "_mirror_fallback", False) or getattr(src, "mirror_self_managed", False):
        return src
    src._mirror_fallback = True
    for method_name in ("search", "toc", "chapter_text", "book_info"):
        orig = getattr(src, method_name, None)
        if not callable(orig):
            continue

        def make(method_name, orig):
            def wrapped(*args, **kwargs):
                try:
                    return orig(*args, **kwargs)
                except Exception as e:
                    homes = _source_home_candidates(src)
                    if len(homes) < 2:
                        raise
                    log_note("书源 %s.%s 失败（%s），尝试镜像：%s"
                             % (src.key, method_name, str(e)[:80],
                                "、".join(homes[1:])))
                    last = e
                    for alt in homes[1:]:
                        set_source_home(src, alt)
                        try:
                            result = orig(*args, **kwargs)
                        except Exception as e2:
                            last = e2
                            continue
                        src.mirror_homes = tuple(
                            h for h in homes if not _same_base(h, alt))
                        try:
                            SETTINGS.setValue("sources/%s/base" % src.key, alt)
                        except Exception:
                            pass
                        log_note("书源 %s 已切换到可用镜像：%s" % (src.key, alt))
                        return result
                    set_source_home(src, homes[0])
                    src.mirror_homes = tuple(homes[1:])
                    raise last
            return wrapped

        setattr(src, method_name, make(method_name, orig))
    return src


for _src in BOOK_SOURCES.values():
    _install_mirror_fallback(_src)


def enabled_sources():
    """可用（未在 sources.json 里停用）的书源列表，聚合搜索/批量检测用。"""
    return [s for s in BOOK_SOURCES.values() if getattr(s, "enabled", True)]


THEMES = {
    "day": {
        "bg": "#fafafa", "fg": "#222222", "panel": "#ffffff",
        "bar": "#f5f5f5", "border": "#e0e0e0", "hover": "#e8e8e8",
        "scroll": "#c0c0c0", "accent": "#3b82f6",
        "fg_min": "#999999", "fg_max": "#000000",
    },
    "night": {
        "bg": "#1a1a1a", "fg": "#c8c8c8", "panel": "#242424",
        "bar": "#1f1f1f", "border": "#333333", "hover": "#333333",
        "scroll": "#555555", "accent": "#60a5fa",
        "fg_min": "#666666", "fg_max": "#ffffff",
    },
    "sepia": {
        "bg": "#f4ecd8", "fg": "#3a3226", "panel": "#f4ecd8",
        "bar": "#eee2c8", "border": "#d8c9a8", "hover": "#e4d5b8",
        "scroll": "#b8a888", "accent": "#a06a2c",
        "fg_min": "#8a7a60", "fg_max": "#1a150e",
    },
}

DEFAULTS = {
    "font_family": "",
    "font_size": 18,
    "line_height": 1.7,
    "para_spacing": 8,
    "indent": 2,
    "margin": 56,
    "theme": "night",
    "text_brightness": 50,
    "bg_purity": 0,
    "panel_width": 0,
    "book_source": "bqg9",  # 新增：默认书源
    "file_encoding": "",  # 空 = 自动识别
    "stealth_hide": False,  # 鼠标移出窗口自动隐身
    "insecure_ssl": False,  # 忽略 HTTPS 证书错误（默认校验，仅个别站点需要时再开）
    "remember_last_book": True,  # 启动时自动打开上次读的书并回到上次位置
    "check_update": True,  # 启动时自动检查 GitHub 新版本
}

ENCODING_CHOICES = [
    ("自动识别", ""),
    ("UTF-8", "utf-8"),
    ("GB18030", "gb18030"),
    ("GBK", "gbk"),
    ("Big5", "big5"),
    ("UTF-16 LE", "utf-16-le"),
    ("UTF-16 BE", "utf-16-be"),
]
ENCODING_VALUES = {code for _, code in ENCODING_CHOICES if code}

MIN_W = 520
MIN_H = 150
DEFAULT_W = 900
DEFAULT_H = 700

WELCOME = """把 TXT 或 EPUB 拖进窗口，或按 Ctrl+O 打开。

点顶部“书架”可以浏览文件夹里的小说，并且可以使用“网络搜书”功能。
点顶部“快捷键”查看所有快捷键。

Ctrl+K        命令面板
Ctrl+F        搜索
Ctrl+B        添加书签
F11           全屏
Ctrl+Shift+H  全局隐藏 / 显示（含网络搜书窗口）
Ctrl+Shift+J  全局切换纯净模式
Esc           关闭面板 / 退出全屏 / 退出纯净模式

鼠标移到窗口顶部或底部，会浮出控制栏。"""


def default_font_family():
    if sys.platform.startswith("win"):
        return "Microsoft YaHei"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Noto Sans CJK SC"


def safe_key(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


# Windows 下不能作为文件名主干（主名，不含扩展名）的保留名
_WINDOWS_RESERVED_NAMES = (
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {"COM%d" % i for i in range(1, 10)}
    | {"LPT%d" % i for i in range(1, 10)}
)


def safe_filename(name, max_len=120):
    """把书名转成 Windows 合法文件名的主干。

    除了非法字符，还要处理结尾的点和空格（系统会静默截掉，导致最终路径和
    .part/.resume.json 对不上）、设备保留名（CON.txt 打不开）以及超长标题
    （超过 255 字符时 open() 直接 OSError）。
    """
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "", str(name or ""))
    name = re.sub(r"\s+", " ", name).strip().rstrip(" .")
    if not name:
        return "未命名"
    if name.split(".")[0].strip().upper() in _WINDOWS_RESERVED_NAMES:
        name = "_" + name
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    return name or "未命名"


def parse_book_info(filename):
    base = os.path.splitext(filename)[0].strip()
    title = base
    author = ""

    m = re.search(r"《([^》]+)》", base)
    if m:
        title = m.group(1).strip()
        rest = base[m.end():]
    else:
        rest = base
        title = re.sub(r"[\s_\-]*(作者[:：].*|校[对验]版?全?本?|精校版?全?本?|完本|完结|\(.*?\)|（.*?）|【.*?】)", "", base,
                       flags=re.I).strip()

    a = re.search(r"(作者[:：]?\s*|by\s+)([^\s\(\（\）\)]+)", rest, re.I)
    if a:
        author = a.group(2).strip()
    else:
        a = re.search(r"(作者[:：]?\s*|by\s+)([^\s\(\（\）\)]+)", base, re.I)
        if a:
            author = a.group(2).strip()

    if not title:
        title = base

    return title, author


def book_meta_path(path):
    return path + ".meta.json"


# 书籍移动/改名后 sidecar 会找不到；用“内容指纹”维护一份中央元数据缓存。
_META_CACHE_LOCK = threading.Lock()
_META_FP_CACHE = {}
_META_CACHE_MEM = None
_META_CACHE_MTIME = -1.0


def _app_data_dir():
    """应用数据目录：优先放在 QSettings 的 INI 文件同目录，否则用 APPDATA。

    注册表后端在 Windows 上把 fileName() 报成 "\\HKEY_CURRENT_USER\\..." 这种
    根路径，os.path.isabs() 会把它误判成绝对路径，文件最终被写到“当前盘符”
    下的 D:\\HKEY_CURRENT_USER\\...；必须要求路径带盘符才采用。
    """
    try:
        folder = os.path.dirname(SETTINGS.fileName())
        if folder and os.path.isabs(folder) and os.path.splitdrive(folder)[0]:
            return folder
    except Exception:
        pass
    base = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
    return os.path.join(base, "MinimalReader")


# ---------------- 错误日志（.pyw 没有控制台，异常必须落盘） ----------------

_LOG_KEEP_FILES = 5
_LOG_FOLDER_CACHE = []


def _log_folder():
    if _LOG_FOLDER_CACHE:
        folder = _LOG_FOLDER_CACHE[0]
    else:
        folder = os.path.join(_app_data_dir(), "logs")
        _LOG_FOLDER_CACHE.append(folder)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        return ""
    return folder


def _prune_log_files(folder, keep=_LOG_KEEP_FILES):
    try:
        files = [os.path.join(folder, name) for name in os.listdir(folder)
                 if name.startswith("error-") and name.endswith(".log")]
    except OSError:
        return
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for path in files[keep:]:
        try:
            os.remove(path)
        except OSError:
            pass


def log_exception(kind, exc_type=None, exc=None, tb=None):
    """把未捕获异常追加到 logs/error-YYYYMMDD.log，只保留最近几个文件。"""
    folder = _log_folder()
    if not folder:
        return
    if exc_type is None:
        exc_type, exc, tb = sys.exc_info()
    try:
        path = os.path.join(folder, "error-%s.log" % time.strftime("%Y%m%d"))
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n===== %s %s =====\n"
                    % (kind, time.strftime("%Y-%m-%d %H:%M:%S")))
            f.write("".join(traceback.format_exception(exc_type, exc, tb)))
    except Exception:
        return
    _prune_log_files(folder)


def log_note(message):
    """记一条非异常信息（启动、单实例等），方便事后看 .pyw 里发生了什么。"""
    folder = _log_folder()
    if not folder:
        return
    try:
        with open(os.path.join(folder, "app.log"), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message))
    except Exception:
        pass


def install_exception_hooks():
    """接管 sys/threading/unraisable 的异常出口，全部写日志后再照常打印。"""
    def hook(exc_type, exc, tb):
        log_exception("uncaught", exc_type, exc, tb)
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook

    if hasattr(threading, "excepthook"):
        def thread_hook(args):
            if args.exc_type is SystemExit:
                return
            name = getattr(getattr(args, "thread", None), "name", "?")
            log_exception("thread:%s" % name, args.exc_type,
                          args.exc_value, args.exc_traceback)
        threading.excepthook = thread_hook

    if hasattr(sys, "unraisablehook"):
        def unraisable_hook(args):
            log_exception("unraisable", args.exc_type,
                          args.exc_value, args.exc_traceback)
        sys.unraisablehook = unraisable_hook


def _meta_cache_file():
    return os.path.join(_app_data_dir(), "book_meta_cache.json")


def book_fingerprint(path):
    """用大小 + 首尾各 64KB 做内容指纹，移动/改名后仍能对上同一本书。"""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    cache_key = (os.path.abspath(path), int(st.st_mtime_ns), int(st.st_size))
    cached = _META_FP_CACHE.get(cache_key)
    if cached:
        return cached
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
            h.update(head)
            size = st.st_size
            if size > 65536:
                f.seek(max(0, size - 65536))
                h.update(f.read(65536))
            h.update(str(size).encode("ascii"))
        fp = h.hexdigest()
    except Exception:
        fp = ""
    if len(_META_FP_CACHE) > 2000:
        _META_FP_CACHE.clear()
    _META_FP_CACHE[cache_key] = fp
    return fp


def _read_meta_cache():
    global _META_CACHE_MEM, _META_CACHE_MTIME
    path = _meta_cache_file()
    try:
        mt = os.stat(path).st_mtime
    except OSError:
        mt = -1
    with _META_CACHE_LOCK:
        if _META_CACHE_MEM is not None and mt == _META_CACHE_MTIME:
            return _META_CACHE_MEM
        data = {}
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                data = raw
        except Exception:
            data = {}
        _META_CACHE_MEM = data
        _META_CACHE_MTIME = mt
        return data


def _write_meta_cache(data):
    global _META_CACHE_MEM, _META_CACHE_MTIME
    path = _meta_cache_file()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        try:
            _META_CACHE_MTIME = os.stat(path).st_mtime
        except OSError:
            _META_CACHE_MTIME = -1
    except Exception:
        pass
    _META_CACHE_MEM = data


def _central_meta_lookup(fingerprint):
    if not fingerprint:
        return {}
    data = _read_meta_cache()
    entry = data.get(fingerprint)
    return dict(entry) if isinstance(entry, dict) else {}


def _central_meta_store(fingerprint, fields):
    if not fingerprint or not fields:
        return
    _read_meta_cache()
    with _META_CACHE_LOCK:
        data = dict(_META_CACHE_MEM or {})
        entry = data.get(fingerprint)
        merged = dict(entry) if isinstance(entry, dict) else {}
        merged.update(fields)
        merged["updated"] = int(time.time())
        data[fingerprint] = merged
        if len(data) > 800:
            ordered = sorted(data.items(),
                             key=lambda kv: kv[1].get("updated", 0)
                             if isinstance(kv[1], dict) else 0,
                             reverse=True)[:600]
            data = dict(ordered)
        _write_meta_cache(data)


def save_book_meta(path, **fields):
    """写书旁 sidecar，同时按内容指纹写入中央缓存，移动/改名后仍可读。

    先合并已有 sidecar 再写，避免补抓书名/作者时把用户设置的书架分类等
    本地字段覆盖掉。
    """
    data = {k: v for k, v in fields.items() if v not in (None, "")}
    if not data:
        return
    merged = {}
    try:
        with open(book_meta_path(path), encoding="utf-8") as f:
            old = json.load(f)
        if isinstance(old, dict):
            merged = old
    except Exception:
        merged = {}
    merged.update(data)
    try:
        with open(book_meta_path(path), "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    _central_meta_store(book_fingerprint(path), data)


def load_book_meta(path):
    """先读 sidecar，再合并中央缓存；旧书只有 sidecar 时自动迁移一份。"""
    sidecar = {}
    try:
        with open(book_meta_path(path), encoding="utf-8") as f:
            raw = json.load(f)
        sidecar = raw if isinstance(raw, dict) else {}
    except Exception:
        sidecar = {}

    central = _central_meta_lookup(book_fingerprint(path))
    merged = dict(central)
    merged.update(sidecar)
    if sidecar and not central:
        _central_meta_store(book_fingerprint(path), sidecar)
    return merged


def save_book_shelf_category(path, category):
    """单独维护书架分类，避免与站点抓来的“分类/题材”字段混用。"""
    category = (category or "").strip()
    sidecar = {}
    try:
        with open(book_meta_path(path), encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            sidecar = raw
    except Exception:
        sidecar = {}
    if category:
        sidecar["shelf_category"] = category
    else:
        sidecar.pop("shelf_category", None)
    try:
        if sidecar:
            with open(book_meta_path(path), "w", encoding="utf-8") as f:
                json.dump(sidecar, f, ensure_ascii=False, indent=1)
        else:
            try:
                os.remove(book_meta_path(path))
            except OSError:
                pass
    except Exception:
        pass
    _central_meta_store(book_fingerprint(path), {"shelf_category": category})


def extract_book_header(text):
    """从 TXT 开头提取《书名》和作者。"""
    head = text[:4000]
    title = ""
    m = re.search(r"《([^》\n]{1,80})》", head)
    if m:
        title = m.group(1).strip()
    author = ""
    a = re.search(r"作者[：:]\s*([^\s（(【\n]{1,50})", head)
    if a:
        author = a.group(1).strip(" 　·,，。;；")
    return title, author


def _intro_is_section(line):
    """简介到这里结束：章节标题、目录、作者/字数等字段、版权声明。"""
    if re.match(r"^第[0-9零一二三四五六七八九十百千万两]+[章节回卷部篇集]", line):
        return True
    if re.match(r"^Chapter\s+\d+", line, re.I):
        return True
    if re.match(r"^(?:正文|目录|作者|状态|字数|校对|分类|标签|更新|来源|地址|"
                r"版权|声明|下载|更多精校|内容简介|作品简介|书籍简介)", line):
        return True
    return False


def _clean_intro_lines(lines):
    out = []
    for raw in lines:
        t = raw.strip()
        if not t:
            if out and out[-1] != "":
                out.append("")
            continue
        if t.startswith("=") or "zxcs.zip" in t.lower():
            continue
        if re.match(r"^(?:更多精校|更多精彩|本书由|下载地址|https?://|www\.)", t, re.I):
            continue
        t = re.sub(r"<[^>]+>", "", t)
        t = html.unescape(t)
        t = re.sub(r"[ \t　]+", " ", t).strip()
        out.append(t)
    while out and out[0] == "":
        out.pop(0)
    while out and out[-1] == "":
        out.pop()
    text = "\n".join(out).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


def extract_book_intro(text):
    """识别 TXT 里的简介段落；不再拿正文第一章凑数。"""
    head = text[:20000]
    lines = head.splitlines()
    label_re = re.compile(
        r"^(?:【\s*)?(内\s*容\s*简\s*介|作\s*品\s*简\s*介|书\s*籍\s*简\s*介|"
        r"故\s*事\s*简\s*介|内\s*容\s*介\s*绍|简\s*介|文\s*案)"
        r"(?:\s*】)?\s*(?:[：:]\s*)?(.*)$")

    # 1) 有明确“简介”标签：取标签后、下一节/章节前的段落
    for i, line in enumerate(lines[:200]):
        t = line.strip()
        if not t:
            continue
        m = label_re.match(t)
        if not m:
            continue
        body = []
        rest = m.group(2).strip()
        if rest and not _intro_is_section(rest):
            body.append(rest)
        for nxt in lines[i + 1:i + 120]:
            s = nxt.strip()
            if not s:
                if body:
                    body.append("")
                continue
            if _intro_is_section(s):
                break
            body.append(s)
            if sum(len(x) for x in body) > 1500:
                break
        intro = _clean_intro_lines(body)
        if len(intro) >= 6:
            return intro[:1500], True

    # 2) 没有标签：取“第1章”之前的前言段落；只有文件头就返回空
    pre = []
    for line in lines[:300]:
        s = line.strip()
        if not s:
            if pre:
                pre.append("")
            continue
        if re.match(r"^第[0-9零一二三四五六七八九十百千万两]+[章节回卷部篇集]", s) or \
                re.match(r"^Chapter\s+\d+", s, re.I):
            break
        if (s.startswith("《") and "》" in s) or re.match(
                r"^(?:作者|来源|状态|更新|地址|章节|字数|校对|分类|标签)[：:]", s):
            continue
        if s.startswith("=") or "zxcs.zip" in s.lower() or re.match(
                r"^(?:更多精校|更多精彩|本书由|下载地址|https?://)", s, re.I):
            continue
        pre.append(s)
        if sum(len(x) for x in pre) > 1200:
            break
    intro = _clean_intro_lines(pre)
    if len(intro) >= 40:
        return intro[:1200], False
    return "", False


def blend_color(c1, c2, t):
    t = max(0.0, min(1.0, t))
    r = int(c1.red() + (c2.red() - c1.red()) * t)
    g = int(c1.green() + (c2.green() - c1.green()) * t)
    b = int(c1.blue() + (c2.blue() - c1.blue()) * t)
    return QColor(r, g, b)


def compute_bg(theme, purity):
    """背景纯度：越高背景色越浓（暗色趋近纯黑、浅色趋近纯白），不改变色相。"""
    base = QColor(theme["bg"])
    p = max(0.0, min(100.0, float(purity))) / 100.0
    if p <= 0:
        return base
    h, s, v, a = base.getHsv()
    if h < 0:
        h = 0
    # 提饱和，低纯度主题也能看出“变浓”
    s = min(255, int(round(s * (1.0 + 1.6 * p))))
    if v < 128:
        v = max(0, int(round(v * (1.0 - p))))
    else:
        v = min(255, int(round(v + (255 - v) * p)))
    return QColor.fromHsv(h, s, v, a)


def compute_fg(theme, brightness):
    base = QColor(theme["fg"])
    b = max(0, min(100, int(brightness)))
    if b == 50:
        return base
    if b < 50:
        t = (50 - b) / 50.0
        return blend_color(base, QColor(theme.get("fg_min", "#888888")), t)
    t = (b - 50) / 50.0
    return blend_color(base, QColor(theme.get("fg_max", "#ffffff")), t)


def load_cfg():
    cfg = dict(DEFAULTS)
    for k, default in DEFAULTS.items():
        v = SETTINGS.value("cfg/" + k, default)
        if k in ("font_size", "para_spacing", "indent", "margin",
                 "text_brightness", "bg_purity", "panel_width"):
            try:
                cfg[k] = int(v)
            except Exception:
                pass
        elif k == "line_height":
            try:
                cfg[k] = float(v)
            except Exception:
                pass
        elif k in ("stealth_hide", "insecure_ssl", "remember_last_book",
                   "check_update"):
            if isinstance(v, bool):
                cfg[k] = v
            else:
                cfg[k] = str(v).strip().lower() in ("1", "true", "yes", "on")
        else:
            cfg[k] = str(v)
    if cfg["theme"] not in THEMES:
        cfg["theme"] = "night"
    cfg["text_brightness"] = max(0, min(100, int(cfg.get("text_brightness", 50))))
    cfg["bg_purity"] = max(0, min(100, int(cfg.get("bg_purity", 0))))
    cfg["panel_width"] = max(0, min(620, int(cfg.get("panel_width", 0))))
    if cfg["book_source"] not in BOOK_SOURCES:
        cfg["book_source"] = "bqg9"
    if cfg.get("file_encoding") not in ENCODING_VALUES:
        cfg["file_encoding"] = ""

    if not SETTINGS.value("migrated/night_default", False, type=bool):
        cfg["theme"] = "night"
        SETTINGS.setValue("cfg/theme", "night")
        SETTINGS.setValue("migrated/night_default", True)
    set_insecure_ssl(cfg.get("insecure_ssl", False))
    return cfg


def save_cfg(cfg):
    for k, v in cfg.items():
        SETTINGS.setValue("cfg/" + k, v)
    set_insecure_ssl(cfg.get("insecure_ssl", False))


def _text_quality(text):
    """给解码结果打分：CJK/常用标点加分，控制符、替换符、私用区字符重罚。

    gb18030 几乎能解码任意字节，必须比较“像不像正常中文”，否则 Big5 文本
    会先被 gb18030 解成一片私用区乱码。
    """
    good = bad = 0
    for ch in text[:24000]:
        o = ord(ch)
        if ch in "\n\r\t ":
            continue
        if 0x4E00 <= o <= 0x9FFF:
            good += 3
        elif 0x3400 <= o <= 0x4DBF or 0x20000 <= o <= 0x2A6DF:
            good += 2
        elif 0x3000 <= o <= 0x303F or 0xFF01 <= o <= 0xFF60:
            good += 1
        elif o < 32:
            bad += 4
        elif 0xE000 <= o <= 0xF8FF:  # gb18030 未定义区会落到私用区
            bad += 5
        elif o == 0xFFFD:
            bad += 6
        elif 0xD800 <= o <= 0xDFFF:
            bad += 6
        else:
            good += 1
    return good - bad


def _looks_clean_text(text):
    """UTF-8 严格解码后是否像正常文本（无 NUL/控制符/替换符/私用区）。"""
    if not text:
        return False
    for ch in text[:24000]:
        o = ord(ch)
        if o == 0 or (o < 32 and ch not in "\n\r\t"):
            return False
        if 0xE000 <= o <= 0xF8FF or o == 0xFFFD:
            return False
    return True


def _pick_encoding(raw):
    """在示例片段上比较候选编码，返回最像正常中文的编码名。

    仅对前 128KB 打分，避免为每个候选解码整本书；确定编码后再整本解码一次。
    """
    sample = raw[:131072]
    # UTF-8 优先：用增量解码容忍“片段末尾正好截断多字节字符”，否则一个
    # 合法 UTF-8 文件会因为抽样边界被判成 UTF-16/GBK 而整本乱码。
    try:
        probe = codecs.getincrementaldecoder("utf-8")("strict").decode(
            sample, final=False)
    except UnicodeDecodeError:
        probe = None
    if probe is not None and _looks_clean_text(probe):
        return "utf-8"

    # 中国大陆/繁体文本不含 0x00；真正的 UTF-16 文本里换行、空格、数字
    # 都会留下 0x00，因此没有 NUL 字节时不必考虑 UTF-16，否则 GBK 字节
    # 按 UTF-16 解码恰好落进 CJK 区，会拿到很高的假分数。
    encodings = ["gb18030", "big5", "gbk"]
    if b"\x00" in sample:
        encodings = ["utf-16-le", "utf-16-be"] + encodings

    candidates = []
    for enc in encodings:
        chunk = sample
        if enc.startswith("utf-16") and len(chunk) % 2:
            chunk = chunk[:-1]
        try:
            text = chunk.decode(enc)
        except UnicodeDecodeError:
            continue
        candidates.append((_text_quality(text), enc))
    if not candidates:
        return "gb18030"
    # 同分时保留靠前的候选；gb18030 排在大陆编码一侧，优先于 gbk
    return max(candidates, key=lambda item: item[0])[1]


def read_text_file(path, encoding=None):
    """读取文本文件：优先使用手动编码，否则按 BOM/内容自动识别。

    原来的顺序是 utf-8 → gb18030 → gbk → big5；gb18030 几乎不会抛错，
    Big5 和 UTF-16 都会被它先“成功”解码成乱码。这里先读一次字节，处理
    BOM/UTF-16，再在 gb18030 与 big5 之间按文本质量择优。
    """
    with open(path, "rb") as f:
        raw = f.read()
    if not raw:
        return ""

    if encoding:
        enc = str(encoding).strip()
        if enc in ("utf-8", "utf8") and raw.startswith(codecs.BOM_UTF8):
            enc = "utf-8-sig"
        try:
            text = raw.decode(enc, errors="replace")
            return text.lstrip("\ufeff")
        except LookupError:
            pass  # 配置里是未知编码名时退回自动识别

    # BOM 最可靠；UTF-32 的 BOM 前两字节与 UTF-16 相同，必须先判断
    if raw.startswith(codecs.BOM_UTF32_LE) or raw.startswith(codecs.BOM_UTF32_BE):
        return raw.decode("utf-32", errors="replace").lstrip("\ufeff")
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig", errors="replace")
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        return raw.decode("utf-16", errors="replace").lstrip("\ufeff")

    enc = _pick_encoding(raw)
    try:
        return raw.decode(enc)
    except UnicodeDecodeError:
        # 片段判断与全文不一致时，再在全文上按质量重选一次
        best = None
        for alt in (enc, "utf-16-le", "utf-16-be", "gb18030", "big5", "gbk"):
            try:
                text = raw.decode(alt)
            except UnicodeDecodeError:
                continue
            score = _text_quality(text)
            if best is None or score > best[0] + 1:
                best = (score, text)
        if best is not None:
            return best[1]
        return raw.decode("gb18030", errors="replace")


def _cover_color(title):
    hv = 0
    for ch in title:
        hv = (hv * 31 + ord(ch)) & 0xffffffff
    return QColor.fromHsv(hv % 360, 110, 170)


def _cover_first_char(title):
    clean_title = re.sub(r"[《》\[\]【】\(\)（）\s_\-]", "", title)
    return clean_title[:1] or title[:1] or "书"


def make_cover_png(title, w=90, h=126):
    """在后台线程生成封面：QImage 可在非 GUI 线程绘制，返回 PNG 字节。"""
    try:
        img = QImage(w, h, QImage.Format_RGB32)
        img.fill(_cover_color(title))
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(255, 255, 255, 230))
        font = QFont()
        font.setPointSize(24)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(img.rect(), Qt.AlignCenter, _cover_first_char(title))
        painter.end()

        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        data = bytes(buf.data())
        buf.close()
        return data
    except Exception:
        return b""


def make_cover(title, w=90, h=126):
    """兼容旧调用：主线程把 PNG 字节转成 QPixmap。"""
    pix = QPixmap()
    data = make_cover_png(title, w, h)
    if data and pix.loadFromData(data, "PNG"):
        return pix
    pix = QPixmap(w, h)
    pix.fill(_cover_color(title))
    return pix


def scan_shelf_files(folder, max_files=500):
    files = []
    if not folder or not os.path.isdir(folder):
        return files
    base_depth = folder.rstrip(os.sep).count(os.sep)
    try:
        for root, dirs, names in os.walk(folder):
            depth = root.count(os.sep) - base_depth
            if depth >= 3:
                dirs[:] = []
                continue
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in names:
                if name.lower().endswith((".txt", ".epub")):
                    files.append(os.path.join(root, name))
                    if len(files) >= max_files:
                        break
            if len(files) >= max_files:
                break
    except Exception:
        pass
    files.sort(key=lambda p: os.path.basename(p).lower())
    return files


_SHELF_CACHE_VERSION = 2


def _cover_cache_dir():
    path = os.path.join(_app_data_dir(), "covers")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        return ""
    return path


def cached_cover_png(title):
    """封面磁盘缓存：同一书名只绘制一次；损坏时自动重建。"""
    title = (title or "未命名").strip() or "未命名"
    folder = _cover_cache_dir()
    key = hashlib.sha1(("v1|" + title).encode("utf-8")).hexdigest()[:20]
    path = os.path.join(folder, key + ".png") if folder else ""
    if path:
        try:
            with open(path, "rb") as f:
                data = f.read()
            if len(data) > 100 and data.startswith(b"\x89PNG\r\n\x1a\n"):
                return data
        except OSError:
            pass
    data = make_cover_png(title, 72, 100)
    if path and data:
        try:
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except OSError:
            pass
    return data


def _shelf_cache_file(folder):
    key = hashlib.md5(
        os.path.normcase(os.path.abspath(folder)).encode("utf-8")
    ).hexdigest()[:16]
    return os.path.join(_app_data_dir(), "shelf_cache_%s.json" % key)


def _load_shelf_cache(folder):
    try:
        with open(_shelf_cache_file(folder), encoding="utf-8") as f:
            data = json.load(f)
        if (isinstance(data, dict)
                and data.get("version") == _SHELF_CACHE_VERSION
                and isinstance(data.get("entries"), dict)):
            return data["entries"]
    except Exception:
        pass
    return {}


def _save_shelf_cache(folder, entries):
    try:
        path = _shelf_cache_file(folder)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = {
            "version": _SHELF_CACHE_VERSION,
            "folder": os.path.abspath(folder),
            "entries": entries,
        }
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass


def clear_shelf_caches(folder):
    """清空全部书架扫描清单和封面缓存，返回删除的封面文件数。"""
    app_dir = _app_data_dir()
    try:
        for name in os.listdir(app_dir):
            if name.startswith("shelf_cache_") and name.endswith(".json"):
                try:
                    os.remove(os.path.join(app_dir, name))
                except OSError:
                    pass
    except OSError:
        pass

    removed = 0
    folder_covers = _cover_cache_dir()
    if not folder_covers:
        return removed
    try:
        for name in os.listdir(folder_covers):
            if name.startswith("."):
                continue
            try:
                os.remove(os.path.join(folder_covers, name))
                removed += 1
            except OSError:
                pass
    except OSError:
        pass
    return removed


class _TextExtractor(HTMLParser):
    BLOCK = {
        "p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6",
        "li", "tr", "section", "article", "blockquote", "pre",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.title = ""
        self._in_title = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style"):
            if self._skip:
                self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
        else:
            self.parts.append(data)

    def get_text(self):
        text = "".join(self.parts)
        text = re.sub(r"[ \t\u00a0]+", " ", text)
        text = re.sub(r"\n\s*\n+", "\n\n", text)
        return text.strip()


class Book:
    def __init__(self, path, encoding=None):
        self.path = os.path.abspath(path)
        self.title = os.path.splitext(os.path.basename(path))[0]
        self.author = ""
        self.text = ""
        self.chapters = []
        ext = os.path.splitext(path)[1].lower()
        if ext == ".epub":
            self._load_epub(path)
        else:
            self._load_txt(path, encoding)
        if not self.text.strip():
            raise ValueError("文件中没有可显示的文本")
        if not self.chapters:
            self.chapters = [("正文", 0)]
        self.chapter_positions = [max(0, int(p)) for _, p in self.chapters]
        # 渲染分段：通常与章节一一对应；没有章节或单章过长时按字数切分，
        # 保证“分窗口渲染”不会把整本书一次性塞进 QTextDocument。
        self.segments = self._build_segments()
        self.segment_positions = [start for start, _end in self.segments]

    SEGMENT_MAX_CHARS = 30000

    def _build_segments(self):
        """返回 [(start, end), ...]，覆盖全文且每段不超过 SEGMENT_MAX_CHARS。"""
        text_len = len(self.text)
        max_chars = max(1000, int(self.SEGMENT_MAX_CHARS))
        segments = []
        for i, (_title, pos) in enumerate(self.chapters):
            start = max(0, min(int(pos), text_len))
            end = (self.chapters[i + 1][1] if i + 1 < len(self.chapters)
                   else text_len)
            end = max(start, min(int(end), text_len))
            while end - start > max_chars:
                # 优先在段末换行处切，读起来不会把一句话劈成两半
                cut = self.text.rfind("\n", start + max_chars // 2,
                                      start + max_chars)
                cut = cut + 1 if cut > start else start + max_chars
                segments.append((start, cut))
                start = cut
            if end > start:
                segments.append((start, end))
        if not segments:
            segments.append((0, max(1, text_len)))
        return segments

    def segment_index(self, pos):
        """按字符位置二分查找所在的渲染段。"""
        try:
            pos = int(pos)
        except (TypeError, ValueError):
            pos = 0
        idx = bisect.bisect_right(self.segment_positions, pos) - 1
        return max(0, min(idx, len(self.segments) - 1))

    def chapter_index(self, pos):
        """按字符位置二分查找当前章节，O(log n)。"""
        if not self.chapters:
            return 0
        try:
            pos = int(pos)
        except (TypeError, ValueError):
            pos = 0
        idx = bisect.bisect_right(self.chapter_positions, pos) - 1
        return max(0, min(idx, len(self.chapters) - 1))

    def _load_txt(self, path, encoding=None):
        text = read_text_file(path, encoding)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.text = text
        pattern = re.compile(
            r"^\s*(?:正文\s*)?"
            r"(?:第\s*[0-9０-９零一二三四五六七八九十百千万两]+\s*[章节回卷部篇集]"
            r"|(?:序章|楔子|引子|前言|后记|尾声|番外)(?=\s|[：:、.]|$)"
            r"|Chapter\s+\d+)"
            r"[^\n]{0,80}\s*$",
            re.IGNORECASE,
        )
        pos = 0
        for line in text.splitlines(keepends=True):
            stripped = line.strip()
            if stripped and len(stripped) < 92 and pattern.match(stripped):
                self.chapters.append((stripped, pos))
            pos += len(line)

    def _load_epub(self, path):
        with zipfile.ZipFile(path) as z:
            try:
                container = z.read("META-INF/container.xml").decode("utf-8", "replace")
            except KeyError:
                raise ValueError("不是有效的 EPUB 文件")
            m = re.search(r'full-path="([^"]+)"', container)
            if not m:
                raise ValueError("EPUB 缺少 OPF 路径")
            opf_path = m.group(1)
            base = os.path.dirname(opf_path)
            opf_data = z.read(opf_path).decode("utf-8", "replace")
            root = ET.fromstring(opf_data)

            OPF = "{http://www.idpf.org/2007/opf}"
            DC = "{http://purl.org/dc/elements/1.1/}"

            t = root.find(".//" + DC + "title")
            if t is not None and t.text:
                self.title = t.text.strip()
            a = root.find(".//" + DC + "creator")
            if a is not None and a.text:
                self.author = a.text.strip()

            manifest = {}
            for item in root.iter(OPF + "item"):
                manifest[item.get("id")] = item.get("href")

            spine_ids = []
            for itemref in root.iter(OPF + "itemref"):
                spine_ids.append(itemref.get("idref"))

            parts = []
            offset = 0
            for sid in spine_ids:
                href = manifest.get(sid)
                if not href:
                    continue
                href = urllib.parse.unquote(href)
                full = os.path.normpath(os.path.join(base, href)).replace("\\", "/")
                try:
                    raw = z.read(full).decode("utf-8", "replace")
                except KeyError:
                    continue
                ex = _TextExtractor()
                ex.feed(raw)
                ex.close()
                chapter_title = ex.title.strip()
                chapter_text = ex.get_text()
                chapter_text = chapter_text.replace("\r\n", "\n").replace("\r", "\n")
                if not chapter_text.strip():
                    continue
                if not chapter_title:
                    first_line = chapter_text.strip().splitlines()[0][:40]
                    chapter_title = first_line if first_line else "第 %d 节" % (len(parts) + 1)
                if parts:
                    parts.append("\n\n")
                    offset += 2
                self.chapters.append((chapter_title, offset))
                parts.append(chapter_text)
                offset += len(chapter_text)
            self.text = "".join(parts)


class ReaderView(QTextBrowser):
    user_scrolled = Signal(int)  # 滚轮方向：+1 向下，-1 向上

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Reader")
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._current_theme = None
        self._scrollbar_visible = False
        self._line_px = 30
        self._is_camo = False

        self._align_timer = QTimer(self)
        self._align_timer.setSingleShot(True)
        self._align_timer.setInterval(150)
        self._align_timer.timeout.connect(self.align_to_top)

    def align_pos_to_top(self, pos):
        doc = self.document()
        safe_pos = min(max(0, int(pos)), max(0, doc.characterCount() - 1))
        cursor = QTextCursor(doc)
        cursor.setPosition(safe_pos)
        cursor.movePosition(QTextCursor.StartOfLine)
        rect = self.cursorRect(cursor)
        top_y = self.viewport().contentsRect().top()
        dy = rect.top() - top_y
        if abs(dy) > 1:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + dy)

    def align_to_top(self):
        top_left = QPoint(self.viewport().contentsRect().left() + 5,
                          self.viewport().contentsRect().top() + 5)
        cursor = self.cursorForPosition(top_left)
        cursor.movePosition(QTextCursor.StartOfLine)
        rect = self.cursorRect(cursor)
        top_y = self.viewport().contentsRect().top()
        dy = rect.top() - top_y
        if abs(dy) > 1:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + dy)

    def apply_style(self, cfg, theme):
        self._current_theme = theme
        family = cfg["font_family"] or default_font_family()
        font = QFont(family, cfg["font_size"])
        self.document().setDefaultFont(font)
        self.setFont(font)

        fm = self.fontMetrics()
        self._line_px = max(8, int(fm.lineSpacing() * float(cfg["line_height"])))

        pal = self.palette()
        pal.setColor(QPalette.Base, QColor(theme["bg"]))
        pal.setColor(QPalette.Text, QColor(theme["fg"]))
        self.setPalette(pal)
        self.viewport().setPalette(pal)
        self.setStyleSheet(
            "QTextBrowser#Reader { background: %s; color: %s; border: none; padding-right: 4px; }"
            % (theme["bg"], theme["fg"])
        )
        self._update_scrollbar_style()

        doc = self.document()
        doc.setDocumentMargin(cfg["margin"])
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        cursor.select(QTextCursor.Document)
        fmt = QTextBlockFormat()
        fmt.setLineHeight(float(cfg["line_height"]) * 100.0, 1)
        fmt.setTopMargin(cfg["para_spacing"])
        fmt.setBottomMargin(cfg["para_spacing"])
        fmt.setTextIndent(cfg["indent"] * cfg["font_size"])
        cursor.mergeBlockFormat(fmt)
        cursor.endEditBlock()

    def set_scrollbar_visible(self, visible):
        if self._scrollbar_visible == visible:
            return
        self._scrollbar_visible = visible
        self._update_scrollbar_style()

    def _update_scrollbar_style(self):
        if self._current_theme is None:
            return
        handle = self._current_theme["scroll"] if self._scrollbar_visible else "transparent"
        sb = self.verticalScrollBar()
        margin = 0 if self._is_camo else max(0, min(46, self.height() // 4))
        sb.setStyleSheet(
            f"QScrollBar:vertical {{ width: 14px; background: transparent; margin: {margin}px 0px {margin}px 0px; }}"
            f"QScrollBar::handle:vertical {{ background: {handle}; border-radius: 4px; margin-right: 6px; min-height: 20px; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
        )

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y()
        if delta == 0:
            return
        bar = self.verticalScrollBar()
        if bar.maximum() <= 0:
            return
        step = self._line_px
        if delta > 0:
            bar.setValue(max(bar.minimum(), bar.value() - step))
            self.user_scrolled.emit(-1)
        else:
            bar.setValue(min(bar.maximum(), bar.value() + step))
            self.user_scrolled.emit(1)
        self._align_timer.start()
        event.accept()

    def keyPressEvent(self, event):
        super().keyPressEvent(event)
        if event.key() == Qt.Key_PageDown:
            self.user_scrolled.emit(1)
        elif event.key() == Qt.Key_PageUp:
            self.user_scrolled.emit(-1)


class ResizeHandle(QWidget):
    EDGE_MAP = {
        "left": Qt.LeftEdge,
        "right": Qt.RightEdge,
        "top": Qt.TopEdge,
        "bottom": Qt.BottomEdge,
        "top-left": Qt.LeftEdge | Qt.TopEdge,
        "top-right": Qt.RightEdge | Qt.TopEdge,
        "bottom-left": Qt.LeftEdge | Qt.BottomEdge,
        "bottom-right": Qt.RightEdge | Qt.BottomEdge,
    }

    def __init__(self, parent, edges):
        super().__init__(parent)
        self.edges = edges
        self._start = None
        self._geo = None
        self._setup_cursor()
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setStyleSheet("background: transparent;")

    def _setup_cursor(self):
        e = self.edges
        if e in ("left", "right"):
            self.setCursor(Qt.SizeHorCursor)
        elif e in ("top", "bottom"):
            self.setCursor(Qt.SizeVerCursor)
        elif e in ("top-left", "bottom-right"):
            self.setCursor(Qt.SizeFDiagCursor)
        elif e in ("top-right", "bottom-left"):
            self.setCursor(Qt.SizeBDiagCursor)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        win = self.window()
        if win.isMaximized() or win.isFullScreen():
            return
        if hasattr(win, "is_camouflage") and win.is_camouflage():
            return
        wh = win.windowHandle()
        if wh is not None:
            try:
                if wh.startSystemResize(self.EDGE_MAP[self.edges]):
                    e.accept()
                    return
            except Exception:
                pass
        self._start = e.globalPosition().toPoint()
        self._geo = win.geometry()
        try:
            self.grabMouse()
        except Exception:
            pass
        e.accept()

    def mouseMoveEvent(self, e):
        if self._start is None:
            return
        if QWidget.mouseGrabber() is not self:
            try:
                self.grabMouse()
            except Exception:
                pass
        delta = e.globalPosition().toPoint() - self._start
        g = QRect(self._geo)
        minw, minh = MIN_W, MIN_H
        if "left" in self.edges:
            new_left = g.left() + delta.x()
            if g.right() - new_left >= minw:
                g.setLeft(new_left)
        if "right" in self.edges:
            new_right = g.right() + delta.x()
            if new_right - g.left() >= minw:
                g.setRight(new_right)
        if "top" in self.edges:
            new_top = g.top() + delta.y()
            if g.bottom() - new_top >= minh:
                g.setTop(new_top)
        if "bottom" in self.edges:
            new_bottom = g.bottom() + delta.y()
            if new_bottom - g.top() >= minh:
                g.setBottom(new_bottom)
        self.window().setGeometry(g)
        e.accept()

    def mouseReleaseEvent(self, e):
        if self._start is not None:
            try:
                self.releaseMouse()
            except Exception:
                pass
        self._start = None
        e.accept()


class OverlayBar(QFrame):
    COMPACT_THRESHOLD = 820

    def __init__(self, parent):
        super().__init__(parent)
        self.main = parent
        self.setObjectName("TopBar")
        self._pressed = False
        self._drag_offset = QPoint()

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 8, 0)
        lay.setSpacing(2)

        self.title_label = QLabel("未打开书籍")
        self.title_label.setObjectName("BarTitle")
        lay.addWidget(self.title_label)
        lay.addStretch(1)

        self.btn_toc = self._add_btn(lay, "目录", lambda: self.main.toggle_panel("toc"))
        self.btn_shelf = self._add_btn(lay, "书架", lambda: self.main.toggle_panel("shelf"))
        self.btn_detail = self._add_btn(lay, "详情", self.main.show_current_detail)
        self.btn_detail.setToolTip("查看当前书籍详情；再点一次收起侧栏")
        self.btn_detail.setVisible(False)
        self.btn_search = self._add_btn(lay, "搜索", self.main.show_search)
        self.btn_add_bm = self._add_btn(lay, "+书签", self.main.add_bookmark)
        self.btn_bookmark = self._add_btn(lay, "书签", lambda: self.main.toggle_panel("bookmark"))
        self.btn_settings = self._add_btn(lay, "设置", lambda: self.main.toggle_panel("settings"))
        self.btn_shortcuts = self._add_btn(lay, "快捷键", self.main.show_shortcuts)

        self.more_menu = QMenu(self)
        self.more_menu.addAction("搜索", self.main.show_search)
        self.more_menu.addAction("添加书签", self.main.add_bookmark)
        self.more_menu.addAction("书签列表", lambda: self.main.toggle_panel("bookmark"))
        self.more_menu.addSeparator()
        self.more_menu.addAction("阅读设置", lambda: self.main.toggle_panel("settings"))
        self.more_menu.addAction("快捷键说明", self.main.show_shortcuts)

        self.btn_more = self._add_btn(lay, "更多", self._show_more)
        self.btn_more.setVisible(False)

        self.btn_min = self._add_btn(lay, "—", self.main.showMinimized)
        self.btn_max = self._add_btn(lay, "□", self.main.toggle_max)
        self.btn_close = self._add_btn(lay, "✕", self.main.close, "CloseBtn")

    def _add_btn(self, lay, text, slot, name=""):
        b = QToolButton()
        b.setText(text)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(slot)
        if name:
            b.setObjectName(name)
        lay.addWidget(b)
        return b

    def _show_more(self):
        btn = self.btn_more
        pos = btn.mapToGlobal(QPoint(0, btn.height()))
        self.more_menu.exec(pos)

    def adjust_for_width(self, width):
        compact = width < self.COMPACT_THRESHOLD
        for b in (self.btn_search, self.btn_add_bm, self.btn_bookmark,
                  self.btn_settings, self.btn_shortcuts):
            b.setVisible(not compact)
        self.btn_more.setVisible(compact)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._pressed = True
            self._drag_offset = e.globalPosition().toPoint() - self.main.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._pressed and not self.main.isMaximized():
            self.main.move(e.globalPosition().toPoint() - self._drag_offset)
            e.accept()

    def mouseReleaseEvent(self, e):
        self._pressed = False

    def mouseDoubleClickEvent(self, e):
        self.main.toggle_max()


class BottomBar(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.main = parent
        self.setObjectName("BottomBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 14, 0)
        lay.setSpacing(10)

        self.chapter_label = QLabel("")
        self.chapter_label.setMinimumWidth(120)
        lay.addWidget(self.chapter_label)

        self.progress_slider = QSlider(Qt.Horizontal)
        self.progress_slider.setRange(0, 1000)
        lay.addWidget(self.progress_slider, 1)

        self.progress_label = QLabel("0%")
        self.progress_label.setMinimumWidth(42)
        self.progress_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.progress_label)


class _ClickLabel(QLabel):
    """可点击的标签：点书源名称/地址也能切换选中的书源。"""

    clicked = Signal()

    def mousePressEvent(self, event):
        self.clicked.emit()
        super().mousePressEvent(event)


class SettingsPage(QWidget):
    changed = Signal()
    window_size_changed = Signal(int, int)
    reload_requested = Signal()
    about_requested = Signal()
    update_requested = Signal()

    def __init__(self):
        super().__init__()
        self._loading = False
        self._probe = None
        self._probe_all = None
        self._probe_key = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        form = QFormLayout()
        self.form = form
        form.setLabelAlignment(Qt.AlignRight)
        form.setSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.font_combo = QFontComboBox()
        self.font_combo.setMinimumWidth(120)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(10, 42)
        self.line_spin = QDoubleSpinBox()
        self.line_spin.setRange(1.0, 2.6)
        self.line_spin.setSingleStep(0.1)
        self.line_spin.setDecimals(1)
        self.para_spin = QSpinBox()
        self.para_spin.setRange(0, 40)
        self.indent_spin = QSpinBox()
        self.indent_spin.setRange(0, 4)
        self.margin_spin = QSpinBox()
        self.margin_spin.setRange(0, 180)
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("日间", "day")
        self.theme_combo.addItem("夜间", "night")
        self.theme_combo.addItem("护眼", "sepia")

        self.encoding_combo = QComboBox()
        for label, code in ENCODING_CHOICES:
            self.encoding_combo.addItem(label, code)
        self.encoding_combo.setToolTip(
            "自动识别失败时手动指定文字编码；修改后点“重新加载”立即生效")
        self.encoding_reload_btn = QPushButton("重新加载")
        self.encoding_reload_btn.setToolTip("按当前编码重新打开正在阅读的书")
        self.encoding_reload_btn.clicked.connect(self.reload_requested.emit)
        encoding_row = QWidget()
        encoding_lay = QHBoxLayout(encoding_row)
        encoding_lay.setContentsMargins(0, 0, 0, 0)
        encoding_lay.setSpacing(6)
        encoding_lay.addWidget(self.encoding_combo, 1)
        encoding_lay.addWidget(self.encoding_reload_btn)

        # 书源选择：单选列表（名称 + 站点地址），与阅读器的书源面板一致
        self.source_group = QGroupBox("书源")
        self.source_group.setObjectName("SourceGroup")
        sg_lay = QVBoxLayout(self.source_group)
        sg_lay.setContentsMargins(12, 8, 12, 10)
        sg_lay.setSpacing(2)

        self._source_radios = {}
        self._source_btn_group = QButtonGroup(self)
        self._source_btn_group.setExclusive(True)
        self._source_keys_by_id = {}
        self._source_health_labels = {}
        self._source_name_labels = {}
        self._source_url_labels = {}
        for i, (key, source) in enumerate(BOOK_SOURCES.items()):
            row = QWidget()
            row_lay = QHBoxLayout(row)
            row_lay.setContentsMargins(0, 4, 0, 4)
            row_lay.setSpacing(10)

            radio = QRadioButton()
            radio.setObjectName("SourceRadio")
            radio.toggled.connect(self._on_source_toggled)

            text_box = QVBoxLayout()
            text_box.setSpacing(1)
            name_label = _ClickLabel(source.name)
            name_label.setObjectName("SourceName")
            url_label = _ClickLabel(source.home)
            url_label.setObjectName("SourceUrl")
            name_label.clicked.connect(lambda r=radio: r.setChecked(True))
            url_label.clicked.connect(lambda r=radio: r.setChecked(True))
            text_box.addWidget(name_label)
            text_box.addWidget(url_label)

            health = QLabel("")
            health.setObjectName("SourceHealth")
            health.setToolTip("还没检测过；点下方“检测全部书源”")
            row_lay.addWidget(radio, 0, Qt.AlignTop)
            row_lay.addLayout(text_box, 1)
            row_lay.addWidget(health, 0, Qt.AlignTop)
            sg_lay.addWidget(row)
            self._source_radios[key] = radio
            self._source_keys_by_id[i] = key
            self._source_health_labels[key] = health
            self._source_name_labels[key] = name_label
            self._source_url_labels[key] = url_label
            self._source_btn_group.addButton(radio, i)

        self._source_note = QLabel("")
        self._source_note.setObjectName("SourceNote")
        self._source_note.setWordWrap(True)
        sg_lay.addWidget(self._source_note)

        test_row = QHBoxLayout()
        test_row.setSpacing(6)
        self.test_btn = QPushButton("测试当前书源")
        self.test_btn.setToolTip("对当前选中的书源试搜一次（会顺带检测镜像域名）")
        self.test_btn.clicked.connect(self.test_source)
        self.test_all_btn = QPushButton("检测全部书源")
        self.test_all_btn.setToolTip("逐个试搜一次，结果会记在左侧状态列里")
        self.test_all_btn.clicked.connect(self.test_all_sources)
        self.source_cfg_btn = QPushButton("书源配置")
        self.source_cfg_btn.setToolTip(
            "打开 sources.json：可修改域名、添加镜像域名、停用书源（保存后重启生效）")
        self.source_cfg_btn.clicked.connect(self.open_source_config)
        test_row.addWidget(self.test_btn)
        test_row.addWidget(self.test_all_btn)
        test_row.addWidget(self.source_cfg_btn)
        sg_lay.addLayout(test_row)
        self.test_label = QLabel("")
        self.test_label.setObjectName("SourceNote")
        self.test_label.setWordWrap(True)
        sg_lay.addWidget(self.test_label)
        self.refresh_source_health()

        form.addRow("字体", self.font_combo)
        form.addRow("字号", self.size_spin)
        form.addRow("行距", self.line_spin)
        form.addRow("段距", self.para_spin)
        form.addRow("首行缩进（字）", self.indent_spin)
        form.addRow("页边距", self.margin_spin)
        form.addRow("主题", self.theme_combo)
        form.addRow("文字编码", encoding_row)

        self.brightness_slider = QSlider(Qt.Horizontal)
        self.brightness_slider.setRange(0, 100)
        self.brightness_slider.setSingleStep(5)
        self.brightness_slider.setPageStep(10)
        self.brightness_label = QLabel("50%")
        self.brightness_label.setMinimumWidth(40)
        self.brightness_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.brightness_slider.valueChanged.connect(
            lambda v: self.brightness_label.setText("%d%%" % v))

        bright_row = QWidget()
        bright_lay = QHBoxLayout(bright_row)
        bright_lay.setContentsMargins(0, 0, 0, 0)
        bright_lay.setSpacing(6)
        bright_lay.addWidget(self.brightness_slider, 1)
        bright_lay.addWidget(self.brightness_label)
        form.addRow("字体亮度", bright_row)

        self.purity_slider = QSlider(Qt.Horizontal)
        self.purity_slider.setRange(0, 100)
        self.purity_slider.setSingleStep(5)
        self.purity_slider.setPageStep(10)
        self.purity_slider.setToolTip(
            "背景颜色纯度：越高背景色越浓（暗色更接近纯黑，浅色更接近纯白）")
        self.purity_label = QLabel("0%")
        self.purity_label.setMinimumWidth(40)
        self.purity_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.purity_slider.valueChanged.connect(
            lambda v: self.purity_label.setText("%d%%" % v))

        purity_row = QWidget()
        purity_lay = QHBoxLayout(purity_row)
        purity_lay.setContentsMargins(0, 0, 0, 0)
        purity_lay.setSpacing(6)
        purity_lay.addWidget(self.purity_slider, 1)
        purity_lay.addWidget(self.purity_label)
        form.addRow("背景纯度", purity_row)

        self.win_w_spin = QSpinBox()
        self.win_w_spin.setRange(MIN_W, 2560)
        self.win_w_spin.setSingleStep(10)
        self.win_w_spin.setSuffix(" px")
        self.win_h_spin = QSpinBox()
        self.win_h_spin.setRange(MIN_H, 1600)
        self.win_h_spin.setSingleStep(10)
        self.win_h_spin.setSuffix(" px")
        self.win_apply_btn = QPushButton("应用")
        self.win_apply_btn.clicked.connect(self._apply_window_size)

        self.panel_slider = QSlider(Qt.Horizontal)
        self.panel_slider.setRange(0, 620)
        self.panel_slider.setSingleStep(10)
        self.panel_slider.setPageStep(40)
        self.panel_slider.setToolTip(
            "0 = 随窗口自适应；向右拖动可固定侧栏宽度（280–620 px）")
        self.panel_label = QLabel("自动")
        self.panel_label.setMinimumWidth(48)
        self.panel_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.panel_auto_btn = QPushButton("自适应")
        self.panel_auto_btn.setToolTip("侧栏宽度随窗口宽度自动变化")
        self.panel_auto_btn.clicked.connect(lambda: self.panel_slider.setValue(0))
        self.panel_slider.valueChanged.connect(self._update_panel_label)

        panel_row = QWidget()
        panel_lay = QHBoxLayout(panel_row)
        panel_lay.setContentsMargins(0, 0, 0, 0)
        panel_lay.setSpacing(6)
        panel_lay.addWidget(self.panel_slider, 1)
        panel_lay.addWidget(self.panel_label)
        panel_lay.addWidget(self.panel_auto_btn)
        form.addRow("侧栏宽度", panel_row)

        win_row = QWidget()
        win_lay = QHBoxLayout(win_row)
        win_lay.setContentsMargins(0, 0, 0, 0)
        win_lay.setSpacing(4)
        win_lay.addWidget(self.win_w_spin, 1)
        win_lay.addWidget(QLabel("×"))
        win_lay.addWidget(self.win_h_spin, 1)
        win_lay.addWidget(self.win_apply_btn)
        form.addRow("窗口大小", win_row)

        self.stealth_check = QCheckBox("鼠标移出窗口后自动隐身")
        self.stealth_check.setToolTip(
            "开启后，鼠标一旦移出窗口（含侧栏、弹出菜单和对话框）就会自动隐藏：\n"
            "屏幕、任务栏和 Alt+Tab 中都找不到；鼠标移回原窗口区域即自动恢复显示。\n"
            "也可按全局热键 Ctrl+Shift+H 或再次运行程序唤回。\n"
            "需要已注册全局热键（keyboard 库）才能开启。")
        form.addRow("隐身模式", self.stealth_check)

        self.remember_check = QCheckBox("重新打开时自动打开上次读的书")
        self.remember_check.setToolTip(
            "开启后，下次启动会自动打开上次阅读的书，并回到上次读到位置；\n"
            "关闭则启动后停在欢迎页（阅读进度仍然会保存）。")
        form.addRow("阅读记忆", self.remember_check)

        self.insecure_ssl_check = QCheckBox("忽略 HTTPS 证书错误")
        self.insecure_ssl_check.setToolTip(
            "默认会校验 HTTPS 证书；只有个别书源证书异常、确认可信时再开启（不推荐）。\n"
            "开启后所有抓取和下载都不校验证书，可能被中间人篡改内容。")
        form.addRow("网络证书", self.insecure_ssl_check)

        self.update_check = QCheckBox("启动时自动检查更新")
        self.update_check.setToolTip(
            "开启后每天最多一次在后台查询 GitHub 上的最新版本，有新版本时提示前往下载；\n"
            "也可以在下方点“检查更新”手动检查。")
        form.addRow("版本更新", self.update_check)

        lay.addLayout(form)
        lay.addWidget(self.source_group)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self.reset_btn = QPushButton("恢复默认")
        self.reset_btn.clicked.connect(self.reset)
        self.update_btn = QPushButton("检查更新")
        self.update_btn.setToolTip("立即查询 GitHub 上的最新版本")
        self.update_btn.clicked.connect(self.update_requested.emit)
        self.about_btn = QPushButton("关于 / 版本")
        self.about_btn.clicked.connect(self.about_requested.emit)
        btn_row.addWidget(self.reset_btn)
        btn_row.addWidget(self.update_btn)
        btn_row.addWidget(self.about_btn)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)
        lay.addStretch(1)

        self.font_combo.currentFontChanged.connect(self._on_change)
        self.size_spin.valueChanged.connect(self._on_change)
        self.line_spin.valueChanged.connect(self._on_change)
        self.para_spin.valueChanged.connect(self._on_change)
        self.indent_spin.valueChanged.connect(self._on_change)
        self.margin_spin.valueChanged.connect(self._on_change)
        self.theme_combo.currentIndexChanged.connect(self._on_change)
        self.encoding_combo.currentIndexChanged.connect(self._on_change)
        self.brightness_slider.valueChanged.connect(self._on_change)
        self.purity_slider.valueChanged.connect(self._on_change)
        self.panel_slider.valueChanged.connect(self._on_change)
        self.stealth_check.toggled.connect(self._on_change)
        self.remember_check.toggled.connect(self._on_change)
        self.insecure_ssl_check.toggled.connect(self._on_change)
        self.update_check.toggled.connect(self._on_change)

    def _update_panel_label(self, v):
        if 0 < v < 280:
            v = 280
            self.panel_slider.blockSignals(True)
            self.panel_slider.setValue(v)
            self.panel_slider.blockSignals(False)
        if v <= 0:
            self.panel_label.setText("自动")
        else:
            self.panel_label.setText("%d px" % v)

    def current_source_key(self):
        idx = self._source_btn_group.checkedId()
        return self._source_keys_by_id.get(idx, "bqg9")

    def _on_source_toggled(self, checked):
        if not checked:
            return
        if not self._loading and self._probe is not None:
            self.stop_probe()
        source = get_source(self.current_source_key())
        self._source_note.setText(getattr(source, "note", ""))
        self.test_label.setText("")
        if not self._loading:
            self.changed.emit()

    def test_source(self):
        if self._probe is not None and self._probe.isRunning():
            return
        if self._probe_all is not None and self._probe_all.isRunning():
            return
        self._probe_key = self.current_source_key()
        self.test_btn.setEnabled(False)
        self.test_label.setText("测试中…")
        self.test_label.setStyleSheet("")
        self._probe = SourceProbeThread(get_source(self._probe_key), self)
        self._probe.done.connect(self._on_probe_done)
        self._probe.start()

    def _on_probe_done(self, message, ok):
        self.test_btn.setEnabled(True)
        self.test_label.setText(message)
        self.test_label.setStyleSheet("" if ok else "color:#e5534b;")
        save_source_health_item(self._probe_key, ok, message)
        self.refresh_source_health()
        self._probe = None

    def open_source_config(self):
        """打开 sources.json（首次会自动生成内置模板）供用户改域名/镜像域名。"""
        path = save_source_config_template()
        if not os.path.isfile(path):
            QMessageBox.warning(self, "书源配置", "无法创建配置文件：\n%s" % path)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def test_all_sources(self):
        if self._probe_all is not None and self._probe_all.isRunning():
            return
        if self._probe is not None and self._probe.isRunning():
            return
        self.test_btn.setEnabled(False)
        self.test_all_btn.setEnabled(False)
        self.test_label.setStyleSheet("")
        self.test_label.setText("正在检测全部书源（0/%d）…" % len(enabled_sources()))
        thread = SourceProbeAllThread(self)
        thread.progress.connect(self._on_probe_all_progress)
        thread.one.connect(self._on_probe_all_one)
        thread.done.connect(self._on_probe_all_done)
        self._probe_all = thread
        thread.start()

    def _on_probe_all_progress(self, key, done, total):
        src = get_source(key)
        self.test_label.setText("正在检测 %s（%d/%d）…"
                                % (src.name, done + 1, total))

    def _on_probe_all_one(self, key, ok, message):
        save_source_health_item(key, ok, message)
        self.refresh_source_health()
        self._apply_source_row_compact()  # 镜像域名可能已切换，刷新显示地址

    def _on_probe_all_done(self):
        self.test_btn.setEnabled(True)
        self.test_all_btn.setEnabled(True)
        self._probe_all = None
        data = load_source_health()
        keys = [k for k in BOOK_SOURCES if getattr(get_source(k), "enabled", True)]
        ok_n = sum(1 for k in keys
                   if isinstance(data.get(k), dict) and data[k].get("ok"))
        self.test_label.setText(
            "检测完成：%d/%d 个书源可用（鼠标停在右侧状态上看详情）"
            % (ok_n, len(keys)))

    def refresh_source_health(self):
        data = load_source_health()
        for key, label in self._source_health_labels.items():
            if not getattr(BOOK_SOURCES.get(key), "enabled", True):
                label.setText("已停用")
                label.setStyleSheet("color:#999999; font-size:11px;")
                label.setToolTip("已在 sources.json 里设为 enabled: false")
                continue
            item = data.get(key)
            if not isinstance(item, dict):
                label.setText("")
                label.setToolTip("还没检测过；点下方“检测全部书源”")
                label.setStyleSheet("")
                continue
            ok = bool(item.get("ok"))
            narrow = bool(getattr(self, "_narrow_form", False))
            label.setText(("✔" if ok else "✘") if narrow
                          else ("✔ 可用" if ok else "✘ 不可用"))
            label.setStyleSheet(
                "color:#2da44e; font-size:11px;" if ok
                else "color:#e5534b; font-size:11px;")
            try:
                ts = time.strftime("%m-%d %H:%M",
                                   time.localtime(int(item.get("time", 0))))
            except Exception:
                ts = ""
            label.setToolTip("%s 检测：%s" % (ts, item.get("msg", "")))

    def stop_probe(self):
        """设置页被关闭/程序退出时收尾探测线程，避免销毁运行中的 QThread。"""
        for attr in ("_probe", "_probe_all"):
            t = getattr(self, attr, None)
            setattr(self, attr, None)
            if t is None:
                continue
            try:
                t.cancel()
            except Exception:
                pass
            _orphan_qthread(t, 1200)
        self.test_btn.setEnabled(True)
        self.test_all_btn.setEnabled(True)

    def _apply_window_size(self):
        self.window_size_changed.emit(self.win_w_spin.value(), self.win_h_spin.value())

    def set_window_size(self, w, h):
        self.win_w_spin.blockSignals(True)
        self.win_h_spin.blockSignals(True)
        self.win_w_spin.setValue(max(MIN_W, min(2560, w)))
        self.win_h_spin.setValue(max(MIN_H, min(1600, h)))
        self.win_w_spin.blockSignals(False)
        self.win_h_spin.blockSignals(False)

    def _on_change(self, *args):
        if not self._loading:
            self.changed.emit()

    def values(self):
        return {
            "font_family": self.font_combo.currentFont().family(),
            "font_size": self.size_spin.value(),
            "line_height": round(self.line_spin.value(), 2),
            "para_spacing": self.para_spin.value(),
            "indent": self.indent_spin.value(),
            "margin": self.margin_spin.value(),
            "theme": self.theme_combo.currentData(),
            "text_brightness": self.brightness_slider.value(),
            "bg_purity": self.purity_slider.value(),
            "panel_width": self.panel_slider.value(),
            "book_source": self.current_source_key(),
            "file_encoding": self.encoding_combo.currentData(),
            "stealth_hide": bool(self.stealth_check.isChecked()),
            "insecure_ssl": bool(self.insecure_ssl_check.isChecked()),
            "remember_last_book": bool(self.remember_check.isChecked()),
            "check_update": bool(self.update_check.isChecked()),
        }

    def set_values(self, cfg):
        self._loading = True
        self.font_combo.setCurrentFont(QFont(cfg.get("font_family") or default_font_family()))
        self.size_spin.setValue(int(cfg["font_size"]))
        self.line_spin.setValue(float(cfg["line_height"]))
        self.para_spin.setValue(int(cfg["para_spacing"]))
        self.indent_spin.setValue(int(cfg["indent"]))
        self.margin_spin.setValue(int(cfg["margin"]))
        idx = self.theme_combo.findData(cfg["theme"])
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)

        enc_idx = self.encoding_combo.findData(cfg.get("file_encoding", ""))
        self.encoding_combo.setCurrentIndex(enc_idx if enc_idx >= 0 else 0)

        key = cfg.get("book_source", "bqg9")
        if key not in self._source_radios:
            key = "bqg9"
        self._source_radios[key].setChecked(True)
        self._on_source_toggled(True)

        b = int(cfg.get("text_brightness", 50))
        b = max(0, min(100, b))
        self.brightness_slider.setValue(b)
        self.brightness_label.setText("%d%%" % b)

        p = int(cfg.get("bg_purity", 0))
        p = max(0, min(100, p))
        self.purity_slider.setValue(p)
        self.purity_label.setText("%d%%" % p)

        pw = int(cfg.get("panel_width", 0))
        pw = max(0, min(620, pw))
        self.panel_slider.setValue(pw)
        self._update_panel_label(pw)
        self.stealth_check.setChecked(bool(cfg.get("stealth_hide", False)))
        self.insecure_ssl_check.setChecked(bool(cfg.get("insecure_ssl", False)))
        self.remember_check.setChecked(bool(cfg.get("remember_last_book", True)))
        self.update_check.setChecked(bool(cfg.get("check_update", True)))
        self._loading = False

    def reset(self):
        self.set_values(DEFAULTS)
        self.changed.emit()

    def _available_width(self):
        """侧栏可用宽度：滚动区 viewport 的宽度（自身宽度受最小尺寸提示撑大）。"""
        parent = self.parentWidget()
        try:
            if parent is not None:
                return parent.width()
        except Exception:
            pass
        return self.width()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_responsive_form()

    def showEvent(self, e):
        super().showEvent(e)
        parent = self.parentWidget()
        if parent is not None and not getattr(self, "_filter_installed", False):
            parent.installEventFilter(self)
            self._filter_installed = True
        self._apply_responsive_form()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self._apply_responsive_form()
        return super().eventFilter(obj, event)

    def _apply_responsive_form(self):
        """侧栏较窄时把“标签+控件”改为上下排，避免整列被裁掉。"""
        narrow = self._available_width() < 340
        if getattr(self, "_narrow_form", None) == narrow:
            return
        self._narrow_form = narrow
        if narrow:
            self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
            self.form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.form.setSpacing(4)
            self.form.setVerticalSpacing(6)
        else:
            self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
            self.form.setLabelAlignment(Qt.AlignRight)
            self.form.setSpacing(10)
        # 窗口大小行的两个 SpinBox 允许收缩（否则一行最少要 350px）
        for w in (self.win_w_spin, self.win_h_spin):
            w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        # 书源操作按钮在窄侧栏里换成短文字并允许收缩，避免撑出横向滚动条
        self.test_btn.setText("测当前" if narrow else "测试当前书源")
        self.test_all_btn.setText("测全部" if narrow else "检测全部书源")
        self.source_cfg_btn.setText("配置" if narrow else "书源配置")
        self.about_btn.setText("关于" if narrow else "关于 / 版本")
        for btn in (self.test_btn, self.test_all_btn, self.source_cfg_btn,
                    self.reset_btn, self.update_btn, self.about_btn):
            if narrow:
                btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                btn.setMinimumWidth(52)
            else:
                btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
                btn.setMinimumWidth(0)
        # 书源行只显示名称+域名（完整地址放在悬停提示里），避免被长网址撑宽
        self._apply_source_row_compact()
        self.refresh_source_health()
        self.updateGeometry()

    def _apply_source_row_compact(self):
        """书源行名称去掉“（内置）”、网址只留域名并截短（完整地址放悬停提示）。"""
        for key, label in self._source_name_labels.items():
            src = BOOK_SOURCES.get(key)
            if src is not None:
                label.setText(src.name.replace("（内置）", ""))
        for key, label in self._source_url_labels.items():
            src = BOOK_SOURCES.get(key)
            if src is None:
                continue
            full = getattr(src, "home", "")
            host = urllib.parse.urlsplit(full).netloc or full
            fm = label.fontMetrics()
            try:
                short = fm.elidedText(host, Qt.ElideMiddle, 118)
            except Exception:
                short = host[:20]
            label.setText(short)
            label.setToolTip(full)


class ShelfListWidget(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ShelfList")
        self.setViewMode(QListView.IconMode)
        self.setIconSize(QSize(72, 100))
        self.setGridSize(QSize(140, 190))
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setSpacing(4)
        self.setWordWrap(True)

        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setDragEnabled(False)
        self.setAcceptDrops(False)
        self.setDropIndicatorShown(False)

        self._press_pos = None
        self._source_row = -1
        self._drag_active = False
        self._drop_row = -1

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
            item = self.itemAt(self._press_pos)
            self._source_row = self.row(item) if item is not None else -1
            self._drag_active = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (not (event.buttons() & Qt.LeftButton)
                or self._press_pos is None
                or self._source_row < 0):
            super().mouseMoveEvent(event)
            return

        delta = (event.position().toPoint() - self._press_pos).manhattanLength()
        if not self._drag_active and delta < QApplication.startDragDistance():
            super().mouseMoveEvent(event)
            return

        self._drag_active = True
        self._drop_row = self._compute_drop_row(event.position().toPoint())
        self.viewport().setCursor(Qt.ClosedHandCursor)
        self.viewport().update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag_active:
            self._apply_move(self._source_row, self._drop_row)
            self._reset_drag_state()
            event.accept()
            return
        self._press_pos = None
        self._source_row = -1
        super().mouseReleaseEvent(event)

    def _reset_drag_state(self):
        self._press_pos = None
        self._source_row = -1
        self._drag_active = False
        self._drop_row = -1
        self.viewport().unsetCursor()
        self.viewport().update()

    def _apply_move(self, source_row, target_row):
        if source_row < 0 or target_row < 0:
            return
        count = self.count()
        if source_row >= count:
            return
        target_row = max(0, min(target_row, count))
        if source_row < target_row:
            target_row -= 1
        if source_row == target_row:
            return
        item = self.takeItem(source_row)
        if item is not None:
            self.insertItem(target_row, item)
            self.setCurrentRow(target_row)
            self._save_order()

    def _compute_drop_row(self, pos):
        count = self.count()
        if count == 0:
            return 0
        index = self.indexAt(pos)
        if index.isValid():
            target_row = index.row()
            rect = self.visualRect(index)
            if pos.x() > rect.center().x():
                target_row += 1
            return target_row
        best_row = count
        best_dist = float("inf")
        for i in range(count):
            r = self.visualRect(self.model().index(i, 0))
            if not r.isValid():
                continue
            c = r.center()
            d = (c.x() - pos.x()) ** 2 + (c.y() - pos.y()) ** 2
            if d < best_dist:
                best_dist = d
                best_row = i + 1
        return best_row

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_row < 0:
            return
        count = self.count()
        if count == 0:
            return

        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#3b82f6"), 3)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)

        spacing = self.spacing()
        if self._drop_row < count:
            anchor_rect = self.visualRect(self.model().index(self._drop_row, 0))
            x = anchor_rect.left() - max(2, spacing // 2)
        else:
            anchor_rect = self.visualRect(self.model().index(count - 1, 0))
            x = anchor_rect.right() + max(2, spacing // 2)

        if anchor_rect.isValid():
            y1 = anchor_rect.top() + 4
            y2 = anchor_rect.bottom() - 4
            painter.drawLine(x, y1, x, y2)

            painter.setBrush(QColor("#3b82f6"))
            painter.setPen(Qt.NoPen)
            triangle = [
                QPoint(int(x), int(y1) - 4),
                QPoint(int(x - 5), int(y1) - 10),
                QPoint(int(x + 5), int(y1) - 10),
            ]
            painter.drawPolygon(triangle)
        painter.end()

    def _save_order(self):
        order = []
        for i in range(self.count()):
            order.append(self.item(i).data(Qt.UserRole))
        SETTINGS.setValue("shelf/order", json.dumps(order, ensure_ascii=False))


# ---------------- 网络搜书：搜索 / 下载线程与对话框 ----------------

class SearchThread(QThread):
    """在后台执行一次网络搜索，避免搜索时整窗卡住。"""

    done = Signal(bool, object, str)

    def __init__(self, source, keyword, page=1, parent=None):
        super().__init__(parent)
        self.source = source
        self.keyword = keyword
        self.page = page

    def run(self):
        try:
            result = self.source.search(self.keyword, self.page)
            self.done.emit(True, result, "")
        except Exception as e:
            self.done.emit(False, None, str(e))


AGGREGATE_SEARCH_TIMEOUT = 25  # 聚合搜索：等最慢书源的上限（秒），超时按失败处理
AGGREGATE_KEY = "__all__"  # 书源下拉框里“全部书源（聚合）”的取值


class SearchAllThread(QThread):
    """聚合搜索：并发查所有可用书源，慢慢返回，逐个回报结果和耗时。"""

    one = Signal(str, bool, object, str, float)  # key / 成功 / SearchPage / 错误 / 耗时
    done = Signal()

    def __init__(self, keyword, sources=None, parent=None):
        super().__init__(parent)
        self.keyword = keyword
        self.sources = list(sources) if sources is not None else enabled_sources()
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def _run_one(self, src):
        start = time.time()
        try:
            page = src.search(self.keyword, 1)
            return src.key, True, page, "", time.time() - start
        except Exception as e:
            return src.key, False, None, str(e), time.time() - start

    def run(self):
        if not self.sources:
            if not self._cancel:
                self.done.emit()
            return
        pending = [s.key for s in self.sources]
        pool = ThreadPoolExecutor(max_workers=min(6, len(self.sources)))
        try:
            futures = [pool.submit(self._run_one, s) for s in self.sources]
            deadline = time.time() + AGGREGATE_SEARCH_TIMEOUT
            iterator = as_completed(futures, timeout=max(0.1, deadline - time.time()))
            try:
                for fut in iterator:
                    if self._cancel:
                        break
                    try:
                        key, ok, page, msg, elapsed = fut.result()
                    except Exception:
                        continue
                    if key in pending:
                        pending.remove(key)
                    self.one.emit(key, ok, page, msg, elapsed)
            except Exception:
                pass  # as_completed 整体超时：剩下没回来的按超时处理
        finally:
            pool.shutdown(wait=False)
        if self._cancel:
            return
        for key in pending:
            self.one.emit(key, False, None,
                          "超时（>%d 秒）" % AGGREGATE_SEARCH_TIMEOUT,
                          float(AGGREGATE_SEARCH_TIMEOUT))
        self.done.emit()


class SourceProbeThread(QThread):
    """设置页的书源连通性测试：真跑一次搜索，验证抓取与解析都通。"""

    done = Signal(str, bool)

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.source = source
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            if self._cancel:
                return
            page = self.source.search(getattr(self.source, "probe_keyword", "斗破苍穹"), 1)
            if self._cancel:
                return
            if page.hits:
                self.done.emit("连接正常，返回 %d 条结果" % len(page.hits), True)
            else:
                self.done.emit("能连上，但没有搜到结果（可能站点无此书或正在限流）", True)
        except Exception as e:
            if not self._cancel:
                self.done.emit("连接失败：%s" % e, False)


class UpdateCheckThread(QThread):
    """后台查 GitHub 最新 Release，避免检查更新时卡住界面。"""

    done = Signal(bool, object, str)  # 成功 / 更新信息(可为 None) / 错误

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            info = check_for_update()
        except Exception as e:
            if not self._cancel:
                self.done.emit(False, None, str(e))
            return
        if not self._cancel:
            self.done.emit(True, info, "")


def load_source_health():
    """读取各书源上次检测结果：{key: {ok, msg, time}}。"""
    try:
        raw = json.loads(SETTINGS.value("source_health", "{}"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_source_health_item(key, ok, message):
    data = load_source_health()
    data[key] = {"ok": bool(ok), "msg": str(message or "")[:160],
                 "time": int(time.time())}
    try:
        SETTINGS.setValue("source_health", json.dumps(data, ensure_ascii=False))
    except Exception:
        pass
    return data


class SourceProbeAllThread(QThread):
    """设置页“检测全部书源”：逐个试搜一次并回报状态。"""

    progress = Signal(str, int, int)
    one = Signal(str, bool, str)
    done = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.keys = [k for k, s in BOOK_SOURCES.items()
                     if getattr(s, "enabled", True)]
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        total = len(self.keys)
        for i, key in enumerate(self.keys):
            if self._cancel:
                return
            self.progress.emit(key, i, total)
            src = get_source(key)
            ok, msg = False, ""
            try:
                page = src.search(getattr(src, "probe_keyword", "斗破苍穹"), 1)
                if page.hits:
                    ok, msg = True, "正常，返回 %d 条结果" % len(page.hits)
                else:
                    ok, msg = True, "能连上，但没有搜到结果（可能限流或站点无此书）"
            except Exception as e:
                ok, msg = False, "失败：%s" % str(e)[:140]
            if self._cancel:
                return
            self.one.emit(key, ok, msg)
        if not self._cancel:
            self.done.emit()


class DownloadThread(QThread):
    """按目录顺序抓取整本书，边下边写临时文件，成功后原子替换。

    断点续传：每写完一章就把 next_index 和文件 offset 写进 .resume.json；
    取消/关闭/失败时保留 .part 与清单，下次从下一章继续。
    """

    progress = Signal(int, int, str)
    done = Signal(bool, str)

    def __init__(self, source, book_url, title, file_path, limit=0, parent=None,
                 author=""):
        super().__init__(parent)
        self.source = source
        self.book_url = book_url
        self.title = title
        self.file_path = file_path
        self.limit = limit
        self.author = author  # 目录页取不到作者时，用搜索结果里的作者兜底
        self._stop = False
        self.failed_chapters = []

    def cancel(self):
        self._stop = True

    def _write_resume(self, path, payload):
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception:
            pass

    def run(self):
        tmp_path = self.file_path + ".part"
        resume_path = self.file_path + ".resume.json"
        executor = None
        next_index = 0
        total = 0
        meta = None
        try:
            self.progress.emit(0, 0, "正在解析目录…")
            meta, chapters = self.source.toc(self.book_url)
            if self.limit and self.limit > 0:
                chapters = chapters[:self.limit]
            total = len(chapters)
            if total <= 0:
                raise SourceError("目录为空，无法下载")

            book_title = meta.title or self.title or "未命名"
            start_index = 0
            offset = 0
            resume = None
            if os.path.isfile(resume_path) and os.path.isfile(tmp_path):
                try:
                    with open(resume_path, encoding="utf-8") as rf:
                        old_resume = json.load(rf)
                    if (isinstance(old_resume, dict)
                            and old_resume.get("book_url") == self.book_url
                            and int(old_resume.get("limit", 0)) == int(self.limit)
                            and int(old_resume.get("total", 0)) == total):
                        ni = int(old_resume.get("next_index", 0))
                        off = int(old_resume.get("offset", 0))
                        if 0 <= ni <= total and off > 0:
                            start_index = ni
                            offset = off
                            resume = old_resume
                except Exception:
                    resume = None

            if resume is None:
                # 没有可用的续传清单：从文件头开始，旧 .part 被覆盖
                effective_offset = 0
                mode = "w"
            else:
                file_size = os.path.getsize(tmp_path)
                if offset <= 0 or offset > file_size:
                    # 清单和 .part 对不上：按新文件处理，重写文件头
                    resume = None
                    start_index = 0
                    offset = 0
                    mode = "w"
                    effective_offset = 0
                else:
                    mode = "r+"
                    effective_offset = offset

            downloaded_now = 0
            with open(tmp_path, mode, encoding="utf-8") as f:
                if resume is None:
                    f.seek(0)
                    f.write("《%s》\n" % book_title)
                    if meta.author or self.author:
                        f.write("作者：%s\n" % (meta.author or self.author))
                    f.write("来源：%s\n" % self.source.name)
                    if meta.status:
                        f.write("状态：%s\n" % meta.status)
                    if meta.update:
                        f.write("更新：%s\n" % meta.update)
                    f.write("地址：%s\n" % self.book_url)
                    f.write("章节：%d\n\n" % total)
                    offset = f.tell()
                    self._write_resume(resume_path, {
                        "book_url": self.book_url, "limit": int(self.limit),
                        "total": total, "next_index": 0, "offset": offset,
                        "title": book_title,
                        "source_key": getattr(self.source, "key", ""),
                        "source_name": getattr(self.source, "name", ""),
                    })
                else:
                    f.seek(max(0, offset))
                    f.truncate()

                workers = max(1, min(8, int(getattr(self.source, "concurrency", 4))))
                window = workers * 2
                executor = ThreadPoolExecutor(max_workers=workers,
                                              thread_name_prefix="novel-dl")
                futures = {}

                def submit(idx):
                    if idx < total and idx not in futures:
                        futures[idx] = executor.submit(
                            self.source.chapter_text, chapters[idx].url)

                for idx in range(start_index, min(total, start_index + window)):
                    submit(idx)

                next_index = start_index
                while next_index < total:
                    if self._stop:
                        break
                    fut = futures.pop(next_index, None)
                    if fut is None:
                        fut = executor.submit(
                            self.source.chapter_text, chapters[next_index].url)
                    while not fut.done():
                        if self._stop:
                            break
                        time.sleep(0.1)
                    if self._stop:
                        break
                    try:
                        text = fut.result()
                    except Exception as e:
                        self.failed_chapters.append(
                            (next_index + 1, chapters[next_index].title, str(e)))
                        break

                    chapter = chapters[next_index]
                    f.write("%s\n\n%s\n\n" % (chapter.title, text))
                    f.flush()
                    next_index += 1
                    downloaded_now += 1
                    offset = f.tell()
                    self._write_resume(resume_path, {
                        "book_url": self.book_url, "limit": int(self.limit),
                        "total": total, "next_index": next_index,
                        "offset": offset, "title": book_title,
                        "source_key": getattr(self.source, "key", ""),
                        "source_name": getattr(self.source, "name", ""),
                    })
                    self.progress.emit(next_index, total, chapter.title)
                    submit(next_index + window - 1)

            if self._stop:
                self.done.emit(False, "已取消下载，已保留 %d/%d 章；下次继续" %
                               (next_index, total))
                return
            if self.failed_chapters:
                first = self.failed_chapters[0]
                self.done.emit(
                    False,
                    "第 %d 章《%s》下载失败：%s\n已保留断点，可直接重试这一章"
                    % (first[0], first[1], first[2]))
                return
            if next_index < total:
                self.done.emit(False, "下载未完成：%d/%d 章" % (next_index, total))
                return

            if resume is not None and effective_offset <= 0:
                raise SourceError("续传文件损坏，请重试")

            os.replace(tmp_path, self.file_path)
            try:
                os.remove(resume_path)
            except OSError:
                pass
            save_book_meta(
                self.file_path, title=book_title,
                author=meta.author or self.author,
                intro=getattr(meta, "intro", ""), status=meta.status,
                source_name=self.source.name, book_url=self.book_url)
            if start_index > 0:
                summary = "完成：共 %d 章（本次续传 %d 章）" % (total, downloaded_now)
            else:
                summary = "完成：%d 章" % total
            self.done.emit(True, summary + "\n" + self.file_path)
        except Exception as e:
            # 已写入的章节和 resume 清单保留，避免网络/磁盘异常后从头再来
            self.done.emit(False, str(e))
        finally:
            if executor is not None:
                try:
                    executor.shutdown(wait=False, cancel_futures=True)
                except TypeError:
                    executor.shutdown(wait=False)

    @staticmethod
    def _safe_remove(path):
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


class BookInfoEnrichThread(QThread):
    """整本型书源搜索结果补抓：并发读取书籍页，回填 TXT 大小和状态。"""

    hit_done = Signal(int, str, str)  # 行号 / 大小 / 状态

    def __init__(self, source, hits, parent=None):
        super().__init__(parent)
        self.source = source
        self.hits = hits
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def _one(self, index, hit):
        if self._cancel.is_set():
            return None
        try:
            info = self.source.book_info(hit.url)
        except Exception:
            return None
        status = info.status or ""
        if info.proof and info.proof not in status:
            status = (status + " · " + info.proof).strip(" ·")
        return index, info.size_text or "", status

    def run(self):
        if not self.hits:
            return
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self._one, i, h)
                       for i, h in enumerate(self.hits)]
            for f in as_completed(futures):
                if self._cancel.is_set():
                    break
                try:
                    row = f.result()
                except Exception:
                    row = None
                if row:
                    self.hit_done.emit(*row)


class FileDownloadThread(QThread):
    """整本文件型书源（如知轩藏书）：读书籍页 → 流式下载 TXT，支持断点续传。"""

    progress = Signal(int, int, str)  # 已下载字节 / 总字节 / 书名
    done = Signal(bool, str)

    def __init__(self, source, book_url, title, file_path, parent=None):
        super().__init__(parent)
        self.source = source
        self.book_url = book_url
        self.title = title
        self.file_path = file_path
        self._stop = False

    def cancel(self):
        self._stop = True

    def run(self):
        try:
            self.progress.emit(0, 0, "正在读取书籍信息…")
            info = self.source.book_info(self.book_url)
            self.title = info.title or self.title
            write_download_meta(
                self.file_path,
                kind="file",
                title=self.title,
                book_url=info.book_url or self.book_url,
                source_key=getattr(self.source, "key", ""),
                source_name=getattr(self.source, "name", ""),
                resumable=bool(getattr(self.source, "resumable", True)),
            )

            def report(downloaded, total):
                self.progress.emit(downloaded, total, self.title)

            self.source.download_file(
                info.file_url, self.file_path,
                report=report, cancelled=lambda: self._stop)
            save_book_meta(
                self.file_path, title=info.title, author=info.author,
                intro=info.intro, status=info.status, proof=info.proof,
                size_text=info.size_text, words=info.words,
                category=info.category, source_name=info.source_name,
                book_url=info.book_url)

            size = os.path.getsize(self.file_path) if os.path.exists(self.file_path) else 0
            if size <= 0:
                raise SourceError("下载完成但文件为空（站点可能返回了错误页），请重试或换源")
            remove_download_meta(self.file_path)
            self.done.emit(True, "完成：%s（%.2f MB）\n%s"
                           % (self.title, size / 1048576.0, self.file_path))
        except Exception as e:
            if self._stop:
                if getattr(self.source, "resumable", True):
                    self.done.emit(False, "已取消下载（.part 断点保留，下次点下载可续传）")
                else:
                    self.done.emit(False, "已取消下载（该源不支持断点，下次会重新下载）")
            else:
                self.done.emit(False, str(e))


def download_meta_path(dest):
    return dest + ".download.json"


def write_download_meta(dest, **fields):
    """记录整本下载的目标路径/书名/来源，供“未完成下载”恢复。"""
    try:
        data = dict(fields)
        data["path"] = dest
        data["updated"] = time.time()
        path = download_meta_path(dest)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def remove_download_meta(dest):
    try:
        os.remove(download_meta_path(dest))
    except OSError:
        pass


def _download_tag(dest):
    return hashlib.md5(dest.encode("utf-8", "ignore")).hexdigest()[:12]


def _file_partial_paths(dest):
    """整本下载的临时文件：dest.part 和 .zxcs_<hash>.*（分块/探针/头文件）。"""
    paths = []
    part = dest + ".part"
    if os.path.isfile(part):
        paths.append(part)
    base = os.path.dirname(dest) or "."
    prefix = ".zxcs_%s" % _download_tag(dest)
    try:
        for name in os.listdir(base):
            if name.startswith(prefix):
                p = os.path.join(base, name)
                if os.path.isfile(p):
                    paths.append(p)
    except OSError:
        pass
    return paths


def source_key_for_url(url):
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    if not host:
        return ""
    for key, src in BOOK_SOURCES.items():
        urls = [getattr(src, "home", ""),
                getattr(src, "mobile", ""),
                getattr(src, "alt_home", "")]
        urls.extend(getattr(src, "alt_homes", ()) or ())
        urls.extend(getattr(src, "mirror_homes", ()) or ())
        for u in urls:
            if not u:
                continue
            try:
                shost = (urllib.parse.urlparse(u).hostname or "").lower()
            except Exception:
                continue
            if shost and (host == shost or host.endswith("." + shost)):
                return key
    return ""


def _read_json_file(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def scan_incomplete_downloads(folder):
    """扫描书架目录，返回可在“未完成下载”里恢复/删除的任务。"""
    items = []
    if not folder or not os.path.isdir(folder):
        return items
    try:
        names = os.listdir(folder)
    except OSError:
        return items

    known_parts = set()
    known_tags = set()

    def norm(path):
        return os.path.normcase(os.path.abspath(path))

    # 1) 逐章下载：resume.json + .part
    for name in names:
        if not name.endswith(".resume.json"):
            continue
        dest = os.path.join(folder, name[:-len(".resume.json")])
        part = dest + ".part"
        if not os.path.isfile(part):
            continue
        resume = os.path.join(folder, name)
        data = _read_json_file(resume)
        book_url = str(data.get("book_url") or "")
        title = str(data.get("title") or "").strip() or os.path.basename(dest)
        source_key = str(data.get("source_key") or "") or source_key_for_url(book_url)
        paths = [part, resume]
        try:
            mtime = max(os.path.getmtime(p) for p in paths)
        except OSError:
            mtime = time.time()
        items.append({
            "kind": "chapters",
            "title": title,
            "source_key": source_key,
            "book_url": book_url,
            "limit": int(data.get("limit", 0) or 0),
            "total": int(data.get("total", 0) or 0),
            "next_index": int(data.get("next_index", 0) or 0),
            "dest": dest,
            "folder": folder,
            "paths": paths,
            "size": sum(os.path.getsize(p) for p in paths if os.path.isfile(p)),
            "mtime": mtime,
        })
        known_parts.add(norm(part))

    # 2) 整本下载：.download.json + 临时分块
    for name in names:
        if not name.endswith(".download.json"):
            continue
        dest = os.path.join(folder, name[:-len(".download.json")])
        meta = os.path.join(folder, name)
        if os.path.isfile(dest) and os.path.getsize(dest) > 0:
            continue  # 已完成，只是元数据没清掉
        data = _read_json_file(meta)
        paths = _file_partial_paths(dest)
        if not paths:
            continue
        paths.append(meta)
        source_key = str(data.get("source_key") or "") or source_key_for_url(
            str(data.get("book_url") or ""))
        title = str(data.get("title") or "").strip() or os.path.basename(dest)
        try:
            mtime = max(os.path.getmtime(p) for p in paths)
        except OSError:
            mtime = time.time()
        tag = _download_tag(dest)
        known_tags.add(tag)
        for p in paths:
            known_parts.add(norm(p))
        items.append({
            "kind": "file",
            "title": title,
            "source_key": source_key,
            "book_url": str(data.get("book_url") or ""),
            "dest": dest,
            "folder": folder,
            "paths": paths,
            "size": sum(os.path.getsize(p) for p in paths if os.path.isfile(p)),
            "mtime": mtime,
            "resumable": bool(data.get("resumable", True)),
        })

    # 3) 旧版 .zxcs_<hash>.*：没有 download.json，不能可靠恢复，但可删除
    groups = {}
    for name in names:
        m = re.match(r"^\.zxcs_([0-9a-f]{12})\.(?:part|probe|hdr|c\d+)$", name)
        if not m:
            continue
        tag = m.group(1)
        if tag in known_tags:
            continue
        p = os.path.join(folder, name)
        if os.path.isfile(p):
            groups.setdefault(tag, []).append(p)
            known_parts.add(norm(p))
    for tag, paths in groups.items():
        try:
            mtime = max(os.path.getmtime(p) for p in paths)
        except OSError:
            mtime = time.time()
        items.append({
            "kind": "unknown",
            "title": "未知断点（旧版）",
            "source_key": "",
            "book_url": "",
            "dest": "",
            "folder": folder,
            "paths": paths,
            "size": sum(os.path.getsize(p) for p in paths if os.path.isfile(p)),
            "mtime": mtime,
        })

    # 4) 没有 resume/download 元数据的 .part
    for name in names:
        if not name.endswith(".part"):
            continue
        p = os.path.join(folder, name)
        if not os.path.isfile(p) or norm(p) in known_parts:
            continue
        if name.startswith(".zxcs_"):
            continue
        try:
            mtime = os.path.getmtime(p)
        except OSError:
            mtime = time.time()
        items.append({
            "kind": "unknown",
            "title": name[:-5] or "未知断点",
            "source_key": "",
            "book_url": "",
            "dest": "",
            "folder": folder,
            "paths": [p],
            "size": os.path.getsize(p),
            "mtime": mtime,
        })

    items.sort(key=lambda item: item.get("mtime", 0), reverse=True)
    return items


def remove_incomplete_download(item):
    """删除未完成任务的临时文件，不碰最终 .txt / .epub。"""
    removed = 0
    for path in item.get("paths") or []:
        try:
            if os.path.isfile(path):
                os.remove(path)
                removed += 1
        except OSError:
            pass
    return removed


class OnlineSearchDialog(QDialog):
    """网络搜书：选书源 → 搜索（可翻页）→ 下载整本并入库到书架文件夹。"""

    def __init__(self, parent, source_key):
        super().__init__(parent)
        self.setObjectName("NetSearchDialog")
        self.setWindowTitle("网络搜书")
        self.setMinimumSize(680, 590)
        # 标题栏也给出原生最小化按钮
        self.setWindowFlag(Qt.WindowMinimizeButtonHint, True)

        self.page = 1
        self.total_pages = 1
        self.hits = []
        self.search_thread = None
        self.search_all_thread = None
        self._agg_results = {}  # key -> (ok, SearchPage|None, msg, elapsed)
        self.download_thread = None
        self._download_path = ""
        self._pending_notices = []
        self._direct_mode = False
        self._owner_window = None
        self.enrich_threads = []
        self._enrich_seq = 0
        self._search_started = 0.0
        self.download_queue = []
        self.active_job = None
        self.failed_jobs = []
        self.incomplete_items = []
        self._incomplete_active = set()
        self.shelf_rescan_timer = QTimer(self)
        self.shelf_rescan_timer.setSingleShot(True)
        self.shelf_rescan_timer.setInterval(900)
        self.shelf_rescan_timer.timeout.connect(self._rescan_shelf)
        self.search_timer = QTimer(self)
        self.search_timer.setInterval(1000)
        self.search_timer.timeout.connect(self._tick_search)

        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        # 书源 + 关键词
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("书源"))
        self.source_combo = QComboBox()
        self.source_combo.addItem("全部书源（聚合）", AGGREGATE_KEY)
        self.source_combo.setItemData(
            0, "同时搜索所有可用书源，结果按书名+作者合并去重", Qt.ToolTipRole)
        self.source_combo.setToolTip("可选“全部书源（聚合）”一次搜完所有站点")
        for key, source in BOOK_SOURCES.items():
            if getattr(source, "enabled", True):
                self.source_combo.addItem(source.name, key)
        idx = self.source_combo.findData(source_key)
        if idx < 0:
            idx = 0
        self.source_combo.setCurrentIndex(idx)
        self.source_combo.setMinimumWidth(150)
        row.addWidget(self.source_combo)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText("输入书名或作者，回车搜索")
        row.addWidget(self.edit, 1)

        self.search_btn = QPushButton("搜索")
        row.addWidget(self.search_btn)
        lay.addLayout(row)

        # 翻页
        page_row = QHBoxLayout()
        page_row.setSpacing(6)
        self.prev_btn = QPushButton("上一页")
        self.next_btn = QPushButton("下一页")
        self.page_label = QLabel("第 1 / 1 页")
        self.page_label.setObjectName("NetPageLabel")
        self.status_label = QLabel("")
        self.status_label.setObjectName("NetStatus")
        # 状态文字可能很长（聚合搜索的书源明细），允许被压缩，详情看悬停提示
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status_label.setMinimumWidth(60)
        page_row.addWidget(self.prev_btn)
        page_row.addWidget(self.next_btn)
        page_row.addWidget(self.page_label)
        page_row.addWidget(self.status_label, 1)
        lay.addLayout(page_row)

        self.list = QListWidget()
        self.list.setObjectName("NetResultList")
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        lay.addWidget(self.list, 1)

        # 下载选项
        dl_row = QHBoxLayout()
        dl_row.setSpacing(6)
        dl_row.addWidget(QLabel("下载上限"))
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 5000)
        self.limit_spin.setValue(0)
        self.limit_spin.setSpecialValueText("全部")
        self.limit_spin.setSuffix(" 章")
        self.limit_spin.setToolTip("0 表示下载全部章节；可先下 20 章试读")
        dl_row.addWidget(self.limit_spin)
        self.download_btn = QPushButton("下载选中小说并加入书架")
        self.download_btn.setToolTip("可多选；已经有一本在下载时会自动加入队列")
        self.download_btn.setEnabled(False)
        dl_row.addWidget(self.download_btn, 1)
        lay.addLayout(dl_row)

        # 进度
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setTextVisible(True)
        lay.addWidget(self.progress)

        prog_row = QHBoxLayout()
        prog_row.setSpacing(6)
        self.prog_label = QLabel("")
        self.prog_label.setObjectName("NetStatus")
        self.cancel_btn = QPushButton("取消下载")
        self.cancel_btn.setVisible(False)
        self.min_btn = QPushButton("最小化")
        self.min_btn.setToolTip("最小化到任务栏：下载继续，恢复后自动提示结果")
        prog_row.addWidget(self.prog_label, 1)
        prog_row.addWidget(self.min_btn)
        prog_row.addWidget(self.cancel_btn)
        lay.addLayout(prog_row)

        # 下载任务：队列 / 失败 + 未完成下载
        self.queue_box = QGroupBox("下载任务")
        queue_box_lay = QVBoxLayout(self.queue_box)
        queue_box_lay.setContentsMargins(10, 8, 10, 8)
        queue_box_lay.setSpacing(6)
        self.task_tabs = QTabWidget()

        queue_tab = QWidget()
        queue_lay = QVBoxLayout(queue_tab)
        queue_lay.setContentsMargins(0, 0, 0, 0)
        queue_lay.setSpacing(6)
        self.queue_list = QListWidget()
        self.queue_list.setObjectName("DownloadQueueList")
        self.queue_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.queue_list.setMaximumHeight(82)
        queue_lay.addWidget(self.queue_list)
        queue_row = QHBoxLayout()
        queue_row.setSpacing(6)
        self.queue_info = QLabel("队列为空")
        self.queue_info.setObjectName("NetStatus")
        self.queue_clear_btn = QPushButton("清空队列")
        self.retry_btn = QPushButton("重试选中失败")
        queue_row.addWidget(self.queue_info, 1)
        queue_row.addWidget(self.queue_clear_btn)
        queue_row.addWidget(self.retry_btn)
        queue_lay.addLayout(queue_row)
        self.task_tabs.addTab(queue_tab, "队列 / 失败")

        incomplete_tab = QWidget()
        incomplete_lay = QVBoxLayout(incomplete_tab)
        incomplete_lay.setContentsMargins(0, 0, 0, 0)
        incomplete_lay.setSpacing(6)
        self.incomplete_list = QListWidget()
        self.incomplete_list.setObjectName("DownloadQueueList")
        self.incomplete_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.incomplete_list.setMaximumHeight(122)
        incomplete_lay.addWidget(self.incomplete_list)
        incomplete_row = QHBoxLayout()
        incomplete_row.setSpacing(6)
        self.incomplete_info = QLabel("未发现未完成任务")
        self.incomplete_info.setObjectName("NetStatus")
        self.incomplete_refresh_btn = QPushButton("刷新")
        self.incomplete_resume_btn = QPushButton("继续下载")
        self.incomplete_delete_btn = QPushButton("删除")
        self.incomplete_open_btn = QPushButton("打开文件夹")
        self.incomplete_resume_btn.setEnabled(False)
        self.incomplete_delete_btn.setEnabled(False)
        self.incomplete_open_btn.setEnabled(False)
        incomplete_row.addWidget(self.incomplete_info, 1)
        incomplete_row.addWidget(self.incomplete_refresh_btn)
        incomplete_row.addWidget(self.incomplete_resume_btn)
        incomplete_row.addWidget(self.incomplete_delete_btn)
        incomplete_row.addWidget(self.incomplete_open_btn)
        incomplete_lay.addLayout(incomplete_row)
        self.task_tabs.addTab(incomplete_tab, "未完成下载")
        queue_box_lay.addWidget(self.task_tabs)
        lay.addWidget(self.queue_box)

        self.search_btn.clicked.connect(lambda: self.do_search(1))
        self.edit.returnPressed.connect(lambda: self.do_search(1))
        self.prev_btn.clicked.connect(lambda: self.do_search(max(1, self.page - 1)))
        self.next_btn.clicked.connect(lambda: self.do_search(self.page + 1))
        self.list.itemSelectionChanged.connect(self._on_selection)
        self.list.itemDoubleClicked.connect(lambda _item: self.do_download())
        self.download_btn.clicked.connect(self.do_download)
        self.cancel_btn.clicked.connect(self.cancel_download)
        self.min_btn.clicked.connect(self.showMinimized)
        self.queue_clear_btn.clicked.connect(self.clear_queue)
        self.retry_btn.clicked.connect(self.retry_failed)
        self.queue_list.itemSelectionChanged.connect(self._on_queue_selection)
        self.incomplete_refresh_btn.clicked.connect(self._refresh_incomplete)
        self.incomplete_list.itemSelectionChanged.connect(
            self._on_incomplete_selection)
        self.incomplete_list.itemDoubleClicked.connect(
            lambda _item: self._resume_incomplete())
        self.incomplete_resume_btn.clicked.connect(self._resume_incomplete)
        self.incomplete_delete_btn.clicked.connect(self._delete_incomplete)
        self.incomplete_open_btn.clicked.connect(self._open_incomplete_folder)
        self.task_tabs.currentChanged.connect(
            lambda _index: self._refresh_incomplete())
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)

        self._on_source_changed()
        self._refresh_incomplete()

    # ---- 辅助 ----

    def current_source(self):
        return get_source(self.source_combo.currentData())

    def _is_aggregate(self):
        return self.source_combo.currentData() == AGGREGATE_KEY

    def _search_running(self):
        return self.search_thread is not None or self.search_all_thread is not None

    def _source_for_hit(self, hit):
        """结果条目所属的书源（聚合搜索时每条结果来自不同书源）。"""
        key = getattr(hit, "source_key", "") or self.source_combo.currentData()
        if key == AGGREGATE_KEY:
            key = "bqg9"
        return get_source(key)

    def _cancel_aggregate(self):
        t = self.search_all_thread
        self.search_all_thread = None
        if t is None:
            return
        try:
            t.cancel()
        except Exception:
            pass
        _orphan_qthread(t, 800)

    def _on_source_changed(self, *args):
        aggregate = self._is_aggregate()
        if aggregate:
            self.setWindowTitle("网络搜书 - 全部书源（聚合）")
        else:
            self.setWindowTitle("网络搜书 - %s" % self.current_source().name)
        self._cancel_aggregate()
        self._enrich_seq += 1
        self._stop_enrich()
        self.hits = []
        self._agg_results = {}
        self.page = 1
        self.total_pages = 1
        self.list.clear()
        self.page_label.setText("第 1 / 1 页")
        self.status_label.setText("")
        self.status_label.setToolTip("")
        self.download_btn.setEnabled(False)
        self.prev_btn.setEnabled(False)
        self.next_btn.setEnabled(False)
        if aggregate:
            self.limit_spin.setEnabled(True)
            self.limit_spin.setSpecialValueText("全部")
        else:
            direct = getattr(self.current_source(), "supports_direct_download", False)
            self.limit_spin.setEnabled(not direct)
            self.limit_spin.setSpecialValueText("整本" if direct else "全部")
        self._update_download_button()

    def _selected_rows(self):
        rows = sorted(self.list.row(it) for it in self.list.selectedItems())
        if not rows:
            row = self.list.currentRow()
            if row >= 0:
                rows = [row]
        return [r for r in rows if 0 <= r < len(self.hits)]

    def _on_selection(self):
        rows = self._selected_rows()
        self.download_btn.setEnabled(bool(rows) and not self._search_running())
        self._update_download_button()

    def _update_download_button(self):
        rows = self._selected_rows()
        direct = False
        if rows:
            direct = all(
                getattr(self._source_for_hit(self.hits[r]),
                        "supports_direct_download", False)
                for r in rows)
        elif not self._is_aggregate():
            direct = getattr(self.current_source(), "supports_direct_download", False)
        if self.download_thread is not None:
            text = "加入下载队列"
        else:
            n = len(rows)
            if n > 1:
                text = "下载选中的 %d 本" % n
            elif direct:
                text = "下载整本 TXT 并加入书架"
            else:
                text = "下载选中小说并加入书架"
        self.download_btn.setText(text)

    def _queue_jobs(self):
        return self.queue_list

    def _refresh_queue(self):
        self.queue_list.blockSignals(True)
        self.queue_list.clear()
        for job in self.download_queue:
            item = QListWidgetItem("待下载 · %s" % job.get("title", ""))
            item.setToolTip(job.get("book_url", ""))
            item.setData(Qt.UserRole, ("queue", job))
            self.queue_list.addItem(item)
        for entry in self.failed_jobs:
            job = entry["job"]
            failures = entry.get("failed") or []
            if failures:
                detail = "第 %s 章" % failures[0][0]
                err = failures[0][2]
                text = "失败 · %s · %s：%s" % (job.get("title", ""), detail, err)
            else:
                text = "失败 · %s：%s" % (job.get("title", ""),
                                         entry.get("error", "下载失败"))
            item = QListWidgetItem(text)
            item.setToolTip(job.get("book_url", ""))
            item.setData(Qt.UserRole, ("failed", job))
            self.queue_list.addItem(item)
        if self.download_thread is not None and self.active_job:
            self.queue_info.setText("正在下载：%s · 队列 %d · 失败 %d"
                                    % (self.active_job.get("title", ""),
                                       len(self.download_queue), len(self.failed_jobs)))
        else:
            self.queue_info.setText("队列 %d · 失败 %d"
                                    % (len(self.download_queue), len(self.failed_jobs)))
        self.queue_clear_btn.setEnabled(bool(self.download_queue))
        self.queue_list.blockSignals(False)
        self._on_queue_selection()

    def _on_queue_selection(self):
        selected = [self.queue_list.item(i) for i in range(self.queue_list.count())
                    if self.queue_list.item(i).isSelected()]
        self.retry_btn.setEnabled(any(
            item.data(Qt.UserRole) and item.data(Qt.UserRole)[0] == "failed"
            for item in selected))

    def clear_queue(self):
        for job in self.download_queue:
            path = job.get("path")
            if path:
                self._incomplete_active.discard(
                    os.path.normcase(os.path.abspath(path)))
        self.download_queue = []
        self._refresh_queue()
        self._update_download_button()
        self._refresh_incomplete()

    # ---- 未完成下载 ----

    @staticmethod
    def _norm_path(path):
        return os.path.normcase(os.path.abspath(path))

    def _current_incomplete(self):
        item = self.incomplete_list.currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    def _incomplete_text(self, data):
        key = data.get("source_key") or ""
        src = BOOK_SOURCES.get(key)
        source = src.name if src else "来源未知"
        kind = data.get("kind")
        if kind == "chapters":
            progress = "%d/%d 章" % (data.get("next_index", 0),
                                     data.get("total", 0))
        elif kind == "file":
            progress = "整本" if data.get("resumable", True) else "整本（不支持续传）"
        else:
            progress = "临时文件"
        size = self._fmt_size(data.get("size", 0))
        mtime = time.strftime("%m-%d %H:%M", time.localtime(data.get("mtime", 0)))
        stale = ""
        if time.time() - float(data.get("mtime", 0)) > 7 * 86400:
            stale = " · 超过 7 天"
        return "%s  |  %s  |  %s  |  %s  |  %s%s" % (
            data.get("title", "未命名"), source, progress, size, mtime, stale)

    def _refresh_incomplete(self):
        folder = self._download_folder()
        if not folder:
            self.incomplete_items = []
            self.incomplete_list.clear()
            self.incomplete_info.setText("没有可扫描的书架文件夹")
            self.task_tabs.setTabText(1, "未完成下载")
            return
        items = scan_incomplete_downloads(folder)
        self.incomplete_items = []
        self.incomplete_list.blockSignals(True)
        self.incomplete_list.clear()
        total_size = 0
        for data in items:
            dest = data.get("dest") or ""
            if dest and self._norm_path(dest) in self._incomplete_active:
                continue
            item = QListWidgetItem(self._incomplete_text(data))
            item.setData(Qt.UserRole, data)
            item.setToolTip(
                "%s\n%s\n最后修改：%s\n临时文件：\n%s" % (
                    data.get("title", "未命名"),
                    data.get("book_url", ""),
                    time.strftime("%Y-%m-%d %H:%M:%S",
                                  time.localtime(data.get("mtime", 0))),
                    "\n".join(data.get("paths") or [])))
            self.incomplete_list.addItem(item)
            self.incomplete_items.append(data)
            total_size += int(data.get("size", 0) or 0)
        self.incomplete_list.blockSignals(False)
        self.task_tabs.setTabText(
            1, "未完成下载 (%d)" % len(self.incomplete_items))
        if self.incomplete_items:
            self.incomplete_info.setText(
                "共 %d 个 · %s" % (len(self.incomplete_items),
                                   self._fmt_size(total_size)))
        else:
            self.incomplete_info.setText("未发现未完成任务")
        self._on_incomplete_selection()

    def _on_incomplete_selection(self):
        data = self._current_incomplete()
        key = (data or {}).get("source_key") or ""
        can_resume = bool(
            data
            and data.get("kind") in ("chapters", "file")
            and data.get("book_url")
            and key in BOOK_SOURCES
        )
        self.incomplete_resume_btn.setEnabled(can_resume)
        self.incomplete_delete_btn.setEnabled(bool(data))
        self.incomplete_open_btn.setEnabled(bool(data))

    def _resume_incomplete(self):
        data = self._current_incomplete()
        if not data:
            return
        key = data.get("source_key") or source_key_for_url(data.get("book_url", ""))
        if key not in BOOK_SOURCES or not data.get("book_url"):
            QMessageBox.information(
                self, "无法继续",
                "这条断点没有记录书源或书籍地址，只能打开文件夹手动处理，"
                "或删除临时文件后重新搜索下载。")
            return
        dest = data.get("dest")
        if not dest:
            return
        job = {
            "source": BOOK_SOURCES[key],
            "book_url": data["book_url"],
            "title": data.get("title") or "未命名",
            "author": "",
            "folder": data.get("folder") or self._download_folder(),
            "limit": int(data.get("limit", 0) or 0),
            "direct": data.get("kind") == "file",
            "path": dest,
            "retry": True,
        }
        self._incomplete_active.add(self._norm_path(dest))
        if self.download_thread is None:
            self._start_job(job)
        else:
            self.download_queue.append(job)
            self.prog_label.setText("已加入下载队列：%s" % job["title"])
            self._refresh_queue()
        self._refresh_incomplete()

    def _delete_incomplete(self):
        data = self._current_incomplete()
        if not data:
            return
        dest = data.get("dest") or ""
        if dest and self._norm_path(dest) in self._incomplete_active:
            QMessageBox.information(self, "正在下载", "该任务正在下载，请先取消下载。")
            return
        if QMessageBox.question(
                self, "删除未完成下载",
                "确定删除“%s”的临时文件吗？\n\n"
                "不会删除已经完成的 .txt / .epub，也不会影响其他书籍。"
                % data.get("title", "未命名"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        removed = remove_incomplete_download(data)
        self.status_label.setText("已删除 %d 个临时文件" % removed)
        self._refresh_incomplete()

    def _open_incomplete_folder(self):
        data = self._current_incomplete()
        folder = (data or {}).get("folder") or self._download_folder()
        if folder and os.path.isdir(folder):
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _add_failed_job(self, job, failed=None, error=""):
        entry = {"job": job, "failed": failed or [], "error": error}
        for i, old in enumerate(self.failed_jobs):
            if old.get("job") is job:
                self.failed_jobs[i] = entry
                break
        else:
            self.failed_jobs.append(entry)

    def _remove_failed_job(self, job):
        self.failed_jobs = [e for e in self.failed_jobs if e.get("job") is not job]

    def _hit_row_text(self, hit):
        parts = []
        if self._is_aggregate():
            parts.append("[%s]" % source_short_name(self._source_for_hit(hit)))
        parts.append(hit.title)
        if hit.author:
            parts.append(hit.author)
        if hit.status:
            parts.append(hit.status)
        if hit.size:
            parts.append(hit.size)
        return "   ·   ".join(parts)

    def _hit_tooltip(self, hit):
        lines = [hit.title]
        if self._is_aggregate():
            lines.append("来源：%s" % source_short_name(self._source_for_hit(hit)))
            also = hit.extra.get("also") if isinstance(hit.extra, dict) else None
            if also:
                lines.append("其他书源也有：%s" % "、".join(also))
        if hit.author:
            lines.append("作者：%s" % hit.author)
        if hit.status:
            lines.append("状态：%s" % hit.status)
        if hit.size:
            lines.append("TXT 大小：%s" % hit.size)
        if hit.latest:
            lines.append("最新章节：%s" % hit.latest)
        lines.append(hit.url)
        return "\n".join(lines)

    def _render_hits(self):
        self.list.clear()
        for row, hit in enumerate(self.hits):
            item = QListWidgetItem(self._hit_row_text(hit))
            item.setData(Qt.UserRole, row)
            item.setToolTip(self._hit_tooltip(hit))
            self.list.addItem(item)
        if self._is_aggregate():
            self.page_label.setText("聚合（仅第一页）")
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
            return
        self.page_label.setText("第 %d / %d 页" % (self.page, self.total_pages))
        src = self.current_source()
        self.prev_btn.setEnabled(src.supports_paging and self.page > 1)
        self.next_btn.setEnabled(src.supports_paging and self.page < self.total_pages)

    # ---- 搜索 ----

    def do_search(self, page=1):
        keyword = self.edit.text().strip()
        if not keyword:
            self.edit.setFocus()
            return
        if self._search_running():
            return

        self.page = int(page)
        self.hits = []
        self.list.clear()
        self.download_btn.setEnabled(False)
        self._search_started = time.time()
        self.search_timer.start()
        self.search_btn.setEnabled(False)
        self.search_btn.setText("搜索中…")
        self.prev_btn.setEnabled(False)
        self.next_btn.setEnabled(False)

        if self._is_aggregate():
            self._agg_results = {}
            self.total_pages = 1
            self.page = 1
            self._render_agg_status()
            thread = SearchAllThread(keyword, enabled_sources(), self)
            thread.one.connect(self._on_agg_one)
            thread.done.connect(self._on_agg_done)
            self.search_all_thread = thread
            thread.start()
            return

        self.status_label.setText("正在搜索…")
        self.search_thread = SearchThread(self.current_source(), keyword, self.page, self)
        self.search_thread.done.connect(self.on_search_done)
        self.search_thread.start()

    def _tick_search(self):
        if not self._search_running():
            self.search_timer.stop()
            return
        secs = int(time.time() - self._search_started)
        if self._is_aggregate():
            self._render_agg_status(secs)
        else:
            self.status_label.setText("正在搜索…（已 %d 秒，站点较慢时需等待）" % secs)

    def on_search_done(self, ok, result, message):
        self.search_timer.stop()
        self.search_thread = None
        self.search_btn.setEnabled(True)
        self.search_btn.setText("搜索")
        if ok and result is not None:
            self.hits = result.hits
            keyword = self.edit.text().strip()
            exact = [h for h in self.hits if h.title.strip() == keyword]
            if exact:  # 与关键词完全同名的书排在最前，避免下错本
                self.hits = exact + [h for h in self.hits if h.title.strip() != keyword]
            self.total_pages = result.total_pages
            self.page = result.page
            self._render_hits()
            if self.hits:
                self.status_label.setText("找到 %d 条结果" % len(self.hits))
                self._start_enrich()
            else:
                self.status_label.setText("没有搜到，换个关键词或换书源试试")
        else:
            self.status_label.setText("搜索失败：%s" % message)

    # ---- 聚合搜索（并发多书源） ----

    def _on_agg_one(self, key, ok, page, message, elapsed):
        if self.search_all_thread is None:
            return
        self._agg_results[key] = (bool(ok), page if ok else None,
                                  message or "", float(elapsed or 0.0))
        self._rebuild_aggregate_hits()
        self._render_agg_status(
            int(time.time() - self._search_started) if self.search_all_thread else None)

    def _on_agg_done(self):
        if self.search_all_thread is None:
            return
        self.search_timer.stop()
        self.search_all_thread = None
        self.search_btn.setEnabled(True)
        self.search_btn.setText("搜索")
        self._rebuild_aggregate_hits()
        self._render_agg_status(None)
        if not self.hits:
            self.status_label.setText("聚合搜索没有找到结果；可换个关键词或换单个书源重试")
        else:
            self._start_enrich()
        self._update_download_button()

    @staticmethod
    def _norm_hit_text(text):
        return re.sub(r"[\s\W_]+", "", text or "").lower()

    def _rebuild_aggregate_hits(self):
        """按书源顺序合并结果：书名相同且作者不冲突的视为同一本。"""
        merged = []
        buckets = {}
        for src in BOOK_SOURCES.values():
            item = self._agg_results.get(src.key)
            if not item or not item[0] or item[1] is None:
                continue
            for hit in item[1].hits:
                try:
                    hit.source_key = src.key
                except Exception:
                    continue
                title_key = self._norm_hit_text(hit.title)
                author_key = self._norm_hit_text(hit.author)
                bucket = buckets.setdefault(title_key, [])
                same = None
                for old in bucket:
                    old_author = self._norm_hit_text(old.author)
                    if not author_key or not old_author or author_key == old_author:
                        same = old
                        break
                if same is not None:
                    also = same.extra.setdefault("also", [])
                    sname = source_short_name(src)
                    if sname not in also:
                        also.append(sname)
                    continue
                bucket.append(hit)
                merged.append(hit)
        self.hits = merged
        self._render_hits()

    def _render_agg_status(self, secs=None):
        total = len(enabled_sources())
        oks = [(k, v) for k, v in self._agg_results.items() if v[0]]
        fails = [(k, v) for k, v in self._agg_results.items() if not v[0]]
        if self.search_all_thread is not None:
            head = "聚合搜索 %d/%d · 找到 %d 本 · ✔%d ✘%d" % (
                len(self._agg_results), total, len(self.hits), len(oks), len(fails))
            if secs:
                head += " · %d 秒" % secs
        else:
            head = "聚合结果 %d 本 · ✔%d ✘%d" % (len(self.hits), len(oks), len(fails))
        self.status_label.setText(head)
        lines = []
        for key, (ok, _page, msg, elapsed) in self._agg_results.items():
            name = source_short_name(get_source(key))
            lines.append("%s：%s" % (name, ("正常，%.1fs" % elapsed) if ok
                                     else ("失败" + ("（%s）" % msg if msg else ""))))
        self.status_label.setToolTip("\n".join(lines))

    def _start_enrich(self):
        """整本型书源：后台补抓书籍页，把 TXT 大小/完本状态填进列表。"""
        if not self.hits:
            return
        groups = []
        if self._is_aggregate():
            buckets = {}
            for i, hit in enumerate(self.hits):
                src = self._source_for_hit(hit)
                if not getattr(src, "supports_direct_download", False):
                    continue
                entry = buckets.get(src.key)
                if entry is None:
                    entry = buckets[src.key] = (src, [], [])
                entry[1].append(hit)
                entry[2].append(i)
            groups = [(src, hits, idxs) for src, hits, idxs in buckets.values()]
        else:
            src = self.current_source()
            if getattr(src, "supports_direct_download", False):
                groups = [(src, list(self.hits), list(range(len(self.hits))))]
        if not groups:
            return
        self._stop_enrich()
        self._enrich_seq += 1
        seq = self._enrich_seq
        for src, hits, idxs in groups:
            t = BookInfoEnrichThread(src, hits, self)
            t.hit_done.connect(
                lambda i, size, status, seq=seq, idxs=idxs:
                self._on_hit_enriched(seq, idxs[i] if 0 <= i < len(idxs) else -1,
                                      size, status))
            self.enrich_threads.append(t)
            t.start()

    def _on_hit_enriched(self, seq, index, size, status):
        if seq != self._enrich_seq or not (0 <= index < len(self.hits)):
            return
        hit = self.hits[index]
        if size:
            hit.size = size
        if status:
            hit.status = status
        item = self.list.item(index)
        if item is not None:
            item.setText(self._hit_row_text(hit))
            item.setToolTip(self._hit_tooltip(hit))

    def _stop_enrich(self):
        threads = list(getattr(self, "enrich_threads", []) or [])
        self.enrich_threads = []
        for t in threads:
            t.cancel()
            try:
                t.hit_done.disconnect()
            except (RuntimeError, TypeError):
                pass
            if not t.wait(1200):
                t.setParent(None)
                _orphan_threads.append(t)
                t.finished.connect(lambda t=t: _orphan_threads.remove(t)
                if t in _orphan_threads else None)

    # ---- 下载 ----

    def _download_folder(self):
        folder = SETTINGS.value("shelf/folder", "", type=str)
        if not folder or not os.path.isdir(folder):
            # 不要把下载目录放在 exe 旁边：exe 可能在 Program Files 等只读位置
            folder = default_shelf_dir()
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "无法写入", str(e))
            return ""
        return folder

    def _make_job(self, row):
        hit = self.hits[row]
        src = self._source_for_hit(hit)
        direct = getattr(src, "supports_direct_download", False)
        folder = self._download_folder()
        if not folder:
            return None
        return {
            "source": src,
            "book_url": hit.url,
            "title": hit.title,
            "author": hit.author,
            "folder": folder,
            "limit": 0 if direct else self.limit_spin.value(),
            "direct": direct,
            "path": "",
            "retry": False,
        }

    def do_download(self):
        if self._search_running():
            return
        rows = self._selected_rows()
        if not rows:
            return
        jobs = [self._make_job(r) for r in rows]
        jobs = [j for j in jobs if j]
        if not jobs:
            return
        if self.download_thread is None:
            self._start_job(jobs[0])
            self.download_queue.extend(jobs[1:])
        else:
            self.download_queue.extend(jobs)
            self.prog_label.setText("已加入队列：%d 本" % len(jobs))
        self.list.clearSelection()
        self._refresh_queue()
        self._update_download_button()

    def _start_job(self, job):
        path = job.get("path")
        if not path:
            src = job["source"]
            safe_title = safe_filename(job["title"])
            if job["direct"]:
                safe_title = safe_filename(
                    safe_title + getattr(src, "download_suffix", ""))
            path = self._unique_path(job["folder"], safe_title)
            job["path"] = path
        if path:
            self._incomplete_active.add(
                os.path.normcase(os.path.abspath(path)))
        self.active_job = job
        self._download_path = path
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.setVisible(True)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.prog_label.setText("准备下载：%s" % job["title"])
        self.search_btn.setEnabled(False)
        self.source_combo.setEnabled(False)
        self.list.setEnabled(True)
        self._update_download_button()

        if job["direct"]:
            self._direct_mode = True
            self.download_thread = FileDownloadThread(
                job["source"], job["book_url"], job["title"], path, self)
        else:
            self._direct_mode = False
            self.download_thread = DownloadThread(
                job["source"], job["book_url"], job["title"], path,
                job["limit"], self, author=job["author"])
        self.download_thread.progress.connect(self.on_progress)
        self.download_thread.done.connect(self.on_download_done)
        self._refresh_queue()
        self.download_thread.start()

    def _start_next_job(self):
        if self.download_thread is not None or not self.download_queue:
            return
        job = self.download_queue.pop(0)
        self._start_job(job)

    def _reset_download_ui(self):
        self.download_thread = None
        self.active_job = None
        self.cancel_btn.setVisible(False)
        self.progress.setVisible(False)
        self.search_btn.setEnabled(True)
        self.source_combo.setEnabled(True)
        self.list.setEnabled(True)
        self.download_btn.setEnabled(bool(self._selected_rows())
                                     and not self._search_running())
        self._update_download_button()
        self._refresh_queue()

    def _unique_path(self, folder, base):
        path = os.path.join(folder, base + ".txt")
        n = 2
        while os.path.exists(path):
            path = os.path.join(folder, "%s (%d).txt" % (base, n))
            n += 1
        return path

    @staticmethod
    def _fmt_size(n):
        if n >= 1048576:
            return "%.2f MB" % (n / 1048576.0)
        if n >= 1024:
            return "%.0f KB" % (n / 1024.0)
        return "%d B" % n

    def on_progress(self, done, total, title):
        if self._direct_mode:
            if total > 0:
                pct = max(0, min(100, int(done * 100 / total)))
                self.progress.setRange(0, 100)
                self.progress.setValue(pct)
                self.progress.setFormat("%d%%" % pct)
                self.prog_label.setText("下载中 %s / %s（%d%%）：%s"
                                        % (self._fmt_size(done), self._fmt_size(total),
                                           pct, title))
            else:
                self.prog_label.setText("下载中 %s：%s" % (self._fmt_size(done), title))
            return
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            self.progress.setFormat("%d / %d" % (done, total))
            self.prog_label.setText("下载中 %d/%d：%s" % (done, total, title))
        else:
            self.prog_label.setText(title)

    def on_download_done(self, ok, message):
        thread = self.download_thread
        job = self.active_job
        failures = list(getattr(thread, "failed_chapters", []) or [])
        if job is not None and job.get("path"):
            self._incomplete_active.discard(self._norm_path(job["path"]))
        self.download_thread = None
        self.active_job = None
        self._direct_mode = False

        if not ok and job is not None and "已取消" not in (message or ""):
            self._add_failed_job(job, failures, "" if failures else message)
        elif ok and job is not None:
            self._remove_failed_job(job)

        if ok:
            self.shelf_rescan_timer.start()

        first_line = (message.split("\n")[0] if message else "")
        self.prog_label.setText(first_line)
        self._refresh_queue()
        self._refresh_incomplete()

        if self.download_queue:
            # 队列还有任务：保持搜索/书源锁定，稍后自动开始
            self.cancel_btn.setVisible(False)
            self.progress.setVisible(False)
            self.download_btn.setEnabled(False)
            QTimer.singleShot(0, self._start_next_job)
            return

        self._reset_download_ui()

        if ok:
            if self.failed_jobs:
                self.prog_label.setText(
                    "下载完成，但还有 %d 个失败任务可重试" % len(self.failed_jobs))
                return
            notice = ("下载完成", "已保存到书架文件夹：\n%s\n\n%s"
                      % (self._download_path, message))
            if not self._is_background():
                QMessageBox.information(self, "下载完成", notice[1])
                self.accept()
            else:
                self._pending_notices.append(("info",) + notice)
                self.prog_label.setText("下载完成（窗口在后台，回来后提示）")
        else:
            self.prog_label.setText(
                "下载失败；失败章节已放入面板，可选中后重试")

    def _rescan_shelf(self):
        shelf = self._shelf_page()
        if shelf is not None:
            shelf.rescan.emit()

    def retry_failed(self):
        jobs = []
        for item in self.queue_list.selectedItems():
            data = item.data(Qt.UserRole)
            if data and data[0] == "failed":
                jobs.append(data[1])
        if not jobs:
            return
        for job in jobs:
            self._remove_failed_job(job)
            job["retry"] = True
            job["failed"] = []
            if self.download_thread is None:
                self._start_job(job)
            else:
                self.download_queue.insert(0, job)
        self._refresh_queue()

    def _is_background(self):
        """窗口被老板键隐藏或最小化时，视为后台运行。"""
        return (not self.isVisible()) or self.isMinimized()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            if not self.isMinimized() and self._pending_notices:
                QTimer.singleShot(0, self._flush_notices)

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_incomplete()
        if self._pending_notices:
            QTimer.singleShot(0, self._flush_notices)

    def _shelf_page(self):
        """书架页在主窗口下；兼容旧的 ShelfPage 直连父窗口写法。"""
        p = self.parent() or getattr(self, "_owner_window", None)
        if p is not None and hasattr(p, "rescan"):
            return p
        if p is not None and hasattr(p, "side_panel"):
            return getattr(p.side_panel, "shelf_page", None)
        return None

    def _flush_notices(self):
        notices = self._pending_notices
        self._pending_notices = []
        for kind, title, text in notices:
            if kind == "info":
                QMessageBox.information(self, title, text)
            else:
                QMessageBox.warning(self, title, text)

    def cancel_download(self):
        if self.download_thread is not None:
            for job in self.download_queue:
                path = job.get("path")
                if path:
                    self._incomplete_active.discard(
                        os.path.normcase(os.path.abspath(path)))
            self.download_queue = []
            self.download_thread.cancel()
            self.cancel_btn.setEnabled(False)
            self.prog_label.setText("正在取消…（队列已清空）")

    def closeEvent(self, event):
        self.search_timer.stop()
        self._stop_enrich()
        if self.search_thread is not None:
            t = self.search_thread
            self.search_thread = None
            _orphan_qthread(t, 800)
        self._cancel_aggregate()
        self.download_queue = []
        self.failed_jobs = []
        self.shelf_rescan_timer.stop()
        if self.download_thread is not None:
            t = self.download_thread
            self.download_thread = None
            try:
                t.cancel()
            except Exception:
                pass
            _orphan_qthread(t, 1500)
        super().closeEvent(event)


class ShelfScanThread(QThread):
    """后台扫描书架并生成封面 PNG；主线程只负责建列表项。"""
    done = Signal(int, list)

    def __init__(self, folder, seq, max_files=500, parent=None):
        super().__init__(parent)
        self.folder = folder
        self.seq = seq
        self.max_files = max_files
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        files = scan_shelf_files(self.folder, self.max_files)
        old_cache = _load_shelf_cache(self.folder)
        entries = []
        new_cache = {}
        cover_cache = {}
        for path in files:
            if self._cancel:
                return
            try:
                st = os.stat(path)
            except OSError:
                continue
            try:
                sst = os.stat(book_meta_path(path))
            except OSError:
                sst = None
            key = safe_key(path)
            old = old_cache.get(key)
            unchanged = bool(
                isinstance(old, dict)
                and old.get("title")
                and int(old.get("mtime_ns", -1)) == int(st.st_mtime_ns)
                and int(old.get("size", -1)) == int(st.st_size)
                and int(old.get("side_mtime_ns", 0)) == int(sst.st_mtime_ns if sst else 0)
                and int(old.get("side_size", -1)) == int(sst.st_size if sst else -1)
            )
            if unchanged:
                title = str(old.get("title") or "").strip()
                author = str(old.get("author") or "").strip()
                category = str(old.get("category") or "").strip()
            else:
                meta = load_book_meta(path)
                title = str(meta.get("title") or "").strip()
                author = str(meta.get("author") or "").strip()
                category = str(meta.get("shelf_category") or "").strip()
                if not title:
                    title, filename_author = parse_book_info(os.path.basename(path))
                    if not author:
                        author = filename_author
                if not title:
                    title = "未命名"
            cover = cover_cache.get(title)
            if cover is None:
                cover = cached_cover_png(title)
                cover_cache[title] = cover
            entries.append({
                "path": path,
                "title": title,
                "author": author,
                "category": category,
                "cover": cover,
            })
            new_cache[key] = {
                "mtime_ns": int(st.st_mtime_ns),
                "size": int(st.st_size),
                "side_mtime_ns": int(sst.st_mtime_ns if sst else 0),
                "side_size": int(sst.st_size if sst else -1),
                "title": title,
                "author": author,
                "category": category,
            }
        if not self._cancel:
            _save_shelf_cache(self.folder, new_cache)
            self.done.emit(self.seq, entries)


class ShelfCategoryDialog(QDialog):
    """书架分类管理：新建/重命名/删除分类，操作在关闭后统一交给书架页。"""

    def __init__(self, names, parent=None):
        super().__init__(parent)
        self.setWindowTitle("书架分类")
        self.setObjectName("ShelfCategoryDialog")
        self.setMinimumSize(340, 360)
        self.names = list(dict.fromkeys(n for n in names if n))
        self.operations = []

        lay = QVBoxLayout(self)
        tip = QLabel("分类会保存在每本书的元数据里；重命名/删除后书架中的书会同步更新。")
        tip.setWordWrap(True)
        tip.setObjectName("DetailMeta")
        lay.addWidget(tip)

        self.list = QListWidget()
        for name in self.names:
            self.list.addItem(name)
        lay.addWidget(self.list, 1)

        row = QHBoxLayout()
        add_btn = QPushButton("新建分类")
        rename_btn = QPushButton("重命名")
        del_btn = QPushButton("删除")
        done_btn = QPushButton("完成")
        row.addWidget(add_btn)
        row.addWidget(rename_btn)
        row.addWidget(del_btn)
        row.addStretch(1)
        row.addWidget(done_btn)
        lay.addLayout(row)

        add_btn.clicked.connect(self._add)
        rename_btn.clicked.connect(self._rename)
        del_btn.clicked.connect(self._delete)
        done_btn.clicked.connect(self.accept)

    def _selected_name(self):
        item = self.list.currentItem()
        return item.text() if item is not None else ""

    def _add(self):
        text, ok = QInputDialog.getText(self, "新建分类", "分类名称：")
        name = (text or "").strip()
        if not ok or not name or name in self.names \
                or name in ShelfPage.RESERVED_CATEGORY_NAMES:
            return
        self.names.append(name)
        self.list.addItem(name)
        self.list.setCurrentRow(self.list.count() - 1)

    def _rename(self):
        old = self._selected_name()
        if not old:
            return
        text, ok = QInputDialog.getText(self, "重命名分类", "新名称：", text=old)
        new = (text or "").strip()
        if not ok or not new or new == old or new in self.names \
                or new in ShelfPage.RESERVED_CATEGORY_NAMES:
            return
        idx = self.names.index(old)
        self.names[idx] = new
        self.list.item(idx).setText(new)
        self.operations.append(("rename", old, new))

    def _delete(self):
        old = self._selected_name()
        if not old:
            return
        if QMessageBox.question(
                self, "删除分类",
                "确定删除分类“%s”吗？\n这本书架里属于该分类的书会变成“未分类”。" % old,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        idx = self.names.index(old)
        self.names.pop(idx)
        self.list.takeItem(idx)
        self.operations.append(("delete", old, ""))


class ShelfPage(QWidget):
    folder_changed = Signal()
    rescan = Signal()
    open_book = Signal(str)
    category_changed = Signal(str, str)   # 书路径 / 新分类（空=未分类）
    category_renamed = Signal(str, str)   # 旧分类 / 新分类
    category_deleted = Signal(str)        # 被删除的分类
    clear_cache = Signal()                # 清空扫描/封面缓存
    RESERVED_CATEGORY_NAMES = {"__all__", "__none__"}

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.folder_label = QLabel("未设置文件夹")
        self.folder_label.setWordWrap(True)
        self.folder_label.setObjectName("ShelfFolder")
        lay.addWidget(self.folder_label)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.choose_btn = QPushButton("选择文件夹")
        self.rescan_btn = QPushButton("重新扫描")
        self.net_btn = QPushButton("网络搜书")  # 新增网络搜书按钮
        self.clear_cache_btn = QPushButton("清空缓存")
        self.clear_cache_btn.setToolTip(
            "删除扫描缓存和封面缓存，不会删除书籍、分类、阅读进度")

        row.addWidget(self.choose_btn)
        row.addWidget(self.rescan_btn)
        row.addWidget(self.net_btn)
        lay.addLayout(row)

        cache_row = QHBoxLayout()
        cache_row.setSpacing(6)
        cache_row.addStretch(1)
        cache_row.addWidget(self.clear_cache_btn)
        lay.addLayout(cache_row)

        cat_row = QHBoxLayout()
        cat_row.setSpacing(6)
        self.back_btn = QPushButton("← 分类架")
        self.back_btn.setToolTip("返回分类封面视图")
        self.category_combo = QComboBox()
        self.category_combo.setToolTip("选择分类架或某个分类")
        self.category_btn = QPushButton("分类")
        self.category_btn.setToolTip("设置当前书籍分类，或管理书架分类")
        cat_row.addWidget(self.back_btn)
        cat_row.addWidget(self.category_combo, 1)
        cat_row.addWidget(self.category_btn)
        lay.addLayout(cat_row)

        self.count_label = QLabel("")
        self.count_label.setObjectName("ShelfCount")
        lay.addWidget(self.count_label)

        self.list = ShelfListWidget()
        self.category_list = QListWidget()
        self.category_list.setObjectName("ShelfList")
        self.category_list.setViewMode(QListView.IconMode)
        self.category_list.setIconSize(QSize(90, 126))
        self.category_list.setGridSize(QSize(140, 190))
        self.category_list.setResizeMode(QListView.Adjust)
        self.category_list.setMovement(QListView.Static)
        self.category_list.setSpacing(4)
        self.category_list.setWordWrap(True)
        self.category_list.setSelectionMode(QAbstractItemView.SingleSelection)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.category_list)
        self.stack.addWidget(self.list)
        lay.addWidget(self.stack, 1)
        self.back_btn.hide()

        self._entries = []
        self._category_names = self._load_names()
        self._build_category_combo([])

        self.choose_btn.clicked.connect(self._choose_folder)
        self.rescan_btn.clicked.connect(self.rescan.emit)
        self.net_btn.clicked.connect(self._open_net_search)
        self.clear_cache_btn.clicked.connect(self._confirm_clear_cache)
        self.category_btn.clicked.connect(self._open_category_menu)
        self.category_combo.currentIndexChanged.connect(self._on_category_filter)
        self.back_btn.clicked.connect(lambda: self.category_combo.setCurrentIndex(0))
        self.list.itemDoubleClicked.connect(self._on_double_click)
        self.category_list.itemDoubleClicked.connect(
            self._on_category_double_click)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._show_item_menu)

    # ---------- 分类 ----------

    @staticmethod
    def _load_names():
        try:
            raw = json.loads(SETTINGS.value("shelf/category_names", "[]"))
            if isinstance(raw, list):
                return [str(n).strip() for n in raw
                        if str(n).strip()
                        and str(n).strip() not in ShelfPage.RESERVED_CATEGORY_NAMES]
        except Exception:
            pass
        return []

    def _save_names(self):
        SETTINGS.setValue(
            "shelf/category_names",
            json.dumps(self._category_names, ensure_ascii=False))

    def _ensure_category(self, name):
        name = (name or "").strip()
        if not name or name in self.RESERVED_CATEGORY_NAMES or name in self._category_names:
            return
        self._category_names.append(name)
        self._save_names()

    def refresh_categories(self, entries=None):
        """根据扫描结果和已保存的分类名刷新筛选下拉框。"""
        if entries is not None:
            self._entries = entries
        names = []
        for name in self._category_names:
            if name and name not in names:
                names.append(name)
        for entry in self._entries:
            name = str(entry.get("category") or "").strip()
            if name and name not in names and name not in self.RESERVED_CATEGORY_NAMES:
                names.append(name)
        current = self._current_filter()
        self._category_names = names
        self._save_names()
        self._build_category_combo(self._entries)
        idx = self.category_combo.findData(current)
        self.category_combo.blockSignals(True)
        self.category_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.category_combo.blockSignals(False)
        self._render_category_cards()
        self._sync_category_view()

    def _build_category_combo(self, entries):
        current = self.category_combo.currentData() if self.category_combo.count() else ""
        counts = {}
        uncategorized = 0
        for entry in entries:
            cat = str(entry.get("category") or "").strip()
            if cat:
                counts[cat] = counts.get(cat, 0) + 1
            else:
                uncategorized += 1
        self.category_combo.blockSignals(True)
        self.category_combo.clear()
        self.category_combo.addItem("分类架", "")
        self.category_combo.addItem("全部 (%d)" % len(entries), "__all__")
        self.category_combo.addItem("未分类 (%d)" % uncategorized, "__none__")
        for name in self._category_names:
            self.category_combo.addItem(
                "%s (%d)" % (name, counts.get(name, 0)), name)
        idx = self.category_combo.findData(current)
        self.category_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.category_combo.blockSignals(False)

    def _current_filter(self):
        data = self.category_combo.currentData()
        return str(data or "")

    def show_category_shelf(self):
        """重新打开书架时回到分类封面视图，而不是直接铺满全部书。"""
        self.category_combo.blockSignals(True)
        self.category_combo.setCurrentIndex(0)
        self.category_combo.blockSignals(False)
        self._sync_category_view()

    def _on_category_filter(self, _index=0):
        self._sync_category_view()

    def _category_counts(self):
        counts = {}
        uncategorized = 0
        for entry in self._entries:
            cat = str(entry.get("category") or "").strip()
            if cat:
                counts[cat] = counts.get(cat, 0) + 1
            else:
                uncategorized += 1
        return counts, uncategorized

    def _render_category_cards(self):
        """分类封面视图：每个分类一张卡，双击进入该分类的书籍列表。"""
        self.category_list.clear()
        counts, uncategorized = self._category_counts()
        self._add_category_card("全部书籍", "__all__", len(self._entries))
        for name in self._category_names:
            self._add_category_card(name, name, counts.get(name, 0))
        if uncategorized:
            self._add_category_card("未分类", "__none__", uncategorized)

    def _add_category_card(self, label, key, count):
        item = QListWidgetItem("%s\n%d 本" % (label, count))
        item.setData(Qt.UserRole, "__cat__")
        item.setData(Qt.UserRole + 1, key)
        item.setData(Qt.UserRole + 2, count)
        pix = make_cover(label, 90, 126)
        item.setIcon(QIcon(pix))
        item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
        item.setToolTip("双击进入分类：%s（%d 本）" % (label, count))
        self.category_list.addItem(item)

    def _on_category_double_click(self, item):
        key = str(item.data(Qt.UserRole + 1) or "")
        idx = self.category_combo.findData(key)
        if idx >= 0:
            self.category_combo.setCurrentIndex(idx)
        else:
            self._sync_category_view()

    def _sync_category_view(self):
        if self._current_filter():
            self.stack.setCurrentWidget(self.list)
            self.back_btn.show()
            self.apply_category_filter()
        else:
            self.stack.setCurrentWidget(self.category_list)
            self.back_btn.hide()
            self._update_view_count()

    def _update_view_count(self):
        if self.stack.currentWidget() is self.category_list:
            _counts, uncategorized = self._category_counts()
            cat_count = len(self._category_names) + (1 if uncategorized else 0)
            self.count_label.setText(
                "%d 个分类 · 共 %d 本" % (cat_count, len(self._entries)))
            return
        key = self._current_filter()
        if key == "__all__":
            label = "全部书籍"
        elif key == "__none__":
            label = "未分类"
        else:
            label = key or "分类架"
        shown = 0
        for i in range(self.list.count()):
            if not self.list.item(i).isHidden():
                shown += 1
        self.count_label.setText("%s · %d 本" % (label, shown))

    def _matches_filter(self, item, filter_key=None):
        category = str(item.data(Qt.UserRole + 1) or "").strip()
        key = self._current_filter() if filter_key is None else filter_key
        if not key or key == "__all__":
            return True
        if key == "__none__":
            return not category
        return category == key

    def apply_category_filter(self, update_count=True):
        filter_key = self._current_filter()
        total = self.list.count()
        shown = 0
        for i in range(total):
            item = self.list.item(i)
            visible = self._matches_filter(item, filter_key)
            item.setHidden(not visible)
            if visible:
                shown += 1
        if update_count:
            self._update_view_count()

    def apply_item_filter(self, item):
        item.setHidden(not self._matches_filter(item))

    def update_item_category(self, path, category):
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(Qt.UserRole) != path:
                continue
            base = str(item.data(Qt.UserRole + 2) or "")
            category = (category or "").strip()
            item.setData(Qt.UserRole + 1, category)
            text = base
            if category:
                text = (text + "\n分类：%s" % category) if text else ("分类：%s" % category)
            item.setText(text)
            item.setToolTip("%s\n分类：%s" % (path, category or "未分类"))
            self.apply_item_filter(item)
            return

    def rename_category_name(self, old, new):
        old = (old or "").strip()
        new = (new or "").strip()
        if old and new and old in self._category_names:
            self._category_names[self._category_names.index(old)] = new
            self._category_names = list(dict.fromkeys(self._category_names))
            self._save_names()

    def remove_category_name(self, name):
        name = (name or "").strip()
        if name in self._category_names:
            self._category_names.remove(name)
            self._save_names()

    def _open_category_menu(self):
        menu = QMenu(self)
        item = self.list.currentItem()
        path = item.data(Qt.UserRole) if item is not None else ""
        if path == "__cat__":
            path = ""
        if path:
            assign = menu.addMenu("设置选中书分类")
            assign.addAction("未分类", lambda: self._assign_category(path, ""))
            for name in self._category_names:
                assign.addAction(
                    name, lambda n=name: self._assign_category(path, n))
            assign.addSeparator()
            assign.addAction(
                "新建分类…", lambda: self._assign_new_category(path))
            menu.addSeparator()
        menu.addAction("新建分类…", self._create_category)
        menu.addAction("分类管理…", self._manage_categories)
        menu.exec(self.category_btn.mapToGlobal(
            QPoint(0, self.category_btn.height())))

    def _create_category(self):
        text, ok = QInputDialog.getText(self, "新建分类", "分类名称：")
        name = (text or "").strip()
        if ok and name:
            self._ensure_category(name)
            self.refresh_categories(self._entries)

    def _assign_category(self, path, category):
        category = (category or "").strip()
        if category:
            self._ensure_category(category)
        self.category_changed.emit(path, category)

    def _assign_new_category(self, path):
        text, ok = QInputDialog.getText(self, "新建分类", "分类名称：")
        name = (text or "").strip()
        if ok and name:
            self._assign_category(path, name)

    def _show_item_menu(self, pos):
        item = self.list.itemAt(pos)
        if item is None:
            return
        self.list.setCurrentItem(item)
        path = item.data(Qt.UserRole)
        if not path:
            return
        menu = QMenu(self)
        assign = menu.addMenu("设置分类")
        assign.addAction("未分类", lambda: self._assign_category(path, ""))
        for name in self._category_names:
            assign.addAction(name, lambda n=name: self._assign_category(path, n))
        assign.addSeparator()
        assign.addAction("新建分类…", lambda: self._assign_new_category(path))
        menu.addAction("分类管理…", self._manage_categories)
        menu.addSeparator()
        menu.addAction("打开书籍详情", lambda: self.open_book.emit(path))
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def _manage_categories(self):
        dlg = ShelfCategoryDialog(self._category_names, self)
        if dlg.exec() != QDialog.Accepted:
            return
        for op, old, new in dlg.operations:
            if op == "rename":
                self.category_renamed.emit(old, new)
            elif op == "delete":
                self.category_deleted.emit(old)
        self._category_names = list(dlg.names)
        self._save_names()
        self.refresh_categories(self._entries)

    # ---------- 原有书架操作 ----------

    def _confirm_clear_cache(self):
        if QMessageBox.question(
                self, "清空缓存",
                "将删除全部书架扫描缓存和全部封面缓存，"
                "下次扫描会重新生成。\n\n"
                "不会删除书籍、分类或阅读进度。是否继续？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        self.clear_cache.emit()

    def _choose_folder(self):
        current = SETTINGS.value("shelf/folder", "", type=str)
        folder = QFileDialog.getExistingDirectory(self, "选择书架文件夹", current)
        if folder:
            SETTINGS.setValue("shelf/folder", folder)
            self.folder_changed.emit()

    def _open_net_search(self):
        # 交给主窗口统一管理：单实例、非模态，便于老板键连它一起隐藏/恢复
        win = self.window()
        if hasattr(win, "open_net_search"):
            win.open_net_search()
            return
        source = SETTINGS.value("cfg/book_source", "bqg9", type=str)
        dlg = OnlineSearchDialog(self, source)
        dlg.exec()

    def _on_double_click(self, item):
        path = item.data(Qt.UserRole)
        if path:
            self.open_book.emit(path)


class ShortcutsDialog(QDialog):
    SHORTCUTS = [
        ("Ctrl+O", "打开文件"),
        ("Ctrl+K", "命令面板"),
        ("Ctrl+F", "搜索"),
        ("F3", "查找下一个"),
        ("Ctrl+B", "添加书签"),
        ("Ctrl+,", "阅读设置"),
        ("F11", "全屏切换"),
        ("Esc", "关面板 / 关搜索 / 退全屏 / 退出纯净模式"),
        ("Ctrl+Shift+H", "全局：隐藏 / 显示窗口（含网络搜书）"),
        ("Ctrl+Shift+J", "全局：切换纯净模式"),
    ]
    MOUSE = [
        ("鼠标移到窗口顶部 60px", "呼出工具栏"),
        ("鼠标移到窗口底部 70px", "呼出进度栏"),
        ("窗口边缘 / 四角拖拽", "自由缩放窗口"),
        ("窗口宽度小于 820", "工具栏自动折叠到“更多”"),
        ("拖入 TXT / EPUB 文件", "直接打开"),
        ("双击书架封面", "左侧栏查看书籍详情，再开始/继续阅读"),
        ("详情页“← 返回”", "回到进入详情前的分类/书架"),
        ("双击“全部书籍”卡片", "查看全部书籍（不按分类筛选）"),
        ("双击分类封面", "进入该分类的书籍列表"),
        ("右键书架封面", "设置书籍分类 / 新建分类 / 分类管理"),
        ("拖拽书架封面", "调整书籍顺序（蓝色指示线）"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ShortcutsDialog")
        self.setWindowTitle("快捷键")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setModal(True)
        self.setFixedSize(560, 680)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("快捷键与鼠标操作")
        title.setObjectName("ShortcutTitle")
        head.addWidget(title)
        head.addStretch(1)
        close = QToolButton()
        close.setText("✕")
        close.clicked.connect(self.accept)
        head.addWidget(close)
        lay.addLayout(head)

        browser = QTextBrowser()
        browser.setOpenExternalLinks(False)
        browser.setFrameShape(QFrame.NoFrame)
        browser.setStyleSheet("QTextBrowser { background: transparent; border: none; }")
        browser.setHtml(self._build_html())
        lay.addWidget(browser, 1)

        if parent:
            pg = parent.geometry()
            self.move(pg.center().x() - self.width() // 2,
                      pg.center().y() - self.height() // 2)

    def _build_html(self):
        rows = []
        for k, v in self.SHORTCUTS:
            rows.append(
                "<tr>"
                "<td style='padding:6px 14px;color:#60a5fa;font-weight:bold;white-space:nowrap'>%s</td>"
                "<td style='padding:6px 14px'>%s</td>"
                "</tr>" % (k, v)
            )
        mouse_rows = []
        for k, v in self.MOUSE:
            mouse_rows.append(
                "<tr>"
                "<td style='padding:6px 14px;color:#60a5fa;font-weight:bold'>%s</td>"
                "<td style='padding:6px 14px'>%s</td>"
                "</tr>" % (k, v)
            )
        return (
                "<h3 style='margin:4px 0'>键盘</h3>"
                "<table style='border-collapse:collapse'>%s</table>"
                "<h3 style='margin:14px 0 4px 0'>鼠标 / 拖放</h3>"
                "<table style='border-collapse:collapse'>%s</table>"
                "<p style='margin-top:14px;color:#888'>"
                "全局快捷键需要安装 keyboard 库，Windows 上可能需要管理员权限。"
                "</p>"
                % ("".join(rows), "".join(mouse_rows))
        )


class SidePanel(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.main = parent
        self.setObjectName("SidePanel")
        self.current_name = ""
        self.setMinimumWidth(280)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 58, 12, 54)
        lay.setSpacing(8)
        self._lay = lay
        self._compact_margins = None

        head = QHBoxLayout()
        self.title = QLabel("目录")
        self.title.setObjectName("PanelTitle")
        head.addWidget(self.title)
        head.addStretch(1)
        close = QToolButton()
        close.setText("✕")
        close.clicked.connect(self.hide)
        head.addWidget(close)
        lay.addLayout(head)

        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)

        self.toc_list = QListWidget()
        self.toc_list.setTextElideMode(Qt.ElideRight)
        self.toc_list.setWordWrap(False)
        self.bookmark_list = QListWidget()
        self.bookmark_list.setTextElideMode(Qt.ElideRight)
        self.bookmark_list.setWordWrap(False)
        self.recent_list = QListWidget()
        self.recent_list.setTextElideMode(Qt.ElideRight)
        self.recent_list.setWordWrap(False)
        self.shelf_page = ShelfPage()
        self.detail_page = BookDetailPage()

        bm_page = QWidget()
        bm_lay = QVBoxLayout(bm_page)
        bm_lay.setContentsMargins(0, 0, 0, 0)
        bm_lay.setSpacing(6)
        self.add_bm_btn = QPushButton("添加当前书签")
        bm_lay.addWidget(self.add_bm_btn)
        bm_lay.addWidget(self.bookmark_list, 1)
        self.del_bm_btn = QPushButton("删除选中书签")
        bm_lay.addWidget(self.del_bm_btn)

        self.settings_page = SettingsPage()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(self.settings_page)

        self.stack.addWidget(self.toc_list)
        self.stack.addWidget(bm_page)
        self.stack.addWidget(self.recent_list)
        self.stack.addWidget(scroll)
        self.stack.addWidget(self.shelf_page)
        self.stack.addWidget(self.detail_page)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        compact = self.width() < 360
        if compact == self._compact_margins:
            return
        self._compact_margins = compact
        if compact:
            self._lay.setContentsMargins(8, 50, 8, 44)
            self._lay.setSpacing(6)
        else:
            self._lay.setContentsMargins(12, 58, 12, 54)
            self._lay.setSpacing(8)

    def show_page(self, name):
        mapping = {"toc": 0, "bookmark": 1, "recent": 2,
                   "settings": 3, "shelf": 4, "detail": 5}
        titles = {"toc": "目录", "bookmark": "书签", "recent": "最近打开",
                  "settings": "阅读设置", "shelf": "书架", "detail": "书籍详情"}
        self.stack.setCurrentIndex(mapping.get(name, 0))
        self.title.setText(titles.get(name, "目录"))
        self.current_name = name


class SearchBar(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.main = parent
        self.setObjectName("SearchBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 14, 0)
        lay.setSpacing(8)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("输入要查找的内容，回车查找下一个")
        lay.addWidget(self.edit, 1)
        self.count_label = QLabel("")
        self.count_label.setObjectName("SearchCount")
        self.count_label.setMinimumWidth(58)
        self.count_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.count_label)
        self.prev_btn = QToolButton()
        self.prev_btn.setText("上一个")
        self.next_btn = QToolButton()
        self.next_btn.setText("下一个")
        self.close_btn = QToolButton()
        self.close_btn.setText("✕")
        lay.addWidget(self.prev_btn)
        lay.addWidget(self.next_btn)
        lay.addWidget(self.close_btn)
        self.edit.returnPressed.connect(self.main.search_next)
        self.prev_btn.clicked.connect(self.main.search_prev)
        self.next_btn.clicked.connect(self.main.search_next)
        self.close_btn.clicked.connect(self.hide)
        # 输入时高亮当前窗口里所有匹配，并更新 “第 n / 共 m 个”
        self.edit.textChanged.connect(self.main._on_search_text_changed)

    def set_count(self, index, total):
        if total <= 0:
            has_text = bool(self.edit.text().strip())
            self.count_label.setText("无匹配" if has_text else "")
            self.count_label.setStyleSheet(
                "color:#e5534b; font-size:11px;" if has_text else "")
            return
        self.count_label.setText("%d / %d" % (index, total))
        self.count_label.setStyleSheet("font-size:11px;")

    def hideEvent(self, event):
        super().hideEvent(event)
        try:
            self.main._clear_search_highlights()
        except Exception:
            pass


class CommandPalette(QDialog):
    def __init__(self, parent, commands):
        super().__init__(parent)
        self.setObjectName("CommandPalette")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setModal(True)
        self.setFixedSize(560, 400)
        self.commands = commands

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("输入命令，回车执行…")
        lay.addWidget(self.edit)
        self.list = QListWidget()
        lay.addWidget(self.list)

        self.edit.textChanged.connect(self.filter)
        self.edit.returnPressed.connect(self.execute_current)
        self.list.itemDoubleClicked.connect(lambda _: self.execute_current())
        self.filter("")

        if parent:
            pg = parent.geometry()
            self.move(pg.center().x() - self.width() // 2, pg.top() + 120)
        QTimer.singleShot(0, self.edit.setFocus)

    def filter(self, text):
        text = text.strip().lower()
        self.list.clear()
        for name, _ in self.commands:
            if not text or text in name.lower():
                self.list.addItem(name)
        if self.list.count():
            self.list.setCurrentRow(0)

    def execute_current(self):
        item = self.list.currentItem()
        if not item:
            return
        name = item.text()
        for n, cb in self.commands:
            if n == name:
                self.accept()
                cb()
                return


class Toast(QLabel):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAlignment(Qt.AlignCenter)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, text, ms=1800):
        self.setText(text)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(ms)

    def reposition(self):
        p = self.parentWidget()
        if p:
            self.move((p.width() - self.width()) // 2, p.height() - 110)


QSS_TEMPLATE = """
* { font-family: "%(font)s"; }
QWidget { background: %(panel)s; color: %(fg)s; }
#TopBar { background: %(bar)s; border-bottom: 1px solid %(border)s; }
#BottomBar { background: %(bar)s; border-top: 1px solid %(border)s; }
#SearchBar { background: %(bar)s; border-bottom: 1px solid %(border)s; }
#SidePanel { background: %(panel)s; border-right: 1px solid %(border)s; }
QToolButton {
    border: none; padding: 5px 10px; border-radius: 5px;
    background: transparent; color: %(fg)s;
}
QToolButton:hover { background: %(hover)s; }
QToolButton#CloseBtn:hover { background: #e81123; color: white; }
QLabel#BarTitle { font-weight: 600; padding-left: 4px; }
QLabel#PanelTitle { font-weight: 600; font-size: 15px; }
QLabel#ShelfFolder { color: %(fg)s; font-size: 12px; }
QLabel#ShelfCount { color: %(fg)s; font-size: 12px; }
QGroupBox#SourceGroup {
    border: 1px solid %(border)s; border-radius: 8px; margin-top: 10px;
}
QGroupBox#SourceGroup::title {
    subcontrol-origin: margin; left: 10px; padding: 0 4px; color: %(fg)s;
}
QLabel#SourceName { font-size: 13px; }
QLabel#SourceUrl { color: %(scroll)s; font-size: 11px; }
QLabel#SourceNote { color: %(scroll)s; font-size: 11px; }
QLabel#NetStatus, QLabel#NetPageLabel { color: %(scroll)s; font-size: 12px; }
QListWidget#NetResultList {
    background: %(bg)s; border: 1px solid %(border)s; border-radius: 6px;
}
QProgressBar {
    border: 1px solid %(border)s; border-radius: 6px; min-height: 16px;
    background: %(bg)s; color: %(fg)s; text-align: center;
}
QProgressBar::chunk { background: %(accent)s; border-radius: 5px; }
QLabel#ShortcutTitle { font-size: 16px; font-weight: 600; }
QListWidget { border: none; background: transparent; outline: none; }
QListWidget::item { padding: 8px 10px; border-radius: 5px; }
QListWidget::item:selected { background: %(accent)s; color: white; }
QListWidget::item:hover { background: %(hover)s; }
QListWidget#ShelfList { background: transparent; }
QListWidget#ShelfList::item {
    padding: 6px; border-radius: 6px; color: %(fg)s;
}
QListWidget#ShelfList::item:selected {
    background: %(accent)s; color: white;
}
QLineEdit {
    border: 1px solid %(border)s; border-radius: 6px;
    padding: 6px 10px; background: %(bg)s; color: %(fg)s;
}
QComboBox, QSpinBox, QDoubleSpinBox {
    border: 1px solid %(border)s; border-radius: 6px;
    padding: 4px 8px; background: %(bg)s; color: %(fg)s;
}
QPushButton {
    border: 1px solid %(border)s; border-radius: 6px;
    padding: 6px 12px; background: %(bar)s; color: %(fg)s;
}
QPushButton:hover { background: %(hover)s; }
QSlider::groove:horizontal { height: 4px; background: %(border)s; border-radius: 2px; }
QSlider::handle:horizontal {
    width: 12px; margin: -5px 0; border-radius: 6px; background: %(accent)s;
}
QScrollBar:vertical { width: 14px; background: transparent; margin: 0; }
QScrollBar::handle:vertical { background: %(scroll)s; border-radius: 4px; margin-right: 6px; min-height: 20px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { height: 0px; }
QMenu { background: %(panel)s; color: %(fg)s; border: 1px solid %(border)s; }
QMenu::item { padding: 6px 22px; }
QMenu::item:selected { background: %(accent)s; color: white; }
#Toast { background: rgba(0,0,0,0.78); color: white; border-radius: 8px; padding: 8px 16px; }
#CommandPalette { background: %(panel)s; border: 1px solid %(border)s; }
#ShortcutsDialog { background: %(panel)s; }
#BookDetailPage { background: %(panel)s; }
QLabel#DetailTitle { font-size: 18px; font-weight: 600; }
QLabel#DetailMeta { color: %(scroll)s; font-size: 11px; }
QLabel#DetailSection { font-size: 12px; font-weight: 600; }
QTextBrowser#DetailIntro {
    background: %(bg)s; border: 1px solid %(border)s; border-radius: 6px;
    padding: 6px 8px; color: %(fg)s;
}
QListWidget#DetailToc {
    background: %(bg)s; border: 1px solid %(border)s; border-radius: 6px;
}
QPushButton#PrimaryBtn {
    background: %(accent)s; color: white; border: none; border-radius: 6px;
    padding: 7px 16px; font-weight: 600;
}
QPushButton#PrimaryBtn:hover { background: %(accent)s; }
"""


def theme_qss(theme, cfg):
    d = dict(theme)
    d["font"] = cfg["font_family"] or default_font_family()
    return QSS_TEMPLATE % d


class BookDetailPage(QWidget):
    """左侧栏里的书籍详情页（和书架同一套侧栏，不弹独立大窗口）。"""

    action_requested = Signal(str, object)  # 文件路径 / 章节位置（None=按进度继续）
    back_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.book = None
        self.path = ""
        self.meta = {}
        self.is_current = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(6)
        self.back_btn = QPushButton("← 返回")
        self.back_btn.setObjectName("DetailBackBtn")
        self.back_btn.setToolTip("返回进入详情前的书架分类")
        self.back_btn.clicked.connect(self.back_requested.emit)
        head.addWidget(self.back_btn)
        self.title_label = QLabel("书籍详情")
        self.title_label.setObjectName("DetailTitle")
        self.title_label.setWordWrap(True)
        head.addWidget(self.title_label, 1)
        lay.addLayout(head)

        self.meta_label = QLabel("双击书架里的书，或打开一本书后点顶部“详情”")
        self.meta_label.setObjectName("DetailMeta")
        self.meta_label.setWordWrap(True)
        lay.addWidget(self.meta_label)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        lay.addWidget(line)

        self.intro_caption = QLabel("内容简介")
        self.intro_caption.setObjectName("DetailSection")
        lay.addWidget(self.intro_caption)

        self.intro_view = QTextBrowser()
        self.intro_view.setObjectName("DetailIntro")
        self.intro_view.setOpenExternalLinks(False)
        self.intro_view.setMinimumHeight(66)
        self.intro_view.setMaximumHeight(110)
        lay.addWidget(self.intro_view)

        toc_row = QHBoxLayout()
        self.toc_caption = QLabel("目录")
        self.toc_caption.setObjectName("DetailSection")
        toc_row.addWidget(self.toc_caption)
        self.toc_count = QLabel("")
        self.toc_count.setObjectName("DetailMeta")
        toc_row.addWidget(self.toc_count)
        toc_row.addStretch(1)
        lay.addLayout(toc_row)

        self.toc_search = QLineEdit()
        self.toc_search.setObjectName("DetailTocSearch")
        self.toc_search.setPlaceholderText("搜索章节名…")
        self.toc_search.setClearButtonEnabled(True)
        self.toc_search.textChanged.connect(self._filter_toc)
        lay.addWidget(self.toc_search)

        self.toc_list = QListWidget()
        self.toc_list.setObjectName("DetailToc")
        self.toc_list.setTextElideMode(Qt.ElideRight)
        self.toc_list.setWordWrap(False)
        lay.addWidget(self.toc_list, 1)

        self.hint = QLabel("双击章节可直接开始阅读")
        self.hint.setObjectName("DetailMeta")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)

        self.start_btn = QPushButton("开始阅读")
        self.start_btn.setObjectName("PrimaryBtn")
        self.start_btn.setMinimumHeight(30)
        self.start_btn.clicked.connect(lambda: self._start(None))
        self.start_btn.setVisible(False)
        lay.addWidget(self.start_btn)

        self.toc_list.itemDoubleClicked.connect(self._start_chapter)
        self.toc_list.itemClicked.connect(self._on_chapter_selected)

    def set_book(self, book, path, is_current=False):
        self.book = book
        self.path = path
        self.meta = load_book_meta(path)
        self.is_current = is_current
        self._populate()

    def _current_chapter(self, pos):
        return self.book.chapter_index(pos)

    def _populate(self):
        fn_title, fn_author = parse_book_info(os.path.basename(self.path))
        header_title, header_author = extract_book_header(self.book.text)
        title = (self.meta.get("title") or header_title or fn_title
                 or self.book.title or "未命名")
        author = (self.meta.get("author") or header_author or fn_author
                  or self.book.author)

        intro = self.meta.get("intro") or ""
        official = bool(intro)
        if not intro:
            intro, official = extract_book_intro(self.book.text)

        key = safe_key(self.book.path)
        try:
            ratio = float(SETTINGS.value("progress/" + key, 0.0))
        except Exception:
            ratio = 0.0
        try:
            saved_pos = SETTINGS.value("progress/pos/" + key, -1, type=int)
        except Exception:
            saved_pos = -1
        has_progress = ratio > 0.005 or saved_pos > 0
        current_idx = self._current_chapter(saved_pos) if saved_pos > 0 else 0

        size = os.path.getsize(self.path) if os.path.isfile(self.path) else 0
        bits = []
        if author:
            bits.append("作者：%s" % author)
        bits.append("%d 章" % len(self.book.chapters))
        if size:
            bits.append("%.2f MB" % (size / 1048576.0))
        if self.meta.get("status"):
            bits.append(self.meta["status"])
        if self.meta.get("proof"):
            bits.append(self.meta["proof"])
        if self.meta.get("words"):
            bits.append("%s 字" % self.meta["words"])
        if has_progress:
            bits.append("已读 %d%%" % int(min(1.0, max(0.0, ratio)) * 100))
            bits.append("上次读到：%s" % self.book.chapters[current_idx][0])
        self.meta_label.setText("　·　".join(bits))
        self.meta_label.setToolTip(self.path)

        self.title_label.setText(title)
        if official:
            self.intro_caption.setText("内容简介")
            self.intro_view.setPlainText(intro or "暂无简介。")
        elif intro:
            self.intro_caption.setText("简介（前言）")
            self.intro_view.setPlainText(intro)
        else:
            self.intro_caption.setText("内容简介")
            self.intro_view.setPlainText("暂无简介。\n可双击书架书籍或从书源重新下载以补充信息。")

        self._current_idx = current_idx
        self.toc_search.clear()
        self._filter_toc("", select_idx=current_idx)

        if self.is_current:
            self.start_btn.setText("返回阅读")
        else:
            self.start_btn.setText("继续阅读" if has_progress else "开始阅读")
        self.start_btn.setVisible(True)

    def _filter_toc(self, text, select_idx=None):
        if self.book is None:
            self.toc_list.clear()
            self.toc_count.setText("")
            return
        keyword = (text or "").strip().lower()
        if select_idx is None and not keyword:
            select_idx = getattr(self, "_current_idx", 0)
        self.toc_list.clear()
        total = len(self.book.chapters)
        matched = 0
        for i, (name, _pos) in enumerate(self.book.chapters):
            if keyword and keyword not in name.lower():
                continue
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, i)
            item.setToolTip("双击从「%s」开始阅读" % name)
            self.toc_list.addItem(item)
            matched += 1
        if keyword:
            self.toc_count.setText("匹配 %d / %d 章" % (matched, total))
        else:
            self.toc_count.setText("共 %d 章" % total)
        if select_idx is not None and 0 <= select_idx < self.toc_list.count():
            self.toc_list.setCurrentRow(select_idx)
            self.toc_list.scrollToItem(self.toc_list.item(select_idx),
                                       QAbstractItemView.PositionAtCenter)
        elif keyword and matched:
            self.toc_list.setCurrentRow(0)
        if keyword:
            self.hint.setText("搜索到 %d 章，双击可直接开始" % matched
                              if matched else "没有匹配的章节")
        else:
            self.hint.setText("双击章节可直接开始阅读")

    def _on_chapter_selected(self, item):
        idx = item.data(Qt.UserRole)
        if isinstance(idx, int) and self.book and 0 <= idx < len(self.book.chapters):
            self.hint.setText("已选择：%s（双击可直接开始）" % self.book.chapters[idx][0])

    def _start_chapter(self, item):
        idx = item.data(Qt.UserRole)
        if not isinstance(idx, int) or not self.book or not (
                0 <= idx < len(self.book.chapters)):
            return
        self._start(self.book.chapters[idx][1])

    def _start(self, pos):
        if not self.book or not self.path:
            return
        self.action_requested.emit(self.path, pos)


class FirstRunDialog(QDialog):
    """首次运行引导：选书架/下载目录和主题，说明网络书源。"""

    def __init__(self, parent=None, cfg=None):
        super().__init__(parent)
        cfg = cfg or {}
        self.setObjectName("FirstRunDialog")
        self.setWindowTitle("欢迎使用 %s %s" % (APP_NAME, APP_VERSION))
        self.setMinimumWidth(540)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        title = QLabel("欢迎使用 %s %s" % (APP_NAME, APP_VERSION))
        title.setObjectName("DetailTitle")
        lay.addWidget(title)

        desc = QLabel(
            "把 TXT / EPUB 拖进窗口即可阅读。\n"
            "下面先选一下书架（也是网络下载的保存位置），之后可随时在「设置」里改。")
        desc.setWordWrap(True)
        lay.addWidget(desc)

        form = QFormLayout()
        form.setSpacing(10)
        self.folder_edit = QLineEdit(default_shelf_dir())
        browse = QPushButton("选择…")
        browse.clicked.connect(self._choose_folder)
        folder_row = QHBoxLayout()
        folder_row.setSpacing(6)
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(browse)
        form.addRow("书架 / 下载目录", folder_row)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("日间", "day")
        self.theme_combo.addItem("夜间", "night")
        self.theme_combo.addItem("护眼", "sepia")
        idx = self.theme_combo.findData(cfg.get("theme", "night"))
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)
        form.addRow("阅读主题", self.theme_combo)
        lay.addLayout(form)

        note = QLabel(
            "说明：\n"
            "· 网络搜书需要联网，站点偶尔会失效：可在「设置 → 检测全部书源」一键检查；\n"
            "· 搬山人会自动跟随“回家的路”匹配可用站点；\n"
            "· 全局热键 Ctrl+Shift+H / Ctrl+Shift+J 在部分机器上需要管理员权限运行。")
        note.setWordWrap(True)
        note.setObjectName("SourceNote")
        lay.addWidget(note)

        btns = QHBoxLayout()
        btns.addStretch(1)
        skip_btn = QPushButton("以后再说")
        skip_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("开始使用")
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(self.accept)
        btns.addWidget(skip_btn)
        btns.addWidget(ok_btn)
        lay.addLayout(btns)

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "选择书架 / 下载目录",
            self.folder_edit.text() or default_shelf_dir())
        if folder:
            self.folder_edit.setText(folder)

    def folder(self):
        return self.folder_edit.text().strip() or default_shelf_dir()

    def theme(self):
        return self.theme_combo.currentData()


class MainWindow(QWidget):
    global_toggle_signal = Signal()
    global_camo_signal = Signal()

    TOP_HOT_PX = 60
    BOTTOM_HOT_PX = 70
    EDGE_PX = 8
    CORNER_PX = 10

    # 分窗口渲染：只把当前阅读位置附近的若干“段”放进 QTextDocument。
    # 普通书里一段=一章（8 章通常只有几万字）；没有章节标记或单章超长时，
    # Book 会按字数切段，保证窗口大小始终有上限。
    WINDOW_SEGMENTS = 8
    WINDOW_EDGE_SEGMENTS = 4
    WINDOW_SHIFT_COOLDOWN = 0.5

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Microsoft Word - 文档1")
        # WindowMinimizeButtonHint 在 Windows 上会补上 WS_MINIMIZEBOX，
        # 这是“点击任务栏图标最小化”的前提；FramelessWindowHint 仍保持无边框外观。
        self.setWindowFlags(
            Qt.Window
            | Qt.FramelessWindowHint
            | Qt.WindowMinimizeButtonHint
            | Qt.WindowStaysOnTopHint
            | Qt.NoDropShadowWindowHint
        )
        self.setMinimumSize(MIN_W, MIN_H)
        self.setAcceptDrops(True)

        self.cfg = load_cfg()
        self.book = None
        self.bookmarks = []
        self._slider_drag = False
        self._slider_pending = 0
        self._window_start_seg = 0
        self._window_end_seg = 0
        self._window_start_pos = 0
        self._window_end_pos = 0
        self._window_loading = False
        self._window_shift_until = 0.0
        self._window_seq = 0
        self._toc_current_idx = -1
        self._shortcuts = []
        self._camouflage = False
        self._stealth_armed = False
        self._stealth_hidden = False
        self._stealth_rects = []
        self._saved_title = "Microsoft Word - 文档1"
        self._drag_start = None
        self._resize_anchor_pos = None
        self._resize_seq = 0
        self._hotkeys = []
        self._hotkey_error = ""
        self._active_theme = None
        self._net_dialog = None
        self._detail_path = ""
        self._detail_from_shelf = False
        self._detail_return_filter = ""
        self._hidden_aux = []
        self._shelf_scan_thread = None
        self._shelf_scan_seq = 0
        self._shelf_entries = []
        self._shelf_populate_seq = 0
        self._shelf_orphan_threads = []

        self.reader = ReaderView(self)
        self.reader.setGeometry(0, 0, self.width(), self.height())
        self.reader.setPlainText(WELCOME)

        self.top_bar = OverlayBar(self)
        self.bottom_bar = BottomBar(self)
        self.search_bar = SearchBar(self)
        self.search_hl_timer = QTimer(self)
        self.search_hl_timer.setSingleShot(True)
        self.search_hl_timer.setInterval(180)
        self.search_hl_timer.timeout.connect(self._refresh_search_highlights)
        self.side_panel = SidePanel(self)
        self.toast = Toast(self)

        self.handles = []
        for edges in ("left", "right", "top", "bottom",
                      "top-left", "top-right", "bottom-left", "bottom-right"):
            self.handles.append(ResizeHandle(self, edges))

        self.scrollbar_timer = QTimer(self)
        self.scrollbar_timer.setSingleShot(True)
        self.scrollbar_timer.timeout.connect(self._hide_scrollbar)

        # 滚动停止 2 秒后落盘；切章、关闭窗口时再立即补存
        self.progress_save_timer = QTimer(self)
        self.progress_save_timer.setSingleShot(True)
        self.progress_save_timer.setInterval(2000)
        self.progress_save_timer.timeout.connect(self.save_progress)

        # 字体/行距重排会改变滚动条像素位置；先记住绝对位置，等重排稳定后再对齐
        self._style_anchor_abs = None
        self._style_loading = False
        self._style_generation = 0
        self._applied_layout = None
        self.style_restore_timer = QTimer(self)
        self.style_restore_timer.setSingleShot(True)
        self.style_restore_timer.setInterval(250)
        self.style_restore_timer.timeout.connect(self._finish_style_restore)

        self.geometry_timer = QTimer(self)
        self.geometry_timer.setSingleShot(True)
        self.geometry_timer.setInterval(400)
        self.geometry_timer.timeout.connect(self._save_geometry)

        self.toc_refresh_timer = QTimer(self)
        self.toc_refresh_timer.setSingleShot(True)
        self.toc_refresh_timer.setInterval(1000)
        self.toc_refresh_timer.timeout.connect(self._refresh_toc_if_visible)

        self.hover_timer = QTimer(self)
        self.hover_timer.setInterval(80)
        self.hover_timer.timeout.connect(self._update_overlays)
        self.hover_timer.start()

        # 隐身模式：与悬浮栏/纯净模式的计时器独立，开启设置后才启动
        self.stealth_timer = QTimer(self)
        self.stealth_timer.setInterval(120)
        self.stealth_timer.timeout.connect(self._check_stealth_hide)

        self._connect_signals()
        self.side_panel.settings_page.set_values(self.cfg)
        self._create_shortcuts()
        self.apply_theme(False)

        geo = SETTINGS.value("window/geometry")
        restored = False
        if geo:
            try:
                restored = self.restoreGeometry(geo)
            except Exception:
                restored = False
        if not restored:
            self.resize(DEFAULT_W, DEFAULT_H)
        if self.width() < MIN_W or self.height() < MIN_H:
            self.resize(max(MIN_W, self.width()), max(MIN_H, self.height()))
        if SETTINGS.value("window/maximized", False, type=bool):
            self.showMaximized()

        self.build_recent()

        self.top_bar.hide()
        self.bottom_bar.hide()
        self.side_panel.hide()
        self.search_bar.hide()

        folder = SETTINGS.value("shelf/folder", "", type=str)
        if folder and os.path.isdir(folder):
            self.show_panel("shelf")

        self.global_toggle_signal.connect(self.toggle_visibility)
        self.global_camo_signal.connect(self.toggle_camouflage)
        self.setup_global_hotkey()
        self._apply_stealth_setting()

        if not HAS_KEYBOARD:
            QTimer.singleShot(800, self._notify_missing_keyboard)

    def _notify_missing_keyboard(self):
        """说明“哪个解释器没装”。

        常见情况：系统 Python 里装过 keyboard，但程序实际跑在项目 .venv 里，
        venv 默认不继承全局 site-packages，所以看起来像“以前装了现在没了”。
        """
        log_note("keyboard 库不可用，当前解释器：%s" % sys.executable)
        self.toast.show_message(
            "全局快捷键不可用：当前解释器没装 keyboard（%s）\n"
            "Ctrl+K 命令面板 → “全局快捷键状态”可查看解决办法" % sys.executable,
            6000)

    def ensure_visible(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        geo = self.frameGeometry()
        if not avail.intersects(geo):
            self.move(
                avail.center().x() - self.width() // 2,
                avail.center().y() - self.height() // 2,
            )

    def restore_from_second_instance(self):
        """第二个实例启动时，把已经在跑的窗口唤回前台（含网络搜书窗）。"""
        self._stealth_hidden = False
        self._stealth_rects = []
        if not self.isVisible():
            self.show()
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
            self.showNormal()
        self.ensure_visible()
        self.raise_()
        self.activateWindow()
        dlg = self._net_dialog
        if dlg is not None:
            try:
                if dlg.isMinimized():
                    dlg.showNormal()
                dlg.show()
                dlg.raise_()
            except RuntimeError:
                self._net_dialog = None

    def _panel_width(self):
        try:
            want = int(self.cfg.get("panel_width", 0))
        except Exception:
            want = 0
        if want <= 0:
            # 自动：跟随窗口宽度，太窄时收缩
            return max(300, min(460, self.width() - 180))
        return max(280, min(620, self.width() - 180, want))

    def _theme_with_brightness(self, base):
        theme = dict(base)
        fg = compute_fg(theme, self.cfg.get("text_brightness", 50))
        theme["fg"] = fg.name()
        bg = compute_bg(theme, self.cfg.get("bg_purity", 0))
        theme["bg"] = bg.name()
        return theme

    def _pure_theme(self):
        return self._theme_with_brightness(THEMES[self.cfg["theme"]])

    def _raise_handles(self):
        if self.isMaximized() or self.isFullScreen() or self.is_camouflage():
            return
        for h in self.handles:
            if h.isVisible():
                h.raise_()

    def _update_overlays(self):
        if (not self.isVisible()
                or self.isMinimized()
                or self.is_camouflage()):
            if self.top_bar.isVisible():
                self.top_bar.hide()
            if self.bottom_bar.isVisible():
                self.bottom_bar.hide()
            self._raise_handles()
            return

        pos = self.mapFromGlobal(QCursor.pos())
        inside = 0 <= pos.x() < self.width() and 0 <= pos.y() < self.height()
        if not inside:
            if self.top_bar.isVisible():
                self.top_bar.hide()
            if self.bottom_bar.isVisible():
                self.bottom_bar.hide()
            self._raise_handles()
            return

        in_top = pos.y() < self.TOP_HOT_PX or self.top_bar.underMouse()
        in_bottom = pos.y() > self.height() - self.BOTTOM_HOT_PX or self.bottom_bar.underMouse()

        if in_top:
            if not self.top_bar.isVisible():
                self.top_bar.show()
            self.top_bar.raise_()
        else:
            if self.top_bar.isVisible():
                self.top_bar.hide()

        if in_bottom:
            if not self.bottom_bar.isVisible():
                self.bottom_bar.show()
            self.bottom_bar.raise_()
        else:
            if self.bottom_bar.isVisible():
                self.bottom_bar.hide()

        self._raise_handles()

    def _connect_signals(self):
        self.reader.verticalScrollBar().valueChanged.connect(self.update_status)
        self.reader.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.reader.user_scrolled.connect(self._on_user_scroll)
        self.reader.verticalScrollBar().actionTriggered.connect(
            lambda _action: self._on_user_scroll(0))
        self.reader.verticalScrollBar().sliderMoved.connect(
            lambda _value: self._on_user_scroll(0))
        self.bottom_bar.progress_slider.sliderPressed.connect(self._slider_pressed)
        self.bottom_bar.progress_slider.sliderReleased.connect(self._slider_released)
        self.bottom_bar.progress_slider.valueChanged.connect(self._slider_changed)

        self.side_panel.toc_list.itemClicked.connect(self.on_toc_clicked)
        self.side_panel.bookmark_list.itemClicked.connect(self.on_bookmark_clicked)
        self.side_panel.recent_list.itemClicked.connect(self.on_recent_clicked)
        self.side_panel.add_bm_btn.clicked.connect(self.add_bookmark)
        self.side_panel.del_bm_btn.clicked.connect(self.delete_bookmark)
        self.side_panel.settings_page.changed.connect(self.on_settings_changed)
        self.side_panel.settings_page.window_size_changed.connect(self._apply_window_size)
        self.side_panel.settings_page.reload_requested.connect(self.reload_current_book)
        self.side_panel.settings_page.about_requested.connect(self.show_about)
        self.side_panel.settings_page.update_requested.connect(
            lambda: self.start_update_check(silent=False))

        sp = self.side_panel.shelf_page
        sp.folder_changed.connect(self.build_shelf)
        sp.rescan.connect(self.build_shelf)
        sp.open_book.connect(
            lambda path: self.show_book_detail(path, from_shelf=True))
        sp.category_changed.connect(self.set_shelf_category)
        sp.category_renamed.connect(self.rename_shelf_category)
        sp.category_deleted.connect(self.delete_shelf_category)
        sp.clear_cache.connect(self.clear_shelf_cache)
        self.side_panel.detail_page.action_requested.connect(self._on_detail_start)
        self.side_panel.detail_page.back_requested.connect(self._on_detail_back)

    def _apply_window_size(self, w, h):
        w = max(MIN_W, min(2560, w))
        h = max(MIN_H, min(1600, h))
        if self.isMaximized():
            self.showNormal()
        if self.isFullScreen():
            self.showNormal()
        self.resize(w, h)
        self._save_geometry()

    def _create_shortcuts(self):
        def sc(key, slot, app=False):
            s = QShortcut(QKeySequence(key), self)
            if app:
                s.setContext(Qt.ApplicationShortcut)
            s.activated.connect(slot)
            self._shortcuts.append(s)
            return s

        sc("Ctrl+O", self.open_file_dialog)
        sc("Ctrl+K", self.show_command_palette)
        sc("Ctrl+F", self.show_search)
        sc("F3", self.search_next)
        sc("Ctrl+B", self.add_bookmark, app=True)
        sc("Ctrl+,", lambda: self.show_panel("settings"))
        sc("F11", self.toggle_fullscreen)
        sc("Esc", self.on_escape)
        # 没有 keyboard 库时，至少保证窗口在本程序前台（含网络搜书窗口）时热键可用
        if not HAS_KEYBOARD:
            sc("Ctrl+Shift+H", self.toggle_visibility, app=True)
            sc("Ctrl+Shift+J", self.toggle_camouflage, app=True)

    def scan_shelf_folder(self, folder, max_files=500):
        return scan_shelf_files(folder, max_files)

    def build_shelf(self):
        sp = self.side_panel.shelf_page
        folder = SETTINGS.value("shelf/folder", "", type=str)
        self._shelf_scan_seq += 1
        seq = self._shelf_scan_seq
        self._shelf_populate_seq = seq
        sp.list.clear()
        self._shelf_entries = []

        old = self._shelf_scan_thread
        if old is not None and old.isRunning():
            old.cancel()
            self._shelf_scan_thread = None
            _orphan_qthread(old, 200)

        if folder:
            sp.folder_label.setText("文件夹：%s" % folder)
        else:
            sp.folder_label.setText("未设置文件夹")

        if not folder or not os.path.isdir(folder):
            sp.count_label.setText("未设置文件夹" if not folder else "文件夹不可用")
            return

        sp.count_label.setText("正在扫描书架…")
        thread = ShelfScanThread(folder, seq, 500, self)
        thread.done.connect(self._on_shelf_scan_done)
        thread.finished.connect(lambda t=thread: self._on_shelf_thread_finished(t))
        self._shelf_scan_thread = thread
        thread.start()

    def _on_shelf_thread_finished(self, thread):
        if self._shelf_scan_thread is thread:
            self._shelf_scan_thread = None

    def _stop_shelf_scan(self):
        thread = self._shelf_scan_thread
        self._shelf_scan_thread = None
        if thread is None:
            return
        thread.cancel()
        _orphan_qthread(thread, 1200)

    def _on_shelf_scan_done(self, seq, entries):
        if seq != self._shelf_scan_seq:
            return
        self._shelf_entries = entries
        self._shelf_populate_seq = seq
        sp = self.side_panel.shelf_page
        sp.refresh_categories(entries)
        if not entries:
            folder = SETTINGS.value("shelf/folder", "", type=str)
            sp.count_label.setText("没有找到 TXT / EPUB 文件" if folder else "未设置文件夹")
            return
        sp.count_label.setText("正在加载 0 / %d…" % len(entries))

        saved_order = []
        try:
            saved_order = json.loads(SETTINGS.value("shelf/order", "[]"))
        except Exception:
            pass
        by_path = {e["path"]: e for e in entries}
        ordered = []
        for p in saved_order:
            if p in by_path:
                ordered.append(by_path.pop(p))
        ordered.extend(by_path.values())
        self._shelf_ordered_entries = ordered
        self._shelf_populate_index = 0
        QTimer.singleShot(0, lambda: self._populate_shelf_batch(seq))

    def _populate_shelf_batch(self, seq):
        if seq != self._shelf_populate_seq:
            return
        sp = self.side_panel.shelf_page
        ordered = getattr(self, "_shelf_ordered_entries", [])
        start = self._shelf_populate_index
        end = min(len(ordered), start + 30)
        for entry in ordered[start:end]:
            path = entry["path"]
            title = entry.get("title") or os.path.basename(path)
            author = entry.get("author", "")

            key = safe_key(path)
            has_progress = SETTINGS.contains("progress/" + key)
            try:
                ratio = float(SETTINGS.value("progress/" + key, 0.0))
            except Exception:
                ratio = 0.0

            lines = [title]
            if author:
                lines.append(author)
            if has_progress:
                pct = max(0.0, min(100.0, ratio * 100.0))
                if pct >= 99.95:
                    lines.append("已读完")
                elif pct < 0.05:
                    lines.append("已读 0.0%")
                else:
                    lines.append("已读 %.1f%%" % pct)
            category = str(entry.get("category") or "").strip()
            base_text = "\n".join(lines)
            if category:
                lines.append("分类：%s" % category)

            item = QListWidgetItem("\n".join(lines))
            item.setData(Qt.UserRole, path)
            item.setData(Qt.UserRole + 1, category)
            item.setData(Qt.UserRole + 2, base_text)
            item.setToolTip("%s\n分类：%s" % (path, category or "未分类"))
            pix = QPixmap()
            if entry.get("cover") and pix.loadFromData(entry["cover"], "PNG"):
                icon = QIcon(pix)
            else:
                icon = QIcon(make_cover(title, 72, 100))
            item.setIcon(icon)
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            sp.list.addItem(item)
            sp.apply_item_filter(item)

        self._shelf_populate_index = end
        if end < len(ordered):
            sp.count_label.setText("正在加载 %d / %d…" % (end, len(ordered)))
            QTimer.singleShot(0, lambda: self._populate_shelf_batch(seq))
        else:
            sp.refresh_categories(self._shelf_entries)

    def set_shelf_category(self, path, category):
        category = (category or "").strip()
        save_book_shelf_category(path, category)
        for entry in self._shelf_entries:
            if entry.get("path") == path:
                entry["category"] = category
                break
        sp = self.side_panel.shelf_page
        sp.update_item_category(path, category)
        sp.refresh_categories(self._shelf_entries)

    def rename_shelf_category(self, old, new):
        old = (old or "").strip()
        new = (new or "").strip()
        if not old or not new or old == new:
            return
        self.side_panel.shelf_page.rename_category_name(old, new)
        for entry in self._shelf_entries:
            if str(entry.get("category") or "").strip() == old:
                entry["category"] = new
                save_book_shelf_category(entry["path"], new)
        sp = self.side_panel.shelf_page
        for i in range(sp.list.count()):
            item = sp.list.item(i)
            if str(item.data(Qt.UserRole + 1) or "").strip() == old:
                sp.update_item_category(item.data(Qt.UserRole), new)
        sp.refresh_categories(self._shelf_entries)

    def delete_shelf_category(self, name):
        name = (name or "").strip()
        if not name:
            return
        self.side_panel.shelf_page.remove_category_name(name)
        for entry in self._shelf_entries:
            if str(entry.get("category") or "").strip() == name:
                entry["category"] = ""
                save_book_shelf_category(entry["path"], "")
        sp = self.side_panel.shelf_page
        for i in range(sp.list.count()):
            item = sp.list.item(i)
            if str(item.data(Qt.UserRole + 1) or "").strip() == name:
                sp.update_item_category(item.data(Qt.UserRole), "")
        sp.refresh_categories(self._shelf_entries)

    def clear_shelf_cache(self):
        folder = SETTINGS.value("shelf/folder", "", type=str)
        if not folder:
            self.toast.show_message("还没有设置书架文件夹")
            return
        self._stop_shelf_scan()
        removed = clear_shelf_caches(folder)
        self.toast.show_message(
            "已清空缓存（%d 个封面文件），正在重新扫描…" % removed, 3000)
        self.build_shelf()

    def _schedule_progress_save(self):
        if self.book:
            self.progress_save_timer.start()

    def _on_scroll(self):
        if self._window_loading:
            return
        self._schedule_progress_save()
        if self.is_camouflage():
            return
        self.reader.set_scrollbar_visible(True)
        self.scrollbar_timer.start(1200)

    def _on_user_scroll(self, direction=0):
        """只在用户滚轮/拖滚动条时换窗；程序重排触发的 setValue 不换。"""
        if self._window_loading:
            return
        self._cancel_style_restore()
        self._maybe_shift_window(direction)

    def _hide_scrollbar(self):
        self.reader.set_scrollbar_visible(False)

    def setup_global_hotkey(self):
        if HAS_KEYBOARD:
            for hk in self._hotkeys:
                try:
                    keyboard.remove_hotkey(hk)
                except Exception:
                    pass
        self._hotkeys.clear()
        self._hotkey_error = ""

        if not HAS_KEYBOARD:
            self._hotkey_error = "未安装 keyboard 库"
            return

        try:
            self._hotkeys.append(
                keyboard.add_hotkey("ctrl+shift+h", self._global_toggle_visibility)
            )
            self._hotkeys.append(
                keyboard.add_hotkey("ctrl+shift+j", self._global_toggle_camo)
            )
        except Exception as e:
            self._hotkey_error = str(e)
            self.toast.show_message(
                "全局快捷键注册失败，请尝试管理员权限运行", 4000)

    def show_hotkey_status(self):
        lines = []
        lines.append("keyboard 库：%s" % ("已安装" if HAS_KEYBOARD else "未安装"))
        lines.append("当前解释器：%s" % sys.executable)
        lines.append("已注册热键：%d 个" % len(self._hotkeys))
        if self._hotkey_error:
            lines.append("最近错误：%s" % self._hotkey_error)
        lines.append("")
        if not HAS_KEYBOARD:
            # venv 不继承全局 site-packages，装在别处的 keyboard 在这里看不到
            lines.append("解决办法：给当前解释器装库，然后重启本程序：")
            lines.append("\"%s\" -m pip install keyboard" % sys.executable)
            lines.append("（若你确定装过，多半是装到了另一个 Python 环境里，"
                         "上面的路径就是本程序实际使用的环境）")
            lines.append("")
        lines.append("如果热键无效，请检查：")
        lines.append("1. 终端是否以管理员身份运行")
        lines.append("2. 输入法是否切换到英文")
        lines.append("3. 杀毒软件是否拦截键盘钩子")
        lines.append("4. 是否有其他软件占用 Ctrl+Shift+H / J")
        QMessageBox.information(self, "全局快捷键状态", "\n".join(lines))

    def _global_toggle_visibility(self):
        self.global_toggle_signal.emit()

    def _global_toggle_camo(self):
        self.global_camo_signal.emit()

    def open_net_search(self):
        """打开网络搜书（单实例、非模态）：老板键可连同它一起隐藏，下载不中断。"""
        if not self.isVisible():
            return  # 老板键隐藏期间不要把窗口又弹出来
        if self._net_dialog is None:
            source = SETTINGS.value("cfg/book_source", "bqg9", type=str)
            # 不设 owner：Windows 上被 owner 拥有的窗口没有任务栏按钮，
            # 最小化会缩成悬在桌面上的小条；独立顶层窗口才能正常最小化到任务栏。
            dlg = OnlineSearchDialog(None, source)
            dlg._owner_window = self
            dlg.setModal(False)
            # 用普通顶层 Window（不是 Dialog）：Windows 才会给任务栏按钮，最小化不会缩成小条；
            # 主窗口置顶，所以这里也置顶，避免被压在下面。
            dlg.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                               | Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint
                               | Qt.WindowStaysOnTopHint)
            dlg.setAttribute(Qt.WA_DeleteOnClose, True)
            dlg.finished.connect(lambda *_: setattr(self, "_net_dialog", None))
            self._net_dialog = dlg
        dlg = self._net_dialog
        if dlg.isMinimized():
            dlg.setWindowState(dlg.windowState() & ~Qt.WindowMinimized)
            dlg.showNormal()
        else:
            dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _visible_top_windows(self):
        """本程序当前可见的独立窗口（不包含主窗口自身）。"""
        out = []
        for w in QApplication.topLevelWidgets():
            if w is self or not w.isWindow():
                continue
            if (int(w.windowType()) & 0xFF) in (int(Qt.Popup), int(Qt.ToolTip)):
                continue  # 下拉框、提示气泡这种瞬时窗口不参与
            try:
                if w.isVisible():
                    out.append(w)
            except RuntimeError:
                continue
        return out

    def _hide_aux_windows(self):
        windows = self._visible_top_windows()
        for w in windows:
            try:
                w.hide()
            except RuntimeError:
                pass
        return windows

    def _restore_aux_windows(self):
        windows = self._hidden_aux
        self._hidden_aux = []
        for w in windows:
            try:
                w.show()
                w.raise_()
            except RuntimeError:
                continue

    def _cursor_inside_app(self):
        """鼠标是否落在本程序的任一可见窗口上（主窗、侧栏、菜单、对话框都算）。

        不能用 QApplication.widgetAt：它按屏幕最顶层窗口判断，输入法候选框、
        提示气泡或其它置顶窗口盖在我们窗口上时会返回 None，会把“正在输入”
        误判成“鼠标离开了窗口”。这里改为直接比较各可见顶层窗口的几何范围。
        """
        try:
            pos = QCursor.pos()
        except Exception:
            return False
        try:
            for w in QApplication.topLevelWidgets():
                if not w.isWindow() or not w.isVisible() or w.isMinimized():
                    continue
                if w.frameGeometry().contains(pos):
                    return True
        except Exception:
            pass
        return False

    def _has_global_hotkey(self):
        return bool(HAS_KEYBOARD and self._hotkeys)

    def _apply_stealth_setting(self, notify=False):
        """按设置启停隐身计时器；没有全局热键时不允许开启，避免窗口藏起来叫不回。"""
        want = bool(self.cfg.get("stealth_hide", False))
        if want and not self._has_global_hotkey():
            self.cfg["stealth_hide"] = False
            save_cfg(self.cfg)
            self.side_panel.settings_page.set_values(self.cfg)
            log_note("隐身模式不可用：没有已注册的全局热键，已关闭")
            if notify:
                QMessageBox.warning(
                    self, "无法开启隐身模式",
                    "隐身模式隐藏后只能靠全局热键 Ctrl+Shift+H 唤回，"
                    "但当前全局热键不可用。\n\n"
                    "请先安装 keyboard 库并以管理员身份运行；"
                    "可在 Ctrl+K → “全局快捷键状态”查看原因。")
            want = False
        self._stealth_armed = self.isVisible() and self._cursor_inside_app()
        self._stealth_hidden = False
        self._stealth_rects = []
        if want:
            if not self.stealth_timer.isActive():
                self.stealth_timer.start()
        else:
            self.stealth_timer.stop()

    def _cursor_in_stealth_rect(self):
        if not self._stealth_rects:
            return False
        try:
            pos = QCursor.pos()
        except Exception:
            return False
        return any(rect.contains(pos) for rect in self._stealth_rects)

    def _check_stealth_hide(self):
        """隐身模式：鼠标移出窗口就隐藏，移回原窗口区域就恢复显示。"""
        if not self.cfg.get("stealth_hide", False):
            return
        if self._stealth_hidden:
            if self._cursor_in_stealth_rect():
                self._restore_stealth()
            return
        if not self.isVisible() or self.isMinimized():
            return
        if QApplication.mouseButtons() != Qt.NoButton:
            return  # 拖拽窗口/拖滚动条时鼠标可能压到窗口外，先不隐身
        if self._cursor_inside_app():
            self._stealth_armed = True
            return
        if not self._stealth_armed:
            # 刚被热键或双击程序唤出、或刚从最小化恢复：等鼠标进来过一次再启用
            return
        self._stealth_armed = False
        popup = QApplication.activePopupWidget()
        if popup is not None:
            try:
                popup.close()
            except Exception:
                pass
        self.hide_stealth()

    def hide_stealth(self):
        """隐身隐藏：主窗和网络搜书等附属窗一起藏起来（任务栏/Alt+Tab 都会消失）。"""
        if not self.isVisible():
            return
        # 记录主窗和附属窗各自的矩形：鼠标移回任意一个（如网络搜书对话框）都恢复
        aux = self._visible_top_windows()
        self._stealth_rects = [QRect(self.frameGeometry())]
        self._stealth_rects.extend(QRect(w.frameGeometry()) for w in aux)
        self._stealth_hidden = True
        self._stealth_armed = False
        self.save_progress()
        # 网络搜书等独立窗口一起隐藏，线程和下载继续在后台跑
        self._hidden_aux = self._hide_aux_windows()
        self.hide()

    def _restore_stealth(self):
        """鼠标回到隐藏前的窗口区域：恢复显示（不抢焦点）。"""
        self._stealth_hidden = False
        self._stealth_rects = []
        self.show()
        self.raise_()
        self._restore_aux_windows()
        self._stealth_armed = True

    def toggle_visibility(self):
        if self.isVisible():
            self.save_progress()
            # 网络搜书等独立窗口一起隐藏，线程和下载继续在后台跑
            self._hidden_aux = self._hide_aux_windows()
            self.hide()
        else:
            self._stealth_hidden = False
            self._stealth_rects = []
            self.show()
            self.raise_()
            self.activateWindow()
            self._restore_aux_windows()
            self._stealth_armed = False

    def show_shortcuts(self):
        ShortcutsDialog(self).exec()

    def toggle_camouflage(self):
        self._camouflage = not self._camouflage
        if self._camouflage:
            self._enter_camouflage()
        else:
            self._exit_camouflage()

    def _reader_top_local_pos(self):
        """当前视口顶部那一行在“当前窗口文档”里的位置。"""
        if not self.book:
            return 0
        top_left = self.reader.viewport().contentsRect().topLeft() + QPoint(5, 5)
        cursor = self.reader.cursorForPosition(top_left)
        cursor.movePosition(QTextCursor.StartOfLine)
        max_pos = max(0, self.reader.document().characterCount() - 1)
        return max(0, min(cursor.position(), max_pos))

    def _reader_top_pos(self):
        """当前视口顶部对应的全书字符位置（绝对位置）。"""
        if not self.book:
            return -1
        pos = self._window_start_pos + self._reader_top_local_pos()
        return max(0, min(pos, max(0, len(self.book.text) - 1)))

    def _current_abs_pos(self):
        return max(0, self._reader_top_pos())

    def _book_saved_pos(self, book):
        if book is None:
            return 0
        key = safe_key(book.path)
        try:
            if SETTINGS.contains("progress/pos/" + key):
                pos = SETTINGS.value("progress/pos/" + key, -1, type=int)
                if pos is not None and int(pos) >= 0:
                    return max(0, min(int(pos), max(0, len(book.text) - 1)))
            ratio = float(SETTINGS.value("progress/" + key, 0.0))
        except Exception:
            ratio = 0.0
        ratio = max(0.0, min(1.0, ratio))
        return int(ratio * max(0, len(book.text) - 1))

    def _load_window(self, anchor_abs):
        """只把 anchor 附近的若干段装进 QTextDocument，内存不再随全书增长。"""
        if not self.book or not self.book.text or not self.book.segments:
            return
        segments = self.book.segments
        total = len(segments)
        text_len = len(self.book.text)
        anchor = max(0, min(int(anchor_abs), max(0, text_len - 1)))
        seg = self.book.segment_index(anchor)
        max_start = max(0, total - self.WINDOW_SEGMENTS)
        start = max(0, min(seg - self.WINDOW_EDGE_SEGMENTS, max_start))
        end = min(total, start + self.WINDOW_SEGMENTS)
        if end <= start:
            start, end = 0, total
        # 第一章之前可能还有书名/作者/简介；第一窗口从文件头开始，避免丢前言
        start_pos = 0 if start == 0 else max(0, segments[start][0])
        end_pos = segments[end][0] if end < total else text_len
        if end_pos <= start_pos:
            end_pos = text_len

        self._window_loading = True
        self._window_shift_until = time.time() + self.WINDOW_SHIFT_COOLDOWN
        self._window_seq += 1
        seq = self._window_seq
        self._window_start_seg = start
        self._window_end_seg = end
        self._window_start_pos = start_pos
        self._window_end_pos = end_pos
        try:
            self.reader.setPlainText(self.book.text[start_pos:end_pos])
            self.apply_reader_style(False)
            local = max(0, min(anchor - start_pos,
                               max(0, self.reader.document().characterCount() - 1)))
            self.reader.align_pos_to_top(local)
            QTimer.singleShot(0, lambda p=local, s=seq: self._align_window_local(p, s))
            QTimer.singleShot(60, lambda p=local, s=seq: self._align_window_local(p, s))
        finally:
            self._window_loading = False
        self.update_status()
        if hasattr(self, "search_bar"):
            self._refresh_search_highlights()

    def _align_window_local(self, local, seq):
        if seq == self._window_seq:
            self.reader.align_pos_to_top(local)
            self.update_status()

    def _ensure_window_for(self, abs_pos):
        """确保 abs_pos 落在当前窗口内；不在就重载窗口。"""
        if not self.book or not self.book.segments:
            return False
        pos = max(0, min(int(abs_pos), max(0, len(self.book.text) - 1)))
        seg = self.book.segment_index(pos)
        if self._window_start_seg <= seg < self._window_end_seg:
            return False
        self._load_window(pos)
        return True

    def _maybe_shift_window(self, direction=0):
        """滚到窗口边缘时平滑换窗，维持“连续滚动”的阅读体验。"""
        if self._window_loading or not self.book:
            return
        if time.time() < self._window_shift_until:
            return
        bar = self.reader.verticalScrollBar()
        if bar.maximum() <= 0:
            return
        at_bottom = bar.value() >= bar.maximum() - 2
        at_top = bar.value() <= 2
        if direction >= 0 and at_bottom and self._window_end_seg < len(self.book.segments):
            self._load_window(self._current_abs_pos())
        elif direction <= 0 and at_top and self._window_start_seg > 0:
            self._load_window(self._current_abs_pos())

    def _restore_reader_pos(self, pos):
        if pos is None or pos < 0 or not self.book:
            return
        self._ensure_window_for(pos)
        local = max(0, min(int(pos) - self._window_start_pos,
                           max(0, self.reader.document().characterCount() - 1)))
        self._schedule_progress_save()
        # 布局/重排可能分几步完成，隔一拍再对齐一次
        self.reader.align_pos_to_top(local)
        seq = self._window_seq
        QTimer.singleShot(0, lambda p=local, s=seq: self._align_window_local(p, s))
        QTimer.singleShot(120, lambda p=local, s=seq: self._align_window_local(p, s))

    def _enter_camouflage(self):
        self._saved_title = self.windowTitle()
        pos = self._reader_top_pos()
        self.reader._is_camo = True
        self.reader.set_scrollbar_visible(False)

        pure = self._pure_theme()
        self._active_theme = pure
        self.setStyleSheet(theme_qss(pure, self.cfg))
        self.reader.apply_style(self.cfg, pure)

        self.top_bar.hide()
        self.bottom_bar.hide()
        self.side_panel.hide()
        self.search_bar.hide()
        self.toc_refresh_timer.stop()
        self.setWindowOpacity(1.0)
        self._layout_handles()
        self.hover_timer.stop()
        self._restore_reader_pos(pos)
        self.toast.show_message("纯净模式：开  (Ctrl+Shift+J 切换)")

    def _exit_camouflage(self):
        pos = self._reader_top_pos()
        self.reader._is_camo = False
        self.setWindowTitle(self._saved_title or "Microsoft Word - 文档1")
        self.side_panel.settings_page.set_values(self.cfg)
        self.apply_theme(True)
        self._layout_handles()
        self.hover_timer.start()
        self._restore_reader_pos(pos)
        self.toast.show_message("纯净模式：关")

    def is_camouflage(self):
        return getattr(self, "_camouflage", False)

    def apply_theme(self, keep_pos=True):
        # 先抓锚点再动样式：setStyleSheet 会让子控件重新 polish/排版，
        # 滚动条像素会先跳一次；等它跳完再取位置，锚点就偏了。
        if (keep_pos and self.book and not self._window_loading
                and self._style_anchor_abs is None):
            self._style_anchor_abs = self._reader_top_pos()
        if self.is_camouflage():
            theme = self._pure_theme()
            self._active_theme = theme
            self.setStyleSheet(theme_qss(theme, self.cfg))
            self.apply_reader_style(keep_pos, theme)
        else:
            theme = self._theme_with_brightness(THEMES[self.cfg["theme"]])
            self._active_theme = theme
            self.setStyleSheet(theme_qss(theme, self.cfg))
            self.apply_reader_style(keep_pos, theme)

    def apply_reader_style(self, keep_pos=True, theme=None):
        if theme is None:
            theme = self._active_theme
        if theme is None:
            theme = self._theme_with_brightness(THEMES[self.cfg["theme"]])

        layout = (
            str(self.cfg.get("font_family") or ""),
            int(self.cfg.get("font_size", 18)),
            round(float(self.cfg.get("line_height", 1.7)), 2),
            int(self.cfg.get("para_spacing", 6)),
            int(self.cfg.get("indent", 0)),
            int(self.cfg.get("margin", 24)),
        )
        layout_changed = layout != self._applied_layout

        if keep_pos and self.book and layout_changed:
            # 字体/字号/行距会改变整篇布局。直接在旧文档上重排，
            # 不同字体度量下滚动像素和行首位置容易互相打架；这里重新
            # 装当前窗口，从绝对位置重建，位置最稳。
            if self._style_anchor_abs is None:
                self._style_anchor_abs = self._reader_top_pos()
            self._style_loading = True
            self._style_generation += 1
            self.progress_save_timer.stop()
            self._load_window(self._style_anchor_abs)
            self._applied_layout = layout
            self.style_restore_timer.start()
            return

        if keep_pos and self.book:
            # 主题/亮度等不改变布局的样式，直接在原文档上刷新即可；
            # 同样只保留第一次重排前的绝对位置。
            if self._style_anchor_abs is None:
                self._style_anchor_abs = self._reader_top_pos()
            self._style_loading = True
            self._style_generation += 1
            self.progress_save_timer.stop()

        self.reader.apply_style(self.cfg, theme)
        self._applied_layout = layout

        if keep_pos and self.book and self._style_anchor_abs is not None:
            self.style_restore_timer.start()

    def _cancel_style_restore(self):
        self._style_anchor_abs = None
        self._style_loading = False
        self.style_restore_timer.stop()

    def _finish_style_restore(self):
        anchor = self._style_anchor_abs
        if anchor is None or not self.book:
            self._style_anchor_abs = None
            self._style_loading = False
            return
        # 先恢复绝对位置；保持锚点到布局彻底稳定后再更新进度，避免
        # 用中间态位置刷新百分比/进度条。
        self._restore_reader_pos(anchor)
        generation = self._style_generation
        QTimer.singleShot(
            320, lambda a=anchor, g=generation:
            self._complete_style_restore(a, g))

    def _complete_style_restore(self, anchor, generation):
        if generation != self._style_generation:
            return
        if self._style_anchor_abs is not anchor:
            return
        self._style_anchor_abs = None
        self._style_loading = False
        self.update_status()
        self._schedule_progress_save()

    def open_file_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "打开书籍", "", "电子书 (*.txt *.epub);;所有文件 (*)"
        )
        if path:
            self.open_book(path)

    def show_book_detail(self, path, preloaded=None, from_shelf=False):
        """在左侧栏展示书籍详情；书架双击和顶部“详情”按钮都走这里。"""
        if not path or not os.path.isfile(path):
            self.toast.show_message("文件不存在")
            return
        if not self.isVisible():
            return
        try:
            if (preloaded is not None and
                    os.path.abspath(preloaded.path) == os.path.abspath(path)):
                book = preloaded
            else:
                book = Book(path, encoding=self.cfg.get("file_encoding"))
        except Exception as e:
            QMessageBox.warning(self, "无法打开", str(e))
            return
        if from_shelf:
            sp = self.side_panel.shelf_page
            self._detail_return_filter = str(
                sp.category_combo.currentData() or "")
            self._detail_from_shelf = True
        else:
            self._detail_from_shelf = False
            self._detail_return_filter = ""
        is_current = bool(self.book and
                          os.path.abspath(self.book.path) == os.path.abspath(path))
        self.side_panel.detail_page.set_book(book, path, is_current=is_current)
        self._detail_path = path
        self.show_panel("detail")

    def _on_detail_back(self):
        """详情页返回：从书架进来则回到原分类，否则收起侧栏。"""
        if getattr(self, "_detail_from_shelf", False):
            self._restore_shelf_filter(
                getattr(self, "_detail_return_filter", ""))
        else:
            self.side_panel.hide()

    def _restore_shelf_filter(self, filter_key):
        sp = self.side_panel.shelf_page
        idx = sp.category_combo.findData(str(filter_key or ""))
        if idx < 0:
            idx = 0
        sp.category_combo.blockSignals(True)
        sp.category_combo.setCurrentIndex(idx)
        sp.category_combo.blockSignals(False)
        sp._sync_category_view()
        self.side_panel.show_page("shelf")
        self.side_panel.setGeometry(0, 0, self._panel_width(), self.height())
        self.side_panel.show()
        self.side_panel.raise_()
        self._raise_handles()

    def show_current_detail(self):
        """工具栏“详情”：查看当前打开书籍的详情；再点一次收起侧栏。"""
        if not self.book:
            self.toast.show_message("先打开一本书")
            return
        if (self.side_panel.isVisible()
                and self.side_panel.current_name == "detail"
                and os.path.abspath(self._detail_path) == os.path.abspath(self.book.path)):
            self.side_panel.hide()
            return
        self.show_book_detail(self.book.path, preloaded=self.book)

    def _on_detail_start(self, path, start_pos):
        page = self.side_panel.detail_page
        if (self.book and
                os.path.abspath(self.book.path) == os.path.abspath(path)):
            if start_pos is not None:
                self.goto_pos(int(start_pos))
                QTimer.singleShot(300, self.save_progress)
            self.side_panel.hide()
            self.reader.setFocus()
            return
        self.open_book(path, start_pos=start_pos, preloaded=page.book)
        self.side_panel.hide()

    def open_book(self, path, start_pos=None, preloaded=None):
        self.save_progress()
        self._cancel_style_restore()

        try:
            if (preloaded is not None
                    and os.path.abspath(preloaded.path) == os.path.abspath(path)):
                book = preloaded
            else:
                book = Book(path, encoding=self.cfg.get("file_encoding"))
        except Exception as e:
            QMessageBox.warning(self, "打开失败", str(e))
            return
        self.book = book
        self.top_bar.btn_detail.setVisible(True)
        self.bookmarks = self.load_bookmarks()
        self.toc_refresh_timer.stop()
        self._toc_current_idx = -1
        target_pos = (int(start_pos) if start_pos is not None
                      else self._book_saved_pos(book))
        self._load_window(target_pos)
        if not self.is_camouflage():
            self.setWindowTitle(book.title)
        self.build_toc()
        self.build_bookmarks()
        self.top_bar.title_label.setText(book.title)
        self.add_recent(path)
        try:
            SETTINGS.setValue("app/last_book", book.path)
        except Exception:
            pass
        self.build_recent()
        self.search_bar.edit.clear()

        if (self.side_panel.isVisible()
                and self.side_panel.current_name == "detail"):
            self.side_panel.detail_page.set_book(book, path, is_current=True)
            self._detail_path = path
        self.side_panel.hide()
        self.search_bar.hide()

        key = safe_key(book.path)
        ratio = 0.0
        try:
            ratio = float(SETTINGS.value("progress/" + key, 0.0))
        except Exception:
            pass
        if start_pos is None:
            QTimer.singleShot(250, lambda: self.restore_progress(ratio))
        else:
            QTimer.singleShot(250, lambda: self.goto_pos(int(start_pos)))
            QTimer.singleShot(420, self.save_progress)
        self.toast.show_message("已打开：%s" % book.title)

    def add_recent(self, path):
        files = self.recent_files()
        files = [p for p in files if p != path]
        files.insert(0, path)
        SETTINGS.setValue("recent/files", json.dumps(files[:15], ensure_ascii=False))

    def recent_files(self):
        try:
            return json.loads(SETTINGS.value("recent/files", "[]"))
        except Exception:
            return []

    def _style_toc_item(self, item, i, current_idx, current_pos):
        chapters = self.book.chapters
        title, pos = chapters[i]
        if i < current_idx:
            mark = "  ✓"
        elif i == current_idx:
            next_pos = chapters[i + 1][1] if i + 1 < len(chapters) else len(self.book.text)
            span = max(1, next_pos - pos)
            inner = max(0.0, min(1.0, (current_pos - pos) / span))
            mark = "  %d%%" % int(inner * 100)
        else:
            mark = ""
        item.setText("%03d  %s%s" % (i + 1, title, mark))
        item.setData(Qt.UserRole, pos)
        item.setToolTip("%s%s" % (title, mark))
        f = item.font()
        f.setBold(i == current_idx)
        item.setFont(f)
        if i < current_idx:
            item.setForeground(QColor("#888888"))
        else:
            item.setForeground(QBrush())

    def build_toc(self):
        lst = self.side_panel.toc_list
        lst.clear()
        if not self.book:
            self._toc_current_idx = -1
            return
        chapters = self.book.chapters
        if not chapters:
            return

        current_pos = self._current_abs_pos()
        current_idx = self.book.chapter_index(current_pos)
        for i, (title, pos) in enumerate(chapters):
            item = QListWidgetItem()
            self._style_toc_item(item, i, current_idx, current_pos)
            lst.addItem(item)
        self._toc_current_idx = current_idx

    def _update_toc_progress(self):
        """滚动时只改当前章及跨越的少量条目，不再整表重建。"""
        if not self.book:
            return
        lst = self.side_panel.toc_list
        chapters = self.book.chapters
        if lst.count() != len(chapters):
            self.build_toc()
            return
        current_pos = self._current_abs_pos()
        current_idx = self.book.chapter_index(current_pos)
        old = getattr(self, "_toc_current_idx", -1)
        if old == current_idx:
            if 0 <= current_idx < lst.count():
                self._style_toc_item(lst.item(current_idx), current_idx,
                                     current_idx, current_pos)
            return
        if old < 0:
            indexes = [current_idx]
        else:
            indexes = range(min(old, current_idx), max(old, current_idx) + 1)
        for i in indexes:
            if 0 <= i < lst.count():
                self._style_toc_item(lst.item(i), i, current_idx, current_pos)
        self._toc_current_idx = current_idx

    def _refresh_toc_if_visible(self):
        if self.side_panel.isVisible() and self.side_panel.current_name == "toc":
            self._update_toc_progress()
        else:
            self.toc_refresh_timer.stop()

    def build_recent(self):
        lst = self.side_panel.recent_list
        lst.clear()
        for p in self.recent_files():
            item = QListWidgetItem(os.path.basename(p))
            item.setData(Qt.UserRole, p)
            item.setToolTip(p)
            lst.addItem(item)

    def on_toc_clicked(self, item):
        self.goto_pos(item.data(Qt.UserRole))

    def on_recent_clicked(self, item):
        path = item.data(Qt.UserRole)
        if path and os.path.isfile(path):
            self.open_book(path)
            self.side_panel.hide()
        else:
            self.toast.show_message("文件不存在")

    def _save_geometry(self):
        if self.isFullScreen() or self.isMinimized():
            return
        SETTINGS.setValue("window/geometry", self.saveGeometry())
        SETTINGS.setValue("window/maximized", self.isMaximized())
        SETTINGS.sync()

    def save_progress(self):
        if self.book and not self._window_loading:
            top_pos = (self._style_anchor_abs
                       if self._style_anchor_abs is not None
                       else self._current_abs_pos())
            total = max(1, len(self.book.text) - 1)
            ratio = max(0.0, min(1.0, top_pos / total))

            key = safe_key(self.book.path)
            SETTINGS.setValue("progress/" + key, ratio)
            SETTINGS.setValue("progress/pos/" + key, int(top_pos))
            SETTINGS.sync()

        self._save_geometry()

    def restore_progress(self, ratio):
        if not self.book:
            return
        key = safe_key(self.book.path)
        pos_key = "progress/pos/" + key
        if SETTINGS.contains(pos_key):
            pos = SETTINGS.value(pos_key, 0, type=int)
        else:
            pos = int(max(0.0, min(1.0, float(ratio)))
                      * max(0, len(self.book.text) - 1))
        self.goto_pos(pos)
        self.update_status()

    def update_status(self):
        if not self.book or self._window_loading:
            return
        pos = (self._style_anchor_abs
               if self._style_anchor_abs is not None
               else self._current_abs_pos())
        total = max(1, len(self.book.text) - 1)
        pct = int(max(0.0, min(1.0, pos / total)) * 100)
        self.bottom_bar.progress_label.setText("%d%%" % pct)
        if not self._slider_drag:
            self.bottom_bar.progress_slider.blockSignals(True)
            self.bottom_bar.progress_slider.setValue(pct * 10)
            self.bottom_bar.progress_slider.blockSignals(False)

        if self.book.chapters:
            self.bottom_bar.chapter_label.setText(
                self.book.chapters[self.book.chapter_index(pos)][0])

        if self.side_panel.isVisible() and self.side_panel.current_name == "toc":
            self.toc_refresh_timer.start()

    def _slider_pressed(self):
        self._slider_drag = True
        self._slider_pending = self.bottom_bar.progress_slider.value()

    def _slider_released(self):
        self._slider_drag = False
        if not self.book:
            return
        target = int(self._slider_pending / 1000.0 * max(0, len(self.book.text) - 1))
        self.goto_pos(target)

    def _slider_changed(self, v):
        if not self._slider_drag:
            return
        self._slider_pending = v
        self.bottom_bar.progress_label.setText("%d%%" % int(v / 10))

    def goto_pos(self, pos, select_len=0):
        if not self.book:
            return
        self._cancel_style_restore()
        safe_pos = max(0, min(int(pos), max(0, len(self.book.text) - 1)))
        self._ensure_window_for(safe_pos)
        local = max(0, min(safe_pos - self._window_start_pos,
                           max(0, self.reader.document().characterCount() - 1)))
        cursor = self.reader.textCursor()
        cursor.setPosition(local)
        if select_len and int(select_len) > 0:
            end = min(local + int(select_len),
                      max(0, self.reader.document().characterCount() - 1))
            cursor.setPosition(end, QTextCursor.KeepAnchor)
        else:
            cursor.clearSelection()
        self.reader.setTextCursor(cursor)
        self.reader.ensureCursorVisible()
        self.reader.setFocus()
        QTimer.singleShot(0, self._refresh_search_highlights)
        seq = self._window_seq
        QTimer.singleShot(0, lambda p=local, s=seq: self._align_window_local(p, s))
        QTimer.singleShot(10, lambda p=local, s=seq: self._align_window_local(p, s))
        self._schedule_progress_save()

    def load_bookmarks(self):
        if not self.book:
            return []
        try:
            return json.loads(SETTINGS.value("bookmarks/" + safe_key(self.book.path), "[]"))
        except Exception:
            return []

    def save_bookmarks(self):
        if self.book:
            SETTINGS.setValue(
                "bookmarks/" + safe_key(self.book.path),
                json.dumps(self.bookmarks, ensure_ascii=False),
            )

    def build_bookmarks(self):
        lst = self.side_panel.bookmark_list
        lst.clear()
        total = max(1, len(self.book.text) - 1) if self.book else 1
        for bm in self.bookmarks:
            pos = max(0, int(bm.get("pos", 0) or 0))
            pct = int(max(0.0, min(1.0, pos / total)) * 100)
            chapter = ""
            if self.book and self.book.chapters:
                try:
                    chapter = self.book.chapters[self.book.chapter_index(pos)][0]
                except Exception:
                    chapter = ""
            snippet = (bm.get("text", "") or "").strip()
            parts = []
            if chapter:
                parts.append(chapter)
            parts.append("%d%%" % pct)
            if snippet:
                parts.append(snippet)
            item = QListWidgetItem(" · ".join(parts)[:120] or "（空）")
            tip = []
            if snippet:
                tip.append(snippet)
            if chapter:
                tip.append("章节：%s" % chapter)
            tip.append("位置：%d%%" % pct)
            item.setToolTip("\n".join(tip))
            item.setData(Qt.UserRole, pos)
            lst.addItem(item)

    def add_bookmark(self):
        if not self.book:
            self.toast.show_message("请先打开一本书")
            return
        pos = self._current_abs_pos()
        for bm in self.bookmarks:
            if abs(int(bm.get("pos", 0) or 0) - pos) <= 3:
                self.toast.show_message("当前位置已有书签")
                return
        text = self.book.text[pos:pos + 80].replace("\n", " ").strip()
        self.bookmarks.append({"pos": pos, "text": text})
        self.save_bookmarks()
        self.build_bookmarks()
        self.toast.show_message("已添加书签")

    def delete_bookmark(self):
        row = self.side_panel.bookmark_list.currentRow()
        if row < 0 or row >= len(self.bookmarks):
            return
        del self.bookmarks[row]
        self.save_bookmarks()
        self.build_bookmarks()
        self.toast.show_message("已删除书签")

    def on_bookmark_clicked(self, item):
        self.goto_pos(item.data(Qt.UserRole))

    def show_search(self):
        if self.side_panel.isVisible():
            self.side_panel.hide()
            self.toc_refresh_timer.stop()
        self.search_bar.show()
        self.search_bar.raise_()
        self.search_bar.edit.setFocus()
        self.search_bar.edit.selectAll()
        self._refresh_search_highlights()

    # ---- 书内搜索：高亮当前窗口里所有匹配 ----

    def _on_search_text_changed(self, *_):
        if self.search_bar.isVisible():
            self.search_hl_timer.start()

    def _clear_search_highlights(self):
        try:
            self.reader.setExtraSelections([])
        except Exception:
            pass

    def _search_match_positions(self, query):
        """全书里不重叠匹配的绝对位置列表（大小写不敏感）。"""
        hay = self.book.text if self.book else ""
        q = (query or "").strip()
        if not hay or not q:
            return []
        low, ql = hay.lower(), q.lower()
        out, start = [], 0
        while True:
            i = low.find(ql, start)
            if i < 0:
                break
            out.append(i)
            start = i + max(1, len(ql))
        return out

    def _refresh_search_highlights(self):
        """只给当前加载的窗口加高亮（全书几十万字不用全部选区），并更新计数。"""
        if not self.search_bar.isVisible():
            return
        query = self.search_bar.edit.text().strip()
        if not self.book or not query:
            self._clear_search_highlights()
            self.search_bar.set_count(0, 0)
            return
        matches = self._search_match_positions(query)
        if not matches:
            self._clear_search_highlights()
            self.search_bar.set_count(0, 0)
            return
        cursor = self.reader.textCursor()
        cur_idx = -1
        if cursor.hasSelection():
            sel_abs = self._window_start_pos + cursor.selectionStart()
            if sel_abs in matches:
                cur_idx = matches.index(sel_abs)
        if cur_idx < 0:
            cur_idx = bisect.bisect_left(matches, self._current_abs_pos() + 1) - 1
            cur_idx = max(0, min(cur_idx, len(matches) - 1))

        doc = self.reader.document()
        max_pos = max(0, doc.characterCount() - 1)
        ws, we = self._window_start_pos, self._window_end_pos
        qlen = len(query)
        selections = []
        for i, m in enumerate(matches):
            if m + qlen <= ws:
                continue
            if m >= we:
                break
            ls = max(0, min(m - ws, max_pos))
            le = max(ls, min(m + qlen - ws, max_pos))
            if le <= ls:
                continue
            cur = QTextCursor(doc)
            cur.setPosition(ls)
            cur.setPosition(le, QTextCursor.KeepAnchor)
            sel = QTextEdit.ExtraSelection()
            sel.cursor = cur
            fmt = QTextCharFormat()
            fmt.setBackground(QColor(255, 140, 0, 150) if i == cur_idx
                              else QColor(255, 215, 0, 90))
            sel.format = fmt
            selections.append(sel)
        self.reader.setExtraSelections(selections)
        self.search_bar.set_count(cur_idx + 1, len(matches))

    def _ensure_search_text(self):
        text = self.search_bar.edit.text().strip()
        if not text:
            return ""
        return text

    def _search_abs_span(self):
        cursor = self.reader.textCursor()
        base = self._window_start_pos
        if cursor.hasSelection():
            return base + cursor.selectionStart(), base + cursor.selectionEnd()
        pos = base + cursor.position()
        return pos, pos

    def search_next(self):
        text = self._ensure_search_text()
        if not text:
            return
        if not self.book:
            if not self.reader.find(text):
                self.toast.show_message("未找到：%s" % text)
            return
        hay = self.book.text
        start, end = self._search_abs_span()
        cursor = self.reader.textCursor()
        begin = end if cursor.hasSelection() else end + 1
        idx = hay.lower().find(text.lower(), max(0, min(len(hay), begin)))
        wrapped = False
        if idx < 0:
            idx = hay.lower().find(text.lower())
            wrapped = True
        if idx < 0:
            self.toast.show_message("未找到：%s" % text)
            return
        if wrapped:
            self.toast.show_message("已从头开始查找：%s" % text)
        self.goto_pos(idx, select_len=len(text))

    def search_prev(self):
        text = self._ensure_search_text()
        if not text:
            return
        if not self.book:
            if not self.reader.find(text, QTextDocument.FindBackward):
                self.toast.show_message("未找到：%s" % text)
            return
        hay = self.book.text
        start, _end = self._search_abs_span()
        idx = hay.lower().rfind(text.lower(), 0, max(0, start))
        wrapped = False
        if idx < 0:
            idx = hay.lower().rfind(text.lower())
            wrapped = True
        if idx < 0:
            self.toast.show_message("未找到：%s" % text)
            return
        if wrapped:
            self.toast.show_message("已从末尾开始查找：%s" % text)
        self.goto_pos(idx, select_len=len(text))

    def show_panel(self, name):
        if self.search_bar.isVisible():
            self.search_bar.hide()
        if name == "toc":
            self.build_toc()
        elif name == "shelf":
            self.side_panel.shelf_page.show_category_shelf()
            self.build_shelf()
        elif name == "bookmark":
            self.build_bookmarks()
        elif name == "settings":
            self.side_panel.settings_page.set_window_size(self.width(), self.height())
            self.side_panel.settings_page.set_values(self.cfg)  # 刷新设置数据
        elif name == "detail":
            target = self._detail_path
            if (target and os.path.isfile(target)
                    and getattr(self.side_panel.detail_page, "path", "") != target):
                try:
                    book = self.book if (
                            self.book and os.path.abspath(self.book.path) == os.path.abspath(target)
                    ) else Book(target, encoding=self.cfg.get("file_encoding"))
                    self.side_panel.detail_page.set_book(
                        book, target,
                        is_current=bool(self.book and
                                        os.path.abspath(self.book.path) == os.path.abspath(target)))
                except Exception:
                    pass
            elif not target and self.book:
                self.side_panel.detail_page.set_book(self.book, self.book.path, is_current=True)
                self._detail_path = self.book.path
        pw = self._panel_width()
        self.side_panel.show_page(name)
        self.side_panel.setGeometry(0, 0, pw, self.height())
        self.side_panel.show()
        self.side_panel.raise_()
        self._raise_handles()

    def toggle_panel(self, name):
        if name == "detail":
            self.show_current_detail()
            return
        if self.side_panel.isVisible() and self.side_panel.current_name == name:
            self.side_panel.hide()
            if name == "toc":
                self.toc_refresh_timer.stop()
        else:
            self.show_panel(name)

    def on_settings_changed(self):
        self.cfg = self.side_panel.settings_page.values()
        save_cfg(self.cfg)
        if self.side_panel.isVisible():
            self.side_panel.setGeometry(0, 0, self._panel_width(), self.height())
        self.apply_theme(True)
        self._apply_stealth_setting(notify=True)

    def reload_current_book(self):
        """按当前“文字编码”设置重新打开正在阅读的书，保留阅读位置。"""
        if not self.book:
            self.toast.show_message("当前没有打开的书")
            return
        pos = self._current_abs_pos()
        path = self.book.path
        self.cfg = self.side_panel.settings_page.values()
        save_cfg(self.cfg)
        self.open_book(path, start_pos=pos)
        self.toast.show_message("已按新编码重新加载")

    def set_theme(self, key):
        if key not in THEMES:
            return
        self.cfg["theme"] = key
        save_cfg(self.cfg)
        self.side_panel.settings_page.set_values(self.cfg)
        self.apply_theme(True)

    def show_command_palette(self):
        cmds = [
            ("打开文件", self.open_file_dialog),
            ("网络搜书", lambda: self.side_panel.shelf_page._open_net_search()),
            ("书架", lambda: self.show_panel("shelf")),
            ("书籍详情", self.show_current_detail),
            ("快捷键说明", self.show_shortcuts),
            ("重新注册全局快捷键", self.setup_global_hotkey),
            ("全局快捷键状态", self.show_hotkey_status),
            ("最近打开", lambda: self.show_panel("recent")),
            ("目录", lambda: self.show_panel("toc")),
            ("书签", lambda: self.show_panel("bookmark")),
            ("阅读设置", lambda: self.show_panel("settings")),
            ("搜索", self.show_search),
            ("添加书签", self.add_bookmark),
            ("保存阅读进度", self.save_progress),
            ("全屏切换", self.toggle_fullscreen),
            ("主题：日间", lambda: self.set_theme("day")),
            ("主题：夜间", lambda: self.set_theme("night")),
            ("主题：护眼", lambda: self.set_theme("sepia")),
            ("纯净模式：开/关", self.toggle_camouflage),
            ("隐藏 / 显示窗口", self.toggle_visibility),
            ("检测全部书源", lambda: (self.show_panel("settings"),
                                      self.side_panel.settings_page.test_all_sources())),
            ("关于 %s" % APP_NAME, self.show_about),
            ("检查更新", lambda: self.start_update_check(silent=False)),
            ("退出", self.close),
        ]
        CommandPalette(self, cmds).exec()

    def show_about(self):
        text = (
            "无边框桌面小说阅读器（TXT / EPUB），内置网络书源。\n\n"
            "配置文件：注册表 HKCU\\Software\\MinimalReader\\NovelReader\n"
            "缓存 / 日志 / 封面：%s\n"
            "当前程序：%s\n"
            "项目主页：%s"
            % (_app_data_dir(), sys.executable, UPDATE_RELEASES_URL))
        box = QMessageBox(self)
        box.setWindowTitle("关于 %s" % APP_NAME)
        box.setIcon(QMessageBox.Information)
        box.setText("%s %s" % (APP_NAME, APP_VERSION))
        box.setInformativeText(text)
        check_btn = box.addButton("检查更新", QMessageBox.ActionRole)
        box.addButton("关闭", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is check_btn:
            self.start_update_check(silent=False)

    # ---- 更新检查（GitHub Releases） ----

    def maybe_check_update(self):
        """启动后静默检查更新：每天最多一次，可在设置里关闭。"""
        if not self.cfg.get("check_update", True):
            return
        if QApplication.activeModalWidget() is not None:
            return
        try:
            last = float(SETTINGS.value("app/last_update_check", 0.0) or 0.0)
        except Exception:
            last = 0.0
        if time.time() - last < 24 * 3600:
            return
        SETTINGS.setValue("app/last_update_check", time.time())
        self.start_update_check(silent=True)

    def start_update_check(self, silent=False):
        if getattr(self, "_update_thread", None) is not None:
            return
        if not silent:
            self.toast.show_message("正在检查更新…")
        self._update_thread = UpdateCheckThread(self)
        self._update_thread.done.connect(
            lambda ok, info, err, silent=silent:
            self._on_update_checked(ok, info, err, silent))
        self._update_thread.start()

    def _on_update_checked(self, ok, info, err, silent=False):
        thread = getattr(self, "_update_thread", None)
        self._update_thread = None
        if thread is not None:
            try:
                thread.wait(500)
            except Exception:
                pass
        if not ok:
            if not silent:
                QMessageBox.information(
                    self, "检查更新",
                    "检查更新失败：\n%s\n\n可能是网络问题，稍后再试。" % err)
            return
        if not info:
            if not silent:
                QMessageBox.information(
                    self, "检查更新", "当前已是最新版本：%s %s" % (APP_NAME, APP_VERSION))
            return
        version = info.get("version", "")
        if silent and SETTINGS.value("app/last_update_prompted", "", type=str) == version:
            return  # 同一个版本已经提醒过，不再打扰
        SETTINGS.setValue("app/last_update_prompted", version)
        notes = (info.get("notes") or "").strip()
        if len(notes) > 800:
            notes = notes[:800] + "…"
        box = QMessageBox(self)
        box.setWindowTitle("发现新版本")
        box.setIcon(QMessageBox.Information)
        box.setText("发现新版本 %s（当前 %s）" % (version, APP_VERSION))
        box.setInformativeText(notes or "是否前往下载新版本？")
        open_btn = box.addButton("前往下载", QMessageBox.AcceptRole)
        box.addButton("稍后", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl(info.get("url") or UPDATE_RELEASES_URL))

    def maybe_reopen_last_book(self):
        """“阅读记忆”开启时，启动后自动打开上次读的书（自动回到上次位置）。"""
        if not self.cfg.get("remember_last_book", True):
            return
        if self.book is not None:
            return
        path = SETTINGS.value("app/last_book", "", type=str)
        if not path or not os.path.isfile(path):
            return
        log_note("阅读记忆：自动打开上次的书 %s" % path)
        self.open_book(path)

    def maybe_show_first_run(self):
        """首次运行弹出引导（只一次），选好书架/下载目录与主题。"""
        if SETTINGS.value("app/first_run_done", False, type=bool):
            return
        SETTINGS.setValue("app/first_run_done", True)
        # 老用户已有配置：不打扰，直接视为已引导
        if SETTINGS.contains("cfg/font_size") or SETTINGS.contains("shelf/folder"):
            return
        dlg = FirstRunDialog(self, self.cfg)
        if dlg.exec() != QDialog.Accepted:
            return
        folder = dlg.folder()
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "无法创建文件夹", str(e))
        else:
            SETTINGS.setValue("shelf/folder", folder)
            self.build_shelf()
            self.show_panel("shelf")
        theme = dlg.theme()
        if theme in THEMES:
            self.cfg["theme"] = theme
            save_cfg(self.cfg)
            self.side_panel.settings_page.set_values(self.cfg)
            self.apply_theme(True)

    def toggle_max(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._save_geometry()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def on_escape(self):
        if self.is_camouflage():
            self.toggle_camouflage()
            return
        if self.side_panel.isVisible():
            self.side_panel.hide()
            self.toc_refresh_timer.stop()
        elif self.search_bar.isVisible():
            self.search_bar.hide()
        elif self.isFullScreen():
            self.showNormal()
        else:
            self.top_bar.hide()
            self.bottom_bar.hide()

    def _layout_handles(self):
        w, h = self.width(), self.height()
        e = self.EDGE_PX
        c = self.CORNER_PX
        pos = {
            "left": (0, c, e, max(0, h - 2 * c)),
            "right": (w - e, c, e, max(0, h - 2 * c)),
            "top": (c, 0, max(0, w - 2 * c), e),
            "bottom": (c, h - e, max(0, w - 2 * c), e),
            "top-left": (0, 0, c, c),
            "top-right": (w - c, 0, c, c),
            "bottom-left": (0, h - c, c, c),
            "bottom-right": (w - c, h - c, c, c),
        }
        for handle in self.handles:
            x, y, ww, hh = pos[handle.edges]
            handle.setGeometry(x, y, ww, hh)
            if self.isMaximized() or self.isFullScreen() or self.is_camouflage():
                handle.hide()
            else:
                handle.show()
                handle.raise_()

    def _clear_resize_anchor(self, seq):
        if seq == self._resize_seq:
            self._resize_anchor_pos = None

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w, h = self.width(), self.height()
        # 横向缩放会改变正文换行；先记住当前首行，重排后按文档位置对齐回来
        anchor = self._resize_anchor_pos
        if self.book and anchor is None:
            anchor = self._reader_top_local_pos()
            self._resize_anchor_pos = anchor
        if anchor is not None and anchor >= 0:
            self._resize_seq += 1
            seq = self._resize_seq
            for delay in (0, 80, 200):
                QTimer.singleShot(delay, lambda p=anchor: self.reader.align_pos_to_top(p))
            QTimer.singleShot(320, lambda seq=seq: self._clear_resize_anchor(seq))
        self.reader.setGeometry(0, 0, w, h)
        self.top_bar.setGeometry(0, 0, w, 46)
        self.bottom_bar.setGeometry(0, h - 42, w, 42)
        self.search_bar.setGeometry(0, 46, w, 46)
        if self.side_panel.isVisible():
            self.side_panel.setGeometry(0, 0, self._panel_width(), h)

        self.reader.lower()
        self.top_bar.raise_()
        self.bottom_bar.raise_()
        self.search_bar.raise_()
        if self.side_panel.isVisible():
            self.side_panel.raise_()
        self.toast.raise_()

        self.top_bar.adjust_for_width(w)
        self._layout_handles()

        if self.toast.isVisible():
            self.toast.reposition()

        self.geometry_timer.start()

    def moveEvent(self, e):
        super().moveEvent(e)
        self.geometry_timer.start()

    def showEvent(self, e):
        super().showEvent(e)
        self._stealth_armed = False
        self._layout_handles()
        self.top_bar.adjust_for_width(self.width())

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.WindowStateChange:
            # 从最小化恢复（点任务栏）时鼠标通常不在窗口内，重新等进入一次
            self._stealth_armed = False

    def closeEvent(self, e):
        self.progress_save_timer.stop()
        self.toc_refresh_timer.stop()
        self.geometry_timer.stop()
        self._stop_shelf_scan()
        self.side_panel.settings_page.stop_probe()
        self.save_progress()
        if self._net_dialog is not None:
            try:
                self._net_dialog.close()
            except RuntimeError:
                pass
        SETTINGS.setValue("window/geometry", self.saveGeometry())
        SETTINGS.setValue("window/maximized", self.isMaximized())
        SETTINGS.sync()
        self.hover_timer.stop()
        if HAS_KEYBOARD:
            for hk in self._hotkeys:
                try:
                    keyboard.remove_hotkey(hk)
                except Exception:
                    pass
            self._hotkeys.clear()
        super().closeEvent(e)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            for url in e.mimeData().urls():
                if url.toLocalFile().lower().endswith((".txt", ".epub")):
                    e.acceptProposedAction()
                    return
        e.ignore()

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            path = url.toLocalFile()
            if path.lower().endswith((".txt", ".epub")):
                self.open_book(path)
                break


def _hard_exit(code=0):
    """进程退出兜底：仍有网络 QThread 在跑时，跳过 Qt 析构直接结束进程。

    Python 退出阶段会析构 _orphan_threads 里的 QThread，而 Qt 对仍运行的
    QThread 直接 abort。Windows 上先 TerminateProcess 可跳过 DLL 清理，
    避免 “QThread: Destroyed while thread is still running” 崩溃。
    """
    try:
        if os.name == "nt":
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            k32.TerminateProcess(k32.GetCurrentProcess(), int(code))
    except Exception:
        pass
    os._exit(int(code))


SINGLE_INSTANCE_KEY = "MinimalReader.NovelReader.instance"


def notify_existing_instance(key, timeout_ms=600):
    """能连上已有实例的本地套接字说明它还在跑，通知它显示窗口后返回 True。"""
    sock = QLocalSocket()
    sock.connectToServer(key)
    if not sock.waitForConnected(timeout_ms):
        return False
    try:
        sock.write(b"activate")
        sock.flush()
        sock.waitForBytesWritten(timeout_ms)
        sock.disconnectFromServer()
    except Exception:
        pass
    return True


class SingleInstanceGuard:
    """单实例锁：避免两个进程同时写 QSettings 和同一 .part 断点文件。

    锁用 QLockFile（跨进程独占、进程被杀后按 PID 自动判陈旧），本地套接字
    只负责“把已开窗口唤到前台”。不能用 QLocalServer 当锁：Windows 的命名
    管道允许多个同名实例，listen() 会同时成功。
    """

    def __init__(self, key, lock_path=None):
        self.key = key
        self.window = None
        self.acquired = False
        self.server = None
        lock_path = lock_path or os.path.join(_app_data_dir(), "novelreader.lock")
        try:
            os.makedirs(os.path.dirname(lock_path), exist_ok=True)
        except OSError:
            pass
        self.lock = QLockFile(lock_path)
        self.lock.setStaleLockTime(0)  # 只按进程是否存活判陈旧，崩溃后能立即接管
        try:
            self.acquired = bool(self.lock.tryLock(100))
        except Exception:
            self.acquired = False
        if not self.acquired:
            return
        self._listen()

    def _listen(self):
        if self.server is None:
            self.server = QLocalServer()
            self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
            self.server.newConnection.connect(self._on_new_connection)
        if not self.server.listen(self.key):
            QLocalServer.removeServer(self.key)
            self.server.listen(self.key)

    def break_stale_lock(self):
        """锁“被占用”却没有任何实例响应：多半是崩溃后 PID 被复用，清掉重试。"""
        if self.acquired:
            return True
        try:
            if self.lock.error() != QLockFile.LockFailedError:
                return False  # 文件建不出来（权限/目录问题），别删别人的锁
            self.lock.removeStaleLockFile()
            self.acquired = bool(self.lock.tryLock(200))
        except Exception:
            return False
        if self.acquired:
            self._listen()
        return self.acquired

    def lock_error(self):
        try:
            return str(self.lock.error())
        except Exception:
            return ""

    def notify_primary(self, attempts=10, interval=0.2):
        """已有实例时调用：等对方的本地套接字就绪并唤醒它的窗口。"""
        for _ in range(max(1, attempts)):
            if notify_existing_instance(self.key, 400):
                return True
            time.sleep(interval)
        return False

    def attach(self, window):
        self.window = window

    def _on_new_connection(self):
        conn = self.server.nextPendingConnection()
        if conn is not None:
            try:
                conn.disconnectFromServer()
            except Exception:
                pass
            conn.deleteLater()
        if self.window is not None:
            self.window.restore_from_second_instance()

    def close(self):
        try:
            if self.server is not None:
                self.server.close()
                QLocalServer.removeServer(self.key)
        except Exception:
            pass
        if self.acquired:
            try:
                self.lock.unlock()
            except Exception:
                pass


class SafeApplication(QApplication):
    """兜住 Qt 事件/槽函数里的异常：写日志后继续跑，避免 .pyw 里静默失效。"""

    def notify(self, receiver, event):
        try:
            return super().notify(receiver, event)
        except Exception:
            log_exception("qt-event:%s" % type(receiver).__name__)
            return False


def _resource_path(name):
    """资源文件路径：源码运行时用脚本目录，打包后从 PyInstaller 临时目录取。"""
    base = getattr(sys, "_MEIPASS", None)
    if not base:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, name)


def _apply_window_icon(app):
    path = _resource_path("app_icon.ico")
    if not os.path.isfile(path):
        return
    icon = QIcon(path)
    if not icon.isNull():
        app.setWindowIcon(icon)


def _close_splash():
    """打包带启动闪屏（PyInstaller Splash）时，主窗显示后关掉闪屏。"""
    try:
        import pyi_splash  # type: ignore
        pyi_splash.close()
    except Exception:
        pass


def main():
    install_exception_hooks()
    apply_source_config()
    app = SafeApplication(sys.argv)
    app.setApplicationName("Microsoft Word")
    _apply_window_icon(app)

    guard = SingleInstanceGuard(SINGLE_INSTANCE_KEY)
    if not guard.acquired:
        # 已有实例在跑：唤醒它的窗口后本进程退出（等对方套接字就绪再连）
        if guard.notify_primary():
            log_note("已有实例在运行，本次启动只唤醒窗口后退出")
            _close_splash()
            return
        # 既拿不到锁又没人应答：多半是崩溃残留/权限问题，绝不能再静默退出
        if not guard.break_stale_lock():
            log_note("单实例锁不可用（%s），仍继续启动" % guard.lock_error())
        else:
            log_note("已清理残留的单实例锁并继续启动")

    win = MainWindow()
    guard.attach(win)
    win._instance_guard = guard
    win.show()
    _close_splash()
    win.raise_()
    win.activateWindow()
    win.ensure_visible()
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        QTimer.singleShot(100, lambda: win.open_book(sys.argv[1]))
    else:
        QTimer.singleShot(150, win.maybe_reopen_last_book)
        QTimer.singleShot(400, win.maybe_show_first_run)
    QTimer.singleShot(2500, win.maybe_check_update)
    code = app.exec()
    try:
        win._instance_guard.close()
    except Exception:
        pass
    # 仍有网络线程在跑时，解释器退出会析构 QThread 并 abort；这些线程已经
    # 脱离窗口、保存了断点，直接结束进程比卡住/崩溃更安全。
    if any(t.isRunning() for t in _orphan_threads):
        _hard_exit(code)
    sys.exit(code)


if __name__ == "__main__":
    main()
