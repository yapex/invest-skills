"""Persistent atomic JSON cache for L1 original filing extraction results."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Optional

from core.io_utils import atomic_write_json


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    atomic_write_json(path, data, indent=None, trailing_newline=False)


class L1ParseCache:
    """File-fingerprint keyed cache for L1 filing parser outputs.

    Cache entries live under ``cache_dir / "l1_parsed"`` and are validated
    against ``(abs_path, mtime_ns, size, parser_version)`` on every load.
    """

    def __init__(self, cache_dir: Path | str) -> None:
        self.root = Path(cache_dir).expanduser() / "l1_parsed"

    def _entry_path(self, abs_path: str, parser_version: str) -> Path:
        raw_key = f"{abs_path}::{parser_version}".encode("utf-8")
        digest = hashlib.sha256(raw_key).hexdigest()[:32]
        return self.root / f"{digest}.json"

    @staticmethod
    def _fingerprint(path: Path | str) -> Optional[tuple[str, int, int]]:
        try:
            resolved = Path(path).resolve()
            st = resolved.stat()
        except OSError:
            return None
        return resolved.as_posix(), st.st_mtime_ns, st.st_size

    def load(self, path: Path | str, parser_version: str) -> Optional[dict[str, Any]]:
        """Return cached payload iff ``(abs_path, mtime_ns, size, parser_version)`` match."""
        fp = self._fingerprint(path)
        if fp is None:
            return None
        abs_path, mtime_ns, size = fp
        entry_path = self._entry_path(abs_path, parser_version)
        if not entry_path.is_file():
            return None
        try:
            raw = json.loads(entry_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(raw, dict):
            return None
        if (
            raw.get("abs_path") != abs_path
            or raw.get("mtime_ns") != mtime_ns
            or raw.get("size") != size
            or raw.get("parser_version") != parser_version
        ):
            return None
        payload = raw.get("payload")
        return payload if isinstance(payload, dict) else None

    def save(self, path: Path | str, parser_version: str, payload: dict[str, Any]) -> None:
        """Atomically persist parsed payload keyed by file fingerprint + parser_version."""
        fp = self._fingerprint(path)
        if fp is None:
            return
        abs_path, mtime_ns, size = fp
        entry_path = self._entry_path(abs_path, parser_version)
        record = {
            "abs_path": abs_path,
            "mtime_ns": mtime_ns,
            "size": size,
            "parser_version": parser_version,
            "payload": payload,
        }
        _atomic_write_json(entry_path, record)
