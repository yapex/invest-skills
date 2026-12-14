#!/usr/bin/env python3
"""3r-framework per-ring compiler: runs 6 core calculators and emits brief_3r.md + precalc/3r_summary.json."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import _common  # noqa: E402
import pricing_power  # noqa: E402

SKILL_DIR = _SCRIPT_DIR.parent


def _run_3r_calculators(bundle_path: Path, precalc_dir: Path) -> tuple[bool, str]:
    cmd = [sys.executable, "-B", str(_SCRIPT_DIR / "run_3r_check.py"), str(bundle_path), "--skip-validate"]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
    )
    txt = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
    (precalc_dir / "3r_check.txt").write_text(txt, encoding="utf-8")
    return proc.returncode == 0, txt


def _build_ten_year_rows(bundle: dict[str, Any]) -> tuple[list[int], dict[str, dict[str, Optional[float]]]]:
    meta = bundle.get("meta") or {}
    mkt = _common.normalize_market(meta.get("market"))
    spec = _common.get_market_spec(mkt)

    rev_map: dict[int, float] = {}
    for rf in spec["revenue_fields"]:
        cand = _common.fy(bundle, rf)
        if cand:
            rev_map = cand
            break

    np_map = _common.fy(bundle, "parent_net_profit")
    ocf_map = _common.fy(bundle, "operating_cash_flow")
    capex_map = _common.fy(bundle, "capital_expenditure")
    gp_map = _common.fy(bundle, "gross_profit")
    cost_map = _common.fy(bundle, "operating_cost")
    eq_map = _common.fy(bundle, "parent_equity") or _common.fy(bundle, "total_equity")
    exp_field = "sga_expense" if mkt == "us" else "sell_expense"
    exp_map = _common.fy(bundle, exp_field)

    years = sorted(set(rev_map) | set(np_map), reverse=True)[:10]
    metrics: dict[str, dict[str, Optional[float]]] = {}
    for y in years:
        rev = rev_map.get(y)
        npv = np_map.get(y)
        ocf = ocf_map.get(y)
        cap = capex_map.get(y)
        gp = gp_map.get(y) if y in gp_map else ((rev - cost_map[y]) if (rev is not None and y in cost_map) else None)
        eq = eq_map.get(y)
        expv = exp_map.get(y)

        gm = (gp / rev * 100.0) if (gp is not None and rev) else None
        exp_pct = (abs(expv) / rev * 100.0) if (expv is not None and rev) else None
        spread = (gm - exp_pct) if (gm is not None and exp_pct is not None) else None
        roe = (npv / eq * 100.0) if (npv is not None and eq) else None
        ocf_np = (ocf / npv) if (ocf is not None and npv) else None

        metrics[str(y)] = {
            "revenue_yi": round(rev / _common.YI, 2) if rev is not None else None,
            "parent_np_yi": round(npv / _common.YI, 2) if npv is not None else None,
            "ocf_yi": round(ocf / _common.YI, 2) if ocf is not None else None,
            "capex_yi": round(abs(cap) / _common.YI, 2) if cap is not None else None,
            "gross_margin_pct": round(gm, 1) if gm is not None else None,
            "gross_sell_spread_pct": round(spread, 1) if spread is not None else None,
            "roe_pct": round(roe, 1) if roe is not None else None,
            "ocf_to_np": round(ocf_np, 2) if ocf_np is not None else None,
        }
    return years, metrics


def _detect_adapters(bundle: dict[str, Any], pp_summary: dict[str, Any]) -> list[str]:
    meta = bundle.get("meta") or {}
    ind = str(meta.get("industry") or meta.get("sector") or "")
    adapters: list[str] = []
    if any(k in ind for k in ("电力", "水电", "燃气", "公用", "Utility")):
        adapters.append("adapters/regulated-utility.md")
    if any(k in ind for k in ("化工", "钢铁", "煤炭", "周期", "机械", "能源", "制造")):
        adapters.append("adapters/heavy-asset-g3.md")
    return adapters


def _summarize_3r_check(calc_txt: str, per_section_limit: int = 1250) -> str:
    """Keep header + conclusion/verdict tail of ALL 6 run_3r_check sections without mid-run truncation."""
    if not calc_txt.strip():
        return "（无计算器输出）"
    parts = re.split(r"(?=^={6,}\s*\[\d+/\d+\][^\n]*={6,}$)", calc_txt.strip(), flags=re.M)
    rendered: list[str] = []
    for part in parts:
        chunk = part.strip()
        if not chunk:
            continue
        if len(chunk) <= per_section_limit:
            rendered.append(chunk)
            continue
        lines = chunk.splitlines()
        head = lines[:4]
        head_txt = "\n".join(head)
        marker = "  ...（逐年明细已并入上方总表，保留计算器核心判语与预警如下）..."
        rem = per_section_limit - len(head_txt) - len(marker) - 4
        tail_lines: list[str] = []
        used = 0
        for ln in reversed(lines[4:]):
            cost = len(ln) + 1
            if used + cost > rem and tail_lines:
                break
            tail_lines.append(ln)
            used += cost
        tail_lines.reverse()
        rendered.append("\n".join([head_txt, marker, *tail_lines]))
    return "\n\n".join(rendered)


def _compute_buyback_pe_timing(
    bundle: dict[str, Any],
    bb_by_year: dict[int, float],
) -> tuple[Optional[float], str]:
    """Compute value-weighted PE-TTM percentile across positive buyback years (Thorndike timing)."""
    positive_years = {y: abs(v) for y, v in bb_by_year.items() if isinstance(v, (int, float)) and abs(v) > 0}
    if not positive_years:
        return None, "无显著回购"
    monthly: dict[str, float] = {}
    try:
        pe_items = _common.market_series(bundle, "pe_ttm")
    except ValueError:
        return None, "PE 序列单位不合规，暂不判择时"
    for d, v in pe_items:
        if isinstance(v, (int, float)) and math.isfinite(float(v)) and float(v) > 0:
            monthly[str(d)[:7]] = float(v)
    seq_pes = list(monthly.values())
    if len(seq_pes) < 20:
        return None, f"PE 月度样本不足（{len(seq_pes)}<20 个月），暂不判择时"
    weighted_pairs: list[tuple[float, float]] = []
    for yr, amt in positive_years.items():
        yr_pes = [pv for ym, pv in monthly.items() if ym.startswith(f"{yr}-")]
        if not yr_pes:
            continue
        med_pe = statistics.median(yr_pes)
        pct = sum(1 for p in seq_pes if p <= med_pe) / len(seq_pes) * 100.0
        weighted_pairs.append((amt, pct))
    if not weighted_pairs:
        return None, "回购年份超出 10 年 PE 序列窗口，暂不判择时"
    total_amt = sum(a for a, _ in weighted_pairs)
    w_pct = round(sum(a * p for a, p in weighted_pairs) / total_amt, 1)
    if w_pct < 30.0:
        verdict = f"✅ 低位理性回购（金额加权 {w_pct:.1f}% 分位 <30%）"
    elif w_pct <= 70.0:
        verdict = f"⚠️ 中性择时（金额加权 {w_pct:.1f}% 分位，30–70%）"
    else:
        verdict = f"❌ 高位接盘隐患（金额加权 {w_pct:.1f}% 分位 >70%）"
    return w_pct, verdict


def _build_outsiders_capital_ledger(bundle: dict[str, Any], dossier: dict[str, Any]) -> dict[str, Any]:
    """Compile 10-year 5-lever The Outsiders capital allocation ledger from bundle + manifest."""
    yi = _common.YI
    ocf_m = _common.fy(bundle, "operating_cash_flow")
    cap_m = _common.fy(bundle, "capital_expenditure")
    cfi_m = _common.fy(bundle, "investing_cash_flow")
    rd_m = _common.fy(bundle, "rd_expense")
    div_m = _common.fy(bundle, "dividends_paid")
    bb_m = _common.fy(bundle, "buyback_paid")
    sh_m = _common.fy(bundle, "total_shares")
    gw_m = _common.fy(bundle, "goodwill")
    ta_m = _common.fy(bundle, "total_assets")
    eq_m = _common.fy(bundle, "parent_equity") or _common.fy(bundle, "total_equity")
    td_m = _common.fy(bundle, "total_debt")
    std_m = _common.fy(bundle, "short_term_debt")
    ltd_m = _common.fy(bundle, "long_term_debt")
    cash_m = _common.fy(bundle, "cash_and_equivalents")
    cff_m = _common.fy(bundle, "financing_cash_flow")

    years = sorted(
        set(ocf_m) | set(cap_m) | set(div_m) | set(bb_m) | set(gw_m) | set(sh_m),
        reverse=True,
    )[:10]
    if not years:
        return {"years": [], "per_year": {}, "totals": {}}

    per_year: dict[str, dict[str, Optional[float]]] = {}
    for y in years:
        ocf = ocf_m.get(y)
        cap = abs(cap_m[y]) if y in cap_m else None
        cfi = cfi_m.get(y)
        fcf = (ocf - cap) if (ocf is not None and cap is not None) else None
        # Investing cash flow is negative for outflows; adding back abs(CapEx) isolates net M&A/investment flows
        non_capex_cfi = (cfi + cap) if (cfi is not None and cap is not None) else None
        debt = td_m.get(y)
        if debt is None and (y in std_m or y in ltd_m):
            debt = float(std_m.get(y) or 0.0) + float(ltd_m.get(y) or 0.0)
        cash = cash_m.get(y)
        per_year[str(y)] = {
            "ocf_yi": round(ocf / yi, 2) if ocf is not None else None,
            "capex_yi": round(cap / yi, 2) if cap is not None else None,
            "fcf_yi": round(fcf / yi, 2) if fcf is not None else None,
            "non_capex_cfi_yi": round(non_capex_cfi / yi, 2) if non_capex_cfi is not None else None,
            "goodwill_yi": round(abs(gw_m[y]) / yi, 2) if y in gw_m else None,
            "dividends_yi": round(abs(div_m[y]) / yi, 2) if y in div_m else None,
            "buyback_yi": round(abs(bb_m[y]) / yi, 2) if y in bb_m else None,
            "shares_yi": round(sh_m[y] / yi, 3) if y in sh_m else None,
            "total_debt_yi": round(debt / yi, 2) if debt is not None else None,
            "net_debt_yi": round((debt - cash) / yi, 2) if (debt is not None and cash is not None) else None,
            "cff_yi": round(cff_m[y] / yi, 2) if y in cff_m else None,
            "rd_yi": round(abs(rd_m[y]) / yi, 2) if y in rd_m else None,
        }

    def _sum_col(key: str) -> Optional[float]:
        vals = [per_year[str(y)][key] for y in years if per_year[str(y)][key] is not None]
        return round(sum(vals), 2) if vals else None

    ocf_sum = _sum_col("ocf_yi")
    cap_sum = _sum_col("capex_yi")
    fcf_sum = _sum_col("fcf_yi")
    rd_sum = _sum_col("rd_yi")
    non_cap_sum = _sum_col("non_capex_cfi_yi")
    div_sum = _sum_col("dividends_yi")
    bb_sum = _sum_col("buyback_yi")

    yrs_asc = sorted(years)
    gw_pairs = [(y, per_year[str(y)]["goodwill_yi"]) for y in yrs_asc if per_year[str(y)]["goodwill_yi"] is not None]
    max_gw_jump: Optional[dict[str, Any]] = None
    for idx in range(1, len(gw_pairs)):
        y_cur, g_cur = gw_pairs[idx]
        _, g_prev = gw_pairs[idx - 1]
        delta = round(g_cur - g_prev, 2)
        if max_gw_jump is None or delta > max_gw_jump["delta_yi"]:
            max_gw_jump = {"year": y_cur, "delta_yi": delta}

    sh_pairs = [per_year[str(y)]["shares_yi"] for y in yrs_asc if per_year[str(y)]["shares_yi"] is not None]
    sh_chg_pct = round((sh_pairs[-1] - sh_pairs[0]) / sh_pairs[0] * 100.0, 1) if (len(sh_pairs) >= 2 and sh_pairs[0]) else None

    xbrl_sup = dossier.get("xbrl_supplemental") or {}
    sbc_vals: list[float] = []
    for y in years:
        rec = xbrl_sup.get(f"FY{y}")
        if isinstance(rec, dict) and isinstance(rec.get("sbc_expense"), (int, float)):
            # xbrl_supplemental records USD_mn; divide by 100 -> 亿
            sbc_vals.append(float(rec["sbc_expense"]) / 100.0)
    sbc_sum = round(sum(sbc_vals), 2) if sbc_vals else None

    w_pe_pct, timing_verdict = _compute_buyback_pe_timing(bundle, bb_m)

    debt_pairs = [per_year[str(y)]["total_debt_yi"] for y in yrs_asc if per_year[str(y)]["total_debt_yi"] is not None]
    latest_y = years[0]
    latest_gw = per_year[str(latest_y)]["goodwill_yi"]
    latest_ta = (ta_m[latest_y] / yi) if latest_y in ta_m else None
    latest_eq = (eq_m[latest_y] / yi) if latest_y in eq_m else None
    latest_nd = per_year[str(latest_y)]["net_debt_yi"]
    latest_ocf = per_year[str(latest_y)]["ocf_yi"]
    inflow_years = [y for y in yrs_asc if (per_year[str(y)]["cff_yi"] or 0.0) > 0.1]

    totals = {
        "span_years": f"{yrs_asc[0]}–{yrs_asc[-1]}" if len(yrs_asc) >= 2 else str(yrs_asc[0]),
        "years_count": len(years),
        "ocf_sum_yi": ocf_sum,
        "capex_sum_yi": cap_sum,
        "capex_to_ocf_pct": round(cap_sum / ocf_sum * 100.0, 1) if (cap_sum is not None and ocf_sum) else None,
        "fcf_sum_yi": fcf_sum,
        "rd_sum_yi": rd_sum,
        "non_capex_cfi_sum_yi": non_cap_sum,
        "goodwill_start_yi": gw_pairs[0][1] if gw_pairs else None,
        "goodwill_end_yi": gw_pairs[-1][1] if gw_pairs else None,
        "goodwill_peak_yi": max((g for _, g in gw_pairs), default=None),
        "max_goodwill_jump": max_gw_jump,
        "latest_goodwill_to_assets_pct": round(latest_gw / latest_ta * 100.0, 1) if (latest_gw is not None and latest_ta) else None,
        "latest_goodwill_to_equity_pct": round(latest_gw / latest_eq * 100.0, 1) if (latest_gw is not None and latest_eq) else None,
        "div_sum_yi": div_sum,
        "div_to_fcf_pct": round(div_sum / fcf_sum * 100.0, 1) if (div_sum is not None and fcf_sum and fcf_sum > 0) else None,
        "positive_div_years": sum(1 for y in years if (per_year[str(y)]["dividends_yi"] or 0.0) > 0),
        "bb_sum_yi": bb_sum,
        "bb_to_fcf_pct": round(bb_sum / fcf_sum * 100.0, 1) if (bb_sum is not None and fcf_sum and fcf_sum > 0) else None,
        "shares_start_yi": sh_pairs[0] if sh_pairs else None,
        "shares_end_yi": sh_pairs[-1] if sh_pairs else None,
        "shares_change_pct": sh_chg_pct,
        "sbc_sum_yi": sbc_sum,
        "buyback_weighted_pe_pct": w_pe_pct,
        "buyback_timing_verdict": timing_verdict,
        "debt_start_yi": debt_pairs[0] if debt_pairs else None,
        "debt_end_yi": debt_pairs[-1] if debt_pairs else None,
        "debt_peak_yi": max(debt_pairs, default=None),
        "latest_net_debt_yi": latest_nd,
        "net_debt_to_ocf": round(latest_nd / latest_ocf, 2) if (latest_nd is not None and latest_ocf) else None,
        "net_financing_inflow_years": inflow_years,
    }
    return {"years": years, "per_year": per_year, "totals": totals}


def _select_qualitative_evidence(
    evidence_registry: Sequence[dict[str, Any]],
    budget_chars: int = 6500,
) -> list[dict[str, Any]]:
    priority_order = {
        "strategy_candor": 0,
        "ma_divestiture": 1,
        "capital_allocation": 2,
        "transcript_remarks": 3,
        "transcript_qa": 4,
        "transcript_quant": 5,
        "audit_governance": 6,
    }
    sorted_ev = sorted(
        list(evidence_registry),
        key=lambda e: (priority_order.get(str(e.get("category") or ""), 9), int(e.get("ref_num") or 999)),
    )
    chosen: list[dict[str, Any]] = []
    used = 0
    for ev in sorted_ev:
        ex = str(ev.get("excerpt") or "")
        if not ex:
            continue
        need = len(ex) + 120
        if used + need > budget_chars and chosen:
            continue
        chosen.append(ev)
        used += need
        if used >= budget_chars:
            break
    return chosen


def _build_brief_3r(
    bundle: dict[str, Any],
    summary: dict[str, Any],
    dossier: dict[str, Any],
    risk_digest: Optional[dict[str, Any]],
    focus: str,
) -> str:
    meta = bundle.get("meta") or {}
    mkt = summary["market"]
    ccy = summary["currency"]
    qccy = summary["quote_currency"]
    years = summary["years"]
    metrics = summary["ten_year_metrics"]

    lines = [
        f"# 3R 预编译快路径任务书 · {meta.get('company')} ({meta.get('code')}) · {summary['period']}",
        "",
        "## 执行协议（0–1 轮有界取证）",
        "- 全部十年计算、定价权分析与一手证据已编译内嵌，**严禁调用 Bash/Python/grep 或读取其他技能文件**。",
        "- **默认 0 轮**：按下方 `<!-- BLOCK: ... -->` 锚点直接输出判断增量 Markdown（长文用原生 Markdown，仅 `meta` / `valuation_params` 用微型 JSON 块）。",
        "- **按需 1 轮补证**：若现有摘录缺少关键附注，仅输出 `<!-- BLOCK: need_evidence -->` JSON 数组（含 `file`、`query_or_section`、`reason`），由主机 0.2s 批量补齐后重跑一次。",
        "- **声明式估值**：你只需在 `valuation_params` 填正常化股东盈余基数（亿元）、`g1` 三档、`g2`、`risk_tier`、`certainty`；正文中用占位符 `{{dcf.buy_zone}}`、`{{dcf.pess_ps}}`、`{{dcf.neutral_ps}}`、`{{dcf.opt_ps}}`、`{{dcf.implied_g_10y}}`、`{{dcf.sell_extreme}}`，水合阶段自动实跑 `dcf_scenario.py` 回填精确结果。",
        "- **门禁红线**：正文禁出现 `BUY`/`SELL`（卖出三线说明除外）、`结论先行`/`先说结论`、裸文件名（`.txt`/`.pdf`）、`L行号`、`[call ...]`、`¥`；引用证据只用 `[1]`、`[2]` 轻量编号；英文缩写首现必附中文全称。",
        "",
        f"## 市场口径（{mkt.upper()}）",
        f"- 报表币种：`{ccy}`（金额单位 `{summary['amount_unit']}`）｜行情币种：`{qccy}`｜现价：`{summary.get('latest_close')}`｜总股本：`{summary.get('shares_yi')}` 亿股",
    ]
    if mkt == "us":
        lines.append("- 美股规则：合并 `sga_expense`（不拆 sell/admin），非日历财年须注明截止日，SBC 需扣减或单列。")
    elif mkt == "hk":
        lines.append("- 港股规则：注意财报原币与港元行情汇兑隔离；CapEx 认年报现金两行合计。")
    else:
        lines.append("- A 股规则：比率分母优先 `operating_revenue`，防财务子公司利息扰动。")
    if ccy != qccy:
        lines.append(
            f"- **双币种换算提醒**：当前报表基数为 `{ccy}` 而行情为 `{qccy}`，"
            f"必须在 `valuation_params` 中显式填写 `\"fx\"`（`1 {qccy} = ? {ccy}`，等价于 `dcf_scenario.py --fx`），"
            f"水合器会将现价统一折算为 `{ccy}` 计算 IRR 与卖点，并按报表原币种输出区间。"
        )
    if focus:
        lines.append(f"- 研究重点：{focus}")
    if summary.get("triggered_adapters"):
        lines.append(f"- 触发特例提示：{', '.join(summary['triggered_adapters'])}")
    if risk_digest:
        lines.append(f"- 排雷前置风险摘要（Wave-1 同步）：判定={risk_digest.get('verdict')}｜缺口={risk_digest.get('gaps_count')}｜预警={risk_digest.get('warnings_preview')}")

    lines.extend([
        "",
        "## 已预计算十年序列摘要（最新年在左）",
        f"| 指标（{summary['amount_unit']} / %） | " + " | ".join(str(y) for y in years) + " |",
        "|---|" + "|".join(["---:"] * len(years)) + "|",
    ])
    for lbl, key in (
        ("营收", "revenue_yi"),
        ("归母净利", "parent_np_yi"),
        ("经营现金流", "ocf_yi"),
        ("资本开支", "capex_yi"),
        ("毛利率%", "gross_margin_pct"),
        ("毛销差%", "gross_sell_spread_pct"),
        ("ROE%", "roe_pct"),
        ("净现比", "ocf_to_np"),
    ):
        vals = [str(metrics[str(y)].get(key) if metrics[str(y)].get(key) is not None else "—") for y in years]
        lines.append(f"| {lbl} | " + " | ".join(vals) + " |")

    lines.extend([
        "",
        "## 预计算 6 大核心计算器全量摘要（`run_3r_check.py` 1–6 全保留）",
        "```text",
        _summarize_3r_check(summary["check_excerpt"]),
        "```",
    ])

    cap = summary.get("outsiders_capital_allocation") or {}
    cap_years = cap.get("years") or []
    cap_py = cap.get("per_year") or {}
    ct = cap.get("totals") or {}
    amt_u = summary["amount_unit"]
    if cap_years:
        gw_jump = ct.get("max_goodwill_jump")
        gw_jump_s = f"{gw_jump['year']}年 +{gw_jump['delta_yi']} {amt_u}" if gw_jump else "无显著跃升"
        lines.extend([
            "",
            f"## 《商界局外人》十年资本配置五方向预计算总账（{ct.get('span_years', '')}）",
            f"- **① 有机再投资**：累计 OCF {ct.get('ocf_sum_yi')} {amt_u} / CapEx {ct.get('capex_sum_yi')} {amt_u}（占 OCF {ct.get('capex_to_ocf_pct')}%）/ FCF {ct.get('fcf_sum_yi')} {amt_u}；累计研发 {ct.get('rd_sum_yi')} {amt_u}",
            f"- **② 并购与剥离**：非 CapEx 投资现金净流合计 {ct.get('non_capex_cfi_sum_yi')} {amt_u}（负=净并购支出，正=剥离回笼）；商誉 {ct.get('goodwill_start_yi')} → 峰 {ct.get('goodwill_peak_yi')} → 末 {ct.get('goodwill_end_yi')} {amt_u}（最大单年跃升：{gw_jump_s}；商誉/总资产 {ct.get('latest_goodwill_to_assets_pct')}% / 占权益 {ct.get('latest_goodwill_to_equity_pct')}%）",
            f"- **③ 现金分红**：累计实付分红 {ct.get('div_sum_yi')} {amt_u}（占 FCF {ct.get('div_to_fcf_pct')}%，正分红 {ct.get('positive_div_years')}/{ct.get('years_count')} 年）",
            f"- **④ 回购与择时**：累计回购 {ct.get('bb_sum_yi')} {amt_u}（占 FCF {ct.get('bb_to_fcf_pct')}%）；期末总股本 {ct.get('shares_start_yi')} → {ct.get('shares_end_yi')} 亿股（净变动 {ct.get('shares_change_pct')}%）；已归集股权激励 SBC {ct.get('sbc_sum_yi')} {amt_u}；回购择时：{ct.get('buyback_timing_verdict')}",
            f"- **⑤ 债务与股权融资纪律**：有息负债 {ct.get('debt_start_yi')} → 峰 {ct.get('debt_peak_yi')} → 末 {ct.get('debt_end_yi')} {amt_u}；最新净债务 {ct.get('latest_net_debt_yi')} {amt_u}（净债务/OCF = {ct.get('net_debt_to_ocf')}x）；筹资净流入（再融资/发债）年份：{ct.get('net_financing_inflow_years') or '无'}",
            "",
            f"| 资本配置科目（{amt_u} / 亿股） | " + " | ".join(str(y) for y in cap_years) + " |",
            "|---|" + "|".join(["---:"] * len(cap_years)) + "|",
        ])
        for lbl, key in (
            ("自由现金流(FCF)", "fcf_yi"),
            ("非CapEx投资流(并购代理)", "non_capex_cfi_yi"),
            ("商誉", "goodwill_yi"),
            ("现金分红", "dividends_yi"),
            ("股票回购", "buyback_yi"),
            ("期末总股本(亿股)", "shares_yi"),
            ("总有息负债", "total_debt_yi"),
        ):
            vals = [str(cap_py[str(y)].get(key) if cap_py[str(y)].get(key) is not None else "—") for y in cap_years]
            lines.append(f"| {lbl} | " + " | ".join(vals) + " |")

    curated_ev = _select_qualitative_evidence(dossier.get("evidence_registry") or [], budget_chars=6500)
    lines.extend([
        "",
        "## 跨年定性与治理一手原文摘录（正文仅用 `[ref]` 引用，禁裸文件名或 L 行号）",
    ])
    for ev in curated_ev:
        lines.append(f"\n### `[{ev['ref_num']}]` ({ev['level']} · {ev.get('category')}) {ev['summary']}")
        lines.append(f"```text\n{ev['excerpt'][:1100]}\n```")

    gov_notes = [
        ni for ni in (dossier.get("note_index") or [])
        if re.search(r"acquisition|goodwill|divest|debt|equity|compensation|restructur|并购|收购|出售|商誉|负债|股权激励|重组|承诺|Item\s+(?:1A|7|8|11)", ni.get("heading", ""), re.I)
    ][:15]
    if gov_notes:
        lines.append("\n## 可用 1 轮 need_evidence 追查的并购/战略/治理附注地图")
        for ni in gov_notes:
            lines.append(f"- `{ni['file']}` L{ni['line']}: {ni['heading']}")

    if dossier.get("anomaly_triggers"):
        lines.append("\n## 异常触发器")
        for tr in dossier["anomaly_triggers"]:
            lines.append(f"- `{tr['code']}` {tr['title']}：{tr['detail']}")

    lines.extend([
        "",
        "## 输出格式模板（严格保留 `<!-- BLOCK: ... -->` 标签）",
        "```markdown",
        "<!-- BLOCK: meta -->",
        '```json',
        '{"tier_label": "优秀/合格（标准配置）/观察/剔除", "headline": "一句话定级理由", "pricing_grade": "A 级/B 级/C 级/行业豁免"}',
        '```',
        "<!-- BLOCK: valuation_params -->",
        "```json",
        (
            '{"owner_earnings_base": 18.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03, '
            '"risk_tier": "core", "rf": 0.02, "certainty": "normal", "payout": 0.45'
            + (f', "fx": {summary.get("fx_rate") or 0.92}' if ccy != qccy else "")
            + ', "base_reason": "常态化基数依据"}'
        ),
        "```",
        "<!-- BLOCK: summary_table_rows -->",
        "| 1. 存在性（B1） | ... | ✅ | ... | H1（2026–2027 年） |",
        "| 2. 独占与提价（B2/B3） | ... | ✅ | ... | H2（年度监测） |",
        "| 3. 含金量与回报（B4/B5） | ... | ✅ | ... | H3（2027 年） |",
        "| 4. Right People（P1/P2） | ... | ✅ | ... | H4（年度股东会） |",
        "<!-- BLOCK: business -->",
        "- **M0 赚钱机制**：...",
        "- **B1 需求长青与抹掉测试**：...",
        "- **B2 护城河战史与鱼塘份额**：...（须列举具体历史竞争、并购整合或监管战役实证 [1]）",
        "<!-- BLOCK: pricing_power -->",
        "- **B3 提价权（危机压力测试）**：**B 级**。...（含毛利率/毛销差定量数据）",
        "<!-- BLOCK: moat_and_roic -->",
        "- **B4–B5 含金量与复利引擎**：...（含 FCF 转化与 ROIIC 形态/档位）",
        "- **B6 侵蚀因子**：...",
        "<!-- BLOCK: people -->",
        "- **P1 十年资本配置能力（《商界局外人》五方向长周期评价）**：分别逐一评价 ①有机再投资（CapEx/OCF 与 ROIIC 档位）、②并购与剥离（非 CapEx 投资流、商誉峰值/减值与代表性并购得失 [1]）、③现金分红占比、④回购真注销率与按 PE 分位加权择时表现、⑤有息负债/股权融资纪律，并给出留存 1 元创造市值与股东总账 MOIC。",
        "- **P2 诚信、战略漂移与坦诚认错（三红线 + 跨年核销）**：① **3–5 年战略承诺兑现与漂移核销**（列出历史明确带年份的战略目标 → 实际结局[兑现/合理撤回/静默消失] → 理由可信度 → 核心指标是否停披，把「商业判断」与「披露纪律」分开打分并标 🟢/🟡/🔴 [2]）；② **坦诚认错与面对逆风**：核查年报/电话会管理层对失误、重组、减值或增速放缓的直面程度，若仅凭当前本地 10-K/电话会未见更早股东信或完整 CD&A，须显式声明「本地材料窗口边界」而**严禁编造**；③ 小股东保护与股权激励（SBC）考核锚点；④ 收口两问：若私有化全部自营会这样配资吗？能安心持有睡 5 年吗？",
        "<!-- BLOCK: price_narrative -->",
        "理想买入区间 **{{dcf.buy_zone}}**（中性 {{dcf.neutral_ps}}，悲观 {{dcf.pess_ps}}，乐观 {{dcf.opt_ps}}），现价隐含十年增速 **{{dcf.implied_g_10y}}**；红线/逻辑坏/极端高估 **{{dcf.sell_extreme}}**。",
        "<!-- BLOCK: falsify_rows -->",
        "| H1 | 指标 | 阈值（如连续 2 年低于 32%） | FY2026–FY2027 年报 | 动作 |",
        "| H2 | 指标 | 阈值 | FY2027 年报 | 动作 |",
        "| H3 | 指标 | 阈值 | FY2027 年报 | 动作 |",
        "```",
    ])
    return "\n".join(lines) + "\n"


def compile_ring(
    *,
    bundle_path: Path,
    dossier_path: Path,
    out_dir: Path,
    period: Optional[str] = None,
    focus: str = "",
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    precalc_dir = out_dir / "precalc"
    precalc_dir.mkdir(parents=True, exist_ok=True)

    bundle = _common.load_bundle(bundle_path)
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    meta = bundle.get("meta") or {}
    mkt = _common.normalize_market(meta.get("market"))
    spec = _common.get_market_spec(mkt)
    ccy = meta.get("currency") or spec["default_currency"]
    qccy = _common.quote_currency(meta) or ccy
    eff_period = _common.canonical_period(period or meta.get("data_through") or "") or str(meta.get("data_through") or "")

    ok_calc, calc_txt = _run_3r_calculators(bundle_path, precalc_dir)
    pp_res = pricing_power.analyze_bundle(bundle)
    years, ten_year_metrics = _build_ten_year_rows(bundle)

    _, latest_close = _common.latest(bundle, "close")
    if latest_close is None:
        ms_close = _common.market_series(bundle, "close")
        latest_close = ms_close[-1][1] if ms_close else None
    _, latest_shares = _common.latest(bundle, "total_shares")
    if latest_shares is None:
        sh_ser = [v for _, v in _common.series(bundle, "total_shares") if v is not None]
        latest_shares = sh_ser[-1] if sh_ser else None

    latest_fy = str(years[0]) if years else None
    latest_fy_metrics = ten_year_metrics.get(latest_fy, {}) if latest_fy else {}
    fx_raw = meta.get("fx_rate") if meta.get("fx_rate") is not None else meta.get("fx_direct")
    fx_rate: Optional[float] = None
    if isinstance(fx_raw, (int, float)) and float(fx_raw) > 0:
        fx_rate = round(float(fx_raw), 6)

    summary = {
        "ok": ok_calc,
        "company": meta.get("company") or meta.get("code") or "",
        "code": meta.get("code") or "",
        "market": mkt,
        "currency": ccy,
        "quote_currency": qccy,
        "fx_rate": fx_rate,
        "amount_unit": _common.currency_unit_suffix(ccy),
        "period": eff_period,
        "as_of": meta.get("as_of") or "",
        "years": years,
        "ten_year_metrics": ten_year_metrics,
        "latest_fy": latest_fy,
        "latest_fy_metrics": latest_fy_metrics,
        "latest_close": round(float(latest_close), 4) if isinstance(latest_close, (int, float)) else None,
        "shares_yi": round(float(latest_shares) / _common.YI, 4) if isinstance(latest_shares, (int, float)) else None,
        "pricing_power_summary": {k: v for k, v in pp_res.items() if k != "rows"},
        "outsiders_capital_allocation": _build_outsiders_capital_ledger(bundle, dossier),
        "triggered_adapters": _detect_adapters(bundle, pp_res),
        "check_excerpt": calc_txt,
    }
    summary_path = precalc_dir / "3r_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    risk_digest = None
    risk_sum_path = precalc_dir / "risk_summary_for_3r.json"
    if risk_sum_path.is_file():
        try:
            risk_digest = json.loads(risk_sum_path.read_text(encoding="utf-8"))
        except Exception:
            risk_digest = None

    brief_path = out_dir / "brief_3r.md"
    brief_path.write_text(_build_brief_3r(bundle, summary, dossier, risk_digest, focus), encoding="utf-8")

    return {
        "ok": ok_calc,
        "ring": "3r",
        "brief_path": str(brief_path),
        "summary_path": str(summary_path),
        "check_txt_path": str(precalc_dir / "3r_check.txt"),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Compile 3r-framework brief and precalc summary")
    ap.add_argument("--bundle", required=True, help="Path to bundle.json")
    ap.add_argument("--dossier", required=True, help="Path to shared dossier.json")
    ap.add_argument("--out-dir", required=True, help="Compiled output directory")
    ap.add_argument("--period", default=None, help="Target period")
    ap.add_argument("--focus", default="", help="Optional focus topic")
    ap.add_argument("--json", action="store_true", help="Print JSON summary")
    args = ap.parse_args(argv)

    res = compile_ring(
        bundle_path=Path(args.bundle).expanduser().resolve(),
        dossier_path=Path(args.dossier).expanduser().resolve(),
        out_dir=Path(args.out_dir).expanduser().resolve(),
        period=args.period,
        focus=args.focus,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"3r compiled ok={res['ok']} -> {res['brief_path']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
