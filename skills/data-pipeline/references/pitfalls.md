# 跨市场高频坑点与防线

## 一、港股

1. **本位币与 HKD 污染**：`westock` 港股三表常按期末汇率折算成 `HKD`，与年报原币（`CNY`/`USD`）差 3%–15%。**防线**：`detect_filing_currency()` 识别年报原币，丢弃跨币种 HKD L2 财务值，用 `fx_direct` 折算 `pe_ttm`；无年报回落才带 `HK_FX_NOTE`。
2. **毒字段 `TotalAccountReceivable`**：混入预付与其他应收。**防线**：`POISON_KEYS_HK` 屏蔽，改由 L1 原件提取贸易应收。
3. **港股词表独立**：`ProfitToShareholders` 归母、`EarningAfterTax` 净利、`OperatingIncome` 营收、`Tax` 税项；集中维护于 `_MARKET_SOURCE_KEYS`。
4. **小节裸数字、纵排多列与前缀**：腾讯式小计为裸数字行且 PyMuPDF 常一格一行纵排；连续纵排数字按 `col_index` 取值并过滤跨页页码/年份列头/10 年摘要；正则用 `(?<!非)流動資產合計` 防误命中非流动资产；`parent_equity` 用 `total_equity − minority_interest_equity` 补齐；改规则必升 `PARSER_VERSION`。
5. **6 项必回 L1 + CapEx 两行**：CapEx（`HK_CAPEX_LINE_PATTERNS` 物业设备+无形资产两行加总，差约 16%）、贸易应收、有息负债、期末股本、已付股息、回购须由 `filings_fallback` 从覆盖期次年/中报原件提取（10 年序列需 ~10 份年报），`_L1_OVERRIDE_FIELDS["hk"]` 强制覆盖 L2。
6. **行情与代码差异**：腾讯 `qt.gtimg.cn` 港股总市值在 `[44]`（`[37]` 是成交量）；`ifind_mcp` 内部将 5 位代码转 4 位（`0700.HK`）再统一返回 5 位。

## 二、A 股

1. **单位混用**：自动按表头 `_UNIT_PATTERNS`（元/千/万/百万/亿）及 `unit_scale` 统一归 `{CCY}_mn`。
2. **双营收分离**：`hithink` 仅映 `OperatingRevenue`；`market=="cn"` 严格分轨 `operating_revenue` 与 `total_revenue`。
3. **扣非位置**：部分源将 `NPDeductNonRecurringPL` 挂在 `balance` 行，`field_mapper.py` 自动补扫。
4. **缺科补全**：`westock` A 股缺 `TotalAssets`/`NetProfit`/`IncomeTax`/CapEx → CN 走 `westock → hithink` 逐字段合并 + L1 原件解析 + 恒等式派生，真缺写 `null` 并入 `issues`。
5. **PDF 折行、空行丢失与文件类型错配**：`filings_fallback._Text` 维护 `flat`（去空白匹配科目）、`stream`（行间空格防跨列数字粘连）与 `src_lines`（原始行号间隔识别空列）；对双列两期无空行且仅有单个数字的财司报表行（如 `买入返售金融资产`）宁可留空不猜列；`_pick_filing_for_period` 严格校验 `_an`/`_q1`/`_q3`/`_interim`/`_ir`/`semiannual`，禁拿年报充季报。
6. **财务子公司利息与回购误采**：`hithink` 会把集团顶层金融「利息支出」映入 `InterestExpense`，必须以 L1 检出的 `fin_sub_supplemental` 触发剔除；回购现金流禁扫附注以外行（防误抓「卖出回购金融资产款」或「回购业务资金净增加额」）。

## 三、美股

1. **7 年上限**：`westock` 仅 ~7 年历史，故将 SEC EDGAR `sec_xbrl`（10 年+，`us-gaap`+`ifrs-full`+`dei`）置首位并标 `tier="L1"`, `anchor="section"`。
2. **非 12-31 与 52/53 周财年**：支持 `--fiscal-year-end`、`--fiscal-calendar 52_53_week`（±7 天）及 `infer_fiscal_year_end()` 自动反推。
3. **`OperatingIncome` 歧义**：`market=="us"` 映为 `operating_profit`，禁入 `operating_revenue`。
4. **单季 vs 累计与 `unit_scale`**：`sec_xbrl` 取 10-Q 最长期间（YTD 累计）；`westock` US 源值单位为百万美元，声明 `unit_scale=1e6` 防少 6 个数量级。
5. **比较期 `fy/fp` 与 `dei` 股本**：仅 `(fy,fp)` 与 `end` 自洽时采信，否则日期推断（非 12-31 禁自然月猜）；`dei` 按 `fy/fp` 反算 `period_end`，双类别缺总股本时用 `weighted_avg_shares` 代理标 `derived`。
6. **拆股污染与显式标签噪声**：单凭 `StockholdersEquityNoteStockSplitConversionRatio1` 易被 `val=1` 或千倍笔误误触发；必须结合比较期重述聚类与 EPS 验证再回溯对齐股本/EPS 与不复权 `pe_ttm`。

## 四、行情、原件与电话会共性

1. **禁复权价**：`market_series.close` 强制 `fq="none"`（`westock` 让位 `tencent_kline`/`sina_us_kline`）。
2. **扫描件拦截**：`pdf_to_txt()` 强制 `min_pages >= 1` 与非空白字符 `>= 50`。
3. **电话会错季、反爬与付费墙**：按**财报归属期**命名与检索，由 `transcript_indexer.py` 建 `transcript_index` 并经 `inspect_transcript_quality()` 标记 Cloudflare/403/付费墙拦截页（`valid=false`），同时支持从 `raw/` 晋升匹配期的合规逐字稿；`stockanalysis`/Yahoo JS 壳改走纯 HTML 搜索白名单页；全源失败返合法 `kind="none"` 信封。
4. **代理分流**：国内站显式 `use_proxy=False`；仅海外站（SEC/美财政部）按 `PipelineConfig.proxy` 走代理。
