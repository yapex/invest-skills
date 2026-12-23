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
    r"^\s*(?:[#*>\-\s]*)(?:related\s+quotes|recommended\s+stories|terms\s+and\s+privacy\s+policy|copyright\s*©|advertisement|Q[1-4]\s+FY20\d{2}\s+documents\b|Unlock\s+non-US\s+companies\b|ROIC\s+AI\s*$)",
    re.IGNORECASE,
)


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
    head = (text or "")[:2000]
    return ("404" in head and "not found" in head.lower()) or "Page not found" in head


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
            cleaned = clean_web_transcript(body, f"roic.ai ({url})")
            if len(cleaned) < 1500:
                continue
            if "Already premium? Sign in" in cleaned[:800] and not speech_marker_re.search(cleaned):
                continue
            if not speech_marker_re.search(cleaned) and len(cleaned) < 5000:
                continue
            if req_period and url.rstrip("/").endswith("/transcripts"):
                detected = _extract_period(cleaned, url)
                if detected and detected != req_period:
                    continue
            return {"content": body, "source": f"roic.ai ({url})"}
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
        if not body or _bad_page(body):
            return None
        return {"content": body, "source": f"stockanalysis.com ({chosen})"}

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
                return {"content": body, "source": f"搜索命中 ({url})"}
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
        existing = sorted(tdir.glob("*_transcript.md"))

        # 0) Local archive check: never short-circuit when transcript_url or force/no-cache;
        # when period is explicitly requested, only return an exact period match.
        if existing and not transcript_url and not force:
            if req_period:
                matched = [p for p in existing if p.name.upper().startswith(f"{req_period}_")]
                if matched:
                    ensure_transcript_header(matched[-1])
                    return Envelope(
                        domain="transcript",
                        symbol=canon,
                        provider=self.name,
                        data={
                            "kind": "file",
                            "path": str(matched[-1]),
                            "files": [str(p) for p in existing],
                            "period": req_period,
                            "source": "本地存档",
                        },
                        ccy=default_currency(canon),
                        notes=[f"命中本地存档 {req_period}，重取可传 use_cache=False"],
                    )
            else:
                latest = existing[-1]
                ensure_transcript_header(latest)
                latest_tag = latest.name[: -len("_transcript.md")]
                return Envelope(
                    domain="transcript",
                    symbol=canon,
                    provider=self.name,
                    data={
                        "kind": "file",
                        "path": str(latest),
                        "files": [str(p) for p in existing],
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

        # 2) Persist & return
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
