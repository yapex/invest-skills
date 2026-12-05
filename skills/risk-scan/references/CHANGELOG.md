# risk-scan CHANGELOG

> 规则的权威定义在 SKILL.md 正文，此处只记「改了什么、为什么、哪一单」，一行一条。

- **v1.3.0**（2026-12-01，T3 迁入 invest-skills，方法论零改动）：**业务 skill 与数据管线解耦**——① 新建 `data-requirements.md`（42 必需 / 36 可选标准字段 + `market_series.close` ≥60 点 + 非标量随包材料 + 缺失处置）；② `calculators/run_bundle.py` 统一入口，6 类固化指标直接吃 JSON 数据包（保留 pandas/numpy，依赖白名单内）；③ SKILL.md 取数命令与外部字段名全部移出，本机编排迁 `references/local-orchestration.md`；④ 新增 `examples/sample-bundle.json`、`scripts/check_paths.py`、54 个离线单测。
