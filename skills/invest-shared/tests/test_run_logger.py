"""Unit & integration tests for run_logger.py, inspect_logs.py, and compile/hydrate tracing."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import run_logger  # noqa: E402


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("INVEST_RUN_ID", "INVEST_LOG_FILE", "INVEST_LOG_DIR", "INVEST_PARENT_SPAN", "INVEST_RUNS_INDEX")
    }
    if extra:
        env.update(extra)
    return env


def test_run_logger_noop_when_env_unset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("INVEST_RUN_ID", "INVEST_LOG_FILE", "INVEST_LOG_DIR", "INVEST_PARENT_SPAN", "INVEST_RUNS_INDEX"):
        monkeypatch.delenv(var, raising=False)
    lg = run_logger.RunLogger(layer="calc", component="test.noop")
    assert lg.enabled is False
    assert lg.log_file is None
    assert lg.emit("demo.event") is None
    with lg.span("demo.span") as ctx:
        assert ctx["span_id"].startswith("s_")
    assert list(tmp_path.iterdir()) == []
    lg.append_run_index(status="ok")
    assert list(tmp_path.iterdir()) == []


def test_run_logger_emit_span_exception_threads_and_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INVEST_LOG_FILE", raising=False)
    monkeypatch.delenv("INVEST_LOG_DIR", raising=False)
    log_file = tmp_path / "events.jsonl"
    idx_file = tmp_path / "runs_index.jsonl"
    rid = run_logger.new_run_id("sh600519")
    lg = run_logger.RunLogger(layer="calc", component="test.core", run_id=rid, log_file=log_file, symbol="sh600519", period="FY2026Q3")
    assert lg.enabled is True
    assert "CACHE_HIT" in run_logger.REASON_CODES
    assert "UNHANDLED_EXCEPTION" in run_logger.REASON_CODES

    with lg.span("pipeline.step", detail={"k": "v"}) as ctx:
        ctx["metrics"] = {"rows": 10}
        lg.emit("provider.fetch", level="WARN", status="degraded", reason_code="HTTP_403_CLOUDFLARE", duration_ms=123.4)

    with pytest.raises(RuntimeError, match="boom"):
        with lg.span("pipeline.boom"):
            raise RuntimeError("boom")

    # Concurrent multi-threaded appends must produce valid independent JSONL lines
    def _worker(tid: int) -> None:
        w = run_logger.RunLogger(layer="compile", component=f"worker.{tid}", run_id=rid, log_file=log_file)
        for i in range(15):
            w.emit("worker.tick", detail={"tid": tid, "i": i})

    threads = [threading.Thread(target=_worker, args=(t,)) for t in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    lg.append_run_index(status="ok", engine="pi", duration_ms=456.7, warn_count=1, reason_codes=["HTTP_403_CLOUDFLARE"], index_file=idx_file)

    rows = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(rows) == 5 + 60
    events = [r["event"] for r in rows]
    assert "pipeline.step.start" in events and "pipeline.step.end" in events
    end_ok = next(r for r in rows if r["event"] == "pipeline.step.end")
    assert end_ok["duration_ms"] is not None and end_ok["metrics"] == {"rows": 10}
    boom_end = next(r for r in rows if r["event"] == "pipeline.boom.end")
    assert boom_end["level"] == "ERROR" and boom_end["status"] == "fail"
    assert boom_end["reason_code"] == "UNHANDLED_EXCEPTION"
    assert boom_end["detail"]["exc_type"] == "RuntimeError"

    # child_env propagates correlation keys
    cenv = lg.child_env({}, parent_span="s_parent")
    assert cenv["INVEST_RUN_ID"] == rid
    assert cenv["INVEST_LOG_FILE"] == str(log_file.resolve())
    assert cenv["INVEST_PARENT_SPAN"] == "s_parent"

    idx_rows = [json.loads(ln) for ln in idx_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(idx_rows) == 1 and idx_rows[0]["run_id"] == rid
    assert idx_rows[0]["reason_codes"] == ["HTTP_403_CLOUDFLARE"]

    # OSError degrades gracefully without raising
    bad_target = tmp_path / "not_a_dir"
    bad_target.write_text("file", encoding="utf-8")
    lg_bad = run_logger.RunLogger(layer="calc", component="test.bad", log_file=bad_target / "events.jsonl")
    assert lg_bad.emit("x") is None


def test_compile_dossier_and_hydrate_report_emit_correlated_events(tmp_path: Path) -> None:
    sample_bundle = SCRIPTS_DIR.parent.parent / "earnings-teardown" / "examples" / "sample-bundle.json"
    skills_root = tmp_path / "fake_skills"
    for skill in ("risk-scan", "3r-framework", "earnings-teardown"):
        sdir = skills_root / skill / "scripts"
        sdir.mkdir(parents=True)
        (sdir / "validate_market.py").write_text("import sys; sys.exit(0)\n", encoding="utf-8")
        (sdir / "compile_ring.py").write_text(
            "import json, os\n"
            "print(json.dumps({'ok': True, 'seen_run_id': os.environ.get('INVEST_RUN_ID', ''), 'seen_parent': os.environ.get('INVEST_PARENT_SPAN', '')}))\n",
            encoding="utf-8",
        )
        (sdir / "hydrate_ring.py").write_text(
            "import json, sys\n"
            "if '--json' in sys.argv:\n"
            "    print(json.dumps({'ok': False, 'failed_codes': ['Q1'], 'warn_codes': ['W1'], 'lint': {'fail_count': 1, 'warn_count': 1}}))\n"
            "    sys.exit(1)\n",
            encoding="utf-8",
        )

    out_dir = tmp_path / "compiled"
    log_file = tmp_path / "trace" / "events.jsonl"
    env = _clean_env({"INVEST_RUN_ID": "run_e2e_01", "INVEST_LOG_FILE": str(log_file)})

    # 1) compile_dossier
    p_comp = subprocess.run(
        [
            sys.executable, str(SCRIPTS_DIR / "compile_dossier.py"),
            "--bundle", str(sample_bundle),
            "--out-dir", str(out_dir),
            "--rings", "risk-scan,3r",
            "--skills-root", str(skills_root),
            "--json",
        ],
        env=env, capture_output=True, text=True,
    )
    assert p_comp.returncode == 0, p_comp.stderr
    comp_pay = json.loads(p_comp.stdout)
    assert comp_pay["ok"] is True
    assert comp_pay["cache_hit"] is False
    assert comp_pay["rings"]["risk-scan"]["seen_run_id"] == "run_e2e_01"
    assert comp_pay["rings"]["risk-scan"]["seen_parent"].startswith("s_")

    # 2) cache hit path
    p_hit = subprocess.run(
        [
            sys.executable, str(SCRIPTS_DIR / "compile_dossier.py"),
            "--bundle", str(sample_bundle),
            "--out-dir", str(out_dir),
            "--rings", "risk-scan,3r",
            "--skills-root", str(skills_root),
            "--json",
        ],
        env=env, capture_output=True, text=True,
    )
    assert p_hit.returncode == 0, p_hit.stderr
    assert json.loads(p_hit.stdout)["cache_hit"] is True

    # 3) hydrate_report gate fail recording
    jpath = tmp_path / "judgment.md"
    jpath.write_text("# draft\n", encoding="utf-8")
    out_md = tmp_path / "out.md"
    p_hyd = subprocess.run(
        [
            sys.executable, str(SCRIPTS_DIR / "hydrate_report.py"),
            "--ring", "3r",
            "--dossier", str(out_dir / "dossier.json"),
            "--judgment", str(jpath),
            "--out", str(out_md),
            "--skills-root", str(skills_root),
            "--run-lint", "--json",
        ],
        env=env, capture_output=True, text=True,
    )
    assert p_hyd.returncode == 1
    hyd_pay = json.loads(p_hyd.stdout)
    assert hyd_pay["ok"] is False and hyd_pay["failed_codes"] == ["Q1"]

    # 4) cross-ring check recording
    r3_md = tmp_path / "r3.md"
    rs_md = tmp_path / "rs.md"
    r3_md.write_text("## 结论\n\n摘要定级：优秀。\n", encoding="utf-8")
    rs_md.write_text("## 结论\n\n综合判定：⛔ 直接排除。\n", encoding="utf-8")
    p_xr = subprocess.run(
        [
            sys.executable, str(SCRIPTS_DIR / "hydrate_report.py"),
            "--check-cross-ring",
            "--3r-report", str(r3_md),
            "--risk-report", str(rs_md),
        ],
        env=env, capture_output=True, text=True,
    )
    assert p_xr.returncode == 1

    rows = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert all(r["run_id"] == "run_e2e_01" for r in rows)
    ev_names = {r["event"] for r in rows}
    assert {
        "compile.start", "validate.ring", "dossier.built", "compile.ring",
        "compile.end", "compile.cache_hit", "hydrate.ring", "cross_ring.check",
    }.issubset(ev_names)
    hyd_ev = next(r for r in rows if r["event"] == "hydrate.ring")
    assert hyd_ev["reason_code"] == "GATE_FAIL"
    assert hyd_ev["detail"]["failed_codes"] == ["Q1"]
    assert hyd_ev["metrics"]["lint_fail_count"] == 1
    xr_ev = next(r for r in rows if r["event"] == "cross_ring.check")
    assert xr_ev["reason_code"] == "CROSS_RING_CONFLICT"


def test_inspect_logs_tail_failures_and_diff(tmp_path: Path) -> None:
    now = datetime.now().astimezone()
    old_ts = (now - timedelta(days=15)).isoformat(timespec="milliseconds")
    new_ts = now.isoformat(timespec="milliseconds")

    fa = tmp_path / "run_a" / "events.jsonl"
    fb = tmp_path / "run_b" / "events.jsonl"
    fa.parent.mkdir()
    fb.parent.mkdir()

    fa_rows = [
        {"ts": old_ts, "run_id": "run_a", "layer": "pipeline", "component": "dp.sec", "event": "fetch", "level": "WARN", "status": "degraded", "reason_code": "HTTP_403_CLOUDFLARE", "duration_ms": 100.0, "metrics": {}, "detail": {"url": "x"}},
        {"ts": new_ts, "run_id": "run_a", "layer": "compile", "component": "comp", "event": "compile.ring", "level": "INFO", "status": "ok", "reason_code": "", "duration_ms": 200.0, "metrics": {}, "detail": {"ring": "3r"}},
        {"ts": new_ts, "run_id": "run_a", "layer": "gate", "component": "hyd", "event": "hydrate.ring", "level": "ERROR", "status": "fail", "reason_code": "GATE_FAIL", "duration_ms": 50.0, "metrics": {}, "detail": {"failed_codes": ["W2"]}},
    ]
    fb_rows = [
        {"ts": new_ts, "run_id": "run_b", "layer": "compile", "component": "comp", "event": "compile.ring", "level": "INFO", "status": "ok", "reason_code": "", "duration_ms": 350.0, "metrics": {}, "detail": {"ring": "3r"}},
        {"ts": new_ts, "run_id": "run_b", "layer": "pipeline", "component": "dp.tx", "event": "transcript", "level": "WARN", "status": "degraded", "reason_code": "PAYWALL_STUB", "duration_ms": 80.0, "metrics": {}, "detail": {}},
    ]
    fa.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in fa_rows) + "\n", encoding="utf-8")
    fb.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in fb_rows) + "\n", encoding="utf-8")

    # tail (text + JSON + --run)
    p_tail = subprocess.run([sys.executable, str(SCRIPTS_DIR / "inspect_logs.py"), "tail", str(tmp_path), "--run", "run_a"], capture_output=True, text=True)
    assert p_tail.returncode == 0, p_tail.stderr
    assert "GATE_FAIL" in p_tail.stdout and "汇总:" in p_tail.stdout

    p_tail_j = subprocess.run([sys.executable, str(SCRIPTS_DIR / "inspect_logs.py"), "tail", str(fa), "--level", "WARN", "--json"], capture_output=True, text=True)
    assert p_tail_j.returncode == 0, p_tail_j.stderr
    tj = json.loads(p_tail_j.stdout)
    assert tj["summary"]["total_events"] == 2 and tj["summary"]["error_count"] == 1

    # failures --since 7d excludes the 15-day-old row
    p_fail = subprocess.run([sys.executable, str(SCRIPTS_DIR / "inspect_logs.py"), "failures", str(tmp_path), "--since", "7d", "--json"], capture_output=True, text=True)
    assert p_fail.returncode == 0, p_fail.stderr
    fj = json.loads(p_fail.stdout)
    assert fj["total_failures"] == 2
    codes = {r["reason_code"] for r in fj["top_reason_codes"]}
    assert codes == {"GATE_FAIL", "PAYWALL_STUB"}

    # diff (text + JSON)
    p_diff = subprocess.run([sys.executable, str(SCRIPTS_DIR / "inspect_logs.py"), "diff", str(fa), str(fb), "--json"], capture_output=True, text=True)
    assert p_diff.returncode == 0, p_diff.stderr
    dj = json.loads(p_diff.stdout)
    assert dj["error_delta"] == -1
    assert dj["added_reason_codes"] == ["PAYWALL_STUB"]
    assert dj["removed_reason_codes"] == ["GATE_FAIL", "HTTP_403_CLOUDFLARE"]
    cr = next(d for d in dj["duration_deltas"] if d["key"] == "comp:compile.ring")
    assert cr["delta_total_ms"] == pytest.approx(150.0, abs=1e-2)

    p_diff_t = subprocess.run([sys.executable, str(SCRIPTS_DIR / "inspect_logs.py"), "diff", str(fa), str(fb)], capture_output=True, text=True)
    assert p_diff_t.returncode == 0 and "PAYWALL_STUB" in p_diff_t.stdout


def test_core_skills_calc_and_lint_logging_hooks(tmp_path: Path) -> None:
    skills_root = SCRIPTS_DIR.parent.parent
    sample_et = skills_root / "earnings-teardown" / "examples" / "sample-bundle.json"
    sample_rs = skills_root / "risk-scan" / "examples" / "sample-bundle.json"
    sample_3r = skills_root / "3r-framework" / "examples" / "sample-bundle.json"
    md_et = skills_root / "earnings-teardown" / "examples" / "cloud-report-sample.md"
    md_rs = skills_root / "risk-scan" / "examples" / "cloud-report-sample.md"
    md_3r = skills_root / "3r-framework" / "examples" / "cloud-report-sample.md"

    # 1) Disabled mode (no INVEST_LOG_FILE/DIR): zero stray log files
    clean_env = _clean_env()
    p_off = subprocess.run(
        [sys.executable, str(skills_root / "risk-scan" / "calculators" / "run_bundle.py"), str(sample_rs), "--json"],
        env=clean_env, capture_output=True, text=True,
    )
    assert p_off.returncode == 0, p_off.stderr
    assert list(tmp_path.iterdir()) == []

    # 2) Correlated run across all 3 skills' calculators + lint gates
    log_file = tmp_path / "triad_events.jsonl"
    env = _clean_env({"INVEST_RUN_ID": "run_triad_01", "INVEST_LOG_FILE": str(log_file)})

    cmds = [
        [sys.executable, str(skills_root / "earnings-teardown" / "scripts" / "calc_verify.py"), str(sample_et), "--json"],
        [sys.executable, str(skills_root / "risk-scan" / "calculators" / "run_bundle.py"), str(sample_rs), "--json"],
        [sys.executable, str(skills_root / "3r-framework" / "scripts" / "run_3r_check.py"), str(sample_3r)],
        [sys.executable, str(skills_root / "3r-framework" / "scripts" / "capital_allocation.py"), str(sample_3r), "--json"],
        [sys.executable, str(skills_root / "earnings-teardown" / "scripts" / "lint_report.py"), "--md", str(md_et), "--mode", "cloud"],
        [sys.executable, str(skills_root / "risk-scan" / "scripts" / "lint_report.py"), "--md", str(md_rs), "--mode", "cloud"],
        [sys.executable, str(skills_root / "3r-framework" / "scripts" / "lint_report.py"), "--md", str(md_3r), "--mode", "cloud"],
    ]
    for cmd in cmds:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
        assert proc.returncode == 0, f"cmd failed: {cmd}\nstderr={proc.stderr}\nstdout={proc.stdout[-400:]}"

    # 3) Also confirm GATE_FAIL is captured when a broken markdown report fails lint
    bad_md = tmp_path / "bad_risk.md"
    bad_md.write_text("# 空白报告\n", encoding="utf-8")
    p_bad = subprocess.run(
        [sys.executable, str(skills_root / "risk-scan" / "scripts" / "lint_report.py"), "--md", str(bad_md), "--mode", "cloud"],
        env=env, capture_output=True, text=True,
    )
    assert p_bad.returncode == 1

    rows = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert all(r["run_id"] == "run_triad_01" for r in rows)
    ev_names = {r["event"] for r in rows}
    assert {
        "calc.verify",
        "calc.risk_bundle",
        "calc.step",
        "calc.3r_check",
        "calc.capital_allocation",
        "gate.result",
    }.issubset(ev_names)
    lint_comps = {r["component"] for r in rows if r["event"] == "gate.result"}
    assert {"earnings-teardown.lint", "risk-scan.lint", "3r-framework.lint"}.issubset(lint_comps)
    assert any(r["event"] == "gate.result" and r["reason_code"] == "GATE_FAIL" for r in rows)

    p_tail = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "inspect_logs.py"), "tail", str(log_file), "--json"],
        capture_output=True, text=True,
    )
    assert p_tail.returncode == 0, p_tail.stderr
    assert json.loads(p_tail.stdout)["summary"]["error_count"] >= 1


def test_validate_market_check_transcripts_and_accept_report_emit_gate_events(tmp_path: Path) -> None:
    """P2-1: validate_market.py, check_transcripts.py, and accept_report.py emit gate JSONL events when enabled and stay silent otherwise."""
    skills_root = SCRIPTS_DIR.parents[1]
    sample_et = skills_root / "earnings-teardown" / "examples" / "sample-bundle.json"
    md_et = skills_root / "earnings-teardown" / "examples" / "cloud-report-sample.md"

    bad_bundle = tmp_path / "bad_bundle.json"
    bad_bundle.write_text(json.dumps({"meta": {}, "fields": {}, "issues": []}), encoding="utf-8")

    tdir = tmp_path / "usDEMO" / "transcripts"
    tdir.mkdir(parents=True)
    (tdir / "2026Q3_transcript.md").write_text(
        "# usDEMO 2026Q3 transcript\n"
        "来源: Yahoo Finance\n"
        "URL: https://finance.yahoo.com/quote/DEMO/earnings_call.html\n"
        "拉取日: 2026-12-30\n"
        "层级: L3\n\n"
        "Director of Investor Relations\n"
        "Good afternoon, welcome to DEMO Q3 2026 earnings call.\n"
        "Premium\n"
        "## Upgrade to unlock our full archive of historical earnings transcripts\n",
        encoding="utf-8",
    )

    # 1) Disabled mode: zero stray log files
    clean_env = _clean_env()
    for cmd in (
        [sys.executable, str(skills_root / "earnings-teardown" / "scripts" / "validate_market.py"), str(sample_et)],
        [sys.executable, str(skills_root / "earnings-teardown" / "scripts" / "check_transcripts.py"), "--transcripts-dir", str(tdir), "--json"],
        [sys.executable, str(skills_root / "earnings-teardown" / "scripts" / "accept_report.py"), "--md", str(md_et), "--skip-h8", "--skip-fieldwork"],
    ):
        p_off = subprocess.run(cmd, env=clean_env, capture_output=True, text=True)
        assert p_off.returncode == 0, f"cmd failed in noop mode: {cmd}\n{p_off.stderr}"
    assert not list(tmp_path.glob("*.jsonl"))

    # 2) Enabled mode
    log_file = tmp_path / "gate_aux.jsonl"
    env = _clean_env({"INVEST_RUN_ID": "run_aux_01", "INVEST_LOG_FILE": str(log_file)})

    p_vm_ok = subprocess.run(
        [sys.executable, str(skills_root / "earnings-teardown" / "scripts" / "validate_market.py"), str(sample_et)],
        env=env, capture_output=True, text=True,
    )
    assert p_vm_ok.returncode == 0, p_vm_ok.stderr

    p_vm_bad = subprocess.run(
        [sys.executable, str(skills_root / "earnings-teardown" / "scripts" / "validate_market.py"), str(bad_bundle)],
        env=env, capture_output=True, text=True,
    )
    assert p_vm_bad.returncode == 1

    p_tr_pw = subprocess.run(
        [sys.executable, str(skills_root / "earnings-teardown" / "scripts" / "check_transcripts.py"), "--transcripts-dir", str(tdir), "--json"],
        env=env, capture_output=True, text=True,
    )
    assert p_tr_pw.returncode == 0, p_tr_pw.stderr

    p_tr_miss = subprocess.run(
        [sys.executable, str(skills_root / "earnings-teardown" / "scripts" / "check_transcripts.py"), "--transcripts-dir", str(tdir), "--require", "2026Q3", "--json"],
        env=env, capture_output=True, text=True,
    )
    assert p_tr_miss.returncode == 1

    p_acc = subprocess.run(
        [sys.executable, str(skills_root / "earnings-teardown" / "scripts" / "accept_report.py"), "--md", str(md_et), "--skip-h8", "--skip-fieldwork"],
        env=env, capture_output=True, text=True,
    )
    assert p_acc.returncode == 0, f"accept_report failed:\n{p_acc.stdout}\n{p_acc.stderr}"

    rows = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert all(r["run_id"] == "run_aux_01" for r in rows)

    vm_rows = [r for r in rows if r["component"] == "earnings-teardown.validate_market" and r["event"] == "gate.validate_market"]
    assert len(vm_rows) == 2
    assert vm_rows[0]["status"] == "ok"
    assert vm_rows[1]["status"] == "fail" and vm_rows[1]["reason_code"] == "VALIDATION_FAILED"

    tr_rows = [r for r in rows if r["component"] == "earnings-teardown.check_transcripts" and r["event"] == "gate.transcripts"]
    assert len(tr_rows) == 2
    assert tr_rows[0]["reason_code"] == "PAYWALL_STUB"
    assert tr_rows[1]["status"] == "fail" and tr_rows[1]["reason_code"] == "GATE_FAIL"

    acc_rows = [r for r in rows if r["component"] == "earnings-teardown.accept" and r["event"] == "gate.result"]
    assert len(acc_rows) == 1
    assert {"pass_count", "fail_count", "skip_count"}.issubset(acc_rows[0]["metrics"].keys())
