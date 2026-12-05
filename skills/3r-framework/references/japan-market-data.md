# 日股 3R 取数配方（pipeline 未覆盖市场）

> **2026-12-01 数据解耦**：本文是**生产者侧**的原文取数 / 字段笔记（备包知识），业务 skill 不再含取数命令；备包时的口径要点已提炼进 `../data-requirements.md` §四，业务侧读包按其核对。文中结构化源字段名对应的标准名见 `../invest-shared/standard-fields.json`。

适用：日本上市公司（如 7974.T）。data-pipeline 的 financials 会把日本 ticker 解析成美国 ADR（`usNTDOY`，USD 折算、季频、约 7 年），既不是原币种也不够 10 年 → 不能直接喂 3R。triage 对 `7974` 会报「未能解析出最新财报期」。

## 一手源：官方决算短信 PDF（首选）

日本公司每年发布「決算短信 / Consolidated Financial Highlights」，**一份含当年+上年两列完整三表**（BS / PL / 权益变动 / CF）、每股数据、发行股数与库存股。取相邻年份的 5–6 份即可覆盖 10 年。

任天堂实例（URL 规律可直接复用）：

- 年报库页按财年筛选：`https://www.nintendo.co.jp/ir/en/library/earnings/index.html?year=<FY>`
- PDF：`https://www.nintendo.co.jp/ir/pdf/<FY>/<YYMMDD>e.pdf`（如 FY2026 → `2026/260508e.pdf`）。
- 十年损益表 XLS：`https://www.nintendo.co.jp/ir/finance/historical_data/xls/consolidated_pl_e2603.xls`
- 分地区销售 XLS：`.../consolidated_sales_e2603.xlsx`
- 下载用 `curl -sSL -A '<UA>' --compressed`（直连可达，无需代理）。

## 提取流程

1. `pdftotext -layout <pdf> <txt>`（每份 6–8 万字符）。
2. 按标题切段：BS → PL → 综合收益 → 权益变动 → CF → 附注。每个文件取**本期列 = 行内最后一个数值**（两列：上年、当年）。
3. 必抽字段：营收、销售成本、毛利、SG&A、营业利润、归母净利、总资产、净资产、股本/资本公积/留存收益/库存股、OCF、CapEx（「购置有形及无形资产」）、折旧、分红付现、回购付现、每股 BPS/EPS、平均股数。
4. 交叉校验：同一公司官方「Historical Data」多年损益表 XLS 独立比对营收/毛利/营业利润/归母净利。任天堂实测 11 年 × 4 项 = 44 项，差异全 0 才采信。

## 提取坑（每条都实际咬过）

- **目录页也会出现报表标题**：`re.search` 第一次命中目录，切出的段落是空的（全 0 表）→ 取**最后一次**匹配，且锚点用整行标题 `^Consolidated Balance Sheets\s*$`（附注里的 `(Consolidated balance sheets information)` 就不会误中）。
- **`^\s*` 在 `re.MULTILINE` 下会跨行吞换行**：`\s` 包含 `\n`，`m.start()` 落在上一行尾，截取行变空。一律写 `^[ \t]*`。
- **早年措辞不同**：`Operating income`（老）vs `Operating profit`（新）；`Cash dividends paid`（老）vs `Dividends paid`（新）。正则写成 `Operating (?:profit|income)`、`(?:Cash )?[Dd]ividends paid`。
- **毛利勾稽不是严格相等**：百万日元四舍五入，`营收 − 销售成本` 与毛利可差 1–2，阈值用 `≤2`，不要用 `<1` 误判成提取错。
- **股数不能从 BPS 反推**：BPS 分母是「含其他综合收益的归母权益」，用 Total net assets（含少数股东）或 Total shareholders' equity（不含 AOCI）反推会差约 11%，市值/PE/DCF 每股全线错。直接取决算短信「Outstanding shares (including treasury)」−「Number of treasury shares」。任天堂 FY2026：1,287,260,000 − 134,431,295 = 1,152,828,705 股。
- **CapEx 在 CF 里是负数**（现金流出），提取后取绝对值再算比率。

## 股价（pipeline 无日股行情）

Yahoo Finance 可用，浏览器通道抓：

```
https://finance.yahoo.com/quote/7974.T/history/?period1=<unix>&period2=<unix>&interval=1mo
```

- `interval=1mo` 可能被忽略、返回日频（实测 ~2,600 行）→ 在页面 JS 里按 `YYYY-MM` 聚合，每月保留最后一个交易日。
- `Close` 是**拆股调整、分红未调整**，与拆股调整后的股数配套，可直接算历史市值；要总回报才用 `Adj Close`。
- 当前价再取一次 quote 页/最近一日收盘核对。stooq / kabutan 在浏览器里分别遇到 JS 挑战与 403，不要在它们上面耗时间（能通不代表通，优先 Yahoo）。

## 交付口径

- 报告数据声明写明：一手=决算短信 PDF（份数+财年区间）+ Historical Data XLS 交叉校验；股价=Yahoo Finance（拆股调整、分红未调整）。
- ADR 数据只作旁证，不进判卷：币种、股数比例、披露频率三处都与本股不同。
