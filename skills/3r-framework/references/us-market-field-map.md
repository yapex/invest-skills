# 美股（US）市场备包与实操字段笔记

> **2026-12-01 解耦**：本文件归备包侧参考；业务读包契约见 `data-requirements.md`，标准字段名见 `../invest-shared/standard-fields.json`。

## 1. 十年深历史与 SEC XBRL 口径

- 第三方结构化接口美股通常仅覆近 ~7 年（约 2019 起）；**10 年序列必须走 SEC XBRL `companyfacts` JSON**：
  - 仅筛选 `form == "10-K"` 且 duration 350–380 天的年度行；`fy/fp` 常不可靠，按 `end` 日期落 `FY{YYYY}`；
  - 同年多份申报（含后年重述对比列）取 `filed` 最新值，差异 >5% 打警告；
  - 常用 XBRL Tag：`RevenueFromContractWithCustomerExcludingAssessedTax`（旧期 `SalesRevenueNet`）、`NetIncomeLoss`、`NetCashProvidedByUsedInOperatingActivities`、`PaymentsToAcquirePropertyPlantAndEquipment`、`StockholdersEquity`、`PaymentsOfDividendsCommonStock`、`PaymentsForRepurchaseOfCommonStock`、`GrossProfit`。
- 拉取 SEC 原文须避开中断代理（如 `--noproxy '*'` + 合规 User-Agent），HTML/TXT 需校验完整闭合（`>100KB` 且含 `</html>`）。

## 2. 拆股与股本修正（坑点 23 / 36）

- `WeightedAverageNumberOfSharesOutstandingBasic` 等历史申报在拆股日（如苹果 `2020-08-31` 4:1）前 `filed` 的数据仍为拆前老股数，而同表拆后 `filed` 的对比列已重述。
- **禁全表统一乘除**！必须按每条申报 `filed` 日期逐条判断：`filed < split_date` 才乘拆股系数；与 `market_series.close`（拆后前复权/拆股调整）对齐，否则市值与 MOIC 错 4 倍。

## 3. 10-K 原文检索与 HTML 碎表注意

- **分部营收**不在 companyfacts 标准表，回 10-K TXT 查 `Products and Services Performance` 节上下文（勿对 html2text 竖线表强行正则抓数字）；遇到 `ix:nonNumeric` iXBRL 头部元数据连体串时向后跳过找正文。
- **美股检索词族**：诉讼监管 `Department of Justice|DOJ|Digital Markets Act|antitrust|monopolization`；资本回报 `repurchase program|capital return program`；认错词族 `mistake|disappoint` 10-K 零命中属文化常态，标「待股东会核实」不判 ❌。

## 4. 高回购企业 ROE 双口径与股东总账（苹果实测锚）

| 口径 | 苹果实测值 | 回答的问题 |
|---|---|---|
| **账面 ROE** | 均值 110%（FY25 152%） | 缩表返还后的股东剩余资本回报，>100% 是好结果非噪音 |
| **经营 ROE（模拟全部留存）** | 均值 21%（30%→15%） | 剥离回购分红后，生意自身再投资回报是否在递减 |
| **股东总账 MOIC** | 9.38x（年化 22.7%） | `(期末市值 + 累计分红 + 累计回购) ÷ 期初市值`（回购视同落袋现金，不假设再投入） |

- 切忌把落袋回购算成股东追加投入，也切忌用模拟分母抹杀管理层返还现金的账面 ROE 红利。
