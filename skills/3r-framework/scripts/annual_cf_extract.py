#!/usr/bin/env python3
"""A股年报现金流量表关键项抽取 + 3.5 滚动基金核算（结构化层缺 CapEx / 分红字段时的 L1 兜底）

存在理由（2026-10-14 福耀案）：A 股结构化层常**没有** CapEx 与分红字段，
`gold_content.py` 只能降级用「投资净流出代理」，实测把福耀 2024 年 CapEx 算成 0.56 亿
（真值 54.81 亿），3.2/3.5 判卷全废。A股这两项必须回年报原文取——本脚本固化该路径。

用法（路径相对本 skill 目录）:
    python3 scripts/annual_cf_extract.py <bundle.json> --dir <年报TXT目录> \
        [--years 10] [--shares 2.609743532e9] [--shares-start 2.5e9] [--np 净利.json] [--json]

    年报 TXT 是随包非标量材料（data-requirements.md §二），文件名 `<代码>_<简称>_<YYYY>_an.txt`；
    归母净利默认取包内 parent_net_profit（FY），年末价取包内 market_series.close。

产出:
  1) 年报关键项年表（本期/上年，亿元）：OCF / CapEx / 分配股利利润偿付利息 / 偿还债务 / 取得借款 / 现金净增加 / 现金分红（含税）
  2) 3.2 CapEx/净利、3.1 净现比 序列（净利取包内 parent_net_profit 或 --np 传入）
  3) 3.5 FCF 年表 + 分配 + 留存；留存为负 → 股东总账 MOIC（需 --shares 与 kline 不复权年末价）

零幻觉约定：抽不到就写 None，禁猜；口径坑见 references/pitfalls-full.md #14/#22。
"""
import argparse
import json
import os
import re
import sys

from _common import YI, detect_txt_unit_scale, find_statement_pos, fy, load_bundle, market_series

NUM = r"(?:\(\s*[\d,]+(?:\.\d+)?\s*\)|-?[\d,]+(?:\.\d+)?)"
_CN_CF_HINTS = ("合并及公司现金流量表", "合并现金流量表", "现金流量表")
_CN_CF_OTHER_STMTS = (
    "合并资产负债表",
    "合并利润表",
    "合并现金流量表",
    "母公司资产负债表",
    "母公司利润表",
    "合并及公司资产负债表",
    "合并及公司利润表",
    "合并及公司现金流量表",
    "财务报表附注",
)
_OPT_NOTE_RE = r"(?:\s*(?:[一二三四五六七八九十百]+\s*[（(]\s*\d{1,3}\s*[）)](?:\s*[（(]\s*[a-z0-9]{1,4}\s*[）)])*|附[注註]\s*\d{0,3})[\s,，、]*)?"

TARGETS = [
    ("ocf", r"经\s*营\s*活\s*动\s*(?:产\s*生\s*(?:[/╱]\s*[（(]\s*使\s*用\s*[）)])?|[（(]\s*使\s*用\s*[）)]\s*[/╱]\s*产\s*生)\s*的\s*现\s*金\s*流\s*量\s*净\s*额"),
    ("capex", r"购\s*建\s*固\s*定\s*资\s*产\s*、\s*无\s*形\s*资\s*产\s*和\s*其\s*他\s*长\s*期\s*资\s*产\s*(?:所\s*)?支\s*付\s*(?:的\s*)?现\s*金"),
    ("dividend_paid", r"分\s*配\s*股\s*利\s*、\s*利\s*润\s*或\s*偿\s*付\s*利\s*息\s*(?:所\s*)?支\s*付\s*(?:的\s*)?现\s*金"),
    ("debt_repay", r"偿\s*还\s*债\s*务\s*(?:所\s*)?支\s*付\s*(?:的\s*)?现\s*金"),
    ("borrow", r"取\s*得\s*借\s*款\s*(?:所\s*)?收\s*到\s*(?:的\s*)?现\s*金"),
    ("cash_net_inc", r"现\s*金\s*及\s*现\s*金\s*等\s*价\s*物\s*净\s*增\s*加\s*额"),
]
# 现金分红（当年宣告口径）：先新式表格，再各家行文兜底。
# 匹配一律要求金额 ≥1000 万——长电式年报的「现金分红政策」对照表里有 `0.00` 空单元格，
# 不加下限会把分红读成 0（2026-10-14 长电案实测：2024 年被读成 0.00 元）。
DIV_PATTERNS = [
    (r"现金分红金额（含税）\s*([\d,]+(?:\.\d+)?)", 1.0),
    (r"现金分红金额\(含税\)\s*([\d,]+(?:\.\d+)?)", 1.0),
    (r"现金分红金额(?:[（(]?(元)[）)]?)?[（(]含税[）)](?:注[（(]?\d+[）)]?)?\s*([\d,]+(?:\.\d+)?)", 1.0),
    (r"现金分红金额[（(](万元)[）)][（(]含税[）)](?:注[（(]?\d+[）)]?)?\s*([\d,]+(?:\.\d+)?)", 1e4),
    (r"现金分红金额[（(](千元)[）)][（(]含税[）)](?:注[（(]?\d+[）)]?)?\s*([\d,]+(?:\.\d+)?)", 1e3),
    (r"共分派现金股利\s*([\d,]+(?:\.\d+)?)\s*元", 1.0),      # 长电 2018-2023
    (r"共派发现金股利\s*([\d,]+(?:\.\d+)?)\s*元", 1.0),      # 长电 2024-2025
    (r"共派发股利人民币\s*([\d,]+(?:\.\d+)?)\s*元", 1.0),
    (r"共派发现金股利人民币\s*([\d,]+(?:\.\d+)?)\s*元", 1.0),
    (r"合计拟派发现金股利人民币\s*([\d,]+(?:\.\d+)?)", 1.0),
    (r"共计分配现金股利\s*([\d,]+(?:\.\d+)?)\s*元", 1.0),     # 长电 2016（老股东/重组方两档）
    (r"派发现金股利总额\s*([\d,]+(?:\.\d+)?)\s*元", 1.0),
    (r"派发现金股利[^。]{0,90}?(?:共计|合计)\s*([\d,]+(?:\.\d+)?)\s*元", 1.0),
]
DIV_MIN = 1e7  # 1000 万下限


def num(s):
    s = str(s).strip()
    neg = (s.startswith("(") and s.endswith(")")) or s.startswith("-")
    v = float(s.replace(",", "").replace("(", "").replace(")", "").replace("-", ""))
    return -v if neg else v


def fuzz(label_rx):
    return label_rx


def _extract_two_cols(tail):
    """从现金流量表科目后提取本期/上期两列数值，自动跳过中文附注号（四(64)(c)）或 1-2 位附注索引。"""
    s = re.sub(r"[\s\u3000]+", " ", tail or "").strip()
    m_note = re.match(_OPT_NOTE_RE, s)
    if m_note:
        s = s[m_note.end() :].lstrip()
    tokens = re.findall(r"\(\s*[\d,]+(?:\.\d+)?\s*\)|-?[\d,]+(?:\.\d+)?|(?<!\S)[–—](?!\S)", s)
    if tokens and tokens[0].isdigit() and len(tokens[0]) <= 2 and len(tokens) >= 3:
        tokens = tokens[1:]
    if len(tokens) < 2 or tokens[0] in ("–", "—"):
        return None
    v0 = 0.0 if tokens[0] in ("–", "—") else num(tokens[0])
    v1 = 0.0 if tokens[1] in ("–", "—") else num(tokens[1])
    return [v0, v1]


def extract(path):
    raw = open(path, encoding="utf-8", errors="ignore").read()
    cf_pos = find_statement_pos(raw, _CN_CF_HINTS, other_stmts=_CN_CF_OTHER_STMTS)
    if cf_pos is not None:
        cf_slice = raw[cf_pos : min(len(raw), cf_pos + 16000)]
        stmt_scale = detect_txt_unit_scale(raw, cf_pos, prefer_after=True)
    else:
        cf_slice = raw
        stmt_scale = detect_txt_unit_scale(raw)

    blob = re.sub(r"[\s\u3000]+", " ", cf_slice)
    # 中文行文用「去空白」版：PDF 转 TXT 常把数字/句子在行间断开，
    # 只把空白折成空格仍会漏（长电 2020/2021 分红行即此因，2026-10-14 实测）。
    blob_ns = re.sub(r"[\s\u3000]+", "", raw)
    out = {}
    for key, label_rx in TARGETS:
        m = re.search(label_rx, blob)
        pair = _extract_two_cols(blob[m.end() : m.end() + 220]) if m else None
        out[key] = [pair[0] * stmt_scale, pair[1] * stmt_scale] if pair else None
    for pat, div_scale in DIV_PATTERNS:
        m = re.search(pat, blob_ns)
        if m:
            v = num(m.group(m.lastindex or 1)) * div_scale
            if v >= DIV_MIN:      # 空单元格 0.00 / 单位错值一律跳过，继续试下一模式
                out["div_declared"] = v
                break
    else:
        out["div_declared"] = None
    return out


def year_end_close(bundle, year):
    """年末不复权收盘：market_series.close 里 12-15～12-31 最后一个点；序列够不到则退到当年最后一个点 → (price, date)"""
    pts = [(d, v) for d, v in market_series(bundle, "close") if v is not None and d.startswith(str(year))]
    if not pts:
        return None, None
    d, v = next(((d, v) for d, v in reversed(pts) if d[5:] >= "12-15"), pts[-1])
    return v, d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bundle", help="数据包 bundle.json（归母净利 / 年末价取自包内）")
    ap.add_argument("--dir", required=True, help="年报 TXT 目录（随包材料，文件名 *_<YYYY>_an.txt）")
    ap.add_argument("--years", type=int, default=10)
    ap.add_argument("--shares", type=float, default=None, help="期末/当前总股本（股），传了才算市值/股东总账")
    ap.add_argument("--shares-start", dest="shares_start", type=float, default=None,
                    help="期初（首年上一年末）总股本（股）。★有增发/配股史的公司必须传，"
                         "否则用当前股本算期初市值会高估（福耀 2021 年 H股配售 1.011 亿股："
                         "误用当前股本 → MOIC 4.99x/17.4%%，真值 5.19x/17.9%%）")
    ap.add_argument("--np", default=None, help="归母净利序列 JSON {年份:亿}（不传则取包内 parent_net_profit FY）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    bundle = load_bundle(args.bundle)
    d = os.path.expanduser(args.dir)
    if not os.path.isdir(d):
        sys.exit(f"年报目录不存在: {d}（年报 TXT 是随包材料，备包时一并准备，见 data-requirements.md §二）")

    files = sorted(f for f in os.listdir(d) if f.endswith("_an.txt"))
    if not files:
        sys.exit(f"{d} 下没有 *_an.txt 年报 TXT")
    years = [re.search(r"_(\d{4})_an", f).group(1) for f in files if re.search(r"_(\d{4})_an", f)]
    years = sorted(years)[-args.years:]

    res = {}
    for y in years:
        p = os.path.join(d, f"{[f for f in files if f'_{y}_an' in f][0]}")
        res[y] = extract(p)

    # 归母净利：优先 --np 传入，否则包内 parent_net_profit（FY，亿）
    np_ = {}
    if args.np:
        np_ = json.load(open(os.path.expanduser(args.np)))
    else:
        np_ = {str(y): v / YI for y, v in fy(bundle, "parent_net_profit").items()}
        if not np_:
            print("⚠️ 包内 parent_net_profit 无 FY 读数，净利列留空", file=sys.stderr)

    hdr = ["year", "OCF", "CapEx", "FCF", "分红(宣告)", "留存", "CapEx/净利", "净现比"]
    print(" | ".join(hdr))
    tot = dict(fcf=0.0, div=0.0, capex=0.0, ocf=0.0)
    for y in years:
        r = res[y]
        ocf = r["ocf"][0] / YI if r["ocf"] else None
        capex = abs(r["capex"][0]) / YI if r["capex"] else None
        div = r["div_declared"] / YI if r["div_declared"] else None
        fcf = (ocf - capex) if (ocf is not None and capex is not None) else None
        npv = np_.get(y)
        if ocf is not None:
            tot["ocf"] += ocf
        if capex is not None:
            tot["capex"] += capex
        if fcf is not None:
            tot["fcf"] += fcf
        if div is not None:
            tot["div"] += div
        cells = [y,
                 f"{ocf:.2f}" if ocf is not None else "None",
                 f"{capex:.2f}" if capex is not None else "None",
                 f"{fcf:.2f}" if fcf is not None else "None",
                 f"{div:.2f}" if div is not None else "None",
                 f"{fcf-div:.2f}" if (fcf is not None and div is not None) else "None",
                 f"{capex/npv*100:.0f}%" if (capex is not None and npv) else "None",
                 f"{ocf/npv:.2f}" if (ocf is not None and npv) else "None"]
        print(" | ".join(cells))
    print(f"\n合计: OCF {tot['ocf']:.1f} | CapEx {tot['capex']:.1f} | FCF {tot['fcf']:.1f} | 分红 {tot['div']:.1f} "
          f"| 留存 {tot['fcf']-tot['div']:.1f}")

    ledger = None
    if args.shares:
        y0, y1 = years[0], years[-1]
        prev = str(int(y0) - 1)
        sh_start = args.shares_start or args.shares
        if args.shares_start and abs(args.shares_start - args.shares) > 1:
            print(f"\n股本变化：期初 {sh_start/1e8:.4f} 亿股 → 期末 {args.shares/1e8:.4f} 亿股"
                  f"（差 {(args.shares-sh_start)/sh_start*100:.1f}%）——市值两端各用各的股本")
        elif not args.shares_start:
            print("\n⚠️ 未传 --shares-start：期初市值按期末股本算[推算]；有增发/配股史的公司须补传（见 --help）")
        p0, d0 = year_end_close(bundle, prev)
        p1, d1 = year_end_close(bundle, y1)
        if p0 and p1:
            mv0, mv1 = p0 * sh_start / YI, p1 * args.shares / YI
            share_ledger = (mv1 + tot["div"]) / mv0
            retain = tot["fcf"] - tot["div"]
            ledger = {"mv_start": mv0, "mv_end": mv1, "div_total": tot["div"], "retain": retain,
                      "price_start": (p0, d0), "price_end": (p1, d1)}
            print(f"\n期初市值({prev}末, 不复权 {p0}元) = {mv0:.1f}亿 | 期末市值({y1}末, {p1}元) = {mv1:.1f}亿")
            n = int(y1) - int(prev)
            if retain < 0:
                print(f"分配({tot['div']:.1f}) > FCF({tot['fcf']:.1f}) → 留存 {retain:.1f}（负）→ **股东总账口径**")
                print(f"  股东总账 MOIC = ({mv1:.1f}+{tot['div']:.1f})/{mv0:.1f} = {share_ledger:.2f}x → 年化 {(share_ledger**(1/n)-1)*100:.1f}%")
            else:
                print(f"留存 {retain:.1f} → 每留存1元创造市值 = ({mv1:.1f}-{mv0:.1f})/{retain:.1f} = {(mv1-mv0)/retain:.2f}")
            print(f"  纯市值口径 MOIC = {mv1/mv0:.2f}x → 年化 {((mv1/mv0)**(1/n)-1)*100:.1f}%（含估值倍数变化，须在报告注明）")

    if args.json:
        print("\n" + json.dumps({"years": res, "np": np_, "totals": tot, "ledger": ledger},
                                ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
