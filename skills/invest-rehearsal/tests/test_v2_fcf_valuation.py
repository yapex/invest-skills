"""Offline unit tests for V2 FCF-first three-tier valuation and backtest engine."""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = TESTS_DIR.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
VALUATION_SCRIPTS = SKILL_DIR.parent / "valuation" / "scripts"

for _p in (str(SCRIPTS_DIR), str(VALUATION_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pit_cn_hk_data  # noqa: E402
import v2_fcf_valuation  # noqa: E402
import val_backtest  # noqa: E402


def _make_fy_history(
    years: int = 8,
    *,
    rev_start: float = 100.0,
    rev_growth: float = 0.08,
    ni_margin: float = 0.20,
    ocf_to_ni: float = 1.15,
    capex_to_ocf: float = 0.15,
    equity_val: float = 60.0,
    debt_val: float = 10.0,
    cash_val: float = 30.0,
    overrides: dict[int, dict] | None = None,
) -> list[dict]:
    rows = []
    overrides = overrides or {}
    for idx in range(years):
        fy = 2022 - years + idx
        rev = rev_start * ((1.0 + rev_growth) ** idx)
        ni = rev * ni_margin
        ocf = ni * ocf_to_ni
        capex = abs(ocf) * capex_to_ocf
        row = {
            "fy": fy,
            "period_end": f"{fy}-12-31",
            "filed": f"{fy + 1}-03-15",
            "revenue": round(rev, 4),
            "operating_profit": round(ni * 1.25, 4),
            "net_income": round(ni, 4),
            "ocf": round(ocf, 4),
            "capex": round(capex, 4),
            "fcf": round(ocf - capex, 4),
            "equity": round(equity_val, 4),
            "total_debt": round(debt_val, 4),
            "broad_cash": round(cash_val, 4),
        }
        if idx in overrides:
            row.update(overrides[idx])
            if "fcf" not in overrides[idx]:
                row["fcf"] = round(row["ocf"] - row["capex"], 4)
        rows.append(row)
    return rows


def _make_v2_checkpoint(
    filed_date: str = "2022-03-20",
    *,
    fy_history: list[dict] | None = None,
    ttm_rev: float | None = None,
    ttm_op: float | None = None,
    ttm_ni: float | None = None,
    ttm_ocf: float | None = None,
    ttm_capex: float | None = None,
    ttm_int: float = 0.5,
    ttm_div: float = 10.0,
    ttm_bb: float = 5.0,
    shares: float = 10.0,
    cash_eq: float = 50.0,
    st_inv: float = 0.0,
    lt_sec: float = 0.0,
    lt_inv: float = 0.0,
    total_debt: float = 10.0,
    total_assets: float = 160.0,
    total_liabilities: float = 60.0,
    total_equity: float = 100.0,
    goodwill: float = 0.0,
    intangibles: float = 0.0,
    ca: float = 80.0,
    cl: float = 30.0,
    rf_10y: float = 0.03,
) -> dict:
    hist = fy_history if fy_history is not None else _make_fy_history(8)
    last = hist[-1] if hist else {"revenue": 100.0, "operating_profit": 25.0, "net_income": 20.0, "ocf": 23.0, "capex": 3.5, "fcf": 19.5}
    ocf_v = last["ocf"] if ttm_ocf is None else ttm_ocf
    cap_v = last["capex"] if ttm_capex is None else ttm_capex
    return {
        "filed_date": filed_date,
        "period_end": filed_date,
        "max_filed": filed_date,
        "rf_10y": rf_10y,
        "ttm_ni_missing": False,
        "financials": {
            "ttm_revenue": last["revenue"] if ttm_rev is None else ttm_rev,
            "ttm_operating_profit": last["operating_profit"] if ttm_op is None else ttm_op,
            "ttm_net_income": last["net_income"] if ttm_ni is None else ttm_ni,
            "ttm_ocf": ocf_v,
            "ttm_capex": cap_v,
            "ttm_fcf": round(ocf_v - cap_v, 4),
            "ttm_interest_expense": ttm_int,
            "ttm_dividends": ttm_div,
            "ttm_buybacks": ttm_bb,
            "total_shares": shares,
            "cash_and_equivalents": cash_eq,
            "short_term_investments": st_inv,
            "long_term_marketable_securities": lt_sec,
            "long_term_investments": lt_inv,
            "cash_includes_st": False,
            "short_term_debt": 0.0,
            "long_term_debt": total_debt,
            "total_debt": total_debt,
            "total_assets": total_assets,
            "total_liabilities": total_liabilities,
            "total_equity": total_equity,
            "goodwill": goodwill,
            "intangibles": intangibles,
            "current_assets": ca,
            "current_liabilities": cl,
        },
        "fy_history": hist,
    }


def _make_daily_bars(
    start: str,
    n_days: int,
    *,
    px_fn=None,
    rf_10y: float = 0.03,
    cash_rf: float = 0.015,
) -> list[dict]:
    d0 = date.fromisoformat(start)
    cur = d0
    bars = []
    while len(bars) < n_days:
        if cur.weekday() < 5:
            i = len(bars)
            px = float(px_fn(i)) if px_fn else 20.0
            bars.append({
                "date": cur.isoformat(),
                "unadj_close": px,
                "adj_close": px,
                "split_ratio": 1.0,
                "rf_10y": rf_10y,
                "cash_rf": cash_rf,
                "tier2_tr": 1000.0 * ((1.0 + 0.08) ** (i / 252.0)),
                "fx_to_base": 1.0,
            })
        cur += timedelta(days=1)
    return bars


def test_gate0_rejects_unproven_track_record_under_5_fys():
    cp = _make_v2_checkpoint(fy_history=_make_fy_history(4))
    ev = v2_fcf_valuation.evaluate_v2_checkpoint(cp)
    assert ev["qualified"] is False
    assert "RED_UNPROVEN" in ev["red_flags"]


def test_gate0_rejects_fragile_debt_and_goodwill_bomb_but_passes_buyback_cannibal():
    # High net debt / FCF_3Y > 3.5 -> rejected
    cp_debt = _make_v2_checkpoint(
        fy_history=_make_fy_history(8, rev_start=100.0, ni_margin=0.20, ocf_to_ni=1.0, capex_to_ocf=0.10),
        cash_eq=10.0,
        total_debt=220.0,
        total_assets=400.0,
        total_liabilities=280.0,
        total_equity=120.0,
        ttm_int=12.0,
    )
    ev_debt = v2_fcf_valuation.evaluate_v2_checkpoint(cp_debt)
    assert ev_debt["qualified"] is False
    assert "RED_FRAGILE_DEBT" in ev_debt["red_flags"]

    # High goodwill + intangibles > 0.85 * equity with net_debt / fcf_3y > 2.0 -> rejected
    cp_gw = _make_v2_checkpoint(
        fy_history=_make_fy_history(8, rev_start=100.0, ni_margin=0.20, ocf_to_ni=1.0, capex_to_ocf=0.10),
        cash_eq=5.0,
        total_debt=90.0,
        total_assets=250.0,
        total_liabilities=130.0,
        total_equity=120.0,
        goodwill=80.0,
        intangibles=40.0,
        ttm_int=3.0,
    )
    ev_gw = v2_fcf_valuation.evaluate_v2_checkpoint(cp_gw)
    assert ev_gw["qualified"] is False
    assert "RED_FRAGILE_DEBT" in ev_gw["red_flags"]

    # Buyback cannibal: negative accounting equity, strong FCF, low net debt, low CapEx -> FORTRESS!
    hist_can = _make_fy_history(
        8,
        rev_start=100.0,
        rev_growth=0.06,
        ni_margin=0.20,
        ocf_to_ni=1.10,
        capex_to_ocf=0.08,
        equity_val=-15.0,
        debt_val=25.0,
        cash_val=5.0,
    )
    cp_can = _make_v2_checkpoint(
        fy_history=hist_can,
        cash_eq=5.0,
        total_debt=25.0,
        total_assets=60.0,
        total_liabilities=75.0,
        total_equity=-15.0,
        ttm_int=1.0,
    )
    ev_can = v2_fcf_valuation.evaluate_v2_checkpoint(cp_can)
    assert ev_can["qualified"] is True
    assert ev_can["moat_status"] == "INTACT"
    assert ev_can["quality_tier"] == "FORTRESS"


def test_gate0_rejects_poor_fcf_conversion_heavy_capex_and_commodity_cyclical_crash():
    # Case A1: Poor FCF conversion (sum_fcf / sum_ni < 0.55)
    cp_poor_conv = _make_v2_checkpoint(
        fy_history=_make_fy_history(8, ocf_to_ni=0.80, capex_to_ocf=0.45),
    )
    ev_a1 = v2_fcf_valuation.evaluate_v2_checkpoint(cp_poor_conv)
    assert ev_a1["qualified"] is False
    assert "RED_POOR_FCF" in ev_a1["red_flags"]

    # Case A2: Heavy CapEx (> 60% of OCF)
    cp_heavy_cap = _make_v2_checkpoint(
        fy_history=_make_fy_history(8, ocf_to_ni=1.80, capex_to_ocf=0.68),
    )
    ev_a2 = v2_fcf_valuation.evaluate_v2_checkpoint(cp_heavy_cap)
    assert ev_a2["qualified"] is False
    assert "RED_POOR_FCF" in ev_a2["red_flags"]

    # Case A3: >= 2 negative-FCF years
    cp_neg = _make_v2_checkpoint(
        fy_history=_make_fy_history(8, overrides={2: {"ocf": 5.0, "capex": 12.0}, 5: {"ocf": 3.0, "capex": 9.0}}),
    )
    ev_a3 = v2_fcf_valuation.evaluate_v2_checkpoint(cp_neg)
    assert ev_a3["qualified"] is False
    assert "RED_POOR_FCF" in ev_a3["red_flags"]

    # Case B: Option A commodity/blind-box crash (revenue drops > 30% below prior FY peak)
    hist_cyc = _make_fy_history(8, rev_start=100.0, rev_growth=0.05)
    hist_cyc[4]["revenue"] = hist_cyc[3]["revenue"] * 0.65
    cp_cyc = _make_v2_checkpoint(fy_history=hist_cyc)
    ev_b = v2_fcf_valuation.evaluate_v2_checkpoint(cp_cyc)
    assert ev_b["qualified"] is False
    assert "RED_CYCLICAL_OR_BLIND_BOX" in ev_b["red_flags"]

    # Case C: High-turnover low-margin warehouse compounder (FCF/Rev ~2% but ROIC ~18%) -> QUALIFIED
    hist_retail = _make_fy_history(
        8,
        rev_start=1000.0,
        rev_growth=0.07,
        ni_margin=0.025,
        ocf_to_ni=1.70,
        capex_to_ocf=0.52,
        equity_val=110.0,
        debt_val=20.0,
        cash_val=45.0,
    )
    cp_retail = _make_v2_checkpoint(
        fy_history=hist_retail,
        cash_eq=45.0,
        total_debt=20.0,
        total_assets=400.0,
        total_liabilities=290.0,
        total_equity=110.0,
    )
    ev_c = v2_fcf_valuation.evaluate_v2_checkpoint(cp_retail)
    assert ev_c["qualified"] is True
    assert ev_c["moat_status"] == "INTACT"


def test_gate1_detects_active_moat_erosion_and_triggers_full_exit_in_v2_simulation():
    base_hist = _make_fy_history(8, rev_start=100.0, rev_growth=0.08, ni_margin=0.20, ocf_to_ni=1.15, capex_to_ocf=0.12)
    probe_cp = _make_v2_checkpoint("2022-01-03", fy_history=base_hist)
    ev0 = v2_fcf_valuation.evaluate_v2_checkpoint(probe_cp)
    assert ev0["qualified"] is True and ev0["quality_tier"] == "FORTRESS"
    buy_px = ev0["heavy_buy_line"] * 0.85

    # Deteriorated checkpoint: revenue < 0.85 * peak_5y_rev AND fcf_power < 0.80 * peak_5y_fcf
    peak_rev = max(r["revenue"] for r in base_hist[-5:])
    peak_fcf = max(r["fcf"] for r in base_hist[-5:])
    broken_hist = [dict(r) for r in base_hist]
    broken_hist[-2]["ocf"] = peak_fcf * 0.70
    broken_hist[-2]["capex"] = 0.0
    broken_hist[-2]["fcf"] = peak_fcf * 0.70
    broken_hist[-1]["revenue"] = peak_rev * 0.78
    broken_hist[-1]["ocf"] = peak_fcf * 0.65
    broken_hist[-1]["capex"] = 0.0
    broken_hist[-1]["fcf"] = peak_fcf * 0.65

    bars = _make_daily_bars("2022-01-03", 120, px_fn=lambda i: buy_px)
    cps = [
        _make_v2_checkpoint(bars[0]["date"], fy_history=base_hist),
        _make_v2_checkpoint(bars[25]["date"], fy_history=base_hist),
        _make_v2_checkpoint(
            bars[50]["date"],
            fy_history=broken_hist,
            ttm_rev=peak_rev * 0.75,
            ttm_ocf=peak_fcf * 0.60,
            ttm_capex=0.0,
        ),
        _make_v2_checkpoint(
            bars[75]["date"],
            fy_history=broken_hist,
            ttm_rev=peak_rev * 0.72,
            ttm_ocf=peak_fcf * 0.55,
            ttm_capex=0.0,
        ),
    ]
    meta = {
        "symbol": "usSYN",
        "company": "Synthetic Co",
        "group": "A_quality",
        "risk_tier": "core",
        "certainty_tier": "high",
        "market": "us",
        "filings_per_year": 4,
    }
    res = val_backtest.simulate_single_stock_v2(meta, bars, cps)
    assert res["moat_broken_exits"] >= 1
    assert res["mode_a"]["final_deployed_pct"] == 0.0
    assert res["mode_b"]["final_deployed_pct"] == 0.0
    assert any(t["side"] == "SELL_MOAT_BROKEN" for t in res["mode_a"]["trades"])
    assert any(t["side"] == "SELL_MOAT_BROKEN" for t in res["mode_b"]["trades"])


def test_v2_fcf_valuation_anchors_v_stay_v_comp_and_core50_mania_trim():
    hist = _make_fy_history(8, rev_start=100.0, rev_growth=0.10, ni_margin=0.22, ocf_to_ni=1.15, capex_to_ocf=0.10, equity_val=80.0, debt_val=5.0, cash_val=80.0)
    cp = _make_v2_checkpoint(
        "2022-01-03",
        fy_history=hist,
        cash_eq=80.0,
        lt_inv=20.0,
        total_debt=5.0,
        total_assets=180.0,
        total_liabilities=40.0,
        total_equity=140.0,
        ca=100.0,
        cl=20.0,
        shares=10.0,
        rf_10y=0.03,
    )
    ev = v2_fcf_valuation.evaluate_v2_checkpoint(cp)
    assert ev["qualified"] is True
    assert ev["quality_tier"] == "FORTRESS"
    assert ev["heavy_buy_line"] == pytest.approx(ev["v_stay_ps"], rel=1e-6)
    assert ev["v_stay_ps"] <= ev["fair_buy_line"] < ev["v_dcf_neutral_ps"]
    assert ev["sell_line"] > ev["fair_buy_line"]

    # Confirm non-cash lt_inv adds 70% haircut conservatively into nfa_conserv
    cp_no_lt = _make_v2_checkpoint(
        "2022-01-03",
        fy_history=hist,
        cash_eq=80.0,
        lt_inv=0.0,
        total_debt=5.0,
        total_assets=160.0,
        total_liabilities=40.0,
        total_equity=120.0,
        ca=100.0,
        cl=20.0,
        shares=10.0,
        rf_10y=0.03,
    )
    ev_no_lt = v2_fcf_valuation.evaluate_v2_checkpoint(cp_no_lt)
    assert (ev["v_stay_ps"] - ev_no_lt["v_stay_ps"]) == pytest.approx(1.40, abs=1e-3)

    # Mania surge past 1.50 * sell_line on FORTRESS retains 50% core floor
    heavy_px = ev["heavy_buy_line"] * 0.85
    mania_px = ev["sell_line"] * 1.60
    bars = _make_daily_bars("2022-01-03", 90, px_fn=lambda i: heavy_px if i < 45 else mania_px)
    cps = [_make_v2_checkpoint(bars[idx * 10]["date"], fy_history=hist, cash_eq=80.0, lt_inv=20.0, total_debt=5.0, shares=10.0, rf_10y=0.03) for idx in range(5)]
    meta = {
        "symbol": "usFOR",
        "company": "Fortress Co",
        "group": "A_quality",
        "risk_tier": "core",
        "certainty_tier": "normal",  # deliberately opposite static tag to prove V2 ignores static labels!
        "market": "us",
        "filings_per_year": 4,
    }
    res = val_backtest.simulate_single_stock_v2(meta, bars, cps)
    assert res["mode_b"]["sell_events"] == 4
    assert res["mode_b"]["final_bullets_pct"] == pytest.approx(50.0, abs=1e-3)


def test_pit_checkpoint_v4_enrichment_preserves_zero_leak_for_cn_hk_interim_missing_cf():
    cn10y = [("2014-01-01", 0.04), ("2015-01-01", 0.035), ("2016-01-01", 0.03)]
    # HK quarterly reporter where Q1 2016 income row has NO corresponding Q1 cashflow row
    hk_tables = {
        "income": [
            {"_date": "2014-12-31", "ReportType": "年报", "InfoPublDate": "2015-03-20", "OperatingIncome": 200e8, "OperatingProfit": 55e8, "ProfitToShareholders": 40e8, "BasicEPS": 4.0, "FinancialCost": 2e8},
            {"_date": "2015-06-30", "ReportType": "中报", "InfoPublDate": "2015-08-20", "OperatingIncome": 110e8, "OperatingProfit": 30e8, "ProfitToShareholders": 22e8, "BasicEPS": 2.2, "FinancialCost": 1e8},
            {"_date": "2015-12-31", "ReportType": "年报", "InfoPublDate": "2016-03-22", "OperatingIncome": 240e8, "OperatingProfit": 66e8, "ProfitToShareholders": 50e8, "BasicEPS": 5.0, "FinancialCost": 2.5e8},
            {"_date": "2016-03-31", "ReportType": "第一季度", "InfoPublDate": "2016-05-15", "OperatingIncome": 70e8, "OperatingProfit": 20e8, "ProfitToShareholders": 14e8, "BasicEPS": 1.4, "FinancialCost": 0.6e8},
            {"_date": "2016-06-30", "ReportType": "中报", "InfoPublDate": "2016-08-18", "OperatingIncome": 130e8, "OperatingProfit": 38e8, "ProfitToShareholders": 28e8, "BasicEPS": 2.8, "FinancialCost": 1.2e8},
        ],
        "balance": [
            {"_date": "2014-12-31", "ReportType": "年报", "InfoPublDate": "2015-03-20", "Cash": 60e8, "LongTermLoan": 10e8, "TotalAssets": 300e8, "TotalLiability": 90e8, "SeWithoutMinority": 200e8, "Goodwill": 15e8, "IntangibleAssets": 10e8, "TotalCurrentAssets": 100e8, "TotalCurrentLiability": 30e8},
            {"_date": "2015-12-31", "ReportType": "年报", "InfoPublDate": "2016-03-22", "Cash": 80e8, "LongTermLoan": 12e8, "TotalAssets": 340e8, "TotalLiability": 95e8, "SeWithoutMinority": 235e8, "Goodwill": 15e8, "IntangibleAssets": 12e8, "TotalCurrentAssets": 120e8, "TotalCurrentLiability": 32e8},
        ],
        "cashflow": [
            {"_date": "2014-12-31", "ReportType": "年报", "InfoPublDate": "2015-03-20", "CFO": 48e8, "Purcapitalassents": 8e8},
            {"_date": "2015-06-30", "ReportType": "中报", "InfoPublDate": "2015-08-20", "CFO": 26e8, "Purcapitalassents": 4e8},
            {"_date": "2015-12-31", "ReportType": "年报", "InfoPublDate": "2016-03-22", "CFO": 60e8, "Purcapitalassents": 10e8},
            # Future H1 cashflow filed 2016-08-18 must NOT leak into Q1 2016-05-15 checkpoint!
            {"_date": "2016-06-30", "ReportType": "中报", "InfoPublDate": "2016-08-18", "CFO": 999e8, "Purcapitalassents": 1e8},
        ],
    }
    cps = pit_cn_hk_data.extract_cn_hk_checkpoints(
        market="hk",
        westock_tables=hk_tables,
        cn10y_pts=cn10y,
        yahoo_divs=[],
        splits_by_date={},
        start_date="2015-01-01",
        end_date="2016-06-30",
        filings_per_year=4,
    )
    q1_cp = [c for c in cps if c["period_end"] == "2016-03-31"][0]
    assert q1_cp["max_filed"] <= q1_cp["filed_date"]
    fin = q1_cp["financials"]
    assert fin["ttm_ocf"] == pytest.approx(60.0)
    assert fin["ttm_capex"] == pytest.approx(10.0)
    assert fin["ttm_fcf"] == pytest.approx(50.0)
    assert fin["total_equity"] == pytest.approx(235.0)
    assert fin["goodwill"] == pytest.approx(15.0)
    assert fin["intangibles"] == pytest.approx(12.0)
    assert len(q1_cp["fy_history"]) == 2
    assert q1_cp["fy_history"][-1]["fcf"] == pytest.approx(50.0)


def test_per_share_fcf_cagr_rewards_buyback_shrink_and_penalizes_dilution():
    base_hist = _make_fy_history(8, rev_start=100.0, rev_growth=0.05, ni_margin=0.20, ocf_to_ni=1.10, capex_to_ocf=0.10)
    shrink_hist = [dict(r, shares_norm=round(10.0 * (0.95 ** i), 4)) for i, r in enumerate(base_hist)]
    dilute_hist = [dict(r, shares_norm=round(10.0 * (1.05 ** i), 4)) for i, r in enumerate(base_hist)]

    ev_sh = v2_fcf_valuation.evaluate_v2_checkpoint(_make_v2_checkpoint(fy_history=shrink_hist, shares=6.98))
    ev_di = v2_fcf_valuation.evaluate_v2_checkpoint(_make_v2_checkpoint(fy_history=dilute_hist, shares=14.07))
    assert ev_sh["metrics"]["share_shrink_cagr"] > 0.04
    assert ev_di["metrics"]["share_shrink_cagr"] < -0.04
    assert ev_sh["metrics"]["fcf_ps_cagr"] > ev_di["metrics"]["fcf_ps_cagr"] + 0.08
    assert ev_sh["g_org"] > ev_di["g_org"]


def test_combs_15x_mode_enforces_7pct_per_share_gate_and_15x_ceiling():
    # Slow 4% business with NO buybacks -> rejected under Combs >= 7% per-share FCF gate
    slow_hist = _make_fy_history(8, rev_start=100.0, rev_growth=0.04, ni_margin=0.20, ocf_to_ni=1.10, capex_to_ocf=0.10)
    slow_sh = [dict(r, shares_norm=10.0) for r in slow_hist]
    ev_slow = v2_fcf_valuation.evaluate_v2_checkpoint(
        _make_v2_checkpoint(fy_history=slow_sh, ttm_bb=0.0, shares=10.0, cash_eq=0.0, total_debt=0.0),
        mode="combs_15x",
    )
    assert ev_slow["qualified"] is False
    assert "RED_COMBS_UNDER_7PCT" in ev_slow["red_flags"]

    # Same 4% business WITH 4% annual share shrink (cannibal) -> passes >= 7% & hits exact 12x / 15x FCF cap!
    can_sh = [dict(r, shares_norm=round(10.0 * (0.96 ** i), 4)) for i, r in enumerate(slow_hist)]
    cp_can = _make_v2_checkpoint(
        fy_history=can_sh,
        ttm_bb=12.0,
        shares=10.0,
        cash_eq=50.0,
        total_debt=0.0,
        ca=60.0,
        cl=10.0,
        rf_10y=0.03,
    )
    ev_can = v2_fcf_valuation.evaluate_v2_checkpoint(cp_can, mode="combs_15x")
    assert ev_can["qualified"] is True
    assert ev_can["quality_tier"] == "FORTRESS"
    nfa_ps = ev_can["metrics"]["nfa_conserv"] / 10.0
    e_op_ps = ev_can["e_op_fcf"] / 10.0
    assert ev_can["heavy_buy_line"] == pytest.approx(12.0 * e_op_ps + nfa_ps, rel=1e-3)
    assert ev_can["fair_buy_line"] == pytest.approx(15.0 * e_op_ps + nfa_ps, rel=1e-3)
    assert ev_can["sell_line"] == pytest.approx(30.0 * e_op_ps + nfa_ps, rel=1e-3)


def test_v2_fcf_valuation_standalone_sys_path_resolution():
    expected = Path(v2_fcf_valuation.__file__).resolve().parent.parent.parent / "valuation" / "scripts"
    assert v2_fcf_valuation.VALUATION_SCRIPTS == expected
    assert expected.is_dir()


def test_v21_anti_false_kill_preserves_10y_cycle_defense():
    # Subcase A: 1-year non-operating GAAP tax/settlement NI drop with steady rev/OP/FCF -> NOT cyclical
    hist_tax = _make_fy_history(8, rev_start=100.0, rev_growth=0.06, ni_margin=0.20, ocf_to_ni=1.10, capex_to_ocf=0.10)
    pk_ni_prev = hist_tax[4]["net_income"]
    hist_tax[5]["net_income"] = round(pk_ni_prev * 0.20, 4)  # positive but 80% drop due to one-off tax charge
    # Keep revenue, operating_profit, and FCF steady (>= 85% of prior peak)
    ev_tax = v2_fcf_valuation.evaluate_v2_checkpoint(_make_v2_checkpoint(fy_history=hist_tax))
    assert ev_tax["qualified"] is True
    assert "RED_CYCLICAL_OR_BLIND_BOX" not in ev_tax["red_flags"]

    # Subcase B: 10Y cycle memory catches real crash 8Y ago (year index 1 of 10), plus any full-year loss
    hist_10_rev = _make_fy_history(10, rev_start=100.0, rev_growth=0.06)
    hist_10_rev[1]["revenue"] = round(hist_10_rev[0]["revenue"] * 0.60, 4)
    ev_10_rev = v2_fcf_valuation.evaluate_v2_checkpoint(_make_v2_checkpoint(fy_history=hist_10_rev))
    assert ev_10_rev["qualified"] is False
    assert "RED_CYCLICAL_OR_BLIND_BOX" in ev_10_rev["red_flags"]

    hist_10_loss = _make_fy_history(10, rev_start=100.0, rev_growth=0.06)
    hist_10_loss[1]["net_income"] = -5.0
    ev_10_loss = v2_fcf_valuation.evaluate_v2_checkpoint(_make_v2_checkpoint(fy_history=hist_10_loss))
    assert ev_10_loss["qualified"] is False
    assert "RED_CYCLICAL_OR_BLIND_BOX" in ev_10_loss["red_flags"]

    # Subcase C: High-ROIC growing-FCF buyback shrinker (tl/ta > 0.78, 2.0 < nd/fcf <= 3.2, gw+int <= 3.5*fcf)
    hist_hc = _make_fy_history(
        8, rev_start=100.0, rev_growth=0.08, ni_margin=0.25, ocf_to_ni=1.10, capex_to_ocf=0.08,
        equity_val=40.0, debt_val=95.0, cash_val=15.0,
    )
    fcf_3y_est = hist_hc[-2]["fcf"]
    # Choose net_debt ~ 2.6 * fcf_3y (strictly in (2.0, 3.2]) and gw+int <= 3.5 * fcf_3y (> 0.85 * equity)
    td_c = round(15.0 + 2.6 * fcf_3y_est, 4)
    cp_hc_ok = _make_v2_checkpoint(
        fy_history=hist_hc,
        cash_eq=15.0,
        total_debt=td_c,
        total_assets=180.0,
        total_liabilities=145.0,  # tl/ta = 0.806 > 0.78
        total_equity=35.0,
        goodwill=30.0,
        intangibles=10.0,  # 40 > 0.85*35=29.75, and 40 <= 4.0*fcf_3y
        ttm_ocf=hist_hc[-1]["ocf"] * 1.05,
        ttm_capex=hist_hc[-1]["capex"],
        ttm_int=2.0,
    )
    ev_hc_ok = v2_fcf_valuation.evaluate_v2_checkpoint(cp_hc_ok)
    assert "RED_FRAGILE_DEBT" not in ev_hc_ok["red_flags"]

    cp_hc_bad = _make_v2_checkpoint(
        fy_history=hist_hc,
        cash_eq=15.0,
        total_debt=td_c,
        total_assets=180.0,
        total_liabilities=145.0,
        total_equity=35.0,
        goodwill=30.0,
        intangibles=10.0,
        ttm_ocf=fcf_3y_est * 0.80,  # shrinking FCF < 0.90 * fcf_3y
        ttm_capex=0.0,
        ttm_int=2.0,
    )
    ev_hc_bad = v2_fcf_valuation.evaluate_v2_checkpoint(cp_hc_bad)
    assert "RED_FRAGILE_DEBT" in ev_hc_bad["red_flags"]

    # Subcase D1: Early expansion negative FCF (indices 0,1 only) followed by 6 positive years -> FORTRESS
    hist_exp = _make_fy_history(
        8, rev_start=100.0, rev_growth=0.08, ni_margin=0.22, ocf_to_ni=1.15, capex_to_ocf=0.10,
        equity_val=50.0, debt_val=0.0, cash_val=60.0,
        overrides={
            0: {"ocf": 20.0, "capex": 22.0},  # slight expansion -2.0
            1: {"ocf": 22.0, "capex": 23.0},  # slight expansion -1.0
        },
    )
    cp_exp = _make_v2_checkpoint(fy_history=hist_exp, cash_eq=60.0, total_debt=0.0, ca=80.0, cl=20.0)
    ev_exp = v2_fcf_valuation.evaluate_v2_checkpoint(cp_exp)
    assert ev_exp["qualified"] is True
    assert ev_exp["quality_tier"] == "FORTRESS"

    # Subcase D2: Net-cash destocking trough with operating profit stabilizing >= win[-2] -> NOT BROKEN
    hist_ds = _make_fy_history(
        8, rev_start=100.0, rev_growth=0.06, ni_margin=0.20, ocf_to_ni=1.15, capex_to_ocf=0.10,
        equity_val=60.0, debt_val=0.0, cash_val=80.0,
    )
    pk5_rev = max(r["revenue"] for r in hist_ds[-5:])
    pk5_fcf = max(r["fcf"] for r in hist_ds[-5:])
    # One-off destocking collection spike in win[-3] pushes peak_5y_fcf higher;
    # win[-2] and win[-1] already reflect the ~15% destocking revenue dip and TTM stabilizes.
    hist_ds[-3]["ocf"] = round(pk5_fcf * 1.35 + hist_ds[-3]["capex"], 4)
    hist_ds[-3]["fcf"] = round(pk5_fcf * 1.35, 4)
    new_pk5_fcf = max(r["fcf"] for r in hist_ds[-5:])
    hist_ds[-2]["revenue"] = round(pk5_rev * 0.85, 4)
    hist_ds[-2]["ocf"] = round(new_pk5_fcf * 0.72 + hist_ds[-2]["capex"], 4)
    hist_ds[-2]["fcf"] = round(new_pk5_fcf * 0.72, 4)
    hist_ds[-1]["revenue"] = round(pk5_rev * 0.84, 4)
    hist_ds[-1]["ocf"] = round(new_pk5_fcf * 0.72 + hist_ds[-1]["capex"], 4)
    hist_ds[-1]["fcf"] = round(new_pk5_fcf * 0.72, 4)
    cp_ds = _make_v2_checkpoint(
        fy_history=hist_ds,
        ttm_rev=round(pk5_rev * 0.84, 4),
        ttm_op=round(hist_ds[-2]["operating_profit"] * 1.02, 4),
        ttm_ocf=round(new_pk5_fcf * 0.74, 4),
        ttm_capex=0.0,
        cash_eq=80.0,
        total_debt=0.0,
        ca=90.0,
        cl=20.0,
    )
    ev_ds = v2_fcf_valuation.evaluate_v2_checkpoint(cp_ds)
    assert ev_ds["moat_status"] != "BROKEN"


def test_hk_missing_purcapitalassents_falls_back_to_negative_cfi():
    cn10y = [("2014-01-01", 0.04), ("2015-01-01", 0.035), ("2016-01-01", 0.03)]
    hk_tables = {
        "income": [
            {"_date": "2014-12-31", "ReportType": "年报", "InfoPublDate": "2015-03-20", "OperatingIncome": 300e8, "OperatingProfit": 80e8, "ProfitToShareholders": 60e8, "BasicEPS": 3.0, "FinancialCost": 2e8},
            {"_date": "2015-12-31", "ReportType": "年报", "InfoPublDate": "2016-03-24", "OperatingIncome": 220e8, "OperatingProfit": 30e8, "ProfitToShareholders": 20e8, "BasicEPS": 1.0, "FinancialCost": 2e8},
        ],
        "balance": [
            {"_date": "2014-12-31", "ReportType": "年报", "InfoPublDate": "2015-03-20", "Cash": 50e8, "LongTermLoan": 20e8, "TotalAssets": 400e8, "TotalLiability": 100e8, "SeWithoutMinority": 300e8, "TotalCurrentAssets": 100e8, "TotalCurrentLiability": 40e8},
            {"_date": "2015-12-31", "ReportType": "年报", "InfoPublDate": "2016-03-24", "Cash": 55e8, "LongTermLoan": 20e8, "TotalAssets": 410e8, "TotalLiability": 105e8, "SeWithoutMinority": 305e8, "TotalCurrentAssets": 105e8, "TotalCurrentLiability": 42e8},
        ],
        "cashflow": [
            # Explicit Purcapitalassents == 0 must stay 0.0 even when CFI is negative
            {"_date": "2014-12-31", "ReportType": "年报", "InfoPublDate": "2015-03-20", "CFO": 120e8, "Purcapitalassents": 0.0, "CFI": -90e8},
            # Missing Purcapitalassents (None) falls back to min(|CFI|, max(0, CFO))
            {"_date": "2015-12-31", "ReportType": "年报", "InfoPublDate": "2016-03-24", "CFO": 140e8, "Purcapitalassents": None, "CFI": -110e8},
        ],
    }
    cps = pit_cn_hk_data.extract_cn_hk_checkpoints(
        market="hk",
        westock_tables=hk_tables,
        cn10y_pts=cn10y,
        yahoo_divs=[],
        splits_by_date={},
        start_date="2015-01-01",
        end_date="2016-06-30",
        filings_per_year=2,
    )
    fy14 = [c for c in cps if c["period_end"] == "2014-12-31"][0]["financials"]
    fy15 = [c for c in cps if c["period_end"] == "2015-12-31"][0]["financials"]
    assert fy14["ttm_capex"] == pytest.approx(0.0)
    assert fy14["ttm_fcf"] == pytest.approx(120.0)
    assert fy15["ttm_capex"] == pytest.approx(110.0)
    assert fy15["ttm_fcf"] == pytest.approx(30.0)


def test_high_da_zero_debt_cash_cow_passes_while_thin_margin_or_indebted_capex_blocked():
    # High-D&A zero-debt telecom/infra cash cow (op_margin=0.16, ocf/ni=2.5, capex/ocf=0.69, fcf/ni=0.775)
    hist_cow = _make_fy_history(
        years=8, rev_start=100.0, rev_growth=0.03, ni_margin=0.13,
        ocf_to_ni=2.5, capex_to_ocf=0.69,
        equity_val=80.0, debt_val=0.0, cash_val=30.0,
    )
    for r in hist_cow:
        r["operating_profit"] = round(r["revenue"] * 0.16, 4)
    cp_cow = _make_v2_checkpoint(
        fy_history=hist_cow,
        ttm_rev=hist_cow[-1]["revenue"],
        ttm_op=hist_cow[-1]["operating_profit"],
        ttm_ni=hist_cow[-1]["net_income"],
        ttm_ocf=hist_cow[-1]["ocf"],
        ttm_capex=hist_cow[-1]["capex"],
        cash_eq=30.0,
        total_debt=0.0,
        ca=50.0,
        cl=20.0,
    )
    ev_cow = v2_fcf_valuation.evaluate_v2_checkpoint(cp_cow)
    assert ev_cow["qualified"] is True
    assert "RED_POOR_FCF" not in ev_cow["red_flags"]

    # Thin-margin hypermarket with heavy capex must stay RED_POOR_FCF
    hist_thin = _make_fy_history(
        years=8, rev_start=100.0, rev_growth=0.03, ni_margin=0.025,
        ocf_to_ni=2.0, capex_to_ocf=0.68,
        equity_val=25.0, debt_val=0.0, cash_val=10.0,
    )
    for r in hist_thin:
        r["operating_profit"] = round(r["revenue"] * 0.04, 4)
    cp_thin = _make_v2_checkpoint(
        fy_history=hist_thin,
        ttm_rev=hist_thin[-1]["revenue"],
        ttm_op=hist_thin[-1]["operating_profit"],
        ttm_ni=hist_thin[-1]["net_income"],
        ttm_ocf=hist_thin[-1]["ocf"],
        ttm_capex=hist_thin[-1]["capex"],
        cash_eq=10.0,
        total_debt=0.0,
        ca=20.0,
        cl=15.0,
    )
    ev_thin = v2_fcf_valuation.evaluate_v2_checkpoint(cp_thin)
    assert ev_thin["qualified"] is False
    assert "RED_POOR_FCF" in ev_thin["red_flags"]

    # Leveraged heavy-CapEx cyclical (net_debt/fcf_3y > 1.0) must stay RED_POOR_FCF
    hist_lev = _make_fy_history(
        years=8, rev_start=100.0, rev_growth=0.03, ni_margin=0.13,
        ocf_to_ni=2.5, capex_to_ocf=0.68,
        equity_val=80.0, debt_val=55.0, cash_val=10.0,
    )
    for r in hist_lev:
        r["operating_profit"] = round(r["revenue"] * 0.18, 4)
    cp_lev = _make_v2_checkpoint(
        fy_history=hist_lev,
        ttm_rev=hist_lev[-1]["revenue"],
        ttm_op=hist_lev[-1]["operating_profit"],
        ttm_ni=hist_lev[-1]["net_income"],
        ttm_ocf=hist_lev[-1]["ocf"],
        ttm_capex=hist_lev[-1]["capex"],
        cash_eq=10.0,
        total_debt=55.0,
        ca=40.0,
        cl=20.0,
    )
    ev_lev = v2_fcf_valuation.evaluate_v2_checkpoint(cp_lev)
    assert ev_lev["qualified"] is False
    assert "RED_POOR_FCF" in ev_lev["red_flags"]


def test_wc_timing_strong_cumulative_fcf_exempt_while_cash_burners_blocked():
    hist_wc = _make_fy_history(
        years=8, rev_start=100.0, rev_growth=0.04, ni_margin=0.12,
        ocf_to_ni=2.0, capex_to_ocf=0.18,
        equity_val=40.0, debt_val=0.0, cash_val=30.0,
    )
    # 3 working-capital timing negative FCF years (2 in last 5Y), yet 8Y sum FCF/NI > 1.0 & strong recent FCF
    for idx_neg in (0, 3, 4):
        hist_wc[idx_neg]["ocf"] = 1.0
        hist_wc[idx_neg]["capex"] = 2.0
        hist_wc[idx_neg]["fcf"] = -1.0
    for idx_hi in (1, 2, 5, 6, 7):
        hist_wc[idx_hi]["ocf"] = round(hist_wc[idx_hi]["net_income"] * 2.4 + 2.0, 4)
        hist_wc[idx_hi]["capex"] = 2.0
        hist_wc[idx_hi]["fcf"] = round(hist_wc[idx_hi]["net_income"] * 2.4, 4)
    cp_wc = _make_v2_checkpoint(
        fy_history=hist_wc,
        ttm_rev=hist_wc[-1]["revenue"],
        ttm_op=hist_wc[-1]["operating_profit"],
        ttm_ni=hist_wc[-1]["net_income"],
        ttm_ocf=hist_wc[-1]["ocf"],
        ttm_capex=hist_wc[-1]["capex"],
        cash_eq=30.0,
        total_debt=0.0,
        ca=50.0,
        cl=20.0,
    )
    ev_wc = v2_fcf_valuation.evaluate_v2_checkpoint(cp_wc)
    assert ev_wc["qualified"] is True
    assert "RED_POOR_FCF" not in ev_wc["red_flags"]

    # Genuine cash burner (low cumulative FCF/NI + 3 neg FCF yrs) stays blocked
    hist_burn = _make_fy_history(
        years=8, rev_start=100.0, rev_growth=0.04, ni_margin=0.12,
        ocf_to_ni=0.8, capex_to_ocf=0.40,
        equity_val=40.0, debt_val=0.0, cash_val=30.0,
    )
    for idx_neg in (0, 3, 4):
        hist_burn[idx_neg]["ocf"] = 1.0
        hist_burn[idx_neg]["capex"] = 2.0
        hist_burn[idx_neg]["fcf"] = -1.0
    cp_burn = _make_v2_checkpoint(
        fy_history=hist_burn,
        ttm_rev=hist_burn[-1]["revenue"],
        ttm_op=hist_burn[-1]["operating_profit"],
        ttm_ni=hist_burn[-1]["net_income"],
        ttm_ocf=hist_burn[-1]["ocf"],
        ttm_capex=hist_burn[-1]["capex"],
        cash_eq=30.0,
        total_debt=0.0,
        ca=50.0,
        cl=20.0,
    )
    ev_burn = v2_fcf_valuation.evaluate_v2_checkpoint(cp_burn)
    assert ev_burn["qualified"] is False
    assert "RED_POOR_FCF" in ev_burn["red_flags"]


def test_unreported_operating_income_and_noncash_ni_dip_not_false_cyclical_while_gaap_loss_stays_red():
    # 1) Unreported OperatingIncome (op_reported=False / 0.0 while NI > 0) must NOT falsely trigger loss
    hist_op = _make_fy_history(
        years=8, rev_start=100.0, rev_growth=0.04, ni_margin=0.20,
        ocf_to_ni=1.2, capex_to_ocf=0.15,
        equity_val=60.0, debt_val=0.0, cash_val=40.0,
    )
    hist_op[4]["operating_profit"] = 0.0
    hist_op[4]["op_reported"] = False
    cp_op = _make_v2_checkpoint(
        fy_history=hist_op,
        ttm_rev=hist_op[-1]["revenue"],
        ttm_op=hist_op[-1]["operating_profit"],
        ttm_ni=hist_op[-1]["net_income"],
        ttm_ocf=hist_op[-1]["ocf"],
        ttm_capex=hist_op[-1]["capex"],
        cash_eq=40.0,
        total_debt=0.0,
        ca=55.0,
        cl=15.0,
    )
    ev_op = v2_fcf_valuation.evaluate_v2_checkpoint(cp_op)
    assert "RED_CYCLICAL_OR_BLIND_BOX" not in ev_op["red_flags"]

    # 2) Two years with non-cash NI dip (<40% peak) while FCF remains >= 75% peak must NOT trigger severe_ni_years >= 2
    hist_nc = _make_fy_history(
        years=8, rev_start=100.0, rev_growth=0.04, ni_margin=0.20,
        ocf_to_ni=1.2, capex_to_ocf=0.15,
        equity_val=60.0, debt_val=0.0, cash_val=40.0,
    )
    hist_nc[3]["net_income"] = round(hist_nc[2]["net_income"] * 0.25, 4)
    hist_nc[5]["net_income"] = round(hist_nc[4]["net_income"] * 0.25, 4)
    cp_nc = _make_v2_checkpoint(
        fy_history=hist_nc,
        ttm_rev=hist_nc[-1]["revenue"],
        ttm_op=hist_nc[-1]["operating_profit"],
        ttm_ni=hist_nc[-1]["net_income"],
        ttm_ocf=hist_nc[-1]["ocf"],
        ttm_capex=hist_nc[-1]["capex"],
        cash_eq=40.0,
        total_debt=0.0,
        ca=55.0,
        cl=15.0,
    )
    ev_nc = v2_fcf_valuation.evaluate_v2_checkpoint(cp_nc)
    assert "RED_CYCLICAL_OR_BLIND_BOX" not in ev_nc["red_flags"]

    # 3) Any full-year GAAP loss (net_income <= 0 after pk_ni > 0) must stay RED_CYCLICAL_OR_BLIND_BOX
    hist_loss = _make_fy_history(
        years=8, rev_start=100.0, rev_growth=0.04, ni_margin=0.20,
        ocf_to_ni=1.2, capex_to_ocf=0.15,
        equity_val=60.0, debt_val=0.0, cash_val=40.0,
    )
    hist_loss[4]["net_income"] = -5.0
    cp_loss = _make_v2_checkpoint(
        fy_history=hist_loss,
        ttm_rev=hist_loss[-1]["revenue"],
        ttm_op=hist_loss[-1]["operating_profit"],
        ttm_ni=hist_loss[-1]["net_income"],
        ttm_ocf=hist_loss[-1]["ocf"],
        ttm_capex=hist_loss[-1]["capex"],
        cash_eq=40.0,
        total_debt=0.0,
        ca=55.0,
        cl=15.0,
    )
    ev_loss = v2_fcf_valuation.evaluate_v2_checkpoint(cp_loss)
    assert "RED_CYCLICAL_OR_BLIND_BOX" in ev_loss["red_flags"]
    assert ev_loss["qualified"] is False


def test_v23_heavy_liability_slow_turn_flags_fragile_debt_even_when_reported_net_debt_zero():
    hist = _make_fy_history(
        years=8, rev_start=200.0, rev_growth=0.08, ni_margin=0.15,
        ocf_to_ni=1.5, capex_to_ocf=0.10,
        equity_val=400.0, debt_val=550.0, cash_val=600.0,
    )
    cp = _make_v2_checkpoint(
        fy_history=hist,
        ttm_rev=400.0,
        ttm_op=80.0,
        ttm_ni=60.0,
        ttm_ocf=90.0,
        ttm_capex=9.0,
        cash_eq=600.0,
        total_debt=550.0,
        total_assets=3200.0,
        total_liabilities=2800.0,
        total_equity=400.0,
        ca=2800.0,
        cl=2000.0,
    )
    ev = v2_fcf_valuation.evaluate_v2_checkpoint(cp)
    assert "RED_FRAGILE_DEBT" in ev["red_flags"]
    assert ev["qualified"] is False


def test_v23_high_liability_fast_turn_buyback_compounder_not_false_flagged():
    hist = _make_fy_history(
        years=8, rev_start=600.0, rev_growth=0.07, ni_margin=0.18,
        ocf_to_ni=1.20, capex_to_ocf=0.10,
        equity_val=20.0, debt_val=200.0, cash_val=60.0,
    )
    cp = _make_v2_checkpoint(
        fy_history=hist,
        ttm_rev=1000.0,
        ttm_op=220.0,
        ttm_ni=180.0,
        ttm_ocf=180.0,
        ttm_capex=20.0,
        cash_eq=60.0,
        total_debt=200.0,
        total_assets=500.0,
        total_liabilities=480.0,
        total_equity=20.0,
        ca=220.0,
        cl=180.0,
    )
    ev = v2_fcf_valuation.evaluate_v2_checkpoint(cp)
    assert "RED_FRAGILE_DEBT" not in ev["red_flags"]
    assert ev["qualified"] is True


def test_v24_zero_net_debt_high_fcf_margin_custodial_platform_not_flagged_fragile_debt():
    # Clearinghouse / exchange template: client margin assets+liabilities sit on both sides
    # (TL/TA=88%, TL/Rev=18x, (CA-Cash)/Rev=12x), yet net_debt == 0 and FCF/Rev > 50%.
    hist = _make_fy_history(
        years=8, rev_start=120.0, rev_growth=0.08, ni_margin=0.55,
        ocf_to_ni=1.08, capex_to_ocf=0.08,
        equity_val=450.0, debt_val=5.0, cash_val=1500.0,
    )
    cp = _make_v2_checkpoint(
        fy_history=hist,
        ttm_rev=220.0,
        ttm_op=160.0,
        ttm_ni=125.0,
        ttm_ocf=140.0,
        ttm_capex=12.0,
        cash_eq=1500.0,
        total_debt=5.0,
        total_assets=4500.0,
        total_liabilities=4000.0,
        total_equity=500.0,
        ca=4200.0,
        cl=3900.0,
    )
    ev = v2_fcf_valuation.evaluate_v2_checkpoint(cp)
    assert "RED_FRAGILE_DEBT" not in ev["red_flags"]
    assert ev["qualified"] is True

    # Levered developer with high debt relative to revenue (even if restricted cash offsets debt) must stay RED
    cp_dev = _make_v2_checkpoint(
        fy_history=hist,
        ttm_rev=220.0,
        ttm_op=160.0,
        ttm_ni=125.0,
        ttm_ocf=140.0,
        ttm_capex=12.0,
        cash_eq=1500.0,
        total_debt=180.0,
        total_assets=4500.0,
        total_liabilities=4000.0,
        total_equity=500.0,
        ca=4200.0,
        cl=3900.0,
    )
    ev_dev = v2_fcf_valuation.evaluate_v2_checkpoint(cp_dev)
    assert "RED_FRAGILE_DEBT" in ev_dev["red_flags"]
    assert ev_dev["qualified"] is False


def test_v25_returns_explicit_core_frac_and_fcf_to_ni_aliases():
    hist_f = _make_fy_history(
        years=8, rev_start=100.0, rev_growth=0.08, ni_margin=0.22,
        ocf_to_ni=1.12, capex_to_ocf=0.08,
        equity_val=50.0, debt_val=0.0, cash_val=60.0,
    )
    ev_f = v2_fcf_valuation.evaluate_v2_checkpoint(_make_v2_checkpoint(fy_history=hist_f, cash_eq=60.0, total_debt=0.0))
    assert ev_f["quality_tier"] == "FORTRESS"
    assert ev_f["core_frac"] == pytest.approx(0.50)
    assert ev_f["metrics"]["fcf_to_ni"] == ev_f["metrics"]["sum_fcf_to_ni"]
    assert ev_f["metrics"]["fcf_to_ni"] > 0.8
    assert ev_f["metrics"]["win_years"] == 8

    # STANDARD / REJECT must return core_frac == 0.0
    hist_s = _make_fy_history(
        years=5, rev_start=100.0, rev_growth=0.05, ni_margin=0.14,
        ocf_to_ni=0.95, capex_to_ocf=0.25,
        equity_val=80.0, debt_val=20.0, cash_val=10.0,
    )
    ev_s = v2_fcf_valuation.evaluate_v2_checkpoint(_make_v2_checkpoint(fy_history=hist_s, cash_eq=10.0, total_debt=20.0))
    assert ev_s["quality_tier"] != "FORTRESS"
    assert ev_s["core_frac"] == pytest.approx(0.0)
    assert ev_s["metrics"]["win_years"] == 5


def test_v25_ttm_core_loss_triggers_red_cyclical_before_annual_report():
    hist_ok = _make_fy_history(
        years=6, rev_start=100.0, rev_growth=0.06, ni_margin=0.20,
        ocf_to_ni=1.10, capex_to_ocf=0.10,
        equity_val=60.0, debt_val=0.0, cash_val=40.0,
    )
    cp_collapse = _make_v2_checkpoint(
        fy_history=hist_ok,
        ttm_rev=70.0,
        ttm_op=-4.0,
        ttm_ni=-5.0,
        ttm_ocf=0.0,
        ttm_capex=2.0,
    )
    ev_col = v2_fcf_valuation.evaluate_v2_checkpoint(cp_collapse)
    assert "RED_CYCLICAL_OR_BLIND_BOX" in ev_col["red_flags"]
    assert ev_col["qualified"] is False

    # One-time tax charge (NI < 0) while OP, FCF, and revenue stay healthy -> NOT flagged cyclical
    pk_rev = hist_ok[-1]["revenue"]
    cp_tax = _make_v2_checkpoint(
        fy_history=hist_ok,
        ttm_rev=pk_rev * 0.96,
        ttm_op=20.0,
        ttm_ni=-1.0,
        ttm_ocf=20.0,
        ttm_capex=2.0,
    )
    ev_tax = v2_fcf_valuation.evaluate_v2_checkpoint(cp_tax)
    assert "RED_CYCLICAL_OR_BLIND_BOX" not in ev_tax["red_flags"]


def test_v26_8y_track_record_margin_decay_sawtooth_and_midcycle_cap():
    # 1) 7 FY track record rejected as RED_UNPROVEN under V2.6 >= 8Y requirement
    cp_7y = _make_v2_checkpoint(fy_history=_make_fy_history(7))
    ev_7y = v2_fcf_valuation.evaluate_v2_checkpoint(cp_7y)
    assert ev_7y["qualified"] is False
    assert "RED_UNPROVEN" in ev_7y["red_flags"]

    # 2) Persistent multi-year margin decay (< 70% of peak, >= 3pp abs drop) flagged cyclical
    hist_md = _make_fy_history(10, rev_start=100.0, rev_growth=0.04, ni_margin=0.16, ocf_to_ni=1.05, capex_to_ocf=0.10)
    for idx, mult in ((6, 0.72), (7, 0.65), (8, 0.62), (9, 0.60)):
        hist_md[idx]["operating_profit"] = round(hist_md[idx]["operating_profit"] * mult, 4)
        hist_md[idx]["net_income"] = round(hist_md[idx]["net_income"] * mult, 4)
        hist_md[idx]["ocf"] = round(hist_md[idx]["net_income"] * 1.05, 4)
        hist_md[idx]["capex"] = round(hist_md[idx]["ocf"] * 0.10, 4)
        hist_md[idx]["fcf"] = round(hist_md[idx]["ocf"] - hist_md[idx]["capex"], 4)
    ev_md = v2_fcf_valuation.evaluate_v2_checkpoint(_make_v2_checkpoint(fy_history=hist_md))
    assert "RED_CYCLICAL_OR_BLIND_BOX" in ev_md["red_flags"]

    # 3) Asset-heavy (fixed_assets/rev >= 0.30) FCF boom-bust sawtooth flagged cyclical; light-asset exempt
    hist_saw = _make_fy_history(10, rev_start=100.0, rev_growth=0.05, ni_margin=0.18, ocf_to_ni=1.10, capex_to_ocf=0.15)
    hist_saw[3]["fcf"] = round(hist_saw[3]["revenue"] * 0.08, 4)
    hist_saw[3]["ocf"] = round(hist_saw[3]["fcf"] + hist_saw[3]["capex"], 4)
    hist_saw[7]["fcf"] = round(hist_saw[7]["revenue"] * 0.25, 4)
    hist_saw[7]["ocf"] = round(hist_saw[7]["fcf"] + hist_saw[7]["capex"], 4)
    cp_heavy_saw = _make_v2_checkpoint(fy_history=hist_saw)
    cp_heavy_saw["financials"]["fixed_assets"] = round(cp_heavy_saw["financials"]["ttm_revenue"] * 0.45, 4)
    ev_hs = v2_fcf_valuation.evaluate_v2_checkpoint(cp_heavy_saw)
    assert "RED_CYCLICAL_OR_BLIND_BOX" in ev_hs["red_flags"]

    cp_light_saw = _make_v2_checkpoint(fy_history=hist_saw)
    cp_light_saw["financials"]["fixed_assets"] = round(cp_light_saw["financials"]["ttm_revenue"] * 0.10, 4)
    ev_ls = v2_fcf_valuation.evaluate_v2_checkpoint(cp_light_saw)
    assert "RED_CYCLICAL_OR_BLIND_BOX" not in ev_ls["red_flags"]

    # 4) Mid-cycle 10Y rev-scaled FCF cap prevents booming recent FCF from inflating valuation
    hist_boom = _make_fy_history(10, rev_start=100.0, rev_growth=0.02, ni_margin=0.15, ocf_to_ni=1.10, capex_to_ocf=0.10)
    for idx in (8, 9):
        hist_boom[idx]["ocf"] = round(hist_boom[idx]["ocf"] * 2.1, 4)
        hist_boom[idx]["fcf"] = round(hist_boom[idx]["ocf"] - hist_boom[idx]["capex"], 4)
    cp_boom = _make_v2_checkpoint(fy_history=hist_boom, ttm_ocf=hist_boom[-1]["ocf"], ttm_capex=hist_boom[-1]["capex"])
    ev_boom = v2_fcf_valuation.evaluate_v2_checkpoint(cp_boom)
    assert ev_boom["e_op_fcf"] < hist_boom[-1]["fcf"] * 0.85


def test_v26_cash_debt_wc_trap_goodwill_payback_and_refranchising_exemption():
    # 1) Cash-debt mismatch (存贷双高)
    cp_cd = _make_v2_checkpoint(
        fy_history=_make_fy_history(10, rev_start=100.0, ni_margin=0.15),
        cash_eq=50.0, total_debt=60.0, total_assets=200.0, total_liabilities=100.0, total_equity=100.0,
        ttm_op=20.0, ttm_int=6.0,
    )
    assert "RED_CASH_DEBT_MISMATCH" in v2_fcf_valuation.evaluate_v2_checkpoint(cp_cd)["red_flags"]

    # 2) Working-capital trap: other_receivables / total_assets > 0.08
    cp_or = _make_v2_checkpoint(fy_history=_make_fy_history(10), total_assets=200.0)
    cp_or["financials"]["other_receivables"] = 20.0
    assert "RED_WORKING_CAPITAL_TRAP" in v2_fcf_valuation.evaluate_v2_checkpoint(cp_or)["red_flags"]

    # 3) Working-capital trap: AR+Inv/Rev spikes >= 1.35x median while FCF < 0.65 * NI
    hist_wc = _make_fy_history(10, rev_start=100.0, rev_growth=0.05, ni_margin=0.20, ocf_to_ni=1.05, capex_to_ocf=0.10)
    for r in hist_wc:
        r["accounts_receivable"] = round(r["revenue"] * 0.15, 4)
        r["inventories"] = round(r["revenue"] * 0.05, 4)
    cp_wc = _make_v2_checkpoint(
        fy_history=hist_wc, ttm_ocf=hist_wc[-1]["net_income"] * 0.55, ttm_capex=0.0,
    )
    cp_wc["financials"]["accounts_receivable"] = round(cp_wc["financials"]["ttm_revenue"] * 0.25, 4)
    cp_wc["financials"]["inventories"] = round(cp_wc["financials"]["ttm_revenue"] * 0.10, 4)
    assert "RED_WORKING_CAPITAL_TRAP" in v2_fcf_valuation.evaluate_v2_checkpoint(cp_wc)["red_flags"]

    # 4) Goodwill payback > 8.5Y with net debt -> RED_GOODWILL_BLOAT
    cp_gw = _make_v2_checkpoint(
        fy_history=_make_fy_history(10, rev_start=100.0, rev_growth=0.04, ni_margin=0.15),
        cash_eq=10.0, total_debt=25.0, goodwill=200.0, intangibles=50.0, total_assets=400.0, total_equity=250.0,
    )
    assert "RED_GOODWILL_BLOAT" in v2_fcf_valuation.evaluate_v2_checkpoint(cp_gw)["red_flags"]

    # 5) Chronic revenue decay flagged vs refranchising (margin +5pp & FCF up) exempted
    hist_dec = _make_fy_history(10, rev_start=100.0, rev_growth=0.03, ni_margin=0.16, ocf_to_ni=1.10, capex_to_ocf=0.10)
    for i in range(6, 10):
        hist_dec[i]["revenue"] = round(hist_dec[i - 1]["revenue"] * 0.96, 4)
        hist_dec[i]["operating_profit"] = round(hist_dec[i]["revenue"] * 0.20, 4)
        hist_dec[i]["net_income"] = round(hist_dec[i]["revenue"] * 0.16, 4)
        hist_dec[i]["ocf"] = round(hist_dec[i]["net_income"] * 1.10, 4)
        hist_dec[i]["capex"] = round(hist_dec[i]["ocf"] * 0.10, 4)
        hist_dec[i]["fcf"] = round(hist_dec[i]["ocf"] - hist_dec[i]["capex"], 4)
    assert "RED_CHRONIC_DECAY" in v2_fcf_valuation.evaluate_v2_checkpoint(_make_v2_checkpoint(fy_history=hist_dec))["red_flags"]

    hist_ref = [dict(r) for r in hist_dec]
    for i in range(6, 10):
        hist_ref[i]["operating_profit"] = round(hist_ref[i]["revenue"] * 0.30, 4)
        hist_ref[i]["net_income"] = round(hist_ref[i]["revenue"] * 0.24, 4)
        hist_ref[i]["ocf"] = round(hist_ref[i]["net_income"] * 1.15, 4)
        hist_ref[i]["capex"] = round(hist_ref[i]["ocf"] * 0.08, 4)
        hist_ref[i]["fcf"] = round(hist_ref[i]["ocf"] - hist_ref[i]["capex"], 4)
    assert "RED_CHRONIC_DECAY" not in v2_fcf_valuation.evaluate_v2_checkpoint(_make_v2_checkpoint(fy_history=hist_ref))["red_flags"]


def test_v261_custodial_clearinghouse_receivable_surge_exempt_while_commercial_ar_trap_flagged():
    hist = _make_fy_history(10, rev_start=100.0, rev_growth=0.0, ni_margin=0.50, ocf_to_ni=1.05, capex_to_ocf=0.05)
    for r in hist:
        r["accounts_receivable"] = round(r["revenue"] * 1.8, 4)
        r["inventories"] = 0.0

    # Positive: zero-net-debt custodial clearing platform with zero inventory and surging settlement AR
    # Interim cashflow lags surging TTM NI (ttm_fcf=35.0, ttm_fcf/rev=0.35>=0.30, ttm_fcf/ni=0.538<0.65)
    cp_clearing = _make_v2_checkpoint(
        fy_history=hist,
        cash_eq=300.0,
        total_debt=5.0,
        total_assets=800.0,
        total_liabilities=400.0,
        total_equity=400.0,
        ttm_rev=100.0,
        ttm_op=72.0,
        ttm_ni=65.0,
        ttm_ocf=38.0,
        ttm_capex=3.0,
    )
    cp_clearing["financials"]["accounts_receivable"] = 300.0
    cp_clearing["financials"]["inventories"] = 0.0
    ev_clearing = v2_fcf_valuation.evaluate_v2_checkpoint(cp_clearing)
    assert "RED_WORKING_CAPITAL_TRAP" not in ev_clearing["red_flags"]
    assert ev_clearing["qualified"] is True

    # Negative 1: commercial/inventory-bearing company (inventories = 8.0 > 0.02 * ttm_rev) is NOT exempt
    cp_commercial = _make_v2_checkpoint(
        fy_history=hist,
        cash_eq=300.0,
        total_debt=5.0,
        total_assets=800.0,
        total_liabilities=400.0,
        total_equity=400.0,
        ttm_rev=100.0,
        ttm_op=72.0,
        ttm_ni=65.0,
        ttm_ocf=38.0,
        ttm_capex=3.0,
    )
    cp_commercial["financials"]["accounts_receivable"] = 300.0
    cp_commercial["financials"]["inventories"] = 8.0
    ev_commercial = v2_fcf_valuation.evaluate_v2_checkpoint(cp_commercial)
    assert "RED_WORKING_CAPITAL_TRAP" in ev_commercial["red_flags"]
    assert ev_commercial["qualified"] is False

    # Negative 2: other_receivables / total_assets > 0.08 is NEVER exempt even for custodial platforms
    cp_or_bad = _make_v2_checkpoint(
        fy_history=hist,
        cash_eq=300.0,
        total_debt=5.0,
        total_assets=800.0,
        total_liabilities=400.0,
        total_equity=400.0,
        ttm_rev=100.0,
        ttm_op=72.0,
        ttm_ni=65.0,
        ttm_ocf=38.0,
        ttm_capex=3.0,
    )
    cp_or_bad["financials"]["accounts_receivable"] = 300.0
    cp_or_bad["financials"]["inventories"] = 0.0
    cp_or_bad["financials"]["other_receivables"] = 90.0
    ev_or_bad = v2_fcf_valuation.evaluate_v2_checkpoint(cp_or_bad)
    assert "RED_WORKING_CAPITAL_TRAP" in ev_or_bad["red_flags"]


def test_v27_sbc_deducted_from_owner_fcf_valuation_and_flags_fake_fcf_dilution_trap():
    # 1) High SBC (OCF=30, CapEx=5, SBC=10 -> FCF=25, Owner FCF=15) vs zero SBC / None SBC
    hist_base = _make_fy_history(10, rev_start=100.0, rev_growth=0.04, ni_margin=0.20, ocf_to_ni=1.20, capex_to_ocf=0.10)
    hist_sbc = [dict(r, sbc=round(r["ocf"] * 0.35, 4)) for r in hist_base]
    hist_none = [dict(r, sbc=None) for r in hist_base]
    cp_none = _make_v2_checkpoint(fy_history=hist_none, ttm_ocf=hist_base[-1]["ocf"], ttm_capex=hist_base[-1]["capex"])
    cp_zero = _make_v2_checkpoint(fy_history=[dict(r, sbc=0.0) for r in hist_base], ttm_ocf=hist_base[-1]["ocf"], ttm_capex=hist_base[-1]["capex"])
    cp_zero["financials"]["ttm_sbc"] = 0.0
    cp_sbc = _make_v2_checkpoint(fy_history=hist_sbc, ttm_ocf=hist_base[-1]["ocf"], ttm_capex=hist_base[-1]["capex"])
    cp_sbc["financials"]["ttm_sbc"] = hist_sbc[-1]["sbc"]

    ev_none = v2_fcf_valuation.evaluate_v2_checkpoint(cp_none)
    ev_zero = v2_fcf_valuation.evaluate_v2_checkpoint(cp_zero)
    ev_sbc = v2_fcf_valuation.evaluate_v2_checkpoint(cp_sbc)
    assert ev_none["fair_buy_line"] == pytest.approx(ev_zero["fair_buy_line"], rel=1e-4)
    assert ev_sbc["e_op_fcf"] < ev_zero["e_op_fcf"] * 0.72
    assert ev_sbc["fair_buy_line"] < ev_zero["fair_buy_line"] * 0.75

    # 2) Fake FCF company: positive OCF but massive SBC > 18% rev + share dilution -> RED_POOR_FCF
    hist_fake = _make_fy_history(10, rev_start=100.0, rev_growth=0.05, ni_margin=0.05, ocf_to_ni=3.0, capex_to_ocf=0.15)
    for i, r in enumerate(hist_fake):
        r["sbc"] = round(r["revenue"] * 0.22, 4)
        r["shares_norm"] = round(10.0 * (1.03 ** i), 4)
    cp_fake = _make_v2_checkpoint(fy_history=hist_fake, ttm_ocf=hist_fake[-1]["ocf"], ttm_capex=hist_fake[-1]["capex"])
    cp_fake["financials"]["ttm_sbc"] = hist_fake[-1]["sbc"]
    ev_fake = v2_fcf_valuation.evaluate_v2_checkpoint(cp_fake)
    assert "RED_POOR_FCF" in ev_fake["red_flags"]
    assert ev_fake["qualified"] is False


def test_v27_non_debt_client_float_exempt_from_heavy_liab_while_leveraged_developer_flagged():
    # 1) Non-debt client float platform (tl/ta=0.89>0.78, tl/rev=3.55>2.8, (ca-bc)/rev=3.09>1.5, low interest debt, 0 inventory, FCF/rev >= 12%, 0 neg FCF years)
    hist_fl = _make_fy_history(10, rev_start=100.0, rev_growth=0.05, ni_margin=0.18, ocf_to_ni=1.10, capex_to_ocf=0.10)
    cp_fl = _make_v2_checkpoint(
        fy_history=hist_fl,
        cash_eq=20.0,
        total_debt=25.0,
        total_assets=620.0,
        total_liabilities=550.0,
        total_equity=70.0,
        ca=500.0,
        cl=500.0,
        ttm_rev=hist_fl[-1]["revenue"],
        ttm_op=hist_fl[-1]["operating_profit"],
        ttm_ni=hist_fl[-1]["net_income"],
        ttm_ocf=hist_fl[-1]["ocf"],
        ttm_capex=hist_fl[-1]["capex"],
        ttm_int=1.0,
    )
    cp_fl["financials"]["inventories"] = 0.0
    ev_fl = v2_fcf_valuation.evaluate_v2_checkpoint(cp_fl)
    assert "RED_FRAGILE_DEBT" not in ev_fl["red_flags"]

    # 2) Slow-turn leveraged property developer (high inventory, same balance sheet ratios) -> RED_FRAGILE_DEBT
    cp_dev = _make_v2_checkpoint(
        fy_history=hist_fl,
        cash_eq=20.0,
        total_debt=25.0,
        total_assets=620.0,
        total_liabilities=550.0,
        total_equity=70.0,
        ca=500.0,
        cl=500.0,
        ttm_rev=hist_fl[-1]["revenue"],
        ttm_op=hist_fl[-1]["operating_profit"],
        ttm_ni=hist_fl[-1]["net_income"],
        ttm_ocf=hist_fl[-1]["ocf"],
        ttm_capex=hist_fl[-1]["capex"],
        ttm_int=1.0,
    )
    cp_dev["financials"]["inventories"] = round(hist_fl[-1]["revenue"] * 1.2, 4)
    ev_dev = v2_fcf_valuation.evaluate_v2_checkpoint(cp_dev)
    assert "RED_FRAGILE_DEBT" in ev_dev["red_flags"]


def test_v27_forward_slope_caps_backward_g_org_and_capex_blowout_triggers_watch():
    # 1) Early high growth then stalling last 3Y owner FCF <= prior 3Y median -> g_org capped at 0.0
    hist_stall = _make_fy_history(10, rev_start=100.0, rev_growth=0.14, ni_margin=0.20, ocf_to_ni=1.05, capex_to_ocf=0.10)
    base_mid = hist_stall[5]["fcf"]  # exact median of win[-6:-3] = indices 4, 5, 6
    for i in (7, 8, 9):
        hist_stall[i]["fcf"] = round(base_mid * (0.95 if i == 9 else 0.98), 4)
        hist_stall[i]["ocf"] = round(hist_stall[i]["fcf"] + hist_stall[i]["capex"], 4)
    cp_stall = _make_v2_checkpoint(fy_history=hist_stall, ttm_ocf=hist_stall[-1]["ocf"], ttm_capex=hist_stall[-1]["capex"])
    ev_stall = v2_fcf_valuation.evaluate_v2_checkpoint(cp_stall)
    assert ev_stall["g_org"] == pytest.approx(0.0)

    # 2) Historically asset-light company whose TTM CapEx spikes >= 65% of OCF and owner FCF drops < 60% of 3Y med -> WATCH
    hist_cap = _make_fy_history(10, rev_start=100.0, rev_growth=0.06, ni_margin=0.20, ocf_to_ni=1.10, capex_to_ocf=0.15)
    cp_cap = _make_v2_checkpoint(
        fy_history=hist_cap,
        ttm_rev=hist_cap[-1]["revenue"],
        ttm_op=hist_cap[-1]["operating_profit"],
        ttm_ni=hist_cap[-1]["net_income"],
        ttm_ocf=hist_cap[-1]["ocf"],
        ttm_capex=round(hist_cap[-1]["ocf"] * 0.72, 4),
    )
    ev_cap = v2_fcf_valuation.evaluate_v2_checkpoint(cp_cap)
    assert ev_cap["moat_status"] == "WATCH"
    assert ev_cap["g_org"] == pytest.approx(0.0)


def test_v2_intra_quarter_limit_buy_and_mid_quarter_split_scaling():
    hist = _make_fy_history(8, rev_start=100.0, rev_growth=0.08, ni_margin=0.20, ocf_to_ni=1.15, capex_to_ocf=0.12)
    probe_cp = _make_v2_checkpoint("2022-01-03", fy_history=hist)
    ev0 = v2_fcf_valuation.evaluate_v2_checkpoint(probe_cp)
    fair_px = ev0["fair_buy_line"]
    heavy_px = ev0["heavy_buy_line"]

    # Day 0 (T+1): above fair -> skip; Day 5: drops into FAIR -> buys 1 bullet;
    # Day 10: 2:1 split keeps post-split price ABOVE post-split heavy_line -> NO fake heavy buy!
    # Day 15: drops strictly below post-split heavy_line -> upgrades to 2nd bullet (total 2 bullets = 25%)!
    def _px(i: int) -> float:
        if i < 5:
            return fair_px * 1.10
        if i < 10:
            return 0.5 * (fair_px + heavy_px)
        if i < 15:
            return (0.5 * (fair_px + heavy_px)) / 2.0  # exact 2:1 split, economically unchanged
        return (heavy_px * 0.90) / 2.0

    bars = _make_daily_bars("2022-01-03", 30, px_fn=_px)
    bars[10]["split_ratio"] = 2.0
    for j in range(10, len(bars)):
        bars[j]["adj_close"] = bars[j]["unadj_close"] * 2.0
    cps = [_make_v2_checkpoint(bars[0]["date"], fy_history=hist)]
    meta = {
        "symbol": "usIQB",
        "company": "IntraQ Co",
        "group": "A_quality",
        "risk_tier": "core",
        "certainty_tier": "high",
        "market": "us",
        "filings_per_year": 4,
    }
    res_base = val_backtest.simulate_single_stock_v2(meta, bars, cps, exec_cfg={"buy_check_stride_days": 0})
    assert res_base["mode_a"]["buy_events"] == 0

    res_iq = val_backtest.simulate_single_stock_v2(meta, bars, cps, exec_cfg={"buy_check_stride_days": 5})
    assert res_iq["mode_a"]["buy_events"] == 2
    assert res_iq["mode_a"]["fair_buys"] == 1
    assert res_iq["mode_a"]["heavy_buys"] == 1
    assert res_iq["mode_a"]["max_deployed_pct"] == pytest.approx(25.0, abs=1e-2)


def test_v2_first_qualifying_day_buys_once_per_quarter_on_first_hit():
    hist = _make_fy_history(8, rev_start=100.0, rev_growth=0.08, ni_margin=0.20, ocf_to_ni=1.15, capex_to_ocf=0.12)
    probe_cp = _make_v2_checkpoint("2022-01-03", fy_history=hist)
    ev0 = v2_fcf_valuation.evaluate_v2_checkpoint(probe_cp)
    fair_px = ev0["fair_buy_line"]
    heavy_px = ev0["heavy_buy_line"]

    # Day 0 (T+1): above fair_px (skip)
    # Day 6: drops into (heavy_px, fair_px] -> buys 1 bullet (12.5%)
    # Day 12..19: drops <= heavy_px -> MUST NOT buy again in same quarter (one_buy_per_window=True)
    # Day 20 (next filing T+1): already <= heavy_px -> buys 2 bullets (25.0%), total 3/8 = 37.5%
    def _px(i: int) -> float:
        if i < 6:
            return fair_px * 1.10
        if i < 12:
            return 0.5 * (fair_px + heavy_px)
        return heavy_px * 0.90

    bars = _make_daily_bars("2022-01-03", 30, px_fn=_px)
    meta = {
        "symbol": "usFHQ",
        "company": "FirstHit Co",
        "group": "A_quality",
        "risk_tier": "core",
        "certainty_tier": "high",
        "market": "us",
        "filings_per_year": 4,
    }
    exec_cfg = {
        "buy_check_stride_days": 1,
        "one_buy_per_window": True,
        "intra_quarter_fortress_only": False,
        "persistent_fortress_min_years": 0.0,
        "persistent_fortress_stride_days": 0,
        "persistent_fortress_mid_cap_bullets": 0.0,
        "deep_heavy_ratio": 0.0,
        "window_deep_cap_bullets": 2.0,
        "min_buy_cooldown_days": 0,
        "sell_cooldown_days": 0,
        "sell_ladder_mults": [1.0, 1.15, 1.30, 1.45],
    }

    # Single-quarter check: only 1 buy on Day 6, NO second buy on Day 12
    res_q1 = val_backtest.simulate_single_stock_v2(
        meta, bars[:20], [_make_v2_checkpoint(bars[0]["date"], fy_history=hist)], exec_cfg=exec_cfg
    )
    assert res_q1["mode_a"]["buy_events"] == 1
    assert res_q1["mode_a"]["fair_buys"] == 1
    assert res_q1["mode_a"]["heavy_buys"] == 0
    assert res_q1["mode_a"]["delayed_buy_events"] == 1
    assert res_q1["mode_a"]["max_deployed_pct"] == pytest.approx(12.5, abs=1e-2)
    assert res_q1["mode_a"]["trades"][0]["date"] == bars[6]["date"]

    # Two-quarter check: Day 6 (1 bullet) + Day 20 next filing T+1 (2 bullets) = 37.5%
    cps_2q = [
        _make_v2_checkpoint(bars[0]["date"], fy_history=hist),
        _make_v2_checkpoint(bars[20]["date"], fy_history=hist),
    ]
    res_q2 = val_backtest.simulate_single_stock_v2(meta, bars, cps_2q, exec_cfg=exec_cfg)
    assert res_q2["mode_a"]["buy_events"] == 2
    assert res_q2["mode_a"]["fair_buys"] == 1
    assert res_q2["mode_a"]["heavy_buys"] == 1
    assert res_q2["mode_a"]["delayed_buy_events"] == 1
    assert res_q2["mode_a"]["max_deployed_pct"] == pytest.approx(37.5, abs=1e-2)
    assert [t["date"] for t in res_q2["mode_a"]["trades"]] == [bars[6]["date"], bars[21]["date"]]
