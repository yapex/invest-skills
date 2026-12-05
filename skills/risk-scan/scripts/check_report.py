#!/usr/bin/env python3
"""risk-scan 报告表达验收（SKILL.md §6.7 机械断言的可执行薄壳）。

用法（路径相对本 skill 目录）:
    python3 scripts/check_report.py <报告.md>

退出码 0 = 全部通过；1 = 有 FAIL。WARN 不影响退出码，但交付前要看完。
全部规则本体已收口至同目录 `report_assertions.py`（`check_format`）；本脚本作为薄壳
100% 保持原 CLI、stdout 输出格式、退出码与模块导出符号兼容。
"""
import importlib.util
import sys
from pathlib import Path


def _load_report_assertions():
    mod_name = "rs_report_assertions"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    module_path = Path(__file__).resolve().parent / "report_assertions.py"
    spec = importlib.util.spec_from_file_location(mod_name, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载断言模块：{module_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


_A = _load_report_assertions()

# Re-export 原有符号，保持外部 import 兼容
EMOJI = _A.EMOJI
BANNED = _A.BANNED
YEAR = _A.YEAR
YEAR_FY_PREFIX = _A.YEAR_FY_PREFIX
YEAR_FY_SUFFIX = _A.YEAR_FY_SUFFIX
JUDGE_WORDS = _A.JUDGE_WORDS
META_KEYS = _A.META_KEYS
CURRENCY = _A.CURRENCY
strip_parens = _A.strip_parens
year_key = _A.year_key
check_meta_front = _A.check_meta_front
check_currency = _A.check_currency
check_table = _A.check_table
check_format = _A.check_format


def main(path: str) -> int:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    bullets, fails, warns = check_format(lines)
    for msg in fails:
        print("FAIL", msg)
    for msg in warns:
        print("WARN", msg)
    print(f"\n判定条目 {bullets} 条 · FAIL {len(fails)} · WARN {len(warns)}")
    return 1 if fails else 0


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] in ("-h", "--help"):
        print("用法: check_report.py <报告.md>\n\n" + (__doc__ or "").strip())
        raise SystemExit(0)
    if len(sys.argv) != 2:
        print("用法: check_report.py <报告.md>")
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1]))
