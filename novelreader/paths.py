"""应用数据目录、默认书架目录与打包资源路径。"""
import os
import sys

from PySide6.QtCore import QStandardPaths

from . import APP_NAME


def _app_data_dir():
    """应用数据目录：%APPDATA%\\MinimalReader（Linux/macOS 为 ~/.config/MinimalReader）。

    设置文件、缓存、封面、日志都放在这里，卸载/备份只需处理这一个目录。
    """
    base = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
    return os.path.join(base, "MinimalReader")


def default_shelf_dir():
    """默认书架/下载目录：文档\\NovelReader（不依赖 exe 所在目录是否可写）。"""
    base = ""
    try:
        base = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
    except Exception:
        base = ""
    if not base:
        base = os.path.join(os.path.expanduser("~"), "Documents")
    return os.path.normpath(os.path.join(base, APP_NAME))


def _resource_path(name):
    """资源文件路径：源码运行时用项目根目录，打包后从 PyInstaller 的 _MEIPASS 取。"""
    base = getattr(sys, "_MEIPASS", None)
    if not base:
        # 本文件在 <项目根>/novelreader/paths.py，上两级才是项目根
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)
