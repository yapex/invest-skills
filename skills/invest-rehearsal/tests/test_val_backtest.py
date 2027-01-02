"""Offline unit tests for single-stock quarterly NAV backtest engine (val_backtest.py)."""
from __future__ import annotations

import math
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

import val_backtest  # noqa: E402

REGISTRY_PATH = SKILL_DIR / "cases" / "buffett_backtest_us_v1.json"


def _make_daily_bars(
    start: str,
    n_days: int,
    *,
    unadj_fn=None,
    adj_fn=None,
    rf: float = 0.04,
    sp500tr_fn=None,
    splits: dict[int, float] | None = None,
) -> list[dict]:
    d0 = date.fromisoformat(start)
    cur = d0
    bars = []
    splits = splits or {}
    while len(bars) < n_days:
        if cur.weekday() < 5:
            i = len(bars)
            u = float(unadj_fn(i)) if unadj_fn else 100.0
            a = float(adj_fn(i)) if adj_fn else 100.0
            sp = float(sp500tr_fn(i)) if sp500tr_fn else 1000.0 * ((1.0 + 0.08) ** (i / 252.0))
            bars.append({
                "date": cur.isoformat(),
                "unadj_close": u,
                "adj_close": a,
                "split_ratio": float(splits.get(i, 1.0)),
                "rf_10y": rf,
                "sp500tr": sp,
            })
        cur += timedelta(days=1)
    return bars


def _make_checkpoint(
    filed_date: str,
    *,
    ni_yi: float = 100.0,
    shares_yi: float = 10.0,
    div_yi: float = 20.0,
    bb_yi: float = 0.0,
    rf_10y: float = 0.02,
    max_filed: str | None = None,
    fy_history: list[dict] | None = None,
) -> dict:
    return {
        "filed_date": filed_date,
        "period_end": filed_date,
        "max_filed": max_filed or filed_date,
        "rf_10y": rf_10y,
        "financials": {
            "ttm_net_income": ni_yi,
            "ttm_revenue": 1000.0,
            "ttm_dividends": div_yi,
            "ttm_buybacks": bb_yi,
            "total_shares": shares_yi,
            "cash_and_equivalents": 0.0,
            "short_term_investments": 0.0,
            "long_term_marketable_securities": 0.0,
            "cash_includes_st": False,
            "short_term_debt": 0.0,
            "long_term_debt": 0.0,
            "total_debt": 0.0,
            "current_assets": 200.0,
            "current_liabilities": 200.0,
        },
        "fy_history": fy_history or [
            {"fy": 2018, "revenue": 900.0, "net_income": 90.0},
            {"fy": 2019, "revenue": 930.0, "net_income": 93.0},
            {"fy": 2020, "revenue": 965.0, "net_income": 96.5},
            {"fy": 2021, "revenue": 1000.0, "net_income": 100.0},
        ],
    }


def _stock_meta(risk_tier: str = "core", certainty_tier: str = "high") -> dict:
    return {
        "symbol": "usTEST",
        "company": "Test Corp",
        "group": "A_quality",
        "risk_tier": risk_tier,
        "certainty_tier": certainty_tier,
    }


def test_backtest_registry_schema_and_three_groups():
    cfg = val_backtest.load_backtest_registry(REGISTRY_PATH)
    uni = cfg["universe"]
    assert len(uni) == 15
    groups = {r["group"] for r in uni}
    assert groups == {"A_quality", "B_cyclical", "C_value_trap"}
    assert len({r["symbol"] for r in uni}) == 15
    assert cfg["sell_ladder_mults"] == [1.0, 1.15, 1.3, 1.45]


def test_zero_buy_idle_cash_tracks_tier1_treasury_exactly():
    bars = _make_daily_bars("2022-01-03", 120, unadj_fn=lambda i: 10000.0, adj_fn=lambda i: 10000.0, rf=0.04)
    cps = [_make_checkpoint(bars[0]["date"], rf_10y=0.04), _make_checkpoint(bars[60]["date"], rf_10y=0.04)]
    res = val_backtest.simulate_single_stock(_stock_meta(), bars, cps)
    assert res["data_leaks"] == 0
    for mode in ("mode_a", "mode_b"):
        m = res[mode]
        assert m["max_deployed_pct"] == 0.0
        assert m["buy_events"] == 0
        assert m["deployed_xirr"] is None
        assert math.isclose(m["final_nav"], res["tier1_final_nav"], abs_tol=1e-6)


def test_eight_bullet_sizing_fair_125_and_heavy_250_to_full():
    bars_probe = _make_daily_bars("2022-01-03", 260, unadj_fn=lambda i: 100.0, adj_fn=lambda i: 100.0, rf=0.02)
    cp_probe = _make_checkpoint(bars_probe[0]["date"], rf_10y=0.02)
    # Determine fair & heavy lines from valuation engine
    lines = val_backtest.compute_valuation_lines(cp_probe, _stock_meta("core", "high"))
    fair_px = (lines["heavy_buy_line"] + lines["fair_buy_line"]) / 2.0
    heavy_px = lines["heavy_buy_line"] * 0.85

    # Case 1: 9 filings all in fair zone -> exactly 8 buys (12.5% each) hitting 100%
    cp_days = [i * 25 for i in range(9)]
    bars_fair = _make_daily_bars("2022-01-03", 240, unadj_fn=lambda i: fair_px, adj_fn=lambda i: fair_px, rf=0.02)
    cps_fair = [_make_checkpoint(bars_fair[d]["date"], rf_10y=0.02) for d in cp_days]
    r_fair = val_backtest.simulate_single_stock(_stock_meta("core", "high"), bars_fair, cps_fair)
    assert r_fair["mode_a"]["buy_events"] == 8
    assert math.isclose(r_fair["mode_a"]["max_deployed_pct"], 100.0, abs_tol=1e-4)
    assert r_fair["mode_a"]["filings_to_full"] == 8

    # Case 2: 5 filings all in heavy zone -> exactly 4 buys (25% each) hitting 100%
    bars_heavy = _make_daily_bars("2022-01-03", 140, unadj_fn=lambda i: heavy_px, adj_fn=lambda i: heavy_px, rf=0.02)
    cps_heavy = [_make_checkpoint(bars_heavy[d]["date"], rf_10y=0.02) for d in cp_days[:5]]
    r_heavy = val_backtest.simulate_single_stock(_stock_meta("core", "high"), bars_heavy, cps_heavy)
    assert r_heavy["mode_a"]["buy_events"] == 4
    assert math.isclose(r_heavy["mode_a"]["max_deployed_pct"], 100.0, abs_tol=1e-4)
    assert r_heavy["mode_a"]["filings_to_full"] == 4

    # Case 3: 2 fair + 3 heavy -> 1+1+2+2+2 = 8 bullets (5 events) hitting 100%
    mixed_px = {d + 1: (fair_px if idx < 2 else heavy_px) for idx, d in enumerate(cp_days[:5])}
    bars_mix = _make_daily_bars(
        "2022-01-03", 140,
        unadj_fn=lambda i: mixed_px.get(i, fair_px),
        adj_fn=lambda i: 100.0,
        rf=0.02,
    )
    cps_mix = [_make_checkpoint(bars_mix[d]["date"], rf_10y=0.02) for d in cp_days[:5]]
    r_mix = val_backtest.simulate_single_stock(_stock_meta("core", "high"), bars_mix, cps_mix)
    assert r_mix["mode_a"]["buy_events"] == 5
    assert math.isclose(r_mix["mode_a"]["max_deployed_pct"], 100.0, abs_tol=1e-4)
    assert r_mix["mode_a"]["filings_to_full"] == 5


def test_fast_price_ladder_sell_and_split_proof_anchor():
    probe_cp = _make_checkpoint("2022-01-03", rf_10y=0.02)
    lines = val_backtest.compute_valuation_lines(probe_cp, _stock_meta("core", "high"))
    heavy_px = lines["heavy_buy_line"] * 0.80
    s0 = lines["sell_line"]

    # Day 0: filing0 -> Day 1 buys 25% (heavy)
    # Day 20: 4:1 split! Post-split s0 = s0 / 4.0
    # Days 25, 30, 35, 40: post-split price hits 1.01, 1.16, 1.31, 1.46 * (s0 / 4.0) -> 4 sells -> 0% position
    # Day 60: filing1 (shares 4x post-split) -> Day 61 post-split price drops below post-split heavy -> re-enters!
    s0_post = s0 / 4.0

    def unadj(i: int) -> float:
        if i < 20:
            return heavy_px
        if i < 25:
            return heavy_px / 4.0
        if i < 30:
            return s0_post * 1.01
        if i < 35:
            return s0_post * 1.16
        if i < 40:
            return s0_post * 1.31
        if i < 55:
            return s0_post * 1.46
        return (heavy_px / 4.0) * 0.95

    def adj(i: int) -> float:
        # Smoothly tracks unadjusted split-adjusted price
        return unadj(i) * (1.0 if i < 20 else 4.0)

    bars = _make_daily_bars("2022-01-03", 80, unadj_fn=unadj, adj_fn=adj, rf=0.02, splits={20: 4.0})
    cps = [
        _make_checkpoint(bars[0]["date"], shares_yi=10.0, rf_10y=0.02),
        _make_checkpoint(bars[60]["date"], shares_yi=40.0, rf_10y=0.02),
    ]
    res = val_backtest.simulate_single_stock(_stock_meta("core", "high"), bars, cps)
    assert res["mode_a"]["sell_events"] == 0
    assert res["mode_b"]["sell_events"] == 4
    assert res["mode_b"]["buy_events"] == 2  # initial entry + re-entry after full exit
    assert math.isclose(res["mode_b"]["max_deployed_pct"], 25.0, abs_tol=1e-3)
    assert math.isclose(res["mode_b"]["final_deployed_pct"], 25.0, abs_tol=0.1)  # idle cash accrues rf after day 61


def test_negative_earnings_filing_suspends_buy_and_sell():
    bars = _make_daily_bars("2022-01-03", 60, unadj_fn=lambda i: 5.0, adj_fn=lambda i: 5.0, rf=0.02)
    cps = [_make_checkpoint(bars[0]["date"], ni_yi=-10.0, rf_10y=0.02)]
    res = val_backtest.simulate_single_stock(_stock_meta(), bars, cps)
    assert res["skipped_neg_ni_filings"] == 1
    assert res["mode_a"]["buy_events"] == 0
    assert res["mode_b"]["sell_events"] == 0


def test_xirr_and_point_in_time_leak_guard():
    cfs = [
        (date(2021, 1, 1), -1.0),
        (date(2022, 1, 1), 1.20),
    ]
    x = val_backtest.compute_xirr(cfs)
    assert x is not None and math.isclose(x, 0.20, abs_tol=5e-4)

    bars = _make_daily_bars("2022-01-03", 40, unadj_fn=lambda i: 100.0, adj_fn=lambda i: 100.0, rf=0.02)
    # Leak: max_filed > filed_date
    cps = [_make_checkpoint(bars[0]["date"], max_filed=bars[5]["date"], rf_10y=0.02)]
    res = val_backtest.simulate_single_stock(_stock_meta(), bars, cps)
    assert res["data_leaks"] == 1


def test_mode_b_partial_sell_unlocks_bullets_and_rebuy_resets_ladder():
    probe = _make_checkpoint("2022-01-03", rf_10y=0.02)
    lines = val_backtest.compute_valuation_lines(probe, _stock_meta("core", "high"))
    heavy_px = lines["heavy_buy_line"] * 0.85
    s0 = lines["sell_line"]

    # Days 0, 20, 40, 60 -> 4 heavy buys reach 100% (8/8 bullets)
    # Days 70..75 -> price hits 1.16 * s0 -> sells 2 steps (50% sold, unlocks 4 bullets!)
    # Days 90, 110 -> drops back to heavy_px -> re-buys 2x2=4 bullets back to 100%, resets ladder!
    # Day 125 -> price hits 1.01 * s0 -> triggers Level 1 sell again!
    def px(i: int) -> float:
        if 70 <= i <= 75:
            return s0 * 1.16
        if 125 <= i <= 135:
            return s0 * 1.01
        return heavy_px

    bars = _make_daily_bars("2022-01-03", 140, unadj_fn=px, adj_fn=px, rf=0.02)
    cp_days = [0, 20, 40, 60, 90, 110]
    cps = [_make_checkpoint(bars[d]["date"], rf_10y=0.02) for d in cp_days]
    res = val_backtest.simulate_single_stock(_stock_meta("core", "high"), bars, cps)
    mb = res["mode_b"]
    assert mb["sell_events"] == 3, f"expected 2 partial + 1 fresh L1 sell, got {mb['sell_events']} trades={mb['trades']}"
    assert mb["buy_events"] == 6, f"expected 4 initial + 2 re-buys after partial sell, got {mb['buy_events']}"
    assert math.isclose(mb["max_deployed_pct"], 100.0, abs_tol=1e-3)


def test_mode_b_anti_fake_bubble_blocks_earnings_trough_and_loss_sell():
    probe = _make_checkpoint("2022-01-03", ni_yi=100.0, rf_10y=0.02)
    lines = val_backtest.compute_valuation_lines(probe, _stock_meta("core", "normal"))
    heavy_px = lines["heavy_buy_line"] * 0.85

    def px(i: int) -> float:
        return heavy_px if i < 20 else heavy_px * 0.50

    bars = _make_daily_bars("2022-01-03", 60, unadj_fn=px, adj_fn=px, rf=0.02)
    cps = [
        _make_checkpoint(bars[0]["date"], ni_yi=100.0, rf_10y=0.02),
        # Earnings collapse to 20% of 3Y peak (100.0) -> fake bubble guard MUST suppress selling
        _make_checkpoint(bars[25]["date"], ni_yi=20.0, rf_10y=0.02),
    ]
    res = val_backtest.simulate_single_stock(_stock_meta("core", "normal"), bars, cps)
    assert res["suppressed_fake_bubble_filings"] >= 1
    assert res["mode_b"]["sell_events"] == 0


def test_trades_emitted_and_missing_ttm_separated():
    probe = _make_checkpoint("2022-01-03", rf_10y=0.02)
    lines = val_backtest.compute_valuation_lines(probe, _stock_meta("core", "high"))
    heavy_px = lines["heavy_buy_line"] * 0.85

    bars = _make_daily_bars("2022-01-03", 80, unadj_fn=lambda i: heavy_px, adj_fn=lambda i: heavy_px, rf=0.02)
    cp_missing = _make_checkpoint(bars[0]["date"], ni_yi=0.0, rf_10y=0.02)
    cp_missing["ttm_ni_missing"] = True
    cp_neg = _make_checkpoint(bars[20]["date"], ni_yi=-5.0, rf_10y=0.02)
    cp_neg["ttm_ni_missing"] = False
    cp_ok = _make_checkpoint(bars[40]["date"], ni_yi=100.0, rf_10y=0.02)
    cp_ok["ttm_ni_missing"] = False

    res = val_backtest.simulate_single_stock(_stock_meta("core", "high"), bars, [cp_missing, cp_neg, cp_ok])
    assert res["skipped_missing_ttm_filings"] == 1
    assert res["skipped_neg_ni_filings"] == 1
    assert res["valid_filings"] == 1
    assert isinstance(res["mode_a"]["trades"], list) and len(res["mode_a"]["trades"]) == 1
    assert isinstance(res["mode_b"]["trades"], list) and len(res["mode_b"]["trades"]) == 1


def test_no_company_hardcoding_in_valuation_and_rehearsal_scripts():
    import ast
    import re

    pat = re.compile(r"us_aapl|usAAPL|usKO|usIBM|usKHC|茅台|腾讯|泡泡玛特|分众")
    targets = list(VALUATION_SCRIPTS.glob("*.py")) + [
        SCRIPTS_DIR / name
        for name in ("val_rehearsal.py", "val_backtest.py", "pit_us_data.py", "pit_cn_hk_data.py", "bayes_rules.py", "v2_fcf_valuation.py")
        if (SCRIPTS_DIR / name).is_file()
    ]
    hits = []
    for path in targets:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(path))
        doc_lines: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str):
                    for ln in range(node.body[0].lineno, (node.body[0].end_lineno or node.body[0].lineno) + 1):
                        doc_lines.add(ln)
        for lineno, line in enumerate(src.splitlines(), 1):
            if lineno in doc_lines:
                continue
            code = line.split("#", 1)[0].strip()
            if not code or "help=" in code:
                continue
            if pat.search(code):
                hits.append(f"{path.name}:{lineno}: {code[:80]}")
    assert hits == [], f"Hardcoded company references found: {hits}"


def test_b2_belief_update_blocks_deteriorating_value_trap_and_keeps_compounder():
    import bayes_rules

    # Deteriorating value trap across 4 quarterly filings
    bad_cp = {
        "financials": {
            "ttm_net_income": 40.0,
            "ttm_revenue": 800.0,
            "ttm_dividends": 5.0,
            "ttm_buybacks": 0.0,
            "total_shares": 10.6,
        },
        "fy_history": [
            {"fy": 2020, "revenue": 1000.0, "net_income": 100.0},
            {"fy": 2021, "revenue": 950.0, "net_income": 95.0},
            {"fy": 2022, "revenue": 900.0, "net_income": 85.0},
        ],
    }
    p = bayes_rules.BELIEF_PRIOR_P0
    regime = "CONFIRMED"
    for _ in range(4):
        p, _, regime = bayes_rules.update_moat_belief(p, bad_cp, prev_shares=10.0)
    assert p < 0.40
    assert regime == "STOP_BUY"

    # Full simulation check: B2 blocks buying into deteriorating trap
    bars = _make_daily_bars("2022-01-03", 120, unadj_fn=lambda i: 20.0, adj_fn=lambda i: 20.0, rf=0.02)
    cps_bad = []
    for d in (0, 20, 40, 60, 80):
        c = _make_checkpoint(bars[d]["date"], ni_yi=40.0, rf_10y=0.02, fy_history=bad_cp["fy_history"])
        c["financials"]["ttm_revenue"] = 800.0
        c["financials"]["ttm_dividends"] = 5.0
        c["financials"]["total_shares"] = 10.6
        cps_bad.append(c)
    r_b0 = val_backtest.simulate_single_stock(_stock_meta("core", "normal"), bars, cps_bad, use_belief_gate=False)
    r_b2 = val_backtest.simulate_single_stock(_stock_meta("core", "normal"), bars, cps_bad, use_belief_gate=True)
    assert r_b2["belief_blocked_buys"] >= 1
    assert r_b2["mode_a"]["buy_events"] < r_b0["mode_a"]["buy_events"]

    # Healthy compounder keeps P_t >= 0.65 and still buys
    good_cp = {
        "financials": {
            "ttm_net_income": 125.0,
            "ttm_revenue": 1150.0,
            "ttm_dividends": 30.0,
            "ttm_buybacks": 20.0,
            "total_shares": 9.8,
        },
        "fy_history": [
            {"fy": 2020, "revenue": 900.0, "net_income": 90.0},
            {"fy": 2021, "revenue": 1000.0, "net_income": 102.0},
            {"fy": 2022, "revenue": 1080.0, "net_income": 115.0},
        ],
    }
    pg = bayes_rules.BELIEF_PRIOR_P0
    for _ in range(4):
        pg, _, reg_g = bayes_rules.update_moat_belief(pg, good_cp, prev_shares=10.0)
    assert pg >= 0.65
    assert reg_g == "CONFIRMED"


def test_ablation_runner_b0_vs_b2():
    bars = _make_daily_bars("2022-01-03", 100, unadj_fn=lambda i: 100.0, adj_fn=lambda i: 100.0, rf=0.02)
    cps = [_make_checkpoint(bars[d]["date"], rf_10y=0.02) for d in (0, 25, 50, 75)]
    uni = [_stock_meta("core", "high")]
    data_map = {"usTEST": (bars, cps)}
    out = val_backtest.run_ablation(uni, data_map, label="test_offline")
    assert set(out["arms"].keys()) == {"B0", "B2"}
    for arm_name, payload in out["arms"].items():
        assert payload["count"] == 1, arm_name
        assert payload["total_data_leaks"] == 0, arm_name
        assert "A_quality" in payload["groups"], arm_name
    md = val_backtest.render_ablation_report(out)
    assert "B0" in md and "B2" in md
    assert "B1" not in md


def test_extreme_bubble_pe_over_200_still_triggers_mode_b_sell():
    probe = _make_checkpoint("2022-01-03", ni_yi=100.0, shares_yi=10.0, rf_10y=0.02)
    lines = val_backtest.compute_valuation_lines(probe, _stock_meta("core", "high"))
    heavy_px = lines["heavy_buy_line"] * 0.85
    # EPS = 10.0, so price = 2500.0 => PE = 250x (>200) while earnings are healthy (not trough)
    bubble_px = 2500.0

    def px(i: int) -> float:
        return heavy_px if i < 20 else bubble_px

    bars = _make_daily_bars("2022-01-03", 60, unadj_fn=px, adj_fn=px, rf=0.02)
    cps = [
        _make_checkpoint(bars[0]["date"], ni_yi=100.0, shares_yi=10.0, rf_10y=0.02),
        _make_checkpoint(bars[25]["date"], ni_yi=100.0, shares_yi=10.0, rf_10y=0.02),
    ]
    res = val_backtest.simulate_single_stock(_stock_meta("core", "high"), bars, cps)
    assert res["skipped_neg_ni_filings"] == 0
    assert res["valid_filings"] == 2
    assert res["mode_b"]["sell_events"] == 4
    assert res["mode_b"]["final_deployed_pct"] == 0.0


def test_deployed_pct_metrics_track_both_bullets_and_equity_weight():
    probe = _make_checkpoint("2022-01-03", rf_10y=0.02)
    lines = val_backtest.compute_valuation_lines(probe, _stock_meta("core", "high"))
    heavy_px = lines["heavy_buy_line"] * 0.85

    # Buy 2 bullets (25% of cash), then stock 4x -> equity weight rises to ~57% while bullets stay 25%
    def px(i: int) -> float:
        return heavy_px if i < 10 else heavy_px * 4.0

    bars = _make_daily_bars("2022-01-03", 40, unadj_fn=px, adj_fn=px, rf=0.02)
    cps = [_make_checkpoint(bars[0]["date"], rf_10y=0.02)]
    res = val_backtest.simulate_single_stock(_stock_meta("core", "high"), bars, cps)
    ma = res["mode_a"]
    assert math.isclose(ma["max_deployed_pct"], 25.0, abs_tol=1e-3)
    assert math.isclose(ma["final_bullets_pct"], 25.0, abs_tol=1e-3)
    assert ma["max_equity_weight_pct"] >= ma["final_deployed_pct"]
    assert ma["max_equity_weight_pct"] > 50.0


def test_discover_filing_dates_preserves_late_10k_and_q1_10q_37_days_apart():
    facts = {
        "us-gaap": {
            "NetIncomeLoss": {
                "units": {
                    "USD": [
                        {"form": "10-K", "end": "2023-12-31", "filed": "2024-03-25", "val": 100.0},
                        {"form": "10-Q", "end": "2024-03-31", "filed": "2024-05-01", "val": 30.0},
                        # Duplicate amendment/restatement for same period_end within 15 days should collapse
                        {"form": "10-Q", "end": "2024-06-30", "filed": "2024-08-01", "val": 60.0},
                        {"form": "10-Q", "end": "2024-06-29", "filed": "2024-08-10", "val": 61.0},
                    ]
                }
            }
        }
    }
    pairs = val_backtest._discover_filing_dates(facts, "2024-01-01", "2024-12-31")
    period_ends = [pe for pe, _ in pairs]
    assert "2023-12-31" in period_ends
    assert "2024-03-31" in period_ends
    assert len(pairs) == 3


def test_chinabond_xlsx_parser_handles_serial_dates_iso_and_unsorted_rows():
    import io
    import zipfile
    import pit_cn_hk_data

    shared = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<si><t>日期</t></si><si><t>10y</t></si><si><t>1y</t></si>'
        '</sst>'
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>2025-01-02</t></is></c>'
        '<c r="B2" t="s"><v>1</v></c><c r="C2"><v>10.00</v></c><c r="D2"><v>1.6077</v></c></row>'
        '<row r="3"><c r="A3"><v>40912</v></c>'
        '<c r="B3" t="s"><v>1</v></c><c r="C3"><v>10</v></c><c r="D3"><v>3.4395</v></c></row>'
        '<row r="4"><c r="A4" t="inlineStr"><is><t>2025-01-03</t></is></c>'
        '<c r="B4" t="s"><v>2</v></c><c r="C4"><v>1.0</v></c><c r="D4"><v>1.10</v></c></row>'
        '</sheetData></worksheet>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/sharedStrings.xml", shared)
        zf.writestr("xl/worksheets/sheet1.xml", sheet)

    pts = pit_cn_hk_data.parse_chinabond_xlsx_bytes(buf.getvalue())
    assert pts == [("2012-01-04", pytest.approx(0.034395)), ("2025-01-02", pytest.approx(0.016077))]


def test_csindex_h00300_parser_extracts_sorted_daily_close():
    import pit_cn_hk_data

    payload = {
        "code": "200",
        "data": [
            {"tradeDate": "20251231", "close": 6826.62},
            {"tradeDate": "20130101", "close": 2759.37},
            {"tradeDate": "20130102", "close": None},
        ],
    }
    rows = pit_cn_hk_data.parse_csindex_tr_json(payload)
    assert rows == [
        {"date": "2013-01-01", "close": 2759.37},
        {"date": "2025-12-31", "close": 6826.62},
    ]


def test_cn_hk_pit_checkpoint_extraction_enforces_info_publ_date_and_ttm():
    import pit_cn_hk_data

    cn10y = [("2014-01-01", 0.045), ("2015-01-01", 0.035), ("2016-01-01", 0.028)]
    # A-share: PaidInCapital unadjusted shares + InfoPublDate + YTD->TTM
    cn_tables = {
        "income": [
            {"_date": "2014-12-31", "InfoPublDate": "2015-04-20 00:00:00 +0800 CST", "OperatingRevenue": 100e8, "NPParentCompanyOwners": 20e8},
            {"_date": "2015-03-31", "InfoPublDate": "2015-04-28 00:00:00 +0800 CST", "OperatingRevenue": 30e8, "NPParentCompanyOwners": 6e8},
            {"_date": "2015-12-31", "InfoPublDate": "2016-04-22 00:00:00 +0800 CST", "OperatingRevenue": 120e8, "NPParentCompanyOwners": 25e8},
            {"_date": "2016-03-31", "InfoPublDate": "2016-04-29 00:00:00 +0800 CST", "OperatingRevenue": 36e8, "NPParentCompanyOwners": 8e8},
        ],
        "balance": [
            {"_date": "2014-12-31", "InfoPublDate": "2015-04-20", "PaidInCapital": 10e8, "CashEquivalents": 50e8, "InterestBearDebt": 5e8, "TotalCurrentAssets": 80e8, "TotalCurrentLiability": 20e8},
            {"_date": "2016-03-31", "InfoPublDate": "2016-04-29", "PaidInCapital": 12e8, "CashEquivalents": 60e8, "InterestBearDebt": 4e8, "TotalCurrentAssets": 90e8, "TotalCurrentLiability": 22e8},
        ],
        "cashflow": [],
    }
    cn_cps = pit_cn_hk_data.extract_cn_hk_checkpoints(
        market="cn",
        westock_tables=cn_tables,
        cn10y_pts=cn10y,
        yahoo_divs=[("2015-07-01", 1.0)],
        splits_by_date={},
        start_date="2015-01-01",
        end_date="2016-12-31",
        filings_per_year=4,
    )
    assert cn_cps
    c_last = cn_cps[-1]
    # 2016-03-31 TTM = 2015FY (25) + 2016Q1 (8) - 2015Q1 (6) = 27 (in 1e8 CNY)
    assert c_last["financials"]["ttm_net_income"] == pytest.approx(27.0)
    assert c_last["financials"]["total_shares"] == pytest.approx(12.0)
    assert c_last["max_filed"] <= c_last["filed_date"]
    assert c_last["financials"]["ttm_dividends"] == pytest.approx(12.0)

    # HK semi-annual: ReportType="年报"/"中报" + implied shares = ProfitToShareholders / BasicEPS
    hk_tables = {
        "income": [
            {"_date": "2014-12-31", "ReportType": "年报", "InfoPublDate": "2015-03-20", "OperatingIncome": 200e8, "ProfitToShareholders": 40e8, "BasicEPS": 4.0},
            {"_date": "2015-06-30", "ReportType": "中报", "InfoPublDate": "2015-08-20", "OperatingIncome": 110e8, "ProfitToShareholders": 22e8, "BasicEPS": 2.2},
            {"_date": "2015-12-31", "ReportType": "年报", "InfoPublDate": "2016-03-22", "OperatingIncome": 240e8, "ProfitToShareholders": 50e8, "BasicEPS": 5.0},
            {"_date": "2016-06-30", "ReportType": "中报", "InfoPublDate": "2016-08-18", "OperatingIncome": 130e8, "ProfitToShareholders": 28e8, "BasicEPS": 2.8},
        ],
        "balance": [
            {"_date": "2016-06-30", "ReportType": "中报", "InfoPublDate": "2016-08-18", "Cash": 80e8, "LongTermLoan": 10e8, "TotalCurrentAssets": 120e8, "TotalCurrentLiability": 30e8},
        ],
        "cashflow": [],
    }
    hk_cps = pit_cn_hk_data.extract_cn_hk_checkpoints(
        market="hk",
        westock_tables=hk_tables,
        cn10y_pts=cn10y,
        yahoo_divs=[],
        splits_by_date={},
        start_date="2015-01-01",
        end_date="2016-12-31",
        filings_per_year=2,
    )
    hk_last = hk_cps[-1]
    # 2016H1 TTM = 2015FY (50) + 2016H1 (28) - 2015H1 (22) = 56
    assert hk_last["financials"]["ttm_net_income"] == pytest.approx(56.0)
    assert hk_last["financials"]["total_shares"] == pytest.approx(10.0)
    assert hk_last["max_filed"] <= hk_last["filed_date"]


def test_semiannual_filings_scale_bullets_and_belief_lookback():
    bars = _make_daily_bars("2022-01-03", 120, unadj_fn=lambda i: 40.0, adj_fn=lambda i: 40.0, rf=0.02)
    cps = [_make_checkpoint(bars[d]["date"], ni_yi=100.0, rf_10y=0.02) for d in (0, 30, 60, 90)]
    meta = {**_stock_meta("core", "high"), "market": "hk", "filings_per_year": 2}
    res = val_backtest.simulate_single_stock(meta, bars, cps)
    # Deep value price 40 -> heavy buy on semi-annual schedule deploys 50% (4 bullets) per filing -> full in 2 filings
    assert res["mode_a"]["filings_to_full"] == 2
    assert res["mode_a"]["trades"][0]["bullets"] == pytest.approx(4.0)

    # Also verify B2 dilution lookback uses -2 filings (1Y) for semi-annual reporters vs -4 for quarterly
    cps_dilute = []
    for idx, d in enumerate((0, 30, 60)):
        c = _make_checkpoint(bars[d]["date"], ni_yi=100.0, rf_10y=0.02)
        c["financials"]["total_shares"] = 10.0 if idx < 2 else 11.0  # +10% dilution after 2 filings
        cps_dilute.append(c)
    meta_q = {**_stock_meta("core", "high"), "market": "hk", "filings_per_year": 4}
    r_q = val_backtest.simulate_single_stock(meta_q, bars, cps_dilute, use_belief_gate=True)
    r_sa = val_backtest.simulate_single_stock(meta, bars, cps_dilute, use_belief_gate=True)
    assert r_sa["final_belief_p"] < r_q["final_belief_p"]


def test_hk_cny_fx_translation_accrues_into_stock_nav():
    # Flat HKD adj_close=100, HKDCNY FX rises +10% AFTER T+1 buy day (index 1 -> index 2)
    bars = []
    d0 = date.fromisoformat("2022-01-03")
    for i in range(60):
        d = (d0 + timedelta(days=i)).isoformat()
        bars.append({
            "date": d,
            "unadj_close": 40.0,
            "adj_close": 100.0,
            "split_ratio": 1.0,
            "rf_10y": 0.0,
            "tier2_tr": 100.0,
            "fx_to_base": 0.90 if i <= 1 else 0.99,  # +10% HKD appreciation vs CNY after T+1 buy
        })
    cps = [_make_checkpoint(bars[0]["date"], ni_yi=100.0, rf_10y=0.0)]
    meta = {**_stock_meta("core", "high"), "market": "hk", "filings_per_year": 4}
    res = val_backtest.simulate_single_stock(meta, bars, cps)
    # Deployed 25% (heavy) on day 0 -> day 1 FX +10% raises stock leg +10% => NAV = 0.75 + 0.25*1.10 = 1.025
    assert res["stock_bh_final_nav"] == pytest.approx(1.10, abs=1e-4)
    assert res["mode_a"]["final_nav"] == pytest.approx(1.025, abs=1e-4)


def test_chinabond_xlsx_parser_extracts_3m_short_term_tbill():
    import io
    import zipfile
    import pit_cn_hk_data

    shared = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<si><t>日期</t></si><si><t>10y</t></si><si><t>3m</t></si>'
        '</sst>'
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>2025-01-02</t></is></c>'
        '<c r="B2" t="s"><v>1</v></c><c r="C2"><v>10.00</v></c><c r="D2"><v>1.6077</v></c></row>'
        '<row r="3"><c r="A3" t="inlineStr"><is><t>2025-01-02</t></is></c>'
        '<c r="B3" t="s"><v>2</v></c><c r="C3"><v>0.25</v></c><c r="D3"><v>1.0500</v></c></row>'
        '<row r="4"><c r="A4"><v>40912</v></c>'
        '<c r="B4" t="s"><v>2</v></c><c r="C4"><v>0.25</v></c><c r="D4"><v>2.7500</v></c></row>'
        '</sheetData></worksheet>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/sharedStrings.xml", shared)
        zf.writestr("xl/worksheets/sheet1.xml", sheet)

    pts_3m = pit_cn_hk_data.parse_chinabond_xlsx_bytes(buf.getvalue(), tenor_years=0.25, tenor_label="3m")
    pts_10y = pit_cn_hk_data.parse_chinabond_xlsx_bytes(buf.getvalue())
    assert pts_3m == [("2012-01-04", pytest.approx(0.0275)), ("2025-01-02", pytest.approx(0.0105))]
    assert pts_10y == [("2025-01-02", pytest.approx(0.016077))]


def test_idle_cash_accrues_short_term_tbill_while_tier1_and_dcf_use_10y():
    # 366 daily bars -> 365 calendar days from start_idx=1 to end_idx=366
    bars = []
    d0 = date.fromisoformat("2022-01-03")
    for i in range(367):
        d = (d0 + timedelta(days=i)).isoformat()
        bars.append({
            "date": d,
            "unadj_close": 900.0,  # far above fair line -> 0% deployed
            "adj_close": 900.0,
            "split_ratio": 1.0,
            "rf_10y": 0.04,
            "cash_rf": 0.01,
            "tier2_tr": 100.0,
        })
    cps = [_make_checkpoint(bars[0]["date"], ni_yi=100.0, rf_10y=0.04)]
    meta = _stock_meta("core", "high")
    # Confirm DCF line uses rf_10y=0.04 (core floor max(0.04+0.05, 0.085) = 0.09, not 0.085 from 0.01)
    lines = val_backtest.compute_valuation_lines(cps[0], meta, rf_override=0.04)
    assert lines is not None and lines["r"] == pytest.approx(0.09)

    res = val_backtest.simulate_single_stock(meta, bars, cps)
    assert res["mode_a"]["buy_events"] == 0
    assert res["tbill_final_nav"] == pytest.approx(1.01, abs=1e-3)
    assert res["tier1_final_nav"] == pytest.approx(1.04, abs=1e-3)
    assert res["mode_a"]["final_nav"] == pytest.approx(res["tbill_final_nav"], abs=1e-4)
    assert res["mode_b"]["final_nav"] == pytest.approx(res["tbill_final_nav"], abs=1e-4)
    assert res["mode_a"]["beat_tier1"] is False


def test_split_on_t_plus_1_and_mid_quarter_scales_shares_and_sell_anchor():
    probe = _make_checkpoint("2022-01-03", ni_yi=100.0, shares_yi=10.0, rf_10y=0.02)
    pre_lines = val_backtest.compute_valuation_lines(probe, _stock_meta("core", "high"))
    post_fair_5x = pre_lines["fair_buy_line"] / 5.0
    post_sell_5x = pre_lines["sell_line"] / 5.0
    expensive_post_split = post_fair_5x * 1.40

    # Case A: Filing filed on bars[0], 5:1 split lands on T+1 decision date (bars[1] == start_idx).
    # Unadjusted price looks cheap vs pre-split fair line, but is 1.40x post-split fair line => 0 buys.
    bars_a = _make_daily_bars(
        "2022-01-03",
        30,
        unadj_fn=lambda i: pre_lines["fair_buy_line"] * 1.40 if i == 0 else expensive_post_split,
        adj_fn=lambda i: expensive_post_split,
        rf=0.02,
        splits={1: 5.0},
    )
    cps_a = [_make_checkpoint(bars_a[0]["date"], ni_yi=100.0, shares_yi=10.0, rf_10y=0.02)]
    res_a = val_backtest.simulate_single_stock(_stock_meta("core", "high"), bars_a, cps_a)
    assert res_a["mode_a"]["buy_events"] == 0
    assert res_a["mode_b"]["buy_events"] == 0
    assert res_a["recent_filings"][0]["fair"] == pytest.approx(post_fair_5x, rel=1e-2)
    assert res_a["recent_filings"][0]["sell"] == pytest.approx(post_sell_5x, rel=1e-2)

    # Case B: Reverse split (0.2) mid-quarter while holding => 0 fake sells; then 4:1 forward split + real rally => 4 sells.
    heavy_px = pre_lines["heavy_buy_line"] * 0.85
    def px_rev(i: int) -> float:
        return heavy_px if i < 10 else heavy_px * 5.0

    bars_b = _make_daily_bars("2022-01-03", 30, unadj_fn=px_rev, adj_fn=lambda i: heavy_px, rf=0.02, splits={10: 0.2})
    cps_b = [_make_checkpoint(bars_b[0]["date"], ni_yi=100.0, shares_yi=10.0, rf_10y=0.02)]
    res_b = val_backtest.simulate_single_stock(_stock_meta("core", "high"), bars_b, cps_b)
    assert res_b["mode_b"]["buy_events"] == 1
    assert res_b["mode_b"]["sell_events"] == 0

    rally_after_4x = (pre_lines["sell_line"] / 4.0) * 1.55
    def unadj_fwd(i: int) -> float:
        return heavy_px if i < 10 else (heavy_px / 4.0 if i < 15 else rally_after_4x)

    def adj_fwd(i: int) -> float:
        return heavy_px if i < 15 else rally_after_4x * 4.0

    bars_c = _make_daily_bars("2022-01-03", 30, unadj_fn=unadj_fwd, adj_fn=adj_fwd, rf=0.02, splits={10: 4.0})
    res_c = val_backtest.simulate_single_stock(_stock_meta("core", "high"), bars_c, cps_b)
    assert res_c["mode_b"]["sell_events"] == 4
    assert res_c["mode_b"]["final_deployed_pct"] == 0.0


def test_diagnose_missed_buys_computes_closest_and_median_fair_gap():
    meta = _stock_meta("core", "high")
    probe = _make_checkpoint("2022-01-03", ni_yi=100.0, shares_yi=10.0, rf_10y=0.02)
    lines = val_backtest.compute_valuation_lines(probe, meta)
    fair = lines["fair_buy_line"]
    mults = [1.80, 1.40, 1.08, 1.50, 1.60, 1.25]

    bars = _make_daily_bars("2022-01-03", 180, unadj_fn=lambda i: fair * mults[min(i // 25, 5)], adj_fn=lambda i: fair * mults[min(i // 25, 5)], rf=0.02)
    cps = [_make_checkpoint(bars[idx * 25]["date"], ni_yi=100.0, shares_yi=10.0, rf_10y=0.02) for idx in range(6)]
    diag = val_backtest.diagnose_missed_buys(meta, bars, cps)
    assert diag["valid_filings"] == 6
    assert diag["min_px_to_fair"] == pytest.approx(1.08, rel=1e-2)
    assert diag["closest_date"] == bars[51]["date"]
    assert diag["median_px_to_fair"] == pytest.approx(1.45, rel=1e-2)
    assert diag["within_15pct_count"] == 1


def test_belief_gate_volatile_exemption_skips_volatile_but_blocks_core():
    deteriorating_fy = [
        {"fy": 2019, "revenue": 1000.0, "net_income": 200.0},
        {"fy": 2020, "revenue": 900.0, "net_income": 150.0},
        {"fy": 2021, "revenue": 800.0, "net_income": 100.0},
    ]
    bars = _make_daily_bars("2022-01-03", 180, unadj_fn=lambda i: 40.0, adj_fn=lambda i: 40.0, rf=0.02)
    cps = [
        _make_checkpoint(bars[idx * 25]["date"], ni_yi=70.0, shares_yi=10.0, div_yi=0.0, rf_10y=0.02, fy_history=deteriorating_fy)
        for idx in range(6)
    ]
    r_vol = val_backtest.simulate_single_stock(
        _stock_meta("volatile", "normal"), bars, cps, use_belief_gate=True, belief_exempt_tiers=("volatile",)
    )
    r_core = val_backtest.simulate_single_stock(
        _stock_meta("core", "normal"), bars, cps, use_belief_gate=True, belief_exempt_tiers=("volatile",)
    )
    assert r_vol["belief_blocked_buys"] == 0
    assert r_vol["mode_a"]["buy_events"] > 1
    assert r_vol["mode_a"]["max_deployed_pct"] > r_core["mode_a"]["max_deployed_pct"]
    assert r_core["belief_blocked_buys"] >= 4
    # Filing 1 transitions P_0=0.65 -> 0.404 (CAUTIOUS, 1 bullet cap); filings 2-6 hit STOP_BUY (<0.40)
    assert r_core["mode_a"]["buy_events"] == 1
    assert r_core["mode_a"]["final_bullets_pct"] == pytest.approx(12.5, abs=1e-3)


def test_high_certainty_core_floor_preserves_min_core_slice_and_resets_only_on_rebuy():
    probe = _make_checkpoint("2022-01-03", ni_yi=100.0, shares_yi=10.0, rf_10y=0.02)
    meta_high = _stock_meta("core", "high")
    meta_norm = _stock_meta("core", "normal")
    lines_h = val_backtest.compute_valuation_lines(probe, meta_high)
    lines_n = val_backtest.compute_valuation_lines(probe, meta_norm)
    heavy_h = lines_h["heavy_buy_line"] * 0.85
    heavy_n = lines_n["heavy_buy_line"] * 0.85

    def make_rally(heavy: float, sell_anchor: float):
        def fn(i: int) -> float:
            if i < 40:
                return heavy
            if i < 55:
                return sell_anchor * 1.80
            return sell_anchor * 2.50
        return fn

    bars_h = _make_daily_bars("2022-01-03", 70, unadj_fn=make_rally(heavy_h, lines_h["sell_line"]), adj_fn=make_rally(heavy_h, lines_h["sell_line"]), rf=0.02)
    cps_h = [_make_checkpoint(bars_h[idx * 8]["date"], ni_yi=100.0, shares_yi=10.0, rf_10y=0.02) for idx in range(4)]
    res_h = val_backtest.simulate_single_stock(meta_high, bars_h, cps_h, high_certainty_min_core_pct=25.0)
    mb_h = res_h["mode_b"]
    assert mb_h["sell_events"] == 4
    assert mb_h["final_bullets_pct"] == pytest.approx(25.0, abs=1e-3)
    assert mb_h["final_deployed_pct"] > 0.0
    assert mb_h["total_sell_cycles"] == 1

    # Normal certainty still liquidates to 0% at L4 even with high_certainty_min_core_pct=25.0
    bars_n = _make_daily_bars("2022-01-03", 70, unadj_fn=make_rally(heavy_n, lines_n["sell_line"]), adj_fn=make_rally(heavy_n, lines_n["sell_line"]), rf=0.02)
    cps_n = [_make_checkpoint(bars_n[idx * 8]["date"], ni_yi=100.0, shares_yi=10.0, rf_10y=0.02) for idx in range(4)]
    res_n = val_backtest.simulate_single_stock(meta_norm, bars_n, cps_n, high_certainty_min_core_pct=25.0)
    assert res_n["mode_b"]["sell_events"] == 4
    assert res_n["mode_b"]["final_bullets_pct"] == pytest.approx(0.0, abs=1e-3)
    assert res_n["mode_b"]["final_deployed_pct"] == 0.0


def test_sell_ablation_runner_selects_us_winner_and_evaluates_holdout():
    probe = _make_checkpoint("2022-01-03", ni_yi=100.0, shares_yi=10.0, rf_10y=0.02)
    meta = {**_stock_meta("core", "high"), "group": "A_quality"}
    lines = val_backtest.compute_valuation_lines(probe, meta)
    heavy = lines["heavy_buy_line"] * 0.85

    def px(i: int) -> float:
        return heavy if i < 40 else lines["sell_line"] * 2.20

    bars = _make_daily_bars("2022-01-03", 70, unadj_fn=px, adj_fn=px, rf=0.02)
    cps = [_make_checkpoint(bars[idx * 8]["date"], ni_yi=100.0, shares_yi=10.0, rf_10y=0.02) for idx in range(4)]
    uni = [meta]
    dmap = {meta["symbol"]: (bars, cps)}
    out = val_backtest.run_sell_ablation(uni, dmap, holdout_universe=uni, holdout_data_map=dmap, label="test_sell")
    assert set(out["arms"].keys()) == {
        "S0_base",
        "S1_wide",
        "S2_core25",
        "S3_core50",
        "S4_wide_core25",
        "S5_wide_core25_t65",
    }
    assert out["selected_arm"] in out["arms"]
    assert "holdout" in out and out["holdout"]["verdict"] in ("KEEP", "DISCARD")
    md = val_backtest.render_sell_ablation_report(out)
    assert "S0_base" in md and "S5_wide_core25_t65" in md and out["selected_arm"] in md


def test_yahoo_events_p2_ts_extends_past_end_date_to_capture_post_cutoff_splits():
    from datetime import datetime, timezone

    end_dt = date(2025, 12, 31)
    future_now = int(datetime(2026, 12, 26, tzinfo=timezone.utc).timestamp())
    p2_future = val_backtest.yahoo_events_p2_ts(end_dt, now_ts=future_now)
    assert p2_future >= future_now + 5 * 86400

    # When end_date is already ahead of now_ts, preserve end_date + 5d buffer
    past_now = int(datetime(2024, 6, 1, tzinfo=timezone.utc).timestamp())
    end_ts = int(datetime(2025, 12, 31, tzinfo=timezone.utc).timestamp())
    p2_end = val_backtest.yahoo_events_p2_ts(end_dt, now_ts=past_now)
    assert p2_end == end_ts + 5 * 86400


def test_merge_daily_bars_calibrates_constant_post_cutoff_split_and_warns_on_nonconstant():
    import pit_cn_hk_data

    # 10 overlapping trading days + 3 pre-primary fallback days
    dates = [f"2020-01-{d:02d}" for d in range(2, 15)]
    # Post-cutoff 1-for-25 split missing from events.splits: Yahoo close is divided by 25 across all days
    yahoo_rows = [{"date": d, "y_close": 4.0, "adj_close": 4.0} for d in dates]
    primary_bars = [{"date": d, "last": 100.0} for d in dates[3:]]
    sp_rows = [{"date": d, "adj_close": 1000.0} for d in dates]
    h300_rows = [{"date": d, "close": 3000.0} for d in dates]
    rf_pts = [("2020-01-01", 0.03)]

    mb_us, audit_us = val_backtest._merge_daily_bars(
        yahoo_rows, {}, primary_bars, sp_rows, rf_pts, end_date="2020-01-31"
    )
    assert len(mb_us) == len(dates)
    assert audit_us["yahoo_fallback_scale"] == pytest.approx(25.0, rel=1e-6)
    assert audit_us["splice_warning"] is None
    assert all(b["unadj_close"] == pytest.approx(100.0, rel=1e-6) for b in mb_us)

    mb_cn, audit_cn = pit_cn_hk_data.merge_cn_hk_daily_bars(
        market="cn",
        yahoo_rows=yahoo_rows,
        splits_by_date={},
        tk_bars=primary_bars,
        h00300_rows=h300_rows,
        cn10y_pts=rf_pts,
        end_date="2020-01-31",
    )
    assert len(mb_cn) == len(dates)
    assert audit_cn["yahoo_fallback_scale"] == pytest.approx(25.0, rel=1e-6)
    assert audit_cn["splice_warning"] is None
    assert all(b["unadj_close"] == pytest.approx(100.0, rel=1e-6) for b in mb_cn)

    # Non-constant ticker-reuse ratios must emit UserWarning and leave fallback unscaled (scale == 1.0)
    mixed_primary = [
        {"date": d, "last": 100.0 * (0.35 if i % 2 == 0 else 1.25)}
        for i, d in enumerate(dates[3:])
    ]
    with pytest.warns(UserWarning, match="Non-constant"):
        mb_warn_us, audit_warn_us = val_backtest._merge_daily_bars(
            yahoo_rows, {}, mixed_primary, sp_rows, rf_pts, end_date="2020-01-31"
        )
    assert audit_warn_us["yahoo_fallback_scale"] == 1.0
    assert audit_warn_us["splice_warning"] is not None
    assert all(b["unadj_close"] == pytest.approx(4.0, rel=1e-6) for b in mb_warn_us[:3])

    with pytest.warns(UserWarning, match="Non-constant"):
        mb_warn_cn, audit_warn_cn = pit_cn_hk_data.merge_cn_hk_daily_bars(
            market="cn",
            yahoo_rows=yahoo_rows,
            splits_by_date={},
            tk_bars=mixed_primary,
            h00300_rows=h300_rows,
            cn10y_pts=rf_pts,
            end_date="2020-01-31",
        )
    assert audit_warn_cn["yahoo_fallback_scale"] == 1.0
    assert audit_warn_cn["splice_warning"] is not None
    assert all(b["unadj_close"] == pytest.approx(4.0, rel=1e-6) for b in mb_warn_cn[:3])


def test_discover_filing_dates_respects_pre_2012_start_date():
    facts = {
        "us-gaap": {
            "NetIncomeLoss": {
                "units": {
                    "USD": [
                        {"form": "10-K", "end": "2010-12-31", "filed": "2011-02-22", "val": 100},
                        {"form": "10-Q", "end": "2011-03-31", "filed": "2011-04-26", "val": 25},
                        {"form": "10-K", "end": "2012-12-31", "filed": "2013-02-26", "val": 120},
                    ]
                }
            }
        }
    }
    pre_2012 = val_backtest._discover_filing_dates(facts, "2011-01-01", "2015-12-31")
    assert ("2010-12-31", "2011-02-22") in pre_2012
    assert ("2011-03-31", "2011-04-26") in pre_2012
    assert ("2012-12-31", "2013-02-26") in pre_2012

    from_2013 = val_backtest._discover_filing_dates(facts, "2013-01-01", "2015-12-31")
    assert ("2010-12-31", "2011-02-22") not in from_2013
    assert ("2012-12-31", "2013-02-26") in from_2013


def test_slice_cohort_window_resets_entry_without_leaks():
    bars = []
    d0 = date.fromisoformat("2011-01-03")
    for i in range(6 * 365):
        d = (d0 + timedelta(days=i)).isoformat()
        is_split = d == "2014-06-02"
        bars.append({
            "date": d,
            "unadj_close": 40.0 if d < "2014-06-02" else 20.0,
            "adj_close": 40.0,
            "split_ratio": 2.0 if is_split else 1.0,
            "rf_10y": 0.03,
            "cash_rf": 0.01,
            "tier2_tr": 100.0 + i * 0.05,
        })
    fy_hist = [
        {
            "fy": yr,
            "revenue": 1000.0,
            "operating_profit": 200.0,
            "net_income": 150.0,
            "ocf": 180.0,
            "capex": 20.0,
            "fcf": 160.0,
            "equity": 500.0,
            "total_debt": 50.0,
            "broad_cash": 200.0,
        }
        for yr in range(2005, 2011)
    ]
    cps = []
    for yr in range(2011, 2017):
        c = _make_checkpoint(f"{yr}-02-20", ni_yi=150.0, shares_yi=10.0, rf_10y=0.03, fy_history=fy_hist)
        c["financials"].update({
            "ttm_revenue": 1000.0,
            "ttm_operating_profit": 200.0,
            "ttm_ocf": 180.0,
            "ttm_capex": 20.0,
            "ttm_fcf": 160.0,
            "total_debt": 50.0,
            "cash_and_equivalents": 200.0,
            "total_equity": 500.0,
            "total_assets": 700.0,
            "total_liabilities": 200.0,
            "current_assets": 300.0,
            "current_liabilities": 100.0,
        })
        cps.append(c)

    sub_bars, sub_cps, is_active = val_backtest.slice_cohort_window(
        bars, cps, start_date="2013-01-01", end_date="2016-12-31"
    )
    assert is_active is True
    assert all("2013-01-01" <= cp["filed_date"] <= "2016-12-31" for cp in sub_cps)
    assert sub_bars[-1]["date"] <= "2016-12-31"

    _, _, is_active_late = val_backtest.slice_cohort_window(
        bars, [cp for cp in cps if cp["filed_date"] >= "2015-01-01"], start_date="2013-01-01", end_date="2016-12-31"
    )
    assert is_active_late is False

    res = val_backtest.simulate_single_stock_v2(
        _stock_meta("core", "high"), sub_bars, sub_cps, v2_mode="dcf"
    )
    assert res["start_date"] >= "2013-01-01"
    assert res["data_leaks"] == 0



