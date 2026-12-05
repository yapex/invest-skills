# 字段映射、防毒清单与 `pe_ttm` 逐点口径

> 对应源码：`scripts/builders/field_mapper.py`、`scripts/builders/filings_fallback.py`、`scripts/builders/l1_cache.py`、`scripts/builders/transcript_indexer.py`、`scripts/builders/market_series.py`、`scripts/builders/bundle_builder.py`。
> 标准字典真源：`../invest-shared/standard-fields.json`（82 项原始科目，不含派生比率）。

## 一、外部字段 → 标准字段映射原则

1. **三表分区匹配**：
   - `income` 行匹配 `statement == "income"` 的标准字段（`cumulative: true`）；
   - `balance` 行匹配 `statement == "balance"` 与 `statement == "market"` 字段（`cumulative: false`）；
   - `cashflow` 行匹配 `statement == "cashflow"` 字段（`cumulative: true`）；
   - **A 股特例**：部分结构化源把扣非净利润 `NPDeductNonRecurringPL` 挂在资产负债表行上，若利润表未命中 `deduct_profit`，`field_mapper.py` 会自动补扫 `balance` 行。
2. **量级与单位归一**：
   - 货币金额类统一转为 `{CCY}_mn`（`value * unit_scale / 1e6`，保留 4 位小数）；支持信封级与行级 `unit_scale` 覆写；
   - 股本类（`total_shares` / `circ_shares` / `weighted_avg_shares`）单位固定为 `shares`（保留 6 位小数）；
   - 每股类（`basic_eps` / `diluted_eps` / `close` / `dividend_per_share`）单位固定为 `{CCY}_ps`。
3. **符号归一化（契约 §4）**：
   - **费用与现金流出项一律取绝对值（正值）**：`operating_cost`、`sell_expense`、`admin_expense`、`sga_expense`、`rd_expense`、`tax_surcharge`、`income_tax`、`capital_expenditure`、`dividends_paid`、`buyback_paid`。
   - **三大净现金流保留原符号**：`operating_cash_flow`、`investing_cash_flow`、`financing_cash_flow`。
4. **零值与缺失严格分离**：
   - 源字段值为 `None` / `""` / `"--"` / `"-"` / `"N/A"` / 非有限数 → 视为缺失，**不写入 `0.0`**；
   - 源字段确认为数值 `0` → 写入 `value: 0.0` 并附带 `"asserted_zero": true`，供 `validate_bundle.py` 与下游计算器区分真零与缺数。
5. **L1 优先与来源分级**：
   - 美股 `sec_xbrl` 为 SEC EDGAR 一手官方数据，映射时直接标 `{"tier": "L1", "anchor": "section", "file": "sec_edgar/{form}/{filed}", "section": "SEC EDGAR XBRL {form} ({filed})", "quote": ..., "provider": "sec_xbrl", "field": ...}`；
   - 其余结构化源（`westock` / `hithink`）标 `{"tier": "L2", "provider": ..., "field": ...}`；
   - 同一期间先按多源合并（不覆盖已有非空主映射），随后在 A/H 股由 L1 原件全三大表解析结果覆盖 L2 数值。
6. **三套独立词表**：CN / HK / US 的结构化源字段名互不相同（CN `TotalOperatingRevenue` / `NPParentCompanyOwners`；HK `OperatingIncome` / `ProfitToShareholders` / `EarningAfterTax`；US `Revenue` / `NetIncome` / `PPE`）。港股专用候选键集中在 `_MARKET_SOURCE_KEYS`，缺失时 `parent_net_profit` / `total_revenue` / `income_tax` 会整段丢失。
7. **多源逐字段合并**：`financials` 由多个 provider 分别映射后合并（先到先得、后到只补缺），因此同一字段不同期间可能来自不同 provider，`source.provider` 逐格保留，`meta.financials_providers` 记录参与过的源。
8. **恒等式派生（`_derive_identity_fields`）**：只在缺期时补，且要求左右两期 `period_end` 完全一致：
   - `minority_interest_income = net_profit − parent_net_profit`
   - `income_tax = total_profit − net_profit`
   - `minority_interest_equity = total_equity − parent_equity`（须 ≥ 0）
   - `parent_equity = total_equity − minority_interest_equity`（须 ≥ 0；港股常把小计印成裸数字行，标签抓不到）
   - `total_liabilities = total_assets − total_equity`（须 ≥ 0）
   - A 股 `total_shares = share_capital ÷ 1.00 元面值`（`_inject_share_capital_scalar`）
   - 期末股本完全取不到时用 `weighted_avg_shares` 代理（`_fill_share_count_proxy`，标 `source.derived` 并带 note）。

## 二、防毒映射与市场互斥清单

以下规则在 `scripts/builders/field_mapper.py` 中硬编码守门，防止跨市场串字段：

| 规则类别 | 被拦键 / 约束 | 原因 |
|---|---|---|
| 全局毒键 (`POISON_KEYS_GLOBAL`) | `CashReceiptsfope` | 外部源中含义错乱的脏字段，严禁映入 `cash_from_sales` 或任意现金流科目 |
| 港股毒键 (`POISON_KEYS_HK`) | `TotalAccountReceivable`（映射 `accounts_receivable` 时禁用） | 港股口径中常混入预付款及其他应收，导致应收账款虚高 |
| 美股 `OperatingIncome` 防混入营收 | `market == "us"` 映射 `operating_revenue` 时显式剔除 `OperatingIncome` | 美股 GAAP 中 `OperatingIncome` 是营业利润（EBIT），不是营业收入 |
| SG&A 市场互斥 | 美股只填 `sga_expense`（屏蔽 `sell_expense` / `admin_expense`）；A/H 股只填 `sell_expense` / `admin_expense`（屏蔽 `sga_expense`） | 防止同一费用被拆分项与合计数重复统计 |
| A 股双营收键分离 | `market == "cn"` 时 `operating_revenue` 仅认 `OperatingRevenue`/`主营业务收入`，`total_revenue` 仅认 `TotalOperatingRevenue` | 保留中国会计准则下「营业收入 vs 营业总收入」分母差异（银行/集团含利息手续费收入时不等） |

## 三、Filings-First L1 原件解析、港股本位币归位与对账告警

在 `scripts/builders/filings_fallback.py`、`scripts/builders/l1_cache.py` 与 `scripts/builders/bundle_builder.py` 中实现（未传 `--no-fallback-filings` 时默认启用）：

1. **港股小节合计（无科目名）的结构化提取**：
   - 腾讯式报表把「流動資產 / 流動負債 / 非流動資產 / 非流動負債」小计印成**纯数字行**（既无「合計」也无科目名），安踏式则印「流動資產合計」。
   - `_extract_hk_section_total_from_doc` 在资产负债表锚定段内按「小节标题 → 下一个节标题」扫描、取最后一条纯数字行作为小计；标签规则优先、结构法兜底。
   - 标签必须带否定后顾 `(?<!非)`：`流動資產合計` 会命中「**非**流動資產合計」（曾把安踏流动资产取成 64,639，实际 59,656）。
   - 改动任何抽取规则后必须提升 `PARSER_VERSION`，否则 `L1ParseCache` 会继续返回旧解析结果。
2. **A/H 股全三大表 L1 解析与 `L1ParseCache`**：
   - 扫描 `IrMaterialsStore` 对应公司的本地原件 TXT（默认由 `filing_fetcher.py` 自动补采缺失期次，可用 `--no-auto-fetch` 关闭）；
   - 按表驱动规则覆盖利润表、资产负债表与现金流量表核心科目（含 A 股 `CN_EXTRACTION_RULES` 与港股全三大表 + CapEx 两行加总 + 贸易应收 + 有息负债 + 期末股本 + 已付股息 + 回购付款），自动识别表头单位（元/千元/万元/百万元/亿元）并归口 `{CCY}_mn`；
   - 单份原件解析结果按 `(abs_path, mtime_ns, size, parser_version)` 写入 `<cache_dir>/l1_parsed/`，重复构建免重扫全文。
3. **港股原币自动识别与防 HKD 污染**：
   - `detect_filing_currency()` 检测港股原件主报币种（如 `CNY` / `USD`）；当原件声明本位币与 `westock` 折算出的 `HKD` 不一致时，将 `meta.currency` 归位为原币（如 `CNY`），丢弃跨币种 L2 数值，仅保留 L1 原币 + 恒等式派生 + 行情序列（并自动触发 `fxHKDCNY` 跨币种 `pe_ttm` 折算）。
4. **L1 覆盖 L2 与 `reconciliation_warnings`**：
   - `_apply_l1_filings_first()` 将 L1 数值覆盖同期间的 L2 单元格，写入 `source.tier = "L1"` 及原件定位（`file` / `line` / `quote`）；
   - 若同币种 L1 与 L2 相对偏差 **> 2%**（港股 `capital_expenditure` 已知口径差异除外），自动写入 `manifest.json` 的 `reconciliation_warnings`（含 `field` / `period` / `l1_value` / `l2_value` / `rel_diff_pct` / `l2_provider` / `l1_file` / `l1_line`）。
5. **L1.5 电话会索引（`transcript_index`）**：
   - `scripts/builders/transcript_indexer.py` 扫描 `ir-materials/<canon>/transcripts/` 下的 `.md`/`.txt` 文件，提取归属期次与 `Prepared Remarks` / `Q&A` 段落行号，写入 `manifest.json` 的 `transcript_index`。

## 四、财年键（`infer_period_key`）规则

所有期间统一规整为 `FY{YYYY}`、`FY{YYYY}Q1`、`FY{YYYY}Q2`（美股）/ `FY{YYYY}H1`（A/H 股）、`FY{YYYY}Q3`：

1. **显式 `fy` + `fp` 元数据优先，但必须自洽**：`sec_xbrl` 的 `fy`/`fp` 会被采用，**前提是**按财年末反算出的目标期末与该行 `end` 相差在容差内。10-Q 里的比较期带着后续申报文件的 `fy`（2024-06-29 会带 fy=2025），不自洽时回落到日期推断，否则整条历史会被错标一年。`dei` 封面页股本（`end` 是封面日）用 `fp_trusted` 跳过自洽校验并把 `period_end` 按 `fy/fp` 反算。`Q2 ↔ H1` 按市场习惯归位（A/H 用 H1，美股用 Q2）。
2. **显式 `fiscal_year_end`（`MM-DD`）**：兼容非 12-31 财年（如 03-31、06-30、09-30、01-31）与 52/53 周财年（`fiscal_calendar="52_53_week"` 时容差 ±7 天，常规 ±5 天；季度末日按 ±10 天，吸收 52/53 周漂移）。美股未显式传参时从年报行反推；若反推出的 `MM-DD` 不是月末（苹果 09-26），自动声明 `52_53_week`。
3. **默认自然年映射**：仅当财年末为 12-31（或未声明）时启用；已声明非 12-31 财年时该方法**关闭**，宁可返回 `None` 也不按自然月猜期间键。
4. **截止期裁剪**：`bundle_builder.py` 会按目标 `data_through` 裁剪严格晚于截止期的未来期间，保证复盘包无未来数据泄露。

## 五、`market_series` 与 `pe_ttm` 逐点计算口径

1. **`market_series.close`**：
   - 强制取 `fq="none"` 不复权日线，过滤 `date <= as_of`，按日期升序去重，单位 `{quote_currency}_ps`，`adjust: "none"`。
2. **`market_series.pe_ttm`（严格披露日闸门）**：
   - 对每个交易日 `d`：只纳入满足 `disclosed_at <= d` 的已披露财报期间（来源于各行 `InfoPublDate` / `filed` / `publish_date` / `disclosed_at`，且不晚于 `as_of`）；
   - **严格 TTM 公式**：
     - 若最新已披露期为年报（`FY` / `Q4` / `H2`）：`TTM = val(FY{y})`；
     - 若为季报/中报（`Q1` / `Q2` / `H1` / `Q3`）：`TTM = val(FY{y-1}) + val(P) - val(P_{y-1})`；缺上年基期或上年年报则该日返回 `null`，绝不回退或偷看未来期；
   - **股本与跨币种折算**：取截至交易日 `d` 最新已披露的 `total_shares` 计算市值；若 `quote_currency != currency`（如港股 HKD 交易、CNY 财报），用 `fx_direct` 获取 `fx{quote_currency}{currency}` 汇率将市值折算至财报本位币后再除以 TTM 归母净利润；
   - 仅当 TTM 净利润 > 0 时产出有限 `pe_ttm`，亏损期不输出误导性负 PE。
