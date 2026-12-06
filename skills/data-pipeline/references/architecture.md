# V2 Filings-First 四层架构与扩展契约

> 源码：`scripts/core/`、`scripts/providers/`、`scripts/builders/`、`scripts/storage/`、`scripts/tools/`、`scripts/bench_pipeline.py`。

## 一、V2 分层（L1 → L1.5 → L2）

1. **Fetch 层**（`core/` + `providers/`）：14 provider 产出统一 `Envelope(domain, symbol, provider, data, as_of, ccy, degraded_from, notes)`，共享 `httpx` 连接池；`FallbackEngine` 查 `supports()` → 瞬态重试 → 结构校验 → 降级，旁路写分层 `DiskCache` 与 `InvestDbStore`。
2. **Normalize / L1 优先层**（`builders/`）：
   - 美股 `sec_xbrl` 直标 `tier="L1"`, `anchor="section"`；A/H 股由 `filing_fetcher.py` 并发补采并由 `filings_fallback.py` 全三大表解析，缓存于 `<cache_dir>/l1_parsed/`（`L1ParseCache` 校验 `(abs_path, mtime_ns, size, parser_version)`）。
   - `detect_filing_currency()` 检测港股原币（`CNY`/`USD`），丢弃跨币种折算 HKD L2 数值。`_apply_l1_filings_first()` 以 L1 覆盖 L2，偏差 >2%（港股 CapEx 差异除外）写入 `manifest.json` 的 `reconciliation_warnings`。
   - L1.5 电话会由 `transcript_indexer.py` 定位 `Prepared Remarks` / `Q&A` 起始行号写入 `transcript_index`。
   - L2 映射 `../invest-shared/standard-fields.json`（82 项）补缺与行情，其余由恒等式派生。
3. **Bundle 层**（`bundle_builder.py` / `market_series.py` / `companion.py`）：按 `FINANCIALS_CHAINS` 并发逐字段合并，拼装 `bundle.json`（`fq="none"` 收盘价 + 严格 `disclosed_at <= d` 闸门 `pe_ttm`）与 `manifest.json`，调用 `../invest-shared/scripts/validate_bundle.py` 校验；支持 `--symbols` 并发构建。
4. **Storage 层**（`ir_materials.py` / `invest_db.py`）：原子写原件文本/bundles、月度 `envelope_log`、只读扫描 `disclosures/`。

配套工具：`scripts/tools/quote_verify.py`（逐字引文核验）、`scripts/tools/research_diff.py`（一致预期 diff）、`scripts/bench_pipeline.py`（冷/热延迟基准）。

## 二、五项性能优化

1. **共享 `httpx` 连接池**（`core/http_client.py`）：按 `(use_proxy, proxy)` 复用（`max_connections=32, max_keepalive_connections=16`），`atexit` 清理。
2. **`westock` 直调 + 三表并发**（`providers/westock.py`）：优先本地缓存可执行文件跳过 `npx`，三表并发拉取。
3. **分层 TTL + K 线增量拼接**（`core/cache.py`、`bundle_builder.py`）：`profile` 30 天 TTL、其余自然日；`_fetch_kline_incremental()` 过期只拉增量交易日。
4. **多核 PDF→TXT**（`ir_materials.py`、`filing_fetcher.py`）：`batch_pdf_to_txt()` 用 `ProcessPoolExecutor`，受限自动退回串行。
5. **多标的与单标的多域并发**（`bundle_builder.py`、`data_pipeline.py`）：`build_bundles_many()` 并发多标的，单标的内各域并发。

## 三、核心协议与重试（`core/protocol.py` / `core/engine.py`）

- **Provider 协议**：`Provider.fetch()`、`BatchProvider.fetch_many()`、`SidecarProvider.fetch_with_sidecars()`（如 `westock` 拉 `quote` 附带 `kline`）。
- **错误与重试**：`CallerError` 立即失败；瞬态异常（`TimeoutError`/`ConnectionError`/`httpx.TimeoutException`/`httpx.NetworkError`/`httpx.RemoteProtocolError`/HTTP `408,429,500,502,503,504`/非路径 `OSError`）按 `RETRY_BACKOFF=(0.5, 1.5)` 重试两次；非瞬态或 `check_envelope` 失败记 `degraded_from` 并切换源；全链失败写 `provider="none"` 审计信封并抛 `RuntimeError`。
- **缓存隔离**：按 `cache_dir/{domain}/{sha256}.json` 存白名单参数哈希键（`KEY_PARAMS`），`filings`/`transcript` 不进 `DiskCache`。

## 四、扩展方式

- **新 Provider**：在 `scripts/providers/` 实现协议与 `supports()`，在 `registry.py` 的 `build_providers()`、`DOMAIN_CHAINS`（及 `FINANCIALS_CHAINS`）注册。
- **新 L1 规则**：在 `filings_fallback.py` 的 `CN_EXTRACTION_RULES` / `HK_CAPEX_LINE_PATTERNS` 追加。
- **新消费 skill**：在同级提供各自需求单（参照 `../earnings-teardown/data-requirements.md` 与 `markets/*/requirements.md`），并在 `bundle_builder.py` `TARGET_SKILLS_MAP` 登记。

## 五、一站式备料通道（`prepare` → `scripts/builders/material_preparer.py`）

1. **阶段一 · `ir-materials` 全量备料**：支持 `latest`（港股探测 Q3 无季报记 `not_available`）/ `recent`（3 年）/ `full`（10 年）；美股 `SecEdgarProvider` 逆序拉取并限 `max_workers <= 2`；并发拉 `events` 写 `notices_index.json`（A 股加拉关键公告 PDF 转 TXT），并拉取索引电话会。
2. **阶段二 · `bundle.json` 复用或构建**：默认先 `check_reusable_bundle` 快检今日包，未中则调 `build_bundle(..., auto_fetch_transcript=False)` 落盘 `invest-db` 及 `--out`。传 `--materials-only`（`with_bundle=False`）强制 `use_archive=False`，零写 `db_root`。
3. **索引与降级**：汇总写 `{ir_root}/{canon}/materials_index.json`；`classify_fetch_error` 区分 `not_available` 与 `failed`，非关键缺期仍 exit 0。
