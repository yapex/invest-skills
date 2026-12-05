#!/usr/bin/env python3
"""
3R Right People 第六维「股东回报导向」计算器——七项核查的量化部分
用法（路径相对本 skill 目录）:
    python3 scripts/shareholder_return.py <bundle.json>

输出: 分红/回购趋势（融资段拆解）、摊薄史红旗（融资净流入年份）、回购+分红合计占净利比
人工部分（本脚本不做，报告里手工判）: 关联交易章节检索、激励行权条件、并购出价纪律定性

实测样本（解耦前口径相同）: 贵州茅台 600519（2026-08-27: 融资流出全为分红零增发✅, 回购加码✅）
"""
import argparse
import sys

from _common import YI, by_annual, fy, load_bundle, num  # noqa: F401  保留 by_annual/num 符号兼容外部 import
from _common import currency_unit_suffix, get_market_spec, normalize_market

FIN_KEYS = ["financing_cash_flow"]   # 筹资活动现金流量净额（负=净流出≈分红+回购+还债）
NP_KEYS = ["parent_net_profit"]


def signed(values, keys):
    """按优先级取第一个非 None 字段，保留符号；全缺 0.0"""
    for k in keys:
        if values.get(k) is not None:
            return values[k]
    return 0.0


def main():
    ap = argparse.ArgumentParser(description="3R People 第六维 股东回报导向（吃数据包）")
    ap.add_argument("bundle")
    a = ap.parse_args()
    b = load_bundle(a.bundle)
    meta = b.get("meta") or {}
    market = normalize_market(meta.get("market"))
    spec = get_market_spec(market)
    ccy = meta.get("currency") or spec["default_currency"]
    unit = currency_unit_suffix(ccy)
    cfs = fy(b, "financing_cash_flow")
    nps = fy(b, "parent_net_profit")
    years = sorted(set(cfs) & set(nps))
    if not years:
        print("FATAL: 包内无 financing_cash_flow / parent_net_profit 的年报（FY）序列"); sys.exit(1)

    print("=== 股东回报导向 · 量化核查 ===")
    print(f'\nyear | 融资净流出({unit},≈分红+回购) | 归母净利({unit}) | 回报占比')
    for y in years:
        fin_raw = signed({"financing_cash_flow": cfs.get(y)}, FIN_KEYS)
        fin = -fin_raw / YI
        np_ = signed({"parent_net_profit": nps.get(y)}, NP_KEYS) / YI
        pct = f'{fin / np_ * 100:.0f}%' if (np_ and fin_raw <= 0) else '-'
        flag = ' 🔴融资净流入' if fin_raw > 0.1 * YI else ''
        print(f'{y} | {fin:8.1f} | {np_:8.1f} | {pct}{flag}')

    total_ret = sum(max(0.0, -cfs[y]) for y in years) / YI
    total_np = sum(nps[y] for y in years) / YI
    if total_np:
        print(f'\n十年累计: 回报{total_ret:,.0f}{unit} / 净利{total_np:,.0f}{unit} = {total_ret / total_np * 100:.0f}%')
    else:
        print('\n十年累计: 数据不足')

    # 摊薄史红旗检测：融资净流入 = 有钱进来（增发/发债），非分红
    inflow_years = [y for y in years if cfs.get(y, 0.0) > 0.1 * YI]
    print('\n--- 摊薄史（第23问） ---')
    print(f'融资净流入年份: {inflow_years or "无 ✅"}')
    if inflow_years:
        print('  ⚠️ 存在再融资年份——需查当年定增/发债公告区分「经营性扩张」vs「摊薄征税」')

    print('\n--- 字段缺失说明 ---')
    print('融资净流出含还债与利息——回购与分红精确拆分用包内 dividends_paid / buyback_paid（gold_content 3.5 已分列），')
    print('A股 dividends_paid 含偿付利息（生产者在 note 标明口径）；更细的拆分回年报「利润分配」节 + 公告，报告时引原文补位')


if __name__ == '__main__':
    main()
