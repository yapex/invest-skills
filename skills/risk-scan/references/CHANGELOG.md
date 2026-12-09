# risk-scan CHANGELOG

> 规则的权威定义在 SKILL.md 正文，此处只记「改了什么、为什么、哪一单」，一行一条。

- **v1.4.2**（2026-12-09）：移除归档 HTML 模板 `templates/archive/report-template.html`，更新 `references/local-orchestration.md` 与 `references/output-format.md`，取消固定 `md2html` 转换绑定——Markdown 仍为归档与门禁验收真源，如需交付 HTML 由 Agent 根据自身审美直接生成。
- **v1.4.1**（2026-12-06）：新增 `calculators/_series_compat.py` 纯标准库 `pd.Series` 兼容层并接入 `run_bundle.py` 及 5 项指标计算器（同步入 `cloud-manifest.txt`），使无 `pandas`/`numpy` 的裸 `python3` 环境也可直接运行 `run_bundle.py` 并产出一致结果。
- **v1.4.0**（2026-12-06）：三市场一等公民重构（A 股 / 港股 / 美股独立需求单与 `scripts/validate_market.py`）；新增 `calculators/calc_solvency.py` 与 `calculators/calc_fin_sub_ocf.py` 接入 7 段 `calculators/run_bundle.py`；新增 `scripts/lint_report.py` 本地/云端双模验收与云端样例；`SKILL.md` 瘦身与共用引擎下沉 `../invest-shared/`；补齐跨市场数学口径护栏与 Python 3.10 沙箱隔离测试。
- **v1.3.0**（2026-12-01，T3 迁入 invest-skills，方法论零改动）：**业务 skill 与数据管线解耦**——① 新建 `data-requirements.md`（42 必需 / 36 可选标准字段 + `market_series.close` ≥60 点 + 非标量随包材料 + 缺失处置）；② `calculators/run_bundle.py` 统一入口，6 类固化指标直接吃 JSON 数据包（保留 pandas/numpy，依赖白名单内）；③ SKILL.md 取数命令与外部字段名全部移出，本机编排迁 `references/local-orchestration.md`；④ 新增 `examples/sample-bundle.json`、`scripts/check_paths.py`、54 个离线单测。
