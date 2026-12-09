# 3r-framework 数据需求单

> 本 skill **只声明要什么**。契约与校验流程见 `../invest-shared/data-bundle.md`；开工前必跑 `python3 scripts/validate_market.py <bundle.json>`（按 `meta.market` 自动路由至 `markets/cn/requirements.md` / `markets/hk/requirements.md` / `markets/us/requirements.md` 并调用 `../invest-shared/scripts/validate_bundle.py`，`exit 0` 才动手；分市场配置表见 `scripts/market_specs.py`）。字段名取自 `../invest-shared/standard-fields.json`；优先级：**L1 财报原文 > L2 结构化转载 > L3 第三方（财报科目禁 L3）**。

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
    {"field": "close", "min_periods": 1, "need_yoy_base": false},
    {"any_of": ["gross_profit", "operating_cost"], "min_periods": 10, "severity": "degraded"},
    {"field": "sell_expense", "min_periods": 10, "markets": ["cn", "hk"], "severity": "degraded"},
    {"field": "sga_expense", "min_periods": 10, "markets": ["us"], "severity": "degraded"},
    {"field": "accounts_receivable", "min_periods": 10, "severity": "degraded"},
    {"any_of": ["contract_liab", "adv_receipts", "deferred_revenue"], "min_periods": 10, "severity": "degraded"}
  ],
  "optional": [
    "investing_cash_flow", "net_profit", "minority_interest_income",
    "admin_expense", "rd_expense", "depreciation_amortization", "basic_eps", "diluted_eps",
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

- **期间与键**：`min_periods: 10` = 10 个年度 `FY{YYYY}`（取公司自有财年标签，非自然年须声明 `meta.fiscal_year_end`）+ 最新累计期 `FY{YYYY}Q{n}/H{n}` 及其同比基期；全用累计与期末时点口径，**比率不进包**由 `scripts/` 自算。A 股独有 `total_revenue`（仅作 1.3 营收序列优先口径）与 `deduct_profit`（3.6 分子优先口径）。`market_series`（`close`/`pe_ttm`）按月取末点，10 年窗至少 60 点（不足入 `issues`）。

---

## 一、科目口径、来源优先级与缺失行为

### 利润表与现金流（累计口径）

| 科目 | 用途与脚本 | 优先级与特殊口径 | 缺失行为 |
|---|---|---|---|
| `operating_revenue` (`total_revenue` A 股) | 1.3/3.4 `consistency.py`；2.6 `market_position.py` | 原文 > L2；除 A 股 1.3 外其余分母用 `operating_revenue` | 本期缺→不入文；历史缺→标缺失；全 0 = 映射错（坑点 14） |
| `parent_net_profit` | 含金量/ROE/份额/分红率分母 | 原文 > L2；**判前必跑 `consistency.py --verify-dir` 抽验**（坑点 40） | 本期缺→停；单年错→按原文重算并勘误 |
| `deduct_profit` (A 股) | 3.6 `roiic.py` 优先分子 | 原文非经常性损益 > L2 | 缺→退回归母并标；归母波动 >±30% `roiic` ⏸️ 须 `--np-file` |
| `operating_profit` | G3 ROC / E₀ (`g3_valuation.py`) | 原文营业利润 > L2（混非经营项需 `--e0-pre` 覆盖） | 缺→G3 ROC 退出，仅人工传 `--e0-pre` |
| `operating_cash_flow` | 3.1/3.5 `gold_content.py` `annual_cf_extract.py` | 原文主表 > L2（港股缺主表走概要/MD&A） | 本期缺→停；历史缺→留空**禁拿净利替** |
| `capital_expenditure` | 3.2/FCF `gold_content.py` | 原文现金付款 > L2；**港股 = 购置物业设备 + 购置无形资产两行合计**（坑点 35；**计提口径禁入包**） | 缺→降级用 `investing_cash_flow` 代理或抽原文；**禁写 0 冒充缺失** |
| `dividends_paid` / `buyback_paid` | 3.5 分配/五分账/People #1-#2 | 原文 CFF 实付 > L2（A 股含付息在 `note` 标注；港股实付看次年中报） | 全缺→待回源；仅缺一项按 0 并标注；真零回报写 `0.0` |
| `financing_cash_flow` | 摊薄红旗 `shareholder_return.py` | 原文 > L2 | 缺→People #3/#8 改引原文 |
| `gross_profit` / `operating_cost` (`degraded`) | B3 提价权 `pricing_power.py` | 原文 > L2（CN 常取 `operating_cost` 倒算毛利，HK/US 常直披 `gross_profit`） | 金融等无毛利业态登记 `issues` 豁免；未登记报 WARN 并降级 |
| `sell_expense` (CN/HK) / `sga_expense` (US) (`degraded`) | B3 毛销差 `pricing_power.py` | 原文 > L2；**美股只填 `sga_expense`，禁与 `sell_expense` 混填** | 缺→毛销差降级跳过并标，未登记报 WARN |
| 可选利润/CF 项 | `admin_expense` `rd_expense` `depreciation_amortization` `investing_cash_flow` `net_profit` `minority_interest_income` `basic_eps` | 原文 > L2（`rd_expense` A 股 2018 后单列，港股取附注近似标「約為」） | 缺→对应判据改引原文或标无法判断 |

### 资产负债表与行情序列（时点口径 + 市场序列）

| 科目 | 用途与脚本 | 优先级与特殊口径 | 缺失行为 |
|---|---|---|---|
| `parent_equity` / `total_equity` | 3.3 ROE、G3 全资本 | 原文 > L2 | 缺→ROE/ROC 不可算，G3 人工核 |
| `total_assets` / `total_liabilities` / 流动项 | 杠杆检查、G3 净现金、3.6 NWC | 原文 > L2 | 缺→不报对应比率，禁流动资产替总资产 |
| `cash_and_equivalents` | G3 `--cash-net`、烟蒂门 | 原文「货币资金」行 > L2（结构化源常偏小） | 缺→人工核净现金；烟蒂门不判 |
| `interest_bearing_debt` (`short/long_term_debt`) | G3 全资本与净现金 | 原文附注 > L2（港股优先 `long_term_debt`） | 缺→G3 全资本退出 |
| `accounts_receivable` (`degraded`) | B3 渠道压货检验 `pricing_power.py` | 原文 > L2（含应收票据及应收账款口径须前后一致） | 缺→渠道赊销预警降级并标 |
| `contract_liab` / `adv_receipts` / `deferred_revenue` (`degraded`) | B3 预收款健康度 `pricing_power.py` | 原文 > L2（A 股 2020 前为 `adv_receipts`、2020 起为 `contract_liab`，脚本自动合并；港美股用 `deferred_revenue` 须声明 `basis`） | 无预收商业模式在 `issues` 登记豁免；未登记报 WARN |
| 可选 BS 项 | `fixed_assets` `construction_in_progress` `intangible_assets` `goodwill` `inventory` `share_capital` 等 | 原文 > L2（无商誉写 `0.0`） | 缺→3.6 IC 列明缺项（不编数） |
| `total_shares` | 市值、G3 每股、DCF、股东总账两端 | 原文股本附注 > L2 > L3；unit `shares`/`shares_mn`；**回购注销须逐期给**（坑点 36） | 缺→`basic_eps` 倒推；全缺则市值不算 |
| `close` / `market_series.close` | 现价、`--mv-base`、年末/期初市值 | L2 > L3；`adjust` 必为 `none`（禁用前复权/记忆旧价） | 缺→刷新或入 `issues` 标 `[推算]` |
| `market_series.pe_ttm` | PE 十年分位 `pe_percentile.py` `buyback_percentile.py` `build_pe_series.py` | L2 > L3；≥60 月度点；**逐点取该日已披露最新 TTM**（禁沿用 `as_of` TTM）；必标 `method` 与 `meta.disclosures`；跨币种按 `as_of` 汇率折算并在 `note` 写明 | 缺/有效点 `<80%`→分位只作参考，回购记分卡不判 |

> **`pe_ttm` 纪律**：严禁全序列沿用当期 TTM；null 点不得按 0 或沿用邻期（`pe_percentile.py` 输出 `有效/总点数`）；`method ≠ contract` 须并列契约口径值；`market_cap` 仅作 >20% sanity check，市值一律自建 `close × total_shares`（坑点 19）。

---

## 二、随包材料与缺失处置总则

- **非标量随包材料（路径一律 `--dir` / `--verify-dir` / `--db-root` 外部传参，无内置默认值）**：
  - **年报原文 TXT**（10 年+最新期，规范名 `<代码>_<简称>_<YYYY>_an.txt`）→ `consistency.py --verify-dir` / `annual_cf_extract.py` / `annual_series_extract.py` / Step 4；缺则降级保留并提示；
  - **公告全表** `[{"time","title"}]` → `triage.py --events-file` / People #8-#9；缺则仅按期次分诊；
  - **回购流水** `[{"date","amount","price"}]` → `buyback_percentile.py --buyback-file`；缺则回购分位不判卷；
  - **同行包与 L2 总量** → `market_position.py --peers` `--l2-file`（缺 L2 禁称行业份额，坑点 30）；
  - **清噪序列 `--np-file`**（港股 Non-IFRS/扣非，坑点 27）、**追溯重述 `--restated-file`**（内置 `scripts/data/restated.json`，坑点 29）、**美股 XBRL `--xbrl-file`**（坑点 23）、**近 2–4 期电话会纪要**（缺纪要禁拍脑袋写悲观投入假设）、**双向战史**（缺则 2.2 标战史缺）、**分部/价量表**（缺则按整体降档）、**快照与台账 `snapshot_3r.json`**（`references/local-orchestration.md`）、**当日汇率与 G3 人工六参数**（缺则 G3 `exit 2`）。
- **缺失处置 6 条**：① 本期 7 项核心字段缺→不入文 ② 历史缺能原文自算先补，否则进缺失说明禁编数 ③ `null ≠ 0`，`0.0` 须有恒等式支撑 ④ 全 0 表停查映射（坑点 14）⑤ 指标冲突先查口径并列标签 ⑥ 降级源不降标准。

---

## 三、生产者备包要点（业务读包核对锚）

1. **财年键**：年报用 `FY{YYYY}`（公司财年标签），旧键可用 `../invest-shared/scripts/migrate_keys.py` 迁移；多期统一同口径、同币种。
2. **A 股**：入包前逐年对年报归母净利（0.5% 容差，坑点 40）；`annual_cf_extract.py` 补 CapEx/分红；10 年 K 线截断按 12 月单月取年末价拼齐。
3. **港股**：结构化港元序列与年报 CNY 不一致时全部按**年报本位币（CNY）重算**（坑点 41）；CapEx 取物业设备+无形资产两行（坑点 35）；股本查 `已發行股份總數為`；转档缺现金表依次降级「五年概要→MD&A→结构化」。
4. **美/日股**：美股走 SEC XBRL 10-K（350–380 天）取 `filed` 最新值并按 `filed` 日逐条修正拆股（坑点 23，`references/us-market-field-map.md`）；日股走决算短信 PDF + XLS + Yahoo Finance（`references/japan-market-data.md`）。比率一律不进包。

---

## 四、计算器输入速查（`scripts/`）

| 脚本 | 核心输入与特殊参数 | 产出 |
|---|---|---|
| `run_3r_check.py <bundle>` | 统一入口：先 `validate_market.py`（`--check-only` / `--skip-validate`） | 串联下方六计算器 |
| `consistency.py` | `total_revenue`/`operating_revenue`, `parent_net_profit`, `--verify-dir` | CAGR / 下滑年 / 原文抽验 |
| `pricing_power.py` | `gross_profit`/`operating_cost`, `sell_expense`/`sga_expense`, `accounts_receivable`, `contract_liab`/`deferred_revenue` | 毛利率稳态 / 毛销差 / 压货 / 成本传导 / 压力年抗跌 |
| `gold_content.py` | 净利/OCF/CapEx(`investing_cash_flow`代理)/权益/分红回购/`total_shares`/`close`；`--shares` 传**股**，`--mv-base` 传 `年:亿` | 3.1–3.5 全指标与股东总账 |
| `shareholder_return.py` | `financing_cash_flow`, `parent_net_profit` | 融资净流出占比与摊薄史 |
| `roiic.py` | `deduct_profit`/`parent_net_profit`, NWC+长期资产；`--mkt1` `--np-file` `--xbrl-file` | 3.6 记分卡 v2 与存量 ROIC |
| `market_position.py` | `--peers`, `--l2-file`, `--restated-file` | 2.6 双份额与 Q4 单调检验 |
| `annual_cf_extract.py` / `annual_series_extract.py` | 年报 TXT 目录（A 股 / 港股） | 原文 CapEx/分红/FCF 十年表 |
| `g3_valuation.py` / `dcf_scenario.py` / `implied_growth_revalue.py` | `operating_profit`, 权益, 有息负债, `close`, `total_shares`(亿股), 6 人工参数（港股必 `--e0-pre` `--fx-to-cny`） | G3 三分式 / DCF 区间 / 隐含 g |
| `pe_percentile.py` / `buyback_percentile.py` | `market_series.pe_ttm`, `--buyback-file` | 10 年 PE 分位与回购买点判档 |
| `triage.py` / `build_pe_series.py` | `--db-root` `--events-file` / `market_series.pe_ttm` | 分诊档位 / PE 图配置 |

---

## 五、坑点索引与跨 skill 复用

- **坑点去向**：取数工程细节（11b/14/19/22/23/31/35/36/38/40/41）已收敛入本需求单与备包侧；分析判卷规则（11/11c/13/15–17/20/24–30/32–34/37/39）保留在 `references/pitfalls-full.md`；本机环境与归档（12/18/21）在 `references/local-orchestration.md`。
- **跨 skill 复用差集**：`earnings-teardown` / `risk-scan` 与 `3r-framework` 需求单互不包含（`sample-bundle.json` 实测互查分别缺 8 / 19 / 21 项）。跨 skill 复用前先跑 `python3 ../invest-shared/scripts/requirements_diff.py <bundle.json> --src <源需求单> --dst markets/<cn|hk|us>/requirements.md`（加 `--strict` 阻断缺口），确认补齐或显式用 `run_3r_check.py --skip-validate` 降级执行。
