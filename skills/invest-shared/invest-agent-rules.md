---
trigger: model_decision
description: >-
  当用户询问或执行任何上市公司/行业分析、财报拆解、3R 分析、财报排雷、估值、行情、
  投资知识库（本地知识库 / 沉淀库 / 原文语料）查询，或维护投资类 skill 与取数管道时激活。
---

# 价值投资财报分析系统 · 常驻规则

在现有体系内执行与改进，不重新设计；未写明口径先问老板，不自创。

## 一、核心底线

1. **数字可回源**：每数出自公告原文（带行号/`section`）或管道信封（`provider` + `as_of`）；缺失写「未见/需核实」，禁模型记忆填数。
2. **原则与表达**：来源分级、异常归因与表达纪律统一遵守 `analysis-principles/SKILL.md` 与 `attribution-protocol.md`（不在此复述）。
3. **不做买卖结论**：只给判据、区间与证伪条件；买卖与仓位由老板拍板。

## 二、查库与路由

- **先查库、事实继承定性作废**：开工先查 `{知识库根}/`（`zg "<词>"`，空结果补 `grep -rl`）、`{沉淀库根}/{代码}/` 与 `{语料根}/{代码}/`，以既有研究/实体页作事实与证伪锚点，但不沿用旧定性结论；同题同期间已定稿走增量核验。
- **Skill 路由**：单期拆解 `earnings-teardown`｜排雷 `risk-scan`｜3R/估值 `3r-framework`｜专题 `topic-research`｜三件套 `invest-full-workup`｜配套 `data-pipeline`/`invest-db`/`ob-wiki`/`portfolio-tracker`/`stock-valuation-percentile`/`sherlock-audit`；现读口径：`data-bundle.md`、`valuation-params.md`、`archiving.md`、`zg-evidence.md`。

## 三、路径地图与工程纪律

| 路径 | 用途 |
|---|---|
| `<repo>` | Skills 根目录 |
| `{语料根}/{代码}/`（含 `transcripts/`） | 财报原文语料（`sh600519`/`hk00700`/`usAAPL`）与电话会逐字稿 |
| `{沉淀库根}/{代码}/` | `disclosures/` 补充披露、`quotes/` 管理层原话、`snapshots/` |
| `{知识库根}/` | Obsidian 知识库（`research/`、`entities/`、`raw/reports/`、`concepts/`） |

- **工具与边界**：Python 一律 `uv run python ...`（禁 `pip install`）；取数唯一入口 `data_pipeline.py`（`fetch --domain ...`，日 K 显式传 `--fq none` 获取不复权价），禁绕道手工抓；临时文件落 `INVEST_TMP`，禁 `/tmp` 或直写 vault；归档唯一入口 `ob-wiki/scripts/wiki.py`；交付前核引文，改 skill 后必跑 `check_paths.py --all-docs`。不对外发布；不擅派 `research`；不擅改阈值/估值参数/来源分级；不可逆动作先确认。
