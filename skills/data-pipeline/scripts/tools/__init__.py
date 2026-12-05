"""Companion tools: verbatim quote verifier and consensus revision calculator."""

from __future__ import annotations

from tools.quote_verify import extract_quotes, normalize_for_quote, verify_quotes, verify_report_file
from tools.research_diff import compute_research_diff

__all__ = [
    "compute_research_diff",
    "extract_quotes",
    "normalize_for_quote",
    "verify_quotes",
    "verify_report_file",
]
