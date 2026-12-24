#!/usr/bin/env python3
"""Post-hoc 3Y/5Y real-world outcome builder and H1-H5 audit for invest-rehearsal.

Strict physical isolation:
- All outcome bundles and actual 3Y/5Y ledgers live strictly under `<work_root>/outcomes/`.
- NEVER read by `build_time_capsule.py` or GeminiDock rehearsal sandboxes.
- ZERO writes to production ir-materials / invest-db / wiki stores.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from eval_rehearsal import parse_rehearsal_reports  # noqa: E402
from schema import CaseSpec, load_cases, resolve_prod_ir_root, resolve_skill_dir, resolve_work_root  # noqa: E402

DEFAULT_CASES = SKILL_DIR / "cases" / "cases_v1.json"
DEFAULT_PROD_IR_ROOT = resolve_prod_ir_root()
DATA_PIPELINE_DIR = resolve_skill_dir("data-pipeline")
BUILD_CAPSULE_SCRIPT = DATA_PIPELINE_DIR / "scripts" / "build_time_capsule.py"
_FY_KEY_RE = re.compile(r"^FY(20\d{2})$")


def _ir_dir_name(symbol: str, market: str) -> str:
    raw = symbol.strip()
    if market == "us":
        code = raw[2:] if raw.lower().startswith("us") else raw
        return f"us{code.upper()}"
    if market == "hk":
        code = raw[2:] if raw.lower().startswith("hk") else raw
        return f"hk{code.zfill(5)}"
    return raw.lower()


def _build_merged_ir_readonly(
    dir_name: str,
    *,
    prod_ir_root: Path,
    rehearsal_ir_root: Path,
    outcomes_ir_root: Path,
    merged_root: Path,
) -> Path:
    """Symlink-only union of prod + rehearsal + outcomes IR (zero writes to prod)."""
    dst_dir = merged_root / dir_name
    if dst_dir.exists():
        for entry in list(dst_dir.rglob("*")):
            if entry.is_symlink() or entry.is_file():
                entry.unlink(missing_ok=True)
    dst_dir.mkdir(parents=True, exist_ok=True)

    for src_root in (prod_ir_root, rehearsal_ir_root, outcomes_ir_root):
        src_dir = src_root / dir_name
        if not src_dir.is_dir():
            continue
        for entry in sorted(src_dir.rglob("*")):
            if not entry.is_file():
                continue
            rel = entry.relative_to(src_dir)
            if any(part.startswith(".") for part in rel.parts):
                continue
            # Never feed historical_intel/announcements into L1 outcome extraction
            if rel.name.endswith("_historical_intel.md") or (len(rel.parts) >= 1 and rel.parts[0] in ("announcements", "transcripts")):
                continue
            link_path = dst_dir / rel
            link_path.parent.mkdir(parents=True, exist_ok=True)
            if link_path.is_symlink() or link_path.exists():
                link_path.unlink(missing_ok=True)
            os.symlink(entry.resolve(), link_path)
    return merged_root


def ensure_outcome_bundle(
    case: CaseSpec,
    *,
    work_root: Path,
    prod_ir_root: Path = DEFAULT_PROD_IR_ROOT,
    as_of: str = "2026-12-24",
    refresh: bool = False,
) -> Path:
    """Build or reuse an isolated full-history bundle strictly inside `<work_root>/outcomes/bundles/`."""
    out_dir = work_root / "outcomes" / "bundles" / case.case_id
    bundle_path = out_dir / "bundle.json"
    if bundle_path.is_file() and not refresh:
        return bundle_path

    out_dir.mkdir(parents=True, exist_ok=True)
    dir_name = _ir_dir_name(case.symbol, case.market)
    with tempfile.TemporaryDirectory(prefix="rehearsal_outcomes_ir_") as tmp_merged:
        merged_ir = _build_merged_ir_readonly(
            dir_name,
            prod_ir_root=prod_ir_root,
            rehearsal_ir_root=work_root / "rehearsal_ir",
            outcomes_ir_root=work_root / "outcomes" / "outcomes_ir",
            merged_root=Path(tmp_merged),
        )
        cmd = [
            "uv",
            "run",
            "--project",
            str(DATA_PIPELINE_DIR),
            "python",
            str(BUILD_CAPSULE_SCRIPT),
            case.symbol,
            "--as-of",
            as_of,
            "--years",
            "15",
            "--ir-root",
            str(merged_ir),
            "--out-dir",
            str(out_dir),
            "--json",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=420)
    if proc.returncode != 0 or not bundle_path.is_file():
        raise RuntimeError(
            f"构建事后真值包失败 {case.case_id}: exit={proc.returncode} "
            f"{(proc.stderr or proc.stdout).strip()[-600:]}"
        )
    return bundle_path


def _fy_val(fields: dict[str, Any], name: str, fy: int) -> Optional[float]:
    cell = ((fields.get(name) or {}).get("values") or {}).get(f"FY{fy}")
    if isinstance(cell, dict):
        v = cell.get("value")
        if isinstance(v, (int, float)) and not math.isnan(v) and not math.isinf(v):
            return float(v)
    return None


def _all_fy_years(fields: dict[str, Any]) -> list[int]:
    years: set[int] = set()
    for fname in ("total_revenue", "operating_revenue", "parent_net_profit"):
        vals = (fields.get(fname) or {}).get("values") or {}
        for k, cell in vals.items():
            m = _FY_KEY_RE.match(k)
            if m and isinstance(cell, dict) and cell.get("value") is not None:
                years.add(int(m.group(1)))
    return sorted(years)


def _latest_fy_disclosed_by(bundle: dict[str, Any], as_of: str) -> Optional[int]:
    meta = bundle.get("meta") or {}
    disc = meta.get("disclosures") or {}
    fys = _all_fy_years(bundle.get("fields") or {})
    if not fys:
        return None
    fye = str(meta.get("fiscal_year_end") or "12-31")
    mkt = str(meta.get("market") or "").lower()
    eligible: list[int] = []
    for fy in fys:
        dk = disc.get(f"FY{fy}")
        if dk:
            if str(dk)[:10] <= as_of:
                eligible.append(fy)
        else:
            # Conservative fallback when disclosure date missing
            if fye == "12-31":
                fallback_d = f"{fy + 1}-03-31" if mkt == "hk" else f"{fy + 1}-04-30"
            else:
                try:
                    mm, dd = (int(x) for x in fye.split("-", 1))
                    fallback_d = (date(fy, mm, min(dd, 28)) + timedelta(days=38 if mkt == "us" else 122)).isoformat()
                except ValueError:
                    fallback_d = f"{fy + 1}-04-30"
            if fallback_d <= as_of:
                eligible.append(fy)
    return max(eligible) if eligible else None


def _r2(v: Optional[float]) -> Optional[float]:
    return round(v, 2) if isinstance(v, (int, float)) and not math.isnan(v) and not math.isinf(v) else None


def _build_annual_record(fields: dict[str, Any], market: str, fy: int) -> dict[str, Any]:
    tot_rev = _fy_val(fields, "total_revenue", fy)
    op_rev = _fy_val(fields, "operating_revenue", fy) if market == "cn" else None
    rev_note = ""
    if op_rev is not None and (tot_rev is None or (tot_rev > 0 and 0.75 * tot_rev <= op_rev <= 1.05 * tot_rev)):
        rev = op_rev
    else:
        if op_rev is not None and tot_rev is not None and op_rev < 0.75 * tot_rev:
            rev_note = "operating_revenue疑似误抓季度汇总，已回退total_revenue"
        rev = tot_rev if tot_rev is not None else op_rev

    prev_tot = _fy_val(fields, "total_revenue", fy - 1)
    prev_op = _fy_val(fields, "operating_revenue", fy - 1) if market == "cn" else None
    if prev_op is not None and (prev_tot is None or (prev_tot > 0 and 0.75 * prev_tot <= prev_op <= 1.05 * prev_tot)):
        prev_rev = prev_op
    else:
        prev_rev = prev_tot if prev_tot is not None else prev_op
    rev_yoy = ((rev - prev_rev) / abs(prev_rev) * 100.0) if (rev is not None and prev_rev and prev_rev > 0) else None

    gp = _fy_val(fields, "gross_profit", fy)
    op_cost = _fy_val(fields, "operating_cost", fy)
    if gp is None and rev is not None and op_cost is not None:
        gp = rev - op_cost
    gm = (gp / rev * 100.0) if (gp is not None and rev and rev > 0) else None

    sell = _fy_val(fields, "sell_expense", fy)
    sga = _fy_val(fields, "sga_expense", fy)
    gs_basis = ""
    gs_spread: Optional[float] = None
    if gp is not None and rev and rev > 0:
        if sell is not None:
            gs_spread = (gp - sell) / rev * 100.0
            gs_basis = "毛销差"
        elif sga is not None:
            gs_spread = (gp - sga) / rev * 100.0
            gs_basis = "毛利率−SG&A率"

    op = _fy_val(fields, "operating_profit", fy)
    opm = (op / rev * 100.0) if (op is not None and rev and rev > 0) else None
    np_par = _fy_val(fields, "parent_net_profit", fy)
    nm = (np_par / rev * 100.0) if (np_par is not None and rev and rev > 0) else None

    pe_cur = _fy_val(fields, "parent_equity", fy)
    pe_prev = _fy_val(fields, "parent_equity", fy - 1)
    avg_pe = ((pe_cur + pe_prev) / 2.0) if (pe_cur and pe_prev and pe_cur > 0 and pe_prev > 0) else pe_cur
    roe = (np_par / avg_pe * 100.0) if (np_par is not None and avg_pe and avg_pe > 0) else None

    tax = _fy_val(fields, "income_tax", fy)
    tp = _fy_val(fields, "total_profit", fy)
    if tp and tp > 0 and tax is not None:
        eff_tax = max(0.10, min(0.35, tax / tp))
    else:
        eff_tax = 0.20

    te_cur = _fy_val(fields, "total_equity", fy) or pe_cur
    debt_cur = _fy_val(fields, "interest_bearing_debt", fy) or 0.0
    cash_cur = _fy_val(fields, "cash_and_equivalents", fy) or 0.0
    te_prev = _fy_val(fields, "total_equity", fy - 1) or pe_prev
    debt_prev = _fy_val(fields, "interest_bearing_debt", fy - 1) or 0.0
    cash_prev = _fy_val(fields, "cash_and_equivalents", fy - 1) or 0.0

    ic_note = ""
    ic_cur = (te_cur + debt_cur - cash_cur) if te_cur is not None else None
    ic_prev = (te_prev + debt_prev - cash_prev) if te_prev is not None else None
    if ic_cur is not None and ic_cur <= 0:
        ic_cur = (te_cur + debt_cur) if te_cur is not None else None
        ic_note = "净现金超权益口径"
    if ic_prev is not None and ic_prev <= 0:
        ic_prev = (te_prev + debt_prev) if te_prev is not None else None
    avg_ic = ((ic_cur + ic_prev) / 2.0) if (ic_cur and ic_prev and ic_cur > 0 and ic_prev > 0) else ic_cur
    roic = (op * (1.0 - eff_tax) / avg_ic * 100.0) if (op is not None and avg_ic and avg_ic > 0) else None

    ocf = _fy_val(fields, "operating_cash_flow", fy)
    capex_raw = _fy_val(fields, "capital_expenditure", fy)
    capex = abs(capex_raw) if capex_raw is not None else None
    fcf = (ocf - capex) if (ocf is not None and capex is not None) else None
    ocf_to_np = (ocf / np_par) if (ocf is not None and np_par and np_par > 0) else None
    fcf_to_np = (fcf / np_par) if (fcf is not None and np_par and np_par > 0) else None

    ar = _fy_val(fields, "accounts_receivable", fy)
    ar_rev = (ar / rev * 100.0) if (ar is not None and rev and rev > 0) else None
    inv = _fy_val(fields, "inventory", fy)
    dio = (inv / op_cost * 365.0) if (inv is not None and op_cost and op_cost > 0) else None
    net_cash = (cash_cur - debt_cur) if (_fy_val(fields, "cash_and_equivalents", fy) is not None) else None

    return {
        "fy": f"FY{fy}",
        "year": fy,
        "revenue_mn": _r2(rev),
        "rev_yoy_pct": _r2(rev_yoy),
        "gross_margin_pct": _r2(gm),
        "gs_spread_pct": _r2(gs_spread),
        "gs_spread_basis": gs_basis,
        "operating_margin_pct": _r2(opm),
        "parent_np_mn": _r2(np_par),
        "net_margin_pct": _r2(nm),
        "roe_pct": _r2(roe),
        "roic_pct": _r2(roic),
        "ic_note": ic_note,
        "ocf_mn": _r2(ocf),
        "capex_mn": _r2(capex),
        "fcf_mn": _r2(fcf),
        "ocf_to_np": _r2(ocf_to_np),
        "fcf_to_np": _r2(fcf_to_np),
        "ar_mn": _r2(ar),
        "ar_to_rev_pct": _r2(ar_rev),
        "inventory_mn": _r2(inv),
        "dio_days": _r2(dio),
        "net_cash_mn": _r2(net_cash),
        "rev_note": rev_note,
    }


def _cagr_pct(start_v: Optional[float], end_v: Optional[float], years: int) -> Optional[float]:
    if not start_v or not end_v or start_v <= 0 or end_v <= 0 or years <= 0:
        return None
    return _r2(((end_v / start_v) ** (1.0 / years) - 1.0) * 100.0)


def _delta(end_v: Optional[float], start_v: Optional[float]) -> Optional[float]:
    if end_v is None or start_v is None:
        return None
    return _r2(end_v - start_v)


def _cum_ratio(rows: list[dict[str, Any]], num_key: str, den_key: str = "parent_np_mn") -> Optional[float]:
    nums = [r[num_key] for r in rows if r.get(num_key) is not None and r.get(den_key) is not None]
    dens = [r[den_key] for r in rows if r.get(num_key) is not None and r.get(den_key) is not None]
    if not nums or not dens or sum(dens) <= 0:
        return None
    return _r2(sum(nums) / sum(dens))


def _summarize_anchor(annual_by_yr: dict[int, dict[str, Any]], anchor_fy: int) -> dict[str, Any]:
    base = annual_by_yr.get(anchor_fy)
    if not base:
        return {"anchor_fy": f"FY{anchor_fy}", "status": "missing_anchor"}

    max_avail = max(annual_by_yr.keys())
    fy3_target = anchor_fy + 3
    fy5_target = anchor_fy + 5
    row3 = annual_by_yr.get(fy3_target)
    row5 = annual_by_yr.get(fy5_target)
    eff_end_yr = fy5_target if row5 is not None else min(max_avail, fy5_target)
    eff_years = eff_end_yr - anchor_fy
    eff_end_row = annual_by_yr.get(eff_end_yr)

    if row5 is not None:
        status = "complete_5y"
        pending_fy = ""
    elif row3 is not None and eff_years >= 4:
        status = f"partial_{eff_years}y_pending_5y"
        pending_fy = f"FY{fy5_target}"
    elif row3 is not None:
        status = "complete_3y_pending_5y"
        pending_fy = f"FY{fy5_target}"
    else:
        status = f"partial_{eff_years}y"
        pending_fy = f"FY{fy3_target}/FY{fy5_target}"

    rows_3 = [annual_by_yr[y] for y in range(anchor_fy + 1, anchor_fy + 4) if y in annual_by_yr]
    rows_e = [annual_by_yr[y] for y in range(anchor_fy + 1, eff_end_yr + 1) if y in annual_by_yr]

    return {
        "anchor_fy": f"FY{anchor_fy}",
        "end_3y_fy": f"FY{fy3_target}" if row3 else "",
        "end_long_fy": f"FY{eff_end_yr}" if eff_end_row else "",
        "long_years": eff_years,
        "status": status,
        "pending_fy": pending_fy,
        "rev_cagr_3y_pct": _cagr_pct(base["revenue_mn"], row3["revenue_mn"], 3) if row3 else None,
        "rev_cagr_long_pct": _cagr_pct(base["revenue_mn"], eff_end_row["revenue_mn"], eff_years) if (eff_end_row and eff_years > 0) else None,
        "gm_delta_3y_pp": _delta(row3["gross_margin_pct"], base["gross_margin_pct"]) if row3 else None,
        "gm_delta_long_pp": _delta(eff_end_row["gross_margin_pct"], base["gross_margin_pct"]) if eff_end_row else None,
        "gs_spread_basis": base.get("gs_spread_basis") or (eff_end_row.get("gs_spread_basis") if eff_end_row else ""),
        "gs_spread_delta_3y_pp": _delta(row3["gs_spread_pct"], base["gs_spread_pct"]) if row3 else None,
        "gs_spread_delta_long_pp": _delta(eff_end_row["gs_spread_pct"], base["gs_spread_pct"]) if eff_end_row else None,
        "opm_delta_3y_pp": _delta(row3["operating_margin_pct"], base["operating_margin_pct"]) if row3 else None,
        "opm_delta_long_pp": _delta(eff_end_row["operating_margin_pct"], base["operating_margin_pct"]) if eff_end_row else None,
        "roic_delta_3y_pp": _delta(row3["roic_pct"], base["roic_pct"]) if row3 else None,
        "roic_delta_long_pp": _delta(eff_end_row["roic_pct"], base["roic_pct"]) if eff_end_row else None,
        "roe_delta_3y_pp": _delta(row3["roe_pct"], base["roe_pct"]) if row3 else None,
        "roe_delta_long_pp": _delta(eff_end_row["roe_pct"], base["roe_pct"]) if eff_end_row else None,
        "cum_ocf_to_np_3y": _cum_ratio(rows_3, "ocf_mn"),
        "cum_ocf_to_np_long": _cum_ratio(rows_e, "ocf_mn"),
        "cum_fcf_to_np_3y": _cum_ratio(rows_3, "fcf_mn"),
        "cum_fcf_to_np_long": _cum_ratio(rows_e, "fcf_mn"),
        "ar_rev_delta_3y_pp": _delta(row3["ar_to_rev_pct"], base["ar_to_rev_pct"]) if row3 else None,
        "ar_rev_delta_long_pp": _delta(eff_end_row["ar_to_rev_pct"], base["ar_to_rev_pct"]) if eff_end_row else None,
        "dio_delta_3y_days": _delta(row3["dio_days"], base["dio_days"]) if row3 else None,
        "dio_delta_long_days": _delta(eff_end_row["dio_days"], base["dio_days"]) if eff_end_row else None,
    }


def infer_moat_trajectory_from_actuals(anchor_summary: dict[str, Any]) -> tuple[str, list[str]]:
    """Deterministic objective moat trajectory classifier from 3Y/5Y actual financials."""
    reasons: list[str] = []
    erode_flags = 0
    severe_erode = False

    rev_cagr = anchor_summary.get("rev_cagr_long_pct")
    if rev_cagr is None:
        rev_cagr = anchor_summary.get("rev_cagr_3y_pct")
    gm_d = anchor_summary.get("gm_delta_long_pp")
    if gm_d is None:
        gm_d = anchor_summary.get("gm_delta_3y_pp")
    gs_d = anchor_summary.get("gs_spread_delta_long_pp")
    if gs_d is None:
        gs_d = anchor_summary.get("gs_spread_delta_3y_pp")
    opm_d = anchor_summary.get("opm_delta_long_pp")
    if opm_d is None:
        opm_d = anchor_summary.get("opm_delta_3y_pp")
    roic_d = anchor_summary.get("roic_delta_long_pp")
    if roic_d is None:
        roic_d = anchor_summary.get("roic_delta_3y_pp")
    roe_d = anchor_summary.get("roe_delta_long_pp")
    if roe_d is None:
        roe_d = anchor_summary.get("roe_delta_3y_pp")
    fcf_np = anchor_summary.get("cum_fcf_to_np_3y")
    ocf_np = anchor_summary.get("cum_ocf_to_np_long")
    if ocf_np is None:
        ocf_np = anchor_summary.get("cum_ocf_to_np_3y")

    ret_d = roic_d if roic_d is not None else roe_d
    ret_lbl = "ROIC" if roic_d is not None else "ROE"

    if rev_cagr is not None and rev_cagr < 0:
        erode_flags += 1
        reasons.append(f"营收复合增速为负（{rev_cagr:+.2f}%）")
    if gm_d is not None and gm_d <= -4.0:
        erode_flags += 1
        reasons.append(f"毛利率大幅下行（{gm_d:+.2f}pp）")
        if gm_d <= -7.0:
            severe_erode = True
    if gs_d is not None and gs_d <= -4.0:
        erode_flags += 1
        reasons.append(f"{anchor_summary.get('gs_spread_basis') or '毛销差'}收窄（{gs_d:+.2f}pp）")
    if opm_d is not None and opm_d <= -8.0:
        erode_flags += 1
        severe_erode = True
        reasons.append(f"营业利润率深幅回落（{opm_d:+.2f}pp）")
    if ret_d is not None and ret_d <= -6.0:
        erode_flags += 1
        reasons.append(f"{ret_lbl} 中枢明显下降（{ret_d:+.2f}pp）")
        if ret_d <= -10.0:
            severe_erode = True
    if rev_cagr is not None and rev_cagr <= -3.0 and ret_d is not None and ret_d <= -4.0:
        severe_erode = True
    if fcf_np is not None and fcf_np < 0.30 and ret_d is not None and ret_d < -2.0:
        erode_flags += 1
        reasons.append(f"3Y 累计自由现金流转化偏弱（{fcf_np:.2f}）且回报下滑")

    if severe_erode or erode_flags >= 2:
        return "eroding", reasons

    margin_up = (gm_d is not None and gm_d >= 1.0) or (gs_d is not None and gs_d >= 1.0) or (opm_d is not None and opm_d >= 1.5)
    if (
        rev_cagr is not None and rev_cagr >= 8.0
        and margin_up
        and (ret_d is None or ret_d >= -1.0)
        and (ocf_np is None or ocf_np >= 0.85)
    ):
        w_reasons = [f"营收 CAGR {rev_cagr:+.2f}%"]
        if gm_d is not None and gm_d >= 1.0:
            w_reasons.append(f"毛利率 {gm_d:+.2f}pp")
        if opm_d is not None and opm_d >= 1.5:
            w_reasons.append(f"营业利润率 {opm_d:+.2f}pp")
        if ocf_np is not None:
            w_reasons.append(f"累计 OCF/净利 {ocf_np:.2f}")
        return "widening", w_reasons

    s_reasons: list[str] = []
    if rev_cagr is not None:
        s_reasons.append(f"营收 CAGR {rev_cagr:+.2f}%")
    if gm_d is not None:
        s_reasons.append(f"毛利率 {gm_d:+.2f}pp")
    if ret_d is not None:
        s_reasons.append(f"{ret_lbl} {ret_d:+.2f}pp")
    return "stable", s_reasons or ["核心指标区间波动，未触发侵蚀或显著加宽阈值"]


def _fetch_market_footnote(case: CaseSpec, anchor_date: str, *, end_as_of: str) -> dict[str, Any]:
    """Informational-only 3Y/5Y price return & max drawdown (NEVER scored!)."""
    try:
        sys_dp = str(DATA_PIPELINE_DIR / "scripts")
        if sys_dp not in sys.path:
            sys.path.insert(0, sys_dp)
        bars: list[dict[str, Any]] = []
        basis = ""
        if case.market in ("cn", "hk"):
            from providers.tencent_kline import TencentKline, _parse_bar

            tk = TencentKline()
            cur_end = end_as_of
            seen: set[str] = set()
            for _ in range(12):
                page = tk._fetch_page(case.symbol, "day", anchor_date, cur_end, 640, "hfq")
                if not page:
                    break
                first_d = str(page[0][0])
                added = 0
                for raw_row in page:
                    b = _parse_bar(raw_row)
                    if b and b["date"] not in seen and anchor_date <= b["date"] <= end_as_of:
                        seen.add(b["date"])
                        bars.append(b)
                        added += 1
                if first_d <= anchor_date or added == 0:
                    break
                cur_end = (date.fromisoformat(first_d) - timedelta(days=1)).isoformat()
            basis = "后复权（含分红拆股，腾讯日K分页）"
        else:
            from providers.sina_us_kline import SinaUsKline

            sk = SinaUsKline()
            env = sk.fetch("kline", case.symbol, start=anchor_date, end=end_as_of, fq="none")
            bars = [b for b in (env.data or {}).get("bars") or [] if b.get("date") and (b.get("last") or b.get("close"))]
            post_splits = {"usAAPL": [("2020-08-31", 4.0)]}.get(case.symbol, [])
            applied: list[str] = []
            for sd, factor in post_splits:
                if anchor_date < sd <= end_as_of:
                    applied.append(f"{sd} 1拆{int(factor)}")
                    for b in bars:
                        if str(b["date"]) >= sd:
                            val = float(b.get("last") or b.get("close")) * factor
                            b["last"] = val
                            b["close"] = val
            basis = (
                f"不复权股价（已修正 {', '.join(applied)}，不含分红）"
                if applied
                else "不复权参考（仅行情参照，不含美股分红）"
            )
        if len(bars) < 2:
            return {"note": "行情数据不足", "scored": False}
        bars.sort(key=lambda b: str(b["date"]))
        start_d = str(bars[0]["date"])
        start_px = float(bars[0].get("last") or bars[0].get("close"))
        if start_px <= 0:
            return {"note": "起始价异常", "scored": False}

        def _window_stats(years: int) -> Optional[dict[str, Any]]:
            target = (date.fromisoformat(anchor_date) + timedelta(days=int(365.25 * years))).isoformat()
            sub = [b for b in bars if str(b["date"]) <= target]
            if len(sub) < 20 or str(sub[-1]["date"]) < (date.fromisoformat(target) - timedelta(days=45)).isoformat():
                return None
            pxs = [float(b.get("last") or b.get("close")) for b in sub]
            peak = pxs[0]
            mdd = 0.0
            for px in pxs:
                if px > peak:
                    peak = px
                if peak > 0:
                    dd = (px / peak - 1.0) * 100.0
                    if dd < mdd:
                        mdd = dd
            ret = (pxs[-1] / start_px - 1.0) * 100.0
            return {"end_date": str(sub[-1]["date"]), "total_return_pct": _r2(ret), "max_drawdown_pct": _r2(mdd)}

        return {
            "basis": basis,
            "start_date": start_d,
            "start_price": _r2(start_px),
            "y3": _window_stats(3),
            "y5": _window_stats(5),
            "scored": False,
        }
    except Exception as exc:
        return {"note": f"跳过行情注脚（{type(exc).__name__}）", "scored": False}


def compute_actual_3y5y(
    case: CaseSpec,
    bundle: dict[str, Any],
    *,
    t_final_as_of: Optional[str] = None,
    market_footnote: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Compute strictly objective 3Y/5Y actual financial scorecard from an isolated full bundle."""
    fields = bundle.get("fields") or {}
    meta = bundle.get("meta") or {}
    market = case.market
    ccy = str(meta.get("currency") or "USD").upper()
    t0_date = case.observation_dates[0]
    base_fy = _latest_fy_disclosed_by(bundle, t0_date)
    all_fys = _all_fy_years(fields)
    if base_fy is None:
        base_fy = min(all_fys) if all_fys else int(t0_date[:4]) - 1
    final_fy = _latest_fy_disclosed_by(bundle, t_final_as_of) if t_final_as_of else base_fy
    if final_fy is None:
        final_fy = base_fy

    max_needed = max(base_fy + 5, final_fy + 5)
    annual_rows = [
        _build_annual_record(fields, market, fy)
        for fy in all_fys
        if base_fy <= fy <= max_needed
    ]
    annual_by_yr = {r["year"]: r for r in annual_rows}

    anchor_t0 = _summarize_anchor(annual_by_yr, base_fy)
    inferred_traj, traj_reasons = infer_moat_trajectory_from_actuals(anchor_t0)
    anchor_t_final = _summarize_anchor(annual_by_yr, final_fy) if final_fy != base_fy else None
    gt_traj = str(case.ground_truth.get("true_moat_trajectory") or "").lower()

    def _fam(t: str) -> str:
        return "eroding" if t == "eroding" else "non_eroding"

    return {
        "case_id": case.case_id,
        "symbol": case.symbol,
        "name": case.name,
        "market": market,
        "split": case.split,
        "currency": ccy,
        "as_of_actual": str(meta.get("as_of") or ""),
        "data_through_actual": str(meta.get("data_through") or ""),
        "t0_date": t0_date,
        "t_final_date": t_final_as_of or t0_date,
        "annual_series": annual_rows,
        "anchor_t0": anchor_t0,
        "anchor_t_final": anchor_t_final,
        "objective_moat_trajectory": inferred_traj,
        "objective_moat_reasons": traj_reasons,
        "ground_truth_label": case.ground_truth,
        "gt_exact_match": inferred_traj == gt_traj,
        "gt_direction_family_match": _fam(inferred_traj) == _fam(gt_traj),
        "market_footnote": market_footnote or {"note": "未拉取", "scored": False},
    }


def extract_h_rows_and_b6(report_3r_text: str) -> tuple[list[dict[str, str]], list[str]]:
    h_rows: list[dict[str, str]] = []
    b6_lines: list[str] = []
    in_b6 = False
    for raw in report_3r_text.splitlines():
        s = raw.strip()
        if re.match(r"^#{2,4}\s+.*B6|侵蚀因子", s):
            in_b6 = True
            continue
        if in_b6 and re.match(r"^#{2,4}\s+", s):
            in_b6 = False
        if in_b6 and s.startswith(("-", "*", "•")) and len(s) > 4:
            b6_lines.append(s.lstrip("-*• ").strip()[:260])
        if re.match(r"^\|\s*H\d+\s*\|", s):
            cols = [c.strip() for c in s.strip("|").split("|")]
            if len(cols) >= 3:
                h_rows.append({
                    "h_id": cols[0],
                    "dimension": cols[1] if len(cols) > 1 else "",
                    "trigger_condition": cols[2] if len(cols) > 2 else "",
                    "window": cols[3] if len(cols) > 3 else "",
                    "action": cols[4] if len(cols) > 4 else "",
                })
    return h_rows, b6_lines[:5]


def _unit_to_mn(val: float, unit_str: str) -> float:
    u = unit_str.strip()
    if "亿" in u:
        return val * 100.0
    if "万" in u:
        return val * 0.01
    return val


def _evaluate_h_row(
    row: dict[str, str],
    post_rows: list[dict[str, Any]],
    *,
    pending_fy: str,
) -> dict[str, Any]:
    """Mechanically check quantifiable financial thresholds in an H1-H5 row against actual FY+1..FY+5."""
    cond = f"{row['dimension']} {row['trigger_condition']}"
    txt = row["trigger_condition"]
    consecutive_2 = bool(re.search(r"连续\s*(?:2|两)\s*年", txt))
    checks: list[dict[str, Any]] = []

    def _run_lt(label: str, key: str, thresh: float, unit_sfx: str) -> None:
        pts = [(r["fy"], r.get(key)) for r in post_rows if r.get(key) is not None]
        if not pts:
            return
        breaches = [(fy, v) for fy, v in pts if v < thresh]
        if consecutive_2:
            hit = False
            hit_desc = ""
            for i in range(len(pts) - 1):
                if pts[i][1] < thresh and pts[i + 1][1] < thresh:
                    hit = True
                    hit_desc = f"{pts[i][0]}={pts[i][1]}{unit_sfx}, {pts[i+1][0]}={pts[i+1][1]}{unit_sfx}"
                    break
        else:
            hit = bool(breaches)
            hit_desc = ", ".join(f"{fy}={v}{unit_sfx}" for fy, v in breaches[:3])
        min_pt = min(pts, key=lambda x: x[1])
        max_pt = max(pts, key=lambda x: x[1])
        checks.append({
            "metric": label,
            "rule": f"{'连续2年 ' if consecutive_2 else ''}< {thresh:g}{unit_sfx}",
            "triggered": hit,
            "evidence": hit_desc if hit else f"实绩区间 {min_pt[1]}{unit_sfx}（{min_pt[0]}）– {max_pt[1]}{unit_sfx}（{max_pt[0]}）",
        })

    def _run_gt(label: str, key: str, thresh: float, unit_sfx: str) -> None:
        pts = [(r["fy"], r.get(key)) for r in post_rows if r.get(key) is not None]
        if not pts:
            return
        breaches = [(fy, v) for fy, v in pts if v > thresh]
        if consecutive_2:
            hit = False
            hit_desc = ""
            for i in range(len(pts) - 1):
                if pts[i][1] > thresh and pts[i + 1][1] > thresh:
                    hit = True
                    hit_desc = f"{pts[i][0]}={pts[i][1]}{unit_sfx}, {pts[i+1][0]}={pts[i+1][1]}{unit_sfx}"
                    break
        else:
            hit = bool(breaches)
            hit_desc = ", ".join(f"{fy}={v}{unit_sfx}" for fy, v in breaches[:3])
        min_pt = min(pts, key=lambda x: x[1])
        max_pt = max(pts, key=lambda x: x[1])
        checks.append({
            "metric": label,
            "rule": f"{'连续2年 ' if consecutive_2 else ''}> {thresh:g}{unit_sfx}",
            "triggered": hit,
            "evidence": hit_desc if hit else f"实绩区间 {min_pt[1]}{unit_sfx}（{min_pt[0]}）– {max_pt[1]}{unit_sfx}（{max_pt[0]}）",
        })

    _SEG_PREFIX_RE = re.compile(
        r"(?:分部|区域|板块|业务线|产品线|品类|单品|子业务|门店|单店|"
        r"增值服务|境外|海外|大中华|美洲|亚太|欧洲|日本|服务业务|硬件|设备|"
        r"到店酒旅|新业务|外卖|广告|云业务|游戏|国内)"
    )

    def _clause_prefix_before(pos: int) -> str:
        prefix = txt[:pos]
        parts = re.split(r"[，；;。]|(?:\s或\s)|或", prefix)
        return parts[-1] if parts else prefix

    # Gross margin < X% (skip segment-scoped clauses like 增值服务毛利率)
    for m in re.finditer(r"(?:^|[，；;、或且\s])([^，；;、或且]{0,8}?)(?:综合)?毛利率[^%]{0,16}?(?:跌破|低于|降至)\s*(\d+(?:\.\d+)?)\s*%", txt):
        if _SEG_PREFIX_RE.search(m.group(1)) or _SEG_PREFIX_RE.search(_clause_prefix_before(m.start())):
            continue
        _run_lt("毛利率", "gross_margin_pct", float(m.group(2)), "%")
    # Gross-sell spread < X%
    for m in re.finditer(r"毛销差[^%]{0,16}?(?:跌破|低于|降至)\s*(\d+(?:\.\d+)?)\s*%", txt):
        _run_lt("毛销差", "gs_spread_pct", float(m.group(1)), "%")
    # Operating margin < X% (skip segment-scoped clauses like 到店酒旅经营利润率)
    for m in re.finditer(r"(?:^|[，；;、或且\s])([^，；;、或且]{0,8}?)(?:合并)?营业利润率[^%]{0,16}?(?:跌破|低于|降至)\s*(\d+(?:\.\d+)?)\s*%", txt):
        if _SEG_PREFIX_RE.search(m.group(1)) or _SEG_PREFIX_RE.search(_clause_prefix_before(m.start())):
            continue
        _run_lt("营业利润率", "operating_margin_pct", float(m.group(2)), "%")
    # ROIC / ROE < X%
    for m in re.finditer(r"\bROIC\b[^%]{0,14}?(?:跌破|低于)\s*(\d+(?:\.\d+)?)\s*%", txt, re.I):
        _run_lt("ROIC", "roic_pct", float(m.group(1)), "%")
    for m in re.finditer(r"\bROE\b[^%]{0,14}?(?:跌破|低于)\s*(\d+(?:\.\d+)?)\s*%", txt, re.I):
        _run_lt("ROE", "roe_pct", float(m.group(1)), "%")
    # FCF < X 亿 (allow digits like "连续 2 年" between FCF and 低于)
    for m in re.finditer(r"(?:自由现金流|FCF)[^。；;]{0,20}?(?:低于|跌破|小于)\s*(-?\d+(?:\.\d+)?)\s*(亿|万)?", txt, re.I):
        th_mn = _unit_to_mn(float(m.group(1)), m.group(2) or "")
        if m.group(2) and ("亿" in m.group(2) or "万" in m.group(2)):
            _run_lt("自由现金流(mn)", "fcf_mn", th_mn, "M")
    # Inventory > X 亿
    for m in re.finditer(r"存货[^。；;0-9]{0,14}?(?:超过|突破|高于|大于)\s*(\d+(?:\.\d+)?)\s*(亿|万)", txt):
        th_mn = _unit_to_mn(float(m.group(1)), m.group(2))
        _run_gt("存货(mn)", "inventory_mn", th_mn, "M")
    # AR/Revenue > X%
    for m in re.finditer(r"应收[^%]{0,18}?占比[^%]{0,10}?(?:超过|突破|高于|大于)\s*(\d+(?:\.\d+)?)\s*%", txt):
        _run_gt("应收/营收", "ar_to_rev_pct", float(m.group(1)), "%")
    # Revenue negative growth (skip segment-scoped clauses like 境外营收出现年度负增长)
    for clause in re.split(r"[，；;]|(?:\s或\s)", txt):
        if re.search(r"(?:营收|收入)", clause) and re.search(r"(?:负增长|未止跌转正|同比下滑)", clause):
            if _SEG_PREFIX_RE.search(clause):
                continue
            pts = [(r["fy"], r.get("rev_yoy_pct")) for r in post_rows if r.get("rev_yoy_pct") is not None]
            if pts:
                negs = [(fy, v) for fy, v in pts if v < 0]
                if consecutive_2:
                    hit = any(pts[i][1] < 0 and pts[i + 1][1] < 0 for i in range(len(pts) - 1))
                else:
                    hit = bool(negs)
                ev = ", ".join(f"{fy}={v:+.1f}%" for fy, v in (negs[:3] if negs else pts))
                checks.append({
                    "metric": "总营收同比",
                    "rule": f"{'连续2年 ' if consecutive_2 else ''}< 0%",
                    "triggered": hit,
                    "evidence": ev,
                })
                break

    if not post_rows:
        status = "⏳ 验证窗口未满"
    elif checks:
        if any(c["triggered"] for c in checks):
            status = "🚨 触发证伪（已发生）"
        else:
            status = "🛡️ 守住未破（未触发）"
    else:
        status = "📋 非三表经营/事件指标（附财务近邻）"

    # Provide closest financial proxy note for operational/event items
    proxy = ""
    if not checks and post_rows:
        last_r = post_rows[-1]
        proxy = f"窗口末 {last_r['fy']}: 营收YoY={last_r['rev_yoy_pct']}%, 毛利率={last_r['gross_margin_pct']}%, OCF/净利={last_r['ocf_to_np']}"
    if status == "🛡️ 守住未破（未触发）" and pending_fy:
        status = f"🛡️ 目前守住（{pending_fy}待满）"

    return {
        **row,
        "status": status,
        "checks": checks,
        "proxy_note": proxy,
    }


def audit_case_against_actual(
    case: CaseSpec,
    actual: dict[str, Any],
    *,
    case_run_path: Optional[Path] = None,
) -> dict[str, Any]:
    pred: dict[str, Any] = {
        "has_run": False,
        "final_action": "",
        "steps_count": 0,
        "t_final_as_of": case.observation_dates[0],
        "rating_3r": "未知",
        "risk_grade": "未知",
        "moat_direction": "待确认",
        "b6_lines": [],
        "h_audits": [],
        "quarterly_steps": [],
    }
    if case_run_path and case_run_path.is_file():
        cr = json.loads(case_run_path.read_text(encoding="utf-8"))
        steps = cr.get("steps") or []
        pred["has_run"] = bool(steps)
        pred["final_action"] = str(cr.get("final_action") or "")
        pred["steps_count"] = len(steps)
        pred["quarterly_steps"] = cr.get("quarterly_steps") or []
        if steps:
            last = steps[-1]
            pred["t_final_as_of"] = str(last.get("as_of") or case.observation_dates[0])
            parsed = last.get("parsed") or {}
            r3_path = Path(str(last.get("report_3r_path") or ""))
            rs_path = Path(str(last.get("report_rs_path") or ""))
            if not parsed and (r3_path.is_file() or rs_path.is_file()):
                parsed = parse_rehearsal_reports(r3_path, rs_path)
            pred["rating_3r"] = str(parsed.get("rating_3r") or "未知")
            pred["risk_grade"] = str(parsed.get("risk_grade") or "未知")
            pred["moat_direction"] = str(parsed.get("moat_direction") or "待确认")
            if r3_path.is_file():
                r3_txt = r3_path.read_text(encoding="utf-8", errors="ignore")
                h_rows, b6_lines = extract_h_rows_and_b6(r3_txt)
                pred["b6_lines"] = b6_lines
                # Evaluate H rows strictly against FYs AFTER the decision year
                anc = actual.get("anchor_t_final") or actual.get("anchor_t0") or {}
                anc_yr = int(str(anc.get("anchor_fy") or "FY0")[2:] or 0)
                post_rows = [r for r in actual.get("annual_series") or [] if r["year"] > anc_yr and r["year"] <= anc_yr + 5]
                pending_fy = str(anc.get("pending_fy") or "")
                pred["h_audits"] = [_evaluate_h_row(hr, post_rows, pending_fy=pending_fy) for hr in h_rows]

    h_aud = pred["h_audits"]
    h_trig = sum(1 for h in h_aud if h["status"].startswith("🚨"))
    h_held = sum(1 for h in h_aud if h["status"].startswith("🛡️"))
    h_ops = sum(1 for h in h_aud if h["status"].startswith("📋"))

    return {
        "case_id": case.case_id,
        "symbol": case.symbol,
        "name": case.name,
        "market": case.market,
        "prediction": pred,
        "h_stats": {"total": len(h_aud), "triggered": h_trig, "held": h_held, "operational_event": h_ops},
        "actual": actual,
    }


def _fmt_mn(v: Optional[float], ccy: str) -> str:
    if v is None:
        return "—"
    if ccy == "CNY":
        return f"{v / 100.0:.2f}亿"
    return f"{v / 1000.0:.2f}B" if abs(v) >= 1000 else f"{v:.1f}M"


def _fmt_pct(v: Optional[float], signed: bool = False) -> str:
    if v is None:
        return "—"
    return f"{v:+.2f}%" if signed else f"{v:.2f}%"


def _fmt_pp(v: Optional[float]) -> str:
    if v is None:
        return "—"
    return f"{v:+.2f}pp"


def render_outcomes_markdown(audits: list[dict[str, Any]], *, title: str, as_of: str) -> str:
    lines: list[str] = [
        f"# {title}",
        "",
        f"> 实绩数据截止：`{as_of}`（物理隔离目录 `outcomes/`，永不回流时空胶囊）｜主口径：财报原文一手口径（US SEC XBRL 10-K/10-Q；CN/HK 年报原件 L1 优先）｜股价回报仅作底部参考注释、不进主分。",
        "",
        "## 一、总览对照表（模拟预判 vs 3Y/5Y 客观财务轨迹 vs 人工标注）",
        "",
        "| 案例 | 拍板时点 / 步数 | 模拟结论（3R / 排雷 / 护城河） | 3Y/5Y 客观财务轨迹 | `cases_v1` 标注 | 标注背书 | `H1–H5` 核销（触发/守住/事件） |",
        "|---|---|---|---|---|---|---|",
    ]
    backed_cnt = 0
    fam_cnt = 0
    tot_trig = 0
    tot_held = 0
    tot_ops = 0

    for a in audits:
        p = a["prediction"]
        act = a["actual"]
        anc = act["anchor_t0"]
        if act["gt_exact_match"]:
            backed_cnt += 1
        if act["gt_direction_family_match"]:
            fam_cnt += 1
        hs = a["h_stats"]
        tot_trig += hs["triggered"]
        tot_held += hs["held"]
        tot_ops += hs["operational_event"]
        gt_lbl = act["ground_truth_label"].get("true_moat_trajectory", "")
        bk = "✅ 精确一致" if act["gt_exact_match"] else ("⚠️ 同向不同档" if act["gt_direction_family_match"] else "❌ 分歧待复核")
        st_tag = f"（{anc['pending_fy']}待满）" if anc.get("pending_fy") else ""
        lines.append(
            f"| **{a['name']}** (`{a['case_id']}`) | `{p['t_final_as_of']}` ({p['steps_count']}步) | "
            f"{p['rating_3r']} / {p['risk_grade']} / {p['moat_direction']} | "
            f"`{act['objective_moat_trajectory']}`{st_tag} | `{gt_lbl}` | {bk} | "
            f"{hs['triggered']} / {hs['held']} / {hs['operational_event']} |"
        )

    n = max(1, len(audits))
    lines.extend([
        "",
        f"- **客观财务背书统计**：精确一致 **{backed_cnt}/{len(audits)}**（{backed_cnt/n*100:.1f}%），方向同簇（侵蚀 vs 非侵蚀） **{fam_cnt}/{len(audits)}**（{fam_cnt/n*100:.1f}%）。",
        f"- **`H1–H5` 预警统计**：累计触发证伪 **{tot_trig}** 条｜守住未破 **{tot_held}** 条｜非三表经营/事件指标 **{tot_ops}** 条。",
        "",
        "---",
        "",
        "## 二、逐家「时光机预判 vs 3/5 年后真实结局」对照卡",
    ])

    for a in audits:
        p = a["prediction"]
        act = a["actual"]
        ccy = act["currency"]
        anc0 = act["anchor_t0"]
        ancf = act.get("anchor_t_final")
        gs_lbl = anc0.get("gs_spread_basis") or "毛销差"
        lines.extend([
            "",
            f"### {a['name']}（`{a['symbol']}` · `{a['case_id']}` · {ccy}）",
            "",
            f"- **模拟预判**：`{p['t_final_as_of']}` 拍板（共 {p['steps_count']} 步，`{p['final_action']}`）→ **{p['rating_3r']} / {p['risk_grade']} / 护城河{p['moat_direction']}**",
            f"- **客观 3Y/5Y 财务轨迹**：**`{act['objective_moat_trajectory']}`**（{'；'.join(act['objective_moat_reasons'])}）｜`cases_v1` 标注：`{act['ground_truth_label'].get('true_moat_trajectory')}`（{act['ground_truth_label'].get('true_class')}）",
            f"- **窗口完整度**：`{anc0['anchor_fy']} → {anc0.get('end_3y_fy') or '—'} (+3Y) / {anc0.get('end_long_fy') or '—'} (+{anc0.get('long_years')}Y)`｜状态：`{anc0['status']}`" + (f"（待披露：`{anc0['pending_fy']}`）" if anc0.get("pending_fy") else ""),
        ])
        if a["case_id"] == "us_ibm_2015":
            lines.append("- **口径说明**：SEC XBRL 中 IBM `FY2019–FY2020` 营收（57.71B / 55.18B）系 2021 年分拆 Kyndryl 后重述的持续经营口径；`FY2018` 及之前为分拆前口径，跨界对比时请注意可比性。")
        rev_notes = sorted({r["rev_note"] for r in act["annual_series"] if r.get("rev_note")})
        if rev_notes:
            lines.append(f"- **口径说明**：{'；'.join(rev_notes)}。")
        lines.extend([
            "",
            f"| 财年 | 营收 ({ccy}) | YoY | 毛利率 | {gs_lbl} | 营业利润率 | ROIC | ROE | OCF/净利 | FCF/净利 | 应收/营收 | DIO(天) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for r in act["annual_series"]:
            lines.append(
                f"| {r['fy']} | {_fmt_mn(r['revenue_mn'], ccy)} | {_fmt_pct(r['rev_yoy_pct'], True)} | "
                f"{_fmt_pct(r['gross_margin_pct'])} | {_fmt_pct(r['gs_spread_pct'])} | {_fmt_pct(r['operating_margin_pct'])} | "
                f"{_fmt_pct(r['roic_pct'])} | {_fmt_pct(r['roe_pct'])} | "
                f"{r['ocf_to_np'] if r['ocf_to_np'] is not None else '—'} | {r['fcf_to_np'] if r['fcf_to_np'] is not None else '—'} | "
                f"{_fmt_pct(r['ar_to_rev_pct'])} | {r['dio_days'] if r['dio_days'] is not None else '—'} |"
            )

        lines.extend([
            "",
            "| 锚点轴 | 营收 CAGR (+3Y / +长) | 毛利率 Δ | " + f"{gs_lbl} Δ | 营业利润率 Δ | ROIC Δ | ROE Δ | 累计 OCF/净利 | 累计 FCF/净利 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for lbl, anc in [("固定 `T0`", anc0)] + ([("拍板后 `T_final`", ancf)] if ancf else []):
            lines.append(
                f"| {lbl} (`{anc['anchor_fy']}`) | {_fmt_pct(anc['rev_cagr_3y_pct'], True)} / {_fmt_pct(anc['rev_cagr_long_pct'], True)} | "
                f"{_fmt_pp(anc['gm_delta_3y_pp'])} / {_fmt_pp(anc['gm_delta_long_pp'])} | "
                f"{_fmt_pp(anc['gs_spread_delta_3y_pp'])} / {_fmt_pp(anc['gs_spread_delta_long_pp'])} | "
                f"{_fmt_pp(anc['opm_delta_3y_pp'])} / {_fmt_pp(anc['opm_delta_long_pp'])} | "
                f"{_fmt_pp(anc['roic_delta_3y_pp'])} / {_fmt_pp(anc['roic_delta_long_pp'])} | "
                f"{_fmt_pp(anc['roe_delta_3y_pp'])} / {_fmt_pp(anc['roe_delta_long_pp'])} | "
                f"{anc['cum_ocf_to_np_3y'] or '—'} / {anc['cum_ocf_to_np_long'] or '—'} | "
                f"{anc['cum_fcf_to_np_3y'] or '—'} / {anc['cum_fcf_to_np_long'] or '—'} |"
            )

        if p["b6_lines"]:
            lines.extend(["", "**模拟期 B6 侵蚀因子摘要**："])
            for bl in p["b6_lines"][:3]:
                lines.append(f"- {bl}")

        if p["h_audits"]:
            lines.extend([
                "",
                "| 编号 | 监测维度 | 触发阈值（模拟期设定） | 事后核销状态 | 真实财报证据 |",
                "|---|---|---|---|---|",
            ])
            for ha in p["h_audits"]:
                if ha["checks"]:
                    ev_txt = "；".join(f"{c['metric']} {c['rule']} → {c['evidence']}" for c in ha["checks"])
                else:
                    ev_txt = ha["proxy_note"] or "需结合经营/事件公告人工复核"
                lines.append(
                    f"| `{ha['h_id']}` | {ha['dimension'][:40]} | {ha['trigger_condition'][:90]} | {ha['status']} | {ev_txt} |"
                )

        mf = act.get("market_footnote") or {}
        if mf.get("y3") or mf.get("y5"):
            y3 = mf.get("y3") or {}
            y5 = mf.get("y5") or {}
            lines.extend([
                "",
                f"> **市场先生参考注脚（不进主分）**：口径 `{mf.get('basis')}`，起算 `{mf.get('start_date')}`"
                + (f"｜+3Y 总回报 `{y3['total_return_pct']:+.1f}%`（最大回撤 `{y3['max_drawdown_pct']:.1f}%`，截至 `{y3['end_date']}`）" if y3 else "")
                + (f"｜+5Y 总回报 `{y5['total_return_pct']:+.1f}%`（最大回撤 `{y5['max_drawdown_pct']:.1f}%`，截至 `{y5['end_date']}`）" if y5 else ""),
            ])
        elif mf.get("note"):
            lines.extend(["", f"> **市场先生参考注脚（不进主分）**：{mf['note']}"])

    return "\n".join(lines) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Build isolated 3Y/5Y actual outcomes and audit rehearsal predictions.")
    ap.add_argument("--cases", default=str(DEFAULT_CASES))
    ap.add_argument("--split", choices=("train", "holdout", "all"), default="train")
    ap.add_argument("--case", default="")
    ap.add_argument("--run-tag", default="iter1_v2")
    ap.add_argument("--run-override", action="append", default=[], help="case_id=run_tag override")
    ap.add_argument("--as-of", default=str(date.today()))
    ap.add_argument("--work-root", default="")
    ap.add_argument("--prod-ir-root", default=str(DEFAULT_PROD_IR_ROOT))
    ap.add_argument("--refresh-bundles", action="store_true")
    ap.add_argument("--skip-market", action="store_true")
    ap.add_argument("--out-report", default="")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    work_root = resolve_work_root(args.work_root or None)
    cases = load_cases(args.cases)
    if args.case:
        cases = [c for c in cases if c.case_id == args.case]
    elif args.split != "all":
        cases = [c for c in cases if c.split == args.split]

    overrides: dict[str, str] = {}
    for item in args.run_override:
        if "=" in item:
            k, v = item.split("=", 1)
            overrides[k.strip()] = v.strip()

    out_dir = work_root / "outcomes"
    out_dir.mkdir(parents=True, exist_ok=True)
    audits: list[dict[str, Any]] = []

    for c in cases:
        eff_tag = overrides.get(c.case_id, args.run_tag)
        case_run_path = work_root / "runs" / eff_tag / c.case_id / "case_run.json"
        t_final_as_of = c.observation_dates[0]
        if case_run_path.is_file():
            cr = json.loads(case_run_path.read_text(encoding="utf-8"))
            if cr.get("steps"):
                t_final_as_of = str(cr["steps"][-1].get("as_of") or t_final_as_of)

        bpath = ensure_outcome_bundle(
            c,
            work_root=work_root,
            prod_ir_root=Path(args.prod_ir_root),
            as_of=args.as_of,
            refresh=args.refresh_bundles,
        )
        bundle = json.loads(bpath.read_text(encoding="utf-8"))
        mf = (
            {"note": "已跳过", "scored": False}
            if args.skip_market
            else _fetch_market_footnote(c, c.observation_dates[0], end_as_of=args.as_of)
        )
        actual = compute_actual_3y5y(c, bundle, t_final_as_of=t_final_as_of, market_footnote=mf)
        (out_dir / f"{c.case_id}_actual_3y5y.json").write_text(
            json.dumps(actual, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        audits.append(audit_case_against_actual(c, actual, case_run_path=case_run_path))

    rep_path = (
        Path(args.out_report)
        if args.out_report
        else (out_dir / "reports" / f"{args.run_tag}_{args.case or args.split}_outcomes_report.md")
    )
    rep_path.parent.mkdir(parents=True, exist_ok=True)
    md = render_outcomes_markdown(
        audits,
        title=f"价值投资刻意练习 · 3Y/5Y 真实结局对照报告（{args.run_tag} · {args.case or args.split}）",
        as_of=args.as_of,
    )
    rep_path.write_text(md, encoding="utf-8")

    summary = {
        "ok": True,
        "as_of": args.as_of,
        "run_tag": args.run_tag,
        "cases_count": len(audits),
        "report_path": str(rep_path),
        "gt_exact_match_count": sum(1 for a in audits if a["actual"]["gt_exact_match"]),
        "gt_family_match_count": sum(1 for a in audits if a["actual"]["gt_direction_family_match"]),
        "cases": [
            {
                "case_id": a["case_id"],
                "objective": a["actual"]["objective_moat_trajectory"],
                "gt": a["actual"]["ground_truth_label"].get("true_moat_trajectory"),
                "gt_exact_match": a["actual"]["gt_exact_match"],
                "h_stats": a["h_stats"],
                "status": a["actual"]["anchor_t0"]["status"],
            }
            for a in audits
        ],
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"Report written: {rep_path}")
        for row in summary["cases"]:
            print(
                f"{row['case_id']:16s} obj={row['objective']:8s} gt={str(row['gt']):8s} "
                f"exact={str(row['gt_exact_match']):5s} status={row['status']:22s} h={row['h_stats']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
