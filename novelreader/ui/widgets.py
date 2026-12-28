"""通用界面控件：阅读视图、拖拽缩放、悬浮栏、搜索栏、命令面板等。"""

import json
from PySide6.QtCore import QPoint, QRect, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPalette, QPen, QTextBlockFormat, QTextCursor
from PySide6.QtWidgets import QAbstractItemView, QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QMenu, QSlider, QTextBrowser, QToolButton, QVBoxLayout, QWidget
from ..config import MIN_H, MIN_W
from ..settings import SETTINGS
from ..utils import default_font_family

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class ReaderView(QTextBrowser):
    user_scrolled = Signal(int)  # 滚轮方向：+1 向下，-1 向上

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
            self.user_scrolled.emit(-1)
        else:
            bar.setValue(min(bar.maximum(), bar.value() + step))
            self.user_scrolled.emit(1)
        self._align_timer.start()
        event.accept()

    def keyPressEvent(self, event):
        super().keyPressEvent(event)
        if event.key() == Qt.Key_PageDown:
            self.user_scrolled.emit(1)
        elif event.key() == Qt.Key_PageUp:
            self.user_scrolled.emit(-1)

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
        self.btn_detail = self._add_btn(lay, "详情", self.main.show_current_detail)
        self.btn_detail.setToolTip("查看当前书籍详情；再点一次收起侧栏")
        self.btn_detail.setVisible(False)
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

class _ClickLabel(QLabel):
    """可点击的标签：点书源名称/地址也能切换选中的书源。"""

    clicked = Signal()

    def mousePressEvent(self, event):
        self.clicked.emit()
        super().mousePressEvent(event)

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
        self.count_label = QLabel("")
        self.count_label.setObjectName("SearchCount")
        self.count_label.setMinimumWidth(58)
        self.count_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.count_label)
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
        # 输入时高亮当前窗口里所有匹配，并更新 “第 n / 共 m 个”
        self.edit.textChanged.connect(self.main._on_search_text_changed)

    def set_count(self, index, total):
        if total <= 0:
            has_text = bool(self.edit.text().strip())
            self.count_label.setText("无匹配" if has_text else "")
            self.count_label.setStyleSheet(
                "color:#e5534b; font-size:11px;" if has_text else "")
            return
        self.count_label.setText("%d / %d" % (index, total))
        self.count_label.setStyleSheet("font-size:11px;")

    def hideEvent(self, event):
        super().hideEvent(event)
        try:
            self.main._clear_search_highlights()
        except Exception:
            pass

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
        ("Ctrl+Shift+H", "全局：隐藏 / 显示窗口（含网络搜书）"),
        ("Ctrl+Shift+J", "全局：切换纯净模式"),
    ]
    MOUSE = [
        ("鼠标移到窗口顶部 60px", "呼出工具栏"),
        ("鼠标移到窗口底部 70px", "呼出进度栏"),
        ("窗口边缘 / 四角拖拽", "自由缩放窗口"),
        ("窗口宽度小于 820", "工具栏自动折叠到“更多”"),
        ("拖入 TXT / EPUB 文件", "直接打开"),
        ("双击书架封面", "左侧栏查看书籍详情，再开始/继续阅读"),
        ("详情页“← 返回”", "回到进入详情前的分类/书架"),
        ("双击“全部书籍”卡片", "查看全部书籍（不按分类筛选）"),
        ("双击分类封面", "进入该分类的书籍列表"),
        ("右键书架封面", "设置书籍分类 / 更新后续章节 / 删除小说"),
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

class ShelfListWidget(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ShelfList")
        self.setViewMode(QListView.IconMode)
        self.setIconSize(QSize(72, 100))
        self.setGridSize(QSize(140, 190))
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setSpacing(4)
        self.setWordWrap(True)

        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.setDragEnabled(False)
        self.setAcceptDrops(False)
        self.setDropIndicatorShown(False)

        self._press_pos = None
        self._source_row = -1
        self._drag_active = False
        self._drop_row = -1

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
            item = self.itemAt(self._press_pos)
            self._source_row = self.row(item) if item is not None else -1
            self._drag_active = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (not (event.buttons() & Qt.LeftButton)
                or self._press_pos is None
                or self._source_row < 0):
            super().mouseMoveEvent(event)
            return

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
            if pos.x() > rect.center().x():
                target_row += 1
            return target_row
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
