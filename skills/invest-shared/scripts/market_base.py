#!/usr/bin/env python3
"""三市场（A 股 / 港股 / 美股）公共辅助与 validate_market 路由引擎（纯标准库，Python 3.10 兼容）。

供各业务 skill 的 `scripts/market_specs.py` 与 `scripts/validate_market.py` 委托复用，
避免三处重复维护市场规格辅助函数与市场校验路由逻辑。
"""
import argparse
import importlib.util
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

SUPPORTED_MARKETS = ("cn", "hk", "us")


def _load_run_logger():
    rl_path = Path(__file__).resolve().parent / "run_logger.py"
    if not rl_path.is_file():
        return None
    alias = "invest_shared_run_logger"
    if alias in sys.modules:
        return sys.modules[alias]
    try:
        spec = importlib.util.spec_from_file_location(alias, rl_path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[alias] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def _emit_validate_event(
    *,
    skill_name: str,
    bundle_path: str,
    rc: int,
    t0: float,
    symbol: str = "",
    period: str = "",
    market: str = "",
    requirements: str = "",
    error: str = "",
) -> None:
    rl = _load_run_logger()
    if rl is None:
        return
    logger = rl.RunLogger(
        layer="gate",
        component=f"{skill_name}.validate_market",
        symbol=symbol,
        period=period,
    )
    if not logger.enabled:
        return
    ok = rc == 0
    logger.emit(
        "gate.validate_market",
        level="INFO" if ok else "ERROR",
        status="ok" if ok else "fail",
        reason_code="" if ok else "VALIDATION_FAILED",
        duration_ms=(time.monotonic() - t0) * 1000.0,
        metrics={"returncode": rc},
        detail={
            "skill": skill_name,
            "market": market,
            "bundle": str(bundle_path),
            "requirements": str(requirements),
            "error": error,
        },
    )


def normalize_market(market, default="cn"):
    """规范化市场代码；缺省或空串按 default（默认 cn 从严）。"""
    if market is None:
        return default
    norm = str(market).strip().lower()
    return norm if norm else default


def get_market_spec(market_specs, market, supported_markets=SUPPORTED_MARKETS):
    """返回指定市场的一等公民规格字典；未知市场抛 ValueError。"""
    norm = str(market or "").strip().lower()
    if norm not in market_specs:
        raise ValueError(
            "不支持的市场 %r（仅支持 %s）" % (market, "/".join(supported_markets))
        )
    return market_specs[norm]


def requirements_path_for(skill_dir, market_specs, market) -> Path:
    """返回该市场独立需求单的绝对路径（markets/{market}/requirements.md）。"""
    spec = get_market_spec(market_specs, market)
    return Path(skill_dir) / spec["requirements_relpath"]


def currency_unit_suffix(currency) -> str:
    """金额单位后缀：人民币（CNY 或空）沿用「亿」，其他币种量纲+币种连写（如「亿 USD」「亿 HKD」）。"""
    ccy = str(currency or "").strip().upper()
    if not ccy or ccy == "CNY":
        return "亿"
    return "亿 %s" % ccy


def infer_market_from_code(code) -> Optional[str]:
    """按标的代码推断市场（用于 CLI 缺省 --market / meta.market 时的兜底）；无法识别返回 None。"""
    raw = str(code or "").strip()
    if not raw:
        return None
    up = raw.upper()
    if up.startswith("HK") or up.endswith(".HK") or re.fullmatch(r"\d{5}", raw):
        return "hk"
    if re.fullmatch(r"(?:SH|SZ|BJ)\d{6}", up) or re.fullmatch(r"\d{6}", raw):
        return "cn"
    if re.fullmatch(r"(?:US)?[A-Z][A-Z.\-]{0,9}", up):
        return "us"
    return None


def run_validate_market(
    skill_dir,
    skill_name,
    market_specs,
    shared_scripts_dir_fn,
    argv=None,
    description=None,
) -> int:
    """统一市场校验入口：按 meta.market 路由到 markets/{cn,hk,us}/requirements.md 并调 validate_bundle.py。"""
    t0 = time.monotonic()
    ap = argparse.ArgumentParser(
        description=description or "按数据包 meta.market 自动路由到 markets/{cn,hk,us}/requirements.md 执行校验",
    )
    ap.add_argument("bundle", help="数据包 bundle.json 路径")
    args, extra = ap.parse_known_args(argv)

    bundle_path = Path(args.bundle)
    if not bundle_path.is_file():
        msg = f"找不到数据包文件：{bundle_path}"
        print(f"ERROR {msg}", file=sys.stderr)
        _emit_validate_event(skill_name=skill_name, bundle_path=str(bundle_path), rc=1, t0=t0, error=msg)
        return 1

    try:
        doc = json.loads(bundle_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        msg = f"读取数据包 JSON 失败：{exc}"
        print(f"ERROR {msg}", file=sys.stderr)
        _emit_validate_event(skill_name=skill_name, bundle_path=str(bundle_path), rc=1, t0=t0, error=msg)
        return 1

    meta = doc.get("meta") if isinstance(doc, dict) else None
    market = meta.get("market") if isinstance(meta, dict) else None
    symbol = str((meta or {}).get("code") or "") if isinstance(meta, dict) else ""
    period = str((meta or {}).get("data_through") or "") if isinstance(meta, dict) else ""
    supported = tuple(market_specs.keys()) or SUPPORTED_MARKETS
    if not isinstance(market, str) or not market.strip():
        msg = f"数据包缺少 meta.market（必须显式声明为 {'/'.join(supported)}）"
        print(f"ERROR {msg}", file=sys.stderr)
        _emit_validate_event(
            skill_name=skill_name, bundle_path=str(bundle_path), rc=1, t0=t0,
            symbol=symbol, period=period, error=msg,
        )
        return 1

    try:
        spec = get_market_spec(market_specs, market, supported_markets=supported)
        req_path = requirements_path_for(skill_dir, market_specs, market)
    except ValueError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        _emit_validate_event(
            skill_name=skill_name, bundle_path=str(bundle_path), rc=1, t0=t0,
            symbol=symbol, period=period, market=str(market), error=str(exc),
        )
        return 1

    if spec.get("require_fiscal_year_end"):
        fye = meta.get("fiscal_year_end") if isinstance(meta, dict) else None
        if not isinstance(fye, str) or not fye.strip():
            msg = (
                f"meta.market={spec['market']!r} 必须显式声明 meta.fiscal_year_end（MM-DD，"
                "如 09-27 / 12-31），缺省无法核对非自然年财年期间键"
            )
            print(f"ERROR {msg}", file=sys.stderr)
            _emit_validate_event(
                skill_name=skill_name, bundle_path=str(bundle_path), rc=1, t0=t0,
                symbol=symbol, period=period, market=str(spec["market"]), requirements=str(req_path), error=msg,
            )
            return 1

    try:
        shared_dir = Path(shared_scripts_dir_fn())
    except RuntimeError as exc:
        msg = f"缺 invest-shared：{exc}"
        print(f"ERROR {msg}", file=sys.stderr)
        _emit_validate_event(
            skill_name=skill_name, bundle_path=str(bundle_path), rc=2, t0=t0,
            symbol=symbol, period=period, market=str(spec["market"]), requirements=str(req_path), error=msg,
        )
        return 2

    validate_bundle = shared_dir / "validate_bundle.py"
    if not validate_bundle.is_file():
        msg = (
            f"缺 invest-shared/scripts/validate_bundle.py：请把 invest-shared 与 {skill_name} "
            f"装在同一 skills 目录，或用 INVEST_SHARED_HOME 指定（当前解析：{shared_dir}）"
        )
        print(f"ERROR {msg}", file=sys.stderr)
        _emit_validate_event(
            skill_name=skill_name, bundle_path=str(bundle_path), rc=2, t0=t0,
            symbol=symbol, period=period, market=str(spec["market"]), requirements=str(req_path), error=msg,
        )
        return 2

    cmd = [
        sys.executable,
        str(validate_bundle),
        str(bundle_path),
        "--requirements",
        str(req_path),
        *extra,
    ]
    proc = subprocess.run(cmd)
    _emit_validate_event(
        skill_name=skill_name,
        bundle_path=str(bundle_path),
        rc=proc.returncode,
        t0=t0,
        symbol=symbol,
        period=period,
        market=str(spec["market"]),
        requirements=str(req_path),
    )
    return proc.returncode
