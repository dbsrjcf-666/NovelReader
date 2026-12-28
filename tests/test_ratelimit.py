"""流控与下载重试：429 限流处理、镜像切换、章节重试、取消。"""
import json
import os
import threading
import time

import pytest

import novelreader.net as net_mod
import novelreader.sources.banshanren as bs_mod
from novelreader.models import ChapterRef
from novelreader.sources.banshanren import BanshanrenSource


def _html(model):
    return ('<html><head><script id="bs3-model" type="application/json">%s</script>'
            '</head><body>ok</body></html>' % json.dumps(model, ensure_ascii=False))


class _Resp:
    def __init__(self, status_code, headers=None, body=b"{}", reason="", url=""):
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body
        self.reason = reason
        self.url = url

    def iter_content(self, size=65536):
        yield self._body

    def close(self):
        pass


class _Session:
    """假的 requests.Session：按顺序返回预置响应。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []
        self.headers = {}

    def request(self, method, url, **kwargs):
        self.urls.append(url)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def _clean_net_state(nr):
    """每个用例前后清掉限流冷却，避免互相影响。"""
    net_mod._host_paused_until.clear()
    net_mod._host_interval.clear()
    yield
    net_mod._host_paused_until.clear()
    net_mod._host_interval.clear()


def test_http_get_429_long_retry_after_raises_immediately(nr, monkeypatch):
    session = _Session([_Resp(429, {"Retry-After": "300"}, b"", "Too Many Requests",
                              "https://www.banshanren2.com/book/7448/1.html")])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    t0 = time.time()
    with pytest.raises(net_mod.RateLimitError) as ei:
        net_mod.http_get("https://www.banshanren2.com/book/7448/1.html",
                         use_cache=False, retries=2)
    assert time.time() - t0 < 1.0  # 不等 300 秒，立刻交回上层
    err = ei.value
    assert err.status == 429 and err.retry_after == 300
    assert "429" in str(err) and "banshanren2.com" in str(err)
    # 记下了冷却，后续对这个域名先看冷却状态
    assert net_mod.host_paused_for("www.banshanren2.com") > 250
    assert net_mod.host_paused_for("www.banshanren1.com") == 0


def test_http_get_429_short_retry_after_retries_then_succeeds(nr, monkeypatch):
    session = _Session([
        _Resp(429, {"Retry-After": "0"}, b"", "Too Many Requests", "https://a.test/x"),
        _Resp(200, {}, b"<html>ok</html>", "OK", "https://a.test/x"),
    ])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)
    monkeypatch.setattr(net_mod, "RATE_LIMIT_AUTO_WAIT", 0.02)  # 测试里不等 1 秒
    text = net_mod.http_get("https://a.test/x", use_cache=False, retries=1)
    assert text == "<html>ok</html>"
    assert len(session.urls) == 2


def test_http_get_404_does_not_fall_back_to_urllib(nr, monkeypatch):
    """HTTP 状态错误说明站点已回应：不要再用 urllib 重试一遍（会掩盖真实错误）。"""
    session = _Session([_Resp(404, {}, b"", "Not Found", "https://a.test/missing")])
    monkeypatch.setattr(net_mod, "_http_session", lambda: session)

    def fail_urllib(*a, **k):
        raise AssertionError("不应该走 urllib 兜底")

    monkeypatch.setattr(net_mod, "_fetch_bytes_urllib", fail_urllib)
    with pytest.raises(net_mod.SourceError) as ei:
        net_mod.http_get("https://a.test/missing", use_cache=False, retries=2)
    assert "404" in str(ei.value)
    assert len(session.urls) == 1  # 也不重试 404


def test_retry_after_parsing(nr):
    assert net_mod._parse_retry_after("120") == 120.0
    assert net_mod._parse_retry_after("") == 0.0
    assert net_mod._parse_retry_after("garbage") == 0.0
    future = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(time.time() + 90))
    assert 60 <= net_mod._parse_retry_after(future) <= 100


class _FakeHTTP:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def __call__(self, url, source=None, **kwargs):
        self.calls.append(url)
        return self.handler(url)


def test_banshanren_chapter_switches_mirror_on_rate_limit(nr, clean_settings, monkeypatch):
    """一个镜像 429 时，章节请求立刻换另一个镜像（两个镜像是独立限流额度）。"""
    src = BanshanrenSource()
    src._base = "https://www.banshanren2.com/"
    src._known_bases = ("https://www.banshanren1.com/",)
    model = {"title": "第51章", "text": "<p>正文内容。</p>", "route": "read/7448/51"}

    def handler(url):
        if "banshanren2.com" in url:
            raise net_mod.RateLimitError(429, "Too Many Requests", 300, url)
        return _html(model)

    fake = _FakeHTTP(handler)
    monkeypatch.setattr(bs_mod, "http_get", fake)
    net_mod.mark_host_rate_limited("www.banshanren2.com", 300)
    text = src.chapter_text("https://www.banshanren2.com/book/7448/607781.html")
    assert "正文内容" in text
    # 冷却中的 banshanren2 被排到最后，先请求的是 banshanren1
    assert all("banshanren1.com" in u for u in fake.calls[:2])
    assert net_mod.host_paused_for("www.banshanren2.com") > 200


def test_banshanren_chapter_all_mirrors_limited_raises_rate_limit(nr, clean_settings, monkeypatch):
    src = BanshanrenSource()
    src._base = "https://www.banshanren2.com/"
    src._known_bases = ("https://www.banshanren1.com/",)

    def handler(url):
        raise net_mod.RateLimitError(429, "Too Many Requests", 180, url)

    monkeypatch.setattr(bs_mod, "http_get", _FakeHTTP(handler))
    with pytest.raises(net_mod.RateLimitError) as ei:
        src.chapter_text("https://www.banshanren2.com/book/7448/607781.html")
    assert ei.value.retry_after == 180


class _Source:
    key = "fake"
    name = "假源"
    concurrency = 2

    def __init__(self, failures=None, always_fail=None, chapters=3):
        # failures: {url: [异常, ...]} 按顺序抛，抛完后正常返回
        # always_fail: {url: 异常} 每次都抛
        self.failures = {k: list(v) for k, v in (failures or {}).items()}
        self.always_fail = dict(always_fail or {})
        self.chapter_count = chapters
        self.calls = []
        self._lock = threading.Lock()

    def toc(self, book_url):
        from novelreader.models import BookMeta
        chapters = [ChapterRef("第%d章" % i, "u%d" % i)
                    for i in range(1, self.chapter_count + 1)]
        return BookMeta(title="书"), chapters

    def chapter_text(self, url):
        with self._lock:
            self.calls.append(url)
            pending = self.failures.get(url) or []
            if pending:
                raise pending.pop(0)
            if url in self.always_fail:
                raise self.always_fail[url]
        return "正文" + url

    def count(self, url):
        return self.calls.count(url)


def _make_thread(nr, source, tmp_path, monkeypatch):
    path = str(tmp_path / "书.txt")
    return nr.DownloadThread(source, "https://a.test/book/1/", "书", path)


def test_download_retries_rate_limited_chapter(nr, app, clean_settings, tmp_path, monkeypatch):
    """章节被限流 → 等 Retry-After 后重试同一章，下载不中断。"""
    src = _Source(failures={
        "u2": [net_mod.RateLimitError(429, "Too Many Requests", 5, "u2")]})
    thread = _make_thread(nr, src, tmp_path, monkeypatch)
    waits = []
    thread._wait_seconds = lambda s: waits.append(s) or True
    messages = []
    thread.progress.connect(lambda done, total, title: messages.append(title))
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))

    thread.run()  # 直接同步执行（不用线程）
    assert done and done[0][0] is True, done
    assert src.count("u2") == 2  # 第 2 章被重试了一次
    assert waits == [5.0]  # 等了 Retry-After 的秒数
    assert any("限流" in m for m in messages)
    content = open(thread.file_path, encoding="utf-8").read()
    assert "正文u2" in content and "正文u3" in content


def test_download_retries_transient_error(nr, app, clean_settings, tmp_path, monkeypatch):
    """普通失败（断线/超时）短退避重试，不立刻把整个下载判死。"""
    src = _Source(failures={"u2": [net_mod.SourceError("请求超时")]})
    thread = _make_thread(nr, src, tmp_path, monkeypatch)
    waits = []
    thread._wait_seconds = lambda s: waits.append(s) or True
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is True, done
    assert waits == [2.0]
    assert src.count("u2") == 2


def test_download_skips_failed_chapter_and_completes(nr, app, clean_settings, tmp_path, monkeypatch):
    """章节重试耗尽后跳过并写入占位标记，下载继续完成，缺失章节留待补下。"""
    src = _Source(always_fail={"u2": net_mod.SourceError("一直失败")})
    thread = _make_thread(nr, src, tmp_path, monkeypatch)
    thread._wait_seconds = lambda s: True
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is True, done
    assert "1 章下载失败已跳过" in done[0][1]
    # 首次 + chapter_retries(2) 次重试 = 一共 3 次，然后跳过继续下一章
    assert src.count("u2") == 3
    assert src.count("u3") == 1

    # 文件里是占位标记而不是正文
    text = open(thread.file_path, encoding="utf-8").read()
    marker = nr.DownloadThread.missing_marker(2, "第2章")
    assert marker in text
    assert "正文u3" in text and "正文u2" not in text

    # 缺失清单落盘，供“未完成下载”里补下
    missing_path = thread.file_path + ".missing.json"
    assert os.path.isfile(missing_path)
    payload = json.load(open(missing_path, encoding="utf-8"))
    assert payload["source_key"] == "fake"
    entry = payload["entries"][0]
    assert entry["index"] == 2 and entry["url"] == "u2"
    assert entry["marker"] == marker

    # 扫描“未完成下载”能看到这条缺失任务
    items = nr.scan_incomplete_downloads(str(tmp_path))
    kinds = {it["kind"]: it for it in items}
    assert "missing" in kinds
    assert kinds["missing"]["missing"] == 1
    assert kinds["missing"]["dest"] == thread.file_path


def test_download_aborts_on_consecutive_failures(nr, app, clean_settings, tmp_path, monkeypatch):
    """连续多章失败说明站点/网络整体挂了：停下并保留 .part 断点，避免空转。"""
    src = _Source(always_fail={u: net_mod.SourceError("站点挂了")
                               for u in ("u2", "u3")})
    thread = _make_thread(nr, src, tmp_path, monkeypatch)
    thread.MAX_CONSECUTIVE_FAILURES = 2
    thread._wait_seconds = lambda s: True
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is False, done
    assert "已保留断点" in done[0][1]
    assert os.path.isfile(thread.file_path + ".part")
    assert not os.path.isfile(thread.file_path)  # 未完成，不生成正式文件


def test_download_cancel_during_wait(nr, app, clean_settings, tmp_path, monkeypatch):
    """限流等待期间点取消：尽快结束，不把整章耗完。"""
    src = _Source(failures={
        "u2": [net_mod.RateLimitError(429, "Too Many Requests", 300, "u2")]})
    thread = _make_thread(nr, src, tmp_path, monkeypatch)

    def fake_wait(seconds):
        thread.cancel()  # 模拟用户在等待期间点了取消
        return False

    thread._wait_seconds = fake_wait
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is False, done
    assert "取消" in done[0][1]
    assert src.count("u2") == 1  # 取消后没有再重试


# ---------------- 断点清单写盘节流 ----------------

def _freeze_threads_time(monkeypatch):
    """把 threads 模块里的 time 换成可控的假时钟（不影响其它模块）。"""
    import types

    import novelreader.threads as threads_mod

    clock = {"t": 0.0}
    fake = types.SimpleNamespace(time=lambda: clock["t"],
                                 sleep=lambda _s: None,
                                 strftime=time.strftime,
                                 monotonic=lambda: clock["t"])
    monkeypatch.setattr(threads_mod, "time", fake)
    return clock


def test_resume_write_is_throttled_to_every_five_chapters(nr, app, clean_settings,
                                                           tmp_path, monkeypatch):
    """断点清单不再每章重写：时间不动时，靠“每 5 章”兜底，实际只写 3 次而不是 13 次。"""
    _freeze_threads_time(monkeypatch)
    src = _Source(chapters=12)
    thread = _make_thread(nr, src, tmp_path, monkeypatch)
    writes = []
    original = thread._write_resume

    def spy(path, payload):
        writes.append(int(payload.get("next_index", -1)))
        return original(path, payload)

    thread._write_resume = spy
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is True, done
    assert writes == [0, 5, 10]  # 文件头 1 次 + 第 5、10 章各 1 次

    # 最终文件完整、断点清单在完成后被删除
    text = open(thread.file_path, encoding="utf-8").read()
    assert text.count("正文u") == 12
    assert not os.path.isfile(thread.file_path + ".resume.json")


def test_resume_forced_on_cancel_before_throttle_window(nr, app, clean_settings,
                                                        tmp_path, monkeypatch):
    """取消时即使还没到节流窗口，也要把最新断点强制落盘。"""
    _freeze_threads_time(monkeypatch)
    src = _Source(failures={
        "u2": [net_mod.RateLimitError(429, "Too Many Requests", 300, "u2")]})
    thread = _make_thread(nr, src, tmp_path, monkeypatch)

    def fake_wait(seconds):
        thread.cancel()
        return False

    thread._wait_seconds = fake_wait
    done = []
    thread.done.connect(lambda ok, msg: done.append((ok, msg)))
    thread.run()
    assert done and done[0][0] is False, done
    assert "取消" in done[0][1]
    resume = json.load(open(thread.file_path + ".resume.json", encoding="utf-8"))
    assert resume["next_index"] == 1  # 第 1 章已写完并落盘（不是文件头那次写的 0）
