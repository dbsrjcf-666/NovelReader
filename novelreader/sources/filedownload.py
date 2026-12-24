"""整本文件型书源下载引擎（FileDownloadMixin）。"""

import hashlib
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from .. import CREATE_NO_WINDOW
from ..net import HTTP_UA, SourceError

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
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
