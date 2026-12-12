# 本机工作流编排与运维（references/local-orchestration.md）

> **最小可移植子集（`cloud-manifest.txt`）独立部署时跳过本文件。** 平台路径与 `$INVEST_TMP` 真源见 `../invest-shared/paths.py` 与 `../invest-shared/platform.toml`；跨平台适配见 `../invest-shared/platform-adapters.md`。

## 一、开工查库闸门与材料覆盖

1. **台账核销**：跑 `track.py list --company <公司> --status open` 核销上期证伪条件并落「`### 3.1 判断—证伪对照表、管理层沉默登记与上期跟踪项复核`」（指标失真时显式作废旧条件并重设，标明「条件✓但判据已废」）。
2. **补充披露与增量分流**：历史公司口径归档样例在 `references/archive/profiles/`（含过往活数据，禁作当期前提）；跨期补充披露走 `invest-db` 查询，≤30 天同覆盖期优先触发 `adapters/incremental-check.md`。
3. **材料覆盖清单**：过 `scripts/validate_market.py`（exit 0）后通读 `issues`（`blocking` 缺→暂停回补，历史缺→降级标注）。核对分部两期原值、利润表逐项、现金流三段（融资段逐行）、一次性项脚注、指引、基本/稀释股数、**报告期全部临时公告标题**，以及转写留档 `scripts/check_transcripts.py --company {代码} --require {期间}`（根目录走 `--transcripts-dir` 或 `TRANSCRIPTS_DIR`/`IR_MATERIALS`）。注：音视频抓取与 ASR 转写归上游数据/电话会采集流程，不在本技能内执行。

## 二、批量拆解排期（≥2 家，并发=1）

1. **任务书落盘**：先出队列清单（剔除已覆盖最新期），任务书落 `$INVEST_TMP/<批次>/TASK-teardown-<TICKER>.md`；上下文仅传路径与硬约束。
2. **前置闸**：每家逐条确认 ① `meta.data_through` 等于本期且 `validate_market.py` exit 0 ② 原文可取 ③ 电话会/投关材料可取（缺则声明）；一家验收通过再派下一家。
3. **脚本验收与 L1 溯源**：
   - 执行 `python3 scripts/lint_report.py --md <草稿.md> --mode local`（如需输出 `ACCEPT-<TICKER>.md` 与侧车 JSON，改跑 `python3 scripts/accept_report.py --md <草稿.md> --out <批次>/ACCEPT-<TICKER>.md`；两者共用 `report_assertions.py` 全部 13 项门禁，含 11 项硬/实质/留痕门含 H8 转写留档 + `W1` 术语首现告警 + `W2` STE 100% 简洁主动表达告警）。
   - 抽查 ≤3 个数字时至少 1 个给转抄层（按行号回读原文并重算跨币种汇率），交付前过 `../invest-shared/triage-checklist.md`。

## 三、按需配图、HTML 呈现与交付渠道

1. **按需配图（0 图不阻断）**：文字定稿后逐节自问「① 讲结构/趋势/桥接吗 ② 表格要算而图一眼能看清吗」，全「是」才配图（一两数说清或需精确对账则不画；不配图时**不再强制创建空 `CHARTS-*.md`**）。图题写论点（见 `../invest-shared/charting.md`），调用 `../3r-framework/templates/charts/render_charts.py` 出图（或内嵌高对比度自研 SVG），PNG 放 MD 同目录 `charts/` 并完成视觉自查。
2. **HTML 呈现自由化**：草稿写 `$INVEST_TMP/scratch/`，**定稿前严禁归档或写实体页**。Markdown 为分析、门禁验收（`lint_report.py` / `accept_report.py`）与归档真源；如需交付 HTML 预览或附件，不再绑定固定转换脚本或 HTML 模板，由 Agent 根据自身审美基于成稿 MD 直接生成独立单文件 HTML（正文与可读字号不低于 `16px`，配置 `<meta name="color-scheme" content="light dark">` 浅/深色双模高对比度，临时产物与 MD 同主名 `{公司名}_{期间}财报拆解.html`，禁日期后缀与 `index.html`；含图时确保本地 PNG 已内嵌、零裂图并完成视觉自查，交付前必跑 `python3 scripts/lint_report.py --html <报告.html>` 同时检查 KPI 卡片、表格与 SVG 图表的 `W1-HTML` 缩写首现释义与 `W2-HTML` STE 表达告警；Hermes 原生推 HTML 附件，桌面工作区置于会话工作区后展示）。

## 四、双写归档、半剥离沉淀与长脚本纪律

- **半剥离原则**：拆解过程中沉淀的「必须翻原文才拿得到」补充披露，只产出 **候选提取物**（`原文片段 + 行号 + 用途`），不直接调用 `invest-db` 写接口；长期判断与待盯项按 `../invest-shared/archiving.md` 归档（`frozen` 公司跳过入账）。
- **长脚本落盘**：计算或核对用的临时脚本一律写文件（如 `$INVEST_TMP/scratch/<TICKER>_calc.py`）再运行，禁超长内联 Python，并在报告 `### 3.3` 附可复现命令与算式；改 skill 文档必跑 `python3 scripts/check_paths.py --all-docs`（`MISS=0`）。
