"""主窗口：阅读器宿主、快捷键、隐身、纯净模式、书架联动、更新提示。"""

import bisect
import json
import os
import sys
import time
from PySide6.QtCore import QEvent, QPoint, QProcess, QRect, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QCursor, QDesktopServices, QGuiApplication, QIcon, QKeySequence, QPixmap, QShortcut, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QListWidgetItem, QMessageBox, QProgressDialog, QTextEdit, QWidget
from .. import APP_NAME, APP_VERSION, UPDATE_RELEASES_URL
from ..book import Book
from ..config import DEFAULT_H, DEFAULT_W, MIN_H, MIN_W, WELCOME, load_cfg, save_cfg
from ..hotkeys import HAS_KEYBOARD, keyboard
from ..logs import log_note
from ..paths import _app_data_dir
from ..settings import SETTINGS
from ..sources import enabled_sources, get_source, source_short_name
from ..themes import THEMES, compute_bg, compute_fg, theme_qss
from ..threads import (ShelfScanThread, SourceProbeAllThread, UpdateCheckThread,
                       UpdateDownloadThread, _orphan_qthread, load_source_health,
                       save_source_health_item)
from ..update import pick_update_asset, replace_executable
from .detail_page import FirstRunDialog
from .net_search import OnlineSearchDialog
from .side_panel import SidePanel
from .widgets import BottomBar, CommandPalette, OverlayBar, ReaderView, ResizeHandle, SearchBar, ShortcutsDialog, Toast
from ..utils import clear_shelf_caches, make_cover, safe_key, save_book_shelf_category, scan_shelf_files

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class MainWindow(QWidget):
    global_toggle_signal = Signal()
    global_camo_signal = Signal()

    TOP_HOT_PX = 60
    BOTTOM_HOT_PX = 70
    EDGE_PX = 8
    CORNER_PX = 10

    # 分窗口渲染：只把当前阅读位置附近的若干“段”放进 QTextDocument。
    # 普通书里一段=一章（8 章通常只有几万字）；没有章节标记或单章超长时，
    # Book 会按字数切段，保证窗口大小始终有上限。
    WINDOW_SEGMENTS = 8
    WINDOW_EDGE_SEGMENTS = 4
    WINDOW_SHIFT_COOLDOWN = 0.5

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Microsoft Word - 文档1")
        # WindowMinimizeButtonHint 在 Windows 上会补上 WS_MINIMIZEBOX，
        # 这是“点击任务栏图标最小化”的前提；FramelessWindowHint 仍保持无边框外观。
        self.setWindowFlags(
            Qt.Window
            | Qt.FramelessWindowHint
            | Qt.WindowMinimizeButtonHint
            | Qt.WindowStaysOnTopHint
            | Qt.NoDropShadowWindowHint
        )
        self.setMinimumSize(MIN_W, MIN_H)
        self.setAcceptDrops(True)

        self.cfg = load_cfg()
        self.book = None
        self.bookmarks = []
        self._slider_drag = False
        self._slider_pending = 0
        self._window_start_seg = 0
        self._window_end_seg = 0
        self._window_start_pos = 0
        self._window_end_pos = 0
        self._window_loading = False
        self._window_shift_until = 0.0
        self._window_seq = 0
        self._toc_current_idx = -1
        self._shortcuts = []
        self._camouflage = False
        self._stealth_armed = False
        self._stealth_hidden = False
        self._stealth_rects = []
        self._saved_title = "Microsoft Word - 文档1"
        self._drag_start = None
        self._resize_anchor_pos = None
        self._resize_seq = 0
        self._hotkeys = []
        self._hotkey_error = ""
        self._active_theme = None
        self._net_dialog = None
        self._detail_path = ""
        self._detail_from_shelf = False
        self._detail_return_filter = ""
        self._hidden_aux = []
        self._shelf_scan_thread = None
        self._shelf_scan_seq = 0
        self._shelf_entries = []
        self._shelf_populate_seq = 0
        self._shelf_orphan_threads = []

        self.reader = ReaderView(self)
        self.reader.setGeometry(0, 0, self.width(), self.height())
        self.reader.setPlainText(WELCOME)

        self.top_bar = OverlayBar(self)
        self.bottom_bar = BottomBar(self)
        self.search_bar = SearchBar(self)
        self.search_hl_timer = QTimer(self)
        self.search_hl_timer.setSingleShot(True)
        self.search_hl_timer.setInterval(180)
        self.search_hl_timer.timeout.connect(self._refresh_search_highlights)
        self.side_panel = SidePanel(self)
        self.toast = Toast(self)

        self.handles = []
        for edges in ("left", "right", "top", "bottom",
                      "top-left", "top-right", "bottom-left", "bottom-right"):
            self.handles.append(ResizeHandle(self, edges))

        self.scrollbar_timer = QTimer(self)
        self.scrollbar_timer.setSingleShot(True)
        self.scrollbar_timer.timeout.connect(self._hide_scrollbar)

        # 滚动停止 2 秒后落盘；切章、关闭窗口时再立即补存
        self.progress_save_timer = QTimer(self)
        self.progress_save_timer.setSingleShot(True)
        self.progress_save_timer.setInterval(2000)
        self.progress_save_timer.timeout.connect(self.save_progress)

        # 字体/行距重排会改变滚动条像素位置；先记住绝对位置，等重排稳定后再对齐
        self._style_anchor_abs = None
        self._style_loading = False
        self._style_generation = 0
        self._applied_layout = None
        self.style_restore_timer = QTimer(self)
        self.style_restore_timer.setSingleShot(True)
        self.style_restore_timer.setInterval(250)
        self.style_restore_timer.timeout.connect(self._finish_style_restore)

        self.geometry_timer = QTimer(self)
        self.geometry_timer.setSingleShot(True)
        self.geometry_timer.setInterval(400)
        self.geometry_timer.timeout.connect(self._save_geometry)

        # 设置变更（拖滑块/改字号）时防抖落盘：界面即时生效，但 400ms 内只写一次文件
        self.cfg_save_timer = QTimer(self)
        self.cfg_save_timer.setSingleShot(True)
        self.cfg_save_timer.setInterval(400)
        self.cfg_save_timer.timeout.connect(self._flush_cfg_save)

        self.toc_refresh_timer = QTimer(self)
        self.toc_refresh_timer.setSingleShot(True)
        self.toc_refresh_timer.setInterval(1000)
        self.toc_refresh_timer.timeout.connect(self._refresh_toc_if_visible)

        self.hover_timer = QTimer(self)
        self.hover_timer.setInterval(80)
        self.hover_timer.timeout.connect(self._update_overlays)
        self.hover_timer.start()

        # 隐身模式：与悬浮栏/纯净模式的计时器独立，开启设置后才启动
        self.stealth_timer = QTimer(self)
        self.stealth_timer.setInterval(120)
        self.stealth_timer.timeout.connect(self._check_stealth_hide)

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

        self.build_recent()

        self.top_bar.hide()
        self.bottom_bar.hide()
        self.side_panel.hide()
        self.search_bar.hide()

        folder = SETTINGS.value("shelf/folder", "", type=str)
        if folder and os.path.isdir(folder):
            self.show_panel("shelf")

        self.global_toggle_signal.connect(self.toggle_visibility)
        self.global_camo_signal.connect(self.toggle_camouflage)
        self.setup_global_hotkey()
        self._apply_stealth_setting()

        if not HAS_KEYBOARD:
            QTimer.singleShot(800, self._notify_missing_keyboard)

    def _notify_missing_keyboard(self):
        """说明“哪个解释器没装”。

        常见情况：系统 Python 里装过 keyboard，但程序实际跑在项目 .venv 里，
        venv 默认不继承全局 site-packages，所以看起来像“以前装了现在没了”。
        """
        log_note("keyboard 库不可用，当前解释器：%s" % sys.executable)
        self.toast.show_message(
            "全局快捷键不可用：当前解释器没装 keyboard（%s）\n"
            "Ctrl+K 命令面板 → “全局快捷键状态”可查看解决办法" % sys.executable,
            6000)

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

    def restore_from_second_instance(self):
        """第二个实例启动时，把已经在跑的窗口唤回前台（含网络搜书窗）。"""
        self._stealth_hidden = False
        self._stealth_rects = []
        if not self.isVisible():
            self.show()
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
            self.showNormal()
        self.ensure_visible()
        self.raise_()
        self.activateWindow()
        dlg = self._net_dialog
        if dlg is not None:
            try:
                if dlg.isMinimized():
                    dlg.showNormal()
                dlg.show()
                dlg.raise_()
            except RuntimeError:
                self._net_dialog = None

    def _panel_width(self):
        try:
            want = int(self.cfg.get("panel_width", 0))
        except Exception:
            want = 0
        if want <= 0:
            # 自动：跟随窗口宽度，太窄时收缩
            return max(300, min(460, self.width() - 180))
        return max(280, min(620, self.width() - 180, want))

    def _theme_with_brightness(self, base):
        theme = dict(base)
        fg = compute_fg(theme, self.cfg.get("text_brightness", 50))
        theme["fg"] = fg.name()
        bg = compute_bg(theme, self.cfg.get("bg_purity", 0))
        theme["bg"] = bg.name()
        return theme

    def _pure_theme(self):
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
        self.reader.user_scrolled.connect(self._on_user_scroll)
        self.reader.verticalScrollBar().actionTriggered.connect(
            lambda _action: self._on_user_scroll(0))
        self.reader.verticalScrollBar().sliderMoved.connect(
            lambda _value: self._on_user_scroll(0))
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
        self.side_panel.settings_page.reload_requested.connect(self.reload_current_book)
        self.side_panel.settings_page.about_requested.connect(self.show_about)
        self.side_panel.settings_page.update_requested.connect(
            lambda: self.start_update_check(silent=False))

        sp = self.side_panel.shelf_page
        sp.folder_changed.connect(self.build_shelf)
        sp.rescan.connect(self.build_shelf)
        sp.open_book.connect(
            lambda path: self.show_book_detail(path, from_shelf=True))
        sp.category_changed.connect(self.set_shelf_category)
        sp.category_renamed.connect(self.rename_shelf_category)
        sp.category_deleted.connect(self.delete_shelf_category)
        sp.clear_cache.connect(self.clear_shelf_cache)
        self.side_panel.detail_page.action_requested.connect(self._on_detail_start)
        self.side_panel.detail_page.back_requested.connect(self._on_detail_back)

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
        # 没有 keyboard 库时，至少保证窗口在本程序前台（含网络搜书窗口）时热键可用
        if not HAS_KEYBOARD:
            sc("Ctrl+Shift+H", self.toggle_visibility, app=True)
            sc("Ctrl+Shift+J", self.toggle_camouflage, app=True)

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

    def _schedule_progress_save(self):
        if self.book:
            self.progress_save_timer.start()

    def _on_scroll(self):
        if self._window_loading:
            return
        self._schedule_progress_save()
        if self.is_camouflage():
            return
        self.reader.set_scrollbar_visible(True)
        self.scrollbar_timer.start(1200)

    def _on_user_scroll(self, direction=0):
        """只在用户滚轮/拖滚动条时换窗；程序重排触发的 setValue 不换。"""
        if self._window_loading:
            return
        self._cancel_style_restore()
        self._maybe_shift_window(direction)

    def _hide_scrollbar(self):
        self.reader.set_scrollbar_visible(False)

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
        lines.append("当前解释器：%s" % sys.executable)
        lines.append("已注册热键：%d 个" % len(self._hotkeys))
        if self._hotkey_error:
            lines.append("最近错误：%s" % self._hotkey_error)
        lines.append("")
        if not HAS_KEYBOARD:
            # venv 不继承全局 site-packages，装在别处的 keyboard 在这里看不到
            lines.append("解决办法：给当前解释器装库，然后重启本程序：")
            lines.append("\"%s\" -m pip install keyboard" % sys.executable)
            lines.append("（若你确定装过，多半是装到了另一个 Python 环境里，"
                         "上面的路径就是本程序实际使用的环境）")
            lines.append("")
        lines.append("如果热键无效，请检查：")
        lines.append("1. 终端是否以管理员身份运行")
        lines.append("2. 输入法是否切换到英文")
        lines.append("3. 杀毒软件是否拦截键盘钩子")
        lines.append("4. 是否有其他软件占用 Ctrl+Shift+H / J")
        QMessageBox.information(self, "全局快捷键状态", "\n".join(lines))

    def _global_toggle_visibility(self):
        self.global_toggle_signal.emit()

    def _global_toggle_camo(self):
        self.global_camo_signal.emit()

    def open_net_search(self):
        """打开网络搜书（单实例、非模态）：老板键可连同它一起隐藏，下载不中断。"""
        if not self.isVisible():
            return  # 老板键隐藏期间不要把窗口又弹出来
        if self._net_dialog is None:
            source = SETTINGS.value("cfg/book_source", "bqg9", type=str)
            # 不设 owner：Windows 上被 owner 拥有的窗口没有任务栏按钮，
            # 最小化会缩成悬在桌面上的小条；独立顶层窗口才能正常最小化到任务栏。
            dlg = OnlineSearchDialog(None, source)
            dlg._owner_window = self
            dlg.setModal(False)
            # 用普通顶层 Window（不是 Dialog）：Windows 才会给任务栏按钮，最小化不会缩成小条；
            # 主窗口置顶，所以这里也置顶，避免被压在下面。
            dlg.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                               | Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint
                               | Qt.WindowStaysOnTopHint)
            dlg.setAttribute(Qt.WA_DeleteOnClose, True)
            dlg.finished.connect(lambda *_: setattr(self, "_net_dialog", None))
            self._net_dialog = dlg
        dlg = self._net_dialog
        if dlg.isMinimized():
            dlg.setWindowState(dlg.windowState() & ~Qt.WindowMinimized)
            dlg.showNormal()
        else:
            dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _visible_top_windows(self):
        """本程序当前可见的独立窗口（不包含主窗口自身）。"""
        out = []
        for w in QApplication.topLevelWidgets():
            if w is self or not w.isWindow():
                continue
            if (int(w.windowType()) & 0xFF) in (int(Qt.Popup), int(Qt.ToolTip)):
                continue  # 下拉框、提示气泡这种瞬时窗口不参与
            try:
                if w.isVisible():
                    out.append(w)
            except RuntimeError:
                continue
        return out

    def _hide_aux_windows(self):
        windows = self._visible_top_windows()
        for w in windows:
            try:
                w.hide()
            except RuntimeError:
                pass
        return windows

    def _restore_aux_windows(self):
        windows = self._hidden_aux
        self._hidden_aux = []
        for w in windows:
            try:
                w.show()
                w.raise_()
            except RuntimeError:
                continue

    def _cursor_inside_app(self):
        """鼠标是否落在本程序的任一可见窗口上（主窗、侧栏、菜单、对话框都算）。

        不能用 QApplication.widgetAt：它按屏幕最顶层窗口判断，输入法候选框、
        提示气泡或其它置顶窗口盖在我们窗口上时会返回 None，会把“正在输入”
        误判成“鼠标离开了窗口”。这里改为直接比较各可见顶层窗口的几何范围。
        """
        try:
            pos = QCursor.pos()
        except Exception:
            return False
        try:
            for w in QApplication.topLevelWidgets():
                if not w.isWindow() or not w.isVisible() or w.isMinimized():
                    continue
                if w.frameGeometry().contains(pos):
                    return True
        except Exception:
            pass
        return False

    def _has_global_hotkey(self):
        return bool(HAS_KEYBOARD and self._hotkeys)

    def _apply_stealth_setting(self, notify=False):
        """按设置启停隐身计时器；没有全局热键时不允许开启，避免窗口藏起来叫不回。"""
        want = bool(self.cfg.get("stealth_hide", False))
        if want and not self._has_global_hotkey():
            self.cfg["stealth_hide"] = False
            save_cfg(self.cfg)
            self.side_panel.settings_page.set_values(self.cfg)
            log_note("隐身模式不可用：没有已注册的全局热键，已关闭")
            if notify:
                QMessageBox.warning(
                    self, "无法开启隐身模式",
                    "隐身模式隐藏后只能靠全局热键 Ctrl+Shift+H 唤回，"
                    "但当前全局热键不可用。\n\n"
                    "请先安装 keyboard 库并以管理员身份运行；"
                    "可在 Ctrl+K → “全局快捷键状态”查看原因。")
            want = False
        self._stealth_armed = self.isVisible() and self._cursor_inside_app()
        self._stealth_hidden = False
        self._stealth_rects = []
        if want:
            if not self.stealth_timer.isActive():
                self.stealth_timer.start()
        else:
            self.stealth_timer.stop()

    def _cursor_in_stealth_rect(self):
        if not self._stealth_rects:
            return False
        try:
            pos = QCursor.pos()
        except Exception:
            return False
        return any(rect.contains(pos) for rect in self._stealth_rects)

    def _check_stealth_hide(self):
        """隐身模式：鼠标移出窗口就隐藏，移回原窗口区域就恢复显示。"""
        if not self.cfg.get("stealth_hide", False):
            return
        if self._stealth_hidden:
            if self._cursor_in_stealth_rect():
                self._restore_stealth()
            return
        if not self.isVisible() or self.isMinimized():
            return
        if QApplication.mouseButtons() != Qt.NoButton:
            return  # 拖拽窗口/拖滚动条时鼠标可能压到窗口外，先不隐身
        if self._cursor_inside_app():
            self._stealth_armed = True
            return
        if not self._stealth_armed:
            # 刚被热键或双击程序唤出、或刚从最小化恢复：等鼠标进来过一次再启用
            return
        self._stealth_armed = False
        popup = QApplication.activePopupWidget()
        if popup is not None:
            try:
                popup.close()
            except Exception:
                pass
        self.hide_stealth()

    def hide_stealth(self):
        """隐身隐藏：主窗和网络搜书等附属窗一起藏起来（任务栏/Alt+Tab 都会消失）。"""
        if not self.isVisible():
            return
        # 记录主窗和附属窗各自的矩形：鼠标移回任意一个（如网络搜书对话框）都恢复
        aux = self._visible_top_windows()
        self._stealth_rects = [QRect(self.frameGeometry())]
        self._stealth_rects.extend(QRect(w.frameGeometry()) for w in aux)
        self._stealth_hidden = True
        self._stealth_armed = False
        self.save_progress()
        # 网络搜书等独立窗口一起隐藏，线程和下载继续在后台跑
        self._hidden_aux = self._hide_aux_windows()
        self.hide()

    def _restore_stealth(self):
        """鼠标回到隐藏前的窗口区域：恢复显示（不抢焦点）。"""
        self._stealth_hidden = False
        self._stealth_rects = []
        self.show()
        self.raise_()
        self._restore_aux_windows()
        self._stealth_armed = True

    def toggle_visibility(self):
        if self.isVisible():
            self.save_progress()
            # 网络搜书等独立窗口一起隐藏，线程和下载继续在后台跑
            self._hidden_aux = self._hide_aux_windows()
            self.hide()
        else:
            self._stealth_hidden = False
            self._stealth_rects = []
            self.show()
            self.raise_()
            self.activateWindow()
            self._restore_aux_windows()
            self._stealth_armed = False

    def show_shortcuts(self):
        ShortcutsDialog(self).exec()

    def toggle_camouflage(self):
        self._camouflage = not self._camouflage
        if self._camouflage:
            self._enter_camouflage()
        else:
            self._exit_camouflage()

    def _reader_top_local_pos(self):
        """当前视口顶部那一行在“当前窗口文档”里的位置。"""
        if not self.book:
            return 0
        top_left = self.reader.viewport().contentsRect().topLeft() + QPoint(5, 5)
        cursor = self.reader.cursorForPosition(top_left)
        cursor.movePosition(QTextCursor.StartOfLine)
        max_pos = max(0, self.reader.document().characterCount() - 1)
        return max(0, min(cursor.position(), max_pos))

    def _reader_top_pos(self):
        """当前视口顶部对应的全书字符位置（绝对位置）。"""
        if not self.book:
            return -1
        pos = self._window_start_pos + self._reader_top_local_pos()
        return max(0, min(pos, max(0, len(self.book.text) - 1)))

    def _current_abs_pos(self):
        return max(0, self._reader_top_pos())

    def _book_saved_pos(self, book):
        if book is None:
            return 0
        key = safe_key(book.path)
        try:
            if SETTINGS.contains("progress/pos/" + key):
                pos = SETTINGS.value("progress/pos/" + key, -1, type=int)
                if pos is not None and int(pos) >= 0:
                    return max(0, min(int(pos), max(0, len(book.text) - 1)))
            ratio = float(SETTINGS.value("progress/" + key, 0.0))
        except Exception:
            ratio = 0.0
        ratio = max(0.0, min(1.0, ratio))
        return int(ratio * max(0, len(book.text) - 1))

    def _load_window(self, anchor_abs):
        """只把 anchor 附近的若干段装进 QTextDocument，内存不再随全书增长。"""
        if not self.book or not self.book.text or not self.book.segments:
            return
        segments = self.book.segments
        total = len(segments)
        text_len = len(self.book.text)
        anchor = max(0, min(int(anchor_abs), max(0, text_len - 1)))
        seg = self.book.segment_index(anchor)
        max_start = max(0, total - self.WINDOW_SEGMENTS)
        start = max(0, min(seg - self.WINDOW_EDGE_SEGMENTS, max_start))
        end = min(total, start + self.WINDOW_SEGMENTS)
        if end <= start:
            start, end = 0, total
        # 第一章之前可能还有书名/作者/简介；第一窗口从文件头开始，避免丢前言
        start_pos = 0 if start == 0 else max(0, segments[start][0])
        end_pos = segments[end][0] if end < total else text_len
        if end_pos <= start_pos:
            end_pos = text_len

        self._window_loading = True
        self._window_shift_until = time.time() + self.WINDOW_SHIFT_COOLDOWN
        self._window_seq += 1
        seq = self._window_seq
        self._window_start_seg = start
        self._window_end_seg = end
        self._window_start_pos = start_pos
        self._window_end_pos = end_pos
        try:
            self.reader.setPlainText(self.book.text[start_pos:end_pos])
            self.apply_reader_style(False)
            local = max(0, min(anchor - start_pos,
                               max(0, self.reader.document().characterCount() - 1)))
            self.reader.align_pos_to_top(local)
            QTimer.singleShot(0, lambda p=local, s=seq: self._align_window_local(p, s))
            QTimer.singleShot(60, lambda p=local, s=seq: self._align_window_local(p, s))
        finally:
            self._window_loading = False
        self.update_status()
        if hasattr(self, "search_bar"):
            self._refresh_search_highlights()

    def _align_window_local(self, local, seq):
        if seq == self._window_seq:
            self.reader.align_pos_to_top(local)
            self.update_status()

    def _ensure_window_for(self, abs_pos):
        """确保 abs_pos 落在当前窗口内；不在就重载窗口。"""
        if not self.book or not self.book.segments:
            return False
        pos = max(0, min(int(abs_pos), max(0, len(self.book.text) - 1)))
        seg = self.book.segment_index(pos)
        if self._window_start_seg <= seg < self._window_end_seg:
            return False
        self._load_window(pos)
        return True

    def _maybe_shift_window(self, direction=0):
        """滚到窗口边缘时平滑换窗，维持“连续滚动”的阅读体验。"""
        if self._window_loading or not self.book:
            return
        if time.time() < self._window_shift_until:
            return
        bar = self.reader.verticalScrollBar()
        if bar.maximum() <= 0:
            return
        at_bottom = bar.value() >= bar.maximum() - 2
        at_top = bar.value() <= 2
        if direction >= 0 and at_bottom and self._window_end_seg < len(self.book.segments):
            self._load_window(self._current_abs_pos())
        elif direction <= 0 and at_top and self._window_start_seg > 0:
            self._load_window(self._current_abs_pos())

    def _restore_reader_pos(self, pos):
        if pos is None or pos < 0 or not self.book:
            return
        self._ensure_window_for(pos)
        local = max(0, min(int(pos) - self._window_start_pos,
                           max(0, self.reader.document().characterCount() - 1)))
        self._schedule_progress_save()
        # 布局/重排可能分几步完成，隔一拍再对齐一次
        self.reader.align_pos_to_top(local)
        seq = self._window_seq
        QTimer.singleShot(0, lambda p=local, s=seq: self._align_window_local(p, s))
        QTimer.singleShot(120, lambda p=local, s=seq: self._align_window_local(p, s))

    def _enter_camouflage(self):
        self._saved_title = self.windowTitle()
        pos = self._reader_top_pos()
        self.reader._is_camo = True
        self.reader.set_scrollbar_visible(False)

        pure = self._pure_theme()
        self._active_theme = pure
        self.setStyleSheet(theme_qss(pure, self.cfg))
        self.reader.apply_style(self.cfg, pure)

        self.top_bar.hide()
        self.bottom_bar.hide()
        self.side_panel.hide()
        self.search_bar.hide()
        self.toc_refresh_timer.stop()
        self.setWindowOpacity(1.0)
        self._layout_handles()
        self.hover_timer.stop()
        self._restore_reader_pos(pos)
        self.toast.show_message("纯净模式：开  (Ctrl+Shift+J 切换)")

    def _exit_camouflage(self):
        pos = self._reader_top_pos()
        self.reader._is_camo = False
        self.setWindowTitle(self._saved_title or "Microsoft Word - 文档1")
        self.side_panel.settings_page.set_values(self.cfg)
        self.apply_theme(True)
        self._layout_handles()
        self.hover_timer.start()
        self._restore_reader_pos(pos)
        self.toast.show_message("纯净模式：关")

    def is_camouflage(self):
        return getattr(self, "_camouflage", False)

    def apply_theme(self, keep_pos=True):
        # 先抓锚点再动样式：setStyleSheet 会让子控件重新 polish/排版，
        # 滚动条像素会先跳一次；等它跳完再取位置，锚点就偏了。
        if (keep_pos and self.book and not self._window_loading
                and self._style_anchor_abs is None):
            self._style_anchor_abs = self._reader_top_pos()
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

        layout = (
            str(self.cfg.get("font_family") or ""),
            int(self.cfg.get("font_size", 18)),
            round(float(self.cfg.get("line_height", 1.7)), 2),
            int(self.cfg.get("para_spacing", 6)),
            int(self.cfg.get("indent", 0)),
            int(self.cfg.get("margin", 24)),
        )
        layout_changed = layout != self._applied_layout

        if keep_pos and self.book and layout_changed:
            # 字体/字号/行距会改变整篇布局。直接在旧文档上重排，
            # 不同字体度量下滚动像素和行首位置容易互相打架；这里重新
            # 装当前窗口，从绝对位置重建，位置最稳。
            if self._style_anchor_abs is None:
                self._style_anchor_abs = self._reader_top_pos()
            self._style_loading = True
            self._style_generation += 1
            self.progress_save_timer.stop()
            self._load_window(self._style_anchor_abs)
            self._applied_layout = layout
            self.style_restore_timer.start()
            return

        if keep_pos and self.book:
            # 主题/亮度等不改变布局的样式，直接在原文档上刷新即可；
            # 同样只保留第一次重排前的绝对位置。
            if self._style_anchor_abs is None:
                self._style_anchor_abs = self._reader_top_pos()
            self._style_loading = True
            self._style_generation += 1
            self.progress_save_timer.stop()

        self.reader.apply_style(self.cfg, theme)
        self._applied_layout = layout

        if keep_pos and self.book and self._style_anchor_abs is not None:
            self.style_restore_timer.start()

    def _cancel_style_restore(self):
        self._style_anchor_abs = None
        self._style_loading = False
        self.style_restore_timer.stop()

    def _finish_style_restore(self):
        anchor = self._style_anchor_abs
        if anchor is None or not self.book:
            self._style_anchor_abs = None
            self._style_loading = False
            return
        # 先恢复绝对位置；保持锚点到布局彻底稳定后再更新进度，避免
        # 用中间态位置刷新百分比/进度条。
        self._restore_reader_pos(anchor)
        generation = self._style_generation
        QTimer.singleShot(
            320, lambda a=anchor, g=generation:
            self._complete_style_restore(a, g))

    def _complete_style_restore(self, anchor, generation):
        if generation != self._style_generation:
            return
        if self._style_anchor_abs is not anchor:
            return
        self._style_anchor_abs = None
        self._style_loading = False
        self.update_status()
        self._schedule_progress_save()

    def open_file_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "打开书籍", "", "电子书 (*.txt *.epub);;所有文件 (*)"
        )
        if path:
            self.open_book(path)

    def show_book_detail(self, path, preloaded=None, from_shelf=False):
        """在左侧栏展示书籍详情；书架双击和顶部“详情”按钮都走这里。"""
        if not path or not os.path.isfile(path):
            self.toast.show_message("文件不存在")
            return
        if not self.isVisible():
            return
        try:
            if (preloaded is not None and
                    os.path.abspath(preloaded.path) == os.path.abspath(path)):
                book = preloaded
            else:
                book = Book(path, encoding=self.cfg.get("file_encoding"))
        except Exception as e:
            QMessageBox.warning(self, "无法打开", str(e))
            return
        if from_shelf:
            sp = self.side_panel.shelf_page
            self._detail_return_filter = str(
                sp.category_combo.currentData() or "")
            self._detail_from_shelf = True
        else:
            self._detail_from_shelf = False
            self._detail_return_filter = ""
        is_current = bool(self.book and
                          os.path.abspath(self.book.path) == os.path.abspath(path))
        self.side_panel.detail_page.set_book(book, path, is_current=is_current)
        self._detail_path = path
        self.show_panel("detail")

    def _on_detail_back(self):
        """详情页返回：从书架进来则回到原分类，否则收起侧栏。"""
        if getattr(self, "_detail_from_shelf", False):
            self._restore_shelf_filter(
                getattr(self, "_detail_return_filter", ""))
        else:
            self.side_panel.hide()

    def _restore_shelf_filter(self, filter_key):
        sp = self.side_panel.shelf_page
        idx = sp.category_combo.findData(str(filter_key or ""))
        if idx < 0:
            idx = 0
        sp.category_combo.blockSignals(True)
        sp.category_combo.setCurrentIndex(idx)
        sp.category_combo.blockSignals(False)
        sp._sync_category_view()
        self.side_panel.show_page("shelf")
        self.side_panel.setGeometry(0, 0, self._panel_width(), self.height())
        self.side_panel.show()
        self.side_panel.raise_()
        self._raise_handles()

    def show_current_detail(self):
        """工具栏“详情”：查看当前打开书籍的详情；再点一次收起侧栏。"""
        if not self.book:
            self.toast.show_message("先打开一本书")
            return
        if (self.side_panel.isVisible()
                and self.side_panel.current_name == "detail"
                and os.path.abspath(self._detail_path) == os.path.abspath(self.book.path)):
            self.side_panel.hide()
            return
        self.show_book_detail(self.book.path, preloaded=self.book)

    def _on_detail_start(self, path, start_pos):
        page = self.side_panel.detail_page
        if (self.book and
                os.path.abspath(self.book.path) == os.path.abspath(path)):
            if start_pos is not None:
                self.goto_pos(int(start_pos))
                QTimer.singleShot(300, self.save_progress)
            self.side_panel.hide()
            self.reader.setFocus()
            return
        self.open_book(path, start_pos=start_pos, preloaded=page.book)
        self.side_panel.hide()

    def open_book(self, path, start_pos=None, preloaded=None):
        self.save_progress()
        self._cancel_style_restore()

        try:
            if (preloaded is not None
                    and os.path.abspath(preloaded.path) == os.path.abspath(path)):
                book = preloaded
            else:
                book = Book(path, encoding=self.cfg.get("file_encoding"))
        except Exception as e:
            QMessageBox.warning(self, "打开失败", str(e))
            return
        self.book = book
        self.top_bar.btn_detail.setVisible(True)
        self.bookmarks = self.load_bookmarks()
        self.toc_refresh_timer.stop()
        self._toc_current_idx = -1
        target_pos = (int(start_pos) if start_pos is not None
                      else self._book_saved_pos(book))
        self._load_window(target_pos)
        if not self.is_camouflage():
            self.setWindowTitle(book.title)
        self.build_toc()
        self.build_bookmarks()
        self.top_bar.title_label.setText(book.title)
        self.add_recent(path)
        try:
            SETTINGS.setValue("app/last_book", book.path)
        except Exception:
            pass
        self.build_recent()
        self.search_bar.edit.clear()

        if (self.side_panel.isVisible()
                and self.side_panel.current_name == "detail"):
            self.side_panel.detail_page.set_book(book, path, is_current=True)
            self._detail_path = path
        self.side_panel.hide()
        self.search_bar.hide()

        key = safe_key(book.path)
        ratio = 0.0
        try:
            ratio = float(SETTINGS.value("progress/" + key, 0.0))
        except Exception:
            pass
        if start_pos is None:
            QTimer.singleShot(250, lambda: self.restore_progress(ratio))
        else:
            QTimer.singleShot(250, lambda: self.goto_pos(int(start_pos)))
            QTimer.singleShot(420, self.save_progress)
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

    def _style_toc_item(self, item, i, current_idx, current_pos):
        chapters = self.book.chapters
        title, pos = chapters[i]
        if i < current_idx:
            mark = "  ✓"
        elif i == current_idx:
            next_pos = chapters[i + 1][1] if i + 1 < len(chapters) else len(self.book.text)
            span = max(1, next_pos - pos)
            inner = max(0.0, min(1.0, (current_pos - pos) / span))
            mark = "  %d%%" % int(inner * 100)
        else:
            mark = ""
        item.setText("%03d  %s%s" % (i + 1, title, mark))
        item.setData(Qt.UserRole, pos)
        item.setToolTip("%s%s" % (title, mark))
        f = item.font()
        f.setBold(i == current_idx)
        item.setFont(f)
        if i < current_idx:
            item.setForeground(QColor("#888888"))
        else:
            item.setForeground(QBrush())

    def build_toc(self):
        lst = self.side_panel.toc_list
        lst.clear()
        if not self.book:
            self._toc_current_idx = -1
            return
        chapters = self.book.chapters
        if not chapters:
            return

        current_pos = self._current_abs_pos()
        current_idx = self.book.chapter_index(current_pos)
        for i, (title, pos) in enumerate(chapters):
            item = QListWidgetItem()
            self._style_toc_item(item, i, current_idx, current_pos)
            lst.addItem(item)
        self._toc_current_idx = current_idx

    def _update_toc_progress(self):
        """滚动时只改当前章及跨越的少量条目，不再整表重建。"""
        if not self.book:
            return
        lst = self.side_panel.toc_list
        chapters = self.book.chapters
        if lst.count() != len(chapters):
            self.build_toc()
            return
        current_pos = self._current_abs_pos()
        current_idx = self.book.chapter_index(current_pos)
        old = getattr(self, "_toc_current_idx", -1)
        if old == current_idx:
            if 0 <= current_idx < lst.count():
                self._style_toc_item(lst.item(current_idx), current_idx,
                                     current_idx, current_pos)
            return
        if old < 0:
            indexes = [current_idx]
        else:
            indexes = range(min(old, current_idx), max(old, current_idx) + 1)
        for i in indexes:
            if 0 <= i < lst.count():
                self._style_toc_item(lst.item(i), i, current_idx, current_pos)
        self._toc_current_idx = current_idx

    def _refresh_toc_if_visible(self):
        if self.side_panel.isVisible() and self.side_panel.current_name == "toc":
            self._update_toc_progress()
        else:
            self.toc_refresh_timer.stop()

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

    def _save_geometry(self):
        if self.isFullScreen() or self.isMinimized():
            return
        SETTINGS.setValue("window/geometry", self.saveGeometry())
        SETTINGS.setValue("window/maximized", self.isMaximized())
        SETTINGS.sync()

    def save_progress(self):
        if self.book and not self._window_loading:
            top_pos = (self._style_anchor_abs
                       if self._style_anchor_abs is not None
                       else self._current_abs_pos())
            total = max(1, len(self.book.text) - 1)
            ratio = max(0.0, min(1.0, top_pos / total))

            key = safe_key(self.book.path)
            SETTINGS.setValues({
                "progress/" + key: ratio,
                "progress/pos/" + key: int(top_pos),
            })

        self._save_geometry()

        self._save_geometry()

    def restore_progress(self, ratio):
        if not self.book:
            return
        key = safe_key(self.book.path)
        pos_key = "progress/pos/" + key
        if SETTINGS.contains(pos_key):
            pos = SETTINGS.value(pos_key, 0, type=int)
        else:
            pos = int(max(0.0, min(1.0, float(ratio)))
                      * max(0, len(self.book.text) - 1))
        self.goto_pos(pos)
        self.update_status()

    def update_status(self):
        if not self.book or self._window_loading:
            return
        pos = (self._style_anchor_abs
               if self._style_anchor_abs is not None
               else self._current_abs_pos())
        total = max(1, len(self.book.text) - 1)
        pct = int(max(0.0, min(1.0, pos / total)) * 100)
        self.bottom_bar.progress_label.setText("%d%%" % pct)
        if not self._slider_drag:
            self.bottom_bar.progress_slider.blockSignals(True)
            self.bottom_bar.progress_slider.setValue(pct * 10)
            self.bottom_bar.progress_slider.blockSignals(False)

        if self.book.chapters:
            self.bottom_bar.chapter_label.setText(
                self.book.chapters[self.book.chapter_index(pos)][0])

        if self.side_panel.isVisible() and self.side_panel.current_name == "toc":
            self.toc_refresh_timer.start()

    def _slider_pressed(self):
        self._slider_drag = True
        self._slider_pending = self.bottom_bar.progress_slider.value()

    def _slider_released(self):
        self._slider_drag = False
        if not self.book:
            return
        target = int(self._slider_pending / 1000.0 * max(0, len(self.book.text) - 1))
        self.goto_pos(target)

    def _slider_changed(self, v):
        if not self._slider_drag:
            return
        self._slider_pending = v
        self.bottom_bar.progress_label.setText("%d%%" % int(v / 10))

    def goto_pos(self, pos, select_len=0):
        if not self.book:
            return
        self._cancel_style_restore()
        safe_pos = max(0, min(int(pos), max(0, len(self.book.text) - 1)))
        self._ensure_window_for(safe_pos)
        local = max(0, min(safe_pos - self._window_start_pos,
                           max(0, self.reader.document().characterCount() - 1)))
        cursor = self.reader.textCursor()
        cursor.setPosition(local)
        if select_len and int(select_len) > 0:
            end = min(local + int(select_len),
                      max(0, self.reader.document().characterCount() - 1))
            cursor.setPosition(end, QTextCursor.KeepAnchor)
        else:
            cursor.clearSelection()
        self.reader.setTextCursor(cursor)
        self.reader.ensureCursorVisible()
        self.reader.setFocus()
        QTimer.singleShot(0, self._refresh_search_highlights)
        seq = self._window_seq
        QTimer.singleShot(0, lambda p=local, s=seq: self._align_window_local(p, s))
        QTimer.singleShot(10, lambda p=local, s=seq: self._align_window_local(p, s))
        self._schedule_progress_save()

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
        total = max(1, len(self.book.text) - 1) if self.book else 1
        for bm in self.bookmarks:
            pos = max(0, int(bm.get("pos", 0) or 0))
            pct = int(max(0.0, min(1.0, pos / total)) * 100)
            chapter = ""
            if self.book and self.book.chapters:
                try:
                    chapter = self.book.chapters[self.book.chapter_index(pos)][0]
                except Exception:
                    chapter = ""
            snippet = (bm.get("text", "") or "").strip()
            parts = []
            if chapter:
                parts.append(chapter)
            parts.append("%d%%" % pct)
            if snippet:
                parts.append(snippet)
            item = QListWidgetItem(" · ".join(parts)[:120] or "（空）")
            tip = []
            if snippet:
                tip.append(snippet)
            if chapter:
                tip.append("章节：%s" % chapter)
            tip.append("位置：%d%%" % pct)
            item.setToolTip("\n".join(tip))
            item.setData(Qt.UserRole, pos)
            lst.addItem(item)

    def add_bookmark(self):
        if not self.book:
            self.toast.show_message("请先打开一本书")
            return
        pos = self._current_abs_pos()
        for bm in self.bookmarks:
            if abs(int(bm.get("pos", 0) or 0) - pos) <= 3:
                self.toast.show_message("当前位置已有书签")
                return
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

    def show_search(self):
        if self.side_panel.isVisible():
            self.side_panel.hide()
            self.toc_refresh_timer.stop()
        self.search_bar.show()
        self.search_bar.raise_()
        self.search_bar.edit.setFocus()
        self.search_bar.edit.selectAll()
        self._refresh_search_highlights()

    # ---- 书内搜索：高亮当前窗口里所有匹配 ----

    def _on_search_text_changed(self, *_):
        if self.search_bar.isVisible():
            self.search_hl_timer.start()

    def _clear_search_highlights(self):
        try:
            self.reader.setExtraSelections([])
        except Exception:
            pass

    def _search_match_positions(self, query):
        """全书里不重叠匹配的绝对位置列表（大小写不敏感）。"""
        hay = self.book.text if self.book else ""
        q = (query or "").strip()
        if not hay or not q:
            return []
        low, ql = hay.lower(), q.lower()
        out, start = [], 0
        while True:
            i = low.find(ql, start)
            if i < 0:
                break
            out.append(i)
            start = i + max(1, len(ql))
        return out

    def _refresh_search_highlights(self):
        """只给当前加载的窗口加高亮（全书几十万字不用全部选区），并更新计数。"""
        if not self.search_bar.isVisible():
            return
        query = self.search_bar.edit.text().strip()
        if not self.book or not query:
            self._clear_search_highlights()
            self.search_bar.set_count(0, 0)
            return
        matches = self._search_match_positions(query)
        if not matches:
            self._clear_search_highlights()
            self.search_bar.set_count(0, 0)
            return
        cursor = self.reader.textCursor()
        cur_idx = -1
        if cursor.hasSelection():
            sel_abs = self._window_start_pos + cursor.selectionStart()
            if sel_abs in matches:
                cur_idx = matches.index(sel_abs)
        if cur_idx < 0:
            cur_idx = bisect.bisect_left(matches, self._current_abs_pos() + 1) - 1
            cur_idx = max(0, min(cur_idx, len(matches) - 1))

        doc = self.reader.document()
        max_pos = max(0, doc.characterCount() - 1)
        ws, we = self._window_start_pos, self._window_end_pos
        qlen = len(query)
        selections = []
        for i, m in enumerate(matches):
            if m + qlen <= ws:
                continue
            if m >= we:
                break
            ls = max(0, min(m - ws, max_pos))
            le = max(ls, min(m + qlen - ws, max_pos))
            if le <= ls:
                continue
            cur = QTextCursor(doc)
            cur.setPosition(ls)
            cur.setPosition(le, QTextCursor.KeepAnchor)
            sel = QTextEdit.ExtraSelection()
            sel.cursor = cur
            fmt = QTextCharFormat()
            fmt.setBackground(QColor(255, 140, 0, 150) if i == cur_idx
                              else QColor(255, 215, 0, 90))
            sel.format = fmt
            selections.append(sel)
        self.reader.setExtraSelections(selections)
        self.search_bar.set_count(cur_idx + 1, len(matches))

    def _ensure_search_text(self):
        text = self.search_bar.edit.text().strip()
        if not text:
            return ""
        return text

    def _search_abs_span(self):
        cursor = self.reader.textCursor()
        base = self._window_start_pos
        if cursor.hasSelection():
            return base + cursor.selectionStart(), base + cursor.selectionEnd()
        pos = base + cursor.position()
        return pos, pos

    def search_next(self):
        text = self._ensure_search_text()
        if not text:
            return
        if not self.book:
            if not self.reader.find(text):
                self.toast.show_message("未找到：%s" % text)
            return
        hay = self.book.text
        start, end = self._search_abs_span()
        cursor = self.reader.textCursor()
        begin = end if cursor.hasSelection() else end + 1
        idx = hay.lower().find(text.lower(), max(0, min(len(hay), begin)))
        wrapped = False
        if idx < 0:
            idx = hay.lower().find(text.lower())
            wrapped = True
        if idx < 0:
            self.toast.show_message("未找到：%s" % text)
            return
        if wrapped:
            self.toast.show_message("已从头开始查找：%s" % text)
        self.goto_pos(idx, select_len=len(text))

    def search_prev(self):
        text = self._ensure_search_text()
        if not text:
            return
        if not self.book:
            if not self.reader.find(text, QTextDocument.FindBackward):
                self.toast.show_message("未找到：%s" % text)
            return
        hay = self.book.text
        start, _end = self._search_abs_span()
        idx = hay.lower().rfind(text.lower(), 0, max(0, start))
        wrapped = False
        if idx < 0:
            idx = hay.lower().rfind(text.lower())
            wrapped = True
        if idx < 0:
            self.toast.show_message("未找到：%s" % text)
            return
        if wrapped:
            self.toast.show_message("已从末尾开始查找：%s" % text)
        self.goto_pos(idx, select_len=len(text))

    def show_panel(self, name):
        if self.search_bar.isVisible():
            self.search_bar.hide()
        if name == "toc":
            self.build_toc()
        elif name == "shelf":
            self.side_panel.shelf_page.show_category_shelf()
            self.build_shelf()
        elif name == "bookmark":
            self.build_bookmarks()
        elif name == "settings":
            self.side_panel.settings_page.set_window_size(self.width(), self.height())
            self.side_panel.settings_page.set_values(self.cfg)  # 刷新设置数据
        elif name == "detail":
            target = self._detail_path
            if (target and os.path.isfile(target)
                    and getattr(self.side_panel.detail_page, "path", "") != target):
                try:
                    book = self.book if (
                            self.book and os.path.abspath(self.book.path) == os.path.abspath(target)
                    ) else Book(target, encoding=self.cfg.get("file_encoding"))
                    self.side_panel.detail_page.set_book(
                        book, target,
                        is_current=bool(self.book and
                                        os.path.abspath(self.book.path) == os.path.abspath(target)))
                except Exception:
                    pass
            elif not target and self.book:
                self.side_panel.detail_page.set_book(self.book, self.book.path, is_current=True)
                self._detail_path = self.book.path
        pw = self._panel_width()
        self.side_panel.show_page(name)
        self.side_panel.setGeometry(0, 0, pw, self.height())
        self.side_panel.show()
        self.side_panel.raise_()
        self._raise_handles()

    def toggle_panel(self, name):
        if name == "detail":
            self.show_current_detail()
            return
        if self.side_panel.isVisible() and self.side_panel.current_name == name:
            self.side_panel.hide()
            if name == "toc":
                self.toc_refresh_timer.stop()
        else:
            self.show_panel(name)

    def _schedule_cfg_save(self):
        self.cfg_save_timer.start()

    def _flush_cfg_save(self):
        """把防抖中的设置立即落盘（窗口关闭/切换主题前调用）。"""
        self.cfg_save_timer.stop()
        save_cfg(self.cfg)

    def on_settings_changed(self):
        self.cfg = self.side_panel.settings_page.values()
        self._schedule_cfg_save()  # 防抖落盘：滑块连续拖动期间不反复写文件
        if self.side_panel.isVisible():
            self.side_panel.setGeometry(0, 0, self._panel_width(), self.height())
        self.apply_theme(True)
        self._apply_stealth_setting(notify=True)

    def reload_current_book(self):
        """按当前“文字编码”设置重新打开正在阅读的书，保留阅读位置。"""
        if not self.book:
            self.toast.show_message("当前没有打开的书")
            return
        pos = self._current_abs_pos()
        path = self.book.path
        self.cfg = self.side_panel.settings_page.values()
        self._flush_cfg_save()
        self.open_book(path, start_pos=pos)
        self.toast.show_message("已按新编码重新加载")

    def set_theme(self, key):
        if key not in THEMES:
            return
        self.cfg["theme"] = key
        self._flush_cfg_save()
        self.side_panel.settings_page.set_values(self.cfg)
        self.apply_theme(True)

    def show_command_palette(self):
        cmds = [
            ("打开文件", self.open_file_dialog),
            ("网络搜书", lambda: self.side_panel.shelf_page._open_net_search()),
            ("书架", lambda: self.show_panel("shelf")),
            ("书籍详情", self.show_current_detail),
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
            ("检测全部书源", lambda: (self.show_panel("settings"),
                                      self.side_panel.settings_page.test_all_sources())),
            ("关于 %s" % APP_NAME, self.show_about),
            ("检查更新", lambda: self.start_update_check(silent=False)),
            ("退出", self.close),
        ]
        CommandPalette(self, cmds).exec()

    def show_about(self):
        text = (
            "无边框桌面小说阅读器（TXT / EPUB），内置网络书源。\n\n"
            "配置文件：%s\n"
            "缓存 / 日志 / 封面：%s\n"
            "当前程序：%s\n"
            "项目主页：%s"
            % (SETTINGS.fileName(), _app_data_dir(), sys.executable,
               UPDATE_RELEASES_URL))
        box = QMessageBox(self)
        box.setWindowTitle("关于 %s" % APP_NAME)
        box.setIcon(QMessageBox.Information)
        box.setText("%s %s" % (APP_NAME, APP_VERSION))
        box.setInformativeText(text)
        check_btn = box.addButton("检查更新", QMessageBox.ActionRole)
        box.addButton("关闭", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is check_btn:
            self.start_update_check(silent=False)

    # ---- 更新检查（GitHub Releases） ----

    def maybe_check_update(self):
        """启动后静默检查更新：每天最多一次，可在设置里关闭。"""
        if not self.cfg.get("check_update", True):
            return
        if QApplication.activeModalWidget() is not None:
            return
        try:
            last = float(SETTINGS.value("app/last_update_check", 0.0) or 0.0)
        except Exception:
            last = 0.0
        if time.time() - last < 24 * 3600:
            return
        SETTINGS.setValue("app/last_update_check", time.time())
        self.start_update_check(silent=True)

    def start_update_check(self, silent=False):
        if getattr(self, "_update_thread", None) is not None:
            return
        if not silent:
            self.toast.show_message("正在检查更新…")
        self._update_thread = UpdateCheckThread(self)
        self._update_thread.done.connect(
            lambda ok, info, err, silent=silent:
            self._on_update_checked(ok, info, err, silent))
        self._update_thread.start()

    def _on_update_checked(self, ok, info, err, silent=False):
        thread = getattr(self, "_update_thread", None)
        self._update_thread = None
        if thread is not None:
            try:
                thread.wait(500)
            except Exception:
                pass
        if not ok:
            if not silent:
                box = QMessageBox(self)
                box.setWindowTitle("检查更新")
                box.setIcon(QMessageBox.Information)
                box.setText("检查更新失败")
                box.setInformativeText(
                    "%s\n\n可能是网络问题，稍后再试；"
                    "也可以打开 Releases 页面手动查看最新版本。" % err)
                page_btn = box.addButton("打开 Releases 页面", QMessageBox.ActionRole)
                box.addButton("关闭", QMessageBox.RejectRole)
                box.exec()
                if box.clickedButton() is page_btn:
                    QDesktopServices.openUrl(QUrl(UPDATE_RELEASES_URL))
            return
        if not info:
            if not silent:
                QMessageBox.information(
                    self, "检查更新", "当前已是最新版本：%s %s" % (APP_NAME, APP_VERSION))
            return
        version = info.get("version", "")
        if silent and SETTINGS.value("app/last_update_prompted", "", type=str) == version:
            return  # 同一个版本已经提醒过，不再打扰
        SETTINGS.setValue("app/last_update_prompted", version)
        notes = (info.get("notes") or "").strip()
        if len(notes) > 800:
            notes = notes[:800] + "…"
        asset = pick_update_asset(info.get("assets") or [])
        box = QMessageBox(self)
        box.setWindowTitle("发现新版本")
        box.setIcon(QMessageBox.Information)
        box.setText("发现新版本 %s（当前 %s）" % (version, APP_VERSION))
        box.setInformativeText(notes or "是否下载新版本？")
        download_btn = None
        if asset is not None:
            download_btn = box.addButton("下载新版本", QMessageBox.AcceptRole)
        open_btn = box.addButton("打开下载页", QMessageBox.ActionRole)
        box.addButton("稍后", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if download_btn is not None and clicked is download_btn:
            self._start_update_download(info, asset)
        elif clicked is open_btn:
            QDesktopServices.openUrl(QUrl(info.get("url") or UPDATE_RELEASES_URL))

    # ---- 下载并安装更新 ----
    # 部分网络直连 github.com 会超时，但 api.github.com 的附件端点能下（302 到 CDN），
    # 所以新版本可以直接在程序里下载、校验 SHA-256，再替换当前 exe 后重启。

    def _update_download_dir(self):
        folder = os.path.join(_app_data_dir(), "updates")
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError:
            pass
        return folder

    def _start_update_download(self, info, asset):
        if getattr(self, "_update_dl_thread", None) is not None:
            return
        name = os.path.basename(str(asset.get("name") or "NovelReader-update.exe"))
        dest = os.path.join(self._update_download_dir(), name)
        self._update_dl_info = info
        thread = UpdateDownloadThread(asset, dest, self)
        self._update_dl_thread = thread
        dlg = QProgressDialog("正在下载 %s …" % name, "取消", 0, 100, self)
        dlg.setWindowTitle("下载新版本 %s" % (info.get("version") or ""))
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setWindowModality(Qt.NonModal)
        dlg.setValue(0)
        self._update_dl_dialog = dlg
        self._update_dl_source = ""
        thread.progress.connect(self._on_update_dl_progress)
        thread.note.connect(self._on_update_dl_note)
        dlg.canceled.connect(self._cancel_update_download)
        thread.done.connect(self._on_update_dl_done)
        thread.start()

    def _cancel_update_download(self):
        thread = getattr(self, "_update_dl_thread", None)
        if thread is not None:
            thread.cancel()

    @staticmethod
    def _fmt_bytes(n):
        try:
            n = float(n)
        except Exception:
            return "?"
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024 or unit == "GB":
                return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
            n /= 1024.0
        return "%.1f GB" % n

    def _on_update_dl_note(self, message):
        """下载源切换（官方 ⇄ 国内镜像）时更新提示文字。"""
        self._update_dl_source = str(message or "")
        dlg = getattr(self, "_update_dl_dialog", None)
        if dlg is None:
            return
        try:
            dlg.setLabelText(self._update_dl_source)
        except RuntimeError:
            pass

    def _on_update_dl_progress(self, done, total):
        dlg = getattr(self, "_update_dl_dialog", None)
        if dlg is None:
            return
        head = getattr(self, "_update_dl_source", "") or "正在下载更新包…"
        text = "%s 已下载 %s" % (head, self._fmt_bytes(done))
        if total > 0:
            dlg.setMaximum(100)
            dlg.setValue(int(done * 100 / total))
            text += " / %s" % self._fmt_bytes(total)
        else:
            dlg.setMaximum(0)
        dlg.setLabelText(text)

    def _on_update_dl_done(self, ok, path, err):
        thread = getattr(self, "_update_dl_thread", None)
        self._update_dl_thread = None
        if thread is not None:
            try:
                thread.wait(500)
            except Exception:
                pass
        dlg = getattr(self, "_update_dl_dialog", None)
        self._update_dl_dialog = None
        if dlg is not None:
            try:
                dlg.close()
            except RuntimeError:
                pass
        info = getattr(self, "_update_dl_info", None) or {}
        if not ok:
            if err and "取消" not in str(err):
                QMessageBox.warning(
                    self, "下载新版本",
                    "下载更新包失败：\n%s\n\n可以稍后重试，或打开 Releases 页面手动下载。" % err)
            return
        self._prompt_install_update(info, path)

    def _prompt_install_update(self, info, path):
        can_replace = bool(getattr(sys, "frozen", False))
        box = QMessageBox(self)
        box.setWindowTitle("更新已下载")
        box.setIcon(QMessageBox.Information)
        box.setText("新版本 %s 已下载" % (info.get("version") or ""))
        box.setInformativeText(
            "文件：%s\n\n%s" % (
                path,
                "可以直接替换当前程序并重启（旧文件改名成 .old，下次启动自动删除）。"
                if can_replace else
                "当前是源码方式运行，不会自动替换：请关闭程序后手动使用这个文件。"))
        install_btn = None
        if can_replace:
            install_btn = box.addButton("立即替换并重启", QMessageBox.AcceptRole)
        folder_btn = box.addButton("打开所在文件夹", QMessageBox.ActionRole)
        box.addButton("关闭", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if install_btn is not None and clicked is install_btn:
            self._install_update(path)
        elif clicked is folder_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))

    def _install_update(self, path):
        target = sys.executable
        try:
            replace_executable(path, target)
        except Exception as e:
            QMessageBox.warning(self, "替换程序失败", str(e))
            return
        log_note("已用下载的更新包替换程序：%s" % target)
        # 先关窗口把进度/设置落盘，再放掉单实例锁——不然新进程会把还没退出的
        # 自己当成“已有实例”，唤一下窗口就退出，更新后反而什么也没启动。
        self.close()
        guard = getattr(self, "_instance_guard", None)
        if guard is not None:
            try:
                guard.close()
            except Exception:
                pass
        if not QProcess.startDetached(target, []):
            QMessageBox.information(
                None, "更新完成",
                "程序已被替换为新版本，请手动重新打开：\n%s" % target)
            return
        log_note("更新完成，已启动新版本并退出当前进程")
        QApplication.quit()

    # ---- 书源自动巡检（健康记录过期时后台静默跑一次） ----

    SOURCE_HEALTH_TTL = 7 * 86400

    def maybe_auto_probe_sources(self):
        """书源健康记录缺失或超过 7 天时，启动后在后台静默各搜一次。"""
        if not self.cfg.get("auto_check_sources", True):
            return
        if getattr(self, "_probe_all_thread", None) is not None:
            return
        data = load_source_health()
        now = time.time()
        stale = False
        for src in enabled_sources():
            item = data.get(src.key)
            try:
                if not isinstance(item, dict) or now - float(item.get("time", 0) or 0) > self.SOURCE_HEALTH_TTL:
                    stale = True
                    break
            except Exception:
                stale = True
                break
        if not stale:
            return
        self._start_background_source_probe()

    def _start_background_source_probe(self):
        thread = SourceProbeAllThread(self)
        self._probe_all_thread = thread
        self._probe_all_result = {"ok": 0, "failed": []}
        thread.one.connect(self._on_bg_probe_one)
        thread.done.connect(self._on_bg_probe_done)
        thread.start()

    def _on_bg_probe_one(self, key, ok, message):
        save_source_health_item(key, ok, message)
        result = getattr(self, "_probe_all_result", None)
        if result is None:
            return
        if ok:
            result["ok"] += 1
        else:
            result["failed"].append(source_short_name(get_source(key)))

    def _on_bg_probe_done(self):
        thread = getattr(self, "_probe_all_thread", None)
        self._probe_all_thread = None
        if thread is not None:
            try:
                thread.wait(500)
            except Exception:
                pass
        result = getattr(self, "_probe_all_result", None) or {}
        failed = list(result.get("failed") or [])
        log_note("后台书源巡检完成：%d 个可用，%d 个不可用%s"
                 % (int(result.get("ok", 0)), len(failed),
                    ("：" + "、".join(failed)) if failed else ""))
        if failed:
            self.toast.show_message(
                "有 %d 个书源不可用：%s（设置 → 书源 查看）"
                % (len(failed), "、".join(failed)), 6000)
        try:
            self.side_panel.settings_page.refresh_source_health()
        except Exception:
            pass

    def maybe_reopen_last_book(self):
        """“阅读记忆”开启时，启动后自动打开上次读的书（自动回到上次位置）。"""
        if not self.cfg.get("remember_last_book", True):
            return
        if self.book is not None:
            return
        path = SETTINGS.value("app/last_book", "", type=str)
        if not path or not os.path.isfile(path):
            return
        log_note("阅读记忆：自动打开上次的书 %s" % path)
        self.open_book(path)

    def maybe_show_first_run(self):
        """首次运行弹出引导（只一次），选好书架/下载目录与主题。"""
        if SETTINGS.value("app/first_run_done", False, type=bool):
            return
        SETTINGS.setValue("app/first_run_done", True)
        # 老用户已有配置：不打扰，直接视为已引导
        if SETTINGS.contains("cfg/font_size") or SETTINGS.contains("shelf/folder"):
            return
        dlg = FirstRunDialog(self, self.cfg)
        if dlg.exec() != QDialog.Accepted:
            return
        folder = dlg.folder()
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "无法创建文件夹", str(e))
        else:
            SETTINGS.setValue("shelf/folder", folder)
            self.build_shelf()
            self.show_panel("shelf")
        theme = dlg.theme()
        if theme in THEMES:
            self.cfg["theme"] = theme
            save_cfg(self.cfg)
            self.side_panel.settings_page.set_values(self.cfg)
            self.apply_theme(True)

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
            self.toc_refresh_timer.stop()
        elif self.search_bar.isVisible():
            self.search_bar.hide()
        elif self.isFullScreen():
            self.showNormal()
        else:
            self.top_bar.hide()
            self.bottom_bar.hide()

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

    def _clear_resize_anchor(self, seq):
        if seq == self._resize_seq:
            self._resize_anchor_pos = None

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w, h = self.width(), self.height()
        # 横向缩放会改变正文换行；先记住当前首行，重排后按文档位置对齐回来
        anchor = self._resize_anchor_pos
        if self.book and anchor is None:
            anchor = self._reader_top_local_pos()
            self._resize_anchor_pos = anchor
        if anchor is not None and anchor >= 0:
            self._resize_seq += 1
            seq = self._resize_seq
            for delay in (0, 80, 200):
                QTimer.singleShot(delay, lambda p=anchor: self.reader.align_pos_to_top(p))
            QTimer.singleShot(320, lambda seq=seq: self._clear_resize_anchor(seq))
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
        self._stealth_armed = False
        self._layout_handles()
        self.top_bar.adjust_for_width(self.width())

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.WindowStateChange:
            # 从最小化恢复（点任务栏）时鼠标通常不在窗口内，重新等进入一次
            self._stealth_armed = False

    def closeEvent(self, e):
        self.progress_save_timer.stop()
        self.toc_refresh_timer.stop()
        self.geometry_timer.stop()
        if self.cfg_save_timer.isActive():
            self._flush_cfg_save()  # 防抖中的设置别丢
        self._stop_shelf_scan()
        self.side_panel.settings_page.stop_probe()
        for attr in ("_probe_all_thread", "_update_dl_thread"):
            thread = getattr(self, attr, None)
            if thread is None:
                continue
            setattr(self, attr, None)
            try:
                thread.cancel()
            except Exception:
                pass
            _orphan_qthread(thread, 1500)
        self.save_progress()
        if self._net_dialog is not None:
            try:
                self._net_dialog.close()
            except RuntimeError:
                pass
        SETTINGS.setValues({
            "window/geometry": self.saveGeometry(),
            "window/maximized": self.isMaximized(),
        })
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
