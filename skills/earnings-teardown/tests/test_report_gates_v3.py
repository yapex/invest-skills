"""earnings-teardown v3.0.0 报告门禁（Q1 三层定量实质门 + 反估值倍数绕过）TDD 测试。"""
from __future__ import annotations

import importlib.util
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
