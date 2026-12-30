"""Invest-DB local store: append-only envelope log, atomic bundles/manifests, and read-only inventory."""

from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

from core.io_utils import atomic_write_json
from core.symbols import bare_code, canonical_symbol

SKIP_ARCHIVE_DOMAINS: frozenset[str] = frozenset({"transcript", "filings"})
INVENTORY_SUBDIRS: tuple[str, ...] = ("disclosures", "quotes", "snapshots", "bundles")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_json(path, payload, indent=2, trailing_newline=True)


def _period_key_candidates(period: str) -> set[str]:
    """Return normalized uppercase filename stem aliases for period lookup (e.g. FY2025 <-> 2025FY)."""
    tok = period.strip().upper()
    cands = {tok}
    if tok.startswith("FY") and len(tok) >= 6 and tok[2:6].isdigit():
        rest = tok[6:]
        cands.add(f"{tok[2:6]}{rest or 'FY'}")
    elif len(tok) >= 6 and tok[:4].isdigit() and tok[4:] in ("FY", "H1", "H2", "Q1", "Q2", "Q3", "Q4"):
        cands.add(f"FY{tok[:4]}" if tok[4:] == "FY" else f"FY{tok}")
    return cands


class InvestDbStore:
    """Manage invest-db envelope archives, bundles, manifests, and read-only inventory scans."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).expanduser()
        self._write_lock = threading.Lock()

    def _log_dir(self) -> Path:
        return self.root / "envelope_log"

    def archive_envelope(self, env: dict[str, Any]) -> bool:
        """Append envelope to {root}/envelope_log/YYYY-MM.jsonl.

        Skips transcript/filings domains. Never raises on I/O error; logs warning to stderr instead.
        """
        if not isinstance(env, dict):
            return False
        if env.get("domain") in SKIP_ARCHIVE_DOMAINS:
            return False

        now = datetime.now(timezone.utc)
        month_file = self._log_dir() / f"{now.strftime('%Y-%m')}.jsonl"
        record = dict(env)
        record.setdefault("_archived_at", now.strftime("%Y-%m-%dT%H:%M:%SZ"))
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"

        try:
            with self._write_lock:
                month_file.parent.mkdir(parents=True, exist_ok=True)
                with open(month_file, "a", encoding="utf-8") as fh:
                    if fcntl is not None:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                    try:
                        fh.write(line)
                        fh.flush()
                    finally:
                        if fcntl is not None:
                            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            return True
        except OSError as exc:
            print(
                f"[invest-db] WARNING: failed to archive envelope to {month_file}: {exc}",
                file=sys.stderr,
            )
            return False

    def query_envelopes(
        self,
        *,
        symbol: Optional[str] = None,
        domain: Optional[str] = None,
        date: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Query archived envelopes filtered by optional symbol, domain, and date prefix."""
        log_dir = self._log_dir()
        if not log_dir.is_dir():
            return []

        target_symbol: Optional[str] = None
        if symbol is not None and symbol.strip():
            try:
                target_symbol = canonical_symbol(symbol)
            except ValueError:
                target_symbol = symbol.strip()

        date_str = date.strip() if date is not None and date.strip() else None

        files = sorted(log_dir.glob("*.jsonl"))
        if date_str and len(date_str) >= 7:
            month_prefix = date_str[:7]
            matching_files = [f for f in files if f.stem == month_prefix]
            if matching_files:
                files = matching_files

        results: list[dict[str, Any]] = []
        for path in files:
            try:
                content = path.read_text(encoding="utf-8")
            except OSError:
                continue
            for raw_line in content.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(rec, dict):
                    continue
                if domain is not None and rec.get("domain") != domain:
                    continue
                if target_symbol is not None:
                    rec_sym = rec.get("symbol")
                    if not isinstance(rec_sym, str):
                        continue
                    try:
                        rec_canon = canonical_symbol(rec_sym)
                    except ValueError:
                        rec_canon = rec_sym
                    if rec_canon != target_symbol:
                        continue
                if date_str is not None:
                    as_of = str(rec.get("as_of") or "")
                    archived_at = str(rec.get("_archived_at") or "")
                    if not (as_of.startswith(date_str) or archived_at.startswith(date_str)):
                        continue
                results.append(rec)
        return results

    def _company_code(self, symbol: str) -> str:
        return bare_code(canonical_symbol(symbol))

    def _company_dirs(self, symbol: str) -> list[Path]:
        canon = canonical_symbol(symbol)
        code = bare_code(canon)
        dirs = [self.root / code]
        if canon != code:
            dirs.append(self.root / canon)
        return dirs

    def find_disclosure_files(self, symbol: str) -> list[Path]:
        """Read-only discovery of disclosure JSON files under bare-code and canonical company dirs."""
        seen: set[Path] = set()
        found: list[Path] = []
        for base in self._company_dirs(symbol):
            target = base / "disclosures"
            if not target.is_dir():
                continue
            for p in sorted(target.rglob("*.json")):
                if not p.is_file() or p.name.startswith("."):
                    continue
                resolved = p.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    found.append(p)
        found.sort(key=lambda p: (p.name, str(p)))
        return found

    def save_bundle(self, symbol: str, period: str, bundle: dict[str, Any]) -> Path:
        """Atomically write {root}/{code}/bundles/{period}.json."""
        code = self._company_code(symbol)
        dst = self.root / code / "bundles" / f"{period}.json"
        _atomic_write_json(dst, bundle)
        return dst

    def save_manifest(self, symbol: str, period: str, manifest: dict[str, Any]) -> Path:
        """Atomically write {root}/{code}/bundles/{period}_manifest.json."""
        code = self._company_code(symbol)
        dst = self.root / code / "bundles" / f"{period}_manifest.json"
        _atomic_write_json(dst, manifest)
        return dst

    def find_latest_bundle(
        self,
        symbol: str,
        period: Optional[str] = None,
    ) -> Optional[tuple[Path, Optional[Path]]]:
        """Locate an existing bundle (and companion manifest if present) under {root}/{code}/bundles/.

        Skips `*_manifest.json` and hidden temp files. When `period` is provided, matches exact
        or normalized period stems (e.g. `FY2025` / `2025FY`); otherwise picks the most recently
        modified bundle file.
        """
        code = self._company_code(symbol)
        bundles_dir = self.root / code / "bundles"
        if not bundles_dir.is_dir():
            return None

        candidates = [
            p
            for p in bundles_dir.iterdir()
            if p.is_file()
            and p.suffix == ".json"
            and not p.name.endswith("_manifest.json")
            and not p.name.startswith(".")
        ]
        if not candidates:
            return None

        chosen: Optional[Path] = None
        if period is not None and period.strip():
            raw_period = period.strip()
            exact = [p for p in candidates if p.stem == raw_period]
            if exact:
                chosen = exact[0]
            else:
                aliases = _period_key_candidates(raw_period)
                matched = [p for p in candidates if p.stem.upper() in aliases]
                if matched:
                    matched.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
                    chosen = matched[0]
        else:
            candidates.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
            chosen = candidates[0]

        if chosen is None:
            return None
        cand_manifest = chosen.with_name(f"{chosen.stem}_manifest.json")
        return chosen, (cand_manifest if cand_manifest.is_file() else None)

    def read_inventory(self, symbol: str) -> dict[str, list[str]]:
        """Read-only scan merging {root}/{code} and {root}/{canonical_symbol} subdirs."""
        bases = self._company_dirs(symbol)
        inventory: dict[str, list[str]] = {}
        for subdir in INVENTORY_SUBDIRS:
            rel_set: set[str] = set()
            for base in bases:
                target = base / subdir
                if not target.is_dir():
                    continue
                for p in target.rglob("*"):
                    if p.is_file():
                        rel_set.add(p.relative_to(target).as_posix())
            inventory[subdir] = sorted(rel_set)
        return inventory
