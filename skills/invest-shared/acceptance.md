# invest 域子代理派单与验收规范

> **唯一权威版**。适用于主会话派子代理执行 3R / 排雷 / 拆解任务。

## §一 派单模板（缺一不发）

1. **点名判卷项**：逐项列出条目编号（如 `2.1`、`2.2 ①②③`、`2.4`），禁用「按 SKILL.md 照做」式摘要转述。
2. **附 `references/` 绝对路径**：凡主干长文条目对应的 `references/*.md` 路径必写入任务书，否则子代理默认跳过。
3. **显式标必答项**：列出「不允许缺省」的清单（如 `2.4`、`2.2 双账`）。
4. **档位与回落条款**：模型由 config `delegation.model` 固定，能力靠 `delegation.reasoning_effort`（判卷/定性批=`max`，机械批=`low`）；派单前 `hermes config get delegation.reasoning_effort` 确认，任务书预写档位不足处置方案。

## §二 验收清单（节级覆盖）

- [ ] 任务书点名项**逐条按方法论完成**（不止于「提到」）。
- [ ] 多步/分层项**全层覆盖**（如 2.2 受攻史+出击史缺一不可）。
- [ ] **诚实标注缺口 ≠ 完成**：必答项写「数据缺口」一律打回补做。
- [ ] 判卷均附**原文/数字多证据**，单证据定案打回。
- [ ] 计算复算抽查 + 原文行号核对。
- [ ] **H7 证伪闭环门**：`### 5.1`（或历史 `### 8.3`）判断—证伪对照表数据行数 M ≥ `## 结论` 编号判断数 N，且含可观测量化阈值与验证时点（由 `lint_report.py --mode local` / `accept_report.py` H7 拦截）。

## §二点五 L1 溯源 checklist

L0（`lint_report.py --mode local` / `accept_report.py`）通过后，放行前必过 **`./triage-checklist.md`**：
- 抽样走完「报告行号 → 原文行号 → 复算式」，转抄层必须追到源文件行号；可机械部分跑 `python3 scripts/triage_check.py --report <报告.md> --txt-dir <原文目录>`。
- **升级阈值**（先修后复核，仍不过再升）：硬伤 ≥1 或疑点 ≥2 → 升 L2 猫头鹰盲审；季报 0 硬伤且疑点 ≤1 → L1 通过（注明未盲审）；中报/年报 L1 通过后仍进 L2。已知样本见 `<hermes-home>/state/invest-failures.md`。

## §三 质量优先

定性爬梳项（战史/原文检索/判卷）**不设时间预算压迫**；防超时请**拆单**，禁向定性单下达「≤N 分钟算完即推进」话术。

## §四 档位回落 = 验收加厚

通过 `sqlite3 <hermes-home>/state.db "select id, json_extract(model_config,'$.reasoning_config.effort') from sessions where model_config like '%_delegate_from%' order by started_at desc"` 核验实际档位；`low` **禁止**用于判卷：
- 若实际档位低于要求，严禁直接放行，二选一：**加厚验收**（全量复算 + 逐条对锚点，并标注实际档位）或**切回 `max` 重跑**。
- 热切纪律：切档 → 派单 → 回切，**派单与回切禁放同轮工具调用**，切完必须 `hermes config get` 回读。
