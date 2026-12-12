#!/usr/bin/env python3
"""risk-scan 报告 lint（委托 invest-shared/scripts/report_lint.py）。

用法：
    python3 scripts/lint_report.py --md 报告.md [--mode cloud|local] [--html 报告.html] [--json]
    python3 scripts/lint_report.py --html 报告.html [--json]
"""
import importlib.util
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent


def _load_market_specs():
    alias = "rs_market_specs"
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
_ASSERTIONS = _RL.load_assertions_module(_SCRIPT_DIR / "report_assertions.py", "rs_report_assertions")
check = _ASSERTIONS.check


def main(argv=None):
    return _RL.run_lint_cli(
        check,
        "risk-scan 报告 lint（F1–F4 / S1–S3 / Q1–Q2 / V1 / W1 自动化验收，支持 --html 术语首现扫描）",
        with_mode=True,
        with_html=True,
        mode_help="验收模式：cloud（默认，云端手算台账正证据制且禁 *.py）或 local（本机脚本留痕或手算台账）",
        md_help="待 lint 的 risk-scan 报告 md（可单独 --html 扫描英文缩写/内部编号首现释义）",
        argv=argv,
    )


if __name__ == "__main__":
    raise SystemExit(main())
