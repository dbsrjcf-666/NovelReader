"""主窗口的连载更新逻辑：详情页 / 书架菜单「更新后续章节」只补新增章节。"""

import os
from PySide6.QtWidgets import QMessageBox
from ..book import Book
from ..logs import log_note
from ..threads import BookUpdateThread, source_for_book_url
from ..utils import load_book_meta


class BookUpdateMixin:
    """给已下载的连载书做增量更新（只抓线上新增章节，追加到本地 TXT 末尾）。"""

    def update_current_book(self):
        """命令面板用：更新当前正在读的这本书。"""
        if not getattr(self, "book", None):
            self.toast.show_message("先打开一本书")
            return
        self.check_book_update(self.book.path)

    def check_book_update(self, path):
        path = str(path or "")
        if not path or not os.path.isfile(path):
            self.toast.show_message("找不到这本书的文件")
            return
        if getattr(self, "_book_update_thread", None) is not None:
            self.toast.show_message("正在更新另一本书，请稍候…")
            return
        meta = load_book_meta(path)
        book_url = str(meta.get("book_url") or "")
        if not book_url:
            self.toast.show_message("这本书没有记录书源地址，无法检查更新")
            return
        if os.path.splitext(path)[1].lower() != ".txt":
            self.toast.show_message("只有下载的 TXT 支持按章追加更新")
            return
        source = source_for_book_url(book_url, meta)
        if source is None:
            self.toast.show_message("找不到对应的书源（可能已在 sources.json 里停用）")
            return
        if getattr(source, "supports_direct_download", False):
            self.toast.show_message("%s 是整本文件型书源，不支持按章更新" % source.name)
            return

        self._book_update_path = path
        page = self.side_panel.detail_page
        if self._update_page_matches(path):
            page.set_update_busy(True, "正在检查…")
        title = str(meta.get("title") or os.path.splitext(os.path.basename(path))[0])
        self.toast.show_message("正在检查《%s》有没有新章节…" % title)
        log_note("开始检查连载更新：%s（%s）" % (os.path.basename(path), source.name))
        thread = BookUpdateThread(path, source, book_url, self, meta=meta)
        thread.progress.connect(self._on_book_update_progress)
        thread.done.connect(self._on_book_update_done)
        self._book_update_thread = thread
        thread.start()

    def _update_page_matches(self, path):
        page = self.side_panel.detail_page
        try:
            return bool(path) and bool(getattr(page, "path", "")) and (
                os.path.abspath(page.path) == os.path.abspath(path))
        except Exception:
            return False

    def _on_book_update_progress(self, done, total, message):
        path = getattr(self, "_book_update_path", "")
        if not self._update_page_matches(path):
            return
        page = self.side_panel.detail_page
        if total > 0:
            page.set_update_busy(True, "更新中 %d/%d…" % (done, total))
        elif message:
            page.set_update_busy(True, message if len(message) <= 12
                                 else message[:12] + "…")

    def _on_book_update_done(self, ok, message, added):
        thread = getattr(self, "_book_update_thread", None)
        self._book_update_thread = None
        delta = 0
        if thread is not None:
            delta = int(getattr(thread, "header_delta", 0) or 0)
            try:
                thread.wait(500)
            except Exception:
                pass
        path = getattr(self, "_book_update_path", "")
        self._book_update_path = ""
        log_note("连载更新结束（%s）：%s" % (os.path.basename(path), message))
        if path and self._update_page_matches(path):
            self.side_panel.detail_page.set_update_busy(False)
        if not ok:
            QMessageBox.warning(self, "更新章节", message or "更新失败")
            return
        added = int(added or 0)
        if added <= 0:
            self.toast.show_message(message, 3000)
            return

        current = getattr(self, "book", None)
        same_current = bool(current and path and
                            os.path.abspath(current.path) == os.path.abspath(path))
        pos = None
        if same_current:
            try:
                pos = max(0, int(self._current_abs_pos()) + delta)
            except Exception:
                pos = None
        new_book = None
        try:
            new_book = Book(path, encoding=self.cfg.get("file_encoding"))
        except Exception:
            new_book = None
        if same_current and new_book is not None:
            self.open_book(path, start_pos=pos, preloaded=new_book)
        elif self._update_page_matches(path) and new_book is not None:
            self.side_panel.detail_page.set_book(new_book, path, is_current=False)
        self.toast.show_message(message, 4000)
