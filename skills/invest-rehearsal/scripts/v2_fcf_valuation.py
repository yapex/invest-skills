#!/usr/bin/env python3
"""V2.6 FCF-First Three-Tier Valuation Engine (with negative-sample exclusion & 8Y cycle proof).

Strictly zero company/ticker hardcoding, zero second-hand ratios, zero static labels.
All checks and valuation anchors are derived endogenously at each Point-in-Time filing:
  - Tier 1 (Gate 0): Asymmetric Pure-Financial Red-Light Exclusions
      * RED_UNPROVEN: < 8 FY track record
      * RED_FRAGILE_DEBT: net_debt / fcf_3y > 2.5 (2.8 for ROIC>=25% growing FCF), stressed interest > 35%, high liab/assets, or goodwill bomb
      * RED_CASH_DEBT_MISMATCH: high cash + high debt + high interest burden
      * RED_WORKING_CAPITAL_TRAP: high other receivables (>8% TA) or AR+Inv surge vs FCF lag
      * RED_GOODWILL_BLOAT: excessive goodwill+intangibles payback (>8.5Y) or stagnant equity bloat
      * RED_POOR_FCF: low FCF/NI, heavy CapEx/OCF (fa/rev<=0.95 cap for high D&A), rolling-3Y FCF<=0, or low ROIC
      * RED_CYCLICAL_OR_BLIND_BOX: 10Y revenue/profit collapse, any FY loss, persistent margin decay, or asset-heavy FCF sawtooth
      * RED_CHRONIC_DECAY: >=10% revenue drop below 8Y peak or >3 down-revenue years in 5Y (excl. refranchising)
  - Tier 2 (Gate 1): Moat-Maintenance Health Monitor (INTACT / WATCH / BROKEN)
      * Endogenous quality tier for INTACT companies: FORTRESS vs STANDARD
      * BROKEN triggers buy-block + immediate 100% exit to short-term T-bill cash
  - Tier 3 (Layer 2): Discounted Free Cash Flow Valuation Anchors (capped by 10Y rev-scaled median FCF)
      * V_stay  = zero-growth FCF perpetuity (with R1 interest dedup) + conservative cash/investments
      * V_comp  = V_stay + alpha * (5Y conservative FCF DCF - V_stay)
      * V_mania = R4 3Y FCF-return hurdle trim anchor (FORTRESS retains 50% core floor)
"""
from __future__ import annotations

import math
import statistics
import sys
from pathlib import Path
from typing import Any, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
VALUATION_SCRIPTS = SCRIPTS_DIR.parent.parent / "valuation" / "scripts"
if str(VALUATION_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(VALUATION_SCRIPTS))

import dcf_scenario  # noqa: E402


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _cagr(start_v: float, end_v: float, years: int) -> Optional[float]:
    if years <= 0 or start_v <= 0 or end_v <= 0:
        return None
    return (end_v / start_v) ** (1.0 / years) - 1.0


def _dcf_two_stage_total(base_fcf: float, g1: float, g2: float, r: float, years: int = 5) -> float:
    """Two-stage DCF on operating FCF base (matches dcf_scenario math)."""
    if base_fcf <= 0 or r <= g2:
        return 0.0
    pv = 0.0
    cur = base_fcf
    for t in range(1, years + 1):
        cur *= (1.0 + g1)
        pv += cur / ((1.0 + r) ** t)
    tv = (cur * (1.0 + g2)) / (r - g2)
    return pv + tv / ((1.0 + r) ** years)


def _norm_fy_history(fy_history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for r in fy_history or []:
        if not isinstance(r, dict) or r.get("fy") is None:
            continue
        rev = float(r.get("revenue") or 0.0)
        ni = float(r.get("net_income") or 0.0)
        op = float(r.get("operating_profit") or 0.0)
        ocf = float(r["ocf"]) if r.get("ocf") is not None else ni
        cap = abs(float(r["capex"])) if r.get("capex") is not None else 0.0
        fcf = float(r["fcf"]) if r.get("fcf") is not None else (ocf - cap)
        sbc_raw = r.get("sbc")
        sbc = float(sbc_raw) if isinstance(sbc_raw, (int, float)) else None
        owner_fcf = fcf - max(0.0, sbc) if sbc is not None else fcf
        eq = float(r.get("equity") or 0.0)
        debt = float(r.get("total_debt") or 0.0)
        cash = float(r.get("broad_cash") or 0.0)
        sh_norm = float(r.get("shares_norm") or 0.0)
        op_reported = bool(r["op_reported"]) if "op_reported" in r else not (op == 0.0 and abs(ni) > 1e-9)
        rows.append({
            "fy": int(r["fy"]),
            "revenue": rev,
            "operating_profit": op,
            "op_reported": op_reported,
            "net_income": ni,
            "ocf": ocf,
            "capex": cap,
            "fcf": fcf,
            "sbc": sbc,
            "owner_fcf": owner_fcf,
            "equity": eq,
            "total_debt": debt,
            "broad_cash": cash,
            "shares_norm": sh_norm,
            "gross_profit": r.get("gross_profit"),
            "accounts_receivable": r.get("accounts_receivable"),
            "inventories": r.get("inventories"),
            "fixed_assets": r.get("fixed_assets"),
        })
    rows.sort(key=lambda x: x["fy"])
    return rows


def evaluate_v2_checkpoint(
    checkpoint: dict[str, Any],
    *,
    rf_10y: Optional[float] = None,
    mode: str = "dcf",
) -> dict[str, Any]:
    """Run endogenous V2 Gate 0 + Gate 1 + Layer 2 FCF valuation (`dcf` or `combs_15x`) on one PIT checkpoint."""
    fin = checkpoint.get("financials") or {}
    rf = float(rf_10y if rf_10y is not None else (checkpoint.get("rf_10y") or 0.03))
    hist_all = _norm_fy_history(checkpoint.get("fy_history") or [])
    hist_10 = hist_all[-10:]
    win = hist_10

    shares = float(fin.get("total_shares") or 0.0)
    ttm_rev = float(fin.get("ttm_revenue") or (win[-1]["revenue"] if win else 0.0))
    ttm_op = float(fin.get("ttm_operating_profit") or (win[-1]["operating_profit"] if win else 0.0))
    ttm_ni = float(fin.get("ttm_net_income") or (win[-1]["net_income"] if win else 0.0))
    ttm_int = abs(float(fin.get("ttm_interest_expense") or 0.0))
    ttm_div = max(0.0, float(fin.get("ttm_dividends") or 0.0))
    ttm_bb = max(0.0, float(fin.get("ttm_buybacks") or 0.0))

    if fin.get("ttm_fcf") is not None:
        ttm_fcf = float(fin["ttm_fcf"])
    elif fin.get("ttm_ocf") is not None:
        ttm_fcf = float(fin["ttm_ocf"]) - abs(float(fin.get("ttm_capex") or 0.0))
    else:
        ttm_fcf = win[-1]["fcf"] if win else 0.0
    ttm_sbc_raw = fin.get("ttm_sbc")
    ttm_sbc = float(ttm_sbc_raw) if isinstance(ttm_sbc_raw, (int, float)) else None
    ttm_owner_fcf = ttm_fcf - max(0.0, ttm_sbc) if ttm_sbc is not None else ttm_fcf

    # R1 broad cash, total debt, operating safety buffer & conservative non-cash investments
    nc = dcf_scenario.compute_excess_net_cash_from_balance(
        cash_and_equivalents=float(fin.get("cash_and_equivalents") or 0.0),
        short_term_investments=float(fin.get("short_term_investments") or 0.0),
        long_term_marketable_securities=float(fin.get("long_term_marketable_securities") or 0.0),
        cash_includes_st=bool(fin.get("cash_includes_st", False)),
        short_term_debt=float(fin.get("short_term_debt") or 0.0),
        long_term_debt=float(fin.get("long_term_debt") or 0.0),
        total_debt=fin.get("total_debt"),
        current_assets=float(fin.get("current_assets") or 0.0),
        current_liabilities=float(fin.get("current_liabilities") or 0.0),
        revenue=ttm_rev,
        rf_10y=rf,
    )
    broad_cash = float(nc["broad_cash"])
    total_debt = float(nc["total_debt"])
    excess_gross = float(nc["excess_gross"])
    excess_conserv = float(nc["excess_conserv"])
    net_debt = max(0.0, total_debt - broad_cash)
    lt_inv_conserv = 0.70 * max(0.0, float(fin.get("long_term_investments") or 0.0))
    nfa_conserv = excess_conserv + lt_inv_conserv

    total_assets = float(fin.get("total_assets") or 0.0)
    total_liabilities = float(fin.get("total_liabilities") or 0.0)
    total_equity = float(fin.get("total_equity") or 0.0)
    current_assets = float(fin.get("current_assets") or 0.0)
    goodwill = max(0.0, float(fin.get("goodwill") or 0.0))
    intangibles = max(0.0, float(fin.get("intangibles") or 0.0))
    gw_intang = goodwill + intangibles
    fa_val = fin.get("fixed_assets")
    fa_to_rev = (float(fa_val) / ttm_rev) if (isinstance(fa_val, (int, float)) and ttm_rev > 0.0) else None

    # Long-horizon FCF metrics (self-computed from primary 3-statement history)
    sum_ni = sum(r["net_income"] for r in win)
    sum_ocf = sum(r["ocf"] for r in win)
    sum_capex = sum(r["capex"] for r in win)
    sum_fcf = sum(r["fcf"] for r in win)
    sum_owner_fcf = sum(r["owner_fcf"] for r in win)
    neg_fcf_years = sum(1 for r in win if r["fcf"] <= 0.0)
    recent_neg_fcf = sum(1 for r in win[-5:] if r["fcf"] <= 0.0)
    fcf_3y = statistics.median([r["fcf"] for r in win[-3:]]) if win else ttm_fcf
    owner_fcf_3y = statistics.median([r["owner_fcf"] for r in win[-3:]]) if win else ttm_owner_fcf
    fcf_med_full = statistics.median([r["fcf"] for r in win]) if win else ttm_fcf
    owner_fcf_med_full = statistics.median([r["owner_fcf"] for r in win]) if win else ttm_owner_fcf
    rev_med_full = statistics.median([r["revenue"] for r in win]) if win else ttm_rev
    fcf_to_ni = (sum_fcf / sum_ni) if sum_ni > 0 else -1.0
    capex_to_ocf = (sum_capex / sum_ocf) if sum_ocf > 0 else 99.0
    net_debt_to_fcf = (net_debt / fcf_3y) if (net_debt > 0 and fcf_3y > 0) else (99.0 if net_debt > 0 else 0.0)

    # Split-safe per-share shrink/dilution rate (computed before Gate 0 so SBC dilution trap can inspect it)
    sh_pts = [(r["fy"], r["shares_norm"]) for r in win if r["shares_norm"] > 0.0]
    share_shrink_cagr = 0.0
    if len(sh_pts) >= 2 and sh_pts[-1][0] > sh_pts[0][0]:
        steps_clean = True
        for k in range(1, len(sh_pts)):
            ratio = sh_pts[k][1] / sh_pts[k - 1][1]
            if not (0.70 <= ratio <= 1.40):
                steps_clean = False
                break
        if steps_clean:
            span_sh = sh_pts[-1][0] - sh_pts[0][0]
            share_shrink_cagr = _clamp((sh_pts[0][1] / sh_pts[-1][1]) ** (1.0 / span_sh) - 1.0, -0.10, 0.08)

    roics: list[float] = []
    for r in win:
        ic_y = max(r["equity"] + r["total_debt"] - r["broad_cash"], abs(r["equity"]) * 0.25, r["revenue"] * 0.06, 1e-4)
        roics.append(r["fcf"] / ic_y)
    median_fcf_roic = float(statistics.median(roics)) if roics else 0.0

    span_n = max(1, len(win) - 1)
    rev_cagr = _cagr(win[0]["revenue"], win[-1]["revenue"], span_n) if len(win) >= 2 else None
    fcf_cagr = _cagr(win[0]["fcf"], win[-1]["fcf"], span_n) if len(win) >= 2 else None

    # Tier 1: Gate 0 — V2.6 Asymmetric Pure-Financial Red-Light Exclusions
    red_flags: list[str] = []
    if len(hist_all) < 8:
        red_flags.append("RED_UNPROVEN")

    sum_rev = sum(r["revenue"] for r in win)
    custodial_cash_machine = (
        net_debt <= 0.0
        and ttm_rev > 0.0
        and total_debt <= 0.15 * ttm_rev
        and (ttm_fcf / ttm_rev >= 0.30)
        and sum_rev > 0.0
        and (sum_fcf / sum_rev >= 0.25)
    )
    inv_raw_v = fin.get("inventories")
    non_debt_float_platform = (
        total_liabilities > 0.0
        and ttm_rev > 0.0
        and isinstance(inv_raw_v, (int, float))
        and float(inv_raw_v) <= 0.05 * ttm_rev
        and total_debt <= 0.25 * total_liabilities
        and total_debt <= 0.25 * ttm_rev
        and fcf_3y > 0.0
        and net_debt <= 1.2 * fcf_3y
        and (ttm_fcf / ttm_rev >= 0.12)
        and neg_fcf_years == 0
    )
    heavy_liab_slow_turn = (
        total_assets > 0.0
        and (total_liabilities / total_assets > 0.78)
        and not custodial_cash_machine
        and not non_debt_float_platform
        and (
            ttm_rev <= 0.0
            or (
                (total_liabilities / ttm_rev > 2.8)
                and (max(0.0, current_assets - broad_cash) / ttm_rev > 1.5)
            )
        )
    )
    fragile_debt_net = False
    if net_debt > 0.0:
        stressed_int = max(ttm_int, total_debt * (max(0.0, rf) + 0.025))
        coverage_base = max(fcf_3y + ttm_int, ttm_op, 0.0)
        nd_limit = 2.8 if (median_fcf_roic >= 0.25 and ttm_fcf >= 0.95 * fcf_3y) else 2.5
        high_nd = fcf_3y <= 0.0 or (net_debt / fcf_3y > nd_limit)
        high_int = coverage_base <= 0.0 or (stressed_int > 0.35 * coverage_base)
        high_lev_assets = (
            total_assets > 0.0
            and (total_liabilities / total_assets > 0.78)
            and (fcf_3y <= 0.0 or net_debt / fcf_3y > 2.0)
            and (median_fcf_roic < 0.20 or ttm_fcf < 0.95 * fcf_3y)
        )
        goodwill_bomb = (
            total_equity > 0.0
            and gw_intang > 0.85 * total_equity
            and (fcf_3y <= 0.0 or net_debt / fcf_3y > 2.0)
            and (fcf_3y <= 0.0 or gw_intang > 4.0 * fcf_3y or median_fcf_roic < 0.20)
        )
        fragile_debt_net = high_nd or high_int or high_lev_assets or goodwill_bomb
    if heavy_liab_slow_turn or fragile_debt_net:
        red_flags.append("RED_FRAGILE_DEBT")

    # Cash-debt mismatch (存贷双高)
    if total_assets > 0.0 and net_debt > 0.0:
        base_cov = max(ttm_op, ttm_ni, 1e-6)
        if (broad_cash / total_assets >= 0.15) and (total_debt >= 0.70 * broad_cash) and (ttm_int / base_cov > 0.20):
            red_flags.append("RED_CASH_DEBT_MISMATCH")

    # Working-capital trap (risk-scan v2.0 primary fields; skipped cleanly when None)
    if total_assets > 0.0 and ttm_rev > 0.0:
        or_val = fin.get("other_receivables")
        if isinstance(or_val, (int, float)) and (float(or_val) / total_assets > 0.08):
            red_flags.append("RED_WORKING_CAPITAL_TRAP")
        else:
            ar_now = fin.get("accounts_receivable")
            inv_now = fin.get("inventories")
            # Zero-net-debt central clearing / custodial platforms carry symmetric settlement receivables with negligible inventory
            custodial_clearing_ar = custodial_cash_machine and float(inv_now or 0.0) <= 0.02 * ttm_rev
            if not custodial_clearing_ar and (isinstance(ar_now, (int, float)) or isinstance(inv_now, (int, float))):
                wc_now = (float(ar_now or 0.0) + float(inv_now or 0.0)) / ttm_rev
                hist_wc = [
                    (float(r["accounts_receivable"] or 0.0) + float(r["inventories"] or 0.0)) / r["revenue"]
                    for r in win[:-1]
                    if r["revenue"] > 0.0 and (r["accounts_receivable"] is not None or r["inventories"] is not None)
                ]
                if len(hist_wc) >= 3:
                    med_wc = statistics.median(hist_wc)
                    if med_wc > 0.0 and wc_now >= 1.35 * med_wc and wc_now >= 0.20 and ttm_fcf < 0.65 * max(ttm_ni, 1e-6):
                        red_flags.append("RED_WORKING_CAPITAL_TRAP")

    # Goodwill payback & stagnant M&A bloat (spares buyback-shrunk equity leaders)
    if gw_intang > 0.0:
        gw_pay = (gw_intang / fcf_med_full) if fcf_med_full > 0.0 else 99.0
        if gw_pay > 8.5 and (median_fcf_roic < 0.22 or net_debt > 0.0):
            red_flags.append("RED_GOODWILL_BLOAT")
        elif total_equity > 0.0 and (gw_intang / total_equity > 0.80):
            rev_5y_chg = ((win[-1]["revenue"] / win[-6]["revenue"] - 1.0) if (len(win) >= 6 and win[-6]["revenue"] > 0) else 0.0)
            nd_gw_pay = ((gw_intang + net_debt) / fcf_med_full) if fcf_med_full > 0.0 else 99.0
            if rev_5y_chg <= 0.0 or (nd_gw_pay > 6.5 and median_fcf_roic < 0.22):
                red_flags.append("RED_GOODWILL_BLOAT")

    if win:
        op_margin = (
            (ttm_op / ttm_rev)
            if (ttm_rev > 0.0 and ttm_op > 0.0)
            else (
                sum(r["operating_profit"] for r in win[-3:])
                / max(1e-6, sum(r["revenue"] for r in win[-3:]))
            )
        )
        self_funded_expansion = (
            fcf_to_ni >= 0.45
            and neg_fcf_years == 0
            and net_debt <= 0.0
            and median_fcf_roic >= 0.12
            and capex_to_ocf <= 0.58
            and (rev_cagr is not None and rev_cagr >= 0.08)
        )
        ocf_to_ni = (sum_ocf / sum_ni) if sum_ni > 0.0 else 0.0
        fa_ok_cc = True if fa_to_rev is None else (fa_to_rev <= 0.95)
        cash_cow_high_da = (
            ocf_to_ni >= 2.10
            and fcf_to_ni >= 0.60
            and (net_debt <= 0.0 or (fcf_3y > 0.0 and net_debt / fcf_3y <= 1.0))
            and op_margin >= 0.14
            and capex_to_ocf <= 0.72
            and recent_neg_fcf <= 1
            and ttm_fcf > 0.0
            and fcf_3y > 0.0
            and median_fcf_roic >= 0.085
            and fa_ok_cc
        )
        wc_timing_strong_cum_fcf = (
            fcf_to_ni >= 0.90
            and net_debt <= 0.0
            and capex_to_ocf <= 0.35
            and fcf_3y > 0.0
            and ttm_fcf > 0.0
            and neg_fcf_years <= 3
            and recent_neg_fcf <= 2
        )
        eff_cap_limit = 0.72 if cash_cow_high_da else 0.60
        eff_roic_min = 0.085 if cash_cow_high_da else 0.10
        too_many_neg_fcf = (
            False
            if wc_timing_strong_cum_fcf
            else (
                recent_neg_fcf >= 2
                or neg_fcf_years >= 3
                or (neg_fcf_years >= 2 and fcf_to_ni < 0.80)
            )
        )
        roll3_fail = (
            (not wc_timing_strong_cum_fcf)
            and len(hist_10) >= 3
            and any((hist_10[i]["fcf"] + hist_10[i + 1]["fcf"] + hist_10[i + 2]["fcf"]) <= 0.0 for i in range(len(hist_10) - 2))
        )
        sbc_dilution_trap = (
            ttm_sbc is not None
            and ttm_rev > 0.0
            and ttm_sbc > 0.18 * ttm_rev
            and share_shrink_cagr < -0.005
        )
        if (
            sum_ni <= 0.0
            or sum_fcf <= 0.0
            or sum_owner_fcf <= 0.0
            or sbc_dilution_trap
            or (fcf_to_ni < 0.55 and not self_funded_expansion)
            or sum_ocf <= 0.0
            or capex_to_ocf > eff_cap_limit
            or too_many_neg_fcf
            or median_fcf_roic < eff_roic_min
            or roll3_fail
        ):
            red_flags.append("RED_POOR_FCF")

    # Option A+: exclude commodity / cyclical / blind-box boom-bust histories, persistent margin decay & asset-heavy FCF sawtooth
    pk_rev = pk_op = pk_ni = pk_fcf = 0.0
    severe_ni_years = 0
    cyclical_crash = False
    margins_y: list[float] = []
    fcf_ms_y: list[float] = []
    prev_op_m: Optional[float] = None
    prev_fcf_m: Optional[float] = None
    for r in hist_10:
        rv = r["revenue"]
        m_cur = (
            (r["operating_profit"] / rv)
            if (r["op_reported"] and rv > 0.0 and r["operating_profit"] != 0.0)
            else ((r["net_income"] / rv) if rv > 0.0 else 0.0)
        )
        fm_cur = (r["fcf"] / rv) if rv > 0.0 else 0.0
        if rv > 0.0:
            margins_y.append(m_cur)
            fcf_ms_y.append(fm_cur)
        if prev_op_m is not None and prev_fcf_m is not None:
            if prev_op_m > 0.05 and m_cur < 0.65 * prev_op_m and prev_fcf_m > 0.02 and fm_cur < 0.60 * prev_fcf_m:
                cyclical_crash = True
                break
        prev_op_m, prev_fcf_m = m_cur, fm_cur

        rev_drop = pk_rev > 0.0 and r["revenue"] < 0.70 * pk_rev
        op_loss = r["op_reported"] and pk_op > 0.0 and r["operating_profit"] <= 0.0
        ni_loss = pk_ni > 0.0 and r["net_income"] <= 0.0
        full_year_loss = ni_loss or op_loss
        core_profit_collapse = (
            (r["operating_profit"] < 0.45 * pk_op)
            if (r["op_reported"] and pk_op > 0.0)
            else (pk_ni > 0.0 and r["net_income"] < 0.45 * pk_ni)
        )
        profit_and_fcf_collapse = core_profit_collapse and (pk_fcf > 0.0 and r["fcf"] < 0.60 * pk_fcf)
        if pk_ni > 0.0 and r["net_income"] < 0.40 * pk_ni and (pk_fcf <= 0.0 or r["fcf"] < 0.75 * pk_fcf):
            severe_ni_years += 1
        if rev_drop or full_year_loss or profit_and_fcf_collapse or severe_ni_years >= 2:
            cyclical_crash = True
            break
        pk_rev = max(pk_rev, r["revenue"])
        if r["op_reported"]:
            pk_op = max(pk_op, r["operating_profit"])
        pk_ni = max(pk_ni, r["net_income"])
        pk_fcf = max(pk_fcf, r["fcf"])
    if not cyclical_crash and hist_10:
        if any(r["net_income"] <= 0.0 or (r["op_reported"] and r["operating_profit"] < 0.0) for r in hist_10):
            cyclical_crash = True
    if not cyclical_crash and pk_ni > 0.0 and pk_rev > 0.0:
        ttm_core_loss = (ttm_ni <= 0.0) and (ttm_op <= 0.0 or ttm_fcf <= 0.0)
        ttm_rev_collapse = (ttm_rev > 0.0 and ttm_rev < 0.65 * pk_rev) and (pk_fcf > 0.0 and ttm_fcf < 0.60 * pk_fcf)
        if ttm_core_loss or ttm_rev_collapse:
            cyclical_crash = True
    # Structural persistent margin decay (spares 1-year DOJ/tax charges on MCO/V/JNJ/PG)
    if not cyclical_crash and len(margins_y) >= 6:
        pk_m = max(margins_y[:-2])
        med_last3_m = statistics.median(margins_y[-3:])
        if pk_m > 0.0 and med_last3_m < 0.70 * pk_m and (pk_m - med_last3_m) >= 0.03:
            cyclical_crash = True
    # Asset-heavy FCF margin sawtooth (heavy_only_fa: fa_to_rev >= 0.30)
    if not cyclical_crash and len(fcf_ms_y) >= 6 and fa_to_rev is not None and fa_to_rev >= 0.30:
        pos_fms = [x for x in fcf_ms_y if x > 0.0]
        if len(pos_fms) >= 5 and max(pos_fms) > 2.3 * min(pos_fms):
            for i in range(1, len(fcf_ms_y)):
                pk_fm = max(fcf_ms_y[:i])
                if pk_fm > 0.05 and fcf_ms_y[i] < 0.58 * pk_fm:
                    cyclical_crash = True
                    break
    if cyclical_crash:
        red_flags.append("RED_CYCLICAL_OR_BLIND_BOX")

    # Chronic revenue decay (with refranchising exemption when margin expands >= +5pp and FCF holds)
    if len(hist_10) >= 6:
        revs_10 = [r["revenue"] for r in hist_10]
        pk_r8 = max(revs_10[-8:]) if len(revs_10) >= 8 else max(revs_10)
        down5 = sum(1 for i in range(max(1, len(revs_10) - 5), len(revs_10)) if revs_10[i] < revs_10[i - 1])
        fcf_first3 = statistics.median([r["fcf"] for r in hist_10[:3]])
        is_refranchising = (
            len(margins_y) >= 6
            and (statistics.median(margins_y[-2:]) >= statistics.median(margins_y[:3]) + 0.05)
            and (fcf_first3 > 0.0 and fcf_3y >= 1.05 * fcf_first3)
        )
        if ((pk_r8 > 0.0 and ttm_rev < 0.90 * pk_r8) or (down5 > 3)) and not is_refranchising:
            red_flags.append("RED_CHRONIC_DECAY")

    qualified = len(red_flags) == 0

    # Tier 2: Gate 1 — Moat-Maintenance Health Monitor
    peak_5y_rev = max((r["revenue"] for r in hist_all[-5:]), default=0.0)
    peak_5y_fcf = max((r["fcf"] for r in hist_all[-5:]), default=0.0)
    fcf_power_samples = [r["fcf"] for r in win[-2:]] + [ttm_fcf]
    cur_fcf_power = float(statistics.median(fcf_power_samples)) if fcf_power_samples else ttm_fcf

    op_recovering_net_cash = (
        net_debt <= 0.0
        and ttm_fcf > 0.0
        and len(win) >= 2
        and win[-2]["operating_profit"] > 0.0
        and ttm_op >= win[-2]["operating_profit"]
        and ttm_rev >= 0.95 * win[-2]["revenue"]
    )
    broken_shrink = (
        peak_5y_rev > 0.0
        and ttm_rev < 0.85 * peak_5y_rev
        and peak_5y_fcf > 0.0
        and cur_fcf_power < 0.78 * peak_5y_fcf
        and not op_recovering_net_cash
    )
    broken_debt = net_debt > 0.0 and (fcf_3y <= 0.0 or net_debt / fcf_3y > 4.5)
    broken_neg_fcf = ttm_fcf <= 0.0 and len(win) >= 1 and win[-1]["fcf"] <= 0.0

    wc_timing_only = (
        net_debt <= 0.0
        and ttm_fcf > 0.0
        and len(win) >= 1
        and ttm_rev >= 0.98 * win[-1]["revenue"]
        and ttm_ni >= 0.95 * win[-1]["net_income"]
    )
    capex_blowout = (
        capex_to_ocf <= 0.48
        and isinstance(fin.get("ttm_ocf"), (int, float))
        and float(fin["ttm_ocf"]) > 0.0
        and (abs(float(fin.get("ttm_capex") or 0.0)) / float(fin["ttm_ocf"]) >= 0.65)
        and owner_fcf_3y > 0.0
        and ttm_owner_fcf < 0.60 * owner_fcf_3y
    )
    peak_boom_rollover = (
        len(win) >= 5
        and (
            (
                win[-5]["operating_profit"] > 0.0
                and win[-1]["operating_profit"] >= 2.5 * win[-5]["operating_profit"]
                and ttm_op < 0.97 * win[-1]["operating_profit"]
            )
            or (
                owner_fcf_med_full > 0.0
                and rev_med_full > 0.0
                and win[-1]["revenue"] > 0.0
                and (win[-1]["owner_fcf"] / win[-1]["revenue"]) >= 1.25 * (owner_fcf_med_full / rev_med_full)
                and win[-1]["owner_fcf"] > 0.0
                and ttm_owner_fcf < 0.80 * win[-1]["owner_fcf"]
                and not wc_timing_only
            )
        )
    )
    if broken_shrink or broken_debt or broken_neg_fcf:
        moat_status = "BROKEN"
    elif (
        capex_blowout
        or peak_boom_rollover
        or (len(win) >= 3 and win[-1]["revenue"] < win[-2]["revenue"] < win[-3]["revenue"])
        or (fcf_3y > 0.0 and ttm_fcf < 0.70 * fcf_3y and not wc_timing_only)
    ):
        moat_status = "WATCH"
    else:
        moat_status = "INTACT"

    if qualified and moat_status == "INTACT":
        high_conv_or_roic = fcf_to_ni >= 0.80 or (fcf_to_ni >= 0.65 and median_fcf_roic >= 0.25 and net_debt <= 0.0)
        is_fortress = (
            len(hist_all) >= 6
            and recent_neg_fcf == 0
            and neg_fcf_years <= 2
            and median_fcf_roic >= 0.18
            and high_conv_or_roic
            and (net_debt <= 0.0 or net_debt / max(fcf_3y, 1e-6) <= 1.5)
        )
        quality_tier = "FORTRESS" if is_fortress else "STANDARD"
    else:
        quality_tier = "REJECT" if not qualified else "STANDARD"

    # Per-share compounding capped by recent 3Y vs prior 3Y Owner FCF slope (kills backward-looking growth anchor)
    if rev_cagr is not None and fcf_cagr is not None:
        total_org_cagr = min(fcf_cagr, max(rev_cagr * 1.15, rev_cagr + 0.02))
    elif rev_cagr is not None:
        total_org_cagr = rev_cagr
    else:
        total_org_cagr = 0.03
    if len(win) >= 6:
        med_prev3 = float(statistics.median([r["owner_fcf"] for r in win[-6:-3]]))
        med_rec3 = float(statistics.median([r["owner_fcf"] for r in win[-3:]]))
        rev_3y_cagr = _cagr(win[-4]["revenue"], win[-1]["revenue"], 3)
        if med_prev3 > 0.0 and (rev_3y_cagr is None or rev_3y_cagr < 0.06):
            slope_end = med_rec3
            if slope_end <= med_prev3:
                total_org_cagr = min(total_org_cagr, 0.0)
            else:
                slope_cagr = _cagr(med_prev3, slope_end, 3)
                if slope_cagr is not None:
                    total_org_cagr = min(total_org_cagr, slope_cagr)
    fcf_ps_cagr = total_org_cagr + share_shrink_cagr
    g_org = 0.0 if capex_blowout else _clamp(fcf_ps_cagr, 0.0, 0.14)

    # Tier 3: Layer 2 — Discounted Owner FCF Valuation Anchors (SBC-adjusted & capped by 10Y rev-scaled median)
    if win:
        fcf_mean3 = sum(r["owner_fcf"] for r in win[-3:]) / len(win[-3:])
        fcf_base = float(statistics.median([win[-1]["owner_fcf"], ttm_owner_fcf, fcf_mean3]))
    else:
        fcf_base = ttm_owner_fcf
    if fcf_base > 0.0 and owner_fcf_med_full > 0.0 and rev_med_full > 0.0 and ttm_rev > 0.0:
        fcf_base = min(fcf_base, owner_fcf_med_full * _clamp(ttm_rev / rev_med_full, 0.80, 3.0) * 1.35)

    result: dict[str, Any] = {
        "mode": mode,
        "qualified": qualified,
        "red_flags": red_flags,
        "moat_status": moat_status,
        "quality_tier": quality_tier,
        "core_frac": 0.50 if quality_tier == "FORTRESS" else 0.0,
        "metrics": {
            "fy_count": len(hist_all),
            "win_years": len(win),
            "sum_fcf_to_ni": round(fcf_to_ni, 3),
            "fcf_to_ni": round(fcf_to_ni, 3),
            "capex_to_ocf": round(capex_to_ocf, 3),
            "neg_fcf_years": neg_fcf_years,
            "median_fcf_roic": round(median_fcf_roic, 4),
            "net_debt_to_fcf": round(net_debt_to_fcf, 3),
            "fcf_3y": round(fcf_3y, 4),
            "owner_fcf_3y": round(owner_fcf_3y, 4),
            "ttm_fcf": round(ttm_fcf, 4),
            "ttm_owner_fcf": round(ttm_owner_fcf, 4),
            "ttm_sbc": round(ttm_sbc, 4) if ttm_sbc is not None else None,
            "nfa_conserv": round(nfa_conserv, 4),
            "share_shrink_cagr": round(share_shrink_cagr, 4),
            "fcf_ps_cagr": round(fcf_ps_cagr, 4),
        },
        "r": None,
        "g_org": round(g_org, 4),
        "e_op_fcf": None,
        "v_stay_ps": None,
        "v_dcf_neutral_ps": None,
        "heavy_buy_line": None,
        "fair_buy_line": None,
        "sell_line": None,
    }

    if fcf_base <= 0.0 or shares <= 0.0:
        return result

    interest_deduct = excess_gross * _clamp(rf * 0.80, 0.01, 0.045) * 0.75 if excess_gross > 0.0 else 0.0
    e_op_fcf = max(fcf_base * 0.50, fcf_base - interest_deduct)
    r = max(rf + 0.05, 0.085) if quality_tier == "FORTRESS" else max(rf + 0.055, 0.095)

    if mode == "combs_15x":
        # Filter 1 (95% 5Y non-decline floor on Owner FCF)
        if len(win) >= 5:
            med_first3 = float(statistics.median([x["owner_fcf"] for x in win[:3]]))
            med_last3 = float(statistics.median([x["owner_fcf"] for x in win[-3:]]))
            if med_first3 > 0.0 and med_last3 < 0.95 * med_first3:
                if "RED_5Y_NO_GROWTH" not in red_flags:
                    red_flags.append("RED_5Y_NO_GROWTH")
        # Filter 2 (>50% prob of 5Y FCF/Share CAGR >= 7%; zero buyback/margin-bonus credit on leveraged M&A balance sheets)
        cap_15x_total = 15.0 * e_op_fcf + nfa_conserv
        bb_yield_15x = _clamp(ttm_bb / max(cap_15x_total, 1e-6), 0.0, 0.06)
        leveraged_ma_cannibal = (
            owner_fcf_3y > 0.0
            and (total_debt / owner_fcf_3y > 2.8)
            and (gw_intang / owner_fcf_3y > 2.0)
        )
        if leveraged_ma_cannibal:
            eff_ps_cagr = min(total_org_cagr, max(0.0, rev_cagr or 0.0))
        else:
            eff_ps_cagr = max(fcf_ps_cagr, total_org_cagr + bb_yield_15x)
        result["metrics"]["eff_ps_cagr"] = round(eff_ps_cagr, 4)
        if eff_ps_cagr < 0.07:
            if "RED_COMBS_UNDER_7PCT" not in red_flags:
                red_flags.append("RED_COMBS_UNDER_7PCT")
        qualified = len(red_flags) == 0
        result["qualified"] = qualified
        if not qualified:
            quality_tier = "REJECT"
            result["quality_tier"] = quality_tier
        # Filter 3 (Operating EV / Owner FCF <= 15x hard ceiling on cycle-normalized Owner FCF margin, zero DCF terminal assumptions)
        e_op_c = e_op_fcf
        v_stay_ps = (12.0 * e_op_c + nfa_conserv) / shares
        heavy_buy_line = v_stay_ps if quality_tier == "FORTRESS" else (0.95 * v_stay_ps)
        stall_decay = (
            len(win) >= 4
            and win[-4]["revenue"] > 0.0
            and win[-1]["revenue"] > 0.0
            and ((win[-1]["revenue"] / win[-4]["revenue"]) ** (1.0 / 3.0) - 1.0 < 0.025)
            and ttm_rev > 0.0
            and (ttm_op / ttm_rev) < (win[-4]["operating_profit"] / win[-4]["revenue"])
        )
        buy_mult = 10.0 if stall_decay else (15.0 if quality_tier == "FORTRESS" else 13.5)
        fair_buy_line = (buy_mult * e_op_c + nfa_conserv) / shares
        sell_line = ((30.0 * e_op_c + nfa_conserv) / shares) if quality_tier == "FORTRESS" else ((25.0 * e_op_c + nfa_conserv) / shares)
        v_dcf_neutral_ps = fair_buy_line
    else:
        # V_stay: zero-growth FCF perpetuity + conservative net cash & non-cash equity investments
        v_stay_total = (e_op_fcf / r) + nfa_conserv
        v_stay_ps = v_stay_total / shares
        heavy_buy_line = v_stay_ps if quality_tier == "FORTRESS" else 0.90 * v_stay_ps

        # V_comp: conservative 5Y per-share FCF DCF, capping prepaid growth share alpha
        g2 = min(0.025, r - 0.04)
        v_dcf_op = _dcf_two_stage_total(e_op_fcf, g_org, g2, r, years=5)
        v_dcf_neutral_ps = (v_dcf_op + nfa_conserv) / shares
        growth_layer_ps = max(0.0, v_dcf_neutral_ps - v_stay_ps)
        alpha = 0.65 if quality_tier == "FORTRESS" else 0.25
        fair_buy_line = max(heavy_buy_line, v_stay_ps + alpha * growth_layer_ps)

        # V_mania: R4 3-year FCF total-return hurdle trim anchor + floor + bubble PE cap
        min_payout = 0.65 if quality_tier == "FORTRESS" else 0.50
        payout_fcf = _clamp(max((ttm_div + ttm_bb) / fcf_base, min_payout), 0.50, 0.95)
        fcf_y3 = e_op_fcf * ((1.0 + g_org) ** 3)
        v3_op = _dcf_two_stage_total(fcf_y3, min(g_org * 0.70, 0.09), g2, r, years=5)
        cum_ret_3y = sum(e_op_fcf * ((1.0 + g_org) ** t) * payout_fcf for t in (1, 2, 3))
        hurdle = max(rf + 0.02, 0.04)
        p_irr_ps = ((v3_op + cum_ret_3y) / ((1.0 + hurdle) ** 3) + nfa_conserv) / shares
        m_floor = 1.40 if quality_tier == "FORTRESS" else 1.25
        floor_ps = max(v_stay_ps, v_dcf_neutral_ps) * m_floor
        bubble_cap_ps = 45.0 * (e_op_fcf / shares) + (nfa_conserv / shares)
        sell_line = min(max(p_irr_ps, floor_ps), max(floor_ps, bubble_cap_ps))
        if not math.isfinite(sell_line) or sell_line <= 0:
            sell_line = max(v_stay_ps, v_dcf_neutral_ps) * m_floor

    result.update({
        "r": round(r, 4),
        "g_org": round(g_org, 4),
        "e_op_fcf": round(e_op_fcf, 4),
        "v_stay_ps": round(v_stay_ps, 4),
        "v_dcf_neutral_ps": round(v_dcf_neutral_ps, 4),
        "heavy_buy_line": round(heavy_buy_line, 4),
        "fair_buy_line": round(fair_buy_line, 4),
        "sell_line": round(sell_line, 4),
    })
    return result
