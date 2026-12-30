"""Lazy bridge from data-pipeline to invest-shared/scripts/run_logger.py (pure stdlib).

When neither explicit `log_file` nor `INVEST_LOG_FILE`/`INVEST_LOG_DIR` is configured,
or if `invest-shared/scripts/run_logger.py` is absent in a standalone micro-test,
all helpers degrade to zero-I/O no-ops without raising.
"""

from __future__ import annotations

import importlib.util
import os
import re
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping, Optional

_SCRIPT_DIR = Path(__file__).resolve().parents[1]
_SKILL_DIR = _SCRIPT_DIR.parent
_SKILLS_ROOT = _SKILL_DIR.parent
_LOAD_LOCK = threading.RLock()
_MOD_ALIAS = "invest_shared_run_logger_dp"

_TIMEOUT_RE = re.compile(r"timeout|timed\s+out|readtimeout|connecttimeout", re.I)
_HTTP_403_RE = re.compile(
    r"\b403\b|forbidden|cloudflare|just\s+a\s+moment|security\s+verification|verify\s+you\s+are\s+human|anti[-_ ]?bot",
    re.I,
)
_PAYWALL_RE = re.compile(r"paywall|upgrade\s+to\s+unlock|subscribe\s+to\s+read", re.I)
_VALIDATION_RE = re.compile(r"validation_failed|validate_bundle|校验失败", re.I)


class _NoopLogger:
    """Fallback logger used only when invest-shared/scripts/run_logger.py cannot be loaded."""

    enabled = False
    run_id = ""
    log_file: Optional[Path] = None
    parent_span = ""

    def emit(self, event: str, **kwargs: Any) -> None:
        return None

    @contextmanager
    def span(self, event_prefix: str, **kwargs: Any) -> Iterator[dict[str, Any]]:
        yield {
            "span_id": "",
            "status": "ok",
            "level": "INFO",
            "reason_code": "",
            "metrics": {},
            "detail": dict(kwargs.get("detail") or {}),
        }

    def child_env(self, base_env: Optional[Mapping[str, str]] = None, **kwargs: Any) -> dict[str, str]:
        return dict(base_env if base_env is not None else os.environ)


def _load_run_logger_mod() -> Any:
    with _LOAD_LOCK:
        cached = sys.modules.get(_MOD_ALIAS)
        if cached is not None:
            return cached
        env_home = (os.environ.get("INVEST_SHARED_HOME") or "").strip()
        if env_home:
            p = Path(env_home).expanduser().resolve()
            candidates = [p / "run_logger.py", p / "scripts" / "run_logger.py"]
        else:
            candidates = [_SKILLS_ROOT / "invest-shared" / "scripts" / "run_logger.py"]
        for cand in candidates:
            if cand.is_file():
                spec = importlib.util.spec_from_file_location(_MOD_ALIAS, cand)
                if spec is not None and spec.loader is not None:
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[_MOD_ALIAS] = mod
                    spec.loader.exec_module(mod)
                    return mod
        return None


def get_logger(
    component: str,
    *,
    layer: str = "pipeline",
    symbol: str = "",
    period: str = "",
    log_file: Optional[Path | str] = None,
) -> Any:
    """Return a RunLogger bound to `component` (zero-I/O no-op when logging env is unset)."""
    mod = _load_run_logger_mod()
    if mod is None:
        return _NoopLogger()
    return mod.RunLogger(
        layer=layer,
        component=component,
        symbol=symbol,
        period=period,
        log_file=log_file,
    )


def configure_cli_log_file(log_file: Optional[str]) -> Optional[Path]:
    """Bind CLI `--log-file` into `INVEST_LOG_FILE` and ensure `INVEST_RUN_ID` is populated."""
    if not log_file:
        return None
    resolved = Path(log_file).expanduser().resolve()
    os.environ["INVEST_LOG_FILE"] = str(resolved)
    if not (os.environ.get("INVEST_RUN_ID") or "").strip():
        mod = _load_run_logger_mod()
        if mod is not None:
            os.environ["INVEST_RUN_ID"] = mod.new_run_id("dp")
    return resolved


def classify_error_reason(exc_or_msg: Any) -> str:
    """Map an exception or error message to a canonical `run_logger.REASON_CODES` token."""
    if isinstance(exc_or_msg, TimeoutError):
        return "PROVIDER_TIMEOUT"
    exc_type = type(exc_or_msg).__name__ if isinstance(exc_or_msg, BaseException) else ""
    text = f"{exc_type}: {exc_or_msg}"
    if _TIMEOUT_RE.search(text):
        return "PROVIDER_TIMEOUT"
    if _HTTP_403_RE.search(text):
        return "HTTP_403_CLOUDFLARE"
    if _PAYWALL_RE.search(text):
        return "PAYWALL_STUB"
    if _VALIDATION_RE.search(text):
        return "VALIDATION_FAILED"
    return "PROVIDER_ERROR"
