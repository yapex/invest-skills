# invest 域归档收尾共享规范（invest-shared/archiving.md）

> **唯一权威版**。所有 invest skill 的归档/收尾规则以本文件为准，SKILL.md 只留 3-5 行摘要+指向本文件的引用。
> 维护纪律：修改本文件时必须同步核对下方消费者清单，逐个检查各 SKILL.md 引用处的摘要是否仍成立。

**消费者清单**（改本文件时逐个核对）：
- `skills/3r-framework/SKILL.md` §六
- `skills/risk-scan/SKILL.md` §十/十二
- `skills/earnings-teardown/SKILL.md` §十二
- `invest-full-workup/SKILL.md` Step 5（外部编排 skill，若环境提供）
- `invest-suite`（外部套件，若有归档节）

## 〇、临时文件命名空间（2026-09-02 老板定稿；2026-09-24 跨平台化）

**invest 域临时根 `INVEST_TMP` 按平台解析**（三层：env 覆盖 > 平台探测 > toml 内置），唯一权威定义在代码侧 `skills/invest-shared/paths.py` + `skills/invest-shared/platform.toml`（Python 消费者 `from paths import invest_tmp`；bash 侧 prep_workup.sh 调 paths.py 同口径解析）：

| 平台 | INVEST_TMP | 清扫策略 |
|---|---|---|
| Hermes | `~/.hermes/cache/terminal/<agent>/invest/` | gateway 每小时清扫 >72h |
| WorkBuddy | `~/.workbuddy/cache/invest/` | 无自动清扫，收尾自觉清理 |

规则：

- **临时文件一律进 `INVEST_TMP`**，任务目录再分 slug（`三件套_{公司}/`）；标准子目录：`scratch/`（归档中转 report.md / entity_update.md + 临时脚本 xx.py / calc_*.py）、`三件套_{公司}/`、域根平铺（us_financials_<TICKER>.json 等）——两平台布局一致仅根不同
- ⚠️ **Hermes 侧 gateway 每小时清扫 >72h 条目**（含 `<agent>/` 整树）——交付物/留存件禁放，归档即入 vault（wiki.py），HTML 交付后即弃；WorkBuddy 侧虽无清扫，同样纪律（交付物不入临时区）
- **禁写 `/tmp`**、禁用 `hermes_bg_` 前缀（防撞引擎后台文件命名）；历史文档里出现的 `/tmp/...` 皆为旧案记录，现行流程照本节执行

## 一、双写归档（ob-wiki 是唯一写入接口）

```bash
# 1. 报告快照（固定名模式——wiki.py 已固化 --name，自动完成归档+覆盖+log）
cd <ob-wiki 根> && uv run python scripts/wiki.py report \
  --company <公司名> --title "<报告标题>" --name "<固定文件名>" --file $INVEST_TMP/scratch/report.md
# 2. 实体页更新（活页只写增量，见第三节）
cd <ob-wiki 根> && uv run python scripts/wiki.py page --type entity --name <公司名> --file $INVEST_TMP/scratch/entity_update.md
```

⚠️ **禁手工 cp/mv 覆盖**（绕过归档链和 log；0830 前 risk-scan/earnings-teardown 的 `mv 去日期` 老流程已废止）。
⚠️ **wiki.py report 别拿 /dev/null 探路**：会真的生成空快照（0828 分众案），正式内容写好后直接 `--file …/scratch/report.md` 一次到位。

## 二、档案命名策略（2026-08-30 老板定稿）

| 报告类型 | 档案策略 | 文件名 |
|---|---|---|
| **3R 分析** | 新版替换+旧版归档；重跑时旧版自动归档为 `_archive/3R分析_归档_{旧档updated日期}.md` 再放新版 | `3R分析.md` |
| **排雷报告** | 同 3R；旧版归档 `_archive/排雷报告_归档_{日期}.md` 后覆盖 | `排雷报告.md` |
| **财报拆解** | **按财报期建档**，每期一份（一年最多 4 份），期内重跑旧版归档后覆盖 | `{财报期}财报拆解.md`（如 `2026H1财报拆解.md`） |
| **专题报告** | 固定名（如 `定价权专题.md`）；重跑同 3R 归档链 | `<主题>.md` |

- 理由：3R/排雷回答「这家公司现在怎么样」，**现行版必须唯一**（实体页链接不漂移）；旧版是判断演化与假设对照的凭证，归档保留可追溯（腾讯 [370,420]→[340,415] 区间演变全靠新旧对照才说得清）。拆解按期累积，期与期不可互相替代。
- 归档命名冲突：同日多次重跑自动加序号 `_2/_3`；归档件只增不改，不进 index（现行版才进）。
- **归档位置统一 `raw/reports/{公司}/_archive/`（2026-12-04 老板定）**：公司目录只留现行版，归档件一律进同公司的 `_archive/`（与历史件同一布局，目录列表一眼看出“现行 vs 历史”）；散落在公司目录的 `*_归档_*` 用 `ob-wiki` 的 `wiki.py archive-tidy` 收拢（幂等：相同副本去重、内容不同自动让位 `_2`）。图片归档同理进 `assets/_archive/`。
- 日期信息在 frontmatter `updated` 字段，不进文件名。
- index.md 链接用带路径形式 `[[reports/{公司}/{固定名}|{标题}]]` 消同名歧义。
- 历史：0828「日期制新建」→0829「原地覆盖不留旧档」均废止；现行=固定名+归档链。
- 旧路径 `<旧 vault>/股票分析/` 已废弃（历史备份已移出本仓库），禁止再写入。

## 三、实体页五节活状态页归位（2026-08-30 老板定稿）

wiki.py page 是追加模式，由 agent 把增量**归位合并**成单一定稿状态（教训：按日期堆「## 更新」段会积累重复段落，0830 六页全量重构清理过一次）：

| 增量类型 | 归位节 |
|---|---|
| 判定变化 | ①当前判定 + 证伪条件 |
| 新承诺/核销 | ②跟踪台账（承诺｜出处｜核销 三列表） |
| 信号读数 | ③经营位置信号 |
| 新产出 | ④产出导航 |
| 一行流水 | ⑤更新日志 |

- 实体页只记**长期有效判断**，季度数字留在快照报告里。
- **vault 只写不读**（2026-09-02）：实体页/报告快照写失败（iCloud 假死）就跳过，不阻塞交付；分析前不读实体页——上季判断核销走 track 台账（见 gate-and-context.md §一）。

## 四、快照完整性 + HTML 纪律

- **快照=报告逐节全文**（含大节/规则判定表/证据引用/来源标注），**禁止摘要式快照**（0825 教训：摘要式导致 md2html 渲染内容缺失，被迫整组重写）。归档后自检：## 节数达到该报告类型要求（排雷 ≥9 节），不足即重写。
- **HTML = 临时产物，一律不落盘**（vault 只存 MD，ir-materials 只存原料 PDF/TXT）：交付时 `md2html.py` 从 MD 即时渲染 → 输出 `$INVEST_TMP/hermes_reports/`（路径按平台解析见 §〇）→ MEDIA 交付后即弃 🔀（Hermes 推送 / WorkBuddy present_files）。注意 md2html 的 --out 会建目录，MEDIA 路径取「out目录/原名.html」。

## 五、跟踪项入账 + 开工核销（portfolio-tracker 接口）

收尾入账（条件型必须 --falsifier）：
```bash
cd <portfolio-tracker 根> && uv run python scripts/track.py add \
  --company <公司> --content "<承诺核销/SELL条件/跟踪项>" --trigger 事件|条件|到期 \
  [--falsifier "<具体数字/事件阈值>"] [--due <核销截止日>] --source "<报告类型>@<日期>"
```

开工核销（查库闸门内）：
```bash
cd <portfolio-tracker 根> && uv run python scripts/track.py list --company <公司> --status open
```
上次立的台账/验证点逐条核销，结果写进报告（兑现率是 People 第六维证据）；公司不在清单则跳过，报告照常交付。

## 六、推送结构

- 推送文末附归档路径。
- MEDIA 直推成品 HTML（不能只发文字摘要）；每份报告 ≤10 行要点；买入区间/卖出三线数值置顶（不给 BUY/SELL 结论，判定权在老板）。
