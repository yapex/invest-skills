"""risk-scan Phase 2 扩展计算器与 run_bundle 跨市场修补全离线回归测试。

覆盖：
- calculators/calc_solvency.py：短期/长期/现金流覆盖全指标与各档边界、零利息/零有息负债标「不适用」、
  缺值（None/NaN）严禁按 0、跨期 summarize_solvency_red_flags 排险红灯与严格连续校验；
- calculators/calc_fin_sub_ocf.py：茅台 2026Q3 840.59 → 611.41 精准验算、None/NaN 拒算、
  load_fin_sub_file 单位换算（yi / CNY_mn / CNY）与期间键兼容；
- calculators/run_bundle.py：港股/美股跨市场修补、solvency 7 段输出、--check-only、
  --fin-sub-file 同步重算获现率与偿债现金流覆盖、INVEST_SHARED_HOME 无效路径 exit 2。
"""
import copy
import importlib.util
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
CALC_DIR = SKILL_DIR / "calculators"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"


def _load_calc(alias, filename):
    spec = importlib.util.spec_from_file_location(alias, CALC_DIR / filename)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


calc_solvency = _load_calc("rs_ext_calc_solvency", "calc_solvency.py")
calc_fin_sub_ocf = _load_calc("rs_ext_calc_fin_sub_ocf", "calc_fin_sub_ocf.py")
calc_layer1_signals = _load_calc("rs_ext_calc_layer1_signals", "calc_layer1_signals.py")


def _run_cli(script, *args, env=None):
    return subprocess.run(
        [sys.executable, str(script), *[str(a) for a in args]],
        capture_output=True,
        text=True,
        env=env,
    )


def _clone_bundle(
    tmp_path,
    name="bundle.json",
    market="cn",
    currency="CNY",
    drop_fields=(),
    add_fields=None,
    fiscal_year_end="12-31",
    code=None,
):
    doc = copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))
    doc["meta"]["market"] = market
    doc["meta"]["currency"] = currency
    if code is not None:
        doc["meta"]["code"] = code
    if fiscal_year_end is not None:
        doc["meta"]["fiscal_year_end"] = fiscal_year_end
    else:
        doc["meta"].pop("fiscal_year_end", None)
    if add_fields:
        for k, v in add_fields.items():
            doc["fields"][k] = copy.deepcopy(v)
    for f in drop_fields:
        doc["fields"].pop(f, None)
    for f in doc["fields"].values():
        u = f.get("unit", "")
        if u.startswith("CNY"):
            f["unit"] = currency + u[3:]
    for entry in (doc.get("market_series") or {}).values():
        if entry.get("currency") == "CNY":
            entry["currency"] = currency
        u = entry.get("unit", "")
        if u.startswith("CNY"):
            entry["unit"] = currency + u[3:]
    out = tmp_path / name
    out.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return out, doc


# ─────────────────────────── 1. calc_solvency.py ───────────────────────────


def test_solvency_all_pass_metrics():
    res = calc_solvency.solvency_metrics(
        cash=120.0,
        accounts_receivable=50.0,
        current_assets=250.0,
        current_liabilities=100.0,
        total_assets=1000.0,
        total_liabilities=400.0,
        total_equity=600.0,
        interest_bearing_debt=200.0,
        operating_profit=100.0,
        interest_expense=10.0,
        operating_cash_flow=120.0,
        capital_expenditure=30.0,
        depreciation_amortization=25.0,
    )
    assert res["cash_ratio"] == {"value": 1.2, "verdict": "通过"}
    assert res["quick_ratio"] == {"value": 1.7, "verdict": "通过"}
    assert res["current_ratio"] == {"value": 2.5, "verdict": "通过"}
    assert res["debt_to_asset"] == {"value": 0.4, "verdict": "通过"}
    assert res["net_debt_ratio"] == {"value": round((200.0 - 120.0) / 600.0, 4), "verdict": "通过"}
    assert res["interest_coverage"] == {"value": 10.0, "verdict": "通过", "red_flag": False}
    assert res["ocf_to_ibd"] == {"value": 0.6, "verdict": "通过", "negative_ocf_coverage": False}
    assert res["ocf_to_debt"] == {"value": 0.3, "verdict": "通过"}
    assert res["fcf"] == {"value": 90.0, "verdict": "通过"}
    assert res["debt_to_ebitda"]["value"] == pytest.approx(400.0 / 125.0)
    assert res["red_flags"] == []

    # 现金流出惯例将 capital_expenditure 记为负值时，仍必须按 ocf - abs(capex) 计算 FCF
    res_neg_capex = calc_solvency.solvency_metrics(
        operating_cash_flow=120.0,
        capital_expenditure=-30.0,
    )
    assert res_neg_capex["fcf"] == {"value": 90.0, "verdict": "通过"}


@pytest.mark.parametrize(
    "cash,ar,ca,cl,exp_cr,exp_qr,exp_cur",
    [
        (100.01, 50.0, 200.01, 100.0, "通过", "通过", "通过"),
        (100.0, 50.0, 200.0, 100.0, "关注", "关注", "关注"),     # 恰等于 1.0 / 1.5 / 2.0 落关注
        (50.0, 50.0, 100.0, 100.0, "关注", "关注", "关注"),      # 恰等于 0.5 / 1.0 / 1.0 落关注
        (49.9, 50.0, 99.9, 100.0, "不合格", "不合格", "不合格"),
    ],
)
def test_solvency_short_term_boundaries(cash, ar, ca, cl, exp_cr, exp_qr, exp_cur):
    res = calc_solvency.solvency_metrics(
        cash=cash, accounts_receivable=ar, current_assets=ca, current_liabilities=cl
    )
    assert res["cash_ratio"]["verdict"] == exp_cr
    assert res["quick_ratio"]["verdict"] == exp_qr
    assert res["current_ratio"]["verdict"] == exp_cur


@pytest.mark.parametrize(
    "tl,ta,ibd,cash,te,op,ie,exp_dta,exp_ndr,exp_ic,exp_rf",
    [
        (49.9, 100.0, 99.9, 50.0, 100.0, 50.0, 10.0, "通过", "通过", "通过", False),
        (50.0, 100.0, 100.0, 50.0, 100.0, 49.9, 10.0, "关注", "关注", "关注", False),
        (70.0, 100.0, 150.0, 50.0, 100.0, 15.0, 10.0, "关注", "关注", "关注", False),
        (70.1, 100.0, 150.1, 50.0, 100.0, 14.9, 10.0, "不合格", "不合格", "不合格", False),
        (75.0, 100.0, 160.0, 50.0, 100.0, 9.9, 10.0, "不合格", "不合格", "不合格", True),
    ],
)
def test_solvency_long_term_boundaries(tl, ta, ibd, cash, te, op, ie, exp_dta, exp_ndr, exp_ic, exp_rf):
    res = calc_solvency.solvency_metrics(
        total_liabilities=tl,
        total_assets=ta,
        interest_bearing_debt=ibd,
        cash=cash,
        total_equity=te,
        operating_profit=op,
        interest_expense=ie,
    )
    assert res["debt_to_asset"]["verdict"] == exp_dta
    assert res["net_debt_ratio"]["verdict"] == exp_ndr
    assert res["interest_coverage"]["verdict"] == exp_ic
    assert res["interest_coverage"]["red_flag"] is exp_rf
    assert ("利息保障倍数<1" in res["red_flags"]) is exp_rf


@pytest.mark.parametrize(
    "ocf,ibd,tl,capex,exp_oi,exp_neg,exp_od,exp_fcf",
    [
        (20.0, 100.0, 99.0, 19.9, "通过", False, "通过", "通过"),
        (10.0, 100.0, 100.0, 10.0, "关注", False, "关注", "关注"),
        (9.9, 100.0, 100.0, 15.0, "不合格", False, "不合格", "关注"),
        (-5.0, 100.0, 100.0, 2.0, "不合格", True, "不合格", "关注"),
    ],
)
def test_solvency_cashflow_coverage_boundaries(ocf, ibd, tl, capex, exp_oi, exp_neg, exp_od, exp_fcf):
    res = calc_solvency.solvency_metrics(
        operating_cash_flow=ocf,
        interest_bearing_debt=ibd,
        total_liabilities=tl,
        capital_expenditure=capex,
    )
    assert res["ocf_to_ibd"]["verdict"] == exp_oi
    assert res["ocf_to_ibd"]["negative_ocf_coverage"] is exp_neg
    assert res["ocf_to_debt"]["verdict"] == exp_od
    assert res["fcf"]["verdict"] == exp_fcf


def test_solvency_zero_interest_and_zero_ibd_marked_not_applicable():
    res = calc_solvency.solvency_metrics(
        operating_profit=50.0,
        interest_expense=0.0,
        operating_cash_flow=40.0,
        interest_bearing_debt=0.0,
    )
    assert res["interest_coverage"] == {
        "value": None,
        "verdict": "不适用",
        "note": "无正向利息费用",
        "red_flag": False,
    }
    assert res["ocf_to_ibd"] == {
        "value": None,
        "verdict": "不适用",
        "note": "无有息负债",
        "negative_ocf_coverage": False,
    }
    assert res["red_flags"] == []

    # 负利息费用同样标不适用，不得误算负倍数
    res_neg = calc_solvency.solvency_metrics(operating_profit=50.0, interest_expense=-3.0)
    assert res_neg["interest_coverage"]["verdict"] == "不适用"
    assert res_neg["interest_coverage"]["red_flag"] is False


def test_solvency_missing_and_nonpositive_denominators_never_fill_zero():
    res = calc_solvency.solvency_metrics(
        cash=None,
        accounts_receivable=float("nan"),
        current_assets=100.0,
        current_liabilities=0.0,
        total_assets=100.0,
        total_liabilities=50.0,
        total_equity=-10.0,
        interest_bearing_debt=30.0,
        operating_profit=None,
        interest_expense=5.0,
        operating_cash_flow=None,
        capital_expenditure=10.0,
        depreciation_amortization=None,
    )
    assert res["cash_ratio"] == {"value": None, "verdict": "无法判断"}
    assert res["quick_ratio"] == {"value": None, "verdict": "无法判断"}
    assert res["current_ratio"] == {"value": None, "verdict": "无法判断"}
    assert res["net_debt_ratio"] == {"value": None, "verdict": "无法判断"}
    assert res["interest_coverage"] == {"value": None, "verdict": "无法判断", "red_flag": False}
    assert res["ocf_to_ibd"] == {"value": None, "verdict": "无法判断", "negative_ocf_coverage": False}
    assert res["ocf_to_debt"] == {"value": None, "verdict": "无法判断"}
    assert res["fcf"] == {"value": None, "verdict": "无法判断"}
    assert res["debt_to_ebitda"]["value"] is None


def test_summarize_solvency_red_flags_triggers_and_strict_consecutiveness():
    def _row(period, cr=1.2, op=100.0, ie=10.0, ocf=30.0, ibd=100.0):
        m = calc_solvency.solvency_metrics(
            cash=cr * 100.0,
            current_liabilities=100.0,
            operating_profit=op,
            interest_expense=ie,
            operating_cash_flow=ocf,
            interest_bearing_debt=ibd,
        )
        return {"period": period, **m}

    # 1) 最新期利息保障 < 1 + 连续 2 期 ocf_to_ibd < 0 + 连续 3 年 cash_ratio < 0.5
    rows_bad = [
        _row("FY2022", cr=0.4, op=50.0, ie=10.0, ocf=20.0),
        _row("FY2023", cr=0.3, op=50.0, ie=10.0, ocf=-5.0),
        _row("FY2024", cr=0.2, op=8.0, ie=10.0, ocf=-8.0),
    ]
    flags = calc_solvency.summarize_solvency_red_flags(rows_bad)
    assert any("利息保障倍数<1" in f for f in flags)
    assert any("现金流覆盖持续为负" in f for f in flags)
    assert any("现金比率<0.5" in f and "连续3年" in f for f in flags)

    # 2) 非严格连续（中间断开或只有 2 年 FY + 1 期 Q3）不误触发 3 年否决，间隔期不触发连续 2 期负覆盖
    rows_non_consec = [
        _row("FY2021", cr=0.4, ocf=-5.0),
        _row("FY2022", cr=0.4, ocf=20.0),
        _row("FY2024", cr=0.4, ocf=-5.0),  # 跳过了 FY2023，非相邻年度
        _row("FY2024Q3", cr=0.3, ocf=20.0),
    ]
    assert calc_solvency.summarize_solvency_red_flags(rows_non_consec) == []


# ─────────────────────────── 2. calc_fin_sub_ocf.py ───────────────────────────


def test_fin_sub_ocf_moutai_2026q3_benchmark():
    res = calc_fin_sub_ocf.adjust_ocf(
        ocf=840.59,
        customer_deposits_net=-7.75,
        customer_loans_net=-11.78,
        central_bank_deposits_net=-227.15,
        interbank_lending_net=2.00,
    )
    assert res["ocf_reported"] == pytest.approx(840.59)
    assert res["ocf_adjusted"] == pytest.approx(611.41)
    assert res["delta"] == pytest.approx(611.41 - 840.59)
    assert res["components"] == {
        "customer_deposits_net": -7.75,
        "customer_loans_net": -11.78,
        "central_bank_deposits_net": -227.15,
        "interbank_lending_net": 2.00,
    }


@pytest.mark.parametrize(
    "kwargs",
    [
        {"ocf": None},
        {"ocf": float("nan")},
        {"ocf": 100.0, "customer_deposits_net": None},
        {"ocf": 100.0, "customer_loans_net": float("nan")},
        {"ocf": 100.0, "central_bank_deposits_net": None},
        {"ocf": 100.0, "interbank_lending_net": None},
    ],
)
def test_fin_sub_ocf_rejects_missing_or_nan(kwargs):
    with pytest.raises(ValueError):
        calc_fin_sub_ocf.adjust_ocf(**kwargs)


def test_load_fin_sub_file_units_and_period_keys(tmp_path):
    payload = {
        # 默认 unit=yi，旧期间键 2026Q3 → FY2026Q3
        "2026Q3": {
            "customer_deposits_net": -7.75,
            "customer_loans_net": -11.78,
            "central_bank_deposits_net": -227.15,
            "interbank_lending_net": 2.00,
        },
        # 百万单位 CNY_mn → 自动 ÷100 换算为亿
        "FY2025": {
            "unit": "CNY_mn",
            "customer_deposits_net": -775.0,
            "customer_loans_net": -1178.0,
            "central_bank_deposits_net": -22715.0,
            "interbank_lending_net": 200.0,
        },
        # 基本单位 CNY → 自动 ÷1e8 换算为亿
        "2024FY": {
            "unit": "CNY",
            "customer_deposits_net": 1e8,
            "customer_loans_net": 0.0,
            "central_bank_deposits_net": -2e8,
            "interbank_lending_net": 0.0,
        },
    }
    p = tmp_path / "fin_sub.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    loaded = calc_fin_sub_ocf.load_fin_sub_file(p)
    assert set(loaded.keys()) == {"FY2026Q3", "FY2025", "FY2024"}
    assert loaded["FY2026Q3"]["central_bank_deposits_net"] == pytest.approx(-227.15)
    assert loaded["FY2025"]["central_bank_deposits_net"] == pytest.approx(-227.15)
    assert loaded["FY2025"]["customer_deposits_net"] == pytest.approx(-7.75)
    assert loaded["FY2024"]["customer_deposits_net"] == pytest.approx(1.0)
    assert loaded["FY2024"]["central_bank_deposits_net"] == pytest.approx(-2.0)

    # 显式 null 必须报错，拒绝静默按 0
    bad = tmp_path / "bad_fin_sub.json"
    bad.write_text(
        json.dumps({"FY2026Q3": {"customer_deposits_net": None, "customer_loans_net": 0.0,
                                 "central_bank_deposits_net": 0.0, "interbank_lending_net": 0.0}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        calc_fin_sub_ocf.load_fin_sub_file(bad)


# ─────────────────────────── 3. run_bundle.py 跨市场修补与升级 ───────────────────────────


def test_run_bundle_hk_without_tax_cash_from_sales_and_rd(tmp_path):
    """港股包：无 tax_surcharge / cash_from_sales / rd_expense：
    - tax_surcharge 不进 zero_defaults；
    - cash_from_sales 不进 gaps；
    - 缺 rd_expense 核心利润照算并带港股未单列 note，不降级 verdict；
    - amount_unit == '亿 HKD'（报表为 CNY 时为 '亿'）。
    """
    hk_path, doc = _clone_bundle(
        tmp_path,
        "hk_no_rd.json",
        market="hk",
        currency="HKD",
        drop_fields=("tax_surcharge", "deduct_profit", "cash_from_sales", "contract_assets", "operating_revenue", "rd_expense"),
        code="hk00700",
    )
    proc = _run_cli(CALC_DIR / "run_bundle.py", hk_path, "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    r = json.loads(proc.stdout)
    assert r["amount_unit"] == "亿 HKD"
    assert r["revenue_field"] == "total_revenue"
    assert not any("cash_from_sales" in g for g in r["gaps"])

    row = next(x for x in r["layer2"] if x["period"] == "FY2026Q3")
    core = row["core_profit_cash_ratio"]
    assert core is not None
    assert "tax_surcharge" not in core["zero_defaults"]
    assert "rd_expense" not in core["zero_defaults"]
    assert "rd_expense" not in row["missing"]
    assert core["verdict"] != "不判"
    assert any("港股研发未单列" in n for n in row["notes"])
    assert any("tax_surcharge" in n for n in row["notes"])

    f = doc["fields"]
    yi = lambda k: f[k]["values"]["FY2026Q3"]["value"] / 100.0  # HKD_mn → 亿 HKD
    expected_core = (
        yi("total_revenue") - yi("operating_cost") - yi("sell_expense")
        - yi("admin_expense") - max(yi("interest_expense"), 0.0)
    )
    assert core["core_profit"] == pytest.approx(expected_core, abs=0.01)

    # 港股报表以 CNY 计价时，amount_unit 应为 '亿'
    hk_cny_path, _ = _clone_bundle(
        tmp_path,
        "hk_cny.json",
        market="hk",
        currency="CNY",
        drop_fields=("tax_surcharge", "deduct_profit", "cash_from_sales", "contract_assets", "operating_revenue"),
        code="hk00700",
    )
    proc_cny = _run_cli(CALC_DIR / "run_bundle.py", hk_cny_path, "--json")
    assert proc_cny.returncode == 0, proc_cny.stdout + proc_cny.stderr
    r_cny = json.loads(proc_cny.stdout)
    assert r_cny["amount_unit"] == "亿"
    # 有 rd_expense 时照常扣减，且不出现「港股研发未单列」note
    row_cny = next(x for x in r_cny["layer2"] if x["period"] == "FY2026Q3")
    assert not any("港股研发未单列" in n for n in row_cny["notes"])
    rd_yi = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))["fields"]["rd_expense"]["values"]["FY2026Q3"]["value"] / 100.0
    assert row_cny["core_profit_cash_ratio"]["core_profit"] == pytest.approx(expected_core - rd_yi, abs=0.01)


def test_run_bundle_us_sga_and_no_false_gaps(tmp_path):
    """美股包（sga_expense，无 tax_surcharge/interest_expense/cash_from_sales）：
    amount_unit == '亿 USD'，不报 cash_from_sales 伪缺口，不因结构性无税/无利息降级 verdict。
    """
    sample_doc = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    us_path, _ = _clone_bundle(
        tmp_path,
        "us_clean.json",
        market="us",
        currency="USD",
        add_fields={"sga_expense": sample_doc["fields"]["sell_expense"]},
        drop_fields=(
            "sell_expense",
            "admin_expense",
            "finance_expense",
            "tax_surcharge",
            "deduct_profit",
            "cash_from_sales",
            "contract_assets",
            "interest_expense",
            "operating_revenue",
        ),
        fiscal_year_end="12-31",
        code="usAAPL",
    )
    proc = _run_cli(CALC_DIR / "run_bundle.py", us_path, "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    r = json.loads(proc.stdout)
    assert r["amount_unit"] == "亿 USD"
    assert r["revenue_field"] == "total_revenue"
    assert not any("cash_from_sales" in g for g in r["gaps"])
    row = next(x for x in r["layer2"] if x["period"] == "FY2026Q3")
    core = row["core_profit_cash_ratio"]
    assert core is not None
    assert "tax_surcharge" not in core["zero_defaults"]
    assert "interest_expense" not in core["zero_defaults"]
    assert core["verdict"] != "不判"
    assert any("tax_surcharge/interest_expense" in n for n in row["notes"])
    # solvency 正常输出 11 期，且美股无 interest_expense 不报 solvency 缺口
    assert len(r["solvency"]["periods"]) == 11
    assert not any("solvency" in g for g in r["gaps"])


def test_run_bundle_check_only_pass_and_market_specific_diff_hint(tmp_path):
    # 1) 合规包 --check-only：exit 0，不跑下游计算
    ok = _run_cli(CALC_DIR / "run_bundle.py", SAMPLE_BUNDLE, "--check-only")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "[1/8]" not in ok.stdout and "[8/8]" not in ok.stdout

    # 2) 缺 blocking 字段的港股包：exit 2，提示 markets/hk/requirements.md
    hk_bad, _ = _clone_bundle(
        tmp_path,
        "hk_bad.json",
        market="hk",
        currency="HKD",
        drop_fields=("operating_cash_flow", "tax_surcharge", "deduct_profit", "cash_from_sales", "contract_assets"),
        code="hk00700",
    )
    fail_hk = _run_cli(CALC_DIR / "run_bundle.py", hk_bad, "--check-only")
    assert fail_hk.returncode == 2
    assert "[预检]" in fail_hk.stderr
    assert "operating_cash_flow" in fail_hk.stderr
    assert "requirements_diff.py" in fail_hk.stderr
    assert "--dst skills/risk-scan/markets/hk/requirements.md" in fail_hk.stderr

    # 3) 缺 blocking 字段的美股包：提示 markets/us/requirements.md
    sample_doc = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    us_bad, _ = _clone_bundle(
        tmp_path,
        "us_bad.json",
        market="us",
        currency="USD",
        add_fields={"sga_expense": sample_doc["fields"]["sell_expense"]},
        drop_fields=("total_assets", "sell_expense", "admin_expense", "finance_expense", "tax_surcharge"),
        fiscal_year_end="12-31",
        code="usAAPL",
    )
    fail_us = _run_cli(CALC_DIR / "run_bundle.py", us_bad, "--check-only")
    assert fail_us.returncode == 2
    assert "--dst skills/risk-scan/markets/us/requirements.md" in fail_us.stderr

    # 4) 缺 meta.market 的包：提示 <cn|hk|us> 占位
    no_mkt_doc = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    del no_mkt_doc["meta"]["market"]
    no_mkt = tmp_path / "no_mkt.json"
    no_mkt.write_text(json.dumps(no_mkt_doc, ensure_ascii=False), encoding="utf-8")
    fail_nm = _run_cli(CALC_DIR / "run_bundle.py", no_mkt, "--check-only")
    assert fail_nm.returncode == 2
    assert "--dst skills/risk-scan/markets/<cn|hk|us>/requirements.md" in fail_nm.stderr


def test_run_bundle_fin_sub_file_adjusts_layer2_and_solvency(tmp_path):
    """传入 --fin-sub-file 后，命中的期间同步还原 fin_sub_ocf、layer2 获现率（保留表观对照）与 solvency 现金流覆盖。"""
    # 先跑无还原的基线
    base_r = json.loads(_run_cli(CALC_DIR / "run_bundle.py", SAMPLE_BUNDLE, "--json").stdout)
    base_l2 = next(x for x in base_r["layer2"] if x["period"] == "FY2026Q3")
    base_sol = next(x for x in base_r["solvency"]["periods"] if x["period"] == "FY2026Q3")
    assert base_r["fin_sub_ocf"] is None
    assert base_sol["ocf_source"] == "reported"

    # 构造 FY2026Q3 财务子公司四科目明细（单位亿）：表观 OCF=207.0 亿，净扣减 -100.0 亿 → 还原 107.0 亿
    fin_sub_path = tmp_path / "fin_sub.json"
    fin_sub_path.write_text(
        json.dumps(
            {
                "2026Q3": {
                    "customer_deposits_net": 40.0,       # 流入侧减 40
                    "customer_loans_net": -10.0,         # 流出侧加 -10
                    "central_bank_deposits_net": -55.0,  # 流出侧加 -55
                    "interbank_lending_net": 5.0,        # 流出侧加 +5  → 总差额 -100.0
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    proc = _run_cli(CALC_DIR / "run_bundle.py", SAMPLE_BUNDLE, "--fin-sub-file", fin_sub_path, "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    r = json.loads(proc.stdout)

    assert "FY2026Q3" in r["fin_sub_ocf"]
    adj_entry = r["fin_sub_ocf"]["FY2026Q3"]
    assert adj_entry["ocf_reported"] == pytest.approx(207.0)
    assert adj_entry["ocf_adjusted"] == pytest.approx(107.0)
    assert adj_entry["delta"] == pytest.approx(-100.0)

    # Layer 2 获现率已用还原 OCF 重算，并保留表观对照
    adj_l2 = next(x for x in r["layer2"] if x["period"] == "FY2026Q3")
    core = adj_l2["core_profit_cash_ratio"]
    assert core["ocf_source"] == "fin_sub_adjusted"
    assert core["reported_core_profit_cash_ratio"]["ratio"] == pytest.approx(
        base_l2["core_profit_cash_ratio"]["ratio"]
    )
    assert core["ratio"] < core["reported_core_profit_cash_ratio"]["ratio"]
    assert core["ratio"] == pytest.approx(
        base_l2["core_profit_cash_ratio"]["ratio"] * (107.0 / 207.0), rel=1e-3
    )

    # Solvency 现金流覆盖同步使用还原 OCF
    adj_sol = next(x for x in r["solvency"]["periods"] if x["period"] == "FY2026Q3")
    assert adj_sol["ocf_source"] == "fin_sub_adjusted"
    assert adj_sol["ocf_reported"] == pytest.approx(207.0)
    assert adj_sol["ocf_adjusted"] == pytest.approx(107.0)
    assert adj_sol["fcf"]["value"] == pytest.approx(base_sol["fcf"]["value"] - 100.0, abs=0.01)
    assert adj_sol["ocf_to_ibd"]["value"] < base_sol["ocf_to_ibd"]["value"]
    assert adj_sol["ocf_to_debt"]["value"] < base_sol["ocf_to_debt"]["value"]


def test_run_bundle_invalid_invest_shared_home_exits_2(tmp_path):
    bad_dir = tmp_path / "does_not_exist_shared"
    env = dict(os.environ)
    env["INVEST_SHARED_HOME"] = str(bad_dir)

    for extra in ((), ("--check-only",), ("--skip-validate",)):
        proc = _run_cli(CALC_DIR / "run_bundle.py", SAMPLE_BUNDLE, *extra, env=env)
        assert proc.returncode == 2, (extra, proc.stdout, proc.stderr)
        assert "INVEST_SHARED_HOME" in proc.stderr


# ─────────────────────────── 4. Phase 5 三市场实跑口径缺陷回归 ───────────────────────────


def test_run_bundle_hk_funding_uses_deferred_revenue_and_exempts_structural_absent(tmp_path):
    """缺陷 1 & 2 回归（腾讯 hk00700 实跑暴露）：
    港股用 deferred_revenue 替代 contract_liab，且无 notes_payable/notes_receivable/contract_assets：
    - 资金优势必须纳入 deferred_revenue（防符号翻转）；
    - 结构性不存在三科目不进 zero_defaults / gaps，不降级 verdict；
    - 真缺 prepayment 时仍诚实入 zero_defaults 并降级不判（不放宽真缺口）。
    """
    sample_doc = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    dr_field = copy.deepcopy(sample_doc["fields"]["contract_liab"])
    dr_field["basis"] = "current"
    hk_path, doc = _clone_bundle(
        tmp_path,
        "hk_deferred.json",
        market="hk",
        currency="CNY",
        add_fields={"deferred_revenue": dr_field},
        drop_fields=(
            "tax_surcharge",
            "deduct_profit",
            "cash_from_sales",
            "contract_assets",
            "operating_revenue",
            "rd_expense",
            "contract_liab",
            "adv_receipts",
            "notes_payable",
            "notes_receivable",
        ),
        code="hk00700",
    )
    proc = _run_cli(CALC_DIR / "run_bundle.py", hk_path, "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    r = json.loads(proc.stdout)
    assert r["gaps"] == []
    assert r["zero_defaults"] == {}
    row = next(x for x in r["layer2"] if x["period"] == "FY2026Q3")
    fund = row["operating_funding_advantage"]
    assert fund["advances_from"] == "deferred_revenue"
    assert fund["zero_defaults"] == []
    assert fund["verdict"] == fund["label"]
    assert any("notes_payable/notes_receivable/contract_assets" in n for n in row["notes"])

    f = doc["fields"]
    yi = lambda k: f[k]["values"]["FY2026Q3"]["value"] / 100.0
    expected_adv = yi("accounts_payable") + yi("deferred_revenue") - yi("accounts_receivable") - yi("prepayment")
    assert fund["advantage"] == pytest.approx(expected_adv, abs=0.01)

    # 真缺 prepayment 时必须诚实入 zero_defaults 并降级为不判
    hk_miss_prepay, _ = _clone_bundle(
        tmp_path,
        "hk_miss_prepay.json",
        market="hk",
        currency="CNY",
        add_fields={"deferred_revenue": dr_field},
        drop_fields=(
            "tax_surcharge",
            "deduct_profit",
            "cash_from_sales",
            "contract_assets",
            "operating_revenue",
            "rd_expense",
            "contract_liab",
            "adv_receipts",
            "notes_payable",
            "notes_receivable",
            "prepayment",
        ),
        code="hk00700",
    )
    r2 = json.loads(_run_cli(CALC_DIR / "run_bundle.py", hk_miss_prepay, "--skip-validate", "--json").stdout)
    row2 = next(x for x in r2["layer2"] if x["period"] == "FY2026Q3")
    assert row2["operating_funding_advantage"]["zero_defaults"] == ["prepayment"]
    assert row2["operating_funding_advantage"]["verdict"] == "不判"


def test_run_bundle_us_without_other_income_and_with_deferred_revenue(tmp_path):
    """缺陷 1、2 & 3 回归（苹果 usAAPL 实跑暴露）：
    美股无 CAS other_income、用 deferred_revenue、无 notes_payable/notes_receivable/contract_assets：
    - 核心利润获现率不因缺 other_income 降级为不判，记 CAS 结构性 note；
    - 若包内显式提供 other_income，仍照常计入分母；
    - 资金优势纳入 deferred_revenue 且结构性三科目不进 zero_defaults；
    - A 股缺 notes_payable / other_income 仍严格降级不判（A 股零回退）。
    """
    sample_doc = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    dr_field = copy.deepcopy(sample_doc["fields"]["contract_liab"])
    dr_field["basis"] = "current"
    us_path, doc = _clone_bundle(
        tmp_path,
        "us_real_like.json",
        market="us",
        currency="USD",
        add_fields={
            "sga_expense": sample_doc["fields"]["sell_expense"],
            "deferred_revenue": dr_field,
        },
        drop_fields=(
            "sell_expense",
            "admin_expense",
            "finance_expense",
            "tax_surcharge",
            "deduct_profit",
            "cash_from_sales",
            "contract_assets",
            "interest_expense",
            "operating_revenue",
            "other_income",
            "contract_liab",
            "adv_receipts",
            "notes_payable",
            "notes_receivable",
        ),
        fiscal_year_end="12-31",
        code="usAAPL",
    )
    proc = _run_cli(CALC_DIR / "run_bundle.py", us_path, "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    r = json.loads(proc.stdout)
    assert r["amount_unit"] == "亿 USD"
    assert r["gaps"] == []
    assert r["zero_defaults"] == {}
    row = next(x for x in r["layer2"] if x["period"] == "FY2026Q3")
    core = row["core_profit_cash_ratio"]
    assert core["zero_defaults"] == []
    assert core["verdict"] != "不判"
    assert any("其他收益" in n for n in row["notes"])
    fund = row["operating_funding_advantage"]
    assert fund["advances_from"] == "deferred_revenue"
    assert fund["zero_defaults"] == []
    assert fund["verdict"] == fund["label"]

    # 美股显式提供 other_income 时照常计入分母
    us_with_other, doc_other = _clone_bundle(
        tmp_path,
        "us_with_other.json",
        market="us",
        currency="USD",
        add_fields={
            "sga_expense": sample_doc["fields"]["sell_expense"],
            "deferred_revenue": dr_field,
        },
        drop_fields=(
            "sell_expense",
            "admin_expense",
            "finance_expense",
            "tax_surcharge",
            "deduct_profit",
            "cash_from_sales",
            "contract_assets",
            "interest_expense",
            "operating_revenue",
            "contract_liab",
            "adv_receipts",
            "notes_payable",
            "notes_receivable",
        ),
        fiscal_year_end="12-31",
        code="usAAPL",
    )
    r_other = json.loads(_run_cli(CALC_DIR / "run_bundle.py", us_with_other, "--json").stdout)
    row_other = next(x for x in r_other["layer2"] if x["period"] == "FY2026Q3")
    assert not any("其他收益" in n for n in row_other["notes"])
    other_yi = doc_other["fields"]["other_income"]["values"]["FY2026Q3"]["value"] / 100.0
    ocf_yi = doc_other["fields"]["operating_cash_flow"]["values"]["FY2026Q3"]["value"] / 100.0
    expected_ratio = ocf_yi / (row_other["core_profit_cash_ratio"]["core_profit"] + other_yi)
    assert row_other["core_profit_cash_ratio"]["ratio"] == pytest.approx(expected_ratio, abs=1e-4)

    # A 股零回退：缺 notes_payable / other_income 依然入 zero_defaults 并降级不判
    cn_miss, _ = _clone_bundle(
        tmp_path,
        "cn_miss.json",
        market="cn",
        currency="CNY",
        drop_fields=("notes_payable", "other_income"),
    )
    r_cn = json.loads(_run_cli(CALC_DIR / "run_bundle.py", cn_miss, "--skip-validate", "--json").stdout)
    row_cn = next(x for x in r_cn["layer2"] if x["period"] == "FY2026Q3")
    assert "other_income" in row_cn["core_profit_cash_ratio"]["zero_defaults"]
    assert row_cn["core_profit_cash_ratio"]["verdict"] == "不判"
    assert "notes_payable" in row_cn["operating_funding_advantage"]["zero_defaults"]
    assert row_cn["operating_funding_advantage"]["verdict"] == "不判"


def test_core_profit_cash_ratio_double_negative_is_undetermined():
    import importlib.util
    import math
    spec = importlib.util.spec_from_file_location("_rs_calc_layer2", CALC_DIR / "calc_layer2.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 双负：core_profit=-10, ocf=-20 → 若直接相除得 +2.0 会误判 PASS
    core, ratio, verdict = mod.core_profit_cash_ratio(
        rev=100.0, cost=95.0, tax_surcharge=2.0, sell=5.0, admin=5.0, rd=3.0,
        interest_exp=0.0, ocf=-20.0, other_income=0.0,
    )
    assert core == pytest.approx(-10.0)
    assert math.isnan(ratio)
    assert verdict == "无法判断"

    # 正核心利润被负其他收益拉成负分母：denom <= 0 → 无法判断
    _, ratio2, verdict2 = mod.core_profit_cash_ratio(
        rev=100.0, cost=80.0, tax_surcharge=2.0, sell=5.0, admin=5.0, rd=3.0,
        interest_exp=0.0, ocf=-10.0, other_income=-10.0,
    )
    assert math.isnan(ratio2)
    assert verdict2 == "无法判断"


def test_run_bundle_non_overlapping_adv_receipts_and_contract_liab_preserves_periods(tmp_path):
    """新收入准则切换：前两期仅 adv_receipts、后两期仅 contract_liab（零重叠）也不得全部丢成 NaN；双缺口期保持 None。"""
    doc = copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))
    fy_keys = ["2020FY", "2021FY", "2022FY", "2023FY", "2024FY"]
    for fname in ("operating_revenue", "accounts_receivable"):
        doc["fields"][fname]["values"] = {
            k: {"value": 100e8 + i * 10e8, "source": {"tier": "L1", "provider": "t"}}
            for i, k in enumerate(fy_keys)
        }
    old_fys, new_fys = fy_keys[1:3], fy_keys[3:]
    doc["fields"]["adv_receipts"] = {
        "unit": "CNY",
        "cumulative": False,
        "values": {
            "2020FY": {"value": None, "source": {"tier": "L1", "provider": "t"}},
            **{k: {"value": 10e8 + i * 1e8, "source": {"tier": "L1", "provider": "t"}} for i, k in enumerate(old_fys)},
        },
    }
    doc["fields"]["contract_liab"] = {
        "unit": "CNY",
        "cumulative": False,
        "values": {
            "2020FY": {"value": None, "source": {"tier": "L1", "provider": "t"}},
            **{k: {"value": 15e8 + i * 2e8, "source": {"tier": "L1", "provider": "t"}} for i, k in enumerate(new_fys)},
        },
    }
    p = tmp_path / "switch_deferred.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    out = json.loads(_run_cli(CALC_DIR / "run_bundle.py", p, "--skip-validate", "--json").stdout)
    rows = out["cash_conversion"]["approx"]
    assert any(r["value"] is not None for r in rows), rows
    row_2020 = next(r for r in rows if "2020" in r["period"])
    assert row_2020["value"] is None


def test_run_bundle_rev_zero_outputs_valid_json_null(tmp_path):
    """某 FY 营收为 0 时收现比不得出现 Infinity，JSON 输出必须合法且该期为 null。"""
    doc = copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))
    fy_keys = ["2021FY", "2022FY", "2023FY", "2024FY"]
    for i, k in enumerate(fy_keys):
        doc["fields"]["operating_revenue"]["values"][k] = {
            "value": 0.0 if i == len(fy_keys) - 1 else 100e8 + i * 10e8,
            "source": {"tier": "L1", "provider": "t"},
        }
        doc["fields"]["accounts_receivable"]["values"][k] = {
            "value": 10e8 + i * 1e8,
            "source": {"tier": "L1", "provider": "t"},
        }
        doc["fields"]["contract_liab"]["values"][k] = {
            "value": 5e8 + i * 1e8,
            "source": {"tier": "L1", "provider": "t"},
        }
    p = tmp_path / "zero_rev.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    proc = _run_cli(CALC_DIR / "run_bundle.py", p, "--skip-validate", "--json")
    assert proc.returncode == 0, proc.stderr
    assert "Infinity" not in proc.stdout and "NaN" not in proc.stdout
    out = json.loads(proc.stdout)
    target_row = next(r for r in out["cash_conversion"]["approx"] if "2024" in r["period"])
    assert target_row["value"] is None


def test_calc_cagr_gap_years_uses_actual_year_span(tmp_path):
    import importlib.util
    import pandas as pd
    spec = importlib.util.spec_from_file_location("_rs_calc_cagr", CALC_DIR / "calc_cagr.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    s = pd.Series([100.0, 121.0, 146.41], index=["FY2021", "FY2023", "FY2025"])
    out = mod.calculate({"total_revenue": s})
    assert out.iloc[-1] == pytest.approx(0.10, rel=1e-4)  # 年跨度 2025-2021=4，非 len-1=2

    doc = copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))
    doc["fields"].pop("total_revenue", None)
    doc["fields"]["operating_revenue"]["values"] = {
        "2021FY": {"value": 100e8, "source": {"tier": "L1", "provider": "t"}},
        "2025FY": {"value": 146.41e8, "source": {"tier": "L1", "provider": "t"}},
    }
    p = tmp_path / "gap_cagr.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    res = json.loads(_run_cli(CALC_DIR / "run_bundle.py", p, "--skip-validate", "--json").stdout)
    assert res["cagr"]["n_years"] == 4
    assert res["cagr"]["value"] == pytest.approx(0.10, rel=1e-4)


# ─────────────────────────── 4. v2.0.0 Layer 1 固化计算器与跨市场/符号加固 ───────────────────────────


def _load_l1():
    import importlib.util
    spec = importlib.util.spec_from_file_location("_rs_calc_layer1_signals", CALC_DIR / "calc_layer1_signals.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_solvency_quick_ratio_uses_ca_minus_inventory_when_provided():
    """v2.0 隐伤 #2：提供 inventory 时速动比率按标准口径 (流动资产 - 存货) / 流动负债；缺省时回落 (现金 + 应收) / 流动负债。"""
    res_std = calc_solvency.solvency_metrics(
        cash=50.0,
        accounts_receivable=40.0,
        current_assets=250.0,
        inventory=80.0,
        current_liabilities=100.0,
    )
    assert res_std["quick_ratio"] == {"value": 1.7, "verdict": "通过"}

    res_fallback = calc_solvency.solvency_metrics(
        cash=50.0,
        accounts_receivable=40.0,
        current_assets=250.0,
        current_liabilities=100.0,
    )
    assert res_fallback["quick_ratio"] == {"value": 0.9, "verdict": "不合格"}


def test_layer1_cash_debt_check_bands_and_dual_high():
    """存贷双高、短债覆盖与现金收益率三档（>=0.3% 通过 / 0.15-0.3% 关注 / <0.15% 不合格）。"""
    l1 = _load_l1()
    ok = l1.cash_debt_check(cash=300.0, ibd=50.0, short_debt=20.0, total_assets=1000.0, interest_income=6.0, prev_cash=300.0)
    assert ok["dual_high"] is False
    assert ok["cash_yield"]["value"] == pytest.approx(0.02)
    assert ok["cash_yield"]["verdict"] == "通过"
    assert ok["verdict"] == "通过"

    warn = l1.cash_debt_check(cash=250.0, ibd=220.0, short_debt=100.0, total_assets=1000.0, interest_income=1.5, prev_cash=250.0)
    assert warn["dual_high"] is True
    assert warn["cash_yield"]["verdict"] == "通过"
    assert warn["verdict"] == "关注"

    fail = l1.cash_debt_check(cash=250.0, ibd=220.0, short_debt=300.0, total_assets=1000.0, interest_income=0.25, prev_cash=250.0)
    assert fail["dual_high"] is True
    assert fail["cash_yield"]["verdict"] == "不合格"
    assert fail["verdict"] == "不合格"

    miss = l1.cash_debt_check()
    assert miss["verdict"] == "无法判断" and miss["cash_yield"]["verdict"] == "无法判断"


def test_layer1_asset_divergence_and_inventory_trap():
    """存货周转、应收/存货增速背离、资产结构虚胖与存货陷阱三信号（正常/关注/高危）。"""
    l1 = _load_l1()
    res_high = l1.asset_divergence_check(
        rev_series={"FY2023": 100.0, "FY2024": 105.0, "FY2025": 110.0},
        cost_series={"FY2023": 70.0, "FY2024": 68.0, "FY2025": 60.0},       # 毛利率连升: 30% -> 35.2% -> 45.5%
        ar_series={"FY2024": 20.0, "FY2025": 30.0},                         # 应收 +50% vs 营收 +4.8% -> gap +45% >30%
        inv_series={"FY2023": 14.0, "FY2024": 17.0, "FY2025": 24.0},        # 存货周转连降: 5.0 -> 4.0 -> 2.5
        goodwill=180.0, total_equity=300.0,                                 # 60% -> 不合格
        other_recv=120.0, cip=260.0, prepay=110.0, deferred_exp=60.0, total_assets=1000.0,
        ocf_latest=-10.0,                                                   # 第 3 信号: OCF < 0
    )
    assert [x["value"] for x in res_high["inventory_turnover"]] == [5.0, 4.0, 2.5]
    assert res_high["ar_rev_growth_gap"]["verdict"] == "不合格"
    assert res_high["inv_rev_growth_gap"]["verdict"] == "不合格"
    assert res_high["bloat"]["goodwill_to_equity"]["verdict"] == "不合格"
    assert res_high["bloat"]["other_recv_to_assets"]["verdict"] == "不合格"
    assert res_high["bloat"]["cip_to_assets"]["verdict"] == "不合格"
    assert res_high["bloat"]["prepay_to_assets"]["verdict"] == "不合格"
    assert res_high["bloat"]["deferred_exp_to_assets"]["verdict"] == "关注"
    assert res_high["inventory_trap"]["count"] == 3
    assert res_high["inventory_trap"]["verdict"] == "不合格"


def test_layer1_profit_structure_four_quadrants_and_deduct_ratio():
    """利润结构四分法（干/补/投/洗）与扣非占比判档。"""
    l1 = _load_l1()
    dry = l1.profit_structure_check(core_profit=90.0, total_profit=100.0, deduct_profit=78.0, parent_net_profit=80.0)
    assert "干出来的" in dry["quadrant"] and dry["verdict"] == "通过"
    assert dry["deduct_ratio"]["verdict"] == "通过"

    sub = l1.profit_structure_check(core_profit=50.0, total_profit=100.0, other_income=30.0)
    assert "补出来的" in sub["quadrant"] and sub["verdict"] == "关注"

    inv = l1.profit_structure_check(core_profit=45.0, total_profit=100.0, investment_income=30.0, fair_value_change=20.0)
    assert "投出来的" in inv["quadrant"] and inv["verdict"] == "关注"

    wash = l1.profit_structure_check(core_profit=60.0, total_profit=100.0, asset_impairment=-25.0, deduct_profit=30.0, parent_net_profit=80.0)
    assert "洗出来的" in wash["quadrant"] and wash["verdict"] == "不合格"
    assert wash["deduct_ratio"]["verdict"] == "不合格"

    neg_tp = l1.profit_structure_check(core_profit=-10.0, total_profit=-20.0)
    assert neg_tp["verdict"] == "无法判断"


def test_layer1_cash_profit_and_dividend_overdraft():
    """逐年净现比连续低位与 R066 透支分红判定。"""
    l1 = _load_l1()
    bad = l1.cash_profit_and_dividend_check(
        ocf_series={"FY2023": 60.0, "FY2024": 50.0, "FY2025": -10.0},
        np_series={"FY2023": 100.0, "FY2024": 100.0, "FY2025": 100.0},
        capex_series={"FY2025": 20.0},
        div_series={"FY2025": 60.0},
    )
    assert bad["low_ocf_np_streak"] == 3
    assert bad["ocf_np_verdict"] == "不合格"
    assert bad["dividend"]["overdraft"] is True
    assert bad["dividend"]["verdict"] == "不合格"

    zero_div = l1.cash_profit_and_dividend_check(
        ocf_series={"FY2025": 120.0}, np_series={"FY2025": 100.0}, capex_series={"FY2025": 20.0}, div_series={"FY2025": 0.0}
    )
    assert zero_div["ocf_np_verdict"] == "通过"
    assert zero_div["dividend"]["verdict"] == "不适用"


def test_run_bundle_hk_without_other_income_does_not_downgrade_and_warns_negative_expense(tmp_path):
    """v2.0 隐伤 #1 & #3：港股缺 optional other_income 不降级获现率；负成本/负费用必出 warnings。"""
    hk_path, _ = _clone_bundle(
        tmp_path,
        "hk_no_other_income.json",
        market="hk",
        currency="CNY",
        drop_fields=(
            "tax_surcharge", "deduct_profit", "cash_from_sales", "contract_assets",
            "operating_revenue", "rd_expense", "other_income",
        ),
        code="hk00700",
    )
    proc = _run_cli(CALC_DIR / "run_bundle.py", hk_path, "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    r = json.loads(proc.stdout)
    row = next(x for x in r["layer2"] if x["period"] == "FY2026Q3")
    assert "other_income" not in row["core_profit_cash_ratio"]["zero_defaults"]
    assert row["core_profit_cash_ratio"]["verdict"] != "不判"
    assert any("其他收益" in n for n in row["notes"])
    assert "layer1_signals" in r and r["layer1_signals"]["latest_period"] == "FY2026Q3"

    # 负成本/负费用触发 warnings
    doc = copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))
    doc["fields"]["operating_cost"]["values"]["FY2026Q3"]["value"] = -1000.0
    doc["fields"]["sell_expense"]["values"]["FY2026Q3"]["value"] = -200.0
    neg_p = tmp_path / "neg_cost.json"
    neg_p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    proc_neg = _run_cli(CALC_DIR / "run_bundle.py", neg_p, "--skip-validate", "--json")
    assert proc_neg.returncode == 0, proc_neg.stderr
    r_neg = json.loads(proc_neg.stdout)
    assert r_neg["warnings"], "负成本/负费用必须触发 warnings"
    joined = "；".join(r_neg["warnings"])
    assert "operating_cost" in joined and "sell_expense" in joined


# ─────────────────────────── 5. v2.0.1 对抗审核回归测试（TDD） ───────────────────────────


def test_v2_0_1_profit_structure_big_bath_not_misclassified_as_core():
    """P1-1：减值大洗澡导致 core_profit/total_profit>100% 时不得反判「干出来的」，必须先判「洗出来的 / 投出来的」。"""
    l1 = _load_l1()
    big_bath = l1.profit_structure_check(core_profit=100.0, total_profit=50.0, asset_impairment=-50.0)
    assert "洗出来的" in big_bath["quadrant"]
    assert big_bath["verdict"] == "不合格"

    inv_heavy = l1.profit_structure_check(core_profit=90.0, total_profit=100.0, investment_income=50.0)
    assert "投出来的" in inv_heavy["quadrant"]
    assert inv_heavy["verdict"] == "关注"


def test_v2_0_1_cash_debt_annualizes_interim_yield_and_marks_partial_missing():
    """P1-2 & P2-3：季报利息收入须按 annualize_factor 年化；缺总资产/有息负债但收益率通过时只标「通过但有保留」。"""
    l1 = _load_l1()
    q1_cd = l1.cash_debt_check(
        cash=1000.0,
        ibd=100.0,
        total_assets=5000.0,
        interest_income=1.0,
        prev_cash=1000.0,
        annualize_factor=4.0,
    )
    assert q1_cd["cash_yield"]["value"] == pytest.approx(0.004)
    assert q1_cd["cash_yield"]["verdict"] == "通过"
    assert q1_cd["cash_yield"]["annualize_factor"] == pytest.approx(4.0)
    assert "annualized" in (q1_cd["cash_yield"]["basis"] or "")
    assert q1_cd["verdict"] == "通过"

    partial = l1.cash_debt_check(cash=1000.0, interest_income=10.0)
    assert partial["dual_high"] is None
    assert partial["verdict"] == "通过但有保留"


def test_v2_0_1_asset_divergence_and_ocf_streak_require_adjacent_same_year():
    """P1-3a/b：YoY 与连续异常必须校验严格相邻年度（年差==1），增速差必须同年对齐。"""
    l1 = _load_l1()
    res_gap = l1.asset_divergence_check(
        rev_series={"FY2024": 100.0, "FY2025": 105.0},
        ar_series={"FY2023": 10.0, "FY2025": 20.0},
    )
    assert res_gap["ar_rev_growth_gap"] == {"value": None, "verdict": "无法判断"}

    res_mismatch = l1.asset_divergence_check(
        rev_series={"FY2024": 100.0, "FY2025": 105.0},
        ar_series={"FY2023": 10.0, "FY2024": 18.0},
    )
    assert res_mismatch["ar_rev_growth_gap"] == {"value": None, "verdict": "无法判断"}

    # 跳年 (2021 -> 2023 -> 2025) 轻微降周转（未跌破5年均值20%）不得误触「连续2年下降」
    res_nonadj = l1.asset_divergence_check(
        rev_series={"FY2021": 100.0, "FY2023": 100.0, "FY2025": 100.0},
        cost_series={"FY2021": 50.0, "FY2023": 48.0, "FY2025": 46.0},
        inv_series={"FY2021": 10.0, "FY2023": 10.0, "FY2025": 10.0},
    )
    assert "存货周转下降" not in res_nonadj["inventory_trap"]["hits"]

    s_nonadj = l1.cash_profit_and_dividend_check(
        ocf_series={"FY2021": 50.0, "FY2023": 50.0, "FY2025": 50.0},
        np_series={"FY2021": 100.0, "FY2023": 100.0, "FY2025": 100.0},
    )
    assert s_nonadj["low_ocf_np_streak"] == 1


def test_v2_0_1_dividend_missing_net_profit_not_forced_overdraft_and_loss_is_overdraft():
    """P1-3c：缺净利时分红透支不得强判不合格；亏损且 OCF<0 派现才判透支分红不合格。"""
    l1 = _load_l1()
    miss_np = l1.cash_profit_and_dividend_check(
        ocf_series={"FY2025": -10.0},
        np_series={},
        div_series={"FY2025": 5.0},
    )
    assert miss_np["dividend"]["overdraft"] is False
    assert miss_np["dividend"]["verdict"] == "无法判断"

    loss_div = l1.cash_profit_and_dividend_check(
        ocf_series={"FY2025": -10.0},
        np_series={"FY2025": -20.0},
        capex_series={"FY2025": 5.0},
        div_series={"FY2025": 5.0},
    )
    assert loss_div["dividend"]["overdraft"] is True
    assert loss_div["dividend"]["verdict"] == "不合格"


def test_v2_0_1_run_bundle_annualizes_q3_yield_and_blocks_contaminated_core_profit(tmp_path):
    """P1-1b & P1-2b & P2-2：run_bundle 对 Q3 现金收益率年化 4/3、打印(年化)与分红期次，且不拿「不判」核心利润算四分法。"""
    p_json = _run_cli(CALC_DIR / "run_bundle.py", SAMPLE_BUNDLE, "--json")
    assert p_json.returncode == 0, p_json.stderr
    r = json.loads(p_json.stdout)
    cy = r["layer1_signals"]["cash_debt"]["cash_yield"]
    assert cy["annualize_factor"] == pytest.approx(4.0 / 3.0, abs=1e-4)
    assert cy["value"] > 0.018  # 年化后应约 1.96% 而非 1.47%

    p_txt = _run_cli(CALC_DIR / "run_bundle.py", SAMPLE_BUNDLE)
    assert p_txt.returncode == 0, p_txt.stderr
    assert "(年化)" in p_txt.stdout
    assert "分红(FY2025)" in p_txt.stdout

    # 缺 tax_surcharge 的 A 股包，layer2 判为不判后，layer1 profit_structure 不得再拿被污染的 core_profit 给「通过」
    cn_miss_path, _ = _clone_bundle(tmp_path, "cn_miss_tax.json", drop_fields=("tax_surcharge",))
    proc_miss = _run_cli(CALC_DIR / "run_bundle.py", cn_miss_path, "--skip-validate", "--json")
    assert proc_miss.returncode == 0, proc_miss.stderr
    r_miss = json.loads(proc_miss.stdout)
    ps = r_miss["layer1_signals"]["profit_structure"]
    assert ps["core_share"] is None
    assert ps["verdict"] == "无法判断"


def test_value_trap_guards_check_and_run_bundle_integration():
    """Phase 2.2: V2.6.2 goodwill payback (buyback-shrink exempt), heavy-asset sawtooth, insurer gate."""
    assert hasattr(calc_layer1_signals, "value_trap_guards_check")

    # 1) Buyback-shrunk net-cash high-ROIC leader spared goodwill/equity false alarm
    g_exempt = calc_layer1_signals.value_trap_guards_check(
        goodwill=110.0,
        intangibles=0.0,
        total_equity=100.0,
        cash=150.0,
        ibd=20.0,
        fcf_series={"FY2021": 28.0, "FY2022": 30.0, "FY2023": 32.0, "FY2024": 33.0, "FY2025": 35.0},
        rev_series={"FY2021": 100.0, "FY2022": 108.0, "FY2023": 115.0, "FY2024": 122.0, "FY2025": 130.0},
        fixed_assets=12.0,
        median_fcf_roic=0.28,
        industry="消费电子",
    )
    assert g_exempt["goodwill_fcf_payback"]["verdict"] == "通过"
    assert g_exempt["goodwill_fcf_payback"]["buyback_equity_shrink_exempt"] is True
    assert g_exempt["heavy_asset_fcf_sawtooth"]["verdict"] == "不适用"
    assert g_exempt["financial_insurer_gate"]["is_financial_or_insurer"] is False
    assert g_exempt["financial_insurer_gate"]["verdict"] == "通过"

    # 2) Leveraged M&A goodwill bloat flagged
    g_gw = calc_layer1_signals.value_trap_guards_check(
        goodwill=320.0,
        intangibles=30.0,
        total_equity=250.0,
        cash=10.0,
        ibd=90.0,
        fcf_series={"FY2021": 30.0, "FY2022": 31.0, "FY2023": 29.0, "FY2024": 30.0, "FY2025": 32.0},
        rev_series={"FY2021": 100.0, "FY2022": 102.0, "FY2023": 103.0, "FY2024": 104.0, "FY2025": 105.0},
        fixed_assets=15.0,
        median_fcf_roic=0.14,
        industry="软件服务",
    )
    assert g_gw["goodwill_fcf_payback"]["verdict"] == "不合格"

    # 3) Heavy-asset FCF margin sawtooth flagged
    g_saw = calc_layer1_signals.value_trap_guards_check(
        goodwill=0.0,
        intangibles=0.0,
        total_equity=100.0,
        cash=20.0,
        ibd=10.0,
        fcf_series={"FY2020": 20.0, "FY2021": 7.0, "FY2022": 22.0, "FY2023": 8.0, "FY2024": 21.0, "FY2025": 9.0},
        rev_series={"FY2020": 100.0, "FY2021": 100.0, "FY2022": 100.0, "FY2023": 100.0, "FY2024": 100.0, "FY2025": 100.0},
        fixed_assets=45.0,
        industry="制造设备",
    )
    assert g_saw["heavy_asset_fcf_sawtooth"]["verdict"] == "不合格"

    # 4) Insurer / Managed Health Care gate flagged
    g_ins = calc_layer1_signals.value_trap_guards_check(industry="Managed Health Care", company="Plan Corp")
    assert g_ins["financial_insurer_gate"]["is_financial_or_insurer"] is True
    assert g_ins["financial_insurer_gate"]["verdict"] == "关注"

    g_ins_cn = calc_layer1_signals.value_trap_guards_check(industry="医疗保险")
    assert g_ins_cn["financial_insurer_gate"]["is_financial_or_insurer"] is True

    # 5) run_bundle.py integration preserves [1/8]..[8/8] and emits value_trap_guards
    p_json = _run_cli(CALC_DIR / "run_bundle.py", SAMPLE_BUNDLE, "--json")
    assert p_json.returncode == 0, p_json.stderr
    data = json.loads(p_json.stdout)
    assert "value_trap_guards" in data["layer1_signals"]

    p_txt = _run_cli(CALC_DIR / "run_bundle.py", SAMPLE_BUNDLE)
    assert p_txt.returncode == 0, p_txt.stderr
    assert "[8/8] Layer 1 自动体检" in p_txt.stdout
    assert "价值陷阱门:" in p_txt.stdout


def test_run_bundle_stdout_prints_prepay_deferred_exp_and_growth_gaps(tmp_path):
    """[8/8] 文本摘要必须打印 预付/资产（不合格）、长期待摊/资产（关注）及异常 应收增速差，避免 stdout 静默漏报。"""
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    b["fields"]["prepayment"]["values"]["FY2026Q3"]["value"] = 20000.0                  # ~12.29% >10% -> 不合格
    b["fields"]["long_term_deferred_expenses"]["values"]["FY2026Q3"]["value"] = 10000.0 # ~6.14% >5% -> 关注
    b["fields"]["accounts_receivable"]["values"]["FY2025"]["value"] = 33000.0           # +55.4% vs rev +10.2% -> 不合格
    out_bundle = tmp_path / "bloat_stdout.json"
    out_bundle.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    p_txt = _run_cli(CALC_DIR / "run_bundle.py", out_bundle)
    assert p_txt.returncode == 0, p_txt.stderr
    line = next((ln for ln in p_txt.stdout.splitlines() if "资产与存货:" in ln), "")
    assert line, p_txt.stdout
    assert "预付/资产 12.29%（不合格）" in line, line
    assert "长期待摊/资产 6.14%（关注）" in line, line
    assert "应收增速差" in line and "（不合格）" in line, line


def test_run_bundle_other_income_gap_preserves_profit_structure_and_labels_intangibles_only(tmp_path):
    """缺 other_income 时获现率仍降级不判，但 [8/8] 利润结构正常输出；缺商誉仅计无形时明确标注且增速差带年度标签。"""
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    b["fields"].pop("other_income", None)
    b["fields"].pop("goodwill", None)
    b["fields"]["intangible_assets"] = {
        "unit": "CNY_mn",
        "basis": "current",
        "values": {p: {"value": 5000.0, "source": {"tier": "L1", "provider": "t"}}
                   for p in ("FY2025", "FY2026Q3")},
    }
    b["fields"]["accounts_receivable"]["values"]["FY2025"]["value"] = 33000.0
    out_bundle = tmp_path / "cn_no_oi_no_gw.json"
    out_bundle.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    p_json = _run_cli(CALC_DIR / "run_bundle.py", out_bundle, "--skip-validate", "--json")
    assert p_json.returncode == 0, p_json.stderr
    data = json.loads(p_json.stdout)
    row_q3 = next(x for x in data["layer2"] if x["period"] == "FY2026Q3")
    assert row_q3["core_profit_cash_ratio"]["verdict"] == "不判"
    ps = data["layer1_signals"]["profit_structure"]
    assert ps["core_share"] is not None
    gw_g = data["layer1_signals"]["value_trap_guards"]["goodwill_fcf_payback"]
    assert gw_g["goodwill_missing"] is True
    assert gw_g["intangibles_included"] is True

    p_txt = _run_cli(CALC_DIR / "run_bundle.py", out_bundle, "--skip-validate")
    assert p_txt.returncode == 0, p_txt.stderr
    assert "商誉+无形偿付" in p_txt.stdout
    assert "[缺商誉仅计无形]" in p_txt.stdout
    assert "应收增速差(FY2025)" in p_txt.stdout



