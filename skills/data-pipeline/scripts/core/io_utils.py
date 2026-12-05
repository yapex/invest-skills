"""Shared atomic file writes and safe path-token validation utilities."""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Optional

_SAFE_PERIOD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def sanitize_period_token(period: Optional[str]) -> str:
    """Validate and normalize a period token used in file names.

    Rejects empty strings, path separators, leading dots, and '..' segments.
    """
    token = (period or "").strip()
    if not token or ".." in token or not _SAFE_PERIOD_RE.fullmatch(token):
        raise ValueError(f"Invalid period token: {period!r}")
    return token


def _tmp_sibling(path: Path) -> Path:
    suffix = f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}"
    return path.parent / suffix


def atomic_write_bytes(path: Path, data: bytes, *, fsync: bool = True) -> None:
    """Atomically write bytes via sibling temp file + optional fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = _tmp_sibling(path)
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(data)
            fh.flush()
            if fsync:
                os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def atomic_write_text(
    path: Path,
    text: str,
    *,
    encoding: str = "utf-8",
    fsync: bool = True,
    newline: Optional[str] = None,
) -> None:
    """Atomically write UTF-8 text via sibling temp file + optional fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = _tmp_sibling(path)
    try:
        with open(tmp_path, "w", encoding=encoding, newline=newline) as fh:
            fh.write(text)
            fh.flush()
            if fsync:
                os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def atomic_write_json(
    path: Path,
    payload: Any,
    *,
    indent: Optional[int] = 2,
    trailing_newline: bool = True,
    fsync: bool = True,
) -> None:
    """Atomically serialize JSON payload and write via atomic_write_text."""
    if indent is None:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(payload, ensure_ascii=False, indent=indent)
    if trailing_newline:
        text += "\n"
    atomic_write_text(path, text, fsync=fsync, newline="\n")
