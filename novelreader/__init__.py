"""NovelReader 桌面小说阅读器。

包结构：
    paths.py      应用数据目录 / 默认书架 / 打包资源路径
    settings.py   设置存储（%APPDATA%\\MinimalReader\\settings.json）
    logs.py       异常与运行日志
    net.py        网络抓取（限速、缓存、编码、HTTP、更新检查）
    htmlutil.py   HTML 切片与正文清洗
    models.py     数据对象与书源基类
    sources/      内置书源实现 + sources.json 配置 / 镜像域名匹配
    config.py     阅读设置默认值与读写
    themes.py     主题配色与全局 QSS
    utils.py      文件名 / 元数据 / 封面 / 编码等工具
    book.py       Book（TXT / EPUB 解析与分段）
    threads.py    后台线程（搜索 / 下载 / 连载更新 / 探测 / 刷新目录 / 更新检查）与断点扫描
    book_update.py 连载书增量更新：章节对齐与只追加新章节
    book_delete.py 删除本地书籍：文件、附属文件与阅读记录清理
    toc_cache.py  目录（TOC）持久化缓存（7 天 TTL）
    update.py     更新包多下载源、SHA-256 校验与替换可执行文件
    ui/           界面（主窗口 + 更新/隐身/书架 mixin、设置页、书架、网络搜书等）
    hotkeys.py    全局快捷键（keyboard 可选依赖）
    app.py        启动入口（单实例、闪屏、主循环）
"""
import os

APP_NAME = "NovelReader"
APP_VERSION = "1.11.0"
__version__ = APP_VERSION

UPDATE_REPO = "dbsrjcf-666/NovelReader"
UPDATE_API_URL = "https://api.github.com/repos/%s/releases/latest" % UPDATE_REPO
UPDATE_RELEASES_URL = "https://github.com/%s/releases" % UPDATE_REPO

# 更新包下载的国内镜像前缀（按顺序尝试）：镜像地址后面直接拼 github.com 的下载链接。
# 官方直连失败时才用；镜像站换域名很勤，可在 settings.json 的 update/mirrors 里改，
# 设成 [] 就只用官方地址。下载后有 SHA-256 校验兜底。
UPDATE_MIRROR_PREFIXES = (
    "https://gh.ddlc.top/",
    "https://ghproxy.net/",
    "https://gh-proxy.com/",
    "https://ghfast.top/",
)

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
