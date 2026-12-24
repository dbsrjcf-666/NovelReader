"""左侧栏容器（目录/书签/最近/设置/书架/详情）。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QListWidget, QPushButton, QScrollArea, QStackedWidget, QToolButton, QVBoxLayout, QWidget
from .detail_page import BookDetailPage
from .settings_page import SettingsPage
from .shelf_page import ShelfPage

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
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
        self._lay = lay
        self._compact_margins = None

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
        self.detail_page = BookDetailPage()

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
        self.stack.addWidget(self.detail_page)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        compact = self.width() < 360
        if compact == self._compact_margins:
            return
        self._compact_margins = compact
        if compact:
            self._lay.setContentsMargins(8, 50, 8, 44)
            self._lay.setSpacing(6)
        else:
            self._lay.setContentsMargins(12, 58, 12, 54)
            self._lay.setSpacing(8)

    def show_page(self, name):
        mapping = {"toc": 0, "bookmark": 1, "recent": 2,
                   "settings": 3, "shelf": 4, "detail": 5}
        titles = {"toc": "目录", "bookmark": "书签", "recent": "最近打开",
                  "settings": "阅读设置", "shelf": "书架", "detail": "书籍详情"}
        self.stack.setCurrentIndex(mapping.get(name, 0))
        self.title.setText(titles.get(name, "目录"))
        self.current_name = name
