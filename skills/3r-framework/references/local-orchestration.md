# 3r-framework 本机编排与归档指南（第三方可跳过）

> 本文件专供**本机环境**使用；独立环境可忽略本文件，按 `data-requirements.md` 与 `../invest-shared/platform-adapters.md` 运行。注意：**文档与脚本不得硬编码具体个人宿主路径**，一律通过参数或环境变量注入。

## §1 查库与分诊（Step 1 / `adapters/triage-refresh.md`）

1. **查旧档与台账**：在进入 Step 3 前，先检索本机知识库实体页（如 `entities/<公司>.md`）与快照库（`--db-root <snapshots_dir>` 下的 `snapshot_3r.json`）以及最近季报拆解/排雷记录，检查是否已有历史定级与未核销承诺台账。
2. **分诊调用**：
   ```bash
   python3 scripts/triage.py <bundle.json> --db-root <snapshots_dir> --events-file <events.json> [--current]
   ```
   - 若无本地快照库或首次研究，直接进入 `FULL`；
   - 本机可将知识库承诺列表转入 `H1–H5` 核销前置比对，输出 `FAST` / `INCREMENT` / `REVERDICT` / `FULL` 供用户 CHECKPOINT 确认。

## §2 本地 Python、计算器与语料检索环境

1. **轻量依赖兼容性约束**：本 skill 所有脚本均仅依赖 Python 3.10+ 标准库（`templates/charts/*.py` 可选依赖 `matplotlib` / `numpy`），不得在公共脚本中引入第三方抓取或非标库依赖；类型注解避免破坏 3.9/3.10 兼容。
2. **零审批临时脚本纪律（坑点 21）**：分析过程中的一次性计算/探测脚本一律写入临时目录（如 `$TMPDIR` 或会话 `scratch/` 目录）后再执行，**不在项目仓库根目录建未追踪临时文件夹**。
3. **本机语料检索**：
   - 有本地年报/电话会 TXT 目录时，优先用 `scripts/filings_grep.py <TXT> <词族>` 与 `scripts/txt_table_windows.py` 定位文件+行号（`tier: line`）；
   - 如本机装有专用全文索引工具，可先用索引快速筛出候选文件与行号，再回 TXT 用脚本或只读查看确认上下文逐字原文（坑点 37）。
4. **图表环境**：本地具备 `matplotlib` 与中文字体时，执行 `templates/charts/build_pe_series.py <bundle.json> --merge charts.json` 与 `templates/charts/render_charts.py charts.json --out <assets_dir>`；并做像素与视觉双检验（`templates/charts/README.md`）。

## §3 草稿、HTML 渲染与发布命名

1. **数据-呈现分离**：3R 报告交付物为结构化 Markdown + `charts.json` / PNG 图表；`templates/` 目录保持**零公司实例数据**，案例规格统一置于独立的 `cases/<slug>/` 目录。
2. **HTML 呈现自由化**：3R 计算、机械验收与归档以 Markdown + `charts.json`/PNG 为真源；不再绑定固定转换器或 HTML 模板，如需交付单文件 HTML，由 Agent 根据自身审美直接生成（正文字号 `≥16px`、适配浅深色模式高对比度、含图时做好内嵌与视觉自查，并用 `python3 scripts/lint_report.py --html <报告.html>` 复核 KPI 卡片与图题无首现未释义英文缩写/内部编号）。
3. **发布与版本命名**：文件名按 `<规范代码>_3r_<季度版本>.md`（如 `hk00700_3r_2026Q3.md`）组织，严禁使用具体某一天日期命名报告版本。

## §4 归档与快照沉淀（Step 7）

1. **机械验收先行**：归档前必跑 `python3 scripts/check_paths.py --all-docs`（`MISS=0`）与 `python3 scripts/lint_report.py --md <report.md> --mode local`（如交付 HTML 则加 `--html <report.html>` 一并检视 `W1-HTML` 告警）；**机械验收未过禁止写入知识库或覆盖快照**。
2. **双仓沉淀规则**：自 2026-11-08 起终稿默认自动归档（无需逐次请示）：
   - 快照写入：`python3 scripts/snapshot_3r.py ... --db-root <snapshots_dir>`（记录核心财务指针、定级、买入/卖出线与 H1–H5 证伪阈值）；
   - 知识库回写：通过本机归档工具（`wiki.py` 等）同步实体页与报告页，更新承诺核销台账。
3. **防空档坑（坑点 18）**：调用本地归档 CLI 时禁止使用 `--file /dev/null` 探测命令，以免在库内生成零字节空快照污染索引。

## §5 跨平台适配

不同宿主（本地命令行 / 桌面编辑器 / 容器）的路径差异通过 CLI 参数（`--bundle`、`--dir`、`--verify-dir`、`--db-root`、`--out`）与环境变量 `INVEST_SHARED_HOME`、`TRANSCRIPTS_DIR`、`IR_MATERIALS` 注入，参考 `../invest-shared/platform-adapters.md`。

## §6 本机参考判例索引

本机知识库与历史归档中的概念与实测样板（仅作方法论参考，禁止直接抄数字进当期报告）：
- 概念页：`招投标四姿势`、`3R框架升级纪要`、`G3三分法估值`；
- 实测实体参考：贵州茅台（600519，轻资产高提价 G3 盲区锚）、腾讯控股（00700.HK，港股本位币 CNY vs 行情 HKD + 五分账滚存）、苹果（AAPL，美股拆股逐期修正 + 高回购双口径 ROE/MOIC）、分众传媒（002027，周期股席勒交叉 + 减值年常态化基数）、福耀/宁德/中控/迈瑞（2.8 招投标四姿势回放样本）、阿里巴巴（五年战略漂移台账）。
