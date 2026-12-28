"""目录（TOC）持久化缓存：%APPDATA%\\MinimalReader\\toc_cache。

目录抓取对宝书网这类慢站首次要 20 多秒；重新下载、断点恢复、书源诊断没必要每次都
重抓。按「书源 key + book_url」存一份 JSON，TTL 7 天。

两条保护：
- 目录自检判定不完整的目录不写入缓存（不能把坏目录固化 7 天）；
- 缓存文件损坏 / 过期时当作没命中并删掉，下次成功抓取会覆盖。

用户在网络搜书里点「刷新目录」可强制重抓（refresh=True）。
"""

import hashlib
import json
import os
import threading
import time

from .models import BookMeta, ChapterRef
from .paths import _app_data_dir

TOC_CACHE_TTL = 7 * 86400  # 秒
TOC_CACHE_MAX_FILES = 300  # 目录缓存最多保留多少个文件（按最近使用淘汰）
CACHE_DIRNAME = "toc_cache"


def toc_cache_dir():
    return os.path.join(_app_data_dir(), CACHE_DIRNAME)


def _cache_path(source_key, book_url):
    raw = "%s\n%s" % (str(source_key or ""), str(book_url or ""))
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()
    return os.path.join(toc_cache_dir(), digest + ".json")


def _to_entry(source_key, book_url, meta, chapters):
    return {
        "source_key": str(source_key or ""),
        "book_url": str(book_url or ""),
        "source_name": str(getattr(meta, "source_name", "") or ""),
        "title": str(getattr(meta, "title", "") or ""),
        "author": str(getattr(meta, "author", "") or ""),
        "status": str(getattr(meta, "status", "") or ""),
        "update": str(getattr(meta, "update", "") or ""),
        "intro": str(getattr(meta, "intro", "") or ""),
        "total_chapters": int(getattr(meta, "total_chapters", 0) or 0),
        "toc_report": getattr(meta, "toc_report", None),
        "chapters": [[str(getattr(c, "title", "") or ""),
                      str(getattr(c, "url", "") or "")] for c in chapters],
        "fetched_at": time.time(),
    }


def _from_entry(data, book_url):
    meta = BookMeta(
        title=str(data.get("title") or ""),
        author=str(data.get("author") or ""),
        status=str(data.get("status") or ""),
        update=str(data.get("update") or ""),
        intro=str(data.get("intro") or ""),
        source_name=str(data.get("source_name") or ""),
        book_url=str(data.get("book_url") or book_url or ""),
    )
    meta.total_chapters = int(data.get("total_chapters") or 0)
    report = data.get("toc_report")
    meta.toc_report = report if isinstance(report, dict) else None
    chapters = []
    for pair in data.get("chapters") or []:
        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
            chapters.append(ChapterRef(str(pair[0] or ""), str(pair[1] or "")))
        elif isinstance(pair, dict):
            chapters.append(ChapterRef(str(pair.get("title") or ""),
                                       str(pair.get("url") or "")))
    return meta, chapters


def read_toc_cache(source_key, book_url, ttl=TOC_CACHE_TTL, now=None):
    """读缓存，返回 (BookMeta, [ChapterRef...])；没命中 / 过期 / 损坏返回 None。"""
    path = _cache_path(source_key, book_url)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except Exception:
        _remove_quietly(path)  # 损坏：删掉当没命中，下次成功抓取会重写
        return None
    if not isinstance(data, dict):
        _remove_quietly(path)
        return None
    try:
        fetched = float(data.get("fetched_at") or 0.0)
    except Exception:
        fetched = 0.0
    current = time.time() if now is None else float(now)
    if ttl is not None and current - fetched > ttl:
        _remove_quietly(path)
        return None
    meta, chapters = _from_entry(data, book_url)
    if not chapters:
        _remove_quietly(path)
        return None
    return meta, chapters


def write_toc_cache(source_key, book_url, meta, chapters):
    """写缓存（目录自检不完整时跳过）；返回写入的缓存文件路径（没写返回 ''）。"""
    chapters = list(chapters or [])
    if not chapters:
        return ""
    report = getattr(meta, "toc_report", None)
    if isinstance(report, dict) and report.get("incomplete"):
        return ""  # 坏目录不进缓存，免得 7 天内一直用它
    path = _cache_path(source_key, book_url)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%d.tmp" % (path, threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_to_entry(source_key, book_url, meta, chapters), f,
                      ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        _remove_quietly(path + ".%d.tmp" % threading.get_ident())
        return ""
    _prune_cache(os.path.dirname(path))
    return path


def cached_toc(source, book_url, refresh=False, ttl=TOC_CACHE_TTL):
    """带缓存的目录抓取，返回 (BookMeta, chapters, from_cache)。

    refresh=True 时跳过缓存强制重抓（并把新目录写回缓存）。
    """
    key = getattr(source, "key", "") or ""
    if not refresh:
        hit = read_toc_cache(key, book_url, ttl=ttl)
        if hit is not None:
            return hit[0], hit[1], True
    meta, chapters = source.toc(book_url)
    try:
        write_toc_cache(key, book_url, meta, chapters)
    except Exception:
        pass
    return meta, chapters, False


def clear_toc_cache():
    """删除全部目录缓存文件，返回删除的文件数。"""
    folder = toc_cache_dir()
    removed = 0
    try:
        names = os.listdir(folder)
    except OSError:
        return 0
    for name in names:
        if not name.endswith(".json"):
            continue
        if _remove_quietly(os.path.join(folder, name)):
            removed += 1
    return removed


def _prune_cache(folder, keep=TOC_CACHE_MAX_FILES):
    try:
        files = [os.path.join(folder, n) for n in os.listdir(folder)
                 if n.endswith(".json")]
    except OSError:
        return
    if len(files) <= keep:
        return
    files.sort(key=lambda p: _mtime(p), reverse=True)
    for path in files[keep:]:
        _remove_quietly(path)


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def _remove_quietly(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
            return True
    except OSError:
        pass
    return False
