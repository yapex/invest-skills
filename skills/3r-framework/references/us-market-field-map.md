# 美股（US）市场备包与字段笔记

> 读包契约见 `data-requirements.md`，标准字段名见 `../invest-shared/standard-fields.json`。

## 1. SEC XBRL 10 年口径与拆股修正（坑点 23 / 36）

- 第三方接口通常仅覆 ~7 年，10 年序列须走 SEC XBRL `companyfacts` JSON：仅筛 `form == "10-K"` 且 duration `350–380` 天行，按 `end` 日落 `FY{YYYY}`，同年多份申报取 `filed` 最新值（差 `>5%` 告警）。
- 常用 Tag：`RevenueFromContractWithCustomerExcludingAssessedTax`（旧期 `SalesRevenueNet`）、`NetIncomeLoss`、`NetCashProvidedByUsedInOperatingActivities`、`PaymentsToAcquirePropertyPlantAndEquipment`、`StockholdersEquity`、`PaymentsOfDividendsCommonStock`、`PaymentsForRepurchaseOfCommonStock`、`GrossProfit`。
- **SBC 防双扣**：US GAAP 归母净利（`parent_net_profit`）已扣除股权激励费用（SBC），DCF 基数取归母净利时切勿重复扣除；仅在用 `OCF − CapEx` 作基数时须扣除 SBC。
- **拆股逐条修正**：拆股前后同表并存未重述旧列与已重述对比列，**禁全表统一乘除**——仅 `filed < split_date` 的记录乘拆股系数，并与拆股调整后的 `market_series.close` 对齐。

## 2. 10-K 原文检索注意

- **分部营收**不在标准 XBRL 表，回 10-K TXT 查分部业绩节正文（跳过 `<ix:header>`/`ix:nonNumeric` 头部元数据，勿强正则抓碎竖线表）。
- 常用词族：诉讼监管 `Department of Justice|DOJ|Digital Markets Act|antitrust|monopolization`；资本回报 `repurchase program|capital return program`；认错词族 `mistake|disappoint` 零命中属法务常态，标「待股东会核实」不判 ❌。

## 3. 高回购缩表企业双口径与 MOIC 公式

- **账面 ROE**：`归母净利 ÷ 账面归母权益`（缩表后 `>100%` 属真实资本效率红利，非噪音）；
- **经营 ROE（模拟全部留存）**：将历史分红回购加回分母，验证生意自身再投资回报是否递减；
- **股东总账 MOIC**：`(期末市值 + 累计分红 + 累计回购) ÷ 期初市值`（回购视同落袋现金，不假设再投入，期初市值按期初股本 × 期初价计算）。
