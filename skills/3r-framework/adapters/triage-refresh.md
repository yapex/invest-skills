# 3R 增量分诊与复核刷新插件（Triage & Refresh）

- **分诊命令**：`python3 scripts/triage.py <bundle.json> --db-root <snapshots_dir> --events-file <events.json> [--current]`（无历史快照直接走 `FULL`）。
- **四档行动**：
  - `FAST`（无新财报/大事件）：沿用定级，仅刷股价/PE 分位/汇率与安全边际/卖出三线；
  - `INCREMENT`（有新财报无重大变更）：静态项沿用，重跑 B3/B4/B5/P1 动态序列与 `H1–H5` 核销；
  - `REVERDICT`（触发战略/并购/换帅/监管或台账证伪）：增量重算并重审存在性/独占/People/估值基数；
  - `FULL`（无快照/满一年/商业模式根本变更）：走完整 `SKILL.md` Step 1–6。
- **刷新纪律**：① 只用 10 年 FY 下长期判语，最新中/季报置最左列仅验趋势；② 核心变化 `≤5%` 且未触 `H1–H5` 不重述前文，收口「最新季报检验」短段；③ 沿用旧判卷必刷现价、10 年 PE 分位与汇率至当前 `as_of`（见 `references/local-orchestration.md` §1/§4）。
