import importlib.util
import os
import sys
import tempfile

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN_FILE = os.path.join(ROOT, "online_reader.pyw")


@pytest.fixture(scope="session")
def nr():
    """以离屏模式加载主程序，并把 QSettings 指向临时 INI，不碰真实注册表。"""
    tmp = tempfile.mkdtemp(prefix="nr_test_")
    os.environ["APPDATA"] = os.path.join(tmp, "appdata")
    os.makedirs(os.environ["APPDATA"], exist_ok=True)

    spec = importlib.util.spec_from_file_location("online_reader", MAIN_FILE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["online_reader"] = mod
    spec.loader.exec_module(mod)

    from PySide6.QtCore import QSettings
    mod.SETTINGS = QSettings(os.path.join(tmp, "settings.ini"), QSettings.IniFormat)
    mod._TEST_TMP = tmp
    return mod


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


def pump(app, ms=0):
    """跑一会儿事件循环（不退出应用）。"""
    import time
    end = time.time() + ms / 1000.0
    while True:
        app.processEvents()
        if time.time() >= end:
            break
        time.sleep(0.005)
