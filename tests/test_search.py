import pytest

from conftest import pump


@pytest.fixture()
def window(nr, app, clean_settings, tmp_path):
    nr.SETTINGS.setValue("shelf/folder", str(tmp_path))
    win = nr.MainWindow()
    win.show()
    pump(app, 30)
    yield win
    try:
        win.close()
    except Exception:
        pass
    pump(app, 30)


def _make_book(tmp_path):
    path = tmp_path / "搜索测试.txt"
    chapter1 = ("第一章 开端\n" + "这是一段普通的内容，用来占位置。\n" * 6
                + "这里第一次提到斗破苍穹这部作品。\n"
                + "接下来是第二章之前的过渡内容。\n" * 4)
    chapter2 = ("第二章 继续\n" + "又一段无关的话。\n" * 6
                + "第二次出现斗破苍穹，还有第三次斗破苍穹。\n"
                + "结尾的普通文字。\n")
    path.write_text(chapter1 + chapter2, encoding="utf-8")
    return path


def test_search_highlights_and_counter(nr, app, window, tmp_path):
    path = _make_book(tmp_path)
    window.open_book(str(path))
    pump(app, 300)
    assert window.book is not None
    matches = window._search_match_positions("斗破苍穹")
    assert len(matches) == 3

    window.show_search()
    window.search_bar.edit.setText("斗破苍穹")
    pump(app, 400)  # 等防抖定时器（180ms）触发
    assert window.search_bar.count_label.text() == "1 / 3"
    assert len(window.reader.extraSelections()) == 3  # 整窗 3 处全部高亮

    # 查找下一个 → 选中匹配并切换“当前项”高亮
    window.search_next()
    pump(app, 150)
    cursor = window.reader.textCursor()
    assert cursor.hasSelection()
    assert window._window_start_pos + cursor.selectionStart() == matches[0]
    assert window.search_bar.count_label.text() == "1 / 3"

    window.search_next()
    pump(app, 150)
    cursor = window.reader.textCursor()
    assert window._window_start_pos + cursor.selectionStart() == matches[1]
    assert window.search_bar.count_label.text() == "2 / 3"

    # 上一个回到第一处
    window.search_prev()
    pump(app, 150)
    cursor = window.reader.textCursor()
    assert window._window_start_pos + cursor.selectionStart() == matches[0]


def test_search_no_match_shows_hint(nr, app, window, tmp_path):
    path = _make_book(tmp_path)
    window.open_book(str(path))
    pump(app, 300)
    window.show_search()
    window.search_bar.edit.setText("根本不存在的词")
    pump(app, 400)
    assert window.search_bar.count_label.text() == "无匹配"
    assert window.reader.extraSelections() == []


def test_search_highlights_cleared_on_hide(nr, app, window, tmp_path):
    path = _make_book(tmp_path)
    window.open_book(str(path))
    pump(app, 300)
    window.show_search()
    window.search_bar.edit.setText("斗破苍穹")
    pump(app, 400)
    assert window.reader.extraSelections()
    window.search_bar.hide()
    pump(app, 60)
    assert window.reader.extraSelections() == []


def test_search_highlights_follow_window_reload(nr, app, window, tmp_path):
    """换窗（加载另一段）后高亮要按新窗口重算，不能残留旧位置。"""
    path = _make_book(tmp_path)
    window.open_book(str(path))
    pump(app, 300)
    window.show_search()
    window.search_bar.edit.setText("斗破苍穹")
    pump(app, 400)
    old_count = len(window.reader.extraSelections())
    assert old_count == 3

    window.goto_pos(len(window.book.text) - 5)
    pump(app, 200)
    # 最后一段里应该没有匹配（最后一次匹配在它之前），高亮被正确清空
    assert len(window.reader.extraSelections()) <= old_count
    for sel in window.reader.extraSelections():
        pos = sel.cursor.selectionStart()
        abs_pos = window._window_start_pos + pos
        assert window.book.text[abs_pos:abs_pos + 4] == "斗破苍穹"


def test_bookmark_add_dedupe_and_list_text(nr, app, window, tmp_path):
    path = _make_book(tmp_path)
    window.open_book(str(path))
    pump(app, 300)
    chapter2_pos = window.book.chapters[1][1]
    window.goto_pos(chapter2_pos)
    pump(app, 200)

    window.add_bookmark()
    assert len(window.bookmarks) == 1
    first = window.bookmarks[0]
    assert first["pos"] > 0
    assert window.side_panel.bookmark_list.count() == 1
    item = window.side_panel.bookmark_list.item(0)
    assert "第二章" in item.text()
    assert "%" in item.text()
    assert "位置：" in item.toolTip()

    # 同一位置再点一次不会重复添加
    window.add_bookmark()
    assert len(window.bookmarks) == 1

    # 书签跳转：光标落在书签位置
    window.goto_pos(0)
    pump(app, 100)
    window.on_bookmark_clicked(item)
    pump(app, 150)
    local = first["pos"] - window._window_start_pos
    assert window.reader.textCursor().position() == local


def test_bookmark_delete(nr, app, window, tmp_path):
    path = _make_book(tmp_path)
    window.open_book(str(path))
    pump(app, 300)
    window.goto_pos(10)
    pump(app, 100)
    window.add_bookmark()
    assert len(window.bookmarks) == 1
    window.side_panel.bookmark_list.setCurrentRow(0)
    window.delete_bookmark()
    assert window.bookmarks == []
    assert window.side_panel.bookmark_list.count() == 0
