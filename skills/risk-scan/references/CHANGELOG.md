# risk-scan CHANGELOG

> 规则的权威定义在 `SKILL.md` 与 `references/rules-methodology.md`，此处只记关键版本变更。

- **v2.0.0**（2026-12-10）：**v2.0 统一自洽规则、Layer 1 固化体检、插件化瘦身与实质门重构（对标 3R v3.0 / 拆解 v2.0）**：
  ① **计算底座加固**：新增纯标准库 `calculators/calc_layer1_signals.py` 并接入 `calculators/run_bundle.py` `[8/8]`（存贷双高与现金收益率 / 存货周转与资产虚胖背离 / 存货陷阱三信号 / 利润结构四分法与扣非占比 / 逐年净现比与 R066 透支分红）；修复港股缺 optional `other_income` 误降级「不判」（`market_specs.py` `core_optional_other_income_absent=True`）、`calc_solvency.py` 标准速动比率 `(current_assets - inventory) / current_liabilities` 口径对齐与负成本/负费用 `warnings` 告警。
  ② **单一规则源与插件化瘦身**：`SKILL.md` 对接 `../invest-shared/analysis-principles/SKILL.md` 并精简为 6 步主干；`references/rules-methodology.md` 建立自洽闭环的 `Layer 0 + M1–M5 + C1–C7 + Layer 2` 规则体系（消除外部 `tutu` 幽灵编号及 `segments/` 阈值冲突）；非制造业排雷、财务子公司还原、主动/被动下滑与可选排优抽离至 `adapters/*.md`（4 插件）；淘汰碎片 `references/segments/`、`DISTILLED.md` 与误留 HTML 模板（说明归档 `references/archive/README.md`）。
  ③ **结论前置 6 节骨架与实质门验收**：新建 `templates/report-template.md`（`## 结论` 置顶 + 5 正文节 + 文末 `## 数据口径`）；`scripts/report_assertions.py` 放宽普通说明 bullet 误杀，升级 `S1`（结论置顶 6 节骨架）、`S2`（作废条件列量化阈值 + 验证时点防空话）、`Q1`（结论定量 + 公告全量扫描声明）、`Q2`（一手财报/公告出处且防 `L0–L3` 冒充）与 `V1`（拦截否定 `.py` 句式与日期冒充算式）。
- **v1.4.1**（2026-12-06）：新增 `calculators/_series_compat.py` 纯标准库 `pd.Series` 兼容层并接入 `run_bundle.py` 及 5 项指标计算器（同步入 `cloud-manifest.txt`），使无 `pandas`/`numpy` 的裸 `python3` 环境也可直接运行 `run_bundle.py` 并产出一致结果。
- **v1.4.0**（2026-12-06）：三市场一等公民重构（A 股 / 港股 / 美股独立需求单与 `scripts/validate_market.py`）；新增 `calculators/calc_solvency.py` 与 `calculators/calc_fin_sub_ocf.py` 接入 7 段 `calculators/run_bundle.py`；新增 `scripts/lint_report.py` 本地/云端双模验收与云端样例；`SKILL.md` 瘦身与共用引擎下沉 `../invest-shared/`；补齐跨市场数学口径护栏与 Python 3.10 沙箱隔离测试。
- **v1.3.0**（2026-12-01，T3 迁入 invest-skills，方法论零改动）：**业务 skill 与数据管线解耦**——① 新建 `data-requirements.md`（42 必需 / 36 可选标准字段 + `market_series.close` ≥60 点 + 非标量随包材料 + 缺失处置）；② `calculators/run_bundle.py` 统一入口，6 类固化指标直接吃 JSON 数据包（保留 pandas/numpy，依赖白名单内）；③ SKILL.md 取数命令与外部字段名全部移出，本机编排迁 `references/local-orchestration.md`；④ 新增 `examples/sample-bundle.json`、`scripts/check_paths.py`、54 个离线单测。
