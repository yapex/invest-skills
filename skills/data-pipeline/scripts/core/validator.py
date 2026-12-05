"""Pure-Python structural and semantic validator for data-pipeline envelopes."""

from __future__ import annotations

import math
from typing import Any

VALID_DOMAINS = frozenset(
    {
        "financials",
        "derived",
        "quote",
        "kline",
        "filings",
        "events",
        "research",
        "transcript",
        "fx",
        "profile",
    }
)


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _is_non_empty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _check_financials(data: dict[str, Any], errors: list[str]) -> None:
    tables = ("income", "balance", "cashflow")
    present_tables: list[str] = []

    for tbl in tables:
        if tbl not in data or data[tbl] is None:
            continue
        rows = data[tbl]
        if not isinstance(rows, list):
            errors.append(f"financials.{tbl} must be a list")
            continue
        if len(rows) > 0:
            present_tables.append(tbl)
        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                errors.append(f"financials.{tbl}[{idx}] must be a dict")
                continue
            if not _is_non_empty_str(row.get("_date")):
                errors.append(f"financials.{tbl}[{idx}] missing non-empty '_date'")

    if not present_tables:
        errors.append("financials requires at least one non-empty table among income/balance/cashflow")

    income_rows = data.get("income")
    if isinstance(income_rows, list) and len(income_rows) > 0:
        has_payload = False
        for row in income_rows:
            if not isinstance(row, dict):
                continue
            for k, v in row.items():
                if k.startswith("_"):
                    continue
                if v is not None:
                    has_payload = True
                    break
            if has_payload:
                break
        if not has_payload:
            errors.append("financials.income contains only empty shell records")


def _check_derived(data: dict[str, Any], errors: list[str]) -> None:
    annual = data.get("annual")
    if not isinstance(annual, list) or len(annual) == 0:
        errors.append("derived.annual must be a non-empty list")
        return

    any_numeric = False
    for idx, row in enumerate(annual):
        if not isinstance(row, dict):
            errors.append(f"derived.annual[{idx}] must be a dict")
            continue
        if row.get("year") in (None, ""):
            errors.append(f"derived.annual[{idx}] missing 'year'")
        for req_key in ("revenue", "parent_net_profit"):
            if req_key not in row:
                errors.append(f"derived.annual[{idx}] missing '{req_key}'")
            elif row[req_key] is not None:
                if not _is_number(row[req_key]):
                    errors.append(f"derived.annual[{idx}].{req_key} must be numeric or null")
                else:
                    any_numeric = True
    if not any_numeric:
        errors.append("derived.annual has no numeric revenue or parent_net_profit values")


def _check_quote(data: dict[str, Any], errors: list[str]) -> None:
    if "price" not in data or not _is_number(data.get("price")):
        errors.append("quote.price must be a finite number")


def _check_kline(data: dict[str, Any], env: dict[str, Any], errors: list[str]) -> None:
    bars = data.get("bars")
    if not isinstance(bars, list) or len(bars) == 0:
        errors.append("kline.bars must be a non-empty list")
        return

    prev_date: str | None = None
    for idx, bar in enumerate(bars):
        if not isinstance(bar, dict):
            errors.append(f"kline.bars[{idx}] must be a dict")
            continue
        dt = bar.get("date")
        if not _is_non_empty_str(dt):
            errors.append(f"kline.bars[{idx}] missing non-empty 'date'")
        else:
            if prev_date is not None and dt > prev_date:
                errors.append(
                    f"kline.bars must be sorted descending (newest first), "
                    f"found {prev_date} before {dt} at index {idx}"
                )
            prev_date = dt
        if not _is_number(bar.get("last")):
            errors.append(f"kline.bars[{idx}].last must be a finite number")

    as_of = env.get("as_of")
    if as_of is not None and str(as_of).strip() != "":
        first_date = bars[0].get("date") if isinstance(bars[0], dict) else None
        if first_date != as_of:
            errors.append(f"kline as_of ({as_of!r}) must equal bars[0].date ({first_date!r})")


def _check_filings_or_transcript(domain: str, data: dict[str, Any], errors: list[str]) -> None:
    if not _is_non_empty_str(data.get("kind")):
        errors.append(f"{domain}.kind must be a non-empty string")
        return

    # Explicit "nothing found" marker:合法的检索结果，不是缺字段（须在 notes 里给出人工获取指引）。
    if data.get("kind") in ("none", "not_found"):
        return

    path_keys = ("path", "txt_path", "pdf_path", "html_path")
    list_keys = ("files", "items", "paths", "segments", "filings", "transcripts")

    has_valid_payload = False
    for key in path_keys:
        if key in data and data[key] is not None:
            if not _is_non_empty_str(data[key]):
                errors.append(f"{domain}.{key} must be a non-empty string")
            else:
                has_valid_payload = True

    for key in list_keys:
        if key in data and data[key] is not None:
            if not isinstance(data[key], list):
                errors.append(f"{domain}.{key} must be a list")
            elif len(data[key]) > 0:
                has_valid_payload = True

    if not has_valid_payload:
        errors.append(f"{domain} requires a non-empty path or list payload")


def _check_events(data: dict[str, Any], errors: list[str]) -> None:
    has_notices = "notices" in data and data["notices"] is not None
    has_risk = "risk_events" in data and data["risk_events"] is not None
    if not has_notices and not has_risk:
        errors.append("events requires 'notices' and/or 'risk_events'")
        return

    if has_notices:
        notices = data["notices"]
        if not isinstance(notices, list):
            errors.append("events.notices must be a list")
        else:
            for idx, item in enumerate(notices):
                if not isinstance(item, dict):
                    errors.append(f"events.notices[{idx}] must be a dict")
                    continue
                if not _is_non_empty_str(item.get("title")):
                    errors.append(f"events.notices[{idx}] missing non-empty 'title'")
                if not _is_non_empty_str(item.get("time")):
                    errors.append(f"events.notices[{idx}] missing non-empty 'time'")

    if has_risk:
        risk_events = data["risk_events"]
        if not isinstance(risk_events, list):
            errors.append("events.risk_events must be a list")
        else:
            for idx, item in enumerate(risk_events):
                if not isinstance(item, dict):
                    errors.append(f"events.risk_events[{idx}] must be a dict")


def _check_research(data: dict[str, Any], errors: list[str]) -> None:
    subsets = ("broker_reports", "consensus", "rating", "rating_trend")
    non_empty_count = 0

    if "broker_reports" in data and data["broker_reports"] is not None:
        if not isinstance(data["broker_reports"], list):
            errors.append("research.broker_reports must be a list")
        elif len(data["broker_reports"]) > 0:
            non_empty_count += 1

    if "consensus" in data and data["consensus"] is not None:
        if not isinstance(data["consensus"], (dict, list)):
            errors.append("research.consensus must be a dict or list")
        elif len(data["consensus"]) > 0:
            non_empty_count += 1

    if "rating" in data and data["rating"] is not None:
        rating = data["rating"]
        if not isinstance(rating, dict):
            errors.append("research.rating must be a dict")
        elif len(rating) > 0:
            if "ratingCnt" not in rating or rating["ratingCnt"] is None:
                errors.append("research.rating missing 'ratingCnt'")
            else:
                non_empty_count += 1

    if "rating_trend" in data and data["rating_trend"] is not None:
        trend = data["rating_trend"]
        if not isinstance(trend, list):
            errors.append("research.rating_trend must be a list")
        elif len(trend) > 0:
            non_empty_count += 1
            for idx, item in enumerate(trend):
                if not isinstance(item, dict):
                    errors.append(f"research.rating_trend[{idx}] must be a dict")
                    continue
                if not _is_non_empty_str(item.get("month")):
                    errors.append(f"research.rating_trend[{idx}] missing non-empty 'month'")

    if non_empty_count == 0:
        errors.append(
            f"research requires at least one non-empty subset among {', '.join(subsets)}"
        )


def _check_profile(data: dict[str, Any], errors: list[str]) -> None:
    if not _is_non_empty_str(data.get("name")):
        errors.append("profile.name must be a non-empty string")


def _check_fx(data: dict[str, Any], errors: list[str]) -> None:
    if not _is_non_empty_str(data.get("pair")):
        errors.append("fx.pair must be a non-empty string")
    if "rate" not in data or not _is_number(data.get("rate")):
        errors.append("fx.rate must be a finite number")


def check_envelope(domain: str, env: dict[str, Any]) -> tuple[bool, list[str]]:
    """Validate envelope top-level fields and domain-specific structure/semantics."""
    errors: list[str] = []

    if domain not in VALID_DOMAINS:
        return False, [f"Unsupported domain: {domain!r}"]

    if not isinstance(env, dict):
        return False, ["Envelope must be a dict"]

    for req in ("domain", "symbol", "provider", "data"):
        if req not in env:
            errors.append(f"Missing required envelope key: {req!r}")

    if errors:
        return False, errors

    if env["domain"] != domain:
        errors.append(f"Envelope domain {env['domain']!r} does not match expected {domain!r}")
    if not _is_non_empty_str(env["symbol"]):
        errors.append("Envelope 'symbol' must be a non-empty string")
    if not _is_non_empty_str(env["provider"]):
        errors.append("Envelope 'provider' must be a non-empty string")

    for list_key in ("degraded_from", "notes"):
        if list_key in env and env[list_key] is not None and not isinstance(env[list_key], list):
            errors.append(f"Envelope {list_key!r} must be a list")

    data = env["data"]
    if not isinstance(data, dict):
        errors.append("Envelope 'data' must be a dict")
        return False, errors

    if domain == "financials":
        _check_financials(data, errors)
    elif domain == "derived":
        _check_derived(data, errors)
    elif domain == "quote":
        _check_quote(data, errors)
    elif domain == "kline":
        _check_kline(data, env, errors)
    elif domain in ("filings", "transcript"):
        _check_filings_or_transcript(domain, data, errors)
    elif domain == "events":
        _check_events(data, errors)
    elif domain == "research":
        _check_research(data, errors)
    elif domain == "fx":
        _check_fx(data, errors)
    elif domain == "profile":
        _check_profile(data, errors)

    return len(errors) == 0, errors
