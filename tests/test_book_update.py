"""连载书增量更新：章节对齐、只追加新章节、断点续更、界面入口。"""
import json
import os

import pytest

from conftest import pump

import novelreader.net as net_mod
import novelreader.ui.book_update_mixin as bum_mod


class _UpdateSource:
    key = "updtest"
    name = "更新测试源"
    supports_direct_download = False

    def __init__(self, titles, bodies=None, failures=None, always_fail=None):
        self.titles = list(titles)
        self.bodies = list(bodies or ["正文-" + t for t in titles])
        self.failures = {k: list(v) for k, v in (failures or {}).items()}
        self.always_fail = dict(always_fail or {})
        self.toc_calls = 0
        self.chapter_calls = []

    def toc(self, book_url):
        self.toc_calls += 1
        from novelreader.models import BookMeta, ChapterRef
        meta = BookMeta(title="更新测试书", book_url=book_url, source_name=self.name)
        return meta, [ChapterRef(t, "https://t.test/%d" % (i + 1))
                      for i, t in enumerate(self.titles)]

    def chapter_text(self, url):
        self.chapter_calls.append(url)
        idx = int(url.rsplit("/", 1)[-1]) - 1
        title = self.titles[idx]
        pending = self.failures.get(title) or []
        if pending:
            raise pending.pop(0)
        if title in self.always_fail:
            raise self.always_fail[title]
        return self.bodies[idx]


TITLES4 = ["第1章 开端", "第2章 继续", "第3章 转折", "第4章 收尾"]


def _make_local(path, titles, header_total=None, bodies=None):
    total = len(titles) if header_total is None else header_total
    text = ("《更新测试书》\n作者：作者\n来源：更新测试源\n"
            "地址：https://t.test/book/1\n章节：%d\n\n" % total)
    for i, title in enumerate(titles):
        body = (bodies or {}).get(title, "本地正文-%d" % i)
        text += "%s\n\n%s\n\n" % (title, body)
    path.write_text(text, encoding="utf-8")
    return text


def _run_thread(thread):
    done, progress = [], []
    thread.progress.connect(lambda d, t, m: progress.append((d, t, m)))
    thread.done.connect(lambda ok, msg, added: done.append((ok, msg, added)))
    thread.run()
    return done, progress


# ---------------- 纯逻辑：章节对齐 / 合并 ----------------

def test_plan_new_chapters_aligns_by_tail_titles(nr):
    plan = nr.plan_new_chapters(TITLES4[:2], TITLES4)
    assert plan["start"] == 2 and plan["new_count"] == 2
    assert plan["up_to_date"] is False and plan["error"] == "" and plan["note"] == ""


def test_plan_up_to_date_and_local_longer(nr):
    plan = nr.plan_new_chapters(TITLES4, TITLES4)
    assert plan["up_to_date"] is True and plan["new_count"] == 0 and plan["start"] == 4

    plan = nr.plan_new_chapters(TITLES4 + ["第5章 番外"], TITLES4)
    assert plan["up_to_date"] is True and plan["new_count"] == 0
    assert "比本地" in plan["note"]  # 线上比本地少：提示可能站点缺章


def test_plan_falls_back_to_header_count_when_titles_mismatch(nr):
    plan = nr.plan_new_chapters(["第1章 起", "第2章 变化过"], TITLES4, header_count=2)
    assert plan["start"] == 2 and plan["new_count"] == 2
    assert "对不齐" in plan["note"] and "2 章" in plan["note"]


def test_plan_uses_header_count_when_no_titles_detected(nr):
    plan = nr.plan_new_chapters([], TITLES4, header_count=2)
    assert plan["error"] == "" and plan["start"] == 2 and plan["new_count"] == 2
    bad = nr.plan_new_chapters([], TITLES4, header_count=0)
    assert "没有识别到章节" in bad["error"]
    empty = nr.plan_new_chapters(TITLES4[:2], [])
    assert "线上目录为空" in empty["error"]


def test_plan_ignores_duplicate_consecutive_headings(nr):
    """正文里混进一行像章节名的重复标题（真实书里见过）时不该把它当新章节。"""
    local = [TITLES4[0], TITLES4[1], TITLES4[1]]
    plan = nr.plan_new_chapters(local, TITLES4)
    assert plan["local_count"] == 2 and plan["start"] == 2 and plan["new_count"] == 2
    assert plan["note"] == ""


def test_pick_search_hit_matches_title_and_author(nr):
    hit_model = nr.BookHit
    hits = [hit_model("更新 测试书", "u1", "别人"),
            hit_model("更新测试书", "u2", "作者"),
            hit_model("别的书", "u3", "作者")]
    picked = nr.pick_search_hit(hits, "更新测试书", "作者")
    assert picked is not None and picked.url == "u2"
    assert nr.pick_search_hit(hits, "更新测试书", "").url == "u1"  # 作者未知时取第一条同名
    assert nr.pick_search_hit(hits, "根本没有", "") is None
    # 作者明确对不上时宁可不认
    assert nr.pick_search_hit([hit_model("更新测试书", "u1", "别人")],
                              "更新测试书", "作者") is None


def test_read_header_chapter_count(nr):
    assert nr.read_header_chapter_count("《书》\n作者：xx\n章节：42\n\n正文") == 42
    assert nr.read_header_chapter_count("没有文件头的普通小说") == 0
    assert nr.read_header_chapter_count("") == 0


def test_append_chapters_text_updates_header_and_delta(nr):
    orig = "《书》\n章节：99\n\n第1章 a\n\n旧正文\n\n"
    merged, delta = nr.append_chapters_text(orig, "第100章 b\n\n新正文\n\n", new_total=100)
    assert "章节：100" in merged and "第100章 b" in merged
    assert "旧正文" in merged and merged.endswith("\n")
    assert delta == 1  # 99 → 100 多了一个字符（重载时用来修正阅读位置）

    merged2, delta2 = nr.append_chapters_text("《书》\n章节：2\n\n旧\n\n", "新\n\n", new_total=3)
    assert "章节：3" in merged2 and delta2 == 0

    same, delta3 = nr.append_chapters_text(orig, "", new_total=100)
    assert same == orig and delta3 == 0


# ---------------- BookUpdateThread ----------------

def test_book_update_appends_only_new_chapters(nr, app, clean_settings, tmp_path):
    path = tmp_path / "书.txt"
    _make_local(path, TITLES4[:2])
    old_text = path.read_text(encoding="utf-8")
    src = _UpdateSource(TITLES4[:2], bodies=["OLD1", "OLD2"])
    # 让前两章的正文和本地不一致也没关系：标题对齐后只抓后两章
    src.titles = TITLES4
    src.bodies = ["OLD1", "OLD2", "NEW3", "NEW4"]

    thread = nr.BookUpdateThread(str(path), src, "https://t.test/book/1")
    done, progress = _run_thread(thread)
    assert done and done[0][0] is True, done
    ok, msg, added = done[0]
    assert added == 2 and "已更新 2 章" in msg and "共 4 章" in msg
    assert src.toc_calls == 1
    assert src.chapter_calls == ["https://t.test/3", "https://t.test/4"]  # 只抓新增的
    text = path.read_text(encoding="utf-8")
    assert "章节：4" in text
    assert "NEW3" in text and "NEW4" in text
    assert "OLD1" not in text  # 老章节没被重下覆盖
    assert text.startswith(old_text[:old_text.index("章节：2")])  # 文件头/前文保留
    assert not os.path.exists(str(path) + ".update.part")
    assert not os.path.exists(str(path) + ".update.json")
    meta = nr.load_book_meta(str(path))
    assert meta.get("source_key") == "updtest" and meta.get("book_url") == "https://t.test/book/1"
    assert any(d == 2 and t == 2 for d, t, _m in progress)


def test_book_update_up_to_date_is_noop(nr, app, clean_settings, tmp_path):
    path = tmp_path / "书.txt"
    _make_local(path, TITLES4)
    before = path.read_text(encoding="utf-8")
    src = _UpdateSource(TITLES4)
    done, _progress = _run_thread(
        nr.BookUpdateThread(str(path), src, "https://t.test/book/1"))
    assert done and done[0][0] is True, done
    assert done[0][2] == 0 and "已是最新" in done[0][1]
    assert src.chapter_calls == []
    assert path.read_text(encoding="utf-8") == before


def test_book_update_falls_back_to_search_when_book_url_broken(nr, app, clean_settings,
                                                                tmp_path):
    """老 meta 里的地址已解析不出目录（真实搬山人书源见过）→ 按书名搜到新地址再更新。"""
    path = tmp_path / "书.txt"
    _make_local(path, TITLES4[:2])
    good_url = "https://new.test/book/7662.html"
    src = _UpdateSource(TITLES4, bodies=["OLD1", "OLD2", "NEW3", "NEW4"])
    orig_toc = src.toc

    def toc(url):
        if url != good_url:
            raise net_mod.SourceError("目录页解析失败")
        return orig_toc(url)

    src.toc = toc
    src.search_calls = []
    from novelreader.models import BookHit, SearchPage

    def search(keyword, page=1):
        src.search_calls.append(keyword)
        return SearchPage([BookHit("更新测试书", "https://other.test/book/9", "别人"),
                           BookHit("更新测试书", good_url, "作者")], 1, 1)

    src.search = search
    meta = {"title": "更新测试书", "author": "作者",
            "book_url": "https://old.test/book/1"}
    thread = nr.BookUpdateThread(str(path), src, "https://old.test/book/1", meta=meta)
    done, progress = _run_thread(thread)
    assert done and done[0][0] is True and done[0][2] == 2, done
    assert src.search_calls == ["更新测试书"]
    assert any("重新找" in m for _d, _t, m in progress)
    out = path.read_text(encoding="utf-8")
    assert "NEW3" in out and "NEW4" in out
    saved = nr.load_book_meta(str(path))
    assert saved.get("book_url") == good_url  # 新地址写回 metadata，下次不用再搜


def test_book_update_search_fallback_gives_up_when_no_match(nr, app, clean_settings, tmp_path):
    path = tmp_path / "书.txt"
    _make_local(path, TITLES4[:2])
    before = path.read_text(encoding="utf-8")
    src = _UpdateSource(TITLES4, bodies=["OLD1", "OLD2", "NEW3", "NEW4"])

    def toc(url):
        raise net_mod.SourceError("目录页解析失败")

    src.toc = toc

    def search(keyword, page=1):
        from novelreader.models import BookHit, SearchPage
        return SearchPage([BookHit("完全不相关的书", "https://x.test/book/1", "别人")], 1, 1)

    src.search = search
    meta = {"title": "更新测试书", "author": "作者"}
    thread = nr.BookUpdateThread(str(path), src, "https://old.test/book/1", meta=meta)
    done, _progress = _run_thread(thread)
    assert done and done[0][0] is False
    assert "目录页解析失败" in done[0][1]
    assert path.read_text(encoding="utf-8") == before


def test_book_update_falls_back_to_header_when_titles_unrecognized(nr, app, clean_settings,
                                                                   tmp_path):
    path = tmp_path / "特殊章节.txt"
    # 章节标题不符合通用规则（“第一话”），但文件头写了章节：2
    text = "《书》\n章节：2\n\n第一话 起\n\n本地A\n\n第二话 续\n\n本地B\n\n"
    path.write_text(text, encoding="utf-8")
    src = _UpdateSource(TITLES4, bodies=["OLD1", "OLD2", "NEW3", "NEW4"])
    done, _progress = _run_thread(
        nr.BookUpdateThread(str(path), src, "https://t.test/book/1"))
    assert done and done[0][0] is True and done[0][2] == 2, done
    out = path.read_text(encoding="utf-8")
    assert "NEW3" in out and "NEW4" in out and "本地A" in out
    assert "章节：4" in out


def test_book_update_retries_failed_chapter(nr, app, clean_settings, tmp_path):
    path = tmp_path / "书.txt"
    _make_local(path, TITLES4[:2])
    src = _UpdateSource(TITLES4, bodies=["OLD1", "OLD2", "NEW3", "NEW4"],
                        failures={"第3章 转折": [net_mod.SourceError("连接超时")]})
    thread = nr.BookUpdateThread(str(path), src, "https://t.test/book/1")
    thread._wait = lambda _s: True
    done, _progress = _run_thread(thread)
    assert done and done[0][0] is True and done[0][2] == 2, done
    assert src.chapter_calls.count("https://t.test/3") == 2  # 第 3 章重试了一次
    assert "NEW3" in path.read_text(encoding="utf-8")


def test_book_update_resumes_after_failure(nr, app, clean_settings, tmp_path):
    path = tmp_path / "书.txt"
    _make_local(path, TITLES4[:2])
    before = path.read_text(encoding="utf-8")
    titles5 = TITLES4 + ["第5章 新章"]
    src = _UpdateSource(titles5, bodies=["OLD1", "OLD2", "NEW3", "NEW4", "NEW5"],
                        always_fail={"第4章 收尾": net_mod.SourceError("网络断开")})
    t1 = nr.BookUpdateThread(str(path), src, "https://t.test/book/1")
    t1._wait = lambda _s: True
    done1, _p1 = _run_thread(t1)
    assert done1 and done1[0][0] is False, done1
    assert "第4章" in done1[0][1] or "网络断开" in done1[0][1]
    assert path.read_text(encoding="utf-8") == before  # 原文件没被动过
    part = str(path) + ".update.part"
    assert os.path.isfile(part) and "NEW3" in open(part, encoding="utf-8").read()
    resume = json.load(open(str(path) + ".update.json", encoding="utf-8"))
    assert resume["next_index"] == 3 and resume["start"] == 2 and resume["total"] == 5

    # 网络恢复后再点一次「更新章节」：从第 4 章接着下，不重下第 3 章
    src.always_fail.clear()
    src.chapter_calls = []
    t2 = nr.BookUpdateThread(str(path), src, "https://t.test/book/1")
    done2, _p2 = _run_thread(t2)
    assert done2 and done2[0][0] is True and done2[0][2] == 3, done2
    assert src.chapter_calls == ["https://t.test/4", "https://t.test/5"]
    out = path.read_text(encoding="utf-8")
    assert out.count("NEW3") == 1 and "NEW4" in out and "NEW5" in out
    assert "章节：5" in out
    assert not os.path.exists(part)
    assert not os.path.exists(str(path) + ".update.json")


def test_book_update_long_rate_limit_aborts_fast(nr, app, clean_settings, tmp_path):
    path = tmp_path / "书.txt"
    _make_local(path, TITLES4[:2])
    before = path.read_text(encoding="utf-8")
    src = _UpdateSource(TITLES4, always_fail={
        "第3章 转折": net_mod.RateLimitError(429, "Too Many Requests", 300, "https://t.test/3")})
    done, _progress = _run_thread(
        nr.BookUpdateThread(str(path), src, "https://t.test/book/1"))
    assert done and done[0][0] is False, done
    assert "429" in done[0][1] and "300" in done[0][1]
    assert src.chapter_calls == ["https://t.test/3"]  # 不干等、不反复试
    assert path.read_text(encoding="utf-8") == before
    assert not os.path.exists(str(path) + ".update.part")  # 一章没下成：清理临时文件


def test_book_update_403_aborts_fast(nr, app, clean_settings, tmp_path):
    path = tmp_path / "书.txt"
    _make_local(path, TITLES4[:2])
    src = _UpdateSource(TITLES4, always_fail={
        "第3章 转折": net_mod.HTTPStatusError(403, "Forbidden", 0, "https://t.test/3")})
    done, _progress = _run_thread(
        nr.BookUpdateThread(str(path), src, "https://t.test/book/1"))
    assert done and done[0][0] is False, done
    assert "403" in done[0][1] or "拒绝访问" in done[0][1]
    assert src.chapter_calls == ["https://t.test/3"]
    assert not os.path.exists(str(path) + ".update.part")


def test_book_update_cancel_keeps_resume_progress(nr, app, clean_settings, tmp_path):
    path = tmp_path / "书.txt"
    _make_local(path, TITLES4[:2])
    src = _UpdateSource(TITLES4, bodies=["OLD1", "OLD2", "NEW3", "NEW4"])
    thread = nr.BookUpdateThread(str(path), src, "https://t.test/book/1")
    done = []

    def on_progress(d, t, m):
        if d >= 1:
            thread.cancel()

    thread.progress.connect(on_progress)
    thread.done.connect(lambda ok, msg, added: done.append((ok, msg, added)))
    thread.run()
    assert done and done[0][0] is False and "取消" in done[0][1], done
    assert src.chapter_calls == ["https://t.test/3"]  # 点了取消就不再下一章
    resume = json.load(open(str(path) + ".update.json", encoding="utf-8"))
    assert resume["next_index"] == 3
    assert os.path.isfile(str(path) + ".update.part")

    # 再点一次：接着下第 4 章
    t2 = nr.BookUpdateThread(str(path), src, "https://t.test/book/1")
    done2, _p2 = _run_thread(t2)
    assert done2 and done2[0][0] is True and done2[0][2] == 2, done2
    out = path.read_text(encoding="utf-8")
    assert out.count("NEW3") == 1 and "NEW4" in out


# ---------------- 书源解析 / 界面入口 ----------------

def test_source_for_book_url(nr, clean_settings):
    src = nr.get_source("bqg9")
    assert nr.source_for_book_url(src.home + "/book/1", {}) is src
    assert nr.source_for_book_url("https://unknown.test/x", {"source_key": "bqg9"}) is src
    assert nr.source_for_book_url("https://unknown.test/x", {"source_name": src.name}) is src
    assert nr.source_for_book_url("https://unknown.test/x", {}) is None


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


def _make_sourced_book(nr, tmp_path, titles=None):
    path = tmp_path / "连载书.txt"
    _make_local(path, titles or TITLES4[:2])
    nr.save_book_meta(str(path), title="更新测试书", author="作者",
                      source_name="更新测试源", book_url="https://t.test/book/1",
                      source_key="updtest")
    return path


def test_detail_page_update_button_visibility(nr, app, clean_settings, tmp_path):
    from novelreader.ui.detail_page import BookDetailPage

    path = tmp_path / "书.txt"
    # 内容要独一无二：meta 有“内容指纹”中央缓存，同内容会从别的用例带出 book_url
    _make_local(path, TITLES4[:2],
                bodies={TITLES4[0]: "只有本书才有的正文A", TITLES4[1]: "只有本书才有的正文B"})
    page = BookDetailPage()
    try:
        page.set_book(nr.Book(str(path)), str(path))
        assert page.update_btn.isHidden() is True  # 没记录书源地址：不显示

        nr.save_book_meta(str(path), book_url="https://t.test/book/1",
                          source_key="updtest", source_name="更新测试源")
        page.set_book(nr.Book(str(path)), str(path))
        assert page.update_btn.isHidden() is False
        assert "更新测试源" in page.update_btn.toolTip()

        got = []
        page.update_requested.connect(got.append)
        page.update_btn.click()
        assert got == [str(path)]

        page.set_update_busy(True, "更新中 1/2…")
        assert page.update_btn.isEnabled() is False and page.update_btn.text() == "更新中 1/2…"
        page.set_update_busy(False)
        assert page.update_btn.isEnabled() is True and page.update_btn.text() == "更新章节"
    finally:
        page.close()
        page.deleteLater()
        pump(app, 30)


def test_check_book_update_requires_source_info(nr, app, window, tmp_path, monkeypatch):
    path = tmp_path / "无来源.txt"
    # 内容刻意和别的用例不同：meta 有“内容指纹”中央缓存，同内容会串到别的路径
    path.write_text("《独一无二的无来源书》\n\n第一章 开始\n\n随便写点内容。\n\n",
                    encoding="utf-8")
    toasts = []
    monkeypatch.setattr(window.toast, "show_message",
                        lambda text, ms=1800: toasts.append(text))
    window.check_book_update(str(path))
    assert "没有记录书源地址" in toasts[-1]
    assert getattr(window, "_book_update_thread", None) is None

    # 整本文件型书源（zxcs）：不支持按章更新
    nr.save_book_meta(str(path), book_url="https://zxcs.zip/book/1",
                      source_key="zxcs", source_name="知轩藏书（内置）")
    window.check_book_update(str(path))
    assert "整本文件型" in toasts[-1]
    assert getattr(window, "_book_update_thread", None) is None


def test_check_book_update_updates_file_and_refreshes_detail(nr, app, window, tmp_path,
                                                             monkeypatch):
    path = _make_sourced_book(nr, tmp_path)
    src = _UpdateSource(TITLES4, bodies=["OLD1", "OLD2", "NEW3", "NEW4"])
    monkeypatch.setattr(bum_mod, "source_for_book_url", lambda url, meta=None: src)
    toasts = []
    monkeypatch.setattr(window.toast, "show_message",
                        lambda text, ms=1800: toasts.append(text))

    window.show()
    pump(app, 30)
    window.show_book_detail(str(path))
    pump(app, 50)
    page = window.side_panel.detail_page
    assert page.path == str(path)
    assert len(page.book.chapters) == 2

    window.check_book_update(str(path))
    for _ in range(200):
        pump(app, 30)
        if getattr(window, "_book_update_thread", None) is None:
            break
    assert getattr(window, "_book_update_thread", None) is None
    assert any("已更新 2 章" in t for t in toasts)
    assert len(page.book.chapters) == 4
    assert "共 4 章" in page.toc_count.text()
    assert page.update_btn.isEnabled() is True
    assert page.update_btn.text() == "更新章节"
    text = path.read_text(encoding="utf-8")
    assert "NEW3" in text and "NEW4" in text

    # 再检查一次：没有新章节 → 提示已是最新，文件不再变化
    window.check_book_update(str(path))
    for _ in range(200):
        pump(app, 30)
        if getattr(window, "_book_update_thread", None) is None:
            break
    assert any("已是最新" in t for t in toasts)
    assert src.toc_calls == 2


def test_check_book_update_reloads_current_book_keeps_position(nr, app, window, tmp_path,
                                                               monkeypatch):
    path = tmp_path / "连载书.txt"
    old_body = "这里是很长的正文内容。\n" * 200
    _make_local(path, TITLES4[:2], bodies={TITLES4[1]: old_body})
    nr.save_book_meta(str(path), title="更新测试书", author="作者",
                      source_name="更新测试源", book_url="https://t.test/book/1",
                      source_key="updtest")
    src = _UpdateSource(TITLES4, bodies=["OLD1", "OLD2",
                                         "新章节正文。\n" * 200,
                                         "新章节正文。\n" * 200])
    monkeypatch.setattr(bum_mod, "source_for_book_url", lambda url, meta=None: src)
    monkeypatch.setattr(window.toast, "show_message", lambda text, ms=1800: None)

    window.show()
    pump(app, 50)
    window.open_book(str(path))
    pump(app, 500)
    assert window.book is not None and len(window.book.chapters) == 2
    target = window.book.chapters[1][1] + 1500  # 读到第 2 章中间
    window.goto_pos(target)
    pump(app, 250)
    before_pos = window._current_abs_pos()
    assert window.book.chapter_index(before_pos) == 1  # 确认确实读到了第 2 章

    window.check_book_update(str(path))
    for _ in range(200):
        pump(app, 30)
        if getattr(window, "_book_update_thread", None) is None:
            break
    pump(app, 700)  # 等 open_book 里延迟的 goto_pos / save_progress

    assert len(window.book.chapters) == 4  # 已重载成更新后的版本
    assert window.book.path == str(path)
    # 阅读位置仍在第 2 章（新增章节追加在末尾，前面的内容没动）
    after_pos = window._current_abs_pos()
    assert window.book.chapter_index(after_pos) == 1
    assert abs(after_pos - before_pos) < 400  # 不会被重置回开头
