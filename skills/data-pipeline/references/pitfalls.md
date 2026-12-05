# 跨市场高频坑点精编

> 本清单汇总三市场实盘踩坑与代码层防线，修改 provider 或 builder 前必先对照核查。

## 一、港股坑点

1. **财报本位币与行情币种分离（HKD vs CNY / USD）与防 HKD 污染**：
   - 港股中概/红筹（如腾讯、美团、安踏等）股价以 `HKD` 交易，财报本位币却常为 `CNY` 或 `USD`；而 `westock` 港股三表已按各期**期末汇率折算成 HKD**（`CurrencyType=港币`），绝对值与年报人民币口径可差 3%~15%（安踏 1H26：结构化 50,092 HKD mn vs 年报 43,507 CNY mn）。
   - **V2 防线（港股原币归位）**：`detect_filing_currency()` 自动从本地/自动补采的港股年报声明识别真实本位币（如 `CNY`）；当发现 L2 结构化源为跨币种折算的 `HKD` 时，`bundle_builder.py` 自动将 `meta.currency` 归位为原币（`CNY`），**丢弃跨币种 HKD L2 财务数值**，仅保留 L1 原币 + 恒等式派生 + 行情序列，并自动触发 `fx_direct`（`fxHKDCNY` / `fxHKDUSD`）折算 `pe_ttm`，彻底避免 HKD/CNY 混算与汇率失真。若关闭 L1 原件补采且本地无年报，则回落 `westock`（`Envelope.notes` 带 `HK_FX_NOTE` 告警）。
2. **毒字段 `TotalAccountReceivable`**：
   - 部分港股结构化源的 `TotalAccountReceivable` 混入预付款及其他应收项（腾讯 2026Q3：结构化 245,254 HKD mn vs 年报贸易应收 49,930 CNY mn）。
   - **防线**：`field_mapper.py` 在 `POISON_KEYS_HK` 中显式屏蔽该键；`accounts_receivable` 改由 L1 年报「應收貿易賬款／應收賬款」提取（泰、安踏两种排版都已适配）。
3. **港股结构化词表与 A 股完全不同**：
   - 同一份 westock 响应，A 股用 `TotalOperatingRevenue` / `NPParentCompanyOwners`，港股用 `OperatingIncome` / `ProfitToShareholders` / `EarningAfterTax` / `Tax` / `TotalAccountsPayable`。
   - **防线**：`field_mapper._MARKET_SOURCE_KEYS` 维护港股专用候选键；`../invest-shared/standard-fields.json` 已把 `ProfitToShareholders` 归到 **归母**（原误挂在 `net_profit` 别名，导致归母/含少数股东混用）。
4. **港股小节合计不带科目名 / 同名前缀陷阱**：
   - 腾讯式报表的「流動資產」「流動負債」小计是裸数字行（`595,460 496,180`），没有「合計」二字；安踏则印「流動資產合計」。
   - `流動資產合計` 的正则会命中「**非**流動資產合計」——曾把安踏流动资产取成 64,639（实际 59,656）。
   - **防线**：`_extract_hk_section_total_from_doc` 结构法兜底 + 标签否定后顾 `(?<!非)`；`parent_equity` 用 `total_equity − 少数股东权益` 恒等式补齐；改规则必须提升 `PARSER_VERSION`。
5. **港股关键科目只能回 L1 年报**：
   - CapEx（两行合计）、贸易应收、有息负债（借貸/借款/應付票據）、期末股本、已付股息、回购付款在结构化层都取不到。
   - **防线**：`filings_fallback` 的港股规则表按 6 个字段回原文提取，并在 `build` 前**把覆盖期次的年报/中报下载到 `ir-materials/<canon>/`**；10 年 risk-scan 序列需要约 10 份年报，只有 3 份时缺口会如实登记在 `issues`。
   - **CapEx 口径铁律**：L1 两行合计与结构化层的 PPE 单行差异可达 16%（腾讯 FY2025：112,881 vs 96,856 HKD mn），`_L1_OVERRIDE_FIELDS["hk"]` 强制用 L1 覆盖 L2。
5. **腾讯行情接口港股市值字段错位**：
   - `qt.gtimg.cn` 港股返回数组里 `[37]` 是成交量而非市值，真实总市值在 `[44]`。
   - **防线**：`scripts/providers/quote_direct.py` 固定取 `[44]`。
6. **港股资本开支两行拆列**：
   - 港股综合现金流量表常把资本开支拆为「购置物业、设备及器材」与「购置无形资产」两行。
   - **防线**：`scripts/builders/filings_fallback.py` 的 `HK_CAPEX_LINE_PATTERNS` 自动提取两行并加总。
7. **iFinD MCP 港股代码位数**：
   - `ifind_mcp` 要求港股 4 位代码（`0700.HK`）且日期无连字符（`YYYYMMDD`），而全仓规范代码为 5 位（`00700.HK`）。
   - **防线**：`scripts/providers/ifind_mcp.py` 在适配器内部做代码格式转换，对外仍统一返回 5 位规范码。

## 二、A 股坑点

1. **单位混用（元 / 千元 / 万元 / 百万元 / 亿元）**：
   - 年报正文表格常见「单位：元」，业绩快报或摘要常见「单位：万元/亿元」；结构化源单位亦不统一。
   - **防线**：`bundle.json` 金额字段一律归口 `{CCY}_mn`（百万）；`filings_fallback.py` 按 `_UNIT_PATTERNS` 自动识别表头单位换算，`field_mapper.py` 支持 `unit_scale` 显式缩放。
2. **营业收入 vs 营业总收入**：
   - 金融/集团型 A 股公司 `TotalOperatingRevenue` 与 `OperatingRevenue` 存在差额。
   - **防线**：`hithink` 仅映 `OperatingRevenue` 不冒充 `TotalOperatingRevenue`；`field_mapper.py` 在 `market="cn"` 下严格分轨映射 `operating_revenue` 与 `total_revenue`。
3. **扣非净利润挂在资产负债表行**：
   - 部分结构化源将 `NPDeductNonRecurringPL` 放在 `balance` 响应而非 `income` 响应中。
   - **防线**：`field_mapper.py` 在利润表未命中 `deduct_profit` 时自动补扫 `balance` 行。
4. **结构化源缺关键科目（资本开支 / 三费 / 在建工程）**：
   - 部分期次或小票在 L2 源缺失 `capital_expenditure` 或 `rd_expense`。
   - **防线**：默认启用 L1 原文回退（`filings_fallback.py`），切忌用 `0.0` 填补缺失；真取不到记 `null` 并登记 `issues`。
5. **`westock` A 股三表本身字段稀疏**：
   - 茅台 2026Q3 的 `balance` 只有 44 个键，**没有 `TotalAssets`**、income 没有 `NetProfit` / `IncomeTax`、cashflow 没有 CapEx。
   - **防线**：CN 走 `westock` → `hithink` **逐字段合并**（hithink 年报口径补齐 TotalAssets/NetProfit/IncomeTax/CapEx/AccountsReceivable）；剩余缺口再用恒等式派生（`net_profit - parent_net_profit`）。
6. **PDF 转写把长科目名与单元格拆行**：
   - 现金流科目常被拆成「购建固定资产、无形资产和其他长期资」+「产支付的现金」+ 数值三行；港股常见一格里一行（标签/附註号/数值）。
   - **防线**：`filings_fallback._Text` 同时维护 `flat`（去空白，用于科目名匹配）与 `stream`（按行加空格拼接，用于取值），保证跨行科目能命中而相邻单元格数字不会被拼成 `184,616`。
7. **`_pick_filing_for_period` 不许拿年报冒充季报**：
   - 早年按文件名里出现年份就匹配，结果把 2016 年报的少数股东损益填进 2016Q1/H1/Q3。
   - **防线**：文件名必须带对应报表类型标记（`_an` / `_q1` / `_q3` / `_interim` / `_ir` / `semiannual`），匹配不到就返回 `None` 并记 note。

## 三、美股坑点

1. **`westock` 美股仅约 7 年历史**：
   - 3R 十年序列与长期排雷需要 10 年+财务数据，单靠 `westock` 会缺早期财年。
   - **防线**：`financials` 链将 `sec_xbrl`（SEC EDGAR Company Facts，支持 `us-gaap` + `ifrs-full` + `dei`）置于首位并直接标 `tier: "L1"`、`anchor: "section"`，跨财年衔接 XBRL tag 变更；`westock` 仅作缺口兜底。
2. **非 12-31 财年与 52/53 周财年**：
   - 美股常见 01-31（零售）、03-31、06-30（微软）、09-30（苹果）及 52/53 周财年（期末日期每年浮动数天）。
   - **防线**：`build` 支持 `--fiscal-year-end MM-DD` 与 `--fiscal-calendar 52_53_week`（容差 ±7 天），未传时由 `infer_fiscal_year_end()` 从年报行自动反推。
3. **`OperatingIncome` 误映为营业收入**：
   - 美股 GAAP 中 `OperatingIncome` 是营业利润（EBIT），与港股某些源的 `OperatingIncome`（营业收入）同名异义。
   - **防线**：`field_mapper.py` 在 `market="us"` 下强制把 `OperatingIncome` 映射到 `operating_profit`，并从 `operating_revenue` 候选键中剔除。
4. **单季利润表与累计口径混用**：
   - `westock` 美股利润表常给纯单季值（`Sales_Q` / `NetIncome_Q`），而契约要求 `income`/`cashflow` 存**累计**列。
   - **防线**：`sec_xbrl` 对 10-Q 同时存在 3 / 6 / 9 个月列时**取最长期间**（YTD 累计）；`calc_from_raw` 仍兼容 `_Q` 单季键。
5. **`westock` 美股金额单位是「百万美元」**：
   - `TotalAssets=383285.00` 表示 383,285 百万美元，而不是 383,285 美元。
   - **防线**：`westock._financials_env` 对 US 声明 `data["unit_scale"]=1e6`；漏了会被二次除 1e6，市值/资产少 6 个数量级（实测 AAPL 曾出 `0.3793 USD_mn`）。
6. **10-Q 里的比较期带着申报文件的 `fy/fp`**：
   - SEC companyfacts 会把同一期间重复在后续 10-Q 里，那些行的 `fy/fp` 描述的是**申报文件**，不是期间（2024-06-29 会带着 fy=2025）。
   - **防线**：`infer_period_key` 只在 `(fy,fp)` 与该期末日自洽时才采用它，否则回落到日期推断；财年非 12-31 时**禁止**按自然月猜期间（宁缺勿错）。
7. **`dei` 股本按股票类别拆分**：
   - 双类别公司（耐克 Class A/B）不报合计股本，`EntityCommonStockSharesOutstanding` 甚至中途停更。
   - **防线**：`dei` 期间的 `period_end` 按 `fy/fp` + 财年末反算（封面日不是期末日）；仍拿不到时用 `weighted_avg_shares` 代理并标 `source.derived`（差异通常 <2%）。

## 四、行情、原件与电话会共性坑点

1. **前复权/后复权（`qfq`/`hfq`）失真**：
   - 历史分红/拆股导致前复权价失真，甚至出现负价格，污染回撤分析与历史估值分位。
   - **防线**：`market_series.close` 强制 `fq="none"`；`westock` 收到 `fq="none"` 时主动让位给 `tencent_kline`（A/H）与 `sina_us_kline`（US）。
2. **扫描件 / 空白 PDF 静默转空**：
   - 部分老旧公告为图片扫描 PDF，直接抽文本只得空白字符。
   - **防线**：`IrMaterialsStore.pdf_to_txt()` 强制校验页数与非空白字符下限（默认 50 字符），不达标立即报错拦截。
3. **电话会错季与跨日历年混淆**：
   - 2026 年 3 月召开的常是「2025 年全年 / Q4 业绩会」，按召开年份命名极易与 2026Q1 混淆；非 12 月财年公司更易错季。
   - **防线**：电话会检索与命名一律以**财报归属期**（`--period` / `--year` + `--quarter`）为准，而非会议召开自然日；V2 由 `transcript_indexer.py` 自动扫描 `transcripts/` 提取期次与 `Prepared Remarks` / `Q&A` 起始行号写入 `manifest.json` 的 `transcript_index`；引用报告前用 `verify-quote` 核验逐字出处。
4. **`stockanalysis.com` / Yahoo 索引页是 JS 外壳或被 Cloudflare 拦**：
   - 直连 jina 抓 `stockanalysis.com/quote/hkg/2020/transcripts/` 返回 403 `Just a moment...`；Yahoo 的 `earnings-calls` 索引页也只回壳。
   - **防线**：`transcript` 增加「纯 HTML 搜索引擎 → 白名单域名（fool / stockanalysis / finance.yahoo.com / aastocks / zhitongcaijing …）」的发现路径，命中 Yahoo 逐字稿页可直读（安踏 2026H1、耐克 2026Q2 均由此取得）。
   - 全源失败时返回 `data={"kind": "none"}` 的**合法信封**并附人工检索指引，不要把 `data=None` 抛成 RuntimeError。
6. **国内直连站误走代理导致超时/403**：
   - CNINFO / 腾讯行情 / 新浪行情 / 同花顺 REST / 中国货币网在海外代理下常被限流或拦截。
   - **防线**：国内站 provider 在 `http_client.py` 调用中显式指定 `use_proxy=False`；仅海外站（SEC / 美财政部）按 `PipelineConfig.proxy` 决定是否走代理。
