# 计算与核验规则（references/rules-numeric.md）

> **唯一公式真源**：`scripts/calc_verify.py`（底层拆分为 `_calc_core` / `_raw_inputs` / `_identities` / `_quality_checks` / `_rolling_window`）。契约见 `../invest-shared/data-bundle.md`，无包应急入口见 `references/raw_inputs.md`。成文直接消费 `--json` 输出，禁止心算或另写重复脚本。

## 7 条不可丢计算与口径硬边界

1. **收入分母唯一规则**：`cn` 优先 `operating_revenue` 回落 `total_revenue`（防含财务公司利息）；`hk`/`us` 优先 `total_revenue` 回落 `operating_revenue`。同比、单季与 TTM 三端沿用同一字段；全缺报缺禁填 0。
2. **CapEx 三口径隔离与 FCF**：`FCF = OCF − |CapEx|`，现金口径优先；仅港股 Q1/Q3 允许回退 `capital_expenditure_accrual` 并标「(计提口径)」，**严禁混入 H1/FY/TTM 现金流**；单季倒算两端不同口径置 `None`；计提、现金付款与预付款余额三口径永不相抵。
3. **核心利润三市场结构豁免**：`收入 − 成本 − 税附 − 费用侧 − 研发 − 利息费用`。费用侧二选一：`us` 只用 `sga_expense`（禁与 `sell`/`admin` 双扣），`cn`/`hk` 用 `sell_expense + admin_expense`。`us` 豁免税附与利息；`hk` 豁免税附，且研发并入 G&A 时留 `null` 不双扣；其余缺失报 N/A，禁拿 `operating_profit` 顶替。
4. **三层滚动引擎边界（1Q / 4Q TTM / 2Y-FY）**：纯半年报港股自动切 `semiannual`（H1 与 `H2 = FY − H1`）不强拆单季；`TTM = YTD + FY₋₁ − YTD_prev`（三端缺任一置 `None`）；TTM 比率一律按「TTM 分子 ÷ TTM 分母」重算（禁 4 季平均）；季报缺现金流表时严格隔离截面（TTM `ocf_to_core`/`ocf_to_parent` 置 `None`）；**`TTM vs FY₋₁` 含 1–3 季重叠，只标「较 `FY₋₁` 变动」，禁称同比增速**；DSO/DIO 周转天数用 TTM 营收/成本作分母。
5. **五条会计恒等式硬闸（任一 FAIL 即 `exit 1` 不出报告）**：

| # | 恒等式 | 容差 / 跳过条件 |
|---|---|---|
| ① | `revenue − operating_cost = gross_profit` | `max(0.5%×|右|, 1mn)`；缺或 `derived` 跳过 |
| ② | `parent_net_profit + minority_interest_income = net_profit` | `max(0.5%×|右|, 1mn)`；三项缺任一跳过 |
| ③ | `parent_net_profit ÷ basic_eps = weighted_avg_shares` | `1%×|右|`；缺或推算值（`derived: true`）跳过 |
| ④ | `Σ segments[期].revenue = total_revenue`（剔 `is_sub`） | `3%×|total_revenue|`；无分部跳过 |
| ⑤ | `OCF − |CapEx| = free_cash_flow` | `max(0.5%×|右|, 1mn)`；仅独立披露现金口径 |

6. **质量穿透与数据红线**：`calc_verify.py` 同步输出七档比率桥、归属切割（少数损益 vs 权益占比背离 `>10pct` 预警）、资产端转固监测（在建降 + 固资升）及 5 年每股自由现金流复利轨。`0.0` 须带出处或 `asserted_zero: true`；`null` 禁填 0；`actual` 永不混 `forecast`；一次性污染口径标「禁用」并注明 TTM 窗口内尚未滑出大项。
7. **机读与分部入口**：`python3 scripts/calc_verify.py <bundle|raw>.json --period <期> [--json]`；分部 YoY、增量贡献率与「总量减明星」剩余增速加 `--seg "名称:上期,本期;名称:上期,本期"`（数值单位：亿元，如 `1980.83`；年报验 Q4 单季分部可加 `--seg-scope sq`；`--json` 现输出 `segment_check`）。
