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

- **10 期规则**：10 个相邻年度读数（`FY{YYYY}` + `period_end`，`rd_expense` 限 3 期兼容港股附注与 A 股 2018 年后单列）+ 最新期累计与同比基期；单季由本 skill 倒算。
- **市场专属与 `any_of`**：A 股专属 4 项（`tax_surcharge` / `deduct_profit` / `cash_from_sales` / `contract_assets`）与 `total_revenue`（仅 A 股单列，比率分母一律取 `operating_revenue`）；`any_of(contract_liab|deferred_revenue)` 组三市场选一填齐 10 期；费用类 A/H 股填 `sell_expense` + `admin_expense` + `finance_expense`，美股只填 `sga_expense`（禁混填或拆填，`calc_layer2` 遇美股缺拆项标 `⚠按0计` 降级「不判」）。

## 一、核心字段口径与缺失处置

| 类别 | 关键字段与口径 | 优先级与缺失行为 |
|---|---|---|
| **收入与盈利** | `operating_revenue`（A 股分母唯一口径，另给 `total_revenue`）、`operating_cost`、`sell_expense`/`admin_expense`/`finance_expense`（CN/HK）或 `sga_expense`（US）、`rd_expense`（3 期）、`tax_surcharge`（CN）、`interest_expense`（仅扣正值）、`operating_profit`、`total_profit`、`income_tax`、`net_profit`/`parent_net_profit`/`minority_interest_income`、`deduct_profit`（CN）、桥用可选项 | 本期 `operating_revenue`/`operating_cost` 缺 → 暂停补数；成本/费用缺 → 毛利/核心利润留空禁填 0；`interest_expense` 缺 → 利息未扣；港美无 `tax_surcharge`、港股未单列 `rd_expense` 与港/美无 CAS `other_income` 均已由 `market_specs.py` 结构性豁免（不降级「不判」）；归属三行缺 → 不做归属切割；A 股缺 `deduct_profit` 改经调整口径并入缺失清单 |
| **现金流与回报** | `operating_cash_flow`、`investing_cash_flow`、`financing_cash_flow`、`capital_expenditure`（现金口径；港股取 CFI 两行合计，MD&A 计提口径填 `capital_expenditure_accrual` 并标「(计提口径)」禁混算）、`cash_from_sales`（CN）、`dividends_paid`、`buyback_paid` | 本期 OCF 缺 → 暂停；财务子公司集团先按 `adapters/financial-subsidiary.md` 四科目还原 OCF；缺 CapEx → FCF 不可算禁填 0；缺 `cash_from_sales` → 改近似法并标注 |
| **资产负债** | `accounts_receivable`（单行贸易口径，禁汇总口径）、`contract_assets`（CN）、`inventory`、`any_of(contract_liab\|deferred_revenue)`、`accounts_payable`、`prepayment`、`other_receivables`、`goodwill`（无商誉写 `0.0`）、`fixed_assets`、`construction_in_progress`、`cash_and_equivalents`（A 股取货币资金行）、`total_assets`/`total_liabilities`/`total_equity`/`parent_equity`/`minority_interest_equity`、`current_assets`/`current_liabilities`、`interest_bearing_debt`/`short_term_debt` | 缺项对应规则标「无法判断」或降级；`total_assets` 缺禁拿流动资产顶替；无存货写 `0.0` 标不适用；资金优势缺项按 0 计必标 `⚠按0计` 降「不判」 |
| **行情与股本** | `total_shares`（`shares`/`shares_mn`）、`close`（`data_through` 快照，禁记忆旧价）、`market_series.close`（≥60 日/周点，日期 ≤`as_of`） | `total_shares` 缺用 `basic_eps` 倒推注明；`as_of` 过期先刷新；`market_series.close` 不足须入 `issues`，波动率留空 |

## 二、非标量随包材料（缺失处理）

- **财报原文 TXT**（10 年年报+最新期，港股繁体）：缺则依赖原文规则降「通过但有保留」或「无法判断」。
- **审计意见与事务所变更**（R019/R020）、**报告期内全部公告标题全表**（R021/R046/R047/R050 及调价公告原件，禁仅看 `risk_events`）、**问询/处罚/做空/集体诉讼**：缺则对应 Layer 0 项标「无法判断」或「无法排除嫌疑」，禁写「通过」。
- **附注（账龄/坏账/跌价/商誉减值/受限资金/折旧年限/关联交易）**：缺则降「通过但有保留」或「无法判断」并列明缺项。
- **A 股母公司单体报表**（R064，季报缺用最近年报并在缺失栏写明）、**分部/客户/供应商/员工数**、**同行数据包**、**电话会纪要**、**上期排雷报告与跟踪项**（Step 0.5 核销）。

## 三、缺失处置总则（`issues`）

1. 本期 6 项核心（`operating_revenue`/`operating_cost`/`operating_cash_flow`/`parent_net_profit`/`total_assets`/`cash_and_equivalents`）任一缺 → 暂停补数（Checkpoint 1）。
2. 历史期缺 → 标「无法判断」并列明；能从原文自算的先补。
3. `null` 禁填 0；`0.0` 须有出处或恒等式支撑；降级源不降校验标准；同指标多口径先分清再标标签。

## 四、港股十年序列取数核对要点（生产者备包）

两段拼接（最新 5 年表 + 5 年前 5 年表，核重叠年）、注意左老右新列序、OCF 逐年取、MD&A 資本開支五列仅末两列为年度值、比率一律原币自算、全包单一币种（核对是否被 L2 折成港元）、繁体关键词搜索（見 `../invest-shared/data-bundle.md` §8）。

## 五、计算器 ↔ 字段映射（`calculators/run_bundle.py`）

- `calc_cagr` / `calc_asset_turnover` / `calc_receivable_turnover`：`operating_revenue`（或 `total_revenue`）与 FY `total_assets`/`accounts_receivable`。
- `calc_cash_conversion`：直接法 `cash_from_sales ÷ operating_revenue`；近似法加 `accounts_receivable` 与 `deferred_revenue`（或 `contract_liab+adv_receipts`）。
- `calc_layer2`：核心利润（`operating_revenue`/`operating_cost`/`tax_surcharge`/`sell_expense`/`admin_expense`/`rd_expense`/`interest_expense` 正值/`operating_cash_flow`/`other_income`〔港美结构性豁免不降级，有值照常计入〕）、资金优势（应付/应收/预收/预付/合同资产）、肖像（三大现金净额）、归属（`minority_interest_income`/`net_profit`/`minority_interest_equity`/`total_equity`）。
- `calc_volatility`：ROE（`parent_net_profit ÷ parent_equity`）与 `market_series.close` 变异系数。
- `calc_solvency`（M5 排险偿债）：短期（`current_assets`/`current_liabilities`/`cash_and_equivalents`/`inventory`/`accounts_receivable`）、长期（`total_liabilities`/`total_assets`/`total_equity`/`interest_bearing_debt`）、覆盖（`operating_profit`/`interest_expense`/`operating_cash_flow`/`capital_expenditure`）。
- `calc_layer1_signals`（`[8/8]` Layer 1 自动体检）：存贷双高与现金收益率（`cash_and_equivalents`/`interest_bearing_debt`/`short_term_debt`/`total_assets`/`interest_income`）、存货周转与资产背离（`inventory`/`accounts_receivable`/`goodwill`/`other_receivables`/`construction_in_progress`/`prepayment`/`long_term_deferred_expenses`）、利润四分法与扣非占比（`total_profit`/`other_income`/`investment_income`/`fair_value_change`/`asset_impairment_loss`/`credit_impairment_loss`/`deduct_profit`）、净现比与分红覆盖（`operating_cash_flow`/`net_profit`/`capital_expenditure`/`dividends_paid`）。
- `calc_fin_sub_ocf`（`--fin-sub-file`）：主表 OCF + 四科目 JSON（`customer_deposits_net`/`customer_loans_net`/`central_bank_deposits_net`/`interbank_lending_net`），流入减流出加。

## 六、跨 skill 复用预检

其他 skill 备的包（如拆解包）常缺 10 期序列或排雷专属科目（会被 `run_bundle.py` 预检拦，`--skip-validate` 跳过）。复用前先跑差集：
`python3 ../invest-shared/scripts/requirements_diff.py <bundle> --src <来源需求单> --dst markets/<cn|hk|us>/requirements.md --strict`


