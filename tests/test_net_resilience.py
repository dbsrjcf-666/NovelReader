"""网络韧性（IPv4/IPv6 回退、5xx 重试、403 暂停）、设置批量写入、单实例确认、镜像锁。"""
import json
import os
import socket

import pytest

import novelreader.net as net_mod
import novelreader.sources.banshanren as bs_mod
from novelreader.sources.banshanren import BanshanrenSource


class _Resp:
    def __init__(self, status_code, headers=None, body=b"<html>ok</html>", reason=""):
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body
        self.reason = reason
        self.url = ""

    def iter_content(self, size=65536):
        yield self._body

    def close(self):
        pass


class _Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []
        self.calls = 0
        self.headers = {}

    def request(self, method, url, **kwargs):
        self.calls += 1
        self.urls.append(url)
        item = self.responses.pop(0) if self.responses else _Resp(200)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def _clean_net_state(nr):
    net_mod._host_paused_until.clear()
    net_mod._host_pause_status.clear()
    net_mod._host_interval.clear()
    net_mod._host_family_pref.clear()
    yield
    net_mod._host_paused_until.clear()
    net_mod._host_pause_status.clear()
    net_mod._host_interval.clear()
    net_mod._host_family_pref.clear()


# ---------------- IPv4/IPv6 地址族回退 ----------------

def test_403_flips_address_family_and_retries(nr, monkeypatch):
    """Cloudflare 上常见 IPv4 被风控（403）、IPv6 正常：换地址族再试一次就通。"""
    session = _Session([
        _Resp(403, {}, b"", "Forbidden"),
        _Resp(200, {}, b"<html>ok</html>", "OK"),
    ])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    text = net_mod.http_get("https://www.banshanren2.com/book/1/2.html",
                            use_cache=False, retries=0)
    assert text == "<html>ok</html>"
    assert session.calls == 2  # 第一次 403 → 换地址族重试（不消耗 retries 次数）
    assert net_mod.host_family("www.banshanren2.com") == socket.AF_INET6
    assert net_mod.host_paused_for("www.banshanren2.com") == 0  # 换族成功，不记暂停


def test_403_when_flip_also_fails_marks_host_paused(nr, monkeypatch):
    session = _Session([
        _Resp(403, {}, b"", "Forbidden"),
        _Resp(403, {}, b"", "Forbidden"),
    ])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    with pytest.raises(net_mod.HTTPStatusError) as ei:
        net_mod.http_get("https://blocked.test/x", use_cache=False, retries=1)
    assert ei.value.status == 403
    assert session.calls == 2  # 只换一次地址族，不会无限重试
    assert net_mod.host_paused_for("blocked.test") > 30  # 已暂停该域名


def test_flip_host_family_toggles(nr):
    assert net_mod.host_family("a.test") == socket.AF_INET
    assert net_mod.flip_host_family("a.test") == socket.AF_INET6
    assert net_mod.host_family("a.test") == socket.AF_INET6
    assert net_mod.flip_host_family("a.test") == socket.AF_INET
    assert net_mod.host_family("a.test") == socket.AF_INET


def test_dns_pref_orders_ipv6_first_after_flip(nr):
    """DNS 包装函数仍然在岗；地址族偏好按域名记录，互不影响。"""
    assert getattr(socket.getaddrinfo, "_nr_ipv4_first", False)
    assert net_mod.host_family("x.test") == socket.AF_INET
    net_mod.flip_host_family("x.test")
    assert net_mod.host_family("x.test") == socket.AF_INET6
    assert net_mod.host_family("other.test") == socket.AF_INET


def test_host_family_pref_is_persisted(nr, clean_settings):
    """翻转结果写进 settings.json，重启（内存清空后重新加载）仍是 IPv6。"""
    assert net_mod.host_family("img.test") == socket.AF_INET
    assert net_mod.flip_host_family("img.test") == socket.AF_INET6
    saved = json.loads(clean_settings.value(net_mod.HOST_FAMILY_KEY, "", type=str))
    assert saved == {"img.test": "ipv6"}

    net_mod._host_family_pref.clear()  # 模拟重启：内存是空的
    net_mod.load_host_family_prefs()
    assert net_mod.host_family("img.test") == socket.AF_INET6
    assert net_mod.host_family("other.test") == socket.AF_INET

    # 再翻回 IPv4 也会被记住（下次不会一直用已经失效的 IPv6）
    assert net_mod.flip_host_family("img.test") == socket.AF_INET
    saved = json.loads(clean_settings.value(net_mod.HOST_FAMILY_KEY, "", type=str))
    assert saved == {"img.test": "ipv4"}


def test_load_host_family_prefs_tolerates_bad_data(nr, clean_settings):
    clean_settings.setValue(net_mod.HOST_FAMILY_KEY, "not json")
    net_mod._host_family_pref.clear()
    net_mod.load_host_family_prefs()
    assert net_mod.host_family("x.test") == socket.AF_INET

    clean_settings.setValue(net_mod.HOST_FAMILY_KEY, json.dumps(["a list"]))
    net_mod._host_family_pref.clear()
    net_mod.load_host_family_prefs()
    assert net_mod.host_family("x.test") == socket.AF_INET


def test_403_flip_is_persisted_from_http_get(nr, clean_settings, monkeypatch):
    """真实请求路径：403 翻转地址族后，下一次启动直接从 IPv6 开始。"""
    session = _Session([
        _Resp(403, {}, b"", "Forbidden"),
        _Resp(200, {}, b"<html>ok</html>", "OK"),
    ])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    net_mod.http_get("https://www.banshanren2.com/book/1/2.html", use_cache=False, retries=0)
    saved = json.loads(clean_settings.value(net_mod.HOST_FAMILY_KEY, "", type=str))
    assert saved.get("www.banshanren2.com") == "ipv6"


def test_looks_connection_error(nr):
    assert net_mod._looks_connection_error(ConnectionResetError(10054, "reset"))
    assert net_mod._looks_connection_error(RuntimeError("Remote end closed connection"))
    assert net_mod._looks_connection_error(ConnectionRefusedError(10061, "refused"))
    assert not net_mod._looks_connection_error(ValueError("bad json"))


# ---------------- 冷却对所有书源统一生效 ----------------

def test_paused_host_fails_fast_without_network(nr, monkeypatch):
    """冷却中的域名（403 封禁或 429 限流）不该再打网络：所有书源都走同一条路。"""
    calls = []

    class _S:
        def request(self, method, url, **kwargs):
            calls.append(url)
            return _Resp(200, {}, b"<html>ok</html>", "OK")

    monkeypatch.setattr(net_mod, "_http_session", lambda: _S())

    net_mod.mark_host_rate_limited("blocked.test", 60, status=403)
    with pytest.raises(net_mod.HTTPStatusError) as ei:
        net_mod.http_get("https://blocked.test/x", use_cache=False, retries=2)
    assert ei.value.status == 403
    assert "冷却中" in str(ei.value)
    assert calls == []  # 没发请求
    assert net_mod.is_access_denied(ei.value)  # 上层仍能识别成“拒绝访问”

    net_mod.mark_host_rate_limited("limited.test", 90, status=429)
    with pytest.raises(net_mod.RateLimitError) as ei:
        net_mod.http_get("https://limited.test/x", use_cache=False, retries=2)
    assert 60 < ei.value.retry_after <= 90  # 剩余冷却时间
    assert calls == []

    # 其它域名不受影响
    assert net_mod.http_get("https://free.test/x", use_cache=False) == "<html>ok</html>"
    assert calls == ["https://free.test/x"]


def test_post_search_also_honors_pause(nr, monkeypatch):
    called = []
    monkeypatch.setattr(net_mod, "_fetch_bytes_requests",
                        lambda *a, **k: called.append(a) or b"<html>ok</html>")
    net_mod.mark_host_rate_limited("post.test", 30, status=403)
    with pytest.raises(net_mod.HTTPStatusError):
        net_mod.http_post_text("https://post.test/search", {"k": "v"})
    assert called == []


def test_access_denied_marked_with_status(nr, monkeypatch):
    session = _Session([_Resp(403, {}, b"", "Forbidden"), _Resp(403, {}, b"", "Forbidden")])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    with pytest.raises(net_mod.HTTPStatusError):
        net_mod.http_get("https://deny.test/a", use_cache=False, retries=1)
    assert net_mod.host_pause_status("deny.test") == 403
    net_mod.mark_host_rate_limited("rate.test", 5)
    assert net_mod.host_pause_status("rate.test") == 429


# ---------------- POST 与 GET 共用同一条请求管线 ----------------

def test_post_429_waits_retry_after_then_retries(nr, monkeypatch):
    """POST 书源被限流时也要按 Retry-After 等一等再重试（以前直接算失败）。"""
    session = _Session([
        _Resp(429, {"Retry-After": "2"}, b"", "Too Many Requests"),
        _Resp(200, {}, b"<html>ok</html>", "OK"),
    ])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    monkeypatch.setattr(net_mod.time, "sleep", lambda *_: None)
    seen = []
    prev = net_mod.set_wait_callback(seen.append)
    try:
        text = net_mod.http_post_text("https://post429.test/search", {"k": "v"})
    finally:
        net_mod.set_wait_callback(prev)
    assert text == "<html>ok</html>"
    assert session.calls == 2
    assert any("限流" in m for m in seen)
    assert net_mod.host_pause_status("post429.test") == 429


def test_post_403_flips_address_family_and_retries(nr, monkeypatch):
    session = _Session([
        _Resp(403, {}, b"", "Forbidden"),
        _Resp(200, {}, b"<html>ok</html>", "OK"),
    ])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    text = net_mod.http_post_text("https://postflip.test/search", {"k": "v"})
    assert text == "<html>ok</html>"
    assert session.calls == 2
    assert net_mod.host_family("postflip.test") == socket.AF_INET6
    assert net_mod.host_paused_for("postflip.test") == 0


def test_post_503_retries_then_succeeds(nr, monkeypatch):
    session = _Session([
        _Resp(503, {"Retry-After": "0"}, b"", "Service Unavailable"),
        _Resp(200, {}, b"<html>ok</html>", "OK"),
    ])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    monkeypatch.setattr(net_mod.time, "sleep", lambda *_: None)
    text = net_mod.http_post_text("https://post503.test/search", {"k": "v"})
    assert text == "<html>ok</html>"
    assert session.calls == 2


def test_post_404_is_not_retried(nr, monkeypatch):
    session = _Session([_Resp(404, {}, b"", "Not Found")])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    with pytest.raises(net_mod.HTTPStatusError) as ei:
        net_mod.http_post_text("https://post404.test/search", {"k": "v"})
    assert ei.value.status == 404
    assert session.calls == 1  # 404 不重试


def test_post_failure_keeps_its_own_error_prefix(nr, monkeypatch):
    """重试耗尽后的 SourceError 仍用“搜索请求失败”前缀，便于和 GET 的错误区分。"""
    calls = []

    def boom(*a, **k):
        calls.append(a)
        raise ConnectionError("connection reset")

    monkeypatch.setattr(net_mod, "_fetch_bytes_requests", boom)
    monkeypatch.setattr(net_mod, "_fetch_bytes_urllib", boom)
    monkeypatch.setattr(net_mod.time, "sleep", lambda *_: None)
    with pytest.raises(net_mod.SourceError) as ei:
        net_mod.http_post_text("https://postdown.test/search", {"k": "v"}, retries=1)
    assert str(ei.value).startswith("搜索请求失败：postdown.test")
    assert len(calls) >= 3  # 首次 + 重试（requests 失败后还会走 urllib 兜底）


# ---------------- 排队等间隔之后要再检查一次冷却 ----------------

def test_cooldown_recheck_after_throttle_wait(nr, monkeypatch):
    """等请求间隔时别的线程刚把域名打进冷却：这一发请求不能再发出去。"""
    net_mod._host_paused_until.clear()

    def _throttle_then_race(host, min_interval=None):
        net_mod.mark_host_rate_limited(host, 60, status=403)

    monkeypatch.setattr(net_mod, "_throttle", _throttle_then_race)
    calls = []
    monkeypatch.setattr(net_mod, "_fetch_bytes_requests",
                        lambda *a, **k: calls.append(a) or b"<html>ok</html>")
    with pytest.raises(net_mod.HTTPStatusError) as ei:
        net_mod.http_get("https://race.test/x", use_cache=False, retries=2)
    assert ei.value.status == 403
    assert "冷却中" in str(ei.value)
    assert calls == []  # 一发都没发


def test_cooldown_recheck_also_applies_to_post(nr, monkeypatch):
    net_mod._host_paused_until.clear()

    def _throttle_then_race(host, min_interval=None):
        net_mod.mark_host_rate_limited(host, 60, status=403)

    monkeypatch.setattr(net_mod, "_throttle", _throttle_then_race)
    calls = []
    monkeypatch.setattr(net_mod, "_fetch_bytes_requests",
                        lambda *a, **k: calls.append(a) or b"<html>ok</html>")
    with pytest.raises(net_mod.HTTPStatusError):
        net_mod.http_post_text("https://racepost.test/search", {"k": "v"})
    assert calls == []


def test_own_429_wait_is_not_mistaken_for_other_threads_cooldown(nr, monkeypatch):
    """自己等过的 429 冷却不该在重试时被当成“别人刚打的冷却”而提前放弃。"""
    session = _Session([
        _Resp(429, {"Retry-After": "1"}, b"", "Too Many Requests"),
        _Resp(200, {}, b"<html>ok</html>", "OK"),
    ])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    monkeypatch.setattr(net_mod.time, "sleep", lambda *_: None)  # 时间不前进
    text = net_mod.http_get("https://selfwait.test/a", use_cache=False, retries=1)
    assert text == "<html>ok</html>"
    assert session.calls == 2


# ---------------- 下载线程：403 快速失败 ----------------

class _DeniedSource:
    key = "deny_src"
    name = "403 源"
    concurrency = 2

    def __init__(self):
        self.calls = []

    def toc(self, book_url):
        from novelreader.models import BookMeta, ChapterRef
        return BookMeta(title="书"), [ChapterRef("第1章", "u1"), ChapterRef("第2章", "u2"),
                                      ChapterRef("第3章", "u3")]

    def chapter_text(self, url):
        self.calls.append(url)
        if url == "u1":
            return "正文u1"
        raise net_mod.HTTPStatusError(403, "Forbidden", 0, url)


def test_download_aborts_fast_on_403_without_markers(nr, app, clean_settings, tmp_path):
    src = _DeniedSource()
    path = str(tmp_path / "书.txt")
    thread = nr.DownloadThread(src, "https://a.test/book/1/", "书", path)
    waits = []
    thread._wait_seconds = lambda s: waits.append(s) or True
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is False, done
    assert "拒绝访问" in done[0][1] and "403" in done[0][1]
    assert src.calls.count("u2") == 1  # 403 不重试
    assert waits == []
    part = path + ".part"
    assert os.path.isfile(part) and not os.path.isfile(path)
    text = open(part, encoding="utf-8").read()
    assert "正文u1" in text
    assert "【缺失#" not in text  # 整站拒绝访问不写成“缺章节”
    resume = json.load(open(path + ".resume.json", encoding="utf-8"))
    assert resume["next_index"] == 1  # 断点停在第 2 章，稍后继续


def test_scan_reports_skipped_chapters_for_resume(nr, tmp_path):
    """未完成下载项要能看出已经跳过了几章（.resume.json 里的 missing 之前没被读出来）。"""
    part = tmp_path / "书.txt.part"
    part.write_text("《书》\n\n第1章\n\n正文\n\n", encoding="utf-8")
    resume = {"book_url": "https://a.test/book/1", "title": "书", "total": 10,
              "next_index": 4, "offset": 10, "source_key": "deny_src",
              "missing": [{"index": 2, "title": "第2章", "url": "u2", "marker": "m2"},
                          {"index": 3, "title": "第3章", "url": "u3", "marker": "m3"}]}
    (tmp_path / "书.txt.resume.json").write_text(
        json.dumps(resume, ensure_ascii=False), encoding="utf-8")
    items = nr.scan_incomplete_downloads(str(tmp_path))
    chapters = [it for it in items if it["kind"] == "chapters"]
    assert len(chapters) == 1
    assert chapters[0]["missing"] == 2
    assert chapters[0]["next_index"] == 4


# ---------------- 5xx 重试 ----------------

def test_503_is_retried_then_succeeds(nr, monkeypatch):
    session = _Session([
        _Resp(503, {"Retry-After": "0"}, b"", "Service Unavailable"),
        _Resp(200, {}, b"<html>ok</html>", "OK"),
    ])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    monkeypatch.setattr(net_mod.time, "sleep", lambda *_: None)
    text = net_mod.http_get("https://flaky.test/a", use_cache=False, retries=1)
    assert text == "<html>ok</html>"
    assert session.calls == 2


def test_503_exhausted_raises_after_retries(nr, monkeypatch):
    session = _Session([_Resp(503, {}, b"", "Service Unavailable") for _ in range(5)])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    monkeypatch.setattr(net_mod.time, "sleep", lambda *_: None)
    with pytest.raises(net_mod.HTTPStatusError) as ei:
        net_mod.http_get("https://flaky.test/a", use_cache=False, retries=2)
    assert ei.value.status == 503
    assert session.calls == 3  # 首次 + 2 次重试


def test_404_not_retried(nr, monkeypatch):
    session = _Session([_Resp(404, {}, b"", "Not Found")])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    with pytest.raises(net_mod.HTTPStatusError):
        net_mod.http_get("https://flaky.test/missing", use_cache=False, retries=2)
    assert session.calls == 1


# ---------------- 搬山人：地址族 + 镜像持久化 + URL 域名优先 ----------------

def _html(model):
    return ('<html><head><script id="bs3-model" type="application/json">%s</script>'
            '</head><body>ok</body></html>' % json.dumps(model, ensure_ascii=False))


def test_banshanren_persists_known_bases(nr, clean_settings):
    src = BanshanrenSource()
    assert src._known_bases == ()
    src._remember_base("https://www.banshanren2.com/")
    saved = json.loads(clean_settings.value(src.KNOWN_BASES_KEY, "", type=str))
    assert saved == ["https://www.banshanren2.com/"]
    # 新实例（模拟重启）直接读到已验证镜像
    again = BanshanrenSource()
    assert again._known_bases == ("https://www.banshanren2.com/",)


def test_banshanren_candidates_try_url_host_first(nr, clean_settings):
    src = BanshanrenSource()
    src._base = "https://www.banshanren1.com/"
    cands = src._chapter_candidates("https://www.banshanren2.com/book/7662/643904.html")
    # 记录里章节来自哪个镜像就先试那个（重启后不必从死域名/被风控的域名兜一圈）
    assert cands[0] == "https://www.banshanren2.com/book/7662/643904.html"
    assert any("www.banshanren1.com" in u for u in cands[1:])
    assert len(cands) == len(set(cands))


def test_banshanren_chapter_403_reports_access_denied(nr, clean_settings, monkeypatch):
    src = BanshanrenSource()
    src._base = "https://www.banshanren2.com/"
    src._known_bases = ("https://www.banshanren1.com/",)

    def handler(url, source=None, **kwargs):
        raise net_mod.HTTPStatusError(403, "Forbidden", 0, url)

    monkeypatch.setattr(bs_mod, "http_get", handler)
    with pytest.raises(net_mod.HTTPStatusError) as ei:
        src.chapter_text("https://www.banshanren2.com/book/7662/643904.html")
    assert ei.value.status == 403


# ---------------- MissingFixThread：403/限流时快速失败并给出原因 ----------------

class _FixSource:
    key = "fake"
    name = "假源"

    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0

    def chapter_text(self, url):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "正文 %s" % url


def _make_missing(tmp_path, count=4):
    from novelreader.threads import DownloadThread
    path = str(tmp_path / "书.txt")
    lines = ["《书》\n\n"]
    entries = []
    for i in range(1, count + 1):
        marker = DownloadThread.missing_marker(i, "第%d章" % i)
        lines.append("第%d章\n\n%s\n\n" % (i, marker))
        entries.append({"index": i, "title": "第%d章" % i,
                        "url": "https://x.test/%d.html" % i, "marker": marker})
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(lines))
    with open(path + ".missing.json", "w", encoding="utf-8") as f:
        json.dump({"book_url": "https://x.test/book/1", "source_key": "fake",
                   "entries": entries}, f, ensure_ascii=False)
    return path, entries


def test_missing_fix_aborts_fast_on_403_with_reason(nr, app, tmp_path):
    """403 时不要一章章硬试：立刻停下并说明原因（剩余章节保留，稍后再试）。"""
    from novelreader.threads import MissingFixThread
    path, entries = _make_missing(tmp_path, count=4)
    src = _FixSource([net_mod.HTTPStatusError(403, "Forbidden", 0,
                                              "https://x.test/1.html")])
    thread = MissingFixThread(path, src)
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is False
    msg = done[0][1]
    assert "403" in msg and "请等几分钟" in msg
    assert src.calls == 1  # 只试了第一章
    payload = json.load(open(path + ".missing.json", encoding="utf-8"))
    assert len(payload["entries"]) == 4  # 一章都没丢


def test_missing_fix_long_rate_limit_aborts_with_wait_hint(nr, app, tmp_path):
    from novelreader.threads import MissingFixThread
    path, _entries = _make_missing(tmp_path, count=3)
    src = _FixSource([net_mod.RateLimitError(429, "Too Many Requests", 300, "u1")])
    thread = MissingFixThread(path, src)
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is False
    assert "429" in done[0][1] and "300" in done[0][1]
    assert src.calls == 1


def test_missing_fix_stops_after_three_consecutive_failures(nr, app, tmp_path):
    from novelreader.threads import MissingFixThread
    path, entries = _make_missing(tmp_path, count=5)
    src = _FixSource([RuntimeError("随机失败")] * 30)
    thread = MissingFixThread(path, src)
    thread._wait = lambda s: True  # 不真等
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is False
    assert "随机失败" in done[0][1]
    # 每章内部重试 1 次（共 2 次调用）；连续 3 章失败后停止，不再把剩下章节都试一遍
    assert src.calls == 6
    payload = json.load(open(path + ".missing.json", encoding="utf-8"))
    assert len(payload["entries"]) == 5


# ---------------- 设置批量写入 / 防抖 ----------------

def test_settings_set_values_writes_once(nr, tmp_path):
    from novelreader.settings import SettingsStore
    store = SettingsStore(str(tmp_path / "s.json"), load=False)
    writes = []
    orig_sync = store.sync

    def counting_sync():
        writes.append(1)
        return orig_sync()

    store.sync = counting_sync
    store.setValues({"cfg/a": 1, "cfg/b": 2, "cfg/c": "x", "cfg/d": True})
    assert len(writes) == 1  # 4 个键只落盘一次
    assert store.value("cfg/a") == 1 and store.value("cfg/c") == "x"
    store.setValue("cfg/e", 5)
    assert len(writes) == 2


def test_save_cfg_batches_all_keys(nr, clean_settings, monkeypatch):
    cfg = nr.load_cfg()  # 先读一次（内部可能触发迁移写入），再开始记录
    seen = []
    orig = nr.SETTINGS.setValues

    def spy(values, sync=True):
        seen.append(dict(values))
        return orig(values, sync=sync)

    monkeypatch.setattr(nr.SETTINGS, "setValues", spy)
    cfg["font_size"] = 20
    cfg["theme"] = "day"
    nr.save_cfg(cfg)
    assert len(seen) == 1  # 整份配置一次写入
    assert seen[0]["cfg/font_size"] == 20
    assert "cfg/theme" in seen[0]


# ---------------- 单实例冲突确认 ----------------

def test_confirm_parallel_start_buttons(nr, monkeypatch):
    from novelreader import app as app_mod

    class FakeBox:
        AcceptRole = 1
        RejectRole = 2
        Warning = 3
        clicked = None

        def __init__(self):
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
            self.buttons.append(text)
            return text

        def setDefaultButton(self, btn):
            self.default = btn

        def exec(self):
            self.clicked = self.buttons[self.pick]

        def clickedButton(self):
            return self.clicked

    monkeypatch.setattr(app_mod, "QMessageBox", FakeBox)
    FakeBox.pick = 0  # 选“仍然启动”
    assert app_mod._confirm_parallel_start("LockFailedError") is True
    assert "LockFailedError" in FakeBox.instance.info
    FakeBox.pick = 1  # 选“退出”
    assert app_mod._confirm_parallel_start("LockFailedError") is False


# ---------------- 书源镜像锁 ----------------

def test_mirror_fallback_has_lock_and_does_not_clobber(nr, clean_settings):
    import novelreader.sources as sources_pkg
    from novelreader.models import BookSource, SearchPage
    from novelreader.net import SourceError

    class FakeSource(BookSource):
        key = "lock_test"
        name = "锁测试"
        home = "https://h1.test/"
        mirror_homes = ()

        def __init__(self):
            self.calls = []

        def search(self, keyword, page=1):
            self.calls.append(self.home)
            if "h1.test" in self.home:
                raise SourceError("h1 挂了")
            return SearchPage([], 1, 1)

    src = FakeSource()
    src.mirror_homes = ("https://h2.test",)
    sources_pkg._install_mirror_fallback(src)
    assert getattr(src, "_mirror_lock", None) is not None
    src.search("x")
    assert "h2.test" in src.home
    assert any("h1.test" in h for h in src.mirror_homes)
    assert len(src.calls) == 2
    assert "h1.test" in src.calls[0] and "h2.test" in src.calls[1]
