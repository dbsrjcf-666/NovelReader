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


@pytest.fixture()
def source(nr, monkeypatch):
    src = BanshanrenSource()
    src._base = "https://www.banshanren1.com/"
    src._base_time = time.time() + 100000  # 不触发站点探测
    return src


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
