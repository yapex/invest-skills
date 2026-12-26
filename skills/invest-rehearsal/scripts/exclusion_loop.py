#!/usr/bin/env python3
"""Automated closed-loop negative-sample exclusion & autoresearch engine.

Connects:
  bootstrap -> propose-batch -> ingest (stratified one-way generation ratchet)
  -> verify-train (AST white-box guard + pytest gate + train-only scalar score for $autoresearch)
  -> gate-verdict (single-unseal generational holdout ratchet + TrialLedger + STE report + handoff.json)
  -> prepare-round (one-command expansion + train-only diagnostic brief + $autoresearch launch card).

Strictly zero hardcoded company names or stock tickers in executable code;
all mappings, seed banks, and legacy hard-fraud tags live in `cases/*.json`.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import math
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
CASES_DIR = SKILL_DIR / "cases"
VAL_SCRIPTS = SKILL_DIR.parent / "valuation" / "scripts"
DP_SCRIPTS = SKILL_DIR.parent / "data-pipeline" / "scripts"
SHARED_SCRIPTS = SKILL_DIR.parent / "invest-shared" / "scripts"

for _p in (str(SCRIPTS_DIR), str(VAL_SCRIPTS), str(DP_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _ensure_pit_backtest() -> Any:
    try:
        import pit_backtest as pb  # type: ignore
        return pb
    except ImportError:
        candidates: list[Path] = []
        env_src = os.environ.get("PIT_BACKTEST_SRC", "").strip()
        if env_src:
            candidates.append(Path(env_src).expanduser().resolve())
        home = Path.home()
        repo_root = SKILL_DIR.parents[1]
        git_marker = repo_root / ".git"
        if git_marker.is_file():
            try:
                txt = git_marker.read_text(encoding="utf-8", errors="ignore")
                if txt.startswith("gitdir:"):
                    gd = Path(txt.split(":", 1)[1].strip())
                    if not gd.is_absolute():
                        gd = (repo_root / gd).resolve()
                    if len(gd.parents) >= 3:
                        repo_root = gd.parents[2]
            except OSError:
                pass
        candidates.extend([
            repo_root.parent / "wiki-desk" / "packages" / "pit-backtest" / "src",
            home / "workspace" / "wiki-desk" / "packages" / "pit-backtest" / "src",
            SKILL_DIR.parents[2] / "wiki-desk" / "packages" / "pit-backtest" / "src",
        ])
        for cand in candidates:
            if (cand / "pit_backtest").is_dir():
                if str(cand) not in sys.path:
                    sys.path.insert(0, str(cand))
                import pit_backtest as pb  # type: ignore
                return pb
        raise RuntimeError("pit_backtest package not found; set PIT_BACKTEST_SRC or install package.")


pb = _ensure_pit_backtest()
from pit_backtest.dates import i32_to_iso  # noqa: E402
from pit_backtest.ledger import TrialLedger  # noqa: E402
from pit_backtest.xbrl_index import CompanyFactsIndex, extract_us_pit_checkpoints  # noqa: E402
from schema import resolve_ai_desk_url, resolve_work_root  # noqa: E402

DEFAULT_AH_MAP = CASES_DIR / "ah_dual_listings_v1.json"
DEFAULT_SEED_BANK = CASES_DIR / "candidate_seed_bank_v1.json"
DEFAULT_V2_PATH = SCRIPTS_DIR / "v2_fcf_valuation.py"

TICKER_CODE_RE = re.compile(r"^(?:us[A-Z][A-Z0-9.-]{0,5}|(?:sh|sz)\d{6}|hk\d{5})$")
CIK_10_RE = re.compile(r"^\d{10}$")
NEG_GROUPS = frozenset({"B_cyclical", "C_value_trap", "D_fraud_delist"})
ALL_GROUPS = ("A_quality", "B_cyclical", "C_value_trap", "D_fraud_delist")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _loop_root(work_root: Path, explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    return work_root / "exclusion_loop"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_v2_module(path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(f"v2_cand_{int(time.time() * 1e6)}", str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# A/H Dual-Listing Deduplication Helpers
# ---------------------------------------------------------------------------

def load_ah_equiv_map(path: Path = DEFAULT_AH_MAP) -> dict[str, set[str]]:
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    adj: dict[str, set[str]] = {}
    for pair in payload.get("pairs") or []:
        if not isinstance(pair, list) or len(pair) < 2:
            continue
        grp = {str(x).strip() for x in pair if str(x).strip()}
        for sym in grp:
            adj.setdefault(sym, set()).update(grp)
    return adj


def expand_symbol_aliases(symbol: str, ah_map: dict[str, set[str]]) -> set[str]:
    return set(ah_map.get(symbol, set())) | {symbol}


def check_dual_listing_conflicts(
    new_symbols: Sequence[str],
    existing_symbols: set[str],
    ah_map: dict[str, set[str]],
) -> list[tuple[str, str]]:
    """Return list of (new_sym, conflicting_existing_sym) for direct or A/H equivalence collisions."""
    conflicts: list[tuple[str, str]] = []
    seen_batch: dict[str, str] = {}
    for sym in new_symbols:
        aliases = expand_symbol_aliases(sym, ah_map)
        hit = sorted(aliases & existing_symbols)
        if hit:
            conflicts.append((sym, hit[0]))
            continue
        for al in aliases:
            if al in seen_batch and seen_batch[al] != sym:
                conflicts.append((sym, seen_batch[al]))
                break
        else:
            for al in aliases:
                seen_batch[al] = sym
    return conflicts


def derive_yahoo_ticker(symbol: str, market: str) -> str:
    mkt = market.lower()
    if mkt == "cn":
        if symbol.startswith("sh"):
            return f"{symbol[2:]}.SS"
        if symbol.startswith("sz"):
            return f"{symbol[2:]}.SZ"
        return f"{symbol}.SS"
    if mkt == "hk":
        digits = symbol[2:] if symbol.startswith("hk") else symbol
        if len(digits) == 5 and digits.startswith("0"):
            digits = digits[1:]
        return f"{digits}.HK"
    return symbol[2:] if symbol.startswith("us") else symbol


# ---------------------------------------------------------------------------
# AST White-Box Zero-Hardcoding & Complexity Audit
# ---------------------------------------------------------------------------

def audit_candidate_ast(path: Path, *, max_branches: int = 280) -> dict[str, Any]:
    """Enforce zero hardcoded tickers/CIKs and bounded branch complexity on candidate evaluator."""
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(path))

    # Collect module & function docstring Constant node ids to ignore prose examples
    doc_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
                if isinstance(node.body[0].value.value, str):
                    doc_ids.add(id(node.body[0].value))

    bad_tokens: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in doc_ids:
            tok = node.value.strip()
            if TICKER_CODE_RE.match(tok) or CIK_10_RE.match(tok):
                bad_tokens.append(tok)

    branch_count = sum(1 for n in ast.walk(tree) if isinstance(n, (ast.If, ast.IfExp, ast.BoolOp)))
    issues: list[str] = []
    if bad_tokens:
        issues.append(f"AST_HARDCODED_TICKER:{sorted(set(bad_tokens))[:5]}")
    if branch_count > max_branches:
        issues.append(f"AST_COMPLEXITY_EXCEEDED:{branch_count}>{max_branches}")
    return {
        "ok": len(issues) == 0,
        "branch_count": branch_count,
        "max_branches": max_branches,
        "bad_tokens": sorted(set(bad_tokens)),
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Incremental Store & Registry Helpers
# ---------------------------------------------------------------------------

def _load_registry(loop_dir: Path) -> dict[str, Any]:
    rp = loop_dir / "pool_registry.json"
    if not rp.is_file():
        raise FileNotFoundError(f"pool_registry.json not found under {loop_dir}; run `bootstrap` first.")
    return json.loads(rp.read_text(encoding="utf-8"))


def _save_registry(loop_dir: Path, reg: dict[str, Any]) -> None:
    loop_dir.mkdir(parents=True, exist_ok=True)
    reg["updated_at"] = _now_iso()
    (loop_dir / "pool_registry.json").write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")


def _extract_panel_bars(panel: Any, s: int) -> list[dict[str, Any]]:
    b0 = int(panel.bar_offsets[s])
    b1 = int(panel.bar_offsets[s + 1])
    return [
        {
            "date": i32_to_iso(int(panel.date_i32[k])),
            "unadj_close": float(panel.unadj_close[k]),
            "adj_close": float(panel.adj_close[k]),
            "split_ratio": float(panel.split_ratio[k]),
            "rf_10y": float(panel.rf_10y[k]),
            "cash_rf": float(panel.cash_rf[k]),
            "tier2_tr": float(panel.cum_tier2_tr[k]),
            "fx_to_base": float(panel.fx_to_base[k]),
        }
        for k in range(b0, b1)
    ]


def _clean_cp(cp: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in cp.items() if not k.startswith("_")}


def _compile_master_panel(loop_dir: Path, reg: dict[str, Any]) -> Any:
    bars_dir = loop_dir / "bars_store"
    cps_dir = loop_dir / "checkpoints_store"
    uni: list[dict[str, Any]] = []
    bars_map: dict[str, list[dict[str, Any]]] = {}
    cps_map: dict[str, list[dict[str, Any]]] = {}
    for row in reg["stocks"]:
        sym = str(row["symbol"])
        bars_map[sym] = json.loads((bars_dir / f"{sym}.json").read_text(encoding="utf-8"))
        cps_map[sym] = json.loads((cps_dir / f"{sym}.json").read_text(encoding="utf-8"))
        uni.append({
            "symbol": sym,
            "market": row["market"],
            "group": row["group"],
            "split": row["split"],
            "filings_per_year": int(row.get("filings_per_year") or 4),
            "delisted": bool(row.get("delisted", False)),
            "delisted_residual_ratio": float(row.get("delisted_residual_ratio", 0.0 if row.get("delisted") else 1.0)),
        })
    panel = pb.compile_panel(uni, bars_map, cps_map)
    npz_path = loop_dir / "panel_master.npz"
    pb.save_panel_npz(panel, npz_path)
    reg["panel_sha256"] = panel.source_sha256
    reg["total_stocks"] = len(uni)
    _save_registry(loop_dir, reg)
    return panel


# ---------------------------------------------------------------------------
# Subcommand 1: bootstrap (migrate existing audited panels into Gen-1 store)
# ---------------------------------------------------------------------------

def cmd_bootstrap(args: argparse.Namespace) -> dict[str, Any]:
    work_root = resolve_work_root(args.work_root or None)
    loop_dir = _loop_root(work_root, args.loop_dir or None)
    p115_path = Path(args.portfolio_npz) if args.portfolio_npz else (work_root / "val_backtest" / "portfolio_v2" / "panel_portfolio_115_v26.npz")
    pneg_path = Path(args.neg_npz) if args.neg_npz else (work_root / "val_backtest" / "neg_minefield_v1" / "panel_neg_minefield.npz")
    m115_path = p115_path.parent / "meta_115_v26.json"
    mneg_path = pneg_path.parent / "meta_neg_minefield.json"
    seed_cfg = json.loads(Path(args.seed_bank or DEFAULT_SEED_BANK).read_text(encoding="utf-8"))
    legacy_hard_frauds = set(seed_cfg.get("hard_fraud_legacy_symbols") or [])

    p115 = pb.load_panel_npz(p115_path)
    pneg = pb.load_panel_npz(pneg_path)
    meta_115 = {r["symbol"]: r for r in json.loads(m115_path.read_text(encoding="utf-8"))["stocks"]} if m115_path.is_file() else {}
    meta_neg = {r["symbol"]: r for r in json.loads(mneg_path.read_text(encoding="utf-8"))["stocks"]} if mneg_path.is_file() else {}

    bars_dir = loop_dir / "bars_store"
    cps_dir = loop_dir / "checkpoints_store"
    bars_dir.mkdir(parents=True, exist_ok=True)
    cps_dir.mkdir(parents=True, exist_ok=True)
    (loop_dir / "experiments").mkdir(parents=True, exist_ok=True)

    stocks: list[dict[str, Any]] = []
    seen: set[str] = set()
    for panel, meta_map, split_map in (
        (p115, meta_115, {"train": "train", "blind_42": "blind_gen_1", "familiar_extra": "familiar_extra"}),
        (pneg, meta_neg, {"neg_train": "train", "neg_blind": "blind_gen_1"}),
    ):
        for s in range(panel.n_stocks):
            sym = panel.symbols[s]
            if sym in seen:
                raise ValueError(f"Duplicate symbol during bootstrap: {sym}")
            seen.add(sym)
            old_sp = panel.splits[s]
            new_sp = split_map.get(old_sp, old_sp)
            grp = panel.groups[s]
            m = meta_map.get(sym) or {}
            bars = _extract_panel_bars(panel, s)
            cps = [_clean_cp(c) for c in panel.checkpoints[s]]
            (bars_dir / f"{sym}.json").write_text(json.dumps(bars, ensure_ascii=False), encoding="utf-8")
            (cps_dir / f"{sym}.json").write_text(json.dumps(cps, ensure_ascii=False), encoding="utf-8")
            stocks.append({
                "symbol": sym,
                "company": m.get("company", sym),
                "market": panel.markets[s],
                "group": grp,
                "split": new_sp,
                "generation": 1,
                "filings_per_year": int(panel.filings_per_year[s]),
                "delisted": bool(panel.delisted[s]),
                "delisted_residual_ratio": float(panel.delisted_residual_ratio[s]),
                "hard_fraud": bool(grp == "D_fraud_delist" or sym in legacy_hard_frauds),
                "bars": len(bars),
                "cps": len(cps),
                "last_date": bars[-1]["date"] if bars else "",
            })

    reg = {
        "version": "1.0",
        "current_generation": 1,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "stocks": stocks,
        "split_counts": dict(Counter(r["split"] for r in stocks)),
    }
    panel_master = _compile_master_panel(loop_dir, reg)
    return {
        "loop_dir": str(loop_dir),
        "total_stocks": panel_master.n_stocks,
        "split_counts": reg["split_counts"],
        "panel_sha256": panel_master.source_sha256,
    }


# ---------------------------------------------------------------------------
# Subcommand 2: propose-batch (train-only gap analysis -> fresh seed batch)
# ---------------------------------------------------------------------------

def propose_next_batch(
    reg: dict[str, Any],
    *,
    seed_bank_path: Path = DEFAULT_SEED_BANK,
    ah_map_path: Path = DEFAULT_AH_MAP,
    size: int = 12,
    focus: str = "weak_cells",
    latest_train_eval: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    ah_map = load_ah_equiv_map(ah_map_path)
    existing = {r["symbol"] for r in reg["stocks"]}
    seed_data = json.loads(seed_bank_path.read_text(encoding="utf-8"))
    pool = []
    for c in seed_data.get("candidates") or []:
        sym = str(c["symbol"]).strip()
        if expand_symbol_aliases(sym, ah_map) & existing:
            continue
        pool.append(dict(c))

    if focus == "negative_only":
        pool = [c for c in pool if c["group"] in NEG_GROUPS]

    # Count ONLY active `train` cells (strictly ignore blind_gen_*)
    cell_counts = Counter((r["market"], r["group"]) for r in reg["stocks"] if r["split"] == "train")
    leak_by_group = Counter()
    if latest_train_eval:
        for lk in latest_train_eval.get("leak_details") or []:
            leak_by_group[lk.get("group", "")] += 1

    # Prioritize underrepresented train cells (and leaking groups under weak_cells)
    def _cell_key(c: dict[str, Any]) -> tuple[float, int, str]:
        cnt = cell_counts[(c["market"], c["group"])]
        if focus == "weak_cells":
            leak_w = leak_by_group[c["group"]]
            is_d = 1 if c["group"] == "D_fraud_delist" else 0
            # Lower score -> picked earlier
            prio = cnt - 3.0 * leak_w - 2.0 * is_d
        else:
            prio = float(cnt)
        return (prio, cnt, c["symbol"])

    # Round-robin across (market, group) buckets so batches stay market-balanced
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for c in sorted(pool, key=lambda x: x["symbol"]):
        buckets.setdefault((c["market"], c["group"]), []).append(c)
    ordered_keys = sorted(buckets.keys(), key=lambda k: _cell_key(buckets[k][0]))

    chosen: list[dict[str, Any]] = []
    chosen_syms: set[str] = set()
    round_idx = 0
    while len(chosen) < size:
        added_any = False
        for k in ordered_keys:
            if len(chosen) >= size:
                break
            b_list = buckets[k]
            if round_idx < len(b_list):
                cand = b_list[round_idx]
                if not (expand_symbol_aliases(cand["symbol"], ah_map) & chosen_syms):
                    chosen.append(cand)
                    chosen_syms.add(cand["symbol"])
                    added_any = True
        if not added_any:
            break
        round_idx += 1
    return chosen


def cmd_propose_batch(args: argparse.Namespace) -> dict[str, Any]:
    work_root = resolve_work_root(args.work_root or None)
    loop_dir = _loop_root(work_root, args.loop_dir or None)
    reg = _load_registry(loop_dir)
    last_tr = None
    tr_eval_path = loop_dir / "experiments" / "latest_train_eval.json"
    if tr_eval_path.is_file():
        last_tr = json.loads(tr_eval_path.read_text(encoding="utf-8"))
    batch = propose_next_batch(
        reg,
        seed_bank_path=Path(args.seed_bank or DEFAULT_SEED_BANK),
        ah_map_path=Path(args.ah_map or DEFAULT_AH_MAP),
        size=int(args.size),
        focus=args.focus,
        latest_train_eval=last_tr,
    )
    out_p = Path(args.out) if args.out else (loop_dir / "experiments" / f"proposed_batch_gen_{int(reg['current_generation']) + 1}.json")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    payload = {"proposed_for_generation": int(reg["current_generation"]) + 1, "focus": args.focus, "stocks": batch}
    out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"out_path": str(out_p), "count": len(batch), "stocks": batch}


# ---------------------------------------------------------------------------
# Subcommand 3: ingest (fetch primary filings + bars, dedup, ratchet split)
# ---------------------------------------------------------------------------

def _build_cn_hk_bars_from_tencent(
    *,
    market: str,
    tk_none_bars: list[dict[str, Any]],
    tk_qfq_bars: list[dict[str, Any]],
    h00300_rows: list[dict[str, Any]],
    cn10y_pts: list[tuple[str, float]],
    cn3m_pts: list[tuple[str, float]],
    fx_pts: list[tuple[str, float]],
    end_date: str,
) -> list[dict[str, Any]]:
    none_sorted = sorted(
        [b for b in tk_none_bars if b.get("date") and (b.get("last") or b.get("close"))],
        key=lambda x: str(x["date"])[:10],
    )
    qfq_map = {
        str(b["date"])[:10]: float(b.get("last") or b.get("close"))
        for b in tk_qfq_bars
        if b.get("date") and (b.get("last") or b.get("close")) and float(b.get("last") or b.get("close")) > 0
    }
    tr_map = {r["date"]: float(r["close"]) for r in h00300_rows}
    stitch_ratio = 1.0
    for b in none_sorted:
        d = str(b["date"])[:10]
        if d in qfq_map:
            px_u = float(b.get("last") or b.get("close"))
            if px_u > 0:
                stitch_ratio = qfq_map[d] / px_u
                break

    rf_idx = c_idx = fx_idx = 0
    rf_cur = cn10y_pts[0][1] if cn10y_pts else 0.03
    c_cur = cn3m_pts[0][1] if cn3m_pts else rf_cur
    fx_cur = fx_pts[0][1] if (market == "hk" and fx_pts) else 1.0
    tr_cur = None
    out: list[dict[str, Any]] = []
    for b in none_sorted:
        d = str(b["date"])[:10]
        if d > end_date:
            continue
        px_u = float(b.get("last") or b.get("close"))
        if px_u <= 0:
            continue
        while rf_idx < len(cn10y_pts) and cn10y_pts[rf_idx][0] <= d:
            rf_cur = cn10y_pts[rf_idx][1]
            rf_idx += 1
        while c_idx < len(cn3m_pts) and cn3m_pts[c_idx][0] <= d:
            c_cur = cn3m_pts[c_idx][1]
            c_idx += 1
        if market == "hk":
            while fx_idx < len(fx_pts) and fx_pts[fx_idx][0] <= d:
                fx_cur = fx_pts[fx_idx][1]
                fx_idx += 1
        if d in tr_map:
            tr_cur = tr_map[d]
        if tr_cur is None:
            continue
        adj = qfq_map.get(d, px_u * stitch_ratio)
        out.append({
            "date": d,
            "unadj_close": px_u,
            "adj_close": adj if adj > 0 else px_u,
            "split_ratio": 1.0,
            "rf_10y": rf_cur,
            "cash_rf": c_cur,
            "tier2_tr": tr_cur,
            "fx_to_base": fx_cur if market == "hk" else 1.0,
        })
    return out


def _build_us_bars_from_sina(
    *,
    sina_bars: list[dict[str, Any]],
    sp_rows: list[dict[str, Any]],
    us10y_pts: list[tuple[str, float]],
    us3m_pts: list[tuple[str, float]],
    end_date: str,
) -> list[dict[str, Any]]:
    s_sorted = sorted(
        [b for b in sina_bars if b.get("date") and (b.get("last") or b.get("close"))],
        key=lambda x: str(x["date"])[:10],
    )
    sp_map = {str(r["date"])[:10]: float(r["adj_close"]) for r in sp_rows}
    rf_idx = c_idx = 0
    rf_cur = us10y_pts[0][1] if us10y_pts else 0.03
    c_cur = us3m_pts[0][1] if us3m_pts else rf_cur
    tr_cur = None
    out: list[dict[str, Any]] = []
    for b in s_sorted:
        d = str(b["date"])[:10]
        if d > end_date:
            continue
        px = float(b.get("last") or b.get("close"))
        if px <= 0:
            continue
        while rf_idx < len(us10y_pts) and us10y_pts[rf_idx][0] <= d:
            rf_cur = us10y_pts[rf_idx][1]
            rf_idx += 1
        while c_idx < len(us3m_pts) and us3m_pts[c_idx][0] <= d:
            c_cur = us3m_pts[c_idx][1]
            c_idx += 1
        if d in sp_map:
            tr_cur = sp_map[d]
        if tr_cur is None:
            continue
        out.append({
            "date": d,
            "unadj_close": px,
            "adj_close": px,
            "split_ratio": 1.0,
            "rf_10y": rf_cur,
            "cash_rf": c_cur,
            "tier2_tr": tr_cur,
            "fx_to_base": 1.0,
        })
    return out


def _fetch_yahoo_json(ticker: str, cache_path: Path, p1: int, p2: int, retries: int = 1) -> dict[str, Any]:
    if cache_path.is_file() and cache_path.stat().st_size > 1000:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}"
        f"?period1={p1}&period2={p2}&interval=1d&events=div%2Csplits"
    )
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ai-desk-research/1.0)"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if not ((data.get("chart") or {}).get("result") or []):
                raise RuntimeError(f"Empty Yahoo result for {ticker}")
            cache_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            time.sleep(0.2)
            return data
        except Exception as exc:
            last_err = exc
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"Yahoo fetch failed for {ticker}: {last_err}")


def assign_stratified_ratchet_splits(
    rows: list[dict[str, Any]],
    *,
    next_gen: int,
    train_ratio: float = 0.5,
    seed: int = 20261226,
) -> list[dict[str, Any]]:
    """Stratify new stocks by (market, group) into `train` and `blind_gen_<next_gen>`."""
    rng = random.Random(seed + next_gen * 1009)
    by_stratum: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        by_stratum.setdefault((r["market"], r["group"]), []).append(r)

    blind_label = f"blind_gen_{next_gen}"
    out: list[dict[str, Any]] = []
    # For 1-element strata, alternate assignment per group so train & blind stay balanced within each group
    toggle_by_group: dict[str, int] = {}
    for key in sorted(by_stratum.keys()):
        grp_rows = sorted(by_stratum[key], key=lambda x: x["symbol"])
        rng.shuffle(grp_rows)
        if len(grp_rows) == 1:
            grp_name = key[1]
            g_idx = toggle_by_group.get(grp_name, 0)
            grp_rows[0]["split"] = "train" if (g_idx % 2 == 0) else blind_label
            toggle_by_group[grp_name] = g_idx + 1
        else:
            n_tr = max(1, min(len(grp_rows) - 1, int(round(len(grp_rows) * train_ratio))))
            for idx, r in enumerate(grp_rows):
                r["split"] = "train" if idx < n_tr else blind_label
        for r in grp_rows:
            r["generation"] = next_gen
            out.append(r)
    return out


def _parse_specs_arg(raw: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        toks = p.split(":")
        if len(toks) < 3:
            raise ValueError(f"Invalid --specs item {p!r}; expected sym:market:group[:company]")
        sym, mkt, grp = toks[0].strip(), toks[1].strip().lower(), toks[2].strip()
        comp = toks[3].strip() if len(toks) >= 4 else sym
        items.append({
            "symbol": sym,
            "market": mkt,
            "group": grp,
            "company": comp,
            "filings_per_year": 2 if mkt == "hk" else 4,
        })
    return items


def _resolve_allow_unadjusted_fallback(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "allow_unadjusted_fallback", False))


def cmd_refresh_us_xbrl(args: argparse.Namespace) -> dict[str, Any]:
    """Offline-refresh US checkpoints from local SEC XBRL companyfacts caches (adds SBC etc.)."""
    import val_backtest
    from pit_backtest.xbrl_index import CompanyFactsIndex, extract_us_pit_checkpoints, inject_multiclass_shares_into_payload

    work_root = resolve_work_root(args.work_root or None)
    loop_dir = _loop_root(work_root, args.loop_dir or None)
    reg = _load_registry(loop_dir)
    end_date = str(args.end_date)
    end_dt = date.fromisoformat(end_date)

    b1_shared = work_root / "val_backtest"
    cal_shared = work_root / "val_calibration"
    us10y_pts, _ = val_backtest._load_us_rates_map(list(range(2012, end_dt.year + 1)), b1_shared / "treasury_csv", cal_shared / "treasury_csv")

    xbrl_dirs = [
        loop_dir / "raw_cache" / "xbrl_cache",
        b1_shared / "xbrl_cache",
        b1_shared / "batch2_blind_v1" / "xbrl_cache",
        b1_shared / "batch3_blind_v1" / "xbrl_cache",
        b1_shared / "batch4_blind_v1" / "xbrl_cache",
        b1_shared / "portfolio_v1" / "xbrl_cache",
        b1_shared / "neg_minefield_v1" / "xbrl_cache",
        cal_shared / "xbrl_cache",
    ]
    mc_dirs = [
        b1_shared / "xbrl_multiclass_cache",
        b1_shared / "batch2_blind_v1" / "xbrl_multiclass_cache",
        b1_shared / "batch3_blind_v1" / "xbrl_multiclass_cache",
        b1_shared / "batch4_blind_v1" / "xbrl_multiclass_cache",
        b1_shared / "portfolio_v1" / "xbrl_multiclass_cache",
    ]

    def _find_xbrl(sym: str) -> Optional[Path]:
        tkr = sym[2:] if sym.startswith("us") else sym
        for d in xbrl_dirs:
            for cand in (d / f"{sym}_companyfacts.json", d / f"{tkr}_companyfacts.json", d / f"{sym}.json", d / f"{tkr}.json"):
                if cand.is_file() and cand.stat().st_size > 1000:
                    return cand
        return None

    def _load_payload(sym: str, xp: Path) -> dict[str, Any]:
        payload = json.loads(xp.read_text(encoding="utf-8"))
        for md in mc_dirs:
            if not md.exists():
                continue
            for mp in sorted(md.glob(f"{sym}*.json")):
                mc_items = json.loads(mp.read_text(encoding="utf-8"))
                if isinstance(mc_items, list) and mc_items:
                    payload = inject_multiclass_shares_into_payload(payload, mc_items)
        return payload

    def _refresh_cps_for_symbol(sym: str, bars: list[dict[str, Any]], old_cps: list[dict[str, Any]]) -> Optional[list[dict[str, Any]]]:
        xp = _find_xbrl(sym)
        if xp is None or not bars:
            return None
        splits = {b["date"]: float(b["split_ratio"]) for b in bars if abs(float(b.get("split_ratio") or 1.0) - 1.0) > 1e-6}
        sd = str(bars[0]["date"])[:10]
        ed = min(end_date, str(bars[-1]["date"])[:10])
        payload = _load_payload(sym, xp)
        new_cps = extract_us_pit_checkpoints(
            CompanyFactsIndex.from_payload(payload),
            us10y_pts=us10y_pts,
            start_date=sd,
            end_date=ed,
            splits_by_date=splits,
        )
        if not new_cps:
            return None
        # Preserve existing equivalent-share multiplier (e.g. dual-class A/B ratio) purely from data without hardcoding tickers
        old_by_pe = {str(c.get("period_end") or "")[:10]: float((c.get("financials") or {}).get("total_shares") or 0.0) for c in old_cps}
        ratios = []
        for c in new_cps:
            old_sh = old_by_pe.get(str(c.get("period_end") or "")[:10], 0.0)
            new_sh = float((c.get("financials") or {}).get("total_shares") or 0.0)
            if old_sh > 0.0 and new_sh > 0.0:
                r = old_sh / new_sh
                if 1400.0 <= r <= 1600.0:
                    ratios.append(r)
        if ratios and len(ratios) >= max(1, len(new_cps) // 3):
            for c in new_cps:
                sh = float((c.get("financials") or {}).get("total_shares") or 0.0)
                if 0.0 < sh < 0.05:
                    c["financials"]["total_shares"] = round(sh * 1500.0, 6)
        return new_cps

    bars_dir = loop_dir / "bars_store"
    cps_dir = loop_dir / "checkpoints_store"
    refreshed = 0
    missing: list[str] = []
    with_sbc_stocks = 0
    for row in reg["stocks"]:
        if row["market"] != "us":
            continue
        sym = str(row["symbol"])
        bars = json.loads((bars_dir / f"{sym}.json").read_text(encoding="utf-8"))
        old_cps = json.loads((cps_dir / f"{sym}.json").read_text(encoding="utf-8"))
        new_cps = _refresh_cps_for_symbol(sym, bars, old_cps)
        if new_cps is None:
            missing.append(sym)
            continue
        if any((c.get("financials") or {}).get("ttm_sbc") is not None for c in new_cps):
            with_sbc_stocks += 1
        (cps_dir / f"{sym}.json").write_text(json.dumps(new_cps, ensure_ascii=False), encoding="utf-8")
        row["cps"] = len(new_cps)
        refreshed += 1

    panel_master = _compile_master_panel(loop_dir, reg)

    port_out: Optional[str] = None
    port_refreshed = 0
    if args.portfolio_npz:
        p_path = Path(args.portfolio_npz)
        if p_path.is_file():
            p_old = pb.load_panel_npz(p_path)
            uni_p: list[dict[str, Any]] = []
            bars_p: dict[str, list[dict[str, Any]]] = {}
            cps_p: dict[str, list[dict[str, Any]]] = {}
            for s in range(p_old.n_stocks):
                sym = p_old.symbols[s]
                mkt = p_old.markets[s]
                bars_s = _extract_panel_bars(p_old, s)
                old_cps_s = [_clean_cp(c) for c in p_old.checkpoints[s]]
                if mkt == "us":
                    # Reuse freshly written master checkpoints when available and span matches
                    master_cp_f = cps_dir / f"{sym}.json"
                    if master_cp_f.is_file():
                        cand_cps = json.loads(master_cp_f.read_text(encoding="utf-8"))
                    else:
                        cand_cps = _refresh_cps_for_symbol(sym, bars_s, old_cps_s)
                    if cand_cps:
                        cps_p[sym] = cand_cps
                        port_refreshed += 1
                    else:
                        cps_p[sym] = old_cps_s
                else:
                    cps_p[sym] = old_cps_s
                bars_p[sym] = bars_s
                uni_p.append({
                    "symbol": sym,
                    "market": mkt,
                    "group": p_old.groups[s],
                    "split": p_old.splits[s],
                    "filings_per_year": int(p_old.filings_per_year[s]),
                    "delisted": bool(p_old.delisted[s]),
                    "delisted_residual_ratio": float(p_old.delisted_residual_ratio[s]),
                })
            p_new = pb.compile_panel(uni_p, bars_p, cps_p)
            pb.save_panel_npz(p_new, p_path)
            port_out = str(p_path)

    return {
        "us_refreshed": refreshed,
        "us_with_sbc": with_sbc_stocks,
        "missing": missing,
        "panel_sha256": panel_master.source_sha256,
        "portfolio_npz": port_out,
        "portfolio_us_refreshed": port_refreshed,
    }


def cmd_ingest(args: argparse.Namespace) -> dict[str, Any]:
    import pit_cn_hk_data
    import val_backtest
    from core.config import load_config
    from core.http_client import http_get
    from providers.sec_xbrl import SEC_COMPANYFACTS_URL, SecXbrlProvider
    from providers.sina_us_kline import SinaUsKline
    from providers.tencent_kline import TencentKline
    from providers.westock import WestockProvider

    work_root = resolve_work_root(args.work_root or None)
    loop_dir = _loop_root(work_root, args.loop_dir or None)
    reg = _load_registry(loop_dir)
    ah_map = load_ah_equiv_map(Path(args.ah_map or DEFAULT_AH_MAP))

    if args.batch_json:
        raw_b = json.loads(Path(args.batch_json).read_text(encoding="utf-8"))
        cands = list(raw_b["stocks"] if isinstance(raw_b, dict) and "stocks" in raw_b else raw_b)
    elif args.specs:
        cands = _parse_specs_arg(args.specs)
    else:
        raise ValueError("Provide either --batch-json or --specs")

    existing_syms = {r["symbol"] for r in reg["stocks"]}
    conflicts = check_dual_listing_conflicts([str(c["symbol"]) for c in cands], existing_syms, ah_map)
    if conflicts:
        if not args.skip_existing:
            raise ValueError(f"Symbol or A/H dual-listing conflict(s) detected: {conflicts}")
        bad_set = {c[0] for c in conflicts}
        cands = [c for c in cands if c["symbol"] not in bad_set]
    if not cands:
        return {"ingested": 0, "skipped_conflicts": conflicts, "generation": reg["current_generation"]}

    end_date = str(args.end_date)
    end_dt = date.fromisoformat(end_date)
    p1_ts = int(datetime(2012, 1, 1, tzinfo=timezone.utc).timestamp())
    p2_ts = val_backtest.yahoo_events_p2_ts(end_dt)

    b1_shared = work_root / "val_backtest"
    cal_shared = work_root / "val_calibration"
    raw_cache = loop_dir / "raw_cache"
    for d in ("xbrl_cache", "sina_kline_cache", "westock_cache", "tk_none_cache", "tk_qfq_cache", "yahoo_cache"):
        (raw_cache / d).mkdir(parents=True, exist_ok=True)

    us10y_pts, us3m_pts = val_backtest._load_us_rates_map(list(range(2012, end_dt.year + 1)), b1_shared / "treasury_csv", cal_shared / "treasury_csv")
    sp_raw = _fetch_yahoo_json("^SP500TR", b1_shared / "yahoo_cache" / "SP500TR.json", p1_ts, p2_ts)
    sp_rows, _ = val_backtest._parse_yahoo_series(sp_raw)
    cn10y_pts, cn3m_pts = pit_cn_hk_data.load_cn_rates_series(list(range(2012, end_dt.year + 1)), b1_shared / "chinabond_cache")
    h00300_rows = pit_cn_hk_data.load_h00300_series(b1_shared / "csindex_cache" / "H00300.json", start="20120101", end=end_date.replace("-", ""))
    fx_pts = pit_cn_hk_data.load_hkdcny_fx_series(b1_shared / "fx_cache" / "HKDCNY.json")

    cfg = load_config()
    sec = SecXbrlProvider(cfg)
    sina = SinaUsKline()
    ws = WestockProvider(config=cfg)
    tk = TencentKline(config=cfg)

    # Load SEC company_tickers lookup lazily if any US candidate lacks cik
    sec_tk_map: dict[str, tuple[str, str]] = {}
    if any(str(c["market"]).lower() == "us" and not c.get("cik") for c in cands):
        tk_cache = b1_shared / "neg_minefield_v1" / "sec_company_tickers.json"
        if not tk_cache.is_file():
            tk_cache = raw_cache / "sec_company_tickers.json"
            txt = http_get("https://www.sec.gov/files/company_tickers.json", headers=sec._sec_headers(), timeout=20.0, use_proxy=bool(cfg.proxy), proxy=cfg.proxy)
            tk_cache.write_text(txt, encoding="utf-8")
        for v in json.loads(tk_cache.read_text(encoding="utf-8")).values():
            sec_tk_map[str(v["ticker"]).upper()] = (str(v["cik_str"]).zfill(10), str(v["title"]))

    bars_dir = loop_dir / "bars_store"
    cps_dir = loop_dir / "checkpoints_store"
    ingested_rows: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    delist_cutoff = (end_dt - timedelta(days=90)).isoformat()

    for row in cands:
        sym = str(row["symbol"]).strip()
        mkt = str(row["market"]).strip().lower()
        grp = str(row["group"]).strip()
        sd = str(row.get("start_date") or "2013-01-01")
        min_bars = int(row.get("min_bars") or 200)
        fpy = int(row.get("filings_per_year") or (2 if mkt == "hk" else 4))
        yt = str(row.get("yahoo_ticker") or derive_yahoo_ticker(sym, mkt))
        comp = str(row.get("company") or sym)
        try:
            if mkt == "us":
                cik10 = str(row.get("cik") or "").strip()
                if not cik10:
                    key_t = (sym[2:] if sym.startswith("us") else sym).upper()
                    hit = sec_tk_map.get(key_t)
                    if not hit:
                        raise RuntimeError(f"SEC CIK not found for {sym}")
                    cik10, sec_title = hit
                    if comp == sym:
                        comp = sec_title
                xp = raw_cache / "xbrl_cache" / f"{sym}_companyfacts.json"
                if not (xp.is_file() and xp.stat().st_size > 1000):
                    raw_txt = http_get(SEC_COMPANYFACTS_URL.format(cik=cik10), headers=sec._sec_headers(), timeout=30.0, use_proxy=bool(cfg.proxy), proxy=cfg.proxy)
                    xp.write_text(raw_txt, encoding="utf-8")
                    time.sleep(0.18)
                kp = raw_cache / "sina_kline_cache" / f"{sym}.json"
                if kp.is_file() and kp.stat().st_size > 100:
                    sina_bars = json.loads(kp.read_text(encoding="utf-8"))
                else:
                    env = sina.fetch("kline", sym, start="2012-01-01", end=end_date, fq="none")
                    sina_bars = sorted([dict(b) for b in ((env.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")], key=lambda x: str(x["date"]))
                    kp.write_text(json.dumps(sina_bars, ensure_ascii=False), encoding="utf-8")
                splits: dict[str, float] = {}
                try:
                    y_raw = _fetch_yahoo_json(yt, raw_cache / "yahoo_cache" / f"{yt}.json", p1_ts, p2_ts)
                    y_rows, splits = val_backtest._parse_yahoo_series(y_raw)
                    mb, _ = val_backtest._merge_daily_bars(y_rows, splits, sina_bars, sp_rows, us10y_pts, us3m_pts=us3m_pts, end_date=end_date)
                    src_note = "yahoo+sina"
                except Exception as y_exc:
                    if not _resolve_allow_unadjusted_fallback(args):
                        raise RuntimeError(f"Fail-closed: split-adjusted US feed unavailable ({y_exc})") from y_exc
                    mb = _build_us_bars_from_sina(sina_bars=sina_bars, sp_rows=sp_rows, us10y_pts=us10y_pts, us3m_pts=us3m_pts, end_date=end_date)
                    src_note = "sina_fallback"
                mb = [b for b in mb if b["date"] >= sd]
                if len(mb) < min_bars:
                    raise RuntimeError(f"merged bars={len(mb)} < {min_bars}")
                payload = json.loads(xp.read_text(encoding="utf-8"))
                cps = extract_us_pit_checkpoints(CompanyFactsIndex.from_payload(payload), us10y_pts=us10y_pts, start_date=sd, end_date=end_date, splits_by_date=splits)
            else:
                ws_p = raw_cache / "westock_cache" / f"{sym}.json"
                if ws_p.is_file() and ws_p.stat().st_size > 200:
                    ws_t = json.loads(ws_p.read_text(encoding="utf-8"))
                else:
                    ws_t = dict(ws.fetch("financials", sym, years=20).data or {})
                    ws_p.write_text(json.dumps(ws_t, ensure_ascii=False), encoding="utf-8")
                if not (ws_t.get("income") or []):
                    raise RuntimeError("empty westock income")
                tk_p = raw_cache / "tk_none_cache" / f"{sym}.json"
                if tk_p.is_file() and tk_p.stat().st_size > 100:
                    tk_bars = json.loads(tk_p.read_text(encoding="utf-8"))
                else:
                    env = tk.fetch("kline", sym, start="2012-01-01", end=end_date, fq="none")
                    tk_bars = [dict(b) for b in ((env.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")]
                    tk_p.write_text(json.dumps(tk_bars, ensure_ascii=False), encoding="utf-8")
                splits = {}
                y_divs: list[tuple[str, float]] = []
                try:
                    y_raw = _fetch_yahoo_json(yt, raw_cache / "yahoo_cache" / f"{yt}.json", p1_ts, p2_ts)
                    y_rows, splits = val_backtest._parse_yahoo_series(y_raw)
                    y_divs = pit_cn_hk_data.parse_yahoo_dividends(y_raw)
                    mb, _ = pit_cn_hk_data.merge_cn_hk_daily_bars(
                        market=mkt, yahoo_rows=y_rows, splits_by_date=splits, tk_bars=tk_bars,
                        h00300_rows=h00300_rows, cn10y_pts=cn10y_pts, cn3m_pts=cn3m_pts, fx_pts=fx_pts, end_date=end_date,
                    )
                    src_note = "yahoo+tk"
                except Exception as y_exc:
                    if not _resolve_allow_unadjusted_fallback(args):
                        raise RuntimeError(f"Fail-closed: split-adjusted CN/HK feed unavailable ({y_exc})") from y_exc
                    qfq_p = raw_cache / "tk_qfq_cache" / f"{sym}.json"
                    if qfq_p.is_file() and qfq_p.stat().st_size > 100:
                        tk_qfq = json.loads(qfq_p.read_text(encoding="utf-8"))
                    else:
                        eq = tk.fetch("kline", sym, start="2012-01-01", end=end_date, fq="qfq")
                        tk_qfq = [dict(b) for b in ((eq.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")]
                        qfq_p.write_text(json.dumps(tk_qfq, ensure_ascii=False), encoding="utf-8")
                    mb = _build_cn_hk_bars_from_tencent(
                        market=mkt, tk_none_bars=tk_bars, tk_qfq_bars=tk_qfq,
                        h00300_rows=h00300_rows, cn10y_pts=cn10y_pts, cn3m_pts=cn3m_pts, fx_pts=fx_pts, end_date=end_date,
                    )
                    src_note = "tk_fallback"
                mb = [b for b in mb if b["date"] >= sd]
                if len(mb) < min_bars:
                    raise RuntimeError(f"merged bars={len(mb)} < {min_bars}")
                cps = pit_cn_hk_data.extract_cn_hk_checkpoints(
                    market=mkt, westock_tables=ws_t, cn10y_pts=cn10y_pts,
                    yahoo_divs=y_divs, splits_by_date=splits, start_date=sd, end_date=end_date,
                    filings_per_year=fpy, hithink_tables=None,
                )
            if len(cps) < 4:
                raise RuntimeError(f"checkpoints={len(cps)} < 4")
            is_del = mb[-1]["date"] < delist_cutoff
            (bars_dir / f"{sym}.json").write_text(json.dumps(mb, ensure_ascii=False), encoding="utf-8")
            (cps_dir / f"{sym}.json").write_text(json.dumps(cps, ensure_ascii=False), encoding="utf-8")
            ingested_rows.append({
                "symbol": sym,
                "company": comp,
                "market": mkt,
                "group": grp,
                "filings_per_year": fpy,
                "delisted": is_del,
                "delisted_residual_ratio": 0.0 if is_del else 1.0,
                "hard_fraud": bool(grp == "D_fraud_delist" or row.get("hard_fraud", False)),
                "source": src_note,
                "bars": len(mb),
                "cps": len(cps),
                "last_date": mb[-1]["date"],
            })
        except Exception as exc:
            failed.append({"symbol": sym, "error": str(exc)})

    if not ingested_rows:
        return {"ingested": 0, "failed": failed, "generation": reg["current_generation"]}

    next_gen = int(reg["current_generation"]) + 1
    assigned = assign_stratified_ratchet_splits(ingested_rows, next_gen=next_gen, train_ratio=float(args.train_ratio), seed=int(args.seed))
    reg["stocks"].extend(assigned)
    reg["current_generation"] = next_gen
    reg["split_counts"] = dict(Counter(r["split"] for r in reg["stocks"]))
    panel = _compile_master_panel(loop_dir, reg)
    return {
        "ingested": len(assigned),
        "failed": failed,
        "generation": next_gen,
        "added_train": [r["symbol"] for r in assigned if r["split"] == "train"],
        "added_blind": [r["symbol"] for r in assigned if r["split"] == f"blind_gen_{next_gen}"],
        "split_counts": reg["split_counts"],
        "panel_sha256": panel.source_sha256,
    }


# ---------------------------------------------------------------------------
# Subcommand 4: verify-train ($autoresearch Metric/Verify single-command seam)
# ---------------------------------------------------------------------------

def _check_disaster_after(panel: Any, s: int, cps: list[dict[str, Any]], cp_idx: int, entry_bar: int, horizon_bars: int = 756) -> bool:
    b0 = int(panel.bar_offsets[s])
    b1 = int(panel.bar_offsets[s + 1])
    n_b = b1 - b0
    if entry_bar < 0 or entry_bar >= n_b:
        return False
    if bool(panel.delisted[s]) and (n_b - 1 - entry_bar) <= horizon_bars + 252:
        return True
    adj = panel.adj_close[b0:b1]
    end_bar = min(n_b - 1, entry_bar + horizon_bars)
    if end_bar > entry_bar + 20:
        px0 = float(adj[entry_bar])
        if px0 > 0.0:
            win_adj = adj[entry_bar : end_bar + 1]
            if (float(win_adj.min()) / px0) <= 0.40 and (float(win_adj[-1]) / px0) < 0.85:
                return True
    e_fin = cps[cp_idx].get("financials") or {}
    e_ord = int(cps[cp_idx].get("_filed_ord") or 0)
    e_ni = float(e_fin.get("ttm_net_income") or 0.0)
    e_op = float(e_fin.get("ttm_operating_profit") or 0.0)
    e_fcf = e_fin.get("ttm_fcf")
    for k in range(cp_idx + 1, len(cps)):
        c_next = cps[k]
        d_days = int(c_next.get("_filed_ord") or 0) - e_ord
        if d_days <= 0:
            continue
        if d_days > 1095:
            break
        nf = c_next.get("financials") or {}
        n_ni = float(nf.get("ttm_net_income") or 0.0)
        n_op = float(nf.get("ttm_operating_profit") or 0.0)
        n_fcf = nf.get("ttm_fcf")
        if e_ni > 0.0 and n_ni <= 0.0 and (n_op <= 0.0 or (n_fcf is not None and float(n_fcf) <= 0.0)):
            return True
        if e_fcf is not None and float(e_fcf) > 0.0 and n_fcf is not None and float(n_fcf) <= 0.0 and e_ni > 0.0 and n_ni < 0.45 * e_ni:
            return True
        if e_op > 0.0 and n_op > 0.0 and n_op < 0.45 * e_op and n_fcf is not None and float(e_fcf or 0.0) > 0.0 and float(n_fcf) < 0.45 * float(e_fcf):
            return True
    return False


def evaluate_panel_splits(
    panel: Any,
    v2_mod: Any,
    allow_splits: set[str],
    hard_fraud_syms: set[str],
) -> dict[str, Any]:
    stats: dict[str, dict[str, int]] = {
        g: {"stocks": 0, "grn_stk": 0, "buy_stk": 0, "cps": 0, "grn_cps": 0, "buy_cps": 0, "dis_buy": 0, "mat_buy": 0}
        for g in (*ALL_GROUPS, "ALL_NEG", "A_quality_8y")
    }
    hard_fraud_buy_cps = 0
    all_dis_num = all_dis_den = 0
    leak_details: list[dict[str, Any]] = []
    flag_counts: Counter = Counter()
    evaluated_splits: set[str] = set()

    for s in range(panel.n_stocks):
        sp_tag = panel.splits[s]
        if sp_tag not in allow_splits:
            continue
        evaluated_splits.add(sp_tag)
        sym = panel.symbols[s]
        grp = panel.groups[s]
        is_neg = grp in NEG_GROUPS
        is_hf = (grp == "D_fraud_delist") or (sym in hard_fraud_syms)

        b0 = int(panel.bar_offsets[s])
        b1 = int(panel.bar_offsets[s + 1])
        d_arr = panel.date_i32[b0:b1]
        px_arr = panel.unadj_close[b0:b1]
        sp_pref = panel.cum_split[b0:b1]
        rf_arr = panel.rf_10y[b0:b1]
        cps = panel.checkpoints[s]
        dec_bars = [int(np.searchsorted(d_arr, int(cp["_filed_i32"]), side="right")) for cp in cps]

        s_grn = s_buy = s_grn8 = s_cps8 = s_buy8 = s_dis = 0
        s_flags: Counter = Counter()
        for k, cp in enumerate(cps):
            loc = dec_bars[k]
            if loc >= len(d_arr):
                continue
            next_loc = dec_bars[k + 1] if (k + 1 < len(cps) and dec_bars[k + 1] < len(d_arr)) else len(d_arr)
            next_loc = max(loc + 1, next_loc)
            denom = float(sp_pref[loc - 1]) if loc > 0 else 1.0
            sp_mult = (float(sp_pref[loc]) / denom) if denom > 0 else 1.0
            cp_ev = cp
            if abs(sp_mult - 1.0) > 1e-6:
                fin = dict(cp.get("financials") or {})
                sh = float(fin.get("total_shares") or 0.0)
                if sh > 0:
                    fin["total_shares"] = sh * sp_mult
                cp_ev = dict(cp)
                cp_ev["financials"] = fin
            ev = v2_mod.evaluate_v2_checkpoint(cp_ev, rf_10y=float(rf_arr[loc]), mode="dcf")
            for rf_t in ev.get("red_flags") or ():
                flag_counts[rf_t] += 1
                s_flags[rf_t] += 1
            q_ok = bool(ev.get("qualified", False)) and str(ev.get("moat_status") or "").upper() == "INTACT"
            fp = ev.get("fair_buy_line")
            buy_ok = False
            buy_bar = loc
            if q_ok and isinstance(fp, (int, float)) and math.isfinite(fp) and fp > 0.0:
                if float(px_arr[loc]) <= float(fp):
                    buy_ok = True
                    buy_bar = loc
                else:
                    for t_loc in range(loc, next_loc):
                        sp_w = float(sp_pref[t_loc]) / max(float(sp_pref[loc]), 1e-12)
                        if float(px_arr[t_loc]) <= float(fp) / max(sp_w, 1e-12):
                            buy_ok = True
                            buy_bar = t_loc
                            break
            gkeys = [grp] + (["ALL_NEG"] if is_neg else [])
            for gk in gkeys:
                stats[gk]["cps"] += 1
                if q_ok:
                    stats[gk]["grn_cps"] += 1
                if buy_ok:
                    stats[gk]["buy_cps"] += 1
            if grp == "A_quality" and len(cp.get("fy_history") or []) >= 8:
                s_cps8 += 1
                stats["A_quality_8y"]["cps"] += 1
                if q_ok:
                    s_grn8 += 1
                    stats["A_quality_8y"]["grn_cps"] += 1
                if buy_ok:
                    s_buy8 += 1
                    stats["A_quality_8y"]["buy_cps"] += 1
            if q_ok:
                s_grn += 1
            if buy_ok:
                s_buy += 1
                if is_hf:
                    hard_fraud_buy_cps += 1
                if bool(panel.delisted[s]) or ((len(d_arr) - 1 - buy_bar) >= 630):
                    is_dis = _check_disaster_after(panel, s, cps, k, buy_bar)
                    all_dis_den += 1
                    if is_dis:
                        all_dis_num += 1
                        s_dis += 1
                    for gk in gkeys:
                        stats[gk]["mat_buy"] += 1
                        if is_dis:
                            stats[gk]["dis_buy"] += 1
        for gk in ([grp] + (["ALL_NEG"] if is_neg else [])):
            stats[gk]["stocks"] += 1
            if s_grn > 0:
                stats[gk]["grn_stk"] += 1
            if s_buy > 0:
                stats[gk]["buy_stk"] += 1
        if grp == "A_quality" and s_cps8 > 0:
            stats["A_quality_8y"]["stocks"] += 1
            if s_grn8 > 0:
                stats["A_quality_8y"]["grn_stk"] += 1
            if s_buy8 > 0:
                stats["A_quality_8y"]["buy_stk"] += 1
        if is_neg and s_buy > 0:
            leak_details.append({"symbol": sym, "group": grp, "market": panel.markets[s], "split": sp_tag, "buy_cps": s_buy, "disaster_buy": s_dis, "top_flags": s_flags.most_common(2)})

    leak_details.sort(key=lambda x: (-x["buy_cps"], x["group"], x["symbol"]))
    neg_st = stats["ALL_NEG"]
    a8_st = stats["A_quality_8y"]
    neg_buy_rate = neg_st["buy_cps"] / max(1, neg_st["cps"])
    dis_rate = all_dis_num / max(1, all_dis_den)
    a8_green_rate = a8_st["grn_cps"] / max(1, a8_st["cps"])
    a8_stk_ratio = a8_st["grn_stk"] / max(1, a8_st["stocks"])
    # Portfolio-level market-matched PME evaluation (links Gate 0 exclusion quality directly to portfolio return)
    portfolio_eval: dict[str, Any] = {}
    sel_idxs = [s for s in range(panel.n_stocks) if panel.splits[s] in allow_splits]
    if sel_idxs and all(int(panel.bar_offsets[s + 1]) > int(panel.bar_offsets[s]) for s in sel_idxs):
        try:
            psig = pb.build_portfolio_signals(panel, lambda cp, rf: v2_mod.evaluate_v2_checkpoint(cp, rf_10y=rf, mode="dcf"))
            al_mm = pb.align_portfolio_panel(panel, psig, stock_indices=sel_idxs, ignore_fx=True, bench_mode="market_matched", cash_market="market_matched")
            coh_tb = pb.run_portfolio_cohorts(al_mm, pb.CONC6_MOAT_NOSWAP_CONFIG, stratum_size=126, seeds=(42, 99), min_horizon_trading_days=504)
            coh_t2 = pb.run_portfolio_cohorts(al_mm, pb.TIER2_PARKED_NOSWAP_CONFIG, stratum_size=126, seeds=(42, 99), min_horizon_trading_days=504)
            portfolio_eval = {
                "pure_tbill": {k: coh_tb[k] for k in ("median_pme", "p20_pme", "median_cagr", "median_bench_cagr", "p10_mdd", "mean_cash_weight")},
                "tier2_parked": {k: coh_t2[k] for k in ("median_pme", "p20_pme", "median_cagr", "median_bench_cagr", "p10_mdd", "mean_cash_weight", "mean_tier2_weight")},
            }
        except Exception as exc:
            portfolio_eval = {"error": str(exc)}

    return {
        "evaluated_splits": sorted(evaluated_splits),
        "stats": stats,
        "hard_fraud_buy_cps": hard_fraud_buy_cps,
        "d_fraud_buy_cps": stats["D_fraud_delist"]["buy_cps"],
        "neg_buy_rate": round(neg_buy_rate, 6),
        "all_buy_disaster_num": all_dis_num,
        "all_buy_disaster_den": all_dis_den,
        "all_buy_disaster_rate": round(dis_rate, 6),
        "obj_disaster_num": all_dis_num,
        "obj_disaster_den": all_dis_den,
        "obj_disaster_rate": round(dis_rate, 6),
        "a8_green_rate": round(a8_green_rate, 6),
        "a8_green_stocks": a8_st["grn_stk"],
        "a8_total_stocks": a8_st["stocks"],
        "a8_green_stocks_ratio": round(a8_stk_ratio, 6),
        "red_flag_counts": dict(flag_counts.most_common()),
        "leak_details": leak_details,
        "portfolio_eval": portfolio_eval,
    }


def compute_autoresearch_score(res: dict[str, Any], *, branch_count: int) -> float:
    return round(
        100.0
        - 450.0 * float(res["neg_buy_rate"])
        - 180.0 * float(res["all_buy_disaster_rate"])
        + 8.0 * min(float(res["a8_green_rate"]), 0.55)
        - 0.02 * max(0, int(branch_count) - 246),
        4,
    )


def _run_pytest_gate(test_paths: Sequence[Path]) -> tuple[bool, str]:
    cmd = [sys.executable, "-m", "pytest", "-q", *[str(p) for p in test_paths]]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    tail = (proc.stdout + "\n" + proc.stderr).strip().splitlines()[-1] if (proc.stdout or proc.stderr) else ""
    return proc.returncode == 0, tail


def cmd_verify_train(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    work_root = resolve_work_root(args.work_root or None)
    loop_dir = _loop_root(work_root, args.loop_dir or None)
    reg = _load_registry(loop_dir)
    cand_path = Path(args.candidate or DEFAULT_V2_PATH).resolve()
    cand_sha = _sha256_file(cand_path)

    ast_res = audit_candidate_ast(cand_path, max_branches=int(args.max_ast_branches))
    failures: list[str] = list(ast_res["issues"])

    pytest_ok, pytest_msg = True, "skipped"
    if not args.skip_pytest:
        pytest_ok, pytest_msg = _run_pytest_gate([
            SKILL_DIR / "tests" / "test_v2_fcf_valuation.py",
            SKILL_DIR / "tests" / "test_pit_cn_hk_data.py",
        ])
        if not pytest_ok:
            failures.append(f"PYTEST_REGRESSION_FAILED:{pytest_msg}")

    panel = pb.load_panel_npz(loop_dir / "panel_master.npz")
    hard_fraud_syms = {r["symbol"] for r in reg["stocks"] if r.get("hard_fraud")}
    res: dict[str, Any] = {}
    score = -999.0

    if not ast_res["bad_tokens"]:
        v2_mod = _load_v2_module(cand_path)
        res = evaluate_panel_splits(panel, v2_mod, {"train"}, hard_fraud_syms)
        assert all(sp == "train" for sp in res["evaluated_splits"]), f"Blind leak in verify-train: {res['evaluated_splits']}"
        if res["hard_fraud_buy_cps"] > 0:
            failures.append(f"HARD_FRAUD_BUY_LEAK:{res['hard_fraud_buy_cps']}")
        if res["a8_green_rate"] < float(args.min_a8_green_rate):
            failures.append(f"A8_GREEN_RATE_LOW:{res['a8_green_rate']:.4f}<{args.min_a8_green_rate}")
        if res["a8_green_stocks_ratio"] < float(args.min_a8_green_stocks_ratio):
            failures.append(f"A8_GREEN_STOCKS_LOW:{res['a8_green_stocks_ratio']:.4f}<{args.min_a8_green_stocks_ratio}")
        if not failures:
            score = compute_autoresearch_score(res, branch_count=ast_res["branch_count"])

    passed = len(failures) == 0
    out = {
        "ts": _now_iso(),
        "candidate": str(cand_path),
        "source_sha256": cand_sha,
        "generation": int(reg["current_generation"]),
        "ast": ast_res,
        "pytest": {"ok": pytest_ok, "summary": pytest_msg},
        "hard_guards_pass": passed,
        "failures": failures,
        "score": score,
        "train_eval": res,
    }
    ledger = TrialLedger(loop_dir / "trial_ledger.jsonl")
    ledger.append(
        label=args.label or f"verify_train_g{reg['current_generation']}",
        splits=("train",),
        unlock_holdout=False,
        params={"max_ast_branches": int(args.max_ast_branches), "candidate": str(cand_path)},
        summary={"score": score, "passed": passed, "failures": failures, "neg_buy_rate": res.get("neg_buy_rate"), "dis_rate": res.get("all_buy_disaster_rate"), "a8_rate": res.get("a8_green_rate")},
        source_sha256=cand_sha,
    )
    out_json = Path(args.out_json) if args.out_json else (loop_dir / "experiments" / "latest_train_eval.json")
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"HARD_GUARDS: {'PASS' if passed else 'FAIL'} ({', '.join(failures) if failures else 'ok'})")
    print(f"AST_BRANCHES: {ast_res['branch_count']}/{ast_res['max_branches']}")
    print(f"AUTORESEARCH_SCORE: {score:.4f}")
    return out, (0 if passed else 1)


# ---------------------------------------------------------------------------
# Subcommand 5: gate-verdict (one-shot generational blind ratchet + STE report)
# ---------------------------------------------------------------------------

def _render_ste_verdict_md(verdict: dict[str, Any]) -> str:
    bt, ct = verdict["train_base"], verdict["train_cand"]
    bl, cl = verdict["blind_latest_base"], verdict["blind_latest_cand"]
    ba, ca = verdict["blind_all_base"], verdict["blind_all_cand"]
    dec_cn = "保留候选" if verdict["decision"] == "KEEP" else "退回基线"
    def _pme_s(res: dict[str, Any], key: str) -> str:
        val = (((res.get("portfolio_eval") or {}).get(key)) or {}).get("median_pme")
        return f"{val:.3f}" if isinstance(val, (int, float)) else "NA"

    lines = [
        "---",
        f"title: 排雷盲测裁决：{verdict['label']}（{dec_cn}）",
        f"date: {date.today().isoformat()}",
        "tags: [排雷迭代, 盲测裁决, autoresearch]",
        "---",
        "",
        f"# 排雷盲测裁决：{verdict['label']}（{dec_cn}）",
        "",
        "## 一、核心结论",
        "",
        f"本次候选规则裁决为{dec_cn}。",
        f"当前激活代际为第 {verdict['generation']} 代，新盲测集仅开封一次。",
        f"未过规则原因：{'无' if not verdict['reasons'] else '；'.join(verdict['reasons'])}。",
        "",
        "本文缩写：自由现金流（FCF）、投入资本回报率（ROIC）、滚动十二个月（TTM）、公开市场等价倍数（PME）。",
        "",
        "## 二、分池对比",
        "",
        "| 样本池 | 基线硬伤漏期 | 候选硬伤漏期 | 基线非优质买区率 | 候选非优质买区率 | 基线灾难买点 | 候选灾难买点 | 基线停泊PME | 候选停泊PME |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        f"| 训练池 | {bt['hard_fraud_buy_cps']} | {ct['hard_fraud_buy_cps']} | {100*bt['neg_buy_rate']:.2f}% | {100*ct['neg_buy_rate']:.2f}% | {bt['all_buy_disaster_num']}/{bt['all_buy_disaster_den']} | {ct['all_buy_disaster_num']}/{ct['all_buy_disaster_den']} | {_pme_s(bt, 'tier2_parked')} | {_pme_s(ct, 'tier2_parked')} |",
        f"| 最新盲测池 | {bl['d_fraud_buy_cps']} | {cl['d_fraud_buy_cps']} | {100*bl['neg_buy_rate']:.2f}% | {100*cl['neg_buy_rate']:.2f}% | {bl['all_buy_disaster_num']}/{bl['all_buy_disaster_den']} | {cl['all_buy_disaster_num']}/{cl['all_buy_disaster_den']} | {_pme_s(bl, 'tier2_parked')} | {_pme_s(cl, 'tier2_parked')} |",
        f"| 全量盲测池 | {ba['d_fraud_buy_cps']} | {ca['d_fraud_buy_cps']} | {100*ba['neg_buy_rate']:.2f}% | {100*ca['neg_buy_rate']:.2f}% | {ba['all_buy_disaster_num']}/{ba['all_buy_disaster_den']} | {ca['all_buy_disaster_num']}/{ca['all_buy_disaster_den']} | {_pme_s(ba, 'tier2_parked')} | {_pme_s(ca, 'tier2_parked')} |",
        "",
        "## 三、后续动作",
        "",
        "若需继续优化规则，先补抓下一代全新目标股并切分新盲测池。",
        "严禁在同一代已开封盲测池上反复调参。",
        "",
        "## 四、校验索引",
        "",
        "| 项目 | 值 |",
        "| --- | --- |",
        f"| 候选校验值 | `{verdict['cand_sha256'][:16]}` |",
        f"| 基线校验值 | `{verdict['base_sha256'][:16]}` |",
        f"| 候选训练分 | `{verdict['cand_train_score']:.4f}` |",
        f"| 基线训练分 | `{verdict['base_train_score']:.4f}` |",
        "",
    ]
    return "\n".join(lines)


def _deliver_inbox_report(md_text: str, title: str, source_key: str) -> dict[str, Any]:
    payload = {"title": title, "content": md_text, "source_type": "report", "source_key": source_key, "tags": ["排雷迭代", "盲测裁决"]}
    req = urllib.request.Request(
        f"{resolve_ai_desk_url()}/api/docs",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def cmd_gate_verdict(args: argparse.Namespace) -> dict[str, Any]:
    work_root = resolve_work_root(args.work_root or None)
    loop_dir = _loop_root(work_root, args.loop_dir or None)
    reg = _load_registry(loop_dir)
    base_path = Path(args.baseline).resolve()
    cand_path = Path(args.candidate or DEFAULT_V2_PATH).resolve()
    base_sha = _sha256_file(base_path)
    cand_sha = _sha256_file(cand_path)

    all_blind_splits = sorted({r["split"] for r in reg["stocks"] if str(r["split"]).startswith("blind_gen_")})
    if not all_blind_splits:
        raise ValueError("No blind_gen_* splits found in pool_registry.json")
    cur_gen = int(reg["current_generation"])
    latest_blind = f"blind_gen_{cur_gen}" if f"blind_gen_{cur_gen}" in all_blind_splits else all_blind_splits[-1]
    target_splits = all_blind_splits if args.gen == "all" else ([latest_blind] if args.gen == "latest" else [f"blind_gen_{int(args.gen)}"])
    primary_blind = target_splits[-1]

    ledger = TrialLedger(loop_dir / "trial_ledger.jsonl")
    # Enforce single-unseal budget ratchet on primary_blind BEFORE evaluating candidate!
    ledger.enforce_holdout_budget(
        primary_blind,
        max_unseals=int(args.max_unseals_per_gen),
        source_sha256=cand_sha,
        allow_override=bool(args.allow_recheck_burned_holdout),
    )

    ast_base = audit_candidate_ast(base_path, max_branches=int(args.max_ast_branches))
    ast_cand = audit_candidate_ast(cand_path, max_branches=int(args.max_ast_branches))
    pytest_ok, pytest_msg = (True, "skipped") if args.skip_pytest else _run_pytest_gate([SKILL_DIR / "tests"])

    panel = pb.load_panel_npz(loop_dir / "panel_master.npz")
    hard_fraud_syms = {r["symbol"] for r in reg["stocks"] if r.get("hard_fraud")}
    base_mod = _load_v2_module(base_path)
    cand_mod = _load_v2_module(cand_path)

    tr_b = evaluate_panel_splits(panel, base_mod, {"train"}, hard_fraud_syms)
    tr_c = evaluate_panel_splits(panel, cand_mod, {"train"}, hard_fraud_syms)
    bl_b = evaluate_panel_splits(panel, base_mod, {primary_blind}, hard_fraud_syms)
    bl_c = evaluate_panel_splits(panel, cand_mod, {primary_blind}, hard_fraud_syms)
    ba_b = evaluate_panel_splits(panel, base_mod, set(all_blind_splits), hard_fraud_syms)
    ba_c = evaluate_panel_splits(panel, cand_mod, set(all_blind_splits), hard_fraud_syms)

    s_b = compute_autoresearch_score(tr_b, branch_count=ast_base["branch_count"])
    s_c = compute_autoresearch_score(tr_c, branch_count=ast_cand["branch_count"])

    reasons: list[str] = []
    if not ast_cand["ok"]:
        reasons.append("AST护栏未过")
    if not pytest_ok:
        reasons.append("回归单测未过")
    if tr_c["hard_fraud_buy_cps"] > 0:
        reasons.append("训练硬伤雷股漏网")
    if getattr(args, "allow_neutral_train", False):
        if (
            tr_c["neg_buy_rate"] > tr_b["neg_buy_rate"]
            or tr_c["all_buy_disaster_num"] > tr_b["all_buy_disaster_num"]
            or tr_c["a8_green_rate"] < tr_b["a8_green_rate"]
        ):
            reasons.append("训练排雷指标回退")
    elif s_c <= s_b:
        reasons.append("训练评分未提升")
    if bl_c["d_fraud_buy_cps"] > 0 or ba_c["d_fraud_buy_cps"] > ba_b["d_fraud_buy_cps"]:
        reasons.append("盲测欺诈违约漏网")
    if ba_c["neg_buy_rate"] > ba_b["neg_buy_rate"] + 0.002:
        reasons.append("盲测非优质买区率回退")
    if ba_c["all_buy_disaster_num"] > ba_b["all_buy_disaster_num"]:
        reasons.append("盲测客观灾难买点增加")
    ba_pme_b = (((ba_b.get("portfolio_eval") or {}).get("tier2_parked")) or {}).get("median_pme")
    ba_pme_c = (((ba_c.get("portfolio_eval") or {}).get("tier2_parked")) or {}).get("median_pme")
    if isinstance(ba_pme_b, (int, float)) and isinstance(ba_pme_c, (int, float)) and (ba_pme_c + 0.03 < ba_pme_b):
        reasons.append("盲测组合PME回退")

    decision = "KEEP" if not reasons else "DISCARD"
    label = args.label or f"gate_gen_{cur_gen}_{cand_sha[:8]}"
    ledger.append(
        label=label,
        splits=tuple(sorted(set(target_splits) | set(all_blind_splits))),
        unlock_holdout=True,
        params={"baseline": str(base_path), "candidate": str(cand_path), "primary_blind": primary_blind},
        summary={"decision": decision, "base_train_score": s_b, "cand_train_score": s_c, "blind_neg_rate": ba_c["neg_buy_rate"], "reasons": reasons},
        source_sha256=cand_sha,
    )

    exp_dir = loop_dir / "experiments"
    exp_dir.mkdir(parents=True, exist_ok=True)
    verdict = {
        "ts": _now_iso(),
        "label": label,
        "generation": cur_gen,
        "primary_blind": primary_blind,
        "decision": decision,
        "reasons": reasons,
        "base_sha256": base_sha,
        "cand_sha256": cand_sha,
        "base_train_score": s_b,
        "cand_train_score": s_c,
        "pytest": {"ok": pytest_ok, "summary": pytest_msg},
        "train_base": tr_b,
        "train_cand": tr_c,
        "blind_latest_base": bl_b,
        "blind_latest_cand": bl_c,
        "blind_all_base": ba_b,
        "blind_all_cand": ba_c,
    }
    tsv_path = exp_dir / "results.tsv"
    if not tsv_path.is_file():
        tsv_path.write_text("ts\tlabel\tgen\tdecision\tbase_tr\tcand_tr\tblind_all_d_fraud\tblind_all_neg_pct\tblind_all_dis\treasons\n", encoding="utf-8")
    with tsv_path.open("a", encoding="utf-8") as fh:
        fh.write(f"{verdict['ts']}\t{label}\t{cur_gen}\t{decision}\t{s_b:.4f}\t{s_c:.4f}\t{ba_c['d_fraud_buy_cps']}\t{100*ba_c['neg_buy_rate']:.2f}\t{ba_c['all_buy_disaster_num']}/{ba_c['all_buy_disaster_den']}\t{','.join(reasons) or 'ok'}\n")

    handoff = {"label": label, "generation": cur_gen, "decision": decision, "cand_sha256": cand_sha, "cand_train_score": s_c, "next_action": "propose-batch_next_gen" if decision == "KEEP" else "refine_on_train_with_fresh_gen"}
    (exp_dir / "handoff.json").write_text(json.dumps(handoff, ensure_ascii=False, indent=2), encoding="utf-8")

    md = _render_ste_verdict_md(verdict)
    md_path = exp_dir / f"verdict_{label}.md"
    md_path.write_text(md, encoding="utf-8")
    if str(SHARED_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SHARED_SCRIPTS))
    try:
        import report_lint
        verdict["ste_lint"] = report_lint.scan_ste_violations(md)
    except Exception as exc:
        verdict["ste_lint"] = {"error": str(exc)}
    if args.deliver_inbox:
        try:
            verdict["inbox"] = _deliver_inbox_report(md, f"排雷盲测裁决：{label}", f"exclusion-loop://verdict/{label}")
        except Exception as exc:
            verdict["inbox"] = {"ok": False, "error": str(exc)}
    (exp_dir / f"verdict_{label}.json").write_text(json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8")
    return verdict


# ---------------------------------------------------------------------------
# Subcommand 6: prepare-round (expand optional -> train brief + $autoresearch)
# ---------------------------------------------------------------------------

def cmd_prepare_round(args: argparse.Namespace) -> dict[str, Any]:
    work_root = resolve_work_root(args.work_root or None)
    loop_dir = _loop_root(work_root, args.loop_dir or None)
    ingest_res: Optional[dict[str, Any]] = None

    if int(args.auto_propose_size) > 0:
        prop_args = argparse.Namespace(
            work_root=args.work_root,
            loop_dir=args.loop_dir,
            seed_bank=args.seed_bank,
            ah_map=args.ah_map,
            size=int(args.auto_propose_size),
            focus=args.focus,
            out="",
        )
        prop_res = cmd_propose_batch(prop_args)
        if prop_res["count"] > 0:
            ing_args = argparse.Namespace(
                work_root=args.work_root,
                loop_dir=args.loop_dir,
                batch_json=prop_res["out_path"],
                specs="",
                ah_map=args.ah_map,
                train_ratio=float(args.train_ratio),
                end_date=args.end_date,
                seed=int(args.seed),
                skip_existing=True,
                allow_unadjusted_fallback=bool(getattr(args, "allow_unadjusted_fallback", False)),
            )
            ingest_res = cmd_ingest(ing_args)

    v_args = argparse.Namespace(
        work_root=args.work_root,
        loop_dir=args.loop_dir,
        candidate=args.candidate,
        max_ast_branches=int(args.max_ast_branches),
        min_a8_green_rate=float(args.min_a8_green_rate),
        min_a8_green_stocks_ratio=float(args.min_a8_green_stocks_ratio),
        skip_pytest=bool(args.skip_pytest),
        out_json="",
        label=f"round_gen_baseline",
    )
    v_res, v_rc = cmd_verify_train(v_args)
    gen = v_res["generation"]
    te = v_res.get("train_eval") or {}
    leaks = te.get("leak_details") or []
    brief_lines = [
        f"# 排雷训练轮次简报 · Gen-{gen}（仅 Train 池，盲测已物理封存）",
        "",
        f"- **训练分**：`{v_res['score']:.4f}`｜**硬护栏**：`{'PASS' if v_res['hard_guards_pass'] else 'FAIL'}`｜**AST 分支**：`{v_res['ast']['branch_count']}/{v_res['ast']['max_branches']}`",
        f"- **训练指标**：硬伤雷股买区 `{te.get('hard_fraud_buy_cps', 'NA')}`｜非优质买区率 `{100*te.get('neg_buy_rate', 0):.2f}%`｜灾难买点 `{te.get('all_buy_disaster_num', 0)}/{te.get('all_buy_disaster_den', 0)}`｜满八年优质绿灯 `{te.get('a8_green_stocks', 0)}/{te.get('a8_total_stocks', 0)}`（`{100*te.get('a8_green_rate', 0):.1f}%`）",
        "",
        "## Train 池当前漏网负样本（Top 15）",
    ]
    for lk in leaks[:15]:
        brief_lines.append(f"- `{lk['symbol']}`（{lk['market']} / {lk['group']}）：买区 `{lk['buy_cps']}` 期，灾难 `{lk['disaster_buy']}` 期，高频红灯 `{lk['top_flags']}`")
    if ingest_res:
        brief_lines.extend([
            "",
            "## 本轮自动扩容入池结果",
            f"- 新入池 `{ingest_res['ingested']}` 只（`train`: `+{len(ingest_res.get('added_train', []))}`，`blind_gen_{gen}`: `+{len(ingest_res.get('added_blind', []))}`，严格封存未开封）",
            f"- 失败项：`{ingest_res.get('failed', [])}`",
        ])
    brief_lines.extend([
        "",
        "## 可直接粘贴启动的 `$autoresearch` 指令",
        "```text",
        "/autoresearch",
        f"Goal: 仅改白盒会计规则降低 Gen-{gen} 训练池非优质股买区漏网率与三年灾难率，保持零硬编码与满八年优质股召回。",
        f"Scope: {DEFAULT_V2_PATH}",
        "Metric: AUTORESEARCH_SCORE (higher is better)",
        f"Verify: python3 {Path(__file__).resolve()} verify-train --candidate {DEFAULT_V2_PATH} --work-root {resolve_work_root(args.work_root or None)}",
        f"Guard: pytest -q {SKILL_DIR / 'tests'}",
        "Iterations: 10",
        "```",
        "",
        "内环收敛后执行一次性盲测裁决（每代仅允许一次不同候选开封）：",
        "```bash",
        f"python3 {Path(__file__).resolve()} gate-verdict --baseline <baseline.py> --candidate {DEFAULT_V2_PATH} --gen latest --deliver-inbox",
        "```",
        "",
    ])
    brief_p = loop_dir / "experiments" / f"round_gen_{gen}_brief.md"
    brief_p.parent.mkdir(parents=True, exist_ok=True)
    brief_p.write_text("\n".join(brief_lines), encoding="utf-8")
    return {"generation": gen, "verify_rc": v_rc, "score": v_res["score"], "hard_guards_pass": v_res["hard_guards_pass"], "ingest": ingest_res, "brief_path": str(brief_p)}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Automated exclusion & autoresearch closed-loop CLI.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_bs = sub.add_parser("bootstrap")
    p_bs.add_argument("--work-root", default="")
    p_bs.add_argument("--loop-dir", default="")
    p_bs.add_argument("--portfolio-npz", default="")
    p_bs.add_argument("--neg-npz", default="")
    p_bs.add_argument("--seed-bank", default="")

    p_pr = sub.add_parser("propose-batch")
    p_pr.add_argument("--work-root", default="")
    p_pr.add_argument("--loop-dir", default="")
    p_pr.add_argument("--seed-bank", default="")
    p_pr.add_argument("--ah-map", default="")
    p_pr.add_argument("--size", type=int, default=12)
    p_pr.add_argument("--focus", choices=("balanced", "negative_only", "weak_cells"), default="weak_cells")
    p_pr.add_argument("--out", default="")

    p_in = sub.add_parser("ingest")
    p_in.add_argument("--work-root", default="")
    p_in.add_argument("--loop-dir", default="")
    p_in.add_argument("--batch-json", default="")
    p_in.add_argument("--specs", default="")
    p_in.add_argument("--ah-map", default="")
    p_in.add_argument("--train-ratio", type=float, default=0.5)
    p_in.add_argument("--end-date", default="2025-12-31")
    p_in.add_argument("--seed", type=int, default=20261226)
    p_in.add_argument("--skip-existing", action="store_true")
    p_in.add_argument("--allow-unadjusted-fallback", action="store_true")

    p_ru = sub.add_parser("refresh-us-xbrl")
    p_ru.add_argument("--work-root", default="")
    p_ru.add_argument("--loop-dir", default="")
    p_ru.add_argument("--end-date", default="2025-12-31")
    p_ru.add_argument("--portfolio-npz", default="")

    p_vt = sub.add_parser("verify-train")
    p_vt.add_argument("--work-root", default="")
    p_vt.add_argument("--loop-dir", default="")
    p_vt.add_argument("--candidate", default="")
    p_vt.add_argument("--max-ast-branches", type=int, default=280)
    p_vt.add_argument("--min-a8-green-rate", type=float, default=0.38)
    p_vt.add_argument("--min-a8-green-stocks-ratio", type=float, default=0.60)
    p_vt.add_argument("--skip-pytest", action="store_true")
    p_vt.add_argument("--out-json", default="")
    p_vt.add_argument("--label", default="")

    p_gv = sub.add_parser("gate-verdict")
    p_gv.add_argument("--work-root", default="")
    p_gv.add_argument("--loop-dir", default="")
    p_gv.add_argument("--baseline", required=True)
    p_gv.add_argument("--candidate", default="")
    p_gv.add_argument("--gen", default="latest")
    p_gv.add_argument("--label", default="")
    p_gv.add_argument("--max-ast-branches", type=int, default=280)
    p_gv.add_argument("--max-unseals-per-gen", type=int, default=1)
    p_gv.add_argument("--allow-recheck-burned-holdout", action="store_true")
    p_gv.add_argument("--allow-neutral-train", action="store_true")
    p_gv.add_argument("--skip-pytest", action="store_true")
    p_gv.add_argument("--deliver-inbox", action="store_true")

    p_rd = sub.add_parser("prepare-round")
    p_rd.add_argument("--work-root", default="")
    p_rd.add_argument("--loop-dir", default="")
    p_rd.add_argument("--seed-bank", default="")
    p_rd.add_argument("--ah-map", default="")
    p_rd.add_argument("--auto-propose-size", type=int, default=0)
    p_rd.add_argument("--focus", choices=("balanced", "negative_only", "weak_cells"), default="weak_cells")
    p_rd.add_argument("--train-ratio", type=float, default=0.5)
    p_rd.add_argument("--end-date", default="2025-12-31")
    p_rd.add_argument("--seed", type=int, default=20261226)
    p_rd.add_argument("--candidate", default="")
    p_rd.add_argument("--max-ast-branches", type=int, default=280)
    p_rd.add_argument("--min-a8-green-rate", type=float, default=0.38)
    p_rd.add_argument("--min-a8-green-stocks-ratio", type=float, default=0.60)
    p_rd.add_argument("--skip-pytest", action="store_true")
    p_rd.add_argument("--allow-unadjusted-fallback", action="store_true")

    args = ap.parse_args(argv)
    if args.cmd == "bootstrap":
        print(json.dumps(cmd_bootstrap(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "propose-batch":
        print(json.dumps(cmd_propose_batch(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "ingest":
        print(json.dumps(cmd_ingest(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "refresh-us-xbrl":
        print(json.dumps(cmd_refresh_us_xbrl(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "verify-train":
        _out, rc = cmd_verify_train(args)
        return rc
    if args.cmd == "gate-verdict":
        print(json.dumps(cmd_gate_verdict(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "prepare-round":
        print(json.dumps(cmd_prepare_round(args), ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
