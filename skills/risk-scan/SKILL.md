---
name: risk-scan
version: 1.4.1
license: MIT
description: >
  财报排雷/风险扫描（排雷+排险+排优三位一体）：按 66 条信号规则（Layer 0 硬伤一票否决 / Layer 1 加权评分 / Layer 2 穿透验证）逐条扫描上市公司财报，
  读数据包（../invest-shared/data-bundle.md：L2 结构化序列 + L1 财报原文补位 + market_series 行情），calculators 固化计算（核心利润获现率/经营性资金优势/现金流量肖像/归属结构/收现比/周转率/CAGR/波动率），
  输出风险等级 + 证据引用 + 判断—证伪对照表。触发词：财报排雷、排雷、排险、排优、财务造假排查、财报体检、风险扫描、利润为真吗、利润含金量、偿债、这家公司财报有没有雷、能不能信。
---

# risk-scan — 财报排雷（风险扫描）🔍 v1.4.1

> **路径约定**：相对本目录（`markets/…`、`scripts/…`、`calculators/…`、`references/…`、`examples/…`、`data-requirements.md`）；基础层 `../invest-shared/…`（异地用 `INVEST_SHARED_HOME`）。
> **定位**：证伪排雷工具，不选股、不估值、不给买卖建议。

## 数据来源纪律

- **一手（优先）**：披露原件，标文件名+行号（PDF/HTML 等无行号原件降级 `section`）；凡原文有科目必由 `calculators/` 自算，**禁用二手比率**。
- **二手**：L2 序列/电话会/研报必标【二手·来源】（行情标【行情·日期】且禁与财报混算）；冲突以原文为准，自算不了才标「无法判断」并写明缺项。

## 文件地图

| 分类 | 文件 |
|---|---|
| 判据/格式/坑点 | `references/rules-methodology.md`（Layer 0/1/2、防误判、质量规则）、`references/output-format.md`（§6.1–6.8 + 骨架）、`references/pitfalls-full.md`（坑点 0–19） |
| 专项与三位一体 | `references/industry-red-flags.md`、`references/financial-subsidiary-cashflow.md`、`references/strategic-decline-summary.md`、`references/segments/02-solvency.md`、`references/segments/05-long-term-value.md` |
| 需求单与脚本 | `data-requirements.md`、`markets/{cn,hk,us}/requirements.md`、`scripts/{market_specs,validate_market,lint_report,check_report,check_paths}.py`、`calculators/{run_bundle,calc_solvency,calc_fin_sub_ocf,calc_cash_conversion,calc_layer2}.py` |
| 示例与共享层 | `examples/{sample-bundle.json,cloud-report-sample.md}`、`../invest-shared/{data-bundle.md,standard-fields.json,attribution-protocol.md,charting.md,zg-evidence.md}`、`../invest-shared/scripts/validate_bundle.py` |
| 本机编排/版本 | `references/local-orchestration.md`（第三方独立使用可跳过）、`references/CHANGELOG.md` |

## 一、设计与外部参考

- **广度 × 深度**：66 条信号（硬伤否决 / 加权+C1–C7 / Layer 2 穿透）× `calculators/` 固化计算 + 原文定位；每条「关注/不合格」必附数据行或原文位置。
- `tutu` 规则库与 `sherlock-audit` 仅作可选外部参考；独立环境按 `references/rules-methodology.md` + `references/segments/` + `scripts/lint_report.py` 闭环执行。

## 二、触发与输入

- **输入**：公司名+代码（必）、市场 `cn`/`hk`/`us`（默认按 6 位/5 位+`.HK`/字母推断）、按 `data-requirements.md` 与分市场需求单备好的 `bundle.json` 及原文/公告清单。

## 三、执行流程（Step 0.5 → Step 7.6）

> 判据与阈值见 `references/rules-methodology.md`；表达与骨架见 `references/output-format.md`；坑点 0–19 见 `references/pitfalls-full.md`。

1. **Step 0.5 查库闸门**（本机见 `references/local-orchestration.md` §一）：核销上期跟踪项（如有）；核验 `meta.data_through` 等于目标期且 `meta.as_of` 为近期交易日。
2. **Step 0 七看八问前置扫描**：七看财报（收入增速/扣非差距/OCF 与 FCF/应收存货商誉在建/资金与负债/ROE/人均与 CapEx-折旧）+ 八问非财务（商业模式/位置/壁垒/客户/供应商/管理层/治理/外部信号），非财务异常直入 Step 2。
3. **Step 1 校验与固化计算**：
   ```bash
   python3 scripts/validate_market.py <工作目录>/bundle.json
   python3 calculators/run_bundle.py <工作目录>/bundle.json [--check-only|--json] [--fin-sub-file <四科目.json>]
   ```
   先查 `issues`：本期核心字段缺→暂停回补；历史期缺→标「无法判断」；`0.0`=真零、`null`=缺失，A 股分母统一用 `operating_revenue`。
4. **Step 2 硬伤红灯（Layer 0）**：核查 R019/R020/R021/R046/R047/R050 + 美股硬伤，任一不合格 ⛔ 直接排除但仍完成全文。**硬规则**：必须全量扫描报告期全部公告标题（「重大事项/留置/立案/问询/处罚/辞职/免职/停职/调价」），CFO/财务总监/董秘留置免职停职按 R047 非正常离职排除（降级须老板逐案批）。
5. **Step 3 利润表（Layer 1 上半场）**：提价归因必取调价公告原件并按**生效天数加权**（多品种按收入占比二次加权）；收入/毛利率/费用率/利润四分法全走 `calculators/`。
6. **Step 4 资产负债表（Layer 1 下半场）**：扫描应收/存货/商誉/货币资金与存贷双高/在建工程/其他应收/短债长投；互联网/连锁零售/金融先查 `references/industry-red-flags.md`，不适用制造业规则标「不适用」。
7. **Step 4.5 排险·偿债**：`calculators/calc_solvency.py`（已并入 `run_bundle.py`），阈值见 `references/segments/02-solvency.md`；触红灯（利息保障 <1 或 OCF 覆盖持续为负等）⛔ 同等一票排除，结果并入第六节。
8. **Step 5 现金流交叉验证（Layer 1+2）**：`calculators/calc_layer2.py` + `calculators/calc_cash_conversion.py`（港股收现比自算）+ `calculators/run_bundle.py`。含财务子公司集团先按 `references/financial-subsidiary-cashflow.md` + `calculators/calc_fin_sub_ocf.py` 四科目还原主业 OCF 再重算归因。
9. **Step 5b 原文穿透**：遵循 `../invest-shared/attribution-protocol.md`；检索走 `../invest-shared/zg-evidence.md`（PDF/HTML 等无行号原件降级 `section`）。
10. **Step 6 排险定性（营收/利润下滑触发）**：按 `references/strategic-decline-summary.md` 六项矩阵判主动战略调整（≥4 项）vs 被动下滑（≥4 项）。
11. **Step 7 报告输出**：汇总得分与 C1–C7，按 `references/output-format.md` 输出唯一真源 Markdown（配图见 `../invest-shared/charting.md`，示范见 `examples/cloud-report-sample.md`）。
12. **Step 7.5 排优评分（可选）**：三件套默认跳过；单独触发或双通过后按 `references/segments/05-long-term-value.md` 100 分制评分入第九节。
13. **Step 7.6 硬门验收**：
    ```bash
    python3 scripts/lint_report.py --md <报告.md> --mode local   # 推荐本机/容器模式（CLI 缺省兼容历史 --mode cloud）
    python3 scripts/check_report.py <报告.md>
    ```
    人工过 A→B→C→F→D→E（重点核「判断—证伪对照表」与备选排除），0 缺陷后交付。

## 四、检查点、执行模式与归档

- **检查点**：⚠️ Checkpoint 1（校验失败或本期核心缺→暂停）；✅ Checkpoint 2（全流程完成交付并询存档）。Step 2–5 独立，可选并行后汇总。
- **本机与门禁**：存档/HTML/双平台分叉见 `references/local-orchestration.md`；改本 skill 必跑 `python3 scripts/check_paths.py --all-docs`（`MISS=0`）。

---

> **版本记录**：`references/CHANGELOG.md`（当前 v1.4.1）。
