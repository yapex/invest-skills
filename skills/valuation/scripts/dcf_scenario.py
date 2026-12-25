#!/usr/bin/env python3
"""DCF 两段式三情景估值 — 3R Right Price 内在价值区间计算器（2026-11-30 P1 升级）

用法（路径相对本 skill 目录）:
    python3 scripts/dcf_scenario.py <股东盈余基数:亿元> \
        [--bundle bundle.json] [--shares 亿股] [--mv-base YYYY:亿] [--g1 0.06,0.09,0.12] [--g2 0.03] \
        [--risk-tier utility|core|volatile] [--rf 0.02] [--r 0.085] [--years 5] \
        [--certainty high|normal] [--deep-discount 0.35] [--std-discount 0.30] \
        [--g3 每股值 [--g3-blindspot]] [--price 现价] [--payout 分红率] [--markdown]

    --bundle：传了则 --shares（亿股）与 --price 未显式给定时从包里取（total_shares ÷ 1e8、close @ data_through），
    不让模型手抄数字；基数与参数仍由判卷者按 valuation-params 口径传入。

输出:
  1) 三情景内在价值（亿）与每股值
  2) r ±1pp 敏感性矩阵（每股；未传 --shares 时出总市值）
  3) 解耦买入区间：上沿=中性×(1−标准折扣)，下沿=min(悲观×0.85, 中性×(1−深折扣))
     单列「悲观无折价（失败定价线）」
  4) 可选 G3 双跑裁决（谁低以谁为准 / 轻资产提价盲区只提底座）
  5) 可选 3 年中性预期 IRR + 双轨卖出第三线（IRR 换仓警示线 + 唐朝极端泡沫线）
  6) --markdown：可直接粘贴进报告附录的干净 Markdown 块

口径纪律（SKILL 坑点 20/24 落地）:
- 基数 = 股东盈余（净利+折旧摊销-维持CapEx-额外营运资本），一次性减值年份须先正常化再传入
- 折现因子 (1+r)^t，非 r^t（坑点 24 前半，写死防错）
- 永续 Gordon 只用于显性期后的终值；「增速+股息」等外部模型是 5 年持有期口径，不在此脚本范围

示例（茅台 2026-08-29 实测基数）:
    python3 scripts/dcf_scenario.py 820 --bundle bundle.json --certainty high --payout 0.75 --g3 990 --g3-blindspot
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _val_common import YI, latest, latest_close, load_bundle, quote_currency  # noqa: E402


# 三档利率锚定折现率（R3）：max(rf + 风险溢价, 下限)。锚定十年期国债收益率（CN10Y / US10Y）。
TIER_PREMIUM = {
    "utility":  (0.040, 0.075),   # 水电/电力/水务/燃气/收费公路等管制定价
    "core":     (0.050, 0.085),   # 护城河稳定的常规标的（默认）
    "volatile": (0.060, 0.105),   # 周期/高波动成长
}

STD_DISCOUNT = {"high": 0.20, "normal": 0.30}
DEEP_DISCOUNT = {"high": 0.30, "normal": 0.35}
SELL_FLOOR_MULT = {"high": 1.35, "normal": 1.25}
DEFAULT_CASH_HAIRCUT = 0.85
DEFAULT_CASH_TAX_RATE = 0.25


def compute_excess_net_cash_adjustment(
    excess_net_cash: float,
    rf: float = 0.02,
    *,
    base: float,
    haircut: float = DEFAULT_CASH_HAIRCUT,
    tax_rate: float = DEFAULT_CASH_TAX_RATE,
) -> dict[str, float]:
    """R1: 保守税后超额净现金加回与经营基数利息去重（负值或 0 不扣，返回原基数）。"""
    excess_gross = max(0.0, float(excess_net_cash or 0.0))
    if excess_gross <= 0.0:
        return {
            "excess_gross": 0.0,
            "excess_conserv": 0.0,
            "haircut": float(haircut),
            "cash_yield_pretax": 0.0,
            "interest_deduction": 0.0,
            "op_base": float(base),
        }
    excess_conserv = excess_gross * float(haircut)
    cash_yield_pretax = min(max(float(rf) * 0.80, 0.01), 0.045)
    interest_deduction = excess_gross * cash_yield_pretax * (1.0 - float(tax_rate))
    op_base = max(float(base) * 0.50, float(base) - interest_deduction) if base > 0 else float(base)
    return {
        "excess_gross": excess_gross,
        "excess_conserv": excess_conserv,
        "haircut": float(haircut),
        "cash_yield_pretax": cash_yield_pretax,
        "interest_deduction": interest_deduction,
        "op_base": op_base,
    }


def _cagr(start_val: float, end_val: float, span: int):
    if span <= 0 or start_val <= 0:
        return None
    if end_val <= 0:
        return -1.0
    return (end_val / start_val) ** (1.0 / span) - 1.0


def compute_excess_net_cash_from_balance(
    *,
    cash_and_equivalents: float = 0.0,
    short_term_investments: float = 0.0,
    long_term_marketable_securities: float = 0.0,
    cash_includes_st: bool = False,
    short_term_debt: float = 0.0,
    long_term_debt: float = 0.0,
    total_debt=None,
    current_assets: float = 0.0,
    current_liabilities: float = 0.0,
    revenue: float = 0.0,
    rf_10y: float = 0.02,
    haircut: float = DEFAULT_CASH_HAIRCUT,
    tax_rate: float = DEFAULT_CASH_TAX_RATE,
) -> dict[str, float]:
    """R1 确定性资产负债表算式：计算持续经营税前/保守超额净现金与利息去重扣减（单位同输入）。"""
    cash_eq = float(cash_and_equivalents or 0.0)
    st_inv = float(short_term_investments or 0.0)
    lt_sec = float(long_term_marketable_securities or 0.0)
    current_cash_in_ca = cash_eq + (0.0 if cash_includes_st else st_inv)
    broad_cash = current_cash_in_ca + lt_sec

    s_debt = float(short_term_debt or 0.0)
    l_debt = float(long_term_debt or 0.0)
    t_debt = float(total_debt) if total_debt is not None else (s_debt + l_debt)

    ca = float(current_assets or 0.0)
    cl = float(current_liabilities or 0.0)
    rev = max(float(revenue or 0.0), 0.0)
    non_debt_cl = max(0.0, cl - s_debt)
    non_cash_ca = max(0.0, ca - current_cash_in_ca)
    op_buffer = max(0.02 * rev, max(0.0, non_debt_cl - non_cash_ca))

    excess_gross = max(0.0, broad_cash - t_debt - op_buffer)
    adj = compute_excess_net_cash_adjustment(
        excess_gross, rf=rf_10y, base=0.0, haircut=haircut, tax_rate=tax_rate
    )
    return {
        "broad_cash": broad_cash,
        "total_debt": t_debt,
        "op_buffer": op_buffer,
        "excess_gross": adj["excess_gross"],
        "excess_conserv": adj["excess_conserv"],
        "cash_yield_pretax": adj["cash_yield_pretax"],
        "interest_deduction": adj["interest_deduction"],
    }


def derive_conservative_g1(fy_history: list[dict]) -> list[float]:
    """无后视镜历史 CAGR 保守三档 5Y 显性增速 g1 推导（仅读已披露历史 FY 行）。"""
    rows = sorted(
        [
            r for r in (fy_history or [])
            if isinstance(r, dict)
            and r.get("fy") is not None
            and isinstance(r.get("revenue"), (int, float))
            and isinstance(r.get("net_income"), (int, float))
        ],
        key=lambda x: int(x["fy"]),
    )
    if len(rows) < 2:
        return [0.04, 0.07, 0.10]

    latest = rows[-1]
    short_candidates = [r for r in rows[:-1] if 1 <= int(latest["fy"]) - int(r["fy"]) <= 3]
    short_base = short_candidates[0] if short_candidates else rows[0]
    short_span = int(latest["fy"]) - int(short_base["fy"])
    rev_s = _cagr(float(short_base["revenue"]), float(latest["revenue"]), short_span)
    ni_s = _cagr(float(short_base["net_income"]), float(latest["net_income"]), short_span)
    short_vals = [v for v in (rev_s, ni_s) if v is not None]
    if not short_vals:
        return [0.04, 0.07, 0.10]
    raw = min(short_vals)

    long_candidates = [r for r in rows[:-1] if 4 <= int(latest["fy"]) - int(r["fy"]) <= 6]
    if long_candidates:
        long_base = long_candidates[0]
        long_span = int(latest["fy"]) - int(long_base["fy"])
        rev_l = _cagr(float(long_base["revenue"]), float(latest["revenue"]), long_span)
        ni_l = _cagr(float(long_base["net_income"]), float(latest["net_income"]), long_span)
        long_vals = [v for v in (rev_l, ni_l) if v is not None]
        if long_vals:
            raw = min(raw, min(long_vals))

    clamped_raw = max(0.0, min(0.16, raw))
    g1_mid = max(0.04, min(0.12, round(0.6 * clamped_raw + 0.4 * 0.07, 3)))
    return [
        round(max(0.02, g1_mid - 0.03), 4),
        round(g1_mid, 4),
        round(min(0.15, g1_mid + 0.03), 4),
    ]


def _fmt_pct(v):
    """格式化百分率：整百分比输出 `3%`，一位小数保留 `2.5%`，其余保留两位 `2.75%`。"""
    pct = v * 100.0
    if abs(pct - round(pct)) < 1e-6:
        return f"{v:.0%}"
    if abs(pct * 10.0 - round(pct * 10.0)) < 1e-6:
        return f"{v:.1%}"
    return f"{v:.2%}"


def _currency_labels(ccy):
    """(短金额单位, 表头金额单位, 每股单位)：CNY/RMB 沿用 `亿/亿元/元`，外币输出 `亿 USD / USD` 等。"""
    c = (ccy or "").strip().upper()
    if not c or c in ("CNY", "RMB"):
        return "亿", "亿元", "元"
    return f"亿 {c}", f"亿 {c}", c


def dcf(base, g1, g2, r, years=5):
    """两段式：years 年显性增长 g1 + Gordon 终值（g2, r）。返回现值（与 base 同单位）。"""
    if r <= g2:
        raise ValueError(f"折现率 r={r:.4f} 必须大于永续增长率 g2={g2:.4f}（Gordon 终值要求 r > g2）")
    cf = [base * (1 + g1) ** (i + 1) for i in range(years)]
    tv = cf[-1] * (1 + g2) / (r - g2)
    pv = sum(c / (1 + r) ** (i + 1) for i, c in enumerate(cf)) + tv / (1 + r) ** years
    return pv


def risk_tier_rate(tier, rf):
    """未显式传 --r 时的档位折现率：max(rf + 溢价, 下限)。"""
    premium, floor = TIER_PREMIUM[tier]
    return max(rf + premium, floor)


def _zone(vals, shares, deep, std):
    """解耦买入区间：上沿/下沿/两条下沿候选（均为每股）。"""
    hi = vals[1] * (1 - std) / shares
    lo_pess = vals[0] * 0.85 / shares
    lo_neutral = vals[1] * (1 - deep) / shares
    return min(lo_pess, lo_neutral), hi, lo_pess, lo_neutral


def analyze(base, g1s, g2, r, years, shares, deep, std, g3=None, blindspot=False,
            price=None, payout=0.0, rf=0.02, ps_unit="元",
            excess_net_cash=0.0, cash_haircut=DEFAULT_CASH_HAIRCUT,
            certainty="normal", sell_floor_mult=None):
    """纯计算：返回渲染所需全部数值（不打印）。"""
    nc = compute_excess_net_cash_adjustment(
        excess_net_cash, rf=rf, base=base, haircut=cash_haircut
    )
    op_base = nc["op_base"]
    excess_conserv = nc["excess_conserv"]

    vals = [dcf(op_base, g, g2, r, years) + excess_conserv for g in g1s]
    per = [v / shares for v in vals] if shares else None

    res = {
        "vals": vals,
        "per": per,
        "zone": None,
        "g3_note": None,
        "sens": [],
        "irr": None,
        "net_cash": {**nc, "excess_ps": (excess_conserv / shares if shares else None)},
    }

    # r ±1pp 敏感性（仅展示满足 r + dr > g2 的合法档位）
    for dr in (-0.01, 0.0, 0.01):
        rr = r + dr
        if rr <= g2:
            continue
        rv = [dcf(op_base, g, g2, rr, years) + excess_conserv for g in g1s]
        res["sens"].append((rr, [v / shares for v in rv] if shares else rv))

    if not shares:
        if g3 is not None:
            res["g3_note"] = f"G3 主档每股 {g3:,.0f} {ps_unit}（未传 --shares，不做区间裁决）"
        return res

    lo, hi, lo_pess, lo_neutral = _zone(vals, shares, deep, std)
    neutral_ps = per[1]
    g3_note = None
    if g3 is not None:
        if blindspot and g3 < neutral_ps * 0.80:
            g3_note = (f"G3 极端防守底座 = {g3:,.0f} {ps_unit}"
                       f"（轻资产提价盲区，仅作参考；DCF 区间维持不变）")
        elif g3 < neutral_ps:
            if g3 < hi:
                hi, lo = min(hi, g3), min(lo, g3)
                g3_note = (f"G3 主档每股 {g3:,.0f} < 中性每股 {neutral_ps:,.0f} → "
                           f"谁低以谁为准，区间上沿压至 {g3:,.0f} {ps_unit}（G3 约束）")
            else:
                g3_note = (f"G3 主档每股 {g3:,.0f} < 中性每股 {neutral_ps:,.0f}，"
                           f"但高于 DCF 上沿 {hi:,.0f} → 谁低以谁为准：维持 DCF 区间")
        else:
            g3_note = (f"G3 主档每股 {g3:,.0f} ≥ 中性每股 {neutral_ps:,.0f} → "
                       f"谁低以谁为准：DCF 更保守，维持 DCF 区间")
    res.update(
        zone={
            "lo": lo,
            "hi": hi,
            "lo_pess": lo_pess,
            "lo_neutral": lo_neutral,
            "heavy_buy_line": lo,
            "starter_buy_line": hi,
        },
        g3_note=g3_note,
    )

    # 3 年中性预期 IRR + 双轨卖点（R4：总股东回报 + 持有保护下限防倒挂）
    if price is not None:
        g1_mid = g1s[1]
        v3 = dcf(op_base * (1 + g1_mid) ** 3, g1_mid, g2, r, years) + excess_conserv
        div3 = sum(op_base * (1 + g1_mid) ** t * payout for t in (1, 2, 3))
        invested = price * shares
        if invested > 0 and (v3 + div3) > 0:
            irr = ((v3 + div3) / invested) ** (1 / 3) - 1
            threshold = max(rf + 0.02, 0.04)
            raw_critical = (v3 + div3) / ((1 + threshold) ** 3 * shares)
            floor_mult = (
                float(sell_floor_mult)
                if sell_floor_mult is not None
                else SELL_FLOOR_MULT.get(certainty, SELL_FLOOR_MULT["normal"])
            )
            floor_price = neutral_ps * floor_mult if floor_mult > 0 else 0.0
            critical = max(raw_critical, floor_price)
            bubble = min(v3 * 1.5, op_base * 50 + excess_conserv) / shares
            triggered = (price >= critical) if floor_mult > 0 else (irr < threshold)
            res["irr"] = {
                "irr": irr, "v3": v3, "div3": div3, "price": price,
                "payout": payout, "threshold": threshold,
                "raw_critical": raw_critical, "floor_mult": floor_mult,
                "floor_price": floor_price, "critical": critical,
                "bubble": bubble, "sell_line": min(critical, bubble),
                "triggered": triggered, "dist": (bubble - price) / price,
            }
    return res


def _render_text(a, base, g1s, g2, r, shares, deep, std, res, ccy=""):
    amt_unit, _amt_col_unit, ps_unit = _currency_labels(ccy)
    per = res["per"]
    mode = (f"{a.risk_tier} 档，rf={a.rf:.1%}" if a.r is None else "显式 --r 覆盖档位")
    print(f"基数={base:.0f}{amt_unit} · 显性 {a.years}年 g1={'/'.join(_fmt_pct(g) for g in g1s)} · "
          f"永续 g={_fmt_pct(g2)} · r={r:.1%}（{mode}；折现因子 (1+r)^t）")
    nc = res.get("net_cash") or {}
    if nc.get("excess_gross", 0.0) > 0:
        ps_txt = f"（每股 {nc['excess_ps']:,.2f} {ps_unit}）" if nc.get("excess_ps") is not None else ""
        print(f"  [R1] 超额净现金独立加回：税前 {nc['excess_gross']:,.2f}{amt_unit} × {_fmt_pct(nc['haircut'])} = "
              f"{nc['excess_conserv']:,.2f}{amt_unit}{ps_txt}；"
              f"利息去重扣减 {nc['interest_deduction']:,.2f}{amt_unit} → 经营基数 {nc['op_base']:,.2f}{amt_unit}")
    for name, g, v, ps in zip(["悲观", "中性", "乐观"], g1s, res["vals"],
                              per or [None] * 3):
        suffix = f" | 每股 {ps:,.0f}{ps_unit}" if shares else ""
        print(f"  {name} g1={_fmt_pct(g)}: 内在价值 {v:,.0f}{amt_unit}{suffix}")

    # r ±1pp 敏感性
    unit = f"每股，{ps_unit}" if shares else f"总市值，{amt_unit}"
    print(f"\nr ±1pp 敏感性（{unit}）：")
    print("  r       | 悲观   | 中性   | 乐观")
    for rr, row in res["sens"]:
        print(f"  {rr:.1%}   | " + " | ".join(f"{x:,.0f}" for x in row))

    if not shares:
        print("\n(未传 --shares，跳过每股区间与 IRR/卖点)")
        if res["g3_note"]:
            print(res["g3_note"])
        return

    z = res["zone"]
    print(f"\n锚点派买入区间（双档）: [{z['lo']:,.0f}, {z['hi']:,.0f}] {ps_unit}")
    print(f"  ① 合理建仓线（底仓上沿）= 中性每股 {res['per'][1]:,.0f} × (1 − 标准折扣 {_fmt_pct(std)}) = {z['hi']:,.0f}")
    print(f"  ② 重仓击球线（加仓下沿）= min(悲观每股 {res['per'][0]:,.0f} × 0.85, "
          f"中性每股 {res['per'][1]:,.0f} × (1 − 深折扣 {_fmt_pct(deep)})) = "
          f"min({z['lo_pess']:,.0f}, {z['lo_neutral']:,.0f}) = {z['lo']:,.0f}")
    print(f"悲观无折价（失败定价线）= {res['per'][0]:,.0f} {ps_unit}")

    if res["g3_note"]:
        print(res["g3_note"])

    if res["irr"]:
        x = res["irr"]
        print(f"\n3 年中性预期 IRR = {x['irr']:+.1%}（现价 {x['price']:,.0f} {ps_unit}，"
              f"总股东回报率（分红+回购） {_fmt_pct(x['payout'])}）")
        print(f"  第 3 年末中性内在价值 V3 = {x['v3']:,.0f}{amt_unit}"
              f"（每股 {x['v3'] / shares:,.0f} {ps_unit}）· 3 年累计股东回报 = {x['div3']:,.0f}{amt_unit}")
        print("卖出第三线（双轨）：")
        hit = "⚠️ 已触发，建议换仓" if x.get("triggered", x["irr"] < x["threshold"]) else "未触发"
        floor_note = (
            f"（持有保护下限 {x['floor_mult']:.2f}×中性生效，原 IRR 线 {x['raw_critical']:,.0f} {ps_unit}）"
            if x.get("floor_mult", 0) > 0 and x["critical"] > x["raw_critical"] + 1e-6
            else ""
        )
        print(f"  ① 换仓警示线（IRR 线）: 阈值 {x['threshold']:.1%}｜"
              f"当前 IRR {x['irr']:.1%} vs 阈值 {hit}｜"
              f"换仓临界股价 {x['critical']:,.0f} {ps_unit}{floor_note}")
        print(f"  ② 极端泡沫硬卖线（唐朝口径）: min(V3×150%, 基数×50) = "
              f"{x['bubble']:,.0f} {ps_unit}（距现价 {x['dist']:+.1%}）")

    if a.mv_base:
        yr, mv0 = a.mv_base.split(":")
        mv0 = float(mv0)
        print(f"[参考] 期初({yr})市值 {mv0:,.0f}{amt_unit} → 乐观情景价值/期初市值 = "
              f"{res['vals'][2] / mv0:.2f}x")


def _render_markdown(a, base, g1s, g2, r, shares, deep, std, res, ccy=""):
    amt_unit, amt_col_unit, ps_unit = _currency_labels(ccy)
    per = res["per"]
    mode = (f"{a.risk_tier} 档，rf {a.rf:.2%}" if a.r is None else "显式 --r 覆盖")
    print("### 附录：估值计算与复核留痕（`dcf_scenario.py`）\n")
    print(f"**参数**：基数 {base:,.0f} {amt_unit} · 显性 {a.years} 年 g₁ = "
          f"{' / '.join(_fmt_pct(g) for g in g1s)} · 永续 {_fmt_pct(g2)} · "
          f"r {r:.2%}（{mode}）\n")
    nc = res.get("net_cash") or {}
    if nc.get("excess_gross", 0.0) > 0:
        ps_txt = f"（每股 {nc['excess_ps']:,.2f} {ps_unit}）" if nc.get("excess_ps") is not None else ""
        print(f"> **超额净现金独立加回（R1）**：税前 {nc['excess_gross']:,.2f} {amt_unit} × {_fmt_pct(nc['haircut'])} = "
              f"{nc['excess_conserv']:,.2f} {amt_unit}{ps_txt}；"
              f"利息去重扣减 {nc['interest_deduction']:,.2f} {amt_unit} → 经营基数 {nc['op_base']:,.2f} {amt_unit}。\n")
    head = f"| 情景 | 内在价值（{amt_col_unit}） | 每股（{ps_unit}） |" if shares else f"| 情景 | 内在价值（{amt_col_unit}） |"
    sep = "|---|---:|---:|" if shares else "|---|---:|"
    print(head)
    print(sep)
    for name, v, ps in zip(["悲观", "中性", "乐观"], res["vals"], per or [None] * 3):
        cell = f" {ps:,.0f} |" if shares else ""
        print(f"| {name} | {v:,.0f} |{cell}")
    print()
    unit = f"每股，{ps_unit}" if shares else f"总市值，{amt_col_unit}"
    print(f"**r ±1pp 敏感性**（{unit}）\n")
    print("| r | 悲观 | 中性 | 乐观 |")
    print("|---|---:|---:|---:|")
    for rr, row in res["sens"]:
        print(f"| {rr:.1%} | " + " | ".join(f"{x:,.0f}" for x in row) + " |")
    if not shares:
        print("\n> 未传 `--shares`，跳过每股区间与 IRR/卖点。")
        return
    z = res["zone"]
    print(f"\n**买入区间（双档）**：[{z['lo']:,.0f}, {z['hi']:,.0f}] {ps_unit}  ")
    print(f"① 合理建仓线（底仓上沿）= 中性 × (1 − {_fmt_pct(std)}) = {z['hi']:,.0f} {ps_unit}；"
          f"② 重仓击球线（加仓下沿）= min(悲观 × 0.85, 中性 × (1 − 深折扣 {_fmt_pct(deep)})) = {z['lo']:,.0f} {ps_unit}；"
          f"悲观无折价（失败定价线）= {res['per'][0]:,.0f} {ps_unit}。")
    if res["g3_note"]:
        print(f"\n**G3 裁决**：{res['g3_note']}。")
    if res["irr"]:
        x = res["irr"]
        print(f"\n**3 年中性预期 IRR** = {x['irr']:+.2%}（现价 {x['price']:,.0f} {ps_unit}，"
              f"总股东回报率（分红+回购） {_fmt_pct(x['payout'])}；V3 = {x['v3']:,.0f} {amt_unit}，3 年累计股东回报 = {x['div3']:,.0f} {amt_unit}）。")
        hit = "⚠️ 已触发" if x.get("triggered", x["irr"] < x["threshold"]) else "未触发"
        floor_note = (
            f"（持有保护下限 {x['floor_mult']:.2f}×中性生效，原 IRR 线 {x['raw_critical']:,.0f} {ps_unit}）"
            if x.get("floor_mult", 0) > 0 and x["critical"] > x["raw_critical"] + 1e-6
            else ""
        )
        print("\n**卖出第三线（双轨）**\n")
        print(f"- ① 换仓警示线（IRR 线）：阈值 {x['threshold']:.2%}，当前 {x['irr']:.2%}（{hit}）；"
              f"临界股价 {x['critical']:,.0f} {ps_unit}{floor_note}。")
        print(f"- ② 极端泡沫硬卖线（唐朝口径）：min(V3×150%, 基数×50) = "
              f"{x['bubble']:,.0f} {ps_unit}（距现价 {x['dist']:+.2%}）。")


def main():
    ap = argparse.ArgumentParser(description="DCF 两段式三情景（3R Right Price 固化计算器）")
    ap.add_argument("base", type=float, help="股东盈余基数（亿元，一次性项须先正常化）")
    ap.add_argument("--bundle", default=None, help="数据包 bundle.json：补齐未显式传入的 --shares / --price")
    ap.add_argument("--shares", type=float, default=None, help="总股本（亿股），传了才输出每股价；不传取包内 total_shares")
    ap.add_argument("--mv-base", dest="mv_base", default=None, help="YYYY:亿元 期初市值，传了才输出市值增量比参考")
    ap.add_argument("--g1", default="0.06,0.09,0.12", help="显性期增速三档，逗号分隔（默认悲观/中性/乐观）")
    ap.add_argument("--g2", type=float, default=0.03, help="永续增长率（默认 3%%）")
    ap.add_argument("--risk-tier", dest="risk_tier", choices=list(TIER_PREMIUM), default="core",
                    help="风险档位：utility/core/volatile（未显式传 --r 时生效，默认 core）")
    ap.add_argument("--rf", type=float, default=0.02,
                    help="无风险利率（默认 2%%，可取十年期国债收益率当日值）")
    ap.add_argument("--r", type=float, default=None,
                    help="折现率（显式传入覆盖档位默认；不传按 --risk-tier 自动设定）")
    ap.add_argument("--years", type=int, default=5, help="显性期年数（默认 5）")
    ap.add_argument("--certainty", choices=list(STD_DISCOUNT), default="normal",
                    help="确定性：high（优秀，双档折扣 20%%/30%%）/ normal（合格，30%%/35%%）；显式折扣参数优先")
    ap.add_argument("--deep-discount", dest="deep_discount", type=float, default=None,
                    help="深折扣（重仓击球线）；不传按 --certainty 取 30%%/35%%")
    ap.add_argument("--std-discount", dest="std_discount", type=float, default=None,
                    help="标准折扣（合理建仓线）；不传按 --certainty 取 20%%/30%%")
    ap.add_argument("--g3", type=float, default=None, help="G3 主档每股值（元），传入即做双跑裁决")
    ap.add_argument("--g3-blindspot", dest="g3_blindspot", action="store_true",
                    help="标记轻资产提价/缩表返还盲区：G3 明显偏低时只提示底座、不压 DCF 区间")
    ap.add_argument("--price", type=float, default=None, help="现价（元/股），传入才算 3 年 IRR 与卖点；不传取包内 close")
    ap.add_argument("--fx", type=float, default=None,
                    help="现价币种→基数币种汇率（如港股 HKD 现价转 CNY 基数传 0.917；同币种可省略）")
    ap.add_argument("--payout", type=float, default=0.0,
                    help="总股东回报率（分红+回购 / 净利，上限 0.95，默认 0）")
    ap.add_argument("--excess-net-cash", dest="excess_net_cash", type=float, default=0.0,
                    help="持续经营税前超额净现金（同基数单位；>0 启用 R1 利息去重+保守加回，默认 0）")
    ap.add_argument("--cash-haircut", dest="cash_haircut", type=float, default=DEFAULT_CASH_HAIRCUT,
                    help="超额净现金税负/摩擦折扣系数（默认 0.85）")
    ap.add_argument("--currency", default=None, help="展示币种（CNY/USD/HKD；不传取包内 meta.currency，缺省 CNY）")
    ap.add_argument("--markdown", action="store_true", help="输出可粘贴进报告附录的 Markdown 块")
    a = ap.parse_args()

    if a.fx is not None and a.fx <= 0:
        ap.error(f"--fx 必须大于 0，收到 {a.fx}")
    if not (0.0 < a.cash_haircut <= 1.0):
        ap.error(f"--cash-haircut 必须在 (0, 1] 内，收到 {a.cash_haircut}")
    if not (0.0 <= a.payout <= 0.95):
        ap.error(f"--payout 必须在 [0, 0.95] 内，收到 {a.payout}")
    if a.std_discount is not None and not (0.0 <= a.std_discount < 1.0):
        ap.error(f"--std-discount 必须在 [0, 1) 内，收到 {a.std_discount}")
    if a.deep_discount is not None and not (0.0 <= a.deep_discount < 1.0):
        ap.error(f"--deep-discount 必须在 [0, 1) 内，收到 {a.deep_discount}")

    report_ccy = ""
    quote_ccy = ""
    if a.bundle:  # 包里能取的不手抄：股本（亿股）与现价（兼容双币种港股包）
        b = load_bundle(a.bundle)
        meta = b.get("meta") or {}
        report_ccy = str(meta.get("currency") or "").upper()
        quote_ccy = str(quote_currency(meta) or report_ccy).upper()
        if a.shares is None:
            _, sh = latest(b, "total_shares")
            a.shares = sh / YI if sh is not None else None
        if a.price is None:
            px, _, px_ccy = latest_close(b)
            a.price = px
            if px_ccy:
                quote_ccy = str(px_ccy).upper()

    if a.shares is not None and a.shares <= 0:
        ap.error(f"--shares 必须大于 0，收到 {a.shares}")

    if a.fx is not None and a.price is not None:
        a.price = a.price * a.fx
    elif a.bundle and a.price is not None and report_ccy and quote_ccy and report_ccy != quote_ccy:
        ap.error(
            f"现价币种 {quote_ccy} 与报表基数币种 {report_ccy} 不同，"
            f"请显式传入 --fx（1 {quote_ccy} = ? {report_ccy}）对齐，禁止跨币种混算 IRR/卖点"
        )

    g1s = [float(x) for x in a.g1.split(",")]
    if len(g1s) != 3:
        ap.error(f"--g1 需要恰好 3 档（悲观/中性/乐观），收到 {len(g1s)}")

    r = a.r if a.r is not None else risk_tier_rate(a.risk_tier, a.rf)
    if r <= a.g2:
        ap.error(f"折现率 r={r:.4f} 必须大于永续增长率 --g2={a.g2:.4f}（Gordon 终值要求 r > g2）")
    std = a.std_discount if a.std_discount is not None else STD_DISCOUNT[a.certainty]
    deep = a.deep_discount if a.deep_discount is not None else DEEP_DISCOUNT[a.certainty]
    display_ccy = (a.currency or report_ccy or "").upper()
    _, _, ps_unit = _currency_labels(display_ccy)

    res = analyze(a.base, g1s, a.g2, r, a.years, a.shares, deep, std,
                  g3=a.g3, blindspot=a.g3_blindspot, price=a.price, payout=a.payout,
                  rf=a.rf, ps_unit=ps_unit, excess_net_cash=a.excess_net_cash,
                  cash_haircut=a.cash_haircut, certainty=a.certainty)
    if a.markdown:
        _render_markdown(a, a.base, g1s, a.g2, r, a.shares, deep, std, res, ccy=display_ccy)
    else:
        _render_text(a, a.base, g1s, a.g2, r, a.shares, deep, std, res, ccy=display_ccy)


if __name__ == "__main__":
    main()
