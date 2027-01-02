#!/usr/bin/env python3
"""Business-agnostic unified dossier & per-ring brief compiler CLI (pure stdlib).

Maintains strict unidirectional dependency: invest-shared never imports business skills;
it dynamically dispatches `<skills_root>/<skill>/scripts/compile_ring.py` via subprocess.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bundle_io  # noqa: E402
import data_quality  # noqa: E402
import dossier_core  # noqa: E402
import run_logger  # noqa: E402

RING_TO_SKILL: dict[str, str] = {
    "3r": "3r-framework",
    "risk-scan": "risk-scan",
    "teardown": "earnings-teardown",
}


def _resolve_skills_root(explicit: Optional[str]) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    return _SCRIPT_DIR.parents[1]


def _run_validate_all(
    bundle_path: Path,
    rings: Sequence[str],
    skills_root: Path,
    precalc_dir: Path,
    logger: Optional[run_logger.RunLogger] = None,
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    all_ok = True
    for ring in rings:
        skill = RING_TO_SKILL[ring]
        vm = skills_root / skill / "scripts" / "validate_market.py"
        if not vm.is_file():
            results[ring] = {"ok": False, "returncode": 2, "output": f"missing {vm}"}
            all_ok = False
            if logger is not None:
                logger.emit(
                    "validate.ring",
                    level="ERROR",
                    status="fail",
                    reason_code="VALIDATION_FAILED",
                    detail={"ring": ring, "returncode": 2, "error": f"missing {vm}"},
                )
            continue
        t_v = time.monotonic()
        child_env = logger.child_env(os.environ) if logger is not None else dict(os.environ)
        child_env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [sys.executable, "-B", str(vm), str(bundle_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=child_env,
        )
        ok = proc.returncode == 0
        if not ok:
            all_ok = False
        results[ring] = {
            "ok": ok,
            "returncode": proc.returncode,
            "output": (proc.stdout + "\n" + proc.stderr).strip(),
        }
        if logger is not None:
            logger.emit(
                "validate.ring",
                level="INFO" if ok else "ERROR",
                status="ok" if ok else "fail",
                reason_code="" if ok else "VALIDATION_FAILED",
                duration_ms=(time.monotonic() - t_v) * 1000.0,
                detail={"ring": ring, "returncode": proc.returncode, "ok": ok},
            )
    payload = {"passed": all_ok, "rings": results}
    (precalc_dir / "validate_all.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return payload


def _format_supplement_markdown(entries: Sequence[dict[str, Any]]) -> str:
    if not entries:
        return "（未命中额外附注段落）\n"
    parts = ["# 补充取证摘录（Bounded Escalation）", ""]
    for ev in entries:
        parts.append(
            f"### [{ev['ref_num']}] ({ev['level']}) {ev['section']} — `{ev['file']}` L{ev['line_start']}-L{ev['line_end']}\n"
            f"```text\n{ev['excerpt']}\n```\n"
        )
    return "\n".join(parts)


def _preserve_escalated_evidence(prev_dossier_path: Path, new_dossier: dict[str, Any]) -> None:
    """Preserve prior --resolve-evidence entries when Wave 2 recompiles inside the same out_dir."""
    if not prev_dossier_path.is_file():
        return
    try:
        prev = json.loads(prev_dossier_path.read_text(encoding="utf-8"))
    except Exception:
        return
    prev_meta = prev.get("meta") or {}
    new_meta = new_dossier.get("meta") or {}
    if (prev_meta.get("code") or "").strip().upper() != (new_meta.get("code") or "").strip().upper():
        return
    if bundle_io.canonical_period(prev_meta.get("period") or "") != bundle_io.canonical_period(new_meta.get("period") or ""):
        return

    escalated = [
        dict(ev)
        for ev in (prev.get("evidence_registry") or [])
        if isinstance(ev, dict) and ev.get("category") == "escalated"
    ]
    if not escalated:
        return

    reg = new_dossier.setdefault("evidence_registry", [])
    seen = {(ev.get("file"), ev.get("line_start"), ev.get("line_end")) for ev in reg}
    next_ref = max((int(ev.get("ref_num") or 0) for ev in reg), default=0) + 1
    for ev in escalated:
        sig = (ev.get("file"), ev.get("line_start"), ev.get("line_end"))
        if sig in seen:
            continue
        seen.add(sig)
        ev["ref_num"] = next_ref
        ev["id"] = f"E{next_ref}"
        reg.append(ev)
        next_ref += 1


def compile_all(
    *,
    bundle_path: Path,
    out_dir: Path,
    manifest_path: Optional[Path] = None,
    materials_dir: Optional[Path] = None,
    period: Optional[str] = None,
    rings: Sequence[str] = ("3r", "risk-scan", "teardown"),
    peer_paths: Sequence[Path] = (),
    focus: str = "",
    skills_root: Optional[Path] = None,
    use_cache: bool = True,
    wave1_inputs: Sequence[Path] = (),
    human_note: str = "",
    log_file: Optional[Path] = None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    sroot = skills_root or _SCRIPT_DIR.parents[1]
    out_dir.mkdir(parents=True, exist_ok=True)
    precalc_dir = out_dir / "precalc"
    precalc_dir.mkdir(parents=True, exist_ok=True)

    bundle_doc = bundle_io.load_bundle(bundle_path)
    meta = bundle_doc.get("meta") or {}
    symbol = str(meta.get("code") or meta.get("symbol") or "").strip()
    eff_period = bundle_io.canonical_period(period or meta.get("data_through") or "") or str(meta.get("data_through") or "")
    logger = run_logger.RunLogger(
        layer="compile",
        component="invest-shared.compile_dossier",
        symbol=symbol,
        period=eff_period,
        log_file=log_file,
    )

    norm_rings: list[str] = []
    for r in rings:
        key = r.strip().lower()
        if key not in RING_TO_SKILL:
            raise ValueError(f"Unsupported ring {r!r}; expected one of {tuple(RING_TO_SKILL)}")
        if key not in norm_rings:
            norm_rings.append(key)

    w1_sigs = [
        f"{p.name}:{p.stat().st_size}:{int(p.stat().st_mtime)}"
        for p in wave1_inputs
        if p.is_file()
    ]
    extra_sig = f"focus={focus}|w1={','.join(w1_sigs)}|hn={human_note}"
    cache_key = dossier_core.compute_cache_key(
        bundle_path, eff_period, materials_dir, norm_rings, peer_paths, extra_sig=extra_sig
    )
    cache_file = out_dir / ".compile_cache.json"
    with logger.span("compile", detail={"rings": norm_rings, "use_cache": use_cache}) as span_ctx:
        if use_cache and cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if cached.get("cache_key") == cache_key and (out_dir / "dossier.json").is_file():
                    cached["cache_hit"] = True
                    cached["elapsed_sec"] = round(time.monotonic() - t0, 3)
                    logger.emit(
                        "compile.cache_hit",
                        status="ok",
                        reason_code="CACHE_HIT",
                        duration_ms=(time.monotonic() - t0) * 1000.0,
                        detail={"cache_key": cache_key[:16], "rings": norm_rings},
                    )
                    span_ctx["reason_code"] = "CACHE_HIT"
                    span_ctx["metrics"] = {"cache_hit": True}
                    return cached
            except Exception:
                pass

        val_summary = _run_validate_all(bundle_path, norm_rings, sroot, precalc_dir, logger=logger)

        t_dos = time.monotonic()
        dossier = dossier_core.build_shared_dossier(
            bundle_path,
            manifest_path=manifest_path,
            materials_dir=materials_dir,
            period=eff_period,
            peer_paths=peer_paths,
            focus=focus,
        )
        dossier_json_path = out_dir / "dossier.json"
        dossier_md_path = out_dir / "dossier.md"
        _preserve_escalated_evidence(dossier_json_path, dossier)

        dq_report = data_quality.evaluate_bundle(
            bundle_doc,
            materials_dir=materials_dir,
            period=eff_period,
        )
        dq_json_path = out_dir / "data_quality_report.json"
        dq_json_path.write_text(json.dumps(dq_report, ensure_ascii=False, indent=2), encoding="utf-8")
        dossier["data_quality"] = dq_report

        dossier_json_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")
        dossier_md_text = dossier_core.render_dossier_markdown(dossier)
        dq_sc = dq_report.get("summary_counts") or {}
        dossier_md_text = (
            dossier_md_text.rstrip()
            + "\n\n## 数据完整度摘要\n\n"
            + f"- 评级：{dq_report.get('badge')}（{dq_report.get('headline')}）\n"
            + f"- 阻断/警告/豁免：{dq_sc.get('blocking', 0)} / {dq_sc.get('warning', 0)} / {dq_sc.get('info', 0)}\n"
        )
        dossier_md_path.write_text(dossier_md_text, encoding="utf-8")
        logger.emit(
            "dossier.built",
            status="ok",
            duration_ms=(time.monotonic() - t_dos) * 1000.0,
            metrics={"evidence_count": len(dossier.get("evidence_registry") or [])},
        )

        # Run risk-scan before 3r so precalc/risk_summary_for_3r.json feeds into brief_3r.md
        ordered_rings = [r for r in ("risk-scan", "3r", "teardown") if r in norm_rings]
        ring_outputs: dict[str, Any] = {}
        for ring in ordered_rings:
            skill = RING_TO_SKILL[ring]
            compiler = sroot / skill / "scripts" / "compile_ring.py"
            if not compiler.is_file():
                ring_outputs[ring] = {"ok": False, "error": f"missing {compiler}"}
                logger.emit(
                    "compile.ring",
                    level="ERROR",
                    status="fail",
                    reason_code="SUBPROCESS_FAILED",
                    detail={"ring": ring, "error": f"missing {compiler}"},
                )
                continue
            cmd = [
                sys.executable,
                "-B",
                str(compiler),
                "--bundle",
                str(bundle_path),
                "--dossier",
                str(dossier_json_path),
                "--out-dir",
                str(out_dir),
                "--period",
                eff_period,
                "--json",
            ]
            if focus:
                cmd.extend(["--focus", focus])
            if ring in ("3r", "teardown") and wave1_inputs:
                cmd.extend(["--wave1-inputs", ",".join(str(p) for p in wave1_inputs)])
            if ring in ("3r", "teardown") and human_note:
                cmd.extend(["--human-note", human_note])
            t_r = time.monotonic()
            c_env = logger.child_env(os.environ, parent_span=span_ctx["span_id"])
            c_env["PYTHONDONTWRITEBYTECODE"] = "1"
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=c_env,
            )
            dur_r_ms = (time.monotonic() - t_r) * 1000.0
            if proc.returncode != 0:
                ring_outputs[ring] = {
                    "ok": False,
                    "returncode": proc.returncode,
                    "stderr": proc.stderr.strip(),
                    "stdout": proc.stdout.strip(),
                }
                logger.emit(
                    "compile.ring",
                    level="ERROR",
                    status="fail",
                    reason_code="SUBPROCESS_FAILED",
                    duration_ms=dur_r_ms,
                    detail={"ring": ring, "returncode": proc.returncode, "ok": False},
                )
            else:
                try:
                    ring_outputs[ring] = json.loads(proc.stdout)
                except ValueError:
                    ring_outputs[ring] = {"ok": True, "raw": proc.stdout.strip()}
                r_ok = bool(ring_outputs[ring].get("ok"))
                logger.emit(
                    "compile.ring",
                    level="INFO" if r_ok else "ERROR",
                    status="ok" if r_ok else "fail",
                    reason_code="" if r_ok else "SUBPROCESS_FAILED",
                    duration_ms=dur_r_ms,
                    detail={"ring": ring, "returncode": proc.returncode, "ok": r_ok},
                )

        briefs_map = {
            r: v["brief_path"]
            for r, v in ring_outputs.items()
            if isinstance(v, dict) and v.get("brief_path")
        }
        summary = {
            "ok": val_summary["passed"] and all(v.get("ok") for v in ring_outputs.values()),
            "cache_hit": False,
            "cache_key": cache_key,
            "period": eff_period,
            "dossier_json": str(dossier_json_path),
            "dossier_md": str(dossier_md_path),
            "data_quality_json": str(dq_json_path),
            "data_quality": {
                "grade": dq_report.get("grade"),
                "badge": dq_report.get("badge"),
                "gate_passed": dq_report.get("gate_passed"),
                "headline": dq_report.get("headline"),
                "summary_counts": dq_report.get("summary_counts"),
            },
            "briefs": briefs_map,
            "validation": val_summary,
            "rings": ring_outputs,
            "elapsed_sec": round(time.monotonic() - t0, 3),
        }
        if summary["ok"]:
            cache_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            span_ctx["level"] = "ERROR"
            span_ctx["status"] = "fail"
            span_ctx["reason_code"] = "VALIDATION_FAILED" if not val_summary["passed"] else "SUBPROCESS_FAILED"
        span_ctx["metrics"] = {"cache_hit": False, "ring_count": len(ring_outputs)}
        return summary


def resolve_evidence_command(
    out_dir: Path,
    req_path: Path,
    materials_dir: Optional[Path],
    *,
    log_file: Optional[Path] = None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    dossier_path = out_dir / "dossier.json"
    if not dossier_path.is_file():
        raise FileNotFoundError(f"missing dossier.json in {out_dir}")
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    meta = dossier.get("meta") or {}
    logger = run_logger.RunLogger(
        layer="compile",
        component="invest-shared.compile_dossier",
        symbol=str(meta.get("code") or meta.get("symbol") or ""),
        period=str(meta.get("period") or ""),
        log_file=log_file,
    )
    mat_raw = str(materials_dir or meta.get("materials_dir") or "").strip()
    if not mat_raw:
        raise ValueError("materials_dir is required to resolve evidence requests")
    mat_dir = Path(mat_raw)

    req_doc = json.loads(req_path.read_text(encoding="utf-8"))
    requests = req_doc if isinstance(req_doc, list) else (req_doc.get("need_evidence") or [])
    existing = list(dossier.get("evidence_registry") or [])
    added = dossier_core.resolve_evidence_requests(requests, mat_dir, existing)
    if added:
        dossier["evidence_registry"] = existing + added
        dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / "dossier.md").write_text(dossier_core.render_dossier_markdown(dossier), encoding="utf-8")
    supp_path = out_dir / "evidence_supplement.md"
    supp_path.write_text(_format_supplement_markdown(added), encoding="utf-8")
    logger.emit(
        "resolve_evidence",
        status="ok",
        reason_code="NEED_EVIDENCE",
        duration_ms=(time.monotonic() - t0) * 1000.0,
        metrics={"request_count": len(requests), "added_count": len(added)},
        detail={"supplement_md": str(supp_path)},
    )
    return {"ok": True, "added_count": len(added), "added": added, "supplement_md": str(supp_path)}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Compile L1/L1.5 dossier and per-ring Zero/1-Loop briefs")
    ap.add_argument("--bundle", default=None, help="Path to bundle.json")
    ap.add_argument("--manifest", default=None, help="Optional path to manifest.json")
    ap.add_argument("--materials-dir", default=None, help="Optional IR materials root for the company")
    ap.add_argument("--period", default=None, help="Target reporting period (e.g. FY2026Q3)")
    ap.add_argument("--out-dir", required=True, help="Output compiled directory")
    ap.add_argument("--rings", default="3r,risk-scan,teardown", help="Comma-separated rings")
    ap.add_argument("--peers", default="", help="Comma-separated peer bundle.json paths")
    ap.add_argument("--focus", default="", help="Optional analysis focus")
    ap.add_argument("--wave1-inputs", default="", help="Optional comma-separated Wave-1 judgment/report paths for 3r & teardown")
    ap.add_argument("--human-note", default="", help="Optional human gate decision note injected into Wave-2 briefs")
    ap.add_argument("--skills-root", default=None, help="Override skills root directory")
    ap.add_argument("--no-cache", action="store_true", help="Ignore existing .compile_cache.json")
    ap.add_argument("--resolve-evidence", default=None, help="JSON path of need_evidence requests to batch-slice")
    ap.add_argument("--log-file", default=None, help="Optional JSONL event log file path (overrides INVEST_LOG_FILE)")
    ap.add_argument("--json", action="store_true", help="Print JSON summary")
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir).expanduser().resolve()
    log_path = Path(args.log_file).expanduser().resolve() if args.log_file else None
    if args.resolve_evidence:
        res = resolve_evidence_command(
            out_dir,
            Path(args.resolve_evidence).expanduser().resolve(),
            Path(args.materials_dir).expanduser().resolve() if args.materials_dir else None,
            log_file=log_path,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"Added {res['added_count']} evidence blocks -> {res['supplement_md']}")
        return 0

    if not args.bundle:
        ap.error("--bundle is required unless --resolve-evidence is given")

    res = compile_all(
        bundle_path=Path(args.bundle).expanduser().resolve(),
        out_dir=out_dir,
        manifest_path=Path(args.manifest).expanduser().resolve() if args.manifest else None,
        materials_dir=Path(args.materials_dir).expanduser().resolve() if args.materials_dir else None,
        period=args.period,
        rings=[x.strip() for x in args.rings.split(",") if x.strip()],
        peer_paths=[Path(x.strip()).expanduser().resolve() for x in args.peers.split(",") if x.strip()],
        focus=args.focus,
        skills_root=_resolve_skills_root(args.skills_root),
        use_cache=not args.no_cache,
        wave1_inputs=[Path(x.strip()).expanduser().resolve() for x in args.wave1_inputs.split(",") if x.strip()],
        human_note=args.human_note,
        log_file=log_path,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"Compiled {res['period']} ok={res['ok']} cache_hit={res['cache_hit']} elapsed={res['elapsed_sec']}s -> {out_dir}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
