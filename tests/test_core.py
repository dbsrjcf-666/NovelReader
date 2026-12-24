import os

import pytest


def test_safe_filename_strips_illegal_chars(nr):
    assert nr.safe_filename('a/b\\c:d*e?f"g<h>i|j') == "abcdefghij"
    assert nr.safe_filename("  我的 书名\t\n ") == "我的 书名"


def test_safe_filename_edge_cases(nr):
    assert nr.safe_filename("") == "未命名"
    assert nr.safe_filename("...") == "未命名"
    assert nr.safe_filename("书名. ") == "书名"
    assert nr.safe_filename("CON") == "_CON"
    assert nr.safe_filename("con.txt") == "_con.txt"
    assert len(nr.safe_filename("长" * 300)) == 120


def test_detect_encoding_from_meta(nr):
    assert nr._detect_encoding(b'<meta charset="gbk">') == "gb18030"
    assert nr._detect_encoding(b'<meta charset="GB2312">') == "gb18030"
    assert nr._detect_encoding(b'<meta charset="UTF-8">') == "utf-8"
    # 不认识的 charset 回退默认值，而不是抛 LookupError
    assert nr._detect_encoding(b'<meta charset="x-user-defined">') == "utf-8"
    assert nr._detect_encoding(b"no charset here") == "utf-8"


def test_parse_version(nr):
    assert nr.parse_version("v1.2.3") == (1, 2, 3)
    assert nr.parse_version("1.10.0-beta.1") == (1, 10, 0, 1)
    assert nr.parse_version("") == ()
    assert nr.parse_version("abc") == ()
    assert nr.parse_version("v1.10.0") > nr.parse_version("v1.9.9")


def test_book_segments_and_chapter_index(nr, tmp_path):
    book_file = tmp_path / "测试小说.txt"
    chapters = ["第一章 开始\n" + "内容内容。" * 200 + "\n",
                "第二章 继续\n" + "更多内容。" * 200 + "\n"]
    book_file.write_text("".join(chapters), encoding="utf-8")

    book = nr.Book(str(book_file), encoding="utf-8")
    assert [c[0] for c in book.chapters] == ["第一章 开始", "第二章 继续"]
    assert book.chapter_index(0) == 0
    assert book.chapter_index(book.chapters[1][1]) == 1

    # 分段必须无缝覆盖全文，且每段不超过上限
    assert book.segments[0][0] == 0
    assert book.segments[-1][1] == len(book.text)
    for (start, end), nxt in zip(book.segments, book.segments[1:]):
        assert end == nxt[0]
        assert 0 < end - start <= book.SEGMENT_MAX_CHARS
    assert book.segment_index(0) == 0
    assert book.segment_index(len(book.text) - 1) == len(book.segments) - 1


def test_book_long_single_chapter_gets_split(nr, tmp_path):
    book_file = tmp_path / "长章节.txt"
    book_file.write_text(("第一段内容。\n" * 6000), encoding="utf-8")
    book = nr.Book(str(book_file), encoding="utf-8")
    assert len(book.chapters) == 1  # 没有章节标题 → 正文单章
    assert len(book.segments) > 1
    for start, end in book.segments:
        assert end - start <= book.SEGMENT_MAX_CHARS


def test_book_gbk_file_decoded(nr, tmp_path):
    book_file = tmp_path / "gbk小说.txt"
    book_file.write_bytes("第一章 测试\n中文内容。\n".encode("gb18030"))
    book = nr.Book(str(book_file))
    assert "中文内容" in book.text
    assert book.chapters[0][0] == "第一章 测试"


def test_empty_book_raises(nr, tmp_path):
    book_file = tmp_path / "空.txt"
    book_file.write_text("   \n", encoding="utf-8")
    with pytest.raises(ValueError):
        nr.Book(str(book_file), encoding="utf-8")


def test_default_shelf_dir_is_under_documents(nr):
    folder = nr.default_shelf_dir()
    assert folder.endswith("NovelReader")
    assert os.path.dirname(folder)
