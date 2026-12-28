"""Book：TXT / EPUB 解析、章节识别与渲染分段。"""

import bisect
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from .utils import read_text_file

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
TXT_CHAPTER_PATTERN = re.compile(
    r"^\s*(?:正文\s*)?"
    r"(?:第\s*[0-9０-９零一二三四五六七八九十百千万两]+\s*[章节回卷部篇集]"
    r"|(?:序章|楔子|引子|前言|后记|尾声|番外)(?=\s|[：:、.]|$)"
    r"|Chapter\s+\d+)"
    r"[^\n]{0,80}\s*$",
    re.IGNORECASE,
)


def find_txt_chapters(text):
    """按章节标题规则找出 [(标题, 起始位置), ...]（Book 解析和增量更新共用）。"""
    out = []
    pos = 0
    for line in (text or "").splitlines(keepends=True):
        stripped = line.strip()
        if stripped and len(stripped) < 92 and TXT_CHAPTER_PATTERN.match(stripped):
            out.append((stripped, pos))
        pos += len(line)
    return out


class _TextExtractor(HTMLParser):
    BLOCK = {
        "p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6",
        "li", "tr", "section", "article", "blockquote", "pre",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.title = ""
        self._in_title = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style"):
            if self._skip:
                self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
        else:
            self.parts.append(data)

    def get_text(self):
        text = "".join(self.parts)
        text = re.sub(r"[ \t\u00a0]+", " ", text)
        text = re.sub(r"\n\s*\n+", "\n\n", text)
        return text.strip()

class Book:
    def __init__(self, path, encoding=None):
        self.path = os.path.abspath(path)
        self.title = os.path.splitext(os.path.basename(path))[0]
        self.author = ""
        self.text = ""
        self.chapters = []
        ext = os.path.splitext(path)[1].lower()
        if ext == ".epub":
            self._load_epub(path)
        else:
            self._load_txt(path, encoding)
        if not self.text.strip():
            raise ValueError("文件中没有可显示的文本")
        if not self.chapters:
            self.chapters = [("正文", 0)]
        self.chapter_positions = [max(0, int(p)) for _, p in self.chapters]
        # 渲染分段：通常与章节一一对应；没有章节或单章过长时按字数切分，
        # 保证“分窗口渲染”不会把整本书一次性塞进 QTextDocument。
        self.segments = self._build_segments()
        self.segment_positions = [start for start, _end in self.segments]

    SEGMENT_MAX_CHARS = 30000

    def _build_segments(self):
        """返回 [(start, end), ...]，覆盖全文且每段不超过 SEGMENT_MAX_CHARS。"""
        text_len = len(self.text)
        max_chars = max(1000, int(self.SEGMENT_MAX_CHARS))
        segments = []
        for i, (_title, pos) in enumerate(self.chapters):
            start = max(0, min(int(pos), text_len))
            end = (self.chapters[i + 1][1] if i + 1 < len(self.chapters)
                   else text_len)
            end = max(start, min(int(end), text_len))
            while end - start > max_chars:
                # 优先在段末换行处切，读起来不会把一句话劈成两半
                cut = self.text.rfind("\n", start + max_chars // 2,
                                      start + max_chars)
                cut = cut + 1 if cut > start else start + max_chars
                segments.append((start, cut))
                start = cut
            if end > start:
                segments.append((start, end))
        if not segments:
            segments.append((0, max(1, text_len)))
        return segments

    def segment_index(self, pos):
        """按字符位置二分查找所在的渲染段。"""
        try:
            pos = int(pos)
        except (TypeError, ValueError):
            pos = 0
        idx = bisect.bisect_right(self.segment_positions, pos) - 1
        return max(0, min(idx, len(self.segments) - 1))

    def chapter_index(self, pos):
        """按字符位置二分查找当前章节，O(log n)。"""
        if not self.chapters:
            return 0
        try:
            pos = int(pos)
        except (TypeError, ValueError):
            pos = 0
        idx = bisect.bisect_right(self.chapter_positions, pos) - 1
        return max(0, min(idx, len(self.chapters) - 1))

    def _load_txt(self, path, encoding=None):
        text = read_text_file(path, encoding)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.text = text
        self.chapters.extend(find_txt_chapters(text))

    def _load_epub(self, path):
        with zipfile.ZipFile(path) as z:
            try:
                container = z.read("META-INF/container.xml").decode("utf-8", "replace")
            except KeyError:
                raise ValueError("不是有效的 EPUB 文件")
            m = re.search(r'full-path="([^"]+)"', container)
            if not m:
                raise ValueError("EPUB 缺少 OPF 路径")
            opf_path = m.group(1)
            base = os.path.dirname(opf_path)
            opf_data = z.read(opf_path).decode("utf-8", "replace")
            root = ET.fromstring(opf_data)

            OPF = "{http://www.idpf.org/2007/opf}"
            DC = "{http://purl.org/dc/elements/1.1/}"

            t = root.find(".//" + DC + "title")
            if t is not None and t.text:
                self.title = t.text.strip()
            a = root.find(".//" + DC + "creator")
            if a is not None and a.text:
                self.author = a.text.strip()

            manifest = {}
            for item in root.iter(OPF + "item"):
                manifest[item.get("id")] = item.get("href")

            spine_ids = []
            for itemref in root.iter(OPF + "itemref"):
                spine_ids.append(itemref.get("idref"))

            parts = []
            offset = 0
            for sid in spine_ids:
                href = manifest.get(sid)
                if not href:
                    continue
                href = urllib.parse.unquote(href)
                full = os.path.normpath(os.path.join(base, href)).replace("\\", "/")
                try:
                    raw = z.read(full).decode("utf-8", "replace")
                except KeyError:
                    continue
                ex = _TextExtractor()
                ex.feed(raw)
                ex.close()
                chapter_title = ex.title.strip()
                chapter_text = ex.get_text()
                chapter_text = chapter_text.replace("\r\n", "\n").replace("\r", "\n")
                if not chapter_text.strip():
                    continue
                if not chapter_title:
                    first_line = chapter_text.strip().splitlines()[0][:40]
                    chapter_title = first_line if first_line else "第 %d 节" % (len(parts) + 1)
                if parts:
                    parts.append("\n\n")
                    offset += 2
                self.chapters.append((chapter_title, offset))
                parts.append(chapter_text)
                offset += len(chapter_text)
            self.text = "".join(parts)
