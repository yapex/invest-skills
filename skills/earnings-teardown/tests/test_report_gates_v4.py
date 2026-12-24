"""earnings-teardown v4.0.0 报告门禁（议题优先级骨架 + W2 STE 表达扫描 + 反绕过）TDD 测试。"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"


def _load_assertions():
    spec = importlib.util.spec_from_file_location("et_ra_v4", SCRIPTS / "report_assertions.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _check(md_text, md_name="report_2026Q3.md", h8_mode="skip", md_path=None):
    mod = _load_assertions()
    rows = mod.check(md_text, md_path=md_path or Path(md_name), h8_mode=h8_mode)
    return {code: (st, desc) for code, st, desc in rows}


def _v4_draft(
    *,
    concl_heading="## 核心结论",
    judgments=None,
    unresolved="本季核心未决事项：分部毛利拆项未披露，须在 FY2026 年报附注核验。",
    body_extra="",
    sec1_source="据公司 2026 年三季报合并利润表及附注，主业运行平稳。",
    falsify_rows=None,
    silence_block=None,
    sec33_lines=None,
    concl_first=True,
):
    if judgments is None:
        judgments = [
            "1. **议题一（最高优先级｜现金流安全）**：Q3 单季营业收入 33.00 亿元（同比 +5.0%）。",
            "2. **议题二（次高优先级｜毛利率变动）**：Q3 单季毛利率为 38.00%，近 4 季滚动（TTM）核心利润率为 21.21%。",
        ]
    if falsify_rows is None:
        falsify_rows = [
            "| 1. 现金流安全 | 2027 年单季自由现金流（FCF）低于 10.00 亿元 | FY2026 年报 |",
            "| 2. 毛利率企稳 | 连续两季单季毛利率跌破 35.0% | 2027Q1 季报 |",
        ]
    if silence_block is None:
        silence_block = [
            "**管理层沉默登记（已核查公告与业绩会摘要）：**",
            "| 沉默类别 | 具体事实与对比 | 下期核实方式 |",
            "|---|---|---|",
            "| 披露缺口 | 季报未拆材料成本占比与汇率敏感度 | FY2026 年报成本附注核实 |",
        ]
    if sec33_lines is None:
        sec33_lines = [
            "- [1] `000001_2026_Q3公告.txt` L120（合并利润表）；`2025_FY年报.txt` L88。",
            "- 手算台账（`rules-numeric.md`）：(33.00 - 20.46) / 33.00 = 38.00%。",
        ]

    concl_block = [
        concl_heading,
        "",
        "公司第三季度经营稳健。单季营业收入为 33.00 亿元。毛利率为 38.00%。",
        "",
        *judgments,
        "",
        unresolved,
        "",
    ]
    sec1_block = [
        "## 一、核心议题拆解",
        "",
        "### 1.1 议题一：营业收入增长 5.0% 与毛利率维持 38.00%",
        f"{sec1_source}单季营业收入为 33.00 亿元，单季核心利润为 6.80 亿元。",
        "近 4 季滚动（TTM）营业收入为 132.00 亿元，TTM 核心利润为 28.00 亿元，对照 FY2025 年报 120.00 亿元与 FY2024 年报 100.00 亿元。",
        "经营现金流（OCF）为 35.00 亿元，自由现金流（FCF）为 27.30 亿元。",
        body_extra,
        "",
        "## 二、基本盘与财务状况核查",
        "",
        "常规业务保持平稳。研发费用控制良好。",
        "",
    ]
    head = ["# 测试公司（00001）2026 年第三季度财报拆解", ""]
    top = head + ((concl_block + sec1_block) if concl_first else (sec1_block + concl_block))
    appendix = [
        "## 三、研究附录",
        "",
        "### 3.1 判断—证伪对照表、管理层沉默登记与上期跟踪项复核",
        "",
        "| 核心判断 | 量化作废条件 | 观察时点 |",
        "|---|---|---|",
        *falsify_rows,
        "",
        *silence_block,
        "",
        "**上期跟踪项复核**：上期跟踪项已继续观察。",
        "",
        "### 3.2 完整财务与对标底表",
        "",
        "| 科目 | 2026Q3 单季 | TTM |",
        "|---|---:|---:|",
        "| 营业收入（亿元） | 33.00 | 132.00 |",
        "",
        "### 3.3 数据引用索引与验算记录",
        "",
        *sec33_lines,
    ]
    return "\n".join(line for line in (top + appendix) if line is not None)


def test_v4_happy_path_all_gates_pass_including_w2():
    """合规 v4 四段式报告（核心结论 + 2 条带数议题 + 3.1/3.2/3.3 + STE 100% 表达）全门禁 PASS。"""
    res = _check(_v4_draft())
    for code in ("H1", "H3", "H4", "H5", "H7", "Q1", "Q2", "Q3", "W1", "W2", "F3"):
        assert res[code][0] == "PASS", f"{code} 应 PASS，实际 {res[code]}"


def test_v4_h1_h3_h4_rules_and_legacy_v3_no_relaxation():
    """v4 允许核心结论 2 条带数议题，但 1 条或无数字必 FAIL；旧版「## 结论」仍严格要求 ≥3 条（零放宽）。"""
    not_first = _v4_draft(concl_first=False)
    assert _check(not_first)["H1"][0] == "FAIL"

    one_item = _v4_draft(judgments=["1. **议题一**：单季营业收入 33.00 亿元（同比 +5.0%）。"])
    assert _check(one_item)["H3"][0] == "FAIL"

    no_nums = _v4_draft(judgments=[
        "1. **议题一**：公司主营业务保持稳健。",
        "2. **议题二**：成本管控持续推进。",
    ])
    assert _check(no_nums)["H3"][0] == "FAIL"

    legacy_two = _v4_draft(concl_heading="## 结论")
    assert _check(legacy_two)["H3"][0] == "FAIL", "旧版 ## 结论 不得放宽 3 条判断门槛"

    no_unresolved = _v4_draft(unresolved="本季全部事项均已看清。")
    assert _check(no_unresolved)["H4"][0] == "FAIL"

    alt_unresolved = _v4_draft(unresolved="本期未决事项：成本明细须等年报。")
    assert _check(alt_unresolved)["H4"][0] == "PASS"


def test_v4_h7_ignores_silence_table_inside_sec31():
    """3.1 同时存在证伪表（1 行）与沉默表（3 行）且有 2 条议题时，不得借沉默表行数凑 H7。"""
    md = _v4_draft(
        falsify_rows=["| 1. 现金流安全 | 2027 年 FCF 低于 10.00 亿元 | FY2026 年报 |"],
        silence_block=[
            "**管理层沉默登记（已核查公告与业绩会摘要）：**",
            "| 沉默类别 | 具体事实 | 下期核实 |",
            "|---|---|---|",
            "| 口径切换 | Q3 删去部分增速说明 | FY2026 年报核实 |",
            "| 缺席指引 | 未给出 2026Q4 收入区间 | Q4 公告核实 |",
            "| 披露缺口 | 未拆人工与材料成本 | FY2026 年报核实 |",
        ],
    )
    st, desc = _check(md)["H7"]
    assert st == "FAIL", f"沉默表不得顶包证伪表行数：{st} {desc}"


def test_v4_q2_isolates_sec33_and_blocks_body_or_sec31_sec32_raw_anchors():
    """3.3 放行裸文件名与 L 行号；若出现在核心结论、一/二节或 3.1/3.2 均 FAIL Q2。"""
    bad_sec1 = _v4_draft(sec1_source="详见 `000001_2026_Q3公告.txt` L120 合并利润表。")
    st1, desc1 = _check(bad_sec1)["Q2"]
    assert st1 == "FAIL" and "移至文末" in desc1

    bad_sec31 = _v4_draft(
        falsify_rows=[
            "| 1. 现金流安全 | 2027 年 FCF 低于 10.00 亿元（见 `q3.txt`） | FY2026 年报 |",
            "| 2. 毛利率企稳 | 连续两季单季毛利率跌破 35.0% | 2027Q1 季报 |",
        ]
    )
    assert _check(bad_sec31)["Q2"][0] == "FAIL"

    call_in_sec33 = _v4_draft(
        sec33_lines=[
            "- [1] `000001_2026_Q3公告.txt` L120；业绩会 `[call 2026Q3 12:30]`。",
            "- 手算台账（`rules-numeric.md`）：(33.00 - 20.46) / 33.00 = 38.00%。",
        ]
    )
    assert _check(call_in_sec33)["Q2"][0] == "PASS"


def test_v4_q3_silence_block_supports_list_and_table_and_blocks_empty_stub():
    """3.1 粗体沉默登记支持编号列表与表格；但若沉默块为空或写「数据不足」，即使证伪表完整也必须 FAIL Q3。"""
    tencent_list_style = _v4_draft(
        silence_block=[
            "**管理层口径变化与沉默登记（对照 2026Q2 与 2026Q3）：**",
            "1. **战略重点调整**：管理层削减元宝投入，重心转向企业软件。",
            "2. **关键沉默区**：未拆分新产品亏损内部构成。",
        ]
    )
    assert _check(tencent_list_style)["Q3"][0] == "PASS"

    empty_table_stub = _v4_draft(
        silence_block=[
            "**管理层沉默登记（已核查公告与业绩会摘要）：**",
            "| 沉默类别 | 具体事实 | 下期核实 |",
            "|---|---|---|",
        ]
    )
    assert _check(empty_table_stub)["Q3"][0] == "FAIL"

    lazy_stub = _v4_draft(
        silence_block=[
            "**管理层沉默登记（已核查公告与业绩会摘要）：**",
            "| 沉默类别 | 具体事实 | 下期核实 |",
            "|---|---|---|",
            "| 成本 | 数据不足 | 等年报 |",
        ]
    )
    assert _check(lazy_stub)["Q3"][0] == "FAIL"


def test_v4_f3_sec33_local_and_cloud_modes(tmp_path):
    """local 模式下 3.3 须含 .py 留痕；cloud 模式下 3.3 认手算台账或 calc_verify.py 命令+算式，拒绝无算式裸脚本。"""
    no_py_local = _v4_draft(sec33_lines=["- [1] `000001_2026_Q3公告.txt` L120（合并利润表）。"])
    assert _check(no_py_local, h8_mode="local")["F3"][0] == "FAIL"

    with_py_local = _v4_draft(
        sec33_lines=[
            "- [1] `000001_2026_Q3公告.txt` L120。",
            "- 自算：`python3 scripts/calc_verify.py bundle.json --period 2026Q3`",
        ]
    )
    assert _check(with_py_local, h8_mode="local")["F3"][0] == "PASS"

    bare_py_cloud = _v4_draft(
        sec33_lines=[
            "- [1] `000001_2026_Q3公告.txt` L120。",
            "- 自算：`python3 scripts/calc_verify.py bundle.json`",
        ]
    )
    assert _check(bare_py_cloud, h8_mode="skip")["F3"][0] == "FAIL"


def test_v4_w2_ste_warns_nonblocking_in_md_and_html_cli(tmp_path):
    """MD/HTML 违背 STE 100% 产出非阻断 WARN W2 / W2-HTML；合规稿 PASS。"""
    bad_md = _v4_draft(
        body_extra="因为核心现金牛产品市场出现暴跌，内部存在披露黑箱，该局面呈现持续阵痛并被进一步进行放大，整体显著削弱。"
    )
    res_bad = _check(bad_md)
    assert res_bad["W2"][0] == "WARN"
    assert "被" in res_bad["W2"][1] and "黑话" in res_bad["W2"][1]

    md_path = tmp_path / "clean_v4_2026Q3.md"
    md_path.write_text(
        _v4_draft(
            sec33_lines=[
                "- [1] `000001_2026_Q3公告.txt` L120。",
                "- 自算：`python3 scripts/calc_verify.py bundle.json --period 2026Q3`",
                "- 算式：(33.00 - 20.46) / 33.00 = 38.00%",
            ]
        ),
        encoding="utf-8",
    )
    bad_html = tmp_path / "bad_v4.html"
    bad_html.write_text(
        "<!DOCTYPE html><html><body>"
        "<p>近 4 季滚动（TTM）营业收入为 132 亿元，营业收入被市场低估并呈现大幅波动。</p>"
        "<svg><text>现金牛资产被挤占</text></svg>"
        "</body></html>",
        encoding="utf-8",
    )

    proc_html_only = subprocess.run(
        [sys.executable, str(SCRIPTS / "lint_report.py"), "--html", str(bad_html), "--json"],
        capture_output=True, text=True,
    )
    assert proc_html_only.returncode == 0, proc_html_only.stderr
    html_rows = {r["code"]: r for r in json.loads(proc_html_only.stdout)}
    assert html_rows["W1"]["status"] == "PASS"
    assert html_rows["W2"]["status"] == "WARN"
    assert "被" in html_rows["W2"]["desc"]

    proc_both = subprocess.run(
        [
            sys.executable, str(SCRIPTS / "lint_report.py"),
            "--md", str(md_path), "--html", str(bad_html),
            "--mode", "local", "--skip-h8", "--json",
        ],
        capture_output=True, text=True,
    )
    assert proc_both.returncode == 0, proc_both.stderr
    both_rows = {r["code"]: r for r in json.loads(proc_both.stdout)}
    assert both_rows["W2"]["status"] == "PASS"
    assert both_rows["W1-HTML"]["status"] == "PASS"
    assert both_rows["W2-HTML"]["status"] == "WARN"


def test_v4_q1_fails_when_core_kpi_or_table_a_is_all_dashes():
    """正文有全部定量数字时，若核心指标表或表 A 的营收/利润行全为「—」，Q1 必须 FAIL。"""
    blank_core_table = "\n".join([
        "| 核心指标（亿元，除标注外） | 最新单季（FY2026Q3，主重） | 同比 / 环比 | 近 4 季滚动（TTM，次之） | 前两年年报（FY2024 → FY2025） |",
        "|---|---:|---:|---:|---:|",
        "| 营业收入 | — | — / — | — | — |",
        "| 毛利（毛利率） | —（—） | — / — | —（—） | — |",
        "| 营业利润（核心利润缺项回退）（利润率） | —（—） | — / — | —（—） | — |",
        "| 归母净利润（净利率） | —（—） | — / — | —（—） | — |",
        "| 经营活动现金流（OCF）/ 自由现金流（FCF） | — / — | — / — | — / — | — |",
    ])
    md_blank_core = _v4_draft(unresolved=blank_core_table + "\n\n核心未决事项：分部毛利待核验。")
    st_core, desc_core = _check(md_blank_core)["Q1"]
    assert st_core == "FAIL", f"空核心指标表必须 FAIL Q1，实际 {st_core}: {desc_core}"
    assert "—" in desc_core or "空" in desc_core

    blank_table_a = "\n".join([
        "#### 表 A：三层滚动核心利润表（单位：亿元）",
        "",
        "| 科目 | FY2026Q3 单期 | FY2025Q3 | 同比 | FY2026Q2 | TTM | FY2025 | FY2024 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
        "| 营业收入 | — | — | — | — | — | — | — |",
        "| 营业成本 | — | — | — | — | — | — | — |",
        "| 毛利 | — | — | — | — | — | — | — |",
        "| 营业利润（核心利润缺项回退） | — | — | — | — | — | — | — |",
        "| 归母净利润 | — | — | — | — | — | — | — |",
        "| 经营现金流 | — | — | — | — | — | — | — |",
        "| 自由现金流 | — | — | — | — | — | — | — |",
    ])
    md_blank_a = _v4_draft(body_extra="\n" + blank_table_a + "\n")
    st_a, desc_a = _check(md_blank_a)["Q1"]
    assert st_a == "FAIL", f"空表 A 必须 FAIL Q1，实际 {st_a}: {desc_a}"
    assert "—" in desc_a or "空" in desc_a

    # 港股季报缺现金流时，只要营收/毛利/利润行有真实数字，Q1 仍须 PASS
    hk_ok_table = "\n".join([
        "| 核心指标（亿元，除标注外） | 最新单季（FY2026Q3，主重） | 同比 / 环比 | 近 4 季滚动（TTM，次之） | 前两年年报（FY2024 → FY2025） |",
        "|---|---:|---:|---:|---:|",
        "| 营业收入 | 192.53 | +5.0% / +22.9% | 665.22 | 532.94 → 624.09 |",
        "| 毛利（毛利率） | 156.07（81.1%） | +4.2% / +24.8% | 534.72（80.4%） | 81.3% → 80.6% |",
        "| 营业利润（核心利润缺项回退）（利润率） | 55.00（28.6%） | -1.3% / +476.2% | 151.14（22.7%） | 26.6% → 25.3% |",
        "| 归母净利润（净利率） | 48.24（25.1%） | -75.7% / +296.3% | 165.17（24.8%） | 32.0% → 53.3% |",
        "| 经营活动现金流（OCF）/ 自由现金流（FCF） | — / — | — / — | — / — | — |",
    ])
    md_hk_ok = _v4_draft(unresolved=hk_ok_table + "\n\n核心未决事项：季报未披露现金流。")
    assert _check(md_hk_ok)["Q1"][0] == "PASS"

