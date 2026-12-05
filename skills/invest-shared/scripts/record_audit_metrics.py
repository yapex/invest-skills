#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""record_audit_metrics.py — 审核度量埋点（L1 拦截 / L2 硬伤 / 逃逸数）。

一次审核落一行 JSONL（append-only），`--report` 打印按次表 + 合计。
账本默认落在系统临时目录 `<TMPDIR>/invest-audit-metrics.jsonl`（推荐用环境变量 `INVEST_AUDIT_LEDGER` 或 `--ledger` 指定持久化路径）。

字段固定（顺序固定，别改）：
  date company period report_type l0_pass l0_fail
  l1_hard l1_doubt l1_verdict l2_run l2_hard escape source

口径：
  l1_verdict = pass iff (l1_hard == 0 and l1_doubt <= 1)，否则 escalate
  escape     = l2_hard if (l1_verdict == "pass" and l2_run) else 0
               L2 未跑（既没给 --l2-report 也没给 --l2-hard）→ l2_hard=null、escape=null
               —— null 不是 0：没跑 ≠ 没抓到，汇总时分母跳过。

用法：
  # 记录一次审核（L1 结果可直接吃 triage_check.py --metrics-json 的输出）
  python3 record_audit_metrics.py --company 腾讯控股 --period 2026Q3 --report-type 季报 \
      --accept-json <报告>.accept.json \
      --l1-json "$(python3 triage_check.py --report <报告.md> ... --metrics-json)" \
      --l2-report <盲审报告.md> --source "猫头鹰盲审"

  # L0 计数也可手填（与 --accept-json 互斥，二选一）
  python3 record_audit_metrics.py --company … --period … --report-type … --l0-exit 0 …

  # 只出汇总表
  python3 record_audit_metrics.py --report

  # 汇总表落盘
  python3 record_audit_metrics.py --report > 汇总.md

退出码：0=正常；1=参数/抽取失败（抽不到硬伤数不许猜 0）；2=账本读不了。
"""
import argparse
import datetime
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import NoReturn

DEFAULT_LEDGER = os.environ.get("INVEST_AUDIT_LEDGER") or str(
    Path(tempfile.gettempdir()) / "invest-audit-metrics.jsonl"
)
FIELDS = ["date", "company", "period", "report_type", "l0_pass", "l0_fail",
          "l1_hard", "l1_doubt", "l1_verdict", "l2_run", "l2_hard", "escape", "source"]

# 盲审报告里的硬伤数：主口径按任务书定的 regex
HARD_RE = re.compile(r"硬伤\s*[:：]?\s*(\d+)")
# 补充口径：报告小标题常写成「硬伤（5）」——主口径抓不到时再试，仍抓不到就报错
HARD_RE_PAREN = re.compile(r"硬伤\s*[（(]\s*(\d+)\s*[）)]")


def die(msg, code=1) -> NoReturn:
    print("错误：%s" % msg, file=sys.stderr)
    sys.exit(code)


def as_int(v, name):
    try:
        return int(v)
    except (TypeError, ValueError):
        die("--%s 需要整数，收到 %r" % (name, v))


def load_l1_json(arg):
    """--l1-json 既吃 JSON 串（triage_check --metrics-json 输出）也吃文件路径。"""
    raw = arg
    if os.path.exists(arg):
        with open(arg, encoding="utf-8") as fh:
            raw = fh.read()
    try:
        data = json.loads(raw)
    except ValueError:
        die("--l1-json 解析失败（既不是存在的文件也不是合法 JSON）：%s" % raw[:120])
    if not isinstance(data, dict):
        die("--l1-json 需要 JSON 对象")
    if "hard" not in data or "doubt" not in data:
        die("--l1-json 缺少 hard / doubt 字段：%s" % raw[:120])
    return as_int(data["hard"], "l1-json.hard"), as_int(data["doubt"], "l1-json.doubt")


def load_accept_json(path):
    """--accept-json：读 accept_report.py --metrics-json 写的侧车，返回 (l0_pass, l0_fail)。"""
    if not os.path.exists(path):
        die("--accept-json 文件不存在：%s" % path)
    with open(path, encoding="utf-8") as fh:
        raw = fh.read()
    try:
        data = json.loads(raw)
    except ValueError:
        die("--accept-json 不是合法 JSON：%s" % path)
    if not isinstance(data, dict):
        die("--accept-json 需要 JSON 对象：%s" % path)
    for key in ("l0_pass", "l0_fail"):
        if key not in data:
            die("--accept-json 缺少 %s 字段（不是 accept_report.py --metrics-json 的输出？）：%s"
                % (key, path))
        if not isinstance(data[key], int) or isinstance(data[key], bool):
            die("--accept-json 的 %s 需要整数，收到 %r" % (key, data[key]))
    return data["l0_pass"], data["l0_fail"]


def extract_l2_hard(path):
    if not os.path.exists(path):
        die("--l2-report 文件不存在：%s" % path)
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    m = HARD_RE.search(text) or HARD_RE_PAREN.search(text)
    if not m:
        die("从 %s 抽不到硬伤数（regex 硬伤\\s*[:：]?\\s*(\\d+) 与 硬伤（N）均未命中）；"
            "请显式给 --l2-hard N —— 不许猜 0" % path)
    return as_int(m.group(1), "l2-report")


def build_record(args):
    rec = dict.fromkeys(FIELDS)
    rec["date"] = args.date or datetime.date.today().isoformat()

    if not (args.company and args.period and args.report_type):
        die("记录模式需要 --company --period --report-type")
    rec["company"] = args.company
    rec["period"] = args.period
    rec["report_type"] = args.report_type

    # L0：优先吃侧车 JSON；否则显式 pass/fail 计数；否则按 --l0-exit 退化成 1/0 或 0/1
    manual_l0 = (args.l0_exit is not None or args.l0_pass is not None
                 or args.l0_fail is not None)
    if args.accept_json is not None and manual_l0:
        die("--accept-json 与 --l0-exit/--l0-pass/--l0-fail 互斥，二选一（别同时给，避免静默取一个）")
    if args.accept_json is not None:
        rec["l0_pass"], rec["l0_fail"] = load_accept_json(args.accept_json)
    elif args.l0_pass is not None or args.l0_fail is not None:
        rec["l0_pass"] = as_int(args.l0_pass, "l0-pass") if args.l0_pass is not None else None
        rec["l0_fail"] = as_int(args.l0_fail, "l0-fail") if args.l0_fail is not None else None
    elif args.l0_exit is not None:
        code = as_int(args.l0_exit, "l0-exit")
        rec["l0_pass"], rec["l0_fail"] = (1, 0) if code == 0 else (0, 1)
    else:
        rec["l0_pass"] = rec["l0_fail"] = None

    if args.l1_json is not None and (args.l1_hard is not None or args.l1_doubt is not None):
        die("--l1-json 与 --l1-hard/--l1-doubt 二选一，别同时给")
    if args.l1_json is not None:
        l1_hard, l1_doubt = load_l1_json(args.l1_json)
    elif args.l1_hard is not None and args.l1_doubt is not None:
        l1_hard = as_int(args.l1_hard, "l1-hard")
        l1_doubt = as_int(args.l1_doubt, "l1-doubt")
    else:
        die("需要 L1 结果：--l1-json <json|路径> 或 同时给 --l1-hard N --l1-doubt N")
    rec["l1_hard"], rec["l1_doubt"] = l1_hard, l1_doubt
    rec["l1_verdict"] = "pass" if (l1_hard == 0 and l1_doubt <= 1) else "escalate"

    if args.l2_report is not None and args.l2_hard is not None:
        die("--l2-report 与 --l2-hard 二选一，别同时给")
    if args.l2_report is not None:
        rec["l2_run"], rec["l2_hard"] = True, extract_l2_hard(args.l2_report)
    elif args.l2_hard is not None:
        rec["l2_run"], rec["l2_hard"] = True, as_int(args.l2_hard, "l2-hard")
    else:
        rec["l2_run"], rec["l2_hard"] = False, None      # 没跑 L2 → null，不是 0

    if not rec["l2_run"]:
        rec["escape"] = None                              # 分母不存在，逃逸不可判
    else:
        rec["escape"] = rec["l2_hard"] if rec["l1_verdict"] == "pass" else 0

    rec["source"] = args.source or ""
    return {k: rec[k] for k in FIELDS}


def append_record(path, rec):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


def read_ledger(path):
    if not os.path.exists(path):
        die("账本不存在：%s" % path, 2)
    rows = []
    with open(path, encoding="utf-8") as fh:
        for i, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                die("账本第 %d 行不是合法 JSON（append-only，不自动修）：%s" % (i, line[:120]), 2)
    return rows


def fmt(v):
    if v is None:
        return "null"
    return str(v)


def report(path, rows):
    print("## 审核度量汇总（账本：%s，共 %d 次审核）" % (path, len(rows)))
    print("")
    print("| # | date | company | period | type | L0 通过/失败 | L1 硬伤 | L1 疑点 | L1 判定 | L2 跑 | L2 硬伤 | 逃逸 | 来源 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(rows, 1):
        l0 = "%s/%s" % (fmt(r.get("l0_pass")), fmt(r.get("l0_fail")))
        print("| %d | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            i, r.get("date", ""), r.get("company", ""), r.get("period", ""),
            r.get("report_type", ""), l0, fmt(r.get("l1_hard")), fmt(r.get("l1_doubt")),
            r.get("l1_verdict", ""), "是" if r.get("l2_run") else "否",
            fmt(r.get("l2_hard")), fmt(r.get("escape")), r.get("source", "")))

    l1_block = sum((r.get("l1_hard") or 0) + (r.get("l1_doubt") or 0) for r in rows)
    l2_rows = [r for r in rows if r.get("l2_hard") is not None]
    esc_rows = [r for r in rows if r.get("escape") is not None]
    l2_hard = sum(r["l2_hard"] for r in l2_rows)
    escape = sum(r["escape"] for r in esc_rows)

    print("")
    print("- L1 拦截数（sum l1_hard + l1_doubt）= %d" % l1_block)
    print("- L2 硬伤数（sum l2_hard，null 跳过；样本 %d 次）= %d" % (len(l2_rows), l2_hard))
    print("- 逃逸数（sum escape，null 跳过；样本 %d 次）= %d" % (len(esc_rows), escape))
    if l2_hard == 0:
        print("- 逃逸率 = 无法计算（分母 L2 硬伤数=0，L2 样本 %d 次）" % len(l2_rows))
    else:
        print("- 逃逸率 = %d / %d = %.1f%%（L2 样本 %d 次）"
              % (escape, l2_hard, 100.0 * escape / l2_hard, len(l2_rows)))
    if len(l2_rows) <= 1:
        print("- 注：基线仅 %d 次 L2，不可外推" % len(l2_rows))


def main():
    ap = argparse.ArgumentParser(description="审核度量埋点：一次审核一行 JSONL + 汇总表")
    ap.add_argument("--company")
    ap.add_argument("--period")
    ap.add_argument("--report-type", dest="report_type")
    ap.add_argument("--date", help="审核日期（默认今天）")
    ap.add_argument("--l0-exit", dest="l0_exit", help="accept_report/check_output 的退出码")
    ap.add_argument("--l0-pass", dest="l0_pass", help="L0 通过项数（给了就覆盖 --l0-exit 的 1/0）")
    ap.add_argument("--l0-fail", dest="l0_fail", help="L0 失败项数")
    ap.add_argument("--accept-json", dest="accept_json",
                    help="accept_report.py --metrics-json 写的侧车 JSON（与 --l0-exit/--l0-pass/--l0-fail 互斥）")
    ap.add_argument("--l1-json", dest="l1_json",
                    help="triage_check.py --metrics-json 的输出（JSON 串或文件路径）")
    ap.add_argument("--l1-hard", dest="l1_hard")
    ap.add_argument("--l1-doubt", dest="l1_doubt")
    ap.add_argument("--l2-report", dest="l2_report", help="盲审报告 .md，自动抽硬伤数")
    ap.add_argument("--l2-hard", dest="l2_hard", help="显式给 L2 硬伤数（抽不到时的唯一合法来源）")
    ap.add_argument("--source", default="")
    ap.add_argument("--report", action="store_true", help="打印汇总表（可与其他参数同用：先记账再出表）")
    ap.add_argument("--ledger", default=DEFAULT_LEDGER, help="账本路径（默认 %s）" % DEFAULT_LEDGER)
    args = ap.parse_args()

    wrote = False
    if args.company or args.period or args.report_type:
        rec = build_record(args)
        append_record(args.ledger, rec)
        print("已记账 → %s" % args.ledger)
        print(json.dumps(rec, ensure_ascii=False))
        wrote = True

    if args.report:
        print("")
        report(args.ledger, read_ledger(args.ledger))
    elif not wrote:
        ap.error("要么给记录参数（--company …），要么给 --report")

    return 0


if __name__ == "__main__":
    sys.exit(main())
