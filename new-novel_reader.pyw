#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
无边框桌面小说阅读器（含纯净模式、书架、快捷键说明）
依赖: pip install PySide6
可选: pip install keyboard
运行: python novel_reader.pyw [book.txt|book.epub]

本版本修复：
  - 书架拖拽：MIME 格式识别来源 + setDropAction(MoveAction)，杜绝禁止图标
  - 书架拖拽：显示蓝色插入指示线 + 三角箭头
  - 书架进度：用字符位置比例替代滚动条比例，显示到 0.1%
  - 书架进度：只要打开过就显示（包括 0.0%）
  - 进度键值路径 normpath(abspath(...)) 规范化
  - goto_pos 越界保护
  - 纯净模式下修改设置不再跳出纯黑配色，也不再丢设置
  - update_status / build_toc 顶部行位置用视口坐标，margin 大时也准确
"""

import sys
import os
import re
import json
import zipfile
import urllib.parse
from html.parser import HTMLParser
import xml.etree.ElementTree as ET

from PySide6.QtCore import Qt, QTimer, QPoint, QRect, QSettings, QEvent, Signal, QSize, QMimeData
from PySide6.QtGui import (
    QFont, QTextCursor, QTextBlockFormat, QPalette, QColor,
    QKeySequence, QShortcut, QTextDocument, QGuiApplication,
    QIcon, QPixmap, QPainter, QPen, QCursor, QDrag
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QTextBrowser, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QToolButton, QLineEdit, QListWidget,
    QListWidgetItem, QDialog, QFrame, QSlider, QComboBox, QSpinBox,
    QDoubleSpinBox, QFormLayout, QFileDialog, QMessageBox,
    QStackedWidget, QScrollArea, QFontComboBox, QListView, QMenu, QAbstractItemView
)

try:
    import keyboard

    HAS_KEYBOARD = True
except ImportError:
    HAS_KEYBOARD = False

# 自定义 MIME 类型：用于识别书架内部拖拽
MIME_SHELF = "application/x-novel-shelf-item"

SETTINGS = QSettings("MinimalReader", "NovelReader")

THEMES = {
    "day": {
        "bg": "#fafafa", "fg": "#222222", "panel": "#ffffff",
        "bar": "#f5f5f5", "border": "#e0e0e0", "hover": "#e8e8e8",
        "scroll": "#c0c0c0", "accent": "#3b82f6",
        "fg_min": "#999999", "fg_max": "#000000",
    },
    "night": {
        "bg": "#1a1a1a", "fg": "#c8c8c8", "panel": "#242424",
        "bar": "#1f1f1f", "border": "#333333", "hover": "#333333",
        "scroll": "#555555", "accent": "#60a5fa",
        "fg_min": "#666666", "fg_max": "#ffffff",
    },
    "sepia": {
        "bg": "#f4ecd8", "fg": "#3a3226", "panel": "#f4ecd8",
        "bar": "#eee2c8", "border": "#d8c9a8", "hover": "#e4d5b8",
        "scroll": "#b8a888", "accent": "#a06a2c",
        "fg_min": "#8a7a60", "fg_max": "#1a150e",
    },
}

PURE_THEME = {
    "bg": "#000000", "fg": "#e0e0e0", "panel": "#000000",
    "bar": "#000000", "border": "#000000", "hover": "#1a1a1a",
    "scroll": "#555555", "accent": "#60a5fa",
    "fg_min": "#888888", "fg_max": "#ffffff",
}

DEFAULTS = {
    "font_family": "",
    "font_size": 18,
    "line_height": 1.7,
    "para_spacing": 8,
    "indent": 2,
    "margin": 56,
    "theme": "night",
    "text_brightness": 50,
}

MIN_W = 520
MIN_H = 150
DEFAULT_W = 900
DEFAULT_H = 700

WELCOME = """把 TXT 或 EPUB 拖进窗口，或按 Ctrl+O 打开。

点顶部“书架”可以浏览文件夹里的小说。
点顶部“快捷键”查看所有快捷键。

Ctrl+K        命令面板
Ctrl+F        搜索
Ctrl+B        添加书签
F11           全屏
Ctrl+Shift+H  全局隐藏 / 显示
Ctrl+Shift+J  全局切换纯净模式
Esc           关闭面板 / 退出全屏 / 退出纯净模式

鼠标移到窗口顶部或底部，会浮出控制栏。"""


def default_font_family():
    if sys.platform.startswith("win"):
        return "Microsoft YaHei"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Noto Sans CJK SC"


def safe_key(path):
    """将文件路径规范化为 QSettings 稳定可用的键。"""
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def parse_book_info(filename):
    base = os.path.splitext(filename)[0].strip()
    title = base
    author = ""

    m = re.search(r"《([^》]+)》", base)
    if m:
        title = m.group(1).strip()
        rest = base[m.end():]
    else:
        rest = base
        title = re.sub(r"[\s_\-]*(作者[:：].*|校[对验]版?全?本?|精校版?全?本?|完本|完结|\(.*?\)|（.*?）|【.*?】)", "", base,
                       flags=re.I).strip()

    a = re.search(r"(作者[:：]?\s*|by\s+)([^\s\(\（\）\)]+)", rest, re.I)
    if a:
        author = a.group(2).strip()
    else:
        a = re.search(r"(作者[:：]?\s*|by\s+)([^\s\(\（\）\)]+)", base, re.I)
        if a:
            author = a.group(2).strip()

    if not title:
        title = base

    return title, author


def blend_color(c1, c2, t):
    t = max(0.0, min(1.0, t))
    r = int(c1.red() + (c2.red() - c1.red()) * t)
    g = int(c1.green() + (c2.green() - c1.green()) * t)
    b = int(c1.blue() + (c2.blue() - c1.blue()) * t)
    return QColor(r, g, b)


def compute_fg(theme, brightness):
    base = QColor(theme["fg"])
    b = max(0, min(100, int(brightness)))
    if b == 50:
        return base
    if b < 50:
        t = (50 - b) / 50.0
        return blend_color(base, QColor(theme.get("fg_min", "#888888")), t)
    t = (b - 50) / 50.0
    return blend_color(base, QColor(theme.get("fg_max", "#ffffff")), t)


def load_cfg():
    cfg = dict(DEFAULTS)
    for k, default in DEFAULTS.items():
        v = SETTINGS.value("cfg/" + k, default)
        if k in ("font_size", "para_spacing", "indent", "margin", "text_brightness"):
            try:
                cfg[k] = int(v)
            except Exception:
                pass
        elif k == "line_height":
            try:
                cfg[k] = float(v)
            except Exception:
                pass
        else:
            cfg[k] = str(v)
    if cfg["theme"] not in THEMES:
        cfg["theme"] = "night"
    cfg["text_brightness"] = max(0, min(100, int(cfg.get("text_brightness", 50))))

    if not SETTINGS.value("migrated/night_default", False, type=bool):
        cfg["theme"] = "night"
        SETTINGS.setValue("cfg/theme", "night")
        SETTINGS.setValue("migrated/night_default", True)
    return cfg


def save_cfg(cfg):
    for k, v in cfg.items():
        SETTINGS.setValue("cfg/" + k, v)


def read_text_file(path):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "big5"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    with open(path, "rb") as f:
        return f.read().decode("utf-8", errors="replace")


def make_cover(title, w=90, h=126):
    hv = 0
    for ch in title:
        hv = (hv * 31 + ord(ch)) & 0xffffffff
    hue = hv % 360
    color = QColor.fromHsv(hue, 110, 170)
    pix = QPixmap(w, h)
    pix.fill(color)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor(255, 255, 255, 230))
    font = QFont()
    font.setPointSize(24)
    font.setBold(True)
    painter.setFont(font)

    clean_title = re.sub(r"[《》\[\]【】\(\)（）\s_\-]", "", title)
    first = clean_title[:1] or title[:1] or "书"

    painter.drawText(pix.rect(), Qt.AlignCenter, first)
    painter.end()
    return pix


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
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.title = os.path.splitext(os.path.basename(path))[0]
        self.author = ""
        self.text = ""
        self.chapters = []
        ext = os.path.splitext(path)[1].lower()
        if ext == ".epub":
            self._load_epub(path)
        else:
            self._load_txt(path)
        if not self.text.strip():
            raise ValueError("文件中没有可显示的文本")
        if not self.chapters:
            self.chapters = [("正文", 0)]

    def _load_txt(self, path):
        text = read_text_file(path)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.text = text
        pattern = re.compile(
            r"^\s*(第[0-9零一二三四五六七八九十百千万两]+[章节回卷部篇集]\s*[^\n]{0,40}"
            r"|Chapter\s+\d+[^\n]{0,40})\s*$",
            re.IGNORECASE,
        )
        pos = 0
        for line in text.splitlines(keepends=True):
            stripped = line.strip()
            if stripped and len(stripped) < 60 and pattern.match(stripped):
                self.chapters.append((stripped, pos))
            pos += len(line)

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


class ReaderView(QTextBrowser):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Reader")
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._current_theme = None
        self._scrollbar_visible = False
        self._line_px = 30
        self._is_camo = False

        self._align_timer = QTimer(self)
        self._align_timer.setSingleShot(True)
        self._align_timer.setInterval(150)
        self._align_timer.timeout.connect(self.align_to_top)

    def align_pos_to_top(self, pos):
        doc = self.document()
        safe_pos = min(max(0, int(pos)), max(0, doc.characterCount() - 1))
        cursor = QTextCursor(doc)
        cursor.setPosition(safe_pos)
        cursor.movePosition(QTextCursor.StartOfLine)
        rect = self.cursorRect(cursor)
        top_y = self.viewport().contentsRect().top()
        dy = rect.top() - top_y
        if abs(dy) > 1:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + dy)

    def align_to_top(self):
        top_left = QPoint(self.viewport().contentsRect().left() + 5,
                          self.viewport().contentsRect().top() + 5)
        cursor = self.cursorForPosition(top_left)
        cursor.movePosition(QTextCursor.StartOfLine)
        rect = self.cursorRect(cursor)
        top_y = self.viewport().contentsRect().top()
        dy = rect.top() - top_y
        if abs(dy) > 1:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + dy)

    def apply_style(self, cfg, theme):
        self._current_theme = theme
        family = cfg["font_family"] or default_font_family()
        font = QFont(family, cfg["font_size"])
        self.document().setDefaultFont(font)
        self.setFont(font)

        fm = self.fontMetrics()
        self._line_px = max(8, int(fm.lineSpacing() * float(cfg["line_height"])))

        pal = self.palette()
        pal.setColor(QPalette.Base, QColor(theme["bg"]))
        pal.setColor(QPalette.Text, QColor(theme["fg"]))
        self.setPalette(pal)
        self.viewport().setPalette(pal)
        self.setStyleSheet(
            "QTextBrowser#Reader { background: %s; color: %s; border: none; padding-right: 4px; }"
            % (theme["bg"], theme["fg"])
        )
        self._update_scrollbar_style()

        doc = self.document()
        doc.setDocumentMargin(cfg["margin"])
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        cursor.select(QTextCursor.Document)
        fmt = QTextBlockFormat()
        fmt.setLineHeight(float(cfg["line_height"]) * 100.0, 1)
        fmt.setTopMargin(cfg["para_spacing"])
        fmt.setBottomMargin(cfg["para_spacing"])
        fmt.setTextIndent(cfg["indent"] * cfg["font_size"])
        cursor.mergeBlockFormat(fmt)
        cursor.endEditBlock()

    def set_scrollbar_visible(self, visible):
        if self._scrollbar_visible == visible:
            return
        self._scrollbar_visible = visible
        self._update_scrollbar_style()

    def _update_scrollbar_style(self):
        if self._current_theme is None:
            return
        handle = self._current_theme["scroll"] if self._scrollbar_visible else "transparent"
        sb = self.verticalScrollBar()
        margin = 0 if self._is_camo else max(0, min(46, self.height() // 4))
        sb.setStyleSheet(
            f"QScrollBar:vertical {{ width: 14px; background: transparent; margin: {margin}px 0px {margin}px 0px; }}"
            f"QScrollBar::handle:vertical {{ background: {handle}; border-radius: 4px; margin-right: 6px; min-height: 20px; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
        )

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y()
        if delta == 0:
            return
        bar = self.verticalScrollBar()
        if bar.maximum() <= 0:
            return
        step = self._line_px
        if delta > 0:
            bar.setValue(max(bar.minimum(), bar.value() - step))
        else:
            bar.setValue(min(bar.maximum(), bar.value() + step))
        self._align_timer.start()
        event.accept()


class ResizeHandle(QWidget):
    EDGE_MAP = {
        "left": Qt.LeftEdge,
        "right": Qt.RightEdge,
        "top": Qt.TopEdge,
        "bottom": Qt.BottomEdge,
        "top-left": Qt.LeftEdge | Qt.TopEdge,
        "top-right": Qt.RightEdge | Qt.TopEdge,
        "bottom-left": Qt.LeftEdge | Qt.BottomEdge,
        "bottom-right": Qt.RightEdge | Qt.BottomEdge,
    }

    def __init__(self, parent, edges):
        super().__init__(parent)
        self.edges = edges
        self._start = None
        self._geo = None
        self._setup_cursor()
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setStyleSheet("background: transparent;")

    def _setup_cursor(self):
        e = self.edges
        if e in ("left", "right"):
            self.setCursor(Qt.SizeHorCursor)
        elif e in ("top", "bottom"):
            self.setCursor(Qt.SizeVerCursor)
        elif e in ("top-left", "bottom-right"):
            self.setCursor(Qt.SizeFDiagCursor)
        elif e in ("top-right", "bottom-left"):
            self.setCursor(Qt.SizeBDiagCursor)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        win = self.window()
        if win.isMaximized() or win.isFullScreen():
            return
        if hasattr(win, "is_camouflage") and win.is_camouflage():
            return
        wh = win.windowHandle()
        if wh is not None:
            try:
                if wh.startSystemResize(self.EDGE_MAP[self.edges]):
                    e.accept()
                    return
            except Exception:
                pass
        self._start = e.globalPosition().toPoint()
        self._geo = win.geometry()
        try:
            self.grabMouse()
        except Exception:
            pass
        e.accept()

    def mouseMoveEvent(self, e):
        if self._start is None:
            return
        if QWidget.mouseGrabber() is not self:
            try:
                self.grabMouse()
            except Exception:
                pass
        delta = e.globalPosition().toPoint() - self._start
        g = QRect(self._geo)
        minw, minh = MIN_W, MIN_H
        if "left" in self.edges:
            new_left = g.left() + delta.x()
            if g.right() - new_left >= minw:
                g.setLeft(new_left)
        if "right" in self.edges:
            new_right = g.right() + delta.x()
            if new_right - g.left() >= minw:
                g.setRight(new_right)
        if "top" in self.edges:
            new_top = g.top() + delta.y()
            if g.bottom() - new_top >= minh:
                g.setTop(new_top)
        if "bottom" in self.edges:
            new_bottom = g.bottom() + delta.y()
            if new_bottom - g.top() >= minh:
                g.setBottom(new_bottom)
        self.window().setGeometry(g)
        e.accept()

    def mouseReleaseEvent(self, e):
        if self._start is not None:
            try:
                self.releaseMouse()
            except Exception:
                pass
        self._start = None
        e.accept()


class OverlayBar(QFrame):
    COMPACT_THRESHOLD = 820

    def __init__(self, parent):
        super().__init__(parent)
        self.main = parent
        self.setObjectName("TopBar")
        self._pressed = False
        self._drag_offset = QPoint()

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 8, 0)
        lay.setSpacing(2)

        self.title_label = QLabel("未打开书籍")
        self.title_label.setObjectName("BarTitle")
        lay.addWidget(self.title_label)
        lay.addStretch(1)

        self.btn_toc = self._add_btn(lay, "目录", lambda: self.main.toggle_panel("toc"))
        self.btn_shelf = self._add_btn(lay, "书架", lambda: self.main.toggle_panel("shelf"))
        self.btn_search = self._add_btn(lay, "搜索", self.main.show_search)
        self.btn_add_bm = self._add_btn(lay, "+书签", self.main.add_bookmark)
        self.btn_bookmark = self._add_btn(lay, "书签", lambda: self.main.toggle_panel("bookmark"))
        self.btn_settings = self._add_btn(lay, "设置", lambda: self.main.toggle_panel("settings"))
        self.btn_shortcuts = self._add_btn(lay, "快捷键", self.main.show_shortcuts)

        self.more_menu = QMenu(self)
        self.more_menu.addAction("搜索", self.main.show_search)
        self.more_menu.addAction("添加书签", self.main.add_bookmark)
        self.more_menu.addAction("书签列表", lambda: self.main.toggle_panel("bookmark"))
        self.more_menu.addSeparator()
        self.more_menu.addAction("阅读设置", lambda: self.main.toggle_panel("settings"))
        self.more_menu.addAction("快捷键说明", self.main.show_shortcuts)

        self.btn_more = self._add_btn(lay, "更多", self._show_more)
        self.btn_more.setVisible(False)

        self.btn_min = self._add_btn(lay, "—", self.main.showMinimized)
        self.btn_max = self._add_btn(lay, "□", self.main.toggle_max)
        self.btn_close = self._add_btn(lay, "✕", self.main.close, "CloseBtn")

    def _add_btn(self, lay, text, slot, name=""):
        b = QToolButton()
        b.setText(text)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(slot)
        if name:
            b.setObjectName(name)
        lay.addWidget(b)
        return b

    def _show_more(self):
        btn = self.btn_more
        pos = btn.mapToGlobal(QPoint(0, btn.height()))
        self.more_menu.exec(pos)

    def adjust_for_width(self, width):
        compact = width < self.COMPACT_THRESHOLD
        for b in (self.btn_search, self.btn_add_bm, self.btn_bookmark,
                  self.btn_settings, self.btn_shortcuts):
            b.setVisible(not compact)
        self.btn_more.setVisible(compact)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._pressed = True
            self._drag_offset = e.globalPosition().toPoint() - self.main.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._pressed and not self.main.isMaximized():
            self.main.move(e.globalPosition().toPoint() - self._drag_offset)
            e.accept()

    def mouseReleaseEvent(self, e):
        self._pressed = False

    def mouseDoubleClickEvent(self, e):
        self.main.toggle_max()


class BottomBar(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.main = parent
        self.setObjectName("BottomBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 14, 0)
        lay.setSpacing(10)

        self.chapter_label = QLabel("")
        self.chapter_label.setMinimumWidth(120)
        lay.addWidget(self.chapter_label)

        self.progress_slider = QSlider(Qt.Horizontal)
        self.progress_slider.setRange(0, 1000)
        lay.addWidget(self.progress_slider, 1)

        self.progress_label = QLabel("0%")
        self.progress_label.setMinimumWidth(42)
        self.progress_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.progress_label)


class SettingsPage(QWidget):
    changed = Signal()
    window_size_changed = Signal(int, int)

    def __init__(self):
        super().__init__()
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.setSpacing(10)

        self.font_combo = QFontComboBox()
        self.font_combo.setMinimumWidth(140)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(10, 42)
        self.line_spin = QDoubleSpinBox()
        self.line_spin.setRange(1.0, 2.6)
        self.line_spin.setSingleStep(0.1)
        self.line_spin.setDecimals(1)
        self.para_spin = QSpinBox()
        self.para_spin.setRange(0, 40)
        self.indent_spin = QSpinBox()
        self.indent_spin.setRange(0, 4)
        self.margin_spin = QSpinBox()
        self.margin_spin.setRange(0, 180)
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("日间", "day")
        self.theme_combo.addItem("夜间", "night")
        self.theme_combo.addItem("护眼", "sepia")

        form.addRow("字体", self.font_combo)
        form.addRow("字号", self.size_spin)
        form.addRow("行距", self.line_spin)
        form.addRow("段距", self.para_spin)
        form.addRow("首行缩进（字）", self.indent_spin)
        form.addRow("页边距", self.margin_spin)
        form.addRow("主题", self.theme_combo)

        self.brightness_slider = QSlider(Qt.Horizontal)
        self.brightness_slider.setRange(0, 100)
        self.brightness_slider.setSingleStep(5)
        self.brightness_slider.setPageStep(10)
        self.brightness_label = QLabel("50%")
        self.brightness_label.setMinimumWidth(40)
        self.brightness_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.brightness_slider.valueChanged.connect(
            lambda v: self.brightness_label.setText("%d%%" % v))

        bright_row = QWidget()
        bright_lay = QHBoxLayout(bright_row)
        bright_lay.setContentsMargins(0, 0, 0, 0)
        bright_lay.setSpacing(6)
        bright_lay.addWidget(self.brightness_slider, 1)
        bright_lay.addWidget(self.brightness_label)
        form.addRow("字体亮度", bright_row)

        self.win_w_spin = QSpinBox()
        self.win_w_spin.setRange(MIN_W, 2560)
        self.win_w_spin.setSingleStep(10)
        self.win_w_spin.setSuffix(" px")
        self.win_h_spin = QSpinBox()
        self.win_h_spin.setRange(MIN_H, 1600)
        self.win_h_spin.setSingleStep(10)
        self.win_h_spin.setSuffix(" px")
        self.win_apply_btn = QPushButton("应用")
        self.win_apply_btn.clicked.connect(self._apply_window_size)

        win_row = QWidget()
        win_lay = QHBoxLayout(win_row)
        win_lay.setContentsMargins(0, 0, 0, 0)
        win_lay.setSpacing(4)
        win_lay.addWidget(self.win_w_spin, 1)
        win_lay.addWidget(QLabel("×"))
        win_lay.addWidget(self.win_h_spin, 1)
        win_lay.addWidget(self.win_apply_btn)
        form.addRow("窗口大小", win_row)

        lay.addLayout(form)

        self.reset_btn = QPushButton("恢复默认")
        self.reset_btn.clicked.connect(self.reset)
        lay.addWidget(self.reset_btn)
        lay.addStretch(1)

        self.font_combo.currentFontChanged.connect(self._on_change)
        self.size_spin.valueChanged.connect(self._on_change)
        self.line_spin.valueChanged.connect(self._on_change)
        self.para_spin.valueChanged.connect(self._on_change)
        self.indent_spin.valueChanged.connect(self._on_change)
        self.margin_spin.valueChanged.connect(self._on_change)
        self.theme_combo.currentIndexChanged.connect(self._on_change)
        self.brightness_slider.valueChanged.connect(self._on_change)

    def _apply_window_size(self):
        self.window_size_changed.emit(self.win_w_spin.value(), self.win_h_spin.value())

    def set_window_size(self, w, h):
        self.win_w_spin.blockSignals(True)
        self.win_h_spin.blockSignals(True)
        self.win_w_spin.setValue(max(MIN_W, min(2560, w)))
        self.win_h_spin.setValue(max(MIN_H, min(1600, h)))
        self.win_w_spin.blockSignals(False)
        self.win_h_spin.blockSignals(False)

    def _on_change(self, *args):
        if not self._loading:
            self.changed.emit()

    def values(self):
        return {
            "font_family": self.font_combo.currentFont().family(),
            "font_size": self.size_spin.value(),
            "line_height": round(self.line_spin.value(), 2),
            "para_spacing": self.para_spin.value(),
            "indent": self.indent_spin.value(),
            "margin": self.margin_spin.value(),
            "theme": self.theme_combo.currentData(),
            "text_brightness": self.brightness_slider.value(),
        }

    def set_values(self, cfg):
        self._loading = True
        self.font_combo.setCurrentFont(QFont(cfg.get("font_family") or default_font_family()))
        self.size_spin.setValue(int(cfg["font_size"]))
        self.line_spin.setValue(float(cfg["line_height"]))
        self.para_spin.setValue(int(cfg["para_spacing"]))
        self.indent_spin.setValue(int(cfg["indent"]))
        self.margin_spin.setValue(int(cfg["margin"]))
        idx = self.theme_combo.findData(cfg["theme"])
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)
        b = int(cfg.get("text_brightness", 50))
        b = max(0, min(100, b))
        self.brightness_slider.setValue(b)
        self.brightness_label.setText("%d%%" % b)
        self._loading = False

    def reset(self):
        self.set_values(DEFAULTS)
        self.changed.emit()


class ShelfListWidget(QListWidget):
    """书架列表：使用纯鼠标事件实现拖拽排序，完全绕开 Qt DnD 系统兼容性问题。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ShelfList")
        self.setViewMode(QListView.IconMode)
        self.setIconSize(QSize(72, 100))
        self.setGridSize(QSize(140, 170))
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setSpacing(4)
        self.setWordWrap(True)

        self.setSelectionMode(QAbstractItemView.SingleSelection)
        # 完全关闭 Qt 内建拖放，改用纯鼠标事件
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setDragEnabled(False)
        self.setAcceptDrops(False)
        self.setDropIndicatorShown(False)

        # 纯鼠标拖拽状态
        self._press_pos = None      # 按下时的鼠标位置（QPoint）
        self._source_row = -1       # 拖拽源行
        self._drag_active = False   # 是否已进入拖拽
        self._drop_row = -1         # 插入目标行（-1 = 不画指示线）

    # ---------- 鼠标事件 ----------
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
            item = self.itemAt(self._press_pos)
            self._source_row = self.row(item) if item is not None else -1
            self._drag_active = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        # 未按下左键 / 未记录起始位置 / 起点不在 item 上 → 交给父类（保留滚动等）
        if (not (event.buttons() & Qt.LeftButton)
                or self._press_pos is None
                or self._source_row < 0):
            super().mouseMoveEvent(event)
            return

        # 位移不够 → 当作普通点击/移动，不进入拖拽
        delta = (event.position().toPoint() - self._press_pos).manhattanLength()
        if not self._drag_active and delta < QApplication.startDragDistance():
            super().mouseMoveEvent(event)
            return

        self._drag_active = True
        self._drop_row = self._compute_drop_row(event.position().toPoint())
        self.viewport().setCursor(Qt.ClosedHandCursor)
        self.viewport().update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag_active:
            self._apply_move(self._source_row, self._drop_row)
            self._reset_drag_state()
            event.accept()
            return
        self._press_pos = None
        self._source_row = -1
        super().mouseReleaseEvent(event)

    def _reset_drag_state(self):
        self._press_pos = None
        self._source_row = -1
        self._drag_active = False
        self._drop_row = -1
        self.viewport().unsetCursor()
        self.viewport().update()

    def _apply_move(self, source_row, target_row):
        if source_row < 0 or target_row < 0:
            return
        count = self.count()
        if source_row >= count:
            return
        target_row = max(0, min(target_row, count))
        # 插入语义修正：源行在目标之前，删除源后目标索引 -1
        if source_row < target_row:
            target_row -= 1
        if source_row == target_row:
            return
        item = self.takeItem(source_row)
        if item is not None:
            self.insertItem(target_row, item)
            self.setCurrentRow(target_row)
            self._save_order()

    def _compute_drop_row(self, pos):
        count = self.count()
        if count == 0:
            return 0
        index = self.indexAt(pos)
        if index.isValid():
            target_row = index.row()
            rect = self.visualRect(index)
            # IconMode 横向网格：鼠标越过目标 item 水平中线就插到它后面
            if pos.x() > rect.center().x():
                target_row += 1
            return target_row
        # 空白区域：找最近 item，插到它后面
        best_row = count
        best_dist = float("inf")
        for i in range(count):
            r = self.visualRect(self.model().index(i, 0))
            if not r.isValid():
                continue
            c = r.center()
            d = (c.x() - pos.x()) ** 2 + (c.y() - pos.y()) ** 2
            if d < best_dist:
                best_dist = d
                best_row = i + 1
        return best_row

    # ---------- 绘制蓝色插入指示线 ----------
    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_row < 0:
            return
        count = self.count()
        if count == 0:
            return

        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#3b82f6"), 3)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)

        spacing = self.spacing()
        if self._drop_row < count:
            anchor_rect = self.visualRect(self.model().index(self._drop_row, 0))
            x = anchor_rect.left() - max(2, spacing // 2)
        else:
            anchor_rect = self.visualRect(self.model().index(count - 1, 0))
            x = anchor_rect.right() + max(2, spacing // 2)

        if anchor_rect.isValid():
            y1 = anchor_rect.top() + 4
            y2 = anchor_rect.bottom() - 4
            painter.drawLine(x, y1, x, y2)

            painter.setBrush(QColor("#3b82f6"))
            painter.setPen(Qt.NoPen)
            triangle = [
                QPoint(int(x), int(y1) - 4),
                QPoint(int(x - 5), int(y1) - 10),
                QPoint(int(x + 5), int(y1) - 10),
            ]
            painter.drawPolygon(triangle)
        painter.end()

    def _save_order(self):
        order = []
        for i in range(self.count()):
            order.append(self.item(i).data(Qt.UserRole))
        SETTINGS.setValue("shelf/order", json.dumps(order, ensure_ascii=False))


class ShelfPage(QWidget):
    folder_changed = Signal()
    rescan = Signal()
    open_book = Signal(str)

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.folder_label = QLabel("未设置文件夹")
        self.folder_label.setWordWrap(True)
        self.folder_label.setObjectName("ShelfFolder")
        lay.addWidget(self.folder_label)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.choose_btn = QPushButton("选择文件夹")
        self.rescan_btn = QPushButton("重新扫描")
        row.addWidget(self.choose_btn)
        row.addWidget(self.rescan_btn)
        lay.addLayout(row)

        self.count_label = QLabel("")
        self.count_label.setObjectName("ShelfCount")
        lay.addWidget(self.count_label)

        self.list = ShelfListWidget()
        lay.addWidget(self.list, 1)

        self.choose_btn.clicked.connect(self._choose_folder)
        self.rescan_btn.clicked.connect(self.rescan.emit)
        self.list.itemDoubleClicked.connect(self._on_double_click)

    def _choose_folder(self):
        current = SETTINGS.value("shelf/folder", "", type=str)
        folder = QFileDialog.getExistingDirectory(self, "选择书架文件夹", current)
        if folder:
            SETTINGS.setValue("shelf/folder", folder)
            self.folder_changed.emit()

    def _on_double_click(self, item):
        path = item.data(Qt.UserRole)
        if path:
            self.open_book.emit(path)


class ShortcutsDialog(QDialog):
    SHORTCUTS = [
        ("Ctrl+O", "打开文件"),
        ("Ctrl+K", "命令面板"),
        ("Ctrl+F", "搜索"),
        ("F3", "查找下一个"),
        ("Ctrl+B", "添加书签"),
        ("Ctrl+,", "阅读设置"),
        ("F11", "全屏切换"),
        ("Esc", "关面板 / 关搜索 / 退全屏 / 退出纯净模式"),
        ("Ctrl+Shift+H", "全局：隐藏 / 显示窗口"),
        ("Ctrl+Shift+J", "全局：切换纯净模式"),
    ]
    MOUSE = [
        ("鼠标移到窗口顶部 60px", "呼出工具栏"),
        ("鼠标移到窗口底部 70px", "呼出进度栏"),
        ("窗口边缘 / 四角拖拽", "自由缩放窗口"),
        ("窗口宽度小于 820", "工具栏自动折叠到“更多”"),
        ("拖入 TXT / EPUB 文件", "直接打开"),
        ("双击书架封面", "打开该书"),
        ("拖拽书架封面", "调整书籍顺序（蓝色指示线）"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ShortcutsDialog")
        self.setWindowTitle("快捷键")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setModal(True)
        self.setFixedSize(560, 680)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("快捷键与鼠标操作")
        title.setObjectName("ShortcutTitle")
        head.addWidget(title)
        head.addStretch(1)
        close = QToolButton()
        close.setText("✕")
        close.clicked.connect(self.accept)
        head.addWidget(close)
        lay.addLayout(head)

        browser = QTextBrowser()
        browser.setOpenExternalLinks(False)
        browser.setFrameShape(QFrame.NoFrame)
        browser.setStyleSheet("QTextBrowser { background: transparent; border: none; }")
        browser.setHtml(self._build_html())
        lay.addWidget(browser, 1)

        if parent:
            pg = parent.geometry()
            self.move(pg.center().x() - self.width() // 2,
                      pg.center().y() - self.height() // 2)

    def _build_html(self):
        rows = []
        for k, v in self.SHORTCUTS:
            rows.append(
                "<tr>"
                "<td style='padding:6px 14px;color:#60a5fa;font-weight:bold;white-space:nowrap'>%s</td>"
                "<td style='padding:6px 14px'>%s</td>"
                "</tr>" % (k, v)
            )
        mouse_rows = []
        for k, v in self.MOUSE:
            mouse_rows.append(
                "<tr>"
                "<td style='padding:6px 14px;color:#60a5fa;font-weight:bold'>%s</td>"
                "<td style='padding:6px 14px'>%s</td>"
                "</tr>" % (k, v)
            )
        return (
                "<h3 style='margin:4px 0'>键盘</h3>"
                "<table style='border-collapse:collapse'>%s</table>"
                "<h3 style='margin:14px 0 4px 0'>鼠标 / 拖放</h3>"
                "<table style='border-collapse:collapse'>%s</table>"
                "<p style='margin-top:14px;color:#888'>"
                "全局快捷键需要安装 keyboard 库，Windows 上可能需要管理员权限。"
                "</p>"
                % ("".join(rows), "".join(mouse_rows))
        )


class SidePanel(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.main = parent
        self.setObjectName("SidePanel")
        self.current_name = ""
        self.setMinimumWidth(280)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 58, 12, 54)
        lay.setSpacing(8)

        head = QHBoxLayout()
        self.title = QLabel("目录")
        self.title.setObjectName("PanelTitle")
        head.addWidget(self.title)
        head.addStretch(1)
        close = QToolButton()
        close.setText("✕")
        close.clicked.connect(self.hide)
        head.addWidget(close)
        lay.addLayout(head)

        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)

        self.toc_list = QListWidget()
        self.toc_list.setTextElideMode(Qt.ElideRight)
        self.toc_list.setWordWrap(False)
        self.bookmark_list = QListWidget()
        self.bookmark_list.setTextElideMode(Qt.ElideRight)
        self.bookmark_list.setWordWrap(False)
        self.recent_list = QListWidget()
        self.recent_list.setTextElideMode(Qt.ElideRight)
        self.recent_list.setWordWrap(False)
        self.shelf_page = ShelfPage()

        bm_page = QWidget()
        bm_lay = QVBoxLayout(bm_page)
        bm_lay.setContentsMargins(0, 0, 0, 0)
        bm_lay.setSpacing(6)
        self.add_bm_btn = QPushButton("添加当前书签")
        bm_lay.addWidget(self.add_bm_btn)
        bm_lay.addWidget(self.bookmark_list, 1)
        self.del_bm_btn = QPushButton("删除选中书签")
        bm_lay.addWidget(self.del_bm_btn)

        self.settings_page = SettingsPage()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(self.settings_page)

        self.stack.addWidget(self.toc_list)
        self.stack.addWidget(bm_page)
        self.stack.addWidget(self.recent_list)
        self.stack.addWidget(scroll)
        self.stack.addWidget(self.shelf_page)

    def show_page(self, name):
        mapping = {"toc": 0, "bookmark": 1, "recent": 2, "settings": 3, "shelf": 4}
        titles = {"toc": "目录", "bookmark": "书签", "recent": "最近打开",
                  "settings": "阅读设置", "shelf": "书架"}
        self.stack.setCurrentIndex(mapping.get(name, 0))
        self.title.setText(titles.get(name, "目录"))
        self.current_name = name


class SearchBar(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.main = parent
        self.setObjectName("SearchBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 14, 0)
        lay.setSpacing(8)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("输入要查找的内容，回车查找下一个")
        lay.addWidget(self.edit, 1)
        self.prev_btn = QToolButton()
        self.prev_btn.setText("上一个")
        self.next_btn = QToolButton()
        self.next_btn.setText("下一个")
        self.close_btn = QToolButton()
        self.close_btn.setText("✕")
        lay.addWidget(self.prev_btn)
        lay.addWidget(self.next_btn)
        lay.addWidget(self.close_btn)
        self.edit.returnPressed.connect(self.main.search_next)
        self.prev_btn.clicked.connect(self.main.search_prev)
        self.next_btn.clicked.connect(self.main.search_next)
        self.close_btn.clicked.connect(self.hide)


class CommandPalette(QDialog):
    def __init__(self, parent, commands):
        super().__init__(parent)
        self.setObjectName("CommandPalette")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setModal(True)
        self.setFixedSize(560, 400)
        self.commands = commands

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("输入命令，回车执行…")
        lay.addWidget(self.edit)
        self.list = QListWidget()
        lay.addWidget(self.list)

        self.edit.textChanged.connect(self.filter)
        self.edit.returnPressed.connect(self.execute_current)
        self.list.itemDoubleClicked.connect(lambda _: self.execute_current())
        self.filter("")

        if parent:
            pg = parent.geometry()
            self.move(pg.center().x() - self.width() // 2, pg.top() + 120)
        QTimer.singleShot(0, self.edit.setFocus)

    def filter(self, text):
        text = text.strip().lower()
        self.list.clear()
        for name, _ in self.commands:
            if not text or text in name.lower():
                self.list.addItem(name)
        if self.list.count():
            self.list.setCurrentRow(0)

    def execute_current(self):
        item = self.list.currentItem()
        if not item:
            return
        name = item.text()
        for n, cb in self.commands:
            if n == name:
                self.accept()
                cb()
                return


class Toast(QLabel):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAlignment(Qt.AlignCenter)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, text, ms=1800):
        self.setText(text)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(ms)

    def reposition(self):
        p = self.parentWidget()
        if p:
            self.move((p.width() - self.width()) // 2, p.height() - 110)


QSS_TEMPLATE = """
* { font-family: "%(font)s"; }
QWidget { background: %(panel)s; color: %(fg)s; }
#TopBar { background: %(bar)s; border-bottom: 1px solid %(border)s; }
#BottomBar { background: %(bar)s; border-top: 1px solid %(border)s; }
#SearchBar { background: %(bar)s; border-bottom: 1px solid %(border)s; }
#SidePanel { background: %(panel)s; border-right: 1px solid %(border)s; }
QToolButton {
    border: none; padding: 5px 10px; border-radius: 5px;
    background: transparent; color: %(fg)s;
}
QToolButton:hover { background: %(hover)s; }
QToolButton#CloseBtn:hover { background: #e81123; color: white; }
QLabel#BarTitle { font-weight: 600; padding-left: 4px; }
QLabel#PanelTitle { font-weight: 600; font-size: 15px; }
QLabel#ShelfFolder { color: %(fg)s; font-size: 12px; }
QLabel#ShelfCount { color: %(fg)s; font-size: 12px; }
QLabel#ShortcutTitle { font-size: 16px; font-weight: 600; }
QListWidget { border: none; background: transparent; outline: none; }
QListWidget::item { padding: 8px 10px; border-radius: 5px; }
QListWidget::item:selected { background: %(accent)s; color: white; }
QListWidget::item:hover { background: %(hover)s; }
QListWidget#ShelfList { background: transparent; }
QListWidget#ShelfList::item {
    padding: 6px; border-radius: 6px; color: %(fg)s;
}
QListWidget#ShelfList::item:selected {
    background: %(accent)s; color: white;
}
QLineEdit {
    border: 1px solid %(border)s; border-radius: 6px;
    padding: 6px 10px; background: %(bg)s; color: %(fg)s;
}
QComboBox, QSpinBox, QDoubleSpinBox {
    border: 1px solid %(border)s; border-radius: 6px;
    padding: 4px 8px; background: %(bg)s; color: %(fg)s;
}
QPushButton {
    border: 1px solid %(border)s; border-radius: 6px;
    padding: 6px 12px; background: %(bar)s; color: %(fg)s;
}
QPushButton:hover { background: %(hover)s; }
QSlider::groove:horizontal { height: 4px; background: %(border)s; border-radius: 2px; }
QSlider::handle:horizontal {
    width: 12px; margin: -5px 0; border-radius: 6px; background: %(accent)s;
}
QScrollBar:vertical { width: 14px; background: transparent; margin: 0; }
QScrollBar::handle:vertical { background: %(scroll)s; border-radius: 4px; margin-right: 6px; min-height: 20px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { height: 0px; }
QMenu { background: %(panel)s; color: %(fg)s; border: 1px solid %(border)s; }
QMenu::item { padding: 6px 22px; }
QMenu::item:selected { background: %(accent)s; color: white; }
#Toast { background: rgba(0,0,0,0.78); color: white; border-radius: 8px; padding: 8px 16px; }
#CommandPalette { background: %(panel)s; border: 1px solid %(border)s; }
#ShortcutsDialog { background: %(panel)s; }
"""


def theme_qss(theme, cfg):
    d = dict(theme)
    d["font"] = cfg["font_family"] or default_font_family()
    return QSS_TEMPLATE % d


class MainWindow(QWidget):
    global_toggle_signal = Signal()
    global_camo_signal = Signal()

    TOP_HOT_PX = 60
    BOTTOM_HOT_PX = 70
    EDGE_PX = 8
    CORNER_PX = 10

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Microsoft Word - 文档1")
        self.setWindowFlags(
            Qt.Window
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.NoDropShadowWindowHint
        )
        self.setMinimumSize(MIN_W, MIN_H)
        self.setAcceptDrops(True)

        self.cfg = load_cfg()
        self.book = None
        self.bookmarks = []
        self._slider_drag = False
        self._shortcuts = []
        self._camouflage = False
        self._saved_title = "Microsoft Word - 文档1"
        self._drag_start = None
        self._hotkeys = []
        self._hotkey_error = ""
        self._active_theme = None

        self.reader = ReaderView(self)
        self.reader.setGeometry(0, 0, self.width(), self.height())
        self.reader.setPlainText(WELCOME)

        self.top_bar = OverlayBar(self)
        self.bottom_bar = BottomBar(self)
        self.search_bar = SearchBar(self)
        self.side_panel = SidePanel(self)
        self.toast = Toast(self)

        self.handles = []
        for edges in ("left", "right", "top", "bottom",
                      "top-left", "top-right", "bottom-left", "bottom-right"):
            self.handles.append(ResizeHandle(self, edges))

        self.scrollbar_timer = QTimer(self)
        self.scrollbar_timer.setSingleShot(True)
        self.scrollbar_timer.timeout.connect(self._hide_scrollbar)

        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(30000)
        self.progress_timer.timeout.connect(self.save_progress)
        self.progress_timer.start()

        self.geometry_timer = QTimer(self)
        self.geometry_timer.setSingleShot(True)
        self.geometry_timer.setInterval(400)
        self.geometry_timer.timeout.connect(self._save_geometry)

        self.toc_refresh_timer = QTimer(self)
        self.toc_refresh_timer.setSingleShot(True)
        self.toc_refresh_timer.setInterval(300)
        self.toc_refresh_timer.timeout.connect(self._refresh_toc_if_visible)

        self.hover_timer = QTimer(self)
        self.hover_timer.setInterval(80)
        self.hover_timer.timeout.connect(self._update_overlays)
        self.hover_timer.start()

        self._connect_signals()
        self.side_panel.settings_page.set_values(self.cfg)
        self._create_shortcuts()
        self.apply_theme(False)

        geo = SETTINGS.value("window/geometry")
        restored = False
        if geo:
            try:
                restored = self.restoreGeometry(geo)
            except Exception:
                restored = False
        if not restored:
            self.resize(DEFAULT_W, DEFAULT_H)
        if self.width() < MIN_W or self.height() < MIN_H:
            self.resize(max(MIN_W, self.width()), max(MIN_H, self.height()))
        if SETTINGS.value("window/maximized", False, type=bool):
            self.showMaximized()

        self.reader.viewport().installEventFilter(self)
        self.build_recent()

        self.top_bar.hide()
        self.bottom_bar.hide()
        self.side_panel.hide()
        self.search_bar.hide()

        self.build_shelf()
        folder = SETTINGS.value("shelf/folder", "", type=str)
        if folder and os.path.isdir(folder) and self.side_panel.shelf_page.list.count() > 0:
            self.show_panel("shelf")

        self.global_toggle_signal.connect(self.toggle_visibility)
        self.global_camo_signal.connect(self.toggle_camouflage)
        self.setup_global_hotkey()

        if not HAS_KEYBOARD:
            QTimer.singleShot(800, lambda: self.toast.show_message(
                "未安装 keyboard 库，全局快捷键不可用", 3000))

    def ensure_visible(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        geo = self.frameGeometry()
        if not avail.intersects(geo):
            self.move(
                avail.center().x() - self.width() // 2,
                avail.center().y() - self.height() // 2,
            )

    def _panel_width(self):
        return max(300, min(460, self.width() - 180))

    def _theme_with_brightness(self, base):
        theme = dict(base)
        fg = compute_fg(theme, self.cfg.get("text_brightness", 50))
        theme["fg"] = fg.name()
        return theme

    def _pure_theme(self):
        # 纯净模式跟随正常模式的主题（day / night / sepia），
        # 只是隐藏 UI 元素，不再强制纯黑。
        return self._theme_with_brightness(THEMES[self.cfg["theme"]])

    def _raise_handles(self):
        if self.isMaximized() or self.isFullScreen() or self.is_camouflage():
            return
        for h in self.handles:
            if h.isVisible():
                h.raise_()

    def _update_overlays(self):
        if (not self.isVisible()
                or self.isMinimized()
                or self.is_camouflage()):
            if self.top_bar.isVisible():
                self.top_bar.hide()
            if self.bottom_bar.isVisible():
                self.bottom_bar.hide()
            self._raise_handles()
            return

        pos = self.mapFromGlobal(QCursor.pos())
        inside = 0 <= pos.x() < self.width() and 0 <= pos.y() < self.height()
        if not inside:
            if self.top_bar.isVisible():
                self.top_bar.hide()
            if self.bottom_bar.isVisible():
                self.bottom_bar.hide()
            self._raise_handles()
            return

        in_top = pos.y() < self.TOP_HOT_PX or self.top_bar.underMouse()
        in_bottom = pos.y() > self.height() - self.BOTTOM_HOT_PX or self.bottom_bar.underMouse()

        if in_top:
            if not self.top_bar.isVisible():
                self.top_bar.show()
            self.top_bar.raise_()
        else:
            if self.top_bar.isVisible():
                self.top_bar.hide()

        if in_bottom:
            if not self.bottom_bar.isVisible():
                self.bottom_bar.show()
            self.bottom_bar.raise_()
        else:
            if self.bottom_bar.isVisible():
                self.bottom_bar.hide()

        self._raise_handles()

    def _connect_signals(self):
        self.reader.verticalScrollBar().valueChanged.connect(self.update_status)
        self.reader.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.bottom_bar.progress_slider.sliderPressed.connect(self._slider_pressed)
        self.bottom_bar.progress_slider.sliderReleased.connect(self._slider_released)
        self.bottom_bar.progress_slider.valueChanged.connect(self._slider_changed)

        self.side_panel.toc_list.itemClicked.connect(self.on_toc_clicked)
        self.side_panel.bookmark_list.itemClicked.connect(self.on_bookmark_clicked)
        self.side_panel.recent_list.itemClicked.connect(self.on_recent_clicked)
        self.side_panel.add_bm_btn.clicked.connect(self.add_bookmark)
        self.side_panel.del_bm_btn.clicked.connect(self.delete_bookmark)
        self.side_panel.settings_page.changed.connect(self.on_settings_changed)
        self.side_panel.settings_page.window_size_changed.connect(self._apply_window_size)

        sp = self.side_panel.shelf_page
        sp.folder_changed.connect(self.build_shelf)
        sp.rescan.connect(self.build_shelf)
        sp.open_book.connect(self.open_book)

    def _apply_window_size(self, w, h):
        w = max(MIN_W, min(2560, w))
        h = max(MIN_H, min(1600, h))
        if self.isMaximized():
            self.showNormal()
        if self.isFullScreen():
            self.showNormal()
        self.resize(w, h)
        self._save_geometry()

    def _create_shortcuts(self):
        def sc(key, slot, app=False):
            s = QShortcut(QKeySequence(key), self)
            if app:
                s.setContext(Qt.ApplicationShortcut)
            s.activated.connect(slot)
            self._shortcuts.append(s)
            return s

        sc("Ctrl+O", self.open_file_dialog)
        sc("Ctrl+K", self.show_command_palette)
        sc("Ctrl+F", self.show_search)
        sc("F3", self.search_next)
        sc("Ctrl+B", self.add_bookmark, app=True)
        sc("Ctrl+,", lambda: self.show_panel("settings"))
        sc("F11", self.toggle_fullscreen)
        sc("Esc", self.on_escape)

    # ---------- 书架 ----------
    def scan_shelf_folder(self, folder, max_files=500):
        files = []
        if not folder or not os.path.isdir(folder):
            return files
        base_depth = folder.rstrip(os.sep).count(os.sep)
        try:
            for root, dirs, names in os.walk(folder):
                depth = root.count(os.sep) - base_depth
                if depth >= 3:
                    dirs[:] = []
                    continue
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for name in names:
                    if name.lower().endswith((".txt", ".epub")):
                        files.append(os.path.join(root, name))
                        if len(files) >= max_files:
                            break
                if len(files) >= max_files:
                    break
        except Exception:
            pass
        files.sort(key=lambda p: os.path.basename(p).lower())
        return files

    def build_shelf(self):
        sp = self.side_panel.shelf_page
        folder = SETTINGS.value("shelf/folder", "", type=str)
        if folder:
            sp.folder_label.setText("文件夹：%s" % folder)
        else:
            sp.folder_label.setText("未设置文件夹")
        sp.list.clear()
        files = self.scan_shelf_folder(folder)

        saved_order = []
        try:
            saved_order = json.loads(SETTINGS.value("shelf/order", "[]"))
        except Exception:
            pass

        file_set = set(files)
        ordered_files = []
        for p in saved_order:
            if p in file_set:
                ordered_files.append(p)
                file_set.remove(p)
        remaining = sorted(list(file_set), key=lambda p: os.path.basename(p).lower())
        ordered_files.extend(remaining)

        for path in ordered_files:
            filename = os.path.basename(path)
            title, author = parse_book_info(filename)

            # 进度键统一规范化，避免路径差异导致读取失败
            key = safe_key(path)
            has_progress = SETTINGS.contains("progress/" + key)
            try:
                ratio = float(SETTINGS.value("progress/" + key, 0.0))
            except Exception:
                ratio = 0.0

            lines = [title]
            if author:
                lines.append(author)

            if has_progress:
                pct = max(0.0, min(100.0, ratio * 100.0))
                if pct >= 99.95:
                    lines.append("已读完")
                elif pct < 0.05:
                    lines.append("已读 0.0%")
                else:
                    lines.append("已读 %.1f%%" % pct)

            label = "\n".join(lines)

            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, path)
            item.setToolTip(path)
            item.setIcon(QIcon(make_cover(title, 72, 100)))
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            sp.list.addItem(item)
        sp.count_label.setText("共 %d 本" % len(files))
        if folder and not files:
            sp.count_label.setText("没有找到 TXT / EPUB 文件")

    # ---------- 滚动条自动隐藏 ----------
    def _on_scroll(self):
        if self.is_camouflage():
            return
        self.reader.set_scrollbar_visible(True)
        self.scrollbar_timer.start(1200)

    def _hide_scrollbar(self):
        self.reader.set_scrollbar_visible(False)

    # ---------- 全局快捷键 ----------
    def setup_global_hotkey(self):
        if HAS_KEYBOARD:
            for hk in self._hotkeys:
                try:
                    keyboard.remove_hotkey(hk)
                except Exception:
                    pass
        self._hotkeys.clear()
        self._hotkey_error = ""

        if not HAS_KEYBOARD:
            self._hotkey_error = "未安装 keyboard 库"
            return

        try:
            self._hotkeys.append(
                keyboard.add_hotkey("ctrl+shift+h", self._global_toggle_visibility)
            )
            self._hotkeys.append(
                keyboard.add_hotkey("ctrl+shift+j", self._global_toggle_camo)
            )
        except Exception as e:
            self._hotkey_error = str(e)
            self.toast.show_message(
                "全局快捷键注册失败，请尝试管理员权限运行", 4000)

    def show_hotkey_status(self):
        lines = []
        lines.append("keyboard 库：%s" % ("已安装" if HAS_KEYBOARD else "未安装"))
        lines.append("已注册热键：%d 个" % len(self._hotkeys))
        if self._hotkey_error:
            lines.append("最近错误：%s" % self._hotkey_error)
        lines.append("")
        lines.append("如果热键无效，请检查：")
        lines.append("1. 终端是否以管理员身份运行")
        lines.append("2. 输入法是否切换到英文")
        lines.append("3. 杀毒软件是否拦截键盘钩子")
        lines.append("4. 是否有其他软件占用 Ctrl+Shift+H / J")
        lines.append("5. 用 python -c \"import keyboard; print('ok')\" 确认库存在")
        QMessageBox.information(self, "全局快捷键状态", "\n".join(lines))

    def _global_toggle_visibility(self):
        self.global_toggle_signal.emit()

    def _global_toggle_camo(self):
        self.global_camo_signal.emit()

    def toggle_visibility(self):
        if self.isVisible():
            self.save_progress()
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()

    def show_shortcuts(self):
        ShortcutsDialog(self).exec()

    # ---------- 纯净模式 ----------
    def toggle_camouflage(self):
        self._camouflage = not self._camouflage
        if self._camouflage:
            self._enter_camouflage()
        else:
            self._exit_camouflage()

    def _enter_camouflage(self):
        self._saved_title = self.windowTitle()
        self.reader._is_camo = True

        # 纯净模式保留滚动条宽度（不改变策略），只让 handle 透明，
        # 这样正文宽度不变，避免文字重排导致进度跳行。
        self.reader.set_scrollbar_visible(False)

        pure = self._pure_theme()
        self._active_theme = pure
        self.setStyleSheet(theme_qss(pure, self.cfg))
        self.reader.apply_style(self.cfg, pure)
        # 注意：不要调用 setVerticalScrollBarPolicy(AlwaysOff)

        self.top_bar.hide()
        self.bottom_bar.hide()
        self.side_panel.hide()
        self.search_bar.hide()
        self.setWindowOpacity(1.0)
        self._layout_handles()
        self.hover_timer.stop()
        self.toast.show_message("纯净模式：开  (Ctrl+Shift+J 切换)")

    def _exit_camouflage(self):
        self.reader._is_camo = False
        # 注意：不要调用 setVerticalScrollBarPolicy，滚动条策略始终保持 AsNeeded
        self.setWindowTitle(self._saved_title or "Microsoft Word - 文档1")
        self.side_panel.settings_page.set_values(self.cfg)
        self.apply_theme(True)
        self._layout_handles()
        self.hover_timer.start()
        self.toast.show_message("纯净模式：关")

    def is_camouflage(self):
        return getattr(self, "_camouflage", False)

    # ---------- 主题 ----------
    def apply_theme(self, keep_pos=True):
        if self.is_camouflage():
            theme = self._pure_theme()
            self._active_theme = theme
            self.setStyleSheet(theme_qss(theme, self.cfg))
            self.apply_reader_style(keep_pos, theme)
        else:
            theme = self._theme_with_brightness(THEMES[self.cfg["theme"]])
            self._active_theme = theme
            self.setStyleSheet(theme_qss(theme, self.cfg))
            self.apply_reader_style(keep_pos, theme)

    def apply_reader_style(self, keep_pos=True, theme=None):
        if theme is None:
            theme = self._active_theme
        if theme is None:
            theme = self._theme_with_brightness(THEMES[self.cfg["theme"]])

        pos = -1
        if keep_pos and self.book:
            top_left = self.reader.viewport().contentsRect().topLeft() + QPoint(5, 5)
            cursor = self.reader.cursorForPosition(top_left)
            cursor.movePosition(QTextCursor.StartOfLine)
            pos = cursor.position()

        self.reader.apply_style(self.cfg, theme)

        if pos >= 0:
            QTimer.singleShot(50, lambda: self.reader.align_pos_to_top(pos))

    # ---------- 文件 ----------
    def open_file_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "打开书籍", "", "电子书 (*.txt *.epub);;所有文件 (*)"
        )
        if path:
            self.open_book(path)

    def open_book(self, path):
        self.save_progress()

        try:
            book = Book(path)
        except Exception as e:
            QMessageBox.warning(self, "打开失败", str(e))
            return
        self.book = book
        self.bookmarks = self.load_bookmarks()
        self.reader.setPlainText(book.text)
        if self.is_camouflage():
            self.reader.apply_style(self.cfg, self._pure_theme())
        else:
            self.apply_reader_style(False)
            self.setWindowTitle(book.title)
        self.build_toc()
        self.build_bookmarks()
        self.top_bar.title_label.setText(book.title)
        self.add_recent(path)
        self.build_recent()
        self.search_bar.edit.clear()

        self.side_panel.hide()
        self.search_bar.hide()

        # 恢复进度：优先按字符位置恢复
        key = safe_key(book.path)
        ratio = 0.0
        try:
            ratio = float(SETTINGS.value("progress/" + key, 0.0))
        except Exception:
            pass
        QTimer.singleShot(250, lambda: self.restore_progress(ratio))
        self.toast.show_message("已打开：%s" % book.title)

    def add_recent(self, path):
        files = self.recent_files()
        files = [p for p in files if p != path]
        files.insert(0, path)
        SETTINGS.setValue("recent/files", json.dumps(files[:15], ensure_ascii=False))

    def recent_files(self):
        try:
            return json.loads(SETTINGS.value("recent/files", "[]"))
        except Exception:
            return []

    def build_toc(self):
        lst = self.side_panel.toc_list
        lst.clear()
        if not self.book:
            return
        chapters = self.book.chapters
        if not chapters:
            return

        top_left = self.reader.viewport().contentsRect().topLeft() + QPoint(5, 5)
        current_pos = self.reader.cursorForPosition(top_left).position()

        current_idx = 0
        for i, (_, p) in enumerate(chapters):
            if p <= current_pos:
                current_idx = i
            else:
                break

        for i, (title, pos) in enumerate(chapters):
            if i < current_idx:
                mark = "  ✓"
            elif i == current_idx:
                next_pos = chapters[i + 1][1] if i + 1 < len(chapters) else len(self.book.text)
                span = max(1, next_pos - pos)
                inner = (current_pos - pos) / span
                inner = max(0.0, min(1.0, inner))
                mark = "  %d%%" % int(inner * 100)
            else:
                mark = ""
            item = QListWidgetItem("%03d  %s%s" % (i + 1, title, mark))
            item.setData(Qt.UserRole, pos)
            item.setToolTip("%s%s" % (title, mark))
            if i == current_idx:
                f = item.font()
                f.setBold(True)
                item.setFont(f)
            elif i < current_idx:
                item.setForeground(QColor("#888888"))
            lst.addItem(item)

    def _refresh_toc_if_visible(self):
        if self.side_panel.isVisible() and self.side_panel.current_name == "toc":
            self.build_toc()

    def build_recent(self):
        lst = self.side_panel.recent_list
        lst.clear()
        for p in self.recent_files():
            item = QListWidgetItem(os.path.basename(p))
            item.setData(Qt.UserRole, p)
            item.setToolTip(p)
            lst.addItem(item)

    def on_toc_clicked(self, item):
        self.goto_pos(item.data(Qt.UserRole))

    def on_recent_clicked(self, item):
        path = item.data(Qt.UserRole)
        if path and os.path.isfile(path):
            self.open_book(path)
            self.side_panel.hide()
        else:
            self.toast.show_message("文件不存在")

    # ---------- 进度 ----------
    def _save_geometry(self):
        if self.isFullScreen() or self.isMinimized():
            return
        SETTINGS.setValue("window/geometry", self.saveGeometry())
        SETTINGS.setValue("window/maximized", self.isMaximized())
        SETTINGS.sync()

    def save_progress(self):
        if self.book:
            # 用顶部行的字符位置 / 全文总字符数，得到真实的阅读百分比
            top_left = self.reader.viewport().contentsRect().topLeft() + QPoint(5, 5)
            cursor = self.reader.cursorForPosition(top_left)
            cursor.movePosition(QTextCursor.StartOfLine)
            top_pos = cursor.position()

            total = max(1, self.reader.document().characterCount() - 1)
            ratio = max(0.0, min(1.0, top_pos / total))

            key = safe_key(self.book.path)
            SETTINGS.setValue("progress/" + key, ratio)
            SETTINGS.setValue("progress/pos/" + key, int(top_pos))
            SETTINGS.sync()

        self._save_geometry()

    def restore_progress(self, ratio):
        if not self.book:
            return
        key = safe_key(self.book.path)
        pos_key = "progress/pos/" + key
        if SETTINGS.contains(pos_key):
            pos = SETTINGS.value(pos_key, 0, type=int)
            self.goto_pos(pos)
        else:
            bar = self.reader.verticalScrollBar()
            bar.setValue(int(ratio * bar.maximum()))
        self.update_status()

    def update_status(self):
        if not self.book:
            return
        bar = self.reader.verticalScrollBar()
        pct = int(bar.value() / max(1, bar.maximum()) * 100)
        self.bottom_bar.progress_label.setText("%d%%" % pct)
        if not self._slider_drag:
            self.bottom_bar.progress_slider.blockSignals(True)
            self.bottom_bar.progress_slider.setValue(pct * 10)
            self.bottom_bar.progress_slider.blockSignals(False)

        top_left = self.reader.viewport().contentsRect().topLeft() + QPoint(5, 5)
        pos = self.reader.cursorForPosition(top_left).position()

        idx = 0
        for i, (_, p) in enumerate(self.book.chapters):
            if p <= pos:
                idx = i
            else:
                break
        if self.book.chapters:
            self.bottom_bar.chapter_label.setText(self.book.chapters[idx][0])

        if self.side_panel.isVisible() and self.side_panel.current_name == "toc":
            self.toc_refresh_timer.start()

    def _slider_pressed(self):
        self._slider_drag = True

    def _slider_released(self):
        self._slider_drag = False
        self.reader.align_to_top()

    def _slider_changed(self, v):
        if not self._slider_drag:
            return
        bar = self.reader.verticalScrollBar()
        bar.setValue(int(v / 1000.0 * bar.maximum()))

    def goto_pos(self, pos):
        if not self.book:
            return
        max_pos = max(0, self.reader.document().characterCount() - 1)
        safe_pos = min(max(0, int(pos)), max_pos)
        cursor = self.reader.textCursor()
        cursor.setPosition(safe_pos)
        cursor.clearSelection()
        self.reader.setTextCursor(cursor)
        self.reader.ensureCursorVisible()
        self.reader.setFocus()
        QTimer.singleShot(10, lambda: self.reader.align_pos_to_top(safe_pos))

    # ---------- 书签 ----------
    def load_bookmarks(self):
        if not self.book:
            return []
        try:
            return json.loads(SETTINGS.value("bookmarks/" + safe_key(self.book.path), "[]"))
        except Exception:
            return []

    def save_bookmarks(self):
        if self.book:
            SETTINGS.setValue(
                "bookmarks/" + safe_key(self.book.path),
                json.dumps(self.bookmarks, ensure_ascii=False),
            )

    def build_bookmarks(self):
        lst = self.side_panel.bookmark_list
        lst.clear()
        for bm in self.bookmarks:
            text = bm.get("text", "")
            item = QListWidgetItem(text[:80] or "（空）")
            item.setToolTip(text)
            item.setData(Qt.UserRole, bm.get("pos", 0))
            lst.addItem(item)

    def add_bookmark(self):
        if not self.book:
            self.toast.show_message("请先打开一本书")
            return
        top_left = self.reader.viewport().contentsRect().topLeft() + QPoint(5, 5)
        pos = self.reader.cursorForPosition(top_left).position()
        text = self.book.text[pos:pos + 80].replace("\n", " ").strip()
        self.bookmarks.append({"pos": pos, "text": text})
        self.save_bookmarks()
        self.build_bookmarks()
        self.toast.show_message("已添加书签")

    def delete_bookmark(self):
        row = self.side_panel.bookmark_list.currentRow()
        if row < 0 or row >= len(self.bookmarks):
            return
        del self.bookmarks[row]
        self.save_bookmarks()
        self.build_bookmarks()
        self.toast.show_message("已删除书签")

    def on_bookmark_clicked(self, item):
        self.goto_pos(item.data(Qt.UserRole))

    # ---------- 搜索 ----------
    def show_search(self):
        if self.side_panel.isVisible():
            self.side_panel.hide()
        self.search_bar.show()
        self.search_bar.raise_()
        self.search_bar.edit.setFocus()
        self.search_bar.edit.selectAll()

    def _ensure_search_text(self):
        text = self.search_bar.edit.text().strip()
        if not text:
            return ""
        return text

    def search_next(self):
        text = self._ensure_search_text()
        if not text:
            return
        if not self.reader.find(text):
            cursor = self.reader.textCursor()
            cursor.movePosition(QTextCursor.Start)
            self.reader.setTextCursor(cursor)
            if not self.reader.find(text):
                self.toast.show_message("未找到：%s" % text)

    def search_prev(self):
        text = self._ensure_search_text()
        if not text:
            return
        if not self.reader.find(text, QTextDocument.FindBackward):
            cursor = self.reader.textCursor()
            cursor.movePosition(QTextCursor.End)
            self.reader.setTextCursor(cursor)
            if not self.reader.find(text, QTextDocument.FindBackward):
                self.toast.show_message("未找到：%s" % text)

    # ---------- 面板 ----------
    def show_panel(self, name):
        if self.search_bar.isVisible():
            self.search_bar.hide()
        if name == "toc":
            self.build_toc()
        elif name == "shelf":
            self.build_shelf()
        elif name == "bookmark":
            self.build_bookmarks()
        elif name == "settings":
            self.side_panel.settings_page.set_window_size(self.width(), self.height())
        pw = self._panel_width()
        self.side_panel.show_page(name)
        self.side_panel.setGeometry(0, 0, pw, self.height())
        self.side_panel.show()
        self.side_panel.raise_()
        self._raise_handles()

    def toggle_panel(self, name):
        if self.side_panel.isVisible() and self.side_panel.current_name == name:
            self.side_panel.hide()
        else:
            self.show_panel(name)

    def on_settings_changed(self):
        self.cfg = self.side_panel.settings_page.values()
        save_cfg(self.cfg)
        self.apply_theme(True)

    def set_theme(self, key):
        if key not in THEMES:
            return
        self.cfg["theme"] = key
        save_cfg(self.cfg)
        self.side_panel.settings_page.set_values(self.cfg)
        self.apply_theme(True)

    # ---------- 命令面板 ----------
    def show_command_palette(self):
        cmds = [
            ("打开文件", self.open_file_dialog),
            ("书架", lambda: self.show_panel("shelf")),
            ("快捷键说明", self.show_shortcuts),
            ("重新注册全局快捷键", self.setup_global_hotkey),
            ("全局快捷键状态", self.show_hotkey_status),
            ("最近打开", lambda: self.show_panel("recent")),
            ("目录", lambda: self.show_panel("toc")),
            ("书签", lambda: self.show_panel("bookmark")),
            ("阅读设置", lambda: self.show_panel("settings")),
            ("搜索", self.show_search),
            ("添加书签", self.add_bookmark),
            ("保存阅读进度", self.save_progress),
            ("全屏切换", self.toggle_fullscreen),
            ("主题：日间", lambda: self.set_theme("day")),
            ("主题：夜间", lambda: self.set_theme("night")),
            ("主题：护眼", lambda: self.set_theme("sepia")),
            ("纯净模式：开/关", self.toggle_camouflage),
            ("隐藏 / 显示窗口", self.toggle_visibility),
            ("退出", self.close),
        ]
        CommandPalette(self, cmds).exec()

    # ---------- 窗口 ----------
    def toggle_max(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._save_geometry()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def on_escape(self):
        if self.is_camouflage():
            self.toggle_camouflage()
            return
        if self.side_panel.isVisible():
            self.side_panel.hide()
        elif self.search_bar.isVisible():
            self.search_bar.hide()
        elif self.isFullScreen():
            self.showNormal()
        else:
            self.top_bar.hide()
            self.bottom_bar.hide()

    def eventFilter(self, obj, event):
        if obj is self.reader.viewport():
            if self.is_camouflage():
                return super().eventFilter(obj, event)
        return super().eventFilter(obj, event)

    def _layout_handles(self):
        w, h = self.width(), self.height()
        e = self.EDGE_PX
        c = self.CORNER_PX
        pos = {
            "left": (0, c, e, max(0, h - 2 * c)),
            "right": (w - e, c, e, max(0, h - 2 * c)),
            "top": (c, 0, max(0, w - 2 * c), e),
            "bottom": (c, h - e, max(0, w - 2 * c), e),
            "top-left": (0, 0, c, c),
            "top-right": (w - c, 0, c, c),
            "bottom-left": (0, h - c, c, c),
            "bottom-right": (w - c, h - c, c, c),
        }
        for handle in self.handles:
            x, y, ww, hh = pos[handle.edges]
            handle.setGeometry(x, y, ww, hh)
            if self.isMaximized() or self.isFullScreen() or self.is_camouflage():
                handle.hide()
            else:
                handle.show()
                handle.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w, h = self.width(), self.height()
        self.reader.setGeometry(0, 0, w, h)
        self.top_bar.setGeometry(0, 0, w, 46)
        self.bottom_bar.setGeometry(0, h - 42, w, 42)
        self.search_bar.setGeometry(0, 46, w, 46)
        if self.side_panel.isVisible():
            self.side_panel.setGeometry(0, 0, self._panel_width(), h)

        self.reader.lower()
        self.top_bar.raise_()
        self.bottom_bar.raise_()
        self.search_bar.raise_()
        if self.side_panel.isVisible():
            self.side_panel.raise_()
        self.toast.raise_()

        self.top_bar.adjust_for_width(w)
        self._layout_handles()

        if self.toast.isVisible():
            self.toast.reposition()

        self.geometry_timer.start()

    def moveEvent(self, e):
        super().moveEvent(e)
        self.geometry_timer.start()

    def showEvent(self, e):
        super().showEvent(e)
        self._layout_handles()
        self.top_bar.adjust_for_width(self.width())

    def closeEvent(self, e):
        self.progress_timer.stop()
        self.toc_refresh_timer.stop()
        self.geometry_timer.stop()
        self.save_progress()
        SETTINGS.setValue("window/geometry", self.saveGeometry())
        SETTINGS.setValue("window/maximized", self.isMaximized())
        SETTINGS.sync()
        self.hover_timer.stop()
        if HAS_KEYBOARD:
            for hk in self._hotkeys:
                try:
                    keyboard.remove_hotkey(hk)
                except Exception:
                    pass
            self._hotkeys.clear()
        super().closeEvent(e)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            for url in e.mimeData().urls():
                if url.toLocalFile().lower().endswith((".txt", ".epub")):
                    e.acceptProposedAction()
                    return
        e.ignore()

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            path = url.toLocalFile()
            if path.lower().endswith((".txt", ".epub")):
                self.open_book(path)
                break


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Microsoft Word")
    win = MainWindow()
    win.show()
    win.raise_()
    win.activateWindow()
    win.ensure_visible()
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        QTimer.singleShot(100, lambda: win.open_book(sys.argv[1]))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()