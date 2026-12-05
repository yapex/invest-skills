"""risk-scan 云端/本地报告自动化验收器双向测试：覆盖 F1–F4 / S1–S3 / V1 与 CLI 行为。

按文件路径以独立模块名 `rs_report_assertions` 加载本 skill 的 `report_assertions.py`，
避免与兄弟 skill 同名模块在全仓 pytest 下冲突。
"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
LINT_SCRIPT = SKILL_DIR / "scripts" / "lint_report.py"
CHECK_SCRIPT = SKILL_DIR / "scripts" / "check_report.py"
ASSERTIONS_PATH = SKILL_DIR / "scripts" / "report_assertions.py"
SAMPLE = SKILL_DIR / "examples" / "cloud-report-sample.md"


def _load_rs_assertions():
    mod_name = "rs_report_assertions"
    spec = importlib.util.spec_from_file_location(mod_name, ASSERTIONS_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


RS = _load_rs_assertions()


def run_lint(md_path, mode=None, as_json=False):
    cmd = [sys.executable, str(LINT_SCRIPT), "--md", str(md_path)]
    if mode is not None:
        cmd.extend(["--mode", mode])
    if as_json:
        cmd.append("--json")
    return subprocess.run(cmd, capture_output=True, text=True)


def run_check_report(md_path):
    return subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), str(md_path)],
        capture_output=True,
        text=True,
    )


def _by_code(results):
    return {code: (status, desc) for code, status, desc in results}


def _replace_scope_section(text, new_body):
    head, _ = text.split("## 数据口径", 1)
    return head + "## 数据口径\n\n" + new_body.strip() + "\n"


def test_cloud_sample_passes_lint_and_check_report():
    """合规云端样例同时通过 lint_report.py --mode cloud（全 PASS）与 check_report.py（0 FAIL / 0 WARN）。"""
    proc = run_lint(SAMPLE, mode="cloud")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "FAIL=0" in proc.stdout
    assert "WARN=" not in proc.stdout
    assert "exit=0" in proc.stdout
    for code in ("F1", "F2", "F3", "F4", "S1", "S2", "S3", "V1"):
        assert f"PASS  {code}" in proc.stdout

    chk = run_check_report(SAMPLE)
    assert chk.returncode == 0, chk.stdout + chk.stderr
    assert "FAIL 0 · WARN 0" in chk.stdout


def test_cloud_sample_json_output_structure_and_no_py():
    """--json 输出 8 项标准结构（code/status/desc）且全 PASS，样例全文零 *.py 引用。"""
    proc = run_lint(SAMPLE, mode="cloud", as_json=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert isinstance(data, list) and len(data) == 8
    assert [item["code"] for item in data] == ["F1", "F2", "F3", "F4", "S1", "S2", "S3", "V1"]
    for item in data:
        assert set(item.keys()) == {"code", "status", "desc"}
        assert item["status"] == "PASS"
        assert isinstance(item["desc"], str) and item["desc"]

    text = SAMPLE.read_text(encoding="utf-8")
    assert ".py" not in text
    assert "手算台账" in text


@pytest.mark.parametrize("script_name", ["calculators/run_bundle.py", "calc_layer2.py"])
def test_cloud_mode_rejects_py_scripts_and_names_them(tmp_path, script_name):
    """云端模式混入任意 *.py 脚本名 → exit 1，V1 FAIL 且输出点名脚本名。"""
    text = SAMPLE.read_text(encoding="utf-8")
    bad = _replace_scope_section(
        text,
        "- 市场：A 股\n- 数据来源：年报与手算台账（依据 `data-requirements.md`）\n\n"
        f"核心利润 = 110.0 - 66.2 = 43.8；复核脚本：`python3 {script_name}`。",
    )
    p = tmp_path / "bad_py.md"
    p.write_text(bad, encoding="utf-8")

    proc = run_lint(p, mode="cloud")
    assert proc.returncode == 1
    assert "FAIL  V1" in proc.stdout
    assert script_name in proc.stdout


def test_cloud_mode_rejects_empty_claim_without_positive_evidence(tmp_path):
    """把手算台账换成「本稿无脚本参与，已人工核对」空话 → V1 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    # 同时去掉「判定—证据对照表」里的「手算台账」字样，模拟全文无正证据算式
    head, _ = text.split("## 十一、判定—证据对照表", 1)
    bad = (
        head
        + "## 十一、判定—证据对照表\n\n"
        + "| 规则 | 判定 | 关键数字 | 来源 |\n| --- | --- | --- | --- |\n"
        + "| R019 审计意见 | ✅ 通过 | 标准无保留 | 2025 年报 |\n\n"
        + "## 数据口径\n\n"
        + "本稿无脚本参与，已人工核对无误。\n"
    )
    p = tmp_path / "empty_claim.md"
    p.write_text(bad, encoding="utf-8")

    proc = run_lint(p, mode="cloud")
    assert proc.returncode == 1
    assert "FAIL  V1" in proc.stdout


def test_s2_fails_when_falsification_table_removed_or_empty():
    """删去「判断—证伪对照表」或表格无非空数据行 → S2 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, rest = text.split("## 十、判断—证伪对照表", 1)
    _, tail = rest.split("## 十一、判定—证据对照表", 1)
    no_s2 = head + "## 十一、判定—证据对照表" + tail
    res = _by_code(RS.check(no_s2, mode="cloud"))
    assert res["S2"][0] == "FAIL", res["S2"]

    empty_rows = (
        head
        + "## 十、判断—证伪对照表\n\n"
        + "| 重要判断 | 作废条件 | 观察时点 | 去处 |\n"
        + "| --- | --- | --- | --- |\n"
        + "| 利润为真 | — | — | — |\n\n"
        + "## 十一、判定—证据对照表"
        + tail
    )
    res_empty = _by_code(RS.check(empty_rows, mode="cloud"))
    assert res_empty["S2"][0] == "FAIL", res_empty["S2"]


@pytest.mark.parametrize(
    "bad_phrase",
    [
        "投资建议：强烈推荐买入",
        "综合评级：BUY",
        "建议买入，目标价 38 CNY",
        "操作建议：SELL",
    ],
)
def test_s3_fails_on_stock_recommendation_phrases(bad_phrase):
    """加入荐股/买卖建议词 → S3 FAIL；免责声明句不误报。"""
    text = SAMPLE.read_text(encoding="utf-8")
    assert _by_code(RS.check(text, mode="cloud"))["S3"][0] == "PASS"

    bad = text.replace("估值与赔率判断须另行评估。", f"估值与赔率判断须另行评估，{bad_phrase}。")
    res = _by_code(RS.check(bad, mode="cloud"))
    assert res["S3"][0] == "FAIL", res["S3"]


def test_s1_fails_when_red_flag_section_missing():
    """删去「硬伤红灯」节 → S1 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, rest = text.split("## 二、硬伤红灯", 1)
    _, tail = rest.split("## 三、规则逐条判定", 1)
    no_s1 = head + "## 三、规则逐条判定" + tail
    res = _by_code(RS.check(no_s1, mode="cloud"))
    assert res["S1"][0] == "FAIL", res["S1"]
    assert "硬伤红灯" in res["S1"][1]


def test_f3_fails_on_front_metadata_blockquote():
    """第一屏加元信息引用块 → F3 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    bad = text.replace(
        "## 一、基础财务速览",
        "> 市场：A股 ｜ 报告期：2025 年报 ｜ 数据来源：公司年报\n\n## 一、基础财务速览",
    )
    res = _by_code(RS.check(bad, mode="cloud"))
    assert res["F3"][0] == "FAIL", res["F3"]


def test_f4_fails_on_mixed_usd_and_hkd_in_body():
    """正文括号外混用 USD 与 HKD → F4 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    bad = text.replace(
        "2025 年应收账款 11.0 亿 CNY",
        "2025 年应收账款 1.5 亿 USD，境外结算折合 11.8 亿 HKD",
    )
    res = _by_code(RS.check(bad, mode="cloud"))
    assert res["F4"][0] == "FAIL", res["F4"]


def test_f1_fails_on_over_120_char_bullet_and_zero_bullets():
    """超 120 字判定条目 → F1 FAIL；全文 0 条判定 bullet 也判 F1 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    long_bullet = "- ✅ **超长测试条目。** " + "这是一段刻意拉长用来触发一百二十字上限机械断言的正文叙述内容" * 5
    bad = text.replace("## 三、规则逐条判定\n", f"## 三、规则逐条判定\n\n{long_bullet}\n")
    res = _by_code(RS.check(bad, mode="cloud"))
    assert res["F1"][0] == "FAIL", res["F1"]
    assert "超 120 字" in res["F1"][1]

    no_bullets = "\n".join(line for line in text.splitlines() if not line.startswith("- "))
    res_zero = _by_code(RS.check(no_bullets, mode="cloud"))
    assert res_zero["F1"][0] == "FAIL", res_zero["F1"]


def test_f2_fails_on_ascending_years_and_warns_on_bare_verdict():
    """表格年份升序 → F2 FAIL；判定列裸词缺 emoji → F2 WARN。"""
    text = SAMPLE.read_text(encoding="utf-8")
    asc = (
        text
        + "\n| 年度 | 营收 |\n| --- | --- |\n| 2021 | 71.5 |\n| 2022 | 82.0 |\n| 2023 | 91.2 |\n"
    )
    res_asc = _by_code(RS.check(asc, mode="cloud"))
    assert res_asc["F2"][0] == "FAIL", res_asc["F2"]

    bare = text.replace("| 现金流深度类 | 0 | 0 | 0 | ✅ 通过 |", "| 现金流深度类 | 0 | 0 | 0 | 通过 |")
    res_bare = _by_code(RS.check(bare, mode="cloud"))
    assert res_bare["F2"][0] == "WARN", res_bare["F2"]


def test_local_mode_accepts_run_bundle_trace_and_rejects_no_trace(tmp_path):
    """--mode local：带 run_bundle.py 留痕 V1 PASS（exit 0）；无任何留痕 V1 FAIL（exit 1）。"""
    text = SAMPLE.read_text(encoding="utf-8")
    local_ok = _replace_scope_section(
        text,
        "- 市场：A 股\n- 报告期：2025 年报\n- 固化计算命令：`python3 calculators/run_bundle.py bundle.json --json`",
    )
    p_ok = tmp_path / "local_ok.md"
    p_ok.write_text(local_ok, encoding="utf-8")
    proc_ok = run_lint(p_ok, mode="local")
    assert proc_ok.returncode == 0, proc_ok.stdout + proc_ok.stderr
    assert "PASS  V1" in proc_ok.stdout

    head, _ = text.split("## 十一、判定—证据对照表", 1)
    local_bad = (
        head
        + "## 十一、判定—证据对照表\n\n"
        + "| 规则 | 判定 | 关键数字 | 来源 |\n| --- | --- | --- | --- |\n"
        + "| R019 审计意见 | ✅ 通过 | 标准无保留 | 2025 年报 |\n\n"
        + "## 数据口径\n\n"
        + "市场：A 股；报告期：2025 年报；已核对无误。\n"
    )
    p_bad = tmp_path / "local_bad.md"
    p_bad.write_text(local_bad, encoding="utf-8")
    proc_bad = run_lint(p_bad, mode="local")
    assert proc_bad.returncode == 1
    assert "FAIL  V1" in proc_bad.stdout


def test_invalid_mode_raises_value_error():
    with pytest.raises(ValueError):
        RS.check(SAMPLE.read_text(encoding="utf-8"), mode="invalid")


def test_f2_recognizes_fy_prefix_quarterly_and_half_year_headers():
    """FY2026Q3 / FY2026H1 必须被 year_key 识别为 2026.75 / 2026.5，且升序表触发 F2 FAIL。"""
    assert RS.year_key("FY2026Q3") == pytest.approx(2026.75)
    assert RS.year_key("FY2026H1") == pytest.approx(2026.5)

    text = SAMPLE.read_text(encoding="utf-8")
    head, tail = text.split("## 十一、判定—证据对照表", 1)
    asc_table = (
        "\n### 期次排序检查\n\n"
        "| 指标 | FY2025 | FY2026H1 | FY2026Q3 |\n"
        "| --- | --- | --- | --- |\n"
        "| 营收 | 100 | 60 | 90 |\n\n"
    )
    bad = head + asc_table + "## 十一、判定—证据对照表" + tail
    res = _by_code(RS.check(bad, mode="cloud"))
    assert res["F2"][0] == "FAIL", res["F2"]

