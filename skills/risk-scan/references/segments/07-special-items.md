# 第七段：特殊项目分析

> 现行表达见 `references/output-format.md` §6.1。

## 字段与公式

- **数据包字段**：`dividends_paid`、`buyback_paid`、`net_profit`、`capital_expenditure`、`operating_revenue`/`total_revenue`、`goodwill`。
- **原件人工核查项**：审计意见、减值拨备明细（商誉/存货减值）、关联交易占比、CFO 更换次数、主营业务变更次数、重大诉讼、资产抵押。
- **公式**：股东回报率 `(dividends_paid + buyback_paid) / net_profit`；分红率 `dividends_paid / net_profit`；资本开支占比 `capital_expenditure / revenue`（>10% 需关注投向）。

## 直接排除项与红线

| 检查项 | 排除阈值 |
|---|---|
| 审计意见 | 非标准无保留（需手动查阅年报） |
| CFO 更换 / 主营变更 | 5 年更换 >3 次 / 重大变更 >2 次 |
| 关联交易 / 资产抵押 | 关联交易 >30% 营收 / 资产抵押 >20% 总资产（警戒线） |
| 重大诉讼 | 重大不利判决 |
