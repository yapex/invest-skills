#!/usr/bin/env python3
"""risk-scan 计算器统一入口：读数据包 bundle.json，一次出齐 8 类固化指标（全离线；纯标准库兼容）。

用法（路径相对本 skill 目录）:
    python3 calculators/run_bundle.py <bundle.json>                     # 人类可读摘要
    python3 calculators/run_bundle.py <bundle.json> --json              # 结构化结果
    python3 calculators/run_bundle.py <bundle.json> --check-only        # 仅跑分市场预检
    python3 calculators/run_bundle.py <bundle.json> --fin-sub-file x.json  # 财务子公司 OCF 还原

吃法：经 scripts/market_specs.py（支持 INVEST_SHARED_HOME）加载 invest-shared/scripts/bundle_io.py
的 series()（报告期序列，已换算成 meta.currency 基本单位）与 market_series()（日期序列）。
金额输出单位 = currency_unit_suffix(meta.currency)（CNY → 亿；USD → 亿 USD；HKD → 亿 HKD）；比率 / 倍数原样。

8 类输出:
    cagr                 calc_cagr                 FY 营收复合年增长率（首末 FY）
    asset_turnover       calc_asset_turnover       营收 ÷ 总资产（FY 逐年）
    receivable_turnover  calc_receivable_turnover  营收 ÷ 应收账款（FY 逐年）
    cash_conversion      calc_cash_conversion      收现比：直接法（cn）+ 近似法（应收 / 递延收入变动还原）
    layer2               calc_layer2               核心利润获现率 / 经营性资金优势 / 现金流量肖像 / 归属结构匹配
    volatility           calc_volatility           ROE 变异系数（FY）+ market_series.close 变异系数
    solvency             calc_solvency             排险·偿债能力分析（短期/长期/现金流覆盖 + 跨期红灯）
    layer1_signals       calc_layer1_signals       Layer 1 自动体检（存贷双高 / 存货周转与资产背离 / 利润四分法 / 净现比与分红覆盖）

口径铁律（SKILL.md 坑点 5 / 19 ③）：核心利润只扣「利息费用」正值；收入按市场规格表选取。
缺口不崩、不填 0：缺输入的指标给 null 并记入 gaps。退出码：0 跑完；2 数据包读不进来、环境缺失或不满足需求单。

预检：开跑前通过 scripts/validate_market.py 按 meta.market 自动路由对应市场需求单校验。要跳过用 --skip-validate。
"""
from __future__ import annotations

from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from _series_compat import isna, make_series  # noqa: E402

import argparse
import importlib.util
import json
import math
import re
import subprocess
import time

HERE = _HERE
SKILL_DIR = HERE.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
for _p in (HERE, SCRIPTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import calc_asset_turnover  # noqa: E402
import calc_cagr  # noqa: E402
import calc_cash_conversion  # noqa: E402
import calc_fin_sub_ocf  # noqa: E402
import calc_layer1_signals  # noqa: E402
import calc_layer2  # noqa: E402
import calc_receivable_turnover  # noqa: E402
import calc_solvency  # noqa: E402
import calc_volatility  # noqa: E402


def _load_local_market_specs():
    """显式按路径加载本 skill 的 scripts/market_specs.py，避免与同进程其他 skill 的同名模块冲突。"""
    mod_name = "_risk_scan_market_specs"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(mod_name, SCRIPTS_DIR / "market_specs.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


_ms = _load_local_market_specs()
SUPPORTED_MARKETS = _ms.SUPPORTED_MARKETS
currency_unit_suffix = _ms.currency_unit_suffix
get_market_spec = _ms.get_market_spec
normalize_market = _ms.normalize_market
require_shared_scripts_dir = _ms.require_shared_scripts_dir

YI = 1e8  # 货币基本单位 → 亿
NAN = float("nan")
VALIDATE_MARKET = SCRIPTS_DIR / "validate_market.py"
_MISSING_RE = re.compile(r"\[ERROR\] 缺 ([A-Za-z0-9_]+)")


def _get_bundle_io():
    """经 market_specs.require_shared_scripts_dir() 加载基础层 bundle_io（支持 INVEST_SHARED_HOME）。"""
    shared_dir = require_shared_scripts_dir()
    if str(shared_dir) not in sys.path:
        sys.path.insert(0, str(shared_dir))
    import bundle_io  # noqa: E402
    return bundle_io


def _market_spec(bundle):
    raw_market = (bundle.get("meta") or {}).get("market")
    norm = normalize_market(raw_market)
    if norm not in SUPPORTED_MARKETS:
        norm = "cn"
    return get_market_spec(norm)


def _ps(bundle, field, bio=None):
    """字段 → Series(index=期间键)，None → NaN；金额已换算成亿 meta.currency。字段不存在返回空 Series。"""
    bio = bio or _get_bundle_io()
    return make_series({p: (NAN if v is None else v / YI) for p, v in bio.series(bundle, field)}, dtype=float)


def _fy(s, bio=None):
    """只留年度读数（期间键后缀是 FY——财年键 `FY2026` 与旧键 `2026FY` 都认）。"""
    if not len(s):
        return s
    bio = bio or _get_bundle_io()
    keep = [p for p in s.index if (bio.period_parts(p) or (0, "", ""))[1] == "FY"]
    return s.loc[keep].dropna()


def _at(s, period, bio=None):
    bio = bio or _get_bundle_io()
    return float(s.get(bio.canonical_period(period) or period, NAN)) if len(s) else NAN


def _rows(s):
    return [
        {
            "period": str(p),
            "value": (None if (isna(v) or not math.isfinite(float(v))) else round(float(v), 6)),
        }
        for p, v in s.items()
    ]


def _pick_revenue(bundle, spec=None, bio=None):
    """分母/分子用的营收字段：按市场规格选（cn → operating_revenue 优先；hk/us → total_revenue 优先）。"""
    bio = bio or _get_bundle_io()
    spec = spec or _market_spec(bundle)
    through = (bundle.get("meta") or {}).get("data_through")
    _, field = bio.revenue_for_ratios(bundle, through) if through else (None, None)
    if field and len(_fy(_ps(bundle, field, bio), bio)):
        return field
    for f in spec["revenue_fields"]:
        if len(bio.series(bundle, f)):
            return f
    return spec["revenue_fields"][0]


def _cagr(rev_fy, gaps):
    if len(rev_fy) < 2:
        gaps.append("cagr: 营收 FY 序列不足 2 期")
        return None
    out = calc_cagr.calculate({"total_revenue": rev_fy})
    if out.empty:
        gaps.append("cagr: 首末值为 0 或负，CAGR 无解")
        return None
    return {"value": round(float(out.iloc[-1]), 6), "start": str(rev_fy.index[0]),
            "end": str(rev_fy.index[-1]), "n_years": int(calc_cagr._cagr_years(rev_fy.index))}


def _cash_conversion(bundle, rev_fy, gaps, spec=None, bio=None):
    bio = bio or _get_bundle_io()
    spec = spec or _market_spec(bundle)
    direct, approx = [], []
    cs = _fy(_ps(bundle, "cash_from_sales", bio), bio)
    if len(cs):
        direct = _rows((cs / rev_fy.replace(0, NAN)).dropna())
    # 仅启用直接法的市场（cn）缺 cash_from_sales 才记 gap；hk/us 间接法本不披露该行
    if not direct and spec["cash_conversion_direct_enabled"]:
        gaps.append("cash_conversion.direct: cash_from_sales FY 缺失")
    ar = _fy(_ps(bundle, "accounts_receivable", bio), bio)
    dr = _fy(_ps(bundle, "deferred_revenue", bio), bio)
    deferred_from = "deferred_revenue"
    if not len(dr):  # A 股无单列递延收入 → 合同负债 + 预收款项合计（缺口年份保持 NaN，不冒充 0）
        parts = [s for s in (_fy(_ps(bundle, f, bio), bio) for f in ("contract_liab", "adv_receipts")) if len(s)]
        if parts:
            dr = parts[0] if len(parts) == 1 else parts[0].add(parts[1], fill_value=0.0)
            deferred_from = "contract_liab+adv_receipts"
    if len(ar) and len(dr):
        approx = _rows(calc_cash_conversion.calculate({"total_revenue": rev_fy, "accounts_receivable": ar, "deferred_revenue": dr}))
    if not approx:
        gaps.append("cash_conversion.approx: accounts_receivable / deferred_revenue FY 缺失")
    return {"direct": direct, "approx": approx, "deferred_from": deferred_from,
            "basis": {"cn": 1.13, "hk": 1.0, "us": 1.0}}


def _layer2(bundle, rev, periods, spec=None, bio=None, adj_ocf_map=None):
    """Layer 2 四个模块逐期计算（按 market_specs 规格表驱动跨市场口径）。

    缺值不按 0：missing 记「整项缺失 → 指标为 None」，zero_defaults 记「缺了但函数内按 0 算」
    的输入名——后者所在指标行必须标 ⚠按0计、verdict 降级为「不判」（不给分）。
    结构性不存在的科目（spec['core_absent_fields'] 与港股未单列研发）不进 zero_defaults、不降级。
    """
    bio = bio or _get_bundle_io()
    spec = spec or _market_spec(bundle)
    adj_ocf_map = adj_ocf_map or {}
    absent_fields = set(spec["core_absent_fields"])
    opt_rd_absent = bool(spec["core_optional_rd_absent"])
    opt_other_absent = bool(spec.get("core_optional_other_income_absent", False))
    funding_absent = set(spec.get("funding_absent_fields", ()))

    names = ("operating_cost tax_surcharge sell_expense admin_expense sga_expense rd_expense interest_expense operating_cash_flow other_income "
             "notes_payable accounts_payable contract_liab deferred_revenue notes_receivable accounts_receivable prepayment contract_assets "
             "investing_cash_flow financing_cash_flow minority_interest_income net_profit minority_interest_equity total_equity").split()
    S = {f: _ps(bundle, f, bio) for f in names}
    rows = []
    for p in periods:
        g = lambda f: _at(S[f], p, bio)  # noqa: E731
        # 费用侧二选一（契约 §4）：美股只有合并 SG&A（sga_expense），A 股/港股是销售 + 管理费用。
        # 包里有 sga_expense 就只用它；否则回落到 sell + admin。
        sga_val = g("sga_expense")
        use_sga = not math.isnan(sga_val)
        fee_fields = ("sga_expense",) if use_sga else ("sell_expense", "admin_expense")

        rd_raw = g("rd_expense")
        rd_is_nan = math.isnan(rd_raw)
        core_req = ("operating_cost", "operating_cash_flow") + fee_fields
        if not opt_rd_absent:
            core_req = ("operating_cost", "rd_expense", "operating_cash_flow") + fee_fields
        missing = [f for f in core_req if math.isnan(g(f))]
        notes, zeroed, row_warnings = [], [], []
        row = {"period": p}
        neg_fields = [
            f"{f}={g(f):.2f}{currency_unit_suffix((bundle.get('meta') or {}).get('currency'))}"
            for f in ("operating_cost", "tax_surcharge", "sell_expense", "admin_expense", "sga_expense", "rd_expense")
            if not math.isnan(g(f)) and g(f) < 0
        ]
        if neg_fields:
            row_warnings.append(
                f"layer2 {p}: 存在负成本/费用项 [{', '.join(neg_fields)}]，请核对数据源正负号口径；当前按原值计算"
            )
        if not math.isnan(g("interest_expense")) and g("interest_expense") < 0:
            notes.append("interest_expense 为负，核心利润已按 0 截断未负扣")
        if math.isnan(_at(rev, p, bio)):
            missing.append("operating_revenue")
        if not missing:
            # 港股研发未单列：缺省按 0.0 传并记 note（不进 zero_defaults、不降级）；有值照常扣减
            if opt_rd_absent and rd_is_nan:
                rd_arg = 0.0
                notes.append("港股研发未单列（可能含于一般及行政开支），未重复扣减")
            else:
                rd_arg = rd_raw

            # 结构性不存在的科目（spec["core_absent_fields"]）：缺则按 0.0 传并记 note，不进 zero_defaults；有值照常扣
            tax = None if math.isnan(g("tax_surcharge")) else g("tax_surcharge")
            interest = None if math.isnan(g("interest_expense")) else max(g("interest_expense"), 0.0)
            absent_hit = []
            if "tax_surcharge" in absent_fields and tax is None:
                tax = 0.0
                absent_hit.append("tax_surcharge")
            if "interest_expense" in absent_fields and interest is None:
                interest = 0.0
                absent_hit.append("interest_expense")
            if absent_hit:
                notes.append(f"{spec['label']}无 {'/'.join(absent_hit)} 科目，按结构性不存在（非缺值）处理")

            other = None if math.isnan(g("other_income")) else g("other_income")
            if opt_other_absent and other is None:
                other = 0.0
                notes.append(f"{spec['label']}无 CAS「其他收益」单列科目，获现率分母按核心利润口径处理")
            zeroed += [f for f in calc_layer2.treated_as_zero(
                tax_surcharge=tax, interest_expense=interest, other_income=other)]
            if use_sga:
                sell_arg = admin_arg = None
            else:
                sell_arg, admin_arg = g("sell_expense"), g("admin_expense")

            ocf_rep = g("operating_cash_flow")
            core_rep, ratio_rep, verdict_rep = calc_layer2.core_profit_cash_ratio(
                rev=_at(rev, p, bio), cost=g("operating_cost"), tax_surcharge=tax,
                sell=sell_arg, admin=admin_arg, rd=rd_arg,
                interest_exp=interest, ocf=ocf_rep, other_income=other,
                sga=sga_val if use_sga else None)
            if zeroed:  # 按 0 计 → 不给分
                verdict_rep = "不判"
                reason = "；".join(f"缺 {f}，指标不判" for f in dict.fromkeys(zeroed))
            else:
                reason = None

            if p in adj_ocf_map:
                core_adj, ratio_adj, verdict_adj = calc_layer2.core_profit_cash_ratio(
                    rev=_at(rev, p, bio), cost=g("operating_cost"), tax_surcharge=tax,
                    sell=sell_arg, admin=admin_arg, rd=rd_arg,
                    interest_exp=interest, ocf=adj_ocf_map[p], other_income=other,
                    sga=sga_val if use_sga else None)
                if zeroed:
                    verdict_adj = "不判"
                row["core_profit_cash_ratio"] = {
                    "core_profit": round(core_adj, 4),
                    "ratio": None if math.isnan(ratio_adj) else round(ratio_adj, 4),
                    "verdict": verdict_adj,
                    "verdict_reason": reason,
                    "zero_defaults": list(dict.fromkeys(zeroed)),
                    "ocf_source": "fin_sub_adjusted",
                    "reported_core_profit_cash_ratio": {
                        "core_profit": round(core_rep, 4),
                        "ratio": None if math.isnan(ratio_rep) else round(ratio_rep, 4),
                        "verdict": verdict_rep,
                    },
                }
            else:
                row["core_profit_cash_ratio"] = {
                    "core_profit": round(core_rep, 4),
                    "ratio": None if math.isnan(ratio_rep) else round(ratio_rep, 4),
                    "verdict": verdict_rep,
                    "verdict_reason": reason,
                    "zero_defaults": list(dict.fromkeys(zeroed)),
                }
        else:
            row["core_profit_cash_ratio"] = None

        funding = ("notes_payable accounts_payable contract_liab notes_receivable accounts_receivable prepayment contract_assets").split()
        raw_fargs = {f: (None if math.isnan(g(f)) else g(f)) for f in funding}
        # 预收/递延收入二选一（需求单 any_of(contract_liab|deferred_revenue)）：港美多列 deferred_revenue
        advances_from = "contract_liab" if raw_fargs["contract_liab"] is not None else None
        if raw_fargs["contract_liab"] is None and not math.isnan(g("deferred_revenue")):
            raw_fargs["contract_liab"] = g("deferred_revenue")
            advances_from = "deferred_revenue"
        row["zero_defaults"] = list(dict.fromkeys(zeroed))
        if all(v is None for v in raw_fargs.values()):
            row["operating_funding_advantage"] = None
            notes.append("funding: 经营性资金优势全部输入缺失")
        else:
            # 结构性不存在的资金优势科目（如港美无商业票据/CAS 合同资产）：缺则按 0.0 传并记 note，不进 zero_defaults；有值照常参与
            fargs = dict(raw_fargs)
            f_absent_hit = []
            for f in funding:
                if f in funding_absent and fargs[f] is None:
                    fargs[f] = 0.0
                    f_absent_hit.append(f)
            if f_absent_hit:
                notes.append(f"{spec['label']}无 {'/'.join(f_absent_hit)} 科目，经营性资金优势按结构性不存在（非缺值）处理")
            f_zero = list(dict.fromkeys(calc_layer2.treated_as_zero(**fargs)))
            adv, adv_ratio, label = calc_layer2.operating_funding_advantage(
                notes_payable=fargs["notes_payable"], accounts_payable=fargs["accounts_payable"],
                contract_liab=fargs["contract_liab"], notes_recv=fargs["notes_receivable"],
                accounts_recv=fargs["accounts_receivable"], prepayments=fargs["prepayment"],
                contract_assets=fargs["contract_assets"], rev=_at(rev, p, bio))
            row["operating_funding_advantage"] = {
                "advantage": round(adv, 4), "ratio": None if math.isnan(adv_ratio) else round(adv_ratio, 4),
                "label": label, "verdict": "不判" if f_zero else label,
                "advances_from": advances_from, "zero_defaults": f_zero}
            row["zero_defaults"] += f_zero
        cfs = ("operating_cash_flow", "investing_cash_flow", "financing_cash_flow")
        if any(math.isnan(g(f)) for f in cfs):
            row["cashflow_portrait"] = None
            missing += [f for f in cfs if math.isnan(g(f)) and f not in missing]
        else:
            pattern, name, warning = calc_layer2.cashflow_portrait(g(cfs[0]), g(cfs[1]), g(cfs[2]))
            row["cashflow_portrait"] = {"pattern": pattern, "name": name, "warning": warning}
        attr = ("minority_interest_income", "net_profit", "minority_interest_equity", "total_equity")
        if any(math.isnan(g(f)) for f in attr):
            row["attribution_structure_match"] = None
            missing += [f for f in attr if math.isnan(g(f))]
        else:
            pnl, eq, gap_pp, verdict = calc_layer2.attribution_structure_match(g(attr[0]), g(attr[1]), g(attr[2]), g(attr[3]))
            row["attribution_structure_match"] = {"pnl_share": None if math.isnan(pnl) else round(pnl, 4), "eq_share": None if math.isnan(eq) else round(eq, 4),
                                                  "gap_pp": None if math.isnan(gap_pp) else round(gap_pp, 4), "verdict": verdict}
        row["zero_defaults"] = list(dict.fromkeys(row["zero_defaults"]))
        row["missing"] = missing
        row["notes"] = notes
        row["warnings"] = row_warnings
        rows.append(row)
    return rows


_ANNUALIZE_BY_SUB = {"Q1": 4.0, "Q2": 2.0, "H1": 2.0, "Q3": 4.0 / 3.0, "Q4": 1.0, "H2": 1.0, "FY": 1.0}


def _layer1_signals(bundle, rev, periods, layer2_rows, spec=None, bio=None, adj_ocf_map=None):
    """[8/8] Layer 1 高危排雷信号固化体检（存贷双高 / 资产背离 / 利润四分法 / 净现比与分红覆盖）。"""
    bio = bio or _get_bundle_io()
    spec = spec or _market_spec(bundle)
    adj_ocf_map = adj_ocf_map or {}

    def _fy_dict(field):
        s = _fy(_ps(bundle, field, bio), bio)
        return {str(k): float(v) for k, v in s.items()}

    def _latest_val(field, p):
        v = _at(_ps(bundle, field, bio), p, bio)
        return None if math.isnan(v) else v

    latest_p = periods[-1] if periods else None
    fy_periods = [str(k) for k in _fy(rev, bio).index]
    prev_cash_p = fy_periods[-2] if (len(fy_periods) >= 2 and latest_p == fy_periods[-1]) else (
        fy_periods[-1] if (fy_periods and latest_p != fy_periods[-1]) else None
    )
    parts = bio.period_parts(latest_p) if latest_p else None
    ann_factor = _ANNUALIZE_BY_SUB.get(parts[1], 1.0) if parts else 1.0

    cash_debt = calc_layer1_signals.cash_debt_check(
        cash=_latest_val("cash_and_equivalents", latest_p) if latest_p else None,
        ibd=_latest_val("interest_bearing_debt", latest_p) if latest_p else None,
        short_debt=_latest_val("short_term_debt", latest_p) if latest_p else None,
        total_assets=_latest_val("total_assets", latest_p) if latest_p else None,
        interest_income=_latest_val("interest_income", latest_p) if latest_p else None,
        prev_cash=_latest_val("cash_and_equivalents", prev_cash_p) if prev_cash_p else None,
        annualize_factor=ann_factor,
    )

    rev_fy_map = {str(k): float(v) for k, v in _fy(rev, bio).items()}
    cost_fy_map = _fy_dict("operating_cost")
    ar_fy_map = _fy_dict("accounts_receivable")
    inv_fy_map = _fy_dict("inventory")

    ocf_latest = None
    if latest_p:
        ocf_latest = adj_ocf_map[latest_p] if latest_p in adj_ocf_map else _latest_val("operating_cash_flow", latest_p)

    asset_div = calc_layer1_signals.asset_divergence_check(
        rev_series=rev_fy_map,
        cost_series=cost_fy_map,
        ar_series=ar_fy_map,
        inv_series=inv_fy_map,
        goodwill=_latest_val("goodwill", latest_p) if latest_p else None,
        total_equity=_latest_val("total_equity", latest_p) if latest_p else None,
        other_recv=_latest_val("other_receivables", latest_p) if latest_p else None,
        cip=_latest_val("construction_in_progress", latest_p) if latest_p else None,
        prepay=_latest_val("prepayment", latest_p) if latest_p else None,
        deferred_exp=_latest_val("long_term_deferred_expenses", latest_p) if latest_p else None,
        total_assets=_latest_val("total_assets", latest_p) if latest_p else None,
        ocf_latest=ocf_latest,
    )

    latest_l2 = next((r for r in reversed(layer2_rows) if r["period"] == latest_p), None) if latest_p else None
    l2_core = (latest_l2.get("core_profit_cash_ratio") or {}) if latest_l2 else {}
    core_zero_defaults = [k for k in (l2_core.get("zero_defaults") or []) if k != "other_income"]
    if core_zero_defaults or l2_core.get("core_profit") is None:
        core_profit = None
    else:
        core_profit = l2_core.get("core_profit")
    profit_struct = calc_layer1_signals.profit_structure_check(
        core_profit=core_profit,
        total_profit=_latest_val("total_profit", latest_p) if latest_p else None,
        other_income=_latest_val("other_income", latest_p) if latest_p else None,
        investment_income=_latest_val("investment_income", latest_p) if latest_p else None,
        fair_value_change=_latest_val("fair_value_change", latest_p) if latest_p else None,
        asset_impairment=_latest_val("asset_impairment_loss", latest_p) if latest_p else None,
        credit_impairment=_latest_val("credit_impairment_loss", latest_p) if latest_p else None,
        deduct_profit=_latest_val("deduct_profit", latest_p) if latest_p else None,
        parent_net_profit=_latest_val("parent_net_profit", latest_p) if latest_p else None,
    )

    ocf_fy_map = _fy_dict("operating_cash_flow")
    for p_k, adj_v in adj_ocf_map.items():
        if p_k in ocf_fy_map:
            ocf_fy_map[p_k] = adj_v
    capex_fy_map = _fy_dict("capital_expenditure")
    fcf_fy_map = {
        p_k: ocf_fy_map[p_k] - abs(capex_fy_map[p_k])
        for p_k in ocf_fy_map
        if p_k in capex_fy_map
    }
    cash_div = calc_layer1_signals.cash_profit_and_dividend_check(
        ocf_series=ocf_fy_map,
        np_series=_fy_dict("net_profit"),
        capex_series=capex_fy_map,
        div_series=_fy_dict("dividends_paid"),
    )

    eq_fy = _fy_dict("total_equity")
    ibd_fy = _fy_dict("interest_bearing_debt")
    cash_fy = _fy_dict("cash_and_equivalents")
    roic_samples = []
    for p_k, fcf_v in fcf_fy_map.items():
        eq_v = eq_fy.get(p_k)
        rv_v = rev_fy_map.get(p_k) or 0.0
        if eq_v is None:
            continue
        ic_v = max(eq_v + (ibd_fy.get(p_k) or 0.0) - (cash_fy.get(p_k) or 0.0), abs(eq_v) * 0.25, rv_v * 0.06, 1e-4)
        roic_samples.append(fcf_v / ic_v)
    med_roic = None
    if roic_samples:
        rs = sorted(roic_samples)
        rn = len(rs)
        med_roic = rs[rn // 2] if rn % 2 == 1 else (rs[rn // 2 - 1] + rs[rn // 2]) / 2.0

    meta = bundle.get("meta") or {}
    trap_guards = calc_layer1_signals.value_trap_guards_check(
        goodwill=_latest_val("goodwill", latest_p) if latest_p else None,
        intangibles=_latest_val("intangible_assets", latest_p) if latest_p else None,
        total_equity=_latest_val("total_equity", latest_p) if latest_p else None,
        cash=_latest_val("cash_and_equivalents", latest_p) if latest_p else None,
        ibd=_latest_val("interest_bearing_debt", latest_p) if latest_p else None,
        fcf_series=fcf_fy_map,
        rev_series=rev_fy_map,
        fixed_assets=_latest_val("fixed_assets", latest_p) if latest_p else None,
        median_fcf_roic=med_roic,
        industry=str(meta.get("industry") or ""),
        sector=str(meta.get("sector") or ""),
        sub_industry=str(meta.get("sub_industry") or ""),
        company=str(meta.get("company") or ""),
    )

    return {
        "latest_period": latest_p,
        "cash_debt": cash_debt,
        "asset_divergence": asset_div,
        "profit_structure": profit_struct,
        "cash_profit_dividend": cash_div,
        "value_trap_guards": trap_guards,
    }


def _solvency(bundle, periods, gaps, spec=None, bio=None, adj_ocf_map=None):
    """[7/8] M5 排险·偿债能力分析逐期计算与跨期红灯汇总。"""
    bio = bio or _get_bundle_io()
    spec = spec or _market_spec(bundle)
    adj_ocf_map = adj_ocf_map or {}
    absent_fields = set(spec["core_absent_fields"])

    fields = (
        "cash_and_equivalents", "accounts_receivable", "current_assets", "current_liabilities",
        "inventory", "total_assets", "total_liabilities", "total_equity", "interest_bearing_debt",
        "operating_profit", "interest_expense", "operating_cash_flow", "capital_expenditure",
        "depreciation_amortization",
    )
    S = {f: _ps(bundle, f, bio) for f in fields}
    req_fields = [
        f for f in fields
        if f not in ("depreciation_amortization", "inventory")
        and not (f == "interest_expense" and f in absent_fields)
    ]

    rows = []
    for p in periods:
        def _val(f):
            v = _at(S[f], p, bio)
            return None if math.isnan(v) else v

        raw_ocf = _val("operating_cash_flow")
        ocf_used = adj_ocf_map[p] if p in adj_ocf_map else raw_ocf
        metrics = calc_solvency.solvency_metrics(
            cash=_val("cash_and_equivalents"),
            accounts_receivable=_val("accounts_receivable"),
            current_assets=_val("current_assets"),
            current_liabilities=_val("current_liabilities"),
            total_assets=_val("total_assets"),
            total_liabilities=_val("total_liabilities"),
            total_equity=_val("total_equity"),
            interest_bearing_debt=_val("interest_bearing_debt"),
            operating_profit=_val("operating_profit"),
            interest_expense=_val("interest_expense"),
            operating_cash_flow=ocf_used,
            capital_expenditure=_val("capital_expenditure"),
            depreciation_amortization=_val("depreciation_amortization"),
            inventory=_val("inventory"),
        )
        miss = [f for f in req_fields if _val(f) is None]
        if miss:
            gaps.append(f"solvency {p}: 缺 {'、'.join(miss)}")
        row = {"period": p, **metrics, "missing": miss}
        if p in adj_ocf_map:
            row["ocf_source"] = "fin_sub_adjusted"
            row["ocf_reported"] = None if raw_ocf is None else round(raw_ocf, 4)
            row["ocf_adjusted"] = round(adj_ocf_map[p], 4)
        else:
            row["ocf_source"] = "reported"
        rows.append(row)

    red_flags = calc_solvency.summarize_solvency_red_flags(rows)
    return {"periods": rows, "red_flags": red_flags}


def _fin_sub_ocf(bundle, periods, fin_sub_map, bio=None):
    """按财务子公司四科目明细对命中的期间还原经营现金流，返回 (fin_sub_ocf_dict, adj_ocf_by_period)。"""
    if not fin_sub_map:
        return None, {}
    bio = bio or _get_bundle_io()
    norm_map = {}
    for k, v in fin_sub_map.items():
        norm_map[bio.canonical_period(k) or k] = v

    ocf_s = _ps(bundle, "operating_cash_flow", bio)
    fin_sub_out = {}
    adj_ocf_map = {}
    for p in periods:
        if p not in norm_map:
            continue
        raw_ocf = _at(ocf_s, p, bio)
        if math.isnan(raw_ocf):
            continue
        rec = norm_map[p]
        adj = calc_fin_sub_ocf.adjust_ocf(
            ocf=raw_ocf,
            customer_deposits_net=rec["customer_deposits_net"],
            customer_loans_net=rec["customer_loans_net"],
            central_bank_deposits_net=rec["central_bank_deposits_net"],
            interbank_lending_net=rec["interbank_lending_net"],
        )
        fin_sub_out[p] = adj
        adj_ocf_map[p] = adj["ocf_adjusted"]
    return fin_sub_out, adj_ocf_map


def _volatility(bundle, gaps, bio=None):
    bio = bio or _get_bundle_io()
    out = {"roe": None, "close": None, "roe_points": 0, "close_points": 0, "freq": None}
    pn, pe = _fy(_ps(bundle, "parent_net_profit", bio), bio), _fy(_ps(bundle, "parent_equity", bio), bio)
    roe = (pn / pe.replace(0, NAN)).dropna()
    out["roe_points"] = int(len(roe))
    r = calc_volatility.calculate({"roe": roe})
    if r.empty:
        gaps.append("volatility.roe: 归母净利 / 归母权益 FY 序列不足或均值为 0")
    else:
        out["roe"] = round(float(r.iloc[-1]), 6)
    ms = (bundle.get("market_series") or {}).get("close") or {}
    out["freq"] = ms.get("freq")
    close = make_series({d: (NAN if v is None else v) for d, v in bio.market_series(bundle, "close")}, dtype=float).dropna()
    out["close_points"] = int(len(close))
    r = calc_volatility.calculate({"roe": close})  # 通用变异系数：键名 roe 只是计算器约定的输入键
    if r.empty:
        gaps.append("volatility.close: market_series.close 不足 2 点或均值为 0")
    else:
        out["close"] = round(float(r.iloc[-1]), 6)
    return out


def run(bundle, fin_sub_map=None):
    bio = _get_bundle_io()
    meta = bundle.get("meta", {})
    spec = _market_spec(bundle)
    rev_field = _pick_revenue(bundle, spec, bio)
    rev = _ps(bundle, rev_field, bio)
    rev_fy = _fy(rev, bio)
    through = bio.canonical_period(meta.get("data_through")) or meta.get("data_through")
    periods = list(rev_fy.index) + ([through] if through and through not in rev_fy.index else [])
    gaps = []

    fin_sub_out, adj_ocf_map = _fin_sub_ocf(bundle, periods, fin_sub_map, bio)
    layer2 = _layer2(bundle, rev, periods, spec=spec, bio=bio, adj_ocf_map=adj_ocf_map)
    # 缺口汇总必须并入逐字段 missing 与按 0 计输入；市场结构性说明（非缺值 note）不计作缺口
    zero_map = {}
    for row in layer2:
        funding_gaps = [n for n in row["notes"] if n.startswith("funding:")]
        gap_fields = row["missing"] + funding_gaps
        chunks = []
        if gap_fields:
            chunks.append(f"缺 {'、'.join(gap_fields)}")
        if row["zero_defaults"]:  # 按 0 计的输入同样是缺口：不点名就会把系统性低估藏起来
            chunks.append(f"按0计 {'、'.join(row['zero_defaults'])}")
        if chunks:
            gaps.append(f"layer2 {row['period']}: " + "；".join(chunks))
        for f in row["zero_defaults"]:
            zero_map.setdefault(f, []).append(row["period"])

    solvency = _solvency(bundle, periods, gaps, spec=spec, bio=bio, adj_ocf_map=adj_ocf_map)
    layer1_signals = _layer1_signals(bundle, rev, periods, layer2, spec=spec, bio=bio, adj_ocf_map=adj_ocf_map)
    warnings = [w for row in layer2 for w in row.get("warnings", ())]

    result = {
        "company": meta.get("company"), "code": meta.get("code"), "market": meta.get("market"),
        "data_through": through, "revenue_field": rev_field,
        "amount_unit": currency_unit_suffix(meta.get("currency")),
        "cagr": _cagr(rev_fy, gaps),
        "asset_turnover": _rows(calc_asset_turnover.calculate({"total_revenue": rev_fy, "total_assets": _fy(_ps(bundle, "total_assets", bio), bio)})),
        "receivable_turnover": _rows(calc_receivable_turnover.calculate({"total_revenue": rev_fy, "accounts_receivable": _fy(_ps(bundle, "accounts_receivable", bio), bio)})),
        "cash_conversion": _cash_conversion(bundle, rev_fy, gaps, spec=spec, bio=bio),
        "layer2": layer2,
        "volatility": _volatility(bundle, gaps, bio=bio),
        "solvency": solvency,
        "layer1_signals": layer1_signals,
        "fin_sub_ocf": fin_sub_out,
        "gaps": gaps,
        "zero_defaults": zero_map,
        "warnings": warnings,
    }
    for k in ("asset_turnover", "receivable_turnover"):
        if not result[k]:
            gaps.append(f"{k}: 分子或分母 FY 序列缺失")
    return result


def _fmt(v, pct=False, nd=2):
    if v is None:
        return "—"
    return f"{v:.{nd}%}" if pct else f"{v:.{nd}f}"


def _print(r):
    print(f"== risk-scan run_bundle · {r['company']} {r['code']} · data_through {r['data_through']} · 金额单位 {r['amount_unit']} · 营收字段 {r['revenue_field']}")
    c = r["cagr"]
    print(f"[1/8] CAGR（FY 营收）: {_fmt(c['value'] if c else None, pct=True)}" + (f"（{c['start']}→{c['end']}，{c['n_years']} 年）" if c else ""))
    print("[2/8] 资产周转率（营收÷总资产，FY）: " + (" · ".join(f"{x['period']} {_fmt(x['value'])}" for x in r["asset_turnover"]) or "—"))
    print("[3/8] 应收周转率（营收÷应收账款，FY）: " + (" · ".join(f"{x['period']} {_fmt(x['value'])}" for x in r["receivable_turnover"]) or "—"))
    cc = r["cash_conversion"]
    print(f"[4/8] 收现比（基准 {cc['basis'].get(r['market'], '—')}）直接法 cash_from_sales÷营收: "
          + (" · ".join(f"{x['period']} {_fmt(x['value'])}" for x in cc["direct"]) or "—"))
    print(f"      近似法（应收/递延收入变动还原，递延收入取 {cc['deferred_from']}）: "
          + (" · ".join(f"{x['period']} {_fmt(x['value'])}" for x in cc["approx"]) or "—"))
    if r.get("fin_sub_ocf"):
        print("      财务子公司 OCF 还原（流入侧减、流出侧加）:")
        for p, adj in r["fin_sub_ocf"].items():
            print(f"        {p}: 表观 {_fmt(adj['ocf_reported'])} → 还原 {_fmt(adj['ocf_adjusted'])}（差额 {adj['delta']:+.2f}）")
    print("[5/8] Layer 2（逐年 + 最新期）:")
    for row in r["layer2"]:
        core, fund, port, attr = (row[k] for k in ("core_profit_cash_ratio", "operating_funding_advantage", "cashflow_portrait", "attribution_structure_match"))
        parts = [f"  {row['period']}"]
        if core:
            adj_tag = ""
            if core.get("ocf_source") == "fin_sub_adjusted":
                rep = core.get("reported_core_profit_cash_ratio") or {}
                adj_tag = f"〔财务子公司还原；表观 {_fmt(rep.get('ratio'))}〕"
            line = (f"核心利润 {_fmt(core['core_profit'], nd=1)} · 获现率 {_fmt(core['ratio'])}（{core['verdict']}）"
                    + adj_tag
                    + (f"〔{core['verdict_reason']}〕" if core.get("verdict_reason") else ""))
        else:
            line = "核心利润 —"
        parts.append(line)
        if fund:
            fund_tag = fund["label"] + ("；不判" if fund.get("verdict") == "不判" else "")
            parts.append(f"资金优势 {fund['advantage']:+.1f}（占营收 {_fmt(fund['ratio'], pct=True)}，{fund_tag}）")
        else:
            parts.append("资金优势 —")
        parts.append(f"肖像 {port['pattern']} {port['name']}{'⚠' if port['warning'] else ''}" if port else "肖像 —")
        parts.append(f"归属 损益占比 {_fmt(attr['pnl_share'], pct=True)} vs 权益占比 {_fmt(attr['eq_share'], pct=True)}（缺口 {_fmt(attr['gap_pp'])}pp，{attr['verdict']}）" if attr else "归属 —")
        tail = ""
        if row["missing"]:
            tail += f"  ［缺: {', '.join(row['missing'])}］"
        if row["notes"]:
            tail += f"  ［注: {'; '.join(row['notes'])}］"
        if row["zero_defaults"]:  # 按 0 计入的输入 → 该行判定不给分
            tail += f"  ⚠按0计: {', '.join(row['zero_defaults'])}"
        print(" · ".join(parts) + tail)
    v = r["volatility"]
    print(f"[6/8] 波动率（变异系数）: ROE {_fmt(v['roe'])}（{v['roe_points']} 个 FY）· 收盘价 {_fmt(v['close'])}（{v['close_points']} 个{v['freq'] or '?'}点）")
    sol = r["solvency"]
    print("[7/8] 排险·偿债能力:")
    for row in sol["periods"]:
        cr = row["cash_ratio"]
        dta = row["debt_to_asset"]
        ic = row["interest_coverage"]
        oi = row["ocf_to_ibd"]
        fcf = row["fcf"]
        src_tag = "〔还原OCF〕" if row.get("ocf_source") == "fin_sub_adjusted" else ""
        print(
            f"  {row['period']}{src_tag} · 现金比 {_fmt(cr['value'])}（{cr['verdict']}）"
            f" · 负债率 {_fmt(dta['value'], pct=True)}（{dta['verdict']}）"
            f" · 利息保障 {_fmt(ic['value'])}（{ic['verdict']}）"
            f" · OCF/有息 {_fmt(oi['value'])}（{oi['verdict']}）"
            f" · FCF {_fmt(fcf['value'], nd=1)}（{fcf['verdict']}）"
        )
    if sol["red_flags"]:
        print("  排险红灯: " + "；".join(sol["red_flags"]))
    l1 = r.get("layer1_signals") or {}
    cd = l1.get("cash_debt") or {}
    ad = l1.get("asset_divergence") or {}
    ps = l1.get("profit_structure") or {}
    cpd = l1.get("cash_profit_dividend") or {}
    print(f"[8/8] Layer 1 自动体检（最新期 {l1.get('latest_period') or '—'}）:")
    cy = cd.get("cash_yield") or {}
    ann_tag = "(年化)" if abs((cy.get("annualize_factor") or 1.0) - 1.0) > 1e-9 else ""
    print(
        f"  存贷与现金: 现金/总资产 {_fmt(cd.get('cash_to_assets'), pct=True)} · 有息负债/总资产 {_fmt(cd.get('ibd_to_assets'), pct=True)}"
        f" · 存贷双高={'是' if cd.get('dual_high') else ('否' if cd.get('dual_high') is False else '—')}"
        f" · 现金收益率 {_fmt(cy.get('value'), pct=True)}{ann_tag}（{cy.get('verdict', '—')}）→ {cd.get('verdict', '—')}"
    )
    def _fmt_flag(item):
        item = item or {}
        s = _fmt(item.get("value"), pct=True)
        v = item.get("verdict")
        return f"{s}（{v}）" if v in ("关注", "不合格") else s

    bloat = ad.get("bloat") or {}
    trap = ad.get("inventory_trap") or {}
    inv_t = ad.get("inventory_turnover") or []
    inv_t_tail = " · ".join(f"{x['period']} {_fmt(x['value'])}" for x in inv_t[-3:]) or "—"
    extra_gaps = []
    for label_g, key_g in (("应收增速差", "ar_rev_growth_gap"), ("存货增速差", "inv_rev_growth_gap")):
        g_item = ad.get(key_g) or {}
        if g_item.get("verdict") in ("关注", "不合格"):
            p_tag = f"({g_item['period']})" if g_item.get("period") else ""
            extra_gaps.append(f" · {label_g}{p_tag} {_fmt_flag(g_item)}")
    print(
        f"  资产与存货: 存货周转(近3年) {inv_t_tail}"
        f" · 商誉/权益 {_fmt_flag(bloat.get('goodwill_to_equity'))}"
        f" · 其他应收/资产 {_fmt_flag(bloat.get('other_recv_to_assets'))}"
        f" · 在建/资产 {_fmt_flag(bloat.get('cip_to_assets'))}"
        f" · 预付/资产 {_fmt_flag(bloat.get('prepay_to_assets'))}"
        f" · 长期待摊/资产 {_fmt_flag(bloat.get('deferred_exp_to_assets'))}"
        + "".join(extra_gaps)
        + f" · 存货陷阱={trap.get('label', '—')}（{trap.get('verdict', '—')}）"
    )
    dr = ps.get("deduct_ratio") or {}
    print(
        f"  利润结构: 核心利润占比 {_fmt(ps.get('core_share'), pct=True)} · 四分法={ps.get('quadrant', '—')}（{ps.get('verdict', '—')}）"
        f" · 扣非占比 {_fmt(dr.get('value'), pct=True)}（{dr.get('verdict', '—')}）"
    )
    ocf_np_rows = cpd.get("ocf_to_net_profit") or []
    ocf_np_tail = " · ".join(f"{x['period']} {_fmt(x['value'])}" for x in ocf_np_rows[-3:]) or "—"
    div = cpd.get("dividend") or {}
    print(
        f"  净现比与分红: 净现比(近3年) {ocf_np_tail}（{cpd.get('ocf_np_verdict', '—')}）"
        f" · 分红({div.get('period') or '—'}) 分红率 {_fmt(div.get('payout_ratio'), pct=True)} · FCF覆盖 {_fmt(div.get('fcf_coverage'))}（{div.get('verdict', '—')}）"
    )
    vtg = l1.get("value_trap_guards") or {}
    if vtg:
        gw_g = vtg.get("goodwill_fcf_payback") or {}
        saw_g = vtg.get("heavy_asset_fcf_sawtooth") or {}
        fin_g = vtg.get("financial_insurer_gate") or {}
        ex_tag = "(回购缩表免疫)" if gw_g.get("buyback_equity_shrink_exempt") else ""
        gw_miss_tag = (
            "[缺商誉仅计无形]"
            if (gw_g.get("goodwill_missing") and gw_g.get("intangibles_included"))
            else ("[缺商誉]" if gw_g.get("goodwill_missing") else "")
        )
        print(
            f"  价值陷阱门: 商誉+无形偿付 {_fmt(gw_g.get('payback_years'))}年{ex_tag}{gw_miss_tag}（{gw_g.get('verdict', '—')}）"
            f" · 重资产FCF锯齿 峰谷比 {_fmt(saw_g.get('peak_to_trough_ratio'))}（{saw_g.get('verdict', '—')}）"
            f" · 类金融/医保门={'命中' if fin_g.get('is_financial_or_insurer') else '否'}（{fin_g.get('verdict', '—')}）"
        )
    if r.get("warnings"):
        print("异常告警:")
        for w in r["warnings"]:
            print(f"  ⚠ {w}")
    if r.get("zero_defaults"):
        print("按 0 计的字段清单（缺值不得按 0 计；涉及行的 verdict 已降级为不判）:")
        for f, periods in r["zero_defaults"].items():
            shown = "、".join(periods[:3]) + (f" 等 {len(periods)} 期" if len(periods) > 3 else "")
            print(f"  {f}: {shown}")
    print("缺口: " + ("；".join(r["gaps"]) if r["gaps"] else "无"))


def _clean(o):
    """NaN / numpy 标量 → 可直接 json.dumps 的原生值。"""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, float) and not math.isfinite(o):
        return None
    if hasattr(o, "item"):
        return _clean(o.item())
    return o


def _read_bundle_market(bundle_path):
    """尝试从数据包读出规范化市场（cn/hk/us）；读不到或不合法返回 None。"""
    try:
        doc = json.loads(Path(bundle_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    meta = doc.get("meta") if isinstance(doc, dict) else None
    raw = meta.get("market") if isinstance(meta, dict) else None
    if not isinstance(raw, str):
        return None
    norm = raw.strip().lower()
    return norm if norm in SUPPORTED_MARKETS else None


def preflight(bundle_path, max_names=10):
    """通过 scripts/validate_market.py 按 meta.market 自动路由校验数据包；不合规则打印缺口清单并返回 False。"""
    proc = subprocess.run(
        [sys.executable, str(VALIDATE_MARKET), str(bundle_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode == 0:
        return True
    combined = proc.stdout + proc.stderr
    names = list(dict.fromkeys(_MISSING_RE.findall(combined)))
    print("[预检] 本包不满足 risk-scan 需求单，先补数据再跑：", file=sys.stderr)
    if names:
        shown = names[:max_names]
        more = "" if len(names) <= max_names else f" 等 {len(names)} 个"
        print(f"  缺字段：{'、'.join(shown)}{more}", file=sys.stderr)
    else:
        err_lines = [l for l in combined.splitlines() if l.startswith("[ERROR]") or l.startswith("ERROR")]
        if err_lines:
            print("  " + "\n  ".join(err_lines)[:1500], file=sys.stderr)
    last = [l for l in proc.stdout.splitlines() if l.strip()][-1:] or []
    for l in last:
        print("  " + l.strip(), file=sys.stderr)
    market = _read_bundle_market(bundle_path)
    dst_req = (
        f"skills/risk-scan/markets/{market}/requirements.md"
        if market
        else "skills/risk-scan/markets/<cn|hk|us>/requirements.md"
    )
    print(f"  差集怎么算：python3 ../invest-shared/scripts/requirements_diff.py <bundle> "
          f"--src <生产者需求单> --dst {dst_req}", file=sys.stderr)
    return False


def _load_run_logger():
    try:
        rl_path = require_shared_scripts_dir() / "run_logger.py"
    except Exception:
        return None
    if not rl_path.is_file():
        return None
    alias = "invest_shared_run_logger"
    if alias in sys.modules:
        return sys.modules[alias]
    try:
        spec = importlib.util.spec_from_file_location(alias, rl_path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[alias] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def main(argv=None):
    _t0 = time.monotonic()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bundle")
    ap.add_argument("--json", action="store_true", help="输出结构化 JSON")
    ap.add_argument("--skip-validate", action="store_true",
                    help="跳过 risk-scan 分市场需求单预检（默认开；跳过时缺口按既有「按 0 计」口径处理）")
    ap.add_argument("--check-only", action="store_true",
                    help="仅运行分市场预检（合规 exit 0，不合规 exit 2），不跑下游计算")
    ap.add_argument("--fin-sub-file", default=None,
                    help="含财务子公司四科目明细 JSON 路径（传入后同步还原 OCF、获现率与偿债现金流覆盖）")
    ap.add_argument("--text-out", default=None,
                    help="可选：在 --json 模式下同时将格式化文本报告写入指定路径（避免重复执行）")
    a = ap.parse_args(argv)

    try:
        bio = _get_bundle_io()
    except RuntimeError as e:
        print(f"环境错误: {e}", file=sys.stderr)
        return 2

    if a.check_only:
        if not preflight(a.bundle):
            return 2
        if a.json:
            print(json.dumps({"ok": True, "bundle": str(a.bundle)}, ensure_ascii=False))
        else:
            print(f"[预检] 通过: {a.bundle}")
        return 0

    if not a.skip_validate and not preflight(a.bundle):
        rl = _load_run_logger()
        if rl is not None:
            logger = rl.RunLogger(layer="calc", component="risk-scan.run_bundle")
            if logger.enabled:
                logger.emit(
                    "calc.preflight",
                    level="ERROR",
                    status="fail",
                    reason_code="VALIDATION_FAILED",
                    duration_ms=(time.monotonic() - _t0) * 1000.0,
                    detail={"bundle": str(a.bundle)},
                )
        return 2

    fin_sub_map = None
    if a.fin_sub_file:
        try:
            fin_sub_map = calc_fin_sub_ocf.load_fin_sub_file(a.fin_sub_file)
        except (OSError, ValueError) as e:
            print(f"财务子公司明细读入失败: {e}", file=sys.stderr)
            return 2

    try:
        bundle = bio.load_bundle(a.bundle)
    except (OSError, ValueError) as e:
        print(f"读入失败: {e}", file=sys.stderr)
        return 2
    result = _clean(run(bundle, fin_sub_map=fin_sub_map))
    rl = _load_run_logger()
    if rl is not None:
        logger = rl.RunLogger(
            layer="calc",
            component="risk-scan.run_bundle",
            symbol=str(result.get("code") or ""),
            period=str(result.get("data_through") or ""),
        )
        if logger.enabled:
            gaps_list = result.get("gaps") or []
            zero_map = result.get("zero_defaults") or {}
            warn_list = result.get("warnings") or []
            vtg = ((result.get("layer1_signals") or {}).get("value_trap_guards") or {})
            vtg_hits = [k for k, v in vtg.items() if isinstance(v, dict) and v.get("verdict") in ("红灯", "关注", "警告", "触发")] if isinstance(vtg, dict) else []
            if zero_map:
                level, status, rc = "WARN", "warn", "ZERO_DEFAULT_DEGRADED"
            elif gaps_list:
                level, status, rc = "WARN", "warn", "MISSING_REQUIRED_FIELD"
            else:
                level, status, rc = "INFO", "ok", ""
            logger.emit(
                "calc.risk_bundle",
                level=level,
                status=status,
                reason_code=rc,
                duration_ms=(time.monotonic() - _t0) * 1000.0,
                metrics={
                    "gaps_count": len(gaps_list),
                    "zero_defaults_count": len(zero_map),
                    "warnings_count": len(warn_list),
                    "value_trap_count": len(vtg_hits),
                    "has_fin_sub": bool(fin_sub_map),
                },
                detail={
                    "zero_default_fields": sorted(str(k) for k in zero_map.keys()) if isinstance(zero_map, dict) else [],
                    "value_trap_hits": vtg_hits,
                },
            )
    if a.text_out:
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            _print(result)
        with open(a.text_out, "w", encoding="utf-8") as fh:
            fh.write(buf.getvalue())
    if a.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        _print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
