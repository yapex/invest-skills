---
name: earnings-teardown
version: 4.4.0
license: MIT
description: >
  财报拆解/季报拆解 v4.0：以议题优先级推进（核心结论→核心议题拆解→基本盘与财务状况核查→论文式研究附录）
  与动态分析透镜为核心，结合三层滚动时间轴（1Q 主重 / 4Q TTM 次之 / 前两年年报定趋势）、
  程序固化计算（五恒等式硬闸+全科单季/TTM/年报对照+比率桥/归属/转固穿透）、电话会 L1.5 原文对账、
  引用定位文末集中，以及 Q1–Q3/W1/W2(STE 100%) 验收。
  触发词：财报拆解、季报拆解、年报拆解、中报拆解、earnings teardown、拆解财报、XX财报怎么看、财报发布后帮我拆一下。
---

# 财报拆解（earnings-teardown）v4.4.0

> **路径约定**：相对本目录；基础层 `../invest-shared/…`（异地设 `INVEST_SHARED_HOME`，缺则 `exit 2`）。
> **定位**：① 开工并行加载 `../invest-shared/analysis-principles/SKILL.md`（异常归因与反易得性偏差/黑箱红线见 `../invest-shared/attribution-protocol.md`）；② **动态分析透镜 + 议题优先级推进**（2–4 核心议题）+ **三层滚动窗口（1Q / 4Q TTM / 2Y-FY）** + **三阶核查路径**；③ **程序算死、论文式 4 段骨架、特例插件化**（`adapters/` 只放硬会计与行业防坑，不固化公司档案）。

## 文档地图

| 分类 | 文件 |
|---|---|
| 需求单与三市场规格 | `data-requirements.md`、`markets/{cn,hk,us}/requirements.md`、`scripts/market_specs.py`、`scripts/validate_market.py` |
| 核心规则（每次必读） | `references/rules-methodology.md`、`references/rules-numeric.md`、`references/report-narrative.md` |
| 模板与示例 | `templates/report-template.md`、`examples/sample-bundle.json`、`examples/cloud-report-sample.md` |
| 应急直提与本机编排 | `references/raw_inputs.md`（无包直提）、`references/local-orchestration.md`（本机运维） |
| 历史判例与变更记录 | `references/archive/cases-1031.md`、`references/archive/cases-1126.md`（禁作当期前提）、`references/CHANGELOG.md` |

## 执行流程（6 步）

> **运行环境分支**：完整本机编排加载 `references/local-orchestration.md`；按最小可移植子集（`cloud-manifest.txt`）独立部署时跳过。

1. **范围、动态透镜与双入口预检**：确立公司/期间/报告类型/币种（非 12 月财年标日历区间）及 2–3 维动态分析重点与对标实体。入口 A 跑 `python3 scripts/validate_market.py <工作目录>/bundle.json`；无包应急入口 B 按 `references/raw_inputs.md` 直提 `raw_inputs.json`。
2. **固化计算与五恒等式硬闸**（禁心算替代）：`python3 scripts/calc_verify.py <工作目录>/bundle.json [--period FY2026Q3] [--json]`，一次出齐五恒等式硬闸（FAIL 即 `exit 1`）、三层滚动窗口、比率桥/归属/转固穿透与 5 年每股自由现金流复利轨。
3. **后台筛题与降序排序**：按 `references/rules-methodology.md` §一锚定基本盘支柱并用 `Q0 → Q1/Q2` 筛出 2–4 个核心议题降序入场，常规业务与次要波动收口第二节（分阶段交互按需加载 `adapters/deep-interactive.md`）。
4. **三阶核查与 L1.5 对账**：用 `scripts/filing_extract.py` 通读本期财报与全部临时公告时间线，走「本期财报+电话会 L1.5 → 历史与口径回溯 → 全球龙头/本土对手/上游上市 L1/产业链」检验竞争假设并执行四段推演链。
5. **论文式 4 段骨架成文**：按 `templates/report-template.md` 与 `references/report-narrative.md` 成文（`核心结论 → 一、核心议题拆解 → 二、基本盘与财务状况核查 → 三、研究附录`，引用集中 `### 3.3`，遵守 STE 紧凑红线），按触发加载下表插件。
6. **门禁验收与收尾**：跑 `python3 scripts/lint_report.py --md <报告.md> --mode local [--html <报告.html>]`（或 `scripts/accept_report.py` 输出侧车 JSON）与 `python3 scripts/check_paths.py --all-docs`，清零全部阻断门与 `W1`/`W2` 告警。

## 行业与场景触发插件（`adapters/`）

| 触发场景（按财报科目与交易特征） | 加载插件 | 核心覆写 |
|---|---|---|
| 非日历财年 / AI 重基建 / 大额股权公允价值扰动（美股科技） | `adapters/us-megacap.md` | 财年标注、OI&E 剔除、融资四问与需求覆盖三率 |
| 含财务子公司 / 吸收存款等类金融科目集团 | `adapters/financial-subsidiary.md` | A 股用 `operating_revenue`、金融滤镜与四科目联动 |
| 强周期股 / 经销制与消费税波动行业 | `adapters/cyclical-and-liquor.md` | 席勒均值、隐性让价三报警器、渠道搬家与消费税节奏 |
| 重仓深度分阶段交互 / 舆情多空分歧扫描 | `adapters/deep-interactive.md` | 两阶段确认分界、外部担忧三分与管理层读数 |
| 归档 ≤30 天同覆盖期快速增量跟踪 | `adapters/incremental-check.md` | 不重写基线，五类必查读数 + 三态判定 |
| 连锁门店 / 点位扩张 / 集中客户同业可比对标 | `adapters/retail-chain-media.md` | 单点产出/店效、同业单季可比与禁用刊例价 |

## 预编译快路径

`../invest-shared/scripts/compile_dossier.py` 调度 `scripts/compile_ring.py` 预跑 `calc_verify.py --json`、`check_transcripts.py` 与 `filing_extract.py` 生成 `brief_teardown.md`；模型按块输出研判（缺口可经 `need_evidence` 补抽 1 轮）；`../invest-shared/scripts/hydrate_report.py --ring teardown` 调度 `scripts/hydrate_ring.py` 回填 `### 3.2`/`### 3.3`、做数值溯源审计并跑 `scripts/lint_report.py --mode local` 等价验收。

> **验收与版本**：全套阻断门（`H1–H8` / `Q1–Q3` / `F3`）与 `W1`/`W2` 告警由 `scripts/lint_report.py` / `scripts/accept_report.py` 自动验收。当前版本见 frontmatter `version`（v4.4.0），演进历史见 `references/CHANGELOG.md`。
