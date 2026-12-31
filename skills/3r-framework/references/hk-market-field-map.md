# 港股（HK）市场备包与 FCF 字段笔记

> 读包契约见 `data-requirements.md`，标准字段见 `../invest-shared/standard-fields.json`。

- **原币归位（坑点 41）**：内地在港上市常以 `CNY`/`USD` 为年报本位币、`HKD` 为行情币；绝对值与跨年计算一律按年报本位币入包，`close` 保持 `HKD`，`g3_valuation.py` 传 `--fx-to-cny`（`1 HKD = x CNY`）折算。
- **CapEx 两行合计与繁体行名（坑点 35）**：结构化源常漏无形资产（低估 10%–25%），`annual_series_extract.py` 抓繁体首列并跨年勾稽：`CFO`（`經營活動所得現金流量淨額`）；`CapEx`（`購買物業、設備及器材…` + `購買無形資產的付款`）；投资（`對聯營/合營公司的投資`、`業務合併`、`初始為期超過三個月的定期存款`）；分配（`向本公司股東支付股息`、`回購股份`核月度明細、`因行使購股權…`、`已收股息`）。
- **缺表/股本/命名**：缺现金表按「五年概要→MD&A→结构化」降级标源；股本查 `已發行股份總數為` 逐期更新（坑点 36）；文件按财年 `_{FY年}_an` 命名（坑点 22）。
- **CLI 速查**：`gold_content.py` / `dcf_scenario.py` 均传 `--fx <HKD→报表币种>`；`buyback_percentile.py` 流水 `amount` 用基本货币单位（元/港元）；`filings_grep.py`/`txt_table_windows.py` 必传繁体词族（`資本開支|預付款項|回購|非流動負債|股息`）。
