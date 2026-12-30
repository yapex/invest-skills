#!/usr/bin/env python3
"""TXT 年报表格窗口打印器：SEC 10-K 表格被 html2text 拆成单数字行时，按关键词锚点打印上下文窗口供人工读数。
用法: python3 scripts/txt_table_windows.py <txt文件1> [txt文件2 ...] --keywords "词1|词2" [--window 30]
2026-09-01 AWS 分部专题首跑实测：AMZN 四份 10-K 分部表读数与 Note 勾稽一致。
"""
import re, sys, argparse

ap = argparse.ArgumentParser()
ap.add_argument("files", nargs="+")
ap.add_argument("--keywords", required=True)
ap.add_argument("--window", type=int, default=30)
args = ap.parse_args()
raw_kw = args.keywords.replace(",", "|") if ("|" not in args.keywords and "," in args.keywords) else args.keywords
kw = re.compile(raw_kw)

for path in args.files:
    lines = open(path).read().split("\n")
    print(f"########## {path} ##########")
    hits = [i for i, ln in enumerate(lines) if kw.search(ln)]
    if not hits:
        print("（未命中关键词；多词请用 | 分隔，港股年报请用繁体词族如 資本開支|預付款項|回購）")
    shown = set()
    for i in hits:
        if any(abs(i - s) < args.window for s in shown):
            continue
        shown.add(i)
        for j in range(max(0, i - 2), min(len(lines), i + args.window)):
            print(j, lines[j][:150])
        print("...")
    print()
