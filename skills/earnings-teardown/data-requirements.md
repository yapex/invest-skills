# earnings-teardown 数据需求单

> **三市场独立满血需求单（主入口）**：A 股 / 港股 / 美股已拆为三个一等公民市场规格（配置源：`scripts/market_specs.py`），不再把港美规则写成 A 股补丁：
> - A 股（`cn`）：[`markets/cn/requirements.md`](markets/cn/requirements.md)
> - 港股（`hk`）：[`markets/hk/requirements.md`](markets/hk/requirements.md)
> - 美股（`us`）：[`markets/us/requirements.md`](markets/us/requirements.md)
>
> **推荐开工校验命令**（自动按 `meta.market` 路由到对应市场满血单，exit 0 才动手）：
> `python3 scripts/validate_market.py <bundle.json>`
>
> 本文件保留三市场合并总表与通用缺失处置总则，供跨市场查阅与旧调用（`validate_bundle.py --requirements data-requirements.md`）向后兼容。
> 本 skill **只声明要什么**，不关心数据从哪来。谁准备、怎么准备、格式与校验见 `../invest-shared/data-bundle.md`。
> 字段名全部是 `../invest-shared/standard-fields.json` 的标准名；"优先级链"只用来源层级表达：**L1 财报原文 > L2 结构化转载层 > L3 第三方**。财报科目永远不接受 L3。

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

`min_periods` 的来历：12 期 = 3 年同期（§一"横向对比至少 3 期同期"）+ 环比三期（§六 22）+ 连续累计供单季倒算（§六 11、14）；20 期 = 5 年序列看斜率（§五 ⑨ 基本盘；周期股席勒要 10 年，profile 另提）；时点项 3 期 = 期末 / 上季末 / 年初（§六"资产负债表关键科目环比必查"）。
**20 期是 A 股口径，港美 12 期**：`total_revenue` 拆成两条按 `markets` 分市场强制——`{"markets": ["cn"]}` 要 20 期（A 股有完整季度累计序列），`{"markets": ["hk", "us"]}` 只要 12 期（港美股按年报/中报/季报披露，5 年以上的 20 期季度累计结构性不可得，按 20 期要只会把伪缺口固化进每一份港美股包）。
**费用三项按市场分工**：`sell_expense` / `admin_expense` / `finance_expense` 只对 `["cn","hk"]` 强制；美股利润表只列一行合并的 `Selling, general and administrative`，「财务费用」也没有对应科目（利息在 `Other income/(expense), net` 内净额化），美股改用 `sga_expense`（`markets: ["us"]`，3 期即可）承接。**`sell_expense`/`admin_expense` 与 `sga_expense` 不得同时填**——同一笔 SG&A 记两处，核心利润会双扣。
`contract_liab` / `deferred_revenue` 是 **`any_of` 二选一组**（`{"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 3}`）：同一笔客户预收原文只会按一种名目列示，组内任一字段满足 3 期即整组通过，两者都备不齐才算缺口；缺口标签写 `any_of(contract_liab|deferred_revenue)` 并列出各成员实际期数。
`deduct_profit` 列 optional 是因为港美股没有这个概念；**A 股拆解它是必取**（§六 6 剔一次性用扣非），缺了要在 `issues` 点名。
`rd_expense` 只要 3 期，是唯一低于 12 期的利润表项：港股研发在附注（常只给「約為」近似值），A 股 2018 年后才单列该科目——按 12 期要会在每一份港美股包上固化成永久伪缺口。
`capital_expenditure_accrual` 只要 3 期、且只对港股强制：它是港股**季报**主表缺现金口径时的投入/计提口径替补（MD&A「資本開支」），年报/H1 有 CFI 两行合计的现金口径。把 12 期套在 accrual 上等于逼生产者在年报里找季报才用的口径，只会固化伪缺口。

## 零、字段缺失严重度（`required[].severity`）

每个 `required` 条目都带 `severity`，三档；缺省（不写）= `blocking`，老需求单行为不变。

| 档 | 含义 | 缺了怎么办 | 校验器对**未登记**缺口的处置 |
|---|---|---|---|
| `blocking` | 没它算不出核心指标 | 拒绝出结论，回补数据 | ERROR（exit 1） |
| `degraded` | 有它更好 | 出结论，相关判断标「不判」 | WARN（不影响退出码） |
| `optional` | 补充信息 | 只在缺口清单列一行 | INFO |

- **`blocking`（8 个，2026-12-02 老板定）**：收入行、`operating_cost`、`parent_net_profit`、`operating_cash_flow`、`total_assets`、`parent_equity`、`total_shares`，外加 `period_end`。
  **收入行按市场二选一**（2026-12-04 定）：A 股（`cn`）= `operating_revenue`（营业收入；`total_revenue` 含财务子公司利息，差 20 亿级，不可替代）；港股/美股 = `total_revenue`（`operating_revenue` 在港美报表里很多公司根本没有，腾讯即是——2026Q3 实盘撞出：只备 `total_revenue` 的港股季报被 `operating_revenue` 挡在闸门外）。所以需求单里 `operating_revenue` 只标 `markets: ["cn"]`，港美的收入行由 `total_revenue` 承担（`degraded` 档 + `calc_verify` 的 blocking 闸门按市场选口径）。`period_end` 是**每期条目的期末日而不是标准字段**，不写进需求单 JSON：财年键包缺它已由契约 §3「期末锚」直接判 ERROR（期数/期末语义的唯一事实锚）。
- **`degraded`（15 条 / 14 个字段）= 被 `scripts/calc_verify.py` 任一公式直接消费的其余字段**。判定逐条按实现核过（不是凭印象）：

  | 字段 | 消费它的公式 / 函数 |
  |---|---|
  | `total_revenue`（cn / hk+us 两条） | `bundle_io.revenue_for_ratios` 回落分母、`SQ_FIELDS` 单季倒算、`bundle_series_summary` 营收与毛利、分部加总核验分母 |
  | `sell_expense` / `admin_expense` | `calc_core_profit` 费用侧（无 `sga_expense` 时） |
  | `sga_expense` | `calc_core_profit` 费用侧（美股合并 SG&A） |
  | `rd_expense` | `calc_core_profit` 研发项 |
  | `tax_surcharge` | `calc_core_profit` 税金及附加项 |
  | `basic_eps` / `diluted_eps` | `extract_period_inputs` 的 `eps` → 股数勾稽 `归母÷EPS` |
  | `capital_expenditure` | `calc_fcf`、`calc_single_quarter` 单季 CapEx 倒算、`extract_period_inputs` 的 `capex` |
  | `capital_expenditure_accrual` | `_capex_with_basis` 的现金口径回退（FCF 标「(计提口径)」） |
  | `accounts_receivable` / `inventory` | `bundle_series_summary` 应收 / 存货环比 |
  | `any_of(contract_liab\|deferred_revenue)` | `bundle_series_summary` 预收环比（候选组，`contract_liab` 优先） |
  | `weighted_avg_shares` | `extract_period_inputs` 的 `shares_wa` → 股数勾稽分母（缺失才回退 `total_shares`） |

- **`optional`（17 条）= 剩下的**：`finance_expense`、`operating_profit`、`total_profit`、`income_tax`、`net_profit`、`minority_interest_income`、`investing_cash_flow`、`financing_cash_flow`、`cash_from_sales`、`contract_assets`、`fixed_assets`、`construction_in_progress`、`total_liabilities`、`total_equity`、`minority_interest_equity`、`cash_and_equivalents`、`close`。这些字段进报告规则（利润桥、融资段、净现金、市值等）但 `calc_verify.py` 不直接拿它们算指标。
- **已登记（`issues` 点名「字段@期间」）的缺口，三档一律合规**——`severity` 只决定**未登记**缺口的噪音级别，不改变契约 §5「登记即合规」。腾讯/苹果那种「期数不足 / 同比基期缺值」的老包因此不新增 ERROR（`旧包不受影响` 的落地点）。
- `total_revenue` 按市场拆的两条必须同为 `degraded`；同一字段在多条条目里标不同档 → 校验器报 ERROR（缺失行为会不确定，宁可先拦住）。
- 已定（2026-12-04）：`interest_expense` 从 `optional` 升 `degraded`（仅 `cn`）——它被 `calc_core_profit` 消费，列 optional 会让合规包算出「核心利润 N/A」。升 degraded 后缺它报 WARN 而非 INFO，三份老包的缺口口径相应变化（已知并接受）。

## 一、科目 → 期次 → 口径 → 优先级链 → 缺失行为

"缺失行为"是业务 skill 拿到 `issues` 后怎么处置——校验器只管缺口有没有登记，处置规则在这里。

### 利润表（累计口径；单季由本 skill 倒算，生产者不要自己算好塞进来）

| 科目 | 用在哪（SKILL.md 条目） | 优先级链 | 缺失行为 |
|---|---|---|---|
| `total_revenue` / `operating_revenue` | 毛利率(六1)、YoY(六5)、营收结构、收现比分母、历史周期(六18) | L2 序列 → 本期 L1 原文主表；A 股两者有差（含财务子公司利息收入），精确比对用 `operating_revenue` | 缺本期 → **不进入成文**（§三.0 核验闸门）；缺历史 → 对应节标 N/A 并进「没答完的问题」。期数**分市场要**：A 股 `total_revenue` 20 期（`markets:["cn"]`），港美 12 期（`markets:["hk","us"]`）——港美 20 期季度累计结构性不可得 |
| `operating_cost` | 毛利率、单季成本同比(六12)、核心利润(六13)、利润桥(六17/26) | 同上 | 同上；单季成本同比算不出 → 盈利节写明"单季口径不可得" |
| `sell_expense` `admin_expense` `rd_expense` `finance_expense`（前两项与 `finance_expense` 仅 `markets:["cn","hk"]`） | 单季倒算逐行(六11)、核心利润(六13)、比率桥④(六26)、回暖归因(销售费用率) | L2 → 原文利润表；A 股结构化源常缺销售/研发 → 原文。`rd_expense` 期次只要 3 期：**港股取附注近似值（L1，`note` 标「約為」）**，A 股 2018 年后才有单列科目 | 任一缺 → 核心利润与桥在该档留空并标注，**不许用 0 顶替**（会把费用节省写成利润改善）；若原文把研发并入一般及行政开支（如腾讯），填 null 并在 issues 说明，**禁自行拆分** |
| `sga_expense`（仅 `markets:["us"]`，3 期） | 同上（核心利润、比率桥④、销售+管理费用率合并口径） | L1 原文利润表「Selling, general and administrative」> L2 结构化层（`SellingGeneralAndAdministrativeExpense`） | 美股**只列合并 SG&A**，不拆销售/管理——缺 → 核心利润与费用率档留空并标注；**禁拆成 `sell_expense` + `admin_expense`**（拆分会双扣），也禁与两者同时填 |
| `tax_surcharge`（A 股） | 单季倒算(六11)、核心利润、比率桥③、消费税率(坑点 23) | 原文利润表 > L2 | 缺 → 核心利润不可算，盈利节标注 |
| `operating_profit` `total_profit` `income_tax` | 利润桥到税前(六17)、桥接校验 `毛利−三费−税附≈利润总额`(六11)、比率桥⑤ | L2 → 原文 | 缺 → 桥接校验跳过并标注"未校验" |
| `net_profit` `parent_net_profit` `minority_interest_income` | 归属切割三行核对 `归母+少数=净利`(偏差>1%查明)、合并范围排查(坑点 18/19)、净现比分子分母、股数勾稽(六3) | 原文「按所有权归属分类」段 > L2；少数股东损益可由 `net_profit − parent_net_profit` 倒算 | 三行缺任一 → 切割核对不做、⚠️标"归属口径未核"；少数股东损益缺且净利/归母齐 → 倒算并在报告注明"推算" |
| `basic_eps` / `diluted_eps` | 股数勾稽 `净利÷EPS≈股数`(六3，含拆并股调整)、估值 PE | 原文 > L2；单位 `<CCY>_ps` | 缺 → 股数勾稽不做；PE 用 `market_cap / parent_net_profit` 替代并注明 |
| `deduct_profit`（A 股必取） | 剔一次性(六6)、席勒序列(坑点 21) | 原文非经常性损益表 > L2（有的结构化源放在资产负债表而非利润表里） | 缺 → 剔一次性只能用"GAAP→Non-GAAP"口径并标注；A 股缺它进「没答完的问题」 |
| 桥用可选：`investment_income` `other_income` `fair_value_change` `asset_impairment_loss` `credit_impairment_loss` `non_operating_income` `non_operating_expense` | 利润桥(六17)、比率桥⑤、权益法收益现金验证 | 原文 > L2 | 缺 → 桥的"其他"档合并列示并标注 |
| `interest_expense` `interest_income` | 财务费用拆解、利息资本化 | 原文附注 > L2 | 缺 → 财务费用只报净额 |

### 资产负债表（时点口径；三个读数：期末 / 上季末 / 年初）

| 科目 | 用在哪 | 优先级链 | 缺失行为 |
|---|---|---|---|
| `accounts_receivable` + `contract_assets`（后者仅 A 股，`markets:["cn"]`） | 应收三读数(诊断 4)、隐性让价①、边缘科目扫描；**两者必须一起看**（A 股） | L2 → 原文 | 缺 → 应收节只报可得的一项并注明；港美股不列「合同资产」，该字段不强制、缺失不算缺口 |
| `inventory` | 隐性让价②、环比五科目、品类存货(坑点 15) | L2 → 原文 | 缺 → 压货信号不判，标注 |
| `contract_liab` / `deferred_revenue`（**二选一**，`any_of` 组，三市场都强制） | 隐性让价③、环比五科目、渠道信心、收现比近似法 | **按原文列示名选一个**：A 股多为「合同负债 / 预收款项」（`contract_liab`，可并 `adv_receipts`）；港股可能列「合約負債」（`contract_liab`，如农夫山泉 / 谭木匠 / 百胜中国）或「遞延收入」（`deferred_revenue`）；美股多列「Deferred revenue」（`deferred_revenue`）。原文 > L2；`deferred_revenue` 取 L1 附注 | **两者都拿不到才算缺口**（同一笔客户预收不重复入包，两字段可只填一个）。缺 → 渠道信心与近似法不判，标注 |
| `fixed_assets` + `construction_in_progress` | 转固信号(诊断 3：在建↓+固定↑)、CapEx 从资产端倒推 | 原文 > L2（A 股结构化源常缺在建工程） | 缺 → 转固信号与 CapEx 资产端验证都不做并标注；**不许用借款/担保推 CapEx 用途** |
| `total_assets` `total_liabilities` `total_equity` `parent_equity` `minority_interest_equity` | 少数股东权益占比 vs 损益占比(明股实债信号)、ROE、合并范围排查(权益跳变) | L2 → 原文；少数股东权益 = `total_equity − parent_equity` 可倒算 | 缺 → 明股实债信号不判 |
| `cash_and_equivalents` | 净现金（估值口径见 ../invest-shared/valuation-params.md §五） | L2 → 原文 | 缺 → 净现金不报，估值节注明 |
| `prepayment` `other_receivables` `goodwill` | 边缘科目两期扫描、关联方占用、商誉减值 | L2 → 原文；无商誉写 `0.0` 不写 null | 缺 → 边缘科目表缺行（不列 N/A 占位行） |
| 可选：`short_term_debt` `long_term_debt` `bond_payable` `interest_bearing_debt` | 融资段、OCF/带息债务 | L2 → 原文 | 缺 → 带息债务口径不报 |

### 现金流量表（累计口径；单季倒算 OCF / CapEx / FCF 三项都要）

| 科目 | 用在哪 | 优先级链 | 缺失行为 |
|---|---|---|---|
| `operating_cash_flow` | FCF(六2)、单季倒算(六14)、净现比、核心利润获现率 | L2 → 原文；含财务子公司的集团先加金融板块滤镜(坑点 17) | 缺 → FCF/净现比不可算，现金节标 N/A |
| `capital_expenditure` | FCF、CapEx 归因、三口径(计提/付款/预付) | **现金付款口径**。A 股：原文现金流量表「购建固定资产、无形资产和其他长期资产支付的现金」> L2（结构化源常只有三个净额，必回原文）；港股：年报/H1 用 CFI「購置物業、設備及器材」+「購置無形資產」**两行合计**，**季报主表无此行**；美股：'Purchases of property and equipment'；取不到写 null | 缺 → FCF 不可算；**禁用 0**（会把"没找到"读成"本期没投"）；**禁用计提口径冒充**（见下一行） |
| `capital_expenditure_accrual`（仅港股，`markets:["hk"]`） | 港股季报的 CapEx 归因；FCF 在现金口径缺失时的**带标记回退** | **投入/计提口径**。原文 MD&A「資本開支」> L2；港股季报必填 3 期；A 股/美股不适用 | 缺 → 季报 CapEx 只能引正文现金口径数或 FCF 记 N/A；**禁止与 `capital_expenditure` 混填同一字段、混算同一序列** |
| `investing_cash_flow` `financing_cash_flow` | 融资段逐行（回购/分红/增发/发债/还债，坑点 6） | L2 → 原文 | 缺 → 资本方向逆转信号不判 |
| `cash_from_sales`（仅 A 股，`markets:["cn"]`） | 收现比 `收现÷营收`（坑点 17 判主业看收现比不看 OCF 绝对值）、获现率 | 原文 > L2；港股结构化源里同名概念常是比率不是金额，取数时确认量纲 | 缺 → 收现比不报；港美股不披露该科目，改用 `deferred_revenue` 的近似法并标注「近似」 |

**CapEx 两口径约定**：FCF 一律 OCF − `capital_expenditure`（现金付款口径）。① 港股季报：主表无现金口径单行 → `capital_expenditure_accrual` 必填（MD&A「資本開支」），现金口径登记缺口；该期 FCF 若只有 accrual 可用，FCF 必须标「(计提口径)」，不得与现金口径混算。② 港股年报/H1：现金口径用 CFI「購置物業、設備及器材」+「購置無形資產」两行合计。③ A 股 / 美股：只有现金口径，accrual 不适用。④ 两口径同期可差 20%+（腾讯 2026Q3：计提 814.33 亿 vs 付款 651 亿）——同一序列里出现两个口径即视为错。

### 行情与股本（时点，`as_of` 当日）

| 科目 | 用在哪 | 优先级链 | 缺失行为 |
|---|---|---|---|
| `close` | 估值快照、PE | L2（交易所/行情）> L3；**禁用记忆旧价** | `as_of` 不是最近交易日 → 先要求刷新，不进估值节 |
| `total_shares` | 市值、每股净资产、摊薄(六15) | 原文（股本变动表 / 港股月报表或公告封面 / 美股 10-K 封面）> L2 | 缺 → 市值、每股净资产与摊薄不算（股数勾稽另走 `weighted_avg_shares`） |
| `weighted_avg_shares` | 股数勾稽(六3) `净利÷EPS≈加权平均股数` | 原文每股盈利附注「已发行普通股（剔库存股）加权平均数」> L2；单位 shares / shares_mn | 缺 → 勾稽回退 `total_shares`（期末口径，输出标 `period_end`）；两者都缺 → 勾稽输出 N/A，**不许当 0** |

**期末 vs 加权平均是两个数，禁混填**：`total_shares` 只装期末已发行（剔库存股），用于市值 / 每股净资产；`weighted_avg_shares` 只装期间加权平均（基本），用于净利÷EPS 勾稽。港股季报原文常常只披露加权平均（如腾讯 2026 三季报 9M 加权平均 9,023 百万股）——此时 `total_shares` 登记缺口（待月报表/公告封面补期末数），勾稽走加权平均并在报告里标注用的是哪一口径。**原文直提路径（`references/raw_inputs.md`）同步适用同一条件豁免**：`market="hk"` 且期间为 `Q1`/`Q3`、该期 `weighted_avg_shares` 有值而 `total_shares` 缺 → 不触发 blocking 拒绝计算，降级出核心指标并提示「市值/每股净资产/PB 不可算」；`weighted_avg_shares` 也缺、`H1`/`Q2`/`Q4`/`FY` 或非港股 → 照旧阻断。

### 非标量随包材料（不进 `fields`，校验器不管；缺了按"缺失行为"处理）

| 材料 | 用在哪 | 缺失行为 |
|---|---|---|
| **分部收入表**（两期绝对值、母子分层、财报披露的每个维度都全：区域/渠道/业务线/品类/客户） | 证据块·营收结构；增量贡献率 + 剔除明星子项剩余增速(六4)；A 股 Q3 无分部表 → 用 H1 口径并显式声明(坑点 27)；叙述性披露的子项(坑点 13)、品类口径跨期会变(坑点 15) | 缺 → 营收结构节只报总盘，进「没答完的问题」 |
| 产销量 / 客单价 / ARPU / take rate | 量价拆分与均价趋势 | 缺 → 量价不拆，标注 |
| 一次性项官方脚注（税前/税后/对 EPS 影响） | 剔一次性(六5/6) | 缺 → 被污染口径整段标「禁用」而不给调整后口径 |
| 业绩指引（标来源：原文 or 电话会） | actual 与 forecast 永不混排(六7) | 缺 → 估值节不写指引 |
| 电话会 transcript / 投关记录（近 2–4 期，含上期） | §七全部；管理层态度读数 2/4 需要上期稿 | 缺 → 报告开头写明「本次未取得电话会材料」+ 已尝试动作 |
| 同业各自的 bundle | 证据块·同业对比（只列拿到真实数据的公司；跨公司一律单季口径） | 缺 → 同业节不出现 N/A 占位行 |
| 报告期事件清单（调价/投产/渠道政策/人事/并购，来自临时公告） | 事件时间线前置、合并范围排查(坑点 18) | 缺 → 事件节只写财报内的里程碑 |

## 二、缺失处置总则（拿到 `issues` 之后）

1. **本期核心字段缺 → 不进入成文**，先回源补数（§三.0 核验闸门）。核心 = `operating_revenue` `operating_cost` `parent_net_profit` `operating_cash_flow` `capital_expenditure` 本期值。
2. **历史期缺 → 对应分析降级并标注**，不进正文结论，进「没答完的问题与建议」并写清是"内部材料没有"还是"有但无法定量"。
3. **`null` 永远不当 0 用**：任何比率、桥、倒算遇到 null 就留空标注，不填 0、不估算（§六 10）。
4. **两期同口径才算错**：同一指标出现两个数先判口径（坑点 25），不同口径两处都写标签。

## 三、坑点 → 本单去向（验收：取数知识零遗漏）

SKILL.md §十 坑点编号不变；下表说清每条取数知识现在住在哪。

| 坑点 | 性质 | 去向 |
|---|---|---|
| 0 | 口径（income 累计；同业累计单调性校验） | 留 SKILL.md（改为数据包口径表述）；单调性校验 = `Q1 ≤ H1 ≤ Q3 ≤ FY` |
| 1 | A 股 `total_revenue` 含财务子公司利息 | `standard-fields.json` note + 本单利润表首行 |
| 2 | 港股公告繁体 | 留 SKILL.md（读原文要用）；通用提示 `data-bundle.md` §9 |
| 3 | 季报原文获取命令 | **生产者命令，移出业务 skill**（留在数据管线侧） |
| 4 | 结构化源披露当日滞后一期 | `data-bundle.md` §9；`data_through` ≠ 本期 → issues |
| 5 | EPS 暴涨先拆一次性 | 留 SKILL.md（分析规则） |
| 6 | 融资段逐行读 | 留 SKILL.md；对应 `financing_cash_flow` `dividends_paid` `buyback_paid` |
| 7 | 电话会取数命令 | **生产者命令，移出**；材料要求见本单"非标量" |
| 8 | 财年 ≠ 日历年 | 期间键用财年键 `FY{YYYY}Q{n}`（YYYY = 公司财年标签，`data-bundle.md` §3），每期带 `period_end`；美股须声明 `meta.fiscal_year_end`；标题用财年标识留 SKILL.md |
| 9 | 结构化源分批查询 | **生产者命令，移出** |
| 10 | 动笔前读模板 | 留 SKILL.md |
| 11 | 现价当场取 | 本单行情行：`close` 以 `as_of` 为准 |
| 12 | 港股管理层原话在新闻稿 | 留 SKILL.md（材料性质，非工具） |
| 13 | 分部叙述性披露 | 留 SKILL.md；本单"非标量" |
| 14 | 港股双口径表 | 留 SKILL.md |
| 15 | 品类口径跨期会变 | 留 SKILL.md；本单"非标量" |
| 17 | 含财务子公司现金流扰动 | 留 SKILL.md；本单 `operating_cash_flow` 优先级链 |
| 18 | 合并范围变动 | 留 SKILL.md；本单归属三行 |
| 19 | 少数股东科目地图 | 本单归属三行（标准名）；原文关键词留 SKILL.md |
| 20 | 结构化源字段名先核对 | **生产者事项，移出**（别名表在 `standard-fields.json`） |
| 21 | 扣非在资产负债表 + 股本扩张 EPS 不可直比 | `deduct_profit` note；席勒与 EPS 调整留 SKILL.md |
| 22 | 五年摘要左旧右新 | `data-bundle.md` §9 |
| 23 | 白酒消费税税率摆动 | 留 SKILL.md；用 `tax_surcharge / operating_revenue` |
| 24 | 美股 10-Q 取数命令 | **生产者命令，移出** |
| 25 | 同一指标两个数先判口径 | 留 SKILL.md；`data-bundle.md` §9 |
| 26 | 毛利率→净利率比率桥 | 留 SKILL.md；本单利润表各行 |
| 27 | A 股 Q3 无分部表 | 留 SKILL.md；本单"非标量" |
| 28 | 投关记录标题双形态 | **生产者事项，移出** |
| 29 | 结构化源数值是字符串 | `data-bundle.md` §9 |
| 30 | 报数与任务书纪律 | 留 SKILL.md |
