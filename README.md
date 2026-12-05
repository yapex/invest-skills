# invest-skills

投资分析 **agent skill** 仓库。五个 skill，一套数据契约（4 个沙箱兼容的分析/基础 skill + 1 个本机联网数据生产者）：

| skill | 做什么 | 运行环境 | 需求单（必需 / 可选字段） | `market_series` 行情序列 |
|---|---|---|---|---|
| [`skills/invest-shared`](skills/invest-shared/SKILL.md) | **基础层**：标准字段字典、数据包契约与校验器（含 `market_series` 日 / 周 / 月序列段）、判断准则、估值口径。纯 Python 标准库 | 双端（本机 / 云端沙箱） | —（定义契约） | 定义契约 |
| [`skills/earnings-teardown`](skills/earnings-teardown/SKILL.md) | **财报拆解**：对已发布的季报 / 中报 / 年报做结论前置、问题驱动的逐项拆解（12 类证据全覆盖、自算核验、管理层解释须引原文） | 双端（本机 / 云端沙箱） | 35 / 25 | 不要求（只要 `as_of` 时点 `close`） |
| [`skills/risk-scan`](skills/risk-scan/SKILL.md) | **财报排雷**：66 条信号规则（Layer 0 硬伤一票否决 / Layer 1 加权评分 / Layer 2 穿透验证），输出风险等级 + 证据引用 + 判断—证伪对照表 | 双端（本机 / 云端沙箱） | 42 / 36 | `close` ≥60 点，日 / 周 |
| [`skills/3r-framework`](skills/3r-framework/SKILL.md) | **3R 穿透与估值**：right business / people / price 十年序列判卷，输出带买入区间 + 卖出三线的报告（只给区间不给 BUY/SELL）；**含 G3 三分式估值模块**（`scripts/g3_valuation.py`、`references/g3-valuation.md`）与**可选离线出图**（`templates/charts/render_charts.py`，matplotlib） | 双端（本机 / 云端沙箱） | 17 / 39 | `close` + `pe_ttm` 各 ≥60 点，日 / 周 / 月 |
| [`skills/data-pipeline`](skills/data-pipeline/SKILL.md) | **本机联网数据生产者（V2 Filings-First）**：L1 财报核心（CNINFO/HKEX 全三大表解析 + SEC XBRL L1 + 港股原币归位防 HKD 污染 + L1/L2 对账告警）→ L1.5 电话会索引 → L2 行情与兜底，支持 `--symbols` 并发构建与延迟基准，按契约产出 `bundle.json` + `manifest.json`，零 `acorn` 依赖 | **仅本机联网**（自带 `pyproject.toml` 由 `uv` 独立管理，不进云端沙箱） | —（上游生产者） | 生产 `close`（不复权增量拼接）与 `pe_ttm` |

以上数字均实测：标准字段表 [`standard-fields.json`](skills/invest-shared/standard-fields.json) **82 个**（利润表 29 / 资产负债表 38 / 现金流量表 9 / 行情与股本 6，全是原始科目，比率不进表）；需求单数字取自各 skill `data-requirements.md` 的 ```json 块，其中 `risk-scan` 与 `3r-framework` 各有 2 个 A 股专属必需项（`markets: ["cn"]`），港美股不强制。

**核心设计：业务 skill 不碰数据源。** 每个 `data-requirements.md` 只声明要哪些标准字段、最少几期、要不要同比基期、要不要 `market_series` 行情序列；谁准备数据、从哪准备，与它无关。任何 Agent 只要能按 [`data-bundle.md`](skills/invest-shared/data-bundle.md) 准备出一个数据包（JSON，字段名用标准名，`0.0` = 确认为零、`null` = 取不到并在 `issues` 登记），就能跑三个业务 skill。

```
invest-skills/
├── README.md  LICENSE(MIT)
├── tools/                     build_report_html.py（交付层可选工具：出图 → md2html → base64 内嵌）
└── skills/                    五个目录默认保持兄弟关系（基础层位置可用 INVEST_SHARED_HOME 覆盖）
    ├── invest-shared/         基础层（纯标准库）
    │   ├── SKILL.md           是什么、怎么用、边界、运行环境硬约束
    │   ├── cloud-manifest.txt 云端最小交付集（15 项，与三子 skill 配套打包）
    │   ├── standard-fields.json 82 个标准字段（标准名 / 中文名 / 所属表 / 来源层级 / 外部别名）
    │   ├── data-bundle.md     数据包契约（人读）：fields + market_series + issues + 需求单格式 + 校验器退出码
    │   ├── scripts/           validate_bundle.py、bundle_io.py、shared_locator.py、market_base.py、path_checker.py、report_lint.py …
    │   ├── analysis-principles/  判断准则（来源等级 L1/L2/L3 的权威定义）、valuation-params.md 估值口径
    │   ├── tests/             220 单测（含契约、底座定位、三大引擎、联合云端清单、仓内卫生）
    │   └── paths.py, platform.toml, archiving.md, charting.md …  本机工作流适配，第三方可忽略
    ├── earnings-teardown/     财报拆解
    │   ├── SKILL.md           方法论与流程（路径相对本目录；跨 skill 写 ../invest-shared/…）
    │   ├── data-requirements.md 需求单：35 必需 / 25 可选 + 非标量材料 + 缺失处置（分市场见 markets/）
    │   ├── scripts/           calc_verify.py（--period 自算核验）、accept_report.py、validate_market.py、lint_report.py、check_paths.py …
    │   ├── examples/          sample-bundle.json、cloud-report-sample.md
    │   ├── profiles/          公司画像（口径陷阱、拆分框架、对照组）
    │   ├── references/        local-orchestration.md（本机编排）… ；templates/ report-template.md
    │   └── tests/             243 单测（pytest）
    ├── risk-scan/             财报排雷
    │   ├── SKILL.md  data-requirements.md（42 必需 / 36 可选 + market_series.close；分市场见 markets/）
    │   ├── calculators/       run_bundle.py 统一入口：7 类固化指标（CAGR / 周转率 / 收现比 / Layer 2 / 波动率 / 偿债 / 财务子公司 OCF，pandas + numpy）
    │   ├── scripts/           validate_market.py、lint_report.py、check_report.py、check_paths.py
    │   ├── references/        rules-methodology.md、output-format.md、segments/、local-orchestration.md …；examples/
    │   └── tests/             142 单测（pytest）
    ├── 3r-framework/          3R 穿透与估值（含 G3）
    │   ├── SKILL.md  data-requirements.md（17 必需 / 39 可选 + market_series.close / pe_ttm；分市场见 markets/）
    │   ├── scripts/           固化计算器直接吃 bundle.json：run_3r_check.py、gold_content / pe_percentile / buyback_percentile /
    │   │                      roiic / market_position / consistency / dcf_scenario / g3_valuation / validate_market / lint_report / check_paths …
    │   ├── templates/charts/  render_charts.py、build_pe_series.py：可选离线出图（matplotlib + numpy）
    │   ├── references/        g3-valuation.md、pitfalls-full.md、local-orchestration.md …；cases/ examples/
    │   └── tests/             158 单测（pytest）
    └── data-pipeline/         本机联网数据生产者（V2 Filings-First；不进云端沙箱，自带 pyproject.toml 由 uv 独立管理，零 acorn 依赖）
        ├── SKILL.md  pyproject.toml  uv.lock
        ├── scripts/           data_pipeline.py（8 子命令 CLI）、bench_pipeline.py（延迟基准）、core/、providers/（14 源）、builders/、storage/、tools/、check_paths.py
        ├── references/        architecture.md、providers.md、bundle-mapping.md、storage-layout.md、pitfalls.md
        ├── examples/          sample-manifest.json
        └── tests/             139 单测（uv run --project skills/data-pipeline pytest）
```

## 运行环境与依赖白名单

- **Python 3.10+**（禁 3.11+ 特性：`tomllib`、`datetime.UTC`、`StrEnum` 等）。
- 业务脚本只允许 **标准库 + 沙盒预装 5 库**：`pandas` / `numpy` / `scipy` / `matplotlib` / `openpyxl`；**禁 `pyyaml`（`import yaml`）**及其他第三方包。当前实际用到：`pandas` / `numpy`（`risk-scan/calculators/`）、`matplotlib`（`3r-framework/templates/charts/`，可选）；`invest-shared` 与 `earnings-teardown` 纯标准库。
- 数据交换统一 **JSON**：数据包、需求单（Markdown 里的 ```json 块）、随包材料（公告标题全表、回购流水等）都是 JSON；没有 YAML、没有 CSV。
- 仓库根不带 `pyproject.toml` / `uv.lock`；沙箱 4 skill（`invest-shared` / `earnings-teardown` / `risk-scan` / `3r-framework`）必须通过 `uv run --isolated --no-project --python 3.10 [--with …]` 复现云端沙箱环境——**三个参数缺一不可**，漏 `--no-project` 会读项目依赖、漏 `--python 3.10` 测不出 3.11+ 语法问题（详见 `AGENTS.md` §三）；**环境没有 uv 时，等价于用对应版本的 `python3` 直跑**（依赖自行装齐，见上条白名单）。
- 本机联网生产者 `skills/data-pipeline/` 自带独立 `pyproject.toml` / `uv.lock`（`httpx` / `pymupdf` / `html2text` / `zhconv`），统一通过 `uv run --project skills/data-pipeline ...` 运行，不进入云端沙箱。

## 装到你的 Agent

skill 遵循 [Agent Skills](https://agentskills.io) 约定（`SKILL.md` + `name` / `description` frontmatter），三种装法任选：

```bash
# 1) 通用：skills.sh CLI（装到 ~/.agents/skills/，四个 skill 一起装）
npx skills add YaPEX/invest-skills -g

# 2) Hermes：把仓库根加进 external_dirs（<hermes-home>/config.yaml，默认 ~/.hermes/config.yaml）
skills:
  external_dirs:
    - /path/to/invest-skills

# 3) 手动：把 skills/ 下四个目录整个复制到你的 skills 目录（必须保持兄弟关系）
```

## 给 Agent 的使用说明（hermes 或任何 Agent）

**一句话**：这些 skill 不取数。你——或你的数据管线——按契约准备一个 JSON 数据包，skill 负责校验、计算、按方法论成文。

**读的顺序**

1. 本 README：知道有三个业务 skill（拆解 / 排雷 / 3R）和一个基础层
2. 用哪个业务 skill，就读它的 `SKILL.md`（方法论 + 流程）和 `data-requirements.md`（要哪些字段、几期、缺了怎么处置）
3. 准备数据前读 [`skills/invest-shared/data-bundle.md`](skills/invest-shared/data-bundle.md)：包的结构、期间键（年报按财年**结束日**所在年落 `YYYYFY`）、`0.0` vs `null`、来源层级；字段名对照 [`standard-fields.json`](skills/invest-shared/standard-fields.json) 的标准名与别名表
4. 开工前同时加载 [`skills/invest-shared/analysis-principles/SKILL.md`](skills/invest-shared/analysis-principles/SKILL.md)：来源等级 L1 / L2 / L3 与判断准则的权威定义，业务 skill 只引用不复述

**一次完整的跑法**

```
备包（数据包 JSON + 非标量随包材料）
  → python3 skills/invest-shared/scripts/validate_bundle.py bundle.json --requirements skills/<skill>/data-requirements.md   # exit 0 才动手
  → 读 issues，按需求单「缺失处置」决定降级还是补数
  → 跑该 skill 的计算脚本（直接吃包，如 calc_verify.py bundle.json --period 2026Q3），不手抄数字进命令行
  → 按 SKILL.md 的骨架成文（Markdown 是唯一真源）
  → 有报告检查脚本的跑一遍：earnings-teardown/scripts/accept_report.py、risk-scan/scripts/check_report.py
  → 交付 Markdown
```

**路径**：所有路径相对各自 skill 目录；四个目录必须保持兄弟关系（业务 skill 以 `../invest-shared/…` 引用基础层）。

**不要做的**：往 skill 里加取数命令或外部字段名（硬约束，`grep` 守门）；用 0 冒充缺失；把模型记忆里的数字当数据；盘中跑行情类断言。

**hermes 专属**

- 加载方式：`<hermes-home>/config.yaml`（默认 `~/.hermes/config.yaml`）→ `skills.external_dirs` 加入本仓库根路径。hermes 会递归扫描所有含 `SKILL.md` 的目录，`invest-shared/analysis-principles/` 也会被列成一个 skill，这是预期行为。
- **切换时注意同名冲突**：如果 `external_dirs` 里还有包含同名 `earnings-teardown` / `risk-scan` / `3r-framework` / `shared` 的旧目录，hermes 会看到两套。先把旧目录移出扫描范围（或改名），再加本仓库。
- `references/local-orchestration.md`（每个业务 skill 一份）是作者本机的编排说明：Hermes / WorkBuddy 子代理派发、`$INVEST_TMP` 工作目录、vault 归档、HTML 渲染。**你的环境没有这套东西就忽略它**，按 SKILL.md 主流程走；要用的话先读 `skills/invest-shared/platform-adapters.md`，`$INVEST_TMP` 等路径由 `skills/invest-shared/paths.py` + `platform.toml` 解析，可用环境变量覆盖。

## 快速上手 / 验收命令

```bash
# 1) 校验示例包：拿各自的需求单校验各自的示例包，三个都应 "0 ERROR, 0 WARN, 0 缺口"（exit 0）
#    故意删一个必需字段 / 删 market_series 某条 → exit 1 并报缺哪个；缺但在 issues 登记 → exit 0，缺口照打
for s in earnings-teardown risk-scan 3r-framework; do
  uv run --python 3.10 --isolated python skills/invest-shared/scripts/validate_bundle.py \
    skills/$s/examples/sample-bundle.json --requirements skills/$s/data-requirements.md
done

# 2) 计算工具直接读包，不让模型手抄数字
uv run --python 3.10 --isolated python skills/earnings-teardown/scripts/calc_verify.py \
  skills/earnings-teardown/examples/sample-bundle.json --period 2026Q3      # 单季倒算 / YoY / 毛利率 / FCF / 股数勾稽（不传 --period 用 meta.data_through）
uv run --isolated --no-project --python 3.10 --with pandas --with numpy --with scipy \
  python skills/risk-scan/calculators/run_bundle.py skills/risk-scan/examples/sample-bundle.json   # 7 类固化指标一次出齐
uv run --isolated --no-project --python 3.10 python skills/3r-framework/scripts/gold_content.py \
  skills/3r-framework/examples/sample-bundle.json                           # 3.1–3.5 含金量自算（其余计算器见其 data-requirements.md §五）

# 3) 路径指针检查（全文档巡检）：四个 skill 均应 SUMMARY: OK=… MISS=0
for s in earnings-teardown risk-scan 3r-framework data-pipeline; do
  uv run --isolated --no-project --python 3.10 python skills/$s/scripts/check_paths.py --all-docs | tail -1
done

# 4) 沙箱 4 skill 测试：Python 3.10 隔离环境，只装白名单依赖（220 + 243 + 142 + 158 = 763）
uv run --isolated --no-project --python 3.10 \
  --with pytest --with pandas --with numpy --with matplotlib --with openpyxl \
  python -m pytest skills/invest-shared skills/earnings-teardown skills/risk-scan skills/3r-framework -q

# 5) data-pipeline 本机测试、环境体检与延迟基准（独立 uv 项目，139 passed；全仓合计 902 passed）
uv run --project skills/data-pipeline pytest skills/data-pipeline/tests/ -q
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py doctor
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/bench_pipeline.py sh600519 hk00700 usAAPL --no-cache
```

数据包长什么样、怎么填：先读 [`skills/invest-shared/data-bundle.md`](skills/invest-shared/data-bundle.md) §1 的示例（含 `market_series`），再对照 [`standard-fields.json`](skills/invest-shared/standard-fields.json) 的别名表做映射；各 skill 要哪些期次、缺了怎么处置，看它的 `data-requirements.md`。

## 已知局限

- 分部收入表、产销量、公告标题全表、电话会 transcript 这类**非标量数据不进数据包**，按各 skill `data-requirements.md`「非标量随包材料」另附，校验器不管它们。
- 作者本机工作流的适配第三方不需要：`invest-shared/` 里 `paths.py`、`platform.toml`、`archiving.md`、`charting.md`、`triage-*.md`、`scripts/triage_check.py` 等；各业务 skill 的 `references/local-orchestration.md`（Hermes / WorkBuddy 派发、vault 归档、HTML 渲染）；`tools/build_report_html.py`（交付层可选工具，依赖外部 `md2html` 脚本，只交 Markdown 可跳过）。
- 3R 的出图是可选离线能力：没有 matplotlib 的环境跳过，只交 Markdown。

## License

[MIT](LICENSE)
