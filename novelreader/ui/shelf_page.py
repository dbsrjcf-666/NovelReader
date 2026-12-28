"""书架页与分类管理对话框。"""

import json
from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QListView, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget
from ..settings import SETTINGS
from .net_search import OnlineSearchDialog
from .widgets import ShelfListWidget
from ..utils import make_cover

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class ShelfCategoryDialog(QDialog):
    """书架分类管理：新建/重命名/删除分类，操作在关闭后统一交给书架页。"""

    def __init__(self, names, parent=None):
        super().__init__(parent)
        self.setWindowTitle("书架分类")
        self.setObjectName("ShelfCategoryDialog")
        self.setMinimumSize(340, 360)
        self.names = list(dict.fromkeys(n for n in names if n))
        self.operations = []

        lay = QVBoxLayout(self)
        tip = QLabel("分类会保存在每本书的元数据里；重命名/删除后书架中的书会同步更新。")
        tip.setWordWrap(True)
        tip.setObjectName("DetailMeta")
        lay.addWidget(tip)

        self.list = QListWidget()
        for name in self.names:
            self.list.addItem(name)
        lay.addWidget(self.list, 1)

        row = QHBoxLayout()
        add_btn = QPushButton("新建分类")
        rename_btn = QPushButton("重命名")
        del_btn = QPushButton("删除")
        done_btn = QPushButton("完成")
        row.addWidget(add_btn)
        row.addWidget(rename_btn)
        row.addWidget(del_btn)
        row.addStretch(1)
        row.addWidget(done_btn)
        lay.addLayout(row)

        add_btn.clicked.connect(self._add)
        rename_btn.clicked.connect(self._rename)
        del_btn.clicked.connect(self._delete)
        done_btn.clicked.connect(self.accept)

    def _selected_name(self):
        item = self.list.currentItem()
        return item.text() if item is not None else ""

    def _add(self):
        text, ok = QInputDialog.getText(self, "新建分类", "分类名称：")
        name = (text or "").strip()
        if not ok or not name or name in self.names \
                or name in ShelfPage.RESERVED_CATEGORY_NAMES:
            return
        self.names.append(name)
        self.list.addItem(name)
        self.list.setCurrentRow(self.list.count() - 1)

    def _rename(self):
        old = self._selected_name()
        if not old:
            return
        text, ok = QInputDialog.getText(self, "重命名分类", "新名称：", text=old)
        new = (text or "").strip()
        if not ok or not new or new == old or new in self.names \
                or new in ShelfPage.RESERVED_CATEGORY_NAMES:
            return
        idx = self.names.index(old)
        self.names[idx] = new
        self.list.item(idx).setText(new)
        self.operations.append(("rename", old, new))

    def _delete(self):
        old = self._selected_name()
        if not old:
            return
        if QMessageBox.question(
                self, "删除分类",
                "确定删除分类“%s”吗？\n这本书架里属于该分类的书会变成“未分类”。" % old,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        idx = self.names.index(old)
        self.names.pop(idx)
        self.list.takeItem(idx)
        self.operations.append(("delete", old, ""))

class ShelfPage(QWidget):
    folder_changed = Signal()
    rescan = Signal()
    open_book = Signal(str)
    category_changed = Signal(str, str)   # 书路径 / 新分类（空=未分类）
    category_renamed = Signal(str, str)   # 旧分类 / 新分类
    category_deleted = Signal(str)        # 被删除的分类
    update_requested = Signal(str)        # 检查/更新连载后续章节（书路径）
    delete_requested = Signal(str)        # 删除小说（书路径）
    clear_cache = Signal()                # 清空扫描/封面缓存
    RESERVED_CATEGORY_NAMES = {"__all__", "__none__"}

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
        self.net_btn = QPushButton("网络搜书")  # 新增网络搜书按钮
        self.clear_cache_btn = QPushButton("清空缓存")
        self.clear_cache_btn.setToolTip(
            "删除扫描缓存、封面缓存和目录缓存，不会删除书籍、分类、阅读进度")

        row.addWidget(self.choose_btn)
        row.addWidget(self.rescan_btn)
        row.addWidget(self.net_btn)
        lay.addLayout(row)

        cache_row = QHBoxLayout()
        cache_row.setSpacing(6)
        cache_row.addStretch(1)
        cache_row.addWidget(self.clear_cache_btn)
        lay.addLayout(cache_row)

        cat_row = QHBoxLayout()
        cat_row.setSpacing(6)
        self.back_btn = QPushButton("← 分类架")
        self.back_btn.setToolTip("返回分类封面视图")
        self.category_combo = QComboBox()
        self.category_combo.setToolTip("选择分类架或某个分类")
        self.category_btn = QPushButton("分类")
        self.category_btn.setToolTip("设置当前书籍分类，或管理书架分类")
        cat_row.addWidget(self.back_btn)
        cat_row.addWidget(self.category_combo, 1)
        cat_row.addWidget(self.category_btn)
        lay.addLayout(cat_row)

        self.count_label = QLabel("")
        self.count_label.setObjectName("ShelfCount")
        lay.addWidget(self.count_label)

        self.list = ShelfListWidget()
        self.category_list = QListWidget()
        self.category_list.setObjectName("ShelfList")
        self.category_list.setViewMode(QListView.IconMode)
        self.category_list.setIconSize(QSize(90, 126))
        self.category_list.setGridSize(QSize(140, 190))
        self.category_list.setResizeMode(QListView.Adjust)
        self.category_list.setMovement(QListView.Static)
        self.category_list.setSpacing(4)
        self.category_list.setWordWrap(True)
        self.category_list.setSelectionMode(QAbstractItemView.SingleSelection)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.category_list)
        self.stack.addWidget(self.list)
        lay.addWidget(self.stack, 1)
        self.back_btn.hide()

        self._entries = []
        self._category_names = self._load_names()
        self._build_category_combo([])

        self.choose_btn.clicked.connect(self._choose_folder)
        self.rescan_btn.clicked.connect(self.rescan.emit)
        self.net_btn.clicked.connect(self._open_net_search)
        self.clear_cache_btn.clicked.connect(self._confirm_clear_cache)
        self.category_btn.clicked.connect(self._open_category_menu)
        self.category_combo.currentIndexChanged.connect(self._on_category_filter)
        self.back_btn.clicked.connect(lambda: self.category_combo.setCurrentIndex(0))
        self.list.itemDoubleClicked.connect(self._on_double_click)
        self.category_list.itemDoubleClicked.connect(
            self._on_category_double_click)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._show_item_menu)

    # ---------- 分类 ----------

    @staticmethod
    def _load_names():
        try:
            raw = json.loads(SETTINGS.value("shelf/category_names", "[]"))
            if isinstance(raw, list):
                return [str(n).strip() for n in raw
                        if str(n).strip()
                        and str(n).strip() not in ShelfPage.RESERVED_CATEGORY_NAMES]
        except Exception:
            pass
        return []

    def _save_names(self):
        SETTINGS.setValue(
            "shelf/category_names",
            json.dumps(self._category_names, ensure_ascii=False))

    def _ensure_category(self, name):
        name = (name or "").strip()
        if not name or name in self.RESERVED_CATEGORY_NAMES or name in self._category_names:
            return
        self._category_names.append(name)
        self._save_names()

    def refresh_categories(self, entries=None):
        """根据扫描结果和已保存的分类名刷新筛选下拉框。"""
        if entries is not None:
            self._entries = entries
        names = []
        for name in self._category_names:
            if name and name not in names:
                names.append(name)
        for entry in self._entries:
            name = str(entry.get("category") or "").strip()
            if name and name not in names and name not in self.RESERVED_CATEGORY_NAMES:
                names.append(name)
        current = self._current_filter()
        self._category_names = names
        self._save_names()
        self._build_category_combo(self._entries)
        idx = self.category_combo.findData(current)
        self.category_combo.blockSignals(True)
        self.category_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.category_combo.blockSignals(False)
        self._render_category_cards()
        self._sync_category_view()

    def _build_category_combo(self, entries):
        current = self.category_combo.currentData() if self.category_combo.count() else ""
        counts = {}
        uncategorized = 0
        for entry in entries:
            cat = str(entry.get("category") or "").strip()
            if cat:
                counts[cat] = counts.get(cat, 0) + 1
            else:
                uncategorized += 1
        self.category_combo.blockSignals(True)
        self.category_combo.clear()
        self.category_combo.addItem("分类架", "")
        self.category_combo.addItem("全部 (%d)" % len(entries), "__all__")
        self.category_combo.addItem("未分类 (%d)" % uncategorized, "__none__")
        for name in self._category_names:
            self.category_combo.addItem(
                "%s (%d)" % (name, counts.get(name, 0)), name)
        idx = self.category_combo.findData(current)
        self.category_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.category_combo.blockSignals(False)

    def _current_filter(self):
        data = self.category_combo.currentData()
        return str(data or "")

    def show_category_shelf(self):
        """重新打开书架时回到分类封面视图，而不是直接铺满全部书。"""
        self.category_combo.blockSignals(True)
        self.category_combo.setCurrentIndex(0)
        self.category_combo.blockSignals(False)
        self._sync_category_view()

    def _on_category_filter(self, _index=0):
        self._sync_category_view()

    def _category_counts(self):
        counts = {}
        uncategorized = 0
        for entry in self._entries:
            cat = str(entry.get("category") or "").strip()
            if cat:
                counts[cat] = counts.get(cat, 0) + 1
            else:
                uncategorized += 1
        return counts, uncategorized

    def _render_category_cards(self):
        """分类封面视图：每个分类一张卡，双击进入该分类的书籍列表。"""
        self.category_list.clear()
        counts, uncategorized = self._category_counts()
        self._add_category_card("全部书籍", "__all__", len(self._entries))
        for name in self._category_names:
            self._add_category_card(name, name, counts.get(name, 0))
        if uncategorized:
            self._add_category_card("未分类", "__none__", uncategorized)

    def _add_category_card(self, label, key, count):
        item = QListWidgetItem("%s\n%d 本" % (label, count))
        item.setData(Qt.UserRole, "__cat__")
        item.setData(Qt.UserRole + 1, key)
        item.setData(Qt.UserRole + 2, count)
        pix = make_cover(label, 90, 126)
        item.setIcon(QIcon(pix))
        item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
        item.setToolTip("双击进入分类：%s（%d 本）" % (label, count))
        self.category_list.addItem(item)

    def _on_category_double_click(self, item):
        key = str(item.data(Qt.UserRole + 1) or "")
        idx = self.category_combo.findData(key)
        if idx >= 0:
            self.category_combo.setCurrentIndex(idx)
        else:
            self._sync_category_view()

    def _sync_category_view(self):
        if self._current_filter():
            self.stack.setCurrentWidget(self.list)
            self.back_btn.show()
            self.apply_category_filter()
        else:
            self.stack.setCurrentWidget(self.category_list)
            self.back_btn.hide()
            self._update_view_count()

    def _update_view_count(self):
        if self.stack.currentWidget() is self.category_list:
            _counts, uncategorized = self._category_counts()
            cat_count = len(self._category_names) + (1 if uncategorized else 0)
            self.count_label.setText(
                "%d 个分类 · 共 %d 本" % (cat_count, len(self._entries)))
            return
        key = self._current_filter()
        if key == "__all__":
            label = "全部书籍"
        elif key == "__none__":
            label = "未分类"
        else:
            label = key or "分类架"
        shown = 0
        for i in range(self.list.count()):
            if not self.list.item(i).isHidden():
                shown += 1
        self.count_label.setText("%s · %d 本" % (label, shown))

    def _matches_filter(self, item, filter_key=None):
        category = str(item.data(Qt.UserRole + 1) or "").strip()
        key = self._current_filter() if filter_key is None else filter_key
        if not key or key == "__all__":
            return True
        if key == "__none__":
            return not category
        return category == key

    def apply_category_filter(self, update_count=True):
        filter_key = self._current_filter()
        total = self.list.count()
        shown = 0
        for i in range(total):
            item = self.list.item(i)
            visible = self._matches_filter(item, filter_key)
            item.setHidden(not visible)
            if visible:
                shown += 1
        if update_count:
            self._update_view_count()

    def apply_item_filter(self, item):
        item.setHidden(not self._matches_filter(item))

    def update_item_category(self, path, category):
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(Qt.UserRole) != path:
                continue
            base = str(item.data(Qt.UserRole + 2) or "")
            category = (category or "").strip()
            item.setData(Qt.UserRole + 1, category)
            text = base
            if category:
                text = (text + "\n分类：%s" % category) if text else ("分类：%s" % category)
            item.setText(text)
            item.setToolTip("%s\n分类：%s" % (path, category or "未分类"))
            self.apply_item_filter(item)
            return

    def rename_category_name(self, old, new):
        old = (old or "").strip()
        new = (new or "").strip()
        if old and new and old in self._category_names:
            self._category_names[self._category_names.index(old)] = new
            self._category_names = list(dict.fromkeys(self._category_names))
            self._save_names()

    def remove_category_name(self, name):
        name = (name or "").strip()
        if name in self._category_names:
            self._category_names.remove(name)
            self._save_names()

    def _open_category_menu(self):
        menu = QMenu(self)
        item = self.list.currentItem()
        path = item.data(Qt.UserRole) if item is not None else ""
        if path == "__cat__":
            path = ""
        if path:
            assign = menu.addMenu("设置选中书分类")
            assign.addAction("未分类", lambda: self._assign_category(path, ""))
            for name in self._category_names:
                assign.addAction(
                    name, lambda n=name: self._assign_category(path, n))
            assign.addSeparator()
            assign.addAction(
                "新建分类…", lambda: self._assign_new_category(path))
            menu.addSeparator()
        menu.addAction("新建分类…", self._create_category)
        menu.addAction("分类管理…", self._manage_categories)
        menu.exec(self.category_btn.mapToGlobal(
            QPoint(0, self.category_btn.height())))

    def _create_category(self):
        text, ok = QInputDialog.getText(self, "新建分类", "分类名称：")
        name = (text or "").strip()
        if ok and name:
            self._ensure_category(name)
            self.refresh_categories(self._entries)

    def _assign_category(self, path, category):
        category = (category or "").strip()
        if category:
            self._ensure_category(category)
        self.category_changed.emit(path, category)

    def _assign_new_category(self, path):
        text, ok = QInputDialog.getText(self, "新建分类", "分类名称：")
        name = (text or "").strip()
        if ok and name:
            self._assign_category(path, name)

    def _build_item_menu(self, path):
        menu = QMenu(self)
        assign = menu.addMenu("设置分类")
        assign.addAction("未分类", lambda: self._assign_category(path, ""))
        for name in self._category_names:
            assign.addAction(name, lambda n=name: self._assign_category(path, n))
        assign.addSeparator()
        assign.addAction("新建分类…", lambda: self._assign_new_category(path))
        menu.addAction("分类管理…", self._manage_categories)
        menu.addSeparator()
        menu.addAction("打开书籍详情", lambda: self.open_book.emit(path))
        menu.addAction("更新后续章节", lambda: self.update_requested.emit(path))
        menu.addSeparator()
        menu.addAction("删除小说…", lambda: self.delete_requested.emit(path))
        return menu

    def _show_item_menu(self, pos):
        item = self.list.itemAt(pos)
        if item is None:
            return
        self.list.setCurrentItem(item)
        path = item.data(Qt.UserRole)
        if not path:
            return
        menu = self._build_item_menu(path)
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def _manage_categories(self):
        dlg = ShelfCategoryDialog(self._category_names, self)
        if dlg.exec() != QDialog.Accepted:
            return
        for op, old, new in dlg.operations:
            if op == "rename":
                self.category_renamed.emit(old, new)
            elif op == "delete":
                self.category_deleted.emit(old)
        self._category_names = list(dlg.names)
        self._save_names()
        self.refresh_categories(self._entries)

    # ---------- 原有书架操作 ----------

    def _confirm_clear_cache(self):
        if QMessageBox.question(
                self, "清空缓存",
                "将删除全部书架扫描缓存、封面缓存和已抓取的目录缓存，"
                "下次扫描会重新生成。\n\n"
                "不会删除书籍、分类或阅读进度。是否继续？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        self.clear_cache.emit()

    def _choose_folder(self):
        current = SETTINGS.value("shelf/folder", "", type=str)
        folder = QFileDialog.getExistingDirectory(self, "选择书架文件夹", current)
        if folder:
            SETTINGS.setValue("shelf/folder", folder)
            self.folder_changed.emit()

    def _open_net_search(self):
        # 交给主窗口统一管理：单实例、非模态，便于老板键连它一起隐藏/恢复
        win = self.window()
        if hasattr(win, "open_net_search"):
            win.open_net_search()
            return
        source = SETTINGS.value("cfg/book_source", "bqg9", type=str)
        dlg = OnlineSearchDialog(self, source)
        dlg.exec()

    def _on_double_click(self, item):
        path = item.data(Qt.UserRole)
        if path:
            self.open_book.emit(path)
