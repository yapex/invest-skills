# 本机工作流编排与运维（references/local-orchestration.md）

> **最小可移植子集（`cloud-manifest.txt`）独立部署时跳过。** 路径与 `$INVEST_TMP` 真源见 `../invest-shared/paths.py` 与 `../invest-shared/platform.toml`，跨环境说明见 `../invest-shared/platform-adapters.md`。

1. **查库与材料覆盖**：跑 `track.py list --company <公司> --status open` 核销上期证伪条件并落 `### 3.1`；跨期补充披露查 `invest-db`（≤30 天同覆盖期走 `adapters/incremental-check.md`）。过 `scripts/validate_market.py` 后核对分部两期、临时公告全表及 `scripts/check_transcripts.py --company {代码} --require {期间}`。
2. **批量排期与验收**：≥2 家按并发=1 串行，任务书落 `$INVEST_TMP/<批次>/`；验收跑 `python3 scripts/lint_report.py --md <草稿.md> --mode local`（需侧车 JSON 改跑 `scripts/accept_report.py --md <草稿.md> --out <批次>/ACCEPT-<TICKER>.md`），交付前过 `../invest-shared/triage-checklist.md`。
3. **配图与 HTML 呈现**：按需配图（0 图不阻断，不强制建空 `CHARTS-*.md`），调用 `../3r-framework/templates/charts/render_charts.py`（见 `../invest-shared/charting.md`）。Markdown 为归档与验收真源；如需 HTML，由 Agent 按自身**审美**自由生成独立单文件（字号 `≥16px`、适配浅深色高对比度），交付前必跑 `python3 scripts/lint_report.py --html <报告.html>` 检查 `W1-HTML` / `W2-HTML`。
4. **半剥离沉淀与长脚本**：补充披露仅产候选提取物（`原文片段 + 行号 + 用途`）不直写 `invest-db`；归档按 `../invest-shared/archiving.md`。临时脚本落 `$INVEST_TMP/scratch/`，改 skill 文档必跑 `python3 scripts/check_paths.py --all-docs`（`MISS=0`）。
