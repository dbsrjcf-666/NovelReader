# -*- coding: utf-8 -*-
import urllib.request, ssl, re, sys, time
ctx = ssl._create_unverified_context()
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
sites = [
    ("panxs", "https://panxs.cc/"),
    ("kxxs", "https://www.kxxs.top/"),
    ("youasj", "https://www.youasj.com/"),
    ("qishuxia", "https://www.qishuxia.com/"),
    ("80txt", "https://www.80txt.net/"),
    ("bookbao", "https://www.bookbao.me/"),
    ("wanben", "https://wanbenxs.com/"),
    ("yunxuange", "https://www.yunxuange.com/"),
]
for name, url in sites:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=25, context=ctx) as r:
            raw = r.read()
            enc = "utf-8"
            m = re.search(rb'charset=["\']?([A-Za-z0-9_-]+)', raw[:4096])
            if m:
                e = m.group(1).decode().lower()
                enc = "gbk" if e in ("gb2312", "gbk", "gb18030") else e
            text = raw.decode(enc, "ignore")
        title = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
        print("%-10s %s %-5d %5.1fs title=%s" % (name, r.status, len(raw), time.time()-t0, (title.group(1).strip()[:60] if title else "")))
        print("   final=%s" % r.url)
    except Exception as e:
        print("%-10s ERROR %s" % (name, e))
