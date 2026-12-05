#!/usr/bin/env python3
"""年报/中报 TXT 原文批量提取 — 财报拆解+排雷 Step1 原文补位用（2026-08-29 茅台三件套复跑固化）

用法:
    cd <repo> && python3 skills/earnings-teardown/scripts/filing_extract.py <TXT路径> [--tag 标签] [--range 始:止] [--context N] [--after N] [--max N] 词族...

词族: 正则（| 表或）。三种模式可混用:
    --range 480:516        直接打印行区间（已知位置时用）
    默认模式                命中行 + 前后 --context 行（与 3r filings_grep 同风格）
    --after 30             命中行 + 后 --after 行（表格段落常用，如非经常损益表）

典型用法（茅台 2026H1 实测）:
    filing_extract.py 600519_2026_hb.txt "合同负债" "i ?茅台"          # 关键词上下文
    filing_extract.py 600519_2026_hb.txt --range 480:516              # MD&A 分部表
    filing_extract.py 600519_2026_hb.txt --after 40 "非经常性损益项目和金额"
    filing_extract.py 600519_2026_hb.txt "分配股利、利润或偿付利息" "购建固定资产、无形资产"   # CFF/CFI 段

设计要点:
- 带行号输出，可直接引用进报告（「中报 L459」体例）
- 简繁通用（正则自写）；数字行噪声由词族精度控制，不做自动过滤
- 替代早期五个一次性临时脚本的合并固化
"""
import argparse
import re


def main():
    ap = argparse.ArgumentParser(description="财报原文批量提取（行号+上下文）")
    ap.add_argument("txt")
    ap.add_argument("patterns", nargs="*")
    ap.add_argument("--range", dest="rng", default=None, help="直接打印行区间 始:止")
    ap.add_argument("--context", type=int, default=3)
    ap.add_argument("--after", type=int, default=None, help="命中行后 N 行（表格模式）")
    ap.add_argument("--before", type=int, default=0)
    ap.add_argument("--max", type=int, default=4, help="每词族最大命中数")
    args = ap.parse_args()

    lines = open(args.txt, encoding="utf-8", errors="ignore").read().split("\n")

    def emit(a, b):
        for j in range(max(0, a), min(b, len(lines))):
            t = lines[j].strip()
            if t:
                print(f"{j}: {t}")

    if args.rng:
        a, b = args.rng.split(":")
        emit(int(a), int(b) + 1)
        return

    if not args.patterns:
        ap.error("需要词族或 --range")

    for pat in args.patterns:
        print(f"\n===== 词族: {pat} =====")
        try:
            rx = re.compile(pat)
        except re.error as e:
            print(f"  正则错误: {e}")
            continue
        hits = 0
        for i, ln in enumerate(lines):
            if rx.search(ln):
                hits += 1
                print(f"--- hit@{i} ---")
                if args.after is not None:
                    emit(i, i + args.after + 1)
                else:
                    emit(i - args.before, i + args.context + 1)
                if hits >= args.max:
                    break
        if not hits:
            print("(无命中)")


if __name__ == "__main__":
    main()
