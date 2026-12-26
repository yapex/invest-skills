# 自动化排雷与估值 Autoresearch 闭环规程

本规程将「选样抓数 → 跨市场去重与分层入池 → `$autoresearch` 内环规则迭代 → 代际盲测棘轮裁决 → 下一轮扩容」固化为可复跑标准流程。全部数据与台账落于隔离目录 `$INVEST_REHEARSAL_HOME/exclusion_loop/`（严禁写入生产 `invest-db` 或 `ir-materials`）。

## 一、三大防过拟合机械护栏

1. **单向代际棘轮（防盲测退化）**
   - 每次新抓取的第 `k` 批目标股按「市场 × 失败类别」对半切分：一半并入活跃训练池 `train`，另一半封存入带代际编号的 `blind_gen_<k>`。
   - 内环命令 `verify-train` 在代码层只读取 `train`，对任何 `blind_gen_*` 物理不可见。
   - 守门命令 `gate-verdict` 接入 `TrialLedger.enforce_holdout_budget`，每代新盲测池默认只允许 `1` 个候选版本开封；修改代码后的新候选若再次请求同一代已消耗盲测池，直接抛出 `HoldoutLockedError` 阻断。
2. **白盒代码审计与复杂度预算（防死记硬背）**
   - `verify-train` 在计分前先做 AST 审计：扫描非文档字符串中的股票代码或 `10` 位机构编号，命中即判负；统计条件分支节点数，超预算即拒绝，并对超出基准的部分施加复杂度惩罚。
   - 每次计分必跑既有会计与口径回归单测，破坏任一护栏断言立即判负。
3. **跨市场两地上市去重（防假盲测）**
   - 等价代码对照表外置在 `cases/ah_dual_listings_v1.json`，候选种子池外置在 `cases/candidate_seed_bank_v1.json`。
   - `propose-batch` 与 `ingest` 自动拦截直接重复与两地同公司重复。

## 二、五步闭环执行命令

```bash
S=skills/invest-rehearsal/scripts

# 1) 首次迁移既有面板为第 1 代基线（离线零重抓）
python3 $S/exclusion_loop.py bootstrap

# 2) 自动推荐并抓取下一代全新股票（自动对半切入 train 与 blind_gen_<k>）
python3 $S/exclusion_loop.py prepare-round --auto-propose-size 6 --focus weak_cells

# 3) 按 round_gen_<k>_brief.md 中的指令启动 $autoresearch 内环迭代（仅访问 train）
python3 $S/exclusion_loop.py verify-train --candidate $S/v2_fcf_valuation.py

# 4) 内环收敛后执行一次性盲测守门裁决（默认仅消耗最新代 blind_gen_<k> 一次预算）
python3 $S/exclusion_loop.py gate-verdict \
  --baseline <基线脚本路径> \
  --candidate $S/v2_fcf_valuation.py \
  --gen latest \
  --deliver-inbox

# 5) 若需继续优化，回到步骤 2 补充新一代全新目标股，切勿在已开封盲测代上二次调参
```

## 三、外部配置文件清单

| 文件 | 职责 |
| --- | --- |
| `cases/ah_dual_listings_v1.json` | 跨市场两地上市等价代码组 |
| `cases/candidate_seed_bank_v1.json` | 待抓取种子池与历史硬伤标记元数据 |
| `$INVEST_REHEARSAL_HOME/exclusion_loop/pool_registry.json` | 代际编号、全池分层切分与硬伤标记台账 |
| `$INVEST_REHEARSAL_HOME/exclusion_loop/trial_ledger.jsonl` | 只追加实验与盲测开封预算账本 |
| `$INVEST_REHEARSAL_HOME/exclusion_loop/experiments/handoff.json` | 与 `$autoresearch` 链式流程衔接的交接文件 |

## 四、合规与停步规则

- 可执行脚本禁止硬编码任何具体公司名或股票代码。
- 财报原文缺失科目一律留空（`None`），不得回填 `0`。
- 每一轮盲测裁决完成后，须先向用户汇报 `verdict_*.md` 与盲测分池对比，确认保留或回退后再进入下一代扩容。
