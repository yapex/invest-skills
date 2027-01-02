#!/usr/bin/env python3
"""Single Source of Truth for bundle data-quality assessment, sanity checks (S1-S6), and gap attribution.

Pure Python stdlib (Python 3.10+). Consumed by:
- validate_bundle.py (prevents silent rubber-stamping of blocking missed_extract / basis_anomaly)
- compile_dossier.py (writes data_quality_report.json & injects summary into briefs)
- hydrate_core.py + per-ring hydrate_ring.py (deterministic badge, table superscripts, end-of-report gap table)
- wiki-desk Wave 0 Data Quality Gate
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bundle_io  # noqa: E402

_PROFILES_PATH = _SCRIPT_DIR.parent / "data-quality-profiles.json"

REASON_MISSED_EXTRACT = "missed_extract"
REASON_UNDISCLOSED = "undisclosed"
REASON_BASIS_ANOMALY = "basis_anomaly"
REASON_INDUSTRY_NA = "industry_na"

_GRADE_BADGE = {
    "green": "🟢 数据完整",
    "yellow": "🟡 数据部分缺失",
    "red": "🔴 数据阻断",
}


def load_profiles(path: Optional[Path] = None) -> dict[str, Any]:
    p = path or _PROFILES_PATH
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return {
        "schema_version": "1.0",
        "field_labels_zh": {},
        "core_income_fields": ["total_revenue", "operating_revenue", "operating_cost", "gross_profit", "operating_profit", "parent_net_profit", "net_profit"],
        "core_cashflow_fields": ["operating_cash_flow", "capital_expenditure"],
        "core_balance_fields": ["total_assets", "parent_equity", "cash_and_equivalents"],
        "non_negative_cumulative_fields": ["total_revenue", "operating_revenue", "operating_cost"],
        "non_negative_expense_fields": ["operating_cost", "sell_expense", "admin_expense", "rd_expense", "interest_expense"],
        "markets": {},
        "industry_profiles": {"default": {"label": "通用非金融企业", "industry_na_fields": [], "skip_gross_margin_check": False}},
        "reason_labels_zh": {},
        "field_ring_impact": {},
    }


def _norm_market(meta: dict[str, Any]) -> str:
    m = str(meta.get("market") or "").strip().lower()
    if m in ("cn", "a", "sh", "sz", "a-share", "cn_a"):
        return "cn"
    if m in ("hk", "hkex"):
        return "hk"
    if m in ("us", "nasdaq", "nyse"):
        return "us"
    code = str(meta.get("code") or meta.get("symbol") or "").upper()
    if code.endswith(".HK"):
        return "hk"
    if code.endswith((".SH", ".SZ", ".BJ")):
        return "cn"
    return "cn"


def _detect_industry_profile(meta: dict[str, Any], profiles: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    code = str(meta.get("code") or meta.get("symbol") or "").strip().upper()
    bare = re.sub(r"\.(HK|SH|SZ|BJ|US)$", "", code)
    industry_vals = {
        str(meta.get("industry") or "").strip().lower(),
        str(meta.get("sector") or "").strip().lower(),
    }
    industry_vals.discard("")
    ind_profiles = profiles.get("industry_profiles") or {}
    for key, cfg in ind_profiles.items():
        if key == "default":
            continue
        prefixes = {str(x).upper() for x in (cfg.get("symbol_prefixes") or [])}
        if code in prefixes or bare in prefixes:
            return key, cfg
        exact_inds = {str(x).strip().lower() for x in (cfg.get("exact_industries") or []) if str(x).strip()}
        if industry_vals & exact_inds:
            return key, cfg
    return "default", ind_profiles.get("default") or {"label": "通用非金融企业", "industry_na_fields": [], "skip_gross_margin_check": False}


def _detect_cadence(bundle: dict[str, Any], market: str) -> str:
    rev_periods: set[str] = set()
    for fname in ("total_revenue", "operating_revenue"):
        for p, _ in bundle_io.series(bundle, fname):
            rev_periods.add(p)
    has_q1_q3 = any(p.endswith(("Q1", "Q3")) for p in rev_periods)
    has_h1 = any(p.endswith(("H1", "Q2")) for p in rev_periods)
    if market == "hk" and has_h1 and not has_q1_q3:
        return "semiannual"
    return "quarterly"


def _val_map(bundle: dict[str, Any], field: str) -> dict[str, float]:
    return dict(bundle_io.series(bundle, field))


def _first_val(bundle: dict[str, Any], field: str, period: str) -> Optional[float]:
    if not period:
        return None
    pk = bundle_io.parse_period(period)
    if not pk:
        return _val_map(bundle, field).get(period)
    year, order = pk
    smap = _val_map(bundle, field)
    for name in bundle_io.PERIOD_NAMES[order]:
        k = bundle_io.period_key(year, name)
        if k in smap:
            return smap[k]
    return None


def _rev_val(bundle: dict[str, Any], period: str, market: str) -> tuple[Optional[float], Optional[str]]:
    if not period:
        return None, None
    pk = bundle_io.parse_period(period)
    if not pk:
        return None, None
    year, order = pk
    keys = [bundle_io.period_key(year, n) for n in bundle_io.PERIOD_NAMES[order]]
    return bundle_io.revenue_for_ratios(bundle, keys)


def _has_local_filing_for_period(materials_dir: Optional[Path], period: str) -> bool:
    """Return True if materials_dir contains a filing for `period` or next year's comparative filing."""
    if materials_dir is None or not materials_dir.is_dir():
        return False
    pk = bundle_io.parse_period(period)
    if not pk:
        return False
    year, order = pk
    tokens_cur = {
        1: (f"{year}_q1", f"{year}q1"),
        2: (f"{year}_h1", f"{year}_ir", f"{year}_q2", f"{year}h1"),
        3: (f"{year}_q3", f"{year}q3"),
        4: (f"{year}_an", f"{year}_fy", f"{year}fy"),
    }[order]
    tokens_next = {
        1: (f"{year + 1}_q1", f"{year + 1}q1"),
        2: (f"{year + 1}_h1", f"{year + 1}_ir", f"{year + 1}_q2", f"{year + 1}h1"),
        3: (f"{year + 1}_q3", f"{year + 1}q3"),
        4: (f"{year + 1}_an", f"{year + 1}_fy", f"{year + 1}fy"),
    }[order]
    try:
        names = [p.name.lower() for p in materials_dir.iterdir() if p.is_file() and p.suffix.lower() in (".txt", ".md", ".pdf")]
    except OSError:
        return False
    for nm in names:
        if any(tok in nm for tok in tokens_cur) or any(tok in nm for tok in tokens_next):
            return True
    return False


def _run_sanity_checks(
    bundle: dict[str, Any],
    market: str,
    through: str,
    ind_cfg: dict[str, Any],
    profiles: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run S1-S6 sanity assertions. Returns (sanity_checks, anomaly_items)."""
    checks: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []

    rev_tot = _val_map(bundle, "total_revenue")
    rev_op = _val_map(bundle, "operating_revenue")
    cost_map = _val_map(bundle, "operating_cost")
    skip_gm = bool(ind_cfg.get("skip_gross_margin_check"))

    # S1: CN operating_revenue vs total_revenue coherence
    s1_bad: list[tuple[str, float, float, float]] = []
    if market == "cn":
        for p in sorted(set(rev_tot) & set(rev_op), key=lambda x: bundle_io.parse_period(x) or (0, 0)):
            tv, ov = rev_tot[p], rev_op[p]
            if tv > 0 and ov > 0:
                ratio = ov / tv
                if ratio < 0.5 or ratio > 1.05:
                    s1_bad.append((p, ov, tv, ratio))
        if s1_bad:
            p0, ov, tv, r0 = s1_bad[-1]
            detail = (
                f"{p0} operating_revenue({ov / 1e8:.2f}亿) / total_revenue({tv / 1e8:.2f}亿) = {r0:.2f}，"
                "超出 [0.50, 1.05] 合理区间（疑似抽错单季/母公司/分部行）"
            )
            checks.append({"id": "S1", "name": "营收双口径一致性", "status": "HARD_FAIL", "period": p0, "detail": detail})
            for p, ovi, tvi, ri in s1_bad:
                anomalies.append({
                    "field": "operating_revenue",
                    "period": p,
                    "severity": "blocking",
                    "reason_code": REASON_BASIS_ANOMALY,
                    "reason_zh": f"operating_revenue({ovi / 1e8:.2f}亿)与total_revenue({tvi / 1e8:.2f}亿)比值仅{ri:.2f}，疑似错行抽取",
                    "action": "重跑原件抽取并核对合并利润表口径",
                })
        else:
            checks.append({"id": "S1", "name": "营收双口径一致性", "status": "PASS", "period": through, "detail": "A股营业收入与营业总收入比值正常"})
    else:
        checks.append({"id": "S1", "name": "营收双口径一致性", "status": "SKIP", "period": through, "detail": "仅适用于 A 股双营收口径"})

    # S2: Gross margin bounds [-50%, 99.5%] for non-financial companies (recent 4 periods)
    if skip_gm:
        checks.append({"id": "S2", "name": "毛利率合理边界", "status": "SKIP", "period": through, "detail": f"{ind_cfg.get('label', '金融/交易所')}行业不适用毛利率校验"})
    else:
        s2_bad: list[tuple[str, float]] = []
        all_p = sorted(set(cost_map) & (set(rev_tot) | set(rev_op)), key=lambda x: bundle_io.parse_period(x) or (0, 0))
        for p in all_p[-4:]:
            rv, _ = _rev_val(bundle, p, market)
            cv = cost_map.get(p)
            if rv is not None and rv > 0 and cv is not None:
                gm = (rv - cv) / rv * 100.0
                if gm < -50.0 or gm > 99.5:
                    s2_bad.append((p, gm))
        if s2_bad:
            p0, gm0 = s2_bad[-1]
            detail = f"{p0} 推导毛利率 {gm0:.1f}% 超出 [-50%, 99.5%] 合理边界"
            checks.append({"id": "S2", "name": "毛利率合理边界", "status": "HARD_FAIL", "period": p0, "detail": detail})
            for p, gmi in s2_bad:
                anomalies.append({
                    "field": "gross_profit",
                    "period": p,
                    "severity": "blocking",
                    "reason_code": REASON_BASIS_ANOMALY,
                    "reason_zh": f"推导毛利率 {gmi:.1f}% 超出合理边界 [-50%, 99.5%]，疑似营收或成本抽错",
                    "action": "核对原件利润表营业收入与营业成本",
                })
        else:
            checks.append({"id": "S2", "name": "毛利率合理边界", "status": "PASS", "period": through, "detail": "近 4 期毛利率均在 [-50%, 99.5%] 合理区间内"})

    # S3: TTM revenue >= latest single-quarter revenue * 0.95 & profit margin bounds
    pk = bundle_io.parse_period(through) if through else None
    s3_status = "SKIP"
    s3_detail = "非季报截面或缺少 TTM 所需基期"
    if pk and pk[1] in (1, 2, 3):
        yr, order = pk
        cur_rev, _ = _rev_val(bundle, through, market)
        prev_fy_rev, _ = _rev_val(bundle, f"FY{yr - 1}", market)
        prev_ytd_rev, _ = _rev_val(bundle, bundle_io.period_key(yr - 1, bundle_io.PERIOD_NAMES[order][0]), market)
        prev_q_rev = None
        if order > 1:
            prev_q_rev, _ = _rev_val(bundle, bundle_io.period_key(yr, bundle_io.PERIOD_NAMES[order - 1][0]), market)
        sq_rev = cur_rev if order == 1 else (cur_rev - prev_q_rev if (cur_rev is not None and prev_q_rev is not None) else None)
        ttm_rev = (cur_rev + prev_fy_rev - prev_ytd_rev) if all(v is not None for v in (cur_rev, prev_fy_rev, prev_ytd_rev)) else None
        if ttm_rev is not None and sq_rev is not None and sq_rev > 0:
            if ttm_rev < sq_rev * 0.95:
                s3_status = "HARD_FAIL"
                s3_detail = f"TTM营收({ttm_rev / 1e8:.2f}亿) < 当季单季营收({sq_rev / 1e8:.2f}亿)，存在跨期口径错配"
                anomalies.append({
                    "field": "total_revenue",
                    "period": through,
                    "severity": "blocking",
                    "reason_code": REASON_BASIS_ANOMALY,
                    "reason_zh": s3_detail,
                    "action": "核对当期累计、上年年报与上年同期累计营收口径",
                })
            else:
                s3_status = "PASS"
                s3_detail = f"TTM营收({ttm_rev / 1e8:.2f}亿) >= 单季营收({sq_rev / 1e8:.2f}亿)"
    # Also check extreme parent net margin / core profit margin bounds (recent 4 periods)
    pnp_map = _val_map(bundle, "parent_net_profit")
    margin_hard: list[tuple[str, float]] = []
    margin_warn: list[tuple[str, float]] = []
    for p in sorted(set(pnp_map) & (set(rev_tot) | set(rev_op)), key=lambda x: bundle_io.parse_period(x) or (0, 0))[-4:]:
        rv, _ = _rev_val(bundle, p, market)
        pv = pnp_map.get(p)
        if rv is not None and rv > 0 and pv is not None:
            nm = pv / rv * 100.0
            if nm > 150.0 or nm < -150.0:
                margin_hard.append((p, nm))
            elif nm > 100.0 or nm < -100.0:
                margin_warn.append((p, nm))
    if margin_hard and s3_status != "HARD_FAIL":
        p0, nm0 = margin_hard[-1]
        s3_status = "HARD_FAIL"
        s3_detail = f"{p0} 归母净利率 {nm0:.1f}% 超出 [-150%, 150%] 极端边界（疑似营收或净利口径错位）"
        anomalies.append({
            "field": "parent_net_profit",
            "period": p0,
            "severity": "blocking",
            "reason_code": REASON_BASIS_ANOMALY,
            "reason_zh": s3_detail,
            "action": "核对原件利润表营收与归母净利润",
        })
    elif margin_warn and s3_status in ("PASS", "SKIP"):
        p0, nm0 = margin_warn[-1]
        s3_status = "WARN"
        s3_detail = f"{p0} 归母净利率 {nm0:.1f}% 超出 [-100%, 100%]，请确认是否含大额非经常损益"
    checks.append({"id": "S3", "name": "TTM与利润率合理边界", "status": s3_status, "period": through, "detail": s3_detail})

    # S4: Cumulative monotonicity strictly for non-negative revenue/cost fields (NEVER net_profit/OCF!)
    mono_fields = list(profiles.get("non_negative_cumulative_fields") or ("total_revenue", "operating_revenue", "operating_cost"))
    s4_bad: list[tuple[str, int, str, float, str, float]] = []
    for fname in mono_fields:
        if skip_gm and fname == "operating_cost":
            continue
        smap = _val_map(bundle, fname)
        by_year: dict[int, list[tuple[int, str, float]]] = {}
        for p, v in smap.items():
            ppk = bundle_io.parse_period(p)
            if ppk and v is not None and v >= 0:
                by_year.setdefault(ppk[0], []).append((ppk[1], p, v))
        for yr, entries in sorted(by_year.items()):
            entries.sort(key=lambda x: x[0])
            for idx in range(1, len(entries)):
                o_prev, p_prev, v_prev = entries[idx - 1]
                o_cur, p_cur, v_cur = entries[idx]
                if o_cur > o_prev and v_prev > 0 and v_cur < v_prev * 0.99:
                    s4_bad.append((fname, yr, p_prev, v_prev, p_cur, v_cur))
    if s4_bad:
        fn, yr, pp, vp, pc, vc = s4_bad[-1]
        detail = f"{fn} 在 {yr} 年非单调递增：{pc}({vc / 1e8:.2f}亿) < {pp}({vp / 1e8:.2f}亿)"
        checks.append({"id": "S4", "name": "非负收入/成本累计单调性", "status": "HARD_FAIL", "period": pc, "detail": detail})
        for fn, _yr, pp, vp, pc, vc in s4_bad:
            anomalies.append({
                "field": fn,
                "period": pc,
                "severity": "blocking",
                "reason_code": REASON_BASIS_ANOMALY,
                "reason_zh": f"累计值倒挂：{pc}({vc / 1e8:.2f}亿) < {pp}({vp / 1e8:.2f}亿)",
                "action": "核对原件累计列与单季列是否混抽",
            })
    else:
        checks.append({"id": "S4", "name": "非负收入/成本累计单调性", "status": "PASS", "period": through, "detail": "收入/成本类累计序列单调性正常（净利润/OCF 已按规则豁免）"})

    # S5: Derived chain coherence (core profit derivable when major income/expense items exist)
    if skip_gm or not through:
        checks.append({"id": "S5", "name": "核心利润派生链自洽", "status": "SKIP", "period": through, "detail": "金融/交易所或无目标期次，跳过核心利润派生校验"})
    else:
        cur_rev_s5, _ = _rev_val(bundle, through, market)
        cur_cost_s5 = _first_val(bundle, "operating_cost", through)
        cur_sell = _first_val(bundle, "sell_expense", through)
        cur_admin = _first_val(bundle, "admin_expense", through)
        cur_sga = _first_val(bundle, "sga_expense", through)
        cur_int = _first_val(bundle, "interest_expense", through)
        cur_fin = _first_val(bundle, "finance_expense", through)
        has_opex = (cur_sga is not None) or (cur_sell is not None and cur_admin is not None)
        if cur_rev_s5 is not None and cur_cost_s5 is not None and has_opex and market != "us":
            if cur_int is None and (market != "hk" or cur_fin is None):
                checks.append({
                    "id": "S5",
                    "name": "核心利润派生链自洽",
                    "status": "WARN",
                    "period": through,
                    "detail": f"{through} 营收/成本/营业费用齐备，但缺利息费用且无可用财务费用回退，导致核心利润无法计算",
                })
            else:
                checks.append({"id": "S5", "name": "核心利润派生链自洽", "status": "PASS", "period": through, "detail": "核心利润派生所需科目齐备"})
        else:
            checks.append({"id": "S5", "name": "核心利润派生链自洽", "status": "PASS", "period": through, "detail": "派生链检查通过"})

    # S6: Freshness & canonical key sentinel (catches legacy non-FY bundles like sh600519/2026Q3.json)
    meta = bundle.get("meta") or {}
    s6_issues: list[str] = []
    raw_rev_keys: list[str] = []
    for rf in ("total_revenue", "operating_revenue"):
        vals_dict = ((bundle.get("fields") or {}).get(rf) or {}).get("values") or {}
        if isinstance(vals_dict, dict):
            raw_rev_keys.extend(str(k) for k in vals_dict.keys())
    non_fy_keys = [k for k in raw_rev_keys if k and not k.upper().startswith("FY")]
    if non_fy_keys:
        s6_issues.append(f"存在非规范 FY 期间键（如 {non_fy_keys[0]}），疑似旧版残包")
    raw_through = str(meta.get("data_through") or "").strip()
    if raw_through and not raw_through.upper().startswith("FY"):
        s6_issues.append(f"meta.data_through={raw_through!r} 缺少 FY 前缀")
    as_of_s = str(meta.get("as_of") or "").strip()
    if as_of_s and pk:
        try:
            as_of_d = _dt.date.fromisoformat(as_of_s[:10])
            end_md = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}[pk[1]]
            per_end_d = _dt.date(pk[0], end_md[0], end_md[1])
            lag_days = (as_of_d - per_end_d).days
            if lag_days > 210:
                s6_issues.append(f"as_of({as_of_s[:10]}) 距 {through} 期末已超过 {lag_days} 天，数据包可能陈旧")
        except ValueError:
            pass
    if s6_issues:
        checks.append({"id": "S6", "name": "数据包新鲜度与规范键哨兵", "status": "WARN", "period": through, "detail": "；".join(s6_issues)})
    else:
        checks.append({"id": "S6", "name": "数据包新鲜度与规范键哨兵", "status": "PASS", "period": through, "detail": "期间键规范且数据包新鲜度正常"})

    # Auxiliary S5b: Non-negative expense sign coherence (WARN only)
    exp_fields = list(profiles.get("non_negative_expense_fields") or ("operating_cost", "sell_expense", "admin_expense", "rd_expense", "interest_expense"))
    s5b_bad: list[tuple[str, str, float]] = []
    for fname in exp_fields:
        for p, v in _val_map(bundle, fname).items():
            if v is not None and v < 0:
                s5b_bad.append((fname, p, v))
    if s5b_bad:
        fn, p0, v0 = s5b_bad[-1]
        checks.append({"id": "S5b", "name": "成本费用符号一致性", "status": "WARN", "period": p0, "detail": f"{fn}@{p0} 为负值({v0 / 1e8:.2f}亿)，请核对正负号口径"})

    # Auxiliary S6b: parent_net_profit vs net_profit sanity (WARN)
    np_map = _val_map(bundle, "net_profit")
    s6b_bad: list[tuple[str, float, float]] = []
    for p in sorted(set(np_map) & set(pnp_map), key=lambda x: bundle_io.parse_period(x) or (0, 0)):
        nv, pv = np_map[p], pnp_map[p]
        if nv > 0 and pv > 0 and pv > nv * 2.5:
            s6b_bad.append((p, pv, nv))
    if s6b_bad:
        p0, pv0, nv0 = s6b_bad[-1]
        checks.append({"id": "S6b", "name": "归母与合并净利润勾稽", "status": "WARN", "period": p0, "detail": f"{p0} 归母净利({pv0 / 1e8:.2f}亿)显著高于合并净利({nv0 / 1e8:.2f}亿)"})

    return checks, anomalies


def evaluate_bundle(
    bundle_or_path: dict[str, Any] | Path | str,
    *,
    materials_dir: Optional[Path | str] = None,
    period: Optional[str] = None,
    profiles_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Evaluate a bundle and return the structured data_quality_report dict (Spec §2.4)."""
    if isinstance(bundle_or_path, (Path, str)):
        bundle = bundle_io.load_bundle(Path(bundle_or_path))
    else:
        bundle = bundle_or_path or {}

    profiles = load_profiles(profiles_path)
    meta = bundle.get("meta") or {}
    market = _norm_market(meta)
    symbol = str(meta.get("code") or meta.get("symbol") or "").strip()
    industry = str(meta.get("industry") or meta.get("sector") or "").strip()
    through = bundle_io.canonical_period(period or meta.get("data_through") or "") or str(meta.get("data_through") or "")
    as_of = str(meta.get("as_of") or "")

    ind_key, ind_cfg = _detect_industry_profile(meta, profiles)
    cadence = _detect_cadence(bundle, market)
    mkt_cfg = (profiles.get("markets") or {}).get(market) or {}
    ind_na_fields = set(ind_cfg.get("industry_na_fields") or [])
    mkt_undisclosed = set(mkt_cfg.get("undisclosed_fields") or [])
    mat_path = Path(materials_dir).expanduser() if materials_dir else None

    labels_zh = profiles.get("field_labels_zh") or {}
    impact_map = profiles.get("field_ring_impact") or {}

    sanity_checks, anomaly_items = _run_sanity_checks(bundle, market, through, ind_cfg, profiles)

    raw_items: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()

    def _add_item(
        *,
        field: str,
        per: str,
        severity: str,
        reason_code: str,
        reason_zh: str,
        action: str,
    ) -> None:
        sig = (field, per, reason_code)
        if sig in seen_keys:
            return
        seen_keys.add(sig)
        imp = impact_map.get(field) or {"rings": ["teardown"], "tables": ["财务附表"]}
        raw_items.append({
            "field": field,
            "field_label": labels_zh.get(field, field),
            "period": per,
            "severity": severity,
            "reason_code": reason_code,
            "reason_zh": reason_zh,
            "affected_rings": list(imp.get("rings") or ["teardown"]),
            "affected_tables": list(imp.get("tables") or ["财务附表"]),
            "action": action,
        })

    for a in anomaly_items:
        _add_item(
            field=a["field"],
            per=a["period"],
            severity=a["severity"],
            reason_code=a["reason_code"],
            reason_zh=a["reason_zh"],
            action=a["action"],
        )

    pk = bundle_io.parse_period(through) if through else None
    is_hk_voluntary_q = bool(market == "hk" and pk and pk[1] in (1, 3))
    prev_yoy_period = bundle_io.prev_year(through) if through else None

    # 1. Check current-period core income / cashflow / balance fields
    if through:
        # Revenue (any_of total_revenue / operating_revenue)
        cur_rev, _ = _rev_val(bundle, through, market)
        if cur_rev is None:
            has_f = _has_local_filing_for_period(mat_path, through)
            _add_item(
                field="total_revenue",
                per=through,
                severity="blocking",
                reason_code=REASON_MISSED_EXTRACT if has_f else REASON_UNDISCLOSED,
                reason_zh=f"当期 {through} 营业收入缺失" + ("（本地原件存在，属未抽出）" if has_f else ""),
                action="补齐财报原件并重新生成数据包",
            )

        # YoY base revenue check (critical for YoY & TTM!)
        if prev_yoy_period:
            prev_rev, _ = _rev_val(bundle, prev_yoy_period, market)
            if prev_rev is None:
                has_f = _has_local_filing_for_period(mat_path, prev_yoy_period)
                _add_item(
                    field="total_revenue",
                    per=prev_yoy_period,
                    severity="blocking" if has_f else "warning",
                    reason_code=REASON_MISSED_EXTRACT if has_f else REASON_UNDISCLOSED,
                    reason_zh=(
                        f"同比基期 {prev_yoy_period} 营业收入缺失（导致同比与 TTM 整列无法计算）"
                        + ("；本地已有当期或次年同期财报原件，属漏抓比较列" if has_f else "")
                    ),
                    action="重新抽取财报比较列或补拉基期原件",
                )

        # Core income fields on current period
        for fname in ("operating_cost", "gross_profit", "operating_profit", "parent_net_profit", "net_profit"):
            if _first_val(bundle, fname, through) is not None:
                continue
            if fname in ind_na_fields:
                _add_item(
                    field=fname,
                    per=through,
                    severity="info",
                    reason_code=REASON_INDUSTRY_NA,
                    reason_zh=f"{ind_cfg.get('label', '金融/交易所')}行业财报不适用「{labels_zh.get(fname, fname)}」科目",
                    action="无需补数，报告表格标明行业不适用",
                )
            elif fname == "gross_profit" and _first_val(bundle, "operating_cost", through) is not None and cur_rev is not None:
                # Can be derived from rev - cost, not a gap
                continue
            else:
                has_f = _has_local_filing_for_period(mat_path, through)
                sev = "blocking" if (fname == "parent_net_profit" and has_f) else "warning"
                _add_item(
                    field=fname,
                    per=through,
                    severity=sev,
                    reason_code=REASON_MISSED_EXTRACT if has_f else REASON_UNDISCLOSED,
                    reason_zh=f"{through} 缺少「{labels_zh.get(fname, fname)}」" + ("（本地有原件，疑似漏抽）" if has_f else ""),
                    action="核对当期财报原件并补抽",
                )

        # Core cashflow fields on current period
        for fname in ("operating_cash_flow", "capital_expenditure"):
            if _first_val(bundle, fname, through) is not None:
                continue
            if is_hk_voluntary_q and mkt_cfg.get("voluntary_quarter_no_cf"):
                _add_item(
                    field=fname,
                    per=through,
                    severity="info",
                    reason_code=REASON_UNDISCLOSED,
                    reason_zh=f"港股自愿季报（{through}）通常未披露完整现金流量表，现金流止步最近完整截面",
                    action="无需补数，按现金流截面隔离口径阅读",
                )
            else:
                has_f = _has_local_filing_for_period(mat_path, through)
                _add_item(
                    field=fname,
                    per=through,
                    severity="warning",
                    reason_code=REASON_MISSED_EXTRACT if has_f else REASON_UNDISCLOSED,
                    reason_zh=f"{through} 缺少「{labels_zh.get(fname, fname)}」" + ("（本地有原件，建议补抽）" if has_f else "（原件未披露或待补）"),
                    action="核对现金流量表原件并补抽" if has_f else "等待完整定期报告披露",
                )

        # Core balance sheet fields on current period
        for fname in ("total_assets", "parent_equity", "cash_and_equivalents"):
            if _first_val(bundle, fname, through) is not None:
                continue
            if is_hk_voluntary_q and mkt_cfg.get("voluntary_quarter_no_bs"):
                _add_item(
                    field=fname,
                    per=through,
                    severity="info",
                    reason_code=REASON_UNDISCLOSED,
                    reason_zh=f"港股自愿季报（{through}）通常未披露完整资产负债表",
                    action="无需补数，沿用最近中报/年报资产负债截面",
                )
            else:
                has_f = _has_local_filing_for_period(mat_path, through)
                _add_item(
                    field=fname,
                    per=through,
                    severity="warning",
                    reason_code=REASON_MISSED_EXTRACT if has_f else REASON_UNDISCLOSED,
                    reason_zh=f"{through} 缺少「{labels_zh.get(fname, fname)}」",
                    action="核对资产负债表原件并补抽",
                )

        # Optional / market-specific expense checks (interest_expense fallback note, rd_expense)
        if market == "hk" and _first_val(bundle, "interest_expense", through) is None:
            if _first_val(bundle, "finance_expense", through) is not None:
                _add_item(
                    field="interest_expense",
                    per=through,
                    severity="info",
                    reason_code=REASON_UNDISCLOSED,
                    reason_zh=f"{through} 未单列利息费用，核心利润已按绝对值回退采用财务开支（finance_expense）口径",
                    action="已自动回退财务费用口径，无需阻断",
                )
        for fname in ("rd_expense", "accounts_receivable", "inventory"):
            if _first_val(bundle, fname, through) is not None:
                continue
            if fname in ind_na_fields:
                _add_item(
                    field=fname,
                    per=through,
                    severity="info",
                    reason_code=REASON_INDUSTRY_NA,
                    reason_zh=f"{ind_cfg.get('label', '金融/交易所')}行业不适用「{labels_zh.get(fname, fname)}」",
                    action="无需补数",
                )
            elif fname in mkt_undisclosed and fname == "rd_expense":
                _add_item(
                    field=fname,
                    per=through,
                    severity="info",
                    reason_code=REASON_UNDISCLOSED,
                    reason_zh="港股利润表未单列研发费用（通常并入一般及行政开支）",
                    action="无需补数",
                )

    # Sort items: blocking -> warning -> info, then period desc, field asc; assign sequential footnote_no
    sev_rank = {"blocking": 0, "warning": 1, "info": 2}
    raw_items.sort(key=lambda x: (sev_rank.get(x["severity"], 9), x["field"], x["period"]))
    for idx, it in enumerate(raw_items, 1):
        it["footnote_no"] = idx

    counts_sev = {"blocking": 0, "warning": 0, "info": 0}
    counts_reason = {
        REASON_MISSED_EXTRACT: 0,
        REASON_UNDISCLOSED: 0,
        REASON_BASIS_ANOMALY: 0,
        REASON_INDUSTRY_NA: 0,
    }
    for it in raw_items:
        sev = it["severity"]
        if sev in counts_sev:
            counts_sev[sev] += 1
        rc = it["reason_code"]
        if rc in counts_reason:
            counts_reason[rc] += 1

    has_hard_fail = any(c["status"] == "HARD_FAIL" for c in sanity_checks)
    if has_hard_fail or counts_sev["blocking"] > 0:
        grade = "red"
        gate_passed = False
    elif counts_sev["warning"] > 0 or any(c["status"] == "WARN" for c in sanity_checks):
        grade = "yellow"
        gate_passed = True
    else:
        grade = "green"
        gate_passed = True

    badge = _GRADE_BADGE[grade]
    if grade == "red":
        headline = f"{badge}：检出 {counts_sev['blocking']} 项阻断级异常/漏抓，须补抽或人工确认"
    elif grade == "yellow":
        headline = f"{badge}：无阻断错数，存在 {counts_sev['warning']} 项非核心缺口（已标注来源与口径）"
    else:
        headline = f"{badge}：核心三表与合理性校验 S1–S6 全通（{counts_sev['info']} 项准则/行业豁免）"

    return {
        "schema_version": "1.0",
        "generated_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "symbol": symbol,
        "market": market,
        "industry": industry,
        "industry_profile": ind_key,
        "reporting_cadence": cadence,
        "data_through": through,
        "as_of": as_of,
        "grade": grade,
        "badge": badge,
        "gate_passed": gate_passed,
        "headline": headline,
        "summary_counts": {
            "blocking": counts_sev["blocking"],
            "warning": counts_sev["warning"],
            "info": counts_sev["info"],
            "by_reason": counts_reason,
        },
        "sanity_checks": sanity_checks,
        "items": raw_items,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Evaluate bundle data quality (S1-S6 sanity + 4-way gap attribution)")
    ap.add_argument("--bundle", required=True, help="Path to bundle.json")
    ap.add_argument("--materials-dir", default=None, help="Optional IR materials directory for missed_extract check")
    ap.add_argument("--period", default=None, help="Target reporting period (defaults to meta.data_through)")
    ap.add_argument("--out", default=None, help="Optional output path for data_quality_report.json")
    ap.add_argument("--strict", action="store_true", help="Exit 1 when gate_passed is False (red)")
    ap.add_argument("--json", action="store_true", help="Print full JSON report")
    args = ap.parse_args(argv)

    rep = evaluate_bundle(
        Path(args.bundle).expanduser().resolve(),
        materials_dir=Path(args.materials_dir).expanduser().resolve() if args.materials_dir else None,
        period=args.period,
    )
    if args.out:
        out_p = Path(args.out).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        sc = rep["summary_counts"]
        print(
            f"{rep['symbol']} ({rep['data_through']}) {rep['badge']} "
            f"blocking={sc['blocking']} warning={sc['warning']} info={sc['info']} "
            f"cadence={rep['reporting_cadence']} profile={rep['industry_profile']}"
        )
    if args.strict and not rep["gate_passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
