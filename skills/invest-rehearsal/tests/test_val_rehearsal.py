"""Offline unit tests for Buffett valuation calibration engine (val_rehearsal.py)."""

from __future__ import annotations

import math
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = TESTS_DIR.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
VALUATION_SCRIPTS = SKILL_DIR.parent / "valuation" / "scripts"

for p in (str(SCRIPTS_DIR), str(VALUATION_SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import dcf_scenario  # noqa: E402
import val_rehearsal  # noqa: E402

REGISTRY_PATH = SKILL_DIR / "cases" / "buffett_val_v1.json"


def _aapl_2016q4_fixture() -> dict:
    """AAPL FY2016 10-K point-in-time fixture (monetary units: 亿 USD, shares: 亿股)."""
    return {
        "snapshot_id": "us_aapl_2016q4",
        "company": "Apple Inc.",
        "symbol": "usAAPL",
        "market": "us",
        "split": "train",
        "as_of": "2016-11-01",
        "buffett_action": "BUY_HEAVY",
        "quality_tier": "优秀",
        "risk_tier": "core",
        "certainty_tier": "high",
        "price": 111.49,
        "price_date": "2016-11-01",
        "rf_10y": 0.0183,
        "rf_date": "2016-11-01",
        "financials": {
            "ttm_net_income": 456.87,
            "ttm_revenue": 2156.39,
            "ttm_dividends": 119.65,
            "ttm_buybacks": 297.22,
            "total_shares": 53.3231,
            "cash_and_equivalents": 204.84,
            "short_term_investments": 466.71,
            "long_term_marketable_securities": 1704.30,
            "cash_includes_st": False,
            "short_term_debt": 116.05,
            "long_term_debt": 754.27,
            "total_debt": 870.32,
            "current_assets": 1068.69,
            "current_liabilities": 790.06,
        },
        "fy_history": [
            {"fy": 2011, "revenue": 1082.49, "net_income": 259.22},
            {"fy": 2012, "revenue": 1565.08, "net_income": 417.33},
            {"fy": 2013, "revenue": 1709.10, "net_income": 370.37},
            {"fy": 2014, "revenue": 1827.95, "net_income": 395.10},
            {"fy": 2015, "revenue": 2337.15, "net_income": 533.94},
            {"fy": 2016, "revenue": 2156.39, "net_income": 456.87},
        ],
        "audit": {
            "ok": True,
            "data_leak": False,
            "max_filed": "2016-10-26",
            "price_date": "2016-11-01",
            "rf_date": "2016-11-01",
        },
    }


def _net_debt_fixture(snapshot_id: str = "us_debt_test", split: str = "train") -> dict:
    return {
        "snapshot_id": snapshot_id,
        "company": "DebtCo",
        "symbol": "usDEBT",
        "market": "us",
        "split": split,
        "as_of": "2020-12-31",
        "buffett_action": "HOLD_NO_BUY",
        "quality_tier": "合格",
        "risk_tier": "core",
        "certainty_tier": "normal",
        "price": 50.0,
        "price_date": "2020-12-31",
        "rf_10y": 0.0093,
        "rf_date": "2020-12-31",
        "financials": {
            "ttm_net_income": 30.0,
            "ttm_revenue": 400.0,
            "ttm_dividends": 9.0,
            "ttm_buybacks": 0.0,
            "total_shares": 10.0,
            "cash_and_equivalents": 15.0,
            "short_term_investments": 0.0,
            "long_term_marketable_securities": 0.0,
            "cash_includes_st": False,
            "short_term_debt": 20.0,
            "long_term_debt": 80.0,
            "total_debt": 100.0,
            "current_assets": 60.0,
            "current_liabilities": 70.0,
        },
        "fy_history": [
            {"fy": 2017, "revenue": 350.0, "net_income": 25.0},
            {"fy": 2018, "revenue": 370.0, "net_income": 27.0},
            {"fy": 2019, "revenue": 385.0, "net_income": 28.5},
            {"fy": 2020, "revenue": 400.0, "net_income": 30.0},
        ],
        "audit": {
            "ok": True,
            "data_leak": False,
            "max_filed": "2020-11-10",
            "price_date": "2020-12-31",
            "rf_date": "2020-12-31",
        },
    }


def test_buffett_registry_schema_and_disjoint_splits():
    records = val_rehearsal.load_val_registry(REGISTRY_PATH)
    assert len(records) >= 20
    train = [r for r in records if r["split"] == "train"]
    holdout = [r for r in records if r["split"] == "holdout"]
    train_syms = {r["symbol"] for r in train}
    holdout_syms = {r["symbol"] for r in holdout}
    assert train_syms.isdisjoint(holdout_syms)

    expected_actions = {"BUY_HEAVY", "BUY_FAIR", "HOLD_NO_BUY", "TRIM_OVERVALUED"}
    assert expected_actions.issubset({r["buffett_action"] for r in train})
    assert expected_actions.issubset({r["buffett_action"] for r in holdout})

    seen_ids = set()
    for r in records:
        assert r["snapshot_id"] not in seen_ids
        seen_ids.add(r["snapshot_id"])
        assert r["market"] == "us"
        assert r["ref_13f_price"] > 0


def test_asymmetric_reward_matrix():
    assert val_rehearsal.score_prediction("TRIM_OVERVALUED", "BUY_HEAVY") == -25
    assert val_rehearsal.score_prediction("TRIM_OVERVALUED", "BUY_FAIR") == -15
    assert val_rehearsal.score_prediction("TRIM_OVERVALUED", "TRIM_OVERVALUED") == 15
    assert val_rehearsal.score_prediction("BUY_HEAVY", "BUY_HEAVY") == 12
    assert val_rehearsal.score_prediction("BUY_HEAVY", "HOLD_NO_BUY") == -6
    assert val_rehearsal.score_prediction("BUY_FAIR", "BUY_FAIR") == 10
    assert val_rehearsal.score_prediction("HOLD_NO_BUY", "HOLD_NO_BUY") == 8
    assert val_rehearsal.score_prediction("TRIM_OVERVALUED", "BUY_HEAVY") < val_rehearsal.score_prediction(
        "BUY_HEAVY", "HOLD_NO_BUY"
    )


def test_derive_deterministic_g1_no_hindsight():
    stagnant = [
        {"fy": 2021, "revenue": 100.0, "net_income": 20.0},
        {"fy": 2022, "revenue": 102.0, "net_income": 19.8},
        {"fy": 2023, "revenue": 104.0, "net_income": 19.5},
        {"fy": 2024, "revenue": 105.0, "net_income": 19.4},
    ]
    g_lo, g_mid, g_hi = val_rehearsal.derive_g1_from_history(stagnant)
    assert g_mid <= 0.05
    assert 0.02 <= g_lo < g_mid < g_hi <= 0.15

    fast_growth = [
        {"fy": 2019, "revenue": 100.0, "net_income": 10.0},
        {"fy": 2020, "revenue": 130.0, "net_income": 14.0},
        {"fy": 2021, "revenue": 170.0, "net_income": 20.0},
        {"fy": 2022, "revenue": 220.0, "net_income": 28.0},
        {"fy": 2023, "revenue": 290.0, "net_income": 40.0},
        {"fy": 2024, "revenue": 380.0, "net_income": 55.0},
    ]
    f_lo, f_mid, f_hi = val_rehearsal.derive_g1_from_history(fast_growth)
    assert f_mid == 0.12
    assert f_lo == 0.09
    assert f_hi == 0.15


def test_v0_matches_dcf_scenario_and_r1_net_cash_math():
    aapl = _aapl_2016q4_fixture()
    g1s = val_rehearsal.derive_g1_from_history(aapl["fy_history"])
    base = aapl["financials"]["ttm_net_income"]
    shares = aapl["financials"]["total_shares"]
    payout = aapl["financials"]["ttm_dividends"] / base
    r = max(aapl["rf_10y"] + 0.055, 0.100)  # legacy pre-R3 core rate for v0/v1 ablation parity

    ref_v0 = dcf_scenario.analyze(
        base=base,
        g1s=g1s,
        g2=0.03,
        r=r,
        years=5,
        shares=shares,
        deep=0.35,
        std=0.30,
        price=aapl["price"],
        payout=payout,
        rf=aapl["rf_10y"],
        ps_unit="USD",
    )
    out_v0 = val_rehearsal.evaluate_snapshot(aapl, rule_version="v0")
    assert out_v0["excess_net_cash_conserv"] == 0.0
    assert math.isclose(out_v0["neutral_ps"], ref_v0["per"][1], abs_tol=1e-4)
    assert math.isclose(out_v0["fair_buy_line"], ref_v0["zone"]["hi"], abs_tol=1e-4)
    assert math.isclose(out_v0["heavy_buy_line"], ref_v0["zone"]["lo"], abs_tol=1e-4)
    assert aapl["price"] > out_v0["fair_buy_line"]

    # Verify R1 exact math
    nc = val_rehearsal.compute_excess_net_cash(aapl)
    expected_broad = 204.84 + 466.71 + 1704.30
    expected_non_debt_cl = 790.06 - 116.05
    expected_non_cash_ca = 1068.69 - (204.84 + 466.71)
    expected_buf = max(0.02 * 2156.39, expected_non_debt_cl - expected_non_cash_ca)
    expected_gross = max(0.0, expected_broad - 870.32 - expected_buf)
    expected_conserv = expected_gross * 0.85
    expected_yield = min(max(0.0183 * 0.80, 0.01), 0.045)
    expected_int = expected_gross * expected_yield * 0.75

    assert math.isclose(nc["broad_cash"], expected_broad, abs_tol=1e-4)
    assert math.isclose(nc["op_buffer"], expected_buf, abs_tol=1e-4)
    assert math.isclose(nc["excess_gross"], expected_gross, abs_tol=1e-4)
    assert math.isclose(nc["excess_conserv"], expected_conserv, abs_tol=1e-4)
    assert math.isclose(nc["interest_deduction"], expected_int, abs_tol=1e-4)

    out_v1 = val_rehearsal.evaluate_snapshot(aapl, rule_version="v1_r1_net_cash")
    op_base = max(base * 0.50, base - expected_int)
    expected_neut_val = dcf_scenario.dcf(op_base, g1s[1], 0.03, r, 5) + expected_conserv
    expected_pess_val = dcf_scenario.dcf(op_base, g1s[0], 0.03, r, 5) + expected_conserv
    assert math.isclose(out_v1["neutral_ps"], expected_neut_val / shares, abs_tol=1e-4)
    assert math.isclose(out_v1["fair_buy_line"], expected_neut_val * 0.70 / shares, abs_tol=1e-4)
    expected_heavy = min(expected_pess_val * 0.85, expected_neut_val * 0.65) / shares
    assert math.isclose(out_v1["heavy_buy_line"], expected_heavy, abs_tol=1e-4)
    assert out_v1["neutral_ps"] > out_v0["neutral_ps"]

    # Net-debt company: excess_net_cash == 0 -> v1 identical to v0
    debt = _net_debt_fixture()
    d0 = val_rehearsal.evaluate_snapshot(debt, rule_version="v0")
    d1 = val_rehearsal.evaluate_snapshot(debt, rule_version="v1_r1_net_cash")
    assert d1["excess_net_cash_conserv"] == 0.0
    assert math.isclose(d1["neutral_ps"], d0["neutral_ps"], abs_tol=1e-6)
    assert math.isclose(d1["fair_buy_line"], d0["fair_buy_line"], abs_tol=1e-6)
    assert math.isclose(d1["heavy_buy_line"], d0["heavy_buy_line"], abs_tol=1e-6)


def test_promotion_gate_rejects_overpay_or_holdout_regression():
    def _mk(tr_score, tr_overpay, tr_leak, ho_score, ho_overpay, ho_leak):
        return {
            "rule_version": "test",
            "train": {
                "cases_evaluated": 5,
                "total_score": tr_score,
                "overpay_buy_count": tr_overpay,
                "data_leak_count": tr_leak,
                "exact_acc": 0.6,
                "directional_acc": 0.8,
                "buy_recall": 0.5,
                "max_possible_score": 50,
            },
            "holdout": {
                "cases_evaluated": 5,
                "total_score": ho_score,
                "overpay_buy_count": ho_overpay,
                "data_leak_count": ho_leak,
                "exact_acc": 0.6,
                "directional_acc": 0.8,
                "buy_recall": 0.5,
                "max_possible_score": 50,
            },
            "case_results": [],
        }

    base = _mk(10, 0, 0, 10, 0, 0)
    assert val_rehearsal.judge_candidate(base, _mk(20, 0, 0, 12, 0, 0))["decision"] == "keep"
    assert val_rehearsal.judge_candidate(base, _mk(20, 0, 0, 9, 0, 0))["decision"] == "discard"
    assert val_rehearsal.judge_candidate(base, _mk(20, 1, 0, 12, 0, 0))["decision"] == "discard"
    assert val_rehearsal.judge_candidate(base, _mk(20, 0, 0, 12, 1, 0))["decision"] == "discard"
    assert val_rehearsal.judge_candidate(base, _mk(20, 0, 1, 12, 0, 0))["decision"] == "discard"
    assert val_rehearsal.judge_candidate(base, _mk(10, 0, 0, 12, 0, 0))["decision"] == "discard"


def test_holdout_details_redacted_in_proposal_markdown():
    train_snap = _aapl_2016q4_fixture()
    holdout_snap = _net_debt_fixture(snapshot_id="us_secret_holdout_2020q4", split="holdout")
    holdout_snap["company"] = "SecretHoldoutCorp"
    holdout_snap["symbol"] = "usSECR"
    snaps = [train_snap, holdout_snap]

    base_eval = val_rehearsal.evaluate_suite(snaps, rule_version="v0")
    cand_eval = val_rehearsal.evaluate_suite(snaps, rule_version="v1_r1_net_cash")
    verdict = val_rehearsal.judge_candidate(base_eval, cand_eval)
    md = val_rehearsal.render_alignment_report(
        base_eval,
        cand_eval,
        verdict,
        label="iter1_r1_net_cash",
        hypothesis="R1: independent after-tax excess net cash add-back with interest dedup",
    )
    assert "us_aapl_2016q4" in md
    assert "us_secret_holdout_2020q4" not in md
    assert "SecretHoldoutCorp" not in md
    assert "usSECR" not in md
    assert "Holdout" in md


def test_select_fresh_shares_skips_stale_dei_cover():
    bal_rows = [
        {"_date": "2010-10-27", "filed": "2010-11-02", "CommonSharesOutstanding": 1.225e8},
    ]
    inc_rows = [
        {"_date": "2014-06-30", "filed": "2014-07-31", "WeightedAverageSharesDiluted": 1.179e9},
    ]
    val, filed, src = val_rehearsal._select_fresh_shares(bal_rows, inc_rows, "2014-09-30")
    assert val == 1.179e9
    assert filed == "2014-07-31"
    assert src == "WeightedAverageSharesDiluted@2014-06-30"

    fresh_bal = [
        {"_date": "2016-10-14", "filed": "2016-10-26", "CommonSharesOutstanding": 5.332e9},
    ]
    val2, filed2, src2 = val_rehearsal._select_fresh_shares(fresh_bal, inc_rows, "2016-11-01")
    assert val2 == 5.332e9
    assert filed2 == "2016-10-26"
    assert src2 == "CommonSharesOutstanding@2016-10-14"


def test_v2_r2_two_tier_certainty_wiring():
    aapl = _aapl_2016q4_fixture()
    v1 = val_rehearsal.evaluate_snapshot(aapl, rule_version="v1_r1_net_cash")
    v2 = val_rehearsal.evaluate_snapshot(aapl, rule_version="v2_r2_two_tier_certainty")

    # High-certainty (优秀): 合理建仓线 = 中性*0.80, 重仓击球线 = min(悲观*0.85, 中性*0.70)
    assert math.isclose(v2["neutral_ps"], v1["neutral_ps"], abs_tol=1e-6)
    assert math.isclose(v2["pess_ps"], v1["pess_ps"], abs_tol=1e-6)
    assert math.isclose(v2["excess_net_cash_conserv"], v1["excess_net_cash_conserv"], abs_tol=1e-6)
    assert math.isclose(v2["r"], v1["r"], abs_tol=1e-6)
    assert math.isclose(v2["sell_line"], v1["sell_line"], abs_tol=1e-6)
    assert math.isclose(v2["fair_buy_line"], v2["neutral_ps"] * 0.80, abs_tol=1e-3)
    assert math.isclose(v2["heavy_buy_line"], min(v2["pess_ps"] * 0.85, v2["neutral_ps"] * 0.70), abs_tol=1e-3)
    assert v2["fair_buy_line"] > v1["fair_buy_line"]
    assert v2["heavy_buy_line"] > v1["heavy_buy_line"]

    # Normal-certainty (合格): unchanged vs v1
    debt = _net_debt_fixture()
    d1 = val_rehearsal.evaluate_snapshot(debt, rule_version="v1_r1_net_cash")
    d2 = val_rehearsal.evaluate_snapshot(debt, rule_version="v2_r2_two_tier_certainty")
    for k in ("neutral_ps", "pess_ps", "fair_buy_line", "heavy_buy_line", "sell_line", "pred_action", "score"):
        assert d2[k] == d1[k]


def test_v3_r3_rate_anchor_formula():
    aapl_low = _aapl_2016q4_fixture()  # rf=0.0183
    v3_low = val_rehearsal.evaluate_snapshot(aapl_low, rule_version="v3_r3_rate_anchor")
    v2_low = val_rehearsal.evaluate_snapshot(aapl_low, rule_version="v2_r2_two_tier_certainty")
    assert math.isclose(v3_low["r"], 0.085, abs_tol=1e-6)
    assert math.isclose(v3_low["excess_net_cash_conserv"], v2_low["excess_net_cash_conserv"], abs_tol=1e-6)
    assert math.isclose(v3_low["fair_buy_line"], v3_low["neutral_ps"] * 0.80, abs_tol=1e-3)
    assert math.isclose(v3_low["heavy_buy_line"], min(v3_low["pess_ps"] * 0.85, v3_low["neutral_ps"] * 0.70), abs_tol=1e-3)
    assert v3_low["neutral_ps"] > v2_low["neutral_ps"]

    aapl_high = _aapl_2016q4_fixture()
    aapl_high["rf_10y"] = 0.0436
    v3_high = val_rehearsal.evaluate_snapshot(aapl_high, rule_version="v3_r3_rate_anchor")
    assert math.isclose(v3_high["r"], 0.0936, abs_tol=1e-6)


def test_v4_r4_sell_line_total_payout_and_hold_floor():
    aapl = _aapl_2016q4_fixture()
    v3 = val_rehearsal.evaluate_snapshot(aapl, rule_version="v3_r3_rate_anchor")
    v4 = val_rehearsal.evaluate_snapshot(aapl, rule_version="v4_r4_sell_line")

    # 1. Buy side & core valuation unchanged vs v3
    for k in (
        "r",
        "excess_net_cash_conserv",
        "pess_ps",
        "neutral_ps",
        "heavy_buy_line",
        "fair_buy_line",
        "implied_g_10y",
    ):
        assert math.isclose(v4[k], v3[k], abs_tol=1e-6), f"{k} changed: {v3[k]} vs {v4[k]}"

    # 2. Total shareholder return payout = clamp((div + buyback) / base, 0, 0.95)
    expected_payout = min(0.95, (119.65 + 297.22) / 456.87)
    assert math.isclose(v4["payout"], expected_payout, abs_tol=1e-4)
    assert v4["payout"] > v3["payout"]

    # 3. Hold-zone floor (high certainty -> 1.35x neutral)
    assert v4["irr_critical"] >= v4["neutral_ps"] * 1.35 - 1e-4
    assert v4["sell_line"] == round(min(v4["irr_critical"], v4["bubble_line"]), 4)
    assert v4["sell_line"] > v3["sell_line"]

    # 4. Low-dividend / stagnant-growth anti-inversion test (normal certainty -> 1.25x neutral)
    inv = _net_debt_fixture()
    inv["rf_10y"] = 0.045
    inv["financials"]["ttm_dividends"] = 0.0
    inv["financials"]["ttm_buybacks"] = 0.0
    inv["fy_history"] = [
        {"fy": 2017, "revenue": 400.0, "net_income": 30.0},
        {"fy": 2018, "revenue": 400.0, "net_income": 30.0},
        {"fy": 2019, "revenue": 400.0, "net_income": 30.0},
        {"fy": 2020, "revenue": 400.0, "net_income": 30.0},
    ]
    iv3 = val_rehearsal.evaluate_snapshot(inv, rule_version="v3_r3_rate_anchor")
    iv4 = val_rehearsal.evaluate_snapshot(inv, rule_version="v4_r4_sell_line")
    assert iv3["sell_line"] < iv3["neutral_ps"]
    assert iv4["irr_critical"] >= iv4["neutral_ps"] * 1.25 - 1e-4
    assert iv4["sell_line"] >= iv4["neutral_ps"] * 1.25 - 1e-4

    # 5. Alignment report redacts holdout details and includes 卖出线
    holdout_snap = _net_debt_fixture(snapshot_id="us_secret_holdout_r4", split="holdout")
    holdout_snap["company"] = "SecretHoldoutR4Corp"
    holdout_snap["symbol"] = "usSR4"
    snaps = [aapl, holdout_snap]
    base_eval = val_rehearsal.evaluate_suite(snaps, rule_version="v3_r3_rate_anchor")
    cand_eval = val_rehearsal.evaluate_suite(snaps, rule_version="v4_r4_sell_line")
    verdict = val_rehearsal.judge_candidate(base_eval, cand_eval)
    md = val_rehearsal.render_alignment_report(
        base_eval,
        cand_eval,
        verdict,
        label="iter4_r4_sell_line",
        hypothesis="R4: total shareholder return + hold-zone floor",
    )
    assert "卖出线" in md
    assert "us_aapl_2016q4" in md
    assert "us_secret_holdout_r4" not in md
    assert "SecretHoldoutR4Corp" not in md
    assert "usSR4" not in md




