"""Earnings call transcript & IR minutes provider for CN / HK / US markets."""

from __future__ import annotations

import datetime
import json
import re
import urllib.parse
from pathlib import Path
from typing import Any, Optional

from core.config import PipelineConfig, load_config
from core.http_client import http_get, http_get_bytes
from core.io_utils import atomic_write_text, sanitize_period_token
from core.protocol import CallerError, Envelope
from core.symbols import bare_code, canonical_symbol, default_currency, market_code
from storage.ir_materials import IrMaterialsStore

_CN_Q: dict[str, str] = {
    "一": "1",
    "二": "2",
    "三": "3",
    "四": "4",
    "1": "1",
    "2": "2",
    "3": "3",
    "4": "4",
}

_EN_Q: dict[str, str] = {
    "first": "1",
    "second": "2",
    "third": "3",
    "fourth": "4",
}

_CNINFO_HEADERS: dict[str, str] = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Referer": "https://www.cninfo.com.cn/",
}

_JINA_HEADERS: dict[str, str] = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
}


def _default_quarter(today: Optional[datetime.date] = None) -> tuple[int, int]:
    d = today or datetime.date.today()
    m = d.month
    q = ((m - 2) % 12) // 3 + 1
    y = d.year if m >= 2 else d.year - 1
    return y, q


_TRANSCRIPT_START_RE = re.compile(
    r"^\s*(?:[#*>\-\s]*)(?:"
    r"prepared\s+remarks"
    r"|(?:call|corporate|company)\s+participants"
    r"|presentation\b"
    r"|operator\s*[:：]?\s*$"
    r"|Q[1-4]\s+FY20\d{2}\s*[·\-]\s*Earnings\s+Call\s+Transcript\b"
    r"|good\s+(?:morning|afternoon|evening)"
    r"|questions?\s*(?:&|and)\s*answers?"
    r"|Q\s*&\s*A\b"
    r"|管理[层層](?:发言|發言|陈述|陳述)"
    r"|(?:业绩|業績)(?:介绍|介紹|说明|說明)"
    r")",
    re.IGNORECASE,
)
_NAV_NOISE_RE = re.compile(
    r"(?:oops,\s*something\s+went\s+wrong|trending\s+tickers|finance\.yahoo\.com|roic\.ai|open\s+transcript\s+list|skip\s+to\s+(?:navigation|main)|^\s*\*\s*\[[^\]]+\]\(https?://)",
    re.IGNORECASE,
)
_FOOTER_NOISE_RE = re.compile(
    r"^\s*(?:[#*>\-\s]*)(?:related\s+quotes|recommended\s+stories|terms\s+and\s+privacy\s+policy|copyright\s*©|advertisement|Q[1-4]\s+FY20\d{2}\s+documents\b|Unlock\s+non-US\s+companies\b|ROIC\s+AI\s*$|data\s+disclaimer\b)",
    re.IGNORECASE,
)
_PAYWALL_LINE_RE = re.compile(
    r"^\s*(?:[#*>\-\s]*)(?:premium\s*$|upgrade\s+to\s+unlock\b|already\s+have\s+a\s+subscription\?\s*sign\s+in|subscribe\s+to\s+continue\b|unlock\s+full\s+transcript\b|sign\s+up\s+to\s+read\s+the\s+full\s+transcript\b|already\s+premium\?\s*sign\s+in)",
    re.IGNORECASE,
)
_HTTP_ERROR_RE = re.compile(
    r"(?:Warning:\s*Target\s+URL\s+returned\s+error\s*(?:401|403|404|429|500|502|503)|403\s+Forbidden|\bAccess\s+Denied\b|Page\s+not\s+found)",
    re.IGNORECASE,
)
_ANTI_BOT_RE = re.compile(
    r"(?:Title:\s*Just\s+a\s+moment|Performing\s+security\s+verification|challenges\.cloudflare\.com|Verify\s+you\s+are\s+human|Attention\s+Required!\s*\|\s*Cloudflare|Enable\s+JavaScript\s+and\s+cookies|Checking\s+your\s+browser|protect\s+against\s+malicious\s+bots|Incompatible\s+browser\s+extension\s+or\s+network\s+configuration)",
    re.IGNORECASE,
)
_PAYWALL_BODY_RE = re.compile(
    r"(?:Upgrade\s+to\s+unlock\s+our\s+full\s+archive|finance\.yahoo\.com/plus/select-plan|Already\s+have\s+a\s+subscription\?\s*Sign\s+in|Subscribe\s+to\s+continue|Unlock\s+full\s+transcript|Sign\s+up\s+to\s+read\s+the\s+full\s+transcript|Already\s+premium\?\s*Sign\s+in)",
    re.IGNORECASE,
)
_STRUCTURED_SPEECH_RE = re.compile(
    r"(?:prepared\s+remarks|questions?\s*(?:&|and)\s*answers?|\boperator\s*[:：\n]|good\s+(?:morning|afternoon|evening)|管理[层層](?:发言|發言)|(?:业绩|業績)(?:说明|說明|介绍|介紹))",
    re.IGNORECASE,
)
_MD_NAV_LINK_LINE_RE = re.compile(r"^\s*(?:[*+-]|\d+\.)\s+\[[^\]]+\]\(https?://", re.IGNORECASE)
_META_HEADER_LINE_RE = re.compile(
    r"^\s*(?:#\s+.*|(?:来源|來源|URL|URL\s+Source|Title|Published\s+Time|拉取日?|抓取(?:时间|日期)?|层级|層級|source|tier)\s*[:：].*|[-=*_]{3,}|Markdown\s+Content\s*[:：]?)\s*$",
    re.IGNORECASE,
)


def _is_error_or_challenge_page(text: str) -> bool:
    head = (text or "")[:4000]
    if _ANTI_BOT_RE.search(head) or _HTTP_ERROR_RE.search(head[:3000]):
        return True
    if "404" in head[:2000] and "not found" in head[:2000].lower():
        return True
    return False


def _substantive_body_stats(text: str) -> tuple[int, int]:
    """Return (substantive_non_ws_chars, nav_link_lines) excluding headers & nav links."""
    lines = (text or "").splitlines()
    nav_count = 0
    kept_chars = 0
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if _META_HEADER_LINE_RE.match(ln):
            continue
        if _MD_NAV_LINK_LINE_RE.match(ln):
            nav_count += 1
            continue
        if _NAV_NOISE_RE.search(ln):
            nav_count += 1
            continue
        kept_chars += len("".join(s.split()))
    return kept_chars, nav_count


def inspect_transcript_quality(text: str, *, source: str = "") -> tuple[bool, Optional[str]]:
    """Validate transcript content against empty/403/404/anti-bot/paywall/nav-shell failures."""
    if not text or not text.strip():
        return False, "empty_or_too_short"

    low_src = (source or "").lower()
    is_cninfo = "cninfo.com.cn" in low_src or "巨潮公告" in (source or "")

    # Strip leading H8 metadata header lines when inspecting body
    lines = text.splitlines()
    h_start, h_end, _is_fm = _h8_header_slice(lines)
    body = "\n".join(lines[h_end:]) if h_end > 0 and (lines[0].startswith("# ") or _is_fm) else text
    if not is_cninfo:
        head_meta = "\n".join(lines[: min(12, len(lines))]).lower()
        if any(tok in head_meta for tok in ("cninfo.com.cn", "巨潮公告", "巨潮投关")):
            is_cninfo = True

    head4k = body[:4000]
    if _ANTI_BOT_RE.search(head4k):
        return False, "anti_bot_challenge"
    if _HTTP_ERROR_RE.search(head4k[:3000]) or ("404" in head4k[:2000] and "not found" in head4k[:2000].lower()):
        return False, "http_error_page"

    m_pw = _PAYWALL_BODY_RE.search(body)
    if m_pw and not is_cninfo:
        before_pw = body[: m_pw.start()]
        pw_chars, _pw_nav = _substantive_body_stats(before_pw)
        if pw_chars < 1500:
            return False, "paywall_truncated"

    body_chars, nav_count = _substantive_body_stats(body)
    if body_chars < (15 if is_cninfo else 40):
        return False, "empty_or_too_short"

    if is_cninfo:
        return True, None

    if nav_count > 20 and body_chars < 2000:
        return False, "nav_shell_boilerplate"
    if body_chars < 200 and nav_count >= 3:
        return False, "nav_shell_boilerplate"

    return True, None


def clean_web_transcript(content: str, source: str = "") -> str:
    """Strip Yahoo/third-party web navigation & footer boilerplate from fetched transcripts."""
    if not content:
        return content
    low_src = (source or "").lower()
    if "cninfo.com.cn" in low_src or "巨潮公告" in (source or ""):
        return content

    lines = content.splitlines()
    title_line: Optional[str] = None
    pub_line: Optional[str] = None
    for ln in lines[:16]:
        s = ln.strip()
        low = s.lower()
        if title_line is None and low.startswith("title:"):
            title_line = s
        elif pub_line is None and low.startswith("published time:"):
            pub_line = s

    start_idx: Optional[int] = None
    for idx, ln in enumerate(lines):
        if _TRANSCRIPT_START_RE.search(ln):
            start_idx = idx
            break

    if start_idx is not None and start_idx > 0:
        lead_text = "\n".join(lines[:start_idx])
        if start_idx >= 5 or _NAV_NOISE_RE.search(lead_text):
            lines = lines[start_idx:]

    # Truncate paywall blocks immediately even when they appear before 40% of remaining body.
    for idx, ln in enumerate(lines):
        if _PAYWALL_LINE_RE.search(ln):
            lines = lines[:idx]
            break

    # Trim web footer noise near the tail (only if past 40% of remaining body)
    min_footer_idx = max(2, int(len(lines) * 0.4))
    for idx in range(min_footer_idx, len(lines)):
        if _FOOTER_NOISE_RE.search(lines[idx]):
            lines = lines[:idx]
            break

    cleaned = "\n".join(lines).strip()
    meta_prefix: list[str] = []
    if title_line and title_line not in cleaned[:500]:
        meta_prefix.append(title_line)
    if pub_line and pub_line not in cleaned[:500]:
        meta_prefix.append(pub_line)
    if meta_prefix:
        cleaned = "\n".join(meta_prefix) + "\n\n" + cleaned
    return cleaned if len(cleaned) >= 150 else content


def _extract_period(text: str, source: str = "") -> Optional[str]:
    """Parse real reporting period (e.g. 2026Q3 / 2026H1 / 2025FY) from Title, source URL, and body head."""
    raw = text or ""
    title_lines = [ln.strip() for ln in raw.splitlines()[:20] if ln.strip().lower().startswith("title:")]
    head = "\n".join(title_lines) + "\n" + (source or "") + "\n" + raw[:6000]

    # 1) 2026Q3 / 2026 Q3 / FY2026Q3 / FY2026 Q3 / 2026-Q3
    m = re.search(r"\b(?:FY)?(20\d{2})\s*[-_/]?\s*Q([1-4])\b", head, re.I)
    if m:
        return f"{m.group(1)}Q{m.group(2)}"

    # 2) Q3 2026 / Q3 FY2026 / Q3, 2026 / Q3-2026
    m = re.search(r"\bQ([1-4])\s*[-_,/]?\s*(?:FY)?(20\d{2})\b", head, re.I)
    if m:
        return f"{m.group(2)}Q{m.group(1)}"

    # 3) 3Q26 / 3Q2026
    m = re.search(r"\b([1-4])Q(20\d{2}|\d{2})\b", head, re.I)
    if m:
        yr = m.group(2) if len(m.group(2)) == 4 else f"20{m.group(2)}"
        return f"{yr}Q{m.group(1)}"

    # 4) First/Second/Third/Fourth Quarter (of) (fiscal) (FY) 2026
    m = re.search(
        r"\b(first|second|third|fourth)\s+quarter\s+(?:of\s+)?(?:fiscal\s+)?(?:FY)?(20\d{2})\b",
        head,
        re.I,
    )
    if m:
        return f"{m.group(2)}Q{_EN_Q[m.group(1).lower()]}"

    # 5) Chinese quarterly: 2026年第三季度 / 2026年第3季度 / 2026年三季度
    m = re.search(r"(20\d{2})\s*年\s*第?([一二三四1-4])\s*季", head)
    if m:
        return f"{m.group(1)}Q{_CN_Q[m.group(2)]}"

    # 6) Chinese half-year / interim: 2026年半年度 / 2026年中期
    m = re.search(r"(20\d{2})\s*年\s*(?:半年度|中期)", head)
    if m:
        return f"{m.group(1)}H1"

    # 7) 2026H1 / 2026H2 / H1 2026
    m = re.search(r"\b(20\d{2})\s*[-_/]?\s*H([12])\b", head, re.I)
    if m:
        return f"{m.group(1)}H{m.group(2)}"
    m = re.search(r"\bH([12])\s*[-_/,]?\s*(?:FY)?\s*(20\d{2})\b", head, re.I)
    if m:
        return f"{m.group(2)}H{m.group(1)}"

    # 8) Full-year fallback: 2025年度 / FY2025 / Full Year 2025
    m = re.search(r"(20\d{2})\s*年度", head)
    if m:
        return f"{m.group(1)}FY"
    m = re.search(r"\b(?:FY|Full\s+Year)\s*(20\d{2})\b", head, re.I)
    if m:
        return f"{m.group(1)}FY"

    return None


def _bad_page(text: str) -> bool:
    return _is_error_or_challenge_page(text)


def _infer_transcript_tier(source: str) -> str:
    """Infer H8-compliant evidence tier label (`L1` for official CNINFO IR PDFs, `L3` for third-party web)."""
    low = (source or "").lower()
    if "cninfo.com.cn" in low or "巨潮公告" in source:
        return "L1"
    return "L3（单源第三方转写，公告数字对账后升 L1.5）"


_H8_HEADER_MAX_LINES = 12
_H8_FRONTMATTER_RE = re.compile(r"^---\s*$")
_H8_DECOR_SEP_RE = re.compile(r"^\s*[-=*_]{3,}\s*$")
_H8_KEY_VALUE_RE = re.compile(r"^\s*[\w\u4e00-\u9fff -]{1,16}\s*[:：]")
_H8_LEVEL_RE = re.compile(r"层级\s*(?:[:：|｜]|\s)\s*(?:L\s*\d|待重抓|未取得)")
_H8_SOURCE_VAL_RE = re.compile(r"^\s*(?:来源|來源|source)\s*[:：]\s*(.+?)\s*$", re.IGNORECASE)
_H8_URL_VAL_RE = re.compile(r"https?://[^\s)>]+")
_H8_FETCH_VAL_RE = re.compile(
    r"(?:拉取日?|抓取(?:时间|日期)?|fetched(?:\s+at|\s+date)?|date)\s*[:：]\s*(\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
_H8_LEGACY_FETCH_LINE_RE = re.compile(
    r"^(\s*)(?:抓取(?:时间|日期)?|fetched(?:\s+at|\s+date)?)\s*([:：]\s*.+)$",
    re.IGNORECASE,
)


def _h8_header_slice(lines: list[str]) -> tuple[int, int, bool]:
    """Return `(start, end, is_frontmatter)` matching `_transcript_util.header_block()`."""
    if lines and _H8_FRONTMATTER_RE.match(lines[0]):
        limit = min(len(lines), _H8_HEADER_MAX_LINES)
        end = next((i for i in range(1, limit) if _H8_FRONTMATTER_RE.match(lines[i])), limit)
        return 1, end, True
    start = 1 if (lines and lines[0].startswith("# ")) else 0
    end = start
    for idx in range(start, len(lines)):
        if not lines[idx].strip():
            break
        end = idx + 1
        if (end - start) >= _H8_HEADER_MAX_LINES:
            break
    return start, end, False


def ensure_transcript_header(path: Path, *, default_fetch_date: Optional[str] = None) -> bool:
    """Normalize a transcript markdown file's top header to satisfy H8 (来源/URL/拉取日/层级).

    Preserves body line numbers when upgrading legacy `抓取时间:` lines or replacing trailing
    decorative `====` separator lines. Returns True if modified, False if already compliant.
    """
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        return False
    lines = text.splitlines()
    h_start, h_end, is_frontmatter = _h8_header_slice(lines)
    block_text = "\n".join(lines[h_start:h_end])

    has_source = bool(re.search(r"来源", block_text))
    has_url = bool(re.search(r"URL|https?://", block_text, re.I))
    has_fetch = bool(re.search(r"拉取", block_text))
    has_tier = bool(_H8_LEVEL_RE.search(block_text))
    if has_source and has_url and has_fetch and has_tier:
        return False

    source_val = "本地存档"
    for ln in lines[:20]:
        ms = _H8_SOURCE_VAL_RE.match(ln)
        if ms:
            source_val = ms.group(1).strip()
            break

    head30 = "\n".join(lines[:30])
    m_url = _H8_URL_VAL_RE.search(head30)
    url_val = m_url.group(0) if m_url else "本地存档（无公开直链）"

    head20 = "\n".join(lines[:20])
    m_fetch = _H8_FETCH_VAL_RE.search(head20)
    if m_fetch:
        fetch_val = m_fetch.group(1)
    elif default_fetch_date:
        fetch_val = default_fetch_date
    else:
        fetch_val = datetime.date.fromtimestamp(path.stat().st_mtime).isoformat()

    tier_val = _infer_transcript_tier(source_val)
    modified = False

    if not has_fetch:
        for idx in range(h_start, h_end):
            mf = _H8_LEGACY_FETCH_LINE_RE.match(lines[idx])
            if mf:
                lines[idx] = f"{mf.group(1)}拉取日{mf.group(2)}"
                has_fetch = True
                modified = True
                break

    to_add: list[str] = []
    if not has_source:
        to_add.append(f"来源: {source_val}")
    if not has_url:
        to_add.append(f"URL: {url_val}")
    if not has_fetch:
        to_add.append(f"拉取日: {fetch_val}")
    if not has_tier:
        to_add.append(f"层级: {tier_val}")

    if to_add:
        modified = True
        if is_frontmatter:
            lines[1:1] = to_add
        elif h_end > h_start and _H8_DECOR_SEP_RE.match(lines[h_end - 1]):
            lines[h_end - 1] = to_add[0]
            if len(to_add) > 1:
                lines[h_end:h_end] = to_add[1:]
        elif h_end > h_start and any(_H8_KEY_VALUE_RE.match(ln) for ln in lines[h_start:h_end]):
            lines[h_start:h_start] = to_add
        else:
            if lines and lines[0].startswith("# "):
                insert_lines = list(to_add)
                if len(lines) > 1 and lines[1].strip():
                    insert_lines.append("")
                lines[1:1] = insert_lines
            else:
                lines[0:0] = [*to_add, ""]

    if not modified:
        return False
    out_text = "\n".join(lines) + ("\n" if text.endswith("\n") else "")
    atomic_write_text(path, out_text)
    return True


def _period_matches_tag(detected_tag: str, requested_period: Optional[str]) -> bool:
    """Match exact period tags and treat US YYYYFY <-> YYYYQ4 as aliases."""
    if not requested_period:
        return True
    det = detected_tag.strip().upper()
    req = requested_period.strip().upper()
    if det == req:
        return True
    m_det_q = re.fullmatch(r"(20\d{2})Q4", det)
    m_req_fy = re.fullmatch(r"(20\d{2})FY", req)
    if m_det_q and m_req_fy and m_det_q.group(1) == m_req_fy.group(1):
        return True
    m_det_fy = re.fullmatch(r"(20\d{2})FY", det)
    m_req_q = re.fullmatch(r"(20\d{2})Q4", req)
    if m_det_fy and m_req_q and m_det_fy.group(1) == m_req_q.group(1):
        return True
    return False


def _period_sort_key(tag: str) -> tuple[int, int]:
    t = (tag or "").strip().upper()
    m_q = re.fullmatch(r"(20\d{2})Q([1-4])", t)
    if m_q:
        return int(m_q.group(1)), int(m_q.group(2))
    m_h = re.fullmatch(r"(20\d{2})H([12])", t)
    if m_h:
        return int(m_h.group(1)), 2 if m_h.group(2) == "1" else 4
    m_fy = re.fullmatch(r"(20\d{2})FY", t)
    if m_fy:
        return int(m_fy.group(1)), 4
    return (0, 0)


def promote_raw_transcripts(
    tdir: Path,
    *,
    symbol: str = "",
    target_period: Optional[str] = None,
) -> list[dict[str, str]]:
    """Promote valid raw/*.{txt,md} transcripts to top-level {tag}_transcript.md with H8 headers.

    Never overwrites a valid top-level transcript; replaces missing or corrupted shells (403/paywall).
    When target_period is omitted, promotes only the latest valid period to avoid dumping ancient archives.
    """
    raw_dir = tdir / "raw"
    if not raw_dir.is_dir():
        return []

    manifest_map: dict[tuple[str, str], dict[str, str]] = {}
    manifest_path = raw_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
            for row in (mdata.get("rows") or []) if isinstance(mdata, dict) else []:
                if not isinstance(row, dict):
                    continue
                rid = str(row.get("id") or "").strip()
                slug = str(row.get("slug") or "").strip().lower()
                if rid and slug:
                    manifest_map[(rid, slug)] = {
                        "url": str(row.get("url") or "").strip(),
                        "source": str(row.get("source") or "本地存档(raw)").strip(),
                        "checked": str(row.get("checked") or "").strip(),
                    }
        except (OSError, ValueError):
            manifest_map = {}

    norm_req: Optional[str] = None
    if target_period and str(target_period).strip():
        tp = str(target_period).strip().upper()
        m_fy = re.fullmatch(r"FY(20\d{2})(Q[1-4]|H[12])?", tp)
        if m_fy:
            norm_req = f"{m_fy.group(1)}{m_fy.group(2) or 'FY'}"
        else:
            norm_req = tp

    candidates: list[tuple[tuple[int, int], str, Path, str, dict[str, str]]] = []
    for p in sorted(raw_dir.iterdir()):
        if not p.is_file() or p.suffix.lower() not in (".txt", ".md"):
            continue
        try:
            raw_text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        tag = _extract_period(raw_text[:2000], p.name)
        if not tag:
            continue
        if norm_req and not _period_matches_tag(tag, norm_req):
            continue
        ok, _reason = inspect_transcript_quality(raw_text)
        if not ok:
            continue
        meta: dict[str, str] = {}
        m_stem = re.match(r"^(\d+)-([a-z0-9-]+)$", p.stem, re.I)
        if m_stem:
            meta = manifest_map.get((m_stem.group(1), m_stem.group(2).lower()), {})
        candidates.append((_period_sort_key(tag), tag, p, raw_text, meta))

    if not candidates:
        return []

    if norm_req is None:
        max_key = max(c[0] for c in candidates)
        candidates = [c for c in candidates if c[0] == max_key]

    promoted: list[dict[str, str]] = []
    seen_tags: set[str] = set()
    label_sym = symbol or tdir.parent.name
    for _sk, tag, src_path, raw_text, meta in candidates:
        if tag in seen_tags:
            continue
        dst = tdir / f"{tag}_transcript.md"
        if dst.is_file():
            try:
                cur_text = dst.read_text(encoding="utf-8", errors="replace")
                cur_ok, _ = inspect_transcript_quality(cur_text)
                if cur_ok:
                    continue
            except OSError:
                pass

        source_label = meta.get("source") or f"本地存档(raw/{src_path.name})"
        url_val = meta.get("url") or f"local://raw/{src_path.name}"
        if meta.get("url") and meta.get("source"):
            source_label = f"{meta['source']} ({meta['url']})"
        fetch_date = meta.get("checked") or datetime.date.fromtimestamp(src_path.stat().st_mtime).isoformat()
        tier_val = _infer_transcript_tier(source_label)
        header = (
            f"# {label_sym} {tag} transcript\n"
            f"来源: {source_label}\n"
            f"URL: {url_val}\n"
            f"拉取日: {fetch_date}\n"
            f"层级: {tier_val}\n\n"
        )
        tdir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(dst, header + raw_text.lstrip("\ufeff"))
        promoted.append({"from": str(src_path), "to": str(dst), "period": tag})
        seen_tags.add(tag)
    return promoted


def normalize_company_transcripts(tdir: Path) -> list[str]:
    """Ensure all `*_transcript*.md` files under a company's transcripts/ dir meet H8 headers."""
    if not tdir.is_dir():
        return []
    changed: list[str] = []
    for p in sorted(tdir.glob("*_transcript*.md")):
        if ensure_transcript_header(p):
            changed.append(p.name)
    return changed


class TranscriptProvider:
    """Download and archive earnings call transcripts / CN IR minutes."""

    name = "transcript"
    limitations = [
        "A股为巨潮投关/业绩说明会公告 PDF 转文本，非逐字稿",
        "数字以正式财报为准，电话会仅取管理层原话与前瞻指引",
    ]

    def __init__(
        self,
        config: Optional[PipelineConfig] = None,
        store: Optional[IrMaterialsStore] = None,
    ) -> None:
        self.config = config or load_config()
        self.store = store or IrMaterialsStore(self.config.ir_root)

    def supports(self, domain: str, symbol: str) -> bool:
        if domain != "transcript":
            return False
        try:
            return market_code(symbol) in ("cn", "hk", "us")
        except ValueError:
            return False

    def _proxy_kwargs(self) -> dict[str, Any]:
        if self.config.proxy:
            return {"use_proxy": True, "proxy": self.config.proxy}
        return {"use_proxy": False, "proxy": None}

    def _jina(self, url: str, timeout: float = 60.0) -> Optional[str]:
        try:
            text = http_get(
                f"https://r.jina.ai/{url}",
                headers=_JINA_HEADERS,
                timeout=timeout,
                **self._proxy_kwargs(),
            )
        except Exception:
            return None
        return text if text and len(text) > 500 else None

    def _fetch_roic(
        self,
        canon: str,
        req_period: Optional[str] = None,
    ) -> Optional[dict[str, str]]:
        """Fetch full earnings call transcript from roic.ai via Jina Reader."""
        mkt = market_code(canon)
        bare = bare_code(canon)
        if mkt == "hk":
            ticker = f"{str(int(bare)).zfill(4)}.HK"
        else:
            ticker = bare.upper()

        candidates: list[str] = []
        if req_period:
            mq = re.match(r"^(20\d{2})Q([1-4])$", req_period.upper())
            if mq:
                yr, q = mq.group(1), mq.group(2)
                candidates.append(f"https://roic.ai/quote/{ticker}/transcripts/{yr}-year/{q}-quarter")
                candidates.append(f"https://roic.ai/quote/{ticker}/transcripts/{yr}-q{q}-year")
        candidates.append(f"https://roic.ai/quote/{ticker}/transcripts")

        speech_marker_re = re.compile(
            r"\b(?:Operator|Prepared\s+Remarks|Questions?\s+(?:&|and)\s+Answers?|Good\s+(?:morning|afternoon|evening)|Q&A)\b",
            re.IGNORECASE,
        )
        for url in dict.fromkeys(candidates):
            body = self._jina(url, timeout=60.0)
            if not body or _bad_page(body):
                continue
            src_label = f"roic.ai ({url})"
            cleaned = clean_web_transcript(body, src_label)
            if len(cleaned) < 1500:
                continue
            ok_q, _q_reason = inspect_transcript_quality(cleaned, source=src_label)
            if not ok_q:
                continue
            if not speech_marker_re.search(cleaned) and len(cleaned) < 5000:
                continue
            if req_period and url.rstrip("/").endswith("/transcripts"):
                detected = _extract_period(cleaned, url)
                if detected and not _period_matches_tag(detected, req_period):
                    continue
            return {"content": body, "source": src_label}
        return None

    def _fetch_stockanalysis(
        self,
        canon: str,
        req_period: Optional[str] = None,
    ) -> Optional[dict[str, str]]:
        mkt = market_code(canon)
        bare = bare_code(canon)
        idx: Optional[str] = None
        links: list[str] = []

        if mkt == "us":
            direct_base = f"https://stockanalysis.com/stocks/{bare.lower()}/transcripts/"
            try:
                raw_html = http_get(
                    direct_base,
                    headers=_JINA_HEADERS,
                    timeout=30.0,
                    **self._proxy_kwargs(),
                )
            except Exception:
                raw_html = ""
            if raw_html and not _bad_page(raw_html):
                rel_matches = re.findall(
                    rf"/stocks/{re.escape(bare.lower())}/transcripts/\d+-[a-z0-9-]+/",
                    raw_html,
                    re.I,
                )
                links = [f"https://stockanalysis.com{m}" for m in dict.fromkeys(rel_matches)]
            if not links:
                idx = self._jina(direct_base, timeout=60.0)
                if idx and not _bad_page(idx):
                    links = re.findall(
                        r"\((https://stockanalysis\.com/stocks/[^)\s]+/transcripts/[^)\s]+)\)",
                        idx,
                    )
                    links = [lnk for lnk in dict.fromkeys(links) if not lnk.rstrip("/").endswith("/transcripts")]

        if not links:
            if mkt == "hk":
                code4 = str(int(bare)).zfill(4)
                base = f"https://stockanalysis.com/quote/hkg/{code4}/transcripts/"
            else:
                base = f"https://stockanalysis.com/quote/{bare}/transcripts/"
            idx = self._jina(base, timeout=60.0)
            if not idx or _bad_page(idx):
                return None
            links = re.findall(
                r"\((https://stockanalysis\.com/quote/[^)\s]+/transcripts/[^)\s]+)\)",
                idx,
            )
            links = [lnk for lnk in dict.fromkeys(links) if not lnk.rstrip("/").endswith("/transcripts")]

        if not links:
            return None

        chosen = links[0]
        if req_period:
            for lnk in links:
                if _extract_period("", lnk) == req_period:
                    chosen = lnk
                    break

        body = self._jina(chosen, timeout=60.0)
        src_label = f"stockanalysis.com ({chosen})"
        if not body or _bad_page(body):
            return None
        ok_q, _q_reason = inspect_transcript_quality(clean_web_transcript(body, src_label), source=src_label)
        if not ok_q:
            return None
        return {"content": body, "source": src_label}

    def _fetch_yahoo(
        self,
        canon: str,
        *,
        name: Optional[str] = None,
        url: Optional[str] = None,
    ) -> Optional[dict[str, str]]:
        urls: list[str] = []
        if url:
            urls.append(url)
        else:
            y, q = _default_quarter()
            bare = bare_code(canon)
            ticker = f"{str(int(bare)).zfill(4)}.HK" if market_code(canon) == "hk" else bare
            query = f"{name or ''} {ticker} Q{q} {y} earnings call transcript yahoo".strip()
            search_url = f"https://search.yahoo.com/search?p={urllib.parse.quote(query)}"
            raw_search = self._jina(search_url, timeout=40.0)
            if raw_search:
                urls.extend(
                    re.findall(
                        r"https://finance\.yahoo\.com/quote/[^)\s\"']+earnings_call[^)\s\"']*\.html",
                        raw_search,
                    )
                )

        for target_url in dict.fromkeys(urls):
            body = self._jina(target_url, timeout=90.0)
            min_len = 500 if url else 5000
            if body and len(body) > min_len and "Sign in" not in body[:500] and not _bad_page(body):
                src_label = f"direct ({target_url})" if url and "yahoo.com" not in target_url else f"Yahoo Finance ({target_url})"
                ok_q, _q_reason = inspect_transcript_quality(clean_web_transcript(body, src_label), source=src_label)
                if not ok_q:
                    continue
                return {"content": body, "source": src_label}
        return None

    # Search-engine discovery: stockanalysis/Yahoo index pages are JS shells (or 403 behind
    # Cloudflare), so links to the actual transcript pages come from a plain-HTML search SERP.
    _SEARCH_TARGET_DOMAINS: tuple[str, ...] = (
        "fool.com",
        "stockanalysis.com",
        "finance.yahoo.com",
        "seekingalpha.com",
        "aastocks.com",
        "zhitongcaijing.com",
        "gelonghui.com",
        "hket.com",
        "xueqiu.com",
    )

    @staticmethod
    def _decode_search_links(raw: str) -> list[str]:
        """Decode DuckDuckGo redirect links (…/l/?uddg=<urlencoded>) into target URLs."""
        out: list[str] = []
        for m in re.finditer(r"uddg=([^&\"')\s]+)", raw or ""):
            try:
                url = urllib.parse.unquote(m.group(1))
            except Exception:
                continue
            if url.startswith("http") and url not in out:
                out.append(url)
        return out

    def _fetch_search(
        self,
        canon: str,
        *,
        name: Optional[str] = None,
        req_period: Optional[str] = None,
    ) -> Optional[dict[str, str]]:
        """Locate a transcript page through a plain-HTML search result page."""
        mkt = market_code(canon)
        bare = bare_code(canon)
        label = ""
        if req_period:
            m = re.match(r"^(20\d{2})Q([1-4])$", req_period.upper())
            label = f"Q{m.group(2)} {m.group(1)}" if m else req_period
        queries: list[str] = []
        if mkt == "us":
            queries.append(f"{bare} {label} earnings call transcript".strip())
        else:
            code4 = str(int(bare)).zfill(4)
            queries.append(f"{code4}.HK {name or ''} {label} earnings call transcript".strip())
            queries.append(f"{name or code4} {label} 業績 電話會議 紀要".strip())

        for query in queries:
            serp = self._jina(
                f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}",
                timeout=45.0,
            )
            if not serp:
                continue
            for url in self._decode_search_links(serp):
                if not any(dom in url for dom in self._SEARCH_TARGET_DOMAINS):
                    continue
                body = self._jina(url, timeout=75.0)
                if not body or _bad_page(body) or len(body) < 4000:
                    continue
                if "Sign in" in body[:400] or "Subscribe to continue" in body[:4000]:
                    continue
                src_label = f"搜索命中 ({url})"
                ok_q, _q_reason = inspect_transcript_quality(clean_web_transcript(body, src_label), source=src_label)
                if not ok_q:
                    continue
                return {"content": body, "source": src_label}
        return None

    def _fetch_cninfo_ir(
        self,
        canon: str,
        tdir: Path,
        *,
        name: Optional[str] = None,
        req_period: Optional[str] = None,
    ) -> Optional[dict[str, str]]:
        code6 = bare_code(canon)
        queries: list[str] = [
            f"{code6} 投资者关系",
            f"{code6} 业绩说明会",
            f"{code6} 电话会议",
        ]
        if name:
            queries.insert(0, f"{name} 投资者关系")

        tdir.mkdir(parents=True, exist_ok=True)

        for kw in queries:
            try:
                raw = http_get(
                    "https://www.cninfo.com.cn/new/fulltextSearch/full",
                    params={
                        "searchkey": kw,
                        "sdate": "",
                        "edate": "",
                        "isfulltext": "false",
                        "sortName": "nothing",
                        "sortType": "desc",
                        "pageNum": 1,
                        "pageSize": 10,
                        "type": "shj",
                    },
                    headers=_CNINFO_HEADERS,
                    timeout=30.0,
                    use_proxy=False,
                )
                parsed = json.loads(raw)
            except Exception:
                continue

            announcements = parsed.get("announcements") if isinstance(parsed, dict) else None
            if not isinstance(announcements, list):
                continue

            # Filter candidates matching this stock code
            matched_ann: list[dict[str, Any]] = []
            for ann in announcements:
                if not isinstance(ann, dict):
                    continue
                title = re.sub(r"</?em>", "", str(ann.get("announcementTitle") or "")).strip()
                sec_code = str(ann.get("secCode") or "").strip()
                adjunct = str(ann.get("adjunctUrl") or "").strip()
                if not title or not adjunct:
                    continue
                if sec_code != code6 and code6 not in title:
                    continue
                if not any(tag in title for tag in ("投资者关系", "业绩说明会", "电话会议", "调研")):
                    continue
                matched_ann.append({"title": title, "adjunct": adjunct})

            if req_period:
                period_first = [a for a in matched_ann if _extract_period(a["title"]) == req_period]
                if period_first:
                    matched_ann = period_first + [a for a in matched_ann if a not in period_first]

            for ann in matched_ann:
                pdf_url = f"https://static.cninfo.com.cn/{ann['adjunct'].lstrip('/')}"
                pdf_name = Path(ann["adjunct"]).name or f"{code6}_ir.pdf"
                pdf_path = tdir / pdf_name
                txt_path = pdf_path.with_suffix(".txt")
                try:
                    pdf_bytes = http_get_bytes(
                        pdf_url,
                        headers=_CNINFO_HEADERS,
                        timeout=120.0,
                        use_proxy=False,
                    )
                    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
                        continue
                    pdf_path.write_bytes(pdf_bytes)
                    self.store.pdf_to_txt(pdf_path, txt_path, min_pages=1, min_chars=50)
                    content = txt_path.read_text(encoding="utf-8")
                    return {
                        "content": content,
                        "source": f"巨潮公告 {ann['title']} ({pdf_url})",
                        "pdf_path": str(pdf_path),
                    }
                except Exception:
                    pdf_path.unlink(missing_ok=True)
                    txt_path.unlink(missing_ok=True)
                    continue
        return None

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        if domain != "transcript":
            raise CallerError(f"TranscriptProvider only supports domain='transcript', got {domain!r}")

        canon = canonical_symbol(symbol)
        mkt = market_code(canon)
        if mkt not in ("cn", "hk", "us"):
            raise CallerError(f"TranscriptProvider does not support market {mkt!r} ({canon})")

        name = str(params.get("name")).strip() if params.get("name") else None
        raw_period = params.get("period")
        req_period: Optional[str] = None
        if raw_period is not None and str(raw_period).strip():
            try:
                req_period = sanitize_period_token(str(raw_period).strip().upper())
            except ValueError as exc:
                raise CallerError(f"Invalid transcript period: {raw_period!r}") from exc
        transcript_url = str(params.get("transcript_url")).strip() if params.get("transcript_url") else None
        force = bool(params.get("force", False)) or (params.get("use_cache", True) is False)

        tdir = self.store.transcript_dir(canon)
        tdir.mkdir(parents=True, exist_ok=True)
        if not transcript_url and not force:
            promote_raw_transcripts(tdir, symbol=canon, target_period=req_period)
        existing = sorted(tdir.glob("*_transcript.md"))

        def _is_valid_local(p: Path) -> bool:
            try:
                txt = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return False
            ok_local, _ = inspect_transcript_quality(txt)
            return ok_local

        # 0) Local archive check: never short-circuit when transcript_url or force/no-cache;
        # when period is explicitly requested, only return a quality-verified period match
        # (including US YYYYFY <-> YYYYQ4 alias).
        if existing and not transcript_url and not force:
            valid_existing = [p for p in existing if _is_valid_local(p)]
            if req_period:
                matched = [
                    p
                    for p in valid_existing
                    if _period_matches_tag(p.name[: -len("_transcript.md")], req_period)
                ]
                if matched:
                    chosen_local = matched[-1]
                    chosen_tag = chosen_local.name[: -len("_transcript.md")]
                    ensure_transcript_header(chosen_local)
                    return Envelope(
                        domain="transcript",
                        symbol=canon,
                        provider=self.name,
                        data={
                            "kind": "file",
                            "path": str(chosen_local),
                            "files": [str(p) for p in valid_existing],
                            "period": chosen_tag,
                            "source": "本地存档",
                        },
                        ccy=default_currency(canon),
                        notes=[f"命中本地存档 {chosen_tag}，重取可传 use_cache=False"],
                    )
            elif valid_existing:
                latest = valid_existing[-1]
                ensure_transcript_header(latest)
                latest_tag = latest.name[: -len("_transcript.md")]
                return Envelope(
                    domain="transcript",
                    symbol=canon,
                    provider=self.name,
                    data={
                        "kind": "file",
                        "path": str(latest),
                        "files": [str(p) for p in valid_existing],
                        "period": latest_tag,
                        "source": "本地存档",
                    },
                    ccy=default_currency(canon),
                    notes=[f"命中本地存档 ({latest_tag})，指定新季请传 period 或 use_cache=False"],
                )

        # 1) Online retrieval
        tried: list[str] = []
        result: Optional[dict[str, str]] = None

        if transcript_url:
            host = urllib.parse.urlparse(transcript_url).netloc or transcript_url
            tried.append(host)
            result = self._fetch_yahoo(canon, name=name, url=transcript_url)

        if result is None and mkt in ("hk", "us"):
            tried.append("roic.ai")
            result = self._fetch_roic(canon, req_period=req_period)
            if result is None:
                tried.append("stockanalysis.com")
                result = self._fetch_stockanalysis(canon, req_period=req_period)
            if result is None:
                tried.append("搜索直连(DDG)")
                result = self._fetch_search(canon, name=name, req_period=req_period)
            if result is None:
                tried.append("Yahoo Finance")
                result = self._fetch_yahoo(canon, name=name)

        if result is None and mkt == "cn":
            tried.append("巨潮投关公告")
            result = self._fetch_cninfo_ir(canon, tdir, name=name, req_period=req_period)

        # 2) Persist & return (only if content passes transcript quality gate)
        if result is not None:
            cleaned_content = clean_web_transcript(result["content"], result.get("source", ""))
            ok_final, final_reason = inspect_transcript_quality(cleaned_content, source=result.get("source", ""))
            if not ok_final:
                tried.append(f"quality_rejected:{final_reason}")
                result = None

        if result is not None:
            cleaned_content = clean_web_transcript(result["content"], result.get("source", ""))
            detected = _extract_period(cleaned_content, result.get("source", ""))
            notes: list[str] = [f"已在线获取并存档至 {tdir}"]
            if detected:
                tag = detected
                if req_period and detected != req_period:
                    notes.append(
                        f"告警：抓取内容期号 ({detected}) 与请求期 ({req_period}) 不一致，已按正文实际期号落盘"
                    )
            elif req_period:
                tag = req_period
                notes.append(f"正文未识别到期号，暂按请求期 {req_period} 命名，请人工核对正文首段")
            else:
                y, q = _default_quarter()
                tag = f"{y}Q{q}"
                notes.append(f"告警：正文未识别到期号，暂按当前日期推断 {tag}，引用前务必核对正文首句")

            try:
                safe_tag = sanitize_period_token(tag)
            except ValueError as exc:
                raise CallerError(f"Invalid transcript period tag: {tag!r}") from exc
            today_str = datetime.date.today().isoformat()
            out_path = tdir / f"{safe_tag}_transcript.md"
            url_match = re.search(r"https?://[^\s)]+", result["source"])
            url_val = url_match.group(0) if url_match else result["source"]
            tier_val = _infer_transcript_tier(result["source"])
            header = (
                f"# {canon} {safe_tag} transcript\n"
                f"来源: {result['source']}\n"
                f"URL: {url_val}\n"
                f"拉取日: {today_str}\n"
                f"层级: {tier_val}\n\n"
            )
            atomic_write_text(out_path, header + cleaned_content)
            tag = safe_tag

            data: dict[str, Any] = {
                "kind": "file",
                "path": str(out_path),
                "period": tag,
                "source": result["source"],
                "tier": "L1" if tier_val.startswith("L1") else "L3",
            }
            if result.get("pdf_path"):
                data["pdf_path"] = result["pdf_path"]

            return Envelope(
                domain="transcript",
                symbol=canon,
                provider=self.name,
                data=data,
                as_of=today_str,
                ccy=default_currency(canon),
                notes=notes,
            )

        # 3) All sources exhausted: explicit report & manual retrieval guide
        return Envelope(
            domain="transcript",
            symbol=canon,
            provider=self.name,
            data={"kind": "none", "files": [], "period": None},
            ccy=default_currency(canon),
            notes=[
                f"已试源均无结果：{', '.join(tried) if tried else '无可用源'}。",
                "人工检索指引：A股请搜索「公司名 业绩说明会纪要 / 投资者关系活动记录表」；"
                "港股/美股请检索 Yahoo Finance Earnings Calls 或 Seeking Alpha / Motley Fool，"
                f"取得后存至 {tdir}/{{YYYYQN}}_transcript.md 即可被本域自动命中。",
            ],
        )
