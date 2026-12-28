"""通用工具：文件名清洗、书名解析、书籍元数据缓存、编码识别与读取、封面与书架缓存。"""

import codecs
import hashlib
import html
import json
import os
import re
import sys
import threading
import time
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from .paths import _app_data_dir
from .toc_cache import clear_toc_cache

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
def default_font_family():
    if sys.platform.startswith("win"):
        return "Microsoft YaHei"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Noto Sans CJK SC"

def safe_key(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))

# Windows 下不能作为文件名主干（主名，不含扩展名）的保留名
_WINDOWS_RESERVED_NAMES = (
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {"COM%d" % i for i in range(1, 10)}
    | {"LPT%d" % i for i in range(1, 10)}
)

def safe_filename(name, max_len=120):
    """把书名转成 Windows 合法文件名的主干。

    除了非法字符，还要处理结尾的点和空格（系统会静默截掉，导致最终路径和
    .part/.resume.json 对不上）、设备保留名（CON.txt 打不开）以及超长标题
    （超过 255 字符时 open() 直接 OSError）。
    """
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "", str(name or ""))
    name = re.sub(r"\s+", " ", name).strip().rstrip(" .")
    if not name:
        return "未命名"
    if name.split(".")[0].strip().upper() in _WINDOWS_RESERVED_NAMES:
        name = "_" + name
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    return name or "未命名"

def parse_book_info(filename):
    base = os.path.splitext(filename)[0].strip()
    title = base
    author = ""

    m = re.search(r"《([^》]+)》", base)
    if m:
        title = m.group(1).strip()
        rest = base[m.end():]
    else:
        rest = base
        title = re.sub(r"[\s_\-]*(作者[:：].*|校[对验]版?全?本?|精校版?全?本?|完本|完结|\(.*?\)|（.*?）|【.*?】)", "", base,
                       flags=re.I).strip()

    a = re.search(r"(作者[:：]?\s*|by\s+)([^\s\(\（\）\)]+)", rest, re.I)
    if a:
        author = a.group(2).strip()
    else:
        a = re.search(r"(作者[:：]?\s*|by\s+)([^\s\(\（\）\)]+)", base, re.I)
        if a:
            author = a.group(2).strip()

    if not title:
        title = base

    return title, author

def book_meta_path(path):
    return path + ".meta.json"

# 书籍移动/改名后 sidecar 会找不到；用“内容指纹”维护一份中央元数据缓存。
_META_CACHE_LOCK = threading.Lock()

_META_FP_CACHE = {}

_META_CACHE_MEM = None

_META_CACHE_MTIME = -1.0

def _meta_cache_file():
    return os.path.join(_app_data_dir(), "book_meta_cache.json")

def book_fingerprint(path):
    """用大小 + 首尾各 64KB 做内容指纹，移动/改名后仍能对上同一本书。"""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    cache_key = (os.path.abspath(path), int(st.st_mtime_ns), int(st.st_size))
    cached = _META_FP_CACHE.get(cache_key)
    if cached:
        return cached
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
            h.update(head)
            size = st.st_size
            if size > 65536:
                f.seek(max(0, size - 65536))
                h.update(f.read(65536))
            h.update(str(size).encode("ascii"))
        fp = h.hexdigest()
    except Exception:
        fp = ""
    if len(_META_FP_CACHE) > 2000:
        _META_FP_CACHE.clear()
    _META_FP_CACHE[cache_key] = fp
    return fp

def _read_meta_cache():
    global _META_CACHE_MEM, _META_CACHE_MTIME
    path = _meta_cache_file()
    try:
        mt = os.stat(path).st_mtime
    except OSError:
        mt = -1
    with _META_CACHE_LOCK:
        if _META_CACHE_MEM is not None and mt == _META_CACHE_MTIME:
            return _META_CACHE_MEM
        data = {}
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                data = raw
        except Exception:
            data = {}
        _META_CACHE_MEM = data
        _META_CACHE_MTIME = mt
        return data

def _write_meta_cache(data):
    global _META_CACHE_MEM, _META_CACHE_MTIME
    path = _meta_cache_file()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        try:
            _META_CACHE_MTIME = os.stat(path).st_mtime
        except OSError:
            _META_CACHE_MTIME = -1
    except Exception:
        pass
    _META_CACHE_MEM = data

def _central_meta_lookup(fingerprint):
    if not fingerprint:
        return {}
    data = _read_meta_cache()
    entry = data.get(fingerprint)
    return dict(entry) if isinstance(entry, dict) else {}

def _central_meta_store(fingerprint, fields):
    if not fingerprint or not fields:
        return
    _read_meta_cache()
    with _META_CACHE_LOCK:
        data = dict(_META_CACHE_MEM or {})
        entry = data.get(fingerprint)
        merged = dict(entry) if isinstance(entry, dict) else {}
        merged.update(fields)
        merged["updated"] = int(time.time())
        data[fingerprint] = merged
        if len(data) > 800:
            ordered = sorted(data.items(),
                             key=lambda kv: kv[1].get("updated", 0)
                             if isinstance(kv[1], dict) else 0,
                             reverse=True)[:600]
            data = dict(ordered)
        _write_meta_cache(data)

def save_book_meta(path, **fields):
    """写书旁 sidecar，同时按内容指纹写入中央缓存，移动/改名后仍可读。

    先合并已有 sidecar 再写，避免补抓书名/作者时把用户设置的书架分类等
    本地字段覆盖掉。
    """
    data = {k: v for k, v in fields.items() if v not in (None, "")}
    if not data:
        return
    merged = {}
    try:
        with open(book_meta_path(path), encoding="utf-8") as f:
            old = json.load(f)
        if isinstance(old, dict):
            merged = old
    except Exception:
        merged = {}
    merged.update(data)
    try:
        with open(book_meta_path(path), "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    _central_meta_store(book_fingerprint(path), data)

def load_book_meta(path):
    """先读 sidecar，再合并中央缓存；旧书只有 sidecar 时自动迁移一份。"""
    sidecar = {}
    try:
        with open(book_meta_path(path), encoding="utf-8") as f:
            raw = json.load(f)
        sidecar = raw if isinstance(raw, dict) else {}
    except Exception:
        sidecar = {}

    central = _central_meta_lookup(book_fingerprint(path))
    merged = dict(central)
    merged.update(sidecar)
    if sidecar and not central:
        _central_meta_store(book_fingerprint(path), sidecar)
    return merged

def remove_book_meta(path, fingerprint=None):
    """删除一本书的元数据：旁挂 sidecar，以及中央内容指纹缓存里的对应项。

    内容指纹要在删文件之前算好传进来；不传则自己按当前文件计算。
    """
    sidecar = book_meta_path(path)
    for p in (sidecar, sidecar + ".tmp"):
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass
    fp = fingerprint if fingerprint is not None else book_fingerprint(path)
    if not fp:
        return
    try:
        if fp not in _read_meta_cache():
            return
        with _META_CACHE_LOCK:
            data = dict(_META_CACHE_MEM or {})
            if data.pop(fp, None) is None:
                return
            _write_meta_cache(data)
    except Exception:
        pass

def save_book_shelf_category(path, category):
    """单独维护书架分类，避免与站点抓来的“分类/题材”字段混用。"""
    category = (category or "").strip()
    sidecar = {}
    try:
        with open(book_meta_path(path), encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            sidecar = raw
    except Exception:
        sidecar = {}
    if category:
        sidecar["shelf_category"] = category
    else:
        sidecar.pop("shelf_category", None)
    try:
        if sidecar:
            with open(book_meta_path(path), "w", encoding="utf-8") as f:
                json.dump(sidecar, f, ensure_ascii=False, indent=1)
        else:
            try:
                os.remove(book_meta_path(path))
            except OSError:
                pass
    except Exception:
        pass
    _central_meta_store(book_fingerprint(path), {"shelf_category": category})

def extract_book_header(text):
    """从 TXT 开头提取《书名》和作者。"""
    head = text[:4000]
    title = ""
    m = re.search(r"《([^》\n]{1,80})》", head)
    if m:
        title = m.group(1).strip()
    author = ""
    a = re.search(r"作者[：:]\s*([^\s（(【\n]{1,50})", head)
    if a:
        author = a.group(1).strip(" 　·,，。;；")
    return title, author

def _intro_is_section(line):
    """简介到这里结束：章节标题、目录、作者/字数等字段、版权声明。"""
    if re.match(r"^第[0-9零一二三四五六七八九十百千万两]+[章节回卷部篇集]", line):
        return True
    if re.match(r"^Chapter\s+\d+", line, re.I):
        return True
    if re.match(r"^(?:正文|目录|作者|状态|字数|校对|分类|标签|更新|来源|地址|"
                r"版权|声明|下载|更多精校|内容简介|作品简介|书籍简介)", line):
        return True
    return False

def _clean_intro_lines(lines):
    out = []
    for raw in lines:
        t = raw.strip()
        if not t:
            if out and out[-1] != "":
                out.append("")
            continue
        if t.startswith("=") or "zxcs.zip" in t.lower():
            continue
        if re.match(r"^(?:更多精校|更多精彩|本书由|下载地址|https?://|www\.)", t, re.I):
            continue
        t = re.sub(r"<[^>]+>", "", t)
        t = html.unescape(t)
        t = re.sub(r"[ \t　]+", " ", t).strip()
        out.append(t)
    while out and out[0] == "":
        out.pop(0)
    while out and out[-1] == "":
        out.pop()
    text = "\n".join(out).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text

def extract_book_intro(text):
    """识别 TXT 里的简介段落；不再拿正文第一章凑数。"""
    head = text[:20000]
    lines = head.splitlines()
    label_re = re.compile(
        r"^(?:【\s*)?(内\s*容\s*简\s*介|作\s*品\s*简\s*介|书\s*籍\s*简\s*介|"
        r"故\s*事\s*简\s*介|内\s*容\s*介\s*绍|简\s*介|文\s*案)"
        r"(?:\s*】)?\s*(?:[：:]\s*)?(.*)$")

    # 1) 有明确“简介”标签：取标签后、下一节/章节前的段落
    for i, line in enumerate(lines[:200]):
        t = line.strip()
        if not t:
            continue
        m = label_re.match(t)
        if not m:
            continue
        body = []
        rest = m.group(2).strip()
        if rest and not _intro_is_section(rest):
            body.append(rest)
        for nxt in lines[i + 1:i + 120]:
            s = nxt.strip()
            if not s:
                if body:
                    body.append("")
                continue
            if _intro_is_section(s):
                break
            body.append(s)
            if sum(len(x) for x in body) > 1500:
                break
        intro = _clean_intro_lines(body)
        if len(intro) >= 6:
            return intro[:1500], True

    # 2) 没有标签：取“第1章”之前的前言段落；只有文件头就返回空
    pre = []
    for line in lines[:300]:
        s = line.strip()
        if not s:
            if pre:
                pre.append("")
            continue
        if re.match(r"^第[0-9零一二三四五六七八九十百千万两]+[章节回卷部篇集]", s) or \
                re.match(r"^Chapter\s+\d+", s, re.I):
            break
        if (s.startswith("《") and "》" in s) or re.match(
                r"^(?:作者|来源|状态|更新|地址|章节|字数|校对|分类|标签)[：:]", s):
            continue
        if s.startswith("=") or "zxcs.zip" in s.lower() or re.match(
                r"^(?:更多精校|更多精彩|本书由|下载地址|https?://)", s, re.I):
            continue
        pre.append(s)
        if sum(len(x) for x in pre) > 1200:
            break
    intro = _clean_intro_lines(pre)
    if len(intro) >= 40:
        return intro[:1200], False
    return "", False

def _text_quality(text):
    """给解码结果打分：CJK/常用标点加分，控制符、替换符、私用区字符重罚。

    gb18030 几乎能解码任意字节，必须比较“像不像正常中文”，否则 Big5 文本
    会先被 gb18030 解成一片私用区乱码。
    """
    good = bad = 0
    for ch in text[:24000]:
        o = ord(ch)
        if ch in "\n\r\t ":
            continue
        if 0x4E00 <= o <= 0x9FFF:
            good += 3
        elif 0x3400 <= o <= 0x4DBF or 0x20000 <= o <= 0x2A6DF:
            good += 2
        elif 0x3000 <= o <= 0x303F or 0xFF01 <= o <= 0xFF60:
            good += 1
        elif o < 32:
            bad += 4
        elif 0xE000 <= o <= 0xF8FF:  # gb18030 未定义区会落到私用区
            bad += 5
        elif o == 0xFFFD:
            bad += 6
        elif 0xD800 <= o <= 0xDFFF:
            bad += 6
        else:
            good += 1
    return good - bad

def _looks_clean_text(text):
    """UTF-8 严格解码后是否像正常文本（无 NUL/控制符/替换符/私用区）。"""
    if not text:
        return False
    for ch in text[:24000]:
        o = ord(ch)
        if o == 0 or (o < 32 and ch not in "\n\r\t"):
            return False
        if 0xE000 <= o <= 0xF8FF or o == 0xFFFD:
            return False
    return True

def _pick_encoding(raw):
    """在示例片段上比较候选编码，返回最像正常中文的编码名。

    仅对前 128KB 打分，避免为每个候选解码整本书；确定编码后再整本解码一次。
    """
    sample = raw[:131072]
    # UTF-8 优先：用增量解码容忍“片段末尾正好截断多字节字符”，否则一个
    # 合法 UTF-8 文件会因为抽样边界被判成 UTF-16/GBK 而整本乱码。
    try:
        probe = codecs.getincrementaldecoder("utf-8")("strict").decode(
            sample, final=False)
    except UnicodeDecodeError:
        probe = None
    if probe is not None and _looks_clean_text(probe):
        return "utf-8"

    # 中国大陆/繁体文本不含 0x00；真正的 UTF-16 文本里换行、空格、数字
    # 都会留下 0x00，因此没有 NUL 字节时不必考虑 UTF-16，否则 GBK 字节
    # 按 UTF-16 解码恰好落进 CJK 区，会拿到很高的假分数。
    encodings = ["gb18030", "big5", "gbk"]
    if b"\x00" in sample:
        encodings = ["utf-16-le", "utf-16-be"] + encodings

    candidates = []
    for enc in encodings:
        chunk = sample
        if enc.startswith("utf-16") and len(chunk) % 2:
            chunk = chunk[:-1]
        try:
            text = chunk.decode(enc)
        except UnicodeDecodeError:
            continue
        candidates.append((_text_quality(text), enc))
    if not candidates:
        return "gb18030"
    # 同分时保留靠前的候选；gb18030 排在大陆编码一侧，优先于 gbk
    return max(candidates, key=lambda item: item[0])[1]

def read_text_file(path, encoding=None):
    """读取文本文件：优先使用手动编码，否则按 BOM/内容自动识别。

    原来的顺序是 utf-8 → gb18030 → gbk → big5；gb18030 几乎不会抛错，
    Big5 和 UTF-16 都会被它先“成功”解码成乱码。这里先读一次字节，处理
    BOM/UTF-16，再在 gb18030 与 big5 之间按文本质量择优。
    """
    with open(path, "rb") as f:
        raw = f.read()
    if not raw:
        return ""

    if encoding:
        enc = str(encoding).strip()
        if enc in ("utf-8", "utf8") and raw.startswith(codecs.BOM_UTF8):
            enc = "utf-8-sig"
        try:
            text = raw.decode(enc, errors="replace")
            return text.lstrip("\ufeff")
        except LookupError:
            pass  # 配置里是未知编码名时退回自动识别

    # BOM 最可靠；UTF-32 的 BOM 前两字节与 UTF-16 相同，必须先判断
    if raw.startswith(codecs.BOM_UTF32_LE) or raw.startswith(codecs.BOM_UTF32_BE):
        return raw.decode("utf-32", errors="replace").lstrip("\ufeff")
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig", errors="replace")
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        return raw.decode("utf-16", errors="replace").lstrip("\ufeff")

    enc = _pick_encoding(raw)
    try:
        return raw.decode(enc)
    except UnicodeDecodeError:
        # 片段判断与全文不一致时，再在全文上按质量重选一次
        best = None
        for alt in (enc, "utf-16-le", "utf-16-be", "gb18030", "big5", "gbk"):
            try:
                text = raw.decode(alt)
            except UnicodeDecodeError:
                continue
            score = _text_quality(text)
            if best is None or score > best[0] + 1:
                best = (score, text)
        if best is not None:
            return best[1]
        return raw.decode("gb18030", errors="replace")

def _cover_color(title):
    hv = 0
    for ch in title:
        hv = (hv * 31 + ord(ch)) & 0xffffffff
    return QColor.fromHsv(hv % 360, 110, 170)

def _cover_first_char(title):
    clean_title = re.sub(r"[《》\[\]【】\(\)（）\s_\-]", "", title)
    return clean_title[:1] or title[:1] or "书"

def make_cover_png(title, w=90, h=126):
    """在后台线程生成封面：QImage 可在非 GUI 线程绘制，返回 PNG 字节。"""
    try:
        img = QImage(w, h, QImage.Format_RGB32)
        img.fill(_cover_color(title))
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(255, 255, 255, 230))
        font = QFont()
        font.setPointSize(24)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(img.rect(), Qt.AlignCenter, _cover_first_char(title))
        painter.end()

        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        data = bytes(buf.data())
        buf.close()
        return data
    except Exception:
        return b""

def make_cover(title, w=90, h=126):
    """兼容旧调用：主线程把 PNG 字节转成 QPixmap。"""
    pix = QPixmap()
    data = make_cover_png(title, w, h)
    if data and pix.loadFromData(data, "PNG"):
        return pix
    pix = QPixmap(w, h)
    pix.fill(_cover_color(title))
    return pix

def scan_shelf_files(folder, max_files=500):
    files = []
    if not folder or not os.path.isdir(folder):
        return files
    base_depth = folder.rstrip(os.sep).count(os.sep)
    try:
        for root, dirs, names in os.walk(folder):
            depth = root.count(os.sep) - base_depth
            if depth >= 3:
                dirs[:] = []
                continue
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in names:
                if name.lower().endswith((".txt", ".epub")):
                    files.append(os.path.join(root, name))
                    if len(files) >= max_files:
                        break
            if len(files) >= max_files:
                break
    except Exception:
        pass
    files.sort(key=lambda p: os.path.basename(p).lower())
    return files

_SHELF_CACHE_VERSION = 2

def _cover_cache_dir():
    path = os.path.join(_app_data_dir(), "covers")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        return ""
    return path

def cached_cover_png(title):
    """封面磁盘缓存：同一书名只绘制一次；损坏时自动重建。"""
    title = (title or "未命名").strip() or "未命名"
    folder = _cover_cache_dir()
    key = hashlib.sha1(("v1|" + title).encode("utf-8")).hexdigest()[:20]
    path = os.path.join(folder, key + ".png") if folder else ""
    if path:
        try:
            with open(path, "rb") as f:
                data = f.read()
            if len(data) > 100 and data.startswith(b"\x89PNG\r\n\x1a\n"):
                return data
        except OSError:
            pass
    data = make_cover_png(title, 72, 100)
    if path and data:
        try:
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except OSError:
            pass
    return data

def _shelf_cache_file(folder):
    key = hashlib.md5(
        os.path.normcase(os.path.abspath(folder)).encode("utf-8")
    ).hexdigest()[:16]
    return os.path.join(_app_data_dir(), "shelf_cache_%s.json" % key)

def _load_shelf_cache(folder):
    try:
        with open(_shelf_cache_file(folder), encoding="utf-8") as f:
            data = json.load(f)
        if (isinstance(data, dict)
                and data.get("version") == _SHELF_CACHE_VERSION
                and isinstance(data.get("entries"), dict)):
            return data["entries"]
    except Exception:
        pass
    return {}

def _save_shelf_cache(folder, entries):
    try:
        path = _shelf_cache_file(folder)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = {
            "version": _SHELF_CACHE_VERSION,
            "folder": os.path.abspath(folder),
            "entries": entries,
        }
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass

def clear_shelf_caches(folder):
    """清空书架扫描清单、封面缓存和目录缓存，返回删除的封面文件数。"""
    app_dir = _app_data_dir()
    try:
        for name in os.listdir(app_dir):
            if name.startswith("shelf_cache_") and name.endswith(".json"):
                try:
                    os.remove(os.path.join(app_dir, name))
                except OSError:
                    pass
    except OSError:
        pass
    clear_toc_cache()  # 目录缓存也一起清掉

    removed = 0
    folder_covers = _cover_cache_dir()
    if not folder_covers:
        return removed
    try:
        for name in os.listdir(folder_covers):
            if name.startswith("."):
                continue
            try:
                os.remove(os.path.join(folder_covers, name))
                removed += 1
            except OSError:
                pass
    except OSError:
        pass
    return removed
