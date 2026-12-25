#!/usr/bin/env python3
"""独立估值 skill（valuation）最小共享底座 — 仅依赖 ../invest-shared/scripts/。"""
from __future__ import annotations

import os
import sys
from collections import Counter, OrderedDict
from datetime import date, timedelta
from pathlib import Path
import re

_THIS_DIR = Path(__file__).resolve().parent
SKILL_DIR = _THIS_DIR.parent  # .../skills/valuation


def _import_shared_locator():
    """若设置 INVEST_SHARED_HOME 则严格只查该路径；未设置时查 ../invest-shared/scripts。"""
    raw = (os.environ.get("INVEST_SHARED_HOME") or "").strip()
    if raw:
        p = Path(raw).expanduser().resolve()
        candidates = (p, p / "scripts")
    else:
        candidates = (SKILL_DIR.parent / "invest-shared" / "scripts",)
    for cand in candidates:
        if (cand / "shared_locator.py").is_file():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            import shared_locator  # noqa: E402
            return shared_locator
    raise RuntimeError(
        "找不到基础层 invest-shared/scripts/bundle_io.py（缺 shared_locator.py）。\n"
        "请把 invest-shared 与 valuation 装在同一 skills 目录，或用 INVEST_SHARED_HOME 指向 invest-shared 目录。"
    )


_shared_locator = _import_shared_locator()


def shared_scripts_dir() -> Path:
    return _shared_locator.resolve_shared_scripts_dir(SKILL_DIR)


SHARED_SCRIPTS = _shared_locator.require_shared_scripts_dir(SKILL_DIR, skill_name="valuation")
if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))

from bundle_io import (  # noqa: E402,F401
    canonical_period,
    extract_fx_rate,
    load_bundle,
    market_series,
    metric_currency,
    parse_period,
    period_key,
    period_parts,
    prev_year,
    quote_currency,
    resolve_period,
    scale_factor,
    series,
)

_market_base = _shared_locator.load_local_module(SHARED_SCRIPTS / "market_base.py", "invest_shared_market_base")
SUPPORTED_MARKETS = _market_base.SUPPORTED_MARKETS if _market_base is not None else ("cn", "hk", "us")

YI = 1e8

MARKET_SPECS = {
    "cn": {
        "market": "cn",
        "label": "A 股",
        "default_currency": "CNY",
        "g3_main_wacc": 0.09,
        "g3_default_grid": (0.08, 0.09, 0.10),
        "g3_eq_keys": ("parent_equity", "total_equity"),
        "g3_debt_keys": ("interest_bearing_debt", "long_term_debt"),
        "g3_requires_manual_e0": False,
        "g3_requires_fx_to_cny": False,
    },
    "hk": {
        "market": "hk",
        "label": "港股",
        "default_currency": "HKD",
        "g3_main_wacc": 0.085,
        "g3_default_grid": (0.08, 0.085, 0.09),
        "g3_eq_keys": ("total_equity", "parent_equity"),
        "g3_debt_keys": ("long_term_debt", "interest_bearing_debt"),
        "g3_requires_manual_e0": True,
        "g3_requires_fx_to_cny": True,
    },
    "us": {
        "market": "us",
        "label": "美股",
        "default_currency": "USD",
        "g3_main_wacc": 0.09,
        "g3_default_grid": (0.08, 0.09, 0.10),
        "g3_eq_keys": ("parent_equity", "total_equity"),
        "g3_debt_keys": ("interest_bearing_debt", "long_term_debt"),
        "g3_requires_manual_e0": False,
        "g3_requires_fx_to_cny": False,
    },
}


def normalize_market(market: str | None, default: str = "cn") -> str:
    return _market_base.normalize_market(market, default=default)


def get_market_spec(market: str | None) -> dict:
    return _market_base.get_market_spec(
        MARKET_SPECS, market, supported_markets=SUPPORTED_MARKETS
    )


def infer_market_from_code(code: str | None):
    return _market_base.infer_market_from_code(code)


def currency_unit_suffix(ccy: str | None) -> str:
    return _market_base.currency_unit_suffix(ccy)


def fy(bundle, field):
    """{year_int: value} 年报读数（基本单位）。"""
    return {
        int(period_parts(p)[0]): v
        for p, v in series(bundle, field)
        if (period_parts(p) or (0, "", ""))[1] == "FY" and v is not None
    }


def at(bundle, field, period):
    """某期取值（基本单位）；无该期 / null → None。"""
    return dict(series(bundle, field)).get(canonical_period(period) or period) if period else None


def latest(bundle, field):
    """(data_through, value) 最新一期取值；无 → (data_through, None)。"""
    period = (bundle.get("meta") or {}).get("data_through")
    return period, at(bundle, field, period)


def latest_close(bundle):
    """读取包内最新收盘价 → (price, date_or_period, ccy)。"""
    meta = bundle.get("meta") or {}
    qccy = quote_currency(meta)
    through = meta.get("data_through")
    f = (bundle.get("fields") or {}).get("close")
    if isinstance(f, dict) and through:
        vals = f.get("values") or {}
        k = resolve_period(vals, through)
        raw = vals.get(k, {}).get("value") if k else None
        if raw is not None:
            unit = f.get("unit", "")
            ccy_candidates = [c for c in (qccy, meta.get("currency")) if c]
            for c in ccy_candidates:
                try:
                    return float(raw) * scale_factor(unit, c), str(meta.get("as_of") or through), c
                except ValueError:
                    continue
            raise ValueError(f"close 字段 unit {unit!r} 与 currency/quote_currency {ccy_candidates!r} 不匹配")
    ms = market_series(bundle, "close")
    pts = [(d, v) for d, v in ms if v is not None]
    if pts:
        return float(pts[-1][1]), pts[-1][0], (ms.currency or qccy)
    return None, None, qccy


def _row_date(r):
    return str(r.get("EndDate") or r.get("date") or r.get("_date") or "")[:10]


def annual_period_end(rows):
    """识别年报期末 MM-DD：有 12-31 时沿用；否则取出现频次最高的期末月日。"""
    dates = [_row_date(r) for r in rows or []]
    dates = [d for d in dates if len(d) == 10 and d[4] == "-" and d[7] == "-"]
    ends = [d[5:] for d in dates]
    if not ends:
        return None
    if "12-31" in ends:
        return "12-31"
    return Counter(ends).most_common(1)[0][0]


def by_annual(rows):
    """{year_str: row} 年报行索引（自动识别自然年/非自然年财年期末）。同年覆盖取最新。"""
    out = OrderedDict()
    end = annual_period_end(rows)
    if end is None:
        return out
    suffix = "-" + end
    for r in rows or []:
        d = _row_date(r)
        if d.endswith(suffix):
            out[d[:4]] = r
    return out


def year_end_close(bundle, year, window=None):
    """财年末/年末收盘价 → (price, date)；序列里没有该窗 → (None, None)。"""
    ms = market_series(bundle, "close")
    if window is not None:
        s = [
            (d, v)
            for d, v in ms
            if v is not None and d.startswith(str(year)) and window[0] <= d[5:] <= window[1]
        ]
        return (s[-1][1], s[-1][0]) if s else (None, None)

    fye = str((bundle.get("meta") or {}).get("fiscal_year_end") or "").strip()
    if fye and fye != "12-31" and re.fullmatch(r"\d{2}-\d{2}", fye):
        try:
            anchor = date(int(year), int(fye[:2]), int(fye[3:]))
            lo = (anchor - timedelta(days=16)).isoformat()
            hi = (anchor + timedelta(days=5)).isoformat()
            s = [(d, v) for d, v in ms if v is not None and lo <= d <= hi]
            return (s[-1][1], s[-1][0]) if s else (None, None)
        except ValueError:
            pass

    s = [
        (d, v)
        for d, v in ms
        if v is not None and d.startswith(str(year)) and "12-15" <= d[5:] <= "12-31"
    ]
    return (s[-1][1], s[-1][0]) if s else (None, None)
