#!/usr/bin/env python3
"""3r-framework 文档指针完整性检查（委托 invest-shared/scripts/path_checker.py）。

用法（路径相对本 skill 目录）：
    python3 scripts/check_paths.py [--skill PATH]
    python3 scripts/check_paths.py --all-docs
"""
import importlib.util
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]  # .../skills/3r-framework

ALL_DOCS = (
    "SKILL.md",
    "data-requirements.md",
    "markets/cn/requirements.md",
    "markets/hk/requirements.md",
    "markets/us/requirements.md",
    "adapters/heavy-asset-g3.md",
    "adapters/bidding-2g2b.md",
    "adapters/regulated-utility.md",
    "adapters/cigar-butt.md",
    "adapters/quick-screen.md",
    "adapters/triage-refresh.md",
    "references/pricing-power-crisis-test.md",
    "references/competitive-history-research.md",
    "references/strategy-drift-research.md",
    "references/report-narrative.md",
    "references/pitfalls-full.md",
    "references/local-orchestration.md",
    "references/hk-market-field-map.md",
    "references/us-market-field-map.md",
    "references/japan-market-data.md",
    "templates/charts/README.md",
)


def _load_market_specs():
    alias = "r3_market_specs"
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, Path(__file__).resolve().parent / "market_specs.py")
    if spec is None or spec.loader is None:
        raise ImportError("无法加载同目录 market_specs.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


import re
_PC = _load_market_specs().load_shared_module("path_checker.py", "invest_shared_path_checker")
PATH_RE = re.compile(
    _PC.DEFAULT_PATH_RE.pattern.replace("references|", "references|adapters|")
)
ALLOWED_MISSING = []


def collect_paths(skill_text):
    """提取去重排序后的相对路径片段（含反引号命令串与相对路径片段）。"""
    return _PC.collect_paths(skill_text, path_re=PATH_RE)


def resolve_base(rel, doc_path=None):
    """解析路径存在位置：子目录文档先按所在文件目录解析，否则按 SKILL_DIR 解析。"""
    return _PC.resolve_base(rel, SKILL_DIR, doc_path=doc_path)


def check_file(doc_path, label=None):
    """检查单个文档的全部路径指针，返回 (ok_count, miss_count)。"""
    return _PC.check_file(
        doc_path,
        SKILL_DIR,
        label=label,
        path_re=PATH_RE,
        allowed_missing=ALLOWED_MISSING,
    )


def main(argv=None):
    code = _PC.run_cli(
        SKILL_DIR,
        all_docs=ALL_DOCS,
        description="3r-framework 文档路径指针存在性检查",
        path_re=PATH_RE,
        allowed_missing=ALLOWED_MISSING,
        argv=argv,
    )
    sys.exit(code)


if __name__ == "__main__":
    main()
