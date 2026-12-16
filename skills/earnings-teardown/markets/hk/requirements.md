# earnings-teardown 港股（hk）满血数据需求单

> 适用市场：`meta.market == "hk"`（香港联交所主板/创业板，HKFRS / IFRS 准则）。
> 统一校验入口：`python3 scripts/validate_market.py <bundle.json>`（自动路由到本文件，等价于 `python3 ../invest-shared/scripts/validate_bundle.py <bundle.json> --requirements markets/hk/requirements.md`）。
> 字段字典与契约见 `../../../invest-shared/standard-fields.json` 与 `../../../invest-shared/data-bundle.md`。

```json
{
  "required": [
    {"field": "total_revenue", "min_periods": 12, "severity": "blocking"},
    {"field": "operating_cost", "min_periods": 12, "severity": "blocking"},
    {"field": "sell_expense", "min_periods": 12, "severity": "degraded"},
    {"field": "admin_expense", "min_periods": 12, "severity": "degraded"},
    {"field": "rd_expense", "min_periods": 3, "severity": "degraded"},
    {"field": "finance_expense", "min_periods": 12, "severity": "optional"},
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
    {"field": "capital_expenditure_accrual", "min_periods": 3, "severity": "degraded"},
    {"field": "accounts_receivable", "min_periods": 3, "severity": "degraded"},
    {"field": "inventory", "min_periods": 3, "severity": "degraded"},
    {"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 3, "severity": "degraded"},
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
    "gross_profit", "investment_income", "other_income", "non_ifrs_net_profit", "fair_value_change",
    "asset_impairment_loss", "credit_impairment_loss", "goodwill_impairment",
    "non_operating_income", "non_operating_expense", "interest_expense", "interest_income",
    "depreciation_amortization", "goodwill", "prepayment", "term_deposits", "other_receivables",
    "short_term_debt", "long_term_debt", "bond_payable", "interest_bearing_debt",
    "dividends_paid", "buyback_paid", "market_cap", "circ_shares"
  ]
}
```

## 港股核心口径与披露边界

1. **收入行优先 `total_revenue`**：港股利润表通常仅披露「收入 / Revenue」（`total_revenue`），不设 A 股的 `operating_revenue`。若回落至 `operating_revenue`，输出必须明示。
2. **季报（Q1/Q3）vs 中报/年报（H1/FY）法定披露边界**：
   - **年报/中报（`FY` / `H1` / `Q2` / `Q4`）**：法定完整三表，8 项 `blocking` 全拦（`total_revenue`、`operating_cost`、`parent_net_profit`、`operating_cash_flow`、`total_assets`、`parent_equity`、`total_shares` + `period_end`）。
   - **季报（`Q1` / `Q3`）**：港股季报为自愿业绩公告，法定不强制披露完整资产负债表、现金流量表与期末股本。`raw_inputs` 路径下要求 5 项（`total_revenue`、`operating_cost`、`parent_net_profit`、`weighted_avg_shares` 或 `total_shares`、`period_end`）；若季报公告中附带披露了 `operating_cash_flow` / `total_assets` / `parent_equity` / `total_shares` 则照常全量计算与恒等式校验，未披露时不阻断但明确打印「港股季报未披露项」。数据包（bundle）中季报未披露的科目须在 `issues` 中登记 `字段@期间`（登记即合规）。
3. **核心利润费用四项**：`sell_expense` + `admin_expense` + `rd_expense` + `interest_expense`（港股无 `tax_surcharge` 科目，不计入缺项）。若原文把研发并入一般及行政开支（如腾讯），`rd_expense` 填 `null` 并在 `issues` 说明，禁止自行拆分；此时**不阻断核心利润**，按「研发已含于管理费」处理、不重复扣减，输出标注「研发未单列（已含于一般及行政开支）」——2026-12-04 腾讯实跑发现旧口径（rd 必填）会让港股核心利润永远 N/A，照规则填反而算不出数。
4. **CapEx 双口径严禁混用**：
   - **年报/中报（FY/H1）**：仅用现金付款口径 `capital_expenditure`（CFI「購置物業、設備及器材」+「購置無形資產」两行合计）。
   - **季报（Q1/Q3）**：主表无现金口径时，允许回退 `capital_expenditure_accrual`（MD&A「資本開支」计提口径），但输出必须强制带 `(计提口径)` 标签，严禁与现金口径跨期相减。
5. **预收二选一**：`any_of(contract_liab|deferred_revenue)`——港股按公司习惯列「合約負債」或「遞延收入」，任一备齐 3 期即通过。
6. **双币种 `quote_currency`**：财报列报币种常为 `CNY`（如腾讯、农夫山泉），而港交所交易报价币种为 `HKD`；`meta.currency` 写财报列报币种，`meta.quote_currency` 写行情报价币种（`HKD`），市值/估值换算严禁混币种。
