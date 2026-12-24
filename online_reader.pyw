#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
无边框桌面小说阅读器（含纯净模式、书架、快捷键说明、网络书源）
依赖: 见 requirements.txt（pip install -r requirements.txt）
可选: pip install requests（复用连接，章节下载更快；未安装自动回退）
可选: pip install httpx[http2] brotli（天天小说库等文本站走 HTTP/2 + Brotli 下载更快）
可选: pip install keyboard
运行: 双击本文件，或 python online_reader.pyw [book.txt|book.epub]

程序主体在 novelreader/ 包里（core / sources / ui 分层），本文件只保留启动引导。

双击时 Windows 用 py 启动器挑默认解释器（可能不是装了 PySide6 的那个），
文件开头有一小段引导逻辑：发现当前解释器没有 PySide6 会自动改用项目里
的 .venv 或 py -0p 里任一可用的解释器重启，找不到才弹窗说明原因。

内置书源:
    笔趣阁      https://www.bqg9.xyz          逐章抓取
    搬山人小说网 https://www.banshanren.app/  自动匹配可用站点（回家的路）
    天空书屋    https://m.tkshuw.com          逐章抓取
    知轩藏书    https://zxcs.zip              精校 TXT 整本直下（无章节页，支持断点续传）
    80小说网    https://www.80txt.net         逐章抓取（正文为 base64 段落）
    云轩阁      https://www.yunxuange.com      逐章抓取（目录/正文均分页）
    奇书网      https://www.qishuxia.com      整本 TXT 直下（无章节页，支持断点续传）
    宝书网      https://www.baoshubook.com    逐章抓取（getdlist 接口补全目录）
    书库小说    http://www.sjshuku.com         逐章抓取（详情页整本目录）
    天天小说库  https://www.ttnovels.com     已注册（裸域易 503，优先 www）
"""

import os
import subprocess
import sys

# ---------------- 启动引导（必须在 import PySide6 之前） ----------------
# 双击 .pyw 时 Windows 走 py 启动器（C:\Windows\pyw.exe），它会选“最新的”
# Python，而不是项目 .venv。默认解释器没装 PySide6 时 pythonw 不显示任何
# 错误、双击看起来就是“没反应”，所以这里先自检并换解释器重启自己。

_BOOT_FLAG = "NR_READER_BOOTSTRAPPED"
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _boot_log(message):
    """引导阶段的日志：此时还没装好 PySide6，不能依赖 Qt 和 SETTINGS。"""
    try:
        import time
        base = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
        folder = os.path.join(base, "MinimalReader", "logs")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "boot.log"), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message))
    except Exception:
        pass


def _boot_pythonw(path):
    """python.exe → 同目录 pythonw.exe，重启后不弹黑框。"""
    folder, name = os.path.split(path)
    if name.lower() in ("python.exe", "python3.exe"):
        cand = os.path.join(folder, "pythonw.exe")
        if os.path.isfile(cand):
            return cand
    return path


def _boot_has_pyside6(python):
    try:
        proc = subprocess.run(
            [python, "-c", "import PySide6"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=30, creationflags=_CREATE_NO_WINDOW)
        return proc.returncode == 0
    except Exception:
        return False


def _boot_candidates():
    """先找项目内的 venv，再问 py 启动器要一份解释器清单（新的在前）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    paths = []
    for rel in (os.path.join(".venv", "Scripts", "python.exe"),
                os.path.join("venv", "Scripts", "python.exe"),
                os.path.join(".venv", "Scripts", "pythonw.exe"),
                os.path.join("venv", "Scripts", "pythonw.exe")):
        path = os.path.join(here, rel)
        if os.path.isfile(path):
            paths.append(path)
    try:
        out = subprocess.run(["py", "-0p"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=20,
                             creationflags=_CREATE_NO_WINDOW)
        text = out.stdout.decode("utf-8", "replace")
        for line in text.splitlines():
            # 形如 " -V:3.10          C:\...\Python310\python.exe"（* 标记默认）
            parts = line.replace("*", " ").split()
            if parts and parts[-1].lower().endswith(("python.exe", "pythonw.exe")):
                paths.append(parts[-1])
    except Exception:
        pass

    seen = {os.path.normcase(os.path.abspath(sys.executable))}
    for path in paths:
        try:
            key = os.path.normcase(os.path.abspath(path))
        except Exception:
            continue
        if key in seen or not os.path.isfile(path):
            continue
        seen.add(key)
        yield path


def _boot_relaunch():
    """找一个装了 PySide6 的解释器重启自己；成功返回 True。"""
    if os.environ.get(_BOOT_FLAG):
        return False  # 子进程也缺 PySide6：别再递归启动
    script = os.path.abspath(__file__)
    for cand in _boot_candidates():
        if not _boot_has_pyside6(cand):
            continue
        exe = _boot_pythonw(cand)
        env = dict(os.environ)
        env[_BOOT_FLAG] = "1"
        try:
            subprocess.Popen([exe, script] + sys.argv[1:], env=env,
                             creationflags=_CREATE_NO_WINDOW)
        except Exception as e:
            _boot_log("用 %s 重启失败：%s" % (exe, e))
            continue
        _boot_log("当前解释器 %s 缺少 PySide6，已改用 %s 启动"
                  % (sys.executable, exe))
        return True
    return False


def _boot_fail():
    here = os.path.dirname(os.path.abspath(__file__))
    venv_py = os.path.join(here, ".venv", "Scripts", "pythonw.exe")
    message = (
        "没有找到装有 PySide6 的 Python 解释器，程序无法启动。\n\n"
        "当前解释器：%s\n\n"
        "双击 .pyw 时 Windows 使用默认 Python（py 启动器），"
        "未必是项目里装了 PySide6 的那个环境。\n\n"
        "解决办法（任选其一）：\n"
        "1. 装好依赖后直接运行项目环境：\n   \"%s\" -m pip install PySide6\n"
        "2. 或用项目自带环境启动：\n   \"%s\" \"%s\"\n"
        "3. 也可在命令行执行 py -3.10 online_reader.pyw（指定版本）\n\n"
        "诊断记录：%%APPDATA%%\\MinimalReader\\logs\\boot.log"
        % (sys.executable, sys.executable, venv_py,
           os.path.join(here, "online_reader.pyw")))
    _boot_log("启动失败：%s" % message.replace("\n", " | "))
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message,
                                             "小说阅读器无法启动", 0x10)
        except Exception:
            pass


try:
    import PySide6  # noqa: F401
except ImportError:
    if _boot_relaunch():
        raise SystemExit(0)
    _boot_fail()
    raise SystemExit(1)

# ---------------- 程序入口 ----------------
# 主体代码已拆分为 novelreader 包（core/书源/界面分层），这里只保留
# “双击 .pyw 时换解释器”的启动引导，然后交给 novelreader.app.main 启动。

from novelreader.app import main

if __name__ == "__main__":
    main()
