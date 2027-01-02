#!/usr/bin/env python3
"""三层滚动窗口计算引擎（1Q 主重 / 4Q TTM 次之 / 前两年年报趋势，纯标准库 Python 3.10 兼容）。

口径与防坑硬规则（references/rules-numeric.md & rules-methodology.md）：
1. TTM 锁定公式：YTD(t) + FY(上年) − YTD(t−4)（年报 FY 天然等于本年报本身）；
   - Q1：追溯 3 季（与 FY₋₁ 重叠 3 季）；
   - H1：显式拼接去年 H2（FY₋₁ − H1₋₁，与 FY₋₁ 重叠 2 季），纯半年报港股无需强拆 Q2；
   - Q3：追溯 1 季（与 FY₋₁ 重叠 1 季）；
   - FY：天然一整年（重叠 0 季）。
2. TTM 较 FY₋₁ 存在重叠，仅标「较 FY₋₁ 变动」，严禁误称同比增速（YoY 主看 1Q 对上年同季，及 FY₋₁ 对 FY₋₂）。
3. TTM 比率一律按「TTM 分子 ÷ TTM 分母」重算，严禁对 4 个单季比率取算术平均。
4. 季报缺现金流量表（如港股自愿季报）严格隔离截面：现金流止步最近完整截面，严禁跨截面拿 TTM 利润除旧截面 OCF 算获现率。
5. DSO / DIO 周转天数改用 TTM 营收 / TTM 成本作分母。
"""
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))
import market_specs  # noqa: E402

_SHARED_SCRIPTS = market_specs.require_shared_scripts_dir()
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))
from bundle_io import (  # noqa: E402
    PERIOD_NAMES,
    canonical_period,
    parse_period,
    period_key,
    prev_year,
    revenue_for_ratios,
)
from _calc_core import (  # noqa: E402
    ACCRUAL_TAG,
    CAPEX_ACCRUAL_FIELD,
    CAPEX_FIELD,
    NA_MISS,
    _capex_with_basis,
    _first_known_cell,
    _money_suffix,
    _pct,
    _periods,
    _same_order_keys,
    _value,
    calc_core_profit,
    calc_fcf,
    calc_gross_margin,
    safe_div,
    sq_missing_base_note,
)
from _quality_checks import (  # noqa: E402
    _BRIDGE_ABSENT_MAP,
    _BRIDGE_ITEMS,
    _BRIDGE_SIGN_CHECK_FIELDS,
)

# 除 revenue 与 capex（单独做口径锁定）外，参与全科单季/TTM 运算的标准流量字段
_FLOW_STD_FIELDS = (
    "operating_cost",
    "tax_surcharge",
    "sell_expense",
    "admin_expense",
    "sga_expense",
    "rd_expense",
    "interest_expense",
    "operating_profit",
    "parent_net_profit",
    "net_profit",
    "minority_interest_income",
    "operating_cash_flow",
    "financing_cash_flow",
)

_OVERLAP_BY_ORDER = {1: 3, 2: 2, 3: 1, 4: 0}


def _keys_for(year, order):
    return [period_key(year, n) for n in PERIOD_NAMES[order]]


def _rev_in_keys(bundle, keys, rev_field):
    if rev_field:
        val = _first_known_cell(bundle, (rev_field,), keys)[0]
        mkt = market_specs.normalize_market(((bundle or {}).get("meta") or {}).get("market"))
        if mkt == "cn" and rev_field == "operating_revenue" and val is not None and val > 0:
            tot = _first_known_cell(bundle, ("total_revenue",), keys)[0]
            if tot is not None and tot > 0 and val < tot * 0.5:
                return tot, "total_revenue"
        return val, rev_field
    return revenue_for_ratios(bundle, keys)


def _eval_rates(vals, market, money, label_period):
    """由同口径流量 dict（基本货币单位）计算核心利润、七档比率与负费用告警。"""
    spec = market_specs.get_market_spec(market)
    absent = set(spec["core_absent_keys"])
    rev = vals.get("revenue")
    cost = vals.get("operating_cost")
    tax = vals.get("tax_surcharge")
    sell = vals.get("sell_expense")
    admin = vals.get("admin_expense")
    sga = vals.get("sga_expense")
    rd = vals.get("rd_expense")
    int_exp = vals.get("interest_expense")
    parent_np = vals.get("parent_net_profit")

    warnings = []
    if rev is None or rev == 0:
        return {k: None for k, _ in _BRIDGE_ITEMS}, None, None, [], warnings

    val_map = {
        "operating_cost": cost,
        "tax_surcharge": tax,
        "sell_expense": sell,
        "admin_expense": admin,
        "sga_expense": sga,
        "rd_expense": rd,
        "interest_expense": int_exp,
    }
    neg_hits = [
        f"{fname}({flabel})={val_map[fname] / 1e8:.2f}{money}"
        for fname, flabel in _BRIDGE_SIGN_CHECK_FIELDS
        if val_map[fname] is not None and val_map[fname] < 0
    ]
    if neg_hits:
        warnings.append(
            f"{label_period} 存在负成本/费用项 [{', '.join(neg_hits)}]，"
            "请核对数据源正负号口径；比率按原值计算"
        )

    opex_rate = None
    opex_basis = None
    if sga is not None:
        opex_rate = _pct(sga, rev)
        opex_basis = "sga"
    elif sell is not None and admin is not None:
        opex_rate = _pct(sell + admin, rev)
        opex_basis = "sell+admin"

    core_info = calc_core_profit(
        {
            "rev": rev,
            "cost": cost,
            "tax_surcharge": tax,
            "sell_exp": sell,
            "admin_exp": admin,
            "sga": sga,
            "rd": rd,
            "int_exp": int_exp,
        },
        market,
    )
    if core_info.get("warning"):
        warnings.append(f"{label_period}: {core_info['warning']}")
    core_val = core_info["value"]
    rates = {
        "gross_margin": calc_gross_margin(rev, cost),
        "tax_surcharge_rate": None if "tax_surcharge" in absent else _pct(tax, rev),
        "opex_rate": opex_rate,
        "rd_rate": _pct(rd, rev),
        "int_exp_rate": None if "int_exp" in absent else _pct(int_exp, rev),
        "core_profit_margin": _pct(core_val, rev) if core_val is not None else None,
        "parent_net_margin": _pct(parent_np, rev),
    }
    return rates, opex_basis, core_val, core_info.get("missing") or [], warnings


def _build_margin_bridge(cur_eval, prev_eval, market, cur_label, prev_label, rev_field):
    spec = market_specs.get_market_spec(market)
    absent = set(spec["core_absent_keys"])
    cur_rates, cur_opex, _, _, cur_warn = cur_eval
    prev_rates, prev_opex, _, _, prev_warn = prev_eval
    items = []
    for key, label in _BRIDGE_ITEMS:
        absent_key = _BRIDGE_ABSENT_MAP.get(key)
        c_val = cur_rates.get(key)
        p_val = prev_rates.get(key)
        if absent_key in ("tax_surcharge", "int_exp") and absent_key in absent:
            exempt, exempt_reason = True, "该市场无此科目，不报缺"
        elif absent_key == "rd" and "rd" in absent and c_val is None and p_val is None:
            exempt, exempt_reason = True, "研发未单列（已含于一般及行政开支），不报缺"
        else:
            exempt, exempt_reason = False, None
        if key == "opex_rate" and cur_opex and prev_opex and cur_opex != prev_opex:
            delta_pp = None
        elif c_val is not None and p_val is not None:
            delta_pp = c_val - p_val
        else:
            delta_pp = None
        items.append({
            "key": key,
            "label": label,
            "curr": c_val,
            "prev": p_val,
            "delta_pp": delta_pp,
            "exempt": exempt,
            "exempt_reason": exempt_reason,
        })
    return {
        "period": cur_label,
        "prev_period": prev_label,
        "market": market,
        "rev_field": rev_field,
        "opex_basis": cur_opex,
        "items": items,
        "warnings": list(cur_warn) + list(prev_warn),
    }


def _extract_period_flow(bundle, year, order, rev_field, market):
    """取单个法定累计期（year, order）的全科流量 dict。"""
    keys = _keys_for(year, order)
    rev, used_rev_field = _rev_in_keys(bundle, keys, rev_field)
    out = {"revenue": rev, "revenue_field": used_rev_field}
    for f in _FLOW_STD_FIELDS:
        out[f] = _first_known_cell(bundle, (f,), keys)[0]
    if out.get("interest_expense") is not None:
        out["int_exp_basis"] = "interest_expense"
    elif market == "hk":
        fin_exp = _first_known_cell(bundle, ("finance_expense",), keys)[0]
        if fin_exp is not None:
            if fin_exp < 0:
                # HKFRS 利润表「財務開支/財務成本/融資成本」以括号列示净费用（抽取为负），取 -fin_exp 转为正数费用
                out["interest_expense"] = -fin_exp
                out["int_exp_basis"] = "finance_expense"
                out["int_exp_fallback_from_finance"] = True
            else:
                # 净财务收益（fin_exp >= 0）：严禁按费用扣减，利息费用按 0 计并显式打标
                out["interest_expense"] = 0.0
                out["int_exp_basis"] = "finance_net_income"
                out["int_exp_fallback_from_finance"] = True
        else:
            out["int_exp_basis"] = None
    else:
        out["int_exp_basis"] = None
    capex_v, capex_basis = _capex_with_basis(bundle, keys)
    out["capital_expenditure"] = capex_v
    out["capex_basis"] = capex_basis
    return out


def _single_period_diff(bundle, year, order, rev_field, market, mode):
    """按 mode（quarter 或 semiannual）计算单期全科流量。"""
    cur_keys = _keys_for(year, order)
    cur_flow = _extract_period_flow(bundle, year, order, rev_field, market)
    notes = {}
    if mode == "semiannual":
        if order == 2:
            vals = dict(cur_flow)
        elif order == 4:
            prev_flow = _extract_period_flow(bundle, year, 2, rev_field, market)
            vals = _subtract_flows(cur_flow, prev_flow, market, cur_keys[0], "缺 H1 半年报，无法倒算下半年 H2", notes)
        else:
            vals = dict(cur_flow)
    else:
        if order == 1:
            vals = dict(cur_flow)
        else:
            prev_flow = _extract_period_flow(bundle, year, order - 1, rev_field, market)
            base_note = sq_missing_base_note(order)
            vals = _subtract_flows(cur_flow, prev_flow, market, cur_keys[0], base_note, notes)

    if vals.get("operating_cash_flow") is None and "operating_cash_flow" not in notes:
        if market_specs.is_hk_quarter(market, cur_keys[0]):
            notes["operating_cash_flow"] = "港股季报未披露现金流量表"

    vals["gross_profit"] = (
        vals["revenue"] - vals["operating_cost"]
        if vals.get("revenue") is not None and vals.get("operating_cost") is not None
        else None
    )
    vals["free_cash_flow"] = calc_fcf(vals.get("operating_cash_flow"), vals.get("capital_expenditure"))
    vals["fcf_basis"] = vals.get("capex_basis") if vals["free_cash_flow"] is not None else None
    if vals["free_cash_flow"] is None:
        for k in ("operating_cash_flow", CAPEX_FIELD):
            if k in notes:
                notes["free_cash_flow"] = notes[k]
                break
    return vals, notes


def _subtract_flows(cur_flow, prev_flow, market, cur_period_key, base_note, notes):
    """同口径累计相减（cur − prev）；CapEx 要求两端同口径，港股 H1/FY 禁回退计提。"""
    out = {"revenue_field": cur_flow.get("revenue_field")}
    for f in ("revenue",) + _FLOW_STD_FIELDS:
        cv, pv = cur_flow.get(f), prev_flow.get(f)
        if cv is not None and pv is None and base_note:
            notes[f] = base_note
        out[f] = None if (cv is None or pv is None) else (cv - pv)

    # CapEx 同口径相减
    c_cap, c_basis = cur_flow.get("capital_expenditure"), cur_flow.get("capex_basis")
    p_cap, p_basis = prev_flow.get("capital_expenditure"), prev_flow.get("capex_basis")
    allow_accrual = not (market == "hk" and not market_specs.capex_allows_accrual("hk", cur_period_key))
    if c_cap is not None and p_cap is not None and c_basis == p_basis and (c_basis == "cash" or allow_accrual):
        out["capital_expenditure"] = c_cap - p_cap
        out["capex_basis"] = c_basis
    else:
        out["capital_expenditure"] = None
        out["capex_basis"] = None
        if c_cap is not None and p_cap is None and base_note:
            notes[CAPEX_FIELD] = base_note
    return out


def _enrich_flow_metrics(vals, market, money, label_period):
    """把核心利润、毛利率、利润率与获现率挂到 vals 上，返回 eval 五元组。"""
    ev = _eval_rates(vals, market, money, label_period)
    rates, _, core_val, core_missing, _ = ev
    vals["core_profit"] = core_val
    vals["core_missing"] = core_missing
    vals["gross_margin"] = rates["gross_margin"]
    vals["core_profit_margin"] = rates["core_profit_margin"]
    vals["parent_net_margin"] = rates["parent_net_margin"]
    vals["ocf_to_core"] = safe_div(vals.get("operating_cash_flow"), core_val)
    vals["ocf_to_parent"] = safe_div(vals.get("operating_cash_flow"), vals.get("parent_net_profit"))
    return ev


def _pct_map(cur_vals, base_vals):
    keys = ("revenue", "gross_profit", "core_profit", "parent_net_profit", "operating_cash_flow", "free_cash_flow")
    out = {}
    for k in keys:
        cv = cur_vals.get(k) if cur_vals else None
        bv = base_vals.get(k) if base_vals else None
        if cv is None or bv is None or bv == 0:
            out[k] = None
        else:
            out[k] = (cv - bv) / abs(bv) * 100.0
    return out


def calc_full_single_quarter(bundle, period=None):
    """第一层（主重）：最新 1 季全科倒算（纯半年报港股自动切 H1/H2 半年度模式）。"""
    meta = (bundle or {}).get("meta") or {}
    market = market_specs.normalize_market(meta.get("market"))
    money = _money_suffix(bundle)
    cur = period or meta.get("data_through")
    cur_canon = (canonical_period(cur) or cur) if cur else None
    pk = parse_period(cur_canon) if cur_canon else None
    if not pk:
        return {"period": cur_canon, "mode": None, "values": {}, "yoy": {}, "qoq": {}, "margin_bridge": None, "na_reasons": {}}

    year, order = pk
    cur_keys = _keys_for(year, order)
    _, rev_field = revenue_for_ratios(bundle, cur_keys)

    # 识别纯半年报模式（如仅披露 H1/FY 的港股）：无 Q1/Q3 时自动按半年度口径，不强拆单季
    mode = "quarter"
    if order == 2 and _rev_in_keys(bundle, _keys_for(year, 1), rev_field)[0] is None:
        mode = "semiannual"
        label = f"{period_key(year, 'H1')} 半年度"
    elif (order == 4 and _rev_in_keys(bundle, _keys_for(year, 3), rev_field)[0] is None
          and _rev_in_keys(bundle, _keys_for(year, 2), rev_field)[0] is not None):
        mode = "semiannual"
        label = f"FY{year}H2 下半年"
    else:
        label = f"FY{year}Q{order} 单季"

    cur_vals, notes = _single_period_diff(bundle, year, order, rev_field, market, mode)
    cur_eval = _enrich_flow_metrics(cur_vals, market, money, label)

    # YoY 基期（上年同季 / 上年同半年）
    yoy_label = (f"FY{year - 1}H{1 if order == 2 else 2}" if mode == "semiannual"
                 else f"FY{year - 1}Q{order}")
    yoy_vals, _ = _single_period_diff(bundle, year - 1, order, rev_field, market, mode)
    yoy_eval = _enrich_flow_metrics(yoy_vals, market, money, yoy_label)

    # QoQ / HoH 基期
    if mode == "semiannual":
        if order == 2:
            qoq_year, qoq_order, qoq_label = year - 1, 4, f"FY{year - 1}H2"
        else:
            qoq_year, qoq_order, qoq_label = year, 2, f"FY{year}H1"
    else:
        if order == 1:
            qoq_year, qoq_order, qoq_label = year - 1, 4, f"FY{year - 1}Q4"
        else:
            qoq_year, qoq_order, qoq_label = year, order - 1, f"FY{year}Q{order - 1}"
    qoq_vals, _ = _single_period_diff(bundle, qoq_year, qoq_order, rev_field, market, mode)
    _enrich_flow_metrics(qoq_vals, market, money, qoq_label)

    bridge = _build_margin_bridge(cur_eval, yoy_eval, market, label, yoy_label, rev_field)
    return {
        "period": cur_canon,
        "label": label,
        "mode": mode,
        "yoy_period": yoy_label,
        "qoq_period": qoq_label,
        "values": cur_vals,
        "yoy_values": yoy_vals,
        "qoq_values": qoq_vals,
        "yoy": _pct_map(cur_vals, yoy_vals),
        "qoq": _pct_map(cur_vals, qoq_vals),
        "margin_bridge": bridge,
        "na_reasons": notes,
    }


def _ttm_flow_for_period(bundle, year, order, rev_field, market):
    """按 YTD(cur) + FY(year-1) − YTD(year-1, order) 算指定期的 TTM 流量；order==4 直接取 FY。"""
    if order == 4:
        vals = _extract_period_flow(bundle, year, 4, rev_field, market)
        return vals, {}, None

    cur_flow = _extract_period_flow(bundle, year, order, rev_field, market)
    prev_fy = _extract_period_flow(bundle, year - 1, 4, rev_field, market)
    prev_ytd = _extract_period_flow(bundle, year - 1, order, rev_field, market)

    cur_label = period_key(year, PERIOD_NAMES[order][0])
    fy_label = period_key(year - 1, "FY")
    prev_label = period_key(year - 1, PERIOD_NAMES[order][0])

    vals = {"revenue_field": cur_flow.get("revenue_field") or prev_fy.get("revenue_field")}
    int_bases = {
        b for b in (cur_flow.get("int_exp_basis"), prev_fy.get("int_exp_basis"), prev_ytd.get("int_exp_basis"))
        if b
    }
    if len(int_bases) > 1:
        vals["int_exp_basis_mixed"] = True
        vals["int_exp_bases"] = sorted(int_bases)
    else:
        vals["int_exp_basis_mixed"] = False
    missing_terms = {}
    spliced_prev_h2 = {} if order == 2 else None

    for f in ("revenue",) + _FLOW_STD_FIELDS:
        c_v, fy_v, p_v = cur_flow.get(f), prev_fy.get(f), prev_ytd.get(f)
        if order == 2:
            spliced_prev_h2[f] = None if (fy_v is None or p_v is None) else (fy_v - p_v)
        miss = []
        if c_v is None:
            miss.append(cur_label)
        if fy_v is None:
            miss.append(fy_label)
        if p_v is None:
            miss.append(prev_label)
        if miss:
            vals[f] = None
            missing_terms[f] = miss
        else:
            vals[f] = c_v + fy_v - p_v

    # CapEx TTM 严格要求三端同为现金口径（禁止把港股季报计提口径混入现金流 TTM）
    c_cap = _first_known_cell(bundle, (CAPEX_FIELD,), _keys_for(year, order))[0]
    fy_cap = _first_known_cell(bundle, (CAPEX_FIELD,), _keys_for(year - 1, 4))[0]
    p_cap = _first_known_cell(bundle, (CAPEX_FIELD,), _keys_for(year - 1, order))[0]
    if order == 2:
        spliced_prev_h2[CAPEX_FIELD] = None if (fy_cap is None or p_cap is None) else (fy_cap - p_cap)
    cap_miss = [lbl for lbl, v in ((cur_label, c_cap), (fy_label, fy_cap), (prev_label, p_cap)) if v is None]
    if cap_miss:
        vals[CAPEX_FIELD] = None
        vals["capex_basis"] = None
        missing_terms[CAPEX_FIELD] = cap_miss
    else:
        vals[CAPEX_FIELD] = c_cap + fy_cap - p_cap
        vals["capex_basis"] = "cash"

    return vals, missing_terms, spliced_prev_h2


def _latest_cashflow_cutoff(bundle, cur_pk, rev_field, market):
    """当期缺 OCF 时，向前回溯最近一个可算完整 12 个月 OCF（TTM 或 FY）的截止期。"""
    candidates = [p for p in _periods(bundle, ("operating_cash_flow",)) if parse_period(p) and parse_period(p) < cur_pk]
    for p in reversed(candidates):
        py, po = parse_period(p)
        vals, _, _ = _ttm_flow_for_period(bundle, py, po, rev_field, market)
        ocf = vals.get("operating_cash_flow")
        if ocf is not None:
            fcf = calc_fcf(ocf, vals.get(CAPEX_FIELD))
            return canonical_period(p) or p, ocf, fcf
    return None, None, None


def _calc_turnover(bundle, cur_keys, prev_year_keys, ttm_rev, ttm_cost):
    """用 TTM 营收/成本计算周转天数 DSO / DIO（期末口径 + 有上年同期末时附均值口径）。"""
    ar_end = _first_known_cell(bundle, ("accounts_receivable",), cur_keys)[0]
    ar_prev = _first_known_cell(bundle, ("accounts_receivable",), prev_year_keys)[0] if prev_year_keys else None
    inv_end = _first_known_cell(bundle, ("inventory",), cur_keys)[0]
    inv_prev = _first_known_cell(bundle, ("inventory",), prev_year_keys)[0] if prev_year_keys else None

    dso_end = (ar_end * 365.0 / ttm_rev) if (ar_end is not None and ttm_rev is not None and ttm_rev > 0) else None
    dso_avg = (((ar_end + ar_prev) / 2.0) * 365.0 / ttm_rev
               if (ar_end is not None and ar_prev is not None and ttm_rev is not None and ttm_rev > 0) else None)
    dio_end = (inv_end * 365.0 / ttm_cost) if (inv_end is not None and ttm_cost is not None and ttm_cost > 0) else None
    dio_avg = (((inv_end + inv_prev) / 2.0) * 365.0 / ttm_cost
               if (inv_end is not None and inv_prev is not None and ttm_cost is not None and ttm_cost > 0) else None)
    return {
        "accounts_receivable_end": ar_end,
        "inventory_end": inv_end,
        "dso_days": dso_end,
        "dso_days_avg": dso_avg,
        "dio_days": dio_end,
        "dio_days_avg": dio_avg,
    }


def calc_ttm(bundle, period=None):
    """第二层（次之）：近 4 季滚动 TTM（锁定 YTD + FY₋₁ − YTD_prev；年报期天然合一）。"""
    meta = (bundle or {}).get("meta") or {}
    market = market_specs.normalize_market(meta.get("market"))
    money = _money_suffix(bundle)
    cur = period or meta.get("data_through")
    cur_canon = (canonical_period(cur) or cur) if cur else None
    pk = parse_period(cur_canon) if cur_canon else None
    if not pk:
        return {"period": cur_canon, "is_annual": False, "values": {}, "missing_terms": {}}

    year, order = pk
    cur_keys = _keys_for(year, order)
    prev_keys = _keys_for(year - 1, order)
    _, rev_field = revenue_for_ratios(bundle, cur_keys)
    overlap = _OVERLAP_BY_ORDER[order]
    is_annual = (order == 4)
    ttm_label = f"FY{year}" if is_annual else f"TTM({cur_canon})"

    if order == 4:
        formula_desc = f"FY{year} 全年（天然 TTM，无重叠）"
    elif order == 1:
        formula_desc = f"FY{year}Q1 + FY{year - 1} − FY{year - 1}Q1（向前追溯 3 季）"
    elif order == 2:
        formula_desc = f"FY{year}H1 + FY{year - 1}H2（= FY{year}H1 + FY{year - 1} − FY{year - 1}H1，拼接去年下半年）"
    else:
        formula_desc = f"FY{year}Q3 + FY{year - 1} − FY{year - 1}Q3（向前追溯 1 季）"

    vals, missing_terms, spliced_prev_h2 = _ttm_flow_for_period(bundle, year, order, rev_field, market)
    vals["gross_profit"] = (
        vals["revenue"] - vals["operating_cost"]
        if vals.get("revenue") is not None and vals.get("operating_cost") is not None
        else None
    )
    vals["free_cash_flow"] = calc_fcf(vals.get("operating_cash_flow"), vals.get(CAPEX_FIELD))
    vals["fcf_basis"] = vals.get("capex_basis") if vals["free_cash_flow"] is not None else None
    cur_eval = _enrich_flow_metrics(vals, market, money, ttm_label)

    # 现金流截面隔离：当期缺 OCF 时止步最近完整截面，严禁跨截面拿 TTM 利润除旧截面 OCF 算获现率
    if vals.get("operating_cash_flow") is not None:
        cf_cutoff = cur_canon
        cf_cutoff_ocf = vals["operating_cash_flow"]
        cf_cutoff_fcf = vals["free_cash_flow"]
        cf_note = None
    else:
        cf_cutoff, cf_cutoff_ocf, cf_cutoff_fcf = _latest_cashflow_cutoff(bundle, pk, rev_field, market)
        vals["ocf_to_core"] = None
        vals["ocf_to_parent"] = None
        if cf_cutoff:
            cf_note = (
                f"{cur_canon} 缺现金流 TTM（缺项：{'、'.join(missing_terms.get('operating_cash_flow') or [cur_canon])}）；"
                f"最近完整现金流截面为 {cf_cutoff}，严禁跨截面拿 {ttm_label} 利润除旧截面 OCF 算获现率"
            )
        else:
            cf_note = f"{cur_canon} 缺现金流 TTM 且历史无完整年度 OCF 截面"

    # 对照基准：上年年报 FY{year-1}（用于 TTM 比率桥参照）
    fy_prev_vals = _extract_period_flow(bundle, year - 1, 4, rev_field, market)
    fy_prev_eval = _enrich_flow_metrics(fy_prev_vals, market, money, f"FY{year - 1}")
    bridge = _build_margin_bridge(cur_eval, fy_prev_eval, market, ttm_label, f"FY{year - 1}", rev_field)

    turnover = _calc_turnover(bundle, cur_keys, prev_keys, vals.get("revenue"), vals.get("operating_cost"))
    return {
        "period": cur_canon,
        "label": ttm_label,
        "is_annual": is_annual,
        "overlap_with_prev_fy_quarters": overlap,
        "lookback_quarters": overlap,
        "formula_desc": formula_desc,
        "values": vals,
        "spliced_prev_h2": spliced_prev_h2,
        "missing_terms": missing_terms,
        "cashflow_cutoff_period": cf_cutoff,
        "cashflow_cutoff_ocf": cf_cutoff_ocf,
        "cashflow_cutoff_fcf": cf_cutoff_fcf,
        "cashflow_cutoff_note": cf_note,
        "margin_bridge": bridge,
        "turnover": turnover,
    }


def _annual_column(bundle, fy_year, rev_field, market, money):
    """构建单个历史完整年报列（12 个月整年口径）。"""
    label = f"FY{fy_year}"
    vals = _extract_period_flow(bundle, fy_year, 4, rev_field, market)
    vals["gross_profit"] = (
        vals["revenue"] - vals["operating_cost"]
        if vals.get("revenue") is not None and vals.get("operating_cost") is not None
        else None
    )
    vals["free_cash_flow"] = calc_fcf(vals.get("operating_cash_flow"), vals.get(CAPEX_FIELD))
    vals["fcf_basis"] = vals.get("capex_basis") if vals["free_cash_flow"] is not None else None
    ev = _enrich_flow_metrics(vals, market, money, label)
    keys = _keys_for(fy_year, 4)
    prev_keys = _keys_for(fy_year - 1, 4)
    turnover = _calc_turnover(bundle, keys, prev_keys, vals.get("revenue"), vals.get("operating_cost"))
    return {
        "period": label,
        "is_ttm": False,
        "values": vals,
        "rates": ev[0],
        "turnover": turnover,
    }


def calc_annual_comparison(bundle, period=None, ttm_data=None):
    """第三层（趋势）：前两年完整年报对照（FY₋₂ → FY₋₁ → TTM / FY）。"""
    meta = (bundle or {}).get("meta") or {}
    market = market_specs.normalize_market(meta.get("market"))
    money = _money_suffix(bundle)
    ttm = ttm_data if ttm_data is not None else calc_ttm(bundle, period)
    cur_canon = ttm.get("period")
    pk = parse_period(cur_canon) if cur_canon else None
    if not pk:
        return {"columns": [], "fy_prev_yoy": {}, "ttm_vs_fy_prev": {}, "overlap_warning": None}

    year, order = pk
    rev_field = (ttm.get("values") or {}).get("revenue_field")
    col_fy2 = _annual_column(bundle, year - 2, rev_field, market, money)
    col_fy1 = _annual_column(bundle, year - 1, rev_field, market, money)
    col_cur = {
        "period": ttm["label"],
        "is_ttm": not ttm["is_annual"],
        "values": ttm["values"],
        "rates": {it["key"]: it["curr"] for it in (ttm.get("margin_bridge") or {}).get("items") or []},
        "turnover": ttm.get("turnover") or {},
    }

    overlap = ttm["overlap_with_prev_fy_quarters"]
    overlap_warning = (
        f"{ttm['label']} 与 FY{year - 1} 存在 {overlap} 季重叠，较 FY{year - 1} 变动仅反映整年水位变化，严禁误称为同比增速"
        if overlap > 0 else None
    )

    fy_prev_yoy = _pct_map(col_fy1["values"], col_fy2["values"])
    v_cur = col_cur["values"]
    v_fy1 = col_fy1["values"]
    ttm_vs_fy_prev = {}
    for k in ("revenue", "core_profit", "parent_net_profit", "operating_cash_flow", "free_cash_flow"):
        cv, pv = v_cur.get(k), v_fy1.get(k)
        ttm_vs_fy_prev[f"{k}_diff"] = None if (cv is None or pv is None) else (cv - pv)
        ttm_vs_fy_prev[f"{k}_chg_pct"] = (
            None if (cv is None or pv is None or pv == 0) else (cv - pv) / abs(pv) * 100.0
        )

    return {
        "columns": [col_fy2, col_fy1, col_cur],
        "fy_prev_yoy": fy_prev_yoy,
        "ttm_vs_fy_prev": ttm_vs_fy_prev,
        "overlap_warning": overlap_warning,
    }


def calc_rolling_summary(bundle, period=None):
    """三层滚动窗口完整汇总（可直接 JSON 序列化供程序/Agent 零手算消费）。"""
    sq = calc_full_single_quarter(bundle, period)
    ttm = calc_ttm(bundle, period)
    ann = calc_annual_comparison(bundle, period, ttm_data=ttm)
    return {
        "period": ttm.get("period"),
        "single_quarter": sq,
        "ttm": ttm,
        "annual_comparison": ann,
    }


def print_rolling_summary(summary, bundle):
    """终端打印三层滚动窗口摘要段。"""
    E = 1e8
    money = _money_suffix(bundle)
    fmt_m = lambda v: f"{v / E:,.2f}{money}" if v is not None else "N/A"
    fmt_p = lambda v: f"{v:.2f}%" if v is not None else "N/A"
    fmt_chg = lambda v: f"{v:+.2f}%" if v is not None else "N/A"
    fmt_r = lambda v: f"{v:.2f}" if v is not None else "N/A"
    fmt_d = lambda v: f"{v:.1f}天" if v is not None else "N/A"

    print("\n== 三层滚动窗口（1Q 主重 / 4Q TTM / 前两年年报） ==")

    sq = summary.get("single_quarter") or {}
    sv = sq.get("values") or {}
    syoy = sq.get("yoy") or {}
    sqoq = sq.get("qoq") or {}
    print(f"-- 第一层（主重）：{sq.get('label') or 'N/A'}（同比 {sq.get('yoy_period')} / 环比 {sq.get('qoq_period')}） --")
    print(
        f"  营收={fmt_m(sv.get('revenue'))}(YoY {fmt_chg(syoy.get('revenue'))}, QoQ {fmt_chg(sqoq.get('revenue'))})  "
        f"毛利率={fmt_p(sv.get('gross_margin'))}  "
        f"核心利润={fmt_m(sv.get('core_profit'))}(利润率 {fmt_p(sv.get('core_profit_margin'))}, YoY {fmt_chg(syoy.get('core_profit'))})  "
        f"归母={fmt_m(sv.get('parent_net_profit'))}(YoY {fmt_chg(syoy.get('parent_net_profit'))})"
    )
    cap_tag = ACCRUAL_TAG if sv.get("capex_basis") == "accrual" else ""
    print(
        f"  OCF={fmt_m(sv.get('operating_cash_flow'))}(YoY {fmt_chg(syoy.get('operating_cash_flow'))})  "
        f"CapEx={fmt_m(sv.get('capital_expenditure'))}{cap_tag}  "
        f"FCF={fmt_m(sv.get('free_cash_flow'))}{cap_tag}  "
        f"核心获现率={fmt_r(sv.get('ocf_to_core'))}"
    )
    sq_bridge = sq.get("margin_bridge") or {}
    sq_items = sq_bridge.get("items") or []
    if any(it.get("curr") is not None for it in sq_items):
        parts = []
        for it in sq_items:
            if it.get("exempt"):
                continue
            d_s = f"({it['delta_pp']:+.2f}pp)" if it.get("delta_pp") is not None else ""
            parts.append(f"{it['label']}={fmt_p(it.get('curr'))}{d_s}")
        print("  单季比率桥：" + "  ".join(parts))

    ttm = summary.get("ttm") or {}
    tv = ttm.get("values") or {}
    turn = ttm.get("turnover") or {}
    print(f"-- 第二层（次之）：{ttm.get('label') or 'N/A'}【{ttm.get('formula_desc') or ''}】 --")
    print(
        f"  营收={fmt_m(tv.get('revenue'))}  毛利率={fmt_p(tv.get('gross_margin'))}  "
        f"核心利润={fmt_m(tv.get('core_profit'))}(利润率 {fmt_p(tv.get('core_profit_margin'))})  "
        f"归母={fmt_m(tv.get('parent_net_profit'))}(净利率 {fmt_p(tv.get('parent_net_margin'))})"
    )
    if ttm.get("spliced_prev_h2"):
        h2 = ttm["spliced_prev_h2"]
        print(
            f"  [半年报拼接拆项·去年下半年 H2] 营收={fmt_m(h2.get('revenue'))}  "
            f"归母={fmt_m(h2.get('parent_net_profit'))}  OCF={fmt_m(h2.get('operating_cash_flow'))}"
        )
    if ttm.get("cashflow_cutoff_note"):
        print(
            f"  现金流截面隔离：{ttm['cashflow_cutoff_note']} "
            f"[最近截面 OCF={fmt_m(ttm.get('cashflow_cutoff_ocf'))}, FCF={fmt_m(ttm.get('cashflow_cutoff_fcf'))}]"
        )
    else:
        print(
            f"  OCF={fmt_m(tv.get('operating_cash_flow'))}  CapEx={fmt_m(tv.get('capital_expenditure'))}  "
            f"FCF={fmt_m(tv.get('free_cash_flow'))}  核心获现率={fmt_r(tv.get('ocf_to_core'))}  "
            f"净现比={fmt_r(tv.get('ocf_to_parent'))}"
        )
    if turn.get("dso_days") is not None or turn.get("dio_days") is not None:
        print(f"  TTM 周转天数（期末余额口径）：DSO={fmt_d(turn.get('dso_days'))}  DIO={fmt_d(turn.get('dio_days'))}")

    ann = summary.get("annual_comparison") or {}
    cols = ann.get("columns") or []
    if cols:
        hdr = " → ".join(c["period"] for c in cols)
        print(f"-- 第三层（趋势）：前两年年报对照（{hdr}） --")
        for c in cols:
            cv = c["values"]
            print(
                f"  {c['period']:14s}: 营收={fmt_m(cv.get('revenue'))}  毛利率={fmt_p(cv.get('gross_margin'))}  "
                f"核心利润={fmt_m(cv.get('core_profit'))}({fmt_p(cv.get('core_profit_margin'))})  "
                f"归母={fmt_m(cv.get('parent_net_profit'))}  OCF={fmt_m(cv.get('operating_cash_flow'))}  "
                f"FCF={fmt_m(cv.get('free_cash_flow'))}"
            )
        if ann.get("overlap_warning"):
            print(f"  注意：{ann['overlap_warning']}")
