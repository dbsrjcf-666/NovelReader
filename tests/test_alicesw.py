"""爱丽丝小说网书源：搜索限流重试、目录分页、正文分页拼接、镜像改写。"""
import pytest

import novelreader.sources.alicesw as al_mod
from novelreader.sources.alicesw import AliceswSource


def _search_html(total=510, count=2, pages=None):
    cards = []
    for i in range(count):
        bid = 5064 + i
        cards.append(
            '<article class="bl-book ux-book" data-book-id="%d">'
            '<a class="bl-cover" href="/book/%d.html" aria-label="查看封面">'
            '<div class="cover"><img src="x.webp"></div></a>'
            '<div class="bl-book-copy">'
            '<h2><a href="/book/%d.html" title="風情譜之愛娘%d">風情譜之愛娘%d</a></h2>'
            '<p class="bl-meta"><a href="/author/x/">小柔柔</a> · 連載 · 23萬字</p>'
            '<div class="bl-tags"><a href="/tag/?tags=a">熟女</a></div>'
            '<p class="bl-intro ux-book-intro">简介内容%d</p>'
            '<div class="bl-row-footer"><span class="bl-updated">更新於 2026-12-28 18:11</span>'
            '</div></div></article>' % (bid, bid, bid, i, i, i))
    return (
        '<!doctype html><html><body>'
        '<section class="find-results ux-results" id="ux-results" data-total="%d">'
        '<div class="bl-books" id="book-results">%s</div>'
        '<nav class="pagination"><span>1 / %d</span></nav>'
        '</section></body></html>'
        % (total, "".join(cards), pages or (43 if total else 1)))


def _book_html(expected=2072):
    return (
        '<!doctype html><html><body><main class="ref-main ref-detail">'
        '<section class="ref-card ref-book-info"><header class="ref-book-heading">'
        '<a class="ref-book-cover" href="/book/4797/383844.html" aria-label="開始閱讀">'
        '<div class="cover"></div></a>'
        '<div><div class="ref-book-title"><h1>重生大只佬</h1>'
        '<button data-action="save"></button></div>'
        '<a class="ref-book-author" href="/author/tai/">'
        '<svg viewBox="0 0 24 24"><path d="M4 21v-2"></path></svg>太宰紫</a>'
        '<p><a href="/list/?category=12">穿越</a><span>連載</span>'
        '<span>720萬字</span><span>%d章</span></p></div></header>'
        '<div class="ref-book-facts"><div><span>最新章節</span>'
        '<a href="/book/4797/689810.html">第2072章 女處長(7)</a></div>'
        '<div><span>更新</span><strong>2026-12-24 11:51</strong></div></div>'
        '<div class="ref-book-panel" data-panel="intro">'
        '<div class="intro-prose"><p>天賦決定高度，重生一世。</p></div></div>'
        '</section></main></body></html>' % expected)


def _index_html(page=1, total_pages=2, items=None):
    if items is None:
        items = []
        base = 383844 + (page - 1) * 50
        for i in range(3):
            cid = base + i
            items.append((cid, "第%d章 标题%d" % (page * 3 + i, page * 3 + i)))
    links = "".join(
        '<a href="/book/4797/%d.html">'
        '<span class="chapter-title" title="%s">%s</span>'
        '<time class="chapter-updated">2026-11-26 21:51</time></a>'
        % (cid, title, title) for cid, title in items)
    return (
        '<!doctype html><html><body><main class="main wrap">'
        '<div class="page-heading"><div><h1>重生大只佬</h1>'
        '<p>太宰紫 · 共 2072 章</p></div>'
        '<a class="button" href="/book/4797/383844.html">開始閱讀</a></div>'
        '<div class="chapter-grid">%s</div>'
        '<nav class="pagination"><span>%d / %d</span></nav>'
        '</main></body></html>' % (links, page, total_pages))


def _chapter_html(text, next_href="", with_content=True):
    body = ('<div class="reading-text"><p>%s</p></div>' % text
            if with_content else "")
    nxt = ('<a id="linkNext" href="%s">下一頁</a>' % next_href
           if next_href else "")
    return (
        '<!doctype html><html><body><main class="reader-page">'
        '<article class="reader-prose" id="reader-prose">'
        '<h1>第1章 背德的母子</h1>%s</article>'
        '<nav class="reader-controls"><a href="/index/4797/">章節目錄</a>%s</nav>'
        '</main></body></html>' % (body, nxt))


class _FakeHTTP:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def __call__(self, url, source=None, **kwargs):
        self.calls.append((url, kwargs))
        return self.handler(url)


# ---------------- 搜索 ----------------

def test_search_parses_hits_and_total_pages(nr, clean_settings, monkeypatch):
    src = AliceswSource()
    fake = _FakeHTTP(lambda url: _search_html(total=510, count=3))
    monkeypatch.setattr(al_mod, "http_get", fake)
    page = src.search("熟女", 1)
    assert len(page.hits) == 3
    hit = page.hits[0]
    assert hit.title == "風情譜之愛娘0"
    assert hit.url == "https://www.alicesw.cc/book/5064.html"
    assert hit.author == "小柔柔"
    assert hit.status == "连载"
    assert "简介内容" in hit.extra.get("brief", "")
    assert page.total_pages == 43  # ceil(510 / 12)
    assert "q=%E7%86%9F%E5%A5%B3" in fake.calls[0][0]
    assert "page=1" in fake.calls[0][0]


def test_search_empty_results(nr, clean_settings, monkeypatch):
    src = AliceswSource()
    monkeypatch.setattr(al_mod, "http_get",
                        _FakeHTTP(lambda url: _search_html(total=0, count=0)))
    page = src.search("不存在", 1)
    assert page.hits == [] and page.total_pages == 1


def test_search_waits_retry_after_on_429(nr, clean_settings, monkeypatch):
    """搜索被限流（429 + Retry-After）：等提示秒数后重试一次并成功。"""
    src = AliceswSource()
    calls = []
    sleeps = []

    def fake(url, *a, **k):
        calls.append(url)
        if len(calls) == 1:
            raise al_mod.RateLimitError(429, "Too Many Requests", 8.0, url)
        return _search_html(total=26, count=2)

    monkeypatch.setattr(al_mod, "http_get", fake)
    monkeypatch.setattr(al_mod.time, "sleep", lambda s: sleeps.append(s))
    page = src.search("斗破苍穹", 1)
    assert len(page.hits) == 2
    assert len(calls) == 2
    assert sleeps and sleeps[0] >= 8.0


def test_search_gives_up_when_retry_after_too_long(nr, clean_settings, monkeypatch):
    src = AliceswSource()
    calls = []

    def fake(url, *a, **k):
        calls.append(url)
        raise al_mod.RateLimitError(429, "Too Many Requests", 120.0, url)

    monkeypatch.setattr(al_mod, "http_get", fake)
    with pytest.raises(al_mod.RateLimitError):
        src.search("斗破苍穹", 1)
    assert len(calls) == 1


# ---------------- 目录 ----------------

def test_toc_parses_meta_and_paginates_index(nr, clean_settings, monkeypatch):
    src = AliceswSource()
    pages = {
        "https://www.alicesw.cc/book/4797.html": _book_html(),
        "https://www.alicesw.cc/index/4797/?page=1": _index_html(page=1, total_pages=2),
        "https://www.alicesw.cc/index/4797/?page=2": _index_html(page=2, total_pages=2),
    }
    fake = _FakeHTTP(lambda url: pages[url])
    monkeypatch.setattr(al_mod, "http_get", fake)
    meta, chapters = src.toc("https://www.alicesw.cc/book/4797.html")

    assert meta.title == "重生大只佬"
    assert meta.author == "太宰紫"
    assert meta.status == "连载"
    assert meta.update == "2026-12-24 11:51"
    assert "天賦決定高度" in meta.intro
    assert meta.total_chapters == 2072
    assert [c.title for c in chapters] == [
        "第3章 标题3", "第4章 标题4", "第5章 标题5",
        "第6章 标题6", "第7章 标题7", "第8章 标题8",
    ]
    assert chapters[0].url == "https://www.alicesw.cc/book/4797/383844.html"
    assert len(fake.calls) == 3  # 书页 + 两页目录


def test_toc_ignores_read_button_link_and_dedupes(nr, clean_settings, monkeypatch):
    """目录页的“開始閱讀”链接和章节项重复：只算章节列表里的条目，不重复。"""
    src = AliceswSource()
    same = _index_html(page=1, total_pages=1,
                       items=[(383844, "第1章 开端"), (383845, "第2章 继续")])
    pages = {
        "https://www.alicesw.cc/book/4797.html": _book_html(),
        "https://www.alicesw.cc/index/4797/?page=1": same,
    }
    monkeypatch.setattr(al_mod, "http_get", _FakeHTTP(lambda url: pages[url]))
    _meta, chapters = src.toc("https://www.alicesw.cc/book/4797.html")
    assert [c.url.split("/")[-1] for c in chapters] == ["383844.html", "383845.html"]


def test_toc_skips_locked_chapters_without_false_incomplete(nr, clean_settings, monkeypatch):
    """站点把部分章节标成 aria-disabled（没有链接，抓不到正文）：跳过它们，
    但按“可读章数”计，不让目录自检误报不完整（否则目录缓存会被拒写）。"""
    src = AliceswSource()
    locked = (
        '<a aria-disabled="true" title="章節暫不可讀">'
        '<span class="chapter-title" title="第2章 暂不可读">第2章 暂不可读</span>'
        '<time>2026-12-04 10:48</time></a>')
    grid = (
        '<div class="chapter-grid">'
        '<a href="/book/4797/383844.html">'
        '<span class="chapter-title" title="第1章 开端">第1章 开端</span></a>'
        '%s'
        '<a href="/book/4797/383846.html">'
        '<span class="chapter-title" title="第3章 继续">第3章 继续</span></a>'
        '</div><nav class="pagination"><span>1 / 1</span></nav>' % locked)
    pages = {
        "https://www.alicesw.cc/book/4797.html": _book_html(expected=3),
        "https://www.alicesw.cc/index/4797/?page=1": grid,
    }
    monkeypatch.setattr(al_mod, "http_get", _FakeHTTP(lambda url: pages[url]))
    meta, chapters = src.toc("https://www.alicesw.cc/book/4797.html")
    assert [c.title for c in chapters] == ["第1章 开端", "第3章 继续"]
    assert meta.total_chapters == 2  # 3 章里 1 章不可读，按可读章数计
    report = nr.apply_toc_check(meta, chapters)
    assert report["incomplete"] is False


def test_toc_rebases_old_mirror_to_current_home(nr, clean_settings, monkeypatch):
    """镜像切换后旧地址（ailisi.org）仍可解析：抓取时改写到当前主域名。"""
    src = AliceswSource()
    pages = {
        "https://www.alicesw.cc/book/4797.html": _book_html(),
        "https://www.alicesw.cc/index/4797/?page=1": _index_html(page=1, total_pages=1),
    }
    fake = _FakeHTTP(lambda url: pages[url])
    monkeypatch.setattr(al_mod, "http_get", fake)
    _meta, chapters = src.toc("https://www.ailisi.org/book/4797.html")
    assert chapters and chapters[0].url.startswith("https://www.alicesw.cc/")
    assert all("ailisi.org" not in u for u, _k in fake.calls)


# ---------------- 正文 ----------------

def test_chapter_text_joins_continuation_pages(nr, clean_settings, monkeypatch):
    src = AliceswSource()
    pages = {
        "https://www.alicesw.cc/book/4797/383844.html": _chapter_html(
            "第一页正文内容", next_href="/book/4797/383844_2.html"),
        "https://www.alicesw.cc/book/4797/383844_2.html": _chapter_html(
            "第二页正文内容", next_href="/book/4797/383845.html"),
    }
    fake = _FakeHTTP(lambda url: pages[url])
    monkeypatch.setattr(al_mod, "http_get", fake)
    text = src.chapter_text("https://www.alicesw.cc/book/4797/383844.html")
    assert "第一页正文内容" in text and "第二页正文内容" in text
    assert len(fake.calls) == 2  # 下一页是下一章（383845）就停，不抓下一章


def test_chapter_text_rebases_mirror_domain(nr, clean_settings, monkeypatch):
    src = AliceswSource()
    pages = {
        "https://www.alicesw.cc/book/4797/383844.html": _chapter_html(
            "镜像上的正文"),
    }
    fake = _FakeHTTP(lambda url: pages[url])
    monkeypatch.setattr(al_mod, "http_get", fake)
    text = src.chapter_text("https://www.ailisi.org/book/4797/383844.html")
    assert "镜像上的正文" in text
    assert fake.calls[0][0].startswith("https://www.alicesw.cc/")


def test_chapter_text_raises_when_structure_missing(nr, clean_settings, monkeypatch):
    src = AliceswSource()
    monkeypatch.setattr(
        al_mod, "http_get",
        _FakeHTTP(lambda url: _chapter_html("", with_content=False)))
    with pytest.raises(al_mod.SourceError) as ei:
        src.chapter_text("https://www.alicesw.cc/book/4797/383844.html")
    assert "结构" in str(ei.value)


# ---------------- 注册与配置 ----------------

def test_alicesw_registered_with_mirror(nr, clean_settings):
    src = nr.BOOK_SOURCES.get("alicesw")
    assert src is not None and isinstance(src, AliceswSource)
    cfg = nr.load_source_config()
    homes = cfg["alicesw"]["homes"]
    assert homes[0] == "https://www.alicesw.cc"
    assert "https://www.ailisi.org" in homes
    assert src.key == "alicesw" and src.supports_paging is True
    assert src.concurrency <= 2 and src.request_interval >= 0.4

    saved = dict(vars(src))
    try:
        nr.apply_source_config(cfg)
        assert src.home == "https://www.alicesw.cc"
        assert "https://www.ailisi.org" in (src.mirror_homes or ())
        assert nr.source_key_for_url("https://www.alicesw.cc/book/1.html") == "alicesw"
        assert nr.source_key_for_url("https://www.ailisi.org/book/1.html") == "alicesw"
    finally:
        for attr in ("home", "mirror_homes", "referer", "enabled", "name"):
            if attr in saved:
                setattr(src, attr, saved[attr])
            else:
                try:
                    delattr(src, attr)
                except AttributeError:
                    pass
