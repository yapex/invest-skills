#!/usr/bin/env python3
"""Business-agnostic L1/L1.5 dossier compiler core (pure Python 3.10+ stdlib).

Extracts high-density L1 filing windows, note index maps, announcement titles,
nav-cleaned L1.5 transcripts with exact line numbers, quantitative anomaly triggers,
offline peer comparisons, and bounded 1-round evidence escalations.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bundle_io  # noqa: E402

_DUP_FILING_RE = re.compile(
    r"^([A-Za-z0-9._-]+?)_.*_(\d{4}(?:-\d{2}-\d{2})?)_(10q|an|hb|q[1-4]|ir|ar)\.(txt|html|htm|pdf)$",
    re.IGNORECASE,
)

_TRANSCRIPT_START_RE = re.compile(
    r"^\s*(?:[#*>\-\s]*)(?:"
    r"prepared\s+remarks"
    r"|(?:call|corporate|company)\s+participants"
    r"|presentation\b"
    r"|operator\s*[:：]"
    r"|good\s+(?:morning|afternoon|evening)"
    r"|questions?\s*(?:&|and)\s*answers?"
    r"|Q\s*&\s*A\b"
    r"|管理[层層](?:发言|發言|陈述|陳述)"
    r"|(?:业绩|業績)(?:介绍|介紹|说明|說明)"
    r")",
    re.IGNORECASE,
)
_NAV_NOISE_RE = re.compile(
    r"(?:oops,\s*something\s+went\s+wrong|trending\s+tickers|finance\.yahoo\.com|skip\s+to\s+(?:navigation|main)|^\s*\*\s*\[[^\]]+\]\(https?://)",
    re.IGNORECASE,
)
_FOOTER_NOISE_RE = re.compile(
    r"^\s*(?:[#*>\-\s]*)(?:related\s+quotes|recommended\s+stories|terms\s+and\s+privacy\s+policy|copyright\s*©|advertisement)\b",
    re.IGNORECASE,
)

_L0_RISK_KW_RE = re.compile(
    r"留置|立案|处罚|处分|问询|监管函|警示函|辞职|免职|停职|更换会计师|改聘|"
    r"质押|冻结|诉讼|仲裁|担保|调价|回购|分红|派息|减值|重述|"
    r"离任|高管|变更|会计估计|会计政策|迟报|延期披露|重大诉讼|非标准|保留意见|无法表示|否定意见|"
    r"(?<![A-Za-z0-9])(?-i:\*?ST)(?![A-Za-z])|退市|"
    r"auditor|investigation|subpoena|restatement|resign|buyback|"
    r"(?-i:\bSEC\b)|comment\s+letter|NT\s+10-[KQ]|late\s+filing|lawsuit|class\s+action|short\s+seller|material\s+weakness|going\s+concern|delist|whistleblower",
    re.IGNORECASE,
)

_NOTE_HEADING_PATTERNS: dict[str, re.Pattern[str]] = {
    "us": re.compile(
        r"^(?:#+\s*)?(?:"
        r"Item\s+\d+[A-Za-z]?(?:\.|:|\s|$)"
        r"|Note\s+\d+(?:\.|:|\s|$)"
        r"|Consolidated\s+Statements?\s+of\s+(?:Income|Operations|Earnings|Balance|Cash\s+Flows)"
        r"|Consolidated\s+Balance\s+Sheets?"
        r"|Report\s+of\s+Independent\s+Registered"
        r"|Management['’]s\s+Discussion"
        r"|(?:Acquisitions?|Business\s+Combinations|Divestitures?|Discontinued\s+Operations|Goodwill|Debt|Stockholders['’]?\s+Equity|Executive\s+Compensation)"
        r")",
        re.IGNORECASE,
    ),
    "hk": re.compile(
        r"^(?:#+\s*)?(?:"
        r"附[註注]\s*\d+"
        r"|Note\s+\d+"
        r"|分部[資资]料"
        r"|綜合(?:損益表|收益表|資產負債表|財務狀況表|現金流量表)"
        r"|独立核数师报告|獨立核數師報告"
        r"|管理層討論與分析|管理层讨论与分析"
        r"|承擔及或然負債|承担及或然负债"
        r"|(?:收購|出售|商譽|借貸|股息|股份購回|股份獎勵)"
        r")",
        re.IGNORECASE,
    ),
    "cn": re.compile(
        r"^(?:#+\s*)?(?:"
        r"第[一二三四五六七八九十百]+[节章]\s*"
        r"|合并(?:资产负债表|利润表|现金流量表)"
        r"|审计报告"
        r"|管理层讨论与分析"
        r"|分部(?:信息|报告)|主营业务分行业"
        r"|重大事项|承诺及或有事项|股权质押"
        r"|(?:收购|出售资产|重大资产重组|商誉|利润分配|股份回购|股权激励)"
        r")",
        re.IGNORECASE,
    ),
}

_LONGITUDINAL_CATEGORIES = frozenset({"ma_divestiture", "capital_allocation", "strategy_candor"})

_WINDOW_ANCHORS: dict[str, tuple[tuple[str, re.Pattern[str], int], ...]] = {
    "us": (
        ("income_opex", re.compile(r"Consolidated\s+Statements?\s+of\s+Income|Sales\s+and\s+marketing|General\s+and\s+administrative|Other\s+income\s*\(\s*expense\s*\)", re.I), 26),
        ("cashflow_capital", re.compile(r"Consolidated\s+Statements?\s+of\s+Cash\s+Flows|Share-based\s+compensation|Repurchases?\s+of\s+(?:common\s+)?stock|Purchases?\s+of\s+property\s+and\s+equipment", re.I), 26),
        ("segments", re.compile(r"(?:Note\s+\d+[^\n]{0,40}Segment|Segment\s+Reporting|Google\s+Services|Cloud\s+operating|Revenue\s+by\s+(?:segment|product|geography))", re.I), 24),
        ("rpo_backlog", re.compile(r"remaining\s+performance\s+obligations|backlog|deferred\s+revenue|unearned\s+revenue", re.I), 18),
        ("commitments", re.compile(r"Commitments\s+and\s+Contingencies|Unconditional\s+purchase\s+obligations|Operating\s+lease\s+liabilities|purchase\s+commitments", re.I), 22),
        ("audit_governance", re.compile(r"Report\s+of\s+Independent\s+Registered|Unqualified\s+opinion|Ernst\s*&\s*Young|Deloitte|PwC|KPMG|PricewaterhouseCoopers", re.I), 16),
        ("ma_divestiture", re.compile(r"Business\s+Combinations|Acquisitions?\s+and\s+(?:Divestitures|Dispositions)|Divestiture|Discontinued\s+Operations|Goodwill\s+and\s+(?:Intangible|Impairment)|spin-?off|acquisition\s+of\b|merger\s+with\b", re.I), 22),
        ("capital_allocation", re.compile(r"capital\s+allocation|share\s+repurchase\s+program|repurchase\s+authorization|dividend\s+policy|leverage\s+target|debt\s+repayment|credit\s+rating\s+target|return\s+of\s+capital", re.I), 20),
        ("strategy_candor", re.compile(r"strategic\s+(?:priorities|initiatives|objectives|pivot|shift)|long-term\s+(?:targets?|financial\s+framework)|restructuring\s+(?:charges?|plan)|impairment\s+(?:charges?|of\s+goodwill)|headwinds?|challenges?\s+faced|discontinued|realigned", re.I), 22),
    ),
    "hk": (
        ("income_opex", re.compile(r"綜合(?:損益表|收益表)|營業額|毛利|銷售及市場推廣開支|一般及行政開支|其他收益", re.I), 26),
        ("cashflow_capital", re.compile(r"綜合現金流量表|購置物業、廠房及設備|資本開支|購回股份|股息|以股份為基礎", re.I), 26),
        ("segments", re.compile(r"分部[資资]料|可報告分部|按業務劃分|Segment\s+(?:information|reporting)", re.I), 24),
        ("rpo_backlog", re.compile(r"合約負債|合同负债|遞延收入|递延收益|履約義務", re.I), 18),
        ("commitments", re.compile(r"資本承擔|承擔及或然負債|資產抵押|租賃負債|或有負債", re.I), 20),
        ("audit_governance", re.compile(r"獨立核數師報告|独立核数师报告|無保留意見|审计数师|羅兵咸|安永|畢馬威|德勤", re.I), 16),
        ("ma_divestiture", re.compile(r"業務合併|業務收購|出售附屬|視作出售|商譽減值|終止經營|分拆上市", re.I), 22),
        ("capital_allocation", re.compile(r"資本配置|資本管理|股份購回|回購授權|派息政策|淨負債比率|槓桿目標", re.I), 20),
        ("strategy_candor", re.compile(r"戰略調整|戰略轉型|戰略目標|重組費用|減值虧損|撤出|業務調整|面臨挑戰|反思|不及預期|主席報告|行政總裁", re.I), 22),
    ),
    "cn": (
        ("income_opex", re.compile(r"合并利润表|营业收入|营业成本|销售费用|管理费用|研发费用|非经常性损益", re.I), 26),
        ("cashflow_capital", re.compile(r"合并现金流量表|购建固定资产、无形资产|分配股利、利润或偿付利息|吸收存款|拆出资金|回购股份", re.I), 26),
        ("segments", re.compile(r"主营业务分行业|分产品|分地区|分部信息|分部报告|经销商", re.I), 24),
        ("rpo_backlog", re.compile(r"合同负债|预收款项|在建工程|存货跌价|应收账款账龄", re.I), 20),
        ("commitments", re.compile(r"重大承诺|或有事项|对外担保|关联方交易|受限资产|资产抵押", re.I), 20),
        ("audit_governance", re.compile(r"审计报告|标准无保留意见|股权质押|独立董事|控股股东|立案|留置|会计师事务所", re.I), 18),
        ("ma_divestiture", re.compile(r"企业合并|非同一控制|重大资产重组|资产收购|出售股权|剥离|商誉减值|终止经营", re.I), 22),
        ("capital_allocation", re.compile(r"资本配置|股东回报规划|利润分配预案|回购注销|股份回购方案|资产负债率目标|举债", re.I), 20),
        ("strategy_candor", re.compile(r"战略调整|战略转型|经营目标|计划达成情况|董事长致辞|致股东|资产减值|退出|关停|坦承|反思|低于预期|挑战", re.I), 22),
    ),
}

_CN_Q_MAP: dict[str, str] = {"一": "1", "二": "2", "三": "3", "四": "4", "1": "1", "2": "2", "3": "3", "4": "4"}

_PERIOD_PATTERNS: tuple[tuple[re.Pattern[str], Any], ...] = (
    (re.compile(r"\b(?:FY)?(20\d{2})\s*[-_/]?\s*Q([1-4])\b", re.I), lambda m: f"FY{m.group(1)}Q{m.group(2)}"),
    (re.compile(r"\bQ([1-4])\s*[-_,/]?\s*(?:FY)?(20\d{2})\b", re.I), lambda m: f"FY{m.group(2)}Q{m.group(1)}"),
    (re.compile(r"\b([1-4])Q(20\d{2}|\d{2})\b", re.I), lambda m: "FY%sQ%s" % (m.group(2) if len(m.group(2)) == 4 else "20" + m.group(2), m.group(1))),
    (re.compile(r"(20\d{2})\s*年\s*第?([一二三四1-4])\s*季"), lambda m: f"FY{m.group(1)}Q{_CN_Q_MAP.get(m.group(2), m.group(2))}"),
    (re.compile(r"(20\d{2})\s*年\s*(?:半年度|中期)"), lambda m: f"FY{m.group(1)}H1"),
    (re.compile(r"\b(?:FY)?(20\d{2})\s*[-_/]?\s*H([12])\b", re.I), lambda m: f"FY{m.group(1)}H{m.group(2)}"),
    (re.compile(r"\b(?:FY|Full\s+Year)\s*(20\d{2})\b", re.I), lambda m: f"FY{m.group(1)}"),
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def compute_cache_key(
    bundle_path: Path,
    period: str,
    materials_dir: Optional[Path],
    rings: Sequence[str],
    peers: Sequence[Path] = (),
    extra_sig: str = "",
) -> str:
    """Compute stable cache key across bundle, target period, materials inventory, rings, peers, and extra options."""
    bundle_hash = _sha256_file(bundle_path)
    mat_sig = "none"
    if materials_dir and materials_dir.is_dir():
        entries = []
        for p in sorted(materials_dir.rglob("*")):
            if p.is_file() and not p.name.startswith("."):
                st = p.stat()
                entries.append(f"{p.relative_to(materials_dir).as_posix()}:{st.st_size}:{int(st.st_mtime)}")
        mat_sig = hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest()[:16]
    peer_sig = ",".join(_sha256_file(p)[:12] for p in peers if p.is_file()) or "none"
    raw = f"{bundle_hash}|{period}|{mat_sig}|{','.join(sorted(rings))}|{peer_sig}|{extra_sig}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _cleanliness_score(path: Path) -> tuple[int, int, int, str]:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            head = [f.readline() for _ in range(8)]
        l1 = len(head[0].rstrip("\r\n")) if head else 0
        mx = max((len(x.rstrip("\r\n")) for x in head), default=0)
        return (1 if l1 >= 5000 else 0, 1 if mx >= 5000 else 0, l1, path.name)
    except OSError:
        return (2, 2, 10**9, path.name)


def deduplicate_filings(paths: Sequence[Path]) -> list[Path]:
    """Deduplicate same-(ticker, stamp, kind, ext) filings, choosing cleanest version."""
    grouped: dict[tuple[str, str, str, str], list[Path]] = {}
    passthrough: list[Path] = []
    for p in paths:
        m = _DUP_FILING_RE.match(p.name)
        if not m:
            passthrough.append(p)
            continue
        key = (m.group(1).upper(), m.group(2), m.group(3).lower(), m.group(4).lower())
        grouped.setdefault(key, []).append(p)
    out = list(passthrough)
    for cands in grouped.values():
        out.append(cands[0] if len(cands) == 1 else min(cands, key=_cleanliness_score))
    out.sort(key=lambda p: p.as_posix())
    return out


def _detect_period_from_text(text: str) -> Optional[str]:
    for rx, fmt in _PERIOD_PATTERNS:
        m = rx.search(text or "")
        if m:
            return fmt(m)
    return None


def clean_transcript_with_line_map(text: str) -> tuple[list[tuple[int, str]], int]:
    """Strip web navigation & footer noise from transcript while keeping exact 1-based original line numbers."""
    lines = text.splitlines()
    if not lines:
        return [], 0

    body_start = 0
    for idx, ln in enumerate(lines[:10]):
        if idx > 0 and not ln.strip():
            body_start = idx + 1
            break

    header_items = [(i + 1, lines[i]) for i in range(body_start)]
    body_items = [(i + 1, lines[i]) for i in range(body_start, len(lines))]

    start_pos: Optional[int] = None
    for pos, (_, ln) in enumerate(body_items):
        if _TRANSCRIPT_START_RE.search(ln):
            start_pos = pos
            break

    stripped_count = 0
    kept_title: list[tuple[int, str]] = []
    if start_pos is not None and start_pos > 0:
        lead_text = "\n".join(ln for _, ln in body_items[:start_pos])
        if start_pos >= 4 or _NAV_NOISE_RE.search(lead_text):
            for lineno, ln in body_items[:start_pos]:
                if ln.strip().lower().startswith("title:"):
                    kept_title.append((lineno, ln))
                else:
                    stripped_count += 1
            body_items = body_items[start_pos:]

    min_footer = max(2, int(len(body_items) * 0.4))
    for pos in range(min_footer, len(body_items)):
        if _FOOTER_NOISE_RE.search(body_items[pos][1]):
            stripped_count += len(body_items) - pos
            body_items = body_items[:pos]
            break

    result = header_items + kept_title + body_items
    if not result:
        return [(i + 1, ln) for i, ln in enumerate(lines)], 0
    return result, stripped_count


def _clip_line(line: str, limit: int = 320) -> str:
    s = line.strip()
    if len(s) <= limit:
        return s
    return s[:limit] + " ...[truncated]"


def _filing_year_desc_key(path: Path) -> tuple[int, int, int, str]:
    name = path.name.lower()
    m_date = re.search(r"(20\d{2})[-_](\d{2})[-_](\d{2})", name)
    if m_date:
        return (-int(m_date.group(1)), -int(m_date.group(2)), -int(m_date.group(3)), name)
    yrs = re.findall(r"(20\d{2})", name)
    yr_val = int(yrs[-1]) if yrs else 0
    if re.search(r"(?:^|[_\-\s.])(q4|10k|20f|an|ar)(?:$|[_\-\s.])|年报", name):
        month, day = 12, 31
    elif re.search(r"(?:^|[_\-\s.])q3(?:$|[_\-\s.])|三季", name):
        month, day = 9, 30
    elif re.search(r"(?:^|[_\-\s.])(q2|hb|ir|h1)(?:$|[_\-\s.])|中报|半年", name):
        month, day = 6, 30
    elif re.search(r"(?:^|[_\-\s.])q1(?:$|[_\-\s.])|一季", name):
        month, day = 3, 31
    else:
        month, day = 0, 0
    return (-yr_val, -month, -day, name)


def _is_interim_filing(path: Path) -> bool:
    name = path.name.lower()
    return any(tok in name for tok in ("_10q", "_q1", "_q2", "_q3", "_hb", "_ir", "季报", "中报", "半年报"))


def _is_annual_filing(path: Path) -> bool:
    name = path.name.lower()
    return any(tok in name for tok in ("_10k", "_20f", "_an", "_ar", "年报"))


def build_note_index(
    filing_paths: Sequence[Path],
    market: str,
    max_entries: int = 80,
) -> list[dict[str, Any]]:
    """Build compact TOC / Note index map prioritizing latest filings with per-file quotas."""
    mkt = (market or "cn").lower()
    pat = _NOTE_HEADING_PATTERNS.get(mkt, _NOTE_HEADING_PATTERNS["cn"])
    txt_files = [p for p in filing_paths if p.suffix.lower() == ".txt" and p.is_file()]
    interim_files = sorted([p for p in txt_files if _is_interim_filing(p)], key=_filing_year_desc_key)
    annual_files = sorted([p for p in txt_files if _is_annual_filing(p) and p not in interim_files], key=_filing_year_desc_key)
    other_files = sorted([p for p in txt_files if p not in interim_files and p not in annual_files], key=_filing_year_desc_key)

    ordered_files: list[Path] = []
    for p in interim_files[:1] + annual_files[:4] + interim_files[1:] + annual_files[4:] + other_files:
        if p not in ordered_files:
            ordered_files.append(p)

    per_file_cap = max(12, max_entries // max(1, min(len(ordered_files), 4)))
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for p in ordered_files:
        try:
            lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        file_hits = 0
        for lineno, raw in enumerate(lines, 1):
            s = raw.strip()
            if not s or len(s) > 140 or len(s) < 4:
                continue
            # Skip already-numbered `L123 ` prefix when matching headings
            clean_s = re.sub(r"^L\d+\s+", "", s)
            if pat.search(clean_s):
                key = (p.name, clean_s[:60].lower())
                if key in seen:
                    continue
                seen.add(key)
                items.append({"file": p.name, "line": lineno, "heading": clean_s[:100]})
                file_hits += 1
                if len(items) >= max_entries:
                    return items
                if file_hits >= per_file_cap:
                    break
    return items


def extract_announcements(
    manifest: Optional[dict[str, Any]],
    materials_dir: Optional[Path],
    max_items: int = 120,
) -> list[dict[str, Any]]:
    """Collect full report-period announcement titles from manifest events & notice files, tagging L0 signals."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add_notice(title: str, date_str: str = "", source: str = "manifest") -> None:
        t = str(title or "").strip()
        if not t or t in seen:
            return
        seen.add(t)
        flagged = bool(_L0_RISK_KW_RE.search(t))
        out.append({
            "title": t[:180],
            "date": str(date_str or "")[:10],
            "source": source,
            "l0_flagged": flagged,
        })

    if isinstance(manifest, dict):
        events = manifest.get("events") or {}
        if isinstance(events, dict):
            for key in ("notices", "risks"):
                for item in events.get(key) or []:
                    if isinstance(item, dict):
                        _add_notice(
                            item.get("title") or item.get("name") or item.get("summary") or "",
                            item.get("date") or item.get("publish_date") or "",
                            f"manifest.{key}",
                        )
                    elif isinstance(item, str):
                        _add_notice(item, "", f"manifest.{key}")

    if materials_dir and materials_dir.is_dir():
        for p in sorted(materials_dir.rglob("*")):
            if not p.is_file():
                continue
            if "_notice_" in p.name.lower() or "公告" in p.name:
                _add_notice(p.stem, "", "materials_file")

    # Prioritize L0-flagged titles first, and newest dates first within each bucket
    out.sort(key=lambda x: (x["date"] or "", x["title"]), reverse=True)
    out.sort(key=lambda x: 0 if x["l0_flagged"] else 1)
    return out[:max_items]


def extract_evidence_windows(
    filing_paths: Sequence[Path],
    market: str,
    budget_chars: int = 20000,
) -> list[dict[str, Any]]:
    """Extract budgeted L1 filing windows across newest interim + up to 4 historical annual filings."""
    mkt = (market or "cn").lower()
    anchors = _WINDOW_ANCHORS.get(mkt, _WINDOW_ANCHORS["cn"])
    txt_files = [p for p in filing_paths if p.suffix.lower() == ".txt" and p.is_file()]
    interim_files = sorted([p for p in txt_files if _is_interim_filing(p)], key=_filing_year_desc_key)
    annual_files = sorted([p for p in txt_files if _is_annual_filing(p) and p not in interim_files], key=_filing_year_desc_key)
    other_files = sorted([p for p in txt_files if p not in interim_files and p not in annual_files], key=_filing_year_desc_key)

    # Primary pass: newest interim + newest annual report (all anchors, up to 2 hits each),
    # reserving ~4,500 chars for longitudinal historical annual reports whenever available.
    primary_files: list[Path] = []
    if interim_files:
        primary_files.append(interim_files[0])
    if annual_files:
        primary_files.append(annual_files[0])
    if not primary_files:
        primary_files = other_files[:2]

    hist_annuals = [p for p in annual_files[1:4] if p not in primary_files]
    reserve_longitudinal = min(4500, budget_chars // 3) if hist_annuals else 0
    primary_budget = max(2000, budget_chars - reserve_longitudinal)

    entries: list[dict[str, Any]] = []
    used_chars = 0
    seen_ranges: set[tuple[str, int]] = set()
    ref_num = 1

    def _scan_file(
        fpath: Path,
        allowed_categories: Optional[frozenset[str]],
        max_hits_per_cat: int,
        phase_budget: int,
    ) -> None:
        nonlocal used_chars, ref_num
        try:
            lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return
        if not lines:
            return
        for category, rx, win_size in anchors:
            if allowed_categories is not None and category not in allowed_categories:
                continue
            if used_chars >= phase_budget:
                break
            hits = 0
            for idx, raw in enumerate(lines):
                if not rx.search(raw):
                    continue
                if any(f == fpath.name and abs(idx + 1 - s) < max(8, win_size // 2) for f, s in seen_ranges):
                    continue
                seen_ranges.add((fpath.name, idx + 1))
                start = max(0, idx - 2)
                end = min(len(lines), idx + win_size)
                excerpt_lines = []
                for j in range(start, end):
                    clipped = _clip_line(lines[j], 320)
                    if clipped:
                        excerpt_lines.append(f"L{j + 1}: {clipped}")
                excerpt = "\n".join(excerpt_lines)
                if not excerpt:
                    continue
                if used_chars + len(excerpt) > phase_budget and entries:
                    break
                used_chars += len(excerpt)
                entries.append({
                    "id": f"E{ref_num}",
                    "ref_num": ref_num,
                    "level": "L1",
                    "file": fpath.name,
                    "line_start": start + 1,
                    "line_end": end,
                    "section": _clip_line(raw, 100),
                    "category": category,
                    "summary": f"{fpath.name} {category}: {_clip_line(raw, 80)}",
                    "excerpt": excerpt,
                })
                ref_num += 1
                hits += 1
                if hits >= max_hits_per_cat:
                    break

    if interim_files and annual_files:
        interim_cap = max(1500, int(primary_budget * 0.45))
        _scan_file(interim_files[0], None, 2, interim_cap)
        _scan_file(annual_files[0], None, 2, primary_budget)
    else:
        for pf in primary_files:
            _scan_file(pf, None, 2, primary_budget)

    for hf in hist_annuals:
        _scan_file(hf, _LONGITUDINAL_CATEGORIES, 1, budget_chars)

    return entries


def extract_transcript_excerpts(
    transcript_paths: Sequence[Path],
    target_period: str,
    budget_chars: int = 6000,
    start_ref_num: int = 1,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Select best matching transcript, clean nav noise keeping exact line numbers, and extract L1.5 windows."""
    md_files = [p for p in transcript_paths if p.suffix.lower() in (".md", ".txt") and p.is_file()]
    if not md_files:
        return [], {
            "status": "missing",
            "file": None,
            "period": target_period,
            "body_period": None,
            "tier": None,
            "period_mismatch": False,
            "nav_noise_stripped": 0,
            "has_qa": False,
            "speakers": [],
        }

    canon_target = bundle_io.canonical_period(target_period) or target_period
    candidates: list[tuple[int, Path, str, Optional[str], Optional[str]]] = []
    for p in md_files:
        try:
            raw = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        file_p = _detect_period_from_text(p.name)
        body_p = _detect_period_from_text("\n".join(raw.splitlines()[:45]))
        score = 0
        if body_p == canon_target:
            score += 4
        if file_p == canon_target:
            score += 2
        candidates.append((score, p, raw, file_p, body_p))

    if not candidates:
        return [], {"status": "unreadable", "file": None, "period": target_period, "has_qa": False}

    candidates.sort(key=lambda item: (item[0], item[1].name), reverse=True)
    _, chosen_path, raw_text, file_period, body_period = candidates[0]

    kept_lines, stripped_cnt = clean_transcript_with_line_map(raw_text)
    tier = "L1.5"
    for _, ln in kept_lines[:8]:
        if re.match(r"^\s*层级\s*[:：]\s*L1\b", ln):
            tier = "L1"
            break
        if re.match(r"^\s*层级\s*[:：]\s*L3\b", ln):
            tier = "L1.5"  # Verified alongside L1 filings in compiled dossier
            break

    qa_idx = next(
        (pos for pos, (_, ln) in enumerate(kept_lines) if re.search(r"Q\s*&\s*A|Questions?\s*(?:&|and)\s*Answers?|问答", ln, re.I)),
        None,
    )
    has_qa = qa_idx is not None

    entries: list[dict[str, Any]] = []
    used = 0
    ref_num = start_ref_num

    def _emit_window(pos_start: int, pos_end: int, section_lbl: str, category: str) -> None:
        nonlocal used, ref_num
        slice_lines = kept_lines[max(0, pos_start):min(len(kept_lines), pos_end)]
        if not slice_lines:
            return
        line_start = slice_lines[0][0]
        line_end = slice_lines[-1][0]
        body = "\n".join(f"L{ln}: {_clip_line(txt, 320)}" for ln, txt in slice_lines if txt.strip())
        if not body or (used + len(body) > budget_chars and entries):
            return
        used += len(body)
        entries.append({
            "id": f"E{ref_num}",
            "ref_num": ref_num,
            "level": tier,
            "file": chosen_path.name,
            "line_start": line_start,
            "line_end": line_end,
            "section": section_lbl,
            "category": category,
            "summary": f"{chosen_path.name} {section_lbl}",
            "excerpt": body,
            "call_period": (body_period or file_period or canon_target).replace("FY", ""),
        })
        ref_num += 1

    prep_pos = next(
        (pos for pos, (_, ln) in enumerate(kept_lines) if re.search(r"Prepared\s+Remarks|Presentation|管理[层層](?:发言|發言)", ln, re.I)),
        min(8, len(kept_lines)),
    )
    _emit_window(prep_pos, prep_pos + 24, "Prepared Remarks", "transcript_remarks")
    if qa_idx is not None:
        _emit_window(qa_idx, qa_idx + 28, "Q&A", "transcript_qa")

    # Collect high-signal quantitative + capital allocation / strategic candor Q&A hits if budget remains
    qa_kw = (
        "guidance", "capex", "backlog", "margin", "buyback", "repurchase",
        "dividend", "capital allocation", "m&a", "acquisition", "divest",
        "spin-off", "impair", "miss", "mistake", "challenge", "headwind",
        "strategic", "target", "roic", "incentive",
        "指引", "资本开支", "毛利", "回购", "分红", "并购", "剥离",
        "减值", "战略", "反思", "失误", "目标", "资本配置",
    )
    if used < budget_chars:
        for pos, (_, ln) in enumerate(kept_lines):
            if pos >= prep_pos and any(k in ln.lower() for k in qa_kw):
                if any(e["line_start"] <= kept_lines[pos][0] <= e["line_end"] for e in entries):
                    continue
                _emit_window(max(0, pos - 1), pos + 12, "Key Qualitative & Capital Commentary", "transcript_quant")
                if used >= budget_chars:
                    break

    meta = {
        "status": "ok",
        "file": chosen_path.name,
        "period": file_period or canon_target,
        "body_period": body_period,
        "tier": tier,
        "period_mismatch": bool(file_period and body_period and file_period != body_period),
        "nav_noise_stripped": stripped_cnt,
        "has_qa": has_qa,
    }
    return entries, meta


def _series_map(bundle: dict[str, Any], field: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for p, v in bundle_io.series(bundle, field):
        if isinstance(v, (int, float)):
            out[p] = float(v)
    return out


def _single_period_val(smap: dict[str, float], period: str) -> Optional[float]:
    if period not in smap:
        return None
    parts = bundle_io.period_parts(period)
    if not parts:
        return smap[period]
    yr, suf, _ = parts
    if suf in ("FY", "Q1", "H1"):
        return smap[period]
    if suf == "Q2":
        q1 = bundle_io.period_key(yr, "Q1")
        return smap[period] - smap[q1] if q1 in smap else smap[period]
    if suf == "Q3":
        for prev_suf in ("H1", "Q2"):
            pk = bundle_io.period_key(yr, prev_suf)
            if pk in smap:
                return smap[period] - smap[pk]
        return smap[period]
    if suf in ("Q4", "H2"):
        pk = bundle_io.period_key(yr, "Q3" if suf == "Q4" else "H1")
        return smap[period] - smap[pk] if pk in smap else smap[period]
    return smap[period]


def detect_anomaly_triggers(
    bundle: dict[str, Any],
    period: Optional[str] = None,
    evidence: Sequence[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Detect deterministic quantitative anomalies requiring prioritized explanation."""
    meta = bundle.get("meta") or {}
    target_p = bundle_io.canonical_period(period or meta.get("data_through") or "") or ""
    prev_p = bundle_io.canonical_period(bundle_io.prev_year(target_p) or "") if target_p else None

    rev = _series_map(bundle, "operating_revenue") or _series_map(bundle, "total_revenue")
    gp = _series_map(bundle, "gross_profit")
    cost = _series_map(bundle, "operating_cost")
    op = _series_map(bundle, "operating_profit")
    tp = _series_map(bundle, "total_profit")
    np_parent = _series_map(bundle, "parent_net_profit")
    ocf = _series_map(bundle, "operating_cash_flow")
    capex = _series_map(bundle, "capital_expenditure")
    inv = _series_map(bundle, "inventory")
    ar = _series_map(bundle, "accounts_receivable")
    buyback = _series_map(bundle, "buyback_paid")
    cff = _series_map(bundle, "financing_cash_flow")
    cash = _series_map(bundle, "cash_and_equivalents")

    triggers: list[dict[str, Any]] = []

    def _add(code: str, severity: str, title: str, detail: str) -> None:
        triggers.append({"code": code, "severity": severity, "title": title, "detail": detail})

    # Target period cumulative / single quarter check
    ocf_cur = _single_period_val(ocf, target_p) if target_p else None
    capex_cur = _single_period_val(capex, target_p) if target_p else None
    ocf_ytd = ocf.get(target_p)
    capex_ytd = capex.get(target_p)

    if ocf_cur is not None and capex_cur is not None and (ocf_cur - abs(capex_cur)) < 0:
        fcf_cur = ocf_cur - abs(capex_cur)
        _add("fcf_negative", "high", "单期自由现金流转负", f"{target_p} 单期 FCF = {fcf_cur / 1e8:.2f} 亿 (< 0)")
    elif ocf_ytd is not None and capex_ytd is not None and (ocf_ytd - abs(capex_ytd)) < 0:
        fcf_ytd = ocf_ytd - abs(capex_ytd)
        _add("fcf_negative", "high", "累计自由现金流转负", f"{target_p} 累计 FCF = {fcf_ytd / 1e8:.2f} 亿 (< 0)")

    capex_prev = _single_period_val(capex, prev_p) if prev_p else None
    if capex_cur is not None and capex_prev and abs(capex_prev) > 0:
        yoy = (abs(capex_cur) - abs(capex_prev)) / abs(capex_prev)
        if yoy > 0.50:
            _add("capex_surge", "high", "资本开支激增 (>50%)", f"{target_p} CapEx YoY +{yoy:.1%}")
    elif capex_ytd is not None and prev_p and capex.get(prev_p):
        yoy = (abs(capex_ytd) - abs(capex[prev_p])) / abs(capex[prev_p])
        if yoy > 0.50:
            _add("capex_surge", "high", "累计资本开支激增 (>50%)", f"{target_p} 累计 CapEx YoY +{yoy:.1%}")

    if target_p and prev_p:
        bb_cur = buyback.get(target_p)
        bb_prev = buyback.get(prev_p)
        cff_cur = cff.get(target_p)
        if bb_prev and bb_prev > 0 and (bb_cur == 0.0 or (bb_cur is not None and bb_cur < bb_prev * 0.4)) and (cff_cur is not None and cff_cur > 0):
            _add("buyback_drop_net_financing_up", "high", "回购骤降且净融资转正", f"{target_p} 回购 {bb_cur / 1e8:.2f} 亿 vs 上期 {bb_prev / 1e8:.2f} 亿，CFF +{cff_cur / 1e8:.2f} 亿")

    tp_cur = tp.get(target_p)
    op_cur = op.get(target_p)
    if tp_cur is not None and op_cur is not None and abs(tp_cur) > 0:
        non_op = tp_cur - op_cur
        ratio = abs(non_op) / abs(tp_cur)
        if ratio > 0.20:
            _add("non_operating_distortion", "high", "营业外/投资收益占税前利润 >20%", f"{target_p} 税前与营业利润差额占比 {ratio:.1%}")

    rev_cur = rev.get(target_p)
    rev_prev = rev.get(prev_p) if prev_p else None
    rev_yoy = ((rev_cur - rev_prev) / abs(rev_prev)) if (rev_cur is not None and rev_prev) else None

    if target_p and prev_p and inv.get(target_p) is not None and inv.get(prev_p):
        inv_yoy = (inv[target_p] - inv[prev_p]) / abs(inv[prev_p])
        if inv_yoy > 0.25 and (rev_yoy is None or inv_yoy > rev_yoy + 0.15):
            _add("inventory_divergence", "medium", "存货同比高增 (>25%)", f"{target_p} 存货 YoY +{inv_yoy:.1%}")

    if target_p and prev_p and ar.get(target_p) is not None and ar.get(prev_p) and rev_yoy is not None:
        ar_yoy = (ar[target_p] - ar[prev_p]) / abs(ar[prev_p])
        if ar_yoy > rev_yoy + 0.15:
            _add("receivables_divergence", "medium", "应收增速显著快于营收 (>15pp)", f"{target_p} 应收 YoY {ar_yoy:.1%} vs 营收 {rev_yoy:.1%}")

    if target_p and prev_p:
        op_sq = _single_period_val(op, target_p)
        op_sq_prev = _single_period_val(op, prev_p)
        np_sq = _single_period_val(np_parent, target_p)
        np_sq_prev = _single_period_val(np_parent, prev_p)
        if all(v is not None for v in (op_sq, op_sq_prev, np_sq, np_sq_prev)):
            op_chg = op_sq - op_sq_prev
            np_chg = np_sq - np_sq_prev
            if (op_chg < 0 < np_chg) or (np_chg < 0 < op_chg):
                _add("profit_operating_divergence", "medium", "单期归母净利与营业利润方向背离", f"{target_p} 营业利润变动 {op_chg / 1e8:+.2f} 亿 vs 净利 {np_chg / 1e8:+.2f} 亿")

    # Gross margin drop >= 2pp YoY
    if target_p and prev_p and rev_cur and rev_prev:
        gp_cur = gp.get(target_p) if target_p in gp else (rev_cur - cost[target_p] if target_p in cost else None)
        gp_prev = gp.get(prev_p) if prev_p in gp else (rev_prev - cost[prev_p] if prev_p in cost else None)
        if gp_cur is not None and gp_prev is not None:
            gm_cur = gp_cur / rev_cur
            gm_prev = gp_prev / rev_prev
            if (gm_cur - gm_prev) <= -0.02:
                _add("gross_margin_drop", "medium", "毛利率同比明显下滑 (≥2pp)", f"{target_p} 毛利率 {gm_cur:.1%} vs 上期 {gm_prev:.1%}")

    # Evidence-backed off-balance commitments note
    cash_cur = cash.get(target_p)
    for ev in evidence:
        if ev.get("category") == "commitments":
            _add("off_balance_commitments", "info", "已抽取表外承诺/租赁附注", f"请对照广义现金 ({(cash_cur or 0) / 1e8:.2f} 亿) 核验表外刚性承诺覆盖倍数 [{ev.get('ref_num')}]")
            break

    return triggers


def load_peer_summaries(peer_bundle_paths: Sequence[Path]) -> list[dict[str, Any]]:
    """Extract offline L1 comparable metrics from cached peer bundle.json files."""
    summaries: list[dict[str, Any]] = []
    for p in peer_bundle_paths:
        if not p.is_file():
            continue
        try:
            b = bundle_io.load_bundle(p)
        except Exception:
            continue
        meta = b.get("meta") or {}
        rev = _series_map(b, "operating_revenue") or _series_map(b, "total_revenue")
        gp = _series_map(b, "gross_profit")
        cost = _series_map(b, "operating_cost")
        op = _series_map(b, "operating_profit")
        np_p = _series_map(b, "parent_net_profit")
        eq_p = _series_map(b, "parent_equity") or _series_map(b, "total_equity")
        ocf = _series_map(b, "operating_cash_flow")
        capex = _series_map(b, "capital_expenditure")

        fy_periods = [k for k in rev if k.endswith("FY") or re.fullmatch(r"FY\d{4}", k)]
        cur_p = fy_periods[-1] if fy_periods else (list(rev.keys())[-1] if rev else None)
        if not cur_p:
            continue
        prev_p = bundle_io.canonical_period(bundle_io.prev_year(cur_p) or "")
        r_cur = rev.get(cur_p)
        r_prev = rev.get(prev_p) if prev_p else None
        gp_cur = gp.get(cur_p) if cur_p in gp else (r_cur - cost[cur_p] if (r_cur is not None and cur_p in cost) else None)
        op_cur = op.get(cur_p)
        np_cur = np_p.get(cur_p)
        eq_cur = eq_p.get(cur_p)
        ocf_cur = ocf.get(cur_p)
        cap_cur = capex.get(cur_p)
        summaries.append({
            "company": meta.get("company") or meta.get("code") or p.stem,
            "code": meta.get("code") or "",
            "market": meta.get("market") or "",
            "currency": meta.get("currency") or "",
            "period": cur_p,
            "revenue_yoy": round((r_cur - r_prev) / abs(r_prev), 4) if (r_cur is not None and r_prev) else None,
            "gross_margin": round(gp_cur / r_cur, 4) if (gp_cur is not None and r_cur) else None,
            "operating_margin": round(op_cur / r_cur, 4) if (op_cur is not None and r_cur) else None,
            "roe": round(np_cur / eq_cur, 4) if (np_cur is not None and eq_cur) else None,
            "ocf_to_np": round(ocf_cur / np_cur, 4) if (ocf_cur is not None and np_cur and np_cur > 0) else None,
            "capex_to_rev": round(abs(cap_cur) / r_cur, 4) if (cap_cur is not None and r_cur) else None,
        })
    return summaries


def resolve_evidence_requests(
    requests: Sequence[dict[str, Any]],
    materials_dir: Path,
    existing_registry: Sequence[dict[str, Any]],
    max_requests: int = 8,
    window_lines: int = 35,
) -> list[dict[str, Any]]:
    """Bounded 0.2s 1-round evidence slicer for unknown anomalies identified by the LLM."""
    if not requests or not materials_dir.is_dir():
        return []
    mat_root = materials_dir.resolve()
    next_ref = max((int(item.get("ref_num") or 0) for item in existing_registry), default=0) + 1
    out: list[dict[str, Any]] = []

    all_files = [p for p in mat_root.rglob("*") if p.is_file() and p.suffix.lower() in (".txt", ".md")]

    for req in list(requests)[:max_requests]:
        if not isinstance(req, dict):
            continue
        fname = str(req.get("file") or "").strip()
        query = str(req.get("query_or_section") or req.get("query") or req.get("section") or "").strip()
        reason = str(req.get("reason") or "").strip()
        line_start = req.get("line_start")
        line_end = req.get("line_end")

        target_files = [p for p in all_files if p.name == fname] if fname else all_files
        if not target_files and fname:
            target_files = [p for p in all_files if fname.lower() in p.name.lower()]
        if not target_files:
            continue

        for tf in target_files[:2]:
            try:
                raw_text = tf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            is_tr = "transcripts" in tf.parts or "_transcript" in tf.name.lower()
            if is_tr:
                line_pairs, _ = clean_transcript_with_line_map(raw_text)
            else:
                line_pairs = [(i + 1, ln) for i, ln in enumerate(raw_text.splitlines())]

            chosen: list[tuple[int, str]] = []
            if isinstance(line_start, int) and line_start > 0:
                end_bound = int(line_end) if isinstance(line_end, int) and line_end >= line_start else line_start + window_lines
                chosen = [(ln, txt) for ln, txt in line_pairs if line_start <= ln <= end_bound]
            elif query:
                try:
                    rx = re.compile(query, re.I)
                except re.error:
                    rx = re.compile(re.escape(query), re.I)
                hit_pos = next((pos for pos, (_, txt) in enumerate(line_pairs) if rx.search(txt)), None)
                if hit_pos is not None:
                    a = max(0, hit_pos - 3)
                    b = min(len(line_pairs), hit_pos + window_lines)
                    chosen = line_pairs[a:b]

            if not chosen:
                continue
            excerpt = "\n".join(f"L{ln}: {_clip_line(txt, 320)}" for ln, txt in chosen if txt.strip())
            if not excerpt:
                continue
            out.append({
                "id": f"E{next_ref}",
                "ref_num": next_ref,
                "level": "L1.5" if is_tr else "L1",
                "file": tf.name,
                "line_start": chosen[0][0],
                "line_end": chosen[-1][0],
                "section": query or f"Lines {chosen[0][0]}-{chosen[-1][0]}",
                "category": "escalated",
                "summary": reason or f"{tf.name} escalated lookup ({query})",
                "excerpt": excerpt,
            })
            next_ref += 1
            break

    return out


def _discover_materials(materials_dir: Optional[Path]) -> tuple[list[Path], list[Path]]:
    if not materials_dir or not materials_dir.is_dir():
        return [], []
    filings: list[Path] = []
    transcripts: list[Path] = []
    for p in sorted(materials_dir.rglob("*")):
        if not p.is_file() or p.name.startswith("."):
            continue
        rel = p.relative_to(materials_dir)
        if (rel.parts and rel.parts[0].lower() == "transcripts") or "_transcript" in p.name.lower():
            transcripts.append(p)
        elif p.suffix.lower() in (".txt", ".pdf", ".html", ".htm"):
            filings.append(p)
    return deduplicate_filings(filings), transcripts


def _period_flow_series_with_horizons(
    smap: dict[str, float],
    *,
    abs_val: bool = False,
) -> dict[str, float]:
    """Return period->val including raw (FY/YTD), single-quarter, and derived TTM horizons."""
    out: dict[str, float] = {}
    base: dict[str, float] = {}
    for p, v in smap.items():
        if not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            continue
        fv = abs(float(v)) if abs_val else float(v)
        base[p] = fv
        out[p] = fv

    for p in list(base):
        sq = _single_period_val(base, p)
        if sq is not None and math.isfinite(sq):
            out[f"{p}#SQ"] = abs(sq) if abs_val else sq

        parts = bundle_io.period_parts(p)
        if not parts:
            continue
        yr, suf, _ = parts
        if suf in ("Q1", "Q2", "H1", "Q3"):
            fy_prev = base.get(bundle_io.period_key(yr - 1, "FY"))
            if fy_prev is None:
                continue
            prev_cand_sufs = ("Q2", "H1") if suf in ("Q2", "H1") else (suf,)
            prev_v = None
            for ps in prev_cand_sufs:
                pk = bundle_io.period_key(yr - 1, ps)
                if pk in base:
                    prev_v = base[pk]
                    break
            if prev_v is not None:
                ttm_v = base[p] + fy_prev - prev_v
                if math.isfinite(ttm_v):
                    out[f"{p}#TTM"] = abs(ttm_v) if abs_val else ttm_v
    return out


def build_ground_truth_pool(bundle: dict[str, Any]) -> dict[str, list[float]]:
    """Build multi-horizon (FY, YTD, SQ, TTM) candidate ground-truth pools for numeric grounding audit."""
    yi = 1e8
    rev_op = _period_flow_series_with_horizons(_series_map(bundle, "operating_revenue"))
    rev_tot = _period_flow_series_with_horizons(_series_map(bundle, "total_revenue"))
    cost_h = _period_flow_series_with_horizons(_series_map(bundle, "operating_cost"), abs_val=True)
    gp_h = _period_flow_series_with_horizons(_series_map(bundle, "gross_profit"))
    op_h = _period_flow_series_with_horizons(_series_map(bundle, "operating_profit"))
    np_parent_h = _period_flow_series_with_horizons(_series_map(bundle, "parent_net_profit"))
    np_total_h = _period_flow_series_with_horizons(_series_map(bundle, "net_profit"))
    ocf_h = _period_flow_series_with_horizons(_series_map(bundle, "operating_cash_flow"))
    capex_cash_h = _period_flow_series_with_horizons(_series_map(bundle, "capital_expenditure"), abs_val=True)
    capex_acc_h = _period_flow_series_with_horizons(_series_map(bundle, "capex_accrual"), abs_val=True)

    pool: dict[str, set[float]] = {
        "revenue": set(),
        "operating_profit": set(),
        "parent_net_profit": set(),
        "ocf": set(),
        "capex": set(),
        "fcf": set(),
        "gross_margin": set(),
        "operating_margin": set(),
        "net_margin": set(),
    }

    def _add_amt(key: str, raw_val: Optional[float]) -> None:
        if raw_val is not None and math.isfinite(raw_val):
            pool[key].add(round(raw_val / yi, 4))

    def _add_pct(key: str, num: Optional[float], den: Optional[float]) -> None:
        if num is not None and den is not None and abs(den) > 1e-6:
            pct = num / den * 100.0
            if math.isfinite(pct):
                pool[key].add(round(pct, 2))

    for rev_map in (rev_op, rev_tot):
        for k, rv in rev_map.items():
            _add_amt("revenue", rv)
            gpv = gp_h.get(k)
            if gpv is None and k in cost_h:
                gpv = rv - cost_h[k]
            _add_pct("gross_margin", gpv, rv)
            _add_pct("operating_margin", op_h.get(k), rv)
            _add_pct("net_margin", np_parent_h.get(k), rv)
            _add_pct("net_margin", np_total_h.get(k), rv)

    for v in op_h.values():
        _add_amt("operating_profit", v)
    for np_map in (np_parent_h, np_total_h):
        for v in np_map.values():
            _add_amt("parent_net_profit", v)
    for k, ocf_v in ocf_h.items():
        _add_amt("ocf", ocf_v)
        for cap_map in (capex_cash_h, capex_acc_h):
            cap_v = cap_map.get(k)
            if cap_v is not None:
                _add_amt("fcf", ocf_v - abs(cap_v))
    for cap_map in (capex_cash_h, capex_acc_h):
        for v in cap_map.values():
            _add_amt("capex", abs(v))

    return {k: sorted(vals) for k, vals in pool.items() if vals}


def build_shared_dossier(
    bundle_path: Path,
    *,
    manifest_path: Optional[Path] = None,
    materials_dir: Optional[Path] = None,
    period: Optional[str] = None,
    peer_paths: Sequence[Path] = (),
    focus: str = "",
) -> dict[str, Any]:
    """Build the unified L1/L1.5 dossier dict shared by all analysis rings."""
    bundle = bundle_io.load_bundle(bundle_path)
    meta = bundle.get("meta") or {}
    market = str(meta.get("market") or "cn").lower()
    target_period = bundle_io.canonical_period(period or meta.get("data_through") or "") or str(meta.get("data_through") or "")

    manifest: Optional[dict[str, Any]] = None
    if manifest_path and manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = None

    filings, transcripts = _discover_materials(materials_dir)
    note_index = build_note_index(filings, market)
    announcements = extract_announcements(manifest, materials_dir)
    evidence_l1 = extract_evidence_windows(filings, market, budget_chars=20000)
    next_ref = len(evidence_l1) + 1
    evidence_tr, tr_meta = extract_transcript_excerpts(
        transcripts, target_period, budget_chars=7500, start_ref_num=next_ref
    )
    evidence_registry = evidence_l1 + evidence_tr
    anomalies = detect_anomaly_triggers(bundle, period=target_period, evidence=evidence_registry)
    peers = load_peer_summaries(peer_paths)
    ground_truth_pool = build_ground_truth_pool(bundle)

    return {
        "schema_version": "1.0",
        "meta": {
            "company": meta.get("company") or meta.get("code") or "",
            "code": meta.get("code") or "",
            "market": market,
            "currency": meta.get("currency") or "",
            "quote_currency": bundle_io.quote_currency(meta) or meta.get("currency") or "",
            "period": target_period,
            "as_of": meta.get("as_of") or "",
            "fiscal_year_end": meta.get("fiscal_year_end"),
            "focus": focus,
            "materials_dir": str(materials_dir) if materials_dir else None,
        },
        "issues": list(bundle.get("issues") or []),
        "xbrl_supplemental": (manifest or {}).get("xbrl_supplemental") or {},
        "transcript_meta": tr_meta,
        "anomaly_triggers": anomalies,
        "announcements": announcements,
        "note_index": note_index,
        "peer_summaries": peers,
        "evidence_registry": evidence_registry,
        "ground_truth_pool": ground_truth_pool,
    }


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def _balance_code_fence(text: str) -> str:
    if text.count("```") % 2 == 1:
        return text.rstrip() + "\n```"
    return text


def _truncate_utf8_lines(text: str, max_bytes: int) -> str:
    if max_bytes <= 0:
        return ""
    raw_b = text.encode("utf-8")
    if len(raw_b) <= max_bytes:
        return text
    # Leave room in case we need to close an unclosed code fence
    reserve = 8
    limit = max(0, max_bytes - reserve)
    cut = raw_b[:limit].decode("utf-8", errors="ignore")
    last_nl = cut.rfind("\n")
    if last_nl > len(cut) // 3:
        cut = cut[:last_nl]
    closed = _balance_code_fence(cut)
    while _utf8_len(closed) > max_bytes and "\n" in closed:
        closed = _balance_code_fence(closed.rsplit("\n", 1)[0])
    if _utf8_len(closed) > max_bytes:
        closed = closed.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")
    return closed


def render_dossier_markdown(
    dossier: dict[str, Any],
    max_chars: int = 24000,
    max_bytes: int = 24576,
) -> str:
    """Render compact Markdown dossier packet capped strictly by both char count and UTF-8 bytes."""
    meta = dossier.get("meta") or {}
    lines: list[str] = [
        f"# L1/L1.5 预编译证据包 · {meta.get('company')} ({meta.get('code')}) · {meta.get('period')}",
        f"- 市场：{meta.get('market')} | 报告币种：{meta.get('currency')} | 行情币种：{meta.get('quote_currency')} | 截至：{meta.get('as_of')}",
    ]
    if meta.get("focus"):
        lines.append(f"- 本期研究重点：{meta['focus']}")

    tr_meta = dossier.get("transcript_meta") or {}
    lines.append(
        f"- 电话会转写状态：{tr_meta.get('status')} | 文件：{tr_meta.get('file') or '无'} | "
        f"识别期次：{tr_meta.get('body_period') or tr_meta.get('period') or '未知'} | "
        f"含问答：{tr_meta.get('has_qa')} | 去噪声行数：{tr_meta.get('nav_noise_stripped', 0)}"
    )

    if dossier.get("issues"):
        lines.append("\n## 数据缺口声明（issues）")
        for iss in dossier["issues"][:12]:
            lines.append(f"- {iss}")

    if dossier.get("anomaly_triggers"):
        lines.append("\n## 确定性异常触发器（必须优先核查与解释）")
        for tr in dossier["anomaly_triggers"]:
            lines.append(f"- [{tr['severity'].upper()}] `{tr['code']}` {tr['title']}：{tr['detail']}")

    if dossier.get("peer_summaries"):
        lines.append("\n## 离线可比同行核心指标（L1 包直算）")
        lines.append("| 公司 | 期次 | 营收同比 | 毛利率 | 营业利润率 | ROE | 净现比 | CapEx/营收 |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
        for p in dossier["peer_summaries"]:
            def _fp(v: Optional[float], pct: bool = True) -> str:
                if v is None:
                    return "—"
                return f"{v:.1%}" if pct else f"{v:.2f}"
            lines.append(
                f"| {p['company']} | {p['period']} | {_fp(p.get('revenue_yoy'))} | {_fp(p.get('gross_margin'))} | "
                f"{_fp(p.get('operating_margin'))} | {_fp(p.get('roe'))} | {_fp(p.get('ocf_to_np'), False)} | {_fp(p.get('capex_to_rev'))} |"
            )

    core_header_bytes = _utf8_len("\n".join(lines))
    list_budget = max(1200, int(max_bytes * 0.52) - core_header_bytes)
    ann_budget = list_budget // 2
    note_budget = list_budget - ann_budget

    if dossier.get("announcements"):
        # Prioritize L0-flagged announcements ahead of routine notices when byte-capped
        anns_sorted = sorted(
            list(dossier["announcements"]),
            key=lambda a: 0 if a.get("l0_flagged") else 1,
        )
        lines.append("\n## 报告期公告与风险标题全量扫描")
        used_ann = 0
        for ann in anns_sorted[:35]:
            tag = "[L0风险]" if ann.get("l0_flagged") else "[公告]"
            row = f"- {tag} {ann.get('date') or ''} {ann['title']}".strip()
            rb = _utf8_len(row) + 1
            if used_ann + rb > ann_budget and used_ann > 0:
                lines.append("- ...（其余常规公告已因篇幅截断，保留全部 L0 风险项）")
                break
            lines.append(row)
            used_ann += rb

    if dossier.get("note_index"):
        lines.append("\n## 财报目录与附注地图（若以下摘录缺所需附注，可在 need_evidence 块点名请求补充）")
        used_note = 0
        for ni in dossier["note_index"][:40]:
            row = f"- `{ni['file']}` L{ni['line']}: {ni['heading']}"
            rb = _utf8_len(row) + 1
            if used_note + rb > note_budget and used_note > 0:
                break
            lines.append(row)
            used_note += rb

    lines.append("\n## 一手证据摘录（正文请使用 `[1]`、`[2]` 轻量编号引用，严禁正文写文件名或 L行号）")
    header_text = "\n".join(lines)
    if _utf8_len(header_text) > int(max_bytes * 0.75):
        header_text = _truncate_utf8_lines(header_text, int(max_bytes * 0.70))

    rem_chars = max(0, max_chars - len(header_text) - 80)
    rem_bytes = max(0, max_bytes - _utf8_len(header_text) - 80)
    ev_budget_chars = max(0, rem_chars - 120)
    ev_budget_bytes = max(0, rem_bytes - 180)
    soft_cap = min(1800, max(500, rem_bytes // 5)) if rem_bytes > 0 else 500

    registry = list(dossier.get("evidence_registry") or [])
    escalated_evs = [ev for ev in registry if str(ev.get("category") or "") == "escalated"]
    other_evs = [ev for ev in registry if str(ev.get("category") or "") != "escalated"]
    cat_priority = (
        "transcript_remarks",
        "transcript_qa",
        "audit_governance",
        "segments",
        "commitments",
        "income_opex",
        "cashflow_capital",
        "ma_divestiture",
        "capital_allocation",
        "strategy_candor",
        "rpo_backlog",
        "transcript_quant",
    )
    by_cat: dict[str, list[dict[str, Any]]] = {}
    extra_cats: list[str] = []
    for ev in other_evs:
        cat = str(ev.get("category") or "other")
        if cat not in by_cat:
            by_cat[cat] = []
            if cat not in cat_priority:
                extra_cats.append(cat)
        by_cat[cat].append(ev)

    balanced_evs: list[dict[str, Any]] = list(escalated_evs)
    queues = [list(by_cat[c]) for c in (*cat_priority, *extra_cats) if c in by_cat]
    while queues:
        next_queues: list[list[dict[str, Any]]] = []
        for q in queues:
            balanced_evs.append(q.pop(0))
            if q:
                next_queues.append(q)
        queues = next_queues

    ev_parts: list[str] = []
    omitted_refs: list[int] = []
    used_chars = 0
    used_bytes = 0
    clip_note = "\n...[完整段落见 dossier.json 或本环任务书]"
    for ev in balanced_evs:
        ev_hdr = f"\n### [{ev['ref_num']}] ({ev['level']}) {ev['section']} — `{ev['file']}` L{ev['line_start']}-L{ev['line_end']}\n"
        excerpt_raw = str(ev.get("excerpt") or "")
        if _utf8_len(excerpt_raw) > soft_cap:
            clipped = _truncate_utf8_lines(excerpt_raw, max(120, soft_cap - _utf8_len(clip_note)))
            excerpt_render = (clipped + clip_note) if clipped else excerpt_raw
        else:
            excerpt_render = excerpt_raw
        block = f"{ev_hdr}```text\n{excerpt_render}\n```"
        b_len = _utf8_len(block)
        c_len = len(block)
        if used_bytes + b_len > ev_budget_bytes or used_chars + c_len > ev_budget_chars:
            if not ev_parts and ev_budget_bytes > _utf8_len(ev_hdr) + 120:
                avail_b = ev_budget_bytes - _utf8_len(ev_hdr) - 32
                clipped_ex = _truncate_utf8_lines(excerpt_render, avail_b)
                if clipped_ex:
                    blk1 = f"{ev_hdr}```text\n{clipped_ex}\n```"
                    ev_parts.append(blk1)
                    used_bytes += _utf8_len(blk1)
                    used_chars += len(blk1)
                    continue
            try:
                rn = int(ev.get("ref_num") or 0)
            except (TypeError, ValueError):
                rn = 0
            if rn > 0:
                omitted_refs.append(rn)
            continue
        ev_parts.append(block)
        used_bytes += b_len
        used_chars += c_len

    notice_line = ""
    if omitted_refs:
        omitted_sorted = sorted(omitted_refs)
        preview = ", ".join(f"[{r}]" for r in omitted_sorted[:12])
        if len(omitted_sorted) > 12:
            preview += " 等"
        notice_line = (
            f"\n\n> 注：受 24 KB 上限限制，另有 {len(omitted_sorted)} 条摘录"
            f"（编号 {preview}）未在共享包展开；请优先使用本环任务书内嵌摘录或 need_evidence 定向补抽。"
        )

    out = header_text + ("\n" + "\n".join(ev_parts) if ev_parts else "") + notice_line
    if _utf8_len(out) > max_bytes:
        out = _truncate_utf8_lines(out, max_bytes)
    if len(out) > max_chars:
        out = _balance_code_fence(out[:max_chars])
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Build shared L1/L1.5 dossier JSON and Markdown")
    ap.add_argument("--bundle", required=True, help="Path to bundle.json")
    ap.add_argument("--manifest", default=None, help="Optional manifest.json")
    ap.add_argument("--materials-dir", default=None, help="Optional IR materials dir")
    ap.add_argument("--period", default=None, help="Target period e.g. FY2026Q3")
    ap.add_argument("--peers", default="", help="Comma-separated peer bundle.json paths")
    ap.add_argument("--focus", default="", help="Research focus string")
    ap.add_argument("--out-json", default=None, help="Output dossier.json path")
    ap.add_argument("--out-md", default=None, help="Output dossier.md path")
    args = ap.parse_args(argv)

    peer_paths = [Path(x.strip()) for x in args.peers.split(",") if x.strip()]
    dossier = build_shared_dossier(
        Path(args.bundle),
        manifest_path=Path(args.manifest) if args.manifest else None,
        materials_dir=Path(args.materials_dir) if args.materials_dir else None,
        period=args.period,
        peer_paths=peer_paths,
        focus=args.focus,
    )
    md = render_dossier_markdown(dossier)
    if args.out_json:
        Path(args.out_json).write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.out_md:
        Path(args.out_md).write_text(md, encoding="utf-8")
    if not args.out_json and not args.out_md:
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
