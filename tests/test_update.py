import json
import os

import pytest
from PySide6.QtCore import QUrl

from conftest import pump

import novelreader.net as net_mod
import novelreader.ui.main_window as mw_mod


def _release(tag, notes="", assets=None):
    return {
        "tag_name": tag,
        "name": "NovelReader %s" % tag,
        "body": notes,
        "html_url": "https://github.com/dbsrjcf-666/NovelReader/releases/tag/%s" % tag,
        "assets": assets or [],
    }


def test_check_for_update_finds_newer(nr, monkeypatch):
    payload = _release("v9.9.9", "更新说明", [
        {"name": "NovelReader-Portable.exe",
         "browser_download_url": "https://example.com/NovelReader-Portable.exe",
         "size": 123, "id": 4242, "digest": "sha256:abc"}])
    monkeypatch.setattr(net_mod, "http_get", lambda *a, **k: json.dumps(payload))
    info = nr.check_for_update()
    assert info is not None
    assert info["version"] == "v9.9.9"
    assert info["notes"] == "更新说明"
    assert info["assets"][0]["name"] == "NovelReader-Portable.exe"
    assert info["url"].endswith("v9.9.9")
    asset = info["assets"][0]
    # 下载与校验所需的信息要带回来：附件 id / 走 API 的地址 / sha256 digest
    assert asset["id"] == 4242
    assert asset["digest"] == "sha256:abc"
    assert asset["api_url"].endswith("/releases/assets/4242")


def test_check_for_update_same_or_older_is_none(nr, monkeypatch):
    for tag in ("v" + nr.APP_VERSION, "v1.0.0", "v1.1.0"):
        monkeypatch.setattr(net_mod, "http_get", lambda *a, _t=tag, **k: json.dumps(_release(_t)))
        assert nr.check_for_update() is None, tag


def test_check_for_update_errors(nr, monkeypatch):
    monkeypatch.setattr(net_mod, "http_get", lambda *a, **k: "<html>not json</html>")
    with pytest.raises(nr.SourceError):
        nr.check_for_update()

    monkeypatch.setattr(net_mod, "http_get", lambda *a, **k: json.dumps(["a list"]))
    with pytest.raises(nr.SourceError):
        nr.check_for_update()

    def boom(*a, **k):
        raise RuntimeError("网络挂了")

    monkeypatch.setattr(net_mod, "http_get", boom)
    with pytest.raises(nr.SourceError):
        nr.check_for_update()


@pytest.fixture()
def window(nr, app, clean_settings, tmp_path):
    nr.SETTINGS.setValue("shelf/folder", str(tmp_path))
    win = nr.MainWindow()
    yield win
    try:
        win.close()
    except Exception:
        pass
    pump(app, 20)


def test_maybe_check_update_respects_toggle_and_interval(nr, app, window, monkeypatch):
    calls = []
    monkeypatch.setattr(window, "start_update_check",
                        lambda silent=False: calls.append(silent))

    window.cfg["check_update"] = False
    window.maybe_check_update()
    assert calls == []

    window.cfg["check_update"] = True
    nr.SETTINGS.remove("app/last_update_check")
    window.maybe_check_update()
    assert calls == [True]
    assert nr.SETTINGS.contains("app/last_update_check")

    # 24 小时内不再重复检查
    window.maybe_check_update()
    assert calls == [True]

    # 超过 24 小时后再检查一次
    nr.SETTINGS.setValue("app/last_update_check", 0.0)
    window.maybe_check_update()
    assert calls == [True, True]


def test_update_checked_silent_no_prompt(nr, app, window, monkeypatch):
    """静默模式下没有新版本 / 失败，都不应该弹窗打扰。"""
    popups = []
    monkeypatch.setattr(nr.QMessageBox, "information",
                        lambda *a, **k: popups.append(a))
    window._on_update_checked(True, None, "", silent=True)
    window._on_update_checked(False, None, "网络错误", silent=True)
    assert popups == []


def test_update_checked_manual_latest_shows_info(nr, app, window, monkeypatch):
    infos = []
    monkeypatch.setattr(nr.QMessageBox, "information",
                        lambda *a, **k: infos.append(a))
    window._on_update_checked(True, None, "", silent=False)
    assert len(infos) == 1
    assert "最新" in str(infos[0][2])
    window._on_update_checked(False, None, "超时", silent=False)
    assert len(infos) == 2
    assert "失败" in str(infos[1][2])


class _FakeBox:
    """最小的 QMessageBox 替身：记录按钮文字，按 pick 决定点了哪个。"""

    clicked = None
    pick = 0
    Information = 1
    Warning = 2
    AcceptRole = 3
    RejectRole = 4
    ActionRole = 5

    def __init__(self, *a, **k):
        _FakeBox.instance = self
        self.buttons = []
        self.text = ""
        self.info = ""

    def setWindowTitle(self, *a):
        pass

    def setIcon(self, *a):
        pass

    def setText(self, text):
        self.text = text

    def setInformativeText(self, text):
        self.info = text

    def addButton(self, text, role):
        btn = {"text": text, "role": role}
        self.buttons.append(btn)
        return btn

    def exec(self):
        self.clicked = self.buttons[_FakeBox.pick]

    def clickedButton(self):
        return self.clicked

    def texts(self):
        return [b["text"] for b in self.buttons]


class _FakeServices:
    opened = []

    @staticmethod
    def openUrl(url):
        _FakeServices.opened.append(url.toString())
        return True


def test_update_checked_new_version_offers_download_and_page(nr, app, window, monkeypatch):
    """有新版本且有附件：先给“下载新版本”，也给“打开下载页”兜底。"""
    _FakeServices.opened = []
    monkeypatch.setattr(mw_mod, "QDesktopServices", _FakeServices)
    monkeypatch.setattr(mw_mod, "QMessageBox", _FakeBox)
    started = []
    monkeypatch.setattr(window, "_start_update_download",
                        lambda info, asset: started.append((info, asset)))

    info = {"version": "v9.9.9", "notes": "新功能", "url": "https://example.com/rel",
            "assets": [{"name": "NovelReader-Portable.exe", "url": "https://x.test/a.exe",
                        "size": 10, "id": 7, "api_url": "https://api.test/assets/7",
                        "digest": "sha256:abc"}]}
    _FakeBox.pick = 0  # 点“下载新版本”
    window._on_update_checked(True, info, "", silent=False)
    box = _FakeBox.instance
    assert box.text.startswith("发现新版本 v9.9.9")
    assert box.texts() == ["下载新版本", "打开下载页", "稍后"]
    assert started and started[0][1]["name"] == "NovelReader-Portable.exe"
    assert _FakeServices.opened == []
    assert nr.SETTINGS.value("app/last_update_prompted", "", type=str) == "v9.9.9"

    # 点“打开下载页”走浏览器
    _FakeBox.pick = 1
    window._on_update_checked(True, info, "", silent=False)
    assert _FakeServices.opened == ["https://example.com/rel"]

    # 静默模式同一个版本不再重复提醒
    _FakeServices.opened.clear()
    started.clear()
    window._on_update_checked(True, info, "", silent=True)
    assert _FakeServices.opened == [] and started == []


def test_update_checked_without_assets_only_offers_page(nr, app, window, monkeypatch):
    _FakeServices.opened = []
    monkeypatch.setattr(mw_mod, "QDesktopServices", _FakeServices)
    monkeypatch.setattr(mw_mod, "QMessageBox", _FakeBox)
    info = {"version": "v9.9.9", "notes": "", "url": "https://example.com/rel",
            "assets": []}
    nr.SETTINGS.remove("app/last_update_prompted")
    _FakeBox.pick = 0
    window._on_update_checked(True, info, "", silent=False)
    assert _FakeBox.instance.texts() == ["打开下载页", "稍后"]
    assert _FakeServices.opened == ["https://example.com/rel"]


# ---------------- 更新包下载、校验与替换 ----------------


def _chunks(payload):
    def gen(url, headers, timeout):
        for i in range(0, len(payload), 8):
            yield payload[i:i + 8]
    return gen


def test_download_update_asset_verifies_digest(nr, tmp_path, monkeypatch):
    import hashlib

    import novelreader.update as update_mod

    payload = b"u" * 64
    asset = {"name": "NovelReader-Portable.exe", "size": len(payload), "id": 7,
             "api_url": "https://api.test/releases/assets/7",
             "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}
    seen = []
    monkeypatch.setattr(update_mod, "_iter_asset_chunks",
                        lambda url, headers, timeout: seen.append((url, headers))
                        or _chunks(payload)(url, headers, timeout))
    dest = tmp_path / "updates" / "NovelReader-Portable.exe"
    progress = []
    out = update_mod.download_update_asset(
        asset, str(dest), progress=lambda d, t: progress.append((d, t)))
    assert out == str(dest)
    assert dest.read_bytes() == payload
    assert progress[-1] == (len(payload), len(payload))
    assert not os.path.exists(str(dest) + ".part")
    # 有附件 id 时走 API 端点并带 Accept: application/octet-stream
    assert seen[0][0] == "https://api.test/releases/assets/7"
    assert seen[0][1]["Accept"] == "application/octet-stream"


def test_download_update_asset_rejects_bad_digest_or_short_file(nr, tmp_path, monkeypatch):
    import novelreader.update as update_mod

    payload = b"z" * 32
    monkeypatch.setattr(update_mod, "_iter_asset_chunks", _chunks(payload))
    dest = tmp_path / "u.exe"

    bad = {"name": "u.exe", "url": "https://x.test/u.exe", "size": len(payload),
           "digest": "sha256:" + "0" * 64}
    with pytest.raises(nr.SourceError) as ei:
        update_mod.download_update_asset(bad, str(dest))
    assert "校验失败" in str(ei.value)
    assert not dest.exists() and not os.path.exists(str(dest) + ".part")

    short = {"name": "u.exe", "url": "https://x.test/u.exe",
             "size": len(payload) + 10, "digest": ""}
    with pytest.raises(nr.SourceError) as ei:
        update_mod.download_update_asset(short, str(dest))
    assert "不完整" in str(ei.value)
    assert not dest.exists()

    cancelled = {"name": "u.exe", "url": "https://x.test/u.exe",
                 "size": len(payload), "digest": ""}
    with pytest.raises(nr.SourceError) as ei:
        update_mod.download_update_asset(cancelled, str(dest), cancel=lambda: True)
    assert "取消" in str(ei.value)
    assert not dest.exists()

    no_url = {"name": "u.exe", "size": len(payload)}
    with pytest.raises(nr.SourceError) as ei:
        update_mod.download_update_asset(no_url, str(dest))
    assert "没有下载地址" in str(ei.value)


def test_replace_executable_swaps_and_cleans_old(nr, tmp_path):
    from novelreader.update import cleanup_old_executable, replace_executable

    target = tmp_path / "NovelReader.exe"
    target.write_bytes(b"old-binary")
    downloaded = tmp_path / "dl" / "NovelReader.exe"
    downloaded.parent.mkdir()
    downloaded.write_bytes(b"new-binary")

    old = replace_executable(str(downloaded), str(target))
    assert old == str(target) + ".old"
    assert target.read_bytes() == b"new-binary"
    assert (tmp_path / "NovelReader.exe.old").read_bytes() == b"old-binary"
    assert not downloaded.exists()

    cleanup_old_executable(str(target))
    assert not (tmp_path / "NovelReader.exe.old").exists()


def test_replace_executable_rolls_back_on_failure(nr, tmp_path, monkeypatch):
    import novelreader.update as update_mod

    target = tmp_path / "NovelReader.exe"
    target.write_bytes(b"old-binary")
    downloaded = tmp_path / "new.exe"
    downloaded.write_bytes(b"new-binary")

    def boom(*a, **k):
        raise OSError("磁盘满了")

    monkeypatch.setattr(update_mod.shutil, "move", boom)
    with pytest.raises(nr.SourceError) as ei:
        update_mod.replace_executable(str(downloaded), str(target))
    assert "替换程序文件失败" in str(ei.value)
    assert target.read_bytes() == b"old-binary"  # 回滚：程序还能照常启动


def test_update_download_thread_reports_done(nr, app, tmp_path, monkeypatch):
    import novelreader.update as update_mod

    from novelreader.threads import UpdateDownloadThread

    payload = b"p" * 40
    monkeypatch.setattr(update_mod, "_iter_asset_chunks", _chunks(payload))
    asset = {"name": "u.exe", "url": "https://x.test/u.exe", "size": len(payload),
             "digest": ""}
    thread = UpdateDownloadThread(asset, str(tmp_path / "u.exe"))
    progress = []
    done = []
    thread.progress.connect(lambda d, t: progress.append((d, t)))
    thread.done.connect(lambda ok, path, err: done.append((ok, path, err)))
    thread.run()
    assert done and done[0][0] is True, done
    assert done[0][1].endswith("u.exe") and os.path.isfile(done[0][1])
    assert progress and progress[-1] == (len(payload), len(payload))


def test_download_done_prompts_install_and_opens_folder(nr, app, window, tmp_path, monkeypatch):
    """下载完成 → 提示“立即替换并重启 / 打开所在文件夹”；源码运行时不提供替换。"""
    monkeypatch.setattr(mw_mod, "QMessageBox", _FakeBox)
    _FakeServices.opened = []
    monkeypatch.setattr(mw_mod, "QDesktopServices", _FakeServices)
    window._update_dl_info = {"version": "v9.9.9"}
    path = tmp_path / "NovelReader-Portable.exe"
    path.write_bytes(b"x")

    _FakeBox.pick = 0  # 源码环境没有“立即替换并重启”，第一个按钮是“打开所在文件夹”
    window._on_update_dl_done(True, str(path), "")
    assert _FakeBox.instance.texts() == ["打开所在文件夹", "关闭"]
    assert _FakeServices.opened == [QUrl.fromLocalFile(str(tmp_path)).toString()]


def test_download_done_install_when_frozen(nr, app, window, tmp_path, monkeypatch):
    monkeypatch.setattr(mw_mod, "QMessageBox", _FakeBox)
    monkeypatch.setattr(mw_mod.sys, "frozen", True, raising=False)
    installed = []
    monkeypatch.setattr(window, "_install_update", lambda path: installed.append(path))
    window._update_dl_info = {"version": "v9.9.9"}
    _FakeBox.pick = 0  # “立即替换并重启”
    window._on_update_dl_done(True, str(tmp_path / "NovelReader-Portable.exe"), "")
    assert _FakeBox.instance.texts() == ["立即替换并重启", "打开所在文件夹", "关闭"]
    assert installed and installed[0].endswith("NovelReader-Portable.exe")


def test_download_failed_shows_warning_but_cancel_is_silent(nr, app, window, monkeypatch):
    warnings = []
    _FakeBox.warning = staticmethod(lambda *a, **k: warnings.append(a))
    monkeypatch.setattr(mw_mod, "QMessageBox", _FakeBox)
    window._on_update_dl_done(False, "", "HTTP 503")
    assert len(warnings) == 1 and "503" in warnings[0][2]
    window._on_update_dl_done(False, "", "已取消下载更新包")
    assert len(warnings) == 1


def test_update_download_thread_cancel_reports_done(nr, app, tmp_path, monkeypatch):
    """取消也要回报结果，否则界面上的进度框和“正在下载”状态永远收不回来。"""
    import novelreader.update as update_mod

    from novelreader.threads import UpdateDownloadThread

    monkeypatch.setattr(update_mod, "_iter_asset_chunks", _chunks(b"c" * 32))
    asset = {"name": "u.exe", "url": "https://x.test/u.exe", "size": 32, "digest": ""}
    thread = UpdateDownloadThread(asset, str(tmp_path / "u.exe"))
    thread.cancel()
    done = []
    thread.done.connect(lambda ok, path, err: done.append((ok, path, err)))
    thread.run()
    assert done and done[0][0] is False
    assert "取消" in done[0][2]
    assert not (tmp_path / "u.exe").exists()


def test_install_update_flushes_settings_then_restarts(nr, app, window, tmp_path, monkeypatch):
    """替换后必须“先关窗口落盘 → 放掉单实例锁 → 再启动新进程”，否则新进程会误以为已有实例。"""
    calls = []
    monkeypatch.setattr(mw_mod, "replace_executable",
                        lambda src, target: calls.append(("replace", src, target)) or target + ".old")

    class _FakeProcess:
        @staticmethod
        def startDetached(program, args):
            calls.append(("start", program))
            return True

    monkeypatch.setattr(mw_mod, "QProcess", _FakeProcess)

    class _FakeGuard:
        closed = False

        def close(self):
            calls.append(("unlock",))
            _FakeGuard.closed = True

    guard = _FakeGuard()
    window._instance_guard = guard
    orig_close = window.close

    def spy_close():
        calls.append(("close",))
        return orig_close()

    monkeypatch.setattr(window, "close", spy_close)
    quit_calls = []
    monkeypatch.setattr(mw_mod.QApplication, "quit",
                        staticmethod(lambda *a: quit_calls.append(True)))
    window._install_update(str(tmp_path / "new.exe"))
    kinds = [c[0] for c in calls]
    assert kinds == ["replace", "close", "unlock", "start"], kinds
    assert calls[3][1] == mw_mod.sys.executable
    assert guard.closed is True
    assert quit_calls == [True]


def test_single_instance_guard_close_releases_lock(nr, tmp_path):
    from novelreader.app import SingleInstanceGuard
    key = "NovelReader.test.%d" % os.getpid()
    lock_path = str(tmp_path / "instance.lock")
    guard = SingleInstanceGuard(key, lock_path)
    assert guard.acquired is True
    guard.close()
    assert guard.acquired is False
    guard.close()  # 重复关闭不抛异常
    other = SingleInstanceGuard(key, lock_path)
    assert other.acquired is True  # 锁确实放掉了：新进程（更新重启）能拿到
    other.close()
