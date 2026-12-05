"""risk-scan 三市场（cn / hk / us）一等公民配置层、独立需求单与 validate_market 路由校验测试。"""
import copy
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
SHARED_DIR = SKILL_DIR.parent / "invest-shared"
SHARED_SCRIPTS = SHARED_DIR / "scripts"
STANDARD_FIELDS_PATH = SHARED_DIR / "standard-fields.json"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"


def _load_module(alias, path):
    spec = importlib.util.spec_from_file_location(alias, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


ms = _load_module("rs_market_specs", SCRIPTS / "market_specs.py")
vb = _load_module("rs_shared_validate_bundle", SHARED_SCRIPTS / "validate_bundle.py")


def _run(script, *args, env=None):
    return subprocess.run(
        [sys.executable, str(script), *[str(a) for a in args]],
        capture_output=True,
        text=True,
        env=env,
    )


def _clone_sample(
    tmp_path,
    name="bundle.json",
    market="cn",
    currency="CNY",
    drop_fields=(),
    add_fields=None,
    fiscal_year_end="12-31",
    keep_fye=True,
    code=None,
):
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
    if add_fields:
        for k, v in add_fields.items():
            doc["fields"][k] = copy.deepcopy(v)
    for f in drop_fields:
        doc["fields"].pop(f, None)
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


# ─────────────────────────── 规格表与工具函数 ───────────────────────────
def test_market_specs_completeness():
    assert ms.SKILL_DIR == SKILL_DIR
    assert ms.SUPPORTED_MARKETS == ("cn", "hk", "us")
    expected_keys = {
        "market",
        "label",
        "default_currency",
        "revenue_fields",
        "core_expense_mode",
        "core_absent_fields",
        "core_optional_rd_absent",
        "cash_conversion_direct_enabled",
        "cash_conversion_basis",
        "require_fiscal_year_end",
        "requirements_relpath",
    }
    for m in ms.SUPPORTED_MARKETS:
        spec = ms.get_market_spec(m)
        assert expected_keys.issubset(spec.keys()), m
        assert spec["market"] == m
        assert ms.requirements_path_for(m).is_file()

    cn = ms.get_market_spec("cn")
    assert cn["label"] == "A 股"
    assert cn["default_currency"] == "CNY"
    assert cn["revenue_fields"] == ("operating_revenue", "total_revenue")
    assert cn["core_expense_mode"] == "split"
    assert cn["core_absent_fields"] == ()
    assert cn["core_optional_rd_absent"] is False
    assert cn["cash_conversion_direct_enabled"] is True
    assert cn["cash_conversion_basis"] == 1.13
    assert cn["require_fiscal_year_end"] is False
    assert cn["requirements_relpath"] == "markets/cn/requirements.md"

    hk = ms.get_market_spec("hk")
    assert hk["label"] == "港股"
    assert hk["default_currency"] == "HKD"
    assert hk["revenue_fields"] == ("total_revenue", "operating_revenue")
    assert hk["core_expense_mode"] == "split"
    assert hk["core_absent_fields"] == ("tax_surcharge",)
    assert hk["core_optional_rd_absent"] is True
    assert hk["cash_conversion_direct_enabled"] is False
    assert hk["cash_conversion_basis"] == 1.0
    assert hk["require_fiscal_year_end"] is False
    assert hk["requirements_relpath"] == "markets/hk/requirements.md"

    us = ms.get_market_spec("us")
    assert us["label"] == "美股"
    assert us["default_currency"] == "USD"
    assert us["revenue_fields"] == ("total_revenue", "operating_revenue")
    assert us["core_expense_mode"] == "sga"
    assert us["core_absent_fields"] == ("tax_surcharge", "interest_expense")
    assert us["core_optional_rd_absent"] is False
    assert us["cash_conversion_direct_enabled"] is False
    assert us["cash_conversion_basis"] == 1.0
    assert us["require_fiscal_year_end"] is True
    assert us["requirements_relpath"] == "markets/us/requirements.md"


def test_market_specs_funding_and_other_income_rules():
    """Phase 5 三市场实跑修补：港美资金优势结构性豁免科目与美股无 CAS 其他收益口径。"""
    cn = ms.get_market_spec("cn")
    hk = ms.get_market_spec("hk")
    us = ms.get_market_spec("us")
    assert cn["funding_absent_fields"] == ()
    assert cn["core_optional_other_income_absent"] is False
    assert hk["funding_absent_fields"] == ("notes_payable", "notes_receivable", "contract_assets")
    assert hk["core_optional_other_income_absent"] is False
    assert us["funding_absent_fields"] == ("notes_payable", "notes_receivable", "contract_assets")
    assert us["core_optional_other_income_absent"] is True


def test_market_specs_helpers():
    assert ms.normalize_market(None) == "cn"
    assert ms.normalize_market("  HK ") == "hk"
    assert ms.normalize_market("", default="us") == "us"

    # get_market_spec 大小写与空白兼容；未知市场抛 ValueError
    assert ms.get_market_spec("CN")["market"] == "cn"
    assert ms.get_market_spec(" Hk ")["market"] == "hk"
    assert ms.get_market_spec("US")["market"] == "us"
    with pytest.raises(ValueError):
        ms.get_market_spec("jp")
    with pytest.raises(ValueError):
        ms.get_market_spec("")

    assert ms.currency_unit_suffix("CNY") == "亿"
    assert ms.currency_unit_suffix("cny") == "亿"
    assert ms.currency_unit_suffix("") == "亿"
    assert ms.currency_unit_suffix(None) == "亿"
    assert ms.currency_unit_suffix("USD") == "亿 USD"
    assert ms.currency_unit_suffix("hkd") == "亿 HKD"

    assert ms.infer_market_from_code("600519") == "cn"
    assert ms.infer_market_from_code("sh600519") == "cn"
    assert ms.infer_market_from_code("sz000001") == "cn"
    assert ms.infer_market_from_code("bj430047") == "cn"
    assert ms.infer_market_from_code("00700") == "hk"
    assert ms.infer_market_from_code("00700.HK") == "hk"
    assert ms.infer_market_from_code("hk00700") == "hk"
    assert ms.infer_market_from_code("AAPL") == "us"
    assert ms.infer_market_from_code("usAAPL") == "us"
    assert ms.infer_market_from_code("BRK.B") == "us"
    assert ms.infer_market_from_code("") is None
    assert ms.infer_market_from_code(None) is None


# ─────────────────────────── 三份独立需求单校验 ───────────────────────────
def test_three_market_requirements_files_valid_and_isolated():
    std_fields = set(json.loads(STANDARD_FIELDS_PATH.read_text(encoding="utf-8"))["fields"].keys())
    cn_only = {"tax_surcharge", "deduct_profit", "cash_from_sales", "contract_assets"}

    for m in ms.SUPPORTED_MARKETS:
        req_path = ms.requirements_path_for(m)
        req = vb.load_requirements(req_path)
        required = req.get("required")
        optional = req.get("optional")
        mseries = req.get("market_series")
        assert isinstance(required, list) and required, m
        assert isinstance(optional, list) and optional, m
        assert mseries == [{"metric": "close", "min_points": 60, "freq": ["daily", "weekly"]}], m

        req_fields = set()
        req_single_fields = set()
        any_of_groups = []
        for item in required:
            # 独立需求单不应含 markets 过滤数组
            assert "markets" not in item, (m, item)
            # 每条 required 必须带合法 severity（本需求单严格两档 blocking / degraded）
            assert item.get("severity") in ("blocking", "degraded"), (m, item)
            if "any_of" in item:
                any_of_groups.append(item["any_of"])
                for f in item["any_of"]:
                    assert f in std_fields, (m, f)
                    req_fields.add(f)
            else:
                f = item["field"]
                assert f in std_fields, (m, f)
                req_fields.add(f)
                req_single_fields.add(f)

        opt_set = set(optional)
        assert len(opt_set) == len(optional), f"{m} optional 存在重复字段"
        for f in opt_set:
            assert f in std_fields, (m, f)
        assert opt_set.isdisjoint(req_fields), f"{m} optional 与 required 重复: {opt_set & req_fields}"

        # 预收二选一在三市场均为 degraded
        assert ["contract_liab", "deferred_revenue"] in any_of_groups, m

        if m == "cn":
            assert "operating_revenue" in req_single_fields
            assert "sga_expense" not in req_fields and "sga_expense" not in opt_set
            assert cn_only.issubset(req_single_fields)
        elif m == "hk":
            assert ["total_revenue", "operating_revenue"] in any_of_groups
            assert cn_only.isdisjoint(req_fields) and cn_only.isdisjoint(opt_set)
            assert "sga_expense" not in req_fields and "sga_expense" not in opt_set
            assert {"sell_expense", "admin_expense", "finance_expense", "interest_expense"}.issubset(req_single_fields)
        elif m == "us":
            assert ["total_revenue", "operating_revenue"] in any_of_groups
            assert cn_only.isdisjoint(req_fields) and cn_only.isdisjoint(opt_set)
            assert "sga_expense" in req_single_fields
            for split_f in ("sell_expense", "admin_expense", "finance_expense"):
                assert split_f not in req_fields and split_f not in opt_set
            assert "interest_expense" not in req_fields
            assert "interest_expense" in opt_set


# ─────────────────────────── validate_market.py 路由与拦截 ───────────────────────────
def test_validate_market_routes_cn_hk_us(tmp_path):
    # cn 示例包
    p_cn = _run(SCRIPTS / "validate_market.py", SAMPLE_BUNDLE)
    assert p_cn.returncode == 0, p_cn.stdout + p_cn.stderr
    assert "0 ERROR, 0 WARN" in p_cn.stdout

    # hk 包（不含 A 股专属 4 项，用 total_revenue 满足收入 any_of）
    hk_bundle = _clone_sample(
        tmp_path,
        "hk.json",
        market="hk",
        currency="HKD",
        drop_fields=("tax_surcharge", "deduct_profit", "cash_from_sales", "contract_assets", "operating_revenue"),
        code="hk00700",
    )
    p_hk = _run(SCRIPTS / "validate_market.py", hk_bundle)
    assert p_hk.returncode == 0, p_hk.stdout + p_hk.stderr
    assert "0 ERROR, 0 WARN" in p_hk.stdout

    # us 包（带 fiscal_year_end，用 sga_expense 替代 sell/admin，不含 A 股 4 项与 finance/interest）
    sample_doc = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    us_bundle = _clone_sample(
        tmp_path,
        "us.json",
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
        keep_fye=True,
        code="usAAPL",
    )
    p_us = _run(SCRIPTS / "validate_market.py", us_bundle)
    assert p_us.returncode == 0, p_us.stdout + p_us.stderr
    assert "0 ERROR, 0 WARN" in p_us.stdout


def test_validate_market_rejects_missing_or_unknown_market(tmp_path):
    doc = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    del doc["meta"]["market"]
    p_miss = tmp_path / "no_market.json"
    p_miss.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    r1 = _run(SCRIPTS / "validate_market.py", p_miss)
    assert r1.returncode == 1
    assert "meta.market" in r1.stderr

    doc["meta"]["market"] = "jp"
    p_bad = tmp_path / "bad_market.json"
    p_bad.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    r2 = _run(SCRIPTS / "validate_market.py", p_bad)
    assert r2.returncode == 1
    assert "不支持的市场" in r2.stderr


def test_validate_market_rejects_us_without_fiscal_year_end(tmp_path):
    sample_doc = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    us_no_fye = _clone_sample(
        tmp_path,
        "us_no_fye.json",
        market="us",
        currency="USD",
        add_fields={"sga_expense": sample_doc["fields"]["sell_expense"]},
        drop_fields=("sell_expense", "admin_expense", "finance_expense", "tax_surcharge"),
        keep_fye=False,
        code="usAAPL",
    )
    r = _run(SCRIPTS / "validate_market.py", us_no_fye)
    assert r.returncode == 1
    assert "fiscal_year_end" in r.stderr


def test_validate_market_severity_degraded_warns_and_blocking_errors(tmp_path):
    # 缺 degraded 字段（goodwill）未登记：仅 WARN，不阻断（exit 0）
    miss_degraded = _clone_sample(tmp_path, "miss_degraded.json", drop_fields=("goodwill",))
    r_deg = _run(SCRIPTS / "validate_market.py", miss_degraded)
    assert r_deg.returncode == 0, r_deg.stdout + r_deg.stderr
    assert "WARN" in r_deg.stdout and "goodwill" in r_deg.stdout

    # 缺 blocking 字段（operating_cash_flow）未登记：直接阻断（exit 1）
    miss_blocking = _clone_sample(tmp_path, "miss_blocking.json", drop_fields=("operating_cash_flow",))
    r_blk = _run(SCRIPTS / "validate_market.py", miss_blocking)
    assert r_blk.returncode == 1, r_blk.stdout + r_blk.stderr
    assert "ERROR" in r_blk.stdout and "operating_cash_flow" in r_blk.stdout


# ─────────────────────────── INVEST_SHARED_HOME 解析与缺失报错 ───────────────────────────
def test_invest_shared_home_resolution(tmp_path, monkeypatch):
    # 1) 指向 invest-shared 根目录
    monkeypatch.setenv("INVEST_SHARED_HOME", str(SHARED_DIR))
    assert ms.shared_scripts_dir() == SHARED_SCRIPTS.resolve()
    assert ms.require_shared_scripts_dir() == SHARED_SCRIPTS.resolve()

    # 2) 直接指向 invest-shared/scripts 目录
    monkeypatch.setenv("INVEST_SHARED_HOME", str(SHARED_SCRIPTS))
    assert ms.shared_scripts_dir() == SHARED_SCRIPTS.resolve()
    assert ms.require_shared_scripts_dir() == SHARED_SCRIPTS.resolve()

    # 3) 指向无效目录：require_shared_scripts_dir 抛 RuntimeError（含 INVEST_SHARED_HOME），
    #    validate_market.py 返回 exit 2 且 stderr 含 INVEST_SHARED_HOME
    bad_dir = tmp_path / "empty_shared"
    bad_dir.mkdir()
    monkeypatch.setenv("INVEST_SHARED_HOME", str(bad_dir))
    with pytest.raises(RuntimeError) as excinfo:
        ms.require_shared_scripts_dir()
    assert "INVEST_SHARED_HOME" in str(excinfo.value)

    env = dict(os.environ)
    env["INVEST_SHARED_HOME"] = str(bad_dir)
    r = _run(SCRIPTS / "validate_market.py", SAMPLE_BUNDLE, env=env)
    assert r.returncode == 2
    assert "INVEST_SHARED_HOME" in r.stderr
