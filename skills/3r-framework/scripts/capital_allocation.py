#!/usr/bin/env python3
"""3R P1 十年《商界局外人》五方向资本配置与含商誉并购 ROIC 计算器（纯标准库，Python 3.10+ 兼容）。

独立运行或供 `compile_ring.py` 调用，输出 10 年 FY 资本配置台账：
  ① 有机再投资（OCF / CapEx / FCF / 研发）
  ② 并购与剥离（非 CapEx 投资流代理 / 直接并购现金流 / 商誉跃升 / 重大并购前后含商誉 ROIC）
  ③ 现金分红（累计分红 / 占 FCF%）
  ④ 回购与择时（累计回购 / 期末总股本与加权股本核验 / SBC 占比与扣 SBC 净回购 / PE 加权择时）
  ⑤ 债务与外部融资纪律（有息负债演进 / 净债务 / 净发债或净外部融资代理 / 资金来源判定）

用法（路径相对本 skill 目录）：
    python3 scripts/capital_allocation.py <bundle.json> [--manifest <manifest.json>] [--json]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import _common  # noqa: E402

_STATUTORY_TAX_BY_MARKET: dict[str, float] = {
    "us": 0.21,
    "cn": 0.25,
    "hk": 0.165,
}


def _supp_to_yi(raw_val: Any, unit_str: Optional[str]) -> Optional[float]:
    """Convert supplemental numeric value to 亿 based on its declared unit string."""
    if raw_val is None or isinstance(raw_val, bool):
        return None
    try:
        v = float(raw_val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    u = str(unit_str or "").strip().lower()
    if u.endswith("_mn"):
        return v / 100.0
    if u.endswith("_k"):
        return v / 1e5
    return v / _common.YI


def compute_buyback_pe_timing(
    bundle: dict[str, Any],
    bb_by_year: dict[int, float],
) -> tuple[Optional[float], str]:
    """Compute value-weighted PE-TTM percentile across positive buyback years (Thorndike timing)."""
    positive_years = {y: abs(v) for y, v in bb_by_year.items() if isinstance(v, (int, float)) and abs(v) > 0}
    if not positive_years:
        return None, "无显著回购"
    monthly: dict[str, float] = {}
    try:
        pe_items = _common.market_series(bundle, "pe_ttm")
    except ValueError:
        return None, "市盈率（PE）序列单位不合规，暂不判择时"
    for d, v in pe_items:
        if isinstance(v, (int, float)) and math.isfinite(float(v)) and float(v) > 0:
            monthly[str(d)[:7]] = float(v)
    seq_pes = list(monthly.values())
    if len(seq_pes) < 20:
        return None, f"市盈率（PE）月度样本不足（{len(seq_pes)}<20 个月），暂不判择时"
    weighted_pairs: list[tuple[float, float]] = []
    for yr, amt in positive_years.items():
        yr_pes = [pv for ym, pv in monthly.items() if ym.startswith(f"{yr}-")]
        if not yr_pes:
            continue
        med_pe = statistics.median(yr_pes)
        pct = sum(1 for p in seq_pes if p <= med_pe) / len(seq_pes) * 100.0
        weighted_pairs.append((amt, pct))
    if not weighted_pairs:
        return None, "回购年份超出 10 年市盈率（PE）序列窗口，暂不判择时"
    total_amt = sum(a for a, _ in weighted_pairs)
    w_pct = round(sum(a * p for a, p in weighted_pairs) / total_amt, 1)
    if w_pct < 30.0:
        verdict = f"✅ 低位理性回购（金额加权 {w_pct:.1f}% 分位 <30%）"
    elif w_pct <= 70.0:
        verdict = f"⚠️ 中性择时（金额加权 {w_pct:.1f}% 分位，30–70%）"
    else:
        verdict = f"❌ 高位接盘隐患（金额加权 {w_pct:.1f}% 分位 >70%）"
    return w_pct, verdict


def _resolve_year_debt(
    y: int,
    ibd_m: dict[int, float],
    td_m: dict[int, float],
    std_m: dict[int, float],
    ltd_m: dict[int, float],
    bond_m: dict[int, float],
    ncd1y_m: dict[int, float],
) -> Optional[float]:
    """Resolve interest-bearing debt strictly in priority order without turning all-missing into 0."""
    if y in ibd_m:
        return float(ibd_m[y])
    if y in td_m:
        return float(td_m[y])
    parts = [m[y] for m in (std_m, ltd_m, bond_m, ncd1y_m) if y in m]
    if parts:
        return float(sum(parts))
    return None


def _is_debt_or_ext_backed(
    gap_yi: float,
    *,
    net_ext_sum: Optional[float],
    net_debt_issued_sum: Optional[float],
    debt_delta_yi: Optional[float],
) -> bool:
    """Return True only when debt/external financing materially backed the funding gap."""
    sig = max(0.5, 0.10 * max(0.0, gap_yi))
    if debt_delta_yi is not None and debt_delta_yi > sig:
        return True
    if net_ext_sum is not None and net_ext_sum > sig:
        return True
    if net_debt_issued_sum is not None and net_debt_issued_sum > sig:
        no_debt_drop_conflict = debt_delta_yi is None or debt_delta_yi >= -sig
        no_ext_outflow_conflict = net_ext_sum is None or net_ext_sum >= -sig
        if no_debt_drop_conflict and no_ext_outflow_conflict:
            return True
    return False


def compute_capital_allocation_ledger(
    bundle: dict[str, Any],
    xbrl_supplemental: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Compile 10-year 5-lever The Outsiders capital allocation ledger + M&A ROIC tracking."""
    yi = _common.YI
    meta = bundle.get("meta") or {}
    mkt = _common.normalize_market(meta.get("market"))
    statutory_tax = _STATUTORY_TAX_BY_MARKET.get(mkt, 0.25)

    ocf_m = _common.fy(bundle, "operating_cash_flow")
    cap_m = _common.fy(bundle, "capital_expenditure")
    cfi_m = _common.fy(bundle, "investing_cash_flow")
    rd_m = _common.fy(bundle, "rd_expense")
    div_m = _common.fy(bundle, "dividends_paid")
    bb_m = _common.fy(bundle, "buyback_paid")
    sh_m = _common.fy(bundle, "total_shares")
    wsh_m = _common.fy(bundle, "weighted_avg_shares")
    gw_m = _common.fy(bundle, "goodwill")
    ta_m = _common.fy(bundle, "total_assets")
    total_eq_m = _common.fy(bundle, "total_equity")
    parent_eq_m = _common.fy(bundle, "parent_equity")
    eq_m = parent_eq_m or total_eq_m
    ibd_m = _common.fy(bundle, "interest_bearing_debt")
    td_m = _common.fy(bundle, "total_debt")
    std_m = _common.fy(bundle, "short_term_debt")
    ltd_m = _common.fy(bundle, "long_term_debt")
    bond_m = _common.fy(bundle, "bond_payable")
    ncd1y_m = _common.fy(bundle, "non_current_liabilities_due_1y")
    cash_m = _common.fy(bundle, "cash_and_equivalents")
    cff_m = _common.fy(bundle, "financing_cash_flow")
    op_m = _common.fy(bundle, "operating_profit")
    tp_m = _common.fy(bundle, "total_profit")
    itax_m = _common.fy(bundle, "income_tax")

    years = sorted(
        set(ocf_m) | set(cap_m) | set(div_m) | set(bb_m) | set(gw_m) | set(sh_m) | set(wsh_m),
        reverse=True,
    )[:10]
    if not years:
        return {"years": [], "per_year": {}, "totals": {}}

    xbrl_sup = xbrl_supplemental if isinstance(xbrl_supplemental, dict) else {}
    yrs_asc = sorted(years)
    roic_tax_fallback_years: list[int] = []
    per_year: dict[str, dict[str, Optional[float]]] = {}

    for y in years:
        ocf = ocf_m.get(y)
        cap = abs(cap_m[y]) if y in cap_m else None
        cfi = cfi_m.get(y)
        fcf = (ocf - cap) if (ocf is not None and cap is not None) else None
        # Investing cash flow is negative for outflows; adding back abs(CapEx) isolates net M&A/investment flows
        non_capex_cfi = (cfi + cap) if (cfi is not None and cap is not None) else None
        debt = _resolve_year_debt(y, ibd_m, td_m, std_m, ltd_m, bond_m, ncd1y_m)
        cash = cash_m.get(y)
        div_val = abs(div_m[y]) if y in div_m else None
        bb_val = abs(bb_m[y]) if y in bb_m else None
        cff_val = cff_m.get(y)

        # CFF = NetDebtIssued + NetEquityIssued + OtherCFF - Dividends - Buybacks
        # => CFF + Dividends + Buybacks isolates net external financing (debt/equity issuance net of repayments)
        net_ext_fin = (
            (cff_val + (div_val or 0.0) + (bb_val or 0.0))
            if cff_val is not None
            else None
        )

        rec = xbrl_sup.get(f"FY{y}") or xbrl_sup.get(str(y))
        supp_unit = rec.get("unit") if isinstance(rec, dict) else None
        sbc_yi = _supp_to_yi(rec.get("sbc_expense"), supp_unit) if isinstance(rec, dict) else None
        if sbc_yi is not None:
            sbc_yi = round(abs(sbc_yi), 2)
        acq_yi = _supp_to_yi(rec.get("acquisitions_paid"), supp_unit) if isinstance(rec, dict) else None
        if acq_yi is not None:
            acq_yi = round(abs(acq_yi), 2)
        debt_issued_yi = _supp_to_yi(rec.get("debt_issued"), supp_unit) if isinstance(rec, dict) else None
        if debt_issued_yi is not None:
            debt_issued_yi = round(abs(debt_issued_yi), 2)
        debt_repaid_yi = _supp_to_yi(rec.get("debt_repaid"), supp_unit) if isinstance(rec, dict) else None
        if debt_repaid_yi is not None:
            debt_repaid_yi = round(abs(debt_repaid_yi), 2)
        net_debt_issued_yi = _supp_to_yi(rec.get("net_debt_issued"), supp_unit) if isinstance(rec, dict) else None
        if net_debt_issued_yi is not None:
            net_debt_issued_yi = round(net_debt_issued_yi, 2)
        elif debt_issued_yi is not None or debt_repaid_yi is not None:
            net_debt_issued_yi = round((debt_issued_yi or 0.0) - (debt_repaid_yi or 0.0), 2)

        # All-capital ending ROIC (incl. goodwill): NOPAT / (TotalEquity + TotalDebt - Cash)
        op = op_m.get(y)
        eq_all = total_eq_m[y] if y in total_eq_m else parent_eq_m.get(y)
        roic_pct: Optional[float] = None
        if op is not None and eq_all is not None and debt is not None and cash is not None:
            tp = tp_m.get(y)
            itax = itax_m.get(y)
            if tp is not None and tp > 0 and itax is not None:
                eff_tax = min(max(float(itax) / float(tp), 0.0), 0.50)
            else:
                eff_tax = statutory_tax
                roic_tax_fallback_years.append(y)
            nopat = float(op) * (1.0 - eff_tax)
            ending_ic = float(eq_all) + float(debt) - float(cash)
            if ending_ic > 0:
                roic_pct = round(nopat / ending_ic * 100.0, 1)

        per_year[str(y)] = {
            "ocf_yi": round(ocf / yi, 2) if ocf is not None else None,
            "capex_yi": round(cap / yi, 2) if cap is not None else None,
            "fcf_yi": round(fcf / yi, 2) if fcf is not None else None,
            "non_capex_cfi_yi": round(non_capex_cfi / yi, 2) if non_capex_cfi is not None else None,
            "acquisitions_paid_yi": acq_yi,
            "goodwill_yi": round(abs(gw_m[y]) / yi, 2) if y in gw_m else None,
            "dividends_yi": round(div_val / yi, 2) if div_val is not None else None,
            "buyback_yi": round(bb_val / yi, 2) if bb_val is not None else None,
            "sbc_yi": sbc_yi,
            "shares_yi": round(sh_m[y] / yi, 3) if y in sh_m else None,
            "weighted_shares_yi": round(wsh_m[y] / yi, 3) if y in wsh_m else None,
            "total_debt_yi": round(debt / yi, 2) if debt is not None else None,
            "net_debt_yi": round((debt - cash) / yi, 2) if (debt is not None and cash is not None) else None,
            "cff_yi": round(cff_val / yi, 2) if cff_val is not None else None,
            "net_external_financing_yi": round(net_ext_fin / yi, 2) if net_ext_fin is not None else None,
            "debt_issued_yi": debt_issued_yi,
            "debt_repaid_yi": debt_repaid_yi,
            "net_debt_issued_yi": net_debt_issued_yi,
            "rd_yi": round(abs(rd_m[y]) / yi, 2) if y in rd_m else None,
            "roic_incl_gw_pct": roic_pct,
        }

    def _sum_col(key: str) -> Optional[float]:
        vals = [per_year[str(y)][key] for y in years if per_year[str(y)][key] is not None]
        return round(sum(vals), 2) if vals else None

    ocf_sum = _sum_col("ocf_yi")
    cap_sum = _sum_col("capex_yi")
    fcf_sum = _sum_col("fcf_yi")
    rd_sum = _sum_col("rd_yi")
    non_cap_sum = _sum_col("non_capex_cfi_yi")
    acq_sum = _sum_col("acquisitions_paid_yi")
    div_sum = _sum_col("dividends_yi")
    bb_sum = _sum_col("buyback_yi")
    sbc_sum = _sum_col("sbc_yi")
    net_ext_sum = _sum_col("net_external_financing_yi")
    debt_issued_sum = _sum_col("debt_issued_yi")
    debt_repaid_sum = _sum_col("debt_repaid_yi")
    net_debt_issued_sum = _sum_col("net_debt_issued_yi")

    # SBC matched-year ratios (avoid diluting SBC% when early years lack SBC disclosures)
    sbc_years = [y for y in yrs_asc if per_year[str(y)]["sbc_yi"] is not None]
    sbc_years_count = len(sbc_years)
    sbc_ocf_matched = [(per_year[str(y)]["sbc_yi"], per_year[str(y)]["ocf_yi"]) for y in sbc_years if per_year[str(y)]["ocf_yi"] is not None]
    sbc_fcf_matched = [(per_year[str(y)]["sbc_yi"], per_year[str(y)]["fcf_yi"]) for y in sbc_years if per_year[str(y)]["fcf_yi"] is not None]
    sbc_bb_matched = [(per_year[str(y)]["sbc_yi"], per_year[str(y)]["buyback_yi"]) for y in sbc_years if per_year[str(y)]["buyback_yi"] is not None]

    sbc_to_ocf_pct = (
        round(sum(s for s, _ in sbc_ocf_matched) / sum(o for _, o in sbc_ocf_matched) * 100.0, 1)
        if sbc_ocf_matched and sum(o for _, o in sbc_ocf_matched) > 0
        else None
    )
    sbc_to_fcf_pct = (
        round(sum(s for s, _ in sbc_fcf_matched) / sum(f for _, f in sbc_fcf_matched) * 100.0, 1)
        if sbc_fcf_matched and sum(f for _, f in sbc_fcf_matched) > 0
        else None
    )
    sbc_to_buyback_pct = (
        round(sum(s for s, _ in sbc_bb_matched) / sum(b for _, b in sbc_bb_matched) * 100.0, 1)
        if sbc_bb_matched and sum(b for _, b in sbc_bb_matched) > 0
        else None
    )
    net_buyback_after_sbc_yi = (
        round(sum(b for _, b in sbc_bb_matched) - sum(s for s, _ in sbc_bb_matched), 2)
        if sbc_bb_matched
        else None
    )

    gw_pairs = [(y, per_year[str(y)]["goodwill_yi"]) for y in yrs_asc if per_year[str(y)]["goodwill_yi"] is not None]
    max_gw_jump: Optional[dict[str, Any]] = None
    for idx in range(1, len(gw_pairs)):
        y_cur, g_cur = gw_pairs[idx]
        _, g_prev = gw_pairs[idx - 1]
        delta = round(g_cur - g_prev, 2)
        if max_gw_jump is None or delta > max_gw_jump["delta_yi"]:
            max_gw_jump = {"year": y_cur, "delta_yi": delta}

    def _detect_split_warn(pairs: list[tuple[int, float]]) -> Optional[str]:
        for idx in range(1, len(pairs)):
            y_prev, v_prev = pairs[idx - 1]
            y_cur, v_cur = pairs[idx]
            if v_prev and v_prev > 0 and v_cur is not None:
                ratio = v_cur / v_prev
                if ratio > 2.0 or ratio < 0.5:
                    return (
                        f"疑似未复权拆股/合股跳变（{y_prev}→{y_cur}: "
                        f"{v_prev:.2f}→{v_cur:.2f}亿，{ratio:.2f}x），股本净变动不可直用"
                    )
        return None

    sh_pairs = [(y, per_year[str(y)]["shares_yi"]) for y in yrs_asc if per_year[str(y)]["shares_yi"] is not None]
    shares_span = f"{sh_pairs[0][0]}–{sh_pairs[-1][0]}" if len(sh_pairs) >= 2 else (str(sh_pairs[0][0]) if sh_pairs else None)
    sh_chg_pct = round((sh_pairs[-1][1] - sh_pairs[0][1]) / sh_pairs[0][1] * 100.0, 1) if (len(sh_pairs) >= 2 and sh_pairs[0][1]) else None
    sh_split_warn = _detect_split_warn(sh_pairs)

    wsh_pairs = [(y, per_year[str(y)]["weighted_shares_yi"]) for y in yrs_asc if per_year[str(y)]["weighted_shares_yi"] is not None]
    wsh_span = f"{wsh_pairs[0][0]}–{wsh_pairs[-1][0]}" if len(wsh_pairs) >= 2 else (str(wsh_pairs[0][0]) if wsh_pairs else None)
    wsh_chg_pct = round((wsh_pairs[-1][1] - wsh_pairs[0][1]) / wsh_pairs[0][1] * 100.0, 1) if (len(wsh_pairs) >= 2 and wsh_pairs[0][1]) else None
    wsh_split_warn = _detect_split_warn(wsh_pairs)

    w_pe_pct, timing_verdict = compute_buyback_pe_timing(bundle, bb_m)

    debt_pairs = [(y, per_year[str(y)]["total_debt_yi"]) for y in yrs_asc if per_year[str(y)]["total_debt_yi"] is not None]
    debt_span = f"{debt_pairs[0][0]}–{debt_pairs[-1][0]}" if len(debt_pairs) >= 2 else (str(debt_pairs[0][0]) if debt_pairs else None)
    debt_delta_yi = round(debt_pairs[-1][1] - debt_pairs[0][1], 2) if len(debt_pairs) >= 2 else None

    latest_y = years[0]
    latest_gw = per_year[str(latest_y)]["goodwill_yi"]
    latest_ta = (ta_m[latest_y] / yi) if latest_y in ta_m else None
    latest_eq = (eq_m[latest_y] / yi) if latest_y in eq_m else None
    latest_nd = per_year[str(latest_y)]["net_debt_yi"]
    latest_ocf = per_year[str(latest_y)]["ocf_yi"]
    inflow_years = [y for y in yrs_asc if (per_year[str(y)]["cff_yi"] or 0.0) > 0.1]

    # Funding bridge: did FCF cover dividends + buybacks, or did debt/external financing fund M&A / buybacks?
    ret_sum = (
        round((div_sum or 0.0) + (bb_sum or 0.0), 2)
        if (div_sum is not None or bb_sum is not None)
        else None
    )
    ret_to_fcf_pct = round(ret_sum / fcf_sum * 100.0, 1) if (ret_sum is not None and fcf_sum and fcf_sum > 0) else None
    fcf_after_return = round(fcf_sum - ret_sum, 2) if (fcf_sum is not None and ret_sum is not None) else None
    if fcf_sum is not None and ret_sum is not None and non_cap_sum is not None:
        fcf_after_return_and_ma: Optional[float] = round(fcf_sum - ret_sum + non_cap_sum, 2)
    elif fcf_sum is not None and ret_sum is not None and acq_sum is not None:
        fcf_after_return_and_ma = round(fcf_sum - ret_sum - acq_sum, 2)
    else:
        fcf_after_return_and_ma = None
    fcf_after_return_and_direct_ma = (
        round(fcf_sum - ret_sum - acq_sum, 2)
        if (fcf_sum is not None and ret_sum is not None and acq_sum is not None)
        else None
    )

    if fcf_sum is None or fcf_sum <= 0:
        funding_verdict = "⚠️ 累计自由现金流非正或缺失，股东回报高度依赖外部融资或存量现金"
    elif fcf_after_return is not None and fcf_after_return < -0.5:
        if _is_debt_or_ext_backed(
            abs(fcf_after_return),
            net_ext_sum=net_ext_sum,
            net_debt_issued_sum=net_debt_issued_sum,
            debt_delta_yi=debt_delta_yi,
        ):
            funding_verdict = "❌ 分红与回购合计超累计自由现金流，存在净举债/外部融资支撑回报隐患"
        else:
            funding_verdict = "⚠️ 分红与回购合计略超累计自由现金流，缺口主要动用账面留存现金或投资回笼"
    elif (
        fcf_after_return_and_ma is not None
        and fcf_after_return_and_ma < -0.5
        and _is_debt_or_ext_backed(
            abs(fcf_after_return_and_ma),
            net_ext_sum=net_ext_sum,
            net_debt_issued_sum=net_debt_issued_sum,
            debt_delta_yi=debt_delta_yi,
        )
    ):
        funding_verdict = "⚠️ 内生自由现金流全额覆盖日常分红与回购，但叠加外延并购后的资金缺口由净举债/外部融资补足"
    else:
        funding_verdict = "✅ 内生自由现金流全额覆盖分红、回购与再投资（无需净举债支撑股东回报）"

    # ROIC (incl. goodwill) summary & major M&A before/after ROIC tracking
    roic_pairs = [(y, per_year[str(y)]["roic_incl_gw_pct"]) for y in yrs_asc if per_year[str(y)]["roic_incl_gw_pct"] is not None]
    roic_by_y = dict(roic_pairs)
    roic_span = f"{roic_pairs[0][0]}–{roic_pairs[-1][0]}" if len(roic_pairs) >= 2 else (str(roic_pairs[0][0]) if roic_pairs else None)
    roic_median = round(statistics.median(v for _, v in roic_pairs), 1) if roic_pairs else None
    roic_latest = roic_pairs[-1][1] if roic_pairs else None
    if len(roic_pairs) >= 4:
        mid = len(roic_pairs) // 2
        roic_early_avg: Optional[float] = round(sum(v for _, v in roic_pairs[:mid]) / mid, 1)
        roic_late_avg: Optional[float] = round(sum(v for _, v in roic_pairs[mid:]) / (len(roic_pairs) - mid), 1)
    else:
        roic_early_avg = None
        roic_late_avg = None

    major_ma_events: list[dict[str, Any]] = []
    for y in yrs_asc:
        py = per_year[str(y)]
        ocf_y = py.get("ocf_yi")
        thresh_cf = max(1.0, 0.30 * ocf_y) if (ocf_y is not None and ocf_y > 0) else 1.0
        acq_y = py.get("acquisitions_paid_yi")
        nc_cfi_y = py.get("non_capex_cfi_yi")
        gw_cur = py.get("goodwill_yi")
        gw_prev = per_year.get(str(y - 1), {}).get("goodwill_yi")
        gw_delta = round(gw_cur - gw_prev, 2) if (gw_cur is not None and gw_prev is not None) else None
        ta_y = (ta_m[y] / yi) if y in ta_m else None

        cond_acq = acq_y is not None and acq_y >= thresh_cf
        cond_cfi = nc_cfi_y is not None and nc_cfi_y <= -thresh_cf
        cond_gw = gw_delta is not None and ta_y is not None and ta_y > 0 and gw_delta >= max(1.0, 0.08 * ta_y)
        if not (cond_acq or cond_cfi or cond_gw):
            continue

        if acq_y is not None and acq_y > 0:
            ma_outflow_yi: Optional[float] = acq_y
            outflow_basis = "直接并购净支出"
        elif nc_cfi_y is not None and nc_cfi_y < 0:
            ma_outflow_yi = round(-nc_cfi_y, 2)
            outflow_basis = "非CapEx投资净流代理"
        else:
            ma_outflow_yi = None
            outflow_basis = "商誉跃升识别"

        pre_vals = [roic_by_y[yy] for yy in (y - 2, y - 1) if yy in roic_by_y]
        post_vals = [roic_by_y[yy] for yy in (y + 1, y + 2, y + 3) if yy in roic_by_y]
        major_ma_events.append({
            "year": y,
            "ma_outflow_yi": ma_outflow_yi,
            "outflow_basis": outflow_basis,
            "goodwill_delta_yi": gw_delta,
            "roic_pre_avg_pct": round(sum(pre_vals) / len(pre_vals), 1) if pre_vals else None,
            "roic_year_pct": roic_by_y.get(y),
            "roic_post_avg_pct": round(sum(post_vals) / len(post_vals), 1) if post_vals else None,
        })

    totals = {
        "span_years": f"{yrs_asc[0]}–{yrs_asc[-1]}" if len(yrs_asc) >= 2 else str(yrs_asc[0]),
        "years_count": len(years),
        "ocf_sum_yi": ocf_sum,
        "capex_sum_yi": cap_sum,
        "capex_to_ocf_pct": round(cap_sum / ocf_sum * 100.0, 1) if (cap_sum is not None and ocf_sum) else None,
        "fcf_sum_yi": fcf_sum,
        "rd_sum_yi": rd_sum,
        "non_capex_cfi_sum_yi": non_cap_sum,
        "acquisitions_paid_sum_yi": acq_sum,
        "goodwill_start_yi": gw_pairs[0][1] if gw_pairs else None,
        "goodwill_end_yi": gw_pairs[-1][1] if gw_pairs else None,
        "goodwill_end_year": gw_pairs[-1][0] if gw_pairs else None,
        "latest_goodwill_yi": latest_gw,
        "goodwill_peak_yi": max((g for _, g in gw_pairs), default=None),
        "max_goodwill_jump": max_gw_jump,
        "latest_goodwill_to_assets_pct": round(latest_gw / latest_ta * 100.0, 1) if (latest_gw is not None and latest_ta) else None,
        "latest_goodwill_to_equity_pct": round(latest_gw / latest_eq * 100.0, 1) if (latest_gw is not None and latest_eq) else None,
        "div_sum_yi": div_sum,
        "div_to_fcf_pct": round(div_sum / fcf_sum * 100.0, 1) if (div_sum is not None and fcf_sum and fcf_sum > 0) else None,
        "positive_div_years": sum(1 for y in years if (per_year[str(y)]["dividends_yi"] or 0.0) > 0),
        "bb_sum_yi": bb_sum,
        "bb_to_fcf_pct": round(bb_sum / fcf_sum * 100.0, 1) if (bb_sum is not None and fcf_sum and fcf_sum > 0) else None,
        "shareholder_return_sum_yi": ret_sum,
        "shareholder_return_to_fcf_pct": ret_to_fcf_pct,
        "fcf_after_return_yi": fcf_after_return,
        "fcf_after_return_and_ma_yi": fcf_after_return_and_ma,
        "fcf_after_return_and_direct_ma_yi": fcf_after_return_and_direct_ma,
        "funding_verdict": funding_verdict,
        "shares_span": shares_span,
        "shares_start_yi": sh_pairs[0][1] if sh_pairs else None,
        "shares_end_yi": sh_pairs[-1][1] if sh_pairs else None,
        "shares_change_pct": sh_chg_pct,
        "shares_split_warning": sh_split_warn,
        "weighted_shares_span": wsh_span,
        "weighted_shares_start_yi": wsh_pairs[0][1] if wsh_pairs else None,
        "weighted_shares_end_yi": wsh_pairs[-1][1] if wsh_pairs else None,
        "weighted_shares_change_pct": wsh_chg_pct,
        "weighted_shares_split_warning": wsh_split_warn,
        "sbc_sum_yi": sbc_sum,
        "sbc_years_count": sbc_years_count,
        "sbc_to_ocf_pct": sbc_to_ocf_pct,
        "sbc_to_fcf_pct": sbc_to_fcf_pct,
        "sbc_to_buyback_pct": sbc_to_buyback_pct,
        "net_buyback_after_sbc_yi": net_buyback_after_sbc_yi,
        "buyback_weighted_pe_pct": w_pe_pct,
        "buyback_timing_verdict": timing_verdict,
        "debt_span": debt_span,
        "debt_start_yi": debt_pairs[0][1] if debt_pairs else None,
        "debt_end_yi": debt_pairs[-1][1] if debt_pairs else None,
        "debt_peak_yi": max((d for _, d in debt_pairs), default=None),
        "debt_delta_yi": debt_delta_yi,
        "latest_net_debt_yi": latest_nd,
        "net_debt_to_ocf": round(latest_nd / latest_ocf, 2) if (latest_nd is not None and latest_ocf) else None,
        "net_financing_inflow_years": inflow_years,
        "net_external_financing_sum_yi": net_ext_sum,
        "debt_issued_sum_yi": debt_issued_sum,
        "debt_repaid_sum_yi": debt_repaid_sum,
        "net_debt_issued_sum_yi": net_debt_issued_sum,
        "roic_incl_gw_basis": "NOPAT ÷ 期末投入资本（总权益+有息负债-货币资金，含商誉）",
        "roic_incl_gw_span": roic_span,
        "roic_incl_gw_median_pct": roic_median,
        "roic_incl_gw_latest_pct": roic_latest,
        "roic_incl_gw_early_avg_pct": roic_early_avg,
        "roic_incl_gw_late_avg_pct": roic_late_avg,
        "roic_tax_fallback_years": sorted(roic_tax_fallback_years),
        "major_ma_events": major_ma_events,
    }
    return {"years": years, "per_year": per_year, "totals": totals}


def format_ledger_markdown(ledger: dict[str, Any], amt_u: str) -> str:
    """Format the 10-year 5-lever capital allocation ledger & M&A ROIC tracking as Markdown."""
    cap_years = ledger.get("years") or []
    cap_py = ledger.get("per_year") or {}
    ct = ledger.get("totals") or {}
    if not cap_years:
        return ""

    gw_jump = ct.get("max_goodwill_jump")
    gw_jump_s = f"{gw_jump['year']}年 {gw_jump['delta_yi']:+.2f} {amt_u}" if gw_jump else "无显著跃升"

    has_acq = any(cap_py[str(y)].get("acquisitions_paid_yi") is not None for y in cap_years)
    has_sbc = any(cap_py[str(y)].get("sbc_yi") is not None for y in cap_years)
    has_net_debt_iss = any(cap_py[str(y)].get("net_debt_issued_yi") is not None for y in cap_years)

    acq_note = f"；直接并购现金净支出合计 {ct.get('acquisitions_paid_sum_yi')} {amt_u}" if has_acq else ""
    sbc_note = (
        f"；累计股权激励费用（SBC）{ct.get('sbc_sum_yi')} {amt_u}"
        f"（覆盖 {ct.get('sbc_years_count')}/{ct.get('years_count')} 年，"
        f"占同期 OCF {ct.get('sbc_to_ocf_pct')}% / 占 FCF {ct.get('sbc_to_fcf_pct')}% / "
        f"占回购 {ct.get('sbc_to_buyback_pct')}%；扣 SBC 后净回购 {ct.get('net_buyback_after_sbc_yi')} {amt_u}）"
        if has_sbc
        else ""
    )
    wsh_note = (
        f"；加权平均股数（{ct.get('weighted_shares_span')}）{ct.get('weighted_shares_start_yi')} → "
        f"{ct.get('weighted_shares_end_yi')} 亿股（{ct.get('weighted_shares_change_pct'):+.1f}%）"
        if ct.get("weighted_shares_change_pct") is not None
        else ""
    )
    sh_chg_s = f"{ct.get('shares_change_pct'):+.1f}%" if ct.get("shares_change_pct") is not None else "—"
    debt_delta_s = f"{ct.get('debt_delta_yi'):+.2f} {amt_u}" if ct.get("debt_delta_yi") is not None else "—"
    net_ext_s = f"{ct.get('net_external_financing_sum_yi'):+.2f} {amt_u}" if ct.get("net_external_financing_sum_yi") is not None else "—"
    direct_debt_s = (
        f"；直接发债/偿债净额 {ct.get('net_debt_issued_sum_yi'):+.2f} {amt_u}"
        f"（发债 {ct.get('debt_issued_sum_yi') or 0:.2f} / 偿债 {ct.get('debt_repaid_sum_yi') or 0:.2f}）"
        if has_net_debt_iss
        else ""
    )
    roic_trend_s = ""
    if ct.get("roic_incl_gw_median_pct") is not None:
        trend_part = (
            f"（前半窗均值 {ct['roic_incl_gw_early_avg_pct']}% → 后半窗均值 {ct['roic_incl_gw_late_avg_pct']}%）"
            if (ct.get("roic_incl_gw_early_avg_pct") is not None and ct.get("roic_incl_gw_late_avg_pct") is not None)
            else ""
        )
        roic_trend_s = (
            f"；含商誉 ROIC（{ct.get('roic_incl_gw_span') or '统计窗'}，口径：{ct.get('roic_incl_gw_basis')}）"
            f"中位数 {ct.get('roic_incl_gw_median_pct')}%、最新 {ct.get('roic_incl_gw_latest_pct')}%{trend_part}"
        )

    gw_to_a_s = f"{ct['latest_goodwill_to_assets_pct']}%" if ct.get("latest_goodwill_to_assets_pct") is not None else "—"
    gw_to_e_s = f"{ct['latest_goodwill_to_equity_pct']}%" if ct.get("latest_goodwill_to_equity_pct") is not None else "—"
    latest_gw_missing = ("latest_goodwill_yi" in ct and ct["latest_goodwill_yi"] is None and ct.get("goodwill_end_yi") is not None)
    if latest_gw_missing:
        gw_summary_s = f"商誉 {ct.get('goodwill_start_yi')} → 峰 {ct.get('goodwill_peak_yi')} → 未披露（末期有值 {ct.get('goodwill_end_year')}: {ct.get('goodwill_end_yi')}） {amt_u}"
    else:
        gw_summary_s = f"商誉 {ct.get('goodwill_start_yi')} → 峰 {ct.get('goodwill_peak_yi')} → 末 {ct.get('goodwill_end_yi')} {amt_u}"
    sh_split_note = f"；⚠️ {ct['shares_split_warning']}" if ct.get("shares_split_warning") else ""
    wsh_split_note = f"；⚠️ 加权股本{ct['weighted_shares_split_warning']}" if ct.get("weighted_shares_split_warning") else ""

    lines: list[str] = [
        f"## 《商界局外人》十年资本配置五方向预计算总账（{ct.get('span_years', '')}）",
        f"- **① 有机再投资**：累计经营现金流（OCF）{ct.get('ocf_sum_yi')} {amt_u} / 资本开支（CapEx）{ct.get('capex_sum_yi')} {amt_u}（占 OCF {ct.get('capex_to_ocf_pct')}%）/ 自由现金流（FCF）{ct.get('fcf_sum_yi')} {amt_u}；累计研发 {ct.get('rd_sum_yi') if ct.get('rd_sum_yi') is not None else '—'} {amt_u}",
        f"- **② 并购与剥离**：非 CapEx 投资现金净流合计 {ct.get('non_capex_cfi_sum_yi')} {amt_u}（负=净并购支出，正=剥离回笼）{acq_note}；{gw_summary_s}（最大单年跃升：{gw_jump_s}；商誉/总资产 {gw_to_a_s} / 占权益 {gw_to_e_s}）{roic_trend_s}",
        f"- **③ 现金分红与总回报**：累计实付分红 {ct.get('div_sum_yi')} {amt_u}（占 FCF {ct.get('div_to_fcf_pct')}%，正分红 {ct.get('positive_div_years')}/{ct.get('years_count')} 年）；分红+回购合计 {ct.get('shareholder_return_sum_yi')} {amt_u}（占 FCF {ct.get('shareholder_return_to_fcf_pct')}%，覆盖后余 {ct.get('fcf_after_return_yi')} {amt_u}；再扣并购余 {ct.get('fcf_after_return_and_ma_yi')} {amt_u}）",
        f"- **④ 回购、股本缩减与择时**：累计回购 {ct.get('bb_sum_yi')} {amt_u}（占 FCF {ct.get('bb_to_fcf_pct')}%）；期末总股本（{ct.get('shares_span') or '统计窗'}）{ct.get('shares_start_yi')} → {ct.get('shares_end_yi')} 亿股（净变动 {sh_chg_s}）{sh_split_note}{wsh_note}{wsh_split_note}{sbc_note}；回购择时：{ct.get('buyback_timing_verdict')}",
        f"- **⑤ 债务、外部融资与资金来源判定**：有息负债（{ct.get('debt_span') or '统计窗'}）{ct.get('debt_start_yi')} → 峰 {ct.get('debt_peak_yi')} → 末 {ct.get('debt_end_yi')} {amt_u}（净增 {debt_delta_s}）；最新净债务 {ct.get('latest_net_debt_yi')} {amt_u}（净债务/OCF = {ct.get('net_debt_to_ocf')}x）；筹资净流入年份：{ct.get('net_financing_inflow_years') or '无'}；净外部融资代理（筹资净流+分红+回购）{net_ext_s}{direct_debt_s}；**资金判定：{ct.get('funding_verdict')}**",
        "",
        f"| 资本配置科目（{amt_u} / 亿股 / %） | " + " | ".join(str(y) for y in cap_years) + " | 累计 / 变动 |",
        "|---|" + "|".join(["---:"] * (len(cap_years) + 1)) + "|",
    ]

    row_specs: list[tuple[str, str, Any, str]] = [
        ("经营现金流(OCF)", "ocf_yi", lambda v: f"{v:.2f}", f"{ct.get('ocf_sum_yi'):.2f}" if ct.get("ocf_sum_yi") is not None else "—"),
        ("资本开支(CapEx)", "capex_yi", lambda v: f"{v:.2f}", f"{ct.get('capex_sum_yi'):.2f}" if ct.get("capex_sum_yi") is not None else "—"),
        ("自由现金流(FCF)", "fcf_yi", lambda v: f"{v:.2f}", f"{ct.get('fcf_sum_yi'):.2f}" if ct.get("fcf_sum_yi") is not None else "—"),
        ("非CapEx投资流(并购代理)", "non_capex_cfi_yi", lambda v: f"{v:.2f}", f"{ct.get('non_capex_cfi_sum_yi'):.2f}" if ct.get("non_capex_cfi_sum_yi") is not None else "—"),
    ]
    if has_acq:
        row_specs.append(("直接并购净支出", "acquisitions_paid_yi", lambda v: f"{v:.2f}", f"{ct.get('acquisitions_paid_sum_yi'):.2f}" if ct.get("acquisitions_paid_sum_yi") is not None else "—"))
    if latest_gw_missing and ct.get("goodwill_start_yi") is not None:
        gw_tail = f"{ct['goodwill_start_yi']:.2f}→未披露（末期有值 {ct.get('goodwill_end_year')}: {ct['goodwill_end_yi']:.2f}）"
    elif ct.get("goodwill_start_yi") is not None and ct.get("goodwill_end_yi") is not None:
        gw_tail = f"{ct['goodwill_start_yi']:.2f}→{ct['goodwill_end_yi']:.2f}"
    else:
        gw_tail = "—"
    row_specs.extend([
        ("商誉", "goodwill_yi", lambda v: f"{v:.2f}", gw_tail),
        ("现金分红", "dividends_yi", lambda v: f"{v:.2f}", f"{ct.get('div_sum_yi'):.2f}" if ct.get("div_sum_yi") is not None else "—"),
        ("股票回购", "buyback_yi", lambda v: f"{v:.2f}", f"{ct.get('bb_sum_yi'):.2f}" if ct.get("bb_sum_yi") is not None else "—"),
    ])
    if has_sbc:
        row_specs.append(("股权激励费用(SBC)", "sbc_yi", lambda v: f"{v:.2f}", f"{ct.get('sbc_sum_yi'):.2f}" if ct.get("sbc_sum_yi") is not None else "—"))
    if has_net_debt_iss:
        row_specs.append(("净发债额", "net_debt_issued_yi", lambda v: f"{v:+.2f}", f"{ct.get('net_debt_issued_sum_yi'):+.2f}" if ct.get("net_debt_issued_sum_yi") is not None else "—"))
    row_specs.append(("净外部融资代理", "net_external_financing_yi", lambda v: f"{v:+.2f}", net_ext_s.replace(f" {amt_u}", "") if ct.get("net_external_financing_sum_yi") is not None else "—"))
    debt_tail = f"{ct['debt_delta_yi']:+.2f}" if ct.get("debt_delta_yi") is not None else "—"
    roic_tail = f"中位 {ct['roic_incl_gw_median_pct']:.1f}%" if ct.get("roic_incl_gw_median_pct") is not None else "—"
    row_specs.extend([
        ("期末总股本(亿股)", "shares_yi", lambda v: f"{v:.3f}", sh_chg_s),
        ("总有息负债", "total_debt_yi", lambda v: f"{v:.2f}", debt_tail),
        ("含商誉ROIC(%)", "roic_incl_gw_pct", lambda v: f"{v:.1f}%", roic_tail),
    ])

    for lbl, key, fmt, tail in row_specs:
        vals = [fmt(cap_py[str(y)][key]) if cap_py[str(y)].get(key) is not None else "—" for y in cap_years]
        lines.append(f"| {lbl} | " + " | ".join(vals) + f" | {tail} |")

    ma_events = ct.get("major_ma_events") or []
    if ma_events:
        lines.extend([
            "",
            "### 重大并购年份含商誉投入资本回报率（ROIC）前后追踪（口径：NOPAT ÷ 期末投入资本，含商誉）",
            f"| 并购年份 | 并购现金流（{amt_u}） | 口径 | 商誉增量（{amt_u}） | 前 2 年 ROIC 均值 | 当年 ROIC | 后 1–3 年 ROIC 均值 |",
            "|---:|---:|---|---:|---:|---:|---:|",
        ])
        for ev in ma_events:
            out_s = f"{ev['ma_outflow_yi']:.2f}" if ev.get("ma_outflow_yi") is not None else "—"
            gw_d_s = f"{ev['goodwill_delta_yi']:+.2f}" if ev.get("goodwill_delta_yi") is not None else "—"
            pre_s = f"{ev['roic_pre_avg_pct']:.1f}%" if ev.get("roic_pre_avg_pct") is not None else "—"
            yr_s = f"{ev['roic_year_pct']:.1f}%" if ev.get("roic_year_pct") is not None else "—"
            post_s = f"{ev['roic_post_avg_pct']:.1f}%" if ev.get("roic_post_avg_pct") is not None else "—"
            basis_s = ev["outflow_basis"]
            if basis_s == "非CapEx投资净流代理" and (ev.get("goodwill_delta_yi") is None or ev["goodwill_delta_yi"] <= 0):
                basis_s = f"{basis_s}（商誉零增，须核是否理财/同业存单）"
            lines.append(f"| {ev['year']} | {out_s} | {basis_s} | {gw_d_s} | {pre_s} | {yr_s} | {post_s} |")

    return "\n".join(lines)


def _load_run_logger():
    try:
        import market_specs  # noqa: E402
        rl_path = market_specs.require_shared_scripts_dir() / "run_logger.py"
    except Exception:
        return None
    if not rl_path.is_file():
        return None
    alias = "invest_shared_run_logger"
    if alias in sys.modules:
        return sys.modules[alias]
    try:
        spec = importlib.util.spec_from_file_location(alias, rl_path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[alias] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    _t0 = time.monotonic()
    ap = argparse.ArgumentParser(description="3R P1 十年《商界局外人》五方向资本配置与含商誉并购 ROIC 计算器")
    ap.add_argument("bundle", help="数据包 bundle.json 路径")
    ap.add_argument("--manifest", default=None, help="可选随包 manifest.json（读取 xbrl_supplemental 精确 SBC/并购/发债）")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出完整台账")
    args = ap.parse_args(argv)

    bundle = _common.load_bundle(Path(args.bundle))
    meta = bundle.get("meta") or {}
    mkt = _common.normalize_market(meta.get("market"))
    spec = _common.get_market_spec(mkt)
    ccy = meta.get("currency") or spec["default_currency"]
    amt_u = _common.currency_unit_suffix(ccy)

    xbrl_sup: Optional[dict[str, Any]] = None
    if args.manifest:
        mpath = Path(args.manifest)
        if mpath.is_file():
            try:
                mdoc = json.loads(mpath.read_text(encoding="utf-8"))
                if isinstance(mdoc, dict) and isinstance(mdoc.get("xbrl_supplemental"), dict):
                    xbrl_sup = mdoc["xbrl_supplemental"]
            except (OSError, ValueError):
                xbrl_sup = None

    ledger = compute_capital_allocation_ledger(bundle, xbrl_supplemental=xbrl_sup)
    rl = _load_run_logger()
    if rl is not None:
        logger = rl.RunLogger(
            layer="calc",
            component="3r-framework.capital_allocation",
            symbol=str(meta.get("code") or ""),
            period=str(meta.get("data_through") or ""),
        )
        if logger.enabled:
            totals = ledger.get("totals") or {}
            split_warn = bool(totals.get("shares_split_warning") or totals.get("weighted_shares_split_warning"))
            ma_events = totals.get("major_ma_events") or []
            logger.emit(
                "calc.capital_allocation",
                level="WARN" if split_warn else "INFO",
                status="warn" if split_warn else "ok",
                reason_code="SHARE_SPLIT_SUSPECTED" if split_warn else "",
                duration_ms=(time.monotonic() - _t0) * 1000.0,
                metrics={
                    "years_count": len(ledger.get("years") or []),
                    "ma_event_count": len(ma_events),
                    "shares_split_warning": split_warn,
                },
                detail={
                    "funding_verdict": str(totals.get("funding_verdict") or ""),
                    "shares_split_warning": str(totals.get("shares_split_warning") or ""),
                    "weighted_shares_split_warning": str(totals.get("weighted_shares_split_warning") or ""),
                },
            )
    if args.json:
        print(json.dumps(ledger, ensure_ascii=False, indent=2))
    else:
        print(format_ledger_markdown(ledger, amt_u))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
