#!/usr/bin/env python3
"""跨 skill 需求单差集：按 A 单备的包，过 B 单还缺什么（纯标准库，Python 3.10 兼容）。

用法:
    python3 scripts/requirements_diff.py <bundle.json> --src <A 的 data-requirements.md> --dst <B 的 data-requirements.md>
        [--strict]   # B 单里有 blocking 级缺口时 exit 1（默认只报告，exit 0）

背景：四个 invest skill 各有一份 data-requirements.md，两份单子**不互为子集**——
生产者按 A 备料、消费者按 B 校验，就会在 B 的闸门处被挡下（2026-12-02 茅台案：
按拆解单备的包喂 risk-scan 判 10 ERROR）。本工具只做一件事：把「差在哪」算出来，
让跨 skill 复用从一开始就可判断，而不是到运行期才知道。

判定口径与 validate_bundle.py 同源（复用其 load_requirements / 市场过滤 / any_of / min_periods），
不另写一套：
- 市场过滤：需求条目声明了 markets 且不含包的 meta.market → 该条不适用；
- any_of：组内任一字段备齐 min_periods 即算备齐；
- min_periods：该字段有值（非 null）的期数不足阈值 → 记「期数不足」。
"""
import argparse
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from validate_bundle import load_requirements  # noqa: E402


def _period_count(bundle, field):
    blk = (bundle.get("fields") or {}).get(field) or {}
    values = blk.get("values") or {}
    return sum(1 for v in values.values() if isinstance(v, dict) and v.get("value") is not None)


def _applicable(item, market):
    markets = item.get("markets")
    return not markets or market in markets


def _shortfall(bundle, item):
    """该需求条目在本包上的缺口描述；None = 已备齐。"""
    market = str((bundle.get("meta") or {}).get("market") or "cn").lower()
    if not _applicable(item, market):
        return None
    need = int(item.get("min_periods") or 1)
    if "any_of" in item:
        best = max((_period_count(bundle, f) for f in item["any_of"]), default=0)
        if best >= need:
            return None
        return f"{'/'.join(item['any_of'])}：期数 {best} < {need}"
    field = item.get("field")
    if not field:
        return None
    have = _period_count(bundle, field)
    if have >= need:
        return None
    sev = item.get("severity", "blocking")
    return f"{field}（{sev}）：期数 {have} < {need}"


def _declared_files(bundle, requirements):
    """该需求单在本包上「要求整字段存在」的字段名集合（any_of 融入组名，供差集说明用）。"""
    market = str((bundle.get("meta") or {}).get("market") or "cn").lower()
    names = set()
    for item in requirements.get("required") or []:
        if not _applicable(item, market):
            continue
        if "any_of" in item:
            names.add("+".join(item["any_of"]))
        elif item.get("field"):
            names.add(item["field"])
    return names


def main():
    ap = argparse.ArgumentParser(description="按 A 单备的包过 B 单还缺什么")
    ap.add_argument("bundle", help="数据包 bundle.json")
    ap.add_argument("--src", required=True, help="生产者遵循的需求单（A）")
    ap.add_argument("--dst", required=True, help="消费者校验的需求单（B）")
    ap.add_argument("--strict", action="store_true", help="B 单存在 blocking 级缺口时 exit 1")
    args = ap.parse_args()

    bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
    src = load_requirements(args.src)
    dst = load_requirements(args.dst)
    market = str((bundle.get("meta") or {}).get("market") or "cn").lower()

    src_names = _declared_files(bundle, src)
    shortfalls, blocking, only_in_dst = [], 0, []
    for item in dst.get("required") or []:
        gap = _shortfall(bundle, item)
        if not gap:
            continue
        shortfalls.append(gap)
        if item.get("severity", "blocking") == "blocking":
            blocking += 1
        names = {"+".join(item["any_of"])} if "any_of" in item else {item.get("field")}
        if names and not (names & src_names):
            only_in_dst.extend(sorted(n for n in names if n))

    print(f"包：{args.bundle}（market={market}）")
    print(f"A 单（{Path(args.src).name}）要求 {len(src_names)} 项；B 单（{Path(args.dst).name}）缺口 {len(shortfalls)} 项，其中 blocking {blocking} 项")
    if shortfalls:
        print("\nB 单缺口：")
        for gap in shortfalls:
            print(f"  - {gap}")
    if only_in_dst:
        print("\nA 单根本没要求、B 单要的（按 A 备料必然踩空）：")
        print("  " + "、".join(sorted(set(only_in_dst))))
    if not shortfalls:
        print("\n结论：本包同时满足两份需求单。")
    else:
        print(f"\n结论：本包不满足 B 单（{len(shortfalls)} 项）。要么补字段，要么让 B 单消费方按上表预检后降级。")
    if args.strict and blocking:
        sys.exit(1)


if __name__ == "__main__":
    main()
