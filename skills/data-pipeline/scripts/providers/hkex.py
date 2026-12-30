"""HKEXnews (港交所披露易) direct filing provider for Hong Kong stocks."""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any, Optional

from core.config import PipelineConfig, load_config
from core.http_client import http_get, http_get_bytes
from core.io_utils import atomic_write_bytes
from core.protocol import CallerError, Envelope
from core.symbols import bare_code, canonical_symbol, market_code
from storage.ir_materials import IrMaterialsStore

_HKEX_HEADERS: dict[str, str] = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Referer": "https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=zh",
}

CN_DIGIT_MAP: dict[str, int] = {
    "零": 0,
    "〇": 0,
    "○": 0,
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

KIND_TO_SUFFIX: dict[str, str] = {
    "report": "an",
    "semiannual": "ir",
    "interim": "ir",
    "quarterly": "q3",
}

YEAR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "annual": ("年報", "年报", "年度報告", "年度报告", "Annual Report"),
    "interim": ("中期報告", "中期报告", "Interim Report"),
    "interim_notice": ("六個月", "六个月", "中期業績", "中期业绩", "Interim Results"),
    "quarterly": (
        "第三季度最新業務狀況",
        "第三季度最新业务状况",
        "Third Quarterly",
        "季度業績",
        "季度业绩",
        "Quarterly Results",
        "三個月及九個月",
        "三个月及九个月",
    ),
}

EXCLUDE_MARKERS: tuple[str, ...] = (
    "ESG",
    "環境",
    "环境",
    "社會",
    "社会",
    "Sustainability",
    "可持續",
    "可持续",
)

# 季度标题期别判定：阿里等非 12 月财年的「截至二零二六年六月三十日止三個月季度業績」
# 实为 CY26Q2/FYQ1，只靠宽泛关键词「季度業績」会误落成 *_q3.pdf
THIRD_MARKERS: tuple[str, ...] = ("九個月", "九个月", "Nine Months", "第三", "Third")
FIRST_QUARTER_MARKERS: tuple[str, ...] = ("第一季度", "First Quarterly")
THREE_MONTH_MARKERS: tuple[str, ...] = ("三個月", "三个月", "Three Months")
H1_END_MONTHS: tuple[str, ...] = ("三月", "六月", "March", "June")

MIN_SIZE_ANNUAL_INTERIM = 50_000
MIN_SIZE_QUARTERLY = 20_000


def is_q3_title(title: str) -> bool:
    """Return True if title is a valid Q3/9M quarterly candidate; False for Q1/H1 three-month notices."""
    if any(k in title for k in FIRST_QUARTER_MARKERS):
        return False
    if (
        any(k in title for k in THREE_MONTH_MARKERS)
        and not any(k in title for k in THIRD_MARKERS)
        and any(k in title for k in H1_END_MONTHS)
    ):
        return False
    return True


def _sanitize_name(text: str, max_len: int = 30) -> str:
    cleaned = re.sub(r"[/\\:*?\"<>|\s]+", "_", str(text or "").strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned[:max_len] or "hk"


def _is_traditional_zh(title: str, link: str) -> bool:
    lower_link = link.lower()
    if lower_link.endswith("_c.pdf"):
        return True
    if re.search(r"[\u4e00-\u9fff]", title):
        return True
    return False


class HkexProvider:
    """Direct HKEXnews (港交所披露易) downloader for Hong Kong filings."""

    name = "hkex"
    limitations = [
        "仅支持港股（港交所披露易官方直连/代理）",
        "支持 kind=report(年报)/semiannual(中期报告/业绩公告)/quarterly(Q3业务更新/季度业绩)",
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
            return market_code(symbol) == "hk"
        except ValueError:
            return False

    def _proxy_kwargs(self) -> dict[str, Any]:
        if self.config.proxy:
            return {"use_proxy": True, "proxy": self.config.proxy}
        return {"use_proxy": False, "proxy": None}

    @staticmethod
    def _year_from_title(title: str) -> Optional[int]:
        max_yr = datetime.date.today().year + 1
        m = re.search(r"(20\d{2})", title)
        if m:
            y = int(m.group(1))
            if 2000 <= y <= max_yr:
                return y
        m = re.search(r"[零〇○一二三四五六七八九]{4}", title)
        if m:
            try:
                y = int("".join(str(CN_DIGIT_MAP[c]) for c in m.group(0)))
                if 2000 <= y <= max_yr:
                    return y
            except KeyError:
                pass
        return None

    @staticmethod
    def _year_from_date(date_str: str) -> Optional[int]:
        raw = str(date_str or "").strip().split(" ")[0]
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y/%m/%d"):
            try:
                return datetime.datetime.strptime(raw, fmt).year
            except ValueError:
                continue
        return None

    @staticmethod
    def _iso_date_from_hkex(date_str: str) -> Optional[str]:
        raw = str(date_str or "").strip().split(" ")[0]
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y/%m/%d"):
            try:
                return datetime.datetime.strptime(raw, fmt).date().isoformat()
            except ValueError:
                continue
        return None

    def _get_stock_id(self, bare: str) -> Optional[str]:
        url = (
            "https://www1.hkexnews.hk/search/prefix.do"
            f"?callback=cb&lang=ZH&type=A&name={bare}&market=SEHK"
        )
        raw = http_get(
            url,
            headers=_HKEX_HEADERS,
            timeout=30.0,
            **self._proxy_kwargs(),
        )
        m = re.search(r'"stockId"\s*:\s*(\d+)', raw)
        return m.group(1) if m else None

    def _search(self, stock_id: str, d_from: str, d_to: str) -> list[dict[str, str]]:
        url = (
            "https://www1.hkexnews.hk/search/titleSearchServlet.do"
            f"?sortDir=0&sortByOptions=DateTime&category=0&market=SEHK"
            f"&stockId={stock_id}&documentType=-1&fromDate={d_from}&toDate={d_to}"
            "&title=&searchType=1&t1code=-2&t2Gcode=-2&t2code=-2&rowRange=200&lang=ZH"
        )
        raw = http_get(
            url,
            headers=_HKEX_HEADERS,
            timeout=60.0,
            **self._proxy_kwargs(),
        )
        try:
            outer = json.loads(raw)
            result_field = outer.get("result")
            rows = json.loads(result_field) if isinstance(result_field, str) else (result_field or [])
        except (ValueError, TypeError, AttributeError):
            return []

        docs: list[dict[str, str]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            docs.append(
                {
                    "title": str(row.get("TITLE") or row.get("title") or ""),
                    "date": str(row.get("DATE_TIME") or row.get("date") or ""),
                    "link": str(row.get("FILE_LINK") or row.get("link") or ""),
                }
            )
        return docs

    def _find_cached_txt(
        self,
        comp_dir: Path,
        bare: str,
        suffix: str,
        year: Optional[int],
    ) -> Optional[Path]:
        if not comp_dir.is_dir():
            return None
        year_pat = str(year) if year is not None else "*"
        matches = [
            p
            for p in (
                list(comp_dir.glob(f"{bare}_*_{year_pat}_{suffix}.md"))
                + list(comp_dir.glob(f"{bare}_*_{year_pat}_{suffix}.txt"))
            )
            if p.is_file() and p.stat().st_size > 0
        ]
        if not matches:
            return None
        matches.sort(key=lambda p: (1 if p.suffix.lower() == ".md" else 0, p.stat().st_mtime, p.name))
        return matches[-1]

    def _fetch_events(self, canon: str, params: dict[str, Any]) -> Envelope:
        bare = bare_code(canon)
        days = max(1, int(params.get("days") or 540))
        limit = max(1, int(params.get("limit") or 150))
        today = datetime.date.today()
        end_dt = datetime.date.fromisoformat(str(params.get("end"))[:10]) if params.get("end") else today
        start_dt = (
            datetime.date.fromisoformat(str(params.get("start"))[:10])
            if params.get("start")
            else (end_dt - datetime.timedelta(days=days))
        )
        stock_id = self._get_stock_id(bare)
        if not stock_id:
            raise RuntimeError(f"HKEX stockId lookup failed for {canon} (code={bare})")
        docs = self._search(stock_id, start_dt.strftime("%Y%m%d"), end_dt.strftime("%Y%m%d"))
        notices: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for doc in docs:
            title = str(doc.get("title") or "").strip()
            link = str(doc.get("link") or "").strip()
            if not title:
                continue
            if any(ex in title for ex in EXCLUDE_MARKERS):
                continue
            iso = self._iso_date_from_hkex(doc.get("date", "")) or end_dt.isoformat()
            url = link if link.startswith("http") else (f"https://www1.hkexnews.hk{link}" if link else "")
            dkey = (url or title, iso)
            if dkey in seen:
                continue
            seen.add(dkey)
            notices.append(
                {
                    "id": "",
                    "symbol": canon,
                    "title": title,
                    "time": f"{iso} 00:00:00",
                    "url": url,
                    "source": "hkex",
                }
            )
        if not notices:
            raise RuntimeError(f"No HKEX announcements found for {canon} ({start_dt}..{end_dt})")
        notices.sort(key=lambda x: x["time"], reverse=True)
        notices = notices[:limit]
        return Envelope(
            domain="events",
            symbol=canon,
            provider=self.name,
            data={"notices": notices},
            as_of=notices[0]["time"][:10],
            ccy="HKD",
            notes=[f"港交所披露易 L1 公告窗口 {start_dt}..{end_dt}（共 {len(notices)} 条）"],
        )

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        if domain == "events":
            canon = canonical_symbol(symbol)
            if market_code(canon) != "hk":
                raise CallerError(f"HkexProvider only supports HK symbols, got {canon!r}")
            return self._fetch_events(canon, params)
        if domain != "filings":
            raise CallerError(f"HkexProvider only supports domain='filings'/'events', got {domain!r}")

        canon = canonical_symbol(symbol)
        if market_code(canon) != "hk":
            raise CallerError(f"HkexProvider only supports HK symbols, got {canon!r}")

        kind = str(params.get("kind") or "report").strip().lower()
        if kind not in KIND_TO_SUFFIX:
            raise CallerError(
                f"Unsupported kind {kind!r} for HkexProvider; expected report/semiannual/quarterly"
            )
        suffix = KIND_TO_SUFFIX[kind]

        raw_year = params.get("year")
        year: Optional[int] = None
        if raw_year is not None and str(raw_year).strip() != "":
            try:
                year = int(raw_year)
            except (TypeError, ValueError) as exc:
                raise CallerError(f"Invalid year parameter: {raw_year!r}") from exc

        bare = bare_code(canon)
        name = _sanitize_name(str(params.get("name") or bare))
        use_cache = params.get("use_cache", True) is not False and not bool(params.get("force", False))
        min_pages = int(params.get("min_pages", 1))
        min_chars = int(params.get("min_chars", 50))
        min_size = int(
            params.get(
                "min_size",
                MIN_SIZE_QUARTERLY if suffix == "q3" else MIN_SIZE_ANNUAL_INTERIM,
            )
        )

        comp_dir = self.store.company_dir(canon)

        # 1) Local TXT cache hit
        if use_cache:
            cached_txt = self._find_cached_txt(comp_dir, bare, suffix, year)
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
                    ccy="HKD",
                    notes=[f"命中本地缓存 ({kind})：{cached_txt.name}"],
                )

        # 2) Lookup stockId & search announcements
        stock_id = self._get_stock_id(bare)
        if not stock_id:
            raise RuntimeError(f"HKEX stockId lookup failed for {canon} (code={bare})")

        this_year = datetime.date.today().year
        if suffix == "q3":
            y = year or this_year
            d_from, d_to = f"{y}0101", f"{y}1231"
        elif year is not None:
            d_from, d_to = f"{year}0101", f"{min(year + 1, this_year + 1)}1231"
        else:
            d_from, d_to = f"{this_year - 2}0101", f"{this_year}1231"

        docs = self._search(stock_id, d_from, d_to)
        kw_key = {"an": "annual", "ir": "interim", "q3": "quarterly"}[suffix]
        kws = YEAR_KEYWORDS[kw_key]

        candidates: list[tuple[int, int, int, int, str, str, str]] = []
        for doc in docs:
            title = doc.get("title", "")
            link = doc.get("link", "")
            date_str = doc.get("date", "")
            if not title or not link:
                continue
            if any(ex in title for ex in EXCLUDE_MARKERS):
                continue

            is_full_report = 1
            if suffix == "ir":
                if any(k in title for k in kws):
                    is_full_report = 2
                elif any(k in title for k in YEAR_KEYWORDS["interim_notice"]):
                    is_full_report = 1
                else:
                    continue
            else:
                if not any(k in title for k in kws):
                    continue

            if suffix == "q3" and not is_q3_title(title):
                continue

            fy = self._year_from_title(title) or self._year_from_date(date_str)
            if fy is None:
                continue
            if year is not None and fy != year:
                continue

            zh_rank = 1 if _is_traditional_zh(title, link) else 0
            q3_rank = 1 if (suffix == "q3" and any(k in title for k in THIRD_MARKERS)) else 0
            candidates.append((fy, zh_rank, q3_rank, is_full_report, title, link, date_str))

        if not candidates:
            raise RuntimeError(
                f"No HKEX filing matched for {canon} (kind={kind}, year={year}, window={d_from}..{d_to})"
            )

        candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
        fy, _zh_rank, _q3_rank, _full_rank, title, link, date_str = candidates[0]
        url = link if link.startswith("http") else f"https://www1.hkexnews.hk{link}"
        as_of = self._iso_date_from_hkex(date_str)

        comp_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = comp_dir / f"{bare}_{name}_{fy}_{suffix}.pdf"
        md_path = pdf_path.with_suffix(".md")
        txt_path = pdf_path.with_suffix(".txt")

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
                        "url": url,
                        "year": fy,
                    },
                    as_of=as_of,
                    ccy="HKD",
                    notes=[f"命中本地缓存 ({kind})：{title}"],
                )

        # 3) Download PDF and validate size + conversion (mineru_service .md-first, fallback PyMuPDF .txt)
        pdf_bytes = http_get_bytes(
            url,
            headers=_HKEX_HEADERS,
            timeout=180.0,
            **self._proxy_kwargs(),
        )
        if len(pdf_bytes) < min_size or not pdf_bytes.startswith(b"%PDF"):
            raise RuntimeError(
                f"HKEX PDF integrity check failed for {url}: size={len(pdf_bytes)} < min_size={min_size}"
            )

        atomic_write_bytes(pdf_path, pdf_bytes)
        out_path: Path | None = None
        try:
            out_path = self.store.pdf_to_txt(
                pdf_path,
                None,
                min_pages=min_pages,
                min_chars=min_chars,
            )
        except Exception as exc:
            pdf_path.unlink(missing_ok=True)
            if out_path is not None:
                out_path.unlink(missing_ok=True)
            md_path.unlink(missing_ok=True)
            txt_path.unlink(missing_ok=True)
            raise RuntimeError(f"HKEX PDF conversion failed for {pdf_path.name}: {exc}") from exc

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
                "url": url,
                "year": fy,
            },
            as_of=as_of,
            ccy="HKD",
            notes=[f"港交所披露易 ({kind})：{title[:80]}"],
        )
