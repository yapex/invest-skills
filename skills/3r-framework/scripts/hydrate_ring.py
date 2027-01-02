#!/usr/bin/env python3
"""3r-framework per-ring hydrator: declarative DCF/Reverse-DCF execution + v3 skeleton assembly + lint."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import _common  # noqa: E402
import dcf_scenario  # noqa: E402
import implied_growth_revalue as igr  # noqa: E402

_HC = _common._market_specs.load_shared_module("hydrate_core.py", "invest_shared_hydrate_core")


def _ps_unit_label(ccy: str) -> str:
    c = (ccy or "").strip().upper()
    if not c or c in ("CNY", "RMB"):
        return "元"
    return c


def _fmt_ps(val: Optional[float], ps_unit: str) -> str:
    if val is None:
        return "—"
    return f"{val:.2f} {ps_unit}"


def _run_declarative_valuation(
    val_params: dict[str, Any],
    summary: dict[str, Any],
    *,
    tier_label: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    ccy = (summary.get("currency") or "CNY").strip().upper()
    qccy = (summary.get("quote_currency") or ccy).strip().upper()
    ps_unit = _ps_unit_label(ccy)

    raw_base = val_params.get("owner_earnings_base")
    if raw_base is None:
        raw_base = summary.get("suggested_owner_earnings_base")
    if raw_base is None:
        raw_base = (summary.get("latest_fy_metrics") or {}).get("parent_np_yi")
    try:
        base = float(raw_base)
    except (TypeError, ValueError) as exc:
        raise ValueError("valuation_params.owner_earnings_base must be a positive number") from exc
    if base <= 0:
        raise ValueError(f"valuation_params.owner_earnings_base must be a positive number, got {base}")

    raw_g1 = val_params.get("g1") or [0.05, 0.08, 0.11]
    g1s = [float(x) for x in raw_g1][:3]
    while len(g1s) < 3:
        g1s.append(g1s[-1] + 0.03)
    g2 = float(val_params.get("g2", 0.03))
    risk_tier = str(val_params.get("risk_tier") or "core")
    if risk_tier not in dcf_scenario.TIER_PREMIUM:
        risk_tier = "core"
    rf = float(val_params.get("rf", 0.02))
    r = float(val_params["r"]) if val_params.get("r") is not None else dcf_scenario.risk_tier_rate(risk_tier, rf)
    years = int(val_params.get("years", 5))
    raw_cert = str(val_params.get("certainty") or "").strip().lower()
    if raw_cert in ("high", "normal"):
        certainty = raw_cert
    else:
        certainty = "high" if str(tier_label or "").strip().startswith("优秀") else "normal"
    std_disc = (
        float(val_params["std_discount"])
        if val_params.get("std_discount") is not None
        else dcf_scenario.STD_DISCOUNT[certainty]
    )
    deep_disc = (
        float(val_params["deep_discount"])
        if val_params.get("deep_discount") is not None
        else dcf_scenario.DEEP_DISCOUNT[certainty]
    )
    payout = min(0.95, max(0.0, float(val_params.get("payout", 0.0))))
    excess_net_cash = max(0.0, float(val_params.get("excess_net_cash") or 0.0))
    cash_haircut = (
        float(val_params["cash_haircut"])
        if val_params.get("cash_haircut") is not None
        else dcf_scenario.DEFAULT_CASH_HAIRCUT
    )
    g3 = float(val_params["g3"]) if val_params.get("g3") is not None else None
    g3_blindspot = bool(val_params.get("g3_blindspot", False))

    shares = summary.get("shares_yi")
    price = summary.get("latest_close")
    raw_fx = val_params.get("fx") if val_params.get("fx") is not None else summary.get("fx_rate")
    if qccy != ccy:
        if price is not None:
            try:
                fx = float(raw_fx)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"现价币种 {qccy} 与报表基数币种 {ccy} 不同，请显式提供正数 valuation_params.fx（1 {qccy} = ? {ccy}）"
                ) from exc
            if fx <= 0:
                raise ValueError(
                    f"现价币种 {qccy} 与报表基数币种 {ccy} 不同，valuation_params.fx 必须大于 0（收到 {fx}）"
                )
            price_in_ccy: Optional[float] = float(price) * fx
        else:
            fx = float(raw_fx) if isinstance(raw_fx, (int, float)) and float(raw_fx) > 0 else 1.0
            price_in_ccy = None
    else:
        fx = 1.0
        price_in_ccy = float(price) if price is not None else None

    res = dcf_scenario.analyze(
        base=base,
        g1s=g1s,
        g2=g2,
        r=r,
        years=years,
        shares=shares,
        deep=deep_disc,
        std=std_disc,
        g3=g3,
        blindspot=g3_blindspot,
        price=price_in_ccy,
        payout=payout,
        rf=rf,
        ps_unit=ps_unit,
        excess_net_cash=excess_net_cash,
        cash_haircut=cash_haircut,
        certainty=certainty,
    )

    per = res.get("per")
    zone = res.get("zone")
    irr_info = res.get("irr")
    nc = res.get("net_cash") or {}
    excess_conserv = float(nc.get("excess_conserv") or 0.0)
    op_base = float(nc.get("op_base") or base)

    implied_g_str = "n/a"
    if price_in_ccy is not None and shares and op_base > 0:
        mkt_val = float(price_in_ccy) * float(shares)
        ev_for_g = max(0.0, mkt_val - excess_conserv) if excess_conserv > 0 else mkt_val
        g2_rev = igr.g_two_stage(ev_for_g, op_base, r, g2, 10) if ev_for_g > 0 else None
        if g2_rev is not None:
            implied_g_str = f"{g2_rev:+.1%}"

    if zone:
        buy_zone = f"{zone['lo']:.2f}–{zone['hi']:.2f} {ps_unit}"
        heavy_buy_line = f"{zone['lo']:.2f} {ps_unit}"
        starter_buy_line = f"{zone['hi']:.2f} {ps_unit}"
    elif per:
        lo_fb = per[0] * 0.85
        hi_fb = per[1] * (1 - std_disc)
        buy_zone = f"{lo_fb:.2f}–{hi_fb:.2f} {ps_unit}"
        heavy_buy_line = f"{lo_fb:.2f} {ps_unit}"
        starter_buy_line = f"{hi_fb:.2f} {ps_unit}"
    else:
        buy_zone = "未提供股本，仅测算总市值"
        heavy_buy_line = "—"
        starter_buy_line = "—"

    buy_zone_quote = ""
    if qccy != ccy and fx > 0 and zone:
        q_unit = _ps_unit_label(qccy)
        buy_zone_quote = f"{zone['lo'] / fx:.2f}–{zone['hi'] / fx:.2f} {q_unit}"

    pess_ps = _fmt_ps(per[0] if per else None, ps_unit)
    neutral_ps = _fmt_ps(per[1] if per else None, ps_unit)
    opt_ps = _fmt_ps(per[2] if per else None, ps_unit)

    if irr_info:
        extreme_price = min(irr_info["critical"], irr_info["bubble"])
        sell_extreme = f"{irr_info['critical']:.2f} / {irr_info['bubble']:.2f} {ps_unit}（取低轨 {extreme_price:.2f} {ps_unit}）"
        irr_str = f"{irr_info['irr']:+.1%}"
    elif per:
        sell_extreme = f"{per[1] * 1.5:.2f} {ps_unit}"
        irr_str = "—"
    else:
        sell_extreme = "触发估值泡沫线"
        irr_str = "—"

    dcf_ctx = {
        "buy_zone": buy_zone,
        "heavy_buy_line": heavy_buy_line,
        "starter_buy_line": starter_buy_line,
        "buy_zone_quote": buy_zone_quote,
        "pess_ps": pess_ps,
        "neutral_ps": neutral_ps,
        "opt_ps": opt_ps,
        "implied_g_10y": implied_g_str,
        "sell_extreme": sell_extreme,
        "irr_3y": irr_str,
        "r_pct": f"{r:.1%}",
        "g2_pct": f"{g2:.1%}",
        "g1_desc": " / ".join(f"{x:.1%}" for x in g1s),
        "base": f"{base:.2f}",
        "std_disc": f"{std_disc:.0%}",
        "deep_disc": f"{deep_disc:.0%}",
        "pess_total": f"{res['vals'][0]:.2f}",
        "neutral_total": f"{res['vals'][1]:.2f}",
        "opt_total": f"{res['vals'][2]:.2f}",
        "excess_net_cash": f"{excess_net_cash:.2f}",
        "excess_conserv": f"{excess_conserv:.2f}",
        "excess_ps": _fmt_ps(nc.get("excess_ps"), ps_unit) if excess_conserv > 0 else "0",
        "op_base": f"{op_base:.2f}",
        "fx": fx,
        "ccy": ccy,
        "qccy": qccy,
    }
    raw_info = {
        "base": base,
        "op_base": op_base,
        "excess_net_cash": excess_net_cash,
        "excess_conserv": excess_conserv,
        "excess_ps": nc.get("excess_ps"),
        "cash_haircut": cash_haircut,
        "g1s": g1s,
        "g2": g2,
        "r": r,
        "years": years,
        "shares": shares,
        "price": price_in_ccy,
        "fx": fx,
        "ccy": ccy,
        "qccy": qccy,
        "buy_zone_quote": buy_zone_quote,
        "payout": payout,
        "risk_tier": risk_tier,
        "rf": rf,
        "certainty": certainty,
        "ps_unit": ps_unit,
        "res": res,
        "implied_g_10y": implied_g_str,
        "neutral_ps": neutral_ps,
        "buy_zone": buy_zone,
    }
    return dcf_ctx, raw_info


def _render_ten_year_table(summary: dict[str, Any]) -> str:
    years = summary.get("years") or []
    metrics = summary.get("ten_year_metrics") or {}
    amt_unit = summary.get("amount_unit") or "亿"
    if not years:
        return "（缺少十年年度序列）"

    hdr = "| 指标 | " + " | ".join(str(y) for y in years) + " |"
    sep = "|---|" + "|".join(["---:"] * len(years)) + "|"
    rows = [
        ("营业收入（" + amt_unit + "）", "revenue_yi", lambda v: f"{v:.2f}"),
        ("归母净利（" + amt_unit + "）", "parent_np_yi", lambda v: f"{v:.2f}"),
        ("经营现金流（OCF，" + amt_unit + "）", "ocf_yi", lambda v: f"{v:.2f}"),
        ("资本开支（CapEx，" + amt_unit + "）", "capex_yi", lambda v: f"{v:.2f}"),
        ("毛利率", "gross_margin_pct", lambda v: f"{v:.1f}%"),
        ("毛销差", "gross_sell_spread_pct", lambda v: f"{v:.1f}%"),
        ("净资产收益率（ROE）", "roe_pct", lambda v: f"{v:.1f}%"),
        ("净现比", "ocf_to_np", lambda v: f"{v:.2f}"),
    ]
    out = [hdr, sep]
    for lbl, key, fmt in rows:
        cells = []
        for y in years:
            val = (metrics.get(str(y)) or {}).get(key)
            cells.append(fmt(val) if val is not None else "—")
        out.append(f"| {lbl} | " + " | ".join(cells) + " |")
    return "\n".join(out)


def _fmt_cell(val: Any, spec: str, suffix: str = "", prefix: str = "") -> str:
    if not isinstance(val, (int, float)):
        return "—"
    return f"{prefix}{format(float(val), spec)}{suffix}"


def _render_capital_allocation_table(summary: dict[str, Any]) -> str:
    cap = summary.get("outsiders_capital_allocation") or {}
    years = cap.get("years") or []
    py = cap.get("per_year") or {}
    ct = cap.get("totals") or {}
    amt_unit = summary.get("amount_unit") or "亿"
    if not years or not py:
        return ""

    has_acq = any((py.get(str(y)) or {}).get("acquisitions_paid_yi") is not None for y in years)
    has_sbc = any((py.get(str(y)) or {}).get("sbc_yi") is not None for y in years)
    has_net_debt_iss = any((py.get(str(y)) or {}).get("net_debt_issued_yi") is not None for y in years)

    hdr = "| 资本配置五方向（" + amt_unit + " / 亿股 / %） | " + " | ".join(str(y) for y in years) + " | 累计 / 变动 |"
    sep = "|---|" + "|".join(["---:"] * (len(years) + 1)) + "|"

    gw_tail = (
        f"{ct['goodwill_start_yi']:.2f}→{ct['goodwill_end_yi']:.2f}"
        if (ct.get("goodwill_start_yi") is not None and ct.get("goodwill_end_yi") is not None)
        else "—"
    )
    rows: list[tuple[str, str, Any, str]] = [
        ("经营现金流（OCF）", "ocf_yi", lambda v: f"{v:.2f}", _fmt_cell(ct.get("ocf_sum_yi"), ".2f")),
        ("资本开支（CapEx）", "capex_yi", lambda v: f"{v:.2f}", _fmt_cell(ct.get("capex_sum_yi"), ".2f")),
        ("自由现金流（FCF）", "fcf_yi", lambda v: f"{v:.2f}", _fmt_cell(ct.get("fcf_sum_yi"), ".2f")),
        ("非 CapEx 投资净流（并购代理）", "non_capex_cfi_yi", lambda v: f"{v:.2f}", _fmt_cell(ct.get("non_capex_cfi_sum_yi"), ".2f")),
    ]
    if has_acq:
        rows.append(("直接并购净支出", "acquisitions_paid_yi", lambda v: f"{v:.2f}", _fmt_cell(ct.get("acquisitions_paid_sum_yi"), ".2f")))
    rows.extend([
        ("商誉", "goodwill_yi", lambda v: f"{v:.2f}", gw_tail),
        ("现金分红", "dividends_yi", lambda v: f"{v:.2f}", _fmt_cell(ct.get("div_sum_yi"), ".2f")),
        ("股票回购", "buyback_yi", lambda v: f"{v:.2f}", _fmt_cell(ct.get("bb_sum_yi"), ".2f")),
    ])
    if has_sbc:
        rows.append(("股权激励费用（SBC）", "sbc_yi", lambda v: f"{v:.2f}", _fmt_cell(ct.get("sbc_sum_yi"), ".2f")))
    if has_net_debt_iss:
        rows.append(("净发债额", "net_debt_issued_yi", lambda v: f"{v:+.2f}", _fmt_cell(ct.get("net_debt_issued_sum_yi"), "+.2f")))
    rows.extend([
        ("净外部融资代理", "net_external_financing_yi", lambda v: f"{v:+.2f}", _fmt_cell(ct.get("net_external_financing_sum_yi"), "+.2f")),
        ("期末总股本（亿股）", "shares_yi", lambda v: f"{v:.3f}", _fmt_cell(ct.get("shares_change_pct"), "+.1f", "%")),
        ("总有息负债", "total_debt_yi", lambda v: f"{v:.2f}", _fmt_cell(ct.get("debt_delta_yi"), "+.2f")),
        ("含商誉全投入资本回报率（ROIC）", "roic_incl_gw_pct", lambda v: f"{v:.1f}%", _fmt_cell(ct.get("roic_incl_gw_median_pct"), ".1f", "%", prefix="中位 ")),
    ])

    out = [hdr, sep]
    for lbl, key, fmt, tail in rows:
        cells = []
        for y in years:
            val = (py.get(str(y)) or {}).get(key)
            cells.append(fmt(val) if val is not None else "—")
        out.append(f"| {lbl} | " + " | ".join(cells) + f" | {tail} |")

    notes: list[str] = []
    span = ct.get("span_years", "统计窗")
    if ct.get("ocf_sum_yi") is not None and ct.get("fcf_sum_yi") is not None:
        cap_s = f"{ct['capex_sum_yi']:.2f}" if ct.get("capex_sum_yi") is not None else "—"
        cap_pct = f"{ct['capex_to_ocf_pct']:.1f}%" if ct.get("capex_to_ocf_pct") is not None else "—"
        notes.append(
            f"- **造血与再投资**：{span} 累计经营现金流（OCF）{ct['ocf_sum_yi']:.2f} {amt_unit}、"
            f"资本开支（CapEx）{cap_s} {amt_unit}（占经营现金流 {cap_pct}）、"
            f"自由现金流（FCF）{ct['fcf_sum_yi']:.2f} {amt_unit}。"
        )
    if ct.get("div_sum_yi") is not None or ct.get("bb_sum_yi") is not None:
        div_s = f"{ct['div_sum_yi']:.2f}" if ct.get("div_sum_yi") is not None else "—"
        bb_s = f"{ct['bb_sum_yi']:.2f}" if ct.get("bb_sum_yi") is not None else "—"
        ret_part = ""
        if ct.get("shareholder_return_sum_yi") is not None:
            ret_pct = f"{ct['shareholder_return_to_fcf_pct']:.1f}%" if ct.get("shareholder_return_to_fcf_pct") is not None else "—"
            ret_part = f"（分红与回购合计 {ct['shareholder_return_sum_yi']:.2f} {amt_unit}，占自由现金流 {ret_pct}）"
        notes.append(f"- **分红与回购**：累计分红 {div_s} {amt_unit}、累计回购 {bb_s} {amt_unit}{ret_part}。")
    if ct.get("funding_verdict"):
        ext_bits: list[str] = []
        if ct.get("net_external_financing_sum_yi") is not None:
            ext_bits.append(f"净外部融资代理 {ct['net_external_financing_sum_yi']:+.2f} {amt_unit}")
        if ct.get("debt_delta_yi") is not None:
            ext_bits.append(f"有息负债（{ct.get('debt_span') or span}）净增 {ct['debt_delta_yi']:+.2f} {amt_unit}")
        if ct.get("net_debt_issued_sum_yi") is not None:
            ext_bits.append(f"直接发债净额 {ct['net_debt_issued_sum_yi']:+.2f} {amt_unit}")
        ext_s = f"（{'，'.join(ext_bits)}）" if ext_bits else ""
        notes.append(f"- **资金来源判定**：{ct['funding_verdict']}{ext_s}。")
    share_sbc_bits: list[str] = []
    if ct.get("shares_change_pct") is not None:
        wsh_s = (
            f"（加权平均股数 {ct.get('weighted_shares_span')} 变动 {ct['weighted_shares_change_pct']:+.1f}%）"
            if ct.get("weighted_shares_change_pct") is not None
            else ""
        )
        share_sbc_bits.append(f"期末总股本（{ct.get('shares_span') or span}）净变动 {ct['shares_change_pct']:+.1f}%{wsh_s}")
    if ct.get("sbc_sum_yi") is not None:
        sbc_bits = [f"覆盖 {ct.get('sbc_years_count')} 年"]
        if ct.get("sbc_to_ocf_pct") is not None:
            sbc_bits.append(f"占同期经营现金流 {ct['sbc_to_ocf_pct']:.1f}%")
        if ct.get("net_buyback_after_sbc_yi") is not None:
            sbc_bits.append(f"扣激励后净回购 {ct['net_buyback_after_sbc_yi']:.2f} {amt_unit}")
        share_sbc_bits.append(f"累计股权激励费用（SBC）{ct['sbc_sum_yi']:.2f} {amt_unit}（{'，'.join(sbc_bits)}）")
    if ct.get("buyback_timing_verdict"):
        share_sbc_bits.append(f"回购市盈率（PE）择时：{ct['buyback_timing_verdict']}")
    if share_sbc_bits:
        notes.append("- **股本、股权激励与回购择时**：" + "；".join(share_sbc_bits) + "。")
    if ct.get("roic_incl_gw_median_pct") is not None:
        basis = str(ct.get("roic_incl_gw_basis") or "NOPAT ÷ 期末投入资本（含商誉）")
        if "NOPAT" in basis and "税后净营业利润" not in basis:
            basis = basis.replace("NOPAT", "税后净营业利润（NOPAT）", 1)
        notes.append(
            f"- **含商誉投入资本回报率（ROIC）**：中位数 {ct['roic_incl_gw_median_pct']:.1f}%、"
            f"最新 {ct['roic_incl_gw_latest_pct']:.1f}%（口径：{basis}）。"
        )
        ma_evs = ct.get("major_ma_events") or []
        if ma_evs:
            notes.append("- **重大并购前后含商誉 ROIC 追踪**：")
            for ev in ma_evs:
                pre_s = f"{ev['roic_pre_avg_pct']:.1f}%" if ev.get("roic_pre_avg_pct") is not None else "—"
                cur_s = f"{ev['roic_year_pct']:.1f}%" if ev.get("roic_year_pct") is not None else "—"
                post_s = f"{ev['roic_post_avg_pct']:.1f}%" if ev.get("roic_post_avg_pct") is not None else "—"
                out_s = f"{ev['ma_outflow_yi']:.2f} {amt_unit}" if ev.get("ma_outflow_yi") is not None else "—"
                notes.append(f"  - {ev['year']}年（{out_s}）：前 {pre_s} → 当年 {cur_s} → 后 {post_s}")
    if notes:
        out.append("")
        out.append("**资本配置汇总**：")
        out.append("")
        out.extend(notes)
    return "\n".join(out)


def _render_price_section(
    dcf_ctx: dict[str, Any],
    raw_info: dict[str, Any],
    price_narrative: str,
    summary: dict[str, Any],
) -> str:
    ps_unit = raw_info["ps_unit"]
    base_reason = ""
    buy_note = f"中性合理值 {dcf_ctx['neutral_ps']} × 折扣 {dcf_ctx['std_disc']}/{dcf_ctx['deep_disc']}"
    if dcf_ctx.get("buy_zone_quote"):
        buy_note += f"（折合行情币种约 {dcf_ctx['buy_zone_quote']}，按 1 {dcf_ctx['qccy']} = {dcf_ctx['fx']:.4f} {dcf_ctx['ccy']}）"
    lines = [
        "## 3. Right Price",
        "",
        "| 项目 | 数值 | 口径说明 |",
        "|---|---|---|",
        f"| 理想买入区间（双档） | {dcf_ctx['buy_zone']} | {buy_note} |",
        f"| 合理建仓线（底仓上沿） | {dcf_ctx['starter_buy_line']} | 中性合理值 × (1 − 标准折扣 {dcf_ctx['std_disc']}) |",
        f"| 重仓击球区（加仓下沿） | ≤ {dcf_ctx['heavy_buy_line']} | min(悲观 × 0.85, 中性 × (1 − 深折扣 {dcf_ctx['deep_disc']})) |",
        f"| 悲观情景每股值 | {dcf_ctx['pess_ps']} | 显性期增速取保守档，永续增速 {dcf_ctx['g2_pct']}，r = {dcf_ctx['r_pct']} |",
        f"| 中性情景每股值 | {dcf_ctx['neutral_ps']} | 常态化基数 {dcf_ctx['base']} {summary['amount_unit']}，显性 5 年，r = {dcf_ctx['r_pct']} |",
        f"| 乐观情景每股值 | {dcf_ctx['opt_ps']} | 显性期增速取乐观档，永续增速 {dcf_ctx['g2_pct']}，r = {dcf_ctx['r_pct']} |",
        "| **卖出三线** ① 红线卖出（SELL 触发线） | 触发即执行 | 触发 H1–H5 任一证伪条款 |",
        "| **卖出三线** ② 逻辑坏卖出 | 触发即执行 | 核心壁垒或提价机制破产 |",
        f"| **卖出三线** ③ 极端高估卖出（双轨） | {dcf_ctx['sell_extreme']} | 3 年中性预期内部收益率（IRR）换仓线（含总股东回报与持有保护下限）与泡沫上限取低轨 |",
        "",
        price_narrative or f"当前参考股价对应反向现金流折现（DCF）隐含十年增速 {dcf_ctx['implied_g_10y']}，中性预期 IRR 为 {dcf_ctx['irr_3y']}。",
    ]
    return "\n".join(lines)


def _render_appendix(
    mode: str,
    summary: dict[str, Any],
    raw_info: dict[str, Any],
    cited_entries: Sequence[dict[str, Any]],
    dossier: dict[str, Any],
    val_params: dict[str, Any],
    web_entries: Sequence[dict[str, str]] = (),
) -> str:
    res = raw_info["res"]
    ps_unit = raw_info["ps_unit"]
    amt_unit = summary.get("amount_unit") or "亿"
    shares = raw_info["shares"] or 1.0
    base = raw_info["base"]
    g1s = raw_info["g1s"]
    g2 = raw_info["g2"]
    r = raw_info["r"]

    lines = ["## 附录：估值计算与复核留痕", ""]
    if mode == "cloud":
        lines.extend([
            "**手算台账**（严格依据 `../invest-shared/valuation-params.md`，纯算式复核，零外部脚本依赖）：",
            "",
            f"- 常态化股东盈余基数 = {base:.2f} {amt_unit}（{val_params.get('base_reason', '常态化扣非/扣股权激励基数')}）",
            f"- 折现方程：两段式显性 {raw_info['years']} 年 g1={raw_info['g1s']} + 永续 g2={g2:.1%}，r={r:.1%}",
            f"- 悲观总现值 = {res['vals'][0]:.2f} {amt_unit}；中性总现值 = {res['vals'][1]:.2f} {amt_unit}；乐观总现值 = {res['vals'][2]:.2f} {amt_unit}",
            f"- 中性每股值 = {res['vals'][1]:.2f} ÷ {shares:.4f} = {res['vals'][1] / shares:.2f} {ps_unit}",
        ])
    else:
        g1_csv = ",".join(f"{x:.3f}" for x in g1s)
        fx_flag = f" --fx {raw_info['fx']:.4f}" if raw_info.get("qccy") != raw_info.get("ccy") else ""
        nc_val = float(raw_info.get("excess_net_cash") or 0.0)
        nc_flag = f" --excess-net-cash {nc_val:.2f}" if nc_val > 0 else ""
        nc_cons = float(raw_info.get("excess_conserv") or 0.0)
        igr_nc_flag = f" --excess-net-cash {nc_cons:.2f}" if nc_cons > 0 else ""
        nc_note = ""
        if nc_val > 0:
            nc_op = float(raw_info.get("op_base") or base)
            nc_note = (
                f"；超额净现金独立加回（R1）：税前 {nc_val:.2f} {amt_unit} × {raw_info.get('cash_haircut', dcf_scenario.DEFAULT_CASH_HAIRCUT):.0%}"
                f" = {nc_cons:.2f} {amt_unit}（利息去重后经营基数 {nc_op:.2f} {amt_unit}）"
            )
        ni_for_rev = float(raw_info.get("op_base") or base) if nc_val > 0 else base
        lines.extend([
            "- **核查计算脚本留痕**：",
            "```bash",
            f"python3 scripts/run_3r_check.py <工作目录>/bundle.json",
            f"python3 scripts/dcf_scenario.py {base:.2f} --bundle <工作目录>/bundle.json --g1 {g1_csv} --g2 {g2:.3f} --risk-tier {raw_info['risk_tier']} --rf {raw_info['rf']:.3f} --certainty {raw_info['certainty']} --payout {raw_info['payout']:.3f}{fx_flag}{nc_flag}",
            f"python3 scripts/implied_growth_revalue.py --price {raw_info['price'] or 0:.2f} --shares {shares:.4f} --ni-fwd {ni_for_rev:.2f} --r {r:.3f}{igr_nc_flag}",
            "```",
            f"- 估值基数说明：{val_params.get('base_reason', '常态化股东盈余')}；中性总现值 {res['vals'][1]:.2f} {amt_unit}，每股 {raw_info['neutral_ps']}，理想买入区间 {raw_info['buy_zone']}{nc_note}。",
        ])

    cc = summary.get("combs_15x_crosscheck") or {}
    if cc and cc.get("fair_buy_line_quote") is not None:
        cc_fair = float(cc["fair_buy_line_quote"])
        cc_15 = cc.get("cap_15x_quote")
        cc_12 = cc.get("watch_12x_quote")
        zone_hi = ((raw_info.get("res") or {}).get("zone") or {}).get("hi")
        fx_v = float(raw_info.get("fx") or 1.0)
        dcf_hi_quote = (float(zone_hi) / fx_v) if (zone_hi is not None and fx_v > 0) else None
        if dcf_hi_quote is not None and dcf_hi_quote > cc_fair:
            prem = (dcf_hi_quote / cc_fair - 1.0) * 100.0 if cc_fair > 0 else 0.0
            lines.append(
                f"- [康姆斯 15x 交叉校验] 折现法合理建仓线（{dcf_hi_quote:.2f}）超出周期归一化上限"
                f"（{cc_fair:.2f}，15x 上限 {cc_15}，12x 击球线 {cc_12}）约 {prem:.1f}%，须写明护城河溢价理由。"
            )
        else:
            lines.append(
                f"- [康姆斯 15x 交叉校验] 折现法建仓线位于周期归一化上限（{cc_fair:.2f}，15x 上限 {cc_15}，12x 击球线 {cc_12}）内。"
            )

    lines.extend([
        "",
        "### r ±1pp 敏感性矩阵",
        "",
        "| r | 悲观 | 中性 | 乐观 |",
        "|---|---:|---:|---:|",
    ])
    for rr, row in res.get("sens") or []:
        lines.append(f"| {rr:.1%} | " + " | ".join(f"{x:.2f}" for x in row) + " |")

    lines.extend([
        "",
        "### 一手证据来源索引",
        "",
        "| 编号 | 层级 | 来源文件与定位 | 摘要 |",
        "|---|---|---|---|",
    ])
    for ev in cited_entries:
        loc = f"`{ev.get('file')}` L{ev.get('line_start')}-L{ev.get('line_end')}"
        lines.append(f"| [{ev['ref_num']}] | {ev.get('level', 'L1')} | {loc} | {ev.get('summary', '')} |")

    web_sec = _HC.render_web_evidence_section(web_entries)
    if web_sec:
        lines.extend(["", web_sec])

    tr_meta = dossier.get("transcript_meta") or {}
    if tr_meta.get("status") == "ok":
        lines.append(f"\n- 电话会转写索引：`{tr_meta.get('file')}`（期次 {tr_meta.get('body_period') or tr_meta.get('period')}，含问答 {tr_meta.get('has_qa')}）")
    else:
        lines.append("\n- 电话会转写状态：本期未提供完整转写文件，未引用未核实口头表述。")
    return "\n".join(lines)


def _extract_ground_truth(summary: dict[str, Any], dossier: Optional[dict[str, Any]] = None) -> dict[str, list[float]]:
    ring_gt: dict[str, list[float]] = {}
    ten_yr = summary.get("ten_year_metrics") or {}
    rows = list(ten_yr.values()) if ten_yr else []
    if isinstance(summary.get("latest_fy_metrics"), dict):
        rows.append(summary["latest_fy_metrics"])
    for key, dst_k in (
        ("ttm_parent_np_yi", "parent_net_profit"),
        ("suggested_owner_earnings_base", "parent_net_profit"),
    ):
        val = summary.get(key)
        if isinstance(val, (int, float)):
            ring_gt.setdefault(dst_k, []).append(float(val))
    for p in (dossier or {}).get("peer_summaries") or []:
        if not isinstance(p, dict):
            continue
        for src_k, dst_k in (
            ("gross_margin", "gross_margin"),
            ("operating_margin", "operating_margin"),
            ("roe", "roe"),
        ):
            pv = p.get(src_k)
            if isinstance(pv, (int, float)):
                ring_gt.setdefault(dst_k, []).append(float(pv) * 100.0)
    for row in rows:
        if not isinstance(row, dict):
            continue
        for src_k, dst_k in (
            ("revenue_yi", "revenue"),
            ("parent_np_yi", "parent_net_profit"),
            ("ocf_yi", "ocf"),
            ("capex_yi", "capex"),
            ("gross_margin_pct", "gross_margin"),
        ):
            val = row.get(src_k)
            if isinstance(val, (int, float)):
                ring_gt.setdefault(dst_k, []).append(float(val))
    cap_totals = (summary.get("outsiders_capital_allocation") or {}).get("totals") or {}
    for src_k, dst_k in (
        ("ocf_sum_yi", "ocf"),
        ("capex_sum_yi", "capex"),
        ("fcf_sum_yi", "fcf"),
    ):
        val = cap_totals.get(src_k)
        if isinstance(val, (int, float)):
            ring_gt.setdefault(dst_k, []).append(float(val))
    pool = (dossier or {}).get("ground_truth_pool") or {}
    return _HC.merge_ground_truth_pools(pool, ring_gt)


def _render_peer_table(dossier: dict[str, Any]) -> str:
    peers = dossier.get("peer_summaries") or []
    if not peers:
        return ""
    lines = [
        "**可比同行横向对标**：",
        "",
        "| 公司 | 期次 | 营收同比 | 毛利率 | 营业利润率 | 净资产收益率（ROE） | 净现比 | 资本开支（CapEx）/营收 |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    def _fp(val: Any, is_pct: bool = True) -> str:
        if not isinstance(val, (int, float)):
            return "—"
        return f"{float(val):.1%}" if is_pct else f"{float(val):.2f}"
    for p in peers:
        lines.append(
            f"| {p.get('company')} | {p.get('period')} | {_fp(p.get('revenue_yoy'))} | {_fp(p.get('gross_margin'))} | "
            f"{_fp(p.get('operating_margin'))} | {_fp(p.get('roe'))} | {_fp(p.get('ocf_to_np'), False)} | {_fp(p.get('capex_to_rev'))} |"
        )
    return "\n".join(lines)


def _render_charts_if_requested(
    charts_dir: Optional[Path],
    summary: dict[str, Any],
    bundle_path: Optional[Path] = None,
) -> dict[str, Any]:
    if charts_dir is None:
        return {"status": "not_requested"}
    years = list(reversed(summary.get("years") or []))
    metrics = summary.get("ten_year_metrics") or {}
    amt_unit = summary.get("amount_unit") or "亿"
    company = str(summary.get("company") or summary.get("code") or "")
    charts: list[dict[str, Any]] = []
    if years:
        xs = [str(y) for y in years]
        roes = [((metrics.get(y) or {}).get("roe_pct")) for y in xs]
        if any(v is not None for v in roes):
            charts.append({
                "file": "chart_roe.png",
                "kind": "line",
                "title": f"{company} 长期 ROE 趋势（>15% 及格）",
                "x": xs,
                "y_label": "ROE (%)",
                "series": [{"name": "账面 ROE", "values": roes, "color": "blue", "marker": "o"}],
                "ref_lines": [{"y": 15.0, "label": "15% 合格线", "color": "amber"}],
            })
        gms = [((metrics.get(y) or {}).get("gross_margin_pct")) for y in xs]
        spreads = [((metrics.get(y) or {}).get("gross_sell_spread_pct")) for y in xs]
        if any(v is not None for v in gms):
            gm_series = [{"name": "毛利率", "values": gms, "color": "blue", "marker": "o"}]
            if any(v is not None for v in spreads):
                gm_series.append({"name": "毛销差", "values": spreads, "color": "amber", "marker": "s"})
            charts.append({
                "file": "chart_gm.png",
                "kind": "line",
                "title": f"{company} 毛利率与毛销差稳定性",
                "x": xs,
                "y_label": "百分比 (%)",
                "series": gm_series,
            })
        nps = [((metrics.get(y) or {}).get("parent_np_yi")) for y in xs]
        ocfs = [((metrics.get(y) or {}).get("ocf_yi")) for y in xs]
        cash_pts = [(y, n, o) for y, n, o in zip(xs, nps, ocfs) if n is not None and o is not None]
        if cash_pts:
            charts.append({
                "file": "chart_cash.png",
                "kind": "bar_grouped",
                "title": f"{company} 净利润与经营现金流对照",
                "x": [y for y, _, _ in cash_pts],
                "y_label": amt_unit,
                "series": [
                    {"name": "归母净利", "values": [n for _, n, _ in cash_pts], "color": "gray"},
                    {"name": "经营现金流", "values": [o for _, _, o in cash_pts], "color": "blue"},
                ],
            })
        else:
            ocf_pts = [(y, o) for y, o in zip(xs, ocfs) if o is not None]
            if ocf_pts:
                charts.append({
                    "file": "chart_cash.png",
                    "kind": "bar",
                    "title": f"{company} 经营现金流年度表现",
                    "x": [y for y, _ in ocf_pts],
                    "y": [o for _, o in ocf_pts],
                    "y_label": amt_unit,
                    "bar_colors": "blue",
                    "value_fmt": "{:.1f}",
                })
        caps = [((metrics.get(y) or {}).get("capex_yi")) for y in xs]
        cap_pts = [(y, c) for y, c in zip(xs, caps) if c is not None]
        if cap_pts:
            charts.append({
                "file": "chart_capex.png",
                "kind": "bar",
                "title": f"{company} 资本开支年度投入节奏",
                "x": [y for y, _ in cap_pts],
                "y": [c for _, c in cap_pts],
                "y_label": amt_unit,
                "bar_colors": "blue",
                "value_fmt": "{:.1f}",
            })
    if not charts:
        return {"status": "no_series_data"}

    charts_dir.mkdir(parents=True, exist_ok=True)
    charts_json_path = charts_dir / "charts.json"
    charts_json_path.write_text(
        json.dumps({"output_dir": str(charts_dir), "charts": charts}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tpl_dir = _SCRIPT_DIR.parent / "templates" / "charts"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if bundle_path and bundle_path.is_file():
        subprocess.run(
            [sys.executable, "-B", str(tpl_dir / "build_pe_series.py"), str(bundle_path), "--merge", str(charts_json_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    proc = subprocess.run(
        [sys.executable, "-B", str(tpl_dir / "render_charts.py"), str(charts_json_path), "--out", str(charts_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        if "matplotlib" in err or "No module named" in err:
            return {"status": "charts_skipped_no_matplotlib", "charts_json": str(charts_json_path)}
        return {"status": "error", "error": err[:300], "charts_json": str(charts_json_path)}
    pngs = sorted(p.name for p in charts_dir.glob("chart_*.png") if p.is_file())
    return {"status": "ok", "charts_json": str(charts_json_path), "files": pngs}


def hydrate_ring(
    *,
    dossier_path: Path,
    judgment_path: Path,
    out_path: Path,
    precalc_dir: Optional[Path] = None,
    charts_dir: Optional[Path] = None,
    bundle_path: Optional[Path] = None,
    mode: str = "local",
    run_lint: bool = False,
    append_done: bool = False,
) -> dict[str, Any]:
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    blocks = _HC.parse_judgment(judgment_path)

    need_ev = blocks.get("need_evidence")
    if isinstance(need_ev, list) and need_ev:
        return {
            "ok": True,
            "status": "need_evidence",
            "ring": "3r",
            "need_evidence": need_ev,
        }

    pdir = precalc_dir or (dossier_path.parent / "precalc")
    summary_path = pdir / "3r_summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {
        "company": dossier["meta"].get("company"),
        "code": dossier["meta"].get("code"),
        "market": dossier["meta"].get("market"),
        "currency": dossier["meta"].get("currency") or "CNY",
        "quote_currency": dossier["meta"].get("quote_currency") or dossier["meta"].get("currency") or "CNY",
        "amount_unit": "亿",
        "period": dossier["meta"].get("period"),
        "as_of": dossier["meta"].get("as_of"),
        "years": [],
        "ten_year_metrics": {},
        "latest_fy_metrics": {},
    }

    meta_blk = blocks.get("meta") if isinstance(blocks.get("meta"), dict) else {}
    val_params = blocks.get("valuation_params") if isinstance(blocks.get("valuation_params"), dict) else {}
    try:
        dcf_ctx, raw_info = _run_declarative_valuation(
            val_params,
            summary,
            tier_label=str(meta_blk.get("tier_label") or ""),
        )
    except ValueError as exc:
        return {
            "ok": False,
            "status": "error",
            "ring": "3r",
            "error": str(exc),
            "failed_codes": ["VALUATION_PARAM_ERROR"],
        }

    price_narrative_raw = str(blocks.get("price_narrative") or "")
    price_narrative, unresolved = _HC.render_placeholders(price_narrative_raw, {"dcf": dcf_ctx})

    ccy = summary.get("currency") or "CNY"
    qccy = summary.get("quote_currency") or ccy
    pe_note = f"`as_of`: {summary.get('as_of')} ｜ `data_through`: {summary.get('period')} ｜ 报表币种: {ccy}"
    if qccy != ccy:
        pe_note += f"（行情币种 {qccy}）"

    summary_rows = str(blocks.get("summary_table_rows") or "| 1. 存在性（B1） | — | ⚠️ | — | H1（下年年报） |").strip()
    business_blk = str(blocks.get("business") or "- **M0 赚钱机制**：待补充。\n- **B1 需求长青与抹掉测试**：待补充。\n- **B2 护城河战史与鱼塘份额**：待补充。").strip()
    pp_blk = str(blocks.get("pricing_power") or "- **B3 提价权（危机压力测试）**：**B 级**。毛利率保持稳定。").strip()
    moat_blk = str(blocks.get("moat_and_roic") or "- **B4–B5 含金量与复利引擎**：自由现金流转化稳健。\n- **B6 侵蚀因子**：关注竞争变化。").strip()
    people_blk = str(blocks.get("people") or "- **P1 十年资本配置总账**：持续分红并控制摊薄。\n- **P2 诚信与利益一致三红线**：治理记录平稳。").strip()
    falsify_rows = str(blocks.get("falsify_rows") or "| H1 | 毛利率 | 连续 2 年低于 30% | FY2027 年报 | 触及红线卖出 |").strip()

    body_sections = [
        f"# {summary.get('company')}（{summary.get('code')}）3R 分析",
        "",
        f"> {pe_note}",
        "",
        f"**摘要定级**：**{meta_blk.get('tier_label', '合格（标准配置）')}**——{meta_blk.get('headline', '商业模式与资本配置稳健。')} 理想买入区间 **{dcf_ctx['buy_zone']}**（详细估值测算见 §3）。",
        "",
        "| 维度 | 核心判语 | 等级 | 最关键数字证据 | 证伪条件与时点 |",
        "|---|---|---|---|---|",
        summary_rows,
        "",
        "## 1. Right Business",
        "",
        business_blk,
        "",
        "**十年核心财务与提价权序列（最新年在左）**：",
        "",
        _render_ten_year_table(summary),
        "",
        *(
            [_render_peer_table(dossier), ""]
            if _render_peer_table(dossier)
            else []
        ),
        pp_blk,
        "",
        moat_blk,
        "",
        "## 2. Right People",
        "",
        people_blk,
        "",
        "**十年《商界局外人》五方向资本配置总账（最新年在左）**：",
        "",
        _render_capital_allocation_table(summary) or "（当前数据包暂无十年资本配置明细）",
        "",
        _render_price_section(dcf_ctx, raw_info, price_narrative, summary),
        "",
        "## 4. 边界与证伪表",
        "",
        "| 条款 | 监控指标 | 数字阈值 | 验证时点 | 触发动作 |",
        "|---|---|---|---|---|",
        falsify_rows,
    ]
    body_text = "\n".join(body_sections)

    purified_body, cited_entries, purify_notes = _HC.compile_citations(
        body_text, dossier.get("evidence_registry") or []
    )
    web_entries = _HC.parse_web_evidence(blocks.get("web_evidence"))
    web_check = _HC.validate_web_evidence(purified_body, web_entries)
    appendix = _render_appendix(mode, summary, raw_info, cited_entries, dossier, val_params, web_entries=web_entries)
    dq = _HC.load_dossier_dq(dossier, dossier_path)
    full_md = purified_body + "\n\n" + appendix
    full_md = _HC.inject_dq_badge(full_md, dq)
    dq_sec = _HC.render_dq_gap_section(dq, ring="3r")
    if dq_sec:
        full_md = full_md.rstrip() + "\n\n" + dq_sec
    full_md, layout_stats = _HC.format_mobile_readability(full_md)
    full_md, w1_added = _HC.auto_annotate_w1(full_md)
    full_md, ccy_warns = _HC.normalize_currency_and_format(full_md, ccy, append_done=append_done)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(full_md, encoding="utf-8")

    grounding = _HC.audit_numeric_grounding(purified_body, _extract_ground_truth(summary, dossier))

    lint_items: list[dict[str, Any]] = []
    failed_codes: list[str] = []
    warn_codes: list[str] = []
    if run_lint:
        proc = subprocess.run(
            [sys.executable, "-B", str(_SCRIPT_DIR / "lint_report.py"), "--md", str(out_path), "--mode", mode, "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        )
        if proc.stdout.strip():
            try:
                lint_items = json.loads(proc.stdout)
                failed_codes = [x["code"] for x in lint_items if x.get("status") == "FAIL"]
                warn_codes = [x["code"] for x in lint_items if x.get("status") == "WARN"]
            except ValueError:
                failed_codes = ["LINT_PARSE_ERROR"]
        if proc.returncode != 0 and not failed_codes:
            failed_codes.append(f"LINT_EXIT_{proc.returncode}")

    if unresolved:
        failed_codes.append("UNRESOLVED_PLACEHOLDER")
    if not grounding["ok"]:
        failed_codes.append("NUMERIC_GROUNDING_MISMATCH")
    if not web_check["ok"]:
        failed_codes.append("WEB_EVIDENCE_UNGROUNDED")

    charts_res = _render_charts_if_requested(charts_dir, summary, bundle_path=bundle_path)

    return {
        "ok": len(failed_codes) == 0,
        "status": "hydrated",
        "ring": "3r",
        "report_path": str(out_path),
        "dcf": {
            "buy_zone": dcf_ctx["buy_zone"],
            "starter_buy_line": dcf_ctx["starter_buy_line"],
            "heavy_buy_line": dcf_ctx["heavy_buy_line"],
            "pess_ps": dcf_ctx["pess_ps"],
            "neutral_ps": dcf_ctx["neutral_ps"],
            "opt_ps": dcf_ctx["opt_ps"],
            "sell_extreme": dcf_ctx["sell_extreme"],
            "implied_g_10y": dcf_ctx["implied_g_10y"],
        },
        "charts": charts_res,
        "unresolved_placeholders": unresolved,
        "w1_auto_annotated": w1_added,
        "readability": layout_stats,
        "purification_notes": purify_notes,
        "currency_warnings": ccy_warns,
        "grounding": grounding,
        "web_evidence": web_check,
        "lint": lint_items,
        "failed_codes": failed_codes,
        "warn_codes": warn_codes,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Hydrate 3R judgment increment into report & run lint")
    ap.add_argument("--dossier", required=True, help="Path to dossier.json")
    ap.add_argument("--judgment", required=True, help="Path to judgment (.md or .json)")
    ap.add_argument("--out", required=True, help="Output report path")
    ap.add_argument("--precalc-dir", default=None, help="Override precalc dir")
    ap.add_argument("--charts-dir", default=None, help="Optional output dir for rendered PNG charts")
    ap.add_argument("--bundle", default=None, help="Optional bundle.json path for PE percentile chart")
    ap.add_argument("--mode", choices=("local", "cloud"), default="local", help="Lint mode")
    ap.add_argument("--run-lint", action="store_true", help="Run lint_report.py after hydration")
    ap.add_argument("--append-done", action="store_true", help="Append DONE line")
    ap.add_argument("--json", action="store_true", help="Print JSON payload")
    args = ap.parse_args(argv)

    res = hydrate_ring(
        dossier_path=Path(args.dossier).expanduser().resolve(),
        judgment_path=Path(args.judgment).expanduser().resolve(),
        out_path=Path(args.out).expanduser().resolve(),
        precalc_dir=Path(args.precalc_dir).expanduser().resolve() if args.precalc_dir else None,
        charts_dir=Path(args.charts_dir).expanduser().resolve() if args.charts_dir else None,
        bundle_path=Path(args.bundle).expanduser().resolve() if args.bundle else None,
        mode=args.mode,
        run_lint=args.run_lint,
        append_done=args.append_done,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"3r hydrated ok={res['ok']} -> {args.out}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
