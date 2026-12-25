#!/usr/bin/env python3
"""G3 三分式估值（Greenwald three-part valuation）— 参数化正规版 CLI。

    V = MAX(AV, EPV) + NFA + GV
    AV  = 归母权益 − 商誉 − NFA                   （清算/重置口径）
    EPV = E₀ / WACC                               （零增长永续年金）
    NFA = 净现金 + 上市投资公允×d1 + 非上市投资账面×d2
    GV  = EPV × ((ROC−g)/(ROC×(1−g/WACC)) − 1)     （ROC≤WACC 时 GV≤0，照实输出）
    ROC = ΔEBIT / Δ全资本（全资本 = 归母权益 + 有息负债），10 年窗与 5 年窗各算

方法论真源：adapters/heavy-asset-g3.md §②（口径以其公式为准；作者本机概念页见 references/local-orchestration.md）
数据：只读数据包 bundle.json（../invest-shared/data-bundle.md 契约；十年 FY 序列由 data-requirements.md 声明），
      ROC 与 E₀ 自动序列取 operating_profit / parent_equity|total_equity / interest_bearing_debt|long_term_debt 的 FY 读数。

币种铁律（两次实战教训，坑位 #29）：
  - 数据包全包一个币种（meta.currency），自动序列只用于 ROC 比率与 A 股 E₀；基本单位 ÷1e8 转亿。
  - 港股（market=hk）：报表本位币与行情币种常不同（RMB 报表 / HKD 股价），绝对值参数（归母权益/净现金/投资/E₀）
    一律由 CLI 人工传 RMB 亿（缺 --e0-pre 直接 exit 2），现价为 HKD 时须传 --fx-to-cny；代码内有 assert 守这条线。
"""
import argparse
import os
import statistics
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from _val_common import (  # noqa: E402
    MARKET_SPECS,
    SUPPORTED_MARKETS,
    YI,
    by_annual,
    currency_unit_suffix,
    fy,
    get_market_spec,
    infer_market_from_code,
    latest,
    latest_close,
    load_bundle,
)

# 主档 WACC / 网格 / 全资本权益与债务键统一由 market_specs.py 声明（含 cn / hk / us）
MAIN_WACC = {m: s["g3_main_wacc"] for m, s in MARKET_SPECS.items()}
DEFAULT_GRID = {m: s["g3_default_grid"] for m, s in MARKET_SPECS.items()}
DEFAULT_G = 0.03
EBIT_KEYS = ("operating_profit",)
EQ_KEYS = {m: s["g3_eq_keys"] for m, s in MARKET_SPECS.items()}
DEBT_KEYS = {m: s["g3_debt_keys"] for m, s in MARKET_SPECS.items()}
MANUAL_HINTS = [
    ("equity_parent", "归母权益（RMB 亿）：年报「归属于母公司股东的权益」/ 港股「本公司權益持有人應佔權益」"),
    ("goodwill", "商誉（RMB 亿，无则传 0）：合并资产负债表「商誉」/ Goodwill"),
    ("cash_net", "净现金（RMB 亿，持续经营口径，见 ../invest-shared/valuation-params.md §五）："
                 "泛现金 − 有息负债 − max(0, 流动负债 − 短期借款)；结果为负按 0 处理"),
    ("inv_listed_fv", "上市投资公允价值（RMB 亿，无则 0）：年报投资组合段「公允價值」合计"),
    ("inv_unlisted_bv", "非上市投资账面价值（RMB 亿，无则 0）：同上「賬面價值」合计"),
    ("tax_rate", "实际所得税率（0–1）：所得税费用 ÷ 税前利润（近一年年报）"),
]
EXTRA_HINTS = [
    ("bundle", "数据包 bundle.json（validate_bundle.py --requirements data-requirements.md 过检的十年序列）"),
    ("shares", "总股本（亿股）：包内 total_shares 自动取；无则按股本表 / 最新中报传"),
    ("e0_pre", "归一化税前盈利 EBIT（RMB 亿）：港股必传（报表本位币 RMB，禁用行情币种序列的绝对值）"),
    ("fx_to_cny", "HKD→CNY 汇率（1 港元 = x 元人民币，约 0.85）：港股必传"),
]


# ─────────────────────────── 取数（数据包） ───────────────────────────
def fetch_quote(bundle):
    """收盘价（优先包内 fields.close @ data_through，兼容港股双币种 quote_currency，缺则回落 market_series.close 末点）；返回 (price, as_of)。测试 monkeypatch 本函数。"""
    price, qdate, _ = latest_close(bundle)
    if price is None:
        through = (bundle.get("meta") or {}).get("data_through")
        raise RuntimeError("数据包 close 无 %s 值" % through)
    return float(price), str(qdate)


def _tiers(bundle):
    """自动序列用到的字段来源层级汇总（如 'L1+L2'），替代旧信封 provider 标注。"""
    tiers = set()
    for name in ("operating_profit", "parent_equity", "total_equity", "interest_bearing_debt", "long_term_debt"):
        for v in (bundle.get("fields") or {}).get(name, {}).get("values", {}).values():
            src = v.get("source") or {}
            if v.get("value") is not None and src.get("tier"):
                tiers.add(src["tier"])
    return "+".join(sorted(tiers)) or "?"


# ─────────────────────────── 序列解析 ───────────────────────────
def _num(row, keys):
    for k in keys:
        v = row.get(k)
        if v in (None, "", "-"):
            continue
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def annual_rows(rows):
    """{year: row}，只取年报行（委托 _common.by_annual 识别期末 MM-DD 并兼容非自然年）。"""
    return {int(y): r for y, r in by_annual(rows).items()}


def _capital(row, market):
    """全资本 = 权益 + 有息负债（CN: parent_equity+interest_bearing_debt；HK: total_equity+long_term_debt；各自互换兜底）。"""
    eq = _num(row, EQ_KEYS[market])
    debt = _num(row, DEBT_KEYS[market])
    if eq is None or debt is None:
        return None
    return eq + debt


def build_series(bundle, market):
    """{year: {ebit, capital}}（meta.currency 基本单位，未换算）。港股只用于 ROC 比率。"""
    by_field = {k: fy(bundle, k) for k in EBIT_KEYS + EQ_KEYS[market] + DEBT_KEYS[market]}
    series = {}
    for y in sorted(set().union(*[set(v) for v in by_field.values()])):
        row = {k: by_field[k].get(y) for k in by_field}
        ebit = _num(row, EBIT_KEYS)
        cap = _capital(row, market)
        if ebit is None or cap is None:
            continue
        series[y] = {"ebit": ebit, "capital": cap}
    return series


def roc_window(series, span):
    """ΔEBIT/Δ全资本（span 年窗）；端点缺失回退最早可得年，Δ资本≤0 或样本不足 → None。"""
    ys = sorted(series)
    if len(ys) < 2:
        return None
    y1 = ys[-1]
    y0 = y1 - span if (y1 - span) in series else ys[0]
    if y0 == y1:
        return None
    a, b = series[y0], series[y1]
    dcap = b["capital"] - a["capital"]
    if dcap <= 0:
        return None
    return {"roc": (b["ebit"] - a["ebit"]) / dcap, "y0": y0, "y1": y1,
            "ebit0": a["ebit"], "ebit1": b["ebit"],
            "cap0": a["capital"], "cap1": b["capital"], "span": span}


def e0_stats(series, market):
    """近 5 年年报 EBIT（亿）序列 + 中位/最近年口径（基本单位→亿；港股仅展示）。"""
    pts = [(y, series[y]["ebit"] / YI) for y in sorted(series)][-5:]
    vals = [v for _, v in pts]
    return {"years": [y for y, _ in pts], "vals": vals,
            "recent": vals[-1], "median": statistics.median(vals),
            "declining": len(vals) > 1 and vals[-1] < vals[-2]}


# ─────────────────────────── 估值核心 ───────────────────────────
def gv_ratio(roc, g, wacc):
    """成长闸门乘数 ratio；ROC≤0 或不可算 → None；下限 0（成长最多扣掉整个 EPV）。"""
    if roc is None or roc <= 0 or wacc == g:
        return None
    return max((roc - g) / (roc * (1.0 - g / wacc)), 0.0)


def g3(av, epv, nfa, ratio):
    gv = 0.0 if ratio is None else epv * (ratio - 1.0)
    return {"av": av, "epv": epv, "nfa": nfa, "gv": gv, "ratio": ratio,
            "v": max(av, epv) + nfa + gv}


def implied_g(av, epv, nfa, roc, wacc, mcap):
    """二分反解现价隐含永续 g（V(g)=市值）。上界=WACC−ε，下界 −10%（负=市场按低于 EPV+NFA 定价）。

    ratio 对 g 的单调性依赖 ROC>WACC（递增）；ROC≤WACC 时递减 —— 统一用符号变号判根，不假设方向。
    """
    def f(g):
        return g3(av, epv, nfa, gv_ratio(roc, g, wacc))["v"] - mcap

    lo, hi = -0.10, wacc - 1e-6
    flo, fhi = f(lo), f(hi)
    if (flo > 0) == (fhi > 0):
        return None
    for _ in range(80):
        mid = (lo + hi) / 2.0
        fm = f(mid)
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return (lo + hi) / 2.0


# ─────────────────────────── CLI ───────────────────────────
def parse_args(argv=None):
    ap = argparse.ArgumentParser(
        prog="g3_valuation.py",
        description="G3 三分式估值 V=MAX(AV,EPV)+NFA+GV（方法论真源 adapters/heavy-asset-g3.md §②）",
        epilog="人工口径参数必须从年报核，脚本不猜；缺参数 exit 2 并列出取数出处。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bundle", help="数据包 bundle.json（自动序列：operating_profit / 权益 / 有息负债 FY；现价 close）")
    ap.add_argument("--code", default=None, help="标的代码（仅标注用；默认取包内 meta.code）：600519 / 00700.HK / AAPL")
    ap.add_argument("--market", choices=list(SUPPORTED_MARKETS),
                    help="市场（cn / hk / us）；默认取包内 meta.market，再按代码推断")
    ap.add_argument("--shares", type=float, help="总股本（亿股）；不传取包内 total_shares")
    ap.add_argument("--price", type=float, help="现价（本币）；不传则取包内 close（as_of 收盘）")
    ap.add_argument("--equity-parent", type=float, dest="equity_parent", help="归母权益（RMB 亿）")
    ap.add_argument("--goodwill", type=float, help="商誉（RMB 亿，无则 0）")
    ap.add_argument("--cash-net", type=float, dest="cash_net",
                    help="净现金（RMB 亿），持续经营口径：泛现金−有息负债−max(0,流动负债−短期借款)，"
                         "见 ../invest-shared/valuation-params.md §五；为负按 0 处理")
    ap.add_argument("--inv-listed-fv", type=float, dest="inv_listed_fv", help="上市投资公允价值（RMB 亿，无则 0）")
    ap.add_argument("--inv-unlisted-bv", type=float, dest="inv_unlisted_bv", help="非上市投资账面价值（RMB 亿，无则 0）")
    ap.add_argument("--tax-rate", type=float, dest="tax_rate", help="实际所得税率（0–1）")
    ap.add_argument("--e0-pre", type=float, dest="e0_pre",
                    help="归一化税前盈利 EBIT（RMB 亿），覆盖自动序列；港股必传")
    ap.add_argument("--e0-mode", choices=["auto", "recent", "median"], default="auto", dest="e0_mode",
                    help="E₀ 口径：auto=最近年同比不降取最近年、有下滑取 5 年中位（默认）")
    ap.add_argument("--wacc", help="WACC，可逗号多档（如 0.08,0.085,0.09）；"
                                   "默认 A股/美股 0.08,0.09,0.10 / 港股 0.08,0.085,0.09")
    ap.add_argument("--g", type=float, default=DEFAULT_G, help="长期永续增长率（默认 0.03）")
    ap.add_argument("--inv-discounts", default="0.9,0.6", help="上市/非上市投资折扣（默认 0.9,0.6）")
    ap.add_argument("--fx-to-cny", type=float, dest="fx_to_cny",
                    help="港股必传：1 港元 = x 元人民币（≈0.85）；每股港元 = 每股人民币 ÷ 该汇率")
    return ap.parse_args(argv)


def _is_hk(code):
    return "HK" in str(code).upper()


def _market_of(code):
    return infer_market_from_code(code)


def validate(args, market):
    """缺参数清单 + 年报出处提示（禁默认值硬算）。返 True 通过。"""
    spec = MARKET_SPECS.get(market) if market else None
    missing = [(n, h) for n, h in MANUAL_HINTS if getattr(args, n) is None]
    missing += [(n, h) for n, h in EXTRA_HINTS[:2] if getattr(args, n) is None]
    if spec and spec["g3_requires_manual_e0"] and getattr(args, "e0_pre") is None:
        missing.append(EXTRA_HINTS[2])
    if spec and spec["g3_requires_fx_to_cny"] and getattr(args, "fx_to_cny") is None:
        missing.append(EXTRA_HINTS[3])
    if args.tax_rate is not None and not 0.0 <= args.tax_rate <= 1.0:
        print("--tax-rate 越界（应为 0–1 的小数，如 0.25）：%r" % args.tax_rate)
        return False
    if args.fx_to_cny is not None and args.fx_to_cny <= 0:
        print("--fx-to-cny 必须为正数：%r" % args.fx_to_cny)
        return False
    if args.shares is not None and args.shares <= 0:
        print("--shares 必须为正数（亿股）：%r" % args.shares)
        return False
    if spec and spec["g3_requires_fx_to_cny"] and args.fx_to_cny is not None and not 0.5 <= args.fx_to_cny <= 1.0:
        print("--fx-to-cny 越界（应为「1 港元 = x 元人民币」，约 0.85；本例 %r 像是人民币→港元的倒数口径，"
              "请改传 1/%r ≈ %.4f）" % (args.fx_to_cny, args.fx_to_cny, 1.0 / args.fx_to_cny))
        return False
    if args.wacc:
        try:
            waccs_chk = [float(x) for x in args.wacc.split(",")]
        except ValueError:
            print("--wacc 无法解析（逗号分隔多档小数，如 0.08,0.085,0.09）：%r" % args.wacc)
            return False
    else:
        waccs_chk = list(spec["g3_default_grid"]) if spec else []
    if any(w <= 0 or w <= args.g for w in waccs_chk):
        print("--wacc 必须大于 0 且严格大于永续增速 g=%.4f：%r" % (args.g, waccs_chk))
        return False
    try:
        d = [float(x) for x in args.inv_discounts.split(",")]
        if len(d) != 2:
            raise ValueError("need 2 discounts")
    except ValueError:
        print("--inv-discounts 无法解析（两个小数，如 0.9,0.6）：%r" % args.inv_discounts)
        return False
    if not missing:
        return True
    print("缺参数（G3 参数纪律：人工从年报核，脚本不做猜测）——请补齐：")
    for n, hint in missing:
        print("  --%-18s %s" % (n.replace("_", "-"), hint))
    return False


def _money(x):
    return "%.0f" % x


# ─────────────────────────── 主流程 ───────────────────────────
def main(argv=None):
    args = parse_args(argv)
    if not args.bundle:                       # 没包：走缺参数清单（打印取数出处）
        validate(args, args.market or _market_of(args.code))
        return 2
    try:
        bundle = load_bundle(args.bundle)
    except (OSError, ValueError) as e:
        print("数据包读入失败：%s" % e)
        return 2
    meta = bundle.get("meta") or {}
    market = (args.market or _market_of(args.code)
              or (meta.get("market") if meta.get("market") in SUPPORTED_MARKETS else None)
              or _market_of(meta.get("code")) or "cn")
    spec = get_market_spec(market)
    code = args.code or str(meta.get("code") or "?")
    if args.shares is None:
        _, sh = latest(bundle, "total_shares")
        args.shares = sh / YI if sh is not None else None
    if not validate(args, market):
        return 2
    tax = args.tax_rate
    disc = [float(x) for x in args.inv_discounts.split(",")]
    waccs = [float(x) for x in args.wacc.split(",")] if args.wacc else list(spec["g3_default_grid"])
    main_wacc = min(waccs, key=lambda w: abs(w - spec["g3_main_wacc"]))
    ccy = str(meta.get("currency") or spec["default_currency"]).upper()
    val_unit = "亿" if market in ("cn", "hk") else currency_unit_suffix(ccy)

    # 港股铁律兜底检查：E₀ 绝对值只能来自 --e0-pre（RMB），不得取行情币种序列
    if spec["g3_requires_manual_e0"] and args.e0_pre is None:
        print("hk: E₀ 必须由 --e0-pre 人工传 RMB 亿（报表本位币与行情币种不同，禁混用）")
        return 2

    series = build_series(bundle, market)
    if not series:
        print("数据包无可用年报序列（operating_profit / 权益 / 有息负债 的 FY 读数）：无法算 ROC，退出")
        return 1
    provider = _tiers(bundle)
    roc10, roc5 = roc_window(series, 10), roc_window(series, 5)
    if roc10 is None:
        print("ROC 10 年窗不可算（样本不足或 Δ全资本≤0），退出")
        return 1
    roc_main = roc10["roc"]

    st = e0_stats(series, market)
    if args.e0_pre is not None:
        e0_pre, e0_src = args.e0_pre, "人工 --e0-pre"
    elif not spec["g3_requires_manual_e0"]:
        pick_median = args.e0_mode == "median" or (args.e0_mode == "auto" and st["declining"])
        e0_pre = st["median"] if pick_median else st["recent"]
        e0_src = "自动 %s 口径" % ("5 年中位" if pick_median else "最近年")
    else:
        e0_pre, e0_src = None, "缺失"      # validate() 已拦截，此处只防回归
    e0 = e0_pre * (1.0 - tax)

    price, price_src = args.price, "人工 --price"
    if price is None:
        try:
            price, qdate = fetch_quote(bundle)
            price_src = "自动 quote（%s 收盘）" % qdate
        except (RuntimeError, ValueError, KeyError, TypeError) as e:
            print("缺 --price 且数据包无现价：%s" % e)
            return 2

    # ── 三层结构（与 WACC/ROC 无关的部分先算）
    nfa = args.cash_net + args.inv_listed_fv * disc[0] + args.inv_unlisted_bv * disc[1]
    av = args.equity_parent - args.goodwill - nfa
    fx = args.fx_to_cny

    def per(inst):
        per_rmb = inst["v"] / args.shares
        return (per_rmb / fx if market == "hk" else per_rmb), per_rmb

    def row(wacc, e0v, roc):
        inst = g3(av, e0v / wacc, nfa, gv_ratio(roc, args.g, wacc))
        p_local, p_rmb = per(inst)
        inst.update(per=p_local, per_rmb=p_rmb, margin=(p_local - price) / p_local if p_local else 0.0)
        return inst

    main_inst = row(main_wacc, e0, roc_main)

    # ── ① 数据段
    print("═" * 78)
    print("G3 三分式估值  %s  market=%s  币种口径=%s  数据源=数据包(%s)  g=%.2f%%"
          % (code, market, ccy, provider, args.g * 100))
    print("═" * 78)
    print("① 数据段")
    if st:
        if not spec["g3_requires_manual_e0"]:
            unit = "%s（数据包基本单位已 ÷1e8）" % val_unit
        else:
            unit = "%s 亿（数据包口径，仅供比率参考、不入 RMB 计算）" % ccy
        print("  E₀ 判定：近 %d 年年报 EBIT — %s" % (len(st["vals"]), unit))
        print("     " + " | ".join("%d %s" % (y, _money(v)) for y, v in zip(st["years"], st["vals"])))
        if args.e0_pre is not None:
            print("     → 由 CLI 人工口径覆盖：税前 %s %s" % (_money(args.e0_pre), val_unit))
        elif st["declining"]:
            print("     → 最近年同比下滑（%s→%s）→ 波动，取 5 年中位 %s %s"
                  % (_money(st["vals"][-2]), _money(st["vals"][-1]), _money(st["median"]), val_unit))
        else:
            print("     → 最近年不降（一致增长）→ 取最近年 %s %s" % (_money(st["recent"]), val_unit))
        print("     → E₀ = %s × (1 − %.2f%%) = %s %s（%s）" % (_money(e0_pre), tax * 100, _money(e0), val_unit, e0_src))
    for lbl, w in (("10 年窗", roc10), ("5 年窗", roc5)):
        if w is None:
            print("  ROC %s：不可算（样本不足或 Δ全资本≤0）" % lbl)
            continue
        print("  ROC %s %d→%d: %.2f%%   （ΔEBIT %s→%s ÷ Δ全资本 %s→%s，%s 亿）"
              % (lbl, w["y0"], w["y1"], w["roc"] * 100, _money(w["ebit0"] / YI), _money(w["ebit1"] / YI),
                 _money(w["cap0"] / YI), _money(w["cap1"] / YI), ccy))
    print("  税率 %.2f%%（CLI 人工）｜全资本 = 权益 + 有息负债" % (tax * 100))

    # ── ② 三层明细（主档）
    m = main_inst
    print("② 三层明细（主档：WACC %.2f%% / E₀ %s %s / ROC %.2f%%）"
          % (main_wacc * 100, _money(e0), val_unit, roc_main * 100))
    print("  NFA = 净现金 %s + 上市 %s×%.1f + 非上市 %s×%.1f = %s %s"
          % (_money(args.cash_net), _money(args.inv_listed_fv), disc[0],
             _money(args.inv_unlisted_bv), disc[1], _money(nfa), val_unit))
    print("  AV  = 归母权益 %s − 商誉 %s − NFA %s = %s %s"
          % (_money(args.equity_parent), _money(args.goodwill), _money(nfa), _money(av), val_unit))
    print("  EPV = E₀ %s ÷ WACC %.2f%% = %s %s" % (_money(e0), main_wacc * 100, _money(m["epv"]), val_unit))
    if m["ratio"] is None:
        print("  GV  = ROC 不可用 → 成长层置 0（按零增长处理）")
    else:
        print("  GV  = EPV %s × (ratio %.4f − 1) = %s %s   [ratio=(%.2f%%−%.2f%%)/(%.2f%%×(1−%.2f%%/%.2f%%))]"
              % (_money(m["epv"]), m["ratio"], _money(m["gv"]), val_unit, roc_main * 100, args.g * 100,
                 roc_main * 100, args.g * 100, main_wacc * 100))
    print("  V   = MAX(AV %s, EPV %s) + NFA %s + GV %s = %s %s"
          % (_money(m["av"]), _money(m["epv"]), _money(m["nfa"]), _money(m["gv"]), _money(m["v"]), val_unit))
    if market == "hk":
        print("  → 每股 %s 元人民币 = %.1f 港元 ｜ 现价 %.2f（%s）｜ 安全边际 %.1f%%"
              % (_money(m["per_rmb"]), m["per"], price, price_src, m["margin"] * 100))
    elif market == "cn":
        print("  → 每股 %.1f 元 ｜ 现价 %.2f（%s）｜ 安全边际 %.1f%%"
              % (m["per"], price, price_src, m["margin"] * 100))
    else:
        print("  → 每股 %.1f %s ｜ 现价 %.2f（%s）｜ 安全边际 %.1f%%"
              % (m["per"], ccy, price, price_src, m["margin"] * 100))

    # ── ③ 敏感性矩阵
    if args.e0_pre is None:
        dims = [("E₀中位", st["median"] * (1 - tax), roc_main), ("E₀近年", st["recent"] * (1 - tax), roc_main)]
        dim_label = "E₀ 口径"
    else:
        dims = [("ROC10", e0, roc_main), ("ROC5", e0, roc5["roc"] if roc5 else None)]
        dim_label = "ROC 窗"
    print("③ 敏感性矩阵（%s × WACC 各档）：每股内在价值 / 安全边际" % dim_label)
    if args.e0_pre is not None:
        note = "港股绝对值铁律" if spec["g3_requires_manual_e0"] else "人工 --e0-pre 覆盖"
        print("  注：E₀ 由 CLI 人工给（%s）→ 第二维改用 ROC 两窗（商业质量信号）" % note)
    print("     %-34s %10s %10s %10s" % ("口径", "V(%s)" % val_unit, "每股", "安全边际"))
    for w in waccs:
        for lbl, e0v, rv in dims:
            if rv is None:
                continue
            r = row(w, e0v, rv)
            tag = "%s WACC %.2f%% ROC %.2f%%" % (lbl, w * 100, rv * 100)
            star = " ★主档" if abs(r["v"] - main_inst["v"]) < 1e-9 else ""
            print("  %-36s %10s %10.1f %9.1f%%%s"
                  % (tag, _money(r["v"]), r["per"], r["margin"] * 100, star))

    # ── ④ 市场隐含 g
    mcap = price * args.shares * (fx if market == "hk" else 1.0)
    gi = implied_g(av, e0 / main_wacc, nfa, roc_main, main_wacc, mcap)
    mcap_unit = "亿元" if market in ("cn", "hk") else val_unit
    print("④ 市场隐含 g 反解（主档参数 WACC %.2f%% / E₀ %s %s / ROC %.2f%%）"
          % (main_wacc * 100, _money(e0), val_unit, roc_main * 100))
    print("  现价市值 = %.2f × %s 亿股%s = %s %s ｜ G3 值 %s %s"
          % (price, args.shares, " × 汇率 %.4f" % fx if market == "hk" else "",
             _money(mcap), mcap_unit, _money(m["v"]), mcap_unit))
    if gi is None:
        print("  隐含 g：无解（现价市值落在可解区间 [−10%%, WACC) 之外）")
    else:
        print("  隐含永续 g ≈ %.2f%%（G3 假设 g = %.2f%%）→ %s"
              % (gi * 100, args.g * 100,
                 "市场比假设更乐观" if gi > args.g else "市场比假设更悲观/反映无成长"))

    # ── ⑤ 数据标注
    print("⑤ 数据标注")
    print("  [人工 CLI] 归母权益 %s / 商誉 %s / 净现金 %s / 上市投资 %s / 非上市投资 %s / 税率 %.2f%% / 股本 %s 亿股"
          % (_money(args.equity_parent), _money(args.goodwill), _money(args.cash_net),
             _money(args.inv_listed_fv), _money(args.inv_unlisted_bv), tax * 100, args.shares))
    print("  [人工 CLI] 现价 %.2f（%s）%s" % (price, price_src, "／汇率 %.4f HKD→CNY" % fx if market == "hk" else ""))
    print("  [自动] %s 年报序列 ← 数据包 %s（%s，来源层级 %s）；ROC 与 E₀ 序列%s"
          % (ccy, code, args.bundle, provider,
             "已 ÷1e8 转亿" if not spec["g3_requires_manual_e0"] else "仅取比率，绝对值不入算"))
    if args.e0_pre is not None:
        note = "港股绝对值铁律" if spec["g3_requires_manual_e0"] else "人工 --e0-pre 覆盖"
        print("  [人工 CLI] E₀ 税前 %s %s × (1−%.2f%%) = %s %s（%s）"
              % (_money(args.e0_pre), val_unit, tax * 100, _money(e0), val_unit, note))
    return 0


if __name__ == "__main__":
    sys.exit(main())
