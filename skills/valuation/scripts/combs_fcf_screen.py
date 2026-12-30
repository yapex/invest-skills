#!/usr/bin/env python3
"""Dual-bucket Buffett/Combs 15x normalized operating FCF screener (zero LLM tokens).

Classifies companies into three deterministic buckets using pure-financial rules:
  - BUCKET_A_STRIKE: passes all asymmetric financial red lights + intact moat + price <= fair buy line
  - BUCKET_B_WATCH:  passes all asymmetric financial red lights + intact moat + price > fair buy line
  - REJECTED:        triggers one or more financial/insurer/moat/growth red lights

Optionally plans or applies safe monotonic sync into a `tracking.json` watchlist config
(dry-run by default; mutates only with `--apply-tracking`).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import statistics
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import _val_common as vc  # noqa: E402
import dcf_scenario  # noqa: E402

FIN_ZH_RE = re.compile(
    r"银行|銀行|保险|保險|医保|醫保|医疗保险|醫療保險|证券|證券|金融|信托|信託|期货|期貨|人寿|人壽|财险|產險|产险|金控"
)
FIN_EN_RE = re.compile(
    r"\b(?:bank|banks|banking|bancorp|insurance|assurance|insurer|reinsurance|securities|brokerage|"
    r"financial|financials|exchange|trust|life|managed\s+health\s+care|health\s+care\s+plans?|"
    r"consumer\s+finance|capital\s+markets|mortgage\s+reits?|thrifts)\b",
    re.IGNORECASE,
)

ACTION_HEAVY_12X = "重仓击球线(康姆斯12x)"
ACTION_FAIR_CAP = "合理建仓线(康姆斯上限)"
STATUS_RANK = {"healthy": 0, "leading": 1, "triggered": 2}
MARKET_LABEL_CN = {"cn": "A股", "hk": "港股", "us": "美股"}


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _cagr(start_v: float, end_v: float, years: int) -> Optional[float]:
    if years <= 0 or start_v <= 0.0 or end_v <= 0.0:
        return None
    return (end_v / start_v) ** (1.0 / years) - 1.0


def _is_financial_or_insurer(*, company: str = "", industry: str = "", sector: str = "", sub_industry: str = "") -> bool:
    for text in (industry, sector, sub_industry, company):
        if not text:
            continue
        if FIN_ZH_RE.search(text) or FIN_EN_RE.search(text):
            return True
    return False


def _norm_fy_history(fy_history: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for r in fy_history or ():
        if not isinstance(r, Mapping) or r.get("fy") is None:
            continue
        rev = float(r.get("revenue") or 0.0)
        ni = float(r.get("net_income") or 0.0)
        op = float(r.get("operating_profit") or 0.0)
        ocf = float(r["ocf"]) if r.get("ocf") is not None else ni
        cap = abs(float(r["capex"])) if r.get("capex") is not None else 0.0
        fcf = float(r["fcf"]) if r.get("fcf") is not None else (ocf - cap)
        eq = float(r.get("equity") or 0.0)
        debt = float(r.get("total_debt") or 0.0)
        cash = float(r.get("broad_cash") or 0.0)
        sh_norm = float(r.get("shares_norm") or 0.0)
        op_reported = bool(r["op_reported"]) if "op_reported" in r else not (op == 0.0 and abs(ni) > 1e-9)
        rows.append({
            "fy": int(r["fy"]),
            "revenue": rev,
            "operating_profit": op,
            "op_reported": op_reported,
            "net_income": ni,
            "ocf": ocf,
            "capex": cap,
            "fcf": fcf,
            "equity": eq,
            "total_debt": debt,
            "broad_cash": cash,
            "shares_norm": sh_norm,
            "gross_profit": r.get("gross_profit"),
            "accounts_receivable": r.get("accounts_receivable"),
            "inventories": r.get("inventories"),
            "fixed_assets": r.get("fixed_assets"),
        })
    rows.sort(key=lambda x: x["fy"])
    return rows


def _period_ord_key(period_str: Optional[str]) -> tuple[int, int]:
    if not period_str:
        return (0, 0)
    canon = vc.canonical_period(period_str) or ""
    parts = vc.period_parts(canon)
    if parts:
        yr, suf, _ = parts
        ord_v = {"FY": 5, "Q4": 4, "H2": 4, "Q3": 3, "Q2": 2, "H1": 2, "Q1": 1}.get(suf, 0)
        return (int(yr), ord_v)
    m = re.search(r"(20\d{2})", str(period_str))
    yr = int(m.group(1)) if m else 0
    low = str(period_str).lower()
    if "q3" in low:
        return (yr, 3)
    if "h1" in low or "q2" in low:
        return (yr, 2)
    if "q1" in low:
        return (yr, 1)
    return (yr, 5 if "fy" in low else 0)


def _series_map_yi(bundle: Mapping[str, Any], field: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for p, v in vc.series(bundle, field):
        if isinstance(v, (int, float)):
            cp = vc.canonical_period(p) or p
            out[cp] = float(v) / vc.YI
    return out


def _pick_first_map_yi(bundle: Mapping[str, Any], candidates: Sequence[str]) -> dict[str, float]:
    merged: dict[str, float] = {}
    for f in reversed(candidates):
        merged.update(_series_map_yi(bundle, f))
    return merged


def _latest_bal(mp: Mapping[str, float], target_p: str, fallback_fy: Optional[int]) -> Optional[float]:
    if target_p in mp:
        return mp[target_p]
    if fallback_fy is not None and f"FY{fallback_fy}" in mp:
        return mp[f"FY{fallback_fy}"]
    if mp:
        best_k = max(mp.keys(), key=_period_ord_key)
        return mp[best_k]
    return None


def _compute_ttm_yi(
    mp: Mapping[str, float],
    target_p: str,
    last_fy: Optional[int],
) -> Optional[float]:
    parts = vc.period_parts(vc.canonical_period(target_p) or target_p)
    if parts:
        yr, suf, _ = parts
        canon = vc.canonical_period(target_p) or target_p
        if suf == "FY" and canon in mp:
            return mp[canon]
        if suf in ("Q1", "Q2", "H1", "Q3"):
            prev_p = vc.canonical_period(vc.prev_year(canon) or "")
            prev_fy = f"FY{int(yr) - 1}"
            if canon in mp and prev_p and prev_p in mp and prev_fy in mp:
                return mp[prev_fy] + mp[canon] - mp[prev_p]
    if last_fy is not None and f"FY{last_fy}" in mp:
        return mp[f"FY{last_fy}"]
    return None


def _extract_bundle_fx_to_rep(bundle: Mapping[str, Any], fx_override: Optional[float] = None) -> tuple[float, str, str]:
    meta = bundle.get("meta") or {}
    mkt = vc.normalize_market(meta.get("market"))
    ccy = str(meta.get("currency") or vc.get_market_spec(mkt)["default_currency"]).strip().upper()
    qccy = str(vc.quote_currency(meta) or ccy).strip().upper()
    if qccy == ccy:
        return 1.0, ccy, qccy
    if fx_override is not None and fx_override > 0.0:
        return float(fx_override), ccy, qccy
    fx_val = vc.extract_fx_rate(bundle)
    if isinstance(fx_val, (int, float)) and float(fx_val) > 0.0:
        return float(fx_val), ccy, qccy
    ms_fx = vc.market_series(bundle, "fx_rate")
    pts = [(d, v) for d, v in ms_fx if isinstance(v, (int, float)) and float(v) > 0.0]
    if pts:
        return float(pts[-1][1]), ccy, qccy
    return 1.0, ccy, qccy


def _supp_to_yi(raw_val: Any, unit_str: Optional[str]) -> Optional[float]:
    if raw_val is None or isinstance(raw_val, bool):
        return None
    try:
        v = float(raw_val)
    except (TypeError, ValueError):
        return None
    u = str(unit_str or "").strip().lower()
    if u.endswith("_mn"):
        return v / 100.0
    if u.endswith("_k"):
        return v / 1e5
    return v / vc.YI


def _load_sibling_fin_sub_supplemental(
    bundle_path: Optional[Path] = None,
    manifest_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Locate fin_sub_supplemental from explicit manifest_path or sibling manifest files."""
    candidates: list[Path] = []
    if manifest_path is not None:
        candidates.append(Path(manifest_path).expanduser())
    if bundle_path is not None:
        bp = Path(bundle_path).expanduser()
        stem = bp.stem
        candidates.append(bp.parent / f"{stem}_manifest.json")
        if stem.endswith("_bundle"):
            candidates.append(bp.parent / f"{stem[:-7]}_manifest.json")
        candidates.append(bp.parent / "bundle_manifest.json")
        candidates.append(bp.parent / "manifest.json")
    seen: set[Path] = set()
    for cp in candidates:
        if cp in seen or not cp.is_file():
            continue
        seen.add(cp)
        try:
            doc = json.loads(cp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and isinstance(doc.get("fin_sub_supplemental"), dict) and doc["fin_sub_supplemental"]:
            return doc["fin_sub_supplemental"]
    return None


def _fin_sub_period_adj(
    fin_sub: Mapping[str, Any],
    period_key: str,
) -> Optional[tuple[float, float, Optional[float]]]:
    """Return (net_lending_yi, lending_funds_yi, absorbed_deposits_yi) for period_key if lending_funds exists."""
    rec = fin_sub.get(period_key)
    if not isinstance(rec, Mapping):
        cp = vc.canonical_period(period_key) or period_key
        rec = fin_sub.get(cp)
    if not isinstance(rec, Mapping):
        return None
    lending_yi = _supp_to_yi(rec.get("lending_funds"), rec.get("unit"))
    if lending_yi is None:
        return None
    absorbed_yi = _supp_to_yi(rec.get("absorbed_deposits"), rec.get("unit"))
    net_yi = max(0.0, lending_yi - (absorbed_yi if absorbed_yi is not None else 0.0))
    return (
        round(net_yi, 4),
        round(lending_yi, 4),
        round(absorbed_yi, 4) if absorbed_yi is not None else None,
    )


def bundle_to_v2_checkpoint(
    bundle: Mapping[str, Any],
    *,
    rf_10y: float = 0.03,
    shares_override_yi: Optional[float] = None,
    fin_sub_supplemental: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Convert a standard bundle dict (units normalized to 亿 report currency / 亿股) into a checkpoint."""
    meta = bundle.get("meta") or {}
    mkt = vc.normalize_market(meta.get("market"))
    rev_priority = ("operating_revenue", "total_revenue") if mkt == "cn" else ("total_revenue", "operating_revenue")
    rev_mp = _pick_first_map_yi(bundle, rev_priority)
    op_mp = _series_map_yi(bundle, "operating_profit")
    ni_mp = _pick_first_map_yi(bundle, ("parent_net_profit", "net_profit"))
    ocf_mp = _series_map_yi(bundle, "operating_cash_flow")
    cap_mp = _series_map_yi(bundle, "capital_expenditure")
    eq_mp = _pick_first_map_yi(bundle, ("total_equity", "parent_equity"))
    ta_mp = _series_map_yi(bundle, "total_assets")
    tl_mp = _series_map_yi(bundle, "total_liabilities")
    ca_mp = _series_map_yi(bundle, "current_assets")
    cl_mp = _series_map_yi(bundle, "current_liabilities")
    cash_mp = _series_map_yi(bundle, "cash_and_equivalents")
    td_mp = _series_map_yi(bundle, "term_deposits")
    ibd_mp = _series_map_yi(bundle, "interest_bearing_debt")
    st_mp = _series_map_yi(bundle, "short_term_debt")
    lt_mp = _series_map_yi(bundle, "long_term_debt")
    due1y_mp = _series_map_yi(bundle, "non_current_liabilities_due_1y")
    bond_mp = _series_map_yi(bundle, "bond_payable")
    int_mp = _series_map_yi(bundle, "interest_expense")
    gw_mp = _series_map_yi(bundle, "goodwill")
    intang_mp = _series_map_yi(bundle, "intangible_assets")
    fa_mp = _series_map_yi(bundle, "fixed_assets")
    ar_mp = _series_map_yi(bundle, "accounts_receivable")
    inv_mp = _series_map_yi(bundle, "inventory")
    or_mp = _series_map_yi(bundle, "other_receivables")
    gp_mp = _series_map_yi(bundle, "gross_profit")
    div_mp = _series_map_yi(bundle, "dividends_paid")
    bb_mp = _series_map_yi(bundle, "buyback_paid")
    sh_mp = _series_map_yi(bundle, "total_shares")
    sh_wa_mp = _series_map_yi(bundle, "weighted_avg_shares")

    def _debt_at(pk: str) -> float:
        if pk in ibd_mp:
            return max(0.0, ibd_mp[pk])
        return max(0.0, st_mp.get(pk, 0.0) + lt_mp.get(pk, 0.0) + due1y_mp.get(pk, 0.0) + bond_mp.get(pk, 0.0))

    fy_years: set[int] = set()
    for mp in (rev_mp, ni_mp, ocf_mp):
        for p in mp:
            parts = vc.period_parts(p)
            if parts and parts[1] == "FY":
                fy_years.add(int(parts[0]))
    sorted_fys = sorted(fy_years)
    last_fy = sorted_fys[-1] if sorted_fys else None

    fin_sub = fin_sub_supplemental if isinstance(fin_sub_supplemental, Mapping) else {}
    fy_history: list[dict[str, Any]] = []
    for y in sorted_fys:
        pk = f"FY{y}"
        rev = rev_mp.get(pk, 0.0)
        ni = ni_mp.get(pk, 0.0)
        has_op = pk in op_mp
        op = op_mp.get(pk, 0.0)
        ocf = ocf_mp.get(pk, ni)
        cap = abs(cap_mp.get(pk, 0.0))
        fcf = ocf - cap
        cash_y = cash_mp.get(pk, 0.0) + td_mp.get(pk, 0.0)
        fs_y = _fin_sub_period_adj(fin_sub, pk) if fin_sub else None
        if fs_y is not None:
            cash_y += fs_y[0]
        sh_y = sh_mp.get(pk) if pk in sh_mp else sh_wa_mp.get(pk, 0.0)
        fy_history.append({
            "fy": y,
            "revenue": rev,
            "operating_profit": op,
            "op_reported": has_op,
            "net_income": ni,
            "ocf": ocf,
            "capex": cap,
            "fcf": fcf,
            "equity": eq_mp.get(pk, 0.0),
            "total_debt": _debt_at(pk),
            "broad_cash": cash_y,
            "shares_norm": sh_y or 0.0,
            "gross_profit": gp_mp.get(pk),
            "accounts_receivable": ar_mp.get(pk),
            "inventories": inv_mp.get(pk),
            "fixed_assets": fa_mp.get(pk),
        })

    target_p = vc.canonical_period(str(meta.get("data_through") or "")) or (f"FY{last_fy}" if last_fy else "")
    ttm_rev = _compute_ttm_yi(rev_mp, target_p, last_fy) or (fy_history[-1]["revenue"] if fy_history else 0.0)
    ttm_op = _compute_ttm_yi(op_mp, target_p, last_fy)
    if ttm_op is None:
        ttm_op = fy_history[-1]["operating_profit"] if fy_history else 0.0
    ttm_ni = _compute_ttm_yi(ni_mp, target_p, last_fy)
    if ttm_ni is None:
        ttm_ni = fy_history[-1]["net_income"] if fy_history else 0.0
    ttm_ocf = _compute_ttm_yi(ocf_mp, target_p, last_fy)
    if ttm_ocf is None:
        ttm_ocf = fy_history[-1]["ocf"] if fy_history else 0.0
    ttm_cap = abs(_compute_ttm_yi(cap_mp, target_p, last_fy) or 0.0)
    ttm_fcf = ttm_ocf - ttm_cap
    ttm_int = abs(_compute_ttm_yi(int_mp, target_p, last_fy) or 0.0)
    ttm_div = max(0.0, abs(_compute_ttm_yi(div_mp, target_p, last_fy) or 0.0))
    ttm_bb = max(0.0, abs(_compute_ttm_yi(bb_mp, target_p, last_fy) or 0.0))

    if shares_override_yi is not None and shares_override_yi > 0.0:
        total_shares = float(shares_override_yi)
    else:
        total_shares = _latest_bal(sh_mp, target_p, last_fy) or _latest_bal(sh_wa_mp, target_p, last_fy) or 0.0

    bal_key = target_p if target_p in cash_mp else (f"FY{last_fy}" if last_fy and f"FY{last_fy}" in cash_mp else target_p)
    st_inv = _latest_bal(td_mp, target_p, last_fy) or 0.0
    fin_sub_cash_adj: Optional[dict[str, Any]] = None
    if fin_sub:
        fs_cur = _fin_sub_period_adj(fin_sub, bal_key) or _fin_sub_period_adj(fin_sub, target_p)
        if fs_cur is None and last_fy is not None:
            fs_cur = _fin_sub_period_adj(fin_sub, f"FY{last_fy}")
        if fs_cur is not None:
            st_inv += fs_cur[0]
            fin_sub_cash_adj = {
                "net_lending_yi": fs_cur[0],
                "lending_funds_yi": fs_cur[1],
                "absorbed_deposits_yi": fs_cur[2],
            }
    if target_p in ibd_mp or (last_fy and f"FY{last_fy}" in ibd_mp):
        tot_debt: Optional[float] = _latest_bal(ibd_mp, target_p, last_fy)
    else:
        tot_debt = _debt_at(bal_key)

    return {
        "filed_date": str(meta.get("as_of") or ""),
        "period_end": str(meta.get("period_end") or ""),
        "rf_10y": float(rf_10y),
        "fin_sub_cash_adj": fin_sub_cash_adj,
        "fy_history": fy_history,
        "financials": {
            "total_shares": total_shares,
            "ttm_revenue": ttm_rev,
            "ttm_operating_profit": ttm_op,
            "ttm_net_income": ttm_ni,
            "ttm_ocf": ttm_ocf,
            "ttm_capex": ttm_cap,
            "ttm_fcf": ttm_fcf,
            "ttm_interest_expense": ttm_int,
            "ttm_dividends": ttm_div,
            "ttm_buybacks": ttm_bb,
            "cash_and_equivalents": _latest_bal(cash_mp, target_p, last_fy) or 0.0,
            "short_term_investments": st_inv,
            "long_term_marketable_securities": 0.0,
            "cash_includes_st": False,
            "short_term_debt": _latest_bal(st_mp, target_p, last_fy) or 0.0,
            "long_term_debt": _latest_bal(lt_mp, target_p, last_fy) or 0.0,
            "total_debt": tot_debt,
            "current_assets": _latest_bal(ca_mp, target_p, last_fy) or 0.0,
            "current_liabilities": _latest_bal(cl_mp, target_p, last_fy) or 0.0,
            "total_assets": _latest_bal(ta_mp, target_p, last_fy) or 0.0,
            "total_liabilities": _latest_bal(tl_mp, target_p, last_fy) or 0.0,
            "total_equity": _latest_bal(eq_mp, target_p, last_fy) or 0.0,
            "goodwill": _latest_bal(gw_mp, target_p, last_fy) or 0.0,
            "intangibles": _latest_bal(intang_mp, target_p, last_fy) or 0.0,
            "fixed_assets": _latest_bal(fa_mp, target_p, last_fy),
            "accounts_receivable": _latest_bal(ar_mp, target_p, last_fy),
            "inventories": _latest_bal(inv_mp, target_p, last_fy),
            "other_receivables": _latest_bal(or_mp, target_p, last_fy),
        },
    }


def evaluate_combs_15x_checkpoint(
    checkpoint: Mapping[str, Any],
    *,
    rf_10y: Optional[float] = None,
    company: str = "",
    industry: str = "",
    sector: str = "",
    sub_industry: str = "",
) -> dict[str, Any]:
    """Run exact V2.6.2 Combs 15x normalized operating FCF evaluation on one checkpoint."""
    fin = checkpoint.get("financials") or {}
    rf = float(rf_10y if rf_10y is not None else (checkpoint.get("rf_10y") or 0.03))
    hist_all = _norm_fy_history(checkpoint.get("fy_history") or [])
    win = hist_all[-10:]

    shares = float(fin.get("total_shares") or 0.0)
    ttm_rev = float(fin.get("ttm_revenue") or (win[-1]["revenue"] if win else 0.0))
    ttm_op = float(fin.get("ttm_operating_profit") or (win[-1]["operating_profit"] if win else 0.0))
    ttm_ni = float(fin.get("ttm_net_income") or (win[-1]["net_income"] if win else 0.0))
    ttm_int = abs(float(fin.get("ttm_interest_expense") or 0.0))
    ttm_bb = max(0.0, float(fin.get("ttm_buybacks") or 0.0))

    if fin.get("ttm_fcf") is not None:
        ttm_fcf = float(fin["ttm_fcf"])
    elif fin.get("ttm_ocf") is not None:
        ttm_fcf = float(fin["ttm_ocf"]) - abs(float(fin.get("ttm_capex") or 0.0))
    else:
        ttm_fcf = win[-1]["fcf"] if win else 0.0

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
        revenue=ttm_rev,
        rf_10y=rf,
    )
    broad_cash = float(nc["broad_cash"])
    total_debt = float(nc["total_debt"])
    excess_gross = float(nc["excess_gross"])
    excess_conserv = float(nc["excess_conserv"])
    net_debt = max(0.0, total_debt - broad_cash)
    lt_inv_conserv = 0.70 * max(0.0, float(fin.get("long_term_investments") or 0.0))
    nfa_conserv = excess_conserv + lt_inv_conserv

    total_assets = float(fin.get("total_assets") or 0.0)
    total_liabilities = float(fin.get("total_liabilities") or 0.0)
    total_equity = float(fin.get("total_equity") or 0.0)
    current_assets = float(fin.get("current_assets") or 0.0)
    goodwill = max(0.0, float(fin.get("goodwill") or 0.0))
    intangibles = max(0.0, float(fin.get("intangibles") or 0.0))
    gw_intang = goodwill + intangibles
    fa_val = fin.get("fixed_assets")
    fa_to_rev = (float(fa_val) / ttm_rev) if (isinstance(fa_val, (int, float)) and ttm_rev > 0.0) else None

    sum_ni = sum(r["net_income"] for r in win)
    sum_ocf = sum(r["ocf"] for r in win)
    sum_capex = sum(r["capex"] for r in win)
    sum_fcf = sum(r["fcf"] for r in win)
    neg_fcf_years = sum(1 for r in win if r["fcf"] <= 0.0)
    recent_neg_fcf = sum(1 for r in win[-5:] if r["fcf"] <= 0.0)
    fcf_3y = statistics.median([r["fcf"] for r in win[-3:]]) if win else ttm_fcf
    fcf_med_full = statistics.median([r["fcf"] for r in win]) if win else ttm_fcf
    rev_med_full = statistics.median([r["revenue"] for r in win]) if win else ttm_rev
    fcf_to_ni = (sum_fcf / sum_ni) if sum_ni > 0.0 else -1.0
    capex_to_ocf = (sum_capex / sum_ocf) if sum_ocf > 0.0 else 99.0
    net_debt_to_fcf = (net_debt / fcf_3y) if (net_debt > 0.0 and fcf_3y > 0.0) else (99.0 if net_debt > 0.0 else 0.0)

    roics: list[float] = []
    for r in win:
        ic_y = max(r["equity"] + r["total_debt"] - r["broad_cash"], abs(r["equity"]) * 0.25, r["revenue"] * 0.06, 1e-4)
        roics.append(r["fcf"] / ic_y)
    median_fcf_roic = float(statistics.median(roics)) if roics else 0.0

    span_n = max(1, len(win) - 1)
    rev_cagr = _cagr(win[0]["revenue"], win[-1]["revenue"], span_n) if len(win) >= 2 else None
    fcf_cagr = _cagr(win[0]["fcf"], win[-1]["fcf"], span_n) if len(win) >= 2 else None

    red_flags: list[str] = []
    if _is_financial_or_insurer(company=company, industry=industry, sector=sector, sub_industry=sub_industry):
        red_flags.append("RED_FINANCIAL_OR_INSURER")
    if len(hist_all) < 8:
        red_flags.append("RED_UNPROVEN")

    sum_rev = sum(r["revenue"] for r in win)
    custodial_cash_machine = (
        net_debt <= 0.0
        and ttm_rev > 0.0
        and total_debt <= 0.15 * ttm_rev
        and (ttm_fcf / ttm_rev >= 0.30)
        and sum_rev > 0.0
        and (sum_fcf / sum_rev >= 0.25)
    )
    heavy_liab_slow_turn = (
        total_assets > 0.0
        and (total_liabilities / total_assets > 0.78)
        and not custodial_cash_machine
        and (
            ttm_rev <= 0.0
            or (
                (total_liabilities / ttm_rev > 2.8)
                and (max(0.0, current_assets - broad_cash) / ttm_rev > 1.5)
            )
        )
    )
    fragile_debt_net = False
    if net_debt > 0.0:
        stressed_int = max(ttm_int, total_debt * (max(0.0, rf) + 0.025))
        coverage_base = max(fcf_3y + ttm_int, ttm_op, 0.0)
        nd_limit = 2.8 if (median_fcf_roic >= 0.25 and ttm_fcf >= 0.95 * fcf_3y) else 2.5
        high_nd = fcf_3y <= 0.0 or (net_debt / fcf_3y > nd_limit)
        high_int = coverage_base <= 0.0 or (stressed_int > 0.35 * coverage_base)
        high_lev_assets = (
            total_assets > 0.0
            and (total_liabilities / total_assets > 0.78)
            and (fcf_3y <= 0.0 or net_debt / fcf_3y > 2.0)
            and (median_fcf_roic < 0.20 or ttm_fcf < 0.95 * fcf_3y)
        )
        goodwill_bomb = (
            total_equity > 0.0
            and gw_intang > 0.85 * total_equity
            and (fcf_3y <= 0.0 or net_debt / fcf_3y > 2.0)
            and (fcf_3y <= 0.0 or gw_intang > 4.0 * fcf_3y or median_fcf_roic < 0.20)
        )
        fragile_debt_net = high_nd or high_int or high_lev_assets or goodwill_bomb
    if heavy_liab_slow_turn or fragile_debt_net:
        red_flags.append("RED_FRAGILE_DEBT")

    if total_assets > 0.0 and net_debt > 0.0:
        base_cov = max(ttm_op, ttm_ni, 1e-6)
        if (broad_cash / total_assets >= 0.15) and (total_debt >= 0.70 * broad_cash) and (ttm_int / base_cov > 0.20):
            red_flags.append("RED_CASH_DEBT_MISMATCH")

    or_trap_triggered = False
    if total_assets > 0.0 and ttm_rev > 0.0:
        or_val = fin.get("other_receivables")
        if isinstance(or_val, (int, float)) and (float(or_val) / total_assets > 0.08):
            red_flags.append("RED_WORKING_CAPITAL_TRAP")
            or_trap_triggered = True
        else:
            ar_now = fin.get("accounts_receivable")
            inv_now = fin.get("inventories")
            custodial_clearing_ar = custodial_cash_machine and float(inv_now or 0.0) <= 0.02 * ttm_rev
            if not custodial_clearing_ar and (isinstance(ar_now, (int, float)) or isinstance(inv_now, (int, float))):
                wc_now = (float(ar_now or 0.0) + float(inv_now or 0.0)) / ttm_rev
                hist_wc = [
                    (float(r["accounts_receivable"] or 0.0) + float(r["inventories"] or 0.0)) / r["revenue"]
                    for r in win[:-1]
                    if r["revenue"] > 0.0 and (r["accounts_receivable"] is not None or r["inventories"] is not None)
                ]
                if len(hist_wc) >= 3:
                    med_wc = statistics.median(hist_wc)
                    if med_wc > 0.0 and wc_now >= 1.35 * med_wc and wc_now >= 0.20 and ttm_fcf < 0.65 * max(ttm_ni, 1e-6):
                        red_flags.append("RED_WORKING_CAPITAL_TRAP")

    if gw_intang > 0.0:
        gw_pay = (gw_intang / fcf_med_full) if fcf_med_full > 0.0 else 99.0
        if gw_pay > 8.5 and (median_fcf_roic < 0.22 or net_debt > 0.0):
            red_flags.append("RED_GOODWILL_BLOAT")
        elif total_equity > 0.0 and (gw_intang / total_equity > 0.80):
            rev_5y_chg = ((win[-1]["revenue"] / win[-6]["revenue"] - 1.0) if (len(win) >= 6 and win[-6]["revenue"] > 0.0) else 0.0)
            nd_gw_pay = ((gw_intang + net_debt) / fcf_med_full) if fcf_med_full > 0.0 else 99.0
            if rev_5y_chg <= 0.0 or (nd_gw_pay > 6.5 and median_fcf_roic < 0.22):
                red_flags.append("RED_GOODWILL_BLOAT")

    if win:
        op_margin = (
            (ttm_op / ttm_rev)
            if (ttm_rev > 0.0 and ttm_op > 0.0)
            else (
                sum(r["operating_profit"] for r in win[-3:])
                / max(1e-6, sum(r["revenue"] for r in win[-3:]))
            )
        )
        self_funded_expansion = (
            fcf_to_ni >= 0.45
            and neg_fcf_years == 0
            and net_debt <= 0.0
            and median_fcf_roic >= 0.12
            and capex_to_ocf <= 0.58
            and (rev_cagr is not None and rev_cagr >= 0.08)
        )
        ocf_to_ni = (sum_ocf / sum_ni) if sum_ni > 0.0 else 0.0
        fa_ok_cc = True if fa_to_rev is None else (fa_to_rev <= 0.95)
        cash_cow_high_da = (
            ocf_to_ni >= 2.10
            and fcf_to_ni >= 0.60
            and (net_debt <= 0.0 or (fcf_3y > 0.0 and net_debt / fcf_3y <= 1.0))
            and op_margin >= 0.14
            and capex_to_ocf <= 0.72
            and recent_neg_fcf <= 1
            and ttm_fcf > 0.0
            and fcf_3y > 0.0
            and median_fcf_roic >= 0.085
            and fa_ok_cc
        )
        wc_timing_strong_cum_fcf = (
            fcf_to_ni >= 0.90
            and net_debt <= 0.0
            and capex_to_ocf <= 0.35
            and fcf_3y > 0.0
            and ttm_fcf > 0.0
            and neg_fcf_years <= 3
            and recent_neg_fcf <= 2
        )
        eff_cap_limit = 0.72 if cash_cow_high_da else 0.60
        eff_roic_min = 0.085 if cash_cow_high_da else 0.10
        too_many_neg_fcf = (
            False
            if wc_timing_strong_cum_fcf
            else (
                recent_neg_fcf >= 2
                or neg_fcf_years >= 3
                or (neg_fcf_years >= 2 and fcf_to_ni < 0.80)
            )
        )
        roll3_fail = (
            (not wc_timing_strong_cum_fcf)
            and len(win) >= 3
            and any((win[i]["fcf"] + win[i + 1]["fcf"] + win[i + 2]["fcf"]) <= 0.0 for i in range(len(win) - 2))
        )
        if (
            sum_ni <= 0.0
            or sum_fcf <= 0.0
            or (fcf_to_ni < 0.55 and not self_funded_expansion)
            or sum_ocf <= 0.0
            or capex_to_ocf > eff_cap_limit
            or too_many_neg_fcf
            or median_fcf_roic < eff_roic_min
            or roll3_fail
        ):
            red_flags.append("RED_POOR_FCF")

    pk_rev = pk_op = pk_ni = pk_fcf = 0.0
    severe_ni_years = 0
    cyclical_crash = False
    margins_y: list[float] = []
    fcf_ms_y: list[float] = []
    prev_op_m: Optional[float] = None
    prev_fcf_m: Optional[float] = None
    for r in win:
        rv = r["revenue"]
        m_cur = (
            (r["operating_profit"] / rv)
            if (r["op_reported"] and rv > 0.0 and r["operating_profit"] != 0.0)
            else ((r["net_income"] / rv) if rv > 0.0 else 0.0)
        )
        fm_cur = (r["fcf"] / rv) if rv > 0.0 else 0.0
        if rv > 0.0:
            margins_y.append(m_cur)
            fcf_ms_y.append(fm_cur)
        if prev_op_m is not None and prev_fcf_m is not None:
            if prev_op_m > 0.05 and m_cur < 0.65 * prev_op_m and prev_fcf_m > 0.02 and fm_cur < 0.60 * prev_fcf_m:
                cyclical_crash = True
                break
        prev_op_m, prev_fcf_m = m_cur, fm_cur

        rev_drop = pk_rev > 0.0 and r["revenue"] < 0.70 * pk_rev
        op_loss = r["op_reported"] and pk_op > 0.0 and r["operating_profit"] <= 0.0
        ni_loss = pk_ni > 0.0 and r["net_income"] <= 0.0
        core_profit_collapse = (
            (r["operating_profit"] < 0.45 * pk_op)
            if (r["op_reported"] and pk_op > 0.0)
            else (pk_ni > 0.0 and r["net_income"] < 0.45 * pk_ni)
        )
        profit_and_fcf_collapse = core_profit_collapse and (pk_fcf > 0.0 and r["fcf"] < 0.60 * pk_fcf)
        if pk_ni > 0.0 and r["net_income"] < 0.40 * pk_ni and (pk_fcf <= 0.0 or r["fcf"] < 0.75 * pk_fcf):
            severe_ni_years += 1
        if rev_drop or ni_loss or op_loss or profit_and_fcf_collapse or severe_ni_years >= 2:
            cyclical_crash = True
            break
        pk_rev = max(pk_rev, r["revenue"])
        if r["op_reported"]:
            pk_op = max(pk_op, r["operating_profit"])
        pk_ni = max(pk_ni, r["net_income"])
        pk_fcf = max(pk_fcf, r["fcf"])
    if not cyclical_crash and win:
        if any(r["net_income"] <= 0.0 or (r["op_reported"] and r["operating_profit"] < 0.0) for r in win):
            cyclical_crash = True
    if not cyclical_crash and pk_ni > 0.0 and pk_rev > 0.0:
        ttm_core_loss = (ttm_ni <= 0.0) and (ttm_op <= 0.0 or ttm_fcf <= 0.0)
        ttm_rev_collapse = (ttm_rev > 0.0 and ttm_rev < 0.65 * pk_rev) and (pk_fcf > 0.0 and ttm_fcf < 0.60 * pk_fcf)
        if ttm_core_loss or ttm_rev_collapse:
            cyclical_crash = True
    if not cyclical_crash and len(margins_y) >= 6:
        pk_m = max(margins_y[:-2])
        med_last3_m = statistics.median(margins_y[-3:])
        if pk_m > 0.0 and med_last3_m < 0.70 * pk_m and (pk_m - med_last3_m) >= 0.03:
            cyclical_crash = True
    if not cyclical_crash and len(fcf_ms_y) >= 6 and fa_to_rev is not None and fa_to_rev >= 0.30:
        pos_fms = [x for x in fcf_ms_y if x > 0.0]
        if len(pos_fms) >= 5 and max(pos_fms) > 2.3 * min(pos_fms):
            for i in range(1, len(fcf_ms_y)):
                pk_fm = max(fcf_ms_y[:i])
                if pk_fm > 0.05 and fcf_ms_y[i] < 0.58 * pk_fm:
                    cyclical_crash = True
                    break
    if cyclical_crash:
        red_flags.append("RED_CYCLICAL_OR_BLIND_BOX")

    if len(win) >= 6:
        revs_10 = [r["revenue"] for r in win]
        pk_r8 = max(revs_10[-8:]) if len(revs_10) >= 8 else max(revs_10)
        down5 = sum(1 for i in range(max(1, len(revs_10) - 5), len(revs_10)) if revs_10[i] < revs_10[i - 1])
        fcf_first3 = statistics.median([r["fcf"] for r in win[:3]])
        is_refranchising = (
            len(margins_y) >= 6
            and (statistics.median(margins_y[-2:]) >= statistics.median(margins_y[:3]) + 0.05)
            and (fcf_first3 > 0.0 and fcf_3y >= 1.05 * fcf_first3)
        )
        if ((pk_r8 > 0.0 and ttm_rev < 0.90 * pk_r8) or (down5 > 3)) and not is_refranchising:
            red_flags.append("RED_CHRONIC_DECAY")

    peak_5y_rev = max((r["revenue"] for r in hist_all[-5:]), default=0.0)
    peak_5y_fcf = max((r["fcf"] for r in hist_all[-5:]), default=0.0)
    fcf_power_samples = [r["fcf"] for r in win[-2:]] + [ttm_fcf]
    cur_fcf_power = float(statistics.median(fcf_power_samples)) if fcf_power_samples else ttm_fcf

    op_recovering_net_cash = (
        net_debt <= 0.0
        and ttm_fcf > 0.0
        and len(win) >= 2
        and win[-2]["operating_profit"] > 0.0
        and ttm_op >= win[-2]["operating_profit"]
        and ttm_rev >= 0.95 * win[-2]["revenue"]
    )
    broken_shrink = (
        peak_5y_rev > 0.0
        and ttm_rev < 0.85 * peak_5y_rev
        and peak_5y_fcf > 0.0
        and cur_fcf_power < 0.78 * peak_5y_fcf
        and not op_recovering_net_cash
    )
    broken_debt = net_debt > 0.0 and (fcf_3y <= 0.0 or net_debt / fcf_3y > 4.5)
    broken_neg_fcf = ttm_fcf <= 0.0 and len(win) >= 1 and win[-1]["fcf"] <= 0.0
    wc_timing_only = (
        net_debt <= 0.0
        and ttm_fcf > 0.0
        and len(win) >= 1
        and ttm_rev >= 0.98 * win[-1]["revenue"]
        and ttm_ni >= 0.95 * win[-1]["net_income"]
    )
    if broken_shrink or broken_debt or broken_neg_fcf:
        moat_status = "BROKEN"
    elif (
        (len(win) >= 3 and win[-1]["revenue"] < win[-2]["revenue"] < win[-3]["revenue"])
        or (fcf_3y > 0.0 and ttm_fcf < 0.70 * fcf_3y and not wc_timing_only)
    ):
        moat_status = "WATCH"
    else:
        moat_status = "INTACT"

    sh_pts = [(r["fy"], r["shares_norm"]) for r in win if r["shares_norm"] > 0.0]
    share_shrink_cagr = 0.0
    if len(sh_pts) >= 2 and sh_pts[-1][0] > sh_pts[0][0]:
        steps_clean = all(0.70 <= (sh_pts[k][1] / sh_pts[k - 1][1]) <= 1.40 for k in range(1, len(sh_pts)))
        if steps_clean:
            span_sh = sh_pts[-1][0] - sh_pts[0][0]
            share_shrink_cagr = _clamp((sh_pts[0][1] / sh_pts[-1][1]) ** (1.0 / span_sh) - 1.0, -0.10, 0.08)

    if rev_cagr is not None and fcf_cagr is not None:
        total_org_cagr = min(fcf_cagr, max(rev_cagr * 1.15, rev_cagr + 0.02))
    elif rev_cagr is not None:
        total_org_cagr = rev_cagr
    else:
        total_org_cagr = 0.03
    fcf_ps_cagr = total_org_cagr + share_shrink_cagr

    if len(win) >= 5:
        med_first3 = float(statistics.median([x["fcf"] for x in win[:3]]))
        med_last3 = float(statistics.median([x["fcf"] for x in win[-3:]]))
        if med_first3 > 0.0 and med_last3 < 0.95 * med_first3 and "RED_5Y_NO_GROWTH" not in red_flags:
            red_flags.append("RED_5Y_NO_GROWTH")

    if win:
        fcf_mean3 = sum(r["fcf"] for r in win[-3:]) / len(win[-3:])
        fcf_base = float(statistics.median([win[-1]["fcf"], ttm_fcf, fcf_mean3]))
    else:
        fcf_base = ttm_fcf
    if fcf_base > 0.0 and fcf_med_full > 0.0 and rev_med_full > 0.0 and ttm_rev > 0.0:
        fcf_base = min(fcf_base, fcf_med_full * _clamp(ttm_rev / rev_med_full, 0.80, 3.0) * 1.35)

    eff_ps_cagr = fcf_ps_cagr
    e_op_fcf: Optional[float] = None
    e_op_c: Optional[float] = None
    v_stay_ps: Optional[float] = None
    heavy_buy_line: Optional[float] = None
    fair_buy_line: Optional[float] = None
    cap_15x_ps: Optional[float] = None
    sell_line: Optional[float] = None
    buy_mult: Optional[float] = None
    stall_decay = False

    if fcf_base > 0.0 and shares > 0.0:
        interest_deduct = excess_gross * _clamp(rf * 0.80, 0.01, 0.045) * 0.75 if excess_gross > 0.0 else 0.0
        e_op_fcf = max(fcf_base * 0.50, fcf_base - interest_deduct)
        cap_15x_total = 15.0 * e_op_fcf + nfa_conserv
        bb_yield_15x = _clamp(ttm_bb / max(cap_15x_total, 1e-6), 0.0, 0.06)
        eff_ps_cagr = max(fcf_ps_cagr, total_org_cagr + bb_yield_15x)

    if eff_ps_cagr < 0.07 and "RED_COMBS_UNDER_7PCT" not in red_flags:
        red_flags.append("RED_COMBS_UNDER_7PCT")

    qualified = len(red_flags) == 0
    if qualified and moat_status == "INTACT":
        high_conv_or_roic = fcf_to_ni >= 0.80 or (fcf_to_ni >= 0.65 and median_fcf_roic >= 0.25 and net_debt <= 0.0)
        is_fortress = (
            len(hist_all) >= 6
            and recent_neg_fcf == 0
            and neg_fcf_years <= 2
            and median_fcf_roic >= 0.18
            and high_conv_or_roic
            and (net_debt <= 0.0 or net_debt / max(fcf_3y, 1e-6) <= 1.5)
        )
        quality_tier = "FORTRESS" if is_fortress else "STANDARD"
    else:
        quality_tier = "REJECT" if not qualified else "STANDARD"

    if e_op_fcf is not None and shares > 0.0:
        interest_deduct = excess_gross * _clamp(rf * 0.80, 0.01, 0.045) * 0.75 if excess_gross > 0.0 else 0.0
        e_op_c = e_op_fcf
        if fcf_med_full > 0.0 and rev_med_full > 0.0 and ttm_rev > 0.0:
            norm_cap = fcf_med_full * _clamp(ttm_rev / rev_med_full, 0.80, 3.0) * 1.10
            e_op_c = min(e_op_fcf, max(fcf_base * 0.50, norm_cap - interest_deduct))
        v_stay_ps = (12.0 * e_op_c + nfa_conserv) / shares
        heavy_buy_line = v_stay_ps if quality_tier == "FORTRESS" else (0.95 * v_stay_ps)
        stall_decay = (
            len(win) >= 4
            and win[-4]["revenue"] > 0.0
            and win[-1]["revenue"] > 0.0
            and ((win[-1]["revenue"] / win[-4]["revenue"]) ** (1.0 / 3.0) - 1.0 < 0.025)
            and ttm_rev > 0.0
            and (ttm_op / ttm_rev) < (win[-4]["operating_profit"] / win[-4]["revenue"])
        )
        buy_mult = 10.0 if stall_decay else (15.0 if quality_tier == "FORTRESS" else 13.5)
        fair_buy_line = (buy_mult * e_op_c + nfa_conserv) / shares
        cap_15x_ps = (15.0 * e_op_c + nfa_conserv) / shares
        sell_line = ((30.0 * e_op_c + nfa_conserv) / shares) if quality_tier == "FORTRESS" else ((25.0 * e_op_c + nfa_conserv) / shares)

    red_flag_hints: dict[str, str] = {}
    if or_trap_triggered and fcf_to_ni >= 0.80:
        red_flag_hints["RED_WORKING_CAPITAL_TRAP"] = (
            "其他应收款占总资产超 8% 但十年 FCF/净利 >= 0.80，"
            "请核查附注是否属品牌代工转售非贸易应收（Vendor non-trade receivables）或金融往来而非客户赊销压货"
        )
    if (
        "RED_CYCLICAL_OR_BLIND_BOX" in red_flags
        and len(win) >= 5
        and all(r["revenue"] > 0 and r["net_income"] > 0 for r in win)
        and (rev_cagr is not None and rev_cagr >= 0.05)
        and fcf_to_ni >= 0.70
    ):
        red_flag_hints["RED_CYCLICAL_OR_BLIND_BOX"] = (
            "利润率或利润波动触及周期红灯，但长期营收保持正增长且现金转化扎实，"
            "请核查附注是否源于 IFRS/GAAP 投资公允价值变动、联营减值或非经常性处置收益基数扰动"
        )

    return {
        "qualified": qualified,
        "red_flags": red_flags,
        "red_flag_hints": red_flag_hints,
        "moat_status": moat_status,
        "quality_tier": quality_tier,
        "fy_count": len(hist_all),
        "fcf_to_ni": round(fcf_to_ni, 3),
        "capex_to_ocf": round(capex_to_ocf, 3),
        "median_fcf_roic": round(median_fcf_roic, 4),
        "net_debt_to_fcf": round(net_debt_to_fcf, 3),
        "rev_cagr": round(rev_cagr, 4) if rev_cagr is not None else None,
        "fcf_cagr": round(fcf_cagr, 4) if fcf_cagr is not None else None,
        "share_shrink_cagr": round(share_shrink_cagr, 4),
        "fcf_ps_cagr": round(fcf_ps_cagr, 4),
        "eff_ps_cagr": round(eff_ps_cagr, 4),
        "e_op_fcf": round(e_op_fcf, 4) if e_op_fcf is not None else None,
        "e_op_c": round(e_op_c, 4) if e_op_c is not None else None,
        "nfa_conserv": round(nfa_conserv, 4),
        "stall_decay": stall_decay,
        "buy_mult": buy_mult,
        "watch_12x_rep": round(v_stay_ps, 4) if v_stay_ps is not None else None,
        "heavy_buy_line_rep": round(heavy_buy_line, 4) if heavy_buy_line is not None else None,
        "fair_buy_line_rep": round(fair_buy_line, 4) if fair_buy_line is not None else None,
        "cap_15x_rep": round(cap_15x_ps, 4) if cap_15x_ps is not None else None,
        "sell_line_rep": round(sell_line, 4) if sell_line is not None else None,
    }


def _classify_bucket(
    ev: Mapping[str, Any],
    *,
    latest_close_quote: Optional[float],
    fx_rate: float,
    near_band: float,
) -> dict[str, Any]:
    def _to_q(val: Optional[float]) -> Optional[float]:
        if val is None or fx_rate <= 0.0:
            return None
        return round(float(val) / fx_rate, 4)

    watch_12x_q = _to_q(ev["watch_12x_rep"])
    heavy_q = _to_q(ev["heavy_buy_line_rep"])
    fair_q = _to_q(ev["fair_buy_line_rep"])
    cap_15x_q = _to_q(ev["cap_15x_rep"])
    sell_q = _to_q(ev["sell_line_rep"])

    price_ratio = (
        round(float(latest_close_quote) / fair_q, 4)
        if (latest_close_quote is not None and fair_q is not None and fair_q > 0.0)
        else None
    )

    if not ev["qualified"] or ev["moat_status"] == "BROKEN" or fair_q is None:
        bucket = "REJECTED"
    elif latest_close_quote is not None and latest_close_quote <= fair_q * (1.0 + near_band):
        bucket = "BUCKET_A_STRIKE"
    else:
        bucket = "BUCKET_B_WATCH"

    return {
        "bucket": bucket,
        "fx_rate": round(fx_rate, 6),
        "latest_close": round(float(latest_close_quote), 4) if latest_close_quote is not None else None,
        "watch_12x_quote": watch_12x_q,
        "heavy_buy_line_quote": heavy_q,
        "fair_buy_line_quote": fair_q,
        "cap_15x_quote": cap_15x_q,
        "sell_line_quote": sell_q,
        "price_to_fair_buy_ratio": price_ratio,
    }


def screen_bundle(
    bundle: Mapping[str, Any],
    *,
    rf_10y: float = 0.03,
    near_band: float = 0.0,
    fx_override: Optional[float] = None,
    shares_override_yi: Optional[float] = None,
    source_path: str = "",
    manifest_path: Optional[Path] = None,
    fin_sub_supplemental: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    meta = bundle.get("meta") or {}
    mkt = vc.normalize_market(meta.get("market"))
    code = str(meta.get("code") or "").strip()
    company = str(meta.get("company") or code).strip()
    industry = str(meta.get("industry") or "").strip()
    fx_rate, ccy, qccy = _extract_bundle_fx_to_rep(bundle, fx_override=fx_override)
    px, px_date, _ = vc.latest_close(bundle)
    eff_fin_sub = fin_sub_supplemental
    if eff_fin_sub is None and (manifest_path is not None or source_path):
        eff_fin_sub = _load_sibling_fin_sub_supplemental(
            Path(source_path) if source_path else None,
            manifest_path=manifest_path,
        )
    cp = bundle_to_v2_checkpoint(
        bundle,
        rf_10y=rf_10y,
        shares_override_yi=shares_override_yi,
        fin_sub_supplemental=eff_fin_sub,
    )
    ev = evaluate_combs_15x_checkpoint(
        cp,
        rf_10y=rf_10y,
        company=company,
        industry=industry,
        sector=str(meta.get("sector") or ""),
        sub_industry=str(meta.get("sub_industry") or ""),
    )
    bucket_info = _classify_bucket(ev, latest_close_quote=px, fx_rate=fx_rate, near_band=near_band)
    fs_adj = cp.get("fin_sub_cash_adj") or {}
    return {
        "code": code,
        "company": company,
        "market": mkt,
        "currency": ccy,
        "quote_currency": qccy,
        "data_through": str(meta.get("data_through") or ""),
        "as_of": str(px_date or meta.get("as_of") or ""),
        "industry": industry,
        "source_path": source_path,
        "e_op_fcf_yi": ev["e_op_fcf"],
        "e_op_c_yi": ev["e_op_c"],
        "nfa_conserv_yi": ev["nfa_conserv"],
        "fin_sub_net_lending_yi": fs_adj.get("net_lending_yi"),
        "fin_sub_lending_funds_yi": fs_adj.get("lending_funds_yi"),
        "fin_sub_absorbed_deposits_yi": fs_adj.get("absorbed_deposits_yi"),
        **ev,
        **bucket_info,
    }


def discover_invest_db_bundles(db_dir: Path) -> list[Path]:
    """Return latest non-manifest bundle JSON per symbol directory under an invest-db root."""
    if not db_dir.is_dir():
        return []
    selected: list[Path] = []
    for sym_dir in sorted(db_dir.iterdir()):
        bdir = sym_dir / "bundles"
        if not sym_dir.is_dir() or not bdir.is_dir():
            continue
        cands = [
            p for p in bdir.glob("*.json")
            if p.is_file() and "manifest" not in p.name.lower()
        ]
        if not cands:
            continue

        def _rank(p: Path) -> tuple[tuple[int, int], float, str]:
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
                dt_key = _period_ord_key((doc.get("meta") or {}).get("data_through"))
            except Exception:
                dt_key = (0, 0)
            return (dt_key, p.stat().st_mtime, p.name)

        selected.append(max(cands, key=_rank))
    return selected


def _date_i32_to_iso(val: int) -> str:
    s = f"{int(val):08d}"
    if len(s) == 8:
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s


def screen_panel_npz(
    panel_path: Path,
    *,
    registry_path: Optional[Path] = None,
    rf_10y: Optional[float] = None,
    near_band: float = 0.0,
) -> list[dict[str, Any]]:
    """Screen all stocks in a compiled split-calibrated panel npz (lazy numpy import)."""
    import numpy as np

    reg_meta: dict[str, dict[str, Any]] = {}
    if registry_path and registry_path.is_file():
        reg = json.loads(registry_path.read_text(encoding="utf-8"))
        for row in reg.get("stocks") or []:
            reg_meta[str(row.get("symbol") or "")] = row

    with np.load(panel_path, allow_pickle=False) as z:
        meta = json.loads(bytes(z["meta_json"]).decode("utf-8"))
        cps_all = json.loads(bytes(z["checkpoints_json"]).decode("utf-8"))
        symbols = list(meta["symbols"])
        markets = list(meta["markets"])
        splits = list(meta["splits"])
        bar_offsets = z["bar_offsets"]
        date_i32 = z["date_i32"]
        unadj_close = z["unadj_close"]
        rf_arr = z["rf_10y"]

        results: list[dict[str, Any]] = []
        for i, sym in enumerate(symbols):
            cps = cps_all[i] if i < len(cps_all) else []
            if not cps:
                continue
            cp = cps[-1]
            b0, b1 = int(bar_offsets[i]), int(bar_offsets[i + 1])
            px = float(unadj_close[b1 - 1]) if b1 > b0 else None
            as_of = _date_i32_to_iso(int(date_i32[b1 - 1])) if b1 > b0 else str(cp.get("filed_date") or "")
            eff_rf = float(rf_10y) if rf_10y is not None else (float(rf_arr[b1 - 1]) if b1 > b0 else float(cp.get("rf_10y") or 0.03))
            rm = reg_meta.get(str(sym), {})
            company = str(rm.get("company") or sym)
            mkt = vc.normalize_market(markets[i])
            ccy = vc.get_market_spec(mkt)["default_currency"]
            ev = evaluate_combs_15x_checkpoint(
                cp,
                rf_10y=eff_rf,
                company=company,
                industry=str(rm.get("industry") or ""),
                sector=str(rm.get("sector") or ""),
                sub_industry=str(rm.get("sub_industry") or ""),
            )
            bucket_info = _classify_bucket(ev, latest_close_quote=px, fx_rate=1.0, near_band=near_band)
            results.append({
                "code": str(sym),
                "company": company,
                "market": mkt,
                "currency": ccy,
                "quote_currency": ccy,
                "split": str(splits[i]),
                "data_through": str(cp.get("period_end") or ""),
                "as_of": as_of,
                "source_path": str(panel_path),
                "e_op_fcf_yi": ev["e_op_fcf"],
                "e_op_c_yi": ev["e_op_c"],
                "nfa_conserv_yi": ev["nfa_conserv"],
                **ev,
                **bucket_info,
            })
    return results


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp_name, path)


def _judge_line_status(cur_status: str, close_px: Optional[float], threshold: float) -> str:
    target = cur_status if cur_status in STATUS_RANK else "healthy"
    if close_px is not None and threshold > 0.0:
        if close_px < threshold:
            target = "triggered"
        elif close_px < threshold * 1.02:
            target = "leading"
    return target if STATUS_RANK[target] >= STATUS_RANK.get(cur_status, 0) else cur_status


def plan_tracking_sync(
    results: Sequence[Mapping[str, Any]],
    tracking_cfg: Mapping[str, Any],
    *,
    sync_buckets: str = "A",
    today: Optional[str] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Compute a monotonic watchlist/price_lines update without mutating input config."""
    eff_today = today or dt.date.today().isoformat()
    mode = (sync_buckets or "A").strip().upper()
    allow_set = {x.strip() for x in mode.split(",") if x.strip()}

    def _eligible(r: Mapping[str, Any]) -> bool:
        b = r.get("bucket")
        if b == "BUCKET_A_STRIKE" and "A" in allow_set:
            return True
        if b == "BUCKET_B_WATCH":
            if "B" in allow_set:
                return True
            if "B_FORTRESS" in allow_set and r.get("quality_tier") == "FORTRESS":
                return True
        return False

    updated = json.loads(json.dumps(tracking_cfg, ensure_ascii=False))
    companies = updated.setdefault("companies", [])
    price_lines = updated.setdefault("price_lines", [])
    comp_by_ticker = {str(c.get("ticker") or ""): c for c in companies}
    pl_by_ticker = {str(p.get("ticker") or ""): p for p in price_lines}

    added_companies: list[str] = []
    updated_price_lines: list[str] = []
    skipped_frozen: list[str] = []

    for r in results:
        if not _eligible(r):
            continue
        ticker = str(r.get("code") or "").strip()
        if not ticker:
            continue
        existing_c = comp_by_ticker.get(ticker)
        if existing_c and not existing_c.get("tracking_enabled", True):
            skipped_frozen.append(ticker)
            continue
        if not existing_c:
            new_c = {
                "ticker": ticker,
                "name": str(r.get("company") or ticker),
                "market": MARKET_LABEL_CN.get(str(r.get("market") or ""), "A股"),
                "currency": str(r.get("quote_currency") or r.get("currency") or "CNY"),
                "tier": "观察",
                "tracking_enabled": True,
                "added_at": eff_today,
                "earnings_calendar": {},
                "assumptions": [],
            }
            companies.append(new_c)
            comp_by_ticker[ticker] = new_c
            added_companies.append(ticker)

        fair_q = r.get("fair_buy_line_quote")
        watch_q = r.get("watch_12x_quote")
        close_px = r.get("latest_close")
        if fair_q is None and watch_q is None:
            continue
        desired_lines = []
        if watch_q is not None and float(watch_q) > 0.0:
            desired_lines.append((ACTION_HEAVY_12X, float(watch_q)))
        if fair_q is not None and float(fair_q) > 0.0:
            desired_lines.append((ACTION_FAIR_CAP, float(fair_q)))

        pl = pl_by_ticker.get(ticker)
        if pl is None:
            pl = {
                "company": str(r.get("company") or ticker),
                "ticker": ticker,
                "source_report": f"combs_fcf_screen@{eff_today}",
                "enabled": True,
                "last_checked": eff_today,
                "last_price": close_px,
                "lines": [],
            }
            price_lines.append(pl)
            pl_by_ticker[ticker] = pl
        elif not pl.get("enabled", True):
            skipped_frozen.append(ticker)
            continue
        else:
            pl["last_checked"] = eff_today
            if close_px is not None:
                pl["last_price"] = close_px

        line_map = {str(ln.get("action") or ""): ln for ln in pl.setdefault("lines", [])}
        for action, thr in desired_lines:
            if action in line_map:
                ln = line_map[action]
                old_status = str(ln.get("status") or "healthy")
                new_status = _judge_line_status(old_status, close_px, thr)
                ln["threshold"] = round(thr, 4)
                ln["status"] = new_status
                if STATUS_RANK[new_status] > STATUS_RANK.get(old_status, 0):
                    ln["triggered_at"] = eff_today
            else:
                init_status = _judge_line_status("healthy", close_px, thr)
                new_ln = {
                    "action": action,
                    "threshold": round(thr, 4),
                    "status": init_status,
                    "triggered_at": eff_today if init_status != "healthy" else None,
                    "note": "康姆斯 15x 归一化经营 FCF 双桶筛股生成",
                }
                pl["lines"].append(new_ln)
                line_map[action] = new_ln
        updated_price_lines.append(ticker)

    updated["updated_at"] = eff_today
    plan = {
        "sync_buckets": mode,
        "added_companies": added_companies,
        "updated_price_lines": updated_price_lines,
        "skipped_frozen": sorted(set(skipped_frozen)),
    }
    return updated, plan


def sync_to_ai_desk(
    results: Sequence[Mapping[str, Any]],
    base_url: str,
    *,
    sync_buckets: str = "A,B",
    apply: bool = False,
    today: Optional[str] = None,
    opener: Optional[Any] = None,
) -> dict[str, Any]:
    """Dry-run or apply Bucket A/B watchlists & price lines directly into AI Desk SQLite API."""
    eff_today = today or dt.date.today().isoformat()
    url_root = (base_url or "").strip().rstrip("/")
    if not url_root:
        raise ValueError("base_url 不能为空")
    mode = (sync_buckets or "A,B").strip().upper()
    allow_set = {x.strip() for x in mode.split(",") if x.strip()}

    def _eligible(r: Mapping[str, Any]) -> bool:
        b = r.get("bucket")
        if b == "BUCKET_A_STRIKE" and "A" in allow_set:
            return True
        if b == "BUCKET_B_WATCH":
            if "B" in allow_set:
                return True
            if "B_FORTRESS" in allow_set and r.get("quality_tier") == "FORTRESS":
                return True
        return False

    targets: list[dict[str, Any]] = []
    for r in results:
        if not _eligible(r):
            continue
        ticker = str(r.get("code") or "").strip()
        if not ticker:
            continue
        close_px = r.get("latest_close")
        lines = []
        watch_q = r.get("watch_12x_quote")
        fair_q = r.get("fair_buy_line_quote")
        if watch_q is not None and float(watch_q) > 0.0:
            lines.append({
                "action": ACTION_HEAVY_12X,
                "threshold": round(float(watch_q), 4),
                "status": _judge_line_status("healthy", close_px, float(watch_q)),
                "triggered_at": eff_today if _judge_line_status("healthy", close_px, float(watch_q)) != "healthy" else None,
                "note": "康姆斯 15x 归一化经营 FCF 双桶筛股生成",
            })
        if fair_q is not None and float(fair_q) > 0.0:
            lines.append({
                "action": ACTION_FAIR_CAP,
                "threshold": round(float(fair_q), 4),
                "status": _judge_line_status("healthy", close_px, float(fair_q)),
                "triggered_at": eff_today if _judge_line_status("healthy", close_px, float(fair_q)) != "healthy" else None,
                "note": "康姆斯 15x 归一化经营 FCF 双桶筛股生成",
            })
        targets.append({
            "ticker": ticker,
            "company": str(r.get("company") or ticker),
            "market": str(r.get("market") or "").upper(),
            "currency": str(r.get("quote_currency") or r.get("currency") or "CNY").upper(),
            "lines": lines,
        })

    if not apply:
        return {
            "base_url": url_root,
            "applied": False,
            "sync_buckets": mode,
            "planned_companies": [t["ticker"] for t in targets],
            "synced_count": 0,
        }

    eff_opener = opener if opener is not None else urllib.request.build_opener(urllib.request.ProxyHandler({}))
    synced: list[str] = []
    for t in targets:
        req1 = urllib.request.Request(
            f"{url_root}/api/desk/tracked",
            data=json.dumps({
                "symbol": t["ticker"],
                "name": t["company"],
                "market": t["market"],
                "currency": t["currency"],
                "tier": "观察",
                "tracking_enabled": True,
            }, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with eff_opener.open(req1, timeout=30) as resp:
            resp.read()
        if t["lines"]:
            req2 = urllib.request.Request(
                f"{url_root}/api/desk/tracking/price-lines",
                data=json.dumps({
                    "company": t["company"],
                    "ticker": t["ticker"],
                    "source_report": f"combs_fcf_screen@{eff_today}",
                    "enabled": True,
                    "lines": t["lines"],
                    "preserve_existing_status": True,
                }, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with eff_opener.open(req2, timeout=30) as resp:
                resp.read()
        synced.append(t["ticker"])

    return {
        "base_url": url_root,
        "applied": True,
        "sync_buckets": mode,
        "planned_companies": [t["ticker"] for t in targets],
        "synced_count": len(synced),
    }


def render_markdown_report(payload: Mapping[str, Any]) -> str:
    s = payload["summary"]
    lines = [
        "# 康姆斯 15x 周期归一化经营 FCF 双桶筛股报告",
        "",
        f"- 生成日期：`{payload['generated_at']}`｜总标的：`{s['total']}`｜A 桶（现价击球）：`{s['bucket_a_count']}`｜B 桶（等好价观察）：`{s['bucket_b_count']}`｜淘汰：`{s['rejected_count']}`",
        "",
        "## A 桶：现价击球候选（已过红灯 + 护城河完好 + 现价 ≤ 合理建仓上限）",
        "",
        "| 代码 | 名称 | 市场 | 档位 | 现价 | 12x 击球线 | 合理上限 | 15x 上限 | 现价/上限 | 有效每股增速 |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    rows_a = [r for r in payload["results"] if r["bucket"] == "BUCKET_A_STRIKE"]
    rows_b = [r for r in payload["results"] if r["bucket"] == "BUCKET_B_WATCH"]
    rows_r = [r for r in payload["results"] if r["bucket"] == "REJECTED"]

    def _f(v: Any, pct: bool = False) -> str:
        if v is None:
            return "—"
        return f"{v:.1%}" if pct else f"{v:.2f}"

    if rows_a:
        for r in sorted(rows_a, key=lambda x: (x["price_to_fair_buy_ratio"] if x["price_to_fair_buy_ratio"] is not None else 999.0)):
            lines.append(
                f"| `{r['code']}` | {r['company']} | {r['market'].upper()} | {r['quality_tier']} | {_f(r['latest_close'])} | "
                f"{_f(r['watch_12x_quote'])} | {_f(r['fair_buy_line_quote'])} | {_f(r['cap_15x_quote'])} | "
                f"{_f(r['price_to_fair_buy_ratio'])} | {_f(r['eff_ps_cagr'], True)} |"
            )
    else:
        lines.append("| — | 暂无 | — | — | — | — | — | — | — | — |")

    lines.extend([
        "",
        "## B 桶：好生意等好价观察（已过红灯 + 护城河完好，待回调）",
        "",
        "| 代码 | 名称 | 市场 | 档位 | 现价 | 12x 击球线 | 合理上限 | 15x 上限 | 现价/上限 | 有效每股增速 |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    if rows_b:
        for r in sorted(rows_b, key=lambda x: (x["price_to_fair_buy_ratio"] if x["price_to_fair_buy_ratio"] is not None else 999.0)):
            lines.append(
                f"| `{r['code']}` | {r['company']} | {r['market'].upper()} | {r['quality_tier']} | {_f(r['latest_close'])} | "
                f"{_f(r['watch_12x_quote'])} | {_f(r['fair_buy_line_quote'])} | {_f(r['cap_15x_quote'])} | "
                f"{_f(r['price_to_fair_buy_ratio'])} | {_f(r['eff_ps_cagr'], True)} |"
            )
    else:
        lines.append("| — | 暂无 | — | — | — | — | — | — | — | — |")

    lines.extend([
        "",
        "## 淘汰统计（前 15 条示例）",
        "",
        "| 代码 | 名称 | 市场 | 护城河状态 | 触发红灯 |",
        "| --- | --- | --- | --- | --- |",
    ])
    for r in rows_r[:15]:
        lines.append(
            f"| `{r['code']}` | {r['company']} | {r['market'].upper()} | {r['moat_status']} | {', '.join(r['red_flags']) or '—'} |"
        )
    lines.append("")
    lines.append("> 注：纯量化初筛不构成买卖建议，进入深度研究前仍须完成年报定性审查与三件套。")
    lines.append("")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Dual-bucket Buffett/Combs 15x normalized operating FCF screener.")
    ap.add_argument("bundles", nargs="*", help="Explicit bundle.json paths")
    ap.add_argument("--manifest", default="", help="Optional manifest.json path for single bundle (reads fin_sub_supplemental)")
    ap.add_argument("--invest-db", default="", help="Root directory containing <symbol>/bundles/*.json")
    ap.add_argument("--bundles-dir", default="", help="Flat directory containing *.json bundles")
    ap.add_argument("--panel", default="", help="Compiled splitfixed panel .npz path")
    ap.add_argument("--registry", default="", help="Optional pool registry .json matching --panel")
    ap.add_argument("--rf", type=float, default=None, help="10Y risk-free rate override (decimal, e.g. 0.03)")
    ap.add_argument("--near-band", type=float, default=0.0, help="Near-strike tolerance band above fair buy line")
    ap.add_argument("--tracking-config", default="", help="Optional tracking.json path for watchlist sync")
    ap.add_argument("--sync-buckets", default="A", help="Buckets to sync: A | A,B_FORTRESS | A,B")
    ap.add_argument("--apply-tracking", action="store_true", help="Write changes to --tracking-config (default dry-run)")
    ap.add_argument("--ai-desk-url", default="", help="Optional AI Desk URL (e.g. http://127.0.0.1:8785) for direct sync")
    ap.add_argument("--apply-ai-desk", action="store_true", help="Push changes to --ai-desk-url (default dry-run)")
    ap.add_argument("--out-json", default="", help="Optional JSON report output path")
    ap.add_argument("--out-md", default="", help="Optional Markdown report output path")
    ap.add_argument("--json", action="store_true", help="Print JSON payload to stdout")
    args = ap.parse_args(argv)

    results: list[dict[str, Any]] = []
    bundle_paths: list[Path] = [Path(b).expanduser().resolve() for b in args.bundles]
    if args.invest_db:
        bundle_paths.extend(discover_invest_db_bundles(Path(args.invest_db).expanduser().resolve()))
    if args.bundles_dir:
        bd = Path(args.bundles_dir).expanduser().resolve()
        if bd.is_dir():
            bundle_paths.extend(
                sorted(p for p in bd.glob("*.json") if p.is_file() and "manifest" not in p.name.lower())
            )

    seen_p: set[Path] = set()
    eff_rf = float(args.rf) if args.rf is not None else 0.03
    explicit_manifest = Path(args.manifest).expanduser().resolve() if args.manifest else None
    for bp in bundle_paths:
        if bp in seen_p or not bp.is_file():
            continue
        seen_p.add(bp)
        doc = vc.load_bundle(bp)
        results.append(
            screen_bundle(
                doc,
                rf_10y=eff_rf,
                near_band=float(args.near_band),
                source_path=str(bp),
                manifest_path=explicit_manifest if len(bundle_paths) == 1 else None,
            )
        )

    if args.panel:
        reg_p = Path(args.registry).expanduser().resolve() if args.registry else None
        results.extend(
            screen_panel_npz(
                Path(args.panel).expanduser().resolve(),
                registry_path=reg_p,
                rf_10y=args.rf,
                near_band=float(args.near_band),
            )
        )

    bucket_a = [r for r in results if r["bucket"] == "BUCKET_A_STRIKE"]
    bucket_b = [r for r in results if r["bucket"] == "BUCKET_B_WATCH"]
    rejected = [r for r in results if r["bucket"] == "REJECTED"]

    tracking_sync: Optional[dict[str, Any]] = None
    if args.tracking_config:
        tp = Path(args.tracking_config).expanduser().resolve()
        cur_cfg = json.loads(tp.read_text(encoding="utf-8")) if tp.is_file() else {"companies": [], "items": [], "price_lines": []}
        updated_cfg, plan = plan_tracking_sync(results, cur_cfg, sync_buckets=args.sync_buckets)
        applied = False
        if args.apply_tracking:
            _atomic_write_json(tp, updated_cfg)
            applied = True
        tracking_sync = {"config_path": str(tp), "applied": applied, **plan}

    ai_desk_sync: Optional[dict[str, Any]] = None
    if args.ai_desk_url:
        ai_desk_sync = sync_to_ai_desk(
            results,
            args.ai_desk_url,
            sync_buckets=args.sync_buckets,
            apply=bool(args.apply_ai_desk or args.apply_tracking),
        )

    payload: dict[str, Any] = {
        "generated_at": dt.date.today().isoformat(),
        "summary": {
            "total": len(results),
            "bucket_a_count": len(bucket_a),
            "bucket_b_count": len(bucket_b),
            "rejected_count": len(rejected),
            "rf_10y": args.rf if args.rf is not None else "panel_default_or_0.03",
            "near_band": float(args.near_band),
        },
        "tracking_sync": tracking_sync,
        "ai_desk_sync": ai_desk_sync,
        "results": results,
    }
    if args.out_json:
        _atomic_write_json(Path(args.out_json).expanduser().resolve(), payload)
    md_txt = render_markdown_report(payload)
    if args.out_md:
        mp = Path(args.out_md).expanduser().resolve()
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(md_txt, encoding="utf-8")

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(md_txt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
