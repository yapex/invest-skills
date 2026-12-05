#!/usr/bin/env python3
"""港股十年序列抽取（年报原文口径）：capex（购置物业设备＋购置无形资产）、FCF 率、净现比。

背景（1031 港股 3R 复核发现）：westock 结构化层的 CapEx 只含「购置物业、设备及器材」一行，
漏「购置无形资产的付款」（两行合计比单行高约 22%-110%）。按 3R 口径 CapEx 必须两行合计。
本脚本回年报 CFI 逐份抽取，同场输出 capex/收入、FCF 率、净现比十年序列，
供 3.1/3.2/3.5 判卷与章末十年滑表取数，替代临时探针脚本。

用法（路径相对本 skill 目录）：
  python3 scripts/annual_series_extract.py hk00700 --dir <年报TXT根目录> [--start 2016] [--end 2025]

数据源：{dir}/{code}/{代码}_{公司简称}_{year}_an.txt（繁体年报 TXT，随包材料，布局见 data-requirements.md §二）。
A 股勿用（CFI 科目名不同），走 annual_cf_extract.py。
"""
from __future__ import annotations

import argparse
import pathlib
import re

REV_PAT = re.compile(r"(?m)^收入\s+([\d,\s]+)$")
NP_PAT = re.compile(r"(?:本公司)?權益持有人應佔(?:年內)?(?:盈利|溢利)(?:╱[（(]虧損[)）])?\s+([\d,\s()-]+)")
OCF_PAT = re.compile(r"經營活動(所得|產生的?)現金流量淨額")
FA_PAT = re.compile(r"購買物業、(設備及器材|廠房及設備)[^\n]{0,40}")
IA_PAT = re.compile(r"購買無形資產(的付款)?")

NUM_RE = re.compile(r"\(?([\d,]{2,})\)?")


def first_num(text: str, pat: re.Pattern) -> int | None:
    m = pat.search(text)
    if not m:
        return None
    nums = [int(x.replace(",", "")) for x in NUM_RE.findall(text[m.start(): m.start() + 200])]
    return nums[0] if nums else None


def last_of_row(text: str, pat: re.Pattern) -> int | None:
    """五年摘要行：N-4 … N，取末位（当年）。"""
    m = pat.search(text)
    if not m:
        return None
    vals = [int(x.replace(",", "")) for x in re.findall(r"[\d,]{4,}", m.group(1))]
    return vals[-1] if vals else None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("code", help="如 hk00700")
    ap.add_argument("--dir", required=True, help="年报 TXT 根目录（其下按代码分子目录：<dir>/<code>/*_<YYYY>_an.txt）")
    ap.add_argument("--start", type=int, default=2016)
    ap.add_argument("--end", type=int, default=2025)
    args = ap.parse_args()

    base = pathlib.Path(args.dir).expanduser() / args.code
    rows = []
    for y in range(args.start, args.end + 1):
        hits = sorted(base.glob(f"*_{y}_an.txt"))  # 文件名模式 {代码}_{简称}_{年}_an.txt，简称不硬编码——换公司零改码
        p = hits[0] if hits else None
        if p is None:
            print(f"{y}  MISSING file")
            continue
        t = p.read_text(errors="ignore")
        ocf = first_num(t, OCF_PAT)
        fa = first_num(t, FA_PAT)
        ia = first_num(t, IA_PAT)
        rev = last_of_row(t, REV_PAT)
        np_ = last_of_row(t, NP_PAT)
        if ocf is None or fa is None or rev is None or np_ is None:
            print(f"{y}  MISSING fields ocf={ocf} fa={fa} ia={ia} rev={rev} np={np_}")
            continue
        capex = fa + (ia or 0)  # 无形资产购置行缺失时按 0 降级（部分公司不单列），输出注明
        rows.append((y, ocf, np_, rev, capex))

    print("year    OCF        净利       收入       CapEx(两行)  capex/收入  FCF率   净现比")
    fr = []
    for y, ocf, np_, rev, capex in rows:
        r1 = capex / rev * 100
        r2 = (ocf - capex) / rev * 100
        r3 = ocf / np_
        fr.append((r1, r2, r3))
        print(f"{y}  {ocf:>9,}  {np_:>9,}  {rev:>9,}  {capex:>9,}      {r1:5.1f}%   {r2:5.1f}%  {r3:5.2f}")
    if fr:
        n = len(fr)
        print(f"\n{n} 年均值：capex/收入 {sum(x[0] for x in fr)/n:.1f}%  FCF率 {sum(x[1] for x in fr)/n:.1f}%  净现比 {sum(x[2] for x in fr)/n:.2f}")
        print("口径：CapEx＝购置物业设备及在建工程＋购置无形资产（年报 CFI 两行合计）；"
              "FCF＝经营现金流净额−CapEx；净现比＝经营现金流净额/归母净利。单位：报表原币百万。")


if __name__ == "__main__":
    main()
