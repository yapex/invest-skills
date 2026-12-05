#!/usr/bin/env python3
"""拆解报告 lint（跨环境执行器，委托 invest-shared/scripts/report_lint.py）。

用法：
    python3 lint_report.py --md 报告.md [--charts CHARTS-XX.md] [--skip-fieldwork] [--json]
"""
import importlib.util
import sys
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
    return _RL.run_lint_cli(
        check,
        "拆解报告 lint（跨环境执行器，与 accept_report 同源断言）",
        with_mode=False,
        with_charts=True,
        md_help="待 lint 的报告 md",
        json_help="输出 JSON 结果数组（编号/状态/说明）",
        argv=argv,
    )


if __name__ == "__main__":
    raise SystemExit(main())
