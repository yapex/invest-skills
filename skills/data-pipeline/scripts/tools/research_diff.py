"""Consensus & target-price revision calculator based on InvestDbStore research envelopes."""

from __future__ import annotations

import math
from typing import Any, Optional

from core.symbols import canonical_symbol
from storage.invest_db import InvestDbStore

FLAT_THRESHOLD_PCT = 1.0


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _classify_direction(pct_change: Optional[float], threshold: float = FLAT_THRESHOLD_PCT) -> str:
    if pct_change is None:
        return "不可比"
    if pct_change > threshold:
        return "上修"
    if pct_change < -threshold:
        return "下修"
    return "基本持平"


def _extract_metrics_from_research_env(env: dict[str, Any]) -> dict[str, float]:
    """Extract comparable numeric consensus / target_price metrics from a research envelope."""
    data = env.get("data")
    if not isinstance(data, dict):
        return {}

    metrics: dict[str, float] = {}

    # Top-level target price / rating fields
    for tp_key in ("target_price", "targetPrice", "mean_target_price", "avg_target_price"):
        val = _to_float(data.get(tp_key))
        if val is not None:
            metrics["target_price"] = val
            break

    rating = data.get("rating")
    if isinstance(rating, dict):
        for tp_key in ("target_price", "targetPrice", "mean_target_price", "avg_target_price"):
            val = _to_float(rating.get(tp_key))
            if val is not None:
                metrics.setdefault("target_price", val)
                break

    # Consensus list or dict
    consensus = data.get("consensus")
    if isinstance(consensus, list):
        for row in consensus:
            if not isinstance(row, dict):
                continue
            yr = row.get("year") or row.get("fiscal_year") or row.get("period")
            prefix = f"FY{yr}" if yr is not None and not str(yr).startswith("FY") else str(yr or "")
            for src_k, norm_k in (
                ("eps", "eps"),
                ("EPS", "eps"),
                ("net_profit", "net_profit"),
                ("netProfit", "net_profit"),
                ("revenue", "revenue"),
                ("Revenue", "revenue"),
                ("target_price", "target_price"),
            ):
                val = _to_float(row.get(src_k))
                if val is not None:
                    key = f"{norm_k}_{prefix}" if prefix and norm_k != "target_price" else norm_k
                    metrics[key] = val
    elif isinstance(consensus, dict):
        for k, v in consensus.items():
            val = _to_float(v)
            if val is not None:
                metrics[k] = val

    return metrics


def _sort_key(env: dict[str, Any]) -> tuple[str, str]:
    as_of = str(env.get("as_of") or "")
    archived = str(env.get("_archived_at") or "")
    return (as_of, archived)


def compute_research_diff(
    symbol: str,
    db_store: InvestDbStore,
    *,
    flat_threshold_pct: float = FLAT_THRESHOLD_PCT,
) -> dict[str, Any]:
    """Compare earliest vs latest archived research envelopes for a symbol and report revisions."""
    canon = canonical_symbol(symbol)
    envelopes = db_store.query_envelopes(symbol=canon, domain="research")
    envelopes.sort(key=_sort_key)

    if len(envelopes) < 2:
        return {
            "symbol": canon,
            "snapshot_count": len(envelopes),
            "comparable": False,
            "message": "历史一致预期快照不足 2 条，无法计算 Revision",
            "revisions": [],
        }

    base_env = envelopes[0]
    latest_env = envelopes[-1]
    base_metrics = _extract_metrics_from_research_env(base_env)
    latest_metrics = _extract_metrics_from_research_env(latest_env)

    revisions: list[dict[str, Any]] = []
    for key in sorted(set(base_metrics) & set(latest_metrics)):
        old_v = base_metrics[key]
        new_v = latest_metrics[key]
        abs_diff = round(new_v - old_v, 6)
        pct_diff = round(((new_v - old_v) / abs(old_v)) * 100.0, 2) if old_v != 0 else None
        direction = _classify_direction(pct_diff, threshold=flat_threshold_pct)
        revisions.append(
            {
                "metric": key,
                "from": old_v,
                "to": new_v,
                "diff": abs_diff,
                "pct_change": pct_diff,
                "direction": direction,
            }
        )

    # Overall summary direction prioritizing target_price, then first revision
    overall = "基本持平"
    if revisions:
        tp_rev = next((r for r in revisions if r["metric"] == "target_price"), None)
        if tp_rev is not None:
            overall = tp_rev["direction"]
        else:
            ups = sum(1 for r in revisions if r["direction"] == "上修")
            downs = sum(1 for r in revisions if r["direction"] == "下修")
            if ups > downs:
                overall = "上修"
            elif downs > ups:
                overall = "下修"

    return {
        "symbol": canon,
        "snapshot_count": len(envelopes),
        "comparable": True,
        "from_as_of": base_env.get("as_of") or base_env.get("_archived_at"),
        "to_as_of": latest_env.get("as_of") or latest_env.get("_archived_at"),
        "overall_direction": overall,
        "revisions": revisions,
    }
