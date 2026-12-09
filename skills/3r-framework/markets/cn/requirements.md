# 3r-framework A 股（cn）数据需求单

> 适用市场：`meta.market == "cn"`（沪深北 A 股，CAS 准则，十年 FY 序列 + 最新期 + `market_series`）。
> 统一校验入口：`python3 scripts/validate_market.py <bundle.json>`（自动路由到本文件，等价于 `python3 ../invest-shared/scripts/validate_bundle.py <bundle.json> --requirements markets/cn/requirements.md`）。
> 字段字典与契约见 `../../../invest-shared/standard-fields.json` 与 `../../../invest-shared/data-bundle.md`；完整科目缺失处置与备包知识见 `../../data-requirements.md`。

```json
{
  "required": [
    {"field": "operating_revenue", "min_periods": 10},
    {"field": "total_revenue", "min_periods": 10},
    {"field": "parent_net_profit", "min_periods": 10},
    {"field": "deduct_profit", "min_periods": 10},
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
    {"any_of": ["contract_liab", "adv_receipts", "deferred_revenue"], "min_periods": 10, "severity": "degraded"}
  ],
  "optional": [
    "investing_cash_flow", "net_profit", "minority_interest_income",
    "admin_expense", "rd_expense", "depreciation_amortization", "basic_eps", "diluted_eps",
    "total_liabilities", "minority_interest_equity", "current_assets", "current_liabilities",
    "short_term_debt", "long_term_debt", "bond_payable", "non_current_liabilities_due_1y",
    "fixed_assets", "construction_in_progress", "intangible_assets", "goodwill", "long_term_investment",
    "inventory", "accounts_payable",
    "other_current_assets", "share_capital", "capital_reserve", "retained_earnings", "taxes_paid", "interest_paid",
    "market_cap", "circ_market_cap", "circ_shares", "dividend_per_share"
  ],
  "market_series": [
    {"metric": "close", "min_points": 60, "freq": ["daily", "weekly", "monthly"]},
    {"metric": "pe_ttm", "min_points": 60, "freq": ["daily", "weekly", "monthly"]}
  ]
}
```

## A 股核心口径说明

1. **收入双科目**：`total_revenue`（营业总收入）用于 1.3 十年营收一致性与 2.6 鱼塘份额（`consistency.py` / `market_position.py` 优先取 `total_revenue`，缺则兜底 `operating_revenue`）；除 1.3 序列外的比率分母（如 CapEx/收入、FCF 率）一律用 `operating_revenue`，避免含财务子公司利息收入。
2. **扣非归母 `deduct_profit`**：A 股专属必选科目，供 `roiic.py` 3.6 记分卡分子扣非优先与 DCF 正常化基数使用。
3. **CapEx 与分红回原文补位**：A 股结构化层常无 `capital_expenditure` / `dividends_paid`，须回年报现金流量表原文取（`annual_cf_extract.py` 可抽）；`dividends_paid` 在 A 股含偿付利息，须在 `note` 写明。
4. **G3 估值口径**：A 股全资本采用 `parent_equity` + `interest_bearing_debt`（缺则互换兜底），原生 CNY 序列自动算 E₀ 与 ROC，主档 WACC 9%（默认网格 `0.08, 0.09, 0.10`）。
5. **提价权检验字段（`severity: "degraded"`）**：`gross_profit`/`operating_cost`、`sell_expense`、`accounts_receivable`、`contract_liab`/`adv_receipts`/`deferred_revenue`（2020 新收入准则前为 `adv_receipts`，脚本自动合并）供 `pricing_power.py` 评估毛利率稳态、毛销差、渠道压货与成本传导。金融业或无相关科目的特殊行业在 `issues` 登记原因即可豁免，不阻断主流程。
