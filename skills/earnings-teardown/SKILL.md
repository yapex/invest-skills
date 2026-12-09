---
name: earnings-teardown
version: 1.18.1
license: MIT
description: >
  财报拆解/季报拆解：按问题驱动结构逐项拆解上市公司财报（12 类证据全覆盖）（季报/中报/年报/盈利预告），
  读数据包（../invest-shared/data-bundle.md：L2 结构化序列 + L1 财报原文补位）、自算核验（FCF/毛利率/股数勾稽/分部加总）、
  管理层解释须引财报/电话会原文。触发词：财报拆解、季报拆解、年报拆解、中报拆解、
  earnings teardown、拆解财报、XX财报怎么看、财报发布后帮我拆一下。
  （初步概览类需求如「弄懂公司」「一页纸」归 3r-framework 技能（原 one-pager），本技能只做已发布财报的逐项拆解。）
---

# 财报拆解（earnings-teardown）v1.18.1

> **路径**：相对本目录（`scripts/…`、`references/…`、`data-requirements.md`）；基础层 `../invest-shared/…`（默认同级，异地用 `INVEST_SHARED_HOME`，缺则 `exit 2`）。

## 文件地图

| 用途 | 文件 | 触发时机 |
|---|---|---|
| 粗看与担忧扫描、归因规则、证据块、坑点 1–30 | `references/rules-attribution.md` | 每次必读 |
| 问题归并、Q0/Q1/Q2 筛选、主客观、季度七条、六维评分 | `references/rules-judgement.md` | 每次必读 |
| 24 条核验与手算口径 §0–§14、盈利/现金流证据块 | `references/rules-numeric.md` | 每次必读（Python 优先走 `scripts/calc_verify.py`） |
| 电话会 L1.5、数字对账、态度读数、引用规范 | `references/rules-call.md` | 每次必读（缺稿按 §7.7 声明） |
| 14 节报告骨架、11 条语言铁律、格式与单位 | `references/rules-language.md` | 每次必读（对齐 `templates/report-template.md`） |
| 数据包、批量排期、配图、转写留档、归档与更深编排 | `references/local-ops.md`、`references/local-orchestration.md` | 本机完整编排必读；按最小可移植子集（`cloud-manifest.txt`）独立部署时跳过 |
| 三市场需求单与路由校验 | `scripts/validate_market.py`、`markets/{cn,hk,us}/requirements.md`、`scripts/market_specs.py` | 入口 A 必跑（入口 B 由 `calc_verify.py` 闸门接管） |
| 无数据包原文直提 `raw_inputs.json` | `references/raw_inputs.md` | 仅无 `bundle.json` 时读 |
| 判例、增量核验、美股大科技陷阱 | `references/cases-1031.md`、`references/cases-1126.md`、`references/incremental-check.md`、`references/us-megacap-quarterly.md` | 按需加载 |

## 〇、侦探原则（高于一切细则）

> **开工前必须并行加载 `../invest-shared/analysis-principles/SKILL.md`**（继承证据先行、不预设嫌疑人、可观察证伪、事实推断分层）。

1. **异常即线索**：背离、转折、反向数字逐条登记排查，无权跳过。
2. **完整勘查**：核验清单与 12 类证据块逐项执行，不因数字好坏增减。
3. **程序与表达分离**：分析时证据先行；成文时结论前置。判例存 `references/cases-1031.md`，正文不复述旧数字。

## 一、定位与核心原则

对**已发布**定期财报作结论前置、问题驱动拆解，客观中立（不含买卖建议/目标价；「弄懂公司/一页纸」转 `3r-framework`，单查电话会转 `earnings-call-transcript`）：
- **一手双源**：财报原文（L1）+ 管理层电话会（公司发布=L1；第三方转写+财报对账≤1%=L1.5，见 `references/rules-call.md`）。
- **≥3 期同期横比 + 自算核验**：至少本期 vs 前 2 期同期；毛利/FCF/股数勾稽/分部加总/YoY 全部自算，管理层解释必附出处并交叉核查，未答之问单列。
- **美股大科技陷阱**：见 `references/us-megacap-quarterly.md`。

## 三、执行流程

> **两阶段（「先开大口子，再收紧」）**：粗看追求广度可先用二手源；经老板确认精查清单后，精查与正文全部须回一手。
> **运行环境分支**：完整本机工作流加载 `references/local-ops.md` + `references/local-orchestration.md`；按最小可移植子集（`cloud-manifest.txt`）独立部署时，跳过这两份本机编排文件。

```text
0. 范围确认（下述 §0：公司/期间/报告类型/币种，财年错位先定）
 ↓
0.3 备料 + 粗看内部池（rules-attribution.md）
 ↓
0.35 市场担忧扫描外部池（rules-attribution.md）
 ↓
0.4–0.45 归并 + Q0/Q1/Q2 筛精查清单（rules-judgement.md） → 老板确认精查清单（分界线）
 ↓
0.5 公司画像（profiles/{公司}.md：方法论回写画像，活数据留知识库；本机查库闸门见 local-orchestration.md）
 ↓
1. 读包/直提 + 电话会核验（validate_market.py exit 0；rules-call.md）
 ↓
2. 自算核验（calc_verify.py + rules-numeric.md；临时脚本落盘）
 ↓
3. 成文（rules-language.md + rules-judgement.md + 12 类证据覆盖）
 ↓
3.5 配图（可选，文字稿后逐节判需；local-ops.md §1.6 / local-orchestration.md §三）
 ↓
4–6. 复核（rules-call.md §7.7–7.8）→ 验收 → 交付与收尾核销（local-ops.md / local-orchestration.md）
```

### 0. 范围确认

- **四要素**：公司 / 期间 / 报告类型 / 币种单位（非人民币禁裸 `¥`；非 12 月/52–53 周财年先定截止日，隐含 Q4 或累计制季报先按 `references/rules-numeric.md` §7 统一单季口径）。
- 🔴 **CHECKPOINT**：窗口期确认最新已发布期次（不确定 🛑 STOP）；缺关键数回源补，写「数据暂缺」须过三层判定（换表述 → 换源 → 确认真无）。
- 🔴 **CHECKPOINT 双入口闸门**（本机规则见 `../invest-shared/gate-and-context.md` §二点五；分析阶段禁取数）：
  - **入口 A（默认，有生产者或现成包）**：按 `../invest-shared/data-bundle.md` 备包，过 `python3 scripts/validate_market.py <工作目录>/bundle.json`（exit 0）再跑 `python3 scripts/calc_verify.py <工作目录>/bundle.json`。
  - **入口 B（无包纯原文场景）**：按 `references/raw_inputs.md` 直提 `raw_inputs.json` 过 `python3 scripts/calc_verify.py raw_inputs.json`（三市场 blocking 闸门 + 五恒等式）；无 Python 环境时按 `references/rules-numeric.md` 逐节输出手算台账。

## 五、报告骨架（结论前置 + 问题驱动 + 12 类证据）

1. **`## 结论`**（置顶，先于疑问节）：一句话定性 + 六维评分表 + ≥3 条带数关键判断 + `本季最大的未答之问`。
2. **问题清单导览**：按异常数字列真正疑问及作答节号。
3. **正文质量维度**（`## 二、`–`## 七、`）：每节开头一句质量判断后接证据，按论点写标题，融入 12 类证据（营收/盈利/现金流与资本配置/股东回报/里程碑/战略/估值/同业/判断/时点/资料/免责）；禁纯问答体。
4. **固定收口**（对齐 `templates/report-template.md`）：`## 八、判断与证伪条件`（含 `### 8.3 判断—证伪对照表` 行数 ≥ 结论判断数，不重复评分表）→ `## 九、接下来要盯的 N 件事` → `## 十、沉默登记` → `## 十一、本次回答了哪些重要问题` → `## 十二、没答完的问题与建议` → `## 十三、资料链接与自算留痕` → `## 十四、免责声明`。

## 验收清单（交付前过，禁靠印象）

- **本机**：`python3 scripts/accept_report.py --md <草稿.md> --out <批次>/ACCEPT-<TICKER>.md`（H1–H8 + F1–F3 exit 0）。
- **独立/轻量模式**：`python3 scripts/lint_report.py --md <报告.md>`（H8 恒 SKIP，F2 无图 SKIP；F3 须有随最小清单附带的 `scripts/calc_verify.py` 完整命令与算式，**或**无 Python 手算台账 `rules-numeric.md §N` / `*.bc`，空话或引用未包含在最小清单内的脚本 FAIL）。
- **包与路径**：`validate_market.py`（或 `calc_verify.py raw_inputs.json`）exit 0；`python3 scripts/check_paths.py --all-docs` MISS=0。

## 十三、版本记录

当前版本见 frontmatter `version`（v1.18.1），三处必须一致；版本史见 git log。

---

> **运行环境**：依赖 Python 3.10+ 标准库与 `../invest-shared/`；本机平台适配见 `references/local-orchestration.md` §七。
