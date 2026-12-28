import json
import os

import pytest
from PySide6.QtCore import QUrl

from conftest import pump

import novelreader.net as net_mod
import novelreader.ui.update_mixin as um_mod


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
    monkeypatch.setattr(um_mod, "QDesktopServices", _FakeServices)
    monkeypatch.setattr(um_mod, "QMessageBox", _FakeBox)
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
    monkeypatch.setattr(um_mod, "QDesktopServices", _FakeServices)
    monkeypatch.setattr(um_mod, "QMessageBox", _FakeBox)
    info = {"version": "v9.9.9", "notes": "", "url": "https://example.com/rel",
            "assets": []}
    nr.SETTINGS.remove("app/last_update_prompted")
    _FakeBox.pick = 0
    window._on_update_checked(True, info, "", silent=False)
    assert _FakeBox.instance.texts() == ["打开下载页", "稍后"]
    assert _FakeServices.opened == ["https://example.com/rel"]


def test_update_checked_without_digest_or_exe_only_offers_page(nr, app, window, monkeypatch):
    """sha256 缺失 / 只有 zip 压缩包时都不提供“下载新版本”，只给打开下载页。"""
    _FakeServices.opened = []
    monkeypatch.setattr(um_mod, "QDesktopServices", _FakeServices)
    monkeypatch.setattr(um_mod, "QMessageBox", _FakeBox)
    info = {"version": "v9.9.9", "notes": "", "url": "https://example.com/rel",
            "assets": [{"name": "NovelReader-Portable.exe", "url": "https://x.test/a.exe",
                        "size": 10, "digest": ""}]}
    nr.SETTINGS.remove("app/last_update_prompted")
    _FakeBox.pick = 0
    window._on_update_checked(True, info, "", silent=False)
    assert _FakeBox.instance.texts() == ["打开下载页", "稍后"]
    assert "SHA-256" in _FakeBox.instance.info
    assert _FakeServices.opened == ["https://example.com/rel"]

    # 只有 zip 压缩包：不能自动安装，同样只给下载页
    _FakeServices.opened.clear()
    info2 = {"version": "v9.9.9", "notes": "", "url": "https://example.com/rel",
             "assets": [{"name": "NovelReader-onedir-win64.zip", "url": "https://x.test/a.zip",
                         "size": 10, "digest": "sha256:abc"}]}
    nr.SETTINGS.remove("app/last_update_prompted")
    window._on_update_checked(True, info2, "", silent=False)
    assert _FakeBox.instance.texts() == ["打开下载页", "稍后"]
    assert _FakeServices.opened == ["https://example.com/rel"]


def test_update_check_failure_offers_releases_page(nr, app, window, monkeypatch):
    """检查更新失败（例如 api.github.com 连不上）：给一个明确的“打开 Releases 页面”入口。"""
    _FakeServices.opened = []
    monkeypatch.setattr(um_mod, "QDesktopServices", _FakeServices)
    monkeypatch.setattr(um_mod, "QMessageBox", _FakeBox)
    _FakeBox.pick = 0  # 点“打开 Releases 页面”
    window._on_update_checked(False, None, "请求超时", silent=False)
    box = _FakeBox.instance
    assert box.texts() == ["打开 Releases 页面", "关闭"]
    assert "请求超时" in box.info and "Releases" in box.info
    assert _FakeServices.opened == [um_mod.UPDATE_RELEASES_URL]

    _FakeServices.opened.clear()
    _FakeBox.pick = 1  # 点“关闭”：不打开任何链接
    window._on_update_checked(False, None, "请求超时", silent=False)
    assert _FakeServices.opened == []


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
    import hashlib

    import novelreader.update as update_mod

    payload = b"z" * 32
    good_digest = "sha256:" + hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(update_mod, "_iter_asset_chunks", _chunks(payload))
    dest = tmp_path / "u.exe"

    bad = {"name": "u.exe", "url": "https://x.test/u.exe", "size": len(payload),
           "digest": "sha256:" + "0" * 64}
    with pytest.raises(nr.SourceError) as ei:
        update_mod.download_update_asset(bad, str(dest))
    assert "校验失败" in str(ei.value)
    assert not dest.exists() and not os.path.exists(str(dest) + ".part")

    short = {"name": "u.exe", "url": "https://x.test/u.exe",
             "size": len(payload) + 10, "digest": good_digest}
    with pytest.raises(nr.SourceError) as ei:
        update_mod.download_update_asset(short, str(dest))
    assert "不完整" in str(ei.value)
    assert not dest.exists()

    cancelled = {"name": "u.exe", "url": "https://x.test/u.exe",
                 "size": len(payload), "digest": good_digest}
    with pytest.raises(nr.SourceError) as ei:
        update_mod.download_update_asset(cancelled, str(dest), cancel=lambda: True)
    assert "取消" in str(ei.value)
    assert not dest.exists()

    no_url = {"name": "u.exe", "size": len(payload)}
    with pytest.raises(nr.SourceError) as ei:
        update_mod.download_update_asset(no_url, str(dest))
    assert "没有下载地址" in str(ei.value)


def test_download_update_asset_requires_digest(nr, tmp_path, monkeypatch):
    """Release 没声明 SHA-256：直接拒绝下载，不能“无校验也算成功”。"""
    import novelreader.update as update_mod

    calls = []
    monkeypatch.setattr(update_mod, "_iter_asset_chunks",
                        lambda url, headers, timeout: calls.append(url))
    dest = tmp_path / "u.exe"
    asset = {"name": "NovelReader-Portable.exe",
             "url": "https://github.com/o/r/releases/download/v1/NovelReader-Portable.exe",
             "size": 32, "digest": ""}
    with pytest.raises(nr.SourceError) as ei:
        update_mod.download_update_asset(asset, str(dest))
    assert "SHA-256" in str(ei.value) and "手动下载" in str(ei.value)
    assert calls == []  # 没有校验信息就一次网络请求都不发
    assert not dest.exists()


# ---------------- 国内镜像回退 ----------------


def _route_chunks(routes, calls, error):
    """按域名决定每个下载源返回什么（bytes 内容 / 异常实例）；没配置的按 error 失败。"""
    def gen(url, headers, timeout):
        calls.append((url, dict(headers)))
        host = url.split("/")[2]
        item = routes.get(host, error)
        if isinstance(item, Exception):
            raise item
        for i in range(0, len(item), 8):
            yield item[i:i + 8]
    return gen


def test_asset_candidates_official_then_mirrors(nr, clean_settings):
    import novelreader.update as update_mod

    direct = "https://github.com/o/r/releases/download/v1.0/NovelReader-Portable.exe"
    asset = {"name": "NovelReader-Portable.exe", "id": 9, "url": direct,
             "api_url": "https://api.github.com/repos/o/r/releases/assets/9"}
    cands = update_mod.asset_candidates(asset, mirrors=["https://m1.test/", "https://m2.test"])
    assert [c["label"] for c in cands] == ["GitHub 官方", "GitHub 官方", "m1.test", "m2.test"]
    assert cands[0]["url"].endswith("/releases/assets/9") and cands[0]["api"] is True
    assert cands[1]["url"] == direct and cands[1]["api"] is False
    assert cands[2]["url"] == "https://m1.test/" + direct  # 镜像 = 前缀 + github.com 原始链接
    assert len({c["url"] for c in cands}) == 4

    # 只有 API 端点、没有 github.com 原始链接时拼不出镜像地址
    only_api = {"api_url": "https://api.github.com/repos/o/r/releases/assets/9"}
    cands = update_mod.asset_candidates(only_api)
    assert len(cands) == 1 and cands[0]["api"] is True


def test_update_mirrors_can_be_overridden_or_disabled(nr, clean_settings):
    import novelreader.update as update_mod

    assert update_mod.update_mirrors() == list(nr.UPDATE_MIRROR_PREFIXES)
    nr.SETTINGS.setValue(update_mod.MIRRORS_KEY,
                         json.dumps(["https://mirror.test", "https://m2.test/"]))
    assert update_mod.update_mirrors() == ["https://mirror.test/", "https://m2.test/"]

    nr.SETTINGS.setValue(update_mod.MIRRORS_KEY, "[]")  # 关掉镜像，只用官方
    assert update_mod.update_mirrors() == []
    asset = {"url": "https://github.com/o/r/releases/download/v1/u.exe"}
    assert [c["label"] for c in update_mod.asset_candidates(asset)] == ["GitHub 官方"]

    nr.SETTINGS.setValue(update_mod.MIRRORS_KEY, "not json")  # 写坏了退回内置默认
    assert update_mod.update_mirrors() == list(nr.UPDATE_MIRROR_PREFIXES)


def test_download_falls_back_to_mirror_when_official_fails(nr, clean_settings, tmp_path,
                                                            monkeypatch):
    import hashlib

    import novelreader.update as update_mod

    payload = b"m" * 64
    direct = "https://github.com/o/r/releases/download/v1/u.exe"
    asset = {"name": "u.exe", "size": len(payload), "url": direct,
             "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}
    nr.SETTINGS.setValue(update_mod.MIRRORS_KEY,
                         json.dumps(["https://dead.test/", "https://good.test/"]))
    calls = []
    monkeypatch.setattr(
        update_mod, "_iter_asset_chunks",
        _route_chunks({"good.test": payload}, calls, nr.SourceError("连接被重置")))
    notes = []
    dest = tmp_path / "u.exe"
    out = update_mod.download_update_asset(asset, str(dest), note=notes.append)
    assert out == str(dest) and dest.read_bytes() == payload
    assert [u for u, _h in calls] == [direct,
                                      "https://dead.test/" + direct,
                                      "https://good.test/" + direct]
    assert "第 2/3 个下载源" in notes[1] and "dead.test" in notes[1]
    assert notes[-1].startswith("正在从 good.test 下载")
    assert not os.path.exists(str(dest) + ".part")


def test_download_skips_mirror_serving_wrong_bytes(nr, clean_settings, tmp_path, monkeypatch):
    """镜像传坏/被篡改：SHA-256 不一致就换下一个下载源，最终拿到正确文件。"""
    import hashlib

    import novelreader.update as update_mod

    payload = b"g" * 64
    direct = "https://github.com/o/r/releases/download/v1/u.exe"
    asset = {"name": "u.exe", "size": len(payload), "url": direct,
             "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}
    nr.SETTINGS.setValue(update_mod.MIRRORS_KEY,
                         json.dumps(["https://corrupt.test/", "https://ok.test/"]))
    calls = []
    monkeypatch.setattr(
        update_mod, "_iter_asset_chunks",
        _route_chunks({"corrupt.test": b"x" * 64, "ok.test": payload},
                      calls, nr.SourceError("连接超时")))
    dest = tmp_path / "u.exe"
    out = update_mod.download_update_asset(asset, str(dest))
    assert dest.read_bytes() == payload
    assert out == str(dest)
    hosts = [u.split("/")[2] for u, _h in calls]
    assert hosts[-1] == "ok.test" and "corrupt.test" in hosts
    assert not os.path.exists(str(dest) + ".part")


def test_download_reports_tried_sources_when_all_fail(nr, clean_settings, tmp_path, monkeypatch):
    import novelreader.update as update_mod

    direct = "https://github.com/o/r/releases/download/v1/u.exe"
    asset = {"name": "u.exe", "size": 16, "url": direct, "digest": "sha256:" + "0" * 64}
    nr.SETTINGS.setValue(update_mod.MIRRORS_KEY, json.dumps(["https://m1.test/"]))
    calls = []
    monkeypatch.setattr(update_mod, "_iter_asset_chunks",
                        _route_chunks({}, calls, nr.SourceError("连接被重置")))
    dest = tmp_path / "u.exe"
    with pytest.raises(nr.SourceError) as ei:
        update_mod.download_update_asset(asset, str(dest))
    msg = str(ei.value)
    assert "已尝试 2 个下载源" in msg and "连接被重置" in msg
    assert [u.split("/")[2] for u, _h in calls] == ["github.com", "m1.test"]
    assert not dest.exists() and not os.path.exists(str(dest) + ".part")


def test_update_download_thread_reports_source_notes(nr, app, clean_settings, tmp_path,
                                                     monkeypatch):
    import hashlib

    import novelreader.update as update_mod

    from novelreader.threads import UpdateDownloadThread

    payload = b"t" * 48
    direct = "https://github.com/o/r/releases/download/v1/u.exe"
    asset = {"name": "u.exe", "url": direct, "size": len(payload),
             "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}
    nr.SETTINGS.setValue(update_mod.MIRRORS_KEY, json.dumps(["https://ok.test/"]))
    calls = []
    monkeypatch.setattr(
        update_mod, "_iter_asset_chunks",
        _route_chunks({"ok.test": payload}, calls, nr.SourceError("连接被重置")))
    thread = UpdateDownloadThread(asset, str(tmp_path / "u.exe"))
    notes = []
    done = []
    thread.note.connect(notes.append)
    thread.done.connect(lambda ok, path, err: done.append((ok, path, err)))
    thread.run()
    assert done and done[0][0] is True, done
    assert len(notes) == 2
    assert "GitHub 官方" in notes[0] and "ok.test" in notes[1]


def test_slow_mirror_is_abandoned_for_next_source(nr, clean_settings, tmp_path, monkeypatch):
    """镜像连得上但龟速：观察窗口一过就换下一个源，不用等它把 50MB 磨完。"""
    import hashlib

    import novelreader.update as update_mod

    payload = b"s" * 64
    direct = "https://github.com/o/r/releases/download/v1/u.exe"
    asset = {"name": "u.exe", "size": len(payload), "url": direct,
             "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}
    nr.SETTINGS.setValue(update_mod.MIRRORS_KEY,
                         json.dumps(["https://slow.test/", "https://fast.test/"]))
    calls = []
    clock = [1000.0]
    monkeypatch.setattr(update_mod.time, "monotonic", lambda: clock[0])

    def gen(url, headers, timeout):
        host = url.split("/")[2]
        calls.append(host)
        if host == "github.com":
            raise nr.SourceError("连接被重置")
        if host == "slow.test":
            for _ in range(8):  # 每 5 秒才来 1 KB（约 0.2 KB/s），远低于阈值
                clock[0] += 5.0
                yield b"x" * 1024
            return
        for i in range(0, len(payload), 8):
            yield payload[i:i + 8]

    monkeypatch.setattr(update_mod, "_iter_asset_chunks", gen)
    notes = []
    dest = tmp_path / "u.exe"
    out = update_mod.download_update_asset(asset, str(dest), note=notes.append)
    assert out == str(dest) and dest.read_bytes() == payload
    assert calls == ["github.com", "slow.test", "fast.test"]
    assert len(notes) == 3
    assert "速度过慢" in notes[-1]  # 换源提示里带上上一个源的失败原因
    assert not os.path.exists(str(dest) + ".part")


def test_official_source_is_not_abandoned_for_being_slow(nr, clean_settings, tmp_path,
                                                         monkeypatch):
    """慢速判据只对镜像生效：官方源再慢也换无可换，只能下完。"""
    import hashlib

    import novelreader.update as update_mod

    payload = b"o" * 6144
    direct = "https://github.com/o/r/releases/download/v1/u.exe"
    asset = {"name": "u.exe", "size": len(payload), "url": direct,
             "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}
    nr.SETTINGS.setValue(update_mod.MIRRORS_KEY, json.dumps(["https://m1.test/"]))
    calls = []
    clock = [1000.0]
    monkeypatch.setattr(update_mod.time, "monotonic", lambda: clock[0])

    def gen(url, headers, timeout):
        calls.append(url.split("/")[2])
        for i in range(0, len(payload), 1024):
            clock[0] += 5.0  # 30 秒才下完 6 KB：镜像早被放弃了，官方不走这个判据
            yield payload[i:i + 1024]

    monkeypatch.setattr(update_mod, "_iter_asset_chunks", gen)
    dest = tmp_path / "u.exe"
    out = update_mod.download_update_asset(asset, str(dest))
    assert out == str(dest) and dest.read_bytes() == payload
    assert calls == ["github.com"]  # 一次成功，没切镜像


def test_progress_dialog_shows_download_source(nr, app, window, monkeypatch):
    class _Dlg:
        def __init__(self):
            self.texts = []
            self.maximum = None
            self.value = None

        def setLabelText(self, text):
            self.texts.append(text)

        def setMaximum(self, v):
            self.maximum = v

        def setValue(self, v):
            self.value = v

    dlg = _Dlg()
    window._update_dl_dialog = dlg
    window._on_update_dl_note("正在从 ghproxy.net 下载更新包（第 3/4 个下载源）…")
    assert dlg.texts[-1].startswith("正在从 ghproxy.net")
    window._on_update_dl_progress(1024 * 1024, 4 * 1024 * 1024)
    assert "ghproxy.net" in dlg.texts[-1]
    assert "1.0 MB" in dlg.texts[-1] and "4.0 MB" in dlg.texts[-1]
    assert dlg.maximum == 100 and dlg.value == 25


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

    monkeypatch.setattr(update_mod.shutil, "copyfile", boom)
    with pytest.raises(nr.SourceError) as ei:
        update_mod.replace_executable(str(downloaded), str(target))
    assert "替换程序文件失败" in str(ei.value)
    assert target.read_bytes() == b"old-binary"  # 回滚：程序还能照常启动
    assert not (tmp_path / "NovelReader.exe.new").exists()
    assert downloaded.exists()  # 失败时下载包保留，可以手动复制过去


def test_replace_executable_rolls_back_when_swap_fails(nr, tmp_path, monkeypatch):
    """原 exe 已改名成 .old 后，把 .new 换上去失败：必须恢复旧文件，不能看 target 是否存在。"""
    import novelreader.update as update_mod

    target = tmp_path / "NovelReader.exe"
    target.write_bytes(b"old-binary")
    downloaded = tmp_path / "new.exe"
    downloaded.write_bytes(b"new-binary")
    real_replace = update_mod.os.replace

    def fake_replace(src, dst):
        if str(src).endswith(".new"):
            raise OSError("换名失败")
        return real_replace(src, dst)

    monkeypatch.setattr(update_mod.os, "replace", fake_replace)
    with pytest.raises(nr.SourceError) as ei:
        update_mod.replace_executable(str(downloaded), str(target))
    assert "替换程序文件失败" in str(ei.value)
    assert target.read_bytes() == b"old-binary"
    assert not (tmp_path / "NovelReader.exe.old").exists()
    assert not (tmp_path / "NovelReader.exe.new").exists()


def test_replace_executable_rejects_truncated_copy(nr, tmp_path, monkeypatch):
    """跨盘复制只写了一半：校验大小不一致就中止，旧程序原封不动。"""
    import novelreader.update as update_mod

    target = tmp_path / "NovelReader.exe"
    target.write_bytes(b"old-binary")
    downloaded = tmp_path / "new.exe"
    downloaded.write_bytes(b"new-binary")
    real_copy = update_mod.shutil.copyfile

    def short_copy(src, dst):
        real_copy(src, dst)
        with open(dst, "wb") as f:  # 模拟只落盘了一半
            f.write(b"new-")

    monkeypatch.setattr(update_mod.shutil, "copyfile", short_copy)
    with pytest.raises(nr.SourceError) as ei:
        update_mod.replace_executable(str(downloaded), str(target))
    assert "替换程序文件失败" in str(ei.value)
    assert target.read_bytes() == b"old-binary"
    assert not (tmp_path / "NovelReader.exe.new").exists()


def test_pick_update_asset_only_accepts_exe(nr):
    import novelreader.update as update_mod

    zip_only = [{"name": "NovelReader-onedir-win64.zip", "digest": "sha256:a"}]
    assert update_mod.pick_update_asset(zip_only) is None  # 压缩包不能自动安装
    both = [{"name": "NovelReader-onedir-win64.zip"},
            {"name": "NovelReader-Portable.exe"}]
    assert update_mod.pick_update_asset(both)["name"] == "NovelReader-Portable.exe"
    other_exe = [{"name": "NovelReader-onedir-win64.zip"}, {"name": "NovelReader.exe"}]
    assert update_mod.pick_update_asset(other_exe)["name"] == "NovelReader.exe"
    assert update_mod.pick_update_asset([]) is None


def test_auto_install_block_reason(nr, monkeypatch):
    import novelreader.update as update_mod

    portable = {"name": "NovelReader-Portable.exe"}
    zip_asset = {"name": "NovelReader-onedir-win64.zip"}
    monkeypatch.delattr(update_mod.sys, "frozen", raising=False)
    assert "源码" in update_mod.auto_install_block_reason(portable, "x.exe")

    monkeypatch.setattr(update_mod.sys, "frozen", True, raising=False)
    monkeypatch.delattr(update_mod.sys, "_MEIPASS", raising=False)
    # 单文件便携版：可以自动替换
    assert update_mod.auto_install_block_reason(portable, "NovelReader-Portable.exe") == ""
    # zip 永远不自动安装
    assert ".exe" in update_mod.auto_install_block_reason(zip_asset, "a.zip")

    # 文件夹版（onedir）：不能用单文件便携版覆盖
    exe_dir = os.path.join(str(nr._TEST_TMP), "app")
    monkeypatch.setattr(update_mod.sys, "_MEIPASS", os.path.join(exe_dir, "_internal"),
                        raising=False)
    reason = update_mod.auto_install_block_reason(
        portable, "NovelReader-Portable.exe", executable=os.path.join(exe_dir, "NovelReader.exe"))
    assert "onedir" in reason and "zip" in reason


def test_update_download_thread_reports_done(nr, app, tmp_path, monkeypatch):
    import hashlib

    import novelreader.update as update_mod

    from novelreader.threads import UpdateDownloadThread

    payload = b"p" * 40
    monkeypatch.setattr(update_mod, "_iter_asset_chunks", _chunks(payload))
    asset = {"name": "u.exe", "url": "https://x.test/u.exe", "size": len(payload),
             "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}
    thread = UpdateDownloadThread(asset, str(tmp_path / "u.exe"))
    progress = []
    done = []
    thread.progress.connect(lambda d, t: progress.append((d, t)))
    thread.done.connect(lambda ok, path, err: done.append((ok, path, err)))
    thread.run()
    assert done and done[0][0] is True, done
    assert done[0][1].endswith("u.exe") and os.path.isfile(done[0][1])
    assert progress and progress[-1] == (len(payload), len(payload))
    assert thread.digest_verified is True  # 下载成功即已通过 SHA-256 校验


def test_download_done_prompts_install_and_opens_folder(nr, app, window, tmp_path, monkeypatch):
    """下载完成 → 提示“立即替换并重启 / 打开所在文件夹”；源码运行时不提供替换。"""
    monkeypatch.setattr(um_mod, "QMessageBox", _FakeBox)
    _FakeServices.opened = []
    monkeypatch.setattr(um_mod, "QDesktopServices", _FakeServices)
    window._update_dl_info = {"version": "v9.9.9"}
    window._update_dl_asset = {"name": "NovelReader-Portable.exe", "digest": "sha256:abc"}
    path = tmp_path / "NovelReader-Portable.exe"
    path.write_bytes(b"x")

    _FakeBox.pick = 0  # 源码环境没有“立即替换并重启”，第一个按钮是“打开所在文件夹”
    window._on_update_dl_done(True, str(path), "")
    assert _FakeBox.instance.texts() == ["打开所在文件夹", "关闭"]
    assert _FakeServices.opened == [QUrl.fromLocalFile(str(tmp_path)).toString()]


def test_download_done_install_when_frozen(nr, app, window, tmp_path, monkeypatch):
    monkeypatch.setattr(um_mod, "QMessageBox", _FakeBox)
    monkeypatch.setattr(um_mod.sys, "frozen", True, raising=False)
    installed = []
    monkeypatch.setattr(window, "_install_update", lambda path: installed.append(path))
    window._update_dl_info = {"version": "v9.9.9"}
    window._update_dl_asset = {"name": "NovelReader-Portable.exe", "digest": "sha256:abc"}
    _FakeBox.pick = 0  # “立即替换并重启”
    window._on_update_dl_done(True, str(tmp_path / "NovelReader-Portable.exe"), "")
    assert _FakeBox.instance.texts() == ["立即替换并重启", "打开所在文件夹", "关闭"]
    assert installed and installed[0].endswith("NovelReader-Portable.exe")


def test_download_done_without_digest_never_offers_install(nr, app, window, tmp_path, monkeypatch):
    """没有 SHA-256 校验信息的更新包：即使已下载也不提供“立即替换并重启”。"""
    warnings = []
    monkeypatch.setattr(_FakeBox, "warning",
                        staticmethod(lambda *a, **k: warnings.append(a)), raising=False)
    monkeypatch.setattr(um_mod, "QMessageBox", _FakeBox)
    monkeypatch.setattr(um_mod.sys, "frozen", True, raising=False)
    installed = []
    monkeypatch.setattr(window, "_install_update", lambda path: installed.append(path))
    window._update_dl_info = {"version": "v9.9.9"}
    window._update_dl_asset = {"name": "NovelReader-Portable.exe", "digest": ""}
    window._on_update_dl_done(True, str(tmp_path / "NovelReader-Portable.exe"), "")
    assert installed == []
    assert len(warnings) == 1 and "SHA-256" in warnings[0][2]


def test_download_done_onedir_refuses_portable_replace(nr, app, window, tmp_path, monkeypatch):
    """文件夹版（onedir）不能用单文件便携版覆盖：只给“打开所在文件夹”，并说明原因。"""
    monkeypatch.setattr(um_mod, "QMessageBox", _FakeBox)
    monkeypatch.setattr(um_mod.sys, "frozen", True, raising=False)
    exe_dir = tmp_path / "NovelReader"
    exe_dir.mkdir()
    monkeypatch.setattr(um_mod.sys, "_MEIPASS", str(exe_dir / "_internal"), raising=False)
    monkeypatch.setattr(um_mod.sys, "executable", str(exe_dir / "NovelReader.exe"))
    installed = []
    monkeypatch.setattr(window, "_install_update", lambda path: installed.append(path))
    window._update_dl_info = {"version": "v9.9.9"}
    window._update_dl_asset = {"name": "NovelReader-Portable.exe", "digest": "sha256:abc"}
    _FakeBox.pick = 0
    window._on_update_dl_done(True, str(tmp_path / "NovelReader-Portable.exe"), "")
    assert _FakeBox.instance.texts() == ["打开所在文件夹", "关闭"]
    assert "onedir" in _FakeBox.instance.info
    assert installed == []


def test_download_failed_shows_warning_but_cancel_is_silent(nr, app, window, monkeypatch):
    warnings = []
    _FakeBox.warning = staticmethod(lambda *a, **k: warnings.append(a))
    monkeypatch.setattr(um_mod, "QMessageBox", _FakeBox)
    window._on_update_dl_done(False, "", "HTTP 503")
    assert len(warnings) == 1 and "503" in warnings[0][2]
    window._on_update_dl_done(False, "", "已取消下载更新包")
    assert len(warnings) == 1


def test_update_download_thread_cancel_reports_done(nr, app, tmp_path, monkeypatch):
    """取消也要回报结果，否则界面上的进度框和“正在下载”状态永远收不回来。"""
    import novelreader.update as update_mod

    from novelreader.threads import UpdateDownloadThread

    monkeypatch.setattr(update_mod, "_iter_asset_chunks", _chunks(b"c" * 32))
    asset = {"name": "u.exe", "url": "https://x.test/u.exe", "size": 32,
             "digest": "sha256:" + "0" * 64}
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
    monkeypatch.setattr(um_mod, "replace_executable",
                        lambda src, target: calls.append(("replace", src, target)) or target + ".old")

    class _FakeProcess:
        @staticmethod
        def startDetached(program, args):
            calls.append(("start", program))
            return True

    monkeypatch.setattr(um_mod, "QProcess", _FakeProcess)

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
    monkeypatch.setattr(um_mod.QApplication, "quit",
                        staticmethod(lambda *a: quit_calls.append(True)))
    window._install_update(str(tmp_path / "new.exe"))
    kinds = [c[0] for c in calls]
    assert kinds == ["replace", "close", "unlock", "start"], kinds
    assert calls[3][1] == um_mod.sys.executable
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
