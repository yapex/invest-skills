---
name: invest-shared
version: 1.8.0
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

> **路径与依赖**：相对本目录（`scripts/…`、`standard-fields.json`）；业务 skill 以 `../invest-shared/…` 引用（异地设 `INVEST_SHARED_HOME`）。单向依赖：**shared ← 业务 skill ← 生产者**；本层严禁出现具体生产者名、外部字段名或本机绝对路径。

## 一、目录清单

| 分组 | 文件 |
|---|---|
| **核心契约与字典** | `standard-fields.json`（82 个原始科目唯一字典）、`data-bundle.md`（数据包契约）、`cloud-manifest.txt`（最小可移植子集清单） |
| **共通原则与口径** | `analysis-principles/SKILL.md`（来源分级与共通判断/表达原则）、`attribution-protocol.md`（归因核验协议）、`valuation-params.md`（R1–R4 与净现金口径） |
| **通用与预编译脚本引擎** | `scripts/{shared_locator,validate_bundle,bundle_io,market_base,report_lint,path_checker,requirements_diff,run_logger,inspect_logs}.py`、`scripts/{dossier_core,hydrate_core,compile_dossier,hydrate_report}.py` |
| **本机工作流配套**（不进 `cloud-manifest.txt`） | `paths.py`、`platform.toml`、`platform-adapters.md`、`gate-and-context.md`、`acceptance.md`、`archiving.md`、`charting.md`、`zg-evidence.md`、`invest-agent-rules.md`、`triage-checklist.md`、`triage-regression.md`、`textnorm.py`、`scripts/{triage_check,record_audit_metrics,check_sources,migrate_keys,check_env}.py` |

## 二、最短用法与字典硬规则

1. 业务 skill 在 `data-requirements.md` 用 `json` 块声明 `required` / `optional` / `market_series`；生产者按 `data-bundle.md` 输出 `bundle.json`（缺值写 `null` 并登记 `issues`）。
2. 分析前运行：`python3 scripts/validate_bundle.py bundle.json --requirements ../<skill>/data-requirements.md`（`exit 0` 才继续）。
3. 脚本统一调用 `bundle_io.series(bundle, field)` 与 `bundle_io.market_series(bundle, metric)`。
4. **字段规则**：`standard-fields.json` 只收原始科目（派生比率由业务 skill 自算）；`income`/`cashflow` 为累计口径，`balance`/`market` 为时点口径；财报科目禁 L3；增改字段后跑 `python3 -m unittest discover -s tests`。

## 三、预编译快路径内核（Compile — Judge — Hydrate）

`dossier_core.py` 与 `hydrate_core.py` 保持业务无关，仅提供索引缓存、块解析、`W1` 首现释义兜底、数值溯源审计与跨环互查原语；`compile_dossier.py` 与 `hydrate_report.py` 通过子进程调度各业务环 `compile_ring.py` / `hydrate_ring.py`，支持 0–1 轮 `need_evidence` 有界补证，并复用原业务 `lint_report.py --mode local` 等价门禁。
