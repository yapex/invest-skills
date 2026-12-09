#!/usr/bin/env python3
"""文档路径指针检查共享引擎（纯标准库，Python 3.10 兼容）。

供各业务 skill 的 `scripts/check_paths.py` 薄壳委托：
- 提取正文与命令串里的相对路径片段（跳过 `< { * >` 占位符）
- 支持文档同目录优先、回退 skill 根目录的路径解析
- 捕获误写的 `shared/...` 前缀与 `markets/.../*.md`、`data-requirements.md`
"""
import argparse
import re
from pathlib import Path

DEFAULT_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])"
    r"(?:"
    r"(?:\.\./)+[a-z0-9-]+/[\w./-]+\.(?:py|md|sh|json|toml|html)"
    r"|(?:references|adapters|templates|scripts|calculators|examples|tests|cases|profiles|shared)/[\w./-]+\.(?:py|md|sh|json|toml|html)"
    r"|markets/[\w./-]+\.md"
    r"|(?:\.\./)*data-requirements\.md"
    r")"
)


def collect_paths(text, path_re=DEFAULT_PATH_RE):
    """提取去重排序后的相对路径片段（含反引号命令串与相对路径片段）。"""
    frags = set(path_re.findall(text))
    return sorted(f for f in frags if not any(c in f for c in "<{*>"))


def resolve_base(rel, skill_dir, doc_path=None):
    """解析路径存在位置：子目录文档先按所在文件目录解析，否则按 skill_dir 解析。"""
    base_dir = Path(skill_dir)
    if doc_path is not None:
        cand = (Path(doc_path).resolve().parent / rel).resolve()
        if cand.exists():
            return cand
    return (base_dir / rel).resolve()


def check_file(doc_path, skill_dir, label=None, path_re=DEFAULT_PATH_RE, allowed_missing=()):
    """检查单个文档的全部路径指针，返回 (ok_count, miss_count)。"""
    path = Path(doc_path).expanduser()
    text = path.read_text(encoding="utf-8")
    n_ok = n_miss = 0
    prefix = f"{label}: " if label else ""
    allowed = set(allowed_missing or ())
    for rel in collect_paths(text, path_re=path_re):
        if rel in allowed:
            continue
        if resolve_base(rel, skill_dir, doc_path=path).exists():
            print(f"OK  {prefix}{rel}")
            n_ok += 1
        else:
            print(f"MISS {prefix}{rel}")
            n_miss += 1
    return n_ok, n_miss


def run_cli(
    skill_dir,
    all_docs=(),
    description=None,
    path_re=DEFAULT_PATH_RE,
    allowed_missing=(),
    argv=None,
):
    """统一 CLI 入口：支持 `--skill` 与 `--all-docs`，返回退出码（0 / 1）。"""
    base_dir = Path(skill_dir)
    ap = argparse.ArgumentParser(description=description or f"{base_dir.name} 文档路径指针存在性检查")
    ap.add_argument("--skill", default=str(base_dir / "SKILL.md"), help="待检查的单个文档（默认 SKILL.md）")
    ap.add_argument(
        "--all-docs",
        action="store_true",
        help="同时扫描 SKILL.md 及核心文档列表（ALL_DOCS）",
    )
    args = ap.parse_args(argv)

    n_ok = n_miss = 0
    if args.all_docs:
        docs = tuple(all_docs) if all_docs else ("SKILL.md",)
        for rel_doc in docs:
            target = base_dir / rel_doc
            if not target.is_file():
                print(f"MISS {rel_doc} (文档不存在)")
                n_miss += 1
                continue
            ok, miss = check_file(
                target,
                base_dir,
                label=rel_doc,
                path_re=path_re,
                allowed_missing=allowed_missing,
            )
            n_ok += ok
            n_miss += miss
    else:
        n_ok, n_miss = check_file(
            args.skill,
            base_dir,
            path_re=path_re,
            allowed_missing=allowed_missing,
        )

    print(f"SUMMARY: OK={n_ok} MISS={n_miss}")
    return 1 if n_miss else 0
