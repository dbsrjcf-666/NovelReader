"""目录完整性自检：所有书源的 toc() 返回后统一检查一遍，尽早发现“目录不全”。

书源解析最怕的不是报错，而是“默默只解析出一部分”：目录分页没翻完、详情页只给了
前几章、缺标题的章节被过滤掉、章节列表顺序错乱……这些从章节列表本身就能看出苗头：

- 章数少于站点声明的总章数（BookMeta.total_chapters）
- 有章节没有标题
- 章节地址重复
- 章节编号（第N章 / Chapter N）跳号或倒退

检查结果挂在 BookMeta.toc_report 上，下载/下载完成时用于提醒用户“目录可能不完整”。
"""

import re

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "壹": 1, "二": 2, "两": 2, "贰": 2,
    "三": 3, "叁": 3, "四": 4, "肆": 4, "五": 5, "伍": 5,
    "六": 6, "陆": 6, "七": 7, "柒": 7, "八": 8, "捌": 8,
    "九": 9, "玖": 9,
}
_CN_UNITS = {"十": 10, "拾": 10, "百": 100, "佰": 100, "千": 1000, "仟": 1000}

_FULLWIDTH = str.maketrans("０１２３４５６７８９", "0123456789")

RE_CHAPTER_NUM = re.compile(
    r"^[\s　]*(?:正文[\s　]*)?第[\s　]*"
    r"([0-9０-９零〇一二两三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾佰仟]+)"
    r"[\s　]*(?:[章节回卷部篇集话]|(?=\s|$|[，,。.:：、_\-（(【\[]))")
RE_CHAPTER_EN = re.compile(r"^[\s　]*(?:chapter|ch\.?)\s*(\d+)", re.I)


def cn_to_int(text):
    """中文数字 → int：支持 一百零五 / 一千二百三十 / 一万二千 等写法；失败返回 None。"""
    s = str(text or "").strip().translate(_FULLWIDTH)
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total = 0       # “万”以上的部分
    section = 0     # 当前万以内的部分
    number = 0
    seen = False
    for ch in s:
        if ch in _CN_DIGITS:
            number = _CN_DIGITS[ch]
            seen = True
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if number == 0:
                number = 1
            section += number * unit
            number = 0
            seen = True
        elif ch in ("万", "萬"):
            section += number
            total += (section or 1) * 10000
            section = 0
            number = 0
            seen = True
        else:
            return None
    if not seen:
        return None
    return total + section + number


def chapter_number(title):
    """从章节标题里取章节序号（“第123章 …”“第一千二百章”“Chapter 12”）；没有返回 None。"""
    t = str(title or "").strip()
    if not t:
        return None
    m = RE_CHAPTER_NUM.search(t)
    if m:
        num = cn_to_int(m.group(1))
        if num:
            return num
    m = RE_CHAPTER_EN.search(t)
    if m:
        try:
            return int(m.group(1))
        except Exception:
            return None
    return None


def analyze_toc(chapters, expected=0):
    """检查目录并返回报告 dict（notes 为空表示看起来没问题）。"""
    chapters = list(chapters or [])
    count = len(chapters)
    try:
        expected = int(expected or 0)
    except Exception:
        expected = 0

    empty_titles = 0
    urls = []
    gaps = []          # [(前一个号, 当前号, 当前是第几章(从1起))]
    backwards = 0
    prev = None
    for i, ch in enumerate(chapters):
        title = str(getattr(ch, "title", "") or "").strip()
        if not title:
            empty_titles += 1
        urls.append(str(getattr(ch, "url", "") or ""))
        num = chapter_number(title)
        if num is None:
            continue
        if prev is not None:
            if num == prev + 1:
                pass
            elif num > prev + 1:
                gaps.append((prev, num, i + 1))
            else:
                backwards += 1
        prev = num

    duplicate_urls = count - len(set(u for u in urls if u))

    # 硬信号：几乎一定说明目录不全（或解析丢了章节）
    hard = []
    if count == 0:
        hard.append("目录为空")
    if expected and count < expected:
        hard.append("站点声明共 %d 章，只取到 %d 章" % (expected, count))
    if empty_titles:
        hard.append("有 %d 章没有标题" % empty_titles)
    if duplicate_urls:
        hard.append("有 %d 个章节地址重复" % duplicate_urls)

    # 软信号：站点原目录本身的章号就不规范时也会出现，只作提示
    soft = []
    if gaps:
        prev_num, cur_num, _idx = gaps[0]
        soft.append("章节编号不连续：第%d章之后直接是第%d章（可能缺 %d 章）"
                    % (prev_num, cur_num, cur_num - prev_num - 1))
    if backwards:
        soft.append("章节编号有 %d 处倒退或重复" % backwards)

    notes = hard + soft
    return {
        "count": count,
        "expected": expected,
        "empty_titles": empty_titles,
        "duplicate_urls": duplicate_urls,
        "gaps": len(gaps),
        "backwards": backwards,
        "incomplete": bool(hard),
        "notes": notes,
        "hard_notes": hard,
        "soft_notes": soft,
    }


def summarize_report(report, include_soft=True):
    """把报告压成一行文字（用于提示/toast/日志）。"""
    if not report:
        return ""
    if include_soft:
        notes = report.get("notes") or []
    else:
        notes = report.get("hard_notes") or []
    return "；".join(notes)


def apply_toc_check(meta, chapters):
    """跑一遍目录自检并把结果挂到 meta.toc_report 上，返回报告。"""
    expected = int(getattr(meta, "total_chapters", 0) or 0)
    report = analyze_toc(chapters, expected=expected)
    try:
        meta.toc_report = report
    except Exception:
        pass
    return report
