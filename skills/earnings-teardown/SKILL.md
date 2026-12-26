---
name: earnings-teardown
version: 4.3.0
license: MIT
description: >
  财报拆解/季报拆解 v4.0：以议题优先级推进（核心结论→核心议题拆解→基本盘与财务状况核查→论文式研究附录）
  与动态分析透镜（当期商业模式 × 变化阶段 × 关键博弈）为核心，结合三层滚动时间轴（1Q 主重 / 4Q TTM 次之 / 前两年年报定趋势）、
  程序固化计算（五恒等式硬闸+全科单季/TTM/年报对照+比率桥/归属/转固穿透）、电话会 L1.5 原文对账、
  引用定位文末集中，以及 Q1–Q3/W1 缩写首现/W2 中文 STE 100% 表达验收。
  触发词：财报拆解、季报拆解、年报拆解、中报拆解、earnings teardown、拆解财报、XX财报怎么看、财报发布后帮我拆一下。
  （初步概览/护城河与买入区间归 3r-framework；纯财务排雷归 risk-scan；单查电话会归 earnings-call-transcript。）
---

# 财报拆解（earnings-teardown）v4.3.0

> **路径约定**：相对本目录（`scripts/…`、`references/…`、`adapters/…`、`data-requirements.md`）；基础层 `../invest-shared/…`（默认同级，异地用 `INVEST_SHARED_HOME`，缺则 `exit 2`）。
> **核心原则**：① **开工必并行加载 `../invest-shared/analysis-principles/SKILL.md`**（来源分级、证据先行、不预设嫌疑人、反向检验、四类沉默、2×2 分栏、STE 100% 表达规范）；② **动态分析透镜 + 议题优先级驱动**（按当期财报结构确立分析重点与可比对手，在后台完成 Q0/Q1/Q2 筛题，按对护城河与长期商业价值重要度降序推进 2–4 个核心议题）；③ **三阶核查路径 + 三层滚动窗口**（1Q 单季重边际、4Q TTM 定年化水位、前两年年报定趋势，法定 YTD 退居底层硬闸；从本期财报与电话会→历史纵深→全球可比龙头/上游 L1/产业链逐层检验竞争性假设）；④ **程序与表达分离 + 中文 STE 100% 规范**（先跑脚本算齐与五恒等式校验，再写论文式 4 段报告；数据表格仅作论证证据，长句 `≤5%`、主动句去「被」字与弱动词、零黑话比喻、引用集中 `### 3.3`）；⑤ **主干极简、特例插件化**（`adapters/` 仅保留硬会计与行业防坑触发器，不写死公司档案或固定对手名单）。

## 文档地图

| 分类 | 文件 | 触发时机 |
|---|---|---|
| 需求单与三市场规格 | `data-requirements.md`、`markets/{cn,hk,us}/requirements.md`、`scripts/market_specs.py`、`scripts/validate_market.py` | Step 1 契约预检必跑 |
| 方法论与口径规则 | `references/rules-methodology.md`、`references/rules-numeric.md`、`references/report-narrative.md` | 每次必读（3 份核心） |
| 报告模板与示例 | `templates/report-template.md`、`examples/sample-bundle.json`、`examples/cloud-report-sample.md` | 成文与校验对照 |
| 应急直提与本机编排 | `references/raw_inputs.md`（无包原文直提）、`references/local-orchestration.md`（本机查库/批量/渲染/归档） | 按需加载 |
| 归档与版本记录 | `references/archive/cases-1031.md`、`references/archive/cases-1126.md`、`references/archive/profiles/README.md`、`references/CHANGELOG.md` | 历史留档（禁作当期前提） |

---

## 执行流程（6 步）

> **运行环境分支**：完整本机编排加载 `references/local-orchestration.md`；按最小可移植子集（`cloud-manifest.txt`）独立部署时跳过。

1. **Step 1 范围确认、动态透镜与双入口闸门**（分析阶段禁现场拉数；缺关键数暂停回补，写「暂缺」须过三层检索确认）：
   - 先定四要素：公司 / 期间 / 报告类型（Q1/H1/Q3/FY）/ 币种单位（非人民币禁裸 `¥`；非 12 月/52–53 周财年显式标截止日与日历区间），并按当期财报结构确立 2–3 维动态分析重点与可比对手；
   - **入口 A（默认）**：按 `../invest-shared/data-bundle.md` 备包，过 `python3 scripts/validate_market.py <工作目录>/bundle.json`（exit 0）；
   - **入口 B（无包应急）**：按 `references/raw_inputs.md` 直提 `raw_inputs.json`（含当期、上年同期及前两年年报 `FY₋₁/FY₋₂`）喂 `scripts/calc_verify.py`（三市场 blocking 硬闸 + 五恒等式）。
2. **Step 2 固化计算与五恒等式硬闸**（禁止心算或手抄替代）：
   ```bash
   python3 scripts/calc_verify.py <工作目录>/bundle.json [--period FY2026Q3] [--json]
   ```
   模块化引擎（`_calc_core` / `_raw_inputs` / `_identities` / `_quality_checks` / `_rolling_window`）统一完成：**五条会计恒等式硬闸**（锁定法定原值，任一 FAIL 即 `exit 1` 不出报告）、**三层滚动窗口**（全科单季/半年度及单季比率桥、锁定 `YTD+FY₋₁−YTD_prev` 的 TTM 及 TTM 比率桥/DSO/截面隔离、`FY₋₂→FY₋₁→TTM/FY` 三年整年对照）、质量穿透（归属切割/转固监测）与**复利轨及护城河状态核验**（营收/自由现金流/防拆股缩股率/每股自由现金流年化增速与 `INTACT/WATCH/BROKEN` 跟踪状态建议，可选 `--anchor-period` 对账前环假设）。
3. **Step 3 异常筛题与优先级排序（后台筛选）**：按 `references/rules-methodology.md` §一先锚定 3–5 根基本盘支柱与 `FY₋₂→FY₋₁→TTM` 斜率，再以 `Q0 长期检验 → Q1 稳定性 / Q2 护城河` 在后台筛出 2–4 个进主场的核心议题并按重要度降序排列；无异常的常规业务与单季噪音降级收口至正文第二节（`## 二、基本盘与财务状况核查`）。重仓深度分阶段交互按需加载 `adapters/deep-interactive.md`。
4. **Step 4 三阶核查与竞争性假设检验**：用 `scripts/filing_extract.py` 通读本期财报与临时公告时间线，并按 `references/rules-methodology.md` §二执行「**一阶本期财报+电话会 L1.5 对账 → 二阶历史数据与口径回溯 → 三阶全球可比龙头/本土对手/混业大盘侧证（反数据易得性偏差）/上游上市 L1 财报/下游/前向推演（一手不够可纳交叉核实二手并显式标 `【L3-核】`）**」；逐个议题按「`异动起点 → 核查路径与假设检验（已排除/已证实/方向成立/披露缺口） → 分层判断与护城河含义 → 延伸关注点`」展开，存在披露缺口时禁止打包单因归因并严格隔离 L1 实锤与 L3 推论，缺稿显式声明。
5. **Step 5 论文式 4 段骨架与 STE 100% 成文**：按 `templates/report-template.md` 四段结构与 `references/report-narrative.md` 九条表达铁律成文（正文以「核心结论 → 一、核心议题拆解 → 二、基本盘与财务状况核查」推进，证伪/沉默登记与完整底表放「三、研究附录」，全部精确出处与自算记录集中文末 `### 3.3`；英文缩写首现附中文释义，全篇遵循中文 STE 100% 短句主动无黑话规范），并按会计/行业触发特征按需加载下表 `adapters/` 插件。
6. **Step 6 实质门 + STE 验收与收尾**：
   ```bash
   python3 scripts/lint_report.py --md <报告.md> --mode local
   python3 scripts/check_paths.py --all-docs
   ```
   过全部硬门、`Q1–Q3` 实质门与 `W1`/`W2` 告警清零（生成 HTML 后加跑 `--html <报告.html>` 检查 KPI 卡片、表格与 SVG 图表的 `W1-HTML` / `W2-HTML`；如需输出 `ACCEPT-<TICKER>.md` 与侧车 JSON，本机改跑 `scripts/accept_report.py --md <报告.md> --out <批次>/ACCEPT-<TICKER>.md`；两者共用 `report_assertions.py` 全部 13 项门禁含 H8 转写留档与 `W1`/`W2`）。本机归档与台账核销见 `references/local-orchestration.md`。

---

## 行业与场景触发插件（`adapters/`）

> **插件定位边界**：以下插件仅作为**硬会计口径与特殊行业防坑触发器**，不固化公司档案，也不写死长期竞品名单；商业模式与对标实体每期由「动态分析透镜」现选。

| 触发场景（按财报科目与交易特征） | 加载插件 | 核心覆写内容 |
|---|---|---|
| 非日历财年 / AI 重基建 / 大额股权公允价值扰动（美股科技） | `adapters/us-megacap.md` | 财年标注、OI&E 公允价值污染剔除、重组重述、融资四问与需求覆盖代理三率 |
| 含财务子公司 / 吸收存款等类金融科目集团 | `adapters/financial-subsidiary.md` | A 股严格用 `operating_revenue`、现金流金融滤镜（改看销售收现比）与四科目联动 |
| 强周期股 / 经销制与消费税波动行业 | `adapters/cyclical-and-liquor.md` | 席勒 10 年均值估值、隐性让价三报警器、渠道搬家倒算与消费税率节奏判别 |
| 重仓深度分阶段交互 / 舆情多空分歧扫描 | `adapters/deep-interactive.md` | 两阶段确认精查分界线、外部担忧 A/B/C 三分扫描、管理层态度读数 |
| 归档 ≤30 天同覆盖期快速增量跟踪 | `adapters/incremental-check.md` | 不重写基线，五类必查读数 + 维持/待验/已破三态判定 |
| 连锁门店 / 点位扩张 / 集中客户同业可比对标 | `adapters/retail-chain-media.md` | 单点产出/店效与客户行业迁移、同业单季可比、禁用刊例价与高市占自比 |

---

## 预编译快路径（Compiled Fast-Path）

支持 `Wave 2` 预编译快路径（保留 `v4.2.1` 四段骨架、`Q1–Q3` 实质门与 `W1`/`W2` 中文 STE 100% 门禁零放宽）：
1. `../invest-shared/scripts/compile_dossier.py` 调度本技能 `scripts/compile_ring.py`，一次跑完 `calc_verify.py --json` 三层滚动计算、`check_transcripts.py` 与 `filing_extract.py` 摘要提取（并可接收 Wave 1 `3r`/`risk-scan` 输出作前缀提示），输出含 `W2` 写法红线的 `brief_teardown.md` 与 `precalc_teardown.json`。
2. 模型直接基于简报输出 `<!-- BLOCK: ... -->` 分段研判（重点保留动态分析透镜、核心议题竞争性假设检验及 STE 100% 短句主动表意），如有未预抽异常可通过 `need_evidence` 发起单轮本地补抽。
3. `../invest-shared/scripts/hydrate_report.py --ring teardown` 调度 `scripts/hydrate_ring.py` 组装 `核心结论 → 一、核心议题拆解 → 二、基本盘与财务状况核查 → 三、研究附录`，自动生成 `### 3.2` 三层滚动底表与 `### 3.3` 引用定位表，执行 `audit_numeric_grounding` 与 `scripts/lint_report.py --mode local` 验收全部 13 项硬门与 `W1`/`W2` 零违规。

---

## 验收清单与版本记录

- **报告阻断门与告警门**（`lint_report.py` / `accept_report.py`）：`H1` 结论置顶（兼容 `## 核心结论` 与 `## 结论`）· `H3` 带数关键判断/议题（v4 核心结论 ≥2 条且 ≥2 条定量；v3 `## 结论` ≥3 条）· `H4` 未答之问 / 核心未决事项 · `H5` 禁重复评分表与自我修正过程语 · `H7` 证伪表行数齐备（不计同节沉默表）且含可观测量化阈值与验证时点 · `H8` 电话会转写留档 · `Q1` 三层滚动定量实质门（1Q/H1/FY + 经营 TTM + 同比/前两年对照；反估值倍数绕过）· `Q2` 一手溯源集中后置文末 `### 3.3`/`## 六、`（正文及 3.1/3.2 禁裸文件名/行号/`[call]`）· `Q3` 沉默与未答闭环 · `W1` 术语首现告警 · `W2` 中文 STE 100% 简洁主动表达告警（`lint_report.py --html` 同步扫 `W1-HTML` / `W2-HTML`）· `F3` 自算留痕（`F2` 仅显式传 `--charts` 缺失时阻断）。
- **版本记录**：当前版本见 frontmatter `version`（v4.3.0），三处必须一致；演进历史见 `references/CHANGELOG.md` 与 git log。

---

> **运行环境**：Python 3.10+ 纯标准库与 `../invest-shared/`；本机工作流适配见 `references/local-orchestration.md`。
