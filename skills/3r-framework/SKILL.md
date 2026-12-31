---
name: 3r-framework
version: 3.7.0
license: MIT
description: >
  巴菲特 3R 投资判断清单 v3.0（Right Business × Right People × Right Price）。
  触发词：「3R分析」「值得投吗」「是不是好公司」「研究一下XX」「护城河分析」「3R」「买入区间」。
---

# 巴菲特 3R 投资清单（v3.0 十项核心骨架）

> 用 **10 年 FY 序列**回答「是不是好生意、谁在管理、值什么价格」，产出**定级 + 双档买入线（合理建仓线 / 重仓击球区）+ 卖出三线 + H1–H5 证伪表**。**一票否决制**（`M0`/`B1`/`P2` 不过即出局，不做加权总分）；最新中/季报置最左首列仅验趋势与证伪，禁替 10 年判语。开工并行加载 `../invest-shared/analysis-principles/SKILL.md` 与 `../invest-shared/attribution-protocol.md`。单期拆解走 `../earnings-teardown/SKILL.md`，排雷走 `../risk-scan/SKILL.md`。

## 一、触发与分工

单期拆解走 `../earnings-teardown/SKILL.md`，财务排雷走 `../risk-scan/SKILL.md`；本流程直接从主结论与 2×2 总表开篇，不设「第零部分」。

## 二、执行流程（6 步）

1. **查库与契约**：规范码 `sh600519`/`hk00700`/`usAAPL`（日股见 `references/japan-market-data.md`）；查旧档见 `references/local-orchestration.md` §1，有快照先走 `adapters/triage-refresh.md`。契约见 `data-requirements.md`、`markets/{cn,hk,us}/requirements.md`、`../invest-shared/data-bundle.md`、`../invest-shared/scripts/validate_bundle.py`。
2. **六计算器（禁手抄）**：`python3 scripts/run_3r_check.py <bundle.json>`（串跑 `scripts/validate_market.py`、`scripts/consistency.py`、`scripts/pricing_power.py`、`scripts/gold_content.py`、`scripts/shareholder_return.py`、`scripts/roiic.py`、`scripts/pe_percentile.py` 与康姆斯 15×）。按需补跑 `scripts/capital_allocation.py`、`scripts/market_position.py`（内置 `scripts/data/restated.json`）、`scripts/buyback_percentile.py`、`scripts/annual_cf_extract.py`、`scripts/annual_series_extract.py`。
3. **主线估值**：常态跑 `scripts/dcf_scenario.py`、`scripts/implied_growth_revalue.py` 与 `scripts/combs_fcf_screen.py`；重资产/周期/公用/烟蒂触发 `adapters/heavy-asset-g3.md`（`scripts/g3_valuation.py`）。真源在同级 `../valuation/scripts/`。
4. **L1 原文与电话会**：用 `scripts/filings_grep.py`、`scripts/txt_table_windows.py` 核近 2–4 期年报/纪要（港股用繁体词族见 `references/hk-market-field-map.md`，美股见 `references/us-market-field-map.md`；核提价/ASP、未来 2–3 年 CapEx 指引——**未查纪要禁拍脑袋写悲观情景**、战略兑现、分红回购与 SBC；美港 10-K 零认错词不作否决）。
5. **排雷联动与定级**：净现比持续 `<0.7`、应收/商誉异常联动 `../risk-scan/SKILL.md`；汇总 2×2 总表、定级、买入区间与卖出三线。
6. **成文、验收与归档**：按需出图（`templates/charts/README.md`、`templates/charts/build_pe_series.py`、`templates/charts/render_charts.py`），跑 `python3 scripts/check_paths.py --all-docs`（`MISS=0`）与 `python3 scripts/lint_report.py --md <report.md> --mode local`（交付 HTML 加 `--html`），再按 `references/local-orchestration.md` §4 用 `scripts/snapshot_3r.py` 归档。

## 三、3R 十项核心清单（一票否决制）

| 项 | 模块 | 核心判据与硬门槛 | 固化脚本 / 门禁 |
|---|---|---|---|
| **M0** | 能力圈 | 一句话说清卖什么/怎么收费/赚哪段差价；押单一宏观商品/补贴且无定价保护即退出 | **一票否决（Too Hard）** |
| **B1** | 需求与抹掉测试 | 10 年无结构性衰败；**客户侧抹掉测试**：明天抹掉它，需求仍在且客户能否无痛无缝补位 | `consistency.py` / **无缝补位 = ❌** |
| **B2** | 战史与鱼塘 | **进攻者侧等额资金绝望测试**（钱买不到的死结）+ 四形态至少一真 + 双向战史与侵略者经济账 + 鱼塘 4 指标（`references/competitive-history-research.md`） | `market_position.py` |
| **B3** | **提价权压测** | 正向/结构提价、毛销差（US 用 SG&A）、压货、剪刀差与压力年抗跌 → `A/B/C 级` 或行业豁免（`references/pricing-power-crisis-test.md`） | **`pricing_power.py` + `Q1`** |
| **B4** | FCF 转化 | 10 年 `OCF/归母 ≥ 0.8` 且 `CapEx/净利 ≤ 50%`（港股两行合计）；持续 `<0.7` 去排雷；最新期现重资本/FCF 拐点评 ⚠️ 并审慎定级「合格」 | `gold_content.py` |
| **B5** | 资本复利 | 10 年 ROIC 与双口径 ROE `>15%`；`ROIIC` 形态判档（波 `>±30%` 传 `--np-file`）；拆利润率 vs 周转率 | `roiic.py` + `gold_content.py` |
| **B6** | 侵蚀因子 | 2–3 股最致命结构力量，每条绑季度指标与 `H1–H5` 阈值 | 直连 `Q3` |
| **P1** | **10 年资本总账** | FCF 五分账（再投 / 并购商誉与含商誉 ROIC / CFF 实付分红 / 真注销回购、SBC 与买点分位 / 举债撑回购）+ **留存 $1 ≥ $1 市值** + MOIC；**禁单季替十年** | `capital_allocation.py` `gold_content.py` `shareholder_return.py` `buyback_percentile.py` + **`Q2`** |
| **P2** | **诚信与一致** | 小股东保护（掏空/跨界/低位圈钱）、SBC 占比与激励锚点、3–5 年战略兑现（`references/strategy-drift-research.md`）；收口两问：私有化会干吗？能睡 5 年吗？ | `filings_grep.py` / **掏空实锤 = ❌** |
| **V1** | **Right Price** | 常态化扣非/扣 SBC 基数；R1 税后超额净现金加回（利息去重）；保守三情景 DCF（`r ≥ 10Y国债+溢价`）+ Reverse DCF 隐含 10Y g + 康姆斯 15× 校验（超出写护城河溢价）+ 10Y PE 分位（`>70%` 收紧、`>90%` 禁买） | `dcf_scenario.py` `implied_growth_revalue.py` `pe_percentile.py` `combs_fcf_screen.py` + **`V1`** |

- **四档定级**：**优秀**（B1–B5 无 ❌、最多单一可控 ⚠️ + People 无红旗，`high` 折扣 20%/30%）｜**合格**（B1–B3 稳固无 ❌，`normal` 折扣 30%/35%）｜**观察**（独占存疑或配置转坏未实锤）｜**剔除**（M0/B1/P2 否决）。
- **反后视镜降档（≥2/3 项必降「观察」，B1–B3 禁全绿）**：① 近 3 年营收增速连降且最新完整财年物理量停滞/转负；② 核心市场遇管制且存货高企（轻资产/AI 可将大额算力预付款视同资金锁定提示）；③ 强依赖 2G/大 B 预算、应收/净占款扩大且毛销差较峰值回落 `≥4pp`。
- **商业模式盲测降档**：① 单品脉冲/一次性治愈且专利 `<5` 年 → 禁评「优秀/合格」；② 按人头工时/年度比稿且无高转换成本的企服 → 封顶「观察」。
- **卖出三线**：① **红线价**（触 `H1–H5` 或回报 `<` 宽基 6–8%）② **逻辑坏**（壁垒/提价破产）③ **极端高估**（3 年 IRR 换仓线含 1.35×/1.25× 保护下限 vs 50PE/1.5×V3 泡沫线取低轨）。

## 四、行业与场景触发插件（`adapters/`）

| 触发场景 | 插件 | 核心覆写 |
|---|---|---|
| 重资产 / 周期 / 资产底座 | `adapters/heavy-asset-g3.md` | 跑 `scripts/g3_valuation.py`（AV+EPV+NFA+GV），与 DCF 取低值 |
| 2G/2B 招投标 / 集采 / 定点制 | `adapters/bidding-2g2b.md` | 替代 B3：三问四形态四姿势与联动阈值 |
| 水电 / 公用事业 / 政府核价 | `adapters/regulated-utility.md` | 标「管制核价/行业豁免」，看单位价/注资史与 `r=9%` |
| 深度破净 / 净现金烟蒂股 | `adapters/cigar-butt.md` | 放宽护城河至不毁值底线，People 仍一票否决 |
| 外部 write-up 线索初筛 | `adapters/quick-screen.md` | 5–8 分钟/篇：Too Hard → 五问 → `Yes/No/Too Hard` |
| 已有快照跨季度增量更新 | `adapters/triage-refresh.md` | 跑 `scripts/triage.py` 分诊 `FAST/INCREMENT/REVERDICT/FULL` |

## 五、叙事骨架、排版与快路径（坑点 11–41 见 `references/pitfalls-full.md`）

- **语序与骨架（`Business > People > Price`）**：眉标必填 `as_of`、`data_through`（含财年口径）、`PE口径`、汇率基准；开篇直接一句定级 + **2×2 总表**（`维度（存在性/独占与提价/含金量与回报/Right People）｜核心判语｜等级（✅/⚠️/❌）｜关键数字证据｜证伪条件与时点`）+ 一行价格锚（显式写「买入区间」），不设「第零部分」。章节号只用 `1 / 2 / 3 / 4`（禁「树干一」）：`1. Right Business（~60%）` → `2. Right People（~20%）` → `3. Right Price（≤10%，显式写「买入区间」与卖出三线，推导全入附录）` → `4. 边界：H1–H5 证伪表`（固定列 `条款 | 监控指标 | 数字阈值 | 验证时点 | 触发动作`，`≥3` 条量化+时点）→ `## 附录：估值计算与复核留痕`（估值脚本留痕、敏感性矩阵、全篇一手证据定位表、缺失与勘误）。
- **硬格式与排版**：十年序列最新年在左、空值写 `—`/`N/A`（禁 0 冒充）；正文用 🟢L1/🟡L2/🔴L3 或 `[1]`，**`## 附录` 之前严禁 `*.txt/*.htm/*.pdf`、`L10+`/`第N行` 或 `[call ...]`**（`S4` 阻断）；有原件 TXT 时必抽核关键数字并在附录留行号锚点，凡联网引用外部事实/数据必附可点击 URL 与精确原文日期（严禁跨年串拼）；禁流程自白、自改口水话与本机绝对路径；仅 `**判断：**` 加粗、节间不画 `---`、每段 2–3 句（≤150 字）留空行；必过 `scripts/lint_report.py`（`T2–T3`/`S1–S5`/`V1`/`Q1–Q3`/`W1`）。
- **图表与交付真源**：5 图固定锚点 `chart_roe/gm/cash/capex/pe.png`（PE 图禁绝对股价线；色板仅用 `blue #1c4e8a`/`amber #b8860b`/`red #c0392b`/`ink #15181d`/`muted #6b6f76`/`gray #9aa0a8`/`line #e5e1d8`）。Markdown + `charts.json`/PNG 为计算、验收与归档真源；按需交付 HTML 由 Agent 按自身**审美**自由生成（字号 `≥16px`、`color-scheme: light dark` 高对比，跑 `lint_report.py --html` 自检）。
- **预编译快路径**：`../invest-shared/scripts/compile_dossier.py` → `scripts/compile_ring.py`（产 `brief_3r.md` + `precalc_3r.json`）→ 模型 0–1 轮输出 `<!-- BLOCK -->` 与 `valuation_params` → `../invest-shared/scripts/hydrate_report.py --ring 3r` 调 `scripts/hydrate_ring.py` 进程内实跑估值、回填与门禁验收。
