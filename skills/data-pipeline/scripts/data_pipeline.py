#!/usr/bin/env python3
"""Unified CLI for invest-skills data-pipeline.

Subcommands:
    fetch         Fetch envelopes for any domain and symbol(s)
    snapshot      Quick quote + derived snapshot for symbol(s)
    filings       Download and convert original filings (CN/HK/US)
    transcript    Fetch/locate earnings call transcripts
    prepare       One-stop prep: filings, transcripts, notices -> ir-materials + bundle.json -> invest-db
    build         Build contract-compliant bundle.json + manifest.json
    verify-quote  Verify verbatim quotes in a Markdown report against IR/DB sources
    research-diff Compute consensus and target-price revisions from invest-db
    doctor        Inspect configuration, providers, and invest-shared readiness
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from builders._shared import get_shared_root_dir, load_bundle_io  # noqa: E402
from builders.bundle_builder import (  # noqa: E402
    build_bundle,
    build_bundles_many,
    check_reusable_bundle,
)
from builders.material_preparer import (  # noqa: E402
    classify_fetch_error,
    prepare_materials,
    prepare_materials_many,
)
from core.config import PipelineConfig, load_config  # noqa: E402
from core.io_utils import atomic_write_json  # noqa: E402
from core.protocol import CallerError  # noqa: E402
from core.symbols import canonical_symbol  # noqa: E402
from core.trace_log import configure_cli_log_file, get_logger  # noqa: E402
from providers.registry import DOMAIN_CHAINS, build_engine  # noqa: E402
from providers.westock import westock_runtime_status  # noqa: E402
from storage.invest_db import InvestDbStore  # noqa: E402
from storage.ir_materials import IrMaterialsStore  # noqa: E402
from tools.quote_verify import verify_report_file  # noqa: E402
from tools.research_diff import compute_research_diff  # noqa: E402


def _make_config(args: argparse.Namespace) -> PipelineConfig:
    overrides: dict[str, Any] = {}
    if getattr(args, "ir_root", None):
        overrides["ir_root"] = args.ir_root
    if getattr(args, "db_root", None):
        overrides["db_root"] = args.db_root
    if getattr(args, "cache_dir", None):
        overrides["cache_dir"] = args.cache_dir
    return load_config(**overrides)


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


# User-facing kind vocabulary -> provider vocabulary (cninfo / hkex / sec_edgar all share it).
_KIND_ALIASES: dict[str, str] = {
    "annual": "report",
    "annual_report": "report",
    "yearly": "report",
    "fy": "report",
    "interim": "semiannual",
    "half_year": "semiannual",
    "half-year": "semiannual",
    "h1": "semiannual",
    "semiannual": "semiannual",
    "quarterly": "quarterly",
    "quarter": "quarterly",
    "q1": "quarterly",
    "q2": "quarterly",
    "q3": "quarterly",
    "q4": "quarterly",
    "report": "report",
    "notice": "notice",
}


def _normalize_kind(raw: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Map a user kind token to (provider kind, quarter). Raises ValueError on unknown tokens."""
    if raw is None or not str(raw).strip():
        return None, None
    token = str(raw).strip().lower()
    if token not in _KIND_ALIASES:
        raise ValueError(
            f"Unknown --kind {raw!r}; expected one of {sorted(set(_KIND_ALIASES))}"
        )
    quarter = token if token in ("q1", "q2", "q3", "q4") else None
    return _KIND_ALIASES[token], quarter


def _cmd_fetch(args: argparse.Namespace, cfg: PipelineConfig) -> int:
    eng = build_engine(cfg, use_cache=not args.no_cache)
    params: dict[str, Any] = {}
    if args.years is not None:
        params["years"] = args.years
    if args.fq:
        params["fq"] = args.fq
    if args.limit is not None:
        params["limit"] = args.limit
    if args.start:
        params["start"] = args.start
    if args.end:
        params["end"] = args.end
    if args.kind:
        kind, kind_quarter = _normalize_kind(args.kind)
        params["kind"] = kind
        if kind_quarter and "quarter" not in params:
            params["quarter"] = kind_quarter
    if args.year is not None:
        params["year"] = args.year
    if args.period:
        params["period"] = args.period

    symbols = [canonical_symbol(s) for s in args.symbols]
    if len(symbols) == 1:
        env = eng.get(args.domain, symbols[0], refresh=args.refresh, **params)
        _print_json(env.to_dict())
    else:
        envs = eng.get_many(args.domain, symbols, refresh=args.refresh, **params)
        _print_json({sym: env.to_dict() for sym, env in envs.items()})
    return 0


def _cmd_snapshot(args: argparse.Namespace, cfg: PipelineConfig) -> int:
    eng = build_engine(cfg, use_cache=not args.no_cache)
    symbols = [canonical_symbol(s) for s in args.symbols]
    out: dict[str, Any] = {}
    for sym in symbols:
        item: dict[str, Any] = {"symbol": sym}
        for dom in ("quote", "derived"):
            try:
                env = eng.get(dom, sym, refresh=args.refresh)
                item[dom] = env.to_dict()
            except Exception as exc:
                item[dom] = {"error": f"{type(exc).__name__}: {exc}"}
        out[sym] = item
    _print_json(out if len(symbols) > 1 else out[symbols[0]])
    return 0


def _cmd_filings(args: argparse.Namespace, cfg: PipelineConfig) -> int:
    refresh = bool(getattr(args, "refresh", False))
    eng = build_engine(cfg, use_cache=not refresh)
    try:
        sym = canonical_symbol(args.symbol)
        params: dict[str, Any] = {
            "use_cache": not refresh,
            "force": refresh,
        }
        if args.year is not None:
            params["year"] = args.year
        kind, kind_quarter = _normalize_kind(args.kind)
        if kind:
            params["kind"] = kind
        quarter = args.quarter or kind_quarter
        if quarter:
            params["quarter"] = quarter
        if args.name:
            params["name"] = args.name
        if getattr(args, "keyword", None):
            params["keyword"] = args.keyword
        env = eng.get("filings", sym, refresh=refresh, **params)
    except (CallerError, ValueError) as exc:
        _print_json(
            {
                "status": "error",
                "domain": "filings",
                "symbol": args.symbol,
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
        return 2
    except RuntimeError as exc:
        cls = classify_fetch_error(exc)
        status = "not_available" if cls == "not_available" else "error"
        _print_json(
            {
                "status": status,
                "domain": "filings",
                "symbol": args.symbol,
                "kind": args.kind,
                "year": args.year,
                "quarter": args.quarter,
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
        return 1
    _print_json(env.to_dict())
    return 0


def _cmd_transcript(args: argparse.Namespace, cfg: PipelineConfig) -> int:
    refresh = bool(getattr(args, "refresh", False))
    eng = build_engine(cfg, use_cache=not refresh)
    try:
        sym = canonical_symbol(args.symbol)
        params: dict[str, Any] = {
            "use_cache": not refresh,
            "force": refresh,
        }
        if args.period:
            params["period"] = args.period
        if args.year is not None:
            params["year"] = args.year
        if args.quarter:
            params["quarter"] = args.quarter
        if args.name:
            params["name"] = args.name
        if getattr(args, "transcript_url", None):
            params["transcript_url"] = args.transcript_url
        env = eng.get("transcript", sym, refresh=refresh, **params)
    except (CallerError, ValueError) as exc:
        _print_json(
            {
                "status": "error",
                "domain": "transcript",
                "symbol": args.symbol,
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
        return 2
    except RuntimeError as exc:
        cls = classify_fetch_error(exc)
        status = "not_available" if cls == "not_available" else "error"
        _print_json(
            {
                "status": status,
                "domain": "transcript",
                "symbol": args.symbol,
                "period": args.period,
                "year": args.year,
                "quarter": args.quarter,
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
        return 1
    _print_json(env.to_dict())
    return 0


def _cmd_prepare(args: argparse.Namespace, cfg: PipelineConfig) -> int:
    if args.full and args.latest_only:
        _print_json(
            {
                "status": "error",
                "ok": False,
                "error": "Cannot combine --full and --latest-only",
            }
        )
        return 2

    symbols: list[str] = []
    if args.symbol:
        symbols.append(args.symbol.strip())
    if args.symbols:
        for tok in str(args.symbols).split(","):
            tok = tok.strip()
            if tok and tok not in symbols:
                symbols.append(tok)
    if not symbols:
        _print_json(
            {
                "status": "error",
                "ok": False,
                "error": "prepare requires either positional <symbol> or --symbols a,b,c",
            }
        )
        return 2

    scope = "full" if args.full else ("latest" if args.latest_only else "recent")
    with_bundle = not getattr(args, "materials_only", False)
    save_db = not getattr(args, "no_save_db", False)
    reuse = not getattr(args, "no_reuse", False)
    out_raw = getattr(args, "out", None)
    common_prep_kwargs: dict[str, Any] = {
        "company_name": args.name,
        "years": args.years,
        "scope": scope,
        "include_transcript": not args.no_transcript,
        "include_notices": not args.no_notices,
        "notice_limit": args.notice_limit,
        "refresh": args.refresh,
        "max_workers": args.workers,
        "with_bundle": with_bundle,
        "target": args.target,
        "period": args.period,
        "save_db": save_db,
        "reuse": reuse,
        "currency": args.currency,
        "quote_currency": args.quote_currency,
        "fiscal_year_end": args.fiscal_year_end,
        "fiscal_calendar": args.fiscal_calendar,
        "config": cfg,
    }
    try:
        if args.symbols is None and len(symbols) == 1:
            res = prepare_materials(
                symbols[0],
                out_path=Path(out_raw).expanduser() if out_raw else None,
                **common_prep_kwargs,
            )
        else:
            res = prepare_materials_many(
                symbols,
                workers=args.workers,
                out_dir=Path(out_raw).expanduser() if out_raw else None,
                **common_prep_kwargs,
            )
    except (CallerError, ValueError) as exc:
        _print_json(
            {
                "status": "error",
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
        return 2
    _print_json(res)
    return 0 if res.get("ok") else 1


def _write_bundle_and_manifest(
    bio: Any,
    out_path: Path,
    bundle: dict[str, Any],
    manifest: dict[str, Any],
    manifest_path: Optional[Path] = None,
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    bio.save_bundle(bundle, out_path)
    mpath = manifest_path if manifest_path is not None else out_path.with_name(f"{out_path.stem}_manifest.json")
    atomic_write_json(mpath, manifest)


def _cmd_build(args: argparse.Namespace, cfg: PipelineConfig) -> int:
    symbols: list[str] = []
    if args.symbol:
        symbols.append(args.symbol.strip())
    if args.symbols:
        for tok in str(args.symbols).split(","):
            tok = tok.strip()
            if tok and tok not in symbols:
                symbols.append(tok)
    if not symbols:
        raise SystemExit("build requires either positional <symbol> or --symbols a,b,c")

    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)
    force_refresh = bool(getattr(args, "refresh", False))
    eng = build_engine(
        cfg,
        use_cache=not (args.no_cache or force_refresh),
        ir_store=ir,
        db_store=db,
    )

    common_kwargs: dict[str, Any] = {
        "target": args.target,
        "period": args.period,
        "years": args.years,
        "currency": args.currency,
        "quote_currency": args.quote_currency,
        "company_name": args.company_name,
        "fiscal_year_end": args.fiscal_year_end,
        "fiscal_calendar": args.fiscal_calendar,
        "engine": eng,
        "config": cfg,
        "ir_store": ir,
        "db_store": db,
        "fallback_filings": not args.no_fallback_filings,
        "auto_fetch_filings": not args.no_auto_fetch,
        "auto_fetch_transcript": not args.no_auto_transcript,
        "save_db": args.save_db,
    }

    reuse_enabled = bool(getattr(args, "reuse", False))

    if args.symbols is None and len(symbols) == 1:
        canon = canonical_symbol(symbols[0])
        out_path = Path(args.out).expanduser() if args.out else None
        rebuild_reason: Optional[str] = None

        if reuse_enabled:
            if force_refresh or args.no_cache:
                rebuild_reason = "refresh"
            else:
                reused_bundle, reused_manifest, reused_summary, src_bpath, _src_mpath, reason = (
                    check_reusable_bundle(
                        canon,
                        target=args.target,
                        period=args.period,
                        out_path=out_path,
                        db_store=db,
                    )
                )
                if reused_bundle is not None and reused_manifest is not None and reused_summary is not None:
                    bio = load_bundle_io()
                    if out_path is not None and (
                        src_bpath is None or out_path.resolve() != src_bpath.resolve()
                    ):
                        _write_bundle_and_manifest(bio, out_path, reused_bundle, reused_manifest)
                    if args.save_db and (
                        src_bpath is None or db.root.resolve() not in src_bpath.resolve().parents
                    ):
                        period_key = str((reused_bundle.get("meta") or {}).get("data_through") or "latest")
                        saved_b = db.save_bundle(canon, period_key, reused_bundle)
                        saved_m = db.save_manifest(canon, period_key, reused_manifest)
                        reused_manifest["saved_paths"] = {
                            "bundle": str(saved_b),
                            "manifest": str(saved_m),
                        }
                    get_logger(
                        "data-pipeline.cli",
                        symbol=canon,
                        period=str((reused_bundle.get("meta") or {}).get("data_through") or ""),
                    ).emit(
                        "bundle.reuse",
                        status="ok",
                        reason_code="CACHE_REUSE",
                        detail={
                            "reused_from": str(src_bpath) if src_bpath is not None else None,
                            "target": args.target,
                        },
                    )
                    _print_json(
                        {
                            "symbol": canon,
                            "data_through": reused_bundle["meta"].get("data_through"),
                            "validation": reused_summary,
                            "saved_paths": reused_manifest.get("saved_paths"),
                            "out": args.out,
                            "reused": True,
                            "reused_from": str(src_bpath) if src_bpath is not None else None,
                        }
                    )
                    return 0
                rebuild_reason = reason

        bundle, manifest, summary = build_bundle(symbols[0], **common_kwargs)
        if out_path is not None:
            bio = load_bundle_io()
            _write_bundle_and_manifest(bio, out_path, bundle, manifest)
        out_payload: dict[str, Any] = {
            "symbol": canon,
            "data_through": bundle["meta"].get("data_through"),
            "validation": summary,
            "saved_paths": manifest.get("saved_paths"),
            "out": args.out,
        }
        if reuse_enabled:
            out_payload["reused"] = False
            out_payload["rebuild_reason"] = rebuild_reason
        _print_json(out_payload)
        return 0 if summary.get("passed") else 1

    ordered_canons: list[str] = []
    seen_canons: set[str] = set()
    for sym in symbols:
        canon = canonical_symbol(sym)
        if canon not in seen_canons:
            seen_canons.add(canon)
            ordered_canons.append(canon)

    out_dir = Path(args.out).expanduser() if args.out else None
    bio = load_bundle_io() if (out_dir is not None or reuse_enabled) else None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)

    reused_entries: dict[str, dict[str, Any]] = {}
    rebuild_reasons: dict[str, str] = {}
    to_build: list[str] = []

    if reuse_enabled:
        for canon in ordered_canons:
            if force_refresh or args.no_cache:
                rebuild_reasons[canon] = "refresh"
                to_build.append(canon)
                continue
            cand_out = (out_dir / f"{canon}_bundle.json") if out_dir is not None else None
            reused_bundle, reused_manifest, reused_summary, src_bpath, _src_mpath, reason = (
                check_reusable_bundle(
                    canon,
                    target=args.target,
                    period=args.period,
                    out_path=cand_out,
                    db_store=db,
                )
            )
            if reused_bundle is not None and reused_manifest is not None and reused_summary is not None:
                written: Optional[str] = None
                if out_dir is not None and bio is not None and cand_out is not None:
                    cand_m = out_dir / f"{canon}_manifest.json"
                    if src_bpath is None or cand_out.resolve() != src_bpath.resolve():
                        _write_bundle_and_manifest(bio, cand_out, reused_bundle, reused_manifest, cand_m)
                    written = str(cand_out)
                if args.save_db and (
                    src_bpath is None or db.root.resolve() not in src_bpath.resolve().parents
                ):
                    period_key = str((reused_bundle.get("meta") or {}).get("data_through") or "latest")
                    saved_b = db.save_bundle(canon, period_key, reused_bundle)
                    saved_m = db.save_manifest(canon, period_key, reused_manifest)
                    reused_manifest["saved_paths"] = {
                        "bundle": str(saved_b),
                        "manifest": str(saved_m),
                    }
                get_logger(
                    "data-pipeline.cli",
                    symbol=canon,
                    period=str((reused_bundle.get("meta") or {}).get("data_through") or ""),
                ).emit(
                    "bundle.reuse",
                    status="ok",
                    reason_code="CACHE_REUSE",
                    detail={
                        "reused_from": str(src_bpath) if src_bpath is not None else None,
                        "target": args.target,
                    },
                )
                reused_entries[canon] = {
                    "ok": True,
                    "data_through": reused_bundle["meta"].get("data_through"),
                    "currency": reused_bundle["meta"].get("currency"),
                    "validation": reused_summary,
                    "saved_paths": reused_manifest.get("saved_paths"),
                    "out": written,
                    "reused": True,
                    "reused_from": str(src_bpath) if src_bpath is not None else None,
                }
            else:
                rebuild_reasons[canon] = reason
                to_build.append(canon)
    else:
        to_build = list(ordered_canons)

    batch_res = (
        build_bundles_many(to_build, max_workers=args.workers, **common_kwargs)
        if to_build
        else {}
    )

    summary_out: dict[str, Any] = {}
    all_passed = True
    for canon in ordered_canons:
        if canon in reused_entries:
            summary_out[canon] = reused_entries[canon]
            continue
        item = batch_res[canon]
        if not item.get("ok"):
            all_passed = False
            entry: dict[str, Any] = {"ok": False, "error": item.get("error")}
            if reuse_enabled:
                entry["reused"] = False
                entry["rebuild_reason"] = rebuild_reasons.get(canon)
            summary_out[canon] = entry
            continue
        bundle = item["bundle"]
        manifest = item["manifest"]
        val = item["validation"]
        if not val.get("passed"):
            all_passed = False
        written = None
        if out_dir is not None and bio is not None:
            bpath = out_dir / f"{canon}_bundle.json"
            mpath = out_dir / f"{canon}_manifest.json"
            _write_bundle_and_manifest(bio, bpath, bundle, manifest, mpath)
            written = str(bpath)
        entry = {
            "ok": True,
            "data_through": bundle["meta"].get("data_through"),
            "currency": bundle["meta"].get("currency"),
            "validation": val,
            "saved_paths": manifest.get("saved_paths"),
            "out": written,
        }
        if reuse_enabled:
            entry["reused"] = False
            entry["rebuild_reason"] = rebuild_reasons.get(canon)
        summary_out[canon] = entry

    _print_json(
        {
            "symbols": ordered_canons,
            "passed": all_passed,
            "results": summary_out,
        }
    )
    return 0 if all_passed else 1


def _cmd_verify_quote(args: argparse.Namespace, cfg: PipelineConfig) -> int:
    result = verify_report_file(
        args.report,
        sources=args.sources or None,
        config=cfg,
        symbol=args.symbol,
        min_len=args.min_len,
    )
    _print_json(result)
    return 0 if result["passed"] else 1


def _cmd_research_diff(args: argparse.Namespace, cfg: PipelineConfig) -> int:
    db = InvestDbStore(cfg.db_root)
    result = compute_research_diff(
        args.symbol,
        db,
        flat_threshold_pct=args.threshold,
    )
    _print_json(result)
    return 0


def _cmd_doctor(args: argparse.Namespace, cfg: PipelineConfig) -> int:
    try:
        shared_root = str(get_shared_root_dir())
        shared_ok = True
    except RuntimeError as exc:
        shared_root = str(exc)
        shared_ok = False

    eng = build_engine(cfg, use_cache=False, use_archive=False)
    westock_status = westock_runtime_status()
    report = {
        "python": sys.version.split()[0],
        "config": {
            "ir_root": str(cfg.ir_root),
            "ir_root_exists": cfg.ir_root.is_dir(),
            "db_root": str(cfg.db_root),
            "db_root_exists": cfg.db_root.is_dir(),
            "cache_dir": str(cfg.cache_dir),
            "proxy_configured": bool(cfg.proxy),
            "hithink_api_key_configured": bool(cfg.hithink_api_key),
            "ifind_api_key_configured": bool(cfg.ifind_api_key),
            "sec_user_agent": cfg.sec_user_agent,
        },
        "invest_shared": {
            "ok": shared_ok,
            "root": shared_root,
        },
        "tools": {
            "npx_available": shutil.which("npx") is not None,
            "westock_available": westock_status["available"],
            "westock_cmd": westock_status["cmd"],
        },
        "providers": sorted(eng.providers.keys()),
        "domain_chains": DOMAIN_CHAINS,
    }
    _print_json(report)
    return 0 if shared_ok else 1


def build_parser() -> argparse.ArgumentParser:
    def _make_common_parser(default: Any) -> argparse.ArgumentParser:
        p = argparse.ArgumentParser(add_help=False)
        p.add_argument("--ir-root", dest="ir_root", default=default, help="Override IR materials root directory")
        p.add_argument("--db-root", dest="db_root", default=default, help="Override invest-db root directory")
        p.add_argument("--cache-dir", dest="cache_dir", default=default, help="Override disk cache directory")
        p.add_argument(
            "--log-file",
            dest="log_file",
            default=default,
            help="Optional JSONL event log file path (overrides INVEST_LOG_FILE)",
        )
        return p

    common_root = _make_common_parser(default=None)
    common_sub = _make_common_parser(default=argparse.SUPPRESS)

    parser = argparse.ArgumentParser(
        prog="data_pipeline.py",
        description="Unified invest-skills data-pipeline CLI",
        parents=[common_root],
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # fetch
    p_fetch = sub.add_parser("fetch", parents=[common_sub], help="Fetch envelope(s) for a domain")
    p_fetch.add_argument("--domain", "-d", required=True, choices=sorted(DOMAIN_CHAINS.keys()))
    p_fetch.add_argument("symbols", nargs="+", help="Stock or FX symbol(s)")
    p_fetch.add_argument("--refresh", action="store_true", help="Bypass cache")
    p_fetch.add_argument("--no-cache", action="store_true", help="Disable disk cache")
    p_fetch.add_argument("--years", type=int, default=None)
    p_fetch.add_argument("--fq", default=None, help="Kline adjust mode: none/qfq/hfq")
    p_fetch.add_argument("--limit", type=int, default=None)
    p_fetch.add_argument("--start", default=None)
    p_fetch.add_argument("--end", default=None)
    p_fetch.add_argument("--kind", default=None)
    p_fetch.add_argument("--year", type=int, default=None)
    p_fetch.add_argument("--period", default=None)

    # snapshot
    p_snap = sub.add_parser("snapshot", parents=[common_sub], help="Quick quote + derived snapshot")
    p_snap.add_argument("symbols", nargs="+", help="Stock symbol(s)")
    p_snap.add_argument("--refresh", action="store_true")
    p_snap.add_argument("--no-cache", action="store_true")

    # filings
    p_fil = sub.add_parser("filings", parents=[common_sub], help="Download & convert original filings")
    p_fil.add_argument("symbol", help="Stock symbol")
    p_fil.add_argument("--year", type=int, default=None)
    p_fil.add_argument(
        "--kind",
        default="report",
        help="report|annual (年报), semiannual|interim (中报), quarterly|q1|q3 (季报), notice (公告)",
    )
    p_fil.add_argument("--quarter", default=None, help="q1/q3 for quarterly filings")
    p_fil.add_argument("--name", default=None)
    p_fil.add_argument("--keyword", default=None, help="Notice keyword filter (e.g. 分红, 回购)")
    p_fil.add_argument("--refresh", action="store_true", help="Bypass cache and force re-download")

    # transcript
    p_tr = sub.add_parser("transcript", parents=[common_sub], help="Fetch earnings call transcript")
    p_tr.add_argument("symbol", help="Stock symbol")
    p_tr.add_argument("--period", default=None)
    p_tr.add_argument("--year", type=int, default=None)
    p_tr.add_argument("--quarter", default=None)
    p_tr.add_argument("--name", default=None)
    p_tr.add_argument("--transcript-url", dest="transcript_url", default=None, help="Explicit transcript URL")
    p_tr.add_argument("--refresh", action="store_true", help="Bypass cache and force re-download")

    # prepare
    p_prep = sub.add_parser(
        "prepare",
        parents=[common_sub],
        help="One-stop prep: filings, transcripts, notices -> ir-materials + bundle.json -> invest-db",
    )
    p_prep.add_argument("symbol", nargs="?", default=None, help="Stock symbol (omit when using --symbols)")
    p_prep.add_argument(
        "--symbols",
        default=None,
        help="Comma-separated stock symbols for concurrent preparation (e.g. sh600519,hk02020,usAAPL)",
    )
    p_prep.add_argument("--name", default=None, help="Optional company name hint")
    p_prep.add_argument("--years", type=int, default=None, help="Override annual lookback window")
    p_prep.add_argument("--full", action="store_true", help="Prepare deep archive window (default 10y)")
    p_prep.add_argument("--latest-only", action="store_true", help="Prepare only latest annual + latest periodic + transcript/notices")
    p_prep.add_argument("--no-transcript", action="store_true", help="Skip earnings call transcript download")
    p_prep.add_argument("--no-notices", action="store_true", help="Skip announcement index and CN key notices")
    p_prep.add_argument("--notice-limit", type=int, default=150, help="Max recent notices in notices_index.json")
    p_prep.add_argument("--refresh", action="store_true", help="Bypass local caches and force re-download")
    p_prep.add_argument("--workers", type=int, default=4, help="Concurrent worker count (US capped at 2)")
    p_prep.add_argument(
        "--materials-only",
        "--no-bundle",
        dest="materials_only",
        action="store_true",
        help="Only prepare ir-materials (filings/transcript/notices); skip bundle.json and write zero files to invest-db",
    )
    p_prep.add_argument(
        "--target",
        default="all",
        choices=("teardown", "risk-scan", "3r", "all"),
        help="Target skill requirement set for bundle validation (default: all)",
    )
    p_prep.add_argument("--period", default=None, help="Target period key for bundle reuse/build (e.g. FY2025)")
    p_prep.add_argument(
        "--out",
        default=None,
        help="Also write bundle.json + manifest.json (file for single symbol, directory for --symbols)",
    )
    p_prep.add_argument(
        "--no-save-db",
        action="store_true",
        help="Skip saving bundle.json & manifest.json to invest-db",
    )
    p_prep.add_argument(
        "--no-reuse",
        action="store_true",
        help="Disable reusing today's valid bundle.json",
    )
    p_prep.add_argument("--currency", default=None, help="Report currency override (e.g. CNY/USD)")
    p_prep.add_argument("--quote-currency", default=None, help="Quote currency override (e.g. HKD)")
    p_prep.add_argument("--fiscal-year-end", default=None, help="MM-DD (required for US)")
    p_prep.add_argument("--fiscal-calendar", default=None, choices=("calendar", "52_53_week"))

    # build
    p_build = sub.add_parser("build", parents=[common_sub], help="Build contract bundle.json + manifest.json")
    p_build.add_argument("symbol", nargs="?", default=None, help="Stock symbol (omit when using --symbols)")
    p_build.add_argument(
        "--symbols",
        default=None,
        help="Comma-separated stock symbols for concurrent build (e.g. sh600519,hk00700,usAAPL)",
    )
    p_build.add_argument(
        "--target",
        default="all",
        choices=("teardown", "risk-scan", "3r", "all"),
        help="Target skill requirement set",
    )
    p_build.add_argument("--period", default=None, help="Target period key (e.g. FY2025)")
    p_build.add_argument("--years", type=int, default=10)
    p_build.add_argument("--currency", default=None, help="Report currency override (e.g. CNY/USD)")
    p_build.add_argument("--quote-currency", default=None, help="Quote currency override (e.g. HKD)")
    p_build.add_argument("--company-name", default=None)
    p_build.add_argument("--fiscal-year-end", default=None, help="MM-DD (required for US)")
    p_build.add_argument("--fiscal-calendar", default=None, choices=("calendar", "52_53_week"))
    p_build.add_argument("--no-fallback-filings", action="store_true")
    p_build.add_argument("--no-auto-fetch", action="store_true", help="Disable auto-downloading missing L1 filings")
    p_build.add_argument(
        "--no-auto-transcript",
        action="store_true",
        help="Disable auto-fetching missing earnings call transcript",
    )
    p_build.add_argument("--workers", type=int, default=4, help="Max concurrent workers for --symbols build")
    p_build.add_argument("--no-cache", action="store_true")
    p_build.add_argument(
        "--reuse",
        action="store_true",
        help="Reuse today's valid bundle from --out or invest-db when target validation passes",
    )
    p_build.add_argument(
        "--refresh",
        action="store_true",
        help="Force rebuild and bypass --reuse / disk cache",
    )
    p_build.add_argument("--save-db", action="store_true", help="Save bundle & manifest to invest-db")
    p_build.add_argument("--out", default=None, help="Write bundle.json (or directory for --symbols)")

    # verify-quote
    p_vq = sub.add_parser("verify-quote", parents=[common_sub], help="Verify verbatim quotes in a report")
    p_vq.add_argument("report", help="Path to Markdown report")
    p_vq.add_argument("--symbol", default=None, help="Scope default IR/DB sources to symbol")
    p_vq.add_argument("--sources", nargs="*", help="Explicit source file(s) or directory(ies)")
    p_vq.add_argument("--min-len", type=int, default=6)

    # research-diff
    p_rd = sub.add_parser("research-diff", parents=[common_sub], help="Compute consensus & target price revisions")
    p_rd.add_argument("symbol", help="Stock symbol")
    p_rd.add_argument("--threshold", type=float, default=1.0, help="Flat threshold in percent")

    # doctor
    sub.add_parser("doctor", parents=[common_sub], help="Check environment, providers, and invest-shared")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_cli_log_file(getattr(args, "log_file", None))
    cfg = _make_config(args)

    dispatch = {
        "fetch": _cmd_fetch,
        "snapshot": _cmd_snapshot,
        "filings": _cmd_filings,
        "transcript": _cmd_transcript,
        "prepare": _cmd_prepare,
        "build": _cmd_build,
        "verify-quote": _cmd_verify_quote,
        "research-diff": _cmd_research_diff,
        "doctor": _cmd_doctor,
    }
    return dispatch[args.command](args, cfg)


if __name__ == "__main__":
    raise SystemExit(main())
