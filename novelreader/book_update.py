"""连载书增量更新：把本地 TXT 的章节和书源线上目录对齐，只抓新增章节。

本地文件由下载器生成，格式是：文件头（含「章节：N」）+ 每章「标题\\n\\n正文\\n\\n」。
更新时先用线上目录的最后几章对齐本地最后一章（标题匹配），对不上再退回
「章节：N」里的章数；确定起点后只追加后面的章节，并更新文件头里的章数。
"""

import re

HEADER_COUNT_RE = re.compile(r"^(章节[：:][ \t]*)(\d+)[ \t]*$", re.M)


def read_header_chapter_count(text):
    """从下载时写的文件头里读「章节：N」；没有或读不出返回 0。"""
    head = (text or "")[:2000]
    m = HEADER_COUNT_RE.search(head)
    if not m:
        return 0
    try:
        return int(m.group(2))
    except ValueError:
        return 0


def _norm_title(title):
    return re.sub(r"[\s\u3000]+", "", str(title or "")).lower()


def _dedupe_consecutive(titles):
    """去掉连续重复的标题：正文里可能混进一行像章节名的文字（如目录式复读）。"""
    out = []
    for t in titles or []:
        if not out or out[-1] != t:
            out.append(t)
    return out


def find_local_boundary(local_titles, toc_titles, probe=3):
    """在线上目录里找本地最后一章的位置（0-based）；对不上返回 None。

    默认要求本地尾部 3 章都能对上（本地不足 3 章就比到几章算几章），避免
    同名章节把起点认错；先按原文比，再退回忽略空白后的比较。
    """
    local = [str(t or "") for t in (local_titles or [])]
    remote = [str(t or "") for t in (toc_titles or [])]
    if not local or not remote:
        return None
    n = max(1, min(int(probe), len(local)))
    tail = local[-n:]
    for exact in (True, False):
        def same(a, b):
            return a == b if exact else _norm_title(a) == _norm_title(b)

        for k in range(len(remote) - 1, n - 2, -1):
            if not same(remote[k], tail[-1]):
                continue
            if all(same(remote[k - j + 1], tail[-j]) for j in range(2, n + 1)):
                return k
    return None


def pick_search_hit(hits, title, author=""):
    """从书源搜索结果里挑出同一本书（书名归一化后相等，作者能对上优先/不冲突）。"""
    want_title = _norm_title(title)
    if not want_title:
        return None
    want_author = _norm_title(author)
    best = None
    for hit in hits or []:
        if _norm_title(getattr(hit, "title", "")) != want_title:
            continue
        hit_author = _norm_title(getattr(hit, "author", ""))
        if want_author and hit_author and hit_author != want_author:
            continue  # 同名不同作者：不是这本
        if want_author and hit_author == want_author:
            return hit
        if best is None:
            best = hit
    return best


def plan_new_chapters(local_titles, toc_titles, header_count=0):
    """决定从线上目录的哪一章开始补。

    返回 dict：start（0-based 起补位置）/ new_count / up_to_date / note / error /
    local_count / remote_count。
    """
    local = _dedupe_consecutive([str(t or "").strip() for t in (local_titles or [])])
    remote = [str(t or "").strip() for t in (toc_titles or [])]
    try:
        guess_header = int(header_count or 0)
    except (TypeError, ValueError):
        guess_header = 0
    local_effective = len(local) if local else max(0, guess_header)
    out = {
        "start": None,
        "new_count": 0,
        "up_to_date": False,
        "note": "",
        "error": "",
        "local_count": local_effective,
        "remote_count": len(remote),
    }
    if not remote:
        out["error"] = "线上目录为空，无法更新"
        return out
    if not local and guess_header <= 0:
        out["error"] = "本地文件没有识别到章节标题，无法判断从哪一章续更"
        return out
    boundary = find_local_boundary(local, remote)
    if boundary is not None:
        start = boundary + 1
    else:
        guess = guess_header if guess_header > 0 else len(local)
        start = max(0, min(guess, len(remote)))
        out["note"] = "本地章节和线上目录对不齐，按本地 %d 章续接" % start
    out["start"] = start
    out["new_count"] = max(0, len(remote) - start)
    if out["new_count"] == 0:
        out["up_to_date"] = True
        if len(remote) < local_effective:
            out["note"] = ("线上目录（%d 章）比本地（%d 章）少，可能站点缺章"
                           % (len(remote), local_effective))
    return out


def append_chapters_text(original, appended, new_total=None):
    """把追加内容拼到原文末尾，并更新文件头「章节：N」。

    返回 (合并后的文本, 文件头长度偏移量)：文件头章数位数变化（如 99 → 100）
    会让正文整体后移几个字符，重载正在读的书时用它修正阅读位置。
    """
    original = original or ""
    appended = (appended or "").strip("\n")
    if not appended:
        return original, 0
    base = original
    if base:
        if not base.endswith("\n"):
            base += "\n"
        if not base.endswith("\n\n"):
            base += "\n"
    merged = base + appended + "\n\n"
    delta = 0
    if new_total:
        head = merged[:2000]
        m = HEADER_COUNT_RE.search(head)
        if m:
            old_line = m.group(0)
            new_line = "%s%d" % (m.group(1), int(new_total))
            delta = len(new_line) - len(old_line)
            merged = merged[:m.start()] + new_line + merged[m.end():]
    return merged, delta
