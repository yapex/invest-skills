# 本地存储布局与文件命名约定

> 对应源码：`scripts/storage/ir_materials.py`、`scripts/storage/invest_db.py`、`scripts/core/cache.py`、`scripts/builders/l1_cache.py`。

本管线维护三类本地目录，均通过环境变量或 CLI 参数（`--ir-root` / `--db-root` / `--cache-dir`）可配置，代码中不写死本机家目录路径。

## 一、`ir-materials`（一手原件与电话会仓）

由 `IrMaterialsStore` 管理，默认根目录 `$HOME/workspace/ir-materials`（环境变量 `IR_MATERIALS`）。

```text
<ir_root>/
└── <canonical>/                  # 一律按规范化代码落目录：sh600519 / sz000333 / hk00700 / hk02020 / usAAPL
    │                             # 早期裸代码目录（600519/）会被原位复用，新下载不再产生
    ├── <code>_<名称>_<year>_<kind>.pdf   # 交易所官方下载原件（A 股 CNINFO / 港股 HKEX）
    │                                     # kind ∈ an(年报) / ir(中报) / q1|q3(季报) / semiannual
    ├── <同前缀>.txt                       # PyMuPDF 逐页提取的 UTF-8 纯文本（同目录同名）
    ├── <ticker>_<name>_<year>_an.html     # 美股 SEC EDGAR 原始 HTML
    ├── <同前缀>.txt                       # html2text 清洗后的 UTF-8 纯文本
    ├── <code>_<名称>_<year>_notice_<kw>.pdf/.txt  # A 股关键公告（由 prepare 按关键词拉取）
    ├── notices_index.json                 # prepare 写入的近期公告列表索引
    ├── materials_index.json               # prepare 写入的全量备料汇总索引（含 latest_filing 等）
    └── transcripts/              # 电话会逐字稿与 IR 投资者关系纪要独立子目录
        └── <period>_*.txt        # 支持 .txt / .md / .pdf / .html / .htm 检索
```

### 原件转写与写入规范

- **原子写入**：先写同目录隐藏临时文件 `.{name}.tmp.{pid}.{tid}`，`flush` + `fsync` 后 `os.replace()` 原子替换，避免中断留下半截文本。
- **多核并行转写与扫描件拦截**：`pdf_to_txt()` 与多核并行批量版本 `batch_pdf_to_txt()`（`ProcessPoolExecutor`，受限环境自动退回串行）默认校验 `min_pages >= 1` 与非空白字符数 `min_chars >= 50`，不足直接抛出 `ValueError`，防止把纯图片扫描件静默转成空 TXT 误导下游。
- **财报与电话会隔离**：`find_filings()` 自动跳过 `transcripts/` 子目录，只检索 `.pdf/.txt/.html/.htm`；`find_transcripts()` 仅检索 `transcripts/` 下文件。

## 二、`invest-db`（信封审计日志与 Bundle 仓）

由 `InvestDbStore` 管理，默认根目录 `$HOME/workspace/invest-db`（环境变量 `INVEST_DB_ROOT`）。

```text
<db_root>/
├── envelope_log/                 # 追加式月度 JSONL 审计日志（按 UTC 年月分片）
│   └── YYYY-MM.jsonl             # 每行一条紧凑 JSON 信封，附加 _archived_at 时间戳
└── <code>/                       # 按裸代码分目录（如 600519 / 00700 / AAPL）
    ├── disclosures/              # 【只读铁律】外部或历史入库的披露摘要，本管线只扫描不写删
    ├── quotes/                   # 历史行情快照（只读盘点）
    ├── snapshots/                # 历史综合快照（只读盘点）
    └── bundles/                  # prepare 默认写入（--no-save-db / --materials-only 可跳过）或 build --save-db 原子写入的产物
        ├── <period>.json         # 符合 ../invest-shared/data-bundle.md 契约的 bundle.json
        └── <period>_manifest.json # 随包非标量材料清单（示例见 examples/sample-manifest.json）
```

### 写入边界与只读铁律

1. **只读 `disclosures/` 铁律**：`InvestDbStore` 仅在 `read_inventory()` 中只读列举 `disclosures/`、`quotes/`、`snapshots/`、`bundles/` 文件清单供 `manifest.json` 索引；**严禁修改、覆写或删除 `disclosures/` 下的既有入库记录**。
2. **`envelope_log` 追加归档**：
   - 自动跳过 `filings` 与 `transcript` 域（避免把大体积原件文本塞进 JSONL 日志）；
   - 归档属于旁路审计，遇到磁盘 I/O 错误仅向 `stderr` 打印 warning，**不中断主取数流程**；
   - 支持按 `symbol`、`domain`、`date` 前缀离线回溯查询（`query_envelopes()`）。
3. **`bundles/` 原子写入**：`save_bundle()` 与 `save_manifest()` 均采用同目录临时文件 + `fsync` + `os.replace()` 原子落盘；`prepare` 默认自动保存至 `invest-db`（可由 `--no-save-db` / `--materials-only` 关闭），`build` 在显式传入 `--save-db` 时写入。

## 三、磁盘缓存（`cache_dir`）

由 `DiskCache` 与 `L1ParseCache` 共同管理，默认根目录 `$HOME/.cache/invest_data`（环境变量 `DATA_PIPELINE_CACHE_DIR`）。

```text
<cache_dir>/
├── sec_company_tickers.json      # SEC Ticker → CIK 映射缓存（TTL 7 天）
├── l1_parsed/                    # L1 原件解析结果持久化缓存（L1ParseCache，按文件指纹与解析器版本校验）
│   └── <sha256[:32]>.json        # 校验 (abs_path, mtime_ns, size, parser_version)，原件未变即毫秒命中
└── <domain>/
    └── <sha256>.json             # 分层 TTL 信封缓存：profile 30 天，其余当日自然日有效（--refresh 强制穿透）
```

- **信封缓存键**：包含 `domain`、`symbol`、该域白名单参数（`KEY_PARAMS`，含 `years`）以及 **provider 链**（`provider`）。缺了 `provider` 或 `years` 会让不同源/不同窗口共用一条缓存（实测：多源合并时第二个源读到了第一个源的包）。
- **分层 TTL 与 K 线增量拼接**：`profile` 域在 `DOMAIN_TTL_DAYS` 中配置为 30 天有效；其余域跨自然日过期；`kline` 跨日过期时优先保留旧缓存并只拉增量交易日去重拼接。
- **`l1_parsed/` 指纹缓存**：`L1ParseCache` 原子落盘单份原件的全三大表提取结果，文件修改时间/大小或 `parser_version` 变化时自动失效重算。
- `filings` 与 `transcript` 域不进 `DiskCache`，由 `ir-materials` 长期留存原件。
