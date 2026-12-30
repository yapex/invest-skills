"""One-command company IR material preparer (filings, transcripts, notices -> ir-materials only)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
from pathlib import Path
import re
import shutil
import time
from typing import Any, Optional, Sequence

from builders._shared import load_bundle_io
from builders.bundle_builder import TARGET_SKILLS_MAP, build_bundle, check_reusable_bundle
from builders.filing_fetcher import (
    _SEC_MAX_WORKERS,
    _extract_unconverted_pdf,
    _latest_periodic_spec,
    _pick_pdf_without_txt,
    is_truncated_pdf_txt,
    is_upgradeable_hk_interim_notice,
)
from builders.filings_fallback import _pick_filing_for_period
from builders.transcript_indexer import index_transcripts
from core.config import PipelineConfig, load_config
from core.engine import FallbackEngine
from core.io_utils import atomic_write_json
from core.protocol import CallerError, Envelope
from core.symbols import bare_code, canonical_symbol, market_code
from core.trace_log import classify_error_reason, get_logger
from providers.registry import build_engine
from providers.transcript import (
    inspect_transcript_quality,
    normalize_company_transcripts,
    promote_raw_transcripts,
)
from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore

VALID_SCOPES = ("latest", "recent", "full")
_HOT_CACHE_TTL_SEC = 6 * 3600

_HK_US_DUAL_LISTED: dict[str, str] = {
    "hk09961": "usTCOM",
    "hk09988": "usBABA",
    "hk09618": "usJD",
    "hk09888": "usBIDU",
    "hk09999": "usNTES",
    "hk02015": "usLI",
    "hk09868": "usXPEV",
    "hk09866": "usNIO",
    "hk01179": "usHTHT",
    "hk09626": "usBILI",
}

_DEFAULT_SCOPE_YEARS: dict[str, int] = {
    "latest": 1,
    "recent": 3,
    "full": 10,
}

# High-signal non-periodic CN announcement categories missing from annual/quarterly filings.
_CN_KEY_NOTICE_KEYWORDS: tuple[str, ...] = (
    "业绩预告",
    "业绩快报",
    "分红",
    "回购",
    "股权激励",
    "重大资产重组",
)

_TRANSPORT_ERROR_RE = re.compile(
    r"(?:"
    r"\b(?:timeout|timed out|connection|ssl|proxy|network|oserror|permission|"
    r"decode|rate limit|unauthorized|forbidden)\b"
    r"|\bhttp\s*(?:error|status)?\s*[:=]?\s*[45]\d{2}\b"
    r"|\bstatus\s*[:=]?\s*[45]\d{2}\b"
    r"|\b(?:429|500|502|503|504)\s+(?:too many|internal|bad gateway|service unavailable|gateway)\b"
    r")",
    re.IGNORECASE,
)

_NOT_AVAILABLE_MARKERS: tuple[str, ...] = (
    "no cninfo",
    "no hkex",
    "no sec",
    "no matching",
    "no announcement",
    "no filing",
    "no 10-k",
    "no 10-q",
    "no annual",
    "no semiannual",
    "no interim",
    "no quarterly",
    "no transcript",
    "not matched",
    "matched 0",
    "announcement matched",
    "out of range",
    "not_available",
    "not available",
    "none found",
    "does not exist",
    "no filings found",
    "filing not found",
    "transcript not found",
    "not found in hkex",
    "not found in cninfo",
)

_PERIOD_SORT_RE = re.compile(r"^(?:FY)?(\d{4})(?:(Q[1-4])|(H[12]))?$")
_FILENAME_PERIOD_RE = re.compile(r"(?:FY)?(20\d{2})[_-]?(Q[1-4]|H[12])?", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def classify_fetch_error(exc: Exception) -> str:
    """Classify a fetch failure as 'not_available' or 'failed' without false positives."""
    if isinstance(exc, CallerError):
        return "failed"
    msg = str(exc).lower()
    if _TRANSPORT_ERROR_RE.search(msg):
        return "failed"
    if any(tok in msg for tok in _NOT_AVAILABLE_MARKERS):
        return "not_available"
    return "failed"


def _is_cache_hit_envelope(env: Envelope) -> bool:
    """Return True when provider notes or payload indicate a local cache/archive hit."""
    for note in env.notes or ():
        low = str(note).lower()
        if "命中本地缓存" in low or "命中本地存档" in low or "cache_hit" in low:
            return True
    return isinstance(env.data, dict) and env.data.get("source") == "本地存档"


def _is_notice_file(path: Path) -> bool:
    """Return True if filename belongs to an announcement/notice rather than a periodic filing."""
    return "_notice_" in path.name.lower()


def _resolve_scope_years(scope: str, years: Optional[int]) -> int:
    if years is not None:
        val = int(years)
        if val < 1:
            raise CallerError(f"years must be >= 1, got {years}")
        return val
    return _DEFAULT_SCOPE_YEARS[scope]


def _resolve_company_name(
    eng: FallbackEngine,
    canon: str,
    company_name: Optional[str],
    *,
    refresh: bool,
) -> str:
    """Resolve company display name from override or profile provider (best-effort)."""
    if company_name and str(company_name).strip():
        return str(company_name).strip()
    try:
        env = eng.get("profile", canon, refresh=refresh)
    except Exception:
        return bare_code(canon)
    data = env.data
    if isinstance(data, dict):
        for key in ("name", "company_name", "short_name", "title"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return bare_code(canon)


def _due_cn_periodic_specs(ref: date, periodic_years: int) -> list[tuple[str, dict[str, Any]]]:
    """Enumerate CN periodic filing specs (Q1/H1/Q3) expected to exist through `ref`."""
    specs: list[tuple[str, dict[str, Any]]] = []
    cur_y, cur_m = ref.year, ref.month

    for offset in range(periodic_years + 1):
        yr = cur_y - offset
        if offset == 0:
            # Current calendar year: add slots only as statutory windows open.
            if cur_m >= 10:
                specs.append((f"FY{yr}Q3", {"kind": "quarterly", "year": yr, "quarter": "q3"}))
            if cur_m >= 8:
                specs.append((f"FY{yr}H1", {"kind": "semiannual", "year": yr}))
            if cur_m >= 4:
                specs.append((f"FY{yr}Q1", {"kind": "quarterly", "year": yr, "quarter": "q1"}))
        elif offset <= periodic_years:
            specs.append((f"FY{yr}Q3", {"kind": "quarterly", "year": yr, "quarter": "q3"}))
            specs.append((f"FY{yr}H1", {"kind": "semiannual", "year": yr}))
            specs.append((f"FY{yr}Q1", {"kind": "quarterly", "year": yr, "quarter": "q1"}))
    return specs


def _build_filing_plan(
    mkt: str,
    ref: date,
    scope: str,
    years: Optional[int],
    target: str = "all",
) -> list[tuple[str, dict[str, Any]]]:
    """Build ordered (slot_label, fetch_params) plan per market and scope."""
    eff_years = _resolve_scope_years(scope, years)
    eff_target = (target or "all").strip().lower()
    is_teardown = eff_target in ("teardown", "earnings-teardown")
    latest_fy = ref.year - 1

    if mkt == "us":
        # Non-calendar US fiscal years are handled cleanly via reverse-chronological offsets.
        annual_count = eff_years
        if scope == "latest":
            quarterly_count = 1
        elif scope == "recent":
            quarterly_count = 3
        else:
            quarterly_count = min(eff_years * 3, 12)
        plan: list[tuple[str, dict[str, Any]]] = [
            (f"10-K#{i + 1}", {"kind": "report", "offset": i}) for i in range(annual_count)
        ]
        plan.extend(
            (f"10-Q#{i + 1}", {"kind": "quarterly", "offset": i}) for i in range(quarterly_count)
        )
        return plan

    if mkt == "hk":
        h1_yr = ref.year if ref.month >= 8 else ref.year - 1
        q3_yr = ref.year if ref.month >= 10 else ref.year - 1
        plan = [
            (f"FY{yr}", {"kind": "report", "year": yr})
            for yr in range(latest_fy, latest_fy - eff_years, -1)
        ]
        if scope == "latest":
            if ref.month <= 4 and (latest_fy - eff_years) >= 2000:
                # Before annual statutory deadline, prior fiscal year may still be latest published.
                plan.append((f"FY{latest_fy - 1}", {"kind": "report", "year": latest_fy - 1}))
            plan.append((f"FY{h1_yr}H1", {"kind": "semiannual", "year": h1_yr}))
            # Always probe Q3 on HK so quarterly filers (e.g. 00700) download and non-filers (02020) record not_available.
            plan.append((f"FY{q3_yr}Q3", {"kind": "quarterly", "year": q3_yr, "quarter": "q3"}))
            if is_teardown:
                # Include prior-year same Q3 notice (typically 10-20p) for YoY teardown comparisons.
                plan.append((f"FY{q3_yr - 1}Q3", {"kind": "quarterly", "year": q3_yr - 1, "quarter": "q3"}))
            return plan

        h1_years = min(eff_years, 2) if scope == "recent" else min(eff_years, 5)
        for i in range(h1_years):
            yr = h1_yr - i
            plan.append((f"FY{yr}H1", {"kind": "semiannual", "year": yr}))
        q_years = 1 if scope == "recent" else min(eff_years, 2)
        for i in range(q_years):
            plan.append((f"FY{q3_yr - i}Q3", {"kind": "quarterly", "year": q3_yr - i, "quarter": "q3"}))
        return plan

    # Default: CN (sh / sz / bj)
    plan = [
        (f"FY{yr}", {"kind": "report", "year": yr})
        for yr in range(latest_fy, latest_fy - eff_years, -1)
    ]
    if scope == "latest":
        if ref.month <= 4:
            plan.append((f"FY{latest_fy - 1}", {"kind": "report", "year": latest_fy - 1}))
        latest_periodic, periodic_params = _latest_periodic_spec("cn", ref)
        plan.append((latest_periodic, periodic_params))
        if is_teardown and isinstance(periodic_params.get("year"), int):
            prev_yr = periodic_params["year"] - 1
            prev_lbl = re.sub(r"^FY\d{4}", f"FY{prev_yr}", latest_periodic)
            prev_params = dict(periodic_params)
            prev_params["year"] = prev_yr
            plan.append((prev_lbl, prev_params))
        return plan

    periodic_years = 1 if scope == "recent" else min(eff_years, 3)
    plan.extend(_due_cn_periodic_specs(ref, periodic_years))
    return plan


def _infer_us_period(slot_label: str, data: dict[str, Any], as_of: Optional[str]) -> str:
    """Derive a period token without fabricating calendar quarters for non-calendar US 10-Qs."""
    explicit = data.get("period")
    if isinstance(explicit, str) and explicit.strip():
        tok = explicit.strip().upper()
        return tok if tok.startswith("FY") else f"FY{tok}"

    form = str(data.get("form") or "").upper()
    fmt = str(data.get("format") or "").lower()
    raw_path = data.get("path") or data.get("txt_path") or data.get("html_path")
    name = Path(str(raw_path)).name if raw_path else ""
    is_annual = (
        "10-K" in form
        or "20-F" in form
        or fmt in ("sec_10k_html", "sec_20f_html")
        or slot_label.startswith("10-K")
        or "_an." in name.lower()
    )

    m_file = _FILENAME_PERIOD_RE.search(name) if name else None
    if m_file and m_file.group(2):
        return f"FY{m_file.group(1)}{m_file.group(2).upper()}"

    rep_raw = str(data.get("report_date") or "").strip()
    m_iso = _ISO_DATE_RE.search(rep_raw)
    if not m_iso and name:
        m_iso = _ISO_DATE_RE.search(name)
    if not m_iso and as_of:
        m_iso = _ISO_DATE_RE.search(str(as_of).strip())

    if is_annual:
        if len(rep_raw) >= 4 and rep_raw[:4].isdigit():
            return f"FY{rep_raw[:4]}"
        if m_file:
            return f"FY{m_file.group(1)}"
        if as_of and len(str(as_of).strip()) >= 4 and str(as_of).strip()[:4].isdigit():
            return f"FY{str(as_of).strip()[:4]}"
        return slot_label

    if m_iso:
        return f"10-Q_{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
    return slot_label


def _filing_recency_key(entry: dict[str, Any]) -> tuple[int, int, int, int]:
    """Compare filing recency accurately across explicit fiscal tokens and ISO report dates."""
    period = str(entry.get("period", "")).strip().upper()
    kind = str(entry.get("kind", "")).lower()

    m_tok = _PERIOD_SORT_RE.match(period)
    is_annual = kind == "report" and (not m_tok or (not m_tok.group(2) and not m_tok.group(3)))
    priority = 0 if is_annual else 1

    # Explicit periodic tokens (e.g. FY2026Q3 / FY2026H1) have unambiguous fiscal period ordering.
    if m_tok and (m_tok.group(2) or m_tok.group(3)):
        yr = int(m_tok.group(1))
        sub = m_tok.group(2) or m_tok.group(3)
        end_md = {
            "Q1": (3, 31),
            "Q2": (6, 30),
            "H1": (6, 30),
            "Q3": (9, 30),
            "Q4": (12, 31),
            "H2": (12, 31),
        }.get(sub, (12, 31))
        return (yr, end_md[0], end_md[1], priority)

    rep = str(entry.get("report_date") or "").strip()
    m_iso = _ISO_DATE_RE.search(rep) or _ISO_DATE_RE.search(str(entry.get("period") or ""))
    if m_iso:
        return (int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)), priority)

    if m_tok:
        return (int(m_tok.group(1)), 12, 31, priority)

    return (0, 0, 0, priority)


def _normalize_transcript_period(period: str) -> str:
    """Convert FY2026Q3 -> 2026Q3 and FY2025 -> 2025FY for TranscriptProvider."""
    clean = period.strip().upper()
    m = re.match(r"^FY(\d{4})(Q[1-4]|H[12])$", clean)
    if m:
        return f"{m.group(1)}{m.group(2)}"
    m_fy = re.match(r"^FY(\d{4})$", clean)
    if m_fy:
        return f"{m_fy.group(1)}FY"
    return clean


def _dedupe_filings(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate filing entries by resolved file path, preserving strongest status."""
    seen_paths: dict[str, dict[str, Any]] = {}
    no_path_seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []

    for item in entries:
        raw_path = item.get("path") or item.get("pdf_path")
        if raw_path:
            norm = str(Path(str(raw_path)))
            if norm in seen_paths:
                existing = seen_paths[norm]
                if existing.get("status") != "cached" and item.get("status") == "cached":
                    existing["status"] = "cached"
                continue
            seen_paths[norm] = item
            out.append(item)
        else:
            key = (str(item.get("period", "")), str(item.get("kind", "")))
            if key in no_path_seen:
                continue
            no_path_seen.add(key)
            out.append(item)
    return out


def _pick_latest_filing(entries: Sequence[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Pick the most recent usable (cached/downloaded) filing entry."""
    usable = [e for e in entries if e.get("status") in ("cached", "downloaded") and e.get("path")]
    if not usable:
        return None
    best = max(usable, key=_filing_recency_key)
    return {
        "period": best.get("period"),
        "kind": best.get("kind"),
        "path": best.get("path"),
        "pdf_path": best.get("pdf_path"),
        "report_date": best.get("report_date"),
    }


def _run_concurrent(
    tasks: list[tuple[Any, ...]],
    fn: Any,
    max_workers: int,
) -> list[Any]:
    """Execute `fn(*task)` up to `max_workers` concurrently, preserving order."""
    if not tasks:
        return []
    eff = max(1, min(int(max_workers), len(tasks)))
    if eff == 1:
        return [fn(*t) for t in tasks]
    with ThreadPoolExecutor(max_workers=eff) as pool:
        futs = [pool.submit(fn, *t) for t in tasks]
        return [f.result() for f in futs]


def _extract_notice_items(data: Any) -> list[dict[str, Any]]:
    """Normalize events/notices envelope payload into a list of dicts."""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ("notices", "events", "items", "records"):
            val = data.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    return []


def _prepare_filings(
    *,
    eng: FallbackEngine,
    ir: IrMaterialsStore,
    canon: str,
    mkt: str,
    resolved_name: str,
    ref_date: date,
    scope: str,
    years: Optional[int],
    refresh: bool,
    max_workers: int,
    target: str = "all",
) -> list[dict[str, Any]]:
    """Plan, check local periodic cache, and concurrently fetch missing filings."""
    plan = _build_filing_plan(mkt, ref_date, scope, years, target=target)
    existing_all = ir.find_filings(canon)
    existing_periodic = [p for p in existing_all if not _is_notice_file(p)]

    entries: list[dict[str, Any]] = []
    missing_tasks: list[tuple[str, dict[str, Any]]] = []
    local_pdfs: list[tuple[dict[str, Any], Path]] = []
    downloaded_pdfs: list[tuple[dict[str, Any], Path]] = []

    for label, params in plan:
        kind = str(params.get("kind", "report"))
        # For explicit fiscal labels (CN / HK), short-circuit from local ir-materials when not refreshing.
        if not refresh and label.startswith("FY"):
            txt = _pick_filing_for_period(existing_periodic, label)
            if txt is not None and txt.is_file() and txt.stat().st_size > 0:
                raw_yr = params.get("year")
                int_yr = raw_yr if isinstance(raw_yr, int) else None
                if not is_truncated_pdf_txt(txt):
                    if is_upgradeable_hk_interim_notice(txt, mkt, kind, int_yr, ref_date):
                        fetch_params = dict(params)
                        fetch_params["use_cache"] = False
                        fetch_params["force"] = True
                        if mkt != "us":
                            fetch_params["name"] = resolved_name
                        fetch_params["_fallback_cached_txt"] = str(txt)
                        missing_tasks.append((label, fetch_params))
                        continue
                    pdf_sib = txt.with_suffix(".pdf")
                    entries.append(
                        {
                            "period": label,
                            "kind": kind,
                            "status": "cached",
                            "path": str(txt),
                            "pdf_path": str(pdf_sib) if pdf_sib.is_file() else None,
                            "provider": "local_cache",
                        }
                    )
                    continue

            pdf_only = _pick_pdf_without_txt(existing_periodic, label)
            if pdf_only is not None:
                entry = {
                    "period": label,
                    "kind": kind,
                    "status": "cached",
                    "path": None,
                    "pdf_path": str(pdf_only),
                    "provider": "local_cache",
                }
                entries.append(entry)
                local_pdfs.append((entry, pdf_only))
                continue

        fetch_params = dict(params)
        fetch_params["use_cache"] = not refresh
        fetch_params["force"] = refresh
        if mkt != "us":
            fetch_params["name"] = resolved_name
        missing_tasks.append((label, fetch_params))

    if missing_tasks:
        eff_workers = max(1, int(max_workers))
        if mkt == "us":
            eff_workers = min(eff_workers, _SEC_MAX_WORKERS)

        def _fetch_one(lbl: str, prms: dict[str, Any]) -> tuple[str, dict[str, Any], Optional[Envelope], Optional[Exception]]:
            clean_prms = {k: v for k, v in prms.items() if not k.startswith("_")}
            eff_refresh = bool(refresh or clean_prms.get("force", False))
            try:
                env = eng.get("filings", canon, refresh=eff_refresh, **clean_prms)
                return lbl, prms, env, None
            except Exception as exc:
                return lbl, prms, None, exc

        outcomes = _run_concurrent(missing_tasks, _fetch_one, eff_workers)
        for lbl, prms, env, exc in outcomes:
            kind = str(prms.get("kind", "report"))
            fallback_cached = prms.get("_fallback_cached_txt")
            if exc is not None:
                if fallback_cached:
                    ftxt = Path(str(fallback_cached))
                    fpdf = ftxt.with_suffix(".pdf")
                    entries.append(
                        {
                            "period": lbl,
                            "kind": kind,
                            "status": "cached",
                            "path": str(ftxt),
                            "pdf_path": str(fpdf) if fpdf.is_file() else None,
                            "provider": "local_cache",
                        }
                    )
                    continue
                entries.append(
                    {
                        "period": lbl,
                        "kind": kind,
                        "status": classify_fetch_error(exc),
                        "path": None,
                        "pdf_path": None,
                        "provider": None,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
                continue

            if env is None or not isinstance(env.data, dict):
                if fallback_cached:
                    ftxt = Path(str(fallback_cached))
                    fpdf = ftxt.with_suffix(".pdf")
                    entries.append(
                        {
                            "period": lbl,
                            "kind": kind,
                            "status": "cached",
                            "path": str(ftxt),
                            "pdf_path": str(fpdf) if fpdf.is_file() else None,
                            "provider": "local_cache",
                        }
                    )
                    continue
                entries.append(
                    {
                        "period": lbl,
                        "kind": kind,
                        "status": "failed",
                        "path": None,
                        "pdf_path": None,
                        "provider": env.provider if env else None,
                        "error": "empty filing response",
                    }
                )
                continue

            data = env.data
            if data.get("kind") in ("none", "not_found"):
                if fallback_cached:
                    ftxt = Path(str(fallback_cached))
                    fpdf = ftxt.with_suffix(".pdf")
                    entries.append(
                        {
                            "period": lbl,
                            "kind": kind,
                            "status": "cached",
                            "path": str(ftxt),
                            "pdf_path": str(fpdf) if fpdf.is_file() else None,
                            "provider": "local_cache",
                        }
                    )
                    continue
                entries.append(
                    {
                        "period": lbl,
                        "kind": kind,
                        "status": "not_available",
                        "path": None,
                        "pdf_path": None,
                        "provider": env.provider,
                    }
                )
                continue

            resolved_period = _infer_us_period(lbl, data, env.as_of) if mkt == "us" else lbl
            raw_txt = data.get("txt_path") or data.get("path")
            raw_pdf = data.get("pdf_path")
            status = "cached" if (not refresh and _is_cache_hit_envelope(env)) else "downloaded"
            entry: dict[str, Any] = {
                "period": resolved_period,
                "kind": kind,
                "status": status,
                "path": str(raw_txt) if raw_txt else None,
                "pdf_path": str(raw_pdf) if raw_pdf else None,
                "report_date": data.get("report_date"),
                "provider": env.provider,
            }
            entries.append(entry)
            unconverted = _extract_unconverted_pdf(data)
            if unconverted is not None:
                downloaded_pdfs.append((entry, unconverted))

    for entry, pdf_path in local_pdfs + downloaded_pdfs:
        entry["_pdf_convert_path"] = str(pdf_path)
    return entries


def _prepare_notices(
    *,
    eng: FallbackEngine,
    ir: IrMaterialsStore,
    canon: str,
    mkt: str,
    resolved_name: str,
    ref_date: date,
    notice_limit: int,
    refresh: bool,
    max_workers: int,
) -> tuple[dict[str, Any], list[tuple[dict[str, Any], Path]]]:
    """Fetch recent corporate events into notices_index.json and download CN key notice PDFs."""
    company_dir = ir.company_dir(canon)
    notices_index_path = company_dir / "notices_index.json"
    notices_out: dict[str, Any] = {
        "status": "skipped",
        "index_path": None,
        "count": 0,
        "key_notices": [],
    }
    notice_pdfs: list[tuple[dict[str, Any], Path]] = []

    if (
        not refresh
        and mkt != "cn"
        and notices_index_path.is_file()
        and (time.time() - notices_index_path.stat().st_mtime) < _HOT_CACHE_TTL_SEC
    ):
        try:
            cached = json.loads(notices_index_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict):
                return (
                    {
                        "status": "cached",
                        "index_path": str(notices_index_path),
                        "count": int(cached.get("count") or len(cached.get("notices") or [])),
                        "key_notices": [],
                        "provider": cached.get("provider"),
                        "hot_cache_hit": True,
                    },
                    notice_pdfs,
                )
        except (OSError, json.JSONDecodeError):
            pass

    try:
        ev_env = eng.get(
            "events",
            canon,
            refresh=refresh,
            limit=max(1, int(notice_limit)),
            days=540,
        )
        items = _extract_notice_items(ev_env.data)
        payload = {
            "symbol": canon,
            "market": mkt,
            "company_name": resolved_name,
            "as_of": ev_env.as_of or ref_date.isoformat(),
            "provider": ev_env.provider,
            "count": len(items),
            "notices": items,
        }
        atomic_write_json(notices_index_path, payload)
        notices_out["status"] = "ok"
        notices_out["index_path"] = str(notices_index_path)
        notices_out["count"] = len(items)
        notices_out["provider"] = ev_env.provider
    except Exception as exc:
        notices_out["status"] = "failed"
        notices_out["error"] = f"{type(exc).__name__}: {exc}"

    if mkt != "cn":
        return notices_out, notice_pdfs

    def _fetch_notice_kw(kw: str) -> tuple[str, Optional[Envelope], Optional[Exception]]:
        try:
            env = eng.get(
                "filings",
                canon,
                refresh=refresh,
                use_cache=not refresh,
                force=refresh,
                kind="notice",
                keyword=kw,
                year=ref_date.year,
                name=resolved_name,
            )
            return kw, env, None
        except Exception as exc:
            return kw, None, exc

    kw_tasks = [(kw,) for kw in _CN_KEY_NOTICE_KEYWORDS]
    kw_outcomes = _run_concurrent(kw_tasks, _fetch_notice_kw, max_workers)
    for kw, env, exc in kw_outcomes:
        if exc is not None:
            notices_out["key_notices"].append(
                {
                    "keyword": kw,
                    "status": classify_fetch_error(exc),
                    "path": None,
                    "pdf_path": None,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue

        data = env.data if env is not None else None
        # FallbackEngine falls through to westock notice_list when CNINFO found no matching notice PDF.
        if not isinstance(data, dict) or data.get("kind") in ("none", "not_found", "notice_list"):
            notices_out["key_notices"].append(
                {
                    "keyword": kw,
                    "status": "not_available",
                    "path": None,
                    "pdf_path": None,
                    "provider": env.provider if env else None,
                }
            )
            continue

        raw_txt = data.get("txt_path") or data.get("path")
        raw_pdf = data.get("pdf_path")
        if not raw_txt and not raw_pdf:
            notices_out["key_notices"].append(
                {
                    "keyword": kw,
                    "status": "not_available",
                    "path": None,
                    "pdf_path": None,
                    "provider": env.provider if env else None,
                }
            )
            continue

        kn_entry: dict[str, Any] = {
            "keyword": kw,
            "status": "cached" if (not refresh and _is_cache_hit_envelope(env)) else "downloaded",
            "title": data.get("title"),
            "path": str(raw_txt) if raw_txt else None,
            "pdf_path": str(raw_pdf) if raw_pdf else None,
            "provider": env.provider,
        }
        notices_out["key_notices"].append(kn_entry)
        unconverted = _extract_unconverted_pdf(data)
        if unconverted is not None:
            notice_pdfs.append((kn_entry, unconverted))

    return notices_out, notice_pdfs


def _convert_pending_pdfs(
    ir: IrMaterialsStore,
    entries_with_pdf: list[tuple[dict[str, Any], Path]],
) -> None:
    """Batch-convert PDFs without TXT in parallel and update their entries in-place."""
    if not entries_with_pdf:
        return
    unique_pdfs = list(dict.fromkeys(p for _, p in entries_with_pdf))
    conv = ir.batch_pdf_to_txt(unique_pdfs)
    for entry, pdf_path in entries_with_pdf:
        entry.pop("_pdf_convert_path", None)
        res = conv.get(pdf_path)
        if isinstance(res, Path) and res.is_file():
            entry["path"] = str(res)
        elif isinstance(res, Exception) or res is None:
            entry["pdf_convert_error"] = f"{res}"


def _prepare_transcript(
    *,
    eng: FallbackEngine,
    ir: IrMaterialsStore,
    canon: str,
    resolved_name: str,
    latest_filing: Optional[dict[str, Any]],
    mkt: str,
    ref_date: date,
    refresh: bool,
) -> dict[str, Any]:
    """Download/locate latest earnings call transcript and update transcript index."""
    raw_target = (
        str(latest_filing["period"])
        if latest_filing and latest_filing.get("period")
        else _latest_periodic_spec(mkt, ref_date)[0]
    )
    req_period: Optional[str]
    if mkt == "us" and not re.match(r"^FY\d{4}(?:[QH]\d)?$", raw_target.strip().upper()):
        req_period = None
    else:
        req_period = _normalize_transcript_period(raw_target)
    out: dict[str, Any] = {
        "status": "not_available",
        "target_period": req_period,
        "latest_path": None,
        "provider": None,
        "index": [],
    }
    materials_idx = ir.company_dir(canon) / "materials_index.json"
    if (
        not refresh
        and materials_idx.is_file()
        and (time.time() - materials_idx.stat().st_mtime) < _HOT_CACHE_TTL_SEC
    ):
        try:
            mdoc = json.loads(materials_idx.read_text(encoding="utf-8"))
            tr_cached = mdoc.get("transcripts") if isinstance(mdoc, dict) else None
            if (
                isinstance(tr_cached, dict)
                and tr_cached.get("target_period") == req_period
                and tr_cached.get("status") in ("ok", "cached", "downloaded")
                and tr_cached.get("latest_path")
                and Path(str(tr_cached["latest_path"])).is_file()
            ):
                cached_p = Path(str(tr_cached["latest_path"]))
                try:
                    c_txt = cached_p.read_text(encoding="utf-8", errors="replace")
                    c_ok, c_reason = inspect_transcript_quality(c_txt)
                    if not c_ok and c_reason == "empty_or_too_short" and len(c_txt.strip()) > 0:
                        c_ok = True
                except OSError:
                    c_ok = False
                if c_ok:
                    cached_out = dict(tr_cached)
                    cached_out["hot_cache_hit"] = True
                    return cached_out
        except (OSError, json.JSONDecodeError):
            pass

    try:
        tr_params: dict[str, Any] = {
            "use_cache": not refresh,
            "force": refresh,
            "name": resolved_name,
        }
        if req_period:
            tr_params["period"] = req_period
        env = eng.get("transcript", canon, refresh=refresh, **tr_params)
        data = env.data if isinstance(env.data, dict) else {}
        kind = data.get("kind")
        if kind in ("none", "not_found", None):
            out["status"] = "not_available"
            out["provider"] = env.provider
        else:
            out["status"] = "cached" if (not refresh and _is_cache_hit_envelope(env)) else "downloaded"
            out["latest_path"] = data.get("path")
            out["provider"] = env.provider
    except Exception as exc:
        out["status"] = classify_fetch_error(exc)
        out["error"] = f"{type(exc).__name__}: {exc}"

    if out["status"] == "not_available" and mkt == "hk" and canon in _HK_US_DUAL_LISTED:
        alt_sym = _HK_US_DUAL_LISTED[canon]
        try:
            alt_params: dict[str, Any] = {
                "use_cache": not refresh,
                "force": refresh,
            }
            if req_period:
                alt_params["period"] = req_period
            alt_env = eng.get("transcript", alt_sym, refresh=refresh, **alt_params)
            alt_data = alt_env.data if isinstance(alt_env.data, dict) else {}
            alt_kind = alt_data.get("kind")
            raw_alt_path = alt_data.get("path")
            if alt_kind not in ("none", "not_found", None) and raw_alt_path:
                src_tr = Path(str(raw_alt_path))
                if src_tr.is_file():
                    tr_dir = ir.company_dir(canon) / "transcripts"
                    tr_dir.mkdir(parents=True, exist_ok=True)
                    dst_tr = tr_dir / src_tr.name
                    if not dst_tr.exists() or src_tr.resolve() != dst_tr.resolve():
                        shutil.copy2(str(src_tr), str(dst_tr))
                    out["status"] = "cached" if (not refresh and _is_cache_hit_envelope(alt_env)) else "downloaded"
                    out["latest_path"] = str(dst_tr)
                    out["provider"] = f"{alt_env.provider}:{alt_sym}"
                    out["dual_listed_fallback"] = alt_sym
                    out.pop("error", None)
        except Exception:
            pass

    tr_dir_cur = ir.company_dir(canon) / "transcripts"
    promoted = promote_raw_transcripts(tr_dir_cur, symbol=canon, target_period=req_period)
    if promoted:
        out["promoted_from_raw"] = promoted
    normed = normalize_company_transcripts(tr_dir_cur)
    if normed:
        out["normalized_headers"] = normed
    out["index"] = index_transcripts(ir, canon)
    if not out["latest_path"] and out["index"]:
        valid_idx = [it for it in out["index"] if it.get("valid", True)]
        if valid_idx:
            out["latest_path"] = valid_idx[0].get("path") or valid_idx[0].get("file")
    return out


def _resolve_bundle_years(target: str, years: Optional[int]) -> int:
    if years is not None:
        val = int(years)
        if val < 1:
            raise CallerError(f"years must be >= 1, got {years}")
        return val
    key = (target or "all").strip().lower()
    if key in ("teardown", "earnings-teardown"):
        return 3
    return 10


def _write_bundle_files(
    out_path: Path,
    bundle: dict[str, Any],
    manifest: dict[str, Any],
    *,
    manifest_path: Optional[Path] = None,
) -> dict[str, str]:
    """Save bundle.json and companion manifest.json atomically to explicit output paths."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    load_bundle_io().save_bundle(bundle, out_path)
    mpath = (
        manifest_path
        if manifest_path is not None
        else out_path.with_name(f"{out_path.stem}_manifest.json")
    )
    atomic_write_json(mpath, manifest)
    return {"bundle": str(out_path), "manifest": str(mpath)}


def _compact_validation(summary: dict[str, Any]) -> dict[str, Any]:
    return {
        "passed": bool(summary.get("passed")),
        "error_count": int(summary.get("error_count", 0)),
        "warning_count": int(summary.get("warning_count", 0)),
        "gap_count": int(summary.get("gap_count", 0)),
        "errors": list(summary.get("errors") or []),
    }


def _prepare_bundle(
    *,
    canon: str,
    resolved_name: str,
    target: str,
    period: Optional[str],
    bundle_years: int,
    eff_phase1_years: int,
    scope: str,
    currency: Optional[str],
    quote_currency: Optional[str],
    fiscal_year_end: Optional[str],
    fiscal_calendar: Optional[str],
    save_db: bool,
    reuse: bool,
    refresh: bool,
    out_path: Optional[Path],
    manifest_path: Optional[Path],
    eng: FallbackEngine,
    ir: IrMaterialsStore,
    db: InvestDbStore,
    cfg: PipelineConfig,
) -> dict[str, Any]:
    """Reuse today's valid bundle or build a fresh contract-validated bundle + manifest."""
    rebuild_reason: Optional[str] = "refresh" if refresh else ("no_reuse" if not reuse else None)

    if reuse and not refresh:
        reused_bundle, reused_manifest, reused_summary, src_bpath, src_mpath, reason = (
            check_reusable_bundle(
                canon,
                target=target,
                period=period,
                out_path=out_path,
                db_store=db,
            )
        )
        if reused_bundle is not None and reused_manifest is not None and reused_summary is not None:
            saved_paths = reused_manifest.get("saved_paths")
            if save_db and (
                src_bpath is None or db.root.resolve() not in src_bpath.resolve().parents
            ):
                period_key = str((reused_bundle.get("meta") or {}).get("data_through") or "latest")
                existing_db = db.find_latest_bundle(canon, period=period_key)
                if (
                    existing_db is not None
                    and src_bpath is not None
                    and existing_db[0].stat().st_mtime_ns >= src_bpath.stat().st_mtime_ns
                ):
                    saved_paths = {"bundle": str(existing_db[0])}
                    if existing_db[1] is not None:
                        saved_paths["manifest"] = str(existing_db[1])
                else:
                    saved_b = db.save_bundle(canon, period_key, reused_bundle)
                    saved_m = db.save_manifest(canon, period_key, reused_manifest)
                    saved_paths = {"bundle": str(saved_b), "manifest": str(saved_m)}
                    reused_manifest["saved_paths"] = saved_paths
            elif saved_paths is None and src_bpath is not None and db.root.resolve() in src_bpath.resolve().parents:
                saved_paths = {"bundle": str(src_bpath)}
                if src_mpath is not None:
                    saved_paths["manifest"] = str(src_mpath)

            written: Optional[dict[str, str]] = None
            if out_path is not None:
                if src_bpath is None or out_path.resolve() != src_bpath.resolve():
                    written = _write_bundle_files(
                        out_path, reused_bundle, reused_manifest, manifest_path=manifest_path
                    )
                else:
                    m_target = src_mpath or out_path.with_name(f"{out_path.stem}_manifest.json")
                    written = {"bundle": str(src_bpath), "manifest": str(m_target)}

            meta = reused_bundle.get("meta") if isinstance(reused_bundle.get("meta"), dict) else {}
            bundle_path = (
                written["bundle"]
                if written
                else (saved_paths["bundle"] if saved_paths else (str(src_bpath) if src_bpath else None))
            )
            manifest_out_path = (
                written["manifest"]
                if written
                else (saved_paths.get("manifest") if saved_paths else (str(src_mpath) if src_mpath else None))
            )
            get_logger("data-pipeline.prepare", symbol=canon, period=str(meta.get("data_through") or "")).emit(
                "bundle.reuse",
                status="ok",
                reason_code="CACHE_REUSE",
                detail={
                    "reused_from": str(src_bpath) if src_bpath else None,
                    "target": target,
                    "data_through": meta.get("data_through"),
                },
            )
            return {
                "status": "reused",
                "passed": True,
                "reused": True,
                "reused_from": str(src_bpath) if src_bpath else None,
                "rebuild_reason": None,
                "target": target,
                "data_through": meta.get("data_through"),
                "currency": meta.get("currency"),
                "bundle_path": bundle_path,
                "manifest_path": manifest_out_path,
                "saved_paths": saved_paths,
                "out": written,
                "validation": _compact_validation(reused_summary),
            }
        rebuild_reason = reason

    need_backfill_filings = (scope != "latest") and (bundle_years > eff_phase1_years)
    try:
        bundle, manifest, validation = build_bundle(
            canon,
            target=target,
            period=period,
            years=bundle_years,
            currency=currency,
            quote_currency=quote_currency,
            company_name=resolved_name,
            fiscal_year_end=fiscal_year_end,
            fiscal_calendar=fiscal_calendar,
            engine=eng,
            config=cfg,
            ir_store=ir,
            db_store=db,
            fallback_filings=True,
            auto_fetch_filings=need_backfill_filings,
            auto_fetch_transcript=False,
            save_db=save_db,
        )
    except Exception as exc:
        return {
            "status": "failed",
            "passed": False,
            "reused": False,
            "rebuild_reason": rebuild_reason,
            "target": target,
            "error": f"{type(exc).__name__}: {exc}",
        }

    written = (
        _write_bundle_files(out_path, bundle, manifest, manifest_path=manifest_path)
        if out_path is not None
        else None
    )
    passed = bool(validation.get("passed"))
    saved_paths = manifest.get("saved_paths")
    meta = bundle.get("meta") if isinstance(bundle.get("meta"), dict) else {}
    get_logger("data-pipeline.prepare", symbol=canon, period=str(meta.get("data_through") or "")).emit(
        "bundle.rebuild",
        level="INFO" if passed else "ERROR",
        status="ok" if passed else "fail",
        reason_code="" if passed else "VALIDATION_FAILED",
        detail={
            "rebuild_reason": rebuild_reason,
            "target": target,
            "data_through": meta.get("data_through"),
        },
    )
    return {
        "status": "ok" if passed else "validation_failed",
        "passed": passed,
        "reused": False,
        "rebuild_reason": rebuild_reason,
        "target": target,
        "data_through": meta.get("data_through"),
        "currency": meta.get("currency"),
        "bundle_path": (
            written["bundle"] if written else (saved_paths.get("bundle") if saved_paths else None)
        ),
        "manifest_path": (
            written["manifest"] if written else (saved_paths.get("manifest") if saved_paths else None)
        ),
        "saved_paths": saved_paths,
        "out": written,
        "validation": _compact_validation(validation),
    }


def prepare_materials(
    symbol: str,
    *,
    company_name: Optional[str] = None,
    years: Optional[int] = None,
    scope: str = "recent",
    include_transcript: bool = True,
    include_notices: bool = True,
    notice_limit: int = 150,
    refresh: bool = False,
    max_workers: int = 4,
    with_bundle: bool = True,
    target: str = "all",
    period: Optional[str] = None,
    save_db: bool = True,
    reuse: bool = True,
    out_path: Optional[Path] = None,
    manifest_path: Optional[Path] = None,
    currency: Optional[str] = None,
    quote_currency: Optional[str] = None,
    fiscal_year_end: Optional[str] = None,
    fiscal_calendar: Optional[str] = None,
    engine: Optional[FallbackEngine] = None,
    ir_store: Optional[IrMaterialsStore] = None,
    db_store: Optional[InvestDbStore] = None,
    config: Optional[PipelineConfig] = None,
    as_of: Optional[str] = None,
) -> dict[str, Any]:
    """One-stop preparation: IR filings/transcripts/notices + contract bundle.json -> invest-db.

    When ``with_bundle=False`` (``--materials-only``), only writes ``ir-materials`` with zero
    ``invest-db`` writes.
    """
    eff_scope = (scope or "recent").strip().lower()
    if eff_scope not in VALID_SCOPES:
        raise CallerError(f"Invalid scope {scope!r}; expected one of {', '.join(VALID_SCOPES)}")
    if int(notice_limit) < 1:
        raise CallerError(f"notice_limit must be >= 1, got {notice_limit}")

    eff_target = (target or "all").strip().lower()
    if with_bundle and eff_target not in TARGET_SKILLS_MAP:
        raise CallerError(
            f"Invalid target {target!r}; expected one of: teardown, risk-scan, 3r, all"
        )

    eff_phase1_years = _resolve_scope_years(eff_scope, years)
    bundle_years = _resolve_bundle_years(eff_target, years) if with_bundle else eff_phase1_years

    canon = canonical_symbol(symbol)
    mkt = market_code(canon).lower()
    if mkt not in ("cn", "hk", "us"):
        raise CallerError(f"prepare_materials supports stock symbols only, got {symbol!r} ({mkt})")

    logger = get_logger("data-pipeline.prepare", symbol=canon, period=str(period or ""))
    with logger.span(
        "prepare",
        detail={"scope": eff_scope, "target": eff_target, "with_bundle": with_bundle},
    ) as span_ctx:
        return _prepare_materials_impl(
            canon=canon,
            mkt=mkt,
            eff_scope=eff_scope,
            eff_target=eff_target,
            eff_phase1_years=eff_phase1_years,
            bundle_years=bundle_years,
            company_name=company_name,
            years=years,
            include_transcript=include_transcript,
            include_notices=include_notices,
            notice_limit=notice_limit,
            refresh=refresh,
            max_workers=max_workers,
            with_bundle=with_bundle,
            period=period,
            save_db=save_db,
            reuse=reuse,
            out_path=out_path,
            manifest_path=manifest_path,
            currency=currency,
            quote_currency=quote_currency,
            fiscal_year_end=fiscal_year_end,
            fiscal_calendar=fiscal_calendar,
            engine=engine,
            ir_store=ir_store,
            db_store=db_store,
            config=config,
            as_of=as_of,
            logger=logger,
            span_ctx=span_ctx,
        )


def _prepare_materials_impl(
    *,
    canon: str,
    mkt: str,
    eff_scope: str,
    eff_target: str,
    eff_phase1_years: int,
    bundle_years: int,
    company_name: Optional[str],
    years: Optional[int],
    include_transcript: bool,
    include_notices: bool,
    notice_limit: int,
    refresh: bool,
    max_workers: int,
    with_bundle: bool,
    period: Optional[str],
    save_db: bool,
    reuse: bool,
    out_path: Optional[Path],
    manifest_path: Optional[Path],
    currency: Optional[str],
    quote_currency: Optional[str],
    fiscal_year_end: Optional[str],
    fiscal_calendar: Optional[str],
    engine: Optional[FallbackEngine],
    ir_store: Optional[IrMaterialsStore],
    db_store: Optional[InvestDbStore],
    config: Optional[PipelineConfig],
    as_of: Optional[str],
    logger: Any,
    span_ctx: dict[str, Any],
) -> dict[str, Any]:
    cfg = config or load_config()
    ir = ir_store or IrMaterialsStore(cfg.ir_root)
    if with_bundle:
        db: Optional[InvestDbStore] = db_store or InvestDbStore(cfg.db_root)
        eng = engine or build_engine(
            cfg,
            use_cache=not refresh,
            use_archive=save_db,
            ir_store=ir,
            db_store=db if save_db else None,
        )
    else:
        db = None
        # Materials-only mode strictly targets ir-materials and never touches invest-db.
        eng = engine or build_engine(cfg, use_cache=not refresh, use_archive=False, ir_store=ir)

    eff_out_path = Path(out_path).expanduser() if out_path else None
    eff_manifest_path = Path(manifest_path).expanduser() if manifest_path else None
    ref_date = date.fromisoformat(as_of[:10]) if as_of else date.today()
    resolved_name = _resolve_company_name(eng, canon, company_name, refresh=refresh)

    filing_entries = _prepare_filings(
        eng=eng,
        ir=ir,
        canon=canon,
        mkt=mkt,
        resolved_name=resolved_name,
        ref_date=ref_date,
        scope=eff_scope,
        years=years,
        refresh=refresh,
        max_workers=max_workers,
        target=eff_target,
    )

    notices_out: dict[str, Any] = {
        "status": "skipped",
        "index_path": None,
        "count": 0,
        "key_notices": [],
    }
    notice_pdf_pairs: list[tuple[dict[str, Any], Path]] = []
    if include_notices:
        notices_out, notice_pdf_pairs = _prepare_notices(
            eng=eng,
            ir=ir,
            canon=canon,
            mkt=mkt,
            resolved_name=resolved_name,
            ref_date=ref_date,
            notice_limit=notice_limit,
            refresh=refresh,
            max_workers=max_workers,
        )
        if logger.enabled:
            n_failed = notices_out.get("status") == "failed"
            logger.emit(
                "prepare.notices",
                level="WARN" if n_failed else "INFO",
                status="fail" if n_failed else "ok",
                reason_code="PROVIDER_ERROR" if n_failed else "",
                metrics={"count": int(notices_out.get("count") or 0)},
            )

    filing_pdf_pairs: list[tuple[dict[str, Any], Path]] = []
    for entry in filing_entries:
        raw_conv = entry.pop("_pdf_convert_path", None)
        if raw_conv:
            filing_pdf_pairs.append((entry, Path(raw_conv)))
    _convert_pending_pdfs(ir, filing_pdf_pairs + notice_pdf_pairs)

    deduped_filings = _dedupe_filings(filing_entries)
    latest_filing = _pick_latest_filing(deduped_filings)

    if include_transcript:
        transcript_out = _prepare_transcript(
            eng=eng,
            ir=ir,
            canon=canon,
            resolved_name=resolved_name,
            latest_filing=latest_filing,
            mkt=mkt,
            ref_date=ref_date,
            refresh=refresh,
        )
        if logger.enabled:
            t_status = str(transcript_out.get("status") or "")
            t_hot = bool(transcript_out.get("hot_cache_hit"))
            t_ok = t_status in ("ok", "cached", "downloaded")
            t_reason = ""
            if t_hot:
                t_reason = "CACHE_HIT"
            elif not t_ok:
                t_reason = classify_error_reason(transcript_out.get("error") or t_status)
            invalid_tx = [
                {"file": it.get("file") or it.get("path"), "reason": it.get("invalid_reason") or it.get("quality_reason")}
                for it in (transcript_out.get("index") or [])
                if isinstance(it, dict) and not it.get("valid", True)
            ]
            t_detail: dict[str, Any] = {
                "status": t_status,
                "target_period": transcript_out.get("target_period"),
                "provider": transcript_out.get("provider"),
            }
            if invalid_tx:
                t_detail["invalid_transcripts"] = invalid_tx[:5]
                t_detail["invalid_count"] = len(invalid_tx)
            logger.emit(
                "prepare.transcript",
                level="INFO" if (t_ok and not invalid_tx) else "WARN",
                status="ok" if t_ok else "degraded",
                reason_code=t_reason,
                detail=t_detail,
            )
    else:
        tr_idx = index_transcripts(ir, canon)
        transcript_out = {
            "status": "skipped",
            "target_period": latest_filing["period"] if latest_filing else None,
            "latest_path": tr_idx[0].get("path") if tr_idx else None,
            "provider": None,
            "index": tr_idx,
        }

    counts = {
        "cached": sum(1 for f in deduped_filings if f.get("status") == "cached"),
        "downloaded": sum(1 for f in deduped_filings if f.get("status") == "downloaded"),
        "not_available": sum(1 for f in deduped_filings if f.get("status") == "not_available"),
        "failed": sum(1 for f in deduped_filings if f.get("status") == "failed"),
    }
    if logger.enabled:
        pdf_errs = [f.get("pdf_convert_error") for f in deduped_filings if f.get("pdf_convert_error")]
        f_degraded = counts["failed"] > 0 or bool(pdf_errs)
        logger.emit(
            "prepare.filings",
            level="WARN" if f_degraded else "INFO",
            status="degraded" if f_degraded else "ok",
            reason_code="PROVIDER_ERROR" if f_degraded else "",
            metrics=counts,
            detail={
                "latest_period": (latest_filing or {}).get("period"),
                "pdf_errors": pdf_errs[:5],
            },
        )

    if with_bundle:
        assert db is not None
        bundle_out = _prepare_bundle(
            canon=canon,
            resolved_name=resolved_name,
            target=eff_target,
            period=period,
            bundle_years=bundle_years,
            eff_phase1_years=eff_phase1_years,
            scope=eff_scope,
            currency=currency,
            quote_currency=quote_currency,
            fiscal_year_end=fiscal_year_end,
            fiscal_calendar=fiscal_calendar,
            save_db=save_db,
            reuse=reuse,
            refresh=refresh,
            out_path=eff_out_path,
            manifest_path=eff_manifest_path,
            eng=eng,
            ir=ir,
            db=db,
            cfg=cfg,
        )
    else:
        bundle_out = {"status": "skipped", "passed": None, "reused": False}

    usable_count = counts["cached"] + counts["downloaded"]
    materials_ok = usable_count > 0
    has_soft_err = counts["failed"] > 0 or (include_notices and notices_out.get("status") == "failed")
    if with_bundle:
        bundle_ok = bundle_out.get("status") in ("ok", "reused") and bool(bundle_out.get("passed"))
        ok = materials_ok and bundle_ok
        if ok and not has_soft_err:
            overall_status = "ok"
        elif materials_ok or bundle_ok:
            overall_status = "partial"
        else:
            overall_status = "error"
    else:
        ok = materials_ok
        if not ok:
            overall_status = "error"
        elif has_soft_err:
            overall_status = "partial"
        else:
            overall_status = "ok"

    company_dir = ir.company_dir(canon)
    index_path = company_dir / "materials_index.json"
    span_ctx["status"] = "ok" if overall_status == "ok" else ("degraded" if overall_status == "partial" else "fail")
    span_ctx["level"] = "INFO" if overall_status == "ok" else ("WARN" if overall_status == "partial" else "ERROR")
    span_ctx["metrics"] = {
        "overall_status": overall_status,
        "filings_cached": counts["cached"],
        "filings_downloaded": counts["downloaded"],
        "filings_failed": counts["failed"],
        "bundle_status": bundle_out.get("status"),
    }
    result: dict[str, Any] = {
        "status": overall_status,
        "ok": ok,
        "symbol": canon,
        "market": mkt,
        "company_name": resolved_name,
        "scope": eff_scope,
        "as_of": ref_date.isoformat(),
        "ir_dir": str(company_dir),
        "index_path": str(index_path),
        "latest_filing": latest_filing,
        "filings": deduped_filings,
        "counts": counts,
        "transcripts": transcript_out,
        "notices": notices_out,
        "bundle": bundle_out,
    }
    atomic_write_json(index_path, result)
    return result


def prepare_materials_many(
    symbols: Sequence[str],
    *,
    workers: int = 3,
    out_dir: Optional[Path] = None,
    with_bundle: bool = True,
    save_db: bool = True,
    engine: Optional[FallbackEngine] = None,
    ir_store: Optional[IrMaterialsStore] = None,
    db_store: Optional[InvestDbStore] = None,
    config: Optional[PipelineConfig] = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Prepare IR materials (and optionally bundles) for multiple symbols concurrently."""
    unique_canons: list[str] = list(dict.fromkeys(canonical_symbol(s) for s in symbols))
    if not unique_canons:
        raise CallerError("At least one symbol is required")

    cfg = config or load_config()
    ir = ir_store or IrMaterialsStore(cfg.ir_root)
    eff_out_dir = Path(out_dir).expanduser() if out_dir else None
    refresh = bool(kwargs.get("refresh", False))
    if with_bundle:
        db: Optional[InvestDbStore] = db_store or InvestDbStore(cfg.db_root)
        eng = engine or build_engine(
            cfg,
            use_cache=not refresh,
            use_archive=save_db,
            ir_store=ir,
            db_store=db if save_db else None,
        )
    else:
        db = None
        eng = engine or build_engine(cfg, use_cache=not refresh, use_archive=False, ir_store=ir)

    def _one(canon: str) -> tuple[str, dict[str, Any]]:
        try:
            sym_kwargs = dict(kwargs)
            if eff_out_dir is not None and with_bundle:
                sym_kwargs.setdefault("out_path", eff_out_dir / f"{canon}_bundle.json")
                sym_kwargs.setdefault("manifest_path", eff_out_dir / f"{canon}_manifest.json")
            res = prepare_materials(
                canon,
                with_bundle=with_bundle,
                save_db=save_db,
                engine=eng,
                ir_store=ir,
                db_store=db,
                config=cfg,
                **sym_kwargs,
            )
            return canon, res
        except Exception as exc:
            return canon, {
                "status": "error",
                "ok": False,
                "symbol": canon,
                "error": f"{type(exc).__name__}: {exc}",
            }

    pairs = _run_concurrent([(c,) for c in unique_canons], _one, max(1, int(workers)))
    results = dict(pairs)
    succeeded = sum(1 for r in results.values() if r.get("ok"))
    failed = len(results) - succeeded
    all_ok = failed == 0
    return {
        "status": "ok" if all_ok else ("partial" if succeeded > 0 else "error"),
        "ok": all_ok,
        "summary": {
            "total": len(results),
            "succeeded": succeeded,
            "failed": failed,
        },
        "results": results,
    }
