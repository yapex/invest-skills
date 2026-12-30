"""Build contract-compliant market_series (close & point-in-time pe_ttm with disclosure gate)."""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any, Optional

from builders._shared import load_bundle_io
from core.protocol import Envelope


def _is_finite(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def build_close_series(
    kline_env: Envelope | dict[str, Any],
    quote_currency: str,
    as_of: Optional[str] = None,
) -> dict[str, Any]:
    """Convert a kline Envelope (fq='none') into market_series.close (ascending dates <= as_of)."""
    env = kline_env.to_dict() if isinstance(kline_env, Envelope) else dict(kline_env)
    provider = str(env.get("provider") or "unknown")
    data = env.get("data") or {}
    bars = data.get("bars") if isinstance(data, dict) else []
    qccy = quote_currency.upper()

    dated: list[tuple[str, float]] = []
    for bar in bars or []:
        if not isinstance(bar, dict):
            continue
        d_str = str(bar.get("date") or "").strip()[:10]
        if len(d_str) != 10:
            continue
        if as_of and d_str > as_of:
            continue
        price = bar.get("last")
        if price is None:
            price = bar.get("close")
        if not _is_finite(price):
            continue
        dated.append((d_str, round(float(price), 4)))

    # Deduplicate and sort ascending
    values: dict[str, float] = {}
    for d_str, px in sorted(dated, key=lambda x: x[0]):
        values[d_str] = px

    return {
        "freq": "daily",
        "adjust": "none",
        "unit": f"{qccy}_ps",
        "currency": qccy,
        "source": {
            "tier": "L2",
            "provider": provider,
        },
        "values": values,
    }


def _extract_scaled_field_map(
    fields: dict[str, dict[str, Any]],
    field_name: str,
    currency: str,
) -> dict[str, float]:
    """Return {canonical_FY_period: value_in_basic_units} for non-null values."""
    bio = load_bundle_io()
    entry = fields.get(field_name)
    if not isinstance(entry, dict):
        return {}
    unit = entry.get("unit") or ""
    try:
        factor = bio.scale_factor(unit, currency)
    except ValueError:
        factor = 1.0
    out: dict[str, float] = {}
    for raw_p, cell in (entry.get("values") or {}).items():
        if not isinstance(cell, dict):
            continue
        val = cell.get("value")
        if not _is_finite(val):
            continue
        cp = bio.canonical_period(raw_p) or raw_p
        out[cp] = float(val) * factor
    return out


def _lookup_period_value(
    val_map: dict[str, float],
    year: int,
    order: int,
) -> Optional[float]:
    bio = load_bundle_io()
    for suf in bio.PERIOD_NAMES.get(order, ()):
        k = bio.period_key(year, suf)
        if k in val_map:
            return val_map[k]
    return None


def _compute_ttm_for_period(
    val_map: dict[str, float],
    period: str,
    disclosed_periods: set[str],
    all_disclosures: Optional[dict[str, str]] = None,
) -> Optional[float]:
    """Compute strict TTM for disclosed period P:
    - FY/Q4/H2: val(FY{y})
    - Q1/Q2/H1/Q3: val(FY{y-1}) + val(P) - val(P_prev_year)
    Missing prior-year cumulative base or prior FY returns None (never steals future or falls back).
    """
    bio = load_bundle_io()
    parsed = bio.parse_period(period)
    if parsed is None:
        return None
    year, order = parsed

    if order == 4:
        return _lookup_period_value(val_map, year, 4)

    cur_val = val_map.get(period)
    if cur_val is None:
        cur_val = _lookup_period_value(val_map, year, order)
    if cur_val is None:
        return None

    # Require prior FY and prior-year same-order cumulative period
    prev_fy_val = _lookup_period_value(val_map, year - 1, 4)
    prev_same_val = _lookup_period_value(val_map, year - 1, order)
    if prev_fy_val is None or prev_same_val is None:
        return None
    # Guard against using an undisclosed prior FY when disclosure dates exist for it
    prev_fy_aliases = [bio.period_key(year - 1, suf) for suf in bio.PERIOD_NAMES.get(4, ("FY", "Q4", "H2"))]
    if (
        all_disclosures is not None
        and any(k in all_disclosures for k in prev_fy_aliases)
        and not any(k in disclosed_periods for k in prev_fy_aliases)
    ):
        return None
    return prev_fy_val + cur_val - prev_same_val


def _pick_shares_for_date(
    shares_map: dict[str, float],
    disclosed_periods: list[str],
) -> Optional[float]:
    """Pick the latest available total_shares among disclosed periods (or earliest overall if missing)."""
    bio = load_bundle_io()
    if not shares_map:
        return None
    # Prefer latest period already disclosed on or before date d
    disclosed_with_shares = [
        p for p in disclosed_periods if p in shares_map
    ]
    if disclosed_with_shares:
        disclosed_with_shares.sort(key=lambda p: bio.parse_period(p) or (0, 0))
        return shares_map[disclosed_with_shares[-1]]
    # Fallback: earliest period in shares_map (avoids future look-ahead when only scalar shares exist)
    earliest_p = min(shares_map.keys(), key=lambda p: bio.parse_period(p) or (9999, 9))
    return shares_map[earliest_p]


def _resolve_split_ex_dates(
    close_vals: dict[str, float],
    split_events: Optional[list[dict[str, Any]]],
    *,
    as_of: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Locate actual ex-split trading date for each split event against unadjusted daily closes."""
    if not split_events:
        return []
    sorted_dates = sorted(d for d in close_vals if not (as_of and d > as_of))
    resolved: list[dict[str, Any]] = []
    for ev in split_events:
        if not isinstance(ev, dict):
            continue
        ratio = ev.get("ratio")
        eff_str = str(ev.get("effective_date") or "").strip()[:10]
        first_filed = str(ev.get("first_post_split_filed") or "").strip()[:10]
        if not _is_finite(ratio) or float(ratio) <= 0 or abs(float(ratio) - 1.0) <= 1e-6 or not eff_str:
            continue
        r_f = float(ratio)
        ex_date: Optional[str] = None
        if sorted_dates:
            try:
                eff_dt = date.fromisoformat(eff_str)
                win_start = (eff_dt - timedelta(days=30)).isoformat()
                win_end = (eff_dt + timedelta(days=30)).isoformat()
                win_dates = [d for d in sorted_dates if win_start <= d <= win_end]
                for i in range(1, len(win_dates)):
                    p_prev = close_vals.get(win_dates[i - 1])
                    p_curr = close_vals.get(win_dates[i])
                    if _is_finite(p_prev) and _is_finite(p_curr) and float(p_prev) > 0 and float(p_curr) > 0:
                        px_ratio = float(p_prev) / float(p_curr)
                        if 0.65 * r_f <= px_ratio <= 1.35 * r_f:
                            ex_date = win_dates[i]
                            break
                if ex_date is None and sorted_dates[-1] < eff_str and (not as_of or not first_filed or as_of >= first_filed):
                    ex_date = eff_str
            except ValueError:
                ex_date = eff_str
        else:
            ex_date = eff_str
        if ex_date:
            resolved.append({"ex_date": ex_date, "ratio": r_f})
    return resolved


def build_pe_ttm_series(
    close_series: dict[str, Any],
    fields: dict[str, dict[str, Any]],
    disclosures: dict[str, str],
    *,
    currency: str,
    quote_currency: str,
    fx_rate: Optional[float] = None,
    fx_date: Optional[str] = None,
    as_of: Optional[str] = None,
    split_events: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Build contract-compliant point-in-time market_series.pe_ttm with disclosure-date gating.

    - Strictly obeys data-bundle.md §4c: each date d only uses periods P with disclosures[P] <= d.
    - Dates earlier than min(disclosures.values()) are omitted so validate_bundle.py has 0 ERRORs.
    - Dates >= min(disclosures.values()) where TTM cannot be computed (e.g. missing prior-year base
      or non-positive earnings) are recorded as None.
    - Prefers method='contract' (close * total_shares / TTM_parent_np); falls back to
      method='price_over_ttm_eps' with explanatory note when total_shares is missing.
    - Applies fx_rate (quote_currency -> currency) when quote_currency != currency and documents
      fx_rate & fx_date in note.
    """
    bio = load_bundle_io()
    ccy = currency.upper()
    qccy = quote_currency.upper()
    cross_ccy = qccy != ccy

    norm_disc: dict[str, str] = {}
    for p, d_str in (disclosures or {}).items():
        if not isinstance(d_str, str) or len(d_str) < 10:
            continue
        iso = d_str[:10]
        if as_of and iso > as_of:
            continue
        cp = bio.canonical_period(p) or p
        if bio.parse_period(cp) is not None:
            norm_disc[cp] = iso

    close_vals = close_series.get("values") if isinstance(close_series, dict) else {}
    if not isinstance(close_vals, dict):
        close_vals = {}

    np_map = _extract_scaled_field_map(fields, "parent_net_profit", ccy)
    shares_map = _extract_scaled_field_map(fields, "total_shares", ccy)
    eps_map = _extract_scaled_field_map(fields, "basic_eps", ccy)
    if not eps_map:
        eps_map = _extract_scaled_field_map(fields, "diluted_eps", ccy)

    use_contract = bool(shares_map and np_map)
    method = "contract" if use_contract else "price_over_ttm_eps"

    note_parts: list[str] = []
    if not use_contract:
        note_parts.append(
            "缺 total_shares，回退采用 price_over_ttm_eps（收盘价 ÷ TTM EPS），"
            "与契约口径（close × 期末已发行股本 ÷ TTM 归母净利润）在股本变动期存在加权/期末差异"
        )
    if cross_ccy:
        if fx_rate is not None and _is_finite(fx_rate) and fx_rate > 0:
            note_parts.append(
                f"行情币种 {qccy} 折算报表币种 {ccy}：汇率 {qccy}/{ccy}={fx_rate:.4f}"
                f"（日期 {fx_date or as_of or 'N/A'}）"
            )
        else:
            note_parts.append(
                f"行情币种 {qccy} ≠ 报表币种 {ccy}，缺少有效折算汇率 fx_rate，无法计算跨币种 PE(TTM)"
            )

    is_unadjusted = str(close_series.get("adjust", "none") if isinstance(close_series, dict) else "none").lower() == "none"
    resolved_splits = _resolve_split_ex_dates(close_vals, split_events, as_of=as_of) if is_unadjusted else []

    pe_values: dict[str, Optional[float]] = {}
    if norm_disc and close_vals:
        first_disc_date = min(norm_disc.values())
        for d_str in sorted(close_vals.keys()):
            if as_of and d_str > as_of:
                continue
            # Never emit points earlier than the earliest disclosure date (contract §4c)
            if d_str < first_disc_date:
                continue
            px = close_vals[d_str]
            if not _is_finite(px) or px <= 0:
                pe_values[d_str] = None
                continue

            if cross_ccy:
                if fx_rate is None or not _is_finite(fx_rate) or fx_rate <= 0:
                    pe_values[d_str] = None
                    continue
                px_report_ccy = float(px) * float(fx_rate)
            else:
                px_report_ccy = float(px)

            unadj_factor = 1.0
            for sev in resolved_splits:
                if d_str < sev["ex_date"]:
                    unadj_factor *= sev["ratio"]

            disclosed = [p for p, dd in norm_disc.items() if dd <= d_str]
            if not disclosed:
                pe_values[d_str] = None
                continue
            disclosed_set = set(disclosed)
            latest_p = max(disclosed, key=lambda p: bio.parse_period(p) or (0, 0))

            if use_contract:
                ttm_np = _compute_ttm_for_period(np_map, latest_p, disclosed_set, all_disclosures=norm_disc)
                shares = _pick_shares_for_date(shares_map, disclosed)
                if ttm_np is None or ttm_np <= 0 or shares is None or shares <= 0:
                    pe_values[d_str] = None
                else:
                    eff_shares = shares / unadj_factor
                    pe_values[d_str] = round((px_report_ccy * eff_shares) / ttm_np, 4)
            else:
                ttm_eps = _compute_ttm_for_period(eps_map, latest_p, disclosed_set, all_disclosures=norm_disc)
                if ttm_eps is None or ttm_eps <= 0:
                    pe_values[d_str] = None
                else:
                    eff_eps = ttm_eps * unadj_factor
                    pe_values[d_str] = round(px_report_ccy / eff_eps, 4)

    result: dict[str, Any] = {
        "freq": close_series.get("freq", "daily") if isinstance(close_series, dict) else "daily",
        "unit": "ratio",
        "currency": qccy,
        "method": method,
        "source": {
            "tier": "L2",
            "provider": "data_pipeline.market_series",
        },
        "values": pe_values,
    }
    if note_parts:
        result["note"] = "；".join(note_parts)
    return result
