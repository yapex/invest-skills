"""Shared invest-shared loader for data-pipeline builders and tools."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parents[2]
SKILLS_ROOT = SKILL_DIR.parent
_LOAD_LOCK = threading.RLock()


def _load_shared_locator():
    alias = "invest_shared_locator_dp"
    with _LOAD_LOCK:
        if alias in sys.modules:
            return sys.modules[alias]

        # Strictly honor INVEST_SHARED_HOME when set; only fall back to sibling invest-shared when unset.
        import os

        env_home = (os.environ.get("INVEST_SHARED_HOME") or "").strip()
        if env_home:
            p = Path(env_home).expanduser().resolve()
            candidates = [p / "shared_locator.py", p / "scripts" / "shared_locator.py"]
        else:
            candidates = [SKILLS_ROOT / "invest-shared" / "scripts" / "shared_locator.py"]

        for cand in candidates:
            if cand.is_file():
                spec = importlib.util.spec_from_file_location(alias, cand)
                if spec is not None and spec.loader is not None:
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[alias] = mod
                    spec.loader.exec_module(mod)
                    return mod
        raise RuntimeError(
            "找不到 invest-shared/scripts/shared_locator.py"
            f"（INVEST_SHARED_HOME={env_home!r}，尝试路径：{[str(c) for c in candidates]}）"
        )


def get_shared_scripts_dir() -> Path:
    locator = _load_shared_locator()
    return Path(locator.require_shared_scripts_dir(SKILL_DIR, skill_name="data-pipeline"))


def get_shared_root_dir() -> Path:
    locator = _load_shared_locator()
    return Path(locator.shared_root_dir(SKILL_DIR, skill_name="data-pipeline"))


def load_bundle_io():
    with _LOAD_LOCK:
        locator = _load_shared_locator()
        return locator.load_local_module(
            get_shared_scripts_dir() / "bundle_io.py",
            "invest_shared_bundle_io",
        )


def load_validate_bundle():
    with _LOAD_LOCK:
        locator = _load_shared_locator()
        return locator.load_local_module(
            get_shared_scripts_dir() / "validate_bundle.py",
            "invest_shared_validate_bundle",
        )


def load_textnorm():
    with _LOAD_LOCK:
        locator = _load_shared_locator()
        return locator.load_local_module(
            get_shared_root_dir() / "textnorm.py",
            "invest_shared_textnorm",
        )


def load_run_logger():
    with _LOAD_LOCK:
        locator = _load_shared_locator()
        return locator.load_local_module(
            get_shared_scripts_dir() / "run_logger.py",
            "invest_shared_run_logger",
        )


@lru_cache(maxsize=1)
def load_standard_fields() -> dict[str, dict[str, Any]]:
    path = get_shared_root_dir() / "standard-fields.json"
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["fields"]
