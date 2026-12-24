#!/usr/bin/env python3
"""[已弃用 / 可选历史工具] 静态环境检查：import 白名单 + Python 3.11+ 用法扫描（纯标准库）。

注（2026-12-25）：原 Gemini 云端沙箱约束（禁 3.11+ 特性、限 5 库白名单）已正式放开，
本脚本不再作为 CI / Docker / pytest 硬门禁，仅保留供需要手工审计可移植性的场景按需调用。

用法:
    python3 scripts/check_env.py [--include-local] [<仓库根>]

扫描 <仓库根> 下的全部 `.py`（跳过目录 `__pycache__` / `.git` / `tests`，以及 `skills/<name>/` 下含 `pyproject.toml` 的独立 uv 本机 skill，除非传入 `--include-local`），做两类判定：

1. import 白名单（AST 全树扫，含函数体 / 条件分支里的 import）——只允许：
   - 标准库：按 `sys.stdlib_module_names` 判断，故本脚本须在 Python 3.10+ 下运行；
   - 第三方 5 库：pandas / numpy / scipy / matplotlib / openpyxl（按顶层名放行，子模块一并允许）；
   - 仓内本地模块：仓库内 `.py` 文件名构成的集合，命中即允许；
   - 测试专用：pytest。
   其它模块按下列三种情形分档：

   | 情形 | 输出类型 | 是否违规 |
   |---|---|---|
   | 顶层 import，模块不在白名单 | `non-whitelisted` | 是，exit 1 |
   | import 位于 try 体内，且该 try 有 handler 捕获 ImportError | `OPTIONAL` | 否，只报 INFO |
   | import 位于 try 体内，但 handler 都不捕获 ImportError | `fake-fallback` | 是，exit 1 |

   判据：**可选依赖必须显式捕获 ImportError 并提供降级路径，否则视为硬依赖违规。**
   捕获 ImportError 的口径包含其子类 ModuleNotFoundError，以及兜底的
   Exception / BaseException 与裸 except（它们按继承关系同样兜住 ImportError）。
   只认 try 体内：handler / else / finally 里的 import 不算可选降级。

2. Python 3.11+ 用法（逐条正则扫行，记 `3.11+`，不受可选降级豁免）：
   - 3.11 才进标准库的 TOML 模块导入；
   - datetime 的 UTC 常量；
   - enum 的 Str 枚举基类；
   - 异常组语法（except 后接星号）；
   - typing 的 Self 类型；
   - asyncio 的任务组；
   - hashlib 的流式摘要便捷函数。

输出每行: `<相对路径>:<行号> <违规类型> <模块名或特征>`；违规行按文件/行号排序先输出，
可选依赖的 INFO 行（`<相对路径>:<行号> OPTIONAL <模块名>`）随后输出。
末行汇总: `scanned <N> files, <M> violations, <K> optional`
退出码: 0 = 无违规；1 = 有违规；2 = 参数错（根目录不存在 / 不是目录 / 用法错）。

`<仓库根>` 缺省时从脚本位置向上找含 `skills/` 的目录（本仓即脚本往上三级 = 仓库根）；
一路找不到才退回脚本位置往上三级。任务书原文写「推两级」，按字面会落到 `skills/` 而不是
仓库根——扫到的文件集相同，但相对路径会少一层前缀，故取仓库根为准。
"""
import argparse
import ast
import os
import re
import sys
from pathlib import Path

SKIP_DIRS = frozenset({"__pycache__", ".git", ".venv", "tests"})
THIRD_PARTY = frozenset({"pandas", "numpy", "scipy", "matplotlib", "openpyxl"})
TEST_ONLY = frozenset({"pytest"})
SELF_ONLY = frozenset({"__future__"})

KIND_IMPORT = "non-whitelisted"
KIND_FAKE = "fake-fallback"
KIND_OPTIONAL = "OPTIONAL"
KIND_311 = "3.11+"
KIND_SYNTAX = "syntax-error"

# ast.TryStar（except 星号语法）3.11 才存在；本脚本要能在 3.10 下跑，所以动态取。
_TRY_TYPES = (ast.Try,)
if hasattr(ast, "TryStar"):
    _TRY_TYPES = _TRY_TYPES + (ast.TryStar,)

# 这些 handler 类型按继承关系都兜得住 ImportError（ModuleNotFoundError 是它的子类）。
_IMPORTERROR_NAMES = frozenset({
    "ImportError",
    "ModuleNotFoundError",
    "Exception",
    "BaseException",
})

# 3.11+ 特征表：正则 → 输出里显示的特征名。
# 注意：本文件自身也在扫描范围内，所以每条正则都不能命中自己的源码行——
# 正则里一律用 `\s` / `\b` / 转义点，特征名不写「点 + 标识符」这种完整字面量。
PATTERNS_311 = (
    (r"import\s+tomllib", "tomllib"),
    (r"datetime\.UTC", "datetime 的 UTC 常量"),
    (r"\bStr\s*Enum\b", "enum 的 Str 枚举基类"),
    (r"except\s*\*", "except 星号（异常组）"),
    (r"typing\.Self", "typing 的 Self"),
    (r"\bTask\s*Group\b", "asyncio 任务组"),
    (r"hashlib\.file_digest", "hashlib 流式摘要"),
)
# 3.11 才进标准库的模块：AST 侧也按 `3.11+` 记（`from tomllib import x` 正则抓不到）
MODULES_311 = frozenset({"tomllib"})
# 3.11+ 才在已有标准库模块中新增的符号（`from datetime import UTC` 等）
# 同样避免把完整标识符裸词写入源代码，以免触发自扫。
FROM_IMPORTS_311 = {
    ("datetime", "UTC"): "datetime 的 UTC 常量",
    ("enum", "Str" + "Enum"): "enum 的 Str 枚举基类",
    ("enum", "ReprEnum"): "enum.ReprEnum",
    ("enum", "EnumCheck"): "enum.EnumCheck",
    ("enum", "FlagBoundary"): "enum.FlagBoundary",
    ("enum", "verify"): "enum.verify",
    ("enum", "global_enum"): "enum.global_enum",
    ("typing", "Self"): "typing 的 Self",
    ("typing", "Never"): "typing.Never",
    ("typing", "LiteralString"): "typing.LiteralString",
    ("typing", "Required"): "typing.Required",
    ("typing", "NotRequired"): "typing.NotRequired",
    ("typing", "assert_never"): "typing.assert_never",
    ("typing", "reveal_type"): "typing.reveal_type",
    ("typing", "dataclass_transform"): "typing.dataclass_transform",
    ("asyncio", "Task" + "Group"): "asyncio 任务组",
    ("asyncio", "Runner"): "asyncio.Runner",
    ("asyncio", "Timeout"): "asyncio.Timeout",
    ("asyncio", "timeout"): "asyncio.timeout",
    ("asyncio", "timeout_at"): "asyncio.timeout_at",
    ("hashlib", "file_digest"): "hashlib 流式摘要",
    ("contextlib", "chdir"): "contextlib.chdir",
    ("sys", "exception"): "sys.exception",
}


def default_root():
    """仓库根缺省值：脚本向上第一个含 `skills/` 的目录；找不到退回往上三级。"""
    here = Path(__file__).resolve()
    for cand in here.parents:
        if (cand / "skills").is_dir():
            return cand
    return here.parents[3] if len(here.parents) > 3 else here.parent


def _is_local_uv_skill(parent_dir, subdir_name):
    """skills/<name>/ 下带 pyproject.toml 表明是独立 uv 管理的本机联网 skill。"""
    return Path(parent_dir).name == "skills" and (Path(parent_dir) / subdir_name / "pyproject.toml").is_file()


def iter_py_files(root, include_local=False):
    """按字典序遍历待扫文件：跳过 SKIP_DIRS 与独立 uv 本机 skill（除非 include_local=True）。"""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in SKIP_DIRS and (include_local or not _is_local_uv_skill(dirpath, d))
        )
        for name in sorted(filenames):
            if name.endswith(".py"):
                yield Path(dirpath) / name


def local_module_names(root, include_local=False):
    """仓内本地模块名集合：仓库内全部 `.py` 文件的文件名主干（含 tests 里的 helper）。

    tests 目录不参与扫描，但它的文件仍是「同仓模块」，被业务脚本 import 时照样放行。
    """
    names = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in ("__pycache__", ".git", ".venv") and (include_local or not _is_local_uv_skill(dirpath, d))
        ]
        for name in filenames:
            if name.endswith(".py"):
                names.add(name[:-3])
    return names


def _classify(top, stdlib, local_names):
    """顶层模块名 → None（放行）/ KIND_311 / KIND_IMPORT。"""
    if top in MODULES_311:
        return KIND_311
    if top in stdlib or top in THIRD_PARTY or top in TEST_ONLY or top in SELF_ONLY:
        return None
    if top in local_names:
        return None
    return KIND_IMPORT


def _handler_catches_importerror(handler):
    """该 except handler 是否兜得住 ImportError（含兜底型 handler 与裸 except）。"""
    node = handler.type
    if node is None:  # 裸 except: 兜住一切
        return True
    candidates = list(node.elts) if isinstance(node, ast.Tuple) else [node]
    for cand in candidates:
        name = None
        if isinstance(cand, ast.Name):
            name = cand.id
        elif isinstance(cand, ast.Attribute):
            name = cand.attr
        if name in _IMPORTERROR_NAMES:
            return True
    return False


def _collect_imports(node, in_try_body, guarded, out):
    """递归收集 (行号, 模块名, 是否在 try 体内, 是否被 ImportError handler 兜住)。

    guarded 沿 try 体向内传播：内层 try 没兜住 ImportError 时，异常照样往外跑到
    外层兜得住 ImportError 的 try，故内层仍算可选降级。
    """
    if isinstance(node, _TRY_TYPES):
        inner_guarded = guarded or any(
            _handler_catches_importerror(h) for h in node.handlers
        )
        for stmt in node.body:
            _collect_imports(stmt, True, inner_guarded, out)
        # handler / else / finally 里的 import 不算可选降级，沿用外层上下文。
        for stmt in list(node.handlers) + list(node.orelse) + list(node.finalbody):
            _collect_imports(stmt, in_try_body, guarded, out)
        return
    if isinstance(node, ast.Import):
        for alias in node.names:
            out.append((node.lineno, alias.name, in_try_body, guarded))
        return
    if isinstance(node, ast.ImportFrom):
        if not node.level and node.module:  # 相对导入（from . import x）是仓内模块，放行
            out.append((node.lineno, node.module, in_try_body, guarded))
        return
    for child in ast.iter_child_nodes(node):
        _collect_imports(child, in_try_body, guarded, out)


def _add(sink, seen, rel, line, kind, token):
    """同文件同行同类型同名只记一次（TOML 模块导入会被 AST 与正则各抓一遍）。"""
    k = (rel, line, kind, token)
    if k in seen:
        return
    seen.add(k)
    sink.append((rel, line, kind, token))


def scan_file(path, rel, stdlib, local_names, violations, optionals, seen):
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        for pattern, label in PATTERNS_311:
            if re.search(pattern, line):
                _add(violations, seen, rel, i, KIND_311, label)
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        _add(violations, seen, rel, exc.lineno or 0, KIND_SYNTAX,
             f"第 {exc.lineno} 行解析失败")
        return
    found = []
    _collect_imports(tree, False, False, found)
    for line, name, in_try_body, guarded in found:
        top = name.split(".")[0]
        kind = _classify(top, stdlib, local_names)
        if kind is None:
            continue
        if kind == KIND_311:
            _add(violations, seen, rel, line, KIND_311, name)
        elif guarded:
            _add(optionals, seen, rel, line, KIND_OPTIONAL, name)
        elif in_try_body:
            _add(violations, seen, rel, line, KIND_FAKE, name)
        else:
            _add(violations, seen, rel, line, KIND_IMPORT, name)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level and node.module:
            for alias in node.names:
                label = FROM_IMPORTS_311.get((node.module, alias.name))
                if label is not None:
                    _add(violations, seen, rel, node.lineno, KIND_311, label)


def check(root, include_local=False):
    """返回 (scanned_files, violations, optionals)；两个列表元素都是 (路径, 行, 类, 名)。"""
    files = list(iter_py_files(root, include_local=include_local))
    local_names = local_module_names(root, include_local=include_local)
    stdlib = set(sys.stdlib_module_names)
    violations, optionals, seen = [], [], set()
    for path in files:
        rel = path.relative_to(root).as_posix()
        scan_file(path, rel, stdlib, local_names, violations, optionals, seen)
    violations.sort(key=lambda v: (v[0], v[1], v[2], v[3]))
    optionals.sort(key=lambda v: (v[0], v[1], v[2], v[3]))
    return len(files), violations, optionals


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="静态检查 import 白名单与 Python 3.11+ 用法（只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--include-local",
        action="store_true",
        help="强制包含 skills/<name>/ 下含 pyproject.toml 的独立 uv 本机 skill",
    )
    ap.add_argument("root", nargs="?", default=None,
                    help="仓库根目录；缺省从脚本位置向上找含 skills/ 的目录")
    args = ap.parse_args(argv)
    root = Path(args.root).expanduser() if args.root else default_root()
    if not root.is_dir():
        print(f"根目录不存在或不是目录: {root}", file=sys.stderr)
        return 2
    if not hasattr(sys, "stdlib_module_names"):
        print(f"需要 Python 3.10+（当前 {sys.version.split()[0]}，无 sys.stdlib_module_names）",
              file=sys.stderr)
        return 2
    scanned, violations, optionals = check(root, include_local=args.include_local)
    for rel, line, kind, token in violations:
        print(f"{rel}:{line} {kind} {token}")
    for rel, line, kind, token in optionals:
        print(f"{rel}:{line} {kind} {token}")
    print(f"scanned {scanned} files, {len(violations)} violations, {len(optionals)} optional")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
