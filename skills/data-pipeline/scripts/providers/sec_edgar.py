"""SEC EDGAR direct filing provider for US 10-K / 20-F / 10-Q filings."""

from __future__ import annotations

import datetime
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Optional, Sequence

from core.config import PipelineConfig, load_config
from core.http_client import http_get, http_get_bytes
from core.io_utils import atomic_write_bytes, atomic_write_text
from core.protocol import CallerError, Envelope
from core.symbols import bare_code, canonical_symbol, market_code
from storage.ir_materials import IrMaterialsStore

MIN_SIZE_10K = 100_000
MIN_SIZE_10Q = 60_000

_ANNUAL_FORMS: tuple[str, ...] = ("10-K", "20-F")
_QUARTERLY_FORMS: tuple[str, ...] = ("10-Q",)
_EVENT_MATERIAL_FORMS: frozenset[str] = frozenset(
    {
        "8-K", "8-K/A", "DEF 14A", "DEFA14A", "PRE 14A",
        "10-K", "10-K/A", "10-Q", "10-Q/A", "20-F", "20-F/A", "6-K", "6-K/A",
        "SC 13D", "SC 13D/A", "SC 13G", "SC 13G/A",
        "S-3", "S-3ASR", "S-4", "NT 10-K", "NT 10-Q",
    }
)
_INSIDER_FORMS: frozenset[str] = frozenset({"4", "4/A", "144"})
_ITEM_8K_LABELS: dict[str, str] = {
    "1.01": "重大协议",
    "1.02": "协议终止",
    "2.01": "并购处置",
    "2.02": "业绩发布",
    "2.05": "重组裁员",
    "2.06": "重大减值",
    "4.01": "变更审计师",
    "4.02": "财报不可信赖",
    "5.02": "高管/董事变动",
    "8.01": "其他重大事件",
}


def _sanitize_name(text: str, max_len: int = 30) -> str:
    cleaned = re.sub(r"[/\\:*?\"<>|\s]+", "_", str(text or "").strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned[:max_len] or "us"


def _atomic_write_text(path: Path, text: str) -> None:
    atomic_write_text(path, text)


def _check_html_integrity(raw_bytes: bytes, min_size: int) -> bool:
    """Verify minimum byte size and closing </html> tag within the trailing 400 chars.

    Legacy SEC EDGAR full-submission HTML documents may end with
    ``</html>\\n</TEXT>\\n</DOCUMENT>``, so substring check on the last 400 chars
    is required instead of ``endswith("</html>")``.
    """
    if len(raw_bytes) < min_size:
        return False
    tail = raw_bytes[-800:].decode("utf-8", errors="ignore")[-400:].lower()
    return "</html" in tail


class SecEdgarProvider:
    """Direct SEC EDGAR downloader for US 10-K, 20-F (ADR), and 10-Q filings."""

    name = "sec_edgar"
    limitations = [
        "仅支持美股（SEC EDGAR 官方直连，带 User-Agent 头）",
        "支持 kind=report(10-K/20-F) 与 kind=quarterly(10-Q)",
        "仅 HTML 原文及转换后 TXT，无中文译本",
    ]

    def __init__(
        self,
        config: Optional[PipelineConfig] = None,
        store: Optional[IrMaterialsStore] = None,
    ) -> None:
        self.config = config or load_config()
        self.store = store or IrMaterialsStore(self.config.ir_root)
        self._cik_cache: dict[str, str] = {}

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.config.sec_user_agent,
            "Accept-Encoding": "gzip, deflate",
        }

    def supports(self, domain: str, symbol: str) -> bool:
        if domain not in ("filings", "events"):
            return False
        try:
            return market_code(symbol) == "us"
        except ValueError:
            return False

    def _tickers_cache_path(self) -> Path:
        return self.config.cache_dir / "sec_company_tickers.json"

    def _load_tickers_map(self) -> dict[str, Any]:
        cache_path = self._tickers_cache_path()
        try:
            raw = http_get(
                "https://www.sec.gov/files/company_tickers.json",
                headers=self._headers(),
                timeout=30.0,
                use_proxy=bool(self.config.proxy),
                proxy=self.config.proxy,
            )
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed:
                _atomic_write_text(cache_path, raw)
                return parsed
        except Exception:
            pass

        # Fallback to existing complete local cache to prevent CIKNone.json failures
        if cache_path.is_file() and cache_path.stat().st_size > 0:
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and cached:
                    return cached
            except (OSError, ValueError):
                pass
        return {}

    def _lookup_cik(self, ticker: str) -> Optional[str]:
        norm = ticker.upper()
        if norm in self._cik_cache:
            return self._cik_cache[norm]

        tickers_map = self._load_tickers_map()
        candidates = {norm, norm.replace(".", "-"), norm.replace("-", ".")}
        for row in tickers_map.values():
            if not isinstance(row, dict):
                continue
            row_ticker = str(row.get("ticker") or "").upper()
            if row_ticker in candidates and row.get("cik_str") is not None:
                cik = str(row["cik_str"]).zfill(10)
                self._cik_cache[norm] = cik
                return cik
        return None

    def _listing(
        self,
        cik: str,
        forms: Sequence[str],
    ) -> list[tuple[str, str, str, str, str]]:
        """Merge filings.recent and all filings.files[] archive chunks, sorted newest first."""
        raw_main = http_get(
            f"https://data.sec.gov/submissions/CIK{cik}.json",
            headers=self._headers(),
            timeout=30.0,
            use_proxy=bool(self.config.proxy),
            proxy=self.config.proxy,
        )
        main = json.loads(raw_main)
        filings = main.get("filings") if isinstance(main, dict) else None
        if not isinstance(filings, dict):
            return []

        blocks: list[dict[str, Any]] = []
        recent = filings.get("recent")
        if isinstance(recent, dict):
            blocks.append(recent)

        for file_meta in filings.get("files") or []:
            if not isinstance(file_meta, dict):
                continue
            fn = str(file_meta.get("name") or "").strip()
            if not fn:
                continue
            try:
                raw_chunk = http_get(
                    f"https://data.sec.gov/submissions/{fn}",
                    headers=self._headers(),
                    timeout=30.0,
                    use_proxy=bool(self.config.proxy),
                    proxy=self.config.proxy,
                )
                chunk = json.loads(raw_chunk)
                if isinstance(chunk, dict):
                    blocks.append(chunk)
            except Exception:
                continue

        allowed = set(forms)
        rows: list[tuple[str, str, str, str, str]] = []
        seen_acc: set[str] = set()
        for block in blocks:
            form_list = block.get("form") or []
            n = len(form_list)
            if not n:
                continue
            dates = block.get("filingDate") or [""] * n
            accs = block.get("accessionNumber") or [""] * n
            docs = block.get("primaryDocument") or [""] * n
            rdts = block.get("reportDate") or [""] * n
            for frm, fdate, acc, doc, rdate in zip(form_list, dates, accs, docs, rdts):
                if frm not in allowed:
                    continue
                if not acc or not doc or acc in seen_acc:
                    continue
                seen_acc.add(acc)
                rows.append((str(fdate or ""), str(acc), str(doc), str(rdate or ""), str(frm)))

        # Sort newest filingDate first; prefer 10-K over 20-F on tie
        rows.sort(key=lambda r: (r[0], 1 if r[4] == "10-K" else 0), reverse=True)
        return rows

    def _find_cached(
        self,
        comp_dir: Path,
        ticker: str,
        suffix: str,
        *,
        tenq: bool,
        year: Optional[int],
    ) -> Optional[Path]:
        if not comp_dir.is_dir():
            return None
        year_pat = f"{year}-*" if (tenq and year is not None) else (str(year) if year is not None else "*")
        matches = [
            p
            for p in comp_dir.glob(f"{ticker}_*_{year_pat}_{suffix}.html")
            if p.is_file() and p.stat().st_size > 0
        ]
        if not matches:
            return None
        def _cache_sort_key(p: Path) -> tuple[str, float, str]:
            m = re.search(r"_(\d{4}(?:-\d{2}-\d{2})?)_(?:10q|an)\.html$", p.name, re.I)
            stamp = m.group(1) if m else ""
            return (stamp, p.stat().st_mtime, p.name)

        matches.sort(key=_cache_sort_key)
        return matches[-1]

    def _ensure_clean_txt(self, html_path: Path, txt_path: Path) -> Path:
        """Convert HTML to TXT when missing, empty, or polluted by an oversized inline-XBRL line 1."""
        needs_regen = not txt_path.is_file() or txt_path.stat().st_size == 0
        if not needs_regen and html_path.is_file():
            try:
                with txt_path.open("r", encoding="utf-8", errors="ignore") as f:
                    first_line = f.readline()
                if len(first_line) >= 5000:
                    needs_regen = True
            except OSError:
                needs_regen = True
        if needs_regen:
            return self.store.html_to_txt(html_path, txt_path)
        return txt_path

    def _fetch_events(self, canon: str, params: dict[str, Any]) -> Envelope:
        ticker = bare_code(canon)
        cik = self._lookup_cik(ticker)
        if not cik:
            raise RuntimeError(f"SEC EDGAR CIK lookup failed for ticker {ticker!r}")
        days = max(1, int(params.get("days") or 540))
        limit = max(1, int(params.get("limit") or 120))
        today = datetime.date.today()
        end_iso = str(params.get("end") or today.isoformat())[:10]
        start_iso = str(params.get("start") or (today - datetime.timedelta(days=days)).isoformat())[:10]

        raw_main = http_get(
            f"https://data.sec.gov/submissions/CIK{cik}.json",
            headers=self._headers(),
            timeout=30.0,
            use_proxy=bool(self.config.proxy),
            proxy=self.config.proxy,
        )
        main = json.loads(raw_main)
        recent = ((main.get("filings") or {}).get("recent") or {}) if isinstance(main, dict) else {}
        forms = recent.get("form") or []
        n = len(forms)
        fdates = recent.get("filingDate") or [""] * n
        rdates = recent.get("reportDate") or [""] * n
        accs = recent.get("accessionNumber") or [""] * n
        docs = recent.get("primaryDocument") or [""] * n
        descs = recent.get("primaryDocDescription") or [""] * n
        items_list = recent.get("items") or [[] for _ in range(n)]

        material: list[dict[str, Any]] = []
        insider: list[dict[str, Any]] = []
        seen: set[str] = set()
        cik_int = int(cik)

        for idx in range(n):
            frm = str(forms[idx] or "").strip().upper()
            fdate = str(fdates[idx] or "")[:10]
            if not fdate or fdate < start_iso or fdate > end_iso:
                continue
            acc = str(accs[idx] or "").strip()
            if not acc or acc in seen:
                continue
            is_material = frm in _EVENT_MATERIAL_FORMS
            is_insider = frm in _INSIDER_FORMS
            if not (is_material or is_insider):
                continue
            if is_insider and len(insider) >= 5:
                continue
            seen.add(acc)
            doc = str(docs[idx] or "").strip()
            desc = str(descs[idx] or "").strip()
            raw_items = items_list[idx] if idx < len(items_list) else []
            item_codes = [str(it).strip() for it in (raw_items if isinstance(raw_items, list) else []) if str(it).strip()]
            title = f"{frm} - {desc}" if desc else frm
            if item_codes:
                labeled = [
                    f"{code}({_ITEM_8K_LABELS[code]})" if code in _ITEM_8K_LABELS else code
                    for code in item_codes
                ]
                title = f"{title} [Items: {', '.join(labeled)}]"
            acc_nodash = acc.replace("-", "")
            url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{doc}" if doc else ""
            rec = {
                "id": acc,
                "symbol": canon,
                "form": frm,
                "title": title,
                "time": fdate,
                "report_date": str(rdates[idx] or "")[:10],
                "items": item_codes,
                "url": url,
                "source": "sec_edgar",
            }
            if is_material:
                material.append(rec)
            else:
                insider.append(rec)

        combined = material + insider
        if not combined:
            raise RuntimeError(f"No SEC EDGAR events found for {canon} ({start_iso}..{end_iso})")

        combined.sort(key=lambda x: (x["time"], 1 if x["form"] in _EVENT_MATERIAL_FORMS else 0), reverse=True)
        combined = combined[:limit]
        return Envelope(
            domain="events",
            symbol=canon,
            provider=self.name,
            data={"notices": combined},
            as_of=combined[0]["time"][:10],
            ccy="USD",
            notes=[f"SEC EDGAR L1 重大申报窗口 {start_iso}..{end_iso}（重大 {len(material)} 条，附最新内部人 {len(insider)} 条）"],
        )

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        if domain == "events":
            canon = canonical_symbol(symbol)
            if market_code(canon) != "us":
                raise CallerError(f"SecEdgarProvider only supports US symbols, got {canon!r}")
            return self._fetch_events(canon, params)
        if domain != "filings":
            raise CallerError(f"SecEdgarProvider only supports domain='filings'/'events', got {domain!r}")

        canon = canonical_symbol(symbol)
        if market_code(canon) != "us":
            raise CallerError(f"SecEdgarProvider only supports US symbols, got {canon!r}")

        kind = str(params.get("kind") or "report").strip().lower()
        if kind not in ("report", "quarterly"):
            raise CallerError(
                f"Unsupported kind {kind!r} for SecEdgarProvider; expected 'report' or 'quarterly'"
            )
        tenq = kind == "quarterly"
        forms = _QUARTERLY_FORMS if tenq else _ANNUAL_FORMS
        suffix = "10q" if tenq else "an"
        min_size = int(params.get("min_size", MIN_SIZE_10Q if tenq else MIN_SIZE_10K))

        raw_year = params.get("year")
        year: Optional[int] = None
        if raw_year is not None and str(raw_year).strip() != "":
            try:
                year = int(raw_year)
            except (TypeError, ValueError) as exc:
                raise CallerError(f"Invalid year parameter: {raw_year!r}") from exc

        raw_offset = params.get("offset", 0)
        try:
            offset = int(0 if raw_offset is None or raw_offset == "" else raw_offset)
        except (TypeError, ValueError) as exc:
            raise CallerError(f"Invalid offset parameter: {raw_offset!r}") from exc
        if offset < 0:
            raise CallerError(f"offset must be non-negative, got {offset!r}")

        ticker = bare_code(canon)
        name = _sanitize_name(str(params.get("name") or ticker))
        use_cache = params.get("use_cache", True) is not False and not bool(params.get("force", False))

        comp_dir = self.store.company_dir(canon)

        # 1) Local cache hit (skipped when offset > 0 so multiple recent 10-Q filings don't collide)
        if use_cache and offset == 0:
            cached_html = self._find_cached(comp_dir, ticker, suffix, tenq=tenq, year=year)
            if cached_html is not None:
                cached_txt = self._ensure_clean_txt(cached_html, cached_html.with_suffix(".txt"))
                cached_data: dict[str, Any] = {
                    "kind": "txt",
                    "filing_kind": kind,
                    "path": str(cached_txt),
                    "txt_path": str(cached_txt),
                    "html_path": str(cached_html),
                    "format": "sec_10q_html" if tenq else "sec_10k_html",
                }
                if tenq:
                    cached_data["form"] = "10-Q"
                    m_rd = re.search(r"_(\d{4}-\d{2}-\d{2})_10q\.html$", cached_html.name, re.I)
                    if m_rd:
                        cached_data["report_date"] = m_rd.group(1)
                else:
                    cached_data["form"] = "10-K"
                return Envelope(
                    domain="filings",
                    symbol=canon,
                    provider=self.name,
                    data=cached_data,
                    ccy="USD",
                    notes=[f"命中本地缓存 ({kind})：{cached_html.name}"],
                )

        # 2) Resolve CIK and list filings across recent + archive chunks
        cik = self._lookup_cik(ticker)
        if not cik:
            raise RuntimeError(f"SEC EDGAR CIK lookup failed for ticker {ticker!r}")

        rows = self._listing(cik, forms)
        if year is not None:
            year_s = str(year)
            by_report = [r for r in rows if r[3][:4] == year_s]
            rows = by_report if by_report else [r for r in rows if r[0][:4] == year_s]

        if not rows:
            raise RuntimeError(
                f"No SEC EDGAR {'/'.join(forms)} filing found for {canon} (CIK={cik}, year={year})"
            )
        if offset >= len(rows):
            raise RuntimeError(
                f"No SEC EDGAR {'/'.join(forms)} filing found for {canon} "
                f"at offset={offset} (available={len(rows)})"
            )

        fdate, acc, doc, rdate, matched_form = rows[offset]
        stamp = (rdate or fdate) if tenq else (rdate or fdate)[:4]
        acc_nodash = acc.replace("-", "")
        url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc_nodash}/{doc}"

        fmt = "sec_10q_html" if tenq else ("sec_20f_html" if matched_form == "20-F" else "sec_10k_html")
        html_path = comp_dir / f"{ticker}_{name}_{stamp}_{suffix}.html"
        txt_path = html_path.with_suffix(".txt")

        if use_cache and offset > 0 and html_path.is_file() and html_path.stat().st_size >= min_size:
            txt_path = self._ensure_clean_txt(html_path, txt_path)
            return Envelope(
                domain="filings",
                symbol=canon,
                provider=self.name,
                data={
                    "kind": "txt",
                    "filing_kind": kind,
                    "form": matched_form,
                    "path": str(txt_path),
                    "txt_path": str(txt_path),
                    "html_path": str(html_path),
                    "url": url,
                    "report_date": rdate,
                    "filing_date": fdate,
                    "accession": acc,
                    "format": fmt,
                },
                as_of=fdate or rdate or None,
                ccy="USD",
                notes=[f"命中本地缓存 ({kind})：{html_path.name}"],
            )

        # 3) Download HTML and verify integrity
        html_bytes = http_get_bytes(
            url,
            headers=self._headers(),
            timeout=180.0,
            use_proxy=bool(self.config.proxy),
            proxy=self.config.proxy,
        )
        if not _check_html_integrity(html_bytes, min_size=min_size):
            raise RuntimeError(
                f"SEC EDGAR HTML integrity check failed for {url}: "
                f"size={len(html_bytes)} (min_size={min_size}) or missing closing </html>"
            )

        comp_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(html_path, html_bytes)

        try:
            self.store.html_to_txt(html_path, txt_path)
        except Exception as exc:
            txt_path.unlink(missing_ok=True)
            raise RuntimeError(f"SEC EDGAR HTML-to-TXT conversion failed for {html_path.name}: {exc}") from exc

        if tenq:
            notes = [
                f"SEC EDGAR {matched_form} (reportDate={rdate}, filingDate={fdate}, accession={acc})",
            ]
        else:
            notes = [
                f"SEC EDGAR {matched_form} FY{stamp} (reportDate={rdate}, filingDate={fdate}, accession={acc})",
                "年份=财年FY口径(reportDate优先,filingDate回退)",
            ]

        return Envelope(
            domain="filings",
            symbol=canon,
            provider=self.name,
            data={
                "kind": "txt",
                "filing_kind": kind,
                "form": matched_form,
                "path": str(txt_path),
                "txt_path": str(txt_path),
                "html_path": str(html_path),
                "url": url,
                "report_date": rdate,
                "filing_date": fdate,
                "accession": acc,
                "format": fmt,
            },
            as_of=fdate or rdate or None,
            ccy="USD",
            notes=notes,
        )
