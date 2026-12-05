"""3R 云端报告自动化验收器测试：双向验证 T1–T3 / S1–S5 / V1 与 CLI 行为。

按文件路径以独立模块名 `r3_report_assertions` 加载本 skill 的 `report_assertions.py`，
避免与兄弟 skill `earnings-teardown/scripts/report_assertions.py` 在全仓 pytest 下冲突。
"""
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "lint_report.py"
ASSERTIONS_PATH = SKILL_DIR / "scripts" / "report_assertions.py"
SAMPLE = SKILL_DIR / "examples" / "cloud-report-sample.md"


def _load_r3_assertions():
    spec = importlib.util.spec_from_file_location("r3_report_assertions", ASSERTIONS_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["r3_report_assertions"] = mod
    spec.loader.exec_module(mod)
    return mod


R3 = _load_r3_assertions()


def run_lint(md_path, mode=None, as_json=False):
    cmd = [sys.executable, str(SCRIPT), "--md", str(md_path)]
    if mode is not None:
        cmd.extend(["--mode", mode])
    if as_json:
        cmd.append("--json")
    return subprocess.run(cmd, capture_output=True, text=True)


def _by_code(results):
    return {code: (status, desc) for code, status, desc in results}


def _replace_appendix(text, new_body):
    head, _ = text.split("## 附录：估值计算与复核留痕", 1)
    return head + "## 附录：估值计算与复核留痕\n\n" + new_body.strip() + "\n"


def test_cloud_sample_passes_lint_all_pass():
    proc = run_lint(SAMPLE, mode="cloud")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "FAIL=0" in proc.stdout
    assert "exit=0" in proc.stdout
    for code in ("T1", "T2", "T3", "S1", "S2", "S3", "S4", "S5", "V1"):
        assert f"PASS  {code}" in proc.stdout


def test_cloud_sample_json_output_and_no_py_in_appendix():
    proc = run_lint(SAMPLE, mode="cloud", as_json=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert len(data) == 9
    assert all(item["status"] == "PASS" for item in data)

    text = SAMPLE.read_text(encoding="utf-8")
    appendix = text.split("## 附录：估值计算与复核留痕", 1)[1]
    assert ".py" not in appendix
    assert "手算台账" in appendix


@pytest.mark.parametrize("script_name", ["dcf_scenario.py", "g3_valuation.py"])
def test_cloud_mode_rejects_py_scripts_in_appendix(tmp_path, script_name):
    text = SAMPLE.read_text(encoding="utf-8")
    bad = _replace_appendix(
        text,
        f"**手算台账**（参考 `../invest-shared/valuation-params.md`）：20.00 ÷ 10.00 = 2.00。\n"
        f"- 复核命令：`python3 scripts/{script_name} --bundle bundle.json`",
    )
    p = tmp_path / "bad_script.md"
    p.write_text(bad, encoding="utf-8")

    proc = run_lint(p, mode="cloud")
    assert proc.returncode == 1
    assert "FAIL  V1" in proc.stdout
    assert script_name in proc.stdout


def test_cloud_mode_rejects_empty_claim_without_positive_evidence(tmp_path):
    text = SAMPLE.read_text(encoding="utf-8")
    bad = _replace_appendix(text, "手工计算，无脚本。")
    p = tmp_path / "empty_claim.md"
    p.write_text(bad, encoding="utf-8")

    proc = run_lint(p, mode="cloud")
    assert proc.returncode == 1
    assert "FAIL  V1" in proc.stdout


def test_local_mode_accepts_dcf_script_trace_in_appendix(tmp_path):
    text = SAMPLE.read_text(encoding="utf-8")
    local_md = _replace_appendix(
        text,
        "```bash\npython3 scripts/dcf_scenario.py --bundle bundle.json --markdown\n```\n"
        "中性情景每股值：31.40 CNY。",
    )
    res = _by_code(R3.check(local_md, mode="local"))
    assert res["V1"][0] == "PASS", res["V1"]

    p = tmp_path / "local_report.md"
    p.write_text(local_md, encoding="utf-8")
    proc = run_lint(p, mode="local")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS  V1" in proc.stdout


def test_t1_fails_when_section_zero_exceeds_5_percent():
    text = SAMPLE.read_text(encoding="utf-8")
    extra = "\n".join(f"- 补充当期变化明细第 {i} 条：订单波动与渠道库存跟踪。" for i in range(1, 10))
    bloated = text.replace("## 第一部分：能力圈自检门", extra + "\n\n## 第一部分：能力圈自检门")
    res = _by_code(R3.check(bloated, mode="cloud"))
    assert res["T1"][0] == "FAIL", res["T1"]
    assert ">" in res["T1"][1]


def test_t1_fails_when_section_zero_missing():
    text = SAMPLE.read_text(encoding="utf-8")
    head, rest = text.split("## 第零部分：经营状态分栏", 1)
    _, tail = rest.split("## 第一部分：能力圈自检门", 1)
    no_sec0 = head + "## 第一部分：能力圈自检门" + tail
    res = _by_code(R3.check(no_sec0, mode="cloud"))
    assert res["T1"][0] == "FAIL", res["T1"]


def test_t2_fails_when_quarterly_numbers_exceed_15_percent():
    text = SAMPLE.read_text(encoding="utf-8")
    q_lines = "\n".join(
        f"- 本季营收 30.{i} 亿，单季净利 6.{i} 亿，Q3 毛利率 38.{i}%，Q4 预计增速 12.{i}%。"
        for i in range(15)
    )
    heavy_q = text + "\n" + q_lines + "\n"
    res = _by_code(R3.check(heavy_q, mode="cloud"))
    assert res["T2"][0] == "FAIL", res["T2"]
    assert ">" in res["T2"][1]


def test_t3_fails_when_fewer_than_5_years():
    text = SAMPLE.read_text(encoding="utf-8")
    # 将 2016–2021 的表格行删除，仅保留 2022–2025（4 年）
    filtered = "\n".join(
        line for line in text.splitlines()
        if not re.match(r"^\|\s*20(?:1[6-9]|2[01])\s*\|", line)
    )
    res = _by_code(R3.check(filtered, mode="cloud"))
    assert res["T3"][0] == "FAIL", res["T3"]
    assert "<5 年" in res["T3"][1]


@pytest.mark.parametrize("bad_phrase", ["建议买入，目标价 35 CNY", "投资评级：BUY", "综合结论：审慎持有"])
def test_s1_fails_on_investment_recommendation(bad_phrase):
    text = SAMPLE.read_text(encoding="utf-8")
    bad = text.replace("处于历史中低位置。", f"处于历史中低位置，{bad_phrase}。")
    res = _by_code(R3.check(bad, mode="cloud"))
    assert res["S1"][0] == "FAIL", res["S1"]


def test_s1_does_not_false_positive_on_sell_trigger_terms():
    text = SAMPLE.read_text(encoding="utf-8")
    assert "红线卖出" in text and "SELL 触发线" in text
    res = _by_code(R3.check(text, mode="cloud"))
    assert res["S1"][0] == "PASS", res["S1"]


def test_s2_and_s3_fail_when_required_structure_missing():
    text = SAMPLE.read_text(encoding="utf-8")
    no_sell_lines = text.replace("卖出三线", "退出条件")
    res_s2 = _by_code(R3.check(no_sell_lines, mode="cloud"))
    assert res_s2["S2"][0] == "FAIL", res_s2["S2"]

    no_people = text.replace("## 第三部分：Right People", "## 第三部分：管理层讨论")
    res_s3 = _by_code(R3.check(no_people, mode="cloud"))
    assert res_s3["S3"][0] == "FAIL", res_s3["S3"]


def test_s4_fails_on_meta_discourse_and_s5_fails_on_blacklisted_heading():
    text = SAMPLE.read_text(encoding="utf-8")

    with_meta = text.replace("一句话生意：", "结论先行：一句话生意：")
    res_s4 = _by_code(R3.check(with_meta, mode="cloud"))
    assert res_s4["S4"][0] == "FAIL", res_s4["S4"]
    assert "结论先行" in res_s4["S4"][1]

    with_blacklist = text.replace("## 第一部分：能力圈自检门", "## 公司概况")
    res_s5 = _by_code(R3.check(with_blacklist, mode="cloud"))
    assert res_s5["S5"][0] == "FAIL", res_s5["S5"]
    assert "公司概况" in res_s5["S5"][1]
