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

from _common import YI, currency_unit_suffix, fy, get_market_spec, load_bundle, normalize_market, pick_value

REV_KEYS = ["total_revenue", "operating_revenue"]   # 兼容导出；运行时按 market_specs 取
NP_KEYS = ["parent_net_profit"]


def annual_np(dirpath):
    """年报原文 TXT（`*_<YYYY>_an.txt`）逐年抽「归属于上市公司股东的净利润」→ {year: 亿}（2026-10-14 长电案）。"""
    out = {}
    for p in glob.glob(os.path.join(os.path.expanduser(dirpath), "*_an.txt")):
        m = re.match(r".*_(\d{4})_an\.txt$", os.path.basename(p))
        if not m:
            continue
        with open(p, encoding="utf-8", errors="ignore") as fh:
            t = re.sub(r"[\s\u3000]+", "", fh.read())
        mm = re.search(r"归属于上市公司股东的净利润[^0-9\-]{0,40}(-?[\d,]+\.\d{2})", t)
        if mm:
            out[m.group(1)] = float(mm.group(1).replace(",", "")) / YI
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
