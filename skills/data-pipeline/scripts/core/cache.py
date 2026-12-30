"""Natural-day TTL disk cache with domain-whitelisted SHA-256 keys and atomic writes."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

from core.io_utils import atomic_write_json

SKIP_DOMAINS: frozenset[str] = frozenset({"transcript", "filings"})

# Domains with multi-day TTL (days inclusive); all other domains expire on calendar day rollover.
DOMAIN_TTL_DAYS: dict[str, int] = {
    "profile": 30,
}

# Cached params per domain. `provider` is the engine's effective provider chain:
# two different chains must never share an entry, otherwise the second provider in a
# merged financials fetch would silently read the first provider's cached envelope.
KEY_PARAMS: dict[str, tuple[str, ...]] = {
    "financials": ("periods", "report_type", "years", "statements", "provider"),
    "derived": ("years", "period", "provider"),
    "quote": ("provider",),
    "kline": ("start", "end", "fq", "limit", "provider"),
    "events": ("limit", "days", "start", "end", "kind", "provider"),
    "research": ("limit", "period", "provider"),
    "fx": ("date", "provider"),
    "profile": ("provider",),
}


def _normalize_param_value(val: Any) -> Any:
    if isinstance(val, (list, tuple)):
        return [_normalize_param_value(v) for v in val]
    if isinstance(val, set):
        return sorted(_normalize_param_value(v) for v in val)
    if isinstance(val, dict):
        return {str(k): _normalize_param_value(v) for k, v in sorted(val.items())}
    return val


def _extract_requested_tables(params: dict[str, Any]) -> list[str]:
    raw = params.get("tables")
    if raw is None:
        return []
    if isinstance(raw, str):
        return [t.strip() for t in raw.split(",") if t.strip()]
    if isinstance(raw, Iterable):
        return [str(t).strip() for t in raw if str(t).strip()]
    return []


def _has_requested_financial_tables(env: dict[str, Any], requested_tables: Sequence[str]) -> bool:
    if not requested_tables:
        return True
    data = env.get("data")
    if not isinstance(data, dict):
        return False
    for tbl in requested_tables:
        rows = data.get(tbl)
        if not isinstance(rows, list) or len(rows) == 0:
            return False
    return True


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_json(path, payload, indent=None, trailing_newline=False)


class DiskCache:
    """Natural-day TTL JSON cache stored under cache_dir/{domain}/{sha256}.json."""

    def __init__(
        self,
        cache_dir: Path | str,
        *,
        today_fn: Optional[Callable[[], str]] = None,
    ) -> None:
        self.cache_dir = Path(cache_dir).expanduser()
        self._today_fn = today_fn or (lambda: date.today().isoformat())

    def make_key(self, domain: str, symbol: str, **params: Any) -> str:
        allowed = KEY_PARAMS.get(domain, ())
        filtered = {
            k: _normalize_param_value(params[k])
            for k in sorted(allowed)
            if k in params and params[k] is not None
        }
        canonical = json.dumps(
            {"domain": domain, "symbol": symbol, "params": filtered},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _entry_path(self, domain: str, symbol: str, **params: Any) -> Path:
        key = self.make_key(domain, symbol, **params)
        return self.cache_dir / domain / f"{key}.json"

    def _read_record(self, domain: str, symbol: str, **params: Any) -> Optional[dict[str, Any]]:
        if domain in SKIP_DOMAINS:
            return None
        path = self._entry_path(domain, symbol, **params)
        if not path.is_file():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return raw if isinstance(raw, dict) else None

    def _is_fresh(self, domain: str, cached_date: Any) -> bool:
        if not isinstance(cached_date, str):
            return False
        today_str = self._today_fn()
        ttl_days = DOMAIN_TTL_DAYS.get(domain)
        if ttl_days is None:
            return cached_date == today_str
        try:
            cached_d = date.fromisoformat(cached_date)
            today_d = date.fromisoformat(today_str)
        except ValueError:
            return False
        age = (today_d - cached_d).days
        return 0 <= age <= ttl_days

    def load(self, domain: str, symbol: str, **params: Any) -> Optional[dict[str, Any]]:
        raw = self._read_record(domain, symbol, **params)
        if raw is None:
            return None
        if not self._is_fresh(domain, raw.get("cached_date")):
            return None
        env = raw.get("envelope")
        if not isinstance(env, dict):
            return None
        if domain == "financials":
            req_tables = _extract_requested_tables(params)
            if not _has_requested_financial_tables(env, req_tables):
                return None
        return env

    def load_stale(self, domain: str, symbol: str, **params: Any) -> Optional[dict[str, Any]]:
        """Read the most recent cached envelope regardless of TTL expiration (e.g. for incremental kline)."""
        raw = self._read_record(domain, symbol, **params)
        if raw is None:
            return None
        env = raw.get("envelope")
        if not isinstance(env, dict):
            return None
        if domain == "financials":
            req_tables = _extract_requested_tables(params)
            if not _has_requested_financial_tables(env, req_tables):
                return None
        return env

    def save(self, domain: str, symbol: str, env: dict[str, Any], **params: Any) -> bool:
        if domain in SKIP_DOMAINS:
            return False
        if not isinstance(env, dict):
            return False
        if domain == "financials":
            req_tables = _extract_requested_tables(params)
            if not _has_requested_financial_tables(env, req_tables):
                return False
        path = self._entry_path(domain, symbol, **params)
        record = {
            "cached_date": self._today_fn(),
            "domain": domain,
            "symbol": symbol,
            "envelope": env,
        }
        _atomic_write_json(path, record)
        return True

    def load_many(
        self,
        domain: str,
        symbols: Sequence[str],
        **params: Any,
    ) -> dict[str, dict[str, Any]]:
        hits: dict[str, dict[str, Any]] = {}
        if domain in SKIP_DOMAINS:
            return hits
        for sym in symbols:
            hit = self.load(domain, sym, **params)
            if hit is not None:
                hits[sym] = hit
        return hits

    def save_many(
        self,
        domain: str,
        envelopes: dict[str, dict[str, Any]],
        **params: Any,
    ) -> int:
        if domain in SKIP_DOMAINS:
            return 0
        saved = 0
        for sym, env in envelopes.items():
            if self.save(domain, sym, env, **params):
                saved += 1
        return saved
