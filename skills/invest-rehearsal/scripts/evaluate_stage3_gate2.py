#!/usr/bin/env python3
"""Stage-3 Gate 2 audit, blinded verdict join, confusion matrix, and two-layer funnel backtest evaluator.

Strictly zero hardcoded tickers/company names. Reads verdicts JSON, sealed answer key JSON,
and subagent transcript JSONL files to enforce zero tool-calls and zero identity leakage.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
REPO_SKILLS = SKILL_DIR.parent


def _resolve_repo_checkout_root(start: Path) -> Path:
    cur = start.resolve()
    for p in (cur, *cur.parents):
        git_marker = p / ".git"
        if git_marker.is_dir():
            return p
        if git_marker.is_file():
            try:
                txt = git_marker.read_text(encoding="utf-8", errors="ignore")
                if txt.startswith("gitdir:"):
                    gd = Path(txt.split(":", 1)[1].strip())
                    if not gd.is_absolute():
                        gd = (p / gd).resolve()
                    if len(gd.parents) >= 3:
                        return gd.parents[2]
            except OSError:
                pass
            return p
    return cur


_ENV_PIT = os.environ.get("PIT_BACKTEST_SRC", "").strip()
PIT_CANDIDATES = (
    *(([Path(_ENV_PIT).expanduser().resolve()] if _ENV_PIT else [])),
    _resolve_repo_checkout_root(REPO_SKILLS).parent / "wiki-desk" / "packages" / "pit-backtest" / "src",
    Path.home() / "workspace" / "wiki-desk" / "packages" / "pit-backtest" / "src",
    REPO_SKILLS.parent.parent / "wiki-desk" / "packages" / "pit-backtest" / "src",
)
PIT_SRC = next((p for p in PIT_CANDIDATES if p.is_dir()), PIT_CANDIDATES[0])
for _p in (str(PIT_SRC), str(REPO_SKILLS / "valuation" / "scripts"), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

VALID_VERDICTS = ("PASS_HIGH_CONVICTION", "PASS_STANDARD", "REJECT_QUALITATIVE")
NEG_GROUPS = {"B_cyclical", "C_value_trap", "D_fraud_delist"}


def parse_verdict_json(text: str) -> list[dict[str, Any]]:
    """Parse and strictly validate a JSON array of blind qualitative verdicts."""
    raw = str(text or "").strip()
    m = re.search(r"```(?:json)?\s*(\[[\s\S]*?\])\s*```", raw, flags=re.IGNORECASE)
    if m:
        payload = m.group(1)
    else:
        i0 = raw.find("[")
        i1 = raw.rfind("]")
        if i0 < 0 or i1 <= i0:
            raise ValueError("No JSON array found in reviewer output")
        payload = raw[i0 : i1 + 1]
    data = json.loads(payload)
    if not isinstance(data, list) or not data:
        raise ValueError("Verdict payload must be a non-empty JSON list")
    cleaned: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            raise ValueError(f"Invalid verdict entry: {item!r}")
        cid = str(item.get("capsule_id") or "").strip()
        vd = str(item.get("verdict") or "").strip()
        if not cid or vd not in VALID_VERDICTS:
            raise ValueError(f"Invalid capsule_id or verdict: {item!r}")
        conf = float(item.get("confidence", 0.0))
        if not (0.0 <= conf <= 1.0):
            raise ValueError(f"Confidence out of [0,1]: {item!r}")
        reasons = item.get("reasons")
        if not isinstance(reasons, list) or len(reasons) < 1:
            raise ValueError(f"Missing reasons for {cid}")
        cleaned.append({
            "capsule_id": cid,
            "verdict": vd,
            "confidence": round(conf, 4),
            "archetype": str(item.get("archetype") or "").strip(),
            "reasons": [str(x).strip() for x in reasons],
        })
    return cleaned


ALLOWED_TRANSPORT_TOOLS = {"send_message"}


def _inspect_tool_calls_in_obj(obj: Any) -> tuple[int, int, list[str]]:
    """Recursively count (non_transport_tool_calls, transport_tool_calls, non_transport_names)."""
    non_tr = 0
    tr = 0
    bad_names: list[str] = []
    if isinstance(obj, dict):
        t_val = str(obj.get("type") or "").lower()
        role_val = str(obj.get("role") or "").lower()
        if t_val in ("tool_call", "tool_use", "function_call", "tool_result", "function_response"):
            nm = str(obj.get("name") or (obj.get("function") or {}).get("name") or t_val)
            if nm in ALLOWED_TRANSPORT_TOOLS:
                tr += 1
            else:
                non_tr += 1
                bad_names.append(nm)
        elif role_val == "tool":
            non_tr += 1
            bad_names.append("role:tool")
        tc = obj.get("tool_calls") or obj.get("toolCalls")
        if isinstance(tc, list) and tc:
            for item in tc:
                if isinstance(item, dict):
                    nm = str(item.get("name") or (item.get("function") or {}).get("name") or "unknown_tool")
                else:
                    nm = "unknown_tool"
                if nm in ALLOWED_TRANSPORT_TOOLS:
                    tr += 1
                else:
                    non_tr += 1
                    bad_names.append(nm)
        if "functionCall" in obj and obj["functionCall"]:
            fc = obj["functionCall"]
            nm = str(fc.get("name") if isinstance(fc, dict) else "functionCall")
            if nm in ALLOWED_TRANSPORT_TOOLS:
                tr += 1
            else:
                non_tr += 1
                bad_names.append(nm)
        for k, v in obj.items():
            if k in ("tool_calls", "toolCalls", "functionCall"):
                continue
            if isinstance(v, (dict, list)):
                a, b, c = _inspect_tool_calls_in_obj(v)
                non_tr += a
                tr += b
                bad_names.extend(c)
    elif isinstance(obj, list):
        for el in obj:
            a, b, c = _inspect_tool_calls_in_obj(el)
            non_tr += a
            tr += b
            bad_names.extend(c)
    return non_tr, tr, bad_names


def _collect_assistant_texts(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, dict):
        role = str(obj.get("role") or obj.get("sender") or "").lower()
        src = str(obj.get("source") or "").lower()
        t_val = str(obj.get("type") or "").lower()
        if t_val in ("system_message", "generic", "user_message", "tool_result", "function_response") or role in ("system", "user", "tool"):
            return out
        is_model = role in ("assistant", "model") or t_val in ("assistant_message", "model_response", "planner_response") or (src == "model" and not t_val)
        if is_model:
            for k in ("content", "text", "message", "output", "response", "thinking"):
                v = obj.get(k)
                if isinstance(v, str) and v.strip():
                    out.append(v)
                elif isinstance(v, list):
                    for part in v:
                        if isinstance(part, dict) and isinstance(part.get("text"), str):
                            out.append(part["text"])
            for tc in (obj.get("tool_calls") or obj.get("toolCalls") or []):
                if isinstance(tc, dict):
                    args = tc.get("args") or tc.get("arguments") or {}
                    if isinstance(args, dict) and isinstance(args.get("Message"), str):
                        out.append(args["Message"])
        else:
            for k in ("content", "text", "response", "final_response", "parts"):
                v = obj.get(k)
                if k == "parts" and isinstance(v, list):
                    for part in v:
                        if isinstance(part, dict) and isinstance(part.get("text"), str):
                            out.append(part["text"])
                elif isinstance(v, dict):
                    out.extend(_collect_assistant_texts(v))
    elif isinstance(obj, list):
        for el in obj:
            out.extend(_collect_assistant_texts(el))
    return out


def audit_subagent_transcripts(
    transcript_paths: Sequence[Path],
    forbidden_tokens: Sequence[str],
    *,
    response_texts: Sequence[str] = (),
) -> dict[str, Any]:
    """Fail-closed audit ensuring zero non-transport tool calls and zero year/identity leaks."""
    total_tool_calls = 0
    total_transport_calls = 0
    disallowed_tools: list[str] = []
    per_file: list[dict[str, Any]] = []
    year_leaks: list[str] = []
    identity_leaks: list[str] = []

    texts_to_scan = list(response_texts)
    for tp in transcript_paths:
        p = Path(tp)
        if not p.is_file():
            raise FileNotFoundError(f"Transcript missing: {p}")
        file_tc = 0
        file_tr = 0
        file_bad: list[str] = []
        lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        for ln in lines:
            obj = json.loads(ln)
            nt, tr, bn = _inspect_tool_calls_in_obj(obj)
            file_tc += nt
            file_tr += tr
            file_bad.extend(bn)
            # Collect assistant text only (user prompt contains anonymized capsule markdown)
            texts_to_scan.extend(_collect_assistant_texts(obj))
        total_tool_calls += file_tc
        total_transport_calls += file_tr
        disallowed_tools.extend(file_bad)
        per_file.append({
            "path": str(p),
            "events": len(lines),
            "tool_calls": file_tc,
            "transport_calls": file_tr,
            "disallowed_tools": file_bad,
        })

    yr_pat = re.compile(r"(?<!\.)\b(?:199\d|20[0-2]\d)\b(?!\.\d)")
    dedup_tokens = sorted({str(t).strip() for t in forbidden_tokens if len(str(t).strip()) >= 2})
    for txt in texts_to_scan:
        for m in yr_pat.findall(txt):
            if m not in year_leaks:
                year_leaks.append(m)
        low = txt.lower()
        for tok in dedup_tokens:
            if len(tok) <= 3 and tok.isascii():
                if re.search(r"\b" + re.escape(tok) + r"\b", txt):
                    if tok not in identity_leaks:
                        identity_leaks.append(tok)
            elif tok.lower() in low:
                if tok not in identity_leaks:
                    identity_leaks.append(tok)

    passed = (total_tool_calls == 0) and (not year_leaks) and (not identity_leaks)
    return {
        "transcript_count": len(transcript_paths),
        "total_tool_calls": total_tool_calls,
        "total_transport_calls": total_transport_calls,
        "disallowed_tools": sorted(set(disallowed_tools)),
        "year_leaks": year_leaks,
        "identity_leaks": identity_leaks,
        "per_transcript": per_file,
        "passed": passed,
    }


def _load_meta_forbidden_tokens(meta_spec: Optional[str], symbols: Sequence[str]) -> list[str]:
    toks: set[str] = set()
    for sym in symbols:
        s = str(sym or "").strip()
        if len(s) >= 4:
            toks.add(s)
        if len(s) > 4 and s[:2].lower() in ("us", "sh", "sz", "hk"):
            raw = s[2:]
            if raw.isdigit() and len(raw) >= 5:
                toks.add(raw)
    if meta_spec:
        for mp_s in [x.strip() for x in str(meta_spec).split(",") if x.strip()]:
            mp = Path(mp_s)
            if not mp.is_file():
                continue
            obj = json.loads(mp.read_text(encoding="utf-8"))
            rows: list[Any] = []
            if isinstance(obj, dict):
                for key in ("stocks", "candidates"):
                    v = obj.get(key)
                    if isinstance(v, list):
                        rows.extend(v)
                    elif isinstance(v, dict):
                        for sv in v.values():
                            if isinstance(sv, list):
                                rows.extend(sv)
            for r in rows:
                if not isinstance(r, dict):
                    continue
                if r.get("symbol") not in set(symbols):
                    continue
                for fk in ("company", "name"):
                    fv = str(r.get(fk) or "").strip()
                    if len(fv) >= 2:
                        toks.add(fv)
    return sorted(toks)


def build_classification_matrix(rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, int]]:
    groups = ("A_quality", "B_cyclical", "C_value_trap", "D_fraud_delist", "ALL_NEG", "ALL")
    out: dict[str, dict[str, int]] = {
        g: {vd: 0 for vd in VALID_VERDICTS} | {"total": 0}
        for g in groups
    }
    for r in rows:
        grp = str(r.get("group") or "")
        vd = str(r.get("verdict") or "")
        if vd not in VALID_VERDICTS:
            continue
        targets = ["ALL"]
        if grp in out:
            targets.append(grp)
        if grp in NEG_GROUPS:
            targets.append("ALL_NEG")
        for tg in targets:
            out[tg][vd] += 1
            out[tg]["total"] += 1
    return out


def build_gate2_config(
    base_cfg: Any,
    joined_rows: Sequence[Mapping[str, Any]],
    *,
    workup_moat_bonus: float = 0.12,
    unverified_max_single_weight: float = 0.25,
    buy_check_stride_days: Optional[int] = None,
) -> Any:
    hi = tuple(sorted((str(r["symbol"]), str(r["t0_date"])) for r in joined_rows if r["verdict"] == "PASS_HIGH_CONVICTION"))
    rej = tuple(sorted((str(r["symbol"]), str(r["t0_date"])) for r in joined_rows if r["verdict"] == "REJECT_QUALITATIVE"))
    overrides: dict[str, Any] = {
        "workup_as_of_by_symbol": hi,
        "workup_reject_as_of_by_symbol": rej,
        "workup_moat_bonus": float(workup_moat_bonus),
        "unverified_max_single_weight": float(unverified_max_single_weight),
    }
    if buy_check_stride_days is not None:
        overrides["buy_check_stride_days"] = int(buy_check_stride_days)
    return replace(base_cfg, **overrides)


def evaluate_pool(
    panel: Any,
    psig: Any,
    stock_indices: Sequence[int],
    base_cfg: Any,
    joined_rows: Sequence[Mapping[str, Any]],
    *,
    workup_moat_bonus: float = 0.12,
    unverified_max_single_weight: float = 0.25,
    stride_days: int = 0,
) -> dict[str, Any]:
    import pit_backtest as pb

    al = pb.align_portfolio_panel(
        panel,
        psig,
        stock_indices=list(stock_indices),
        ignore_fx=True,
        bench_mode="market_matched",
        cash_market="market_matched",
    )
    cfg_base = replace(base_cfg, buy_check_stride_days=int(stride_days))
    cfg_g2 = build_gate2_config(
        base_cfg,
        joined_rows,
        workup_moat_bonus=workup_moat_bonus,
        unverified_max_single_weight=unverified_max_single_weight,
        buy_check_stride_days=int(stride_days),
    )

    def _run_one(cfg: Any) -> dict[str, Any]:
        coh = pb.run_portfolio_cohorts(al, cfg, stratum_size=126, seeds=(42, 99), min_horizon_trading_days=504)
        full = pb.simulate_portfolio_fast(al, cfg, start_t=0, record_trades=True)
        trades = full.get("trades") or []
        buy_syms = sorted({t["symbol"] for t in trades if str(t["side"]).startswith("BUY_")})
        rej_sells = [t for t in trades if t["side"] == "SELL_WORKUP_REJECT"]
        trap_sells = [t for t in trades if t["side"] == "SELL_HARD_RED_TRAP"]
        return {
            "cohorts": coh,
            "full": {
                "start_date": full["start_date"],
                "end_date": full["end_date"],
                "total_nav": full["total_nav"],
                "bench_nav": full["bench_nav"],
                "pme_vs_bench": full["pme_vs_bench"],
                "cagr": full["cagr"],
                "bench_cagr": full["bench_cagr"],
                "max_drawdown": full["max_drawdown"],
                "mean_cash_weight": full["mean_cash_weight"],
                "mean_tier2_weight": full.get("mean_tier2_weight", 0.0),
                "trades_count": full["trades_count"],
                "bought_symbols_count": len(buy_syms),
                "bought_symbols": buy_syms,
                "sell_workup_reject_count": len(rej_sells),
                "sell_hard_red_trap_count": len(trap_sells),
            },
        }

    return {"baseline": _run_one(cfg_base), "gate2": _run_one(cfg_g2)}


def _load_v2_module(v2_path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("v2_stage3_mod", str(v2_path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(argv: Optional[list[str]] = None) -> int:
    import pit_backtest as pb

    ap = argparse.ArgumentParser(description="Evaluate Stage-3 blind T0 Gate 2 reviews and two-layer funnel backtests.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--verdicts-json", required=True)
    p.add_argument("--sealed-key-json", required=True)
    p.add_argument("--transcripts", default="", help="Comma-separated transcript.jsonl paths.")
    p.add_argument("--meta-json", default="")
    p.add_argument("--panel-master", required=True)
    p.add_argument("--panel-115", required=True)
    p.add_argument("--v2-path", default=str(SCRIPTS_DIR / "v2_fcf_valuation.py"))
    p.add_argument("--out-verdicts-ledger", required=True)
    p.add_argument("--out-json", required=True)
    p.add_argument("--workup-moat-bonus", type=float, default=0.12)
    p.add_argument("--unverified-max-single-weight", type=float, default=0.25)
    args = ap.parse_args(argv)

    raw_verdicts = json.loads(Path(args.verdicts_json).read_text(encoding="utf-8"))
    if isinstance(raw_verdicts, dict) and "verdicts" in raw_verdicts:
        verdicts = raw_verdicts["verdicts"]
    else:
        verdicts = raw_verdicts
    sealed_keys = json.loads(Path(args.sealed_key_json).read_text(encoding="utf-8"))["keys"]
    vmap = {r["capsule_id"]: r for r in verdicts}
    kmap = {r["capsule_id"]: r for r in sealed_keys}
    if set(vmap) != set(kmap):
        raise ValueError(f"Capsule ID mismatch: missing={sorted(set(kmap) - set(vmap))}, extra={sorted(set(vmap) - set(kmap))}")

    joined: list[dict[str, Any]] = []
    for cid in sorted(kmap):
        kr = kmap[cid]
        vr = vmap[cid]
        joined.append({
            "capsule_id": cid,
            "symbol": kr["symbol"],
            "t0_date": kr["t0_date"],
            "market": kr["market"],
            "group": kr["group"],
            "split": kr["split"],
            "quant_tier": kr.get("tier"),
            "verdict": vr["verdict"],
            "confidence": vr["confidence"],
            "archetype": vr["archetype"],
            "reasons": vr["reasons"],
        })

    # Anti-cheat transcript & response audit
    symbols = [r["symbol"] for r in joined]
    forbidden_toks = _load_meta_forbidden_tokens(args.meta_json or None, symbols)
    t_paths = [Path(x.strip()) for x in str(args.transcripts).split(",") if x.strip()]
    resp_texts = [json.dumps(verdicts, ensure_ascii=False)]
    audit = audit_subagent_transcripts(t_paths, forbidden_toks, response_texts=resp_texts)
    if not audit["passed"]:
        print(json.dumps({"audit_failed": audit}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

    # Save sealed verdicts ledger
    ledger_obj = {
        "schema_version": "stage3_blind_t0_verdicts_v1",
        "count": len(joined),
        "anti_cheat_audit": audit,
        "verdicts": joined,
    }
    Path(args.out_verdicts_ledger).write_text(json.dumps(ledger_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    # Classification matrices
    matrices = {
        "all_31": build_classification_matrix(joined),
        "train": build_classification_matrix([r for r in joined if r["split"] == "train"]),
        "blind_gen_1": build_classification_matrix([r for r in joined if str(r["split"]).startswith("blind")]),
        "familiar_extra": build_classification_matrix([r for r in joined if r["split"] == "familiar_extra"]),
    }

    # Build panels & signals once
    v2_mod = _load_v2_module(Path(args.v2_path))
    p_master = pb.load_panel_npz(Path(args.panel_master))
    s_master = pb.build_portfolio_signals(p_master, lambda cp, rf: v2_mod.evaluate_v2_checkpoint(cp, rf_10y=rf, mode="dcf"))
    p_115 = pb.load_panel_npz(Path(args.panel_115))
    s_115 = pb.build_portfolio_signals(p_115, lambda cp, rf: v2_mod.evaluate_v2_checkpoint(cp, rf_10y=rf, mode="dcf"))

    blind_idxs = [i for i in range(p_master.n_stocks) if str(p_master.splits[i]).startswith("blind")]
    all_master_idxs = list(range(p_master.n_stocks))
    all_115_idxs = list(range(p_115.n_stocks))

    results: dict[str, Any] = {}
    for pool_name, panel, psig, idxs in (
        ("blind_all_88", p_master, s_master, blind_idxs),
        ("master_115", p_115, s_115, all_115_idxs),
        ("panel_master_211", p_master, s_master, all_master_idxs),
    ):
        results[pool_name] = {}
        for mode_name, base_cfg in (
            ("pure_tbill", pb.CONC6_MOAT_NOSWAP_CONFIG),
            ("tier2_parked", pb.TIER2_PARKED_NOSWAP_CONFIG),
        ):
            results[pool_name][mode_name] = {}
            for stride_label, stride_val in (("stride_0", 0), ("stride_5", 5)):
                results[pool_name][mode_name][stride_label] = evaluate_pool(
                    panel,
                    psig,
                    idxs,
                    base_cfg,
                    joined,
                    workup_moat_bonus=args.workup_moat_bonus,
                    unverified_max_single_weight=args.unverified_max_single_weight,
                    stride_days=stride_val,
                )

    out_obj = {
        "schema_version": "stage3_gate2_eval_v1",
        "params": {
            "workup_moat_bonus": args.workup_moat_bonus,
            "unverified_max_single_weight": args.unverified_max_single_weight,
            "bench_mode": "market_matched",
            "cash_market": "market_matched",
            "ignore_fx": True,
        },
        "pool_sizes": {
            "blind_all_88": len(blind_idxs),
            "master_115": len(all_115_idxs),
            "panel_master_211": len(all_master_idxs),
        },
        "anti_cheat_audit": audit,
        "classification_matrices": matrices,
        "results": results,
    }
    Path(args.out_json).write_text(json.dumps(out_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "count": len(joined), "audit_passed": audit["passed"], "out_json": args.out_json}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
