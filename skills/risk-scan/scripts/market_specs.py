#!/usr/bin/env python3
"""risk-scan 三市场（A 股 / 港股 / 美股）一等公民声明式规格表（纯标准库，Python 3.10 兼容）。

把原先散落在 run_bundle.py / calc_layer2.py / calc_cash_conversion.py 等脚本中的
市场口径、费用结构、收现比规则与校验入口统一收口到此文件：
- 收入行优先级（cn: operating_revenue 优先；hk/us: total_revenue 优先）
- 核心利润费用侧模式（cn/hk: split；us: sga 合并口径）与市场不存在的费用科目
- 港股研发并入一般及行政开支的宽松规则（core_optional_rd_absent）
- 收现比直接法开关与行业/市场基准（cn: 1.13；hk/us: 近似法 1.0）
- 财年结束日硬要求（us 必须声明 meta.fiscal_year_end）
- 金额币种单位后缀（CNY/空 → 亿；非 CNY → 亿 USD / 亿 HKD）
- 基础层 invest-shared 脚本目录解析（INVEST_SHARED_HOME 优先）
- 独立分市场需求单路径（markets/{cn,hk,us}/requirements.md）
"""
import argparse
import os
import sys
from pathlib import Path
from typing import Optional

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
        # A 股集团报表 total_revenue 可能含财务子公司利息收入，分母/主口径严格优先 operating_revenue
        "revenue_fields": ("operating_revenue", "total_revenue"),
        "core_expense_mode": "split",
        "core_absent_fields": (),
        "core_optional_rd_absent": False,
        "core_optional_other_income_absent": False,
        "funding_absent_fields": (),
        "cash_conversion_direct_enabled": True,
        "cash_conversion_basis": 1.13,
        "require_fiscal_year_end": False,
        "requirements_relpath": "markets/cn/requirements.md",
    },
    "hk": {
        "market": "hk",
        "label": "港股",
        "default_currency": "HKD",
        # 港股利润表通常仅列「收入」（total_revenue），兼容旧包 operating_revenue
        "revenue_fields": ("total_revenue", "operating_revenue"),
        "core_expense_mode": "split",
        "core_absent_fields": ("tax_surcharge",),
        # 港股研发常并入一般及行政开支，缺省不扣且记 note，有值照常扣
        "core_optional_rd_absent": True,
        # 港股 HKFRS/IFRS 无 CAS「其他收益」单列强制行（markets/hk 标为 optional），缺省按核心利润口径算并记 note，有值照常计入分母
        "core_optional_other_income_absent": True,
        # 港股无中国商业汇票（應付票據属债券/有息负债）与 CAS 合同资产
        "funding_absent_fields": ("notes_payable", "notes_receivable", "contract_assets"),
        "cash_conversion_direct_enabled": False,
        "cash_conversion_basis": 1.0,
        "require_fiscal_year_end": False,
        "requirements_relpath": "markets/hk/requirements.md",
    },
    "us": {
        "market": "us",
        "label": "美股",
        "default_currency": "USD",
        # 美股利润表列 Total revenues / Net sales（total_revenue），兼容旧包 operating_revenue
        "revenue_fields": ("total_revenue", "operating_revenue"),
        "core_expense_mode": "sga",
        "core_absent_fields": ("tax_surcharge", "interest_expense"),
        "core_optional_rd_absent": False,
        # 美股 US GAAP 营业利润之上无 CAS「其他收益」单列科目：缺省按 0.0 计并记 note，有值照常计入分母
        "core_optional_other_income_absent": True,
        # 美股无中国商业汇票与 CAS 合同资产
        "funding_absent_fields": ("notes_payable", "notes_receivable", "contract_assets"),
        "cash_conversion_direct_enabled": False,
        "cash_conversion_basis": 1.0,
        # 美股财年常非 12 月，必须声明 meta.fiscal_year_end（MM-DD）
        "require_fiscal_year_end": True,
        "requirements_relpath": "markets/us/requirements.md",
    },
}


def shared_scripts_dir() -> Path:
    """基础层脚本目录：`INVEST_SHARED_HOME` 优先，缺省按同级安装约定 ../invest-shared/scripts。

    环境变量可指向 invest-shared skill 目录（含 scripts/bundle_io.py）或其 scripts 目录本身。
    """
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
        return _shared_locator.require_shared_scripts_dir(SKILL_DIR, skill_name="risk-scan")
    scripts_dir = shared_scripts_dir()
    if not (scripts_dir / "bundle_io.py").is_file():
        raise RuntimeError(
            f"找不到基础层 invest-shared/scripts/bundle_io.py（当前解析路径：{scripts_dir}）。\n"
            "请把 invest-shared 与 risk-scan 装在同一 skills 目录，或设置环境变量 "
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
            "请把 invest-shared 与 risk-scan 装在同一 skills 目录，或设置环境变量 "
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
            "请把 invest-shared 与 risk-scan 装在同一 skills 目录，或设置 INVEST_SHARED_HOME。"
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


def requirements_path_for(market) -> Path:
    """返回该市场独立需求单的绝对路径（markets/{market}/requirements.md）。"""
    return _require_market_base().requirements_path_for(SKILL_DIR, MARKET_SPECS, market)


def currency_unit_suffix(currency) -> str:
    """金额单位后缀：人民币（CNY 或空）沿用「亿」，其他币种量纲+币种连写（如「亿 USD」「亿 HKD」）。"""
    return _require_market_base().currency_unit_suffix(currency)


def infer_market_from_code(code) -> Optional[str]:
    """按标的代码推断市场（用于 CLI 缺省 --market / meta.market 时的兜底）；无法识别返回 None。"""
    return _require_market_base().infer_market_from_code(code)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="查看 risk-scan 三市场（cn / hk / us）声明式规格表",
    )
    ap.add_argument(
        "--market",
        choices=SUPPORTED_MARKETS,
        default=None,
        help="只打印指定市场规格（省略则打印全部三市场）",
    )
    args = ap.parse_args(argv)
    targets = (args.market,) if args.market else SUPPORTED_MARKETS
    for m in targets:
        spec = MARKET_SPECS[m]
        print(
            f"{m} ({spec['label']}, {spec['default_currency']}): "
            f"rev={spec['revenue_fields']}, expense_mode={spec['core_expense_mode']}, "
            f"direct_cc={spec['cash_conversion_direct_enabled']} (basis={spec['cash_conversion_basis']}), "
            f"req={spec['requirements_relpath']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
