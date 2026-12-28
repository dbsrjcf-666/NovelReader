"""主窗口的隐身 / 悬停显隐 / 老板键显示切换。"""

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QMessageBox
from ..config import save_cfg
from ..hotkeys import HAS_KEYBOARD
from ..logs import log_note


class StealthMixin:
    """主窗口的隐身 / 悬停显隐 / 老板键显示切换。"""

    def _global_toggle_visibility(self):
        self.global_toggle_signal.emit()

    def _global_toggle_camo(self):
        self.global_camo_signal.emit()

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
