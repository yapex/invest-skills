# 3r-framework 港股（hk）数据需求单

> 适用市场：`meta.market == "hk"`（香港联交所主板/创业板，HKFRS / IFRS 准则，十年 FY 序列 + 最新期 + `market_series`）。
> 统一校验入口：`python3 scripts/validate_market.py <bundle.json>`（自动路由到本文件，等价于 `python3 ../invest-shared/scripts/validate_bundle.py <bundle.json> --requirements markets/hk/requirements.md`）。
> 字段字典与契约见 `../../../invest-shared/standard-fields.json` 与 `../../../invest-shared/data-bundle.md`；完整科目缺失处置与备包知识见 `../../data-requirements.md`。

```json
{
  "required": [
    {"any_of": ["total_revenue", "operating_revenue"], "min_periods": 10},
    {"field": "parent_net_profit", "min_periods": 10},
    {"field": "operating_profit", "min_periods": 10},
    {"field": "operating_cash_flow", "min_periods": 10},
    {"field": "capital_expenditure", "min_periods": 10},
    {"field": "dividends_paid", "min_periods": 10},
    {"field": "buyback_paid", "min_periods": 10},
    {"field": "financing_cash_flow", "min_periods": 10},
    {"field": "parent_equity", "min_periods": 10},
    {"field": "total_equity", "min_periods": 10},
    {"field": "total_assets", "min_periods": 10},
    {"field": "cash_and_equivalents", "min_periods": 10},
    {"field": "interest_bearing_debt", "min_periods": 10},
    {"field": "total_shares", "min_periods": 1, "need_yoy_base": false},
    {"field": "close", "min_periods": 1, "need_yoy_base": false},
    {"any_of": ["gross_profit", "operating_cost"], "min_periods": 10, "severity": "degraded"},
    {"field": "sell_expense", "min_periods": 10, "severity": "degraded"},
    {"field": "accounts_receivable", "min_periods": 10, "severity": "degraded"},
    {"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 10, "severity": "degraded"}
  ],
  "optional": [
    "investing_cash_flow", "net_profit", "minority_interest_income", "non_ifrs_net_profit",
    "admin_expense", "rd_expense", "depreciation_amortization", "basic_eps", "diluted_eps",
    "total_liabilities", "minority_interest_equity", "current_assets", "current_liabilities",
    "short_term_debt", "long_term_debt", "bond_payable", "non_current_liabilities_due_1y",
    "fixed_assets", "construction_in_progress", "intangible_assets", "goodwill", "long_term_investment",
    "term_deposits", "inventory", "accounts_payable",
    "other_current_assets", "share_capital", "capital_reserve", "retained_earnings", "taxes_paid", "interest_paid",
    "market_cap", "circ_market_cap", "circ_shares", "dividend_per_share"
  ],
  "market_series": [
    {"metric": "close", "min_points": 60, "freq": ["daily", "weekly", "monthly"]},
    {"metric": "pe_ttm", "min_points": 60, "freq": ["daily", "weekly", "monthly"]}
  ]
}
```

## 港股核心口径说明

1. **收入科目**：港股利润表仅列「收入 / Revenue」（优先 `total_revenue`，兼容历史旧包 `operating_revenue`），不设 A 股专属 `deduct_profit`；分子清噪（如 Non-IFRS）通过 `roiic.py --np-file` 传入。
2. **CapEx 两行合计（现金付款口径）**：`capital_expenditure` 必须按年报 CFI「購買物業、設備及器材」+「購買無形資產」两行合计备包（结构化层常只给前者，低约 22%）；`capital_expenditure_accrual`（季报 MD&A 计提口径）**不进 3R 口径**，不得用来替代 `capital_expenditure`。
3. **双币种与汇率纪律**：财报本位币（如 RMB）与港交所行情报价币种（HKD）分离时，全包财务序列统一用年报本位币（`meta.currency`），行情侧声明 `meta.quote_currency = "HKD"`；G3 估值全资本采用 `total_equity` + `long_term_debt`（缺则互换兜底），绝对值参数必传 RMB 亿（`--e0-pre` 与 `--fx-to-cny` 均为必传，主档 WACC 8.5%，默认网格 `0.08, 0.085, 0.09`）。
4. **提价权检验字段（`severity: "degraded"`）**：`gross_profit`/`operating_cost`、`sell_expense`、`accounts_receivable`、`contract_liab`/`deferred_revenue` 供 `pricing_power.py` 检验毛利率、毛销差与渠道健康度；金融业或无对应科目时在 `issues` 登记原因即可豁免。
