"""肉书屋 / 云云小说网 / 新御宅屋 三个新书源的解析测试（合成 HTML，不联网）。"""
import pytest

import novelreader.sources.roushuwu as rou_mod
import novelreader.sources.xyuzhaiwu as xyz_mod
import novelreader.sources.yunyunxs as yun_mod


def _getter(docs):
    """按 URL 返回预置 HTML；没预置的地址直接报错（避免偷偷连真站点）。"""
    def _get(url, *a, **k):
        if url not in docs:
            raise AssertionError("测试没预置这个地址：%s" % url)
        return docs[url]
    return _get


def _no_mirror(src):
    src.mirror_homes = ()
    return src


# ---------------- 肉书屋（roushuwu） ----------------

def _rou_search_html():
    return (
        '<div class="sort_box_list">'
        '<div class="newbook_list">'
        '<div class="newbook_pic"><a href="/book/62784/">'
        '<img alt="斗破苍穹之万界商城" /></a></div>'
        '<div class="newbook_novel">'
        '<div class="newbook_title"><a href="/book/62784/">斗破苍穹之万界商城</a></div>'
        '<div class="newbook_intor"> 新书已发布，求收藏！ </div>'
        '<div class="newbook_author"><a href="/author/梦回夕照">梦回夕照</a></div>'
        '<div class="wanben_serial_novelsort"><span class="s1">连载中</span></div>'
        '<div class="clear"></div></div></div></div>'
        '<div class="sort_box_list">'
        '<div class="newbook_list">'
        '<div class="newbook_pic"><a href="/book/45047/"><img alt="斗破苍穹之大世界" /></a></div>'
        '<div class="newbook_novel">'
        '<div class="newbook_title"><a href="/book/45047/">斗破苍穹之大世界</a></div>'
        '<div class="newbook_intor">中州之战</div>'
        '<div class="newbook_author"><a href="/author/醉百川">醉百川</a></div>'
        '<div class="wanben_serial_novelsort"><span class="s1">连载中</span></div>'
        '<div class="clear"></div></div></div></div>'
    )


def _rou_book_html():
    chapters = "".join(
        '<li><a href=\'/book/1/%d.html\'>第%d节</a></li>' % (i, i) for i in range(1, 21))
    options = ('<option value="/book/1_1/#chapterlist" selected>1 - 20章</option>'
               '<option value="/book/1_2/#chapterlist">21 - 40章</option>')
    newest = "<li><a href='/book/1/668.html'>第165节</a></li>"
    return (
        '<div class="catalog_novelinfo">'
        '<div class="catalog_info_right"><h3>穿到六十年代做鳏夫</h3>'
        '<div class="sort_finish_serial"><span class="s1">历史穿越</span>'
        '<span class="s2">连载中</span></div>'
        '<div class="catalog_author">作者：<a href="/author/x">果木</a></div>'
        '<div class="catalog_updatetime">更新：<span>2022-10-03 21:59:05</span></div>'
        '</div></div>'
        '<div class="catalog_intor">本书简介： 女穿男种田文 </div>'
        '<div class="catalog_list"><a name="chapterlist"></a>'
        '<div class="list_title"><h3>最新章节</h3></div><ul>%s</ul></div>'
        '<div class="catalog_list"><a name="chapterlist"></a>'
        '<div class="list_title"><h3>章节列表</h3></div><ul>%s</ul></div>'
        '<div class="listpage"><select name="pageselect">%s</select></div>'
    ) % (newest, chapters, options)


def _rou_book_page2_html():
    chapters = "".join(
        '<li><a href=\'/book/1/%d.html\'>第%d节</a></li>' % (i, i) for i in range(21, 41))
    return ('<div class="catalog_list"><div class="list_title"><h3>章节列表</h3></div>'
            '<ul>%s</ul></div>' % chapters)


def test_roushuwu_search_parses_hits(nr, monkeypatch):
    src = _no_mirror(nr.BOOK_SOURCES["roushuwu"])
    monkeypatch.setattr(rou_mod, "http_post_text", lambda *a, **k: _rou_search_html())
    page = src.search("斗破苍穹", 1)
    assert [h.title for h in page.hits] == ["斗破苍穹之万界商城", "斗破苍穹之大世界"]
    assert page.hits[0].author == "梦回夕照"
    assert page.hits[0].url == "https://m.roushuwu.com/book/62784/"
    assert page.hits[0].status == "连载中"
    assert "求收藏" in page.hits[0].extra["intro"]


def test_roushuwu_toc_reads_all_pages_and_skips_latest_block(nr, monkeypatch):
    src = _no_mirror(nr.BOOK_SOURCES["roushuwu"])
    docs = {
        "https://m.roushuwu.com/book/1/": _rou_book_html(),
        "https://m.roushuwu.com/book/1_2/": _rou_book_page2_html(),
    }
    monkeypatch.setattr(rou_mod, "http_get", _getter(docs))
    meta, chapters = src.toc("https://m.roushuwu.com/book/1/")
    assert meta.title == "穿到六十年代做鳏夫"
    assert meta.author == "果木"
    assert meta.status == "连载中"
    assert meta.intro == "女穿男种田文"
    assert len(chapters) == 40
    assert chapters[0].title == "第1节"
    assert chapters[-1].url == "https://m.roushuwu.com/book/1/40.html"
    assert all("668" not in ch.url for ch in chapters)  # “最新章节”那一块不能被当目录


def test_roushuwu_chapter_text_strips_site_noise(nr, monkeypatch):
    html = ('<div class="chapter_content">&nbsp;&nbsp;本书由 某某 整理 小说下载尽在<br/>'
            '&nbsp;&nbsp;正文第一段。<br/>&nbsp;&nbsp;正文第二段。<br/></div>')
    monkeypatch.setattr(rou_mod, "http_get", lambda *a, **k: html)
    text = _no_mirror(nr.BOOK_SOURCES["roushuwu"]).chapter_text(
        "https://m.roushuwu.com/book/1/1.html")
    assert text == "正文第一段。\n正文第二段。"


# ---------------- 云云小说网（yunyunxs） ----------------

def _yun_search_html():
    return (
        '<div id="newscontent"><div class="l"><h2>搜索“总裁”找到的小说</h2><ul>'
        '<li><span class="s2"><a href="/works/152526/">离婚当天，总裁携亿万资产上门求和</a></span>'
        '<span class="s3"><a href="/infos/152526/26250357.html">第24章 陆总口味挺别致</a></span>'
        '<span class="s4">苏小浮</span><span class="s5">07-21</span></li>'
        '<li><span class="s2"><a href="/works/152477/">美女总裁的古武保镖老公</a></span>'
        '<span class="s3"><a href="/infos/152477/26232522.html">第1章 猛龙过江</a></span>'
        '<span class="s4">声音画家</span><span class="s5">07-21</span></li>'
        '</ul></div></div>'
    )


def _yun_info_html():
    return (
        '<div id="info"><h1>斗破苍穹之财动乾坤</h1>'
        '<p>作者：<a href="/author/x" title="辛酸盐作品集">辛酸盐</a></p>'
        '<p class="visible-xs">归类：<a href="/class/5-1.html">网游小说</a></p>'
        '<p>状态：连载中</p><p>日期：2023-07-21 02:11</p>'
        '<p class="hidden-xs">最新章节：<a href="/infos/152359/26191692.html">第39章</a></p>'
        '</div>'
        '<div id="intro">小说简介： 我叫萧炎，很不巧穿越了。 </div>'
    )


def _yun_toc_html(cids):
    links = "".join(
        '<a href="/infos/152359/%d.html" title="第%d章 标题"><dd>第%d章</dd></a>' % (c, i, i)
        for i, c in enumerate(cids, start=1))
    return '<div id="list"><dl><dt>章节目录</dt>%s</dl></div>' % links


def test_yunyunxs_search_parses_hits(nr, monkeypatch):
    src = _no_mirror(nr.BOOK_SOURCES["yunyunxs"])
    monkeypatch.setattr(yun_mod, "http_post_text", lambda *a, **k: _yun_search_html())
    page = src.search("总裁", 1)
    assert [h.title for h in page.hits] == ["离婚当天，总裁携亿万资产上门求和",
                                            "美女总裁的古武保镖老公"]
    assert page.hits[0].author == "苏小浮"
    assert page.hits[0].latest == "第24章 陆总口味挺别致"
    assert page.hits[0].url == "http://www.yunyunxs.com/works/152526/"


def test_yunyunxs_toc_follows_pages(nr, monkeypatch):
    src = _no_mirror(nr.BOOK_SOURCES["yunyunxs"])
    page1 = ('<div id="list"><dl><dt>章节目录</dt>%s'
             '<div class="listpage"><a href="/infos/152359/p2.html">下一页</a></div>'
             '</dl></div>' % "".join(
                 '<a href="/infos/152359/%d.html" title="第%d章"><dd>x</dd></a>' % (i, i)
                 for i in range(1, 4)))
    page2 = ('<div id="list"><dl><dt>章节目录</dt>%s'
             '<div class="listpage"><a href="/infos/152359/p2.html">上一页</a></div>'
             '</dl></div>' % "".join(
                 '<a href="/infos/152359/%d.html" title="第%d章"><dd>x</dd></a>' % (i, i)
                 for i in range(4, 7)))
    docs = {
        "http://www.yunyunxs.com/works/152359/": _yun_info_html(),
        "http://www.yunyunxs.com/infos/152359/": page1,
        "http://www.yunyunxs.com/infos/152359/p2.html": page2,
    }
    monkeypatch.setattr(yun_mod, "http_get", _getter(docs))
    meta, chapters = src.toc("http://www.yunyunxs.com/works/152359/")
    assert meta.title == "斗破苍穹之财动乾坤"
    assert meta.author == "辛酸盐"
    assert meta.status == "连载中"
    assert meta.update == "2023-07-21 02:11"
    assert meta.intro == "我叫萧炎，很不巧穿越了。"
    assert len(chapters) == 6
    assert chapters[0].title == "第1章"
    assert chapters[3].url == "http://www.yunyunxs.com/infos/152359/4.html"


def test_yunyunxs_chapter_joins_continuation_pages(nr, monkeypatch):
    src = _no_mirror(nr.BOOK_SOURCES["yunyunxs"])
    docs = {
        "http://www.yunyunxs.com/infos/152359/10.html": (
            '<h1 class="bookname">第1章</h1>'
            '<a href="/infos/152359/10_2.html" rel="next" id="next_url">下一页</a>'
            '<div id="chaptercontent"><p>提示您：看后求收藏（云云小说网）。</p>'
            '<div id="booktxt">第一页正文</div></div>'),
        "http://www.yunyunxs.com/infos/152359/10_2.html": (
            '<a href="/infos/152359/11.html" rel="next" id="next_url">下一章</a>'
            '<div id="chaptercontent"><div id="booktxt">第二页正文</div></div>'),
    }
    monkeypatch.setattr(yun_mod, "http_get", _getter(docs))
    text = src.chapter_text("http://www.yunyunxs.com/infos/152359/10.html")
    assert text == "第一页正文\n\n第二页正文"  # 不跟着“下一章”跑偏


# ---------------- 新御宅屋（xyuzhaiwu） ----------------

def _xyz_search_html(count=2):
    blocks = "".join(
        '<div class="common-bookele">'
        '<a class="articlename" href="/novel/1643%d.html">协议结婚后总裁他想假戏真做%d</a>'
        '<p>作者：<strong>云落闲庭</strong></p>'
        '<p class="lastupdate">栏目：都市</p>'
        '<span class="abstract"><a href="/novel/1643%d.html"></a></span></div>' % (i, i, i)
        for i in range(count))
    return '<form><div>%s</div></form>' % blocks


def _xyz_book_html():
    return (
        '<nav class="yzwHead"><h2><a href="/">首页</a></h2>'
        '<ul class="h_nav_items"><li><a href="/wapsort/12_1.html">其他</a></li>'
        '<li>书名占位</li></ul></nav>'
        '<div id="novelMain"><div class="lb_fm"><table><tr>'
        '<td class="article_info_td"><div>作者：<h2>东辰天下</h2></div>'
        '<div>类别：<a href="/wapsort/12_1.html">其他</a></div>'
        '<div>更新时间：<time>2019-11-11</time></div></td>'
        '</tr></table></div>'
        '<div><h3>《斗破苍穹之绝霸天下》简介</h3>'
        '<div><pre> 三十年河东，三十年河西。 </pre></div></div>'
        '<div class="lb_mulu chapterList"><h3>《斗破苍穹之绝霸天下》章节&nbsp;'
        '<span>共22章节</span></h3>'
        '<ul><li><a href="/novel/76899/11870090.html" title="告别">1</a></li></ul></div>'
        '</div>'
    )


def _xyz_toc_html(cids):
    items = "".join(
        '<li><a href="/novel/76899/%d.html">第%d章</a></li>' % (c, i)
        for i, c in enumerate(cids, start=1))
    return ('<header class="Nav list"><a class="back" href="/novel/76899.html">返回</a></header>'
            '<div style="overflow: hidden;margin-bottom:10px;"><ul>%s</ul></div>' % items)


def test_xyuzhaiwu_search_caps_huge_result_sets(nr, monkeypatch):
    src = _no_mirror(nr.BOOK_SOURCES["xyuzhaiwu"])
    monkeypatch.setattr(xyz_mod, "http_post_text",
                        lambda *a, **k: _xyz_search_html(count=150))
    page = src.search("总裁", 1)
    assert len(page.hits) == src.SEARCH_MAX_HITS
    assert page.hits[0].title == "协议结婚后总裁他想假戏真做0"
    assert page.hits[0].author == "云落闲庭"
    assert page.hits[0].url == "https://mm.xyuzhaiwu.xyz/novel/16430.html"
    assert page.hits[0].status == "都市"


def test_xyuzhaiwu_toc_reads_meta_and_full_chapter_list(nr, monkeypatch):
    src = _no_mirror(nr.BOOK_SOURCES["xyuzhaiwu"])
    docs = {
        "https://mm.xyuzhaiwu.xyz/novel/76899.html": _xyz_book_html(),
        "https://mm.xyuzhaiwu.xyz/novel/list/76899/1.html":
            _xyz_toc_html([11870090, 11870091, 11870092]),
    }
    monkeypatch.setattr(xyz_mod, "http_get", _getter(docs))
    meta, chapters = src.toc("https://mm.xyuzhaiwu.xyz/novel/76899.html")
    assert meta.title == "斗破苍穹之绝霸天下"
    assert meta.author == "东辰天下"
    assert meta.update == "2019-11-11"
    assert meta.total_chapters == 22
    assert meta.intro == "三十年河东，三十年河西。"
    assert [ch.title for ch in chapters] == ["第1章", "第2章", "第3章"]
    assert chapters[0].url == "https://mm.xyuzhaiwu.xyz/novel/76899/11870090.html"


def test_xyuzhaiwu_chapter_text_and_no_cross_chapter_follow(nr, monkeypatch):
    src = _no_mirror(nr.BOOK_SOURCES["xyuzhaiwu"])
    docs = {
        "https://mm.xyuzhaiwu.xyz/novel/76899/11870090.html": (
            '<td class="next"><a id="pt_next" href="/novel/76899/11870091.html">下一章</a></td>'
            '<div id="nr"><div id="nr1" style="font-size:18px;">'
            '&nbsp;&nbsp;正文一<br/><br/>&nbsp;&nbsp;正文二</div></div>'),
    }
    monkeypatch.setattr(xyz_mod, "http_get", _getter(docs))
    text = src.chapter_text("https://mm.xyuzhaiwu.xyz/novel/76899/11870090.html")
    assert text == "正文一\n正文二"


def test_xyuzhaiwu_chapter_keeps_following_continuation_page(nr, monkeypatch):
    src = _no_mirror(nr.BOOK_SOURCES["xyuzhaiwu"])
    docs = {
        "https://mm.xyuzhaiwu.xyz/novel/76899/11870090.html": (
            '<a id="pt_next" href="/novel/76899/11870090_2.html">下一页</a>'
            '<div id="nr"><div id="nr1">第一页</div></div>'),
        "https://mm.xyuzhaiwu.xyz/novel/76899/11870090_2.html": (
            '<a id="pt_next" href="/novel/76899/11870091.html">下一章</a>'
            '<div id="nr"><div id="nr1">第二页</div></div>'),
    }
    monkeypatch.setattr(xyz_mod, "http_get", _getter(docs))
    text = src.chapter_text("https://mm.xyuzhaiwu.xyz/novel/76899/11870090.html")
    assert text == "第一页\n\n第二页"


def test_new_sources_are_registered_with_mirrors(nr):
    for key in ("roushuwu", "yunyunxs", "xyuzhaiwu"):
        assert key in nr.BOOK_SOURCES
        src = nr.BOOK_SOURCES[key]
        assert src.name.endswith("（内置）")
        assert src.home.startswith("http")
    assert len(nr.configured_source_homes("xyuzhaiwu")) >= 2


def test_empty_chapter_content_raises_source_error(nr, monkeypatch):
    src = _no_mirror(nr.BOOK_SOURCES["roushuwu"])
    monkeypatch.setattr(rou_mod, "http_get", lambda *a, **k: "<html><body>改版了</body></html>")
    with pytest.raises(nr.SourceError):
        src.chapter_text("https://m.roushuwu.com/book/1/1.html")
