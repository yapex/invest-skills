"""云端稿交付形态：lint_report 支持手算台账与 calc_verify.py 实算留痕双正证据，且拦住仅口头声称脚本或未上云脚本。"""
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "lint_report.py"
SAMPLE = SKILL_DIR / "examples" / "cloud-report-sample.md"


def run(md):
    return subprocess.run([sys.executable, str(SCRIPT), "--md", str(md)],
                          capture_output=True, text=True)


def test_cloud_sample_passes_lint_with_ledger():
    proc = run(SAMPLE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS  F3" in proc.stdout
    assert "手算台账" in SAMPLE.read_text(encoding="utf-8")


def test_cloud_sample_is_really_script_free_in_sources_section():
    """样例走手算台账示范路径，「十三、资料链接与手算台账」节不得出现 *.py。"""
    text = SAMPLE.read_text(encoding="utf-8")
    sec = text.split("## 十三、")[1].split("## 十四、")[0]
    assert ".py" not in sec


def test_cloud_mode_rejects_bare_script_claim_without_formula(tmp_path):
    """仅声称执行 calc_verify.py 但缺少可复核算式 → 云端模式必须 FAIL 并点名脚本。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, rest = text.split("## 十三、", 1)
    _, tail = rest.split("## 十四、", 1)
    bad = head + "## 十三、资料链接与自算留痕\n\n- 自算：`python3 scripts/calc_verify.py bundle.json`\n\n## 十四、" + tail
    p = tmp_path / "bad.md"
    p.write_text(bad, encoding="utf-8")
    proc = run(p)
    assert proc.returncode == 1
    assert "F3" in proc.stdout and "calc_verify.py" in proc.stdout


def test_cloud_mode_accepts_calc_verify_with_formula(tmp_path):
    """云端沙箱实跑 calc_verify.py：命令（含输入 JSON）+ 可复核算式 → PASS。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, rest = text.split("## 十三、", 1)
    _, tail = rest.split("## 十四、", 1)
    good = (
        head
        + "## 十三、资料链接与自算留痕\n\n"
        + "- 命令：`python3 scripts/calc_verify.py raw_inputs.json --period FY2026Q3`\n"
        + "- 算式：毛利率 = (100.00 - 62.00) / 100.00 = 38.00%\n\n"
        + "## 十四、"
        + tail
    )
    p = tmp_path / "good.md"
    p.write_text(good, encoding="utf-8")
    proc = run(p)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS  F3" in proc.stdout
