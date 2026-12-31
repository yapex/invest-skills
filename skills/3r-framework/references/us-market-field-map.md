# 美股（US）市场备包与字段笔记

> 读包契约见 `data-requirements.md`，标准字段见 `../invest-shared/standard-fields.json`。

- **SEC XBRL 10 年与拆股（坑点 23/36）**：10 年序列走 `companyfacts`（仅 `10-K` 且 duration `350–380` 天，按 `end` 落 `FY{YYYY}`，同年取最新 `filed`，差 `>5%` 告警）；常用 Tag：`RevenueFromContractWithCustomerExcludingAssessedTax`/`SalesRevenueNet`、`NetIncomeLoss`、`NetCashProvidedByUsedInOperatingActivities`、`PaymentsToAcquirePropertyPlantAndEquipment`、`StockholdersEquity`、`PaymentsOfDividendsCommonStock`、`PaymentsForRepurchaseOfCommonStock`、`GrossProfit`。拆股仅对 `filed < split_date` 乘系数，禁全表统一乘除。
- **SBC 防双扣**：US GAAP `parent_net_profit` 已扣 SBC，作 DCF 基数切勿重复扣；仅用 `OCF − CapEx` 作基数时才扣 SBC。
- **10-K 原文检索**：分部营收回 10-K TXT 正文（跳 `<ix:header>`/`<ix:nonNumeric>`）；诉讼词族 `DOJ|antitrust|monopolization|Digital Markets Act`，回报 `repurchase program|capital return program`；认错词族零命中属法务常态，标「待股东会核实」不判 ❌。
- **缩表双口径与 MOIC**：账面 ROE `>100%` 属真实返还红利非失真；经营 ROE 加回历史分红回购验内生回报；`MOIC = (期末市值 + 累计分红 + 累计回购) ÷ 期初市值`（期初按期初股本 × 期初价）。
