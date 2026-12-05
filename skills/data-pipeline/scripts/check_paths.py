#!/usr/bin/env python3
"""data-pipeline 文档指针完整性检查（委托 invest-shared/scripts/path_checker.py）。

用法（路径相对本 skill 目录）：
    python3 scripts/check_paths.py [--skill PATH]
    python3 scripts/check_paths.py --all-docs
"""
import os
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]  # .../skills/data-pipeline

ALL_DOCS = (
    "SKILL.md",
    "references/architecture.md",
    "references/providers.md",
    "references/bundle-mapping.md",
    "references/storage-layout.md",
    "references/pitfalls.md",
)


def _load_path_checker():
    raw = (os.environ.get("INVEST_SHARED_HOME") or "").strip()
    if raw:
        p = Path(raw).expanduser().resolve()
        candidates = (p, p / "scripts")
    else:
        candidates = (SKILL_DIR.parent / "invest-shared" / "scripts",)
    for cand in candidates:
        if (cand / "shared_locator.py").is_file():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            import shared_locator  # noqa: E402

            scripts_dir = shared_locator.resolve_shared_scripts_dir(SKILL_DIR)
            target = scripts_dir / "path_checker.py"
            if not target.is_file():
                break
            return shared_locator.load_local_module(target, "invest_shared_path_checker")
    raise RuntimeError(
        "找不到基础层 invest-shared/scripts/path_checker.py。\n"
        "请把 invest-shared 与 data-pipeline 装在同一 skills 目录，或设置 INVEST_SHARED_HOME。"
    )


_PC = _load_path_checker()
PATH_RE = _PC.DEFAULT_PATH_RE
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
        description="data-pipeline 文档路径指针存在性检查",
        path_re=PATH_RE,
        allowed_missing=ALLOWED_MISSING,
        argv=argv,
    )
    sys.exit(code)


if __name__ == "__main__":
    main()
