---
name: invest-rehearsal
description: 价值投资刻意练习工作台（US/HK/CN 12 案例时空胶囊 + 动态 1–3 年观察 + 非对称护城河评分 + 停步对齐 autoresearch 迭代）。
triggers:
  - 刻意练习
  - 时光机测试
  - invest-rehearsal
  - 价值投资自我迭代
version: 1.1.0
---

# invest-rehearsal — 价值投资刻意练习与框架自迭代工作台

本 skill 将「零未来泄密时空胶囊 → 隔离投研推理（默认经 `ai-desk` HTTP/CLI 服务）→ 动态 1–3 年观察 → 非对称护城河评分 → 停步对齐 `autoresearch`」固化为可复跑工具链。

## 铁律
1. **护城河第一性**：第一阶段只检验竞争优势与护城河方向变化，估值/价格放第二阶段。
2. **反向优先**：12 案例库为 **7 反向/承压 + 5 正向/稳固**，致命踩雷重罚 `-30`。
3. **公司级防过拟合**：`Train`（7 例：3 正 + 4 负）用于提出假设；`Holdout`（5 例：2 正 + 3 负）仅作盲测守门，严禁偷看 `Holdout` 错题改规则。
4. **停步对齐**：默认每改动 **1 条**核心方法论就停在 `WAITING_USER_ALIGNMENT`，交 `ai-desk` 收件箱对齐后再继续。
5. **生产零写入**：所有补拉原件、时光胶囊、实验台账统一落 `$INVEST_REHEARSAL_HOME`（默认 `$HOME/invest_data/rehearsal` 或 `/data/rehearsal`），严禁写生产 `invest-db` / `ir-materials` / Wiki。

## 常用命令
```bash
# 在本 skill 目录下执行（或设 S=<path-to-invest-rehearsal>/scripts）
S=scripts

# 1) 批量准备 T0 时光胶囊（补拉缺失年报仅落隔离 rehearsal_ir/）
python3 $S/prep_capsules.py --split all --step 0 --fetch-missing --json

# 2) 串行跑动态 1–3 年隔离观察（默认走 AI_DESK_URL HTTP 隔离接口）
python3 $S/run_rehearsal.py --split train --run-tag baseline_v1

# 3) 评分（护城河方向 + 零泄密 + lint + 非对称得分）
python3 $S/eval_rehearsal.py --runs-map <runs_map.json> --out-dir <eval_out>

# 4) 记录基线 / 裁决候选（keep / discard）
python3 $S/autoresearch_loop.py record-baseline --eval-json <eval_out>/eval_summary.json --label baseline_v1
python3 $S/autoresearch_loop.py evaluate-candidate --baseline-json <base.json> --candidate-json <cand.json> --label cand_01 --hypothesis "<单条改动>"

# 5) 巴菲特确定性估值校准台（R1–R4，Train/Holdout 公司级隔离）
python3 $S/val_rehearsal.py fetch-snapshots
python3 $S/val_rehearsal.py compare --base v3_r3_rate_anchor --cand v4_r4_sell_line --record-tsv

# 6) 美股单票季度财报净值回溯引擎（严格 Point-in-Time，慢买 × 快卖阶梯 vs US10Y / S&P 500 TR）
python3 $S/val_backtest.py fetch
python3 $S/val_backtest.py run --label us_phase1_v1

# 7) 自动化排雷与估值 Autoresearch 闭环（单向代际棘轮 + AST 白盒守门 + 盲测预算锁）
python3 $S/exclusion_loop.py bootstrap
python3 $S/exclusion_loop.py prepare-round --auto-propose-size 6 --focus weak_cells
python3 $S/exclusion_loop.py verify-train --candidate $S/v2_fcf_valuation.py
python3 $S/exclusion_loop.py gate-verdict --baseline <baseline.py> --candidate $S/v2_fcf_valuation.py --gen latest --deliver-inbox
```

评分口径见 [scoring-rubric.md](references/scoring-rubric.md)，自动化排雷闭环规程见 [exclusion-autoresearch.md](references/exclusion-autoresearch.md)，护城河 12 案例注册表见 [cases_v1.json](cases/cases_v1.json)，巴菲特估值校准与回溯注册表见 [buffett_val_v1.json](cases/buffett_val_v1.json) 与 [buffett_backtest_us_v1.json](cases/buffett_backtest_us_v1.json)。
