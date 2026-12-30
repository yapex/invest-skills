# 港股（HK）市场备包与 FCF 字段笔记

> 读包契约见 `data-requirements.md`，标准字段名见 `../invest-shared/standard-fields.json`。

## 1. 原币归位铁律（坑点 41）

在港上市内地公司常以 `CNY`/`USD` 为年报本位币、行情为 `HKD`。绝对值与跨年计算（FCF 滚存、G3 `E₀`、AV/NFA）一律按**年报本位币**入包，`close` 保持 `HKD`，`g3_valuation.py` 传 `--fx-to-cny`（`1 HKD = x CNY`）显式折算。

## 2. CapEx 两行合计与繁体行名词族（坑点 35）

结构化源常漏无形资产采购，使港股 CapEx 低估 **10%–25%**；`annual_series_extract.py` 抓取以下繁体行名首列当年数并与次年报对比列勾稽：

- `CFO`：`經營活動所得現金流量淨額`
- `CapEx`（两行之和）：`購買物業、設備及器材…的付款／預付款項` + `購買無形資產的付款`
- 投资与沉积：`對聯營公司的投資` / `對合營公司的投資` / `業務合併…付款` / `初始為期超過三個月的定期存款…`
- 分配与融资：`向本公司股東支付股息`（实付常回次年中报「股息」附注扣除代持）、`回購股份`（核「購置、出售或贖回上市證券」月度明细，口头计划仅入台账）、`因行使購股權而發行普通股的所得款項`、`已收股息`（CFI）。

## 3. 缺表降级、股本与命名

- PDF 转档缺现金表时按「**五年财务概要页 → MD&A 叙述段 → 结构化序列交叉核对**」降级并标来源；
- 股本回附注检索 `已發行股份總數為` 并标基准日，注销回购企业逐期更新（坑点 36）；
- 年报文件按所属财年 `_{FY年}_an` 命名，禁用披露年（坑点 22）。

## 4. 港股双币种与繁体检索速查

- `gold_content.py <bundle.json> --shares <总股本(股)> --fx <HKD→报表币种> --mv-base <起始年:市值亿>`
- `dcf_scenario.py <基数亿报表币种> --shares <亿股> --fx <HKD→报表币种> --price <现价HKD> --rf <10Y国债> --certainty normal --payout <总回报率>`
- `buyback_percentile.py <bundle.json> --buyback-file <流水.json>`（`amount` 须为**基本货币单位**元/港元，非百万或亿元）
- `filings_grep.py` / `txt_table_windows.py` 必传繁体词族（如 `資本開支|預付款項|回購|非流動負債|股息`）
