"""risk-scan Python 3.10 沙箱兼容、云端清单、预检入口、跨 skill 差集与零本机路径扫描测试。"""
from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SKILLS_ROOT = SKILL_DIR.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
CALC_DIR = SKILL_DIR / "calculators"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"
CLOUD_MANIFEST = SKILL_DIR / "cloud-manifest.txt"
RUN_BUNDLE = CALC_DIR / "run_bundle.py"
REQUIREMENTS_DIFF = SKILLS_ROOT / "invest-shared" / "scripts" / "requirements_diff.py"
ET_SAMPLE_BUNDLE = SKILLS_ROOT / "earnings-teardown" / "examples" / "sample-bundle.json"
ET_CN_REQ = SKILLS_ROOT / "earnings-teardown" / "markets" / "cn" / "requirements.md"
RS_CN_REQ = SKILL_DIR / "markets" / "cn" / "requirements.md"

LOCAL_ABS_PATH_RE = re.compile(r"""(?:^|[\s(（`"'=])(?:~/|/Users/|/home/)""")


def _cli_targets():
    scripts = sorted(p for p in SCRIPTS_DIR.glob("*.py") if not p.name.startswith("_"))
    calcs = [
        CALC_DIR / "run_bundle.py",
        CALC_DIR / "calc_solvency.py",
        CALC_DIR / "calc_fin_sub_ocf.py",
        CALC_DIR / "calc_layer1_signals.py",
    ]
    return scripts + calcs


@pytest.mark.parametrize(
    "script_path",
    _cli_targets(),
    ids=lambda p: f"{p.parent.name}/{p.name}",
)
def test_all_risk_scan_cli_scripts_help_exit_zero(script_path):
    """scripts/*.py 与 calculators/{run_bundle,calc_solvency,calc_fin_sub_ocf}.py --help 均 exit 0。"""
    proc = subprocess.run(
        [sys.executable, str(script_path), "--help"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"{script_path} --help failed (exit {proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_cloud_manifest_entries_exist_unique_and_exclude_local_only():
    """cloud-manifest.txt 条目存在、唯一、不越界，且不含本机编排/历史归档文件。"""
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

    excluded = (
        "references/local-orchestration.md",
        "references/CHANGELOG.md",
        "references/DISTILLED.md",
    )
    for forbidden in excluded:
        assert forbidden not in lines, f"cloud-manifest.txt 不得包含 {forbidden}"
    assert not any(rel.startswith("templates/archive/") for rel in lines)


def test_run_bundle_check_only_valid_missing_and_skip_validate(tmp_path):
    """run_bundle.py --check-only 合规 exit 0；缺 blocking 字段 exit 2 并提示差集命令；--skip-validate 放行。"""
    ok_proc = subprocess.run(
        [sys.executable, str(RUN_BUNDLE), str(SAMPLE_BUNDLE), "--check-only"],
        capture_output=True,
        text=True,
    )
    assert ok_proc.returncode == 0, f"stderr={ok_proc.stderr}\nstdout={ok_proc.stdout}"
    assert "通过" in ok_proc.stdout

    doc = copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))
    doc["fields"].pop("current_assets", None)
    doc["fields"].pop("interest_bearing_debt", None)
    bad_bundle = tmp_path / "missing_blocking.json"
    bad_bundle.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    bad_proc = subprocess.run(
        [sys.executable, str(RUN_BUNDLE), str(bad_bundle), "--check-only"],
        capture_output=True,
        text=True,
    )
    assert bad_proc.returncode == 2, f"期望 exit 2，实际 {bad_proc.returncode}\nstderr={bad_proc.stderr}"
    assert "requirements_diff.py" in bad_proc.stderr
    assert "markets/cn/requirements.md" in bad_proc.stderr

    skip_proc = subprocess.run(
        [sys.executable, str(RUN_BUNDLE), str(bad_bundle), "--skip-validate", "--json"],
        capture_output=True,
        text=True,
    )
    assert skip_proc.returncode == 0, f"stderr={skip_proc.stderr}\nstdout={skip_proc.stdout}"
    payload = json.loads(skip_proc.stdout)
    assert "solvency" in payload and "layer2" in payload


def test_requirements_diff_earnings_teardown_to_risk_scan_cn():
    """跨 skill 差集实测：拆解 CN 示例包过 risk-scan CN 需求单，--strict exit 1 并报出预期 blocking 缺口。"""
    proc = subprocess.run(
        [
            sys.executable,
            str(REQUIREMENTS_DIFF),
            str(ET_SAMPLE_BUNDLE),
            "--src",
            str(ET_CN_REQ),
            "--dst",
            str(RS_CN_REQ),
            "--strict",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1, f"期望 --strict 有 blocking 缺口时 exit 1，实际 {proc.returncode}"
    assert "B 单缺口：" in proc.stdout
    for expected_missing in (
        "current_assets",
        "current_liabilities",
        "interest_bearing_debt",
        "accounts_payable",
    ):
        assert expected_missing in proc.stdout, f"差集输出缺少预期 blocking 缺口 {expected_missing}"


def test_risk_scan_zero_local_absolute_paths():
    """零本机绝对路径机械扫描：skills/risk-scan/ 内全部 .md/.py（跳过 tests 与 __pycache__）零命中。"""
    hits = []
    for path in sorted(SKILL_DIR.rglob("*")):
        if not path.is_file() or path.suffix not in (".md", ".py"):
            continue
        rel = path.relative_to(SKILL_DIR)
        if "tests" in rel.parts or "__pycache__" in rel.parts:
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if LOCAL_ABS_PATH_RE.search(line):
                hits.append(f"{rel}:{lineno}: {line.strip()[:100]}")
    assert not hits, "发现残留本机绝对路径：\n" + "\n".join(hits)


def test_check_paths_catches_miswritten_shared_prefix(tmp_path):
    """check_paths.py 必须捕获误写的 shared/attribution-protocol.md 并判 MISS（exit 1）。"""
    bad_doc = tmp_path / "bad_skill.md"
    bad_doc.write_text(
        "合法引用：../invest-shared/attribution-protocol.md\n"
        "误写死链：shared/attribution-protocol.md\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "check_paths.py"), "--skill", str(bad_doc)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1, f"期望 exit 1，实际 {proc.returncode}\n{proc.stdout}\n{proc.stderr}"
    assert "OK  ../invest-shared/attribution-protocol.md" in proc.stdout
    assert "MISS shared/attribution-protocol.md" in proc.stdout
    assert "MISS=1" in proc.stdout


def test_check_paths_all_docs_zero_missing():
    """check_paths.py --all-docs 覆盖全部核心文档且 exit 0、MISS=0。"""
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "check_paths.py"), "--all-docs"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "SUMMARY: OK=" in proc.stdout and "MISS=0" in proc.stdout
    for expected in (
        "SKILL.md:",
        "data-requirements.md:",
        "markets/cn/requirements.md:",
        "references/rules-methodology.md:",
        "templates/report-template.md:",
        "adapters/industry-red-flags.md:",
    ):
        assert expected in proc.stdout, f"--all-docs 输出缺少 {expected}"
    assert not (SKILL_DIR / "references" / "output-format.md").exists()
    assert not (SKILL_DIR / "references" / "pitfalls-full.md").exists()


def test_skill_md_slimmed_and_no_legacy_markers():
    """SKILL.md 行数 ≤220 且不含误写 shared/attribution-protocol.md 与旧版 [PASS]/[WARN]/[FAIL]。"""
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    lines = text.splitlines()
    assert len(lines) <= 220, f"SKILL.md 行数 {len(lines)} 超过 220 上限"
    assert not re.search(r"(?<![A-Za-z0-9_./-])shared/attribution-protocol\.md", text)
    for legacy in ("[PASS]", "[WARN]", "[FAIL]"):
        assert legacy not in text, f"SKILL.md 不应残留旧版标记 {legacy}"


def test_run_bundle_works_without_pandas_or_numpy():
    """裸 python3 无 pandas/numpy 时，run_bundle.py 纯标准库回退与 pandas 产出一致（exit 0）。"""
    pd_proc = subprocess.run(
        [sys.executable, str(RUN_BUNDLE), str(SAMPLE_BUNDLE), "--json"],
        capture_output=True,
        text=True,
    )
    assert pd_proc.returncode == 0, pd_proc.stderr

    # Run in subprocess that blocks pandas & numpy before importing run_bundle
    code = (
        "import runpy, sys; "
        "sys.modules['pandas'] = None; sys.modules['numpy'] = None; "
        "script = sys.argv[1]; "
        "sys.argv = [script, sys.argv[2], '--json']; "
        "runpy.run_path(script, run_name='__main__')"
    )
    std_proc = subprocess.run(
        [sys.executable, "-c", code, str(RUN_BUNDLE), str(SAMPLE_BUNDLE)],
        capture_output=True,
        text=True,
    )
    assert std_proc.returncode == 0, f"stderr={std_proc.stderr}\nstdout={std_proc.stdout}"
    assert json.loads(std_proc.stdout) == json.loads(pd_proc.stdout)

