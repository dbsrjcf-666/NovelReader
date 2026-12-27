"""设置存储：%APPDATA%\\MinimalReader\\settings.json。

以前用 QSettings，Windows 上实际写在注册表 HKCU\\Software\\MinimalReader\\NovelReader，
既不便于备份/排查，也和其它同名组织下的程序混在一起。这里换成一个极简的 JSON
文件存储：接口保持与用到的 QSettings 子集一致（value / setValue / contains /
remove / clear / sync / fileName），写入走“临时文件 + os.replace”保证原子性，
带锁可跨线程使用（镜像域名缓存会在下载线程里写）。

首次运行新版本时会把旧注册表里的键迁移过来（migrate_from_registry，只做一次），
注册表内容保留不删，方便随时回退旧版本。
"""
import base64
import json
import os
import re
import threading
import time

from .paths import _app_data_dir

SETTINGS_FILE = "settings.json"
_BYTES_KEY = "__nr_b64__"
_REGISTRY_ORG = "MinimalReader"
_REGISTRY_APP = "NovelReader"

_INT_RE = re.compile(r"^-?(0|[1-9]\d*)$")
_FLOAT_RE = re.compile(r"^-?\d+\.\d+$")


def _default_settings_path():
    return os.path.join(_app_data_dir(), SETTINGS_FILE)


def _encode(value):
    """把 Python / Qt 值转成可 JSON 序列化的形式（二进制用 base64 包一层）。"""
    if isinstance(value, (bytes, bytearray)):
        return {_BYTES_KEY: base64.b64encode(bytes(value)).decode("ascii")}
    try:
        from PySide6.QtCore import QByteArray
        if isinstance(value, QByteArray):
            return {_BYTES_KEY: base64.b64encode(bytes(value.data())).decode("ascii")}
    except Exception:
        pass
    if value is None or isinstance(value, (str, int, float, bool, list, dict)):
        return value
    return str(value)


def _decode(value):
    if isinstance(value, dict) and len(value) == 1 and _BYTES_KEY in value:
        try:
            raw = base64.b64decode(value[_BYTES_KEY])
        except Exception:
            return b""
        try:
            from PySide6.QtCore import QByteArray
            return QByteArray(raw)
        except Exception:
            return raw
    return value


def _coerce(value, default, kind):
    """按 QSettings.value(key, default, type=...) 的语义做类型转换。"""
    if kind is None:
        return value
    try:
        if kind is bool:
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
        if kind is int:
            return int(value)
        if kind is float:
            return float(value)
        if kind is str:
            if value is None:
                return default if default is not None else ""
            return value if isinstance(value, str) else str(value)
        return kind(value)
    except Exception:
        return default


def _upgrade_scalar(raw):
    """旧注册表里数字/布尔都被存成字符串，迁移时尽量还原成原生类型。"""
    if isinstance(raw, str):
        s = raw.strip()
        if _INT_RE.match(s):
            return int(s)
        if _FLOAT_RE.match(s):
            return float(s)
    return raw


def _registry_settings():
    try:
        from PySide6.QtCore import QSettings
        return QSettings(_REGISTRY_ORG, _REGISTRY_APP)
    except Exception:
        return None


class SettingsStore:
    """JSON 文件支撑的键值设置存储，接口对齐 QSettings 的常用子集。"""

    def __init__(self, path=None, load=True):
        self._lock = threading.RLock()
        self._io_lock = threading.Lock()
        self._path = os.path.abspath(path) if path else _default_settings_path()
        self._data = {}
        self._dirty = False
        if load:
            self.load()

    # ---- 路径与文件读写 ----

    def fileName(self):
        return self._path

    def path(self):
        return self._path

    def set_path(self, path, migrate=False):
        """切换存储文件（测试/多环境用）：清空内存数据并重新加载。"""
        with self._lock:
            self._path = os.path.abspath(path)
            self._data = {}
            self._dirty = False
        self.load()
        if migrate:
            self.migrate_from_registry()

    def load(self):
        with self._lock:
            data = {}
            try:
                with open(self._path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    data = raw
            except FileNotFoundError:
                data = {}
            except Exception:
                # 文件损坏：改名备份，避免下次保存把原内容覆盖没了
                try:
                    os.replace(self._path, self._path + ".bad")
                except Exception:
                    pass
                data = {}
            self._data = data
            self._dirty = False
        return self._data

    def sync(self):
        with self._io_lock:
            with self._lock:
                if not self._dirty:
                    return
                data = dict(self._data)
                self._dirty = False
            try:
                folder = os.path.dirname(self._path)
                if folder:
                    os.makedirs(folder, exist_ok=True)
                tmp = self._path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
                os.replace(tmp, self._path)
            except Exception:
                with self._lock:
                    self._dirty = True

    # ---- QSettings 风格接口 ----

    def contains(self, key):
        with self._lock:
            return key in self._data

    def value(self, key, default=None, type=None):
        with self._lock:
            if key not in self._data:
                return default
            raw = self._data[key]
        return _coerce(_decode(raw), default, type)

    def setValue(self, key, value):
        self.setValues({key: value})

    def setValues(self, values, sync=True):
        """一次写入多个键，只落盘一次。

        拖滑块/改字号这类高频设置变更会一次改十几个键；逐个 setValue 会每个键都
        重写整个 settings.json，这里合并成一次写入。
        """
        if not values:
            return
        with self._lock:
            for key, value in values.items():
                self._data[key] = _encode(value)
            self._dirty = True
        if sync:
            self.sync()

    def remove(self, key):
        with self._lock:
            existed = key in self._data
            self._data.pop(key, None)
            if existed:
                self._dirty = True
        self.sync()

    def clear(self):
        with self._lock:
            self._data = {}
            self._dirty = True
        self.sync()

    def allKeys(self):
        with self._lock:
            return sorted(self._data)

    def as_dict(self):
        with self._lock:
            return dict(self._data)

    # ---- 从旧注册表迁移 ----

    def migrate_from_registry(self, registry=None):
        """把旧版本存在注册表里的设置搬进 JSON，只做一次；返回迁移的键数量。"""
        if self.contains("meta/registry_migrated"):
            return 0
        if registry is None:
            registry = _registry_settings()
        keys = []
        if registry is not None:
            try:
                keys = list(registry.allKeys())
            except Exception:
                keys = []
        moved = 0
        with self._lock:
            for key in keys:
                try:
                    raw = registry.value(key)
                except Exception:
                    continue
                if raw is None:
                    continue
                self._data[key] = _encode(_upgrade_scalar(raw))
                moved += 1
            self._data["meta/registry_migrated"] = True
            self._data["meta/registry_migrated_at"] = int(time.time())
            self._dirty = True
        self.sync()
        return moved


SETTINGS = SettingsStore()


def configure(path=None, migrate=False):
    """切换设置文件（测试用）：保持单例对象本身不变，只改它读写的文件。"""
    SETTINGS.set_path(path or _default_settings_path(), migrate=migrate)
    return SETTINGS
