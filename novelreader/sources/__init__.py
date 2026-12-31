"""书源注册表、sources.json 配置与镜像域名自动匹配。"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from ..logs import log_note
from ..models import source_home_override
from ..net import HTTPStatusError, SourceError
from ..paths import _app_data_dir
from ..settings import SETTINGS
from .alicesw import AliceswSource
from .banshanren import BanshanrenSource
from .baoshubook import BaoshubookSource
from .bqg9 import Bqg9Source
from .qishuxia import QishuxiaSource
from .roushuwu import RoushuwuSource
from .sjshuku import SjshukuSource
from .tkshuw import TkshuwSource
from .ttnovels import TtnovelsSource
from .txt80 import Txt80Source
from .xyuzhaiwu import XyuzhaiwuSource
from .yunxuange import YunxuangeSource
from .yunyunxs import YunyunxsSource
from .zxcs import ZxcsSource
from .toccheck import apply_toc_check, summarize_report

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
BOOK_SOURCES = {s.key: s for s in
                (Bqg9Source(), BanshanrenSource(), TkshuwSource(), ZxcsSource(),
                 Txt80Source(), YunxuangeSource(), QishuxiaSource(),
                 BaoshubookSource(), SjshukuSource(), TtnovelsSource(),
                 AliceswSource(), RoushuwuSource(), YunyunxsSource(),
                 XyuzhaiwuSource())}

def get_source(key):
    return BOOK_SOURCES.get(key) or BOOK_SOURCES["bqg9"]

def _capture_source_baseline():
    """记下各书源自带的限速与检测关键词：sources.json 里删掉这些字段时要能还原。"""
    out = {}
    for key, src in BOOK_SOURCES.items():
        out[key] = {
            "concurrency": int(getattr(src, "concurrency", 4) or 4),
            "request_interval": getattr(src, "request_interval", None),
            "probe_keyword": str(getattr(src, "probe_keyword", "") or ""),
        }
    return out

_SOURCE_BASELINE = _capture_source_baseline()

SOURCE_CONFIG_FILE = "sources.json"

DEFAULT_SOURCE_CONFIG = {
    "_说明": "书源域名配置。homes：候选域名，第一项为主域名，其余为镜像备选"
             "（主域名连不上会自动切换并记住可用的那个）；bqg9 的 mobile 为"
             "移动版域名；banshanren 的 homes 首项是“回家的路”，其余为阅读站候选；"
             "enabled 设为 false 可停用该书源（不参与聚合搜索/检测）。"
             "可选字段：concurrency（同时抓取的章节数，1~8）、"
             "request_interval（同一域名两次请求的间隔下限，秒，0~10）、"
             "probe_keyword（“检测/诊断该书源”时用来试搜的书名，默认 斗破苍穹）。"
             "大部分设置也能在 设置 → 书源 里直接改（改完立即生效）；"
             "改本文件后点「重新加载配置」（或重启阅读器）生效。",
    "bqg9": {"name": "笔趣阁（内置）", "enabled": True,
             "homes": ["https://www.bqg9.xyz"], "mobile": "https://m.bqg9.xyz"},
    "banshanren": {"name": "搬山人小说网（内置）", "enabled": True,
                   "homes": ["https://www.banshanren.app/",
                             "https://www.banshanren.com",
                             "https://www.banshanren1.com",
                             "https://www.banshanren2.com",
                             "https://www.banshanren.cc",
                             "https://www.banshanren.org"]},
    "tkshuw": {"name": "天空书屋（内置）", "enabled": True,
               "homes": ["https://m.tkshuw.com", "https://www.tkshuw.com"]},
    "zxcs": {"name": "知轩藏书（内置）", "enabled": True,
             "homes": ["https://zxcs.zip"]},
    "80txt": {"name": "80小说网（内置）", "enabled": True,
              "homes": ["https://www.80txt.net"]},
    "yunxuange": {"name": "云轩阁小说网（内置）", "enabled": True,
                  "homes": ["https://www.yunxuange.com"]},
    "qishuxia": {"name": "奇书网（内置）", "enabled": True,
                 "homes": ["https://www.qishuxia.com"]},
    "baoshubook": {"name": "宝书网（内置）", "enabled": True,
                   "homes": ["https://www.baoshubook.com", "https://baoshubook.com"]},
    "sjshuku": {"name": "书库小说（内置）", "enabled": True,
                "homes": ["http://www.sjshuku.com"]},
    "ttnovels": {"name": "天天小说库（内置）", "enabled": True,
                 "homes": ["https://www.ttnovels.com", "https://ttnovels.com"]},
    "alicesw": {"name": "爱丽丝小说网（内置）", "enabled": True,
                "homes": ["https://www.alicesw.cc", "https://www.ailisi.org"]},
    "roushuwu": {"name": "肉书屋（内置）", "enabled": True,
                 "homes": ["https://m.roushuwu.com", "https://m.rouwenwu14.com"]},
    "yunyunxs": {"name": "云云小说网（内置）", "enabled": True,
                 "homes": ["http://www.yunyunxs.com"]},
    "xyuzhaiwu": {"name": "新御宅屋（内置）", "enabled": True,
                  "homes": ["https://mm.xyuzhaiwu.xyz", "https://m.xyuzhaiwu.xyz",
                            "https://m.xyuzhaiwu3.com", "https://m.yushuwu.club"]},
}

def source_short_name(src):
    """短名称：去掉“（内置）”，用于聚合搜索列表、状态栏等窄位置。"""
    name = re.sub(r"[（(]内置[）)]", "", getattr(src, "name", "") or "").strip()
    return name or getattr(src, "key", "")

def source_config_path():
    return os.path.join(_app_data_dir(), SOURCE_CONFIG_FILE)

def _clean_home_url(url):
    try:
        url = str(url).strip()
        p = urllib.parse.urlparse(url)
        if p.scheme not in ("http", "https") or not p.netloc:
            return ""
        return url
    except Exception:
        return ""

def _base_host(url):
    try:
        h = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    return h[4:] if h.startswith("www.") else h

def _same_base(a, b):
    """两个地址是否指向同一个站点（忽略末尾斜杠/协议/是否带 www）。"""
    ha, hb = _base_host(a), _base_host(b)
    return bool(ha) and ha == hb

def _dedupe_homes(homes):
    out, seen = [], set()
    for h in homes or ():
        h = _clean_home_url(h)
        if not h:
            continue
        key = (urllib.parse.urlparse(h).scheme, _base_host(h))
        if key in seen:
            continue
        seen.add(key)
        out.append(h)
    return out

def save_source_config_template(data=None):
    """把默认书源配置写到 %APPDATA%\\MinimalReader\\sources.json 供用户编辑。"""
    path = source_config_path()
    if os.path.isfile(path):
        return path
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data if data is not None else DEFAULT_SOURCE_CONFIG,
                      f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as e:
        log_note("写入 sources.json 失败：%s" % e)
    return path

def load_source_config(write_template=True):
    """内置默认值 + 用户 sources.json 覆盖（按书源合并，字段级覆盖）。"""
    data = json.loads(json.dumps(DEFAULT_SOURCE_CONFIG))
    path = source_config_path()
    user = None
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            user = loaded if isinstance(loaded, dict) else None
            if user is None:
                log_note("sources.json 顶层不是对象，忽略用户配置")
        except Exception as e:
            log_note("sources.json 解析失败，继续用内置配置：%s" % e)
    if isinstance(user, dict):
        for key, item in user.items():
            if key.startswith("_") or key not in data or not isinstance(item, dict):
                continue
            merged = data[key]
            if isinstance(item.get("name"), str) and item["name"].strip():
                merged["name"] = item["name"].strip()
            if isinstance(item.get("enabled"), bool):
                merged["enabled"] = item["enabled"]
            if isinstance(item.get("homes"), list):
                homes = _dedupe_homes(item.get("homes"))
                if homes:
                    merged["homes"] = homes
            if isinstance(item.get("mobile"), str) and _clean_home_url(item["mobile"]):
                merged["mobile"] = item["mobile"].strip()
            _merge_rate_limits(merged, item)
            _merge_probe_keyword(merged, item)
    elif write_template:
        save_source_config_template(DEFAULT_SOURCE_CONFIG)
    return data


def _read_user_source_config():
    """读用户 sources.json 原文；不存在或损坏时给一份内置模板副本。"""
    path = source_config_path()
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
            log_note("sources.json 顶层不是对象，改用内置配置")
        except Exception as e:
            log_note("sources.json 解析失败，改用内置配置：%s" % e)
    return json.loads(json.dumps(DEFAULT_SOURCE_CONFIG))


def _write_user_source_config(data):
    path = source_config_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except OSError as e:
        log_note("写入 sources.json 失败：%s" % e)
        return False


def set_source_enabled(key, enabled):
    """在 sources.json 里启用/停用书源并立即生效（设置页的启用勾选框用）。"""
    if key not in BOOK_SOURCES:
        return False
    data = _read_user_source_config()
    item = data.get(key)
    if not isinstance(item, dict):
        item = data[key] = {}
    item["enabled"] = bool(enabled)
    if not _write_user_source_config(data):
        return False
    apply_source_config()
    return True


def configured_source_homes(key):
    """sources.json（含内置默认）里该书源配置的候选域名，第一项为主域名。"""
    cfg = load_source_config(write_template=False)
    item = cfg.get(key)
    if not isinstance(item, dict):
        return []
    return _dedupe_homes(item.get("homes"))


def configured_probe_keyword(key):
    """sources.json 里该书源的检测关键词；没配就是书源自带的默认值。"""
    cfg = load_source_config(write_template=False)
    item = cfg.get(key)
    if isinstance(item, dict):
        word = str(item.get("probe_keyword", "") or "").strip()
        if word:
            return word
    base = _SOURCE_BASELINE.get(key) or {}
    return base.get("probe_keyword") or "斗破苍穹"


def set_source_probe_keyword(key, keyword):
    """改写书源的检测关键词（留空 = 恢复书源自带的默认关键词），立即生效。"""
    if key not in BOOK_SOURCES:
        return False
    data = _read_user_source_config()
    item = data.get(key)
    if not isinstance(item, dict):
        item = data[key] = {}
    word = str(keyword or "").strip()
    if word:
        item["probe_keyword"] = word
    else:
        item.pop("probe_keyword", None)
    if not _write_user_source_config(data):
        return False
    apply_source_config()
    return True


def set_source_homes(key, homes):
    """改写书源候选域名（第一项为主域名，其余为镜像）并立即生效。"""
    if key not in BOOK_SOURCES:
        return False
    clean = _dedupe_homes(homes)
    if not clean:
        return False
    data = _read_user_source_config()
    item = data.get(key)
    if not isinstance(item, dict):
        item = data[key] = {}
    item["homes"] = clean
    if not _write_user_source_config(data):
        return False
    # 记住的“上次可用主域”如果已经不在新列表里，清掉它，否则 apply 时又选回旧域名
    try:
        cached = SETTINGS.value("sources/%s/base" % key, "", type=str)
        if cached and not any(_same_base(h, cached) for h in clean):
            SETTINGS.remove("sources/%s/base" % key)
    except Exception:
        pass
    apply_source_config()
    return True

def _home_swap_fields(src, new_home):
    """切到 new_home 时需要同步改动的字段（只计算，不改对象本身）。

    set_source_home 用它改全局状态，镜像回退也用它做“请求级覆盖”。
    """
    old = getattr(src, "home", "") or ""
    fields = {"home": new_home}
    oh, nh = _base_host(old), _base_host(new_home)
    if not oh or not nh or oh == nh:
        return fields
    try:
        ref = getattr(src, "referer", None)
        if ref and _base_host(ref) == oh:
            rp = urllib.parse.urlparse(ref)
            np = urllib.parse.urlparse(new_home)
            fields["referer"] = urllib.parse.urlunparse(rp._replace(netloc=np.netloc))
    except Exception:
        pass
    try:
        mob = getattr(src, "mobile", None)
        if mob:
            mp = urllib.parse.urlparse(mob)
            mh = (mp.hostname or "").lower()
            stem_old = oh[4:] if oh.startswith("www.") else oh
            stem_new = nh[4:] if nh.startswith("www.") else nh
            if mh in ("m." + stem_old, stem_old):
                new_mh = ("m." + stem_new) if mh.startswith("m.") else stem_new
                fields["mobile"] = urllib.parse.urlunparse(mp._replace(netloc=new_mh))
    except Exception:
        pass
    try:
        alt = getattr(src, "alt_home", None)
        if alt and _base_host(alt) == nh:
            fields["alt_home"] = old
    except Exception:
        pass
    return fields


def set_source_home(src, new_home):
    """切换书源主域名，同时同步 referer / mobile / alt_home 等周边地址。"""
    for name, value in _home_swap_fields(src, new_home).items():
        setattr(src, name, value)

def _source_home_candidates(src):
    """该书的候选主域名快照（当前主域在前，镜像在后）。加锁读取，避免读到半改状态。"""
    lock = getattr(src, "_mirror_lock", None)
    if lock is not None:
        with lock:
            homes = [getattr(src, "home", "")]
            homes.extend(getattr(src, "mirror_homes", ()) or ())
    else:
        homes = [getattr(src, "home", "")]
        homes.extend(getattr(src, "mirror_homes", ()) or ())
    return _dedupe_homes(homes)


def _set_home_locked(src, new_home, mirror_homes=None):
    """在书源锁内切换主域名（连同 referer/mobile/alt_home 一起改），保证可见状态完整。"""
    lock = getattr(src, "_mirror_lock", None)
    if lock is None:
        set_source_home(src, new_home)
        if mirror_homes is not None:
            src.mirror_homes = tuple(mirror_homes)
        return
    with lock:
        set_source_home(src, new_home)
        if mirror_homes is not None:
            src.mirror_homes = tuple(mirror_homes)

def apply_source_config(cfg=None):
    """把 sources.json 应用到书源实例：启停、名称、候选域名 + 上次可用的镜像。"""
    cfg = cfg if isinstance(cfg, dict) else load_source_config()
    for key, src in BOOK_SOURCES.items():
        item = cfg.get(key)
        if not isinstance(item, dict):
            continue
        src.enabled = bool(item.get("enabled", True))
        name = item.get("name")
        if isinstance(name, str) and name.strip():
            src.name = name.strip()
        _reset_source_runtime(key, src)
        _apply_rate_limits(src, item)
        word = item.get("probe_keyword")
        if isinstance(word, str) and word.strip():
            src.probe_keyword = word.strip()[:60]
        homes = _dedupe_homes(item.get("homes"))
        if not homes:
            continue
        if key == "banshanren":
            # 搬山人自己从“回家的路”解析阅读站，这里只提供候选清单
            src.home = src.road_url = homes[0]
            src.alt_homes = tuple(homes[1:])
            continue
        primary = homes[0]
        chosen = primary
        try:
            cached = SETTINGS.value("sources/%s/base" % key, "", type=str)
        except Exception:
            cached = ""
        if cached:
            for h in homes:
                if _same_base(h, cached):
                    chosen = h
                    break
        src.mirror_homes = tuple(h for h in homes if not _same_base(h, chosen))
        set_source_home(src, chosen)
        mob = item.get("mobile")
        if key == "bqg9" and isinstance(mob, str) and _clean_home_url(mob):
            if _same_base(primary, chosen):
                src.mobile = mob
    return cfg

def _merge_rate_limits(merged, item):
    """把 sources.json 里可选的限速字段（concurrency / request_interval）并进配置。"""
    conc = item.get("concurrency")
    if isinstance(conc, (int, float)) and not isinstance(conc, bool):
        merged["concurrency"] = max(1, min(8, int(conc)))
    interval = item.get("request_interval")
    if isinstance(interval, (int, float)) and not isinstance(interval, bool):
        merged["request_interval"] = max(0.0, min(10.0, float(interval)))


def _merge_probe_keyword(merged, item):
    """把 sources.json 里可选的检测关键词（probe_keyword）并进配置。"""
    word = item.get("probe_keyword")
    if isinstance(word, str) and word.strip():
        merged["probe_keyword"] = word.strip()[:60]


def _apply_rate_limits(src, item):
    """把限速字段写到书源实例上：concurrency 为并发章节数，request_interval 为请求间隔下限。"""
    if "concurrency" in item:
        src.concurrency = int(item["concurrency"])
    if "request_interval" in item:
        src.request_interval = float(item["request_interval"]) or None


def _reset_source_runtime(key, src):
    """先把书源实例还原成自带的限速 / 检测关键词，再按配置覆盖。

    否则用户从 sources.json 里删掉 concurrency 之类字段后「重新加载配置」不会生效
    （实例上还留着上一次覆盖的值）。
    """
    base = _SOURCE_BASELINE.get(key)
    if not base:
        return
    src.concurrency = base["concurrency"]
    src.request_interval = base["request_interval"]
    if base.get("probe_keyword"):
        src.probe_keyword = base["probe_keyword"]


def _postprocess_toc(src, result):
    """目录返回后统一做完整性自检（章数、缺标题、跳号、重复地址）。"""
    try:
        meta, chapters = result
    except Exception:
        return result
    report = apply_toc_check(meta, chapters)
    if report.get("incomplete"):
        log_note("书源 %s 目录可能不完整（%d 章）：%s"
                 % (getattr(src, "key", "?"), report.get("count", 0),
                    summarize_report(report)))
    return result

MIRROR_FAIL_TTL = 180.0     # 镜像连续失败后多久内不再优先尝试（秒）
MIRROR_PROBE_TIMEOUT = 8.0  # 试镜像时的单次超时上限（秒）：死域名别拖满 20~25 秒

_mirror_health_lock = threading.Lock()
_mirror_failures = {}  # (书源 key, 域名) -> {"time": 上次失败时间戳, "fails": 连续失败次数}


def _mirror_fail_key(src, home):
    return (str(getattr(src, "key", "") or ""), _base_host(home))


def mirror_recently_failed(src, home, ttl=MIRROR_FAIL_TTL):
    """这个镜像是不是刚失败过（TTL 内不再优先尝试，避免每次都等它超时）。"""
    with _mirror_health_lock:
        item = _mirror_failures.get(_mirror_fail_key(src, home))
    if not isinstance(item, dict):
        return False
    return (time.time() - float(item.get("time", 0) or 0)) < ttl


def note_mirror_failure(src, home):
    """记一次镜像失败：时间戳 + 连续失败次数。"""
    key = _mirror_fail_key(src, home)
    with _mirror_health_lock:
        item = _mirror_failures.get(key) or {}
        fails = int(item.get("fails", 0) or 0) + 1
        _mirror_failures[key] = {"time": time.time(), "fails": fails}
    return fails


def note_mirror_success(src, home):
    """镜像成功：清掉它的失败记录。"""
    with _mirror_health_lock:
        _mirror_failures.pop(_mirror_fail_key(src, home), None)


def mirror_failure_count(src, home):
    with _mirror_health_lock:
        item = _mirror_failures.get(_mirror_fail_key(src, home)) or {}
    return int(item.get("fails", 0) or 0)


def reset_mirror_health():
    """清空镜像失败记录（测试或用户手动「重新加载配置」时用）。"""
    with _mirror_health_lock:
        _mirror_failures.clear()


def _mirror_timeout(src):
    """试镜像用的超时：不超过 MIRROR_PROBE_TIMEOUT，书源自带的更短就用自带的。"""
    raw = getattr(src, "timeout", None)
    try:
        value = float(raw) if raw else MIRROR_PROBE_TIMEOUT
    except Exception:
        value = MIRROR_PROBE_TIMEOUT
    return max(3.0, min(value, MIRROR_PROBE_TIMEOUT))


def _mirror_failure_summary(errors):
    """把所有尝试过的域名错误汇成一句话（“主域名 a：…；镜像 b：…”）。"""
    parts = []
    for home, err in errors:
        host = _base_host(home) or str(home)
        parts.append("%s：%s" % (host, str(err)[:90]))
    return "；".join(parts)


def _install_mirror_fallback(src):
    """给书源方法套一层“主域名失败自动换镜像域名重试”的逻辑。

    请求镜像时用线程局部的请求级覆盖（source_home_override）改本次看到的 home /
    referer / mobile，不碰共享的书源单例；只有请求确实成功后才在书源锁里提交全局
    主域名与 sources/<key>/base。这样聚合搜索、后台下载同时用同一个书源时，别的线程
    不会读到“还没验证成功”的镜像域名，失败的尝试也不会留下任何全局痕迹。

    镜像的健康状态（最近失败时间 / 连续失败次数）记在 _mirror_failures 里：刚失败过
    的镜像短时间内排到最后（没有别的候选时才再试），试镜像时把单次超时压到 8 秒，
    全部失败时把各域名的错误汇总起来一起报。
    """
    if getattr(src, "_mirror_fallback", False) or getattr(src, "mirror_self_managed", False):
        return src
    src._mirror_fallback = True
    if getattr(src, "_mirror_lock", None) is None:
        src._mirror_lock = threading.RLock()
    for method_name in ("search", "toc", "chapter_text", "book_info"):
        orig = getattr(src, method_name, None)
        if not callable(orig):
            continue

        def make(method_name, orig):
            def finish(result):
                if method_name == "toc":
                    return _postprocess_toc(src, result)
                return result

            def wrapped(*args, **kwargs):
                home_before = getattr(src, "home", "")
                try:
                    return finish(orig(*args, **kwargs))
                except Exception as e:
                    homes = _source_home_candidates(src)
                    if len(homes) < 2:
                        raise
                    # 只重试“与失败时不同的主域”：如果别的线程已经切过主域，直接用新主域再试
                    alts = [h for h in homes if not _same_base(h, home_before)]
                    if not alts:
                        raise
                    note_mirror_failure(src, home_before)
                    fresh = [h for h in alts if not mirror_recently_failed(src, h)]
                    stale = [h for h in alts if h not in fresh]
                    # 刚失败过的镜像排到最后；全部都在冷却里时还是照试（不然没法恢复）
                    ordered = fresh + stale if fresh else stale
                    log_note("书源 %s.%s 失败（%s），尝试镜像：%s（跳过刚失败：%s）"
                             % (src.key, method_name, str(e)[:80],
                                "、".join(ordered), "、".join(stale) or "无"))
                    errors = [(home_before, e)]
                    last = e
                    for alt in ordered:
                        fields = _home_swap_fields(src, alt)
                        fields.setdefault("timeout", _mirror_timeout(src))
                        try:
                            with source_home_override(src, fields):
                                result = orig(*args, **kwargs)
                        except Exception as e2:
                            last = e2
                            note_mirror_failure(src, alt)
                            errors.append((alt, e2))
                            continue
                        note_mirror_success(src, alt)
                        # 镜像请求已确认成功，才提交全局主域名（锁内一次性改完）
                        _set_home_locked(
                            src, alt,
                            [h for h in homes if not _same_base(h, alt)])
                        try:
                            SETTINGS.setValue("sources/%s/base" % src.key, alt)
                        except Exception:
                            pass
                        log_note("书源 %s 已切换到可用镜像：%s" % (src.key, alt))
                        return finish(result)
                    # 全部镜像都失败：全局主域名压根没被改过，不需要回滚
                    summary = _mirror_failure_summary(errors)
                    if len(errors) > 1:
                        log_note("书源 %s.%s 所有域名都失败：%s"
                                 % (src.key, method_name, summary))
                    if isinstance(last, HTTPStatusError):
                        # 保留 403/429 语义（上层靠它判断“整站拒绝/限流”），错误汇总挂在属性上
                        try:
                            last.mirror_errors = summary
                        except Exception:
                            pass
                        raise last
                    if len(errors) > 1:
                        raise SourceError("所有域名都失败（%s）" % summary) from last
                    raise last
            return wrapped

        setattr(src, method_name, make(method_name, orig))
    return src

for _src in BOOK_SOURCES.values():
    _install_mirror_fallback(_src)

def enabled_sources():
    """可用（未在 sources.json 里停用）的书源列表，聚合搜索/批量检测用。"""
    return [s for s in BOOK_SOURCES.values() if getattr(s, "enabled", True)]
