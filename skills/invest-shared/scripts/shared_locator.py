#!/usr/bin/env python3
"""基础层 invest-shared 定位与本地模块隔离加载工具（纯标准库，Python 3.10 兼容）。

提供两类跨 skill 共享能力：
1. 基础层路径解析：优先读取 `INVEST_SHARED_HOME`（可指向 `invest-shared` 目录或其 `scripts/` 目录），
   缺省回落至同级安装约定 `skill_dir.parent / "invest-shared" / "scripts"`；
2. 独立别名加载：按文件路径将模块挂载到 `sys.modules[alias]`，避免各 skill 同名文件
   （如 `market_specs.py`、`report_assertions.py`）在同进程全仓测试或串联执行时冲突。
"""
import importlib.util
import os
import sys
from pathlib import Path


def resolve_shared_scripts_dir(skill_dir: Path) -> Path:
    """解析基础层 scripts 目录：`INVEST_SHARED_HOME` 优先，缺省为同级 `../invest-shared/scripts`。

    `INVEST_SHARED_HOME` 可指向 `invest-shared` 根目录（其下含 `scripts/bundle_io.py`）
    或直接指向 `scripts/` 目录本身；均返回含 `bundle_io.py` 的目录路径。
    """
    raw = (os.environ.get("INVEST_SHARED_HOME") or "").strip()
    if not raw:
        return Path(skill_dir).parent / "invest-shared" / "scripts"
    p = Path(raw).expanduser().resolve()
    return p if (p / "bundle_io.py").is_file() else p / "scripts"


def require_shared_scripts_dir(skill_dir: Path, skill_name: str = "本 skill") -> Path:
    """校验基础层 `bundle_io.py` 存在并返回其所在目录；缺失时抛出可读 `RuntimeError`。"""
    scripts_dir = resolve_shared_scripts_dir(skill_dir)
    if not (scripts_dir / "bundle_io.py").is_file():
        raise RuntimeError(
            f"找不到基础层 invest-shared/scripts/bundle_io.py（当前解析路径：{scripts_dir}）。\n"
            f"请把 invest-shared 与 {skill_name} 装在同一 skills 目录下，或设置环境变量 "
            "INVEST_SHARED_HOME 指向 invest-shared 目录（或其 scripts 目录）。"
        )
    return scripts_dir


def shared_root_dir(skill_dir: Path, skill_name: str = "本 skill") -> Path:
    """返回已校验存在的基础层 `invest-shared` 根目录（即 `scripts/` 的上一级目录）。"""
    return require_shared_scripts_dir(skill_dir, skill_name=skill_name).parent


def load_local_module(module_path: Path, alias: str):
    """按文件路径以独立别名加载模块并挂载到 `sys.modules`，避免跨 skill 同名模块冲突。"""
    if alias in sys.modules:
        return sys.modules[alias]
    path = Path(module_path)
    spec = importlib.util.spec_from_file_location(alias, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法按路径加载模块：{path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod
