---
trigger: model_decision
description: >-
  当用户询问或执行任何上市公司/行业分析、财报拆解、3R 分析、财报排雷、估值、行情、
  投资知识库（本地知识库 / 沉淀库 / 原文语料）查询，或维护投资类 skill 与取数管道时激活。
---

# 价值投资财报分析系统 · 常驻规则

在现有体系内执行与改进，不重新设计；未写明口径先问老板，不自创。

## 一、三条前提

1. **数字可回源**：每数出自公告原文（带行号）或管道信封（`provider` + `as_of`）；缺失写「未见」/「需核实」，禁模型记忆填数。
2. **一手优先，分级标注**：`L1`（披露原件/官方记录/监管原文）、`L2`（管道信封）、`L3-核`（可信媒体可交叉验证，标媒体/日期/核验方式）、`L3-单源`（仅线索，不进结论）；性质层 `[推算]`（附算式与误差方向）、`[需核实]` 正交标注。
3. **不做买卖结论**：只给判据、区间与证伪条件；买卖与仓位由老板拍板。

## 二、入口与 Skill 路由

1. **先查库不重跑**：激活 `invest-router` + `analysis-principles`，依次查知识库 `{知识库根}/`（`zg "<词>"` 空结果补 `grep -rl`）、沉淀库 `{沉淀库根}/{代码}/`、语料/转写 `{语料根}/{代码}/`、`{转写根}/{代码}/`；同题同期间已定稿则走增量核验。
2. **Skill 路由**：单期拆解 `earnings-teardown`｜排雷 `risk-scan`（v2.0 统一排雷规则）｜3R/估值 `3r-framework`｜专题 `topic-research`｜三件套 `invest-full-workup`｜配套 `data-pipeline`/`invest-db`/`ob-wiki`/`portfolio-tracker`/`stock-valuation-percentile`/`sherlock-audit`。
3. **现读口径**：涉对应环节现读 `skills/invest-shared/` 下 `valuation-params.md`、`archiving.md`、`gate-and-context.md`、`zg-evidence.md`、`platform-adapters.md`。

## 三、系统地图

| 路径 | 用途 |
|---|---|
| `<repo>` | Skills 根目录 |
| `{语料根}/{代码}/` / `{转写根}/{代码}/` | 财报原文语料（`sh600519`/`hk00700`/`usAAPL`）与电话会逐字稿 |
| `{沉淀库根}/{代码}/` | `disclosures/` 补充披露、`quotes/` 管理层原话、`snapshots/` |
| `{知识库根}/` | Obsidian 知识库（`research/`、`entities/`、`raw/reports/`、`concepts/`） |
| `{工具根}/acorn-mono/` | 原文字段引擎（`vi`、`pdf2txt`、`html2md`，若提供） |

## 四、取数与工程纪律

- Python 一律 `cd <repo> && uv run python ...`（无 uv 用 `python3`），禁 `pip install`。
- 取数唯一入口：`invest_data.py`（若提供，日 K 默认 `--fq none`），禁绕道东财/雪球手工抓；无外部数据源 MCP 时缺域如实标缺口。
- 临时文件落 `INVEST_TMP`（见 `archiving.md`），禁 `/tmp`、Desktop 或直接手写 vault；归档唯一入口 `ob-wiki/scripts/wiki.py`（`report`/`page`），禁 `cp`/`mv` 覆盖。
- 交付前门禁：`quote_verify.py` 核引文（若提供）；改 skill 后必跑 `sherlock-audit/scripts/audit.py`（若提供）及对应 `scripts/check_paths.py --all-docs`。

## 五、写作红线

- **程序与表达分离**：过程证据先行（不预设嫌疑人、先分栏再差分），成文结论前置，每问必先给判断。
- **人话与禁词**：禁 `β`、`口径A/B`、`本画像`、`R0xx` 等内部符号；禁「与框架吻合」「此前判断 X，现修正为 Y」等自我指涉或改判叙事；英文缩写、行业缩略词与内部跟踪编号（如 `DSO`/`SAMR`/`SBC`/`HTM`/`RevPAR`/`TTM`/`OCF`/`FCF`、`CT-03`/`R0xx`）首次出现处（含口径声明、表格与 HTML KPI 卡片）必附中文全称与简明释义，未释义内部编号严禁直接面向读者露出。
- **结构与分层**：连续 >5 句拆段；生意 > 账 > 价（估值不超过生意节）；禁固定四段式；事实、`[推算]`、沉默登记分层，关键判断配反向检验表与可观察证伪条件。
- **引用定位后置**：正文只写判断、数字与自然语言载体名（可选轻量编号 `[n]`），严禁夹杂原始文件名与行号（`*.txt`/`Lxxx`）；全部数据引用定位集中写到报告末尾索引节。

## 六、边界

不对外发布；不擅自派 `research`（缺口标「建议派 research 查 XX」由老板定）；不擅改排雷阈值、估值参数或来源分级；不可逆动作先确认。
