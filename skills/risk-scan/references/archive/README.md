# risk-scan 历史文档归档说明（references/archive）

> 历史参考留档，**严禁作为当期排雷判据或阈值来源**；唯一现行权威规则见 `references/rules-methodology.md`，输出骨架见 `templates/report-template.md`。

## v2.0.0（2026-12-10）归档清单

- **原 `references/segments/01–10`（除 `05-long-term-value.md`）**：早期 10 段提示词体系（含 `C01–C10` / `P0–P2`），与 `rules-methodology.md` 及 `calculators/calc_solvency.py` 存在多处阈值冲突（现金收益率 1% vs 0.15%、P0 一刀切排除、利息保障 <3 vs <1.5/<1.0 等）。全部有效规则已统一收口至 `references/rules-methodology.md` 与 `calculators/calc_layer1_signals.py`，旧碎片文档不再作为运行链加载（完整历史版本见 `git log`）。
- **原 `references/segments/05-long-term-value.md`**：已升级并迁至按需插件 `adapters/long-term-scoring.md`（三件套默认跳过）。
- **原 `references/industry-red-flags.md` / `financial-subsidiary-cashflow.md` / `strategic-decline-summary.md`**：已迁至 `adapters/` 按需插件目录。
- **原 `references/DISTILLED.md`**：11 行规则已全部吸收至 `references/output-format.md` 与 `references/rules-methodology.md`。
- **原 `templates/archive/report-template.html`**：实为早期 `earnings-teardown v1.1.0` 残留 HTML 模板，且 HTML 渲染已剥离至 `tools/build_report_html.py`，已清除。
