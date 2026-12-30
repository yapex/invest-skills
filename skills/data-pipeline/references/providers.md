# 数据源矩阵、路由链与凭据配置

> 源码：`scripts/providers/registry.py`、`scripts/core/config.py`、`scripts/providers/*.py`。

## 一、14 Provider 矩阵

| # | Provider | 文件 | 支持域 | 市场 | 要点 |
|---|---|---|---|---|---|
| 1 | `westock` | `westock.py` | `financials`/`kline`/`quote`/`events`/`research`/`filings`/`profile` | CN/HK/US | L2 主力（直调缓存二进制或 `npx`，三表并发）；US `unit_scale=1e6`、仅 ~7 年；`kline` 禁 `fq=none`；`quote` 带 `kline` 侧信道；`profile` 30d 缓存 |
| 2 | `sec_xbrl` | `sec_xbrl.py` | `financials` | US(含 20-F) | SEC Company Facts **L1 深历史**（`tier="L1"`, `anchor="section"`），`us-gaap`+`ifrs-full`+`dei` |
| 3 | `hithink` | `hithink.py` | `financials`/`quote`/`kline` | CN | 同花顺 REST，取 annual+quarterly 补 `TotalAssets`/`NetProfit`/`IncomeTax`/CapEx/应收；仅映 `OperatingRevenue` |
| 4 | `calc_from_raw` | `calc.py` | `derived` | CN/HK/US | 原始三表自算年频比率（兼容非 12-31 与美股 4 季滚动） |
| 5 | `tencent_qt` | `quote_direct.py` | `quote` | CN/HK | 腾讯直连无代理；港股市值取 `[44]` |
| 6 | `sina` | `quote_direct.py` | `quote` | US | 新浪直连无代理 |
| 7 | `ifind_mcp` | `ifind_mcp.py` | `quote`/`kline` | HK/US | MCP 兜底，仅 `fq=none`，港转 4 位/美加 `.O` |
| 8 | `tencent_kline` | `tencent_kline.py` | `kline` | CN/HK | 无代理，`none`/`qfq`/`hfq`，2000 根翻页（≤8 页） |
| 9 | `sina_us_kline` | `sina_us_kline.py` | `kline` | US | 无代理，仅服务 `fq=none` |
| 10 | `cninfo` | `cninfo.py` | `filings`/`events` | CN | 巨潮 PDF→TXT 与 L1 全量公告分页（默认 `days=540`、`limit=150`；排除摘要/英文/更正前） |
| 11 | `hkex` | `hkex.py` | `filings`/`events` | HK | 披露易 PDF→TXT 与 L1 公告列表 |
| 12 | `sec_edgar` | `sec_edgar.py` | `filings`/`events` | US | SEC 10-K/20-F/10-Q HTML→TXT（防空壳阈值）及 `8-K`/`DEF 14A`/`10-K`/`10-Q`/`6-K` 等重大申报（Form 4/144 封顶 ≤5 条） |
| 13 | `transcript` | `transcript.py` | `transcript` | CN/HK/US | 电话会逐字稿/纪要与本地检索 |
| 14 | `fx_direct` | `fx_direct.py` | `fx` | 跨境/利率 | 货币网中间价+新浪兜底（100JPY→1JPY）；`fxCN10Y`/`fxUS10Y` |

## 二、路由链（`FINANCIALS_CHAINS` 与 `DOMAIN_CHAINS`）

- **`financials`（并发逐字段补缺合并）**：CN `westock → hithink`；HK `westock`（原币归位丢跨币种 L2，主体靠 L1 年报）；US `sec_xbrl → westock`。
- **其余域（成功即止降级）**：`derived`: `calc_from_raw`｜`quote`: `westock → tencent_qt → sina → hithink → ifind_mcp`｜`kline`: `westock → tencent_kline → sina_us_kline → hithink → ifind_mcp`（`fq=none` 跳过 `westock`）｜`filings`: `cninfo → hkex → sec_edgar → westock(notice)`｜`events`: `cninfo → hkex → sec_edgar → westock`（CN 主源 `cninfo` 时 best-effort 并入 `westock` `risk_events`）｜`research`/`profile`: `westock`｜`transcript`: `transcript`｜`fx`: `fx_direct`。

## 三、配置优先级（CLI > 环境变量 > 本地文件 > 默认）

| 配置 | 环境变量 | 本地回退 / 默认 |
|---|---|---|
| `ir_root` / `db_root` / `cache_dir` | `IR_MATERIALS` / `INVEST_DB_ROOT` / `DATA_PIPELINE_CACHE_DIR` | `$HOME/workspace/{ir-materials,invest-db}` / `$HOME/.cache/invest_data` |
| `proxy` | `LOCAL_PROXY` | `$HOME/.config/local-proxy`（仅海外站） |
| `hithink_api_key` / `ifind_api_key` | `HITHINK_FINANCE_API_KEY` / `MCP_HEXIN_IFIND_GLOBAL_STOCK_API_KEY` | `$HOME/.config/invest/credentials.env` |
| `sec_user_agent` / `westock_cmd` | `SEC_USER_AGENT` / `WESTOCK_CMD` | `invest-data-pipeline research@example.com` / `$HOME/.npm/_npx` 缓存二进制 |

`invest-shared` 异地用 `INVEST_SHARED_HOME`；`doctor` 输出各配置布尔状态。

## 四、新增 Provider 指南

在 `scripts/providers/` 实现 `name`、`fetch()`（可选 `fetch_many`/`fetch_with_sidecars`）及 `supports()`；不支持参数抛 `ValueError`/`NotImplementedError`（非法入参抛 `CallerError`）；禁硬编码密钥与家目录；国内站传 `use_proxy=False`；在 `registry.py` 注册并补离线 mock 单测。
