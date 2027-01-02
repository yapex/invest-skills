#!/usr/bin/env python3
"""risk-scan per-ring compiler: executes 8-stage run_bundle.py and emits brief_risk-scan.md + precalc."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = _SCRIPT_DIR.parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))


def _load_market_specs():
    alias = "rs_market_specs"
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, _SCRIPT_DIR / "market_specs.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载同目录 market_specs.py：{_SCRIPT_DIR / 'market_specs.py'}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


_MS = _load_market_specs()
_BIO = _MS.load_shared_module("bundle_io.py", "invest_shared_bundle_io")
_DC = _MS.load_shared_module("dossier_core.py", "invest_shared_dossier_core")
YI = 1e8


def _year_sort_score(period_label: str) -> float:
    s = str(period_label).strip().rstrip("*")
    parts = _BIO.period_parts(s)
    if not parts:
        return 0.0
    yr, suf, _ = parts
    frac = {"": 1.0, "FY": 1.0, "H2": 1.0, "Q4": 1.0, "Q3": 0.75, "H1": 0.5, "Q2": 0.5, "Q1": 0.25}.get(suf, 1.0)
    return yr + frac


def _series_map(bundle: dict[str, Any], field: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for p, v in _BIO.series(bundle, field):
        if isinstance(v, (int, float)):
            out[p] = float(v)
    return out


def _build_overview_rows(bundle: dict[str, Any], spec: dict[str, Any]) -> list[dict[str, Any]]:
    rev_map: dict[str, float] = {}
    for rf in spec["revenue_fields"]:
        rev_map = _series_map(bundle, rf)
        if rev_map:
            break
    np_map = _series_map(bundle, "parent_net_profit")
    ded_map = _series_map(bundle, "deduct_profit")
    gp_map = _series_map(bundle, "gross_profit")
    cost_map = _series_map(bundle, "operating_cost")
    ocf_map = _series_map(bundle, "operating_cash_flow")
    eq_map = _series_map(bundle, "parent_equity") or _series_map(bundle, "total_equity")

    fy_periods = sorted(
        [p for p in rev_map if (_BIO.period_parts(p) or (0, "", ""))[1] == "FY"],
        key=_year_sort_score,
        reverse=True,
    )[:10]

    data_through = _BIO.canonical_period((bundle.get("meta") or {}).get("data_through") or "")
    target_periods = list(fy_periods)
    if (
        data_through
        and data_through in rev_map
        and data_through not in target_periods
        and (not fy_periods or _year_sort_score(data_through) > _year_sort_score(fy_periods[0]))
    ):
        target_periods.insert(0, data_through)

    rows: list[dict[str, Any]] = []
    for p in target_periods:
        parts = _BIO.period_parts(p)
        label = f"{parts[0]}" if (parts and parts[1] == "FY") else f"{p}*"
        rev = rev_map.get(p)
        npv = np_map.get(p)
        ded = ded_map.get(p)
        gp = gp_map.get(p) if p in gp_map else ((rev - cost_map[p]) if (rev is not None and p in cost_map) else None)
        ocf = ocf_map.get(p)
        eq = eq_map.get(p)

        gm = (gp / rev * 100.0) if (gp is not None and rev) else None
        ocf_np = (ocf / npv) if (ocf is not None and npv) else None
        roe = (npv / eq * 100.0) if (npv is not None and eq) else None

        rows.append({
            "period": p,
            "label": label,
            "revenue_yi": round(rev / YI, 2) if rev is not None else None,
            "parent_np_yi": round(npv / YI, 2) if npv is not None else None,
            "deduct_np_yi": round(ded / YI, 2) if ded is not None else None,
            "gross_margin_pct": round(gm, 1) if gm is not None else None,
            "ocf_yi": round(ocf / YI, 2) if ocf is not None else None,
            "ocf_to_np": round(ocf_np, 2) if ocf_np is not None else None,
            "roe_pct": round(roe, 1) if roe is not None else None,
        })
    return rows


def _fmt_cell(val: Any, suffix: str = "") -> str:
    if val is None:
        return "—"
    return f"{val}{suffix}"


def _summarize_run_bundle(calc_txt: str, max_chars: int = 5000) -> str:
    """Keep all 8 run_bundle sections intact, compacting only long [5/8] & [7/8] middle rows if needed."""
    text = calc_txt.strip()
    if not text:
        return "（无计算器输出）"
    if len(text) <= max_chars:
        return text

    blocks = re.split(r"(?m)^(?=\[[1-8]/8\]|异常告警:|按 0 计的字段清单|缺口:)", text)

    def _compact_yearly_block(block: str, is_solvency: bool = False) -> str:
        lines = block.rstrip().splitlines()
        if len(lines) <= 7:
            return block.rstrip()
        head = lines[0]
        body = lines[1:]
        tail_flags = [ln for ln in body if ln.lstrip().startswith("排险红灯:")] if is_solvency else []
        period_lines = [ln for ln in body if ln not in tail_flags]
        if len(period_lines) <= 6:
            return block.rstrip()

        keep_idxs: set[int] = {0}
        n_rows = len(period_lines)
        for idx in range(max(0, n_rows - 5), n_rows):
            keep_idxs.add(idx)
        for idx, ln in enumerate(period_lines):
            if any(tok in ln for tok in ("不合格", "关注", "⚠", "排险红灯", "［缺:")):
                keep_idxs.add(idx)

        out_lines = [head]
        prev_idx = -1
        marker_added = False
        for idx in sorted(keep_idxs):
            if idx - prev_idx > 1 and not marker_added:
                out_lines.append("  ...（中间正常年度略，保留首年、近5期及全部异常/红灯行）")
                marker_added = True
            elif idx - prev_idx > 1:
                out_lines.append("  ...")
            out_lines.append(period_lines[idx])
            prev_idx = idx
        out_lines.extend(tail_flags)
        return "\n".join(out_lines)

    compacted: list[str] = []
    for blk in blocks:
        b = blk.strip()
        if not b:
            continue
        if b.startswith("[5/8]"):
            compacted.append(_compact_yearly_block(b, is_solvency=False))
        elif b.startswith("[7/8]"):
            compacted.append(_compact_yearly_block(b, is_solvency=True))
        else:
            compacted.append(b)
    return "\n".join(compacted)


def _select_risk_evidence(
    evidence_registry: Sequence[dict[str, Any]],
    budget_chars: int = 4200,
) -> list[dict[str, Any]]:
    priority = {
        "audit_governance": 0,
        "governance_proxy": 0,
        "balance_notes": 1,
        "commitments": 2,
        "ma_divestiture": 3,
        "companion_db": 4,
        "companion_disclosure": 5,
        "cashflow_capital": 6,
        "expense_nature": 7,
        "mda_profitability": 7,
        "rpo_backlog": 8,
        "income_opex": 9,
        "strategy_candor": 10,
        "transcript_qa": 11,
        "transcript_remarks": 12,
    }
    raw = _DC.select_evidence_by_priority(
        evidence_registry,
        priority,
        budget_chars=budget_chars,
        excerpt_limit=550,
        default_priority=9,
        include_unlisted=True,
    )
    seen_eids: set[Any] = set()
    out: list[dict[str, Any]] = []
    for ev in raw:
        eid = (ev.get("ref_num"), ev.get("file"), ev.get("line_start"), ev.get("line_end"))
        if eid in seen_eids:
            continue
        seen_eids.add(eid)
        out.append(ev)
    return out


def _latest_bundle_val_yi(bundle: dict[str, Any], field: str, eff_period: str) -> Optional[float]:
    smap = _series_map(bundle, field)
    if eff_period and eff_period in smap:
        return round(float(smap[eff_period]) / YI, 2)
    ordered = sorted(smap.items(), key=lambda kv: _year_sort_score(kv[0]), reverse=True)
    return round(float(ordered[0][1]) / YI, 2) if ordered else None


def _build_l1_supplemental_penetration(
    bundle: dict[str, Any],
    calc_json: dict[str, Any],
    dossier: dict[str, Any],
    ccy: str,
) -> list[str]:
    supp = dossier.get("filing_supplemental") or {}
    if not isinstance(supp, dict) or not supp:
        return []
    has_payload = any(k not in ("sources",) and supp.get(k) is not None for k in supp)
    if not has_payload:
        return []

    eff_period = _BIO.canonical_period(calc_json.get("data_through") or (bundle.get("meta") or {}).get("data_through") or "") or ""
    out = ["", "## L1 财报附注补充穿透（补齐结构化包缺项，防盲目降级）"]

    aud = supp.get("audit_opinion_excerpt")
    if isinstance(aud, dict) and aud.get("text"):
        out.extend([
            f"- **L1 审计报告正文置顶（`{aud.get('file')}` L{aud.get('line_start')}-L{aud.get('line_end')}）**：",
            "```text",
            str(aud["text"])[:1600],
            "```",
        ])

    cash_yi = _latest_bundle_val_yi(bundle, "cash_and_equivalents", eff_period)
    sd_yi = _latest_bundle_val_yi(bundle, "short_term_debt", eff_period)
    tot_debt_yi = _latest_bundle_val_yi(bundle, "interest_bearing_debt", eff_period) or _latest_bundle_val_yi(bundle, "total_debt", eff_period)
    td_cur_yi = supp.get("term_deposits_current_yi")
    td_tot_yi = supp.get("term_deposits_total_yi") or supp.get("term_deposits_and_other_yi") or supp.get("term_deposits_bs_total_yi")
    if td_cur_yi is not None or td_tot_yi is not None:
        liq_bits: list[str] = []
        if td_cur_yi is not None:
            liq_bits.append(f"流动定期存款 {td_cur_yi:.2f} {ccy}")
        if td_tot_yi is not None:
            liq_bits.append(f"广义定期存款及其他 {td_tot_yi:.2f} {ccy}")
        if cash_yi is not None and td_cur_yi is not None and sd_yi and sd_yi > 0:
            broad_curr = round((cash_yi + float(td_cur_yi)) / sd_yi, 2)
            liq_bits.append(f"广义流动现金短债比（({cash_yi:.2f} + {float(td_cur_yi):.2f}) / {sd_yi:.2f}）= **{broad_curr:.2f}x**")
        if cash_yi is not None and td_tot_yi is not None and tot_debt_yi and tot_debt_yi > 0:
            broad_cash = round(cash_yi + float(td_tot_yi), 2)
            broad_cov = round(broad_cash / tot_debt_yi, 2)
            liq_bits.append(f"总广义现金 {broad_cash:.2f} {ccy} / 总有息负债 {tot_debt_yi:.2f} {ccy} = {broad_cov:.2f}x")
        liq_bits.append("说明：`run_bundle.py` 狭义现金短债比未计入定期存款，若广义现金短债比充足严禁对流动性误降级")
        out.append("- **广义流动性与定存复核**：" + "｜".join(liq_bits) + "。")

    bundle_int_map = _series_map(bundle, "interest_expense")
    if not (eff_period and bundle_int_map.get(eff_period) is not None):
        int_yi = supp.get("interest_expense_yi")
        op_map = _series_map(bundle, "operating_profit")
        op_raw = op_map.get(eff_period) if eff_period else None
        op_yi = round(float(op_raw) / YI, 2) if op_raw is not None else None
        if isinstance(int_yi, (int, float)) and int_yi > 0:
            int_p = supp.get("interest_expense_period")
            period_ok = (not int_p) or (not eff_period) or (_BIO.canonical_period(str(int_p)) == eff_period)
            op_cum = ((bundle.get("fields") or {}).get("operating_profit") or {}).get("cumulative")
            int_hor = supp.get("interest_expense_horizon")
            eff_parts = _BIO.period_parts(eff_period) if eff_period else None
            is_eff_fy = bool(eff_parts and eff_parts[1] == "FY")
            horizon_mismatch = (
                (op_cum is False and int_hor in ("ytd", "fy"))
                or (not is_eff_fy and int_hor == "fy")
                or (op_cum is True and not is_eff_fy and int_hor == "sq")
            )
            if op_yi is not None and period_ok and not horizon_mismatch:
                cov = round(op_yi / float(int_yi), 2)
                out.append(
                    f"- **L1 利息保障倍数复核**：结构化包缺 `interest_expense`；L1 附注当期利息支出 {int_yi:.2f} {ccy}，"
                    f"营业利润 {op_yi:.2f} {ccy} ÷ {int_yi:.2f} = **{cov:.2f}x**（结构化包缺该字段非违约信号）。"
                )
            else:
                out.append(
                    f"- **L1 利息支出附注**：当期利息支出 {int_yi:.2f} {ccy}"
                    f"（期次 {int_p or eff_period}，口径未与营业利润直接相除）。"
                )

    gw_yi = supp.get("goodwill_yi")
    gw_p = supp.get("goodwill_period")
    gw_add_yi = supp.get("goodwill_addition_yi")
    prepay_yi = supp.get("prepayments_yi")
    if gw_yi is not None or gw_add_yi is not None or prepay_yi is not None:
        asset_bits: list[str] = []
        if gw_yi is not None:
            asset_bits.append(f"{gw_p}末账面商誉 {gw_yi:.2f} {ccy}" if gw_p else f"账面商誉 {gw_yi:.2f} {ccy}")
        if gw_add_yi is not None:
            asset_bits.append(f"本期新增商誉约 {gw_add_yi:.2f} {ccy}")
        if gw_p and eff_period and _BIO.canonical_period(str(gw_p)) != eff_period and gw_add_yi is not None:
            asset_bits.append(f"口径注意：账面商誉取自 {gw_p} 末，勿与 {eff_period} 本期新增商誉直接混为同一截面")
        if prepay_yi is not None:
            asset_bits.append(f"预付款项及按金 {prepay_yi:.2f} {ccy}")
        asset_bits.append("铁律：若附注已列示商誉余额，严禁因结构化包按 0 计而误写「无商誉」或降级；若含大额算力/采购预付须结合经营现金流波动说明")
        out.append("- **商誉与预付款项附注复核**：" + "｜".join(asset_bits) + "。")

    cf_bits: list[str] = []
    if supp.get("capex_accrual_sq_yi") is not None:
        cf_bits.append(f"权责 CapEx（单季 {supp['capex_accrual_sq_yi']:.2f} / 累计 {supp.get('capex_accrual_ytd_yi', '—')} {ccy}）")
    if supp.get("capex_cash_sq_yi") is not None:
        cf_bits.append(f"现金 CapEx（单季 {supp['capex_cash_sq_yi']:.2f} {ccy}）")
    if supp.get("fcf_sq_yi") is not None:
        cf_bits.append(f"单季自由现金流 {supp['fcf_sq_yi']:.2f} {ccy}")
    if supp.get("fcf_ex_prepay_sq_yi") is not None:
        cf_bits.append(f"剔除算力预付款后 FCF 转正至 {supp['fcf_ex_prepay_sq_yi']:.2f} {ccy}")
    if cf_bits:
        out.append("- **现金流与双口径 CapEx 附注**：" + "｜".join(cf_bits) + "。")

    return out


_ADAPTER_RULE_HINTS = {
    "adapters/industry-red-flags.md": "非传统制造业须裁剪不适用的制造/存货指标（标「➖ 不适用」），改查股权激励、研发资本化、递延收入、加盟压货或资本充足率。",
    "adapters/financial-subsidiary.md": "含财务子公司集团必须先用四科目还原后主业 OCF 判获现率与偿债，严禁直接用表观合并 OCF 下结论。",
    "adapters/strategic-decline.md": "检出营收或核心利润同比下滑，须用六项证据区分主动战略收缩（撤低效线）vs 被动市场恶化。",
}


def _detect_adapters(
    bundle: dict[str, Any],
    calc_json: dict[str, Any],
    overview_rows: Sequence[dict[str, Any]] = (),
    spec: Optional[dict[str, Any]] = None,
) -> list[str]:
    adapters: list[str] = []
    meta = bundle.get("meta") or {}
    ind = str(meta.get("industry") or meta.get("sector") or "")
    if any(k in ind for k in ("互联网", "软件", "平台", "零售", "连锁", "金融", "银行", "交易所")):
        adapters.append("adapters/industry-red-flags.md")
    if calc_json.get("fin_sub_ocf"):
        adapters.append("adapters/financial-subsidiary.md")

    decline_hit = False
    fy_rows = [r for r in overview_rows if not str(r.get("label", "")).endswith("*")]
    if len(fy_rows) >= 2:
        r0, r1 = fy_rows[0].get("revenue_yi"), fy_rows[1].get("revenue_yi")
        if r0 is not None and r1 is not None and r0 < r1:
            decline_hit = True
    if not decline_hit and spec:
        through = _BIO.canonical_period(meta.get("data_through") or "")
        prev_p = _BIO.canonical_period(_BIO.prev_year(through) or "") if through else None
        if through and prev_p:
            for rf in spec["revenue_fields"]:
                rm = _series_map(bundle, rf)
                if through in rm and prev_p in rm:
                    if rm[through] < rm[prev_p]:
                        decline_hit = True
                    break
    if not decline_hit:
        l2_rows = calc_json.get("layer2") or []
        by_p = {
            str(r.get("period")): (r.get("core_profit_cash_ratio") or {}).get("core_profit")
            for r in l2_rows
            if isinstance(r, dict)
        }
        fy_l2 = [p for p in by_p if (_BIO.period_parts(p) or (0, "", ""))[1] == "FY"]
        if len(fy_l2) >= 2:
            c_new, c_old = by_p.get(fy_l2[-1]), by_p.get(fy_l2[-2])
            if isinstance(c_new, (int, float)) and isinstance(c_old, (int, float)) and c_old > 0 and (c_new - c_old) / abs(c_old) < -0.10:
                decline_hit = True
    if decline_hit:
        adapters.append("adapters/strategic-decline.md")
    return adapters


def _build_brief_risk(
    bundle: dict[str, Any],
    calc_json: dict[str, Any],
    calc_txt: str,
    dossier: dict[str, Any],
    overview_rows: list[dict[str, Any]],
    focus: str,
    adapters: Sequence[str] = (),
) -> str:
    meta = bundle.get("meta") or {}
    mkt = _MS.normalize_market(meta.get("market"))
    ccy = calc_json.get("amount_unit") or "亿"
    cagr = (calc_json.get("cagr") or {}).get("value")
    cagr_str = f"{cagr:.1%}" if isinstance(cagr, (int, float)) else "—"

    lines = [
        f"# Risk-Scan 预编译快路径任务书 · {meta.get('company')} ({meta.get('code')}) · {calc_json.get('data_through')}",
        "",
        "## 执行协议（预编译计算底座 + 开放式排雷查证）",
        "- 8 段固化计算器（`run_bundle.py`）与公告/审计/附注一手摘录已内嵌，**严禁重跑已预编译计算器或修改只读文件**。",
        "- **允许并鼓励两项深度查证**：① **按需只读翻查本盒 `materials/` 完整原件**（如年报审计报告、借款/担保/商誉/或有负债附注）；② **使用联网搜索（`google:search` / `google:browse`）**执行 **外部 L0 风险雷达与反证搜索**（最新监管立案/处罚、实控人质押/诉讼、审计师异动、做空质疑与重大舆情争议）。",
        "- **联网信源红线**：所有采信的外部联网事实必须在文末 `<!-- BLOCK: web_evidence -->` 登记 `W1..Wn`、维度、事实与日期、权威出处/URL，正文用 `[W1]` 引用；**严禁用联网数字覆盖本公司预编译 L1/L2 财务真值**。",
        "- **降级前强制补证铁律**：若拟因缺审计意见、缺定期存款、缺利息支出或缺商誉附注而从「🟢 低风险」下调至「🟡 中风险」，且下方附注地图显示材料目录存在对应年报/季报原件，必须先翻查原件或输出 `<!-- BLOCK: need_evidence -->` 请求补抽，**严禁**未查附注直接降级。",
        "- **门禁红线（极重要）**：",
        "  1. 结论置顶，**禁止选股/买卖建议**（禁 BUY/SELL/推荐买入/目标价）；",
        "  2. **每条 `- ✅/❓/❌/➖` 判定 bullet 必须 ≤ 115 字**，且所有 bullet 正文严禁出现内部编号或禁词（`R0xx`/`Layer`/`C1-C7`/`坑点`/`adj`/`【数据计算】`）；",
        "  3. 正文仅用单一报表币种代码（`CNY`/`HKD`/`USD`），禁用 `¥`；",
        "  4. **正文零裸文件名（`.txt`/`.pdf`）与零 `L行号`**，内嵌一手用 `[1]`/`[2]`、联网外部用 `[W1]`/`[W2]`，完整定位写在 `evidence_rows` 与 `web_evidence` 块中；",
        "  5. **移动端呼吸感排版（零删减）**：保留全部数字与依据，`**节首总判**`、`- ✅/❓` 列表与 `**节尾结论**` 之间必须保留空行；非判定说明超 150 字时拆成 2–3 句短段。",
        "",
        f"## 市场口径与预计算摘要（{mkt.upper()}）",
        f"- 营收字段：`{calc_json.get('revenue_field')}`｜单位：`{ccy}`｜十年营收 CAGR：{cagr_str}",
        f"- 缺口数量：{len(calc_json.get('gaps') or [])}｜警告数量：{len(calc_json.get('warnings') or [])}",
    ]
    if focus:
        lines.append(f"- 研究重点：{focus}")
    if mkt == "cn":
        lines.append("- A 股注意：比率分母用 `operating_revenue`；核查母公司其他应收、质押与财务子公司四科目。")
    elif mkt == "hk":
        lines.append("- 港股注意：核查原币 vs 港元汇率；无单独研发列示时不误判。")
    else:
        lines.append("- 美股注意：合并 `sga_expense`，母公司口径标不适用；核查 SBC、表外承诺与 OI&E 扰动。")
    if adapters:
        lines.append("- **触发特例插件提示**：")
        for ad in adapters:
            lines.append(f"  - `{ad}`：{_ADAPTER_RULE_HINTS.get(ad, '按特例规则口径裁剪并补充核验。')}")

    lines.extend([
        "",
        "## 十年财务速览（由近到早）",
        f"| 年度 | 营业收入（{ccy}） | 归母净利（{ccy}） | 扣非净利（{ccy}） | 毛利率 | 经营现金流（{ccy}） | 净现比 | ROE |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for r in overview_rows:
        lines.append(
            f"| {r['label']} | {_fmt_cell(r.get('revenue_yi'))} | {_fmt_cell(r.get('parent_np_yi'))} | "
            f"{_fmt_cell(r.get('deduct_np_yi'))} | {_fmt_cell(r.get('gross_margin_pct'), '%')} | "
            f"{_fmt_cell(r.get('ocf_yi'))} | {_fmt_cell(r.get('ocf_to_np'))} | {_fmt_cell(r.get('roe_pct'), '%')} |"
        )

    lines.extend([
        "",
        "## `run_bundle.py` 8 段输出完整摘要（保留 1–8 全段、红灯、按 0 计与缺口）",
        "```text",
        _summarize_run_bundle(calc_txt),
        "```",
    ])
    lines.extend(_build_l1_supplemental_penetration(bundle, calc_json, dossier, ccy))
    lines.extend([
        "",
        "## 报告期公告标题与 L0 提示",
    ])
    anns = dossier.get("announcements") or []
    l0_anns = [a for a in anns if a.get("l0_flagged")]
    routine_anns = [a for a in anns if not a.get("l0_flagged")]
    if not anns:
        lines.append("- ⚠️ **未提供报告期公告全表（0 条）**：按硬伤防误判铁律，涉及公告核查的高管留置/辞职、独董异议、监管立案等项必须标「❓ 无法判断」，严禁标「✅ 通过」。")
    else:
        lines.append(f"- **公告归集统计**：共归集 **{len(anns)}** 条（命中 L0 风险关键词 **{len(l0_anns)}** 条，常规 **{len(routine_anns)}** 条）。")
        for ann in l0_anns:
            lines.append(f"- [L0风险] {ann.get('date') or ''} {ann['title']}".strip())
        for ann in routine_anns[:15]:
            lines.append(f"- [公告] {ann.get('date') or ''} {ann['title']}".strip())
        if len(routine_anns) > 15:
            lines.append(f"- （其余 {len(routine_anns) - 15} 条较早常规公告均已扫描且未命中 L0 关键词）")

    curated_ev = _select_risk_evidence(dossier.get("evidence_registry") or [], budget_chars=4200)
    lines.extend([
        "",
        "## 审计、治理与重点风险一手原文摘录（正文只引用 `[1]`/`[2]`，完整文件+行号填入 `evidence_rows`）",
    ])
    if curated_ev:
        for ev in curated_ev:
            cat = str(ev.get("category") or "")
            ex_limit = 1400 if cat == "audit_governance" else (900 if cat == "governance_proxy" else 550)
            lines.append(f"\n### `[{ev['ref_num']}]` ({ev['level']} · {cat}) {ev['summary']} — `{ev['file']}` L{ev['line_start']}-L{ev['line_end']}")
            lines.append(f"```text\n{ev['excerpt'][:ex_limit]}\n```")
    else:
        lines.append("- ⚠️ 暂未预抽到财报审计/治理附注原文；若材料目录存在原件，请输出 `need_evidence` 点名补抽，若确实缺件则对应项标「❓ 无法判断」。")

    risk_notes = [
        ni for ni in (dossier.get("note_index") or [])
        if re.search(
            r"audit|independent|commit|contingen|guarant|related|pledge|goodwill|debt|receiv|invent|impair|"
            r"审计|核数|质押|担保|关联|受限|承诺|或有|商誉|应收|存货|借款|重大事项|Item\s+(?:1A|3|7|8|9A)",
            ni.get("heading", ""),
            re.I,
        )
    ][:18]
    if risk_notes:
        lines.append("\n## 可用 1 轮 need_evidence 追查的审计/担保/资产减值附注地图")
        for ni in risk_notes:
            lines.append(f"- `{ni['file']}` L{ni['line']}: {ni['heading']}")

    lines.extend([
        "",
        "## 输出格式模板（严格保留 `<!-- BLOCK: ... -->` 标签）",
        "```markdown",
        "<!-- BLOCK: meta -->",
        '```json',
        '{"risk_tier": "🟢 低风险 / 🟡 中风险 / 🟠 中高风险 / 🔴 高风险 / ⛔ 直接排除", "headline": "含核心定量指标的一句话总判", "enterprise_type": "常规制造业/轻资产平台/金融类等"}',
        '```',
        "<!-- BLOCK: conclusion_bullets -->",
        "- ✅ **硬伤红灯与公告全量扫描**：...（≤115字，含审计意见与公告扫描结果）",
        "- ✅ **核心财务印证**：...（≤115字，含至少 2 个定量指标）",
        "- ❓ **主要关注点 / 排险跟踪**：...（≤115字）",
        "<!-- BLOCK: unexcluded_doubt -->",
        "本期核心科目与公告齐全，...",
        "<!-- BLOCK: l0_section -->",
        "（缺公告全表或审计报告原文时，对应硬伤项必须标「❓ 无法判断」，严禁直接照抄「✅」）",
        "**节首总判**：...",
        "",
        "- ✅ **审计意见为标准无保留。** ...（≤115字）",
        "- ✅ **审计机构连续稳定。** ...（≤115字）",
        "- ✅ **大股东股权质押安全。** ...（≤115字）",
        "- ✅ **独立董事无公开质疑或反对票。** ...（≤115字）",
        "- ✅ **核心财务与董秘岗位稳定（已全量扫描报告期公告标题）。** ...（≤115字）",
        "- ✅ **无监管立案、处罚或市场禁入记录。** ...（≤115字）",
        "",
        "**节尾结论**：...",
        "<!-- BLOCK: signals_lead -->",
        "节首总判...",
        "<!-- BLOCK: signals_bullets -->",
        "- ✅ **利润质量与四分法正常。** ...",
        "- ✅ **货币资金与存贷结构健康。** ...",
        "- ✅ **应收、存货与资产结构无虚胖。** ...",
        "- ✅ **收现回款与分红覆盖扎实。** ...",
        "- ✅ **未触发高危组合预警。** ...",
        "<!-- BLOCK: signals_tail -->",
        "节尾结论...",
        "<!-- BLOCK: penetration_lead -->",
        "节首总判...",
        "<!-- BLOCK: penetration_bullets -->",
        "- ✅ **主业利润变现比达标。** ...",
        "- ✅ **上下游资金占用能力清晰。** ...",
        "- ✅ **现金流肖像稳健。** ...",
        "- ✅ **归属结构匹配，无体外藏亏迹象。** ...",
        "- ✅ **母子公司资金往来清晰。** ...",
        "- ✅ **排险偿债安全垫充裕。** ...",
        "<!-- BLOCK: penetration_tail -->",
        "节尾结论...",
        "<!-- BLOCK: premises_lead -->",
        "节首总判...",
        "<!-- BLOCK: premises_bullets -->",
        "- ✅ **利润为真：符合。** ...",
        "- ✅ **利润可持续：符合。** ...",
        "- ✅ **无需大量再投入：符合。** ...",
        "<!-- BLOCK: falsify_rows -->",
        "| 监控指标 | 作废量化阈值（如连续 2 年低于 0.70） | 观察时点（如 2026–2027 年报） | 去处 |",
        "| 监控指标 | 作废量化阈值 | 观察时点 | 去处 |",
        "<!-- BLOCK: evidence_rows -->",
        "| 审计意见 | ✅ 通过 | 标准无保留意见 | 2025 年报审计报告节 L1 |",
        "| 财务附注 | ✅ 通过 | 核心指标核对 | 2025 年报附注 L2 |",
        "<!-- BLOCK: web_evidence -->",
        "| W1 | 外部L0风险/反证 | 2026 年 XX 月 XX 日核查监管/诉讼/舆情结果 | 官方监管网站/权威媒体与 URL | L3-核 |",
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

    bundle = _BIO.load_bundle(bundle_path)
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    meta = bundle.get("meta") or {}
    mkt = _MS.normalize_market(meta.get("market"))
    spec = _MS.get_market_spec(mkt)

    run_bundle_py = SKILL_DIR / "calculators" / "run_bundle.py"
    no_pyc_env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    txt_out_path = precalc_dir / "risk_bundle.txt"
    p_json = subprocess.run(
        [
            sys.executable, "-B", str(run_bundle_py), str(bundle_path),
            "--skip-validate", "--json", "--text-out", str(txt_out_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=no_pyc_env,
    )
    ok_calc = p_json.returncode == 0
    calc_json = json.loads(p_json.stdout) if (ok_calc and p_json.stdout.strip()) else {}
    calc_txt = txt_out_path.read_text(encoding="utf-8", errors="replace") if txt_out_path.is_file() else ""
    if p_json.stderr:
        calc_txt = (calc_txt + "\n[stderr]\n" + p_json.stderr).strip()

    (precalc_dir / "risk_bundle.json").write_text(json.dumps(calc_json, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_out_path.write_text(calc_txt, encoding="utf-8")

    overview_rows = _build_overview_rows(bundle, spec)
    l1_sig = calc_json.get("layer1_signals") or {}
    solv = calc_json.get("solvency") or {}
    adapters = _detect_adapters(bundle, calc_json, overview_rows, spec)

    rf_list = list(solv.get("red_flags") or [])
    ps_v = (l1_sig.get("profit_structure") or {}).get("verdict")
    cd_v = (l1_sig.get("cash_debt") or {}).get("verdict")
    trap_v = ((l1_sig.get("asset_divergence") or {}).get("inventory_trap") or {}).get("verdict")
    cpd = l1_sig.get("cash_profit_dividend") or {}
    ocf_np_v = cpd.get("ocf_np_verdict")
    div_v = (cpd.get("dividend") or {}).get("verdict")
    verdict_parts = []
    if ps_v:
        verdict_parts.append(f"利润结构:{ps_v}")
    if cd_v:
        verdict_parts.append(f"存贷现金:{cd_v}")
    if trap_v:
        verdict_parts.append(f"存货陷阱:{trap_v}")
    if ocf_np_v:
        verdict_parts.append(f"净现比:{ocf_np_v}")
    if div_v:
        verdict_parts.append(f"分红:{div_v}")
    if rf_list:
        verdict_parts.append(f"排险红灯:{len(rf_list)}条")

    eff_period = _BIO.canonical_period(calc_json.get("data_through") or meta.get("data_through") or "") or ""
    warnings_all = list(calc_json.get("warnings") or [])
    risk_summary_for_3r = {
        "company": calc_json.get("company") or meta.get("company"),
        "code": calc_json.get("code") or meta.get("code"),
        "market": mkt,
        "currency": meta.get("currency") or spec["default_currency"],
        "amount_unit": calc_json.get("amount_unit") or "亿",
        "data_through": calc_json.get("data_through") or meta.get("data_through"),
        "latest_cash_yi": _latest_bundle_val_yi(bundle, "cash_and_equivalents", eff_period),
        "cagr": (calc_json.get("cagr") or {}).get("value"),
        "gaps_count": len(calc_json.get("gaps") or []),
        "gaps": list(calc_json.get("gaps") or [])[:12],
        "zero_defaults": calc_json.get("zero_defaults") or {},
        "warnings": warnings_all[:10],
        "warnings_preview": "; ".join(warnings_all[:6]) or "无",
        "verdict": "；".join(verdict_parts) or "待判断",
        "solvency_red_flags": rf_list,
        "overview_rows": overview_rows,
        "adapters": adapters,
    }
    (precalc_dir / "risk_summary_for_3r.json").write_text(
        json.dumps(risk_summary_for_3r, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    brief_path = out_dir / "brief_risk-scan.md"
    brief_path.write_text(
        _build_brief_risk(bundle, calc_json, calc_txt, dossier, overview_rows, focus, adapters=adapters),
        encoding="utf-8",
    )

    return {
        "ok": ok_calc,
        "ring": "risk-scan",
        "brief_path": str(brief_path),
        "risk_bundle_json": str(precalc_dir / "risk_bundle.json"),
        "risk_summary_for_3r": str(precalc_dir / "risk_summary_for_3r.json"),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Compile risk-scan brief and precalc bundle outputs")
    ap.add_argument("--bundle", required=True, help="Path to bundle.json")
    ap.add_argument("--dossier", required=True, help="Path to dossier.json")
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
        print(f"risk-scan compiled ok={res['ok']} -> {res['brief_path']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
