"""更新包处理：挑 Release 附件、流式下载、校验 SHA-256、替换可执行文件。

直连 github.com 在部分网络下会超时，所以优先走 api.github.com 的附件端点
（`releases/assets/<id>`，带 Accept: application/octet-stream 会 302 到 CDN）。
"""

import hashlib
import os
import shutil
import sys
import urllib.error
import urllib.request

try:
    import requests as _requests
except Exception:
    _requests = None
from .net import HTTP_UA, SourceError

DOWNLOAD_TIMEOUT = 60

DOWNLOAD_CHUNK = 256 * 1024

PORTABLE_NAME = "NovelReader-Portable.exe"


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


def _asset_url(asset):
    # 有 id 就走 API 端点，否则退回 browser_download_url
    return str(asset.get("api_url") or asset.get("url") or "")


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


def download_update_asset(asset, dest, progress=None, cancel=None,
                          timeout=DOWNLOAD_TIMEOUT):
    """下载 Release 附件到 dest，先写 .part，校验通过后原子改名。

    progress(done_bytes, total_bytes) 回报进度；cancel() 返回 True 时中止。
    """
    url = _asset_url(asset)
    if not url:
        raise SourceError("更新包没有下载地址，请到 Releases 页面手动下载")
    headers = {"User-Agent": HTTP_UA}
    if asset.get("id"):
        headers["Accept"] = "application/octet-stream"
    total = int(asset.get("size") or 0)
    part = str(dest) + ".part"
    folder = os.path.dirname(os.path.abspath(str(dest)))
    if folder:
        os.makedirs(folder, exist_ok=True)
    hasher = hashlib.sha256()
    done = 0
    try:
        with open(part, "wb") as out:
            for chunk in _iter_asset_chunks(url, headers, timeout):
                if cancel is not None and cancel():
                    raise SourceError("已取消下载更新包")
                out.write(chunk)
                hasher.update(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, total)
    except Exception:
        _remove_quietly(part)
        raise
    if total and done != total:
        _remove_quietly(part)
        raise SourceError("更新包下载不完整（%d/%d 字节），请稍后重试" % (done, total))
    digest = str(asset.get("digest") or "").strip().lower()
    if digest.startswith("sha256:"):
        want = digest.split(":", 1)[1].strip()
        if want and hasher.hexdigest().lower() != want:
            _remove_quietly(part)
            raise SourceError("更新包校验失败（SHA-256 不一致），请稍后重试")
    os.replace(part, dest)
    return dest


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
