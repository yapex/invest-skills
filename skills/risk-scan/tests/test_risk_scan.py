"""risk-scan P0–P2 全离线回归测试。

覆盖：
- calculators/calc_cash_conversion.py：升序 / 倒序输入结果一致（R014 收现比近似法）
- scripts/check_report.py：§6.8 元信息前置、§6.7 单一币种、adj 词界、FY 年份写法
- calculators/calc_layer2.py：Layer 2 四个固化计算器（正常值 / 边界 / 异常档位）
- calculators/run_bundle.py：吃 examples/sample-bundle.json 出 6 类指标（含 calc_volatility 消费 market_series）；缺输入不崩
- examples/sample-bundle.json：过 validate_bundle.py --requirements data-requirements.md（exit 0）；删必需字段 / 删 market_series.close → exit 1；已登记缺口 exit 0
- scripts/check_paths.py：当前 SKILL.md MISS=0

约束：全程离线，不访问任何线上接口，不读写生产数据目录；路径相对本 skill 目录。
"""
import importlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]  # .../skills/risk-scan
CALC_DIR = SKILL_DIR / "calculators"
SCRIPT_DIR = SKILL_DIR / "scripts"
ROOT = SKILL_DIR.parents[1]  # 仓库根
for _p in (CALC_DIR, SCRIPT_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import calc_cash_conversion  # noqa: E402
import check_report  # noqa: E402


def load_script(name):
    spec = importlib.util.spec_from_file_location(f"rs_{name}", SCRIPT_DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _layer2():
    try:
        return importlib.import_module("calc_layer2")
    except ModuleNotFoundError:  # 先红：计算器尚未新增
        pytest.fail("缺少 calculators/calc_layer2.py")


# ───────────────────────── calc_cash_conversion（P0-1） ─────────────────────────

YEARS = [2021, 2022, 2023]
REV = [100.0, 110.0, 121.0]
AR = [10.0, 12.0, 13.2]
DEFER = [5.0, 6.0, 7.0]


def _cash_data(years, rev, ar, defer):
    return {
        "total_revenue": pd.Series(rev, index=years, dtype=float),
        "accounts_receivable": pd.Series(ar, index=years, dtype=float),
        "deferred_revenue": pd.Series(defer, index=years, dtype=float),
    }


def test_cash_conversion_ascending_expected_values():
    out = calc_cash_conversion.calculate(_cash_data(YEARS, REV, AR, DEFER))
    assert pd.isna(out.loc[2021])  # 首年没有上期数
    assert out.loc[2022] == pytest.approx(109.0 / 110.0)
    assert out.loc[2023] == pytest.approx(120.8 / 121.0)


def test_cash_conversion_descending_matches_ascending():
    """输入倒序年份时，应收/递延增加额不能被算成减少。"""
    asc = calc_cash_conversion.calculate(_cash_data(YEARS, REV, AR, DEFER))
    desc = calc_cash_conversion.calculate(
        _cash_data(YEARS[::-1], REV[::-1], AR[::-1], DEFER[::-1])
    )
    for year in (2022, 2023):
        assert desc.loc[year] == pytest.approx(asc.loc[year]), f"{year} 年倒序结果与升序不一致"


# ───────────────────────── check_report（P0-3） ─────────────────────────

def _run(tmp_path, text):
    p = tmp_path / "report.md"
    p.write_text(text, encoding="utf-8")
    return check_report.main(str(p))


META_BLOCKQUOTE = """# 财报排雷报告 · 某公司

> 市场：A股 ｜ 报告期：2025 年报 ｜ 数据来源：公司年报

## 一、基础财务速览

- ✅ **收入平稳。** 2025 年收入 100 亿元，同比持平。十年里属常态。
"""

META_KV_LINES = """# 财报排雷报告 · 某公司

市场：A股
报告期：2025 年报
数据来源：公司年报

## 一、基础财务速览

- ✅ **收入平稳。** 2025 年收入 100 亿元，同比持平。
"""

META_OK = """# 财报排雷报告 · 某公司

## 一、基础财务速览

- ✅ **收入平稳。** 2025 年收入 100 亿元，同比持平。

## 数据口径

> 市场：A股 ｜ 报告期：2025 年报 ｜ 数据来源：公司年报
"""


def test_meta_blockquote_before_first_section_fails(tmp_path):
    assert _run(tmp_path, META_BLOCKQUOTE) == 1


def test_meta_key_value_lines_before_first_section_fails(tmp_path):
    assert _run(tmp_path, META_KV_LINES) == 1


def test_meta_in_data_scope_section_passes(tmp_path):
    assert _run(tmp_path, META_OK) == 0


def test_meta_single_key_before_section_passes(tmp_path):
    text = """# 财报排雷报告 · 某公司

> 数据来源：公司年报

## 一、基础财务速览

- ✅ **收入平稳。** 2025 年收入 100 亿元，同比持平。
"""
    assert _run(tmp_path, text) == 0


MULTI_CURRENCY = """# 财报排雷报告 · 某公司

## 一、基础财务速览

- ✅ **收入增长。** 报告以 USD 计价，收入 100 亿，同比增一成。
- ✅ **分红稳定。** 派息折合 HKD 5 亿，连续十年派息。
"""


def test_multi_currency_body_fails(tmp_path):
    assert _run(tmp_path, MULTI_CURRENCY) == 1


CURRENCY_EXEMPT = """# 财报排雷报告 · 某公司

## 一、基础财务速览

- ✅ **收入增长。** 收入 100 亿 CNY，同比增一成（原文 USD 312 million）。
- ✅ **分红稳定。** 派息 5 亿 CNY，连续十年派息。

## 数据口径

单位：CNY；HKD 折算见附注。
"""


def test_multi_currency_in_parens_and_scope_exempt(tmp_path):
    assert _run(tmp_path, CURRENCY_EXEMPT) == 0


ADJUSTMENT_TEXT = """# 财报排雷报告 · 某公司

## 一、基础财务速览

- ✅ **一次性调整已剔除。** 本段为 adjustment 说明，金额 8 亿元。十年里仅此一次。
"""


def test_adjustment_word_not_flagged_as_adj(tmp_path):
    assert _run(tmp_path, ADJUSTMENT_TEXT) == 0


BARE_ADJ = """# 财报排雷报告 · 某公司

## 一、基础财务速览

- ✅ **一次性调整已剔除。** 相关 adj 项目已还原，金额 8 亿元。
"""


def test_bare_adj_still_flagged(tmp_path):
    assert _run(tmp_path, BARE_ADJ) == 1


@pytest.mark.parametrize(
    "cell,expected",
    [
        # 整年一律映射到「年末」口径（沿用既有约定：y + 1.0）
        ("2025", 2026.0),
        ("2025FY", 2026.0),
        ("FY2025", 2026.0),
        ("2025FY*", 2026.0),
        ("2026H1", 2026.5),
        ("2026Q3", 2026.75),
    ],
)
def test_year_key_formats(cell, expected):
    assert check_report.year_key(cell) == expected


FY_DESC = """# 财报排雷报告 · 某公司

## 一、基础财务速览

| 项目 | 2025FY | FY2024 | 2023 |
| --- | --- | --- | --- |
| 收入 | 121 | 110 | 100 |
"""

FY_ASC = """# 财报排雷报告 · 某公司

## 一、基础财务速览

| 项目 | 2023 | FY2024 | 2025FY |
| --- | --- | --- | --- |
| 收入 | 100 | 110 | 121 |
"""


def test_fy_year_formats_descending_passes(tmp_path):
    assert _run(tmp_path, FY_DESC) == 0


def test_fy_year_formats_ascending_fails(tmp_path):
    assert _run(tmp_path, FY_ASC) == 1


# ───────────────────────── calc_layer2（P1-1） ─────────────────────────

CORE_ARGS = dict(
    rev=100.0, cost=30.0, tax_surcharge=5.0, sell=5.0, admin=5.0, rd=5.0, interest_exp=0.0
)


def test_core_profit_cash_ratio_pass():
    m = _layer2()
    core, ratio, verdict = m.core_profit_cash_ratio(**CORE_ARGS, ocf=35.0)
    assert core == pytest.approx(50.0)
    assert ratio == pytest.approx(0.7)
    assert verdict == "通过"


def test_core_profit_cash_ratio_other_income_in_denominator():
    m = _layer2()
    core, ratio, verdict = m.core_profit_cash_ratio(**CORE_ARGS, ocf=40.0, other_income=10.0)
    assert core == pytest.approx(50.0)
    assert ratio == pytest.approx(40.0 / 60.0)
    assert verdict == "关注"


@pytest.mark.parametrize(
    "ocf,verdict",
    [
        (34.9, "关注"),   # <0.7 关注
        (25.0, "关注"),   # 恰 0.5 仍为关注
        (24.9, "不合格"),  # <0.5 不合格
    ],
)
def test_core_profit_cash_ratio_bands(ocf, verdict):
    m = _layer2()
    assert m.core_profit_cash_ratio(**CORE_ARGS, ocf=ocf)[2] == verdict


def test_core_profit_does_not_deduct_negative_finance_cost():
    """利息费用传 0（财务费用整体可能为负），核心利润不得被抬升或压低。"""
    m = _layer2()
    core = m.core_profit_cash_ratio(**CORE_ARGS, ocf=35.0)[0]
    assert core == pytest.approx(50.0)


def test_core_profit_uses_sga_instead_of_sell_admin():
    """C12：传了合并 SG&A（sga）就只用它；sell/admin 同时给也不许叠加（双扣）。"""
    m = _layer2()
    core, _, _ = m.core_profit_cash_ratio(rev=100.0, cost=30.0, tax_surcharge=0.0, sell=None, admin=None,
                                          rd=5.0, interest_exp=0.0, ocf=40.0, sga=10.0)
    assert core == pytest.approx(55.0)                                    # 100−30−0−10−5−0
    core2, _, _ = m.core_profit_cash_ratio(**CORE_ARGS, ocf=40.0, sga=10.0)
    assert core2 == pytest.approx(100.0 - 30.0 - 5.0 - 10.0 - 5.0 - 0.0)  # sell/admin 被忽略


def test_core_profit_accepts_series_and_dict_inputs():
    m = _layer2()
    rev = pd.Series({2023: 90.0, 2024: 100.0})
    cost = {"2023": 28.0, "2024": 30.0}
    core, ratio, verdict = m.core_profit_cash_ratio(
        rev=rev, cost=cost, tax_surcharge=5.0, sell=5.0, admin=5.0, rd=5.0,
        interest_exp=0.0, ocf=pd.Series({2023: 31.0, 2024: 35.0}),
    )
    assert core == pytest.approx(50.0)
    assert ratio == pytest.approx(0.7)
    assert verdict == "通过"


def test_operating_funding_advantage_positive():
    m = _layer2()
    adv, ratio, label = m.operating_funding_advantage(
        notes_payable=10, accounts_payable=20, contract_liab=15,
        notes_recv=5, accounts_recv=8, prepayments=3, contract_assets=4, rev=200,
    )
    assert adv == pytest.approx(25.0)
    assert ratio == pytest.approx(0.125)
    assert label == "占上下游资金"


def test_operating_funding_advantage_negative():
    m = _layer2()
    adv, ratio, label = m.operating_funding_advantage(
        notes_payable=1, accounts_payable=2, contract_liab=0,
        notes_recv=10, accounts_recv=20, prepayments=5, contract_assets=0, rev=100,
    )
    assert adv == pytest.approx(-32.0)
    assert ratio == pytest.approx(-0.32)
    assert label == "被上下游占用"


@pytest.mark.parametrize(
    "ocf,icf,cff,pattern,name,warning",
    [
        (10, 5, 3, "+++", "妖精型", True),
        (10, 5, -3, "++-", "老母鸡型", False),
        (10, -5, 3, "+-+", "蛮牛型", False),
        (10, -5, -3, "+--", "奶牛型", False),
        (-10, -5, -3, "---", "大出血型", False),
        (-10, -5, 3, "--+", "赌徒型", True),
        (-10, 5, -3, "-+-", "混吃等死型", True),
        (-10, 5, 3, "-++", "骗吃骗喝型", True),
    ],
)
def test_cashflow_portrait_eight_types(ocf, icf, cff, pattern, name, warning):
    m = _layer2()
    got_pattern, got_name, got_warning = m.cashflow_portrait(ocf, icf, cff)
    assert got_pattern == pattern
    assert got_name == name
    assert got_warning is warning


def test_attribution_structure_match_pass():
    m = _layer2()
    pnl_share, eq_share, gap_pp, verdict = m.attribution_structure_match(10, 100, 20, 200)
    assert pnl_share == pytest.approx(0.10)
    assert eq_share == pytest.approx(0.10)
    assert gap_pp == pytest.approx(0.0)
    assert verdict == "通过"


@pytest.mark.parametrize(
    "minority_pnl,minority_equity,expected",
    [
        (5, 24, "关注"),    # 5% vs 12% → 7pp
        (5, 30, "不合格"),  # 5% vs 15% → 10pp（边界）
        (-5, 1, "不合格"),  # 少数损益为负且 |占比|>2%
    ],
)
def test_attribution_structure_match_bands(minority_pnl, minority_equity, expected):
    m = _layer2()
    assert m.attribution_structure_match(minority_pnl, 100, minority_equity, 200)[3] == expected


def test_attribution_structure_match_gap_boundary_five():
    m = _layer2()
    # 5% vs 10% → 5pp，恰好关注线
    assert m.attribution_structure_match(5, 100, 20, 200)[3] == "关注"


@pytest.mark.parametrize("net,equity", [(0, 200), (100, 0)])
def test_attribution_structure_match_zero_denominator(net, equity):
    m = _layer2()
    assert m.attribution_structure_match(1, net, 1, equity)[3] == "无法判断"


# ================================================================ calculators/run_bundle.py + examples/sample-bundle.json
# ---- 校验闭环：run_bundle 吃示例包出 6 类指标（含 calc_volatility 消费 market_series）；validate_bundle exit 0；
#      删必需字段 / 删 market_series.close → exit 1；已登记缺口 exit 0；check_paths MISS=0；SKILL.md 禁词 0 ----

SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"
VALIDATE = ROOT / "skills" / "invest-shared" / "scripts" / "validate_bundle.py"
REQUIREMENTS = SKILL_DIR / "data-requirements.md"
SIX = ("cagr", "asset_turnover", "receivable_turnover", "cash_conversion", "layer2", "volatility")


def _sample():
    return json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))


def _run_bundle(path, *extra):
    proc = subprocess.run([sys.executable, str(CALC_DIR / "run_bundle.py"), str(path), *extra],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc


def _validate(path):
    return subprocess.run([sys.executable, str(VALIDATE), str(path), "--requirements", str(REQUIREMENTS)],
                          capture_output=True, text=True)


def _requirements():
    return json.loads(re.search(r"```json\s*\n(.*?)```", REQUIREMENTS.read_text(encoding="utf-8"), re.S).group(1))


def test_run_bundle_sample_outputs_six_sections_including_market_series():
    r = json.loads(_run_bundle(SAMPLE_BUNDLE, "--json").stdout)
    assert all(k in r for k in SIX)
    assert r["revenue_field"] == "operating_revenue"                                   # A 股分母用营业收入（坑点 19 ③）
    assert (r["cagr"]["start"], r["cagr"]["end"], r["cagr"]["n_years"]) == ("FY2016", "FY2025", 9)
    assert len(r["asset_turnover"]) == 10 and len(r["receivable_turnover"]) == 10
    cc = r["cash_conversion"]
    assert len(cc["direct"]) == 10 and len(cc["approx"]) == 10 and cc["approx"][0] == {"period": "FY2016", "value": None}  # 近似法首年没有上期数 → 显式留空
    assert cc["deferred_from"] == "contract_liab+adv_receipts"                           # A 股包无单列递延收入 → 合同负债 + 预收
    periods = [row["period"] for row in r["layer2"]]
    assert periods[-1] == "FY2026Q3" and periods[0] == "FY2016" and len(periods) == 11     # 十个 FY + 最新期
    assert all(row[k] for row in r["layer2"] for k in ("core_profit_cash_ratio", "operating_funding_advantage", "cashflow_portrait", "attribution_structure_match"))
    v = r["volatility"]
    assert v["close"] is not None and v["close_points"] >= 60 and v["freq"] == "daily"   # calc_volatility 消费 market_series
    assert v["roe"] is not None and v["roe_points"] == 10
    assert r["gaps"] == []


def test_run_bundle_human_readable_and_survives_missing_inputs(tmp_path):
    out = _run_bundle(SAMPLE_BUNDLE).stdout
    for tag in ("[1/8]", "[2/8]", "[3/8]", "[4/8]", "[5/8]", "[6/8]", "[7/8]", "[8/8]", "缺口: 无"):
        assert tag in out, tag
    b = _sample()
    del b["market_series"]
    for f in ("operating_cost", "accounts_receivable", "contract_liab", "adv_receipts", "minority_interest_income"):
        b["fields"].pop(f)
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    r = json.loads(_run_bundle(p, "--json", "--skip-validate").stdout)   # 降级行为，跳过闸门
    assert all(k in r for k in SIX)                                                         # 缺输入不崩、六段仍在
    assert r["volatility"]["close"] is None and r["volatility"]["roe"] is not None
    assert r["cash_conversion"]["approx"] == [] and len(r["cash_conversion"]["direct"]) == 10
    assert all(row["core_profit_cash_ratio"] is None for row in r["layer2"])               # 不填 0、不乱判档
    assert all(row["attribution_structure_match"] is None for row in r["layer2"])
    assert any("market_series.close" in g for g in r["gaps"])
    assert all("operating_cost" in row["missing"] and "minority_interest_income" in row["missing"] for row in r["layer2"])


def test_run_bundle_us_pack_uses_sga_expense(tmp_path):
    """C12：美股包把合并 SG&A 放 sga_expense → layer2 核心利润照算，不再因缺 sell/admin 整项放弃。"""
    b = _sample()
    b["meta"]["market"] = "us"
    sell = b["fields"].pop("sell_expense")
    admin = b["fields"].pop("admin_expense")
    values = {}
    for p in sorted(set(sell["values"]) | set(admin["values"])):
        s = (sell["values"].get(p) or {}).get("value")
        a = (admin["values"].get(p) or {}).get("value")
        values[p] = {"value": None} if (s is None or a is None) else \
            {"value": s + a, "source": {"tier": "L2", "provider": "test"}}
    b["fields"]["sga_expense"] = {"unit": sell["unit"], "cumulative": True, "values": values}
    p = tmp_path / "us_sga.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    r = json.loads(_run_bundle(p, "--json", "--skip-validate").stdout)   # 测 sga 口径，跳过闸门
    row = next(x for x in r["layer2"] if x["period"] == "FY2026Q3")
    assert "sga_expense" not in row["missing"] and "sell_expense" not in row["missing"]
    assert row["core_profit_cash_ratio"] is not None
    f = b["fields"]
    yi = lambda name: f[name]["values"]["FY2026Q3"]["value"] / 100.0  # CNY_mn → 亿
    assert r["revenue_field"] == "total_revenue"                  # us：营业总收入优先
    assert row["core_profit_cash_ratio"]["core_profit"] == pytest.approx(
        yi("total_revenue") - yi("operating_cost") - yi("tax_surcharge")
        - values["FY2026Q3"]["value"] / 100.0 - yi("rd_expense")
        - max(yi("interest_expense"), 0.0), abs=0.01)


def test_sample_bundle_passes_requirements():
    proc = _validate(SAMPLE_BUNDLE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "0 ERROR, 0 WARN, 0 缺口" in proc.stdout
    b = _sample()
    assert b["issues"] == []
    req = _requirements()
    applicable = set()
    for item in req["required"]:
        if item.get("markets") and b["meta"]["market"] not in item["markets"]:
            continue
        if "any_of" in item:                                                  # 二选一组：本包有任一成员即算备齐
            assert set(item["any_of"]) & set(b["fields"]), item
            continue
        applicable.add(item["field"])
    assert applicable <= set(b["fields"])                                                  # 本市场必需字段齐全（A 股不要求递延收入）
    known = set(json.loads((ROOT / "skills" / "invest-shared" / "standard-fields.json").read_text(encoding="utf-8"))["fields"])
    assert set(b["fields"]) <= known and set(req["optional"]) <= known                       # 只用标准名（比率不进表）
    ms = req["market_series"][0]
    assert b["market_series"]["close"]["freq"] in ms["freq"]
    assert len(b["market_series"]["close"]["values"]) >= ms["min_points"]
    assert b["fields"]["goodwill"]["values"]["FY2025"]["value"] == 0.0                      # 已核实为 0 写 0.0，不写 null
    assert all(v["value"] is not None for f in b["fields"].values() for v in f["values"].values())


def test_sample_bundle_cumulative_series_are_monotonic():
    sys.path.insert(0, str(ROOT / "skills" / "invest-shared" / "scripts"))
    parse = importlib.import_module("bundle_io").parse_period
    outflow = {"investing_cash_flow", "financing_cash_flow"}                            # 净流出项累计只减不增
    for name, f in _sample()["fields"].items():
        if not f["cumulative"]:
            continue
        by_year = {}
        for p, v in f["values"].items():
            y, order = parse(p)
            by_year.setdefault(y, []).append((order, v["value"]))
        for y, seq in by_year.items():
            seq.sort()
            diffs = [cur - prev for (_, prev), (_, cur) in zip(seq, seq[1:])]
            assert all(d <= 0 for d in diffs) if name in outflow else all(d >= 0 for d in diffs), (name, y)


def test_sample_bundle_without_one_required_field_fails(tmp_path):
    b = _sample()
    del b["fields"]["operating_cost"]
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    proc = _validate(p)
    assert proc.returncode == 1
    assert "[ERROR] 缺 operating_cost（字段缺失）但 issues 未登记" in proc.stdout


def test_sample_bundle_without_market_series_close_fails(tmp_path):
    b = _sample()
    del b["market_series"]["close"]
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    proc = _validate(p)
    assert proc.returncode == 1
    assert "[ERROR] 缺 close（序列缺失）但 issues 未登记" in proc.stdout


def test_sample_bundle_registered_gap_still_exits_zero(tmp_path):
    """缺但诚实登记 → exit 0（缺口照样打印），处置交给 data-requirements.md §三。"""
    b = _sample()
    del b["fields"]["minority_interest_equity"]
    b["issues"].append("缺 minority_interest_equity：L2 未提供，原文附注待补")
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    proc = _validate(p)
    assert proc.returncode == 0, proc.stdout
    assert "[gap]   minority_interest_equity@-: 字段缺失" in proc.stdout


def test_check_paths_collect_paths_handles_bare_and_placeholders():
    mod = load_script("check_paths")
    paths = mod.collect_paths("见 calculators/run_bundle.py、data-requirements.md、../invest-shared/data-bundle.md、scripts/<x>.py 与 examples/sample-bundle.json")
    assert {"calculators/run_bundle.py", "data-requirements.md", "../invest-shared/data-bundle.md", "examples/sample-bundle.json"} <= set(paths)
    assert not any("<" in p for p in paths)


def test_check_paths_current_skill_md_has_zero_missing():
    proc = subprocess.run([sys.executable, str(SCRIPT_DIR / "check_paths.py")], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "SUMMARY: OK=" in proc.stdout and "MISS=0" in proc.stdout
    for must in ("data-requirements.md", "references/local-orchestration.md", "calculators/run_bundle.py"):
        assert f"OK  {must}" in proc.stdout


@pytest.mark.parametrize("pattern", [
    r"INVEST_TMP|Hermes|WorkBuddy|vault|md2html",                                   # 本机编排词
    r"data-pipeline|invest_data\.py|westock|TotalOperatingRevenue|NPParentCompanyOwners|SEWithoutMI|NPDeductNonRecurringPL"
    r"|ProfitToMinority|MainOperIncomeProduct|\bvi\b|Acorn|acorn|/Users/|~/workspace|uv run|invest/|ob-wiki|invest-db|信封|financials",  # 数据源 / 外部字段名 / 本机路径
])
def test_skill_md_has_zero_source_or_orchestration_words(pattern):
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert re.findall(pattern, text) == []


def test_skill_md_frontmatter_normalized():
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    fm = text.split("---", 2)[1]
    ver_match = re.search(r"^version:\s*(\d+\.\d+\.\d+)$", fm, re.M)
    assert "name: risk-scan" in fm and ver_match and "license: MIT" in fm
    ver = ver_match.group(1)
    assert re.search(rf"^# risk-scan .*v{re.escape(ver)}$", text, re.M)
    assert f"（当前 v{ver}）" in text
    changelog = (SKILL_DIR / "references" / "CHANGELOG.md").read_text(encoding="utf-8")
    cl_match = re.search(r"^- \*\*v(\d+\.\d+\.\d+)\*\*", changelog, re.M)
    assert cl_match and cl_match.group(1) == ver
    assert len(re.search(r"description: >\n(.*?)\n---", text, re.S).group(1)) <= 1024


# ───────────────────────── C8：缺口汇总并入逐字段 missing / 按 0 计不判 ─────────────────────────

def _drop_and_run(tmp_path, *fields):
    b = _sample()
    for f in fields:
        b["fields"].pop(f)
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    # --skip-validate：这些用例测的是「缺输入时计算器怎么降级」，不是闸门；闸门另有专测
    return (p, json.loads(_run_bundle(p, "--json", "--skip-validate").stdout),
            _run_bundle(p, "--skip-validate").stdout)


def test_run_bundle_gaps_include_field_level_missing_and_zero_defaults(tmp_path):
    _, r, out = _drop_and_run(tmp_path, "operating_cost", "accounts_payable")
    # 缺字段进 gaps（不再只报「缺口: 无」）
    assert any(g.startswith("layer2 FY2026Q3") and "operating_cost" in g for g in r["gaps"])
    # 按 0 计的输入同样必须点名（D5b：缺 accounts_payable 按 0 计 → 资金优势系统性低估）
    assert any("accounts_payable" in g and "按0计" in g for g in r["gaps"])
    assert "缺口: 无" not in out


def test_run_bundle_zero_default_row_flagged_and_verdict_not_judged(tmp_path):
    _, r, out = _drop_and_run(tmp_path, "accounts_payable", "interest_expense")
    row = next(x for x in r["layer2"] if x["period"] == "FY2026Q3")
    assert "accounts_payable" in row["zero_defaults"] and "interest_expense" in row["zero_defaults"]
    assert row["core_profit_cash_ratio"]["verdict"] == "不判"                 # 利息费用按 0 扣 → 不给分
    assert row["operating_funding_advantage"]["verdict"] == "不判"           # 应付账款按 0 计 → 不给分
    assert "accounts_payable" in r["zero_defaults"]                          # JSON 汇总能查
    assert "⚠按0计" in out and "按 0 计的字段清单" in out


# ─────────────── C9：other_income 在获现率分母里 → 缺则显式写明「不判」 ───────────────

def test_missing_other_income_downgrades_with_explicit_reason(tmp_path):
    """`other_income` 是获现率分母的加项（核心利润 + 其他收益），不能从必填清单删掉：
    缺它必须降级不判，且输出要写明「缺 other_income，指标不判」，不能只留一个空 verdict。"""
    _, r, out = _drop_and_run(tmp_path, "other_income")
    row = next(x for x in r["layer2"] if x["period"] == "FY2026Q3")
    core = row["core_profit_cash_ratio"]
    assert "other_income" in core["zero_defaults"]
    assert core["verdict"] == "不判"
    assert core["verdict_reason"] == "缺 other_income，指标不判"
    assert "缺 other_income，指标不判" in out          # 人读输出里也写明原因
    assert "缺 other_income，指标不判" in "；".join(r["gaps"]) or "other_income" in "；".join(r["gaps"])


def test_present_other_income_has_no_downgrade_reason(tmp_path):
    _, r, out = _drop_and_run(tmp_path)          # 示例包字段齐全
    row = next(x for x in r["layer2"] if x["period"] == "FY2026Q3")
    assert row["core_profit_cash_ratio"]["verdict_reason"] is None
    assert "不判〔" not in out


# ---- 预检（2026-12-04）：按别的 skill 需求单备的包必须被点名，而不是「按 0 计」跑完全程 ----

def load_calc(name):
    spec = importlib.util.spec_from_file_location(f"rs_calc_{name}", CALC_DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_preflight_rejects_bundle_built_for_other_skill(tmp_path):
    """缺 blocking 字段的包：preflight 返回 False，且点名缺的字段（不静默按 0 计）。"""
    run_bundle = load_calc("run_bundle")
    bundle = json.loads((SKILL_DIR / "examples" / "sample-bundle.json").read_text(encoding="utf-8"))
    bundle["fields"].pop("current_assets")          # risk-scan 要 10 期，拆解单从不问它
    p = tmp_path / "b.json"
    p.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    assert run_bundle.preflight(p) is False


def test_preflight_accepts_own_example():
    run_bundle = load_calc("run_bundle")
    assert run_bundle.preflight(SKILL_DIR / "examples" / "sample-bundle.json") is True


def test_run_bundle_exits_2_on_noncompliant_bundle(tmp_path):
    """端到端：不满足需求单 → exit 2（不进计算）；--skip-validate 才放行。"""
    bundle = json.loads((SKILL_DIR / "examples" / "sample-bundle.json").read_text(encoding="utf-8"))
    bundle["fields"].pop("current_assets")
    p = tmp_path / "b.json"
    p.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([sys.executable, str(CALC_DIR / "run_bundle.py"), str(p)],
                          capture_output=True, text=True)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "预检" in proc.stderr and "current_assets" in proc.stderr
    proc2 = subprocess.run([sys.executable, str(CALC_DIR / "run_bundle.py"), str(p), "--skip-validate"],
                           capture_output=True, text=True)
    assert proc2.returncode == 0, proc2.stderr
