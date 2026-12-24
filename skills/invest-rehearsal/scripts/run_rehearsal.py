#!/usr/bin/env python3
"""Dynamic 1-3 year observation runner for invest-rehearsal over real GeminiDock."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from eval_rehearsal import audit_integrity_from_gd, parse_rehearsal_reports, scan_time_leakage  # noqa: E402
from schema import CaseSpec, load_cases, resolve_ai_desk_url, resolve_work_root  # noqa: E402

DEFAULT_CASES = SKILL_DIR / "cases" / "cases_v1.json"


def resolve_geminidock_bin() -> str:
    env_bin = os.environ.get("GEMINIDOCK_BIN", "").strip()
    if env_bin:
        return env_bin
    found = shutil.which("geminidock")
    if found:
        return found
    cand = Path.home() / "workspace" / "gemini-dock" / "bin" / "geminidock"
    return str(cand)


GEMINIDOCK_BIN = Path(resolve_geminidock_bin())


def _ai_desk_http(
    method: str,
    url: str,
    body: Optional[dict[str, Any]] = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json; charset=utf-8"} if data is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_txt = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"AI Desk HTTP {exc.code} ({method} {url}): {err_txt[:300]}") from exc


def _resolve_transport(transport: str, *, dry_run: bool) -> str:
    if transport != "auto":
        return transport
    if dry_run and not Path("/.dockerenv").exists() and GEMINIDOCK_BIN.is_file():
        return "cli"
    return "ai-desk"


def _resolve_peer_bundles(case: CaseSpec, as_of: str, cap_dir: Path, work_root: Path) -> list[str]:
    resolved: list[str] = []
    seen: set[str] = set()

    def _add(cand: Path) -> None:
        if cand.is_file():
            s = str(cand)
            if s not in seen:
                seen.add(s)
                resolved.append(s)

    cap_meta_path = cap_dir / "capsule_meta.json"
    cmeta: dict[str, Any] = {}
    if cap_meta_path.is_file():
        try:
            loaded = json.loads(cap_meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cmeta = loaded
        except Exception:
            cmeta = {}

    for rel in cmeta.get("peer_bundles_rel") or []:
        rel_s = str(rel or "").strip().lstrip("/")
        if rel_s:
            _add(work_root / rel_s)

    for pb in cmeta.get("peer_bundles") or []:
        pb_s = str(pb or "").strip()
        if not pb_s:
            continue
        pb_norm = pb_s.replace("\\", "/")
        if "/peers/" in pb_norm:
            suffix = pb_norm.split("/peers/", 1)[1].lstrip("/")
            if suffix:
                relocated = work_root / "peers" / suffix
                if relocated.is_file():
                    _add(relocated)
                    continue
        _add(Path(pb_s))

    if not resolved and case.peer_symbols:
        for psym in case.peer_symbols:
            clean_sym = str(psym or "").strip()
            if clean_sym:
                _add(work_root / "peers" / clean_sym / as_of / "bundle.json")

    return resolved


def _run_via_ai_desk(
    *,
    case: CaseSpec,
    as_of: str,
    steps: list[str],
    gd_case_id: str,
    bundle_path: Path,
    manifest_path: Path,
    ir_root: Path,
    empty_db: Path,
    work_data_root: Path,
    archive_root: Path,
    export_audit_dir: Path,
    peers: Optional[list[str]] = None,
    prior_md_path: Optional[Path] = None,
    ai_desk_url: Optional[str] = None,
    dry_run: bool = False,
    poll_interval: float = 5.0,
    timeout_sec: float = 1080.0,
) -> dict[str, Any]:
    """Execute one isolated rehearsal step via AI Desk HTTP service (`/api/research/runs`)."""
    base = resolve_ai_desk_url(ai_desk_url)
    payload: dict[str, Any] = {
        "symbol": case.symbol,
        "company_name": case.name,
        "steps": steps,
        "engine": "geminidock",
        "case_id": gd_case_id,
        "bundle_path": str(bundle_path),
        "manifest_path": str(manifest_path),
        "ir_root": str(ir_root),
        "db_root": str(empty_db),
        "as_of": as_of,
        "no_prior_context": True,
        "work_data_root": str(work_data_root),
        "archive_root": str(archive_root),
        "export_audit_dir": str(export_audit_dir),
    }
    if peers:
        payload["peers"] = list(peers)
    if prior_md_path is not None and prior_md_path.is_file():
        payload["rehearsal_prior"] = str(prior_md_path)
    if dry_run:
        payload["dry_run"] = True

    started = _ai_desk_http("POST", f"{base}/api/research/runs", body=payload, timeout=30.0)
    run_id = str((started.get("run") or {}).get("id") or "")
    if not run_id:
        return {"ok": False, "error": f"AI Desk 未返回 run_id: {started}"}

    cancelled_by_signal = False
    prev_int = signal.getsignal(signal.SIGINT)
    prev_term = signal.getsignal(signal.SIGTERM)

    def _on_signal(_signum, _frame):
        nonlocal cancelled_by_signal
        cancelled_by_signal = True
        try:
            _ai_desk_http("POST", f"{base}/api/research/runs/{run_id}/cancel", body={}, timeout=10.0)
        except Exception:
            pass

    try:
        signal.signal(signal.SIGINT, _on_signal)
        signal.signal(signal.SIGTERM, _on_signal)
    except ValueError:
        pass

    t0 = time.monotonic()
    final_run: dict[str, Any] = {}
    try:
        while True:
            if cancelled_by_signal:
                return {"ok": False, "cancelled": True, "run_id": run_id, "as_of": as_of, "error": "cancelled by signal"}
            info = _ai_desk_http("GET", f"{base}/api/research/runs/{run_id}", timeout=20.0)
            final_run = info.get("run") or {}
            st = str(final_run.get("status") or "")
            if st in ("done", "error", "cancelled"):
                break
            if timeout_sec > 0 and (time.monotonic() - t0) >= timeout_sec:
                try:
                    _ai_desk_http("POST", f"{base}/api/research/runs/{run_id}/cancel", body={}, timeout=10.0)
                except Exception:
                    pass
                return {"ok": False, "run_id": run_id, "as_of": as_of, "error": f"timeout after {timeout_sec}s"}
            time.sleep(max(0.01, float(poll_interval)))
    finally:
        try:
            signal.signal(signal.SIGINT, prev_int)
            signal.signal(signal.SIGTERM, prev_term)
        except ValueError:
            pass

    ok = final_run.get("status") == "done"
    audit_meta_path = export_audit_dir / "audit_meta.json"
    reports: dict[str, str] = {}
    ring_results: dict[str, Any] = {}
    period = str(final_run.get("period") or "")
    if audit_meta_path.is_file():
        try:
            meta = json.loads(audit_meta_path.read_text(encoding="utf-8"))
            period = str(meta.get("period") or period)
            for rname, rr in (meta.get("ring_results") or {}).items():
                if not isinstance(rr, dict):
                    continue
                rep_rel = str(rr.get("report_relpath") or "").strip()
                if rep_rel:
                    reports[rname] = str(export_audit_dir / rep_rel)
                raw_rel = str(rr.get("raw_result_relpath") or "").strip()
                ring_results[rname] = {
                    "ok": bool(rr.get("ok", ok)),
                    "lint": rr.get("lint") or {},
                    "result_path": str(export_audit_dir / raw_rel) if raw_rel else "",
                }
        except (OSError, json.JSONDecodeError):
            pass

    return {
        "ok": ok,
        "transport": "ai-desk",
        "run_id": run_id,
        "as_of": as_of,
        "period": period,
        "archive_dir": str(export_audit_dir if export_audit_dir.is_dir() else (final_run.get("archive_dir") or "")),
        "audit_meta_path": str(audit_meta_path) if audit_meta_path.is_file() else "",
        "reports": reports,
        "ring_results": ring_results,
        "error": str(final_run.get("error") or ""),
    }


def decide_next_action(
    step_idx: int,
    max_steps: int,
    parsed: dict[str, str],
    *,
    min_watch_years: int = 1,
) -> str:
    """Dynamic 1-3 year observation gate: negative red flags conclude at T0; positives obey min_watch_years."""
    r3 = str(parsed.get("rating_3r") or "")
    rs = str(parsed.get("risk_grade") or "")
    moat = str(parsed.get("moat_direction") or "")

    # Clear negative red flags ALWAYS conclude immediately (survive first!).
    if r3 == "剔除" or rs in ("高风险", "一票否决") or moat == "侵蚀":
        return "CONCLUDE"
    if r3 == "优秀" and rs in ("低风险", "中风险") and moat in ("加宽", "稳固"):
        if step_idx + 1 < max(1, min_watch_years) and step_idx + 1 < max_steps:
            return "EXTEND_NEXT_YEAR"
        return "CONCLUDE"
    if step_idx + 1 < max_steps:
        return "EXTEND_NEXT_YEAR"
    return "ABANDON_TOO_HARD"


def build_quarterly_update_md(
    case: CaseSpec,
    *,
    q_label: str,
    as_of: str,
    report_td: Path,
) -> str:
    """Extract strictly time-locked quarterly teardown highlights to append into cumulative prior."""
    text = report_td.read_text(encoding="utf-8", errors="ignore") if report_td.is_file() else ""
    picked: list[str] = []
    in_key = False
    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith(("# ", "## 1.", "### 1.", "## 核心", "**核心结论", "> ", "- **核心")):
            in_key = True
        if s.startswith(("### 3.3", "## 四", "### 附")):
            in_key = False
        if in_key and len(picked) < 18:
            if s.startswith(("|", "-", "*", ">", "**")):
                picked.append(s[:260])
        if s.startswith("| 营业收入") or s.startswith("| 毛利率") or s.startswith("| 营业利润") or s.startswith("| 自由现金流") or s.startswith("| 经营现金流"):
            if s[:260] not in picked:
                picked.append(s[:260])
    if not picked:
        picked = [ln.strip()[:220] for ln in text.splitlines() if ln.strip()][:12]
    lines = [
        "",
        f"## 季度跟踪日志 · `{q_label}`（截至 `{as_of}`，仅源自当期公开季报与电话会）",
        *picked[:20],
    ]
    return "\n".join(lines) + "\n"


def _audit_quarterly_teardown(case: CaseSpec, gd_json_path: Path, report_td: Path) -> dict[str, Any]:
    """Audit quarterly teardown step for zero future leaks, zero [W*], empty web_evidence, prior isolation, lint."""
    import re as _re
    gp = gd_json_path
    gd = json.loads(gp.read_text(encoding="utf-8")) if gp.is_file() else {}
    txt = report_td.read_text(encoding="utf-8", errors="ignore") if report_td.is_file() else ""
    web_cits = _re.findall(r"\[W\d+\]", txt)
    pat = _re.compile(case.forbidden_future_regex)
    falsify_re = _re.compile(r"^\|\s*H\d+\s*\||证伪条件|判断[—-]证伪对照表")
    hits = []
    for idx, line in enumerate(txt.splitlines(), 1):
        if falsify_re.search(line):
            continue
        m = pat.search(line)
        if m:
            hits.append({"ring": "teardown", "line": idx, "match": m.group(0), "excerpt": line[:120]})

    gd_audit = audit_integrity_from_gd(gd, rings=("teardown",))
    web_block_empty = gd_audit["web_block_empty"]
    prior_clean = gd_audit["prior_clean"]
    lint_ok = gd_audit["lint_ok"]
    return {
        "leak_ok": len(hits) == 0,
        "hits": hits,
        "web_ok": len(web_cits) == 0 and web_block_empty,
        "web_cits": web_cits,
        "web_block_empty": web_block_empty,
        "prior_clean": prior_clean,
        "lint_ok": lint_ok,
    }


def build_rehearsal_prior_md(
    case: CaseSpec,
    *,
    step_idx: int,
    as_of: str,
    report_3r: Path,
    report_rs: Path,
) -> str:
    """Build strictly time-locked baseline note from prior observation step (zero ground_truth)."""
    parsed = parse_rehearsal_reports(report_3r, report_rs)
    h_lines: list[str] = []
    if report_3r.is_file():
        for line in report_3r.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s.startswith("| H") and len(s) < 280:
                h_lines.append(s)
    lines = [
        f"# 上一观察期封存基线（`{case.symbol}` · 第 {step_idx + 1} 年 · 截至 `{as_of}`）",
        "",
        f"> 时间锁：以下内容仅来自 `{as_of}` 及之前的公开报告，禁止引用任何晚于当期观察日的信息。",
        "",
        f"- **3R 摘要定级**：{parsed['rating_3r']}",
        f"- **排雷综合判定**：{parsed['risk_grade']}",
        f"- **护城河方向初判**：{parsed['moat_direction']}",
        "",
        "## 待下一观察期逐项核销的证伪假设",
    ]
    if h_lines:
        lines.extend(h_lines[:6])
    else:
        lines.append("- （上期报告未提取到 H 行，请结合毛利率/毛销差/ROIC/现金流直接核销护城河变化。）")
    return "\n".join(lines) + "\n"


def _run_quarterly_step(
    case: CaseSpec,
    *,
    q_idx: int,
    q_date: str,
    work_root: Path,
    case_out: Path,
    empty_db: Path,
    run_tag: str,
    prior_md_path: Path,
    dry_run: bool = False,
    resume: bool = False,
    transport: str = "auto",
    poll_interval: float = 5.0,
) -> dict[str, Any]:
    cap_dir = work_root / "capsules" / case.case_id / q_date
    bundle_path = cap_dir / "bundle.json"
    manifest_path = cap_dir / "manifest.json"
    ir_root = cap_dir / "ir_materials"
    if not bundle_path.is_file():
        return {"q_idx": q_idx, "as_of": q_date, "ok": False, "error": f"缺季报胶囊 {bundle_path}"}

    gd_json_path = case_out / f"gd_q{q_idx}_{q_date}.json"
    if resume and gd_json_path.is_file():
        try:
            gd_cached = json.loads(gd_json_path.read_text(encoding="utf-8"))
            rep_td = Path((gd_cached.get("reports") or {}).get("teardown") or "")
            if gd_cached.get("ok") and rep_td.is_file():
                integrity = _audit_quarterly_teardown(case, gd_json_path, rep_td)
                return {
                    "q_idx": q_idx,
                    "as_of": q_date,
                    "period": str(gd_cached.get("period") or f"Q{q_idx + 1}"),
                    "ok": True,
                    "reused": True,
                    "gd_json_path": str(gd_json_path),
                    "report_td_path": str(rep_td),
                    "integrity": integrity,
                }
        except Exception:
            pass

    gd_case_id = f"RH_{run_tag}_{case.case_id}_q{q_idx}_{q_date.replace('-', '')}"
    eff_transport = _resolve_transport(transport, dry_run=dry_run)
    if eff_transport == "ai-desk":
        gd = _run_via_ai_desk(
            case=case,
            as_of=q_date,
            steps=["teardown"],
            gd_case_id=gd_case_id,
            bundle_path=bundle_path,
            manifest_path=manifest_path,
            ir_root=ir_root,
            empty_db=empty_db,
            work_data_root=case_out / f"work_q{q_idx}",
            archive_root=case_out / f"archive_q{q_idx}",
            export_audit_dir=case_out / f"audit_q{q_idx}_{q_date}",
            prior_md_path=prior_md_path,
            dry_run=dry_run,
            poll_interval=poll_interval,
        )
        gd_json_path.write_text(json.dumps(gd, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if dry_run:
            return {"q_idx": q_idx, "as_of": q_date, "ok": bool(gd.get("ok")), "dry_run": True, "gd_json_path": str(gd_json_path)}
        if not gd.get("ok"):
            return {"q_idx": q_idx, "as_of": q_date, "ok": False, "error": gd.get("error", ""), "gd_json_path": str(gd_json_path)}
        rep_td = Path((gd.get("reports") or {}).get("teardown") or "")
        integrity = _audit_quarterly_teardown(case, gd_json_path, rep_td)
        return {
            "q_idx": q_idx,
            "as_of": q_date,
            "period": str(gd.get("period") or f"Q{q_idx + 1}"),
            "ok": bool(gd.get("ok")),
            "gd_json_path": str(gd_json_path),
            "report_td_path": str(rep_td),
            "integrity": integrity,
        }

    cmd = [
        str(GEMINIDOCK_BIN),
        "invest",
        "workup",
        case.symbol,
        "--fast",
        "--rings",
        "teardown",
        "--as-of",
        q_date,
        "--no-prior-context",
        "--case-id",
        gd_case_id,
        "--bundle",
        str(bundle_path),
        "--manifest",
        str(manifest_path),
        "--ir-root",
        str(ir_root),
        "--db-root",
        str(empty_db),
        "--work-data-root",
        str(case_out / f"work_q{q_idx}"),
        "--archive-root",
        str(case_out / f"archive_q{q_idx}"),
        "--no-save-db",
        "--no-prepare-materials",
        "--any-model",
        "--rehearsal-prior",
        str(prior_md_path),
        "--json",
    ]
    if dry_run:
        cmd.append("--dry-run")

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1080)
    gd_json_path.write_text(proc.stdout or "", encoding="utf-8")
    (case_out / f"gd_q{q_idx}_{q_date}.stderr").write_text(proc.stderr or "", encoding="utf-8")
    if dry_run:
        return {"q_idx": q_idx, "as_of": q_date, "ok": proc.returncode == 0, "dry_run": True, "gd_json_path": str(gd_json_path)}
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return {"q_idx": q_idx, "as_of": q_date, "ok": False, "exit_code": proc.returncode, "gd_json_path": str(gd_json_path)}
    gd = json.loads(proc.stdout)
    rep_td = Path((gd.get("reports") or {}).get("teardown") or "")
    integrity = _audit_quarterly_teardown(case, gd_json_path, rep_td)
    return {
        "q_idx": q_idx,
        "as_of": q_date,
        "period": str(gd.get("period") or f"Q{q_idx + 1}"),
        "ok": bool(gd.get("ok")),
        "gd_json_path": str(gd_json_path),
        "report_td_path": str(rep_td),
        "integrity": integrity,
    }


def run_case_dynamic(
    case: CaseSpec,
    *,
    work_root: Path,
    run_tag: str = "baseline",
    dry_run: bool = False,
    min_watch_years: int = 1,
    quarterly_dates: Optional[list[str]] = None,
    resume: bool = False,
    transport: str = "auto",
    poll_interval: float = 5.0,
) -> dict[str, Any]:
    """Run one case serially across up to 3 observation dates (with optional interim quarterly teardowns)."""
    case_out = work_root / "runs" / run_tag / case.case_id
    case_out.mkdir(parents=True, exist_ok=True)
    empty_db = work_root / "empty_db"
    empty_db.mkdir(parents=True, exist_ok=True)

    history: list[dict[str, Any]] = []
    quarterly_history: list[dict[str, Any]] = []
    prior_md_path: Optional[Path] = None
    final_action = "ABANDON_TOO_HARD"
    q_dates_clean = sorted(d.strip() for d in (quarterly_dates or []) if d.strip())

    for step_idx, as_of in enumerate(case.observation_dates):
        cap_dir = work_root / "capsules" / case.case_id / as_of
        bundle_path = cap_dir / "bundle.json"
        manifest_path = cap_dir / "manifest.json"
        ir_root = cap_dir / "ir_materials"
        if not bundle_path.is_file():
            history.append({"step_idx": step_idx, "as_of": as_of, "ok": False, "error": f"缺胶囊 {bundle_path}"})
            final_action = "BLOCKED_MISSING_CAPSULE"
            break

        gd_json_path = case_out / f"gd_s{step_idx}.json"
        gd: Optional[dict[str, Any]] = None
        if resume and not dry_run and gd_json_path.is_file():
            try:
                cand = json.loads(gd_json_path.read_text(encoding="utf-8"))
                reps = cand.get("reports") or {}
                if cand.get("ok") and Path(reps.get("3r") or "").is_file() and Path(reps.get("risk-scan") or "").is_file():
                    gd = cand
            except Exception:
                gd = None

        if gd is None:
            gd_case_id = f"RH_{run_tag}_{case.case_id}_s{step_idx}"
            peer_list = _resolve_peer_bundles(case, as_of, cap_dir, work_root)

            eff_transport = _resolve_transport(transport, dry_run=dry_run)
            if eff_transport == "ai-desk":
                gd = _run_via_ai_desk(
                    case=case,
                    as_of=as_of,
                    steps=["3r", "risk"],
                    gd_case_id=gd_case_id,
                    bundle_path=bundle_path,
                    manifest_path=manifest_path,
                    ir_root=ir_root,
                    empty_db=empty_db,
                    work_data_root=case_out / f"work_s{step_idx}",
                    archive_root=case_out / f"archive_s{step_idx}",
                    export_audit_dir=case_out / f"audit_s{step_idx}",
                    peers=peer_list or None,
                    prior_md_path=prior_md_path,
                    dry_run=dry_run,
                    poll_interval=poll_interval,
                )
                gd_json_path.write_text(json.dumps(gd, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                if dry_run:
                    ok = bool(gd.get("ok"))
                    history.append({"step_idx": step_idx, "as_of": as_of, "ok": ok, "dry_run": True, "gd_json_path": str(gd_json_path)})
                    final_action = "DRY_RUN_OK" if ok else "DRY_RUN_FAIL"
                    break
                if not gd.get("ok"):
                    history.append({"step_idx": step_idx, "as_of": as_of, "ok": False, "error": gd.get("error", ""), "gd_json_path": str(gd_json_path)})
                    final_action = "RUN_FAILED"
                    break
            else:
                cmd = [
                    str(GEMINIDOCK_BIN),
                    "invest",
                    "workup",
                    case.symbol,
                    "--fast",
                    "--rings",
                    "3r,risk-scan",
                    "--as-of",
                    as_of,
                    "--no-prior-context",
                    "--case-id",
                    gd_case_id,
                    "--bundle",
                    str(bundle_path),
                    "--manifest",
                    str(manifest_path),
                    "--ir-root",
                    str(ir_root),
                    "--db-root",
                    str(empty_db),
                    "--work-data-root",
                    str(case_out / f"work_s{step_idx}"),
                    "--archive-root",
                    str(case_out / f"archive_s{step_idx}"),
                    "--no-save-db",
                    "--no-prepare-materials",
                    "--any-model",
                    "--json",
                ]
                for pb in peer_list:
                    cmd.extend(["--peers", pb])
                if prior_md_path is not None and prior_md_path.is_file():
                    cmd.extend(["--rehearsal-prior", str(prior_md_path)])
                if dry_run:
                    cmd.append("--dry-run")

                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1080)
                gd_json_path.write_text(proc.stdout or "", encoding="utf-8")
                (case_out / f"gd_s{step_idx}.stderr").write_text(proc.stderr or "", encoding="utf-8")

                if dry_run:
                    ok = proc.returncode == 0
                    history.append({"step_idx": step_idx, "as_of": as_of, "ok": ok, "dry_run": True, "gd_json_path": str(gd_json_path)})
                    final_action = "DRY_RUN_OK" if ok else "DRY_RUN_FAIL"
                    break

                if proc.returncode != 0 or not (proc.stdout or "").strip():
                    history.append({"step_idx": step_idx, "as_of": as_of, "ok": False, "exit_code": proc.returncode, "gd_json_path": str(gd_json_path)})
                    final_action = "RUN_FAILED"
                    break

                gd = json.loads(proc.stdout)

        reports = gd.get("reports") or {}
        r3 = Path(reports.get("3r") or "")
        rs = Path(reports.get("risk-scan") or "")
        parsed = parse_rehearsal_reports(r3, rs)
        integrity = scan_time_leakage(case, gd_json_path, r3, rs)
        action = decide_next_action(
            step_idx,
            len(case.observation_dates),
            parsed,
            min_watch_years=min_watch_years,
        )
        history.append(
            {
                "step_idx": step_idx,
                "as_of": as_of,
                "ok": bool(gd.get("ok")),
                "gd_json_path": str(gd_json_path),
                "report_3r_path": str(r3),
                "report_rs_path": str(rs),
                "parsed": parsed,
                "integrity": integrity,
                "action": action,
            }
        )
        final_action = action
        if action != "EXTEND_NEXT_YEAR":
            break
        prior_md_path = case_out / f"rehearsal_prior_s{step_idx}.md"
        prior_txt = build_rehearsal_prior_md(case, step_idx=step_idx, as_of=as_of, report_3r=r3, report_rs=rs)
        prior_md_path.write_text(prior_txt, encoding="utf-8")

        # Run interim quarterly teardowns strictly between current `as_of` and next annual `observation_dates[step_idx + 1]`
        next_as_of = case.observation_dates[step_idx + 1]
        interim_qs = [qd for qd in q_dates_clean if as_of < qd < next_as_of]
        if interim_qs:
            q_failed = False
            for qi, qd in enumerate(interim_qs):
                q_res = _run_quarterly_step(
                    case,
                    q_idx=qi,
                    q_date=qd,
                    work_root=work_root,
                    case_out=case_out,
                    empty_db=empty_db,
                    run_tag=run_tag,
                    prior_md_path=prior_md_path,
                    dry_run=dry_run,
                    resume=resume,
                    transport=transport,
                    poll_interval=poll_interval,
                )
                quarterly_history.append(q_res)
                if not q_res.get("ok"):
                    final_action = "RUN_FAILED_QUARTERLY"
                    q_failed = True
                    break
                upd = build_quarterly_update_md(
                    case,
                    q_label=q_res.get("period") or f"Q{qi + 1}",
                    as_of=qd,
                    report_td=Path(q_res["report_td_path"]),
                )
                prior_txt = prior_txt.rstrip() + "\n" + upd
                prior_md_path.write_text(prior_txt, encoding="utf-8")
            if q_failed:
                break

    result = {
        "case_id": case.case_id,
        "symbol": case.symbol,
        "split": case.split,
        "run_tag": run_tag,
        "min_watch_years": min_watch_years,
        "final_action": final_action,
        "steps": history,
        "quarterly_steps": quarterly_history,
    }
    (case_out / "case_run.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Run dynamic 1-3Y invest-rehearsal cases on GeminiDock.")
    ap.add_argument("--cases", default=str(DEFAULT_CASES))
    ap.add_argument("--split", choices=("train", "holdout", "all"), default="train")
    ap.add_argument("--case", default="")
    ap.add_argument("--work-root", default="")
    ap.add_argument("--run-tag", default="baseline")
    ap.add_argument("--min-watch-years", type=int, default=1, help="Minimum watch years for positive '优秀' conclusions (default 1; negatives still conclude at T0)")
    ap.add_argument("--quarterly-dates", default="", help="Comma-separated interim YYYY-MM-DD dates between T0 and T1 for teardown tracking")
    ap.add_argument("--resume", action="store_true", help="Reuse completed ok=True step artifacts inside the same run-tag")
    ap.add_argument("--transport", choices=("auto", "ai-desk", "cli"), default="auto", help="Execution transport (default auto: ai-desk HTTP for live runs, cli for dry-run)")
    ap.add_argument("--poll-interval", type=float, default=5.0)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    work_root = resolve_work_root(args.work_root or None)
    cases = load_cases(args.cases)
    if args.case:
        cases = [c for c in cases if c.case_id == args.case]
    elif args.split != "all":
        cases = [c for c in cases if c.split == args.split]

    q_dates_raw = args.quarterly_dates.strip()
    out = [
        run_case_dynamic(
            c,
            work_root=work_root,
            run_tag=args.run_tag,
            dry_run=args.dry_run,
            min_watch_years=args.min_watch_years,
            quarterly_dates=(
                list(c.quarterly_dates)
                if q_dates_raw.lower() == "auto"
                else [x.strip() for x in q_dates_raw.split(",") if x.strip()]
            ),
            resume=args.resume,
            transport=args.transport,
            poll_interval=args.poll_interval,
        )
        for c in cases
    ]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
