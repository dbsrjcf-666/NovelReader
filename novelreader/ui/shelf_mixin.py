"""主窗口的书架联动（扫描 / 分类 / 清缓存）。"""

import json
import os
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QListWidgetItem
from ..settings import SETTINGS
from ..threads import ShelfScanThread, _orphan_qthread
from ..utils import (
    clear_shelf_caches, make_cover, safe_key, save_book_shelf_category, scan_shelf_files)


class ShelfMixin:
    """主窗口的书架联动（扫描 / 分类 / 清缓存）。"""

    def scan_shelf_folder(self, folder, max_files=500):
        return scan_shelf_files(folder, max_files)

    def build_shelf(self):
        sp = self.side_panel.shelf_page
        folder = SETTINGS.value("shelf/folder", "", type=str)
        self._shelf_scan_seq += 1
        seq = self._shelf_scan_seq
        self._shelf_populate_seq = seq
        sp.list.clear()
        self._shelf_entries = []

        old = self._shelf_scan_thread
        if old is not None and old.isRunning():
            old.cancel()
            self._shelf_scan_thread = None
            _orphan_qthread(old, 200)

        if folder:
            sp.folder_label.setText("文件夹：%s" % folder)
        else:
            sp.folder_label.setText("未设置文件夹")

        if not folder or not os.path.isdir(folder):
            sp.count_label.setText("未设置文件夹" if not folder else "文件夹不可用")
            return

        sp.count_label.setText("正在扫描书架…")
        thread = ShelfScanThread(folder, seq, 500, self)
        thread.done.connect(self._on_shelf_scan_done)
        thread.finished.connect(lambda t=thread: self._on_shelf_thread_finished(t))
        self._shelf_scan_thread = thread
        thread.start()

    def _on_shelf_thread_finished(self, thread):
        if self._shelf_scan_thread is thread:
            self._shelf_scan_thread = None

    def _stop_shelf_scan(self):
        thread = self._shelf_scan_thread
        self._shelf_scan_thread = None
        if thread is None:
            return
        thread.cancel()
        _orphan_qthread(thread, 1200)

    def _on_shelf_scan_done(self, seq, entries):
        if seq != self._shelf_scan_seq:
            return
        self._shelf_entries = entries
        self._shelf_populate_seq = seq
        sp = self.side_panel.shelf_page
        sp.refresh_categories(entries)
        if not entries:
            folder = SETTINGS.value("shelf/folder", "", type=str)
            sp.count_label.setText("没有找到 TXT / EPUB 文件" if folder else "未设置文件夹")
            return
        sp.count_label.setText("正在加载 0 / %d…" % len(entries))

        saved_order = []
        try:
            saved_order = json.loads(SETTINGS.value("shelf/order", "[]"))
        except Exception:
            pass
        by_path = {e["path"]: e for e in entries}
        ordered = []
        for p in saved_order:
            if p in by_path:
                ordered.append(by_path.pop(p))
        ordered.extend(by_path.values())
        self._shelf_ordered_entries = ordered
        self._shelf_populate_index = 0
        QTimer.singleShot(0, lambda: self._populate_shelf_batch(seq))

    def _populate_shelf_batch(self, seq):
        if seq != self._shelf_populate_seq:
            return
        sp = self.side_panel.shelf_page
        ordered = getattr(self, "_shelf_ordered_entries", [])
        start = self._shelf_populate_index
        end = min(len(ordered), start + 30)
        for entry in ordered[start:end]:
            path = entry["path"]
            title = entry.get("title") or os.path.basename(path)
            author = entry.get("author", "")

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
            category = str(entry.get("category") or "").strip()
            base_text = "\n".join(lines)
            if category:
                lines.append("分类：%s" % category)

            item = QListWidgetItem("\n".join(lines))
            item.setData(Qt.UserRole, path)
            item.setData(Qt.UserRole + 1, category)
            item.setData(Qt.UserRole + 2, base_text)
            item.setToolTip("%s\n分类：%s" % (path, category or "未分类"))
            pix = QPixmap()
            if entry.get("cover") and pix.loadFromData(entry["cover"], "PNG"):
                icon = QIcon(pix)
            else:
                icon = QIcon(make_cover(title, 72, 100))
            item.setIcon(icon)
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            sp.list.addItem(item)
            sp.apply_item_filter(item)

        self._shelf_populate_index = end
        if end < len(ordered):
            sp.count_label.setText("正在加载 %d / %d…" % (end, len(ordered)))
            QTimer.singleShot(0, lambda: self._populate_shelf_batch(seq))
        else:
            sp.refresh_categories(self._shelf_entries)

    def set_shelf_category(self, path, category):
        category = (category or "").strip()
        save_book_shelf_category(path, category)
        for entry in self._shelf_entries:
            if entry.get("path") == path:
                entry["category"] = category
                break
        sp = self.side_panel.shelf_page
        sp.update_item_category(path, category)
        sp.refresh_categories(self._shelf_entries)

    def rename_shelf_category(self, old, new):
        old = (old or "").strip()
        new = (new or "").strip()
        if not old or not new or old == new:
            return
        self.side_panel.shelf_page.rename_category_name(old, new)
        for entry in self._shelf_entries:
            if str(entry.get("category") or "").strip() == old:
                entry["category"] = new
                save_book_shelf_category(entry["path"], new)
        sp = self.side_panel.shelf_page
        for i in range(sp.list.count()):
            item = sp.list.item(i)
            if str(item.data(Qt.UserRole + 1) or "").strip() == old:
                sp.update_item_category(item.data(Qt.UserRole), new)
        sp.refresh_categories(self._shelf_entries)

    def delete_shelf_category(self, name):
        name = (name or "").strip()
        if not name:
            return
        self.side_panel.shelf_page.remove_category_name(name)
        for entry in self._shelf_entries:
            if str(entry.get("category") or "").strip() == name:
                entry["category"] = ""
                save_book_shelf_category(entry["path"], "")
        sp = self.side_panel.shelf_page
        for i in range(sp.list.count()):
            item = sp.list.item(i)
            if str(item.data(Qt.UserRole + 1) or "").strip() == name:
                sp.update_item_category(item.data(Qt.UserRole), "")
        sp.refresh_categories(self._shelf_entries)

    def clear_shelf_cache(self):
        folder = SETTINGS.value("shelf/folder", "", type=str)
        if not folder:
            self.toast.show_message("还没有设置书架文件夹")
            return
        self._stop_shelf_scan()
        removed = clear_shelf_caches(folder)
        self.toast.show_message(
            "已清空缓存（%d 个封面文件），正在重新扫描…" % removed, 3000)
        self.build_shelf()
