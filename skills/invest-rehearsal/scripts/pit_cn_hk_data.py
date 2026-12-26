#!/usr/bin/env python3
"""Point-in-Time CN/HK data helpers for val_backtest (Stage 4 / Phase 2).

Data sources (zero lookahead, zero company hardcoding):
- CN10Y daily yield: official ChinaBond yearly standard-tenor .xlsx archive (pure stdlib zip/XML parser).
- Tier-2 benchmark (CSI 300 Total Return, H00300): official China Securities Index JSON endpoint.
- CN/HK 13Y financials & statutory filing dates (InfoPublDate): data-pipeline WestockProvider.
- CN/HK unadjusted close (trade trigger price): data-pipeline TencentKline(fq='none').
- CN/HK split+dividend total return (adj_close), splits, dividends, HKDCNY FX: Yahoo v8 Chart API.
"""
from __future__ import annotations

import io
import json
import re
import time
import urllib.parse
import urllib.request
import warnings
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

YI = 1e8
CHINABOND_INDEX_BASE = (
    "https://www.chinabond.com.cn/zzsj/zzsj_zzjgcp/zzjgcp_cpxz/cpxz_qxxz/qxxz_zzgzqx/"
)
CSINDEX_PERF_URL = (
    "https://www.csindex.com.cn/csindex-home/perf/index-perf"
    "?indexCode=H00300&startDate={start}&endDate={end}"
)
_ISO_DATE_RE = re.compile(r"^(\d{4})[-/](\d{2})[-/](\d{2})")
_USER_AGENT = "Mozilla/5.0 (compatible; ai-desk-research/1.0)"


def _parse_iso_date(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    m = _ISO_DATE_RE.match(s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    # Excel serial date number (1900 epoch with Lotus 1-2-3 leap-year bug -> 1899-12-30)
    try:
        num = float(s)
        if 20000 <= num <= 80000:
            return (date(1899, 12, 30) + timedelta(days=int(round(num)))).isoformat()
    except ValueError:
        pass
    return None


def _safe_float(val: Any) -> Optional[float]:
    if val in (None, "", "-", "--"):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _col_index(cell_ref: str) -> Optional[int]:
    letters = "".join(ch for ch in cell_ref if ch.isalpha()).upper()
    if not letters:
        return None
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def parse_chinabond_xlsx_bytes(
    raw: bytes,
    *,
    tenor_years: float = 10.0,
    tenor_label: str = "10y",
) -> list[tuple[str, float]]:
    """Parse ChinaBond yearly standard-tenor .xlsx into sorted [(YYYY-MM-DD, yield_decimal)]."""
    want_label = tenor_label.strip().lower()
    pts: dict[str, float] = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = set(zf.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            sr = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            s_ns = {"a": sr.tag.split("}")[0].strip("{")} if "}" in sr.tag else {}
            si_path = "a:si" if s_ns else "si"
            t_path = ".//a:t" if s_ns else ".//t"
            for si in sr.findall(si_path, s_ns):
                shared.append("".join(el.text or "" for el in si.findall(t_path, s_ns)))

        sheet_name = "xl/worksheets/sheet1.xml"
        if sheet_name not in names:
            candidates = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
            if not candidates:
                raise ValueError("ChinaBond xlsx missing worksheet XML")
            sheet_name = candidates[0]

        sh = ET.fromstring(zf.read(sheet_name))
        ns = {"a": sh.tag.split("}")[0].strip("{")} if "}" in sh.tag else {}
        row_path = ".//a:sheetData/a:row" if ns else ".//sheetData/row"
        c_tag = "a:c" if ns else "c"
        v_tag = "a:v" if ns else "v"
        t_deep = ".//a:t" if ns else ".//t"

        for row in sh.findall(row_path, ns):
            cells: list[str] = []
            for pos, c in enumerate(row.findall(c_tag, ns)):
                ref = c.attrib.get("r") or ""
                ci = _col_index(ref)
                if ci is None:
                    ci = pos
                while len(cells) <= ci:
                    cells.append("")
                ctype = c.attrib.get("t")
                if ctype == "inlineStr":
                    cells[ci] = "".join(el.text or "" for el in c.findall(t_deep, ns)).strip()
                else:
                    v = c.find(v_tag, ns)
                    txt = (v.text or "").strip() if v is not None else ""
                    if ctype == "s" and txt.isdigit():
                        idx_s = int(txt)
                        cells[ci] = shared[idx_s].strip() if 0 <= idx_s < len(shared) else ""
                    else:
                        cells[ci] = txt

            if len(cells) < 4:
                continue
            iso = _parse_iso_date(cells[0])
            if not iso:
                continue
            cell_label = cells[1].strip().lower()
            tenor_num = _safe_float(cells[2])
            rate_pct = _safe_float(cells[3])
            if rate_pct is None or not (0.0 <= rate_pct <= 20.0):
                continue
            is_match = (tenor_num is not None and abs(tenor_num - tenor_years) < 1e-6) or cell_label == want_label
            if is_match:
                pts[iso] = round(rate_pct / 100.0, 6)
    return sorted(pts.items(), key=lambda x: x[0])


def _http_get_bytes(url: str, *, timeout: float = 25.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def load_cn_rates_series(
    years: list[int],
    cache_dir: Path,
) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    """Fetch & cache official ChinaBond 10Y (DCF/T1) and 3M (short-term T-bill cash) yields."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    idx_path = cache_dir / "chinabond_index.json"
    if idx_path.is_file() and idx_path.stat().st_size > 20:
        year_pages = {int(k): v for k, v in json.loads(idx_path.read_text(encoding="utf-8")).items()}
    else:
        year_pages = {}
        for pg in ("", "index_1.html", "index_2.html"):
            try:
                html = _http_get_bytes(CHINABOND_INDEX_BASE + pg, timeout=20.0).decode("utf-8", errors="replace")
            except Exception:
                continue
            for m in re.finditer(
                r"href=['\"]([^'\"]+)['\"][^>]*title=['\"](20\d\d)年中债国债收益率曲线标准期限信息['\"]",
                html,
            ):
                year_pages[int(m.group(2))] = urllib.parse.urljoin(CHINABOND_INDEX_BASE, m.group(1))
        if year_pages:
            idx_path.write_text(json.dumps({str(k): v for k, v in sorted(year_pages.items())}, ensure_ascii=False, indent=2), encoding="utf-8")

    merged_10y: dict[str, float] = {}
    merged_3m: dict[str, float] = {}
    for yr in years:
        xp = cache_dir / f"cn10y_{yr}.xlsx"
        if xp.is_file() and xp.stat().st_size > 1000:
            raw = xp.read_bytes()
        else:
            page_url = year_pages.get(yr)
            if not page_url:
                continue
            page_html = _http_get_bytes(page_url, timeout=20.0).decode("utf-8", errors="replace")
            xls_links = re.findall(r"href=['\"]([^'\"]+\.xlsx?)['\"]", page_html, re.I)
            if not xls_links:
                continue
            xls_url = urllib.parse.urljoin(page_url, xls_links[0])
            raw = _http_get_bytes(xls_url, timeout=30.0)
            if raw[:2] != b"PK":
                continue
            xp.write_bytes(raw)
            time.sleep(0.15)
        for d_iso, rate in parse_chinabond_xlsx_bytes(raw, tenor_years=10.0, tenor_label="10y"):
            merged_10y[d_iso] = rate
        for d_iso, rate in parse_chinabond_xlsx_bytes(raw, tenor_years=0.25, tenor_label="3m"):
            merged_3m[d_iso] = rate
    if not merged_10y:
        raise RuntimeError("Failed to load any CN10Y yields from ChinaBond archive")
    return sorted(merged_10y.items(), key=lambda x: x[0]), sorted(merged_3m.items(), key=lambda x: x[0])


def load_cn10y_series(years: list[int], cache_dir: Path) -> list[tuple[str, float]]:
    """Backward-compatible helper returning ChinaBond 10Y Treasury yields."""
    pts_10y, _ = load_cn_rates_series(years, cache_dir)
    return pts_10y


def parse_csindex_tr_json(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse official China Securities Index performance JSON into sorted daily closes."""
    by_date: dict[str, float] = {}
    for row in payload.get("data") or []:
        if not isinstance(row, dict):
            continue
        td = str(row.get("tradeDate") or "").strip()
        close = _safe_float(row.get("close"))
        if len(td) == 8 and td.isdigit() and close is not None and close > 0:
            iso = f"{td[:4]}-{td[4:6]}-{td[6:8]}"
            by_date[iso] = close
    return [{"date": d, "close": by_date[d]} for d in sorted(by_date.keys())]


def load_h00300_series(cache_path: Path, *, start: str = "20120101", end: str = "20251231") -> list[dict[str, Any]]:
    """Fetch & cache official CSI 300 Total Return (H00300) daily series."""
    if cache_path.is_file() and cache_path.stat().st_size > 1000:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    else:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        url = CSINDEX_PERF_URL.format(start=start, end=end)
        raw = _http_get_bytes(url, timeout=30.0).decode("utf-8")
        payload = json.loads(raw)
        cache_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    rows = parse_csindex_tr_json(payload)
    if not rows:
        raise RuntimeError("CSI 300 Total Return (H00300) returned empty series")
    return rows


def parse_yahoo_dividends(raw_chart: dict[str, Any]) -> list[tuple[str, float]]:
    """Extract sorted [(ex_date_iso, split_adjusted_amount)] from Yahoo v8 chart JSON."""
    res = raw_chart["chart"]["result"][0]
    divs_raw = (res.get("events") or {}).get("dividends") or {}
    out: dict[str, float] = {}
    for ev in divs_raw.values():
        if not isinstance(ev, dict):
            continue
        ts = ev.get("date")
        amt = _safe_float(ev.get("amount"))
        if ts is None or amt is None or amt <= 0:
            continue
        d_iso = datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
        out[d_iso] = out.get(d_iso, 0.0) + amt
    return sorted(out.items(), key=lambda x: x[0])


def load_hkdcny_fx_series(
    cache_path: Path,
    *,
    p1: int = 1325376000,
    p2: int = 1767571200,
) -> list[tuple[str, float]]:
    """Fetch & cache daily HKD->CNY spot FX rates from Yahoo v8 chart (HKDCNY=X)."""
    if cache_path.is_file() and cache_path.stat().st_size > 1000:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
    else:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        url = (
            "https://query1.finance.yahoo.com/v8/finance/chart/"
            f"{urllib.parse.quote('HKDCNY=X')}?period1={p1}&period2={p2}&interval=1d"
        )
        raw = json.loads(_http_get_bytes(url, timeout=25.0).decode("utf-8"))
        cache_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    res = raw["chart"]["result"][0]
    ts_list = res.get("timestamp") or []
    closes = ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    by_date: dict[str, float] = {}
    for ts, c in zip(ts_list, closes):
        cv = _safe_float(c)
        if cv is None or not (0.5 <= cv <= 1.5):
            continue
        d_iso = datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
        by_date[d_iso] = cv
    return sorted(by_date.items(), key=lambda x: x[0])


# ---------------------------------------------------------------------------
# Strictly Point-in-Time CN/HK Checkpoint Extraction
# ---------------------------------------------------------------------------

def _classify_report_kind(row: dict[str, Any], period_end: str) -> str:
    rt = str(row.get("ReportType") or "").strip()
    if "年报" in rt or "年度" in rt:
        return "FY"
    if "中报" in rt or "半年" in rt or "中期" in rt:
        return "H1"
    if "第一季" in rt or "一季" in rt:
        return "Q1"
    if "第三季" in rt or "三季" in rt:
        return "Q3"
    md = period_end[5:10]
    if md == "12-31":
        return "FY"
    if md == "06-30":
        return "H1"
    if md == "03-31":
        return "Q1"
    if md == "09-30":
        return "Q3"
    return "OTHER"


def _row_filed_date(row: dict[str, Any], period_end: str, kind: str) -> tuple[str, bool]:
    pub = _parse_iso_date(row.get("InfoPublDate"))
    if pub and pub >= period_end:
        return pub, False
    lag_days = 120 if kind == "FY" else (60 if kind == "H1" else 30)
    est = (date.fromisoformat(period_end) + timedelta(days=lag_days)).isoformat()
    return est, True


def _future_split_mult(as_of_date: str, splits_by_date: dict[str, float]) -> float:
    mult = 1.0
    for sd, ratio in splits_by_date.items():
        if sd > as_of_date and ratio > 0:
            mult *= ratio
    return mult


def _normalize_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_pe: dict[str, dict[str, Any]] = {}
    for raw in rows or []:
        if not isinstance(raw, dict):
            continue
        pe = _parse_iso_date(raw.get("_date") or raw.get("EndDate") or raw.get("date"))
        if not pe:
            continue
        kind = _classify_report_kind(raw, pe)
        filed, est = _row_filed_date(raw, pe, kind)
        item = dict(raw)
        item["_pe"] = pe
        item["_kind"] = kind
        item["_filed"] = filed
        item["_est_filed"] = est
        prev = by_pe.get(pe)
        # Keep the earliest known filing record for each period_end to stay point-in-time
        if prev is None or filed < prev["_filed"]:
            by_pe[pe] = item
    return sorted(by_pe.values(), key=lambda x: (x["_pe"], x["_filed"]))


def _pick_prior_year_row(
    eligible: list[dict[str, Any]],
    target_pe: str,
    target_kind: str,
) -> Optional[dict[str, Any]]:
    t_dt = date.fromisoformat(target_pe)
    best = None
    best_dist = 999
    for r in eligible:
        if r["_kind"] != target_kind:
            continue
        r_dt = date.fromisoformat(r["_pe"])
        diff = abs((t_dt - r_dt).days - 365)
        if diff <= 15 and diff < best_dist:
            best = r
            best_dist = diff
    return best


def _extract_ytd_ttm(
    eligible_inc: list[dict[str, Any]],
    cur_row: dict[str, Any],
    field_keys: tuple[str, ...],
    ttm_fallback_keys: tuple[str, ...] = (),
) -> tuple[Optional[float], list[str]]:
    def _val(r: dict[str, Any], keys: tuple[str, ...]) -> Optional[float]:
        for k in keys:
            v = _safe_float(r.get(k))
            if v is not None:
                return v
        return None

    cur_v = _val(cur_row, field_keys)
    cur_kind = cur_row["_kind"]
    if cur_kind == "FY":
        if cur_v is not None:
            return cur_v, [cur_row["_filed"]]
        fb = _val(cur_row, ttm_fallback_keys)
        return (fb, [cur_row["_filed"]]) if fb is not None else (None, [])

    # Standard YTD -> TTM: latest FY strictly before current period_end + current YTD - prior-year same YTD
    prior_fys = [r for r in eligible_inc if r["_kind"] == "FY" and r["_pe"] < cur_row["_pe"]]
    prior_ytd = _pick_prior_year_row(eligible_inc, cur_row["_pe"], cur_kind)
    if prior_fys and cur_v is not None and prior_ytd is not None:
        last_fy = prior_fys[-1]
        fy_v = _val(last_fy, field_keys)
        py_v = _val(prior_ytd, field_keys)
        # Ensure last_fy sits between prior_ytd and cur_row (~ < 380 days before cur_row)
        gap_days = (date.fromisoformat(cur_row["_pe"]) - date.fromisoformat(last_fy["_pe"])).days
        if fy_v is not None and py_v is not None and 0 < gap_days <= 380:
            return fy_v + cur_v - py_v, [cur_row["_filed"], last_fy["_filed"], prior_ytd["_filed"]]

    if ttm_fallback_keys:
        fb = _val(cur_row, ttm_fallback_keys)
        if fb is not None:
            return fb, [cur_row["_filed"]]
    return None, []


def _extract_unadjusted_shares(
    market: str,
    cur_inc: dict[str, Any],
    eligible_inc: list[dict[str, Any]],
    eligible_bal: list[dict[str, Any]],
    filed_date: str,
    splits_by_date: dict[str, float],
) -> tuple[float, str, str]:
    # HK primary (and CN non-1-RMB-par override / fallback): ProfitToShareholders / BasicEPS
    ni_keys = ("NPParentCompanyOwners", "ProfitToShareholders") if market == "cn" else ("ProfitToShareholders",)
    rev_keys = ("OperatingRevenue", "TotalOperatingRevenue") if market == "cn" else ("OperatingIncome",)
    # Build reference share anchor from robust per-share denominators (prevents micro-EPS rounding blowups)
    ref_sh_tuple: Optional[tuple[float, str, str]] = None
    for r in reversed(eligible_inc):
        mult_between = 1.0
        for sd, ratio in splits_by_date.items():
            if r["_pe"] < sd <= filed_date and ratio > 0:
                mult_between *= ratio
        rev_v = next((_safe_float(r.get(k)) for k in rev_keys if _safe_float(r.get(k)) is not None), None)
        rev_ps = _safe_float(r.get("MainincomePS"))
        if rev_v is not None and rev_ps is not None and rev_v > 0 and rev_ps >= 0.02:
            sh_r = (rev_v / rev_ps) * mult_between
            if sh_r > 1e5:
                ref_sh_tuple = (sh_r, r["_filed"], "Rev_div_MainincomePS")
                break
    if ref_sh_tuple is None:
        for r in reversed(eligible_inc):
            mult_between = 1.0
            for sd, ratio in splits_by_date.items():
                if r["_pe"] < sd <= filed_date and ratio > 0:
                    mult_between *= ratio
            ni_v = next((_safe_float(r.get(k)) for k in ni_keys if _safe_float(r.get(k)) is not None), None)
            eps = _safe_float(r.get("BasicEPS"))
            if ni_v is not None and eps is not None and ni_v > 0 and eps >= 0.05:
                sh_n = (ni_v / eps) * mult_between
                if sh_n > 1e5:
                    ref_sh_tuple = (sh_n, r["_filed"], "NI_div_BasicEPS")
                    break

    sh_eps_tuple: Optional[tuple[float, str, str]] = None
    for r in reversed(eligible_inc):
        mult_between = 1.0
        for sd, ratio in splits_by_date.items():
            if r["_pe"] < sd <= filed_date and ratio > 0:
                mult_between *= ratio
        ni_v = next((_safe_float(r.get(k)) for k in ni_keys if _safe_float(r.get(k)) is not None), None)
        eps = _safe_float(r.get("BasicEPS"))
        if ni_v is not None and eps is not None and ni_v > 0 and eps > 1e-4:
            sh_cand = (ni_v / eps) * mult_between
            if sh_cand > 1e5:
                if ref_sh_tuple is not None:
                    if eps >= 0.05 or (0.65 * ref_sh_tuple[0] <= sh_cand <= 1.55 * ref_sh_tuple[0]):
                        sh_eps_tuple = (sh_cand, r["_filed"], "NI_div_BasicEPS")
                        break
                elif eps >= 0.01:
                    sh_eps_tuple = (sh_cand, r["_filed"], "NI_div_BasicEPS")
                    break
        rev_v = next((_safe_float(r.get(k)) for k in rev_keys if _safe_float(r.get(k)) is not None), None)
        rev_ps = _safe_float(r.get("MainincomePS"))
        if rev_v is not None and rev_ps is not None and rev_v > 0 and rev_ps >= 0.02:
            sh_r = (rev_v / rev_ps) * mult_between
            if sh_r > 1e5:
                sh_eps_tuple = (sh_r, r["_filed"], "Rev_div_MainincomePS")
                break
    if sh_eps_tuple is None and ref_sh_tuple is not None:
        sh_eps_tuple = ref_sh_tuple

    if market == "cn":
        for b in reversed(eligible_bal):
            pic = _safe_float(b.get("PaidInCapital"))
            if pic is not None and pic > 1e5:
                # Adjust forward only if a split/bonus-share occurred between b["_pe"] and filed_date
                mult_between = 1.0
                for sd, ratio in splits_by_date.items():
                    if b["_pe"] < sd <= filed_date and ratio > 0:
                        mult_between *= ratio
                sh_pic = pic * mult_between
                # Override PaidInCapital when par value != 1.00 RMB (e.g. > 2.5x divergence vs NI / BasicEPS)
                if sh_eps_tuple is not None and sh_eps_tuple[0] > 2.5 * sh_pic:
                    return sh_eps_tuple
                return sh_pic, b["_filed"], "PaidInCapital"

    if sh_eps_tuple is not None:
        return sh_eps_tuple
    return 0.0, cur_inc["_filed"], "missing"


def extract_cn_hk_checkpoints(
    *,
    market: str,
    westock_tables: dict[str, list[dict[str, Any]]],
    cn10y_pts: list[tuple[str, float]],
    yahoo_divs: list[tuple[str, float]],
    splits_by_date: dict[str, float],
    start_date: str,
    end_date: str,
    filings_per_year: int = 4,
    hithink_tables: Optional[dict[str, list[dict[str, Any]]]] = None,
) -> list[dict[str, Any]]:
    """Build strictly point-in-time filing checkpoints from westock CN/HK tables (+ optional CN HiThink CapEx/Interest)."""
    if market not in ("cn", "hk"):
        raise ValueError(f"Unsupported CN/HK market: {market!r}")
    inc_all = _normalize_rows(westock_tables.get("income") or [])
    bal_all = _normalize_rows(westock_tables.get("balance") or [])
    cf_all = _normalize_rows(westock_tables.get("cashflow") or [])

    # Strict PIT: HiThink values are attached ONLY by _pe onto westock rows that already passed _filed <= filed_date.
    ht_cap_by_pe: dict[str, float] = {}
    ht_int_by_pe: dict[str, float] = {}
    if hithink_tables:
        for r in hithink_tables.get("cashflow") or []:
            if not isinstance(r, dict):
                continue
            pe = _parse_iso_date(r.get("_date") or r.get("date"))
            cv = _safe_float(r.get("CapEx"))
            if pe and cv is not None:
                ht_cap_by_pe[pe] = abs(cv)
        for r in hithink_tables.get("income") or []:
            if not isinstance(r, dict):
                continue
            pe = _parse_iso_date(r.get("_date") or r.get("date"))
            iv = _safe_float(r.get("InterestExpense"))
            if pe and iv is not None:
                ht_int_by_pe[pe] = max(0.0, iv)

    ni_keys = ("NPParentCompanyOwners",) if market == "cn" else ("ProfitToShareholders",)
    ni_fb = ("NPParentCompanyOwnersTTM",) if market == "cn" else ()
    rev_keys = ("OperatingRevenue", "TotalOperatingRevenue") if market == "cn" else ("OperatingIncome",)
    rev_fb = ("OperatingRevenueTTM", "TotalOperatingRevenueTTM") if market == "cn" else ()
    op_keys = ("OperatingProfit",)
    op_fb = ("OperatingProfitTTM",) if market == "cn" else ()
    ocf_keys = ("NetOperateCashFlow",) if market == "cn" else ("CFO",)
    ocf_fb = ("NetOperateCashFlowTTM",) if market == "cn" else ()

    def _enrich_cf_row(row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        pe = out["_pe"]
        if market == "cn":
            if pe in ht_cap_by_pe:
                out["_capex"] = ht_cap_by_pe[pe]
            elif _safe_float(out.get("CapEx")) is not None:
                out["_capex"] = abs(float(_safe_float(out.get("CapEx")) or 0.0))
            elif hithink_tables is None:
                # Offline fallback when HiThink cache is omitted
                inv_cf = _safe_float(out.get("NetInvestCashFlow"))
                ocf_v = _safe_float(out.get("NetOperateCashFlow")) or 0.0
                out["_capex"] = min(abs(inv_cf), max(0.0, ocf_v)) if (inv_cf is not None and inv_cf < 0) else 0.0
            else:
                out["_capex"] = 0.0
        else:
            pur = _safe_float(out.get("Purcapitalassents"))
            if pur is not None:
                out["_capex"] = abs(pur)
            else:
                cfi = _safe_float(out.get("CFI"))
                cfo = _safe_float(out.get("CFO")) or 0.0
                out["_capex"] = min(abs(cfi), max(0.0, cfo)) if (cfi is not None and cfi < 0) else 0.0
        return out

    def _row_interest(row: dict[str, Any]) -> float:
        pe = row["_pe"]
        if market == "cn":
            if pe in ht_int_by_pe:
                return ht_int_by_pe[pe]
            fe = _safe_float(row.get("FinancialExpense"))
            return max(0.0, fe) if fe is not None else 0.0
        fc = _safe_float(row.get("FinancialCost"))
        return abs(fc) if fc is not None else 0.0

    def _sum_present(*vals: Optional[float]) -> Optional[float]:
        present = [v for v in vals if v is not None]
        return sum(present) if present else None

    def _row_gross_profit(row: dict[str, Any]) -> Optional[float]:
        if market == "cn":
            rev_v = next((_safe_float(row.get(k)) for k in rev_keys if _safe_float(row.get(k)) is not None), None)
            cost_v = _safe_float(row.get("OperatingCost"))
            if rev_v is not None and cost_v is not None:
                return rev_v - cost_v
            return _safe_float(row.get("GrossProfit"))
        gp_v = _safe_float(row.get("GrossProfit"))
        if gp_v is not None:
            return gp_v
        rev_v = next((_safe_float(row.get(k)) for k in rev_keys if _safe_float(row.get(k)) is not None), None)
        ratio_v = _safe_float(row.get("GrossIncomeRatio"))
        if rev_v is not None and ratio_v is not None:
            return rev_v * (ratio_v / 100.0)
        return None

    def _row_bs_metrics(bs_r: dict[str, Any]) -> dict[str, Optional[float]]:
        if market == "cn":
            cash_raw = _safe_float(bs_r.get("CashEquivalents")) or 0.0
            debt_raw = _safe_float(bs_r.get("InterestBearDebt")) or 0.0
            st_debt_raw = 0.0
            lt_debt_raw = debt_raw
            ca_raw = _safe_float(bs_r.get("TotalCurrentAssets")) or 0.0
            cl_raw = _safe_float(bs_r.get("TotalCurrentLiability")) or 0.0
            nca_raw = _safe_float(bs_r.get("TotalNonCurrentAssets")) or 0.0
            ncl_raw = _safe_float(bs_r.get("TotalNonCurrentLiability")) or 0.0
            liab_raw = _safe_float(bs_r.get("TotalLiability"))
            if liab_raw is None:
                liab_raw = cl_raw + ncl_raw
            eq_raw = _safe_float(bs_r.get("SEWithoutMI"))
            if eq_raw is None:
                eq_raw = _safe_float(bs_r.get("TotalShareholderEquity")) or 0.0
            assets_raw = _safe_float(bs_r.get("TotalAssets"))
            if assets_raw is None or assets_raw <= 0:
                if (ca_raw + nca_raw) > 0:
                    assets_raw = ca_raw + nca_raw
                else:
                    tot_eq_cn = _safe_float(bs_r.get("TotalShareholderEquity")) or eq_raw or 0.0
                    assets_raw = (liab_raw or 0.0) + tot_eq_cn
            gw_raw = _safe_float(bs_r.get("GoodWill"))
            if gw_raw is None:
                gw_raw = _safe_float(bs_r.get("Goodwill")) or 0.0
            intang_raw = _safe_float(bs_r.get("IntangibleAssets")) or 0.0
            lt_inv_raw = _safe_float(bs_r.get("LongtermEquityInvest")) or 0.0
            bill_acc = _safe_float(bs_r.get("BillAccReceivable"))
            rec_fin = _safe_float(bs_r.get("ReceivablesFin"))
            if bill_acc is not None:
                ar_raw: Optional[float] = bill_acc + (rec_fin or 0.0)
            else:
                ar_raw = _sum_present(
                    _safe_float(bs_r.get("AccountReceivable")),
                    _safe_float(bs_r.get("NotesReceivable")),
                    rec_fin,
                )
            inv_raw = _safe_float(bs_r.get("Inventories"))
            prepay_raw = _safe_float(bs_r.get("AdvancePayment"))
            other_rec_raw = _safe_float(bs_r.get("OtherReceivableED"))
            if other_rec_raw is None:
                other_rec_raw = _safe_float(bs_r.get("OtherReceivable"))
            fa_raw = _sum_present(
                _safe_float(bs_r.get("TotalFixedAsset")),
                _safe_float(bs_r.get("TConstruInProcess")),
            )
            contract_liab_raw = _sum_present(
                _safe_float(bs_r.get("ContractLiability")),
                _safe_float(bs_r.get("AdvanceReceipts")),
            )
        else:
            cash_raw = _safe_float(bs_r.get("Cash")) or 0.0
            ca_raw = _safe_float(bs_r.get("TotalCurrentAssets")) or 0.0
            cl_raw = _safe_float(bs_r.get("TotalCurrentLiability")) or 0.0
            nca_raw = _safe_float(bs_r.get("TotalNonCurrentAssets")) or 0.0
            ncl_raw = _safe_float(bs_r.get("TotalNonCurrentLiability")) or 0.0
            liab_raw = _safe_float(bs_r.get("TotalLiability"))
            if liab_raw is None:
                liab_raw = cl_raw + ncl_raw
            eq_raw = _safe_float(bs_r.get("SeWithoutMinority"))
            if eq_raw is None:
                eq_raw = _safe_float(bs_r.get("TotalEquity")) or 0.0
            tot_eq_raw = _safe_float(bs_r.get("TotalEquity"))
            if tot_eq_raw is None:
                tot_eq_raw = eq_raw
            assets_raw = _safe_float(bs_r.get("TotalAssets"))
            if assets_raw is None or assets_raw <= 0:
                if (ca_raw + nca_raw) > 0:
                    assets_raw = ca_raw + nca_raw
                elif liab_raw and liab_raw > 0 and tot_eq_raw and tot_eq_raw > 0:
                    assets_raw = liab_raw + tot_eq_raw
                else:
                    assets_raw = 0.0
            st_raw = _safe_float(bs_r.get("ShortTermLoan")) or 0.0
            if liab_raw and liab_raw > 0 and st_raw > liab_raw * 1.001:
                st_raw = 0.0
            lt_raw = sum(
                _safe_float(bs_r.get(k)) or 0.0
                for k in ("LongTermLoan", "BondsPayable", "LeaseLiabilities")
            )
            st_debt_raw = st_raw
            lt_debt_raw = lt_raw
            debt_raw = st_raw + lt_raw
            gw_raw = _safe_float(bs_r.get("Goodwill"))
            if gw_raw is None:
                gw_raw = _safe_float(bs_r.get("GoodWill")) or 0.0
            intang_raw = _safe_float(bs_r.get("IntangibleAssets")) or 0.0
            lt_inv_raw = 0.0
            ar_raw = _safe_float(bs_r.get("TotalAccountReceivable"))
            if ar_raw is None:
                ar_raw = _safe_float(bs_r.get("AccountReceivable"))
            inv_raw = _safe_float(bs_r.get("Inventories"))
            prepay_raw = _safe_float(bs_r.get("Prepayments"))
            other_rec_raw = _safe_float(bs_r.get("OtherReceivables"))
            fa_raw = _sum_present(
                _safe_float(bs_r.get("FixedAssets")),
                _safe_float(bs_r.get("ConstruInProcess")),
            )
            contract_liab_raw = None
        return {
            "cash_raw": cash_raw,
            "debt_raw": debt_raw,
            "st_debt_raw": st_debt_raw,
            "lt_debt_raw": lt_debt_raw,
            "ca_raw": ca_raw,
            "cl_raw": cl_raw,
            "assets_raw": float(assets_raw or 0.0),
            "liab_raw": float(liab_raw or 0.0),
            "eq_raw": float(eq_raw or 0.0),
            "gw_raw": float(gw_raw or 0.0),
            "intang_raw": float(intang_raw or 0.0),
            "lt_inv_raw": float(lt_inv_raw or 0.0),
            "ar_raw": ar_raw,
            "inv_raw": inv_raw,
            "prepay_raw": prepay_raw,
            "other_rec_raw": other_rec_raw,
            "fa_raw": fa_raw,
            "contract_liab_raw": contract_liab_raw,
        }

    # Filter candidate filing triggers inside [start_date, end_date]
    raw_triggers = [
        r for r in inc_all
        if start_date <= r["_filed"] <= end_date
        and r["_kind"] in (("FY", "H1") if filings_per_year == 2 else ("FY", "H1", "Q1", "Q3"))
    ]
    raw_triggers.sort(key=lambda r: (r["_filed"], r["_pe"]))
    min_gap = 60 if filings_per_year == 2 else 25
    triggers: list[dict[str, Any]] = []
    for r in raw_triggers:
        if triggers:
            prev_dt = date.fromisoformat(triggers[-1]["_filed"])
            cur_dt = date.fromisoformat(r["_filed"])
            if (cur_dt - prev_dt).days < min_gap:
                if r["_pe"] > triggers[-1]["_pe"]:
                    triggers[-1] = r
                continue
        triggers.append(r)

    rf_idx = 0
    rf_cur = cn10y_pts[0][1] if cn10y_pts else 0.03
    checkpoints: list[dict[str, Any]] = []

    for cur_inc in triggers:
        filed_date = cur_inc["_filed"]
        while rf_idx < len(cn10y_pts) and cn10y_pts[rf_idx][0] <= filed_date:
            rf_cur = cn10y_pts[rf_idx][1]
            rf_idx += 1

        eligible_inc = [r for r in inc_all if r["_filed"] <= filed_date]
        eligible_bal = [r for r in bal_all if r["_filed"] <= filed_date]
        eligible_cf = [_enrich_cf_row(r) for r in cf_all if r["_filed"] <= filed_date]

        ttm_ni, ni_dates = _extract_ytd_ttm(eligible_inc, cur_inc, ni_keys, ni_fb)
        ttm_rev, rev_dates = _extract_ytd_ttm(eligible_inc, cur_inc, rev_keys, rev_fb)
        ttm_op, op_dates = _extract_ytd_ttm(eligible_inc, cur_inc, op_keys, op_fb)

        # Gross profit TTM (CN: Rev - Cost with GrossProfitTTM fallback; HK: GrossProfit or Rev * GrossIncomeRatio / 100)
        gp_fb = ("GrossProfitTTM",) if market == "cn" else ()
        inc_gp_aug = [{**r, "_gp": _row_gross_profit(r)} for r in eligible_inc]
        cur_gp_aug = next((r for r in inc_gp_aug if r["_pe"] == cur_inc["_pe"]), {**cur_inc, "_gp": _row_gross_profit(cur_inc)})
        ttm_gp, gp_dates = _extract_ytd_ttm(inc_gp_aug, cur_gp_aug, ("_gp",), gp_fb)

        # Interest expense TTM strictly via _row_interest
        inc_int_aug = [{**r, "_int_exp": _row_interest(r)} for r in eligible_inc]
        cur_int_aug = next((r for r in inc_int_aug if r["_pe"] == cur_inc["_pe"]), {**cur_inc, "_int_exp": _row_interest(cur_inc)})
        ttm_int, int_dates = _extract_ytd_ttm(inc_int_aug, cur_int_aug, ("_int_exp",))

        # Cashflow TTM: use latest eligible cashflow row within 400d staleness cap
        ttm_ocf: Optional[float] = None
        ttm_capex: Optional[float] = None
        cf_dates: list[str] = []
        if eligible_cf:
            cur_cf = eligible_cf[-1]
            cf_gap = (date.fromisoformat(cur_inc["_pe"]) - date.fromisoformat(cur_cf["_pe"])).days
            if cf_gap <= 400:
                ttm_ocf, ocf_d = _extract_ytd_ttm(eligible_cf, cur_cf, ocf_keys, ocf_fb)
                ttm_capex, cap_d = _extract_ytd_ttm(eligible_cf, cur_cf, ("_capex",))
                cf_dates = list(ocf_d) + list(cap_d)
        if ttm_capex is not None:
            ttm_capex = abs(ttm_capex)
        ttm_fcf = (ttm_ocf - (ttm_capex or 0.0)) if ttm_ocf is not None else None

        bal_by_pe = {r["_pe"]: r for r in eligible_bal}
        cf_by_pe = {r["_pe"]: r for r in eligible_cf}
        fy_rows = [r for r in eligible_inc if r["_kind"] == "FY"][-10:]
        fy_history: list[dict[str, Any]] = []
        for fr in fy_rows:
            pe_fy = fr["_pe"]
            rv = next((_safe_float(fr.get(k)) for k in rev_keys if _safe_float(fr.get(k)) is not None), None)
            nv = next((_safe_float(fr.get(k)) for k in ni_keys if _safe_float(fr.get(k)) is not None), None)
            opv = next((_safe_float(fr.get(k)) for k in op_keys if _safe_float(fr.get(k)) is not None), None)
            if rv is None or nv is None:
                continue
            cf_r = cf_by_pe.get(pe_fy)
            if cf_r is not None:
                ocfv = next((_safe_float(cf_r.get(k)) for k in ocf_keys if _safe_float(cf_r.get(k)) is not None), None)
                capv = abs(float(cf_r.get("_capex") or 0.0)) if ocfv is not None else None
            else:
                ocfv = None
                capv = None
            bs_fy_m = _row_bs_metrics(bal_by_pe[pe_fy]) if pe_fy in bal_by_pe else None
            gp_fy = _row_gross_profit(fr)
            entry: dict[str, Any] = {
                "fy": int(pe_fy[:4]),
                "period_end": pe_fy,
                "filed": fr["_filed"],
                "revenue": round(rv / YI, 4),
                "operating_profit": round((opv or 0.0) / YI, 4),
                "op_reported": opv is not None,
                "gross_profit": round(gp_fy / YI, 4) if gp_fy is not None else None,
                "net_income": round(nv / YI, 4),
            }
            if ocfv is not None:
                cap_use = capv or 0.0
                entry["ocf"] = round(ocfv / YI, 4)
                entry["capex"] = round(cap_use / YI, 4)
                entry["fcf"] = round((ocfv - cap_use) / YI, 4)
            if bs_fy_m is not None:
                entry["equity"] = round(float(bs_fy_m["eq_raw"] or 0.0) / YI, 4)
                entry["total_debt"] = round(float(bs_fy_m["debt_raw"] or 0.0) / YI, 4)
                entry["broad_cash"] = round(float(bs_fy_m["cash_raw"] or 0.0) / YI, 4)
                entry["accounts_receivable"] = round(bs_fy_m["ar_raw"] / YI, 4) if bs_fy_m["ar_raw"] is not None else None
                entry["inventories"] = round(bs_fy_m["inv_raw"] / YI, 4) if bs_fy_m["inv_raw"] is not None else None
                entry["fixed_assets"] = round(bs_fy_m["fa_raw"] / YI, 4) if bs_fy_m["fa_raw"] is not None else None
            # Split-normalized FY shares strictly as of filed_date (PIT-safe, non-1-RMB-par override)
            sh_fy_raw = 0.0
            eps_fy = _safe_float(fr.get("BasicEPS"))
            cand_sh = (
                (nv / eps_fy)
                if (nv is not None and eps_fy is not None and nv > 0 and eps_fy >= 0.01 and (nv / eps_fy) > 1e5)
                else 0.0
            )
            if market == "cn" and pe_fy in bal_by_pe:
                pic_fy = _safe_float(bal_by_pe[pe_fy].get("PaidInCapital"))
                if pic_fy is not None and pic_fy > 1e5:
                    sh_fy_raw = cand_sh if (cand_sh > 2.5 * pic_fy) else pic_fy
            if sh_fy_raw <= 0.0 and cand_sh > 0.0:
                sh_fy_raw = cand_sh
            if sh_fy_raw > 0.0:
                mult_fy = 1.0
                for sd, ratio in splits_by_date.items():
                    if pe_fy < sd <= filed_date and ratio > 0:
                        mult_fy *= ratio
                entry["shares_norm"] = round((sh_fy_raw * mult_fy) / YI, 6)
            fy_history.append(entry)

        bs_row = eligible_bal[-1] if eligible_bal else {}
        if bs_row and (date.fromisoformat(cur_inc["_pe"]) - date.fromisoformat(bs_row["_pe"])).days > 400:
            bs_row = {}
        bs_end = str(bs_row.get("_pe") or "")
        bs_filed = str(bs_row.get("_filed") or filed_date)
        bm = _row_bs_metrics(bs_row)

        shares_raw, shares_filed, shares_src = _extract_unadjusted_shares(
            market, cur_inc, eligible_inc, eligible_bal, filed_date, splits_by_date
        )

        # Trailing 12M cash dividends (Yahoo split-adjusted per share -> unadjusted at filed_date * shares)
        win_start = (date.fromisoformat(filed_date) - timedelta(days=365)).isoformat()
        fut_mult = _future_split_mult(filed_date, splits_by_date)
        dps_ttm_unadj = sum(
            amt * fut_mult
            for ex_d, amt in yahoo_divs
            if win_start < ex_d <= filed_date and amt > 0
        )
        ttm_div_raw = dps_ttm_unadj * shares_raw if shares_raw > 0 else 0.0

        used_dates = [
            d for d in (*ni_dates, *rev_dates, *op_dates, *gp_dates, *int_dates, *cf_dates, bs_filed, shares_filed, cur_inc["_filed"])
            if d
        ]
        max_filed = max(used_dates) if used_dates else filed_date

        checkpoints.append({
            "filed_date": filed_date,
            "period_end": cur_inc["_pe"],
            "bs_period_end": bs_end,
            "max_filed": max_filed,
            "estimated_filed": bool(cur_inc["_est_filed"]),
            "rf_10y": round(rf_cur, 5),
            "shares_source": shares_src,
            "ttm_ni_missing": ttm_ni is None,
            "financials": {
                "ttm_net_income": round((ttm_ni or 0.0) / YI, 4),
                "ttm_revenue": round((ttm_rev or 0.0) / YI, 4),
                "ttm_operating_profit": round((ttm_op or 0.0) / YI, 4),
                "ttm_op_reported": ttm_op is not None,
                "ttm_gross_profit": round(ttm_gp / YI, 4) if ttm_gp is not None else None,
                "ttm_interest_expense": round(max(0.0, ttm_int or 0.0) / YI, 4),
                "ttm_ocf": round(ttm_ocf / YI, 4) if ttm_ocf is not None else None,
                "ttm_capex": round(ttm_capex / YI, 4) if ttm_capex is not None else None,
                "ttm_fcf": round(ttm_fcf / YI, 4) if ttm_fcf is not None else None,
                "ttm_dividends": round(max(0.0, ttm_div_raw) / YI, 4),
                "ttm_buybacks": 0.0,
                "total_shares": round(shares_raw / YI, 6),
                "cash_and_equivalents": round(float(bm["cash_raw"] or 0.0) / YI, 4),
                "short_term_investments": 0.0,
                "long_term_marketable_securities": 0.0,
                "long_term_investments": round(float(bm["lt_inv_raw"] or 0.0) / YI, 4),
                "cash_includes_st": True,
                "short_term_debt": round(float(bm["st_debt_raw"] or 0.0) / YI, 4),
                "long_term_debt": round(float(bm["lt_debt_raw"] or 0.0) / YI, 4),
                "total_debt": round(float(bm["debt_raw"] or 0.0) / YI, 4),
                "total_assets": round(float(bm["assets_raw"] or 0.0) / YI, 4),
                "total_liabilities": round(float(bm["liab_raw"] or 0.0) / YI, 4),
                "total_equity": round(float(bm["eq_raw"] or 0.0) / YI, 4),
                "goodwill": round(float(bm["gw_raw"] or 0.0) / YI, 4),
                "intangibles": round(float(bm["intang_raw"] or 0.0) / YI, 4),
                "current_assets": round(float(bm["ca_raw"] or 0.0) / YI, 4),
                "current_liabilities": round(float(bm["cl_raw"] or 0.0) / YI, 4),
                "accounts_receivable": round(bm["ar_raw"] / YI, 4) if bm["ar_raw"] is not None else None,
                "inventories": round(bm["inv_raw"] / YI, 4) if bm["inv_raw"] is not None else None,
                "prepayments": round(bm["prepay_raw"] / YI, 4) if bm["prepay_raw"] is not None else None,
                "other_receivables": round(bm["other_rec_raw"] / YI, 4) if bm["other_rec_raw"] is not None else None,
                "fixed_assets": round(bm["fa_raw"] / YI, 4) if bm["fa_raw"] is not None else None,
                "contract_liabilities": round(bm["contract_liab_raw"] / YI, 4) if bm["contract_liab_raw"] is not None else None,
            },
            "fy_history": fy_history,
        })
    return checkpoints


def merge_cn_hk_daily_bars(
    *,
    market: str,
    yahoo_rows: list[dict[str, Any]],
    splits_by_date: dict[str, float],
    tk_bars: list[dict[str, Any]],
    h00300_rows: list[dict[str, Any]],
    cn10y_pts: list[tuple[str, float]],
    cn3m_pts: Optional[list[tuple[str, float]]] = None,
    fx_pts: Optional[list[tuple[str, float]]] = None,
    end_date: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Merge Tencent unadjusted close + Yahoo TR adj_close + H00300 + CN10Y + CN3M (+ HKDCNY FX for HK)."""
    tk_map = {
        str(b["date"])[:10]: float(b.get("last") or b.get("close") or 0.0)
        for b in tk_bars
        if b.get("date")
    }
    tr_map = {r["date"]: float(r["close"]) for r in h00300_rows}
    sorted_splits = sorted(splits_by_date.items(), key=lambda x: x[0], reverse=True)
    import val_backtest

    fb_scale, splice_warn = val_backtest.calibrate_yahoo_fallback_scale(
        yahoo_rows, sorted_splits, tk_map, end_date=end_date
    )
    if splice_warn:
        warnings.warn(splice_warn, UserWarning, stacklevel=2)

    rf_idx = 0
    rf_cur = cn10y_pts[0][1] if cn10y_pts else 0.03
    cash_list = cn3m_pts or []
    cash_idx = 0
    cash_cur = cash_list[0][1] if cash_list else rf_cur
    fx_list = fx_pts or []
    fx_idx = 0
    fx_cur = fx_list[0][1] if (market == "hk" and fx_list) else 1.0
    tr_cur = None

    merged: list[dict[str, Any]] = []
    diffs: list[float] = []
    tk_hits = 0
    max_jmp = 0.0
    prev_adj = None

    for r in yahoo_rows:
        d = r["date"]
        if d > end_date:
            continue
        while rf_idx < len(cn10y_pts) and cn10y_pts[rf_idx][0] <= d:
            rf_cur = cn10y_pts[rf_idx][1]
            rf_idx += 1
        if cash_list:
            while cash_idx < len(cash_list) and cash_list[cash_idx][0] <= d:
                cash_cur = cash_list[cash_idx][1]
                cash_idx += 1
        else:
            cash_cur = rf_cur
        if market == "hk" and fx_list:
            while fx_idx < len(fx_list) and fx_list[fx_idx][0] <= d:
                fx_cur = fx_list[fx_idx][1]
                fx_idx += 1
        if d in tr_map:
            tr_cur = tr_map[d]
        if tr_cur is None:
            continue

        fut_mult = 1.0
        for sd, ratio in sorted_splits:
            if sd > d:
                fut_mult *= ratio
            else:
                break
        y_unadj = r["y_close"] * fut_mult * fb_scale
        t_px = tk_map.get(d)
        if t_px and t_px > 0:
            unadj = t_px
            tk_hits += 1
            if y_unadj > 0:
                diffs.append(abs(t_px - y_unadj) / y_unadj)
        else:
            unadj = y_unadj

        adj = r["adj_close"]
        if prev_adj and prev_adj > 0:
            jmp = abs(adj / prev_adj - 1.0)
            if jmp > max_jmp:
                max_jmp = jmp
        prev_adj = adj

        merged.append({
            "date": d,
            "unadj_close": unadj,
            "adj_close": adj,
            "split_ratio": float(splits_by_date.get(d, 1.0)),
            "rf_10y": rf_cur,
            "cash_rf": cash_cur,
            "tier2_tr": tr_cur,
            "fx_to_base": fx_cur if market == "hk" else 1.0,
        })

    diffs.sort()
    med_diff = diffs[len(diffs) // 2] if diffs else None
    audit = {
        "bars": len(merged),
        "source_hits": tk_hits,
        "median_src_vs_yahoo_unadj_diff": round(med_diff, 5) if med_diff is not None else None,
        "splits_count": len(splits_by_date),
        "max_abs_daily_tr_move": round(max_jmp, 4),
        "yahoo_fallback_scale": round(fb_scale, 6),
        "splice_warning": splice_warn,
    }
    return merged, audit
