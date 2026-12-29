# 作者本机编排（local-orchestration）

> **独立部署可跳过**。统一规范见 `../invest-shared/gate-and-context.md`、`../invest-shared/archiving.md`、`../invest-shared/charting.md` 与 `../invest-shared/platform-adapters.md`。

1. **查库与核销**：开工按 `../invest-shared/gate-and-context.md` 先查知识库既有页与 `track.py list --company <公司> --status open` 获取事实锚点与待核销项（旧定性结论不沿用）；核对 `meta.data_through` 与 `meta.as_of` 新鲜度。
2. **计算与自检**：执行 `python3 calculators/run_bundle.py <bundle.json> --json`；改 skill 后必跑 `python3 scripts/check_paths.py --all-docs`。
3. **归档与呈现**：按 `../invest-shared/archiving.md` 走 `wiki.py report --name "排雷报告"` 与 `wiki.py page`、`track.py` 入账（全文快照）；如需 HTML，由 Agent 按自身审美自由生成后跑 `python3 scripts/lint_report.py --html <报告.html>`（配图见 `../invest-shared/charting.md`）。
