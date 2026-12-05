"""Verbatim quote verifier for investment reports against local IR filings and invest-db sources."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

from builders._shared import load_textnorm
from core.config import PipelineConfig, load_config
from core.symbols import bare_code, canonical_symbol

_QUOTE_RE = re.compile(r"「([^「」]+)」|“([^“”]+)”")
_ELLIPSIS_RE = re.compile(r"(?:\.{3,}|…{1,2}|……)")
_PUNCT_STRIP_RE = re.compile(r"[\s\u3000，。、；：！？,.!?;:\-\—–\(\)（）\[\]【】《》<>\"'‘’`~·]+")
_SOURCE_EXTS = frozenset({".txt", ".md", ".json"})


def normalize_for_quote(text: str) -> str:
    """Normalize text for layout-independent verbatim comparison: to_simplified + NFKC + strip whitespace/punct."""
    tn = load_textnorm()
    s = tn.nfkc(tn.to_simplified(text)).lower()
    return _PUNCT_STRIP_RE.sub("", s)


def extract_quotes(report_text: str, *, min_len: int = 6) -> list[tuple[int, str]]:
    """Extract (line_number, quote_text) pairs delimited by 「」 or “” with normalized length >= min_len."""
    results: list[tuple[int, str]] = []
    for line_no, line in enumerate(report_text.splitlines(), start=1):
        for m in _QUOTE_RE.finditer(line):
            raw = (m.group(1) or m.group(2) or "").strip()
            if len(normalize_for_quote(raw)) >= min_len:
                results.append((line_no, raw))
    return results


@dataclass
class QuoteMatchResult:
    line: int
    quote: str
    matched: bool
    source_file: Optional[str] = None
    best_hint: Optional[str] = None
    best_similarity: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "quote": self.quote,
            "matched": self.matched,
            "source_file": self.source_file,
            "best_hint": self.best_hint,
            "best_similarity": round(self.best_similarity, 4),
        }


def _ordered_segments_match(segments: Sequence[str], haystack: str) -> bool:
    pos = 0
    for seg in segments:
        if not seg:
            continue
        idx = haystack.find(seg, pos)
        if idx < 0:
            return False
        pos = idx + len(seg)
    return True


def _collect_source_files(
    sources: Optional[Sequence[Path | str]] = None,
    *,
    config: Optional[PipelineConfig] = None,
    symbol: Optional[str] = None,
) -> list[Path]:
    roots: list[Path] = []
    if sources:
        roots = [Path(s).expanduser() for s in sources]
    else:
        cfg = config or load_config()
        if symbol:
            canon = canonical_symbol(symbol)
            code = bare_code(canon)
            for base in (cfg.ir_root, cfg.db_root):
                for sub in (base / code, base / canon):
                    if sub.exists():
                        roots.append(sub)
        else:
            roots = [cfg.ir_root, cfg.db_root]

    files: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        if root.is_file():
            if root not in seen:
                seen.add(root)
                files.append(root)
        elif root.is_dir():
            for p in sorted(root.rglob("*")):
                if p.is_file() and p.suffix.lower() in _SOURCE_EXTS and p not in seen:
                    seen.add(p)
                    files.append(p)
    return files


def _best_line_hint(
    norm_quote: str,
    raw_sources: Sequence[tuple[str, str]],
) -> tuple[Optional[str], float]:
    best_ratio = 0.0
    best_text: Optional[str] = None
    for fname, raw_text in raw_sources:
        for line in raw_text.splitlines():
            stripped = line.strip()
            if len(stripped) < 4:
                continue
            norm_line = normalize_for_quote(stripped)
            if not norm_line:
                continue
            ratio = difflib.SequenceMatcher(None, norm_quote, norm_line).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_text = f"{fname}: {stripped[:100]}"
    return best_text, best_ratio


def verify_quotes(
    report_text: str,
    *,
    sources: Optional[Sequence[Path | str]] = None,
    config: Optional[PipelineConfig] = None,
    symbol: Optional[str] = None,
    min_len: int = 6,
) -> dict[str, Any]:
    """Verify all quotes in report_text against source files.

    Returns summary dict with passed, total, matched_count, failed_count, results, and source_files.
    """
    quotes = extract_quotes(report_text, min_len=min_len)
    src_files = _collect_source_files(sources, config=config, symbol=symbol)

    loaded_norm: list[tuple[str, str]] = []
    loaded_raw: list[tuple[str, str]] = []
    for p in src_files:
        try:
            raw = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        loaded_raw.append((p.name, raw))
        loaded_norm.append((p.name, normalize_for_quote(raw)))

    results: list[QuoteMatchResult] = []
    for line_no, quote in quotes:
        raw_parts = _ELLIPSIS_RE.split(quote)
        norm_parts = [normalize_for_quote(part) for part in raw_parts if normalize_for_quote(part)]
        if not norm_parts:
            continue

        hit_file: Optional[str] = None
        for fname, norm_text in loaded_norm:
            if _ordered_segments_match(norm_parts, norm_text):
                hit_file = fname
                break

        if hit_file is not None:
            results.append(
                QuoteMatchResult(
                    line=line_no,
                    quote=quote,
                    matched=True,
                    source_file=hit_file,
                    best_similarity=1.0,
                )
            )
        else:
            joined = "".join(norm_parts)
            hint, sim = _best_line_hint(joined, loaded_raw)
            results.append(
                QuoteMatchResult(
                    line=line_no,
                    quote=quote,
                    matched=False,
                    source_file=None,
                    best_hint=hint,
                    best_similarity=sim,
                )
            )

    matched_count = sum(1 for r in results if r.matched)
    failed_count = len(results) - matched_count
    return {
        "passed": failed_count == 0,
        "total": len(results),
        "matched_count": matched_count,
        "failed_count": failed_count,
        "source_count": len(src_files),
        "results": [r.to_dict() for r in results],
    }


def verify_report_file(
    report_path: Path | str,
    *,
    sources: Optional[Sequence[Path | str]] = None,
    config: Optional[PipelineConfig] = None,
    symbol: Optional[str] = None,
    min_len: int = 6,
) -> dict[str, Any]:
    text = Path(report_path).read_text(encoding="utf-8")
    return verify_quotes(
        text,
        sources=sources,
        config=config,
        symbol=symbol,
        min_len=min_len,
    )
