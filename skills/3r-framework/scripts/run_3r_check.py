#!/usr/bin/env python3
"""3r-framework 统一预检 + 核心序列计算器汇总入口（纯标准库，Python 3.10 兼容）。

用法（路径相对本 skill 目录）:
    python3 scripts/run_3r_check.py <bundle.json>                 # 先按市场预检，通过后按序跑 6 个核心纯包计算器
    python3 scripts/run_3r_check.py <bundle.json> --check-only    # 只做预检，不跑下游计算器
    python3 scripts/run_3r_check.py <bundle.json> --skip-validate # 显式跳过预检，允许带缺口降级继续跑

退出码:
    0  预检通过且已执行的计算器全部正常退出
    1  下游计算器执行报错
    2  预检不通过（或数据包不可读 / 缺 invest-shared）
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _common import (  # noqa: E402
    SUPPORTED_MARKETS,
    YI,
    extract_fx_rate,
    fy,
    latest,
    load_bundle,
    normalize_market,
    quote_currency,
    series,
    year_end_close,
)

VALIDATE_MARKET = SCRIPT_DIR / "validate_market.py"
_MISSING_RE = re.compile(r"\[ERROR\] 缺 ([A-Za-z0-9_]+)")

# 纯读 bundle.json、无需额外随包文件即可运行的 6 个核心序列计算器
CORE_CALCULATORS = (
    ("consistency.py", "1.3 十年一致性 / 3.4 盈利增长"),
    ("pricing_power.py", "B3 提价权 10 年量化检验"),
    ("gold_content.py", "树干③ 含金量自算（3.1–3.5）"),
    ("shareholder_return.py", "股东回报导向与摊薄史"),
    ("roiic.py", "3.6 增量资本回报记分卡"),
    ("pe_percentile.py", "PE(TTM) 历史分位"),
)


def _detect_market(bundle_path: Path) -> str | None:
    """尽量读出 meta.market（仅供缺口排查命令提示用，失败返回 None）。"""
    try:
        doc = json.loads(bundle_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    market = (doc.get("meta") or {}).get("market") if isinstance(doc, dict) else None
    if isinstance(market, str) and market.strip().lower() in SUPPORTED_MARKETS:
        return market.strip().lower()
    return None


def preflight(bundle_path: Path, max_names: int = 10) -> tuple[bool, str]:
    """调用 validate_market.py 做分市场预检；不合规则向 stderr 打印缺口清单与 diff 命令提示。"""
    proc = subprocess.run(
        [sys.executable, str(VALIDATE_MARKET), str(bundle_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode == 0:
        return True, proc.stdout

    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    names = list(dict.fromkeys(_MISSING_RE.findall(combined)))
    print("[预检] 本包不满足 3r-framework 需求单，先补数据再跑：", file=sys.stderr)
    if names:
        shown = names[:max_names]
        more = "" if len(names) <= max_names else f" 等 {len(names)} 个"
        print(f"  缺字段：{'、'.join(shown)}{more}", file=sys.stderr)
    error_lines = [
        line.strip()
        for line in combined.splitlines()
        if line.strip().startswith(("[ERROR]", "ERROR "))
    ]
    if error_lines and not names:
        print("  " + "\n  ".join(error_lines)[:1500], file=sys.stderr)
    elif error_lines:
        extra_errs = [line for line in error_lines if not _MISSING_RE.search(line)]
        if extra_errs:
            print("  " + "\n  ".join(extra_errs)[:1000], file=sys.stderr)

    last_lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()][-1:]
    for line in last_lines:
        print("  " + line, file=sys.stderr)

    market = _detect_market(bundle_path)
    dst_hint = (
        f"skills/3r-framework/markets/{market}/requirements.md"
        if market
        else "skills/3r-framework/markets/<cn|hk|us>/requirements.md"
    )
    print(
        f"  差集怎么算：python3 ../invest-shared/scripts/requirements_diff.py {bundle_path} "
        f"--src <生产者需求单> --dst {dst_hint}",
        file=sys.stderr,
    )
    return False, proc.stdout


def _resolve_bundle_calc_args(
    bundle_path: Path,
    fx_override: float | None = None,
    shares_override: float | None = None,
) -> tuple[list[str], float | None]:
    """Derive exact `--fx`, `--shares`, and `--mv-base` args for `gold_content.py` when determinable."""
    try:
        doc = load_bundle(bundle_path)
    except Exception:
        return [], fx_override
    meta = doc.get("meta") or {}
    mkt = normalize_market(meta.get("market"))
    ccy = (meta.get("currency") or "").strip().upper()
    if not ccy:
        from _common import get_market_spec
        ccy = get_market_spec(mkt)["default_currency"]
    qccy = (quote_currency(meta) or ccy).strip().upper()

    eff_fx = fx_override if (fx_override is not None and fx_override > 0) else None
    if eff_fx is None and qccy != ccy:
        eff_fx = extract_fx_rate(doc)

    eff_shares = shares_override if (shares_override is not None and shares_override > 0) else None
    if eff_shares is None:
        _, latest_sh = latest(doc, "total_shares")
        if isinstance(latest_sh, (int, float)) and latest_sh > 0:
            eff_shares = float(latest_sh)
        else:
            sh_ser = [(p, v) for p, v in series(doc, "total_shares") if isinstance(v, (int, float)) and v > 0]
            if sh_ser:
                eff_shares = float(sh_ser[-1][1])

    gc_args: list[str] = []
    if eff_shares is not None and eff_shares > 0:
        gc_args.extend(["--shares", str(int(round(eff_shares))) if eff_shares > 100 else str(eff_shares)])
    if qccy != ccy and eff_fx is not None and eff_fx > 0:
        gc_args.extend(["--fx", f"{eff_fx:.6f}"])

    if qccy == ccy or (eff_fx is not None and eff_fx > 0):
        nps = fy(doc, "parent_net_profit")
        ocfs = fy(doc, "operating_cash_flow")
        sh_fys = fy(doc, "total_shares")
        yrs = sorted(set(nps) & set(ocfs))
        if yrs and yrs[0] in sh_fys and sh_fys[yrs[0]] > 0:
            c0, _ = year_end_close(doc, yrs[0])
            if isinstance(c0, (int, float)) and c0 > 0:
                mv0_yi = float(c0) * float(sh_fys[yrs[0]]) * (eff_fx or 1.0) / YI
                gc_args.extend(["--mv-base", f"{yrs[0]}:{mv0_yi:.2f}"])

    return gc_args, eff_fx


def _load_run_logger():
    try:
        import market_specs  # noqa: E402
        rl_path = market_specs.require_shared_scripts_dir() / "run_logger.py"
    except Exception:
        return None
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


def run_core_calculators(
    bundle_path: Path,
    *,
    fx: float | None = None,
    shares: float | None = None,
    rf: float = 0.03,
) -> int:
    """按序运行 6 个核心纯包计算器并原样分段输出。"""
    t_total = time.monotonic()
    rl = _load_run_logger()
    logger = None
    if rl is not None:
        sym = ""
        per = ""
        try:
            doc_meta = json.loads(bundle_path.read_text(encoding="utf-8")).get("meta") or {}
            sym = str(doc_meta.get("code") or "")
            per = str(doc_meta.get("data_through") or "")
        except (OSError, ValueError):
            pass
        logger = rl.RunLogger(layer="calc", component="3r-framework.run_3r_check", symbol=sym, period=per)
    child_env = logger.child_env() if (logger is not None and logger.enabled) else None

    failed = []
    total = len(CORE_CALCULATORS)
    gc_extra, _ = _resolve_bundle_calc_args(bundle_path, fx_override=fx, shares_override=shares)
    parsed_mkt1: str | None = None

    for idx, (filename, label) in enumerate(CORE_CALCULATORS, 1):
        script = SCRIPT_DIR / filename
        print(f"\n{'=' * 18} [{idx}/{total}] {label} ({filename}) {'=' * 18}")
        cmd = [sys.executable, str(script), str(bundle_path)]
        if filename == "gold_content.py" and gc_extra:
            cmd.extend(gc_extra)
        elif filename == "roiic.py" and parsed_mkt1 is not None:
            cmd.extend(["--mkt1", parsed_mkt1])
        t_step = time.monotonic()
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=child_env,
        )
        step_ms = (time.monotonic() - t_step) * 1000.0
        if proc.stdout:
            print(proc.stdout.rstrip())
            if filename == "gold_content.py":
                m_mkt1 = re.search(r"留存\$1\(FCF主口径\):\s*(-?\d+(?:\.\d+)?)", proc.stdout)
                if m_mkt1:
                    parsed_mkt1 = m_mkt1.group(1)
        if proc.stderr:
            print(proc.stderr.rstrip(), file=sys.stderr)
        if logger is not None and logger.enabled:
            logger.emit(
                "calc.step",
                level="INFO" if proc.returncode == 0 else "ERROR",
                status="ok" if proc.returncode == 0 else "fail",
                reason_code="" if proc.returncode == 0 else "SUBPROCESS_FAILED",
                duration_ms=step_ms,
                detail={"script": filename, "exit_code": proc.returncode},
            )
        if proc.returncode != 0:
            failed.append((filename, proc.returncode))
            print(f"[失败] {filename} 退出码 {proc.returncode}", file=sys.stderr)

    if failed:
        summary = ", ".join(f"{name}(exit {code})" for name, code in failed)
        print(f"\n[汇总] {len(failed)}/{total} 个核心计算器失败：{summary}", file=sys.stderr)
        if logger is not None and logger.enabled:
            logger.emit(
                "calc.3r_check",
                level="ERROR",
                status="fail",
                reason_code="SUBPROCESS_FAILED",
                duration_ms=(time.monotonic() - t_total) * 1000.0,
                metrics={"total": total, "failed_count": len(failed), "rf": rf},
                detail={"failed": [f"{n}:{c}" for n, c in failed]},
            )
        return 1
    print(f"\n[汇总] {total}/{total} 个核心计算器全部完成。")
    combs_res = _print_combs_15x_crosscheck(bundle_path, fx=fx, shares=shares, rf=rf)
    if logger is not None and logger.enabled:
        red_flags = list((combs_res or {}).get("red_flags") or [])
        logger.emit(
            "calc.3r_check",
            level="WARN" if red_flags else "INFO",
            status="warn" if red_flags else "ok",
            duration_ms=(time.monotonic() - t_total) * 1000.0,
            metrics={"total": total, "failed_count": 0, "rf": rf, "red_flag_count": len(red_flags)},
            detail={
                "bucket": (combs_res or {}).get("bucket"),
                "quality_tier": (combs_res or {}).get("quality_tier"),
                "red_flags": red_flags,
            },
        )
    return 0


def _print_combs_15x_crosscheck(
    bundle_path: Path,
    *,
    fx: float | None = None,
    shares: float | None = None,
    rf: float = 0.03,
) -> dict | None:
    """Print non-fatal parallel Combs 15x normalized operating FCF cross-check anchor."""
    print(f"\n{'=' * 12} [补充] 巴菲特/康姆斯 15x 归一化经营 FCF 交叉校验 {'=' * 12}")
    try:
        import combs_fcf_screen  # noqa: E402
        doc = load_bundle(bundle_path)
        sh_yi = (float(shares) / YI) if (shares is not None and shares > 0) else None
        res = combs_fcf_screen.screen_bundle(
            doc, rf_10y=rf, fx_override=fx, shares_override_yi=sh_yi, source_path=str(bundle_path),
        )
        flags = ", ".join(res["red_flags"]) if res["red_flags"] else "无"
        fs_note = ""
        if res.get("fin_sub_net_lending_yi") is not None and res["fin_sub_net_lending_yi"] > 0:
            abs_s = f"{res['fin_sub_absorbed_deposits_yi']:.2f}" if res.get("fin_sub_absorbed_deposits_yi") is not None else "0.00(缺省)"
            fs_note = (
                f" | 财司净拆出=+{res['fin_sub_net_lending_yi']:.2f}亿"
                f"(拆出{res['fin_sub_lending_funds_yi']:.2f}-吸存{abs_s})"
            )
        print(
            f"分桶={res['bucket']} | 档位={res['quality_tier']} | 护城河={res['moat_status']} | "
            f"归一化经营FCF={res['e_op_c_yi']} | 12x击球线={res['watch_12x_quote']} | "
            f"合理上限({res['buy_mult']}x)={res['fair_buy_line_quote']} | 15x上限={res['cap_15x_quote']} | "
            f"红灯={flags}{fs_note}"
        )
        for h_code, h_msg in (res.get("red_flag_hints") or {}).items():
            print(f"  [排查提示] {h_code}: {h_msg}")
        return res
    except Exception as exc:
        print(f"交叉校验跳过：{exc}")
        return None


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("bundle", help="数据包 bundle.json 路径")
    ap.add_argument(
        "--check-only",
        action="store_true",
        help="只跑分市场预检，不执行下游核心计算器",
    )
    ap.add_argument(
        "--skip-validate",
        action="store_true",
        help="跳过分市场需求单预检（默认开启；跳过后允许带缺口降级继续跑）",
    )
    ap.add_argument("--fx", type=float, default=None, help="可选行情→报表汇率（默认自动从包读取）")
    ap.add_argument("--shares", type=float, default=None, help="可选最新总股本（股，默认取包内最新非空期）")
    ap.add_argument("--rf", type=float, default=0.03, help="无风险利率（用于 Combs 15x 交叉校验，默认 0.03；美股可传 0.042）")
    args = ap.parse_args()
    bundle_path = Path(args.bundle)

    if not args.skip_validate:
        ok, stdout = preflight(bundle_path)
        if not ok:
            rl = _load_run_logger()
            if rl is not None:
                logger = rl.RunLogger(layer="calc", component="3r-framework.run_3r_check")
                if logger.enabled:
                    logger.emit(
                        "calc.preflight",
                        level="ERROR",
                        status="fail",
                        reason_code="VALIDATION_FAILED",
                        detail={"bundle": str(bundle_path)},
                    )
            return 2
        if stdout.strip():
            print(stdout.rstrip())
        if args.check_only:
            return 0
    else:
        print("[预检] 已按 --skip-validate 跳过分市场需求单预检（带缺口降级模式）。", file=sys.stderr)
        if args.check_only:
            return 0

    return run_core_calculators(bundle_path, fx=args.fx, shares=args.shares, rf=args.rf)


if __name__ == "__main__":
    raise SystemExit(main())
