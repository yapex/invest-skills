# 第一段：核心数据展示

> 现行表达见 `references/output-format.md` §6.1；本文件仅作字段与公式参考。

## 所需字段与公式

- **来源**：`bundle.json` 十年标准序列（`data-requirements.md`）。
- **字段**：`total_revenue` / `operating_revenue`（A 股比率分母）、`net_profit`、`gross_profit`、`operating_profit`、`total_assets`、`total_equity`、`total_liabilities`、`operating_cash_flow`、`cash_and_equivalents`、`interest_bearing_debt`、`parent_net_profit`、`parent_equity`。
- **公式**：毛利率 `(revenue − operating_cost) / revenue`（若直接给 `gross_profit` 则 `gross_profit / revenue`）；净利率 `net_profit / revenue`；资产负债率 `total_liabilities / total_assets`；净现比 `operating_cash_flow / net_profit`；ROE `parent_net_profit / parent_equity`。

## 数据检查

- 核验年限完整性、缺失标注（`issues` 原样保留，禁填 0）、资产负债平衡（`total_assets ≈ total_liabilities + total_equity`）及利润与现金流同向性。
