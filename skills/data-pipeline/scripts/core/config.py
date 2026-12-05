"""Pipeline configuration loader with environment and file fallbacks."""

from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Optional

DEFAULT_SEC_USER_AGENT = "invest-data-pipeline research@example.com"


@dataclass(frozen=True)
class PipelineConfig:
    ir_root: Path
    db_root: Path
    cache_dir: Path
    proxy: Optional[str] = None
    hithink_api_key: Optional[str] = None
    ifind_api_key: Optional[str] = None
    sec_user_agent: str = DEFAULT_SEC_USER_AGENT


def _parse_env_file(path: Path) -> dict[str, str]:
    """Parse simple KEY=VALUE lines from an env file."""
    result: dict[str, str] = {}
    if not path.is_file():
        return result
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return result
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            result[key] = value
    return result


def _read_proxy_file(path: Path) -> Optional[str]:
    """Read proxy URL from a plain file or KEY=VALUE file."""
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    env_map = _parse_env_file(path)
    for key in ("LOCAL_PROXY", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"):
        val = env_map.get(key, "").strip()
        if val:
            return val
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" in line:
            continue
        return line
    return None


def _non_empty(val: Optional[str]) -> Optional[str]:
    if val is None:
        return None
    stripped = str(val).strip()
    return stripped if stripped else None


def load_config(**overrides: Any) -> PipelineConfig:
    """Load PipelineConfig from overrides > env vars > config files > defaults."""
    valid_keys = {f.name for f in fields(PipelineConfig)}
    unknown = set(overrides) - valid_keys
    if unknown:
        raise TypeError(f"Unknown config override(s): {', '.join(sorted(unknown))}")

    home = Path.home()
    creds_path = home / ".config" / "invest" / "credentials.env"
    proxy_path = home / ".config" / "local-proxy"
    creds = _parse_env_file(creds_path)

    def _resolve_path(key: str, env_var: str, default: Path) -> Path:
        if key in overrides and overrides[key] is not None:
            return Path(overrides[key]).expanduser()
        env_val = _non_empty(os.environ.get(env_var))
        if env_val is not None:
            return Path(env_val).expanduser()
        return default

    if "proxy" in overrides:
        proxy = _non_empty(overrides["proxy"])
    else:
        proxy = _non_empty(os.environ.get("LOCAL_PROXY")) or _read_proxy_file(proxy_path)

    if "hithink_api_key" in overrides:
        hithink_api_key = _non_empty(overrides["hithink_api_key"])
    else:
        hithink_api_key = _non_empty(os.environ.get("HITHINK_FINANCE_API_KEY")) or _non_empty(
            creds.get("HITHINK_FINANCE_API_KEY")
        )

    if "ifind_api_key" in overrides:
        ifind_api_key = _non_empty(overrides["ifind_api_key"])
    else:
        ifind_api_key = _non_empty(os.environ.get("MCP_HEXIN_IFIND_GLOBAL_STOCK_API_KEY")) or _non_empty(
            creds.get("MCP_HEXIN_IFIND_GLOBAL_STOCK_API_KEY")
        )

    if "sec_user_agent" in overrides and overrides["sec_user_agent"] is not None:
        sec_user_agent = _non_empty(overrides["sec_user_agent"]) or DEFAULT_SEC_USER_AGENT
    else:
        sec_user_agent = _non_empty(os.environ.get("SEC_USER_AGENT")) or DEFAULT_SEC_USER_AGENT

    return PipelineConfig(
        ir_root=_resolve_path("ir_root", "IR_MATERIALS", home / "workspace" / "ir-materials"),
        db_root=_resolve_path("db_root", "INVEST_DB_ROOT", home / "workspace" / "invest-db"),
        cache_dir=_resolve_path("cache_dir", "DATA_PIPELINE_CACHE_DIR", home / ".cache" / "invest_data"),
        proxy=proxy,
        hithink_api_key=hithink_api_key,
        ifind_api_key=ifind_api_key,
        sec_user_agent=sec_user_agent,
    )
