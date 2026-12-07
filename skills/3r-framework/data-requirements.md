# 3r-framework 数据需求单

> 本 skill **只声明要什么**，不关心数据从哪来。谁准备、怎么准备、格式与校验见 `../invest-shared/data-bundle.md`。
> 开工前必跑：`python3 scripts/validate_market.py <bundle.json>`（按 `meta.market` 自动路由到 `markets/cn/requirements.md` / `markets/hk/requirements.md` / `markets/us/requirements.md` 并调用 `../invest-shared/scripts/validate_bundle.py`，exit 0 才动手），再用 `scripts/` 下固化计算器直接吃 `bundle.json`（§五），不让模型手抄数字。
> 三市场独立需求单（唯一分市场校验真源）：`markets/cn/requirements.md`（A 股）｜`markets/hk/requirements.md`（港股）｜`markets/us/requirements.md`（美股）；三市场口径配置表：`scripts/market_specs.py`。
> 字段名全部是 `../invest-shared/standard-fields.json` 的标准名；"优先级链"只用来源层级表达：**L1 财报原文 > L2 结构化转载层 > L3 第三方**。财报科目永远不接受 L3。
> 行情与估值序列走数据包的 `market_series` 段（日期键 + 同等 `source` 规则）：`close` 与 `pe_ttm` 两条，供 `pe_percentile.py` / `market_position.py` / `buyback_percentile.py` / `gold_content.py` / `annual_cf_extract.py` 与 `templates/charts/build_pe_series.py` 消费。

```json
{
  "required": [
    {"field": "operating_revenue", "min_periods": 10},
    {"field": "total_revenue", "min_periods": 10, "markets": ["cn"]},
    {"field": "parent_net_profit", "min_periods": 10},
    {"field": "deduct_profit", "min_periods": 10, "markets": ["cn"]},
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
    {"field": "close", "min_periods": 1, "need_yoy_base": false}
  ],
  "optional": [
    "investing_cash_flow", "net_profit", "minority_interest_income", "gross_profit", "operating_cost",
    "sell_expense", "admin_expense", "rd_expense", "depreciation_amortization", "basic_eps", "diluted_eps",
    "total_liabilities", "minority_interest_equity", "current_assets", "current_liabilities",
    "short_term_debt", "long_term_debt", "bond_payable", "non_current_liabilities_due_1y",
    "fixed_assets", "construction_in_progress", "intangible_assets", "goodwill", "long_term_investment",
    "inventory", "accounts_receivable", "contract_liab", "deferred_revenue", "accounts_payable",
    "other_current_assets", "share_capital", "capital_reserve", "retained_earnings", "taxes_paid", "interest_paid",
    "market_cap", "circ_market_cap", "circ_shares", "dividend_per_share"
  ],
  "market_series": [
    {"metric": "close", "min_points": 60, "freq": ["daily", "weekly", "monthly"]},
    {"metric": "pe_ttm", "min_points": 60, "freq": ["daily", "weekly", "monthly"]}
  ]
}
```

`min_periods` 的来历：**10 期 = 十个年度读数**（SKILL.md 〇「判据输入 = 十年序列」、1.3「十年营收序列一致性」、2.6「10 年窗」、3.1–3.6 全部按十年均值 / 区间 / 趋势判），再加最新期（中报 / 季报累计 + 期末时点）供「趋势有没有断」与分诊用。期间键一律用**财年键**（契约 §3，C14）：年报读数落 `FY{YYYY}`（YYYY = **公司自己的财年标签**，苹果 FY2025 → `FY2025`），季度 / 半年落 `FY{YYYY}Q{n}` / `FY{YYYY}H{n}`，每期带 `period_end`；非 12 月财年公司必须在 `meta.fiscal_year_end` 声明财年结束日（美股必需）。时点项（资产负债表 / 行情）同样要十年期末数。累计口径的单季数由本 skill 倒算，生产者不要自己算好塞进来。FCF、净现比、ROE、ROC、份额、分位等**比率 / 计算字段不进标准表**，全部由 `scripts/` 自算。
`markets: ["cn"]` 的两项（`total_revenue` / `deduct_profit`）是 A 股专属科目：港美股不强制；A 股两者都给，`consistency.py` 的营收序列按「营业总收入优先、营业收入兜底」，`roiic.py` 分子按「扣非优先、归母兜底」。
`market_series` 两条：`close` 供年末 / 期初市值、市场位置与现价刷新（`gold_content.py --mv-base` 的终点市值、`annual_cf_extract.py` 股东总账）；`pe_ttm` 供 PE 分位（`pe_percentile.py`、`buyback_percentile.py` 的分位窗、`build_pe_series.py`）。日 / 周 / 月频率都收，业务侧一律按月取末点；**10 年窗至少要 60 个月度点**，不够的在 `issues` 点名 `pe_ttm`。

## 一、科目 → 期次 → 口径 → 优先级链 → 缺失行为

"期次"写作「FY 十年 + 最新期」= 十个年度读数 + `meta.data_through` 本期（及其同比基期）；"口径"指数据包里的 `cumulative` 约定与单位。"缺失行为"是业务 skill 拿到 `issues` 后怎么处置——校验器只管缺口有没有登记，处置规则在这里。

### 利润表（累计口径；FY = 全年，最新期 = 年初至今累计）

| 科目 | 用在哪（SKILL.md 条目） | 期次 / 口径 | 优先级链 | 缺失行为 |
|---|---|---|---|---|
| `operating_revenue`（A 股另给 `total_revenue`） | 1.3 十年营收序列一致性 / 3.4 盈利增长（`consistency.py`）；2.6 营收份额、capex/收入、FCF 率分母（`market_position.py` / `annual_series_extract.py`） | FY 十年 + 最新期 / 累计 | L2 序列 → 本期 L1 原文利润表；A 股 `total_revenue` 含财务子公司利息收入，只作 1.3 的 A 股口径序列，其余分母一律 `operating_revenue` | 本期缺 → **不进入成文**；历史缺 → 1.3 / 3.4 该档留空并标注，进「数据缺失说明」；全 0 表 = 字段没对上（坑点 14） |
| `parent_net_profit` | 净现比 / CapEx 占净利 / ROE / 留存 / 份额 / 记分卡分子（`gold_content.py` `shareholder_return.py` `roiic.py` `market_position.py`）；分红率分母；席勒基数 | FY 十年 + 最新期 / 累计 | 原文「归属于上市公司股东的净利润 / 本公司權益持有人應佔盈利」> L2；**判卷前必跑 `consistency.py --verify-dir` 逐年抽验**（第三方结构化层会单年污染，坑点 40） | 本期缺 → 不进入成文；任一年与原文不一致 → 该年按原文口径重算 1.3 / 3.4 / 分红率分母，并在缺口声明留痕 |
| `deduct_profit`（A 股） | 3.6 记分卡分子扣非优先（`roiic.py`）；DCF 正常化基数（坑点 20/25） | FY 十年 + 最新期 / 累计 | 原文非经常性损益表 > L2 | A 股缺 → 分子退回归母并标注；归母同比波动 >±30% 时 `roiic.py` 自动 ⏸️ 不定档，须 `--np-file` 传清噪序列 |
| `operating_profit` | G3 的 ROC 分子与 A 股 E₀ 自动序列（`g3_valuation.py`，十年窗 + 五年窗） | FY 十年 / 累计 | 原文利润表「营业利润 / 經營盈利」> L2；口径须剔投资收益 / 公允价值变动等非经营项，混入时用 `--e0-pre` 人工覆盖 | 缺 → G3 ROC 不可算，脚本退出；G3 只能给人工口径（`--e0-pre`），并标注「ROC 缺」 |
| 可选桥用：`gross_profit` `operating_cost` `sell_expense` `admin_expense` `rd_expense` `depreciation_amortization` `net_profit` `minority_interest_income` `basic_eps` | 2.3 傻瓜测试（销售费用率）、2.4 毛利率锚、2.7 独特性归因（毛利率对标杆 / 费用率趋势）、DCF 股东盈余（净利 + D&A）、People 3.5 旧口径交叉参考 | FY 十年 + 最新期 / 累计 | 原文 > L2；`rd_expense` 为可选：港股可取附注近似值（L1，`note` 标「約為」），A 股 2018 年后才单列该科目，故不设期次门槛 | 缺 → 对应判据改引原文或标「无法判断」，不编数 |

### 现金流量表（累计口径）

| 科目 | 用在哪 | 期次 / 口径 | 优先级链 | 缺失行为 |
|---|---|---|---|---|
| `operating_cash_flow` | 3.1 净现比、FCF、3.5 滚动基金、Step 3.5 五分账（`gold_content.py` `annual_cf_extract.py` `annual_series_extract.py`） | FY 十年 + 最新期 / 累计 | 原文现金流量表主表「经营活动产生的现金流量净額」> L2；港股主表未被提取时走五年财务概要 / MD&A（`references/hk-market-field-map.md` §7.3） | 本期缺 → 不进入成文；历史缺 → 3.1 / 3.5 该年留空并标注，**不许拿净利代替** |
| `capital_expenditure` | 3.2 CapEx/净利、FCF、capex/收入、FCF 率 | FY 十年 + 最新期 / 累计 | 原文「购建固定资产、无形资产和其他长期资产支付的现金」> L2；**港股须按年报 CFI「购置物业设备 + 购置无形资产」两行合计备包**（结构化层常只给前者，低约 22%，坑点 35 / 1031 腾讯案） | 缺 → `gold_content.py` 降级用投资净流出代理并标注「(代理)」，或 FCF 该年按 CFO 上限计并 WARN；A 股走 `annual_cf_extract.py` 回原文抽；**禁用 0**（会把「没找到」读成「本期没投」） |
| `dividends_paid`（+ `buyback_paid`） | 3.5 分配 = 现金股息 + 回购注销、五分账、留存 / 股东总账（`gold_content.py`）；People 第六维 #1/#2；分红率分母 | FY 十年 + 最新期 / 累计 | 原文筹资活动段「向本公司股东支付股息 / 回購股份」> L2；A 股这一行含偿付利息——生产者在 `note` 标明口径；港股纯股息 | 两项都缺 → 3.5 分配端不可算，提示按年报融资段原文补包；只有一项 → 另一项按 0 计并标注「未披露，按 0」；真零分红 / 零回购写 `0.0` |
| `financing_cash_flow` | 股东回报占比与摊薄史红旗（`shareholder_return.py`：融资净流入年份 = 再融资） | FY 十年 + 最新期 / 累计 | 原文 > L2 | 缺 → 第六维量化核查不出，改引原文「筹资活动」段并标注 |
| 可选：`investing_cash_flow` | CapEx 代理（`capital_expenditure` 缺时）、资本配置性格 | FY 十年 + 最新期 / 累计 | 原文 > L2 | 缺 → 无代理，FCF 该年留空 |

> **CapEx 口径**：FCF 与 CapEx/净利一律用 `capital_expenditure`（现金付款口径）；`capital_expenditure_accrual`（港股 MD&A「資本開支」投入/计提口径）**不进 3R 口径**，也不得用来补 `capital_expenditure` 的缺——3R 看十年年度序列，年报 CFI 两行合计即现金口径，不存在非要用季报计提数的场景。

### 资产负债表（时点口径：每个 FY 期末 + 最新期期末）

| 科目 | 用在哪 | 期次 / 口径 | 优先级链 | 缺失行为 |
|---|---|---|---|---|
| `parent_equity`（+ `total_equity`） | 3.3 ROE 双口径分母（归母口径，与 invest-shared 的 ROE 自算一致）；G3 全资本（A 股归母 + 带息债务 / 港股全权益 + 长期借款）；People 摊薄史 | FY 期末十年 + 最新期末 / 时点 | 原文「归属于母公司所有者权益 / 所有者权益合计」> L2 | 缺 → ROE 与 ROC 不可算；G3 的 `--equity-parent` 改由人工从年报核 |
| `total_assets` `total_liabilities`（+ 可选 `current_assets` `current_liabilities`） | 资产负债率趋势（3.3 杠杆虚增检查）、G3 净现金参数、3.6 IC 的 NWC | FY 期末十年 + 最新期末 / 时点 | 原文 > L2 | 缺 → 对应比率不报；**不许拿流动资产顶替总资产** |
| `cash_and_equivalents` | G3 `--cash-net` 的泛现金底稿、烟蒂门（市值 < 净现金）、闲钱处置 | FY 期末十年 + 最新期末 / 时点 | 原文资产负债表「货币资金」行 > L2（结构化源的现金及等价物口径常偏小） | 缺 → 净现金改人工从原文核；烟蒂门不判 |
| `interest_bearing_debt`（+ 可选 `short_term_debt` `long_term_debt`） | G3 全资本与净现金（泛现金 − 有息负债 − max(0, 流动负债 − 短期借款)，坑点 34）；回购与还债 | FY 期末十年 + 最新期末 / 时点 | 原文附注「有息负债 / 短期借款 / 长期借款」> L2；港股 G3 优先 `long_term_debt`，缺则 `interest_bearing_debt` 兜底 | 缺 → G3 全资本不可算（脚本退出）；净现金改人工核 |
| 可选：`fixed_assets` `construction_in_progress` `intangible_assets` | 3.6 记分卡的 IC（缺科目按 0 计并标注；投资性房地产无标准字段恒为缺项） | FY 期末十年 + 最新期末 / 时点 | 原文 > L2 | 缺 → IC 偏低、报表里列出缺项；不编数 |
| 可选：`goodwill` `minority_interest_equity` `share_capital` `capital_reserve` `retained_earnings` `long_term_investment` `inventory` `accounts_receivable` `contract_liab` `deferred_revenue` `other_current_assets` | G3 `--goodwill`、归属结构、People #8 发股史（`share_capital` / `capital_reserve` 序列跳变辅助定位增发 / 配股）、并购组合量级、2.4 伪提价六问（应收 / 合同负债） | FY 期末十年 + 最新期末 / 时点 | 原文 > L2 | 缺 → 对应判据引原文或标「无法判断」；无商誉写 `0.0` 不写 null |

### 行情、股本与市场序列（时点，`as_of` 当日；序列按日 / 周 / 月）

| 科目 | 用在哪 | 期次 / 口径 | 优先级链 | 缺失行为 |
|---|---|---|---|---|
| `total_shares` | 市值（股价 × 股本）、G3 每股、DCF `--shares`、PE 分位分母、股东总账两端股本 | 1 期 / 时点；unit `shares` / `shares_mn`；**回购注销公司逐报告期缩小，须给当期数**；十年序列用于期初市值（坑点 36） | 原文股本附注 / 股本变动表 > L2 > L3 | 缺 → 每股口径改用 `basic_eps` 倒推并注明；两者都缺 → 每股值与市值不算 |
| `close` | 现价、G3 隐含 g、DCF 3 年 IRR、烟蒂门市值 | 1 期 / 时点，键 = `data_through`，值 = `as_of` 日收盘 | L2（交易所 / 行情）> L3；**禁用记忆旧价** | `as_of` 不是最近交易日 → 先要求刷新 |
| `market_series.close` | 年末 / 期初市值（`gold_content.py --mv-base` 终点、`annual_cf_extract.py` 股东总账两端）、市场位置、波动观察 | 日 / 周 / 月线，日期 ≤ `as_of`，十年窗 | L2 > L3 | 序列缺失 / 点数不足 → `issues` 点名 `close`；市值端改传 `--mv-base` 并标 [推算] |
| `market_series.pe_ttm` | PE 十年分位（`pe_percentile.py`）、回购价位分位窗（`buyback_percentile.py`）、PE 图（`build_pe_series.py`） | 日 / 周 / 月线（业务侧按月取末点），≥60 点，日期 ≤ `as_of`；口径 = **该点**收盘 × **该点已披露最新报告期**期末已发行股本 ÷ **该点** TTM 归母（逐点，不是全序列一个 TTM）；`method` 必填、`meta.disclosures` 必须齐（契约 §4c） | L2 > L3；跨币种时按 `as_of` 当日汇率折算到报表币种，并在该 metric 的 `note` 写明汇率值与日期（契约 §4c）；不得只在行情侧同币种内相除 | 缺 → 分位不算；温度计一行写「分位缺」，回购分位记分卡不判卷 |
| 可选：`market_cap` `circ_market_cap` `circ_shares` `dividend_per_share` | 市值 sanity check（偏差 >20% 弃行情值，坑点 19）、当期 DPS 表述 | 1 期 / 时点 | L2 > L3 | 缺 → 不影响；**有也不用它算市值**（自建股价 × 股本） |

### `market_series.pe_ttm` 的取用纪律（C10 起）

1. **历史点不得沿用 as_of 时的 TTM**：每个日期用它自己时点**已披露**的最新报告期拼（`TTM(d) = 最近一个 FY + P 期累计 − P 上年同期累计`），`P` 由 `meta.disclosures` 判定。反面判例：腾讯包 250 个点全部沿用 2026Q3 的 TTM，2025-11 的点用了 2026 年才披露的利润 —— PE 历史分位整体失真。
2. **分位窗内的 null 点**：上年同期累计不可得时该点写 `null` 并在 `issues` 点名 `pe_ttm@<日期>`，**不许沿用别的期、也不许按 0**。`pe_percentile.py` 只统计非 null 点，输出 `有效点数 / 总点数`；报告引用分位时必须同时写这个比例，有效点占比过低（<80%）时该分位只作参考、不下结论。
3. **口径必须标**：`pe_ttm.method` = `contract` / `price_over_ttm_eps` / `adjusted`。非 `contract` 的包，报告里的 PE 必须写口径名，并与契约口径对照值并列（`pe_percentile.py` 输出行已带 `PE口径=<method>`）。三个数都自称 PE(TTM) 而不标口径 = 不可复核（苹果 D12 判例：38.65x / 39.11x / 39.32x）。
4. **复权口径**：本包 `market_series.close.adjust` 必须是 `none`（真实价）；要算收益率曲线另打一个 `qfq`/`hfq` 包，**别在同一序列上两头用**（除息日会让 PE 出现台阶）。

## 二、非标量随包材料（不进 `fields`，校验器不管；缺了按"缺失行为"处理）

> **路径一律外部传入**：材料放任意目录或挂载卷只改传参——数据包路径、年报 TXT 目录（`--dir` / `--verify-dir`）、快照库（`--db-root`）均无内置默认目录，脚本不写死任何本机位置。

| 材料 | 形态 / 用在哪 | 缺失行为 |
|---|---|---|
| **年报原文 TXT**（十个年报 + 最新季报 / 中报 / 业绩公告；带行号；港股繁体；A 股文件名 `<代码>_<简称>_<YYYY>_an.txt`，港股 `<代码>_<简称>_<YYYY>_an.txt` 按 `<根目录>/<代码>/` 分目录） | `consistency.py --verify-dir`（归母净利逐年抽验）、`annual_cf_extract.py --dir`（A 股 CapEx / 分红 / 股东总账）、`annual_series_extract.py --dir`（港股 CapEx 两行合计十年表）、`filings_grep.py` / `txt_table_windows.py`（词族检索、表格窗口）、Step 4 全部 L1 证据引用（文件名 + 行号） | 缺 → 依赖原文的判据全部「通过但有保留」或「无法判断」，报告开头写明；`consistency.py` 抽验跳过并提示 |
| **公告标题全表**（报告期内全部公告：`[{"time": "YYYY-MM-DD HH:MM:SS", "title": "..."}]`，含繁体） | `triage.py --events-file`（快照归档后的事件分类：财报 / 回购 / 资本运作 / 人事 / 监管）；People #8 发股史（「定增\|配售\|增发」）、#9 高管增减持定位；Step 2 闸门的事件增量 | 缺 → 分诊只判期次不扫事件（`errors` 提示）；People #8/#9 改引年报附注并标注 |
| **回购流水**（`[{"date", "amount", "price"}]`，金额为 `meta.currency` 基本单位） | `buyback_percentile.py --buyback-file`：金额加权平均 PE 分位（<30% ✅ / 30–70% ⚠️ / >70% ❌） | 缺 → 回购价位记分卡不判卷（不可判卷 ≠ 负面），People #2 改引年报「購回股份」节月度明细表 |
| **同行各自的数据包**（同口径十年序列） | `market_position.py --peers <a.json>,<b.json>`：鱼塘内利润 / 营收双份额、2.6 头号竞品 4 指标并排表 | 缺 → 2.6 不算份额，只做定性并标注；2.7 归因表缺不得下判语 |
| **L2 行业份额 / 总量数据**（`[{"indicator","year","value","source","scope"}]`） | `market_position.py --l2-file`：绝对份额参考（≥2 独立信源差 <20% 采信，单源只参考） | 缺 → 只给鱼塘内份额，措辞写「鱼塘内份额」不写「行业份额」（坑点 30） |
| **分子清噪序列**（`{年份: 亿}`：港股 Non-IFRS / 手工扣非） | `roiic.py --np-file`：分子噪声解锁（坑点 27）；`annual_cf_extract.py --np` | 缺 → 噪声未清时记分卡 ⏸️ 不定档 |
| **追溯重述登记**（随包材料 JSON：`"代码\|年份": 说明`） | `market_position.py --restated-file <json>`：单调性校验——Q4 营收 < 0 默认剔除，已证实为追溯重述的年报优先纳入并标注（坑点 29）；不传则用内置 `scripts/data/restated.json` 知识库 | 缺 → 口径断裂年份按冲突剔除，判卷窗止于重述前一年 |
| **管理层电话会 / 业绩会纪要**（最近 2–4 期） | Step 4：capex 多年指引、回报节奏表述、被问最多的质疑；3.5 / 悲观情景的投入量级与时间表 | 缺 → 不写悲观情景的投入假设（「没查纪要就写悲观情景＝漏了最大的一项假设」） |
| **竞争史 / 战史材料**（受攻史、出击史、双语信源） | 2.2 护城河双向战史、2.8 招投标四姿势、`references/competitive-history-research.md` | 缺 → 2.2 不判档，标「战史缺」 |
| **分部 / 区域收入、产销量、均价、客户与供应商集中度** | 第零部分分栏（变化 / 不变）、2.4 伪提价六问、2.6 鱼塘定义、2.7 独特性归因、同行分部对照（坑点 32） | 缺 → 分栏改按整体口径并标可信度降一档；不编数 |
| **上次 3R 快照与台账**（`snapshot_3r.json`、承诺 / 证伪条件） | `triage.py --db-root`：FAST / INCREMENT / REVERDICT / FULL 分诊；People 兑现率核销（本机 track 台账见 `references/local-orchestration.md`） | 缺 → 走 FULL；核销段写「无历史台账」 |
| **汇率**（HKD→CNY 当日央行中间价；美元锚） | `g3_valuation.py --fx-to-cny`、DCF 市值折算；**禁沿用历史报表折算因子或美元锚反算值** | 缺 → 港股 G3 不出每股港元值（exit 2） |
| **G3 人工口径参数的原文出处**（归母权益 / 商誉 / 净现金 / 上市投资公允 / 非上市投资账面 / 实际税率） | `g3_valuation.py` 的 `--equity-parent` 等六个必传参数（年报「投资组合」段等，脚本不猜） | 缺 → G3 不出数（exit 2 + 缺参数清单与年报出处提示） |
| **美股 10-K companyfacts 原始 JSON**（备包前的离线兜底） | `roiic.py --xbrl-file`：10-K instant / duration 科目自算 IC（拆股按 filed 日逐条修正，坑点 23） | 缺 → 美股 3.6 不算；记分卡手动判形态并标注 |

## 三、缺失处置总则（拿到 `issues` 之后）

1. **本期核心字段缺 → 不进入成文**，先回源补数。核心 = `operating_revenue` `parent_net_profit` `operating_cash_flow` `capital_expenditure` `parent_equity` `total_assets` `cash_and_equivalents` 的 `data_through` 值。
2. **历史期缺 → 对应判据标「无法判断」并写明缺哪一项**，不进正文结论，进「数据缺失说明」；能从原文自算的先补（`annual_cf_extract.py` / `annual_series_extract.py`），禁止用「无法判断」代替可完成的计算。
3. **`null` 永远不当 0 用**；`0.0` 只用于已核实为 0（无商誉、零回购、零分红）。表格里每个 0 都要能说出恒等式来源。
4. **全 0 表 = 字段没对上**（坑点 14）：`consistency.py` 会 WARN；此时停下列出 `issues`，向备包方回补，不拿 0 序列往下判。
5. **两期同口径才算错**：同一指标出现两个数先判口径（营业总收入 vs 营业收入、货币资金 vs 现金等价物、毛 capex vs 净 capex、GAAP vs 经调整），不同口径两处都写标签。
6. **降级源 ≠ 降级标准**：换备用来源后核验标准不得放松。

## 四、生产者侧备包知识（原 Step 3 / execution-notes / 市场字段笔记的取数知识去向；业务侧读包时按此核对）

**通用**
1. **年报读数用 `FY{YYYY}` 键**（YYYY = 公司自己的财年标签；非自然年财年公司按标签落键，如苹果 FY2025 → `FY2025`），最新期用 `FY2026H1` / `FY2026Q3` 一类累计键，每期带 `period_end`，时点项用期末键；每条值带 `source`。旧键 `2026Q3` 校验器仍接受，但新包一律写财年键（`../invest-shared/scripts/migrate_keys.py` 可迁）。
2. **同一公司多期必须同一口径、同一币种**（`data-bundle.md` §2 全包一个币种）；换港股公司零改码的年报抽取脚本已内置 IFRS 措辞变体，但首跑必须逐年目检：老年报会把年份数字误当 OCF、亏损年负数括号被剥成正数——数字不合理先修匹配模式再采信。
3. **第三方结构化层的单年归母净利会错**（坑点 40）：入包前逐年与年报原文「归属于上市公司股东的净利润」对一遍（容差 0.5%）。
4. **A 股结构化层常无 CapEx / 分红字段**（坑点 35）：`capital_expenditure` / `dividends_paid` 回年报现金流量表原文取（`annual_cf_extract.py` 可抽）；`dividends_paid` 在 A 股含偿付利息，`note` 写明。
5. **拆股股本按 filed 日期逐条修正**（坑点 23）：拆股日前 filed 的申报是拆股前老股数、之后已重述为拆后；`total_shares` 十年序列每财年取 filed 最新的值，拆股日前 × 系数。
6. **市值两端各用当时股本**（坑点 36）：有增发 / 配股 / 回购注销史的公司，`total_shares` 必须逐期给，不从最新值外推。
7. **比率自算**：净现比、CapEx/净利、ROE、ROC、份额、分位全部用原币数自己除，**不要把二手已算好的比率塞进包**。

**港股**
8. **币种**：结构化源的港股序列可能是港元折算口径且折算汇率跨年不统一（坑点 41）——先拿一个重叠年份对年报核一次，对不上就全部改用年报本位币（腾讯 = RMB）重算入包；报表本位币与行情币种不同时，现价 `close` 仍是行情币种，G3 用 `--fx-to-cny` 折算。
9. **CapEx 两行合计**：年报 CFI「購買物業、設備及器材」+「購買無形資產」两行合计才是 `capital_expenditure`（结构化层常只给前者，低约 22%）。
10. **股本**：结构化源 balance 段常无股本科目——回年报 / 中报「已發行股份總數為」附注取精确数，标基准日。
11. **分红 / 回购**：当年实付股息在次年「股息」节「派付的股息总额」；回购在「购置、出售或赎回上市证券」节月度明细表；业绩会口头新计划不进报表，作台账核销项。
12. **年报 TXT 表格缺失**：现金流量表主表 / 五年概要在部分转档中只有目录行——降级链：五年财务概要页 → MD&A 叙述段 → 结构化序列交叉核对，每级标注来源。

**美股 / 日股 / 其他**
13. **美股深历史**走 SEC XBRL companyfacts（只取 10-K、duration 350–380 天 = 年报口径；同年多份申报取 filed 最新）；分部数据不在其中，走 10-K 原文 "Products and Services Performance" 节；字段细节与检索词族见 `references/us-market-field-map.md`。
14. **日股 / 未覆盖市场**：结构化源会把日本 ticker 解析成美国 ADR（USD 折算、季频、仅约 7 年）→ 走官方决算短信 PDF + Historical Data XLS 由备包方按契约装包，配方与提取坑见 `references/japan-market-data.md`。
15. **A 股十年 K 线深历史截断**（坑位 #7）：按 12 月单月分段取年末收盘后拼成 `market_series.close`，不要用年线代替。

## 五、计算器 ↔ 字段（`scripts/` 吃什么；路径相对本 skill 目录）

| 脚本 | 输入字段（标准名）/ 材料 | 口径 |
|---|---|---|
| `consistency.py <bundle>` | `total_revenue` > `operating_revenue`；`parent_net_profit`（FY）；`--verify-dir` 年报 TXT | 营收 / 归母年表、YoY、下滑年份、首末 CAGR；原文抽验容差 0.5% |
| `gold_content.py <bundle>` | `parent_net_profit` `operating_cash_flow` `capital_expenditure`（缺则 `investing_cash_flow` 代理）`parent_equity` > `total_equity` `dividends_paid` `buyback_paid`；`total_shares`（不传 `--shares` 时）；`market_series.close`（年末市值）/ `close`（现价兜底） | 3.1 净现比、3.2 CapEx/净利、3.3 ROE 双口径（归母分母）、3.4 CAGR、3.5 FCF 滚动基金 + 股东总账；`--shares` 单位 = 股、`--mv-base` = 年:亿（坑点 15） |
| `shareholder_return.py <bundle>` | `financing_cash_flow` `parent_net_profit`（FY） | 融资净流出 ≈ 分红 + 回购（含还债 / 利息，报告标注）、摊薄史红旗 |
| `roiic.py <bundle>` | `deduct_profit` > `parent_net_profit`；`current_assets` − `current_liabilities` + `fixed_assets` + `construction_in_progress` + `intangible_assets`（FY 期末）；`--mkt1` 传 3.5 留存$1；`--np-file` 清噪；`--xbrl-file` 美股兜底 | 3.6 记分卡 v2（形态分类 + 双口径判档 + 隐含存量 ROIC） |
| `market_position.py <bundle> --peers …` | 自家 + 同行各包：`total_revenue` > `operating_revenue`、`parent_net_profit`（FY + Q3）；`--l2-file`；`--restated-file`（缺省 `data/restated.json`） | 2.6 双份额序列、前后半趋势、Q4 单调性校验 |
| `annual_cf_extract.py <bundle> --dir …` | 年报 TXT（A 股）；`parent_net_profit`（FY）；`market_series.close`（年末价）；`--shares` / `--shares-start` | CapEx / 分红 / FCF / 留存年表 + 股东总账 MOIC |
| `annual_series_extract.py <code> --dir …` | 年报 TXT（港股繁体） | CapEx 两行合计 / capex 收入比 / FCF 率 / 净现比十年表 |
| `g3_valuation.py --bundle …` | `operating_profit`（EBIT）；`parent_equity` / `total_equity` + `interest_bearing_debt` / `long_term_debt`（FY，ROC）；`close`（现价）；`total_shares`（亿股）；六个必传人工参数 + `--e0-pre` / `--fx-to-cny`（港股） | G3 三分式 V = MAX(AV, EPV) + NFA + GV，敏感性矩阵，市场隐含 g |
| `dcf_scenario.py <基数> --bundle …` | `total_shares`（亿股）、`close`（现价）自动补齐 | DCF 三情景 / 买入区间 / G3 裁决 / 3 年 IRR 与卖点 |
| `implied_growth_revalue.py` | 全人工参数 | 反向隐含增长阶梯 |
| `pe_percentile.py <bundle> [--metric pe_ttm]` | `market_series.pe_ttm`（按月取末点） | 当前值分位、中位数、10/90 分位；null 点不参与（打印有效/总点数）；`method ≠ contract` 时标 `PE口径=` 并并列契约口径对照值 |
| `buyback_percentile.py <bundle> --buyback-file …` | `market_series.pe_ttm` + 回购流水 JSON | 金额加权平均 PE 分位与三档判定 |
| `triage.py <bundle> --db-root … --events-file …` | `meta.data_through` + 公告全表 + 快照库 | FAST / INCREMENT / REVERDICT / FULL |
| `templates/charts/build_pe_series.py <bundle>` | `market_series.pe_ttm` | PE 图规格（`--merge` 写进 charts.json）；可选离线出图，依赖 numpy |

## 六、坑点 → 本单去向（验收：取数知识零遗漏）

SKILL.md §五 / `references/pitfalls-full.md` 坑点编号不变；下表说清每条取数知识现在住在哪。

| 坑点 | 性质 | 去向 |
|---|---|---|
| 11 | 判卷纪律 | 留 `references/pitfalls-full.md` |
| 11b | 结构化源分部绝对值偏差 ~10% | 分部数据不进包（本单 §二「分部 / 区域收入」）：趋势序列一律用历季官方业绩公告；`standard-fields.json` 无分部字段 |
| 11c | 分部双口径纪律 | 留 pitfalls-full（分析规则） |
| 12 | 台账归 vault、锚点归 skill | `references/local-orchestration.md` §一 / §四；本单 §二「上次 3R 快照与台账」 |
| 13 | 烟蒂路径 People 不可省 | 留 |
| 14 | 全 0 表 = 字段没对上 | 本单 §三 第 4 条（`issues` + `consistency.py` WARN）；数据包 `null ≠ 0` 语义由 `validate_bundle.py` 守 |
| 15 | 单位即口径 | 留 + 本单 §五：`--shares` 传股（`gold_content.py` / `annual_cf_extract.py`）、亿股（`g3_valuation.py` / `dcf_scenario.py`，缺省自动取包）；包内 `shares` / `shares_mn` 由 `bundle_io` 自动换算 |
| 16 | 判卷太薄被打回 | 留 |
| 17 | 分析粒度跟随用途 | 留 |
| 18 | wiki.py 归档命令别拿 /dev/null 探路 | `references/local-orchestration.md` §四 |
| 19 | market_cap 数值可信标签不可信 | 本单 §一 可选行：市值自建「股价 × 股本」，`market_cap` 仅 sanity check |
| 20 | 一次性减值年份的 DCF 基数 | 留（方法论） |
| 21 | 零审批纪律 | `references/local-orchestration.md` §二（平台分叉） |
| 22 | 存量旧档指纹法验真 | 本单 §四 第 3 条（年报 TXT 验真属备包）；原文 TXT 是随包材料 |
| 23 | 拆股股本按 filed 逐条修正 | 本单 §四 第 5 条（`total_shares` 序列备包） |
| 24 | 外部估值模型持有期口径 | 留（方法论；`dcf_scenario.py` 折现因子 (1+r)^t 写死） |
| 25 | DCF 正常化基数双口径并报 | 留 |
| 26 | 留存$1 对分配口径敏感 | 留 + 本单 §五 `shareholder_return.py` 口径（融资净流出含利息） |
| 27 | ROIIC 分子噪声是常态 | 留 + 本单 `deduct_profit` 行、§二「分子清噪序列」（`--np-file`） |
| 28 | 2.6 份额三铁律 | 留 + 本单 §二「同行各自的数据包」「L2 行业份额数据」 |
| 29 | 份额单调性校验 | 留（`market_position.py` 内置）+ 本单 §二「追溯重述登记」 |
| 30 | 未上市对手盲区 | 留 |
| 31 | providers 包遮蔽坑 | **纯管线坑，随数据管线移出业务 skill**：脚本已不再调任何取数命令，无此坑 |
| 32 | 同行对照拆分部口径 | 留 |
| 33 | 战史信源双语检索 | 留 |
| 34 | 净现金 ≠ 泛现金 − 有息负债 | 留 + 本单 §一 资产负债表行（`cash_and_equivalents` / `interest_bearing_debt` / `current_liabilities` / `short_term_debt` 是 `--cash-net` 的底稿） |
| 35 | A 股结构化层无 CapEx / 分红 | 本单 `capital_expenditure` / `dividends_paid` 行 + §四 第 4 条；`annual_cf_extract.py` 为 L1 兜底 |
| 36 | 市值两端口径 | 本单 `total_shares` 行 + §四 第 6 条；`annual_cf_extract.py --shares-start` |
| 37 | 引号只包逐字原文 | 留（收尾闸门脚本属作者本机工具，本仓库不含） |
| 38 | 结构化源缺表静默通过 | 本单 §三：字段缺失必须登记 `issues`（`validate_bundle.py` 抓静默留空）；业务侧看 `[gap]` 行 |
| 39 | 年报分红抽取格式坑 | 留（`annual_cf_extract.py` 已内置：去空白匹配 + ≥1000 万下限） |
| 40 | 第三方结构化层单年归母净利会错 | 本单 `parent_net_profit` 行：`consistency.py --verify-dir` 原文抽验 |
| 41 | 港股 HKD 绝对值折算口径混杂 | 本单 §四 第 8 条（全包一个币种，用年报本位币）；G3 港股铁律（`--e0-pre` / `--fx-to-cny`） |
| Step 1 | 代码识别 | 数据包 `meta.code` 规范形（`sh600519` / `hk00700` / `usAAPL`）；`snapshot_3r.py` 内置同一套归一化 |
| Step 2 | 查库闸门（track 台账 / 旧产出） | `references/local-orchestration.md` §一；本单 §二「上次 3R 快照与台账」 |
| Step 2.5 | triage 命令 / 代码归一化 / 快照库位置 | SKILL.md Step 2.5（`scripts/triage.py <bundle>`）；本机部分见 `references/local-orchestration.md` §一 |
| Step 3 | 十年序列取数命令清单 | 本单 §五（读包计算器）+ §四（备包知识） |
| Step 3 日股 | `financials` 把日本 ticker 解析成 ADR | 本单 §四 第 14 条 |
| Step 3 PE/PB 分位 | 估值分位脚本路径 | 本单 §五 `pe_percentile.py --metric pe_ttm`（`market_series`） |
| Step 4 zg | 本地语料索引工具 | 本单 §二「年报原文 TXT」+ `scripts/filings_grep.py`；本机索引工具见 `references/local-orchestration.md` §二 |
| execution-notes §一/§二 | 计算器边界 / 跨市场字段适配 | 本单 §一（优先级链）+ §五（计算器 ↔ 字段） |
| execution-notes §三 | 美股固化脚本（companyfacts 年表 / 10-K 下载 / 存档指纹） | 生产者侧：`references/us-market-field-map.md` 留作备包知识；本单 §四 第 13 条 |
| execution-notes §七 | wiki.py 归档防坑 | `references/local-orchestration.md` §四 |
| hk-market-field-map §七 | 港股年报获取全路径 + 币种口径 | 本单 §四 第 8–12 条 |
| us-market-field-map §八 | 反哺状态（美股脚本清单） | 生产者侧，留在原文件作备包知识 |
| §四 输出格式 | HTML 渲染 / EO 预览 / 发布命名 / legacy 渲染器 | `references/local-orchestration.md` §三 |
| §六 产出归档 | vault 双写 / 实体页 / track 入账 / 审核脚本 | `references/local-orchestration.md` §四 |
| 页脚 | 平台适配（Hermes / WorkBuddy / `$INVEST_TMP`） | `references/local-orchestration.md` §五 |

## 七、跨 skill 复用（先预检，2026-12-04 加）

本 skill 的核心判据要 10 期以上年度序列 + 回购/分红/有息负债/估值序列，与 `earnings-teardown`、`risk-scan` 的需求单**不互为子集**。直接拿别的 skill 备的包来跑，会在统一入口预检处被拦：

- **统一预检 + 核心计算器入口**：`python3 scripts/run_3r_check.py <bundle.json>`（默认先跑 `scripts/validate_market.py` 分市场预检，不合规则打印缺字段清单与 `requirements_diff.py` 排查命令后 `exit 2`；通过后按序执行 `consistency.py`、`gold_content.py`、`shareholder_return.py`、`roiic.py`、`pe_percentile.py`）。只做预检用 `--check-only`；确需带缺口降级继续跑时显式加 `--skip-validate`。
- **差集怎么算**：`python3 ../invest-shared/scripts/requirements_diff.py <bundle.json> --src <生产者需求单> --dst markets/<cn|hk|us>/requirements.md`（加 `--strict` 在存在 blocking 缺口时 `exit 1`）。
- **实测差集（CN 示例包）**：
  - `earnings-teardown/examples/sample-bundle.json`（按 `earnings-teardown/markets/cn/requirements.md` 备包）→ 过 `3r-framework/markets/cn/requirements.md`：**缺 8 项（全部 blocking）**——其中 4 项拆解单根本未要求（`deduct_profit`、`dividends_paid`、`buyback_paid`、`interest_bearing_debt`，均 `0/10`），4 项期数不足（`parent_equity`、`total_equity`、`total_assets`、`cash_and_equivalents`，均 `4/10`）。
  - `3r-framework/examples/sample-bundle.json`（按 `3r-framework/markets/cn/requirements.md` 备包）→ 过 `risk-scan/data-requirements.md`：**缺 19 项（全部 blocking）**——均为 3R 单未要求的费用明细与往来科目（`operating_cost`、`sell_expense`、`admin_expense`、`finance_expense`、`rd_expense`、`tax_surcharge`、`interest_expense`、`total_profit`、`income_tax`、`net_profit`、`minority_interest_income`、`cash_from_sales`、`accounts_receivable`、`contract_assets`、`prepayment`、`inventory`、`contract_liab/deferred_revenue`、`accounts_payable`、`other_receivables`）。
  - `3r-framework/examples/sample-bundle.json` → 过 `earnings-teardown/markets/cn/requirements.md`：**缺 21 项（其中 blocking 3 项：`operating_cost` 0/12、`parent_net_profit` 12/20、`operating_cash_flow` 12/20**；其余 18 项为 degraded/optional 科目或期数不足）。
- **结论**：一份包跨 skill 复用前，先用 `requirements_diff.py` 算差集补齐，或通过 `run_3r_check.py --skip-validate` 显式走降级路径；不要把拆解包或排雷包直接当 3R 包。
