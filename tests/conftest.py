import os
import shutil
import sys
import tempfile
import time

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


class _Facade:
    """测试用门面：在 novelreader 各子模块里查找属性。

    读：返回第一个定义该名字的模块里的值；写（monkeypatch.setattr(nr, ...)）：
    落到真正拥有该名字的模块上，这样模块内部对全局名的引用也会看到补丁。
    """

    def __init__(self, modules):
        object.__setattr__(self, "_mods", modules)
        object.__setattr__(self, "_cache", {})

    def _find(self, name):
        cache = object.__getattribute__(self, "_cache")
        if name in cache:
            return cache[name]
        for mod in object.__getattribute__(self, "_mods"):
            if hasattr(mod, name):
                cache[name] = mod
                return mod
        raise AttributeError(name)

    def __getattr__(self, name):
        return getattr(self._find(name), name)

    def __setattr__(self, name, value):
        try:
            setattr(self._find(name), name, value)
        except AttributeError:
            object.__setattr__(self, name, value)


class _EmptyRegistry:
    """测试用的空“旧注册表”，避免真的去读用户 HKCU。"""

    def allKeys(self):
        return []

    def value(self, key):
        return None


@pytest.fixture(scope="session")
def nr():
    """离屏加载 novelreader 包，并把 APPDATA / 设置文件都指向临时目录。"""
    tmp = tempfile.mkdtemp(prefix="nr_test_")
    os.environ["APPDATA"] = os.path.join(tmp, "appdata")
    os.makedirs(os.environ["APPDATA"], exist_ok=True)

    import novelreader
    from novelreader import (app, book, book_delete, book_update, config, htmlutil, logs,
                             models, net, paths, settings, themes, threads, toc_cache, utils)
    from novelreader import sources
    from novelreader.ui import (detail_page, main_window, net_search,
                                settings_page, shelf_page, side_panel,
                                source_dialogs, widgets)

    # 设置文件放临时目录（保持 SETTINGS 单例对象本身不变，只换文件）
    settings.SETTINGS.set_path(os.path.join(tmp, "settings.json"))
    settings.SETTINGS.migrate_from_registry(registry=_EmptyRegistry())

    facade = _Facade([
        app, main_window, net_search, settings_page, shelf_page, side_panel,
        detail_page, source_dialogs, widgets, threads, book, config, themes, utils, sources,
        net, settings, paths, logs, models, htmlutil, toc_cache, book_update,
        book_delete, novelreader,
    ])
    object.__setattr__(facade, "_TEST_TMP", tmp)
    yield facade
    shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture(scope="session")
def app(nr):
    application = nr.SafeApplication.instance() or nr.SafeApplication(sys.argv[:1])
    return application


@pytest.fixture()
def clean_settings(nr, app):
    """每个用例开始前清空临时配置，避免互相影响。"""
    nr.SETTINGS.clear()
    nr.SETTINGS.sync()
    yield nr.SETTINGS
    nr.SETTINGS.clear()
    nr.SETTINGS.sync()


@pytest.fixture(autouse=True)
def clean_toc_cache(nr):
    """目录缓存落在临时 APPDATA 里；每个用例前后清空，避免用例之间串数据。"""
    clear = nr.clear_toc_cache
    clear()
    yield
    clear()


@pytest.fixture(autouse=True)
def clean_mirror_health(nr):
    """镜像失败记录是模块级状态：每个用例前后清空，避免影响别的用例的镜像选择。"""
    nr.reset_mirror_health()
    yield
    nr.reset_mirror_health()


def pump(app, ms=0):
    """跑一会儿事件循环（不退出应用）。"""
    end = time.time() + ms / 1000.0
    while True:
        app.processEvents()
        if time.time() >= end:
            break
        time.sleep(0.005)
