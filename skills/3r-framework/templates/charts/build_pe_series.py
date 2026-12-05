#!/usr/bin/env python3
"""PE-TTM 月度序列生成器：读数据包 `market_series.pe_ttm` → [[date, pe], ...] 的 JSON 片段。

用法（路径相对本 skill 目录）：
    python3 templates/charts/build_pe_series.py <bundle.json> [--start 2016-01-01] [--end YYYY-MM-DD]
        [--merge <charts.json> --title "<论点式图题>"]

输出（stdout JSON）：
    {"symbol": "...", "rows": [["2026-10-31", 17.2], ...],
     "stats": {"current": 17.2, "percentile": 6.9, "median": 24.1, "q25": ..., "q10": ..., "samples": N}}

数据源：数据包（../invest-shared/data-bundle.md）的 market_series.pe_ttm——任意频率（日/周/月）都按月取末点 = 月末 PE；
分位 = 序列中 ≤ 当前值的月份占比。序列缺失时退出并提示：按 data-requirements.md 要求备齐 pe_ttm ≥ 60 点。
本脚本只负责取数与计算，不画图；画图交给 render_charts.py 的 pe 图型。依赖：标准库 + numpy。
"""
import argparse
import datetime
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "scripts"))
from _common import load_bundle, market_series  # noqa: E402

import numpy as np  # noqa: E402


def monthly_pe(bundle, start=None, end=None):
    """market_series.pe_ttm → [[月末日期, pe], ...] 升序"""
    monthly = {}
    for d, v in market_series(bundle, "pe_ttm"):
        if v is not None and (start is None or d >= start) and (end is None or d <= end):
            monthly[d[:7]] = (d, v)
    return [[d, round(float(v), 2)] for d, v in (monthly[ym] for ym in sorted(monthly))]


def pe_method_lines(bundle):
    """PE 口径行（契约 §4c）：`PE口径=<method>`；非 contract（含未标注）再加一行不可直接比较。

    stdout 只出 JSON（下游 json.loads），所以口径行走 stderr；method 同时进 stats.pe_method。
    """
    method = ((bundle.get("market_series") or {}).get("pe_ttm") or {}).get("method")
    label = method if method else "未标注"
    lines = [f"PE口径={label}"]
    if method != "contract":
        lines.append(f"PE口径={label}：与契约口径（close × 期末已发行股本 ÷ TTM 归母）不可直接比较，"
                     f"图表与报告引用前须写明口径（契约 §4c）")
    return method, lines


def main() -> None:
    ap = argparse.ArgumentParser(description="PE-TTM 月度序列（吃数据包 market_series.pe_ttm）")
    ap.add_argument("bundle", help="数据包 bundle.json")
    ap.add_argument("--start", default=None, help="起始日期 YYYY-MM-DD（默认不限）")
    ap.add_argument("--end", default=None, help="截止日期 YYYY-MM-DD（默认不限）")
    ap.add_argument("--merge", help="把 PE 图规格直接写进指定 charts.json（替换已有的 pe 图）")
    ap.add_argument("--title", default="PE-TTM 十年序列与分位", help="PE 图的论点式图题")
    args = ap.parse_args()

    bundle = load_bundle(args.bundle)
    rows = monthly_pe(bundle, args.start, args.end)
    if len(rows) < 2:
        sys.exit("market_series.pe_ttm 缺失或不足 2 个月（data-requirements.md 要求 ≥60 点；由备包方按 close × 股本 ÷ TTM 归母备好）")
    method, method_lines = pe_method_lines(bundle)
    for line in method_lines:
        print(line, file=sys.stderr)

    pes = [r[1] for r in rows]
    cur = pes[-1]
    pct = sum(1 for p in pes if p <= cur) / len(pes) * 100
    med, q25, q10 = (round(float(x), 2) for x in np.percentile(pes, [50, 25, 10]))

    pe_spec = {
        "file": "chart_pe.png",
        "kind": "pe",
        "x_type": "date",
        "figsize": [8.6, 4.1],
        "title": args.title,
        "y_label": "PE-TTM（倍）",
        "line_color": "blue",
        "series": [{"values": rows}],
        "ref_lines": [
            {"y": med, "label": f"十年中位数 {med}", "color": "gray"},
            {"y": q10, "label": "最低 10% 分位线", "color": "red", "style": ":"},
        ],
        "current": {"label": f"当前 {cur}（{pct:.0f}% 分位）", "offset": [-140, 16]},
    }

    if args.merge:
        p = Path(args.merge).expanduser().resolve()
        cfg = json.loads(p.read_text(encoding="utf-8"))
        cfg["charts"] = [c for c in cfg.get("charts", []) if c.get("kind") != "pe"] + [pe_spec]
        p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已把 pe 图规格写进 {p}", file=sys.stderr)

    print(json.dumps({
        "symbol": (bundle.get("meta") or {}).get("code"),
        "rows": rows,
        "stats": {"current": cur, "percentile": round(pct, 1),
                  "median": med, "q25": q25, "q10": q10, "samples": len(pes),
                  "pe_method": method},
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
