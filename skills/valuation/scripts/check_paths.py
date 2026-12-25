#!/usr/bin/env python3
"""valuation 文档指针完整性检查（委托 invest-shared/scripts/path_checker.py）。"""
import importlib.util
import os
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]  # .../skills/valuation
ALL_DOCS = ("SKILL.md",)


def _load_path_checker():
    raw = (os.environ.get("INVEST_SHARED_HOME") or "").strip()
    if raw:
        p = Path(raw).expanduser().resolve()
        candidates = (p / "path_checker.py", p / "scripts" / "path_checker.py")
    else:
        candidates = (SKILL_DIR.parent / "invest-shared" / "scripts" / "path_checker.py",)
    target = next((c for c in candidates if c.is_file()), None)
    if target is None:
        raise ImportError(
            "找不到 invest-shared/scripts/path_checker.py；请确保 invest-shared 与 valuation 同级安装，或设置 INVEST_SHARED_HOME。"
        )
    spec = importlib.util.spec_from_file_location("invest_shared_path_checker_val", target)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 {target}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["invest_shared_path_checker_val"] = mod
    spec.loader.exec_module(mod)
    return mod


_PC = _load_path_checker()


def main(argv=None):
    code = _PC.run_cli(
        SKILL_DIR,
        all_docs=ALL_DOCS,
        description="valuation 文档路径指针存在性检查",
        path_re=_PC.DEFAULT_PATH_RE,
        allowed_missing=[],
        argv=argv,
    )
    sys.exit(code)


if __name__ == "__main__":
    main()
