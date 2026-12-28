"""书源四步诊断（首页/搜索/目录/正文 + HTML 转储）与启动自动巡检。"""
import json
import time

import pytest

import novelreader.net as net_mod


class _DiagSource:
    key = "diagtest"
    name = "诊断测试源"
    home = "https://h.test/"
    probe_keyword = "斗破苍穹"

    def __init__(self, search_error=None, hits=True, toc_error=None,
                 chapters=None, chapter_error=None, chapter_text=None):
        self.search_error = search_error
        self.hits = hits
        self.toc_error = toc_error
        self.chapters = chapters if chapters is not None else 2
        self.chapter_error = chapter_error
        self.chapter_body = chapter_text if chapter_text is not None else "正" * 120
        self.calls = []

    def search(self, keyword, page=1):
        self.calls.append("search")
        if self.search_error:
            raise self.search_error
        from novelreader.models import BookHit, SearchPage
        if not self.hits:
            return SearchPage([], 1, 1)
        return SearchPage([BookHit("斗破苍穹", "https://h.test/book/1", "作者")], 1, 1)

    def toc(self, book_url):
        self.calls.append("toc")
        if self.toc_error:
            raise self.toc_error
        from novelreader.models import BookMeta, ChapterRef
        meta = BookMeta(title="斗破苍穹")
        return meta, [ChapterRef("第%d章" % (i + 1), "https://h.test/c/%d" % (i + 1))
                      for i in range(self.chapters)]

    def chapter_text(self, url):
        self.calls.append("chapter:" + url)
        if self.chapter_error:
            raise self.chapter_error
        return self.chapter_body


def _run_diag(nr, app, source):
    from novelreader.threads import SourceDiagThread
    thread = SourceDiagThread(source)
    done = []
    thread.done.connect(lambda ok, steps, dump: done.append((ok, steps, dump)))
    thread.run()
    assert done, "诊断线程没有回报结果"
    return done[0]


def _patch_home(monkeypatch, text="<html>" + "x" * 400 + "</html>", error=None):
    def fake(url, source=None, **kwargs):
        if error:
            raise error
        net_mod._record_capture(url, text)  # 真 http_get 抓到页面也会这样留一份
        return text
    monkeypatch.setattr(net_mod, "http_get", fake)


def test_source_diag_all_steps_ok(nr, app, monkeypatch):
    from novelreader.threads import summarize_diag
    _patch_home(monkeypatch)
    ok, steps, dump = _run_diag(nr, app, _DiagSource())
    assert ok is True
    assert [s["step"] for s in steps] == ["首页", "搜索", "目录", "正文"]
    assert all(s["ok"] for s in steps), steps
    assert "2 章" in steps[2]["msg"] and "120 字" in steps[3]["msg"]
    assert dump == ""
    assert summarize_diag(steps) == "正常（4 步通过）"


def test_source_diag_reports_search_failure_with_reason(nr, app, monkeypatch):
    from novelreader.threads import summarize_diag
    _patch_home(monkeypatch)
    ok, steps, dump = _run_diag(nr, app, _DiagSource(search_error=nr.SourceError("连接超时")))
    assert ok is False
    assert [s["step"] for s in steps] == ["首页", "搜索"]
    assert steps[0]["ok"] is True
    assert steps[1]["ok"] is False and "超时" in steps[1]["msg"]
    summary = summarize_diag(steps, dump)
    assert summary.startswith("搜索：连接超时")
    assert "source_diag_diagtest_" in summary


def test_source_diag_reports_toc_and_chapter_failures(nr, app, monkeypatch):
    _patch_home(monkeypatch)
    ok, steps, _dump = _run_diag(nr, app, _DiagSource(toc_error=nr.SourceError("目录页解析失败")))
    assert ok is False
    assert steps[-1]["step"] == "目录" and "目录页解析失败" in steps[-1]["msg"]

    ok, steps, _dump = _run_diag(nr, app, _DiagSource(chapter_text="短"))
    assert ok is False
    assert steps[-1]["step"] == "正文" and "过短" in steps[-1]["msg"]

    ok, steps, _dump = _run_diag(nr, app, _DiagSource(chapters=0))
    assert ok is False
    assert steps[-1]["step"] == "目录" and "为空" in steps[-1]["msg"]


def test_source_diag_home_failure_does_not_block_other_steps(nr, app, monkeypatch):
    """首页（含“回家的路”这类死域名）打不开只是提示，搜索/目录/正文仍然继续验证。"""
    from novelreader.threads import summarize_diag
    _patch_home(monkeypatch, error=nr.SourceError("连接超时"))
    ok, steps, _dump = _run_diag(nr, app, _DiagSource())
    assert ok is True  # 搜索/目录/正文都通就算可用
    assert steps[0]["ok"] is False and "超时" in steps[0]["msg"]
    assert [s["step"] for s in steps] == ["首页", "搜索", "目录", "正文"]
    summary = summarize_diag(steps, "")
    assert summary.startswith("可用（首页 打不开")


def test_source_diag_search_without_hits_stops_early(nr, app, monkeypatch):
    _patch_home(monkeypatch)
    src = _DiagSource(hits=False)
    ok, steps, _dump = _run_diag(nr, app, src)
    assert ok is True
    assert [s["step"] for s in steps] == ["首页", "搜索"]
    assert "没有搜到结果" in steps[1]["msg"]
    assert "toc" not in src.calls


class _DirectSource(_DiagSource):
    """整本文件型书源：没有目录/章节页，只有 book_info()。"""
    supports_direct_download = True

    def __init__(self, file_url="https://dl.test/斗破苍穹.txt", error=None):
        super().__init__()
        self.file_url = file_url
        self.book_info_error = error
        self.calls = []

    def book_info(self, book_url):
        self.calls.append("book_info")
        if self.book_info_error:
            raise self.book_info_error
        from novelreader.models import BookFile
        info = BookFile(source_name=self.name, book_url=book_url)
        info.file_url = self.file_url
        return info


def test_source_diag_direct_download_source_checks_book_page(nr, app, monkeypatch):
    _patch_home(monkeypatch)
    src = _DirectSource()
    ok, steps, _dump = _run_diag(nr, app, src)
    assert ok is True
    assert [s["step"] for s in steps] == ["首页", "搜索", "书籍页"]
    assert "整本下载链接" in steps[-1]["msg"]
    assert "toc" not in src.calls and "book_info" in src.calls

    ok, steps, _dump = _run_diag(nr, app, _DirectSource(file_url=""))
    assert ok is False
    assert steps[-1]["step"] == "书籍页" and "下载链接" in steps[-1]["msg"]

    ok, steps, _dump = _run_diag(
        nr, app, _DirectSource(error=nr.SourceError("书籍页没有找到 TXT 下载链接")))
    assert ok is False
    assert steps[-1]["step"] == "书籍页" and "下载链接" in steps[-1]["msg"]


def test_source_diag_dumps_html_on_failure(nr, app, monkeypatch):
    import os

    _patch_home(monkeypatch)
    _ok, _steps, dump = _run_diag(nr, app, _DiagSource(search_error=nr.SourceError("挂了")))
    assert dump and os.path.isfile(dump)
    assert os.path.basename(dump).startswith("source_diag_diagtest_")
    head = open(dump, encoding="utf-8").read(200)
    assert "https://h.test/" in head  # 转储里带上抓到的页面来源


def test_net_capture_records_pages_per_thread(nr, monkeypatch):
    """诊断用的页面捕获走线程局部状态：别的线程抓的页不会混进来。"""
    class _Resp:
        status_code = 200
        headers = {}
        reason = "OK"

        def iter_content(self, size=65536):
            yield b"<html>CAPTURED</html>"

        def close(self):
            pass

    class _Session:
        def request(self, method, url, **kwargs):
            return _Resp()

    monkeypatch.setattr(net_mod, "_http_session", lambda: _Session())
    assert net_mod.stop_capture() == []  # 没开启捕获时是空

    captured = net_mod.start_capture()
    net_mod.http_get("https://cap.test/a", use_cache=False)
    items = net_mod.stop_capture()
    assert captured and items[0][0] == "https://cap.test/a"
    assert "CAPTURED" in items[0][1]
    assert net_mod.stop_capture() == []  # 收尾后不再记录


def test_settings_page_diag_updates_health_and_label(nr, app, clean_settings):
    from novelreader.ui.settings_page import SettingsPage
    page = SettingsPage()
    try:
        page._probe_key = "diagtest"
        steps = [{"step": "首页", "ok": True, "msg": "正常"},
                 {"step": "搜索", "ok": False, "msg": "连接超时"}]
        page._on_diag_done(False, steps, "")
        label = page.test_label.text()
        assert "✘" in label and "连接超时" in label
        data = json.loads(nr.SETTINGS.value("source_health", "{}"))
        assert data["diagtest"]["ok"] is False
        assert data["diagtest"]["msg"].startswith("搜索：连接超时")

        ok_steps = [{"step": "首页", "ok": True, "msg": "正常"}]
        page._on_diag_done(True, ok_steps, "")
        assert page.test_btn.isEnabled()
        data = json.loads(nr.SETTINGS.value("source_health", "{}"))
        assert data["diagtest"]["ok"] is True
    finally:
        page.close()


def test_search_dialog_marks_unhealthy_source_in_combo(nr, app, clean_settings, tmp_path):
    nr.SETTINGS.setValue("shelf/folder", str(tmp_path))
    nr.SETTINGS.setValue("source_health", json.dumps(
        {"bqg9": {"ok": False, "msg": "超时", "time": 1}}, ensure_ascii=False))
    dlg = nr.OnlineSearchDialog(None, "bqg9")
    try:
        idx = dlg.source_combo.findData("bqg9")
        assert idx >= 0
        assert "上次检测不可用" in dlg.source_combo.itemText(idx)
        # 只是标注，仍然可以选
        assert dlg.source_combo.itemData(idx) == "bqg9"
    finally:
        dlg.close()


# ---------------- 健康记录并发写 + 巡检区分“连通”与“可用” ----------------

def test_save_source_health_item_is_thread_safe(nr, clean_settings):
    """自动巡检 / 手动诊断 / 设置页检测同时写：不同书源的记录不能互相覆盖。"""
    import threading

    def worker(key):
        for _ in range(5):
            nr.save_source_health_item(key, True, "正常 %s" % key)

    threads = [threading.Thread(target=worker, args=("src%d" % i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5.0)
    data = nr.load_source_health()
    assert sorted(data) == ["src%d" % i for i in range(8)]
    assert all(item["ok"] is True and item["verified"] is True for item in data.values())


def test_save_source_health_item_records_unverified(nr, clean_settings):
    nr.save_source_health_item("bqg9", True, "能连上但没搜到结果", verified=False)
    item = nr.load_source_health()["bqg9"]
    assert item["ok"] is True and item["verified"] is False


def test_probe_all_marks_empty_hits_as_unverified(nr, app, clean_settings):
    """搜索 0 条只算“仅连通”，不能算正常可用。"""
    from novelreader.models import BookHit, SearchPage

    class WithHits:
        key = "probe_hits"
        name = "有结果"
        enabled = True
        probe_keyword = "斗破苍穹"

        def search(self, keyword, page=1):
            return SearchPage([BookHit("书", "https://h.test/1")], 1, 1)

    class NoHits:
        key = "probe_none"
        name = "没结果"
        enabled = True
        probe_keyword = "斗破苍穹"

        def search(self, keyword, page=1):
            return SearchPage([], 1, 1)

    saved = dict(nr.BOOK_SOURCES)
    nr.BOOK_SOURCES.clear()
    nr.BOOK_SOURCES.update({"probe_hits": WithHits(), "probe_none": NoHits()})
    got = []
    try:
        thread = nr.SourceProbeAllThread()
        thread.one.connect(lambda key, ok, msg, verified: got.append((key, ok, msg, verified)))
        thread.run()
    finally:
        nr.BOOK_SOURCES.clear()
        nr.BOOK_SOURCES.update(saved)
    by_key = {k: (ok, msg, verified) for k, ok, msg, verified in got}
    assert by_key["probe_hits"][0] is True and by_key["probe_hits"][2] is True
    assert by_key["probe_none"][0] is True and by_key["probe_none"][2] is False
    assert "未验证" in by_key["probe_none"][1]


def test_settings_page_shows_partial_health_state(nr, app, clean_settings):
    from novelreader.ui.settings_page import SettingsPage

    nr.save_source_health_item("bqg9", True, "能连上，但没有搜到结果", verified=False)
    page = SettingsPage()
    try:
        label = page._source_health_labels["bqg9"]
        assert "⚠" in label.text() and "仅连通" in label.text()
        assert "没验证" in label.toolTip()

        page._on_probe_all_one("bqg9", True, "能连上，但没有搜到结果（未验证目录/正文）",
                               False)
        page._probe_all = None
        page._on_probe_all_done()
        assert "仅能连通" in page.test_label.text()
    finally:
        page.close()


def test_background_probe_partial_state_toast(nr, app, clean_settings, tmp_path, monkeypatch):
    nr.SETTINGS.setValue("shelf/folder", str(tmp_path))
    window = nr.MainWindow()
    try:
        from conftest import pump
        toasts = []
        monkeypatch.setattr(window.toast, "show_message",
                            lambda text, ms=1800: toasts.append(text))
        window._probe_all_result = {"ok": 0, "partial": 0, "failed": []}
        window._on_bg_probe_one("bqg9", True, "能连上，但没搜到结果", False)
        assert window._probe_all_result["partial"] == 1
        assert window._probe_all_result["ok"] == 0
        window._on_bg_probe_done()
        assert toasts and "仅能连通" in toasts[0]
        assert nr.load_source_health()["bqg9"]["verified"] is False
        pump(app, 20)
    finally:
        window.close()


# ---------------- 启动自动巡检 ----------------


@pytest.fixture()
def window(nr, app, clean_settings, tmp_path):
    nr.SETTINGS.setValue("shelf/folder", str(tmp_path))
    win = nr.MainWindow()
    yield win
    try:
        win.close()
    except Exception:
        pass
    from conftest import pump
    pump(app, 20)


def test_auto_probe_is_skipped_when_health_is_fresh(nr, app, window, monkeypatch):
    started = []
    monkeypatch.setattr(window, "_start_background_source_probe",
                        lambda: started.append(True))
    fresh = {src.key: {"ok": True, "msg": "ok", "time": time.time()}
             for src in nr.enabled_sources()}
    nr.SETTINGS.setValue("source_health", json.dumps(fresh, ensure_ascii=False))
    window.cfg["auto_check_sources"] = True
    window.maybe_auto_probe_sources()
    assert started == []


def test_auto_probe_runs_when_health_is_stale_or_missing(nr, app, window, monkeypatch):
    started = []
    monkeypatch.setattr(window, "_start_background_source_probe",
                        lambda: started.append(True))
    window.cfg["auto_check_sources"] = True

    nr.SETTINGS.setValue("source_health", "{}")  # 第一次运行：完全没有记录
    window.maybe_auto_probe_sources()
    assert started == [True]

    old = {src.key: {"ok": True, "msg": "ok", "time": time.time() - 8 * 86400}
           for src in nr.enabled_sources()}
    nr.SETTINGS.setValue("source_health", json.dumps(old, ensure_ascii=False))
    window.maybe_auto_probe_sources()
    assert started == [True, True]

    window.cfg["auto_check_sources"] = False  # 关掉开关就不巡检
    window.maybe_auto_probe_sources()
    assert len(started) == 2


def test_background_probe_reports_failed_sources(nr, app, window, monkeypatch):
    toasts = []
    monkeypatch.setattr(window.toast, "show_message",
                        lambda text, ms=1800: toasts.append(text))
    window._probe_all_result = {"ok": 3, "failed": []}
    window._on_bg_probe_one("bqg9", True, "正常，返回 19 条结果")
    window._on_bg_probe_one("yunxuange", False, "失败：请求超时")
    assert window._probe_all_result["ok"] == 4
    assert len(window._probe_all_result["failed"]) == 1
    data = json.loads(nr.SETTINGS.value("source_health", "{}"))
    assert data["yunxuange"]["ok"] is False
    assert data["bqg9"]["ok"] is True

    window._on_bg_probe_done()
    assert toasts and "1 个书源不可用" in toasts[0]
    assert window._probe_all_thread is None
