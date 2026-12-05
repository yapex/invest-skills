#!/usr/bin/env python3
"""三市场（A 股 / 港股 / 美股）一等公民声明式规格表（纯标准库，Python 3.10 兼容）。

把原先散落在 calc_verify.py 中的市场特判统一收口到此文件：
- 收入行优先级（cn 严格 operating_revenue；hk/us 优先 total_revenue，可回落）
- 核心利润费用项（cn 五项；hk 销售/管理/利息三项 + 缺省 rd〔研发并入管理费，不扣〕；us 仅 sga_expense + rd_expense）
- CapEx 口径规则（cn/us 仅现金口径；hk 年报/中报仅现金口径，季报 Q1/Q3 允许回退计提口径）
- 满血 blocking 字段（按市场法定披露边界声明，含港股季报 Q1/Q3 vs 中报/年报区分）
- 独立分市场需求单路径（markets/{cn,hk,us}/requirements.md）
"""
from pathlib import Path
import os
import sys

SKILL_DIR = Path(__file__).resolve().parents[1]


def _import_shared_locator():
    """加载 shared_locator：若设置 INVEST_SHARED_HOME 则严格只查该路径（不回退兄弟目录）；未设置时查 ../invest-shared/scripts。"""
    raw = (os.environ.get("INVEST_SHARED_HOME") or "").strip()
    if raw:
        p = Path(raw).expanduser().resolve()
        candidates = (p, p / "scripts")
    else:
        candidates = (SKILL_DIR.parent / "invest-shared" / "scripts",)
    for cand in candidates:
        if (cand / "shared_locator.py").is_file():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            import shared_locator  # noqa: E402
            return shared_locator
    return None


_shared_locator = _import_shared_locator()


def shared_scripts_dir() -> Path:
    """基础层脚本目录：`INVEST_SHARED_HOME` 优先，缺省按同级安装约定 ../invest-shared/scripts。"""
    if _shared_locator is not None:
        return _shared_locator.resolve_shared_scripts_dir(SKILL_DIR)
    raw = (os.environ.get("INVEST_SHARED_HOME") or "").strip()
    if not raw:
        return SKILL_DIR.parent / "invest-shared" / "scripts"
    p = Path(raw).expanduser().resolve()
    return p if (p / "bundle_io.py").is_file() else p / "scripts"


def require_shared_scripts_dir() -> Path:
    """校验基础层 invest-shared/scripts/bundle_io.py 存在并返回目录路径，缺失时抛可读 RuntimeError。"""
    if _shared_locator is not None:
        return _shared_locator.require_shared_scripts_dir(SKILL_DIR, skill_name="earnings-teardown")
    scripts_dir = shared_scripts_dir()
    if not (scripts_dir / "bundle_io.py").is_file():
        raise RuntimeError(
            f"找不到基础层 invest-shared/scripts/bundle_io.py（当前解析路径：{scripts_dir}）。\n"
            "请把 invest-shared 与 earnings-teardown 装在同一 skills 目录，或设置环境变量 "
            "INVEST_SHARED_HOME 指向 invest-shared 目录（或其 scripts 目录）。"
        )
    return scripts_dir


def shared_root_dir() -> Path:
    """返回已校验的基础层 invest-shared 根目录。"""
    if _shared_locator is not None:
        return _shared_locator.shared_root_dir(SKILL_DIR, skill_name="earnings-teardown")
    return require_shared_scripts_dir().parent


_SHARED_SCRIPTS = require_shared_scripts_dir()
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))

from bundle_io import parse_period  # noqa: E402


def load_shared_module(filename: str, alias: str):
    """加载 invest-shared/scripts/<filename> 到独立模块别名（缺失时抛含 INVEST_SHARED_HOME 的可读错误）。"""
    scripts_dir = require_shared_scripts_dir()
    target = scripts_dir / filename
    if not target.is_file():
        raise RuntimeError(
            f"找不到基础层 invest-shared/scripts/{filename}（当前解析路径：{scripts_dir}）。\n"
            "请把 invest-shared 与 earnings-teardown 装在同一 skills 目录，或设置环境变量 "
            "INVEST_SHARED_HOME 指向 invest-shared 目录（或其 scripts 目录）。"
        )
    if _shared_locator is not None:
        return _shared_locator.load_local_module(target, alias)
    import importlib.util
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, target)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载基础层模块：{target}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_market_base():
    if _shared_locator is not None:
        target = _SHARED_SCRIPTS / "market_base.py"
        if target.is_file():
            return _shared_locator.load_local_module(target, "invest_shared_market_base")
    return None


_market_base = _load_market_base()

SUPPORTED_MARKETS = _market_base.SUPPORTED_MARKETS if _market_base is not None else ("cn", "hk", "us")
HK_QUARTER_ORDERS = (1, 3)  # 港股自愿季报：Q1 / Q3（H1/Q2 半年报与 Q4/FY 年报属法定完整三表）
PERIOD_END_KEY = "period_end"

# 港股季报自愿披露项（年报/中报必填，季报若披露则照常计算，未披露不阻断并明示）
HK_QUARTER_OPTIONAL_DISCLOSURES = (
    "operating_cash_flow",
    "total_assets",
    "parent_equity",
    "total_shares",
)

MARKET_SPECS = {
    "cn": {
        "market": "cn",
        "label": "A 股",
        "revenue_fields": ("operating_revenue",),
        "revenue_rule": "cn：营业收入优先，营业总收入含财务子公司利息，不作比率分母",
        "core_expense_fields": (
            "tax_surcharge",
            "sell_expense",
            "admin_expense",
            "rd_expense",
            "interest_expense",
        ),
        "core_expense_keys": ("tax_surcharge", "sell_exp", "admin_exp", "rd", "int_exp"),
        "core_absent_keys": (),
        "uses_sga": False,
        "capex_accrual_orders": (),
        "blocking_fields": (
            "operating_revenue",
            "operating_cost",
            "parent_net_profit",
            "operating_cash_flow",
            "total_assets",
            "parent_equity",
            "total_shares",
        ),
        "quarter_blocking_fields": None,  # A 股 Q1/H1/Q3/FY 均法定完整三表
        "require_fiscal_year_end": False,
        "requirements_relpath": "markets/cn/requirements.md",
    },
    "hk": {
        "market": "hk",
        "label": "港股",
        "revenue_fields": ("total_revenue", "operating_revenue"),
        "revenue_rule": "hk：营业总收入优先",
        "core_expense_fields": (
            "sell_expense",
            "admin_expense",
            "rd_expense",
            "interest_expense",
        ),
        "core_expense_keys": ("sell_exp", "admin_exp", "rd", "int_exp"),
        # 港股研发常并入「一般及行政开支」（腾讯即如此，原文禁止自行拆分）：缺 rd 不阻断、也不扣，
        # 避免「管理费已含研发、再扣一次」的双扣；原文单列研发且未并入管理费时才填 rd。
        "core_absent_keys": ("tax_surcharge", "rd"),   # 短键口径（同 core_expense_keys）
        "uses_sga": False,
        "capex_accrual_orders": HK_QUARTER_ORDERS,  # 仅季报 Q1/Q3 允许回退计提口径
        "blocking_fields": (
            "total_revenue",
            "operating_cost",
            "parent_net_profit",
            "operating_cash_flow",
            "total_assets",
            "parent_equity",
            "total_shares",
        ),
        # 港股 Q1/Q3 季报法定不强制完整三表与期末股本；股数要求 weighted_avg_shares 或 total_shares 二选一
        "quarter_blocking_fields": (
            "total_revenue",
            "operating_cost",
            "parent_net_profit",
            "weighted_avg_shares",
        ),
        "quarter_shares_any_of": ("weighted_avg_shares", "total_shares"),
        "require_fiscal_year_end": False,
        "requirements_relpath": "markets/hk/requirements.md",
    },
    "us": {
        "market": "us",
        "label": "美股",
        "revenue_fields": ("total_revenue", "operating_revenue"),
        "revenue_rule": "us：营业总收入优先",
        "core_expense_fields": ("sga_expense", "rd_expense"),
        "core_expense_keys": ("sga", "rd"),
        "core_absent_keys": ("tax_surcharge", "int_exp"),
        "uses_sga": True,
        "capex_accrual_orders": (),
        "blocking_fields": (
            "total_revenue",
            "operating_cost",
            "parent_net_profit",
            "operating_cash_flow",
            "total_assets",
            "parent_equity",
            "total_shares",
        ),
        "quarter_blocking_fields": None,  # 美股 10-K / 10-Q 均法定完整三表
        "require_fiscal_year_end": True,
        "requirements_relpath": "markets/us/requirements.md",
    },
}


def _require_market_base():
    if _market_base is None:
        raise RuntimeError(
            "找不到基础层 invest-shared/scripts/market_base.py；"
            "请把 invest-shared 与 earnings-teardown 装在同一 skills 目录，或设置 INVEST_SHARED_HOME。"
        )
    return _market_base


def normalize_market(market, default="cn"):
    """规范化市场代码；缺省或空串按 default（默认 cn 从严）。"""
    return _require_market_base().normalize_market(market, default=default)


def get_market_spec(market):
    """返回指定市场的一等公民规格字典；未知市场抛 ValueError。"""
    return _require_market_base().get_market_spec(
        MARKET_SPECS, market, supported_markets=SUPPORTED_MARKETS
    )


def is_hk_quarter(market, period):
    """是否为港股自愿季报（Q1 / Q3）。"""
    if normalize_market(market, default="") != "hk":
        return False
    pk = parse_period(period or "")
    return bool(pk and pk[1] in HK_QUARTER_ORDERS)


def blocking_fields_for(market, period=None):
    """返回该市场该报告期的满血 blocking 字段元组（含 period_end）。

    - cn / us：全报告期均返回 8 项（7 标准字段 + period_end）。
    - hk：年报/中报（FY/H1/Q2/Q4）返回 8 项；季报（Q1/Q3）返回 5 项
      （total_revenue, operating_cost, parent_net_profit, weighted_avg_shares, period_end），
      其中股数项在实际校验时接受 weighted_avg_shares 或 total_shares 任一。
    """
    spec = get_market_spec(normalize_market(market))
    if period and spec.get("quarter_blocking_fields") is not None and is_hk_quarter(spec["market"], period):
        return tuple(spec["quarter_blocking_fields"]) + (PERIOD_END_KEY,)
    return tuple(spec["blocking_fields"]) + (PERIOD_END_KEY,)


def capex_allows_accrual(market, period=None):
    """该市场该报告期是否允许回退 capital_expenditure_accrual（计提口径）。"""
    spec = get_market_spec(normalize_market(market))
    allowed = spec["capex_accrual_orders"]
    if not allowed:
        return False
    if period is None:
        return True
    pk = parse_period(period)
    return bool(pk and pk[1] in allowed)


def requirements_path_for(market):
    """返回该市场独立满血需求单的绝对路径（markets/{market}/requirements.md）。"""
    return _require_market_base().requirements_path_for(SKILL_DIR, MARKET_SPECS, market)
