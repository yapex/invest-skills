"""earnings-teardown Python 3.10 沙箱兼容、文档路径巡检、零本机路径扫描、跨 skill 差集与离线核验测试。"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SKILLS_ROOT = SKILL_DIR.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"
CALC_VERIFY = SCRIPTS_DIR / "calc_verify.py"
CHECK_PATHS = SCRIPTS_DIR / "check_paths.py"
REQUIREMENTS_DIFF = SKILLS_ROOT / "invest-shared" / "scripts" / "requirements_diff.py"
ET_CN_REQ = SKILL_DIR / "markets" / "cn" / "requirements.md"
RS_SAMPLE_BUNDLE = SKILLS_ROOT / "risk-scan" / "examples" / "sample-bundle.json"
RS_CN_REQ = SKILLS_ROOT / "risk-scan" / "markets" / "cn" / "requirements.md"

LOCAL_ABS_PATH_RE = re.compile(r"""(?:^|[\s(（`"'=])(?:~/|/Users/|/home/)""")


def _cli_scripts():
    return sorted(
        p for p in SCRIPTS_DIR.glob("*.py")
        if not p.name.startswith("_")
    )


@pytest.mark.parametrize("script_path", _cli_scripts(), ids=lambda p: p.name)
def test_all_earnings_teardown_scripts_help_exit_zero(script_path):
    """skills/earnings-teardown/scripts/*.py（跳过 _*.py）--help 在当前解释器下均 exit 0。"""
    proc = subprocess.run(
        [sys.executable, str(script_path), "--help"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"{script_path.name} --help failed (exit {proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_check_paths_all_docs_zero_missing():
    """check_paths.py --all-docs 覆盖全部核心文档且 exit 0、MISS=0。"""
    proc = subprocess.run(
        [sys.executable, str(CHECK_PATHS), "--all-docs"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "SUMMARY: OK=" in proc.stdout and "MISS=0" in proc.stdout
    for expected in (
        "SKILL.md:",
        "data-requirements.md:",
        "markets/cn/requirements.md:",
        "markets/hk/requirements.md:",
        "markets/us/requirements.md:",
        "references/rules-numeric.md:",
        "references/rules-methodology.md:",
        "references/report-narrative.md:",
        "references/raw_inputs.md:",
        "adapters/us-megacap.md:",
        "adapters/deep-interactive.md:",
    ):
        assert expected in proc.stdout, f"--all-docs 输出缺少 {expected}"


def test_check_paths_catches_miswritten_shared_prefix(tmp_path):
    """check_paths.py 必须捕获误写的 shared/attribution-protocol.md 并判 MISS（exit 1）。"""
    bad_doc = tmp_path / "bad_skill.md"
    bad_doc.write_text(
        "合法引用：../invest-shared/attribution-protocol.md\n"
        "误写死链：shared/attribution-protocol.md\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, str(CHECK_PATHS), "--skill", str(bad_doc)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1, f"期望 exit 1，实际 {proc.returncode}\n{proc.stdout}\n{proc.stderr}"
    assert "OK  ../invest-shared/attribution-protocol.md" in proc.stdout
    assert "MISS shared/attribution-protocol.md" in proc.stdout
    assert "MISS=1" in proc.stdout


def test_earnings_teardown_zero_local_absolute_paths():
    """零本机绝对路径机械扫描：skills/earnings-teardown/ 下全部 .md/.py（跳过 tests/、__pycache__/、CHANGELOG.md）零命中。"""
    hits = []
    for path in sorted(SKILL_DIR.rglob("*")):
        if not path.is_file() or path.suffix not in (".md", ".py"):
            continue
        rel = path.relative_to(SKILL_DIR)
        if "tests" in rel.parts or "__pycache__" in rel.parts or path.name == "CHANGELOG.md":
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if LOCAL_ABS_PATH_RE.search(line):
                hits.append(f"{rel}:{lineno}: {line.strip()[:100]}")
    assert not hits, "发现残留本机绝对路径：\n" + "\n".join(hits)


def test_requirements_diff_risk_scan_bundle_to_earnings_teardown_cn():
    """跨 skill 差集实测：risk-scan CN 示例包过 earnings-teardown CN 需求单，--strict exit 1 并报出预期缺口。"""
    proc = subprocess.run(
        [
            sys.executable,
            str(REQUIREMENTS_DIFF),
            str(RS_SAMPLE_BUNDLE),
            "--src",
            str(RS_CN_REQ),
            "--dst",
            str(ET_CN_REQ),
            "--strict",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1, f"期望 --strict 存在 blocking 缺口时 exit 1，实际 {proc.returncode}\n{proc.stdout}"
    assert "B 单缺口：" in proc.stdout
    for expected_missing in (
        "parent_net_profit",
        "operating_cash_flow",
        "total_revenue",
        "weighted_avg_shares",
    ):
        assert expected_missing in proc.stdout, f"差集输出缺少预期缺口 {expected_missing}"


def test_calc_verify_sample_bundle_runs_offline():
    """calc_verify.py examples/sample-bundle.json --period 2026Q3 离线单命令完整跑通（exit 0）。"""
    proc = subprocess.run(
        [sys.executable, str(CALC_VERIFY), str(SAMPLE_BUNDLE), "--period", "2026Q3"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    for marker in (
        "== 拆解核验 ==",
        "毛利率:",
        "FCF:",
        "== 排雷/穿透核验 ==",
        "== 会计恒等式（硬闸） ==",
    ):
        assert marker in proc.stdout, f"calc_verify 输出缺少 {marker}"
