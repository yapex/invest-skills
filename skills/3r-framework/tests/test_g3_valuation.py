"""G3 三分式估值 — 回归用例 + 单测（吃数据包）。

禁真实取数：bundle.json 由用例内嵌 fixture 构造（数据包形态，契约同 ../invest-shared/data-bundle.md；
原 westock 行 fixture 原值不动，只是换成 FY 期间键 + 标准字段名 + L2 来源）。
币种口径：腾讯 fixture=HKD 序列（只喂 ROC 比率）；茅台 fixture=CNY 原生「元」量级（验 ÷1e8）。
"""
import math
import re
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"
sys.path.insert(0, str(SCRIPTS))
import g3_valuation as g3v  # noqa: E402  （路径注入后导入）

# ── fixture：腾讯（00700.HK）HKD 折算口径年报行（真实取值，仅供 ROC 比率） ──
TENCENT_INCOME = [
    {"_date": "2015-12-31", "OperatingProfit": "48493638105.33"},
    {"_date": "2016-12-31", "OperatingProfit": "62734905307.33"},
    {"_date": "2017-12-31", "OperatingProfit": "108028376514.08"},
    {"_date": "2018-12-31", "OperatingProfit": "111444875357.12"},
    {"_date": "2019-12-31", "OperatingProfit": "132503516337.82"},
    {"_date": "2020-12-31", "OperatingProfit": "218902381721.02"},
    {"_date": "2021-12-31", "OperatingProfit": "332216243607.60"},
    {"_date": "2022-12-31", "OperatingProfit": "263868706789.10"},
    {"_date": "2023-12-31", "OperatingProfit": "176639227475.94"},
    {"_date": "2024-12-31", "OperatingProfit": "224719234509.04"},
    {"_date": "2025-12-31", "OperatingProfit": "267445361053.14"},
]
TENCENT_BALANCE = [
    {"_date": "2015-12-31", "TotalEquity": "145742319459.00", "LongTermLoan": "15424097068.38"},
    {"_date": "2016-12-31", "TotalEquity": "208211199971.029984", "LongTermLoan": "64335781769.01"},
    {"_date": "2017-12-31", "TotalEquity": "331486644076.72", "LongTermLoan": "98209137577.76"},
    {"_date": "2018-12-31", "TotalEquity": "406536178071.580032", "LongTermLoan": "99791143357.78"},
    {"_date": "2019-12-31", "TotalEquity": "545696487356.72", "LongTermLoan": "116386835921.21"},
    {"_date": "2020-12-31", "TotalEquity": "924436816607.779968", "LongTermLoan": "133245806206.70"},
    {"_date": "2021-12-31", "TotalEquity": "1072276177222.140032", "LongTermLoan": "167485323373.28"},
    {"_date": "2022-12-31", "TotalEquity": "876397952520.999936", "LongTermLoan": "183223437259.80"},
    {"_date": "2023-12-31", "TotalEquity": "964093712285.609984", "LongTermLoan": "171943899609.390016"},
    {"_date": "2024-12-31", "TotalEquity": "1138067469676.159872", "LongTermLoan": "158223186846.16"},
    {"_date": "2025-12-31", "TotalEquity": "1374045077518.050048", "LongTermLoan": "230695732098.929984"},
]
# ── fixture：贵州茅台（600519）CNY 原生序列，字段单位=元（金额按真实量级构造） ──
MAOTAI_BALANCE = [
    {"_date": "2015-12-31", "EBIT": "21932814890.25", "SEWithoutMI": "63925978438.99", "InterestBearDebt": "5967622299.13"},
    {"_date": "2016-12-31", "EBIT": "23923918732.72", "SEWithoutMI": "72894137783.25", "InterestBearDebt": "10778818332.13"},
    {"_date": "2017-12-31", "EBIT": "38680265720.66", "SEWithoutMI": "91451522828.96", "InterestBearDebt": "10462613754.14"},
    {"_date": "2018-12-31", "EBIT": "50813192623.75", "SEWithoutMI": "113067871670.97", "InterestBearDebt": "11515782337.20"},
    {"_date": "2019-12-31", "EBIT": "58761884591.98", "SEWithoutMI": "136010349875.11", "InterestBearDebt": "11048756010.02"},
    {"_date": "2020-12-31", "EBIT": "65918244257.79", "SEWithoutMI": "161322735087.56", "InterestBearDebt": "14778141314.81"},
    {"_date": "2021-12-31", "EBIT": "73596983350.50", "SEWithoutMI": "189539368797.290016", "InterestBearDebt": "22164361733.93"},
    {"_date": "2022-12-31", "EBIT": "86238090649.31", "SEWithoutMI": "197480041239.46", "InterestBearDebt": "13317842453.49"},
    {"_date": "2023-12-31", "EBIT": "101732876397.18", "SEWithoutMI": "215668571607.429984", "InterestBearDebt": "12358184023.47"},
    {"_date": "2024-12-31", "EBIT": "118176061555.37", "SEWithoutMI": "233105984399.470016", "InterestBearDebt": "23528716348.93"},
    {"_date": "2025-12-31", "EBIT": "113941008312.77", "SEWithoutMI": "244637811032.18", "InterestBearDebt": "18272094956.12"},
]

# 腾讯：TASK.md §CLI 示例参数集（差额两处见 tests 注释：E₀ 必须人工传 RMB 亿、汇率口径取 HKD→CNY）
TENCENT_ARGV = [
    "--bundle", "fixture.json", "--code", "00700.HK", "--market", "hk", "--shares", "90.92", "--price", "383.6",
    "--equity-parent", "11541.5", "--goodwill", "1466", "--cash-net", "582",
    "--inv-listed-fv", "6727", "--inv-unlisted-bv", "3631",
    "--tax-rate", "0.1711", "--wacc", "0.085", "--g", "0.03", "--e0-mode", "auto",
    "--e0-pre", "2383.83",          # 年报 經營盈利 241,562 百万 − 其他收益 3,177 百万（RMB 亿）
    "--fx-to-cny", "0.8482",        # 1 港元 = 0.8482 元人民币
]
MAOTAI_ARGV = [
    "--bundle", "fixture.json", "--code", "600519", "--market", "cn", "--shares", "12.56", "--price", "1392.05",
    "--equity-parent", "2446", "--goodwill", "0", "--cash-net", "517",
    "--inv-listed-fv", "0", "--inv-unlisted-bv", "0", "--tax-rate", "0.25",
    "--e0-mode", "median",         # 2025 首次下滑（1182→1139）→ 5 年中位
]

# 旧 westock 字段名 → 标准名（standard-fields.json）+ 所属表的累计口径
FIELD_MAP = {
    "OperatingProfit": ("operating_profit", True), "EBIT": ("operating_profit", True),
    "SEWithoutMI": ("parent_equity", False), "TotalEquity": ("total_equity", False),
    "InterestBearDebt": ("interest_bearing_debt", False), "LongTermLoan": ("long_term_debt", False),
}


def _bundle(income, balance, ccy="CNY", market="cn", code="x"):
    """旧 westock 行 fixture → 数据包 bundle.json 形态（FY 期间键、unit=币种基本单位、L2 来源）。"""
    fields = {}
    for rows in (income, balance):
        for r in rows:
            for k, (name, cumulative) in FIELD_MAP.items():
                if r.get(k) in (None, ""):
                    continue
                f = fields.setdefault(name, {"unit": ccy, "cumulative": cumulative, "values": {}})
                f["values"][f"{r['_date'][:4]}FY"] = {"value": float(r[k]), "source": {"tier": "L2", "provider": "fixture"}}
    return {"schema_version": "1.0",
            "meta": {"company": "fixture", "code": code, "market": market, "currency": ccy,
                     "data_through": "2025FY", "as_of": "2025-12-31"},
            "fields": fields, "market_series": {}, "issues": []}


def tencent_bundle(**kw):
    return _bundle(TENCENT_INCOME, TENCENT_BALANCE, "HKD", market="hk", code="hk00700", **kw)


def maotai_bundle():
    return _bundle([], MAOTAI_BALANCE, "CNY", market="cn", code="sh600519")


@pytest.fixture()
def offline(monkeypatch):
    """禁网 / 禁真实取数：bundle 由用例注入（默认腾讯），现价一律炸掉（证明没被偷偷调用）。"""
    def no_quote(bundle):
        raise AssertionError("测试不应调用 fetch_quote：请显式传 --price")

    monkeypatch.setattr(g3v, "fetch_quote", no_quote)
    monkeypatch.setattr(g3v, "load_bundle", lambda p: tencent_bundle())
    return monkeypatch


def _per_share(out, market):
    pat = r"每股 [\d.]+ 元人民币 = ([\d.]+) 港元" if market == "hk" else r"每股 ([\d.]+) 元 ｜ 现价"
    m = re.search(pat, out)
    assert m, out
    return float(m.group(1))


# ─────────────────────────── 回归用例 ───────────────────────────
def test_tencent_main_bucket_and_implied_g(offline, capsys):
    """腾讯回归：主档 488±2 港元；现价低于 G3 值 → 隐含 g 低于 3% 假设。"""
    offline.setattr(g3v, "load_bundle", lambda p: tencent_bundle())
    assert g3v.main(TENCENT_ARGV) == 0
    out = capsys.readouterr().out
    assert abs(_per_share(out, "hk") - 488.0) <= 2.0, out
    gi = float(re.search(r"隐含永续 g ≈ ([-.\d]+)%", out).group(1))
    # TASK 原写「0–3%」，实为按未换算的港元价格当人民币算市值才成立；正确口径（汇率换算）下现价
    # 低于 EPV+NFA 底座 → 隐含 g 为负。这里断言的是口径正确后的经济含义，区间取二分下界内。
    assert -10.0 < gi < 3.0, out
    assert "ROC 10 年窗 2015→2025: 15.17%" in out, out
    assert "数据源=数据包(L2)" in out and "invest_data" not in out, out


def test_maotai_median_main_bucket(offline, capsys):
    """茅台回归：E₀ 取 5 年中位 → 主档 990±2 元；元→亿换算生效（1017 亿，不是 101732876397）。"""
    offline.setattr(g3v, "load_bundle", lambda p: maotai_bundle())
    assert g3v.main(MAOTAI_ARGV) == 0
    out = capsys.readouterr().out
    assert abs(_per_share(out, "cn") - 990.0) <= 2.0, out
    assert "10 年窗 2015→2025: 47.67%" in out, out
    assert "E₀ = 1017 × (1 − 25.00%) = 763 亿" in out, out


# ─────────────────────────── 单测 ───────────────────────────
def test_yuan_to_yi_conversion():
    """元→亿：数据包基本单位是元，EBIT 中位必须落 1017 亿量级（÷1e8 一次，不多不少）。"""
    series = g3v.build_series(maotai_bundle(), "cn")
    st = g3v.e0_stats(series, "cn")
    assert math.isclose(st["median"], 101732876397.18 / 1e8, rel_tol=1e-12)
    assert [round(v) for v in st["vals"]] == [736, 862, 1017, 1182, 1139]
    assert st["declining"] is True          # 2025 首次下滑 → auto 应选中位口径


def test_build_series_standard_names_and_debt_fallback():
    """全资本用标准字段名；港股缺 long_term_debt 时回退 interest_bearing_debt（同值），ROC 不变。"""
    b = tencent_bundle()
    assert set(b["fields"]) == {"operating_profit", "total_equity", "long_term_debt"}
    ref = g3v.roc_window(g3v.build_series(b, "hk"), 10)["roc"]
    for v in b["fields"]["long_term_debt"]["values"].values():
        v["value"] = None
    b["fields"]["interest_bearing_debt"] = {"unit": "HKD", "cumulative": False, "values": {
        f"{y}FY": {"value": float(r["LongTermLoan"]), "source": {"tier": "L2", "provider": "fixture"}}
        for y, r in zip(range(2015, 2026), TENCENT_BALANCE)}}
    got = g3v.roc_window(g3v.build_series(b, "hk"), 10)["roc"]
    assert math.isclose(ref, got, rel_tol=1e-12) and round(got * 100, 2) == 15.17


def test_ratio_monotone_in_g():
    """ratio 对 g 单调递增（ROC>WACC 时；二分反解的前提）。"""
    roc, wacc = 0.15, 0.085
    gs = [-0.08 + 0.005 * i for i in range(33)]      # −8% … +8%（< WACC）
    rs = [g3v.gv_ratio(roc, g, wacc) for g in gs]
    assert all(b > a for a, b in zip(rs, rs[1:])), rs


def test_gv_non_positive_when_roc_le_wacc():
    """ROC≤WACC → GV≤0（框架诚实给负值）；ROC=WACC 时恰好 0；ROC 为负 → 成长层不可算。"""
    epv, nfa = 1000.0, 100.0
    below = g3v.g3(0.0, epv, nfa, g3v.gv_ratio(0.06, 0.03, 0.085))
    assert below["gv"] < 0
    equal = g3v.g3(0.0, epv, nfa, g3v.gv_ratio(0.085, 0.03, 0.085))
    assert math.isclose(equal["gv"], 0.0, abs_tol=1e-9)
    above = g3v.g3(0.0, epv, nfa, g3v.gv_ratio(0.20, 0.03, 0.085))
    assert above["gv"] > 0
    assert g3v.gv_ratio(-0.02, 0.03, 0.085) is None      # 负增量回报 → 成长层置 0
    # 成长层最多扣掉整个 EPV（ratio 下限 0）
    assert g3v.g3(0.0, epv, nfa, g3v.gv_ratio(0.001, 0.03, 0.085))["gv"] == -epv


def test_implied_g_bisection_roundtrip():
    """隐含 g 二分：用已知 g 造市值，反解应回到该 g；市值低于可解区间下界 → None。"""
    av, epv, nfa, roc, wacc, g0 = 200.0, 1200.0, 300.0, 0.18, 0.09, 0.03
    mcap = g3v.g3(av, epv, nfa, g3v.gv_ratio(roc, g0, wacc))["v"]
    got = g3v.implied_g(av, epv, nfa, roc, wacc, mcap)
    assert got is not None and math.isclose(got, g0, abs_tol=1e-6)
    assert g3v.implied_g(av, epv, nfa, roc, wacc, 1.0) is None


def test_missing_params_exit_2(offline, capsys):
    """缺人工口径参数 → exit 2 + 打印缺参数清单与年报取数提示（禁默认值硬算）。"""
    assert g3v.main(["--code", "600519", "--shares", "12.56"]) == 2
    out = capsys.readouterr().out
    assert "--equity-parent" in out and "年报" in out and "--tax-rate" in out and "--bundle" in out


def test_hk_requires_e0_and_fx(offline, capsys):
    """港股：E₀ 绝对值与汇率必须人工传（报表本位币与行情币种不同，禁止当 RMB 用）。"""
    argv = [a for a in TENCENT_ARGV if a not in ("--e0-pre", "2383.83", "--fx-to-cny", "0.8482")]
    assert g3v.main(argv) == 2
    out = capsys.readouterr().out
    assert "--e0-pre" in out and "--fx-to-cny" in out


def test_hk_fx_reciprocal_rejected(offline, capsys):
    """汇率口径护栏：传人民币→港元的倒数（1.1683）→ exit 2 + 提示改传倒数，不静默出错值。"""
    argv = list(TENCENT_ARGV)
    argv[argv.index("--fx-to-cny") + 1] = "1.1683"
    assert g3v.main(argv) == 2
    assert "倒数" in capsys.readouterr().out


def test_auto_price_from_quote(offline, capsys):
    """不传 --price → 走包内 close（这里 mock），输出标注自动来源。"""
    offline.setattr(g3v, "load_bundle", lambda p: maotai_bundle())
    offline.setattr(g3v, "fetch_quote", lambda b: (1392.05, "2026-10-30"))
    argv = [a for a in MAOTAI_ARGV if a not in ("--price", "1392.05")]
    assert g3v.main(argv) == 0
    assert "自动 quote（2026-10-30 收盘）" in capsys.readouterr().out


def test_cli_help_runs_without_pipeline():
    """脚本可直接 `python g3_valuation.py --help`（无取数、无副作用）。"""
    p = subprocess.run([sys.executable, str(SCRIPTS / "g3_valuation.py"), "--help"],
                       capture_output=True, text=True)
    assert p.returncode == 0 and "--e0-pre" in p.stdout and "--bundle" in p.stdout


# ─────────────────────────── 示例包闭环 ───────────────────────────
def test_sample_bundle_shares_and_price_come_from_bundle(capsys):
    """示例包：不传 --shares / --price 也能跑——股本取 total_shares（亿股）、现价取 close @ as_of。"""
    argv = ["--bundle", str(SAMPLE_BUNDLE), "--equity-parent", "130", "--goodwill", "0", "--cash-net", "30",
            "--inv-listed-fv", "0", "--inv-unlisted-bv", "0", "--tax-rate", "0.25"]
    assert g3v.main(argv) == 0
    out = capsys.readouterr().out
    assert "自动 quote（2026-09-30 收盘）" in out and "ROC 10 年窗 2016→2025" in out, out
    assert re.search(r"每股 [\d.]+ 元 ｜ 现价 28\.16", out), out


def test_g3_capital_requires_both_equity_and_debt_and_cli_math_guards(tmp_path):
    """_capital 缺 debt 必须返 None；fx=0 / wacc<=g / shares=0 均退出 2；python -O 下缺 --e0-pre 仍退出 2。"""
    import json
    assert g3v._capital({"parent_equity": 100.0}, "cn") is None

    base = ["--bundle", str(SAMPLE_BUNDLE), "--equity-parent", "130", "--goodwill", "0", "--cash-net", "30",
            "--inv-listed-fv", "0", "--inv-unlisted-bv", "0", "--tax-rate", "0.25"]
    assert g3v.main(base + ["--fx-to-cny", "0"]) == 2
    assert g3v.main(base + ["--wacc", "0.03", "--g", "0.04"]) == 2
    assert g3v.main(base + ["--shares", "0"]) == 2

    hk = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    hk["meta"]["market"] = "hk"
    hk["meta"]["code"] = "00700.HK"
    hk["meta"]["quote_currency"] = "HKD"
    hk_path = tmp_path / "hk_no_e0.json"
    hk_path.write_text(json.dumps(hk), encoding="utf-8")
    p = subprocess.run(
        [sys.executable, "-O", str(SCRIPTS / "g3_valuation.py"),
         "--bundle", str(hk_path), "--price", "400", "--shares", "90",
         "--fx-to-cny", "0.92", "--equity-parent", "9000", "--goodwill", "0",
         "--cash-net", "1000", "--inv-listed-fv", "500", "--inv-unlisted-bv", "200", "--tax-rate", "0.18"],
        capture_output=True, text=True,
    )
    assert p.returncode == 2, p.stdout + p.stderr
    assert "AssertionError" not in p.stderr

