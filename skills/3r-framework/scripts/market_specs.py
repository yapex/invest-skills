#!/usr/bin/env python3
"""3r-framework 三市场（A 股 / 港股 / 美股）一等公民声明式规格表（纯标准库，Python 3.10 兼容）。

把原先散落在 consistency.py / g3_valuation.py / roiic.py / gold_content.py /
market_position.py 等脚本中的市场口径与校验规则统一收口到此文件：
- 收入行优先级（1.3 一致性 / 2.6 份额序列；与 A 股比率分母 operating_revenue 显式区分）
- 利润行优先级（3.6 ROIIC 记分卡分子：cn 扣非优先、hk/us 仅归母）
- G3 三分式估值参数（主档 WACC、敏感性网格、全资本权益/有息负债键、人工 E0 与汇率约束）
- 财年结束日硬要求（us 必须声明 meta.fiscal_year_end）
- 金额币种单位后缀（CNY → 亿；非 CNY → 亿 USD / 亿 HKD）
- 独立分市场需求单路径（markets/{cn,hk,us}/requirements.md）
"""
import os
import sys
from pathlib import Path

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


def _load_market_base():
    if _shared_locator is None:
        return None
    scripts_dir = _shared_locator.resolve_shared_scripts_dir(SKILL_DIR)
    target = scripts_dir / "market_base.py"
    if not target.is_file():
        return None
    return _shared_locator.load_local_module(target, "invest_shared_market_base")


_market_base = _load_market_base()

SUPPORTED_MARKETS = _market_base.SUPPORTED_MARKETS if _market_base is not None else ("cn", "hk", "us")

MARKET_SPECS = {
    "cn": {
        "market": "cn",
        "label": "A 股",
        "default_currency": "CNY",
        # 1.3 十年营收序列 / 2.6 份额：营业总收入优先、营业收入兜底（与现有脚本口径一致）
        "revenue_fields": ("total_revenue", "operating_revenue"),
        # 除 1.3 序列外，其余比率分母（如 capex/收入、FCF 率）一律用营业收入，避免含财务子公司利息
        "revenue_denominator_fields": ("operating_revenue",),
        # 3.6 记分卡分子：A 股扣非归母优先、归母兜底
        "profit_fields": ("deduct_profit", "parent_net_profit"),
        # G3 三分式估值（与 adapters/heavy-asset-g3.md 实战口径一致）
        "g3_main_wacc": 0.09,
        "g3_default_grid": (0.08, 0.09, 0.10),
        "g3_eq_keys": ("parent_equity", "total_equity"),
        "g3_debt_keys": ("interest_bearing_debt", "long_term_debt"),
        "g3_requires_manual_e0": False,
        "g3_requires_fx_to_cny": False,
        "require_fiscal_year_end": False,
        "requirements_relpath": "markets/cn/requirements.md",
    },
    "hk": {
        "market": "hk",
        "label": "港股",
        "default_currency": "HKD",
        # 港股利润表通常仅列「收入」（total_revenue），兼容旧包 operating_revenue
        "revenue_fields": ("total_revenue", "operating_revenue"),
        "revenue_denominator_fields": ("total_revenue", "operating_revenue"),
        # 港股无 A 股扣非科目
        "profit_fields": ("parent_net_profit",),
        # G3 三分式估值（腾讯实战口径：全权益 + 长期借款，报表本位币与行情币种分离，必传 --e0-pre / --fx-to-cny）
        "g3_main_wacc": 0.085,
        "g3_default_grid": (0.08, 0.085, 0.09),
        "g3_eq_keys": ("total_equity", "parent_equity"),
        "g3_debt_keys": ("long_term_debt", "interest_bearing_debt"),
        "g3_requires_manual_e0": True,
        "g3_requires_fx_to_cny": True,
        "require_fiscal_year_end": False,
        "requirements_relpath": "markets/hk/requirements.md",
    },
    "us": {
        "market": "us",
        "label": "美股",
        "default_currency": "USD",
        # 美股利润表列 Total revenues / Net sales，兼容旧包 operating_revenue
        "revenue_fields": ("total_revenue", "operating_revenue"),
        "revenue_denominator_fields": ("total_revenue", "operating_revenue"),
        # 美股无 A 股扣非科目
        "profit_fields": ("parent_net_profit",),
        # G3 三分式估值（g3-valuation.md 无美股特例：默认主档 9%、网格 8%/9%/10%，对照 valuation-params.md 美元锚基准；
        # 全资本取归母权益+有息负债；原生 USD 报表与行情同币种，允许自动算 E0 且无需 --fx-to-cny）
        "g3_main_wacc": 0.09,
        "g3_default_grid": (0.08, 0.09, 0.10),
        "g3_eq_keys": ("parent_equity", "total_equity"),
        "g3_debt_keys": ("interest_bearing_debt", "long_term_debt"),
        "g3_requires_manual_e0": False,
        "g3_requires_fx_to_cny": False,
        # 美股财年常非 12 月，必须声明 meta.fiscal_year_end（MM-DD）
        "require_fiscal_year_end": True,
        "requirements_relpath": "markets/us/requirements.md",
    },
}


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
        return _shared_locator.require_shared_scripts_dir(SKILL_DIR, skill_name="3r-framework")
    scripts_dir = shared_scripts_dir()
    if not (scripts_dir / "bundle_io.py").is_file():
        raise RuntimeError(
            f"找不到基础层 invest-shared/scripts/bundle_io.py（当前解析路径：{scripts_dir}）。\n"
            "请把 invest-shared 与 3r-framework 装在同一 skills 目录，或设置环境变量 "
            "INVEST_SHARED_HOME 指向 invest-shared 目录（或其 scripts 目录）。"
        )
    return scripts_dir


def load_shared_module(filename: str, alias: str):
    """加载 invest-shared/scripts/<filename> 到独立模块别名（缺失时抛含 INVEST_SHARED_HOME 的可读错误）。"""
    scripts_dir = require_shared_scripts_dir()
    target = scripts_dir / filename
    if not target.is_file():
        raise RuntimeError(
            f"找不到基础层 invest-shared/scripts/{filename}（当前解析路径：{scripts_dir}）。\n"
            "请把 invest-shared 与 3r-framework 装在同一 skills 目录，或设置环境变量 "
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


def _require_market_base():
    if _market_base is None:
        raise RuntimeError(
            "找不到基础层 invest-shared/scripts/market_base.py；"
            "请把 invest-shared 与 3r-framework 装在同一 skills 目录，或设置 INVEST_SHARED_HOME。"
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


def requirements_path_for(market):
    """返回该市场独立需求单的绝对路径（markets/{market}/requirements.md）。"""
    return _require_market_base().requirements_path_for(SKILL_DIR, MARKET_SPECS, market)


def currency_unit_suffix(currency):
    """金额单位后缀：人民币（CNY 或空）沿用「亿」，其他币种量纲+币种连写（如「亿 USD」「亿 HKD」）。"""
    return _require_market_base().currency_unit_suffix(currency)


def infer_market_from_code(code):
    """按标的代码推断市场（用于 CLI 缺省 --market / meta.market 时的兜底）；无法识别返回 None。"""
    return _require_market_base().infer_market_from_code(code)
