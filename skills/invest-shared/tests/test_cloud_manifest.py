"""invest-shared 云端交付清单与跨 skill 隔离云端闭环测试（Python 3.10+ 兼容）。"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SHARED_DIR = Path(__file__).resolve().parents[1]
SKILLS_ROOT = SHARED_DIR.parent
CLOUD_MANIFEST = SHARED_DIR / "cloud-manifest.txt"
BUSINESS_SKILLS = ("3r-framework", "earnings-teardown", "risk-scan")

LOCAL_ONLY_EXACT = (
    "paths.py",
    "platform.toml",
    "platform-adapters.md",
    "archiving.md",
    "charting.md",
    "gate-and-context.md",
    "invest-agent-rules.md",
    "triage-checklist.md",
    "triage-regression.md",
    "scripts/triage_check.py",
    "scripts/record_audit_metrics.py",
    "scripts/check_sources.py",
    "scripts/migrate_keys.py",
    "scripts/check_env.py",
    "textnorm.py",
)


def _read_manifest(manifest_path: Path) -> list[str]:
    return [
        line.strip()
        for line in manifest_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def _copy_manifest(src_skill: Path, dst_skill: Path) -> None:
    manifest = src_skill / "cloud-manifest.txt"
    assert manifest.is_file(), f"缺少 {manifest}"
    for rel in _read_manifest(manifest):
        target = dst_skill / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_skill / rel, target)


def _clean_cloud_env() -> dict[str, str]:
    return {
        k: v
        for k, v in os.environ.items()
        if k not in ("INVEST_SHARED_HOME", "PYTHONPATH")
    }


def test_invest_shared_cloud_manifest_valid_and_excludes_local_only():
    """invest-shared/cloud-manifest.txt 每行存在、无重复、无越界、无通配符且不含本机专属文件。"""
    assert CLOUD_MANIFEST.is_file(), f"缺少 {CLOUD_MANIFEST}"
    raw_text = CLOUD_MANIFEST.read_text(encoding="utf-8")
    for wc in ("*", "?", "["):
        assert wc not in raw_text, f"cloud-manifest.txt 不得包含通配符 {wc!r}"

    lines = _read_manifest(CLOUD_MANIFEST)
    assert lines, "cloud-manifest.txt 不能为空"
    assert len(lines) == len(set(lines)), "cloud-manifest.txt 存在重复条目"

    shared_root = SHARED_DIR.resolve()
    escaped = []
    missing = []
    for rel in lines:
        target = (SHARED_DIR / rel).resolve()
        if shared_root not in target.parents:
            escaped.append(rel)
        elif not target.is_file():
            missing.append(rel)
    assert not escaped, f"cloud-manifest.txt 含越界路径: {escaped}"
    assert not missing, f"cloud-manifest.txt 存在缺失文件: {missing}"

    line_set = set(lines)
    for forbidden in LOCAL_ONLY_EXACT:
        assert forbidden not in line_set, f"cloud-manifest.txt 不得包含本机专属文件: {forbidden}"
        assert Path(forbidden).name not in {Path(x).name for x in lines}, (
            f"cloud-manifest.txt 不得以其他路径包含本机专属文件: {forbidden}"
        )
    assert not any(Path(rel).name.startswith("triage-") for rel in lines), (
        "cloud-manifest.txt 不得包含 triage-*.md"
    )


@pytest.mark.parametrize("skill_name", BUSINESS_SKILLS)
def test_cloud_manifest_joint_isolation_runs_validate_and_lint(tmp_path, skill_name):
    """将 invest-shared 与三大业务 skill 的 cloud-manifest 拷入隔离空目录，均能跑通 validate_market 与 lint_report。"""
    cloud_skills = tmp_path / "skills"
    cloud_shared = cloud_skills / "invest-shared"
    _copy_manifest(SHARED_DIR, cloud_shared)
    for forbidden in LOCAL_ONLY_EXACT:
        assert not (cloud_shared / forbidden).exists(), f"隔离目录不应存在本机专属文件: {forbidden}"

    cloud_skill = cloud_skills / skill_name
    _copy_manifest(SKILLS_ROOT / skill_name, cloud_skill)
    env = _clean_cloud_env()

    vm_proc = subprocess.run(
        [sys.executable, "scripts/validate_market.py", "examples/sample-bundle.json"],
        cwd=str(cloud_skill),
        env=env,
        capture_output=True,
        text=True,
    )
    assert vm_proc.returncode == 0, (
        f"[{skill_name}] validate_market.py failed (exit {vm_proc.returncode}):\n"
        f"STDOUT:\n{vm_proc.stdout}\nSTDERR:\n{vm_proc.stderr}"
    )

    lint_proc = subprocess.run(
        [sys.executable, "scripts/lint_report.py", "--md", "examples/cloud-report-sample.md"],
        cwd=str(cloud_skill),
        env=env,
        capture_output=True,
        text=True,
    )
    assert lint_proc.returncode == 0, (
        f"[{skill_name}] lint_report.py failed (exit {lint_proc.returncode}):\n"
        f"STDOUT:\n{lint_proc.stdout}\nSTDERR:\n{lint_proc.stderr}"
    )

    if skill_name == "earnings-teardown":
        calc_proc = subprocess.run(
            [sys.executable, "scripts/calc_verify.py", "examples/sample-bundle.json", "--period", "2026Q3"],
            cwd=str(cloud_skill),
            env=env,
            capture_output=True,
            text=True,
        )
        assert calc_proc.returncode == 0, (
            f"[{skill_name}] calc_verify.py failed (exit {calc_proc.returncode}):\n"
            f"STDOUT:\n{calc_proc.stdout}\nSTDERR:\n{calc_proc.stderr}"
        )
        assert "== 拆解核验 ==" in calc_proc.stdout


def test_triage_examples_moved_out_of_scripts():
    """L1 溯源案例文件已迁至 examples/，scripts/ 下不再混放这两份案例文件。"""
    for filename in ("triage_lexicon-tencent.txt", "triage_samples-tencent-q3.md"):
        assert (SHARED_DIR / "examples" / filename).is_file(), f"缺少 examples/{filename}"
        assert not (SHARED_DIR / "scripts" / filename).exists(), f"scripts/ 下仍残留 {filename}"
