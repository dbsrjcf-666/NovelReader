"""搬山人书源：目录标题缺失时补全、目录页抓取失败时的兜底、章节页回退。"""
import json
import time

import pytest

import novelreader.sources.banshanren as bs_mod
from novelreader.sources.banshanren import BanshanrenSource


def _html(model):
    return ('<html><head><script id="bs3-model" type="application/json">%s</script>'
            '</head><body>ok</body></html>' % json.dumps(model, ensure_ascii=False))


def _book_model(partial_titles=True, aid=7448, count=9):
    chapters = []
    for i in range(count):
        url = "/book/%s/%d.html" % (aid, 607731 + i)
        if (not partial_titles) or i < 6 or i == count - 1:
            chapters.append({"t": "第%d章 标题%d" % (i + 1, i + 1), "url": url})
        else:
            chapters.append({"url": url})  # 真实站点：中间章节只有 url，没有 t
    return {
        "title": "被玩弄的大小姐",
        "route": "book/%s" % aid,
        "aid": aid,
        "chapters": chapters,
        "books": {
            str(aid): {
                "i": aid, "t": "被玩弄的大小姐", "a": "pappo", "s": "完结",
                "c": count, "d": "简介内容", "date": "2026-12-17",
                "info": "/book/%s.html" % aid,
                "catalog": "/index/%s/" % aid,
            }
        },
    }


def _catalog_model(aid=7448, count=9):
    chapters = [{"t": "第%d章 标题%d" % (i + 1, i + 1),
                 "url": "/book/%s/%d.html" % (aid, 607731 + i)}
                for i in range(count)]
    return {"title": "被玩弄的大小姐 最新章节列表", "route": "catalog/%s" % aid,
            "aid": aid, "chapters": chapters, "books": {}}


class _FakeHTTP:
    def __init__(self, pages):
        self.pages = pages  # [(url 子串, html 或 Exception)]
        self.calls = []

    def __call__(self, url, source=None, **kwargs):
        self.calls.append(url)
        for needle, value in self.pages:
            if needle in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise bs_mod.SourceError("404 %s" % url)


@pytest.fixture(autouse=True)
def _clean_net_state(nr):
    """每个用例前后清掉限流冷却，避免“验证页冷却”影响其它用例。"""
    import novelreader.net as net_mod
    for d in (net_mod._host_paused_until, net_mod._host_pause_status,
              net_mod._host_interval):
        d.clear()
    yield
    for d in (net_mod._host_paused_until, net_mod._host_pause_status,
              net_mod._host_interval):
        d.clear()


@pytest.fixture()
def source(nr, monkeypatch):
    src = BanshanrenSource()
    src._base = "https://www.banshanren1.com/"
    src._base_time = time.time() + 100000  # 不触发站点探测
    return src


# ---------------- 超时预算与“验证页 ≠ 站点改版” ----------------

_CHALLENGE_HTML = (
    "<!doctype html><html><head><title>Just a moment...</title></head>"
    "<body><div id='challenge-platform'>Checking your browser before accessing..."
    + ("x" * 1200) + "</div></body></html>")


def test_looks_blocked_page_distinguishes_challenge_from_redesign(nr):
    src = BanshanrenSource()
    assert src._looks_blocked_page(_CHALLENGE_HTML) is True
    assert src._looks_blocked_page("<html><body>403 Forbidden</body></html>") is True  # 很短的错误页
    # 正常长页面（只是没有 bs3-model）：像是改版，不该当成验证页
    long_page = "<html><body>" + ("<p>正文内容</p>" * 300) + "</body></html>"
    assert src._looks_blocked_page(long_page) is False


def test_search_uses_known_base_without_probing_home(nr, source, clean_settings, monkeypatch):
    """已知有可用站点时直接搜，不必先请求首页探测（少一次慢请求）。"""
    search_model = {
        "count": 1, "total": 1, "page": 1, "ids": [7448],
        "books": {"7448": {"t": "斗破苍穹", "a": "天蚕土豆", "c": 100,
                           "info": "/book/7448.html"}},
    }
    fake = _FakeHTTP([("search/", _html(search_model))])
    monkeypatch.setattr(bs_mod, "http_get", fake)
    page = source.search("斗破苍穹")
    assert len(page.hits) == 1 and page.hits[0].title == "斗破苍穹"
    assert len(fake.calls) == 1
    assert "search/" in fake.calls[0]


def test_search_challenge_page_reports_rate_limit_and_cools_host(nr, source, clean_settings,
                                                                  monkeypatch):
    """拿到的是 Cloudflare 验证页：按限流提示“稍后再试”并冷却域名，而不是说站点改版。"""
    fake = _FakeHTTP([("search/", _CHALLENGE_HTML)])
    monkeypatch.setattr(bs_mod, "http_get", fake)
    with pytest.raises(bs_mod.RateLimitError) as ei:
        source.search("斗破苍穹")
    assert ei.value.retry_after == BanshanrenSource.BLOCKED_PAUSE
    assert bs_mod.host_paused_for("www.banshanren1.com") > 10


def test_search_network_timeout_is_not_structure_error(nr, source, clean_settings, monkeypatch):
    """网络超时只说抓取失败/站点暂时不可用，不能误报“站点结构可能已变化”。"""
    def fake(url, *a, **k):
        raise bs_mod.SourceError("请求失败：连接超时")

    monkeypatch.setattr(bs_mod, "http_get", fake)
    with pytest.raises(bs_mod.SourceError) as ei:
        source.search("斗破苍穹")
    msg = str(ei.value)
    assert "结构" not in msg
    assert "失败" in msg or "不可用" in msg


def test_search_respects_deadline_and_uses_short_timeouts(nr, source, clean_settings,
                                                           monkeypatch):
    """搜索路径不再“重试两次 × 每个镜像 25 秒”：单次请求 retries=0、timeout 有上限、总耗时受预算约束。"""
    source._known_bases = ("https://www.banshanren2.com/", "https://www.banshanren.cc/",
                           "https://www.banshanren.org/")
    seen = []

    def fake(url, src=None, **kwargs):
        seen.append((url, kwargs))
        raise bs_mod.SourceError("连接超时")

    monkeypatch.setattr(bs_mod, "http_get", fake)
    source.SEARCH_DEADLINE = 2.0
    t0 = time.time()
    with pytest.raises(bs_mod.SourceError):
        source.search("斗破苍穹")
    assert time.time() - t0 < 1.5
    assert len(seen) >= 2  # 换了镜像重试
    assert all(k.get("retries") == 0 for _u, k in seen)
    assert all(float(k.get("timeout") or 0) <= source.SEARCH_TIMEOUT for _u, k in seen)


def test_toc_challenge_page_is_rate_limit_not_redesign(nr, clean_settings, monkeypatch):
    src = BanshanrenSource()
    src._base = "https://www.banshanren1.com/"
    src._base_time = time.time() + 100000

    def fake(url, *a, **k):
        if "search" in url:
            raise bs_mod.SourceError("404")
        return _CHALLENGE_HTML if "book" in url else ""

    monkeypatch.setattr(bs_mod, "http_get", fake)
    with pytest.raises(bs_mod.RateLimitError) as ei:
        src.toc("https://www.banshanren1.com/book/7448.html")
    assert ei.value.retry_after == BanshanrenSource.BLOCKED_PAUSE
    assert bs_mod.host_paused_for("www.banshanren1.com") > 10


def test_toc_network_error_not_reported_as_redesign(nr, clean_settings, monkeypatch):
    src = BanshanrenSource()
    src._base = "https://www.banshanren1.com/"
    src._base_time = time.time() + 100000

    def fake(url, *a, **k):
        raise bs_mod.SourceError("连接超时")

    monkeypatch.setattr(bs_mod, "http_get", fake)
    with pytest.raises(bs_mod.SourceError) as ei:
        src.toc("https://www.banshanren1.com/book/7448.html")
    msg = str(ei.value)
    assert "结构可能已变化" not in msg
    assert "超时" in msg or "暂时不可用" in msg or "抓取失败" in msg


def test_chapter_challenge_page_raises_rate_limit_and_cools_host(nr, source, clean_settings,
                                                                  monkeypatch):
    """章节页拿到验证页：当成限流（等一会儿可重试）并冷却域名，不再逐章误报“结构变化”。"""
    fake = _FakeHTTP([
        ("/book/7448/607737.html", _CHALLENGE_HTML),
    ])
    monkeypatch.setattr(bs_mod, "http_get", fake)
    with pytest.raises(bs_mod.RateLimitError) as ei:
        source.chapter_text("https://www.banshanren1.com/book/7448/607737.html")
    assert ei.value.retry_after == BanshanrenSource.BLOCKED_PAUSE
    assert bs_mod.host_paused_for("www.banshanren1.com") > 10


def test_resolve_base_skips_recently_failed_candidates(nr, clean_settings, monkeypatch):
    """探测失败的镜像短期不再重复试（否则每个死域名都要白等一次超时）。"""
    src = BanshanrenSource()
    src._base = None
    now = time.time()
    dead = ["https://www.banshanren1.com/", "https://www.banshanren.org/",
            "https://www.banshanren.cc/"]
    for b in dead:
        src._probe_failed_at[b] = now
    probed = []

    def fake(url, *a, **k):
        probed.append(url)
        if "banshanren2.com" in url:
            return _html(_book_model(partial_titles=False, aid=1, count=2))
        raise bs_mod.SourceError("超时")

    monkeypatch.setattr(bs_mod, "http_get", fake)
    base = src._resolve_base(deadline=now + 10)
    assert base == "https://www.banshanren2.com/"
    assert not any("banshanren1.com" in u for u in probed)
    assert not any("banshanren.org" in u for u in probed)


def test_probe_failure_forgets_known_base(nr, clean_settings, monkeypatch):
    """已记住的镜像探测失败后要从已验证列表里摘掉，免得每次下载都先拿它等超时。"""
    src = BanshanrenSource()
    src._known_bases = ("https://www.banshanren2.com/",)
    src._save_known_bases()

    def fail(url, *a, **k):
        raise bs_mod.SourceError("超时")

    monkeypatch.setattr(bs_mod, "http_get", fail)
    assert src._probe_one_safe("https://www.banshanren2.com/", 3.0, fail) is False
    assert src._known_bases == ()
    assert json.loads(clean_settings.value(src.KNOWN_BASES_KEY, "", type=str)) == []


def test_toc_fills_titles_from_catalog_page(nr, source, clean_settings, monkeypatch):
    """书页 chapters 只有前几章+末章带标题（其余只有 url），不能丢章，要从目录页补标题。"""
    fake = _FakeHTTP([
        ("/book/7448.html", _html(_book_model(partial_titles=True))),
        ("/index/7448/", _html(_catalog_model(count=9))),
    ])
    monkeypatch.setattr(bs_mod, "http_get", fake)
    meta, chapters = source.toc("https://www.banshanren1.com/book/7448.html")

    assert meta.title == "被玩弄的大小姐"
    assert meta.author == "pappo"
    assert len(chapters) == 9  # 不能只剩 7 章
    assert [c.title for c in chapters] == ["第%d章 标题%d" % (i + 1, i + 1) for i in range(9)]
    # 章节地址统一成老式 /book/{aid}/{cid}.html（新旧镜像都认）
    assert chapters[0].url == "https://www.banshanren1.com/book/7448/607731.html"
    assert chapters[-1].url == "https://www.banshanren1.com/book/7448/607739.html"
    assert any("/index/7448/" in c for c in fake.calls)


def test_toc_falls_back_when_catalog_unavailable(nr, source, clean_settings, monkeypatch):
    """目录页也打不开时：仍返回书页里的全部章节，缺的标题用序号兜底（不丢章）。"""
    fake = _FakeHTTP([
        ("/book/7448.html", _html(_book_model(partial_titles=True))),
    ])
    monkeypatch.setattr(bs_mod, "http_get", fake)
    meta, chapters = source.toc("https://www.banshanren1.com/book/7448.html")

    assert len(chapters) == 9
    assert [c.title for c in chapters[:6]] == ["第%d章 标题%d" % (i + 1, i + 1) for i in range(6)]
    assert chapters[6].title == "第7章"
    assert chapters[7].title == "第8章"
    assert chapters[8].title == "第9章 标题9"
    urls = [c.url for c in chapters]
    assert len(set(urls)) == 9


def test_toc_skips_catalog_when_book_page_already_complete(nr, source, clean_settings, monkeypatch):
    """小书（书页目录本来就完整带标题）不必多请求目录页。"""
    fake = _FakeHTTP([
        ("/book/100.html", _html(_book_model(partial_titles=False, aid=100, count=5))),
    ])
    monkeypatch.setattr(bs_mod, "http_get", fake)
    meta, chapters = source.toc("https://www.banshanren1.com/book/100.html")
    assert len(chapters) == 5
    assert all(c.title for c in chapters)
    assert not any("/index/" in c for c in fake.calls)


def test_toc_novel_slug_url_switches_mirror(nr, clean_settings, monkeypatch):
    """新站 /novel/<slug> 地址：旧镜像 404 时要自动换到支持的镜像并记住。"""
    src = BanshanrenSource()
    src._base = None
    slug_model = _book_model(partial_titles=False, aid=7448, count=3)
    fake = _FakeHTTP([
        # 回家的路探测失败（不提供），只能靠候选列表
        ("banshanren2.com/novel/beiwannongdedaxiaojie",
         _html(slug_model)),
    ])
    monkeypatch.setattr(bs_mod, "http_get", fake)
    meta, chapters = src.toc("https://www.banshanren2.com/novel/beiwannongdedaxiaojie")
    assert len(chapters) == 3
    assert src._base == "https://www.banshanren2.com/"
    assert clean_settings.value("sources/banshanren/base", "", type=str) == "https://www.banshanren2.com/"


def test_chapters_from_model_keeps_untitled_and_normalises_urls(nr):
    src = BanshanrenSource()
    model = {"chapters": [
        {"url": "/novel/beiwannongdedaxiaojie/607731", "t": "第1章"},
        {"url": "/novel/beiwannongdedaxiaojie/607732"},
        {"t": "没有地址的坏数据"},
    ]}
    chapters = src._chapters_from_model(model, "https://www.banshanren2.com/", aid="7448")
    assert len(chapters) == 2  # 没 url 的丢弃，没标题的保留
    assert chapters[0].url == "https://www.banshanren2.com/book/7448/607731.html"
    assert chapters[1].url == "https://www.banshanren2.com/book/7448/607732.html"
    assert chapters[1].title == ""


def test_chapter_text_falls_back_to_current_mirror(nr, source, clean_settings, monkeypatch):
    """传入的章节地址所在域名挂了：换到当前可用站点的同路径重试。"""
    chapter_model = {"title": "第7章", "text": "<p>第一段正文。</p><p>第二段正文。</p>",
                     "route": "read/7448/7", "aid": 7448}
    fake = _FakeHTTP([
        ("banshanren9.com", bs_mod.SourceError("域名已失效")),
        ("banshanren1.com/book/7448/607737.html", _html(chapter_model)),
    ])
    monkeypatch.setattr(bs_mod, "http_get", fake)
    text = source.chapter_text("https://www.banshanren9.com/book/7448/607737.html")
    assert "第一段正文" in text and "第二段正文" in text
    assert any("banshanren1.com/book/7448/607737.html" in c for c in fake.calls)


def test_chapter_text_rejects_empty_body(nr, source, clean_settings, monkeypatch):
    fake = _FakeHTTP([
        ("/book/7448/607737.html", _html({"text": "", "route": "read/7448/7"})),
    ])
    monkeypatch.setattr(bs_mod, "http_get", fake)
    with pytest.raises(bs_mod.SourceError):
        source.chapter_text("https://www.banshanren1.com/book/7448/607737.html")
