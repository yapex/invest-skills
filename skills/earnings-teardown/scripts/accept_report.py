#!/usr/bin/env python3
"""拆解报告验收（本机执行器）：机械断言 + 实质门 + ACCEPT 落盘与侧车 JSON。

断言本体只有一份，住在同目录 `report_assertions.py`；本文件是薄壳：
读文件 → 调 assertions → 打印 → 退出码，另负责本机才有的 ACCEPT 落盘 / 侧车 JSON / 转写根目录默认值。

用法：
    python3 accept_report.py --md 报告.md [--out ACCEPT.md] \
        [--charts CHARTS-XX.md] [--skip-fieldwork] [--skip-h8] [--transcripts-dir DIR] [--metrics-json 报告.accept.json]
"""
import argparse
import importlib.util
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from report_assertions import check  # noqa: E402
from report_assertions import (  # noqa: E402,F401
    BARE_Q_RE,
    CALL_RE,
    DEFAULT_TRANSCRIPTS_DIRNAME,
    EXEMPT_MARKS,
    FALSIFY_KEYS,
    FORBIDDEN_RE,
    HEADING2_RE,
    SEP_ROW_RE,
    _call_marks_without_period,
    _call_periods,
    _check_transcript_archive,
    _company_dir,
    _conclusion_section,
    _falsify_section,
    _report_period,
    _section,
    _table_data_rows,
    _transcript_header_missing,
    check_f2,
    check_f3,
    check_h1,
    check_h3,
    check_h4,
    check_h5,
    check_h7,
    check_h8,
    check_q1,
    check_q2,
    check_q3,
    check_w1,
    check_w2,
)

SKILL_DIR = Path(__file__).resolve().parents[1]


def check_report(md_text, charts_exists=False, skip_fieldwork=False, md_path=None,
                 transcripts_dir=None, skip_h8=False, charts_optional=True):
    """返回 [(状态, 编号, 说明)]，状态 ∈ PASS/FAIL/SKIP/WARN。"""
    return [(st, code, desc) for code, st, desc in check(
        md_text, charts_exists, skip_fieldwork=skip_fieldwork, md_path=md_path,
        transcripts_dir=transcripts_dir, skip_h8=skip_h8, charts_optional=charts_optional)]


def read_version():
    """从 SKILL.md frontmatter 读 version 字段。"""
    m = re.search(r"^version:\s*(\S+)", (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else "unknown"


def write_metrics_json(path, report_path, npass, nfail, code, version):
    """写 L0 侧车 JSON：给 record_audit_metrics.py --accept-json 吃。"""
    dst = Path(path).expanduser()
    dst.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "report": str(report_path),
        "l0_pass": npass,
        "l0_fail": nfail,
        "exit": code,
        "skill_version": version,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }
    dst.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _load_report_lint():
    try:
        import market_specs  # noqa: E402
        rl_path = market_specs.shared_scripts_dir() / "report_lint.py"
    except Exception:
        return None
    if not rl_path.is_file():
        return None
    alias = "invest_shared_report_lint"
    if alias in sys.modules:
        return sys.modules[alias]
    try:
        spec = importlib.util.spec_from_file_location(alias, rl_path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[alias] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def main():
    t0 = time.monotonic()
    ap = argparse.ArgumentParser(description="拆解报告机械验收（实质门 + 转写留档 + ACCEPT 落盘）")
    ap.add_argument("--md", required=True, help="待验收的报告 md")
    ap.add_argument("--out", help="ACCEPT 文件路径（PASS/FAIL 都写）")
    ap.add_argument("--charts", help="配图评审清单路径（未传时不阻断，仅显式传且缺失/为空时 FAIL F2）")
    ap.add_argument("--skip-fieldwork", action="store_true", help="F2-F3 一律 SKIP")
    ap.add_argument("--metrics-json", dest="metrics_json",
                    help="把 L0 结果写成侧车 JSON（给 record_audit_metrics.py --accept-json 吃）")
    ap.add_argument("--transcripts-dir", default=None,
                    help="电话会转写根目录（H8 用；默认 <报告同目录>/transcripts，扁平 {期间}_transcript.md 优先、回退 <公司>/ 子目录）")
    ap.add_argument("--skip-h8", action="store_true",
                    help="人工跳过 H8 转写留档检查（结果标 SKIP manual override，不会标 PASS）")
    a = ap.parse_args()

    md = Path(a.md).expanduser().resolve()
    md_text = md.read_text(encoding="utf-8")

    if a.charts:
        c = Path(a.charts).expanduser()
        charts_exists = c.is_file() and c.stat().st_size > 0
        charts_optional = False
    else:
        charts_exists = any(f.is_file() and f.stat().st_size > 0
                            for f in md.parent.glob("CHARTS-*.md"))
        charts_optional = True

    results = check_report(
        md_text,
        charts_exists,
        skip_fieldwork=a.skip_fieldwork,
        md_path=md,
        transcripts_dir=a.transcripts_dir,
        skip_h8=a.skip_h8,
        charts_optional=charts_optional,
    )
    out_lines = [f"{st}  {code} {desc}" for st, code, desc in results]
    npass = sum(1 for r in results if r[0] == "PASS")
    nfail = sum(1 for r in results if r[0] == "FAIL")
    nskip = sum(1 for r in results if r[0] == "SKIP")
    nwarn = sum(1 for r in results if r[0] == "WARN")
    code = 1 if nfail else 0
    summary = f"SUMMARY: PASS={npass} FAIL={nfail} SKIP={nskip}"
    if nwarn:
        summary += f" WARN={nwarn}"
    out_lines.append(summary + f" exit={code}")
    print("\n".join(out_lines))

    rl_mod = _load_report_lint()
    if rl_mod is not None and hasattr(rl_mod, "emit_lint_event"):
        rl_mod.emit_lint_event(
            [(c, st, d) for st, c, d in results],
            skill_name="earnings-teardown",
            component="earnings-teardown.accept",
            md_path=str(md),
            mode="local",
            duration_ms=(time.monotonic() - t0) * 1000.0,
        )

    if a.out:
        dst = Path(a.out).expanduser()
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text("\n".join([
            "ACCEPT 验收记录",
            f"时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"报告: {md}",
            f"SKILL version: {read_version()}",
            "",
            *out_lines,
        ]) + "\n", encoding="utf-8")

    if a.metrics_json:
        try:
            write_metrics_json(a.metrics_json, md, npass, nfail, code, read_version())
        except OSError as exc:
            print(f"错误：写侧车 JSON 失败（{a.metrics_json}）：{exc}", file=sys.stderr)
            sys.exit(1)

    sys.exit(code)


if __name__ == "__main__":
    main()
