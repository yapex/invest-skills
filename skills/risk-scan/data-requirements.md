# risk-scan 数据需求单

> 本 skill **只声明要什么**，不关心数据从哪来。谁准备、怎么准备、格式与校验见 `../invest-shared/data-bundle.md`。
> **三市场独立需求单（推荐入口）**：A 股 `markets/cn/requirements.md`、港股 `markets/hk/requirements.md`、美股 `markets/us/requirements.md`；开工前必跑 `python3 scripts/validate_market.py <bundle.json>`（按 `meta.market` 自动路由至对应市场需求单，exit 0 才动手；等价兼容 `python3 ../invest-shared/scripts/validate_bundle.py <bundle.json> --requirements data-requirements.md`），再跑 `python3 calculators/run_bundle.py <bundle.json>` 一次出齐全部固化指标。
> 字段名全部是 `../invest-shared/standard-fields.json` 的标准名；"优先级链"只用来源层级表达：**L1 财报原文 > L2 结构化转载层 > L3 第三方**。财报科目永远不接受 L3。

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

`min_periods` 的来历：**10 期 = 十个年度读数**（SKILL.md §6.4「判据一律十年窗」、R013/R042/R061「连续 N 年」、R011「持续 2 期」都要时间上相邻的严格年度序列），再加最新期（季报 / 中报累计 + 期末时点）供本期判定；时点项同样要十年期末数（R001/R005/R008/R052 的「十年形态」）。累计口径的单季数由本 skill 倒算，生产者不要自己算好塞进来。**例外：`rd_expense` 只要 3 期**——港股研发在附注（常只给「約為」近似值，L1，`note` 标明），A 股 2018 年后才单列该科目，按 10 期要会把伪缺口固化进每一份港美股包。
`markets: ["cn"]` 的四项（`tax_surcharge` / `deduct_profit` / `cash_from_sales` / `contract_assets`）是 A 股专属科目：港美股不强制（缺失不算伪缺口），缺失时按各自缺失行为处理（`tax_surcharge` 置 0、`deduct_profit` 改经调整口径、收现比走 `deferred_revenue` 近似法并标注）。`contract_liab` 与 `deferred_revenue` 改成 **`{"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 10}` 二选一组**，组级对三市场都生效：同一笔客户预收原文只按一种名目列示——A 股多为「合同负债 / 预收款项」（`contract_liab`），港股可能列「合約負債」（`contract_liab`，如农夫山泉 / 谭木匠 / 百胜中国）或「遞延收入」（`deferred_revenue`），美股多列「Deferred revenue」（`deferred_revenue`）；组内任一字段满足 10 期即整组通过，两者都备不齐才算缺口（缺口标签 `any_of(contract_liab|deferred_revenue)`，行内列出各成员实际期数）。`total_revenue` 列 optional 是因为港美股没有「营业总收入 / 营业收入」之分——只填 `operating_revenue` 即可；**A 股两者都填**，分母统一用 `operating_revenue`（SKILL.md 坑点 19 ③）。

**费用类按市场分工（与 earnings-teardown 同一套口径）**：`sell_expense` / `admin_expense` / `finance_expense` 只对 `["cn","hk"]` 强制——美股利润表只列一行合并的 `Selling, general and administrative`，也没有「财务费用」科目（利息在 `Other income/(expense), net` 内净额化）；美股改用 `sga_expense`（`markets:["us"]`，10 期）承接 SG&A。`sell_expense`/`admin_expense` 与 `sga_expense` **不得同时填**（同一笔 SG&A 记两处 → 核心利润双扣）。港股有「行政開支」与「財務費用／融資成本」，照旧取原文。**注意计算器侧**：`calc_layer2.core_profit_cash_ratio` 的扣减项仍是 `sell_expense` + `admin_expense`；美股包只有 `sga_expense` 时该两项目缺失 → 按 `treated_as_zero` 规则标「⚠按0计」并降级「不判」，不得拿 `sga_expense` 冒充其中任一（会少扣/多扣）。

## 一、科目 → 期次 → 口径 → 优先级链 → 缺失行为

"期次"写作「FY 十年 + 最新期」= 十个年度读数 + `meta.data_through` 本期（及其同比基期）；"口径"指数据包里的 `cumulative` 约定。"缺失行为"是业务 skill 拿到 `issues` 后怎么处置——校验器只管缺口有没有登记，处置规则在这里。

**期间键写法（契约 §3，C14）**：一律财年键——年度读数 `FY{YYYY}`（YYYY = 公司自己的财年标签）、半年 `FY{YYYY}H{n}`、季度 `FY{YYYY}Q{n}`，每期带 `period_end`。非 12 月财年公司（苹果 9 月财年）必须声明 `meta.fiscal_year_end`（美股强制）；旧键 `2026Q3` 校验器仍接受但新包不写。

### 利润表（累计口径；FY = 全年，最新期 = 年初至今累计）

| 科目 | 用在哪（SKILL.md 条目） | 期次 / 口径 | 优先级链 | 缺失行为 |
|---|---|---|---|---|
| `operating_revenue`（A 股另给 `total_revenue`） | 营收增速（七看 / R001 / R052）、毛利率（R015/R032）、费用率分母（R018）、收现比分母（R014）、CAGR / 周转率分子（`calculators/`） | FY 十年 + 最新期 / 累计 | L2 序列 → 本期 L1 原文主表；A 股 `total_revenue` 含财务子公司利息收入，**分母只用 `operating_revenue`** | 本期缺 → **不进入成文**（Checkpoint 1）；历史缺 → 增速 / CAGR / 周转率该档留空并标注，进「数据缺失说明」 |
| `operating_cost` | 毛利率、存货周转↓+毛利率↑组合（R036/R057）、核心利润（R055） | FY 十年 + 最新期 / 累计 | L2 → 原文利润表 | 缺 → 毛利率与核心利润不可算，标注「无法判断」；**不许用 0 顶替** |
| `sell_expense` `admin_expense`（仅 `markets:["cn","hk"]`）`rd_expense` | 费用率（R018）、核心利润（R055）、美股研发费用率排除场景（§七 8） | FY 十年 + 最新期 / 累计（`rd_expense` 只要 3 期：港股附注近似值、A 股 2018 年后才单列） | L2 → 原文利润表；美股 SG&A 合并不可拆（坑点 4）→ 该两项**不强制**，改由 `sga_expense` 承接；港股 `rd_expense` 取附注「約為」近似值（L1，`note` 标明） | 任一缺 → 核心利润在该档留空并标注，不许填 0（会把费用节省写成利润改善） |
| `sga_expense`（仅 `markets:["us"]`，10 期） | 美股费用率 / 核心利润的费用侧合并口径 | FY 十年 + 最新期 / 累计 | L1 原文「Selling, general and administrative」> L2（`SellingGeneralAndAdministrativeExpense`） | 缺 → 核心利润与费用率档留空标注；**禁拆成 `sell_expense` + `admin_expense`**，也禁与两者同时填 |
| `finance_expense`（仅 `markets:["cn","hk"]`，10 期） | 财务费用结构、净利息收支定性（核心利润**不**整扣它，只扣 `interest_expense` 正值） | FY 十年 + 最新期 / 累计 | 原文利润表 / 附注 > L2；港股叫「融資成本」 | 缺 → 财务费用档不报；核心利润不受影响（走 `interest_expense`）；美股不列该科目，不强制 |
| `tax_surcharge`（A 股） | 核心利润（R055）、消费税率类行业判据 | FY 十年 + 最新期 / 累计 | 原文利润表 > L2 | A 股缺 → 核心利润不可算；港美股按「置 0」并在报告注明（坑点 4） |
| `interest_expense` | 核心利润（只扣正值，R055）、利息保障倍数（Step 4.5）、利息匹配年化（R011） | FY 十年 + 最新期 / 累计 | 原文利润表 / 财务费用附注 > L2；港股在「財務費用」附注里 | 缺 → 核心利润按 0 利息计并标「利息未扣」；利息保障倍数不报 |
| `operating_profit` `total_profit` `income_tax` | 利息保障倍数 EBIT（Step 4.5）、税务类规则（实际税率 = `income_tax ÷ total_profit`）、利润结构四分法分母（R055） | FY 十年 + 最新期 / 累计 | L2 → 原文 | 缺 → 对应倍数 / 比率不报，标注 |
| `net_profit` `parent_net_profit` `minority_interest_income` | 净现比（R013）、归母/合并偏离与归属结构匹配（R065/R065+）、扣非占比分母（R016/R017）、ROE 自算、股数勾稽 `归母 ÷ EPS ≈ 股数` | FY 十年 + 最新期 / 累计 | 原文「按所有权归属分类」段 > L2；少数股东损益可由 `net_profit − parent_net_profit` 倒算 | 三行缺任一 → 归属切割不做、标「归属口径未核」；少数损益缺而净利 / 归母齐 → 倒算并注明「推算」 |
| `deduct_profit`（A 股必取） | 扣非占比（R016/R017）、七看「扣非与净利差距」 | FY 十年 + 最新期 / 累计 | 原文非经常性损益表 > L2（有的结构化源把它放资产负债表里） | A 股缺 → 剔一次性改用「净利 vs 经调整」口径并标注，进「数据缺失说明」 |
| 桥用可选：`gross_profit` `other_income` `investment_income` `fair_value_change` `asset_impairment_loss` `credit_impairment_loss` `goodwill_impairment` `non_operating_income` `non_operating_expense` `interest_income` | 利润结构四分法（R055：干出来 / 补出来 / 投出来 / 洗出来）、核心利润获现率分母的「其他收益」（R062）、利息收入匹配（R011/C04） | FY 十年 + 最新期 / 累计 | 原文 > L2 | 缺 → 四分法只给可得的档、其余合并为「其他」并标注；`other_income` 缺按 0 计并注明 |

### 现金流量表（累计口径）

| 科目 | 用在哪 | 期次 / 口径 | 优先级链 | 缺失行为 |
|---|---|---|---|---|
| `operating_cash_flow` | 净现比（R013）、核心利润获现率分子（R062）、FCF（R042/R054/R061）、经营 CF 多年为负（R035）、现金流覆盖（Step 4.5）、透支分红（R066）、现金流量肖像（R058） | FY 十年 + 最新期 / 累计 | L2 → 原文现金流量表主表；港股主表可能未被提取（坑点 13）→ 原文「五年财务概要」/ MD&A 现金叙述段；含财务子公司的集团先按 `references/financial-subsidiary-cashflow.md` 四科目还原（坑点 15） | 本期缺 → 不进入成文；历史缺 → 依赖它的全部规则标「无法判断」，不许拿净利代替 |
| `investing_cash_flow` `financing_cash_flow` | 现金流量肖像八型（R058）、跨期漂移 | FY 十年 + 最新期 / 累计 | L2 → 原文 | 缺 → 肖像不判，标注 |
| `capital_expenditure` | FCF、C6 蛮牛预警加判据（坑点 12）、资本开支 ÷ 折旧（七看 / 单字段极值） | FY 十年 + 最新期 / 累计 | **现金付款口径**。原文「购建固定资产、无形资产和其他长期资产支付的现金」> L2；港股年报/H1 用 CFI「購置物業、設備及器材」+「購置無形資產」两行合计；**港股 MD&A「資本開支」五列只有最后两列是年度值**（见 §四 配方 4）——但那是投入/计提口径，应填 `capital_expenditure_accrual`，不得冒充现金口径 | 缺 → FCF 不可算；**禁用 0**（会把「没找到」读成「本期没投」） |
| 可选：`capital_expenditure_accrual`（港股） | 港股季报的 capex 归因；`capital_expenditure` 当期为 null 时的带标记替身 | FY 十年 + 最新期 / 累计 | 原文 MD&A「資本開支」> L2。**港股季报 FCF / capex 类判据若只有投入口径，须标『(计提口径)』，不得与现金口径混算**（同一序列里两口径并存即视为错） | 缺 → 季报 capex 类判据不判或引正文现金口径数，FCF 记「无法判断」；A 股 / 美股不适用 |
| `cash_from_sales`（仅 A 股，`markets:["cn"]`） | 收现比直接法 `cash_from_sales ÷ operating_revenue`（R014：A 股基准 1.13 / 港美股 1.0） | FY 十年 + 最新期 / 累计 | 原文「销售商品、提供劳务收到的现金」> L2；港股间接法不披露时留 null，改用近似法（见 `deferred_revenue` 行） | 缺 → 收现比走近似法并标注「近似」；两法都不可得 → R014「无法判断」；港美股不列该科目，不强制、缺失不算伪缺口 |
| `dividends_paid`（+ 可选 `buyback_paid`） | 透支分红（R066：分红率 > 50% / > 100%）、股东回报率 | FY 十年 + 最新期 / 累计 | 原文筹资活动段 > L2 | 缺 → R066 不判，标注 |

### 资产负债表（时点口径：每个 FY 期末 + 最新期期末）

| 科目 | 用在哪 | 期次 / 口径 | 优先级链 | 缺失行为 |
|---|---|---|---|---|
| `accounts_receivable` + `contract_assets`（后者仅 A 股，`markets:["cn"]`）（+ 可选 `notes_receivable`） | 应收增速 vs 营收 / 占比（R001–R004）、应收周转率、经营性资金优势（R063）、速动比率 | FY 期末十年 + 最新期末 / 时点 | 原文「应收账款 / 合同资产 / 应收票据」单行 > L2；**结构化源常给汇总口径（含贷款、其他应收），对不上回原文**（坑点 18） | 缺 → R001–R004 与 R063 的 应收侧 不判；其他应收款未单列时写「无法判断」，禁止拿汇总字段冒充；港美股不列「合同资产」，该项缺失不算伪缺口 |
| `inventory` | 存货激增 / 周转 / 跌价（R005–R007 / R036 / R057）、速动比率 | FY 期末十年 + 最新期末 / 时点 | L2 → 原文 | 缺 → 存货类规则不判；无存货（轻资产）写 `0.0`，规则标「不适用」 |
| `contract_liab` / `deferred_revenue`（**二选一**，`any_of` 组，三市场都强制，必取 10 期） | 经营性资金优势（R063）、渠道信心、递延收入增加额（收现比近似法 `calc_cash_conversion.py`） | FY 期末十年 + 最新期末 / 时点 | **按原文列示名选一个**：A 股多为「合同负债 / 预收款项」（`contract_liab`，可并 `adv_receipts`）；港股可能列「合約負債」（`contract_liab`，如农夫山泉 / 谭木匠 / 百胜中国）或「遞延收入」（`deferred_revenue`）；美股多列「Deferred revenue」（`deferred_revenue`）。原文 > L2 | **两者都拿不到才算缺口**（同一笔客户预收不重复入包）。缺 → R063 的 应付侧 与近似法不判，标注 |
| `accounts_payable`（+ 可选 `notes_payable`） | 经营性资金优势（R063） | FY 期末十年 + 最新期末 / 时点 | 原文「应付账款 / 应付票据」单行 > L2；汇总口径同 `accounts_receivable` 行（坑点 18） | 缺 → R063 不判，标注 |
| `prepayment` `other_receivables` | 资金优势（R063）、预付款 / 其他应收占比（C05 / R056） | FY 期末十年 + 最新期末 / 时点 | L2 → 原文 | 缺 → 对应占比不报；资金优势按 0 计并注明 |
| `goodwill`（+ 可选 `goodwill_impairment`） | 商誉占净资产（R008）、该减值未减值（R009）、C5 | FY 期末十年 + 最新期末 / 时点 | L2 → 原文；**无商誉写 `0.0` 不写 null** | 缺 → R008/R009 不判，标注 |
| `fixed_assets` `construction_in_progress`（+ 可选 `intangible_assets` `long_term_deferred_expenses` `other_current_assets` `long_term_investment` `non_current_assets`） | 在建工程占比（R024 / C06）、转固信号、短债长投（R060）、单字段极值占比、资产扩张归因（R052） | FY 期末十年 + 最新期末 / 时点 | 原文 > L2（A 股结构化源常缺在建工程） | 缺 → 对应占比 / 归因表缺行，不列 N/A 占位行 |
| `cash_and_equivalents` | 存贷双高（R010）、利息匹配（R011）、受限资金（R012）、现金比率、净负债率 | FY 期末十年 + 最新期末 / 时点 | **原文资产负债表「货币资金」行** > L2；结构化源的「现金及等价物」口径常远小于货币资金（坑点 19 ②） | 缺 → R010–R012 与现金比率不判，标注 |
| `total_assets` `total_liabilities` `total_equity` `parent_equity` `minority_interest_equity` | 资产负债率 / 净负债率（Step 4.5）、资产扩张 vs 营收（R052）、归属结构匹配（R065+）、ROE 自算 `parent_net_profit ÷ parent_equity`、少数股东权益占比 | FY 期末十年 + 最新期末 / 时点 | 原文「资产总计 / 负债合计 / 所有者权益合计」> L2；少数股东权益 = `total_equity − parent_equity` 可倒算 | 缺 → 对应比率不报；`total_assets` 缺时**不许拿流动资产顶替**（坑点 19 ①） |
| `current_assets` `current_liabilities` | 流动 / 速动 / 现金比率（Step 4.5）、流动性（R059） | FY 期末十年 + 最新期末 / 时点 | L2 → 原文 | 缺 → 短期偿债三比率不报 |
| `interest_bearing_debt` `short_term_debt`（+ 可选 `long_term_debt` `bond_payable` `non_current_liabilities_due_1y`） | 存贷双高（R010）、净负债率、现金流覆盖（Step 4.5）、短债长投（R060）、资本驱动型流动性危机（C7） | FY 期末十年 + 最新期末 / 时点 | 原文附注「有息负债 / 短期借款 / 一年内到期的非流动负债」> L2 | 缺 → 倍数不报；R060 标「无法判断」 |
| 可选：`accounts_receivable_related_party` `accounts_payable_related_party` | 关联方占用 / 关联交易类规则 | FY 期末十年 + 最新期末 / 时点 | 原文关联方附注 > L2；A 股 L2 常缺 → 回原文（见 §二 非标量「关联交易」） | 缺 → 关联交易规则走非标量材料，仍不可得则「无法判断」 |

### 行情、股本与市场序列（时点，`as_of` 当日；序列按日 / 周）

| 科目 | 用在哪 | 期次 / 口径 | 优先级链 | 缺失行为 |
|---|---|---|---|---|
| `total_shares` | 透支分红「每股经营 CF」（R066）、股数勾稽 `归母 ÷ EPS ≈ 股数`、市值 | 1 期 / 时点；unit `shares` / `shares_mn` | L2 > 原文股本变动表 | 缺 → 每股口径改用 `basic_eps` 倒推并注明；两者都缺 → R066 不判 |
| `close` | 估值快照、净现金 / 市值量级自检（§八 7） | 1 期 / 时点，键 = `data_through` | L2（交易所 / 行情）> L3；**禁用记忆旧价** | `as_of` 不是最近交易日 → 先要求刷新 |
| `market_series.close` | `calculators/calc_volatility.py` 的收盘价变异系数（≥60 个日 / 周点）、市场位置 | 日线或周线，日期 ≤ `as_of` | L2 > L3 | 序列缺失 / 点数不足 / `freq` 不符 → 在 `issues` 点名 `close`；波动率模块留空并标注 |

## 二、非标量随包材料（不进 `fields`，校验器不管；缺了按"缺失行为"处理）

| 材料 | 用在哪 | 缺失行为 |
|---|---|---|
| **财报原文 TXT**（十个年报 + 最新期定期报告，带行号；港股为繁体） | Step 5b 穿透验证、全部 L1 补位与证据引用（文件名 + 行号） | 缺 → 依赖原文的规则全部「通过但有保留」或「无法判断」，报告开头写明 |
| **审计意见**（审计报告段落：无保留 / 保留 / 无法表示 / 否定；美股 Qualified / Adverse / Disclaimer）+ 3 年内事务所变更记录 | R019（Layer 0）、R020（Layer 0） | 缺 → R019/R020「⚠️ 无法排除嫌疑」继续，不得写「通过」 |
| **报告期内公告标题全表**（A 股全部公告；命中项附原文：重大事项 / 留置 / 立案 / 问询 / 处罚 / 辞职 / 免职 / 停职 / 调价） | Step 2 硬伤核查（R021 质押 / R046 独董 / R047 CFO 离职 / R050 立案）、Step 3 调价归因 | 缺 → Layer 0 的非财报项「无法判断」；**只扫结构化源的风险事件字段不算完成**（SKILL.md Step 2 教训） |
| 调价公告原件（生效日期 / 品种规格 / 价格口径 / 调整前后数值） | Step 3 价格类归因、倒推销量 | 缺 → 不用「提价 X%」二手转述做归因 |
| 账龄分析、坏账政策、存货跌价计提、商誉减值测试与假设、受限资金、折旧政策（年限变化）附注 | R003/R004（账龄 / 坏账）、R007（跌价）、R009（减值测试）、R012（受限资金）、C10 | 缺 → 对应规则降为「通过但有保留」并写明缺哪张附注 |
| 关联交易披露（关联采购 / 销售占比、关联方应收应付） | 关联交易类规则、R056 | 缺 → 关联交易规则「无法判断」 |
| 母公司单体报表（A 股年报：母公司其他应收 / 借款 / 分红回收） | R064 母子报表交叉验证 | 缺（季报只披露合并报表）→ 用最近一期年报，并在「数据缺失」写明，不标「无法判断」（坑点 19 ④）；港美股按边界处理（坑点 8） |
| 分部 / 区域收入、客户与供应商集中度、员工人数、海外收入占比 | 业务异常（R039–R045）、海外类规则、七看「人均产出」、排优「可理解性」 | 缺 → 相关规则「无法判断」或按财报叙述性披露作定性，不编数 |
| 同行各自的数据包（或同口径十年序列） | 毛利率同行对比（R015/R032）、Step 6 排险六项证据矩阵的定量部分 | 缺 → 同行对比不做，排险只做定性半边并标注 |
| 交易所问询函 / 监管措施 / 做空报告 / 集体诉讼（美股）/ 股权质押与冻结公告 | Layer 0 美股额外硬伤信号、R021、八问「外部信号」 | 缺 → 对应硬伤「⚠️ 无法排除嫌疑」 |
| 业绩会 / 电话会纪要或转写 | 管理层解释（必须能在财报正文或附注里找到，否则按二手处理） | 缺 → 管理层解释段不写，标注「未取得电话会材料」 |
| 上一次排雷报告与跟踪项（担忧 / 证伪条件） | Step 0.5 查库闸门：逐条核销、显式回应 | 缺 → 跳过核销，不在读取上卡住 |

## 三、缺失处置总则（拿到 `issues` 之后）

1. **本期核心字段缺 → 不进入成文**，先回源补数（Checkpoint 1）。核心 = `operating_revenue` `operating_cost` `operating_cash_flow` `parent_net_profit` `total_assets` `cash_and_equivalents` 的 `data_through` 值。
2. **历史期缺 → 对应规则标「无法判断」并写明缺哪一项**，不进正文结论，进「数据缺失说明」；能从原文自算的先补（SKILL.md §八 3），禁止用「无法判断」代替可完成的计算。
3. **`null` 永远不当 0 用**；`0.0` 只用于已核实为 0（无商誉、无存货、无研发资本化）。表格里每个 0 都要能说出恒等式来源（SKILL.md §八 7）。
4. **两期同口径才算错**：同一指标出现两个数先判口径（营业总收入 vs 营业收入、货币资金 vs 现金等价物、贸易应收 vs 汇总应收、原币 vs 折算币），不同口径两处都写标签。
5. **降级源 ≠ 降级标准**：换备用来源后核验标准不得放松（SKILL.md §八 4）。

## 四、生产者侧备包知识（原 Step 1「港股十年序列取数配方」去向；业务侧读包时按此核对）

1. **两段拼十年**：最新年报「財務概要／簡明綜合全面收益表」给最近五年；五年前那份年报的同一张表给再往前五年。重叠年份逐位对上才入包。
2. **列序陷阱**：五年表一律**左老右新**（N-4→N），取完先拿首尾两年与已知锚点（当年收入 / 归母净利）对齐。
3. **OCF**：各年「經營活動所得現金流量淨額」行（本年、上年两列），逐年取。
4. **Capex**：MD&A「資本開支」行五列——**只有最后两列是本年和上年**，前几列是季度数，别当年度值。
5. **比率自算**：毛利率、净利率、OCF÷净利、capex÷收入、ROE 全部用原币数自己除，**不要把二手已算好的比率塞进包**；ROE 口径固定为「归母净利 ÷ 年末归母权益」，半年 / 季度数据简单年化须加 `*`。
6. **币种**：全包一个币种（`data-bundle.md` §2）；结构化源的港股序列可能是港元折算口径，先拿一个重叠年份对年报核一次，对不上就全部改用年报原币重算（SKILL.md 坑点 14）。
7. 港股原文是繁体，找科目用繁体关键词（負債 / 溢利 / 回購 / 資本開支）；通用提示见 `../invest-shared/data-bundle.md` §9。

## 五、计算器 ↔ 字段（`calculators/run_bundle.py` 吃什么）

| 模块 | 脚本 | 输入字段（标准名） | 口径 |
|---|---|---|---|
| CAGR | `calc_cagr.py` | `operating_revenue`（缺则 `total_revenue`）FY 序列 | 首末 FY 之间的复合年增长率 |
| 资产周转率 | `calc_asset_turnover.py` | 营收 FY ÷ `total_assets` FY 期末 | 逐年 |
| 应收周转率 | `calc_receivable_turnover.py` | 营收 FY ÷ `accounts_receivable` FY 期末 | 逐年 |
| 收现比 | `calc_cash_conversion.py` | 直接法 `cash_from_sales ÷ operating_revenue`；近似法 `operating_revenue` `accounts_receivable` `deferred_revenue`（缺则 `contract_liab + adv_receipts`） | FY 逐年；近似法首年无上期数为空 |
| Layer 2 | `calc_layer2.py` | 核心利润：`operating_revenue` `operating_cost` `tax_surcharge` `sell_expense` `admin_expense` `rd_expense` `interest_expense`（只扣正值）`operating_cash_flow` `other_income`（美股只有 `sga_expense` 时核心利润按缺项不判，见 §一 费用类按市场分工）；资金优势：`notes_payable` `accounts_payable` `contract_liab` `notes_receivable` `accounts_receivable` `prepayment` `contract_assets` `operating_revenue`；肖像：`operating_cash_flow` `investing_cash_flow` `financing_cash_flow`；归属：`minority_interest_income` `net_profit` `minority_interest_equity` `total_equity` | 逐年（FY + 最新期）逐次调用 |
| 波动率 | `calc_volatility.py` | ROE = `parent_net_profit` FY ÷ `parent_equity` FY 期末（年度变异系数）；`market_series.close`（收盘价变异系数） | 通用变异系数，`roe` 只是计算器约定的输入键 |
| 排险·偿债能力（Step 4.5） | `calc_solvency.py` | 短期偿债：`current_assets` `current_liabilities` `cash_and_equivalents` `inventory`；资本结构：`total_liabilities` `total_assets` `total_equity` `interest_bearing_debt`；利息与现金流覆盖：`operating_profit` `interest_expense` `operating_cash_flow` `capital_expenditure`（可选 `depreciation_amortization`） | 逐年（FY + 最新期）+ 跨期排险红灯汇总；缺值不填 0，已集成进 `calculators/run_bundle.py` |
| 财务子公司 OCF 还原（坑点 15） | `calc_fin_sub_ocf.py` | 主表 `operating_cash_flow` + 四科目输入 JSON（`customer_deposits_net` `customer_loans_net` `central_bank_deposits_net` `interbank_lending_net`，均须显式给数值或 `0.0`，禁 `null` 静默按 0） | 流入侧减、流出侧加（`references/financial-subsidiary-cashflow.md`）；在 `run_bundle.py` 通过 `--fin-sub-file <四科目.json>` 接入，可独立 CLI 运行 |

## 六、坑点 → 本单去向（验收：取数知识零遗漏）

SKILL.md §九 坑点编号不变；下表说清每条取数知识现在住在哪。

| 坑点 | 性质 | 去向 |
|---|---|---|
| 0 | 执行纪律 | 内联 Python 的平台分叉 → `references/local-orchestration.md` §二；「开工先扫已有工具」改为先回 `issues`；结构化源返回结构 `data={income,balance,cashflow}` 的口径说明 → 本单口径列 + `../invest-shared/data-bundle.md` §4 |
| 1 | 结构化源服务挂掉的重启命令 | **生产者命令，移出业务 skill**；业务侧只记：`issues` 大面积点名同一字段 / 同一期 → 暂停汇报等回补 |
| 2 | 港股字段映射 | `../invest-shared/standard-fields.json` 别名表（`finance_cost` → `finance_expense`；`DeferredRevenue` → `deferred_revenue`）；繁体关键词提示留 SKILL.md |
| 3 | 港股 OCF 口径 | 留 SKILL.md（分析规则）；本单 `operating_cash_flow` 行 |
| 4 | 美股口径（无税金及附加 / SG&A 合并 / LIFO） | 本单 `tax_surcharge` `markets: ["cn"]` + `sell_expense`/`admin_expense` 标 `["cn","hk"]` 且由 `sga_expense`（`["us"]`）替代；其余留 SKILL.md |
| 5 | 核心利润口径 | 留 SKILL.md；`run_bundle.py` 按「只扣利息费用正值」执行 |
| 6 | 单位统一 / 禁填 0 | `../invest-shared/data-bundle.md` §4（`0.0` vs `null`）+ 本单 §三 |
| 7 | 跨期纪律 / R011 两级阈值 | 留 SKILL.md（分析规则） |
| 8 | 母子模块边界 | 留 SKILL.md；本单 §二「母公司单体报表」 |
| 9 | 并行取数（每批 5 个指标 / 贴近报表表述） | **生产者命令，移出**；业务侧只记：同一公司多期必须同一口径（坑点 9 原地指针） |
| 10 | 排雷 ≠ 荐股 | 留 SKILL.md |
| 11 | 平台型企业规则裁剪 | 留 SKILL.md |
| 12 | C6 蛮牛预警误报 | 留 SKILL.md |
| 13 | 港股年报 TXT 现金流量表主表可能未被提取 | 原文材料性质留 SKILL.md；降级链 ③ 改为数据包 L2 现金流序列；TXT 转换属生产者（`data-bundle.md` §9） |
| 14 | 港股结构化序列 = 港元折算口径 | 本单 §四 第 6 条 + `data-bundle.md` §2（全包一个币种）；SKILL.md 坑点 14 改为口径表述 |
| 15 | 含财务子公司的现金流扰动 | 留 SKILL.md + `references/financial-subsidiary-cashflow.md`；本单 `operating_cash_flow` 行 |
| 16 | 共享固化计算器优先 | 本单 §五 + `calculators/run_bundle.py`（路径改相对） |
| 17 | R065+ 归属结构匹配的取数路径 | 本单利润表归属三行 + 资产负债表权益五行（`minority_interest_income` / `minority_interest_equity`，缺则倒算）；原文关键词留 SKILL.md |
| 18 | 港股结构化源应收 / 应付 = 汇总口径 | 本单 `accounts_receivable` / `accounts_payable` 行（贸易口径单行数）；SKILL.md 坑点 18 改为口径表述 |
| 19 | A 股结构化源信封四字段坑 | ① `total_assets` 行 ② `cash_and_equivalents` 行 ③ `operating_revenue` vs `total_revenue` 行 ④ §二「母公司单体报表」；`standard-fields.json` 对应 note |
| Step 1 配方 | 港股十年序列取数（两段拼 / 左老右新 / capex 五列 / ROE 口径） | 本单 §四（生产者侧备包知识） |
| Step 1 分工 | 原始三大表走主源、附注科目兜底、港股 `finance_cost` | 本单各行的优先级链 + `standard-fields.json` 别名表 |
| Step 2 命令 | 公告全表查询与下载 | **生产者命令，移出**；材料要求见本单 §二「公告标题全表」 |
| Step 0.5 | 查库闸门（旧产出 / 跟踪项核销） | `references/local-orchestration.md` §一；材料见本单 §二「上一次排雷报告与跟踪项」 |

## 跨 skill 复用（先预检，2026-12-04 加）

本 skill 的固化指标要 10 期以上序列，字段集与拆解/3R 不互为子集。拿别的 skill 备的包直接跑，会在预检处被拦（`run_bundle.py` 默认预检，`--skip-validate` 才跳过）：

- 实测：按 `earnings-teardown/markets/cn` 备的 20 期茅台包，过本单缺 11 项 —— `interest_expense`（0/10）、`deduct_profit`（3/10）、`prepayment`、`accounts_payable`、`other_receivables`、`goodwill`、`current_assets`、`current_liabilities`、`interest_bearing_debt`、`short_term_debt`、`contract_assets`。
- 差集怎么算：`python3 ../invest-shared/scripts/requirements_diff.py <bundle> --src <生产者需求单> --dst data-requirements.md`（`--strict` 有 blocking 缺口时 exit 1）；按市场路由时改指对应市场单，如 A 股：`python3 ../invest-shared/scripts/requirements_diff.py <bundle> --src ../earnings-teardown/markets/cn/requirements.md --dst markets/cn/requirements.md --strict`。
- 结论：**一份包喂两个 skill 前，先按差集补齐或让消费方显式降级**；不要指望「拆解包」= 「排雷包」。

