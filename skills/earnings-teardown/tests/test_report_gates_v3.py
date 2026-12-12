"""earnings-teardown v3.0.0 报告门禁（Q1 三层定量实质门 + 反估值倍数绕过）TDD 测试。"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"


def _load_assertions():
    spec = importlib.util.spec_from_file_location("et_ra_v3", SCRIPTS / "report_assertions.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _check(md_text, md_name="report_2026Q3.md"):
    mod = _load_assertions()
    rows = mod.check(md_text, md_path=Path(md_name), h8_mode="cloud")
    return {code: (st, desc) for code, st, desc in rows}


def _v3_draft(
    title="# 测试公司 2026Q3 财报拆解",
    body_lines=None,
    concl_lines=None,
    valuation_line="| 动态市盈率（TTM） | 15.0 倍 | 估值参考 |",
):
    concl = concl_lines if concl_lines is not None else [
        "**判断：一般，单季增速 +5.0%，毛利率维持 38.00%。**",
        "1. **判断1。** 单季营收 +5.0%。",
        "2. **判断2。** 毛利率 38.00%。",
        "3. **判断3。** 自由现金流 27.30 亿。",
    ]
    body = body_lines if body_lines is not None else [
        "单季营业收入 33.00 亿（同比 +5.0%），单季毛利率 38.00%，单季核心利润 6.80 亿。",
        "近 4 季滚动（TTM）营业收入 132.00 亿，TTM 核心利润 28.00 亿，对照 FY2025 年报 120.00 亿与 FY2024 年报 100.00 亿。",
        "经营现金流 35.00 亿，自由现金流 27.30 亿。",
    ]
    return "\n".join([
        title,
        "",
        "## 结论",
        *concl,
        "",
        "本季最大的未答之问：成本拆项（需 FY2026 年报核销）。",
        "",
        "## 一、基本盘与经营质量：核心主业稳健",
        "**判断：一般——主业平稳。**",
        "据公司 2026 年三季报合并利润表及附注，主业运行平稳。",
        *body,
        "",
        "## 四、估值快照",
        "| 指标 | 数值 | 说明 |",
        "|---|---|---|",
        valuation_line,
        "",
        "## 五、证伪条件、沉默登记与下期跟踪",
        "### 5.1 判断—证伪对照表",
        "| 判断 | 量化作废条件 | 观察时点 |",
        "|---|---|---|",
        "| 1 | 营收增速低于 2.0% | 2026Q4 |",
        "| 2 | 毛利率低于 35.0% | 2026 年报 |",
        "| 3 | 自由现金流低于 20.0 亿 | 2026 年报 |",
        "",
        "### 5.2 沉默登记与未答之问",
        "| 类别 | 具体内容 | 下次观察点 |",
        "|---|---|---|",
        "| 财报答不了 | 季报未拆材料与人工占比 | 2026 年报附注 |",
        "",
        "## 六、资料链接与自算留痕",
        "- 一手原文：2026_Q3公告.txt L120。",
        "- 手算台账（rules-numeric.md）：(33.00 - 20.46) / 33.00 = 38.00%。",
    ])


def test_q1_v3_quarterly_fails_when_only_ytd_and_valuation_ttm_pe():
    """季报若只写 9M 累计 + 单季，哪怕估值节写了「动态市盈率（TTM）15.0 倍」，缺经营 TTM 定量必须 FAIL Q1。"""
    md = _v3_draft(
        title="# 测试公司 2026Q3 财报拆解",
        body_lines=[
            "前三季累计营业收入 100.00 亿（同比 +2.0%），毛利率 38.00%，核心利润 21.50 亿。",
            "单季营业收入 33.00 亿（同比 +1.5%），单季毛利率 36.36%。",
        ],
        valuation_line="| 动态市盈率（TTM） | 15.0 倍 | 估值倍数不得冒充经营 TTM |",
    )
    st, desc = _check(md, "test_2026Q3.md")["Q1"]
    assert st == "FAIL", f"期望 FAIL Q1，实际 {st}: {desc}"
    assert "TTM" in desc


def test_q1_v3_quarterly_passes_with_1q_ttm_and_prior_annuals():
    """季报（Q1/Q3）具备 1Q 单季 + TTM 经营定量 + 同比/前两年年报 + ≥2 组质量维度 → PASS Q1。"""
    st_q3, desc_q3 = _check(_v3_draft("# 测试公司 2026Q3 财报拆解"), "test_2026Q3.md")["Q1"]
    assert st_q3 == "PASS", desc_q3

    st_q1, desc_q1 = _check(_v3_draft("# 测试公司 2026Q1 财报拆解"), "test_2026Q1.md")["Q1"]
    assert st_q1 == "PASS", desc_q1


def test_q1_v3_semiannual_exempts_single_quarter_but_requires_spliced_ttm():
    """半年报（H1/中报）豁免强制拆单季，但必须具备半年度定量 + 拼接去年下半年 TTM 定量；只写 H1 不写 TTM → FAIL Q1。"""
    h1_ok = _v3_draft(
        title="# 测试公司 2026H1 半年报拆解",
        body_lines=[
            "上半年营业收入 60.00 亿（同比 +8.0%），毛利率 40.00%，核心利润 14.00 亿。",
            "拼接去年下半年组成近 12 个月（TTM）营业收入 125.00 亿，TTM 核心利润 29.00 亿（FY2025 年报 120.00 亿）。",
        ],
    )
    st_ok, desc_ok = _check(h1_ok, "test_2026H1.md")["Q1"]
    assert st_ok == "PASS", desc_ok

    h1_no_ttm = _v3_draft(
        title="# 测试公司 2026H1 半年报拆解",
        body_lines=[
            "上半年累计营业收入 60.00 亿（同比 +8.0%），毛利率 40.00%，核心利润 14.00 亿。",
            "经营现金流 15.00 亿，自由现金流 12.00 亿。",
        ],
    )
    st_bad, desc_bad = _check(h1_no_ttm, "test_2026H1.md")["Q1"]
    assert st_bad == "FAIL", f"半年报缺拼接 TTM 必须 FAIL，实际 {st_bad}: {desc_bad}"
    assert "TTM" in desc_bad


def test_q1_v3_annual_report_naturally_satisfies_12m_window_without_literal_ttm():
    """年报（FY）天然是 12 个月整年，具备全年 FY 定量 + 同比/前两年对照 + ≥2 组质量维度即可 PASS（不强求硬写 TTM 字样）。"""
    fy_ok = _v3_draft(
        title="# 测试公司 2025 年报拆解",
        body_lines=[
            "2025 全年营业收入 120.00 亿（同比 +20.0%，FY2024 为 100.00 亿），全年毛利率 48.33%，全年核心利润 30.00 亿。",
            "Q4 单季营收 28.00 亿（同比 +12.0%），全年经营现金流 31.00 亿，自由现金流 24.00 亿。",
        ],
        valuation_line="| 市盈率 | 14.0 倍 | 按 FY2025 归母计 |",
    )
    st_ok, desc_ok = _check(fy_ok, "test_2025FY.md")["Q1"]
    assert st_ok == "PASS", desc_ok


def test_w1_passes_when_abbreviations_explained_on_first_mention():
    """首现均附中文全称与释义，后文复用裸缩写 → W1 PASS。"""
    md = _v3_draft(
        body_lines=[
            "单季营业收入 33.00 亿（同比 +5.0%），单季毛利率 38.00%，单季核心利润 6.80 亿。",
            "近 4 季滚动（TTM）营业收入 132.00 亿，TTM 核心利润 28.00 亿，对照 FY2025 年报 120.00 亿与 FY2024 年报 100.00 亿。",
            "应收账款周转天数（DSO）106.1 天，后续正文 DSO 回落不误报。",
            "经营现金流（OCF）35.00 亿，自由现金流（FCF）27.30 亿，股权激励费用（SBC）2.10 亿；后文 SBC 占收比平稳。",
        ],
    )
    st, desc = _check(md, "test_2026Q3.md")["W1"]
    assert st == "PASS", desc


def test_w1_warns_nonblocking_on_unexplained_abbreviations_and_internal_ids(tmp_path):
    """复现携程伴读 6 类缩写/内部编号未首现释义场景 → W1 精确告警但不阻断（exit 0）。"""
    md = _v3_draft(
        concl_lines=[
            "**判断：一般，单季增速 +5.0%，期末 DSO 升至 106.1 天。**",
            "1. **判断1。** 单季营收 +5.0%。",
            "2. **判断2。** 毛利率 38.00%，9M SBC 增至 12 亿。",
            "3. **判断3。** 自由现金流 27.30 亿。",
        ],
        body_lines=[
            "单季营业收入 33.00 亿（同比 +5.0%），单季毛利率 38.00%，单季核心利润 6.80 亿。",
            "近 4 季滚动（TTM）营业收入 132.00 亿，TTM 核心利润 28.00 亿，对照 FY2025 年报 120.00 亿与 FY2024 年报 100.00 亿。",
            "受 SAMR 整改与 HTM 理财配置及酒店 RevPAR 走弱影响，前文写股权激励费用 12 亿。后文另见 CT-03 与 CT-007 跟踪指标。",
            "直到第二节末尾才写应收账款周转天数（DSO）106.1 天。",
            "经营现金流 35.00 亿，自由现金流 27.30 亿。",
        ],
    )
    rows = _check(md, "test_2026Q3.md")
    st, desc = rows["W1"]
    assert st == "WARN", f"期望 WARN W1，实际 {st}: {desc}"
    for tok in ("DSO", "SAMR", "HTM", "RevPAR", "SBC", "CT-03"):
        assert tok in desc, f"W1 告警漏点名 {tok}: {desc}"

    md_file = tmp_path / "warn_report_2026Q3.md"
    md_with_py = md + "\n- 自算留痕：`python3 scripts/calc_verify.py bundle.json --period 2026Q3`\n"
    md_file.write_text(md_with_py, encoding="utf-8")
    lint_proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "lint_report.py"), "--md", str(md_file)],
        capture_output=True, text=True,
    )
    assert lint_proc.returncode == 0, lint_proc.stdout + lint_proc.stderr
    assert "WARN  W1" in lint_proc.stdout
    assert "WARN=1" in lint_proc.stdout and "exit=0" in lint_proc.stdout

    accept_proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "accept_report.py"), "--md", str(md_file)],
        capture_output=True, text=True,
    )
    assert accept_proc.returncode == 0, accept_proc.stdout + accept_proc.stderr
    assert "WARN  W1" in accept_proc.stdout
    assert "WARN=1" in accept_proc.stdout and "exit=0" in accept_proc.stdout


def test_lint_report_html_standalone_and_combined_mode(tmp_path):
    """lint_report 支持独立 --html 及 --md + --html 联合扫描 KPI 卡片与图表副标题（非阻断 WARN）。"""
    bad_html = "\n".join([
        "<!DOCTYPE html><html><head><style>.kpi{content:'DSO'}</style></head><body>",
        "<div class='kpi-card'><div class='kpi'>DSO 106.1 天</div></div>",
        "<svg><text>CT-03 核心指标</text></svg>",
        "<h2>六、资料链接与自算留痕</h2><p>SAMR.txt</p>",
        "</body></html>",
    ])
    clean_html = "\n".join([
        "<!DOCTYPE html><html><body>",
        "<div class='kpi-card'><div class='kpi'>应收账款周转天数（DSO）106.1 天</div></div>",
        "<p>近 4 季滚动（TTM）营收 132 亿元；此后 TTM 保持平稳。</p>",
        "</body></html>",
    ])
    bad_hp = tmp_path / "bad.html"
    clean_hp = tmp_path / "clean.html"
    bad_hp.write_text(bad_html, encoding="utf-8")
    clean_hp.write_text(clean_html, encoding="utf-8")

    # 1) 独立 --html 检出 WARN W1
    r_bad = subprocess.run(
        [sys.executable, str(SCRIPTS / "lint_report.py"), "--html", str(bad_hp), "--json"],
        capture_output=True, text=True,
    )
    assert r_bad.returncode == 0, r_bad.stderr
    rows_bad = {r["code"]: r for r in json.loads(r_bad.stdout)}
    assert rows_bad["W1"]["status"] == "WARN"
    assert "DSO" in rows_bad["W1"]["desc"] and "CT-03" in rows_bad["W1"]["desc"]

    # 2) 独立 --html 合规稿 PASS W1
    r_clean = subprocess.run(
        [sys.executable, str(SCRIPTS / "lint_report.py"), "--html", str(clean_hp), "--json"],
        capture_output=True, text=True,
    )
    assert r_clean.returncode == 0, r_clean.stderr
    rows_clean = {r["code"]: r for r in json.loads(r_clean.stdout)}
    assert rows_clean["W1"]["status"] == "PASS"

    # 3) --md + --html 联合模式：MD PASS + 追加 W1-HTML 告警
    clean_md = tmp_path / "clean_2026Q3.md"
    clean_md.write_text(_v3_draft(), encoding="utf-8")
    r_both = subprocess.run(
        [sys.executable, str(SCRIPTS / "lint_report.py"), "--md", str(clean_md), "--html", str(bad_hp), "--json"],
        capture_output=True, text=True,
    )
    assert r_both.returncode == 0, r_both.stderr
    rows_both = {r["code"]: r for r in json.loads(r_both.stdout)}
    assert rows_both["W1"]["status"] == "PASS"
    assert rows_both["W1-HTML"]["status"] == "WARN"
    assert "DSO" in rows_both["W1-HTML"]["desc"]

