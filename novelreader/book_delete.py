"""删除本地书籍：删文件 + 清理旁挂文件、元数据、阅读进度/书签/最近记录。

只碰传给它的那一本书，不动共享缓存（目录缓存、封面缓存、书源健康记录）。
"""

import hashlib
import json
import os

from .settings import SETTINGS
from .utils import book_fingerprint, remove_book_meta, safe_key

AUX_SUFFIXES = (
    ".meta.json",
    ".meta.json.tmp",
    ".missing.json",
    ".missing.json.tmp",
    ".part",
    ".resume.json",
    ".resume.json.tmp",
    ".download.json",
    ".download.json.tmp",
    ".update.part",
    ".update.json",
    ".update.json.tmp",
    ".update.tmp",
    ".tmp",
)


def _same_path(a, b):
    try:
        return bool(a) and bool(b) and (
            os.path.normcase(os.path.abspath(str(a)))
            == os.path.normcase(os.path.abspath(str(b))))
    except Exception:
        return False


def _download_tag(dest):
    return hashlib.md5(str(dest).encode("utf-8", "ignore")).hexdigest()[:12]


def book_auxiliary_paths(path):
    """这本书的附属文件：元数据、缺失章节清单、下载/更新断点与临时文件。"""
    base = str(path or "")
    if not base:
        return []
    paths = [base + suffix for suffix in AUX_SUFFIXES]
    folder = os.path.dirname(base) or "."
    prefix = ".zxcs_%s" % _download_tag(base)
    try:
        for name in os.listdir(folder):
            if name.startswith(prefix):
                paths.append(os.path.join(folder, name))
    except OSError:
        pass
    out = []
    seen = set()
    for p in paths:
        norm = os.path.normcase(os.path.abspath(p))
        if norm in seen:
            continue
        seen.add(norm)
        if os.path.isfile(p):
            out.append(p)
    return out


def delete_book_files(path):
    """删除书籍文件及其附属文件。

    返回 (removed, failed)：removed 为删掉的文件路径列表，failed 为
    [(路径, 错误说明), ...]。主文件删不掉时不会去动元数据。
    """
    base = str(path or "")
    if not base:
        return [], []
    fp = book_fingerprint(base)  # 必须在删文件之前算，删完就算不出来了
    removed, failed = [], []
    for target in [base] + book_auxiliary_paths(base):
        if not os.path.isfile(target):
            continue
        try:
            os.remove(target)
            removed.append(target)
        except OSError as e:
            failed.append((target, str(e)))
    main_failed = any(_same_path(p, base) for p, _err in failed)
    if not main_failed:
        remove_book_meta(base, fingerprint=fp)
    return removed, failed


def _remove_path_from_setting_list(key, path):
    try:
        raw = SETTINGS.value(key, "", type=str)
        if not raw:
            return False
        items = json.loads(raw)
    except Exception:
        return False
    if not isinstance(items, list):
        return False
    kept = [item for item in items if not _same_path(item, path)]
    if len(kept) == len(items):
        return False
    try:
        SETTINGS.setValue(key, json.dumps(kept, ensure_ascii=False))
    except Exception:
        return False
    return True


def clean_book_settings(path):
    """清掉这本书在设置里的进度、书签、最近打开、书架顺序和上次阅读记录。"""
    key = safe_key(path)
    for name in ("progress/" + key, "progress/pos/" + key, "bookmarks/" + key):
        try:
            if SETTINGS.contains(name):
                SETTINGS.remove(name)
        except Exception:
            pass
    _remove_path_from_setting_list("recent/files", path)
    _remove_path_from_setting_list("shelf/order", path)
    try:
        last = SETTINGS.value("app/last_book", "", type=str)
        if last and _same_path(last, path):
            SETTINGS.remove("app/last_book")
    except Exception:
        pass
