"""搜索历史：最近 20 条、去重、持久化、下拉选择与清空。"""
import json


def test_remember_search_dedupes_and_caps(nr, clean_settings):
    assert nr.load_search_history() == []
    assert nr.remember_search("斗破苍穹") == ["斗破苍穹"]
    assert nr.remember_search("完美世界") == ["完美世界", "斗破苍穹"]
    # 重复关键词只移到最前，不新增
    assert nr.remember_search("斗破苍穹") == ["斗破苍穹", "完美世界"]

    for i in range(25):
        nr.remember_search("词%d" % i)
    history = nr.load_search_history()
    assert len(history) == 20
    assert history[0] == "词24" and "词4" not in history
    # 持久化在 settings 里
    raw = json.loads(nr.SETTINGS.value(nr.SEARCH_HISTORY_KEY, "", type=str))
    assert raw == history


def test_load_search_history_tolerates_bad_data(nr, clean_settings):
    nr.SETTINGS.setValue(nr.SEARCH_HISTORY_KEY, "not json")
    assert nr.load_search_history() == []

    nr.SETTINGS.setValue(nr.SEARCH_HISTORY_KEY,
                         json.dumps(["a", "", "a", 123, "  b "]))
    assert nr.load_search_history() == ["a", "123", "b"]

    assert nr.remember_search("   ") == ["a", "123", "b"]


def _dialog(nr, clean_settings, tmp_path):
    nr.SETTINGS.setValue("shelf/folder", str(tmp_path))
    return nr.OnlineSearchDialog(None, "bqg9")


def test_dialog_combo_shows_history_and_can_clear(nr, app, clean_settings, tmp_path):
    nr.remember_search("完美世界")
    nr.remember_search("斗破苍穹")
    dlg = _dialog(nr, clean_settings, tmp_path)
    try:
        combo = dlg.keyword_combo
        assert combo.isEditable()
        assert dlg.edit is combo.lineEdit()
        assert [combo.itemText(i) for i in range(combo.count())] == ["斗破苍穹", "完美世界"]
        assert dlg.history_btn.isEnabled() is True

        combo.setCurrentIndex(1)  # 从下拉里选历史词 → 填进输入框
        assert dlg.edit.text() == "完美世界"

        dlg.history_btn.click()  # 清空历史
        assert nr.load_search_history() == []
        assert combo.count() == 0
        assert dlg.history_btn.isEnabled() is False
        assert dlg.edit.text() == "完美世界"  # 输入框里已经打的字保留
    finally:
        dlg.close()


def test_do_search_remembers_keyword_once_per_first_page(nr, app, clean_settings,
                                                          tmp_path, monkeypatch):
    import novelreader.ui.net_search as ns_mod

    class _Signal:
        def connect(self, *a, **k):
            pass

    class _FakeThread:
        def __init__(self, *a, **k):
            self.done = _Signal()
            self.waiting = _Signal()

        def start(self):
            pass

    monkeypatch.setattr(ns_mod, "SearchThread", _FakeThread)
    dlg = _dialog(nr, clean_settings, tmp_path)
    try:
        monkeypatch.setattr(dlg, "_search_running", lambda: False)
        dlg.edit.setText("  凡人修仙传  ")
        dlg.do_search(1)
        assert nr.load_search_history() == ["凡人修仙传"]
        assert [dlg.keyword_combo.itemText(i)
                for i in range(dlg.keyword_combo.count())] == ["凡人修仙传"]
        assert dlg.edit.text().strip() == "凡人修仙传"  # 刷新下拉不影响正在输入的文字

        # 翻页（page>1）不会重复记录/不换词
        dlg.search_thread = None
        dlg.search_timer.stop()
        dlg.edit.setText("斗破苍穹")
        dlg.do_search(2)
        assert nr.load_search_history() == ["凡人修仙传"]
    finally:
        dlg.search_thread = None
        dlg.search_timer.stop()
        dlg.close()
