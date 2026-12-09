"""3r-framework Python 3.10 沙箱兼容、云端清单、统一预检入口与跨 skill 差集测试。"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SKILLS_ROOT = SKILL_DIR.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"
CLOUD_MANIFEST = SKILL_DIR / "cloud-manifest.txt"
RUN_3R_CHECK = SCRIPTS_DIR / "run_3r_check.py"
REQUIREMENTS_DIFF = SKILLS_ROOT / "invest-shared" / "scripts" / "requirements_diff.py"
ET_SAMPLE_BUNDLE = SKILLS_ROOT / "earnings-teardown" / "examples" / "sample-bundle.json"
ET_CN_REQ = SKILLS_ROOT / "earnings-teardown" / "markets" / "cn" / "requirements.md"
R3_CN_REQ = SKILL_DIR / "markets" / "cn" / "requirements.md"


def _cli_scripts():
    return sorted(
        p for p in SCRIPTS_DIR.glob("*.py")
        if not p.name.startswith("_")
    )


@pytest.mark.parametrize("script_path", _cli_scripts(), ids=lambda p: p.name)
def test_all_3r_scripts_help_exit_zero(script_path):
    """skills/3r-framework/scripts/*.py（含 run_3r_check.py）--help 在当前解释器下均 exit 0。"""
    proc = subprocess.run(
        [sys.executable, str(script_path), "--help"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"{script_path.name} --help failed (exit {proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_cloud_manifest_entries_exist_and_unique():
    """cloud-manifest.txt 列出的所有路径存在、无重复且全部位于 skill 目录内。"""
    assert CLOUD_MANIFEST.is_file(), f"缺少 {CLOUD_MANIFEST}"
    lines = [
        line.strip()
        for line in CLOUD_MANIFEST.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lines, "cloud-manifest.txt 不能为空"
    assert len(lines) == len(set(lines)), "cloud-manifest.txt 存在重复条目"

    skill_root = SKILL_DIR.resolve()
    missing = []
    escaped = []
    for rel in lines:
        target = (SKILL_DIR / rel).resolve()
        if skill_root not in target.parents:
            escaped.append(rel)
        elif not target.is_file():
            missing.append(rel)
    assert not escaped, f"cloud-manifest.txt 含越界路径: {escaped}"
    assert not missing, f"cloud-manifest.txt 存在缺失文件: {missing}"


def test_run_3r_check_valid_bundle_check_only():
    """合规示例包 --check-only 预检通过并 exit 0。"""
    proc = subprocess.run(
        [sys.executable, str(RUN_3R_CHECK), str(SAMPLE_BUNDLE), "--check-only"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "consistency.py" not in proc.stdout


def test_run_3r_check_valid_bundle_full_pipeline():
    """合规示例包默认模式：预检 + 6 个核心计算器全部 exit 0 且分段输出齐全。"""
    proc = subprocess.run(
        [sys.executable, str(RUN_3R_CHECK), str(SAMPLE_BUNDLE)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    for name in (
        "consistency.py",
        "pricing_power.py",
        "gold_content.py",
        "shareholder_return.py",
        "roiic.py",
        "pe_percentile.py",
    ):
        assert name in proc.stdout, f"缺少 {name} 分段输出"
    assert "6/6 个核心计算器全部完成" in proc.stdout


def test_run_3r_check_missing_required_exits_2_with_diff_hint(tmp_path):
    """缺必需字段包默认 exit 2，并打印缺字段清单与 requirements_diff.py 排查命令。"""
    doc = copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))
    doc["fields"].pop("dividends_paid", None)
    doc["fields"].pop("interest_bearing_debt", None)
    bad_bundle = tmp_path / "missing_required.json"
    bad_bundle.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(RUN_3R_CHECK), str(bad_bundle)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2, f"期望 exit 2，实际 {proc.returncode}\nstderr={proc.stderr}"
    assert "requirements_diff.py" in proc.stderr
    assert "dividends_paid" in proc.stderr or "interest_bearing_debt" in proc.stderr


def test_run_3r_check_skip_validate_bypasses_preflight(tmp_path):
    """缺必需字段包显式传 --skip-validate 可绕过预检进入下游计算。"""
    doc = copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))
    doc["fields"].pop("interest_bearing_debt", None)
    degraded_bundle = tmp_path / "degraded.json"
    degraded_bundle.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(RUN_3R_CHECK), str(degraded_bundle), "--skip-validate"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "--skip-validate" in proc.stderr
    assert "consistency.py" in proc.stdout
    assert "pe_percentile.py" in proc.stdout


def test_requirements_diff_earnings_teardown_to_3r_cn():
    """跨 skill 差集实测：拆解 CN 示例包过 3R CN 需求单报出预期缺口，--strict 时 exit 1。"""
    proc = subprocess.run(
        [
            sys.executable,
            str(REQUIREMENTS_DIFF),
            str(ET_SAMPLE_BUNDLE),
            "--src",
            str(ET_CN_REQ),
            "--dst",
            str(R3_CN_REQ),
            "--strict",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1, f"期望 --strict 存在 blocking 缺口时 exit 1，实际 {proc.returncode}"
    assert "B 单缺口：" in proc.stdout
    for expected_missing in (
        "deduct_profit",
        "dividends_paid",
        "buyback_paid",
        "interest_bearing_debt",
    ):
        assert expected_missing in proc.stdout, f"差集输出缺少预期缺口 {expected_missing}"
