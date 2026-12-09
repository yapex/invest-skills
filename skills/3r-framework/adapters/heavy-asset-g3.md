---
name: heavy-asset-g3
description: G3 三分式估值插件（格林沃尔德 MAX(AV,EPV)+NFA+GV）。当标的属重资产/强周期/公用事业/烟蒂股时触发调用；轻资产提价型/缩表返还型主线仅跑 DCF + Reverse DCF，不强制 G3。
---

# G3 三分式估值插件（`scripts/g3_valuation.py`）

## 1. 触发条件与定位

- **触发条件（满足其一即调用）**：① 重资产制造 / 资源周期 / 公用事业（固定资产+在建占比高、再投资强度大）；② 烟蒂股/清算资产估值（配合 `adapters/cigar-butt.md`）；③ DCF 对高资本消耗企业存在明显盲区时作为下限底座。
- **不默认触发**：轻资产高提价品牌、高回购缩表消费/科技平台，主线走 `dcf_scenario.py` + `implied_growth_revalue.py`；若仍加跑 G3 且 `G3 < 中性 DCF × 80%`，维持 DCF 区间，正文仅附一句「G3 极端防守底座 = X（轻资产盲区）」，明细入附录。独立调用时产出保守价值锚，不替代 3R 判卷。

```
V   = MAX(AV, EPV) + NFA + GV
AV  = 归母权益 − 商誉 − NFA                    # 清算/重置下限
EPV = E₀ / WACC                                # 零增长永续价值主体
NFA = 净现金 + 上市投资公允×0.9 + 非上市投资账面×0.6
GV  = EPV × ((ROC − g) / (ROC × (1 − g / WACC)) − 1)   # ROC ≤ WACC 时 GV ≤ 0
ROC = ΔEBIT / Δ全资本（10 年窗 + 5 年窗各算）
```

## 2. CLI 用法与必传参数（缺任一必传项 exit 2）

```bash
# 港股（绝对值人工传 RMB 亿；必须传 --e0-pre 与 --fx-to-cny）
python3 scripts/g3_valuation.py --bundle <bundle.json> --market hk --shares 90.92 --price 383.6 \
  --equity-parent 11541.5 --goodwill 1466 --cash-net 582 --inv-listed-fv 6727 --inv-unlisted-bv 3631 \
  --tax-rate 0.1711 --wacc 0.085 --g 0.03 --e0-mode auto --e0-pre 2383.83 --fx-to-cny 0.8482

# A 股（E₀ 与 ROC 自动读取元÷1e8；--shares / --price 缺省取包内）
python3 scripts/g3_valuation.py --bundle <bundle.json> --market cn \
  --equity-parent 2446 --goodwill 0 --cash-net 517 --inv-listed-fv 0 --inv-unlisted-bv 0 \
  --tax-rate 0.25 --e0-mode median
```

| 参数 | 口径与来源（`--bundle` 过 `validate_market.py`） |
|---|---|
| `--equity-parent` / `--goodwill` | 归母权益 / 商誉（RMB 亿，年报合并 BS；无商誉传 0） |
| `--cash-net` | 持续经营净现金（RMB 亿）：`泛现金 − 有息负债 − max(0, 流动负债 − 短期借款)`，为负传 0（`../invest-shared/valuation-params.md` §5） |
| `--inv-listed-fv` / `--inv-unlisted-bv` | 上市投资公允价值 / 非上市投资账面价值（RMB 亿，年报投资组合段） |
| `--tax-rate` | 实际所得税率 `0–1`（所得税费用 ÷ 税前利润） |
| `--e0-pre` / `--e0-mode` | 归一化 EBIT（港股必传）；`auto`（最近年无降取最近年，有降取 5 年中位）/ `recent` / `median` |
| `--wacc` / `--g` / `--inv-discounts` | WACC 默认 A 股 `0.08,0.09,0.10` / 港股 `0.08,0.085,0.09`；`--g` 默认 `0.03`；折扣默认 `0.9,0.6` |
| `--fx-to-cny` / `--shares` / `--price` | 港股必传 `1 HKD = x CNY`（如 0.8482，误传 >1 倒数直接 exit 2）；`--shares` 亿股、`--price` 行情本币（缺省取包） |

## 3. 币种铁律与输出解读

- **A 股**：包内元 ÷1e8 转亿；**港股**：严禁拿结构化源港元折算序列当 RMB 绝对值（仅用其算 ROC 比率），绝对值一律人工传 RMB 亿，输出先算 RMB 再 `÷ fx` 得 HKD 每股。
- **五段输出**：① E₀ 五年序列与 ROC 双窗 ② NFA/AV/EPV/GV 明细 ③ WACC × E₀ 敏感性矩阵（★主档）④ 现价反解隐含 g（vs 3% 锚）⑤ 人工/包内参数追溯表。**负安全边际 ≠ 卖出、正安全边际亦须过生意质量关**；5 年 ROC < WACC 说明边际再投资回报稀释。
- **回归实测**：腾讯（00700.HK，WACC 8.5% 主档 488 HKD）；茅台（600519，中位 E₀ 763 亿，WACC 9% 主档 990 元，现价负边际属轻资产提价盲区）；回归用例见 `tests/test_g3_valuation.py`。
