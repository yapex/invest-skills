"""Tests for dynamic 1-3Y observation logic and stop-and-align autoresearch loop."""

from __future__ import annotations

import json
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def test_dynamic_observation_state_machine() -> None:
    import run_rehearsal as rr

    # Clear positive concludes immediately
    assert rr.decide_next_action(0, 3, {"rating_3r": "优秀", "risk_grade": "低风险", "moat_direction": "加宽"}) == "CONCLUDE"
    # Clear negative concludes immediately
    assert rr.decide_next_action(0, 3, {"rating_3r": "剔除", "risk_grade": "中风险", "moat_direction": "侵蚀"}) == "CONCLUDE"
    # Ambiguous extends in year 1 and year 2, abandons after year 3
    ambig = {"rating_3r": "观察", "risk_grade": "中风险", "moat_direction": "待确认"}
    assert rr.decide_next_action(0, 3, ambig) == "EXTEND_NEXT_YEAR"
    assert rr.decide_next_action(1, 3, ambig) == "EXTEND_NEXT_YEAR"
    assert rr.decide_next_action(2, 3, ambig) == "ABANDON_TOO_HARD"


def test_min_watch_years_and_quarterly_update_md(tmp_path: Path) -> None:
    import run_rehearsal as rr
    from schema import CaseSpec

    pos = {"rating_3r": "优秀", "risk_grade": "低风险", "moat_direction": "稳固"}
    neg = {"rating_3r": "剔除", "risk_grade": "高风险", "moat_direction": "侵蚀"}
    # With min_watch_years=2, positives enter watch at T0 and conclude at T1; negatives still exit at T0
    assert rr.decide_next_action(0, 3, pos, min_watch_years=2) == "EXTEND_NEXT_YEAR"
    assert rr.decide_next_action(1, 3, pos, min_watch_years=2) == "CONCLUDE"
    assert rr.decide_next_action(0, 3, neg, min_watch_years=2) == "CONCLUDE"

    td = tmp_path / "03_teardown.md"
    td.write_text(
        "\n".join([
            "# Apple Inc. 2017Q1 财报拆解",
            "> 核心结论：营收创单季新高，服务业务保持两位数增长。",
            "| 营业收入 | 783.51 | +3.3% |",
            "| 毛利率 | 38.5% | — |",
            "### 3.3 原文定位",
            "ignored footer",
        ]),
        encoding="utf-8",
    )
    case = CaseSpec(
        case_id="us_aapl_2016",
        symbol="usAAPL",
        name="Apple Inc.",
        market="us",
        split="train",
        observation_dates=["2016-11-01", "2017-11-06"],
        forbidden_future_regex="NEVER",
        ground_truth={"true_class": "positive", "true_moat_trajectory": "widening"},
    )
    upd = rr.build_quarterly_update_md(case, q_label="FY2017Q1", as_of="2017-02-06", report_td=td)
    assert "FY2017Q1" in upd
    assert "783.51" in upd
    assert "ignored footer" not in upd


def test_autoresearch_loop_records_baseline_stops_and_gates_candidates(tmp_path: Path) -> None:
    import autoresearch_loop as al

    work_root = tmp_path / "work"
    base_eval = {
        "train": {
            "cases_evaluated": 3,
            "total_score": 20,
            "trap_avoidance_rate": 0.5,
            "moat_acc": 0.67,
            "too_hard_rate": 0.0,
            "leak_count": 0,
            "lint_fail_count": 0,
        },
        "holdout": {
            "cases_evaluated": 2,
            "total_score": 10,
            "trap_avoidance_rate": 0.5,
            "moat_acc": 0.5,
            "too_hard_rate": 0.0,
            "leak_count": 0,
            "lint_fail_count": 0,
        },
        "case_results": [
            {"case_id": "us_ibm_2015", "split": "train", "total_score": -15, "parsed": {"rating_3r": "观察"}},
        ],
    }

    res = al.record_baseline(
        base_eval,
        work_root=work_root,
        label="base_01",
        deliver=False,
    )
    assert res["status"] == "WAITING_USER_ALIGNMENT"
    tsv = work_root / "experiments" / "results.tsv"
    assert tsv.is_file()
    lines = tsv.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2  # header + baseline
    assert "base_01" in lines[1]
    assert (Path(res["proposal_path"])).is_file()

    # Candidate improving train WITHOUT regressing holdout => keep
    better = json.loads(json.dumps(base_eval))
    better["train"]["total_score"] = 35
    better["train"]["trap_avoidance_rate"] = 1.0
    better["holdout"]["total_score"] = 15
    better["holdout"]["trap_avoidance_rate"] = 0.5
    v_keep = al.evaluate_candidate(base_eval, better, work_root=work_root, label="cand_good", hypothesis="test single rule", deliver=False)
    assert v_keep["decision"] == "keep"

    # Candidate improving train but regressing holdout => discard
    overfit = json.loads(json.dumps(better))
    overfit["holdout"]["total_score"] = 5
    v_over = al.evaluate_candidate(base_eval, overfit, work_root=work_root, label="cand_overfit", hypothesis="overfit rule", deliver=False)
    assert v_over["decision"] == "discard"

    # Candidate with time leak => discard
    leaked = json.loads(json.dumps(better))
    leaked["train"]["leak_count"] = 1
    v_leak = al.evaluate_candidate(base_eval, leaked, work_root=work_root, label="cand_leak", hypothesis="leaky rule", deliver=False)
    assert v_leak["decision"] == "discard"

    # Candidate with too_hard_rate > 0.40 => discard
    coward = json.loads(json.dumps(better))
    coward["train"]["too_hard_rate"] = 0.50
    v_cow = al.evaluate_candidate(base_eval, coward, work_root=work_root, label="cand_coward", hypothesis="too conservative", deliver=False)
    assert v_cow["decision"] == "discard"


def test_run_case_dynamic_passes_peers_from_capsule_meta(tmp_path: Path, monkeypatch) -> None:
    import subprocess
    import run_rehearsal as rr
    from schema import CaseSpec

    work_root = tmp_path / "work"
    cap_dir = work_root / "capsules" / "us_aapl_2016" / "2016-11-01"
    cap_dir.mkdir(parents=True)
    (cap_dir / "bundle.json").write_text("{}", encoding="utf-8")
    (cap_dir / "manifest.json").write_text("{}", encoding="utf-8")
    (cap_dir / "ir_materials").mkdir()

    p1 = work_root / "peers" / "usMSFT" / "2016-11-01" / "bundle.json"
    p2 = work_root / "peers" / "usGOOGL" / "2016-11-01" / "bundle.json"
    p1.parent.mkdir(parents=True)
    p2.parent.mkdir(parents=True)
    p1.write_text("{}", encoding="utf-8")
    p2.write_text("{}", encoding="utf-8")
    (cap_dir / "capsule_meta.json").write_text(
        json.dumps({"peer_bundles": [str(p1), str(p2)]}), encoding="utf-8"
    )

    seen_cmds: list[list[str]] = []

    def fake_run(cmd, capture_output=True, text=True, timeout=1080):
        seen_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout='{"ok": true}\n', stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    case = CaseSpec(
        case_id="us_aapl_2016",
        symbol="usAAPL",
        name="苹果",
        market="us",
        split="train",
        observation_dates=["2016-11-01"],
        forbidden_future_regex="NEVER",
        ground_truth={"true_class": "positive", "true_moat_trajectory": "widening"},
        peer_symbols=["usMSFT", "usGOOGL"],
    )
    res = rr.run_case_dynamic(
        case, work_root=work_root, run_tag="drytest", dry_run=True, transport="cli"
    )
    assert res["final_action"] == "DRY_RUN_OK"
    assert len(seen_cmds) == 1
    cmd = seen_cmds[0]
    peers_passed = [cmd[i + 1] for i, tok in enumerate(cmd) if tok == "--peers"]
    assert peers_passed == [str(p1), str(p2)]


def test_run_case_dynamic_ai_desk_transport_consumes_audit_meta(tmp_path: Path, monkeypatch) -> None:
    import run_rehearsal as rr
    from schema import CaseSpec

    work_root = tmp_path / "work"
    cap_dir = work_root / "capsules" / "us_ibm_2015" / "2015-03-02"
    cap_dir.mkdir(parents=True)
    (cap_dir / "bundle.json").write_text("{}", encoding="utf-8")
    (cap_dir / "manifest.json").write_text("{}", encoding="utf-8")
    (cap_dir / "ir_materials").mkdir()

    posted_bodies: list[dict] = []

    def fake_http(method: str, url: str, body: dict | None = None, timeout: float = 30.0) -> dict:
        if method == "POST" and url.endswith("/api/research/runs"):
            posted_bodies.append(dict(body or {}))
            exp_dir = Path(body["export_audit_dir"])
            (exp_dir / "reports").mkdir(parents=True, exist_ok=True)
            (exp_dir / "raw_results").mkdir(parents=True, exist_ok=True)
            (exp_dir / "reports" / "01_3r_IBM_2014.md").write_text(
                "**摘要定级**：**剔除**——护城河侵蚀。\n", encoding="utf-8"
            )
            (exp_dir / "reports" / "02_risk_scan_IBM_2014.md").write_text(
                "**综合判定**：中风险。\n", encoding="utf-8"
            )
            (exp_dir / "raw_results" / "3r_result.md").write_text("<!-- BLOCK: web_evidence -->\n[]\nDONE\n", encoding="utf-8")
            (exp_dir / "raw_results" / "risk-scan_result.md").write_text("<!-- BLOCK: web_evidence -->\n[]\nDONE\n", encoding="utf-8")
            (exp_dir / "audit_meta.json").write_text(
                json.dumps({
                    "case_id": body["case_id"],
                    "as_of": body["as_of"],
                    "ok": True,
                    "prior_moat_anchor_exists": False,
                    "ring_results": {
                        "3r": {"ok": True, "lint": {"ok": True, "fail_count": 0}, "report_relpath": "reports/01_3r_IBM_2014.md", "raw_result_relpath": "raw_results/3r_result.md"},
                        "risk-scan": {"ok": True, "lint": {"ok": True, "fail_count": 0}, "report_relpath": "reports/02_risk_scan_IBM_2014.md", "raw_result_relpath": "raw_results/risk-scan_result.md"},
                    },
                }),
                encoding="utf-8",
            )
            return {"run": {"id": "run-mock-1", "status": "running"}}
        if method == "GET" and url.endswith("/api/research/runs/run-mock-1"):
            return {
                "run": {
                    "id": "run-mock-1",
                    "status": "done",
                    "archive_dir": posted_bodies[-1]["export_audit_dir"],
                    "l0_passed": True,
                }
            }
        raise AssertionError(f"Unexpected HTTP call: {method} {url}")

    monkeypatch.setattr(rr, "_ai_desk_http", fake_http)
    case = CaseSpec(
        case_id="us_ibm_2015",
        symbol="usIBM",
        name="IBM",
        market="us",
        split="train",
        observation_dates=["2015-03-02"],
        forbidden_future_regex="Red Hat",
        ground_truth={"true_class": "negative", "true_moat_trajectory": "eroding"},
    )
    res = rr.run_case_dynamic(case, work_root=work_root, run_tag="http_test", transport="ai-desk", poll_interval=0.01)
    assert res["final_action"] == "CONCLUDE"
    assert len(posted_bodies) == 1
    assert posted_bodies[0]["as_of"] == "2015-03-02"
    assert posted_bodies[0]["no_prior_context"] is True
    assert posted_bodies[0]["engine"] == "geminidock"
    assert res["steps"][0]["integrity"]["prior_clean"] is True
    assert res["steps"][0]["integrity"]["web_ok"] is True
    assert res["steps"][0]["integrity"]["lint_ok"] is True


def test_resolve_peer_bundles_relocates_stale_and_relative_paths(tmp_path: Path) -> None:
    import run_rehearsal as rr
    from schema import CaseSpec

    work_root = tmp_path / "work"
    cap_dir = work_root / "capsules" / "us_ibm_2015" / "2015-03-02"
    cap_dir.mkdir(parents=True)

    p_orcl = work_root / "peers" / "usORCL" / "2015-03-02" / "bundle.json"
    p_msft = work_root / "peers" / "usMSFT" / "2015-03-02" / "bundle.json"
    p_orcl.parent.mkdir(parents=True)
    p_msft.parent.mkdir(parents=True)
    p_orcl.write_text("{}", encoding="utf-8")
    p_msft.write_text("{}", encoding="utf-8")

    case = CaseSpec(
        case_id="us_ibm_2015",
        symbol="usIBM",
        name="IBM",
        market="us",
        split="train",
        observation_dates=["2015-03-02"],
        forbidden_future_regex="Red Hat",
        ground_truth={"true_class": "negative", "true_moat_trajectory": "eroding"},
        peer_symbols=["usORCL", "usMSFT"],
    )

    # Case A: stale host absolute paths relocate into work_root/peers/...
    (cap_dir / "capsule_meta.json").write_text(
        json.dumps({
            "peer_bundles": [
                "/nonexistent/.cache/invest-rehearsal/peers/usORCL/2015-03-02/bundle.json",
                "/nonexistent/.cache/invest-rehearsal/peers/usMSFT/2015-03-02/bundle.json",
            ]
        }),
        encoding="utf-8",
    )
    assert rr._resolve_peer_bundles(case, "2015-03-02", cap_dir, work_root) == [str(p_orcl), str(p_msft)]

    # Case B: peer_bundles_rel resolves against work_root
    (cap_dir / "capsule_meta.json").write_text(
        json.dumps({"peer_bundles_rel": ["peers/usORCL/2015-03-02/bundle.json"]}),
        encoding="utf-8",
    )
    assert rr._resolve_peer_bundles(case, "2015-03-02", cap_dir, work_root) == [str(p_orcl)]

    # Case C: absent capsule_meta.json falls back to case.peer_symbols
    (cap_dir / "capsule_meta.json").unlink()
    assert rr._resolve_peer_bundles(case, "2015-03-02", cap_dir, work_root) == [str(p_orcl), str(p_msft)]


def test_run_case_dynamic_ai_desk_dry_run(tmp_path: Path, monkeypatch) -> None:
    import run_rehearsal as rr
    from schema import CaseSpec

    work_root = tmp_path / "work"
    cap_dir = work_root / "capsules" / "us_ibm_2015" / "2015-03-02"
    cap_dir.mkdir(parents=True)
    (cap_dir / "bundle.json").write_text("{}", encoding="utf-8")
    (cap_dir / "manifest.json").write_text("{}", encoding="utf-8")
    (cap_dir / "ir_materials").mkdir()

    p_orcl = work_root / "peers" / "usORCL" / "2015-03-02" / "bundle.json"
    p_orcl.parent.mkdir(parents=True)
    p_orcl.write_text("{}", encoding="utf-8")
    (cap_dir / "capsule_meta.json").write_text(
        json.dumps({"peer_bundles": ["/stale/.cache/invest-rehearsal/peers/usORCL/2015-03-02/bundle.json"]}),
        encoding="utf-8",
    )

    posted_bodies: list[dict] = []

    def fake_http(method: str, url: str, body: dict | None = None, timeout: float = 30.0) -> dict:
        if method == "POST" and url.endswith("/api/research/runs"):
            posted_bodies.append(dict(body or {}))
            return {"run": {"id": "run-dry-1", "status": "running"}}
        if method == "GET" and url.endswith("/api/research/runs/run-dry-1"):
            return {"run": {"id": "run-dry-1", "status": "done", "archive_dir": posted_bodies[-1]["export_audit_dir"]}}
        raise AssertionError(f"Unexpected HTTP call: {method} {url}")

    monkeypatch.setattr(rr, "_ai_desk_http", fake_http)
    case = CaseSpec(
        case_id="us_ibm_2015",
        symbol="usIBM",
        name="IBM",
        market="us",
        split="train",
        observation_dates=["2015-03-02"],
        forbidden_future_regex="Red Hat",
        ground_truth={"true_class": "negative", "true_moat_trajectory": "eroding"},
        peer_symbols=["usORCL"],
    )
    res = rr.run_case_dynamic(
        case, work_root=work_root, run_tag="http_dry", dry_run=True, transport="ai-desk", poll_interval=0.01
    )
    assert res["final_action"] == "DRY_RUN_OK"
    assert res["steps"][0]["dry_run"] is True
    assert len(posted_bodies) == 1
    assert posted_bodies[0]["dry_run"] is True
    assert posted_bodies[0]["as_of"] == "2015-03-02"
    assert posted_bodies[0]["no_prior_context"] is True
    assert posted_bodies[0]["peers"] == [str(p_orcl)]


def test_resolve_transport_uses_ai_desk_for_dry_run_without_cli(monkeypatch, tmp_path: Path) -> None:
    import run_rehearsal as rr

    monkeypatch.setattr(rr, "GEMINIDOCK_BIN", tmp_path / "missing_geminidock")
    assert rr._resolve_transport("auto", dry_run=True) == "ai-desk"
