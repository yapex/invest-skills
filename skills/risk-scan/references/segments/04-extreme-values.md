# 第四段：单字段极值排查（P0 / P1 / P2）

> 现行表达见 `references/output-format.md` §6.1；本段查单项指标绝对值极值。

## 所需字段与公式

- **字段**（`bundle.json` 十年）：`operating_cash_flow`、`net_profit`、`accounts_receivable`、`inventory`、`gross_profit`、`operating_revenue`/`total_revenue`、`total_assets`、`total_equity`、`goodwill`、`construction_in_progress`、`depreciation_amortization`、`capital_expenditure`、`sell_expense`+`admin_expense`+`rd_expense`、`long_term_deferred_expenses`、`interest_expense`、`parent_net_profit`、`parent_equity`；审计意见回年报原件查。
- **公式**：现金流/净利 `operating_cash_flow / net_profit`；应收或存货占营收/总资产；商誉/净资产 `goodwill / total_equity`；费用增速差 `Δoperating_expense% − Δrevenue%`；长期待摊/总资产 `long_term_deferred_expenses / total_assets`；资本开支/折旧 `capital_expenditure / depreciation_amortization`。

## 三级阈值与判定

| 级别 | 指标与阈值 | 风险判定 |
|---|---|---|
| **P0（直接排除）** | 现金流/净利连续 2 年 <1；应收 >营收 30% 或 >总资产 20%；存货 >营收 50% 或 >总资产 30%；毛利率单年突变 +10% 以上；非标准无保留审计意见 | 触发任一项 → 直接排除 |
| **P1（重点关注）** | 毛利率 >同行 20%；商誉 >30% 净资产；在建工程进度 <50% 持续 2 年；无理由变更折旧政策；费用增速 >营收增速 20%；长期待摊 >5% 总资产 | 触发 ≥3 项 → 重点关注（毛利率连续 2 年升或+10% 联动存货陷阱） |
| **P2（常规关注）** | ROE 连续 3 年 <10%；营收增速连续 3 年 <5%；利息保障倍数 <3；应收周转率连续 2 年降 >20%；存货周转率连续 2 年降或 <5 年均值 20%（联动存货陷阱）；资本开支/折旧 >2（过度投资） | 触发 ≥3 项 → 经营警示 |
