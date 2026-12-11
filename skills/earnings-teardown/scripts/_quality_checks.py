#!/usr/bin/env python3
"""质量穿透模块：近 3 期资产负债速览、毛利率→净利率比率桥、归属切割核验与资产端转固监测。"""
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
    resolve_period,
    revenue_for_ratios,
    scale_factor,
    series,
)
from _calc_core import (  # noqa: E402
    NA_MISS,
    SUMMARY_FIELDS,
    SUMMARY_GROUPS,
    _chg_val,
    _first_known_cell,
    _first_value_with_field,
    _money_suffix,
    _pct,
    _periods,
    _same_order_keys,
    _value,
    calc_core_profit,
    calc_gross_margin,
)

def bundle_series_summary(bundle, n=3):
    """近 n 期关键时点科目（应收/存货/预收）+ 累计毛利率，及环比变化率（%）。

    预收是候选组：先 contract_liab（合同负债）、缺则 deferred_revenue（递延收入），
    每行把实际用的字段记在 row["summary_field"]（如 {"contract_liab": "deferred_revenue"}）；
    环比只在两期用同一字段时才算，避免 deferred_revenue 减 contract_liab 这种混口径。
    """
    group_fields = tuple(f for g in SUMMARY_GROUPS if g[0] != "gross_margin" for f in g)
    income_fields = ("total_revenue", "operating_revenue", "operating_cost")
    rows, prev = [], None
    for period in _periods(bundle, group_fields + income_fields):
        rev, _ = revenue_for_ratios(bundle, [period])
        row = {
            "period": canonical_period(period) or period,
            "gross_margin": calc_gross_margin(rev, _value(bundle, "operating_cost", period)),
            "summary_field": {},
        }
        for grp in SUMMARY_GROUPS:
            if grp[0] == "gross_margin":
                continue
            row[grp[0]], row["summary_field"][grp[0]] = _first_value_with_field(bundle, grp, period)
        chg, chg_na = {}, {}
        for field in SUMMARY_FIELDS:
            cur_v, prev_v = row[field], (prev or {}).get(field)
            same_field = (prev is not None and
                          prev.get("summary_field", {}).get(field) == row["summary_field"].get(field))
            if field == "gross_margin":
                same_field = True
            # 算不出来要分清是「没有值」还是「分母真是 0」——上期缺值说成「分母为0」是错因。
            reason = None
            if cur_v is None:
                reason = "本期无值"
            elif prev is None:
                reason = "无上期"
            elif prev_v is None:
                reason = "上期无值"
            elif not same_field:
                reason = "口径不同"
            elif prev_v == 0:
                reason = "分母为0"
            chg[field] = _pct(cur_v - prev_v, prev_v) if reason is None else None
            chg_na[field] = reason
        row["chg"] = chg
        row["chg_na"] = chg_na
        rows.append(row)
        prev = row
    return rows[-n:] if n else rows


# ---------------------------------------------------------------- 质量穿透（比率桥 / 归属 / 资产端）

_BRIDGE_ITEMS = (
    ("gross_margin", "毛利率"),
    ("tax_surcharge_rate", "税附率"),
    ("opex_rate", "费用率"),
    ("rd_rate", "研发费用率"),
    ("int_exp_rate", "利息费用率"),
    ("core_profit_margin", "核心利润率"),
    ("parent_net_margin", "归母净利率"),
)


_BRIDGE_ABSENT_MAP = {
    "tax_surcharge_rate": "tax_surcharge",
    "rd_rate": "rd",
    "int_exp_rate": "int_exp",
}

_BRIDGE_SIGN_CHECK_FIELDS = (
    ("operating_cost", "成本"),
    ("tax_surcharge", "税附"),
    ("sell_expense", "销售"),
    ("admin_expense", "管理"),
    ("sga_expense", "SG&A"),
    ("rd_expense", "研发"),
    ("interest_expense", "利息"),
)


def calc_margin_bridge(bundle, period=None):
    """毛利率→净利率比率桥（目标期 vs 上年同期，全缺失项为 None 不按 0 计）。"""
    meta = (bundle or {}).get("meta") or {}
    market = market_specs.normalize_market(meta.get("market"))
    spec = market_specs.get_market_spec(market)
    absent = set(spec["core_absent_keys"])
    cur = period or meta.get("data_through")
    cur_canon = (canonical_period(cur) or cur) if cur else None
    prev = prev_year(cur_canon) if cur_canon else None
    prev_canon = (canonical_period(prev) or prev) if prev else None
    cur_keys = _same_order_keys(cur_canon) if cur_canon else []
    prev_keys = _same_order_keys(prev_canon) if prev_canon else []

    rev_cur, rev_field = revenue_for_ratios(bundle, cur_keys) if cur_keys else (None, None)
    if prev_keys and rev_field:
        rev_prev = _first_known_cell(bundle, (rev_field,), prev_keys)[0]
    elif prev_keys:
        rev_prev, _ = revenue_for_ratios(bundle, prev_keys)
    else:
        rev_prev = None

    money = _money_suffix(bundle)
    warnings = []

    def _rates_for(label_period, keys, rev_val):
        if not keys or rev_val is None or rev_val == 0:
            return {k: None for k, _ in _BRIDGE_ITEMS}, None
        cost = _first_known_cell(bundle, ("operating_cost",), keys)[0]
        tax = _first_known_cell(bundle, ("tax_surcharge",), keys)[0]
        sell = _first_known_cell(bundle, ("sell_expense",), keys)[0]
        admin = _first_known_cell(bundle, ("admin_expense",), keys)[0]
        sga = _first_known_cell(bundle, ("sga_expense",), keys)[0]
        rd = _first_known_cell(bundle, ("rd_expense",), keys)[0]
        int_exp = _first_known_cell(bundle, ("interest_expense",), keys)[0]
        parent_np = _first_known_cell(bundle, ("parent_net_profit",), keys)[0]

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
                f"{label_period or keys[0]} 存在负成本/费用项 [{', '.join(neg_hits)}]，"
                "请核对数据源正负号口径（支出按负列示或净利息收入）；比率桥按原值计算"
            )

        opex_rate = None
        opex_basis = None
        if sga is not None:
            opex_rate = _pct(sga, rev_val)
            opex_basis = "sga"
        elif sell is not None and admin is not None:
            opex_rate = _pct(sell + admin, rev_val)
            opex_basis = "sell+admin"

        core_info = calc_core_profit(
            {
                "rev": rev_val,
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
            warnings.append(f"{label_period or keys[0]}: {core_info['warning']}")
        core_margin = _pct(core_info["value"], rev_val) if core_info["value"] is not None else None
        rates = {
            "gross_margin": calc_gross_margin(rev_val, cost),
            "tax_surcharge_rate": None if "tax_surcharge" in absent else _pct(tax, rev_val),
            "opex_rate": opex_rate,
            "rd_rate": _pct(rd, rev_val),
            "int_exp_rate": None if "int_exp" in absent else _pct(int_exp, rev_val),
            "core_profit_margin": core_margin,
            "parent_net_margin": _pct(parent_np, rev_val),
        }
        return rates, opex_basis

    cur_rates, cur_opex_basis = _rates_for(cur_canon, cur_keys, rev_cur)
    prev_rates, prev_opex_basis = _rates_for(prev_canon, prev_keys, rev_prev)
    items = []
    for key, label in _BRIDGE_ITEMS:
        absent_key = _BRIDGE_ABSENT_MAP.get(key)
        c_val = cur_rates.get(key)
        p_val = prev_rates.get(key)
        if absent_key in ("tax_surcharge", "int_exp") and absent_key in absent:
            exempt = True
            exempt_reason = "该市场无此科目，不报缺"
        elif absent_key == "rd" and "rd" in absent and c_val is None and p_val is None:
            exempt = True
            exempt_reason = "研发未单列（已含于一般及行政开支），不报缺"
        else:
            exempt = False
            exempt_reason = None
        if key == "opex_rate" and cur_opex_basis and prev_opex_basis and cur_opex_basis != prev_opex_basis:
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
        "period": cur_canon,
        "prev_period": prev_canon,
        "market": market,
        "rev_field": rev_field,
        "opex_basis": cur_opex_basis,
        "items": items,
        "warnings": warnings,
    }


def calc_attribution_check(bundle, period=None):
    """归属切割三行核对（归母 + 少数 vs 净利）及少数损益/权益占比背离预警。"""
    meta = (bundle or {}).get("meta") or {}
    cur = period or meta.get("data_through")
    cur_canon = (canonical_period(cur) or cur) if cur else None
    keys = _same_order_keys(cur_canon) if cur_canon else []

    net = _first_known_cell(bundle, ("net_profit",), keys)[0] if keys else None
    parent = _first_known_cell(bundle, ("parent_net_profit",), keys)[0] if keys else None
    mi_inc = _first_known_cell(bundle, ("minority_interest_income",), keys)[0] if keys else None
    tot_eq = _first_known_cell(bundle, ("total_equity",), keys)[0] if keys else None
    mi_eq = _first_known_cell(bundle, ("minority_interest_equity",), keys)[0] if keys else None

    sum_diff_pct = (
        _pct((parent + mi_inc) - net, abs(net))
        if net is not None and net != 0 and parent is not None and mi_inc is not None
        else None
    )
    mi_income_ratio = (
        _pct(mi_inc, net)
        if net is not None and net > 0 and mi_inc is not None
        else None
    )
    mi_equity_ratio = (
        _pct(mi_eq, tot_eq)
        if tot_eq is not None and tot_eq > 0 and mi_eq is not None
        else None
    )
    ratio_gap_pp = (
        mi_income_ratio - mi_equity_ratio
        if mi_income_ratio is not None and mi_equity_ratio is not None
        else None
    )
    warning = (
        "少数损益占比与少数权益占比背离超10pct，提示核查明股实债/体外藏亏嫌疑（可联动 risk-scan R065）"
        if ratio_gap_pp is not None and abs(ratio_gap_pp) > 10.0
        else None
    )
    return {
        "period": cur_canon,
        "net_profit": net,
        "parent_net_profit": parent,
        "minority_interest_income": mi_inc,
        "total_equity": tot_eq,
        "minority_interest_equity": mi_eq,
        "sum_diff_pct": sum_diff_pct,
        "mi_income_ratio": mi_income_ratio,
        "mi_equity_ratio": mi_equity_ratio,
        "ratio_gap_pp": ratio_gap_pp,
        "warning": warning,
    }


def calc_capex_asset_check(bundle, n=3):
    """资产端固定资产/在建工程近 n 期绝对值（亿元）、环比变化与疑似转固信号。"""
    E = 1e8
    rows, prev = [], None
    for period in _periods(bundle, ("fixed_assets", "construction_in_progress")):
        fa_raw = _value(bundle, "fixed_assets", period)
        cip_raw = _value(bundle, "construction_in_progress", period)
        chg, chg_na = {}, {}
        for field, cur_v in (("fixed_assets", fa_raw), ("construction_in_progress", cip_raw)):
            prev_v = prev["_raw"][field] if prev is not None else None
            if cur_v is None:
                reason = "本期无值"
            elif prev is None:
                reason = "无上期"
            elif prev_v is None:
                reason = "上期无值"
            elif prev_v == 0:
                reason = "分母为0"
            else:
                reason = None
            chg[field] = _pct(cur_v - prev_v, prev_v) if reason is None else None
            chg_na[field] = reason
        fa_chg = chg["fixed_assets"]
        cip_chg = chg["construction_in_progress"]
        transfer_signal = (
            cip_chg is not None and fa_chg is not None and cip_chg < 0 and fa_chg > 0
        )
        row = {
            "period": canonical_period(period) or period,
            "fixed_assets": round(fa_raw / E, 4) if fa_raw is not None else None,
            "construction_in_progress": round(cip_raw / E, 4) if cip_raw is not None else None,
            "chg": chg,
            "chg_na": chg_na,
            "transfer_signal": transfer_signal,
            "signal_note": "在建工程环比下降且固定资产环比上升，疑似转固信号，前瞻折旧成本压力" if transfer_signal else None,
            "_raw": {"fixed_assets": fa_raw, "construction_in_progress": cip_raw},
        }
        rows.append(row)
        prev = row
    out = rows[-n:] if n else rows
    return [{k: v for k, v in r.items() if k != "_raw"} for r in out]


def _print_quality_checks(bundle, period):
    """打印质量穿透段（比率桥 / 归属切割 / 资产端转固监测）。"""
    print("\n== 质量穿透（比率桥 / 归属 / 资产端） ==")
    bridge = calc_margin_bridge(bundle, period)
    p_cur = bridge.get("period") or "（未指定）"
    p_prev = bridge.get("prev_period") or "N/A"
    print(f"-- 毛利率→净利率比率桥（{p_cur} vs {p_prev}） --")
    items = bridge.get("items") or []
    if all(it["curr"] is None for it in items):
        print(f"  {NA_MISS}")
    else:
        for it in items:
            if it["exempt"]:
                reason = it.get("exempt_reason") or "该市场无此科目，不报缺"
                print(f"  {it['label']}: N/A（{reason}）")
                continue
            cur_s = f"{it['curr']:.2f}%" if it["curr"] is not None else "N/A"
            prev_s = f"{it['prev']:.2f}%" if it["prev"] is not None else "N/A"
            delta_s = f"（{it['delta_pp']:+.2f}pp）" if it["delta_pp"] is not None else ""
            print(f"  {it['label']}: 本期 {cur_s} vs 上年同期 {prev_s}{delta_s}")
        for w in bridge.get("warnings") or []:
            print(f"  提示：{w}")

    attr = calc_attribution_check(bundle, period)
    print(f"-- 归属切割核验（{attr.get('period') or p_cur}） --")
    if all(attr.get(k) is None for k in ("sum_diff_pct", "mi_income_ratio", "mi_equity_ratio")):
        print(f"  {NA_MISS}")
    else:
        diff_s = f"{attr['sum_diff_pct']:+.4f}%" if attr["sum_diff_pct"] is not None else "N/A"
        mi_inc_s = f"{attr['mi_income_ratio']:.2f}%" if attr["mi_income_ratio"] is not None else "N/A"
        mi_eq_s = f"{attr['mi_equity_ratio']:.2f}%" if attr["mi_equity_ratio"] is not None else "N/A"
        gap_s = f"{attr['ratio_gap_pp']:+.2f}pp" if attr["ratio_gap_pp"] is not None else "N/A"
        print(f"  归属切割差={diff_s}  少数损益占比={mi_inc_s}  少数权益占比={mi_eq_s}  占比差={gap_s}")
        if attr.get("warning"):
            print(f"  提示：{attr['warning']}")

    assets = calc_capex_asset_check(bundle, n=3)
    print("-- 资产端转固监测（近 3 期） --")
    if not assets:
        print(f"  {NA_MISS}")
    else:
        money = _money_suffix(bundle)
        fmt = lambda v: f"{v:,.2f}{money}" if v is not None else "N/A"
        for r in assets:
            fa_chg = _chg_val(r["chg"]["fixed_assets"], r["chg_na"]["fixed_assets"])
            cip_chg = _chg_val(r["chg"]["construction_in_progress"], r["chg_na"]["construction_in_progress"])
            sig = f"  [转固信号：{r['signal_note']}]" if r["transfer_signal"] else ""
            print(f"  {r['period']}: 固定资产={fmt(r['fixed_assets'])}(环比 {fa_chg}) "
                  f"在建工程={fmt(r['construction_in_progress'])}(环比 {cip_chg}){sig}")

