# V2 Filings-First 四层架构与扩展契约

> 对应源码目录：`scripts/core/`、`scripts/providers/`、`scripts/builders/`、`scripts/storage/`、`scripts/tools/`、`scripts/bench_pipeline.py`。

## 一、V2 核心反转：Filings-First 与总体分层

V2 将数据层级彻底反转为 **Filings-First（L1 财报核心 → L1.5 电话会 → L2 结构化退居行情与兜底）**：

- **L1 财报核心**：
  - 美股 `sec_xbrl`（SEC EDGAR Company Facts）直接输出 `tier: "L1"`、`anchor: "section"`；
  - A/H 股由 `scripts/builders/filing_fetcher.py` 并发补采缺失原件，经 `scripts/builders/filings_fallback.py` 执行**全三大表 L1 解析**，并通过 `scripts/builders/l1_cache.py`（`L1ParseCache`）按文件指纹 `(abs_path, mtime_ns, size, parser_version)` 持久化缓存至 `<cache_dir>/l1_parsed/`；
  - **港股原币自动识别与防 HKD 污染**：`detect_filing_currency()` 从港股年报自动识别真实本位币（如 `CNY`/`USD`），当 L2 源（如 `westock`）返回按期末汇率折算的 `HKD` 财务表时，自动丢弃跨币种 L2 数值，仅保留 L1 原币 + 恒等式派生 + 行情序列；
  - **L1 vs L2 对账告警**：`_apply_l1_filings_first()` 以 L1 覆盖 L2，对同币种下相对偏差 >2% 的科目自动记录到 `manifest.json` 的 `reconciliation_warnings`（港股 CapEx 口径差异除外）。
- **L1.5 电话会**：`build_bundle()` 默认自动补采缺失期次电话会纪要（`--no-auto-transcript` 可关闭），并由 `scripts/builders/transcript_indexer.py` 扫描本地 `.md`/`.txt` 纪要定位 `Prepared Remarks` 与 `Q&A` 起始行号，输出 `manifest.json` 的 `transcript_index`。
- **L2 结构化退居行情与兜底**：`westock` / `hithink` 等 L2 源主要承担不复权行情、K 线、公告事件、公司画像及 L1 未覆盖科目的补位。

```text
Layer 1: Fetch 信封层 (scripts/core/ + scripts/providers/)
  ├── 14 个 provider 适配器 → 统一产出 Envelope（共享 httpx 连接池）
  ├── FallbackEngine：先问 provider.supports() 能力 → 瞬态重试 (0.5s, 1.5s) → 结构校验 → 失败自动降级下一源
  ├── 能力不匹配（如把 hk00700 交给 cninfo）直接跳过，不记 degraded、不中断链
  └── 旁路能力：DiskCache（分层 TTL：profile 30 天 / 其余自然日 + K 线增量拼接）、SidecarProvider、InvestDbStore
            │
            ▼
Layer 2: Normalize / L1 优先解析层 (scripts/builders/field_mapper.py + filings_fallback.py + l1_cache.py + filing_fetcher.py + transcript_indexer.py)
  ├── L1 原件补采与全三大表解析：A/H 股并发下载 + 多核 PDF→TXT + L1ParseCache 指纹缓存；美股 sec_xbrl 直标 L1 (anchor="section")
  ├── 港股原币自动检测（detect_filing_currency）与跨币种 HKD L2 隔离；L1 覆盖 L2 并输出 >2% reconciliation_warnings
  ├── L1.5 电话会索引（transcript_indexer.py）定位 Prepared Remarks / Q&A 行号
  └── L2 兜底映射：对照 ../invest-shared/standard-fields.json（82 项标准字段），执行防毒拦截 + 市场互斥 + 符号/量级归一（{ccy}_mn）
            │
            ▼
Layer 3: Bundle 构建层 (scripts/builders/bundle_builder.py + market_series.py + companion.py)
  ├── financials 多源并发拉取与逐字段合并（FINANCIALS_CHAINS：CN=westock→hithink，HK=westock，US=sec_xbrl→westock）
  ├── 恒等式派生（少数股东损益/权益、所得税、总负债）+ A 股股本派生 + 期末股本代理
  ├── 拼装 bundle.json（meta / fields / disclosures / market_series / issues），支持 --symbols 多标的并发构建
  ├── market_series.close（fq="none" 不复权 + 增量拼接）与 pe_ttm（逐点 disclosed_at <= d 闸门 + 跨币种汇率折算）
  ├── 拼装 companion manifest.json（events / ir_materials / transcript_index / fx / invest_db / fallback_notes / reconciliation_warnings）
  └── 调用 ../invest-shared/scripts/validate_bundle.py 按目标 skill 市场需求单自检
            │
            ▼
Layer 4: Storage 持久化层 (scripts/storage/ir_materials.py + scripts/storage/invest_db.py)
  ├── IrMaterialsStore：多核并行 PyMuPDF PDF→TXT（batch_pdf_to_txt）与 html2text 原子转写与检索
  └── InvestDbStore：append-only 月度 envelope_log、原子写 bundles/、只读盘点 disclosures/
```

配套工具与基准脚本位于 `scripts/tools/` 与 `scripts/bench_pipeline.py`：
- `scripts/tools/quote_verify.py`：核验 Markdown 报告中的逐字引用是否在本地原件 / `invest-db` 中真实存在。
- `scripts/tools/research_diff.py`：基于 `invest-db` 归档的研报信封计算一致预期与目标价变动 diff。
- `scripts/bench_pipeline.py`：端到端及分阶段（`financials` / `quote` / `kline` / `events` / `profile` / `fx`）延迟基准脚本，支持冷态（`--no-cache`）与热态对比。

## 二、V2 五项性能优化

| # | 优化项 | 实现位置 | 机制 |
|---|---|---|---|
| 1 | 共享 `httpx` 连接池 | `scripts/core/http_client.py` | 按 `(use_proxy, proxy)` 复用线程安全全局 `httpx.Client`（`max_connections=32, max_keepalive_connections=16`），进程退出 `atexit` 自动清理，避免每次请求重建 TLS 握手 |
| 2 | `westock` 直调本地二进制 + 三表并发 | `scripts/providers/westock.py` | 优先解析 `WESTOCK_CMD` 或 `$HOME/.npm/_npx` 中匹配版本（`1.0.5`）的已缓存可执行文件，跳过 `npx` 冷启动；三大表（利润/资产负债/现金流）经 `ThreadPoolExecutor` 并发拉取 |
| 3 | 分层 TTL + K 线增量拼接 | `scripts/core/cache.py`、`scripts/builders/bundle_builder.py` | `profile` 域启用 30 天 TTL（`DOMAIN_TTL_DAYS`），其余域维持自然日 TTL；`_fetch_kline_incremental()` 在旧 K 线缓存过期时仅拉增量交易日并去重拼接 |
| 4 | 多核并行 `pymupdf` PDF→TXT | `scripts/storage/ir_materials.py`、`scripts/builders/filing_fetcher.py` | `IrMaterialsStore.batch_pdf_to_txt()` 通过 `ProcessPoolExecutor` 跨核转写多份 PDF，受限环境下自动退回串行 |
| 5 | `build --symbols` 多标的并发 | `scripts/builders/bundle_builder.py`、`scripts/data_pipeline.py` | `build_bundles_many()` 使用 `ThreadPoolExecutor(max_workers=--workers)` 并发构建多只标的，单标的内各域（`financials` / `quote` / `kline` / `events` / `profile` / 投机 `fx`）亦并发拉取 |

## 三、核心协议（`scripts/core/protocol.py`）

### 1. `Envelope` 统一信封

所有域（`financials` / `derived` / `quote` / `kline` / `filings` / `events` / `research` / `transcript` / `fx` / `profile`）均返回同一结构：

| 字段 | 类型 | 含义 |
|---|---|---|
| `domain` | `str` | 数据域名称 |
| `symbol` | `str` | 规范化代码（如 `600519.SH`、`00700.HK`、`AAPL`、`fxHKDCNY`） |
| `provider` | `str` | 实际命中并校验通过的 provider 名称 |
| `data` | `Any` | 域内结构化载荷 |
| `as_of` | `Optional[str]` | 数据截至日期（`YYYY-MM-DD`） |
| `ccy` | `Optional[str]` | 标价币种代码（`CNY` / `HKD` / `USD` 等） |
| `degraded_from` | `list[str]` | 降级链路记录（上游失败源及原因，按尝试顺序） |
| `notes` | `list[str]` | 补充说明（如 `all_providers_failed` 或口径提示） |

### 2. 三种 Provider 协议

- **`Provider`**：基础单标的协议，`fetch(domain, symbol, **params) -> Envelope`。
- **`BatchProvider`**：批量拉取协议，`fetch_many(domain, symbols, **params) -> dict[str, Envelope]`，供 `FallbackEngine.get_many()` 批量命中后只对缺失/失败标的继续降级。
- **`SidecarProvider`**：侧信道协议，`fetch_with_sidecars(domain, symbol, **params) -> tuple[Envelope, list[Envelope]]`（例如 `westock` 拉 `quote` 时顺带产出 `kline` 侧信道信封，校验通过后自动写入缓存与归档）。

### 3. 错误分类与重试策略（`scripts/core/engine.py`）

- **`CallerError`**：参数/调用方错误，**快速失败，不重试也不降级**。
- **瞬态异常**：`TimeoutError`、`ConnectionError`、`httpx.TimeoutException`、`httpx.NetworkError`、`httpx.RemoteProtocolError`、HTTP `408/429/500/502/503/504`、非路径类 `OSError`。执行 `RETRY_BACKOFF = (0.5, 1.5)` 两次退避重试。
- **非瞬态异常或信封校验失败**：立即记录到 `degraded_from`，切换路由链中的下一个 provider。
- **全链失败**：向 `InvestDbStore` 归档一条 `provider="none"`、`notes=["all_providers_failed"]` 的审计信封，并抛出 `RuntimeError`。

## 四、缓存与信封校验

- **分层 TTL 磁盘缓存**（`scripts/core/cache.py`）：按 `cache_dir/{domain}/{sha256}.json` 原子写入；`profile` 域 TTL 为 30 天（`DOMAIN_TTL_DAYS`），其余域当日自然日有效，K 线跨日过期时支持从旧缓存增量拼接新交易日；`filings` 与 `transcript` 域跳过磁盘缓存（由 `IrMaterialsStore` 持久化原件）。各域仅将白名单参数纳入哈希键（见 `KEY_PARAMS`），避免无关参数穿透缓存。
- **L1 解析结果持久化缓存**（`scripts/builders/l1_cache.py`）：按 `cache_dir/l1_parsed/{sha256[:32]}.json` 原子写入，每次加载校验 `(abs_path, mtime_ns, size, parser_version)`，原件未改且解析器版本不变时毫秒级命中。
- **信封结构校验**（`scripts/core/validator.py`）：`FallbackEngine` 在接收任意 provider 返回后立即运行 `check_envelope(domain, env.to_dict())`；校验不通过视同该源失败并触发降级，防止脏数据污染缓存或归档。

## 五、扩展方式

1. **新增数据源适配器**：在 `scripts/providers/` 下实现 `Provider`（可选实现 `BatchProvider` / `SidecarProvider`），并在 `scripts/providers/registry.py` 的 `build_providers()` 与 `DOMAIN_CHAINS` 注册（详见 `references/providers.md`）。
2. **新增 L1 原文回退规则**：在 `scripts/builders/filings_fallback.py` 的表驱动规则（`CN_EXTRACTION_RULES` / `HK_CAPEX_LINE_PATTERNS`）追加正则与段落提示，无需改动 `bundle_builder.py` 主流程。
3. **新增下游消费 skill**：只要目标 skill 在同级目录提供各自的需求单（参照 `../earnings-teardown/data-requirements.md` 与分市场 `markets/{cn,hk,us}/requirements.md`），在 `scripts/builders/bundle_builder.py` 的 `TARGET_SKILLS_MAP` 登记即可一键参与 `build --target` 校验。

## 六、一站式备料通道（`prepare` → `ir-materials` + `bundle.json`）

`scripts/builders/material_preparer.py`（`prepare_materials` / `prepare_materials_many`）默认执行两阶段全量备料，传 `with_bundle=False`（CLI `--materials-only`）时降级为纯原件通道：

1. **阶段一 · `ir-materials` 全量备料**：
   - **三市场与三档范围**：支持 `latest`（最新年报+最新定期；港股主动探测 Q3 并判无季报公司为 `not_available`）、`recent`（默认 3 年年报+近一年定期）、`full`（默认 10 年）。美股通过 `SecEdgarProvider` `offset` 逆序拉取最近 `10-K`/`10-Q`，天然兼容非 12 月财年，并限制 SEC 并发 `max_workers <= 2`。
   - **公告与电话会联动**：并发获取 `events` 落盘 `notices_index.json`（A 股另按关键词并发拉取关键公告 PDF 并排入批量 `batch_pdf_to_txt`；兜底落入 `westock` `notice_list` 时记为 `not_available`）；依据最新已核实报告期拉取并索引电话会至 `transcript_index`。
2. **阶段二 · `bundle.json` 复用或构建 + `invest-db` 持久化**：
   - 默认（`with_bundle=True`, `reuse=True`, `save_db=True`）先调 `check_reusable_bundle` 快检今日有效包，未命中时调 `build_bundle(..., auto_fetch_transcript=False)` 构建并校验（仅当 `scope != "latest"` 且 `bundle_years > phase1_years` 时开启 `auto_fetch_filings` 补齐更早期年报），写入 `invest-db` 及可选 `--out`。
   - **纯原件隔离模式（`--materials-only` / `with_bundle=False`）**：强制 `use_archive=False`，跳过阶段二，绝不写入 `db_root`（`bundles/`、`envelope_log/`）。
3. **总索引与优雅降级**：汇总（含 `bundle` 结果摘要）原子写入 `{ir_root}/{canon}/materials_index.json`；`classify_fetch_error` 区分客观缺期（`not_available`）与网络/参数故障（`failed`），非关键缺期不影响退出码 `0`。
