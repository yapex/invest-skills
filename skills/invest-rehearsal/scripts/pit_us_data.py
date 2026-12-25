#!/usr/bin/env python3
"""Shared strictly point-in-time US L1 (SEC EDGAR XBRL + US Treasury) extraction helpers."""
from __future__ import annotations

import csv
import io
import re
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

_DATE_RE = re.compile(r"^20\d{2}-\d{2}-\d{2}$")


def pick_winning_tag_value(
    facts: dict[str, Any],
    tag_candidates: tuple[tuple[str, str], ...],
    end_date: str,
    *,
    is_instant: bool = True,
) -> tuple[Optional[float], Optional[str], Optional[str]]:
    """Find best matching XBRL fact strictly on `end_date`, returning (value, tag, filed)."""
    best: Optional[tuple[str, float, str]] = None
    for tax, tag in tag_candidates:
        cobj = (facts.get(tax) or {}).get(tag)
        if not isinstance(cobj, dict):
            continue
        items = (cobj.get("units") or {}).get("USD")
        if not isinstance(items, list):
            continue
        matches = []
        for it in items:
            if not isinstance(it, dict):
                continue
            form = str(it.get("form") or "").upper()
            if form not in ("10-K", "10-K/A", "10-Q", "10-Q/A"):
                continue
            if str(it.get("end") or "")[:10] != end_date:
                continue
            if not is_instant and not it.get("start"):
                continue
            if it.get("val") is None:
                continue
            matches.append((str(it.get("filed") or ""), float(it["val"]), tag))
        if matches:
            matches.sort(key=lambda x: x[0], reverse=True)
            best = matches[0]
            break
    if best is None:
        return None, None, None
    return best[1], best[2], best[0]


def select_fresh_shares(
    bal_rows: list[dict[str, Any]],
    inc_rows: list[dict[str, Any]],
    as_of: str,
    *,
    max_days: int = 200,
) -> tuple[float, str, str]:
    """Select fresh CommonSharesOutstanding (<= max_days before as_of), else fresh diluted avg."""
    as_of_dt = datetime.strptime(as_of[:10], "%Y-%m-%d").date()

    def _is_fresh(row_date: Any) -> bool:
        s = str(row_date or "")[:10]
        if not _DATE_RE.match(s):
            return False
        return (as_of_dt - datetime.strptime(s, "%Y-%m-%d").date()).days <= max_days

    sh_row = next(
        (
            r
            for r in bal_rows
            if isinstance(r.get("CommonSharesOutstanding"), (int, float))
            and float(r["CommonSharesOutstanding"]) > 0
            and _is_fresh(r.get("_date"))
        ),
        None,
    )
    if sh_row is not None:
        shares_date = str(sh_row.get("_date") or "")[:10]
        return float(sh_row["CommonSharesOutstanding"]), str(sh_row.get("filed") or ""), f"CommonSharesOutstanding@{shares_date}"

    w_row = next(
        (
            r
            for r in inc_rows
            if isinstance(r.get("WeightedAverageSharesDiluted"), (int, float))
            and float(r["WeightedAverageSharesDiluted"]) > 0
            and _is_fresh(r.get("_date"))
        ),
        None,
    )
    if w_row is not None:
        shares_date = str(w_row.get("_date") or "")[:10]
        return float(w_row["WeightedAverageSharesDiluted"]), str(w_row.get("filed") or ""), f"WeightedAverageSharesDiluted@{shares_date}"
    return 0.0, "", "missing"


def extract_ttm_flow(rows: list[dict[str, Any]], field: str) -> tuple[Optional[float], Optional[str]]:
    """Extract TTM value from sec_xbrl cumulative flow rows (ordered descending by _date)."""
    usable = [r for r in rows if isinstance(r.get(field), (int, float))]
    if not usable:
        return None, None
    cur = usable[0]
    if cur.get("fp") == "FY":
        return float(cur[field]), cur.get("filed")

    cur_dt = datetime.strptime(str(cur["_date"])[:10], "%Y-%m-%d").date()
    prev_fy = next((r for r in usable if r.get("fp") == "FY" and str(r["_date"])[:10] < str(cur["_date"])[:10]), None)
    if prev_fy is None:
        return None, None
    prev_fy_dt = str(prev_fy["_date"])[:10]

    prev_q = None
    for r in usable:
        if r.get("fp") == "FY":
            continue
        rd_s = str(r["_date"])[:10]
        if rd_s >= prev_fy_dt:
            continue
        rd = datetime.strptime(rd_s, "%Y-%m-%d").date()
        if abs((cur_dt - rd).days - 365) <= 20:
            prev_q = r
            break

    if prev_q is not None:
        val = float(prev_fy[field]) + float(cur[field]) - float(prev_q[field])
        latest_filed = max(str(x or "") for x in (cur.get("filed"), prev_fy.get("filed"), prev_q.get("filed")))
        return val, latest_filed
    return float(prev_fy[field]), prev_fy.get("filed")


def fetch_treasury_10y_csv(year: int, cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    csv_path = cache_dir / f"{year}.csv"
    if csv_path.is_file() and csv_path.stat().st_size > 100:
        return csv_path
    url = (
        f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
        f"daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
        f"&field_tdr_date_value={year}&page&_format=csv"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ai-desk-research/1.0)"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = resp.read()
    csv_path.write_bytes(data)
    return csv_path


def lookup_us10y_as_of(as_of: str, cache_dir: Path) -> tuple[float, str]:
    yr = int(as_of[:4])
    for candidate_yr in (yr, yr - 1):
        csv_path = fetch_treasury_10y_csv(candidate_yr, cache_dir)
        text = csv_path.read_text(encoding="utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        rows: list[tuple[str, float]] = []
        for row in reader:
            d_raw = (row.get("Date") or "").strip()
            y_raw = (row.get("10 Yr") or "").strip()
            if not d_raw or not y_raw:
                continue
            try:
                iso = datetime.strptime(d_raw, "%m/%d/%Y").strftime("%Y-%m-%d")
                y_pct = float(y_raw)
            except ValueError:
                continue
            if iso <= as_of:
                rows.append((iso, y_pct / 100.0))
        if rows:
            rows.sort(key=lambda x: x[0])
            iso, rate = rows[-1]
            return rate, iso
    raise RuntimeError(f"US10Y Treasury yield not found <= {as_of}")
