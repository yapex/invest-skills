# 日股 3R 取数配方（未覆盖市场备包指南）

> **2026-12-01 解耦**：通用接口会把日本股票解析为美国 ADR（USD 折算、仅约 7 年），不可直接喂 3R；需按本配方用官方「决算短信」自备原币十年包（`data-requirements.md` §4）。

## 1. 一手源与提取流程

- **财报主表**：每年官网发布「決算短信 / Consolidated Financial Highlights」PDF（单份含当年+上年两列 BS/PL/CF/股本），取间隔 2 年的 5–6 份覆盖 10 年；同步下载官方多年 `Historical Data` XLS 作营收/毛利/营业利润/归母净利零差异交叉校验。
- **提取步骤**：`pdftotext -layout` 转文本 → 按报表标题切段，每行取**最后一列（当年数）**；必须提取 CFO 与 CapEx（「购置有形及无形资产」，CF 负流出取绝对值）、分红与回购付现。

## 2. 正则提取五坑

1. **目录误匹配**：报表标题在目录页先出现导致空表，必须匹配**最后一次**出现且锚定整行 `^[ \t]*Consolidated Balance Sheets\s*$`。
2. **`^\s*` 吞换行**：`re.MULTILINE` 下 `\s` 含 `\n`，行首空白一律用 `^[ \t]*`。
3. **跨年术语演变**：兼容 `Operating (?:profit|income)` 与 `(?:Cash )?[Dd]ividends paid`。
4. **百万日元四舍五入容差**：`营收 − 销售成本` 与毛利容差设 `≤ 2`，勿用 `< 1` 误报。
5. **股本禁从 BPS 反推**：BPS 分母不含或混用 AOCI/少数股东会偏 ~11%；必须直接取「`Outstanding shares (including treasury) − Number of treasury shares`」。

## 3. 行情序列与交付口径

- **股价**：从 Yahoo Finance（`<code>.T/history/`）按 `YYYY-MM` 取每月最后交易日拆股调整 `Close` 拼 `market_series.close`（stooq/kabutan 常有挑战或 403）；总回报才看 `Adj Close`。
- **交付声明**：报告明确注明一手来自「决算短信 PDF + Historical Data XLS 交叉零差」，股价为拆股调整、分红未调整；ADR 数据只可作旁证不入主表。
