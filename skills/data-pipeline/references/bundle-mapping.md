# 字段映射、防毒清单与 `pe_ttm` 逐点口径

> 源码：`scripts/builders/{field_mapper,filings_fallback,l1_cache,transcript_indexer,market_series,bundle_builder}.py`。字典真源：`../invest-shared/standard-fields.json`（82 项）。

## 一、映射原则

1. **三表分区**：`income`/`cashflow`（`cumulative: true`）、`balance`/`market`（`cumulative: false`）；A 股 `deduct_profit` 利润表未命中时自动补扫 `balance` 行。
2. **量级与符号归一**：金额转 `{CCY}_mn`（`value * unit_scale / 1e6`，4 位小数）；股本用 `shares`（6 位）；每股用 `{CCY}_ps`。费用与现金流出（`operating_cost`/`sell_expense`/`admin_expense`/`sga_expense`/`rd_expense`/`tax_surcharge`/`income_tax`/`capital_expenditure`/`dividends_paid`/`buyback_paid`）**一律取正值**；三大净现金流保留原符号。
3. **零值与缺失**：`None`/空/`"--"`/`"-"`/`"N/A"`/非有限数记缺失（不填 0）；确认为数值 `0` 写 `0.0` 并标 `"asserted_zero": true`。
4. **来源与多源合并**：美股 `sec_xbrl` 直标 `tier: "L1", anchor: "section"`；其余结构化源标 `tier: "L2"`；多源逐字段补缺合并，A/H 股再用 L1 原件全三大表覆盖 L2；三市场独立词表见 `_MARKET_SOURCE_KEYS`。
5. **恒等式派生（`_derive_identity_fields`，要求左右 `period_end` 一致，仅补缺期）**：
   - `minority_interest_income = net_profit − parent_net_profit`；`income_tax = total_profit − net_profit`
   - `minority_interest_equity = total_equity − parent_equity`（≥0）；`parent_equity = total_equity − minority_interest_equity`（≥0）
   - `total_liabilities = total_assets − total_equity`（≥0）；A 股 `total_shares = share_capital / 1.0`；期末股本全缺时用 `weighted_avg_shares` 代理并标 `source.derived`。

## 二、防毒映射与市场互斥

| 规则 | 被拦键 / 约束 | 原因 |
|---|---|---|
| `POISON_KEYS_GLOBAL` | `CashReceiptsfope` | 脏字段，禁入现金流科目 |
| `POISON_KEYS_HK` | `TotalAccountReceivable` | 港股混入预付/其他应收 |
| 美股营收防混 | `market=="us"` 禁将 `OperatingIncome` 映入 `operating_revenue` | 美股为 EBIT |
| SG&A 互斥 | `us` 只填 `sga_expense`；`cn`/`hk` 只填 `sell_expense`/`admin_expense` | 防重复计提 |
| A 股双营收分离 | `operating_revenue` 仅认营业收入、`total_revenue` 仅认营业总收入 | 保留金融/集团类分母差 |

## 三、Filings-First L1 解析与对账

- **港股小节合计与纵排多列**（`_extract_hk_section_total_from_doc` / `_extract_hk_cumulative_row_from_doc` / `_extract_hk_bs_multi_sum_from_doc`）：连续纵排数字按 `col_index` 取值（禁末行/首行截断），过滤跨页页码/年份列头/无小计明细/10 年摘要/`%` 占比概要表，正则必带否定后顾 `(?<!非)`；**改解析规则必升 `PARSER_VERSION`**。
- **A/H 全三大表与 `L1ParseCache`**：自动识别元/千元/万元/百万元/亿元归 `{CCY}_mn`，按 `(abs_path, mtime_ns, size, parser_version)` 缓存至 `l1_parsed/`；港股 `detect_filing_currency()` 识别原币（`CNY`/`USD`），丢弃跨币种 HKD L2 数值。
- **覆盖与对账**：`_apply_l1_filings_first()` 以 L1 覆盖 L2（同币种相对偏差 >2%，港股 CapEx 除外，写 `manifest.json` `reconciliation_warnings`）；L1.5 电话会写入 `transcript_index`（含 `valid`/`invalid_reason`，反爬或付费墙空壳不视为已就绪并从 `raw/` 晋升合规稿）。
- **A 股附列项、回购与财务子公司隔离**：`PARSER_VERSION = "2.16"`；`other_income`、`interest_income`/`interest_expense`（严限「财务费用」附列，按 `doc.src_lines` 空行间隔区分上期单值并标 `0.0` `asserted_zero`）、`buyback_paid`（主表优先，回退「支付的其他与筹资活动有关的现金」`√适用` 附注并以 `合计` 校验单列归属）；财务子公司带符号明细透出 `manifest.fin_sub_supplemental`，检出财司时自动剔除 `hithink` L2 `interest_expense`（防金融顶层利息污染核心利润）。
- **美股拆股回溯对齐**：`sec_xbrl` 自动聚类比较期重述并交叉验证 EPS/显式标签探测拆股（输出 `manifest.split_events`），回溯调整历史股本与 EPS（`total_shares`/`weighted_avg_shares`/`eps_*`）；不复权收盘价序列 `pe_ttm` 同步按除权日调整历史 TTM 股本。

## 四、财年键（`infer_period_key`）

规整为 `FY{YYYY}`、`FY{YYYY}Q1`/`Q2`(US)/`H1`(CN/HK)/`Q3`：
1. 优先采用自洽的 `(fy, fp)`（10-Q 比较期带申报 `fy` 不自洽时回退日期推断；`dei` 封面股本 `fp_trusted` 反算 `period_end`）。
2. 非 12-31 财年兼容 `--fiscal-year-end MM-DD` 与 `52_53_week`（容差 ±7 天，常规 ±5 天，季末 ±10 天；非月末如 `09-26` 自动设 `52_53_week`）；非 12-31 财年禁用自然月猜测；按 `data_through` 裁剪未来期。

## 五、`market_series` 与 `pe_ttm` 口径

- `close`：强制 `fq="none"`，`date <= as_of`，单位 `{quote_currency}_ps`。
- `pe_ttm(d)`：仅纳入 `disclosed_at <= d`（≤ `as_of`）已披露期间；年报用 `val(FY{y})`，季/中报用 `val(FY{y-1}) + val(P) − val(P_{y-1})`（缺基期返 `null`）；取 `d` 最新已披露 `total_shares`，跨币种用 `fx_direct` 折算至本位币，仅当 TTM 净利 > 0 时输出有限正值。
