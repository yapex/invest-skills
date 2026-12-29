# risk-scan 数据需求单

> 契约见 `../invest-shared/data-bundle.md`，字段字典 `../invest-shared/standard-fields.json`（仅用 L1/L2 财报源）。
> **入口**：优先用 `python3 scripts/validate_market.py <bundle.json>`（按 `meta.market` 路由 `markets/{cn,hk,us}/requirements.md`），随后跑 `python3 calculators/run_bundle.py <bundle.json>`。

```json
{
  "required": [
    {"field": "operating_revenue", "min_periods": 10},
    {"field": "operating_cost", "min_periods": 10},
    {"field": "sell_expense", "min_periods": 10, "markets": ["cn", "hk"]},
    {"field": "admin_expense", "min_periods": 10, "markets": ["cn", "hk"]},
    {"field": "sga_expense", "min_periods": 10, "markets": ["us"]},
    {"field": "finance_expense", "min_periods": 10, "markets": ["cn", "hk"]},
    {"field": "rd_expense", "min_periods": 3},
    {"field": "tax_surcharge", "min_periods": 10, "markets": ["cn"]},
    {"field": "interest_expense", "min_periods": 10},
    {"field": "operating_profit", "min_periods": 10},
    {"field": "total_profit", "min_periods": 10},
    {"field": "income_tax", "min_periods": 10},
    {"field": "net_profit", "min_periods": 10},
    {"field": "parent_net_profit", "min_periods": 10},
    {"field": "minority_interest_income", "min_periods": 10},
    {"field": "deduct_profit", "min_periods": 10, "markets": ["cn"]},
    {"field": "operating_cash_flow", "min_periods": 10},
    {"field": "investing_cash_flow", "min_periods": 10},
    {"field": "financing_cash_flow", "min_periods": 10},
    {"field": "capital_expenditure", "min_periods": 10},
    {"field": "cash_from_sales", "min_periods": 10, "markets": ["cn"]},
    {"field": "dividends_paid", "min_periods": 10},
    {"field": "cash_and_equivalents", "min_periods": 10},
    {"field": "accounts_receivable", "min_periods": 10},
    {"field": "contract_assets", "min_periods": 10, "markets": ["cn"]},
    {"field": "prepayment", "min_periods": 10},
    {"field": "inventory", "min_periods": 10},
    {"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 10},
    {"field": "accounts_payable", "min_periods": 10},
    {"field": "other_receivables", "min_periods": 10},
    {"field": "goodwill", "min_periods": 10},
    {"field": "fixed_assets", "min_periods": 10},
    {"field": "construction_in_progress", "min_periods": 10},
    {"field": "current_assets", "min_periods": 10},
    {"field": "current_liabilities", "min_periods": 10},
    {"field": "total_assets", "min_periods": 10},
    {"field": "total_liabilities", "min_periods": 10},
    {"field": "total_equity", "min_periods": 10},
    {"field": "parent_equity", "min_periods": 10},
    {"field": "minority_interest_equity", "min_periods": 10},
    {"field": "interest_bearing_debt", "min_periods": 10},
    {"field": "short_term_debt", "min_periods": 10},
    {"field": "total_shares", "min_periods": 1, "need_yoy_base": false},
    {"field": "close", "min_periods": 1, "need_yoy_base": false}
  ],
  "optional": [
    "total_revenue", "gross_profit", "other_income", "investment_income",
    "fair_value_change", "asset_impairment_loss", "credit_impairment_loss", "goodwill_impairment",
    "non_operating_income", "non_operating_expense", "interest_income", "basic_eps", "diluted_eps",
    "depreciation_amortization", "buyback_paid", "taxes_paid", "interest_paid",
    "adv_receipts", "capital_expenditure_accrual", "notes_receivable", "notes_payable",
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

- **10 期规则**：10 个相邻年度（`FY{YYYY}` + `period_end`，`rd_expense` 限 3 期）+ 最新期累计与同比基期；单季由本 skill 倒算。

## 一、口径与非标量随包材料

- **市场专属与豁免**：A 股专属 `tax_surcharge` / `deduct_profit` / `cash_from_sales` / `contract_assets`（比率分母一律取 `operating_revenue`）；`any_of(contract_liab|deferred_revenue)` 三市场选一；A/H 股填 `sell_expense` + `admin_expense` + `finance_expense`，美股只填 `sga_expense`（禁混填）；港/美缺 `tax_surcharge`、`other_income` 及港股未单列 `rd_expense` 已由 `scripts/market_specs.py` 结构性豁免。
- **随包原文材料（缺则对应项降「无法判断」禁写「通过」）**：10 年财报原文 TXT（港股繁体）、审计意见与事务所变更记录、**报告期全部公告标题全表**（禁仅看 `risk_events`）、关键附注（账龄/坏账/存货跌价/商誉减值/受限资金/关联交易）、A 股母公司单体报表（季报用最近年报）、同行包与电话会纪要。

## 二、缺失处置总则（`issues`）

1. **Checkpoint 1**：本期 6 项核心（`operating_revenue` / `operating_cost` / `operating_cash_flow` / `parent_net_profit` / `total_assets` / `cash_and_equivalents`）任一缺失立即暂停补数。
2. `null` 禁填 0；`0.0` 须有出处或恒等式支撑；历史期缺标「无法判断」并原样登记 `issues`。
3. 合并表含财务子公司科目时，先按 `adapters/financial-subsidiary.md` 准备四科目 JSON 并以 `--fin-sub-file` 还原主业 OCF；跨口径值（计提 vs 现金 CapEx 等）禁混算。

## 三、跨 skill 复用预检

复用其他 skill 备的包前先跑差集（缺口会触发 `calculators/run_bundle.py` 预检拦截）：
`python3 ../invest-shared/scripts/requirements_diff.py <bundle> --src <来源需求单> --dst markets/<cn|hk|us>/requirements.md --strict`


