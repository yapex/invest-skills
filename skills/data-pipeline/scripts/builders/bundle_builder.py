"""Contract-compliant bundle.json producer with multi-skill requirement validation."""

from __future__ import annotations

import calendar
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any, Optional, Sequence

from builders._shared import (
    SKILLS_ROOT,
    load_bundle_io,
    load_standard_fields,
    load_validate_bundle,
)
from builders.companion import audit_disclosures_line_drift, build_manifest
from builders.field_mapper import infer_fiscal_year_end, infer_period_key, map_financials_envelope
from builders.filing_fetcher import ensure_filings
from builders.filings_fallback import build_fallback_patch, derive_ytd_from_single_quarter
from builders.market_series import build_close_series, build_pe_ttm_series
from builders.transcript_indexer import index_transcripts
from core.config import PipelineConfig, load_config
from core.engine import FallbackEngine
from core.protocol import Envelope
from core.symbols import bare_code, canonical_symbol, default_currency, market_code
from core.trace_log import get_logger
from providers.registry import build_engine, financials_chain
from providers.transcript import promote_raw_transcripts
from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore

TARGET_SKILLS_MAP: dict[str, list[str]] = {
    "teardown": ["earnings-teardown"],
    "earnings-teardown": ["earnings-teardown"],
    "risk-scan": ["risk-scan"],
    "3r": ["3r-framework"],
    "3r-framework": ["3r-framework"],
    "all": ["earnings-teardown", "risk-scan", "3r-framework"],
}


def _resolve_target_skills(target: str) -> list[str]:
    key = (target or "all").strip().lower()
    if key not in TARGET_SKILLS_MAP:
        raise ValueError(
            f"Unsupported target {target!r}; expected one of: teardown, risk-scan, 3r, all"
        )
    return list(TARGET_SKILLS_MAP[key])


def _requirements_path(skill_name: str, market: str) -> Optional[Path]:
    cand = SKILLS_ROOT / skill_name / "markets" / market / "requirements.md"
    if cand.is_file():
        return cand
    fallback = SKILLS_ROOT / skill_name / "data-requirements.md"
    return fallback if fallback.is_file() else None


def _fetch_events_envelope(
    engine: FallbackEngine,
    canon: str,
    mkt: str,
) -> Optional[Envelope]:
    """Fetch full L1 announcement events (CNINFO/HKEX/SEC EDGAR -> westock fallback)
    and best-effort merge CN westock risk_events when primary source is cninfo.
    """
    ev_env = _safe_fetch(engine, "events", canon, limit=150, days=540)
    if (
        mkt == "cn"
        and ev_env is not None
        and ev_env.provider == "cninfo"
        and isinstance(ev_env.data, dict)
        and not ev_env.data.get("risk_events")
        and "westock" in engine.providers
    ):
        ws_env = _safe_fetch(_engine_for(engine, "events", "westock"), "events", canon, limit=30)
        if ws_env is not None and isinstance(ws_env.data, dict) and ws_env.data.get("risk_events"):
            merged_data = dict(ev_env.data)
            merged_data["risk_events"] = list(ws_env.data["risk_events"])
            ev_env = Envelope(
                domain=ev_env.domain,
                symbol=ev_env.symbol,
                provider=ev_env.provider,
                data=merged_data,
                as_of=ev_env.as_of,
                ccy=ev_env.ccy,
                degraded_from=list(ev_env.degraded_from),
                notes=list(ev_env.notes) + ["已合并 westock 风险事件(risk_events)"],
            )
    return ev_env


def _safe_fetch(engine: FallbackEngine, domain: str, symbol: str, **params: Any) -> Optional[Envelope]:
    try:
        return engine.get(domain, symbol, **params)
    except Exception:
        return None


def _extract_fx_rate(
    engine: FallbackEngine,
    quote_currency: str,
    report_currency: str,
) -> tuple[Optional[float], Optional[str], Optional[Envelope]]:
    """Fetch FX rate converting 1 unit of quote_currency into report_currency."""
    q = quote_currency.upper()
    r = report_currency.upper()
    if q == r:
        return 1.0, None, None

    direct_sym = f"fx{q}{r}"
    env = _safe_fetch(engine, "fx", direct_sym)
    if env is not None and isinstance(env.data, dict):
        rate = env.data.get("rate") or env.data.get("price") or env.data.get("value")
        if isinstance(rate, (int, float)) and rate > 0:
            return float(rate), env.as_of, env

    inv_sym = f"fx{r}{q}"
    inv_env = _safe_fetch(engine, "fx", inv_sym)
    if inv_env is not None and isinstance(inv_env.data, dict):
        rate = inv_env.data.get("rate") or inv_env.data.get("price") or inv_env.data.get("value")
        if isinstance(rate, (int, float)) and rate > 0:
            return round(1.0 / float(rate), 6), inv_env.as_of, inv_env

    return None, None, None


def _inject_quote_scalars(
    fields: dict[str, dict[str, Any]],
    quote_env: Optional[Envelope],
    *,
    data_through: str,
    period_end: str,
    quote_currency: str,
) -> None:
    """Populate close, total_shares, market_cap scalars at data_through from quote envelope."""
    if quote_env is None or not isinstance(quote_env.data, dict):
        return
    qdata = quote_env.data
    provider = quote_env.provider or "quote"

    def _put_scalar(fname: str, unit: str, raw_val: Any, scale: float = 1.0) -> None:
        if raw_val is None or isinstance(raw_val, bool):
            return
        try:
            num = float(raw_val)
        except (TypeError, ValueError):
            return
        if num <= 0:
            return
        val = round(num * scale, 4) if unit != "shares" else round(num * scale, 2)
        entry = fields.setdefault(
            fname,
            {"unit": unit, "cumulative": False, "values": {}},
        )
        if data_through not in entry["values"] or entry["values"][data_through].get("value") is None:
            entry["values"][data_through] = {
                "value": val,
                "period_end": period_end,
                "source": {"tier": "L2", "provider": provider},
            }

    price = qdata.get("price") or qdata.get("last") or qdata.get("close")
    _put_scalar("close", f"{quote_currency}_ps", price)

    total_shares = qdata.get("total_shares") or qdata.get("TotalShares") or qdata.get("shares")
    _put_scalar("total_shares", "shares", total_shares)

    mcap = qdata.get("market_cap") or qdata.get("MarketCap")
    if isinstance(mcap, (int, float)) and mcap > 0:
        # Assume raw currency if > 1e7, else already in mn
        scale = 1e-6 if mcap > 1e7 else 1.0
        _put_scalar("market_cap", f"{quote_currency}_mn", mcap, scale=scale)


# Exact accounting identities used to fill fields no structured source publishes.
# (target, (minuend, subtrahend), formula, requires_non_negative)
_DERIVED_IDENTITIES: tuple[tuple[str, tuple[str, str], str, bool], ...] = (
    (
        "minority_interest_income",
        ("net_profit", "parent_net_profit"),
        "net_profit - parent_net_profit",
        False,
    ),
    (
        "income_tax",
        ("total_profit", "net_profit"),
        "total_profit - net_profit",
        False,
    ),
    (
        "minority_interest_equity",
        ("total_equity", "parent_equity"),
        "total_equity - parent_equity",
        True,
    ),
    (
        # HK statements often print the parent subtotal as a bare number line; recover it
        # from total equity minus the (labelled) non-controlling interest.
        "parent_equity",
        ("total_equity", "minority_interest_equity"),
        "total_equity - minority_interest_equity",
        True,
    ),
    (
        "gross_profit",
        ("operating_revenue", "operating_cost"),
        "operating_revenue - operating_cost",
        False,
    ),
    (
        "gross_profit",
        ("total_revenue", "operating_cost"),
        "total_revenue - operating_cost",
        False,
    ),
    (
        "total_liabilities",
        ("total_assets", "total_equity"),
        "total_assets - total_equity",
        True,
    ),
)


def _fill_share_count_proxy(fields: dict[str, dict[str, Any]]) -> Optional[str]:
    """Use weighted average shares when no balance-sheet/prospectus share count exists.

    US issuers with multiple share classes report `dei:EntityCommonStockSharesOutstanding`
    per class (no total), so `total_shares` can be genuinely absent even though the company
    publishes a weighted average count. The proxy is marked as derived and never overwrites
    a real value.
    """
    if (fields.get("total_shares") or {}).get("values"):
        return None
    weighted = (fields.get("weighted_avg_shares") or {}).get("values") or {}
    if not weighted:
        return None
    values: dict[str, Any] = {}
    for period, cell in weighted.items():
        raw = cell.get("value")
        if not isinstance(raw, (int, float)) or raw <= 0:
            continue
        src = dict(cell.get("source") or {})
        src["derived"] = "total_shares ≈ weighted_avg_shares"
        values[period] = {
            "value": float(raw),
            "period_end": cell.get("period_end"),
            "source": src,
            "note": "未披露期末股本，暂用加权平均股数代理（差异通常 <2%）",
        }
    if not values:
        return None
    fields["total_shares"] = {"unit": "shares", "cumulative": False, "values": values}
    return "total_shares ≈ weighted_avg_shares（无期末股本披露时的代理口径）"


def _derive_identity_fields(fields: dict[str, dict[str, Any]]) -> list[str]:
    """Fill missing periods from exact accounting identities, never overwriting a real value."""
    derived: list[str] = []
    for target, (left, right), formula, non_negative in _DERIVED_IDENTITIES:
        left_vals = ((fields.get(left) or {}).get("values")) or {}
        right_vals = ((fields.get(right) or {}).get("values")) or {}
        if not left_vals or not right_vals:
            continue
        existing = ((fields.get(target) or {}).get("values")) or {}
        unit = (fields.get(left) or {}).get("unit") or (fields.get(right) or {}).get("unit")
        cumulative = (fields.get(left) or {}).get("cumulative", False)
        made = False
        for period, lcell in left_vals.items():
            if existing.get(period, {}).get("value") is not None:
                continue
            rcell = right_vals.get(period) or {}
            lval, rval = lcell.get("value"), rcell.get("value")
            if not isinstance(lval, (int, float)) or not isinstance(rval, (int, float)):
                continue
            if lcell.get("period_end") != rcell.get("period_end"):
                continue
            value = round(float(lval) - float(rval), 4)
            if non_negative and value < 0:
                continue
            entry = fields.setdefault(
                target,
                {"unit": unit, "cumulative": cumulative, "values": {}},
            )
            src = dict(lcell.get("source") or {})
            src["derived"] = formula
            entry["values"][period] = {
                "value": value,
                "period_end": lcell.get("period_end"),
                "derived": True,
                "source": src,
            }
            existing = entry["values"]
            made = True
        if made:
            derived.append(f"{target} = {formula}")

    # Safe revenue recovery when a statement splits revenue into sub-lines (no single total label)
    # but reports both operating_cost and gross_profit (e.g. Meituan 2020 annual PDF).
    cost_vals = ((fields.get("operating_cost") or {}).get("values")) or {}
    gp_vals = ((fields.get("gross_profit") or {}).get("values")) or {}
    if cost_vals and gp_vals:
        unit = (fields.get("gross_profit") or {}).get("unit") or (fields.get("operating_cost") or {}).get("unit")
        for target in ("total_revenue", "operating_revenue"):
            existing = ((fields.get(target) or {}).get("values")) or {}
            made = False
            for period, gcell in gp_vals.items():
                if existing.get(period, {}).get("value") is not None:
                    continue
                ccell = cost_vals.get(period) or {}
                gp_v, c_v = gcell.get("value"), ccell.get("value")
                if not isinstance(gp_v, (int, float)) or not isinstance(c_v, (int, float)):
                    continue
                if isinstance(gp_v, bool) or isinstance(c_v, bool):
                    continue
                if gcell.get("period_end") != ccell.get("period_end"):
                    continue
                abs_cost = abs(float(c_v))
                rev_v = round(abs_cost + float(gp_v), 4)
                if abs_cost <= 0 or rev_v <= 0:
                    continue
                entry = fields.setdefault(
                    target,
                    {"unit": unit, "cumulative": True, "values": {}},
                )
                src = dict(gcell.get("source") or {})
                src["derived"] = "operating_cost + gross_profit"
                entry["values"][period] = {
                    "value": rev_v,
                    "period_end": gcell.get("period_end"),
                    "source": src,
                }
                existing = entry["values"]
                made = True
            if made:
                derived.append(f"{target} = operating_cost + gross_profit")

    return derived


def _derive_operating_profit(
    fields: dict[str, dict[str, Any]],
    market: str,
) -> Optional[str]:
    """Derive US `operating_profit` as `gross_profit - sga_expense [- rd_expense]` when OperatingIncomeLoss is omitted.

    Some US issuers (e.g. Nike) omit US-GAAP OperatingIncomeLoss from the income statement and
    report GrossProfit, SellingGeneralAndAdministrativeExpense (and optionally R&D) before
    non-operating interest/other items. Never overwrites a reported operating_profit period.
    """
    if (market or "").lower() != "us":
        return None
    sga_entry = fields.get("sga_expense") or {}
    sga_vals = sga_entry.get("values") or {}
    if not sga_vals:
        return None

    gp_vals = (fields.get("gross_profit") or {}).get("values") or {}
    rev_vals = (
        (fields.get("total_revenue") or {}).get("values")
        or (fields.get("operating_revenue") or {}).get("values")
        or {}
    )
    cost_vals = (fields.get("operating_cost") or {}).get("values") or {}
    rd_vals = (fields.get("rd_expense") or {}).get("values") or {}
    existing = ((fields.get("operating_profit") or {}).get("values")) or {}

    unit = (fields.get("gross_profit") or {}).get("unit") or sga_entry.get("unit")
    made = False
    for p, scell in sga_vals.items():
        if existing.get(p, {}).get("value") is not None:
            continue
        if not isinstance(scell, dict):
            continue
        sval = scell.get("value")
        pe = scell.get("period_end")
        if not isinstance(sval, (int, float)) or isinstance(sval, bool):
            continue

        gp_val: Optional[float] = None
        gp_src: Optional[dict[str, Any]] = None
        gp_expr = ""

        gcell = gp_vals.get(p) or {}
        if (
            isinstance(gcell.get("value"), (int, float))
            and not isinstance(gcell.get("value"), bool)
            and gcell.get("period_end") == pe
        ):
            gp_val = float(gcell["value"])
            gp_src = dict(gcell.get("source") or {})
            gp_expr = "gross_profit"
        else:
            rcell = rev_vals.get(p) or {}
            ccell = cost_vals.get(p) or {}
            if (
                isinstance(rcell.get("value"), (int, float))
                and not isinstance(rcell.get("value"), bool)
                and isinstance(ccell.get("value"), (int, float))
                and not isinstance(ccell.get("value"), bool)
                and rcell.get("period_end") == pe
                and ccell.get("period_end") == pe
            ):
                gp_val = float(rcell["value"]) - float(ccell["value"])
                gp_src = dict(rcell.get("source") or {})
                gp_expr = "(total_revenue - operating_cost)"

        if gp_val is None or gp_src is None:
            continue

        rcell_rd = rd_vals.get(p) or {}
        rval = rcell_rd.get("value")
        if (
            isinstance(rval, (int, float))
            and not isinstance(rval, bool)
            and rcell_rd.get("period_end") == pe
        ):
            op_val = round(gp_val - float(sval) - float(rval), 4)
            formula = f"{gp_expr} - sga_expense - rd_expense"
        else:
            op_val = round(gp_val - float(sval), 4)
            formula = f"{gp_expr} - sga_expense"

        entry = fields.setdefault(
            "operating_profit",
            {"unit": unit, "cumulative": True, "values": {}},
        )
        src = dict(gp_src)
        src["derived"] = formula
        cell: dict[str, Any] = {
            "value": op_val,
            "period_end": pe,
            "source": src,
            "note": "报表未单列 OperatingIncomeLoss，由毛利减营业费用推导营业利润（不含非经营性其他收支）",
        }
        if op_val == 0.0:
            cell["asserted_zero"] = True
        entry["values"][p] = cell
        existing = entry["values"]
        made = True

    return "operating_profit = gross_profit - sga_expense [- rd_expense]" if made else None


def _inject_share_capital_scalar(
    fields: dict[str, dict[str, Any]],
    market: str,
    report_ccy: str,
) -> None:
    """Derive A-share total_shares from share capital (par value CNY 1.00 per share)."""
    if market != "cn":
        return
    existing = (fields.get("total_shares") or {}).get("values") or {}
    if existing:
        return
    capital = (fields.get("share_capital") or {}).get("values") or {}
    if not capital:
        return
    values: dict[str, Any] = {}
    for period, cell in capital.items():
        raw = cell.get("value")
        if not isinstance(raw, (int, float)):
            continue
        if raw <= 0:
            continue
        values[period] = {
            "value": round(float(raw) * 1e6, 2),
            "period_end": cell.get("period_end"),
            "source": {
                "tier": "L2",
                "provider": (cell.get("source") or {}).get("provider", "derived"),
                "field": (cell.get("source") or {}).get("field", "share_capital"),
                "derived": "total_shares = share_capital / 1.00 CNY par",
            },
            "note": "A 股每股面值 1.00 元，股本(元)即股数；与 total_shares 同一口径",
        }
    if values:
        fields["total_shares"] = {
            "unit": "shares",
            "cumulative": False,
            "values": values,
        }


def _prune_after_period(
    fields: dict[str, dict[str, Any]],
    disclosures: dict[str, str],
    period_ends: dict[str, str],
    data_through: str,
) -> None:
    """Remove any periods strictly later than data_through."""
    bio = load_bundle_io()
    cutoff = bio.parse_period(data_through)
    if cutoff is None:
        return
    for entry in fields.values():
        for block in ("values", "single_quarter"):
            vals = entry.get(block)
            if not isinstance(vals, dict):
                continue
            for p in list(vals.keys()):
                pk = bio.parse_period(p)
                if pk is not None and pk > cutoff:
                    del vals[p]
    for dmap in (disclosures, period_ends):
        for p in list(dmap.keys()):
            pk = bio.parse_period(p)
            if pk is not None and pk > cutoff:
                del dmap[p]


def _pick_data_through(
    fields: dict[str, dict[str, Any]],
    period_ends: dict[str, str],
    explicit_period: Optional[str],
) -> str:
    bio = load_bundle_io()
    if explicit_period:
        cp = bio.canonical_period(explicit_period)
        if cp:
            return cp
        raise ValueError(f"Invalid period key: {explicit_period!r}")

    all_periods: list[str] = []
    for preferred in ("parent_net_profit", "operating_revenue", "total_revenue"):
        vals = (fields.get(preferred) or {}).get("values") or {}
        if vals:
            all_periods.extend(vals.keys())
    if not all_periods:
        all_periods.extend(period_ends.keys())
    if not all_periods:
        return f"FY{date.today().year - 1}"
    return max(all_periods, key=lambda p: bio.parse_period(p) or (0, 0))


def _default_period_end_for_meta(
    period: str,
    period_ends: dict[str, str],
    fiscal_year_end: Optional[str],
) -> str:
    if period in period_ends:
        return period_ends[period]
    bio = load_bundle_io()
    parts = bio.period_parts(period)
    if parts is None:
        return date.today().isoformat()
    year, suffix, _ = parts
    if fiscal_year_end:
        vb = load_validate_bundle()
        fye = vb._fiscal_year_end_of({"fiscal_year_end": fiscal_year_end})
        if fye is not None:
            return vb._fiscal_target(year, suffix, fye).isoformat()
    md = {
        "FY": "12-31",
        "Q4": "12-31",
        "H2": "12-31",
        "Q1": "03-31",
        "Q2": "06-30",
        "H1": "06-30",
        "Q3": "09-30",
    }.get(suffix, "12-31")
    return f"{year}-{md}"


# L1-original filings must REPLACE (not just back-fill) these fields per market.
_L1_OVERRIDE_FIELDS: dict[str, tuple[str, ...]] = {
    "hk": ("capital_expenditure",),
}


def _engine_for(engine: FallbackEngine, domain: str, provider_name: str) -> FallbackEngine:
    """Clone the engine with a single-provider chain so caching/retry/archive still apply."""
    chains = {k: list(v) for k, v in engine.domain_chains.items()}
    chains[domain] = [provider_name]
    return FallbackEngine(
        providers=engine.providers,
        domain_chains=chains,
        cache=engine.cache,
        archive=engine.archive,
        validator=engine.validator,
    )


def _financials_order(engine: FallbackEngine, canon: str) -> list[str]:
    """Market priority first, then whatever else the engine still has registered."""
    chain = list(engine.domain_chains.get("financials") or [])
    if not chain:
        return financials_chain(canon)
    preferred = [p for p in financials_chain(canon) if p in chain]
    return preferred + [p for p in chain if p not in preferred]


def _fetch_financials_envelopes(
    engine: FallbackEngine,
    canon: str,
    *,
    years: int,
) -> tuple[list[tuple[str, Envelope]], list[str]]:
    """Fetch financials from every capable provider concurrently, preserving market priority order.

    No single source is complete: westock has rich A/H line items but no TotalAssets for
    A-shares, hithink adds the annual totals/CapEx/income tax, and US statements must come
    from SEC XBRL (the westock US feed is in millions and misses the income detail).
    Merging them field-by-field is the only way to get a usable bundle.
    """
    ordered = _financials_order(engine, canon)
    failures: list[str] = []
    eligible: list[str] = []
    for pname in ordered:
        provider = engine.providers.get(pname)
        if provider is None:
            failures.append(f"{pname}: provider_not_registered")
            continue
        if not engine.supports(provider, "financials", canon, years=years):
            continue
        eligible.append(pname)

    envelopes: list[tuple[str, Envelope]] = []
    # US filings-first: SEC EDGAR XBRL is L1 authoritative; only fall back to westock
    # when sec_xbrl fails or returns empty tables (avoids spending ~3s on westock).
    mkt = market_code(canon).lower()
    if mkt == "us" and "sec_xbrl" in eligible:
        try:
            sec_env = _engine_for(engine, "financials", "sec_xbrl").get(
                "financials", canon, years=years
            )
            has_rows = isinstance(sec_env.data, dict) and any(
                isinstance(sec_env.data.get(tbl), list) and len(sec_env.data.get(tbl) or []) > 0
                for tbl in ("income", "balance", "cashflow")
            )
            if has_rows:
                return [("sec_xbrl", sec_env)], failures
            failures.append("sec_xbrl: empty_financials_data")
        except Exception as exc:
            failures.append(f"sec_xbrl: {type(exc).__name__}: {exc}")
        eligible = [p for p in eligible if p != "sec_xbrl"]

    if len(eligible) <= 1:
        for pname in eligible:
            try:
                env = _engine_for(engine, "financials", pname).get("financials", canon, years=years)
            except Exception as exc:
                failures.append(f"{pname}: {type(exc).__name__}: {exc}")
                continue
            envelopes.append((pname, env))
        return envelopes, failures

    with ThreadPoolExecutor(max_workers=len(eligible)) as pool:
        futs = {
            pname: pool.submit(
                _engine_for(engine, "financials", pname).get,
                "financials",
                canon,
                years=years,
            )
            for pname in eligible
        }
        for pname in eligible:
            try:
                env = futs[pname].result()
            except Exception as exc:
                failures.append(f"{pname}: {type(exc).__name__}: {exc}")
                continue
            envelopes.append((pname, env))
    return envelopes, failures


def _fetch_kline_incremental(
    engine: FallbackEngine,
    canon: str,
    limit: int,
) -> Optional[Envelope]:
    """Fetch unadjusted daily kline, incrementally stitching delta bars onto stale cache when possible."""
    cache = engine.cache
    if cache is not None:
        chain = engine.domain_chains.get("kline") or []
        cache_params: dict[str, Any] = {
            "fq": "none",
            "limit": limit,
            "provider": ",".join(chain),
        }
        cached = cache.load("kline", canon, **cache_params)
        if cached is not None:
            return Envelope.from_dict(cached)

        load_stale_fn = getattr(cache, "load_stale", None)
        stale = load_stale_fn("kline", canon, **cache_params) if callable(load_stale_fn) else None
        if isinstance(stale, dict):
            old_bars = (stale.get("data") or {}).get("bars") or []
            if (
                isinstance(old_bars, list)
                and len(old_bars) >= limit * 0.8
                and isinstance(old_bars[0], dict)
                and old_bars[0].get("date")
            ):
                last_date_str = str(old_bars[0]["date"])[:10]
                try:
                    today_fn = getattr(cache, "_today_fn", None)
                    today_d = date.fromisoformat(today_fn()) if callable(today_fn) else date.today()
                    last_d = date.fromisoformat(last_date_str)
                    age_days = (today_d - last_d).days
                except ValueError:
                    age_days = -1

                if 0 <= age_days <= 60:
                    delta_env = _safe_fetch(
                        engine,
                        "kline",
                        canon,
                        fq="none",
                        start=last_date_str,
                        end=today_d.isoformat(),
                    )
                    if delta_env is not None and isinstance(delta_env.data, dict):
                        new_bars = delta_env.data.get("bars") or []
                        by_date: dict[str, dict[str, Any]] = {}
                        for b in old_bars:
                            if isinstance(b, dict) and b.get("date"):
                                by_date[str(b["date"])[:10]] = b
                        for b in new_bars:
                            if isinstance(b, dict) and b.get("date"):
                                by_date[str(b["date"])[:10]] = b
                        merged_bars = [by_date[d] for d in sorted(by_date.keys(), reverse=True)]
                        if merged_bars:
                            prev_notes = [
                                n for n in (stale.get("notes") or [])
                                if not str(n).startswith("增量续拉(")
                            ]
                            inc_note = f"增量续拉({last_date_str}→{today_d.isoformat()})"
                            prev_notes.append(inc_note)
                            merged_env = Envelope(
                                domain="kline",
                                symbol=canon,
                                provider=delta_env.provider or str(stale.get("provider") or "kline"),
                                data={"bars": merged_bars},
                                as_of=str(merged_bars[0]["date"])[:10],
                                ccy=delta_env.ccy or stale.get("ccy") or default_currency(canon),
                                degraded_from=list(delta_env.degraded_from),
                                notes=prev_notes,
                            )
                            cache.save("kline", canon, merged_env.to_dict(), **cache_params)
                            return merged_env

    return _safe_fetch(engine, "kline", canon, fq="none", limit=limit)


def _map_and_merge_financials(
    envelopes: list[tuple[str, Envelope]],
    *,
    market: str,
    report_ccy: str,
    fiscal_year_end: Optional[str],
    fiscal_calendar: Optional[str],
    as_of: str,
) -> tuple[dict[str, dict[str, Any]], dict[str, str], dict[str, str], list[str]]:
    """Map each provider envelope to standard fields and merge with priority order preserved."""
    bio = load_bundle_io()
    fields: dict[str, dict[str, Any]] = {}
    disclosures: dict[str, str] = {}
    period_ends: dict[str, str] = {}
    used: list[str] = []

    for pname, env in envelopes:
        try:
            p_fields, p_disc, p_ends = map_financials_envelope(
                env,
                market=market,
                currency=report_ccy,
                fiscal_year_end=fiscal_year_end,
                fiscal_calendar=fiscal_calendar,
                as_of=as_of,
            )
        except Exception:
            continue
        if not p_fields:
            continue
        merged = bio.merge_bundles(
            {"schema_version": "1.0", "meta": {}, "fields": fields, "issues": []},
            {"schema_version": "1.0", "meta": {}, "fields": p_fields, "issues": []},
        )
        fields = merged["fields"]
        for key, val in p_disc.items():
            disclosures.setdefault(key, val)
        for key, val in p_ends.items():
            period_ends.setdefault(key, val)
        used.append(pname)

    return fields, disclosures, period_ends, used


def _register_real_gaps(
    bundle: dict[str, Any],
    std_fields: dict[str, dict[str, Any]],
    req_by_skill: dict[str, dict[str, Any]],
    intended_skills: list[str],
) -> None:
    """Scan real gaps against target requirement sheets and register structured issues.

    Uses exact `缺 <field>@<period>：<kind>` or `缺 <field>：<kind>` phrasing and avoids
    emitting stale issues for fields that are already satisfied.
    """
    vb = load_validate_bundle()
    existing_issues: list[str] = list(bundle.get("issues") or [])
    issue_set: set[str] = set(existing_issues)

    def _add_issue(msg: str) -> None:
        if msg not in issue_set:
            issue_set.add(msg)
            existing_issues.append(msg)

    # Collect gaps across all intended skills
    for skill_name in intended_skills:
        req = req_by_skill.get(skill_name)
        if not req:
            continue
        _errs, _warns, gaps = vb.validate(
            bundle,
            std_fields,
            req=req,
            req_skill=skill_name,
            target=intended_skills,
        )
        for field, period, kind in gaps:
            # For any_of(a|b) group gaps, use the first member name or group label
            if period:
                if not vb._registered(existing_issues, field, period):
                    _add_issue(f"缺 {field}@{period}：{kind}（数据源未覆盖）")
            else:
                if not vb._registered(existing_issues, field, None):
                    _add_issue(f"缺 {field}：{kind}（数据源未覆盖）")

    # 契约 §4c：pe_ttm 的 null 点必须在 issues 里点名说明原因（上年同期累计不可得 / TTM 利润非正）。
    # 注意：当某个 skill 的 market_series.pe_ttm 需求已满足时，validate_bundle 的「疑似过期条目」
    # 检查会把这条说明报成 WARN——那是校验器的口径冲突（全局说明 vs 单 skill 需求），不是缺数。
    ms = bundle.get("market_series") or {}
    pe_entry = ms.get("pe_ttm") if isinstance(ms, dict) else None
    if isinstance(pe_entry, dict):
        pe_vals = pe_entry.get("values") or {}
        null_dates = [d for d, v in pe_vals.items() if v is None]
        if null_dates and not vb._issues_mention(existing_issues, "pe_ttm"):
            _add_issue(
                f"缺 pe_ttm：共 {len(null_dates)} 个交易日因上年同期累计基期不可得或 TTM 利润非正留 null"
            )

    bundle["issues"] = existing_issues


def _apply_l1_filings_first(
    fields: dict[str, dict[str, Any]],
    l1_patch: dict[str, Any],
    *,
    market: str,
    l2_dropped: bool = False,
) -> list[dict[str, Any]]:
    """Overlay L1 filing values onto `fields`, replacing L2 and recording >2% discrepancies."""
    reconciliation_warnings: list[dict[str, Any]] = []
    patch_fields = l1_patch.get("fields") or {}
    for fname, pfield in patch_fields.items():
        if not isinstance(pfield, dict):
            continue
        pvals = pfield.get("values") or {}
        if not pvals:
            continue
        target_entry = fields.setdefault(
            fname,
            {
                "unit": pfield.get("unit"),
                "cumulative": pfield.get("cumulative", False),
                "values": {},
            },
        )
        if pfield.get("unit") and not target_entry.get("unit"):
            target_entry["unit"] = pfield["unit"]
        if pfield.get("basis") and not target_entry.get("basis"):
            target_entry["basis"] = pfield["basis"]
        target_vals = target_entry.setdefault("values", {})

        for pkey, l1_cell in pvals.items():
            if not isinstance(l1_cell, dict):
                continue
            l1_val = l1_cell.get("value")
            if l1_val is None:
                continue

            if not l2_dropped:
                existing = target_vals.get(pkey)
                if isinstance(existing, dict) and existing.get("value") is not None:
                    l2_val = existing.get("value")
                    existing_src = existing.get("source") or {}
                    if (
                        existing_src.get("tier") != "L1"
                        and isinstance(l2_val, (int, float))
                        and not isinstance(l2_val, bool)
                        and not (market == "hk" and fname == "capital_expenditure")
                    ):
                        l2_num = float(l2_val)
                        l1_num = float(l1_val)
                        if l2_num == 0.0:
                            is_mismatch = l1_num != 0.0
                            rel_diff_pct: Optional[float] = None
                        else:
                            rel_diff = abs(l1_num - l2_num) / abs(l2_num)
                            is_mismatch = rel_diff > 0.02
                            rel_diff_pct = round(rel_diff * 100.0, 2)
                        if is_mismatch:
                            l1_src = l1_cell.get("source") or {}
                            reconciliation_warnings.append(
                                {
                                    "field": fname,
                                    "period": pkey,
                                    "l1_value": round(l1_num, 4),
                                    "l2_value": round(l2_num, 4),
                                    "rel_diff_pct": rel_diff_pct,
                                    "l2_provider": existing_src.get("provider"),
                                    "l1_file": l1_src.get("file"),
                                    "l1_line": l1_src.get("line"),
                                }
                            )

            target_vals[pkey] = l1_cell

        sq_vals = pfield.get("single_quarter") or {}
        if isinstance(sq_vals, dict) and sq_vals:
            target_sq = target_entry.setdefault("single_quarter", {})
            for pkey, sq_cell in sq_vals.items():
                if not isinstance(sq_cell, dict) or sq_cell.get("value") is None:
                    continue
                target_sq[pkey] = sq_cell

    return reconciliation_warnings


def _extract_xbrl_supplemental(
    fin_pairs: list[tuple[str, Envelope]],
    *,
    market: str,
    report_ccy: str,
    fiscal_year_end: Optional[str],
    fiscal_calendar: Optional[str],
    data_through: str,
) -> dict[str, dict[str, Any]]:
    """Extract supplemental SEC XBRL breakdown (S&M, G&A, SBC, buyback) for manifest.json."""
    if market != "us":
        return {}
    bio = load_bundle_io()
    cutoff = bio.parse_period(data_through)
    out: dict[str, dict[str, Any]] = {}
    for pname, env in fin_pairs:
        if pname != "sec_xbrl" or not isinstance(env.data, dict):
            continue
        for tbl in ("income", "balance", "cashflow"):
            for row in env.data.get(tbl) or []:
                if not isinstance(row, dict):
                    continue
                raw_date = str(row.get("_date") or row.get("date") or "")[:10]
                if not raw_date:
                    continue
                pkey = infer_period_key(
                    raw_date,
                    market=market,
                    fiscal_year_end=fiscal_year_end,
                    fiscal_calendar=fiscal_calendar,
                    fy=row.get("fy"),
                    fp=row.get("fp"),
                    report_type=row.get("ReportType"),
                    trust_fy_fp=bool(row.get("fp_trusted")),
                )
                if not pkey:
                    continue
                pk = bio.parse_period(pkey)
                if cutoff is not None and pk is not None and pk > cutoff:
                    continue
                rec = out.setdefault(pkey, {"unit": f"{report_ccy}_mn"})
                if tbl == "balance":
                    for src_k, dst_k in (
                        ("CommercialPaper", "commercial_paper"),
                        ("ShortTermInvestments", "short_term_investments"),
                        ("LongTermMarketableSecurities", "long_term_marketable_securities"),
                    ):
                        bv = row.get(src_k)
                        if isinstance(bv, (int, float)) and not isinstance(bv, bool):
                            rec.setdefault(dst_k, round(float(bv) / 1e6, 4))
                    continue
                sga_comp = row.get("_sga_components") or row.get("_sga_derived")
                if isinstance(sga_comp, dict):
                    if sga_comp.get("sell_and_marketing") is not None:
                        rec.setdefault(
                            "sell_and_marketing",
                            round(abs(float(sga_comp["sell_and_marketing"])) / 1e6, 4),
                        )
                    if sga_comp.get("general_and_admin") is not None:
                        rec.setdefault(
                            "general_and_admin",
                            round(abs(float(sga_comp["general_and_admin"])) / 1e6, 4),
                        )
                sbc = row.get("ShareBasedCompensation")
                if isinstance(sbc, (int, float)) and not isinstance(sbc, bool):
                    rec.setdefault("sbc_expense", round(abs(float(sbc)) / 1e6, 4))
                buyback = row.get("ShareRepurchase")
                if isinstance(buyback, (int, float)) and not isinstance(buyback, bool):
                    rec.setdefault("buyback_paid", round(abs(float(buyback)) / 1e6, 4))
                acq = row.get("AcquisitionsPaid")
                if isinstance(acq, (int, float)) and not isinstance(acq, bool):
                    rec.setdefault("acquisitions_paid", round(abs(float(acq)) / 1e6, 4))
                d_iss = row.get("DebtIssued")
                if isinstance(d_iss, (int, float)) and not isinstance(d_iss, bool):
                    rec.setdefault("debt_issued", round(abs(float(d_iss)) / 1e6, 4))
                d_rep = row.get("DebtRepaid")
                if isinstance(d_rep, (int, float)) and not isinstance(d_rep, bool):
                    rec.setdefault("debt_repaid", round(abs(float(d_rep)) / 1e6, 4))
                if "debt_issued" in rec or "debt_repaid" in rec:
                    rec["net_debt_issued"] = round(
                        float(rec.get("debt_issued") or 0.0) - float(rec.get("debt_repaid") or 0.0),
                        4,
                    )
    return {k: v for k, v in out.items() if len(v) > 1}


def _has_transcript_for_period(
    transcript_index: list[dict[str, Any]],
    data_through: str,
    bio: Any,
) -> bool:
    target_canon = bio.canonical_period(data_through) or data_through
    m_fy = target_canon.startswith("FY") and len(target_canon) == 6 and target_canon[2:].isdigit()
    aliases = {target_canon}
    if m_fy:
        aliases.add(f"{target_canon}Q4")
    elif target_canon.endswith("Q4") and len(target_canon) == 8:
        aliases.add(target_canon[:6])
    for item in transcript_index:
        if item.get("valid") is False:
            continue
        p = item.get("period")
        if not p:
            continue
        cp = bio.canonical_period(str(p)) or str(p)
        if cp in aliases:
            return True
    return False


def validate_bundle_for_target(
    bundle: dict[str, Any],
    target: str = "all",
    *,
    req_by_skill: Optional[dict[str, dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Validate a bundle against target skill requirement sheets strictly (no cross-skill downgrade)."""
    vb = load_validate_bundle()
    std_fields = load_standard_fields()
    intended_skills = _resolve_target_skills(target)
    meta = bundle.get("meta") if isinstance(bundle, dict) else {}
    mkt = str((meta or {}).get("market") or "").strip().lower()

    loaded_reqs: dict[str, dict[str, Any]]
    if req_by_skill is not None:
        loaded_reqs = req_by_skill
    else:
        loaded_reqs = {}
        if mkt:
            for skill_name in intended_skills:
                rpath = _requirements_path(skill_name, mkt)
                if rpath is not None:
                    loaded_reqs[skill_name] = vb.load_requirements(rpath)

    by_skill: dict[str, dict[str, Any]] = {}
    all_errors: list[str] = []
    all_warnings: list[str] = []
    all_gaps: list[tuple[str, Optional[str], str]] = []

    if loaded_reqs:
        for skill_name, req in loaded_reqs.items():
            errs, warns, gaps = vb.validate(
                bundle,
                std_fields,
                req=req,
                req_skill=skill_name,
                target=intended_skills,
            )
            by_skill[skill_name] = {
                "passed": len(errs) == 0,
                "errors": errs,
                "warnings": warns,
                "gaps": [{"field": f, "period": p, "kind": k} for f, p, k in gaps],
            }
            all_errors.extend(errs)
            all_warnings.extend(warns)
            all_gaps.extend(gaps)
    else:
        errs, warns, gaps = vb.validate(bundle, std_fields)
        all_errors.extend(errs)
        all_warnings.extend(warns)
        all_gaps.extend(gaps)

    return {
        "passed": len(all_errors) == 0,
        "error_count": len(all_errors),
        "warning_count": len(all_warnings),
        "gap_count": len(all_gaps),
        "errors": all_errors,
        "warnings": all_warnings,
        "by_skill": by_skill,
    }


def check_reusable_bundle(
    symbol: str,
    *,
    target: str = "all",
    period: Optional[str] = None,
    out_path: Optional[Path] = None,
    db_store: Optional[InvestDbStore] = None,
    today: Optional[str] = None,
) -> tuple[
    Optional[dict[str, Any]],
    Optional[dict[str, Any]],
    Optional[dict[str, Any]],
    Optional[Path],
    Optional[Path],
    str,
]:
    """Check whether an existing bundle at `--out` or `db_store` can be safely reused today.

    Verifies 4 conditions: symbol/market match, `meta.as_of == today`, optional `period` match,
    and strict target requirement validation (`passed == True`).
    """
    canon = canonical_symbol(symbol)
    expected_mkt = market_code(canon)
    target_date = today or date.today().isoformat()
    bio = load_bundle_io()
    expected_period = bio.canonical_period(period.strip()) if (period and period.strip()) else None

    candidates: list[tuple[Path, Optional[Path]]] = []
    seen_paths: set[Path] = set()

    def _add_candidate(bpath: Optional[Path], mpath: Optional[Path]) -> None:
        if bpath is None or not bpath.is_file():
            return
        resolved = bpath.resolve()
        if resolved in seen_paths:
            return
        seen_paths.add(resolved)
        resolved_m: Optional[Path] = mpath
        if resolved_m is None:
            cand_m = bpath.with_name(f"{bpath.stem}_manifest.json")
            if cand_m.is_file():
                resolved_m = cand_m
            elif bpath.stem.endswith("_bundle"):
                batch_m = bpath.with_name(f"{bpath.stem[:-7]}_manifest.json")
                if batch_m.is_file():
                    resolved_m = batch_m
        elif not resolved_m.is_file():
            resolved_m = None
        candidates.append((bpath, resolved_m))

    if out_path is not None and out_path.is_file():
        _add_candidate(out_path, None)
    if db_store is not None:
        found = db_store.find_latest_bundle(canon, period=period)
        if found is not None:
            _add_candidate(found[0], found[1])
        elif period is not None and period.strip():
            # Fallback to latest stored bundle so period_mismatch is accurately reported
            latest_found = db_store.find_latest_bundle(canon, period=None)
            if latest_found is not None:
                _add_candidate(latest_found[0], latest_found[1])

    if not candidates:
        return None, None, None, None, None, "not_found"

    candidates.sort(key=lambda pair: pair[0].stat().st_mtime_ns, reverse=True)

    target_dt = date.fromisoformat(target_date)
    last_reason = "not_found"
    for bpath, mpath in candidates:
        try:
            bundle = json.loads(bpath.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            last_reason = "validation_failed"
            continue
        if not isinstance(bundle, dict):
            last_reason = "validation_failed"
            continue

        meta = bundle.get("meta") if isinstance(bundle.get("meta"), dict) else {}
        code_raw = meta.get("code")
        mkt_raw = str(meta.get("market") or "").strip().lower()
        try:
            cand_canon = canonical_symbol(str(code_raw or ""))
        except ValueError:
            last_reason = "symbol_mismatch"
            continue
        if cand_canon != canon or mkt_raw != expected_mkt:
            last_reason = "symbol_mismatch"
            continue

        loaded_manifest: Optional[dict[str, Any]] = None
        if mpath is not None and mpath.is_file():
            try:
                cand_m = json.loads(mpath.read_text(encoding="utf-8"))
                if isinstance(cand_m, dict):
                    loaded_manifest = cand_m
            except (OSError, ValueError):
                loaded_manifest = None

        as_of_val = str(meta.get("as_of") or "").strip()
        built_date = str((loaded_manifest or {}).get("built_date") or "").strip()

        is_fresh = False
        if as_of_val == target_date:
            is_fresh = True
        elif built_date == target_date and as_of_val:
            try:
                as_of_dt = date.fromisoformat(as_of_val)
            except ValueError:
                as_of_dt = None
            if as_of_dt is not None and 0 <= (target_dt - as_of_dt).days <= 10:
                is_fresh = True

        if not is_fresh:
            last_reason = "stale_date"
            continue

        data_through = str(meta.get("data_through") or "").strip()
        if expected_period is not None:
            cand_period = bio.canonical_period(data_through) if data_through else None
            if cand_period != expected_period:
                last_reason = "period_mismatch"
                continue

        summary = validate_bundle_for_target(bundle, target=target)
        if not summary.get("passed"):
            last_reason = "validation_failed"
            continue

        if loaded_manifest is None:
            manifest: dict[str, Any] = {
                "schema_version": "1.0",
                "symbol": canon,
                "period": data_through,
                "as_of": as_of_val,
                "built_date": target_date,
                "validation": summary,
            }
        else:
            manifest = dict(loaded_manifest)
            manifest["validation"] = summary

        return bundle, manifest, summary, bpath, mpath, "reused"

    return None, None, None, None, None, last_reason


def build_bundle(
    symbol: str,
    *,
    target: str = "all",
    period: Optional[str] = None,
    years: int = 10,
    currency: Optional[str] = None,
    quote_currency: Optional[str] = None,
    company_name: Optional[str] = None,
    fiscal_year_end: Optional[str] = None,
    fiscal_calendar: Optional[str] = None,
    engine: Optional[FallbackEngine] = None,
    config: Optional[PipelineConfig] = None,
    ir_store: Optional[IrMaterialsStore] = None,
    db_store: Optional[InvestDbStore] = None,
    fallback_filings: bool = True,
    auto_fetch_filings: bool = False,
    auto_fetch_transcript: bool = False,
    save_db: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Build a contract-compliant bundle.json, companion manifest.json, and validation summary."""
    canon = canonical_symbol(symbol)
    logger = get_logger("data-pipeline.bundle_builder", symbol=canon, period=str(period or ""))
    with logger.span(
        "bundle.build",
        detail={"target": target, "years": years, "fallback_filings": fallback_filings},
    ) as span_ctx:
        return _build_bundle_impl(
            canon=canon,
            symbol=symbol,
            target=target,
            period=period,
            years=years,
            currency=currency,
            quote_currency=quote_currency,
            company_name=company_name,
            fiscal_year_end=fiscal_year_end,
            fiscal_calendar=fiscal_calendar,
            engine=engine,
            config=config,
            ir_store=ir_store,
            db_store=db_store,
            fallback_filings=fallback_filings,
            auto_fetch_filings=auto_fetch_filings,
            auto_fetch_transcript=auto_fetch_transcript,
            save_db=save_db,
            logger=logger,
            span_ctx=span_ctx,
        )


def _build_bundle_impl(
    *,
    canon: str,
    symbol: str,
    target: str,
    period: Optional[str],
    years: int,
    currency: Optional[str],
    quote_currency: Optional[str],
    company_name: Optional[str],
    fiscal_year_end: Optional[str],
    fiscal_calendar: Optional[str],
    engine: Optional[FallbackEngine],
    config: Optional[PipelineConfig],
    ir_store: Optional[IrMaterialsStore],
    db_store: Optional[InvestDbStore],
    fallback_filings: bool,
    auto_fetch_filings: bool,
    auto_fetch_transcript: bool,
    save_db: bool,
    logger: Any,
    span_ctx: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    mkt = market_code(canon)
    intended_skills = _resolve_target_skills(target)
    cfg = config or load_config()
    ir = ir_store or IrMaterialsStore(cfg.ir_root)
    db = db_store or InvestDbStore(cfg.db_root)
    eng = engine or build_engine(cfg, ir_store=ir, db_store=db)

    bio = load_bundle_io()
    vb = load_validate_bundle()
    std_fields = load_standard_fields()

    # 1 & 2. Concurrently fetch financials (multi-source), quote, kline(fq='none'),
    # events, profile, speculative cross-currency fx, and optional missing L1 filings.
    kline_limit = max(260 * min(years, 5), 260)
    qccy = (quote_currency or default_currency(canon)).upper()
    anticipated_report_ccy = (currency or ("USD" if mkt == "us" else "CNY")).upper()

    fallback_notes: list[str] = []
    pool_workers = 7 if (auto_fetch_filings and ir is not None) else 6
    with ThreadPoolExecutor(max_workers=pool_workers) as pool:
        fin_fut = pool.submit(_fetch_financials_envelopes, eng, canon, years=years)
        quote_fut = pool.submit(_safe_fetch, eng, "quote", canon)
        kline_fut = pool.submit(_fetch_kline_incremental, eng, canon, kline_limit)
        events_fut = pool.submit(_fetch_events_envelope, eng, canon, mkt)
        profile_fut = pool.submit(_safe_fetch, eng, "profile", canon)
        fx_fut = (
            pool.submit(_extract_fx_rate, eng, qccy, anticipated_report_ccy)
            if qccy != anticipated_report_ccy
            else None
        )
        filings_fut = (
            pool.submit(
                ensure_filings,
                canon,
                years=years,
                target=target,
                engine=eng,
                ir_store=ir,
                company_name=company_name,
                config=cfg,
            )
            if (auto_fetch_filings and ir is not None)
            else None
        )

        fin_pairs, fin_failures = fin_fut.result()
        quote_env = quote_fut.result()
        kline_env = kline_fut.result()
        events_env = events_fut.result()
        profile_env = profile_fut.result()
        speculative_fx = fx_fut.result() if fx_fut is not None else None
        if filings_fut is not None:
            try:
                fetch_res = filings_fut.result()
                if fetch_res.get("downloaded"):
                    fallback_notes.append(
                        f"自动补下 L1 财报: {', '.join(fetch_res['downloaded'])}"
                    )
            except Exception as exc:
                fallback_notes.append(f"自动补下 L1 财报异常: {type(exc).__name__}: {exc}")

    if not fin_pairs:
        raise RuntimeError(
            f"No financials provider returned data for {canon}: {'; '.join(fin_failures)}"
        )
    fin_env = fin_pairs[0][1]

    # Preliminary report currency (HK may be refined by L1 original filing detection below)
    report_ccy = (currency or fin_env.ccy or ("USD" if mkt == "us" else "CNY")).upper()

    # Determine fiscal_year_end (mandatory for US); SEC rows carry authoritative fy/fp metadata.
    eff_fye = fiscal_year_end
    if eff_fye is None and mkt == "us" and isinstance(fin_env.data, dict):
        all_rows = [
            r
            for tbl in ("income", "balance", "cashflow")
            for r in (fin_env.data.get(tbl) or [])
            if isinstance(r, dict)
        ]
        eff_fye = infer_fiscal_year_end(all_rows) or "12-31"

    # US companies closing on the last Saturday of a month (Apple 09-26) use a 52/53-week
    # calendar: their quarterly ends drift up to 6 days, so declare it for the validator.
    eff_calendar = fiscal_calendar
    if eff_calendar is None and eff_fye:
        try:
            mm_s, dd_s = str(eff_fye).split("-")
            if int(dd_s) not in (
                calendar.monthrange(2001, int(mm_s))[1],
                calendar.monthrange(2024, int(mm_s))[1],
            ):
                eff_calendar = "52_53_week"
        except (ValueError, IndexError):
            eff_calendar = None

    # Determine provisional as_of from quote / kline / financials
    as_of_candidates: list[str] = []
    for candidate_env in [quote_env, kline_env] + [env for _, env in fin_pairs]:
        if candidate_env is not None and candidate_env.as_of:
            as_of_candidates.append(str(candidate_env.as_of)[:10])
    if kline_env is not None and isinstance(kline_env.data, dict):
        bars = kline_env.data.get("bars") or []
        if bars and isinstance(bars[0], dict) and bars[0].get("date"):
            as_of_candidates.append(str(bars[0]["date"])[:10])
    as_of = max(as_of_candidates) if as_of_candidates else date.today().isoformat()

    # 3. Map every financials envelope to standard fields and merge in provider priority order.
    fields, disclosures, period_ends, fin_providers_used = _map_and_merge_financials(
        fin_pairs,
        market=mkt,
        report_ccy=report_ccy,
        fiscal_year_end=eff_fye,
        fiscal_calendar=eff_calendar,
        as_of=as_of,
    )

    # 4. Filings-First L1 extraction (L1 overrides L2, HK original currency detection & cross-ccy guard)
    reconciliation_warnings: list[dict[str, Any]] = []
    patch: dict[str, Any] = {}
    fin_sub_supp: dict[str, dict[str, Any]] = {}
    if fallback_filings and ir is not None:
        candidate_periods = set(period_ends.keys())
        if period:
            cp = bio.canonical_period(period)
            if cp:
                candidate_periods.add(cp)
        all_periods = sorted(
            candidate_periods or [f"FY{date.today().year - 1}"],
            key=lambda p: bio.parse_period(p) or (0, 0),
        )
        patch = build_fallback_patch(
            canon,
            all_periods,
            ir,
            report_ccy,
            period_ends=period_ends,
            market=mkt,
            cache_dir=cfg.cache_dir,
        )
        fallback_notes.extend(patch.pop("_fallback_notes", []))
        detected_l1_ccy = patch.pop("_detected_currency", None)
        raw_fs = patch.pop("_fin_sub_supplemental", None)
        if isinstance(raw_fs, dict):
            fin_sub_supp = raw_fs

        if mkt == "hk" and currency is None and detected_l1_ccy:
            report_ccy = str(detected_l1_ccy).upper()

        # Align L1 patch monetary & per-share units with final report_ccy
        for pentry in (patch.get("fields") or {}).values():
            if not isinstance(pentry, dict):
                continue
            old_u = str(pentry.get("unit") or "")
            if old_u.endswith("_mn") and old_u != f"{report_ccy}_mn":
                pentry["unit"] = f"{report_ccy}_mn"
            elif old_u.endswith("_ps") and old_u != f"{report_ccy}_ps":
                pentry["unit"] = f"{report_ccy}_ps"

    l2_dropped = False
    if mkt == "hk" and (patch.get("fields") or currency is not None):
        same_ccy_pairs = [
            (pname, env)
            for pname, env in fin_pairs
            if (env.ccy or "").upper() == report_ccy
        ]
        if len(same_ccy_pairs) < len(fin_pairs):
            dropped_ccys = sorted(
                {
                    (env.ccy or "?").upper()
                    for _, env in fin_pairs
                    if (env.ccy or "").upper() != report_ccy
                }
            )
            src_label = "L1 原文识别" if patch.get("fields") else "目标参数指定"
            if not same_ccy_pairs:
                # Strictly drop cross-currency L2 financial values (e.g. HKD westock into CNY bundle);
                # retain L2 disclosures & period_ends references plus market series / quote / fx.
                fields = {}
                l2_dropped = True
                fallback_notes.append(
                    f"港股币种保护: {src_label}报表本位币为 {report_ccy}，"
                    f"已丢弃跨币种 L2（{','.join(dropped_ccys)}）财务数值，仅保留 L1 原币 + 恒等式派生 + 行情序列"
                )
            else:
                fields, _, _, fin_providers_used = _map_and_merge_financials(
                    same_ccy_pairs,
                    market=mkt,
                    report_ccy=report_ccy,
                    fiscal_year_end=eff_fye,
                    fiscal_calendar=eff_calendar,
                    as_of=as_of,
                )
                fallback_notes.append(
                    f"港股币种保护: 已过滤跨币种 L2（{','.join(dropped_ccys)}），仅保留 {report_ccy} 同币种 L2 与 L1"
                )
            if logger.enabled:
                logger.emit(
                    "data.currency_guard",
                    level="WARN",
                    status="degraded",
                    detail={"report_ccy": report_ccy, "l2_dropped": l2_dropped, "dropped_ccys": dropped_ccys},
                )

    # Financial-subsidiary guard: strip hithink L2 interest_expense BEFORE L1 reconciliation
    # so financial-subsidiary top-level interest never pollutes core-profit expense or reconciliation_warnings
    _fin_sub_detect_keys = ("fin_sub_interest_expense", "absorbed_deposits", "customer_deposits_net")
    has_fin_sub = mkt == "cn" and any(
        isinstance(rec, dict) and any(rec.get(k) is not None for k in _fin_sub_detect_keys)
        for rec in fin_sub_supp.values()
    )
    if has_fin_sub and isinstance(fields.get("interest_expense"), dict):
        ie_entry = fields["interest_expense"]
        ie_vals = ie_entry.get("values") or {}
        stripped_periods: list[str] = []
        for p_key in list(ie_vals.keys()):
            cell = ie_vals[p_key]
            src = cell.get("source") if isinstance(cell, dict) else None
            if (
                isinstance(src, dict)
                and src.get("tier") != "L1"
                and str(src.get("provider") or "").lower() == "hithink"
            ):
                ie_vals.pop(p_key, None)
                stripped_periods.append(p_key)
        if stripped_periods:
            stripped_periods.sort(key=lambda p: bio.parse_period(p) or (0, 0))
            fallback_notes.append(
                "财务子公司隔离: L1 检出金融子公司特征，已剔除 hithink L2 interest_expense（疑含顶层金融利息支出）期次: "
                + ", ".join(stripped_periods)
            )
            if not ie_vals and not (ie_entry.get("single_quarter") or {}):
                fields.pop("interest_expense", None)

    if patch.get("fields"):
        reconciliation_warnings = _apply_l1_filings_first(
            fields,
            patch,
            market=mkt,
            l2_dropped=l2_dropped,
        )
        if reconciliation_warnings and logger.enabled:
            logger.emit(
                "data.reconciliation_mismatch",
                level="WARN",
                status="degraded",
                reason_code="L1_L2_MISMATCH",
                metrics={"count": len(reconciliation_warnings)},
                detail={"samples": reconciliation_warnings[:5]},
            )

    if l2_dropped:
        present_periods = {
            p
            for fobj in fields.values()
            for block in ("values", "single_quarter")
            for p, cell in (fobj.get(block) or {}).items()
            if isinstance(cell, dict) and cell.get("value") is not None
        }
        disclosures = {p: d for p, d in disclosures.items() if p in present_periods}
        period_ends = {p: d for p, d in period_ends.items() if p in present_periods}

    if not fields:
        raise RuntimeError(f"Financials providers returned no mappable fields for {canon}")

    # Resolve FX rate after final report_ccy is established (reuses speculative_fx when currencies match)
    fx_rate: Optional[float] = None
    fx_date: Optional[str] = None
    fx_env: Optional[Envelope] = None
    if qccy != report_ccy:
        if speculative_fx is not None and report_ccy == anticipated_report_ccy:
            fx_rate, fx_date, fx_env = speculative_fx
        else:
            fx_rate, fx_date, fx_env = _extract_fx_rate(eng, qccy, report_ccy)
        if fx_env is not None and fx_env.as_of and str(fx_env.as_of)[:10] > as_of:
            as_of = str(fx_env.as_of)[:10]

    # 4b. Fill share capital scalar (CN), YTD from standalone single_quarter, exact accounting identities,
    # US operating profit fallback, and share count proxy.
    _inject_share_capital_scalar(fields, mkt, report_ccy)
    ytd_notes = derive_ytd_from_single_quarter(fields)
    if ytd_notes:
        fallback_notes.extend(f"单季推导累计: {note}" for note in ytd_notes)
    derived_notes = _derive_identity_fields(fields)
    op_note = _derive_operating_profit(fields, mkt)
    if op_note:
        derived_notes.append(op_note)
    if derived_notes:
        fallback_notes.extend(f"恒等式派生: {note}" for note in derived_notes)
    share_proxy = _fill_share_count_proxy(fields)
    if share_proxy:
        fallback_notes.append(f"股本代理: {share_proxy}")

    # 5. Determine data_through and prune any future periods
    data_through = _pick_data_through(fields, period_ends, period)
    _prune_after_period(fields, disclosures, period_ends, data_through)
    cutoff_key = bio.parse_period(data_through)
    if cutoff_key is not None and reconciliation_warnings:
        reconciliation_warnings = [
            w
            for w in reconciliation_warnings
            if (bio.parse_period(w["period"]) or (0, 0)) <= cutoff_key
        ]
    meta_period_end = _default_period_end_for_meta(data_through, period_ends, eff_fye)

    # Ensure as_of >= latest disclosure date
    if disclosures:
        max_disc = max(disclosures.values())
        if max_disc > as_of:
            as_of = max_disc

    # 6. Inject quote scalars (close, total_shares, market_cap)
    _inject_quote_scalars(
        fields,
        quote_env,
        data_through=data_through,
        period_end=meta_period_end,
        quote_currency=qccy,
    )

    # 7. Assemble base bundle
    resolved_company = company_name
    if not resolved_company and profile_env is not None and isinstance(profile_env.data, dict):
        resolved_company = profile_env.data.get("name")
    if not resolved_company and quote_env is not None and isinstance(quote_env.data, dict):
        resolved_company = quote_env.data.get("name")
    if not resolved_company:
        resolved_company = canon

    meta: dict[str, Any] = {
        "company": str(resolved_company),
        "code": bare_code(canon),
        "market": mkt,
        "currency": report_ccy,
        "quote_currency": qccy,
        "data_through": data_through,
        "period_end": meta_period_end,
        "as_of": as_of,
        "intended_skills": intended_skills,
    }
    if profile_env is not None and isinstance(profile_env.data, dict):
        for key in ("industry", "sector", "listed_date"):
            val = profile_env.data.get(key)
            if val:
                meta[key] = val
    meta["financials_providers"] = fin_providers_used
    if fin_failures:
        meta["financials_failed_providers"] = fin_failures
    if eff_fye:
        meta["fiscal_year_end"] = eff_fye
    if eff_calendar:
        meta["fiscal_calendar"] = eff_calendar
    if disclosures:
        meta["disclosures"] = dict(sorted(disclosures.items()))
    if qccy != report_ccy and isinstance(fx_rate, (int, float)) and fx_rate > 0:
        meta["fx_rate"] = round(float(fx_rate), 6)
        if fx_date:
            meta["fx_date"] = str(fx_date)[:10]

    bundle: dict[str, Any] = {
        "schema_version": "1.0",
        "meta": meta,
        "fields": fields,
        "issues": [],
    }

    # 8. Build market_series (close & pe_ttm)
    split_events: list[dict[str, Any]] = []
    for _pname, _env in fin_pairs:
        if isinstance(_env.data, dict) and isinstance(_env.data.get("split_events"), list):
            split_events = list(_env.data["split_events"])
            break
    if split_events and logger.enabled:
        logger.emit(
            "data.split_alignment",
            level="INFO",
            status="ok",
            metrics={"split_count": len(split_events)},
            detail={"events": split_events[:5]},
        )

    ms: dict[str, Any] = {}
    if kline_env is not None:
        close_s = build_close_series(kline_env, qccy, as_of=as_of)
        if close_s.get("values"):
            ms["close"] = close_s
            latest_kdate = max(close_s["values"].keys())
            latest_kval = close_s["values"][latest_kdate]
            close_entry = bundle["fields"].get("close")
            has_scalar_close = (
                isinstance(close_entry, dict)
                and isinstance((close_entry.get("values") or {}).get(data_through), dict)
                and close_entry["values"][data_through].get("value") is not None
            )
            delta_days: Optional[int] = None
            try:
                delta_days = (date.fromisoformat(str(as_of)[:10]) - date.fromisoformat(str(latest_kdate)[:10])).days
            except ValueError:
                delta_days = None
            if (
                isinstance(latest_kval, (int, float))
                and float(latest_kval) > 0
                and (not has_scalar_close or (delta_days is not None and delta_days <= 7))
            ):
                aligned_px = round(float(latest_kval), 4)
                old_px = (
                    close_entry["values"][data_through].get("value")
                    if has_scalar_close
                    else None
                )
                c_src = dict(close_s.get("source") or {"tier": "L2", "provider": "market_series.close"})
                c_src.setdefault("tier", "L2")
                target_close = bundle["fields"].setdefault(
                    "close",
                    {"unit": f"{qccy}_ps", "cumulative": False, "values": {}},
                )
                target_close["values"][data_through] = {
                    "value": aligned_px,
                    "period_end": meta_period_end,
                    "source": c_src,
                }
                if old_px is not None and abs(float(old_px) - aligned_px) > 1e-6:
                    fallback_notes.append(
                        f"收盘价对齐: fields.close ({old_px}) 已对齐至 market_series.close 最新日 {latest_kdate} ({aligned_px})"
                    )
                sh_cell = (
                    (bundle["fields"].get("total_shares") or {}).get("values", {}).get(data_through)
                )
                sh_raw = sh_cell.get("value") if isinstance(sh_cell, dict) else None
                if isinstance(sh_raw, (int, float)) and float(sh_raw) > 0:
                    mcap_entry = bundle["fields"].setdefault(
                        "market_cap",
                        {"unit": f"{qccy}_mn", "cumulative": False, "values": {}},
                    )
                    mcap_entry["values"][data_through] = {
                        "value": round(aligned_px * float(sh_raw) / 1e6, 4),
                        "period_end": meta_period_end,
                        "source": c_src,
                    }
            if disclosures:
                pe_s = build_pe_ttm_series(
                    close_s,
                    bundle["fields"],
                    disclosures,
                    currency=report_ccy,
                    quote_currency=qccy,
                    fx_rate=fx_rate,
                    fx_date=fx_date,
                    as_of=as_of,
                    split_events=split_events or None,
                )
                if pe_s.get("values"):
                    ms["pe_ttm"] = pe_s
    if ms:
        bundle["market_series"] = ms

    # 9. Load target requirement sheets, register real gaps, and run closed-loop validation
    req_by_skill: dict[str, dict[str, Any]] = {}
    for skill_name in intended_skills:
        rpath = _requirements_path(skill_name, mkt)
        if rpath is not None:
            req_by_skill[skill_name] = vb.load_requirements(rpath)

    _register_real_gaps(bundle, std_fields, req_by_skill, intended_skills)
    validation_summary = validate_bundle_for_target(
        bundle,
        target=target,
        req_by_skill=req_by_skill,
    )
    passed = bool(validation_summary.get("passed"))
    span_ctx["metrics"] = {
        "data_through": data_through,
        "passed": passed,
        "error_count": int(validation_summary.get("error_count", 0)),
        "warning_count": int(validation_summary.get("warning_count", 0)),
        "gap_count": int(validation_summary.get("gap_count", 0)),
    }
    if not passed:
        span_ctx["level"] = "ERROR"
        span_ctx["status"] = "fail"
        span_ctx["reason_code"] = "VALIDATION_FAILED"
    if logger.enabled:
        logger.emit(
            "bundle.validated",
            level="INFO" if passed else "ERROR",
            status="ok" if passed else "fail",
            reason_code="" if passed else "VALIDATION_FAILED",
            period=data_through,
            metrics={
                "error_count": int(validation_summary.get("error_count", 0)),
                "warning_count": int(validation_summary.get("warning_count", 0)),
                "gap_count": int(validation_summary.get("gap_count", 0)),
                "issue_count": len(bundle["issues"]),
            },
            detail={
                "target": target,
                "errors": list(validation_summary.get("errors") or [])[:5],
            },
        )

    # 10. L1.5 earnings call transcript auto-fetch & section indexing
    transcript_idx: list[dict[str, Any]] = []
    if ir is not None:
        promoted = promote_raw_transcripts(
            ir.transcript_dir(canon), symbol=canon, target_period=data_through
        )
        if promoted:
            fallback_notes.append(
                f"从 raw/ 晋升电话会逐字稿: {', '.join(Path(x['to']).name for x in promoted)}"
            )
        transcript_idx = index_transcripts(ir, canon)
        if auto_fetch_transcript and not _has_transcript_for_period(transcript_idx, data_through, bio):
            tr_env = _safe_fetch(
                eng,
                "transcript",
                canon,
                period=data_through,
                name=str(resolved_company),
            )
            if tr_env is not None and isinstance(tr_env.data, dict) and tr_env.data.get("kind") == "file":
                fallback_notes.append(f"自动拉取 L1.5 电话会: {tr_env.data.get('period') or data_through}")
            transcript_idx = index_transcripts(ir, canon)

    # 11. Build companion manifest
    xbrl_supp = _extract_xbrl_supplemental(
        fin_pairs,
        market=mkt,
        report_ccy=report_ccy,
        fiscal_year_end=eff_fye,
        fiscal_calendar=eff_calendar,
        data_through=data_through,
    )
    if cutoff_key is not None and fin_sub_supp:
        fin_sub_supp = {
            p: rec
            for p, rec in fin_sub_supp.items()
            if (bio.parse_period(p) or (0, 0)) <= cutoff_key
        }
    disc_audit: list[dict[str, Any]] = []
    if db is not None and ir is not None:
        disc_audit = audit_disclosures_line_drift(db, ir, canon)
        drifted_files = [item["file"] for item in disc_audit if item.get("status") == "drifted"]
        if drifted_files:
            fallback_notes.append(
                f"disclosures 行号漂移（只读审计，未修改原文件）: {', '.join(drifted_files)}"
            )
            if logger.enabled:
                logger.emit(
                    "data.disclosure_line_drift",
                    level="WARN",
                    status="degraded",
                    metrics={"drifted_count": len(drifted_files)},
                    detail={"drifted_files": drifted_files[:10]},
                )
    manifest = build_manifest(
        canon,
        data_through,
        as_of=as_of,
        events_env=events_env,
        fx_env=fx_env,
        ir_store=ir,
        db_store=db,
        validation=validation_summary,
        fallback_notes=fallback_notes,
        transcript_index=transcript_idx,
        reconciliation_warnings=reconciliation_warnings,
        xbrl_supplemental=xbrl_supp or None,
        split_events=split_events or None,
        fin_sub_supplemental=fin_sub_supp or None,
        disclosure_line_audit=disc_audit or None,
    )

    # 12. Optional save to invest-db
    if save_db and db is not None:
        bundle_path = db.save_bundle(canon, data_through, bundle)
        manifest_path = db.save_manifest(canon, data_through, manifest)
        manifest["saved_paths"] = {
            "bundle": str(bundle_path),
            "manifest": str(manifest_path),
        }

    return bundle, manifest, validation_summary


def build_bundles_many(
    symbols: Sequence[str],
    *,
    max_workers: int = 4,
    **kwargs: Any,
) -> dict[str, dict[str, Any]]:
    """Build bundles concurrently for multiple symbols using ThreadPoolExecutor."""
    ordered_canons: list[str] = []
    seen: set[str] = set()
    for sym in symbols:
        s = str(sym).strip()
        if not s:
            continue
        canon = canonical_symbol(s)
        if canon not in seen:
            seen.add(canon)
            ordered_canons.append(canon)

    if not ordered_canons:
        return {}

    def _run_one(canon_sym: str) -> dict[str, Any]:
        try:
            bundle, manifest, summary = build_bundle(canon_sym, **kwargs)
            return {
                "ok": True,
                "symbol": canon_sym,
                "bundle": bundle,
                "manifest": manifest,
                "validation": summary,
            }
        except Exception as exc:
            return {
                "ok": False,
                "symbol": canon_sym,
                "error": f"{type(exc).__name__}: {exc}",
            }

    workers = max(1, min(int(max_workers), len(ordered_canons)))
    if workers <= 1 or len(ordered_canons) <= 1:
        return {sym: _run_one(sym) for sym in ordered_canons}

    results: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {sym: pool.submit(_run_one, sym) for sym in ordered_canons}
        for sym in ordered_canons:
            results[sym] = futs[sym].result()
    return results
