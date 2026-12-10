#!/usr/bin/env python3
"""risk-scan Step 4.5 排险·偿债能力分析固化计算器（纯标准库，Python 3.10 兼容）。

严格按 SKILL.md Step 4.5 与 references/segments/02-solvency.md 公式与阈值计算：
- 短期偿债：现金比率 / 速动比率 / 流动比率
- 长期偿债：资产负债率 / 净负债率 / 利息保障倍数
- 现金流覆盖：经营现金流÷有息负债 / 经营现金流÷总负债 / 自由现金流 / 债务÷EBITDA（可选）

口径铁律：
- 缺值（None / NaN / inf）严禁按 0 填补；无法计算时 value=None、verdict="无法判断"。
- 利息费用 <= 0 时利息保障倍数标 verdict="不适用"（避免除零或负利息误判）；
  有息负债 <= 0 时 OCF/有息负债标 verdict="不适用"。
- 判定档位仅使用六档中文：通过 / 关注 / 不合格 / 不适用 / 无法判断。
- 跨期排险红灯由 summarize_solvency_red_flags(rows) 汇总：
  1. 任一最新期或连续 ≥2 期利息保障倍数 < 1.0；
  2. 经营现金流÷有息负债 < 0 连续 ≥2 期；
  3. 现金比率 < 0.5 连续 ≥3 年（严格相邻年度）。
"""
import argparse
import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple


_INTERIM_RE = re.compile(r"(?:Q[1-4]|H[12])$", re.IGNORECASE)
_YEAR_RE = re.compile(r"(?:^FY)?(\d{4})(?:FY)?$", re.IGNORECASE)


def _num(x: Any) -> Optional[float]:
    """标量清洗：None / bool / NaN / inf 一律视作缺失（None），严禁填 0。"""
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return v


def _ratio_high_good(
    numer: Optional[float],
    denom: Optional[float],
    pass_gt: float,
    warn_ge: float,
) -> Dict[str, Any]:
    """越高越安全的比率（strict > pass_gt 通过；>= warn_ge 关注；< warn_ge 不合格）。"""
    if numer is None or denom is None or denom <= 0:
        return {"value": None, "verdict": "无法判断"}
    v = numer / denom
    if v > pass_gt:
        verdict = "通过"
    elif v >= warn_ge:
        verdict = "关注"
    else:
        verdict = "不合格"
    return {"value": round(v, 4), "verdict": verdict}


def _ratio_low_good(
    numer: Optional[float],
    denom: Optional[float],
    pass_lt: float,
    warn_le: float,
) -> Dict[str, Any]:
    """越低越安全的比率（< pass_lt 通过；<= warn_le 关注；> warn_le 不合格）。"""
    if numer is None or denom is None or denom <= 0:
        return {"value": None, "verdict": "无法判断"}
    v = numer / denom
    if v < pass_lt:
        verdict = "通过"
    elif v <= warn_le:
        verdict = "关注"
    else:
        verdict = "不合格"
    return {"value": round(v, 4), "verdict": verdict}


def solvency_metrics(
    cash: Any = None,
    accounts_receivable: Any = None,
    current_assets: Any = None,
    current_liabilities: Any = None,
    total_assets: Any = None,
    total_liabilities: Any = None,
    total_equity: Any = None,
    interest_bearing_debt: Any = None,
    operating_profit: Any = None,
    interest_expense: Any = None,
    operating_cash_flow: Any = None,
    capital_expenditure: Any = None,
    depreciation_amortization: Any = None,
    inventory: Any = None,
) -> Dict[str, Any]:
    """计算单期偿债能力指标与当期红灯。所有缺值（None/NaN）绝不按 0 填补。

    速动比率优先按标准口径 `(current_assets - inventory) / current_liabilities` 计算；
    当未提供 `inventory` 或 `current_assets` 时，回落至保守速动 `(cash + accounts_receivable) / current_liabilities`。
    """
    c = _num(cash)
    ar = _num(accounts_receivable)
    ca = _num(current_assets)
    cl = _num(current_liabilities)
    inv = _num(inventory)
    ta = _num(total_assets)
    tl = _num(total_liabilities)
    te = _num(total_equity)
    ibd = _num(interest_bearing_debt)
    op = _num(operating_profit)
    ie = _num(interest_expense)
    ocf = _num(operating_cash_flow)
    capex = _num(capital_expenditure)
    da = _num(depreciation_amortization)

    # 1. 短期偿债
    cash_ratio = _ratio_high_good(c, cl, pass_gt=1.0, warn_ge=0.5)
    if ca is not None and inv is not None:
        quick_numer: Optional[float] = ca - inv
    elif c is not None and ar is not None:
        quick_numer = c + ar
    else:
        quick_numer = None
    quick_ratio = _ratio_high_good(quick_numer, cl, pass_gt=1.5, warn_ge=1.0)
    current_ratio = _ratio_high_good(ca, cl, pass_gt=2.0, warn_ge=1.0)

    # 2. 长期偿债
    debt_to_asset = _ratio_low_good(tl, ta, pass_lt=0.5, warn_le=0.7)
    net_debt_numer = (ibd - c) if (ibd is not None and c is not None) else None
    net_debt_ratio = _ratio_low_good(net_debt_numer, te, pass_lt=0.5, warn_le=1.0)

    if ie is not None and ie <= 0:
        interest_coverage: Dict[str, Any] = {
            "value": None,
            "verdict": "不适用",
            "note": "无正向利息费用",
            "red_flag": False,
        }
    elif ie is None or op is None:
        interest_coverage = {
            "value": None,
            "verdict": "无法判断",
            "red_flag": False,
        }
    else:
        ic_val = op / ie
        if ic_val >= 5.0:
            ic_verdict = "通过"
        elif ic_val >= 1.5:
            ic_verdict = "关注"
        else:
            ic_verdict = "不合格"
        interest_coverage = {
            "value": round(ic_val, 4),
            "verdict": ic_verdict,
            "red_flag": ic_val < 1.0,
        }

    # 3. 现金流覆盖
    if ibd is not None and ibd <= 0:
        ocf_to_ibd: Dict[str, Any] = {
            "value": None,
            "verdict": "不适用",
            "note": "无有息负债",
            "negative_ocf_coverage": False,
        }
    elif ibd is None or ocf is None:
        ocf_to_ibd = {
            "value": None,
            "verdict": "无法判断",
            "negative_ocf_coverage": False,
        }
    else:
        oi_val = ocf / ibd
        if oi_val >= 0.2:
            oi_verdict = "通过"
        elif oi_val >= 0.1:
            oi_verdict = "关注"
        else:
            oi_verdict = "不合格"
        ocf_to_ibd = {
            "value": round(oi_val, 4),
            "verdict": oi_verdict,
            "negative_ocf_coverage": oi_val < 0.0,
        }

    ocf_to_debt = _ratio_high_good(ocf, tl, pass_gt=0.2, warn_ge=0.1)

    if ocf is not None and capex is not None:
        fcf_val = ocf - abs(capex)
        fcf: Dict[str, Any] = {
            "value": round(fcf_val, 4),
            "verdict": "通过" if fcf_val > 0.0 else "关注",
        }
    else:
        fcf = {"value": None, "verdict": "无法判断"}

    if tl is not None and op is not None and da is not None and (op + da) > 0:
        debt_to_ebitda: Dict[str, Any] = {
            "value": round(tl / (op + da), 4),
            "verdict": None,
        }
    else:
        debt_to_ebitda = {"value": None, "verdict": None}

    red_flags: List[str] = []
    if interest_coverage.get("red_flag"):
        red_flags.append("利息保障倍数<1")

    return {
        "cash_ratio": cash_ratio,
        "quick_ratio": quick_ratio,
        "current_ratio": current_ratio,
        "debt_to_asset": debt_to_asset,
        "net_debt_ratio": net_debt_ratio,
        "interest_coverage": interest_coverage,
        "ocf_to_ibd": ocf_to_ibd,
        "ocf_to_debt": ocf_to_debt,
        "fcf": fcf,
        "debt_to_ebitda": debt_to_ebitda,
        "red_flags": red_flags,
    }


def _row_label(row: Dict[str, Any], idx: int) -> str:
    p = row.get("period")
    return str(p) if p is not None else f"第{idx + 1}期"


def _is_annual_period(period: Any) -> bool:
    if period is None:
        return True
    s = str(period).strip()
    if not s:
        return True
    return _INTERIM_RE.search(s) is None


def _annual_year(period: Any) -> Optional[int]:
    if period is None:
        return None
    m = _YEAR_RE.match(str(period).strip())
    return int(m.group(1)) if m else None


def _consecutive_runs(
    items: List[Tuple[str, bool, Optional[int]]],
    check_year_adjacent: bool = False,
) -> List[List[str]]:
    """提取满足条件的严格连续段；check_year_adjacent=True 时要求相邻年度差为 1。"""
    runs: List[List[str]] = []
    cur: List[str] = []
    prev_year: Optional[int] = None
    for label, matched, year in items:
        if not matched:
            if cur:
                runs.append(cur)
                cur = []
            prev_year = None
            continue
        if (
            cur
            and check_year_adjacent
            and prev_year is not None
            and year is not None
            and year != prev_year + 1
        ):
            runs.append(cur)
            cur = [label]
        else:
            cur.append(label)
        prev_year = year
    if cur:
        runs.append(cur)
    return runs


def summarize_solvency_red_flags(rows: List[Dict[str, Any]]) -> List[str]:
    """跨期汇总 Step 4.5 与 02-solvency.md 排险红灯（输入 rows 按时间升序排列）。

    检查三条规则：
    1. 最新期或连续 ≥2 期利息保障倍数 < 1.0；
    2. 现金流覆盖（ocf_to_ibd < 0）连续 ≥2 期；
    3. 现金比率 < 0.5 连续 ≥3 年（仅计年度读数且严格相邻年度）。
    """
    if not rows:
        return []

    flags: List[str] = []

    # 1. 利息保障倍数 < 1.0：任一最新期或连续 ≥2 期
    ic_items: List[Tuple[str, bool, Optional[int]]] = []
    for idx, row in enumerate(rows):
        ic = row.get("interest_coverage") or {}
        ic_val = _num(ic.get("value"))
        hit = bool(ic.get("red_flag")) or (ic_val is not None and ic_val < 1.0)
        ic_items.append((_row_label(row, idx), hit, None))

    ic_runs = _consecutive_runs(ic_items, check_year_adjacent=False)
    ic_long_runs = [run for run in ic_runs if len(run) >= 2]
    for run in ic_long_runs:
        flags.append(f"利息保障倍数<1（连续{len(run)}期：{'、'.join(run)}）")

    latest_label, latest_ic_hit, _ = ic_items[-1]
    latest_in_long = any(latest_label in run for run in ic_long_runs)
    if latest_ic_hit and not latest_in_long:
        latest_val = (rows[-1].get("interest_coverage") or {}).get("value")
        flags.append(f"利息保障倍数<1（最新期 {latest_label}: {latest_val}）")

    # 2. ocf_to_ibd < 0 连续 ≥2 期（Step 4.5 现金流覆盖持续为负 → 排险红灯）
    ocf_items: List[Tuple[str, bool, Optional[int]]] = []
    for idx, row in enumerate(rows):
        oi = row.get("ocf_to_ibd") or {}
        oi_val = _num(oi.get("value"))
        hit = bool(oi.get("negative_ocf_coverage")) or (oi_val is not None and oi_val < 0.0)
        ocf_items.append((_row_label(row, idx), hit, None))

    for run in _consecutive_runs(ocf_items, check_year_adjacent=False):
        if len(run) >= 2:
            flags.append(
                f"现金流覆盖持续为负（OCF/有息负债<0 连续{len(run)}期：{'、'.join(run)}）"
            )

    # 3. cash_ratio < 0.5 连续 ≥3 年（02-solvency.md 维度否决规则）
    cr_items: List[Tuple[str, bool, Optional[int]]] = []
    for idx, row in enumerate(rows):
        period = row.get("period")
        if not _is_annual_period(period):
            continue
        cr = row.get("cash_ratio") or {}
        cr_val = _num(cr.get("value"))
        hit = cr_val is not None and cr_val < 0.5
        cr_items.append((_row_label(row, idx), hit, _annual_year(period)))

    for run in _consecutive_runs(cr_items, check_year_adjacent=True):
        if len(run) >= 3:
            flags.append(f"现金比率<0.5 连续{len(run)}年（{'、'.join(run)}）")

    return flags


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="risk-scan Step 4.5 排险·偿债能力分析单期试算（纯标准库，Python 3.10 兼容）",
    )
    ap.add_argument("--cash", type=float, default=None, help="货币资金")
    ap.add_argument("--accounts-receivable", type=float, default=None, help="应收账款")
    ap.add_argument("--current-assets", type=float, default=None, help="流动资产")
    ap.add_argument("--current-liabilities", type=float, default=None, help="流动负债")
    ap.add_argument("--total-assets", type=float, default=None, help="总资产")
    ap.add_argument("--total-liabilities", type=float, default=None, help="总负债")
    ap.add_argument("--total-equity", type=float, default=None, help="总权益")
    ap.add_argument("--interest-bearing-debt", type=float, default=None, help="有息负债")
    ap.add_argument("--operating-profit", type=float, default=None, help="营业利润")
    ap.add_argument("--interest-expense", type=float, default=None, help="利息费用")
    ap.add_argument("--operating-cash-flow", type=float, default=None, help="经营现金流净额")
    ap.add_argument("--capital-expenditure", type=float, default=None, help="资本开支")
    ap.add_argument("--depreciation-amortization", type=float, default=None, help="折旧及摊销（可选）")
    ap.add_argument("--inventory", type=float, default=None, help="存货（提供时速动比率按 (流动资产-存货)/流动负债 计算）")
    args = ap.parse_args(argv)

    res = solvency_metrics(
        cash=args.cash,
        accounts_receivable=args.accounts_receivable,
        current_assets=args.current_assets,
        current_liabilities=args.current_liabilities,
        total_assets=args.total_assets,
        total_liabilities=args.total_liabilities,
        total_equity=args.total_equity,
        interest_bearing_debt=args.interest_bearing_debt,
        operating_profit=args.operating_profit,
        interest_expense=args.interest_expense,
        operating_cash_flow=args.operating_cash_flow,
        capital_expenditure=args.capital_expenditure,
        depreciation_amortization=args.depreciation_amortization,
        inventory=args.inventory,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
