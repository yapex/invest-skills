#!/usr/bin/env python3
"""报告 lint CLI 驱动与通用 Markdown 解析工具（纯标准库，Python 3.10 兼容）。

供各业务 skill 的 `scripts/lint_report.py` 与 `scripts/report_assertions.py` 复用：
- `load_assertions_module`：按路径以独立别名加载同目录断言模块，避免跨 skill 同名冲突
- `format_lint_results`：统一输出格式化（PASS 只打编号，FAIL/SKIP/WARN 展开说明，--json）
- `run_lint_cli`：统一 CLI 驱动（支持 `--mode cloud|local` 与 `--charts`/`--skip-fieldwork` 两类参数）
- Markdown 解析工具：`HEADING_RE`、`SEP_ROW_RE`、`PYSCRIPT_RE`、`strip_parens`、
  `find_heading_section`、`count_table_data_rows`
"""
import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Tuple

_SCRIPT_DIR = Path(__file__).resolve().parent

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
SEP_ROW_RE = re.compile(r"^\s*\|[\s:|\-]+\|\s*$")
PYSCRIPT_RE = re.compile(r"[A-Za-z0-9_./\-]*[A-Za-z0-9_]\.py\b")


def strip_parens(s: str) -> str:
    """移除中文与英文圆括号及其内容（用于剔除正文括注后再扫描币种/禁词）。"""
    return re.sub(r"（[^）]*）|\([^)]*\)", "", s)


def find_heading_section(lines, title_re) -> Tuple[int, int]:
    """定位首个标题匹配 title_re 的节，返回 (start_idx, end_idx)；找不到返回 (-1, -1)。

    节边界为下一个同级或更高级标题（例如 ## 节到下一个 ## 或 # 为止）。
    """
    for i, line in enumerate(lines):
        m = HEADING_RE.match(line)
        if not m:
            continue
        level = len(m.group(1))
        if title_re.search(m.group(2)):
            j = i + 1
            while j < len(lines):
                nm = HEADING_RE.match(lines[j])
                if nm and len(nm.group(1)) <= level:
                    break
                j += 1
            return i, j
    return -1, -1


def count_table_data_rows(sec_lines) -> int:
    """数 markdown 表格数据行：跳过表头行及其后的 |---| 分隔行，其余以 | 开头的行计数。"""
    rows = 0
    i, n = 0, len(sec_lines)
    while i < n:
        line = sec_lines[i]
        if line.lstrip().startswith("|"):
            nxt = sec_lines[i + 1] if i + 1 < n else ""
            if SEP_ROW_RE.match(nxt):  # 表头 + 分隔行，成对跳过
                i += 2
                continue
            if SEP_ROW_RE.match(line):  # 孤立分隔行（无表头）
                i += 1
                continue
            rows += 1
        i += 1
    return rows


def _load_shared_locator():
    if "shared_locator" in sys.modules:
        return sys.modules["shared_locator"]
    spec = importlib.util.spec_from_file_location("shared_locator", _SCRIPT_DIR / "shared_locator.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 shared_locator：{_SCRIPT_DIR / 'shared_locator.py'}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared_locator"] = mod
    spec.loader.exec_module(mod)
    return mod


def load_assertions_module(assertions_path, alias: str):
    """按文件路径以独立模块名加载断言模块，委托 shared_locator 避免跨 skill 同名冲突。"""
    path = Path(assertions_path)
    if not path.is_file():
        raise ImportError(f"无法加载断言模块：{path}")
    return _load_shared_locator().load_local_module(path, alias)


def format_lint_results(results, as_json: bool = False) -> Tuple[str, int]:
    """将 [(code, status, desc), ...] 格式化为 (输出文本, 退出码)。"""
    npass = sum(1 for _, st, _ in results if st == "PASS")
    nfail = sum(1 for _, st, _ in results if st == "FAIL")
    nskip = sum(1 for _, st, _ in results if st == "SKIP")
    nwarn = sum(1 for _, st, _ in results if st == "WARN")
    code = 1 if nfail else 0

    if as_json:
        text = json.dumps(
            [{"code": c, "status": st, "desc": d} for c, st, d in results],
            ensure_ascii=False,
            indent=2,
        )
        return text, code

    lines = [f"{st}  {c} {d}" if st != "PASS" else f"{st}  {c}" for c, st, d in results]
    tail = f"LINT: PASS={npass} FAIL={nfail} SKIP={nskip}"
    if nwarn:
        tail += f" WARN={nwarn}"
    lines.append(tail + f" exit={code}")
    return "\n".join(lines), code


def run_lint_cli(
    check_fn,
    description: str,
    *,
    with_mode: bool = True,
    with_charts: bool = False,
    md_help: str = "待 lint 的报告 md",
    mode_help: str = "验收模式：cloud（默认，云端手算台账正证据制且禁 *.py）或 local（本机脚本留痕）",
    json_help: str = "输出 JSON 结果数组（code / status / desc）",
    argv=None,
) -> int:
    """统一报告 lint CLI 入口，返回退出码（0 / 1）。"""
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument("--md", required=True, help=md_help)
    if with_mode:
        ap.add_argument(
            "--mode",
            choices=("cloud", "local"),
            default="cloud",
            help=mode_help,
        )
    if with_charts:
        ap.add_argument("--charts", help="配图评审清单路径（缺省时在 md 同目录 glob CHARTS-*.md）")
        ap.add_argument("--skip-fieldwork", action="store_true", help="F1-F3 一律 SKIP")
    ap.add_argument("--json", action="store_true", help=json_help)
    args = ap.parse_args(argv)

    md = Path(args.md).expanduser().resolve()
    md_text = md.read_text(encoding="utf-8")

    if with_charts:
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
        results = check_fn(
            md_text,
            charts_exists,
            skip_fieldwork=args.skip_fieldwork,
            md_path=None,
            transcripts_dir=None,
            h8_mode="skip",
            charts_optional=charts_optional,
        )
    elif with_mode:
        results = check_fn(md_text, mode=args.mode)
    else:
        results = check_fn(md_text)

    text, code = format_lint_results(results, as_json=args.json)
    print(text)
    return code
