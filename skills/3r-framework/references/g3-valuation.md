---
name: g3-valuation
description: G3 三分式估值（格林沃尔德三层估值 MAX(AV,EPV)+NFA+GV）。触发词：「G3三分法估值」「G3估值」「三分式估值」「用G3算一下XX公司」。默认随 3R Right Price 双跑，也可独立按需调用；重资本/常规标的谁低以谁为准，轻资产提价盲区仅在正文提一嘴底座、明细进附录。
---

# g3-valuation — G3 三分式估值（默认随 3R 双跑）

## ① 一句话定位

**默认随 3R 双跑，也可独立按需调用**：3R Right Price 默认同时跑 DCF 与 G3，按「谁低以谁为准」取综合参考。重资本/常规标的标准裁决；轻资产提价型/缩表返还型 G3 会系统性低估，正文只提一嘴「G3 极端防守底座」并注明盲区，明细进附录。老板点名「用 G3 算一下 X」时独立产出保守价值锚，不参与、不替代 3R 判卷。

## ② 方法速览

方法论真源 = 本文下方公式块（口径冲突时以本文为准；作者本机概念页位置见 `local-orchestration.md` §六，本文只做索引，不复制全文）。

```
V = MAX(AV, EPV) + NFA + GV
AV  = 归母权益 − 商誉 − NFA                 清算/重置口径
EPV = E₀ / WACC                             零增长永续（价值主体）
NFA = 净现金 + 上市投资公允×0.9 + 非上市投资账面×0.6
GV  = EPV × ((ROC−g)/(ROC×(1−g/WACC)) − 1)   ROC≤WACC 时 GV≤0，照实输出
ROC = ΔEBIT / Δ全资本（10 年窗 + 5 年窗各算）
```

## ③ CLI 用法与参数

脚本 `scripts/g3_valuation.py`（路径相对本 skill 目录）；ROC 与 A 股 E₀ 的自动序列从数据包 `--bundle` 取 FY 读数（`operating_profit` / 权益 / 有息负债，需求见 `data-requirements.md`），现价取包内 `close`，股本取包内 `total_shares`。

```bash
# 港股（绝对值全人工传 RMB 亿；比率用包内年报序列，自动加汇率护栏）
python3 scripts/g3_valuation.py --bundle <bundle.json> --code 00700.HK --market hk --shares 90.92 --price 383.6 \
  --equity-parent 11541.5 --goodwill 1466 --cash-net 582 \
  --inv-listed-fv 6727 --inv-unlisted-bv 3631 \
  --tax-rate 0.1711 --wacc 0.085 --g 0.03 --e0-mode auto \
  --e0-pre 2383.83 --fx-to-cny 0.8482

# A 股（E₀ 与 ROC 全自动，无需 --e0-pre / --fx-to-cny；--shares / --price 不传则取包内）
python3 scripts/g3_valuation.py --bundle <bundle.json> --code 600519 --market cn \
  --equity-parent 2446 --goodwill 0 --cash-net 517 \
  --inv-listed-fv 0 --inv-unlisted-bv 0 --tax-rate 0.25 --e0-mode median
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--bundle` | 必传 | 数据包 bundle.json（`validate_bundle.py --requirements data-requirements.md` 过检）：自动序列、现价、股本的来源 |
| `--code` | 取包内 `meta.code` | 标的代码，仅标注与市场推断用：600519 / 00700.HK |
| `--market` | 按包内 `meta.market` / 后缀推断 | `cn` / `hk`（`.HK`→hk） |
| `--shares` | 取包内 `total_shares` | 总股本（**亿股**）— 年报股本表或最新中报 |
| `--price` | 包内 `close` | 现价（本币）；显式传参覆盖 |
| `--equity-parent` | **必传** | 归母权益（RMB 亿）：年报「归属于母公司股东的权益」/ 港股「本公司權益持有人應佔權益」 |
| `--goodwill` | **必传** | 商誉（RMB 亿，无则 0）：合并资产负债表「商誉」 |
| `--cash-net` | **必传** | 持续经营净现金（RMB 亿，口径见 `../invest-shared/valuation-params.md` §五）：泛现金 − 有息负债 − max(0, 流动负债 − 短期借款)；为负按 0 处理；底稿取包内 `cash_and_equivalents` / `interest_bearing_debt` / `current_liabilities` / `short_term_debt` |
| `--inv-listed-fv` | **必传** | 上市投资公允价值（RMB 亿，无则 0）：年报投资组合段「公允價值」 |
| `--inv-unlisted-bv` | **必传** | 非上市投资账面价值（RMB 亿，无则 0）：同上「賬面價值」 |
| `--tax-rate` | **必传** | 实际所得税率（0–1）：所得税费用 ÷ 税前利润 |
| `--e0-pre` | 港股必传 | 归一化税前盈利 EBIT（RMB 亿），覆盖自动序列 |
| `--e0-mode` | `auto` | `auto`=最近年同比不降取最近年、有下滑取 5 年中位 / `recent` / `median` |
| `--wacc` | A股 `0.08,0.09,0.10` / 港股 `0.08,0.085,0.09` | 可逗号多档；主档 = 最接近 9%(cn)/8.5%(hk) 的档 |
| `--g` | 0.03 | 长期名义 GDP，不给乐观假设 |
| `--inv-discounts` | `0.9,0.6` | 上市/非上市投资流动性折扣 |
| `--fx-to-cny` | 港股必传 | **1 港元 = x 元人民币**（≈0.85）；每股港元 = 每股人民币 ÷ 该汇率；由备包方随包提供当日央行中间价 |

**缺任何一个必传参数：打印缺参数清单 + 从年报哪里取的提示，exit 2**——脚本不猜、不给默认值硬算。

## ④ 币种铁律（实测教训，已内建）

- **A 股**：数据包基本单位 = 元 → 脚本统一 ÷1e8 转亿；绝对值原生 CNY 可直接入算。
- **港股**：报表本位币与行情币种常不同（腾讯等 RMB 报表 / HKD 股价），且二手结构化层的折算口径跨年不统一（坑位 #29 / #41）→ 包内序列的绝对值**禁止当 RMB 用**，只允许用于 ROC 比率；因此港股 E₀ 与全部绝对值参数必须人工传 **RMB 亿**（缺 `--e0-pre` 直接 exit 2），代码内有 assert + 注释守这条线。
- 汇率参数是 HKD→CNY（0.8482 = 1 港元兑 0.8482 元人民币）。传成倒数（1.1683 这类 >1 的值）会 exit 2 并提示改传倒数——不静默出错误量级。
- 输出：估值一律 RMB 亿算；港股每股先出人民币再折港元（`每股港元 = 每股人民币 ÷ fx`）。

## ⑤ 输出解读

| 段 | 看什么 |
|---|---|
| ① 数据段 | E₀ 五年 EBIT 序列 + 为什么选中位/最近年（**结果最大的一档不确定性**）；ROC 两窗（含分子分母基数）；税率 |
| ② 三层明细 | NFA / AV / EPV / GV 逐层公式代入值 + `MAX(AV,EPV)` 说明是哪层撑起来的；每股值 + 安全边际 |
| ③ 敏感性矩阵 | WACC 各档 × E₀ 口径（或 ROC 两窗）→ 每股 + 安全边际；★标主档。**不报单点，报区间** |
| ④ 市场隐含 g | 现价市值反解永续 g：与假设 3% 的距离 = 市场「增长信仰」浓度。**负值 = 市场按低于 EPV+NFA 底座定价** |
| ⑤ 数据标注 | 哪些数人工传（须能从年报复核）、哪些从数据包自动取；换人复跑可对账 |

判读纪律：**负安全边际 ≠ 卖出信号，正安全边际也要先过生意质量判卷**（护城河/再投资需求/股东回报）。ROC 5 年窗 < WACC 说明近年边际再投资没跑赢资本成本，GV 层给负值是框架在诚实报账。

## ⑥ 与 3R 的关系（2026-11-30 升级为默认双跑）

**默认随 3R Right Price 双跑**：`dcf_scenario.py --g3 X` 直接吃本工具的主档每股值，按「谁低以谁为准」压低 DCF 区间上沿。

- **重资本 / 常规标的**：无例外，谁低以谁为准。
- **轻资产提价型 / 缩表返还型（盲区）**：G3 的 EPV 装不下提价能力与资本返还，若 G3 每股 < 中性每股价 × 80%，DCF 区间维持不变，正文只提一嘴「G3 极端防守底座 = X（轻资产提价盲区，仅作参考）」，三层明细进文末附录。
- G3 仍**不替代 3R 判卷**：3R 判生意质量与仓位，G3 只提供一个下限锚与市场情绪温度计。

同参数下 DCF 通常比 G3 高约 20%（差在显性期增长复合与终值）；两者分歧本身就是「增长假设 vs 存量盈利」的温度计。

## ⑦ 口径来源

- 方法论：本文 §② 公式块（单一真源；作者本机概念页位置见 `local-orchestration.md` §六）
- 数据：数据包 `bundle.json`（`../invest-shared/data-bundle.md` 契约；十年 FY 序列由 `data-requirements.md` 声明，本工具**不碰**任何数据源）
- 两次实战校验：腾讯控股（00700.HK，HKD→RMB 双口径）、贵州茅台（600519，CNY 元→亿）
- 回归：`tests/test_g3_valuation.py`（内嵌真实序列 fixture 的数据包形态副本，禁真实网络）
