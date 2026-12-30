# 计算边界硬清单（references/rules-numeric.md）

> 唯一公式真源：`scripts/calc_verify.py`（契约见 `../invest-shared/data-bundle.md`，应急直提见 `references/raw_inputs.md`）；禁止心算或另写重复脚本。

1. **收入分母**：`cn` 优先 `operating_revenue`（防含财务子公司利息）；`hk`/`us` 优先 `total_revenue`。单季/同比/TTM 三端同字段。
2. **CapEx 三口径隔离**：`FCF = OCF − |CapEx|` 现金口径优先；仅港股 Q1/Q3 可回退 `capital_expenditure_accrual` 并标 `(计提口径)`，禁混入 H1/FY/TTM；计提、现金付款、预付款余额永不相抵。
3. **核心利润三市场豁免**：`收入 − 成本 − 税附 − 费用侧 − 研发 − 利息`；`us` 用 `sga_expense`（豁免税附/利息），`cn`/`hk` 用 `sell+admin`（`hk` 豁免税附，研发并入 G&A 留 `null` 不双扣）。禁拿 `operating_profit` 顶替。
4. **三层滚动与质量指标**：`TTM = YTD + FY₋₁ − YTD_prev`（缺任一置 `None`），比率一律重算（禁 4 季平均）；季报缺现金流隔离截面；**`TTM vs FY₋₁` 有重叠禁称同比**；留意毛销差（毛利率 − 销售费用率）、归属背离 `>10pct`、在建转固与 5 年每股 FCF 复利轨。
5. **五恒等式硬闸（任一 FAIL 即 `exit 1`）**：① 收入−成本=毛利；② 归母+少数=净利；③ 归母÷EPS=加权股本（非 `derived`）；④ 分部加总=总收入（±3%，剔 `is_sub`）；⑤ OCF−|CapEx|=FCF。`0.0` 须有出处，`null` 禁填 0；`actual` 不混 `forecast`。
6. **分部 CLI**：加 `--seg "名称:上期,本期;名称:上期,本期"`（亿元，年报验 Q4 单季加 `--seg-scope sq`）输出 `segment_check`（含「总量减明星」剩余增速）。
