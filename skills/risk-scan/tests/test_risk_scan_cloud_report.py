"""risk-scan v2.0 报告自动化验收器双向与反绕过测试：覆盖 F1–F4 / S1–S3 / Q1–Q2 / V1 与 CLI 行为。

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
    """合规云端样例同时通过 lint_report.py --mode cloud（11 项全 PASS）与 check_report.py（0 FAIL / 0 WARN）。"""
    proc = run_lint(SAMPLE, mode="cloud")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "FAIL=0" in proc.stdout
    assert "WARN=" not in proc.stdout
    assert "exit=0" in proc.stdout
    for code in ("F1", "F2", "F3", "F4", "S1", "S2", "S3", "Q1", "Q2", "V1", "W1"):
        assert f"PASS  {code}" in proc.stdout

    chk = run_check_report(SAMPLE)
    assert chk.returncode == 0, chk.stdout + chk.stderr
    assert "FAIL 0 · WARN 0" in chk.stdout


def test_cloud_sample_json_output_structure_and_no_py():
    """--json 输出 11 项标准结构（code/status/desc）且全 PASS，样例全文零 *.py 引用。"""
    proc = run_lint(SAMPLE, mode="cloud", as_json=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert isinstance(data, list) and len(data) == 11
    assert [item["code"] for item in data] == ["F1", "F2", "F3", "F4", "S1", "S2", "S3", "Q1", "Q2", "V1", "W1"]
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


def test_cloud_mode_rejects_empty_claim_and_date_as_formula(tmp_path):
    """手算台账为空话或仅含日期/年份区间（2025-12-10 / 2016-2025）冒充算式 → V1 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, _ = text.split("## 五、关键证据索引表", 1)
    ev_clean = (
        "## 五、关键证据索引表\n\n"
        "| 检查项 | 判定 | 关键数字 | 一手出处 |\n| --- | --- | --- | --- |\n"
        "| L0-1 审计意见 | ✅ 通过 | 标准无保留 | 2025 年报审计报告节 L42 |\n\n"
    )
    for scope_body in (
        "本稿无脚本参与，已人工核对无误。",
        "手算台账（依据 `data-requirements.md`）：2016-2025 十年区间，复核日期 2025-12-10，全部核对通过。",
    ):
        p = tmp_path / "bad_v1.md"
        p.write_text(head + ev_clean + "## 数据口径\n\n" + scope_body + "\n", encoding="utf-8")
        proc = run_lint(p, mode="cloud")
        assert proc.returncode == 1, scope_body
        assert "FAIL  V1" in proc.stdout, scope_body


def test_s2_fails_when_falsification_table_removed_empty_or_vague():
    """删去证伪表、空占位行、空话作废条件、第 1 列数值顶包或非金融单位(个月) → S2 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, rest = text.split("## 四、三大前提判定与判断—证伪对照表", 1)
    _, tail = rest.split("## 五、关键证据索引表", 1)

    no_s2 = head + "## 五、关键证据索引表" + tail
    assert _by_code(RS.check(no_s2, mode="cloud"))["S2"][0] == "FAIL"

    for table_rows, tag in (
        ("| 利润为真 | — | — | — |", "dash"),
        ("| 利润为真 | 指标变差 | 以后跟踪 | 再看 |", "vague_prose"),
        ("| 利润为真（净现比 1.07） | 指标变差 | 2026 年报 | 重审 |", "col0_spoof"),
        ("| 利润为真 | 连续 3 个月需求偏弱 | 2026 年报 | 重审 |", "month_unit_spoof"),
        ("| 利润为真 | 净现比低于 0.80 | 后续观察 | 重审 |", "no_time"),
    ):
        bad = (
            head
            + "## 四、三大前提判定与判断—证伪对照表\n\n"
            + "| 重要判断 | 作废条件 | 观察时点 | 去处 |\n"
            + "| --- | --- | --- | --- |\n"
            + f"{table_rows}\n\n"
            + "## 五、关键证据索引表"
            + tail
        )
        res = _by_code(RS.check(bad, mode="cloud"))
        assert res["S2"][0] == "FAIL", f"{tag}: {res['S2']}"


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


def test_s1_requires_conclusion_first_and_all_v2_sections_and_ignores_fenced_h2():
    """S1：缺节 FAIL；结论未置顶 FAIL；围栏代码块内 `##` 行被忽略仍 PASS。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, rest = text.split("## 一、硬伤红灯与公告全量扫描", 1)
    _, tail = rest.split("## 二、十年财务速览与高危信号扫描", 1)
    no_l0 = head + "## 二、十年财务速览与高危信号扫描" + tail
    res_miss = _by_code(RS.check(no_l0, mode="cloud"))
    assert res_miss["S1"][0] == "FAIL" and "硬伤红灯" in res_miss["S1"][1]

    # 结论放到第一章之后 → FAIL
    not_first = text.replace("## 结论", "## 前言概览\n\n说明。\n\n## 结论", 1)
    res_order = _by_code(RS.check(not_first, mode="cloud"))
    assert res_order["S1"][0] == "FAIL" and "首位" in res_order["S1"][1] or "首个" in res_order["S1"][1]

    # 围栏代码块里的 ## 不应干扰 S1/F3
    fenced = text.replace("## 结论", "```bash\n## 脚本示例\n```\n\n## 结论", 1)
    res_fence = _by_code(RS.check(fenced, mode="cloud"))
    assert res_fence["S1"][0] == "PASS", res_fence["S1"]


def test_f3_fails_on_front_metadata_blockquote():
    """第一屏加元信息引用块 → F3 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    bad = text.replace(
        "## 结论",
        "> 市场：A股 ｜ 报告期：2025 年报 ｜ 数据来源：公司年报\n\n## 结论",
        1,
    )
    res = _by_code(RS.check(bad, mode="cloud"))
    assert res["F3"][0] == "FAIL", res["F3"]


def test_f4_fails_on_mixed_usd_and_hkd_in_body():
    """正文括号外混用 USD 与 HKD → F4 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    bad = text.replace(
        "货币资金 42.0 亿 CNY",
        "货币资金 6.0 亿 USD，境外存款折合 46.8 亿 HKD",
    )
    res = _by_code(RS.check(bad, mode="cloud"))
    assert res["F4"][0] == "FAIL", res["F4"]


def test_f1_checks_judgment_bullets_without_false_failing_plain_bullets():
    """超 120 字判定条目与 0 条判定 bullet 均判 F1 FAIL；普通说明性 bullet 不误杀。"""
    text = SAMPLE.read_text(encoding="utf-8")
    # 加普通说明性 bullet → 不误杀
    plain_ok = text.replace("## 二、十年财务速览与高危信号扫描\n", "## 二、十年财务速览与高危信号扫描\n\n- 补充口径：历史序列按最新年报重述口径对齐。\n")
    assert _by_code(RS.check(plain_ok, mode="cloud"))["F1"][0] == "PASS"

    long_bullet = "- ✅ **超长测试条目。** " + "这是一段刻意拉长用来触发一百二十字上限机械断言的正文叙述内容" * 5
    bad = text.replace("## 二、十年财务速览与高危信号扫描\n", f"## 二、十年财务速览与高危信号扫描\n\n{long_bullet}\n")
    res = _by_code(RS.check(bad, mode="cloud"))
    assert res["F1"][0] == "FAIL" and "超 120 字" in res["F1"][1]

    no_bullets = "\n".join(line for line in text.splitlines() if not line.startswith("- "))
    assert _by_code(RS.check(no_bullets, mode="cloud"))["F1"][0] == "FAIL"


def test_f2_fails_on_ascending_years_and_warns_on_bare_verdict():
    """表格年份升序 → F2 FAIL；判定列裸词缺 emoji → F2 WARN。"""
    text = SAMPLE.read_text(encoding="utf-8")
    asc = (
        text
        + "\n| 年度 | 营收 |\n| --- | --- |\n| 2021 | 71.5 |\n| 2022 | 82.0 |\n| 2023 | 91.2 |\n"
    )
    assert _by_code(RS.check(asc, mode="cloud"))["F2"][0] == "FAIL"

    bare = text.replace("| L0-1 审计意见 | ✅ 通过 |", "| L0-1 审计意见 | 通过 |")
    assert _by_code(RS.check(bare, mode="cloud"))["F2"][0] == "WARN"


def test_q1_requires_risk_tier_quant_support_audit_and_announcement_scan():
    """Q1：结论缺风险等级/缺定量支撑/用非金融泛计数单位/缺公告全量扫描声明 → FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, rest = text.split("## 结论", 1)
    _, tail = rest.split("## 一、硬伤红灯与公告全量扫描", 1)

    no_quant_concl = (
        head
        + "## 结论\n\n**综合判定：🟢 低风险 — 整体良好，覆盖 3 个品类、2 家客户与 5 笔合同。**\n\n"
        + "## 一、硬伤红灯与公告全量扫描"
        + tail
    )
    res_q = _by_code(RS.check(no_quant_concl, mode="cloud"))
    assert res_q["Q1"][0] == "FAIL" and "定量" in res_q["Q1"][1]

    no_announce = text.replace("公告标题", "公开新闻").replace("公告全表", "公开信息").replace("公告全量", "公开信息").replace("全量扫描", "抽查")
    res_ann = _by_code(RS.check(no_announce, mode="cloud"))
    assert res_ann["Q1"][0] == "FAIL" and "公告" in res_ann["Q1"][1]


def test_q2_rejects_tier_tags_l0_to_l3_without_real_primary_anchors():
    """Q2：清除真实财报章节与 L10+ 行号、只留 L0/L1/L1.5/L2/L3 证据层级标签 → Q2 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    # 把正文及证据索引里的年报/公告来源全部替换为 L1/L1.5/L2/L3 标签
    head, scope = text.split("## 数据口径", 1)
    stripped = head
    for tok in ("2025年报", "2025 年报", "2025年度", "2025 年度", "年报", "公告全表", "L42", "L318"):
        stripped = stripped.replace(tok, "L1/L1.5/L2/L3")
    res = _by_code(RS.check(stripped + "## 数据口径" + scope, mode="cloud"))
    assert res["Q2"][0] == "FAIL", res["Q2"]


def test_local_mode_accepts_run_bundle_trace_and_rejects_denial_or_no_trace(tmp_path):
    """--mode local：有效 run_bundle.py 留痕 V1 PASS；否定句「未运行 run_bundle.py」与无留痕均 V1 FAIL。"""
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

    head, _ = text.split("## 五、关键证据索引表", 1)
    ev_clean = (
        "## 五、关键证据索引表\n\n"
        "| 检查项 | 判定 | 关键数字 | 一手出处 |\n| --- | --- | --- | --- |\n"
        "| L0-1 审计意见 | ✅ 通过 | 标准无保留 | 2025 年报审计报告节 L42 |\n\n"
    )
    for bad_scope in (
        "市场：A 股；报告期：2025 年报；已核对无误。",
        "本稿未使用任何 .py 脚本，也未运行 calculators/run_bundle.py，仅靠人工阅读。",
    ):
        p_bad = tmp_path / "local_bad.md"
        p_bad.write_text(head + ev_clean + "## 数据口径\n\n" + bad_scope + "\n", encoding="utf-8")
        proc_bad = run_lint(p_bad, mode="local")
        assert proc_bad.returncode == 1, bad_scope
        assert "FAIL  V1" in proc_bad.stdout, bad_scope


def test_invalid_mode_raises_value_error():
    with pytest.raises(ValueError):
        RS.check(SAMPLE.read_text(encoding="utf-8"), mode="invalid")


def test_f2_recognizes_fy_prefix_quarterly_and_half_year_headers():
    """FY2026Q3 / FY2026H1 必须被 year_key 识别为 2026.75 / 2026.5，且升序表触发 F2 FAIL。"""
    assert RS.year_key("FY2026Q3") == pytest.approx(2026.75)
    assert RS.year_key("FY2026H1") == pytest.approx(2026.5)

    text = SAMPLE.read_text(encoding="utf-8")
    head, tail = text.split("## 五、关键证据索引表", 1)
    asc_table = (
        "\n### 期次排序检查\n\n"
        "| 指标 | FY2025 | FY2026H1 | FY2026Q3 |\n"
        "| --- | --- | --- | --- |\n"
        "| 营收 | 100 | 60 | 90 |\n\n"
    )
    bad = head + asc_table + "## 五、关键证据索引表" + tail
    res = _by_code(RS.check(bad, mode="cloud"))
    assert res["F2"][0] == "FAIL", res["F2"]


# ─────────────────────────── v2.0.1 对抗反绕过回归测试（TDD） ───────────────────────────


def test_v2_0_1_v1_rejects_rule_id_fake_formula_and_long_local_denial(tmp_path):
    """P1-4a/b：V1 禁止「L0-1 ... = 39.8%」冒充算式，且 local 否定句超过 16 字也必判 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, _ = text.split("## 五、关键证据索引表", 1)
    ev_clean = (
        "## 五、关键证据索引表\n\n"
        "| 检查项 | 判定 | 关键数字 | 一手出处 |\n| --- | --- | --- | --- |\n"
        "| L0-1 审计意见 | ✅ 通过 | 标准无保留 | 2025 年报审计报告节 L42 |\n\n"
    )
    fake_formula = (
        head + ev_clean + "## 数据口径\n\n"
        "- 手算台账（依据 `data-requirements.md`）：L0-1 审计意见，毛利率 = 39.8%，无需其他算式。\n"
    )
    p_cloud = tmp_path / "fake_formula.md"
    p_cloud.write_text(fake_formula, encoding="utf-8")
    proc_c = run_lint(p_cloud, mode="cloud")
    assert proc_c.returncode == 1
    assert "FAIL  V1" in proc_c.stdout

    long_denial = (
        head + ev_clean + "## 数据口径\n\n"
        "- 计算声明：本稿未运行任何本机 Python 计算脚本（calculators/run_bundle.py），纯靠人工估算。\n"
    )
    p_local = tmp_path / "long_denial.md"
    p_local.write_text(long_denial, encoding="utf-8")
    proc_l = run_lint(p_local, mode="local")
    assert proc_l.returncode == 1
    assert "FAIL  V1" in proc_l.stdout


def test_v2_0_1_s2_rejects_bare_current_value_and_insufficient_time_rows():
    """P1-4c：S2 禁止仅写「当前净现比 1.07」无阈值方向，且 3 行证伪表仅 1 行写明时点必判 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, rest = text.split("## 四、三大前提判定与判断—证伪对照表", 1)
    _, tail = rest.split("## 五、关键证据索引表", 1)

    bare_curr = (
        head
        + "## 四、三大前提判定与判断—证伪对照表\n\n"
        + "| 重要判断 | 作废条件 | 观察时点 | 去处 |\n| --- | --- | --- | --- |\n"
        + "| 利润真实 | 当前净现比 1.07 若未来变差 | 2026 年报 | 重审 |\n\n"
        + "## 五、关键证据索引表" + tail
    )
    res_bare = _by_code(RS.check(bare_curr, mode="cloud"))
    assert res_bare["S2"][0] == "FAIL", res_bare["S2"]

    few_time = (
        head
        + "## 四、三大前提判定与判断—证伪对照表\n\n"
        + "| 重要判断 | 作废条件 | 观察时点 | 去处 |\n| --- | --- | --- | --- |\n"
        + "| 判断 1 | 净现比低于 0.80 | 2026 年报 | 重审 |\n"
        + "| 判断 2 | 毛利率低于 33.0% | 以后再看 | 重审 |\n"
        + "| 判断 3 | 负债率突破 50.0% | 后续观察 | 重审 |\n\n"
        + "## 五、关键证据索引表" + tail
    )
    res_time = _by_code(RS.check(few_time, mode="cloud"))
    assert res_time["S2"][0] == "FAIL", res_time["S2"]


def test_v2_0_1_q1_q2_block_skipped_scan_empty_l0_and_generic_section_words():
    """P1-4d：Q1 拦空硬伤节与「暂未做公告扫描」；Q2 禁泛词「年报报表/章节」顶替且要求关键证据索引表有实证行。"""
    text = SAMPLE.read_text(encoding="utf-8")

    # 1) 硬伤红灯节内容空洞（即使结论里提及关键词）→ Q1 FAIL
    h, rest = text.split("## 一、硬伤红灯与公告全量扫描", 1)
    _, t = rest.split("## 二、十年财务速览与高危信号扫描", 1)
    empty_l0 = h + "## 一、硬伤红灯与公告全量扫描\n\n\n## 二、十年财务速览与高危信号扫描" + t
    assert _by_code(RS.check(empty_l0, mode="cloud"))["Q1"][0] == "FAIL"

    # 2) 「暂未做公告标题全量扫描」否定声明 → Q1 FAIL
    skip_scan = text.replace("报告期公告标题全量扫描", "暂未做公告标题全量扫描").replace("报告期全部公告标题全量扫描", "暂未做公告标题全量扫描")
    assert _by_code(RS.check(skip_scan, mode="cloud"))["Q1"][0] == "FAIL"

    # 3) Q2：全部具体章节替换为泛词「2025年报报表」且清空 L10+ 行号 → Q2 FAIL
    import re as _re
    head_s, scope_s = text.split("## 数据口径", 1)
    generic_q2 = _re.sub(r"2025\s*(?:年报|年度)[^\s）|]*", "2025年报报表", head_s)
    generic_q2 = generic_q2.replace("及在建工程附注", "").replace("L42", "L1").replace("L318", "L2")
    assert _by_code(RS.check(generic_q2 + "## 数据口径" + scope_s, mode="cloud"))["Q2"][0] == "FAIL"

    # 4) 关键证据索引表只有表头没有实证行 → Q2 FAIL
    h_ev, rest_ev = text.split("## 五、关键证据索引表", 1)
    _, t_ev = rest_ev.split("## 数据口径", 1)
    empty_ev = (
        h_ev
        + "## 五、关键证据索引表\n\n| 检查项 | 判定 | 关键数字 | 一手出处 |\n| --- | --- | --- | --- |\n\n## 数据口径"
        + t_ev
    )
    assert _by_code(RS.check(empty_ev, mode="cloud"))["Q2"][0] == "FAIL"


def test_v2_0_1_f1_still_blocks_banned_jargon_in_plain_bullets():
    """P2-1：无 emoji 的普通正文 bullet 混入 R0xx/【数据计算】/adj 等内部禁词仍须判 F1 FAIL。"""
    text = SAMPLE.read_text(encoding="utf-8")
    bad = text.replace(
        "## 二、十年财务速览与高危信号扫描\n",
        "## 二、十年财务速览与高危信号扫描\n\n- 补充口径：按 R001 规则及 adj 调整口径复核。\n",
    )
    res = _by_code(RS.check(bad, mode="cloud"))
    assert res["F1"][0] == "FAIL", res["F1"]


def test_q2_v2_0_3_forbids_inline_line_or_filename_in_body_and_accepts_evidence_index():
    """v2.0.3：正文（五·关键证据索引表与数据口径之前）出现 L10+/第N行/*.txt/*.htm/*.pdf → Q2 FAIL；全放证据索引表 → Q2 PASS。"""
    text = SAMPLE.read_text(encoding="utf-8")
    clean = (
        text.replace("（L0-1｜2025年报审计报告节 L42）", "（L0-1）")
        .replace("（M3｜2025年报存货附注 L318）", "（M3）")
    )
    assert _by_code(RS.check(clean, mode="cloud"))["Q2"][0] == "PASS"

    for tag, bad in (
        ("L行号", clean.replace("属十年常态。", "属十年常态（L412）。", 1)),
        ("中文行号", clean.replace("属十年常态。", "属十年常态（第 42 行）。", 1)),
        ("txt文件名", clean.replace("属十年常态。", "见 `2025_an.txt`。", 1)),
        ("htm文件名", clean.replace("属十年常态。", "见 `d150743.htm`。", 1)),
    ):
        assert bad != clean, f"{tag} 替换失败"
        res = _by_code(RS.check(bad, mode="cloud"))
        assert res["Q2"][0] == "FAIL", f"{tag} 应判 Q2 FAIL：{res['Q2']}"
        assert "关键证据索引表" in res["Q2"][1]


def test_w1_warns_nonblocking_on_unexplained_abbr_and_internal_id(tmp_path):
    """W1：正文出现未首现释义的英文缩写（如 DSO）或内部编号（如 CT-03）→ 非阻断 WARN，exit 0。"""
    text = SAMPLE.read_text(encoding="utf-8")
    dirty = text.replace(
        "硬伤层全部通过，具备进入全面量化排雷与深度穿透核验的前提。",
        "本期应收款 DSO 为 45 天，核查项 CT-03 待续；硬伤层全部通过，具备进入全面量化排雷与深度穿透核验的前提。",
    )
    res = _by_code(RS.check(dirty, mode="cloud"))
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
        [sys.executable, str(LINT_SCRIPT), "--html", str(bad_html)],
        capture_output=True, text=True,
    )
    assert r_bad.returncode == 0, r_bad.stdout + r_bad.stderr
    assert "WARN  W1" in r_bad.stdout and "WARN=1" in r_bad.stdout
    assert "DSO@L1" in r_bad.stdout and "CT-03@L1" in r_bad.stdout

    r_clean = subprocess.run(
        [sys.executable, str(LINT_SCRIPT), "--html", str(clean_html)],
        capture_output=True, text=True,
    )
    assert r_clean.returncode == 0, r_clean.stdout + r_clean.stderr
    assert "PASS  W1" in r_clean.stdout and "WARN=" not in r_clean.stdout

    r_both = subprocess.run(
        [sys.executable, str(LINT_SCRIPT), "--md", str(SAMPLE), "--html", str(bad_html), "--json"],
        capture_output=True, text=True,
    )
    assert r_both.returncode == 0, r_both.stdout + r_both.stderr
    by_code = {item["code"]: item for item in json.loads(r_both.stdout)}
    assert by_code["W1"]["status"] == "PASS"
    assert by_code["W1-HTML"]["status"] == "WARN"
    assert "DSO@L1" in by_code["W1-HTML"]["desc"]

    r_empty = subprocess.run([sys.executable, str(LINT_SCRIPT)], capture_output=True, text=True)
    assert r_empty.returncode == 2


def test_banned_word_boundary_prevents_false_positive_and_keeps_blocking():
    """BANNED 词边界回归：防误杀 SBC（以股份为基础的酬金）202.3 / C2026，仍拦截裸 C2 / C1–C7 / R066。"""
    text = SAMPLE.read_text(encoding="utf-8")

    # 防误杀：去括号后为 SBC202.3，以及 C2026，均不得触发内部编号 C2
    safe_ok = text.replace(
        "## 二、十年财务速览与高危信号扫描\n",
        "## 二、十年财务速览与高危信号扫描\n\n"
        "- ✅ **股份酬金与口径编号无误报。** 经营层 SBC（以股份为基础的酬金）202.3 亿元，编号 C2026 属正常年份。\n",
    )
    res_safe = _by_code(RS.check(safe_ok, mode="cloud"))
    assert res_safe["F1"][0] == "PASS", res_safe["F1"]

    # 保拦截：裸 C2、C1–C7、R066 仍必触发 F1 FAIL
    for snippet, expected_tok in (
        ("- ❓ **测试项。** 触发 C2 预警，需持续跟踪。", "C2"),
        ("- ✅ **测试项。** 未触发 C1–C7 组合预警。", "C1"),
        ("- ❓ **测试项。** 按 R066 核查分红覆盖。", "R066"),
    ):
        bad = text.replace(
            "## 二、十年财务速览与高危信号扫描\n",
            f"## 二、十年财务速览与高危信号扫描\n\n{snippet}\n",
        )
        res_bad = _by_code(RS.check(bad, mode="cloud"))
        assert res_bad["F1"][0] == "FAIL", f"{snippet} -> {res_bad['F1']}"
        assert expected_tok in res_bad["F1"][1], f"{snippet} -> {res_bad['F1']}"



