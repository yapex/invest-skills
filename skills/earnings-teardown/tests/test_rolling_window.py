"""三层滚动窗口引擎（1Q 主重 / 4Q TTM 次之 / 前两年年报趋势）TDD 测试套件。"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"


def _load_calc_verify():
    path = SCRIPTS / "calc_verify.py"
    spec = importlib.util.spec_from_file_location("et_calc_verify_rw", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _cell(val, period_end=None):
    c = {"value": val, "source": {"tier": "L1", "file": "report.txt", "line": 10, "quote": "原文"}}
    if period_end:
        c["period_end"] = period_end
    return c


def _make_bundle(market, currency, periods_data, data_through, fiscal_year_end="12-31"):
    """按 {period: {field: value_in_yi}} 构造合规 bundle（所有金额单位 CNY_mn / HKD_mn / USD_mn）。"""
    unit = f"{currency}_mn"
    balance_fields = {
        "accounts_receivable", "inventory", "contract_liab", "deferred_revenue",
        "fixed_assets", "construction_in_progress", "total_assets", "parent_equity",
        "total_equity", "minority_interest_equity", "cash_and_equivalents",
        "interest_bearing_debt", "total_shares",
    }
    fields = {}
    for p, row in periods_data.items():
        for fname, val_yi in row.items():
            if fname == "period_end":
                continue
            f = fields.setdefault(fname, {
                "unit": ("shares_mn" if fname == "total_shares" else unit),
                "cumulative": fname not in balance_fields,
                "values": {},
            })
            f["values"][p] = _cell(None if val_yi is None else round(val_yi * 100.0, 4), row.get("period_end"))
    return {
        "schema_version": "1.0",
        "meta": {
            "company": "测试公司",
            "code": "test001",
            "market": market,
            "currency": currency,
            "data_through": data_through,
            "fiscal_year_end": fiscal_year_end,
        },
        "fields": fields,
        "issues": [],
    }


def _cn_multi_year_bundle():
    """CN A 股 3 年完整季度累计包（FY2024..FY2026Q3），含明显季节性（Q3 旺季毛利率高）检验 TTM 非算术平均。"""
    # FY2024: Q1=20, H1=45, Q3=80, FY=100
    # FY2025: Q1=24, H1=52, Q3=92, FY=120  (Q4=28)
    # FY2026: Q1=28, H1=60, Q3=104 (Q2=32, Q3=44)
    # TTM(FY2026Q3) = 104 + 120 - 92 = 132 (= 25Q4:28 + 26Q1:28 + 26Q2:32 + 26Q3:44)
    def row(rev, cost, tax, sell, admin, rd, intr, np_, ocf, capex, ar=None, inv=None):
        d = {
            "operating_revenue": rev,
            "total_revenue": rev,
            "operating_cost": cost,
            "tax_surcharge": tax,
            "sell_expense": sell,
            "admin_expense": admin,
            "rd_expense": rd,
            "interest_expense": intr,
            "parent_net_profit": np_,
            "net_profit": np_,
            "operating_cash_flow": ocf,
            "capital_expenditure": capex,
        }
        if ar is not None:
            d["accounts_receivable"] = ar
        if inv is not None:
            d["inventory"] = inv
        return d

    return _make_bundle("cn", "CNY", {
        "FY2024":   row(100, 50, 2, 10, 6, 4, 1, 22, 26, 6, ar=12, inv=8),
        "FY2025Q1": row(24,  14, 0.5, 2.5, 1.5, 1.0, 0.2, 3.5, 4.0, 1.0),
        "FY2025H1": row(52,  29, 1.1, 5.2, 3.1, 2.0, 0.5, 9.0, 10.5, 2.5),
        "FY2025Q3": row(92,  46, 1.9, 9.0, 4.8, 3.2, 0.8, 21.0, 23.0, 4.5, ar=15, inv=9),
        "FY2025":   row(120, 62, 2.5, 12.0, 6.5, 4.5, 1.0, 27.0, 31.0, 7.0, ar=14, inv=10),
        "FY2026Q1": row(28,  17, 0.6, 3.2, 1.6, 1.1, 0.2, 3.6, 4.5, 1.2),
        "FY2026H1": row(60,  34, 1.3, 6.8, 3.4, 2.3, 0.5, 9.8, 12.0, 2.8, ar=16, inv=11),
        "FY2026Q3": row(104, 50, 2.2, 11.4, 5.4, 3.6, 0.8, 24.0, 27.0, 5.2, ar=18, inv=12),
    }, data_through="FY2026Q3")


def test_cn_q3_full_single_quarter_ttm_and_annual_comparison():
    """CN Q3：全科单季（含核心利润/比率桥/YoY/QoQ）+ TTM（YTD+FY-YTD_prev，非算术平均）+ FY2024/FY2025 对照。"""
    mod = _load_calc_verify()
    b = _cn_multi_year_bundle()
    summary = mod.calc_rolling_summary(b, "FY2026Q3")

    # Layer 1: 2026Q3 单季 (104-60=44 rev, 50-34=16 cost, sell=11.4-6.8=4.6, admin=5.4-3.4=2.0,
    # rd=3.6-2.3=1.3, tax=2.2-1.3=0.9, intr=0.8-0.5=0.3 -> core=44-16-0.9-4.6-2.0-1.3-0.3=18.9)
    sq = summary["single_quarter"]
    assert sq["mode"] == "quarter"
    assert sq["period"] == "FY2026Q3"
    assert sq["values"]["revenue"] == pytest.approx(44.0e8, rel=1e-6)
    assert sq["values"]["operating_cost"] == pytest.approx(16.0e8, rel=1e-6)
    assert sq["values"]["core_profit"] == pytest.approx(18.9e8, rel=1e-6)
    assert sq["values"]["operating_cash_flow"] == pytest.approx(15.0e8, rel=1e-6)
    assert sq["values"]["free_cash_flow"] == pytest.approx(12.6e8, rel=1e-6)
    # 2025Q3 单季 rev = 92 - 52 = 40 -> YoY = +10.00%; 2026Q2 rev = 60 - 28 = 32 -> QoQ = +37.50%
    assert sq["yoy"]["revenue"] == pytest.approx(10.0, abs=1e-4)
    assert sq["qoq"]["revenue"] == pytest.approx(37.5, abs=1e-4)
    # 单季比率桥：毛利率 = (44-16)/44 = 63.6364% vs 25Q3 (40-17)/40 = 57.50% (+6.14pp)
    gm_item = next(it for it in sq["margin_bridge"]["items"] if it["key"] == "gross_margin")
    assert gm_item["curr"] == pytest.approx(63.6364, abs=1e-3)
    assert gm_item["prev"] == pytest.approx(57.5, abs=1e-3)
    assert gm_item["delta_pp"] == pytest.approx(6.1364, abs=1e-3)

    # Layer 2: TTM(FY2026Q3) = 26Q3 + FY2025 - 25Q3
    # rev = 104 + 120 - 92 = 132; cost = 50 + 62 - 46 = 66 -> TTM GM = 50.00%
    # core_profit: tax=2.8, sell=14.4, admin=7.1, rd=4.9, intr=1.0 -> 132-66-2.8-14.4-7.1-4.9-1.0 = 35.8
    # ocf = 27 + 31 - 23 = 35; capex = 5.2 + 7.0 - 4.5 = 7.7 -> fcf = 27.3
    ttm = summary["ttm"]
    assert ttm["is_annual"] is False
    assert ttm["overlap_with_prev_fy_quarters"] == 1
    assert ttm["lookback_quarters"] == 1
    assert ttm["values"]["revenue"] == pytest.approx(132.0e8, rel=1e-6)
    assert ttm["values"]["operating_cost"] == pytest.approx(66.0e8, rel=1e-6)
    assert ttm["values"]["gross_margin"] == pytest.approx(50.0, abs=1e-4)
    assert ttm["values"]["core_profit"] == pytest.approx(35.8e8, rel=1e-6)
    assert ttm["values"]["operating_cash_flow"] == pytest.approx(35.0e8, rel=1e-6)
    assert ttm["values"]["free_cash_flow"] == pytest.approx(27.3e8, rel=1e-6)
    assert ttm["values"]["ocf_to_core"] == pytest.approx(35.0 / 35.8, abs=1e-4)
    # TTM DSO = 18 * 365 / 132 = 49.7727 天; DIO = 12 * 365 / 66 = 66.3636 天
    assert ttm["turnover"]["dso_days"] == pytest.approx(18.0 * 365.0 / 132.0, abs=1e-3)
    assert ttm["turnover"]["dio_days"] == pytest.approx(12.0 * 365.0 / 66.0, abs=1e-3)
    assert ttm["cashflow_cutoff_period"] == "FY2026Q3"

    # Layer 3: 前两年年报对照 FY2024 -> FY2025 -> TTM(FY2026Q3)
    ann = summary["annual_comparison"]
    assert [c["period"] for c in ann["columns"]] == ["FY2024", "FY2025", "TTM(FY2026Q3)"]
    assert ann["overlap_warning"] is not None and "1 季重叠" in ann["overlap_warning"]
    assert ann["fy_prev_yoy"]["revenue"] == pytest.approx(20.0, abs=1e-4)
    assert ann["ttm_vs_fy_prev"]["revenue_diff"] == pytest.approx(12.0e8, rel=1e-6)


def test_cn_q1_ttm_looks_back_3_quarters_and_qoq_uses_prev_q4():
    """Q1 一季报：TTM = Q1 + FY₋₁ − 上年 Q1（追溯 3 季、与 FY₋₁ 重叠 3 季），QoQ 自动用上年 Q4。"""
    mod = _load_calc_verify()
    b = _cn_multi_year_bundle()
    summary = mod.calc_rolling_summary(b, "FY2026Q1")

    sq = summary["single_quarter"]
    assert sq["mode"] == "quarter"
    assert sq["values"]["revenue"] == pytest.approx(28.0e8, rel=1e-6)
    assert sq["yoy"]["revenue"] == pytest.approx((28.0 - 24.0) / 24.0 * 100.0, abs=1e-4)
    # 2025Q4 = FY2025(120) - FY2025Q3(92) = 28 -> QoQ = 0.0%
    assert sq["qoq"]["revenue"] == pytest.approx(0.0, abs=1e-4)

    ttm = summary["ttm"]
    assert ttm["overlap_with_prev_fy_quarters"] == 3
    assert ttm["lookback_quarters"] == 3
    # TTM(26Q1) = 28 + 120 - 24 = 124
    assert ttm["values"]["revenue"] == pytest.approx(124.0e8, rel=1e-6)
    assert "3 季重叠" in summary["annual_comparison"]["overlap_warning"]


def test_hk_pure_semiannual_h1_splices_prev_h2_into_ttm_without_q1():
    """纯半年报港股（无 Q1/Q3）：H1 不强拆单季，显式拼接去年 H2（FY₋₁ − H1₋₁）组成 12 个月 TTM。"""
    mod = _load_calc_verify()
    b = _make_bundle("hk", "CNY", {
        "FY2024":   {"total_revenue": 60, "operating_cost": 24, "sell_expense": 12, "admin_expense": 6, "interest_expense": 0.5, "parent_net_profit": 14, "operating_cash_flow": 16, "capital_expenditure": 3},
        "FY2025H1": {"total_revenue": 33, "operating_cost": 13, "sell_expense": 6.5, "admin_expense": 3.0, "interest_expense": 0.2, "parent_net_profit": 8, "operating_cash_flow": 9, "capital_expenditure": 1.5},
        "FY2025":   {"total_revenue": 70, "operating_cost": 28, "sell_expense": 14, "admin_expense": 6.5, "interest_expense": 0.5, "parent_net_profit": 17, "operating_cash_flow": 19, "capital_expenditure": 3.5},
        "FY2026H1": {"total_revenue": 38, "operating_cost": 15, "sell_expense": 7.5, "admin_expense": 3.2, "interest_expense": 0.2, "parent_net_profit": 9.5, "operating_cash_flow": 11, "capital_expenditure": 1.8},
    }, data_through="FY2026H1")
    summary = mod.calc_rolling_summary(b, "FY2026H1")

    sq = summary["single_quarter"]
    assert sq["mode"] == "semiannual"
    assert sq["values"]["revenue"] == pytest.approx(38.0e8, rel=1e-6)
    assert sq["yoy"]["revenue"] == pytest.approx((38.0 - 33.0) / 33.0 * 100.0, abs=1e-4)

    ttm = summary["ttm"]
    assert ttm["overlap_with_prev_fy_quarters"] == 2
    # 去年 H2 = FY2025(70) - FY2025H1(33) = 37; TTM = 38 + 37 = 75
    assert ttm["spliced_prev_h2"]["revenue"] == pytest.approx(37.0e8, rel=1e-6)
    assert ttm["values"]["revenue"] == pytest.approx(75.0e8, rel=1e-6)
    # 港股研发未单列（已含于 G&A）不阻断核心利润：TTM 核心利润 = 75 - 30 - 15 - 6.7 - 0.5 = 22.8
    assert ttm["values"]["core_profit"] == pytest.approx(22.8e8, rel=1e-6)
    assert ttm["values"]["free_cash_flow"] == pytest.approx(((11 + 19 - 9) - (1.8 + 3.5 - 1.5)) * 1e8, rel=1e-6)


def test_annual_fy_merges_ttm_with_fy_and_computes_q4_or_h2():
    """年报 FY：TTM 天然等于 FY 本身（overlap=0，3 列为 FY2024→FY2025→FY2026 不重复），同时倒算 Q4 单季。"""
    mod = _load_calc_verify()
    b = _cn_multi_year_bundle()
    summary = mod.calc_rolling_summary(b, "FY2025")

    assert summary["ttm"]["is_annual"] is True
    assert summary["ttm"]["overlap_with_prev_fy_quarters"] == 0
    assert summary["ttm"]["values"]["revenue"] == pytest.approx(120.0e8, rel=1e-6)
    assert [c["period"] for c in summary["annual_comparison"]["columns"]] == ["FY2023", "FY2024", "FY2025"]
    assert summary["annual_comparison"]["overlap_warning"] is None
    # Q4 单季 = 120 - 92 = 28
    assert summary["single_quarter"]["mode"] == "quarter"
    assert summary["single_quarter"]["values"]["revenue"] == pytest.approx(28.0e8, rel=1e-6)


def test_hk_quarter_without_cashflow_isolates_cutoff_and_forbids_cross_section_ratio():
    """港股季报缺现金流量表（携程场景）：利润表滚到 Q3 TTM，现金流止步最近完整截面，严禁跨截面算获现率。"""
    mod = _load_calc_verify()
    b = _make_bundle("hk", "CNY", {
        "FY2024":   {"total_revenue": 532.94, "operating_cost": 100.0, "sell_expense": 110.0, "admin_expense": 40.0, "interest_expense": 5.0, "parent_net_profit": 170.0, "operating_cash_flow": 196.25, "capital_expenditure": 8.0},
        "FY2025Q3": {"total_revenue": 470.11, "operating_cost": 88.82, "sell_expense": 105.06, "admin_expense": 32.78, "rd_expense": 111.08, "interest_expense": 7.35, "parent_net_profit": 290.0},
        "FY2025":   {"total_revenue": 624.09, "operating_cost": 121.19, "sell_expense": 149.09, "admin_expense": 45.0, "rd_expense": 150.0, "interest_expense": 9.0, "parent_net_profit": 333.0, "operating_cash_flow": 143.79, "capital_expenditure": 7.97},
        "FY2026H1": {"total_revenue": 318.71, "operating_cost": 64.90, "sell_expense": 75.88, "admin_expense": 74.56, "rd_expense": 78.54, "interest_expense": 2.33, "parent_net_profit": 0.41},
        "FY2026Q3": {"total_revenue": 511.24, "operating_cost": 101.36, "sell_expense": 122.21, "admin_expense": 86.96, "rd_expense": 120.88, "interest_expense": 3.25, "parent_net_profit": 48.65},
    }, data_through="FY2026Q3")
    summary = mod.calc_rolling_summary(b, "FY2026Q3")
    ttm = summary["ttm"]

    # 利润表 TTM 正常算到 FY2026Q3：511.24 + 624.09 - 470.11 = 665.22 亿
    assert ttm["values"]["revenue"] == pytest.approx(665.22e8, rel=1e-4)
    # 现金流必须隔离：不能填 FY2025 的 143.79 冒充 Q3 TTM OCF，且获现率/净现比严格 None
    assert ttm["values"]["operating_cash_flow"] is None
    assert ttm["values"]["ocf_to_core"] is None
    assert ttm["values"]["ocf_to_parent"] is None
    assert ttm["cashflow_cutoff_period"] == "FY2025"
    assert ttm["cashflow_cutoff_ocf"] == pytest.approx(143.79e8, rel=1e-4)
    assert "跨截面" in (ttm["cashflow_cutoff_note"] or "")


def test_us_non_calendar_fy_ttm_and_missing_fy_reports_exact_missing_period():
    """美股非自然年财年（09-27）用 sga_expense 正常算单季+TTM；缺上年 FY 时明确报缺期名、不静默填 0。"""
    mod = _load_calc_verify()
    us_ok = _make_bundle("us", "USD", {
        "FY2024":   {"total_revenue": 3910, "operating_cost": 2100, "sga_expense": 260, "rd_expense": 310, "parent_net_profit": 937, "operating_cash_flow": 1180, "capital_expenditure": 94},
        "FY2025Q1": {"total_revenue": 1243, "operating_cost": 660, "sga_expense": 70, "rd_expense": 82, "parent_net_profit": 363, "operating_cash_flow": 299, "capital_expenditure": 29},
        "FY2025":   {"total_revenue": 4100, "operating_cost": 2180, "sga_expense": 275, "rd_expense": 335, "parent_net_profit": 1020, "operating_cash_flow": 1250, "capital_expenditure": 105},
        "FY2026Q1": {"total_revenue": 1310, "operating_cost": 690, "sga_expense": 74, "rd_expense": 88, "parent_net_profit": 390, "operating_cash_flow": 320, "capital_expenditure": 31},
    }, data_through="FY2026Q1", fiscal_year_end="09-27")
    s_ok = mod.calc_rolling_summary(us_ok, "FY2026Q1")
    # TTM rev = 1310 + 4100 - 1243 = 4167; core_profit = 4167 - 2210 - 279 - 341 = 1337
    assert s_ok["ttm"]["values"]["revenue"] == pytest.approx(4167.0e8, rel=1e-6)
    assert s_ok["ttm"]["values"]["core_profit"] == pytest.approx(1337.0e8, rel=1e-6)

    # 删掉 FY2025 → TTM 营收必须 None 且 missing_terms 点名 FY2025
    us_missing = _make_bundle("us", "USD", {
        "FY2025Q1": {"total_revenue": 1243, "operating_cost": 660, "sga_expense": 70, "rd_expense": 82, "parent_net_profit": 363, "operating_cash_flow": 299, "capital_expenditure": 29},
        "FY2026Q1": {"total_revenue": 1310, "operating_cost": 690, "sga_expense": 74, "rd_expense": 88, "parent_net_profit": 390, "operating_cash_flow": 320, "capital_expenditure": 31},
    }, data_through="FY2026Q1", fiscal_year_end="09-27")
    s_miss = mod.calc_rolling_summary(us_missing, "FY2026Q1")
    assert s_miss["ttm"]["values"]["revenue"] is None
    assert "FY2025" in s_miss["ttm"]["missing_terms"]["revenue"]


def test_calc_verify_cli_prints_rolling_window_and_supports_json_mode():
    """CLI 默认打印三层滚动窗口段；--json 输出结构化 JSON 供下游直接消费（零手算）。"""
    proc_txt = subprocess.run(
        [sys.executable, str(SCRIPTS / "calc_verify.py"), str(SAMPLE_BUNDLE), "--period", "FY2026Q3"],
        capture_output=True, text=True,
    )
    assert proc_txt.returncode == 0, proc_txt.stderr
    assert "== 三层滚动窗口（1Q 主重 / 4Q TTM / 前两年年报） ==" in proc_txt.stdout
    assert "TTM(FY2026Q3)" in proc_txt.stdout

    proc_json = subprocess.run(
        [sys.executable, str(SCRIPTS / "calc_verify.py"), str(SAMPLE_BUNDLE), "--period", "FY2026Q3", "--json"],
        capture_output=True, text=True,
    )
    assert proc_json.returncode == 0, proc_json.stderr
    payload = json.loads(proc_json.stdout)
    assert payload["period"] == "FY2026Q3"
    assert payload["rolling_window"]["single_quarter"]["period"] == "FY2026Q3"
    assert payload["rolling_window"]["ttm"]["overlap_with_prev_fy_quarters"] == 1
    assert len(payload["rolling_window"]["annual_comparison"]["columns"]) == 3


def test_raw_inputs_and_bundle_produce_identical_rolling_window():
    """raw_inputs.json 与 bundle.json 经 raw_to_bundle 后产出的三层滚动窗口完全一致（零公式分叉）。"""
    mod = _load_calc_verify()
    loc = {"tier": "line", "file": "r.txt", "line": 12, "quote": "营业收入"}
    def mk(v):
        return {"v": v, "unit": "CNY_mn", "locator": loc}

    raw = {
        "meta": {"company": "对照", "code": "sh600001", "market": "cn", "currency": "CNY", "data_through": "FY2026Q3"},
        "periods": {
            "FY2024":   {"period_end": "2024-12-31", "operating_revenue": mk(10000), "operating_cost": mk(5000), "parent_net_profit": mk(2000), "operating_cash_flow": mk(2400), "capital_expenditure": mk(500), "total_assets": mk(30000), "parent_equity": mk(20000), "total_shares": {"v": 1000, "unit": "shares_mn", "locator": loc}},
            "FY2025H1": {"period_end": "2025-06-30", "operating_revenue": mk(5200),  "operating_cost": mk(2600), "parent_net_profit": mk(1050), "operating_cash_flow": mk(1200), "capital_expenditure": mk(250)},
            "FY2025Q3": {"period_end": "2025-09-30", "operating_revenue": mk(8200),  "operating_cost": mk(4100), "parent_net_profit": mk(1700), "operating_cash_flow": mk(2000), "capital_expenditure": mk(400)},
            "FY2025":   {"period_end": "2025-12-31", "operating_revenue": mk(11000), "operating_cost": mk(5500), "parent_net_profit": mk(2300), "operating_cash_flow": mk(2700), "capital_expenditure": mk(550), "total_assets": mk(32000), "parent_equity": mk(22000), "total_shares": {"v": 1000, "unit": "shares_mn", "locator": loc}},
            "FY2026H1": {"period_end": "2026-06-30", "operating_revenue": mk(5600),  "operating_cost": mk(2800), "parent_net_profit": mk(1150), "operating_cash_flow": mk(1350), "capital_expenditure": mk(280)},
            "FY2026Q3": {"period_end": "2026-09-30", "operating_revenue": mk(9000),  "operating_cost": mk(4400), "parent_net_profit": mk(1900), "operating_cash_flow": mk(2250), "capital_expenditure": mk(450), "total_assets": mk(34000), "parent_equity": mk(23500), "total_shares": {"v": 1000, "unit": "shares_mn", "locator": loc}},
        },
    }
    b_from_raw = mod.raw_to_bundle(raw)
    b_direct = _make_bundle("cn", "CNY", {
        "FY2024":   {"operating_revenue": 100, "operating_cost": 50, "parent_net_profit": 20, "operating_cash_flow": 24, "capital_expenditure": 5},
        "FY2025H1": {"operating_revenue": 52,  "operating_cost": 26, "parent_net_profit": 10.5, "operating_cash_flow": 12, "capital_expenditure": 2.5},
        "FY2025Q3": {"operating_revenue": 82,  "operating_cost": 41, "parent_net_profit": 17, "operating_cash_flow": 20, "capital_expenditure": 4.0},
        "FY2025":   {"operating_revenue": 110, "operating_cost": 55, "parent_net_profit": 23, "operating_cash_flow": 27, "capital_expenditure": 5.5},
        "FY2026H1": {"operating_revenue": 56,  "operating_cost": 28, "parent_net_profit": 11.5, "operating_cash_flow": 13.5, "capital_expenditure": 2.8},
        "FY2026Q3": {"operating_revenue": 90,  "operating_cost": 44, "parent_net_profit": 19, "operating_cash_flow": 22.5, "capital_expenditure": 4.5},
    }, data_through="FY2026Q3")
    s1 = mod.calc_rolling_summary(b_from_raw, "FY2026Q3")
    s2 = mod.calc_rolling_summary(b_direct, "FY2026Q3")
    assert s1["single_quarter"]["values"]["revenue"] == pytest.approx(s2["single_quarter"]["values"]["revenue"])
    assert s1["ttm"]["values"]["revenue"] == pytest.approx(s2["ttm"]["values"]["revenue"])
    assert s1["ttm"]["values"]["free_cash_flow"] == pytest.approx(s2["ttm"]["values"]["free_cash_flow"])
    assert [c["period"] for c in s1["annual_comparison"]["columns"]] == [c["period"] for c in s2["annual_comparison"]["columns"]]


def test_hk_pure_semiannual_fy_computes_h2_instead_of_forcing_q4():
    """纯半年报港股年报（无 Q3，仅有 H1 与 FY）：第一层自动算下半年 H2 = FY − H1。"""
    mod = _load_calc_verify()
    b = _make_bundle("hk", "CNY", {
        "FY2024H1": {"total_revenue": 30, "operating_cost": 12, "parent_net_profit": 7},
        "FY2024":   {"total_revenue": 65, "operating_cost": 26, "parent_net_profit": 15},
        "FY2025H1": {"total_revenue": 34, "operating_cost": 13.5, "parent_net_profit": 8},
        "FY2025":   {"total_revenue": 74, "operating_cost": 29.5, "parent_net_profit": 18},
    }, data_through="FY2025")
    s = mod.calc_rolling_summary(b, "FY2025")
    assert s["single_quarter"]["mode"] == "semiannual"
    assert s["single_quarter"]["label"] == "FY2025H2 下半年"
    assert s["single_quarter"]["values"]["revenue"] == pytest.approx(40.0e8, rel=1e-6)
    # 2024H2 = 65 - 30 = 35 -> YoY = (40-35)/35 = +14.2857%
    assert s["single_quarter"]["yoy"]["revenue"] == pytest.approx((40.0 - 35.0) / 35.0 * 100.0, abs=1e-3)


def test_compounding_track_split_safe_share_shrink_moat_states_and_compile_ring(tmp_path: Path):
    """Phase 3.1: 5Y per-share FCF compounding track + INTACT/WATCH/BROKEN + compile_ring STE integration."""
    mod = _load_calc_verify()
    assert hasattr(mod, "calc_compounding_track")

    # 1) Clean INTACT compounder with modest share buyback shrinkage
    b_intact = _make_bundle("cn", "CNY", {
        "FY2020": {"operating_revenue": 100, "operating_cost": 50, "parent_net_profit": 20, "operating_cash_flow": 22, "capital_expenditure": 4, "total_shares": 10.0, "total_equity": 80, "cash_and_equivalents": 30, "interest_bearing_debt": 5},
        "FY2021": {"operating_revenue": 110, "operating_cost": 55, "parent_net_profit": 22, "operating_cash_flow": 24, "capital_expenditure": 4, "total_shares": 9.8, "total_equity": 90, "cash_and_equivalents": 35, "interest_bearing_debt": 5},
        "FY2022": {"operating_revenue": 121, "operating_cost": 60, "parent_net_profit": 24, "operating_cash_flow": 27, "capital_expenditure": 4.5, "total_shares": 9.6, "total_equity": 100, "cash_and_equivalents": 40, "interest_bearing_debt": 5},
        "FY2023": {"operating_revenue": 133, "operating_cost": 66, "parent_net_profit": 26.5, "operating_cash_flow": 30, "capital_expenditure": 5, "total_shares": 9.4, "total_equity": 110, "cash_and_equivalents": 46, "interest_bearing_debt": 5},
        "FY2024": {"operating_revenue": 146, "operating_cost": 72, "parent_net_profit": 29, "operating_cash_flow": 33, "capital_expenditure": 5.5, "total_shares": 9.2, "total_equity": 120, "cash_and_equivalents": 52, "interest_bearing_debt": 5},
        "FY2025": {"operating_revenue": 161, "operating_cost": 79, "parent_net_profit": 32, "operating_cash_flow": 36.5, "capital_expenditure": 6, "total_shares": 9.0, "total_equity": 132, "cash_and_equivalents": 58, "interest_bearing_debt": 5},
        "FY2025Q3": {"operating_revenue": 118, "operating_cost": 58, "parent_net_profit": 23.5, "operating_cash_flow": 27, "capital_expenditure": 4.5},
        "FY2026Q3": {"operating_revenue": 130, "operating_cost": 63, "parent_net_profit": 26, "operating_cash_flow": 30, "capital_expenditure": 4.8, "total_shares": 8.9, "total_equity": 142, "cash_and_equivalents": 65, "interest_bearing_debt": 5},
    }, data_through="FY2026Q3")
    ct = mod.calc_compounding_track(b_intact, period="FY2026Q3")
    assert ct["rev_cagr"] > 0.08
    assert ct["fcf_cagr"] > 0.08
    assert ct["share_shrink_cagr"] > 0.015
    assert ct["fcf_per_share_cagr"] > ct["fcf_cagr"]
    assert ct["on_5y_higher_track"] is True
    assert ct["on_7pct_cagr_track"] is True
    assert ct["moat_status"] == "INTACT"
    assert ct["tracker_assumption_hint"] == "healthy"

    # 2) Unadjusted 2-for-1 share split must zero out share_shrink_cagr (reject jumps outside [0.70, 1.40])
    b_split = _make_bundle("us", "USD", {
        "FY2021": {"total_revenue": 100, "operating_cost": 50, "parent_net_profit": 20, "operating_cash_flow": 24, "capital_expenditure": 4, "total_shares": 10.0},
        "FY2022": {"total_revenue": 108, "operating_cost": 54, "parent_net_profit": 22, "operating_cash_flow": 26, "capital_expenditure": 4, "total_shares": 20.0},
        "FY2023": {"total_revenue": 116, "operating_cost": 58, "parent_net_profit": 24, "operating_cash_flow": 28, "capital_expenditure": 4, "total_shares": 20.0},
    }, data_through="FY2023")
    ct_sp = mod.calc_compounding_track(b_split, period="FY2023")
    assert ct_sp["share_shrink_cagr"] == 0.0

    # 3) BROKEN moat (revenue drop >15% below 5Y peak AND FCF power drop >22% below 5Y peak)
    b_brk = _make_bundle("cn", "CNY", {
        "FY2021": {"operating_revenue": 100, "operating_cost": 50, "parent_net_profit": 20, "operating_cash_flow": 25, "capital_expenditure": 5},
        "FY2022": {"operating_revenue": 120, "operating_cost": 60, "parent_net_profit": 25, "operating_cash_flow": 30, "capital_expenditure": 5},
        "FY2023": {"operating_revenue": 110, "operating_cost": 60, "parent_net_profit": 18, "operating_cash_flow": 22, "capital_expenditure": 5},
        "FY2024": {"operating_revenue": 95, "operating_cost": 58, "parent_net_profit": 10, "operating_cash_flow": 14, "capital_expenditure": 5},
        "FY2025": {"operating_revenue": 88, "operating_cost": 55, "parent_net_profit": 8, "operating_cash_flow": 11, "capital_expenditure": 5},
    }, data_through="FY2025")
    ct_brk = mod.calc_compounding_track(b_brk, period="FY2025")
    assert ct_brk["moat_status"] == "BROKEN"
    assert ct_brk["tracker_assumption_hint"] == "triggered"

    # 4) CLI JSON & text ordering (compounding track printed BEFORE identities)
    bp = tmp_path / "intact.json"
    bp.write_text(json.dumps(b_intact, ensure_ascii=False), encoding="utf-8")
    p_json = subprocess.run([sys.executable, str(SCRIPTS / "calc_verify.py"), str(bp), "--period", "FY2026Q3", "--json"], capture_output=True, text=True)
    assert p_json.returncode == 0, p_json.stderr
    pay = json.loads(p_json.stdout)
    assert "compounding_track" in pay and pay["compounding_track"]["moat_status"] == "INTACT"

    p_txt = subprocess.run([sys.executable, str(SCRIPTS / "calc_verify.py"), str(bp), "--period", "FY2026Q3"], capture_output=True, text=True)
    assert p_txt.returncode == 0, p_txt.stderr
    pos_ct = p_txt.stdout.find("== 复利轨与护城河状态（前环假设量化对账） ==")
    pos_id = p_txt.stdout.find("== 会计恒等式硬闸")
    assert pos_ct >= 0
    if pos_id >= 0:
        assert pos_ct < pos_id

    # 5) compile_ring includes compounding_track in summary & brief_teardown.md
    shared_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(shared_dir) not in sys.path:
        sys.path.insert(0, str(shared_dir))
    import dossier_core
    out_dir = tmp_path / "td_compiled"
    out_dir.mkdir()
    d_path = out_dir / "dossier.json"
    d_path.write_text(json.dumps(dossier_core.build_shared_dossier(bp, period="FY2026Q3"), ensure_ascii=False), encoding="utf-8")
    c_proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "compile_ring.py"), "--bundle", str(bp), "--dossier", str(d_path), "--out-dir", str(out_dir), "--period", "FY2026Q3", "--json"],
        capture_output=True, text=True,
    )
    assert c_proc.returncode == 0, c_proc.stderr
    td_sum = json.loads((out_dir / "precalc" / "teardown_summary.json").read_text(encoding="utf-8"))
    assert td_sum["compounding_track"]["moat_status"] == "INTACT"
    brief_txt = (out_dir / "brief_teardown.md").read_text(encoding="utf-8")
    assert "复利轨与护城河状态" in brief_txt


def test_calc_verify_seg_json_and_sq_scope_and_split_warning(tmp_path: Path):
    """calc_verify --seg --json 输出 segment_check，--seg-scope sq 用单季营收校核，拆股时打印警告。"""
    b = _make_bundle("us", "USD", {
        "FY2021": {"total_revenue": 100, "operating_cost": 50, "parent_net_profit": 20, "operating_cash_flow": 24, "capital_expenditure": 4, "total_shares": 10.0},
        "FY2022": {"total_revenue": 108, "operating_cost": 54, "parent_net_profit": 22, "operating_cash_flow": 26, "capital_expenditure": 4, "total_shares": 20.0},
        "FY2023": {"total_revenue": 120, "operating_cost": 60, "parent_net_profit": 25, "operating_cash_flow": 30, "capital_expenditure": 5, "total_shares": 20.0},
        "FY2022Q3": {"total_revenue": 80, "operating_cost": 40, "parent_net_profit": 16, "operating_cash_flow": 18, "capital_expenditure": 3},
        "FY2023Q3": {"total_revenue": 90, "operating_cost": 45, "parent_net_profit": 19, "operating_cash_flow": 21, "capital_expenditure": 3.5},
    }, data_through="FY2023")
    # _make_bundle writes values in 亿 -> FY2023 Q4 = 120-90=30, FY2022 Q4 = 108-80=28
    bp = tmp_path / "seg_sq.json"
    bp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    # --seg --seg-scope sq --json
    p_json = subprocess.run(
        [
            sys.executable, str(SCRIPTS / "calc_verify.py"), str(bp), "--period", "FY2023",
            "--seg", "Products:20,21;Services:8,9", "--seg-scope", "sq", "--json", "--no-strict",
        ],
        capture_output=True, text=True,
    )
    assert p_json.returncode == 0, p_json.stderr
    pay = json.loads(p_json.stdout)
    assert "segment_check" in pay
    sc = pay["segment_check"]
    assert sc["scope"] == "sq"
    assert sc["rev_base_yi"] == pytest.approx(30.0, abs=1e-2)
    assert sc["rev_prev_yi"] == pytest.approx(28.0, abs=1e-2)
    assert sc["result"] is not None
    assert pay["compounding_track"]["share_split_suspected"] is True

    # text mode prints share split warning
    p_txt = subprocess.run(
        [sys.executable, str(SCRIPTS / "calc_verify.py"), str(bp), "--period", "FY2023", "--no-strict"],
        capture_output=True, text=True,
    )
    assert p_txt.returncode == 0, p_txt.stderr
    assert "疑似未复权拆股/合股" in p_txt.stdout


