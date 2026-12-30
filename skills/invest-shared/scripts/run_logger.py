#!/usr/bin/env python3
"""Lightweight unified JSONL event logger for invest-skills (pure stdlib, Python 3.10+).

Design invariants:
- Zero third-party dependencies, zero hardcoded user/host paths.
- Silent no-op when neither explicit `log_file` nor `INVEST_LOG_FILE`/`INVEST_LOG_DIR` is set,
  so offline tests and ad-hoc CLI calls never leave stray files.
- Cross-process correlation via `INVEST_RUN_ID`, `INVEST_LOG_FILE`, and `INVEST_PARENT_SPAN`.
- File writes use POSIX `fcntl.flock(LOCK_EX)` when available and degrade gracefully on OSError
  (at most one stderr warning per logger) so logging never crashes business execution.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Mapping, Optional, Sequence

try:
    import fcntl  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

ENV_RUN_ID = "INVEST_RUN_ID"
ENV_LOG_FILE = "INVEST_LOG_FILE"
ENV_LOG_DIR = "INVEST_LOG_DIR"
ENV_PARENT_SPAN = "INVEST_PARENT_SPAN"
ENV_RUNS_INDEX = "INVEST_RUNS_INDEX"

REASON_CODES: frozenset[str] = frozenset({
    "CACHE_HIT",
    "CACHE_REUSE",
    "PROVIDER_TIMEOUT",
    "PROVIDER_ERROR",
    "HTTP_403_CLOUDFLARE",
    "PAYWALL_STUB",
    "NAV_NOISE_HIGH",
    "L1_L2_MISMATCH",
    "SHARE_SPLIT_SUSPECTED",
    "MISSING_REQUIRED_FIELD",
    "ZERO_DEFAULT_DEGRADED",
    "VALIDATION_FAILED",
    "GATE_FAIL",
    "GATE_WARN",
    "CROSS_RING_CONFLICT",
    "NEED_EVIDENCE",
    "SUBPROCESS_FAILED",
    "PI_AUTH_ERROR",
    "RUN_CANCELLED",
    "RUN_INTERRUPTED",
    "UNHANDLED_EXCEPTION",
})

_TAG_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_LEVEL_RANK = {"DEBUG": 10, "INFO": 20, "WARN": 30, "WARNING": 30, "ERROR": 40}


def _ts_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def new_run_id(tag: str = "") -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    suffix = uuid.uuid4().hex[:4]
    clean = _TAG_SAFE_RE.sub("_", str(tag or "").strip()).strip("._-")
    if clean:
        return f"{stamp}_{clean[:24]}_{suffix}"
    return f"{stamp}_{os.getpid()}_{suffix}"


def new_span_id() -> str:
    return f"s_{uuid.uuid4().hex[:8]}"


def resolve_log_path(
    log_file: Optional[Path | str] = None,
    run_id: Optional[str] = None,
) -> Optional[Path]:
    """Resolve JSONL log path: explicit arg > INVEST_LOG_FILE > INVEST_LOG_DIR/<run_id>_events.jsonl."""
    if log_file:
        return Path(log_file).expanduser().resolve()
    env_file = (os.environ.get(ENV_LOG_FILE) or "").strip()
    if env_file:
        return Path(env_file).expanduser().resolve()
    env_dir = (os.environ.get(ENV_LOG_DIR) or "").strip()
    if env_dir:
        rid = (run_id or os.environ.get(ENV_RUN_ID) or new_run_id()).strip()
        return Path(env_dir).expanduser().resolve() / f"{rid}_events.jsonl"
    return None


def child_env(
    run_id: str,
    log_file: Optional[Path | str],
    base_env: Optional[Mapping[str, str]] = None,
    *,
    parent_span: str = "",
) -> dict[str, str]:
    """Return an env dict carrying correlation vars for subprocesses."""
    env = dict(base_env if base_env is not None else os.environ)
    if run_id:
        env[ENV_RUN_ID] = str(run_id)
    if log_file:
        env[ENV_LOG_FILE] = str(Path(log_file).expanduser().resolve())
    if parent_span:
        env[ENV_PARENT_SPAN] = str(parent_span)
    return env


def _append_jsonl_safe(path: Path, record: dict[str, Any]) -> bool:
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    data = line.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "ab") as fh:
        if fcntl is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            except OSError:
                pass
        try:
            fh.write(data)
            fh.flush()
        finally:
            if fcntl is not None:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
    return True


class RunLogger:
    """Append-only structured JSONL logger scoped to one execution layer/component."""

    def __init__(
        self,
        layer: str,
        component: str,
        run_id: Optional[str] = None,
        log_file: Optional[Path | str] = None,
        symbol: str = "",
        period: str = "",
        parent_span: Optional[str] = None,
    ) -> None:
        self.layer = str(layer)
        self.component = str(component)
        self.symbol = str(symbol or "")
        self.period = str(period or "")
        env_rid = (os.environ.get(ENV_RUN_ID) or "").strip()
        resolved_rid = (run_id or env_rid or "").strip()
        resolved_path = resolve_log_path(log_file=log_file, run_id=resolved_rid or None)
        if resolved_path is not None and not resolved_rid:
            resolved_rid = new_run_id()
        self.run_id = resolved_rid
        self.log_file = resolved_path
        self.enabled = resolved_path is not None
        if parent_span is not None:
            self.parent_span = str(parent_span)
        else:
            self.parent_span = (os.environ.get(ENV_PARENT_SPAN) or "").strip()
        self._warned_io = False

    def _warn_once(self, exc: Exception, target: Path) -> None:
        if not self._warned_io:
            self._warned_io = True
            print(
                f"[run_logger] WARN: 无法写入日志 {target}（{type(exc).__name__}: {exc}），已降级为跳过",
                file=sys.stderr,
            )

    def emit(
        self,
        event: str,
        *,
        level: str = "INFO",
        status: str = "ok",
        reason_code: str = "",
        duration_ms: Optional[float] = None,
        span_id: str = "",
        parent_span: Optional[str] = None,
        symbol: Optional[str] = None,
        period: Optional[str] = None,
        metrics: Optional[Mapping[str, Any]] = None,
        detail: Optional[Mapping[str, Any]] = None,
    ) -> Optional[dict[str, Any]]:
        if not self.enabled or self.log_file is None:
            return None
        eff_level = str(level or "INFO").upper()
        if eff_level == "WARNING":
            eff_level = "WARN"
        if eff_level not in _LEVEL_RANK:
            eff_level = "INFO"
        rec: dict[str, Any] = {
            "ts": _ts_iso(),
            "run_id": self.run_id,
            "span_id": span_id or "",
            "parent_span": self.parent_span if parent_span is None else str(parent_span),
            "layer": self.layer,
            "component": self.component,
            "event": str(event),
            "level": eff_level,
            "symbol": self.symbol if symbol is None else str(symbol),
            "period": self.period if period is None else str(period),
            "status": str(status),
            "reason_code": str(reason_code or ""),
            "duration_ms": round(float(duration_ms), 2) if duration_ms is not None else None,
            "metrics": dict(metrics) if metrics else {},
            "detail": dict(detail) if detail else {},
        }
        try:
            _append_jsonl_safe(self.log_file, rec)
        except OSError as exc:
            self._warn_once(exc, self.log_file)
            return None
        return rec

    @contextmanager
    def span(
        self,
        event_prefix: str,
        *,
        symbol: Optional[str] = None,
        period: Optional[str] = None,
        detail: Optional[Mapping[str, Any]] = None,
    ) -> Iterator[dict[str, Any]]:
        sid = new_span_id()
        prev_parent = self.parent_span
        ctx: dict[str, Any] = {
            "span_id": sid,
            "status": "ok",
            "level": "INFO",
            "reason_code": "",
            "metrics": {},
            "detail": dict(detail) if detail else {},
        }
        t0 = time.monotonic()
        self.emit(
            f"{event_prefix}.start",
            level="INFO",
            status="ok",
            span_id=sid,
            parent_span=prev_parent,
            symbol=symbol,
            period=period,
            detail=ctx["detail"],
        )
        self.parent_span = sid
        try:
            yield ctx
        except Exception as exc:
            ctx["level"] = "ERROR"
            ctx["status"] = "fail"
            if not ctx.get("reason_code"):
                ctx["reason_code"] = "UNHANDLED_EXCEPTION"
            det = ctx.setdefault("detail", {})
            det["exc_type"] = type(exc).__name__
            det["exc"] = str(exc)[:500]
            raise
        finally:
            self.parent_span = prev_parent
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            self.emit(
                f"{event_prefix}.end",
                level=str(ctx.get("level") or "INFO"),
                status=str(ctx.get("status") or "ok"),
                reason_code=str(ctx.get("reason_code") or ""),
                duration_ms=elapsed_ms,
                span_id=sid,
                parent_span=prev_parent,
                symbol=symbol,
                period=period,
                metrics=ctx.get("metrics") or {},
                detail=ctx.get("detail") or {},
            )

    def child_env(
        self,
        base_env: Optional[Mapping[str, str]] = None,
        *,
        parent_span: str = "",
    ) -> dict[str, str]:
        if not self.enabled:
            return dict(base_env if base_env is not None else os.environ)
        return child_env(
            self.run_id,
            self.log_file,
            base_env=base_env,
            parent_span=parent_span or self.parent_span,
        )

    def append_run_index(
        self,
        *,
        status: str,
        engine: str = "",
        duration_ms: Optional[float] = None,
        warn_count: int = 0,
        error_count: int = 0,
        reason_codes: Sequence[str] = (),
        archive_dir: str = "",
        extra: Optional[Mapping[str, Any]] = None,
        index_file: Optional[Path | str] = None,
    ) -> None:
        raw_idx = str(index_file or os.environ.get(ENV_RUNS_INDEX) or "").strip()
        if not raw_idx:
            return
        idx_path = Path(raw_idx).expanduser().resolve()
        rec: dict[str, Any] = {
            "ts": _ts_iso(),
            "run_id": self.run_id,
            "symbol": self.symbol,
            "period": self.period,
            "engine": str(engine or ""),
            "status": str(status),
            "duration_ms": round(float(duration_ms), 2) if duration_ms is not None else None,
            "warn_count": int(warn_count),
            "error_count": int(error_count),
            "reason_codes": sorted({str(rc) for rc in reason_codes if rc}),
            "log_file": str(self.log_file) if self.log_file else "",
            "archive_dir": str(archive_dir or ""),
        }
        if extra:
            rec["extra"] = dict(extra)
        try:
            _append_jsonl_safe(idx_path, rec)
        except OSError as exc:
            self._warn_once(exc, idx_path)
