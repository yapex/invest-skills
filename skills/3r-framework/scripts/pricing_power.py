#!/usr/bin/env python3
"""3R B3 提价权危机压力测试量化计算器（纯标准库，Python 3.10 兼容）。

用法（路径相对本 skill 目录）:
    python3 scripts/pricing_power.py <bundle.json> [--json]

功能：
1. 10 年毛利率 / 销售(或SG&A)费用率 / 毛销差 / 营业利润率 / 应收与预收占比序列
2. ① 毛利率稳态检查（中位数、均值、极差、样本标准差、近 2 年偏离）
3. ② 毛销差与费用对冲检测（反伪提价 #4）
4. ③ 渠道压货与回款健康度检测（反伪提价 #3）
5. ④ 成本传导剪刀差与低谷压力年抗跌测试（反伪提价 #5）
6. ⑤ 必查 L1 原文核对单（调价纪录 / ASP 量价 / 原料周期 / 竞品定价响应）
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from typing import Any

from _common import (
    YI,
    currency_unit_suffix,
    fy,
    get_market_spec,
    load_bundle,
    normalize_market,
    pick_value,
)

L1_CHECKLIST = (
    "① 明确调价纪录：近 10 年公告/年报可追溯提价次数与幅度（出厂价/会员费/费率/高价新品迭代）。",
    "② ASP 与销量曲线：提价后 1–2 年销量/活跃用户是否未崩且毛利额扩张（剔除减量/换包装伪涨价）。",
    "③ 原料周期排查：毛利率抬升是否源于上游大宗原料暴跌而非自身顺价。",
    "④ 竞品定价响应：同行是否跟随提价（格局稳固）还是趁机低价抢份额（自家透支）。",
)


def _pct_or_none(num_val: float | None, den_val: float | None) -> float | None:
    if num_val is None or den_val is None or den_val == 0:
        return None
    return (num_val / den_val) * 100.0


def _yoy_pct(curr: float | None, prev: float | None) -> float | None:
    if curr is None or prev is None or prev <= 0:
        return None
    return ((curr - prev) / prev) * 100.0


def _fmt_pct(val: float | None, width: int = 6, signed: bool = False) -> str:
    if val is None:
        return "-".rjust(width)
    fmt = f"{val:+.1f}%" if signed else f"{val:.1f}%"
    return fmt.rjust(width)


def _fmt_num(val: float | None, width: int = 8) -> str:
    if val is None:
        return "-".rjust(width)
    return f"{val:{width}.1f}"


def _sample_stdev(vals: list[float]) -> float | None:
    if len(vals) < 2:
        return None
    return statistics.stdev(vals)


def analyze_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """执行 B3 提价权 10 年序列分析，返回结构化结果字典。"""
    meta = bundle.get("meta") or {}
    market = normalize_market(meta.get("market"))
    spec = get_market_spec(market)
    ccy = meta.get("currency") or spec["default_currency"]
    unit = currency_unit_suffix(ccy)

    tr = fy(bundle, "total_revenue")
    or_ = fy(bundle, "operating_revenue")
    gps = fy(bundle, "gross_profit")
    ocs = fy(bundle, "operating_cost")
    ops = fy(bundle, "operating_profit")
    ars = fy(bundle, "accounts_receivable")
    cls_ = fy(bundle, "contract_liab")
    advs = fy(bundle, "adv_receipts")
    drs = fy(bundle, "deferred_revenue")

    if market == "us":
        exp_field = "sga_expense"
        exp_label = "SG&A率"
        spread_label = "毛-SG&A差"
        exp_note = "美股口径用合并 sga_expense（含管理费用），与 CN/HK 销售费用率不可直接横比。"
    else:
        exp_field = "sell_expense"
        exp_label = "销售费用率"
        spread_label = "毛销差"
        exp_note = None
    exps = fy(bundle, exp_field)

    rev_priority = tuple(dict.fromkeys(spec["revenue_denominator_fields"] + spec["revenue_fields"]))
    all_years = sorted(set(tr) | set(or_))

    revs: dict[int, float] = {}
    rev_sources: dict[int, str] = {}
    for y in all_years:
        rk, rv = pick_value({"total_revenue": tr.get(y), "operating_revenue": or_.get(y)}, rev_priority)
        if rv is not None and rv > 0:
            revs[y] = rv
            rev_sources[y] = rk

    years = sorted(revs)
    raw_rows: list[dict[str, Any]] = []
    sign_warnings: list[str] = []
    for y in years:
        rev = revs[y]
        gp_src = None
        if y in gps:
            gp = gps[y]
            gp_src = "gross_profit"
            cogs = ocs[y] if y in ocs else (rev - gp)
        elif y in ocs:
            cogs = ocs[y]
            gp = rev - cogs
            gp_src = "derived(rev-cost)"
        else:
            gp = None
            cogs = None

        if cogs is not None and cogs < 0:
            sign_warnings.append(
                f"⚠️ 口径警告：{y} 年营业成本为负值（{cogs / YI:.2f}{unit}），请核对数据源符号方向"
            )

        exp_val = exps.get(y)
        op_val = ops.get(y)
        ar_val = ars.get(y)
        if y in cls_ or y in advs:
            prepay_val = (cls_.get(y) or 0.0) + (advs.get(y) or 0.0)
            prepay_src = (
                "contract_liab+adv_receipts"
                if (y in cls_ and y in advs)
                else ("contract_liab" if y in cls_ else "adv_receipts")
            )
            prepay_family = "cas_prepay"
        elif y in drs:
            prepay_val = drs[y]
            prepay_src = "deferred_revenue"
            prepay_family = "deferred_revenue"
        else:
            prepay_val = None
            prepay_src = None
            prepay_family = None

        gm = _pct_or_none(gp, rev)
        if exp_val is not None and exp_val < 0:
            sign_warnings.append(
                f"⚠️ 口径警告：{y} 年 {exp_field} 为负值（{exp_val / YI:.2f}{unit}），已跳过该年{spread_label}避免虚增，请核对符号方向"
            )
            exp_ratio = None
            spread = None
        else:
            exp_ratio = _pct_or_none(exp_val, rev)
            spread = (gm - exp_ratio) if (gm is not None and exp_ratio is not None) else None
        opm = _pct_or_none(op_val, rev)
        ar_ratio = _pct_or_none(ar_val, rev)
        prepay_ratio = _pct_or_none(prepay_val, rev)

        raw_rows.append(
            {
                "year": y,
                "rev": rev,
                "rev_yi": rev / YI,
                "gp": gp,
                "cogs": cogs,
                "gp_source": gp_src,
                "exp_val": exp_val,
                "op_val": op_val,
                "ar_val": ar_val,
                "prepay_val": prepay_val,
                "prepay_source": prepay_src,
                "prepay_family": prepay_family,
                "gm": gm,
                "exp_ratio": exp_ratio,
                "spread": spread,
                "opm": opm,
                "ar_ratio": ar_ratio,
                "prepay_ratio": prepay_ratio,
            }
        )

    by_year = {r["year"]: r for r in raw_rows}
    prepay_breaks: list[int] = []
    for r in raw_rows:
        prev = by_year.get(r["year"] - 1)
        r["rev_yoy"] = _yoy_pct(r["rev"], prev["rev"]) if prev else None
        r["cogs_yoy"] = _yoy_pct(r["cogs"], prev["cogs"]) if prev else None
        r["scissors"] = (
            (r["rev_yoy"] - r["cogs_yoy"])
            if (r["rev_yoy"] is not None and r["cogs_yoy"] is not None)
            else None
        )
        r["ar_yoy"] = _yoy_pct(r["ar_val"], prev["ar_val"]) if prev else None
        if (
            prev is not None
            and r["prepay_family"] is not None
            and prev["prepay_family"] is not None
            and r["prepay_family"] != prev["prepay_family"]
        ):
            r["prepay_yoy"] = None
            prepay_breaks.append(r["year"])
        else:
            r["prepay_yoy"] = _yoy_pct(r["prepay_val"], prev["prepay_val"]) if prev else None

    gm_rows = [r for r in raw_rows if r["gm"] is not None]
    if not gm_rows:
        return {
            "company": meta.get("company", ""),
            "code": meta.get("code", ""),
            "market": market,
            "currency": ccy,
            "unit": unit,
            "exp_field": exp_field,
            "exp_label": exp_label,
            "spread_label": spread_label,
            "exp_note": exp_note,
            "degraded": True,
            "reason": "missing_gross_profit_and_operating_cost",
            "summary": {},
            "yearly": [],
            "alerts": [
                "[降级/金融豁免] 缺少 gross_profit 与 operating_cost，跳过传统毛利率/毛销差检测，请改走净息差/费率或行业适配器"
            ],
            "l1_checklist": list(L1_CHECKLIST),
        }

    alerts: list[str] = list(sign_warnings)

    # ① 毛利率稳态
    gm_vals = [r["gm"] for r in gm_rows]
    gm_median = statistics.median(gm_vals)
    gm_mean = statistics.mean(gm_vals)
    gm_min = min(gm_vals)
    gm_max = max(gm_vals)
    gm_range = gm_max - gm_min
    gm_std = _sample_stdev(gm_vals)
    recent_2 = gm_vals[-2:]
    recent_2_mean = statistics.mean(recent_2)
    recent_dev = recent_2_mean - gm_median

    if gm_median >= 40.0 and (gm_range / 2.0) < 5.0:
        gm_tier = "✅ 稳态高毛利（中枢≥40% 且半极差<5pp）"
    elif gm_median >= 25.0:
        gm_tier = "⚠️ 中等毛利或波动偏大（需结合 ASP/效率判定）"
    else:
        gm_tier = "❌ 低毛利红灯（中枢<25%）"
        alerts.append(f"毛利率中枢 {gm_median:.1f}% < 25%，触发低毛利红灯")

    # ② 毛销差与费用对冲检测（伪提价 #4）
    spread_rows = [r for r in gm_rows if r["spread"] is not None]
    expense_check: dict[str, Any] = {"available": bool(spread_rows)}
    if len(spread_rows) >= 4:
        win = 3 if len(spread_rows) >= 6 else len(spread_rows) // 2
        early = spread_rows[:win]
        late = spread_rows[-win:]
        early_gm = statistics.mean(r["gm"] for r in early)
        late_gm = statistics.mean(r["gm"] for r in late)
        early_sp = statistics.mean(r["spread"] for r in early)
        late_sp = statistics.mean(r["spread"] for r in late)
        opm_early_vals = [r["opm"] for r in early if r["opm"] is not None]
        opm_late_vals = [r["opm"] for r in late if r["opm"] is not None]
        delta_opm = (
            statistics.mean(opm_late_vals) - statistics.mean(opm_early_vals)
            if (opm_early_vals and opm_late_vals)
            else None
        )
        delta_gm = late_gm - early_gm
        delta_sp = late_sp - early_sp
        offset_flag = delta_gm >= 1.5 and (
            delta_sp <= 0.0 or (delta_opm is not None and delta_opm <= -1.0)
        )
        spread_deterioration = (not offset_flag) and (delta_sp <= -2.0)
        expense_check.update(
            {
                "window_years": win,
                "early_years": [r["year"] for r in early],
                "late_years": [r["year"] for r in late],
                "early_gm": early_gm,
                "late_gm": late_gm,
                "delta_gm": delta_gm,
                "early_spread": early_sp,
                "late_spread": late_sp,
                "delta_spread": delta_sp,
                "delta_opm": delta_opm,
                "offset_warning": offset_flag,
                "spread_deterioration": spread_deterioration,
            }
        )
        if offset_flag:
            msg = (
                f"⚠️ 费用对冲预警（伪提价 #4）：后{win}年毛利率较前{win}年 {delta_gm:+.1f}pp，"
                f"但{spread_label}仅 {delta_sp:+.1f}pp"
            )
            if delta_opm is not None:
                msg += f"、营业利润率 {delta_opm:+.1f}pp"
            alerts.append(msg)
        elif spread_deterioration:
            alerts.append(
                f"⚠️ 毛销差恶化预警：后{win}年{spread_label}较前{win}年 {delta_sp:+.1f}pp（费用扩张侵蚀毛利留存）"
            )
    elif spread_rows:
        expense_check.update(
            {
                "sample_too_short": True,
                "latest_spread": spread_rows[-1]["spread"],
                "offset_warning": False,
                "spread_deterioration": False,
            }
        )
    else:
        expense_check["offset_warning"] = False
        expense_check["spread_deterioration"] = False

    # ③ 渠道压货与回款健康度（伪提价 #3）
    ar_alerts: list[dict[str, Any]] = []
    prepay_alerts: list[dict[str, Any]] = []
    for r in raw_rows:
        if (
            r["ar_yoy"] is not None
            and r["rev_yoy"] is not None
            and r["ar_ratio"] is not None
            and r["ar_ratio"] >= 5.0
            and (r["ar_yoy"] - r["rev_yoy"]) > 15.0
        ):
            gap = r["ar_yoy"] - r["rev_yoy"]
            ar_alerts.append(
                {
                    "year": r["year"],
                    "ar_yoy": r["ar_yoy"],
                    "rev_yoy": r["rev_yoy"],
                    "gap_pp": gap,
                    "ar_ratio": r["ar_ratio"],
                }
            )
            alerts.append(
                f"⚠️ 渠道压货预警（伪提价 #3）：{r['year']} 应收 YoY({r['ar_yoy']:+.1f}%) "
                f"跑赢营收 YoY({r['rev_yoy']:+.1f}%) {gap:+.1f}pp"
            )
        prev = by_year.get(r["year"] - 1)
        if (
            r["prepay_yoy"] is not None
            and prev is not None
            and prev["prepay_ratio"] is not None
            and prev["prepay_ratio"] >= 3.0
            and r["prepay_yoy"] < -25.0
        ):
            prepay_alerts.append(
                {
                    "year": r["year"],
                    "prepay_yoy": r["prepay_yoy"],
                    "prev_prepay_ratio": prev["prepay_ratio"],
                }
            )
            alerts.append(
                f"⚠️ 渠道蓄水池缩水预警（伪提价 #3）：{r['year']} 合同负债/递延收入同比 {r['prepay_yoy']:+.1f}%（<-25%）"
            )

    # ④ 成本传导剪刀差与低谷压力年抗跌测试（伪提价 #5）
    scissors_rows = [r for r in raw_rows if r["scissors"] is not None]
    pos_scissors = [r for r in scissors_rows if r["scissors"] > 0]
    yoy_gm_rows = [r for r in gm_rows if r["rev_yoy"] is not None]
    stress_results: list[dict[str, Any]] = []
    stress_warning = False
    base_gm = None
    base_spread = None
    if len(yoy_gm_rows) >= 2:
        k_stress = 2 if len(yoy_gm_rows) >= 4 else 1
        stress_picked = sorted(yoy_gm_rows, key=lambda x: (x["rev_yoy"], x["year"]))[:k_stress]
        stress_years = {r["year"] for r in stress_picked}
        non_stress = [r for r in gm_rows if r["year"] not in stress_years] or gm_rows
        base_gm = statistics.median(r["gm"] for r in non_stress)
        ns_spreads = [r["spread"] for r in non_stress if r["spread"] is not None]
        base_spread = statistics.median(ns_spreads) if ns_spreads else None
        for sr in sorted(stress_picked, key=lambda x: x["year"]):
            gm_drop = base_gm - sr["gm"]
            sp_drop = (base_spread - sr["spread"]) if (base_spread is not None and sr["spread"] is not None) else None
            hit = gm_drop > 3.0 or (sp_drop is not None and sp_drop > 3.0)
            if hit:
                stress_warning = True
                sp_part = f"，{spread_label}回撤 {sp_drop:+.1f}pp" if sp_drop is not None else ""
                alerts.append(
                    f"⚠️ 危机承压（伪提价 #5）：低谷年 {sr['year']}（营收 YoY {sr['rev_yoy']:+.1f}%）"
                    f"毛利率回撤 {gm_drop:+.1f}pp{sp_part}"
                )
            stress_results.append(
                {
                    "year": sr["year"],
                    "rev_yoy": sr["rev_yoy"],
                    "gm": sr["gm"],
                    "gm_drawdown_pp": gm_drop,
                    "spread": sr["spread"],
                    "spread_drawdown_pp": sp_drop,
                    "breached": hit,
                }
            )

    stress_no_real_downturn = bool(stress_results) and all(sr["rev_yoy"] >= 10.0 for sr in stress_results)

    yearly_out = [
        {
            "year": r["year"],
            "rev_yi": round(r["rev_yi"], 2),
            "gp_source": r["gp_source"],
            "gm_pct": round(r["gm"], 2) if r["gm"] is not None else None,
            "exp_ratio_pct": round(r["exp_ratio"], 2) if r["exp_ratio"] is not None else None,
            "spread_pct": round(r["spread"], 2) if r["spread"] is not None else None,
            "opm_pct": round(r["opm"], 2) if r["opm"] is not None else None,
            "ar_ratio_pct": round(r["ar_ratio"], 2) if r["ar_ratio"] is not None else None,
            "prepay_ratio_pct": round(r["prepay_ratio"], 2) if r["prepay_ratio"] is not None else None,
            "rev_yoy_pct": round(r["rev_yoy"], 2) if r["rev_yoy"] is not None else None,
            "cogs_yoy_pct": round(r["cogs_yoy"], 2) if r["cogs_yoy"] is not None else None,
            "scissors_pp": round(r["scissors"], 2) if r["scissors"] is not None else None,
        }
        for r in raw_rows
    ]

    return {
        "company": meta.get("company", ""),
        "code": meta.get("code", ""),
        "market": market,
        "currency": ccy,
        "unit": unit,
        "exp_field": exp_field,
        "exp_label": exp_label,
        "spread_label": spread_label,
        "exp_note": exp_note,
        "degraded": False,
        "summary": {
            "gm_years": len(gm_vals),
            "gm_median_pct": round(gm_median, 2),
            "gm_mean_pct": round(gm_mean, 2),
            "gm_min_pct": round(gm_min, 2),
            "gm_max_pct": round(gm_max, 2),
            "gm_range_pp": round(gm_range, 2),
            "gm_stdev_pp": round(gm_std, 2) if gm_std is not None else None,
            "gm_recent2_dev_pp": round(recent_dev, 2),
            "gm_tier": gm_tier,
            "expense_check": expense_check,
            "ar_alerts": ar_alerts,
            "prepay_alerts": prepay_alerts,
            "prepay_breaks": prepay_breaks,
            "sign_warnings": sign_warnings,
            "scissors_positive_years": len(pos_scissors),
            "scissors_total_years": len(scissors_rows),
            "stress_base_gm_pct": round(base_gm, 2) if base_gm is not None else None,
            "stress_base_spread_pct": round(base_spread, 2) if base_spread is not None else None,
            "stress_years": stress_results,
            "stress_warning": stress_warning,
            "stress_no_real_downturn": stress_no_real_downturn,
        },
        "yearly": yearly_out,
        "alerts": alerts,
        "l1_checklist": list(L1_CHECKLIST),
    }


def format_report(res: dict[str, Any]) -> str:
    """将分析结果格式化为可读 CLI 报告文本。"""
    lines = [
        f"=== B3 提价权量化检验 (market={res['market']}, ccy={res['currency']}, company={res['company']}) ==="
    ]
    if res.get("exp_note"):
        lines.append(f"  [口径说明] {res['exp_note']}")
    if res.get("degraded"):
        for a in res["alerts"]:
            lines.append(a)
        lines.append("\n--- ⑤ 必查 L1 原文核对单 ---")
        lines.extend(f"  {item}" for item in res["l1_checklist"])
        return "\n".join(lines)

    s = res["summary"]
    for w in s.get("sign_warnings") or ():
        lines.append(f"  {w}")
    lines.append(
        f"\nyear | 营收({res['unit']}) | 毛利率 | {res['exp_label']} | {res['spread_label']} | "
        "营业利润率 | 应收/收 | 预收/收 | 营收YoY | 成本YoY | 剪刀差"
    )
    for row in res["yearly"]:
        sc_str = (
            f"{row['scissors_pp']:+.1f}pp".rjust(7) if row["scissors_pp"] is not None else "-".rjust(7)
        )
        lines.append(
            f"{row['year']} | {_fmt_num(row['rev_yi'])} | {_fmt_pct(row['gm_pct'])} | "
            f"{_fmt_pct(row['exp_ratio_pct'], width=9)} | {_fmt_pct(row['spread_pct'], width=8)} | "
            f"{_fmt_pct(row['opm_pct'], width=10)} | {_fmt_pct(row['ar_ratio_pct'], width=7)} | "
            f"{_fmt_pct(row['prepay_ratio_pct'], width=7)} | {_fmt_pct(row['rev_yoy_pct'], width=7, signed=True)} | "
            f"{_fmt_pct(row['cogs_yoy_pct'], width=7, signed=True)} | {sc_str}"
        )

    std_s = f"{s['gm_stdev_pp']:.2f}pp" if s["gm_stdev_pp"] is not None else "N/A"
    lines.append("\n--- ① 毛利率稳态（正向要件对照） ---")
    lines.append(
        f"  有效年数: {s['gm_years']} | 中位数: {s['gm_median_pct']:.1f}% | 均值: {s['gm_mean_pct']:.1f}% | "
        f"区间: {s['gm_min_pct']:.1f}%–{s['gm_max_pct']:.1f}% (极差 {s['gm_range_pp']:.1f}pp, 标准差 {std_s}) | "
        f"近2年偏离中枢: {s['gm_recent2_dev_pp']:+.1f}pp"
    )
    lines.append(f"  初判: {s['gm_tier']}")

    ec = s["expense_check"]
    lines.append(f"\n--- ② {res['spread_label']}与费用对冲检测（反伪提价 #4） ---")
    if not ec.get("available"):
        lines.append(f"  ⏸️ 缺 {res['exp_field']} 字段降级：无法计算{res['spread_label']}")
    elif ec.get("sample_too_short"):
        lines.append(f"  ⏸️ 样本不足 4 年（最新 {res['spread_label']}={ec['latest_spread']:.1f}%），暂不做前后窗对比")
    else:
        win = ec["window_years"]
        opm_note = f", 营业利润率 {ec['delta_opm']:+.1f}pp" if ec["delta_opm"] is not None else ""
        lines.append(
            f"  前{win}年均值 → 后{win}年均值: 毛利率 {ec['early_gm']:.1f}%→{ec['late_gm']:.1f}% ({ec['delta_gm']:+.1f}pp) | "
            f"{res['spread_label']} {ec['early_spread']:.1f}%→{ec['late_spread']:.1f}% ({ec['delta_spread']:+.1f}pp{opm_note})"
        )
        if ec["offset_warning"]:
            lines.append("  ⚠️ 费用对冲预警（伪提价 #4）：毛利率提升被销售/SG&A 费用或营业利润率下滑吞噬")
        elif ec.get("spread_deterioration"):
            lines.append(
                f"  ⚠️ 毛销差恶化预警：{res['spread_label']}下降 {ec['delta_spread']:+.1f}pp（费用扩张侵蚀毛利留存）"
            )
        else:
            lines.append(f"  ✅ {res['spread_label']}同步守住/改善（无费用对冲伪提价信号）")

    lines.append("\n--- ③ 渠道压货与回款健康度（反伪提价 #3） ---")
    if s.get("prepay_breaks"):
        lines.append(
            f"  [口径断点] 预收字段在 {s['prepay_breaks']} 年跨源切换（contract_liab/adv_receipts ↔ deferred_revenue），交界年同比已跳过"
        )
    if not s["ar_alerts"] and not s["prepay_alerts"]:
        lines.append("  ✅ 无明显渠道压货信号（应收未大幅跑赢营收，合同负债/递延收入未骤降）")
    else:
        for a in s["ar_alerts"]:
            lines.append(
                f"  ⚠️ 渠道压货预警 {a['year']}：应收 YoY {a['ar_yoy']:+.1f}% vs 营收 YoY {a['rev_yoy']:+.1f}% "
                f"(差 {a['gap_pp']:+.1f}pp，应收/营收={a['ar_ratio']:.1f}%)"
            )
        for p in s["prepay_alerts"]:
            lines.append(
                f"  ⚠️ 预收蓄水池缩水 {p['year']}：同比 {p['prepay_yoy']:+.1f}%（上年预收/营收={p['prev_prepay_ratio']:.1f}%）"
            )

    lines.append("\n--- ④ 成本传导剪刀差与低谷压力年测试（反伪提价 #5） ---")
    tot_sc = s["scissors_total_years"]
    pos_sc = s["scissors_positive_years"]
    if tot_sc:
        lines.append(f"  成本传导剪刀差(营收YoY - 成本YoY > 0): {pos_sc}/{tot_sc} 年 ({pos_sc / tot_sc * 100:.0f}%)")
    else:
        lines.append("  成本传导剪刀差: 样本不足（缺连续成本同比）")
    if s["stress_years"]:
        sp_base = (
            f"，非压力年{res['spread_label']}中枢 {s['stress_base_spread_pct']:.1f}%"
            if s["stress_base_spread_pct"] is not None
            else ""
        )
        lines.append(f"  非压力年毛利率中枢 {s['stress_base_gm_pct']:.1f}%{sp_base}；压力年（营收增速最低）检验：")
        for sr in s["stress_years"]:
            sp_txt = (
                f"，{res['spread_label']}回撤 {sr['spread_drawdown_pp']:+.1f}pp"
                if sr["spread_drawdown_pp"] is not None
                else ""
            )
            tag = "⚠️ 危机承压" if sr["breached"] else "✅ 守住"
            lines.append(
                f"    {sr['year']} (营收YoY {sr['rev_yoy']:+.1f}%): 毛利率 {sr['gm']:.1f}% "
                f"(回撤 {sr['gm_drawdown_pp']:+.1f}pp{sp_txt}) → {tag}"
            )
        if s.get("stress_no_real_downturn"):
            lines.append("  [提示] 全窗营收增速均 ≥10%，以上仅为相对降速年，尚未经历真实行业衰退压测，须补查 L1 周期记录。")
    else:
        lines.append("  压力年测试: 同比样本不足 2 年，跳过")

    lines.append("\n--- ⑤ 必查 L1 原文核对单（防周期/结构误判） ---")
    lines.extend(f"  {item}" for item in res["l1_checklist"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="3R B3 提价权 10 年量化检测器（吃数据包）")
    ap.add_argument("bundle", help="数据包 bundle.json 路径")
    ap.add_argument("--json", action="store_true", help="输出结构化 JSON 结果")
    args = ap.parse_args(argv)

    bundle = load_bundle(args.bundle)
    res = analyze_bundle(bundle)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(format_report(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
