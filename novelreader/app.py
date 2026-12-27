"""应用入口：单实例、启动流程与主循环。"""

import os
import sys
import time
from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox
from .logs import install_exception_hooks, log_exception, log_note
from .paths import _app_data_dir, _resource_path
from .settings import SETTINGS
from .sources import apply_source_config
from .threads import _orphan_threads
from .ui.main_window import MainWindow
from .update import cleanup_old_executable

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
def _hard_exit(code=0):
    """进程退出兜底：仍有网络 QThread 在跑时，跳过 Qt 析构直接结束进程。

    Python 退出阶段会析构 _orphan_threads 里的 QThread，而 Qt 对仍运行的
    QThread 直接 abort。Windows 上先 TerminateProcess 可跳过 DLL 清理，
    避免 “QThread: Destroyed while thread is still running” 崩溃。
    """
    try:
        if os.name == "nt":
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            k32.TerminateProcess(k32.GetCurrentProcess(), int(code))
    except Exception:
        pass
    os._exit(int(code))

SINGLE_INSTANCE_KEY = "MinimalReader.NovelReader.instance"

def notify_existing_instance(key, timeout_ms=600):
    """能连上已有实例的本地套接字说明它还在跑，通知它显示窗口后返回 True。"""
    sock = QLocalSocket()
    sock.connectToServer(key)
    if not sock.waitForConnected(timeout_ms):
        return False
    try:
        sock.write(b"activate")
        sock.flush()
        sock.waitForBytesWritten(timeout_ms)
        sock.disconnectFromServer()
    except Exception:
        pass
    return True

class SingleInstanceGuard:
    """单实例锁：避免两个进程同时写设置文件和同一 .part 断点文件。

    锁用 QLockFile（跨进程独占、进程被杀后按 PID 自动判陈旧），本地套接字
    只负责“把已开窗口唤到前台”。不能用 QLocalServer 当锁：Windows 的命名
    管道允许多个同名实例，listen() 会同时成功。
    """

    def __init__(self, key, lock_path=None):
        self.key = key
        self.window = None
        self.acquired = False
        self.server = None
        lock_path = lock_path or os.path.join(_app_data_dir(), "novelreader.lock")
        try:
            os.makedirs(os.path.dirname(lock_path), exist_ok=True)
        except OSError:
            pass
        self.lock = QLockFile(lock_path)
        self.lock.setStaleLockTime(0)  # 只按进程是否存活判陈旧，崩溃后能立即接管
        try:
            self.acquired = bool(self.lock.tryLock(100))
        except Exception:
            self.acquired = False
        if not self.acquired:
            return
        self._listen()

    def _listen(self):
        if self.server is None:
            self.server = QLocalServer()
            self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
            self.server.newConnection.connect(self._on_new_connection)
        if not self.server.listen(self.key):
            QLocalServer.removeServer(self.key)
            self.server.listen(self.key)

    def break_stale_lock(self):
        """锁“被占用”却没有任何实例响应：多半是崩溃后 PID 被复用，清掉重试。"""
        if self.acquired:
            return True
        try:
            if self.lock.error() != QLockFile.LockFailedError:
                return False  # 文件建不出来（权限/目录问题），别删别人的锁
            self.lock.removeStaleLockFile()
            self.acquired = bool(self.lock.tryLock(200))
        except Exception:
            return False
        if self.acquired:
            self._listen()
        return self.acquired

    def lock_error(self):
        try:
            return str(self.lock.error())
        except Exception:
            return ""

    def notify_primary(self, attempts=10, interval=0.2):
        """已有实例时调用：等对方的本地套接字就绪并唤醒它的窗口。"""
        for _ in range(max(1, attempts)):
            if notify_existing_instance(self.key, 400):
                return True
            time.sleep(interval)
        return False

    def attach(self, window):
        self.window = window

    def _on_new_connection(self):
        conn = self.server.nextPendingConnection()
        if conn is not None:
            try:
                conn.disconnectFromServer()
            except Exception:
                pass
            conn.deleteLater()
        if self.window is not None:
            self.window.restore_from_second_instance()

    def close(self):
        try:
            if self.server is not None:
                self.server.close()
                QLocalServer.removeServer(self.key)
        except Exception:
            pass
        if self.acquired:
            try:
                self.lock.unlock()
            except Exception:
                pass
            self.acquired = False

class SafeApplication(QApplication):
    """兜住 Qt 事件/槽函数里的异常：写日志后继续跑，避免 .pyw 里静默失效。"""

    def notify(self, receiver, event):
        try:
            return super().notify(receiver, event)
        except Exception:
            log_exception("qt-event:%s" % type(receiver).__name__)
            return False

def _apply_window_icon(app):
    path = _resource_path("app_icon.ico")
    if not os.path.isfile(path):
        return
    icon = QIcon(path)
    if not icon.isNull():
        app.setWindowIcon(icon)

def _close_splash():
    """打包带启动闪屏（PyInstaller Splash）时，主窗显示后关掉闪屏。"""
    try:
        import pyi_splash  # type: ignore
        pyi_splash.close()
    except Exception:
        pass

def _confirm_parallel_start(lock_error=""):
    """单实例锁恢复失败时问用户：继续可能和已在运行的实例抢设置/断点文件。"""
    box = QMessageBox()
    box.setWindowTitle("可能已有一个 NovelReader 在运行")
    box.setIcon(QMessageBox.Warning)
    box.setText("无法接管单实例锁，也没能唤醒已经在运行的窗口。")
    box.setInformativeText(
        "如果确实有另一个实例在运行，继续启动可能出现两个窗口同时写设置文件、\n"
        "同一本书的下载断点互相覆盖。\n\n"
        "建议先关掉已经打开的窗口；确认没有在运行的话可以继续。\n\n"
        "锁信息：%s" % (lock_error or "未知"))
    continue_btn = box.addButton("仍然启动", QMessageBox.AcceptRole)
    box.addButton("退出", QMessageBox.RejectRole)
    box.setDefaultButton(continue_btn)
    box.exec()
    return box.clickedButton() is continue_btn


def main():
    install_exception_hooks()
    cleanup_old_executable()  # 上次“下载更新并替换”留下的 .old，旧进程已退出就能删了
    # 旧版本设置存在注册表里；首次启动新版本时自动迁移到 settings.json（只做一次）
    try:
        moved = SETTINGS.migrate_from_registry()
        if moved:
            log_note("已把 %d 项设置从注册表迁移到 %s" % (moved, SETTINGS.fileName()))
    except Exception:
        log_exception("settings-migrate")
    apply_source_config()
    app = SafeApplication(sys.argv)
    app.setApplicationName("Microsoft Word")
    _apply_window_icon(app)

    guard = SingleInstanceGuard(SINGLE_INSTANCE_KEY)
    if not guard.acquired:
        # 已有实例在跑：唤醒它的窗口后本进程退出（等对方套接字就绪再连）
        if guard.notify_primary():
            log_note("已有实例在运行，本次启动只唤醒窗口后退出")
            _close_splash()
            return
        # 既拿不到锁又没人应答：多半是崩溃残留/权限问题。以前是静默继续启动，
        # 但两个实例会同时写设置/断点文件，所以改为让用户明确选择。
        if not guard.break_stale_lock():
            log_note("单实例锁不可用（%s），询问用户是否继续启动" % guard.lock_error())
            if not _confirm_parallel_start(guard.lock_error()):
                log_note("用户选择退出，避免与已有实例同时写设置/断点")
                _close_splash()
                return
            log_note("用户选择仍然启动（可能有两个实例同时运行）")
        else:
            log_note("已清理残留的单实例锁并继续启动")

    win = MainWindow()
    guard.attach(win)
    win._instance_guard = guard
    win.show()
    _close_splash()
    win.raise_()
    win.activateWindow()
    win.ensure_visible()
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        QTimer.singleShot(100, lambda: win.open_book(sys.argv[1]))
    else:
        QTimer.singleShot(150, win.maybe_reopen_last_book)
        QTimer.singleShot(400, win.maybe_show_first_run)
    QTimer.singleShot(2500, win.maybe_check_update)
    QTimer.singleShot(4500, win.maybe_auto_probe_sources)
    code = app.exec()
    try:
        win._instance_guard.close()
    except Exception:
        pass
    # 仍有网络线程在跑时，解释器退出会析构 QThread 并 abort；这些线程已经
    # 脱离窗口、保存了断点，直接结束进程比卡住/崩溃更安全。
    if any(t.isRunning() for t in _orphan_threads):
        _hard_exit(code)
    sys.exit(code)
