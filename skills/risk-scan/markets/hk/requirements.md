# risk-scan 港股（hk）数据需求单

> 适用市场：`meta.market == "hk"`（香港联交所主板/创业板，HKFRS / IFRS 准则，十年 FY 序列 + 最新期 + `market_series`）。
> 统一校验入口：`python3 scripts/validate_market.py <bundle.json>`（自动路由到本文件，等价于 `python3 ../invest-shared/scripts/validate_bundle.py <bundle.json> --requirements markets/hk/requirements.md`）。
> 字段字典与契约见 `../../../invest-shared/standard-fields.json` 与 `../../../invest-shared/data-bundle.md`；完整科目缺失处置与备包知识见 `../../data-requirements.md`。

```json
{
  "required": [
    {"any_of": ["total_revenue", "operating_revenue"], "min_periods": 10, "severity": "blocking"},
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
    {"field": "interest_expense", "min_periods": 10, "severity": "degraded"},
    {"field": "total_profit", "min_periods": 10, "severity": "degraded"},
    {"field": "income_tax", "min_periods": 10, "severity": "degraded"},
    {"field": "minority_interest_income", "min_periods": 10, "severity": "degraded"},
    {"field": "dividends_paid", "min_periods": 10, "severity": "degraded"},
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
    "gross_profit", "other_income", "investment_income", "non_ifrs_net_profit",
    "fair_value_change", "asset_impairment_loss", "credit_impairment_loss", "goodwill_impairment",
    "non_operating_income", "non_operating_expense", "interest_income", "basic_eps", "diluted_eps",
    "depreciation_amortization", "buyback_paid", "taxes_paid", "interest_paid",
    "capital_expenditure_accrual", "term_deposits", "other_current_assets", "intangible_assets", "long_term_investment",
    "non_current_assets", "non_current_liabilities_due_1y", "long_term_debt", "bond_payable",
    "accounts_receivable_related_party", "accounts_payable_related_party",
    "market_cap", "circ_market_cap", "circ_shares", "dividend_per_share"
  ],
  "market_series": [
    {"metric": "close", "min_points": 60, "freq": ["daily", "weekly"]}
  ]
}
```

## 港股核心口径说明

1. **双币种与原币纪律**：中资港股财报本位币常为 `CNY`（如腾讯、农夫山泉），而港交所交易报价币种为 `HKD`；全包财务序列一律用年报原币（`meta.currency`），行情侧声明 `meta.quote_currency = "HKD"`，严禁将港元折算序列与原币报表混用。
2. **研发并入一般及行政开支**：港股无 `tax_surcharge` 科目；核心利润费用侧为 `sell_expense` + `admin_expense` + `rd_expense` + `interest_expense`（正值）。若原文将研发费用并入一般及行政开支（未单列），`rd_expense` 填 `null` 并在 `issues` 说明、禁自行拆分，计算核心利润时不重复扣减并记 note，有值则照常扣减。
3. **近似法收现比（基准 1.0）**：港股现金流量表为间接法，不披露 `cash_from_sales`（也不设 A 股专属 `deduct_profit` / `contract_assets`）；R014 收现比改走近似法（`营收 − Δ应收 + Δ递延收入/合同负债` ÷ 营收，基准 `1.0`）并显式标注「近似法」。
4. **收入与 CapEx 口径**：收入优先 `total_revenue`（兼容旧包 `operating_revenue`）；`capital_expenditure` 须取年报/中报 CFI 现金付款口径（購置物業、設備及器材 + 購置無形資產），季报若仅披露 MD&A 投入口径放 `capital_expenditure_accrual`（`optional`）并强制标 `(计提口径)`，禁混算。
