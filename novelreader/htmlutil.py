"""HTML 切片与正文清洗（各书源共用）。"""

import html
import re

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
_BLOCK_TAGS = ("p", "div", "h1", "h2", "h3", "h4", "li", "tr", "section", "article", "blockquote", "pre")

_VOID_TAGS = ("br", "hr")

def slice_element(text, opener_re):
    """按标签配对取出元素内部 HTML（opener_re 必须把标签名放在第 1 个分组）。

    站点正文容器里常嵌套广告 div，正则非贪婪会在第一个 </div> 处截断，
    这里用深度配对，避免"正文只抓到一个标题"的问题。
    """
    m = re.search(opener_re, text)
    if not m:
        return None
    tag = m.group(1).lower()
    start = m.end()
    depth = 1
    pat = re.compile(r"<(/?)%s\b[^>]*>" % re.escape(tag), re.I)
    for mm in pat.finditer(text, start):
        if mm.group(1):
            depth -= 1
            if depth == 0:
                return text[start:mm.start()]
        elif not mm.group(0).endswith("/>"):
            depth += 1
    return text[start:]

def slice_until(text, opener_re, stop_re):
    """取出 opener 之后、stop 之前的 HTML（stop 用于截掉正文后面的站点导航/登录框）。"""
    m = re.search(opener_re, text)
    if not m:
        return None
    start = m.end()
    sm = re.search(stop_re, text[start:])
    end = start + sm.start() if sm else len(text)
    return text[start:end]

def strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()

def meta_content(doc, prop):
    """读取 <meta property=...> 的 content，兼容 content 写在 property 前面。"""
    m = re.search(r'<meta[^>]*property="%s"[^>]*content="([^"]*)"'
                  % re.escape(prop), doc, re.I)
    if not m:
        m = re.search(r'<meta[^>]*content="([^"]*)"[^>]*property="%s"'
                      % re.escape(prop), doc, re.I)
    return html.unescape(m.group(1)).strip() if m else ""

def fragment_to_text(frag):
    if not frag:
        return ""
    frag = re.sub(r"<!--.*?-->", "", frag, flags=re.S)
    frag = re.sub(r"<(script|style|iframe|noscript)\b[^>]*>.*?</\1>", "", frag, flags=re.S | re.I)
    for tag in _BLOCK_TAGS:
        frag = re.sub(r"</%s>" % tag, "\n", frag, flags=re.I)
        frag = re.sub(r"<%s\b[^>]*>" % tag, "\n", frag, flags=re.I)
    for tag in _VOID_TAGS:
        frag = re.sub(r"<%s\s*/?>" % tag, "\n", frag, flags=re.I)
    frag = re.sub(r"<[^>]+>", "", frag)
    frag = html.unescape(frag).replace("\u00a0", " ")
    lines = []
    for line in frag.split("\n"):
        line = line.strip()
        if line:
            lines.append(line)
    return "\n".join(lines)

# 站点/正文里常见的干扰行（翻章提示、站点广告、采集水印）
NOISE_PATTERNS = [re.compile(p) for p in (
    r"^本章未完.*$",
    r"^.*点击下一页继续阅读.*$",
    r"^.*请记住(本站|本书|域名).*$",
    r"^.*一秒记住.*$",
    r"^.*手机用户请.*$",
    r"^.*(章节错误|内容错误|举报).*$",
    r"^.*(加入书签|投推荐票|直达底部).*$",
    r"^.*(最新网址|最快更新|首发域名).*$",
    r"^【.*自动加载.*】$",
    r"^（本章完）$",
    r"^\(本章完\)$",
    r"^www\.[^\s]*$",
    r"^https?://[^\s]+$",
)]

def clean_text(text, extra_noise=()):
    """去掉空行与干扰行，段落之间保留单换行。"""
    if not text:
        return ""
    patterns = list(NOISE_PATTERNS)
    patterns.extend(extra_noise)
    out = []
    for line in text.split("\n"):
        line = line.replace("\u200b", "").strip()
        if not line:
            continue
        if any(p.match(line) for p in patterns):
            continue
        out.append(line)
    return "\n".join(out)
