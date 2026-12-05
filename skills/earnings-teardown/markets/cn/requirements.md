# earnings-teardown A 股（cn）满血数据需求单

> 适用市场：`meta.market == "cn"`（沪深北 A 股，CAS 准则，Q1/H1/Q3/FY 均法定披露完整三表）。
> 统一校验入口：`python3 scripts/validate_market.py <bundle.json>`（自动路由到本文件，等价于 `python3 ../invest-shared/scripts/validate_bundle.py <bundle.json> --requirements markets/cn/requirements.md`）。
> 字段字典与契约见 `../../../invest-shared/standard-fields.json` 与 `../../../invest-shared/data-bundle.md`。

```json
{
  "required": [
    {"field": "total_revenue", "min_periods": 20, "severity": "degraded"},
    {"field": "operating_revenue", "min_periods": 12, "severity": "blocking"},
    {"field": "operating_cost", "min_periods": 12, "severity": "blocking"},
    {"field": "sell_expense", "min_periods": 12, "severity": "degraded"},
    {"field": "admin_expense", "min_periods": 12, "severity": "degraded"},
    {"field": "rd_expense", "min_periods": 3, "severity": "degraded"},
    {"field": "finance_expense", "min_periods": 12, "severity": "optional"},
    {"field": "interest_expense", "min_periods": 3, "severity": "degraded"},
    {"field": "tax_surcharge", "min_periods": 12, "severity": "degraded"},
    {"field": "operating_profit", "min_periods": 12, "severity": "optional"},
    {"field": "total_profit", "min_periods": 12, "severity": "optional"},
    {"field": "income_tax", "min_periods": 12, "severity": "optional"},
    {"field": "net_profit", "min_periods": 12, "severity": "optional"},
    {"field": "parent_net_profit", "min_periods": 20, "severity": "blocking"},
    {"field": "minority_interest_income", "min_periods": 12, "severity": "optional"},
    {"field": "basic_eps", "min_periods": 12, "severity": "degraded"},
    {"field": "diluted_eps", "min_periods": 12, "severity": "degraded"},
    {"field": "operating_cash_flow", "min_periods": 20, "severity": "blocking"},
    {"field": "investing_cash_flow", "min_periods": 12, "severity": "optional"},
    {"field": "financing_cash_flow", "min_periods": 12, "severity": "optional"},
    {"field": "capital_expenditure", "min_periods": 12, "severity": "degraded"},
    {"field": "cash_from_sales", "min_periods": 12, "severity": "optional"},
    {"field": "accounts_receivable", "min_periods": 3, "severity": "degraded"},
    {"field": "contract_assets", "min_periods": 3, "severity": "optional"},
    {"field": "inventory", "min_periods": 3, "severity": "degraded"},
    {"field": "contract_liab", "min_periods": 3, "severity": "degraded"},
    {"field": "fixed_assets", "min_periods": 3, "severity": "optional"},
    {"field": "construction_in_progress", "min_periods": 3, "severity": "optional"},
    {"field": "total_assets", "min_periods": 3, "severity": "blocking"},
    {"field": "total_liabilities", "min_periods": 3, "severity": "optional"},
    {"field": "total_equity", "min_periods": 3, "severity": "optional"},
    {"field": "parent_equity", "min_periods": 3, "severity": "blocking"},
    {"field": "minority_interest_equity", "min_periods": 3, "severity": "optional"},
    {"field": "cash_and_equivalents", "min_periods": 3, "severity": "optional"},
    {"field": "close", "min_periods": 1, "need_yoy_base": false, "severity": "optional"},
    {"field": "total_shares", "min_periods": 1, "need_yoy_base": false, "severity": "blocking"},
    {"field": "weighted_avg_shares", "min_periods": 3, "need_yoy_base": false, "severity": "degraded"}
  ],
  "optional": [
    "gross_profit", "deduct_profit", "investment_income", "other_income", "fair_value_change",
    "asset_impairment_loss", "credit_impairment_loss", "goodwill_impairment",
    "non_operating_income", "non_operating_expense", "interest_income",
    "depreciation_amortization", "goodwill", "prepayment", "other_receivables", "adv_receipts",
    "short_term_debt", "long_term_debt", "bond_payable", "interest_bearing_debt",
    "dividends_paid", "buyback_paid", "market_cap", "circ_shares"
  ]
}
```

## A 股核心口径与满血边界

1. **收入行严格用 `operating_revenue`**：A 股集团报表 `total_revenue`（营业总收入）可能包含财务子公司利息收入（如茅台差 20 亿级），绝不拿 `total_revenue` 顶替 `operating_revenue`；`total_revenue` 要 20 期用于 5 年趋势斜率，但 `operating_revenue` 为 `blocking` 硬门槛。
2. **满血 blocking（8 项，全报告期统一）**：`operating_revenue`、`operating_cost`、`parent_net_profit`、`operating_cash_flow`、`total_assets`、`parent_equity`、`total_shares` + 每期 `period_end`。A 股一季报、半年报、三季报、年报均法定披露完整三表，缺任一项直接阻断。
3. **核心利润费用五项**：`tax_surcharge`（税金及附加）+ `sell_expense`（销售费用）+ `admin_expense`（管理费用）+ `rd_expense`（研发费用）+ `interest_expense`（利息费用）。任一缺失 → 核心利润 N/A（不按 0 计）。`interest_expense` 在 `required` 里标 `degraded`（不是 blocking，但缺它核心利润整项不可算，输出会点名「取利润表『其中：利息费用』行」）——2026-12-04 三市场实跑把它从 `optional` 提上来。
4. **A 股专属科目**：
   - `cash_from_sales`（销售商品、提供劳务收到的现金）：用于收现比（含财务子公司集团判主业必看）。
   - `contract_assets`（合同资产）：与 `accounts_receivable` 联合排查隐性让价。
   - `deduct_profit`（扣非归母净利润）：虽列 `optional`（兼容老包），但 A 股拆解剔一次性必取，缺了须在 `issues` 点名并进「未答之问」。
5. **CapEx 口径**：仅认现金付款口径 `capital_expenditure`（现金流量表「购建固定资产、无形资产和其他长期资产支付的现金」），不适用港股计提口径。
