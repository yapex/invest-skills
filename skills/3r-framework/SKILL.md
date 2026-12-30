---
name: 3r-framework
version: 3.5.1
license: MIT
description: >
  巴菲特 3R 投资判断清单 v3.0（Right Business × Right People × Right Price）。
  触发词：「3R分析」「值得投吗」「是不是好公司」「研究一下XX」「护城河分析」「3R」「买入区间」。
---

# 巴菲特 3R 投资清单（v3.0 十项核心骨架）

> 3R 是长期重仓前的三道一票否决门：用十年序列回答「是不是好生意、谁在管理、值什么价格」，产出**定级 + 双档买入线（合理建仓线 / 重仓击球区）+ 卖出三线 + H1–H5 证伪表**。

**核心原则**：① 判据用 **10 年 FY 序列**（不足标样本量警告；最新中报/季报置最左首列，仅验趋势与证伪，禁替 10 年判语）② **一票否决制**（`M0`/`B1`/`P2` 不过即出局，不做加权总分）③ 计算器定量 + L1 原文 + 报告门禁闭环 ④ 主干极简，变体走 `adapters/`；开工并行加载 `../invest-shared/analysis-principles/SKILL.md` 与 `../invest-shared/attribution-protocol.md`。

**文档地图**：契约 `data-requirements.md` · `markets/{cn,hk,us}/requirements.md` · `scripts/market_specs.py`｜共享 `../invest-shared/data-bundle.md` · `../invest-shared/scripts/validate_bundle.py`｜专文 `references/competitive-history-research.md` · `references/pricing-power-crisis-test.md` · `references/strategy-drift-research.md` · `references/report-narrative.md` · `references/pitfalls-full.md` · `references/local-orchestration.md` · `references/hk-market-field-map.md` · `references/us-market-field-map.md` · `references/japan-market-data.md`｜插件 `adapters/`（见 §四）｜图表与巡检 `templates/charts/README.md` · `templates/charts/render_charts.py` · `scripts/check_paths.py`。

## 一、触发与分工

「3R分析 / 值得投吗 / 是不是好公司 / 研究一下XX / 护城河分析 / 买入区间」启动本流程；单期财报走 `../earnings-teardown/SKILL.md`，财务排雷走 `../risk-scan/SKILL.md`。直接从主结论与 2×2 总表开篇，不设「第零部分」套壳。

## 二、执行流程（6 步）

1. **标的与查库**：规范码 `sh600519`/`hk00700`/`usAAPL`（日股见 `references/japan-market-data.md`）；查旧档见 `references/local-orchestration.md` §1，有快照先走 `adapters/triage-refresh.md`。
2. **契约预检与六计算器**（禁手抄）：`python3 scripts/run_3r_check.py <bundle.json>`（先调 `scripts/validate_market.py`，再串跑 `scripts/consistency.py`、`scripts/pricing_power.py`、`scripts/gold_content.py`、`scripts/shareholder_return.py`、`scripts/roiic.py`、`scripts/pe_percentile.py`，末附康姆斯 15× 校验）。按需补跑 `scripts/capital_allocation.py`、`scripts/market_position.py`（内置 `scripts/data/restated.json`；单包缺同行数据包时改用公开 L1 财报手核并注结构差异）、`scripts/buyback_percentile.py`、`scripts/annual_cf_extract.py` 或 `scripts/annual_series_extract.py`。
3. **主线估值**：常态主线跑 `scripts/dcf_scenario.py` 与 `scripts/implied_growth_revalue.py`（及 `scripts/combs_fcf_screen.py`）；重资产/周期/公用事业/烟蒂触发 `adapters/heavy-asset-g3.md`（`scripts/g3_valuation.py`）。以上估值脚本真源在同级 `../valuation/scripts/`，本目录保留薄代理。
4. **L1 原文与电话会**：用 `scripts/filings_grep.py`、`scripts/txt_table_windows.py` 核近 2–4 期年报/电话会（港股用繁体词族，见 `references/hk-market-field-map.md`；核提价与 ASP、未来 2–3 年 CapEx 指引——**未查纪要禁拍脑袋写悲观情景**、战略承诺兑现、分红回购与 SBC）；美港股 10-K 极少写错认词族，不作否决依据。
5. **排雷联动与定级**：净现比持续 `<0.7`、应收或商誉异常联动 `../risk-scan/SKILL.md`；汇总 2×2 总表、定级、买入区间与卖出三线。
6. **成文、验收与归档**：按需出图（`templates/charts/build_pe_series.py` + `templates/charts/render_charts.py`），跑 `python3 scripts/check_paths.py --all-docs`（`MISS=0`）与 `python3 scripts/lint_report.py --md <report.md> --mode local`（交付 HTML 加 `--html` 查 `W1-HTML`），再按 `references/local-orchestration.md` §4 用 `scripts/snapshot_3r.py` 沉淀快照。

## 三、3R 十项核心清单（一票否决制）

| 序号 | 模块 | 核心判据与硬门槛 | 固化脚本 / 门禁 |
|---|---|---|---|
| **M0** | 能力圈门 | 一句话说清卖什么、怎么收费、赚哪段差价；依赖单一宏观商品/补贴且无定价保护即退出 | **一票否决（Too Hard）** |
| **B1** | 需求长青与抹掉测试 | 10 年营收无结构性衰败；**客户侧抹掉测试**：明天抹掉它，需求是否仍在、客户能否无痛被无缝补位 | `consistency.py` / **无缝补位 = ❌** |
| **B2** | 护城河战史与鱼塘 | **进攻者侧等额资金绝望测试**（钱买不到的死结）+ 四形态至少一真 + 双向战史与侵略者经济账 + 鱼塘双份额与头号竞品 4 指标（`references/competitive-history-research.md`） | `market_position.py` |
| **B3** | **提价权压力测试** | 正向/隐性结构提价、毛销差（US 用 SG&A）、压货、成本剪刀差与压力年抗跌 → `A/B/C 级` 或行业豁免（`references/pricing-power-crisis-test.md`） | **`pricing_power.py` + `Q1`** |
| **B4** | 自由现金流转化 | 10 年 `OCF/归母净利 ≥ 0.8` 且 `CapEx/净利 ≤ 50%`（港股现金两行合计）；持续 `<0.7` 踢去排雷；十年达标但最新期现重资本/FCF 拐点时评 ⚠️ 并审慎定级「合格」 | `gold_content.py` |
| **B5** | 资本复利引擎 | 10 年 ROIC 与双口径 ROE `>15%`；`ROIIC` 形态判档（波动 `>±30%` 传 `--np-file` 清噪）；拆利润率 vs 周转率归因 | `roiic.py` + `gold_content.py` |
| **B6** | 护城河侵蚀因子 | 列出 2–3 股最致命结构力量，每条绑季度指标与 `H1–H5` 阈值 | 直连 `Q3` |
| **P1** | **10 年资本配置总账** | FCF 五分账（再投 / 并购商誉与含商誉 ROIC / CFF 实付分红 / 真注销回购、股本缩减、SBC 与买点分位 / 举债撑回购判定）+ **留存 $1 ≥ $1 市值** + 股东总账 MOIC；**禁单季切片替十年总账** | `capital_allocation.py` `gold_content.py` `shareholder_return.py` `buyback_percentile.py` + **`Q2`** |
| **P2** | **诚信与利益一致** | 小股东保护（掏空/跨界/低位圈钱）、SBC 占真实利润比与激励锚点、3–5 年战略承诺兑现（`references/strategy-drift-research.md`）；收口两问：私有化会干吗？能睡 5 年吗？ | `filings_grep.py` / **掏空实锤 = ❌** |
| **V1** | **Right Price** | 常态化扣非/扣 SBC 基数；R1 税后超额净现金加回（利息去重）；保守三情景 DCF（`r ≥ 10Y国债+溢价`）+ Reverse DCF 隐含 10 年 g + 康姆斯 15× 校验（超出须写护城河溢价理由）+ 10 年 PE 分位（`>70%` 收紧、`>90%` 禁买） | `dcf_scenario.py` `implied_growth_revalue.py` `pe_percentile.py` `combs_fcf_screen.py` + **`V1`** |

- **2×2 总表与四档定级**：开篇表列 `维度（存在性/独占与提价/含金量与回报/Right People）｜核心判语｜等级（✅/⚠️/❌）｜关键数字证据｜证伪条件与时点`。定级：**优秀**（B1–B5 无 ❌、最多单一可控 ⚠️ + People 无红旗，`high` 折扣 20%/30%）｜**合格**（B1–B3 稳固无 ❌，`normal` 折扣 30%/35%）｜**观察**（独占存疑或配置转坏未实锤）｜**剔除**（M0/B1/P2 否决）。
- **反后视镜降档闸门（≥2/3 项必降「观察」）**：首期 `T0` 即使历史指标亮眼，若同时命中 ≥2 项禁评「优秀」（B1–B3 禁全绿）：① 近 3 年营收增速连降且最新完整财年物理量停滞或转负；② 核心市场遇管制/清单且存货明显高企（周转显著下滑；轻资产/AI 平台可将大额算力预付款视同存货资金锁定风险提示）；③ 强依赖政府/大 B 预算、应收高企或净占款扩大且毛销差较峰值回落 `≥4pp`。
- **商业模式盲测降档**：① 单品脉冲/一次性治愈疗程且渗透见顶、主力专利剩余 `<5` 年 → 禁评「优秀/合格」；② 按人头工时或年度比稿、缺乏高转换成本的企服 → 最高评「观察」并收紧折扣。
- **卖出三线**：① **红线价**（触发 `H1–H5` 或回报低于宽基 6–8%）② **逻辑坏**（壁垒/提价破产）③ **极端高估**（3 年 IRR 换仓线含 1.35×/1.25× 保护下限 vs 50PE/1.5×V3 泡沫线取低轨）及更优替代。

## 四、行业与场景触发插件（`adapters/`）

| 触发场景 | 加载插件 | 核心覆写 |
|---|---|---|
| 重资产 / 周期 / 资产底座 | `adapters/heavy-asset-g3.md` | 跑 `scripts/g3_valuation.py`（AV+EPV+NFA+GV），与 DCF 取低值 |
| 2G/2B 招投标 / 集采 / 定点制 | `adapters/bidding-2g2b.md` | 替代常规 B3：三问四形态四姿势与联动阈值 |
| 水电 / 公用事业 / 政府核价 | `adapters/regulated-utility.md` | 标「管制核价/行业豁免」，看单位价/量价/注资史与 `r=9%` |
| 深度破净 / 净现金烟蒂股 | `adapters/cigar-butt.md` | 放宽护城河至不毁值底线，People 仍一票否决 |
| 外部 write-up 线索初筛 | `adapters/quick-screen.md` | 5–8 分钟/篇：Too Hard → 五问 → `Yes/No/Too Hard` |
| 已有快照跨季度增量更新 | `adapters/triage-refresh.md` | 跑 `scripts/triage.py` 分诊 `FAST/INCREMENT/REVERDICT/FULL` |

## 五、输出铁律与快路径

- **叙事与交付**：语序 `Business > People > Price`（价格 ≤10%，推导入附录），十年序列最新年在左，素净排版与 5 图锚点（`chart_roe/gm/cash/capex/pe.png`），文件与行号集中文末附录，文末必附 `H1–H5` 证伪表；细则见 `references/report-narrative.md`，11–41 坑点见 `references/pitfalls-full.md`。
- **预编译快路径**：`../invest-shared/scripts/compile_dossier.py` 调度 `scripts/compile_ring.py` 产 `brief_3r.md` + `precalc_3r.json`；模型 0–1 轮输出 `<!-- BLOCK -->` 与 `valuation_params`（`{{dcf.*}}` 占位，缺证据可走 `need_evidence`）；`../invest-shared/scripts/hydrate_report.py --ring 3r` 调度 `scripts/hydrate_ring.py` 进程内实跑估值、回填与审计，再过 `scripts/lint_report.py --mode local`（门禁零放宽）。
