#!/usr/bin/env python3
"""按 meta.market 自动路由到对应市场需求单的统一校验入口（委托 market_base）。"""
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

try:
    from market_specs import MARKET_SPECS, SKILL_DIR, _require_market_base, require_shared_scripts_dir, shared_scripts_dir  # noqa: E402
    require_shared_scripts_dir()
except RuntimeError as exc:
    print(f"ERROR 缺 invest-shared：{exc}", file=sys.stderr)
    sys.exit(2)


def main(argv=None):
    try:
        mb = _require_market_base()
    except RuntimeError as exc:
        print(f"ERROR 缺 invest-shared：{exc}", file=sys.stderr)
        return 2
    return mb.run_validate_market(
        SKILL_DIR,
        "risk-scan",
        MARKET_SPECS,
        shared_scripts_dir,
        argv=argv,
    )


if __name__ == "__main__":
    raise SystemExit(main())
