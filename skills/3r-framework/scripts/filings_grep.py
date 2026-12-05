#!/usr/bin/env python3
"""filings 原文段落检索 — 10-K/年报 TXT 的正则上下文提取（2026-08-28 苹果案 aapl_mda/legal/google 三合一固化）

用法:
    python3 scripts/filings_grep.py <TXT路径> <词族1> [词族2 ...] [--context N] [--max N]

词族语法: 正则（| 表示或），例:
    filings_grep.py a.txt "repurchase.*program|capital return" "Department of Justice|DMA" --context 6

设计要点:
- 命中行打印前后 context 行（html2text 会把表格拆碎，单行匹配不可靠——坑见 us-market-field-map §六A）
- 每个词族最多输出 --max 处命中，避免长文刷屏
- 零审批纪律: 本脚本本身就是要 write 后执行的形态，解析逻辑永不内联
"""
import argparse
import re


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("txt")
    ap.add_argument("patterns", nargs="+")
    ap.add_argument("--context", type=int, default=4)
    ap.add_argument("--max", type=int, default=2)
    args = ap.parse_args()

    lines = open(args.txt, encoding="utf-8", errors="ignore").read().split("\n")
    for pat in args.patterns:
        print(f"===== 词族: {pat} =====")
        hits = 0
        try:
            rx = re.compile(pat, re.I)
        except re.error as e:
            print(f"  正则错误: {e}")
            continue
        for i, ln in enumerate(lines):
            if rx.search(ln):
                ctx = " ".join(l for l in lines[max(0, i - args.context): i + args.context + 1] if l.strip())
                print(ctx[:1500])
                print("------")
                hits += 1
                if hits >= args.max:
                    break
        if not hits:
            print("(无命中)")


if __name__ == "__main__":
    main()
