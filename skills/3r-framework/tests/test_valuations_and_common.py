"""离线回归：_common 数据包底座、dcf_scenario 升级、g3 非自然年、固化计算器吃示例包、硬编码扫描、校验闭环。

全部离线：不调任何数据源、不打线上接口、不写生产目录。
先红后绿：本文件先于实现落地，用于锁定行为契约。路径一律基于 Path(__file__) 相对定位（不依赖外部仓库）。
"""
import json
import os
import re
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SHARED = SKILL_DIR.parent / "invest-shared"
SCRIPTS = SKILL_DIR / "scripts"
CHARTS = SKILL_DIR / "templates" / "charts"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"
REQUIREMENTS = SKILL_DIR / "data-requirements.md"
VALIDATE = SHARED / "scripts" / "validate_bundle.py"

sys.path.insert(0, str(SCRIPTS))
import _common  # noqa: E402
import annual_cf_extract  # noqa: E402
import dcf_scenario  # noqa: E402
import gold_content  # noqa: E402
import g3_valuation as g3v  # noqa: E402


def run(script, *args, cwd=None):
    return subprocess.run([sys.executable, str(script), *map(str, args)],
                          capture_output=True, text=True, cwd=str(cwd) if cwd else None)


def out_of(script, *args):
    p = run(script, *args)
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


# ─────────────────────────── _common：路径与年报识别 ───────────────────────────

def test_common_shared_scripts_path_is_relative():
    """基础层脚本目录从 __file__ 推导（缺省 ../invest-shared/scripts），不含主仓绝对路径；bundle_io 可导入。"""
    assert _common.SKILL_DIR == SKILL_DIR
    assert _common.SHARED_SCRIPTS == SHARED / "scripts" and _common.SHARED_SCRIPTS.exists()
    src = (SCRIPTS / "_common.py").read_text(encoding="utf-8")
    assert "/Users/Shared/workspace/yapex-skills" not in src and "PIPE_CLI" not in src
    assert "INVEST_SHARED_HOME" in src  # 依赖位置可配置，不写死
    assert callable(_common.load_bundle) and callable(_common.series)


def test_common_shared_scripts_dir_env_override(tmp_path, monkeypatch):
    """INVEST_SHARED_HOME 优先于同级安装约定；可指向 invest-shared 目录或其 scripts 目录。"""
    fake = tmp_path / "invest-shared"
    (fake / "scripts").mkdir(parents=True)
    (fake / "scripts" / "bundle_io.py").write_text("", encoding="utf-8")
    expected = (fake / "scripts").resolve()
    monkeypatch.setenv("INVEST_SHARED_HOME", str(fake))
    assert _common.shared_scripts_dir() == expected
    monkeypatch.setenv("INVEST_SHARED_HOME", str(fake / "scripts"))
    assert _common.shared_scripts_dir() == expected
    monkeypatch.delenv("INVEST_SHARED_HOME")
    assert _common.shared_scripts_dir() == SHARED / "scripts"


def test_common_import_honors_shared_home_env(tmp_path):
    """子进程按环境变量解析基础层目录（换安装位置不改代码）。"""
    fake = tmp_path / "shared"
    fake.mkdir()
    (fake / "scripts").symlink_to(SHARED / "scripts", target_is_directory=True)
    env = dict(os.environ, INVEST_SHARED_HOME=str(fake))
    proc = subprocess.run(
        [sys.executable, "-c", "import sys;sys.path.insert(0,sys.argv[1]);import _common;print(_common.SHARED_SCRIPTS)",
         str(SCRIPTS)],
        capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stderr
    assert Path(proc.stdout.strip()) == Path(os.path.realpath(fake)) / "scripts"


def test_common_missing_shared_home_reports_clear_error(tmp_path):
    """INVEST_SHARED_HOME 指向不存在的目录：报可读错误，不是裸 ModuleNotFoundError。"""
    env = dict(os.environ, INVEST_SHARED_HOME=str(tmp_path / "nope"))
    proc = subprocess.run(
        [sys.executable, "-c", "import sys;sys.path.insert(0,sys.argv[1]);import _common", str(SCRIPTS)],
        capture_output=True, text=True, env=env)
    assert proc.returncode != 0
    assert "bundle_io.py" in proc.stderr and "INVEST_SHARED_HOME" in proc.stderr


def test_common_fy_latest_pick_value_read_bundle_periods():
    """fy() 取 FY 读数（基本单位，亿由调用者除）；latest() 取 data_through；pick_value 不把缺值当 0。"""
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    npf = _common.fy(b, "parent_net_profit")
    assert sorted(npf) == list(range(2016, 2026)) and npf[2016] == pytest.approx(780.0 * 1e6)
    assert _common.fy(b, "nonexistent") == {}
    period, close = _common.latest(b, "close")
    assert period == "FY2026H1" and close == pytest.approx(28.16)   # 输出期间键统一是财年形式（C14）
    assert _common.latest(b, "nonexistent") == ("FY2026H1", None)
    assert _common.pick_value({"a": None, "b": 2.0}, ["a", "b"]) == ("b", 2.0)
    assert _common.pick_value({"a": None}, ["a", "b"]) == (None, None)


def test_common_by_annual_calendar_year():
    rows = [{"EndDate": "2023-12-31", "v": 1}, {"EndDate": "2024-12-31", "v": 2}]
    d = _common.by_annual(rows)
    assert isinstance(d, OrderedDict)
    assert list(d) == ["2023", "2024"] and d["2024"]["v"] == 2


def test_common_by_annual_non_calendar_fiscal_years():
    """苹果 09-30 / 阿里 03-31 等非自然年：无 12-31 时自动识别期末月日。"""
    apple = [{"EndDate": "2023-09-30", "v": 1}, {"EndDate": "2024-09-30", "v": 2}]
    assert list(_common.by_annual(apple)) == ["2023", "2024"]
    ali = [{"date": "2023-03-31", "v": 1}, {"date": "2024-03-31", "v": 2}]
    assert list(_common.by_annual(ali)) == ["2023", "2024"]
    msft = [{"EndDate": "2023-06-30"}, {"EndDate": "2024-06-30"}]
    assert list(_common.by_annual(msft)) == ["2023", "2024"]


def test_common_by_annual_prefers_1231_then_most_frequent():
    # 有 12-31 时只认 12-31
    mixed = [{"EndDate": "2024-12-31"}, {"EndDate": "2024-09-30"}, {"EndDate": "2023-09-30"}]
    assert list(_common.by_annual(mixed)) == ["2024"]
    # 无 12-31 时取出现频次最高的期末月日
    rows = [{"EndDate": "2024-09-30"}, {"EndDate": "2023-09-30"}, {"EndDate": "2022-06-30"}]
    assert list(_common.by_annual(rows)) == ["2024", "2023"]


def test_common_num_pick():
    assert _common.num(None) == 0.0 and _common.num("") == 0.0 and _common.num("None") == 0.0
    assert _common.num("-") == 0.0 and _common.num("12.5") == 12.5
    assert _common.pick({"A": "1", "B": "2"}, ["X", "A", "B"]) == ("A", 1.0)
    assert _common.pick({}, ["A"]) == (None, None)


def test_gold_content_keeps_compat_symbols():
    """外部仍有 `from gold_content import by_annual, pick, num` 与数据包入口的用法。"""
    for name in ("load_bundle", "fy", "by_annual", "pick", "num"):
        assert hasattr(gold_content, name), name


def test_year_end_close_from_market_series_with_fallback():
    """年末收盘：12-15～12-31 窗内最后一点；当年没有 12 月点（最新年）→ 退到当年最后一个点。"""
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    assert annual_cf_extract.year_end_close(b, "2025") == (24.95, "2025-12-31")
    assert annual_cf_extract.year_end_close(b, "2026") == (28.16, "2026-09-30")
    assert annual_cf_extract.year_end_close(b, "2011") == (None, None)


# ─────────────────────────── dcf_scenario 升级 ───────────────────────────

def test_risk_tier_rate_table():
    # R3: utility=max(rf+4.0pp, 7.5%), core=max(rf+5.0pp, 8.5%), volatile=max(rf+6.0pp, 10.5%)
    assert dcf_scenario.risk_tier_rate("utility", 0.02) == pytest.approx(0.075)
    assert dcf_scenario.risk_tier_rate("core", 0.02) == pytest.approx(0.085)
    assert dcf_scenario.risk_tier_rate("volatile", 0.02) == pytest.approx(0.105)
    # rf 抬升时按 rf+溢价，不封顶
    assert dcf_scenario.risk_tier_rate("utility", 0.05) == pytest.approx(0.090)
    assert dcf_scenario.risk_tier_rate("core", 0.05) == pytest.approx(0.100)
    assert dcf_scenario.risk_tier_rate("volatile", 0.05) == pytest.approx(0.110)


def test_cli_decoupled_buy_zone_and_sensitivity():
    out = out_of(SCRIPTS / "dcf_scenario.py", "820", "--shares", "12.5008", "--certainty", "high")
    # R2+R3: core 默认 r=8.5%（rf=2%）；certainty=high 20%/30%；下沿=min(悲观×0.85, 中性×0.70)=1,113；上沿=中性×0.80=1,272
    assert "[1,113, 1,272]" in out, out
    assert "悲观无折价" in out and "1,399" in out, out
    # r ±1pp 矩阵：7.5%/8.5%/9.5% 三行均出现
    assert "r ±1pp" in out or "r±1pp" in out
    for row in ("7.5%", "8.5%", "9.5%"):
        assert row in out, out


def test_cli_risk_tier_automatic_and_override():
    base = out_of(SCRIPTS / "dcf_scenario.py", "820", "--risk-tier", "utility")
    assert "7.5%" in base, base
    core = out_of(SCRIPTS / "dcf_scenario.py", "820", "--risk-tier", "core")
    assert "8.5%" in core, core
    vol = out_of(SCRIPTS / "dcf_scenario.py", "820", "--risk-tier", "volatile")
    assert "10.5%" in vol, vol
    override = out_of(SCRIPTS / "dcf_scenario.py", "820", "--risk-tier", "volatile", "--r", "0.08")
    assert "8.0%" in override, override


def test_cli_g3_normal_caps_band():
    out = out_of(SCRIPTS / "dcf_scenario.py", "820", "--shares", "12.5008", "--certainty", "high",
                 "--g3", "1200")
    assert "[1,113, 1,200]" in out, out
    assert "谁低以谁为准" in out, out


def test_cli_g3_blindspot_only_mentions_base():
    out = out_of(SCRIPTS / "dcf_scenario.py", "820", "--shares", "12.5008", "--certainty", "high",
                 "--g3", "990", "--g3-blindspot")
    assert "[1,113, 1,272]" in out, out          # 区间维持 DCF，不被 G3 压低
    assert "G3 极端防守底座" in out and "轻资产提价盲区" in out, out


def test_cli_price_payout_irr_and_dual_sell_lines():
    out = out_of(SCRIPTS / "dcf_scenario.py", "820", "--shares", "12.5008", "--certainty", "high",
                 "--price", "1392", "--payout", "0.75", "--g3", "990", "--g3-blindspot")
    m = re.search(r"3 年中性预期 IRR[^+\-\d]*([+-]?\d+\.\d)%", out)
    assert m, out
    assert 16.5 <= float(m.group(1)) <= 17.5, out
    assert "换仓警示线" in out and "临界股价" in out, out
    assert "极端泡沫硬卖线" in out and "3,088" in out, out
    assert "距现价" in out, out


def test_cli_markdown_block():
    out = out_of(SCRIPTS / "dcf_scenario.py", "820", "--shares", "12.5008",
                 "--certainty", "high", "--price", "1392", "--payout", "0.75", "--markdown")
    assert "###" in out and "|" in out, out
    assert "| 情景 |" in out or "| 悲观" in out, out
    assert "附录" in out or "估值计算" in out, out


def test_cli_bundle_fills_shares_and_price():
    """--bundle：未显式传 --shares / --price 时从包里取（12.5 亿股、close 28.16），不让模型手抄。"""
    out = out_of(SCRIPTS / "dcf_scenario.py", "82", "--bundle", SAMPLE_BUNDLE, "--certainty", "high", "--payout", "0.5")
    assert "[111, 127]" in out, out                     # R3 r=8.5% 中性每股 159：上沿 127，下沿 min(119, 111)
    assert "现价 28 元" in out and "3 年中性预期 IRR" in out, out


def test_dcf_dual_ccy_hk_bundle_fx_and_math_guards(tmp_path):
    """双币种港股包取 close(HKD) 须支持且强制 --fx 对齐；r<=g2 拦截；v3+div3<=0 不出复数。"""
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    b["meta"]["market"] = "hk"
    b["meta"]["code"] = "hk00700"
    b["meta"]["currency"] = "CNY"
    b["meta"]["quote_currency"] = "HKD"
    b["fields"]["close"] = {
        "unit": "HKD",
        "cumulative": False,
        "values": {"FY2026H1": {"value": 400.0, "period_end": "2026-06-30", "source": {"tier": "L2", "provider": "x"}}},
    }
    p = tmp_path / "hk_dual.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    bad_no_fx = run(SCRIPTS / "dcf_scenario.py", "82", "--bundle", p)
    assert bad_no_fx.returncode != 0
    assert "--fx" in bad_no_fx.stderr

    ok_with_fx = out_of(SCRIPTS / "dcf_scenario.py", "82", "--bundle", p, "--fx", "0.9", "--certainty", "high")
    assert "3 年中性预期 IRR" in ok_with_fx
    assert "现价 360 元" in ok_with_fx

    # 仅 market_series.close 时同样回退并要求 --fx
    b_ms = json.loads(json.dumps(b))
    b_ms["fields"].pop("close", None)
    b_ms["market_series"]["close"]["unit"] = "HKD_ps"
    b_ms["market_series"]["close"]["currency"] = "HKD"
    p_ms = tmp_path / "hk_dual_ms.json"
    p_ms.write_text(json.dumps(b_ms, ensure_ascii=False), encoding="utf-8")
    assert run(SCRIPTS / "dcf_scenario.py", "82", "--bundle", p_ms).returncode != 0
    assert "3 年中性预期 IRR" in out_of(SCRIPTS / "dcf_scenario.py", "82", "--bundle", p_ms, "--fx", "0.9")

    # r <= g2 rejected cleanly, r=0.04 g2=0.03 doesn't crash on r-1pp sensitivity
    bad_rg = run(SCRIPTS / "dcf_scenario.py", "100", "--r", "0.03", "--g2", "0.03")
    assert bad_rg.returncode != 0
    ok_sens = out_of(SCRIPTS / "dcf_scenario.py", "100", "--r", "0.04", "--g2", "0.03")
    assert "4.0%" in ok_sens and "5.0%" in ok_sens

    # Negative DCF base with price should not crash on complex power in IRR
    res_neg = dcf_scenario.analyze(-10.0, [0.0, 0.0, 0.0], 0.03, 0.10, 5, 10.0, 0.35, 0.20, price=5.0, payout=0.0)
    assert res_neg["irr"] is None


# ─────────────────────────── g3 非自然年 ───────────────────────────

def test_g3_annual_rows_non_calendar():
    rows = [{"_date": "2023-09-30", "v": 1}, {"_date": "2024-09-30", "v": 2}]
    got = g3v.annual_rows(rows)
    assert sorted(got) == [2023, 2024] and got[2024]["v"] == 2
    mixed = [{"_date": "2024-12-31"}, {"_date": "2024-03-31"}, {"_date": "2023-03-31"}]
    assert sorted(g3v.annual_rows(mixed)) == [2024]     # 有 12-31 优先
    freq = [{"_date": "2024-09-30"}, {"_date": "2023-09-30"}, {"_date": "2022-06-30"}]
    assert sorted(g3v.annual_rows(freq)) == [2023, 2024]


# ─────────────────────────── 固化计算器吃示例包 ───────────────────────────

def test_consistency_on_sample_bundle():
    out = out_of(SCRIPTS / "consistency.py", SAMPLE_BUNDLE)
    assert "营收CAGR ≈ 10.4% | 归母净利CAGR ≈ 12.0%" in out, out
    assert "营收下滑年份: 无 | 净利下滑年份: 无" in out, out
    assert out.count("\n20") == 10 and re.search(r"2025 \| +197\.0 \| +\+11\.3% \| +21\.6 \|", out), out   # 十个 FY，A 股营业总收入优先


def test_gold_content_and_shareholder_return_on_sample_bundle(tmp_path):
    out = out_of(SCRIPTS / "gold_content.py", SAMPLE_BUNDLE, "--mv-base", "2016:150")
    for tag in ("--- 3.1 净现比 ---", "--- 3.2 CapEx/净利 ---", "--- 3.3 ROE 双口径", "--- 3.4 增长跑赢 ---",
                "留存$1(FCF主口径): 2.70 元", "[股东总账·回购=分红落袋]", "2025年末收盘(2025-12-31)"):
        assert tag in out, tag
    assert "(代理)" not in out                                       # 包内有 capital_expenditure，不走代理
    out2 = out_of(SCRIPTS / "shareholder_return.py", SAMPLE_BUNDLE)
    assert "十年累计: 回报67亿 / 净利147亿 = 45%" in out2 and "融资净流入年份: 无 ✅" in out2, out2


def test_gold_content_survives_missing_capex(tmp_path):
    """缺 capital_expenditure 且无代理 → 该年 MISSING、不填 0、不崩。"""
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    del b["fields"]["capital_expenditure"], b["fields"]["investing_cash_flow"]
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    out = out_of(SCRIPTS / "gold_content.py", p)
    assert out.count("MISSING") >= 10 and "--- 3.5" in out, out


def test_roiic_on_sample_bundle_grades():
    out = out_of(SCRIPTS / "roiic.py", SAMPLE_BUNDLE, "--mkt1", "1.2")
    assert "分子口径=扣非归母" in out and "判档: **A**" in out, out   # A 股扣非优先；会计 >15% 且市场 ≥1
    half = out_of(SCRIPTS / "roiic.py", SAMPLE_BUNDLE)
    assert "判档: **A(半)**" in half, half                                # 市场口径缺失 → 半档


def test_market_position_with_peer_bundles(tmp_path):
    """2.6：自家 + 同行各一个数据包 → 鱼塘内双份额；Q4 营收 <0 的年报行剔除并标注。"""
    peer = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    peer["meta"]["code"], peer["meta"]["company"] = "sz000001", "同行样本"
    for v in peer["fields"]["operating_revenue"]["values"].values():
        v["value"] = v["value"] * 0.6
    peer["fields"]["operating_revenue"]["values"]["2024Q3"] = {"value": 99999.0, "source": {"tier": "L2", "provider": "x"}}
    peer["fields"]["parent_net_profit"]["values"]["2024Q3"] = {"value": 1.0, "source": {"tier": "L2", "provider": "x"}}
    pp = tmp_path / "peer.json"
    pp.write_text(json.dumps(peer, ensure_ascii=False), encoding="utf-8")
    out = out_of(SCRIPTS / "market_position.py", SAMPLE_BUNDLE, "--peers", pp, "--names", "样本,同行")
    assert "鱼塘定义：样本 + 对手集 同行" in out and "=== 双份额序列 ===" in out, out
    assert "2024年报Q4营收为负" in out and "[冲突待核]" in out, out
    assert "\n2024 " not in out and "前半 2016-2019" in out and "trend: 利润份额" in out, out   # 冲突年份不进共同窗


def test_market_position_restated_file_from_packet(tmp_path):
    """2.6：追溯重述登记可由随包材料传入（--restated-file），不依赖内置知识库。"""
    self_doc = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    self_doc["fields"]["operating_revenue"]["values"]["2024Q3"] = {
        "value": 99999.0, "source": {"tier": "L2", "provider": "x"}}
    self_doc["fields"]["parent_net_profit"]["values"]["2024Q3"] = {
        "value": 1.0, "source": {"tier": "L2", "provider": "x"}}
    peer = json.loads(json.dumps(self_doc, ensure_ascii=False))
    peer["meta"]["code"], peer["meta"]["company"] = "sz000001", "同行样本"
    bp, pp = tmp_path / "self.json", tmp_path / "peer.json"
    bp.write_text(json.dumps(self_doc, ensure_ascii=False), encoding="utf-8")
    pp.write_text(json.dumps(peer, ensure_ascii=False), encoding="utf-8")
    restated = tmp_path / "restated.json"
    restated.write_text(json.dumps({"sz000000|2024": "会计差错更正，年报为准"}, ensure_ascii=False),
                        encoding="utf-8")

    out = out_of(SCRIPTS / "market_position.py", bp, "--peers", pp, "--restated-file", restated)
    assert "2024 会计差错更正，年报为准" in out, out
    assert "2024年报Q4营收为负" in out, out   # 未登记重述的同行仍按冲突剔除
    assert out.count("2024 会计差错更正，年报为准") == 1, out


def test_buyback_percentile_with_flow_file(tmp_path):
    flows = tmp_path / "flows.json"
    flows.write_text(json.dumps([{"date": "2024-05-10", "amount": 2.0e8, "price": 16.0},
                                 {"date": "2024-11-20", "amount": 1.0e8, "price": 20.0},
                                 {"amount": -1, "price": 1, "date": "2024-01-01"}]), encoding="utf-8")
    out = out_of(SCRIPTS / "buyback_percentile.py", SAMPLE_BUNDLE, "--buyback-file", flows)
    assert "月度 PE 样本 129 个月" in out and "合计回购 3.0 亿" in out, out
    assert "金额加权平均分位" in out and out.count("2024 |") == 1, out
    empty = tmp_path / "empty.json"
    empty.write_text("[]", encoding="utf-8")
    out2 = out_of(SCRIPTS / "buyback_percentile.py", SAMPLE_BUNDLE, "--buyback-file", empty)
    assert "区间内无回购数据" in out2 and "不可判卷 ≠ 负面" in out2, out2


def test_pe_percentile_bundle_and_charts_modes(capsys):
    out = out_of(SCRIPTS / "pe_percentile.py", SAMPLE_BUNDLE)
    assert "n=129" in out and "分位 61.2%" in out and "market_series.pe_ttm（月度）" in out, out
    case = SKILL_DIR / "cases" / "hk00700-3r-2026h1" / "charts.json"
    out2 = out_of(SCRIPTS / "pe_percentile.py", case, "chart_pe.png")
    assert "序列: chart_pe.png series#0" in out2, out2


def test_pe_percentile_null_points_and_method_label(tmp_path):
    """契约 §4c：null 点不参与分位（输出有效/总点数）；非 contract 口径须标 `PE口径=` 并并列契约对照值。"""
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    pe = b["market_series"]["pe_ttm"]
    first = sorted(pe["values"])[0]
    pe["values"][first] = None                      # 一个 null 点：不计入分位
    pe["method"] = "price_over_ttm_eps"             # 非契约口径
    pe["note"] = "测试用：close ÷ TTM EPS，股本口径与契约不同"
    p = tmp_path / "pe_null.bundle.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    out = out_of(SCRIPTS / "pe_percentile.py", p)
    assert "有效 128 / 总 129" in out and "null 1" in out, out
    assert "PE口径=price_over_ttm_eps" in out and "n=128" in out, out
    assert re.search(r"契约口径对照（close × 期末已发行股本 ÷ TTM 归母）= \d+\.\d+", out), out
    assert "Δ " in out, out
    # 契约口径（method=contract）不应再打印对照行（自己就是对照）
    ok = out_of(SCRIPTS / "pe_percentile.py", SAMPLE_BUNDLE)
    assert "PE口径=contract" in ok and "契约口径对照" not in ok, ok


def test_pe_percentile_contract_reference_unavailable_is_stated(tmp_path):
    """包内算不出契约口径（缺 total_shares）→ 明写「不可算（原因）」，不静默省略、不瞎补数。"""
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    b["market_series"]["pe_ttm"]["method"] = "adjusted"
    b["market_series"]["pe_ttm"]["note"] = "测试用：剔一次性"
    del b["fields"]["total_shares"]
    p = tmp_path / "pe_no_shares.bundle.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    out = out_of(SCRIPTS / "pe_percentile.py", p)
    assert "PE口径=adjusted" in out, out
    assert "契约口径对照: 不可算" in out and "total_shares" in out, out


def test_build_pe_series_from_bundle(tmp_path):
    charts = tmp_path / "charts.json"
    charts.write_text(json.dumps({"charts": [{"file": "chart_x.png", "kind": "bar", "title": "t", "x": ["a"], "y": [1]}]}), encoding="utf-8")
    p = run(CHARTS / "build_pe_series.py", SAMPLE_BUNDLE, "--merge", charts, "--title", "论点")
    assert p.returncode == 0, p.stderr
    r = json.loads(p.stdout)
    assert r["symbol"] == "sz000000" and len(r["rows"]) == 129 and r["stats"]["samples"] == 129
    assert r["stats"]["percentile"] == 61.2 and r["stats"]["median"] == 14.27
    cfg = json.loads(charts.read_text(encoding="utf-8"))
    kinds = [c["kind"] for c in cfg["charts"]]
    assert kinds == ["bar", "pe"] and cfg["charts"][1]["title"] == "论点" and len(cfg["charts"][1]["series"][0]["values"]) == 129
    no_pe = tmp_path / "nope.json"
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    del b["market_series"]["pe_ttm"]
    no_pe.write_text(json.dumps(b), encoding="utf-8")
    q = run(CHARTS / "build_pe_series.py", no_pe)
    assert q.returncode != 0 and "pe_ttm" in q.stderr + q.stdout


def test_buyback_and_pe_series_print_pe_method(tmp_path):
    """C12：两脚本都要打印 `PE口径=<method>`；非 contract 时并列「不可直接比较」。"""
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    b["market_series"]["pe_ttm"]["method"] = "price_over_ttm_eps"
    b["market_series"]["pe_ttm"]["note"] = "测试用：close ÷ TTM EPS"
    p = tmp_path / "pe_method.bundle.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    flows = tmp_path / "flows.json"
    flows.write_text(json.dumps([{"date": "2024-05-10", "amount": 2.0e8, "price": 16.0}]), encoding="utf-8")

    out = out_of(SCRIPTS / "buyback_percentile.py", p, "--buyback-file", flows)
    assert "PE口径=price_over_ttm_eps" in out and "不可直接比较" in out, out

    proc = run(CHARTS / "build_pe_series.py", p)
    assert proc.returncode == 0, proc.stderr
    assert "PE口径=price_over_ttm_eps" in proc.stderr and "不可直接比较" in proc.stderr, proc.stderr
    assert json.loads(proc.stdout)["stats"]["pe_method"] == "price_over_ttm_eps"

    # 契约口径：只打 PE口径=contract，不出现「不可直接比较」
    out_ok = out_of(SCRIPTS / "buyback_percentile.py", SAMPLE_BUNDLE, "--buyback-file", flows)
    assert "PE口径=contract" in out_ok and "不可直接比较" not in out_ok, out_ok
    proc_ok = run(CHARTS / "build_pe_series.py", SAMPLE_BUNDLE)
    assert "PE口径=contract" in proc_ok.stderr and "不可直接比较" not in proc_ok.stderr, proc_ok.stderr
    assert json.loads(proc_ok.stdout)["stats"]["pe_method"] == "contract"


def test_render_charts_offline_smoke(tmp_path):
    """可选离线出图：Agg 后端渲染到 tmp_path，生成非空 PNG（案例 charts.json + 最小 bar 图）。"""
    pytest.importorskip("matplotlib")
    out_dir = tmp_path / "png"
    p = run(CHARTS / "render_charts.py", SKILL_DIR / "cases" / "hk00700-3r-2026h1" / "charts.json", "--out", out_dir)
    assert p.returncode == 0, p.stderr
    made = sorted(out_dir.glob("*.png"))
    assert made and all(f.stat().st_size > 1000 for f in made), made
    mini = tmp_path / "mini.json"
    mini.write_text(json.dumps({"charts": [{"file": "m.png", "kind": "bar", "title": "t", "x": ["a", "b"], "y": [1, -2],
                                             "bar_colors": "auto", "value_fmt": "{:+.0f}"}]}), encoding="utf-8")
    q = run(CHARTS / "render_charts.py", mini, "--out", out_dir)
    assert q.returncode == 0 and (out_dir / "m.png").stat().st_size > 1000, q.stderr


def test_render_charts_declares_cross_platform_cjk_font_fallbacks(tmp_path):
    """render_charts.py 保留 macOS 优先字体并声明 Linux/Docker/Windows CJK 回退，且中文标题可离线渲染。"""
    src = (CHARTS / "render_charts.py").read_text(encoding="utf-8")
    for font_name in ("PingFang SC", "Noto Sans CJK SC", "WenQuanYi Zen Hei", "Microsoft YaHei"):
        assert font_name in src, f"缺少字体回退: {font_name}"
    pytest.importorskip("matplotlib")
    out_dir = tmp_path / "cn_png"
    cn_spec = tmp_path / "cn.json"
    cn_spec.write_text(
        json.dumps(
            {
                "charts": [
                    {
                        "file": "cn_bar.png",
                        "kind": "bar",
                        "title": "归母净利润与自由现金流（亿元）",
                        "x": ["2024", "2025"],
                        "y": [120.5, 145.2],
                        "value_fmt": "{:.1f}",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    proc = run(CHARTS / "render_charts.py", cn_spec, "--out", out_dir)
    assert proc.returncode == 0, proc.stderr
    assert (out_dir / "cn_bar.png").stat().st_size > 1000


# ─────────────────────────── 校验闭环：示例包 + 反向对照 + 指针 + 禁词 ───────────────────────────

def _sample():
    return json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))


def _validate(path):
    return subprocess.run([sys.executable, str(VALIDATE), str(path), "--requirements", str(REQUIREMENTS)],
                          capture_output=True, text=True)


def _requirements():
    return json.loads(re.search(r"```json\s*\n(.*?)```", REQUIREMENTS.read_text(encoding="utf-8"), re.S).group(1))


def _dump(tmp_path, b, name="bundle.json"):
    p = tmp_path / name
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    return p


def test_sample_bundle_passes_requirements():
    proc = _validate(SAMPLE_BUNDLE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "0 ERROR, 0 WARN, 0 缺口" in proc.stdout
    b = _sample()
    assert b["issues"] == []
    req = _requirements()
    market = b["meta"]["market"]
    for i in req["required"]:
        if i.get("markets") and market not in i["markets"]:
            continue
        if "any_of" in i:
            assert any(f in b["fields"] for f in i["any_of"]), i
        else:
            assert i["field"] in b["fields"], i                                               # 必需字段齐全
    known = set(json.loads((SHARED / "standard-fields.json").read_text(encoding="utf-8"))["fields"])
    assert set(b["fields"]) <= known and set(req["optional"]) <= known                       # 只用标准名（比率不进表）
    for item in req["market_series"]:
        ms = b["market_series"][item["metric"]]
        assert ms["freq"] in item["freq"] and len(ms["values"]) >= item["min_points"] and max(ms["values"]) <= b["meta"]["as_of"]
    assert b["fields"]["goodwill"]["values"]["FY2025"]["value"] == 0.0                      # 已核实为 0 写 0.0，不写 null
    assert all(v["value"] is not None for f in b["fields"].values() for v in f["values"].values())
    fy_years = {p for p in b["fields"]["parent_net_profit"]["values"]
                if (_common.period_parts(p) or (0, "", ""))[1] == "FY"}
    assert fy_years == {f"FY{y}" for y in range(2016, 2026)}                                 # 十年 FY 序列（财年键）+ 最新期 2026H1 + 同比基期 2025H1


def test_sample_bundle_without_one_required_field_fails(tmp_path):
    b = _sample()
    del b["fields"]["capital_expenditure"]
    proc = _validate(_dump(tmp_path, b))
    assert proc.returncode == 1
    assert "[ERROR] 缺 capital_expenditure（字段缺失）但 issues 未登记" in proc.stdout


@pytest.mark.parametrize("metric", ["pe_ttm", "close"])
def test_sample_bundle_without_market_series_metric_fails(tmp_path, metric):
    b = _sample()
    del b["market_series"][metric]
    proc = _validate(_dump(tmp_path, b))
    assert proc.returncode == 1
    assert f"[ERROR] 缺 {metric}（序列缺失）但 issues 未登记" in proc.stdout


def test_sample_bundle_registered_gap_still_exits_zero(tmp_path):
    """缺但诚实登记 → exit 0（缺口照样打印），处置交给 data-requirements.md §三。"""
    b = _sample()
    del b["fields"]["buyback_paid"]
    b["issues"].append("缺 buyback_paid：结构化源未提供，年报「購回股份」节待补")
    proc = _validate(_dump(tmp_path, b))
    assert proc.returncode == 0, proc.stdout
    assert "[gap]   buyback_paid@-: 字段缺失" in proc.stdout


def test_check_paths_current_skill_md_has_zero_missing():
    proc = subprocess.run([sys.executable, str(SCRIPTS / "check_paths.py")], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "SUMMARY: OK=" in proc.stdout and "MISS=0" in proc.stdout
    for must in ("data-requirements.md", "references/local-orchestration.md", "adapters/heavy-asset-g3.md",
                 "scripts/pricing_power.py", "scripts/check_paths.py", "templates/charts/render_charts.py",
                 "../invest-shared/scripts/validate_bundle.py"):
        assert f"OK  {must}" in proc.stdout, must


def test_check_paths_collect_paths_handles_bare_and_placeholders():
    mod = subprocess.run([sys.executable, "-c",
                          "import sys; sys.path.insert(0, sys.argv[1]); import check_paths as c; "
                          "print(c.collect_paths(sys.argv[2]))", str(SCRIPTS),
                          "见 scripts/check_paths.py、data-requirements.md、../invest-shared/data-bundle.md、scripts/<x>.py 与 examples/sample-bundle.json"],
                         capture_output=True, text=True)
    assert mod.returncode == 0, mod.stderr
    assert "['../invest-shared/data-bundle.md', 'data-requirements.md', 'examples/sample-bundle.json', 'scripts/check_paths.py']" in mod.stdout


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
    assert "name: 3r-framework" in fm and ver_match and "license: MIT" in fm
    ver = ver_match.group(1)
    changelog = (SKILL_DIR / "references" / "CHANGELOG.md").read_text(encoding="utf-8")
    cl_match = re.search(r"^- \*\*v(\d+\.\d+\.\d+)\*\*", changelog, re.M)
    assert cl_match and cl_match.group(1) == ver
    assert len(re.search(r"description: >\n(.*?)\n---", text, re.S).group(1)) <= 1024
    for must in ("## 三、3R 十项核心清单", "## 四、行业与场景触发插件", "B3", "references/local-orchestration.md", "data-requirements.md"):
        assert must in text, must


# ─────────────────────────── 硬编码扫描 + CLI 可用性 ───────────────────────────

PIPELINE_RE = re.compile(r"data-pipeline|invest_data\.py|yapex-skills|\bfrom providers\b|\bimport providers\b|\bfrom normalize\b|\bimport normalize\b")


def test_no_pipeline_modules_or_main_repo_hardcode_anywhere():
    """scripts/ 与 templates/charts/ 下所有 .py：零旧管线模块名、零主仓绝对路径、零联网模块。"""
    files = sorted(SCRIPTS.glob("*.py")) + sorted(CHARTS.glob("*.py"))
    assert len(files) >= 18
    for f in files:
        src = f.read_text(encoding="utf-8")
        assert not PIPELINE_RE.search(src), f
        assert "/Users/Shared/workspace/yapex-skills" not in src, f
        assert not re.search(r"^\s*import\s+(requests|urllib\.request|http\.client|yaml|tomllib)\b", src, re.M), f
        assert "INVEST_TMP" not in src, f
    for gone in ("us_10k_fetch.py", "us_financials.py", "archive_fingerprint.py"):
        assert not (SCRIPTS / gone).exists(), gone
    assert not (SKILL_DIR / "cases" / "hk00700-3r-2026h1" / "legacy").exists()
    assert not (SKILL_DIR / "templates" / "publish_3r_report.sh").exists()
    assert not (SKILL_DIR / "templates" / "archive").exists()
    assert (CHARTS / "render_charts.py").is_file()


HOME_PATH_RE = re.compile(r"(?:^|[\s(（`\"'=])(?:~/|/Users/|/home/)")


def test_no_hardcoded_home_paths_in_docs_or_scripts():
    """业务侧资产零本机绝对路径：数据/依赖位置一律由调用方传入或配置覆盖。

    历史记录（references/CHANGELOG.md）不在扫描面内；tests/ 自带的反例字符串也不在。
    """
    targets = [SKILL_DIR / "SKILL.md", SKILL_DIR / "data-requirements.md", SKILL_DIR / "cloud-manifest.txt"]
    targets += sorted((SKILL_DIR / "adapters").glob("*.md"))
    targets += sorted((SKILL_DIR / "references").glob("*.md"))
    targets += sorted((SKILL_DIR / "markets").rglob("*.md"))
    targets += sorted(SCRIPTS.glob("*.py")) + sorted(CHARTS.glob("*.py"))
    hits = []
    for f in targets:
        if f.name == "CHANGELOG.md":
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if HOME_PATH_RE.search(line):
                hits.append(f"{f.relative_to(SKILL_DIR)}:{i}: {line.strip()[:120]}")
    assert hits == [], "\n".join(hits)


def test_validate_market_resolves_shared_scripts_via_common():
    """validate_market 不硬编码同级 invest-shared：改用 _common.SHARED_SCRIPTS（可配置）。"""
    src = (SCRIPTS / "validate_market.py").read_text(encoding="utf-8")
    assert "SHARED_SCRIPTS" in src
    assert 'parents[1] / "invest-shared"' not in src
    assert "INVEST_SHARED_HOME" in src


def test_roiic_uses_argparse_help():
    p = run(SCRIPTS / "roiic.py", "--help")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "--xbrl-file" in p.stdout and "--mkt1" in p.stdout


def test_annual_cf_help_runs_offline():
    p = run(SCRIPTS / "annual_cf_extract.py", "--help")
    assert p.returncode == 0 and "--shares-start" in p.stdout


def test_roiic_guards_missing_ic_zero_deduct_and_single_valid_year(tmp_path):
    import roiic
    ic, missing, _ = roiic.ic_of({})
    assert ic is None
    assert "固定资产" in missing

    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    fys = sorted(k for k in b["fields"]["parent_net_profit"]["values"] if k.endswith("FY") or (k.startswith("FY") and len(k) == 6))[-6:]
    # 仅保留最近 6 年，构造只有 1 个 ΔIC>0 的 2年块（len(valid)==1）且某年 deduct_profit==0.0
    dp_vals = {k: {"value": (0.0 if i == 5 else 1e8), "source": {"tier": "L1", "provider": "t"}} for i, k in enumerate(fys)}
    b["fields"]["deduct_profit"] = {"unit": "CNY", "cumulative": True, "values": dp_vals}
    for fn in ("total_equity", "parent_equity", "fixed_assets", "cip", "intangible_assets", "investment_property",
               "accounts_receivable", "notes_receivable", "inventory", "prepayments",
               "accounts_payable", "notes_payable", "contract_liab", "adv_receipts", "cash"):
        if fn in b["fields"]:
            b["fields"][fn]["unit"] = "CNY"
            vals = {}
            for i, k in enumerate(fys):
                if fn in ("total_equity", "parent_equity"):
                    vals[k] = {"value": [500e8, 500e8, 500e8, 500e8, 600e8, 400e8][i], "source": {"tier": "L1", "provider": "t"}}
                else:
                    vals[k] = {"value": 0.0, "source": {"tier": "L1", "provider": "t"}}
            b["fields"][fn]["values"] = vals
    b["fields"]["parent_net_profit"]["unit"] = "CNY"
    b["fields"]["parent_net_profit"]["values"] = {k: {"value": 80e8, "source": {"tier": "L1", "provider": "t"}} for k in fys}
    p = tmp_path / "roiic_single.json"
    p.write_text(json.dumps(b), encoding="utf-8")
    proc = run(SCRIPTS / "roiic.py", str(p))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "扣非归母" in proc.stdout
    yr5 = re.search(r"(\d{4})", fys[5]).group(1)
    assert f"{yr5} |      0.0 |" in proc.stdout


def test_gold_content_and_consistency_handle_negative_end_year_and_div_signs(tmp_path):
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    for fn in ("parent_net_profit", "dividends_paid", "parent_equity", "operating_cash_flow"):
        if fn in b["fields"]:
            vals = b["fields"][fn]["values"]
            # 把示例包原单位统一折到 CNY（若原为 CNY_mn 则先乘 1e6）
            unit = b["fields"][fn].get("unit", "CNY")
            scale = 1e6 if unit.endswith("_mn") else (1e8 if unit.endswith("_yi") else 1.0)
            for c in vals.values():
                if c.get("value") is not None:
                    c["value"] = c["value"] * scale
            b["fields"][fn]["unit"] = "CNY"
    fys = sorted(k for k in b["fields"]["parent_net_profit"]["values"] if k.endswith("FY") or k.startswith("FY") and len(k) == 6)
    last_fy = fys[-1]
    b["fields"]["parent_net_profit"]["values"][last_fy]["value"] = -5e8
    b["fields"]["dividends_paid"]["values"][last_fy]["value"] = -2e8
    for k, cell in b["fields"]["parent_equity"]["values"].items():
        if k == fys[-2]:
            cell["value"] = 0.0
    p = tmp_path / "neg_end.json"
    p.write_text(json.dumps(b), encoding="utf-8")
    p_gold = run(SCRIPTS / "gold_content.py", str(p))
    assert p_gold.returncode == 0, p_gold.stdout + p_gold.stderr
    assert "j" not in p_gold.stdout.lower() or "n/a" in p_gold.stdout.lower()

    p_cons = run(SCRIPTS / "consistency.py", str(p))
    assert p_cons.returncode == 0, p_cons.stdout + p_cons.stderr
    assert "n/a" in p_cons.stdout


def test_shareholder_return_ignores_positive_financing_inflow(tmp_path):
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    b["fields"]["financing_cash_flow"] = {
        "unit": "CNY",
        "cumulative": True,
        "values": {
            "2023FY": {"value": 50e8, "source": {"tier": "L1", "provider": "t"}},   # 融资流入 +50亿，非股东回报
            "2024FY": {"value": -20e8, "source": {"tier": "L1", "provider": "t"}},  # 流出/回报 20亿
        },
    }
    b["fields"]["parent_net_profit"] = {
        "unit": "CNY",
        "cumulative": True,
        "values": {
            "2023FY": {"value": 100e8, "source": {"tier": "L1", "provider": "t"}},
            "2024FY": {"value": 100e8, "source": {"tier": "L1", "provider": "t"}},
        },
    }
    p = tmp_path / "fin_inflow.json"
    p.write_text(json.dumps(b), encoding="utf-8")
    proc = run(SCRIPTS / "shareholder_return.py", str(p))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "回报20亿" in proc.stdout
    assert "回报70亿" not in proc.stdout and "50%" not in proc.stdout


def test_implied_growth_revalue_high_growth_and_guards():
    import implied_growth_revalue as igr
    g_mid = igr.g_two_stage(target=5000.0, ni0=10.0, r=0.10, gtv=0.03, years=10)
    assert g_mid is not None and g_mid > 0.50
    assert igr.pv_two_stage(10.0, g_mid, 0.10, 0.03, 10) == pytest.approx(5000.0, rel=1e-4)
    g = igr.g_two_stage(target=150000.0, ni0=10.0, r=0.10, gtv=0.03, years=10)
    assert g is not None and g > 1.0
    assert igr.pv_two_stage(10.0, g, 0.10, 0.03, 10) == pytest.approx(150000.0, rel=1e-4)
    with pytest.raises(ValueError):
        igr.pv_two_stage(10.0, 0.05, 0.03, 0.03, 10)
    proc = run(SCRIPTS / "implied_growth_revalue.py", "--price", "10", "--shares", "1", "--ni-fwd", "-5")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "n/a" in proc.stdout


def test_buyback_percentile_harmonic_weighted_average_price(tmp_path):
    flows = [
        {"date": "2025-06-03", "amount": 1000.0, "price": 100.0},  # 10 股
        {"date": "2025-06-04", "amount": 1000.0, "price": 50.0},   # 20 股 → 均价 = 2000/30 = 66.67，非 75.00
    ]
    fp = tmp_path / "bb.json"
    fp.write_text(json.dumps(flows), encoding="utf-8")
    proc = run(SCRIPTS / "buyback_percentile.py", str(SAMPLE_BUNDLE), "--buyback-file", str(fp), "--start", "2020-01-01")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "66.67" in proc.stdout
    assert "75.00" not in proc.stdout


def test_txt_extractors_unit_scaling_and_hk_variants(tmp_path):
    """L1 年报 TXT 抽取：兼容 A 股千元+四大所写法、港股 Anta（溢利分配+在建工程+千/百万切换）与 Tencent 分项汇总。"""
    import annual_series_extract as ase
    import consistency

    txt_dir = tmp_path / "cn_midea"
    txt_dir.mkdir()
    (txt_dir / "000333_美的_2025_an.txt").write_text(
        "主要会计数据\n"
        "归属于上市公司股东的净利润（千元）\n"
        "43,945,411\n"
        "38,537,237\n"
        "14.03%\n"
        "2025 年度合并及公司现金流量表\n"
        "(除特别注明外，金额单位为人民币千元)\n"
        "经营活动产生/(使用)的现金流量净额 53,345,930 60,511,572\n"
        "购建固定资产、无形资产和其他长期资产支付的\n"
        "现金 (11,141,889) (7,839,636)\n"
        "现金分红金额（元）（含税）注（1）32,360,630,265\n",
        encoding="utf-8",
    )
    np_map = consistency.annual_np(str(txt_dir))
    assert np_map["2025"] == pytest.approx(439.45411, rel=1e-5)

    cf = annual_cf_extract.extract(str(txt_dir / "000333_美的_2025_an.txt"))
    assert cf["ocf"][0] == pytest.approx(53345.93e6, rel=1e-5)
    assert abs(cf["capex"][0]) == pytest.approx(11141.889e6, rel=1e-5)
    assert cf["div_declared"] == pytest.approx(32360.630265e6, rel=1e-5)

    # HK Anta: 2018 (千元 + 收益 + 溢利分配為 + 在建工程) & 2025 (百萬元 + 收入)
    hk_dir = tmp_path / "hk_anta"
    hk_dir.mkdir()
    (hk_dir / "02020_安踏_2018_an.txt").write_text(
        "綜合損益及其他全面收益表\n"
        "二零一八年 人民幣千元 二零一七年 人民幣千元\n"
        "收益 1 24,100,039 16,692,492\n"
        "溢利分配為：\n"
        "本公司股東 4,102,855 3,087,843\n"
        "綜合現金流量表\n"
        "二零一八年 人民幣千元\n"
        "經營活動產生現金淨額 4,439,710\n"
        "投資活動\n"
        "購買物業、廠房及設備所付款項 (182,066)\n"
        "支付在建工程款項 (280,310)\n"
        "購買無形資產所付款項 (35,864)\n"
        "融資活動\n",
        encoding="utf-8",
    )
    (hk_dir / "02020_安踏_2025_an.txt").write_text(
        "目錄\n綜合損益及其他全面收益表 134\n綜合財務狀況表 136\n綜合現金流量表 139\n"
        "綜合損益及其他全面收益表\n"
        "人民幣百萬元 人民幣百萬元\n"
        "收入 1(a) 80,219 70,826\n"
        "溢利分配為：\n"
        "本公司股東 13,588 15,596\n"
        "綜合現金流量表\n"
        "人民幣百萬元\n"
        "經營活動產生現金淨額 20,996\n"
        "投資活動\n"
        "購買物業、廠房及設備所付款項 (1,208)\n"
        "支付在建工程款項 (1,297)\n"
        "購買無形資產所付款項 (145)\n"
        "融資活動\n",
        encoding="utf-8",
    )
    hk_np = consistency.annual_np(str(hk_dir))
    assert hk_np["2018"] == pytest.approx(41.02855, rel=1e-5)
    assert hk_np["2025"] == pytest.approx(135.88, rel=1e-5)

    hk_root = tmp_path / "hk_root"
    (hk_root / "hk02020").mkdir(parents=True)
    for fn in ("02020_安踏_2018_an.txt", "02020_安踏_2025_an.txt"):
        (hk_root / "hk02020" / fn).write_text((hk_dir / fn).read_text(encoding="utf-8"), encoding="utf-8")
    res = subprocess.run(
        [sys.executable, str(SCRIPTS / "annual_series_extract.py"), "hk02020", "--dir", str(hk_root), "--start", "2018", "--end", "2025"],
        capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr
    assert "MISSING fields" not in res.stdout
    assert "24,100" in res.stdout and "4,440" in res.stdout and "498" in res.stdout
    assert "80,219" in res.stdout and "20,996" in res.stdout and "2,650" in res.stdout

    # Tencent-style sub-line revenue subtotal before 收入成本
    t_txt = (
        "綜合收益表\n附註 人民幣百萬元 人民幣百萬元\n收入\n增值服務 369,281 319,168\n"
        "其他 8,077 7,759\n6 751,766 660,257\n收入成本 7 (329,173)\n"
        "下列人士應佔：\n本公司權益持有人 224,842 194,073\n"
    )
    rev, np_v, scale_mn = ase._extract_hk_income_rev_and_np(t_txt)
    assert rev == pytest.approx(751766.0) and np_v == pytest.approx(224842.0) and scale_mn == 1.0


def test_dcf_scenario_usd_currency_labels_and_decimal_g2(tmp_path):
    """美股 USD 包与 --g2 0.025：输出 `亿 USD` / `USD`（禁 `亿元`）且保留 `2.5%` 小数永续增速。"""
    b = {
        "schema_version": "1.0",
        "meta": {
            "company": "Nike",
            "code": "NKE",
            "market": "us",
            "currency": "USD",
            "quote_currency": "USD",
            "data_through": "FY2027Q1",
            "as_of": "2026-10-02",
        },
        "fields": {
            "total_shares": {
                "unit": "shares",
                "cumulative": False,
                "values": {"FY2027Q1": {"value": 1.48e9, "period_end": "2026-08-31", "source": {"tier": "L1"}}},
            },
            "close": {
                "unit": "USD_ps",
                "cumulative": False,
                "values": {"FY2027Q1": {"value": 60.0, "period_end": "2026-08-31", "source": {"tier": "L2"}}},
            },
        },
        "issues": [],
    }
    p = tmp_path / "nke.json"
    p.write_text(json.dumps(b), encoding="utf-8")

    md = out_of(SCRIPTS / "dcf_scenario.py", "35", "--bundle", p,
                "--g1", "0.02,0.05,0.08", "--g2", "0.025", "--g3", "40", "--payout", "0.60", "--markdown")
    assert "永续 2.5%" in md
    assert "亿 USD" in md and "每股（USD）" in md
    assert "亿元" not in md and " 元" not in md

    txt = out_of(SCRIPTS / "dcf_scenario.py", "35", "--bundle", p,
                 "--g1", "0.02,0.05,0.08", "--g2", "0.025", "--g3", "40", "--payout", "0.60")
    assert "永续 g=2.5%" in txt
    assert "亿 USD" in txt and "USD" in txt
    assert "亿元" not in txt and " 元" not in txt


def test_dcf_scenario_r1_excess_net_cash_addback_and_interest_dedup():
    """R1 超额净现金独立加回：利息去重、保守 85% 折、负值不扣、向后兼容及 CLI 留痕。"""
    base = 456.87
    shares = 53.3231
    price = 111.49
    rf = 0.0183
    g1s = [0.041, 0.071, 0.101]
    g2 = 0.03
    r = 0.10
    years = 5
    payout = 119.65 / base
    excess_gross = 1228.66

    adj = dcf_scenario.compute_excess_net_cash_adjustment(excess_gross, rf=rf, base=base)
    exp_yield = min(max(rf * 0.80, 0.01), 0.045)
    exp_int = excess_gross * exp_yield * 0.75
    exp_op_base = max(base * 0.50, base - exp_int)
    exp_conserv = excess_gross * 0.85

    assert adj["excess_gross"] == pytest.approx(excess_gross, abs=1e-4)
    assert adj["excess_conserv"] == pytest.approx(exp_conserv, abs=1e-4)
    assert adj["cash_yield_pretax"] == pytest.approx(exp_yield, abs=1e-6)
    assert adj["interest_deduction"] == pytest.approx(exp_int, abs=1e-4)
    assert adj["op_base"] == pytest.approx(exp_op_base, abs=1e-4)

    res_nc = dcf_scenario.analyze(
        base=base, g1s=g1s, g2=g2, r=r, years=years, shares=shares,
        deep=0.35, std=0.30, price=price, payout=payout, rf=rf,
        ps_unit="USD", excess_net_cash=excess_gross,
    )
    exp_vals = [dcf_scenario.dcf(exp_op_base, g, g2, r, years) + exp_conserv for g in g1s]
    for got, exp in zip(res_nc["vals"], exp_vals):
        assert got == pytest.approx(exp, abs=1e-4)
    assert res_nc["per"][1] == pytest.approx(exp_vals[1] / shares, abs=1e-4)
    assert res_nc["zone"]["hi"] == pytest.approx(exp_vals[1] * 0.70 / shares, abs=1e-4)
    assert res_nc["zone"]["lo"] == pytest.approx(min(exp_vals[0] * 0.85, exp_vals[1] * 0.65) / shares, abs=1e-4)

    exp_v3 = dcf_scenario.dcf(exp_op_base * (1 + g1s[1]) ** 3, g1s[1], g2, r, years) + exp_conserv
    exp_div3 = sum(exp_op_base * (1 + g1s[1]) ** t * payout for t in (1, 2, 3))
    exp_bubble = min(exp_v3 * 1.5, exp_op_base * 50.0 + exp_conserv) / shares
    assert res_nc["irr"]["v3"] == pytest.approx(exp_v3, abs=1e-4)
    assert res_nc["irr"]["div3"] == pytest.approx(exp_div3, abs=1e-4)
    assert res_nc["irr"]["bubble"] == pytest.approx(exp_bubble, abs=1e-4)
    assert res_nc["net_cash"]["excess_ps"] == pytest.approx(exp_conserv / shares, abs=1e-4)

    for (rr, row) in res_nc["sens"]:
        exp_row = [(dcf_scenario.dcf(exp_op_base, g, g2, rr, years) + exp_conserv) / shares for g in g1s]
        for got_x, exp_x in zip(row, exp_row):
            assert got_x == pytest.approx(exp_x, abs=1e-4)

    # 负值或 0 不扣、与默认完全一致
    res_zero = dcf_scenario.analyze(
        base=base, g1s=g1s, g2=g2, r=r, years=years, shares=shares,
        deep=0.35, std=0.30, price=price, payout=payout, rf=rf, ps_unit="USD",
    )
    res_neg = dcf_scenario.analyze(
        base=base, g1s=g1s, g2=g2, r=r, years=years, shares=shares,
        deep=0.35, std=0.30, price=price, payout=payout, rf=rf, ps_unit="USD",
        excess_net_cash=-100.0,
    )
    assert res_neg["vals"] == res_zero["vals"]
    assert res_neg["zone"] == res_zero["zone"]
    assert res_neg["irr"] == res_zero["irr"]

    # CLI 文本与 Markdown 均含净现金独立加回与利息去重留痕
    txt_out = out_of(
        SCRIPTS / "dcf_scenario.py", str(base), "--shares", str(shares),
        "--g1", "0.041,0.071,0.101", "--g2", "0.03", "--rf", str(rf),
        "--price", str(price), "--payout", f"{payout:.4f}",
        "--currency", "USD", "--excess-net-cash", str(excess_gross),
    )
    assert "超额净现金独立加回" in txt_out
    assert "利息去重" in txt_out
    assert "1,044" in txt_out or "1044" in txt_out

    md_out = out_of(
        SCRIPTS / "dcf_scenario.py", str(base), "--shares", str(shares),
        "--g1", "0.041,0.071,0.101", "--g2", "0.03", "--rf", str(rf),
        "--price", str(price), "--payout", f"{payout:.4f}",
        "--currency", "USD", "--excess-net-cash", str(excess_gross), "--markdown",
    )
    assert "超额净现金独立加回" in md_out
    assert "利息去重" in md_out


def test_dcf_scenario_r2_two_tier_certainty_discounts():
    """R2 双档买入线与 certainty 联动：high=20%/30%、normal=30%/35%，显式 --deep-discount 优先。"""
    assert dcf_scenario.DEEP_DISCOUNT == {"high": 0.30, "normal": 0.35}
    out_high = out_of(SCRIPTS / "dcf_scenario.py", "820", "--shares", "12.5008", "--certainty", "high")
    assert "[1,113, 1,272]" in out_high
    assert "合理建仓线" in out_high and "重仓击球线" in out_high

    out_override = out_of(
        SCRIPTS / "dcf_scenario.py", "820", "--shares", "12.5008",
        "--certainty", "high", "--deep-discount", "0.35",
    )
    assert "[1,033, 1,272]" in out_override

    out_norm = out_of(SCRIPTS / "dcf_scenario.py", "820", "--shares", "12.5008", "--certainty", "normal")
    assert "[1,033, 1,113]" in out_norm

    res = dcf_scenario.analyze(
        base=820.0, g1s=[0.06, 0.09, 0.12], g2=0.03, r=0.10, years=5,
        shares=12.5008, deep=0.30, std=0.20,
    )
    assert res["zone"]["starter_buy_line"] == res["zone"]["hi"]
    assert res["zone"]["heavy_buy_line"] == res["zone"]["lo"]


def test_dcf_scenario_r4_sell_line_total_payout_and_hold_floor():
    """R4 卖出换仓线：总股东回报率口径 + 持有保护下限（high=1.35x / normal=1.25x 中性）。"""
    assert dcf_scenario.SELL_FLOOR_MULT == {"high": 1.35, "normal": 1.25}

    base_kw = dict(
        base=30.0, g1s=[0.02, 0.04, 0.07], g2=0.03, r=0.095,
        years=5, shares=10.0, deep=0.35, std=0.30, rf=0.045, payout=0.0,
    )
    probe = dcf_scenario.analyze(**base_kw, price=50.0, certainty="normal")
    neutral_ps = probe["per"][1]

    res_norm = dcf_scenario.analyze(**base_kw, price=neutral_ps * 1.10, certainty="normal")
    assert res_norm["irr"]["raw_critical"] < neutral_ps
    assert res_norm["irr"]["critical"] == pytest.approx(neutral_ps * 1.25, abs=1e-4)
    assert res_norm["irr"]["sell_line"] == pytest.approx(
        min(res_norm["irr"]["critical"], res_norm["irr"]["bubble"]), abs=1e-4
    )
    assert res_norm["irr"]["triggered"] is False

    res_norm_hit = dcf_scenario.analyze(**base_kw, price=neutral_ps * 1.30, certainty="normal")
    assert res_norm_hit["irr"]["triggered"] is True

    res_high = dcf_scenario.analyze(**base_kw, price=neutral_ps * 1.10, certainty="high")
    assert res_high["irr"]["critical"] == pytest.approx(neutral_ps * 1.35, abs=1e-4)
    assert res_high["irr"]["triggered"] is False

    res_disabled = dcf_scenario.analyze(
        **base_kw, price=neutral_ps * 1.10, certainty="normal", sell_floor_mult=0.0
    )
    assert res_disabled["irr"]["critical"] == pytest.approx(
        res_disabled["irr"]["raw_critical"], abs=1e-6
    )

    px_str = f"{neutral_ps * 1.10:.2f}"
    for extra in ((), ("--markdown",)):
        out = out_of(
            SCRIPTS / "dcf_scenario.py", "30",
            "--shares", "10", "--g1", "0.02,0.04,0.07", "--g2", "0.03",
            "--r", "0.095", "--rf", "0.045", "--payout", "0.0",
            "--price", px_str, "--certainty", "high", *extra,
        )
        assert "总股东回报率" in out, out
        assert "持有保护下限" in out, out
        assert "未触发" in out, out
        assert "已触发" not in out, out


def test_gold_content_falls_back_to_fy_total_shares_when_data_through_missing(tmp_path):
    """data_through（如 FY2026Q3）缺 total_shares 但 FY2025 有值时，--mv-base 仍应正常产出留存$1 与 MOIC。"""
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    fys = sorted(k for k in b["fields"]["parent_net_profit"]["values"] if k.startswith("FY") and len(k) == 6)
    last_fy = fys[-1]
    b["meta"]["data_through"] = "FY2026Q3"
    ts_vals = b["fields"].get("total_shares", {}).get("values", {})
    ts_vals.pop("FY2026Q3", None)
    ts_vals[last_fy] = {"value": 1e9, "source": {"tier": "L1", "provider": "t"}}
    b["fields"]["total_shares"] = {"unit": "shares", "values": ts_vals}
    p = tmp_path / "missing_q3_shares.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    out = out_of(SCRIPTS / "gold_content.py", str(p), "--mv-base", f"{fys[0][2:]}:100")
    assert "跳过市值端计算" not in out
    assert "留存$1(FCF主口径)" in out
    assert "MOIC" in out


def test_v352_capital_allocation_gold_content_buyback_pct_run_check_and_txt_windows(tmp_path):
    """v3.5.2 回归：拆股警告与商誉缺失防 None%/假趋势、零商誉增并购提醒、缺回购提示、--rf 透传、动态 PE 窗、逗号关键词。"""
    import capital_allocation

    # 1) capital_allocation: 4x split warning, missing latest goodwill (no None%, no X->X), proxy M&A zero-gw hint
    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    fys = sorted(k for k in b["fields"]["operating_cash_flow"]["values"] if k.startswith("FY") and len(k) == 6)
    last_fy = fys[-1]
    prev_fy = fys[-2]
    b["fields"]["total_shares"] = {
        "unit": "shares",
        "values": {
            fys[0]: {"value": 1e9, "source": {"tier": "L1", "provider": "t"}},
            prev_fy: {"value": 1e9, "source": {"tier": "L1", "provider": "t"}},
            last_fy: {"value": 4e9, "source": {"tier": "L1", "provider": "t"}},
        },
    }
    b["fields"]["goodwill"] = {
        "unit": "CNY_mn",
        "basis": "current",
        "values": {
            fys[0]: {"value": 5717.0, "source": {"tier": "L1", "provider": "t"}},
            prev_fy: {"value": 5717.0, "source": {"tier": "L1", "provider": "t"}},
        },
    }
    b["fields"]["investing_cash_flow"] = {
        "unit": "CNY_mn",
        "basis": "current",
        "values": {
            prev_fy: {"value": -1000.0, "source": {"tier": "L1", "provider": "t"}},
            last_fy: {"value": -90000.0, "source": {"tier": "L1", "provider": "t"}},
        },
    }
    ledger = capital_allocation.compute_capital_allocation_ledger(b)
    assert ledger["totals"]["shares_split_warning"] is not None
    assert "4.00x" in ledger["totals"]["shares_split_warning"]
    md = capital_allocation.format_ledger_markdown(ledger, "亿 CNY")
    assert "None%" not in md
    assert "57.17→57.17" not in md
    assert "未披露（末期有值" in md
    assert "疑似未复权拆股/合股跳变" in md
    assert "商誉零增，须核是否理财/同业存单" in md

    # 2) gold_content: missing buyback_paid warns while dividends exist
    b_no_bb = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    b_no_bb["fields"].pop("buyback_paid", None)
    p_no_bb = tmp_path / "no_bb.json"
    p_no_bb.write_text(json.dumps(b_no_bb, ensure_ascii=False), encoding="utf-8")
    out_gc = out_of(SCRIPTS / "gold_content.py", str(p_no_bb))
    assert "包内 buyback_paid 缺失" in out_gc

    # 3) run_3r_check --rf 0.042 passes through cleanly
    p_rf = run(SCRIPTS / "run_3r_check.py", str(SAMPLE_BUNDLE), "--skip-validate", "--rf", "0.042")
    assert p_rf.returncode == 0, p_rf.stderr
    assert "康姆斯 15x" in p_rf.stdout

    # 4) buyback_percentile prints actual monthly count (<60 warns 样本不足5年)
    b_short_pe = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    b_short_pe["market_series"]["pe_ttm"]["values"] = {
        f"{2023 + i // 12}-{i % 12 + 1:02d}-28": 15.0 + i * 0.2 for i in range(24)
    }
    p_pe = tmp_path / "short_pe.json"
    p_pe.write_text(json.dumps(b_short_pe, ensure_ascii=False), encoding="utf-8")
    p_bb = tmp_path / "bb.json"
    p_bb.write_text(json.dumps([], ensure_ascii=False), encoding="utf-8")
    out_bp = out_of(SCRIPTS / "buyback_percentile.py", str(p_pe), "--buyback-file", str(p_bb))
    assert "10年月度样本" not in out_bp
    assert "24个月度样本" in out_bp
    assert "样本不足5年" in out_bp

    # 5) txt_table_windows supports comma-separated keywords
    tf = tmp_path / "filing.txt"
    tf.write_text("intro\ncapital expenditure 123\nother\nrepurchase 456\n", encoding="utf-8")
    out_tw = out_of(SCRIPTS / "txt_table_windows.py", str(tf), "--keywords", "capital expenditure,repurchase")
    assert "capital expenditure 123" in out_tw
    assert "repurchase 456" in out_tw


def test_capital_allocation_funding_verdict_distinguishes_cash_drawdown_from_net_borrowing():
    """P1-5 回归：分红+回购略超 FCF 但总债大幅下降且筹资净流出时，不得误判「净举债撑回购」。"""
    import capital_allocation

    def _make_bundle_and_supp(
        *,
        ocf_yi: float,
        cap_yi: float,
        div_yi: float,
        bb_yi: float,
        cff_yi: float,
        debt_start_yi: float,
        debt_end_yi: float,
        net_debt_issued_per_yr_yi: float,
        years_n: int = 10,
    ):
        yrs = list(range(2026 - years_n + 1, 2027))
        fields = {
            name: {"unit": "USD_mn", "values": {}}
            for name in (
                "operating_cash_flow",
                "capital_expenditure",
                "dividends_paid",
                "buyback_paid",
                "financing_cash_flow",
                "interest_bearing_debt",
                "cash_and_equivalents",
            )
        }
        xbrl_sup = {}
        for idx, y in enumerate(yrs):
            pk = f"FY{y}"
            src = {"tier": "L1", "provider": "t"}
            d = debt_start_yi + (debt_end_yi - debt_start_yi) * (idx / max(1, years_n - 1))
            fields["operating_cash_flow"]["values"][pk] = {"value": ocf_yi * 100.0, "source": src}
            fields["capital_expenditure"]["values"][pk] = {"value": cap_yi * 100.0, "source": src}
            fields["dividends_paid"]["values"][pk] = {"value": div_yi * 100.0, "source": src}
            fields["buyback_paid"]["values"][pk] = {"value": bb_yi * 100.0, "source": src}
            fields["financing_cash_flow"]["values"][pk] = {"value": cff_yi * 100.0, "source": src}
            fields["interest_bearing_debt"]["values"][pk] = {"value": d * 100.0, "source": src}
            fields["cash_and_equivalents"]["values"][pk] = {"value": 300.0 * 100.0, "source": src}
            xbrl_sup[pk] = {"unit": "USD_mn", "net_debt_issued": net_debt_issued_per_yr_yi * 100.0}
        b = {"meta": {"market": "us", "currency": "USD"}, "fields": fields}
        return b, xbrl_sup

    # 1) Apple-like: FCF=8957, ret=9150 (gap=-193), debt_delta=-355, net_ext=-513, xbrl net_debt_issued=+0.88
    b_aapl, sup_aapl = _make_bundle_and_supp(
        ocf_yi=1003.2, cap_yi=107.5, div_yi=145.2, bb_yi=769.8,
        cff_yi=-966.3, debt_start_yi=1156.0, debt_end_yi=801.0, net_debt_issued_per_yr_yi=0.088,
    )
    verdict_aapl = capital_allocation.compute_capital_allocation_ledger(b_aapl, xbrl_supplemental=sup_aapl)["totals"]["funding_verdict"]
    assert "动用账面留存现金或投资回笼" in verdict_aapl
    assert "❌" not in verdict_aapl and "净举债" not in verdict_aapl

    # 2) True debt-backed buybacks: FCF=500, ret=700 (gap=-200), debt_delta=+220, net_ext=+210
    b_debt, sup_debt = _make_bundle_and_supp(
        ocf_yi=60.0, cap_yi=10.0, div_yi=10.0, bb_yi=60.0,
        cff_yi=-49.0, debt_start_yi=100.0, debt_end_yi=320.0, net_debt_issued_per_yr_yi=22.0,
    )
    verdict_debt = capital_allocation.compute_capital_allocation_ledger(b_debt, xbrl_supplemental=sup_debt)["totals"]["funding_verdict"]
    assert "❌" in verdict_debt and "净举债" in verdict_debt

    # 3) External equity/financing-backed buybacks: FCF=500, ret=650 (gap=-150), debt_delta=0, net_ext=+120
    b_ext, sup_ext = _make_bundle_and_supp(
        ocf_yi=60.0, cap_yi=10.0, div_yi=15.0, bb_yi=50.0,
        cff_yi=-53.0, debt_start_yi=100.0, debt_end_yi=100.0, net_debt_issued_per_yr_yi=0.0,
    )
    verdict_ext = capital_allocation.compute_capital_allocation_ledger(b_ext, xbrl_supplemental=sup_ext)["totals"]["funding_verdict"]
    assert "❌" in verdict_ext and "外部融资" in verdict_ext





