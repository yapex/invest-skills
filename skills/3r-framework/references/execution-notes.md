# 3r-framework 执行实操备忘（脚本边界、跨市场与临时文件）

> 数据生产与字段提取规则已迁移至 `data-requirements.md` §4–§5；本文件保留脚本口径细节、美/港/A 股执行注意事项及验收规范。

## 1. 计算器边界与单位铁律

- **输入统一来源**：所有 `scripts/*.py` 计算器优先直接读取标准化 `bundle.json`（`_common.py` / `bundle_io.py`），**禁止手工抄写数字替代脚本输出**。
- **股本单位差异（坑点 15）**：
  - `gold_content.py` / `annual_cf_extract.py` 的 `--shares` 传**股**（若缺省由包内 `total_shares` 自动换算）；
  - `g3_valuation.py` / `dcf_scenario.py` 的 `--shares` 传**亿股**（缺省自动取包内 `total_shares`）。
- **市值端点（坑点 19 / 36）**：严禁直接用结构化源 `market_cap` 算结果；一律自建 `close × 对应时点总股本`。

## 2. 跨市场适配重点

1. **A 股**：基本单位元，脚本内部 ÷1e8 转亿；`consistency.py` 营收序列优先 `total_revenue`、分子对照年报「归属于上市公司股东的净利润」（`--verify-dir` 容差 0.5%）；A 股 `dividends_paid` 来自 CFF「分配股利、利润或偿付利息支付的现金」，报告须备注含利息或用利润分配公告交叉核对（`annual_cf_extract.py`）。
2. **港股**：报表常为 CNY/USD 本位币、行情为 HKD。包内财务序列统一为**年报本位币**；CapEx 须为「购置物业设备 + 购置无形资产」现金两行合计（`annual_series_extract.py`）；`g3_valuation.py` 港股强制传人工 RMB 亿参数 + `--e0-pre` + `--fx-to-cny`（HKD→CNY 央行当日中间价，错传倒数 exit 2）。
3. **美股**：10-K SEC XBRL 字段口径及拆股按 `filed` 日逐条修正细节见 `references/us-market-field-map.md`；高回购缩表标的必须并报**账面 ROE、模拟全部留存经营 ROE 与股东总账 MOIC**（Step 3.5）。
4. **日股/未覆盖市场**：见 `references/japan-market-data.md` 官方决算短信 PDF + XLS 配方。

## 3. 补充计算与手工核对边界

- **G3 六个必传人工参数**：`--equity-parent`、`--goodwill`、`--cash-net`（严格按 `../invest-shared/valuation-params.md` §5：`泛现金 − 有息负债 − max(0, 流动负债 − 短期借款)`）、`--inv-listed-fv`、`--inv-unlisted-bv`、`--tax-rate`；缺任意必传项 `g3_valuation.py` 直接 `exit 2` 不猜测。
- **PE 温度计**：`pe_percentile.py` 按月取末点统计非 null 点；有效点数占比 `<80%` 仅作参考；非 `contract` 口径必须标注 `PE口径=<method>` 并并列契约口径值。
- **ROIIC 记分卡 v2**：净利波动 >±30% 时 `roiic.py` 自动 `⏸️`，需传 `--np-file` 注入剔除一次性损益的清噪序列。

## 4. 临时文件闭环与代码/模板隔离三铁律

1. **临时文件**：只写系统临时目录（`$TMPDIR`）或会话 `scratch/`，任务收尾清理一次性脚本，绝不污染 `skills/3r-framework/`；通用参数化逻辑才能沉淀回 `scripts/` 并在 `SKILL.md` 接线。
2. **公司无关性三铁律**：
   - `templates/`（含 `templates/charts/*.py`）**零公司实例数据**，公司专用 `charts.json` 置于 `cases/<slug>/`；
   - 测试 fixture（`tests/`）只能使用脱敏/离线嵌入式包，禁调线上真实接口、禁写死外部私有仓库绝对路径；
   - `check_env.py`（沙箱静态扫描）与 `check_paths.py --all-docs` 改动后必须全绿。

## 5. 收尾验收与归档防坑

1. 交付前必跑：`python3 scripts/check_paths.py --all-docs`（`MISS=0`）+ `python3 scripts/lint_report.py --md <report.md> --mode <local|cloud>`；
2. 本地测试基准与回归命令：`uv run --isolated --no-project --python 3.10 --with pytest --with pandas --with numpy --with matplotlib --with openpyxl python -m pytest skills/3r-framework -q`；
3. 本机入库与快照归档细则见 `references/local-orchestration.md` §4（禁止对归档 CLI 传 `/dev/null` 试跑）。
