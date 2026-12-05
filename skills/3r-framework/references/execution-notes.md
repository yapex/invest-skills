# 3R 执行细则（Step 3 计算器与数据包字段完整版）

> SKILL.md Step 3 只保留计算器命令与关键规则；本文件是被下沉的个案实测细节与纪律全文（唯一权威版）。
> 2026-12-01 数据解耦：脚本一律吃数据包 `bundle.json`（`../invest-shared/data-bundle.md`），字段用标准名；备包知识（港股十年序列、美股深历史、拆股股本、币种口径）搬到 `data-requirements.md` §四，各市场原文取数笔记（`hk-market-field-map.md` / `us-market-field-map.md` / `a-share-case-fenzhong.md` / `japan-market-data.md`）留作生产者侧参考。

## 一、计算器已知边界（写死在脚本 docstring）

- `capital_expenditure` 缺失时 `gold_content.py` 自动降级用「投资净流出代理」并标注；分红 / 回购拆分用包内 `dividends_paid` / `buyback_paid`，更细的拆分需年报「利润分配」节原文补位；年末价取 `market_series.close`，序列够不到时脚本自动用 `close` 现价兜底并标 [推算]——3.5 的起点市值仍用 `--mv-base` 显式传参
- 比率全部自算，ROE 为期末归母权益口径（`parent_equity`，与 invest-shared 的 ROE 自算一致；与加权口径差 ~2pp 标注即可）
- 估值序列（PE/PB 历史分位）统一 `scripts/pe_percentile.py <bundle.json> --metric pe_ttm`（吃 `market_series`；缺 `pe_ttm` 时由备包方按 close × 股本 ÷ TTM 归母备好）；`market_cap` 仅 sanity check
- EPS 与股价币种注意（港股双币披露）；币种随 `meta.currency` 自动标注输出表头
- 市值校验：偏差 >20% 弃行情值用计算值并标注

## 二、跨市场字段适配

- **计算器内置字段优先级映射（A/H 双市场，2026-08-28 腾讯 00700.HK 首跑实测）**：营收 `total_revenue` > `operating_revenue`（A 股营业总收入优先，港美股只有营业收入）；归母 `parent_net_profit`；扣非 `deduct_profit`（A 股优先作 3.6 分子）；权益 `parent_equity` > `total_equity`；全资本 A 股 `parent_equity`+`interest_bearing_debt` / 港股 `total_equity`+`long_term_debt`（互换兜底）。港股字段全表 / 单位纪律 / 繁体检索词族见 `hk-market-field-map.md`；美股实操路径（XBRL companyfacts 深历史、拆股按 filed 日逐条修正、财年末价、英文检索词族）见 `us-market-field-map.md`（2026-08-28 苹果 AAPL 首跑）
- `gold_content.py` / `annual_cf_extract.py` 的 `--shares` 单位=**股**（90.25 亿股传 `9.025e9`）、`--mv-base` 单位=亿；`g3_valuation.py` / `dcf_scenario.py` 的 `--shares` 单位=亿股（缺省自动取包内 `total_shares`）；币种随 `meta.currency` 自动标注输出表头
- 新市场首跑前先跑 `validate_bundle.py --requirements data-requirements.md` 看 `[gap]` 与 `issues`，**返回全 0 表=字段没对上，禁止把 0 序列当真数继续分析**（美股另注意：结构化源常只有近 7 年——10 年窗走 XBRL，见 `us-market-field-map.md`）
- **港股 CapEx 字段口径坑**：结构化源的 CapEx 常只含固定资产——腾讯 2025 实测单行=874.7 亿 RMB vs 年报 CapEx 合计 1,128.8 亿（差 ~22% 为无形资产）；包内 `capital_expenditure` 须按年报 CFI 两行合计备包，涉及 3.2/3.5 的 FCF 判卷前用 `annual_series_extract.py` 原文核对

## 三、美股路径（备包侧）

- 美股 10 年窗数据由备包方按 `us-market-field-map.md` §二从 SEC XBRL companyfacts 装包（拆股按 filed 日逐条修正、CIK 自动查、20-F 外国私人发行人、本位币优先）；原文级分部 / 10-K 下载属生产者侧。**财年判定口径（2026-09-01 Costco 案）**：FY=财年末日期所在日历年，兼容零售 8-9 月年末——年报读数按 `data-requirements.md` 的约定落 `YYYYFY` 键
- **美股计算器接线实况（APP 首跑实测，别信脚本间互写的下游提示）**：
  - `gold_content.py` 没有美股专用分支——美股同样走数据包（`capital_expenditure` 缺则投资净流出代理，坑点 14 的全 0 表同样适用）；EPS=ni/shares 直接除（两者都是美元，勿再乘 1e6）
  - `roiic.py --xbrl-file` 吃的是**原始 companyfacts JSON**（备包前的离线兜底，不联网）；IC 取权益，早年间权益为负的年份被剔，<6 有效年直接 FATAL——近年上市 / 负权益公司记分卡手动判形态（权益<净利→缩表返还型）而非硬跑
  - **US CapEx/FCF 唯一快准狠通道 = 10-K 自报的 FCF 调节表**：grep "Free Cash Flow" 定位 → `txt_table_windows.py --keywords "Free Cash Flow" --window 22` 直接读 CFO−购置固定资产−融资租赁本金三年序列。XBRL 的 capex tag 常为 null / 残缺，资产轻公司（SaaS / 广告平台）尤其如此；公司自报口径含融资租赁本金，与 3.5 的 CFO−CapEx 口径差异标注即可
  - **现价 vs 年表现值偏差大（>30%）先查「此后发生了什么」再写报告**：年表止于最近 FY，现价暴跌 / 暴涨必有年报外原因（季度 miss / 叙事证伪 / 监管）——先补最新季报数字 + 原因链，否则 DCF 基数和整份判卷都建立在过期图景上

## 四、计算器之外的补充计算

- DCF 三情景区间: `python3 scripts/dcf_scenario.py <股东盈余亿> --bundle <bundle.json> [--g1 0.06,0.09,0.12]`——P4 参数化(两段式/锚点派折扣)写死在脚本内，折现因子 (1+r)^t 防坑点 24 前半；**`--g1` 必须传小数**（0.06/0.09/0.12），传 6,9,12 会被当 600%/900% 且不报错（每股内在价值直接放大 100 倍，肉眼要能识别）
- **原文段落提取**: `python3 scripts/filings_grep.py <TXT> "词族1|词族2" --context N`（紧凑版；拆解侧用带行号版）
- **表格窗口打印**: `python3 scripts/txt_table_windows.py <TXT...> --keywords "词1|词2" [--window 30]`——SEC 10-K 表格被 html2text 拆成单数字行时按锚点打印窗口供人工读数（2026-09-01 AWS 分部专题固化，AMZN 四份 10-K 实测）
- **港股十年序列抽取**: `python3 scripts/annual_series_extract.py <hk代码> --dir <年报TXT根目录> [--start 2016 --end 2025]`——年报 CFI 逐份抽 capex（购置物业设备＋购置无形资产两行合计）、capex/收入、FCF 率、净现比十年表＋均值，供 3.1/3.2/3.5 与章末滑表取数（1031 腾讯案固化，10/10 与手算对表一致）；A 股走 `annual_cf_extract.py <bundle.json> --dir <年报TXT目录>`
- **估值数字一律现算，禁沿用旧稿散数**: 重生成 / 重估类任务，三情景、买入区间、价格尺、隐含增速必须当次重跑 dcf_scenario.py 与 implied_growth_revalue.py——旧稿经多轮迭代后常残留两套口径并存（腾讯重生成案：同一压力区间 [307,375] 与 [271,325] 同时在稿、470 与 472 并现），逐段拼贴进新版必自相矛盾；先跑出一套自洽数，再对照旧稿查差异解释

## 五、临时文件纪律（三步闭环）

分析过程中辅助脚本先写 `$INVEST_TMP/scratch/`（平台临时目录，见 `../invest-shared/archiving.md` §〇 与 `local-orchestration.md` §二），收尾时按「通用性」归类——参数化后通用的固化为 scripts/，被计算器覆盖的废弃，一次性的删除。**开工前预判：凡第二次会用的取数/校验，第一遍就写成 scripts/ 正版脚本直接跑，禁先临时探针再等收尾固化（临时脚本既触发授权打断老板、又必然重复劳动，1031 老板点名）。****纪律三步闭环（茅台案后补，光说『收尾归类』连续两案失控——苹果 24 个、茅台 18 个）**：

1. 收尾时强制 `ls $INVEST_TMP/scratch/<case>_*.py` 盘点并逐个标「固化/废弃/删除」向用户汇报；**子代理写进 `<agent>/invest/` 的长证据库 md 同在盘点范围**——那类文件是报告的证据背书，随正式报告一并迁入 vault（如 reports/{公司}/ 定性证据库），`<agent>/` 闲置 >72h 会被引擎 rmtree 吃掉，实体页导航里链了临时路径等于链了个死链接
2. 固化脚本必须先回归验证（与当次报告手算数字对表一致才可 commit，茅台案 financials_extract 9/9 字段对表通过后才固化）
3. 固化后在 SKILL.md 对应步骤**接线**写出调用命令——没接线的脚本下次照样被重写

另：macOS 上「内存文件系统」实测无收益（RAM disk 写入反比 APFS /tmp 慢 2-3 倍），临时文件加速勿再走 RAM disk 路线。

### 固化脚本的公司无关性硬约束（1031 老板问「换个企业怎么办」后立规）

`scripts/` 下的工具是类级工具，不是某家公司的专用件。三条铁律：

1. **零公司硬编码**：禁 `CODE_SHORT={"hk00700":…}` 这类映射表、禁把代码前缀拼进文件名（`f"00700_{short}_{y}_an.txt"`）——直接 `base.glob(f"*_{y}_an.txt")` 按模式定位；公司名只允许出现在 docstring 的用法示例与实测记录里，不许进逻辑。
2. **字段措辞用变体集，不按首家年报写死**：港股年报是各家用词自由的繁体译本，同一科目写法不同——净利「應佔盈利 / 應佔年內溢利 / ╱（虧損）」、PP&E「設備及器材 / 廠房及設備」；正则用可选组覆盖（`(?:年內)?`、`(?:本公司)?`、`(│|╱)…`），缺失行降级而不是弃整年（如无形资产购置行不单列时按 0 计并输出注明）。
3. **换公司必做首跑目检，不得直接采信**：拿第二家公司的年报跑一遍，逐年核三个数——①OCF 是否被年份数字污染（老年报版式会把「2020」当金额）②亏损年负数括号是否被剥成正数（净现比会跟着失真）③收入/利润是否取到当年列（各年摘要列序不统一）。数字不合理先修模式再采信；首次用新公司时“跑得出数”≠“数对”。

组件生成器同此纪律：价格带、图表等结构件全部走脚本（`templates/charts/`；价格带生成器属作者本机，见 `local-orchestration.md` §三），报告脚本只传入数据参数。

## 六、test-prompts.json 说明

`test-prompts.json` 是本 skill 的回归验证场景集（含 FCF 口径 / 港股 / 烟蒂 / 查库闸门四场景）——仅在优化本 skill 或验证改动时对照执行，日常 3R 分析无需读取。

## 七、归档防坑（作者本机）

归档命令与坑（`report --file /dev/null` 会真的生成空快照文件等）见 `local-orchestration.md` §四；归档细则唯一权威版 `../invest-shared/archiving.md`。

## 七、wiki.py 归档防坑

`report --file /dev/null` 会真的生成空快照文件（2026-08-28 分众案实测）——正式内容写好后多出的空文件要删掉；直接 `--file $INVEST_TMP/scratch/report.md` 一次到位（路径按平台解析，见 shared/paths.py）。
