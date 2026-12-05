#!/usr/bin/env python3
"""按 meta.market 自动路由到对应市场需求单的统一校验入口（委托 market_base；经 _common.SHARED_SCRIPTS 支持 INVEST_SHARED_HOME）。"""
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

try:
    from _common import MARKET_SPECS, SHARED_SCRIPTS, SKILL_DIR, _shared_locator  # noqa: E402
except RuntimeError as exc:
    print(f"ERROR 缺 invest-shared（可用 INVEST_SHARED_HOME 指定）：{exc}", file=sys.stderr)
    sys.exit(2)


def main(argv=None):
    mb = _shared_locator.load_local_module(Path(SHARED_SCRIPTS) / "market_base.py", "invest_shared_market_base")
    return mb.run_validate_market(
        SKILL_DIR,
        "3r-framework",
        MARKET_SPECS,
        lambda: Path(SHARED_SCRIPTS),
        argv=argv,
    )


if __name__ == "__main__":
    raise SystemExit(main())
