---
name: earnings-teardown
version: 4.6.0
license: MIT
description: >
  财报拆解/季报拆解 v4.0：以议题优先级推进（核心结论→核心议题拆解→基本盘与财务状况核查→论文式研究附录）
  与动态分析透镜为核心，结合三层滚动时间轴（1Q / 4Q TTM / 2Y-FY）、程序固化计算与电话会 L1.5 原文对账。
  触发词：财报拆解、季报拆解、年报拆解、中报拆解、earnings teardown、拆解财报、XX财报怎么看。
---

# 财报拆解（earnings-teardown）v4.6.0

> 路径相对本目录；基础层 `../invest-shared/…`（异地设 `INVEST_SHARED_HOME`）。开工并行加载 `../invest-shared/analysis-principles/SKILL.md` 与 `../invest-shared/attribution-protocol.md`。

## 执行流程（6 步）

> **运行环境分支**：完整本机编排加载 `references/local-orchestration.md`；按最小可移植子集（`cloud-manifest.txt`）独立部署时跳过。

1. **预检**：明确期间/准则/币种/分析重点；入口 A 跑 `python3 scripts/validate_market.py <bundle.json>`，无包走 `references/raw_inputs.md`。
2. **固化计算**（禁心算）：跑 `python3 scripts/calc_verify.py <bundle.json> [--period <期>] [--json]`（规则边界见 `references/rules-numeric.md`；五恒等式任一 FAIL 即停）。
3. **筛题排序**：按护城河与长期商业价值重要性排 2–4 个核心议题，常规支柱与次要波动收口第二节。
4. **三阶核查与附注通读**：通读本期正文、附注（含关联方、表外承诺合计、结账日后重大事项）、全部临时公告时间线及 `transcripts/`（L1.5 电话会对账 ≤1%）；必要时回溯历史年报与同行/上游 L1。本机编排见 `references/local-orchestration.md`。
5. **紧凑成文（`templates/report-template.md`）**：
   - 四段骨架：`核心结论 → 一、核心议题拆解 → 二、基本盘与财务状况核查 → 三、研究附录（3.1/3.2/3.3）`；Markdown 为验收与归档真源，按需交付 HTML 由 Agent 按审美自由生成（不绑固定转换器）；正文紧凑控篇幅（约 25–35 KB，三节不重复搬运结论与数字），平实主动、术语首现中文释义、币种写代码禁裸 `¥`。
   - **四条硬护栏**：① 禁过程自我修正语（`改判/修正为/原判断`）及泄露内部机制/门禁代号（如 `W1/W2/H1–H8/Q1–Q3/STE`）；② 正文零裸文件名/行号，L1 与 `[call YYYYQn mm:ss]` 全沉 `### 3.3`；③ 凡联网引用外部事实/数据，必附可点击 URL 与精确原文日期，严禁跨年串拼；④ 披露黑箱如实标缺口，禁打包单因归因。
6. **验收**：`python3 scripts/lint_report.py --md <报告.md> --mode local [--html <报告.html>]`（或 `scripts/accept_report.py`）与 `python3 scripts/check_paths.py --all-docs`。

## 行业与场景触发插件（`adapters/`）

| 触发场景 | 插件 | 参考 / 工具 |
|---|---|---|
| 非日历财年 / AI 重基建 / 股权公允价值扰动 | `adapters/us-megacap.md` | `data-requirements.md`、`markets/{cn,hk,us}/requirements.md` |
| 含财务子公司 / 吸收存款等类金融科目 | `adapters/financial-subsidiary.md` | `references/rules-methodology.md`、`references/rules-numeric.md` |
| 强周期 / 经销制与消费税波动 | `adapters/cyclical-and-liquor.md` | `templates/report-template.md`、`examples/sample-bundle.json` |
| 重仓两阶段交互 / 舆情扫描 | `adapters/deep-interactive.md` | `examples/cloud-report-sample.md`、`references/raw_inputs.md` |
| 归档 ≤30 天快速增量跟踪 | `adapters/incremental-check.md` | `scripts/filing_extract.py`、`scripts/compile_ring.py` |
| 连锁门店 / 点位扩张 / 集中客户同业可比 | `adapters/retail-chain-media.md` | `scripts/hydrate_ring.py`、`references/archive/cases-1031.md` |

> **验收与版本**：快路径 `../invest-shared/scripts/compile_dossier.py` → `scripts/compile_ring.py` → `../invest-shared/scripts/hydrate_report.py --ring teardown`；全套门禁由 `scripts/lint_report.py` / `scripts/accept_report.py` 验收。当前版本见 frontmatter `version`（v4.6.0），演进见 `references/CHANGELOG.md`（历史判例 `references/archive/cases-1126.md` 禁作当期前提）。
