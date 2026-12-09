# 3r-framework 美股（us）数据需求单

> 适用市场：`meta.market == "us"`（NYSE / NASDAQ，US GAAP / 20-F IFRS，十年 FY 序列 + 最新期 + `market_series`）。
> 统一校验入口：`python3 scripts/validate_market.py <bundle.json>`（自动路由到本文件，等价于 `python3 ../invest-shared/scripts/validate_bundle.py <bundle.json> --requirements markets/us/requirements.md`）。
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
    {"field": "sga_expense", "min_periods": 10, "severity": "degraded"},
    {"field": "accounts_receivable", "min_periods": 10, "severity": "degraded"},
    {"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 10, "severity": "degraded"}
  ],
  "optional": [
    "investing_cash_flow", "net_profit", "minority_interest_income",
    "sell_expense", "admin_expense", "rd_expense", "depreciation_amortization", "basic_eps", "diluted_eps",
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

## 美股核心口径说明

1. **`meta.fiscal_year_end` 必选（MM-DD）**：美股财年常非 12 月（如 Apple `09-27`、Microsoft `06-30`、NVIDIA `01-26`）。`meta.market == "us"` 必须声明合法的 `meta.fiscal_year_end`（52/53 周财年可额外声明 `meta.fiscal_calendar: "52_53_week"`），由 `validate_market.py` 与 `validate_bundle.py` 双重强制拦截，缺之直接 exit 1。
2. **收入与利润科目**：美股利润表列 Total revenues / Net sales（优先 `total_revenue`，兼容旧包 `operating_revenue`），不含 A 股专属 `deduct_profit`。
3. **深历史与股本修正**：美股十年序列走 SEC XBRL companyfacts（只取 10-K、duration 350–380 天）；拆股股本须按 `filed` 日期逐条修正（`data-requirements.md` §四 第 5/13 条）。
4. **G3 估值口径**：全资本采用 `parent_equity` + `interest_bearing_debt`（缺则互换兜底），报表与行情同为 USD，允许自动从包内 `operating_profit` FY 序列算 E₀（也支持 `--e0-pre` 覆盖），无需 `--fx-to-cny`；默认主档 WACC 9%（网格 `0.08, 0.09, 0.10`，可由 `--wacc` 覆盖）。
5. **提价权检验字段（`severity: "degraded"`）**：美股利润表只列合并 `sga_expense`（禁与 `sell_expense` 混填），搭配 `gross_profit`/`operating_cost`、`accounts_receivable`、`contract_liab`/`deferred_revenue` 供 `pricing_power.py` 检验；金融业或无相关科目时在 `issues` 登记即可豁免。
