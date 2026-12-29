# earnings-teardown 数据需求单

> **三市场入口**：`markets/cn/requirements.md`、`markets/hk/requirements.md`、`markets/us/requirements.md`（配置源 `scripts/market_specs.py`）。开工跑 `python3 scripts/validate_market.py <bundle.json>`（兼容 `validate_bundle.py --requirements data-requirements.md`）。契约见 `../invest-shared/data-bundle.md`，字典见 `../invest-shared/standard-fields.json`（仅认 L1/L2）。

```json
{
  "required": [
    {"field": "total_revenue", "min_periods": 20, "markets": ["cn"], "severity": "degraded"},
    {"field": "total_revenue", "min_periods": 12, "markets": ["hk", "us"], "severity": "degraded"},
    {"field": "operating_revenue", "min_periods": 12, "markets": ["cn"], "severity": "blocking"},
    {"field": "operating_cost", "min_periods": 12, "severity": "blocking"},
    {"field": "sell_expense", "min_periods": 12, "markets": ["cn", "hk"], "severity": "degraded"},
    {"field": "admin_expense", "min_periods": 12, "markets": ["cn", "hk"], "severity": "degraded"},
    {"field": "sga_expense", "min_periods": 3, "markets": ["us"], "severity": "degraded"},
    {"field": "rd_expense", "min_periods": 3, "severity": "degraded"},
    {"field": "finance_expense", "min_periods": 12, "markets": ["cn", "hk"], "severity": "optional"},
    {"field": "interest_expense", "min_periods": 3, "markets": ["cn"], "severity": "degraded"},
    {"field": "tax_surcharge", "min_periods": 12, "markets": ["cn"], "severity": "degraded"},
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
    {"field": "capital_expenditure_accrual", "min_periods": 3, "markets": ["hk"], "severity": "degraded"},
    {"field": "cash_from_sales", "min_periods": 12, "markets": ["cn"], "severity": "optional"},
    {"field": "accounts_receivable", "min_periods": 3, "severity": "degraded"},
    {"field": "contract_assets", "min_periods": 3, "markets": ["cn"], "severity": "optional"},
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
    "gross_profit", "deduct_profit", "investment_income", "other_income", "fair_value_change",
    "asset_impairment_loss", "credit_impairment_loss", "goodwill_impairment",
    "non_operating_income", "non_operating_expense", "interest_income",
    "depreciation_amortization", "goodwill", "prepayment", "other_receivables", "adv_receipts",
    "short_term_debt", "long_term_debt", "bond_payable", "interest_bearing_debt",
    "dividends_paid", "buyback_paid", "market_cap", "circ_shares"
  ]
}
```

- **期数**：20 期 = A 股 5 年季度累计（`total_revenue` 等）；12 期 = 港美 3 年同期 + 单季倒算 + TTM（`YTD + FY₋₁ − YTD_prev`）与前两年年报（`FY₋₂ / FY₋₁`）对照；3 期 = 资产负债表期末/上季末/年初（含 `rd_expense`、`sga_expense`、`interest_expense` 及港股季报 `capital_expenditure_accrual` 保底当期；若需完整核心利润 TTM 与前两年年报对照，建议覆盖 `FY₋₂ / FY₋₁ / 上年同期 / 当期`，缺早期费用时核心利润 TTM 降级标 N/A 不阻断）。
- **市场分工**：`sell_expense`/`admin_expense`/`finance_expense` 限 `["cn","hk"]`，美股用 `sga_expense`（禁混填双扣）；`any_of(contract_liab|deferred_revenue)` 组三市场选一填齐 3 期；`deduct_profit` 港美无、A 股必取。

## 零、严重度分档（`severity`）

| 档 | 未登记处罚 | 说明 |
|---|---|---|
| `blocking` | ERROR (`exit 1`) | 收入（`cn`=`operating_revenue`；`hk`/`us`=`total_revenue`）、`operating_cost`、`parent_net_profit`、`operating_cash_flow`、`total_assets`、`parent_equity`、`total_shares`（港股 Q1/Q3 可由 `weighted_avg_shares` 豁免）及 `period_end` |
| `degraded` | WARN | 被 `scripts/calc_verify.py` 消费的其余字段（明细见上方 JSON 契约块） |
| `optional` | INFO | 其余辅助展示字段 |

已登记 `issues` 三档均 `exit 0`；同字段多条记录须同档。

## 一、口径要点与非标量随包材料

- **核心口径**：`total_revenue` 含金融利息（A 股精确比对用 `operating_revenue`）；港股研发并入 G&A 填 `null` 勿强拆；`capital_expenditure_accrual` 仅港股 Q1/Q3 季报可用并标「(计提口径)」；财务公司先加金融滤镜；净现金口径见 `../invest-shared/valuation-params.md` §四，港股 Q1/Q3 豁免见 `references/raw_inputs.md` §3。
- **随包原文材料**：分部收入两期表（A 股 Q3 锚 H1）、产销量/ARPU、一次性项脚注、指引、近 2–4 期电话会、同业 `bundle.json`（单季同尺）、报告期全部临时公告清单。

## 二、缺失处置总则

1. 本期 `blocking` 缺 → 暂停回补；历史期缺 → 降级标注，禁将 `null` 当 0 或估算。
2. 同指标多口径（毛/净 CapEx、GAAP/经调整）先分清再标标签；通用坑点见 `references/rules-methodology.md`，本机流程见 `references/local-orchestration.md`。

