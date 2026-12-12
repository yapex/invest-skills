---
name: earnings-teardown
version: 3.0.1
license: MIT
description: >
  财报拆解/季报拆解 v3.0：以侦探式问题驱动（发现异常→三阶六向雷达逐层破案）与三层滚动时间轴
  （最新单季 1Q 为重 / 近 4 季滚动 TTM 次之 / 前两年年报定趋势，半年报显式拼接去年下半年成 TTM）为核心，
  坚持扣非底色、程序固化计算（五恒等式硬闸+全科单季/TTM/年报对照+比率桥/归属/转固穿透）、电话会 L1.5 原文对账、
  引用定位文末集中与 Q1–Q3/W1 实质门及术语验收。
  触发词：财报拆解、季报拆解、年报拆解、中报拆解、earnings teardown、拆解财报、XX财报怎么看、财报发布后帮我拆一下。
  （初步概览/护城河与买入区间归 3r-framework；纯财务排雷归 risk-scan；单查电话会归 earnings-call-transcript。）
---

# 财报拆解（earnings-teardown）v3.0.1

> **路径约定**：相对本目录（`scripts/…`、`references/…`、`adapters/…`、`data-requirements.md`）；基础层 `../invest-shared/…`（默认同级，异地用 `INVEST_SHARED_HOME`，缺则 `exit 2`）。
> **核心原则**：① **开工必并行加载 `../invest-shared/analysis-principles/SKILL.md`**（来源分级、证据先行、不预设嫌疑人、反向检验、四类沉默、2×2 分栏）；② **侦探式问题驱动 + 三阶六向雷达**（发现异常不流于念表，由本期财报/电话会→纵深历史数据与历史口径→同行/上下游/政策/前向推演逐层破案，一手不够可纳二手但须标清层级）；③ **三层滚动窗口 + 扣非底色**（1Q 单季重边际、4Q TTM 定年化水位、前两年年报定趋势，法定 YTD 退居底层硬闸校验）；④ **程序与表达分离**（先跑脚本算齐与五恒等式校验，再写结论前置 7 节报告，引用定位集中文末）；⑤ **主干极简、特例插件化**（行业/交互变体按需加载 `adapters/<插件>.md`）。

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

1. **Step 1 范围确认与双入口闸门**（分析阶段禁现场拉数；缺关键数暂停回补，写「暂缺」须过三层检索确认）：
   - 先定四要素：公司 / 期间 / 报告类型（Q1/H1/Q3/FY）/ 币种单位（非人民币禁裸 `¥`；非 12 月/52–53 周财年显式标截止日与日历区间）；
   - **入口 A（默认）**：按 `../invest-shared/data-bundle.md` 备包，过 `python3 scripts/validate_market.py <工作目录>/bundle.json`（exit 0）；
   - **入口 B（无包应急）**：按 `references/raw_inputs.md` 直提 `raw_inputs.json`（含当期、上年同期及前两年年报 `FY₋₁/FY₋₂`）喂 `scripts/calc_verify.py`（三市场 blocking 硬闸 + 五恒等式）。
2. **Step 2 固化计算与五恒等式硬闸**（禁止心算或手抄替代）：
   ```bash
   python3 scripts/calc_verify.py <工作目录>/bundle.json [--period FY2026Q3] [--json]
   ```
   模块化引擎（`_calc_core` / `_raw_inputs` / `_identities` / `_quality_checks` / `_rolling_window`）统一完成：**五条会计恒等式硬闸**（锁定法定原值，任一 FAIL 即 `exit 1` 不出报告）、**三层滚动窗口**（全科单季/半年度及单季比率桥、锁定 `YTD+FY₋₁−YTD_prev` 的 TTM 及 TTM 比率桥/DSO/截面隔离、`FY₋₂→FY₋₁→TTM/FY` 三年整年对照）与质量穿透（归属切割/转固监测）。
3. **Step 3 侦探式发现异常、基本盘前置与 Q0/Q1/Q2 筛题**：按 `references/rules-methodology.md` §一先锚 3–5 根基本盘柱子与前两年年报→TTM 斜率，再以 `Q0 十年检验 → Q1 稳定性 / Q2 护城河` 筛出进主场的真异常问题（单季噪音不占主场）；重仓深度单拆或剧烈争议期按需加载 `adapters/deep-interactive.md`。
4. **Step 4 三阶六向雷达破案与原文/电话会核验**：用 `scripts/filing_extract.py` 按结构通读本期财报与临时公告时间线，并严格按 `references/rules-methodology.md` §二执行「**一阶本期财报+电话会 L1.5 对账 → 二阶纵深历史数据与历史口径回溯 → 三阶同行横向（反数据易得性偏差，覆盖全球可比龙头与混业大盘侧证）/上游上市 L1 财报/上下游/政策/前向推演（一手不够可纳交叉核实二手并显式标注）**」逐层破案；存在分部/地区黑箱时禁止打包单因归因并严格隔离 L1 实锤与 L3 推论，缺稿显式声明。
5. **Step 5 有主次成文**：按 `templates/report-template.md` 7 节精简骨架（三层滚动核心表）与 `references/report-narrative.md` 铁律成文（**生意 > 账 > 价**，正文零裸定位、全部精确出处集中文末第六节，英文缩写与内部编号首现必附中文全称与释义），按业务特征加载下表 `adapters/*.md`。
6. **Step 6 实质门验收与收尾**：
   ```bash
   python3 scripts/lint_report.py --md <报告.md> --mode local
   python3 scripts/check_paths.py --all-docs
   ```
   过全部硬门与 `Q1–Q3` 实质门（生成 HTML 后加跑 `--html <报告.html>` 检查 KPI 卡片与图题缩写首现；如需输出 `ACCEPT-<TICKER>.md` 与侧车 JSON，本机改跑 `scripts/accept_report.py --md <报告.md> --out <批次>/ACCEPT-<TICKER>.md`；两者共用 `report_assertions.py` 全部 12 项门禁含 H8 转写留档与 `W1` 术语首现告警）。本机归档与台账核销见 `references/local-orchestration.md`。

---

## 行业与场景触发插件（`adapters/`）

| 触发场景 | 加载插件 | 核心覆写内容 |
|---|---|---|
| 美股大科技 / 非日历财年 / AI 基建 | `adapters/us-megacap.md` | 财年标注、OI&E 公允价值污染剔除、重组重述、融资四问与需求覆盖代理三率 |
| 含财务子公司 / 吸收存款集团 | `adapters/financial-subsidiary.md` | A 股严格用 `operating_revenue`、现金流金融滤镜（改看销售收现比）与四科目联动 |
| 强周期股 / 白酒与经销渠道 | `adapters/cyclical-and-liquor.md` | 席勒 10 年均值估值、隐性让价三报警器、渠道搬家倒算与消费税率节奏判别 |
| 重仓深度交互 / 舆情分歧扫描 | `adapters/deep-interactive.md` | 两阶段确认精查分界线、外部担忧 A/B/C 三分扫描、管理层五维态度读数 |
| 归档 ≤30 天同覆盖期快速跟踪 | `adapters/incremental-check.md` | 不重写基线，五类必查读数 + 维持/待验/已破三态判定 |
| 连锁零售 / 梯媒点位 / 同业运营对标 | `adapters/retail-chain-media.md` | 单点产出/店效与客户行业迁移、同业单季可比、禁用刊例价与高市占自比 |

---

## 验收清单与版本记录

- **报告阻断门与告警门**（`lint_report.py` / `accept_report.py`）：`H1` 结论置顶 · `H3` 带数关键判断 ≥3 · `H4` 未答之问 · `H5` 禁重复评分表与自我修正过程语 · `H7` 证伪表行数齐备且含可观测量化阈值与验证时点 · `H8` 电话会转写留档 · `Q1` 三层滚动定量实质门（季报须含单季+TTM经营定量+同比/前两年对照；半年报豁免拆单季但须含半年度+拼接TTM；年报天然全年即TTM；估值倍数不冒充经营TTM）· `Q2` 一手溯源集中后置文末（正文禁裸文件名/行号/`[call]`，第六节提供精确原文/电话会定位）· `Q3` 沉默与未答闭环 · `W1` 非阻断术语首现告警（扫描 MD 与 `--html` 正文/KPI 卡片/图题中未附中文释义的英文缩写及内部编号）· `F3` 自算留痕（`F2` 仅显式传 `--charts` 缺失时阻断）。
- **版本记录**：当前版本见 frontmatter `version`（v3.0.1），三处必须一致；演进历史见 `references/CHANGELOG.md` 与 git log。

---

> **运行环境**：Python 3.10+ 纯标准库与 `../invest-shared/`；本机工作流适配见 `references/local-orchestration.md`。
