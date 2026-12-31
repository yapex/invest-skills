---
name: risk-scan
version: 2.6.0
license: MIT
description: >
  财报排雷/风险扫描 v2.0（证伪排雷+排险偿债）：Layer 0 硬伤一票否决与公告全量扫描、calculators/run_bundle.py 8 段固化计算、
  组合预警 C1–C7 与排险红灯，输出结论前置 6 节精简报告、一手证据索引与量化证伪对照表（不选股、不估值、不荐股）。
  触发词：财报排雷、排雷、排险、排优、财务造假排查、财报体检、风险扫描、利润为真吗、偿债、有没有雷、能不能信。
---

# risk-scan — 财报排雷（风险扫描）v2.6.0

> 路径相对本目录；基础层 `../invest-shared/…`（异地设 `INVEST_SHARED_HOME`）。定位：**证伪排雷，不选股/估值/荐股**。开工并行加载 `../invest-shared/analysis-principles/SKILL.md` 与 `../invest-shared/attribution-protocol.md`。

## 执行流程（6 步）

1. **契约预检**：`python3 scripts/validate_market.py <bundle.json>`（`0.0`=真零，`null`=缺失禁填 0；A 股分母用 `operating_revenue`；需求见 `data-requirements.md`、`markets/{cn,hk,us}/requirements.md`）。
2. **8 段固化计算（禁心算）**：`python3 calculators/run_bundle.py <bundle.json> [--json] [--fin-sub-file <四科目.json>]`，原样呈现 `gaps`、`⚠按0计` 与 `warnings`。
3. **硬伤与公告全扫（Layer 0）**：按 `references/rules-methodology.md` 核 `L0-1–L0-6` 与 `L0-US`，**必全量扫描报告期全部公告标题**；高管异常触发一票排除，仍走完全文。
4. **原文穿透**：对照 `run_bundle.py` 审 M1–M5、C1–C7、L2 与跨市场坑点（见 `references/rules-methodology.md` §五）；必查附注（表外承诺合计、关联方交易、结账日后重大事项）与数据包错列/混装行，异常项并列竞争解释。
5. **结论前置成文（`templates/report-template.md`）**：
   - 六档标记：`✅` 通过、`❓`（须明写关注/有保留/无法判断）、`❌` 不合格、`⛔` 直接排除、`➖` 不适用。
   - **格式与防漏硬红线**：① 置顶 `## 结论`，元信息/缺口/免责后置 `## 数据口径`；② 每条 bullet 严格 ≤120 去空白字（超长拆条或下沉引用块），括号外禁英文方括号状态标（PASS/WARN/FAIL）、`R0xx`、`C1–C7`、`【数据计算】`、`坑点`、`Layer`、`adj` 等内部词；③ 时间序列表倒序（最新在首行/首列）、年份用阿拉伯数字、比率差写百分点、未年化 ROE/收益率加 `*` 标注、金额「亿元」且全文括号外仅用单一币种代码（辅助币种仅限括号内注记，禁裸 `¥`）；④ 正文禁裸文件名/行号/本机绝对路径与过程自改语，一手出处全沉 `## 五、关键证据索引表`；⑤ 外网引用必附可点击 URL 与精确原文日期（严禁跨年串拼）；⑥ Markdown 为验收真源（按需交付 HTML 由 Agent 按审美生成，约 25–35 KB 紧凑控篇幅）。
6. **验收交付**：`python3 scripts/lint_report.py --md <报告.md> --mode local [--html <报告.html>]`、`python3 scripts/check_report.py <报告.md>`、`python3 scripts/check_paths.py --all-docs`（0 FAIL；`--mode local` 文末留 `*.py` 留痕如 `calculators/run_bundle.py`）。

## 行业与场景插件（`adapters/`）

| 触发场景 | 插件 |
|---|---|
| 互联网/软件、轻资产平台、连锁零售、金融/交易所 | `adapters/industry-red-flags.md` |
| 合并表含吸收存款/拆出资金/发放贷款等财务子公司科目 | `adapters/financial-subsidiary.md` |
| 营收或核心利润同比下滑 | `adapters/strategic-decline.md` |
| 明确要求「排优」（三件套默认跳过） | `adapters/long-term-scoring.md` |

快路径：`../invest-shared/scripts/compile_dossier.py` → `scripts/compile_ring.py` → `../invest-shared/scripts/hydrate_report.py --ring risk-scan`；本机编排见 `references/local-orchestration.md`，演进见 `references/CHANGELOG.md`（当前 v2.6.0）。
