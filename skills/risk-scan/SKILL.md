---
name: risk-scan
version: 1.4.0
license: MIT
description: >
  财报排雷/风险扫描（排雷+排险+排优三位一体）：按 66 条信号规则（Layer 0 硬伤一票否决 / Layer 1 加权评分 / Layer 2 穿透验证）逐条扫描上市公司财报，
  读数据包（../invest-shared/data-bundle.md：L2 结构化序列 + L1 财报原文补位 + market_series 行情），calculators 固化计算（核心利润获现率/经营性资金优势/现金流量肖像/归属结构/收现比/周转率/CAGR/波动率），
  输出风险等级 + 证据引用 + 判断—证伪对照表。触发词：财报排雷、排雷、排险、排优、财务造假排查、财报体检、风险扫描、利润为真吗、利润含金量、偿债、这家公司财报有没有雷、能不能信。
---

# risk-scan — 财报排雷（风险扫描）🔍 v1.4.0

> **路径约定**：本文件内路径一律相对本 skill 目录（`markets/…`、`scripts/…`、`calculators/…`、`references/…`、`examples/…`、`data-requirements.md`）。`../invest-shared/…` 是配套基础层 skill（字段字典、数据包契约、校验器、判断准则），**默认与本 skill 同级安装**；若异地部署，可用环境变量 `INVEST_SHARED_HOME` 覆盖其根目录。
> **定位**：排雷工具，不是选股工具；财报用来排除风险企业，只能证伪，不能证实，不给买卖建议。

### 数据来源层级（一手优先，二手可进但必标）
- **一手 = 公司披露原件**（定期报告与临时公告）：判据数字默认取自财报原文，并标明文件名+行号（PDF/HTML 等无稳定行号原件降级为章节定位 `section`）。
- **能一手自算的必须自算**：凡原文有原始科目即由计算器自算，**禁用二手已算比率**（二手比率仅作交叉对照）。
- **二手 = 其余一切**（L2 结构化序列、电话会、新闻稿、研报）：可入报告，但每处必标【二手·来源】；管理层口径若原文无载，按二手处理。
- **行情数据**：现价/汇率标【行情·日期】与来源，仅作估值与量级核对，禁与财报口径混算。
- 结构化源与原文冲突以原文为准；禁以「字段缺失」拒查原文，真自算不了才标「无法判断」并写明缺项。

## 文件地图

| 分类 | 文件 | 用途 |
|---|---|---|
| 核心判据与规范 | `references/rules-methodology.md` | 三层规则体系（Layer 0/1/2）、防误判清单（11 条）、质量规则（12 条） |
| 核心判据与规范 | `references/output-format.md` | 表达规范（§6.1–§6.8 六档中文/三句话 ≤120 字/倒序/元信息后置）+ 合规 Markdown 报告骨架 |
| 核心判据与规范 | `references/pitfalls-full.md` | 坑点全集（Pitfalls 0–19，含港美股口径、财务子公司与 A 股四口径坑） |
| 专项与排险排优 | `references/industry-red-flags.md`、`references/financial-subsidiary-cashflow.md`、`references/strategic-decline-summary.md` | 非传统制造/消费业态补充排雷点；财务子公司四科目 OCF 还原；主动战略调整 vs 被动下滑矩阵 |
| 三位一体细则 | `references/segments/02-solvency.md`、`references/segments/05-long-term-value.md` | 排险（Step 4.5 偿债指标与阈值）与排优（Step 7.5 100 分制四维评分）细则 |
| 数据需求单 | `data-requirements.md`、`markets/cn/requirements.md`、`markets/hk/requirements.md`、`markets/us/requirements.md` | 通用字段契约与缺失处置总则；A 股 / 港股 / 美股三市场独立需求单 |
| 校验与验收脚本 | `scripts/market_specs.py`、`scripts/validate_market.py`、`scripts/lint_report.py`、`scripts/check_report.py`、`scripts/check_paths.py` | 市场配置与 `INVEST_SHARED_HOME` 解析；按市场路由校验；双模报告 lint（推荐 `--mode local`，兼容历史 `--mode cloud`）；表达验收；文档路径巡检 |
| 固化计算器 | `calculators/run_bundle.py`、`calculators/calc_solvency.py`、`calculators/calc_fin_sub_ocf.py`、`calculators/calc_cash_conversion.py`、`calculators/calc_layer2.py` | 统一入口（一次出齐 7 类指标 + 预检）；偿债能力；财务子公司 OCF 还原；港股收现比自算；Layer 2 穿透 |
| 示例与样例 | `examples/sample-bundle.json`、`examples/cloud-report-sample.md` | 合规 A 股脱敏示例数据包；符合 §6.1–§6.8 且过 `lint_report.py` 的最小规范成稿示范（历史沿用名） |
| 共享基础层 | `../invest-shared/data-bundle.md`、`../invest-shared/standard-fields.json`、`../invest-shared/attribution-protocol.md`、`../invest-shared/charting.md`、`../invest-shared/zg-evidence.md`、`../invest-shared/scripts/validate_bundle.py` | 数据包契约、标准字段字典、归因四级判卷协议、配图三规则、zg 检索契约与基础校验器 |
| 本机编排与版本 | `references/local-orchestration.md`、`references/CHANGELOG.md` | 本机查库闸门/渲染/归档/平台分叉（第三方独立使用可跳过）；版本记录 |

## 一、核心设计与外部引用定位

- **广度 × 深度**：三层信号规则全覆盖（硬伤一票否决 / 加权评分 + C1–C7 组合加分 / Layer 2 深度穿透）× 数据包标准序列 + `calculators/` 固化计算 + 原文定位。**铁律**：每条「关注/不合格」结论必附数据包字段行或原文位置，禁止无证据定性。
- **外部引用定位（建议外部参考，非必选）**：`tutu` 66 条规则库与 `sherlock-audit` 产出物审查技能均属**建议外部参考（非必选）**；独立环境无外部技能时，按 `references/rules-methodology.md` 三层判据表 + `references/segments/` + `scripts/lint_report.py` 即可完整闭环执行。

## 二、触发条件与输入说明

- **触发**：用户要求「财报排雷 / 排雷 / 排险 / 排优 / 财务造假排查 / 财报体检 / 风险扫描 / 利润为真吗 / 利润含金量 / 偿债 / 财报有没有雷 / 能不能信」，或提供公司名+代码、财报原文、财务数据。

| 输入项 | 必填 | 说明 |
|---|---|---|
| 公司名 + 股票代码 | 是 | 如 `贵州茅台 600519` / `腾讯 00700.HK` / `AAPL` |
| 市场类型 | 建议 | `cn` / `hk` / `us`；未注明时按代码推断（6 位数字=A 股，5 位+`.HK`=港股，字母=美股） |
| 数据包与随包材料 | 是 | 按 `data-requirements.md` 与对应 `markets/{cn,hk,us}/requirements.md` 备好的 `bundle.json` 及财报原文/公告清单；用户仅贴财报数据时先整理再开工 |

## 三、执行流程（强制七步 Step 0.5 → Step 7.6）

> 全部三层判据与阈值、防误判清单、质量规则见 `references/rules-methodology.md`；表达细则与合规骨架见 `references/output-format.md`；跨市场与口径坑点 0–19 见 `references/pitfalls-full.md`。

### Step 0.5 — 查库闸门（本机编排见 `references/local-orchestration.md` §一，第三方可跳过）
- 若随包有「上一次排雷报告与跟踪项」，逐条用本期新证据核销旧担忧并显式回应；无旧产出直接跳过。
- 核验新鲜度：`meta.data_through` 须等于目标报告期、`meta.as_of` 为最近交易日，过期先要求回源刷新。

### Step 0 — 七看八问定性扫描（前置，不可跳过）
- **七看财报**：收入增速、扣非与净利差距、经营 CF 与 FCF 自洽、应收/存货/商誉/在建工程占比、货币资金与有息负债匹配、ROE 构成、人均产出与资本开支-折旧匹配。
- **八问非财务**：商业模式、行业位置、竞争壁垒、客户结构、供应商依赖、管理层、治理结构、外部信号（监管/做空/媒体/减持）。非财务异常是财务异常的 **3.7 倍**，发现治理或业务红旗直入 Step 2。

### Step 1 — 读数据包与固化计算（零数据源命令）
```bash
# ① 按 meta.market 自动路由校验（exit 0 才动手；等价于 validate_bundle.py --requirements markets/{cn,hk,us}/requirements.md）
python3 scripts/validate_market.py <工作目录>/bundle.json
# ② 预检或一次出齐 7 类固化指标（--json 结构化输出；含财务子公司集团加 --fin-sub-file）
python3 calculators/run_bundle.py <工作目录>/bundle.json --check-only
python3 calculators/run_bundle.py <工作目录>/bundle.json [--json] [--fin-sub-file <四科目.json>]
```
- 先看 `issues`：本期核心字段（营收/成本/经营 CF/归母净利/总资产/货币资金）缺 → 暂停回补；历史期缺 → 标「无法判断」并写明缺项（总则见 `data-requirements.md` §三）。
- 口径：`0.0` = 已核实为 0、`null` = 取不到（禁填 0 冒充）；A 股分母统一用 `operating_revenue`；港股十年拼接与美股口径见 `data-requirements.md` §四与 `references/pitfalls-full.md`。

### Step 2 — 硬伤红灯检查（Layer 0 一票否决）
- 逐条核查 R019/R020/R021/R046/R047/R050 + 美股额外硬伤（判据全表见 `references/rules-methodology.md`）；任一不合格 → ⛔ 直接排除，但仍完成计分与报告。审计/质押/立案等非标量项必查原文或随包公告，查不到标「无法判断」。
- **公告全表扫描（硬规则）**：不得只看结构化风险事件字段，必须逐条扫报告期内**全部公告标题**的关键词「重大事项／留置／立案／问询／处罚／辞职／免职／停职／调价」，命中即查原文。
- **留置与免职定级（硬规则）**：CFO/财务总监/董秘被留置、免职、停职一律按「非正常离职」判 R047 不合格（不计入 R050 防重复计分）；默认直接排除，仅老板逐案批准可降级为「制度性风险跟踪项」并标「单案例、不外推」。

### Step 3 — 利润表扫描（Layer 1 上半场）
- **价格类归因先取公告原件（硬规则）**：凡用提价/调价解释收入或倒推销量，必须先取当年全部调价公告原件，抄明生效日期、品种规格、价格口径、调整前后数值，禁二手转述。
- **生效天数加权（硬规则）**：部分年度生效的调价须按各价格段**生效天数加权**（多品种按收入占比二次加权），禁用年内累计涨幅直接除收入倒推销量。
- 收入、毛利率、费用率、扣非占比、利润结构四分法全部走 `calculators/`，禁止心算。

### Step 4 — 资产负债表排雷（Layer 1 下半场）
- 扫描应收、存货、商誉、货币资金与存贷双高、在建工程、其他应收、短债长投。
- **业态适配**：互联网/科技/软件、轻资产连锁零售、金融/交易所进入 Step 3/4 前必查 `references/industry-red-flags.md`；不匹配的制造业规则标「不适用」，禁写「通过」。

### Step 4.5 — 排险·偿债能力分析（三位一体之「排险」）
- 由 `calculators/calc_solvency.py`（已并入 `run_bundle.py`）计算短期偿债（现金/速动/流动比率）、资本结构（资产负债率/净负债率）、利息保障倍数、经营现金流覆盖有息负债；阈值细则见 `references/segments/02-solvency.md`。
- **硬红线**：触发「排险」红灯（利息保障 < 1 或经营现金流覆盖持续为负等）→ **与 Layer 0 硬伤同等效力，⛔ 直接排除**；结果并入第六节排险小节。

### Step 5 — 现金流交叉验证（Layer 1 + Layer 2）
- 净现比、销售收现比（港股间接法用 `calculators/calc_cash_conversion.py` 自算，禁用二手自带比率）、FCF、现金流量肖像八型、核心利润获现率、经营性资金优势、归属结构匹配（R065+）、透支分红、母子报表交叉验证；核心计算统一走 `calculators/calc_layer2.py` 与 `calculators/run_bundle.py`。
- 含财务子公司的集团先按 `references/financial-subsidiary-cashflow.md` 与 `calculators/calc_fin_sub_ocf.py` 四科目还原主业 OCF，再重算归因（见 `references/pitfalls-full.md` 坑点 15）。

### Step 5b — 财报原文穿透验证（异常信号必查）
- **归因程序**：统一遵循 `../invest-shared/attribution-protocol.md`（数据/解释切开、命题清单化、四级判卷、换尺子核验）。
- 数据缺口或异常信号触发时回原文核实；检索主通道 `zg`（契约见 `../invest-shared/zg-evidence.md`，语义问句兼查附注与管理层毛利率等叙事段）；PDF/HTML 等无行号原件用章节定位（`section`）。

### Step 6 — 排险定性（营收/利润下滑时触发）
- 加载 `references/strategic-decline-summary.md` 六项证据矩阵区分**主动战略调整**（≥4 项=积极信号）vs **被动市场下滑**（≥4 项=风险信号）；3:3 混合需继续核验。

### Step 7 — 综合评分与报告输出
- 汇总疑点 + 加权计分 + 组合加分 C1–C7 + 三大前提 + Layer 2 穿透，严格按 `references/output-format.md` 输出 **Markdown 报告（唯一真源，禁直接产 HTML）**；配图规范见 `../invest-shared/charting.md`，示范见 `examples/cloud-report-sample.md`。

### Step 7.5 — 排优·长期价值评分（可选）
- 三件套模式下默认跳过（交由 `3r-framework` 评估）；仅单独触发「排优」或排雷+排险双通过后按 `references/segments/05-long-term-value.md` 执行 100 分制四维评分（增长 25 / 稳定 35 / 可理解 20 / 周期 20），并入第九节；高分仅说明长期质量，不构成买入建议。

### Step 7.6 — 交付前验收与产出物审查（硬门，不可跳过）
```bash
python3 scripts/lint_report.py --md <报告.md> --mode local   # 推荐本机/容器模式（含脚本留痕；CLI 缺省兼容历史 --mode cloud）
python3 scripts/check_report.py <报告.md>                   # 表达规范逐条验收，非 0 不得交付
```
- 顺序固定：**格式与自动 lint → 产出物审查 → 归档/交付**；`sherlock-audit` 为**建议外部参考（非必选）**，无外部技能时跑 `scripts/lint_report.py` + 人工过 A→B→C→F→D→E 即可闭环（必查「判断—证伪对照表」与归因备选排除），有缺陷修完复扫清零再交付。

## 四、检查点、执行模式与归档

- **检查点**：⚠️ **Checkpoint 1**（数据包校验失败或本期核心字段缺失 → 暂停报缺口等决策）；✅ **Checkpoint 2**（全流程完成后展示报告，询问是否存档）。造假与排险异常属正常分析内容，不中断。
- **执行模式**：默认串行（Step 0→7.6）；Step 2–5 相互独立，可选并行分头扫描后主代理汇总。
- **归档与平台适配**：本机存档、HTML 渲染、知识库归档与双平台分叉见 `references/local-orchestration.md`（第三方独立使用可跳过）。每次改本 skill 须跑 `python3 scripts/check_paths.py --all-docs`，`MISS=0` 才提交。

---

> **版本记录**：`references/CHANGELOG.md`（当前 v1.4.0）。
