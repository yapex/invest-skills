---
name: risk-scan
version: 2.3.0
license: MIT
description: >
  财报排雷/风险扫描 v2.0（证伪排雷+排险偿债）：统一自洽规则体系（Layer 0 硬伤一票否决+全量公告扫描 / Layer 1 五大模块定量红旗+C1–C7 组合预警 / Layer 2 深度穿透 / 排险偿债），
  读三市场标准数据包（../invest-shared/data-bundle.md），calculators/run_bundle.py 8 段固化计算（含 Layer 1 存贷/资产/利润四分法/分红自动体检），
  输出结论前置 6 节精简报告 + 一手证据索引 + 量化证伪对照表（不选股、不估值、不荐股）。触发词：财报排雷、排雷、排险、排优、财务造假排查、财报体检、风险扫描、利润为真吗、利润含金量、偿债、这家公司财报有没有雷、能不能信。
---

# risk-scan — 财报排雷（风险扫描）v2.3.0

> **路径约定**：相对本目录（`markets/…`、`scripts/…`、`calculators/…`、`references/…`、`adapters/…`、`templates/…`、`data-requirements.md`）；基础层 `../invest-shared/…`（异地用 `INVEST_SHARED_HOME`）。
> **定位与原则**：① **证伪排雷工具，不选股、不估值、不给买卖建议**；② **开工必并行加载 `../invest-shared/analysis-principles/SKILL.md`**（来源分级、证据先行、不预设嫌疑人、反向检验、四类沉默）；③ **程序算死、结论前置、特例插件化**（先跑 8 段 `calculators/run_bundle.py`，再按 6 节骨架成文，行业/财务公司/下滑/排优按需加载 `adapters/*.md`）。

## 文档地图

| 分类 | 文件 | 触发时机 |
|---|---|---|
| 需求单与三市场规格 | `data-requirements.md`、`markets/{cn,hk,us}/requirements.md`、`scripts/market_specs.py`、`scripts/validate_market.py` | Step 1 契约预检必跑 |
| 统一规则与格式规范 | `references/rules-methodology.md`（L0/M1–M5/C1–C7/L2/防误判）、`references/output-format.md`、`references/pitfalls-full.md` | 每次必读（3 份核心） |
| 报告模板与示例 | `templates/report-template.md`、`examples/sample-bundle.json`、`examples/cloud-report-sample.md` | 成文与校验对照 |
| 固化计算与验收脚本 | `calculators/run_bundle.py`、`calculators/calc_layer1_signals.py`、`calculators/calc_layer2.py`、`calculators/calc_solvency.py`、`calculators/calc_fin_sub_ocf.py`、`scripts/lint_report.py`、`scripts/check_report.py`、`scripts/check_paths.py` | Step 2 固化计算与 Step 6 验收 |
| 本机编排与归档记录 | `references/local-orchestration.md`（独立部署可跳过）、`references/archive/README.md`、`references/CHANGELOG.md` | 按需查阅 |

## 执行流程（6 步）

1. **Step 1 范围确认与三市场预检**（缺本期 6 项核心立即暂停 Checkpoint 1；`0.0`=真零、`null`=缺失禁填 0）：
   ```bash
   python3 scripts/validate_market.py <工作目录>/bundle.json
   ```
   确认公司、代码、市场（`cn`/`hk`/`us`）、目标期（`meta.data_through`）与单一原币口径（A 股比率分母严格用 `operating_revenue`）。本机查库核销上期跟踪项见 `references/local-orchestration.md`。
2. **Step 2 8 段固化计算**（禁止心算或二手比率替代）：
   ```bash
   python3 calculators/run_bundle.py <工作目录>/bundle.json [--json] [--fin-sub-file <四科目.json>]
   ```
   一次出齐 `[1/8]` CAGR、`[2/8]` 资产周转、`[3/8]` 应收周转、`[4/8]` 收现比（直接/近似双法）、`[5/8]` Layer 2 穿透、`[6/8]` 波动率、`[7/8]` 排险偿债与 `[8/8]` Layer 1 自动体检（存贷双高与现金收益率 / 存货周转与资产背离 / 利润四分法与扣非占比 / 净现比与分红覆盖 / 价值陷阱门：商誉自由现金流偿付期且回购缩表高回报净现金免疫、重资产自由现金流锯齿、类金融及医保险企识别）。缺项标 `⚠按0计` 降级「不判」并原样呈现 `gaps` 与 `warnings`。
3. **Step 3 硬伤红灯与公告全量扫描（Layer 0）**：逐条核查 `references/rules-methodology.md` Layer 0（审计意见/换所/质押/独董/CFO 与董秘离职留置/监管立案 + 美股专项）。**铁律**：必须全量扫描报告期全部公告标题（重大事项/留置/立案/问询/处罚/辞职/免职/停职/调价），CFO/财务总监/董秘留置或非正常离职默认一票排除（⛔ 直接排除仍须走完全文）。
4. **Step 4 五模块红旗、组合预警与原文穿透**：对照 `run_bundle.py` 输出按 `references/rules-methodology.md` 扫描 M1–M5（利润/现金/资产/回款分红/偿债）、C1–C7 组合预警与 Layer 2 穿透；命中关注/不合格项必须遵循 `../invest-shared/attribution-protocol.md` 与 `../invest-shared/zg-evidence.md` 回财报原件（行号或 `section`）和防误判清单复核，价格归因必按调价公告生效天数加权。
5. **Step 5 结论前置成文**：按 `templates/report-template.md` 与 `references/output-format.md` 输出唯一真源 Markdown（`## 结论` 置顶 + 6 节主体 + 文末 `## 数据口径`），触发行业/财务公司/下滑/排优场景时按需加载下表插件。
6. **Step 6 实质门验收与交付**：
   ```bash
   python3 scripts/lint_report.py --md <报告.md> --mode local [--html <报告.html>]
   python3 scripts/check_report.py <报告.md>
   python3 scripts/check_paths.py --all-docs
   ```
   全量 0 FAIL 后交付（Checkpoint 2；同时关注 `W1`/`W1-HTML` 术语首现非阻断告警清零）；本机归档与 HTML 交付见 `references/local-orchestration.md`。

## 行业与场景触发插件（`adapters/`）

| 触发场景 | 加载插件 | 核心覆写内容 |
|---|---|---|
| 互联网/软件、轻资产平台、连锁零售、金融/交易所 | `adapters/industry-red-flags.md` | 制造业规则裁剪 + SBC/资本化/合联营/递延/加盟压货/IFRS 16/拨备与资本充足率专项 |
| 合并报表含吸收存款/拆出资金/发放贷款等财务子公司科目 | `adapters/financial-subsidiary.md` | 四科目带符号还原主业 OCF（`calculators/calc_fin_sub_ocf.py`）再判获现率与偿债 |
| 营收或核心利润同比下滑 | `adapters/strategic-decline.md` | 六项证据矩阵区分主动战略调整 vs 被动市场恶化 |
| 用户明确要求「排优」或双通过后追加长期质量评分 | `adapters/long-term-scoring.md` | 100 分制四维历史质量评分（三件套默认跳过，不构成买入建议） |

## 预编译快路径（Compiled Fast-Path）

支持「预编译简报 → 单轮排雷研判 → 水合校验」模式（与标准 6 步规则 100% 等价，禁跳过公告扫描与 Layer 0/1 核验）：
1. `../invest-shared/scripts/compile_dossier.py` 调度本技能 `scripts/compile_ring.py`，预跑 `calculators/run_bundle.py` 8 段全量计算并提取完整报告期公告索引与异常锚窗，生成 `precalc_risk.json` 与 `brief_risk.md`。
2. 模型基于 `brief_risk.md` 输出 `<!-- BLOCK: ... -->` 分段研判（含 L0 排查与关键证据索引行），遇缺口可经 `need_evidence` 触发一轮本地补抽。
3. `../invest-shared/scripts/hydrate_report.py --ring risk-scan` 调用 `scripts/hydrate_ring.py` 回填固定底表、`W1` 首现自动释义与 `audit_numeric_grounding` 溯源检查，并直跑 `scripts/lint_report.py --mode local` 与 `scripts/check_report.py` 验收清零。

---

> **版本记录**：`references/CHANGELOG.md`（当前 v2.3.0）。
