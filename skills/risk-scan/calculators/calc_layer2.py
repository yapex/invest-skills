"""risk-scan Layer 2 固化计算器（纯函数，全离线）。

覆盖 SKILL.md「Layer 2 — 穿透验证」的四个可固化模块：

- 核心利润 / 核心利润获现率（R055 / R062）
- 经营性资金优势（R063）
- 现金流量肖像八型（R058）
- 归属结构匹配（R065+）

口径铁律：
- 核心利润只扣「利息费用」科目正值，禁用「财务费用」整体——净现金型公司
  财务费用为负，整扣会把核心利润算虚高（SKILL.md 坑点 5）。
- 比率一律用财报原币自算，禁止拿二手已算好的结果。
- 缺值不按 0：参数传 None 表示该期缺字段（_to_float 内部按 0 做算术），调用方用
  treated_as_zero() 取到这些输入名后，必须在该指标行标 `⚠按0计` 且 verdict 降级为「不判」。
- 不依赖网络、不读写文件。每个参数可以是标量，也可以是 dict / pandas.Series；
  dict / Series 取「最后一个有效值」（需逐年判断时按期传标量逐次调用）。

CLI 示例（路径相对本 skill 目录；统一入口 calculators/run_bundle.py 已封装下面这一步）::

    python3 calculators/run_bundle.py <bundle.json> --json

    import sys; sys.path.insert(0, "calculators")  # 脚本无包结构，直接 from calc_layer2 import 会 ModuleNotFoundError
    from calc_layer2 import core_profit_cash_ratio
    core, ratio, verdict = core_profit_cash_ratio(
        rev=1741.4, cost=1000, tax_surcharge=20, sell=50, admin=80, rd=5,
        interest_exp=0, ocf=1600,
    )
"""
from __future__ import annotations

import math
from typing import Any

# R058 现金流量肖像八型：(符号组合) -> (名称, 是否列入排雷警示区)
PORTRAIT = {
    "+++": ("妖精型", True),
    "++-": ("老母鸡型", False),
    "+-+": ("蛮牛型", False),
    "+--": ("奶牛型", False),
    "---": ("大出血型", False),
    "--+": ("赌徒型", True),
    "-+-": ("混吃等死型", True),
    "-++": ("骗吃骗喝型", True),
}


def _to_float(x: Any) -> float:
    """标量 / dict / pandas.Series → float（取最后一个有效值，缺失按 0）。"""
    if x is None:
        return 0.0
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, dict):
        vals = list(x.values())
    else:  # pandas.Series / list / tuple
        try:
            vals = list(x)
        except TypeError:
            return float(x)
    for v in reversed(vals):
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if not math.isnan(f):
            return f
    return 0.0


def treated_as_zero(**inputs):
    """返回「按 0 计」的输入名清单（值为 None → 函数内 _to_float 按 0 处理）。

    缺值不得静默按 0 参与计算：调用方拿到非空清单时，必须在该指标行标 `⚠按0计`，
    并把 verdict 降级为「不判」而不是给分（缺应付账款按 0 → 资金优势系统性低估）。
    """
    return [k for k, v in inputs.items() if v is None]


def core_profit_cash_ratio(rev, cost, tax_surcharge, sell, admin, rd, interest_exp,
                           ocf, other_income: Any = 0.0, sga: Any = None):
    """核心利润与核心利润获现率（R055 / R062）。

    核心利润 = 营业收入 − 营业成本 − 税金及附加 − 费用侧
               − 研发费用 − 利息费用（只扣利息费用科目正值，禁扣财务费用整体）

    费用侧二选一（契约 data-bundle.md §4 / 需求单 markets 分档）：
      - 传了 `sga`（美股合并 SG&A，`sga_expense`）→ **只用 sga**，不再加 `sell`/`admin`
        （同一笔费用装两处就是双扣）；`sell`/`admin` 此时应为 None 或忽略；
      - 没传 `sga` → `sell + admin`（A 股/港股：销售费用 + 管理费用）。
    美股没有税金及附加/利息费用科目，调用方（run_bundle）对 `market == "us"` 传 0.0 而不是
    None——那是「科目不存在」，不是「缺值」，不该触发 `treated_as_zero` 的降级。

    核心利润获现率 = 经营现金流净额 ÷（核心利润 + 其他收益）
    判档：≥0.7 通过 / 0.5–0.7 关注 / <0.5 不合格。

    `other_income` 在这个公式里**不可省**：它在分母的加项上（核心利润 + 其他收益），
    漏掉它 = 换了一个分母。缺该字段时调用方必须按 `treated_as_zero` 把 verdict 降为「不判」
    并在输出里写明「缺 other_income，指标不判」——不许把它当 0 出分，也不许从必填清单里删掉。
    （`tax_surcharge` / `interest_expense` 同理，只是量级不同。）

    Returns:
        (core_profit, ratio, verdict)
    """
    fee = _to_float(sga) if sga is not None else (_to_float(sell) + _to_float(admin))
    core_profit = (
        _to_float(rev) - _to_float(cost) - _to_float(tax_surcharge)
        - fee - _to_float(rd) - _to_float(interest_exp)
    )
    denom = core_profit + _to_float(other_income)  # 分母含其他收益，缺它 = 换了一个分母
    if denom <= 0:
        return core_profit, float("nan"), "无法判断"
    ratio = _to_float(ocf) / denom
    if ratio >= 0.7:
        verdict = "通过"
    elif ratio >= 0.5:
        verdict = "关注"
    else:
        verdict = "不合格"
    return core_profit, ratio, verdict


def operating_funding_advantage(notes_payable, accounts_payable, contract_liab,
                                notes_recv, accounts_recv, prepayments,
                                contract_assets, rev):
    """经营性资金优势（R063）。

    优势 =（应付票据 + 应付账款 + 预收/合同负债）
          −（应收票据 + 应收账款 + 预付 + 合同资产）
    标准化 = 优势 ÷ 营业收入。

    Returns:
        (advantage, adv_ratio, label)；label：>0 占上下游资金 / <0 被上下游占用。
    """
    advantage = (
        _to_float(notes_payable) + _to_float(accounts_payable) + _to_float(contract_liab)
    ) - (
        _to_float(notes_recv) + _to_float(accounts_recv)
        + _to_float(prepayments) + _to_float(contract_assets)
    )
    rev_f = _to_float(rev)
    adv_ratio = advantage / rev_f if rev_f else float("nan")
    if advantage > 0:
        label = "占上下游资金"
    elif advantage < 0:
        label = "被上下游占用"
    else:
        label = "平衡"
    return advantage, adv_ratio, label


def cashflow_portrait(ocf, icf, cff):
    """现金流量肖像八型（R058），按经营/投资/筹资三段净额符号组合判型。

    Returns:
        (pattern, name, is_warning)；0 按「+」处理。
    """
    pattern = "".join("+" if _to_float(v) >= 0 else "-" for v in (ocf, icf, cff))
    name, is_warning = PORTRAIT[pattern]
    return pattern, name, is_warning


def attribution_structure_match(minority_pnl, total_net_profit,
                                minority_equity, total_equity):
    """归属结构匹配（R065+）：少数股东损益占比 vs 少数股东权益占比。

    pnl_share = 少数股东损益 ÷ 净利润总额
    eq_share  = 少数股东权益 ÷ 总权益
    gap_pp    =（eq_share − pnl_share）× 100

    判档：gap_pp ≥10pp，或少数股东损益为负且 |pnl_share|>2% → 不合格；
          gap_pp ≥5pp → 关注；其余 → 通过。

    Returns:
        (pnl_share, eq_share, gap_pp, verdict)；分母为 0 时全部 NaN + 无法判断。
    """
    pnl = _to_float(minority_pnl)
    net = _to_float(total_net_profit)
    eq = _to_float(minority_equity)
    teq = _to_float(total_equity)
    if net == 0 or teq == 0:
        nan = float("nan")
        return nan, nan, nan, "无法判断"
    pnl_share = pnl / net
    eq_share = eq / teq
    gap_pp = round((eq_share - pnl_share) * 100, 4)
    if gap_pp >= 10 or (pnl < 0 and abs(pnl_share) > 0.02):
        verdict = "不合格"
    elif gap_pp >= 5:
        verdict = "关注"
    else:
        verdict = "通过"
    return pnl_share, eq_share, gap_pp, verdict


if __name__ == "__main__":
    core, ratio, verdict = core_profit_cash_ratio(
        rev=1741.4, cost=1000, tax_surcharge=20, sell=50, admin=80, rd=5,
        interest_exp=0, ocf=1600,
    )
    print(f"核心利润 {core:.1f} · 获现率 {ratio:.2f} → {verdict}")

    adv, adv_ratio, label = operating_funding_advantage(
        notes_payable=80, accounts_payable=120, contract_liab=90,
        notes_recv=30, accounts_recv=50, prepayments=10, contract_assets=20, rev=1741.4,
    )
    print(f"经营性资金优势 {adv:.1f}（占营收 {adv_ratio:.1%}）→ {label}")

    print("现金流量肖像", cashflow_portrait(1600, -300, -100))
    print("归属结构匹配", attribution_structure_match(-5, 100, 20, 200))
