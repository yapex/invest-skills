#!/usr/bin/env python3
"""Thin compatibility shim forwarding to skills/valuation/scripts/implied_growth_revalue.py."""
import importlib.util
import sys
from pathlib import Path

_TARGET = Path(__file__).resolve().parents[2] / "valuation" / "scripts" / "implied_growth_revalue.py"
_TARGET_DIR = str(_TARGET.parent)
_ALIAS = "_valuation_skill_implied_growth_revalue"

if _TARGET_DIR not in sys.path:
    sys.path.insert(0, _TARGET_DIR)
_mod = sys.modules.get(_ALIAS)
if _mod is None:
    _spec = importlib.util.spec_from_file_location(_ALIAS, _TARGET)
    if _spec is None or _spec.loader is None:
        raise ImportError(f"无法加载独立估值脚本: {_TARGET}")
    _mod = importlib.util.module_from_spec(_spec)
    sys.modules[_ALIAS] = _mod
    _spec.loader.exec_module(_mod)

if __name__ == "__main__":
    raise SystemExit(_mod.main())
else:
    sys.modules[__name__] = _mod
