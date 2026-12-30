#!/usr/bin/env python3
"""估值分位计算器——从数据包 `market_series` 或 case 的 charts.json 读任意序列，算当前值的历史分位（1031 老板定：取数/校验第一遍就写 scripts/，禁临时探针）。

用法（路径相对本 skill 目录）：
    python3 scripts/pe_percentile.py <bundle.json> [--metric pe_ttm] [--at <值>]
    python3 scripts/pe_percentile.py cases/<名字>/charts.json chart_pe.png [--series N] [--at <值>]
    --at 指定目标值（默认取序列最后一个值=当前值）

输出：样本数、当前值、分位（≤当前值的月份占比）、中位数、10/90 分位、极值。
口径：分位 = 序列中 ≤ 当前值的样本占比（月频序列即「比现在便宜的月份占比」）。
数据包模式按月取末点（月末值）再算分位；数据包须含 market_series.<metric>（data-requirements.md 声明 pe_ttm）。

契约 §4c/§4b（C10）：
- **PE 口径必须显式**：`market_series.pe_ttm.method` 为 `contract` / `price_over_ttm_eps` / `adjusted`。
  非 `contract` 时本脚本输出 `PE口径=<method>`，并把能算出来的契约口径值并列（两者都算得时才并列），
  免得报告里出现三个都自称 PE(TTM) 的数而读者不知道看的是哪个。
- **null 点不参与分位**：分位只统计非 null 点（按月取末点后），并打印 `有效点数 / 总点数`；
  null 的成因（如上年同期累计不可得）由组包方写进 issues，本脚本不猜。
- 逐点 TTM 的正确性（每个点只用该点已披露的报告期）在组包侧保证，脚本吃到的是成品序列。
"""
import argparse
import datetime
import json
import statistics
import sys
from pathlib import Path

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from _val_common import (  # noqa: E402
    canonical_period,
    load_bundle,
    market_series,
    metric_currency,
    period_key,
    period_parts,
    series,
)

PE_METHODS = {
    "contract": "契约口径：close × 期末已发行股本 ÷ TTM 归母",
    "price_over_ttm_eps": "非契约口径：close ÷ TTM EPS（股本口径与契约不同，见该 metric 的 note）",
    "adjusted": "非契约口径：剔一次性后的 EPS/净利（剔了什么见该 metric 的 note）",
}


def percentile(values, target):
    below = sum(1 for v in values if v <= target)
    return below / len(values) * 100.0


def monthly_points(bundle, metric):
    """market_series.<metric> → ([(月末日期, 值)] 升序, 点数统计)。

    按月取最后一个**非 null** 点；统计里的 `total` / `null` 是原始序列点数（含 null），
    供输出 `有效点数 / 总点数`（契约 §4c：null 点不参与分位）。
    """
    raw = list(market_series(bundle, metric))
    monthly = {}
    for d, v in raw:
        if v is not None:
            monthly[d[:7]] = (d, v)
    pts = [monthly[ym] for ym in sorted(monthly)]
    stats = {"total": len(raw), "null": sum(1 for _, v in raw if v is None), "monthly": len(pts)}
    return pts, stats


def _field_at(bundle, name, period):
    """某字段某期取值（已换算成基本单位）；无该期 / null → None。两种键写法都认。"""
    return dict(series(bundle, name)).get(canonical_period(period) or period) if period else None


def _last_close(bundle):
    """as_of 收盘：market_series.close 最后一个非 null 点 > fields.close@data_through。"""
    pts = [(d, v) for d, v in market_series(bundle, "close") if v is not None]
    if pts:
        return pts[-1]
    through = (bundle.get("meta") or {}).get("data_through")
    v = _field_at(bundle, "close", through)
    return (through, v) if v is not None else (None, None)


def _ttm_parent_profit(bundle):
    """按 `meta.data_through` 拼 TTM 归母（契约 §4c）：本期累计 + 上年 FY − 上年同期累计。

    返回 (值, 说明) 或 (None, 缺什么)。`FY`/`H2`/`Q4` 期末直接取全年的那个键。
    期间键按财年键归一（契约 §3 C14）：`FY2026Q3` 的上年同期是 `FY2025Q3`。
    """
    through = (bundle.get("meta") or {}).get("data_through")
    if not through:
        return None, "meta.data_through 缺失"
    cur = _field_at(bundle, "parent_net_profit", through)
    if cur is None:
        return None, f"缺 parent_net_profit@{canonical_period(through) or through}"
    parts = period_parts(through)
    if not parts:
        return None, f"meta.data_through 不是期间键（{through!r}）"
    year, suffix, _ = parts
    label = canonical_period(through)
    if suffix in ("FY", "H2", "Q4"):
        return cur, f"{label} 全年"
    prev_fy = next(((_field_at(bundle, "parent_net_profit", period_key(year - 1, s)),
                     period_key(year - 1, s)) for s in ("FY", "H2", "Q4")
                    if _field_at(bundle, "parent_net_profit", period_key(year - 1, s)) is not None),
                   (None, None))[0]
    prev_same = _field_at(bundle, "parent_net_profit", period_key(year - 1, suffix))
    if prev_fy is None:
        return None, f"缺 {period_key(year - 1, 'FY')} 归母（TTM 起点不可得）"
    if prev_same is None:
        return None, f"缺 {period_key(year - 1, suffix)} 归母（上年同期累计不可得）"
    return (cur + prev_fy - prev_same,
            f"{label} + {period_key(year - 1, 'FY')} − {period_key(year - 1, suffix)}")


def contract_pe(bundle):
    """按契约 §4c 复算 as_of 口径的 PE：close × 期末已发行股本 ÷ TTM 归母。

    返回 (值, 说明)；算不出来返回 (None, 原因)——跨币种时包内没有汇率字段，只能报不可算。
    """
    meta = bundle.get("meta") or {}
    pe_entry = (bundle.get("market_series") or {}).get("pe_ttm") or {}
    close_entry = (bundle.get("market_series") or {}).get("close") or {}
    ccy = metric_currency(meta, pe_entry)
    if ccy and meta.get("currency") and ccy != meta.get("currency"):
        return None, f"行情币种 {ccy} ≠ 报表币种 {meta['currency']}，包内无汇率，无法复算契约口径"
    if metric_currency(meta, close_entry) not in (None, metric_currency(meta, pe_entry)):
        return None, "close 与 pe_ttm 的计价币种不一致，无法复算契约口径"
    through = meta.get("data_through")
    d, close = _last_close(bundle)
    if close is None:
        return None, "缺 close（market_series.close 与 fields.close 都无值）"
    shares = _field_at(bundle, "total_shares", through)
    if shares is None:
        return None, f"缺 total_shares@{through}（契约口径要期末已发行股本，不用加权平均）"
    ttm, why = _ttm_parent_profit(bundle)
    if ttm is None:
        return None, why
    if ttm <= 0:
        return None, f"TTM 归母 ≤ 0（{ttm:g}），PE 无意义"
    if not shares > 0:
        return None, f"total_shares@{through} ≤ 0"
    return close * shares / ttm, f"close {close:g}@{d} × 股本 {shares / 1e6:.0f} 百万股 ÷ TTM 归母 {ttm / 1e6:.0f} 百万"


def _pct_change(a, b):
    return (a - b) / b * 100.0 if b else float("nan")


def report(label, points, at=None, stats=None, method=None, contract=None, as_of=None):
    vals = [float(v) for _, v in points]
    if not vals:
        sys.exit(f"{label}: 序列为空")
    cur = at if at is not None else vals[-1]
    srt = sorted(vals)
    n = len(vals)
    print(f"序列: {label}  n={n}  首值 {vals[0]:.2f} ({points[0][0]})  末值 {vals[-1]:.2f} ({points[-1][0]})")
    print(f"当前值 {cur:.2f}  分位 {percentile(vals, cur):.1f}%  中位数 {statistics.median(vals):.2f}")
    print(f"10% 分位 {srt[int(0.10 * n)]:.2f}  90% 分位 {srt[int(0.90 * n)]:.2f}  最小 {min(vals):.2f}  最大 {max(vals):.2f}")
    if as_of and isinstance(points[-1][0], str) and len(points[-1][0]) >= 10 and len(str(as_of)) >= 10:
        try:
            d_last = datetime.date.fromisoformat(points[-1][0][:10])
            d_as_of = datetime.date.fromisoformat(str(as_of)[:10])
            lag = (d_as_of - d_last).days
            if lag > 10:
                print(
                    f"⚠️ [STALE] pe_ttm 末值日期 {points[-1][0]} 落后于 meta.as_of ({as_of}) {lag} 天"
                    f"（近端可能缺同比基期），请回 L1 核对最新 PE"
                )
        except ValueError:
            pass
    if n < 60:
        print(f"⚠️ 样本窗不足：仅 {n} 个月度点（<60 月 / 5 年，非完整 10 年窗），分位仅供参考")
    if stats:
        valid = stats["total"] - stats["null"]
        print(f"点数 有效 {valid} / 总 {stats['total']}"
              f"（null {stats['null']}；月度取末点后参与分位 {stats['monthly']} 点）")
    if method:
        print(f"PE口径={method}（{PE_METHODS.get(method, '未在契约枚举内：' + str(method))}）")
        if method != "contract":
            pe, why = contract if contract is not None else (None, "未计算")
            if pe is None:
                print(f"契约口径对照: 不可算（{why}）")
            else:
                print(f"契约口径对照（close × 期末已发行股本 ÷ TTM 归母）= {pe:.2f}"
                      f"  Δ {_pct_change(pe, cur):+.1f}%（相对当前 PE 口径值）")
    return {"n": n, "current": cur, "percentile": percentile(vals, cur), "median": statistics.median(vals),
            "method": method, "points_total": (stats or {}).get("total"), "points_null": (stats or {}).get("null")}


def main():
    ap = argparse.ArgumentParser(description="估值分位（吃数据包 market_series 或 charts.json）")
    ap.add_argument("path", help="数据包 bundle.json，或 charts.json")
    ap.add_argument("chart_file", nargs="?", default=None, help="charts.json 里 charts[].file 名，如 chart_pe.png（charts 模式）")
    ap.add_argument("--metric", default="pe_ttm", help="数据包模式下读 market_series.<metric>（默认 pe_ttm）")
    ap.add_argument("--series", type=int, default=0, help="charts 模式：取第几个 series（默认 0）")
    ap.add_argument("--at", type=float, default=None, help="目标值（默认=序列末值）")
    a = ap.parse_args()

    if a.chart_file is None:
        bundle = load_bundle(a.path)
        pts, stats = monthly_points(bundle, a.metric)
        entry = (bundle.get("market_series") or {}).get(a.metric) or {}
        method = entry.get("method") if a.metric == "pe_ttm" else None
        label = f"{(bundle.get('meta') or {}).get('code') or Path(a.path).stem} market_series.{a.metric}（月度）"
        report(label, pts, a.at, stats=stats, method=method,
               contract=contract_pe(bundle) if method and method != "contract" else None,
               as_of=(bundle.get("meta") or {}).get("as_of"))
        return

    with open(a.path, encoding="utf-8") as fh:
        d = json.load(fh)
    chart = next((c for c in d["charts"] if c["file"] == a.chart_file), None)
    if chart is None:
        sys.exit(f"charts.json 里没有 {a.chart_file}；现有: {[c['file'] for c in d['charts']]}")
    pts = [(d_, float(v)) for d_, v in chart["series"][a.series]["values"]]
    report(f"{chart['file']} series#{a.series}", pts, a.at)


if __name__ == "__main__":
    main()
