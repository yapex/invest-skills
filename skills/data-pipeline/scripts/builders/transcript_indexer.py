"""Transcript section indexer (L1.5): scan local transcripts and locate Prepared Remarks / Q&A lines."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from core.symbols import canonical_symbol
from providers.transcript import inspect_transcript_quality
from storage.ir_materials import IrMaterialsStore

_INDEXABLE_EXTS = frozenset({".md", ".txt"})

_SOURCE_LINE_RE = re.compile(r"^\s*(?:来源|來源|source)\s*[:：]\s*(.+?)\s*$", re.IGNORECASE)
_META_LINE_RE = re.compile(
    r"^\s*(?:#.*|(?:来源|來源|拉取日|拉取|抓取|日期|时间|层级|層級|source|fetched|date|url|tier)\s*[:：].*|[-=*_]{3,})\s*$",
    re.IGNORECASE,
)

_CN_Q_MAP: dict[str, str] = {
    "一": "1",
    "二": "2",
    "三": "3",
    "四": "4",
    "1": "1",
    "2": "2",
    "3": "3",
    "4": "4",
}

_PREPARED_REMARKS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bprepared\s+remarks\b", re.IGNORECASE),
    re.compile(r"\bmanagement\s+(?:remarks|discussion|commentary|presentation)\b", re.IGNORECASE),
    re.compile(r"\bopening\s+remarks\b", re.IGNORECASE),
    re.compile(r"\bexecutive\s+remarks\b", re.IGNORECASE),
    re.compile(r"^\s*(?:[#*>\-\s]*)presentation\s*$", re.IGNORECASE),
    re.compile(r"管理[层層](?:发言|發言|陈述|陳述|汇报|匯報|讲话|講話)"),
    re.compile(r"(?:业绩|業績|经营|經營)(?:介绍|介紹|回顾|回顧|说明(?!会|會)|說明(?!会|會)|汇报|匯報|概览|概覽)"),
    re.compile(r"(?:开场|開場)(?:致辞|致辭|白|发言|發言)"),
)

_QA_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bquestions?[\s\-]+(?:&|and)[\s\-]+answers?\b", re.IGNORECASE),
    re.compile(r"(?:^|[^A-Za-z0-9])Q\s*&\s*A(?:$|[^A-Za-z0-9])", re.IGNORECASE),
    re.compile(r"问答环节|問答環節"),
    re.compile(r"交流环节|交流環節"),
    re.compile(r"提问环节|提問環節"),
    re.compile(r"(?:投资者|投資者|分析师|分析師|现场|現場|线上|線上)(?:问答|問答|提问|提問|交流)"),
    re.compile(r"互动交流|互動交流|问答交流|問答交流"),
)


def _extract_period_key(text_head: str, filename: str = "") -> Optional[str]:
    """Extract canonical FY period key (e.g. FY2025Q3, FY2025H1, FY2025) from filename or text head."""
    for hay in (filename, text_head):
        if not hay:
            continue
        # FY2025Q3 / 2025Q3 / 2025-Q3 / 2025_Q3
        m = re.search(r"(?:^|[^A-Za-z0-9])(?:FY)?(20\d{2})\s*[-_/]?\s*Q([1-4])(?:$|[^0-9])", hay, re.IGNORECASE)
        if m:
            return f"FY{m.group(1)}Q{m.group(2)}"

        # Q3 2025 / Q3 FY2025 / Q3_2025
        m = re.search(r"(?:^|[^A-Za-z0-9])Q([1-4])\s*[-_,/]?\s*(?:FY)?(20\d{2})(?:$|[^0-9])", hay, re.IGNORECASE)
        if m:
            return f"FY{m.group(2)}Q{m.group(1)}"

        # FY2025H1 / 2025H1 / 2025_H1
        m = re.search(r"(?:^|[^A-Za-z0-9])(?:FY)?(20\d{2})\s*[-_/]?\s*H([12])(?:$|[^0-9])", hay, re.IGNORECASE)
        if m:
            return f"FY{m.group(1)}H{m.group(2)}"

        # H1 2025 / H1 FY2025
        m = re.search(r"(?:^|[^A-Za-z0-9])H([12])\s*[-_,/]?\s*(?:FY)?(20\d{2})(?:$|[^0-9])", hay, re.IGNORECASE)
        if m:
            return f"FY{m.group(2)}H{m.group(1)}"

        # 2025FY / FY2025
        m = re.search(r"(?:^|[^A-Za-z0-9])(20\d{2})\s*[-_/]?\s*FY(?:$|[^A-Za-z0-9])", hay, re.IGNORECASE)
        if m:
            return f"FY{m.group(1)}"
        m = re.search(r"(?:^|[^A-Za-z0-9])FY\s*[-_/]?(20\d{2})(?:$|[^0-9])", hay, re.IGNORECASE)
        if m:
            return f"FY{m.group(1)}"

        # Chinese: 2025年第三季度 / 2025年三季报
        m = re.search(r"(20\d{2})\s*年\s*第?([一二三四1-4])\s*季", hay)
        if m:
            return f"FY{m.group(1)}Q{_CN_Q_MAP[m.group(2)]}"

        # Chinese: 2025年半年度 / 2025年中期
        m = re.search(r"(20\d{2})\s*年\s*(?:半年度|中期)", hay)
        if m:
            return f"FY{m.group(1)}H1"

        # Chinese: 2025年度 / 2025年报
        m = re.search(r"(20\d{2})\s*年(?:度|报|報)", hay)
        if m:
            return f"FY{m.group(1)}"
    return None


def _is_heading_like(line: str) -> bool:
    """Return True if a line looks like a section heading rather than a long prose paragraph."""
    stripped = line.strip()
    if not stripped:
        return False
    # Strip common Markdown heading / bold / list decorations
    cleaned = re.sub(r"^[#*>\-\s]+", "", stripped)
    cleaned = re.sub(r"[#*_\s]+$", "", cleaned)
    return 0 < len(cleaned) <= 100


def _scan_transcript_file(path: Path, ir_root: Path) -> dict[str, Any]:
    try:
        rel_file = path.relative_to(ir_root).as_posix()
    except ValueError:
        rel_file = path.name

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {
            "file": rel_file,
            "period": _extract_period_key("", path.stem),
            "source": None,
            "line_count": 0,
            "prepared_remarks_line": None,
            "qa_start_line": None,
            "valid": False,
            "invalid_reason": "unreadable_file",
        }

    lines = text.splitlines()
    line_count = len(lines)

    # Extract header source (within first 25 lines)
    source: Optional[str] = None
    for raw in lines[:25]:
        m = _SOURCE_LINE_RE.match(raw)
        if m:
            source = m.group(1).strip()
            break

    head_text = "\n".join(lines[:30])
    period = _extract_period_key(head_text, path.stem)

    is_valid, invalid_reason = inspect_transcript_quality(text, source=source or "")
    if not is_valid:
        return {
            "file": rel_file,
            "period": period,
            "source": source,
            "line_count": line_count,
            "prepared_remarks_line": None,
            "qa_start_line": None,
            "valid": False,
            "invalid_reason": invalid_reason,
        }

    prepared_line: Optional[int] = None
    qa_line: Optional[int] = None
    first_body_line: Optional[int] = None

    for idx, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not stripped:
            continue

        if first_body_line is None and not _META_LINE_RE.match(raw):
            first_body_line = idx

        if not _is_heading_like(raw):
            continue

        if qa_line is None and any(pat.search(stripped) for pat in _QA_PATTERNS):
            qa_line = idx
            continue

        if prepared_line is None and any(pat.search(stripped) for pat in _PREPARED_REMARKS_PATTERNS):
            prepared_line = idx

    # If no explicit Prepared Remarks heading was found, fall back to the first non-metadata
    # body line (provided it precedes Q&A).
    if prepared_line is None and first_body_line is not None:
        if qa_line is None or first_body_line < qa_line:
            prepared_line = first_body_line

    return {
        "file": rel_file,
        "period": period,
        "source": source,
        "line_count": line_count,
        "prepared_remarks_line": prepared_line,
        "qa_start_line": qa_line,
        "valid": True,
    }


def index_transcripts(ir_store: IrMaterialsStore, symbol: str) -> list[dict[str, Any]]:
    """Scan ``{ir_root}/{code}/transcripts/`` for ``.md`` / ``.txt`` transcripts and return section index."""
    canon = canonical_symbol(symbol)
    files = ir_store.find_transcripts(canon)
    entries: list[dict[str, Any]] = []
    for path in files:
        if path.suffix.lower() not in _INDEXABLE_EXTS:
            continue
        entries.append(_scan_transcript_file(path, ir_store.root))
    return entries
