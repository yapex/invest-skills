#!/usr/bin/env python3
"""Build strictly isolated, point-in-time historical capsules for US / CN / HK stocks.

Zero writes to production `invest-db`, `ir-materials`, or `yapex_ob`.

Usage:
    uv run --project skills/data-pipeline python skills/data-pipeline/scripts/build_time_capsule.py \
      usAAPL --as-of 2016-11-01 --out-dir /path/to/capsule [--years 10] [--ir-root /path/to/ir-materials] [--json]
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from builders._shared import (  # noqa: E402
    SKILLS_ROOT,
    load_bundle_io,
    load_standard_fields,
    load_validate_bundle,
)
from builders.bundle_builder import (  # noqa: E402
    _apply_l1_filings_first,
    _derive_identity_fields,
    _derive_operating_profit,
    _extract_xbrl_supplemental,
    _fetch_financials_envelopes,
    _fill_share_count_proxy,
    _inject_quote_scalars,
    _inject_share_capital_scalar,
    _map_and_merge_financials,
    _register_real_gaps,
    _requirements_path,
    validate_bundle_for_target,
)
from builders.field_mapper import infer_fiscal_year_end, map_financials_envelope  # noqa: E402
from builders.filings_fallback import _filing_kind, build_fallback_patch  # noqa: E402
from builders.market_series import build_close_series, build_pe_ttm_series  # noqa: E402
from core.config import load_config  # noqa: E402
from core.http_client import http_get  # noqa: E402
from core.io_utils import atomic_write_text  # noqa: E402
from core.protocol import Envelope  # noqa: E402
from core.symbols import bare_code, canonical_symbol, default_currency, market_code  # noqa: E402
from providers.registry import build_engine  # noqa: E402
from providers.sec_xbrl import (  # noqa: E402
    BALANCE_SPECS,
    CASHFLOW_SPECS,
    INCOME_SPECS,
    SEC_COMPANYFACTS_URL,
    SecXbrlProvider,
    _extract_table,
    filter_companyfacts_as_of,
)
from providers.sina_us_kline import SinaUsKline  # noqa: E402
from storage.ir_materials import IrMaterialsStore, _extract_pdf_to_txt  # noqa: E402

_YEAR_RE = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_ISO_DATE_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})")
_NOISY_IR_KEYWORDS = ("annotated", "标注版", "重跑", "stale_shell", "spoiler_audit")
_NOISY_IR_PREFIXES = ("poc_", "check_", "_")
_TRANSCRIPT_PERIOD_RE = re.compile(r"(20\d{2})\s*[-_]?\s*(Q[1-4]|H[12]|FY)", re.IGNORECASE)
_TRANSCRIPT_Q_FIRST_RE = re.compile(r"\b(Q[1-4]|H[12])\s*[-_]\s*(20\d{2})\b", re.IGNORECASE)
_ALLOWED_IR_EXTS = frozenset({".txt", ".md", ".pdf"})
_INTENDED_SKILLS = ["3r-framework", "risk-scan"]

# Known historical splits (ONLY splits strictly <= as_of are ever applied; never future splits!).
_KNOWN_HISTORICAL_SPLITS: dict[str, list[tuple[str, float]]] = {
    "usAAPL": [("2014-06-09", 7.0)],
    "hk00700": [("2014-05-15", 5.0)],
    "hk09988": [("2019-07-30", 8.0)],
}

# Dual-listed HK stocks with authoritative CNY-denominated SEC 20-F XBRL filings.
_HK_DUAL_LISTED_US_XBRL: dict[str, str] = {
    "hk09988": "usBABA",
}


def _fill_dual_listed_hk_missing_capex(
    fields: dict[str, dict[str, Any]],
    *,
    iso_ir_dir: Path,
    report_ccy: str,
    fiscal_year_end: str,
) -> list[str]:
    """Gap-fill missing FY capital_expenditure from isolated dual-listed HK annual report TXT (never overwrites)."""
    if not iso_ir_dir.is_dir():
        return []
    rev_vals = (fields.get("total_revenue") or {}).get("values") or {}
    fy_periods = sorted(p for p in rev_vals if re.match(r"^FY20\d{2}$", p))
    cap_entry = fields.setdefault(
        "capital_expenditure",
        {"unit": f"{report_ccy}_mn", "cumulative": True, "values": {}},
    )
    cap_vals = cap_entry.setdefault("values", {})
    missing = [p for p in fy_periods if (cap_vals.get(p) or {}).get("value") is None]
    if not missing:
        return []

    num_re = re.compile(r"^\(?[\d,]+\)?$")

    def _parse_num_tok(s: str) -> Optional[float]:
        st = s.strip()
        if not num_re.match(st):
            return None
        neg = st.startswith("(") and st.endswith(")")
        try:
            v = float(st.strip("()").replace(",", ""))
        except ValueError:
            return None
        return -v if neg else v

    filled: list[str] = []
    for pkey in missing:
        yr = pkey[2:]
        txts = sorted(iso_ir_dir.glob(f"*{yr}_an.txt"))
        if not txts:
            continue
        txt_path = txts[-1]
        lines = txt_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        inv_idx: Optional[int] = None
        for idx, ln in enumerate(lines):
            if "投資活動產生的現金流量" in ln or "投資活動現金流量" in ln:
                blk = "\n".join(lines[idx : min(len(lines), idx + 80)])
                if "土地使用權、物業及設備" in blk:
                    inv_idx = idx
                    break
        if inv_idx is None:
            continue

        unit_ctx = "\n".join(lines[max(0, inv_idx - 25) : inv_idx + 5])
        unit_scale = 1.0 if "百萬" in unit_ctx else (1e-3 if "千元" in unit_ctx else 1.0)

        def _row_cny_val(start_idx: int, label_kw: str) -> tuple[Optional[float], Optional[int], str]:
            for j in range(start_idx, min(len(lines), start_idx + 80)):
                s = lines[j].strip()
                if "投資活動所用" in s or "融資活動" in s:
                    break
                if label_kw in s:
                    nums: list[float] = []
                    for k in range(j + 1, min(len(lines), j + 8)):
                        ks = lines[k].strip()
                        if not ks:
                            continue
                        nv = _parse_num_tok(ks)
                        if nv is not None:
                            nums.append(abs(nv))
                        elif nums:
                            break
                    if len(nums) >= 4:
                        return nums[-2], j + 1, s
                    if nums:
                        return nums[0], j + 1, s
            return None, None, ""

        ppe_v, ppe_ln, ppe_lbl = _row_cny_val(inv_idx, "土地使用權、物業及設備")
        if ppe_v is None:
            continue
        int_v, int_ln, int_lbl = _row_cny_val(inv_idx, "其他無形資產")
        total_mn = round((ppe_v + (int_v or 0.0)) * unit_scale, 4)
        pe_str = (rev_vals.get(pkey) or {}).get("period_end") or f"{yr}-{fiscal_year_end}"
        cap_vals[pkey] = {
            "value": total_mn,
            "period_end": pe_str,
            "source": {
                "tier": "L1",
                "file": f"{iso_ir_dir.name}/{txt_path.name}",
                "line": ppe_ln,
                "quote": f"{ppe_lbl}({ppe_v:g})" + (f" + {int_lbl}({int_v:g})" if int_v else ""),
            },
        }
        filled.append(f"{pkey}={total_mn}")
    return filled


def _ir_dir_name(canon_sym: str) -> str:
    mkt = market_code(canon_sym)
    code = bare_code(canon_sym)
    if mkt == "us":
        return f"us{code.upper()}"
    if mkt == "hk":
        return f"hk{code.zfill(5)}"
    if canon_sym.startswith(("sh", "sz", "bj")):
        return canon_sym
    return canon_sym


def _conservative_disclosure_date(period_end: str, market: str, report_type: str = "") -> str:
    """Fallback statutory disclosure deadline when an L2 row omits exact `disclosed_at` / `filed`."""
    yr = int(period_end[:4])
    mmdd = period_end[5:10]
    rt = str(report_type or "")
    is_annual = mmdd == "12-31" or "年报" in rt or "年報" in rt or "年度" in rt or rt.strip().upper() == "FY"
    if is_annual:
        if market == "hk" and mmdd != "12-31":
            if mmdd == "03-31":
                return f"{yr}-07-31"
            try:
                pe_dt = date.fromisoformat(period_end)
                return (pe_dt + timedelta(days=122)).isoformat()
            except ValueError:
                pass
        return f"{yr + 1}-03-31" if market == "hk" else f"{yr + 1}-04-30"
    if mmdd == "03-31" or "一季" in rt:
        return f"{yr}-04-30"
    if mmdd == "06-30" or "中报" in rt or "中期" in rt or "半年" in rt:
        return f"{yr}-08-31"
    if mmdd == "09-30" or "三季" in rt:
        return f"{yr}-10-31"
    return f"{yr + 1}-04-30"


def _period_key_from_end(period_end: str, report_type: str = "") -> Optional[str]:
    yr = int(period_end[:4])
    mmdd = period_end[5:10]
    rt = str(report_type or "")
    if "年报" in rt or "年報" in rt or "年度" in rt or rt.strip().upper() == "FY":
        return f"FY{yr}"
    if "中报" in rt or "中期" in rt or "半年" in rt:
        return f"FY{yr}H1"
    if "第一季" in rt or "一季" in rt:
        return f"FY{yr}Q1"
    if "第三季" in rt or "三季" in rt:
        return f"FY{yr}Q3"
    if mmdd == "12-31":
        return f"FY{yr}"
    if mmdd == "03-31":
        return f"FY{yr}Q1"
    if mmdd == "06-30":
        return f"FY{yr}H1"
    if mmdd == "09-30":
        return f"FY{yr}Q3"
    return None


def prune_cn_hk_financials_as_of(
    fin_env: Envelope,
    *,
    market: str,
    as_of: str,
    allow_fiscal_years: Optional[set[int]] = None,
    shared_disclosures: Optional[dict[str, str]] = None,
) -> tuple[Envelope, dict[str, str]]:
    """Prune CN/HK financials rows strictly to disclosed_at <= as_of (and period_end <= as_of)."""
    cutoff = str(as_of).strip()[:10]
    allowed_yrs = allow_fiscal_years or set()
    shared = shared_disclosures or {}
    pruned_data: dict[str, list[dict[str, Any]]] = {}
    disclosures: dict[str, str] = {}
    for tbl in ("income", "balance", "cashflow"):
        kept: list[dict[str, Any]] = []
        for row in (fin_env.data or {}).get(tbl) or []:
            if not isinstance(row, dict):
                continue
            pend = str(row.get("_date") or row.get("date") or "")[:10]
            if not pend or pend > cutoff:
                continue
            yr = int(pend[:4])
            rt = str(row.get("ReportType") or "")
            pkey = _period_key_from_end(pend, rt)
            raw_disc = ""
            for dk in ("disclosed_at", "filed", "InfoPublDate"):
                cand = str(row.get(dk) or "").strip()[:10]
                if re.match(r"^\d{4}-\d{2}-\d{2}$", cand) and cand >= pend:
                    raw_disc = cand
                    break
            if not raw_disc and pkey and pkey in shared:
                raw_disc = shared[pkey]
            eff_disc = raw_disc if raw_disc else _conservative_disclosure_date(
                pend, market, str(row.get("ReportType") or "")
            )
            if eff_disc > cutoff and yr not in allowed_yrs:
                continue
            nrow = dict(row)
            nrow["disclosed_at"] = min(eff_disc, cutoff) if yr in allowed_yrs else eff_disc
            kept.append(nrow)
            if pkey:
                prev_d = disclosures.get(pkey)
                if not prev_d or nrow["disclosed_at"] < prev_d:
                    disclosures[pkey] = nrow["disclosed_at"]
        if kept:
            pruned_data[tbl] = kept
    return (
        Envelope(
            domain="financials",
            symbol=fin_env.symbol,
            provider=fin_env.provider,
            data=pruned_data,
            as_of=cutoff,
            ccy=fin_env.ccy,
            notes=list(fin_env.notes or []) + [f"Time-capsule pruned <= {cutoff}"],
        ),
        disclosures,
    )


def fetch_historical_fx_rate(
    quote_ccy: str,
    report_ccy: str,
    as_of: str,
) -> tuple[Optional[float], Optional[str]]:
    """Fetch point-in-time historical FX converting 1 unit of quote_ccy into report_ccy (<= as_of)."""
    q = (quote_ccy or "").strip().upper()
    r = (report_ccy or "").strip().upper()
    clean_as_of = str(as_of).strip()[:10]
    if not q or not r or q == r:
        return 1.0, clean_as_of

    cfg = load_config()
    # Primary: Frankfurter (ECB historical FX, free, exact date <= as_of)
    try:
        url = f"https://api.frankfurter.app/{clean_as_of}?from={q}&to={r}"
        raw = http_get(url, timeout=10.0, use_proxy=bool(cfg.proxy), proxy=cfg.proxy)
        payload = json.loads(raw)
        fx_date = str(payload.get("date") or "")[:10]
        rate = (payload.get("rates") or {}).get(r)
        if (
            fx_date
            and fx_date <= clean_as_of
            and isinstance(rate, (int, float))
            and not isinstance(rate, bool)
            and float(rate) > 0
        ):
            return round(float(rate), 6), fx_date
    except Exception:
        pass

    # Fallback: Yahoo Finance chart API (14-day window ending at as_of)
    try:
        end_dt = date.fromisoformat(clean_as_of)
        start_dt = end_dt - timedelta(days=14)
        p1 = int(datetime(start_dt.year, start_dt.month, start_dt.day, tzinfo=timezone.utc).timestamp())
        p2 = int(datetime(end_dt.year, end_dt.month, end_dt.day, 23, 59, 59, tzinfo=timezone.utc).timestamp())
        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{q}{r}=X"
            f"?period1={p1}&period2={p2}&interval=1d"
        )
        raw = http_get(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10.0,
            use_proxy=bool(cfg.proxy),
            proxy=cfg.proxy,
        )
        payload = json.loads(raw)
        result = ((payload.get("chart") or {}).get("result") or [None])[0] or {}
        stamps = result.get("timestamp") or []
        closes = (((result.get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []
        best: Optional[tuple[float, str]] = None
        for ts, cl in zip(stamps, closes):
            if not isinstance(ts, (int, float)) or not isinstance(cl, (int, float)) or float(cl) <= 0:
                continue
            dt_str = datetime.fromtimestamp(float(ts), tz=timezone.utc).date().isoformat()
            if dt_str <= clean_as_of and (best is None or dt_str >= best[1]):
                best = (round(float(cl), 6), dt_str)
        if best is not None:
            return best
    except Exception:
        pass

    return None, None


def prune_kline_as_of(kline_env: Envelope, as_of: str) -> Envelope:
    """Keep only bars with date <= as_of, ordered ascending."""
    cutoff = str(as_of).strip()[:10]
    bars = [
        dict(b)
        for b in ((kline_env.data or {}).get("bars") or [])
        if isinstance(b, dict) and str(b.get("date") or "")[:10] <= cutoff
    ]
    bars.sort(key=lambda b: str(b.get("date") or ""))
    return Envelope(
        domain="kline",
        symbol=kline_env.symbol,
        provider=kline_env.provider,
        data={"bars": bars},
        as_of=bars[-1]["date"] if bars else cutoff,
        ccy=kline_env.ccy,
        notes=list(kline_env.notes or []) + [f"Time-capsule kline <= {cutoff}"],
    )


def fetch_us_kline(canon_sym: str, as_of: str) -> Envelope:
    return SinaUsKline().fetch("kline", canon_sym, start="2005-01-01", end=as_of, fq="none")


def _apply_known_historical_splits(
    canon_sym: str,
    as_of: str,
    fields: dict[str, dict[str, Any]],
    bars: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Normalize pre-split prices/shares strictly for splits ALREADY KNOWN as of `as_of`."""
    applied: list[dict[str, Any]] = []
    splits = [(d, f) for d, f in _KNOWN_HISTORICAL_SPLITS.get(canon_sym, []) if d <= as_of]
    if not splits:
        return bars, applied

    out_bars = [dict(b) for b in bars]
    for split_date, factor in splits:
        applied.append({"split_date": split_date, "factor": factor})
        for nb in out_bars:
            if str(nb.get("date") or "") < split_date:
                for k in ("open", "last", "high", "low", "close"):
                    if isinstance(nb.get(k), (int, float)):
                        nb[k] = round(float(nb[k]) / factor, 4)
        sh_entry = fields.get("total_shares")
        if sh_entry:
            post_vals = [
                float(c["value"])
                for c in sh_entry["values"].values()
                if isinstance(c.get("value"), (int, float)) and str(c.get("period_end") or "") >= split_date
            ]
            threshold = (min(post_vals) / (factor * 0.5)) if post_vals else 0.0
            for _p, cell in sh_entry["values"].items():
                v = cell.get("value")
                pe_d = str(cell.get("period_end") or "")
                if (
                    isinstance(v, (int, float))
                    and pe_d
                    and pe_d < split_date
                    and (threshold == 0.0 or float(v) < threshold)
                ):
                    cell["value"] = round(float(v) * factor, 2)
                    src = cell.get("source")
                    if isinstance(src, dict):
                        src["split_adjusted"] = f"{split_date}:{factor}x"
        for eps_f in ("basic_eps", "diluted_eps"):
            ep = fields.get(eps_f)
            if ep:
                post_eps = [
                    abs(float(c["value"]))
                    for c in ep["values"].values()
                    if isinstance(c.get("value"), (int, float)) and str(c.get("period_end") or "") >= split_date
                ]
                if not post_eps:
                    continue
                eps_thresh = max(post_eps) * (factor * 0.45)
                for _p, cell in ep["values"].items():
                    v = cell.get("value")
                    pe_d = str(cell.get("period_end") or "")
                    if isinstance(v, (int, float)) and pe_d < split_date and abs(float(v)) > eps_thresh:
                        cell["value"] = round(float(v) / factor, 4)
    return out_bars, applied


def _ensure_l1_anchors(fields: dict[str, dict[str, Any]], provider_tag: str) -> None:
    for fn, fobj in fields.items():
        for p, cell in (fobj.get("values") or {}).items():
            src = cell.get("source")
            if isinstance(src, dict) and src.get("tier") == "L1":
                src.setdefault("anchor", "section")
                src.setdefault("file", provider_tag)
                src.setdefault("section", f"{provider_tag}:{fn}")
                src.setdefault("quote", f"{fn}@{p}={cell.get('value')}")


def _is_noisy_ir_relpath(rel: Path) -> bool:
    for part in rel.parts:
        low_part = part.lower()
        if part.startswith(".") or low_part.startswith("early_years"):
            return True
    name = rel.name
    low_name = name.lower()
    if any(k in low_name for k in _NOISY_IR_KEYWORDS):
        return True
    if any(low_name.startswith(p) for p in _NOISY_IR_PREFIXES):
        return True
    return False


def _detect_ir_filing_kind(name: str) -> Optional[str]:
    kind = _filing_kind(name)
    if kind:
        return kind
    low = name.lower()
    if any(k in low for k in ("_an", "_ar", "年报", "年報", "annual", "10-k", "20-f")):
        return "FY"
    if any(k in low for k in ("_ir", "_hb", "interim", "中报", "中報", "半年")):
        return "H1"
    if any(k in low for k in ("_q1", "一季")):
        return "Q1"
    if any(k in low for k in ("_q3", "三季")):
        return "Q3"
    return None


def _ir_entry_allowed_as_of(
    rel: Path,
    *,
    as_of: str,
    market: str,
    fiscal_year_end: str,
    allowed_yrs: set[int],
    known_disclosures: dict[str, str],
) -> bool:
    name = rel.name
    low_name = name.lower()
    cutoff_year = int(as_of[:4])
    dates = _ISO_DATE_RE.findall(name)
    if dates:
        if any(d > as_of for d in dates):
            return False
        if "_10q." in low_name or "_10q_" in low_name:
            max_iso = max(dates)
            try:
                pe_dt = date.fromisoformat(max_iso)
                if as_of >= (pe_dt + timedelta(days=32)).isoformat():
                    return True
                for pk, dv in known_disclosures.items():
                    if re.match(r"^FY20\d{2}(?:Q[1-3]|H1)$", pk) and max_iso < dv <= as_of:
                        try:
                            if (date.fromisoformat(dv) - pe_dt).days <= 60:
                                return True
                        except ValueError:
                            continue
                return False
            except ValueError:
                return False
        return True

    is_transcript = any(part.lower() == "transcripts" for part in rel.parts[:-1])
    if is_transcript:
        m = _TRANSCRIPT_PERIOD_RE.search(name)
        if m:
            yr, suf = int(m.group(1)), m.group(2).upper()
        else:
            m2 = _TRANSCRIPT_Q_FIRST_RE.search(name)
            if not m2:
                years = [int(y) for y in _YEAR_RE.findall(name)]
                return bool(years) and max(years) <= cutoff_year
            suf, yr = m2.group(1).upper(), int(m2.group(2))
        disc = {
            "Q1": f"{yr}-05-15",
            "Q2": f"{yr}-08-31",
            "H1": f"{yr}-08-31",
            "Q3": f"{yr}-11-15",
            "Q4": f"{yr + 1}-04-30",
            "FY": f"{yr + 1}-04-30",
        }.get(suf, f"{yr + 1}-04-30")
        if suf in ("Q4", "FY") and yr in allowed_yrs:
            return True
        return disc <= as_of

    years = [int(y) for y in _YEAR_RE.findall(name)]
    if not years:
        # Fail-closed: undated summaries or announcements (e.g. acct_change.pdf) may hold future info.
        return False
    fy = max(years)
    if fy > cutoff_year:
        return False

    kind = _detect_ir_filing_kind(name)
    if kind == "FY":
        if fy in allowed_yrs:
            return True
        if f"FY{fy}" in known_disclosures:
            return known_disclosures[f"FY{fy}"] <= as_of
        if fiscal_year_end == "12-31":
            disc = _conservative_disclosure_date(f"{fy}-12-31", market, "年报")
        else:
            try:
                mm, dd = (int(p) for p in fiscal_year_end.split("-", 1))
                disc = (date(fy, mm, min(dd, 28)) + timedelta(days=38 if market == "us" else 122)).isoformat()
            except ValueError:
                disc = _conservative_disclosure_date(f"{fy}-12-31", market, "年报")
        return disc <= as_of
    if kind in ("Q1", "H1", "Q3"):
        k_disc = known_disclosures.get(f"FY{fy}{kind}")
        if k_disc:
            return k_disc <= as_of
        if fiscal_year_end != "12-31" and market == "us":
            return False
        default_disc = {"Q1": f"{fy}-04-30", "H1": f"{fy}-08-31", "Q3": f"{fy}-10-31"}[kind]
        return default_disc <= as_of
    return True


def _copy_filtered_ir_materials(
    *,
    ir_root: Path,
    dir_name: str,
    as_of: str,
    out_dir: Path,
    market: str = "us",
    fiscal_year_end: str = "12-31",
    allow_fiscal_years: Optional[set[int]] = None,
    known_disclosures: Optional[dict[str, str]] = None,
) -> list[str]:
    src_dir = ir_root / dir_name
    if not src_dir.is_dir():
        return []
    allowed_yrs = allow_fiscal_years or set()
    disc_map = known_disclosures or {}
    dst_dir = out_dir / "ir_materials" / dir_name
    copied: list[str] = []
    copied_pdfs: list[Path] = []
    intel_candidates: list[tuple[str, Path, Path]] = []
    gov_proxy_candidates: list[tuple[str, Path, Path]] = []
    for entry in sorted(src_dir.rglob("*")):
        if not entry.is_file():
            continue
        rel = entry.relative_to(src_dir)
        if _is_noisy_ir_relpath(rel):
            continue
        is_intel = len(rel.parts) == 1 and entry.name.endswith("_historical_intel.md")
        is_gov_proxy = len(rel.parts) == 1 and entry.name.endswith("_governance_proxy.md")
        is_ann_index = (
            entry.suffix.lower() == ".json"
            and entry.name.endswith("_announcements_index.json")
            and len(rel.parts) == 2
            and rel.parts[0].lower() == "announcements"
        )
        if entry.suffix.lower() not in _ALLOWED_IR_EXTS and not is_ann_index:
            continue
        if is_intel:
            dates = _ISO_DATE_RE.findall(entry.name)
            if not dates or any(d > as_of for d in dates):
                continue
            intel_candidates.append((max(dates), entry, rel))
            continue
        if is_gov_proxy:
            dates = _ISO_DATE_RE.findall(entry.name)
            if not dates or any(d > as_of for d in dates):
                continue
            gov_proxy_candidates.append((max(dates), entry, rel))
            continue
        if is_ann_index:
            dates = _ISO_DATE_RE.findall(entry.name)
            if not dates or any(d > as_of for d in dates):
                continue
        elif not _ir_entry_allowed_as_of(
            rel,
            as_of=as_of,
            market=market,
            fiscal_year_end=fiscal_year_end,
            allowed_yrs=allowed_yrs,
            known_disclosures=disc_map,
        ):
            continue
        target = dst_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(entry, target)
        copied.append(rel.as_posix())
        if target.suffix.lower() == ".pdf":
            copied_pdfs.append(target)

    # Keep only the single newest historical_intel <= as_of to avoid crowding companion budget.
    if intel_candidates:
        intel_candidates.sort(key=lambda item: (item[0], item[2].as_posix()))
        _, latest_entry, latest_rel = intel_candidates[-1]
        target = dst_dir / latest_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(latest_entry, target)
        copied.append(latest_rel.as_posix())

    # Keep only the single newest governance_proxy <= as_of.
    if gov_proxy_candidates:
        gov_proxy_candidates.sort(key=lambda item: (item[0], item[2].as_posix()))
        _, latest_entry, latest_rel = gov_proxy_candidates[-1]
        target = dst_dir / latest_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(latest_entry, target)
        copied.append(latest_rel.as_posix())

    # Convert isolated PDF copies to TXT via PyMuPDF only (zero writes to source ir_root).
    for pdf_path in copied_pdfs:
        if pdf_path.with_suffix(".txt").is_file() or pdf_path.with_suffix(".md").is_file():
            continue
        txt_dst = pdf_path.with_suffix(".txt")
        try:
            _extract_pdf_to_txt(pdf_path, txt_dst)
            copied.append(txt_dst.relative_to(dst_dir).as_posix())
        except Exception:
            continue
    return sorted(set(copied))


def _load_us_companyfacts(canon_sym: str, explicit_cache: Optional[Path]) -> dict[str, Any]:
    if explicit_cache is not None:
        return json.loads(Path(explicit_cache).read_text(encoding="utf-8"))
    ticker = bare_code(canon_sym).upper()
    default_cache = Path.home() / ".cache" / "us_xbrl" / f"{ticker}.json"
    if default_cache.is_file():
        return json.loads(default_cache.read_text(encoding="utf-8"))
    prov = SecXbrlProvider()
    cfg = load_config()
    cik10 = prov.resolve_cik(canon_sym)
    raw = http_get(
        SEC_COMPANYFACTS_URL.format(cik=cik10),
        headers={"User-Agent": cfg.sec_user_agent, "Accept": "application/json"},
        timeout=45.0,
        use_proxy=bool(cfg.proxy),
        proxy=cfg.proxy,
    )
    return json.loads(raw)


def _run_validate_market(bundle_path: Path) -> dict[str, Any]:
    script = SKILLS_ROOT / "3r-framework" / "scripts" / "validate_market.py"
    if not script.is_file():
        return {"ok": False, "exit_code": 2, "output": f"missing {script}"}
    proc = subprocess.run([sys.executable, str(script), str(bundle_path)], capture_output=True, text=True)
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "output": ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()[:2000],
    }


def _infer_latest_fy_period(fields: dict[str, dict[str, Any]]) -> tuple[str, str]:
    bio = load_bundle_io()
    best: Optional[tuple[tuple[int, int], str, str]] = None
    for fname in ("parent_net_profit", "total_revenue", "operating_revenue"):
        vals = (fields.get(fname) or {}).get("values") or {}
        for k, cell in vals.items():
            pk = bio.parse_period(k)
            if pk is None:
                continue
            cand = (pk, k, str((cell or {}).get("period_end") or ""))
            if best is None or cand[0] > best[0]:
                best = cand
    # Ensure data_through covers every period actually present in fields (prevents 晚于 data_through).
    for _fname, fobj in fields.items():
        vals = (fobj or {}).get("values") or {}
        for k, cell in vals.items():
            pk = bio.parse_period(k)
            if pk is None:
                continue
            cand = (pk, k, str((cell or {}).get("period_end") or ""))
            if best is None or cand[0] > best[0]:
                best = cand
    if best is not None:
        return best[1], best[2]
    return "unknown", ""


def build_time_capsule(
    *,
    symbol: str,
    as_of: str,
    out_dir: Path,
    years: int = 10,
    ir_root: Optional[Path] = None,
    us_xbrl_cache_file: Optional[Path] = None,
    allow_fiscal_years: Optional[set[int]] = None,
) -> dict[str, Any]:
    clean_as_of = str(as_of).strip()[:10]
    if not re.match(r"^20\d{2}-\d{2}-\d{2}$", clean_as_of):
        raise ValueError(f"Invalid --as-of {as_of!r}; expected YYYY-MM-DD")

    canon_sym = canonical_symbol(symbol)
    mkt = market_code(canon_sym)
    dir_name = _ir_dir_name(canon_sym)
    ccy = default_currency(canon_sym)
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    applied_splits: list[dict[str, Any]] = []
    xbrl_supp: dict[str, dict[str, Any]] = {}
    issues: list[Any] = []
    company_name = canon_sym
    fiscal_year_end = "12-31"
    fiscal_calendar: Optional[str] = None
    report_ccy = ccy
    qccy = ccy
    fx_rate: Optional[float] = None
    fx_date: Optional[str] = None
    fin_providers_used: list[str] = []
    fallback_notes: list[str] = []
    reconciliation_warnings: list[dict[str, Any]] = []
    copied_materials: list[str] = []
    l1_extracted_fields_count = 0

    if mkt == "us":
        payload = _load_us_companyfacts(canon_sym, us_xbrl_cache_file)
        company_name = str(payload.get("entityName") or canon_sym).strip()
        raw_facts = payload.get("facts") or {}
        filtered_facts = filter_companyfacts_as_of(raw_facts, clean_as_of)
        spec_map = {
            "income": (INCOME_SPECS, False),
            "balance": (BALANCE_SPECS, True),
            "cashflow": (CASHFLOW_SPECS, False),
        }
        tables: dict[str, list[dict[str, Any]]] = {}
        for sec, (specs, is_inst) in spec_map.items():
            rows, _ = _extract_table(filtered_facts, specs, canon_sym, is_instant=is_inst)
            if rows:
                tables[sec] = rows
        fin_env = Envelope(
            domain="financials",
            symbol=canon_sym,
            provider="sec_xbrl",
            data=tables,
            as_of=clean_as_of,
            ccy=ccy,
            notes=[f"Strictly filtered SEC XBRL as_of <= {clean_as_of}"],
        )
        fin_providers_used = ["sec_xbrl"]
        fiscal_year_end = infer_fiscal_year_end(tables.get("income") or []) or "12-31"
        if canon_sym == "usAAPL":
            fiscal_calendar = "52_53_week"
            fiscal_year_end = "09-27"
        fields, disclosures, _period_ends = map_financials_envelope(
            fin_env,
            market="us",
            currency=ccy,
            fiscal_year_end=fiscal_year_end,
            fiscal_calendar=fiscal_calendar,
            as_of=clean_as_of,
        )
        kline_raw = fetch_us_kline(canon_sym, clean_as_of)
        kline_cut = prune_kline_as_of(kline_raw, clean_as_of)
        op_note = _derive_operating_profit(fields, mkt)
        if op_note:
            fallback_notes.append(f"营业利润派生: {op_note}")
        norm_bars, applied_splits = _apply_known_historical_splits(
            canon_sym, clean_as_of, fields, list((kline_cut.data or {}).get("bars") or [])
        )
        kline_cut = Envelope(
            domain="kline",
            symbol=canon_sym,
            provider=kline_cut.provider,
            data={"bars": norm_bars},
            as_of=norm_bars[-1]["date"] if norm_bars else clean_as_of,
            ccy=ccy,
        )
        data_through, period_end = _infer_latest_fy_period(fields)
        xbrl_supp = _extract_xbrl_supplemental(
            [("sec_xbrl", fin_env)],
            market="us",
            report_ccy=ccy,
            fiscal_year_end=fiscal_year_end,
            fiscal_calendar=fiscal_calendar,
            data_through=data_through,
        )
        _ensure_l1_anchors(fields, f"sec_xbrl:{canon_sym}")
        if ir_root is not None:
            copied_materials = _copy_filtered_ir_materials(
                ir_root=Path(ir_root),
                dir_name=dir_name,
                as_of=clean_as_of,
                out_dir=out_path,
                market=mkt,
                fiscal_year_end=fiscal_year_end,
                allow_fiscal_years=allow_fiscal_years,
                known_disclosures=disclosures,
            )
    else:
        eng = build_engine(use_archive=False)
        dual_primary_loaded = False
        fields: dict[str, dict[str, Any]] = {}
        disclosures: dict[str, str] = {}
        period_ends: dict[str, str] = {}
        l2_dropped = False

        if mkt == "hk" and canon_sym in _HK_DUAL_LISTED_US_XBRL:
            us_sym = _HK_DUAL_LISTED_US_XBRL[canon_sym]
            try:
                us_payload = _load_us_companyfacts(us_sym, us_xbrl_cache_file)
                us_filtered = filter_companyfacts_as_of(us_payload.get("facts") or {}, clean_as_of)
                us_tables: dict[str, list[dict[str, Any]]] = {}
                us_ccy: Optional[str] = None
                for sec, (specs, is_inst) in (
                    ("income", (INCOME_SPECS, False)),
                    ("balance", (BALANCE_SPECS, True)),
                    ("cashflow", (CASHFLOW_SPECS, False)),
                ):
                    rows, det_ccy = _extract_table(
                        us_filtered,
                        specs,
                        us_sym,
                        is_instant=is_inst,
                        preferred_currency="CNY",
                    )
                    if rows:
                        us_tables[sec] = rows
                    if det_ccy == "CNY":
                        us_ccy = "CNY"
                if us_tables and us_ccy == "CNY":
                    company_name = str(us_payload.get("entityName") or company_name).strip()
                    report_ccy = "CNY"
                    fiscal_year_end = infer_fiscal_year_end(us_tables.get("income") or []) or "03-31"
                    us_env = Envelope(
                        domain="financials",
                        symbol=us_sym,
                        provider="sec_xbrl",
                        data=us_tables,
                        as_of=clean_as_of,
                        ccy="CNY",
                        notes=[f"Dual-listed CNY SEC XBRL from {us_sym} <= {clean_as_of}"],
                    )
                    fields, disclosures, period_ends = map_financials_envelope(
                        us_env,
                        market="hk",
                        currency="CNY",
                        fiscal_year_end=fiscal_year_end,
                        as_of=clean_as_of,
                    )
                    # HK bundle contract forbids US-only combined `sga_expense` row.
                    fields.pop("sga_expense", None)
                    _ensure_l1_anchors(fields, f"sec_xbrl:{us_sym}")
                    fin_providers_used = [f"sec_xbrl:{us_sym}"]
                    l1_extracted_fields_count = len(fields)
                    fallback_notes.append(
                        f"双重上市主源: 已直接使用 {us_sym} SEC 20-F XBRL 原币 CNY 历史序列（<= {clean_as_of}），跳过港股 PDF 数值覆写"
                    )
                    if ir_root is not None:
                        copied_materials = _copy_filtered_ir_materials(
                            ir_root=Path(ir_root),
                            dir_name=dir_name,
                            as_of=clean_as_of,
                            out_dir=out_path,
                            market=mkt,
                            fiscal_year_end=fiscal_year_end,
                            allow_fiscal_years=allow_fiscal_years,
                            known_disclosures=disclosures,
                        )
                        cap_filled = _fill_dual_listed_hk_missing_capex(
                            fields,
                            iso_ir_dir=out_path / "ir_materials" / dir_name,
                            report_ccy=report_ccy,
                            fiscal_year_end=fiscal_year_end,
                        )
                        if cap_filled:
                            fallback_notes.append(
                                f"双重上市 CapEx 缺口补齐（L1 港股年报）: {', '.join(cap_filled)}"
                            )
                    dual_primary_loaded = True
            except Exception as exc:
                fallback_notes.append(f"双重上市主源跳过 ({us_sym}): {type(exc).__name__}: {exc}")

        if not dual_primary_loaded:
            raw_pairs, fin_failures = _fetch_financials_envelopes(
                eng, canon_sym, years=max(years + 10, 18)
            )
            if not raw_pairs:
                raise RuntimeError(
                    f"No financials provider returned data for {canon_sym}: {'; '.join(fin_failures)}"
                )
            # Prune westock first so hithink (missing InfoPublDate) can reuse exact period disclosures.
            raw_pairs_sorted = sorted(raw_pairs, key=lambda kv: 0 if kv[0] == "westock" else 1)
            shared_disc: dict[str, str] = {}
            pruned_map: dict[str, Envelope] = {}
            for pname, env in raw_pairs_sorted:
                p_env, p_disc = prune_cn_hk_financials_as_of(
                    env,
                    market=mkt,
                    as_of=clean_as_of,
                    allow_fiscal_years=allow_fiscal_years,
                    shared_disclosures=shared_disc,
                )
                pruned_map[pname] = p_env
                for pk, dv in p_disc.items():
                    shared_disc.setdefault(pk, dv)
            pruned_pairs = [(pname, pruned_map[pname]) for pname, _ in raw_pairs]

            primary_env = pruned_pairs[0][1]
            report_ccy = (primary_env.ccy or ccy).upper()
            fiscal_year_end = infer_fiscal_year_end((primary_env.data or {}).get("income") or []) or "12-31"

            fields, disclosures, period_ends, fin_providers_used = _map_and_merge_financials(
                pruned_pairs,
                market=mkt,
                report_ccy=report_ccy,
                fiscal_year_end=fiscal_year_end,
                fiscal_calendar=None,
                as_of=clean_as_of,
            )
            for pk, dv in shared_disc.items():
                if dv <= clean_as_of:
                    disclosures.setdefault(pk, dv)

            # Copy & convert isolated PDF/TXT/MD filings BEFORE L1 extraction (zero writes to ir_root).
            if ir_root is not None:
                copied_materials = _copy_filtered_ir_materials(
                    ir_root=Path(ir_root),
                    dir_name=dir_name,
                    as_of=clean_as_of,
                    out_dir=out_path,
                    market=mkt,
                    fiscal_year_end=fiscal_year_end,
                    allow_fiscal_years=allow_fiscal_years,
                    known_disclosures=disclosures,
                )

            bio = load_bundle_io()
            patch: dict[str, Any] = {}
            iso_ir_root = out_path / "ir_materials"
            if iso_ir_root.is_dir():
                isolated_ir = IrMaterialsStore(iso_ir_root)
                cand_periods: set[str] = set(period_ends.keys()) | set(disclosures.keys())
                for rel_f in copied_materials:
                    if (
                        rel_f.startswith("transcripts/")
                        or rel_f.startswith("announcements/")
                        or rel_f.endswith("_historical_intel.md")
                    ):
                        continue
                    if _detect_ir_filing_kind(Path(rel_f).name) == "FY":
                        ys = [int(y) for y in _YEAR_RE.findall(Path(rel_f).name)]
                        if ys:
                            cand_periods.add(f"FY{max(ys)}")
                sorted_periods = sorted(
                    (p for p in cand_periods if bio.parse_period(p) is not None),
                    key=lambda p: bio.parse_period(p) or (0, 0),
                )
                if sorted_periods:
                    patch = build_fallback_patch(
                        canon_sym,
                        sorted_periods,
                        isolated_ir,
                        report_ccy,
                        period_ends=period_ends,
                        market=mkt,
                        cache_dir=out_path / ".l1_cache",
                    )
                    fallback_notes.extend(patch.pop("_fallback_notes", []))
                    detected_l1_ccy = patch.pop("_detected_currency", None)
                    l1_extracted_fields_count = len(patch.get("fields") or {})

                    if mkt == "hk" and detected_l1_ccy:
                        report_ccy = str(detected_l1_ccy).upper()
                    for pentry in (patch.get("fields") or {}).values():
                        if not isinstance(pentry, dict):
                            continue
                        old_u = str(pentry.get("unit") or "")
                        if old_u.endswith("_mn") and old_u != f"{report_ccy}_mn":
                            pentry["unit"] = f"{report_ccy}_mn"
                        elif old_u.endswith("_ps") and old_u != f"{report_ccy}_ps":
                            pentry["unit"] = f"{report_ccy}_ps"

            if mkt == "hk" and patch.get("fields"):
                same_ccy_pairs = [
                    (pname, env)
                    for pname, env in pruned_pairs
                    if (env.ccy or "").upper() == report_ccy
                ]
                if len(same_ccy_pairs) < len(pruned_pairs):
                    dropped_ccys = sorted(
                        {
                            (env.ccy or "?").upper()
                            for _, env in pruned_pairs
                            if (env.ccy or "").upper() != report_ccy
                        }
                    )
                    if not same_ccy_pairs:
                        fields = {}
                        l2_dropped = True
                        fallback_notes.append(
                            f"港股币种保护: L1 原文识别报表本位币为 {report_ccy}，"
                            f"已丢弃跨币种 L2（{','.join(dropped_ccys)}）财务数值，仅保留 L1 原币 + 恒等式派生 + 行情序列"
                        )
                    else:
                        fields, _, _, fin_providers_used = _map_and_merge_financials(
                            same_ccy_pairs,
                            market=mkt,
                            report_ccy=report_ccy,
                            fiscal_year_end=fiscal_year_end,
                            fiscal_calendar=None,
                            as_of=clean_as_of,
                        )
                        fallback_notes.append(
                            f"港股币种保护: 已过滤跨币种 L2（{','.join(dropped_ccys)}），仅保留 {report_ccy} 同币种 L2 与 L1"
                        )

            if patch.get("fields"):
                reconciliation_warnings = _apply_l1_filings_first(
                    fields,
                    patch,
                    market=mkt,
                    l2_dropped=l2_dropped,
                )

            if l2_dropped:
                present_periods = {
                    p
                    for fobj in fields.values()
                    for p, cell in (fobj.get("values") or {}).items()
                    if isinstance(cell, dict) and cell.get("value") is not None
                }
                disclosures = {p: d for p, d in disclosures.items() if p in present_periods}
                period_ends = {p: d for p, d in period_ends.items() if p in present_periods}
                for fobj in fields.values():
                    for p, cell in (fobj.get("values") or {}).items():
                        if p not in disclosures and isinstance(cell, dict):
                            pe = str(cell.get("period_end") or "")[:10]
                            if re.match(r"^\d{4}-\d{2}-\d{2}$", pe):
                                rt_hint = "年报" if (p.startswith("FY") and "Q" not in p and "H" not in p) else ""
                                d_est = _conservative_disclosure_date(pe, mkt, rt_hint)
                                if d_est <= clean_as_of:
                                    disclosures[p] = d_est

        # Resolve point-in-time FX when quote_currency != report_currency (never use today's spot!).
        if qccy != report_ccy:
            fx_rate, fx_date = fetch_historical_fx_rate(qccy, report_ccy, clean_as_of)
            if fx_rate is None:
                fallback_notes.append(
                    f"历史汇率缺失: 未取到 {qccy}->{report_ccy} (<= {clean_as_of}) 点时汇率，pe_ttm 留空"
                )

        # Share capital -> total_shares (CN), exact accounting identities, operating profit derivation, and share-count proxy.
        _inject_share_capital_scalar(fields, mkt, report_ccy)
        _derive_identity_fields(fields)
        op_note = _derive_operating_profit(fields, mkt)
        if op_note:
            fallback_notes.append(f"营业利润派生: {op_note}")
        share_proxy = _fill_share_count_proxy(fields)
        if share_proxy:
            fallback_notes.append(f"股本代理: {share_proxy}")

        kline_raw = eng.get("kline", canon_sym, start="2008-01-01", end=clean_as_of, fq="none")
        kline_cut = prune_kline_as_of(kline_raw, clean_as_of)
        op_note = _derive_operating_profit(fields, mkt)
        if op_note:
            fallback_notes.append(f"营业利润派生: {op_note}")
        norm_bars, applied_splits = _apply_known_historical_splits(
            canon_sym, clean_as_of, fields, list((kline_cut.data or {}).get("bars") or [])
        )
        kline_cut = Envelope(
            domain="kline",
            symbol=kline_cut.symbol,
            provider=kline_cut.provider,
            data={"bars": norm_bars},
            as_of=norm_bars[-1]["date"] if norm_bars else clean_as_of,
            ccy=kline_cut.ccy,
        )
        data_through, period_end = _infer_latest_fy_period(fields)

    bars_list = list((kline_cut.data or {}).get("bars") or [])
    if bars_list:
        latest_bar = bars_list[-1]
        sh_vals = (fields.get("total_shares") or {}).get("values") or {}
        latest_sh: Optional[float] = None
        for p in sorted((k for k in sh_vals if k.startswith("FY") and "Q" not in k), reverse=True):
            v = (sh_vals[p] or {}).get("value")
            if isinstance(v, (int, float)) and v > 0:
                latest_sh = float(v)
                break
        px_last = latest_bar.get("last") or latest_bar.get("close")
        quote_env = Envelope(
            domain="quote",
            symbol=canon_sym,
            provider=kline_cut.provider,
            data={
                "price": px_last,
                "close": px_last,
                "total_shares": latest_sh,
                "market_cap": (
                    float(px_last) * latest_sh
                    if latest_sh and px_last
                    else None
                ),
            },
            as_of=str(latest_bar.get("date") or clean_as_of),
            ccy=qccy,
        )
        _inject_quote_scalars(
            fields,
            quote_env,
            data_through=data_through,
            period_end=period_end,
            quote_currency=qccy,
        )

    _derive_identity_fields(fields)

    close_series = build_close_series(kline_cut, quote_currency=qccy, as_of=clean_as_of)
    eff_fx = 1.0 if qccy == report_ccy else fx_rate
    pe_series = (
        build_pe_ttm_series(
            close_series=close_series,
            fields=fields,
            disclosures=disclosures,
            currency=report_ccy,
            quote_currency=qccy,
            fx_rate=eff_fx,
            fx_date=fx_date,
            as_of=clean_as_of,
        )
        if eff_fx is not None
        else {"freq": "daily", "unit": "x", "currency": report_ccy, "values": {}}
    )
    pe_series["values"] = {d: v for d, v in (pe_series.get("values") or {}).items() if v is not None}

    meta_obj: dict[str, Any] = {
        "company": company_name,
        "code": bare_code(canon_sym).upper() if mkt == "us" else bare_code(canon_sym),
        "market": mkt,
        "currency": report_ccy,
        "quote_currency": qccy,
        "data_through": data_through,
        "period_end": period_end,
        "as_of": clean_as_of,
        "intended_skills": list(_INTENDED_SKILLS),
        "financials_providers": fin_providers_used,
        "fiscal_year_end": fiscal_year_end,
        "disclosures": dict(sorted(disclosures.items())),
    }
    if fiscal_calendar:
        meta_obj["fiscal_calendar"] = fiscal_calendar
    if qccy != report_ccy and isinstance(fx_rate, (int, float)) and fx_rate > 0:
        meta_obj["fx_rate"] = round(float(fx_rate), 6)
        if fx_date:
            meta_obj["fx_date"] = fx_date

    bundle = {
        "schema_version": "1.0",
        "meta": meta_obj,
        "fields": fields,
        "issues": issues,
        "market_series": {
            "close": close_series,
            "pe_ttm": pe_series,
        },
    }

    std_fields = load_standard_fields()
    vb = load_validate_bundle()
    req_by_skill: dict[str, dict[str, Any]] = {}
    for skill_name in _INTENDED_SKILLS:
        rpath = _requirements_path(skill_name, mkt)
        if rpath is not None:
            req_by_skill[skill_name] = vb.load_requirements(rpath)
    _register_real_gaps(bundle, std_fields, req_by_skill, list(_INTENDED_SKILLS))
    validation_summary = validate_bundle_for_target(
        bundle,
        target="all",
        req_by_skill=req_by_skill,
    )

    bundle_path = out_path / "bundle.json"
    atomic_write_text(bundle_path, json.dumps(bundle, indent=2, ensure_ascii=False) + "\n")

    transcript_index = sorted(
        rel_f
        for rel_f in copied_materials
        if len(Path(rel_f).parts) == 2
        and Path(rel_f).parts[0].lower() == "transcripts"
        and Path(rel_f).suffix.lower() in (".md", ".txt")
    )
    notices: list[dict[str, Any]] = []
    seen_notices: set[tuple[str, str]] = set()
    ann_dir = out_path / "ir_materials" / dir_name / "announcements"
    if ann_dir.is_dir():
        for idx_file in sorted(ann_dir.glob("*_announcements_index.json")):
            try:
                raw_idx = json.loads(idx_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            items = raw_idx if isinstance(raw_idx, list) else (raw_idx.get("notices") or [])
            for item in items:
                if not isinstance(item, dict):
                    continue
                dt = str(item.get("date") or "")[:10]
                title = str(item.get("title") or "").strip()
                if not title or not dt or dt > clean_as_of:
                    continue
                key = (dt, title)
                if key in seen_notices:
                    continue
                seen_notices.add(key)
                row: dict[str, Any] = {"date": dt, "title": title}
                if item.get("url"):
                    row["url"] = str(item["url"])
                if item.get("source"):
                    row["source"] = str(item["source"])
                notices.append(row)
    notices.sort(key=lambda r: (r["date"], r["title"]), reverse=True)

    manifest = {
        "schema_version": "1.0",
        "built_date": str(date.today()),
        "as_of": clean_as_of,
        "symbol": canon_sym,
        "market": mkt,
        "data_through": data_through,
        "fx": (
            {"pair": f"{qccy}{report_ccy}", "rate": fx_rate, "date": fx_date}
            if qccy != report_ccy
            else None
        ),
        "fallback_notes": fallback_notes,
        "ir_materials": {
            "company_dir_name": dir_name,
            "copied_files": copied_materials,
        },
        "transcript_index": transcript_index,
        "events": {"notices": notices, "risks": []},
        "reconciliation_warnings": reconciliation_warnings,
        "validation": validation_summary,
        "xbrl_supplemental": xbrl_supp,
        "time_capsule": {
            "strict_as_of": clean_as_of,
            "applied_known_splits": applied_splits,
            "allow_fiscal_years": sorted(allow_fiscal_years) if allow_fiscal_years else [],
        },
    }
    manifest_path = out_path / "manifest.json"
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")

    rev_vals = (fields.get("total_revenue") or fields.get("operating_revenue") or {}).get("values") or {}
    fy_list = sorted(k for k in rev_vals if k.startswith("FY") and "Q" not in k and "H" not in k)
    validation = _run_validate_market(bundle_path)
    capsule_meta = {
        "symbol": canon_sym,
        "market": mkt,
        "as_of": clean_as_of,
        "data_through": data_through,
        "report_currency": report_ccy,
        "quote_currency": qccy,
        "fx_rate": fx_rate,
        "fx_date": fx_date,
        "l1_extracted_fields_count": l1_extracted_fields_count,
        "years_available": len(fy_list),
        "fy_periods": fy_list,
        "close_points": len(close_series.get("values") or {}),
        "close_max_date": max((close_series.get("values") or {"": 0}).keys()),
        "pe_ttm_points": len(pe_series.get("values") or {}),
        "applied_known_splits": applied_splits,
        "copied_materials_count": len(copied_materials),
        "bundle_path": str(bundle_path),
        "manifest_path": str(manifest_path),
        "validation_summary": {
            "passed": validation_summary["passed"],
            "error_count": validation_summary["error_count"],
            "warning_count": validation_summary["warning_count"],
            "gap_count": validation_summary["gap_count"],
        },
        "validate_market": validation,
    }
    meta_path = out_path / "capsule_meta.json"
    atomic_write_text(meta_path, json.dumps(capsule_meta, indent=2, ensure_ascii=False) + "\n")
    return capsule_meta


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Build strictly isolated US/CN/HK time-capsule bundles.")
    ap.add_argument("symbol", help="Canonical or ticker symbol (e.g. usAAPL / sh600660 / hk02020)")
    ap.add_argument("--as-of", required=True, help="Strict cutoff date YYYY-MM-DD")
    ap.add_argument("--out-dir", required=True, help="Output directory (isolated sandbox)")
    ap.add_argument("--years", type=int, default=10, help="Desired lookback FY count")
    ap.add_argument("--ir-root", default="", help="Optional source ir-materials root (read-only copy <= as_of)")
    ap.add_argument("--us-xbrl-cache", default="", help="Optional local SEC companyfacts JSON path")
    ap.add_argument(
        "--allow-fiscal-year",
        action="append",
        type=int,
        default=[],
        help="Explicitly allow a known-disclosed FY (CN/HK fallback only)",
    )
    ap.add_argument("--json", action="store_true", help="Print JSON summary")
    args = ap.parse_args(argv)

    meta = build_time_capsule(
        symbol=args.symbol,
        as_of=args.as_of,
        out_dir=Path(args.out_dir),
        years=int(args.years),
        ir_root=Path(args.ir_root) if args.ir_root else None,
        us_xbrl_cache_file=Path(args.us_xbrl_cache) if args.us_xbrl_cache else None,
        allow_fiscal_years=set(args.allow_fiscal_year) if args.allow_fiscal_year else None,
    )
    if args.json:
        print(json.dumps(meta, indent=2, ensure_ascii=False))
    else:
        print(
            f"capsule {meta['symbol']} as_of={meta['as_of']} data_through={meta['data_through']} "
            f"FY={meta['years_available']} close_pts={meta['close_points']} "
            f"pe_pts={meta['pe_ttm_points']} validate_ok={meta['validate_market']['ok']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
