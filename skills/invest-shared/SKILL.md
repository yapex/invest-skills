---
name: invest-shared
version: 1.2.0
description: >
  投资业务 skill（财报拆解 / 排雷 / 3R / G3）的基础共享层：标准字段字典、数据包契约与校验器、
  判断准则、估值口径。业务 skill 只声明需要哪些标准字段，不关心数据从哪来；
  任何第三方只要能按契约准备好数据包，就能跑业务 skill。纯 Python 标准库，零第三方依赖。
author: YaPEX % AI
license: MIT
metadata:
  hermes:
    tags: [投资, 共通层, 字段字典, 数据包, 校验器]
---

# invest-shared：投资分析基础层

> **路径约定**：本文件中的路径一律相对本 skill 目录（`scripts/…`、`standard-fields.json`）。业务 skill 以 `../invest-shared/…` 引用本 skill，默认安装在同一个 `skills` 目录下；若异地部署，可用环境变量 `INVEST_SHARED_HOME` 指向本目录（或 `scripts/` 目录）。

> 三层依赖单向：**shared**（字段字典 / 数据包格式 / 校验器）← **业务 skill**（怎么分析）← **生产者**（把数据变成数据包，本机专属、不随 skill 分发）。
> shared 和业务 skill 里**不许出现**任何数据源、取数命令、外部字段名、本机绝对路径、内部工具名。

## 一、这里有什么

| 文件 | 作用 | 谁用 |
|---|---|---|
| `standard-fields.json` | **标准字段字典，唯一一份**。82 个可从财报/行情取到的原始科目：标准名、中文名、所属表、允许来源层级、常见外部别名 | 生产者按它映射；`validate_bundle.py` 按它校验 |
| `data-bundle.md` | **数据包契约**（人读）：结构、单位、期间、来源层级、`0.0` vs `null`、`issues` 纪律；可选顶层段 `market_series`（日 / 周 / 月行情与估值序列，日期键 + 同等 `source` 规则） | 生产者写包前必读 |
| `cloud-manifest.txt` | **最小可移植子集清单**（历史沿用名）：逐文件点名，确保三大业务 skill 在无本机编排的隔离目录跑通 `validate_market.py` 与 `lint_report.py` | 独立分发 / 隔离测试 |
| `scripts/shared_locator.py` | 跨 skill 基础层定位（`INVEST_SHARED_HOME` 优先，缺省回退同级 `../invest-shared/scripts`）与独立别名加载 | 所有业务 skill 脚本 |
| `scripts/validate_bundle.py` | 校验一个数据包：结构 / 字段名 / 口径（累计、单位）/ 来源层级 / 需求单覆盖 / 缺失是否登记 `issues`；`market_series` 的结构、日期键（合法且不晚于 `as_of`）、`freq`、`source`、需求单最小点数 | 业务 skill 开工前跑一次 |
| `scripts/bundle_io.py` | 读写、合并数据包（只填 `null` 不覆盖有值）、取按期间排序的 `series` / 按日期排序并换算单位的 `market_series` 序列 | 业务 skill 的脚本 import 它 |
| `scripts/market_base.py` | 三市场（A 股 / 港股 / 美股）公共辅助与 `validate_market.py` 统一路由引擎 | 各业务 skill 的 `market_specs.py` / `validate_market.py` |
| `scripts/report_lint.py` | 报告 lint CLI 驱动与通用 Markdown 解析工具 | 各业务 skill 的 `lint_report.py` / `report_assertions.py` |
| `scripts/path_checker.py` | 文档相对路径指针巡检共享引擎 | 各业务 skill 的 `check_paths.py` |
| `scripts/requirements_diff.py` | 跨 skill / 跨市场需求单差集核查（如拆解包过 3R / 排雷需求单的缺口定位） | 业务 skill 预检 / 排查 |
| `analysis-principles/` | 判断准则（来源等级 L1/L2/L3 的权威定义在这里） | 所有业务 skill |
| `attribution-protocol.md`、`acceptance.md`、`zg-evidence.md` | 归因核验协议、派单与 L1 溯源验收规范、原文证据检索契约（随 `cloud-manifest.txt` 一并交付） | 所有业务 skill |
| `valuation-params.md` | 估值口径（净现金、买卖区间参数） | 3R / G3 |
| `examples/` | 回归样本与词表目录（含 `triage_samples-tencent-q3.md`、`triage_lexicon-tencent.txt`） | 回归自检 / 测试 |
| `paths.py`、`platform.toml`、`platform-adapters.md`、`gate-and-context.md`、`archiving.md`、`charting.md`、`invest-agent-rules.md`、`triage-*.md`、`textnorm.py`、`scripts/triage_check.py`、`scripts/record_audit_metrics.py`、`scripts/check_sources.py`、`scripts/migrate_keys.py`、`scripts/check_env.py` | **本机工作流适配与开发工具**（临时目录、平台、归档、配图、L1 溯源审计、环境检查；**不在** `cloud-manifest.txt` 中，第三方可忽略） | 本机的业务 skill / 仓库维护 |

## 二、怎么用（一次跑通的最短路径）

1. 业务 skill 的 `data-requirements.md` 里有一段 ```json 需求单：要哪些标准字段、最少几期、要不要同比基期；需要行情序列的（排雷波动率、3R 估值分位）另声明 `market_series`：`metric` / `min_points` / 允许的 `freq`。
2. 生产者按 `data-bundle.md` 准备 `bundle.json`，字段名**只用** `standard-fields.json` 里的标准名；取不到的写 `null` 并登记到 `issues`。环境内若已安装遵循本契约的数据生产者 skill，缺包时由其按 `data-bundle.md` §0 自动构建（优先超集包），已有包按 `data-bundle.md` §0 两步快检复用；无生产者时（第三方独立使用）由调用方自备数据包。
3. 业务 skill 开工前：`python3 scripts/validate_bundle.py bundle.json --requirements ../earnings-teardown/data-requirements.md`（路径相对本 skill 目录）。exit 0 才动手；exit 1 的每一条都是"缺什么 / 哪里口径不对"。
4. 业务 skill 的脚本用 `bundle_io.series(bundle, "total_revenue")` 取报告期序列、`bundle_io.market_series(bundle, "close")` 取日期序列，不要自己解析 JSON。

## 三、标准字段字典的规则

- **只收原始科目**：资产负债表（38）/ 利润表（29）/ 现金流量表（9）/ 行情与股本（6），合计 82。比率、增长率、净债务、EBITDA、PE/PB 一律**不进表**——由业务 skill 自算，表里出现比率就没人说得清"这个比率是谁算的"。
- **`market_series` 是可选顶层段**（与 `fields` 同级，JSON）：每个 metric 一条 `{unit, freq, source, values}`，`values` 以 `YYYY-MM-DD` 为键（不晚于 `meta.as_of`）、值为数字或 `null`；`freq` ∈ `daily` / `weekly` / `monthly`；`source` 规则与 `fields` 相同（L1 要 `file` + `line`，L2 / L3 要 `provider`）。日 / 周线收盘、PE 等序列走这里，不塞进以报告期为键的 `fields`。
- **必填性不在表里**：表只说"有哪些科目、长什么样"；"某业务必须要哪些"由各业务 skill 的 `data-requirements.md` 声明。同一张表服务四个 skill。
- `statement` 决定口径：`income` / `cashflow` 是**累计口径**（Q3 报 = 前 9 个月合计；单季由业务 skill 倒算，生产者不要自己算好塞进来）；`balance` / `market` 是**时点口径**。
- `tiers` 是允许的来源层级：财报科目只认 L1（财报原文）/ L2（结构化转载层）；行情可到 L3。L3 **永远**不能作财报科目的来源。
- `aliases` 是给生产者 mapping 用的外部名（westock / 港股 / 美股叫法），**数据包里不许出现别名**——出现外部字段名就是没映射。
- 维护：加字段就往 JSON 里加一条（标准名 snake_case、`zh`、`statement`、`tiers`、`aliases`、必要时 `note`），跑一遍 `python3 -m unittest discover -s tests`。不再引用 acorn 的 `standard_fields.py`，这份是独立真相源。

## 四、边界

| 做 | 不做 |
|---|---|
| 定义字段、校验数据包、读写合并数据包 | 取数、调 API、调管线、知道 westock/akshare/vi 是什么 |
| 纯标准库 Python（3.10+） | 任何第三方包、任何 pip/uv 依赖 |
| 判断准则、估值口径 | 任何公司的数据、任何本机路径 |

> **脚本运行环境硬约束**：所有脚本运行环境均为 **Python 3.10+**，业务脚本的依赖白名单 = 标准库 + 轻量白名单 5 库（`pandas` / `numpy` / `scipy` / `matplotlib` / `openpyxl`），**严禁 `pyyaml`（`import yaml`）与 Python 3.11+ 特性**（如 `tomllib`、`datetime.UTC`、`StrEnum`）；`invest-shared` 本身仅用纯 Python 3.10 标准库。数据交换统一使用 JSON（数据包、`market_series`、需求单、随包结构化材料），不用 YAML / CSV。

## 五、来源对照（acorn `standard_fields.py` 131 字段 → 本表）

起点抄自 acorn 仓库的 `vi_fields_extension/standard_fields.py`（2026-12-01 快照），此后**自维护**。
131 = 63 同名保留 + 18 并入他项 + 50 丢弃；另新增 6 个拆解必需而 acorn 没有的科目（排雷迁入时再补 5 个资产负债表科目，见文末）。逐条去向：

<!-- mapping-table -->
来源 131 → 保留/合并 81，丢弃 50，新增 11（拆解 6 + 排雷 5）；标准表 82 个字段 {'income': 29, 'balance': 38, 'cashflow': 9, 'market': 6}
新增: ['non_operating_expense', 'parent_equity', 'minority_interest_equity', 'cash_from_sales', 'dividends_paid', 'buyback_paid', 'notes_receivable', 'notes_payable', 'other_current_assets', 'long_term_deferred_expenses', 'deferred_revenue']
| 来源字段（acorn） | 去向 |
|---|---|
| `accounts_payable` | 保留同名 |
| `accounts_payable_related_party` | 保留同名 |
| `accounts_receivable` | 保留同名 |
| `accounts_receivable_related_party` | 保留同名 |
| `adv_receipts` | 保留同名 |
| `asset_impairment_loss` | 保留同名 |
| `basic_eps` | 保留同名 |
| `bond_payable` | 保留同名 |
| `capital_expenditure` | 保留同名 |
| `cash_and_equivalents` | 保留同名 |
| `circ_market_cap` | 保留同名 |
| `circ_shares` | 保留同名 |
| `close` | 保留同名 |
| `construction_in_progress` | 保留同名 |
| `contract_assets` | 保留同名 |
| `contract_liab` | 保留同名 |
| `credit_impairment_loss` | 保留同名 |
| `current_assets` | 保留同名 |
| `current_liabilities` | 保留同名 |
| `deduct_profit` | 保留同名 |
| `depreciation_amortization` | 保留同名 |
| `diluted_eps` | 保留同名 |
| `fair_value_change` | 保留同名 |
| `financing_cash_flow` | 保留同名 |
| `fixed_assets` | 保留同名 |
| `goodwill` | 保留同名 |
| `goodwill_impairment` | 保留同名 |
| `gross_profit` | 保留同名 |
| `income_tax` | 保留同名 |
| `intangible_assets` | 保留同名 |
| `interest_bearing_debt` | 保留同名 |
| `interest_expense` | 保留同名 |
| `interest_income` | 保留同名 |
| `inventory` | 保留同名 |
| `investing_cash_flow` | 保留同名 |
| `investment_income` | 保留同名 |
| `long_term_debt` | 保留同名 |
| `long_term_investment` | 保留同名 |
| `market_cap` | 保留同名 |
| `net_profit` | 保留同名 |
| `non_current_assets` | 保留同名 |
| `non_current_liabilities` | 保留同名 |
| `non_current_liabilities_due_1y` | 保留同名 |
| `non_operating_income` | 保留同名 |
| `operating_cash_flow` | 保留同名 |
| `operating_cost` | 保留同名 |
| `operating_profit` | 保留同名 |
| `other_income` | 保留同名 |
| `other_receivables` | 保留同名 |
| `parent_net_profit` | 保留同名 |
| `prepayment` | 保留同名 |
| `rd_expense` | 保留同名 |
| `retained_earnings` | 保留同名 |
| `sell_expense` | 保留同名 |
| `share_capital` | 保留同名 |
| `short_term_debt` | 保留同名 |
| `tax_surcharge` | 保留同名 |
| `taxes_paid` | 保留同名 |
| `total_assets` | 保留同名 |
| `total_equity` | 保留同名 |
| `total_liabilities` | 保留同名 |
| `total_revenue` | 保留同名 |
| `total_shares` | 保留同名 |
| `main_business_income` | 并入 `operating_revenue` |
| `selling_distribution_expenses` | 并入 `sell_expense` |
| `administrative_expenses` | 并入 `admin_expense` |
| `finance_cost` | 并入 `finance_expense` |
| `profit_before_tax` | 并入 `total_profit` |
| `profit_after_tax` | 并入 `net_profit` |
| `minority_interest` | 并入 `minority_interest_income` |
| `shareholders_equity` | 并入 `total_equity` |
| `cash_end` | 并入 `cash_and_equivalents` |
| `investment_in_associates` | 并入 `long_term_investment` |
| `investment_in_joint_ventures` | 并入 `long_term_investment` |
| `short_term_borrowings` | 并入 `short_term_debt` |
| `share_premium` | 并入 `capital_reserve` |
| `capital_expenditure_intangible` | 并入 `capital_expenditure` |
| `interest_paid_operating` | 并入 `interest_paid` |
| `interest_paid_financing` | 并入 `interest_paid` |
| `hk_market_cap` | 并入 `market_cap` |
| `hk_dividend_per_share` | 并入 `dividend_per_share` |
| `roe` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `roa` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `gross_margin` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `net_profit_margin` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `current_ratio` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `quick_ratio` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `debt_ratio` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `asset_turnover` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `receivable_turnover` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `cash_ratio` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `ocf_to_debt` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `ebitda` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `currentdebt_to_debt` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `revenue_yoy` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `net_profit_yoy` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `roic` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `operating_profit_margin` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `net_debt` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `ebit` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `free_cash_flow_to_firm` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `free_cash_flow_to_equity` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `ocf_to_short_debt` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `debt_to_equity` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `long_term_debt_ratio` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `current_assets_ratio` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `selling_expense_ratio` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `admin_expense_ratio` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `finance_expense_ratio` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `total_assets_yoy` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `equity_yoy` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `operating_cash_flow_yoy` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `hk_total_revenue_growth_qoq` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `hk_net_profit_growth_qoq` | 丢弃：ratio/calculated：由业务 skill 自算 |
| `open` | 丢弃：trading：拆解只用收盘价 |
| `high` | 丢弃：trading：拆解只用收盘价 |
| `low` | 丢弃：trading：拆解只用收盘价 |
| `volume` | 丢弃：trading：拆解只用收盘价 |
| `fiscal_year` | 丢弃：meta：由数据包 meta 承载 |
| `report_date` | 丢弃：meta：由数据包 meta 承载 |
| `book_value_per_share` | 丢弃：派生：parent_equity / total_shares |
| `pe_ratio` | 丢弃：派生：market_cap / parent_net_profit |
| `pb_ratio` | 丢弃：派生：market_cap / parent_equity |
| `dividend_yield` | 丢弃：派生：dividend_per_share / close |
| `hk_dividend_yield_ttm` | 丢弃：派生：dividend_per_share / close |
| `hk_dividend_payout_ratio` | 丢弃：派生：股息 / 归母净利润 |
| `operating_cash_flow_per_share` | 丢弃：派生：OCF / 股数 |
| `cash_begin` | 丢弃：派生：上期 cash_end |
| `net_cash_change` | 丢弃：派生：三段净额之和 |
| `interest_received` | 丢弃：已收利息（投资活动现金流入），无消费者，按需再加 |
| `dividend_received` | 丢弃：已收股息（投资活动现金流入），无消费者，按需再加 |

拆解新增（无 acorn 来源）：`non_operating_expense`, `parent_equity`, `minority_interest_equity`, `cash_from_sales`, `dividends_paid`, `buyback_paid`
排雷新增（无 acorn 来源，资产负债表）：`notes_receivable`, `notes_payable`, `other_current_assets`, `long_term_deferred_expenses`, `deferred_revenue`
