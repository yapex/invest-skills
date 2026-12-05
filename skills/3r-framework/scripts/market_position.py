#!/usr/bin/env python
"""market_position.py — 3R 2.6 行业地位时序计算器（自家 + 同行各一个数据包 + L2 文件传入）

用法（路径相对本 skill 目录）：
  python3 scripts/market_position.py <自家 bundle.json> --peers <同行1.json>,<同行2.json> [--years 10] \
      [--names 茅台,五粮液,老窖,汾酒,洋河] [--l2-file l2.json]

- L1：自家 + 上市同行各自的数据包（归母口径，meta.currency 原币种）→ 双份额序列
- 鱼塘必须先定义：对手集由 --peers 显式给出（坑点28①）；同行数据包是随包材料（data-requirements.md §二）
- 单调性校验（坑位#11 精化 2026-09-10）：
  * Q4营收<0 = 年报与三季报口径冲突 → [冲突待核] 该行剔除；
    若经双源/外部证据确认为追溯重述（RESTATED 表），年报（原文真相）优先纳入并标注
  * Q4净利<0 = 真实亏损可保留（深度调整期正常），仅标注
- L2：--l2-file JSON [{"indicator":"revenue","year":"2024","value":数字(原单位),
    "source":"机构名","scope":"口径"}] —— 同指标同年份 ≥2 独立信源且相对差<20% → 采信均值；
    单源=[单源参考]不进判卷；差大=[冲突待核]给区间（坑点28②）
- 追溯重述登记：`--restated-file <json>`（随包材料；缺省用内置 data/restated.json 知识库）
- 输出末尾 trend 行仅描述数据，判卷（✅/⚠️/❌）由 agent 按 SKILL.md 2.6 锚点给
"""
import argparse
import json
import sys
from pathlib import Path

from _common import YI, at, load_bundle
from bundle_io import period_key
from _common import currency_unit_suffix, get_market_spec, normalize_market

# 经双源/外部证据（年报原文+多家媒体）确认的追溯重述：年报口径为准，不再当冲突剔除
# 外置数据：data/restated.json，key "code|year" → 说明（1031 零实例铁律：案例特例禁焊在 py 里）
RESTATED_PATH = Path(__file__).resolve().parent / "data" / "restated.json"
REV_KEYS = ["total_revenue", "operating_revenue"]   # A 股营业总收入优先 | 港美股只有营业收入
NP_KEYS = ["parent_net_profit"]


def _load_restated(path: Path = RESTATED_PATH) -> dict:
    try:
        return {tuple(k.split("|", 1)): v for k, v in json.load(open(path, encoding="utf-8")).items()}
    except FileNotFoundError:
        return {}


RESTATED = _load_restated()


def _is_restated(code: str, year: str) -> bool:
    bare = code[2:] if code[:2] in ("sh", "sz", "bj") else code
    return (code, year) in RESTATED or (bare, year) in RESTATED


def _restated_note(code: str, year: str) -> str:
    bare = code[2:] if code[:2] in ("sh", "sz", "bj") else code
    return RESTATED.get((code, year)) or RESTATED.get((bare, year), "")


def _val(b, keys, period):
    for k in keys:
        v = at(b, k, period)
        if v is not None:
            return v
    return None


def fetch_income(path: str, years: int) -> dict:
    """读同行数据包 → {"YYYY-12-31": (rev, np), "YYYY-09-30": (rev, np)}（年报 + 三季报累计行）"""
    b = load_bundle(path)
    if not (b.get("fields") or {}):
        raise RuntimeError(f"{path}: 数据包无 fields")
    meta = b.get("meta") or {}
    rev_keys = get_market_spec(normalize_market(meta.get("market")))["revenue_fields"]
    out = {}
    for y in range(2000, 2100):
        fy, q3 = period_key(y, "FY"), period_key(y, "Q3")
        rev, np_ = _val(b, rev_keys, fy), _val(b, NP_KEYS, fy)
        if rev is not None and np_ is not None:
            out[f"{y}-12-31"] = (rev, np_)
        rev, np_ = _val(b, rev_keys, q3), _val(b, NP_KEYS, q3)
        if rev is not None and np_ is not None:
            out[f"{y}-09-30"] = (rev, np_)
    return out


def annual_series(rows: dict, code: str):
    """年报行提取 + 单调性/重述校验 → ({year: (rev, np)}, [warnings])"""
    series, warnings = {}, []
    for d in sorted(rows):
        if not d.endswith("-12-31"):
            continue
        year = d[:4]
        rev, np_ = rows[d]
        q3 = rows.get(f"{year}-09-30")
        if q3:
            q3_rev, q3_np = q3
            q4_rev, q4_np = rev - q3_rev, np_ - q3_np
            if _is_restated(code, year):
                warnings.append(f"{year} {_restated_note(code, year)}")
            elif q4_rev < 0:
                warnings.append(
                    f"{year}年报Q4营收为负({q4_rev/1e8:.0f}亿)，年报与三季报口径冲突"
                    f"[冲突待核] → 该年剔除（坑位#11）")
                continue
            if q4_np < 0 and not _is_restated(code, year):
                warnings.append(f"{year}Q4净利亏损{q4_np/1e8:.0f}亿（真实亏损，保留该行）")
        series[year] = (rev, np_)
    return series, warnings


def load_l2(path: str):
    """L2 第三方份额/总量数据 → {(indicator, year): {status, value/range, sources}}"""
    with open(path, encoding="utf-8") as f:
        entries = json.load(f)
    grouped = {}
    for e in entries:
        grouped.setdefault((e["indicator"], str(e["year"])), []).append(e)
    result = {}
    for (ind, year), items in grouped.items():
        vals = [float(x["value"]) for x in items]
        srcs = [f"{x.get('source','?')}({x.get('scope','?')},{year})" for x in items]
        if len(set(srcs)) >= 2:
            spread = abs(max(vals) - min(vals)) / max(abs(min(vals)), 1e-9) * 100
            if spread < 20:
                result[(ind, year)] = {"status": "采信", "value": sum(vals)/len(vals),
                                       "detail": f"双源差{spread:.1f}%: {'; '.join(srcs)}"}
            else:
                result[(ind, year)] = {"status": "冲突待核", "value": None,
                                       "detail": f"双源差{spread:.0f}%→区间[{min(vals):.4g},{max(vals):.4g}]: {'; '.join(srcs)}"}
        else:
            result[(ind, year)] = {"status": "单源参考", "value": vals[0],
                                   "detail": srcs[0] + "（不进判卷表，坑点28②）"}
    return result


def main():
    ap = argparse.ArgumentParser(description="3R 2.6 行业地位时序（吃数据包）")
    ap.add_argument("bundle", help="自家数据包 bundle.json")
    ap.add_argument("--peers", required=True, help="同行数据包路径，逗号分隔，如 peer1.json,peer2.json")
    ap.add_argument("--years", type=int, default=10)
    ap.add_argument("--names", default="", help="与 自家+peers 顺序一致的中文名，逗号分隔")
    ap.add_argument("--l2-file", default=None, help="L2 第三方数据 JSON")
    ap.add_argument("--restated-file", dest="restated_file", default=None,
                    help="追溯重述登记 JSON（随包材料；缺省用内置 data/restated.json）")
    args = ap.parse_args()

    if args.restated_file:
        global RESTATED
        RESTATED = _load_restated(Path(args.restated_file).expanduser())

    paths = [args.bundle] + [p.strip() for p in args.peers.split(",") if p.strip()]
    names = [n.strip() for n in args.names.split(",")] if args.names else paths
    bundles = [load_bundle(p) for p in paths]
    codes = [str((b.get("meta") or {}).get("code") or Path(p).stem) for b, p in zip(bundles, paths)]
    label = dict(zip(codes, names))
    self_code = codes[0]

    all_series, all_warnings = {}, []
    for c, b, p in zip(codes, bundles, paths):
        rows = fetch_income(p, args.years)
        if not rows:
            sys.exit(f"{p}: 数据包里没有 营收/归母净利 的 FY 或 Q3 读数（检查 data-requirements.md 必需字段）")
        s, w = annual_series(rows, c)
        all_series[c] = s
        all_warnings += [(label[c], x) for x in w]

    print("⚠️ 数据质量标注：")
    for who, w in all_warnings:
        print(f"  - {who} {w}")
    print()

    common = sorted({y for s in all_series.values() for y in s})
    common = [y for y in common if all(y in all_series[c] for c in codes)][-args.years:]
    if len(common) < 5:
        sys.exit("共同年份不足 5 年，检查对手集数据覆盖")

    print(f"鱼塘定义：{label[self_code]} + 对手集 {'/'.join(label[p] for p in codes[1:])}"
          f"（L1 财报口径，归母/营收，共同窗 {common[0]}-{common[-1]}）")
    print("注：份额=占鱼塘内各家合计比例，非全行业绝对份额（绝对份额需 L2）\n")

    # 双份额序列（自家 vs 对手合计）
    self_ccy = ((bundles[0].get("meta") or {}).get("currency")) or "CNY"
    unit = currency_unit_suffix(self_ccy)
    print("=== 双份额序列 ===")
    print(f"年份   自家净利({unit})  对手合计({unit})  利润份额   自家营收({unit})  营收份额")
    for y in common:
        np_s = {c: all_series[c][y][1] for c in codes}
        rev_s = {c: all_series[c][y][0] for c in codes}
        me_np, ot_np = np_s[self_code], sum(v for k, v in np_s.items() if k != self_code)
        me_rev, ot_rev = rev_s[self_code], sum(v for k, v in rev_s.items() if k != self_code)
        print(f"{y}  {me_np/YI:>10.0f}  {ot_np/YI:>10.0f}  {me_np/(me_np+ot_np)*100:>7.1f}%  "
              f"{me_rev/YI:>10.0f}  {me_rev/(me_rev+ot_rev)*100:>7.1f}%")

    # 前后半趋势
    n = len(common)
    h1, h2 = common[:n//2], common[n//2:]

    def avg(yrs):
        me_n = sum(all_series[self_code][y][1] for y in yrs)
        ot_n = sum(all_series[c][y][1] for y in yrs for c in codes if c != self_code)
        me_r = sum(all_series[self_code][y][0] for y in yrs)
        ot_r = sum(all_series[c][y][0] for y in yrs for c in codes if c != self_code)
        return me_n/(me_n+ot_n)*100, me_r/(me_r+ot_r)*100

    p1, r1 = avg(h1)
    p2, r2 = avg(h2)
    print(f"\n前半 {h1[0]}-{h1[-1]}: 利润份额 {p1:.1f}% / 营收份额 {r1:.1f}%")
    print(f"后半 {h2[0]}-{h2[-1]}: 利润份额 {p2:.1f}% / 营收份额 {r2:.1f}%")
    print(f"trend: 利润份额 {p2-p1:+.1f}pp / 营收份额 {r2-r1:+.1f}pp"
          f"（趋势仅供参考，判卷按 SKILL.md 2.6 锚点；末年若有重述标注，判卷窗止于重述前一年）")

    # L2
    if args.l2_file:
        print("\n=== L2 第三方数据（绝对份额参考） ===")
        for (ind, year), v in sorted(load_l2(args.l2_file).items()):
            val = f"{v['value']:.4g}" if v["value"] is not None else v["detail"].split("→")[0]
            print(f"  [{v['status']}] {ind} {year}: {val}  {v['detail']}")


if __name__ == "__main__":
    main()
