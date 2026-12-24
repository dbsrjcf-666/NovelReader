"""全局快捷键的可选依赖（keyboard 库）。"""

try:
    import keyboard

    HAS_KEYBOARD = True
except Exception:  # ImportError 以及个别 Linux 环境的驱动异常都按未安装处理
    keyboard = None
    HAS_KEYBOARD = False
