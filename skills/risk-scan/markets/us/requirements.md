# risk-scan 美股（us）数据需求单

> 适用市场：`meta.market == "us"`（NYSE / NASDAQ，US GAAP / 20-F IFRS，十年 FY 序列 + 最新期 + `market_series`）。
> 统一校验入口：`python3 scripts/validate_market.py <bundle.json>`（自动路由到本文件，等价于 `python3 ../invest-shared/scripts/validate_bundle.py <bundle.json> --requirements markets/us/requirements.md`）。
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
    {"field": "sga_expense", "min_periods": 10, "severity": "degraded"},
    {"field": "rd_expense", "min_periods": 3, "severity": "degraded"},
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
    "gross_profit", "interest_expense", "other_income", "investment_income",
    "fair_value_change", "asset_impairment_loss", "credit_impairment_loss", "goodwill_impairment",
    "non_operating_income", "non_operating_expense", "interest_income", "basic_eps", "diluted_eps",
    "depreciation_amortization", "buyback_paid", "taxes_paid", "interest_paid",
    "other_current_assets", "intangible_assets", "long_term_investment",
    "non_current_assets", "non_current_liabilities_due_1y", "long_term_debt", "bond_payable",
    "accounts_receivable_related_party", "accounts_payable_related_party",
    "market_cap", "circ_market_cap", "circ_shares", "dividend_per_share"
  ],
  "market_series": [
    {"metric": "close", "min_points": 60, "freq": ["daily", "weekly"]}
  ]
}
```

## 美股核心口径说明

1. **强制声明 `meta.fiscal_year_end`（MM-DD）**：美股财年常非 12 月（如 Apple `09-27`、Microsoft `06-30`、NVIDIA `01-26`）。`meta.market == "us"` 必须显式声明合法的 `meta.fiscal_year_end`（52/53 周财年可额外声明 `meta.fiscal_calendar: "52_53_week"`），由 `validate_market.py` 与 `validate_bundle.py` 双重强制拦截，缺之直接 exit 1。
2. **合并 SG&A 与利息口径**：美股利润表只列合并 `sga_expense`（`Selling, general and administrative`）与 `rd_expense`，无 `tax_surcharge` 与独立 `finance_expense`；净利息常并入 `Other income/(expense), net`，故 `interest_expense` 列为 `optional`（核心利润美股模式为 `sga`，不强扣缺失的 `tax_surcharge` / `interest_expense`）。**严禁与 `sell_expense`/`admin_expense` 同时填报**（会造成费用双扣，校验器直接判 ERROR）。
3. **近似法收现比（基准 1.0）**：美股现金流量表为间接法，不披露 `cash_from_sales`（也不设 A 股专属 `deduct_profit` / `contract_assets`）；R014 收现比改走近似法（`营收 − Δ应收 + Δ递延收入/合同负债` ÷ 营收，基准 `1.0`）并显式标注「近似法」。
4. **收入与预收口径**：收入优先 `total_revenue`（兼容旧包 `operating_revenue`）；预收按 `any_of(contract_liab|deferred_revenue)` 备齐 10 期（美股多列 `deferred_revenue`，须声明 `basis: "current"` 或 `"total"` 且全包一致）。
