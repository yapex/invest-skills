# 3r-framework 更新日志

- **v3.0.0** (2026-12-09)：**v3.0 十项核心重构与提价权闭环**：① 三市场需求单升格毛利/成本、销售(或美股 SG&A)、应收、合同负债为 `degraded` 必填，新增 `scripts/pricing_power.py` 并接入 `run_3r_check.py`（5→6 计算器）② 重构 `SKILL.md` 为 `M0 + B1–B6 + P1–P2 + V1` 十项极简骨架（242→100 余行），合并重复项，降级错认词族机械 grep ③ 行业/场景变体抽离为 `adapters/` 6 个触发式插件（G3 降级为重资产/烟蒂触发插件，主线聚焦 DCF + Reverse DCF + PE 分位），合并 `layout-spec.md` 入 `report-narrative.md`，7 份历史文档归档至 `references/archive/` ④ `report_assertions.py` 移除机械 `T1`、将 `T2` 降为 `WARN`、新增 `Q1`（提价权定级+实证）/ `Q2`（People 定量资本配置）/ `Q3`（H1–H5 量化证伪）三条实质阻断门。
- **v2.14.2** (2026-12-08)：`templates/charts/render_charts.py` 补充跨平台中文字体回退（`Noto Sans CJK SC` / `WenQuanYi Zen Hei` / `Source Han Sans SC` / `Microsoft YaHei` / `DejaVu Sans`），消除 Linux/Docker 容器与 Windows 离线出图中文乱码（macOS 字体优先级不变）。
- **v2.14.1** (2026-12-06)：升级 L1 年报 TXT 抽取模块（`_common.py` 新增局部单位识别 `detect_txt_unit_scale` 与报表边界锚定 `find_statement_pos`，修复 `consistency.py` / `annual_cf_extract.py` / `annual_series_extract.py` 在 A 股千元+四大所写法与港股繁体收益/溢利分配/在建工程/千-百万切换下的错配）；升级 `dcf_scenario.py` 按 `meta.currency`（或 `--currency`）渲染 `亿 USD`/`USD` 币种标签并修复 `--g2` 小数百分率格式化。
- **v2.14.0** (2026-12-06)：`validate_bundle.py` / `market_base.py` / `report_lint.py` / `shared_locator.py` 与 `path_checker.py` 下沉至 `invest-shared`；移除文档与脚本中本机硬编码路径，新增 `check_paths.py --all-docs` 与 Python 3.10 沙箱隔离兼容性回归测试。
- **v2.13.0** (2026-12-04)：新增统一入口 `run_3r_check.py` 与三市场需求单校验 `validate_market.py` + `markets/{cn,hk,us}/requirements.md` + `scripts/market_specs.py`；跨 skill 复用先走 `requirements_diff.py` 算差集。
- **v2.12.0** (2026-12-03)：引入云端双模验收器 `lint_report.py` / `report_assertions.py` 与示例报告 `examples/cloud-report-sample.md`（支持 `--mode cloud|local`）；新增 `cloud-manifest.txt`。
- **v2.11.0** (2026-12-01)：**数据完全解耦**：剥离本机取数命令与平台路径至 `references/local-orchestration.md`；新增 `data-requirements.md` 数据需求单与 `examples/sample-bundle.json`；所有计算器接入 `bundle.json`（`_common.py` / `bundle_io.py`），补充港股原币（CNY 报表 vs HKD 股价）与日股决算短信配方。
- **v2.10.0** (2026-11-30)：**G3 三分式估值（`g3_valuation.py`）升格为 Right Price 默认双跑**，与 `dcf_scenario.py` 按「谁低以谁为准」联合裁决；港股强制 `--e0-pre` 与 `--fx-to-cny` RMB 口径护栏；新增反向隐含增长计算器 `implied_growth_revalue.py`。
- **v2.9.0** (2026-11-18)：**2.6 鱼塘与头号竞品横向对比**固化为 `market_position.py`（双份额、Q4<0 单调性校验、`data/restated.json` 追溯重述登记）；新增 **2.7 独特性归因**（「人无我有」vs「效率领先」）。
- **v2.8.0** (2026-11-13)：新增 **2.8 招投标/2G/2B 专项**（`references/bidding-3r.md`：三问四形态四姿势与联动硬规则），完成四样本回归。
- **v2.7.0** (2026-11-08)：新增 `references/regulated-utility-3r.md`（水电/公用事业产量冲击与资产注入分叉）；非人民币币种一律强制使用 `USD/HKD/JPY` 三字母代码，禁用 `¥`；报告终稿默认双仓归档（机械验收全过为前提）。
- **v2.6.0** (2026-11-03)：新增时间尺度 §〇（3R 用 10 年 FY 序列，Q 标签 ≤15%，≤5% 波动不重述）；强化 H1–H5 证伪表列式格式、悲观情景 5 步配方、定性降档先核 PDF 原文纪律；整合 `references/report-narrative.md` 与 `references/layout-spec.md`。
- **v2.5.0** (2026-10-31)：新增通用图表管线 `templates/charts/{render_charts.py,build_pe_series.py}`（数据-呈现分离、PE 分位图、五主题固定图名）；规范报告开头 `Business > People > Price` 语序与素净排版；吸收三情景买点、真实利润（扣 SBC）与蒸馏规则 `references/DISTILLED.md`。
- **v2.4.0** (2026-10-28)：完善美股 SEC XBRL 拆股逐期修正与 ROE 双口径/股东总账 MOIC（苹果案）；升级 **3.6 ROIIC 记分卡 v2**（`roiic.py` 形态识别与分子清噪 `--np-file`）；固化港股年度 CF 抓取 `annual_series_extract.py` 与外部估值交叉（`references/external-valuation-crosscheck.md`）。
- **v2.3.0** (2026-09-10)：固化 `triage.py`（`FAST`/`INCREMENT`/`REVERDICT`/`FULL` 四档分诊）与 `snapshot_3r.py`；补充买卖区间速查与烟蒂股分叉（People 仍不可省）。
- **v2.2.0** (2026-08-29)：新增 2.2 护城河双向战史与侵略者经济账（`references/competitive-history-research.md`）、2.4 提价权危机测试（`references/pricing-power-crisis-test.md`）、战略漂移方法论（`references/strategy-drift-research.md`）及 A 股年报抽取脚本 `annual_cf_extract.py` / `consistency.py`。
- **v2.1.0** (2026-08-28)：固化 Step 3.5 FCF 滚动基金（五分账、留存 $1 创造市值与等效年化）、Right People 六维评分卡与第九项核查；接入 `gold_content.py` / `shareholder_return.py` / `pe_percentile.py` / `buyback_percentile.py`。
- **v2.0.0** (2026-08-27)：由 `one-pager` 全面升级为 3R 框架（帕布莱一票否决制 + 买入区间派），拆分 28 问映射至 `references/buffett-28-questions.md`，v1 完整设计留档于 `references/3r-framework-v1.md`。
