#!/usr/bin/env python3
"""五条会计恒等式硬闸模块（毛利勾稽 / 归属切割 / 股数勾稽 / 分部加总 / FCF）。"""
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))
import market_specs  # noqa: E402

_SHARED_SCRIPTS = market_specs.require_shared_scripts_dir()
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))
from bundle_io import (  # noqa: E402
    PERIOD_NAMES,
    canonical_period,
    parse_period,
    period_key,
    prev_year,
    resolve_period,
    revenue_for_ratios,
    scale_factor,
    series,
)
from _calc_core import (  # noqa: E402
    CAPEX_FIELD,
    FCF_FIELD,
    IDENTITY_EQ,
    IDENTITY_SEGMENT_TOL_REL,
    IDENTITY_SHARES_TOL_REL,
    IDENTITY_TOL_ABS,
    IDENTITY_TOL_REL,
    SHARES_WA_FIELD,
    _first_known_cell,
    _is_derived,
    _same_order_keys,
)

def _identity_result_rows_unusable(reason):
    """五条恒等式统一给 SKIP（连单位都换算不了时用，五条都判不了）。"""
    return [{"no": n, "eq": IDENTITY_EQ[n], "status": "SKIP", "left": None, "right": None,
             "diff": None, "tol": None, "reason": reason} for n in sorted(IDENTITY_EQ)]


def _money_tol(right):
    """金额类容差：max(0.5%, 1 百万本位币)。"""
    return max(abs(right) * IDENTITY_TOL_REL, IDENTITY_TOL_ABS)



def _segment_revenue_sum(doc, period, currency):
    """该期 `segments` 收入合计（本位币基本单位）→ (合计, 用了几行)；无数据 → (None, 0)。

    `is_sub: true` 的子项不计入（会重复计数）；单位取不到的行走不到就跳过，不按 0 计。
    """
    segments = doc.get("segments") if isinstance(doc, dict) else None
    if not isinstance(segments, dict) or not isinstance(currency, str) or not currency:
        return None, 0
    key = resolve_period(segments, period or "")
    if key is None:
        return None, 0
    total, used = 0.0, 0
    for row in segments.get(key) or []:
        if not isinstance(row, dict) or row.get("is_sub"):
            continue
        rev = row.get("revenue") if isinstance(row.get("revenue"), dict) else {}
        value = rev.get("v")
        if value is None:
            continue
        try:
            factor = scale_factor(rev.get("unit") or "", currency)
        except (ValueError, TypeError):
            continue
        total += value * factor
        used += 1
    return (total, used) if used else (None, 0)


def check_identities(doc, bundle, period):
    """五条会计恒等式硬校验（只判 `period` 这一期）。返回按编号升序的结果清单。

    每条：`{no, eq, status(PASS/FAIL/SKIP), left, right, diff, tol, reason}`。
    判据（细则见 references/rules-numeric.md §14）：
    - 容差：金额类 max(0.5%, 1 百万本位币)；股数类 1%；分部加总 3%（比例都对右值取）；
    - 缺输入 → SKIP（不算失败，但必须打印原因）；派生值（`derived:true` / note 标「推算」）不能自证 → SKIP；
    - 期间取值与核验段同一套（`_same_order_keys`），单位一律换算成本位币基本单位（元 / 股）。
    - 恒等式 ⑤ 的右值是**包内独立披露的 FCF**（`free_cash_flow`，standard-fields 里没有该字段）：
      包内没有 → 缺任一项 → SKIP，绝不拿「ocf−|capex| 现算的同一个值」自证。
    """
    meta = ((bundle or {}).get("meta") or {})
    currency = meta.get("currency")
    if not isinstance(currency, str) or not currency:
        return _identity_result_rows_unusable("meta.currency 缺失（无法换算单位）")
    keys = _same_order_keys(period) if period else []
    rows = []

    def add(no, status, left=None, right=None, tol=None, reason=None):
        diff = None if left is None or right is None else left - right
        rows.append({"no": no, "eq": IDENTITY_EQ[no], "status": status, "left": left, "right": right,
                     "diff": diff, "tol": tol, "reason": reason})

    def judge(no, left, right, tol):
        add(no, "PASS" if abs(left - right) <= tol else "FAIL", left, right, tol)

    # ① 毛利勾稽：revenue − cost ≈ gross_profit（只在披露了 gross_profit 时才判）
    rev, _rev_field = revenue_for_ratios(bundle, keys)
    cost, _cost_f, _cost_k = _first_known_cell(bundle, ("operating_cost",), keys)
    gross, gross_f, gross_k = _first_known_cell(bundle, ("gross_profit",), keys)
    if gross is None:
        add(1, "SKIP", reason="无 gross_profit 披露值（毛利勾稽无对账基准）")
    elif _is_derived(bundle, gross_f, gross_k):
        add(1, "SKIP", reason="gross_profit 由其他字段推算（自证无效）")
    elif rev is None or cost is None:
        add(1, "SKIP", reason="缺 revenue 或 operating_cost")
    else:
        assert rev is not None and cost is not None
        judge(1, rev - cost, gross, _money_tol(gross))

    # ② 归属切割：net_profit = parent_net_profit + minority_interest_income
    net, net_f, net_k = _first_known_cell(bundle, ("net_profit",), keys)
    parent, par_f, par_k = _first_known_cell(bundle, ("parent_net_profit",), keys)
    minority, mi_f, mi_k = _first_known_cell(bundle, ("minority_interest_income",), keys)
    missing = [name for name, value in (("net_profit", net), ("parent_net_profit", parent),
                                        ("minority_interest_income", minority)) if value is None]
    if missing:
        add(2, "SKIP", reason=f"缺 {'、'.join(missing)}")
    elif any(_is_derived(bundle, f, k) for f, k in ((net_f, net_k), (par_f, par_k), (mi_f, mi_k))):
        add(2, "SKIP", reason="净利/归母/少数股东损益含推算值（自证无效）")
    else:
        assert parent is not None and minority is not None and net is not None
        judge(2, parent + minority, net, _money_tol(net))

    # ③ 股数勾稽：parent_net_profit ÷ basic_eps ≈ weighted_avg_shares（容差 1%）
    eps, eps_f, eps_k = _first_known_cell(bundle, ("basic_eps",), keys)
    wa, wa_f, wa_k = _first_known_cell(bundle, (SHARES_WA_FIELD,), keys)
    if parent is None:
        add(3, "SKIP", reason="缺 parent_net_profit")
    elif eps is None:
        add(3, "SKIP", reason="缺 basic_eps")
    elif wa is None:
        add(3, "SKIP", reason="缺 weighted_avg_shares")
    elif _is_derived(bundle, wa_f, wa_k) or _is_derived(bundle, eps_f, eps_k):
        add(3, "SKIP", reason="加权平均股数由 EPS 反推（自证无效）")
    elif eps == 0:
        add(3, "SKIP", reason="basic_eps 为 0（分母为 0）")
    else:
        assert parent is not None and eps is not None and wa is not None
        judge(3, parent / eps, wa, abs(wa) * IDENTITY_SHARES_TOL_REL)

    # ④ 分部加总：Σ segment.revenue ≈ total_revenue（容差 3%）
    seg_sum, _seg_n = _segment_revenue_sum(doc, period, currency)
    total_rev, _tr_f, _tr_k = _first_known_cell(bundle, ("total_revenue",), keys)
    if seg_sum is None:
        add(4, "SKIP", reason="无 segments（该期没有分部数据）")
    elif total_rev is None:
        add(4, "SKIP", reason="缺 total_revenue")
    else:
        assert seg_sum is not None and total_rev is not None
        judge(4, seg_sum, total_rev, abs(total_rev) * IDENTITY_SEGMENT_TOL_REL)

    # ⑤ FCF：fcf = operating_cash_flow − |capital_expenditure|（现金口径；计提口径不得顶替）
    ocf, _ocf_f, _ocf_k = _first_known_cell(bundle, ("operating_cash_flow",), keys)
    capex, capex_f, capex_k = _first_known_cell(bundle, (CAPEX_FIELD,), keys)
    fcf, fcf_f, fcf_k = _first_known_cell(bundle, (FCF_FIELD,), keys)
    if ocf is None:
        add(5, "SKIP", reason="缺 operating_cash_flow")
    elif capex is None:
        add(5, "SKIP", reason="缺 capital_expenditure（现金口径；不拿计提口径顶替）")
    elif _is_derived(bundle, capex_f, capex_k):
        add(5, "SKIP", reason="capital_expenditure 由其他字段推算（自证无效）")
    elif fcf is None:
        add(5, "SKIP", reason="包内无 free_cash_flow 独立披露值（缺任一项）")
    elif _is_derived(bundle, fcf_f, fcf_k):
        add(5, "SKIP", reason="free_cash_flow 由其他字段推算（自证无效）")
    else:
        assert ocf is not None and capex is not None and fcf is not None
        judge(5, ocf - abs(capex), fcf, _money_tol(fcf))
    return rows


def _identity_num(value):
    return "None" if value is None else f"{value:.2f}"


def identity_line(row):
    """单条恒等式输出行：SKIP 只打原因；PASS/FAIL 打 `左值/右值/差/容差`（FAIL 格式由任务书固定）。"""
    if row["status"] == "SKIP":
        return f"SKIP {row['no']} {row['reason']}"
    return (f"{row['status']} {row['no']} {row['eq']} 左值={_identity_num(row['left'])} "
            f"右值={_identity_num(row['right'])} 差={_identity_num(row['diff'])} "
            f"容差={_identity_num(row['tol'])}")


def print_identities(rows, period):
    """恒等式段：追加在全部既有输出之后（不改动前面任何一行打印）。"""
    print("\n== 会计恒等式（硬闸） ==")
    print(f"期间 {period or '（未指定）'}；单位=本位币基本单位（金额 元 / 股数 股）；"
          f"容差 金额 max(0.5%, 1,000,000) / 股数 1% / 分部 3%")
    for row in rows:
        print(identity_line(row))

