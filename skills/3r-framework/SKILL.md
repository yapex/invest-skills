---
name: 3r-framework
version: 2.14.2
license: MIT
description: >
  巴菲特 3R 投资判断清单（Right Business × Right People × Right Price）。
  触发词：「3R分析」「值得投吗」「是不是好公司」「研究一下XX」「护城河分析」「3R」「买入区间」。
---

# 巴菲特 3R 投资清单（Right Business × Right People × Right Price）

> 不只做财务扫雷——用 3R 回答「是不是好生意、谁在管理、值什么价格」，**产出「定级＋理想买入区间＋卖出线」**。

**核心原则**：① **先立问题再填维度**（`references/buffett-28-questions.md`）② **观察窗 5–10 年**（核心判据用 **10 年 FY 序列**，不足 10 年标样本量警告；`triage.py` 允许 5 年起跑但需标注）③ **一票否决制**：关键存在性/独占性不过关直接停止，不做加权总分 ④ **事实与判断分离**（L1/L2/L3 标注 + 推导步骤）。

**文档地图**：契约与取数 `data-requirements.md`｜分市场口径 `markets/cn/requirements.md` · `markets/hk/requirements.md` · `markets/us/requirements.md` · `scripts/market_specs.py`｜共享基座 `../invest-shared/data-bundle.md` · `../invest-shared/scripts/validate_bundle.py`｜参考手册 `references/competitive-history-research.md` · `references/pricing-power-crisis-test.md` · `references/bidding-3r.md` · `references/regulated-utility-3r.md` · `references/strategy-drift-research.md` · `references/g3-valuation.md` · `references/external-valuation-crosscheck.md` · `references/right-business-quick-screen.md` · `references/report-narrative.md` · `references/layout-spec.md` · `references/execution-notes.md` · `references/pitfalls-full.md` · `references/local-orchestration.md` · `references/japan-market-data.md` · `references/hk-market-field-map.md` · `references/us-market-field-map.md`｜图表 `templates/charts/README.md` · `templates/charts/render_charts.py`。

---

## 〇、时间尺度：3R 与季报的分工

1. **判据输入 = 10 年 FY 序列**（1.3/2.6/3.1–3.6）；最新季报仅用于 `triage.py` 与「趋势有没有断」的**证伪观察**。
2. **禁止单季数字直接当长期判据**（如单季 FCF 替代 3.1/3.2 十年序列）。
3. **当期季报重述前文**仅当：**核心变化 >5%**（盈利趋势反转/护城河侵蚀/资本配置转向）或**触发已登记证伪条款**。≤5% 波动与当期新事件进「最新季报检验与证伪核销」短段。
4. **季度数字 ≤5% 原则**：全文 Qn 标签数字占比不超 **15%**。
5. **最新中报/季报进同一张表**：十年 FY 之后补最新累计期与同比变动，表末一句话定「趋势是否延续」。
6. **分歧只落定性边界**（护城河真伪/提价机制/资本配置态度），季报波动由 `earnings-teardown` 吸收。
7. **报告版本按季度迭代**（如 `2026Q1 → 2026Q3`），不写「基于某天季报」。

---

## 一、触发条件

「3R分析 / 值得投吗 / 是不是好公司 / 研究一下XX / 护城河分析 / 买入区间 / 估值区间」→ 启动本流程（需「好公司筛选」「3R」「买入区间」）。**不触发**：仅查单期财报（`earnings-teardown`）、仅财务排雷（`risk-scan`）。

## 一.5 轻量快筛

输入为外部 write-up（无十年一手包）时，走 `references/right-business-quick-screen.md`：Too Hard 门 → 投资人五问 → 芒格三选（`Yes`/`No`/`Too Hard`），每篇 5–8 分钟。

---

## 二、执行流程

```
Step 1 标的代码确认 → Step 2 查旧档与台账（CHECKPOINT） → Step 2.5 分诊 triage.py（CHECKPOINT）
  → Step 3 数据校验 + 计算器群 + G3/DCF → Step 3.5 FCF 滚动基金 + 诚实性检查
  → Step 4 年报/电话会 L1 原文核实 → Step 5 risk-scan 排雷联动
  → Step 6 烟蒂股分叉/综合裁决（CHECKPOINT） → Step 7 输出成文与验收归档
```

### Step 1 & Step 2 标的确立与分诊前查库

- 规范码：`sh600519`/`hk00700`/`usAAPL`；日股/未覆盖市场备包配方见 `references/japan-market-data.md`。
- 本机查实体页、快照 `snapshot_3r.json` 与承诺台账流程见 `references/local-orchestration.md` §1。**CHECKPOINT**：近期已有同版本报告则确认覆盖/增量。

### Step 2.5 报告期分诊

```bash
python3 scripts/triage.py <bundle.json> --db-root <snapshots_dir> --events-file <events.json> [--current]
```

| 档位 | 条件 | 行动 |
|---|---|---|
| `FAST` | 距快照无新财报且无重大事件 | 沿用快照结论，仅刷新股价/PE分位/汇率，重算安全边际 |
| `INCREMENT` | 有新财报但无战略变更/大并购/人事换帅/监管冲击 | 静态项沿用；重跑动态项（3.1–3.6、情绪温度计、台账核销） |
| `REVERDICT` | 有新财报且触发战略/并购/管理层/监管事件，或台账被证伪 | 增量重算 + 重点重审存在性/独占性/People/Price 估值基数 |
| `FULL` | 无历史快照、或满一年、或跨行业/商业模式根本变更 | 走完整 Step 3–7 |

**CHECKPOINT**：打印分诊单由用户确认档位后进入 Step 3；本机快照写入格式见 `references/local-orchestration.md` §4。

### Step 3 预检与固化计算器（禁止手抄替代）

1. **统一入口预检+核心计算**：
```bash
python3 scripts/run_3r_check.py <bundle.json> [--check-only | --skip-validate]
```
默认先跑 `scripts/validate_market.py <bundle.json>`（按 `meta.market` 自动调 `../invest-shared/scripts/validate_bundle.py` 与 `markets/{cn,hk,us}/requirements.md`，缺阻塞字段 exit 2 并提示 `requirements_diff.py` 排查命令），exit 0 后依序跑以下固化脚本（字段契约见 `data-requirements.md` §五）：
- `python3 scripts/consistency.py <bundle.json> [--verify-dir <年报TXT目录>]`：10 年营收/归母 CAGR、下滑年（A 股营收优先 `total_revenue`；归母逐年对照年报误差 ≤0.5%）。
- `python3 scripts/gold_content.py <bundle.json> [--shares <股>] [--mv-base <年:亿>]`：3.1 净现比、3.2 CapEx/净利、3.3 十年均值 ROE（归母分母）、3.4 增长趋势、3.5 FCF 滚动基金与股东总账。
- `python3 scripts/shareholder_return.py <bundle.json>`：3.5 融资净流出占比与再融资摊薄年份。
- `python3 scripts/roiic.py <bundle.json> [--mkt1 <留存$1>] [--np-file <清噪.json>] [--xbrl-file <10K.json>]`：3.6 记分卡 v2（形态分类 + 双口径判档 + 隐含存量 ROIC；归母波动 >±30% 自动 ⏸️ 需 `--np-file`）。
- `python3 scripts/pe_percentile.py <bundle.json> [--metric pe_ttm]`：10 年 PE 分位（有效点占比 <80% 只作参考；标明 `PE口径=<method>`）；回购分位用 `python3 scripts/buyback_percentile.py <bundle.json> --buyback-file <回购.json>`。
- `python3 scripts/market_position.py <bundle.json> --peers <a.json,b.json> [--l2-file <l2.json>] [--restated-file <r.json>]`：2.6 鱼塘双份额（Q4<0 校验；内置 `scripts/data/restated.json`）。
- 原文 CF/CapEx 补充：`python3 scripts/annual_cf_extract.py <bundle.json> --dir <年报TXT>`（A 股）；`python3 scripts/annual_series_extract.py <code> --dir <年报TXT>`（港股 `CapEx=物业设备+无形资产` 两行合计）。
2. **双跑估值**（`references/g3-valuation.md`）：
```bash
python3 scripts/g3_valuation.py --bundle <bundle.json> --equity-parent <亿> --goodwill <亿> --cash-net <亿> --inv-listed-fv <亿> --inv-unlisted-bv <亿> --tax-rate <小数> [--e0-pre <亿> --fx-to-cny <汇率>]
python3 scripts/dcf_scenario.py <基数亿> --bundle <bundle.json> [--g3 <G3每股>] ...
python3 scripts/implied_growth_revalue.py ...
```
   - A 股包元÷1e8；**港股绝对值全人工传 RMB 亿**并传 `--fx-to-cny`（HKD→CNY 央行当日中间价，如 0.8482；倒数 exit 2）；日股配方见 `references/japan-market-data.md`；中短期/重估用 `implied_growth_revalue.py` 反推现价隐含十年 g。

### Step 3.5 FCF 滚动基金与股东回报双口径核查

1. **公式与分账**：`FCF = CFO − CapEx − 无形资产（若有）`（全为现金付款口径，不用计提口径）。五分账核对：`现金分红 + 回购注销 + 对外投资净投入 + 定期存款净增 + 实物分派`（占 FCF %）。
2. **留存 $1 创造市值（3.5）**：`分配 = 现金分红 + 回购注销`（不含还债/利息）；`留存 = FCF − 分配`；`留存$1创造市值 = Δ市值 ÷ 留存`；按加权资金占用期算等效年化回报 = `(创造市值)^(1/占用年数) − 1`（目标 `≥ 1/MOIC` 对应底线，通常 ≥12%）。
3. **诚实性 PE 检查**：对比期初/期末 PE（若大幅压缩如 33x→15x 仍超 1.0 则含金量极硬；若靠估值扩张撑起则剔除扩张再算）。
4. **高回购企业股东总账与 ROE 双口径**（苹果案模板）：
   - **账面 ROE**（可能 >100% 是缩表回购的自然红利，非噪音）；
   - **经营 ROE（模拟全部留存）**（剥离回购分红看生意本身是否递减）；
   - **股东总账 MOIC** = `(期末市值 + 累计分红 + 累计回购) ÷ 期初市值`（回购视同落袋现金，不假设再投入）。
5. **四答模板（必须逐问作答）**：①赚了多少真钱（10 年 FCF）②钱去哪了（五分账占比）③留下的钱值不值（留存$1创造市值+等效年化）④估值有没有作弊（诚实性注）。

### Step 4 年报原文与电话会核实

用 `python3 scripts/filings_grep.py <TXT> <词族>...` 与 `python3 scripts/txt_table_windows.py` 回查最近 2–4 期年报/季报/电话会纪要：
- **核心词族**：
  - 错认/反思：`失误|错误|教训|遗憾|未达预期|不足`（英 `mistake|disappoint|regret|error`；注意美股 10-K 常零命中，标「待股东会核实」不直接判 ❌）。
  - 战略措辞时间线（3–5 年）：`战略|愿景|目标|聚焦|转型|退出`（参考 `references/strategy-drift-research.md`）。
  - 提价/定价权：`提价|调价|涨价|出厂价|终端价|年降`（英 `price increase|pricing|discount`）。
  - 资本配置与股东回报：`分红率|派息|回购|资本开支|并购|再融资|定增|配售`（英 `repurchase|dividend|capital allocation|CapEx`）。
  - 激励与关联交易：`股权激励|期权|限制性股票|关联交易`（英 `stock-based compensation|RSU|related party`）。
  - 电话会必查：未来 2–3 年 CapEx 指引、股东回报节奏承诺、分析师最尖锐的连续追问——**没查纪要就写悲观情景＝漏掉最大假设**。

### Step 5 & Step 6 排雷联动、烟蒂分叉与确认

- 若 3.1–3.6 有红旗（净现比持续 <0.7、负债激增、商誉高企等），调 `../risk-scan/SKILL.md` 排雷核查。
- **烟蒂股分叉**：仅当「非优秀护城河但价格远低于清算净现金/资产（市值 < 净现金或 P/B 极低）」时走烟蒂路径（Right Business 可只做「底线不毁值」验证，**但 Right People 仍不可省**——防大股东掏空，坑点 13）。
- **CHECKPOINT**：形成最终定级与估值区间后进入成文。

---

## 三、3R 清单本体

### 第零部分：框架入口规范

1. **分部拆解与变/不变分栏**：先按业务/区域分部拆解（至少分「主力基本盘」与「新增/第二曲线」；无分部披露时按整体口径并降可信度一档）。对核心生意立**双栏表**：① **变的部分**（竞争格局、渠道、技术、资本开支）② **不变的部分**（需求之根、商业模式本质、壁垒机制）。
2. **主动 vs 被动增长四象限**：按增长来源标 `A 主动供给扩张/提价` / `B 行业β顺风` / `C 周期/一次性脉冲`，**核心结论不可建立在 C 类脉冲上**。
3. **2×2 落格判卷总表**：汇报开篇先呈总表：

| 维度 | 核心判语 | 等级（✅/⚠️/❌） | 最关键数字证据 | 证伪条件与时点 |
|---|---|---|---|---|
| 1. 存在性 | | | | |
| 2. 独占性 | | | | |
| 3. 含金量 | | | | |
| 4. Right People | | | | |
| **综合定级** | **优秀 / 合格 / 观察 / 剔除** | 对应仓位档位 | — | — |

4. **3.1 不适用双口径处理**：金融/类金融、重预收平台或跨期确认特殊业态，3.1 净现比不能单用 OCF/净利硬卡，必须**主表口头说明原因 + 并列替代现金流验证指标**（如自由现金流/监管资本增量）。
5. **四档定级分界线**（帕布莱一票否决优先于总分）：
   - **优秀**（重仓候选）：树干①②③全 ✅（允许单一 ⚠️ 且可解释）+ People 无一票否决红旗；
   - **合格**（标准配置）：①② 稳固（无 ❌），③ 或 People 有可控 ⚠️；
   - **观察**（暂不买/轻仓跟踪）：独占性存疑、周期脉冲难剔、资本配置正在变坏但未实锤；
   - **剔除**（禁止买入）：能力圈外、需求伪命题/衰败、抹掉被无缝补位、长期烧钱/造假嫌疑或 People 诚信一票否决。

### 第一部分：能力圈自检门

- **1.1 一句话商业模式**：能用「向谁卖什么、怎么收费、赚哪一段差价/效率钱」一句说清且不依赖概念包装；说不清 = **Too Hard 直接退出**。
- **能力圈边界**：若主要利润来自不可预测的技术路线赌博或复杂多业务金融套利，停在门口并标「能力圈外」。

### 第二部分：Right Business（17 问，含三树干）

#### 树干① 存在性（1.1–1.5）：十年后还需要它吗？

- **1.1** 生意一句话说清（同能力圈门）。
- **1.2 需求之根**：人性习惯/成瘾/刚需 ✅｜技术路线迭代风险 ⚠️｜政策补贴驱动 ⚠️（补贴停即亡 = ❌）。
- **1.3 10 年经营历史一致**：10 年营收无无故崩盘；周期冲击需写明年份与成因（公用事业/水电见 `references/regulated-utility-3r.md` §1 区别产量型与经营性衰败）。
- **1.4 行业结构性衰败**：被技术替代/人口结构外迁/政策清退 = 一律降级或 ❌。
- **1.5 宏观/商品单一押注**：盈利完全系于单一商品/利率/汇率预测且无成本定价保护 = **一票否决**。
- **底盘锚定（L0/L1/L2）**：`L0` 客户不可替代真需求 → `L1` 商业变现路径 → `L2` 行业空间验证。

#### 树干② 独占性（2.1–2.8）：凭什么轮到它做？

- **2.1 抹掉测试（一票否决门）**：明天把公司从行业抹掉，客户/下游能否毫无痛感被竞争对手无缝补位？能补位 = 无护城河 = ❌；定点/招投标生意按重建期给 ⚠️ 并见 `references/bidding-3r.md`。
- **2.2 护城河四分法与双向战史**（`references/competitive-history-research.md`）：
  - 四形态（至少一真）：品牌心智/定价权、高转换成本、网络效应（双边/单边）、规模/资源成本优势（需满足**3 判据**：不可复制资源/地理独占/学习曲线，禁把「规模大」混同「壁垒」）。
  - **双向战史（受攻史 × 出击史）** + 评级 ✅✅ / ✅ / ⚠️ / ❌：必须双语/跨源核对；验证**锁定三层**（合同/系统/生态）及**L3 分发层二分**（独占分发 vs 流量采买）。写出**侵略者经济账**：对手抢走 1 单位份额需要多花多少获客/补贴成本、几时回本？
- **2.3 傻瓜测试**：若需要天才 CEO 持续高难度并购/赌赛道才不掉队，= ⚠️；普通职业经理人按常规流程就能守住基本盘 = ✅（辅看销售费用率长期稳定性）。
- **2.4 提价权（危机压力测试）**（`references/pricing-power-crisis-test.md`）：
  - **正向**：毛利率 ≥40% 且十年波动 <±5pp + filings 真实提价记录 + 量未萎缩；**反向五判据与伪提价六问**剔除「靠原料跌/换包装/赊销压货」假提价；按 A/B/C 评定红灯/盲区。
  - **分叉**：管制定价/公用事业走 `references/regulated-utility-3r.md` §2（单位价序列 + 量价拆解 + 市场化占比）；招投标生意走 `references/bidding-3r.md` 四形态与四姿势。
- **2.5 侵蚀因子监测**：列出正在啃食护城河的 2–4 个具体力量（新平台、技术平权、客户自研、PE 低价接盘、政策让利）并配可观测季度指标。
- **2.6 鱼塘与头号竞品横向对比**：界定真实可比对手集（「鱼塘内份额」禁称「行业绝对份额」，L2 行业口径需 ≥2 独立信源差 <20%）；用 `market_position.py` 输出自家与头号竞品 **4 指标 10 年并排表**（营收份额、利润份额、毛利率/ROE、CapEx 效率）。
- **2.7 独特性归因**：毛利率/ROE 显著高于同行时，必须归因「**人无我有**（品牌/稀缺/专利/网络）」还是「**同工效率领先**（周转/良率/人力）」，两类估值与持久性截然不同。
- **2.8 招投标/2G/2B 专项**：满足触发条件（政府国企招标/集采/年降、前五大客户 >20%+高预收、定点/认证周期）必跑 `references/bidding-3r.md` 三问四形态四姿势与联动硬规则。

#### 树干③ 含金量（3.1–3.6）：利润有多少变成真钱？

- **3.1 净现比**：10 年均值 `OCF/归母净利 ≥ 0.8`（且应收+存货增速 ≤ 营收增速）；持续 <0.7 踢去 `risk-scan`；特殊业态走第零部分第 4 条并列指标。
- **3.2 CapEx 效率**：10 年 `CapEx/净利 ≤ 50%` 为优，>100% 重资产红旗（分清维持性 vs 扩张性 CapEx；港股必按现金 CFI 两行合计）。
- **3.3 ROE 质地**：10 年均值 >15%（归母分母），检查是否靠高杠杆/低有效税率/少股东权益虚增（并查资产负债率十年趋势）。
- **3.4 盈利持续性**：10 年营收与利润增长跑赢通胀/行业平均，利润率不长期下行；公用事业结合产量恢复验证。
- **3.5 资本创造检验**：7–10 年窗「留存 $1 创造 ≥ $1 市值」+ FCF 分配占比（详算见 Step 3.5）。
- **3.6 增量资本回报 ROIIC 记分卡 v2**（`roiic.py`）：
  - 第 0 步：先清噪分子（扣非/Non-IFRS，波动 >±30% 给 `--np-file`）；第 1 步：识别资本形态（重资本扩张型 / 轻资本高回报 / 资产注入跳变 / 缩表回购型）；第 2 步：双口径判档（整体窗与分段窗 `ΔE/ΔIC` + 隐含存量 ROIC）。资产注入公司看注入后 2–3 年利润兑现（`references/regulated-utility-3r.md` §5）。展示权重按商业形态定，不机械一刀切。

### 第三部分：Right People（五流骨架 × 六维评分卡 × 九项核查）

1. **资金五流向骨架**：逐流核查管理层把自由现金流配去哪：① **投现有核心业务**（高/低回报）② **对外并购**（成败与商誉比）③ **分红**（必用现金流表 CFF 实付 `dividends_paid`，**严禁 DPS×股本倒推**；A 股注含利息）④ **回购**（真注销还是只对冲期权摊薄；`buyback_percentile.py` 验是否低位买）⑤ **增发/发股与 SBC**（净头寸是净发股摊薄还是净收缩）。
2. **六维评分卡**：

| 维度 | 过线标准 | 一票否决/红旗 |
|---|---|---|
| 1. 错认记录 | 主动检讨失误（含任内错），坏消息放正文前 1/3 | 十年零错或全推前任/外部 |
| 2. 口径与可读性 | 口径恒定、坏消息不藏附注 | 频繁改口径（只改不报） |
| 3. 无声漂移 | 战略调整必披露且带时间表回顾 | 高调启动→悄悄消失→零回顾 |
| 4. 并购纪律 | 抵制盲目跨界并购、主业专注 | 连续高溢价并购+商誉占比高/减值 |
| 5. 激励结构 | SBC/期权记作费用，业绩锚定长期回报/ROIC | 仅锚定规模/短期股价，高 SBC 假装不算成本 |
| 6. 股东回报与诚信 | 分红回购真金白银、无大股东掏空与关联输送 | 高分红+高频增发套现、利益输送 |

3. **第六维九项量化核查（1–9）**：①分红率与连续年数 ②回购真实注销比例与买点分位 ③历史增发/配股融资净流入次数与目的（买资产 vs 圈钱）④大股东/关联方资金占用与担保 ⑤实控人质押率与减持史 ⑥高管薪酬与利润背离度 ⑦SBC 占归母/非 IFRS 净利比例 ⑧可疑会计重分类/审计意见变更 ⑨承诺台账历史兑现率。
4. **两问锚点收口**：① 这群人如果明天不上市、这是他们自己家 100% 股权的公司，他们还会做同样的分红/并购/投入决策吗？② 作为小股东，你能坐在车上安心睡 5 年吗？

### 第四部分：Right Price（P1–P5 ＋ 买卖区间锚点）

- **P1 盈利基数关**：常态化股东盈余 / 扣非归母（剔脉冲年、扣 SBC 真实利润）；一次性损益年禁当基数（必须双口径并报并注明差额）。
- **P2 折现率关**：`r ≥ 10 年期国债利率 + 风险溢价`（A 股常规 10%、公用事业并列 9% 对照、港美股 8.5–10%）。
- **P3 估值双轨跑（DCF + G3）**：常规/重资本标的取 `MIN(DCF, G3)`；轻资产提价型/缩表型若 G3 < 中性 DCF × 80%，DCF 保持并在正文提一句「G3 极端防守底座 = X（轻资产盲区）」，三层明细放附录。
- **P4 温度计与外部交叉**：PE 十年分位（>70% 收紧、>90% 禁买；标有效点数与 `PE口径`）；周期股并列席勒 10 年均值 PE；跨市场港股汇率取 `as_of` 当日央行中间价；可用聂夫双模型（`references/external-valuation-crosscheck.md`）交叉验证。
- **P5 逆向开关与极简输出**：仅当树干①②无损且受「非长期风险暂时惩罚」才可逆 K 线看买点（防蟑螂理论）；**正文 Price 极简 ≤ 半屏（占全文 ≤10%），推算明细与敏感性矩阵入文末附录**。

### 买卖区间锚点

1. **理想买入区间 `[Low, High]`**：由保守–中性情景下沿折让（双 ✅ 优秀且兑现高取 20% 安全边际，含 ⚠️ 取 25–30%+）与历史低估值/G3/回购下限锚定。
2. **卖出三线**：① **红线价**：触及预期年化回报跌破宽基下限（6–8%）或双轨极端高估（PE ≥ 历史高分位/50x 或隐含增长远超可能，参照唐朝 3 年 150% 高估/合理 25–30x 动态换算）② **逻辑破坏线**：H1–H5 证伪条款任一实锤（先卖出再重算）③ **更优替代线**：同确定性下发现明显更高 IRR 标的。
3. **悲观情景五步配方（防拍脑袋吃掉高投入）**：① 从电话会/年报拿未来 2–3 年 CapEx/费用指引实数 ② 区分维持性与扩张性增量 ③ 按最保守增量转化率（甚至 0 回报折旧）压低显性期 FCF ④ 核对账面净现金+投资公允（九折/六折）缓冲 ⑤ 算出极端压力每股底座——**禁用未查纪要的拍脑袋减半**。
4. **现价隐含市场看法**：用 `implied_growth_revalue.py` 或 `g3_valuation.py` 反解现价对应未来 10 年隐含 `g`，明确点出市场在定价什么预期及多空分歧参数。

---

## 四、输出格式与质量铁律

1. **结构与语序**：开篇 **Business > People > Price**（价格只一行带过）；用数字编号（`1 / 2 / 3`），**禁用「树干一」等内部术语**；眉标含 `as_of` 与 `data_through`；不复述下文章节标题。
2. **叙述为骨，表格为证**：核心分析用完整逻辑段；数据对照用表格（10 年滑表**最新年在左**，后跟最近期）；判断段素净，仅 `**判断：**` 加粗，节间不加横线。完整排版与语言规范见 `references/report-narrative.md` 与 `references/layout-spec.md`。
3. **图表规范**：使用 `templates/charts/render_charts.py` 与 `templates/charts/build_pe_series.py` 生成（5 主题图名固定：`chart_roe.png` / `chart_gm.png` / `chart_cash.png` / `chart_capex.png` / `chart_pe.png`，图题写论点，无 matplotlib 环境跳过出图只交 Markdown）。
4. **信源分级标注**：🟢 L1 原文（本机 `tier: line` 标文件+行号；PDF/HTML 等无行号原件 `tier: section` 标段落）｜🟡 L2 结构化/电话会/多源核验｜🔴 L3 单一第三方（严禁作财务判卷依据）；非人民币一律写 `USD/HKD/JPY` 代码，禁单用 `¥`。
5. **边界与证伪表（H1–H5）**：文末集中一张证伪表，每条占一列：`条款编号 | 监控指标 | 数字阈值 | 验证时点 | 触发动作`。
6. **判卷沿用刷新**：`FAST`/`INCREMENT` 沿用旧判卷时，现价、PE 分位、汇率必须刷新至当前 `as_of`。

---

## 五、核心坑点与防踩索引

11. **判卷纪律**：禁跳步、禁缺证据硬给 ✅、禁拿单季替代 10 年序列；11c 分部披露不稳时双口径并报；13 烟蒂股仍需查 People；15 单位核对齐（`--shares` 在 `gold_content.py` 为股、`g3_valuation.py`/`dcf_scenario.py` 为亿股）；20 一次性减值基数用常态化；24 折现公式用 `(1+r)^t`；25 DCF 双口径并报；26–41（分子清噪、鱼塘三铁律、净现金重算、CapEx 两行合计、港股汇率护栏等）完整 41 条清单见 `references/pitfalls-full.md`。

---

## 六、产出验收与归档

1. **路径指针检查**：`python3 scripts/check_paths.py --all-docs`（须 `MISS=0`）。
2. **报告机械验收**：`python3 scripts/lint_report.py --md <report.md> --mode local`（兼容历史 `--mode cloud`）。
3. **快照沉淀**：`python3 scripts/snapshot_3r.py ...`（模式与本机实体页/台账归档流程见 `references/local-orchestration.md`）。
