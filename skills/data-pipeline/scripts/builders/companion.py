"""Assemble companion manifest.json for non-scalar materials alongside bundle.json."""

from __future__ import annotations

from datetime import date
from typing import Any, Optional

from builders.transcript_indexer import index_transcripts
from core.protocol import Envelope
from core.symbols import canonical_symbol
from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore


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
    if xbrl_supplemental:
        out["xbrl_supplemental"] = xbrl_supplemental
    if split_events:
        out["split_events"] = list(split_events)
    return out
