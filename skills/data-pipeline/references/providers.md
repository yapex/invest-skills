# 数据源矩阵、路由链与凭据配置

> 对应源码：`scripts/providers/registry.py`、`scripts/core/config.py` 与 `scripts/providers/*.py`。

## 一、14 个 Provider 域 × 市场能力矩阵

| # | Provider 名 | 实现文件 | 支持域 | 覆盖市场 | 定位与特点 |
|---|---|---|---|---|---|
| 1 | `westock` | `scripts/providers/westock.py` | `financials` / `kline` / `quote` / `events` / `research` / `filings` / `profile` | CN / HK / US | L2 结构化与行情/画像源（优先直调本地缓存 `westock-data-skillhub@1.0.5` 二进制，无缓存时回落 `npx`，三表并发拉取）；A/H 全历史三表（**美股金额单位为百万美元，源内声明 `unit_scale=1e6`**）、US 近 7 年；`kline` 仅 `qfq/hfq`（`fq=none` 自动让位）；`quote` 带 `kline` 侧信道；`filings` 仅作 `notice` 兜底；`profile` 提供公司名/行业/上市日（30 天 TTL 缓存） |
| 2 | `sec_xbrl` | `scripts/providers/sec_xbrl.py` | `financials` | US（含中概 20-F） | SEC EDGAR XBRL Company Facts **L1 一手官方深历史**（10 年+），映射时直标 `tier: "L1"`、`anchor: "section"`；同时解析 `us-gaap` / `ifrs-full` / `dei`，按 `filed` 最新去重 |
| 3 | `hithink` | `scripts/providers/hithink.py` | `financials` / `quote` / `kline` | CN | 同花顺 REST（A 股**字段补齐主力**）；`financials` 同时取 **annual + quarterly** 两种口径并按期末日合并，提供 `TotalAssets` / `NetProfit` / `IncomeTaxExpense` / `CapEx` / `AccountsReceivable` 等结构化源缺项；仅映 `OperatingRevenue` 不冒充 `TotalOperatingRevenue`；`kline` 支持 `none/qfq/hfq` 及 9 年分段翻页 |
| 4 | `calc_from_raw` | `scripts/providers/calc.py` | `derived` | CN / HK / US | 引擎内建派生源：拉取 `financials` 原始三表自算年频比率序列，兼容非 12-31 财年及美股单季 4 季滚动累加 |
| 5 | `tencent_qt` | `scripts/providers/quote_direct.py` | `quote` | CN / HK | 腾讯 `qt.gtimg.cn` 直连（GBK 解码，无代理）；港股市值取 `[44]`（避开 `[37]` 成交量坑） |
| 6 | `sina` | `scripts/providers/quote_direct.py` | `quote` | US | 新浪 `hq.sinajs.cn` 美股直连（36 字段格式，含现价/涨跌%/市值/EPS TTM/PE TTM） |
| 7 | `ifind_mcp` | `scripts/providers/ifind_mcp.py` | `quote` / `kline` | HK / US | 同花顺托管 MCP 链尾兜底；`kline` 仅 `fq=none`；港股转 4 位代码、美股 `.O`、自动剔除非交易日占位行 |
| 8 | `tencent_kline` | `scripts/providers/tencent_kline.py` | `kline` | CN / HK | 腾讯 `fqkline` 直连（无代理）；支持 `none/qfq/hfq`，单次 2000 根自动翻页（最多 8 页），美股自动让位 |
| 9 | `sina_us_kline` | `scripts/providers/sina_us_kline.py` | `kline` | US | 新浪美股不复权全历史日线直连（无代理）；仅服务 `fq=none`，请求复权时自动让位 |
| 10 | `cninfo` | `scripts/providers/cninfo.py` | `filings` | CN | 巨潮资讯网直连，下载 A 股年报/中报/季报/公告 PDF 并转写为 UTF-8 TXT（默认排除摘要/英文/取消/更正前） |
| 11 | `hkex` | `scripts/providers/hkex.py` | `filings` | HK | 港交所披露易直连，下载港股业绩公告/年报 PDF 并转写为 TXT |
| 12 | `sec_edgar` | `scripts/providers/sec_edgar.py` | `filings` | US | SEC EDGAR 直连，下载 10-K / 20-F / 10-Q HTML 原件（含最小体积门槛防空壳文件）并转写为 TXT |
| 13 | `transcript` | `scripts/providers/transcript.py` | `transcript` | CN / HK / US | 业绩电话会逐字稿与 IR 投资者关系纪要获取及本地 `ir-materials` 定位 |
| 14 | `fx_direct` | `scripts/providers/fx_direct.py` | `fx` | 跨境汇率 & 国债 | `fxUSDCNY`/`fxHKDCNY`/`fxEURCNY`/`fxJPYCNY`（中国货币网央行中间价优先 + 新浪外汇兜底，100JPY 折算 1JPY）；`fxCN10Y`（中债）/ `fxUS10Y`（美财政部 CSV） |

## 二、默认域路由链（`DOMAIN_CHAINS` 与 `FINANCIALS_CHAINS`）

`financials` 是**逐字段合并**而不是「首个非空即止」：三个源各自都缺科目（见下），`bundle build`
按市场优先级把每个源的信封分别映射后合并，先到先得、后到只补缺口。

| 市场 | `FINANCIALS_CHAINS` 优先级 | 为什么要合 |
|---|---|---|
| CN | `westock` → `hithink` | `westock` 明细最全但无 `TotalAssets` / `NetProfit` / 所得税 / CapEx；`hithink` 年报口径正好有这些合计项 |
| HK | `westock` | 结构化层只有一套词表（与 A 股完全不同）；`TotalAccountReceivable` 是毒字段、CapEx/股本/有息负债须回 L1 年报 |
| US | `sec_xbrl` → `westock` | `sec_xbrl` 是一手官方（含 filed 披露日）；`westock` 补齐 `Inventory` / `PPE` / `AccountsPayable` 等明细 |

其余域仍按「成功即止」降级：

| 域 | 默认降级顺序 | 说明 |
|---|---|---|
| `derived` | `calc_from_raw` | 一律从 `financials` 原始三表自算，不直接采信第三方预计算比率 |
| `quote` | `westock` → `tencent_qt` → `sina` → `hithink` → `ifind_mcp` | 批量或实时行情自动按市场支持度匹配并降级 |
| `kline` | `westock` → `tencent_kline` → `sina_us_kline` → `hithink` → `ifind_mcp` | 请求 `fq="none"` 时 `westock` 主动让位，A/H 落 `tencent_kline`，US 落 `sina_us_kline` |
| `filings` | `cninfo` → `hkex` → `sec_edgar` → `westock` | 按标的所属市场命中对应交易所官方站；`westock` 仅在 `kind="notice"` 时兜底 |
| `events` | `westock` | 风险事件（仅 A 股）与公告列表 |
| `research` | `westock` | 研报列表（A 股）、一致预期（A/H）、评级与趋势（HK/US） |
| `transcript` | `transcript` | 电话会逐字稿与 IR 纪要 |
| `fx` | `fx_direct` | 汇率与 10 年期无风险利率 |
| `profile` | `westock` | 公司名 / 行业 / 上市日（`meta.company` 来源） |

## 三、环境变量与凭据配置（`scripts/core/config.py`）

加载优先级：**CLI 覆写参数 > 环境变量 > 本地配置文件 > 默认值**。

| 配置项 | 环境变量 | 本地文件回退 | 默认值 / 说明 |
|---|---|---|---|
| `ir_root` | `IR_MATERIALS` | — | `$HOME/workspace/ir-materials`（一手财报与电话会目录） |
| `db_root` | `INVEST_DB_ROOT` | — | `$HOME/workspace/invest-db`（信封归档与 bundle 仓） |
| `cache_dir` | `DATA_PIPELINE_CACHE_DIR` | — | `$HOME/.cache/invest_data`（自然日磁盘缓存） |
| `proxy` | `LOCAL_PROXY` | `$HOME/.config/local-proxy` | `None`（按需仅用于海外站如 SEC / 美财政部；国内站直连不走代理） |
| `hithink_api_key` | `HITHINK_FINANCE_API_KEY` | `$HOME/.config/invest/credentials.env` | `None`（未配置时 `hithink` 自动失败让位） |
| `ifind_api_key` | `MCP_HEXIN_IFIND_GLOBAL_STOCK_API_KEY` | `$HOME/.config/invest/credentials.env` | `None`（未配置时 `ifind_mcp` 自动失败让位） |
| `sec_user_agent` | `SEC_USER_AGENT` | — | `invest-data-pipeline research@example.com`（SEC EDGAR 必填合规 UA） |
| `westock_cmd` | `WESTOCK_CMD` | `$HOME/.npm/_npx` 缓存二进制 | 优先直调已缓存 `westock-data-skillhub@1.0.5` 可执行文件，未命中再回落 `npx -y westock-data-skillhub@1.0.5` |

此外，`invest-shared` 基础层默认按兄弟目录 `../invest-shared` 定位，异地部署可通过 `INVEST_SHARED_HOME` 覆盖。运行 `doctor` 子命令即可检查上述全部配置是否就绪（不回显密钥明文，仅输出布尔状态）。

## 四、新增 Provider 适配器指南

1. 在 `scripts/providers/` 新建模块，实现 `name: str` 与 `fetch(self, domain: str, symbol: str, **params) -> Envelope`；若支持批量或侧信道，分别实现 `fetch_many` / `fetch_with_sidecars`。
2. 遇到本源不支持的市场或参数（例如不支持 `fq="none"`），抛出普通 `ValueError` 或 `NotImplementedError` 交由 `FallbackEngine` 降级下一源；仅当调用方传入非法参数时抛出 `CallerError`。
3. 严禁把密钥、家目录路径硬编码进源码，一律从 `PipelineConfig` 读取；国内直连接口通过 `scripts/core/http_client.py` 显式传 `use_proxy=False`。
4. **实现 `supports(domain, symbol, **params)`**：引擎会先问能力再调用，能力不符直接跳过（不会把 `CallerError` 抛给调用方污染整条链）。`financials` 源还要在 `references/architecture.md` 的合并顺序里登记。
5. 在 `scripts/providers/registry.py` 的 `build_providers()` 注册实例，并将名称加入对应 `DOMAIN_CHAINS`（财务源另在 `FINANCIALS_CHAINS` 按市场排序）。
6. 在 `tests/` 补充离线单测（mock HTTP / subprocess，不依赖真实公网）并运行 `uv run --project skills/data-pipeline pytest skills/data-pipeline/tests/ -q`。
