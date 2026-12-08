# 第六段：时间序列分析

> 现行表达见 `references/output-format.md` §6.1；追踪 10 年连续趋势信号（最新年份倒序置顶）。

## 字段与公式

- **字段**：`total_revenue`/`operating_revenue`、`net_profit`、`gross_profit`、`operating_cash_flow`、`inventory`、`accounts_receivable`、`parent_net_profit`、`parent_equity`。
- **指标**：营收/净利同比增速 `(X_t − X_{t-1}) / X_{t-1}`、毛利率、ROE、现金流/净利润、存货与应收增速。

## 连续异常判定规则

- **连续年数档位**：0–1 年 = 正常波动（通过）｜2 年 = 警告（关注）｜≥3 年 = 红灯（不合格）。
- **典型危险信号**：现金流/净利 <1 连续 3 年；存货或应收增速 > 营收增速连续 5 年；ROE <10% 连续 3 年；毛利率持续下降 >3 年。
- **典型健康信号**：10 年现金流/净利 >1、营收 CAGR >10%、ROE >15%、毛利率稳定或上升。
