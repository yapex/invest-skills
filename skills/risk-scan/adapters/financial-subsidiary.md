# 财务子公司现金流还原（adapters/financial-subsidiary.md）

> 触发：合并表含「吸收存款及同业存放/拆出资金/买入返售/发放贷款和垫款」。先跑 `calculators/calc_fin_sub_ocf.py`（或 `calculators/run_bundle.py <bundle.json> --fin-sub-file <四科目.json>`）还原主业 OCF，再判净现比/获现率/偿债覆盖。

- **四科目公式**：`OCF_adj = OCF − customer_deposits_net + customer_loans_net + central_bank_deposits_net + interbank_lending_net`
- **JSON 示例**（默认 `unit: "yi"` 亿元；真零填 `0.0`，禁填 `null`）：`{"unit":"yi","FY2025":{"customer_deposits_net":12.3,"customer_loans_net":-4.5,"central_bank_deposits_net":6.7,"interbank_lending_net":0.0}}`
- **纪律**：并列表观与还原值（禁将 OCF 低点惯性推给金融板块）；收现比（÷ `operating_revenue`，A 股基准 1.13；H1 常态偏低）作回款兜底；毛/费/收现分母统一用 `operating_revenue`（不含财务公司利息）。
