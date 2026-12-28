"""主窗口的书架联动（扫描 / 分类 / 清缓存 / 删除书籍）。"""

import json
import os
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QListWidgetItem, QMessageBox
from ..book_delete import clean_book_settings, delete_book_files
from ..config import WELCOME
from ..logs import log_note
from ..settings import SETTINGS
from ..threads import ShelfScanThread, _orphan_qthread
from ..utils import (
    clear_shelf_caches, load_book_meta, make_cover, safe_key, save_book_shelf_category,
    scan_shelf_files)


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

    # ---------- 删除小说 ----------

    @staticmethod
    def _same_book_path(a, b):
        try:
            return bool(a) and bool(b) and (
                os.path.normcase(os.path.abspath(str(a)))
                == os.path.normcase(os.path.abspath(str(b))))
        except Exception:
            return False

    def _book_busy_for_delete(self, path):
        thread = getattr(self, "_book_update_thread", None)
        up_path = getattr(self, "_book_update_path", "")
        if thread is not None and up_path and self._same_book_path(up_path, path):
            self.toast.show_message("这本书正在更新章节，请等更新结束后再删除")
            return True
        dlg = getattr(self, "_net_dialog", None)
        if dlg is not None and self._dialog_downloads_book(dlg, path):
            self.toast.show_message("这本书正在下载，请先取消下载再删除")
            return True
        return False

    def _dialog_downloads_book(self, dlg, path):
        job = getattr(dlg, "active_job", None) or {}
        if getattr(dlg, "download_thread", None) is not None:
            if self._same_book_path(job.get("path", ""), path) or self._same_book_path(
                    getattr(dlg, "_download_path", ""), path):
                return True
        if getattr(dlg, "_missing_thread", None) is not None:
            if self._same_book_path(getattr(dlg, "_missing_dest", ""), path):
                return True
        for queued in getattr(dlg, "download_queue", []) or []:
            if self._same_book_path((queued or {}).get("path", ""), path):
                return True
        return False

    def _book_title_for_delete(self, path):
        try:
            meta = load_book_meta(path)
        except Exception:
            meta = {}
        title = str(meta.get("title") or "").strip()
        if not title:
            title = os.path.splitext(os.path.basename(path))[0]
        return title

    def _confirm_delete_book(self, title, path):
        answer = QMessageBox.question(
            self, "删除小说",
            "确定删除《%s》吗？\n\n"
            "文件将从磁盘永久删除（不会进入回收站）：\n%s\n\n"
            "这本书的阅读进度、书签、分类信息和更新断点也会一并清除。"
            % (title, path),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes

    def delete_book(self, path):
        """删除一本书：删文件 + 清元数据/阅读记录，并刷新书架和详情页。"""
        path = str(path or "")
        if not path:
            return False
        if not os.path.isfile(path):
            self.toast.show_message("文件不存在，可能已被删除或移动")
            self.build_shelf()
            return False
        if os.path.splitext(path)[1].lower() not in (".txt", ".epub"):
            self.toast.show_message("只能删除 TXT / EPUB 书籍文件")
            return False
        if self._book_busy_for_delete(path):
            return False
        title = self._book_title_for_delete(path)
        if not self._confirm_delete_book(title, path):
            return False

        removed, failed = delete_book_files(path)
        main_failed = [msg for p, msg in failed
                       if self._same_book_path(p, path)]
        if main_failed:
            QMessageBox.warning(
                self, "删除失败",
                "无法删除《%s》：\n%s\n\n可能是文件正被其它程序占用，请关闭后重试。"
                % (title, main_failed[0]))
            return False
        if failed:
            log_note("删除《%s》时有 %d 个附属文件没删掉：%s"
                     % (title, len(failed), failed[:3]))
        clean_book_settings(path)
        self._forget_deleted_book(path)
        self.toast.show_message("已删除《%s》" % title, 3000)
        log_note("已删除书籍：%s" % path)
        return True

    def _forget_deleted_book(self, path):
        current = getattr(self, "book", None)
        if current is not None and self._same_book_path(current.path, path):
            self._clear_current_book_view()

        detail = self.side_panel.detail_page
        if self._same_book_path(getattr(detail, "path", ""), path):
            detail.clear_book()
            self._detail_path = ""
            panel_showing_detail = (
                self.side_panel.isVisible()
                and getattr(self.side_panel, "current_name", "") == "detail")
            if panel_showing_detail:
                if getattr(self, "_detail_from_shelf", False):
                    self._restore_shelf_filter(
                        getattr(self, "_detail_return_filter", ""))
                else:
                    self.side_panel.hide()

        self.build_recent()
        self.build_shelf()

    def _clear_current_book_view(self):
        """正在阅读的书被删除后，把阅读区恢复到未打开书本的状态。"""
        self.progress_save_timer.stop()
        self.toc_refresh_timer.stop()
        self.style_restore_timer.stop()
        self._cancel_style_restore()
        self.book = None
        self.bookmarks = []
        self._window_start_pos = 0
        self._window_end_pos = 0
        self._window_start_seg = 0
        self._window_end_seg = 0
        self._toc_current_idx = -1
        self._saved_title = "Microsoft Word - 文档1"
        if not self.is_camouflage():
            self.setWindowTitle(self._saved_title)
        self.reader.setPlainText(WELCOME)
        if self.search_bar.isVisible():
            self.search_bar.edit.clear()
            self.search_bar.set_count(0, 0)
        self.top_bar.title_label.setText("未打开书籍")
        self.top_bar.btn_detail.setVisible(False)
        self.side_panel.toc_list.clear()
        self.side_panel.bookmark_list.clear()
        self.bottom_bar.chapter_label.setText("")
        self.bottom_bar.progress_label.setText("0%")
        self.bottom_bar.progress_slider.blockSignals(True)
        self.bottom_bar.progress_slider.setValue(0)
        self.bottom_bar.progress_slider.blockSignals(False)
