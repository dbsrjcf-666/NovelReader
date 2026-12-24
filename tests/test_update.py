import json

import pytest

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
         "size": 123}])
    monkeypatch.setattr(net_mod, "http_get", lambda *a, **k: json.dumps(payload))
    info = nr.check_for_update()
    assert info is not None
    assert info["version"] == "v9.9.9"
    assert info["notes"] == "更新说明"
    assert info["assets"][0]["name"] == "NovelReader-Portable.exe"
    assert info["url"].endswith("v9.9.9")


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


def test_update_checked_new_version_opens_dialog(nr, app, window, monkeypatch):
    """有新版本：弹自定义对话框；点“前往下载”打开 Release 页面。"""
    opened = []

    class FakeServices:
        @staticmethod
        def openUrl(url):
            opened.append(url.toString())
            return True

    monkeypatch.setattr(mw_mod, "QDesktopServices", FakeServices)

    class FakeBox:
        clicked = None
        Information = 1
        AcceptRole = 2
        RejectRole = 3

        class _Btn:
            def __init__(self, name):
                self.name = name

        def __init__(self, *a, **k):
            FakeBox.instance = self
            self.buttons = []

        def setWindowTitle(self, *a):
            pass

        def setIcon(self, *a):
            pass

        def setText(self, text):
            self.text = text

        def setInformativeText(self, text):
            self.info = text

        def addButton(self, text, role):
            b = FakeBox._Btn(text)
            self.buttons.append(b)
            return b

        def exec(self):
            self.clicked = self.buttons[0]  # 点“前往下载”

        def clickedButton(self):
            return self.clicked

    monkeypatch.setattr(mw_mod, "QMessageBox", FakeBox)
    info = {"version": "v9.9.9", "notes": "新功能", "url": "https://example.com/rel",
            "assets": []}
    window._on_update_checked(True, info, "", silent=False)
    assert FakeBox.instance.text.startswith("发现新版本 v9.9.9")
    assert opened == ["https://example.com/rel"]
    assert nr.SETTINGS.value("app/last_update_prompted", "", type=str) == "v9.9.9"

    # 静默模式同一个版本不再重复提醒
    opened.clear()
    window._on_update_checked(True, info, "", silent=True)
    assert opened == []
