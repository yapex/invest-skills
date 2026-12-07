---
name: earnings-teardown
version: 1.18.0
license: MIT
description: >
  财报拆解/季报拆解：按问题驱动结构逐项拆解上市公司财报（12 类证据全覆盖）（季报/中报/年报/盈利预告），
  读数据包（../invest-shared/data-bundle.md：L2 结构化序列 + L1 财报原文补位）、自算核验（FCF/毛利率/股数勾稽/分部加总）、
  管理层解释须引财报/电话会原文。触发词：财报拆解、季报拆解、年报拆解、中报拆解、
  earnings teardown、拆解财报、XX财报怎么看、财报发布后帮我拆一下。
  （初步概览类需求如「弄懂公司」「一页纸」归 3r-framework 技能（原 one-pager），本技能只做已发布财报的逐项拆解。）
---

# 财报拆解（earnings-teardown）v1.18.0

> **路径约定**：本文件中的路径一律相对本 skill 目录（`scripts/…`、`references/…`、`data-requirements.md`）。`../invest-shared/…` 是配套的基础层 skill（字段字典、数据包契约、校验器、判断准则），**默认与本 skill 安装在同一 skills 目录下**；若异地部署，可用环境变量 `INVEST_SHARED_HOME` 覆盖其根目录。

> **安装硬要求**：本 skill 依赖同目录或 `INVEST_SHARED_HOME` 指定的 `invest-shared`（提供 `bundle_io` / `validate_bundle`）。缺少基础层会在第一条命令就断——`calc_verify.py` / `validate_market.py` 打印 `ERROR 缺 invest-shared` 并 `exit 2`，不会抛裸 traceback。

## 文件地图（判据正文全部在 `references/`，本文件只留结构、路由与最小执行入口；`§N` 指原 SKILL.md 节号）

| 要做的事 | 必读 | 触发时机 / 可跳过 |
|---|---|---|
| 粗看与市场担忧扫描、归因与证据、口径陷阱、营收结构/同业等证据块（原 §三.1、§六 归因段、§十 坑点） | `references/rules-attribution.md` | 每次必读 |
| 问题归并、精查筛选 Q0/Q1/Q2、主客观拆分、季度诊断七条、六维评分、质量规则（原 §三.2、§五 ⑥–⑨、§九） | `references/rules-judgement.md` | 每次必读 |
| 算指标 24 条核验、盈利/现金流证据块、无 Python 时手算（原 §六 1–24、§五 证据块） | `references/rules-numeric.md` | 每次必读（`scripts/calc_verify.py` 覆盖主公式；无 Python 时按此手算） |
| 电话会双源与 L1.5、数字对账表、口径留痕、态度读数、来源分级（原 §七、§四 来源等级表） | `references/rules-call.md` | 每次必读（无电话会材料时按 §7.7 开头声明缺失即可） |
| 报告骨架、十一条语言铁律、输出格式、单位与表格规则（原 §八、§五 骨架块） | `references/rules-language.md` | 每次必读（对齐 14 节骨架与 `templates/report-template.md`） |
| 数据包与脚本、批量排期、配图、增量核验、转写留档、归档（原 §三 1.5–1.7、§四、§十 坑点 0、§十一、§十二）；更深的本机编排见 `references/local-orchestration.md` | `references/local-ops.md` | 本机完整编排必读；按最小可移植子集（`cloud-manifest.txt`）独立部署时跳过 |
| 三市场独立满血需求单与统一校验入口（A 股 `markets/cn/requirements.md`、港股 `markets/hk/requirements.md`、美股 `markets/us/requirements.md`；声明式规格 `scripts/market_specs.py`） | `scripts/validate_market.py` | 入口 A（有 `bundle.json` 时）必跑；入口 B（`raw_inputs.json`）由 `scripts/calc_verify.py` 内置三市场 blocking 硬闸接管 |
| 没有数据包、只有财报原文：原文直提 `raw_inputs.json` 的形状、locator 两档、三市场 blocking 边界 | `references/raw_inputs.md` | 入口 B：仅无生产者且无现成 `bundle.json` 时必读；已有合规 `bundle.json` 可跳过 |
| 判例库（按需加载，正文不复述案例数字） | `references/cases-1031.md`（核验口径判例 + 附录：外部对照与归因错误案例）、`references/cases-1126.md`（盲审打回判例） | 按需（遇同类口径争议或盲审返工时查，常规可跳过） |
| 增量核验配方（点名的那期已拆过时走这条） | `references/incremental-check.md` | 仅目标期已拆过需增量核验时读；首拆跳过 |
| 美股大科技口径陷阱（财年错位/分部重述/投资收益污染） | `references/us-megacap-quarterly.md` | 仅美股大科技（AAPL/MSFT/GOOGL/AMZN/META/NVDA/TSLA）必读；非美股跳过 |

## 〇、侦探原则（总纲，高于一切细则）

> **通用四条已提炼进 `analysis-principles` §三、§六，本节不重复**：①证据先行、结论最后（§三 4）②不预设嫌疑人（§三 5）③假设必须反证（§三 6、7）④事实与推断分层（§六 13）。**开工前必须同时加载 `analysis-principles`**，否则这四条在本 skill 里就是空指针。

以下是拆解场景专属的三条：

1. **异常即线索**——所有背离、转升、方向相反的数字逐条登记、逐条排查归因，无权跳过。
2. **完整勘查**——核验清单与证据块逐项执行，不因数字好坏增减动作。
3. **程序与表达分离**——分析过程证据先行（侦探式勘查）；报告写作结论先行（金字塔）。分析没跑完，不写一个字的结论；上报告时判断句在前、证据随后。

历史判例（具体公司与数字）一律存 `references/cases-1031.md`，正文只留通用规则与一行指针——规则是 SOP，判例不是本期前提。

## 一、定位与核心原则

对上市公司**已发布**的定期财报（季报/半年报/年报/盈利预告）做逐项拆解，产出一份**结论前置、问题驱动的拆解笔记**（开头先给总结论，再列疑点清单，逐题作答，末尾给证伪条件）。

- **结论前置 + 问题驱动双层结构（1104 老板定稿，修正 1031 版）**：① 报告开头先给**总结论**（一句话定性 + 六维评分 + 关键判断清单 + 未答之问），老板要先知道「这份报表到底怎么样」；② 然后列本期异常问题清单作导览；③ 正文逐题作答（结论→证据→影响），12 类证据全覆盖 → 跨季、跨公司可对比。与 3R 阅读版的「全文金字塔 + 开篇摘要」同一套标准（3R skill 的 report-narrative 第 17、22 条，本仓库不含），拆解不再自成一套。**判例：1104 长江电力三季报，总结论埋在第八节末尾被打回，改为开篇「结论」节**
- **一手双源（1031 老板定）：财报/公告原文 + 管理层电话会内容**。电话会不是可选补充——多期投入指引、业务展望、市场在担心什么、提问者在逼什么，全在业绩会问答里，只看财报会漏掉最大的一块。近 2-4 期 transcript 随包准备（data-requirements.md「非标量随包材料」）。**「一手」的判定口径见 `analysis-principles` §一**：公司自己发布的 transcript/投关记录属 L1 一手；Yahoo/Fool 等第三方转写按来源分档——单一来源属 L3-单源（只作线索），**单源转写 + 一手财报作锚（数字对上公告行号，容差 ≤1%）即可升 L1.5**（详细判据见 references/rules-call.md；双源独立对照是加强项，不是前置条件）
- **横向对比至少 3 期同期（1031 老板定）**：本期 vs 前 2 期同期（如 2026H1/2025H1/2024H1）起步，盯变化异常的数字，再找变化的原因——单期快照看不出拐点，拐点才是决策信号
- **归因纪律（1031 老板定）**：归因必须有足够证据；管理层在财报/电话会里的解释**不得盲信，须交叉核查**（对得上其他数据就采信，对不上就标注并另找我）；电话会上管理层对关键问题**不正面回答的，要自己去找答案**，并把「未答之问」单列
- **双源取数**：数据包里的 L2 结构化序列（定量主源）+ 财报原文 L1 补位（定性 + 定量），两源交叉验证
- **自算核验**：毛利率、FCF、股数勾稽、分部加总、YoY 全部自己算，不抄第三方
- **管理层解释须引原文**：引用管理层说法必须带财报/电话会原文出处，禁止转述他人观点冒充
- **客观中立**：产出客观分析，不含持仓、买卖建议、目标价位
- **不做初步概览**：触发词为「弄懂公司/一页纸/简单看看」时转 3r-framework 技能
- **美股大科技**（AAPL/MSFT/GOOGL/AMZN/META/NVDA/TSLA）：财年错位、分部重述、股权投资收益污染、Prime Day 挪季、诉讼一次性金等公司级口径陷阱见 `references/us-megacap-quarterly.md`

## 二、触发条件

用户要求拆解**某公司某期财报**、或提供财报链接/文件要求分析时触发。典型说法：

「帮我拆解 XX 2026Q2 财报」「XX 季报怎么看」「年报拆解」「财报出来了，拆一下」
「teardown 一下 XX 的 earnings」「XX 中报数据核验一下」

**分流规则**：
- 只要「初步了解/一页纸/弄懂公司」→ 转 `3r-framework` 技能
- 只要「管理层说了什么/电话会议」→ 转 `earnings-call-transcript` 技能
- 本技能 = 已发布财报的**完整拆解**（问题驱动 + 12 类证据覆盖）（数据按 data-requirements.md 备好，电话会材料随包）

## 三、执行流程

**两阶段（2026-11-25 老板定）：「先开大口子，再收紧」。**

粗看阶段追求广度，允许二手源；精查阶段只认一手。两阶段的分界线是「问题列表经老板确认」——分界线之前怎么做都不算数，之后怎么写都要能回源。

> **运行环境分支**：完整本机工作流加载 `references/local-ops.md` + `references/local-orchestration.md`（下文各步骤直接按此取用）；若按最小可移植子集（`cloud-manifest.txt`）独立部署，这两份本机编排文件不在清单内，跳过即可。

```
0. 范围确认（细则见下 §0；公司/期间/报告类型/币种单位，财年≠日历年先定标识）
    ↓
0.3 备料 + 粗看（内部池）（大口子阶段；粗看规则必读 references/rules-attribution.md）
    ↓
0.35 市场担忧扫描（外部池）：券商下修 / 媒体质疑 / 投资者社区 / 外媒（规则必读 references/rules-attribution.md 末）
    ↓
0.4 两个池子归并（同一根因合并，保留原编号；规则必读 references/rules-judgement.md）
    ↓
0.45 分类 + 按「经营稳定性 + 护城河影响」筛出精查清单（规则必读 references/rules-judgement.md）
    ↓ 老板确认这份精查清单   ←←← 分界线
0.5 公司画像（查 profiles/{公司}.md，本 skill 目录）→
       有画像：按画像的专属分析原则执行（口径陷阱/拆分框架/对照组/跟踪表），拆解后回写新发现
       无画像：纯问题驱动骨架执行；深挖过程中发现公司特有方法论（口径陷阱/必须拆的维度/对照公司）→ 拆解完成后新建 profiles/{公司}.md 沉淀
       ⚠️ 画像=方法论（长寿，归 skill 管，git 版本化）；当期活数据、跟踪表数字与产出物导航属本机知识库实体页，不进画像（见 references/local-orchestration.md §一）。分析原则回写画像，别放反。
       查库闸门（上期拆解的判据核销扫描 / 实体页读取 / 「是否已拆过」）= 本机编排，可选、第三方可跳过 → references/local-orchestration.md §一、§四
    ↓
1. 读数据包（validate_bundle.py exit 0；L2 序列 + L1 原文补位已合并；Phase 2: 原文定性材料；Phase 3: 电话会核验——单源转写 + 一手财报作锚，数字对账表必读 references/rules-call.md）
    ↓
2. 自算核验（必读 references/rules-numeric.md；第六条清单全过，用脚本算，禁心算；计算器覆盖范围与临时核验脚本的落盘要求见 references/local-ops.md「执行器对照」）
    ↓
3. 按「结论前置 + 问题驱动」骨架成文（必读 references/rules-language.md + references/rules-judgement.md；第五节：先给总结论，再列问题清单，逐题作答，末尾给证伪条件，12 类证据全覆盖）
    ↓
3.5 配图（必读 references/local-ops.md 1.6 节：文字稿完成后逐节判哪里需要图，禁预设张数；出图能力可选 / 第三方可跳过）→ 出图 → 回填 `![...]`；vision 自查与 HTML 渲染属本机编排 → references/local-orchestration.md §三
    ↓
4. 复核（每节数据来源标注齐、自算式齐全、管理层引用有出处、一次性项已处理；电话会四项自检按 references/rules-call.md 7.7、态度读数按 references/rules-call.md 7.8；交付前必读「验收清单」节）
    ↓
5. 交付（必读 references/rules-language.md 输出格式 + references/local-ops.md；HTML 渲染与推送渠道等本机链路见 references/local-orchestration.md §三，第三方可跳过）
    ↓
6. 收尾（必读 references/local-ops.md；十二：上期判据核销落表；归档入账为本机编排，可选 / 第三方可跳过 → references/local-orchestration.md §六）
```

### 0. 范围确认（动笔前必做）

- 四要素：**公司 / 期间 / 报告类型**（季报/半年报/年报/盈利预告）/ **币种与单位**；非人民币币种禁用裸 `¥`（日元标 JPY、美元标 USD/$、港元标 HKD，1108 定）
- 财年 ≠ 日历年或采用 `52/53 周财年` 的公司（如苹果/耐克/阿里巴巴/微软/英伟达）先核对财年截止日、期间归属与对应日历区间；若拆年报隐含的 Q4 单季（年报减前三季）或累计制季报，先按 `references/rules-numeric.md` §7 统一单季序列及毛利率/费用率/现金流口径，再进入归因与评分
- 🔴 CHECKPOINT：财报窗口期（7–8 月中报、3–4 月年报）先确认**最新已发布报告是哪一期**——期间不确定 🛑 STOP 先问，禁止默认用上一期当「最新」
- 核验闸门：第 1 步任一项关键数据缺失 → 不进入成文，先回源补数；标「数据暂缺」须走三层判定（换源表述 → 换数据源 → 确认真无）后再落
- 🔴 CHECKPOINT **数据整备双入口闸门（本机规则见 `../invest-shared/gate-and-context.md` §二点五）**：进入第 1 步前，按运行环境择一路由完成校验并通读原文/transcript，**正式分析阶段禁取数**：
  - **入口 A（默认；本机有数据生产者或已有现成 `bundle.json` 必走）**：按 `../invest-shared/data-bundle.md` 备齐 `bundle.json`、通过 `python3 scripts/validate_market.py <工作目录>/bundle.json`（exit 0）并配合原文/transcript，再跑 `python3 scripts/calc_verify.py <工作目录>/bundle.json`；**本机有生产者时禁止跳过 `bundle.json` 退回手工抠数**，重要缺口显式标注并回补生产者。
  - **入口 B（仅限无生产者且无现成 `bundle.json` 的单期原文直提场景）**：按 `references/raw_inputs.md` 从财报原文（`.txt`/`.htm`/`.md`）直提 `raw_inputs.json`（PDF/HTML 等无稳定行号原件使用 `locator.tier: "section"` + 章节/附注名 + ≥6 字原文短句）→ 跑 `python3 scripts/calc_verify.py raw_inputs.json`（过三市场 blocking 硬闸与五条会计恒等式）；仅当执行环境无法运行 Python 时，才按 `references/rules-numeric.md` 逐节输出可复核的手算台账。

## 五、报告骨架：结论前置 + 问题驱动（1104 老板定稿）+ 12 类证据必须覆盖

> **结构规则（优先级高于一切模板）**：报告按「总结论 → 问题清单导览 → 质量维度骨架 → 证伪」四段组织——
> ① **开头先给总结论（1104 老板定，最高优先级）**：一句话定性 + 六维评分表 + 3-5 条关键判断（每条一句话带关键数字，不复述证据）+ 本季最大未答之问。要求：读完这一节就能下判断，不用翻到末尾。评分表放开头，末尾不再重复。
> ② 紧接着把本期异常数字列成**问题清单**（问数由内容决定，有几问写几问，不为凑数硬编；每问必须是一个投资人真想知道的疑问，不是科目名换问号）——清单是导览，给读者一张「本期要看什么」的地图，并标注每问在哪几节作答。
> ③ 正文**仍按质量维度骨架一步步拆**（经营→盈利→现金→资本配置→事件→估值），保持读者对整份财报的完整印象；各节在标题里标注回答了哪几个问题（如「三、盈利质量：…（回答疑问 1）」），在拆解中把对应问题答掉；**标题鼓励写论点式**（保留 `## 二、`~`## 七、` 章节编号便于检索），括号尾缀 `（回答疑问 X）` 可选、不强求——与 `references/rules-language.md` 铁律 11「标题写论点不写流程」一致；
> ④ 每个主体节开头一句**质量判断**（好/一般/差 + 依据），然后证据；影响直接写进段落自然收尾，不挂固定标签；
> ⑤ 末尾按 `templates/report-template.md` 统一 14 节固定顺序收口：**八、判断与证伪条件**（含 `### 8.3 判断—证伪对照表` + 上期判据核销，不再重复评分表与一句话总判）→ **九、接下来要盯的 N 件事** → **十、沉默登记** → **十一、本次回答了哪些重要问题** → **十二、没答完的问题与建议** → **十三、资料链接与自算留痕** → **十四、免责声明**；证伪条款三要素与对照表的唯一定义在 `references/rules-numeric.md` 第 23 条，本节只规定其位置。
> ⑥–⑨（末尾两节的具体要求、反向检验与沉默登记、问题全集、基本盘）见 `references/rules-judgement.md`。
>
> 12 类内容（营收/盈利/现金流与资本配置/股东回报/里程碑/战略动作/估值/同业/判断/关键时点/资料/免责）是**证据覆盖清单**，必须全部覆盖并融入各节。**禁止把正文做成纯问答**（判例：丢全局骨架，读者只剩零散答案，见 git log）。
>
> **交付前机械断言（结论前置是否真的落地，禁靠印象）**：`grep -n "^## 结论" 报告.md` 的行号必须小于 `grep -n "个疑问"` 的行号；结论节内必须同时含六维评分表、≥3 条关键判断、「未答之问」字样；第八节内不得再出现评分表与「一句话总判」（重复即失败）；**8.3 判断—证伪对照表的数据行数必须 ≥ 结论节编号判断条数（H7：少一行＝有一条判断没有证伪条件；多行单元格按一行计，语义对应关系仍归 L2 人工兜底）**。上述断言 + 禁词 + 勘查记录块统一由 `scripts/accept_report.py` 执行并给退出码（见 `references/local-ops.md` 1.5 第 5 条），人工 grep 只作抽查、**不作为验收凭据**。
>
> 每处标注【来源】：数据包字段=tier+provider（行情注 as_of）；原文=财报 TXT（带行号）；电话会=transcript。完整可填充骨架见 `templates/report-template.md`（已按结论前置 + 问题驱动改写）；骨架与证据块原文见 `references/rules-language.md`（章节骨架）、`references/rules-attribution.md`（营收结构等）、`references/rules-numeric.md`（盈利/现金流）。

## 验收清单（交付前逐条过，禁靠印象）
- 机械断言 H1–H8 + F1–F3：`python3 scripts/accept_report.py --md <草稿.md> --out <批次>/ACCEPT-<TICKER>.md`，退出码非 0 不得交付（逐条判据见 `references/local-ops.md` 1.5 第 5 条与 7.7⑤）。独立/轻量环境改跑 `scripts/lint_report.py --md <草稿.md>`（同源断言，H8 恒 SKIP、F2 无配图时 SKIP）——F3 自动定位「资料链接 / 手算台账 / 自算留痕」节（兼容 14 节版 `## 十三、` 与旧 11 节版 `## 十、`），在独立模式走**双正证据制**：① 给出随最小清单（`cloud-manifest.txt`）附带的 `scripts/calc_verify.py` 可复现命令（含 `.json` 输入或显式指标参数）**及**关键算式结果，**或** ② 无 Python 环境时的可复核手算台账（`references/rules-numeric.md §N` 引用 / `*.bc` 记录 / 「手算台账」字样）才算 PASS；空节、缺节、「本稿无脚本参与」等空话、仅写 `calc_verify.py` 名称而无命令与算式、或引用未包含在最小清单内的脚本（`accept_report.py`、自定义 `*.py` 等）→ 一律 **FAIL**（exit 1）。
- 数据包与指针：`python3 scripts/validate_market.py <工作目录>/bundle.json`（入口 B 用 `python3 scripts/calc_verify.py raw_inputs.json`）exit 0；`python3 scripts/check_paths.py --all-docs` MISS=0。
- 自算留痕：报告「十三、资料链接与自算留痕」（旧稿「十、」）给出 `calc_verify.py` 命令串 + 算式（本机亦可用 `<TICKER>_calc.py`；无 Python 环境用 `rules-numeric.md` 手算台账）。

## 十三、版本记录

当前版本见 frontmatter `version`（v1.18.0），标题与本处三处必须同值；**版本史见 git log**（历次改动的判例随提交信息留存）。**当前版本号只在这三处写死，禁止再写进正文规则**（`skill_version` 触发重算时读 frontmatter）；指向历史条目的引用（如「v1.5.1 判例」）不在此列。

---

> **运行环境**：本 skill 只依赖 Python 3.10+ 标准库与 `../invest-shared/`；作者本机的执行平台适配（工具名映射、路径变量、行为分叉）见 `references/local-orchestration.md` §七，第三方可跳过。
