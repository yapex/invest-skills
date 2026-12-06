# 第二段：偿债能力分析（排险）

> 现行表达见 `references/output-format.md` §6.1；本文件为维度、公式与阈值细则。

## 字段与公式

- **字段**（`bundle.json` 十年）：`cash_and_equivalents`、`accounts_receivable`、`current_assets`、`current_liabilities`、`total_assets`、`total_liabilities`、`total_equity`、`interest_bearing_debt`、`operating_cash_flow`、`operating_profit`、`interest_expense`、`capital_expenditure`。
- **短期**：现金比率 `cash_and_equivalents / current_liabilities`；速动比率 `(cash_and_equivalents + accounts_receivable) / current_liabilities`（港股可用 `quick_ratio`）；流动比率 `current_assets / current_liabilities`。
- **长期**：资产负债率 `total_liabilities / total_assets`；净负债率 `(interest_bearing_debt − cash_and_equivalents) / total_equity`；利息保障倍数 `operating_profit / interest_expense`。
- **现金流覆盖**：OCF/债务 `operating_cash_flow / total_liabilities`；自由现金流 `operating_cash_flow − capital_expenditure`；债务/EBITDA `total_liabilities / (operating_profit + depreciation)`。

## 阈值与否决规则

| 指标 | 安全（通过） | 警惕（关注） | 危险（不合格） |
|---|---|---|---|
| 现金比率 | >1 | 0.5–1 | <0.5（连续 3 年 → ⛔ 排除） |
| 速动比率 / 流动比率 | >1.5 / >2 | 1–1.5 / 1–2 | <1 / <1 |
| 资产负债率 / 净负债率 | <50% / <50% | 50–70% / 50–100% | >70%（⛔ 排除）/ >100% |
| 利息保障倍数 | >5 | 3–5 | <3（<1 或连降触排险红灯 → ⛔ 排除） |
| 经营现金流/债务 | >20% | 10–20% | <10%（FCF 连续 2 年负为危险信号） |
