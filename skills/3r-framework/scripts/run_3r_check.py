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
import json
import re
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _common import SUPPORTED_MARKETS  # noqa: E402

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


def run_core_calculators(bundle_path: Path) -> int:
    """按序运行 6 个核心纯包计算器并原样分段输出。"""
    failed = []
    total = len(CORE_CALCULATORS)
    for idx, (filename, label) in enumerate(CORE_CALCULATORS, 1):
        script = SCRIPT_DIR / filename
        print(f"\n{'=' * 18} [{idx}/{total}] {label} ({filename}) {'=' * 18}")
        proc = subprocess.run(
            [sys.executable, str(script), str(bundle_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.stdout:
            print(proc.stdout.rstrip())
        if proc.stderr:
            print(proc.stderr.rstrip(), file=sys.stderr)
        if proc.returncode != 0:
            failed.append((filename, proc.returncode))
            print(f"[失败] {filename} 退出码 {proc.returncode}", file=sys.stderr)

    if failed:
        summary = ", ".join(f"{name}(exit {code})" for name, code in failed)
        print(f"\n[汇总] {len(failed)}/{total} 个核心计算器失败：{summary}", file=sys.stderr)
        return 1
    print(f"\n[汇总] {total}/{total} 个核心计算器全部完成。")
    return 0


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
    args = ap.parse_args()
    bundle_path = Path(args.bundle)

    if not args.skip_validate:
        ok, stdout = preflight(bundle_path)
        if not ok:
            return 2
        if stdout.strip():
            print(stdout.rstrip())
        if args.check_only:
            return 0
    else:
        print("[预检] 已按 --skip-validate 跳过分市场需求单预检（带缺口降级模式）。", file=sys.stderr)
        if args.check_only:
            return 0

    return run_core_calculators(bundle_path)


if __name__ == "__main__":
    raise SystemExit(main())
