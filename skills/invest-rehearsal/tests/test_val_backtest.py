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
        for name in ("val_rehearsal.py", "val_backtest.py", "pit_us_data.py", "bayes_rules.py")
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


