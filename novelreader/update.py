"""更新包处理：挑 Release 附件、多下载源流式下载、校验 SHA-256、替换可执行文件。

下载源顺序（前面的失败就自动换下一个）：
    1. api.github.com 的附件端点（`releases/assets/<id>`，带 Accept: application/octet-stream
       会 302 到 CDN；部分网络里它比 github.com 好连）
    2. github.com 的原始下载链接
    3. 国内镜像前缀 + 原始下载链接（如 https://ghproxy.net/https://github.com/...）
所有下载源共用 Release 里的 SHA-256，镜像传坏或被篡改都会校验失败并自动换下一个。
"""

import hashlib
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    import requests as _requests
except Exception:
    _requests = None
from . import UPDATE_MIRROR_PREFIXES
from .net import HTTP_UA, SourceError
from .settings import SETTINGS

DOWNLOAD_TIMEOUT = 60

DOWNLOAD_CHUNK = 64 * 1024  # 块小一点，慢速镜像能及时被发现（见 MIRROR_SLOW_WINDOW）

PORTABLE_NAME = "NovelReader-Portable.exe"

# 国内镜像“连得上但龟速”时别一直等：观察窗口内平均速度低于阈值就换下一个下载源。
# 只对镜像生效（官方源就算慢也只有它一个，换无可换）。
MIRROR_SLOW_WINDOW = 20.0
MIRROR_SLOW_MIN_RATE = 20 * 1024  # 字节/秒

MIRRORS_KEY = "update/mirrors"  # settings.json 里可覆盖镜像前缀列表（JSON 数组；[] 表示只用官方）


def pick_update_asset(assets):
    """从 Release 附件里挑一个能直接下载安装的包（优先单文件便携版）。"""
    items = [a for a in (assets or []) if isinstance(a, dict) and a.get("name")]
    for a in items:
        if str(a["name"]).lower() == PORTABLE_NAME.lower():
            return a
    for suffix in (".exe", ".zip"):
        for a in items:
            if str(a["name"]).lower().endswith(suffix):
                return a
    return items[0] if items else None


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _norm_prefixes(items):
    out = []
    for item in items or []:
        text = str(item or "").strip()
        if not text or "://" not in text:
            continue
        text = text.rstrip("/") + "/"
        if text not in out:
            out.append(text)
    return out


def update_mirrors():
    """当前生效的镜像前缀列表：settings.json 的 update/mirrors 优先，否则用内置默认。"""
    try:
        raw = str(SETTINGS.value(MIRRORS_KEY, "", type=str) or "").strip()
    except Exception:
        raw = ""
    if raw:
        try:
            data = json.loads(raw)
        except Exception:
            data = None
        if isinstance(data, list):
            return _norm_prefixes(data)
    return _norm_prefixes(UPDATE_MIRROR_PREFIXES)


def asset_candidates(asset, mirrors=None):
    """该附件可用的下载源：官方（API 端点 → github.com）在前，国内镜像依次在后。"""
    asset = asset or {}
    out = []
    seen = set()

    def add(url, label, api=False, mirror=False):
        url = str(url or "").strip()
        if not url or url in seen:
            return
        seen.add(url)
        out.append({"url": url, "label": label, "api": bool(api),
                    "mirror": bool(mirror)})

    api_url = str(asset.get("api_url") or "")
    direct = str(asset.get("url") or "")
    if api_url:
        add(api_url, "GitHub 官方", True)
    if direct:
        add(direct, "GitHub 官方")
        # 镜像只代理 github.com 的下载链接，没有原始链接时拼不出镜像地址
        prefixes = update_mirrors() if mirrors is None else _norm_prefixes(mirrors)
        for prefix in prefixes:
            label = urllib.parse.urlparse(prefix).netloc or prefix
            add(prefix + direct, label, mirror=True)
    return out


def _asset_sha256(asset):
    digest = str((asset or {}).get("digest") or "").strip().lower()
    if digest.startswith("sha256:"):
        return digest.split(":", 1)[1].strip()
    return ""


def _iter_asset_chunks(url, headers, timeout):
    if _requests is not None:
        resp = _requests.get(url, headers=headers, stream=True,
                             allow_redirects=True,
                             timeout=(min(10, timeout), timeout))
        try:
            if resp.status_code >= 400:
                raise SourceError("下载更新包失败：HTTP %s" % resp.status_code)
            for chunk in resp.iter_content(DOWNLOAD_CHUNK):
                if chunk:
                    yield chunk
        finally:
            resp.close()
        return
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            while True:
                chunk = resp.read(DOWNLOAD_CHUNK)
                if not chunk:
                    break
                yield chunk
    except urllib.error.HTTPError as e:
        raise SourceError("下载更新包失败：HTTP %s %s" % (e.code, e.reason))


def _download_candidate(cand, part, total, sha256, progress, cancel, timeout):
    """把单个下载源的内容下到 part，并做大小与 SHA-256 校验；失败抛 SourceError。

    镜像源还会在 MIRROR_SLOW_WINDOW 秒后检查平均速度，太慢就放弃该源（抛错交给
    调用方换下一个）；官方源不查，因为换无可换。
    """
    headers = {"User-Agent": HTTP_UA}
    if cand.get("api"):
        headers["Accept"] = "application/octet-stream"
    hasher = hashlib.sha256()
    done = 0
    slow_check = bool(cand.get("mirror"))
    started = time.monotonic()
    rate_ok = False
    if cancel is not None and cancel():
        raise SourceError("已取消下载更新包")
    with open(part, "wb") as out:
        for chunk in _iter_asset_chunks(cand["url"], headers, timeout):
            if cancel is not None and cancel():
                raise SourceError("已取消下载更新包")
            out.write(chunk)
            hasher.update(chunk)
            done += len(chunk)
            if slow_check and not rate_ok:
                elapsed = time.monotonic() - started
                if elapsed >= MIRROR_SLOW_WINDOW:
                    rate = done / elapsed if elapsed > 0 else 0.0
                    if rate < MIRROR_SLOW_MIN_RATE:
                        raise SourceError(
                            "镜像速度过慢（约 %d KB/s），已换下一个下载源"
                            % max(1, int(rate // 1024)))
                    rate_ok = True
            if progress is not None:
                progress(done, total)
    if total and done != total:
        raise SourceError("更新包下载不完整（%d/%d 字节），请稍后重试" % (done, total))
    if sha256 and hasher.hexdigest().lower() != sha256:
        raise SourceError("更新包校验失败（SHA-256 不一致），请稍后重试")
    return done


def download_update_asset(asset, dest, progress=None, cancel=None,
                          timeout=DOWNLOAD_TIMEOUT, note=None):
    """依次尝试官方下载源与国内镜像，下载 Release 附件到 dest。

    先写 .part，校验通过后原子改名。progress(done_bytes, total_bytes) 回报下载进度；
    cancel() 返回 True 时中止；note(text) 在切换下载源时回报一句说明。
    """
    candidates = asset_candidates(asset)
    if not candidates:
        raise SourceError("更新包没有下载地址，请到 Releases 页面手动下载")
    total = int((asset or {}).get("size") or 0)
    sha256 = _asset_sha256(asset)
    part = str(dest) + ".part"
    folder = os.path.dirname(os.path.abspath(str(dest)))
    if folder:
        os.makedirs(folder, exist_ok=True)

    errors = []
    prev_fail = ""
    for idx, cand in enumerate(candidates):
        if cancel is not None and cancel():
            _remove_quietly(part)
            raise SourceError("已取消下载更新包")
        if note is not None:
            try:
                text = ("正在从 %s 下载更新包（第 %d/%d 个下载源）…"
                        % (cand["label"], idx + 1, len(candidates)))
                if prev_fail:
                    text += "（上一个源失败：%s）" % prev_fail[:60]
                note(text)
            except Exception:
                pass
        try:
            _download_candidate(cand, part, total, sha256, progress, cancel, timeout)
        except Exception as e:
            _remove_quietly(part)
            if cancel is not None and cancel():
                raise SourceError("已取消下载更新包")
            prev_fail = str(e)
            errors.append("%s：%s" % (cand["label"], e))
            continue
        os.replace(part, dest)
        return dest

    last = errors[-1] if errors else "未知错误"
    raise SourceError("更新包下载失败（已尝试 %d 个下载源）：%s"
                      % (len(candidates), last))


def replace_executable(downloaded, target=None):
    """用下载好的文件替换当前程序（Windows 允许重命名正在运行的 exe）。

    返回被换下来的旧文件路径；失败时回滚，保证程序还能照常启动。
    """
    target = str(target or sys.executable)
    if not target or not os.path.isfile(str(downloaded)):
        raise SourceError("下载的更新包不存在，无法替换")
    old = target + ".old"
    _remove_quietly(old)
    try:
        os.replace(target, old)
        shutil.move(str(downloaded), target)
    except Exception as e:
        try:
            if not os.path.exists(target) and os.path.exists(old):
                os.replace(old, target)
        except Exception:
            pass
        raise SourceError("替换程序文件失败：%s（可以手动把下载的文件复制过去）" % e)
    return old


def cleanup_old_executable(target=None):
    """删掉上次替换留下的 .old（旧进程退出后才能删）；删不掉就留着下次再试。"""
    _remove_quietly(str(target or sys.executable) + ".old")


def _remove_quietly(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
