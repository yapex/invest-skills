"""跨 skill 需求单差集（requirements_diff.py）：按 A 备的包过 B 还缺什么。"""
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "requirements_diff.py"   # skills/invest-shared/scripts/

REQ_A = """# A
```json
{"required": [
  {"field": "operating_revenue", "min_periods": 1},
  {"field": "operating_cost", "min_periods": 1}
]}
```
"""
REQ_B = """# B
```json
{"required": [
  {"field": "operating_revenue", "min_periods": 1},
  {"field": "current_liabilities", "min_periods": 2},
  {"field": "interest_expense", "min_periods": 3, "severity": "blocking"},
  {"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 2}
]}
```
"""


def _bundle(**extra):
    fields = {
        "operating_revenue": {"unit": "CNY_mn", "values": {"FY2026Q3": {"value": 100.0}}},
        "operating_cost": {"unit": "CNY_mn", "values": {"FY2026Q3": {"value": 60.0}}},
        "contract_liab": {"unit": "CNY_mn", "values": {"FY2026Q3": {"value": 5.0}}},
    }
    fields.update(extra)
    return {"meta": {"market": "cn", "currency": "CNY"}, "fields": fields, "issues": []}


def run(tmp_path, bundle, strict=False):
    b = tmp_path / "b.json"
    b.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "a.md").write_text(REQ_A, encoding="utf-8")
    (tmp_path / "b.md").write_text(REQ_B, encoding="utf-8")
    cmd = [sys.executable, str(SCRIPT), str(b), "--src", str(tmp_path / "a.md"), "--dst", str(tmp_path / "b.md")]
    if strict:
        cmd.append("--strict")
    return subprocess.run(cmd, capture_output=True, text=True)


def test_reports_gaps_and_fields_a_never_asked(tmp_path):
    proc = run(tmp_path, _bundle())
    assert proc.returncode == 0, proc.stderr
    assert "缺口 3 项" in proc.stdout                     # current_liabilities / interest_expense / any_of 组
    assert "A 单根本没要求" in proc.stdout
    assert "current_liabilities" in proc.stdout and "interest_expense" in proc.stdout


def test_fully_compliant_bundle_says_so(tmp_path):
    b = _bundle(**{"contract_liab": {"unit": "CNY_mn", "values": {
                       "FY2026Q3": {"value": 5.0}, "FY2026H1": {"value": 6.0}}},
                  "current_liabilities": {"unit": "CNY_mn", "values": {
                       "FY2026Q3": {"value": 1.0}, "FY2026H1": {"value": 2.0}}},
                  "interest_expense": {"unit": "CNY_mn", "values": {
                       "FY2026Q3": {"value": 1.0}, "FY2026H1": {"value": 2.0}, "FY2026Q1": {"value": 3.0}}}})
    proc = run(tmp_path, b)
    assert "本包同时满足两份需求单" in proc.stdout


def test_strict_exits_1_when_blocking_gaps(tmp_path):
    proc = run(tmp_path, _bundle(), strict=True)
    assert proc.returncode == 1
