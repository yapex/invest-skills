"""Concurrent IR filing fetcher with local cache scanning and multi-core PDF-to-TXT conversion."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any, Optional, Sequence

from builders.filings_fallback import _filename_matches_year, _filing_kind, _pick_filing_for_period
from core.config import PipelineConfig, load_config
from core.engine import FallbackEngine
from core.symbols import canonical_symbol, market_code
from providers.registry import build_engine
from storage.ir_materials import IrMaterialsStore

_TARGET_DEFAULT_YEARS: dict[str, int] = {
    "teardown": 3,
    "earnings-teardown": 3,
    "risk-scan": 10,
    "3r": 10,
    "3r-framework": 10,
    "all": 10,
}

# SEC EDGAR enforces strict request-rate etiquette; cap concurrency for US tickers.
_SEC_MAX_WORKERS = 2


def _resolve_years(target: str, years: Optional[int]) -> int:
    if years is not None:
        return max(1, int(years))
    key = (target or "all").strip().lower()
    return _TARGET_DEFAULT_YEARS.get(key, 10)


def _latest_periodic_spec(mkt: str, ref: date) -> tuple[str, dict[str, Any]]:
    """Determine the latest interim/quarterly filing period label and provider params."""
    y, m = ref.year, ref.month
    if mkt == "cn":
        if m <= 3:
            return f"FY{y - 1}Q3", {"kind": "quarterly", "year": y - 1, "quarter": "q3"}
        if m <= 7:
            return f"FY{y}Q1", {"kind": "quarterly", "year": y, "quarter": "q1"}
        if m <= 9:
            return f"FY{y}H1", {"kind": "semiannual", "year": y}
        return f"FY{y}Q3", {"kind": "quarterly", "year": y, "quarter": "q3"}

    if mkt == "hk":
        if m <= 7:
            return f"FY{y - 1}H1", {"kind": "semiannual", "year": y - 1}
        return f"FY{y}H1", {"kind": "semiannual", "year": y}

    # US (10-Q)
    if m <= 3:
        return f"FY{y - 1}Q3", {"kind": "quarterly", "year": y - 1}
    if m <= 6:
        return f"FY{y}Q1", {"kind": "quarterly", "year": y}
    if m <= 9:
        return f"FY{y}Q2", {"kind": "quarterly", "year": y}
    return f"FY{y}Q3", {"kind": "quarterly", "year": y}


def _pick_pdf_without_txt(files: Sequence[Path], period: str) -> Optional[Path]:
    """Find a local .pdf matching `period` whose sibling .txt is missing or empty."""
    import re

    m = re.match(r"^FY(\d{4})(Q[1-4]|H[12])?$", period)
    if not m:
        return None
    year = m.group(1)
    suffix = m.group(2) or "FY"
    wanted_kind = {"FY": "FY", "H1": "H1", "H2": "FY", "Q1": "Q1", "Q2": "H1", "Q3": "Q3", "Q4": "FY"}[suffix]

    pdfs = [p for p in files if p.suffix.lower() == ".pdf" and _filename_matches_year(p.name, year)]
    if not pdfs:
        return None

    exact = [p for p in pdfs if _filing_kind(p.name) == wanted_kind]
    candidates = exact
    if not candidates and wanted_kind == "FY":
        candidates = [p for p in pdfs if _filing_kind(p.name) is None]
    if not candidates:
        return None

    candidates.sort(key=lambda p: (len(p.name), p.name))
    pdf = candidates[0]
    txt = pdf.with_suffix(".txt")
    if txt.is_file() and txt.stat().st_size > 0:
        return None
    return pdf


def _extract_unconverted_pdf(env_data: Any) -> Optional[Path]:
    """Return pdf_path from a filings Envelope if the PDF exists but its TXT does not."""
    if not isinstance(env_data, dict):
        return None
    raw_pdf = env_data.get("pdf_path")
    if not raw_pdf:
        return None
    pdf_path = Path(str(raw_pdf))
    if not pdf_path.is_file():
        return None
    raw_txt = env_data.get("txt_path") or env_data.get("path")
    txt_path = Path(str(raw_txt)) if raw_txt and str(raw_txt).lower().endswith(".txt") else pdf_path.with_suffix(".txt")
    if txt_path.is_file() and txt_path.stat().st_size > 0:
        return None
    return pdf_path


def ensure_filings(
    symbol: str,
    *,
    years: Optional[int] = None,
    target: str = "all",
    engine: Optional[FallbackEngine] = None,
    ir_store: Optional[IrMaterialsStore] = None,
    company_name: Optional[str] = None,
    max_workers: int = 4,
    config: Optional[PipelineConfig] = None,
    as_of: Optional[str] = None,
) -> dict[str, list[str]]:
    """Ensure required annual and latest periodic filings exist locally as TXT.

    Window defaults:
      * ``target="teardown"`` -> last 3 annual reports + latest interim/quarterly filing
      * ``target="risk-scan"`` / ``"3r"`` / ``"all"`` -> last 10 annual reports + latest interim/quarterly filing
      * Explicit ``years`` overrides the target default.

    Missing filings are fetched concurrently via ``engine.get("filings", ...)``
    (US/SEC tickers are automatically capped at ``max_workers=2``). Any PDFs
    lacking a converted TXT are batch-converted in parallel via
    ``ir_store.batch_pdf_to_txt()``.
    """
    canon = canonical_symbol(symbol)
    mkt = market_code(canon).lower()
    cfg = config or load_config()
    ir = ir_store or IrMaterialsStore(cfg.ir_root)
    eng = engine or build_engine(cfg, ir_store=ir)

    ref_date = date.fromisoformat(as_of[:10]) if as_of else date.today()
    eff_years = _resolve_years(target, years)
    latest_fy = ref_date.year - 1

    # Build ordered list of (period_label, fetch_params)
    plan: list[tuple[str, dict[str, Any]]] = [
        (f"FY{yr}", {"kind": "report", "year": yr})
        for yr in range(latest_fy, latest_fy - eff_years, -1)
    ]
    latest_label, latest_params = _latest_periodic_spec(mkt, ref_date)
    plan.append((latest_label, latest_params))

    existing_files = ir.find_filings(canon)
    requested: list[str] = []
    cached: list[str] = []
    downloaded: list[str] = []
    failed: list[str] = []
    missing_tasks: list[tuple[str, dict[str, Any]]] = []
    local_pdfs_to_convert: dict[str, Path] = {}

    for label, params in plan:
        requested.append(label)
        txt = _pick_filing_for_period(existing_files, label)
        if txt is not None and txt.is_file() and txt.stat().st_size > 0:
            cached.append(label)
            continue
        pdf_only = _pick_pdf_without_txt(existing_files, label)
        if pdf_only is not None:
            local_pdfs_to_convert[label] = pdf_only
            continue
        fetch_params = dict(params)
        if company_name:
            fetch_params["name"] = company_name
        missing_tasks.append((label, fetch_params))

    downloaded_pdfs_to_convert: dict[str, Path] = {}
    if missing_tasks:
        eff_workers = max(1, int(max_workers))
        if mkt == "us":
            eff_workers = min(eff_workers, _SEC_MAX_WORKERS)
        eff_workers = min(eff_workers, len(missing_tasks))

        def _fetch_one(task: tuple[str, dict[str, Any]]) -> tuple[str, Any, Optional[Exception]]:
            lbl, prms = task
            try:
                env = eng.get("filings", canon, **prms)
                return lbl, env, None
            except Exception as exc:
                return lbl, None, exc

        if eff_workers <= 1:
            outcomes = [_fetch_one(t) for t in missing_tasks]
        else:
            with ThreadPoolExecutor(max_workers=eff_workers) as pool:
                futs = [pool.submit(_fetch_one, t) for t in missing_tasks]
                outcomes = [f.result() for f in futs]

        for lbl, env, exc in outcomes:
            if exc is not None or env is None:
                err_msg = f"{type(exc).__name__}: {exc}" if exc is not None else "empty_response"
                failed.append(f"{lbl}: {err_msg}")
                continue
            unconverted = _extract_unconverted_pdf(env.data)
            if unconverted is not None:
                downloaded_pdfs_to_convert[lbl] = unconverted
            else:
                downloaded.append(lbl)

    # Batch-convert all PDFs missing TXT across CPU cores
    all_pdfs: list[Path] = list(
        dict.fromkeys(list(local_pdfs_to_convert.values()) + list(downloaded_pdfs_to_convert.values()))
    )
    if all_pdfs:
        conv_results = ir.batch_pdf_to_txt(all_pdfs)
        for lbl, pdf_path in local_pdfs_to_convert.items():
            res = conv_results.get(pdf_path)
            if isinstance(res, Exception) or res is None:
                failed.append(f"{lbl}: pdf_to_txt failed: {res}")
            else:
                cached.append(lbl)
        for lbl, pdf_path in downloaded_pdfs_to_convert.items():
            res = conv_results.get(pdf_path)
            if isinstance(res, Exception) or res is None:
                failed.append(f"{lbl}: pdf_to_txt failed: {res}")
            else:
                downloaded.append(lbl)

    return {
        "requested": requested,
        "cached": cached,
        "downloaded": downloaded,
        "failed": failed,
    }
