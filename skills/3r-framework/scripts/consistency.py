#!/usr/bin/env python3
"""
3R 树干① 1.3 + 报告通用：十年一致性序列（营收/净利年表 + 下滑年份检测）
用法（路径相对本 skill 目录）:
    python3 scripts/consistency.py <bundle.json> [--verify-dir <年报TXT目录>]

输入: 数据包（../invest-shared/data-bundle.md；十年 FY 序列由 data-requirements.md 声明）
输出: 十年 营收/归母净利 年表、下滑年份列表、CAGR——直接喂 1.3/3.4 两问
"""
import argparse
import glob
import os
import re
import sys

from _common import (
    YI,
    currency_unit_suffix,
    detect_txt_unit_scale,
    find_statement_pos,
    fy,
    get_market_spec,
    load_bundle,
    normalize_market,
    parse_txt_amount_with_unit,
    pick_value,
)

REV_KEYS = ["total_revenue", "operating_revenue"]   # 兼容导出；运行时按 market_specs 取
NP_KEYS = ["parent_net_profit"]

_CN_IS_HINTS = ("合并及公司利润表", "合并利润表", "利润表")
_CN_OTHER_STMTS = (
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
_HK_IS_HINTS = ("綜合損益及其他全面收益表", "綜合收益表", "綜合損益表", "合併損益表", "損益表", "收益表")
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
_NON_GAAP_GUARD_RE = re.compile(r"非(?:國際財務報告|通用會計)準則")


def _extract_np_from_txt(raw):
    """从单份 A 股/港股年报 TXT 抽取归母净利润（单位：亿元），自动适配 元/千元/万元/百万元/亿元。"""
    # 1) A 股「主要会计数据和财务指标」：归属于上市公司股东的净利润
    for m in re.finditer(r"归\s*属\s*于\s*上\s*市\s*公\s*司\s*股\s*东\s*的\s*净\s*利\s*润", raw):
        val, inline_scale = parse_txt_amount_with_unit(raw[m.end() : m.end() + 200])
        if val is not None:
            scale = inline_scale if inline_scale is not None else detect_txt_unit_scale(raw, m.start())
            return (val * scale) / YI

    # 2) A 股合并利润表兜底：归属于母公司股东/所有者的净利润
    cn_pos = find_statement_pos(raw, _CN_IS_HINTS, other_stmts=_CN_OTHER_STMTS)
    if cn_pos is not None:
        win = raw[cn_pos : min(len(raw), cn_pos + 16000)]
        stmt_scale = detect_txt_unit_scale(raw, cn_pos, prefer_after=True)
        for m in re.finditer(r"归\s*属\s*于\s*母\s*公\s*司\s*(?:股\s*东|所\s*有\s*者)\s*的\s*净\s*利\s*润", win):
            val, inline_scale = parse_txt_amount_with_unit(win[m.end() : m.end() + 200])
            if val is not None:
                return (val * (inline_scale or stmt_scale)) / YI

    # 3) 港股繁体综合损益/收益表：安踏「溢利分配為：\n本公司股東」及通用「本公司權益持有人/股東應佔盈利」
    hk_pos = find_statement_pos(raw, _HK_IS_HINTS, other_stmts=_HK_OTHER_STMTS)
    if hk_pos is not None:
        win = raw[hk_pos : min(len(raw), hk_pos + 12000)]
        stmt_scale = detect_txt_unit_scale(raw, hk_pos, prefer_after=True)
        for pat in (
            r"(?:溢利分配為|下列人士應佔)\s*[：:]\s*本公司(?:股東|權益持有人|擁有人)",
            r"本公司(?:權益持有人|擁有人|股東)應佔(?:年內|期內)?(?:盈利|溢利)",
        ):
            for m in re.finditer(pat, win):
                prefix = win[max(0, m.start() - 20) : m.start()]
                if _NON_GAAP_GUARD_RE.search(prefix):
                    continue
                val, inline_scale = parse_txt_amount_with_unit(win[m.end() : m.end() + 200])
                if val is not None:
                    return (val * (inline_scale or stmt_scale)) / YI

    # 4) 港股五年摘要兜底（无独立收益表标题时）
    for m in re.finditer(r"本公司(?:權益持有人|擁有人|股東)應佔(?:年內|期內)?(?:盈利|溢利)", raw):
        prefix = raw[max(0, m.start() - 20) : m.start()]
        if _NON_GAAP_GUARD_RE.search(prefix):
            continue
        ls = raw.rfind("\n", 0, m.start()) + 1
        le = raw.find("\n", m.start())
        row_tail = raw[m.end() : (len(raw) if le < 0 else le)]
        nums = re.findall(r"-?[\d,]{4,}(?:\.\d+)?", row_tail)
        if len(nums) >= 4:
            sc = detect_txt_unit_scale(raw, m.start())
            return (float(nums[-1].replace(",", "")) * sc) / YI
        val, inline_scale = parse_txt_amount_with_unit(raw[m.end() : m.end() + 200])
        if val is not None:
            sc = inline_scale if inline_scale is not None else detect_txt_unit_scale(raw, m.start())
            return (val * sc) / YI
    return None


def annual_np(dirpath):
    """年报原文 TXT（`*_<YYYY>_an.txt`）逐年抽归母净利润 → {year: 亿}（兼容 A 股/港股与 元/千元/百万元）。"""
    out = {}
    for p in glob.glob(os.path.join(os.path.expanduser(dirpath), "*_an.txt")):
        m = re.match(r".*_(\d{4})_an\.txt$", os.path.basename(p))
        if not m:
            continue
        with open(p, encoding="utf-8", errors="ignore") as fh:
            val = _extract_np_from_txt(fh.read())
        if val is not None:
            out[m.group(1)] = val
    return out


def cagr(pairs):
    (y0, v0), (y1, v1) = pairs[0], pairs[-1]
    n = int(y1) - int(y0)
    return ((v1 / v0) ** (1 / n) - 1) * 100 if v0 > 0 and v1 > 0 and n else None


def main():
    ap = argparse.ArgumentParser(description="3R 1.3 十年一致性序列（吃数据包）")
    ap.add_argument("bundle", help="数据包 bundle.json（validate_bundle.py 校验过）")
    ap.add_argument("--verify-dir", default=None, help="年报 TXT 目录（*_<YYYY>_an.txt），传了才做归母净利原文抽验")
    a = ap.parse_args()
    b = load_bundle(a.bundle)
    meta = b.get("meta") or {}
    issues = b.get("issues") or []
    market = normalize_market(meta.get("market"))
    spec = get_market_spec(market)
    rev_keys = spec["revenue_fields"]
    ccy = meta.get("currency") or spec["default_currency"]
    unit = currency_unit_suffix(ccy)
    rev_tr, rev_op = fy(b, "total_revenue"), fy(b, "operating_revenue")
    nps = fy(b, "parent_net_profit")
    years = sorted((set(rev_tr) | set(rev_op)) & set(nps))
    if not years:
        # 不抛 IndexError 糊脸：把真实原因（缺表/口径）打出来（2026-10-14 长电案）
        print(f"❌ 营收 / 归母净利年报序列不可用：meta.data_through={meta.get('data_through')} currency={ccy}")
        print(f"   issues: {issues or '（空）'}")
        print(f"   处置: 先跑 scripts/validate_market.py <bundle.json> 看缺口；回源补数后重跑")
        sys.exit(2)
    if issues:
        print(f"⚠️ 包内 issues: {issues}")

    print(f"=== 1.3 十年一致性（{meta.get('company', '')} {meta.get('code', '')}，单位 {ccy} 亿）===")
    print(f"year | 营收({unit}) | YoY | 归母净利({unit}) | YoY")
    revs, np_list = [], []
    prev_rev = prev_np = None
    down_rev, down_np = [], []
    for y in years:
        _, rev_raw = pick_value({"total_revenue": rev_tr.get(y), "operating_revenue": rev_op.get(y)}, rev_keys)
        rev, np_ = rev_raw / YI, nps[y] / YI
        ry = f"{(rev - prev_rev) / prev_rev * 100:+.1f}%" if prev_rev else "-"
        ny = f"{(np_ - prev_np) / prev_np * 100:+.1f}%" if prev_np else "-"
        if prev_rev and rev < prev_rev: down_rev.append(y)
        if prev_np and np_ < prev_np: down_np.append(y)
        print(f"{y} | {rev:9.1f} | {ry:>7} | {np_:8.1f} | {ny:>7}")
        revs.append((str(y), rev)); np_list.append((str(y), np_))
        prev_rev, prev_np = rev, np_

    if all(v == 0 for _, v in revs + np_list):
        print("⚠️ 全 0 表：字段没对上，禁当真数继续分析（坑点 14）")

    # 抽验叠加
    if a.verify_dir:
        ann = annual_np(a.verify_dir)
        if not ann:
            print(f"\n⚠️ 抽验跳过：{a.verify_dir} 下无 *_an.txt 年报原文")
        else:
            print(f"\n--- 归母净利 原文抽验（{len(ann)} 份年报）---")
            bad = []
            for y, v in np_list:
                av = ann.get(y)
                if av is None:
                    continue
                if abs(av - v) > max(0.5, abs(av) * 0.005):
                    bad.append((y, v, av))
                    print(f"  ❌ {y}: 数据包 {v:.2f}亿 vs 年报 {av:.2f}亿（差 {v - av:+.2f}）→ 以年报为准")
            if not bad:
                print("  ✅ 全部年份与年报一致（容差 0.5%）")
            else:
                print(f"  ⚠️ {len(bad)} 年不一致：修正前禁用于 1.3/3.4/分红率分母判卷")

    cr, cn = cagr(revs), cagr(np_list)
    fmt = lambda x: f"{x:.1f}%" if x is not None else "n/a（首末年≤0）"  # 负利润无 CAGR
    print("\n--- 1.3 一致性 ---")
    print(f'营收下滑年份: {down_rev or "无"} | 净利下滑年份: {down_np or "无"}')
    print("及格线: 无年度大幅下滑（≥-10%为「大幅」需注释）；连续两年大幅下滑=❌")
    print("--- 3.4 增长 ---")
    print(f"营收CAGR ≈ {fmt(cr)} | 归母净利CAGR ≈ {fmt(cn)}")


if __name__ == "__main__":
    main()
