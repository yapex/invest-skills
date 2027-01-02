#!/usr/bin/env python3
"""
3R 树干③ 3.6 增量资本回报记分卡 v2（2026-09-07 老板定稿：统一标尺，三市场一套档位）

解决的问题: 单一 ROIIC 公式在三种资本形态上会失真（缩表返还型分母退化、
投资组合型分子被污染），「算不出」让量化失去意义。记分卡先分形态、再判档。

两步判定:
  第1步 形态分类（按钱的去向，不按市场）
    IC均值 < 净利均值 → 形态①缩表返还（增长不耗账面资本，资本以分红回购还给股东）
                        ΔE>0 → A+；ΔE≤0 → 看 3.5 股东总账 MOIC 年化
    否则             → 形态②再投资 → 第2步
  第2步 双口径判档（会计+市场互证，单口径可被骗）
    会计: ΔE/ΔIC 全窗（分子扣非/Non-IFRS 优先；2年块序列看趋势）
    市场: 留存$1→市值（**一律取 gold_content 3.5 输出，--mkt1 传入**，唯一权威源）
    档位: A  = 会计>15% 且 市场≥1        （增量资本投在高回报洼地, 1992信判据）
          B  = 一过一个不过（含 8-15% 区间 / 0.8≤市场<1 的组合）
          C  = 会计<8% 且市场<0.8        （靠堆钱买增长）
          D  = 市场<0.5                   （再投资毁值）
          市场口径缺失 → 半档 A(半)/B(半)/C(半)，定档须补 3.5

用法（路径相对本 skill 目录）:
    python3 scripts/roiic.py <bundle.json> \
        [--mkt1 X]                       # 3.5 的留存$1→市值 值（报告时 gold_content 算好传入）
        [--np-file F]                    # 分子清噪序列 JSON {年份: 亿}（港股 Non-IFRS / 手工扣非）
        [--fx 0.917]                     # 分子分母币种换算（如清噪文件为 RMB 而包为 HKD，默认 1）
        [--xbrl-file F]                  # 美股: 离线 SEC companyfacts 原始 JSON（备包前的兜底，不联网）

护栏（v1 保留）:
    分子噪声: 无扣非/清噪序列且净利同比波动>±30% → ⏸️ 不定档（用 --np-file 解锁）
    NWC=流动资产−流动负债（含现金短债，IC 水平偏高但 Δ 口径下大部分对消）
    IC 缺科目按 0 计并标注（高现金/高长期投资公司会低估 IC；投资性房地产无标准字段，恒为缺项）
"""
import argparse, json, os, sys
from _common import YI, by_annual, fy, load_bundle, num, pick  # noqa: F401  保留 by_annual/pick/num 符号兼容外部 import
from _common import currency_unit_suffix, get_market_spec, normalize_market

NP_KEYS    = ["parent_net_profit"]
NP_DEDUCT  = ["deduct_profit"]
FIXED_KEYS = ["fixed_assets"]
CIP_KEYS   = ["construction_in_progress"]
INTAN_KEYS = ["intangible_assets"]
PROP_KEYS  = []                      # 投资性房地产：标准字段表未收录 → 恒记缺项、按 0 计
NWC_KEYS   = ["current_assets", "current_liabilities"]


def nwc_of(values):
    ca, cl = values.get("current_assets"), values.get("current_liabilities")
    if ca is not None and cl is not None:
        return '__calc__(含现金/短债)', (ca - cl) / YI
    return 'MISSING', None


def ic_of(values):
    parts, missing = [], []
    wk, wv = nwc_of(values)
    if wv is None: missing.append('NWC')
    else: parts.append(wv)
    for label, keys in [('固定资产', FIXED_KEYS), ('在建', CIP_KEYS), ('无形', INTAN_KEYS), ('投资性房地产', PROP_KEYS)]:
        v = next((values[k] for k in keys if values.get(k) is not None), None)
        if v is None: missing.append(label)
        else: parts.append(abs(v) / YI)
    return (sum(parts) if parts else None), missing, wk


# ---------- 美股 companyfacts（离线文件，备包前的兜底） ----------
def load_xbrl(path):
    with open(path, encoding='utf-8') as fh:
        cf = json.load(fh)
    facts = cf['facts']['us-gaap']
    def instant(tags):
        out = {}
        for tag in tags:
            node = facts.get(tag)
            if not node: continue
            for unit, items in node['units'].items():
                for it in items:
                    if it.get('form') != '10-K' or 'end' not in it: continue
                    fy = it['end'][:4]
                    if fy not in out or it.get('filed', '') > out[fy][1]:
                        out[fy] = (float(it['val']), it.get('filed', ''))
        return {y: v for y, (v, _) in out.items()}
    def duration(tags):
        out = {}
        for tag in tags:
            node = facts.get(tag)
            if not node: continue
            for unit, items in node['units'].items():
                for it in items:
                    if it.get('form') != '10-K': continue
                    s, e = it.get('start'), it.get('end')
                    if not s or not e: continue
                    days = (__import__('datetime').date.fromisoformat(e) - __import__('datetime').date.fromisoformat(s)).days
                    if not (350 <= days <= 380): continue
                    fy = e[:4]
                    if fy not in out or it.get('filed', '') > out[fy][1]:
                        out[fy] = (float(it['val']), it.get('filed', ''))
        return {y: v for y, (v, _) in out.items()}
    AR  = instant(['AccountsReceivableNetCurrent'])
    INV = instant(['InventoryNet'])
    AP  = instant(['AccountsPayableCurrent', 'AccountsPayableAndAccruedLiabilitiesCurrent'])
    PPE = instant(['PropertyPlantAndEquipmentNet'])
    IA  = instant(['IntangibleAssetsNetExcludingGoodwill'])
    NI  = duration(['NetIncomeLoss'])
    years = sorted(set(AR) & set(AP) & set(PPE) & set(NI))
    np_s, ic_s = {}, {}
    for y in years:
        np_s[y] = NI[y]/1e9                 # companyfacts 原值 USD → 十亿美元
        ic_s[y] = (AR[y] + INV.get(y, 0) - AP[y] + PPE[y] + IA.get(y, 0))/1e9
    return years, np_s, ic_s, 'USD', 'xbrl(AR+INV−AP+PP&E+无形)'


def main():
    ap = argparse.ArgumentParser(
        description="3R 3.6 增量资本回报记分卡（形态分类 + 双口径判档）")
    ap.add_argument("bundle", nargs="?", help="数据包 bundle.json（美股也可改传 --xbrl-file）")
    ap.add_argument("--mkt1", type=float, default=None,
                    help="3.5 的留存$1→市值（gold_content 算好传入，唯一权威源）")
    ap.add_argument("--np-file", dest="np_file", default=None,
                    help="分子清噪序列 JSON {年份: 亿}（港股 Non-IFRS / 手工扣非）")
    ap.add_argument("--fx", type=float, default=1.0,
                    help="分子分母币种换算（如 RMB 净利 / HKD IC，默认 1）")
    ap.add_argument("--xbrl-file", dest="xbrl_file", default=None,
                    help="美股: 离线 SEC companyfacts 原始 JSON")
    a = ap.parse_args()
    if not a.bundle and not a.xbrl_file:
        print('用法: roiic.py <bundle.json> [--mkt1 X] [--np-file F] [--fx R] [--xbrl-file F]'); sys.exit(1)

    if a.xbrl_file:
        years, np_s, ic_s, ccy, ic_src = load_xbrl(a.xbrl_file)
        np_lab = '归母净利(10-K)'
        wk_src = ic_src
    else:
        b = load_bundle(a.bundle)
        meta = b.get("meta") or {}
        market = normalize_market(meta.get("market"))
        spec = get_market_spec(market)
        ccy = meta.get("currency") or spec["default_currency"]
        profit_fields = spec["profit_fields"]
        profit_series = {f: fy(b, f) for f in profit_fields}
        nps = profit_series.get("parent_net_profit") or fy(b, "parent_net_profit")
        bal = {f: fy(b, f) for f in NWC_KEYS + FIXED_KEYS + CIP_KEYS + INTAN_KEYS}
        np_s, ic_s, np_lab, wk_src = {}, {}, None, '?'
        miss_all = set()
        for y in sorted(nps):
            lab, nv = None, None
            for pf in profit_fields:
                val = profit_series.get(pf, {}).get(y)
                if val is not None:
                    lab = '扣非归母' if pf == 'deduct_profit' else '归母净利'
                    nv = val / YI
                    break
            if nv is None: continue
            icv, missing, wk = ic_of({f: bal[f].get(y) for f in bal})
            if icv is None: continue
            np_s[str(y)], ic_s[str(y)] = nv, icv
            np_lab, wk_src = lab, wk
            miss_all |= set(missing)
        years = sorted(np_s)

    if np_file := a.np_file:
        with open(np_file, encoding='utf-8') as fh:
            override = json.load(fh)
        for y in list(np_s):
            if y in override: np_s[y] = float(override[y])
        np_lab = f'清噪序列({os.path.basename(np_file)})'

    unit = f'十亿 {ccy} (B$)' if a.xbrl_file else currency_unit_suffix(ccy)
    print(f'=== 3.6 增量资本回报记分卡 (ccy={ccy}, 分子口径={np_lab}, fx={a.fx}) ===')
    print(f'year | 净利({unit}) | IC({unit})')
    for y in years:
        print(f'{y} | {np_s[y]:8.1f} | {ic_s[y]:8.1f}')

    if len(years) < 6:
        print(f'档位: N/A（有效年度仅 {len(years)} 年 < 6 年门槛，跳过 ROIIC 记分卡）')
        sys.exit(0)
    if a.fx != 1.0:
        for y in ic_s: ic_s[y] *= a.fx
        print(f'（分母已 ×{a.fx} 币种对齐[推算]）')

    # ---- 护栏 ----
    ys = years
    np_avg = sum(np_s[y] for y in ys)/len(ys)
    ic_avg = sum(ic_s[y] for y in ys)/len(ys)
    volatile = [f'{ys[i+1]}({(np_s[ys[i+1]]/np_s[ys[i]]-1)*100:+.0f}%)' for i in range(len(ys)-1)
                if np_s[ys[i]] > 0 and abs(np_s[ys[i+1]]/np_s[ys[i]]-1) > 0.30]
    noisy = bool(volatile) and '扣非' not in (np_lab or '') and '清噪' not in (np_lab or '')

    # ---- 2年块序列（趋势诊断） ----
    print('\n--- ROIIC 2年块序列（趋势诊断） ---')
    valid = []
    for i in range(3, len(ys)):
        y = ys[i]
        d_np = (np_s[ys[i]] + np_s[ys[i-1]]) - (np_s[ys[i-2]] + np_s[ys[i-3]])
        d_ic = (ic_s[ys[i]] + ic_s[ys[i-1]])/2 - (ic_s[ys[i-2]] + ic_s[ys[i-3]])/2
        if d_ic <= 0:
            print(f'{y} | ΔIC≤0 ({d_ic:+.1f})')
            continue
        r = d_np/d_ic
        valid.append(r)
        print(f'{y} | ΔNP {d_np:+8.1f} | ΔIC {d_ic:+8.1f} | {r*100:6.1f}%')

    # ---- 记分卡 ----
    print('\n--- 记分卡 ---')
    dE = np_s[ys[-1]] - np_s[ys[0]]
    dIC = ic_s[ys[-1]] - ic_s[ys[0]]
    span = int(ys[-1]) - int(ys[0])

    # ---- 隐含存量 ROIC（2026-10-10 老板定稿补入：竞争力衰减早期信号） ----
    # 净利均值/IC均值，非财务定义的精确 ROIC（无期初期末平均、未剔超额现金），
    # 定位=3.3 ROE 的去杠杆参照+跨年趋势粗测；高现金/高长投公司偏低估（口径注已声明）
    if ic_avg > 0 and len(ys) >= 2:
        roic_imp = np_avg / ic_avg
        first_half = ys[:len(ys)//2]; second_half = ys[len(ys)//2:]
        ic_early = sum(ic_s[y] for y in first_half) / len(first_half)
        ic_late = sum(ic_s[y] for y in second_half) / len(second_half)
        if ic_early > 0 and ic_late > 0:
            roic_early = (sum(np_s[y] for y in first_half)/len(first_half)) / ic_early
            roic_late  = (sum(np_s[y] for y in second_half)/len(second_half)) / ic_late
            print('\n--- 隐含存量 ROIC（辅助参考，非精确财务口径） ---')
            print(f'  全窗: 净利均值{np_avg:,.0f} / IC均值{ic_avg:,.0f} = {roic_imp*100:.1f}%')
            print(f'  前半窗 {first_half[0]}-{first_half[-1]}: {roic_early*100:.1f}% → 后半窗 {second_half[0]}-{second_half[-1]}: {roic_late*100:.1f}%')
            if roic_late < roic_early * 0.8:
                print('  ⚠️ 后半窗回落>20%——存量回报衰减早期信号，联动 3.3 ROE 与 2.6 行业地位复核（高现金/高长投会低估本值，看趋势不看绝对水平）')
            elif roic_late > roic_early * 1.2:
                print('  后半窗抬升>20%——存量回报改善')
            else:
                print('  前后半窗基本持平')
            print('  （口径: 净利均值/IC均值，未做期初期末平均与超额现金剔除；精确 ROE 看 3.3，本行看趋势）')

    if ic_avg < np_avg:
        print(f'形态① 缩表返还: IC均值{ic_avg:,.0f} < 净利均值{np_avg:,.0f}（隐含存量ROIC>100%）')
        print(f'  ΔE({span}年) = {dE:+,.0f}{unit}')
        if dE > 0:
            grade = 'A+'
            print('  判档: **A+** —— 增长不耗账面资本，资本以分红回购返还股东（1992信判据的最高形态）')
            print('  回报主口径: 3.5 股东总账 MOIC/年化（gold_content），本表不算市场端')
        else:
            print('  ΔE≤0 → 档位看 3.5 股东总账: MOIC 年化≥10% → A-，否则 B')
            grade = 'A-/B(待3.5)'
    else:
        print(f'形态② 再投资: IC均值{ic_avg:,.0f} ≥ 净利均值{np_avg:,.0f}')
        acct = dE/dIC if dIC > 0 else None
        acct_s = f'{acct*100:.0f}%' if acct is not None else 'n/a(ΔIC≤0)'
        mkt_s = f'{a.mkt1}' if a.mkt1 is not None else '缺(取3.5)'
        print(f'  会计口径: ΔE/ΔIC = {dE:+,.0f}/{dIC:+,.0f} = {acct_s}（{span}年全窗）')
        print(f'  市场口径: 留存$1→市值 = {mkt_s}（gold_content 3.5 唯一权威源）')
        if noisy:
            grade = '⏸️'
            print(f'  🔴 分子噪声警告: 净利波动 {", ".join(volatile)} 且无扣非/清噪口径')
            print('  判档: ⏸️ 不定档——用 --np-file 传年报 Non-IFRS/扣非序列后重跑')
        elif acct is None:
            grade = '⏸️'
            print('  判档: ⏸️ 全窗 ΔIC≤0（分母退化），回报证据改看 3.5 股东总账')
        elif a.mkt1 is None:
            grade = ('A(半)' if acct > 0.15 else ('B(半)' if acct >= 0.08 else 'C(半)'))
            print(f'  判档: **{grade}** —— 市场口径缺失，定档须补 3.5 留存$1（--mkt1）')
        else:
            if a.mkt1 < 0.5: grade = 'D'
            elif acct > 0.15 and a.mkt1 >= 1: grade = 'A'
            elif acct < 0.08 and a.mkt1 < 0.8: grade = 'C'
            else: grade = 'B'
            print(f'  判档: **{grade}**  (A=会计>15%且市场≥1 / B=一过一个不过 / C=会计<8%且市场<0.8 / D=市场<0.5)')

    if len(valid) >= 2 and grade != 'A+':
        n = len(valid); half = max(1, n//2)
        early, late = sum(valid[:half])/half, sum(valid[half:])/(n-half)
        trend = '递增' if late > early*1.2 else ('递减' if late < early*0.8 else '持平')
        print(f'\n趋势: 序列{[f"{x*100:.0f}%" for x in valid]}')
        print(f'  前半均值 {early*100:.1f}% → 后半均值 {late*100:.1f}% ({trend})'
              + ('——⚠️高位递减触发 People 第六维两问核销' if trend == '递减' and late > 0.15 else ''))
    if not a.xbrl_file:
        print(f'口径注: NWC来源={wk_src}' + ('（含现金短债,Δ口径下大部分对消）' if str(wk_src).startswith('__') else ''))
    print('\n展示权重: A+→核心信号表正面档 / A→一行带过 / B→树干③表内注明短板侧 / C、D→核心信号表风险档+People第六维核销')

if __name__ == '__main__':
    main()
