"""云端稿（无 Python 执行端）交付形态：lint_report 必须放行「手算台账」稿、拦住引用脚本的稿。"""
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


def test_cloud_sample_is_really_script_free_in_section_10():
    """样例的「十、」节不得出现任何 *.py（云端没有脚本可调）。"""
    text = SAMPLE.read_text(encoding="utf-8")
    sec = text.split("## 十、")[1].split("## 十一、")[0]
    assert ".py" not in sec


def test_cloud_mode_rejects_report_citing_scripts(tmp_path):
    """同一份稿把台账换成脚本命令 → 云端模式必须 FAIL 并点名脚本。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, rest = text.split("## 十、", 1)
    _, tail = rest.split("## 十一、", 1)
    bad = head + "## 十、资料链接\n\n- 自算：`python3 scripts/calc_verify.py bundle.json`\n\n## 十一、" + tail
    p = tmp_path / "bad.md"
    p.write_text(bad, encoding="utf-8")
    proc = run(p)
    assert proc.returncode == 1
    assert "F3" in proc.stdout and "calc_verify.py" in proc.stdout
