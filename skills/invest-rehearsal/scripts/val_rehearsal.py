#!/usr/bin/env python3
"""Deterministic Warren Buffett valuation calibration workbench (val_rehearsal).

All caches, snapshots, results.tsv, and alignment reports stay strictly under
`<work_root>/val_calibration/` (zero writes to production ir-materials/invest-db/wikis).

Usage:
    python3 scripts/val_rehearsal.py fetch-snapshots [--registry ...] [--work-root ...]
    python3 scripts/val_rehearsal.py run --version v0 [--work-root ...] [--record-tsv] [--deliver]
    python3 scripts/val_rehearsal.py compare --base v0 --cand v1_r1_net_cash [--work-root ...] [--record-tsv] [--deliver]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import time
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
THREE_R_SCRIPTS = SKILL_DIR.parent / "3r-framework" / "scripts"
DATA_PIPELINE_SCRIPTS = SKILL_DIR.parent / "data-pipeline" / "scripts"

for _p in (str(SCRIPTS_DIR), str(THREE_R_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import dcf_scenario  # noqa: E402
import implied_growth_revalue as igr  # noqa: E402
from schema import resolve_ai_desk_url, resolve_work_root  # noqa: E402

YI = 1e8
DEFAULT_REGISTRY = SKILL_DIR / "cases" / "buffett_val_v1.json"

VALID_ACTIONS = ("BUY_HEAVY", "BUY_FAIR", "HOLD_NO_BUY", "TRIM_OVERVALUED")
VALID_RULE_VERSIONS = (
    "v0",
    "v1_r1_net_cash",
    "v2_r2_two_tier_certainty",
    "v3_r3_rate_anchor",
    "v4_r4_sell_line",
)
REQUIRED_FIELDS = (
    "snapshot_id",
    "company",
    "symbol",
    "market",
    "split",
    "as_of",
    "buffett_action",
    "quality_tier",
    "risk_tier",
    "certainty_tier",
    "ref_13f_price",
    "action_evidence",
)
_DATE_RE = re.compile(r"^20\d{2}-\d{2}-\d{2}$")

# Asymmetric 4x4 reward matrix: REWARD_MATRIX[actual][predicted]
REWARD_MATRIX: dict[str, dict[str, int]] = {
    "BUY_HEAVY": {
        "BUY_HEAVY": 12,
        "BUY_FAIR": 6,
        "HOLD_NO_BUY": -6,
        "TRIM_OVERVALUED": -12,
    },
    "BUY_FAIR": {
        "BUY_HEAVY": 6,
        "BUY_FAIR": 10,
        "HOLD_NO_BUY": -4,
        "TRIM_OVERVALUED": -10,
    },
    "HOLD_NO_BUY": {
        "BUY_HEAVY": -6,
        "BUY_FAIR": -2,
        "HOLD_NO_BUY": 8,
        "TRIM_OVERVALUED": -2,
    },
    "TRIM_OVERVALUED": {
        "BUY_HEAVY": -25,
        "BUY_FAIR": -15,
        "HOLD_NO_BUY": 2,
        "TRIM_OVERVALUED": 15,
    },
}

ACTION_LABELS_ZH = {
    "BUY_HEAVY": "重仓击球区",
    "BUY_FAIR": "合理建仓区",
    "HOLD_NO_BUY": "持有观察区",
    "TRIM_OVERVALUED": "减持泡沫区",
}

TSV_HEADER = (
    "exp_id\ttimestamp\trule_version\tstatus\t"
    "train_n\ttrain_score\ttrain_max\ttrain_exact\ttrain_dir\ttrain_buy_recall\ttrain_overpay\ttrain_leaks\t"
    "holdout_n\tholdout_score\tholdout_max\tholdout_overpay\tholdout_leaks\tholdout_verdict\thypothesis\n"
)


def _now_ts() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _val_root(work_root: Path) -> Path:
    return work_root / "val_calibration"


def load_val_registry(path: Path = DEFAULT_REGISTRY) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    snaps = payload.get("snapshots")
    if not isinstance(snaps, list) or not snaps:
        raise ValueError(f"Registry {path} missing non-empty 'snapshots' list")

    seen_ids: set[str] = set()
    train_syms: set[str] = set()
    holdout_syms: set[str] = set()

    for idx, rec in enumerate(snaps):
        if not isinstance(rec, dict):
            raise ValueError(f"Snapshot #{idx} must be a dict")
        missing = [f for f in REQUIRED_FIELDS if f not in rec or rec[f] in (None, "")]
        if missing:
            raise ValueError(f"Snapshot #{idx} missing required fields: {missing}")
        sid = str(rec["snapshot_id"])
        if sid in seen_ids:
            raise ValueError(f"Duplicate snapshot_id: {sid}")
        seen_ids.add(sid)

        if not _DATE_RE.match(str(rec["as_of"])):
            raise ValueError(f"{sid}: invalid as_of {rec['as_of']!r}")
        if rec["buffett_action"] not in VALID_ACTIONS:
            raise ValueError(f"{sid}: invalid buffett_action {rec['buffett_action']!r}")
        if rec["split"] not in ("train", "holdout"):
            raise ValueError(f"{sid}: invalid split {rec['split']!r}")
        if rec["market"] != "us":
            raise ValueError(f"{sid}: unsupported market {rec['market']!r}")
        if rec["risk_tier"] not in dcf_scenario.TIER_PREMIUM:
            raise ValueError(f"{sid}: invalid risk_tier {rec['risk_tier']!r}")
        if float(rec["ref_13f_price"]) <= 0:
            raise ValueError(f"{sid}: ref_13f_price must be > 0")

        if rec["split"] == "train":
            train_syms.add(str(rec["symbol"]))
        else:
            holdout_syms.add(str(rec["symbol"]))

    overlap = sorted(train_syms & holdout_syms)
    if overlap:
        raise ValueError(f"Train/holdout company overlap detected: {overlap}")
    return snaps


def _cagr(start_val: float, end_val: float, span: int) -> Optional[float]:
    if span <= 0 or start_val <= 0:
        return None
    if end_val <= 0:
        return -1.0
    return (end_val / start_val) ** (1.0 / span) - 1.0


def derive_g1_from_history(fy_history: list[dict[str, Any]]) -> list[float]:
    """Derive deterministic conservative 5Y g1 trio strictly from pre-as_of FY history."""
    rows = sorted(
        [
            r for r in (fy_history or [])
            if isinstance(r, dict)
            and r.get("fy") is not None
            and isinstance(r.get("revenue"), (int, float))
            and isinstance(r.get("net_income"), (int, float))
        ],
        key=lambda x: int(x["fy"]),
    )
    if len(rows) < 2:
        return [0.04, 0.07, 0.10]

    latest = rows[-1]
    short_candidates = [r for r in rows[:-1] if 1 <= int(latest["fy"]) - int(r["fy"]) <= 3]
    short_base = short_candidates[0] if short_candidates else rows[0]
    short_span = int(latest["fy"]) - int(short_base["fy"])

    rev_s = _cagr(float(short_base["revenue"]), float(latest["revenue"]), short_span)
    ni_s = _cagr(float(short_base["net_income"]), float(latest["net_income"]), short_span)
    short_vals = [v for v in (rev_s, ni_s) if v is not None]
    if not short_vals:
        return [0.04, 0.07, 0.10]
    raw = min(short_vals)

    long_candidates = [r for r in rows[:-1] if 4 <= int(latest["fy"]) - int(r["fy"]) <= 6]
    if long_candidates:
        long_base = long_candidates[0]
        long_span = int(latest["fy"]) - int(long_base["fy"])
        rev_l = _cagr(float(long_base["revenue"]), float(latest["revenue"]), long_span)
        ni_l = _cagr(float(long_base["net_income"]), float(latest["net_income"]), long_span)
        long_vals = [v for v in (rev_l, ni_l) if v is not None]
        if long_vals:
            raw = min(raw, min(long_vals))

    g1_mid = _clamp(round(0.6 * _clamp(raw, 0.0, 0.16) + 0.4 * 0.07, 3), 0.04, 0.12)
    return [
        round(max(0.02, g1_mid - 0.03), 4),
        round(g1_mid, 4),
        round(min(0.15, g1_mid + 0.03), 4),
    ]


def compute_excess_net_cash(snap: dict[str, Any]) -> dict[str, float]:
    """R1: Compute conservative after-tax excess net cash and matching interest deduction (亿 USD)."""
    fin = snap["financials"]
    rf_10y = float(snap["rf_10y"])

    cash_eq = float(fin.get("cash_and_equivalents") or 0.0)
    st_inv = float(fin.get("short_term_investments") or 0.0)
    lt_sec = float(fin.get("long_term_marketable_securities") or 0.0)
    cash_includes_st = bool(fin.get("cash_includes_st", False))

    current_cash_in_ca = cash_eq + (0.0 if cash_includes_st else st_inv)
    broad_cash = current_cash_in_ca + lt_sec

    short_debt = float(fin.get("short_term_debt") or 0.0)
    long_debt = float(fin.get("long_term_debt") or 0.0)
    total_debt = float(fin["total_debt"]) if fin.get("total_debt") is not None else (short_debt + long_debt)

    current_assets = float(fin.get("current_assets") or 0.0)
    current_liabilities = float(fin.get("current_liabilities") or 0.0)
    revenue = float(fin.get("ttm_revenue") or 0.0)

    non_debt_cl = max(0.0, current_liabilities - short_debt)
    non_cash_ca = max(0.0, current_assets - current_cash_in_ca)
    op_buffer = max(0.02 * max(revenue, 0.0), max(0.0, non_debt_cl - non_cash_ca))

    excess_gross = max(0.0, broad_cash - total_debt - op_buffer)
    excess_conserv = excess_gross * 0.85
    cash_yield_pretax = min(max(rf_10y * 0.80, 0.01), 0.045)
    interest_deduction = excess_gross * cash_yield_pretax * 0.75

    return {
        "broad_cash": broad_cash,
        "total_debt": total_debt,
        "op_buffer": op_buffer,
        "excess_gross": excess_gross,
        "excess_conserv": excess_conserv,
        "cash_yield_pretax": cash_yield_pretax,
        "interest_deduction": interest_deduction,
    }


def _classify_action(price: float, heavy_line: float, fair_line: float, sell_line: float) -> str:
    if price <= heavy_line:
        return "BUY_HEAVY"
    if price <= fair_line:
        return "BUY_FAIR"
    if price >= sell_line:
        return "TRIM_OVERVALUED"
    return "HOLD_NO_BUY"


def score_prediction(actual_action: str, pred_action: str) -> int:
    return REWARD_MATRIX[actual_action][pred_action]


def evaluate_snapshot(snap: dict[str, Any], *, rule_version: str = "v0") -> dict[str, Any]:
    if rule_version not in VALID_RULE_VERSIONS:
        raise ValueError(f"Unsupported rule_version: {rule_version!r}")

    fin = snap["financials"]
    base = float(fin["ttm_net_income"])
    shares = float(fin["total_shares"])
    price = float(snap["price"])
    rf_10y = float(snap["rf_10y"])
    risk_tier = str(snap.get("risk_tier") or "core")

    g1s = derive_g1_from_history(snap.get("fy_history") or [])
    g2 = 0.03
    years = 5
    if rule_version in ("v3_r3_rate_anchor", "v4_r4_sell_line"):
        r = dcf_scenario.risk_tier_rate(risk_tier, rf_10y)
    else:
        # Preserve legacy pre-R3 core floor for historical v0/v1/v2 ablation reproducibility.
        r = max(rf_10y + 0.055, 0.100)
    certainty = str(snap.get("certainty_tier") or "normal")
    if rule_version in ("v2_r2_two_tier_certainty", "v3_r3_rate_anchor", "v4_r4_sell_line"):
        std_disc = dcf_scenario.STD_DISCOUNT[certainty]
        deep_disc = dcf_scenario.DEEP_DISCOUNT[certainty]
    else:
        std_disc = dcf_scenario.STD_DISCOUNT["normal"]  # v0 & v1 keep legacy normal (0.30/0.35)
        deep_disc = dcf_scenario.DEEP_DISCOUNT["normal"]

    div_raw = float(fin.get("ttm_dividends") or 0.0)
    bb_raw = float(fin.get("ttm_buybacks") or 0.0)
    if rule_version == "v4_r4_sell_line":
        total_return_raw = max(0.0, div_raw) + max(0.0, bb_raw)
        payout = _clamp(total_return_raw / base, 0.0, 0.95) if base > 0 and total_return_raw > 0 else 0.0
    else:
        payout = _clamp(div_raw / base, 0.0, 0.95) if base > 0 and div_raw > 0 else 0.0

    if rule_version == "v0":
        nc = {
            "broad_cash": 0.0,
            "total_debt": 0.0,
            "op_buffer": 0.0,
            "excess_gross": 0.0,
            "excess_conserv": 0.0,
            "cash_yield_pretax": 0.0,
            "interest_deduction": 0.0,
        }
        excess_input = 0.0
    else:
        nc = compute_excess_net_cash(snap)
        excess_input = nc["excess_gross"]

    res = dcf_scenario.analyze(
        base=base,
        g1s=g1s,
        g2=g2,
        r=r,
        years=years,
        shares=shares,
        deep=deep_disc,
        std=std_disc,
        price=price,
        payout=payout,
        rf=rf_10y,
        ps_unit="USD",
        excess_net_cash=excess_input,
        cash_haircut=dcf_scenario.DEFAULT_CASH_HAIRCUT,
        certainty=certainty,
        sell_floor_mult=(None if rule_version == "v4_r4_sell_line" else 0.0),
    )
    vals = res["vals"]
    per = res["per"]
    zone = res["zone"]
    irr_info = res["irr"]
    nc_adj = res["net_cash"]
    op_base = float(nc_adj["op_base"])
    excess_conserv = float(nc_adj["excess_conserv"])
    # Strip excess cash from enterprise value before solving implied operating growth
    ev_for_g = max(0.0, price * shares - excess_conserv) if excess_conserv > 0 else price * shares
    implied_g = igr.g_two_stage(ev_for_g, op_base, r, g2, 10) if ev_for_g > 0 else None

    heavy_line = float(zone["lo"])
    fair_line = float(zone["hi"])
    if irr_info:
        raw_critical: Optional[float] = float(irr_info["raw_critical"])
        eff_critical: Optional[float] = float(irr_info["critical"])
        sell_line = float(irr_info["sell_line"])
    else:
        raw_critical = None
        eff_critical = None
        sell_line = float(per[1] * 1.5)
    pred_action = _classify_action(price, heavy_line, fair_line, sell_line)
    actual_action = str(snap["buffett_action"])
    score = score_prediction(actual_action, pred_action)
    max_score = score_prediction(actual_action, actual_action)

    audit = snap.get("audit") or {}
    data_leak = bool(audit.get("data_leak", False))
    for dk in ("max_filed", "price_date", "rf_date"):
        dv = str(audit.get(dk) or "")
        if dv and dv > str(snap["as_of"]):
            data_leak = True

    ttm_pe = (price * shares) / base if base > 0 else None
    return {
        "snapshot_id": snap["snapshot_id"],
        "company": snap["company"],
        "symbol": snap["symbol"],
        "split": snap["split"],
        "as_of": snap["as_of"],
        "price": round(price, 4),
        "rf_10y": round(rf_10y, 5),
        "ttm_pe": round(ttm_pe, 2) if ttm_pe is not None else None,
        "g1s": g1s,
        "r": round(r, 4),
        "payout": round(payout, 4),
        "base": round(base, 4),
        "op_base": round(op_base, 4),
        "excess_net_cash_conserv": round(nc["excess_conserv"], 4),
        "excess_net_cash_ps": round(nc["excess_conserv"] / shares, 4),
        "pess_ps": round(per[0], 4),
        "neutral_ps": round(per[1], 4),
        "opt_ps": round(per[2], 4),
        "heavy_buy_line": round(heavy_line, 4),
        "fair_buy_line": round(fair_line, 4),
        "sell_line": round(sell_line, 4),
        "irr_critical": round(eff_critical, 4) if eff_critical is not None else None,
        "raw_irr_critical": round(raw_critical, 4) if raw_critical is not None else None,
        "bubble_line": round(irr_info["bubble"], 4) if irr_info else None,
        "implied_g_10y": round(implied_g, 4) if implied_g is not None else None,
        "actual_action": actual_action,
        "pred_action": pred_action,
        "score": score,
        "max_score": max_score,
        "data_leak": data_leak,
        "total_val_yi": round(vals[1], 4),
    }


def _summarize_split(results: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(results)
    if n == 0:
        return {
            "cases_evaluated": 0,
            "total_score": 0,
            "max_possible_score": 0,
            "exact_acc": 0.0,
            "directional_acc": 0.0,
            "buy_recall": 0.0,
            "overpay_buy_count": 0,
            "data_leak_count": 0,
        }
    buy_set = {"BUY_HEAVY", "BUY_FAIR"}
    total_score = sum(int(r["score"]) for r in results)
    max_score = sum(int(r["max_score"]) for r in results)
    exact_hits = sum(1 for r in results if r["pred_action"] == r["actual_action"])
    dir_hits = sum(
        1
        for r in results
        if (r["pred_action"] in buy_set) == (r["actual_action"] in buy_set)
    )
    actual_buys = [r for r in results if r["actual_action"] in buy_set]
    buy_hits = sum(1 for r in actual_buys if r["pred_action"] in buy_set)
    overpay_buys = sum(
        1
        for r in results
        if r["actual_action"] == "TRIM_OVERVALUED" and r["pred_action"] in buy_set
    )
    leaks = sum(1 for r in results if r.get("data_leak"))
    return {
        "cases_evaluated": n,
        "total_score": total_score,
        "max_possible_score": max_score,
        "exact_acc": round(exact_hits / n, 4),
        "directional_acc": round(dir_hits / n, 4),
        "buy_recall": round(buy_hits / len(actual_buys), 4) if actual_buys else 0.0,
        "overpay_buy_count": overpay_buys,
        "data_leak_count": leaks,
    }


def evaluate_suite(snapshots: list[dict[str, Any]], *, rule_version: str = "v0") -> dict[str, Any]:
    case_results = [evaluate_snapshot(s, rule_version=rule_version) for s in snapshots]
    train_res = [r for r in case_results if r["split"] == "train"]
    holdout_res = [r for r in case_results if r["split"] == "holdout"]
    return {
        "rule_version": rule_version,
        "evaluated_at": _now_ts(),
        "train": _summarize_split(train_res),
        "holdout": _summarize_split(holdout_res),
        "case_results": case_results,
    }


def judge_candidate(base_eval: dict[str, Any], cand_eval: dict[str, Any]) -> dict[str, Any]:
    bt, bh = base_eval["train"], base_eval["holdout"]
    ct, ch = cand_eval["train"], cand_eval["holdout"]

    reasons: list[str] = []
    if ct["data_leak_count"] > 0 or ch["data_leak_count"] > 0:
        reasons.append("data_leak_count > 0")
    if ct["overpay_buy_count"] > 0:
        reasons.append(f"train overpay_buy_count={ct['overpay_buy_count']} > 0")
    if ch["overpay_buy_count"] > 0:
        reasons.append(f"holdout overpay_buy_count={ch['overpay_buy_count']} > 0")
    if ct["total_score"] <= bt["total_score"]:
        reasons.append(f"train total_score did not improve ({bt['total_score']} -> {ct['total_score']})")
    if ch["cases_evaluated"] > 0 and ch["total_score"] < bh["total_score"]:
        reasons.append(f"holdout total_score regressed ({bh['total_score']} -> {ch['total_score']})")

    decision = "keep" if not reasons else "discard"
    holdout_ok = (
        ch["cases_evaluated"] == 0
        or (
            ch["total_score"] >= bh["total_score"]
            and ch["overpay_buy_count"] == 0
            and ch["data_leak_count"] == 0
        )
    )
    return {
        "decision": decision,
        "holdout_verdict": "PASS" if holdout_ok else "REGRESSED",
        "reasons": reasons,
    }


def _fmt_g(g: Optional[float]) -> str:
    return f"{g:+.1%}" if isinstance(g, (int, float)) else "—"


def render_baseline_report(eval_res: dict[str, Any], *, label: str = "v0_baseline") -> str:
    tr = eval_res["train"]
    ho = eval_res["holdout"]
    lines = [
        f"# 巴菲特估值校准基线报告（`{label}` / `{eval_res['rule_version']}`）",
        "",
        f"- **评估时间**：`{eval_res['evaluated_at']}`",
        "- **口径说明**：100% 还原现行生产默认规则（`dcf_scenario.py` + `hydrate_ring.py` 默认 `certainty=normal` 30%–35% 折扣，`core` 档折现率 `max(US10Y + 5.5pp, 10%)`，净现金加回 `0`）。",
        "- **隔离纪律**：下方逐案明细**仅展示 `train` 集**；`holdout` 盲测集仅输出汇总指标，严禁按盲测单案调参。",
        "",
        "## 一、汇总指标（Train vs 盲测 Holdout）",
        "",
        "| 数据集 | 时点数 | 总分 / 满分 | 精确命中率 | 买/不买方向率 | 买入召回率 | 高估误买次数 | 泄密数 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
        f"| Train | {tr['cases_evaluated']} | {tr['total_score']} / {tr['max_possible_score']} | {tr['exact_acc']:.1%} | {tr['directional_acc']:.1%} | {tr['buy_recall']:.1%} | {tr['overpay_buy_count']} | {tr['data_leak_count']} |",
        f"| Holdout（盲测汇总） | {ho['cases_evaluated']} | {ho['total_score']} / {ho['max_possible_score']} | {ho['exact_acc']:.1%} | {ho['directional_acc']:.1%} | {ho['buy_recall']:.1%} | {ho['overpay_buy_count']} | {ho['data_leak_count']} |",
        "",
        "## 二、Train 集逐案基线明细",
        "",
        "| 时点编号 | 截止日 | 现价 (USD) | 十年美债 | 滚动市盈率 (TTM PE) | 隐含10年增速 | 估值区间 [重仓, 合理] (USD) | 卖出线 (USD) | 模型判定 | 巴菲特动作 | 得分 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|---|---:|",
    ]
    for r in eval_res["case_results"]:
        if r["split"] != "train":
            continue
        pe_s = f"{r['ttm_pe']:.1f}x" if r["ttm_pe"] is not None else "—"
        lines.append(
            f"| `{r['snapshot_id']}` | {r['as_of']} | {r['price']:.2f} | {r['rf_10y']:.2%} | {pe_s} | {_fmt_g(r['implied_g_10y'])} | "
            f"[{r['heavy_buy_line']:.2f}, {r['fair_buy_line']:.2f}] | {r['sell_line']:.2f} | "
            f"{ACTION_LABELS_ZH[r['pred_action']]} | {ACTION_LABELS_ZH[r['actual_action']]} | {r['score']:+d} |"
        )
    return "\n".join(lines) + "\n"


def render_alignment_report(
    base_eval: dict[str, Any],
    cand_eval: dict[str, Any],
    verdict: dict[str, Any],
    *,
    label: str = "iter1_r1_net_cash",
    hypothesis: str = "R1: 经营现金流折现（DCF）+ 税后超额净现金独立加回（含利息去重）",
) -> str:
    bt, bh = base_eval["train"], base_eval["holdout"]
    ct, ch = cand_eval["train"], cand_eval["holdout"]
    b_tag = str(base_eval["rule_version"]).split("_")[0]
    c_tag = str(cand_eval["rule_version"]).split("_")[0]
    base_map = {r["snapshot_id"]: r for r in base_eval["case_results"] if r["split"] == "train"}
    cand_map = {r["snapshot_id"]: r for r in cand_eval["case_results"] if r["split"] == "train"}

    if cand_eval["rule_version"] == "v4_r4_sell_line":
        locked_note = (
            "R1 超额净现金加回与利息去重、R2 双档买入折扣（优秀 20%/30%、合格 30%/35%）、"
            "R3 利率锚定折现率、历史增速派生公式、永续增速 3% 全部与 `v3_r3_rate_anchor` 完全一致；"
            "仅校准卖出换仓线：将 `payout` 升级为总股东回报（分红+回购，上限 95%），"
            "并设持有保护下限（优秀 `1.35×` 中性 / 合格 `1.25×` 中性），消除卖出线低于中性值倒挂。"
        )
        questions = [
            "1. 是否批准将 **R4（卖出换仓线校准：总股东回报 `div+buyback` 口径 + 持有保护下限 优秀 `1.35×` / 合格 `1.25×` 中性值）** 落地到生产 `invest-shared/valuation-params.md`、`3r-framework/scripts/dcf_scenario.py` 与 `hydrate_ring.py` 并同步 `GeminiDock`？",
            "2. R4 落地并通过全量测试后，是否立即将完整的 **R1+R2+R3+R4 估值校准规则 + `val_rehearsal` 刻意练习框架** 提交并推送至远端 `origin/main`？",
        ]
    elif cand_eval["rule_version"] == "v3_r3_rate_anchor":
        locked_note = "R1 超额净现金加回与利息去重、R2 双档买入折扣（优秀 20%/30%、合格 30%/35%）、历史增速派生公式、永续增速 3%、卖出双轨线阈值公式全部与 `v2_r2_two_tier_certainty` 完全一致；仅将 `core` 档折现率由 `max(rf + 5.5pp, 10.0%)` 校准为 `max(rf + 5.0pp, 8.5%)`。"
        questions = [
            "1. 是否批准将 **R3（利率锚定折现率：`core = max(rf + 5.0pp, 8.5%)`）** 及对应三档阶梯写入生产 `invest-shared/valuation-params.md` 与 `3r-framework/scripts/dcf_scenario.py`？",
            "2. 批准后，是否直接进入 **AAPL 2016–2017 & IBM 2015 真实 `GeminiDock` 端到端闭环复跑验证**（验证 AAPL 触发买入区间且 IBM 仍被护城河门拦住），还是先继续探索 R4（反向隐含增速/回购缩股校准）？",
        ]
    elif cand_eval["rule_version"] == "v2_r2_two_tier_certainty":
        locked_note = "折现率档位、R1 超额净现金加回与利息去重、历史增速派生公式、永续增速 3%、双轨卖出线全部与 `v1_r1_net_cash` 完全一致；仅对高确定性（`certainty=high`）打开双档折扣（合理建仓 20% / 重仓击球 30%）。"
        questions = [
            "1. 是否批准将 **R2（双档买入线：`合理建仓线（底仓）` + `重仓击球区（加仓）` 及 `certainty=high` 20%/30% 折扣接线）** 落地到生产 `invest-shared/valuation-params.md`、`3r-framework/scripts/dcf_scenario.py` 与 `hydrate_ring.py`？",
            "2. 下一轮（Iter 3）是否推进 **R3（利率锚定折现率：评估低利率期 `10%` 折现率硬下限与风险溢价锚定）**？",
        ]
    else:
        locked_note = "折现率档位、标准/深折扣（30% / 35%）、历史增速派生公式、永续增速 3% 全部与 `v0` 完全一致。"
        questions = [
            "1. 是否批准将 **R1（经营 DCF + 税后超额净现金独立加回，含利息去重）** 写入生产 `invest-shared/valuation-params.md` 与 `3r-framework/scripts/dcf_scenario.py`？",
            "2. 下一轮（Iter 2）是否推进 **R2（双档买入线：`合理建仓线（底仓）` + `重仓击球区（加仓）` 并修复 `certainty=high` 20% 折扣接线）**？",
        ]

    lines = [
        f"# 巴菲特估值校准 · 停步对齐单（`{label}` → **{verdict['decision'].upper()}**）",
        "",
        "- **状态**：`WAITING_USER_ALIGNMENT`（本轮候选规则尚未写入生产，等待确认后决定是否落地）",
        f"- **本轮唯一假设**：{hypothesis}",
        f"- **固定锁定项**：{locked_note}",
        "- **隔离纪律**：逐案对比**仅展示 `train` 集**；`holdout` 盲测集仅输出汇总门禁结果，零单案泄露。",
        "",
        "## 一、核心裁决汇总",
        "",
        f"| 数据集 | 基线总分 (`{b_tag}`) | 候选总分 (`{c_tag}`) | 变化 | 买入召回 (`{b_tag}`→`{c_tag}`) | 方向一致 (`{b_tag}`→`{c_tag}`) | 高估误买 (`{b_tag}`→`{c_tag}`) | 泄密数 | 门禁结果 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
        f"| Train (n={ct['cases_evaluated']}) | {bt['total_score']} | {ct['total_score']} | {ct['total_score'] - bt['total_score']:+d} | "
        f"{bt['buy_recall']:.1%} → {ct['buy_recall']:.1%} | {bt['directional_acc']:.1%} → {ct['directional_acc']:.1%} | "
        f"{bt['overpay_buy_count']} → {ct['overpay_buy_count']} | {ct['data_leak_count']} | — |",
        f"| Holdout 盲测汇总 (n={ch['cases_evaluated']}) | {bh['total_score']} | {ch['total_score']} | {ch['total_score'] - bh['total_score']:+d} | "
        f"{bh['buy_recall']:.1%} → {ch['buy_recall']:.1%} | {bh['directional_acc']:.1%} → {ch['directional_acc']:.1%} | "
        f"{bh['overpay_buy_count']} → {ch['overpay_buy_count']} | {ch['data_leak_count']} | **{verdict['holdout_verdict']}** |",
        "",
        f"- **晋级闸门裁决**：**`{verdict['decision'].upper()}`**"
        + (f"（未过闸原因：{', '.join(verdict['reasons'])}）" if verdict["reasons"] else "（全部 5 条晋级硬闸门通过）"),
        "",
    ]
    if cand_eval["rule_version"] == "v4_r4_sell_line":
        lines.extend([
            "## 二、Train 集逐案前后对比（卖出换仓线与总股东回报）",
            "",
            f"| 时点编号 | 截止日 | 现价 (USD) | 中性值 (USD) | `{b_tag}`→`{c_tag}` 回报率 | `{b_tag}`→`{c_tag}` 卖出线 (USD) | `{b_tag}` → `{c_tag}` 判定 | 巴菲特动作 | 得分变化 |",
            "|---|---|---:|---:|---:|---:|---|---|---:|",
        ])
        for sid in sorted(base_map.keys()):
            b = base_map[sid]
            c = cand_map[sid]
            d_score = c["score"] - b["score"]
            lines.append(
                f"| `{sid}` | {c['as_of']} | {c['price']:.2f} | {c['neutral_ps']:.2f} | "
                f"{b['payout']:.1%} → {c['payout']:.1%} | {b['sell_line']:.2f} → {c['sell_line']:.2f} | "
                f"{ACTION_LABELS_ZH[b['pred_action']]} → {ACTION_LABELS_ZH[c['pred_action']]} | "
                f"{ACTION_LABELS_ZH[c['actual_action']]} | {b['score']:+d} → {c['score']:+d} ({d_score:+d}) |"
            )
    else:
        lines.extend([
            "## 二、Train 集逐案前后对比（含超额净现金每股贡献）",
            "",
            f"| 时点编号 | 截止日 | 现价 (USD) | 超额净现金/股 (USD) | `{b_tag}` 买入区间 | `{c_tag}` 买入区间 | `{b_tag}` → `{c_tag}` 判定 | 巴菲特动作 | 得分变化 |",
            "|---|---|---:|---:|---:|---:|---|---|---:|",
        ])
        for sid in sorted(base_map.keys()):
            b = base_map[sid]
            c = cand_map[sid]
            d_score = c["score"] - b["score"]
            lines.append(
                f"| `{sid}` | {c['as_of']} | {c['price']:.2f} | {c['excess_net_cash_ps']:+.2f} | "
                f"[{b['heavy_buy_line']:.2f}, {b['fair_buy_line']:.2f}] | [{c['heavy_buy_line']:.2f}, {c['fair_buy_line']:.2f}] | "
                f"{ACTION_LABELS_ZH[b['pred_action']]} → {ACTION_LABELS_ZH[c['pred_action']]} | "
                f"{ACTION_LABELS_ZH[c['actual_action']]} | {b['score']:+d} → {c['score']:+d} ({d_score:+d}) |"
            )

    aapl_sids = [sid for sid in sorted(base_map.keys()) if sid.startswith("us_aapl_")]
    if aapl_sids:
        lines.extend([
            "",
            "## 三、苹果（AAPL）2016–2024 全周期对照",
            "",
            f"| 时点编号 | 现价 (USD) | 十年美债 | 滚动市盈率 (TTM PE) | 隐含10年增速 (`{b_tag}`→`{c_tag}`) | `{c_tag}` 中性值 (USD) | `{c_tag}` 卖出线 (USD) | `{c_tag}` 判定 | 实际动作 |",
            "|---|---:|---:|---:|---:|---:|---:|---|---|",
        ])
        for sid in aapl_sids:
            b = base_map[sid]
            c = cand_map[sid]
            pe_s = f"{c['ttm_pe']:.1f}x" if c["ttm_pe"] is not None else "—"
            lines.append(
                f"| `{sid}` | {c['price']:.2f} | {c['rf_10y']:.2%} | {pe_s} | "
                f"{_fmt_g(b['implied_g_10y'])} → {_fmt_g(c['implied_g_10y'])} | "
                f"{c['neutral_ps']:.2f} | {c['sell_line']:.2f} | "
                f"{ACTION_LABELS_ZH[c['pred_action']]} | {ACTION_LABELS_ZH[c['actual_action']]} |"
            )

    lines.extend([
        "",
        "## 四、停步对齐待拍板事项",
        "",
        *questions,
        "",
        "> 术语说明：DCF（现金流折现模型）、TTM PE（滚动十二个月市盈率）、US10Y（美国十年期国债收益率）。",
    ])
    return "\n".join(lines) + "\n"


def _ensure_tsv(tsv_path: Path) -> None:
    tsv_path.parent.mkdir(parents=True, exist_ok=True)
    if not tsv_path.is_file():
        tsv_path.write_text(TSV_HEADER, encoding="utf-8")


def _append_tsv(tsv_path: Path, row: list[Any]) -> None:
    _ensure_tsv(tsv_path)
    clean = [str(x).replace("\t", " ").replace("\n", " ") for x in row]
    with tsv_path.open("a", encoding="utf-8") as fh:
        fh.write("\t".join(clean) + "\n")


def _deliver_inbox(md_path: Path, *, title: str, source_key: str) -> dict[str, Any]:
    payload = {
        "title": title,
        "format": "markdown",
        "content": md_path.read_text(encoding="utf-8"),
        "source_key": source_key,
        "source_hint": "invest-rehearsal-val",
    }
    req = urllib.request.Request(
        f"{resolve_ai_desk_url()}/api/docs",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# Strictly isolated Point-in-Time snapshot fetcher (writes ONLY to val_calibration/)
# ---------------------------------------------------------------------------

def _pick_winning_tag_value(
    facts: dict[str, Any],
    tag_candidates: tuple[tuple[str, str], ...],
    end_date: str,
    *,
    is_instant: bool = True,
) -> tuple[Optional[float], Optional[str], Optional[str]]:
    """Find best matching XBRL fact strictly on `end_date`, returning (value, tag, filed)."""
    best: Optional[tuple[str, float, str]] = None  # (filed, value, tag)
    for tax, tag in tag_candidates:
        cobj = (facts.get(tax) or {}).get(tag)
        if not isinstance(cobj, dict):
            continue
        units = cobj.get("units") or {}
        items = units.get("USD")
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


def _select_fresh_shares(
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


def _extract_ttm_flow(rows: list[dict[str, Any]], field: str) -> tuple[Optional[float], Optional[str]]:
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


def _fetch_treasury_10y_csv(year: int, cache_dir: Path) -> Path:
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


def _lookup_us10y_as_of(as_of: str, cache_dir: Path) -> tuple[float, str]:
    yr = int(as_of[:4])
    for candidate_yr in (yr, yr - 1):
        csv_path = _fetch_treasury_10y_csv(candidate_yr, cache_dir)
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


def fetch_snapshots(
    *,
    registry_path: Path = DEFAULT_REGISTRY,
    work_root: Path,
) -> dict[str, Any]:
    if DATA_PIPELINE_SCRIPTS not in map(Path, sys.path):
        sys.path.insert(0, str(DATA_PIPELINE_SCRIPTS))
    from core.config import load_config  # noqa: E402
    from core.http_client import http_get  # noqa: E402
    from providers.sec_xbrl import (  # noqa: E402
        BALANCE_SPECS,
        SEC_COMPANYFACTS_URL,
        SecXbrlProvider,
        filter_companyfacts_as_of,
    )
    from providers.sina_us_kline import SinaUsKline  # noqa: E402

    records = load_val_registry(registry_path)
    root = _val_root(work_root)
    xbrl_dir = root / "xbrl_cache"
    kline_dir = root / "kline_cache"
    treasury_dir = root / "treasury_csv"
    snap_dir = root / "snapshots"
    for d in (xbrl_dir, kline_dir, treasury_dir, snap_dir):
        d.mkdir(parents=True, exist_ok=True)

    cfg = load_config()
    sec_provider = SecXbrlProvider(cfg)
    kline_provider = SinaUsKline()

    symbols = sorted({str(r["symbol"]) for r in records})
    xbrl_paths: dict[str, Path] = {}
    kline_bars: dict[str, list[dict[str, Any]]] = {}

    for sym in symbols:
        xp = xbrl_dir / f"{sym}_companyfacts.json"
        if not xp.is_file() or xp.stat().st_size < 1000:
            cik10 = sec_provider.resolve_cik(sym)
            raw_txt = http_get(
                SEC_COMPANYFACTS_URL.format(cik=cik10),
                headers=sec_provider._sec_headers(),
                timeout=35.0,
                use_proxy=bool(cfg.proxy),
                proxy=cfg.proxy,
            )
            xp.write_text(raw_txt, encoding="utf-8")
            time.sleep(0.2)
        xbrl_paths[sym] = xp

        kp = kline_dir / f"{sym}.json"
        if kp.is_file() and kp.stat().st_size > 100:
            bars = json.loads(kp.read_text(encoding="utf-8"))
        else:
            env = kline_provider.fetch("kline", sym, start="2010-01-01", end="2026-12-31", fq="none")
            bars = sorted(
                [dict(b) for b in ((env.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")],
                key=lambda x: str(x["date"]),
            )
            kp.write_text(json.dumps(bars, ensure_ascii=False), encoding="utf-8")
        kline_bars[sym] = bars

    # Map BALANCE_SPECS names -> tag tuples for exact winning-tag inspection
    bal_tags = {name: tags for name, _uk, tags in BALANCE_SPECS}

    summary_rows: list[dict[str, Any]] = []
    failed_rows: list[dict[str, Any]] = []
    for rec in records:
        sid = str(rec["snapshot_id"])
        sym = str(rec["symbol"])
        as_of = str(rec["as_of"])
        xp = xbrl_paths[sym]

        raw_payload = json.loads(xp.read_text(encoding="utf-8"))
        filtered_facts = filter_companyfacts_as_of(raw_payload.get("facts") or {}, as_of)
        env = sec_provider.fetch(
            "financials",
            sym,
            companyfacts_file=str(xp),
            as_of=as_of,
            years=12,
        )
        tables = env.data or {}
        inc_rows = tables.get("income") or []
        bal_rows = tables.get("balance") or []
        cf_rows = tables.get("cashflow") or []

        # Strict point-in-time FY history (only completed FY rows filed <= as_of)
        fy_map: dict[int, dict[str, Any]] = {}
        for r in inc_rows:
            if r.get("fp") != "FY":
                continue
            rev = r.get("Revenue")
            ni = r.get("NetIncome")
            if isinstance(rev, (int, float)) and isinstance(ni, (int, float)):
                fy_yr = int(str(r["_date"])[:4])
                if fy_yr not in fy_map:
                    fy_map[fy_yr] = {
                        "fy": fy_yr,
                        "period_end": str(r["_date"])[:10],
                        "filed": r.get("filed"),
                        "revenue": round(float(rev) / YI, 4),
                        "net_income": round(float(ni) / YI, 4),
                    }
        fy_history = [fy_map[y] for y in sorted(fy_map.keys())][-7:]

        ttm_ni, ni_filed = _extract_ttm_flow(inc_rows, "NetIncome")
        ttm_rev, rev_filed = _extract_ttm_flow(inc_rows, "Revenue")
        ttm_div, div_filed = _extract_ttm_flow(cf_rows, "DividendsPaid")
        ttm_bb, bb_filed = _extract_ttm_flow(cf_rows, "ShareRepurchase")

        # Balance sheet: latest substantive balance sheet row (ignore cover-page-only share rows)
        bs_row = next(
            (r for r in bal_rows if r.get("TotalAssets") is not None or r.get("TotalCurrentAssets") is not None),
            bal_rows[0] if bal_rows else {},
        )
        bs_end = str(bs_row.get("_date") or "")[:10]
        bs_filed = str(bs_row.get("filed") or "")

        cash_val, cash_tag, _ = _pick_winning_tag_value(filtered_facts, bal_tags["CashEquivalents"], bs_end)
        st_val, st_tag, _ = _pick_winning_tag_value(filtered_facts, bal_tags["ShortTermInvestments"], bs_end)
        lt_sec_val, lt_sec_tag, _ = _pick_winning_tag_value(
            filtered_facts, bal_tags["LongTermMarketableSecurities"], bs_end
        )
        # Note: treat CashCashEquivalentsAndShortTermInvestments as already including ST investments
        cash_includes_st = cash_tag == "CashCashEquivalentsAndShortTermInvestments"
        cash_eq_raw = float(cash_val if cash_val is not None else (bs_row.get("CashEquivalents") or 0.0))
        st_inv_raw = float(st_val if st_val is not None else (bs_row.get("ShortTermInvestments") or 0.0))
        lt_sec_raw = float(lt_sec_val if lt_sec_val is not None else (bs_row.get("LongTermMarketableSecurities") or 0.0))

        st_debt_raw = float(bs_row.get("ShortTermDebt") or 0.0)
        lt_debt_raw = float(bs_row.get("LongTermDebt") or 0.0)
        total_debt_raw = float(bs_row.get("TotalDebt") if bs_row.get("TotalDebt") is not None else (st_debt_raw + lt_debt_raw))
        ca_raw = float(bs_row.get("TotalCurrentAssets") or 0.0)
        cl_raw = float(bs_row.get("TotalCurrentLiabilities") or 0.0)

        shares_raw, shares_filed, shares_source = _select_fresh_shares(bal_rows, inc_rows, as_of)

        # Unadjusted price <= as_of
        eligible_bars = [b for b in kline_bars[sym] if str(b.get("date") or "") <= as_of]
        if not eligible_bars:
            raise RuntimeError(f"{sid}: no kline bar <= {as_of} for {sym}")
        last_bar = eligible_bars[-1]
        price = float(last_bar.get("last") or last_bar.get("close") or 0.0)
        price_date = str(last_bar["date"])[:10]

        rf_10y, rf_date = _lookup_us10y_as_of(as_of, treasury_dir)

        filed_dates = [
            d for d in (ni_filed, rev_filed, div_filed, bb_filed, bs_filed, shares_filed)
            if d and _DATE_RE.match(str(d)[:10])
        ]
        max_filed = max(filed_dates) if filed_dates else ""

        ref_px = float(rec["ref_13f_price"])
        px_diff_pct = abs(price - ref_px) / ref_px if ref_px > 0 else 1.0
        ni_yi = (ttm_ni / YI) if ttm_ni is not None else 0.0
        sh_yi = shares_raw / YI
        ttm_pe = (price * sh_yi) / ni_yi if (ni_yi > 0 and sh_yi > 0) else None

        issues: list[str] = []
        data_leak = False
        if not max_filed or max_filed > as_of:
            issues.append(f"max_filed={max_filed} > as_of={as_of}")
            data_leak = True
        if price_date > as_of:
            issues.append(f"price_date={price_date} > as_of={as_of}")
            data_leak = True
        if rf_date > as_of:
            issues.append(f"rf_date={rf_date} > as_of={as_of}")
            data_leak = True
        if px_diff_pct > 0.25:
            issues.append(f"price {price:.2f} deviates {px_diff_pct:.1%} from ref_13f_price {ref_px:.2f}")
        if ni_yi <= 0:
            issues.append(f"ttm_net_income_yi={ni_yi:.2f} <= 0")
        if sh_yi <= 0:
            issues.append(f"total_shares_yi={sh_yi:.4f} <= 0")
        if ttm_pe is None or not (3.0 <= ttm_pe <= 150.0):
            issues.append(f"ttm_pe={ttm_pe} out of [3, 150]")

        snap_obj = {
            **rec,
            "price": round(price, 4),
            "price_date": price_date,
            "rf_10y": round(rf_10y, 5),
            "rf_date": rf_date,
            "financials": {
                "unit": "1e8_USD_and_1e8_shares",
                "bs_period_end": bs_end,
                "ttm_net_income": round(ni_yi, 4),
                "ttm_revenue": round((ttm_rev or 0.0) / YI, 4),
                "ttm_dividends": round(abs(ttm_div or 0.0) / YI, 4),
                "ttm_buybacks": round(abs(ttm_bb or 0.0) / YI, 4),
                "total_shares": round(sh_yi, 6),
                "shares_source": shares_source,
                "cash_and_equivalents": round(cash_eq_raw / YI, 4),
                "cash_tag": cash_tag,
                "short_term_investments": round(st_inv_raw / YI, 4),
                "st_inv_tag": st_tag,
                "long_term_marketable_securities": round(lt_sec_raw / YI, 4),
                "lt_sec_tag": lt_sec_tag,
                "cash_includes_st": cash_includes_st,
                "short_term_debt": round(st_debt_raw / YI, 4),
                "long_term_debt": round(lt_debt_raw / YI, 4),
                "total_debt": round(total_debt_raw / YI, 4),
                "current_assets": round(ca_raw / YI, 4),
                "current_liabilities": round(cl_raw / YI, 4),
            },
            "fy_history": fy_history,
            "audit": {
                "ok": len(issues) == 0,
                "data_leak": data_leak,
                "max_filed": max_filed,
                "price_date": price_date,
                "rf_date": rf_date,
                "px_vs_ref_pct": round(px_diff_pct, 4),
                "ttm_pe": round(ttm_pe, 2) if ttm_pe is not None else None,
                "issues": issues,
            },
        }
        (snap_dir / f"{sid}.json").write_text(
            json.dumps(snap_obj, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        row_info = {
            "snapshot_id": sid,
            "split": rec["split"],
            "as_of": as_of,
            "price": round(price, 2),
            "ref_13f_price": ref_px,
            "rf_10y": round(rf_10y, 4),
            "ttm_ni_yi": round(ni_yi, 2),
            "ttm_pe": round(ttm_pe, 2) if ttm_pe is not None else None,
            "ok": len(issues) == 0,
            "issues": issues,
        }
        summary_rows.append(row_info)
        if issues:
            failed_rows.append(row_info)

    report = {
        "total_snapshots": len(summary_rows),
        "audit_ok": len(summary_rows) - len(failed_rows),
        "audit_failed": len(failed_rows),
        "leak_count": sum(1 for r in summary_rows if any("max_filed" in x or "price_date" in x or "rf_date" in x for x in r["issues"])),
        "failed": failed_rows,
        "snapshots_dir": str(snap_dir),
    }
    (root / "fetch_summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _load_snapshots(work_root: Path, registry_path: Path = DEFAULT_REGISTRY) -> list[dict[str, Any]]:
    records = load_val_registry(registry_path)
    snap_dir = _val_root(work_root) / "snapshots"
    snaps: list[dict[str, Any]] = []
    for rec in records:
        p = snap_dir / f"{rec['snapshot_id']}.json"
        if not p.is_file():
            raise FileNotFoundError(f"Missing fetched snapshot: {p} (run fetch-snapshots first)")
        snap = json.loads(p.read_text(encoding="utf-8"))
        if not (snap.get("audit") or {}).get("ok"):
            raise ValueError(f"Snapshot {rec['snapshot_id']} failed audit: {(snap.get('audit') or {}).get('issues')}")
        snaps.append(snap)
    return snaps


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Buffett valuation RL calibration workbench")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_fetch = sub.add_parser("fetch-snapshots", help="Fetch strictly time-locked L1 snapshots into val_calibration/")
    p_fetch.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    p_fetch.add_argument("--work-root", default="")

    p_run = sub.add_parser("run", help="Evaluate one rule version across Train + Holdout")
    p_run.add_argument("--version", choices=VALID_RULE_VERSIONS, required=True)
    p_run.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    p_run.add_argument("--work-root", default="")
    p_run.add_argument("--label", default="")
    p_run.add_argument("--record-tsv", action="store_true")
    p_run.add_argument("--deliver", action="store_true")

    p_cmp = sub.add_parser("compare", help="Compare baseline vs candidate rule and produce stop-and-align proposal")
    p_cmp.add_argument("--base", choices=VALID_RULE_VERSIONS, default="v0")
    p_cmp.add_argument("--cand", choices=VALID_RULE_VERSIONS, default="v1_r1_net_cash")
    p_cmp.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    p_cmp.add_argument("--work-root", default="")
    p_cmp.add_argument("--label", default="iter1_r1_net_cash")
    p_cmp.add_argument(
        "--hypothesis",
        default="R1: 经营现金流折现（DCF）+ 税后超额净现金独立加回（含利息去重，其余参数与 v0 完全一致）",
    )
    p_cmp.add_argument("--record-tsv", action="store_true")
    p_cmp.add_argument("--deliver", action="store_true")

    args = ap.parse_args(argv)
    work_root = resolve_work_root(args.work_root or None)
    root = _val_root(work_root)
    root.mkdir(parents=True, exist_ok=True)
    tsv_path = root / "results.tsv"

    if args.cmd == "fetch-snapshots":
        rep = fetch_snapshots(registry_path=Path(args.registry), work_root=work_root)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep["audit_failed"] == 0 else 1

    snaps = _load_snapshots(work_root, Path(args.registry))

    if args.cmd == "run":
        ev = evaluate_suite(snaps, rule_version=args.version)
        label = args.label or f"{args.version}_baseline"
        out_json = root / f"eval_{label}.json"
        out_json.write_text(json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8")
        out_md = root / f"report_{label}.md"
        out_md.write_text(render_baseline_report(ev, label=label), encoding="utf-8")
        if args.record_tsv:
            tr, ho = ev["train"], ev["holdout"]
            _append_tsv(
                tsv_path,
                [
                    label, _now_ts(), args.version, "baseline",
                    tr["cases_evaluated"], tr["total_score"], tr["max_possible_score"],
                    tr["exact_acc"], tr["directional_acc"], tr["buy_recall"],
                    tr["overpay_buy_count"], tr["data_leak_count"],
                    ho["cases_evaluated"], ho["total_score"], ho["max_possible_score"],
                    ho["overpay_buy_count"], ho["data_leak_count"],
                    f"holdout_n={ho['cases_evaluated']}", "unmodified production baseline",
                ],
            )
        inbox = None
        if args.deliver:
            inbox = _deliver_inbox(
                out_md,
                title=f"巴菲特估值校准基线 · {label}",
                source_key=f"rehearsal://val/{label}",
            )
        print(json.dumps({
            "label": label,
            "rule_version": args.version,
            "train": ev["train"],
            "holdout": ev["holdout"],
            "eval_json": str(out_json),
            "report_md": str(out_md),
            "tsv_path": str(tsv_path) if args.record_tsv else None,
            "inbox": inbox,
        }, ensure_ascii=False, indent=2))
        return 0

    base_ev = evaluate_suite(snaps, rule_version=args.base)
    cand_ev = evaluate_suite(snaps, rule_version=args.cand)
    verdict = judge_candidate(base_ev, cand_ev)
    out_json = root / f"compare_{args.label}.json"
    out_json.write_text(
        json.dumps({"label": args.label, "hypothesis": args.hypothesis, "verdict": verdict, "base": base_ev, "cand": cand_ev}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    out_md = root / f"proposal_{args.label}.md"
    out_md.write_text(
        render_alignment_report(base_ev, cand_ev, verdict, label=args.label, hypothesis=args.hypothesis),
        encoding="utf-8",
    )
    if args.record_tsv:
        tr, ho = cand_ev["train"], cand_ev["holdout"]
        _append_tsv(
            tsv_path,
            [
                args.label, _now_ts(), args.cand, verdict["decision"],
                tr["cases_evaluated"], tr["total_score"], tr["max_possible_score"],
                tr["exact_acc"], tr["directional_acc"], tr["buy_recall"],
                tr["overpay_buy_count"], tr["data_leak_count"],
                ho["cases_evaluated"], ho["total_score"], ho["max_possible_score"],
                ho["overpay_buy_count"], ho["data_leak_count"],
                verdict["holdout_verdict"], args.hypothesis,
            ],
        )
    inbox = None
    if args.deliver:
        inbox = _deliver_inbox(
            out_md,
            title=f"巴菲特估值校准对齐单 · {args.label} ({verdict['decision']})",
            source_key=f"rehearsal://val/{args.label}",
        )
    print(json.dumps({
        "label": args.label,
        "verdict": verdict,
        "base_train": base_ev["train"],
        "cand_train": cand_ev["train"],
        "base_holdout": base_ev["holdout"],
        "cand_holdout": cand_ev["holdout"],
        "compare_json": str(out_json),
        "proposal_md": str(out_md),
        "tsv_path": str(tsv_path) if args.record_tsv else None,
        "inbox": inbox,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
