"""阅读设置默认值与读写（cfg/*）。"""

from .net import set_insecure_ssl
from .settings import SETTINGS
from .sources import BOOK_SOURCES
from .themes import THEMES

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
DEFAULTS = {
    "font_family": "",
    "font_size": 18,
    "line_height": 1.7,
    "para_spacing": 8,
    "indent": 2,
    "margin": 56,
    "theme": "night",
    "text_brightness": 50,
    "bg_purity": 0,
    "panel_width": 0,
    "book_source": "bqg9",  # 新增：默认书源
    "file_encoding": "",  # 空 = 自动识别
    "stealth_hide": False,  # 鼠标移出窗口自动隐身
    "insecure_ssl": False,  # 忽略 HTTPS 证书错误（默认校验，仅个别站点需要时再开）
    "remember_last_book": True,  # 启动时自动打开上次读的书并回到上次位置
    "check_update": True,  # 启动时自动检查 GitHub 新版本
    "auto_check_sources": True,  # 书源健康记录超过 7 天时启动后自动巡检一次
}

ENCODING_CHOICES = [
    ("自动识别", ""),
    ("UTF-8", "utf-8"),
    ("GB18030", "gb18030"),
    ("GBK", "gbk"),
    ("Big5", "big5"),
    ("UTF-16 LE", "utf-16-le"),
    ("UTF-16 BE", "utf-16-be"),
]

ENCODING_VALUES = {code for _, code in ENCODING_CHOICES if code}

MIN_W = 520

MIN_H = 150

DEFAULT_W = 900

DEFAULT_H = 700

WELCOME = """把 TXT 或 EPUB 拖进窗口，或按 Ctrl+O 打开。

点顶部“书架”可以浏览文件夹里的小说，并且可以使用“网络搜书”功能。
点顶部“快捷键”查看所有快捷键。

Ctrl+K        命令面板
Ctrl+F        搜索
Ctrl+B        添加书签
F11           全屏
Ctrl+Shift+H  全局隐藏 / 显示（含网络搜书窗口）
Ctrl+Shift+J  全局切换纯净模式
Esc           关闭面板 / 退出全屏 / 退出纯净模式

鼠标移到窗口顶部或底部，会浮出控制栏。"""

def load_cfg():
    cfg = dict(DEFAULTS)
    for k, default in DEFAULTS.items():
        v = SETTINGS.value("cfg/" + k, default)
        if k in ("font_size", "para_spacing", "indent", "margin",
                 "text_brightness", "bg_purity", "panel_width"):
            try:
                cfg[k] = int(v)
            except Exception:
                pass
        elif k == "line_height":
            try:
                cfg[k] = float(v)
            except Exception:
                pass
        elif k in ("stealth_hide", "insecure_ssl", "remember_last_book",
                   "check_update", "auto_check_sources"):
            if isinstance(v, bool):
                cfg[k] = v
            else:
                cfg[k] = str(v).strip().lower() in ("1", "true", "yes", "on")
        else:
            cfg[k] = str(v)
    if cfg["theme"] not in THEMES:
        cfg["theme"] = "night"
    cfg["text_brightness"] = max(0, min(100, int(cfg.get("text_brightness", 50))))
    cfg["bg_purity"] = max(0, min(100, int(cfg.get("bg_purity", 0))))
    cfg["panel_width"] = max(0, min(620, int(cfg.get("panel_width", 0))))
    if cfg["book_source"] not in BOOK_SOURCES:
        cfg["book_source"] = "bqg9"
    if cfg.get("file_encoding") not in ENCODING_VALUES:
        cfg["file_encoding"] = ""

    if not SETTINGS.value("migrated/night_default", False, type=bool):
        cfg["theme"] = "night"
        SETTINGS.setValue("cfg/theme", "night")
        SETTINGS.setValue("migrated/night_default", True)
    set_insecure_ssl(cfg.get("insecure_ssl", False))
    return cfg

def save_cfg(cfg):
    # 所有配置项一次写入（只落盘一次），避免每个键都重写整个 settings.json
    SETTINGS.setValues({"cfg/" + k: v for k, v in cfg.items()})
    set_insecure_ssl(cfg.get("insecure_ssl", False))
