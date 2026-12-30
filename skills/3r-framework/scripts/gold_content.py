#!/usr/bin/env python3
"""
3R 树干③ 含金量计算器——一管子输出 3.1–3.5 全部量化项
用法（路径相对本 skill 目录）:
    python3 scripts/gold_content.py <bundle.json> [--shares 总股本(股)] [--mv-base 年:市值亿]

依赖: 数据包（../invest-shared/data-bundle.md；十年 FY 序列 + market_series.close；字段见 data-requirements.md）
实测样本（解耦前口径相同）: 贵州茅台 600519（2026-08-27，净现比序列/ROE均值29.0%/留存$1→$8.17）
港股适配: 腾讯控股 00700.HK（2026-08-28；比率不受币种影响，绝对值随 meta.currency 标注）

零幻觉约定: 所有输出=自算硬数据；缺字段打印 MISSING(field) 不猜；null 不当 0 用。
字段优先级：营收 total_revenue>operating_revenue（A 股营业总收入优先）；权益 parent_equity>total_equity（归母口径，
与 invest-shared 的 ROE 自算口径一致）。
"""
import argparse
import statistics
import sys

# 统一数据包读取 / FY 序列 / 字段优先级。保留 by_annual/pick/num 符号，兼容外部 `from gold_content import ...`。
from _common import YI, by_annual, fy, latest, latest_close, market_series, num, pick, pick_value, quote_currency, series, year_end_close, load_bundle  # noqa: F401
from _common import currency_unit_suffix, get_market_spec, normalize_market

CAPEX_KEYS = ["capital_expenditure"]              # 直接科目；缺则投资净流出代理
EQUITY_KEYS = ["parent_equity", "total_equity"]   # 归母权益优先（ROE 分母口径）| 全权益兜底


def capex_of(values):
    """返回 (来源字段名, CapEx亿)。直接科目优先，否则投资净流出代理，否则 MISSING"""
    k, v = pick_value(values, CAPEX_KEYS)
    if k:
        return k, abs(v) / YI
    v2 = values.get("investing_cash_flow")
    if v2 is not None:
        return "__invest_proxy__", abs(v2) / YI
    return "MISSING", 0.0


def main():
    ap = argparse.ArgumentParser(description="3R 树干③ 含金量 3.1–3.5（吃数据包）")
    ap.add_argument("bundle")
    ap.add_argument("--shares", type=float, default=None, help="总股本（股，不是亿股）；不传取包内 total_shares")
    ap.add_argument("--mv-base", default=None, help="YYYY:市值亿 十年窗起点市值，用于 3.5；不传则只输出留存部分")
    ap.add_argument("--fx", type=float, default=None, help="行情币种→报表币种汇率（如港股 RMB 报表 / HKD 股价传 0.90322）；双币种包未传则拒绝混算 3.5 市值端")
    a = ap.parse_args()
    b = load_bundle(a.bundle)
    meta = b.get("meta") or {}
    market = normalize_market(meta.get("market"))
    spec = get_market_spec(market)
    ccy = meta.get("currency") or spec["default_currency"]
    shares = a.shares
    shares_src = 'CLI --shares' if a.shares is not None else ''
    if shares is None:
        sh_p, shares = latest(b, "total_shares")
        if shares is not None:
            shares_src = str(sh_p)
    mv_base = None
    if a.mv_base:
        y, v = a.mv_base.split(":"); mv_base = (y, float(v))

    nps = fy(b, "parent_net_profit")
    ocfs = fy(b, "operating_cash_flow")
    caps = fy(b, "capital_expenditure")
    icfs = fy(b, "investing_cash_flow")
    eqs = {f: fy(b, f) for f in EQUITY_KEYS}
    divs, bbs = fy(b, "dividends_paid"), fy(b, "buyback_paid")
    print(f'=== 树干③ 含金量原始自算 (ccy={ccy}, company={meta.get("company", "")}) ===')
    years = sorted(set(nps) & set(ocfs))
    if len(years) < 7:
        print(f'WARN: 年度重叠仅{len(years)}年 (<7)，观察窗不足')

    unit = currency_unit_suffix(ccy)
    per_unit = '元' if str(ccy).upper() == 'CNY' else str(ccy).upper()
    print(f'year | 归母净利({unit}) | OCF({unit}) | 净现比 | CapEx来源 | CapEx({unit})')
    table = {}
    for y in years:
        np_ = nps[y] / YI
        ocf = ocfs[y] / YI
        ck, capex = capex_of({"capital_expenditure": caps.get(y), "investing_cash_flow": icfs.get(y)})
        if ck == "MISSING":
            print(f'  WARN {y}: capital_expenditure 缺失，CapEx 记 MISSING')
        ratio = round(ocf / np_, 2) if np_ else None
        table[y] = dict(np=np_, ocf=ocf, capex=capex, ratio=ratio, capex_src=ck)
        ckl = ck + ('(代理)' if ck == '__invest_proxy__' else '')
        print(f'{y} | {np_:8.1f} | {ocf:8.1f} | {ratio} | {ckl} | {capex:6.2f}')

    valid_ratios = [t['ratio'] for t in table.values() if t['ratio'] is not None]
    low_years = [y for y, t in table.items() if t['ratio'] is not None and t['ratio'] < 0.7]

    print('\n--- 3.1 净现比 ---')
    if valid_ratios:
        print(f'十年均值: {round(sum(valid_ratios)/len(valid_ratios), 2)} | <0.7年份: {low_years or "无"}')
    else:
        print('数据不足，无法计算')
    print('  及格线: ≥0.8 且应收/存货增速≤营收增速（应收存货需 balance 明细，此处主判 OCF 口径）')
    print('  触发规则: 连续3年<0.7 → 踢去排雷深查')

    print('\n--- 3.2 CapEx/净利 ---')
    cap_ratios = [t['capex'] / t['np'] for y, t in table.items() if t['np'] and t['capex_src'] != 'MISSING']
    if cap_ratios:
        print(f'年均: {sum(cap_ratios)/len(cap_ratios)*100:.0f}% | ≤50%✅ >100%❌（若用投资净流出代理则含理财/存放扰动，标注）')

    print('\n--- 3.3 ROE 双口径（2026-08-28 案例老板定稿）---')
    # 回购=分红：账面权益是资本真实返还后的剩余经营资本
    # 账面 ROE 升高（可>100%）= 自然结果、好结果；经营 ROE（模拟全部留存）答生意本身的盈利能力
    roes = []          # (year, 账面ROE)
    eq_first = None    # 最早年度权益，作经营口径模拟起点
    eq_sim = None
    sim_rows = []      # (year, 经营ROE)
    for y in years:
        ek, eq = pick_value({f: eqs[f].get(y) for f in EQUITY_KEYS}, EQUITY_KEYS)
        if eq is None:
            continue
        eq_b = eq / YI
        if eq_first is None:
            eq_first = eq_b; eq_sim = eq_b
        if eq_b > 0:
            roes.append((y, round(table[y]['np'] / eq_b * 100, 1)))
        # 经营口径：模拟不返还（+净利 −分红），排除回购效应
        dp_ = abs(divs[y]) / YI if y in divs else 0.0
        eq_sim = eq_sim + table[y]['np'] - dp_
        if eq_sim > 0:
            sim_rows.append((y, round(table[y]['np'] / eq_sim * 100, 1)))
    bb_total = sum(abs(v) / YI for v in bbs.values())
    np_total = sum(t['np'] for t in table.values())
    high_bb = bb_total > 0.3 * np_total if np_total else False   # 回购/净利>30% → 高回购公司
    if roes:
        vals = [r for _, r in roes]
        print(f'[账面口径] 序列: {vals}')
        print(f'  {len(vals)}年均值: {sum(vals)/len(vals):.1f}% | 中位数: {statistics.median(vals):.1f}% | >15%及格')
        if high_bb:
            print(f'  ⭐ 高回购公司(十年回购{bb_total:,.0f}≈净利的{bb_total/np_total*100:.0f}%): 账面ROE升高(可>100%)是资本真实返还后的自然结果、好结果、值得鼓励——>100% 非失真，勿用模拟分母「修正」')
            if sim_rows:
                svals = [r for _, r in sim_rows]
                print(f'[经营口径·分红策略调整] 模拟全部留存(权益起点{eq_first:,.0f}滚存): 序列: {svals}')
                print(f'  均值: {sum(svals)/len(svals):.1f}% | 趋势 {svals[0]}%→{svals[-1]}% —— 排除回购效应后生意本身的资本回报')
                print('  两口径各答各的问题: 账面答「股东剩余资本的回报」, 经营答「生意的盈利能力」; 回归递减→返还政策合理性依据')
        else:
            print('  杠杆虚增检查: 看负债率趋势与预收占比，非本脚本范围')
    else:
        print('权益字段缺失，无法计算')

    print('\n--- 3.4 增长跑赢 ---')
    np_seq = [(y, t['np']) for y, t in sorted(table.items())]
    downs = [y for (y1, x), (y2, z) in zip(np_seq, np_seq[1:]) if z < x for y in [y2]]
    if np_seq:
        first_v, last = np_seq[0][1], np_seq[-1][1]
        n_span = int(np_seq[-1][0]) - int(np_seq[0][0])
        cagr = ((last / first_v) ** (1 / n_span) - 1) * 100 if first_v > 0 and last > 0 and n_span else None
        print(f'下滑年份: {downs or "无"} | 首末CAGR ≈ {cagr:.1f}%' if cagr is not None else f'下滑年份: {downs or "无"} | 首末CAGR ≈ n/a（首末年≤0或不足）')

    print('\n--- 3.5 留存$1创造≥$1市值（FCF 滚动基金主口径, v2.2.0 老板定稿）---')
    # 主口径: FCF = CFO − CapEx（标准字段 capital_expenditure 已含固定资产+无形资产+其他长期资产）；分配 = 现金股息 + 回购
    # 逐年 FCF/分配 流水(用于加权占用期): (年, fcf亿, 分配亿)
    _fcf_rows = []
    div_paid_t = bb_paid_t = 0.0
    for y in years:
        ocf_y = table[y]['ocf']
        ck_name, cap_y = table[y]['capex_src'], table[y]['capex']
        if ck_name == 'MISSING':
            print(f'  WARN {y}: CapEx 字段缺失, FCF 该年按 CFO 上限计(零幻觉: 已标注)')
        dp = abs(divs[y]) / YI if y in divs else 0.0
        bb = abs(bbs[y]) / YI if y in bbs else 0.0
        div_paid_t += dp; bb_paid_t += bb
        _fcf_rows.append((y, ocf_y - cap_y, dp + bb))
    fcf_t = sum(r[1] for r in _fcf_rows)          # 已是亿
    dist_t = sum(r[2] for r in _fcf_rows)
    print('FCF 口径: CFO − CapEx（capital_expenditure：购建固定资产、无形资产和其他长期资产支付的现金）')
    print('⚠️ 港股结构化层 CapEx 可能仅含固定资产（低 ~22%）——包内该字段须按年报 CFI 两行合计备包，判卷前核对')
    print(f'十年累计 FCF ≈ {fcf_t:,.0f}{unit}')
    if fcf_t > 0 and not dist_t:
        # 区分「真零分红」与「字段缺失」：任一年存在分配字段则视为字段存在（真零分红合法）
        has_field = bool(divs or bbs)
        if not has_field:
            print('⚠️ 分配字段缺失(dividends_paid/buyback_paid)——请按年报融资段原文填包后重算')
            retained_fcf = None
        else:
            retained_fcf = fcf_t
            print(f'分配字段存在但十年合计为 0 → 真零分红, 留存=FCF={fcf_t:,.0f}{unit}')
    elif fcf_t > 0:
        print(f'分配 = 现金股息({div_paid_t:,.0f}) + 回购注销({bb_paid_t:,.0f}) = {dist_t:,.0f}{unit}')
        retained_fcf = fcf_t - dist_t
        print(f'留存(FCF−分配) ≈ {retained_fcf:,.0f}{unit}')
    else:
        print('⚠️ 十年累计 FCF ≤ 0, 3.5 判据不适用')
        retained_fcf = None
    if divs and not bbs:
        print('⚠️ 包内 buyback_paid 缺失（回购暂按 0 计），若公司披露回购请回年报现金流附注核补')
    # 旧净利口径降级为交叉参考（虚高幅度因公司而异: 非现金项/SBC占比高者可达~80%, 低 CapEx 高现金转化公司仅 ~10-20%）
    np_sum = sum(t['np'] for t in table.values())
    dip_sum = sum(abs(v) / YI for v in divs.values())
    print(f'\n[旧口径·仅供交叉参考] 累计归母净利 {np_sum:,.0f}{unit}; 净利口径留存≈{np_sum - dip_sum:,.0f}{unit}(虚高幅度随非现金项占比而异, 勿用于3.5判卷)')
    if years:
        y_end = str(years[-1])
        c_end_peek, _ = year_end_close(b, y_end)
        fy_shares = fy(b, "total_shares")
        y_end_int = int(y_end)
        if a.shares is None:
            if c_end_peek is not None and fy_shares.get(y_end_int) is not None:
                shares = fy_shares[y_end_int]
                shares_src = f'FY{y_end}'
            elif shares is None and fy_shares.get(y_end_int) is not None:
                shares = fy_shares[y_end_int]
                shares_src = f'FY{y_end}'
            elif shares is None:
                ts_all = [(p, v) for p, v in series(b, "total_shares") if v is not None]
                if ts_all:
                    shares_src, shares = str(ts_all[-1][0]), ts_all[-1][1]
    if shares and years:
        # 3.5 市值端：起点市值用 --mv-base 显式传参；终点市值优先 market_series 财年末/年末收盘，序列够不到时用最新收盘[推算]
        mv_end = None; mv_end_note = ''
        y_end = str(years[-1])
        fye = str(meta.get("fiscal_year_end") or "").strip()
        end_lbl = '财年末' if (fye and fye != '12-31') else '年末'
        close_ms = market_series(b, "close")
        quote_ccy = str(close_ms.currency or quote_currency(meta) or ccy).upper()
        c_end, d_end = year_end_close(b, y_end)
        if c_end is not None:
            mv_end_note = f'{y_end}{end_lbl}收盘({d_end})'
        else:
            px, px_date, px_ccy = latest_close(b)
            if px is not None:
                c_end = px
                if px_ccy:
                    quote_ccy = str(px_ccy).upper()
                mv_end_note = f'{y_end}{end_lbl}不在行情序列窗内，改用现价{c_end}({px_date})[推算]'
        if shares_src and a.shares is None:
            mv_end_note = f'{mv_end_note}，股本来源 {shares_src}'
        if c_end is not None:
            report_ccy = str(ccy).upper()
            cross_ccy = bool(quote_ccy and report_ccy and quote_ccy != report_ccy)
            if cross_ccy and a.fx is None:
                mv_raw = c_end * shares / YI
                q_unit = currency_unit_suffix(quote_ccy)
                print(f'{y_end}(末/代)市值(原行情币种): {mv_raw:,.0f}{q_unit} (价{c_end} {quote_ccy}) {mv_end_note}')
                print(f'⚠️ 行情币种 {quote_ccy} ≠ 报表币种 {report_ccy}，未传 --fx（1 {quote_ccy} = x {report_ccy}），'
                      f'拒绝把 {quote_ccy} 市值直接与 {report_ccy} 留存/分红混算；请补 --fx 重跑')
            else:
                fx_rate = a.fx if a.fx is not None else 1.0
                mv_end = c_end * shares * fx_rate / YI
                px_tag = f'价{c_end} {quote_ccy} × fx {fx_rate}' if cross_ccy else f'价{c_end}'
                print(f'{y_end}(末/代)市值: {mv_end:,.0f}{unit} ({px_tag}) {mv_end_note}')
                if mv_base:
                    y0, mv0 = mv_base
                    d_mv = mv_end - mv0
                    print(f'市值增量({y0}→{y_end}): {d_mv:,.0f}{unit}')
                    base_note = '留存$1(FCF主口径)'
                    if retained_fcf is not None and retained_fcf > 0:
                        print(f'★ {base_note}: {d_mv/retained_fcf:.2f} {per_unit}')
                        w_rows = [(y, f - d_) for (y, f, d_) in _fcf_rows if (f - d_) > 0]
                        w_sum = sum(v for _, v in w_rows)
                        if w_sum > 0 and d_mv > 0:
                            y_last = int(years[-1])
                            w_avg = sum(v * (y_last - int(y) + 0.5) for y, v in w_rows) / w_sum
                            ann = (d_mv / retained_fcf) ** (1 / w_avg) - 1
                            print(f'  加权资金占用期≈{w_avg:.1f}年 → 等效年化 ≈ {ann*100:+.1f}%/年 (须注估值倍数变化影响)')
                        elif d_mv <= 0:
                            print('  市值增量为负(下跌窗口)：年化不适用，直接以留存$1<1 判不及格')
                        print('  ≥1为及格; 注意起点市值精度直接影响本值——优先传实K线市值,估算PE法标[推算]')
                    else:
                        print('FCF 主口径留存≤0 或分配字段缺失，3.5 判据不适用（按年报融资段原文补数后重跑）')
                # 3.5 股东总账（2026-08-28 案例老板定稿）：回购=分红落袋，不再假设再投入
                # 初始投入=期初市值；总财富=期末市值+期间全部分红+回购
                if mv_base and dist_t > 0:
                    y0, mv0_ = mv_base
                    wealth = mv_end + div_paid_t + bb_paid_t
                    moic_h = wealth / mv0_
                    span = int(years[-1]) - int(y0)
                    ann_h = moic_h ** (1 / span) - 1 if moic_h > 0 and span else None
                    print(f'\n[股东总账·回购=分红落袋] 总财富=期末市值{mv_end:,.0f}+分红{div_paid_t:,.0f}+回购{bb_paid_t:,.0f}={wealth:,.0f}{unit}')
                    print(f'  期初投入({y0}市值{mv0_:,.0f}) → MOIC {moic_h:.2f}x | 简单年化 {ann_h*100:+.1f}%/年' if ann_h is not None else '  年化不适用')
                    print('  (落袋现金按0再投收益=保守; 含估值倍数变化,须在报告标注)')
                else:
                    print('提示: 未传 --mv-base 年:市值亿，无法算3.5增量比')
    else:
        print('提示: 包内无 total_shares 且未传 --shares，跳过市值端计算')


if __name__ == '__main__':
    main()
