"""3R v3 报告自动化验收器测试：双向验证 T2–T3 / S1–S5 / V1 / Q1–Q3 与 CLI 行为。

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

ALL_CODES = ("T2", "T3", "S1", "S2", "S3", "S4", "S5", "V1", "Q1", "Q2", "Q3", "W1")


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


def test_sample_passes_lint_all_pass_without_section_zero():
    text = SAMPLE.read_text(encoding="utf-8")
    assert "第零部分" not in text
    proc = run_lint(SAMPLE, mode="cloud")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "FAIL=0" in proc.stdout
    assert "exit=0" in proc.stdout
    for code in ALL_CODES:
        assert f"PASS  {code}" in proc.stdout
    assert "T1" not in proc.stdout


def test_sample_json_output_and_no_py_in_appendix():
    proc = run_lint(SAMPLE, mode="cloud", as_json=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert [item["code"] for item in data] == list(ALL_CODES)
    assert all(item["status"] == "PASS" for item in data)

    text = SAMPLE.read_text(encoding="utf-8")
    appendix = text.split("## 附录：估值计算与复核留痕", 1)[1]
    assert ".py" not in appendix
    assert "手算台账" in appendix


@pytest.mark.parametrize("script_name", ["dcf_scenario.py", "g3_valuation.py", "implied_growth_revalue.py"])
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


@pytest.mark.parametrize("script_name", ["dcf_scenario.py", "implied_growth_revalue.py"])
def test_local_mode_accepts_valuation_script_trace_in_appendix(tmp_path, script_name):
    text = SAMPLE.read_text(encoding="utf-8")
    local_md = _replace_appendix(
        text,
        f"```bash\npython3 scripts/{script_name} --bundle bundle.json\n```\n"
        "中性情景每股值：31.40 CNY。",
    )
    res = _by_code(R3.check(local_md, mode="local"))
    assert res["V1"][0] == "PASS", res["V1"]

    p = tmp_path / "local_report.md"
    p.write_text(local_md, encoding="utf-8")
    proc = run_lint(p, mode="local")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS  V1" in proc.stdout


def test_t2_warns_not_fails_when_quarterly_numbers_exceed_15_percent(tmp_path):
    text = SAMPLE.read_text(encoding="utf-8")
    q_lines = "\n".join(
        f"- 本季营收 30.{i} 亿，单季净利 6.{i} 亿，Q3 毛利率 38.{i}%，Q4 预计增速 12.{i}%。"
        for i in range(15)
    )
    heavy_q = text + "\n" + q_lines + "\n"
    res = _by_code(R3.check(heavy_q, mode="cloud"))
    assert res["T2"][0] == "WARN", res["T2"]
    assert ">" in res["T2"][1]

    p = tmp_path / "warn_q.md"
    p.write_text(heavy_q, encoding="utf-8")
    proc = run_lint(p, mode="cloud")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "WARN  T2" in proc.stdout
    assert "WARN=1" in proc.stdout


def test_t3_fails_when_fewer_than_5_years():
    text = SAMPLE.read_text(encoding="utf-8")
    # 将十年横表的 2016–2021 年份替换为普通序号，使定量表仅剩 2022–2025（4 年）
    filtered = text
    for yr, tag in (("2021", "Y6"), ("2020", "Y5"), ("2019", "Y4"), ("2018", "Y3"), ("2017", "Y2"), ("2016", "Y1")):
        filtered = re.sub(rf"\b{yr}\b", tag, filtered)
    res = _by_code(R3.check(filtered, mode="cloud"))
    assert res["T3"][0] == "FAIL", res["T3"]
    assert "<5 年" in res["T3"][1]


@pytest.mark.parametrize("bad_phrase", ["建议买入，目标价 35 CNY", "投资评级：BUY", "综合结论：审慎持有"])
def test_s1_fails_on_investment_recommendation(bad_phrase):
    text = SAMPLE.read_text(encoding="utf-8")
    bad = text.replace("处于历史中低位置", bad_phrase).replace("介于悲观与中性之间", f"介于悲观与中性之间，{bad_phrase}")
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

    no_people = text.replace("## 2. Right People", "## 2. 管理层讨论")
    res_s3 = _by_code(R3.check(no_people, mode="cloud"))
    assert res_s3["S3"][0] == "FAIL", res_s3["S3"]


def test_s4_fails_on_meta_discourse_and_s5_fails_on_blacklisted_heading():
    text = SAMPLE.read_text(encoding="utf-8")

    with_meta = text.replace("一句话生意：", "结论先行：")
    if with_meta == text:
        with_meta = text.replace("**摘要定级**", "结论先行：**摘要定级**")
    res_s4 = _by_code(R3.check(with_meta, mode="cloud"))
    assert res_s4["S4"][0] == "FAIL", res_s4["S4"]
    assert "结论先行" in res_s4["S4"][1]

    with_blacklist = text.replace("## 1. Right Business", "## 公司概况")
    res_s5 = _by_code(R3.check(with_blacklist, mode="cloud"))
    assert res_s5["S5"][0] == "FAIL", res_s5["S5"]
    assert "公司概况" in res_s5["S5"][1]


def test_q1_pricing_power_requires_verdict_and_quantitative_evidence():
    text = SAMPLE.read_text(encoding="utf-8")

    # 1) 缺提价权定级
    no_grade = text.replace("B 级（结构升级型）", "表现良好").replace("B 级", "良好")
    res1 = _by_code(R3.check(no_grade, mode="cloud"))
    assert res1["Q1"][0] == "FAIL", res1["Q1"]
    assert "定级" in res1["Q1"][1]

    # 2) 有定级但全篇无毛利率/毛销差/ASP 定量数值
    no_quant = re.sub(r"毛利率|毛销差|SG&A|ASP|吨价|客单价|单价|净息差|费率", "指标", text)
    res2 = _by_code(R3.check(no_quant, mode="cloud"))
    assert res2["Q1"][0] == "FAIL", res2["Q1"]
    assert "定量数值" in res2["Q1"][1]

    # 3) 显式行业豁免 + 净息差定量实证通过 Q1
    exempt = text.replace(
        "B3 提价权（危机压力测试）**：**B 级（结构升级型）**。十年毛利率稳定在 37.5%–39.8%",
        "B3 提价权**：**行业豁免**（管制/金融业态，改查净息差 1.65%–1.80%）",
    )
    res3 = _by_code(R3.check(exempt, mode="cloud"))
    assert res3["Q1"][0] == "PASS", res3["Q1"]


def test_q1_ignores_grade_mentioned_only_in_falsification_table():
    text = SAMPLE.read_text(encoding="utf-8")
    # 正文移除 B 级定级，仅文末 H2 触发动作留有「降为 C 级」，Q1 不得被证伪动作误放行
    no_body_grade = text.replace("B 级（结构升级型）", "表现良好").replace("B 级", "良好")
    assert "C 级" in no_body_grade
    res = _by_code(R3.check(no_body_grade, mode="cloud"))
    assert res["Q1"][0] == "FAIL", res["Q1"]


def test_q2_right_people_requires_quantitative_capital_allocation():
    text = SAMPLE.read_text(encoding="utf-8")
    head, tail = text.split("## 2. Right People", 1)
    _, after_people = tail.split("## 3. Right Price", 1)
    qual_only = (
        head
        + "## 2. Right People\n\n管理层诚实稳健、专注主业、长期主义。\n\n## 3. Right Price"
        + after_people
    )
    res = _by_code(R3.check(qual_only, mode="cloud"))
    assert res["Q2"][0] == "FAIL", res["Q2"]
    assert "资本配置" in res["Q2"][1]


def test_q2_fails_when_people_has_keywords_but_fewer_than_2_numbers():
    text = SAMPLE.read_text(encoding="utf-8")
    head, tail = text.split("## 2. Right People", 1)
    _, after_people = tail.split("## 3. Right Price", 1)
    one_num = (
        head
        + "## 2. Right People\n\n管理层坚持分红与回购，派息率 50%。\n\n## 3. Right Price"
        + after_people
    )
    res = _by_code(R3.check(one_num, mode="cloud"))
    assert res["Q2"][0] == "FAIL", res["Q2"]
    assert "不足" in res["Q2"][1]


def test_q3_falsification_requires_3_clauses_thresholds_and_time_anchor():
    text = SAMPLE.read_text(encoding="utf-8")
    head, rest = text.split("## 4. 边界与证伪表", 1)
    _, appendix = rest.split("## 附录：估值计算与复核留痕", 1)

    # 1) 条款不足 3 条
    too_few = (
        head
        + "## 4. 边界与证伪表\n\n| 条款 | 监控指标 | 数字阈值 | 验证时点 | 触发动作 |\n|---|---|---|---|---|\n"
        "| H1 | 毛利率 | 低于 32% | 2026 年报 | 卖出 |\n"
        "| H2 | 净现比 | 低于 0.70 | 2027 年报 | 核查 |\n\n## 附录：估值计算与复核留痕"
        + appendix
    )
    res1 = _by_code(R3.check(too_few, mode="cloud"))
    assert res1["Q3"][0] == "FAIL", res1["Q3"]
    assert "不足 3 条" in res1["Q3"][1]

    # 2) 有 3 条但缺量化阈值
    no_thresh = (
        head
        + "## 4. 边界与证伪表\n\n| 条款 | 监控指标 | 数字阈值 | 验证时点 | 触发动作 |\n|---|---|---|---|---|\n"
        "| H1 | 毛利率 | 明显恶化 | FY2026 | 卖出 |\n"
        "| H2 | 净现比 | 持续变差 | FY2027 | 核查 |\n"
        "| H3 | 份额 | 大幅流失 | FY2027 | 降级 |\n\n## 附录：估值计算与复核留痕"
        + appendix
    )
    res2 = _by_code(R3.check(no_thresh, mode="cloud"))
    assert res2["Q3"][0] == "FAIL", res2["Q3"]
    assert "量化阈值" in res2["Q3"][1]

    # 3) 有 3 条与量化阈值但缺验证时点
    no_time = (
        head
        + "## 4. 边界与证伪表\n\n| 条款 | 监控指标 | 数字阈值 | 验证时点 | 触发动作 |\n|---|---|---|---|---|\n"
        "| H1 | 毛利率 | 低于 32% | 持续观察 | 卖出 |\n"
        "| H2 | 净现比 | 低于 0.70 | 持续观察 | 核查 |\n"
        "| H3 | 份额 | 下滑 >5pp | 持续观察 | 降级 |\n\n## 附录：估值计算与复核留痕"
        + appendix
    )
    res3 = _by_code(R3.check(no_time, mode="cloud"))
    assert res3["Q3"][0] == "FAIL", res3["Q3"]
    assert "验证时点" in res3["Q3"][1]


def test_q1_blocks_bypass_from_unrelated_sections_grade_or_not_applicable():
    """P1 回归：无关章节出现「不适用」或「ROIIC A 级」不得替提价权定级顶包。"""
    text = SAMPLE.read_text(encoding="utf-8")
    no_grade = text.replace("B 级（结构升级型）", "待评估").replace("B 级", "待评估")

    bypass_na = no_grade.replace("（✅）。", "（特殊业态不适用）。", 1)
    assert _by_code(R3.check(bypass_na, mode="cloud"))["Q1"][0] == "FAIL"

    bypass_roiic = no_grade.replace("全窗增量 ROIIC 24.6%", "全窗增量 ROIIC 24.6%（判档 A 级）")
    assert _by_code(R3.check(bypass_roiic, mode="cloud"))["Q1"][0] == "FAIL"


def test_q3_not_hijacked_by_earlier_boundary_heading_and_rejects_single_line_pack():
    """P1 回归：前文出现「能力圈边界」标题不劫持 Q3；文末单行堆 H1/H2/H3 须 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")

    # 1) 前文增加「能力圈边界」章节，文末证伪表仍应正常通过 Q3
    with_earlier_boundary = text.replace(
        "## 1. Right Business",
        "## 0. 能力圈边界\n\n不在能力圈外。\n\n## 1. Right Business",
    )
    assert _by_code(R3.check(with_earlier_boundary, mode="cloud"))["Q3"][0] == "PASS"

    # 2) 文末仅用单行敷衍提及 H1、H2、H3，应 FAIL
    head, rest = text.split("## 4. 边界与证伪表", 1)
    _, appendix = rest.split("## 附录：估值计算与复核留痕", 1)
    single_line = (
        head
        + "## 4. 边界与证伪表\n\n参见 H1、H2、H3：毛利率低于 32%、净现比低于 0.70，2026 年报复核。\n\n## 附录：估值计算与复核留痕"
        + appendix
    )
    res = _by_code(R3.check(single_line, mode="cloud"))
    assert res["Q3"][0] == "FAIL", res["Q3"]
    assert "分行" in res["Q3"][1]


def test_t3_rejects_non_quantitative_narrative_years_without_financial_numbers():
    """P2 回归：纯文字年份（无财务数字）不得冒充 5 年定量序列通过 T3。"""
    text = SAMPLE.read_text(encoding="utf-8")
    filtered = text
    for yr, tag in (("2021", "Y6"), ("2020", "Y5"), ("2019", "Y4"), ("2018", "Y3"), ("2017", "Y2"), ("2016", "Y1")):
        filtered = re.sub(rf"\b{yr}\b", tag, filtered)
    prose_bypass = filtered.replace(
        "## 2. Right People",
        "公司于 2016、2017、2018、2019、2020 连续五年参展行业峰会。\n\n## 2. Right People",
    )
    res = _by_code(R3.check(prose_bypass, mode="cloud"))
    assert res["T3"][0] == "FAIL", res["T3"]


def test_s4_v3_0_3_forbids_inline_raw_locators_in_body_and_allows_in_appendix():
    """v3.0.3：3R 正文（## 附录之前）出现 L10+、第N行、*.txt/*.htm/*.pdf 或 [call ...] → S4 FAIL；放附录 → PASS。"""
    text = SAMPLE.read_text(encoding="utf-8")
    in_appendix = text + "\n- [1] 一手定位：`2025_an.txt L412`、`[call 2026Q3 00:12]`。\n"
    assert _by_code(R3.check(in_appendix, mode="cloud"))["S4"][0] == "PASS"

    for tag, bad in (
        ("L行号", text.replace("【L1】；", "【L1】（L412）；", 1)),
        ("中文行号", text.replace("【L1】；", "【L1】（第 42 行）；", 1)),
        ("txt文件名", text.replace("【L1】；", "（见 `2025_an.txt`）；", 1)),
        ("call标记", text.replace("【L1】；", "（[call 2026Q3 00:12]）；", 1)),
    ):
        assert bad != text, f"{tag} 替换失败"
        res = _by_code(R3.check(bad, mode="cloud"))
        assert res["S4"][0] == "FAIL", f"{tag} 应判 S4 FAIL：{res['S4']}"
        assert "附录" in res["S4"][1]


def test_s4_and_v1_ignore_hash_comments_inside_fenced_code_blocks_in_appendix():
    """P1-4 回归：附录 bash 代码块中的 `# 注释` 不得截断节区导致 V1/S4 误报。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, _app = text.split("## 附录：估值计算与复核留痕", 1)
    fenced_local = (
        head
        + "## 附录：估值计算与复核留痕\n\n"
        + "```bash\n"
        + "# 运行主线估值脚本\n"
        + "python3 scripts/dcf_scenario.py --bundle bundle.json --shares 12.5 --price 1557.39\n"
        + "```\n\n"
        + "- [1] 定位：`2025_an.txt L412`。\n"
    )
    res = _by_code(R3.check(fenced_local, mode="local"))
    assert res["V1"][0] == "PASS", res["V1"]
    assert res["S4"][0] == "PASS", res["S4"]


def test_w1_warns_nonblocking_on_unexplained_abbr_and_internal_id(tmp_path):
    """W1：正文出现未首现释义的英文缩写（如 DSO）或内部编号（如 CT-03）→ 非阻断 WARN，exit 0。"""
    text = SAMPLE.read_text(encoding="utf-8")
    dirty = text.replace(
        "## 2. Right People",
        "本期应收款 DSO 为 45 天，核查项 CT-03 待续。\n\n## 2. Right People",
    )
    res = _by_code(R3.check(dirty, mode="cloud"))
    assert res["W1"][0] == "WARN", res["W1"]
    assert "DSO@L" in res["W1"][1] and "CT-03@L" in res["W1"][1]

    p = tmp_path / "dirty_w1.md"
    p.write_text(dirty, encoding="utf-8")
    proc = run_lint(p, mode="cloud")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "FAIL=0" in proc.stdout
    assert "WARN  W1" in proc.stdout
    assert "WARN=1" in proc.stdout


def test_lint_cli_html_standalone_and_combined_w1_html(tmp_path):
    """lint_report.py 支持 --html 独立扫描（W1）及 --md + --html 联合扫描（W1-HTML）。"""
    bad_html = tmp_path / "bad.html"
    bad_html.write_text(
        "<html><body><div class='kpi'>DSO 45 天</div><svg><text>CT-03</text></svg></body></html>",
        encoding="utf-8",
    )
    clean_html = tmp_path / "clean.html"
    clean_html.write_text(
        "<html><body><div class='kpi'>应收账款周转天数（DSO）45 天</div>"
        "<svg><text>跟踪编号 CT-03</text></svg></body></html>",
        encoding="utf-8",
    )

    r_bad = subprocess.run(
        [sys.executable, str(SCRIPT), "--html", str(bad_html)],
        capture_output=True, text=True,
    )
    assert r_bad.returncode == 0, r_bad.stdout + r_bad.stderr
    assert "WARN  W1" in r_bad.stdout and "WARN=1" in r_bad.stdout
    assert "DSO@L1" in r_bad.stdout and "CT-03@L1" in r_bad.stdout

    r_clean = subprocess.run(
        [sys.executable, str(SCRIPT), "--html", str(clean_html)],
        capture_output=True, text=True,
    )
    assert r_clean.returncode == 0, r_clean.stdout + r_clean.stderr
    assert "PASS  W1" in r_clean.stdout and "WARN=" not in r_clean.stdout

    r_both = subprocess.run(
        [sys.executable, str(SCRIPT), "--md", str(SAMPLE), "--html", str(bad_html), "--json"],
        capture_output=True, text=True,
    )
    assert r_both.returncode == 0, r_both.stdout + r_both.stderr
    by_code = {item["code"]: item for item in json.loads(r_both.stdout)}
    assert by_code["W1"]["status"] == "PASS"
    assert by_code["W1-HTML"]["status"] == "WARN"
    assert "DSO@L1" in by_code["W1-HTML"]["desc"]

    r_empty = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
    assert r_empty.returncode == 2


def test_q2_rejects_single_quarter_degradation_in_right_people():
    """Q2 反退化：Right People 正文仅举单季（如 Q1）资本配置数字而无十年/累计论述时，即使下方附水合表也须 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, tail = text.split("## 2. Right People", 1)
    _, after_people = tail.split("## 3. Right Price", 1)

    degraded_prose = (
        "- **P1 十年资本配置总账**：公司资本配置高度聚焦内生增长与持续股东回报。"
        "以 2026 年第一季度为例，经营活动现金流 9.39 亿 USD 中仅 0.95 亿 USD 用于资本开支，"
        "筹资端支出 14.71 亿 USD 回购库存股、1.85 亿 USD 支付现金股利，"
        "第一季度股票期权激励费用（SBC）为 0.58 亿 USD。\n"
        "- **P2 诚信与利益一致三红线**：未发现控股股东占款或财务造假迹象。"
    )
    hydrated_table = (
        "\n\n**十年《商界局外人》五方向资本配置总账（最新年在左）**：\n\n"
        "| 资本配置五方向（亿 USD / 亿股） | 2025 | 2024 | 2023 | 2022 | 2021 |\n"
        "|---|---:|---:|---:|---:|---:|\n"
        "| 自由现金流（FCF） | 25.75 | 25.21 | 18.80 | 11.91 | 18.66 |\n"
        "| 现金分红 | 7.01 | 6.20 | 5.64 | 5.15 | 4.63 |\n"
        "| 股票回购 | 16.07 | 12.92 | 4.90 | 9.83 | 7.50 |\n"
    )

    # 1) Standalone degraded P1 (no 10-year table) -> FAIL Q2
    standalone_bad = f"{head}## 2. Right People\n\n{degraded_prose}\n\n## 3. Right Price{after_people}"
    res1 = _by_code(R3.check(standalone_bad, mode="cloud"))
    assert res1["Q2"][0] == "FAIL", res1["Q2"]
    assert "单季" in res1["Q2"][1]

    # 2) Hydrated-table degraded P1 (10y table appended below, prose still Q1-only) -> FAIL Q2
    hydrated_bad = f"{head}## 2. Right People\n\n{degraded_prose}{hydrated_table}\n## 3. Right Price{after_people}"
    res2 = _by_code(R3.check(hydrated_bad, mode="cloud"))
    assert res2["Q2"][0] == "FAIL", res2["Q2"]
    assert "单季" in res2["Q2"][1]

    # 3) Multi-year 2016–2025 cumulative P1 prose + trailing Q3 update -> PASS Q2
    good_prose = (
        "- **P1 十年资本配置总账**：2016–2025 年累计自由现金流 168.60 亿 USD，"
        "累计分红 45.73 亿 USD（占 FCF 27.1%）、累计回购 77.58 亿 USD（占 FCF 46.0%），"
        "2017–2025 年总股本净缩减 7.2%；2026Q3 单季延续高回购节奏，新增回购支出 25.53 亿 USD。\n"
        "- **P2 诚信与利益一致三红线**：未发现关联掏空红旗。"
    )
    good_report = f"{head}## 2. Right People\n\n{good_prose}{hydrated_table}\n## 3. Right Price{after_people}"
    res3 = _by_code(R3.check(good_report, mode="cloud"))
    assert res3["Q2"][0] == "PASS", res3["Q2"]


