# 3r-framework 本机编排与归档指南（第三方可跳过）

> 专供本机环境使用；独立环境跳过，按 `data-requirements.md` 与 `../invest-shared/platform-adapters.md` 运行。严禁硬编码个人宿主路径，一律通过参数或环境变量（`INVEST_SHARED_HOME`/`TRANSCRIPTS_DIR`/`IR_MATERIALS`）注入。

## §1 查库与分诊（Step 1 / `adapters/triage-refresh.md`）

按 `../invest-shared/archiving.md` 只查旧档事实与证伪锚（不抄旧定性结论），再跑：
```bash
python3 scripts/triage.py <bundle.json> --db-root <snapshots_dir> --events-file <events.json> [--current]
```
无快照直接进 `FULL`；有快照按 `FAST` / `INCREMENT` / `REVERDICT` / `FULL` 确认刷新粒度。

## §2 本地检索、临时脚本与图表

- **临时脚本（坑点 21）**：探测/一次性计算脚本一律写 `$TMPDIR` 或会话 `scratch/`，禁在仓库根建未追踪临时目录。
- **语料检索**：用 `scripts/filings_grep.py <TXT> <词族>` 与 `scripts/txt_table_windows.py` 定位文件与行号；全文索引命中后仍须回 TXT 核逐字原文（坑点 37）。
- **图表生成**：`templates/charts/build_pe_series.py <bundle.json> --merge charts.json` + `templates/charts/render_charts.py charts.json --out <assets_dir>`（规范见 `templates/charts/README.md`）。

## §3 呈现与命名

- `templates/` 保持零公司实例数据；报告以 Markdown + `charts.json`/PNG 为计算、验收与归档真源。
- **HTML 呈现自由化**：不绑固定转换器或模板；如需交付 HTML，由 Agent 根据自身**审美**自由生成（字号 `≥16px`、适配浅深色模式高对比度，成稿跑 `python3 scripts/lint_report.py --html <报告.html>` 检查 `W1-HTML`）。
- 文件名统一 `<规范代码>_3r_<季度版本>.md`（如 `hk00700_3r_2026Q3.md`），禁用具体日期作版本号。

## §4 验收与归档

1. **机械验收先行**：归档前必跑 `python3 scripts/check_paths.py --all-docs`（`MISS=0`）与 `python3 scripts/lint_report.py --md <report.md> --mode local`（交付 HTML 加 `--html`），未过禁写库或覆盖快照。
2. **双仓沉淀**：验收通过后跑 `python3 scripts/snapshot_3r.py ... --db-root <snapshots_dir>` 落快照（**坑点 18**：禁传 `--file /dev/null` 探测防生空快照），并经本机归档工具同步知识库实体页与证伪台账。
