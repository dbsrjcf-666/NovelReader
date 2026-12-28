"""删除小说：文件 + 附属文件 + 元数据/阅读记录清理，书架与详情页入口。"""
import json

import pytest

from conftest import pump

import novelreader.ui.shelf_mixin as shelf_mixin_mod


class _FakeMessageBox:
    Yes = 1
    No = 0
    Warning = 2
    answer = Yes
    warnings = []

    @classmethod
    def question(cls, *args, **kwargs):
        return cls.answer

    @classmethod
    def warning(cls, *args, **kwargs):
        cls.warnings.append(args)


def _write_book(path, tag="A"):
    text = ("《删除测试书%s》\n作者：作者\n章节：2\n\n"
            "第1章 开始\n\n正文%s-1\n\n"
            "第2章 继续\n\n正文%s-2\n\n" % (tag, tag, tag))
    path.write_text(text, encoding="utf-8")
    return text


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


# ---------------- 纯逻辑：文件与记录清理 ----------------

def test_delete_book_files_removes_auxiliary_files(nr, tmp_path):
    path = tmp_path / "删除测试书.txt"
    _write_book(path)
    suffix_files = []
    for suffix in (".meta.json", ".missing.json", ".part", ".resume.json",
                   ".download.json", ".update.part", ".update.json", ".tmp"):
        p = tmp_path / ("删除测试书.txt" + suffix)
        p.write_text("x", encoding="utf-8")
        suffix_files.append(p)
    tag = nr._download_tag(str(path))
    chunk = tmp_path / (".zxcs_%s.part" % tag)
    chunk.write_text("x", encoding="utf-8")
    other = tmp_path / "别的书.txt"
    other.write_text("别动我", encoding="utf-8")
    other_meta = tmp_path / "别的书.txt.meta.json"
    other_meta.write_text("{}", encoding="utf-8")

    removed, failed = nr.delete_book_files(str(path))

    assert failed == []
    assert not path.exists()
    assert all(not p.exists() for p in suffix_files)
    assert not chunk.exists()
    assert other.exists() and other_meta.exists()
    assert str(path) in removed


def test_delete_book_files_clears_central_meta(nr, tmp_path):
    path = tmp_path / "指纹书.txt"
    _write_book(path, "指纹")
    nr.save_book_meta(str(path), title="指纹书", book_url="https://x.test/b/1")
    fp = nr.book_fingerprint(str(path))
    assert fp and nr._central_meta_lookup(fp).get("title") == "指纹书"

    nr.delete_book_files(str(path))

    assert nr._central_meta_lookup(fp) == {}


def test_delete_book_files_reports_failure_and_keeps_meta(nr, tmp_path, monkeypatch):
    path = tmp_path / "删不掉的书.txt"
    _write_book(path, "锁住")
    nr.save_book_meta(str(path), title="删不掉的书")
    real_remove = nr.book_delete.os.remove

    def fake_remove(target):
        if nr.safe_key(target) == nr.safe_key(str(path)):
            raise PermissionError("文件被占用")
        return real_remove(target)

    monkeypatch.setattr(nr.book_delete.os, "remove", fake_remove)

    removed, failed = nr.delete_book_files(str(path))

    assert path.exists()
    assert any(p == str(path) for p, _msg in failed)
    assert "文件被占用" in failed[0][1]
    assert nr.load_book_meta(str(path)).get("title") == "删不掉的书"
    assert str(path) not in removed


def test_clean_book_settings_removes_progress_and_lists(nr, tmp_path):
    path = tmp_path / "书.txt"
    _write_book(path, "设置")
    key = nr.safe_key(str(path))
    other = str(tmp_path / "另一本.txt")
    nr.SETTINGS.setValues({
        "progress/" + key: 0.5,
        "progress/pos/" + key: 123,
        "bookmarks/" + key: "[]",
        "recent/files": json.dumps([str(path), other], ensure_ascii=False),
        "shelf/order": json.dumps([other, str(path)], ensure_ascii=False),
        "app/last_book": str(path),
        "progress/" + nr.safe_key(other): 0.1,
    })

    nr.clean_book_settings(str(path))

    assert not nr.SETTINGS.contains("progress/" + key)
    assert not nr.SETTINGS.contains("progress/pos/" + key)
    assert not nr.SETTINGS.contains("bookmarks/" + key)
    assert not nr.SETTINGS.contains("app/last_book")
    assert json.loads(nr.SETTINGS.value("recent/files")) == [other]
    assert json.loads(nr.SETTINGS.value("shelf/order")) == [other]
    assert nr.SETTINGS.contains("progress/" + nr.safe_key(other))


# ---------------- 界面入口 ----------------

def test_shelf_item_menu_has_delete_action(nr, app, clean_settings):
    from novelreader.ui.shelf_page import ShelfPage

    page = ShelfPage()
    try:
        got = []
        page.delete_requested.connect(got.append)
        menu = page._build_item_menu(r"C:\fake\书.txt")
        actions = [a for a in menu.actions() if "删除小说" in a.text()]
        assert actions, [a.text() for a in menu.actions()]
        actions[0].trigger()
        assert got == [r"C:\fake\书.txt"]
        menu.deleteLater()
    finally:
        page.close()
        page.deleteLater()
        pump(app, 30)


def test_detail_page_delete_button_and_clear(nr, app, clean_settings, tmp_path):
    from novelreader.ui.detail_page import BookDetailPage

    path = tmp_path / "详情书.txt"
    _write_book(path, "详情")
    page = BookDetailPage()
    try:
        page.set_book(nr.Book(str(path)), str(path))
        assert page.delete_btn.isHidden() is False
        got = []
        page.delete_requested.connect(got.append)
        page.delete_btn.click()
        assert got == [str(path)]

        page.clear_book()
        assert page.path == "" and page.book is None
        assert page.delete_btn.isHidden() is True
        assert page.update_btn.isHidden() is True
        assert page.start_btn.isHidden() is True
        assert page.toc_list.count() == 0
    finally:
        page.close()
        page.deleteLater()
        pump(app, 30)


def test_delete_book_removes_files_and_cleans_records(nr, app, window, tmp_path, monkeypatch):
    path = tmp_path / "要删掉的书.txt"
    _write_book(path, "流程")
    nr.save_book_meta(str(path), title="要删掉的书", source_key="bqg9",
                      book_url="https://x.test/book/1")
    key = nr.safe_key(str(path))
    nr.SETTINGS.setValues({
        "progress/" + key: 0.4,
        "progress/pos/" + key: 400,
        "bookmarks/" + key: "[]",
        "recent/files": json.dumps([str(path)], ensure_ascii=False),
        "shelf/order": json.dumps([str(path)], ensure_ascii=False),
        "app/last_book": str(path),
    })
    (tmp_path / "要删掉的书.txt.missing.json").write_text("{}", encoding="utf-8")
    (tmp_path / "要删掉的书.txt.update.part").write_text("x", encoding="utf-8")

    monkeypatch.setattr(shelf_mixin_mod, "QMessageBox", _FakeMessageBox)
    _FakeMessageBox.answer = _FakeMessageBox.Yes
    _FakeMessageBox.warnings = []
    rescans = []
    monkeypatch.setattr(window, "build_shelf", lambda: rescans.append(1))
    toasts = []
    monkeypatch.setattr(window.toast, "show_message",
                        lambda text, ms=1800: toasts.append(text))

    assert window.delete_book(str(path)) is True
    assert not path.exists()
    assert not (tmp_path / "要删掉的书.txt.missing.json").exists()
    assert not (tmp_path / "要删掉的书.txt.update.part").exists()
    assert not nr.SETTINGS.contains("progress/" + key)
    assert not nr.SETTINGS.contains("bookmarks/" + key)
    assert not nr.SETTINGS.contains("app/last_book")
    assert nr.SETTINGS.value("recent/files", "", type=str) in ("", "[]")
    assert rescans == [1]
    assert any("已删除" in t for t in toasts)


def test_delete_book_cancel_keeps_file(nr, app, window, tmp_path, monkeypatch):
    path = tmp_path / "取消删除.txt"
    _write_book(path, "取消")
    monkeypatch.setattr(shelf_mixin_mod, "QMessageBox", _FakeMessageBox)
    _FakeMessageBox.answer = _FakeMessageBox.No
    rescans = []
    monkeypatch.setattr(window, "build_shelf", lambda: rescans.append(1))

    assert window.delete_book(str(path)) is False
    assert path.exists()
    assert rescans == []


def test_delete_book_refuses_while_updating(nr, app, window, tmp_path, monkeypatch):
    path = tmp_path / "更新中的书.txt"
    _write_book(path, "更新")
    window._book_update_thread = object()
    window._book_update_path = str(path)
    try:
        toasts = []
        monkeypatch.setattr(window.toast, "show_message",
                            lambda text, ms=1800: toasts.append(text))
        assert window.delete_book(str(path)) is False
        assert path.exists()
        assert any("正在更新" in t for t in toasts)
    finally:
        window._book_update_thread = None
        window._book_update_path = ""


def test_delete_current_book_clears_reader_and_detail(nr, app, window, tmp_path, monkeypatch):
    path = tmp_path / "正在读的书.txt"
    _write_book(path, "当前")
    monkeypatch.setattr(shelf_mixin_mod, "QMessageBox", _FakeMessageBox)
    _FakeMessageBox.answer = _FakeMessageBox.Yes
    rescans = []
    monkeypatch.setattr(window, "build_shelf", lambda: rescans.append(1))

    window.show()
    pump(app, 20)
    window.open_book(str(path))
    pump(app, 80)
    window.show_book_detail(str(path))
    pump(app, 30)
    assert window.book is not None
    assert window.side_panel.detail_page.path == str(path)

    assert window.delete_book(str(path)) is True
    assert window.book is None
    assert window.side_panel.detail_page.path == ""
    assert window.side_panel.detail_page.delete_btn.isHidden() is True
    assert window.top_bar.btn_detail.isHidden() is True
    assert window.reader.toPlainText().strip() != ""
    assert rescans == [1]


def test_detail_delete_button_wired_to_main_window(nr, app, window, tmp_path, monkeypatch):
    path = tmp_path / "详情删除书.txt"
    _write_book(path, "详情删除")
    monkeypatch.setattr(shelf_mixin_mod, "QMessageBox", _FakeMessageBox)
    _FakeMessageBox.answer = _FakeMessageBox.Yes
    monkeypatch.setattr(window, "build_shelf", lambda: None)

    window.show()
    pump(app, 20)
    window.show_book_detail(str(path))
    pump(app, 30)
    window.side_panel.detail_page.delete_btn.click()
    pump(app, 30)

    assert not path.exists()
    assert window.side_panel.detail_page.path == ""


def test_shelf_delete_signal_wired_to_main_window(nr, app, window, tmp_path, monkeypatch):
    path = tmp_path / "书架删除书.txt"
    _write_book(path, "书架删除")
    monkeypatch.setattr(shelf_mixin_mod, "QMessageBox", _FakeMessageBox)
    _FakeMessageBox.answer = _FakeMessageBox.Yes
    monkeypatch.setattr(window, "build_shelf", lambda: None)

    window.side_panel.shelf_page.delete_requested.emit(str(path))
    pump(app, 20)

    assert not path.exists()
