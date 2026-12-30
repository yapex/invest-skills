#!/usr/bin/env python3
"""buyback_percentile.py — 回购价位分位记分卡（People 第六维 #2「回购」量化落地）

Thorndike《商界局外人》视角：回购=收购自家公司，价值随价格反向变动。
判卷锚点（金额加权平均分位）：
  ✅ <30%   低位真护盘/注销——理性
  ⚠️ 30-70% 中性——需结合用途与eps增厚复核
  ❌ >70%   高位回购——向卖出股东输送价值，毁值

用法（路径相对本 skill 目录）:
    python3 scripts/buyback_percentile.py <bundle.json> --buyback-file <回购流水.json> \
        [--start YYYY-MM-DD] [--end YYYY-MM-DD]

数据源:
- 回购流水（随包非标量材料，data-requirements.md §二）: JSON 数组 [{date, amount, price}]，
  amount 为成交金额（meta.currency 基本单位），price 为成交均价
- PE 分位: 数据包 market_series.pe_ttm（任意频率，按月取末点 = 月末 PE），
  或 market_series.close × total_shares ÷ TTM 归母自算（备包方负责）

输出:
- 回购年表（年份、金额、加权均价、发生时当月 PE 及其 10 年分位）
- PE 口径行 `PE口径=<market_series.pe_ttm.method>`（契约 §4c；非 contract / 未标注再加一行「与契约口径不可直接比较」）
- 金额加权平均分位 + 三档判定
- 局限: ①用途（注销 vs 激励）须回公告核对 ②激励类回购视同打折工资另行判卷
  ③PE 分位窗=近10年月度样本 ④港股 PE 用 HKD 收盘×股本÷HKD 净利（口径一致即可比）

实测样本（解耦前口径相同）: 腾讯 hk00700 / 宁德时代 sz300750 / 格力 sz000651 / 茅台 sh600519(无回购→中性退出)
"""
import argparse
import datetime
import json
import sys
from pathlib import Path

from _common import YI, load_bundle, market_series
from _common import currency_unit_suffix, get_market_spec, normalize_market


def load_buyback(path):
    """回购流水 JSON → [{date, amount, price}]（缺字段 / 非正数的行剔除）"""
    with open(path, encoding="utf-8") as fh:
        rows_raw = json.load(fh)
    if isinstance(rows_raw, dict):  # 允许 {"rows": [...]} 包装
        rows_raw = rows_raw.get("rows") or rows_raw.get("data") or []
    rows = []
    for r in rows_raw:
        try:
            amount, price = float(r.get("amount") or 0), float(r.get("price") or 0)
        except (TypeError, ValueError):
            continue
        if amount > 0 and price > 0 and r.get("date"):
            rows.append({"date": str(r["date"]), "amount": amount, "price": price})
    return rows


def monthly_pe(bundle):
    """market_series.pe_ttm → [(月末日期, pe)] 升序（按月取最后一个点）"""
    monthly = {}
    for d, v in market_series(bundle, "pe_ttm"):
        if v is not None:
            monthly[d[:7]] = (d, v)
    return [monthly[ym] for ym in sorted(monthly)]


def pe_method(bundle):
    """`market_series.pe_ttm.method`（契约 §4c）：contract / price_over_ttm_eps / adjusted；缺 → None。"""
    return ((bundle.get("market_series") or {}).get("pe_ttm") or {}).get("method")


def pe_method_lines(bundle):
    """PE 口径两行：`PE口径=<method>`，非 contract（含未标注）再加一句不可直接比较（契约 §4c）。"""
    method = pe_method(bundle)
    label = method if method else "未标注"
    lines = [f"PE口径={label}"]
    if method != "contract":
        lines.append(f"PE口径={label}：与契约口径（close × 期末已发行股本 ÷ TTM 归母）不可直接比较，"
                     f"报告里引用分位前须写明口径（契约 §4c）")
    return lines


def percentile_of(seq_pes, pe):
    below = sum(1 for p in seq_pes if p <= pe)
    return below / len(seq_pes) * 100


def main():
    ap = argparse.ArgumentParser(description="3R People #2 回购价位分位记分卡（吃数据包 + 回购流水）")
    ap.add_argument("bundle", help="数据包 bundle.json（须含 market_series.pe_ttm）")
    ap.add_argument("--buyback-file", dest="buyback_file", required=True, help="回购流水 JSON [{date, amount, price}]（amount 单位为成交额基本单位：元/港元/美元，非百万或亿元）")
    ap.add_argument("--start", default=None, help="回购查询起点（默认近10年）")
    ap.add_argument("--end", default=None)
    args = ap.parse_args()

    b = load_bundle(args.bundle)
    meta = b.get("meta") or {}
    market = normalize_market(meta.get("market"))
    ccy = meta.get("currency") or get_market_spec(market)["default_currency"]
    unit = currency_unit_suffix(ccy)
    code = meta.get("code") or Path(args.bundle).stem
    today = datetime.date.today()
    end = args.end or today.isoformat()
    start = args.start or (today - datetime.timedelta(days=3652)).isoformat()

    print(f"## {code} 回购价位分位记分卡")
    monthly = monthly_pe(b)
    seq_pes = [p for _, p in monthly]
    if len(seq_pes) < 20:
        sys.exit(f"月度 PE 样本不足: {len(seq_pes)}（data-requirements.md 要求 pe_ttm ≥60 点）")
    sample_warn = " ⚠️样本不足5年" if len(seq_pes) < 60 else ""
    print(f"回购窗 [{start}, {end}] ｜ PE分位窗 {len(seq_pes)}个月度样本（{monthly[0][0][:7]}–{monthly[-1][0][:7]}）{sample_warn}（market_series.pe_ttm）")
    for line in pe_method_lines(b):
        print(line)

    pe_by_ym = {d[:7]: p for d, p in monthly}
    print(f"月度 PE 样本 {len(seq_pes)} 个月 ｜ 区间 {min(seq_pes):.1f}–{max(seq_pes):.1f}")

    rows = [r for r in load_buyback(args.buyback_file) if start <= r["date"][:10] <= end]
    if not rows:
        print("\n区间内无回购数据。")
        print("判卷指引: 不可判卷 ≠ 负面。资金去向合理性由 3.5（五分账）/3.6（增量回报）回答；")
        print("零回购+零分红+留存毁值 = People 第六维扣分项，不在本卡范围。")
        return

    total = sum(r["amount"] for r in rows)
    # 按年聚合
    yearly = {}
    for r in rows:
        y = r["date"][:4]
        yd = yearly.setdefault(y, {"amount": 0.0, "shares": 0.0, "pcts": []})
        yd["amount"] += r["amount"]
        yd["shares"] += r["amount"] / r["price"]
        pe = pe_by_ym.get(r["date"][:7])
        if pe:
            yd["pcts"].append((r["amount"], percentile_of(seq_pes, pe)))

    total_shares = sum(r["amount"] / r["price"] for r in rows)
    print(f"\n合计回购 {total/YI:,.1f} {unit} ｜ 加权均价 {total/total_shares:,.2f}")
    print(f"\n年份 | 金额({unit}) | 加权均价 | 当月PE分位(金额加权) ")
    wsum = 0.0
    for y in sorted(yearly):
        yd = yearly[y]
        if yd["pcts"]:
            wp = sum(a * p for a, p in yd["pcts"]) / sum(a for a, _ in yd["pcts"])
            wsum += sum(a * p for a, p in yd["pcts"])
            print(f"{y} | {yd['amount']/YI:>8,.1f} | {yd['amount']/yd['shares']:>8,.2f} | {wp:>6.1f}%")
        else:
            print(f"{y} | {yd['amount']/YI:>8,.1f} | {yd['amount']/yd['shares']:>8,.2f} |   (无对应月度PE)")
    n_p = sum(a for a, _ in (p for yd in yearly.values() for p in yd["pcts"]))
    if n_p > 0:
        wavg = wsum / n_p
        verdict = "✅ 低位护盘/注销（理性）" if wavg < 30 else ("⚠️ 中性区（须复核用途）" if wavg <= 70 else "❌ 高位回购（毁值）")
        print(f"\n金额加权平均分位 = {wavg:.1f}%  →  {verdict}")
    else:
        print("\n回购期无对应月度 PE（区间超出 PE 覆盖窗），无法判卷——扩 PE 序列窗或调整 --start")
    print("\n⚠️ 用途核对提示: 注销=最硬回报；激励库存=打折工资，请回回购公告/年报核对后另行判卷（People #2）")


if __name__ == "__main__":
    main()
