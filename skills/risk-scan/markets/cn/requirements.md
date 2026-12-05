# risk-scan A 股（cn）数据需求单

> 适用市场：`meta.market == "cn"`（沪深北 A 股，CAS 准则，十年 FY 序列 + 最新期 + `market_series`）。
> 统一校验入口：`python3 scripts/validate_market.py <bundle.json>`（自动路由到本文件，等价于 `python3 ../invest-shared/scripts/validate_bundle.py <bundle.json> --requirements markets/cn/requirements.md`）。
> 字段字典与契约见 `../../../invest-shared/standard-fields.json` 与 `../../../invest-shared/data-bundle.md`；完整科目缺失处置与备包知识见 `../../data-requirements.md`。

```json
{
  "required": [
    {"field": "operating_revenue", "min_periods": 10, "severity": "blocking"},
    {"field": "operating_cost", "min_periods": 10, "severity": "blocking"},
    {"field": "operating_profit", "min_periods": 10, "severity": "blocking"},
    {"field": "net_profit", "min_periods": 10, "severity": "blocking"},
    {"field": "parent_net_profit", "min_periods": 10, "severity": "blocking"},
    {"field": "operating_cash_flow", "min_periods": 10, "severity": "blocking"},
    {"field": "investing_cash_flow", "min_periods": 10, "severity": "blocking"},
    {"field": "financing_cash_flow", "min_periods": 10, "severity": "blocking"},
    {"field": "capital_expenditure", "min_periods": 10, "severity": "blocking"},
    {"field": "cash_and_equivalents", "min_periods": 10, "severity": "blocking"},
    {"field": "accounts_receivable", "min_periods": 10, "severity": "blocking"},
    {"field": "inventory", "min_periods": 10, "severity": "blocking"},
    {"field": "accounts_payable", "min_periods": 10, "severity": "blocking"},
    {"field": "current_assets", "min_periods": 10, "severity": "blocking"},
    {"field": "current_liabilities", "min_periods": 10, "severity": "blocking"},
    {"field": "total_assets", "min_periods": 10, "severity": "blocking"},
    {"field": "total_liabilities", "min_periods": 10, "severity": "blocking"},
    {"field": "total_equity", "min_periods": 10, "severity": "blocking"},
    {"field": "parent_equity", "min_periods": 10, "severity": "blocking"},
    {"field": "interest_bearing_debt", "min_periods": 10, "severity": "blocking"},
    {"field": "total_shares", "min_periods": 1, "need_yoy_base": false, "severity": "blocking"},
    {"field": "close", "min_periods": 1, "need_yoy_base": false, "severity": "blocking"},
    {"field": "sell_expense", "min_periods": 10, "severity": "degraded"},
    {"field": "admin_expense", "min_periods": 10, "severity": "degraded"},
    {"field": "finance_expense", "min_periods": 10, "severity": "degraded"},
    {"field": "rd_expense", "min_periods": 3, "severity": "degraded"},
    {"field": "tax_surcharge", "min_periods": 10, "severity": "degraded"},
    {"field": "interest_expense", "min_periods": 10, "severity": "degraded"},
    {"field": "total_profit", "min_periods": 10, "severity": "degraded"},
    {"field": "income_tax", "min_periods": 10, "severity": "degraded"},
    {"field": "minority_interest_income", "min_periods": 10, "severity": "degraded"},
    {"field": "deduct_profit", "min_periods": 10, "severity": "degraded"},
    {"field": "cash_from_sales", "min_periods": 10, "severity": "degraded"},
    {"field": "dividends_paid", "min_periods": 10, "severity": "degraded"},
    {"field": "contract_assets", "min_periods": 10, "severity": "degraded"},
    {"field": "prepayment", "min_periods": 10, "severity": "degraded"},
    {"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 10, "severity": "degraded"},
    {"field": "other_receivables", "min_periods": 10, "severity": "degraded"},
    {"field": "goodwill", "min_periods": 10, "severity": "degraded"},
    {"field": "fixed_assets", "min_periods": 10, "severity": "degraded"},
    {"field": "construction_in_progress", "min_periods": 10, "severity": "degraded"},
    {"field": "minority_interest_equity", "min_periods": 10, "severity": "degraded"},
    {"field": "short_term_debt", "min_periods": 10, "severity": "degraded"}
  ],
  "optional": [
    "total_revenue", "gross_profit", "other_income", "investment_income",
    "fair_value_change", "asset_impairment_loss", "credit_impairment_loss", "goodwill_impairment",
    "non_operating_income", "non_operating_expense", "interest_income", "basic_eps", "diluted_eps",
    "depreciation_amortization", "buyback_paid", "taxes_paid", "interest_paid",
    "adv_receipts", "notes_receivable", "notes_payable",
    "other_current_assets", "long_term_deferred_expenses", "intangible_assets", "long_term_investment",
    "non_current_assets", "non_current_liabilities_due_1y", "long_term_debt", "bond_payable",
    "accounts_receivable_related_party", "accounts_payable_related_party",
    "market_cap", "circ_market_cap", "circ_shares", "dividend_per_share"
  ],
  "market_series": [
    {"metric": "close", "min_points": 60, "freq": ["daily", "weekly"]}
  ]
}
```

## A 股核心口径说明

1. **分母严格用 `operating_revenue`**：A 股集团报表 `total_revenue`（营业总收入）可能包含财务子公司利息收入，毛利率、费用率、收现比、周转率等比率分母一律用 `operating_revenue`，绝不拿 `total_revenue` 顶替；`total_revenue` 放 `optional` 供对照。
2. **收现比直接法（基准 1.13）**：A 股现金流量表直接法披露 `cash_from_sales`（销售商品、提供劳务收到的现金），R014 收现比主口径为 `cash_from_sales ÷ operating_revenue`（含 13% 增值税基准 `1.13`）；缺项时降级走近似法并标注「近似」。
3. **扣非净利润 `deduct_profit` 与核心利润费用五项**：`deduct_profit` 为 A 股专属（R016/R017 扣非占比），核心利润费用侧为拆分口径（`tax_surcharge` + `sell_expense` + `admin_expense` + `rd_expense` + `interest_expense` 正值），严禁使用美股合并 `sga_expense`。
4. **合同资产与预收**：`contract_assets` 与 `accounts_receivable` 联合排查隐性让价；客户预收按 `any_of(contract_liab|deferred_revenue)` 备齐 10 期（A 股多为 `contract_liab`，可配 `adv_receipts`）。
