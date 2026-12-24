"""目录完整性自检（toccheck）与缺失章节补下（MissingFixThread）。"""
import json
import os

import pytest

from novelreader.models import BookMeta, BookSource, ChapterRef
from novelreader.sources import toccheck
from novelreader.threads import DownloadThread, MissingFixThread


# ---------------- 中文数字 / 章节号解析 ----------------

@pytest.mark.parametrize("text,expected", [
    ("一", 1), ("十", 10), ("十二", 12), ("二十三", 23), ("一百零五", 105),
    ("一千二百三十", 1230), ("两千", 2000), ("一万二千", 12000),
    ("123", 123), ("", None), ("abc", None),
])
def test_cn_to_int(nr, text, expected):
    assert toccheck.cn_to_int(text) == expected


@pytest.mark.parametrize("title,expected", [
    ("第一章 陨落的天才", 1),
    ("第123章 大结局", 123),
    ("正文 第12章 标题", 12),
    ("第八十七 下杀手", 87),   # 缺“章”字，实际站点常见
    ("第一千二百三十四章 再会", 1234),
    ("第一百零八章 回归", 108),
    ("Chapter 12: hello", 12),
    ("番外 一", None),
    ("新书元尊已在起点上传，欢迎大家去看", None),
    ("", None),
])
def test_chapter_number(nr, title, expected):
    assert toccheck.chapter_number(title) == expected


# ---------------- analyze_toc ----------------

def _chapters(titles):
    return [ChapterRef(t, "https://x.test/%d.html" % i)
            for i, t in enumerate(titles)]


def test_analyze_toc_clean(nr):
    chapters = _chapters(["第1章 甲", "第2章 乙", "第3章 丙"])
    report = toccheck.analyze_toc(chapters)
    assert report["count"] == 3
    assert report["incomplete"] is False
    assert report["notes"] == []


def test_analyze_toc_expected_mismatch(nr):
    chapters = _chapters(["第1章 甲", "第2章 乙"])
    report = toccheck.analyze_toc(chapters, expected=10)
    assert report["incomplete"] is True
    assert any("共 10 章，只取到 2 章" in n for n in report["notes"])
    assert "只取到 2 章" in toccheck.summarize_report(report)


def test_analyze_toc_missing_titles_and_duplicate_urls(nr):
    chapters = [ChapterRef("第1章 甲", "https://x.test/1.html"),
                ChapterRef("", "https://x.test/2.html"),
                ChapterRef("第3章 丙", "https://x.test/1.html")]
    report = toccheck.analyze_toc(chapters)
    assert report["incomplete"] is True
    assert report["empty_titles"] == 1
    assert report["duplicate_urls"] == 1
    joined = "；".join(report["notes"])
    assert "没有标题" in joined and "地址重复" in joined


def test_analyze_toc_number_gap_and_backwards_are_soft(nr):
    """章号跳号/倒退是站点原目录常见毛病：只作提示，不算“目录不全”。"""
    chapters = _chapters(["第1章 甲", "第3章 丙", "第2章 乙"])
    report = toccheck.analyze_toc(chapters)
    assert report["gaps"] == 1
    assert report["backwards"] == 1
    assert report["incomplete"] is False  # 软信号不触发“不完整”
    assert any("不连续" in n for n in report["notes"])
    assert toccheck.summarize_report(report, include_soft=False) == ""


def test_analyze_toc_empty(nr):
    report = toccheck.analyze_toc([])
    assert report["count"] == 0 and report["incomplete"] is True
    assert "目录为空" in report["notes"]


def test_apply_toc_check_attaches_report(nr):
    meta = BookMeta(title="书")
    meta.total_chapters = 5
    report = toccheck.apply_toc_check(meta, _chapters(["第1章 甲", "第2章 乙"]))
    assert meta.toc_report is report
    assert report["incomplete"] is True


def test_source_wrapper_runs_toc_check(nr):
    """所有书源的 toc 都经过 _install_mirror_fallback 包装，会自动挂上自检结果。"""
    import novelreader.sources as sources_pkg

    class FakeSource(BookSource):
        key = "toccheck_fake"
        name = "自检测试"
        home = "https://toccheck.test/"

        def search(self, keyword, page=1):
            raise NotImplementedError

        def toc(self, book_url):
            meta = BookMeta(title="书")
            meta.total_chapters = 5
            return meta, _chapters(["第1章 甲", "第2章 乙"])

        def chapter_text(self, url):
            return ""

    src = sources_pkg._install_mirror_fallback(FakeSource())
    meta, chapters = src.toc("https://toccheck.test/book/1")
    assert len(chapters) == 2
    assert meta.toc_report["incomplete"] is True
    assert "共 5 章，只取到 2 章" in "；".join(meta.toc_report["notes"])


# ---------------- 缺失章节补下 ----------------

class _FixSource:
    key = "fake"
    name = "假源"

    def __init__(self, fail_urls=()):
        self.fail_urls = set(fail_urls)
        self.calls = []

    def chapter_text(self, url):
        self.calls.append(url)
        if url in self.fail_urls:
            raise RuntimeError("抓取失败")
        return "这是 %s 的正文" % url


def _make_missing_file(tmp_path, titles, fail_entries=None):
    path = str(tmp_path / "书.txt")
    markers = []
    chunks = ["《书》\n\n"]
    for i, title in enumerate(titles, start=1):
        if fail_entries and i in fail_entries:
            marker = DownloadThread.missing_marker(i, title)
            markers.append((i, title, marker))
            chunks.append("%s\n\n%s\n\n" % (title, marker))
        else:
            chunks.append("%s\n\n这是第%d章正文\n\n" % (title, i))
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(chunks))
    entries = [{"index": i, "title": t, "url": "u%d" % i, "marker": m}
               for i, t, m in markers]
    payload = {"book_url": "https://x.test/book/1", "source_key": "fake",
               "title": "书", "entries": entries}
    with open(path + ".missing.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    return path, entries


def test_missing_fix_replaces_placeholders(nr, app, tmp_path):
    path, _entries = _make_missing_file(tmp_path, ["第1章 甲", "第2章 乙", "第3章 丙"],
                                        fail_entries={1, 3})
    src = _FixSource()
    thread = MissingFixThread(path, src)
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is True, done
    assert "2 章" in done[0][1]
    text = open(path, encoding="utf-8").read()
    assert "u1" in text and "u3" in text
    assert "【缺失#" not in text
    assert "这是第2章正文" in text  # 原有章节不受影响
    assert not os.path.exists(path + ".missing.json")  # 全部补齐后清单删除


def test_missing_fix_partial_failure_keeps_rest(nr, app, tmp_path):
    path, entries = _make_missing_file(tmp_path, ["第1章 甲", "第2章 乙"],
                                       fail_entries={1, 2})
    src = _FixSource(fail_urls={"u2"})
    thread = MissingFixThread(path, src)
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is False, done
    assert "已补下 1 章" in done[0][1] and "还有 1 章失败" in done[0][1]
    text = open(path, encoding="utf-8").read()
    assert "u1" in text  # 成功的替换进去了
    assert entries[1]["marker"] in text  # 失败的保留占位
    payload = json.load(open(path + ".missing.json", encoding="utf-8"))
    assert [e["index"] for e in payload["entries"]] == [2]


def test_missing_fix_handles_missing_manifest(nr, app, tmp_path):
    path = str(tmp_path / "书.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("内容")
    thread = MissingFixThread(path, _FixSource())
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is False
    assert "没有找到缺失章节" in done[0][1]


def test_incomplete_tab_lists_missing_and_fixes_via_ui(nr, app, clean_settings, tmp_path):
    """“未完成下载”页应把缺失章节列出来，点“补下缺失章节”能把占位替换回正文。"""
    from conftest import pump

    path, _entries = _make_missing_file(tmp_path, ["第1章 甲", "第2章 乙"],
                                        fail_entries={2})
    nr.SETTINGS.setValue("shelf/folder", str(tmp_path))
    saved = dict(nr.BOOK_SOURCES)
    nr.BOOK_SOURCES["fake"] = _FixSource()
    dlg = nr.OnlineSearchDialog(None, "bqg9")
    try:
        dlg._refresh_incomplete()
        rows = [dlg.incomplete_list.item(i).data(nr.Qt.UserRole)
                for i in range(dlg.incomplete_list.count())]
        missing_rows = [r for r in rows if r.get("kind") == "missing"]
        assert missing_rows, rows
        assert "缺失 1 章" in dlg._incomplete_text(missing_rows[0])

        # 选中这一行 → 按钮文字变成“补下缺失章节”，且可点
        idx = next(i for i in range(dlg.incomplete_list.count())
                   if dlg.incomplete_list.item(i).data(nr.Qt.UserRole).get("kind") == "missing")
        dlg.incomplete_list.setCurrentRow(idx)
        pump(app, 20)
        assert dlg.incomplete_resume_btn.text() == "补下缺失章节"
        assert dlg.incomplete_resume_btn.isEnabled()

        dlg._resume_incomplete()
        deadline = 0
        while dlg._missing_thread is not None and deadline < 200:
            pump(app, 50)
            deadline += 1
        assert dlg._missing_thread is None
        text = open(path, encoding="utf-8").read()
        assert "u2" in text and "【缺失#" not in text
        assert not os.path.exists(path + ".missing.json")
        # 补下完成后列表里不再有缺失项
        dlg._refresh_incomplete()
        rows = [dlg.incomplete_list.item(i).data(nr.Qt.UserRole)
                for i in range(dlg.incomplete_list.count())]
        assert not [r for r in rows if r.get("kind") == "missing"]
    finally:
        dlg.close()
        nr.BOOK_SOURCES.clear()
        nr.BOOK_SOURCES.update(saved)
