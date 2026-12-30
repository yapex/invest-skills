---
name: risk-scan
version: 2.5.0
license: MIT
description: >
  财报排雷/风险扫描 v2.0（证伪排雷+排险偿债）：Layer 0 硬伤一票否决与公告全量扫描、calculators/run_bundle.py 8 段固化计算、
  组合预警 C1–C7 与排险红灯，输出结论前置 6 节精简报告、一手证据索引与量化证伪对照表（不选股、不估值、不荐股）。
  触发词：财报排雷、排雷、排险、排优、财务造假排查、财报体检、风险扫描、利润为真吗、偿债、有没有雷、能不能信。
---

# risk-scan — 财报排雷（风险扫描）v2.5.0

> **路径约定**：相对本目录；基础层 `../invest-shared/…`（异地用 `INVEST_SHARED_HOME`）。
> **定位**：① **证伪排雷工具，不选股、不估值、不荐股**；② **开工并行加载 `../invest-shared/analysis-principles/SKILL.md`**（异常归因见 `../invest-shared/attribution-protocol.md`）；③ **程序算死、结论前置、特例插件化**。

## 文档地图

| 分类 | 文件 |
|---|---|
| 需求单与三市场规格 | `data-requirements.md`、`markets/{cn,hk,us}/requirements.md`、`scripts/market_specs.py`、`scripts/validate_market.py` |
| 核心规则、格式与坑点 | `references/rules-methodology.md`、`references/output-format.md`、`references/pitfalls-full.md` |
| 模板与示例 | `templates/report-template.md`、`examples/sample-bundle.json`、`examples/cloud-report-sample.md` |
| 计算与验收脚本 | `calculators/run_bundle.py`、`scripts/lint_report.py`、`scripts/check_report.py`、`scripts/check_paths.py` |
| 本机编排与变更记录 | `references/local-orchestration.md`（独立部署可跳过）、`references/archive/README.md`、`references/CHANGELOG.md` |

## 执行流程（6 步）

1. **契约预检**：`python3 scripts/validate_market.py <工作目录>/bundle.json`（缺本期 6 项核心暂停；`0.0`=真零、`null`=缺失禁填 0；A 股分母用 `operating_revenue`）。
2. **8 段固化计算**（禁心算替代）：`python3 calculators/run_bundle.py <工作目录>/bundle.json [--json] [--fin-sub-file <四科目.json>]`，原样呈现输出中的 `gaps`、`⚠按0计` 与 `warnings`。
3. **硬伤红灯与公告全量扫描（Layer 0）**：按 `references/rules-methodology.md` 核查 L0-1–L0-6 与 L0-US，**必须全量扫描报告期全部公告标题**；CFO/财务总监/董秘异常默认一票排除，但仍须走完全文。
4. **异常核查与原文穿透**：对照 `run_bundle.py` 结果审 M1–M5、C1–C7、L2 与防误判清单；命中关注/不合格项按 `../invest-shared/attribution-protocol.md` 与 `../invest-shared/zg-evidence.md` 回原件复核。
5. **结论前置成文**：按 `templates/report-template.md` 与 `references/output-format.md` 输出唯一真源 Markdown（`## 结论` 置顶 + 5 正文节 + `## 数据口径`），按需加载下表插件。
6. **验收交付**：依次跑 `python3 scripts/lint_report.py --md <报告.md> --mode local [--html <报告.html>]`、`python3 scripts/check_report.py <报告.md>`、`python3 scripts/check_paths.py --all-docs`（0 FAIL，并清零 `W1`/`W1-HTML` 告警）。

## 行业与场景触发插件（`adapters/`）

| 触发场景 | 加载插件 | 核心覆写 |
|---|---|---|
| 互联网/软件、轻资产平台、连锁零售、金融/交易所 | `adapters/industry-red-flags.md` | 制造业规则裁剪 + 业态专属排雷项 |
| 合并表含吸收存款/拆出资金/发放贷款等财务子公司科目 | `adapters/financial-subsidiary.md` | 四科目带符号还原主业 OCF（`calculators/calc_fin_sub_ocf.py`） |
| 营收或核心利润同比下滑 | `adapters/strategic-decline.md` | 六项证据矩阵区分主动调整 vs 被动恶化 |
| 明确要求「排优」或双通过后追加历史质量评分 | `adapters/long-term-scoring.md` | 100 分制四维历史评分（三件套默认跳过） |

## 预编译快路径

`../invest-shared/scripts/compile_dossier.py` 调度 `scripts/compile_ring.py` 预跑 `run_bundle.py` 并抽取公告索引与异常锚窗产出 `brief_risk.md`；模型按块输出研判（缺口可经 `need_evidence` 补抽 1 轮）；`../invest-shared/scripts/hydrate_report.py --ring risk-scan` 调度 `scripts/hydrate_ring.py` 回填底表、做 `W1` 兜底与数值溯源审计并跑全套验收门（规则与标准 6 步 100% 等价）。

> **版本记录**：`references/CHANGELOG.md`（当前 v2.5.0）。
