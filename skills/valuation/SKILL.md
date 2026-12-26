---
name: valuation
version: 1.1.0
license: MIT
description: >
  独立生产估值引擎（R1–R4 校准版 DCF + Reverse DCF + G3 三分式防守底座 + 历史 PE 分位）。
  触发词：「估值」「买入区间」「卖出线」「DCF」「隐含增速」「G3估值」「PE分位」「现价贵不贵」。
---

# 独立估值引擎（`valuation`）

> 本技能是全仓估值计算器的**唯一生产事实源**，权威参数与公式规范见 `../invest-shared/valuation-params.md`。供 `../3r-framework/SKILL.md`、`../earnings-teardown/SKILL.md`、`../invest-rehearsal/SKILL.md` 及日常估值查询共同调用。

## 一、护城河前置护栏（强制）

- 估值脚本**只回答「假设它是好生意，值多少钱」**，不检验利润真伪或护城河深浅。
- **未附带 3R 定级（优秀/合格）单独调用估值时**：
  - 默认必须使用 `--certainty normal`（合理建仓线 30% 折扣 / 重仓击球线 35% 折扣 / 卖出保护下限 `1.25×` 中性）；
  - 输出结论时必须显式提示：**「未完成 3R 护城河与排雷定级，严禁直接作为买入依据。」**
- 禁止用本技能给尚未排雷的亏损/高杠杆/欺诈风险标的拍脑袋上调为 `high` 档。

## 二、核心计算脚本（唯一事实源）

| 脚本 | 职责 | 典型命令 |
|---|---|---|
| `scripts/dcf_scenario.py` | R1–R4 两段式三情景 DCF、双档买入线、3Y IRR 与双轨卖出线 | `python3 scripts/dcf_scenario.py <基数亿> --bundle <bundle.json> --rf <10Y国债> --certainty normal --payout <总回报率> --excess-net-cash <税前超额净现金> --markdown` |
| `scripts/implied_growth_revalue.py` | Reverse DCF 反推现价隐含 10 年增速 | `python3 scripts/implied_growth_revalue.py --price <现价> --shares <亿股> --ni-fwd <经营基数亿> --r <折现率>` |
| `scripts/g3_valuation.py` | G3 三分式估值（AV + EPV + NFA + GV 防守底座） | `python3 scripts/g3_valuation.py --bundle <bundle.json> --code <代码> --market cn\|hk\|us ...` |
| `scripts/pe_percentile.py` | 10 年历史 PE（TTM）分位温度计 | `python3 scripts/pe_percentile.py <bundle.json> --metric pe_ttm` |
| `scripts/combs_fcf_screen.py` | 巴菲特/康姆斯 15× 周期归一化经营 FCF 双桶筛股与跟踪同步 CLI | `python3 scripts/combs_fcf_screen.py --invest-db <dir> [--tracking-config <tracking.json>] [--apply-tracking]` |

共享底座：`scripts/_val_common.py`（仅依赖 `../invest-shared/scripts/`，零反向依赖）。
确定性辅助函数（位于 `scripts/dcf_scenario.py`）：`compute_excess_net_cash_from_balance(...)`（R1 资产负债表超额净现金算式）与 `derive_conservative_g1(fy_history)`（无后视镜历史 CAGR 保守三档 `g1` 推导），供 3R、校准与回溯脚本共享。

## 三、R1–R4 生产口径速查（权威细节见 `../invest-shared/valuation-params.md`）

1. **R1 超额净现金独立加回**：`--excess-net-cash <税前超额净现金>`（负值或 0 不扣），按 85% 保守折算并自动做利息去重（经营基数 `E_op` 跑 DCF/V3/隐含增速后再加回净现金）。
2. **R2 双档买入线**：`优秀 / high` 用 `20% / 30%` 折扣；`合格 / normal` 用 `30% / 35%` 折扣，输出「合理建仓线（底仓上沿）」与「重仓击球线（加仓下沿）」。
3. **R3 利率锚定折现率**：`utility = max(rf + 4.0pp, 7.5%)`、`core = max(rf + 5.0pp, 8.5%)`、`volatile = max(rf + 6.0pp, 10.5%)`（`rf` 取当日 CN10Y/US10Y）。
4. **R4 卖出换仓线**：`payout` 采用总股东回报率 `clamp((分红+回购)/净利, 0, 0.95)`，并叠加持有保护下限（`high = 1.35×` 中性 / `normal = 1.25×` 中性），最终与极端泡沫线取低轨。

## 四、上游与消费者

- 权威规范：`../invest-shared/valuation-params.md`
- 深度 3R 定级消费者：`../3r-framework/SKILL.md`（原 `3r-framework/scripts/` 下保留薄代理转发，保证历史命令与测试零回归）
- 财报拆解消费者：`../earnings-teardown/SKILL.md`
- 历史对齐与单票净值回溯消费者：`../invest-rehearsal/SKILL.md`
