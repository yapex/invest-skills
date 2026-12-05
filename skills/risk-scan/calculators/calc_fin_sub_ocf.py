#!/usr/bin/env python3
"""含财务子公司集团的经营现金流还原计算器（纯标准库，Python 3.10 兼容）。

固化 references/financial-subsidiary-cashflow.md 四科目带符号还原公式（流入侧减、流出侧加）：
    OCF_adj = OCF
              - customer_deposits_net        # 客户存款和同业存放款项净增加额（流入侧）
              + customer_loans_net           # 客户贷款及垫款净增加额（流出侧）
              + central_bank_deposits_net    # 存放中央银行和同业款项净增加额（流出侧）
              + interbank_lending_net        # 拆出资金净增加额（流出侧）

验算基准（茅台 2026 前三季，亿元）：
    ocf=840.59, customer_deposits_net=-7.75, customer_loans_net=-11.78,
    central_bank_deposits_net=-227.15, interbank_lending_net=2.00
    -> ocf_adjusted == 611.41

纪律：
- 严禁把缺失（None / NaN）静默当 0；调用方显式确认某科目不存在时传 0.0。
"""
import argparse
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union


COMPONENT_KEYS = (
    "customer_deposits_net",
    "customer_loans_net",
    "central_bank_deposits_net",
    "interbank_lending_net",
)

_FY_STYLE_RE = re.compile(r"^FY(\d{4})(H[12]|Q[1-4])?$")
_LEGACY_STYLE_RE = re.compile(r"^(\d{4})(FY|H[12]|Q[1-4])$")
_BARE_YEAR_RE = re.compile(r"^(\d{4})$")

# 换算到「亿」的乘数：值 * factor = 亿
_BASIC_CURRENCIES = frozenset({"CNY", "HKD", "USD", "JPY", "EUR", "GBP", "BASIC", "YUAN", "元"})


def _require_number(name: str, val: Any) -> float:
    """要求非 None、非 bool、非 NaN/inf 的有限数值；否则抛 ValueError（绝不静默按 0）。"""
    if val is None or isinstance(val, bool):
        raise ValueError(f"参数 {name!r} 缺失（不允许 None/布尔值，确认科目不存在请显式传 0.0）")
    try:
        f = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"参数 {name!r} 不是有效数值：{val!r}") from exc
    if math.isnan(f) or math.isinf(f):
        raise ValueError(f"参数 {name!r} 为 NaN/inf，拒绝按 0 填补")
    return f


def _canonical_period(period: str) -> str:
    """兼容旧键（2026Q3 / 2025FY / 2025）与财年键（FY2026Q3 / FY2025），统一归一为 FY 键。"""
    s = str(period or "").strip()
    if _FY_STYLE_RE.match(s):
        return s
    m = _LEGACY_STYLE_RE.match(s)
    if m:
        year, suf = m.group(1), m.group(2)
        return f"FY{year}" if suf == "FY" else f"FY{year}{suf}"
    m = _BARE_YEAR_RE.match(s)
    if m:
        return f"FY{m.group(1)}"
    return s


def _unit_to_yi_factor(unit: Optional[str]) -> float:
    """将 unit 换算为「亿」的乘数；缺省 unit 视作 'yi'（亿）。"""
    if unit is None or not str(unit).strip():
        return 1.0
    raw = str(unit).strip()
    low = raw.lower()
    up = raw.upper()
    if low in ("yi", "亿") or low.endswith("_yi"):
        return 1.0
    if low == "bn" or low.endswith("_bn"):
        return 10.0  # 1 billion = 10 亿
    if low == "mn" or low.endswith("_mn"):
        return 0.01  # 100 million = 1 亿
    if low == "k" or low.endswith("_k"):
        return 1e-5  # 100,000 thousand = 1 亿
    if up in _BASIC_CURRENCIES:
        return 1e-8  # 基本货币单位 → 亿
    raise ValueError(f"不支持的金额单位 {unit!r}（支持 yi / *_mn / *_bn / *_k / CNY / HKD / USD 等）")


def adjust_ocf(
    ocf: Any,
    customer_deposits_net: Any = 0.0,
    customer_loans_net: Any = 0.0,
    central_bank_deposits_net: Any = 0.0,
    interbank_lending_net: Any = 0.0,
) -> Dict[str, Any]:
    """按四科目带符号还原财务子公司对合并经营现金流的扰动（流入侧减、流出侧加）。"""
    ocf_f = _require_number("ocf", ocf)
    dep_f = _require_number("customer_deposits_net", customer_deposits_net)
    loan_f = _require_number("customer_loans_net", customer_loans_net)
    cb_f = _require_number("central_bank_deposits_net", central_bank_deposits_net)
    ib_f = _require_number("interbank_lending_net", interbank_lending_net)

    ocf_adj = ocf_f - dep_f + loan_f + cb_f + ib_f
    return {
        "ocf_reported": round(ocf_f, 4),
        "ocf_adjusted": round(ocf_adj, 4),
        "delta": round(ocf_adj - ocf_f, 4),
        "components": {
            "customer_deposits_net": round(dep_f, 4),
            "customer_loans_net": round(loan_f, 4),
            "central_bank_deposits_net": round(cb_f, 4),
            "interbank_lending_net": round(ib_f, 4),
        },
    }


def load_fin_sub_file(path: Union[str, Path]) -> Dict[str, Dict[str, Any]]:
    """读取财务子公司四科目明细 JSON，自动换算为「亿」并归一期间键（兼容旧键与 FY 键）。

    JSON 结构：{period: {customer_deposits_net, customer_loans_net,
                         central_bank_deposits_net, interbank_lending_net, unit?}}
    缺省 unit 为 'yi'（亿）；若为 CNY_mn / CNY 等基本/百万单位自动换算成亿。
    """
    p = Path(path)
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"财务子公司明细文件顶层必须是 JSON 对象（period -> 明细）：{p}")

    out: Dict[str, Dict[str, Any]] = {}
    for period, rec in raw.items():
        if not isinstance(rec, dict):
            raise ValueError(f"期间 {period!r} 的财务子公司明细必须是对象")
        unit = rec.get("unit", "yi")
        factor = _unit_to_yi_factor(unit)
        norm_period = _canonical_period(period)
        entry: Dict[str, Any] = {"unit": "yi", "source_unit": str(unit or "yi")}
        for key in COMPONENT_KEYS:
            if key not in rec:
                raise ValueError(
                    f"期间 {period!r} 缺少必填科目 {key!r}（确认该科目为 0 请显式填写 0.0）"
                )
            val = _require_number(f"{period}.{key}", rec[key])
            entry[key] = round(val * factor, 6)
        out[norm_period] = entry
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="含财务子公司集团 OCF 四科目还原计算器（流入侧减、流出侧加；纯标准库）",
    )
    ap.add_argument("--ocf", type=float, default=None, help="表观经营现金流净额")
    ap.add_argument("--customer-deposits-net", type=float, default=0.0,
                    help="客户存款和同业存放款项净增加额（流入侧，扣减）")
    ap.add_argument("--customer-loans-net", type=float, default=0.0,
                    help="客户贷款及垫款净增加额（流出侧，加回）")
    ap.add_argument("--central-bank-deposits-net", type=float, default=0.0,
                    help="存放中央银行和同业款项净增加额（流出侧，加回）")
    ap.add_argument("--interbank-lending-net", type=float, default=0.0,
                    help="拆出资金净增加额（流出侧，加回）")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = ap.parse_args(argv)

    if args.ocf is None:
        # 缺省跑茅台 2026Q3 基准验算（840.59 → 611.41）
        res = adjust_ocf(
            ocf=840.59,
            customer_deposits_net=-7.75,
            customer_loans_net=-11.78,
            central_bank_deposits_net=-227.15,
            interbank_lending_net=2.00,
        )
    else:
        res = adjust_ocf(
            ocf=args.ocf,
            customer_deposits_net=args.customer_deposits_net,
            customer_loans_net=args.customer_loans_net,
            central_bank_deposits_net=args.central_bank_deposits_net,
            interbank_lending_net=args.interbank_lending_net,
        )

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"表观 OCF {res['ocf_reported']:.2f} -> 还原 OCF {res['ocf_adjusted']:.2f} "
            f"(差额 {res['delta']:+.2f})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
