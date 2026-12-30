# 含财务子公司集团硬规则（adapters/financial-subsidiary.md）

> 触发：出现「吸收存款及同业存放」「存放央行和同业款项净增加额」「发放贷款及垫款」等类金融科目。

1. **分母锁死**：A 股一律用 `operating_revenue`（不含财务公司利息），严禁用 `total_revenue` 作毛利率/费用率/净现比/收现比分母。
2. **现金流滤镜**：合并 OCF 剧烈波动先查同业存放与拆出资金摆动，勿误判回款恶化；回款优先看收现比（`cash_from_sales ÷ operating_revenue`）并明示金融扰动。
3. **四科目还原**：`OCF_adj = OCF − 客户存款及同业存放净增 + 客户贷款垫款净增 + 存放央行同业净增 + 拆出资金净增`；可联动 `../risk-scan/calculators/calc_fin_sub_ocf.py`（见 `../risk-scan/adapters/financial-subsidiary.md`）。
