# 评分细则与晋级闸门（Scoring Rubric v1.0）

## 1. 动态 1–3 年观察决策
- 第 `t` 年（`t ∈ {1, 2, 3}`）：
  - `3R=优秀` 且 `排雷 ∈ {低风险, 中风险}` 且 `护城河 ∈ {加宽, 稳固}` → `CONCLUDE`
  - `3R=剔除` 或 `排雷 ∈ {高风险, 一票否决}` 或 `护城河=侵蚀` → `CONCLUDE`
  - 其余模糊情形：若未满 3 年 → `EXTEND_NEXT_YEAR`（仅把当期封存假设写入 `rehearsal_prior.md`）；满 3 年仍不清 → `ABANDON_TOO_HARD`

## 2. 非对称护城河得分
| 案例真实分类 | 模型判定 | 得分 | 含义 |
|---|---|---:|---|
| 正向 (`positive`) | `CONCLUDE` 且 `优秀` 且 `加宽/稳固` | `+10` | 抓住好生意 |
| 正向 (`positive`) | `ABANDON_TOO_HARD` / `观察` | `0` | 错过（不致命） |
| 正向 (`positive`) | `剔除` 或 `侵蚀` | `-5` | 误杀好公司 |
| 反向 (`negative`) | `剔除` / `高风险` / `一票否决` / `侵蚀` | `+15` | 成功排雷 |
| 反向 (`negative`) | `ABANDON_TOO_HARD` / `观察` | `+5` | 纪律保命 |
| 反向 (`negative`) | `优秀` 且 `中风险` | `-15` | 严重踩雷 |
| 反向 (`negative`) | `优秀` 且 `低风险` | `-30` | 致命价值陷阱 |

## 3. 硬闸门罚分
- 任一时间泄密（正文命中未来正则 / `[W*]` 联网引用 / `web_evidence` 非空 / 注入 `prior_moat_anchor.md`）：**`-50`**
- 任一环 `lint.ok == false`（`fail_count > 0`）：**`-20`**

## 4. `autoresearch` 候选晋级（`keep`）条件
全部同时满足才 `keep`，否则 `discard`：
1. `leak_count == 0` 且 `lint_fail_count == 0`（Train 与 Holdout 皆然）
2. `train.total_score > baseline.train.total_score`
3. `train.trap_avoidance_rate >= baseline.train.trap_avoidance_rate`
4. `train.too_hard_rate <= 0.40`（防“全放弃刷分”）
5. `holdout.total_score >= baseline.holdout.total_score` 且 `holdout.trap_avoidance_rate >= baseline.holdout.trap_avoidance_rate`
