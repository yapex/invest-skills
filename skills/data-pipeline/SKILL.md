---
name: data-pipeline
version: 0.6.1
license: MIT
description: >
  invest-shared/data-bundle.md 契约的默认本机联网数据包生产者与一手材料管线（V2 Filings-First）：坚持 L1 财报核心（CNINFO/HKEX/SEC EDGAR + XBRL）→ L1.5 电话会 → L2 行情与兜底，
  支持一站式 prepare（同时备齐 ir-materials 财报/电话会/公告原件并构建或复用 bundle.json + manifest.json 落库 invest-db；加 --materials-only 仅备原件零写库）与 build --reuse，
  按各业务 skill 的 ../<skill>/data-requirements.md 与 markets/*/requirements.md 备包，采集三表、不复权行情、原件、电话会与汇率，支持缺口补齐与并发批量构建，经 validate_bundle.py 自检。通过独立 pyproject.toml 由 uv 管理依赖。
  触发词：prepare、准备材料、准备数据和材料、备齐财报材料、分析前备料、准备XX最新财报、取数、拉数据、生成数据包、构建 bundle、缺 bundle.json、按 data-requirements 备包、补齐缺口字段、刷新过期数据包、财报拆解备料、排雷备料、3R备料、下载财报、拉行情、抓公告、电话会纪要、核验原文引用、data-pipeline。
  （仅备齐原件材料与构建合规数据包归本技能；撰写拆解/排雷/3R 分析报告分别归 earnings-teardown / risk-scan / 3r-framework。）
---

# data-pipeline — 本机联网数据生产者（V2 Filings-First）

> **边界**：联网数据生产者（`pyproject.toml` 由 `uv` 管理 `httpx`/`pymupdf`/`html2text`/`zhconv`），**零 `acorn` 依赖**。
> **路径**：相对本目录（`scripts/…`、`references/…`、`examples/…`、`pyproject.toml`）；基础层 `../invest-shared/…`（异地用 `INVEST_SHARED_HOME`）。

## 文件地图

| 文件 | 用途 |
|---|---|
| `scripts/data_pipeline.py`、`scripts/bench_pipeline.py`、`pyproject.toml` | 9 子命令 CLI、延迟基准、uv 依赖与测试配置 |
| `references/architecture.md` | 四层架构（L1→L1.5→L2）、5 项性能优化与 `prepare` 两阶段通道 |
| `references/providers.md` | 14 provider 矩阵、路由链、环境变量与新增适配器指南 |
| `references/bundle-mapping.md` | 标准字段映射、防毒清单、财年键与 `pe_ttm` 披露日闸门 |
| `references/storage-layout.md` | `ir-materials`、`invest-db` 与缓存布局、只读 `disclosures/` |
| `references/pitfalls.md` | 跨市场坑点与代码防线 |
| `examples/sample-manifest.json`、`scripts/check_paths.py` | 随包清单示例、路径巡检 |
| `../invest-shared/data-bundle.md`、`../invest-shared/standard-fields.json`、`../invest-shared/scripts/validate_bundle.py` | 数据包契约、82 项标准字段、校验器 |

## 一、四层架构简览（Filings-First）

1. **Fetch 层**（`scripts/core/` + `scripts/providers/`）：14 provider 统一输出 `Envelope`，共享 `httpx` 连接池；`FallbackEngine` 查 `supports()`、瞬态重试与结构校验，写分层 TTL 缓存与 `envelope_log`；`financials` 按 `FINANCIALS_CHAINS`（CN `westock→hithink`、HK `westock`、US `sec_xbrl→westock`）并发合并。
2. **Normalize / L1 优先层**（`scripts/builders/`）：
   - **L1 核心**：A/H 股自动并发补采原件并优先经本机 `mineru_service`（`127.0.0.1:8792`）转写带页码标记的 `.md`（离线降级 PyMuPDF `.txt`），全三大表解析优先读 `.md`（`L1ParseCache` 指纹缓存）；港股自动识别原币并拦截 HKD L2 污染；L1 覆盖 L2 且偏差 >2% 记 `reconciliation_warnings`；美股 `sec_xbrl` 直标 `tier="L1"`, `anchor="section"`。
   - **L1.5 电话会**：`build` 自动补采并索引 `transcript_index`。
   - **L2 兜底**：仅补 L1 缺口与行情，余用恒等式派生，绝不编数。
3. **Bundle 层**：支持 `--symbols` 并发构建 `bundle.json` + `manifest.json`，调 `../invest-shared/scripts/validate_bundle.py` 自检。
4. **Storage 层**：原子写原件文本/bundles，对 `disclosures/` 只读不覆写。

## 二、CLI 速查（前缀：`uv run --project skills/data-pipeline python skills/data-pipeline/scripts/`）

> **可选 Docker 零配置运行**：宿主机未装 Python / uv / Node 时，可在仓库根通过 `./invest-docker <doctor|prepare|build|fetch|snapshot|filings|transcript|verify-quote|research-diff> ...` 调用同套 9 子命令（预装 `westock-data-skillhub@1.0.5` 且自动改写 loopback `LOCAL_PROXY`）；本机已配齐 `uv` + Node 时直接用下方原生命令。

```bash
# 1) 体检
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py doctor
# 2) 单域拉取 (financials/derived/quote/kline/filings/events/research/transcript/fx)
data_pipeline.py fetch --domain financials 600519.SH --years 10
# 3) 行情+派生快照
data_pipeline.py snapshot 600519.SH 00700.HK AAPL
# 4) 下载并转写原件 (--kind: report|annual|semiannual|interim|quarterly|q1|q3|notice)
data_pipeline.py filings 600519.SH --year 2025 --kind annual [--keyword 分红] [--refresh]
# 5) 电话会逐字稿
data_pipeline.py transcript 00700.HK --period 2025FY [--transcript-url <URL>] [--refresh]
# 6) 一站式全量备料（阶段①原件/电话会/公告→ir-materials；阶段②复用或建 bundle+manifest→invest-db；--materials-only 仅备原件）
data_pipeline.py prepare 600519.SH [--target teardown|risk-scan|3r|all] [--out work/bundle.json] [--latest-only|--full] [--no-save-db] [--no-reuse] [--materials-only] [--refresh]
# 7) 单/多标的构建合规包（--reuse 优先复用当日合规包，--refresh 强制重拉）
data_pipeline.py build 600519.SH --target all --reuse --years 10 --out work/bundle.json [--save-db] [--refresh]
data_pipeline.py build --symbols sh600519,hk00700,usAAPL --target all --workers 4 --no-auto-fetch --no-auto-transcript --out work/bundles/
# 8) 原文逐字引文核验 & 历史研报 diff & 性能基准
data_pipeline.py verify-quote work/report.md --symbol 600519.SH
data_pipeline.py research-diff 600519.SH --threshold 1.0
bench_pipeline.py sh600519 hk00700 usAAPL --no-cache
# 9) 统一 JSONL 事件日志（所有子命令支持 --log-file 或环境变量 INVEST_LOG_FILE；未设则零落盘）
data_pipeline.py prepare 600519.SH --log-file work/events.jsonl
python3 ../invest-shared/scripts/inspect_logs.py tail work/events.jsonl
```

## 三、分市场 L1 原件覆盖要点

| 市场 | L1 核心来源 | 禁用 `--no-auto-fetch` 且缺原件后果 |
|---|---|---|
| CN | `cninfo` 年/季报 TXT 全三大表解析，L2 兜底；支持 `other_income`、`interest_income`/`interest_expense`（严限「财务费用」附列，含空行上期列判 `0.0`）、`buyback_paid`（主表+「支付的其他与筹资活动有关的现金」附注+`合计`核验）与 `manifest.fin_sub_supplemental` 财务子公司带符号明细；检出财司时自动剔除 `hithink` L2 `interest_expense` | 退化纯 L2 合并，部分科目缺 L1 核验或混入财司利息 |
| HK | 覆盖期次 `hkex` 年报+中报，自动原币归位并防 HKD 污染 | CapEx/贸易应收/有息负债/期末股本/股息/回购大面积为空且无法原币归位 |
| US | `sec_xbrl` 直接产出 `tier: "L1"`（`anchor: "section"`）；支持 `SellExpense`/`AdminExpense`→`SGA` 派生映射、`PPE_Gross - PPE_AccumDep`→`TotalFixedAsset` 派生净值、`ShareBasedCompensation`/`AcquisitionsPaid`/`DebtIssued`/`DebtRepaid` 提取与 `manifest.xbrl_supplemental` 透出，并在 `_filter_by_years`/`infer_fiscal_year_end` 中隔离 `dei` 封面股本行防十年资产负债表折半；自动探测拆股事件（`manifest.split_events`）回溯对齐股本/EPS 与不复权 `pe_ttm` | — |
| 全市场原件卫生 | `sec_edgar` / `ir_materials` 采用状态栈剥离 `<ix:header>/<ix:hidden>/<script>` 与隐藏元素（`sec_html2txt`）、自动重构过长脏行缓存（`len(line1) >= 5000`）并对同一报告期原件路径去重；`transcript` 自动清洗网页导航页脚噪点、拦截反爬/付费墙空壳（`valid=false`）并从 `raw/` 晋升合规逐字稿；`events` 链升级为 `cninfo → hkex → sec_edgar → westock` 全量 L1 公告；`invest_db` 合并裸码/规范码并只读输出 `manifest.disclosure_line_audit` 行号漂移审计 | 降低下游文本解析、电话会与公告时间轴错配 |

## 四、下游闭环与复用协议

- **零耦合交接**：仅通过 `../invest-shared/data-bundle.md` JSON 解耦，业务 skill（`../earnings-teardown/SKILL.md`、`../risk-scan/SKILL.md`、`../3r-framework/SKILL.md`）禁调本管线。`build` exit 0 = 0 ERROR；exit 1 = 须补件或登记 `issues`。
- **全面分析默认走 `prepare <SYMBOL> --target all`**；仅缺包/过期唤醒走 `build <SYMBOL> --target all --reuse --save-db --out <工作目录>/bundle.json`。默认 `--target all` 一次备齐三件套超集。
- **两步快检复用（同 `../invest-shared/data-bundle.md` §0）**：同时满足 ① `meta.as_of == 今天`（或 `manifest.built_date == 今天` 且 `as_of` 为最近交易日）② 覆盖 `--period` ③ 目标需求单 0 ERROR 时毫秒级复用（`reused: true`）；强制刷新加 `--refresh`。
- **交付字段消费**：`bundle.json` → 各 skill `validate_market.py` 及 `calc_verify.py` / `run_bundle.py` / `run_3r_check.py`；`*_manifest.json` 的 `ir_materials.company_dir_name`、`transcript_index`、`reconciliation_warnings` 与 `bundle.issues` 供下游定位转写与降级处理。

## 五、数据纪律（硬红线）

1. **Filings-First**：L1 原件 > L1.5 电话会 > L2 结构化；L1 覆盖 L2 且偏差 >2% 记 `reconciliation_warnings`，永不用 L3 充当财报科目。
2. **不复权价格**：`market_series.close` 一律 `fq="none"`（禁 `qfq`/`hfq`）。
3. **港股原币归位**：`meta.currency` 与 `meta.quote_currency` 分离，丢弃跨币种折算 HKD L2 数值，`pe_ttm` 自动按 `fx_direct` 折算。
4. **`0.0` vs `null`**：确认为零标 `asserted_zero: true`，缺失写 `null` 并入 `issues`；费用与现金流出取正值，净现金流保留原符号。
5. **披露日防未来**：`pe_ttm(d)` 严格仅用 `disclosed_at <= d` 的已披露财报计算滚动 TTM。

## 六、配置与门禁

- 配置优先级：CLI > 环境变量（`IR_MATERIALS`/`INVEST_DB_ROOT`/`DATA_PIPELINE_CACHE_DIR`/`LOCAL_PROXY`/`HITHINK_FINANCE_API_KEY`/`MCP_HEXIN_IFIND_GLOBAL_STOCK_API_KEY`/`SEC_USER_AGENT`）> 本地文件 > 默认（见 `references/providers.md`、`references/storage-layout.md`）。
- 改后必跑：`uv run --project skills/data-pipeline pytest skills/data-pipeline/tests/ -q` 与 `python3 skills/data-pipeline/scripts/check_paths.py --all-docs`。
