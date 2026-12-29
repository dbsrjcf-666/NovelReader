"""设置页直接管理书源（启停/编辑域名）、单书源限速配置、搜索限流等待提示。"""
import json
import os

import pytest
from conftest import pump


@pytest.fixture()
def source_cfg(nr, clean_settings):
    """让每个用例都从内置默认书源配置开始，结束后恢复（BOOK_SOURCES 是全局单例）。"""
    path = nr.source_config_path()

    def _reset():
        try:
            os.remove(path)
        except OSError:
            pass
        for src in nr.BOOK_SOURCES.values():
            nr.SETTINGS.remove("sources/%s/base" % src.key)
        nr.apply_source_config()

    _reset()
    yield path
    _reset()


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------- 书源域名配置读写 ----------------

def test_configured_source_homes_reads_defaults_and_override(nr, source_cfg):
    assert nr.configured_source_homes("zxcs") == ["https://zxcs.zip"]
    assert nr.set_source_homes("zxcs", ["https://a.example", "https://b.example/"])
    assert nr.configured_source_homes("zxcs") == ["https://a.example", "https://b.example/"]
    assert _read(source_cfg)["zxcs"]["homes"] == ["https://a.example", "https://b.example/"]


def test_set_source_homes_applies_without_restart(nr, source_cfg):
    assert nr.set_source_homes("ttnovels", ["https://www.ttnovels.com", "https://m.ttnovels.com"])
    src = nr.BOOK_SOURCES["ttnovels"]
    assert src.home == "https://www.ttnovels.com"
    assert list(src.mirror_homes) == ["https://m.ttnovels.com"]


def test_set_source_homes_ignores_bad_values(nr, source_cfg):
    assert nr.set_source_homes("zxcs", ["不是网址", "ftp://x.example"]) is False
    assert nr.BOOK_SOURCES["zxcs"].home == "https://zxcs.zip"
    assert _read(source_cfg)["zxcs"]["homes"] == ["https://zxcs.zip"]  # 非法输入不落盘


def test_set_source_homes_drops_stale_cached_mirror(nr, source_cfg):
    """记住的“上次可用主域”不在新列表里时必须清掉，否则 apply 还会选回旧域名。"""
    nr.SETTINGS.setValue("sources/zxcs/base", "https://old.example")
    assert nr.set_source_homes("zxcs", ["https://new.example"])
    assert nr.SETTINGS.value("sources/zxcs/base", "", type=str) == ""
    assert nr.BOOK_SOURCES["zxcs"].home == "https://new.example"


def test_set_source_homes_keeps_cached_mirror_inside_new_list(nr, source_cfg):
    nr.SETTINGS.setValue("sources/zxcs/base", "https://mirror.example")
    assert nr.set_source_homes("zxcs", ["https://primary.example", "https://mirror.example"])
    assert nr.BOOK_SOURCES["zxcs"].home == "https://mirror.example"
    assert list(nr.BOOK_SOURCES["zxcs"].mirror_homes) == ["https://primary.example"]


def test_banshanren_homes_go_to_road_and_alt_homes(nr, source_cfg):
    assert nr.set_source_homes("banshanren", ["https://road.example/", "https://read1.example"])
    src = nr.BOOK_SOURCES["banshanren"]
    assert src.home == "https://road.example/"
    assert src.road_url == "https://road.example/"
    assert list(src.alt_homes) == ["https://read1.example"]


# ---------------- 书源启停 ----------------

def test_set_source_enabled_toggles_aggregate_list(nr, source_cfg):
    assert nr.set_source_enabled("qishuxia", False)
    assert nr.BOOK_SOURCES["qishuxia"].enabled is False
    assert "qishuxia" not in [s.key for s in nr.enabled_sources()]
    assert _read(source_cfg)["qishuxia"]["enabled"] is False

    assert nr.set_source_enabled("qishuxia", True)
    assert "qishuxia" in [s.key for s in nr.enabled_sources()]
    assert _read(source_cfg)["qishuxia"]["enabled"] is True


def test_set_source_enabled_rejects_unknown_key(nr, source_cfg):
    assert nr.set_source_enabled("no-such-source", False) is False


# ---------------- 单书源限速配置 ----------------

def test_rate_limit_fields_are_merged_and_applied(nr, source_cfg):
    data = _read(source_cfg) if os.path.isfile(source_cfg) else json.loads(
        json.dumps(nr.DEFAULT_SOURCE_CONFIG))
    data["zxcs"]["concurrency"] = 1
    data["zxcs"]["request_interval"] = 2.5
    with open(source_cfg, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)

    cfg = nr.load_source_config()
    assert cfg["zxcs"]["concurrency"] == 1
    assert cfg["zxcs"]["request_interval"] == 2.5
    nr.apply_source_config(cfg)
    src = nr.BOOK_SOURCES["zxcs"]
    assert src.concurrency == 1
    assert src.request_interval == 2.5


def test_rate_limit_fields_are_clamped_and_ignored_when_invalid(nr, source_cfg):
    data = json.loads(json.dumps(nr.DEFAULT_SOURCE_CONFIG))
    data["ttnovels"]["concurrency"] = 99
    data["ttnovels"]["request_interval"] = "很快"
    with open(source_cfg, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)

    cfg = nr.load_source_config()
    assert cfg["ttnovels"]["concurrency"] == 8  # 上限 8
    assert "request_interval" not in cfg["ttnovels"]
    nr.apply_source_config(cfg)
    assert nr.BOOK_SOURCES["ttnovels"].concurrency == 8


def test_default_sources_keep_their_own_rate_limits(nr, source_cfg):
    """没在 sources.json 里写限速字段时，书源自带的限速值不能被覆盖掉。"""
    nr.apply_source_config()
    assert nr.BOOK_SOURCES["alicesw"].concurrency == 2
    assert nr.BOOK_SOURCES["alicesw"].request_interval == 0.45


# ---------------- 设置页 UI ----------------

def test_settings_page_enable_checkbox_toggles_source(nr, app, source_cfg):
    page = nr.SettingsPage()
    try:
        check = page._source_enable_checks["zxcs"]
        assert check.isChecked() is True

        check.setChecked(False)
        assert nr.BOOK_SOURCES["zxcs"].enabled is False
        assert "zxcs" not in [s.key for s in nr.enabled_sources()]
        assert "已停用" in page._source_health_labels["zxcs"].text()
        assert "已停用" in page.test_label.text()

        check.setChecked(True)
        assert nr.BOOK_SOURCES["zxcs"].enabled is True
        assert "已启用" in page.test_label.text()
    finally:
        page.deleteLater()
        pump(app, 30)


def test_settings_page_edit_homes_dialog_applies(nr, app, source_cfg, monkeypatch):
    def _fake_exec(self):
        self._set_homes(["https://new.example", "https://old.example"])
        return nr.QDialog.Accepted

    monkeypatch.setattr(nr.SourceHomesDialog, "exec", _fake_exec)
    page = nr.SettingsPage()
    try:
        page._source_radios["zxcs"].setChecked(True)
        page.edit_source_homes()
        src = nr.BOOK_SOURCES["zxcs"]
        assert src.home == "https://new.example"
        assert list(src.mirror_homes) == ["https://old.example"]
        assert "new.example" in page._source_url_labels["zxcs"].toolTip()
        assert _read(source_cfg)["zxcs"]["homes"] == ["https://new.example",
                                                      "https://old.example"]
    finally:
        page.deleteLater()
        pump(app, 30)


def test_homes_dialog_rejects_bad_and_duplicate_domains(nr, app, monkeypatch):
    box = []
    monkeypatch.setattr(nr.QMessageBox, "warning", lambda *a, **k: box.append("warn"))
    monkeypatch.setattr(nr.QMessageBox, "information", lambda *a, **k: box.append("info"))
    dlg = nr.SourceHomesDialog("测试源", ["https://a.example"])
    try:
        dlg.url_edit.setText("a.example")  # 少了协议
        dlg._add()
        assert dlg.homes() == ["https://a.example"]
        dlg.url_edit.setText("https://www.a.example")  # 同一个站点的另一个写法
        dlg._add()
        assert dlg.homes() == ["https://a.example"]
        dlg.url_edit.setText("https://b.example")
        dlg._add()
        assert dlg.homes() == ["https://a.example", "https://b.example"]
        assert box == ["warn", "info"]
    finally:
        dlg.close()
        pump(app, 20)


# ---------------- 搜索限流等待提示 ----------------

def test_http_get_reports_rate_limit_and_5xx_waits(nr, monkeypatch):
    net_mod = nr.net

    class _Resp:
        def __init__(self, status, headers=None, body=b""):
            self.status_code = status
            self.headers = headers or {}
            self._body = body
            self.reason = ""
            self.url = ""

        def iter_content(self, size=65536):
            yield self._body

        def close(self):
            pass

    class _Session:
        def __init__(self, responses):
            self.responses = list(responses)
            self.calls = 0
            self.headers = {}

        def request(self, method, url, **kwargs):
            self.calls += 1
            return self.responses.pop(0)

    session = _Session([
        _Resp(429, {"Retry-After": "3"}),
        _Resp(503, {"Retry-After": "2"}),
        _Resp(200, {}, b"<html>ok</html>"),
    ])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    monkeypatch.setattr(net_mod.time, "sleep", lambda *_: None)
    net_mod._host_paused_until.clear()

    seen = []
    prev = net_mod.set_wait_callback(seen.append)
    try:
        assert net_mod.http_get("https://busy.test/a", use_cache=False,
                                retries=2) == "<html>ok</html>"
    finally:
        net_mod.set_wait_callback(prev)
    assert any("限流" in m and "3 秒" in m for m in seen), seen
    assert any("HTTP 503" in m and "2 秒" in m for m in seen), seen


def test_search_thread_forwards_wait_and_clears_callback(nr, app):
    net_mod = nr.net

    class _SlowSource:
        key = "zxcs"

        def search(self, keyword, page):
            net_mod.notify_wait("站点限流（HTTP 429），约 8 秒后重试…")
            return "结果页"

    thread = nr.SearchThread(_SlowSource(), "凡人", 1)
    got = []
    thread.waiting.connect(got.append)
    thread.done.connect(lambda ok, res, msg: got.append((ok, res)))
    thread.run()
    assert got[0] == "站点限流（HTTP 429），约 8 秒后重试…"
    assert got[1] == (True, "结果页")
    assert getattr(net_mod._wait_callback_local, "callback", None) is None


def test_aggregate_search_forwards_wait_per_source(nr, app):
    net_mod = nr.net

    class _Src:
        def __init__(self, key):
            self.key = key

        def search(self, keyword, page):
            net_mod.notify_wait("站点限流（HTTP 429），约 5 秒后重试…")
            return "结果页"

    thread = nr.SearchAllThread("凡人", [_Src("a"), _Src("b")])
    got = []
    thread.waiting.connect(lambda k, m: got.append((k, m)))
    thread.run()
    pump(app, 60)
    assert ("a", "站点限流（HTTP 429），约 5 秒后重试…") in got
    assert ("b", "站点限流（HTTP 429），约 5 秒后重试…") in got


def test_wait_message_reaches_search_status_label(nr, app, clean_settings, tmp_path):
    nr.SETTINGS.setValue("shelf/folder", str(tmp_path))
    dlg = nr.OnlineSearchDialog(None, "bqg9")
    try:
        dlg.search_thread = object()  # 模拟搜索进行中
        dlg._search_started = 0
        dlg._on_search_wait("站点限流（HTTP 429），约 8 秒后重试…")
        assert "站点限流" in dlg.status_label.text()
        dlg._tick_search()
        assert "站点限流" in dlg.status_label.text()
        assert "已 " in dlg.status_label.text()  # 仍然带着已用秒数
    finally:
        dlg.search_thread = None
        dlg.close()
        pump(app, 30)
