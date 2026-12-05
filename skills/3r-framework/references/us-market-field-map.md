# 美股（US）市场数据实操笔记 —— 苹果 AAPL 首跑（2026-08-28）

> **2026-12-01 数据解耦**：本文是**生产者侧**的原文取数 / 字段笔记（备包知识），业务 skill 不再含取数命令；备包时的口径要点已提炼进 `../data-requirements.md` §四，业务侧读包按其核对。文中结构化源字段名对应的标准名见 `../invest-shared/standard-fields.json`。

腾讯/分众之后的第三个市场首跑。美股与 A/H 的差异集中在：财年口径、字段结构、数据源、股本拆股。

## 一、westock 美股字段结构（与 A/H 不同）

- `financials usAAPL` 返回 **list 结构**（A/H 信封 data 是三段 dict 键=报告期；美股 income/balance/cashflow 都是 list of rows）
- 字段全带 `_Q` 后缀：`NetIncome_Q`/`GrossMargin_Q`/`CFO_Q`/`Capex_Q`/`FreeCF_Q`/`BasicEPS_Q` 等（engine.py `_FIN_KEYS` 已收录）
- **只有近 ~7 年**（2019 起），坑位#8；比 A 股的 2000 年起短得多

## 二、10 年窗取数：SEC XBRL companyfacts（美股唯一可靠深历史源）

```
curl --noproxy '*' "https://data.sec.gov/api/xbrl/companyfacts/CIK{10位}.json" \
  -H "User-Agent: research-client contact@example.com"   # ≈3MB，含全部历史申报
```

- 只取 `form == "10-K"` 且 duration 350–380 天的行 = 年报口径；`fy/fp` 字段不可靠，用 `end` 年份当财年标签
- 可靠 tag（苹果全验证）：营收 `RevenueFromContractWithCustomerExcludingAssessedTax`（旧年份兜底 `SalesRevenueNet`）、净利 `NetIncomeLoss`、CFO `NetCashProvidedByUsedInOperatingActivities`、CapEx `PaymentsToAcquirePropertyPlantAndEquipment`、权益 `StockholdersEquity`（instant 点）、分红 `PaymentsOfDividendsCommonStock`、回购 `PaymentsForRepurchaseOfCommonStock`、毛利率 `GrossProfit`
- 同 tag 同年多份申报（原 filing + 后续年份的对比列重述）→ **取 filed 最新的值**（含追溯调整），冲突 >5% 打印警告

## 三、拆股口径（苹果案踩过的坑）

- `WeightedAverageNumberOfSharesOutstandingBasic`：**filed < 拆股日（2020-08-31, 4:1）的申报是拆股前老股数**；filed ≥ 拆股日且 fy≥2018 的已重述为拆后
- 正确做法：每财年取 filed 最新值 + `filed < SPLIT_DATE 则 ×4`
- 错误做法（会算出 2.8x 的假 PE）：全表统一 ×4 或全不乘——FY2015-17 的「最新 filed」是拆股前的，FY2018+ 已是拆后，**必须按 filed 日期逐条判断**
- 苹果拆股史：2020-08-31 4:1（本次涉及）、1987/2000/2005 各 2:1（更早公司做深历史时注意）

## 四、PE 分位/市值端

- 财年末价：kline `--start/--end` 取财年止日（苹果 9 月末）附近交易日 `bars[0].last`
- EPS 用 XBRL 净利/基本股本（拆后口径对齐 kline 拆后价）；财年未完的年份用现价[推算]标推算
- 期初市值 = 期初拆后股本 × 期初拆后价；两端口径必须一致否则 MOIC 差 4 倍

## 五、 filings 域（sec_edgar provider 已固化）

- `filings AAPL --name Apple [--year FY]` 走 sec_edgar provider：submissions JSON → Archives 直链，HTML+html2text TXT 落 `ir-materials/usAAPL/`
- curl 必须 `--noproxy '*'`（本机代理 截断 sec.gov 大响应，HTTP/2 流 917KB 中断）+ UA 头
- 完整性校验：>100KB 且 `</html>` 结尾才入库
- 分部营收（iPhone/Mac/iPad/Wearables/Services 三年对照表）在 10-K TXT 的 "Products and Services Performance" 节，search_files 直查

## 六、财报原文检索词族（美股英文本）

- 风险/诉讼：`Department of Justice|DOJ`、`Digital Markets Act|DMA`、`antitrust`、`monopolization`
- 股东回报：`repurchase program`、`capital return program`（MD&A 节，含计划金额+已用进度）
- 认错记录：美式 10-K 无认错文化（`mistake|disappoint` 零命中是常态，不判❌，标「待股东会记录核实」）

## 六A、HTML→TXT 检索注意（html2text 输出）

- 表格被拆散成 `| $| 209,586 |` 竖线碎片，正则提取数字不可靠——**分部数字直接读 "Products and Services Performance" 节上下文**，或对 HTML 原文用 XBRL 结构化数据交叉验证
- iXBRL 头部有大量 `ix:nonNumeric` 元数据行污染 grep（`false2025FY0000320193...` 连体字符串），检索词族命中这些行时向后多看几行找正文
- python 解析一律 write_file $INVEST_TMP/scratch/*.py 再跑（零审批纪律），解析目标常是「行级上下文」而非单行匹配

## 七、ROE 与股东回报口径（2026-08-28 老板三轮演进定稿，v2.4.1）

苹果案实算（可作其他高回购公司的对照锚点）：

| 口径 | 苹果值 | 答的问题 |
|---|---|---|
| 账面 ROE | 均值 110%，FY25 152% | 股东剩余资本的回报——回购分红的自然结果、好结果，>100% 非失真 |
| 经营 ROE（模拟全部留存） | 均值 21%，30%→15% 递减 | 排除回购效应后生意本身的盈利能力 |
| 股东总账 MOIC | 9.38x / 年化 22.7% | 股东真实体验：期初市值一次投入，总财富=期末市值+全部分红+回购 |

- **回购=分红落袋给股东，不假设股东再投入**——投不投是股东自己的决定，与管理层无关（v3 再投入假设被老板否定）
- 两个「不要」：不要用模拟分母修正账面 ROE（升高是奖励不是噪音）；不要把落袋的回购款算成股东追加投入（那会得出 3.7x 的假低 MOIC）
- 经营 ROE 递减（30%→15%）正是管理层持续返还而非留存的价值最大化证据——与 People 第六维闭环

## 八、反哺状态（2026-08-28 固化）

**已固化脚本**（scripts/）：
- `us_financials.py <TICKER>` — XBRL companyfacts → 年表 JSON（`$INVEST_TMP/us_financials_<TICKER>.json`），拆股按 filed 自动修正（内置 AAPL 拆股表，其他公司 `--splits`），CIK 自动查询，companyfacts 按 ticker 缓存到生产侧配置的缓存目录（位置由配置给出，不写死）
- `filings_grep.py <TXT> <词族>...` — 10-K TXT 正则上下文提取（合并原 mda/legal/google 三个临时脚本）
- `archive_fingerprint.py <目录> --ticker TICKER [--fix]` — 存档年份指纹体检+自动纠错（坑位#15 的 CLI 化；A/H 年报用 `--rev-pairs` 手工指纹）

**计算器美股分支**：gold_content 增 `--xbrl-file` 消费 us_financials 年表（待接）；未接前美股 3R 流程 = us_financials 产年表 → 手工核算（口径见本文件 §七）。临时脚本纪律：`/tmp/aapl_*.py` 系列已全部归类处置（12 个一次性删除候选、5 个被计算器覆盖、3 个固化为上述脚本）。

## 九、临时文件与内存文件系统（2026-08-28 老板两项任务实测结论）

1. **辅助计算脚本落地纪律**：分析过程先写 /tmp 快跑；收尾按通用性归类——参数化后通用的固化进 scripts/（本轮 3 个）、被计算器覆盖的废弃、一次性的删除。固化时把苹果专用硬编码参数化（TICKER/--splits/--window），并写入 SKILL.md 正文接线（仅进 linked_files 不会被未来会话发现）
2. **macOS 内存文件系统无收益（实测数据，勿重试）**：RAM disk（hdiutil ram://）写入 2KB 小文件 93μs / 3MB 大文件 1201μs，**比 APFS /tmp（38μs / 1061μs）还慢**。原因：macOS 无原生 tmpfs（hdiutil 走用户态镜像驱动），而 APFS 写缓存本身已内存化、临时小文件大概率根本不落盘。Linux（有 /dev/shm tmpfs）另议。若需「轮换+TTL 清理」语义，用目录管理器（FIFO 轮换 + 超龄清理）在普通 /tmp 子目录实现即可，不必追求内存介质
