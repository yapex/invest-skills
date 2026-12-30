"""CNINFO (巨潮资讯网) direct filing provider for A-share filings."""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any, Optional, Sequence

from core.config import PipelineConfig, load_config
from core.http_client import http_get_bytes, http_post_form
from core.io_utils import atomic_write_bytes
from core.protocol import CallerError, Envelope
from core.symbols import bare_code, canonical_symbol, market_code
from storage.ir_materials import IrMaterialsStore

DEFAULT_EXCLUDE: tuple[str, ...] = ("摘要", "英文", "English", "取消", "更正前")

_CNINFO_HEADERS: dict[str, str] = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Referer": "https://www.cninfo.com.cn/",
}

_CATEGORY_MAP: dict[str, str] = {
    "report": "category_ndbg_szsh",
    "semiannual": "category_bndbg_szsh",
    "quarterly": "category_yjdbg_szsh;category_sjdbg_szsh",
    "notice": "",
}

_KIND_KEYWORDS: dict[str, tuple[str, ...]] = {
    "report": ("年度报告", "年报"),
    "semiannual": ("半年度报告", "中期报告"),
    "quarterly": ("季度报告", "第一季度", "第三季度", "一季度报告", "三季度报告"),
    "notice": (),
}

_QUARTER_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("q1", ("第一季度", "一季度", "1季度", "一季报")),
    ("q3", ("第三季度", "三季度", "3季度", "三季报")),
    ("q2", ("第二季度", "二季度", "2季度", "二季报")),
    ("q4", ("第四季度", "四季度", "4季度", "四季报")),
)


def _clean_title(raw: Any) -> str:
    return re.sub(r"</?em>", "", str(raw or "")).strip()


def _sanitize_name(text: str, max_len: int = 60) -> str:
    cleaned = re.sub(r"[/\\:*?\"<>|\s]+", "_", str(text or "").strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned[:max_len] or "doc"


def _normalize_quarter(quarter: Any) -> Optional[str]:
    if quarter is None:
        return None
    s = str(quarter).strip().lower()
    if not s:
        return None
    m = re.fullmatch(r"q?([1-4])", s)
    if m:
        return f"q{m.group(1)}"
    for tag, markers in _QUARTER_PATTERNS:
        if any(mk in s for mk in markers):
            return tag
    raise CallerError(f"Unsupported quarter value: {quarter!r}")


def _detect_quarter_tag(title: str) -> Optional[str]:
    for tag, markers in _QUARTER_PATTERNS:
        if any(mk in title for mk in markers):
            return tag
    return None


def _extract_year_from_title(title: str) -> Optional[int]:
    m = re.search(r"(20\d{2})", title)
    if not m:
        return None
    yr = int(m.group(1))
    if 2000 <= yr <= datetime.date.today().year + 1:
        return yr
    return None


def _pick_announcement(
    items: Sequence[dict[str, Any]],
    *,
    kind: str = "report",
    year: Optional[int | str] = None,
    quarter: Optional[int | str] = None,
    keyword: Optional[str] = None,
    exclude: Sequence[str] = DEFAULT_EXCLUDE,
) -> Optional[dict[str, Any]]:
    """Select the first matching announcement from CNINFO list (pure function for unit testing)."""
    kws = (keyword,) if keyword else _KIND_KEYWORDS.get(kind, ())
    year_s = str(year).strip() if year is not None and str(year).strip() else None
    norm_q = _normalize_quarter(quarter) if quarter is not None else None

    for item in items or []:
        if not isinstance(item, dict):
            continue
        title = _clean_title(item.get("announcementTitle"))
        if not title or not item.get("adjunctUrl"):
            continue
        if any(ex in title for ex in exclude):
            continue
        if kws and not any(k in title for k in kws):
            continue
        if year_s and year_s not in title:
            continue
        if kind == "quarterly" and norm_q is not None:
            if _detect_quarter_tag(title) != norm_q:
                continue
        return item
    return None


def _count_cn_chars(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fff]", text))


class CninfoProvider:
    """Direct CNINFO (巨潮资讯网) downloader for A-share reports and notices."""

    name = "cninfo"
    limitations = [
        "仅支持 A 股（巨潮资讯网官方直连，不走代理）",
        "支持 kind=report(年报)/semiannual(中报)/quarterly(一季报/三季报)/notice(临时公告)",
    ]

    def __init__(
        self,
        config: Optional[PipelineConfig] = None,
        store: Optional[IrMaterialsStore] = None,
    ) -> None:
        self.config = config or load_config()
        self.store = store or IrMaterialsStore(self.config.ir_root)

    def supports(self, domain: str, symbol: str) -> bool:
        if domain not in ("filings", "events"):
            return False
        try:
            return market_code(symbol) == "cn"
        except ValueError:
            return False

    def _get_org_id(self, code6: str) -> str:
        raw = http_post_form(
            "https://www.cninfo.com.cn/new/information/topSearch/query",
            {"keyWord": code6, "maxNum": 10},
            headers=_CNINFO_HEADERS,
            timeout=20.0,
            use_proxy=False,
        )
        try:
            items = json.loads(raw)
        except ValueError:
            return ""
        if not isinstance(items, list):
            return ""
        for it in items:
            if isinstance(it, dict) and str(it.get("code")) == code6 and it.get("orgId"):
                return str(it["orgId"])
        return ""

    def _find_cached_txt(
        self,
        comp_dir: Path,
        code6: str,
        kind: str,
        *,
        year: Optional[int],
        quarter: Optional[str],
        keyword: Optional[str],
    ) -> Optional[Path]:
        if not comp_dir.is_dir():
            return None

        year_pat = str(year) if year is not None else "*"
        candidates: list[Path] = []

        if kind == "report":
            candidates = list(comp_dir.glob(f"{code6}_*_{year_pat}_an.md")) + list(comp_dir.glob(f"{code6}_*_{year_pat}_an.txt"))
        elif kind == "semiannual":
            candidates = list(comp_dir.glob(f"{code6}_*_{year_pat}_hb.md")) + list(comp_dir.glob(f"{code6}_*_{year_pat}_hb.txt"))
        elif kind == "quarterly":
            if quarter:
                candidates = list(comp_dir.glob(f"{code6}_*_{year_pat}_{quarter}.md")) + list(comp_dir.glob(f"{code6}_*_{year_pat}_{quarter}.txt"))
            else:
                candidates = list(comp_dir.glob(f"{code6}_*_{year_pat}_q[13].md")) + list(comp_dir.glob(f"{code6}_*_{year_pat}_q[13].txt"))
        elif kind == "notice":
            all_notices = list(comp_dir.glob(f"{code6}_*_notice_*.md")) + list(comp_dir.glob(f"{code6}_*_notice_*.txt"))
            if keyword:
                candidates = [p for p in all_notices if keyword in p.name]
            else:
                candidates = all_notices

        valid = [p for p in candidates if p.is_file() and p.stat().st_size > 0]
        if not valid:
            return None
        valid.sort(key=lambda p: (1 if p.suffix.lower() == ".md" else 0, p.stat().st_mtime, p.name))
        return valid[-1]

    def _fetch_events(self, canon: str, params: dict[str, Any]) -> Envelope:
        code6 = bare_code(canon)
        days = max(1, int(params.get("days") or 540))
        limit = max(1, int(params.get("limit") or 150))
        today = datetime.date.today()
        end_iso = str(params.get("end") or today.isoformat())[:10]
        start_iso = str(params.get("start") or (today - datetime.timedelta(days=days)).isoformat())[:10]

        org_id = self._get_org_id(code6)
        column = "sse" if canon.startswith("sh") else ("szse" if canon.startswith("sz") else "bj")
        stock_param = f"{code6},{org_id}" if org_id else code6

        notices: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        page_size = 30
        max_pages = 6
        for page_num in range(1, max_pages + 1):
            if len(notices) >= limit:
                break
            payload = {
                "pageNum": page_num,
                "pageSize": page_size,
                "column": column,
                "tabName": "fulltext",
                "plate": "",
                "stock": stock_param,
                "searchkey": "",
                "secid": "",
                "category": "",
                "trade": "",
                "seDate": f"{start_iso}~{end_iso}",
                "sortName": "",
                "sortType": "",
                "isHLtitle": "false",
            }
            raw = http_post_form(
                "https://www.cninfo.com.cn/new/hisAnnouncement/query",
                payload,
                headers=_CNINFO_HEADERS,
                timeout=30.0,
                use_proxy=False,
            )
            try:
                parsed = json.loads(raw)
            except ValueError as exc:
                if notices:
                    break
                raise RuntimeError(f"CNINFO events returned invalid JSON for {canon}") from exc
            items = parsed.get("announcements") if isinstance(parsed, dict) else None
            if not isinstance(items, list) or not items:
                break
            for item in items:
                if not isinstance(item, dict):
                    continue
                title = _clean_title(item.get("announcementTitle"))
                if not title:
                    continue
                if any(ex in title for ex in ("英文", "English", "取消")):
                    continue
                ts_ms = item.get("announcementTime")
                if isinstance(ts_ms, (int, float)):
                    dt_str = datetime.datetime.fromtimestamp(ts_ms / 1000.0).strftime("%Y-%m-%d %H:%M:%S")
                else:
                    dt_str = f"{end_iso} 00:00:00"
                adjunct = str(item.get("adjunctUrl") or "").lstrip("/")
                pdf_url = f"https://static.cninfo.com.cn/{adjunct}" if adjunct else ""
                ann_id = str(item.get("announcementId") or "")
                dedupe_key = (ann_id or pdf_url or title, dt_str[:10])
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                notices.append(
                    {
                        "id": ann_id,
                        "symbol": canon,
                        "title": title,
                        "time": dt_str,
                        "url": pdf_url,
                        "category": str(item.get("announcementTypeName") or ""),
                        "source": "cninfo",
                    }
                )
            if len(items) < page_size:
                break

        if not notices:
            raise RuntimeError(f"No CNINFO announcements returned for {canon} ({start_iso}..{end_iso})")

        notices.sort(key=lambda x: x["time"], reverse=True)
        notices = notices[:limit]
        return Envelope(
            domain="events",
            symbol=canon,
            provider=self.name,
            data={"notices": notices},
            as_of=notices[0]["time"][:10],
            ccy="CNY",
            notes=[f"巨潮资讯网 L1 全量公告窗口 {start_iso}..{end_iso}（共 {len(notices)} 条）"],
        )

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        if domain == "events":
            canon = canonical_symbol(symbol)
            if market_code(canon) != "cn":
                raise CallerError(f"CninfoProvider only supports A-share symbols, got {canon!r}")
            return self._fetch_events(canon, params)
        if domain != "filings":
            raise CallerError(f"CninfoProvider only supports domain='filings'/'events', got {domain!r}")

        canon = canonical_symbol(symbol)
        if market_code(canon) != "cn":
            raise CallerError(f"CninfoProvider only supports A-share symbols, got {canon!r}")

        kind = str(params.get("kind") or "report").strip().lower()
        if kind not in _CATEGORY_MAP:
            raise CallerError(
                f"Unsupported kind {kind!r} for CninfoProvider; expected one of {sorted(_CATEGORY_MAP)}"
            )

        raw_year = params.get("year")
        year: Optional[int] = None
        if raw_year is not None and str(raw_year).strip() != "":
            try:
                year = int(raw_year)
            except (TypeError, ValueError) as exc:
                raise CallerError(f"Invalid year parameter: {raw_year!r}") from exc

        norm_q = _normalize_quarter(params.get("quarter")) if params.get("quarter") is not None else None
        keyword = str(params.get("keyword")).strip() if params.get("keyword") else None
        name = str(params.get("name") or "").strip()
        use_cache = params.get("use_cache", True) is not False and not bool(params.get("force", False))
        min_pages = int(params.get("min_pages", 1))
        min_chars = int(params.get("min_chars", 50))
        min_cn_chars = int(params.get("min_cn_chars", 20))

        code6 = bare_code(canon)
        comp_dir = self.store.company_dir(canon)

        # 1) Local TXT cache hit
        if use_cache:
            cached_txt = self._find_cached_txt(
                comp_dir, code6, kind, year=year, quarter=norm_q, keyword=keyword
            )
            if cached_txt is not None:
                c_kind = "md" if cached_txt.suffix.lower() == ".md" else "txt"
                paired_pdf = cached_txt.with_suffix(".pdf")
                data: dict[str, Any] = {
                    "kind": c_kind,
                    "filing_kind": kind,
                    "path": str(cached_txt),
                    f"{c_kind}_path": str(cached_txt),
                }
                if paired_pdf.is_file():
                    data["pdf_path"] = str(paired_pdf)
                return Envelope(
                    domain="filings",
                    symbol=canon,
                    provider=self.name,
                    data=data,
                    ccy="CNY",
                    notes=[f"命中本地缓存 ({kind})：{cached_txt.name}"],
                )

        # 2) Query CNINFO orgId & announcements (always direct, use_proxy=False)
        org_id = self._get_org_id(code6)
        column = "sse" if canon.startswith("sh") else ("szse" if canon.startswith("sz") else "bj")
        stock_param = f"{code6},{org_id}" if org_id else code6
        payload = {
            "pageNum": 1,
            "pageSize": 30,
            "column": column,
            "tabName": "fulltext",
            "plate": "",
            "stock": stock_param,
            "searchkey": keyword or "",
            "secid": "",
            "category": _CATEGORY_MAP[kind],
            "trade": "",
            "seDate": "",
            "sortName": "",
            "sortType": "",
            "isHLtitle": "false",
        }
        raw = http_post_form(
            "https://www.cninfo.com.cn/new/hisAnnouncement/query",
            payload,
            headers=_CNINFO_HEADERS,
            timeout=30.0,
            use_proxy=False,
        )
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise RuntimeError(f"CNINFO returned invalid JSON for {canon}") from exc

        announcements = parsed.get("announcements") if isinstance(parsed, dict) else None
        picked = _pick_announcement(
            announcements or [],
            kind=kind,
            year=year,
            quarter=norm_q,
            keyword=keyword,
        )
        if not picked:
            raise RuntimeError(
                f"No CNINFO announcement matched for {canon} "
                f"(kind={kind}, year={year}, quarter={norm_q}, keyword={keyword!r})"
            )

        title = _clean_title(picked.get("announcementTitle"))
        adjunct_url = str(picked.get("adjunctUrl") or "").lstrip("/")
        pdf_url = f"https://static.cninfo.com.cn/{adjunct_url}"

        ts_ms = picked.get("announcementTime")
        as_of: Optional[str] = None
        if isinstance(ts_ms, (int, float)):
            as_of = datetime.date.fromtimestamp(ts_ms / 1000.0).isoformat()

        sec_name = name or str(picked.get("secName") or "").strip() or code6
        safe_name = _sanitize_name(sec_name, max_len=30)
        fy = _extract_year_from_title(title) or year or (int(as_of[:4]) if as_of else datetime.date.today().year)

        if kind == "report":
            stem = f"{code6}_{safe_name}_{fy}_an"
        elif kind == "semiannual":
            stem = f"{code6}_{safe_name}_{fy}_hb"
        elif kind == "quarterly":
            q_tag = _detect_quarter_tag(title) or norm_q or "q1"
            stem = f"{code6}_{safe_name}_{fy}_{q_tag}"
        else:
            safe_title = _sanitize_name(title, max_len=60)
            stem = f"{code6}_{safe_name}_notice_{safe_title}"

        comp_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = comp_dir / f"{stem}.pdf"
        md_path = comp_dir / f"{stem}.md"
        txt_path = comp_dir / f"{stem}.txt"

        # 3) Check exact target MD (preferred) or TXT cache if use_cache
        if use_cache:
            cached_out = (
                md_path
                if (md_path.is_file() and md_path.stat().st_size > 0)
                else (txt_path if (txt_path.is_file() and txt_path.stat().st_size > 0) else None)
            )
            if cached_out is not None:
                c_kind = "md" if cached_out.suffix.lower() == ".md" else "txt"
                return Envelope(
                    domain="filings",
                    symbol=canon,
                    provider=self.name,
                    data={
                        "kind": c_kind,
                        "filing_kind": kind,
                        "path": str(cached_out),
                        f"{c_kind}_path": str(cached_out),
                        "pdf_path": str(pdf_path),
                        "title": title,
                        "url": pdf_url,
                    },
                    as_of=as_of,
                    ccy="CNY",
                    notes=[f"命中本地缓存 ({kind})：{title}"],
                )

        # 4) Download PDF bytes and convert (mineru_service .md-first, fallback PyMuPDF .txt)
        pdf_bytes = http_get_bytes(
            pdf_url,
            headers=_CNINFO_HEADERS,
            timeout=120.0,
            use_proxy=False,
        )
        if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
            raise RuntimeError(f"CNINFO downloaded non-PDF payload from {pdf_url}")

        atomic_write_bytes(pdf_path, pdf_bytes)
        out_path: Path | None = None
        try:
            out_path = self.store.pdf_to_txt(
                pdf_path,
                None,
                min_pages=min_pages,
                min_chars=min_chars,
            )
            extracted = out_path.read_text(encoding="utf-8")
            cn_count = _count_cn_chars(extracted)
            if cn_count < min_cn_chars:
                raise ValueError(
                    f"PDF {pdf_path.name} extracted only {cn_count} Chinese char(s) "
                    f"(min_cn_chars={min_cn_chars}); likely scanned or fragmented PDF"
                )
        except Exception as exc:
            pdf_path.unlink(missing_ok=True)
            if out_path is not None:
                out_path.unlink(missing_ok=True)
            md_path.unlink(missing_ok=True)
            txt_path.unlink(missing_ok=True)
            raise RuntimeError(f"CNINFO PDF validation/conversion failed for {pdf_path.name}: {exc}") from exc

        out_kind = "md" if out_path.suffix.lower() == ".md" else "txt"
        return Envelope(
            domain="filings",
            symbol=canon,
            provider=self.name,
            data={
                "kind": out_kind,
                "filing_kind": kind,
                "path": str(out_path),
                f"{out_kind}_path": str(out_path),
                "pdf_path": str(pdf_path),
                "title": title,
                "url": pdf_url,
                "year": fy,
            },
            as_of=as_of,
            ccy="CNY",
            notes=[f"巨潮直连 ({kind})：{title}"],
        )
