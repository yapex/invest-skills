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

| 档 | 未登记处罚 | 覆盖字段 |
|---|---|---|
| `blocking` | ERROR (exit 1) | 收入行（`cn`=`operating_revenue`；`hk`/`us`=`total_revenue`）、`operating_cost`、`parent_net_profit`、`operating_cash_flow`、`total_assets`、`parent_equity`、`total_shares`（港股 Q1/Q3 可由 `weighted_avg_shares` 豁免），另加期内 `period_end` |
| `degraded` | WARN | 被 `scripts/calc_verify.py` 消费的其余 15 条/14 字段（`total_revenue`、`sell_expense`、`admin_expense`、`sga_expense`、`rd_expense`、`tax_surcharge`、`interest_expense`(cn)、`basic_eps`、`diluted_eps`、`capital_expenditure`、`capital_expenditure_accrual`、`accounts_receivable`、`inventory`、`any_of(contract_liab\|deferred_revenue)`、`weighted_avg_shares`） |
| `optional` | INFO | 其余 17 条进报告规则不进 `calc_verify.py` 的字段 |

已登记 `issues` 三档均 exit 0；同字段多条记录须同档（不一致 ERROR）。

## 一、口径与缺失处置

| 类别 | 关键字段与口径 | 缺失行为与注意 |
|---|---|---|
| **利润表（累计）** | `operating_revenue`/`total_revenue`、`operating_cost`、`sell_expense`/`admin_expense`/`finance_expense`（CN/HK）或 `sga_expense`（US）、`rd_expense`（3 期，并入 G&A 填 null 勿自行拆）、`tax_surcharge`（CN）、`interest_expense`、`operating_profit`/`total_profit`/`income_tax`、`net_profit`/`parent_net_profit`/`minority_interest_income`、`basic_eps`/`diluted_eps`、`deduct_profit`（CN 必取）、桥用可选项 | 缺本期核心 → 暂停；缺费用 → 核心利润留空禁填 0；`total_revenue` 含金融利息，A 股精确比对用 `operating_revenue`；归属三行缺少数损益可用 `net_profit − parent_net_profit` 倒算标推算 |
| **资产负债（时点）** | `accounts_receivable`+`contract_assets`（CN 必同看）、`inventory`、`any_of(contract_liab\|deferred_revenue)`、`fixed_assets`+`construction_in_progress`、`total_assets`/`total_liabilities`/`total_equity`/`parent_equity`/`minority_interest_equity`、`cash_and_equivalents`（估值见 `../invest-shared/valuation-params.md` §五）、`prepayment`/`other_receivables`/`goodwill`（无商誉写 `0.0`） | 缺在建/固定 → 不做转固判断，禁拿借款/担保推 CapEx 用途；缺少数权益用 `total_equity − parent_equity` 倒算 |
| **现金流（累计）** | `operating_cash_flow`、`capital_expenditure`（现金口径；港股年报/H1 取 CFI 两行合计；A 股回原文取「购建固定资产…」）、`capital_expenditure_accrual`（仅 `hk` 季报 MD&A，标「(计提口径)」禁与现金混算）、`investing_cash_flow`/`financing_cash_flow`、`cash_from_sales`（CN） | 财务公司集团先加金融滤镜；缺 CapEx 现金口径且无 accrual 替身 → FCF 标 N/A 禁填 0；港美无 `cash_from_sales` 走 `deferred_revenue` 近似法 |
| **行情与股本** | `close`（`as_of` 当日收盘）、`total_shares`（期末，算市值/PB）、`weighted_avg_shares`（加权平均，算 EPS 勾稽，禁混填） | `as_of` 非最近交易日先刷新；港股 Q1/Q3 缺期末股本且有加权平均时不阻断核心计算（详见 `references/raw_inputs.md` §6） |
| **非标量随包材料** | 分部收入表（两期+全维度；A 股 Q3 用 H1 口径声明）、产销量/ARPU、一次性项脚注、指引、近 2–4 期电话会、同业 `bundle.json`（跨司一律单季）、公告事件清单 | 缺哪项在对应节标缺并入「没答完的问题」；同业无真数整行不列 |

## 二、缺失处置总则

1. 本期 `blocking` 缺 → 暂停回补；历史期缺 → 降级标注并写明原因，禁将 `null` 当 0 或估算。
2. 同一指标多口径（毛/净 capex、GAAP/调整等）先查原文分清再标标签；通用坑点见 `references/rules-methodology.md`，本机操作见 `references/local-orchestration.md`。

