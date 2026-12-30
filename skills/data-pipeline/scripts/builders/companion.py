"""Assemble companion manifest.json for non-scalar materials alongside bundle.json."""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import re
from typing import Any, Optional

from builders.transcript_indexer import index_transcripts
from core.protocol import Envelope
from core.symbols import canonical_symbol
from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore

_LOC_LINE_RE = re.compile(r"L(\d+)(?:\s*[-–—~]\s*(\d+))?")
_LOC_ZH_HEADING_RE = re.compile(r"[\u4e00-\u9fff]{4,}")
_LOC_SKIP_HEADINGS = ("单位人民币", "报告期末", "年初至报告期末", "销售情况")


def _format_num_anchors(val: Any) -> list[str]:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return []
    if abs(float(val)) < 1000.0:
        return []
    cands: list[str] = []
    fval = float(val)
    if abs(fval - round(fval)) < 1e-6:
        cands.append(f"{int(round(fval)):,}")
    else:
        cands.append(f"{fval:,.2f}")
        cands.append(f"{fval:,.0f}")
    return cands


def _collect_loc_entries(obj: Any, path: str = "") -> list[tuple[str, str, list[str], list[str]]]:
    """Recursively find dicts with ``_loc`` and collect numeric & Chinese heading anchors."""
    found: list[tuple[str, str, list[str], list[str]]] = []
    if isinstance(obj, dict):
        loc = obj.get("_loc")
        if isinstance(loc, str) and loc.strip():
            num_anchors: list[str] = []

            def _gather_nums(node: Any) -> None:
                if len(num_anchors) >= 6:
                    return
                if isinstance(node, dict):
                    for k, v in node.items():
                        if k == "_loc":
                            continue
                        _gather_nums(v)
                elif isinstance(node, list):
                    for item in node:
                        _gather_nums(item)
                else:
                    for tok in _format_num_anchors(node):
                        if tok not in num_anchors:
                            num_anchors.append(tok)

            for k, v in obj.items():
                if k != "_loc":
                    _gather_nums(v)
            clean_loc = re.sub(r"[（(][^）)]*单位[^）)]*[）)]", " ", loc)
            clean_loc = re.sub(r"L\d+(?:\s*[-–—~]\s*\d+)?", " ", clean_loc)
            zh_anchors = [
                h for h in _LOC_ZH_HEADING_RE.findall(clean_loc)
                if h not in _LOC_SKIP_HEADINGS and not h.startswith(("单位", "币种", "本期", "上期"))
            ]
            found.append((path or "$", loc.strip(), num_anchors, zh_anchors[:4]))
        for k, v in obj.items():
            if k == "_loc":
                continue
            child_path = f"{path}.{k}" if path else str(k)
            found.extend(_collect_loc_entries(v, child_path))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            found.extend(_collect_loc_entries(item, f"{path}[{idx}]"))
    return found


def audit_disclosures_line_drift(
    db_store: InvestDbStore,
    ir_store: IrMaterialsStore,
    symbol: str,
) -> list[dict[str, Any]]:
    """Strictly read-only audit of ``_loc`` line numbers in invest-db disclosures vs IR filings."""
    canon = canonical_symbol(symbol)
    disc_files = db_store.find_disclosure_files(canon)
    if not disc_files:
        return []

    filings_by_name = {p.name: p for p in ir_store.find_filings(canon)}
    cdir = ir_store.company_dir(canon)
    lines_cache: dict[Path, list[str]] = {}
    results: list[dict[str, Any]] = []

    for df in disc_files:
        try:
            payload = json.loads(df.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        raw_source = str(payload.get("source") or "").strip()
        src_name = Path(raw_source).name if raw_source else ""
        filing_path: Optional[Path] = filings_by_name.get(src_name) if src_name else None
        if filing_path is None and src_name:
            cand = cdir / src_name
            if cand.is_file():
                filing_path = cand
        if filing_path is None:
            results.append(
                {
                    "file": df.name,
                    "period": payload.get("period"),
                    "source": src_name or None,
                    "status": "source_missing",
                    "entries": [],
                }
            )
            continue

        if filing_path not in lines_cache:
            try:
                lines_cache[filing_path] = filing_path.read_text(
                    encoding="utf-8", errors="replace"
                ).splitlines()
            except OSError:
                lines_cache[filing_path] = []
        lines = lines_cache[filing_path]
        if not lines:
            results.append(
                {
                    "file": df.name,
                    "period": payload.get("period"),
                    "source": filing_path.name,
                    "status": "source_missing",
                    "entries": [],
                }
            )
            continue

        loc_items = _collect_loc_entries(payload)
        entries: list[dict[str, Any]] = []
        has_drift = False
        for path, loc, num_anchors, zh_anchors in loc_items:
            m = _LOC_LINE_RE.search(loc)
            if not m:
                continue
            decl_start = int(m.group(1))
            decl_end = int(m.group(2) or decl_start)
            win_lo = max(1, decl_start - 5)
            win_hi = min(len(lines), decl_end + 5)

            def _find_anchor(anchors: list[str], lo: int, hi: int) -> Optional[tuple[int, str]]:
                for anc in anchors:
                    hits = [ln for ln in range(lo, hi + 1) if anc in lines[ln - 1]]
                    if hits:
                        best = min(hits, key=lambda ln: abs(ln - decl_start))
                        return best, anc
                return None

            in_win = _find_anchor(num_anchors, win_lo, win_hi) or _find_anchor(zh_anchors, win_lo, win_hi)
            if in_win is not None:
                entries.append(
                    {
                        "path": path,
                        "loc": loc,
                        "declared_start": decl_start,
                        "declared_end": decl_end,
                        "actual_line": in_win[0],
                        "drift": 0,
                        "anchor": in_win[1],
                    }
                )
                continue

            whole = _find_anchor(num_anchors, 1, len(lines)) or _find_anchor(zh_anchors, 1, len(lines))
            if whole is not None:
                actual_line, anchor = whole
                drift = actual_line - decl_start
                if drift != 0:
                    has_drift = True
                entries.append(
                    {
                        "path": path,
                        "loc": loc,
                        "declared_start": decl_start,
                        "declared_end": decl_end,
                        "actual_line": actual_line,
                        "drift": drift,
                        "anchor": anchor,
                    }
                )

        results.append(
            {
                "file": df.name,
                "period": payload.get("period"),
                "source": filing_path.name,
                "status": "drifted" if has_drift else "ok",
                "entries": entries,
            }
        )
    return results


def _env_to_dict(env: Optional[Envelope | dict[str, Any]]) -> Optional[dict[str, Any]]:
    if env is None:
        return None
    return env.to_dict() if isinstance(env, Envelope) else dict(env)


def build_manifest(
    symbol: str,
    period: str,
    *,
    as_of: Optional[str] = None,
    events_env: Optional[Envelope | dict[str, Any]] = None,
    fx_env: Optional[Envelope | dict[str, Any]] = None,
    ir_store: Optional[IrMaterialsStore] = None,
    db_store: Optional[InvestDbStore] = None,
    validation: Optional[dict[str, Any]] = None,
    fallback_notes: Optional[list[str]] = None,
    transcript_index: Optional[list[dict[str, Any]]] = None,
    reconciliation_warnings: Optional[list[dict[str, Any]]] = None,
    built_date: Optional[str] = None,
    xbrl_supplemental: Optional[dict[str, dict[str, Any]]] = None,
    split_events: Optional[list[dict[str, Any]]] = None,
    fin_sub_supplemental: Optional[dict[str, dict[str, Any]]] = None,
    disclosure_line_audit: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Assemble companion manifest.json with events, ir_materials, fx, invest_db inventory, and validation."""
    canon = canonical_symbol(symbol)

    events_payload: dict[str, Any] = {"notices": [], "risks": [], "provider": None}
    ev_dict = _env_to_dict(events_env)
    if ev_dict is not None:
        ev_data = ev_dict.get("data") if isinstance(ev_dict.get("data"), dict) else {}
        events_payload = {
            "provider": ev_dict.get("provider"),
            "as_of": ev_dict.get("as_of"),
            "notices": list(ev_data.get("notices") or ev_data.get("notice") or []),
            "risks": list(ev_data.get("risks") or ev_data.get("risk_events") or ev_data.get("risk") or []),
        }

    ir_payload: dict[str, Any] = {"filings": [], "transcripts": []}
    if ir_store is not None:
        cdir = ir_store.company_dir(canon)
        filings = ir_store.find_filings(canon)
        transcripts = ir_store.find_transcripts(canon)

        def _rel(p) -> str:
            try:
                return p.relative_to(ir_store.root).as_posix()
            except ValueError:
                return p.name

        ir_payload = {
            "company_dir_name": cdir.name,
            "filings": [_rel(p) for p in filings],
            "transcripts": [_rel(p) for p in transcripts],
        }

    fx_payload: Optional[dict[str, Any]] = None
    fx_dict = _env_to_dict(fx_env)
    if fx_dict is not None:
        fx_payload = {
            "symbol": fx_dict.get("symbol"),
            "provider": fx_dict.get("provider"),
            "as_of": fx_dict.get("as_of"),
            "ccy": fx_dict.get("ccy"),
            "data": fx_dict.get("data"),
        }

    db_inventory: dict[str, list[str]] = {
        "disclosures": [],
        "quotes": [],
        "snapshots": [],
        "bundles": [],
    }
    if db_store is not None:
        db_inventory = db_store.read_inventory(canon)

    resolved_transcript_index: list[dict[str, Any]]
    if transcript_index is not None:
        resolved_transcript_index = list(transcript_index)
    elif ir_store is not None:
        resolved_transcript_index = index_transcripts(ir_store, canon)
    else:
        resolved_transcript_index = []

    out: dict[str, Any] = {
        "schema_version": "1.0",
        "symbol": canon,
        "period": period,
        "as_of": as_of,
        "built_date": built_date or date.today().isoformat(),
        "events": events_payload,
        "ir_materials": ir_payload,
        "transcript_index": resolved_transcript_index,
        "fx": fx_payload,
        "invest_db": db_inventory,
        "fallback_notes": list(fallback_notes or []),
        "reconciliation_warnings": list(reconciliation_warnings or []),
        "validation": validation or {},
    }
    if disclosure_line_audit is not None:
        resolved_audit = list(disclosure_line_audit)
    elif db_store is not None and ir_store is not None:
        resolved_audit = audit_disclosures_line_drift(db_store, ir_store, canon)
    else:
        resolved_audit = []

    if xbrl_supplemental:
        out["xbrl_supplemental"] = xbrl_supplemental
    if split_events:
        out["split_events"] = list(split_events)
    if fin_sub_supplemental:
        out["fin_sub_supplemental"] = fin_sub_supplemental
    if resolved_audit:
        out["disclosure_line_audit"] = resolved_audit
    return out
