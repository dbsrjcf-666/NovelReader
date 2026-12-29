"""书源域名编辑对话框：增删候选域名、调整主域名/镜像顺序。"""

from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QMessageBox, QPushButton,
                               QVBoxLayout)
from ..sources import _clean_home_url, _dedupe_homes, _same_base


class SourceHomesDialog(QDialog):
    """编辑一个书源的候选域名：第一项是主域名，其余是镜像备选。"""

    def __init__(self, source_name, homes, parent=None):
        super().__init__(parent)
        self.setWindowTitle("编辑域名 - %s" % (source_name or "书源"))
        self.setObjectName("SourceHomesDialog")
        self.setMinimumSize(460, 380)

        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        tip = QLabel(
            "第一项是主域名，其余是镜像备选：主域名打不开时自动切换镜像，并记住能用的那个。\n"
            "地址要以 http:// 或 https:// 开头；保存后立即生效（写进 sources.json）。", self)
        tip.setWordWrap(True)
        tip.setObjectName("DetailMeta")
        lay.addWidget(tip)

        self.list = QListWidget(self)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.list.currentRowChanged.connect(self._refresh_hint)
        lay.addWidget(self.list, 1)

        self.hint = QLabel("", self)
        self.hint.setObjectName("DetailMeta")
        lay.addWidget(self.hint)

        edit_row = QHBoxLayout()
        edit_row.setSpacing(6)
        self.url_edit = QLineEdit(self)
        self.url_edit.setPlaceholderText("https://example.com")
        self.url_edit.returnPressed.connect(self._add)
        add_btn = QPushButton("添加", self)
        add_btn.clicked.connect(self._add)
        edit_row.addWidget(self.url_edit, 1)
        edit_row.addWidget(add_btn)
        lay.addLayout(edit_row)

        op_row = QHBoxLayout()
        op_row.setSpacing(6)
        up_btn = QPushButton("上移", self)
        down_btn = QPushButton("下移", self)
        del_btn = QPushButton("删除", self)
        up_btn.clicked.connect(lambda: self._move(-1))
        down_btn.clicked.connect(lambda: self._move(1))
        del_btn.clicked.connect(self._remove)
        op_row.addWidget(up_btn)
        op_row.addWidget(down_btn)
        op_row.addWidget(del_btn)
        op_row.addStretch(1)
        lay.addLayout(op_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_row.addStretch(1)
        cancel_btn = QPushButton("取消", self)
        ok_btn = QPushButton("保存", self)
        ok_btn.setObjectName("PrimaryBtn")
        ok_btn.setDefault(True)
        cancel_btn.clicked.connect(self.reject)
        ok_btn.clicked.connect(self._on_accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        lay.addLayout(btn_row)

        self._set_homes(homes)

    # ---- 列表操作 ----

    def _set_homes(self, homes):
        self.list.clear()
        for url in _dedupe_homes(homes):
            self.list.addItem(url)
        if self.list.count():
            self.list.setCurrentRow(0)
        self._refresh_hint()

    def _refresh_hint(self):
        row = self.list.currentRow()
        if row < 0:
            self.hint.setText("至少要有 1 个域名。")
        elif row == 0:
            self.hint.setText("当前选中：主域名（其余项作为镜像备选）")
        else:
            self.hint.setText("当前选中：第 %d 个镜像备选" % row)

    def _add(self):
        url = _clean_home_url(self.url_edit.text())
        if not url:
            QMessageBox.warning(self, "添加域名",
                                "请输入以 http:// 或 https:// 开头的完整网址。")
            return
        for i in range(self.list.count()):
            if _same_base(self.list.item(i).text(), url):
                QMessageBox.information(self, "添加域名", "这个域名已经在列表里了：\n%s" % url)
                return
        self.list.addItem(url)
        self.list.setCurrentRow(self.list.count() - 1)
        self.url_edit.clear()
        self._refresh_hint()

    def _remove(self):
        row = self.list.currentRow()
        if row < 0:
            return
        if self.list.count() <= 1:
            QMessageBox.information(self, "删除域名", "至少要保留 1 个域名。")
            return
        item = self.list.takeItem(row)
        self.list.setCurrentRow(min(row, self.list.count() - 1))
        self._refresh_hint()
        del item

    def _move(self, delta):
        row = self.list.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)
        self._refresh_hint()

    def homes(self):
        return [self.list.item(i).text() for i in range(self.list.count())]

    def _on_accept(self):
        if not self.homes():
            QMessageBox.warning(self, "编辑域名", "至少要保留 1 个域名。")
            return
        self.accept()
