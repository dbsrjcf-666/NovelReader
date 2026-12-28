"""主题配色、亮度/纯净度计算与全局 QSS。"""

from PySide6.QtGui import QColor
from .utils import default_font_family

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
THEMES = {
    "day": {
        "bg": "#fafafa", "fg": "#222222", "panel": "#ffffff",
        "bar": "#f5f5f5", "border": "#e0e0e0", "hover": "#e8e8e8",
        "scroll": "#c0c0c0", "accent": "#3b82f6",
        "fg_min": "#999999", "fg_max": "#000000",
    },
    "night": {
        "bg": "#1a1a1a", "fg": "#c8c8c8", "panel": "#242424",
        "bar": "#1f1f1f", "border": "#333333", "hover": "#333333",
        "scroll": "#555555", "accent": "#60a5fa",
        "fg_min": "#666666", "fg_max": "#ffffff",
    },
    "sepia": {
        "bg": "#f4ecd8", "fg": "#3a3226", "panel": "#f4ecd8",
        "bar": "#eee2c8", "border": "#d8c9a8", "hover": "#e4d5b8",
        "scroll": "#b8a888", "accent": "#a06a2c",
        "fg_min": "#8a7a60", "fg_max": "#1a150e",
    },
}

def blend_color(c1, c2, t):
    t = max(0.0, min(1.0, t))
    r = int(c1.red() + (c2.red() - c1.red()) * t)
    g = int(c1.green() + (c2.green() - c1.green()) * t)
    b = int(c1.blue() + (c2.blue() - c1.blue()) * t)
    return QColor(r, g, b)

def compute_bg(theme, purity):
    """背景纯度：越高背景色越浓（暗色趋近纯黑、浅色趋近纯白），不改变色相。"""
    base = QColor(theme["bg"])
    p = max(0.0, min(100.0, float(purity))) / 100.0
    if p <= 0:
        return base
    h, s, v, a = base.getHsv()
    if h < 0:
        h = 0
    # 提饱和，低纯度主题也能看出“变浓”
    s = min(255, int(round(s * (1.0 + 1.6 * p))))
    if v < 128:
        v = max(0, int(round(v * (1.0 - p))))
    else:
        v = min(255, int(round(v + (255 - v) * p)))
    return QColor.fromHsv(h, s, v, a)

def compute_fg(theme, brightness):
    base = QColor(theme["fg"])
    b = max(0, min(100, int(brightness)))
    if b == 50:
        return base
    if b < 50:
        t = (50 - b) / 50.0
        return blend_color(base, QColor(theme.get("fg_min", "#888888")), t)
    t = (b - 50) / 50.0
    return blend_color(base, QColor(theme.get("fg_max", "#ffffff")), t)

QSS_TEMPLATE = """
* { font-family: "%(font)s"; }
QWidget { background: %(panel)s; color: %(fg)s; }
#TopBar { background: %(bar)s; border-bottom: 1px solid %(border)s; }
#BottomBar { background: %(bar)s; border-top: 1px solid %(border)s; }
#SearchBar { background: %(bar)s; border-bottom: 1px solid %(border)s; }
#SidePanel { background: %(panel)s; border-right: 1px solid %(border)s; }
QToolButton {
    border: none; padding: 5px 10px; border-radius: 5px;
    background: transparent; color: %(fg)s;
}
QToolButton:hover { background: %(hover)s; }
QToolButton#CloseBtn:hover { background: #e81123; color: white; }
QLabel#BarTitle { font-weight: 600; padding-left: 4px; }
QLabel#PanelTitle { font-weight: 600; font-size: 15px; }
QLabel#ShelfFolder { color: %(fg)s; font-size: 12px; }
QLabel#ShelfCount { color: %(fg)s; font-size: 12px; }
QGroupBox#SourceGroup {
    border: 1px solid %(border)s; border-radius: 8px; margin-top: 10px;
}
QGroupBox#SourceGroup::title {
    subcontrol-origin: margin; left: 10px; padding: 0 4px; color: %(fg)s;
}
QLabel#SourceName { font-size: 13px; }
QLabel#SourceUrl { color: %(scroll)s; font-size: 11px; }
QLabel#SourceNote { color: %(scroll)s; font-size: 11px; }
QLabel#NetStatus, QLabel#NetPageLabel { color: %(scroll)s; font-size: 12px; }
QListWidget#NetResultList {
    background: %(bg)s; border: 1px solid %(border)s; border-radius: 6px;
}
QProgressBar {
    border: 1px solid %(border)s; border-radius: 6px; min-height: 16px;
    background: %(bg)s; color: %(fg)s; text-align: center;
}
QProgressBar::chunk { background: %(accent)s; border-radius: 5px; }
QLabel#ShortcutTitle { font-size: 16px; font-weight: 600; }
QListWidget { border: none; background: transparent; outline: none; }
QListWidget::item { padding: 8px 10px; border-radius: 5px; }
QListWidget::item:selected { background: %(accent)s; color: white; }
QListWidget::item:hover { background: %(hover)s; }
QListWidget#ShelfList { background: transparent; }
QListWidget#ShelfList::item {
    padding: 6px; border-radius: 6px; color: %(fg)s;
}
QListWidget#ShelfList::item:selected {
    background: %(accent)s; color: white;
}
QLineEdit {
    border: 1px solid %(border)s; border-radius: 6px;
    padding: 6px 10px; background: %(bg)s; color: %(fg)s;
}
QComboBox, QSpinBox, QDoubleSpinBox {
    border: 1px solid %(border)s; border-radius: 6px;
    padding: 4px 8px; background: %(bg)s; color: %(fg)s;
}
QPushButton {
    border: 1px solid %(border)s; border-radius: 6px;
    padding: 6px 12px; background: %(bar)s; color: %(fg)s;
}
QPushButton:hover { background: %(hover)s; }
QSlider::groove:horizontal { height: 4px; background: %(border)s; border-radius: 2px; }
QSlider::handle:horizontal {
    width: 12px; margin: -5px 0; border-radius: 6px; background: %(accent)s;
}
QScrollBar:vertical { width: 14px; background: transparent; margin: 0; }
QScrollBar::handle:vertical { background: %(scroll)s; border-radius: 4px; margin-right: 6px; min-height: 20px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { height: 0px; }
QMenu { background: %(panel)s; color: %(fg)s; border: 1px solid %(border)s; }
QMenu::item { padding: 6px 22px; }
QMenu::item:selected { background: %(accent)s; color: white; }
#Toast { background: rgba(0,0,0,0.78); color: white; border-radius: 8px; padding: 8px 16px; }
#CommandPalette { background: %(panel)s; border: 1px solid %(border)s; }
#ShortcutsDialog { background: %(panel)s; }
#BookDetailPage { background: %(panel)s; }
QLabel#DetailTitle { font-size: 18px; font-weight: 600; }
QLabel#DetailMeta { color: %(scroll)s; font-size: 11px; }
QLabel#DetailSection { font-size: 12px; font-weight: 600; }
QTextBrowser#DetailIntro {
    background: %(bg)s; border: 1px solid %(border)s; border-radius: 6px;
    padding: 6px 8px; color: %(fg)s;
}
QListWidget#DetailToc {
    background: %(bg)s; border: 1px solid %(border)s; border-radius: 6px;
}
QPushButton#PrimaryBtn {
    background: %(accent)s; color: white; border: none; border-radius: 6px;
    padding: 7px 16px; font-weight: 600;
}
QPushButton#PrimaryBtn:hover { background: %(accent)s; }
QPushButton#DangerBtn { color: #e5484d; }
QPushButton#DangerBtn:hover { background: rgba(229, 72, 77, 0.16); }
"""

def theme_qss(theme, cfg):
    d = dict(theme)
    d["font"] = cfg["font_family"] or default_font_family()
    return QSS_TEMPLATE % d
