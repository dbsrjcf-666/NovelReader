"""错误日志与运行记录：%APPDATA%\\MinimalReader\\logs。"""
import os
import sys
import threading
import time
import traceback

from .paths import _app_data_dir

_LOG_KEEP_FILES = 5
_LOG_FOLDER_CACHE = []


def _log_folder():
    if _LOG_FOLDER_CACHE:
        folder = _LOG_FOLDER_CACHE[0]
    else:
        folder = os.path.join(_app_data_dir(), "logs")
        _LOG_FOLDER_CACHE.append(folder)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        return ""
    return folder


def _prune_log_files(folder, keep=_LOG_KEEP_FILES):
    try:
        files = [os.path.join(folder, name) for name in os.listdir(folder)
                 if name.startswith("error-") and name.endswith(".log")]
    except OSError:
        return
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for path in files[keep:]:
        try:
            os.remove(path)
        except OSError:
            pass


def log_exception(kind, exc_type=None, exc=None, tb=None):
    """把未捕获异常追加到 logs/error-YYYYMMDD.log，只保留最近几个文件。"""
    folder = _log_folder()
    if not folder:
        return
    if exc_type is None:
        exc_type, exc, tb = sys.exc_info()
    try:
        path = os.path.join(folder, "error-%s.log" % time.strftime("%Y%m%d"))
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n===== %s %s =====\n"
                    % (kind, time.strftime("%Y-%m-%d %H:%M:%S")))
            f.write("".join(traceback.format_exception(exc_type, exc, tb)))
    except Exception:
        return
    _prune_log_files(folder)


def log_note(message):
    """记一条非异常信息（启动、单实例等），方便事后看 .pyw 里发生了什么。"""
    folder = _log_folder()
    if not folder:
        return
    try:
        with open(os.path.join(folder, "app.log"), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message))
    except Exception:
        pass


def install_exception_hooks():
    """接管 sys/threading/unraisable 的异常出口，全部写日志后再照常打印。"""
    def hook(exc_type, exc, tb):
        log_exception("uncaught", exc_type, exc, tb)
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook

    if hasattr(threading, "excepthook"):
        def thread_hook(args):
            if args.exc_type is SystemExit:
                return
            name = getattr(getattr(args, "thread", None), "name", "?")
            log_exception("thread:%s" % name, args.exc_type,
                          args.exc_value, args.exc_traceback)
        threading.excepthook = thread_hook

    if hasattr(sys, "unraisablehook"):
        def unraisable_hook(args):
            log_exception("unraisable", args.exc_type,
                          args.exc_value, args.exc_traceback)
        sys.unraisablehook = unraisable_hook
