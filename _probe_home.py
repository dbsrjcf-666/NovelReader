# -*- coding: utf-8 -*-
import urllib.request, ssl, re, sys, time, os, json
ctx = ssl._create_unverified_context()
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
os.makedirs("_probe", exist_ok=True)

def fetch(url, referer=None):
    h = {"User-Agent": UA}
    if referer:
        h["Referer"] = referer
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=40, context=ctx) as r:
        raw = r.read()
        final = r.url
        status = r.status
        ctype = r.headers.get("Content-Type", "")
    enc = None
    m = re.search(rb'charset=["\']?\s*([A-Za-z0-9_-]+)', raw[:8192], re.I)
    if m:
        e = m.group(1).decode().lower()
        enc = "gbk" if e in ("gb2312", "gbk", "gb18030") else e
    if not enc:
        enc = "gbk" if b"charset=gb" in raw[:8192].lower() else "utf-8"
    text = raw.decode(enc, errors="ignore")
    return text, final, status, ctype, len(raw), enc

sites = [
    ("panxs", "https://www.panxs.cc/"),
    ("kxxs", "https://www.kxxs.top/"),
    ("wanben", "https://www.wanbenxs.com/"),
]
out = []
for name, url in sites:
    try:
        t0 = time.time()
        text, final, status, ctype, n, enc = fetch(url)
        title = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
        open(os.path.join("_probe", name + ".html"), "w", encoding="utf-8").write(text)
        out.append(dict(name=name, url=url, final=final, status=status, bytes=n,
                        enc=enc, ctype=ctype, secs=round(time.time()-t0, 1),
                        title=(title.group(1).strip() if title else "")))
    except Exception as e:
        out.append(dict(name=name, url=url, error=str(e)))
open("_probe/home.json", "w", encoding="utf-8").write(
    json.dumps(out, ensure_ascii=False, indent=2))
for row in out:
    print(json.dumps(row, ensure_ascii=False))
