"""Benchmark CLI for data-pipeline V2 end-to-end and per-stage latency.

Usage:
    uv run --project skills/data-pipeline python skills/data-pipeline/scripts/bench_pipeline.py sh600519 hk00700 usAAPL [--no-cache]
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from builders.bundle_builder import build_bundle  # noqa: E402
from core.config import load_config  # noqa: E402
from core.http_client import close_clients  # noqa: E402
from core.symbols import canonical_symbol  # noqa: E402
from providers.registry import build_engine  # noqa: E402
from storage.invest_db import InvestDbStore  # noqa: E402
from storage.ir_materials import IrMaterialsStore  # noqa: E402


def _bench_symbol(
    symbol: str,
    *,
    no_cache: bool = False,
    years: int = 10,
    target: str = "all",
) -> dict[str, Any]:
    canon = canonical_symbol(symbol)
    stage_times: dict[str, float] = {}
    stage_lock = threading.Lock()

    def _run_with_cache_dir(cache_dir: Optional[Path]) -> dict[str, Any]:
        cfg = load_config(cache_dir=cache_dir) if cache_dir is not None else load_config()
        ir = IrMaterialsStore(cfg.ir_root)
        db = InvestDbStore(cfg.db_root)
        engine = build_engine(cfg, ir_store=ir, db_store=db)
        if no_cache:
            engine.cache = None

        orig_get = engine.get

        def _timed_get(domain: str, sym: str, **params: Any) -> Any:
            t0 = time.perf_counter()
            try:
                return orig_get(domain, sym, **params)
            finally:
                dt = time.perf_counter() - t0
                with stage_lock:
                    stage_times[domain] = round(stage_times.get(domain, 0.0) + dt, 3)

        engine.get = _timed_get  # type: ignore[method-assign]

        t_start = time.perf_counter()
        err_msg: Optional[str] = None
        validation_passed: Optional[bool] = None
        field_count = 0
        try:
            bundle, _manifest, summary = build_bundle(
                canon,
                target=target,
                years=years,
                engine=engine,
                config=cfg,
                ir_store=ir,
                db_store=db,
                save_db=False,
            )
            validation_passed = bool(summary.get("passed"))
            field_count = len(bundle.get("fields") or {})
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
        total_sec = round(time.perf_counter() - t_start, 3)

        return {
            "symbol": canon,
            "total_sec": total_sec,
            "stages_sec": dict(sorted(stage_times.items())),
            "fields": field_count,
            "validation_passed": validation_passed,
            "error": err_msg,
        }

    if no_cache:
        with tempfile.TemporaryDirectory(prefix="dp_bench_") as tmp_dir:
            return _run_with_cache_dir(Path(tmp_dir))
    return _run_with_cache_dir(None)


def _format_table(rows: Sequence[dict[str, Any]]) -> str:
    stage_cols = ("financials", "quote", "kline", "events", "profile", "fx")
    header = (
        f"{'Symbol':<10} {'Total(s)':>8} "
        + " ".join(f"{c:>10}" for c in stage_cols)
        + f" {'Fields':>6} {'Status':<10}"
    )
    sep = "-" * len(header)
    lines = [header, sep]
    for row in rows:
        st = row.get("stages_sec") or {}
        vals = " ".join(
            f"{st[c]:>10.3f}" if c in st else f"{'-':>10}"
            for c in stage_cols
        )
        status = "OK" if row.get("error") is None else "ERROR"
        lines.append(
            f"{row['symbol']:<10} {row['total_sec']:>8.3f} {vals} "
            f"{row.get('fields', 0):>6} {status:<10}"
        )
        if row.get("error"):
            lines.append(f"  -> {row['error']}")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark data-pipeline end-to-end and per-stage latency."
    )
    parser.add_argument(
        "symbols",
        nargs="+",
        help="Target symbols (e.g. sh600519 hk00700 usAAPL)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable disk cache for cold-run benchmarking.",
    )
    parser.add_argument(
        "--years",
        type=int,
        default=10,
        help="Financials history years (default: 10).",
    )
    parser.add_argument(
        "--target",
        default="all",
        help="Target skill set: teardown, risk-scan, 3r, all (default: all).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output benchmark results as JSON.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    results: list[dict[str, Any]] = []
    try:
        for sym in args.symbols:
            results.append(
                _bench_symbol(
                    sym,
                    no_cache=args.no_cache,
                    years=args.years,
                    target=args.target,
                )
            )
    finally:
        close_clients()

    if args.as_json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print(_format_table(results))
    return 0 if all(r.get("error") is None for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
