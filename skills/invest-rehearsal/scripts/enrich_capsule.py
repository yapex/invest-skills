#!/usr/bin/env python3
"""Host-side, strictly time-locked capsule v2 enricher (isolated rehearsal_ir ONLY).

Enriches a case/as_of snapshot with three strictly pre-`as_of` material classes:
1. Historical earnings call transcripts / CN investor-relations Q&A (`transcripts/{YYYYQN}_{YYYY-MM-DD}_transcript.md`)
2. Official L1 announcement index (`announcements/{as_of}_announcements_index.json`)
3. Hard-cleaned historical external intel (`{as_of}_historical_intel.md`) via Google News RSS `before:as_of`

Zero writes to production ir-materials / invest-db / wiki stores.
"""

from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import html
import json
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from schema import CaseSpec, load_cases, resolve_skill_dir, resolve_work_root  # noqa: E402

DATA_PIPELINE_SCRIPTS = resolve_skill_dir("data-pipeline") / "scripts"
if str(DATA_PIPELINE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(DATA_PIPELINE_SCRIPTS))

_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
_ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_YEAR_4_RE = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_MODERN_FOOTER_RE = re.compile(
    r"(?:copyright|©|all rights reserved|published\s+time|updated|related\s+articles|trending\s+tickers|market\s+cap|stock\s+lists|more\s+news|disclaimer)",
    re.IGNORECASE,
)
_EN_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_EN_DATE_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+(\d{1,2}),?\s+(20\d{2})\b",
    re.IGNORECASE,
)
_BLOCKED_INTEL_DOMAINS = (
    "wikipedia.org",
    "baike.baidu.com",
    "finance.yahoo.com/quote",
    "xueqiu.com/s/",
    "eastmoney.com/quote",
    "investing.com/equities",
    "seekingalpha.com/symbol",
)
_BLOCKED_INTEL_SOURCES = ("维基百科", "wikipedia", "百度百科", "baidu baike")
_RETROSPECTIVE_RE = re.compile(
    r"(?:\byears?\s+later\b|\bin\s+hindsight\b|\blooking\s+back\b|\bupdated\s+(?:in|on)\s+20\d{2}\b|"
    r"\beditor['’]?s\s+note\b|回过头看|事后来看|几年后|更新于\s*20\d{2})",
    re.IGNORECASE,
)
_US_ENGLISH_NAMES = {"AAPL": "Apple", "IBM": "IBM"}
_SEC_ANN_FORMS = frozenset({
    "10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "8-K/A",
    "DEF 14A", "20-F", "6-K", "SC 13D", "SC 13G", "NT 10-K", "NT 10-Q",
})


def _ir_dir_name(symbol: str, market: str) -> str:
    raw = symbol.strip()
    if market == "us":
        code = raw[2:] if raw.lower().startswith("us") else raw
        return f"us{code.upper()}"
    if market == "hk":
        code = raw[2:] if raw.lower().startswith("hk") else raw
        return f"hk{code.zfill(5)}"
    return raw.lower()


def _bare_code(symbol: str, market: str) -> str:
    raw = symbol.strip()
    if market == "us":
        return (raw[2:] if raw.lower().startswith("us") else raw).upper()
    if market == "hk":
        return (raw[2:] if raw.lower().startswith("hk") else raw).zfill(5)
    return raw[2:] if raw[:2].lower() in ("sh", "sz", "bj") else raw


def _parse_en_date(text: str) -> Optional[str]:
    for m in _EN_DATE_RE.finditer(text or ""):
        mon = _EN_MONTHS.get(m.group(1).lower())
        if not mon:
            continue
        try:
            d = dt.date(int(m.group(3)), mon, int(m.group(2)))
            return d.isoformat()
        except ValueError:
            continue
    return None


def _html_to_text(raw_html: str) -> str:
    txt = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header)[^>]*>.*?</\1>", "\n", raw_html or "")
    txt = re.sub(r"(?i)<br\s*/?>", "\n", txt)
    txt = re.sub(r"(?i)</(?:p|div|li|h[1-6]|tr|section|article)>", "\n", txt)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in txt.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _strip_modern_tail(text: str) -> str:
    lines = text.splitlines()
    min_tail = max(10, int(len(lines) * 0.45))
    cut_markers = re.compile(
        r"^(?:more news|market movers|stock lists|disclaimer|related quotes|recommended stories|terms and privacy|unlock non-us)\b",
        re.IGNORECASE,
    )
    for idx in range(min_tail, len(lines)):
        if cut_markers.search(lines[idx].strip()):
            lines = lines[:idx]
            break
    return "\n".join(lines).strip()


def _clean_and_check_transcript(
    text: str,
    *,
    as_of: str,
    forbidden_regex: str,
) -> tuple[Optional[str], Optional[str]]:
    """Return `(cleaned_text, None)` if clean, else `(None, drop_reason)`."""
    cutoff_year = int(as_of[:4])
    cleaned = _strip_modern_tail(text)
    if len(cleaned) < 400:
        return None, "too_short"

    kept: list[str] = []
    for ln in cleaned.splitlines():
        s = ln.strip()
        if not s:
            kept.append("")
            continue
        if _MODERN_FOOTER_RE.search(s):
            years = [int(y) for y in _YEAR_4_RE.findall(s)]
            dates = _ISO_DATE_RE.findall(s)
            if any(y >= cutoff_year + 2 for y in years) or any(d > as_of for d in dates):
                continue
        kept.append(ln)
    body = "\n".join(kept).strip()
    if len(body) < 400:
        return None, "too_short_after_footer_strip"

    pat = re.compile(forbidden_regex)
    m = pat.search(body)
    if m:
        return None, f"forbidden_regex:{m.group(0)}"
    return body, None


def _clean_intel_item(
    title: str,
    desc: str,
    link: str,
    source_name: str,
    source_url: str,
    pub_date_raw: str,
    *,
    as_of: str,
    forbidden_regex: str,
) -> tuple[Optional[dict[str, str]], Optional[str]]:
    """Three fail-closed gates for Google News RSS items."""
    # Gate 1: Exact pub_date <= as_of + blocked evergreen/quote domains
    if not pub_date_raw:
        return None, "missing_pub_date"
    try:
        parsed_dt = email.utils.parsedate_to_datetime(pub_date_raw)
        if parsed_dt.tzinfo is not None:
            parsed_dt = parsed_dt.astimezone(dt.timezone(dt.timedelta(hours=8)))
        pub_date = parsed_dt.date().isoformat()
    except (TypeError, ValueError):
        return None, "bad_pub_date"
    if pub_date > as_of:
        return None, "future_pub_date"

    low_link = f"{link} {source_url}".lower()
    low_src = (source_name or "").lower()
    if any(dom in low_link for dom in _BLOCKED_INTEL_DOMAINS):
        return None, "blocked_domain"
    if any(bs in low_src for bs in _BLOCKED_INTEL_SOURCES):
        return None, "blocked_source"

    # Gate 2: HTML strip + forbidden regex + retrospective framing + future year (> cutoff_year) + future ISO date
    clean_title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", title or ""))).strip()
    clean_desc = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", desc or ""))).strip()
    if not clean_title:
        return None, "empty_title"
    norm_t = re.sub(r"\W+", "", clean_title.lower())
    norm_d = re.sub(r"\W+", "", clean_desc.lower())
    norm_s = re.sub(r"\W+", "", (source_name or "").lower())
    if not norm_d or norm_d == norm_t or norm_d == norm_t + norm_s or clean_desc.startswith(clean_title):
        clean_desc = ""

    combined = f"{clean_title}\n{clean_desc}\n{source_name}"
    pat = re.compile(forbidden_regex)
    m = pat.search(combined)
    if m:
        return None, f"forbidden_regex:{m.group(0)}"

    mr = _RETROSPECTIVE_RE.search(combined)
    if mr:
        return None, f"retrospective:{mr.group(0)}"

    cutoff_year = int(as_of[:4])
    for y_s in _YEAR_4_RE.findall(combined):
        if int(y_s) > cutoff_year:
            return None, f"future_year:{y_s}"
    for d_s in _ISO_DATE_RE.findall(combined):
        if d_s > as_of:
            return None, f"future_iso_date:{d_s}"

    return {
        "date": pub_date,
        "title": clean_title,
        "desc": clean_desc[:240],
        "source": source_name.strip() or "RSS",
        "link": link.strip(),
    }, None


def _reconcile_us_call_date(call_date: str, notices: list[dict[str, str]]) -> tuple[str, str]:
    """Cross-check web transcript date against official SEC 8-K Item 2.02 release date."""
    try:
        cd = dt.date.fromisoformat(call_date)
    except ValueError:
        return call_date, ""
    best_delta: Optional[int] = None
    best_date = ""
    for n in notices or []:
        title = str(n.get("title") or "")
        if "8-K" not in title or "2.02" not in title:
            continue
        nd_s = str(n.get("date") or "")[:10]
        try:
            nd = dt.date.fromisoformat(nd_s)
        except ValueError:
            continue
        delta = (cd - nd).days
        if 0 < delta <= 45 and (best_delta is None or delta < best_delta):
            best_delta = delta
            best_date = nd_s
    if best_delta is not None and best_delta > 10 and best_date:
        return best_date, f"SEC 8-K Item 2.02 核实；源站转载日: {call_date}"
    return call_date, ""


def _extract_def14a_sections(text: str, max_chars: int = 3200) -> str:
    """Extract Board recommendations, shareholder proposals, exec comp KPIs, ownership, and audit fees from DEF 14A."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    buckets: list[tuple[str, re.Pattern[str], int, int]] = [
        (
            "董事会建议与股东提案",
            re.compile(
                r"(?:proposal\s+(?:no\.?\s*)?\d+|the\s+board\s+recommends\s+a\s+vote|"
                r"statement\s+in\s+opposition|board\s+recommendation|shareholder\s+proposal|"
                r"advisory\s+vote\s+to\s+approve\s+executive)",
                re.IGNORECASE,
            ),
            1,
            1200,
        ),
        (
            "高管薪酬与考核指标（CD&A）",
            re.compile(
                r"(?:compensation\s+discussion\s+and\s+analysis|annual\s+cash\s+incentive|"
                r"performance\s+metrics?|total\s+shareholder\s+return|\btsr\b|summary\s+compensation\s+table|"
                r"operating\s+income.{0,45}(?:target|metric|goal)|net\s+sales.{0,45}(?:target|metric|goal)|"
                r"named\s+executive\s+officers?|chief\s+executive\s+officer.{0,30}\$)",
                re.IGNORECASE,
            ),
            1,
            1100,
        ),
        (
            "董事会独立性、主要股东与审计费用",
            re.compile(
                r"(?:independent\s+directors?|lead\s+independent|security\s+ownership\s+of\s+certain\s+beneficial|"
                r"beneficially\s+owns|audit\s+fees|ernst\s*&\s*young|pricewaterhousecoopers|\bpwc\b|deloitte|kpmg)",
                re.IGNORECASE,
            ),
            1,
            950,
        ),
    ]
    out_parts: list[str] = []
    total_len = 0
    for heading, pat, ctx_after, sec_cap in buckets:
        picked: list[str] = []
        seen: set[str] = set()
        sec_len = 0
        for idx, ln in enumerate(lines):
            if not pat.search(ln):
                continue
            for j in range(idx, min(len(lines), idx + 1 + ctx_after)):
                cand = lines[j][:240]
                key = re.sub(r"\W+", "", cand.lower())[:60]
                if len(key) < 10 or key in seen:
                    continue
                if sec_len + len(cand) + 3 > sec_cap and picked:
                    break
                seen.add(key)
                picked.append(f"- {cand}")
                sec_len += len(cand) + 3
            if sec_len >= sec_cap:
                break
        if picked:
            blk = f"### {heading}\n" + "\n".join(picked)
            if total_len + len(blk) + 2 > max_chars and out_parts:
                rem = max_chars - total_len - 2
                if rem > 120:
                    out_parts.append(blk[:rem].rsplit("\n", 1)[0])
                break
            out_parts.append(blk)
            total_len += len(blk) + 2
    return "\n\n".join(out_parts).strip()


def _extract_8k_summary(text: str, *, item_tag: str, max_chars: int = 580) -> str:
    """Extract concise non-boilerplate key facts from an SEC 8-K filing."""
    boilerplate = re.compile(
        r"^(?:form\s+8-k|current\s+report|pursuant\s+to\s+section|commission\s+file|"
        r"check\s+the\s+appropriate|signatures|date\s+of\s+report|exact\s+name|"
        r"written\s+communications|soliciting\s+material|pre-commencement|item\s+9\.01|"
        r"\(exhibit|exhibit\s+\d|index\s+to\s+exhibits)",
        re.IGNORECASE,
    )
    key_re = re.compile(
        r"(?:item\s+(?:5\.07|5\.02|2\.02|8\.01)|votes?\s+(?:for|against|cast)|abstain|broker\s+non|"
        r"elected|appointed|resigned|retired|retire|depart|dividend|repurchase|authorization|"
        r"share\s+repurchase|capital\s+return|notes\s+due|billion|million|approved|defeated|passed|"
        r"director|chief\s+(?:executive|financial|operating)|board\s+of\s+directors|compensation)",
        re.IGNORECASE,
    )
    lines = [ln.strip() for ln in (text or "").splitlines() if len(ln.strip()) >= 12]
    start_idx = 0
    for idx, ln in enumerate(lines):
        if re.search(rf"item\s+{re.escape(item_tag)}", ln, re.IGNORECASE):
            start_idx = idx
            break
    picked: list[str] = []
    seen: set[str] = set()
    used = 0
    for ln in lines[start_idx:]:
        if boilerplate.search(ln):
            continue
        if not key_re.search(ln) and not picked:
            continue
        cand = ln[:220]
        key = re.sub(r"\W+", "", cand.lower())[:55]
        if key in seen:
            continue
        if used + len(cand) + 3 > max_chars and picked:
            break
        seen.add(key)
        picked.append(f"  - {cand}")
        used += len(cand) + 3
        if len(picked) >= 5:
            break
    return "\n".join(picked)


def _write_spoiler_audit(
    *,
    work_root: Path,
    case_id: str,
    symbol: str,
    as_of: str,
    bucket_stats: dict[str, dict[str, Any]],
    kept_by_bucket: dict[str, list[dict[str, str]]],
    dropped_samples: list[dict[str, str]],
) -> Path:
    """Write isolated pre-box spoiler audit dossier strictly outside rehearsal_ir/ and capsules/."""
    audit_dir = work_root / "audit" / case_id
    audit_dir.mkdir(parents=True, exist_ok=True)
    out_path = audit_dir / f"{as_of}_spoiler_audit.md"
    lines = [
        f"# 防剧透预筛审计单 · `{case_id}`（`{symbol}` · `as_of={as_of}`）",
        "",
        "> 隔离红线：本文件仅存放于 `audit/`，严禁拷入 `rehearsal_ir/` 或 GeminiDock 沙盒。",
        "",
        "## 1. 分桶清洗统计（三道 Fail-Closed 闸门）",
        "| 主题桶 | 原始命中 | 留存 | 丢弃原因统计 |",
        "|---|---:|---:|---|",
    ]
    for bk, st in bucket_stats.items():
        d_json = json.dumps(st.get("dropped") or {}, ensure_ascii=False)
        lines.append(f"| `{bk}` | {st.get('raw', 0)} | {st.get('kept', 0)} | `{d_json}` |")
    lines.extend(["", "## 2. 放行入盒的 L3 外部情报清单（按桶）"])
    for bk, items in kept_by_bucket.items():
        lines.append(f"\n### `{bk}`（{len(items)} 条）")
        if not items:
            lines.append("- （无留存条目）")
        for it in items:
            lines.append(f"- [{it.get('date', '')}] **{it.get('title', '')}**（{it.get('source', '')}）")
    lines.extend(["", "## 3. 拦截丢弃样本（前 15 条，供人工复核无漏网/无误杀）"])
    if not dropped_samples:
        lines.append("- （本轮无丢弃样本）")
    for ds in dropped_samples[:15]:
        lines.append(f"- `{ds.get('reason', '')}` [{ds.get('bucket', '')}] {ds.get('date', '')} {ds.get('title', '')}")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def _period_from_slug(slug: str) -> Optional[str]:
    m = re.search(r"q([1-4])[-_](20\d{2})", slug, re.I)
    if m:
        return f"{m.group(2)}Q{m.group(1)}"
    m2 = re.search(r"(20\d{2})[-_]q([1-4])", slug, re.I)
    if m2:
        return f"{m2.group(1)}Q{m2.group(2)}"
    return None


def _quarter_candidates_before(as_of: str, count: int = 4) -> list[str]:
    d = dt.date.fromisoformat(as_of)
    yr, mo = d.year, d.month
    # Latest quarter likely already reported by `as_of`
    if mo >= 11:
        q, y = 3, yr
    elif mo >= 8:
        q, y = 2, yr
    elif mo >= 5:
        q, y = 1, yr
    elif mo >= 3:
        q, y = 4, yr - 1
    else:
        q, y = 3, yr - 1
    out: list[str] = []
    for _ in range(count):
        out.append(f"{y}Q{q}")
        q -= 1
        if q == 0:
            q = 4
            y -= 1
    return out


def _infer_cn_period(title: str, pub_date: str) -> str:
    m = re.search(r"(20\d{2})\s*年\s*第?([一二三四1-4])\s*季", title)
    if m:
        qn = {"一": "1", "二": "2", "三": "3", "四": "4"}.get(m.group(2), m.group(2))
        return f"{m.group(1)}Q{qn}"
    m2 = re.search(r"(20\d{2})\s*年\s*(?:半年度|中期)", title)
    if m2:
        return f"{m2.group(1)}H1"
    m3 = re.search(r"(20\d{2})\s*年度?", title)
    if m3 and ("业绩说明会" in title or "年报" in title or "年度" in title):
        return f"{m3.group(1)}FY"
    d = dt.date.fromisoformat(pub_date)
    if d.month <= 4:
        return f"{d.year}Q1" if ("一季" in title or d.month == 4 and d.day >= 25) else f"{d.year - 1}FY"
    if d.month <= 7:
        return f"{d.year}Q1"
    if d.month <= 10:
        return f"{d.year}H1" if d.month <= 9 else f"{d.year}Q3"
    return f"{d.year}Q3"


def _write_transcript_md(
    dst: Path,
    *,
    canon_sym: str,
    period: str,
    pub_date: str,
    source: str,
    url: str,
    tier: str,
    body: str,
) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    header = (
        f"# {canon_sym} {period} transcript\n"
        f"来源: {source}\n"
        f"URL: {url}\n"
        f"发布日期: {pub_date}\n"
        f"拉取日期: {dt.date.today().isoformat()}\n"
        f"层级: {tier}\n"
        f"---\n\n"
    )
    dst.write_text(header + body.strip() + "\n", encoding="utf-8")


def _extract_us_page_call_date(raw_html: str, cleaned_text: str, period: Optional[str] = None) -> Optional[str]:
    for pat in (
        r'"datePublished"\s*:\s*"(20\d{2}-\d{2}-\d{2})',
        r'"uploadDate"\s*:\s*"(20\d{2}-\d{2}-\d{2})',
        r'property="article:published_time"\s+content="(20\d{2}-\d{2}-\d{2})',
        r'"date"\s*:\s*"(20\d{2}-\d{2}-\d{2})',
    ):
        m = re.search(pat, raw_html or "")
        if m:
            return m.group(1)
    head = "\n".join(cleaned_text.splitlines()[:30])
    d_en = _parse_en_date(head)
    if d_en:
        return d_en
    m_iso = _ISO_DATE_RE.search(head)
    if m_iso:
        return m_iso.group(1)
    valid_yrs = {int(period[:4]), int(period[:4]) + 1} if (period and period[:4].isdigit()) else set()
    for d_s in _ISO_DATE_RE.findall(raw_html or ""):
        if not valid_yrs or int(d_s[:4]) in valid_yrs:
            return d_s
    for m_en in _EN_DATE_RE.finditer(raw_html or ""):
        cand = _parse_en_date(m_en.group(0))
        if cand and (not valid_yrs or int(cand[:4]) in valid_yrs):
            return cand
    return None


def _enrich_transcripts_us(
    case: CaseSpec,
    as_of: str,
    tx_dir: Path,
    *,
    cfg: Any,
    limit: int = 2,
    ann_notices: Optional[list[dict[str, str]]] = None,
) -> dict[str, Any]:
    try:
        from core.http_client import http_get
        from providers.transcript import clean_web_transcript
    except ImportError as exc:
        raise RuntimeError("enrich_capsule 需在 data-pipeline 环境下运行") from exc

    bare = _bare_code(case.symbol, "us").lower()
    eff_regex = case.effective_forbidden_regex(as_of)
    pkw = {"use_proxy": bool(cfg.proxy), "proxy": cfg.proxy}
    existing = sorted(tx_dir.glob("*_transcript.md"))
    valid_existing = [
        p.name for p in existing
        if any(d <= as_of for d in _ISO_DATE_RE.findall(p.name))
        and dt.date.fromisoformat(max(_ISO_DATE_RE.findall(p.name))) >= dt.date.fromisoformat(as_of) - dt.timedelta(days=200)
    ]
    newest_valid = max(
        (d for fn in valid_existing for d in _ISO_DATE_RE.findall(fn) if d <= as_of),
        default="",
    )
    has_recent_call = bool(
        newest_valid and dt.date.fromisoformat(newest_valid) >= dt.date.fromisoformat(as_of) - dt.timedelta(days=55)
    )
    if len(valid_existing) >= limit and has_recent_call:
        return {"ok": True, "reused": len(valid_existing), "saved": [], "dropped": []}

    saved: list[str] = []
    dropped: list[dict[str, str]] = []
    min_date = (dt.date.fromisoformat(as_of) - dt.timedelta(days=480)).isoformat()
    cutoff_yr = int(as_of[:4])
    idx_url = f"https://stockanalysis.com/stocks/{bare}/transcripts/"
    try:
        idx_html = http_get(idx_url, headers={"User-Agent": _UA}, timeout=30.0, **pkw)
    except Exception as exc:
        return {"ok": False, "error": f"index_fetch_failed: {exc}", "saved": [], "dropped": []}

    matches = list(dict.fromkeys(re.findall(rf"/stocks/{re.escape(bare)}/transcripts/(\d+-[a-z0-9-]+)/", idx_html, re.I)))
    # Filter to candidate slugs around [cutoff_yr-2, cutoff_yr] so we don't fetch irrelevant years.
    cand_slugs: list[tuple[str, str]] = []
    for slug in matches:
        per = _period_from_slug(slug)
        if not per:
            continue
        py = int(per[:4])
        if cutoff_yr - 2 <= py <= cutoff_yr:
            cand_slugs.append((per, slug))
    cand_slugs.sort(key=lambda item: item[0], reverse=True)

    kept_count = 0
    for per, slug in cand_slugs:
        if kept_count >= limit:
            break
        # Skip if already fetched for this exact period AND strictly <= as_of
        existing_per = [
            p for p in tx_dir.glob(f"{per}_*_transcript.md")
            if any(d <= as_of for d in _ISO_DATE_RE.findall(p.name))
        ]
        if existing_per:
            kept_count += 1
            continue
        url = f"https://stockanalysis.com/stocks/{bare}/transcripts/{slug}/"
        try:
            page_html = http_get(url, headers={"User-Agent": _UA}, timeout=30.0, **pkw)
        except Exception as exc:
            dropped.append({"slug": slug, "reason": f"fetch_error:{exc}"})
            continue
        plain = _html_to_text(page_html)
        cleaned = clean_web_transcript(plain, f"stockanalysis.com ({url})")
        call_date = _extract_us_page_call_date(page_html, cleaned, period=per)
        if not call_date:
            dropped.append({"slug": slug, "reason": "missing_call_date"})
            continue
        call_date, date_note = _reconcile_us_call_date(call_date, ann_notices or [])
        if call_date > as_of or call_date < min_date:
            continue
        checked, reason = _clean_and_check_transcript(cleaned, as_of=as_of, forbidden_regex=eff_regex)
        if not checked:
            dropped.append({"slug": slug, "reason": reason or "clean_failed"})
            continue
        dst = tx_dir / f"{per}_{call_date}_transcript.md"
        pub_disp = f"{call_date}（{date_note}）" if date_note else call_date
        _write_transcript_md(
            dst,
            canon_sym=case.symbol,
            period=per,
            pub_date=pub_disp,
            source="stockanalysis.com（第三方转写，与财报对账后作 L1.5）",
            url=url,
            tier="L1.5",
            body=checked,
        )
        saved.append(dst.name)
        kept_count += 1

    return {"ok": kept_count > 0 or bool(valid_existing), "saved": saved, "dropped": dropped}


def _enrich_transcripts_hk(
    case: CaseSpec,
    as_of: str,
    tx_dir: Path,
    *,
    cfg: Any,
    limit: int = 2,
) -> dict[str, Any]:
    try:
        from providers.transcript import TranscriptProvider, clean_web_transcript
    except ImportError as exc:
        raise RuntimeError("enrich_capsule 需在 data-pipeline 环境下运行") from exc

    tp = TranscriptProvider(config=cfg)
    saved: list[str] = []
    dropped: list[dict[str, str]] = []
    kept_count = 0
    for per in _quarter_candidates_before(as_of, count=5):
        if kept_count >= limit:
            break
        existing_per = list(tx_dir.glob(f"{per}_*_transcript.md"))
        if existing_per:
            if any(d <= as_of for d in _ISO_DATE_RE.findall(existing_per[0].name)):
                kept_count += 1
            continue
        try:
            res = tp._fetch_roic(case.symbol, req_period=per)
        except Exception as exc:
            dropped.append({"period": per, "reason": f"fetch_error:{exc}"})
            continue
        if not res:
            dropped.append({"period": per, "reason": "roic_none"})
            continue
        raw = res["content"]
        src_url = res["source"]
        cleaned = clean_web_transcript(raw, src_url)
        head = "\n".join(cleaned.splitlines()[:35])
        call_date = _parse_en_date(head)
        if not call_date:
            m_iso = _ISO_DATE_RE.search(head)
            call_date = m_iso.group(1) if m_iso else None
        if call_date and call_date > as_of:
            dropped.append({"period": per, "reason": f"future_call_date:{call_date}"})
            continue
        if not call_date:
            yr, qn = int(per[:4]), int(per[-1])
            approx = {
                1: f"{yr}-05-20",
                2: f"{yr}-08-25",
                3: f"{yr}-11-20",
                4: f"{yr + 1}-03-28",
            }[qn]
            if approx > as_of:
                dropped.append({"period": per, "reason": "missing_date_and_approx_future"})
                continue
            call_date = approx
        checked, reason = _clean_and_check_transcript(cleaned, as_of=as_of, forbidden_regex=case.forbidden_future_regex)
        if not checked:
            dropped.append({"period": per, "reason": reason or "clean_failed"})
            continue
        dst = tx_dir / f"{per}_{call_date}_transcript.md"
        _write_transcript_md(
            dst,
            canon_sym=case.symbol,
            period=per,
            pub_date=call_date,
            source="roic.ai（第三方转写，与财报对账后作 L1.5）",
            url=src_url,
            tier="L1.5",
            body=checked,
        )
        saved.append(dst.name)
        kept_count += 1
    return {"ok": kept_count > 0, "saved": saved, "dropped": dropped}


def _ms_to_cn_date(ts_ms: Any) -> Optional[str]:
    if ts_ms is None:
        return None
    try:
        t = int(ts_ms) / 1000.0
        return dt.datetime.fromtimestamp(t, tz=dt.timezone(dt.timedelta(hours=8))).date().isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _extract_office_doc_to_txt(doc_path: Path) -> str:
    import subprocess

    proc = subprocess.run(
        ["/usr/bin/textutil", "-convert", "txt", "-stdout", str(doc_path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"textutil rc={proc.returncode}: {(proc.stderr or '').strip()[:200]}")
    return proc.stdout or ""


def _enrich_transcripts_cn(
    case: CaseSpec,
    as_of: str,
    tx_dir: Path,
    *,
    rehearsal_ir: Path,
    limit: int = 3,
) -> dict[str, Any]:
    try:
        from core.http_client import http_get, http_get_bytes, http_post_form
        from providers.cninfo import CninfoProvider
        from storage.ir_materials import IrMaterialsStore
    except ImportError as exc:
        raise RuntimeError("enrich_capsule 需在 data-pipeline 环境下运行") from exc

    code6 = _bare_code(case.symbol, "cn")
    cutoff_yr = int(as_of[:4])
    sdate = f"{cutoff_yr - 1}-01-01"
    headers = {"User-Agent": _UA, "Referer": "https://www.cninfo.com.cn/"}
    store = IrMaterialsStore(rehearsal_ir)

    candidates: list[dict[str, str]] = []
    seen_adj: set[str] = set()
    for kw in (f"{code6} 投资者关系", f"{code6} 业绩说明会", f"{case.name} 业绩说明会", f"{case.name} 投资者关系"):
        try:
            raw = http_get(
                "https://www.cninfo.com.cn/new/fulltextSearch/full",
                params={
                    "searchkey": kw,
                    "sdate": sdate,
                    "edate": as_of,
                    "isfulltext": "false",
                    "sortName": "pubdate",
                    "sortType": "desc",
                    "pageNum": 1,
                    "pageSize": 15,
                    "type": "shj",
                },
                headers=headers,
                timeout=30.0,
                use_proxy=False,
            )
            anns = (json.loads(raw).get("announcements") or [])
        except Exception:
            anns = []
        for ann in anns:
            if not isinstance(ann, dict):
                continue
            sec = str(ann.get("secCode") or "").strip()
            title = re.sub(r"</?em>", "", str(ann.get("announcementTitle") or "")).strip()
            adj = str(ann.get("adjunctUrl") or "").strip()
            pub_d = _ms_to_cn_date(ann.get("announcementTime"))
            if sec != code6 or not adj or adj in seen_adj or not pub_d or pub_d > as_of:
                continue
            if not any(tag in title for tag in ("投资者关系", "业绩说明会", "电话会议", "调研", "交流")):
                continue
            if re.search(r"关于召开.*(?:业绩说明会|交流会|沟通会).*的公告$", title):
                continue
            seen_adj.add(adj)
            candidates.append({"title": title, "adjunct": adj, "date": pub_d})

    if not candidates:
        try:
            cp = CninfoProvider()
            oid = cp._get_org_id(code6)
            col = "sse" if case.symbol.lower().startswith("sh") else "szse"
            for sk in ("业绩说明会", "投资者关系"):
                raw = http_post_form(
                    "https://www.cninfo.com.cn/new/hisAnnouncement/query",
                    {
                        "pageNum": 1,
                        "pageSize": 20,
                        "column": col,
                        "tabName": "fulltext",
                        "plate": "",
                        "stock": f"{code6},{oid}" if oid else code6,
                        "searchkey": sk,
                        "secid": "",
                        "category": "",
                        "trade": "",
                        "seDate": f"{sdate}~{as_of}",
                        "sortName": "",
                        "sortType": "",
                        "isHLtitle": "false",
                    },
                    headers=headers,
                    timeout=30.0,
                    use_proxy=False,
                )
                anns = (json.loads(raw).get("announcements") or [])
                for ann in anns:
                    if not isinstance(ann, dict):
                        continue
                    title = re.sub(r"</?em>", "", str(ann.get("announcementTitle") or "")).strip()
                    adj = str(ann.get("adjunctUrl") or "").strip()
                    pub_d = _ms_to_cn_date(ann.get("announcementTime"))
                    if not adj or adj in seen_adj or not pub_d or pub_d > as_of:
                        continue
                    if not any(tag in title for tag in ("投资者关系", "业绩说明会", "电话会议", "调研", "交流")):
                        continue
                    if re.search(r"关于召开.*(?:业绩说明会|交流会|沟通会).*的公告$", title):
                        continue
                    seen_adj.add(adj)
                    candidates.append({"title": title, "adjunct": adj, "date": pub_d})
        except Exception:
            pass

    candidates.sort(key=lambda r: r["date"], reverse=True)
    saved: list[str] = []
    dropped: list[dict[str, str]] = []
    kept_count = 0
    tmp_dir = rehearsal_ir / "_tmp_pdfs"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    for cand in candidates:
        if kept_count >= limit:
            break
        pub_d = cand["date"]
        per = _infer_cn_period(cand["title"], pub_d)
        dst = tx_dir / f"{per}_{pub_d}_L1_transcript.md"
        if dst.is_file():
            kept_count += 1
            continue
        pdf_url = f"https://static.cninfo.com.cn/{cand['adjunct'].lstrip('/')}"
        ext = Path(cand["adjunct"]).suffix.lower() or ".pdf"
        tmp_doc = tmp_dir / f"{code6}_{pub_d}_{Path(cand['adjunct']).name}"
        txt_tmp = tmp_doc.with_suffix(".txt")
        try:
            doc_bytes = http_get_bytes(pdf_url, headers=headers, timeout=60.0, use_proxy=False)
            if not doc_bytes:
                dropped.append({"title": cand["title"], "reason": "empty_doc"})
                continue
            if doc_bytes.startswith(b"%PDF"):
                tmp_doc.write_bytes(doc_bytes)
                store.pdf_to_txt(tmp_doc, txt_tmp, min_pages=1, min_chars=50)
                body = txt_tmp.read_text(encoding="utf-8", errors="replace")
            elif ext in (".doc", ".docx") or doc_bytes.startswith(b"PK\x03\x04") or doc_bytes.startswith(b"\xd0\xcf\x11\xe0"):
                doc_suff = ".docx" if doc_bytes.startswith(b"PK\x03\x04") else ".doc"
                tmp_doc = tmp_doc.with_suffix(doc_suff)
                tmp_doc.write_bytes(doc_bytes)
                body = _extract_office_doc_to_txt(tmp_doc)
            else:
                dropped.append({"title": cand["title"], "reason": "unsupported_format"})
                continue
        except Exception as exc:
            dropped.append({"title": cand["title"], "reason": f"doc_error:{exc}"})
            continue
        finally:
            tmp_doc.unlink(missing_ok=True)
            txt_tmp.unlink(missing_ok=True)

        checked, reason = _clean_and_check_transcript(body, as_of=as_of, forbidden_regex=case.forbidden_future_regex)
        if not checked:
            dropped.append({"title": cand["title"], "reason": reason or "clean_failed"})
            continue
        _write_transcript_md(
            dst,
            canon_sym=case.symbol,
            period=per,
            pub_date=pub_d,
            source=f"巨潮公告 {cand['title']}",
            url=pdf_url,
            tier="L1",
            body=checked,
        )
        saved.append(dst.name)
        kept_count += 1
    return {"ok": kept_count > 0, "saved": saved, "dropped": dropped, "candidates": len(candidates)}


def _enrich_announcements_cn(case: CaseSpec, as_of: str, out_file: Path) -> dict[str, Any]:
    try:
        from core.http_client import http_post_form
        from providers.cninfo import CninfoProvider
    except ImportError as exc:
        raise RuntimeError("enrich_capsule 需在 data-pipeline 环境下运行") from exc

    code6 = _bare_code(case.symbol, "cn")
    start = (dt.date.fromisoformat(as_of) - dt.timedelta(days=365)).isoformat()
    col = "sse" if case.symbol.lower().startswith("sh") else ("szse" if case.symbol.lower().startswith("sz") else "bj")
    headers = {"User-Agent": _UA, "Referer": "https://www.cninfo.com.cn/"}
    cp = CninfoProvider()
    oid = cp._get_org_id(code6)
    stock_param = f"{code6},{oid}" if oid else code6

    notices: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for page in range(1, 6):
        raw = http_post_form(
            "https://www.cninfo.com.cn/new/hisAnnouncement/query",
            {
                "pageNum": page,
                "pageSize": 30,
                "column": col,
                "tabName": "fulltext",
                "plate": "",
                "stock": stock_param,
                "searchkey": "",
                "secid": "",
                "category": "",
                "trade": "",
                "seDate": f"{start}~{as_of}",
                "sortName": "",
                "sortType": "",
                "isHLtitle": "false",
            },
            headers=headers,
            timeout=30.0,
            use_proxy=False,
        )
        parsed = json.loads(raw)
        rows = parsed.get("announcements") or []
        if not rows:
            break
        for row in rows:
            if not isinstance(row, dict):
                continue
            pub_d = _ms_to_cn_date(row.get("announcementTime"))
            title = re.sub(r"</?em>", "", str(row.get("announcementTitle") or "")).strip()
            adj = str(row.get("adjunctUrl") or "").strip()
            if not pub_d or not title or pub_d > as_of or pub_d < start:
                continue
            key = (pub_d, title)
            if key in seen:
                continue
            seen.add(key)
            notices.append({
                "date": pub_d,
                "title": title,
                "source": "cninfo",
                "url": f"https://static.cninfo.com.cn/{adj.lstrip('/')}" if adj else "",
            })
        if not parsed.get("hasMore"):
            break
    notices.sort(key=lambda r: (r["date"], r["title"]), reverse=True)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(
        json.dumps({"as_of": as_of, "window_start": start, "source": "cninfo", "notices": notices}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {"ok": len(notices) > 0, "count": len(notices), "path": str(out_file)}


def _enrich_announcements_hk(case: CaseSpec, as_of: str, out_file: Path, *, cfg: Any) -> dict[str, Any]:
    try:
        from providers.hkex import HkexProvider
    except ImportError as exc:
        raise RuntimeError("enrich_capsule 需在 data-pipeline 环境下运行") from exc

    bare = _bare_code(case.symbol, "hk")
    start = (dt.date.fromisoformat(as_of) - dt.timedelta(days=365)).isoformat()
    hp = HkexProvider(config=cfg)
    sid = hp._get_stock_id(bare)
    if not sid:
        return {"ok": False, "count": 0, "error": f"hkex_stock_id_missing:{bare}"}
    rows = hp._search(sid, start.replace("-", ""), as_of.replace("-", ""))
    notices: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        title = str(row.get("title") or row.get("TITLE") or "").strip()
        raw_date = str(row.get("date") or row.get("DATE_TIME") or "").strip()
        link = str(row.get("link") or row.get("FILE_LINK") or "").strip()
        pub_d = hp._iso_date_from_hkex(raw_date)
        if not pub_d or not title or pub_d > as_of or pub_d < start:
            continue
        key = (pub_d, title)
        if key in seen:
            continue
        seen.add(key)
        url = f"https://www1.hkexnews.hk{link}" if link.startswith("/") else link
        notices.append({"date": pub_d, "title": title, "source": "hkex", "url": url})
    notices.sort(key=lambda r: (r["date"], r["title"]), reverse=True)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(
        json.dumps({"as_of": as_of, "window_start": start, "source": "hkex", "notices": notices}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {"ok": len(notices) > 0, "count": len(notices), "path": str(out_file)}


def _enrich_announcements_us(case: CaseSpec, as_of: str, out_file: Path, *, cfg: Any) -> dict[str, Any]:
    try:
        from core.http_client import http_get
        from providers.sec_edgar import SecEdgarProvider
    except ImportError as exc:
        raise RuntimeError("enrich_capsule 需在 data-pipeline 环境下运行") from exc

    bare = _bare_code(case.symbol, "us")
    start = (dt.date.fromisoformat(as_of) - dt.timedelta(days=365)).isoformat()
    sp = SecEdgarProvider(config=cfg)
    cik = sp._lookup_cik(bare)
    if not cik:
        return {"ok": False, "count": 0, "error": f"sec_cik_missing:{bare}"}
    pkw = {"use_proxy": bool(cfg.proxy), "proxy": cfg.proxy}
    raw_main = http_get(f"https://data.sec.gov/submissions/CIK{cik}.json", headers=sp._headers(), timeout=30.0, **pkw)
    main = json.loads(raw_main)
    filings = main.get("filings") or {}
    blocks: list[dict[str, Any]] = []
    if isinstance(filings.get("recent"), dict):
        blocks.append(filings["recent"])
    for fmeta in filings.get("files") or []:
        if not isinstance(fmeta, dict):
            continue
        f_from = str(fmeta.get("filingFrom") or "")
        f_to = str(fmeta.get("filingTo") or "")
        if f_to and f_to < start:
            continue
        if f_from and f_from > as_of:
            continue
        fn = str(fmeta.get("name") or "").strip()
        if not fn:
            continue
        try:
            chunk = json.loads(http_get(f"https://data.sec.gov/submissions/{fn}", headers=sp._headers(), timeout=30.0, **pkw))
            if isinstance(chunk, dict):
                blocks.append(chunk)
        except Exception:
            continue

    notices: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    cik_num = str(int(cik))
    for blk in blocks:
        forms = blk.get("form") or []
        n = len(forms)
        fdates = blk.get("filingDate") or [""] * n
        rdates = blk.get("reportDate") or [""] * n
        accs = blk.get("accessionNumber") or [""] * n
        docs = blk.get("primaryDocument") or [""] * n
        items_list = blk.get("items") or [[] for _ in range(n)]
        descs = blk.get("primaryDocDescription") or [""] * n
        for frm, fdate, rdate, acc, doc, its, desc in zip(forms, fdates, rdates, accs, docs, items_list, descs):
            if frm not in _SEC_ANN_FORMS:
                continue
            dt_s = str(fdate or "")[:10]
            if not dt_s or dt_s > as_of or dt_s < start:
                continue
            it_str = ", ".join(str(x) for x in its if x) if isinstance(its, list) else str(its or "")
            label = f"{frm}"
            if it_str:
                label += f" (Item {it_str})"
            if rdate:
                label += f" period={rdate}"
            if desc and str(desc).strip() != frm:
                label += f" — {str(desc).strip()}"
            key = (dt_s, label)
            if key in seen:
                continue
            seen.add(key)
            acc_nodash = str(acc or "").replace("-", "")
            url = f"https://www.sec.gov/Archives/edgar/data/{cik_num}/{acc_nodash}/{doc}" if (acc_nodash and doc) else ""
            notices.append({"date": dt_s, "title": label, "source": "sec_edgar", "url": url})
    notices.sort(key=lambda r: (r["date"], r["title"]), reverse=True)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(
        json.dumps({"as_of": as_of, "window_start": start, "source": "sec_edgar", "notices": notices}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {"ok": len(notices) > 0, "count": len(notices), "path": str(out_file)}


def _enrich_governance_proxy_us(
    case: CaseSpec,
    as_of: str,
    out_file: Path,
    *,
    cfg: Any,
) -> dict[str, Any]:
    """Fetch strictly pre-as_of SEC DEF 14A + key 8-K (5.07/5.02/2.02/8.01) into compact L1 governance digest."""
    try:
        from core.http_client import http_get
        from providers.sec_edgar import SecEdgarProvider
    except ImportError as exc:
        raise RuntimeError("enrich_capsule 需在 data-pipeline 环境下运行") from exc

    bare = _bare_code(case.symbol, "us")
    sp = SecEdgarProvider(config=cfg)
    cik = sp._lookup_cik(bare)
    if not cik:
        return {"ok": False, "error": f"sec_cik_missing:{bare}"}
    pkw = {"use_proxy": bool(cfg.proxy), "proxy": cfg.proxy}
    cutoff_dt = dt.date.fromisoformat(as_of)
    start_proxy = (cutoff_dt - dt.timedelta(days=460)).isoformat()
    start_8k = (cutoff_dt - dt.timedelta(days=365)).isoformat()
    eff_regex = case.effective_forbidden_regex(as_of)
    forb_re = re.compile(eff_regex)

    raw_main = http_get(f"https://data.sec.gov/submissions/CIK{cik}.json", headers=sp._headers(), timeout=30.0, **pkw)
    main = json.loads(raw_main)
    filings = main.get("filings") or {}
    blocks: list[dict[str, Any]] = []
    if isinstance(filings.get("recent"), dict):
        blocks.append(filings["recent"])
    for fmeta in filings.get("files") or []:
        if not isinstance(fmeta, dict):
            continue
        f_from = str(fmeta.get("filingFrom") or "")
        f_to = str(fmeta.get("filingTo") or "")
        if f_to and f_to < start_proxy:
            continue
        if f_from and f_from > as_of:
            continue
        fn = str(fmeta.get("name") or "").strip()
        if not fn:
            continue
        try:
            time.sleep(0.25)
            chunk = json.loads(http_get(f"https://data.sec.gov/submissions/{fn}", headers=sp._headers(), timeout=30.0, **pkw))
            if isinstance(chunk, dict):
                blocks.append(chunk)
        except Exception:
            continue

    def14a_rows: list[tuple[str, str, str, str]] = []
    k8_507: list[tuple[str, str, str, str]] = []
    k8_502: list[tuple[str, str, str, str]] = []
    k8_other: list[tuple[str, str, str, str]] = []
    cik_num = str(int(cik))

    for blk in blocks:
        forms = blk.get("form") or []
        n = len(forms)
        fdates = blk.get("filingDate") or [""] * n
        accs = blk.get("accessionNumber") or [""] * n
        docs = blk.get("primaryDocument") or [""] * n
        items_list = blk.get("items") or [[] for _ in range(n)]
        for frm, fdate, acc, doc, its in zip(forms, fdates, accs, docs, items_list):
            dt_s = str(fdate or "")[:10]
            if not dt_s or dt_s > as_of or not acc or not doc:
                continue
            acc_nodash = str(acc).replace("-", "")
            url = f"https://www.sec.gov/Archives/edgar/data/{cik_num}/{acc_nodash}/{doc}"
            it_str = ", ".join(str(x) for x in its if x) if isinstance(its, list) else str(its or "")
            if frm == "DEF 14A" and dt_s >= start_proxy:
                def14a_rows.append((dt_s, frm, it_str, url))
            elif frm == "8-K" and dt_s >= start_8k:
                if "5.07" in it_str:
                    k8_507.append((dt_s, frm, it_str, url))
                if "5.02" in it_str:
                    k8_502.append((dt_s, frm, it_str, url))
                if "2.02" in it_str or "8.01" in it_str:
                    k8_other.append((dt_s, frm, it_str, url))

    for lst in (def14a_rows, k8_507, k8_502, k8_other):
        lst.sort(key=lambda x: x[0], reverse=True)

    sections: list[str] = [
        f"# {case.name}（{case.symbol}）当期治理、董事会意见与关键公告摘要（L1，严格时间锁 <= {as_of}）",
        "",
        f"> **证据层级**：L1-治理与公告（全部直取 SEC EDGAR 官方归档，核验 `filingDate <= {as_of}`）。",
        "> **说明**：官方申报文件保留原始债券到期日/行权期限等正常未来年份数字，仅过禁用未来事件词筛查。",
        "",
    ]
    fetched_urls: list[str] = []
    scrubbed_count = 0

    def _scrub(txt: str) -> str:
        nonlocal scrubbed_count
        kept: list[str] = []
        for ln in txt.splitlines():
            if forb_re.search(ln):
                scrubbed_count += 1
                continue
            kept.append(ln)
        return "\n".join(kept).strip()

    # 1) Latest DEF 14A
    if def14a_rows:
        fd, _, _, url = def14a_rows[0]
        try:
            time.sleep(0.25)
            raw_html = http_get(url, headers=sp._headers(), timeout=45.0, **pkw)
            plain = _html_to_text(raw_html)
            digest = _scrub(_extract_def14a_sections(plain, max_chars=3000))
            if digest:
                sections.append(f"## 1. 年度委托书 DEF 14A（归档日 `{fd}`）")
                sections.append(f"- 官方来源：{url}")
                sections.append("")
                sections.append(digest)
                sections.append("")
                fetched_urls.append(url)
        except Exception as exc:
            sections.append(f"## 1. 年度委托书 DEF 14A（归档日 `{fd}`，抓取失败：{exc}）\n")
    else:
        sections.append(f"## 1. 年度委托书 DEF 14A\n- 截至 `{as_of}` 前 460 天内未检索到已归档 DEF 14A。\n")

    # 2) Key 8-K filings (5.07 vote results, 5.02 exec/board changes, 2.02/8.01 capital/events)
    selected_8k: list[tuple[str, str, str, str]] = []
    seen_u: set[str] = set()
    for tag, grp, lim in (("5.07", k8_507, 1), ("5.02", k8_502, 3), ("8.01/2.02", k8_other, 2)):
        cnt = 0
        for fd, frm, it_str, url in grp:
            if url in seen_u:
                continue
            seen_u.add(url)
            selected_8k.append((fd, tag, it_str, url))
            cnt += 1
            if cnt >= lim:
                break
    selected_8k.sort(key=lambda x: x[0], reverse=True)
    sections.append(f"## 2. 近一年关键 8-K 正文摘要（共 {len(selected_8k)} 份，`filingDate <= {as_of}`）")
    for fd, tag, it_str, url in selected_8k:
        try:
            time.sleep(0.25)
            raw_html = http_get(url, headers=sp._headers(), timeout=30.0, **pkw)
            plain = _html_to_text(raw_html)
            prim_item = "5.07" if "5.07" in it_str else ("5.02" if "5.02" in it_str else ("8.01" if "8.01" in it_str else "2.02"))
            summ = _scrub(_extract_8k_summary(plain, item_tag=prim_item, max_chars=520))
            sections.append(f"\n- **[{fd}] 8-K (Item {it_str})** — {url}")
            if summ:
                sections.append(summ)
            fetched_urls.append(url)
        except Exception as exc:
            sections.append(f"\n- **[{fd}] 8-K (Item {it_str})** — 抓取失败：{exc}")

    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text("\n".join(sections).strip() + "\n", encoding="utf-8")
    return {
        "ok": bool(fetched_urls),
        "def14a_found": len(def14a_rows),
        "k8_fetched": max(0, len(fetched_urls) - (1 if def14a_rows else 0)),
        "scrubbed_lines": scrubbed_count,
        "path": str(out_file),
    }


def _enrich_historical_intel(
    case: CaseSpec,
    as_of: str,
    out_file: Path,
    *,
    cfg: Any,
    work_root: Optional[Path] = None,
    per_bucket: int = 10,
    max_items: int = 30,
) -> dict[str, Any]:
    try:
        from core.http_client import http_get
    except ImportError as exc:
        raise RuntimeError("enrich_capsule 需在 data-pipeline 环境下运行") from exc

    cutoff_yr = int(as_of[:4])
    after_d = f"{cutoff_yr - 2}-01-01"
    eff_regex = case.effective_forbidden_regex(as_of)
    pkw = {"use_proxy": bool(cfg.proxy), "proxy": cfg.proxy}
    if case.market == "us":
        en_name = _US_ENGLISH_NAMES.get(_bare_code(case.symbol, "us"), case.name)
        buckets = [
            ("competitors_share", f'"{en_name}" (competitors OR "market share" OR moat OR rival) after:{after_d} before:{as_of}'),
            ("bear_risks_litigation", f'"{en_name}" (risk OR decline OR antitrust OR lawsuit OR investigation OR slowdown) after:{after_d} before:{as_of}'),
            ("product_customers_mgmt", f'"{en_name}" (pricing OR margins OR strategy OR management OR cloud OR customer) after:{after_d} before:{as_of}'),
        ]
        locale = "hl=en-US&gl=US&ceid=US:en"
    else:
        buckets = [
            ("competitors_share", f'"{case.name}" (竞争对手 OR 市场份额 OR 行业格局) after:{after_d} before:{as_of}'),
            ("bear_risks_litigation", f'"{case.name}" (质疑 OR 风险 OR 下滑 OR 监管) after:{after_d} before:{as_of}'),
            ("product_customers_mgmt", f'"{case.name}" (提价 OR 毛利率 OR 战略 OR 管理层) after:{after_d} before:{as_of}'),
        ]
        locale = "hl=zh-CN&gl=CN&ceid=CN:zh-Hans"

    kept_all: list[dict[str, str]] = []
    kept_by_bucket: dict[str, list[dict[str, str]]] = {}
    bucket_stats: dict[str, dict[str, Any]] = {}
    dropped_samples: list[dict[str, str]] = []
    seen_titles: set[str] = set()
    drop_counts: dict[str, int] = {}
    raw_total = 0

    for bk_name, q in buckets:
        rss_url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}&{locale}"
        bk_raw = 0
        bk_drop: dict[str, int] = {}
        bk_items: list[dict[str, str]] = []
        try:
            xml_text = http_get(rss_url, headers={"User-Agent": _UA}, timeout=30.0, **pkw)
            root = ET.fromstring(xml_text)
        except Exception:
            bk_drop["rss_error"] = bk_drop.get("rss_error", 0) + 1
            drop_counts["rss_error"] = drop_counts.get("rss_error", 0) + 1
            bucket_stats[bk_name] = {"raw": 0, "kept": 0, "dropped": bk_drop}
            kept_by_bucket[bk_name] = []
            continue
        for item in root.findall("./channel/item"):
            raw_total += 1
            bk_raw += 1
            title = (item.findtext("title") or "").strip()
            desc = (item.findtext("description") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_raw = (item.findtext("pubDate") or "").strip()
            src_el = item.find("source")
            src_name = (src_el.text or "").strip() if src_el is not None else ""
            src_url = (src_el.attrib.get("url") or "").strip() if src_el is not None else ""

            cleaned, reason = _clean_intel_item(
                title, desc, link, src_name, src_url, pub_raw,
                as_of=as_of,
                forbidden_regex=eff_regex,
            )
            if not cleaned:
                rkey = (reason or "unknown").split(":", 1)[0]
                drop_counts[rkey] = drop_counts.get(rkey, 0) + 1
                bk_drop[rkey] = bk_drop.get(rkey, 0) + 1
                if len(dropped_samples) < 25:
                    dropped_samples.append({
                        "bucket": bk_name,
                        "date": pub_raw[:16],
                        "title": re.sub(r"<[^>]+>", "", title)[:100],
                        "reason": reason or "unknown",
                    })
                continue
            norm_t = re.sub(r"\W+", "", cleaned["title"].lower())[:36]
            if norm_t in seen_titles:
                continue
            seen_titles.add(norm_t)
            cleaned["bucket"] = bk_name
            bk_items.append(cleaned)

        bk_items.sort(key=lambda r: (r["date"], r["title"]), reverse=True)
        bk_sel = bk_items[:per_bucket]
        kept_by_bucket[bk_name] = bk_sel
        bucket_stats[bk_name] = {"raw": bk_raw, "kept": len(bk_sel), "dropped": bk_drop}
        kept_all.extend(bk_sel)

    kept_all.sort(key=lambda r: (r["date"], r["title"]), reverse=True)
    selected = kept_all[:max_items]

    lines = [
        f"# {case.name}（{case.symbol}）历史外部情报简报（严格时间锁 <= {as_of}）",
        "",
        f"> **证据层级**：L3-历史情报（主机前置分 3 桶 `after:{after_d} before:{as_of}` 检索并过三道 Fail-Closed 闸门：精确发布日 `<= {as_of}`、屏蔽常青/行情域、未来年份/事后倒叙词/禁用词 0 命中）。",
        "> **使用红线**：仅作 B2 战史、竞争动态与空头反证线索，**严禁覆盖预编译 L1/L2 财务数字**。",
        f"> 清洗统计：原始命中 {raw_total} 条，分桶去重留存 {len(selected)} 条（丢弃：{json.dumps(drop_counts, ensure_ascii=False)}）。",
        "",
    ]
    if not selected:
        lines.append("- （时间窗内未检索到通过硬清洗闸门的外部报道。）")
    else:
        for bk_name, bk_label in (
            ("competitors_share", "竞争份额与生态动态"),
            ("bear_risks_litigation", "空头质疑、风险与诉讼"),
            ("product_customers_mgmt", "定价、利润率与管理层战略"),
        ):
            bk_rows = [r for r in selected if r.get("bucket") == bk_name]
            if not bk_rows:
                continue
            lines.append(f"\n### {bk_label}（{len(bk_rows)} 条）")
            for row in bk_rows:
                desc_part = f" — {row['desc']}" if row["desc"] else ""
                lines.append(f"- [{row['date']}] **{row['title']}**（{row['source']}）{desc_part}")
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    audit_path_str = ""
    if work_root is not None:
        ap = _write_spoiler_audit(
            work_root=work_root,
            case_id=case.case_id,
            symbol=case.symbol,
            as_of=as_of,
            bucket_stats=bucket_stats,
            kept_by_bucket=kept_by_bucket,
            dropped_samples=dropped_samples,
        )
        audit_path_str = str(ap)

    return {
        "ok": len(selected) > 0,
        "raw_total": raw_total,
        "kept_count": len(selected),
        "dropped": drop_counts,
        "bucket_stats": bucket_stats,
        "audit_path": audit_path_str,
        "path": str(out_file),
    }


def enrich_case_snapshot(
    case: CaseSpec,
    as_of: str,
    *,
    work_root: Path,
    force: bool = False,
) -> dict[str, Any]:
    try:
        from core.config import load_config
    except ImportError as exc:
        raise RuntimeError("enrich_capsule 需在 data-pipeline 环境下运行") from exc

    cfg = load_config()
    rehearsal_ir = work_root / "rehearsal_ir"
    dir_name = _ir_dir_name(case.symbol, case.market)
    comp_dir = rehearsal_ir / dir_name
    tx_dir = comp_dir / "transcripts"
    ann_file = comp_dir / "announcements" / f"{as_of}_announcements_index.json"
    intel_file = comp_dir / f"{as_of}_historical_intel.md"
    gov_file = comp_dir / f"{as_of}_governance_proxy.md"
    comp_dir.mkdir(parents=True, exist_ok=True)

    # 1) L1 official announcement index first (so US transcripts can cross-check 8-K Item 2.02 dates)
    ann_notices: list[dict[str, str]] = []
    if ann_file.is_file() and not force:
        try:
            existing_ann = json.loads(ann_file.read_text(encoding="utf-8"))
            ann_notices = list(existing_ann.get("notices") or [])
            ann_res: dict[str, Any] = {"ok": True, "reused": True, "count": len(ann_notices), "path": str(ann_file)}
        except Exception:
            ann_res = {"ok": False, "count": 0}
    elif case.market == "cn":
        ann_res = _enrich_announcements_cn(case, as_of, ann_file)
    elif case.market == "hk":
        ann_res = _enrich_announcements_hk(case, as_of, ann_file, cfg=cfg)
    else:
        ann_res = _enrich_announcements_us(case, as_of, ann_file, cfg=cfg)
    if not ann_notices and ann_file.is_file():
        try:
            ann_notices = list(json.loads(ann_file.read_text(encoding="utf-8")).get("notices") or [])
        except Exception:
            ann_notices = []

    # 2) Historical transcripts (never overwrites already-verified transcript files)
    if case.market == "us":
        tx_res = _enrich_transcripts_us(case, as_of, tx_dir, cfg=cfg, ann_notices=ann_notices)
    elif case.market == "hk":
        tx_res = _enrich_transcripts_hk(case, as_of, tx_dir, cfg=cfg)
    else:
        tx_res = _enrich_transcripts_cn(case, as_of, tx_dir, rehearsal_ir=rehearsal_ir)

    # 3) L1 governance & board opinions digest (US SEC DEF 14A + key 8-K)
    gov_res: dict[str, Any] = {"ok": True, "skipped": "non_us"}
    if case.market == "us":
        if gov_file.is_file() and not force:
            gov_res = {"ok": True, "reused": True, "path": str(gov_file)}
        else:
            gov_res = _enrich_governance_proxy_us(case, as_of, gov_file, cfg=cfg)

    # 4) Time-locked 3-bucket historical intel via Google News RSS + isolated spoiler audit
    if intel_file.is_file() and not force:
        intel_res: dict[str, Any] = {"ok": True, "reused": True, "path": str(intel_file)}
    else:
        intel_res = _enrich_historical_intel(case, as_of, intel_file, cfg=cfg, work_root=work_root)

    return {
        "case_id": case.case_id,
        "symbol": case.symbol,
        "market": case.market,
        "as_of": as_of,
        "announcements": ann_res,
        "transcripts": tx_res,
        "governance_proxy": gov_res,
        "historical_intel": intel_res,
    }


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Enrich rehearsal_ir with time-locked transcripts, L1 announcements, and RSS intel.")
    ap.add_argument("--cases", default=str(SKILL_DIR / "cases" / "cases_v1.json"))
    ap.add_argument("--case", required=True)
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--work-root", default="")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    work_root = resolve_work_root(args.work_root or None)
    cases = [c for c in load_cases(args.cases) if c.case_id == args.case]
    if not cases:
        print(json.dumps({"ok": False, "error": f"case not found: {args.case}"}), file=sys.stderr)
        return 2
    res = enrich_case_snapshot(cases[0], args.as_of, work_root=work_root, force=args.force)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
