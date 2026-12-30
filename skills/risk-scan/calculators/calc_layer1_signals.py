#!/usr/bin/env python3
"""risk-scan Layer 1 高危排雷信号固化计算器（纯标准库，Python 3.10 兼容）。

把原留给模型手算的四组高危定量信号统一收口为离线纯函数（供 `run_bundle.py` [8/8] 调用）：
1. `cash_debt_check`：存贷双高（现金/总资产 & 有息负债/总资产）、短债现金覆盖与现金收益率（利息收入÷货币资金）。
2. `asset_divergence_check`：存货周转率（FY）、应收/存货与营收增速背离、资产结构虚胖扫描（商誉/净资产、其他应收/在建/预付/长期待摊占总资产）与存货陷阱三信号。
3. `profit_structure_check`：利润结构四分法（干/补/投/洗）与扣非净利占比。
4. `cash_profit_and_dividend_check`：逐年净现比（OCF÷净利）连续低位监测与透支分红校验（R066）。

口径铁律：
- 缺值（None / NaN / inf）严禁按 0 填补；无法计算一律返回 value=None、verdict="无法判断"。
- 判定档位严格使用六档中文：通过 / 关注 / 不合格 / 不适用 / 无法判断。
"""
import argparse
import json
import math
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union


_FY_YEAR_RE = re.compile(r"^(?:FY)?(\d{4})(?:FY)?$", re.IGNORECASE)


def _fy_year(period: Any) -> Optional[int]:
    """提取整年期间键的 4 位年份；非整年（如季报/非年份键）返回 None。"""
    m = _FY_YEAR_RE.match(str(period or "").strip())
    return int(m.group(1)) if m else None


def _is_adjacent_years(*periods: str) -> bool:
    """校验多个整年期间是否严格连续递增 1 年；含非整年键时放行。"""
    years = [_fy_year(p) for p in periods]
    if any(y is None for y in years):
        return True
    return all(years[i] == years[i - 1] + 1 for i in range(1, len(years)))


def _same_fy(p1: Optional[str], p2: Optional[str]) -> bool:
    """校验两期是否同属一个财年（兼容 FY2025 与 2025FY）。"""
    if p1 is None or p2 is None:
        return False
    y1, y2 = _fy_year(p1), _fy_year(p2)
    return (y1 == y2) if (y1 is not None and y2 is not None) else (p1 == p2)


def _num(x: Any) -> Optional[float]:
    """标量清洗：None / bool / NaN / inf 一律视为缺失（None），严禁填 0。"""
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return v


def _norm_series(data: Union[Dict[str, Any], Iterable[Tuple[str, Any]], None]) -> List[Tuple[str, float]]:
    """将 {period: val} 或 [(period, val)] 清洗为保留顺序的有效 (period, float) 列表。"""
    if data is None:
        return []
    pairs = data.items() if isinstance(data, dict) else data
    out: List[Tuple[str, float]] = []
    for p, v in pairs:
        n = _num(v)
        if n is not None:
            out.append((str(p), n))
    return out


def _ratio_high_bad(
    numer: Optional[float],
    denom: Optional[float],
    warn_gt: float,
    fail_gt: Optional[float] = None,
) -> Dict[str, Any]:
    """越高越危险的比率（<= warn_gt 通过；> warn_gt 关注；> fail_gt 不合格）。"""
    if numer is None or denom is None or denom <= 0:
        return {"value": None, "verdict": "无法判断"}
    v = numer / denom
    if fail_gt is not None and v > fail_gt:
        verdict = "不合格"
    elif v > warn_gt:
        verdict = "关注"
    else:
        verdict = "通过"
    return {"value": round(v, 4), "verdict": verdict}


def cash_debt_check(
    cash: Any = None,
    ibd: Any = None,
    short_debt: Any = None,
    total_assets: Any = None,
    interest_income: Any = None,
    prev_cash: Any = None,
    annualize_factor: float = 1.0,
) -> Dict[str, Any]:
    """存贷双高与现金收益率核验（M2-现金真伪）。

    - 存贷双高：cash/total_assets >= 20% 且 ibd/total_assets >= 20%。
    - 短债现金比：short_debt/cash > 1.0 → 关注（叠加存贷双高 → 不合格）。
    - 现金收益率：interest_income * annualize_factor ÷ 平均（或期末）货币资金：
      >= 0.30% 通过；0.15%–0.30% 关注；< 0.15% 不合格（季报/半年报必须传年化系数）。
    """
    c = _num(cash)
    d = _num(ibd)
    sd = _num(short_debt)
    ta = _num(total_assets)
    ii = _num(interest_income)
    pc = _num(prev_cash)
    af_raw = _num(annualize_factor)
    factor = af_raw if (af_raw is not None and af_raw > 0) else 1.0

    cash_to_assets = round(c / ta, 4) if (c is not None and ta is not None and ta > 0) else None
    ibd_to_assets = round(d / ta, 4) if (d is not None and ta is not None and ta > 0) else None
    short_debt_to_cash = round(sd / c, 4) if (sd is not None and c is not None and c > 0) else None

    dual_high: Optional[bool]
    if cash_to_assets is not None and ibd_to_assets is not None:
        dual_high = (cash_to_assets >= 0.20) and (ibd_to_assets >= 0.20)
    else:
        dual_high = None

    cash_yield_val: Optional[float] = None
    cash_yield_verdict = "无法判断"
    cash_yield_basis: Optional[str] = None
    if ii is not None and c is not None:
        if pc is not None and (c + pc) > 0:
            denom = (c + pc) / 2.0
            cash_yield_basis = "avg_cash"
        elif c > 0:
            denom = c
            cash_yield_basis = "end_cash"
        else:
            denom = 0.0
        if denom > 0:
            y = (ii * factor) / denom
            cash_yield_val = round(y, 6)
            if abs(factor - 1.0) > 1e-9:
                cash_yield_basis = f"{cash_yield_basis}_annualized"
            if y >= 0.003:
                cash_yield_verdict = "通过"
            elif y >= 0.0015:
                cash_yield_verdict = "关注"
            else:
                cash_yield_verdict = "不合格"

    signals: List[str] = []
    if dual_high:
        signals.append("存贷双高（货币资金与有息负债均≥总资产20%）")
    if short_debt_to_cash is not None and short_debt_to_cash > 1.0:
        signals.append(f"短期债务高于货币资金（短债/现金={short_debt_to_cash:.2f}）")
    if cash_yield_verdict == "不合格":
        signals.append(f"货币资金收益率过低（{cash_yield_val * 100:.2f}% < 0.15%）")
    elif cash_yield_verdict == "关注":
        signals.append(f"货币资金收益率偏低（{cash_yield_val * 100:.2f}% < 0.30%）")

    if cash_yield_verdict == "不合格" or (
        dual_high and (cash_yield_verdict == "关注" or (short_debt_to_cash is not None and short_debt_to_cash > 1.0))
    ):
        verdict = "不合格"
    elif dual_high or cash_yield_verdict == "关注" or (short_debt_to_cash is not None and short_debt_to_cash > 1.0):
        verdict = "关注"
    elif dual_high is False and cash_yield_verdict == "通过":
        verdict = "通过"
    elif dual_high is False or cash_yield_verdict == "通过":
        verdict = "通过但有保留"
    else:
        verdict = "无法判断"

    return {
        "cash_to_assets": cash_to_assets,
        "ibd_to_assets": ibd_to_assets,
        "short_debt_to_cash": short_debt_to_cash,
        "dual_high": dual_high,
        "cash_yield": {
            "value": cash_yield_val,
            "verdict": cash_yield_verdict,
            "basis": cash_yield_basis,
            "annualize_factor": round(factor, 4),
        },
        "signals": signals,
        "verdict": verdict,
    }


def _latest_yoy(series: List[Tuple[str, float]]) -> Tuple[Optional[float], Optional[str]]:
    if len(series) < 2:
        return None, None
    prev_p, prev_v = series[-2]
    cur_p, cur_v = series[-1]
    if not _is_adjacent_years(prev_p, cur_p):
        return None, cur_p
    if prev_v <= 0:
        return None, cur_p
    return (cur_v - prev_v) / prev_v, cur_p


def asset_divergence_check(
    rev_series: Union[Dict[str, Any], Iterable[Tuple[str, Any]], None] = None,
    cost_series: Union[Dict[str, Any], Iterable[Tuple[str, Any]], None] = None,
    ar_series: Union[Dict[str, Any], Iterable[Tuple[str, Any]], None] = None,
    inv_series: Union[Dict[str, Any], Iterable[Tuple[str, Any]], None] = None,
    goodwill: Any = None,
    total_equity: Any = None,
    other_recv: Any = None,
    cip: Any = None,
    prepay: Any = None,
    deferred_exp: Any = None,
    total_assets: Any = None,
    ocf_latest: Any = None,
) -> Dict[str, Any]:
    """资产结构虚胖、存货周转、应收/存货与营收背离及存货陷阱三信号（M3-资产质量）。"""
    rev_list = _norm_series(rev_series)
    cost_list = _norm_series(cost_series)
    ar_list = _norm_series(ar_series)
    inv_list = _norm_series(inv_series)

    cost_map = dict(cost_list)

    # 1. 存货周转率（FY 逐年：operating_cost / inventory）
    inv_turnover: List[Dict[str, Any]] = []
    for p, inv_v in inv_list:
        c_v = cost_map.get(p)
        if c_v is not None and c_v > 0 and inv_v > 0:
            inv_turnover.append({"period": p, "value": round(c_v / inv_v, 4)})

    # 2. 毛利率序列（用于存货陷阱信号 2）
    gm_list: List[Tuple[str, float]] = []
    for p, r_v in rev_list:
        c_v = cost_map.get(p)
        if r_v > 0 and c_v is not None:
            gm_list.append((p, (r_v - c_v) / r_v))

    # 3. 应收 / 存货与营收最新年度增速差（须严格相邻且同年对齐）
    rev_yoy, rev_p = _latest_yoy(rev_list)
    ar_yoy, ar_p = _latest_yoy(ar_list)
    inv_yoy, inv_p = _latest_yoy(inv_list)

    ar_gap = (
        round(ar_yoy - rev_yoy, 4)
        if (ar_yoy is not None and rev_yoy is not None and _same_fy(ar_p, rev_p))
        else None
    )
    if ar_gap is None:
        ar_gap_verdict = "无法判断"
    elif ar_gap > 0.30:
        ar_gap_verdict = "不合格"
    elif ar_gap > 0.15:
        ar_gap_verdict = "关注"
    else:
        ar_gap_verdict = "通过"

    inv_gap = (
        round(inv_yoy - rev_yoy, 4)
        if (inv_yoy is not None and rev_yoy is not None and _same_fy(inv_p, rev_p))
        else None
    )
    if inv_gap is None:
        inv_gap_verdict = "无法判断"
    elif inv_gap > 0.20:
        inv_gap_verdict = "不合格"
    elif inv_gap > 0.10:
        inv_gap_verdict = "关注"
    else:
        inv_gap_verdict = "通过"

    # 4. 资产负债表结构虚胖比率
    ta = _num(total_assets)
    te = _num(total_equity)
    bloat = {
        "goodwill_to_equity": _ratio_high_bad(_num(goodwill), te, warn_gt=0.30, fail_gt=0.50),
        "other_recv_to_assets": _ratio_high_bad(_num(other_recv), ta, warn_gt=0.05, fail_gt=0.10),
        "cip_to_assets": _ratio_high_bad(_num(cip), ta, warn_gt=0.15, fail_gt=0.25),
        "prepay_to_assets": _ratio_high_bad(_num(prepay), ta, warn_gt=0.05, fail_gt=0.10),
        "deferred_exp_to_assets": _ratio_high_bad(_num(deferred_exp), ta, warn_gt=0.05, fail_gt=None),
    }

    # 5. 存货陷阱三信号：① 存货周转连降 2 年(严格相邻)或低于近 5 年均值 20%；② 毛利率连升 2 年(严格相邻)或相邻单年跳升 >=10pp；③ 最新 OCF < 0
    inv_vals = [x["value"] for x in inv_turnover]
    sig_inv_down = False
    if (
        len(inv_vals) >= 3
        and _is_adjacent_years(inv_turnover[-3]["period"], inv_turnover[-2]["period"], inv_turnover[-1]["period"])
        and inv_vals[-1] < inv_vals[-2] < inv_vals[-3]
    ):
        sig_inv_down = True
    elif len(inv_vals) >= 3:
        window = inv_vals[-5:]
        avg5 = sum(window) / len(window)
        if avg5 > 0 and inv_vals[-1] < avg5 * 0.80:
            sig_inv_down = True

    gm_vals = [v for _, v in gm_list]
    sig_gm_up = False
    if (
        len(gm_vals) >= 3
        and _is_adjacent_years(gm_list[-3][0], gm_list[-2][0], gm_list[-1][0])
        and gm_vals[-1] > gm_vals[-2] > gm_vals[-3]
    ):
        sig_gm_up = True
    elif len(gm_vals) >= 2 and _is_adjacent_years(gm_list[-2][0], gm_list[-1][0]) and (gm_vals[-1] - gm_vals[-2]) >= 0.10:
        sig_gm_up = True

    ocf_v = _num(ocf_latest)
    sig_ocf_neg = (ocf_v is not None) and (ocf_v < 0.0)

    trap_hits: List[str] = []
    if sig_inv_down:
        trap_hits.append("存货周转下降")
    if sig_gm_up:
        trap_hits.append("毛利率连续上升或单年跳升≥10pp")
    if sig_ocf_neg:
        trap_hits.append("最新期经营现金流为负")

    if len(trap_hits) == 3:
        trap_verdict = "不合格"
        trap_label = "高危（三信号齐现）"
    elif len(trap_hits) == 2:
        trap_verdict = "关注"
        trap_label = "中危/关注（命中两项）"
    elif inv_turnover or gm_vals:
        trap_verdict = "通过"
        trap_label = "正常"
    else:
        trap_verdict = "无法判断"
        trap_label = "无法判断"

    ar_gap_obj: Dict[str, Any] = {"value": ar_gap, "verdict": ar_gap_verdict}
    if ar_gap is not None and ar_p is not None:
        ar_gap_obj["period"] = ar_p
    inv_gap_obj: Dict[str, Any] = {"value": inv_gap, "verdict": inv_gap_verdict}
    if inv_gap is not None and inv_p is not None:
        inv_gap_obj["period"] = inv_p

    return {
        "inventory_turnover": inv_turnover,
        "ar_rev_growth_gap": ar_gap_obj,
        "inv_rev_growth_gap": inv_gap_obj,
        "bloat": bloat,
        "inventory_trap": {
            "hits": trap_hits,
            "count": len(trap_hits),
            "label": trap_label,
            "verdict": trap_verdict,
        },
    }


def profit_structure_check(
    core_profit: Any = None,
    total_profit: Any = None,
    other_income: Any = None,
    investment_income: Any = None,
    fair_value_change: Any = None,
    asset_impairment: Any = None,
    credit_impairment: Any = None,
    deduct_profit: Any = None,
    parent_net_profit: Any = None,
) -> Dict[str, Any]:
    """利润结构四分法（干/补/投/洗）与扣非净利占比（M1-利润质量）。"""
    cp = _num(core_profit)
    tp = _num(total_profit)
    oi = _num(other_income)
    ii = _num(investment_income)
    fv = _num(fair_value_change)
    ai = _num(asset_impairment)
    ci = _num(credit_impairment)
    dp = _num(deduct_profit)
    pnp = _num(parent_net_profit)

    core_share = other_share = invest_fv_share = impair_share = None
    if tp is not None and tp > 0:
        if cp is not None:
            core_share = round(cp / tp, 4)
        if oi is not None:
            other_share = round(oi / tp, 4)
        if ii is not None or fv is not None:
            invest_fv_share = round(((ii or 0.0) + (fv or 0.0)) / tp, 4)
        if ai is not None or ci is not None:
            impair_share = round((abs(ai or 0.0) + abs(ci or 0.0)) / tp, 4)

    # 优先级：高危减值大洗澡（「洗出来的」）/ 投资依赖（「投出来的」）/ 补贴依赖（「补出来的」）必须先于「干出来的」
    if tp is None or tp <= 0:
        quadrant = "无法判断"
        quad_verdict = "无法判断"
    elif impair_share is not None and impair_share > 0.20:
        quadrant = "洗出来的（减值>20%利润总额）"
        quad_verdict = "不合格"
    elif invest_fv_share is not None and invest_fv_share > 0.40:
        quadrant = "投出来的（投资+公允变动>40%）"
        quad_verdict = "关注"
    elif other_share is not None and other_share > 0.20 and (core_share is None or core_share < 0.60):
        quadrant = "补出来的（其他收益>20%且核心<60%）"
        quad_verdict = "关注"
    elif core_share is not None and core_share >= 0.80:
        quadrant = "干出来的（核心利润≥80%）"
        quad_verdict = "通过"
    elif core_share is not None:
        quadrant = "混合结构"
        quad_verdict = "通过" if core_share >= 0.60 else "关注"
    else:
        quadrant = "无法判断"
        quad_verdict = "无法判断"

    if dp is not None and pnp is not None and pnp > 0:
        dr = round(dp / pnp, 4)
        if dr >= 0.70:
            dr_verdict = "通过"
        elif dr >= 0.50:
            dr_verdict = "关注"
        else:
            dr_verdict = "不合格"
    else:
        dr = None
        dr_verdict = "无法判断"

    return {
        "core_share": core_share,
        "other_share": other_share,
        "invest_fv_share": invest_fv_share,
        "impairment_share": impair_share,
        "quadrant": quadrant,
        "verdict": quad_verdict,
        "deduct_ratio": {"value": dr, "verdict": dr_verdict},
    }


def cash_profit_and_dividend_check(
    ocf_series: Union[Dict[str, Any], Iterable[Tuple[str, Any]], None] = None,
    np_series: Union[Dict[str, Any], Iterable[Tuple[str, Any]], None] = None,
    capex_series: Union[Dict[str, Any], Iterable[Tuple[str, Any]], None] = None,
    div_series: Union[Dict[str, Any], Iterable[Tuple[str, Any]], None] = None,
) -> Dict[str, Any]:
    """逐年净现比（OCF÷净利）与透支分红核验（M4-现金与分配 / R066）。"""
    ocf_list = _norm_series(ocf_series)
    np_map = dict(_norm_series(np_series))
    capex_map = dict(_norm_series(capex_series))
    div_map = dict(_norm_series(div_series))

    ocf_to_np_rows: List[Dict[str, Any]] = []
    for p, ocf_v in ocf_list:
        np_v = np_map.get(p)
        if np_v is None or np_v <= 0:
            ocf_to_np_rows.append({"period": p, "value": None})
        else:
            ocf_to_np_rows.append({"period": p, "value": round(ocf_v / np_v, 4)})

    # 最近连续净现比 < 0.8 期数（严格校验相邻年度）
    low_streak = 0
    next_period: Optional[str] = None
    for r in reversed(ocf_to_np_rows):
        if r["value"] is not None and r["value"] < 0.8:
            if next_period is not None and not _is_adjacent_years(r["period"], next_period):
                break
            low_streak += 1
            next_period = r["period"]
        else:
            break

    if not ocf_to_np_rows or all(r["value"] is None for r in ocf_to_np_rows):
        ocf_np_verdict = "无法判断"
    elif low_streak >= 3:
        ocf_np_verdict = "不合格"
    elif low_streak >= 2:
        ocf_np_verdict = "关注"
    else:
        latest_val = next((r["value"] for r in reversed(ocf_to_np_rows) if r["value"] is not None), None)
        ocf_np_verdict = "通过" if (latest_val is not None and latest_val >= 0.8) else "关注"

    # 最新期分红与透支分红核验（缺失 net_profit 时不得强判透支不合格）
    payout_ratio: Optional[float] = None
    div_fcf_cov: Optional[float] = None
    div_verdict = "无法判断"
    overdraft = False
    latest_period = ocf_list[-1][0] if ocf_list else None
    if latest_period is not None:
        ocf_v = ocf_list[-1][1]
        np_v = np_map.get(latest_period)
        capex_v = capex_map.get(latest_period)
        div_v = div_map.get(latest_period)
        if div_v is not None:
            div_abs = abs(div_v)
            if div_abs == 0.0:
                payout_ratio = 0.0
                div_verdict = "不适用"
            else:
                if np_v is not None and np_v > 0:
                    payout_ratio = round(div_abs / np_v, 4)
                if capex_v is not None:
                    fcf_v = ocf_v - abs(capex_v)
                    div_fcf_cov = round(fcf_v / div_abs, 4)
                ocf_np_latest = (ocf_v / np_v) if (np_v is not None and np_v > 0) else None
                if (
                    (ocf_v < 0 and np_v is not None and np_v <= 0)
                    or (ocf_v < 0 and payout_ratio is not None and payout_ratio > 0.50)
                    or (payout_ratio is not None and payout_ratio > 1.0 and ocf_np_latest is not None and ocf_np_latest < 0.30)
                ):
                    overdraft = True
                    div_verdict = "不合格"
                elif (
                    (div_fcf_cov is not None and div_fcf_cov < 1.0 and payout_ratio is not None and payout_ratio > 0.50)
                    or (ocf_v < 0 and np_v is None and div_fcf_cov is not None and div_fcf_cov < 1.0)
                ):
                    div_verdict = "关注"
                elif payout_ratio is not None or div_fcf_cov is not None:
                    div_verdict = "通过"

    return {
        "ocf_to_net_profit": ocf_to_np_rows,
        "low_ocf_np_streak": low_streak,
        "ocf_np_verdict": ocf_np_verdict,
        "dividend": {
            "period": latest_period,
            "payout_ratio": payout_ratio,
            "fcf_coverage": div_fcf_cov,
            "overdraft": overdraft,
            "verdict": div_verdict,
        },
    }


_FIN_INSURER_ZH_RE = re.compile(
    r"银行|銀行|保险|保險|医保|醫保|医疗保险|醫療保險|证券|證券|金融|信托|信託|期货|期貨|人寿|人壽|财险|產險|产险|金控"
)
_FIN_INSURER_EN_RE = re.compile(
    r"\b(?:bank|banks|banking|bancorp|insurance|assurance|insurer|reinsurance|securities|brokerage|"
    r"financial|financials|exchange|trust|life|managed\s+health\s+care|health\s+care\s+plans?|"
    r"consumer\s+finance|capital\s+markets|mortgage\s+reits?|thrifts)\b",
    re.IGNORECASE,
)


def value_trap_guards_check(
    *,
    goodwill: Any = None,
    intangibles: Any = None,
    total_equity: Any = None,
    cash: Any = None,
    ibd: Any = None,
    fcf_series: Union[Dict[str, Any], Iterable[Tuple[str, Any]], None] = None,
    rev_series: Union[Dict[str, Any], Iterable[Tuple[str, Any]], None] = None,
    fixed_assets: Any = None,
    median_fcf_roic: Any = None,
    industry: str = "",
    sector: str = "",
    sub_industry: str = "",
    company: str = "",
) -> Dict[str, Any]:
    """V2.6.2 三项高胜率价值陷阱防线（商誉偿付期 / 重资产FCF锯齿 / 类金融医保险企门）。"""
    gw_v = _num(goodwill)
    intang_v = _num(intangibles)
    eq_v = _num(total_equity)
    cash_v = _num(cash)
    ibd_v = _num(ibd)
    fa_v = _num(fixed_assets)
    roic_v = _num(median_fcf_roic)

    fcf_list = _norm_series(fcf_series)
    rev_list = _norm_series(rev_series)
    rev_map = dict(rev_list)
    fcf_vals = [v for _, v in fcf_list]
    med_fcf: Optional[float] = None
    if fcf_vals:
        s_vals = sorted(fcf_vals)
        n = len(s_vals)
        med_fcf = s_vals[n // 2] if n % 2 == 1 else (s_vals[n // 2 - 1] + s_vals[n // 2]) / 2.0

    net_debt: Optional[float] = None
    if ibd_v is not None and cash_v is not None:
        net_debt = max(0.0, ibd_v - cash_v)
    elif ibd_v is not None:
        net_debt = max(0.0, ibd_v)

    # 1) 回购缩表免疫的商誉偿付期门（优先看 (商誉+无形)/中位FCF）
    gw_total: Optional[float] = None
    if gw_v is not None or intang_v is not None:
        gw_total = max(0.0, gw_v or 0.0) + max(0.0, intang_v or 0.0)
    gw_to_eq = round(gw_total / eq_v, 4) if (gw_total is not None and eq_v is not None and eq_v > 0) else None
    gw_payback: Optional[float] = None
    nd_gw_payback: Optional[float] = None
    buyback_exempt = False
    if gw_total is None:
        gw_verdict = "无法判断"
    elif gw_total == 0.0:
        gw_payback = 0.0
        gw_verdict = "通过"
    elif med_fcf is None:
        gw_verdict = "无法判断"
    elif med_fcf <= 0.0:
        gw_payback = None
        gw_verdict = "不合格"
    else:
        gw_payback = round(gw_total / med_fcf, 3)
        nd_eff = net_debt if net_debt is not None else 0.0
        nd_gw_payback = round((gw_total + nd_eff) / med_fcf, 3)
        rev_5y_ok = True
        if len(rev_list) >= 6 and rev_list[-6][1] > 0:
            rev_5y_ok = rev_list[-1][1] > rev_list[-6][1]
        is_high_roic = roic_v is not None and roic_v >= 0.22
        is_net_cash = net_debt is not None and net_debt <= 0.0
        if gw_payback > 8.5 and (not is_high_roic or not is_net_cash):
            gw_verdict = "不合格"
        elif gw_to_eq is not None and gw_to_eq > 0.80:
            if is_net_cash and is_high_roic and gw_payback <= 8.5 and rev_5y_ok:
                buyback_exempt = True
                gw_verdict = "通过"
            elif (not rev_5y_ok) or (nd_gw_payback > 6.5 and not is_high_roic):
                gw_verdict = "不合格"
            else:
                gw_verdict = "关注"
        elif gw_payback > 6.0:
            gw_verdict = "关注"
        else:
            gw_verdict = "通过"

    # 2) 重资产 FCF 利润率锯齿门（固定资产/营收 >= 30% 且峰谷比 > 2.3x + 单年跌破峰值 58%）
    latest_rev = rev_list[-1][1] if rev_list else None
    fa_to_rev = round(fa_v / latest_rev, 4) if (fa_v is not None and latest_rev is not None and latest_rev > 0) else None
    fcf_margins = [v / rev_map[p] for p, v in fcf_list if p in rev_map and rev_map[p] > 0]
    saw_ratio: Optional[float] = None
    saw_drop = False
    if fa_to_rev is None:
        saw_verdict = "无法判断"
    elif fa_to_rev < 0.30:
        saw_verdict = "不适用"
    elif len(fcf_margins) < 6:
        saw_verdict = "无法判断"
    else:
        pos_fms = [x for x in fcf_margins if x > 0.0]
        if len(pos_fms) >= 5 and min(pos_fms) > 0:
            saw_ratio = round(max(pos_fms) / min(pos_fms), 3)
            if saw_ratio > 2.3:
                for i in range(1, len(fcf_margins)):
                    pk = max(fcf_margins[:i])
                    if pk > 0.05 and fcf_margins[i] < 0.58 * pk:
                        saw_drop = True
                        break
        if saw_drop:
            saw_verdict = "不合格"
        elif saw_ratio is not None and saw_ratio > 2.3:
            saw_verdict = "关注"
        else:
            saw_verdict = "通过"

    # 3) 类金融 / 医保险企科目与行业门
    matched_token = ""
    for txt in (industry, sector, sub_industry, company):
        if not txt:
            continue
        m_zh = _FIN_INSURER_ZH_RE.search(txt)
        if m_zh:
            matched_token = m_zh.group(0)
            break
        m_en = _FIN_INSURER_EN_RE.search(txt)
        if m_en:
            matched_token = m_en.group(0)
            break
    is_fin = bool(matched_token)

    return {
        "goodwill_fcf_payback": {
            "goodwill_plus_intangibles": round(gw_total, 4) if gw_total is not None else None,
            "goodwill_missing": gw_v is None,
            "intangibles_included": bool(intang_v is not None and intang_v > 0),
            "goodwill_to_equity": gw_to_eq,
            "payback_years": gw_payback,
            "net_debt_goodwill_payback_years": nd_gw_payback,
            "buyback_equity_shrink_exempt": buyback_exempt,
            "verdict": gw_verdict,
        },
        "heavy_asset_fcf_sawtooth": {
            "fixed_assets_to_rev": fa_to_rev,
            "peak_to_trough_ratio": saw_ratio,
            "sharp_drop_hit": saw_drop,
            "verdict": saw_verdict,
        },
        "financial_insurer_gate": {
            "is_financial_or_insurer": is_fin,
            "matched_keyword": matched_token or None,
            "verdict": "关注" if is_fin else "通过",
        },
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="risk-scan Layer 1 高危排雷信号固化计算器（纯标准库，Python 3.10 兼容；推荐通过 run_bundle.py 统一调用）"
    )
    ap.add_argument("--cash", type=float, default=None, help="货币资金")
    ap.add_argument("--ibd", type=float, default=None, help="有息负债")
    ap.add_argument("--short-debt", type=float, default=None, help="短期债务")
    ap.add_argument("--total-assets", type=float, default=None, help="总资产")
    ap.add_argument("--interest-income", type=float, default=None, help="利息收入")
    args = ap.parse_args(argv)
    res = cash_debt_check(
        cash=args.cash,
        ibd=args.ibd,
        short_debt=args.short_debt,
        total_assets=args.total_assets,
        interest_income=args.interest_income,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
