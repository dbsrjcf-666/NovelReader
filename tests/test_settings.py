import json
import os

from PySide6.QtCore import QByteArray


def _store(nr, tmp_path, name="settings.json"):
    from novelreader.settings import SettingsStore
    return SettingsStore(str(tmp_path / name))


def test_settings_file_roundtrip_and_types(nr, tmp_path):
    path = tmp_path / "settings.json"
    store = _store(nr, tmp_path)
    store.setValue("cfg/font_size", 22)
    store.setValue("cfg/theme", "night")
    store.setValue("cfg/remember_last_book", True)
    store.setValue("progress/abc", 0.5234)
    store.setValue("shelf/folder", r"D:\小说")
    store.setValue("recent/files", json.dumps([r"D:\小说\a.txt"], ensure_ascii=False))

    # 立即落盘且是合法 JSON
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["cfg/font_size"] == 22
    assert raw["cfg/theme"] == "night"

    other = _store(nr, tmp_path)  # 重新加载
    assert other.value("cfg/font_size") == 22
    assert other.value("cfg/font_size", type=int) == 22
    assert other.value("cfg/theme", type=str) == "night"
    assert other.value("cfg/remember_last_book", type=bool) is True
    assert abs(float(other.value("progress/abc")) - 0.5234) < 1e-9
    assert other.contains("shelf/folder")
    assert json.loads(other.value("recent/files"))[0] == r"D:\小说\a.txt"

    # 默认值 / 类型转换
    assert other.value("missing/key", "dft", type=str) == "dft"
    assert other.value("missing/key", None) is None
    other.setValue("app/first_run_done", "true")
    assert other.value("app/first_run_done", False, type=bool) is True
    other.setValue("app/first_run_done", "false")
    assert other.value("app/first_run_done", True, type=bool) is False
    other.setValue("progress/pos/x", "1234")
    assert other.value("progress/pos/x", -1, type=int) == 1234
    other.setValue("bad/int", "abc")
    assert other.value("bad/int", 7, type=int) == 7  # 转换失败回退默认值


def test_settings_bytes_roundtrip(nr, tmp_path):
    """窗口 geometry 是 QByteArray，JSON 里要用 base64 存并还原。"""
    store = _store(nr, tmp_path)
    geo = QByteArray(b"\x01\x02\x00geometry-bytes")
    store.setValue("window/geometry", geo)
    again = _store(nr, tmp_path)
    value = again.value("window/geometry")
    assert isinstance(value, QByteArray)
    assert bytes(value.data()) == b"\x01\x02\x00geometry-bytes"
    assert again.value("window/maximized", True, type=bool) is True


def test_settings_remove_clear_and_contains(nr, tmp_path):
    store = _store(nr, tmp_path)
    store.setValue("a/b", 1)
    store.setValue("a/c", 2)
    assert store.allKeys() == ["a/b", "a/c"]
    store.remove("a/b")
    assert not store.contains("a/b") and store.contains("a/c")
    store.remove("not/exist")  # 不报错
    store.clear()
    assert store.allKeys() == []
    again = _store(nr, tmp_path)
    assert again.allKeys() == []


def test_settings_corrupted_file_is_backed_up(nr, tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{ this is not json", encoding="utf-8")
    store = _store(nr, tmp_path)
    assert store.allKeys() == []
    # 损坏文件改名备份，不是被悄悄覆盖
    assert os.path.isfile(str(tmp_path / "settings.json.bad"))
    store.setValue("cfg/font_size", 20)
    assert json.loads(path.read_text(encoding="utf-8"))["cfg/font_size"] == 20


def test_settings_migrate_from_registry(nr, tmp_path):
    class FakeRegistry:
        def __init__(self, data):
            self.data = data

        def allKeys(self):
            return list(self.data)

        def value(self, key):
            return self.data[key]

    registry = FakeRegistry({
        "cfg/font_size": "20",
        "cfg/theme": "night",
        "cfg/line_height": "1.8",
        "cfg/stealth_hide": "true",
        "shelf/folder": r"D:\小说",
        "progress/abc": "0.25",
        "progress/pos/abc": "3944",
        "app/last_book": r"D:\小说\a.txt",
        "window/geometry": QByteArray(b"geo-bytes"),
    })
    store = _store(nr, tmp_path)
    moved = store.migrate_from_registry(registry=registry)
    assert moved == len(registry.data)
    assert store.value("cfg/font_size") == 20  # 数字字符串还原成 int
    assert abs(store.value("cfg/line_height") - 1.8) < 1e-9
    assert store.value("cfg/stealth_hide") == "true"
    assert store.value("cfg/stealth_hide", False, type=bool) is True
    assert store.value("progress/pos/abc", -1, type=int) == 3944
    assert bytes(store.value("window/geometry").data()) == b"geo-bytes"
    assert store.value("app/last_book") == r"D:\小说\a.txt"
    assert store.contains("meta/registry_migrated")

    # 迁移只做一次，之后不会再动已有设置
    store.setValue("cfg/font_size", 26)
    store.setValue("cfg/stealth_hide", False)
    assert store.migrate_from_registry(registry=registry) == 0
    assert store.value("cfg/font_size") == 26
    assert store.value("cfg/stealth_hide", True, type=bool) is False


def test_settings_migrate_with_empty_registry_marks_done(nr, tmp_path):
    class Empty:
        def allKeys(self):
            return []

    store = _store(nr, tmp_path)
    assert store.migrate_from_registry(registry=Empty()) == 0
    assert store.contains("meta/registry_migrated")


def test_settings_shared_singleton_across_modules(nr):
    """各模块引用的是同一个 SETTINGS 对象，切换文件后所有模块看到同一份数据。"""
    from novelreader import config, settings
    assert config.SETTINGS is settings.SETTINGS
    settings.SETTINGS.setValue("cfg/font_size", 33)
    cfg = config.load_cfg()
    assert cfg["font_size"] == 33
    settings.SETTINGS.remove("cfg/font_size")


def test_load_cfg_reads_defaults_for_new_store(nr, clean_settings):
    cfg = nr.load_cfg()
    assert cfg["font_size"] == nr.DEFAULTS["font_size"]
    assert cfg["remember_last_book"] is True
    assert cfg["check_update"] is True
    assert cfg["theme"] in nr.THEMES
    # 保存后再读回（只落盘 DEFAULTS 里的已知键）
    cfg["font_size"] = 21
    cfg["theme"] = "day"
    nr.save_cfg(cfg)
    assert nr.SETTINGS.value("cfg/font_size", type=int) == 21
    again = nr.load_cfg()
    assert again["font_size"] == 21
    assert again["theme"] == "day"
