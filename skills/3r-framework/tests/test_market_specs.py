"""三市场（cn / hk / us）一等公民配置层、validate_market.py 路由校验与脚本市场口径测试。"""
import copy
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
SHARED_SCRIPTS = SKILL_DIR.parent / "invest-shared" / "scripts"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"

for p in (SCRIPTS, SHARED_SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import _common as r3c  # noqa: E402
import g3_valuation as g3v  # noqa: E402
import validate_bundle as vb  # noqa: E402

ms = r3c._market_specs


def _run(script, *args):
    return subprocess.run(
        [sys.executable, str(script), *[str(a) for a in args]],
        capture_output=True,
        text=True,
    )


def _clone_sample(tmp_path, name="bundle.json", market="cn", currency="CNY",
                  drop_fields=(), fiscal_year_end="12-31", keep_fye=True, code=None):
    """基于 sample-bundle.json 构造指定市场的合规数据包。"""
    doc = copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))
    doc["meta"]["market"] = market
    doc["meta"]["currency"] = currency
    if code is not None:
        doc["meta"]["code"] = code
    if keep_fye:
        doc["meta"]["fiscal_year_end"] = fiscal_year_end
    else:
        doc["meta"].pop("fiscal_year_end", None)
    for f in drop_fields:
        doc["fields"].pop(f, None)
    if market == "us" and "sell_expense" in doc["fields"] and "sga_expense" not in doc["fields"]:
        doc["fields"]["sga_expense"] = doc["fields"].pop("sell_expense")
    # 同步所有字段与 market_series 的 unit/currency，保证跨市场校验零币种冲突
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
    return out


# ─────────────────────────── 规格表与需求单完整性 ───────────────────────────
def test_market_specs_completeness_and_requirements_files():
    assert ms.SUPPORTED_MARKETS == ("cn", "hk", "us")
    required_keys = {
        "market", "label", "default_currency",
        "revenue_fields", "revenue_denominator_fields", "profit_fields",
        "g3_main_wacc", "g3_default_grid", "g3_eq_keys", "g3_debt_keys",
        "g3_requires_manual_e0", "g3_requires_fx_to_cny",
        "require_fiscal_year_end", "requirements_relpath",
    }
    for m in ms.SUPPORTED_MARKETS:
        spec = ms.get_market_spec(m)
        assert required_keys.issubset(spec.keys()), m
        assert spec["market"] == m
        req_path = ms.requirements_path_for(m)
        assert req_path.is_file(), req_path
        req = vb.load_requirements(req_path)
        assert req.get("required") and req.get("market_series")
        fields = [item.get("field") for item in req["required"] if "field" in item]
        any_of_groups = [item["any_of"] for item in req["required"] if "any_of" in item]
        sev_map = {
            (item.get("field") or "|".join(item["any_of"])): item.get("severity")
            for item in req["required"]
        }
        assert ["gross_profit", "operating_cost"] in any_of_groups
        assert "accounts_receivable" in fields
        assert sev_map["gross_profit|operating_cost"] == "degraded"
        assert sev_map["accounts_receivable"] == "degraded"
        if m == "cn":
            assert ["contract_liab", "adv_receipts", "deferred_revenue"] in any_of_groups
            assert sev_map["contract_liab|adv_receipts|deferred_revenue"] == "degraded"
            assert "total_revenue" in fields and "deduct_profit" in fields
            assert "sell_expense" in fields and sev_map["sell_expense"] == "degraded"
            assert spec["require_fiscal_year_end"] is False
        else:
            assert ["contract_liab", "deferred_revenue"] in any_of_groups
            assert sev_map["contract_liab|deferred_revenue"] == "degraded"
            assert "deduct_profit" not in fields
            assert ["total_revenue", "operating_revenue"] in any_of_groups
            if m == "hk":
                assert "sell_expense" in fields and sev_map["sell_expense"] == "degraded"
            else:
                assert "sga_expense" in fields and sev_map["sga_expense"] == "degraded"
                assert "sell_expense" not in fields
            assert spec["require_fiscal_year_end"] is (m == "us")


def test_market_specs_helpers():
    assert ms.normalize_market(None) == "cn"
    assert ms.normalize_market("  HK ") == "hk"
    assert ms.normalize_market("", default="us") == "us"
    with pytest.raises(ValueError):
        ms.get_market_spec("jp")

    assert ms.currency_unit_suffix("CNY") == "亿"
    assert ms.currency_unit_suffix("cny") == "亿"
    assert ms.currency_unit_suffix("") == "亿"
    assert ms.currency_unit_suffix("USD") == "亿 USD"
    assert ms.currency_unit_suffix("HKD") == "亿 HKD"

    assert ms.infer_market_from_code("600519") == "cn"
    assert ms.infer_market_from_code("sh600519") == "cn"
    assert ms.infer_market_from_code("00700.HK") == "hk"
    assert ms.infer_market_from_code("hk00700") == "hk"
    assert ms.infer_market_from_code("AAPL") == "us"
    assert ms.infer_market_from_code("usAAPL") == "us"
    assert ms.infer_market_from_code("") is None


# ─────────────────────────── validate_market.py 路由与拦截 ───────────────────────────
def test_validate_market_routes_cn_hk_us(tmp_path):
    # cn 示例包
    p_cn = _run(SCRIPTS / "validate_market.py", SAMPLE_BUNDLE)
    assert p_cn.returncode == 0, p_cn.stdout + p_cn.stderr
    assert "0 ERROR, 0 WARN" in p_cn.stdout

    # hk 包（不含 A 股 deduct_profit，用 total_revenue）
    hk_bundle = _clone_sample(
        tmp_path, "hk.json", market="hk", currency="HKD",
        drop_fields=("deduct_profit", "operating_revenue"), code="hk00700",
    )
    p_hk = _run(SCRIPTS / "validate_market.py", hk_bundle)
    assert p_hk.returncode == 0, p_hk.stdout + p_hk.stderr
    assert "0 ERROR" in p_hk.stdout

    # us 包（不含 A 股 deduct_profit，带 fiscal_year_end）
    us_bundle = _clone_sample(
        tmp_path, "us.json", market="us", currency="USD",
        drop_fields=("deduct_profit",), fiscal_year_end="12-31", keep_fye=True, code="usAAPL",
    )
    p_us = _run(SCRIPTS / "validate_market.py", us_bundle)
    assert p_us.returncode == 0, p_us.stdout + p_us.stderr
    assert "0 ERROR" in p_us.stdout


def test_validate_market_rejects_missing_or_unknown_market(tmp_path):
    # 缺 meta.market
    doc = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    del doc["meta"]["market"]
    p_miss = tmp_path / "no_market.json"
    p_miss.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    r1 = _run(SCRIPTS / "validate_market.py", p_miss)
    assert r1.returncode == 1
    assert "meta.market" in r1.stderr

    # 未知 meta.market
    doc["meta"]["market"] = "jp"
    p_bad = tmp_path / "bad_market.json"
    p_bad.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    r2 = _run(SCRIPTS / "validate_market.py", p_bad)
    assert r2.returncode == 1
    assert "不支持的市场" in r2.stderr


def test_validate_market_rejects_us_without_fiscal_year_end(tmp_path):
    us_no_fye = _clone_sample(
        tmp_path, "us_no_fye.json", market="us", currency="USD",
        drop_fields=("deduct_profit",), keep_fye=False, code="usAAPL",
    )
    r = _run(SCRIPTS / "validate_market.py", us_no_fye)
    assert r.returncode == 1
    assert "fiscal_year_end" in r.stderr


# ─────────────────────────── g3_valuation.py 美股支持 ───────────────────────────
def test_g3_valuation_supports_us_market(tmp_path, capsys):
    us_bundle = _clone_sample(
        tmp_path, "us_g3.json", market="us", currency="USD",
        drop_fields=("deduct_profit",), fiscal_year_end="12-31", code="usAAPL",
    )
    argv = [
        "--bundle", str(us_bundle), "--market", "us",
        "--equity-parent", "130", "--goodwill", "0", "--cash-net", "30",
        "--inv-listed-fv", "0", "--inv-unlisted-bv", "0", "--tax-rate", "0.15",
    ]
    assert g3v.main(argv) == 0
    out = capsys.readouterr().out
    assert "market=us" in out and "币种口径=USD" in out, out
    assert "亿 USD" in out, out
    assert re.search(r"每股 [\d.]+ USD ｜ 现价", out), out


def test_g3_valuation_us_does_not_require_e0_pre_or_fx(capsys):
    assert g3v.main(["--code", "AAPL", "--market", "us", "--shares", "150"]) == 2
    out = capsys.readouterr().out
    assert "--equity-parent" in out
    assert "--e0-pre" not in out and "--fx-to-cny" not in out


# ─────────────────────────── 下游脚本市场口径与币种后缀 ───────────────────────────
def test_scripts_market_specs_and_currency_suffix_on_us_bundle(tmp_path):
    us_bundle = _clone_sample(
        tmp_path, "us_scripts.json", market="us", currency="USD",
        fiscal_year_end="12-31", code="usAAPL",
    )

    # consistency.py：非 CNY 表头带「亿 USD」
    r_con = _run(SCRIPTS / "consistency.py", us_bundle)
    assert r_con.returncode == 0, r_con.stdout + r_con.stderr
    assert "营收(亿 USD)" in r_con.stdout and "归母净利(亿 USD)" in r_con.stdout

    # roiic.py：us 市场只用 parent_net_profit（即便包内残余 deduct_profit 也不采用），单位带「亿 USD」
    r_roi = _run(SCRIPTS / "roiic.py", us_bundle, "--mkt1", "1.2")
    assert r_roi.returncode == 0, r_roi.stdout + r_roi.stderr
    assert "分子口径=归母净利" in r_roi.stdout
    assert "净利(亿 USD)" in r_roi.stdout

    # gold_content.py：单位带「亿 USD」
    r_gc = _run(SCRIPTS / "gold_content.py", us_bundle, "--mv-base", "2016:150")
    assert r_gc.returncode == 0, r_gc.stdout + r_gc.stderr
    assert "归母净利(亿 USD)" in r_gc.stdout and "留存$1(FCF主口径):" in r_gc.stdout

    # shareholder_return.py：累计与表头带「亿 USD」
    r_sr = _run(SCRIPTS / "shareholder_return.py", us_bundle)
    assert r_sr.returncode == 0, r_sr.stdout + r_sr.stderr
    assert "融资净流出(亿 USD" in r_sr.stdout and "亿 USD / 净利" in r_sr.stdout

    # buyback_percentile.py：合计与表头带「亿 USD」
    flows = tmp_path / "flows.json"
    flows.write_text(json.dumps([{"date": "2024-05-10", "amount": 2.0e8, "price": 16.0}]), encoding="utf-8")
    r_bb = _run(SCRIPTS / "buyback_percentile.py", us_bundle, "--buyback-file", flows)
    assert r_bb.returncode == 0, r_bb.stdout + r_bb.stderr
    assert "合计回购 2.0 亿 USD" in r_bb.stdout and "金额(亿 USD)" in r_bb.stdout

    # pricing_power.py：US 使用合并 sga_expense 口径并带「亿 USD」表头
    r_pp = _run(SCRIPTS / "pricing_power.py", us_bundle)
    assert r_pp.returncode == 0, r_pp.stdout + r_pp.stderr
    assert "营收(亿 USD)" in r_pp.stdout and "SG&A率" in r_pp.stdout and "毛-SG&A差" in r_pp.stdout


# ─────────────────────────── 三市场实跑暴露缺陷回归单测 ───────────────────────────
def _make_hk_dual_ccy_bundle(tmp_path, name="hk_dual.json"):
    """构造港股双币种包：CNY 财务报表 + HKD 行情（模拟腾讯真实口径）。"""
    doc = copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))
    doc["meta"]["market"] = "hk"
    doc["meta"]["code"] = "hk00700"
    doc["meta"]["currency"] = "CNY"
    doc["meta"]["quote_currency"] = "HKD"
    doc["fields"].pop("deduct_profit", None)
    # fields.close 与 market_series.close 为 HKD
    if "close" in doc["fields"]:
        doc["fields"]["close"]["unit"] = "HKD"
    if "close" in (doc.get("market_series") or {}):
        doc["market_series"]["close"]["currency"] = "HKD"
        doc["market_series"]["close"]["unit"] = "HKD"
    out = tmp_path / name
    out.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return out


def test_gold_content_hk_dual_currency_guard_and_fx(tmp_path):
    """缺陷回归 1（港股双币种）：未传 --fx 拒绝把 HKD 市值与 CNY 留存混算；传 --fx 后正确折算。"""
    hk_dual = _make_hk_dual_ccy_bundle(tmp_path)

    # 未传 --fx：打印原行情币种市值并拒绝混算 3.5 留存$1 与股东总账
    r_no_fx = _run(SCRIPTS / "gold_content.py", hk_dual, "--mv-base", "2016:100")
    assert r_no_fx.returncode == 0, r_no_fx.stdout + r_no_fx.stderr
    assert "行情币种 HKD ≠ 报表币种 CNY" in r_no_fx.stdout
    assert "亿 HKD" in r_no_fx.stdout
    assert "留存$1(FCF主口径):" not in r_no_fx.stdout
    assert "[股东总账·回购=分红落袋]" not in r_no_fx.stdout

    # 传 --fx：按汇率折算成 CNY 后正常计算 3.5 留存$1 与股东总账
    r_fx = _run(SCRIPTS / "gold_content.py", hk_dual, "--mv-base", "2016:100", "--fx", "0.90")
    assert r_fx.returncode == 0, r_fx.stdout + r_fx.stderr
    assert "HKD × fx 0.9" in r_fx.stdout
    assert "留存$1(FCF主口径):" in r_fx.stdout
    assert "[股东总账·回购=分红落袋]" in r_fx.stdout


def test_g3_valuation_hk_dual_currency_auto_quote_and_cny_label(tmp_path, capsys):
    """缺陷回归 2（港股双币种）：不传 --price 时可自动读 HKD 现价，且 CNY 年报序列不被错标成 HKD 亿。"""
    hk_dual = _make_hk_dual_ccy_bundle(tmp_path, "hk_dual_g3.json")
    argv = [
        "--bundle", str(hk_dual), "--market", "hk",
        "--equity-parent", "130", "--goodwill", "0", "--cash-net", "30",
        "--inv-listed-fv", "0", "--inv-unlisted-bv", "0", "--tax-rate", "0.18",
        "--e0-pre", "40", "--fx-to-cny", "0.90",
    ]
    assert g3v.main(argv) == 0
    out = capsys.readouterr().out
    assert "币种口径=CNY" in out, out
    assert "CNY 亿" in out and "HKD 亿" not in out, out
    assert "自动 quote" in out, out


def test_year_end_close_and_gold_content_us_non_calendar_fye(tmp_path):
    """缺陷回归 3（美股非自然年财年）：meta.fiscal_year_end='09-26' 自动取 9 月财年末收盘，而非写死 12 月。"""
    doc = copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))
    doc["meta"]["market"] = "us"
    doc["meta"]["code"] = "usAAPL"
    doc["meta"]["currency"] = "USD"
    doc["meta"]["fiscal_year_end"] = "09-26"
    doc["fields"].pop("deduct_profit", None)
    for f in doc["fields"].values():
        u = f.get("unit", "")
        if u.startswith("CNY"):
            f["unit"] = "USD" + u[3:]
    # 构造带 09-25（财年末）和 12-31（自然年末）的收盘序列，验证优先取财年末 09-25
    last_yr = max(r3c.fy(doc, "parent_net_profit"))
    doc["market_series"]["close"] = {
        "unit": "USD", "currency": "USD", "freq": "daily", "adjust": "none",
        "source": {"tier": "L2", "provider": "fixture"},
        "values": {
            f"{last_yr}-09-25": 225.5,
            f"{last_yr}-12-31": 250.0,
        },
    }
    us_fye = tmp_path / "us_fye_0926.json"
    us_fye.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    # 1) _common.year_end_close 自动按 fiscal_year_end 命中 09-25
    px, dt = r3c.year_end_close(doc, last_yr)
    assert px == 225.5 and dt == f"{last_yr}-09-25"
    # 显式传 window 时仍保持向后兼容
    px_dec, dt_dec = r3c.year_end_close(doc, last_yr, window=("12-15", "12-31"))
    assert px_dec == 250.0 and dt_dec == f"{last_yr}-12-31"

    # 2) gold_content.py 输出标注「财年末收盘」并使用 225.5
    r_gc = _run(SCRIPTS / "gold_content.py", us_fye, "--mv-base", "2016:100")
    assert r_gc.returncode == 0, r_gc.stdout + r_gc.stderr
    assert f"{last_yr}财年末收盘({last_yr}-09-25)" in r_gc.stdout
    assert "(价225.5)" in r_gc.stdout
