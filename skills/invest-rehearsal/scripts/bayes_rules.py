#!/usr/bin/env python3
"""Minimalist white-box Bayesian rule for Stage 3 experiments (B2 only).

Strictly experimental (lives in invest-rehearsal; does NOT alter production skills/valuation/).
- B2: Sequential log-odds moat-integrity belief update & buy-side gate (update_moat_belief)
- Note: B1 (empirical-Bayes g1 shrinkage) was discarded after Stage 3 ablation.
"""
from __future__ import annotations

import math
import statistics
from typing import Any, Optional

# B2 sequential belief constants
BELIEF_PRIOR_P0 = 0.65
BELIEF_MIN_P = 0.05
BELIEF_MAX_P = 0.92
BELIEF_STOP_THRESHOLD = 0.40
BELIEF_CAUTIOUS_THRESHOLD = 0.65


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def update_moat_belief(
    prev_p: float,
    checkpoint: dict[str, Any],
    *,
    prev_shares: Optional[float] = None,
) -> tuple[float, list[str], str]:
    """B2: Sequential Bayes update of P_t(moat intact) using 4 point-in-time likelihood ratios."""
    p0 = _clamp(float(prev_p), BELIEF_MIN_P, BELIEF_MAX_P)
    log_odds = math.log(p0 / (1.0 - p0))
    fin = checkpoint.get("financials") or {}
    fy_hist = sorted(
        [
            r for r in (checkpoint.get("fy_history") or [])
            if isinstance(r, dict)
            and r.get("fy") is not None
            and isinstance(r.get("revenue"), (int, float))
            and isinstance(r.get("net_income"), (int, float))
        ],
        key=lambda x: int(x["fy"]),
    )

    ttm_rev = float(fin.get("ttm_revenue") or 0.0)
    ttm_ni = float(fin.get("ttm_net_income") or 0.0)
    ttm_div = max(0.0, float(fin.get("ttm_dividends") or 0.0))
    ttm_bb = max(0.0, float(fin.get("ttm_buybacks") or 0.0))
    cur_sh = float(fin.get("total_shares") or 0.0)

    lr = 1.0
    tags: list[str] = []

    # 1. Revenue trend
    recent_fy = fy_hist[-3:]
    two_yr_rev_neg = (
        len(fy_hist) >= 3
        and float(fy_hist[-2]["revenue"]) > 0
        and float(fy_hist[-3]["revenue"]) > 0
        and float(fy_hist[-1]["revenue"]) < float(fy_hist[-2]["revenue"])
        and float(fy_hist[-2]["revenue"]) < float(fy_hist[-3]["revenue"])
    )
    peak_3y_rev = max((float(r["revenue"]) for r in recent_fy), default=0.0)
    latest_fy_rev = float(fy_hist[-1]["revenue"]) if fy_hist else 0.0
    if two_yr_rev_neg or (peak_3y_rev > 0 and ttm_rev > 0 and ttm_rev < 0.90 * peak_3y_rev):
        lr *= 0.65
        tags.append("rev_weak")
    elif latest_fy_rev > 0 and ttm_rev >= 1.03 * latest_fy_rev:
        lr *= 1.18
        tags.append("rev_grow")

    # 2. Earnings integrity
    peak_3y_ni = max((float(r["net_income"]) for r in recent_fy), default=0.0)
    if ttm_ni <= 0:
        lr *= 0.55
        tags.append("ni_loss")
    elif peak_3y_ni > 0 and ttm_ni < 0.75 * peak_3y_ni:
        lr *= 0.72
        tags.append("ni_drop")
    elif peak_3y_ni > 0 and ttm_ni >= 0.95 * peak_3y_ni:
        lr *= 1.15
        tags.append("ni_strong")

    # 3. Net margin stability vs 3Y FY mean
    nms = [float(r["net_income"]) / float(r["revenue"]) for r in recent_fy if float(r["revenue"]) > 0]
    if nms and ttm_rev > 0:
        avg_nm = statistics.mean(nms)
        ttm_nm = ttm_ni / ttm_rev
        if ttm_nm <= avg_nm - 0.03:
            lr *= 0.78
            tags.append("nm_compress")
        elif ttm_nm >= avg_nm - 0.01:
            lr *= 1.10
            tags.append("nm_stable")

    # 4. Capital return & anti-dilution
    sh_yoy = (cur_sh / float(prev_shares) - 1.0) if (prev_shares and prev_shares > 0 and cur_sh > 0) else None
    ret_ratio = (ttm_div + ttm_bb) / ttm_ni if ttm_ni > 0 else 0.0
    if sh_yoy is not None and sh_yoy > 0.05:
        lr *= 0.75
        tags.append("dilution")
    elif ret_ratio >= 0.20 and (sh_yoy is None or sh_yoy <= 0.02):
        lr *= 1.08
        tags.append("cap_return")

    log_odds_new = log_odds + math.log(max(lr, 1e-6))
    p_new = _clamp(1.0 / (1.0 + math.exp(-log_odds_new)), BELIEF_MIN_P, BELIEF_MAX_P)
    if p_new < BELIEF_STOP_THRESHOLD:
        regime = "STOP_BUY"
    elif p_new < BELIEF_CAUTIOUS_THRESHOLD:
        regime = "CAUTIOUS"
    else:
        regime = "CONFIRMED"
    return p_new, tags, regime
