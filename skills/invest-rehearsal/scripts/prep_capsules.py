#!/usr/bin/env python3
"""Batch time-capsule builder for invest-rehearsal (zero writes to production stores)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from schema import (  # noqa: E402
    CaseSpec,
    load_cases,
    resolve_invest_skills_root,
    resolve_prod_ir_root,
    resolve_skill_dir,
    resolve_work_root,
)

DEFAULT_CASES = SKILL_DIR / "cases" / "cases_v1.json"
DEFAULT_PROD_IR_ROOT = resolve_prod_ir_root()
DEFAULT_INVEST_SKILLS = resolve_invest_skills_root()
DATA_PIPELINE_DIR = resolve_skill_dir("data-pipeline")
BUILD_CAPSULE_SCRIPT = DATA_PIPELINE_DIR / "scripts" / "build_time_capsule.py"
VALIDATE_3R = resolve_skill_dir("3r-framework") / "scripts" / "validate_market.py"
VALIDATE_RS = resolve_skill_dir("risk-scan") / "scripts" / "validate_market.py"


def _ir_dir_name(symbol: str, market: str) -> str:
    raw = symbol.strip()
    if market == "us":
        code = raw[2:] if raw.lower().startswith("us") else raw
        return f"us{code.upper()}"
    if market == "hk":
        code = raw[2:] if raw.lower().startswith("hk") else raw
        return f"hk{code.zfill(5)}"
    return raw.lower()


def _has_annual_filing(dirs: list[Path], year: int) -> bool:
    ys = str(year)
    for d in dirs:
        if not d.is_dir():
            continue
        for f in d.iterdir():
            if not f.is_file() or f.name.startswith("."):
                continue
            low = f.name.lower()
            if ys in low and any(tag in low for tag in ("_an.", "_ar.", "10-k", "20-f", "年报", "年報")):
                return True
    return False


def _fetch_missing_filings_isolated(
    case: CaseSpec,
    as_of: str,
    *,
    prod_ir_root: Path,
    rehearsal_ir_root: Path,
    years_back: int = 3,
) -> list[dict[str, Any]]:
    """Fetch missing pre-as_of annual filings into isolated rehearsal_ir_root ONLY."""
    dir_name = _ir_dir_name(case.symbol, case.market)
    cutoff_year = int(as_of[:4])
    # Latest annual filing year likely disclosed by `as_of`.
    if case.market == "hk" and case.symbol == "hk09988":
        latest_fy = cutoff_year if int(as_of[5:7]) >= 8 else cutoff_year - 1
    else:
        latest_fy = cutoff_year - 1
    needed_years = [latest_fy - i for i in range(years_back)]
    search_dirs = [prod_ir_root / dir_name, rehearsal_ir_root / dir_name]
    missing_years = [y for y in needed_years if not _has_annual_filing(search_dirs, y)]
    missing_q1_years: list[int] = []
    if case.market == "cn" and int(as_of[5:7]) >= 5:
        for qy in (cutoff_year, cutoff_year - 1):
            has_q1 = False
            for d in search_dirs:
                if not d.is_dir():
                    continue
                for f in d.iterdir():
                    if f.is_file() and not f.name.startswith(".") and str(qy) in f.name.lower() and "q1" in f.name.lower():
                        has_q1 = True
                        break
                if has_q1:
                    break
            if not has_q1:
                missing_q1_years.append(qy)
    if not missing_years and not missing_q1_years:
        return []

    results: list[dict[str, Any]] = []
    if case.market not in ("us", "hk", "cn"):
        return results

    code = f"""
import json, sys
sys.path.insert(0, {str(DATA_PIPELINE_DIR / "scripts")!r})
from pathlib import Path
from storage.ir_materials import IrMaterialsStore
store = IrMaterialsStore(Path({str(rehearsal_ir_root)!r}))
sym = {case.symbol!r}
mkt = {case.market!r}
name = {case.name!r}
years = {missing_years!r}
q1_years = {missing_q1_years!r}
out = []
if mkt == "us":
    from providers.sec_edgar import SecEdgarProvider
    prov = SecEdgarProvider(store=store)
elif mkt == "hk":
    from providers.hkex import HkexProvider
    prov = HkexProvider(store=store)
else:
    from providers.cninfo import CninfoProvider
    prov = CninfoProvider(store=store)
for y in years:
    try:
        env = prov.fetch("filings", sym, kind="report", year=y, name=name)
        out.append({{"year": y, "kind": "report", "ok": True, "path": str((env.data or {{}}).get("path") or ""), "provider": env.provider}})
    except Exception as exc:
        out.append({{"year": y, "kind": "report", "ok": False, "error": f"{{type(exc).__name__}}: {{exc}}"}})
if mkt == "cn":
    for qy in q1_years:
        try:
            env = prov.fetch("filings", sym, kind="quarterly", year=qy, quarter="Q1", name=name)
            out.append({{"year": qy, "kind": "q1", "ok": True, "path": str((env.data or {{}}).get("path") or ""), "provider": env.provider}})
        except Exception as exc:
            out.append({{"year": qy, "kind": "q1", "ok": False, "error": f"{{type(exc).__name__}}: {{exc}}"}})
print(json.dumps(out, ensure_ascii=False))
"""
    proc = subprocess.run(
        ["uv", "run", "--project", str(DATA_PIPELINE_DIR), "python", "-c", code],
        capture_output=True,
        text=True,
        timeout=240,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            loaded = json.loads(proc.stdout.strip().splitlines()[-1])
            if isinstance(loaded, list):
                return loaded
        except ValueError:
            pass
    return [{"ok": False, "years": missing_years, "error": (proc.stderr or proc.stdout).strip()[:400]}]


def _build_readonly_merged_ir_root(
    dir_name: str,
    *,
    prod_ir_root: Path,
    rehearsal_ir_root: Path,
    merged_root: Path,
) -> Path:
    """Create a symlink-only view merging prod_ir_root + rehearsal_ir_root (zero writes to prod)."""
    dst_dir = merged_root / dir_name
    if dst_dir.exists():
        for entry in list(dst_dir.rglob("*")):
            if entry.is_symlink() or entry.is_file():
                entry.unlink(missing_ok=True)
    dst_dir.mkdir(parents=True, exist_ok=True)

    for src_root in (prod_ir_root, rehearsal_ir_root):
        src_dir = src_root / dir_name
        if not src_dir.is_dir():
            continue
        for entry in sorted(src_dir.rglob("*")):
            if not entry.is_file():
                continue
            rel = entry.relative_to(src_dir)
            if any(part.startswith(".") for part in rel.parts):
                continue
            link_path = dst_dir / rel
            link_path.parent.mkdir(parents=True, exist_ok=True)
            if link_path.is_symlink() or link_path.exists():
                link_path.unlink(missing_ok=True)
            os.symlink(entry.resolve(), link_path)
    return merged_root


def _run_validator(script: Path, bundle_path: Path) -> dict[str, Any]:
    proc = subprocess.run([sys.executable, str(script), str(bundle_path)], capture_output=True, text=True)
    out = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
    summary_line = ""
    for line in out.splitlines():
        if line.startswith("=="):
            summary_line = line
            break
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "summary": summary_line or out[:240],
    }


def _fetch_us_10q_filings_isolated(
    case: CaseSpec,
    as_of: str,
    *,
    prod_ir_root: Path,
    rehearsal_ir_root: Path,
    lookback_months: int = 15,
) -> list[dict[str, Any]]:
    """Fetch strictly pre-as_of US 10-Q filings into isolated rehearsal_ir_root ONLY."""
    if case.market != "us":
        return []
    dir_name = _ir_dir_name(case.symbol, case.market)
    cutoff = date.fromisoformat(as_of)
    start_d = (cutoff.replace(day=1) - __import__("datetime").timedelta(days=int(lookback_months * 30.5))).isoformat()
    search_dirs = [prod_ir_root / dir_name, rehearsal_ir_root / dir_name]
    existing_stamps: set[str] = set()
    for d in search_dirs:
        if not d.is_dir():
            continue
        for f in d.iterdir():
            if f.is_file() and f.name.lower().endswith(("_10q.html", "_10q.txt")):
                parts = f.name.split("_")
                for pt in parts:
                    if len(pt) == 10 and pt[4] == "-" and pt[7] == "-":
                        existing_stamps.add(pt)

    code = f"""
import json, re, sys
sys.path.insert(0, {str(DATA_PIPELINE_DIR / "scripts")!r})
from pathlib import Path
from core.http_client import http_get_bytes
from core.symbols import bare_code, canonical_symbol
from providers.sec_edgar import SecEdgarProvider, MIN_SIZE_10Q, _check_html_integrity
from storage.ir_materials import IrMaterialsStore

store = IrMaterialsStore(Path({str(rehearsal_ir_root)!r}))
prov = SecEdgarProvider(store=store)
canon = canonical_symbol({case.symbol!r})
ticker = bare_code(canon)
name = re.sub(r'[\\\\/:*?"<>|]+', '_', {case.name!r}).strip() or ticker
cik = prov._lookup_cik(ticker)
if not cik:
    raise RuntimeError(f"CIK not found for {{ticker}}")
rows = prov._listing(cik, ("10-Q", "10-Q/A"))
as_of = {as_of!r}
start_d = {start_d!r}
existing = set({sorted(existing_stamps)!r})
comp_dir = store.company_dir(canon)
comp_dir.mkdir(parents=True, exist_ok=True)
out = []
for fdate, acc, doc, rdate, frm in rows:
    stamp = rdate or fdate
    if not fdate or fdate > as_of or not stamp or stamp < start_d:
        continue
    if stamp in existing:
        out.append({{"kind": "10-Q", "report_date": rdate, "filing_date": fdate, "ok": True, "reused": True}})
        continue
    acc_nodash = acc.replace("-", "")
    url = f"https://www.sec.gov/Archives/edgar/data/{{int(cik)}}/{{acc_nodash}}/{{doc}}"
    html_path = comp_dir / f"{{ticker}}_{{name}}_{{stamp}}_10q.html"
    txt_path = html_path.with_suffix(".txt")
    try:
        raw = http_get_bytes(url, headers=prov._headers(), timeout=180.0, use_proxy=bool(prov.config.proxy), proxy=prov.config.proxy)
        if not _check_html_integrity(raw, min_size=MIN_SIZE_10Q):
            raise RuntimeError(f"integrity check failed size={{len(raw)}}")
        html_path.write_bytes(raw)
        prov._ensure_clean_txt(html_path, txt_path)
        existing.add(stamp)
        out.append({{"kind": frm, "report_date": rdate, "filing_date": fdate, "ok": True, "path": str(txt_path), "url": url}})
    except Exception as exc:
        out.append({{"kind": frm, "report_date": rdate, "filing_date": fdate, "ok": False, "error": f"{{type(exc).__name__}}: {{exc}}"}})
print(json.dumps(out, ensure_ascii=False))
"""
    proc = subprocess.run(
        ["uv", "run", "--project", str(DATA_PIPELINE_DIR), "python", "-c", code],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            loaded = json.loads(proc.stdout.strip().splitlines()[-1])
            if isinstance(loaded, list):
                return loaded
        except ValueError:
            pass
    return [{"ok": False, "kind": "10-Q", "error": (proc.stderr or proc.stdout).strip()[-400:]}]


def _fetch_us_exhibit13_isolated(
    case: CaseSpec,
    as_of: str,
    *,
    prod_ir_root: Path,
    rehearsal_ir_root: Path,
) -> list[dict[str, Any]]:
    """Detect US 10-K files incorporating Exhibit 13 (Annual Report) by reference and fetch into rehearsal_ir."""
    if case.market != "us":
        return []
    dir_name = _ir_dir_name(case.symbol, case.market)
    search_dirs = [prod_ir_root / dir_name, rehearsal_ir_root / dir_name]
    cutoff_yr = int(as_of[:4])
    needs_years: list[int] = []
    existing_ex13: set[int] = set()
    for d in search_dirs:
        if not d.is_dir():
            continue
        for f in d.iterdir():
            if not f.is_file() or f.name.startswith("."):
                continue
            low = f.name.lower()
            if "ex13" in low and low.endswith(".txt"):
                for y in range(cutoff_yr - 5, cutoff_yr + 1):
                    if f"_{y}_" in low:
                        existing_ex13.add(y)
    for d in search_dirs:
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*_an.txt")):
            low = f.name.lower()
            yr = None
            for y in range(cutoff_yr - 4, cutoff_yr + 1):
                if f"_{y}_" in low:
                    yr = y
                    break
            if yr is None or yr in existing_ex13 or yr in needs_years:
                continue
            txt = f.read_text(encoding="utf-8", errors="ignore")
            if ("incorporated by reference" in txt.lower()) and ("annual report to stockholders" in txt.lower()):
                needs_years.append(yr)
    if not needs_years:
        return []

    code = f"""
import json, re, sys, time
sys.path.insert(0, {str(DATA_PIPELINE_SCRIPTS_DIR := DATA_PIPELINE_DIR / "scripts")!r})
from pathlib import Path
from core.http_client import http_get, http_get_bytes
from core.symbols import bare_code, canonical_symbol
from providers.sec_edgar import SecEdgarProvider
from storage.ir_materials import IrMaterialsStore

store = IrMaterialsStore(Path({str(rehearsal_ir_root)!r}))
prov = SecEdgarProvider(store=store)
pkw = {{"use_proxy": bool(prov.config.proxy), "proxy": prov.config.proxy}}
canon = canonical_symbol({case.symbol!r})
ticker = bare_code(canon)
name = re.sub(r'[\\\\/:*?"<>|]+', '_', {case.name!r}).strip() or ticker
cik = prov._lookup_cik(ticker)
if not cik:
    raise RuntimeError(f"CIK not found for {{ticker}}")
rows = prov._listing(cik, ("10-K", "10-K/A"))
as_of = {as_of!r}
needs = set({sorted(needs_years)!r})
comp_dir = store.company_dir(canon)
comp_dir.mkdir(parents=True, exist_ok=True)
out = []
done_years = set()
for fdate, acc, doc, rdate, frm in rows:
    if frm != "10-K" or not fdate or fdate > as_of:
        continue
    fy = int((rdate or fdate)[:4])
    if fy not in needs or fy in done_years:
        continue
    done_years.add(fy)
    acc_nodash = acc.replace("-", "")
    idx_url = f"https://www.sec.gov/Archives/edgar/data/{{int(cik)}}/{{acc_nodash}}/index.json"
    try:
        time.sleep(0.25)
        idx_obj = json.loads(http_get(idx_url, headers=prov._headers(), timeout=30.0, **pkw))
        items = (idx_obj.get("directory") or {{}}).get("item") or []
        cands = [
            it for it in items
            if re.search(r"ex[-_.]?13", str(it.get("name") or ""), re.I)
            and str(it.get("name") or "").lower().endswith((".htm", ".html"))
        ]
        if not cands:
            out.append({{"year": fy, "kind": "ex13", "ok": False, "error": "no_ex13_in_index"}})
            continue
        cands.sort(key=lambda x: int(x.get("size") or 0), reverse=True)
        ex_name = str(cands[0]["name"])
        ex_url = f"https://www.sec.gov/Archives/edgar/data/{{int(cik)}}/{{acc_nodash}}/{{ex_name}}"
        html_path = comp_dir / f"{{ticker}}_{{name}}_{{fy}}_{{fdate}}_annual_ex13.html"
        txt_path = html_path.with_suffix(".txt")
        time.sleep(0.25)
        raw = http_get_bytes(ex_url, headers=prov._headers(), timeout=180.0, **pkw)
        if len(raw) < 50_000:
            raise RuntimeError(f"ex13 too small: {{len(raw)}}")
        html_path.write_bytes(raw)
        prov._ensure_clean_txt(html_path, txt_path)
        out.append({{"year": fy, "filing_date": fdate, "kind": "ex13", "ok": True, "size_html": len(raw), "size_txt": txt_path.stat().st_size, "path": str(txt_path), "url": ex_url}})
    except Exception as exc:
        out.append({{"year": fy, "filing_date": fdate, "kind": "ex13", "ok": False, "error": f"{{type(exc).__name__}}: {{exc}}"}})
print(json.dumps(out, ensure_ascii=False))
"""
    proc = subprocess.run(
        ["uv", "run", "--project", str(DATA_PIPELINE_DIR), "python", "-c", code],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            loaded = json.loads(proc.stdout.strip().splitlines()[-1])
            if isinstance(loaded, list):
                return loaded
        except ValueError:
            pass
    return [{"ok": False, "kind": "ex13", "error": (proc.stderr or proc.stdout).strip()[-400:]}]


def _prepare_peer_bundles(
    peer_symbols: list[str],
    *,
    as_of: str,
    work_root: Path,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Build strictly time-locked XBRL+kline mini-bundles for peer comparison (zero prod writes)."""
    empty_ir = work_root / "_empty_peer_ir"
    empty_ir.mkdir(parents=True, exist_ok=True)
    bundle_paths: list[str] = []
    peer_logs: list[dict[str, Any]] = []
    for psym in peer_symbols:
        out_dir = work_root / "peers" / psym / as_of
        bpath = out_dir / "bundle.json"
        if bpath.is_file():
            try:
                bobj = json.loads(bpath.read_text(encoding="utf-8"))
                b_as_of = str((bobj.get("meta") or {}).get("as_of") or "")[:10]
                if b_as_of == as_of:
                    bundle_paths.append(str(bpath))
                    peer_logs.append({"symbol": psym, "ok": True, "reused": True, "bundle_path": str(bpath)})
                    continue
            except Exception:
                pass
        cmd = [
            "uv", "run", "--project", str(DATA_PIPELINE_DIR), "python",
            str(BUILD_CAPSULE_SCRIPT), psym, "--as-of", as_of,
            "--ir-root", str(empty_ir), "--out-dir", str(out_dir), "--json",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if proc.returncode == 0 and bpath.is_file():
            try:
                bobj = json.loads(bpath.read_text(encoding="utf-8"))
                b_as_of = str((bobj.get("meta") or {}).get("as_of") or "")[:10]
                ok = b_as_of == as_of
                if ok:
                    bundle_paths.append(str(bpath))
                peer_logs.append({"symbol": psym, "ok": ok, "as_of": b_as_of, "bundle_path": str(bpath)})
            except Exception as exc:
                peer_logs.append({"symbol": psym, "ok": False, "error": str(exc)})
        else:
            peer_logs.append({"symbol": psym, "ok": False, "error": (proc.stderr or proc.stdout).strip()[-300:]})
    return bundle_paths, peer_logs


def _post_pack_zero_leak_scan(
    case: CaseSpec,
    *,
    as_of: str,
    ir_out_dir: Path,
    peer_bundle_paths: list[str],
) -> dict[str, Any]:
    """Deterministic post-pack check verifying zero audit leaks, zero future dates, zero forbidden regex hits."""
    import re as _re

    iso_re = _re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
    forb_re = _re.compile(case.effective_forbidden_regex(as_of))
    issues: list[str] = []
    files_scanned = 0
    if ir_out_dir.is_dir():
        for p in sorted(ir_out_dir.rglob("*")):
            if not p.is_file():
                continue
            files_scanned += 1
            if "spoiler_audit" in p.name.lower():
                issues.append(f"AUDIT_LEAK_IN_BOX:{p.name}")
            if "_10q" not in p.name.lower():
                for d in iso_re.findall(p.name):
                    if d > as_of:
                        issues.append(f"FUTURE_FILENAME_DATE:{p.name}:{d}")
            if p.name.endswith("_historical_intel.md") or p.name.endswith("_governance_proxy.md"):
                txt = p.read_text(encoding="utf-8", errors="ignore")
                for idx, ln in enumerate(txt.splitlines(), 1):
                    if ln.startswith("> ") or ln.startswith("# "):
                        continue
                    m = forb_re.search(ln)
                    if m:
                        issues.append(f"FORBIDDEN_HIT:{p.name}:L{idx}:{m.group(0)}")
    for pb in peer_bundle_paths:
        bp = Path(pb)
        if not bp.is_file():
            issues.append(f"MISSING_PEER_BUNDLE:{pb}")
            continue
        bobj = json.loads(bp.read_text(encoding="utf-8"))
        bas = str((bobj.get("meta") or {}).get("as_of") or "")[:10]
        if bas > as_of:
            issues.append(f"PEER_FUTURE_AS_OF:{pb}:{bas}")
    return {"ok": len(issues) == 0, "files_scanned": files_scanned, "issues": issues}


def prepare_date_capsule(
    case: CaseSpec,
    *,
    as_of: str,
    work_root: Path,
    prod_ir_root: Path = DEFAULT_PROD_IR_ROOT,
    fetch_missing: bool = False,
    fetch_quarterly: bool = False,
    enrich: bool = False,
    force_enrich: bool = False,
    with_peers: bool = False,
    cases_path: Path = DEFAULT_CASES,
) -> dict[str, Any]:
    """Build an isolated time capsule for any explicit `as_of` date (supports quarterly watch steps)."""
    rehearsal_ir = work_root / "rehearsal_ir"
    out_dir = work_root / "capsules" / case.case_id / as_of
    dir_name = _ir_dir_name(case.symbol, case.market)

    fetch_log: list[dict[str, Any]] = []
    if fetch_missing:
        fetch_log.extend(
            _fetch_missing_filings_isolated(
                case, as_of, prod_ir_root=prod_ir_root, rehearsal_ir_root=rehearsal_ir
            )
        )
        if case.market == "us":
            fetch_log.extend(
                _fetch_us_exhibit13_isolated(
                    case, as_of, prod_ir_root=prod_ir_root, rehearsal_ir_root=rehearsal_ir
                )
            )
    if fetch_quarterly and case.market == "us":
        fetch_log.extend(
            _fetch_us_10q_filings_isolated(
                case, as_of, prod_ir_root=prod_ir_root, rehearsal_ir_root=rehearsal_ir
            )
        )

    enrich_log: dict[str, Any] = {}
    if enrich:
        enrich_script = SCRIPTS_DIR / "enrich_capsule.py"
        ecmd = [
            "uv", "run", "--project", str(DATA_PIPELINE_DIR), "python", str(enrich_script),
            "--cases", str(cases_path), "--case", case.case_id, "--as-of", as_of, "--work-root", str(work_root),
        ]
        if force_enrich:
            ecmd.append("--force")
        ep = subprocess.run(ecmd, capture_output=True, text=True, timeout=420)
        if ep.returncode == 0 and ep.stdout.strip():
            try:
                enrich_log = json.loads(ep.stdout.strip().splitlines()[-1])
            except ValueError:
                enrich_log = {"ok": False, "raw": ep.stdout.strip()[-400:]}
        else:
            enrich_log = {"ok": False, "error": (ep.stderr or ep.stdout).strip()[-400:]}

    with tempfile.TemporaryDirectory(prefix="rehearsal_merged_ir_") as tmp_merged:
        src_ir = _build_readonly_merged_ir_root(
            dir_name,
            prod_ir_root=prod_ir_root,
            rehearsal_ir_root=rehearsal_ir,
            merged_root=Path(tmp_merged),
        )

        cmd = [
            "uv",
            "run",
            "--project",
            str(DATA_PIPELINE_DIR),
            "python",
            str(BUILD_CAPSULE_SCRIPT),
            case.symbol,
            "--as-of",
            as_of,
            "--ir-root",
            str(src_ir),
            "--out-dir",
            str(out_dir),
            "--json",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        return {
            "case_id": case.case_id,
            "symbol": case.symbol,
            "name": case.name,
            "market": case.market,
            "split": case.split,
            "as_of": as_of,
            "ok": False,
            "error": (proc.stderr or proc.stdout).strip()[-800:],
            "fetch_log": fetch_log,
        }

    meta_text = proc.stdout.strip()
    meta: dict[str, Any] = {}
    if meta_text:
        idx = meta_text.find("{")
        if idx >= 0:
            try:
                meta = json.loads(meta_text[idx:])
            except ValueError:
                pass
    bundle_path = Path(meta.get("bundle_path") or (out_dir / "bundle.json"))
    val_3r = _run_validator(VALIDATE_3R, bundle_path)
    val_rs = _run_validator(VALIDATE_RS, bundle_path)

    peer_bundles: list[str] = []
    peer_logs: list[dict[str, Any]] = []
    if with_peers and case.peer_symbols:
        peer_bundles, peer_logs = _prepare_peer_bundles(
            case.peer_symbols, as_of=as_of, work_root=work_root
        )

    ir_out_dir = out_dir / "ir_materials"
    leak_scan = _post_pack_zero_leak_scan(
        case,
        as_of=as_of,
        ir_out_dir=ir_out_dir / dir_name,
        peer_bundle_paths=peer_bundles,
    )
    audit_path = work_root / "audit" / case.case_id / f"{as_of}_spoiler_audit.md"
    if audit_path.is_file():
        prev_a = audit_path.read_text(encoding="utf-8")
        marker = "\n## 4. 封盒后零剧透复检"
        if marker in prev_a:
            prev_a = prev_a.split(marker, 1)[0]
        audit_path.write_text(
            prev_a.rstrip()
            + f"{marker}\n"
            + f"- 复检状态：{'PASS' if leak_scan['ok'] else 'FAIL'}（扫描文件 {leak_scan['files_scanned']} 个，问题 {len(leak_scan['issues'])} 条）\n"
            + ("".join(f"- 问题：`{x}`\n" for x in leak_scan["issues"]) if leak_scan["issues"] else "- 零未来日期、零禁用词、零审计单混入盒内、同行时间锁全部一致。\n"),
            encoding="utf-8",
        )

    peer_bundles_rel: list[str] = []
    wr_resolved = work_root.resolve()
    for pb in peer_bundles:
        pb_p = Path(pb).resolve()
        try:
            peer_bundles_rel.append(pb_p.relative_to(wr_resolved).as_posix())
        except ValueError:
            pass

    cap_meta = {
        "case_id": case.case_id,
        "symbol": case.symbol,
        "as_of": as_of,
        "bundle_path": str(bundle_path),
        "manifest_path": str(out_dir / "manifest.json"),
        "ir_root": str(ir_out_dir),
        "peer_bundles": peer_bundles,
        "peer_bundles_rel": peer_bundles_rel,
        "peer_logs": peer_logs,
        "audit_report_path": str(audit_path) if audit_path.is_file() else "",
        "post_pack_leak_scan": leak_scan,
        "copied_materials": meta.get("copied_materials") or [],
    }
    (out_dir / "capsule_meta.json").write_text(
        json.dumps(cap_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    return {
        "case_id": case.case_id,
        "symbol": case.symbol,
        "name": case.name,
        "market": case.market,
        "split": case.split,
        "as_of": as_of,
        "ok": bool(bundle_path.is_file() and val_3r["ok"] and val_rs["ok"] and leak_scan["ok"]),
        "data_through": meta.get("data_through"),
        "report_currency": meta.get("report_currency"),
        "quote_currency": meta.get("quote_currency"),
        "fx_rate": meta.get("fx_rate"),
        "fx_date": meta.get("fx_date"),
        "years_available": meta.get("years_available"),
        "l1_extracted_fields_count": meta.get("l1_extracted_fields_count"),
        "close_points": meta.get("close_points"),
        "pe_ttm_points": meta.get("pe_ttm_points"),
        "copied_materials_count": meta.get("copied_materials_count"),
        "peer_bundles": peer_bundles,
        "peer_logs": peer_logs,
        "post_pack_leak_scan": leak_scan,
        "audit_report_path": str(audit_path) if audit_path.is_file() else "",
        "bundle_path": str(bundle_path),
        "manifest_path": str(out_dir / "manifest.json"),
        "ir_root": str(ir_out_dir),
        "validate_3r": val_3r,
        "validate_risk_scan": val_rs,
        "fetch_log": fetch_log,
        "enrich_log": enrich_log,
    }


def prepare_case_capsule(
    case: CaseSpec,
    *,
    step_idx: int = 0,
    work_root: Path,
    prod_ir_root: Path = DEFAULT_PROD_IR_ROOT,
    fetch_missing: bool = False,
    fetch_quarterly: bool = False,
    enrich: bool = False,
    force_enrich: bool = False,
    with_peers: bool = False,
    cases_path: Path = DEFAULT_CASES,
) -> dict[str, Any]:
    if step_idx < 0 or step_idx >= len(case.observation_dates):
        return {"case_id": case.case_id, "ok": False, "error": f"step_idx {step_idx} 越界"}
    return prepare_date_capsule(
        case,
        as_of=case.observation_dates[step_idx],
        work_root=work_root,
        prod_ir_root=prod_ir_root,
        fetch_missing=fetch_missing,
        fetch_quarterly=fetch_quarterly,
        enrich=enrich,
        force_enrich=force_enrich,
        with_peers=with_peers,
        cases_path=cases_path,
    )


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Prepare isolated time capsules for invest-rehearsal.")
    ap.add_argument("--cases", default=str(DEFAULT_CASES))
    ap.add_argument("--split", choices=("train", "holdout", "all"), default="all")
    ap.add_argument("--case", default="", help="Single case_id filter")
    ap.add_argument("--step", type=int, default=0, choices=(0, 1, 2))
    ap.add_argument("--as-of", default="", help="Explicit as-of date YYYY-MM-DD (overrides --step for quarterly capsules)")
    ap.add_argument("--work-root", default="")
    ap.add_argument("--prod-ir-root", default=str(DEFAULT_PROD_IR_ROOT))
    ap.add_argument("--fetch-missing", action="store_true")
    ap.add_argument("--fetch-quarterly", action="store_true", help="Fetch strictly pre-as_of US 10-Q filings into rehearsal_ir")
    ap.add_argument("--enrich", action="store_true", help="Enrich isolated rehearsal_ir with time-locked transcripts, L1 announcements, governance proxy, and RSS intel")
    ap.add_argument("--force-enrich", action="store_true", help="Re-run enricher overwriting cached governance/intel files")
    ap.add_argument("--with-peers", action="store_true", help="Build time-locked peer mini-bundles from case.peer_symbols")
    ap.add_argument("--no-peers", action="store_true", help="Disable automatic peer bundle building")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    work_root = resolve_work_root(args.work_root or None)
    work_root.mkdir(parents=True, exist_ok=True)
    cases = load_cases(args.cases)
    if args.case:
        cases = [c for c in cases if c.case_id == args.case]
    elif args.split != "all":
        cases = [c for c in cases if c.split == args.split]

    if args.as_of:
        rows = [
            prepare_date_capsule(
                c,
                as_of=args.as_of,
                work_root=work_root,
                prod_ir_root=Path(args.prod_ir_root),
                fetch_missing=args.fetch_missing,
                fetch_quarterly=args.fetch_quarterly,
                enrich=args.enrich,
                force_enrich=args.force_enrich,
                with_peers=(args.with_peers or (bool(c.peer_symbols) and not args.no_peers)),
                cases_path=Path(args.cases),
            )
            for c in cases
        ]
    else:
        rows = [
            prepare_case_capsule(
                c,
                step_idx=args.step,
                work_root=work_root,
                prod_ir_root=Path(args.prod_ir_root),
                fetch_missing=args.fetch_missing,
                fetch_quarterly=args.fetch_quarterly,
                enrich=args.enrich,
                force_enrich=args.force_enrich,
                with_peers=(args.with_peers or (bool(c.peer_symbols) and not args.no_peers)),
                cases_path=Path(args.cases),
            )
            for c in cases
        ]
    report = {
        "generated_date": str(date.today()),
        "step": args.step,
        "work_root": str(work_root),
        "total": len(rows),
        "ok_count": sum(1 for r in rows if r.get("ok")),
        "rows": rows,
    }
    out_file = work_root / f"readiness_step{args.step}.json"
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for r in rows:
            print(
                f"{'OK' if r.get('ok') else 'FAIL':4s} {r['case_id']:15s} {r['market']} {r['split']:7s} "
                f"as_of={r['as_of']} through={r.get('data_through')} fy={r.get('years_available')} "
                f"mats={r.get('copied_materials_count')} 3r={r.get('validate_3r', {}).get('ok')} "
                f"rs={r.get('validate_risk_scan', {}).get('ok')}"
            )
    return 0 if report["ok_count"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
