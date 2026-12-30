# 本地存储布局与命名约定

> 源码：`scripts/storage/{ir_materials,invest_db}.py`、`scripts/core/cache.py`、`scripts/builders/l1_cache.py`。均可通过 CLI（`--ir-root`/`--db-root`/`--cache-dir`）或环境变量覆写。

## 一、`ir-materials`（`IR_MATERIALS`，默认 `$HOME/workspace/ir-materials`）

```text
<ir_root>/<canonical>/             # sh600519 / hk00700 / usAAPL（兼容旧裸码目录）
├── <code>_<名称>_<year>_<kind>.pdf/.txt  # A/H 原件与 PyMuPDF 文本（kind: an/ir/q1/q3/semiannual）
├── <ticker>_<name>_<year>_an.html/.txt   # 美股 10-K/20-F/10-Q 与 html2text 文本
├── <code>_<名称>_<year>_notice_<kw>.pdf/.txt  # A 股关键公告（prepare 拉取）
├── notices_index.json & materials_index.json
└── transcripts/<period>_*.{txt,md,pdf,html,htm}
```

- **写入与隔离**：临时文件 + `fsync` + `os.replace()` 原子落盘；启用 `mineru_service`（默认 `http://127.0.0.1:8792`，pytest 下默认关闭）时 PDF 优先转写为带 `<!-- page: N -->` 标记的同名 `.md`（兼容保留存量 `.txt`），服务离线自动降级 PyMuPDF；`pdf_to_md()` / `pdf_to_txt()` 强制 `min_pages >= 1` 与非空白 `>= 50` 字符防扫描空转；`find_filings()` 跳过 `transcripts/`，`find_transcripts()` 仅扫 `transcripts/`。
- **读取优先级**：`filings_fallback._pick_filing_for_period()` 优先选 `.md`（自动解包 Markdown/HTML 表格为逐行文本），回退存量 `.txt`。

## 二、`invest-db`（`INVEST_DB_ROOT`，默认 `$HOME/workspace/invest-db`）

```text
<db_root>/
├── envelope_log/YYYY-MM.jsonl     # append-only 月度审计日志（跳过 filings/transcript，I/O 错仅 warn）
└── <code>/                        # 裸代码目录（600519 / 00700 / AAPL）；盘点与 disclosures 发现同步兼容 <canonical>/（如 sh600519/）
    ├── disclosures/               # 【只读铁律】本管线只扫描清单并输出 manifest.disclosure_line_audit 漂移审计，严禁修改/覆写/删除
    ├── quotes/ & snapshots/       # 只读盘点
    └── bundles/<period>.json & <period>_manifest.json  # prepare 默认写（--materials-only/--no-save-db 跳过）；build 传 --save-db 写
```

## 三、缓存（`DATA_PIPELINE_CACHE_DIR`，默认 `$HOME/.cache/invest_data`）

- `sec_company_tickers.json`（TTL 7 天）、`l1_parsed/<sha256[:32]>.json`（校验 `(abs_path, mtime_ns, size, parser_version)`）、`{domain}/{sha256}.json`（`profile` 30 天 TTL，其余自然日，`kline` 跨日增量拼接；`KEY_PARAMS` 含 `years` 与 `provider` 防串源；`--refresh` 穿透；`filings`/`transcript` 不进 `DiskCache`）。
