"""目录（TOC）持久化缓存、刷新目录线程与网络搜书里的「刷新目录」按钮。"""
import os
import time

from conftest import pump


class _TocSource:
    """带目录的假书源：可配置章数 / 标题 / 目录自检报告。"""

    key = "cachesrc"
    name = "缓存测试源"
    concurrency = 2
    supports_direct_download = False

    def __init__(self, chapters=2, title="缓存书", report=None, key=None):
        self.chapter_count = chapters
        self.title = title
        self.report = report
        if key:
            self.key = key
        self.toc_calls = 0

    def toc(self, book_url):
        self.toc_calls += 1
        from novelreader.models import BookMeta, ChapterRef
        meta = BookMeta(title=self.title, book_url=book_url,
                        source_name=self.name)
        if self.report is not None:
            meta.toc_report = self.report
        chapters = [ChapterRef("第%d章" % i, "https://t.test/%d" % i)
                    for i in range(1, self.chapter_count + 1)]
        return meta, chapters

    def chapter_text(self, url):
        return "正文" + url


def _meta(nr, **kwargs):
    meta = nr.BookMeta(**kwargs)
    return meta


def test_toc_cache_roundtrip(nr, clean_settings):
    meta = _meta(nr, title="书", author="作者", status="连载", update="第2章",
                 intro="简介", source_name="源", book_url="https://x.test/book/1")
    meta.total_chapters = 10
    meta.toc_report = {"count": 2, "expected": 10, "incomplete": False, "notes": []}
    chapters = [nr.ChapterRef("第1章", "u1"), nr.ChapterRef("第2章", "u2")]

    path = nr.write_toc_cache("src", "https://x.test/book/1", meta, chapters)
    assert path and os.path.isfile(path)
    assert path.startswith(nr.toc_cache_dir())

    got = nr.read_toc_cache("src", "https://x.test/book/1")
    assert got is not None
    meta2, chapters2 = got
    assert meta2.title == "书" and meta2.author == "作者"
    assert meta2.status == "连载" and meta2.update == "第2章" and meta2.intro == "简介"
    assert meta2.source_name == "源" and meta2.book_url == "https://x.test/book/1"
    assert meta2.total_chapters == 10
    assert meta2.toc_report["expected"] == 10
    assert [(c.title, c.url) for c in chapters2] == [("第1章", "u1"), ("第2章", "u2")]


def test_toc_cache_is_keyed_by_source_and_url(nr, clean_settings):
    meta = _meta(nr, title="书")
    chapters = [nr.ChapterRef("第1章", "u1")]
    nr.write_toc_cache("src-a", "https://x.test/book/1", meta, chapters)
    assert nr.read_toc_cache("src-a", "https://x.test/book/1") is not None
    assert nr.read_toc_cache("src-b", "https://x.test/book/1") is None
    assert nr.read_toc_cache("src-a", "https://x.test/book/2") is None


def test_toc_cache_ttl_and_corrupt_file(nr, clean_settings):
    meta = _meta(nr, title="书")
    chapters = [nr.ChapterRef("第1章", "u1")]
    path = nr.write_toc_cache("src", "https://x.test/book/1", meta, chapters)
    assert nr.read_toc_cache("src", "https://x.test/book/1",
                             now=time.time() + 6 * 86400) is not None
    # 超过 7 天：过期并顺手删掉旧文件
    assert nr.read_toc_cache("src", "https://x.test/book/1",
                             now=time.time() + 8 * 86400) is None
    assert not os.path.isfile(path)

    nr.write_toc_cache("src", "https://x.test/book/1", meta, chapters)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{不是合法 JSON")
    assert nr.read_toc_cache("src", "https://x.test/book/1") is None
    assert not os.path.isfile(path)  # 损坏文件被删掉，下次会重抓


def test_incomplete_toc_is_not_cached(nr, clean_settings):
    meta = _meta(nr, title="坏目录")
    meta.toc_report = {"count": 1, "expected": 10, "incomplete": True, "notes": ["少了"]}
    assert nr.write_toc_cache("src", "https://x.test/book/1", meta,
                              [nr.ChapterRef("第1章", "u1")]) == ""
    assert nr.read_toc_cache("src", "https://x.test/book/1") is None


def test_cached_toc_hits_and_refresh(nr, clean_settings):
    src = _TocSource(chapters=2)
    meta, chapters, from_cache = nr.cached_toc(src, "https://t.test/book/1")
    assert (len(chapters), from_cache, src.toc_calls) == (2, False, 1)

    meta, chapters, from_cache = nr.cached_toc(src, "https://t.test/book/1")
    assert (len(chapters), from_cache, src.toc_calls) == (2, True, 1)  # 第二次不再抓

    src.chapter_count = 3
    meta, chapters, from_cache = nr.cached_toc(src, "https://t.test/book/1",
                                               refresh=True)
    assert (len(chapters), from_cache, src.toc_calls) == (3, False, 2)
    assert len(nr.read_toc_cache(src.key, "https://t.test/book/1")[1]) == 3  # 覆盖缓存


def test_clear_toc_cache_removes_files(nr, clean_settings):
    for i in range(3):
        nr.write_toc_cache("src", "https://x.test/book/%d" % i, _meta(nr, title="书"),
                           [nr.ChapterRef("第1章", "u1")])
    assert nr.clear_toc_cache() == 3
    assert nr.clear_toc_cache() == 0
    assert nr.read_toc_cache("src", "https://x.test/book/0") is None


def test_clear_shelf_caches_also_clears_toc_cache(nr, clean_settings, tmp_path):
    nr.write_toc_cache("src", "https://x.test/book/1", _meta(nr, title="书"),
                       [nr.ChapterRef("第1章", "u1")])
    nr.clear_shelf_caches(str(tmp_path))
    assert nr.read_toc_cache("src", "https://x.test/book/1") is None


def test_download_thread_reuses_cached_toc(nr, app, clean_settings, tmp_path):
    src = _TocSource(chapters=2)
    url = "https://t.test/book/1"

    first = nr.DownloadThread(src, url, "缓存书", str(tmp_path / "a.txt"))
    done1 = []
    first.done.connect(lambda ok, msg: done1.append((ok, msg)))
    first.run()
    assert done1 and done1[0][0] is True, done1
    assert src.toc_calls == 1

    second = nr.DownloadThread(src, url, "缓存书", str(tmp_path / "b.txt"))
    messages = []
    second.progress.connect(lambda d, t, m: messages.append(m))
    done2 = []
    second.done.connect(lambda ok, msg: done2.append((ok, msg)))
    second.run()
    assert done2 and done2[0][0] is True, done2
    assert src.toc_calls == 1  # 第二次直接用缓存目录，没有再抓
    assert any("目录来自缓存" in m for m in messages)
    assert "正文https://t.test/2" in (tmp_path / "b.txt").read_text(encoding="utf-8")


def test_toc_refresh_thread_forces_refresh_and_reports_incomplete(nr, app, clean_settings):
    from novelreader.threads import TocRefreshThread

    src = _TocSource(chapters=2)
    nr.cached_toc(src, "https://t.test/book/1")  # 先建一份 2 章的缓存
    src.chapter_count = 3
    thread = TocRefreshThread(src, "https://t.test/book/1")
    done = []
    thread.done.connect(lambda ok, title, count, msg: done.append((ok, title, count, msg)))
    thread.run()
    assert done == [(True, "缓存书", 3, "")], done
    assert src.toc_calls == 2
    assert len(nr.read_toc_cache(src.key, "https://t.test/book/1")[1]) == 3

    # 目录自检不完整：照样回报成功（能拿到目录），但把自检提示带回来
    bad = _TocSource(chapters=1, report={
        "count": 1, "expected": 5, "incomplete": True,
        "notes": ["站点声明共 5 章，只取到 1 章"],
        "hard_notes": ["站点声明共 5 章，只取到 1 章"], "soft_notes": []})
    thread2 = TocRefreshThread(bad, "https://t.test/book/2")
    done2 = []
    thread2.done.connect(lambda ok, title, count, msg: done2.append((ok, title, count, msg)))
    thread2.run()
    assert done2 and done2[0][0] is True and done2[0][2] == 1
    assert "5" in done2[0][3] or "不完整" in done2[0][3] or done2[0][3]

    # 抓目录失败：ok=False + 原因
    class _BadSource(_TocSource):
        def toc(self, book_url):
            raise nr.SourceError("目录页解析失败")

    thread3 = TocRefreshThread(_BadSource(), "https://t.test/book/3")
    done3 = []
    thread3.done.connect(lambda ok, title, count, msg: done3.append((ok, title, count, msg)))
    thread3.run()
    assert done3 and done3[0][0] is False and "解析失败" in done3[0][3]


# ---------------- 网络搜书 UI：刷新目录按钮 ----------------


def _make_dialog(nr, clean_settings, tmp_path):
    nr.SETTINGS.setValue("shelf/folder", str(tmp_path))
    return nr.OnlineSearchDialog(None, "bqg9")


def test_toc_button_enabled_only_for_single_book_source_hit(nr, app, clean_settings,
                                                             tmp_path):
    dlg = _make_dialog(nr, clean_settings, tmp_path)
    try:
        assert dlg.toc_btn.text() == "刷新目录"
        assert dlg.toc_btn.isEnabled() is False  # 没选书

        hit = nr.BookHit("斗破苍穹", "https://t.test/book/1", "作者")
        dlg.hits = [hit]
        dlg._render_hits()
        assert dlg.toc_btn.isEnabled() is False
        dlg.list.setCurrentRow(0)
        assert dlg.toc_btn.isEnabled() is True

        # 多选：刷新目录只针对单本，禁用
        hit2 = nr.BookHit("另一本", "https://t.test/book/2", "作者")
        dlg.hits = [hit, hit2]
        dlg._render_hits()
        dlg.list.selectAll()
        assert dlg.toc_btn.isEnabled() is False

        # 整本文件型书源没有章节页：禁用
        direct = nr.BookHit("整本书", "https://t.test/book/3", "作者")
        direct.source_key = "zxcs"
        dlg.hits = [direct]
        dlg._render_hits()
        dlg.list.setCurrentRow(0)
        assert dlg.toc_btn.isEnabled() is False
    finally:
        dlg.close()


def test_toc_refresh_done_updates_row_and_status(nr, app, clean_settings, tmp_path):
    dlg = _make_dialog(nr, clean_settings, tmp_path)
    try:
        hit = nr.BookHit("斗破苍穹", "https://t.test/book/1", "作者")
        dlg.hits = [hit]
        dlg._render_hits()
        dlg.list.setCurrentRow(0)
        dlg._toc_row = 0
        dlg._on_toc_refresh_done(True, "斗破苍穹", 1676, "")
        assert "1676章" in dlg.list.item(0).text()
        assert "目录：1676 章" in dlg.list.item(0).toolTip()
        assert "共 1676 章" in dlg.prog_label.text()
        assert dlg.toc_btn.text() == "刷新目录"
        assert dlg.toc_btn.isEnabled() is True

        dlg._on_toc_refresh_done(False, "", 0, "请求超时")
        assert "刷新目录失败" in dlg.prog_label.text() and "请求超时" in dlg.prog_label.text()
    finally:
        dlg.close()


def test_refresh_toc_button_runs_thread(nr, app, clean_settings, tmp_path):
    dlg = _make_dialog(nr, clean_settings, tmp_path)
    try:
        src = _TocSource(chapters=4)
        hit = nr.BookHit("斗破苍穹", "https://t.test/book/1", "作者")
        dlg.hits = [hit]
        dlg._render_hits()
        dlg.list.setCurrentRow(0)
        dlg._source_for_hit = lambda h: src
        dlg._update_toc_button()
        assert dlg.toc_btn.isEnabled() is True

        dlg._refresh_toc()
        for _ in range(100):
            pump(app, 40)
            if dlg._toc_thread is None:
                break
        assert dlg._toc_thread is None
        assert src.toc_calls == 1
        assert "共 4 章" in dlg.prog_label.text()
        assert len(nr.read_toc_cache(src.key, hit.url)[1]) == 4
        assert dlg.toc_btn.isEnabled() is True
    finally:
        dlg.close()
