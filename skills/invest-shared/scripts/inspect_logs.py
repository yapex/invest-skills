#!/usr/bin/env python3
"""Read-only inspector CLI for unified JSONL event logs (pure stdlib, Python 3.10+).

Subcommands:
    tail <path_or_dir> [--run <run_id>] [--level INFO|WARN|ERROR] [--layer <layer>] [--json]
    failures <path_or_dir> [--since <Nd|Nh|Nm>] [--limit 50] [--json]
    diff <file_a> <file_b> [--json]
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional, Sequence

LEVEL_RANK = {"DEBUG": 10, "INFO": 20, "WARN": 30, "WARNING": 30, "ERROR": 40}
LOG_FILE_NAMES = frozenset({"events.jsonl", "ai_desk.jsonl"})
SINCE_RE = re.compile(r"^(\d+)\s*([dhm])$", re.I)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def _parse_ts(raw: Any) -> Optional[datetime]:
    s = str(raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


def _parse_since(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    m = SINCE_RE.match(raw.strip())
    if not m:
        raise ValueError(f"非法 --since 格式 {raw!r}，示例：7d / 24h / 30m")
    amount = int(m.group(1))
    unit = m.group(2).lower()
    delta = {"d": timedelta(days=amount), "h": timedelta(hours=amount), "m": timedelta(minutes=amount)}[unit]
    return datetime.now().astimezone() - delta


def _discover_log_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    if not target.is_dir():
        return []
    found: list[Path] = []
    for p in sorted(target.rglob("*.jsonl")):
        if p.name in LOG_FILE_NAMES or p.name.endswith("_events.jsonl"):
            found.append(p)
    return found


def _resolve_tail_file(target: Path, run_id: Optional[str]) -> Optional[Path]:
    if target.is_file():
        return target
    if not target.is_dir():
        return None
    if run_id:
        direct_candidates = [
            target / run_id / "events.jsonl",
            target / run_id / "logs" / "events.jsonl",
            target / f"{run_id}_events.jsonl",
        ]
        for cand in direct_candidates:
            if cand.is_file():
                return cand
        for p in _discover_log_files(target):
            if run_id in str(p):
                return p
            for row in _read_jsonl(p)[:5]:
                if str(row.get("run_id") or "") == run_id:
                    return p
        return None
    candidates = _discover_log_files(target)
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def _compact_kv(obj: Any, max_len: int = 120) -> str:
    if not isinstance(obj, dict) or not obj:
        return ""
    text = " ".join(f"{k}={v}" for k, v in obj.items() if v not in ("", None, {}, []))
    return (text[: max_len - 1] + "…") if len(text) > max_len else text


def cmd_tail(args: argparse.Namespace) -> int:
    target = Path(args.path).expanduser().resolve()
    log_path = _resolve_tail_file(target, args.run)
    if log_path is None:
        msg = {"ok": False, "error": f"未找到匹配日志文件：{target}" + (f" (run={args.run})" if args.run else "")}
        print(json.dumps(msg, ensure_ascii=False) if args.json else msg["error"])
        return 1

    rows = _read_jsonl(log_path)
    min_rank = LEVEL_RANK.get(str(args.level).upper(), 0) if args.level else 0
    layer_filter = str(args.layer or "").strip().lower()
    run_filter = str(args.run or "").strip()

    filtered: list[dict[str, Any]] = []
    for r in rows:
        if run_filter and str(r.get("run_id") or "") != run_filter:
            continue
        lvl = str(r.get("level") or "INFO").upper()
        if min_rank and LEVEL_RANK.get(lvl, 20) < min_rank:
            continue
        if layer_filter and str(r.get("layer") or "").lower() != layer_filter:
            continue
        filtered.append(r)

    warn_cnt = sum(1 for r in filtered if str(r.get("level") or "").upper() in ("WARN", "WARNING"))
    err_cnt = sum(1 for r in filtered if str(r.get("level") or "").upper() == "ERROR" or r.get("status") == "fail")
    reasons = sorted({str(r.get("reason_code") or "") for r in filtered if r.get("reason_code")})
    ts_vals = [dt for r in filtered if (dt := _parse_ts(r.get("ts"))) is not None]
    span_ms = round((max(ts_vals) - min(ts_vals)).total_seconds() * 1000.0, 1) if len(ts_vals) >= 2 else None

    summary = {
        "log_file": str(log_path),
        "total_events": len(filtered),
        "warn_count": warn_cnt,
        "error_count": err_cnt,
        "reason_codes": reasons,
        "span_ms": span_ms,
    }
    if args.json:
        print(json.dumps({"summary": summary, "events": filtered}, ensure_ascii=False, indent=2))
        return 0

    print(f"# tail {log_path} (events={len(filtered)})")
    for r in filtered:
        ts_short = str(r.get("ts") or "")[11:23] or str(r.get("ts") or "")
        lvl = str(r.get("level") or "INFO").upper()
        comp = f"{r.get('layer') or '-'}/{r.get('component') or '-'}"
        evt = str(r.get("event") or "-")
        st = str(r.get("status") or "-")
        dur = f"{r['duration_ms']:.1f}ms" if isinstance(r.get("duration_ms"), (int, float)) else "-"
        rc = str(r.get("reason_code") or "")
        rc_s = f" [{rc}]" if rc else ""
        extra = " ".join(x for x in (_compact_kv(r.get("metrics"), 60), _compact_kv(r.get("detail"), 90)) if x)
        extra_s = f" | {extra}" if extra else ""
        print(f"{ts_short} {lvl:<5} {comp:<36} {evt:<22} {st:<8} {dur:>9}{rc_s}{extra_s}")
    span_s = f"{span_ms:.1f}ms" if span_ms is not None else "—"
    print(f"--- 汇总: 事件={len(filtered)} WARN={warn_cnt} ERROR={err_cnt} 跨度={span_s} reason_codes={reasons or '无'}")
    return 0


def cmd_failures(args: argparse.Namespace) -> int:
    target = Path(args.path).expanduser().resolve()
    files = _discover_log_files(target)
    cutoff = _parse_since(args.since)

    hits: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    for fp in files:
        for r in _read_jsonl(fp):
            dt = _parse_ts(r.get("ts"))
            if cutoff is not None and dt is not None and dt < cutoff:
                continue
            lvl = str(r.get("level") or "INFO").upper()
            st = str(r.get("status") or "").lower()
            if lvl in ("WARN", "WARNING", "ERROR") or st in ("fail", "degraded"):
                rc = str(r.get("reason_code") or "UNSPECIFIED")
                counts[rc] += 1
                item = dict(r)
                item["_file"] = str(fp)
                hits.append(item)

    hits.sort(key=lambda r: str(r.get("ts") or ""), reverse=True)
    top_codes = [{"reason_code": k, "count": v} for k, v in counts.most_common(args.limit)]
    recent = hits[: args.limit]
    payload = {
        "scanned_files": len(files),
        "total_failures": len(hits),
        "top_reason_codes": top_codes,
        "recent": recent,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"# failures path={target} files={len(files)} total={len(hits)}" + (f" since={args.since}" if args.since else ""))
    if not top_codes:
        print("（无 WARN / ERROR / fail / degraded 事件）")
        return 0
    print("## Top reason_code")
    for row in top_codes:
        print(f"- {row['reason_code']}: {row['count']}")
    print("## 最近异常事件")
    for r in recent:
        print(
            f"- {r.get('ts')} [{r.get('level')}/{r.get('status')}] run={r.get('run_id') or '-'} "
            f"{r.get('component') or '-'}:{r.get('event') or '-'} code={r.get('reason_code') or 'UNSPECIFIED'} "
            f"{_compact_kv(r.get('detail'), 100)}"
        )
    return 0


def _summarize_file(path: Path) -> dict[str, Any]:
    rows = _read_jsonl(path)
    codes = {str(r.get("reason_code") or "") for r in rows if r.get("reason_code")}
    warn_cnt = sum(1 for r in rows if str(r.get("level") or "").upper() in ("WARN", "WARNING"))
    err_cnt = sum(1 for r in rows if str(r.get("level") or "").upper() == "ERROR" or r.get("status") == "fail")
    durs: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        if isinstance(r.get("duration_ms"), (int, float)):
            key = f"{r.get('component') or '-'}:{r.get('event') or '-'}"
            durs[key].append(float(r["duration_ms"]))
    dur_stats = {
        k: {"count": len(vs), "total_ms": round(sum(vs), 2), "avg_ms": round(sum(vs) / len(vs), 2)}
        for k, vs in durs.items()
    }
    return {
        "file": str(path),
        "total_events": len(rows),
        "warn_count": warn_cnt,
        "error_count": err_cnt,
        "reason_codes": sorted(codes),
        "durations": dur_stats,
    }


def cmd_diff(args: argparse.Namespace) -> int:
    fa = Path(args.file_a).expanduser().resolve()
    fb = Path(args.file_b).expanduser().resolve()
    sa = _summarize_file(fa)
    sb = _summarize_file(fb)

    ca, cb = set(sa["reason_codes"]), set(sb["reason_codes"])
    all_keys = sorted(set(sa["durations"]) | set(sb["durations"]))
    dur_deltas = []
    for k in all_keys:
        da = sa["durations"].get(k)
        db = sb["durations"].get(k)
        a_tot = da["total_ms"] if da else 0.0
        b_tot = db["total_ms"] if db else 0.0
        a_avg = da["avg_ms"] if da else None
        b_avg = db["avg_ms"] if db else None
        dur_deltas.append({
            "key": k,
            "a_total_ms": a_tot,
            "b_total_ms": b_tot,
            "delta_total_ms": round(b_tot - a_tot, 2),
            "a_avg_ms": a_avg,
            "b_avg_ms": b_avg,
        })

    payload = {
        "file_a": str(fa),
        "file_b": str(fb),
        "event_count_delta": sb["total_events"] - sa["total_events"],
        "warn_delta": sb["warn_count"] - sa["warn_count"],
        "error_delta": sb["error_count"] - sa["error_count"],
        "added_reason_codes": sorted(cb - ca),
        "removed_reason_codes": sorted(ca - cb),
        "duration_deltas": dur_deltas,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"# diff {fa.name} -> {fb.name}")
    print(f"事件数: {sa['total_events']} -> {sb['total_events']} ({payload['event_count_delta']:+d})")
    print(f"WARN:   {sa['warn_count']} -> {sb['warn_count']} ({payload['warn_delta']:+d})")
    print(f"ERROR:  {sa['error_count']} -> {sb['error_count']} ({payload['error_delta']:+d})")
    print(f"新增 reason_code: {payload['added_reason_codes'] or '无'}")
    print(f"消失 reason_code: {payload['removed_reason_codes'] or '无'}")
    if dur_deltas:
        print("## 耗时变化 (ms)")
        for d in dur_deltas:
            print(f"- {d['key']}: {d['a_total_ms']:.1f} -> {d['b_total_ms']:.1f} ({d['delta_total_ms']:+.1f}ms)")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="统一 JSONL 事件日志排查工具（tail / failures / diff）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_tail = sub.add_parser("tail", help="按时间线查看单次运行日志")
    p_tail.add_argument("path", help="events.jsonl 文件或日志根目录")
    p_tail.add_argument("--run", default=None, help="指定 run_id")
    p_tail.add_argument("--level", choices=("DEBUG", "INFO", "WARN", "ERROR"), default=None, help="最低日志级别")
    p_tail.add_argument("--layer", default=None, help="按 layer 过滤")
    p_tail.add_argument("--json", action="store_true", help="输出 JSON")
    p_tail.set_defaults(func=cmd_tail)

    p_fail = sub.add_parser("failures", help="聚合 WARN/ERROR/fail/degraded 事件")
    p_fail.add_argument("path", help="日志文件或目录（递归扫描）")
    p_fail.add_argument("--since", default=None, help="时间窗，如 7d / 24h / 30m")
    p_fail.add_argument("--limit", type=int, default=50, help="Top N 数量上限（默认 50）")
    p_fail.add_argument("--json", action="store_true", help="输出 JSON")
    p_fail.set_defaults(func=cmd_failures)

    p_diff = sub.add_parser("diff", help="对比两份 events.jsonl")
    p_diff.add_argument("file_a", help="基准 events.jsonl")
    p_diff.add_argument("file_b", help="对比 events.jsonl")
    p_diff.add_argument("--json", action="store_true", help="输出 JSON")
    p_diff.set_defaults(func=cmd_diff)

    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
