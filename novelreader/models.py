"""书源数据对象与书源基类。"""

import threading

# 请求级域名覆盖：只对当前线程、指定书源实例生效（镜像切换时用，不污染共享单例）
_override_state = threading.local()

_OVERRIDE_FIELDS = ("home", "referer", "mobile", "alt_home", "timeout")


class source_home_override:
    """在 with 块内临时把某个书源的 home 及其派生地址换成指定值。

    只改当前线程看到的值，书源对象本身的 home 保持不变；请求验证成功后由调用方
    再提交全局主域名。同一个线程里可以嵌套（后进入的覆盖先生效）。
    """

    def __init__(self, source, fields):
        self._source = source
        self._fields = dict(fields or {})

    def __enter__(self):
        stack = getattr(_override_state, "stack", None)
        if stack is None:
            stack = []
            _override_state.stack = stack
        stack.append((self._source, self._fields))
        return self

    def __exit__(self, exc_type, exc, tb):
        stack = getattr(_override_state, "stack", None) or []
        for i in range(len(stack) - 1, -1, -1):
            if stack[i][0] is self._source and stack[i][1] is self._fields:
                del stack[i]
                break
        return False


# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class BookHit:
    """搜索结果条目。"""

    __slots__ = ("title", "author", "url", "latest", "status", "size", "extra",
                 "source_key")

    def __init__(self, title, url, author="", latest="", status="", size="", extra=None):
        self.title = title.strip()
        self.url = url
        self.author = author.strip()
        self.latest = latest.strip()
        self.status = status.strip()
        self.size = size.strip()
        self.extra = extra or {}
        self.source_key = ""  # 聚合搜索时标明结果来自哪个书源

    def describe(self):
        parts = [self.title]
        if self.author:
            parts.append("作者：%s" % self.author)
        if self.status:
            parts.append(self.status)
        if self.size:
            parts.append(self.size)
        if self.extra.get("chapters"):
            parts.append("%s章" % self.extra["chapters"])
        if self.latest:
            parts.append("最新：%s" % self.latest)
        return "  |  ".join(parts)

class ChapterRef:
    __slots__ = ("title", "url")

    def __init__(self, title, url):
        self.title = title.strip()
        self.url = url

class SearchPage:
    __slots__ = ("hits", "page", "total_pages")

    def __init__(self, hits, page=1, total_pages=1):
        self.hits = hits
        self.page = page
        self.total_pages = max(1, total_pages)

class BookMeta:
    __slots__ = ("title", "author", "status", "update", "intro", "source_name",
                 "book_url", "total_chapters", "toc_report")

    def __init__(self, title="", author="", status="", update="", intro="",
                 source_name="", book_url=""):
        self.title = title
        self.author = author
        self.status = status
        self.update = update
        self.intro = intro
        self.source_name = source_name
        self.book_url = book_url
        self.total_chapters = 0  # 站点声明的总章数（0 表示未知，用于目录完整性校验）
        self.toc_report = None  # 目录自检结果（见 sources.toccheck.analyze_toc）

class BookFile:
    """整本文件型书源（如知轩藏书）的书籍信息。"""

    __slots__ = ("title", "author", "status", "size_text", "words", "proof",
                 "category", "intro", "file_url", "file_name", "source_name",
                 "book_url")

    def __init__(self, source_name="", book_url=""):
        self.title = ""
        self.author = ""
        self.status = ""
        self.size_text = ""
        self.words = ""
        self.proof = ""
        self.category = ""
        self.intro = ""
        self.file_url = ""
        self.file_name = ""
        self.source_name = source_name
        self.book_url = book_url

class BookSource:
    key = ""
    name = ""
    home = ""
    encoding = None  # None 表示按页面 charset 自动判断
    referer = None
    supports_paging = False
    note = ""  # 设置页展示的结构说明
    concurrency = 4  # 同时抓取的章节数；请求起始间隔由 REQUEST_INTERVAL 按域名控制
    supports_direct_download = False  # True 表示整本文件直下，没有章节页
    probe_keyword = "斗破苍穹"  # 设置页“测试当前书源”用的样例关键词
    timeout = None  # 单次请求超时（秒），None 用全局默认
    enabled = True  # 可在 sources.json 里设为 false 停用
    mirror_homes = ()  # 镜像域名候选（主域名失败时依次尝试，可用后缓存）

    def __getattribute__(self, name):
        if name in _OVERRIDE_FIELDS:
            stack = getattr(_override_state, "stack", None)
            if stack:
                for src, fields in reversed(stack):
                    if src is self and name in fields:
                        return fields[name]
        return object.__getattribute__(self, name)

    def search(self, keyword, page=1):
        raise NotImplementedError

    def toc(self, book_url):
        """返回 (BookMeta, [ChapterRef...])。"""
        raise NotImplementedError

    def chapter_text(self, url):
        raise NotImplementedError
