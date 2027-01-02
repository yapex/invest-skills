#!/usr/bin/env python3
"""Single-stock quarterly NAV backtest engine (Phase 1: US Buffett A/B/C groups).

Rules (Stage 2 locked design):
- Slow Buy (Point-in-Time filing T+1 unadjusted close):
  * Fair zone (heavy < px <= fair): deploy 1/8 (12.5% of cycle cash) — 8 filings / ~2Y to full
  * Heavy zone (px <= heavy):       deploy 2/8 (25.0% of cycle cash) — 4 filings / ~1Y to full
  * No half-cap: continue adding until 100% deployed (8 bullets exhausted).
- Fast Sell (daily unadjusted close, Mode B only):
  * R4 sell anchor S0 = sell_line set on each filing T+1 (adjusted by split_ratio on split days)
  * 4-step ladder (1.00x / 1.15x / 1.30x / 1.45x S0), selling 25% of peak cycle position per step
  * Proceeds return immediately to idle cash earning Tier-1 US10Y; full exit resets 8 fresh bullets.
- Mode A (Buy & Hold): same slow buy, never sells.
- Benchmarks (all starting at NAV=1.0000 on first valid filing T+1):
  * Tier 1: US 10Y Treasury compounded daily (idle cash also earns Tier-1 US10Y)
  * Tier 2: S&P 500 Total Return (^SP500TR, dividends reinvested)
- Stock holdings accrue total return via split+dividend adjusted close (adj_close[t] / adj_close[t-1]).

All caches and reports stay strictly under `<work_root>/val_backtest/`.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import io
import json
import statistics
import sys
import time
import urllib.parse
import urllib.request
import warnings
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
VALUATION_SCRIPTS = SKILL_DIR.parent / "valuation" / "scripts"
DATA_PIPELINE_SCRIPTS = SKILL_DIR.parent / "data-pipeline" / "scripts"

for _p in (str(SCRIPTS_DIR), str(VALUATION_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bayes_rules  # noqa: E402
import dcf_scenario  # noqa: E402
import pit_cn_hk_data  # noqa: E402
import pit_us_data  # noqa: E402
import v2_fcf_valuation  # noqa: E402
from schema import resolve_ai_desk_url, resolve_work_root  # noqa: E402

YI = 1e8
TOTAL_BULLETS = 8
CHECKPOINT_SCHEMA_VERSION = 5
DEFAULT_REGISTRY = SKILL_DIR / "cases" / "buffett_backtest_us_v1.json"
DEFAULT_SELL_LADDER: tuple[float, ...] = (1.00, 1.15, 1.30, 1.45)
ACTIVE_V2_EXEC_CFG: dict[str, Any] = {
    "buy_check_stride_days": 21,
    "window_trading_days": 0,
    "window_fair_cap_bullets": 1.0,
    "window_mid_cap_bullets": 0.0,
    "window_heavy_cap_bullets": 2.0,
    "deep_heavy_ratio": 0.85,
    "window_deep_cap_bullets": 3.0,
    "deep_min_step_down_ratio": 0.92,
    "min_buy_cooldown_days": 10,
    "step_down_ratio": 1.0,
    "stabilize_close": False,
    "max_anchor_age_days": 0,
    "allow_post_trim_reentry": True,
    "one_buy_per_window": False,
    "intra_quarter_fortress_only": True,
    "persistent_fortress_min_years": 1.0,
    "persistent_fortress_stride_days": 1,
    "persistent_fortress_mid_cap_bullets": 1.5,
    "sell_cooldown_days": 126,
    "sell_ladder_mults": [1.0, 1.2, 1.4, 1.6],
}
SELL_ABLATION_ARMS: tuple[dict[str, Any], ...] = (
    {"name": "S0_base", "ladder": (1.00, 1.15, 1.30, 1.45), "core_pct": 0.0, "trough_ni_ratio": 0.50},
    {"name": "S1_wide", "ladder": (1.00, 1.25, 1.50, 1.75), "core_pct": 0.0, "trough_ni_ratio": 0.50},
    {"name": "S2_core25", "ladder": (1.00, 1.15, 1.30, 1.45), "core_pct": 25.0, "trough_ni_ratio": 0.50},
    {"name": "S3_core50", "ladder": (1.00, 1.15, 1.30, 1.45), "core_pct": 50.0, "trough_ni_ratio": 0.50},
    {"name": "S4_wide_core25", "ladder": (1.00, 1.25, 1.50, 1.75), "core_pct": 25.0, "trough_ni_ratio": 0.50},
    {"name": "S5_wide_core25_t65", "ladder": (1.00, 1.25, 1.50, 1.75), "core_pct": 25.0, "trough_ni_ratio": 0.65},
)
GROUP_LABELS = {
    "A_quality": "A组·巴菲特优质股",
    "B_cyclical": "B组·周期与重资产",
    "C_value_trap": "C组·反例/价值陷阱",
}
_FILING_SCAN_TAGS = (
    ("us-gaap", "NetIncomeLoss"),
    ("us-gaap", "ProfitLoss"),
    ("us-gaap", "Revenues"),
    ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
    ("us-gaap", "SalesRevenueNet"),
    ("us-gaap", "SalesRevenueGoodsNet"),
)


def _now_ts() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _bt_root(work_root: Path) -> Path:
    return work_root / "val_backtest"


def load_backtest_registry(path: Path = DEFAULT_REGISTRY) -> dict[str, Any]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    uni = payload.get("universe")
    if not isinstance(uni, list) or not uni:
        raise ValueError(f"Backtest registry {path} missing non-empty 'universe'")
    seen: set[str] = set()
    for row in uni:
        for req in ("symbol", "company", "group", "risk_tier", "certainty_tier", "start_date"):
            if not row.get(req):
                raise ValueError(f"Registry entry missing {req!r}: {row}")
        sym = str(row["symbol"])
        if sym in seen:
            raise ValueError(f"Duplicate symbol in backtest registry: {sym}")
        seen.add(sym)
        if row["risk_tier"] not in dcf_scenario.TIER_PREMIUM:
            raise ValueError(f"{sym}: invalid risk_tier {row['risk_tier']!r}")
        if row["certainty_tier"] not in dcf_scenario.STD_DISCOUNT:
            raise ValueError(f"{sym}: invalid certainty_tier {row['certainty_tier']!r}")
    return payload


# ---------------------------------------------------------------------------
# Pure Valuation + Backtest Math & State Machine
# ---------------------------------------------------------------------------

def compute_valuation_lines(
    checkpoint: dict[str, Any],
    stock_meta: dict[str, Any],
    *,
    rf_override: Optional[float] = None,
    certainty_override: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Run production R1-R4 valuation engine on one point-in-time filing checkpoint."""
    fin = checkpoint.get("financials") or {}
    base = float(fin.get("ttm_net_income") or 0.0)
    shares = float(fin.get("total_shares") or 0.0)
    if base <= 0.0 or shares <= 0.0:
        return None

    rf_10y = float(rf_override if rf_override is not None else (checkpoint.get("rf_10y") or 0.02))
    risk_tier = str(stock_meta.get("risk_tier") or "core")
    certainty = str(certainty_override or stock_meta.get("certainty_tier") or "normal")

    g1s = dcf_scenario.derive_conservative_g1(checkpoint.get("fy_history") or [])
    g2 = 0.03
    r = dcf_scenario.risk_tier_rate(risk_tier, rf_10y)
    std_disc = dcf_scenario.STD_DISCOUNT[certainty]
    deep_disc = dcf_scenario.DEEP_DISCOUNT[certainty]

    div_raw = max(0.0, float(fin.get("ttm_dividends") or 0.0))
    bb_raw = max(0.0, float(fin.get("ttm_buybacks") or 0.0))
    payout = _clamp((div_raw + bb_raw) / base, 0.0, 0.95) if (div_raw + bb_raw) > 0 else 0.0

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
        revenue=float(fin.get("ttm_revenue") or 0.0),
        rf_10y=rf_10y,
    )
    probe_px = max(0.01, float(checkpoint.get("decision_price") or (base / shares * 10.0)))
    res = dcf_scenario.analyze(
        base=base,
        g1s=g1s,
        g2=g2,
        r=r,
        years=5,
        shares=shares,
        deep=deep_disc,
        std=std_disc,
        price=probe_px,
        payout=payout,
        rf=rf_10y,
        ps_unit={"us": "USD", "cn": "CNY", "hk": "HKD"}.get(str(stock_meta.get("market") or "us"), "USD"),
        excess_net_cash=nc["excess_gross"],
        cash_haircut=dcf_scenario.DEFAULT_CASH_HAIRCUT,
        certainty=certainty,
    )
    zone = res["zone"]
    irr = res["irr"]
    per = res["per"]
    sell_line = float(irr["sell_line"]) if irr else float(per[1] * 1.5)
    return {
        "r": r,
        "g1s": g1s,
        "payout": payout,
        "excess_conserv": float(nc["excess_conserv"]),
        "pess_ps": float(per[0]),
        "neutral_ps": float(per[1]),
        "opt_ps": float(per[2]),
        "heavy_buy_line": float(zone["lo"]),
        "fair_buy_line": float(zone["hi"]),
        "sell_line": sell_line,
    }


def compute_xirr(cashflows: list[tuple[date, float]]) -> Optional[float]:
    """Solve annualized internal rate of return for irregular dated cashflows."""
    if len(cashflows) < 2:
        return None
    has_pos = any(cf > 0 for _, cf in cashflows)
    has_neg = any(cf < 0 for _, cf in cashflows)
    if not (has_pos and has_neg):
        return None
    d0 = cashflows[0][0]
    items = [((d - d0).days / 365.25, float(cf)) for d, cf in cashflows]

    def npv(rate: float) -> float:
        base = 1.0 + rate
        if base <= 0:
            return float("inf")
        return sum(cf / (base ** t) for t, cf in items)

    lo = -0.95
    hi = 2.0
    f_lo = npv(lo)
    f_hi = npv(hi)
    while f_lo * f_hi > 0 and hi < 20.0:
        hi *= 2.0
        f_hi = npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(100):
        mid = (lo + hi) / 2.0
        f_mid = npv(mid)
        if abs(f_mid) < 1e-10:
            return mid
        if f_lo * f_mid <= 0:
            hi = mid
            f_hi = f_mid
        else:
            lo = mid
            f_lo = f_mid
    return (lo + hi) / 2.0


def _max_drawdown(navs: list[float]) -> float:
    if not navs:
        return 0.0
    peak = navs[0]
    mdd = 0.0
    for v in navs:
        if v > peak:
            peak = v
        if peak > 0:
            dd = (v - peak) / peak
            if dd < mdd:
                mdd = dd
    return mdd


def _cagr(nav_end: float, years: float) -> Optional[float]:
    if years <= 0 or nav_end <= 0:
        return None
    return (nav_end ** (1.0 / years)) - 1.0


def _map_filing_decision_dates(
    daily_dates: list[str],
    checkpoints: list[dict[str, Any]],
) -> tuple[dict[int, dict[str, Any]], int]:
    """Map each filing checkpoint strictly to the FIRST trading day with bar_date > filed_date."""
    by_idx: dict[int, dict[str, Any]] = {}
    leaks = 0
    for cp in sorted(checkpoints, key=lambda x: str(x["filed_date"])):
        filed = str(cp["filed_date"])[:10]
        max_filed = str(cp.get("max_filed") or filed)[:10]
        if max_filed > filed:
            leaks += 1
        idx = bisect.bisect_right(daily_dates, filed)
        if idx >= len(daily_dates):
            continue
        if daily_dates[idx] <= filed:
            leaks += 1
        # If two checkpoints collide on same T+1 trading day, keep latest period_end
        if idx in by_idx:
            if str(cp.get("period_end") or "") >= str(by_idx[idx].get("period_end") or ""):
                by_idx[idx] = cp
        else:
            by_idx[idx] = cp
    return by_idx, leaks


def _build_split_prefix(daily_bars: list[dict[str, Any]]) -> list[float]:
    prefix: list[float] = []
    acc = 1.0
    for b in daily_bars:
        sr = float(b.get("split_ratio") or 1.0)
        if sr > 0:
            acc *= sr
        prefix.append(acc)
    return prefix


def _split_mult_between(
    dates: list[str],
    split_prefix: list[float],
    after_date: str,
    up_to_idx: int,
) -> float:
    """Cumulative split ratio strictly after `after_date` through `dates[up_to_idx]` (PIT-safe)."""
    if not split_prefix or up_to_idx < 0:
        return 1.0
    idx_after = bisect.bisect_right(dates, after_date) - 1
    denom = split_prefix[idx_after] if idx_after >= 0 else 1.0
    num = split_prefix[up_to_idx]
    return (num / denom) if denom > 0 else 1.0


def _scale_checkpoint_for_splits(cp: dict[str, Any], split_mult: float) -> tuple[dict[str, Any], float]:
    fin = dict(cp.get("financials") or {})
    sh_yi = float(fin.get("total_shares") or 0.0)
    if split_mult > 0 and abs(split_mult - 1.0) > 1e-6 and sh_yi > 0:
        sh_yi *= split_mult
        fin["total_shares"] = sh_yi
    cp_eval = dict(cp)
    cp_eval["financials"] = fin
    return cp_eval, sh_yi


def diagnose_missed_buys(
    stock_meta: dict[str, Any],
    daily_bars: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
) -> dict[str, Any]:
    """Measure how close each valid filing's T+1 unadjusted price came to fair_buy_line."""
    if not daily_bars:
        raise ValueError(f"{stock_meta.get('symbol')}: empty daily_bars")
    dates = [str(b["date"])[:10] for b in daily_bars]
    split_prefix = _build_split_prefix(daily_bars)
    by_idx, _ = _map_filing_decision_dates(dates, checkpoints)
    records: list[dict[str, Any]] = []
    for i in sorted(by_idx.keys()):
        bar = daily_bars[i]
        cp = by_idx[i]
        if bool(cp.get("ttm_ni_missing", False)):
            continue
        filed_str = str(cp["filed_date"])[:10]
        split_since = _split_mult_between(dates, split_prefix, filed_str, i)
        cp_eval, sh_yi = _scale_checkpoint_for_splits(cp, split_since)
        unadj = float(bar["unadj_close"])
        cp_eval["decision_price"] = unadj
        ni_yi = float((cp_eval.get("financials") or {}).get("ttm_net_income") or 0.0)
        pe = (unadj * sh_yi / ni_yi) if (ni_yi > 0 and sh_yi > 0) else None
        if pe is None or pe < 2.0:
            continue
        rf_today = float(bar.get("rf_10y") or cp.get("rf_10y") or 0.04)
        lines = compute_valuation_lines(cp_eval, stock_meta, rf_override=rf_today)
        if lines is None or lines["fair_buy_line"] <= 0:
            continue
        records.append({
            "date": dates[i],
            "price": unadj,
            "fair": lines["fair_buy_line"],
            "heavy": lines["heavy_buy_line"],
            "ratio": unadj / lines["fair_buy_line"],
            "pe": pe,
        })
    if not records:
        return {
            "symbol": stock_meta["symbol"],
            "company": stock_meta["company"],
            "group": stock_meta["group"],
            "valid_filings": 0,
            "buy_signal_count": 0,
            "within_15pct_count": 0,
            "within_30pct_count": 0,
            "min_px_to_fair": None,
            "p10_px_to_fair": None,
            "median_px_to_fair": None,
            "closest_date": None,
            "closest_price": None,
            "closest_fair_line": None,
            "closest_heavy_line": None,
            "closest_pe": None,
        }
    ratios_sorted = sorted(r["ratio"] for r in records)
    closest = min(records, key=lambda r: r["ratio"])
    p10_idx = max(0, min(len(ratios_sorted) - 1, int(0.10 * (len(ratios_sorted) - 1))))
    return {
        "symbol": stock_meta["symbol"],
        "company": stock_meta["company"],
        "group": stock_meta["group"],
        "valid_filings": len(records),
        "buy_signal_count": sum(1 for r in records if r["ratio"] <= 1.0 + 1e-9),
        "within_15pct_count": sum(1 for r in records if r["ratio"] <= 1.15 + 1e-9),
        "within_30pct_count": sum(1 for r in records if r["ratio"] <= 1.30 + 1e-9),
        "min_px_to_fair": round(closest["ratio"], 3),
        "p10_px_to_fair": round(ratios_sorted[p10_idx], 3),
        "median_px_to_fair": round(float(statistics.median(ratios_sorted)), 3),
        "closest_date": closest["date"],
        "closest_price": round(closest["price"], 2),
        "closest_fair_line": round(closest["fair"], 2),
        "closest_heavy_line": round(closest["heavy"], 2),
        "closest_pe": round(closest["pe"], 1) if closest["pe"] is not None else None,
    }


def simulate_single_stock(
    stock_meta: dict[str, Any],
    daily_bars: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
    *,
    sell_ladder_mults: tuple[float, ...] = DEFAULT_SELL_LADDER,
    use_belief_gate: bool = False,
    belief_exempt_tiers: Sequence[str] = (),
    high_certainty_min_core_pct: float = 0.0,
    trough_ni_ratio: float = 0.50,
) -> dict[str, Any]:
    """Run Mode A (buy & hold) and Mode B (slow buy + fast price-ladder sell) on one stock."""
    if not daily_bars:
        raise ValueError(f"{stock_meta.get('symbol')}: empty daily_bars")
    dates = [str(b["date"])[:10] for b in daily_bars]
    split_prefix = _build_split_prefix(daily_bars)
    by_idx, data_leaks = _map_filing_decision_dates(dates, checkpoints)
    if not by_idx:
        raise ValueError(f"{stock_meta.get('symbol')}: no filings mapped inside daily bar window")

    start_idx = min(by_idx.keys())
    end_idx = len(daily_bars) - 1
    d_start = date.fromisoformat(dates[start_idx])
    d_end = date.fromisoformat(dates[end_idx])
    span_years = max((d_end - d_start).days / 365.25, 1.0 / 365.25)

    def _new_state() -> dict[str, Any]:
        return {
            "cash": 1.0,
            "stock_val": 0.0,
            "adj_units": 0.0,
            "cost_basis_val": 0.0,
            "bullets_used": 0.0,
            "ladder_step_done": 0,
            "sell_anchor_s0": None,
            "navs": [],
            "buy_events": 0,
            "sell_events": 0,
            "fair_buys": 0,
            "heavy_buys": 0,
            "max_deployed_pct": 0.0,
            "max_equity_weight_pct": 0.0,
            "first_buy_date": None,
            "first_full_date": None,
            "filings_to_full": None,
            "filings_since_cycle": 0,
            "cashflows": [],
            "trades": [],
            "total_sell_cycles": 0,
        }

    st_a = _new_state()
    st_b = _new_state()
    tier1_nav = 1.0
    tbill_nav = 1.0
    filings_per_year = max(1, int(stock_meta.get("filings_per_year") or 4))
    bullet_scale = 4.0 / filings_per_year
    t2_0 = float(daily_bars[start_idx].get("tier2_tr") or daily_bars[start_idx].get("sp500tr") or 1.0)
    adj0 = float(daily_bars[start_idx]["adj_close"])
    fx0 = float(daily_bars[start_idx].get("fx_to_base") or 1.0)
    tier1_navs: list[float] = []
    tbill_navs: list[float] = []
    tier2_navs: list[float] = []
    bh_navs: list[float] = []

    skipped_missing_ttm = 0
    skipped_neg_ni = 0
    suppressed_fake_bubble = 0
    belief_p = bayes_rules.BELIEF_PRIOR_P0
    min_belief_p = belief_p
    belief_blocked_buys = 0
    belief_cautious_filings = 0
    belief_gate_active = bool(use_belief_gate) and (
        str(stock_meta.get("risk_tier") or "") not in set(belief_exempt_tiers)
    )
    active_core_frac = 0.0
    share_history: list[float] = []
    total_valid_filings = 0
    n_steps = len(sell_ladder_mults)
    prev_date = d_start
    prev_adj = adj0
    prev_fx = fx0
    prev_rf = float(daily_bars[start_idx].get("rf_10y") or 0.0)
    raw_cash_rf0 = daily_bars[start_idx].get("cash_rf")
    prev_cash_rf = float(raw_cash_rf0 if raw_cash_rf0 is not None else prev_rf)
    filing_summaries: list[dict[str, Any]] = []

    for i in range(start_idx, end_idx + 1):
        bar = daily_bars[i]
        cur_date_str = dates[i]
        cur_date = date.fromisoformat(cur_date_str)
        unadj = float(bar["unadj_close"])
        adj = float(bar["adj_close"])
        fx_today = float(bar.get("fx_to_base") or 1.0)
        split_ratio = float(bar.get("split_ratio") or 1.0)
        rf_today = float(bar.get("rf_10y") or prev_rf)
        raw_cash_rf = bar.get("cash_rf")
        cash_rf_today = float(raw_cash_rf if raw_cash_rf is not None else rf_today)
        t2_today = float(bar.get("tier2_tr") or bar.get("sp500tr") or t2_0)

        # 1. Accrue returns since previous close (idle cash -> 3M T-bill; T1 hurdle -> 10Y Treasury; FX -> base CNY)
        if i > start_idx:
            cal_days = max(0, (cur_date - prev_date).days)
            rf_mult = (1.0 + max(0.0, prev_rf)) ** (cal_days / 365.25)
            cash_rf_mult = (1.0 + max(0.0, prev_cash_rf)) ** (cal_days / 365.25)
            local_stk_mult = (adj / prev_adj) if (prev_adj > 0 and adj > 0) else 1.0
            fx_mult = (fx_today / prev_fx) if (prev_fx > 0 and fx_today > 0) else 1.0
            stk_mult = local_stk_mult * fx_mult
            tier1_nav *= rf_mult
            tbill_nav *= cash_rf_mult
            if split_ratio > 0 and abs(split_ratio - 1.0) > 1e-6 and share_history:
                share_history = [sh * split_ratio for sh in share_history]
            for st in (st_a, st_b):
                st["cash"] *= cash_rf_mult
                st["stock_val"] *= stk_mult
                if split_ratio > 0 and abs(split_ratio - 1.0) > 1e-6 and st["sell_anchor_s0"] is not None:
                    st["sell_anchor_s0"] /= split_ratio

        bought_b_today = False
        # 2. Slow Buy on filing T+1 close (rf_10y aligned to decision_date; PIT split-scaled shares)
        if i in by_idx:
            cp = by_idx[i]
            filed_str = str(cp["filed_date"])[:10]
            split_since_filed = _split_mult_between(dates, split_prefix, filed_str, i)
            cp_eval, sh_yi = _scale_checkpoint_for_splits(cp, split_since_filed)
            cp_eval["decision_price"] = unadj
            ttm_ni_missing = bool(cp.get("ttm_ni_missing", False))
            ni_yi = float((cp_eval.get("financials") or {}).get("ttm_net_income") or 0.0)
            pe = (unadj * sh_yi / ni_yi) if (ni_yi > 0 and sh_yi > 0) else None

            # B2 sequential belief update (split-adjusted 1Y-ago share baseline)
            belief_regime = "CONFIRMED"
            cert_override: Optional[str] = None
            max_bullets_cap = 2.0 * bullet_scale
            if use_belief_gate:
                prev_sh_ref = share_history[-filings_per_year] if len(share_history) >= filings_per_year else None
                if not ttm_ni_missing:
                    belief_p, _b_tags, belief_regime = bayes_rules.update_moat_belief(
                        belief_p, cp_eval, prev_shares=prev_sh_ref
                    )
                    if belief_p < min_belief_p:
                        min_belief_p = belief_p
                if belief_gate_active:
                    if belief_regime == "CAUTIOUS":
                        cert_override = "normal"
                        max_bullets_cap = 1.0 * bullet_scale
                        belief_cautious_filings += 1
                    elif belief_regime == "STOP_BUY":
                        cert_override = "normal"
                        max_bullets_cap = 0.0
            if sh_yi > 0:
                share_history.append(sh_yi)

            eff_cert = cert_override or str(stock_meta.get("certainty_tier") or "normal")
            if (
                high_certainty_min_core_pct > 0.0
                and eff_cert == "high"
                and not (belief_gate_active and belief_regime == "STOP_BUY")
            ):
                active_core_frac = max(0.0, min(0.90, high_certainty_min_core_pct / 100.0))
            else:
                active_core_frac = 0.0

            if ttm_ni_missing:
                skipped_missing_ttm += 1
                st_a["sell_anchor_s0"] = None
                st_b["sell_anchor_s0"] = None
                filing_summaries.append({
                    "filed": filed_str,
                    "decision_date": cur_date_str,
                    "price": round(unadj, 2),
                    "zone": "SKIP_MISSING_TTM",
                })
            else:
                lines = compute_valuation_lines(
                    cp_eval, stock_meta, rf_override=rf_today, certainty_override=cert_override
                )
                if lines is None or pe is None:
                    skipped_neg_ni += 1
                    st_a["sell_anchor_s0"] = None
                    st_b["sell_anchor_s0"] = None
                    filing_summaries.append({
                        "filed": filed_str,
                        "decision_date": cur_date_str,
                        "price": round(unadj, 2),
                        "zone": "SKIP_NEG_NI",
                    })
                else:
                    total_valid_filings += 1
                    # Anti-fake-bubble guard: suppress Mode B fast sell if TTM NI collapsed < trough_ni_ratio of 3Y FY peak
                    fy_hist = cp.get("fy_history") or []
                    recent_nis = [
                        float(r["net_income"])
                        for r in fy_hist[-3:]
                        if isinstance(r, dict) and isinstance(r.get("net_income"), (int, float))
                    ]
                    peak_3y_ni = max(recent_nis) if recent_nis else 0.0
                    earnings_trough = peak_3y_ni > 0 and ni_yi < trough_ni_ratio * peak_3y_ni
                    anomalous_low_pe = pe < 2.0
                    st_a["sell_anchor_s0"] = lines["sell_line"]
                    if earnings_trough:
                        st_b["sell_anchor_s0"] = None
                        suppressed_fake_bubble += 1
                    else:
                        st_b["sell_anchor_s0"] = lines["sell_line"]

                    zone_tag = "HOLD"
                    add_req = 0.0
                    if anomalous_low_pe:
                        zone_tag = "SKIP_LOW_PE"
                    elif unadj <= lines["heavy_buy_line"]:
                        zone_tag = "HEAVY"
                        add_req = 2.0 * bullet_scale
                    elif unadj <= lines["fair_buy_line"]:
                        zone_tag = "FAIR"
                        add_req = 1.0 * bullet_scale
                    elif unadj >= lines["sell_line"]:
                        zone_tag = "SELL"

                    if belief_gate_active and add_req > 0:
                        if belief_regime == "STOP_BUY":
                            add_req = 0.0
                            zone_tag = f"{zone_tag}_BLOCKED"
                            belief_blocked_buys += 1
                        else:
                            add_req = min(add_req, max_bullets_cap)

                    for is_b, st in ((False, st_a), (True, st_b)):
                        if st["bullets_used"] < TOTAL_BULLETS - 1e-9:
                            st["filings_since_cycle"] += 1
                        if add_req > 0 and st["bullets_used"] < TOTAL_BULLETS - 1e-9 and st["cash"] > 1e-12:
                            rem = TOTAL_BULLETS - st["bullets_used"]
                            use_b = min(add_req, rem)
                            buy_amt = st["cash"] * (use_b / rem)
                            st["cash"] -= buy_amt
                            st["bullets_used"] += use_b
                            if st["bullets_used"] >= TOTAL_BULLETS - 1e-9 or st["cash"] < 1e-12:
                                buy_amt += st["cash"]
                                st["cash"] = 0.0
                                st["bullets_used"] = float(TOTAL_BULLETS)
                            st["stock_val"] += buy_amt
                            if adj > 0:
                                st["adj_units"] += buy_amt / adj
                            st["cost_basis_val"] += buy_amt
                            st["buy_events"] += 1
                            if zone_tag == "HEAVY":
                                st["heavy_buys"] += 1
                            else:
                                st["fair_buys"] += 1
                            if st["first_buy_date"] is None:
                                st["first_buy_date"] = cur_date_str
                            if st["bullets_used"] >= TOTAL_BULLETS - 1e-9 and st["first_full_date"] is None:
                                st["first_full_date"] = cur_date_str
                                st["filings_to_full"] = st["filings_since_cycle"]
                            st["cashflows"].append((cur_date, -buy_amt))
                            st["trades"].append({
                                "date": cur_date_str, "side": f"BUY_{zone_tag}", "price": round(unadj, 2),
                                "bullets": round(use_b, 4), "amt": round(buy_amt, 4),
                            })
                            if is_b:
                                bought_b_today = True
                                st["ladder_step_done"] = 0  # fresh entry resets sell ladder

                    filing_summaries.append({
                        "filed": str(cp["filed_date"])[:10],
                        "decision_date": cur_date_str,
                        "price": round(unadj, 2),
                        "heavy": round(lines["heavy_buy_line"], 2),
                        "fair": round(lines["fair_buy_line"], 2),
                        "sell": round(lines["sell_line"], 2),
                        "zone": f"{zone_tag}_TROUGH" if earnings_trough else zone_tag,
                    })

        # 3. Fast Sell price ladder (Mode B only, daily close; block underwater/loss selling)
        if not bought_b_today and st_b["stock_val"] > 1e-12 and st_b["sell_anchor_s0"] is not None:
            s0 = float(st_b["sell_anchor_s0"])
            avg_cost_adj = (st_b["cost_basis_val"] / st_b["adj_units"]) if st_b["adj_units"] > 1e-12 else 0.0
            if s0 > 0 and adj >= avg_cost_adj:
                hit_level = sum(1 for mult in sell_ladder_mults if unadj >= s0 * mult)
                if hit_level > st_b["ladder_step_done"]:
                    c = active_core_frac
                    steps_to_sell = hit_level - st_b["ladder_step_done"]
                    r_prev = 1.0 - (1.0 - c) * (st_b["ladder_step_done"] / n_steps)
                    r_next = 1.0 - (1.0 - c) * (hit_level / n_steps)
                    sell_frac = min(1.0, max(0.0, (r_prev - r_next) / r_prev)) if r_prev > 1e-12 else 0.0
                    proceeds = st_b["stock_val"] * sell_frac
                    st_b["stock_val"] -= proceeds
                    st_b["cash"] += proceeds
                    st_b["adj_units"] = max(0.0, st_b["adj_units"] * (1.0 - sell_frac))
                    st_b["cost_basis_val"] = max(0.0, st_b["cost_basis_val"] * (1.0 - sell_frac))
                    st_b["bullets_used"] = max(0.0, st_b["bullets_used"] * (1.0 - sell_frac))
                    st_b["ladder_step_done"] = hit_level
                    st_b["sell_events"] += steps_to_sell
                    st_b["cashflows"].append((cur_date, proceeds))
                    st_b["trades"].append({
                        "date": cur_date_str, "side": f"SELL_L{hit_level}", "price": round(unadj, 2),
                        "steps": steps_to_sell, "amt": round(proceeds, 4),
                    })
                    if st_b["ladder_step_done"] >= n_steps or st_b["stock_val"] <= 1e-12:
                        if c <= 1e-9 or st_b["stock_val"] <= 1e-12:
                            st_b["cash"] += st_b["stock_val"]
                            st_b["stock_val"] = 0.0
                            st_b["adj_units"] = 0.0
                            st_b["cost_basis_val"] = 0.0
                            st_b["bullets_used"] = 0.0
                            st_b["ladder_step_done"] = 0
                            st_b["filings_since_cycle"] = 0
                        else:
                            # Retain core floor; block further trimming until a future buy resets ladder_step_done
                            st_b["ladder_step_done"] = n_steps
                        st_b["total_sell_cycles"] += 1

        # 4. Daily marks
        for st in (st_a, st_b):
            nav = st["cash"] + st["stock_val"]
            st["navs"].append(nav)
            dep_pct = (st["bullets_used"] / TOTAL_BULLETS) * 100.0
            if dep_pct > st["max_deployed_pct"]:
                st["max_deployed_pct"] = dep_pct
            eq_wt = (st["stock_val"] / nav) * 100.0 if nav > 0 else 0.0
            if eq_wt > st["max_equity_weight_pct"]:
                st["max_equity_weight_pct"] = eq_wt
        tier1_navs.append(tier1_nav)
        tbill_navs.append(tbill_nav)
        tier2_navs.append(t2_today / t2_0 if t2_0 > 0 else 1.0)
        bh_navs.append((adj / adj0) * (fx_today / fx0) if (adj0 > 0 and fx0 > 0) else 1.0)

        prev_date = cur_date
        prev_adj = adj
        prev_fx = fx_today
        prev_rf = rf_today
        prev_cash_rf = cash_rf_today

    tier1_final = tier1_navs[-1]
    tbill_final = tbill_navs[-1]
    tier2_final = tier2_navs[-1]
    bh_final = bh_navs[-1]
    tier1_cagr = _cagr(tier1_final, span_years)
    tbill_cagr = _cagr(tbill_final, span_years)
    tier2_cagr = _cagr(tier2_final, span_years)
    bh_cagr = _cagr(bh_final, span_years)

    def _finalize(st: dict[str, Any]) -> dict[str, Any]:
        final_nav = st["navs"][-1]
        cagr = _cagr(final_nav, span_years)
        cfs = list(st["cashflows"])
        if st["stock_val"] > 1e-12:
            cfs.append((d_end, st["stock_val"]))
        xirr = compute_xirr(cfs)
        if final_nav >= tier2_final:
            verdict = "优秀(赢基准T2)"
        elif final_nav >= tier1_final:
            verdict = "合格(赢国债T1)"
        else:
            verdict = "不及格(输国债T1)"
        return {
            "final_nav": round(final_nav, 4),
            "cagr": round(cagr, 4) if cagr is not None else None,
            "deployed_xirr": round(xirr, 4) if xirr is not None else None,
            "max_drawdown": round(_max_drawdown(st["navs"]), 4),
            "beat_tier1": final_nav >= tier1_final,
            "beat_tier2": final_nav >= tier2_final,
            "verdict": verdict,
            "excess_vs_tier1_nav": round(final_nav - tier1_final, 4),
            "excess_vs_tier2_nav": round(final_nav - tier2_final, 4),
            "max_deployed_pct": round(st["max_deployed_pct"], 2),
            "final_bullets_pct": round((st["bullets_used"] / TOTAL_BULLETS) * 100.0, 2),
            "max_equity_weight_pct": round(st["max_equity_weight_pct"], 2),
            "final_deployed_pct": round((st["stock_val"] / final_nav) * 100.0 if final_nav > 0 else 0.0, 2),
            "buy_events": st["buy_events"],
            "fair_buys": st["fair_buys"],
            "heavy_buys": st["heavy_buys"],
            "sell_events": st["sell_events"],
            "total_sell_cycles": st["total_sell_cycles"],
            "first_buy_date": st["first_buy_date"],
            "first_full_date": st["first_full_date"],
            "filings_to_full": st["filings_to_full"],
            "trades": st["trades"],
        }

    return {
        "symbol": stock_meta["symbol"],
        "company": stock_meta["company"],
        "group": stock_meta["group"],
        "risk_tier": stock_meta["risk_tier"],
        "certainty_tier": stock_meta["certainty_tier"],
        "start_date": dates[start_idx],
        "end_date": dates[end_idx],
        "span_years": round(span_years, 2),
        "total_filings": len(by_idx),
        "valid_filings": total_valid_filings,
        "skipped_neg_ni_filings": skipped_neg_ni,
        "skipped_missing_ttm_filings": skipped_missing_ttm,
        "suppressed_fake_bubble_filings": suppressed_fake_bubble,
        "use_belief_gate": use_belief_gate,
        "final_belief_p": round(belief_p, 4),
        "min_belief_p": round(min_belief_p, 4),
        "belief_blocked_buys": belief_blocked_buys,
        "belief_cautious_filings": belief_cautious_filings,
        "data_leaks": data_leaks,
        "tier1_final_nav": round(tier1_final, 4),
        "tier1_cagr": round(tier1_cagr, 4) if tier1_cagr is not None else None,
        "tbill_final_nav": round(tbill_final, 4),
        "tbill_cagr": round(tbill_cagr, 4) if tbill_cagr is not None else None,
        "tier2_final_nav": round(tier2_final, 4),
        "tier2_cagr": round(tier2_cagr, 4) if tier2_cagr is not None else None,
        "stock_bh_final_nav": round(bh_final, 4),
        "stock_bh_cagr": round(bh_cagr, 4) if bh_cagr is not None else None,
        "stock_bh_mdd": round(_max_drawdown(bh_navs), 4),
        "mode_a": _finalize(st_a),
        "mode_b": _finalize(st_b),
        "recent_filings": filing_summaries[-4:],
    }


# ---------------------------------------------------------------------------
# Data Fetching & Point-in-Time Checkpoint Extraction
# ---------------------------------------------------------------------------

def _fetch_yahoo_chart(ticker: str, cache_path: Path, *, p1: int = 1325376000, p2: int = 1767571200) -> dict[str, Any]:
    if cache_path.is_file() and cache_path.stat().st_size > 1000:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}"
        f"?period1={p1}&period2={p2}&interval=1d&events=div%2Csplits"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ai-desk-research/1.0)"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    cache_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    time.sleep(0.2)
    return data


def _parse_yahoo_series(raw: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, float]]:
    res = raw["chart"]["result"][0]
    ts_list = res.get("timestamp") or []
    closes = ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    adj_list = ((res.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose") or closes
    splits_raw = (res.get("events") or {}).get("splits") or {}
    splits_by_date: dict[str, float] = {}
    for ev in splits_raw.values():
        if not isinstance(ev, dict):
            continue
        sd = datetime.fromtimestamp(int(ev["date"]), tz=timezone.utc).strftime("%Y-%m-%d")
        num = float(ev.get("numerator") or 1.0)
        den = float(ev.get("denominator") or 1.0)
        if den > 0 and num > 0:
            splits_by_date[sd] = splits_by_date.get(sd, 1.0) * (num / den)

    by_date: dict[str, dict[str, Any]] = {}
    for ts, c, a in zip(ts_list, closes, adj_list):
        if c is None or a is None or c <= 0 or a <= 0:
            continue
        d = datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
        by_date[d] = {"date": d, "y_close": float(c), "adj_close": float(a)}
    rows = [by_date[d] for d in sorted(by_date.keys())]
    return rows, splits_by_date


def _load_us_rates_map(
    years: list[int],
    bt_treasury: Path,
    cal_treasury: Path,
) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    bt_treasury.mkdir(parents=True, exist_ok=True)
    pts_10y: dict[str, float] = {}
    pts_3m: dict[str, float] = {}
    for yr in years:
        cal_p = cal_treasury / f"{yr}.csv"
        if cal_p.is_file() and cal_p.stat().st_size > 100:
            csv_path = cal_p
        else:
            csv_path = pit_us_data.fetch_treasury_10y_csv(yr, bt_treasury)
        reader = csv.DictReader(io.StringIO(csv_path.read_text(encoding="utf-8-sig")))
        for row in reader:
            d_raw = (row.get("Date") or "").strip()
            if not d_raw:
                continue
            try:
                iso = datetime.strptime(d_raw, "%m/%d/%Y").strftime("%Y-%m-%d")
            except ValueError:
                continue
            y10_raw = (row.get("10 Yr") or "").strip()
            if y10_raw:
                try:
                    pts_10y[iso] = float(y10_raw) / 100.0
                except ValueError:
                    pass
            y3m_raw = (row.get("3 Mo") or row.get("1 Mo") or row.get("6 Mo") or "").strip()
            if y3m_raw:
                try:
                    pts_3m[iso] = float(y3m_raw) / 100.0
                except ValueError:
                    pass
    return sorted(pts_10y.items(), key=lambda x: x[0]), sorted(pts_3m.items(), key=lambda x: x[0])


def _load_us10y_map(years: list[int], bt_treasury: Path, cal_treasury: Path) -> list[tuple[str, float]]:
    pts_10y, _ = _load_us_rates_map(years, bt_treasury, cal_treasury)
    return pts_10y


def yahoo_events_p2_ts(end_dt: date, *, now_ts: Optional[int] = None) -> int:
    """Return Yahoo `period2` timestamp extending past `end_date` to capture post-cutoff splits.

    Yahoo retroactively divides historical `quote.close` for splits occurring after `end_date`,
    but omits those events from `events.splits` when `period2 <= split_date`. Extending `period2`
    to at least today (+5d buffer) keeps `events.splits` aligned with `quote.close`, while the
    bar merger still filters daily bars strictly to `date <= end_date`.
    """
    end_p2 = int(datetime(end_dt.year, end_dt.month, end_dt.day, tzinfo=timezone.utc).timestamp()) + 5 * 86400
    cur = int(time.time()) if now_ts is None else int(now_ts)
    return max(end_p2, cur + 5 * 86400)


def calibrate_yahoo_fallback_scale(
    yahoo_rows: Sequence[dict[str, Any]],
    sorted_splits: Sequence[tuple[str, float]],
    primary_unadj_map: Mapping[str, float],
    *,
    end_date: str,
    min_overlap: int = 5,
    dev_tol: float = 0.08,
    iqr_tol: float = 0.05,
) -> tuple[float, Optional[str]]:
    """Calibrate constant-factor mismatch between primary unadjusted bars and Yahoo fallback bars.

    Returns `(scale, None)` when overlapping `primary / y_unadj` ratios deviate from 1.0 by more
    than `dev_tol` and stay tightly constant (`rel_iqr < iqr_tol`). When the ratio deviates yet
    is non-constant (e.g., ticker reuse or mixed history), returns `(1.0, warning_msg)` without
    corrupting fallback prices.
    """
    ratios: list[float] = []
    for r in yahoo_rows:
        d = str(r["date"])
        if d > end_date:
            continue
        p_px = primary_unadj_map.get(d)
        if not p_px or p_px <= 0:
            continue
        fut_mult = 1.0
        for sd, ratio in sorted_splits:
            if sd > d:
                fut_mult *= ratio
            else:
                break
        y_unadj = float(r["y_close"]) * fut_mult
        if y_unadj > 0:
            ratios.append(float(p_px) / y_unadj)
    if len(ratios) < min_overlap:
        return 1.0, None
    ratios.sort()
    n = len(ratios)
    med = ratios[n // 2] if (n % 2 == 1) else 0.5 * (ratios[n // 2 - 1] + ratios[n // 2])
    if med <= 0 or abs(med - 1.0) <= dev_tol:
        return 1.0, None
    q25 = ratios[n // 4]
    q75 = ratios[(3 * n) // 4]
    rel_iqr = (q75 - q25) / med
    if rel_iqr < iqr_tol:
        return float(med), None
    warn_msg = (
        f"Non-constant primary/Yahoo unadjusted ratio (n={n}, median={med:.4f}, "
        f"IQR=[{q25:.4f}, {q75:.4f}], rel_iqr={rel_iqr:.4f}); leaving Yahoo fallback unscaled."
    )
    return 1.0, warn_msg


def _merge_daily_bars(
    yahoo_rows: list[dict[str, Any]],
    splits_by_date: dict[str, float],
    sina_bars: list[dict[str, Any]],
    sp500_rows: list[dict[str, Any]],
    us10y_pts: list[tuple[str, float]],
    *,
    us3m_pts: Optional[list[tuple[str, float]]] = None,
    end_date: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    sina_map = {str(b["date"])[:10]: float(b.get("last") or b.get("close") or 0.0) for b in sina_bars if b.get("date")}
    sp_map = {r["date"]: r["adj_close"] for r in sp500_rows}
    rf_idx = 0
    rf_cur = us10y_pts[0][1] if us10y_pts else 0.02
    cash_list = us3m_pts or []
    cash_idx = 0
    cash_cur = cash_list[0][1] if cash_list else rf_cur
    sp_cur = None

    # Precompute future split multiplier (product of splits strictly after date d)
    sorted_splits = sorted(splits_by_date.items(), key=lambda x: x[0], reverse=True)
    fb_scale, splice_warn = calibrate_yahoo_fallback_scale(
        yahoo_rows, sorted_splits, sina_map, end_date=end_date
    )
    if splice_warn:
        warnings.warn(splice_warn, UserWarning, stacklevel=2)

    merged: list[dict[str, Any]] = []
    diffs: list[float] = []
    sina_hits = 0
    max_split_jump = 0.0
    prev_adj = None

    for r in yahoo_rows:
        d = r["date"]
        if d > end_date:
            continue
        while rf_idx < len(us10y_pts) and us10y_pts[rf_idx][0] <= d:
            rf_cur = us10y_pts[rf_idx][1]
            rf_idx += 1
        if cash_list:
            while cash_idx < len(cash_list) and cash_list[cash_idx][0] <= d:
                cash_cur = cash_list[cash_idx][1]
                cash_idx += 1
        else:
            cash_cur = rf_cur
        if d in sp_map:
            sp_cur = sp_map[d]
        if sp_cur is None:
            continue

        fut_mult = 1.0
        for sd, ratio in sorted_splits:
            if sd > d:
                fut_mult *= ratio
            else:
                break
        y_unadj = r["y_close"] * fut_mult * fb_scale
        s_px = sina_map.get(d)
        if s_px and s_px > 0:
            unadj = s_px
            sina_hits += 1
            if y_unadj > 0:
                diffs.append(abs(s_px - y_unadj) / y_unadj)
        else:
            unadj = y_unadj

        adj = r["adj_close"]
        if prev_adj and prev_adj > 0:
            jmp = abs(adj / prev_adj - 1.0)
            if jmp > max_split_jump:
                max_split_jump = jmp
        prev_adj = adj

        merged.append({
            "date": d,
            "unadj_close": unadj,
            "adj_close": adj,
            "split_ratio": float(splits_by_date.get(d, 1.0)),
            "rf_10y": rf_cur,
            "cash_rf": cash_cur,
            "sp500tr": sp_cur,
        })

    diffs.sort()
    med_diff = diffs[len(diffs) // 2] if diffs else None
    audit = {
        "bars": len(merged),
        "sina_hits": sina_hits,
        "median_sina_vs_yahoo_unadj_diff": round(med_diff, 5) if med_diff is not None else None,
        "splits_count": len(splits_by_date),
        "max_abs_daily_tr_move": round(max_split_jump, 4),
        "yahoo_fallback_scale": round(fb_scale, 6),
        "splice_warning": splice_warn,
    }
    return merged, audit


def _discover_filing_dates(facts: dict[str, Any], start_date: str, end_date: str) -> list[tuple[str, str]]:
    """Return sorted [(period_end, earliest_filed)] for 10-K/10-Q filings in [start_date, end_date]."""
    min_period_end = f"{max(1990, int(str(start_date)[:4]) - 1):04d}-01-01"
    end_to_filed: dict[str, str] = {}
    for tax, tag in _FILING_SCAN_TAGS:
        cobj = (facts.get(tax) or {}).get(tag)
        if not isinstance(cobj, dict):
            continue
        items = (cobj.get("units") or {}).get("USD") or []
        for it in items:
            if not isinstance(it, dict):
                continue
            form = str(it.get("form") or "").upper()
            if form not in ("10-K", "10-Q"):
                continue
            p_end = str(it.get("end") or "")[:10]
            filed = str(it.get("filed") or "")[:10]
            if len(p_end) != 10 or len(filed) != 10:
                continue
            if p_end < min_period_end or filed < start_date or filed > end_date:
                continue
            if p_end not in end_to_filed or filed < end_to_filed[p_end]:
                end_to_filed[p_end] = filed

    raw = sorted(((pe, fl) for pe, fl in end_to_filed.items()), key=lambda x: (x[1], x[0]))
    dedup: list[tuple[str, str]] = []
    for pe, fl in raw:
        if dedup:
            prev_pe = date.fromisoformat(dedup[-1][0])
            cur_pe = date.fromisoformat(pe)
            prev_fl = date.fromisoformat(dedup[-1][1])
            cur_fl = date.fromisoformat(fl)
            # Collapse only near-duplicate filings for the same period (or filed within 20 days);
            # preserve distinct quarterly/annual reports (e.g. late 10-K + Q1 10-Q 35-45 days apart).
            if (cur_fl - prev_fl).days < 20 or abs((cur_pe - prev_pe).days) < 45:
                if pe > dedup[-1][0]:
                    dedup[-1] = (pe, fl)
                continue
        dedup.append((pe, fl))
    return dedup


def _extract_checkpoints_for_symbol(
    sym: str,
    xbrl_path: Path,
    sec_provider: Any,
    bal_tags: dict[str, Any],
    us10y_pts: list[tuple[str, float]],
    *,
    start_date: str,
    end_date: str,
    splits_by_date: Optional[dict[str, float]] = None,
) -> list[dict[str, Any]]:
    from providers.sec_xbrl import filter_companyfacts_as_of  # noqa: E402

    intang_tags = (
        ("us-gaap", "IntangibleAssetsNetExcludingGoodwill"),
        ("us-gaap", "FiniteLivedIntangibleAssetsNet"),
        ("ifrs-full", "IntangibleAssetsOtherThanGoodwill"),
    )
    raw_payload = json.loads(xbrl_path.read_text(encoding="utf-8"))
    facts_all = raw_payload.get("facts") or {}
    filing_pairs = _discover_filing_dates(facts_all, start_date, end_date)
    rf_idx = 0
    rf_cur = us10y_pts[0][1] if us10y_pts else 0.02
    checkpoints: list[dict[str, Any]] = []

    for period_end, filed_date in filing_pairs:
        while rf_idx < len(us10y_pts) and us10y_pts[rf_idx][0] <= filed_date:
            rf_cur = us10y_pts[rf_idx][1]
            rf_idx += 1

        filtered_facts = filter_companyfacts_as_of(facts_all, filed_date)
        env = sec_provider.fetch(
            "financials", sym, companyfacts_payload=raw_payload, as_of=filed_date, years=18
        )
        tables = env.data or {}
        inc_rows = tables.get("income") or []
        bal_rows = tables.get("balance") or []
        cf_rows = tables.get("cashflow") or []

        def _row_rev(r: dict[str, Any]) -> Optional[float]:
            v = r.get("Revenue")
            if isinstance(v, (int, float)):
                return float(v)
            sv = r.get("_ServicesRevenue")
            if isinstance(sv, (int, float)):
                return float(sv)
            return None

        cf_fy_map: dict[int, dict[str, Any]] = {}
        for r in cf_rows:
            if r.get("fp") != "FY":
                continue
            fy_yr = int(str(r.get("_date") or "0000")[:4])
            if fy_yr and fy_yr not in cf_fy_map:
                cf_fy_map[fy_yr] = r

        bal_fy_map: dict[int, dict[str, Any]] = {}
        for r in bal_rows:
            if r.get("TotalAssets") is None and r.get("CashEquivalents") is None:
                continue
            fy_yr = int(str(r.get("_date") or "0000")[:4])
            if fy_yr and fy_yr not in bal_fy_map:
                bal_fy_map[fy_yr] = r

        fy_map: dict[int, dict[str, Any]] = {}
        for r in inc_rows:
            if r.get("fp") != "FY":
                continue
            rev = _row_rev(r)
            ni = r.get("NetIncome")
            if rev is not None and isinstance(ni, (int, float)):
                fy_yr = int(str(r["_date"])[:4])
                if fy_yr not in fy_map:
                    cf_y = cf_fy_map.get(fy_yr) or {}
                    b_y = bal_fy_map.get(fy_yr) or {}
                    op_v = float(r.get("OperatingIncome") or 0.0)
                    ocf_v = cf_y.get("NetOperateCashFlow")
                    cap_v = cf_y.get("CapEx")
                    b_end = str(b_y.get("_date") or "")[:10]
                    eq_y = b_y.get("TotalShareholderEquity")
                    if eq_y is None and b_end:
                        ev_eq, _, _ = pit_us_data.pick_winning_tag_value(
                            filtered_facts, bal_tags["TotalShareholderEquity"], b_end, as_of=filed_date
                        )
                        eq_y = ev_eq
                    c_y, c_tag_y, _ = (
                        pit_us_data.pick_winning_tag_value(
                            filtered_facts, bal_tags["CashEquivalents"], b_end, as_of=filed_date
                        )
                        if b_end else (None, "", "")
                    )
                    st_y, _, _ = (
                        pit_us_data.pick_winning_tag_value(
                            filtered_facts, bal_tags["ShortTermInvestments"], b_end, as_of=filed_date
                        )
                        if b_end else (None, "", "")
                    )
                    lt_y, _, _ = (
                        pit_us_data.pick_winning_tag_value(
                            filtered_facts, bal_tags["LongTermMarketableSecurities"], b_end, as_of=filed_date
                        )
                        if b_end else (None, "", "")
                    )
                    cash_incl_y = c_tag_y == "CashCashEquivalentsAndShortTermInvestments"
                    broad_c_y = (
                        float(c_y if c_y is not None else (b_y.get("CashEquivalents") or 0.0))
                        + (0.0 if cash_incl_y else float(st_y if st_y is not None else (b_y.get("ShortTermInvestments") or 0.0)))
                        + float(lt_y if lt_y is not None else (b_y.get("LongTermMarketableSecurities") or 0.0))
                    )
                    debt_y = float(
                        b_y.get("TotalDebt")
                        if b_y.get("TotalDebt") is not None
                        else (float(b_y.get("ShortTermDebt") or 0.0) + float(b_y.get("LongTermDebt") or 0.0))
                    )
                    entry: dict[str, Any] = {
                        "fy": fy_yr,
                        "period_end": str(r["_date"])[:10],
                        "filed": r.get("filed"),
                        "revenue": round(rev / YI, 4),
                        "operating_profit": round(op_v / YI, 4),
                        "net_income": round(float(ni) / YI, 4),
                    }
                    if isinstance(ocf_v, (int, float)):
                        cap_abs = abs(float(cap_v)) if isinstance(cap_v, (int, float)) else 0.0
                        entry["ocf"] = round(float(ocf_v) / YI, 4)
                        entry["capex"] = round(cap_abs / YI, 4)
                        entry["fcf"] = round((float(ocf_v) - cap_abs) / YI, 4)
                    if b_y:
                        entry["equity"] = round(float(eq_y or 0.0) / YI, 4)
                        entry["total_debt"] = round(debt_y / YI, 4)
                        entry["broad_cash"] = round(broad_c_y / YI, 4)
                    # Split-normalized FY shares strictly as of filed_date (PIT-safe)
                    sh_fy_raw = (
                        r.get("WeightedAverageSharesDiluted")
                        or r.get("WeightedAverageSharesBasic")
                        or b_y.get("CommonSharesOutstanding")
                    )
                    if isinstance(sh_fy_raw, (int, float)) and sh_fy_raw > 1e5:
                        pe_fy_str = str(r["_date"])[:10]
                        mult_fy = 1.0
                        if splits_by_date:
                            for sd, ratio in splits_by_date.items():
                                if pe_fy_str < sd <= filed_date and ratio > 0:
                                    mult_fy *= ratio
                        entry["shares_norm"] = round((float(sh_fy_raw) * mult_fy) / YI, 6)
                    fy_map[fy_yr] = entry
        fy_history = [fy_map[y] for y in sorted(fy_map.keys())][-10:]

        ttm_ni, ni_filed = pit_us_data.extract_ttm_flow(inc_rows, "NetIncome", as_of=filed_date, strict_latest=True)
        ttm_rev, rev_filed = pit_us_data.extract_ttm_flow(inc_rows, "Revenue", as_of=filed_date, strict_latest=True)
        if ttm_rev is None:
            ttm_rev, rev_filed = pit_us_data.extract_ttm_flow(inc_rows, "_ServicesRevenue", as_of=filed_date, strict_latest=True)
        ttm_op, op_filed = pit_us_data.extract_ttm_flow(inc_rows, "OperatingIncome", as_of=filed_date)
        ttm_int, int_filed = pit_us_data.extract_ttm_flow(inc_rows, "InterestExpense", as_of=filed_date)
        ttm_ocf, ocf_filed = pit_us_data.extract_ttm_flow(cf_rows, "NetOperateCashFlow", as_of=filed_date)
        ttm_capex, cap_filed = pit_us_data.extract_ttm_flow(cf_rows, "CapEx", as_of=filed_date)
        if ttm_ocf is None and cf_fy_map:
            lat_cf = cf_fy_map[max(cf_fy_map.keys())]
            if isinstance(lat_cf.get("NetOperateCashFlow"), (int, float)):
                ttm_ocf = float(lat_cf["NetOperateCashFlow"])
                ocf_filed = str(lat_cf.get("filed") or "")
        if ttm_capex is None and cf_fy_map:
            lat_cf = cf_fy_map[max(cf_fy_map.keys())]
            if isinstance(lat_cf.get("CapEx"), (int, float)):
                ttm_capex = abs(float(lat_cf["CapEx"]))
                cap_filed = str(lat_cf.get("filed") or "")
        ttm_capex_abs = abs(float(ttm_capex)) if ttm_capex is not None else 0.0
        ttm_fcf = (float(ttm_ocf) - ttm_capex_abs) if ttm_ocf is not None else None
        ttm_div, div_filed = pit_us_data.extract_ttm_flow(cf_rows, "DividendsPaid", as_of=filed_date)
        ttm_bb, bb_filed = pit_us_data.extract_ttm_flow(cf_rows, "ShareRepurchase", as_of=filed_date)

        bs_row = next(
            (r for r in bal_rows if r.get("TotalAssets") is not None or r.get("TotalCurrentAssets") is not None),
            bal_rows[0] if bal_rows else {},
        )
        bs_end = str(bs_row.get("_date") or "")[:10]
        bs_filed = str(bs_row.get("filed") or "")

        cash_val, cash_tag, _ = pit_us_data.pick_winning_tag_value(
            filtered_facts, bal_tags["CashEquivalents"], bs_end, as_of=filed_date
        )
        st_val, st_tag, _ = pit_us_data.pick_winning_tag_value(
            filtered_facts, bal_tags["ShortTermInvestments"], bs_end, as_of=filed_date
        )
        lt_sec_val, lt_sec_tag, _ = pit_us_data.pick_winning_tag_value(
            filtered_facts, bal_tags["LongTermMarketableSecurities"], bs_end, as_of=filed_date
        )
        eq_val, _, _ = pit_us_data.pick_winning_tag_value(
            filtered_facts, bal_tags["TotalShareholderEquity"], bs_end, as_of=filed_date
        )
        gw_val, _, _ = pit_us_data.pick_winning_tag_value(
            filtered_facts, bal_tags["Goodwill"], bs_end, as_of=filed_date
        )
        intang_val, _, _ = pit_us_data.pick_winning_tag_value(
            filtered_facts, intang_tags, bs_end, as_of=filed_date
        )
        cash_includes_st = cash_tag == "CashCashEquivalentsAndShortTermInvestments"
        cash_eq_raw = float(cash_val if cash_val is not None else (bs_row.get("CashEquivalents") or 0.0))
        st_inv_raw = float(st_val if st_val is not None else (bs_row.get("ShortTermInvestments") or 0.0))
        lt_sec_raw = float(lt_sec_val if lt_sec_val is not None else (bs_row.get("LongTermMarketableSecurities") or 0.0))
        st_debt_raw = float(bs_row.get("ShortTermDebt") or 0.0)
        lt_debt_raw = float(bs_row.get("LongTermDebt") or 0.0)
        total_debt_raw = float(bs_row.get("TotalDebt") if bs_row.get("TotalDebt") is not None else (st_debt_raw + lt_debt_raw))
        ca_raw = float(bs_row.get("TotalCurrentAssets") or 0.0)
        cl_raw = float(bs_row.get("TotalCurrentLiabilities") or 0.0)
        assets_raw = float(bs_row.get("TotalAssets") or 0.0)
        liab_raw = float(bs_row.get("TotalLiability") or 0.0)
        eq_raw = float(eq_val if eq_val is not None else (bs_row.get("TotalShareholderEquity") or 0.0))
        gw_raw = float(gw_val if gw_val is not None else (bs_row.get("Goodwill") or 0.0))
        intang_raw = float(intang_val or 0.0)
        shares_raw, shares_filed, shares_src = pit_us_data.select_fresh_shares(bal_rows, inc_rows, filed_date)

        filed_dates = [
            d for d in (ni_filed, rev_filed, op_filed, int_filed, ocf_filed, cap_filed, div_filed, bb_filed, bs_filed, shares_filed)
            if d and len(str(d)) >= 10
        ]
        max_filed = max(str(d)[:10] for d in filed_dates) if filed_dates else filed_date

        checkpoints.append({
            "filed_date": filed_date,
            "period_end": period_end,
            "bs_period_end": bs_end,
            "max_filed": max_filed,
            "rf_10y": round(rf_cur, 5),
            "shares_source": shares_src,
            "ttm_ni_missing": ttm_ni is None,
            "financials": {
                "ttm_net_income": round((ttm_ni or 0.0) / YI, 4),
                "ttm_revenue": round((ttm_rev or 0.0) / YI, 4),
                "ttm_operating_profit": round((ttm_op or 0.0) / YI, 4),
                "ttm_interest_expense": round(abs(ttm_int or 0.0) / YI, 4),
                "ttm_ocf": round(float(ttm_ocf) / YI, 4) if ttm_ocf is not None else None,
                "ttm_capex": round(ttm_capex_abs / YI, 4) if ttm_ocf is not None else None,
                "ttm_fcf": round(ttm_fcf / YI, 4) if ttm_fcf is not None else None,
                "ttm_dividends": round(abs(ttm_div or 0.0) / YI, 4),
                "ttm_buybacks": round(abs(ttm_bb or 0.0) / YI, 4),
                "total_shares": round(shares_raw / YI, 6),
                "cash_and_equivalents": round(cash_eq_raw / YI, 4),
                "short_term_investments": round(st_inv_raw / YI, 4),
                "long_term_marketable_securities": round(lt_sec_raw / YI, 4),
                "long_term_investments": 0.0,
                "cash_includes_st": cash_includes_st,
                "short_term_debt": round(st_debt_raw / YI, 4),
                "long_term_debt": round(lt_debt_raw / YI, 4),
                "total_debt": round(total_debt_raw / YI, 4),
                "total_assets": round(assets_raw / YI, 4),
                "total_liabilities": round(liab_raw / YI, 4),
                "total_equity": round(eq_raw / YI, 4),
                "goodwill": round(gw_raw / YI, 4),
                "intangibles": round(intang_raw / YI, 4),
                "current_assets": round(ca_raw / YI, 4),
                "current_liabilities": round(cl_raw / YI, 4),
            },
            "fy_history": fy_history,
        })
    return checkpoints


def fetch_backtest_data(*, registry_path: Path = DEFAULT_REGISTRY, work_root: Path) -> dict[str, Any]:
    if str(DATA_PIPELINE_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(DATA_PIPELINE_SCRIPTS))
    reg = load_backtest_registry(registry_path)
    is_cn_hk = str(reg.get("market_scope") or "") == "cn_hk" or any(
        str(r.get("market") or "us") in ("cn", "hk") for r in reg["universe"]
    )
    if is_cn_hk:
        return _fetch_cn_hk_backtest_data(reg, work_root=work_root)
    return _fetch_us_backtest_data(reg, work_root=work_root)


def _fetch_cn_hk_backtest_data(reg: dict[str, Any], *, work_root: Path) -> dict[str, Any]:
    from core.config import load_config  # noqa: E402
    from providers.hithink import HithinkProvider  # noqa: E402
    from providers.tencent_kline import TencentKline  # noqa: E402
    from providers.westock import WestockProvider  # noqa: E402

    end_date = str(reg.get("end_date") or "2025-12-31")
    root = _bt_root(work_root)
    for d in (
        "westock_fin_cache",
        "westock_fin_20y_cache",
        "hithink_fin_20y_cache",
        "tk_kline_cache",
        "yahoo_cache",
        "chinabond_cache",
        "csindex_cache",
        "fx_cache",
        "checkpoints",
        "daily_bars",
    ):
        (root / d).mkdir(parents=True, exist_ok=True)

    cfg = load_config()
    ws = WestockProvider(config=cfg)
    tk = TencentKline(config=cfg)
    ht = HithinkProvider(cfg) if cfg.hithink_api_key else None

    cn10y_pts, cn3m_pts = pit_cn_hk_data.load_cn_rates_series(list(range(2012, 2026)), root / "chinabond_cache")
    h00300_rows = pit_cn_hk_data.load_h00300_series(
        root / "csindex_cache" / "H00300.json", start="20120101", end=end_date.replace("-", "")
    )
    fx_pts = pit_cn_hk_data.load_hkdcny_fx_series(root / "fx_cache" / "HKDCNY.json")

    summary_rows: list[dict[str, Any]] = []
    for row in reg["universe"]:
        sym = str(row["symbol"])
        market = str(row["market"])
        y_ticker = str(row.get("yahoo_ticker") or sym)
        start_date = str(row["start_date"])
        fpy = int(row.get("filings_per_year") or 4)

        # 1. westock 20Y financials (with InfoPublDate)
        ws_path = root / "westock_fin_20y_cache" / f"{sym}.json"
        if ws_path.is_file() and ws_path.stat().st_size > 200:
            ws_tables = json.loads(ws_path.read_text(encoding="utf-8"))
        else:
            env = ws.fetch("financials", sym, years=20)
            ws_tables = dict(env.data or {})
            ws_path.write_text(json.dumps(ws_tables, ensure_ascii=False), encoding="utf-8")
            time.sleep(0.2)

        # 1b. CN first-hand HiThink 20Y CapEx & InterestExpense
        ht_tables = None
        if market == "cn" and ht is not None:
            ht_path = root / "hithink_fin_20y_cache" / f"{sym}.json"
            if ht_path.is_file() and ht_path.stat().st_size > 200:
                ht_tables = json.loads(ht_path.read_text(encoding="utf-8"))
            else:
                env_ht = ht.fetch("financials", sym, years=20, statements=("cashflow", "income"))
                ht_tables = dict(env_ht.data or {})
                ht_path.write_text(json.dumps(ht_tables, ensure_ascii=False), encoding="utf-8")
                time.sleep(0.15)

        # 2. tencent_kline unadjusted daily bars (fq="none")
        tk_path = root / "tk_kline_cache" / f"{sym}.json"
        if tk_path.is_file() and tk_path.stat().st_size > 100:
            tk_bars = json.loads(tk_path.read_text(encoding="utf-8"))
        else:
            env_k = tk.fetch("kline", sym, start="2012-01-01", end=end_date, fq="none")
            tk_bars = sorted(
                [dict(b) for b in ((env_k.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")],
                key=lambda x: str(x["date"]),
            )
            tk_path.write_text(json.dumps(tk_bars, ensure_ascii=False), encoding="utf-8")
            time.sleep(0.15)

        # 3. Yahoo chart (total return adjclose + splits + dividends)
        y_raw = _fetch_yahoo_chart(y_ticker, root / "yahoo_cache" / f"{y_ticker}.json")
        y_rows, splits = _parse_yahoo_series(y_raw)
        y_divs = pit_cn_hk_data.parse_yahoo_dividends(y_raw)

        # 4. Merge daily bars
        merged_bars, bar_audit = pit_cn_hk_data.merge_cn_hk_daily_bars(
            market=market,
            yahoo_rows=y_rows,
            splits_by_date=splits,
            tk_bars=tk_bars,
            h00300_rows=h00300_rows,
            cn10y_pts=cn10y_pts,
            cn3m_pts=cn3m_pts,
            fx_pts=fx_pts if market == "hk" else None,
            end_date=end_date,
        )
        (root / "daily_bars" / f"{sym}.json").write_text(
            json.dumps({"bars": merged_bars, "audit": bar_audit}, ensure_ascii=False),
            encoding="utf-8",
        )

        # 5. Strictly PIT filing checkpoints (schema v4)
        cps = pit_cn_hk_data.extract_cn_hk_checkpoints(
            market=market,
            westock_tables=ws_tables,
            cn10y_pts=cn10y_pts,
            yahoo_divs=y_divs,
            splits_by_date=splits,
            start_date=start_date,
            end_date=end_date,
            filings_per_year=fpy,
            hithink_tables=ht_tables,
        )
        (root / "checkpoints" / f"{sym}.json").write_text(
            json.dumps({"schema_version": CHECKPOINT_SCHEMA_VERSION, "checkpoints": cps}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        summary_rows.append({
            "symbol": sym,
            "market": market,
            "group": row["group"],
            "checkpoints": len(cps),
            "filings_per_year": fpy,
            **bar_audit,
        })

    report = {
        "fetched_at": _now_ts(),
        "market_scope": "cn_hk",
        "count": len(summary_rows),
        "cn10y_points": len(cn10y_pts),
        "cn3m_points": len(cn3m_pts),
        "h00300_points": len(h00300_rows),
        "hkdcny_points": len(fx_pts),
        "symbols": summary_rows,
    }
    (root / "fetch_summary_cn_hk.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _fetch_us_backtest_data(reg: dict[str, Any], *, work_root: Path) -> dict[str, Any]:
    from core.config import load_config  # noqa: E402
    from core.http_client import http_get  # noqa: E402
    from providers.sec_xbrl import BALANCE_SPECS, SEC_COMPANYFACTS_URL, SecXbrlProvider  # noqa: E402
    from providers.sina_us_kline import SinaUsKline  # noqa: E402

    end_date = str(reg.get("end_date") or "2025-12-31")
    root = _bt_root(work_root)
    cal_root = work_root / "val_calibration"
    for d in ("xbrl_cache", "sina_kline_cache", "yahoo_cache", "treasury_csv", "checkpoints", "daily_bars"):
        (root / d).mkdir(parents=True, exist_ok=True)

    cfg = load_config()
    sec = SecXbrlProvider(cfg)
    sina = SinaUsKline()
    bal_tags = {name: tags for name, _uk, tags in BALANCE_SPECS}

    end_dt = date.fromisoformat(end_date[:10])
    min_start_yr = min(int(str(r["start_date"])[:4]) for r in reg["universe"])
    p1_ts = int(datetime(min_start_yr - 1, 1, 1, tzinfo=timezone.utc).timestamp())
    p2_ts = yahoo_events_p2_ts(end_dt)
    sina_fresh_cutoff = date.fromordinal(end_dt.toordinal() - 5).isoformat()

    us10y_pts, us3m_pts = _load_us_rates_map(
        list(range(min_start_yr - 1, end_dt.year + 1)), root / "treasury_csv", cal_root / "treasury_csv"
    )
    sp_raw = _fetch_yahoo_chart("^SP500TR", root / "yahoo_cache" / "SP500TR.json", p1=p1_ts, p2=p2_ts)
    sp_rows, _ = _parse_yahoo_series(sp_raw)

    summary_rows: list[dict[str, Any]] = []
    for row in reg["universe"]:
        sym = str(row["symbol"])
        ticker = sym[2:]
        start_date = str(row["start_date"])

        # 1. SEC companyfacts (prefer read-only reuse from val_calibration)
        cal_xp = cal_root / "xbrl_cache" / f"{sym}_companyfacts.json"
        bt_xp = root / "xbrl_cache" / f"{sym}_companyfacts.json"
        if cal_xp.is_file() and cal_xp.stat().st_size > 1000:
            xp = cal_xp
        elif bt_xp.is_file() and bt_xp.stat().st_size > 1000:
            xp = bt_xp
        else:
            cik10 = sec.resolve_cik(sym)
            raw_txt = http_get(
                SEC_COMPANYFACTS_URL.format(cik=cik10),
                headers=sec._sec_headers(),
                timeout=35.0,
                use_proxy=bool(cfg.proxy),
                proxy=cfg.proxy,
            )
            bt_xp.write_text(raw_txt, encoding="utf-8")
            xp = bt_xp
            time.sleep(0.25)

        # 2. Sina unadjusted kline (prefer read-only reuse if covers end_date)
        sina_bars: list[dict[str, Any]] = []
        cal_kp = cal_root / "kline_cache" / f"{sym}.json"
        bt_kp = root / "sina_kline_cache" / f"{sym}.json"
        for kp in (cal_kp, bt_kp):
            if kp.is_file() and kp.stat().st_size > 100:
                cand = json.loads(kp.read_text(encoding="utf-8"))
                if cand and str(cand[-1].get("date") or "") >= sina_fresh_cutoff:
                    sina_bars = cand
                    break
        if not sina_bars:
            env = sina.fetch("kline", sym, start=f"{min_start_yr - 1}-01-01", end=end_date, fq="none")
            sina_bars = sorted(
                [dict(b) for b in ((env.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")],
                key=lambda x: str(x["date"]),
            )
            bt_kp.write_text(json.dumps(sina_bars, ensure_ascii=False), encoding="utf-8")

        # 3. Yahoo chart (total return adjclose + splits)
        y_raw = _fetch_yahoo_chart(ticker, root / "yahoo_cache" / f"{ticker}.json", p1=p1_ts, p2=p2_ts)
        y_rows, splits = _parse_yahoo_series(y_raw)

        # 4. Merge daily bars
        merged_bars, bar_audit = _merge_daily_bars(
            y_rows, splits, sina_bars, sp_rows, us10y_pts, us3m_pts=us3m_pts, end_date=end_date
        )
        (root / "daily_bars" / f"{sym}.json").write_text(
            json.dumps({"bars": merged_bars, "audit": bar_audit}, ensure_ascii=False),
            encoding="utf-8",
        )

        # 5. Extract strictly point-in-time checkpoints (versioned cache schema_version=2)
        cps_path = root / "checkpoints" / f"{sym}.json"
        cps = None
        if cps_path.is_file() and cps_path.stat().st_size > 100:
            loaded = json.loads(cps_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("schema_version") == CHECKPOINT_SCHEMA_VERSION:
                cps = loaded.get("checkpoints")
        if cps is None:
            cps = _extract_checkpoints_for_symbol(
                sym,
                xp,
                sec,
                bal_tags,
                us10y_pts,
                start_date=start_date,
                end_date=end_date,
                splits_by_date=splits,
            )
            cps_path.write_text(
                json.dumps({"schema_version": CHECKPOINT_SCHEMA_VERSION, "checkpoints": cps}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        summary_rows.append({
            "symbol": sym,
            "group": row["group"],
            "checkpoints": len(cps),
            **bar_audit,
        })

    report = {"fetched_at": _now_ts(), "count": len(summary_rows), "symbols": summary_rows}
    (root / "fetch_summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _fmt_pct(v: Optional[float]) -> str:
    return f"{v:+.1%}" if isinstance(v, (int, float)) else "—"


def _fmt_pct_plain(v: Optional[float]) -> str:
    return f"{v:.1%}" if isinstance(v, (int, float)) else "—"


def _summarize_group(rows: list[dict[str, Any]], mode: str) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {}
    ms = [r[mode] for r in rows]
    navs = [float(m["final_nav"]) for m in ms]
    avg_nav = sum(navs) / n
    median_nav = float(statistics.median(navs))
    navs_sorted = sorted(navs)
    trimmed_top1_avg_nav = (sum(navs_sorted[:-1]) / (n - 1)) if n >= 3 else avg_nav
    pos_excess = [max(0.0, v - 1.0) for v in navs]
    tot_pos_excess = sum(pos_excess)
    top1_excess_share = (max(pos_excess) / tot_pos_excess) if tot_pos_excess > 1e-12 else 0.0
    avg_t1 = sum(r["tier1_final_nav"] for r in rows) / n
    avg_tbill = sum(r.get("tbill_final_nav", r["tier1_final_nav"]) for r in rows) / n
    avg_t2 = sum(r["tier2_final_nav"] for r in rows) / n
    cagrs = [m["cagr"] for m in ms if m["cagr"] is not None]
    xirrs = [m["deployed_xirr"] for m in ms if m["deployed_xirr"] is not None]
    w1 = sum(1 for m in ms if m["beat_tier1"])
    w2 = sum(1 for m in ms if m["beat_tier2"])
    active_rows = [m for m in ms if float(m.get("max_deployed_pct") or 0.0) > 1e-9]
    active_n = len(active_rows)
    active_w1 = sum(1 for m in active_rows if m["beat_tier1"])
    active_w2 = sum(1 for m in active_rows if m["beat_tier2"])
    mdds = [m["max_drawdown"] for m in ms]
    avg_dep = sum(m["max_deployed_pct"] for m in ms) / n
    return {
        "n": n,
        "win_tier1": w1,
        "win_tier1_rate": round(w1 / n, 4),
        "win_tier2": w2,
        "win_tier2_rate": round(w2 / n, 4),
        "active_deployed_n": active_n,
        "active_win_tier1": active_w1,
        "active_win_tier2": active_w2,
        "avg_nav": round(avg_nav, 3),
        "median_nav": round(median_nav, 3),
        "trimmed_top1_avg_nav": round(trimmed_top1_avg_nav, 3),
        "top1_excess_share": round(top1_excess_share, 4),
        "avg_tbill_nav": round(avg_tbill, 3),
        "avg_t1_nav": round(avg_t1, 3),
        "avg_t2_nav": round(avg_t2, 3),
        "avg_cagr": round(sum(cagrs) / len(cagrs), 4) if cagrs else None,
        "avg_xirr": round(sum(xirrs) / len(xirrs), 4) if xirrs else None,
        "avg_mdd": round(sum(mdds) / n, 4),
        "worst_stock_mdd": round(min(mdds), 4),
        "avg_max_deployed_pct": round(avg_dep, 1),
    }


def render_backtest_report(
    results: list[dict[str, Any]],
    audit_map: dict[str, Any],
    *,
    label: str,
    tier1_label: str = "美国 10 年期国债（US10Y）",
    tier2_label: str = "标普 500 全收益（^SP500TR）",
    cash_label: str = "美国 3 个月短期国债（US3M）",
    title_prefix: str = "美股巴菲特单票财报净值回溯报告（Phase 1",
    use_belief_gate: bool = False,
    diag_map: Optional[dict[str, dict[str, Any]]] = None,
) -> str:
    gate_tag = " + B2 信念停买门" if use_belief_gate else ""
    lines = [
        f"# {title_prefix} · `{label}`{gate_tag}）",
        "",
        f"- **生成时间**：`{_now_ts()}`",
        f"- **执行规则**：慢买（财报 `T+1` 不复权收盘价，季报合理 `+12.5%` / 重仓 `+25.0%`，半年报等比折算为合理 `+25.0%` / 重仓 `+50.0%`，8 份子弹打满为止）× 快卖（Mode B：日线触及 `1.00×/1.15×/1.30×/1.45× S₀` 各卖 `25%`，资金回流短债现金池；Mode A：买满长持不卖）。",
        f"- **三率分离口径（起算 `NAV = 1.0000`）**：闲置现金与卖出回笼资金 = **{cash_label}**｜DCF 估值折现锚与第一档基准（T1） = **{tier1_label}**｜第二档基准（T2） = **{tier2_label}**（含股息再投资）。",
        "- **估值引擎**：直接调用独立生产 Skill `skills/valuation/scripts/dcf_scenario.py`（R1–R4 完整口径），严格 Point-in-Time（`max_filed <= filed_date`，总泄密数 = "
        f"`{sum(r['data_leaks'] for r in results)}`）。",
        "",
        "## 一、分组胜率与净值汇总",
        "",
        "| 分组 | 模式 | 样本数 | 赢国债T1 | 赢基准T2 | 均值期末净值 | 均值短债净值 | 均值T1净值 | 均值T2净值 | 均值 CAGR | 已投均值 XIRR | 均值最大回撤 | 均值最高仓位 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for grp in ("A_quality", "B_cyclical", "C_value_trap"):
        g_rows = [r for r in results if r["group"] == grp]
        if not g_rows:
            continue
        for mode, m_lbl in (("mode_a", "A·长持"), ("mode_b", "B·阶梯卖")):
            s = _summarize_group(g_rows, mode)
            lines.append(
                f"| {GROUP_LABELS[grp]} | {m_lbl} | {s['n']} | "
                f"{s['win_tier1']}/{s['n']} ({s['win_tier1_rate']:.0%}) | "
                f"{s['win_tier2']}/{s['n']} ({s['win_tier2_rate']:.0%}) | "
                f"{s['avg_nav']:.2f} | {s['avg_tbill_nav']:.2f} | {s['avg_t1_nav']:.2f} | {s['avg_t2_nav']:.2f} | "
                f"{_fmt_pct(s['avg_cagr'])} | {_fmt_pct(s['avg_xirr'])} | "
                f"{_fmt_pct_plain(s['avg_mdd'])} | {s['avg_max_deployed_pct']:.1f}% |"
            )

    lines.extend([
        "",
        "## 二、逐票明细（Mode A 长持 vs Mode B 快卖 vs 双档基准）",
        "",
        "| 分组 | 代码 | 区间 (年) | 股票全持净值 (CAGR) | T1净值 | T2净值 | Mode A 净值 (CAGR/XIRR) | Mode B 净值 (CAGR/XIRR) | 最高仓位 / 满仓耗时 | 买卖次数 (A/B) | 回撤 (A/B) | Mode B 评级 |",
        "|---|---|---|---:|---:|---:|---:|---:|---|---|---|",
    ])
    for grp in ("A_quality", "B_cyclical", "C_value_trap"):
        for r in [x for x in results if x["group"] == grp]:
            ma, mb = r["mode_a"], r["mode_b"]
            full_s = f"{ma['filings_to_full']}期" if ma["filings_to_full"] is not None else "未满"
            lines.append(
                f"| {grp[0]} | `{r['symbol']}` | {r['start_date'][:4]}–{r['end_date'][:4]} ({r['span_years']:.1f}) | "
                f"{r['stock_bh_final_nav']:.2f} ({_fmt_pct(r['stock_bh_cagr'])}) | "
                f"{r['tier1_final_nav']:.2f} | {r['tier2_final_nav']:.2f} | "
                f"{ma['final_nav']:.2f} ({_fmt_pct(ma['cagr'])} / {_fmt_pct(ma['deployed_xirr'])}) | "
                f"{mb['final_nav']:.2f} ({_fmt_pct(mb['cagr'])} / {_fmt_pct(mb['deployed_xirr'])}) | "
                f"{ma['max_deployed_pct']:.0f}% / {full_s} | "
                f"{ma['buy_events']}买 / {mb['buy_events']}买{mb['sell_events']}卖 | "
                f"{_fmt_pct_plain(ma['max_drawdown'])} / {_fmt_pct_plain(mb['max_drawdown'])} | "
                f"{mb['verdict']} |"
            )

    lines.extend([
        "",
        "## 三、数据质量与零前视审计",
        "",
        "| 代码 | 日线条数 | 直连不复权命中 | 直连 vs Yahoo 复原中位差 | 拆股次数 | 单日最大TR波动 | 财报点 (有效 / 负利 / 缺TTM / 护栏抑卖) | 泄密数 |",
        "|---|---:|---:|---:|---:|---:|---|---:|",
    ])
    for r in results:
        a = audit_map.get(r["symbol"]) or {}
        raw_md = a.get("median_src_vs_yahoo_unadj_diff")
        if raw_md is None:
            raw_md = a.get("median_sina_vs_yahoo_unadj_diff")
        raw_hits = a.get("source_hits") if a.get("source_hits") is not None else a.get("sina_hits", "—")
        md = f"{raw_md:.3%}" if raw_md is not None else "—"
        lines.append(
            f"| `{r['symbol']}` | {a.get('bars', '—')} | {raw_hits} | {md} | "
            f"{a.get('splits_count', '—')} | {_fmt_pct_plain(a.get('max_abs_daily_tr_move'))} | "
            f"{r['valid_filings']} / {r['skipped_neg_ni_filings']} / {r.get('skipped_missing_ttm_filings', 0)} / {r.get('suppressed_fake_bubble_filings', 0)} | {r['data_leaks']} |"
        )
    if diag_map:
        under = [
            r for r in results
            if float(r["mode_a"].get("max_deployed_pct") or 0.0) < 100.0 - 1e-6
            and r["symbol"] in diag_map
        ]
        if under:
            lines.extend([
                "",
                "## 四、低仓位/零建仓标的买点距离诊断（`max_deployed_pct < 100%`）",
                "",
                "| 分组 | 代码 | 最高仓位 | 有效财报 | 触及买线次数 | ≤1.15×买线 | 最低 `px/fair` | P10 `px/fair` | 中位 `px/fair` | 最近日期 | 当日价 / 合理买线 / 重仓线 (PE) |",
                "|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|",
            ])
            for r in under:
                d = diag_map[r["symbol"]]
                min_s = f"{d['min_px_to_fair']:.2f}×" if d.get("min_px_to_fair") is not None else "—"
                p10_s = f"{d['p10_px_to_fair']:.2f}×" if d.get("p10_px_to_fair") is not None else "—"
                med_s = f"{d['median_px_to_fair']:.2f}×" if d.get("median_px_to_fair") is not None else "—"
                if d.get("closest_price") is not None:
                    pe_s = f"{d['closest_pe']:.1f}×" if d.get("closest_pe") is not None else "—"
                    snap_s = f"{d['closest_price']:.2f} / {d['closest_fair_line']:.2f} / {d['closest_heavy_line']:.2f} ({pe_s})"
                else:
                    snap_s = "—"
                lines.append(
                    f"| {r['group'][0]} | `{r['symbol']}` | {r['mode_a']['max_deployed_pct']:.0f}% | "
                    f"{d['valid_filings']} | {d['buy_signal_count']} | {d['within_15pct_count']} | "
                    f"{min_s} | {p10_s} | {med_s} | {d.get('closest_date') or '—'} | {snap_s} |"
                )
    lines.append("")
    lines.append("> 注：本报告为离线机械定量回溯（零 LLM 介入，风险档与确定性档按注册表预设），C 组（价值陷阱）默认不加 3R 护城河拦截门，用以量化护城河定级的防守价值；可通过 `--belief-gate` 或 `ablate` 子命令启用/对照 `B2` 序贯信念停买门。")
    return "\n".join(lines) + "\n"


def _deliver_inbox(md_path: Path, *, title: str, source_key: str) -> dict[str, Any]:
    payload = {
        "title": title,
        "format": "markdown",
        "content": md_path.read_text(encoding="utf-8"),
        "source_key": source_key,
        "source_hint": "invest-rehearsal-backtest",
    }
    req = urllib.request.Request(
        f"{resolve_ai_desk_url()}/api/docs",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_ablation(
    universe: list[dict[str, Any]],
    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    sell_ladder_mults: tuple[float, ...] = DEFAULT_SELL_LADDER,
    label: str = "us_stage3_bayes_v1",
    include_volatile_exempt: bool = False,
) -> dict[str, Any]:
    """Run controlled B0 vs B2 (optionally + B2_ex_vol exempting volatile) ablation on cached PIT data."""
    specs: list[tuple[str, bool, tuple[str, ...]]] = [
        ("B0", False, ()),
        ("B2", True, ()),
    ]
    if include_volatile_exempt:
        specs.append(("B2_ex_vol", True, ("volatile",)))
    arms: dict[str, Any] = {}
    for arm_name, use_belief, exempt_tiers in specs:
        res_list: list[dict[str, Any]] = []
        for row in universe:
            bars, cps = data_map[str(row["symbol"])]
            res_list.append(
                simulate_single_stock(
                    row,
                    bars,
                    cps,
                    sell_ladder_mults=sell_ladder_mults,
                    use_belief_gate=use_belief,
                    belief_exempt_tiers=exempt_tiers,
                )
            )
        arms[arm_name] = {
            "use_belief_gate": use_belief,
            "belief_exempt_tiers": list(exempt_tiers),
            "count": len(res_list),
            "total_data_leaks": sum(r["data_leaks"] for r in res_list),
            "groups": {
                g: {
                    "mode_a": _summarize_group([r for r in res_list if r["group"] == g], "mode_a"),
                    "mode_b": _summarize_group([r for r in res_list if r["group"] == g], "mode_b"),
                }
                for g in ("A_quality", "B_cyclical", "C_value_trap")
            },
            "results": res_list,
        }
    return {"label": label, "generated_at": _now_ts(), "arms": arms}


def render_ablation_report(
    ablation: dict[str, Any],
    *,
    tier1_label: str = "10年期国债",
    tier2_label: str = "宽基TR",
    cash_label: str = "3个月短期国债",
) -> str:
    label = ablation["label"]
    arms = ablation["arms"]
    arm_names = [k for k in ("B0", "B2", "B2_ex_vol") if k in arms]
    arm_title = " vs ".join(arm_names)
    lines = [
        f"# Stage 3/4/5 贝叶斯信念门对照实验报告（`{label}` / `{arm_title}`）",
        "",
        f"- **生成时间**：`{ablation['generated_at']}`",
        f"- **三率分离口径**：闲置现金与卖出回笼 = **{cash_label}**｜DCF 锚与 T1 = **{tier1_label}**｜T2 = **{tier2_label}**。",
        "- **实验臂定义**（严格锁定 R1–R4、反假泡沫护栏与 8 份子弹慢买 + 4 档阶梯快卖，仅切换 `B2` 及其周期豁免）：",
        "  - `B0`：生产确定性基线（`derive_conservative_g1` + 无信念门）",
        "  - `B2`：季报财务证据序贯贝叶斯信念门（`P_0=0.65`；`<0.40` 停买，`[0.40,0.65)` 严折扣限 1 份）",
    ]
    if "B2_ex_vol" in arms:
        lines.append("  - `B2_ex_vol`：同 `B2`，但豁免 `risk_tier == \"volatile\"` 强周期标的停买拦截")
    lines.extend([
        "",
        "## 一、分组汇总（Mode A 长持 vs Mode B 阶梯卖）",
        "",
        f"| 分组 | 模式 | 实验臂 | 赢{tier1_label} | 赢{tier2_label} | 均值净值 | 均值短债 | 均值CAGR | 已投均值XIRR | 均值回撤 | 均值最高仓位 |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for grp in ("A_quality", "B_cyclical", "C_value_trap"):
        for mode, m_lbl in (("mode_a", "A·长持"), ("mode_b", "B·阶梯卖")):
            for arm_name in arm_names:
                s = (arms[arm_name]["groups"].get(grp) or {}).get(mode) or {}
                if not s:
                    continue
                lines.append(
                    f"| {GROUP_LABELS[grp]} | {m_lbl} | `{arm_name}` | "
                    f"{s['win_tier1']}/{s['n']} ({s['win_tier1_rate']:.0%}) | "
                    f"{s['win_tier2']}/{s['n']} ({s['win_tier2_rate']:.0%}) | "
                    f"{s['avg_nav']:.2f} | {s['avg_tbill_nav']:.2f} | {_fmt_pct(s['avg_cagr'])} | {_fmt_pct(s['avg_xirr'])} | "
                    f"{_fmt_pct_plain(s['avg_mdd'])} | {s['avg_max_deployed_pct']:.1f}% |"
                )

    header_cols = ["分组", "代码", "`B0` A/B", "`B2` A/B"]
    sep_cols = ["---", "---", "---:", "---:"]
    if "B2_ex_vol" in arms:
        header_cols.append("`B2_ex_vol` A/B")
        sep_cols.append("---:")
    header_cols.extend(["`B2` 终值/最低信念", "`B2` 拦截买次"])
    sep_cols.extend(["---", "---:"])
    if "B2_ex_vol" in arms:
        header_cols.append("`B2_ex_vol` 拦截")
        sep_cols.append("---:")
    lines.extend([
        "",
        "## 二、逐票关键对照（Mode A / Mode B 净值与 B2 信念拦截）",
        "",
        "| " + " | ".join(header_cols) + " |",
        "|" + "|".join(sep_cols) + "|",
    ])
    b2_map = {r["symbol"]: r for r in arms["B2"]["results"]}
    ex_map = {r["symbol"]: r for r in arms["B2_ex_vol"]["results"]} if "B2_ex_vol" in arms else {}
    for grp in ("A_quality", "B_cyclical", "C_value_trap"):
        for r0 in [x for x in arms["B0"]["results"] if x["group"] == grp]:
            sym = r0["symbol"]
            r2 = b2_map[sym]
            cols = [
                grp[0],
                f"`{sym}`",
                f"{r0['mode_a']['final_nav']:.2f}/{r0['mode_b']['final_nav']:.2f}",
                f"{r2['mode_a']['final_nav']:.2f}/{r2['mode_b']['final_nav']:.2f}",
            ]
            if "B2_ex_vol" in arms:
                rx = ex_map[sym]
                cols.append(f"{rx['mode_a']['final_nav']:.2f}/{rx['mode_b']['final_nav']:.2f}")
            cols.extend([
                f"{r2['final_belief_p']:.2f} / {r2['min_belief_p']:.2f}",
                str(r2["belief_blocked_buys"]),
            ])
            if "B2_ex_vol" in arms:
                cols.append(str(ex_map[sym]["belief_blocked_buys"]))
            lines.append("| " + " | ".join(cols) + " |")
    return "\n".join(lines) + "\n"


def _run_sell_arms(
    universe: list[dict[str, Any]],
    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]],
) -> dict[str, Any]:
    arms: dict[str, Any] = {}
    for spec in SELL_ABLATION_ARMS:
        arm_name = str(spec["name"])
        ladder = tuple(float(x) for x in spec["ladder"])
        core_pct = float(spec["core_pct"])
        trough_r = float(spec["trough_ni_ratio"])
        res_list = [
            simulate_single_stock(
                row,
                data_map[str(row["symbol"])][0],
                data_map[str(row["symbol"])][1],
                sell_ladder_mults=ladder,
                high_certainty_min_core_pct=core_pct,
                trough_ni_ratio=trough_r,
            )
            for row in universe
        ]
        arms[arm_name] = {
            "config": {
                "ladder": list(ladder),
                "core_pct": core_pct,
                "trough_ni_ratio": trough_r,
            },
            "count": len(res_list),
            "total_data_leaks": sum(r["data_leaks"] for r in res_list),
            "groups": {
                g: {
                    "mode_a": _summarize_group([r for r in res_list if r["group"] == g], "mode_a"),
                    "mode_b": _summarize_group([r for r in res_list if r["group"] == g], "mode_b"),
                }
                for g in ("A_quality", "B_cyclical", "C_value_trap")
            },
            "results": res_list,
        }
    return arms


def run_sell_ablation(
    universe: list[dict[str, Any]],
    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    holdout_universe: Optional[list[dict[str, Any]]] = None,
    holdout_data_map: Optional[dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]]] = None,
    label: str = "stage5b_sell_ladder_v1",
) -> dict[str, Any]:
    """Run 6-arm Mode B sell-ladder selection on primary universe (US), then blind-verify on holdout (CN/HK)."""
    arms = _run_sell_arms(universe, data_map)
    s0_a = (arms["S0_base"]["groups"].get("A_quality") or {}).get("mode_a") or {}
    s0_b = (arms["S0_base"]["groups"].get("A_quality") or {}).get("mode_b") or {}
    mode_a_mdd = abs(float(s0_a.get("avg_mdd") or 0.0))
    s0_b_mdd = abs(float(s0_b.get("avg_mdd") or 0.0))
    s0_b_xirr = float(s0_b.get("avg_xirr") or 0.0)
    max_allowed_mdd = max(0.0, mode_a_mdd - 0.70 * max(0.0, mode_a_mdd - s0_b_mdd)) + 0.01
    min_allowed_xirr = 0.80 * s0_b_xirr

    eligible: list[tuple[float, str]] = []
    for spec in SELL_ABLATION_ARMS:
        nm = str(spec["name"])
        grp_b = (arms[nm]["groups"].get("A_quality") or {}).get("mode_b") or {}
        if not grp_b:
            continue
        b_mdd = abs(float(grp_b.get("avg_mdd") or 0.0))
        b_xirr = float(grp_b.get("avg_xirr") or 0.0)
        if b_mdd <= max_allowed_mdd and b_xirr >= min_allowed_xirr:
            eligible.append((float(grp_b.get("avg_nav") or 0.0), nm))
    selected_arm = max(eligible, key=lambda x: x[0])[1] if eligible else "S0_base"

    out: dict[str, Any] = {
        "label": label,
        "generated_at": _now_ts(),
        "selection_criteria": {
            "mode_a_mdd": round(-mode_a_mdd, 4),
            "s0_b_mdd": round(-s0_b_mdd, 4),
            "max_allowed_abs_mdd": round(max_allowed_mdd, 4),
            "min_allowed_xirr": round(min_allowed_xirr, 4),
            "eligible_arms": [nm for _, nm in eligible],
        },
        "selected_arm": selected_arm,
        "arms": arms,
    }

    if holdout_universe and holdout_data_map:
        h_arms = _run_sell_arms(holdout_universe, holdout_data_map)
        h_s0_b = (h_arms["S0_base"]["groups"].get("A_quality") or {}).get("mode_b") or {}
        h_sel_a = (h_arms[selected_arm]["groups"].get("A_quality") or {}).get("mode_a") or {}
        h_sel_b = (h_arms[selected_arm]["groups"].get("A_quality") or {}).get("mode_b") or {}
        checks = {
            "nav_improves_over_s0": float(h_sel_b.get("avg_nav") or 0.0) > float(h_s0_b.get("avg_nav") or 0.0),
            "mdd_better_than_mode_a_by_5pp": abs(float(h_sel_b.get("avg_mdd") or 0.0)) < abs(float(h_sel_a.get("avg_mdd") or 0.0)) - 0.05,
            "win_tier1_no_regress": int(h_sel_b.get("win_tier1") or 0) >= int(h_s0_b.get("win_tier1") or 0),
            "win_tier2_no_regress": int(h_sel_b.get("win_tier2") or 0) >= int(h_s0_b.get("win_tier2") or 0),
        }
        verdict = "KEEP" if all(checks.values()) else "DISCARD"
        out["holdout"] = {
            "selected_arm": selected_arm,
            "verdict": verdict,
            "checks": checks,
            "arms": h_arms,
        }
    return out


def render_sell_ablation_report(
    ablation: dict[str, Any],
    *,
    primary_title: str = "美股 15 股（选优集）",
    holdout_title: str = "A+H 16 股（冻结盲验集）",
) -> str:
    sel = ablation["selected_arm"]
    crit = ablation["selection_criteria"]
    arms = ablation["arms"]
    lines = [
        f"# Stage 5-B Mode B 卖出阶梯白盒对照实验报告（`{ablation['label']}`）",
        "",
        f"- **生成时间**：`{ablation['generated_at']}`",
        f"- **选优集胜出臂**：**`{sel}`**（合规候选：`{', '.join(crit['eligible_arms']) or '无，回退 S0_base'}`）",
        f"- **选优约束（A组·Mode B）**：回撤 `|MDD| ≤ {crit['max_allowed_abs_mdd']:.1%}`（保留 `S0_base` 相对 Mode A 控回撤收益的 ≥70% + 1pp 容差）、`XIRR ≥ {crit['min_allowed_xirr']:+.1%}`（不低于 `S0_base` 的 80%），按均值终值净值最高选出。",
    ]
    if "holdout" in ablation:
        h = ablation["holdout"]
        lines.append(f"- **盲验裁决（`{holdout_title}`，参数冻结）**：**`{h['verdict']}`**（checks=`{json.dumps(h['checks'], ensure_ascii=False)}`）")
    lines.extend([
        "",
        "## 零、预注册实验臂定义",
        "",
        "| 实验臂 | 阶梯倍数 (`× S₀`) | `high` 确定性留底仓 | 假泡沫抑卖阈值 (`< × 3Y峰值NI`) |",
        "|---|---|---:|---:|",
    ])
    for spec in SELL_ABLATION_ARMS:
        lad_s = " / ".join(f"{x:.2f}×" for x in spec["ladder"])
        lines.append(f"| `{spec['name']}` | {lad_s} | {spec['core_pct']:.0f}% | {spec['trough_ni_ratio']:.0%} |")

    def _emit_group_table(section_title: str, arm_map: dict[str, Any], t1_lbl: str, t2_lbl: str) -> None:
        lines.extend([
            "",
            f"## {section_title}",
            "",
            f"| 分组 | 实验臂 | 赢{t1_lbl} | 赢{t2_lbl} | Mode A 净值/回撤 | Mode B 净值 | CAGR | 已投 XIRR | 最大回撤 | 期末仓位 |",
            "|---|---|---:|---:|---|---:|---:|---:|---:|---:|",
        ])
        for grp in ("A_quality", "B_cyclical", "C_value_trap"):
            for spec in SELL_ABLATION_ARMS:
                nm = str(spec["name"])
                ga = (arm_map[nm]["groups"].get(grp) or {}).get("mode_a") or {}
                gb = (arm_map[nm]["groups"].get(grp) or {}).get("mode_b") or {}
                if not gb:
                    continue
                tag = f"`{nm}` ⭐" if nm == sel else f"`{nm}`"
                lines.append(
                    f"| {GROUP_LABELS[grp]} | {tag} | "
                    f"{gb['win_tier1']}/{gb['n']} ({gb['win_tier1_rate']:.0%}) | "
                    f"{gb['win_tier2']}/{gb['n']} ({gb['win_tier2_rate']:.0%}) | "
                    f"{ga['avg_nav']:.2f} / {_fmt_pct_plain(ga['avg_mdd'])} | "
                    f"{gb['avg_nav']:.2f} | {_fmt_pct(gb['avg_cagr'])} | {_fmt_pct(gb['avg_xirr'])} | "
                    f"{_fmt_pct_plain(gb['avg_mdd'])} | {gb['avg_max_deployed_pct']:.1f}% |"
                )

    def _emit_stock_table(section_title: str, arm_map: dict[str, Any]) -> None:
        lines.extend([
            "",
            f"## {section_title}",
            "",
            f"| 分组 | 代码 | Mode A 净值 (回撤) | `S0_base` B (回撤/XIRR) | `{sel}` B (回撤/XIRR) | `S0` vs `{sel}` 卖次 |",
            "|---|---|---|---:|---:|---|",
        ])
        s0_map = {r["symbol"]: r for r in arm_map["S0_base"]["results"]}
        sel_map = {r["symbol"]: r for r in arm_map[sel]["results"]}
        for grp in ("A_quality", "B_cyclical", "C_value_trap"):
            for sym, r0 in s0_map.items():
                if r0["group"] != grp:
                    continue
                rs = sel_map[sym]
                ma = r0["mode_a"]
                b0 = r0["mode_b"]
                bs = rs["mode_b"]
                lines.append(
                    f"| {grp[0]} | `{sym}` | "
                    f"{ma['final_nav']:.2f} ({_fmt_pct_plain(ma['max_drawdown'])}) | "
                    f"{b0['final_nav']:.2f} ({_fmt_pct_plain(b0['max_drawdown'])} / {_fmt_pct(b0['deployed_xirr'])}) | "
                    f"{bs['final_nav']:.2f} ({_fmt_pct_plain(bs['max_drawdown'])} / {_fmt_pct(bs['deployed_xirr'])}) | "
                    f"{b0['sell_events']} → {bs['sell_events']} |"
                )

    _emit_group_table(f"一、{primary_title}分组对比", arms, "T1国债", "T2宽基")
    _emit_stock_table(f"二、{primary_title}逐票对照（`S0_base` vs `{sel}`）", arms)
    if "holdout" in ablation:
        h_arms = ablation["holdout"]["arms"]
        _emit_group_table(f"三、{holdout_title}分组对比", h_arms, "T1国债", "T2宽基")
        _emit_stock_table(f"四、{holdout_title}逐票对照（`S0_base` vs `{sel}`）", h_arms)
    return "\n".join(lines) + "\n"


def slice_cohort_window(
    daily_bars: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
    *,
    start_date: str,
    end_date: str,
    active_window_days: int = 366,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """Slice checkpoints to [start_date, end_date] and bars to <= end_date; return active-at-vintage flag."""
    sub_cps = [cp for cp in checkpoints if start_date <= str(cp.get("filed_date") or "")[:10] <= end_date]
    sub_bars = [b for b in daily_bars if str(b.get("date") or "")[:10] <= end_date]
    is_active = False
    if sub_cps:
        first_filed = date.fromisoformat(str(sub_cps[0]["filed_date"])[:10])
        cohort_d = date.fromisoformat(start_date[:10])
        is_active = (first_filed - cohort_d).days <= active_window_days
    return sub_bars, sub_cps, is_active


def simulate_single_stock_v2(
    stock_meta: dict[str, Any],
    daily_bars: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
    *,
    sell_ladder_mults: Optional[tuple[float, ...]] = None,
    v2_mode: str = "dcf",
    exec_cfg: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Run endogenous V2 FCF-first three-tier backtest (`dcf` or `combs_15x`; ignores static labels)."""
    if not daily_bars:
        raise ValueError(f"{stock_meta.get('symbol')}: empty daily_bars")
    cfg = dict(ACTIVE_V2_EXEC_CFG)
    if exec_cfg:
        cfg.update(exec_cfg)
    if sell_ladder_mults is None:
        raw_lad = cfg.get("sell_ladder_mults") or DEFAULT_SELL_LADDER
        sell_ladder_mults = tuple(float(x) for x in raw_lad)
    stride_days = max(0, int(cfg.get("buy_check_stride_days") or 0))
    window_td = max(0, int(cfg.get("window_trading_days") or 0))
    fair_cap = float(cfg.get("window_fair_cap_bullets", 1.0))
    mid_cap = float(cfg.get("window_mid_cap_bullets", 0.0))
    heavy_cap = float(cfg.get("window_heavy_cap_bullets", 2.0))
    deep_ratio = float(cfg.get("deep_heavy_ratio", 0.0))
    deep_cap = float(cfg.get("window_deep_cap_bullets", heavy_cap))
    deep_step_down = float(cfg.get("deep_min_step_down_ratio", 0.92))
    buy_cooldown = max(0, int(cfg.get("min_buy_cooldown_days") or 0))
    step_down_ratio = float(cfg.get("step_down_ratio", 1.0))
    stabilize_close = bool(cfg.get("stabilize_close", False))
    max_anchor_age = max(0, int(cfg.get("max_anchor_age_days") or 0))
    allow_post_trim = bool(cfg.get("allow_post_trim_reentry", True))
    one_buy_per_window = bool(cfg.get("one_buy_per_window", False))
    iq_fortress_only = bool(cfg.get("intra_quarter_fortress_only", False))
    persist_min_years = max(0.0, float(cfg.get("persistent_fortress_min_years") or 0.0))
    persist_stride = max(0, int(cfg.get("persistent_fortress_stride_days") or 0))
    persist_mid_cap = max(0.0, float(cfg.get("persistent_fortress_mid_cap_bullets") or 0.0))
    sell_cooldown = max(0, int(cfg.get("sell_cooldown_days") or 0))
    buy_line_mult = float(cfg.get("buy_line_mult", 1.0))

    dates = [str(b["date"])[:10] for b in daily_bars]
    split_prefix = _build_split_prefix(daily_bars)
    by_idx, data_leaks = _map_filing_decision_dates(dates, checkpoints)
    if not by_idx:
        raise ValueError(f"{stock_meta.get('symbol')}: no filings mapped inside daily bar window")

    start_idx = min(by_idx.keys())
    end_idx = len(daily_bars) - 1
    d_start = date.fromisoformat(dates[start_idx])
    d_end = date.fromisoformat(dates[end_idx])
    span_years = max((d_end - d_start).days / 365.25, 1.0 / 365.25)

    def _new_state() -> dict[str, Any]:
        return {
            "cash": 1.0,
            "stock_val": 0.0,
            "adj_units": 0.0,
            "cost_basis_val": 0.0,
            "bullets_used": 0.0,
            "ladder_step_done": 0,
            "sell_anchor_s0": None,
            "window_used": 0.0,
            "window_buy_count": 0,
            "window_start_idx": start_idx,
            "last_buy_bar_idx": None,
            "last_buy_unadj": None,
            "last_sell_bar_idx": None,
            "navs": [],
            "buy_events": 0,
            "delayed_buy_events": 0,
            "sell_events": 0,
            "fair_buys": 0,
            "heavy_buys": 0,
            "max_deployed_pct": 0.0,
            "max_equity_weight_pct": 0.0,
            "first_buy_date": None,
            "first_full_date": None,
            "filings_to_full": None,
            "filings_since_cycle": 0,
            "cashflows": [],
            "trades": [],
            "total_sell_cycles": 0,
        }

    st_a = _new_state()
    st_b = _new_state()
    tier1_nav = 1.0
    tbill_nav = 1.0
    filings_per_year = max(1, int(stock_meta.get("filings_per_year") or 4))
    bullet_scale = 4.0 / filings_per_year
    unit_bullet = 1.0 if window_td > 0 else bullet_scale
    t2_0 = float(daily_bars[start_idx].get("tier2_tr") or daily_bars[start_idx].get("sp500tr") or 1.0)
    adj0 = float(daily_bars[start_idx]["adj_close"])
    fx0 = float(daily_bars[start_idx].get("fx_to_base") or 1.0)
    tier1_navs: list[float] = []
    tbill_navs: list[float] = []
    tier2_navs: list[float] = []
    bh_navs: list[float] = []

    gate0_pass_filings = 0
    gate0_red_filings = 0
    fortress_filings = 0
    watch_filings = 0
    moat_broken_exits = 0
    red_flag_counts: dict[str, int] = {}
    last_eval: dict[str, Any] = {}
    cur_anchor: Optional[dict[str, Any]] = None
    fortress_streak = 0
    persist_req = max(1, int(round(filings_per_year * persist_min_years))) if persist_min_years > 0.0 else 0
    active_core_frac = 0.0
    n_steps = len(sell_ladder_mults)
    prev_date = d_start
    prev_unadj = float(daily_bars[start_idx]["unadj_close"])
    prev_adj = adj0
    prev_fx = fx0
    prev_rf = float(daily_bars[start_idx].get("rf_10y") or 0.0)
    raw_cash_rf0 = daily_bars[start_idx].get("cash_rf")
    prev_cash_rf = float(raw_cash_rf0 if raw_cash_rf0 is not None else prev_rf)

    for i in range(start_idx, end_idx + 1):
        bar = daily_bars[i]
        cur_date_str = dates[i]
        cur_date = date.fromisoformat(cur_date_str)
        unadj = float(bar["unadj_close"])
        adj = float(bar["adj_close"])
        fx_today = float(bar.get("fx_to_base") or 1.0)
        split_ratio = float(bar.get("split_ratio") or 1.0)
        rf_today = float(bar.get("rf_10y") or prev_rf)
        raw_cash_rf = bar.get("cash_rf")
        cash_rf_today = float(raw_cash_rf if raw_cash_rf is not None else rf_today)
        t2_today = float(bar.get("tier2_tr") or bar.get("sp500tr") or t2_0)

        is_split_day = False
        if i > start_idx:
            cal_days = max(0, (cur_date - prev_date).days)
            rf_mult = (1.0 + max(0.0, prev_rf)) ** (cal_days / 365.25)
            cash_rf_mult = (1.0 + max(0.0, prev_cash_rf)) ** (cal_days / 365.25)
            local_stk_mult = (adj / prev_adj) if (prev_adj > 0 and adj > 0) else 1.0
            fx_mult = (fx_today / prev_fx) if (prev_fx > 0 and fx_today > 0) else 1.0
            stk_mult = local_stk_mult * fx_mult
            tier1_nav *= rf_mult
            tbill_nav *= cash_rf_mult
            is_split_day = split_ratio > 0 and abs(split_ratio - 1.0) > 1e-6
            if is_split_day and cur_anchor is not None:
                for ak in ("heavy_line", "fair_line", "sell_line"):
                    if cur_anchor.get(ak) is not None:
                        cur_anchor[ak] = float(cur_anchor[ak]) / split_ratio
            for st in (st_a, st_b):
                st["cash"] *= cash_rf_mult
                st["stock_val"] *= stk_mult
                if is_split_day:
                    if st["sell_anchor_s0"] is not None:
                        st["sell_anchor_s0"] /= split_ratio
                    if st["last_buy_unadj"] is not None:
                        st["last_buy_unadj"] /= split_ratio

        bought_b_today = False
        is_filing_day = i in by_idx
        if is_filing_day:
            cp = by_idx[i]
            filed_str = str(cp["filed_date"])[:10]
            split_since_filed = _split_mult_between(dates, split_prefix, filed_str, i)
            cp_eval, _ = _scale_checkpoint_for_splits(cp, split_since_filed)
            ev = v2_fcf_valuation.evaluate_v2_checkpoint(cp_eval, rf_10y=rf_today, mode=v2_mode)
            last_eval = ev
            if ev["qualified"]:
                gate0_pass_filings += 1
            else:
                gate0_red_filings += 1
                for flg in ev["red_flags"]:
                    red_flag_counts[flg] = red_flag_counts.get(flg, 0) + 1
            if ev["quality_tier"] == "FORTRESS":
                fortress_filings += 1
            if ev["moat_status"] == "WATCH":
                watch_filings += 1

            if ev["moat_status"] == "BROKEN":
                fortress_streak = 0
                active_core_frac = 0.0
                cur_anchor = None
                st_a["sell_anchor_s0"] = None
                st_b["sell_anchor_s0"] = None
                did_exit = False
                for st in (st_a, st_b):
                    st["window_used"] = 0.0
                    st["window_buy_count"] = 0
                    st["window_start_idx"] = i
                    st["last_buy_bar_idx"] = None
                    st["last_buy_unadj"] = None
                    st["last_sell_bar_idx"] = None
                    if st["stock_val"] > 1e-12:
                        proceeds = st["stock_val"]
                        st["cash"] += proceeds
                        st["stock_val"] = 0.0
                        st["adj_units"] = 0.0
                        st["cost_basis_val"] = 0.0
                        st["bullets_used"] = 0.0
                        st["ladder_step_done"] = 0
                        st["filings_since_cycle"] = 0
                        st["sell_events"] += 1
                        st["total_sell_cycles"] += 1
                        st["cashflows"].append((cur_date, proceeds))
                        st["trades"].append({
                            "date": cur_date_str, "side": "SELL_MOAT_BROKEN", "price": round(unadj, 2),
                            "steps": n_steps, "amt": round(proceeds, 4),
                        })
                        did_exit = True
                if did_exit:
                    moat_broken_exits += 1
            else:
                if ev["qualified"] and ev["moat_status"] == "INTACT" and ev["quality_tier"] == "FORTRESS":
                    fortress_streak += 1
                else:
                    fortress_streak = 0
                active_core_frac = 0.50 if ev["quality_tier"] == "FORTRESS" else 0.0
                sell_line = ev.get("sell_line")
                heavy_line = ev.get("heavy_buy_line")
                fair_line = ev.get("fair_buy_line")
                st_a["sell_anchor_s0"] = float(sell_line) if sell_line is not None else None
                st_b["sell_anchor_s0"] = float(sell_line) if sell_line is not None else None
                cur_anchor = {
                    "qualified": bool(ev["qualified"]),
                    "moat_status": str(ev["moat_status"]),
                    "quality_tier": str(ev["quality_tier"]),
                    "heavy_line": float(heavy_line) * buy_line_mult if heavy_line is not None else None,
                    "fair_line": float(fair_line) * buy_line_mult if fair_line is not None else None,
                    "sell_line": float(sell_line) if sell_line is not None else None,
                    "anchor_bar_idx": i,
                }
                for st in (st_a, st_b):
                    if st["bullets_used"] < TOTAL_BULLETS - 1e-9:
                        st["filings_since_cycle"] += 1
                    if window_td == 0:
                        st["window_used"] = 0.0
                        st["window_buy_count"] = 0
                        st["window_start_idx"] = i

        # Buy execution: either on filing T+1 OR on intra-quarter check days while anchor stays valid
        is_persistent_fortress = (
            stride_days > 0
            and persist_req > 0
            and fortress_streak >= persist_req
        )
        eff_stride = persist_stride if (is_persistent_fortress and persist_stride > 0) else stride_days
        eff_mid_cap = persist_mid_cap if (is_persistent_fortress and persist_mid_cap > 0.0) else mid_cap
        check_buy_today = False
        if cur_anchor is not None and cur_anchor["qualified"] and cur_anchor["moat_status"] == "INTACT":
            if cur_anchor["heavy_line"] is not None and cur_anchor["fair_line"] is not None:
                if is_filing_day:
                    check_buy_today = True
                elif eff_stride > 0 and ((not iq_fortress_only) or cur_anchor["quality_tier"] == "FORTRESS"):
                    age = i - int(cur_anchor["anchor_bar_idx"])
                    if age > 0 and (age % eff_stride == 0) and (max_anchor_age == 0 or age <= max_anchor_age):
                        check_buy_today = True

        if check_buy_today and cur_anchor is not None:
            heavy_f = float(cur_anchor["heavy_line"])
            fair_f = float(cur_anchor["fair_line"])
            prev_unadj_adj_basis = (prev_unadj / split_ratio) if is_split_day else prev_unadj
            stabilized_ok = (not stabilize_close) or is_filing_day or (unadj >= prev_unadj_adj_basis)

            for is_b, st in ((False, st_a), (True, st_b)):
                if window_td > 0 and (i - int(st["window_start_idx"])) >= window_td:
                    st["window_used"] = 0.0
                    st["window_buy_count"] = 0
                    st["window_start_idx"] = i
                if st["bullets_used"] >= TOTAL_BULLETS - 1e-9 or st["cash"] <= 1e-12:
                    continue
                if one_buy_per_window and st["window_buy_count"] >= 1:
                    continue
                if not stabilized_ok:
                    continue
                if is_b and (not allow_post_trim) and st["ladder_step_done"] > 0:
                    continue

                zone_tag = "HOLD"
                zone_cap = 0.0
                if (
                    deep_ratio > 0.0
                    and unadj <= deep_ratio * heavy_f
                    and (st["window_used"] <= 1e-9 or st["last_buy_unadj"] is None or unadj <= float(st["last_buy_unadj"]) * deep_step_down)
                ):
                    zone_tag = "HEAVY"
                    zone_cap = deep_cap * unit_bullet
                elif unadj <= heavy_f:
                    zone_tag = "HEAVY"
                    zone_cap = heavy_cap * unit_bullet
                elif eff_mid_cap > 0.0 and unadj <= 0.5 * (fair_f + heavy_f):
                    zone_tag = "FAIR"
                    zone_cap = eff_mid_cap * unit_bullet
                elif unadj <= fair_f:
                    zone_tag = "FAIR"
                    zone_cap = fair_cap * unit_bullet

                if zone_cap <= 0.0:
                    continue
                if (not is_filing_day) and buy_cooldown > 0 and st["window_used"] > 1e-9:
                    if st["last_buy_bar_idx"] is not None and (i - int(st["last_buy_bar_idx"])) < buy_cooldown:
                        continue
                if (
                    (not is_filing_day)
                    and step_down_ratio < 1.0
                    and zone_tag != "HEAVY"
                    and st["bullets_used"] >= 2.0 - 1e-9
                    and st["last_buy_unadj"] is not None
                    and unadj > float(st["last_buy_unadj"]) * step_down_ratio
                ):
                    continue

                add_req = zone_cap - st["window_used"]
                if add_req <= 1e-9:
                    continue
                rem = TOTAL_BULLETS - st["bullets_used"]
                use_b = min(add_req, rem)
                buy_amt = st["cash"] * (use_b / rem)
                st["cash"] -= buy_amt
                st["bullets_used"] += use_b
                st["window_used"] += use_b
                st["window_buy_count"] += 1
                st["last_buy_bar_idx"] = i
                st["last_buy_unadj"] = unadj
                if st["bullets_used"] >= TOTAL_BULLETS - 1e-9 or st["cash"] < 1e-12:
                    buy_amt += st["cash"]
                    st["cash"] = 0.0
                    st["bullets_used"] = float(TOTAL_BULLETS)
                st["stock_val"] += buy_amt
                if adj > 0:
                    st["adj_units"] += buy_amt / adj
                st["cost_basis_val"] += buy_amt
                st["buy_events"] += 1
                if not is_filing_day:
                    st["delayed_buy_events"] += 1
                if zone_tag == "HEAVY":
                    st["heavy_buys"] += 1
                else:
                    st["fair_buys"] += 1
                if st["first_buy_date"] is None:
                    st["first_buy_date"] = cur_date_str
                if st["bullets_used"] >= TOTAL_BULLETS - 1e-9 and st["first_full_date"] is None:
                    st["first_full_date"] = cur_date_str
                    st["filings_to_full"] = st["filings_since_cycle"]
                st["cashflows"].append((cur_date, -buy_amt))
                st["trades"].append({
                    "date": cur_date_str, "side": f"BUY_{zone_tag}", "price": round(unadj, 2),
                    "bullets": round(use_b, 4), "amt": round(buy_amt, 4),
                })
                if is_b:
                    bought_b_today = True
                    st["ladder_step_done"] = 0

        # Mode B euphoria trim ladder (FORTRESS retains 50% core floor; STANDARD exits to 0%)
        sell_cd_ok = (
            sell_cooldown == 0
            or st_b["last_sell_bar_idx"] is None
            or (i - int(st_b["last_sell_bar_idx"])) >= sell_cooldown
        )
        if not bought_b_today and sell_cd_ok and st_b["stock_val"] > 1e-12 and st_b["sell_anchor_s0"] is not None:
            s0 = float(st_b["sell_anchor_s0"])
            avg_cost_adj = (st_b["cost_basis_val"] / st_b["adj_units"]) if st_b["adj_units"] > 1e-12 else 0.0
            if s0 > 0 and adj >= avg_cost_adj:
                hit_level = sum(1 for mult in sell_ladder_mults if unadj >= s0 * mult)
                if hit_level > st_b["ladder_step_done"]:
                    c = active_core_frac
                    steps_to_sell = hit_level - st_b["ladder_step_done"]
                    r_prev = 1.0 - (1.0 - c) * (st_b["ladder_step_done"] / n_steps)
                    r_next = 1.0 - (1.0 - c) * (hit_level / n_steps)
                    sell_frac = min(1.0, max(0.0, (r_prev - r_next) / r_prev)) if r_prev > 1e-12 else 0.0
                    proceeds = st_b["stock_val"] * sell_frac
                    st_b["stock_val"] -= proceeds
                    st_b["cash"] += proceeds
                    st_b["adj_units"] = max(0.0, st_b["adj_units"] * (1.0 - sell_frac))
                    st_b["cost_basis_val"] = max(0.0, st_b["cost_basis_val"] * (1.0 - sell_frac))
                    st_b["bullets_used"] = max(0.0, st_b["bullets_used"] * (1.0 - sell_frac))
                    st_b["ladder_step_done"] = hit_level
                    st_b["last_sell_bar_idx"] = i
                    st_b["sell_events"] += steps_to_sell
                    st_b["cashflows"].append((cur_date, proceeds))
                    st_b["trades"].append({
                        "date": cur_date_str, "side": f"SELL_L{hit_level}", "price": round(unadj, 2),
                        "steps": steps_to_sell, "amt": round(proceeds, 4),
                    })
                    if st_b["ladder_step_done"] >= n_steps or st_b["stock_val"] <= 1e-12:
                        if c <= 1e-9 or st_b["stock_val"] <= 1e-12:
                            st_b["cash"] += st_b["stock_val"]
                            st_b["stock_val"] = 0.0
                            st_b["adj_units"] = 0.0
                            st_b["cost_basis_val"] = 0.0
                            st_b["bullets_used"] = 0.0
                            st_b["ladder_step_done"] = 0
                            st_b["filings_since_cycle"] = 0
                        else:
                            st_b["ladder_step_done"] = n_steps
                        st_b["total_sell_cycles"] += 1

        for st in (st_a, st_b):
            nav = st["cash"] + st["stock_val"]
            st["navs"].append(nav)
            dep_pct = (st["bullets_used"] / TOTAL_BULLETS) * 100.0
            if dep_pct > st["max_deployed_pct"]:
                st["max_deployed_pct"] = dep_pct
            eq_wt = (st["stock_val"] / nav) * 100.0 if nav > 0 else 0.0
            if eq_wt > st["max_equity_weight_pct"]:
                st["max_equity_weight_pct"] = eq_wt
        tier1_navs.append(tier1_nav)
        tbill_navs.append(tbill_nav)
        tier2_navs.append(t2_today / t2_0 if t2_0 > 0 else 1.0)
        bh_navs.append((adj / adj0) * (fx_today / fx0) if (adj0 > 0 and fx0 > 0) else 1.0)

        prev_date = cur_date
        prev_unadj = unadj
        prev_adj = adj
        prev_fx = fx_today
        prev_rf = rf_today
        prev_cash_rf = cash_rf_today

    tier1_final = tier1_navs[-1]
    tbill_final = tbill_navs[-1]
    tier2_final = tier2_navs[-1]
    bh_final = bh_navs[-1]

    def _finalize_v2(st: dict[str, Any]) -> dict[str, Any]:
        final_nav = st["navs"][-1]
        cagr = _cagr(final_nav, span_years)
        cfs = list(st["cashflows"])
        if st["stock_val"] > 1e-12:
            cfs.append((d_end, st["stock_val"]))
        xirr = compute_xirr(cfs)
        if final_nav >= tier2_final:
            verdict = "优秀(赢基准T2)"
        elif final_nav >= tier1_final:
            verdict = "合格(赢国债T1)"
        else:
            verdict = "不及格(输国债T1)"
        return {
            "final_nav": round(final_nav, 4),
            "cagr": round(cagr, 4) if cagr is not None else None,
            "deployed_xirr": round(xirr, 4) if xirr is not None else None,
            "max_drawdown": round(_max_drawdown(st["navs"]), 4),
            "beat_tier1": final_nav >= tier1_final,
            "beat_tier2": final_nav >= tier2_final,
            "verdict": verdict,
            "max_deployed_pct": round(st["max_deployed_pct"], 2),
            "final_bullets_pct": round((st["bullets_used"] / TOTAL_BULLETS) * 100.0, 2),
            "max_equity_weight_pct": round(st["max_equity_weight_pct"], 2),
            "final_deployed_pct": round((st["stock_val"] / final_nav) * 100.0 if final_nav > 0 else 0.0, 2),
            "buy_events": st["buy_events"],
            "delayed_buy_events": st["delayed_buy_events"],
            "fair_buys": st["fair_buys"],
            "heavy_buys": st["heavy_buys"],
            "sell_events": st["sell_events"],
            "total_sell_cycles": st["total_sell_cycles"],
            "first_buy_date": st["first_buy_date"],
            "first_full_date": st["first_full_date"],
            "filings_to_full": st["filings_to_full"],
            "trades": st["trades"],
        }

    primary_red_flag = max(red_flag_counts.items(), key=lambda x: x[1])[0] if red_flag_counts else None
    return {
        "symbol": stock_meta["symbol"],
        "company": stock_meta["company"],
        "group": stock_meta["group"],
        "start_date": dates[start_idx],
        "end_date": dates[end_idx],
        "span_years": round(span_years, 2),
        "total_filings": len(by_idx),
        "gate0_pass_filings": gate0_pass_filings,
        "gate0_red_filings": gate0_red_filings,
        "fortress_filings": fortress_filings,
        "watch_filings": watch_filings,
        "moat_broken_exits": moat_broken_exits,
        "primary_red_flag": primary_red_flag,
        "red_flag_counts": red_flag_counts,
        "v_stay_last": last_eval.get("v_stay_ps"),
        "fair_last": last_eval.get("fair_buy_line"),
        "sell_last": last_eval.get("sell_line"),
        "data_leaks": data_leaks,
        "tier1_final_nav": round(tier1_final, 4),
        "tbill_final_nav": round(tbill_final, 4),
        "tier2_final_nav": round(tier2_final, 4),
        "stock_bh_final_nav": round(bh_final, 4),
        "mode_a": _finalize_v2(st_a),
        "mode_b": _finalize_v2(st_b),
    }


def run_v1_vs_v2_comparison(
    universe: list[dict[str, Any]],
    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    sell_ladder_mults: tuple[float, ...] = DEFAULT_SELL_LADDER,
    label: str = "v2_fcf_v1",
) -> dict[str, Any]:
    """Compare V1_S0 vs V1_S3 (core50) vs endogenous V2_FCF vs V2_Combs15x on identical PIT data."""
    arm_runners = (
        ("V1_S0", lambda row, bars, cps: simulate_single_stock(row, bars, cps, sell_ladder_mults=sell_ladder_mults, high_certainty_min_core_pct=0.0)),
        ("V1_S3", lambda row, bars, cps: simulate_single_stock(row, bars, cps, sell_ladder_mults=sell_ladder_mults, high_certainty_min_core_pct=50.0)),
        ("V2_FCF", lambda row, bars, cps: simulate_single_stock_v2(row, bars, cps, sell_ladder_mults=sell_ladder_mults, v2_mode="dcf")),
        ("V2_Combs15x", lambda row, bars, cps: simulate_single_stock_v2(row, bars, cps, sell_ladder_mults=sell_ladder_mults, v2_mode="combs_15x")),
    )
    arms: dict[str, Any] = {}
    for arm_name, fn in arm_runners:
        res_list = [fn(row, data_map[str(row["symbol"])][0], data_map[str(row["symbol"])][1]) for row in universe]
        arms[arm_name] = {
            "count": len(res_list),
            "total_data_leaks": sum(r["data_leaks"] for r in res_list),
            "groups": {
                g: {
                    "mode_a": _summarize_group([r for r in res_list if r["group"] == g], "mode_a"),
                    "mode_b": _summarize_group([r for r in res_list if r["group"] == g], "mode_b"),
                }
                for g in ("A_quality", "B_cyclical", "C_value_trap")
            },
            "results": res_list,
        }
    return {"label": label, "generated_at": _now_ts(), "arms": arms}


def render_v1_vs_v2_report(
    comp: dict[str, Any],
    *,
    tier1_label: str = "10年期国债",
    tier2_label: str = "宽基TR",
    cash_label: str = "3个月短期国债",
) -> str:
    arms = comp["arms"]
    arm_names = [k for k in ("V1_S0", "V1_S3", "V2_FCF", "V2_Combs15x") if k in arms]
    total_leaks = max(arms[k]["total_data_leaks"] for k in arm_names)
    lines = [
        f"# V1 vs V2（自由现金流三层递进 & 巴菲特-库姆斯三尺）对照回溯报告（`{comp['label']}`）",
        "",
        f"- **生成时间**：`{comp['generated_at']}`",
        f"- **零前视审计**：四臂共用同一批 v{CHECKPOINT_SCHEMA_VERSION} 20年一手 PIT 快照与日线，总泄密数 = `{total_leaks}`。",
        f"- **三率分离**：现金停泊 = **{cash_label}**｜折现锚 & T1 = **{tier1_label}**｜T2 = **{tier2_label}**。",
        "- **实验臂**：",
        "  - `V1_S0`：现行 V1 盈利 DCF（读取静态标签，0% 底仓）",
        "  - `V1_S3`：V1 盈利 DCF + Stage 5-B `S3_core50`（读取静态 `high` 标签，留 50% 底仓）",
        "  - `V2_FCF`：**零静态标签**、纯内生 Gate 0 四道红灯排除（口径 A）+ Gate 1 护城河破位全清 + **每股 FCF** `V_stay / V_comp / V_mania`（内生 `FORTRESS` 留 50% 底仓）",
        "  - `V2_Combs15x`：**零终值假设**、内生 Gate 0/1 + 95% 五年不倒退 + ≥7% 每股 FCF 复合增速（含 `15×` 回购缩股）+ `12×/15×` 经营 FCF 硬封顶（`FORTRESS` 留 50% 底仓）",
        "",
        "## 一、分组统计对比（均值 / 中位数 / 去头名均值 / 实投胜率 / 最差单票回撤）",
        "",
        f"| 分组 | 模式 | 实验臂 | 赢T1 / 赢T2 | 实投胜T1/T2 | 均值净值 | 中位净值 | 去头名均值 | 头名占比 | 已投XIRR | 均回撤 / 最差回撤 | 均最高仓位 |",
        "|---|---|---|---|---|---:|---:|---:|---:|---:|---|---:|",
    ]
    for grp in ("A_quality", "B_cyclical", "C_value_trap"):
        for mode, m_lbl in (("mode_a", "A·长持/止损"), ("mode_b", "B·阶梯卖")):
            for nm in arm_names:
                s = (arms[nm]["groups"].get(grp) or {}).get(mode) or {}
                if not s:
                    continue
                act_s = f"{s['active_win_tier1']}/{s['active_win_tier2']} ({s['active_deployed_n']})"
                lines.append(
                    f"| {GROUP_LABELS[grp]} | {m_lbl} | `{nm}` | "
                    f"{s['win_tier1']}/{s['n']} / {s['win_tier2']}/{s['n']} | {act_s} | "
                    f"{s['avg_nav']:.2f} | {s['median_nav']:.2f} | {s['trimmed_top1_avg_nav']:.2f} | "
                    f"{s['top1_excess_share']:.0%} | {_fmt_pct(s['avg_xirr'])} | "
                    f"{_fmt_pct_plain(s['avg_mdd'])} / {_fmt_pct_plain(s['worst_stock_mdd'])} | "
                    f"{s['avg_max_deployed_pct']:.1f}% |"
                )

    lines.extend([
        "",
        "## 二、逐票结果与 V2 红灯/护城河止损归因",
        "",
        "| 分组 | 代码 | `V1_S0` A/B | `V1_S3` A/B | `V2_FCF` A/B | `V2_Combs15x` A/B | `V2_FCF` 绿/红 | 主红灯 (`FCF` / `Combs`) | 止损次 (`FCF`/`Combs`) | `V2_FCF` 末期锚 (`V_stay`/`fair`/`sell`) |",
        "|---|---|---:|---:|---:|---:|---|---|---|---:|",
    ])
    m0 = {r["symbol"]: r for r in arms["V1_S0"]["results"]}
    m3 = {r["symbol"]: r for r in arms["V1_S3"]["results"]}
    m2 = {r["symbol"]: r for r in arms["V2_FCF"]["results"]}
    mc = {r["symbol"]: r for r in arms["V2_Combs15x"]["results"]} if "V2_Combs15x" in arms else {}
    for grp in ("A_quality", "B_cyclical", "C_value_trap"):
        for sym, r2 in m2.items():
            if r2["group"] != grp:
                continue
            r0 = m0[sym]
            r3 = m3[sym]
            rc = mc.get(sym)
            anc = (
                f"{r2['v_stay_last']:.2f}/{r2['fair_last']:.2f}/{r2['sell_last']:.2f}"
                if (r2.get("v_stay_last") is not None and r2.get("fair_last") is not None and r2.get("sell_last") is not None)
                else "—"
            )
            c_ab = f"{rc['mode_a']['final_nav']:.2f}/{rc['mode_b']['final_nav']:.2f}" if rc else "—"
            rf_s = f"{r2.get('primary_red_flag') or '—'} / {(rc.get('primary_red_flag') if rc else None) or '—'}"
            ex_s = f"{r2['moat_broken_exits']} / {rc['moat_broken_exits'] if rc else 0}"
            lines.append(
                f"| {grp[0]} | `{sym}` | "
                f"{r0['mode_a']['final_nav']:.2f}/{r0['mode_b']['final_nav']:.2f} | "
                f"{r3['mode_a']['final_nav']:.2f}/{r3['mode_b']['final_nav']:.2f} | "
                f"{r2['mode_a']['final_nav']:.2f}/{r2['mode_b']['final_nav']:.2f} | "
                f"{c_ab} | "
                f"{r2['gate0_pass_filings']}/{r2['gate0_red_filings']} | "
                f"{rf_s} | {ex_s} | {anc} |"
            )
    return "\n".join(lines) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="US single-stock quarterly NAV backtest engine")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_fetch = sub.add_parser("fetch", help="Fetch SEC/Sina/Yahoo/US10Y caches into val_backtest/")
    p_fetch.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    p_fetch.add_argument("--work-root", default="")

    p_run = sub.add_parser("run", help="Run single-stock NAV backtest across all registry symbols")
    p_run.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    p_run.add_argument("--work-root", default="")
    p_run.add_argument("--label", default="us_phase1_v1")
    p_run.add_argument("--belief-gate", action="store_true", help="Enable experimental B2 sequential moat-belief buy gate")
    p_run.add_argument("--deliver", action="store_true")

    p_abl = sub.add_parser("ablate", help="Run controlled B0 vs B2 (moat-belief gate) ablation")
    p_abl.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    p_abl.add_argument("--work-root", default="")
    p_abl.add_argument("--label", default="us_stage3_bayes_v1")
    p_abl.add_argument("--include-volatile-exempt", action="store_true", help="Add 3rd arm B2_ex_vol exempting volatile tier")
    p_abl.add_argument("--deliver", action="store_true")

    p_sell = sub.add_parser("sell-ablate", help="Run 6-arm Mode B sell-ladder ablation (primary selection + blind holdout)")
    p_sell.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    p_sell.add_argument("--holdout-registry", default="")
    p_sell.add_argument("--work-root", default="")
    p_sell.add_argument("--label", default="stage5b_sell_ladder_v1")
    p_sell.add_argument("--deliver", action="store_true")

    p_v2 = sub.add_parser("compare-v2", help="Compare V1_S0 vs V1_S3 vs endogenous V2_FCF on cached v4 PIT data")
    p_v2.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    p_v2.add_argument("--work-root", default="")
    p_v2.add_argument("--label", default="v2_fcf_v1")
    p_v2.add_argument("--deliver", action="store_true")

    args = ap.parse_args(argv)
    work_root = resolve_work_root(args.work_root or None)

    if args.cmd == "fetch":
        rep = fetch_backtest_data(registry_path=Path(args.registry), work_root=work_root)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0

    reg = load_backtest_registry(Path(args.registry))
    ladder = tuple(float(x) for x in (reg.get("sell_ladder_mults") or DEFAULT_SELL_LADDER))
    root = _bt_root(work_root)

    if args.cmd == "compare-v2":
        data_map_v2: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}
        for row in reg["universe"]:
            sym = str(row["symbol"])
            bar_obj = json.loads((root / "daily_bars" / f"{sym}.json").read_text(encoding="utf-8"))
            raw_cps = json.loads((root / "checkpoints" / f"{sym}.json").read_text(encoding="utf-8"))
            cps = raw_cps["checkpoints"] if isinstance(raw_cps, dict) else raw_cps
            data_map_v2[sym] = (bar_obj["bars"], cps)
        comp = run_v1_vs_v2_comparison(reg["universe"], data_map_v2, sell_ladder_mults=ladder, label=args.label)
        out_json = root / f"compare_v2_{args.label}.json"
        out_md = root / f"report_compare_v2_{args.label}.md"
        out_json.write_text(json.dumps(comp, ensure_ascii=False, indent=2), encoding="utf-8")
        is_cn_hk = str(reg.get("market_scope") or "") == "cn_hk"
        out_md.write_text(
            render_v1_vs_v2_report(
                comp,
                tier1_label=str(reg.get("benchmark_tier1_label") or ("中国10Y国债" if is_cn_hk else "美国10Y国债")),
                tier2_label=str(reg.get("benchmark_tier2_label") or ("沪深300TR" if is_cn_hk else "标普500TR")),
                cash_label="中国3个月短期国债（CN3M）" if is_cn_hk else "美国3个月短期国债（US3M）",
            ),
            encoding="utf-8",
        )
        inbox = None
        if args.deliver:
            inbox = _deliver_inbox(
                out_md,
                title=f"V1 vs V2 自由现金流三层递进回溯对照 · {args.label}",
                source_key=f"rehearsal://val_backtest/{args.label}",
            )
        print(json.dumps({
            "label": args.label,
            "arms": {k: {"total_data_leaks": v["total_data_leaks"], "groups": v["groups"]} for k, v in comp["arms"].items()},
            "compare_json": str(out_json),
            "report_md": str(out_md),
            "inbox": inbox,
        }, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "sell-ablate":
        data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}
        for row in reg["universe"]:
            sym = str(row["symbol"])
            bar_obj = json.loads((root / "daily_bars" / f"{sym}.json").read_text(encoding="utf-8"))
            raw_cps = json.loads((root / "checkpoints" / f"{sym}.json").read_text(encoding="utf-8"))
            cps = raw_cps["checkpoints"] if isinstance(raw_cps, dict) else raw_cps
            data_map[sym] = (bar_obj["bars"], cps)
        h_uni = None
        h_dmap = None
        if args.holdout_registry:
            h_reg = load_backtest_registry(Path(args.holdout_registry))
            h_uni = h_reg["universe"]
            h_dmap = {}
            for row in h_uni:
                sym = str(row["symbol"])
                bar_obj = json.loads((root / "daily_bars" / f"{sym}.json").read_text(encoding="utf-8"))
                raw_cps = json.loads((root / "checkpoints" / f"{sym}.json").read_text(encoding="utf-8"))
                cps = raw_cps["checkpoints"] if isinstance(raw_cps, dict) else raw_cps
                h_dmap[sym] = (bar_obj["bars"], cps)
        s_abl = run_sell_ablation(
            reg["universe"],
            data_map,
            holdout_universe=h_uni,
            holdout_data_map=h_dmap,
            label=args.label,
        )
        out_json = root / f"sell_ablation_{args.label}.json"
        out_md = root / f"report_sell_ablation_{args.label}.md"
        out_json.write_text(json.dumps(s_abl, ensure_ascii=False, indent=2), encoding="utf-8")
        out_md.write_text(render_sell_ablation_report(s_abl), encoding="utf-8")
        inbox = None
        if args.deliver:
            inbox = _deliver_inbox(
                out_md,
                title=f"Stage 5-B 卖出阶梯对照实验 · {args.label}",
                source_key=f"rehearsal://val_backtest/{args.label}",
            )
        print(json.dumps({
            "label": args.label,
            "selected_arm": s_abl["selected_arm"],
            "selection_criteria": s_abl["selection_criteria"],
            "holdout_verdict": s_abl.get("holdout", {}).get("verdict"),
            "holdout_checks": s_abl.get("holdout", {}).get("checks"),
            "sell_ablation_json": str(out_json),
            "report_md": str(out_md),
            "inbox": inbox,
        }, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "ablate":
        data_map = {}
        for row in reg["universe"]:
            sym = str(row["symbol"])
            bar_obj = json.loads((root / "daily_bars" / f"{sym}.json").read_text(encoding="utf-8"))
            raw_cps = json.loads((root / "checkpoints" / f"{sym}.json").read_text(encoding="utf-8"))
            cps = raw_cps["checkpoints"] if isinstance(raw_cps, dict) else raw_cps
            data_map[sym] = (bar_obj["bars"], cps)
        abl = run_ablation(
            reg["universe"],
            data_map,
            sell_ladder_mults=ladder,
            label=args.label,
            include_volatile_exempt=bool(args.include_volatile_exempt),
        )
        out_json = root / f"ablation_{args.label}.json"
        out_md = root / f"report_ablation_{args.label}.md"
        out_json.write_text(json.dumps(abl, ensure_ascii=False, indent=2), encoding="utf-8")
        is_cn_hk = str(reg.get("market_scope") or "") == "cn_hk"
        out_md.write_text(
            render_ablation_report(
                abl,
                tier1_label=str(reg.get("benchmark_tier1_label") or ("中国10Y国债" if is_cn_hk else "美国10Y国债")),
                tier2_label=str(reg.get("benchmark_tier2_label") or ("沪深300TR" if is_cn_hk else "标普500TR")),
                cash_label="中国3个月短期国债（CN3M）" if is_cn_hk else "美国3个月短期国债（US3M）",
            ),
            encoding="utf-8",
        )
        inbox = None
        if args.deliver:
            arm_lbl = " vs ".join(abl["arms"].keys())
            inbox = _deliver_inbox(
                out_md,
                title=f"Stage 5-A 贝叶斯信念门对照实验 ({arm_lbl}) · {args.label}",
                source_key=f"rehearsal://val_backtest/{args.label}",
            )
        print(json.dumps({
            "label": args.label,
            "arms": {
                k: {
                    "total_data_leaks": v["total_data_leaks"],
                    "groups": v["groups"],
                }
                for k, v in abl["arms"].items()
            },
            "ablation_json": str(out_json),
            "report_md": str(out_md),
            "inbox": inbox,
        }, ensure_ascii=False, indent=2))
        return 0
    results: list[dict[str, Any]] = []
    audit_map: dict[str, Any] = {}
    diag_map: dict[str, dict[str, Any]] = {}
    for row in reg["universe"]:
        sym = str(row["symbol"])
        bar_obj = json.loads((root / "daily_bars" / f"{sym}.json").read_text(encoding="utf-8"))
        raw_cps = json.loads((root / "checkpoints" / f"{sym}.json").read_text(encoding="utf-8"))
        cps = raw_cps["checkpoints"] if isinstance(raw_cps, dict) else raw_cps
        audit_map[sym] = bar_obj.get("audit") or {}
        res = simulate_single_stock(
            row,
            bar_obj["bars"],
            cps,
            sell_ladder_mults=ladder,
            use_belief_gate=bool(args.belief_gate),
        )
        results.append(res)
        if float(res["mode_a"].get("max_deployed_pct") or 0.0) < 100.0 - 1e-6:
            diag_map[sym] = diagnose_missed_buys(row, bar_obj["bars"], cps)

    out_json = root / f"result_{args.label}.json"
    out_md = root / f"report_{args.label}.md"
    summary = {
        "label": args.label,
        "count": len(results),
        "total_data_leaks": sum(r["data_leaks"] for r in results),
        "groups": {
            g: {
                "mode_a": _summarize_group([r for r in results if r["group"] == g], "mode_a"),
                "mode_b": _summarize_group([r for r in results if r["group"] == g], "mode_b"),
            }
            for g in ("A_quality", "B_cyclical", "C_value_trap")
        },
        "missed_buy_diagnostics": diag_map,
        "results": results,
    }
    out_json.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    out_md.write_text(
        render_backtest_report(
            results,
            audit_map,
            label=args.label,
            tier1_label=str(reg.get("benchmark_tier1_label") or "美国 10 年期国债（US10Y）"),
            tier2_label=str(reg.get("benchmark_tier2_label") or "标普 500 全收益（^SP500TR）"),
            cash_label=(
                "中国 3 个月短期国债（CN3M）"
                if str(reg.get("market_scope") or "") == "cn_hk"
                else "美国 3 个月短期国债（US3M）"
            ),
            title_prefix=(
                "A+H 单票财报净值回溯报告（Phase 2"
                if str(reg.get("market_scope") or "") == "cn_hk"
                else "美股巴菲特单票财报净值回溯报告（Phase 1"
            ),
            use_belief_gate=bool(args.belief_gate),
            diag_map=diag_map,
        ),
        encoding="utf-8",
    )

    inbox = None
    if args.deliver:
        title_base = (
            "A+H 单票财报净值回溯"
            if str(reg.get("market_scope") or "") == "cn_hk"
            else "美股巴菲特单票财报净值回溯"
        )
        inbox = _deliver_inbox(
            out_md,
            title=f"{title_base} · {args.label}",
            source_key=f"rehearsal://val_backtest/{args.label}",
        )
    print(json.dumps({
        "label": args.label,
        "count": len(results),
        "total_data_leaks": summary["total_data_leaks"],
        "groups": summary["groups"],
        "result_json": str(out_json),
        "report_md": str(out_md),
        "inbox": inbox,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
