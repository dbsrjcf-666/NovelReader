"""书籍详情页与首次运行引导。"""

import os
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QTextBrowser, QVBoxLayout, QWidget
from .. import APP_NAME, APP_VERSION
from ..paths import default_shelf_dir
from ..settings import SETTINGS
from ..utils import extract_book_header, extract_book_intro, load_book_meta, parse_book_info, safe_key

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class BookDetailPage(QWidget):
    """左侧栏里的书籍详情页（和书架同一套侧栏，不弹独立大窗口）。"""

    action_requested = Signal(str, object)  # 文件路径 / 章节位置（None=按进度继续）
    back_requested = Signal()
    update_requested = Signal(str)  # 文件路径：检查/更新连载后续章节
    delete_requested = Signal(str)  # 文件路径：删除这本书

    def __init__(self, parent=None):
        super().__init__(parent)
        self.book = None
        self.path = ""
        self.meta = {}
        self.is_current = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(6)
        self.back_btn = QPushButton("← 返回")
        self.back_btn.setObjectName("DetailBackBtn")
        self.back_btn.setToolTip("返回进入详情前的书架分类")
        self.back_btn.clicked.connect(self.back_requested.emit)
        head.addWidget(self.back_btn)
        self.title_label = QLabel("书籍详情")
        self.title_label.setObjectName("DetailTitle")
        self.title_label.setWordWrap(True)
        head.addWidget(self.title_label, 1)
        lay.addLayout(head)

        self.meta_label = QLabel("双击书架里的书，或打开一本书后点顶部“详情”")
        self.meta_label.setObjectName("DetailMeta")
        self.meta_label.setWordWrap(True)
        lay.addWidget(self.meta_label)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        lay.addWidget(line)

        self.intro_caption = QLabel("内容简介")
        self.intro_caption.setObjectName("DetailSection")
        lay.addWidget(self.intro_caption)

        self.intro_view = QTextBrowser()
        self.intro_view.setObjectName("DetailIntro")
        self.intro_view.setOpenExternalLinks(False)
        self.intro_view.setMinimumHeight(66)
        self.intro_view.setMaximumHeight(110)
        lay.addWidget(self.intro_view)

        toc_row = QHBoxLayout()
        self.toc_caption = QLabel("目录")
        self.toc_caption.setObjectName("DetailSection")
        toc_row.addWidget(self.toc_caption)
        self.toc_count = QLabel("")
        self.toc_count.setObjectName("DetailMeta")
        toc_row.addWidget(self.toc_count)
        toc_row.addStretch(1)
        lay.addLayout(toc_row)

        self.toc_search = QLineEdit()
        self.toc_search.setObjectName("DetailTocSearch")
        self.toc_search.setPlaceholderText("搜索章节名…")
        self.toc_search.setClearButtonEnabled(True)
        self.toc_search.textChanged.connect(self._filter_toc)
        lay.addWidget(self.toc_search)

        self.toc_list = QListWidget()
        self.toc_list.setObjectName("DetailToc")
        self.toc_list.setTextElideMode(Qt.ElideRight)
        self.toc_list.setWordWrap(False)
        lay.addWidget(self.toc_list, 1)

        self.hint = QLabel("双击章节可直接开始阅读")
        self.hint.setObjectName("DetailMeta")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)

        self.start_btn = QPushButton("开始阅读")
        self.start_btn.setObjectName("PrimaryBtn")
        self.start_btn.setMinimumHeight(30)
        self.start_btn.clicked.connect(lambda: self._start(None))
        self.start_btn.setVisible(False)

        self.update_btn = QPushButton("更新章节")
        self.update_btn.setMinimumHeight(30)
        self.update_btn.setToolTip(
            "去书源检查有没有新章节，只补下新增的部分并追加到本文件末尾；\n"
            "本地已下载的章节不会重复下载")
        self.update_btn.setVisible(False)
        self.update_btn.clicked.connect(self._request_update)

        self.delete_btn = QPushButton("删除本书")
        self.delete_btn.setObjectName("DangerBtn")
        self.delete_btn.setMinimumHeight(30)
        self.delete_btn.setToolTip("从磁盘删除这本书（同时清除阅读进度、书签和分类记录）")
        self.delete_btn.setVisible(False)
        self.delete_btn.clicked.connect(self._request_delete)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_row.addWidget(self.update_btn)
        btn_row.addWidget(self.delete_btn)
        btn_row.addWidget(self.start_btn, 1)
        lay.addLayout(btn_row)

        self.toc_list.itemDoubleClicked.connect(self._start_chapter)
        self.toc_list.itemClicked.connect(self._on_chapter_selected)

    def set_book(self, book, path, is_current=False):
        self.book = book
        self.path = path
        self.meta = load_book_meta(path)
        self.is_current = is_current
        self._populate()

    def _current_chapter(self, pos):
        return self.book.chapter_index(pos)

    def _populate(self):
        fn_title, fn_author = parse_book_info(os.path.basename(self.path))
        header_title, header_author = extract_book_header(self.book.text)
        title = (self.meta.get("title") or header_title or fn_title
                 or self.book.title or "未命名")
        author = (self.meta.get("author") or header_author or fn_author
                  or self.book.author)

        intro = self.meta.get("intro") or ""
        official = bool(intro)
        if not intro:
            intro, official = extract_book_intro(self.book.text)

        key = safe_key(self.book.path)
        try:
            ratio = float(SETTINGS.value("progress/" + key, 0.0))
        except Exception:
            ratio = 0.0
        try:
            saved_pos = SETTINGS.value("progress/pos/" + key, -1, type=int)
        except Exception:
            saved_pos = -1
        has_progress = ratio > 0.005 or saved_pos > 0
        current_idx = self._current_chapter(saved_pos) if saved_pos > 0 else 0

        size = os.path.getsize(self.path) if os.path.isfile(self.path) else 0
        bits = []
        if author:
            bits.append("作者：%s" % author)
        bits.append("%d 章" % len(self.book.chapters))
        if size:
            bits.append("%.2f MB" % (size / 1048576.0))
        if self.meta.get("status"):
            bits.append(self.meta["status"])
        if self.meta.get("proof"):
            bits.append(self.meta["proof"])
        if self.meta.get("words"):
            bits.append("%s 字" % self.meta["words"])
        if has_progress:
            bits.append("已读 %d%%" % int(min(1.0, max(0.0, ratio)) * 100))
            bits.append("上次读到：%s" % self.book.chapters[current_idx][0])
        self.meta_label.setText("　·　".join(bits))
        self.meta_label.setToolTip(self.path)

        self.title_label.setText(title)
        if official:
            self.intro_caption.setText("内容简介")
            self.intro_view.setPlainText(intro or "暂无简介。")
        elif intro:
            self.intro_caption.setText("简介（前言）")
            self.intro_view.setPlainText(intro)
        else:
            self.intro_caption.setText("内容简介")
            self.intro_view.setPlainText("暂无简介。\n可双击书架书籍或从书源重新下载以补充信息。")

        self._current_idx = current_idx
        self.toc_search.clear()
        self._filter_toc("", select_idx=current_idx)

        if self.is_current:
            self.start_btn.setText("返回阅读")
        else:
            self.start_btn.setText("继续阅读" if has_progress else "开始阅读")
        self.start_btn.setVisible(True)
        self.delete_btn.setVisible(True)
        self.delete_btn.setEnabled(True)
        self.delete_btn.setText("删除本书")

        has_source = bool(self.meta.get("book_url"))
        self.update_btn.setVisible(has_source)
        self.update_btn.setEnabled(True)
        self.update_btn.setText("更新章节")
        if has_source:
            source_name = str(self.meta.get("source_name") or "").strip()
            self.update_btn.setToolTip(
                "去书源%s检查有没有新章节，只补下新增的部分并追加到本文件末尾；\n"
                "本地已下载的章节不会重复下载"
                % ("（%s）" % source_name if source_name else ""))

    def set_update_busy(self, busy, text=None):
        """更新检查/下载期间锁住「更新章节」按钮并改文案。"""
        if busy:
            self.update_btn.setEnabled(False)
            self.update_btn.setText(text or "更新中…")
        else:
            self.update_btn.setEnabled(True)
            self.update_btn.setText("更新章节")

    def _request_update(self):
        if self.path:
            self.update_requested.emit(self.path)

    def _request_delete(self):
        if self.path:
            self.delete_requested.emit(self.path)

    def clear_book(self):
        """书被删除后清空详情内容，避免继续显示已经不存在的书。"""
        self.book = None
        self.path = ""
        self.meta = {}
        self.is_current = False
        self._current_idx = 0
        self.title_label.setText("书籍详情")
        self.meta_label.setText("这本书已被删除")
        self.meta_label.setToolTip("")
        self.intro_caption.setText("内容简介")
        self.intro_view.setPlainText("")
        self.toc_search.clear()
        self.toc_list.clear()
        self.toc_count.setText("")
        self.hint.setText("双击章节可直接开始阅读")
        self.start_btn.setVisible(False)
        self.update_btn.setVisible(False)
        self.delete_btn.setVisible(False)

    def _filter_toc(self, text, select_idx=None):
        if self.book is None:
            self.toc_list.clear()
            self.toc_count.setText("")
            return
        keyword = (text or "").strip().lower()
        if select_idx is None and not keyword:
            select_idx = getattr(self, "_current_idx", 0)
        self.toc_list.clear()
        total = len(self.book.chapters)
        matched = 0
        for i, (name, _pos) in enumerate(self.book.chapters):
            if keyword and keyword not in name.lower():
                continue
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, i)
            item.setToolTip("双击从「%s」开始阅读" % name)
            self.toc_list.addItem(item)
            matched += 1
        if keyword:
            self.toc_count.setText("匹配 %d / %d 章" % (matched, total))
        else:
            self.toc_count.setText("共 %d 章" % total)
        if select_idx is not None and 0 <= select_idx < self.toc_list.count():
            self.toc_list.setCurrentRow(select_idx)
            self.toc_list.scrollToItem(self.toc_list.item(select_idx),
                                       QAbstractItemView.PositionAtCenter)
        elif keyword and matched:
            self.toc_list.setCurrentRow(0)
        if keyword:
            self.hint.setText("搜索到 %d 章，双击可直接开始" % matched
                              if matched else "没有匹配的章节")
        else:
            self.hint.setText("双击章节可直接开始阅读")

    def _on_chapter_selected(self, item):
        idx = item.data(Qt.UserRole)
        if isinstance(idx, int) and self.book and 0 <= idx < len(self.book.chapters):
            self.hint.setText("已选择：%s（双击可直接开始）" % self.book.chapters[idx][0])

    def _start_chapter(self, item):
        idx = item.data(Qt.UserRole)
        if not isinstance(idx, int) or not self.book or not (
                0 <= idx < len(self.book.chapters)):
            return
        self._start(self.book.chapters[idx][1])

    def _start(self, pos):
        if not self.book or not self.path:
            return
        self.action_requested.emit(self.path, pos)

class FirstRunDialog(QDialog):
    """首次运行引导：选书架/下载目录和主题，说明网络书源。"""

    def __init__(self, parent=None, cfg=None):
        super().__init__(parent)
        cfg = cfg or {}
        self.setObjectName("FirstRunDialog")
        self.setWindowTitle("欢迎使用 %s %s" % (APP_NAME, APP_VERSION))
        self.setMinimumWidth(540)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        title = QLabel("欢迎使用 %s %s" % (APP_NAME, APP_VERSION))
        title.setObjectName("DetailTitle")
        lay.addWidget(title)

        desc = QLabel(
            "把 TXT / EPUB 拖进窗口即可阅读。\n"
            "下面先选一下书架（也是网络下载的保存位置），之后可随时在「设置」里改。")
        desc.setWordWrap(True)
        lay.addWidget(desc)

        form = QFormLayout()
        form.setSpacing(10)
        self.folder_edit = QLineEdit(default_shelf_dir())
        browse = QPushButton("选择…")
        browse.clicked.connect(self._choose_folder)
        folder_row = QHBoxLayout()
        folder_row.setSpacing(6)
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(browse)
        form.addRow("书架 / 下载目录", folder_row)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("日间", "day")
        self.theme_combo.addItem("夜间", "night")
        self.theme_combo.addItem("护眼", "sepia")
        idx = self.theme_combo.findData(cfg.get("theme", "night"))
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)
        form.addRow("阅读主题", self.theme_combo)
        lay.addLayout(form)

        note = QLabel(
            "说明：\n"
            "· 网络搜书需要联网，站点偶尔会失效：可在「设置 → 检测全部书源」一键检查；\n"
            "· 搬山人会自动跟随“回家的路”匹配可用站点；\n"
            "· 全局热键 Ctrl+Shift+H / Ctrl+Shift+J 在部分机器上需要管理员权限运行。")
        note.setWordWrap(True)
        note.setObjectName("SourceNote")
        lay.addWidget(note)

        btns = QHBoxLayout()
        btns.addStretch(1)
        skip_btn = QPushButton("以后再说")
        skip_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("开始使用")
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(self.accept)
        btns.addWidget(skip_btn)
        btns.addWidget(ok_btn)
        lay.addLayout(btns)

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "选择书架 / 下载目录",
            self.folder_edit.text() or default_shelf_dir())
        if folder:
            self.folder_edit.setText(folder)

    def folder(self):
        return self.folder_edit.text().strip() or default_shelf_dir()

    def theme(self):
        return self.theme_combo.currentData()
