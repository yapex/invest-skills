---
name: data-pipeline
version: 0.2.0
license: MIT
description: >
  invest-shared/data-bundle.md 契约的默认本机联网数据包生产者与一手材料管线（V2 Filings-First）：坚持 L1 财报核心（CNINFO/HKEX/SEC EDGAR + XBRL）→ L1.5 电话会 → L2 行情与兜底，
  支持一站式 prepare（同时备齐 ir-materials 财报/电话会/公告原件并构建或复用 bundle.json + manifest.json 落库 invest-db；加 --materials-only 仅备原件零写库）与 build --reuse，
  按各业务 skill 的 ../<skill>/data-requirements.md 与 markets/*/requirements.md 备包，采集三表、不复权行情、原件、电话会与汇率，支持缺口补齐与并发批量构建，经 validate_bundle.py 自检。通过独立 pyproject.toml 由 uv 管理依赖。
  触发词：prepare、准备材料、准备数据和材料、备齐财报材料、分析前备料、准备XX最新财报、取数、拉数据、生成数据包、构建 bundle、缺 bundle.json、按 data-requirements 备包、补齐缺口字段、刷新过期数据包、财报拆解备料、排雷备料、3R备料、下载财报、拉行情、抓公告、电话会纪要、核验原文引用、data-pipeline。
  （仅备齐原件材料与构建合规数据包归本技能；撰写拆解/排雷/3R 分析报告分别归 earnings-teardown / risk-scan / 3r-framework。）
---

# data-pipeline — 本机联网数据生产者与一手材料管线（V2 Filings-First）

> **运行边界**：本 skill 是 **联网数据生产者**，通过 `pyproject.toml`（`httpx` / `pymupdf` / `html2text` / `zhconv`）由 `uv` 独立管理环境与依赖，**零 `acorn` 依赖**。
> **路径约定**：本文件内路径相对本 skill 目录（`scripts/…`、`references/…`、`examples/…`、`pyproject.toml`）。`../invest-shared/…` 为同级基础层契约目录（异地部署可用 `INVEST_SHARED_HOME` 覆盖）。

## 文件地图

| 分类 | 文件 | 用途 |
|---|---|---|
| 主入口与依赖 | `scripts/data_pipeline.py`、`scripts/bench_pipeline.py`、`pyproject.toml` | 9 子命令统一 CLI；端到端与分阶段延迟基准脚本；独立 `uv` 依赖清单与 pytest 配置 |
| 架构与扩展 | `references/architecture.md` | V2 Filings-First 四层架构（L1 财报核心 → L1.5 电话会 → L2 退居行情与兜底）与五项性能优化 |
| 数据源矩阵 | `references/providers.md` | 14 个 provider 的域×市场能力矩阵、默认路由链、环境变量/凭据配置与新增适配器指南 |
| 字段映射与估值序列 | `references/bundle-mapping.md` | 外部字段 → `../invest-shared/standard-fields.json` 映射原则、防毒映射清单、财年键与 `pe_ttm` 逐点披露日闸门 |
| 本地存储布局 | `references/storage-layout.md` | `ir-materials` 与 `invest-db` 目录布局、文件命名约定、`envelope_log` 与只读 `disclosures/` 铁律 |
| 跨市场坑点 | `references/pitfalls.md` | 港股 HKD 折算、A 股单位与缺科、美股 7 年限与非 12 月财年、前复权失真、扫描 PDF 拦截、电话会错季等 |
| 示例与巡检 | `examples/sample-manifest.json`、`scripts/check_paths.py` | 标准随包材料清单示例；文档路径指针完整性巡检脚本 |
| 共享契约 | `../invest-shared/data-bundle.md`、`../invest-shared/standard-fields.json`、`../invest-shared/scripts/validate_bundle.py` | 数据包契约、82 项标准字段字典与官方校验器 |

## 一、定位与四层职责（Filings-First）

`data-pipeline` V2 确立 **Filings-First（L1 财报核心 → L1.5 电话会 → L2 结构化退居行情与兜底）** 原则，把外部异构数据源收敛为下游业务 skill 可直接消费的标准化产物：

1. **Fetch 信封层**（`scripts/core/` + `scripts/providers/`）：14 个 provider 统一输出 `Envelope(domain, symbol, provider, data, as_of, ccy, degraded_from, notes)`，共享 `httpx` 连接池，经 `FallbackEngine` 执行**能力探测（`supports()`）**、瞬态重试、结构校验、分层 TTL 磁盘缓存（`profile` 30 天、其余自然日 + K 线增量拼接）、侧信道提取与 JSONL 归档。`westock` 优先直调本地缓存二进制并三表并发拉取；`financials` 按 `FINANCIALS_CHAINS`（CN `westock→hithink`、HK `westock`、US `sec_xbrl→westock`）并发拉取并**逐字段合并**。
2. **Normalize / L1 优先解析层**（`scripts/builders/field_mapper.py` + `scripts/builders/filings_fallback.py` + `scripts/builders/l1_cache.py` + `scripts/builders/filing_fetcher.py` + `scripts/builders/material_preparer.py` + `scripts/builders/transcript_indexer.py`）：
   - **L1 优先**：`build` 默认自动补采缺失的 A/H 股财报原件（`filing_fetcher.py` 并发下载 + 多核 `pymupdf` PDF→TXT）并按全三大表规则解析（命中 `l1_parsed/` 指纹缓存 `L1ParseCache`）；美股 `sec_xbrl` 直接标 `tier: "L1"`、`anchor: "section"`；港股自动识别年报原币（如 `CNY`）并拦截跨币种 HKD L2 污染；L1 覆盖 L2 且差异 >2% 自动登记 `reconciliation_warnings`；`prepare`（`material_preparer.py`）则作为默认**一站式全量备料入口**：先并发备齐财报原件 + 电话会 + `notices_index.json`/CN 关键公告到 `ir-materials/`，再默认复用或构建经 `validate_bundle.py` 校验的 `bundle.json` + `manifest.json` 落库 `invest-db`（传 `--materials-only` 则仅备原件、零写入 `invest-db`）；
   - **L1.5 电话会**：`build` 默认自动补采缺失电话会纪要，并由 `transcript_indexer.py` 定位 Prepared Remarks / Q&A 行号写入 `manifest.json` 的 `transcript_index`；
   - **L2 退居行情与兜底**：结构化源经防毒拦截与市场互斥映射后仅补齐 L1 未覆盖的缺口与行情序列，剩余缺口由**会计恒等式**派生，绝不编数。
3. **Bundle 构建层**（`scripts/builders/bundle_builder.py` + `scripts/builders/market_series.py` + `scripts/builders/companion.py`）：支持单标的及 `--symbols` 多标的并发构建，拼装 `bundle.json`（含不复权 `market_series.close` 与严格披露日闸门的 `pe_ttm`）与 `manifest.json`（含 `transcript_index` 与 `reconciliation_warnings`），并调用 `../invest-shared/scripts/validate_bundle.py` 按目标 skill 需求单自检。
4. **Storage 持久化层**（`scripts/storage/ir_materials.py` + `scripts/storage/invest_db.py`）：原子写入原件转换文本（支持多核 `batch_pdf_to_txt()`）、月度 `envelope_log` 与 `bundles/`；对 `invest-db` 内既有 `disclosures/` 坚持只读扫描、绝不覆写。

## 二、CLI 速查（一律通过 `uv run --project` 执行）

> **可选 Docker 零配置运行**：宿主机未装 Python / uv / Node 时，可在仓库根直接用 `./invest-docker <doctor|prepare|build|fetch|snapshot|filings|transcript|verify-quote|research-diff> ...` 调用同套 9 子命令（镜像内置独立 pipeline venv、预装 `westock-data-skillhub@1.0.5`，并自动把 `LOCAL_PROXY` 的 `127.0.0.1`/`localhost` 改写为 `host.docker.internal`）；本机已配齐 `uv` + Node 时仍推荐下方原生命令直接运行。

所有命令在仓库根目录运行（可通过 `--ir-root` / `--db-root` / `--cache-dir` 或环境变量覆盖路径）：

```bash
# 1) 环境与配置体检（检查 Python、凭据/代理状态、invest-shared 定位、14 provider 与路由链）
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py doctor

# 2) 通用域拉取（domain: financials/derived/quote/kline/filings/events/research/transcript/fx）
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  fetch --domain financials 600519.SH --years 10

# 3) 行情 + 派生快照（一次拉取 quote + derived）
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  snapshot 600519.SH 00700.HK AAPL

# 4) 下载并转写一手定期报告/公告（A 股 CNINFO / 港股 HKEX / 美股 SEC EDGAR）
#    --kind 接受 report|annual(年报)、semiannual|interim(中报)、quarterly|q1|q3(季报)、notice(公告)
#    不存在的报告期（如部分港股无 Q3）输出结构化 JSON（status: not_available）而非堆栈报错
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  filings 600519.SH --year 2025 --kind annual [--keyword 分红] [--refresh]

# 5) 获取或定位电话会逐字稿 / IR 纪要
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  transcript 00700.HK --period 2025FY [--transcript-url <URL>] [--refresh]

# 5.5) 一站式准备分析公司最新财报的全部数据与一手材料（默认两阶段：
#      ① 年报/中报/季报 + 电话会 + notices_index/CN关键公告 -> ir-materials
#      ② 自动复用或构建 bundle.json + manifest.json -> invest-db（可传 --out 另写一份）
#      加 --materials-only 则仅备 ir-materials，零写入 invest-db）
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  prepare 600519.SH [--target teardown|risk-scan|3r|all] [--out work/bundle.json] [--latest-only | --full] [--no-save-db] [--no-reuse] [--materials-only] [--refresh]
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  prepare --symbols sh600519,hk02020,usAAPL --target all --out work/bundles/ --workers 4

# 6) 构建合规数据包 + 随包清单（target: teardown / risk-scan / 3r / all）
#    默认开启 L1 原件自动补采与电话会自动补采；加 --reuse 优先复用当日合规包，加 --refresh 强制重拉
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  build 600519.SH --target all --reuse --years 10 --out work/bundle.json [--save-db] [--refresh]

#    多标的并发批量构建（--symbols + --workers；--out 指向输出目录）
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  build --symbols sh600519,hk00700,usAAPL --target all --workers 4 \
  --no-auto-fetch --no-auto-transcript --out work/bundles/

# 7) 核验 Markdown 报告中的原文逐字引用（比对 ir-materials / invest-db 或 --sources）
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  verify-quote work/report.md --symbol 600519.SH

# 8) 计算 invest-db 历史研报一致预期与目标价变动 diff
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  research-diff 600519.SH --threshold 1.0

# 9) 端到端与分阶段延迟性能基准（--no-cache 测冷态，去掉测热态缓存，--json 输出结构化结果）
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/bench_pipeline.py \
  sh600519 hk00700 usAAPL --no-cache
```

## 三、备包前的原件覆盖纪律（Filings-First 实跑结论）

V2 `build` 默认调用 `filing_fetcher.py` **自动检查并并发补采** `ir-materials/<canon>/` 缺失的覆盖期原件（可通过 `--no-auto-fetch` 关闭，仅消费本地既有原件）；若需提前手工预热或补采特定期次，仍可直调 `filings` 子命令：

| 市场 | L1 核心来源与备包要求 | 关闭 `--no-auto-fetch` 且缺原件时会怎样 |
|---|---|---|
| CN | `cninfo` 年报/季报 TXT 全三大表 L1 解析（覆盖 `l1_parsed/` 缓存），L2（`westock→hithink`）仅作缺口兜底 | 退化为纯 L2 合并 + 恒等式派生，部分科目缺少 L1 核验 |
| HK | **覆盖各目标期次的 `hkex` 年报 + 中报**（10 年 `risk-scan` 约需 10 份年报），自动识别原币 `CNY`/`USD` 并拦截跨币种 HKD L2 污染 | CapEx/贸易应收/有息负债/期末股本/已付股息/回购等 6 项大面积为空，且无法触发原币归位 |
| US | `sec_xbrl` 直接产出 `tier: "L1"`（`anchor: "section"`）一手官方结构化数据，10-K/10-Q HTML 原件按需供人工与逐字引用核对 | — |

```bash
# 港股：按目标期次逐年补齐年报（可循环）
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  filings 02020.HK --name 安踏体育 --year 2025 --kind report
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
  filings 02020.HK --name 安踏体育 --year 2026 --kind interim
```

## 四、与三业务 Skill 及 `invest-shared` 的衔接闭环

```text
data-pipeline build --target <teardown|risk-scan|3r|all> --out work/bundle.json
  ├── 自动路由对应市场的 requirements.md 并跑 ../invest-shared/scripts/validate_bundle.py
  ├── 产出 work/bundle.json（标量序列 + market_series + issues）
  ├── 产出 work/bundle_manifest.json（公告/风险事件 + ir_materials 索引 + 汇率 + invest_db 清单）
  └── 交由下游业务 skill（轻量依赖，零数据源命令）：
        ├── ../earnings-teardown/SKILL.md  → 财报拆解（calc_verify / accept_report）
        ├── ../risk-scan/SKILL.md          → 财报排雷（validate_market / run_bundle / lint_report）
        └── ../3r-framework/SKILL.md       → 3R 穿透与 G3 估值（validate_market / run_3r_check / g3_valuation）
```

- 业务 skill **永远不直接调用** `data-pipeline` 代码或写死数据源命令；双方仅通过 `../invest-shared/data-bundle.md` 定义的 JSON 契约解耦。
- `build` 退出码：`0` = 目标需求单校验通过（0 ERROR）；`1` = 存在未登记的必需字段或契约错误，须按输出的 `validation` 补采原件或登记 `issues` 后重试。

### 被下游业务 Skill 语义唤醒时的默认备包与复用协议

- **开始全面分析某公司最新财报（人或主控默认一步到位）**：直接走 `prepare`，一条命令同时落齐 `ir-materials` 原件（年报/中报/季报、电话会、`notices_index.json` / CN 关键公告、`materials_index.json`）与 `invest-db` 标准化 `bundle.json` + `manifest.json`（默认启用当日复用）：
  ```bash
  uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
    prepare <SYMBOL> --target all [--out <工作目录>/bundle.json]
  ```
- **仅下游业务 Skill 因缺 `bundle.json` 或字段过期唤醒（轻量备包）**：走 `build --target all --reuse --save-db`：
  ```bash
  uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
    build <SYMBOL> --target all --reuse --save-db --out <工作目录>/bundle.json
  ```

- **默认 `--target all`**：一次备齐三件套超集字段并落 `--save-db`，避免拆解完转排雷 / 3R 时重复补包。
- **两步快检复用（与 `../invest-shared/data-bundle.md` §0 同源）**：`--reuse` 自动检查 `--out` 与 `invest-db` 中最新包是否同时满足 **① 当日新鲜（`meta.as_of == 今天`，或 `manifest.built_date == 今天` 且 `meta.as_of` 为近期交易日） ② 覆盖 `--period` ③ 目标需求单 0 ERROR**；全满足即毫秒级复用（返回 `"reused": true`），否则走 L1/增量 K 线热缓存重建；用户要求强制重拉或新财报发布时加 `--refresh`。

| 生产者交付物 / 字段 | 下游消费方式（零耦合交接） |
|---|---|
| `bundle.json` | 分别喂给 `../earnings-teardown/scripts/calc_verify.py`、`../risk-scan/calculators/run_bundle.py`、`../3r-framework/scripts/run_3r_check.py`，并在分析前跑各自 `validate_market.py` |
| `*_manifest.json` → `ir_materials.company_dir_name` | 拼装 `IR_MATERIALS/<company_dir_name>` 传给 `../earnings-teardown/scripts/accept_report.py --transcripts-dir` |
| `*_manifest.json` → `transcript_index` | 定位电话会 `Prepared Remarks` / `Q&A` 段落与行号，供拆解 / 3R 核验管理层表述 |
| `*_manifest.json` → `reconciliation_warnings` & `bundle.issues` | 提示 L1/L2 偏差 >2% 科目与客观缺口，由下游按各自需求单「缺失处置」规则降级或解释 |

## 五、核心数据纪律（硬红线）

1. **一手优先、不可降级（Filings-First）**：财务科目以 **L1 财报原件**（CNINFO / HKEX 全三大表解析 + SEC XBRL `anchor: "section"`）为核心真源，**L1.5 电话会**（`transcript_index`）提供管理层口径定位，**L2 结构化源**（westock / hithink）退居行情序列与缺口兜底；L1 覆盖 L2 且偏差 >2% 时写入 `reconciliation_warnings`，永不接受 L3 媒体转述充当财报科目。
2. **不复权真实成交价**：`market_series.close` 与估值分位序列一律使用 `fq="none"`（不复权真实成交价）；前复权/后复权（`qfq` / `hfq`）会扭曲历史价格与股息基数，禁止进入 `market_series`。
3. **港股本位币归位与防 HKD 污染**：港股中概/红筹常见财报本位币为 `CNY` 或 `USD`、行情交易币种为 `HKD`。V2 自动从港股年报声明检测真实本位币（如 `CNY`），丢弃跨币种折算的 HKD L2 数值以防污染；`meta.currency` 与 `meta.quote_currency` 严格分离，跨币种 `pe_ttm` 自动经 `fx_direct` 折算，禁止把 HKD 市值直接除以 CNY 利润。
4. **`0.0` 与 `null` 严禁混淆**：`0.0` 表示已核实为零（映射层显式标 `asserted_zero: true`），`null` 表示取不到并登记到 `issues`；费用与现金流出类科目统一归一化为正值，净现金流保留原符号。
5. **逐点 `pe_ttm` 严格披露日闸门**：每个交易日 `d` 仅使用 `disclosed_at <= d` 的已披露财报计算严格滚动 TTM（`FY{y-1} + P - P_{y-1}`），严禁偷看未来财报（look-ahead bias）。

## 六、配置、存储与变更门禁

- **配置优先级**：CLI 参数 > 环境变量（`IR_MATERIALS` / `INVEST_DB_ROOT` / `DATA_PIPELINE_CACHE_DIR` / `LOCAL_PROXY` / `HITHINK_FINANCE_API_KEY` / `MCP_HEXIN_IFIND_GLOBAL_STOCK_API_KEY` / `SEC_USER_AGENT`）> 本地配置文件 > 默认路径（详见 `references/providers.md` 与 `references/storage-layout.md`）。
- **门禁自检**：修改本 skill 代码或文档后，必跑：
  ```bash
  uv run --project skills/data-pipeline pytest skills/data-pipeline/tests/ -q
  python3 skills/data-pipeline/scripts/check_paths.py --all-docs
  ```
- 文档与脚本中严禁出现本机家目录或绝对路径，受 `../invest-shared/tests/test_repo_hygiene.py` 机械守门。
