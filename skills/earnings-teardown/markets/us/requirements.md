# earnings-teardown 美股（us）满血数据需求单

> 适用市场：`meta.market == "us"`（NYSE / NASDAQ，US GAAP / 20-F IFRS，10-K / 10-Q 均法定披露完整三表）。
> 统一校验入口：`python3 scripts/validate_market.py <bundle.json>`（自动路由到本文件，等价于 `python3 ../invest-shared/scripts/validate_bundle.py <bundle.json> --requirements markets/us/requirements.md`）。
> 字段字典与契约见 `../../../invest-shared/standard-fields.json` 与 `../../../invest-shared/data-bundle.md`。

```json
{
  "required": [
    {"field": "total_revenue", "min_periods": 12, "severity": "blocking"},
    {"field": "operating_cost", "min_periods": 12, "severity": "blocking"},
    {"field": "sga_expense", "min_periods": 3, "severity": "degraded"},
    {"field": "rd_expense", "min_periods": 3, "severity": "degraded"},
    {"field": "operating_profit", "min_periods": 12, "severity": "optional"},
    {"field": "total_profit", "min_periods": 12, "severity": "optional"},
    {"field": "income_tax", "min_periods": 12, "severity": "optional"},
    {"field": "net_profit", "min_periods": 12, "severity": "optional"},
    {"field": "parent_net_profit", "min_periods": 12, "severity": "blocking"},
    {"field": "minority_interest_income", "min_periods": 12, "severity": "optional"},
    {"field": "basic_eps", "min_periods": 12, "severity": "degraded"},
    {"field": "diluted_eps", "min_periods": 12, "severity": "degraded"},
    {"field": "operating_cash_flow", "min_periods": 12, "severity": "blocking"},
    {"field": "investing_cash_flow", "min_periods": 12, "severity": "optional"},
    {"field": "financing_cash_flow", "min_periods": 12, "severity": "optional"},
    {"field": "capital_expenditure", "min_periods": 12, "severity": "degraded"},
    {"field": "accounts_receivable", "min_periods": 3, "severity": "degraded"},
    {"field": "inventory", "min_periods": 3, "severity": "degraded"},
    {"field": "deferred_revenue", "min_periods": 3, "severity": "degraded"},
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
    "gross_profit", "investment_income", "other_income", "fair_value_change",
    "asset_impairment_loss", "credit_impairment_loss", "goodwill_impairment",
    "non_operating_income", "non_operating_expense", "interest_expense", "interest_income",
    "depreciation_amortization", "goodwill", "prepayment", "other_receivables",
    "short_term_debt", "long_term_debt", "bond_payable", "interest_bearing_debt",
    "dividends_paid", "buyback_paid", "market_cap", "circ_shares"
  ]
}
```

## 美股核心口径与满血边界

1. **`meta.fiscal_year_end` 必选（MM-DD）**：美股财年常非 12 月（如 Apple `09-27`、Microsoft `06-30`、NVIDIA `01-26`）。无论数据包（`bundle.json`）还是原文直提（`raw_inputs.json`），`meta.market == "us"` 必须声明合法的 `meta.fiscal_year_end`（52/53 周财年可额外声明 `meta.fiscal_calendar: "52_53_week"`），缺之直接阻断，防止期间键与财年错位。
2. **满血 blocking（8 项，10-K / 10-Q 统一）**：`total_revenue`、`operating_cost`、`parent_net_profit`、`operating_cash_flow`、`total_assets`、`parent_equity`、`total_shares` + 每期 `period_end`。美股 10-K 与 10-Q 均法定披露完整三表，缺任一项直接阻断。
3. **费用侧用合并 `sga_expense`**：美股利润表只列合并 SG&A（`Selling, general and administrative`）与 `rd_expense`（`Research and development`），无 `tax_surcharge` 与独立 `finance_expense`。**严禁同时填 `sga_expense` 与 `sell_expense`/`admin_expense`**（双填会造成核心利润双扣，校验器直接判 ERROR / exit 1）。
4. **10-Q 单季/累计与现金流倒算**：
   - 利润表与现金流量表统一入**财年累计口径**（`Q1` / `H1` / `Q3` / `FY`），单季由 `calc_verify.py` 按累计差倒算。
   - 10-Q 现金流量表常仅给 9 个月累计（9M）：要倒算单季 Q3 现金流（OCF / CapEx / 融资净现金流），必须备齐同财年 6M 累计（半年报 10-Q）做 `9M − 6M`；若缺 6M 累计，输出必须点名「缺 6M 累计，无法倒算单季；需补半年报」。
5. **CapEx 口径**：仅认现金付款口径 `capital_expenditure`（Cash Flows 中 `Purchases of property and equipment` / `Payments for acquisition of property, plant and equipment`），不适用计提口径。
6. **预收口径**：美股利润表/资产负债表多列 `deferred_revenue`（Deferred revenue / Unearned revenue），取 3 期。
