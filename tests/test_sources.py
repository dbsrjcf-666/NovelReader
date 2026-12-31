import json
import os

import pytest

from conftest import pump


class _FakeSourceMeta:
    """测试用书源基类：子类只需实现 search。"""


def _make_sources(nr):
    class FakeA(nr.BookSource):
        key = "fakea"
        name = "假源A（内置）"
        home = "https://a.test"

        def search(self, keyword, page=1):
            return nr.SearchPage([
                nr.BookHit("斗破苍穹", "https://a.test/info-1/", author="天蚕土豆"),
                nr.BookHit("别的书", "https://a.test/info-2/", author="某人"),
            ], 1, 1)

    class FakeB(nr.BookSource):
        key = "fakeb"
        name = "假源B（内置）"
        home = "https://b.test"
        supports_paging = True

        def search(self, keyword, page=1):
            return nr.SearchPage([
                nr.BookHit("斗破苍穹", "https://b.test/info-9/", author="天蚕土豆"),
                nr.BookHit("B独有的书", "https://b.test/info-3/", author="作者乙"),
            ], 1, 2)

    class FakeC(nr.BookSource):
        key = "fakec"
        name = "假源C（内置）"
        home = "https://c.test"

        def search(self, keyword, page=1):
            raise nr.SourceError("请求失败：c.test 挂了")

    return FakeA(), FakeB(), FakeC()


@pytest.fixture()
def fake_sources(nr):
    """临时把模块里的书源表换成三个假书源，用完恢复。"""
    s1, s2, s3 = _make_sources(nr)
    saved = dict(nr.BOOK_SOURCES)
    saved_enabled = nr.enabled_sources
    nr.BOOK_SOURCES.clear()
    nr.BOOK_SOURCES.update({"fakea": s1, "fakeb": s2, "fakec": s3})
    nr.enabled_sources = lambda: [s1, s2, s3]
    yield s1, s2, s3
    nr.BOOK_SOURCES.clear()
    nr.BOOK_SOURCES.update(saved)
    nr.enabled_sources = saved_enabled


# ---------------- sources.json 配置 ----------------

def test_source_config_template_and_defaults(nr, clean_settings):
    path = nr.source_config_path()

    def norm(p):
        return os.path.normcase(os.path.normpath(p))

    assert norm(path).startswith(norm(nr._TEST_TMP))
    if os.path.exists(path):
        os.remove(path)
    cfg = nr.load_source_config()
    assert os.path.isfile(path)  # 首次会自动生成模板
    assert set(cfg) >= set(nr.DEFAULT_SOURCE_CONFIG)
    assert cfg["bqg9"]["homes"] == ["https://www.bqg9.xyz"]
    assert len(cfg["banshanren"]["homes"]) >= 3  # 回家的路 + 阅读站候选


def test_source_config_user_override(nr, clean_settings):
    path = nr.source_config_path()
    nr.save_source_config_template()
    user = {
        "bqg9": {"homes": ["https://www.bqg9.xyz", "https://bqg9-mirror.example"]},
        "zxcs": {"enabled": False},
        "banshanren": {"homes": ["https://www.banshanren.app/", "https://www.banshanren2.com"]},
        "unknown-source": {"enabled": True},  # 未知书源忽略
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(user, f, ensure_ascii=False)

    saved = {k: dict(vars(s)) for k, s in nr.BOOK_SOURCES.items()}
    try:
        cfg = nr.load_source_config()
        nr.apply_source_config(cfg)
        bq = nr.get_source("bqg9")
        assert bq.home == "https://www.bqg9.xyz"
        assert list(bq.mirror_homes) == ["https://bqg9-mirror.example"]
        assert nr.get_source("zxcs").enabled is False
        assert "zxcs" not in [s.key for s in nr.enabled_sources()]
        ban = nr.get_source("banshanren")
        assert ban.home == ban.road_url == "https://www.banshanren.app/"
        assert tuple(ban.alt_homes) == ("https://www.banshanren2.com",)
        assert nr.source_key_for_url("https://bqg9-mirror.example/info-1/") == "bqg9"
    finally:
        # 恢复被改动的属性：有原实例属性的写回，否则删掉实例属性回落到类属性
        for key, src in nr.BOOK_SOURCES.items():
            for attr in ("enabled", "name", "home", "referer", "road_url",
                         "alt_homes", "mirror_homes", "mobile"):
                if attr in saved[key]:
                    setattr(src, attr, saved[key][attr])
                elif hasattr(type(src), attr):
                    try:
                        delattr(src, attr)
                    except AttributeError:
                        pass
        os.remove(path)


def test_cached_mirror_is_restored(nr, clean_settings):
    path = nr.source_config_path()
    nr.save_source_config_template()
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"bqg9": {"homes": ["https://www.bqg9.xyz",
                                      "https://bqg9-mirror.example"]}}, f)
    nr.SETTINGS.setValue("sources/bqg9/base", "https://bqg9-mirror.example")
    bq = nr.get_source("bqg9")
    try:
        nr.apply_source_config(nr.load_source_config())
        assert bq.home == "https://bqg9-mirror.example"
        assert bq.mobile == "https://m.bqg9-mirror.example"  # 移动版域名跟着主域派生
        assert list(bq.mirror_homes) == ["https://www.bqg9.xyz"]
    finally:
        bq.home = "https://www.bqg9.xyz"
        bq.mobile = "https://m.bqg9.xyz"
        bq.referer = "https://www.bqg9.xyz/"
        bq.mirror_homes = ()
        os.remove(path)


# ---------------- 主域名失败自动切镜像 ----------------

def test_mirror_fallback_switches_and_caches(nr, clean_settings):
    class MirrorSource(nr.BookSource):
        key = "mirror_test"
        name = "镜像测试（内置）"
        home = "https://www.mirror-a.com"
        referer = "https://www.mirror-a.com/"
        mobile = "https://m.mirror-a.com"

        def search(self, keyword, page=1):
            if "mirror-a" in self.home:
                raise nr.SourceError("请求失败：mirror-a 连不上")
            return nr.SearchPage([nr.BookHit("书名", self.home + "/info-1/")], 1, 1)

    src = MirrorSource()
    src.mirror_homes = ("https://www.mirror-b.com",)
    nr._install_mirror_fallback(src)
    page = src.search("x")
    assert page.hits[0].url.startswith("https://www.mirror-b.com")
    assert src.home == "https://www.mirror-b.com"
    assert src.mobile == "https://m.mirror-b.com"
    assert src.referer == "https://www.mirror-b.com/"
    assert list(src.mirror_homes) == ["https://www.mirror-a.com"]
    assert (nr.SETTINGS.value("sources/mirror_test/base", "", type=str)
            == "https://www.mirror-b.com")


def test_mirror_fallback_restores_when_all_fail(nr, clean_settings):
    class AlwaysFail(nr.BookSource):
        key = "always_fail"
        name = "全挂（内置）"
        home = "https://fail-a.example"

        def search(self, keyword, page=1):
            raise nr.SourceError("失败：%s" % self.home)

    src = AlwaysFail()
    src.mirror_homes = ("https://fail-b.example",)
    nr._install_mirror_fallback(src)
    with pytest.raises(nr.SourceError):
        src.search("x")
    assert src.home == "https://fail-a.example"
    assert list(src.mirror_homes) == ["https://fail-b.example"]


# ---------------- 请求级镜像覆盖（并发安全） ----------------

def test_source_home_override_is_thread_local(nr):
    """请求级覆盖只影响当前线程，退出 with 后恢复；别的线程看不到。"""
    import threading

    src = nr.BookSource()
    src.home = "https://base.test/"

    def worker(seen):
        seen.append(src.home)
        with nr.source_home_override(src, {"home": "https://alt.test/"}):
            seen.append(src.home)
            nested = []
            t = threading.Thread(target=lambda: nested.append(src.home))
            t.start()
            t.join()
            seen.append(("other-thread", nested[0]))
        seen.append(src.home)

    got = []
    worker(got)
    assert got == ["https://base.test/", "https://alt.test/",
                   ("other-thread", "https://base.test/"), "https://base.test/"]
    assert src.home == "https://base.test/"


def test_mirror_fallback_does_not_touch_shared_home_before_verified(nr, clean_settings):
    """镜像请求还在验证中时，别的线程读到的仍是原主域；只有验证成功才提交全局主域。"""
    import threading

    in_flight = threading.Event()
    release = threading.Event()
    observed = {}

    class SlowMirror(nr.BookSource):
        key = "slow_mirror"
        name = "慢镜像（内置）"
        home = "https://www.slow-a.com"
        referer = "https://www.slow-a.com/"
        mobile = "https://m.slow-a.com"

        def search(self, keyword, page=1):
            if "slow-a" in self.home:
                raise nr.SourceError("slow-a 挂了")
            in_flight.set()
            release.wait(2.0)
            observed["mirror_home_seen"] = self.home
            return nr.SearchPage([nr.BookHit("书", self.home + "/info-1/")], 1, 1)

    src = SlowMirror()
    src.mirror_homes = ("https://www.slow-b.com",)
    nr._install_mirror_fallback(src)

    result = {}

    def call():
        try:
            result["page"] = src.search("x")
        except Exception as e:
            result["err"] = e

    t = threading.Thread(target=call)
    t.start()
    assert in_flight.wait(2.0)
    # 镜像请求还没确认成功：另一个线程读共享 home，必须还是原主域
    observed["shared_home_during"] = src.home
    observed["shared_referer_during"] = src.referer
    observed["shared_mobile_during"] = src.mobile
    release.set()
    t.join(3.0)
    assert "err" not in result and result.get("page") is not None
    assert observed["mirror_home_seen"] == "https://www.slow-b.com"
    assert observed["shared_home_during"] == "https://www.slow-a.com"
    assert observed["shared_referer_during"] == "https://www.slow-a.com/"
    assert observed["shared_mobile_during"] == "https://m.slow-a.com"
    # 验证成功后一次性提交
    assert src.home == "https://www.slow-b.com"
    assert src.referer == "https://www.slow-b.com/"
    assert src.mobile == "https://m.slow-b.com"
    assert list(src.mirror_homes) == ["https://www.slow-a.com"]
    assert nr.SETTINGS.value("sources/slow_mirror/base", "", type=str) == "https://www.slow-b.com"


def test_mirror_fallback_failure_leaves_no_global_trace(nr, clean_settings):
    """所有镜像都失败：共享 home / referer / mirror_homes / 设置都不被改动（也无需回滚）。"""
    import threading

    class AlwaysFail(nr.BookSource):
        key = "always_fail2"
        name = "全挂2（内置）"
        home = "https://fail-a.example/"
        referer = "https://fail-a.example/"

        def search(self, keyword, page=1):
            raise nr.SourceError("失败")

    src = AlwaysFail()
    src.mirror_homes = ("https://fail-b.example", "https://fail-c.example")
    nr._install_mirror_fallback(src)
    errors = []

    def call():
        try:
            src.search("x")
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=call) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(3.0)
    assert len(errors) == 4
    assert src.home == "https://fail-a.example/"
    assert src.referer == "https://fail-a.example/"
    assert list(src.mirror_homes) == ["https://fail-b.example", "https://fail-c.example"]
    assert nr.SETTINGS.value("sources/always_fail2/base", "", type=str) == ""


# ---------------- 镜像健康管理：失败记忆 / 跳过 / 短超时 / 错误汇总 ----------------

def test_mirror_failures_are_remembered_and_tried_last(nr, clean_settings):
    calls = []

    class FlakyMirror(nr.BookSource):
        key = "mirror_mem"
        name = "镜像记忆（内置）"
        home = "https://mem-a.test"

        def search(self, keyword, page=1):
            calls.append(self.home)
            if "mem-a" in self.home or "mem-b" in self.home:
                raise nr.SourceError("失败：%s" % self.home)
            return nr.SearchPage([], 1, 1)

    src = FlakyMirror()
    src.mirror_homes = ("https://mem-b.test", "https://mem-c.test")
    nr._install_mirror_fallback(src)

    # 第一次：a 失败 → b 失败（记住）→ c 成功并提交为全局主域
    src.search("x")
    assert calls == ["https://mem-a.test", "https://mem-b.test", "https://mem-c.test"]
    assert nr.mirror_failure_count(src, "https://mem-b.test") == 1
    assert nr.mirror_failure_count(src, "https://mem-c.test") == 0  # 成功要清掉记录
    assert src.home == "https://mem-c.test"

    # 把主域改回 a 再搜一次：刚失败过的 b 要跳过，直接试 c
    calls.clear()
    nr.set_source_home(src, "https://mem-a.test")
    src.mirror_homes = ("https://mem-b.test", "https://mem-c.test")
    src.search("x")
    assert calls == ["https://mem-a.test", "https://mem-c.test"]

    # 候选全都在“刚失败”名单里时仍然照试（不然永远恢复不了）
    calls.clear()
    nr.set_source_home(src, "https://mem-a.test")
    src.mirror_homes = ("https://mem-b.test", "https://mem-c.test")
    nr.note_mirror_failure(src, "https://mem-b.test")
    nr.note_mirror_failure(src, "https://mem-c.test")
    src.search("x")
    assert calls == ["https://mem-a.test", "https://mem-b.test", "https://mem-c.test"]
    assert src.home == "https://mem-c.test"


def test_mirror_attempt_uses_short_probe_timeout(nr, clean_settings):
    seen = []

    class TimeoutSource(nr.BookSource):
        key = "mirror_timeout"
        name = "镜像超时（内置）"
        home = "https://slow-a.test"

        def search(self, keyword, page=1):
            if "slow-a" in self.home:
                raise nr.SourceError("连不上")
            seen.append(self.timeout)
            return nr.SearchPage([], 1, 1)

    src = TimeoutSource()
    src.mirror_homes = ("https://slow-b.test",)
    nr._install_mirror_fallback(src)
    src.search("x")
    assert seen == [nr.MIRROR_PROBE_TIMEOUT]
    assert src.timeout is None  # 覆盖只在这次镜像请求内有效，不污染全局

    # 书源自己设了更短的超时就用它
    seen.clear()
    src.timeout = 4.0
    nr.set_source_home(src, "https://slow-a.test")
    src.mirror_homes = ("https://slow-c.test",)
    src.search("x")
    assert seen == [4.0]
    assert src.timeout == 4.0


def test_mirror_all_failed_summary_lists_every_domain(nr, clean_settings):
    class AlwaysFail(nr.BookSource):
        key = "mirror_summary"
        name = "汇总（内置）"
        home = "https://sum-a.test"

        def search(self, keyword, page=1):
            raise nr.SourceError("连不上 %s" % nr._base_host(self.home))

    src = AlwaysFail()
    src.mirror_homes = ("https://sum-b.test", "https://sum-c.test")
    nr._install_mirror_fallback(src)
    with pytest.raises(nr.SourceError) as ei:
        src.search("x")
    msg = str(ei.value)
    assert "所有域名都失败" in msg
    assert "sum-a.test" in msg and "sum-b.test" in msg and "sum-c.test" in msg
    assert src.home == "https://sum-a.test"  # 全局主域不动
    assert nr.mirror_failure_count(src, "https://sum-a.test") == 1
    assert nr.mirror_failure_count(src, "https://sum-b.test") == 1


def test_mirror_all_failed_keeps_403_semantics(nr, clean_settings):
    """全部失败时如果最后一个是 403，仍然抛 HTTPStatusError（上层靠它快速停下载）。"""

    class Denied(nr.BookSource):
        key = "mirror_403"
        name = "403 镜像（内置）"
        home = "https://d-a.test"

        def search(self, keyword, page=1):
            raise nr.HTTPStatusError(403, "Forbidden", 0, self.home)

    src = Denied()
    src.mirror_homes = ("https://d-b.test",)
    nr._install_mirror_fallback(src)
    with pytest.raises(nr.HTTPStatusError) as ei:
        src.search("x")
    assert ei.value.status == 403
    assert nr.is_access_denied(ei.value)
    assert "d-b.test" in getattr(ei.value, "mirror_errors", "")


def test_reset_mirror_health_clears_records(nr, clean_settings):
    class Src(nr.BookSource):
        key = "mirror_reset"
        name = "清空（内置）"
        home = "https://r-a.test"

    src = Src()
    nr.note_mirror_failure(src, "https://r-b.test")
    assert nr.mirror_recently_failed(src, "https://r-b.test") is True
    nr.reset_mirror_health()
    assert nr.mirror_recently_failed(src, "https://r-b.test") is False


# ---------------- 聚合搜索 ----------------

def test_search_all_thread_reports_each_source(nr, app, clean_settings, fake_sources):
    s1, s2, s3 = fake_sources
    got = []
    done = []
    thread = nr.SearchAllThread("斗破苍穹", [s1, s2, s3])
    thread.one.connect(lambda key, ok, page, msg, elapsed: got.append((key, ok, page, msg)))
    thread.done.connect(lambda: done.append(True))
    thread.start()
    import time
    deadline = time.time() + 8
    while time.time() < deadline and not done:
        pump(app, 20)
    if not done:
        print("DEBUG done=", done, "got=", got, "running=", thread.isRunning())
    thread.wait(2000)
    assert done, "聚合搜索线程没有结束"
    by_key = {k: (ok, page, msg) for k, ok, page, msg in got}
    assert by_key["fakea"][0] and len(by_key["fakea"][1].hits) == 2
    assert by_key["fakeb"][0] and len(by_key["fakeb"][1].hits) == 2
    assert by_key["fakec"][0] is False and "挂了" in by_key["fakec"][2]


def test_aggregate_merge_and_dedupe(nr, app, clean_settings, fake_sources, tmp_path):
    s1, s2, s3 = fake_sources
    nr.SETTINGS.setValue("shelf/folder", str(tmp_path))
    dlg = nr.OnlineSearchDialog(None, "fakea")
    try:
        dlg.source_combo.setCurrentIndex(dlg.source_combo.findData(nr.AGGREGATE_KEY))
        assert dlg._is_aggregate()
        # 直接塞入各书源结果（不启线程），验证合并/去重/来源标记
        dlg._agg_results = {
            "fakea": (True, s1.search("斗破苍穹"), "", 0.5),
            "fakeb": (True, s2.search("斗破苍穹"), "", 0.8),
            "fakec": (False, None, "请求失败：c.test 挂了", 0.2),
        }
        dlg._rebuild_aggregate_hits()
        assert [h.title for h in dlg.hits] == ["斗破苍穹", "别的书", "B独有的书"]
        first = dlg.hits[0]
        assert first.source_key == "fakea"
        assert first.extra.get("also") == ["假源B"]
        assert dlg.list.count() == 3
        assert dlg.list.item(0).text().startswith("[假源A]")
        assert "其他书源也有：假源B" in dlg.list.item(0).toolTip()

        dlg._render_agg_status(None)
        assert "✘1" in dlg.status_label.text()
        assert "c.test" in dlg.status_label.toolTip()

        # 下载任务用每条结果自己的书源
        dlg._download_folder = lambda: str(tmp_path)
        job_a = dlg._make_job(0)
        job_b = dlg._make_job(2)
        assert job_a["source"] is s1
        assert job_b["source"] is s2
        assert job_b["book_url"] == "https://b.test/info-3/"
    finally:
        dlg.close()


def test_aggregate_hit_belongs_to_its_source(nr, app, clean_settings, fake_sources, tmp_path):
    """聚合模式下命中条目必须记下自己的 source_key，单书源模式回退到下拉框选择。"""
    s1, s2, _s3 = fake_sources
    nr.SETTINGS.setValue("shelf/folder", str(tmp_path))
    dlg = nr.OnlineSearchDialog(None, "fakeb")
    try:
        page = s2.search("x")
        dlg.hits = page.hits
        job = dlg._make_job(0)
        assert job["source"] is s2
        assert dlg._hit_row_text(page.hits[0]).startswith("斗破苍穹")
    finally:
        dlg.close()


def test_short_source_name(nr):
    class S:
        name = "某站（内置）"
        key = "s"

    class T:
        name = ""
        key = "t"

    assert nr.source_short_name(S()) == "某站"
    assert nr.source_short_name(T()) == "t"
