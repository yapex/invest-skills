---
name: 3r-framework
version: 3.4.0
license: MIT
description: >
  巴菲特 3R 投资判断清单 v3.0（Right Business × Right People × Right Price）。
  触发词：「3R分析」「值得投吗」「是不是好公司」「研究一下XX」「护城河分析」「3R」「买入区间」。
---

# 巴菲特 3R 投资清单（v3.0 十项核心骨架）

> 3R 不是卖方深度报告模板，而是**长期重仓前的三道一票否决门**：用最少最硬的十年序列判据回答「是不是好生意、谁在管理、值什么价格」，产出**定级 + 双档买入线（合理建仓线（底仓）+ 重仓击球区（加仓））+ 卖出三线 + H1–H5 证伪表**。

**核心原则**：① **观察窗 5–10 年**（判据用 **10 年 FY 序列**，不足 10 年标样本量警告）② **一票否决制**（`M0`/`B1`/`P2` 关键门不过直接出局，不做加权总分）③ **闭环铁律**（计算器定量 + L1 原文核对 + 报告实质门验收）④ **主干极简、特例插件化**（常规好公司走主线，行业/场景变体按触发加载 `adapters/*.md`）。

**文档地图**：契约 `data-requirements.md`｜分市场 `markets/cn/requirements.md` · `markets/hk/requirements.md` · `markets/us/requirements.md` · `scripts/market_specs.py`｜共享基座 `../invest-shared/data-bundle.md` · `../invest-shared/scripts/validate_bundle.py`｜通用手册 `references/competitive-history-research.md` · `references/pricing-power-crisis-test.md` · `references/strategy-drift-research.md` · `references/report-narrative.md` · `references/pitfalls-full.md` · `references/local-orchestration.md` · `references/japan-market-data.md` · `references/hk-market-field-map.md` · `references/us-market-field-map.md`｜触发插件 `adapters/heavy-asset-g3.md` · `adapters/bidding-2g2b.md` · `adapters/regulated-utility.md` · `adapters/cigar-butt.md` · `adapters/quick-screen.md` · `adapters/triage-refresh.md`｜图表与巡检 `templates/charts/README.md` · `templates/charts/render_charts.py` · `scripts/check_paths.py`。

---

## 一、触发条件与时间尺度

- **触发**：「3R分析 / 值得投吗 / 是不是好公司 / 研究一下XX / 护城河分析 / 买入区间」→ 启动本流程（纯单期财报走 `../earnings-teardown/SKILL.md`；纯财务排雷走 `../risk-scan/SKILL.md`）。
- **时间尺度**：① 判据输入 = **10 年 FY 序列**，禁止拿单季数字替代 10 年判语；② 最新中报/季报累计期置同一十年序列最左首列，仅验「趋势是否延续」与触发 `H1–H5` 证伪；③ 不强制设「第零部分」套壳，直接从主结论与 2×2 总表开篇。

---

## 二、执行流程（6 步）

1. **Step 1 标的确立与旧档查库**：规范码 `sh600519`/`hk00700`/`usAAPL`（日股见 `references/japan-market-data.md`）。本机查旧档与台账见 `references/local-orchestration.md` §1；已有快照需增量更新时先走 `adapters/triage-refresh.md`。
2. **Step 2 契约预检与六计算器**（禁止手抄替代）：
   ```bash
   python3 scripts/run_3r_check.py <bundle.json>   # 先 validate_market.py，再跑 6 个核心计算器
   ```
   依次运行 `scripts/consistency.py`（十年营收/净利一致性）、`scripts/pricing_power.py`（**B3 提价权量化检验**）、`scripts/gold_content.py`（含金量与留存 $1）、`scripts/shareholder_return.py`（融资与摊薄）、`scripts/roiic.py`（ROIIC 记分卡 v2）与 `scripts/pe_percentile.py`（10 年 PE 分位）。按需补充：`scripts/capital_allocation.py`（P1 十年五方向资本配置与含商誉并购 ROIC 总账）、`scripts/market_position.py`（鱼塘双份额，内置 `scripts/data/restated.json`）、`scripts/buyback_percentile.py`（回购买点分位）、`scripts/annual_cf_extract.py`（A 股原文 CF）或 `scripts/annual_series_extract.py`（港股 CapEx 两行合计）。
3. **Step 3 主线估值与温度计**：常态主线跑 `scripts/dcf_scenario.py`（三情景 DCF）与 `scripts/implied_growth_revalue.py`（Reverse DCF 反推现价隐含 10 年 `g`），重资产/周期/公用事业/烟蒂标的再触发 `adapters/heavy-asset-g3.md`（`scripts/g3_valuation.py`）。注：这 4 个估值脚本的唯一真源已迁至 `../valuation/scripts/`，本目录 `scripts/` 下保留透明薄代理以兼容历史命令与测试。
4. **Step 4 L1 原文与电话会核实**：用 `scripts/filings_grep.py` 与 `scripts/txt_table_windows.py` 核对近 2–4 期年报/电话会：提价纪录与 ASP 量价（对照 `pricing_power.py`）、未来 2–3 年 CapEx 指引（**没查纪要禁拍脑袋写悲观情景**）、3–5 年战略承诺兑现度（`references/strategy-drift-research.md`）、分红回购与 SBC。注：美港股 10-K 受法务审稿约束极少写「错误/遗憾」，错认词族仅作可选参考，不作否决依据。
5. **Step 5 排雷联动与定级确认**：若净现比持续 `<0.7`、应收异常或商誉高企，调用 `../risk-scan/SKILL.md` 排雷核查；汇总形成 2×2 总表、定级、理想买入区间与卖出三线。
6. **Step 6 成文、实质验收与归档**：生成图表（`templates/charts/build_pe_series.py` + `templates/charts/render_charts.py`），跑 `python3 scripts/check_paths.py --all-docs`（`MISS=0`）与 `python3 scripts/lint_report.py --md <report.md> --mode local`（过 `T2–T3` / `S1–S5` / `V1` / `Q1–Q3` 全部阻断门与 `W1` 术语首现非阻断告警；若交付 HTML 可追跑 `--html <report.html>` 自检 `W1-HTML`），最后按 `references/local-orchestration.md` §4 用 `scripts/snapshot_3r.py` 沉淀快照。

---

## 三、3R 十项核心清单（一票否决制）

| 序号 | 模块 | 核心判据与硬门槛 | 固化脚本 / 否决门 |
|---|---|---|---|
| **M0** | 能力圈与赚钱机制门 | 一句话说清「向谁卖什么、怎么收费、赚哪段差价」；核心利润依赖单一宏观商品/汇率/补贴且无成本定价保护 | **一票否决（Too Hard 退出）** |
| **B1** | 需求长青与抹掉测试 | 10 年营收无无故崩盘且无技术/人口/政策结构性衰败；**客户侧抹掉测试**：明天从行业抹掉它，需求是否仍在、客户能否毫无痛感被竞争对手无缝补位 | `consistency.py` / **可无缝补位 = ❌** |
| **B2** | 护城河战史与鱼塘份额 | **进攻者侧等额资金绝望测试**（给同样多的钱复刻类似服务，最绝望的「钱买不到」卡点在哪）+ 护城河四形态至少一真（品牌/转换成本/网络效应/资源规模3判据）+ 双向战史（侵略者经济账互证）+ 鱼塘 10 年利润份额与头号竞品 4 指标并排（`references/competitive-history-research.md`） | `market_position.py` |
| **B3** | **提价权危机压力测试** | 正向（高毛利稳态+L1提价纪录+量不崩）与隐性/结构提价（抽佣随 GMV/新品升级）并核；**毛销差**（US 用 SG&A）、应收/预收压货、成本剪刀差、低谷抗跌排伪 → 输出 `A/B/C 级` 或行业豁免（`references/pricing-power-crisis-test.md`） | **`pricing_power.py` + `Q1` 门** |
| **B4** | 自由现金流转化与消耗 | 10 年 `OCF/归母净利 ≥ 0.8` 且 `CapEx/净利 ≤ 50%`（区分维持性 vs 扩张性，港股按现金两行合计）；持续 `<0.7` 踢去 `../risk-scan/SKILL.md`；特殊金融/平台并列替代现金流指标 | `gold_content.py` |
| **B5** | 资本复利引擎（ROIC/ROIIC） | 10 年无杠杆 ROIC 与 ROE（拆杠杆/回购缩表双口径）>15%；增量 `ROIIC` 形态判档（`ΔE/ΔIC` 波动 `>±30%` 用 `--np-file` 清噪）；从「利润率 vs 周转率」归因「人无我有」还是「效率领先」 | `roiic.py` + `gold_content.py` |
| **B6** | 护城河侵蚀因子 | 列出最可能杀死或啃食壁垒的 2–3 股结构力量，每条直接绑定可观测季度指标与文末 `H1–H5` 阈值 | 直连 `Q3` 证伪门 |
| **P1** | **10 年资本配置总账** | FCF 五分账（主业再投 / 并购与商誉减值及含商誉 ROIC 追踪 / CFF 实付分红，禁 DPS×股本倒推 / 真注销回购、十年总股本缩减、SBC 占比与买点分位 / 增发发债与是否举债撑回购判定）+ **留存 $1 创造 ≥ $1 市值**（含 PE 诚实性注）+ 股东总账 MOIC；**严禁拿单季切片替代十年总账** | `capital_allocation.py` `gold_content.py` `shareholder_return.py` `buyback_percentile.py` + **`Q2` 门** |
| **P2** | **诚信与利益一致三红线** | ① **小股东保护**（关联输送/资金占用/高溢价跨界/低位圈钱）；② **SBC 与激励**（SBC 占真实利润比、行权锚定 ROIC）；③ **3–5 年战略承诺兑现度**（`references/strategy-drift-research.md`）。收口两问：私有化会这么干吗？能安心睡 5 年吗？ | `filings_grep.py` / **掏空实锤 = ❌** |
| **V1** | **Right Price（主线估值）** | 常态化扣非/扣 SBC 盈利基数；富现金公司启用 R1 税后超额净现金加回（含利息去重）；保守三情景 DCF（`r ≥ 10Y国债+溢价`，悲观绑电话会指引）；**Reverse DCF 反推现价隐含 10 年 g**；并列输出康姆斯 15× 周期归一化经营 FCF 校验线（DCF 建仓线超出时须写明护城河溢价理由）；10 年 PE 分位（>70% 收紧、>90% 禁买）→ 输出双档买入线（**合理建仓线（底仓）+ 重仓击球区（加仓）**）与卖出三线 | `dcf_scenario.py` `implied_growth_revalue.py` `pe_percentile.py` `combs_fcf_screen.py` + **`V1` 门** |

- **2×2 落格总表（开篇必呈）**：`维度（存在性 / 独占与提价 / 含金量与回报 / Right People）｜核心判语｜等级（✅/⚠️/❌）｜最关键数字证据｜证伪条件与时点`。
- **四档定级**：**优秀**（B1–B5 无 ❌、最多单一可控 ⚠️ + People 无红旗，`certainty=high` 双档折扣 20%/30%）｜**合格**（B1–B3 稳固、无 ❌，`certainty=normal` 双档折扣 30%/35%）｜**观察**（独占性存疑或配置变坏未实锤）｜**剔除**（M0/B1/P2 任一一票否决）。
  - **反后视镜降档闸门（边际恶化 × 外生约束 × 营运资金）**：即使历史 10 年 ROIC/ROE/FCF 亮眼，只要当期**同时触发 ≥ 2 项**下列边际转弱前兆，首期（`T0`）**禁止直接评为「优秀」**（`B1/B2/B3` 不得全绿 `✅`），必须先定级为 **「观察」** 并将对应阈值写入未来 1–2 年证伪追踪：① **增速与量双重换挡**：近 3 年营收增速连续下行且最新完整财年物理出货量/核心量指标停滞或转负；② **外生准入/供应链硬约束**：核心市场遭遇实体清单、贸易管制或监管准入限制，且伴随存货明显高于历史常态（周转率显著下滑）；③ **下游付费与营运资本背离**：强依赖政府或大 B 端财政预算、应收占营收高企或上下游净资金占用扩大，且毛销差较历史峰值回落 ≥ 4pp。
  - **商业模式盲测降档硬规则**：① **单品脉冲与专利悬崖排伪**（核心利润来自一次性治愈疗程或单一买断大单品且存量渗透见顶、主力专利剩余保护期短于 5 年时禁评「优秀/合格」）；② **人力外包与年度比稿限档**（按人头工时计费或年度比稿续约、缺乏高转换成本锁客能力的企业服务业务最高评「观察」并强制收紧折扣）。
- **卖出三线**：① **红线价**（触发 `H1–H5` 证伪或回报跌破宽基 6–8%）② **逻辑坏**（壁垒/提价机制破产）③ **极端高估**（双轨：总股东回报 3 年 IRR 换仓线含 1.35×/1.25× 持有保护下限，或动态 50PE/1.5×V3 泡沫线取低轨）与更优替代。

---

## 四、行业与场景触发插件（`adapters/`）

| 触发场景 | 加载插件 | 核心覆写内容 |
|---|---|---|
| 重资产 / 周期 / 资产底座核对 | `adapters/heavy-asset-g3.md` | 触发 `scripts/g3_valuation.py`（AV+EPV+NFA+GV）作防守底座，重资产与 DCF 取低值 |
| 2G/2B 招投标 / 集采 / 定点制 | `adapters/bidding-2g2b.md` | 替代常规 `B3`：三问识别器 → 四形态 → 四姿势判据与联动阈值 |
| 水电 / 公用事业 / 政府核价 | `adapters/regulated-utility.md` | 显式标「管制核价/行业豁免」，改用单位价/量价/注资史与 `r=9%` 对照 |
| 深度破净 / 清算净现金烟蒂股 | `adapters/cigar-butt.md` | 放宽护城河至「不毁值底线」，**Right People 仍一票否决**，联动清算底座 |
| 外部 write-up 线索初筛 | `adapters/quick-screen.md` | 5–8 分钟/篇：Too Hard 门 → 投资人五问 → `Yes/No/Too Hard` |
| 已有快照跨季度增量更新 | `adapters/triage-refresh.md` | 跑 `scripts/triage.py` 分诊 `FAST/INCREMENT/REVERDICT/FULL` 刷新 |

---

## 五、输出铁律与坑点索引

1. **语序、素净排版与归因纪律**：正文按 **Business > People > Price**（价格占正文 ≤10%，推导细节入附录）；十年序列**最新年在左**；仅 `**判断：**` 加粗、节间不画 `---`；非人民币一律写 `USD/HKD/JPY`；所有英文缩写/内部编号首现必附中文全称与简明释义；竞品对照严防数据易得性偏差（纳全球透明上市龙头与综合体 L1+定性互证）、披露黑箱下禁打包单因归因且严格隔离 L1 实锤与 L3 推论（`references/report-narrative.md`、`../invest-shared/attribution-protocol.md`）。
2. **信源与图表**：🟢 L1 原文（`line` 行号 / `section` 段落）｜🟡 L2 结构化/电话会｜🔴 L3 禁判财务，正文保持叙事流畅，全部文件名与行号定位集中放文末附录；5 张固定图 `chart_roe.png` / `chart_gm.png` / `chart_cash.png` / `chart_capex.png` / `chart_pe.png`。
3. **文末证伪表与防踩**：文末固定列 `条款 \| 监控指标 \| 数字阈值 \| 验证时点 \| 触发动作`（至少 `H1–H3`）；完整 11–41 坑点索引见 `references/pitfalls-full.md`。

---

## 六、预编译快路径（Compiled Fast-Path）

支持「编译 → 单轮研判 → 本地水合计算与验收」加速模式（门禁规则与标准流程 100% 等价，禁任何放宽）：
1. **预编译简报**：外部编排器调用 `../invest-shared/scripts/compile_dossier.py` 调度本技能 `scripts/compile_ring.py`，完成原件索引、全套 `run_3r_check.py` 10 年定量计算与异常锚点提取，生成紧凑上下文 `brief_3r.md` 与指标底稿 `precalc_3r.json`。
2. **结构化研判（0–1 轮）**：大模型基于预编译简报一次输出 `<!-- BLOCK: ... -->` 分段判断及 `valuation_params` JSON 参数块（正文中以 `{{dcf.*}}` 占位），若遇未覆盖关键细节可先输出 `need_evidence` JSON 触发一次本地补抽。
3. **声明式估值水合与硬门校验**：`../invest-shared/scripts/hydrate_report.py --ring 3r` 调用 `scripts/hydrate_ring.py` 在进程内实跑 `dcf_scenario.analyze(...)` 与 `implied_growth_revalue` 回填准确估值区间、`W1` 首现中文释义自动兜底及数值防篡改审计（`audit_numeric_grounding`），最后执行 `scripts/lint_report.py --mode local` 确保 `0 FAIL / 0 WARN`。
