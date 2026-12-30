#!/usr/bin/env python3
"""反向隐含增长阶梯 — 拆解现价里市场打入的假设（3R Right Price 交叉工具）

用途：财报/事件后重估时回答「现价里市场相信什么」，把多空分歧定位到信念参数。
方法与判读规则：SKILL.md V1（历史推演归档见 references/archive/external-valuation-crosscheck.md）
口径纪律：../invest-shared/attribution-protocol.md（脉冲年 E 禁作分母；FCF≈NI 仅限现金流奶牛）

用法（以泡泡玛特 2026-10-28 为例）：
  python3 scripts/implied_growth_revalue.py \
    --price 131 --shares 13.4 --fx 0.917 \
    --ni-ttm 134.4 --ni-fwd 84.4 --ni-norm 76.8 \
    --ladder "150:段永平成本,131:现价,115:旧区间下沿,88:常态中值,65:中国本,33:线下本"
参数均为主单位：价格/净利为报告币种（与 --fx 对应），股数为亿股。
"""
import argparse


def g_one_stage(target, ni0, r):
    """单阶段永续戈登闭式解：target = ni0*(1+g)/(r-g)"""
    if ni0 <= 0 or target <= 0:
        return None
    return (target * r - ni0) / (target + ni0)


def pv_two_stage(ni0, g, r, gtv, years):
    if r <= gtv:
        raise ValueError(f"折现率 r={r:.4f} 必须大于终值永续增速 gtv={gtv:.4f}")
    s = sum(ni0 * (1 + g) ** t / (1 + r) ** t for t in range(1, years + 1))
    tv = ni0 * (1 + g) ** years * (1 + gtv) / (r - gtv)
    return s + tv / (1 + r) ** years


def g_two_stage(target, ni0, r, gtv, years, lo=-0.5, hi=None):
    if ni0 <= 0 or target <= 0:
        return None
    if hi is None:
        hi = 1.0
        while hi < 16.0 and pv_two_stage(ni0, hi, r, gtv, years) < target:
            hi *= 2.0
    if pv_two_stage(ni0, lo, r, gtv, years) > target or pv_two_stage(ni0, hi, r, gtv, years) < target:
        return None
    for _ in range(80):
        g = (lo + hi) / 2
        if pv_two_stage(ni0, g, r, gtv, years) < target:
            lo = g
        else:
            hi = g
    return (lo + hi) / 2


def main():
    ap = argparse.ArgumentParser(description="反向隐含增长阶梯（3R Right Price 交叉工具）")
    ap.add_argument("--price", type=float, required=True, help="现价（报告币种）")
    ap.add_argument("--shares", type=float, required=True, help="总股数（亿股）")
    ap.add_argument("--fx", type=float, default=1.0, help="股价币种→净利币种汇率（如 HKD→CNY 填 0.917；同币种填 1.0）")
    ap.add_argument("--ni-ttm", type=float, help="TTM 归母净利（亿，净利币种）")
    ap.add_argument("--ni-fwd", type=float, help="当年 E 归母净利（亿）")
    ap.add_argument("--ni-norm", type=float, help="常态化归母净利（亿，剔脉冲年中枢）")
    ap.add_argument("--r", type=float, default=0.10, help="折现率（默认 0.10）")
    ap.add_argument("--gtv", type=float, default=0.03, help="两阶段永续增速（默认 0.03）")
    ap.add_argument("--years", type=int, default=10, help="两阶段高增长年数（默认 10）")
    ap.add_argument("--excess-net-cash", dest="excess_net_cash", type=float, default=0.0,
                    help="保守超额净现金(亿，已乘 85%% 折价后的估值加回值，对应 dcf_scenario.py 输出的保守加回值；默认 0)")
    ap.add_argument("--ladder", default="", help="价格阶梯 形如 150:段永平成本,131:现价（同 --price 币种）")
    a = ap.parse_args()

    if a.excess_net_cash < 0:
        ap.error(f"--excess-net-cash 必须大于等于 0，收到 {a.excess_net_cash}")
    if a.r <= a.gtv:
        ap.error(f"折现率 --r={a.r:.4f} 必须大于永续增速 --gtv={a.gtv:.4f}")

    mkt = a.price * a.shares * a.fx
    ev = max(0.0, mkt - a.excess_net_cash) if a.excess_net_cash > 0 else mkt
    cash_note = (
        f"；扣除保守超额净现金 {a.excess_net_cash:,.2f} 亿 → 经营估值 {ev:,.0f} 亿"
        f"（超额净现金按已乘85%保守口径计）"
        if a.excess_net_cash > 0
        else ""
    )
    print(f"市值 = {a.price} × {a.shares} 亿股 × {a.fx} ≈ {mkt:,.0f} 亿（净利币种{cash_note}）\n")

    print("== 表1：同一市值对不同 E 的 PE ==")
    for tag, ni in [("TTM（注意脉冲余温）", a.ni_ttm), ("当年 E", a.ni_fwd), ("常态化（剔脉冲）", a.ni_norm)]:
        if ni:
            print(f"  {tag:24s} E={ni:8.1f} → 隐含 PE = {mkt/ni:6.1f}x")
    ref_e = a.ni_norm if a.ni_norm else a.ni_fwd
    if a.ni_ttm and ref_e and a.ni_ttm > ref_e * 1.15:
        print(
            f"  ⚠ TTM 远低于常态 PE = E 有毒"
            f"（TTM {a.ni_ttm:.1f} 高出基数 {ref_e:.1f} 达 {(a.ni_ttm / ref_e - 1) * 100:.1f}%，"
            f"分母含一次性/脉冲，帐面便宜可能是幻觉）"
        )

    ni_base = a.ni_fwd
    ni_label = "当年E"
    if not ni_base:
        if a.ni_norm and a.ni_norm > 0:
            ni_base = a.ni_norm
            ni_label = "常态化"
            print(f"\n（未传 --ni-fwd，自动回退使用 --ni-norm = {ni_base:.2f} 亿作为隐含增速起点）")
        elif a.ni_ttm and a.ni_ttm > 0:
            ni_base = a.ni_ttm
            ni_label = "TTM"
            print(f"\n（未传 --ni-fwd，自动回退使用 --ni-ttm = {ni_base:.2f} 亿作为隐含增速起点）")
        else:
            print("\n（未传 --ni-fwd / --ni-norm / --ni-ttm 正值，跳过隐含增长反推）")
            return
    print(f"\n== 表2：DCF 反推隐含增长（NI₀ = {ni_label} {ni_base:.1f} 亿）==")
    r_grid = [round(a.r + dr, 4) for dr in (-0.01, 0.0, 0.01) if a.r + dr > a.gtv]
    for r in r_grid:
        g1 = g_one_stage(ev, ni_base, r)
        g2 = g_two_stage(ev, ni_base, r, a.gtv, a.years)
        g1_s = f"{g1:+.1%}" if g1 is not None else "n/a"
        g2_s = f"{g2:+.1%}" if g2 is not None else "n/a"
        print(f"  r={r:.1%}:  永续戈登 g = {g1_s}   |  {a.years}年阶段 g = {g2_s}（之后永续 {a.gtv:.0%}）")

    if a.ladder:
        print(f"\n== 表3：价格阶梯 → 隐含 {a.years} 年 g（r={a.r:.1%}，永续 {a.gtv:.0%}）==")
        for item in a.ladder.split(","):
            price, _, label = item.partition(":")
            m = float(price) * a.shares * a.fx
            target_ev = max(0.0, m - a.excess_net_cash) if a.excess_net_cash > 0 else m
            g = g_two_stage(target_ev, ni_base, a.r, a.gtv, a.years)
            g_s = f"{g:+.1%}" if g is not None else "n/a"
            print(f"  {label or price:>12s} {float(price):8.1f} → 隐含十年 g = {g_s}")


if __name__ == "__main__":
    main()
