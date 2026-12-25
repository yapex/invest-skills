---
name: invest-shared
version: 1.6.0
description: >
  投资业务 skill（财报拆解 / 排雷 / 3R / G3）的基础共享层：标准字段字典、数据包契约与校验器、
  判断准则、估值口径。业务 skill 只声明需要哪些标准字段，不关心数据从哪来；
  纯 Python 标准库，零第三方依赖。
author: YaPEX % AI
license: MIT
metadata:
  hermes:
    tags: [投资, 共通层, 字段字典, 数据包, 校验器]
---

# invest-shared：投资分析基础层

> **路径约定**：相对本目录（`scripts/…`、`standard-fields.json`）。业务 skill 以 `../invest-shared/…` 引用（默认同级安装；异地用 `INVEST_SHARED_HOME` 指向本目录或 `scripts/`）。
> **单向依赖**：**shared** ← **业务 skill** ← **生产者**（本机专属）。本层与业务 skill 严禁出现数据源名、取数命令、外部字段名或本机绝对路径。

## 一、目录清单

| 文件 | 作用 |
|---|---|
| `standard-fields.json` | 82 个原始科目唯一字典（资产负债 38 / 利润 29 / 现金流 9 / 行情股本 6）：标准名、中文名、所属表、允许来源层级、别名 |
| `data-bundle.md` | 数据包与 `market_series` / `raw_inputs` 契约、单位/期间/来源、`0.0` vs `null`、`issues` |
| `cloud-manifest.txt` | 最小可移植子集清单（历史沿用名；含三大业务 skill 在无本机编排下跑通 `validate_market.py` 与 `lint_report.py` 的共享文件） |
| `scripts/shared_locator.py` | `INVEST_SHARED_HOME` 定位与隔离加载 |
| `scripts/validate_bundle.py` | 校验数据包结构、字段、累计/单位、来源层级、需求单、`issues`、`market_series` |
| `scripts/bundle_io.py` | 读写、合并数据包（只填 `null` 不覆盖有值）、取排序 `series` / `market_series` |
| `scripts/market_base.py` | 三市场（CN/HK/US）辅助与 `validate_market.py` 路由引擎 |
| `scripts/report_lint.py` | 报告 lint CLI（支持 `--html` 与可选 `with_ste`）、通用 Markdown 解析、共用 `W1` 告警（`check_w1_abbreviations`/`--check-abbr`）与 `W2` 中文 STE 100% 表达扫描告警（`scan_ste_violations`/`check_w2_ste`/`--check-ste`） |
| `scripts/dossier_core.py` | **预编译内核（业务无关）**：`compute_cache_key`、原件去重与 `note_index` 附注索引、公告全量提取、异常关键词锚窗与逐字稿截取、同业汇总与 1 轮 `need_evidence` 补抽 |
| `scripts/hydrate_core.py` | **回填内核（业务无关）**：`<!-- BLOCK -->` 混合判读解析、引用编号编译、W1 缩写自动释义兜底、`format_mobile_readability` 移动端短段与空行排版器、`audit_numeric_grounding` 数值溯源硬校验与跨环一致性检查 |
| `scripts/compile_dossier.py` | 预编译统一编排入口（通过子进程调度各业务环 `compile_ring.py` 生成共享 `dossier` 与分环简化包） |
| `scripts/hydrate_report.py` | 统一回填与门禁入口（通过子进程调度各业务环 `hydrate_ring.py` 并运行对应 `lint_report.py`，支持 `--check-cross-ring`） |
| `scripts/path_checker.py` | 文档相对路径指针巡检引擎 |
| `scripts/requirements_diff.py` | 跨 skill / 跨市场需求单差集核查 |
| `analysis-principles/` | 共通判断准则（L1/L2/L3 权威定义） |
| `attribution-protocol.md` / `acceptance.md` / `zg-evidence.md` | 归因协议、派单与 L1 溯源验收、原文检索契约（随最小可移植子集一并交付） |
| `valuation-params.md` | 估值口径（净现金、DCF/折扣、卖出三线、P1–P4） |
| `examples/` | L1 溯源回归样本与词表 |
| 本机专属（不进 `cloud-manifest.txt`） | `paths.py`、`platform.toml`、`platform-adapters.md`、`gate-and-context.md`、`archiving.md`、`charting.md`、`invest-agent-rules.md`、`triage-*.md`、`textnorm.py`、`scripts/{triage_check,record_audit_metrics,check_sources,migrate_keys,check_env}.py` |

## 二、最短用法

1. 业务 skill 的 `data-requirements.md` 内用 ```json 块声明 `required`、`optional`、`market_series`。
2. 生产者按 `data-bundle.md` 输出 `bundle.json`（只用 `standard-fields.json` 标准名；缺失写 `null` 并登记 `issues`）。有合规生产者 skill 时按 `data-bundle.md` §0 自动构建或复用；无生产者时由调用方自备。
3. 业务分析前执行：`python3 scripts/validate_bundle.py bundle.json --requirements ../<skill>/data-requirements.md`（exit 0 才继续）。
4. 脚本取数统一调 `bundle_io.series(bundle, field)` 与 `bundle_io.market_series(bundle, metric)`。

## 三、标准字段字典规则

- **只收原始科目**：比率、增长率、净债务、EBITDA、PE/PB 等派生指标不入表，由业务 skill 自算。
- **`market_series`**：可选顶层段，按 `YYYY-MM-DD` 键存日/周/月 `{unit, freq, source, values}`，日期不晚于 `meta.as_of`。
- **`statement` 口径**：`income`/`cashflow` 为**累计口径**（单季由业务 skill 倒算）；`balance`/`market` 为**时点口径**。
- **来源层级**：财报科目仅认 L1/L2，禁用 L3；行情可到 L3。`aliases` 仅供映射用，数据包内禁止出现外部别名。
- **维护**：增改字段只改 `standard-fields.json`（snake_case），随后跑 `python3 -m unittest discover -s tests`。
- **历史来源**：自维护于 2026-12-01（基于早期 131 外部字段映射：保留/合并 81、丢弃 50 比率/交易字段、拆解新增 6 项、排雷新增 5 项，共 82 项，具体映射见 `standard-fields.json` `aliases` 与 git 历史）。

## 四、边界与环境约束

| 做 | 不做 |
|---|---|
| 字段字典、数据包校验与读写合并 | 调 API/取数/出现外部数据源与字段名 |
| 纯 Python 3.10+ 标准库（当前实现默认零第三方依赖；原 3.11+ 与白名单硬门禁已于 2026-12-25 放开） | 调 API/取数/出现外部数据源与字段名 |
| 判断准则、估值口径 | 存公司数据、本机绝对路径 |

> **脚本约束（2026-12-25 更新）**：原 Gemini 云端沙箱限制（禁 Python 3.11+ 特性、强制 5 库白名单与 `check_env.py` 硬门禁）已放开；本层当前仍以纯标准库实现，保持零本机绝对路径与 JSON 数据交换契约。

## 五、预编译快路径内核（Compile — Judge — Hydrate）

- **单向极薄解耦**：`dossier_core.py` 与 `hydrate_core.py` 严禁硬编码业务方法论或引用业务环规则，仅提供公共索引、缓存、块解析、`W1` 自动释义、数值溯源审计与跨环互查原语；各业务环通过自身 `scripts/compile_ring.py` 与 `scripts/hydrate_ring.py` 由 `scripts/compile_dossier.py` 和 `scripts/hydrate_report.py` 经子进程调度执行。
- **0–1 轮有界补证**：`compile_dossier.py` 默认编译共享 `dossier.json` / `dossier.md`（附注目录、公告清单、电话会摘要与异常触发锚窗），允许 LLM 仅在遇未覆盖异常时输出 `need_evidence` JSON 触发一次本地毫秒级 `--resolve-evidence` 补抽；正文写作严格经 `audit_numeric_grounding` 与对应业务 `lint_report.py --mode local` 验证（保持 `W1`/`W2` 100% 门禁等价，零放宽断言）。
