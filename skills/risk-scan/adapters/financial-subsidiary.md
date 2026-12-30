# 插件：含财务子公司集团的现金流还原（adapters/financial-subsidiary）

> **触发时机**：合并资产负债表含「吸收存款及同业存放」「拆出资金」「买入返售金融资产」「发放贷款和垫款」时强制加载。财务公司存款/央行准备金记入合并经营 CF 会大幅扭曲表观 OCF，必须先通过 `calculators/calc_fin_sub_ocf.py`（或 `calculators/run_bundle.py <bundle.json> --fin-sub-file <四科目.json>`）还原主业 OCF，再判净现比、核心利润获现率与偿债现金流覆盖。

## 四科目还原公式（流入侧减、流出侧加）

| 科目 | 侧别 | 公式 |
|---|---|---|
| 客户存款和同业存放款项净增加额（`customer_deposits_net`） | 流入侧 | `OCF_adj = OCF − 该项` |
| 客户贷款及垫款净增加额（`customer_loans_net`） | 流出侧 | `OCF_adj = OCF + 该项` |
| 存放中央银行和同业款项净增加额（`central_bank_deposits_net`） | 流出侧 | `OCF_adj = OCF + 该项` |
| 拆出资金净增加额（`interbank_lending_net`） | 流出侧 | `OCF_adj = OCF + 该项` |

### `--fin-sub-file` JSON 示例（默认单位 `yi`=亿元；无发生额填 `0.0`，禁填 `null`）

```json
{
  "unit": "yi",
  "FY2025": {"customer_deposits_net": 12.3, "customer_loans_net": -4.5, "central_bank_deposits_net": 6.7, "interbank_lending_net": 0.0}
}
```

## 执行纪律

1. 先还原再判净现比/获现率/偿债覆盖，报告并列表观值与还原值并注明剔除四项。
2. 还原后须重算归因，禁把 OCF 低点惯性推给金融板块（掩盖真实回款变慢）。
3. 销售收现比（收现额 ÷ `operating_revenue`，A 股基准 1.13）不受金融摆布，作主业回款兜底；H1 常态低于 1.13 勿单季误判。
4. 财务公司利息在「营业总收入」不在「营业收入」，毛利率/费用率/收现比分母统一用 `operating_revenue`。
