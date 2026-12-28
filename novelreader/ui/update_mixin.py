"""主窗口的更新流程（检查 / 下载 / 校验替换）。"""

import os
import sys
import time
from PySide6.QtCore import QProcess, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog
from .. import APP_NAME, APP_VERSION, UPDATE_RELEASES_URL
from ..logs import log_note
from ..paths import _app_data_dir
from ..settings import SETTINGS
from ..threads import UpdateCheckThread, UpdateDownloadThread
from ..update import (
    asset_sha256, auto_install_block_reason, pick_update_asset, replace_executable)


class UpdateMixin:
    """主窗口的更新流程（检查 / 下载 / 校验替换）。"""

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
        body = notes or "是否下载新版本？"
        download_btn = None
        if asset is not None and asset_sha256(asset):
            download_btn = box.addButton("下载新版本", QMessageBox.AcceptRole)
        elif asset is not None:
            # 更新包会替换程序自身：缺少 SHA-256 校验信息时不提供自动下载安装
            body += ("\n\n这个版本的更新包缺少 SHA-256 校验信息，程序不会自动下载安装；"
                     "请打开下载页手动下载。")
        box.setInformativeText(body)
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
        self._update_dl_asset = asset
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
        asset = getattr(self, "_update_dl_asset", None) or {}
        self._update_dl_info = None
        self._update_dl_asset = None
        if not ok:
            if err and "取消" not in str(err):
                QMessageBox.warning(
                    self, "下载新版本",
                    "下载更新包失败：\n%s\n\n可以稍后重试，或打开 Releases 页面手动下载。" % err)
            return
        verified = None
        if thread is not None and hasattr(thread, "digest_verified"):
            verified = bool(thread.digest_verified)
        if verified is None:
            verified = bool(asset_sha256(asset))
        if not verified:
            QMessageBox.warning(
                self, "下载新版本",
                "更新包缺少 SHA-256 校验信息，没有做完整性校验，程序不会自动替换。\n"
                "文件已保留：%s\n\n请打开 Releases 页面手动下载安装。" % path)
            return
        self._prompt_install_update(info, path, asset)

    def _prompt_install_update(self, info, path, asset=None):
        reason = auto_install_block_reason(asset, path)
        can_replace = not reason
        box = QMessageBox(self)
        box.setWindowTitle("更新已下载")
        box.setIcon(QMessageBox.Information)
        box.setText("新版本 %s 已下载" % (info.get("version") or ""))
        box.setInformativeText(
            "文件：%s\n\n%s" % (
                path,
                "可以直接替换当前程序并重启（旧文件改名成 .old，下次启动自动删除）。"
                if can_replace else reason))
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
