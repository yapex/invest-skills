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
import sys

_HERE = pathlib.Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from _common import detect_txt_unit_scale, find_statement_pos, parse_txt_amount_with_unit  # noqa: E402

_HK_IS_HINTS = ("綜合損益及其他全面收益表", "綜合收益表", "綜合損益表", "合併損益表", "損益表", "收益表")
_HK_CF_HINTS = ("綜合現金流量表", "現金流量表")
_HK_OTHER_STMTS = (
    "綜合損益及其他全面收益表",
    "綜合收益表",
    "綜合損益表",
    "綜合全面收益表",
    "綜合財務狀況表",
    "綜合資產負債表",
    "綜合權益變動表",
    "綜合現金流量表",
    "財務報表附註",
)

REV_PAT = re.compile(r"(?m)^(?:收入|收益|營業額)\s+([\d,\s]+)$")
NP_PAT = re.compile(r"(?:本公司)?(?:權益持有人|擁有人|股東)應佔(?:年內|期內)?(?:盈利|溢利)(?:╱[（(]虧損[)）])?\s+([\d,\s()-]+)")
OCF_PAT = re.compile(r"經營活動(?:所得|產生[之的]?)(?:現金流量|現金)淨額")
FA_PAT = re.compile(r"購[買置]物業[、,，]?(?:設備及器材|廠房及設備)[^\d\n(\-–—]*")
CIP_PAT = re.compile(r"(?:支付在建工程款項|購[買置]在建工程[^\d\n(\-–—]*)")
IA_PAT = re.compile(r"購[買置]無形資產[^\d\n(\-–—]*")


def first_num(text: str, pat: re.Pattern) -> float | None:
    m = pat.search(text)
    if not m:
        return None
    val, _ = parse_txt_amount_with_unit(text[m.end() : m.end() + 240])
    return val


def last_of_row(text: str, pat: re.Pattern) -> float | None:
    """五年摘要行：N-4 … N，取末位（當年）。"""
    m = pat.search(text)
    if not m:
        return None
    vals = [int(x.replace(",", "")) for x in re.findall(r"[\d,]{4,}", m.group(1))]
    return float(vals[-1]) if vals else None


def _extract_hk_income_rev_and_np(text: str) -> tuple[float | None, float | None, float]:
    """從綜合收益表/綜合損益表抽取當年收入與歸母淨利（回傳原值及換算百萬倍率）。"""
    is_pos = find_statement_pos(text, _HK_IS_HINTS, other_stmts=_HK_OTHER_STMTS)
    if is_pos is None:
        sc = detect_txt_unit_scale(text)
        return last_of_row(text, REV_PAT), last_of_row(text, NP_PAT), sc / 1e6

    stmt_scale = detect_txt_unit_scale(text, is_pos, prefer_after=True)
    win = text[is_pos : min(len(text), is_pos + 12000)]

    # 1) Revenue: 安踏「收入/收益 + 金額」（優先直讀當期首欄）；騰訊先列子業務再出合計行「6 751,766 660,257」
    rev = None
    rev_m = re.search(r"(?m)^\s*(?:收入|收益|營業額)(?!成本|率)(?=\s|$)", win)
    if rev_m:
        end_m = re.search(r"(?m)^\s*(?:銷售成本|收入成本|毛利)", win[rev_m.start() :])
        block = win[rev_m.start() : (rev_m.start() + end_m.start() if end_m else rev_m.start() + 600)]
        rev, _ = parse_txt_amount_with_unit(block[rev_m.end() - rev_m.start() : rev_m.end() - rev_m.start() + 200])
        if rev is None and end_m:
            sub_lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            for ln in reversed(sub_lines[1:]):
                v, _ = parse_txt_amount_with_unit(ln)
                if v is not None:
                    rev = v
                    break

    # 2) Parent Net Profit: 安踏「溢利分配為：\n本公司股東」或通用「本公司權益持有人/股東應佔盈利/溢利」
    np_ = None
    for pat in (
        re.compile(r"(?:溢利分配為|下列人士應佔)\s*[：:]\s*本公司(?:股東|權益持有人|擁有人)"),
        re.compile(r"(?<!非國際財務報告準則)(?<!非通用會計準則)本公司(?:權益持有人|擁有人|股東)應佔(?:年內|期內)?(?:盈利|溢利)"),
    ):
        np_ = first_num(win, pat)
        if np_ is not None:
            break

    if rev is None:
        rev = last_of_row(text, REV_PAT)
    if np_ is None:
        np_ = last_of_row(text, NP_PAT)
    return rev, np_, stmt_scale / 1e6


def _extract_hk_cf_items(text: str) -> tuple[float | None, float | None, float | None, float | None, float]:
    """從綜合現金流量表抽取 OCF / 購置物業設備 / 在建工程 / 購置無形資產及換算百萬倍率。"""
    cf_pos = find_statement_pos(text, _HK_CF_HINTS, other_stmts=_HK_OTHER_STMTS)
    if cf_pos is None:
        sc = detect_txt_unit_scale(text)
        ocf = first_num(text, OCF_PAT)
        fa = first_num(text, FA_PAT)
        ia = first_num(text, IA_PAT)
        return ocf, abs(fa) if fa is not None else None, None, abs(ia) if ia is not None else None, sc / 1e6

    stmt_scale = detect_txt_unit_scale(text, cf_pos, prefer_after=True)
    win = text[cf_pos : min(len(text), cf_pos + 12000)]
    ocf = first_num(win, OCF_PAT)

    inv_start = win.find("投資活動")
    fin_start = win.find("融資活動", max(inv_start, 0)) if inv_start >= 0 else -1
    cfi_win = win[inv_start : (fin_start if fin_start > inv_start else min(len(win), inv_start + 5000))] if inv_start >= 0 else win

    fa_m = FA_PAT.search(cfi_win)
    fa = first_num(cfi_win, FA_PAT)
    cip = None
    if fa_m and "在建工程" not in fa_m.group(0):
        cip_raw = first_num(cfi_win, CIP_PAT)
        if cip_raw is not None:
            cip = abs(cip_raw)
    ia_raw = first_num(cfi_win, IA_PAT)
    return (
        ocf,
        abs(fa) if fa is not None else None,
        cip,
        abs(ia_raw) if ia_raw is not None else None,
        stmt_scale / 1e6,
    )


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
        rev_raw, np_raw, is_to_mn = _extract_hk_income_rev_and_np(t)
        ocf_raw, fa_raw, cip_raw, ia_raw, cf_to_mn = _extract_hk_cf_items(t)
        if ocf_raw is None or fa_raw is None or rev_raw is None or np_raw is None:
            print(f"{y}  MISSING fields ocf={ocf_raw} fa={fa_raw} ia={ia_raw} rev={rev_raw} np={np_raw}")
            continue
        ocf = round(ocf_raw * cf_to_mn)
        np_ = round(np_raw * is_to_mn)
        rev = round(rev_raw * is_to_mn)
        capex = round((fa_raw + (cip_raw or 0.0) + (ia_raw or 0.0)) * cf_to_mn)  # 无形资产/在建工程行缺失时按 0 降级
        rows.append((y, ocf, np_, rev, capex))

    print("year    OCF        净利       收入       CapEx(两行)  capex/收入  FCF率   净现比")
    fr = []
    for y, ocf, np_, rev, capex in rows:
        r1 = capex / rev * 100 if rev else 0.0
        r2 = (ocf - capex) / rev * 100 if rev else 0.0
        r3 = ocf / np_ if np_ else 0.0
        fr.append((r1, r2, r3))
        print(f"{y}  {ocf:>9,}  {np_:>9,}  {rev:>9,}  {capex:>9,}      {r1:5.1f}%   {r2:5.1f}%  {r3:5.2f}")
    if fr:
        n = len(fr)
        print(f"\n{n} 年均值：capex/收入 {sum(x[0] for x in fr)/n:.1f}%  FCF率 {sum(x[1] for x in fr)/n:.1f}%  净现比 {sum(x[2] for x in fr)/n:.2f}")
        print("口径：CapEx＝购置物业设备及在建工程＋购置无形资产（年报 CFI 合计）；"
              "FCF＝经营现金流净额−CapEx；净现比＝经营现金流净额/归母净利。单位：报表原币百万。")


if __name__ == "__main__":
    main()
