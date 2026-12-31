---
name: heavy-asset-g3
description: G3 三分式估值插件（MAX(AV,EPV)+NFA+GV）。重资产/强周期/公用事业/烟蒂股触发；轻资产提价/缩表返还主线仅跑 DCF+Reverse DCF。
---

# G3 三分式估值插件（`scripts/g3_valuation.py`）

- **触发**：① 重资产制造/周期/公用事业；② 烟蒂股/清算底座（配 `adapters/cigar-butt.md`）；③ DCF 存在高资本消耗盲区。轻资产高提价/缩表主线不默认触发；若加跑且 `G3 < 中性 DCF × 80%`，维持 DCF 区间，正文仅附一句「G3 极端防守底座 = X（轻资产盲区）」，明细入附录。
- **公式**：`V = MAX(AV, EPV) + NFA + GV`；`AV = 归母权益 − 商誉 − NFA`；`EPV = E₀ / WACC`；`NFA = 净现金 + 上市投资公允×0.9 + 非上市账面×0.6`；`GV = EPV × ((ROC − g)/(ROC × (1 − g/WACC)) − 1)`（`ROC ≤ WACC` 则 `GV ≤ 0`）；`ROC = ΔEBIT / Δ全资本`（10Y+5Y 双窗）。
- **必传参数（缺项 exit 2，`--bundle` 须过 `validate_market.py`）**：`--market cn|hk`、`--equity-parent`、`--goodwill`、`--cash-net`（持续经营净现金 `泛现金 − 有息负债 − max(0, 流动负债 − 短期借款)`，为负传 0，见 `../invest-shared/valuation-params.md` §5）、`--inv-listed-fv`、`--inv-unlisted-bv`、`--tax-rate`（`0–1`）；可选 `--e0-mode auto|recent|median`、`--wacc`（默认 A `0.08/0.09/0.10`、港 `0.08/0.085/0.09`）、`--g 0.03`、`--shares`（亿股）、`--price`（行情本币）。
- **港股币种铁律**：禁拿港元折算序列当 RMB 绝对值（仅算 ROC）；绝对值人工传 RMB 亿，必传 `--e0-pre` 与 `--fx-to-cny`（`1 HKD = x CNY`，误传 `>1` exit 2），输出先算 RMB 再 `÷ fx` 得 HKD 每股。
- **解读与回归**：输出含 E₀/ROC、明细、敏感性矩阵、隐含 g 与参数追溯；负安全边际≠卖出、5 年 ROC<WACC 说明边际稀释。回归锚：腾讯 WACC 8.5% 主档 488 HKD；茅台 WACC 9% 主档 990 元（见 `tests/test_g3_valuation.py`）。
