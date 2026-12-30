#!/usr/bin/env python3
"""拆解报告 lint（统一报告实质门执行器，委托 invest-shared/scripts/report_lint.py）。

用法：
    python3 lint_report.py --md 报告.md [--html 报告.html] [--mode cloud|local] [--charts CHARTS-XX.md] \
        [--skip-fieldwork] [--transcripts-dir DIR] [--skip-h8] [--json]
    python3 lint_report.py --html 报告.html [--json]
"""
import argparse
import importlib.util
import sys
import time
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent


def _load_market_specs():
    alias = "et_market_specs"
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, _SCRIPT_DIR / "market_specs.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载同目录 market_specs.py：{_SCRIPT_DIR / 'market_specs.py'}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


_RL = _load_market_specs().load_shared_module("report_lint.py", "invest_shared_report_lint")
_ASSERTIONS = _RL.load_assertions_module(_SCRIPT_DIR / "report_assertions.py", "et_report_assertions")
check = _ASSERTIONS.check


def main(argv=None):
    ap = argparse.ArgumentParser(description="拆解报告 lint（支持 --mode cloud|local、Q1–Q3 实质门与 --html 术语首现扫描）")
    ap.add_argument("--md", default=None, help="待 lint 的报告 md")
    ap.add_argument("--html", default=None, help="待检查术语首现释义的独立 HTML 报告（可单跑或与 --md 联用）")
    ap.add_argument(
        "--mode",
        choices=("cloud", "local"),
        default="cloud",
        help="验收模式：cloud（默认，H8 恒 SKIP、F3 走双正证据制）或 local（校验 H8 转写留档且 F3 要求 .py）",
    )
    ap.add_argument("--charts", help="配图评审清单路径（仅显式指定且缺失时 FAIL F2）")
    ap.add_argument("--skip-fieldwork", action="store_true", help="F2-F3 一律 SKIP")
    ap.add_argument("--transcripts-dir", default=None, help="电话会转写根目录（仅 --mode local 生效）")
    ap.add_argument("--skip-h8", action="store_true", help="人工跳过 H8 转写留档检查（--mode local 生效）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 结果数组（编号/状态/说明）")
    args = ap.parse_args(argv)

    if not args.md and not args.html:
        ap.error("必须指定 --md 或 --html 至少一项")

    t0 = time.monotonic()
    results = []
    if args.md:
        md = Path(args.md).expanduser().resolve()
        md_text = md.read_text(encoding="utf-8")

        if args.charts:
            c = Path(args.charts).expanduser()
            charts_exists = c.is_file() and c.stat().st_size > 0
            charts_optional = False
        else:
            charts_exists = any(
                f.is_file() and f.stat().st_size > 0
                for f in md.parent.glob("CHARTS-*.md")
            )
            charts_optional = True

        if args.mode == "local":
            results = check(
                md_text,
                charts_exists,
                skip_fieldwork=args.skip_fieldwork,
                md_path=md,
                transcripts_dir=args.transcripts_dir,
                skip_h8=args.skip_h8,
                h8_mode="local",
                charts_optional=charts_optional,
            )
        else:
            results = check(
                md_text,
                charts_exists,
                skip_fieldwork=args.skip_fieldwork,
                md_path=None,
                transcripts_dir=None,
                skip_h8=False,
                h8_mode="skip",
                charts_optional=charts_optional,
            )

    if args.html:
        html_path = Path(args.html).expanduser().resolve()
        html_text = html_path.read_text(encoding="utf-8")
        html_code = "W1-HTML" if args.md else "W1"
        _ASSERTIONS.check_w1(
            html_text,
            lambda status, code, desc: results.append((code, status, desc)),
            is_html=True,
            code=html_code,
        )
        _ASSERTIONS.check_w2(
            html_text,
            lambda status, code, desc: results.append((code, status, desc)),
            is_html=True,
            code="W2-HTML" if args.md else "W2",
        )

    elapsed_ms = (time.monotonic() - t0) * 1000.0
    if hasattr(_RL, "emit_lint_event"):
        _RL.emit_lint_event(
            results,
            skill_name="earnings-teardown",
            md_path=str(args.md or ""),
            html_path=str(args.html or ""),
            mode=str(args.mode or ""),
            duration_ms=elapsed_ms,
        )
    text, code = _RL.format_lint_results(results, as_json=args.json)
    print(text)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
