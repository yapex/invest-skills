# 作者本机编排（local-orchestration）

> **第三方与云端可跳过**。平台适配规范见 `../invest-shared/platform-adapters.md`；`$INVEST_TMP` 解析真源在 `../invest-shared/paths.py` + `platform.toml`。

## 一、查库闸门（Step 0.5 本机部分）

> 见 `../invest-shared/gate-and-context.md` §一（vault 只写不读，旧报告不回读，职责由 `track.py` / `invest-db` / `profiles` 接管）。

- **track.py 核销**：`track.py list --company <公司> --status open`，逐条回应上次担忧/证伪条件。
- **新鲜度与随包核验**：`meta.data_through` 须等于目标报告期、`meta.as_of` 为近期交易日；上期担忧由本机 `track.py` 或随包材料提供（`data-requirements.md`）。

## 二、执行环境与内联 Python 纪律 🔀

- **Hermes**：terminal 禁一切内联 Python（heredoc/管道 `-c`），一律 `write_file $INVEST_TMP/scratch/xx.py` 后执行。
- **WorkBuddy**：允许 Bash 内联，但长脚本仍写 `$INVEST_TMP/scratch/xx.py` 留痕。
- **calculators 执行**：统一 `python3 calculators/run_bundle.py <bundle.json> --json`；临时单函数脚本先 `sys.path.insert(0, "<skill>/calculators")` 再 import；缺数回 `issues` 向生产者补，禁自创接口。

## 三、存档、HTML 渲染与推送（归档唯一权威：`../invest-shared/archiving.md`）

1. **双写归档（禁 `cp`/`mv`）**：
   ```bash
   cd <ob-wiki 根> && uv run python scripts/wiki.py report --company <公司名> --title "排雷报告" --name "排雷报告" --file $INVEST_TMP/scratch/report.md
   cd <ob-wiki 根> && uv run python scripts/wiki.py page --type entity --name <公司名> --file $INVEST_TMP/scratch/entity_update.md
   ```
   快照须含逐节全文（排雷 ≥9 个 `##` 节）；`page` 只写新增/解除雷点与风险等级变化增量；交付文末附归档路径。
2. **HTML 呈现 🔀**：MD 为归档与门禁验收真源；不再绑定固定转换脚本或 HTML 模板，如需交付 HTML，由 Agent 根据自身审美直接生成独立 HTML 至 `$INVEST_TMP/hermes_reports/` 并命名为 `{公司}-{报告类型}-{期}.html`（含图时内嵌，Hermes 推送，桌面工作区置于会话工作区后展示）；配图见 `../invest-shared/charting.md`。
3. **自检与 track.py**：改 skill 必跑 `python3 scripts/check_paths.py --all-docs`（MISS=0）及 `sherlock-audit/scripts/audit.py`（若提供）；收尾按 `../invest-shared/archiving.md` §五入账并核销 `track.py`。

## 四、平台适配

遵循 `../invest-shared/platform-adapters.md` 工具名、模型档位及 `🔀` 分叉。
