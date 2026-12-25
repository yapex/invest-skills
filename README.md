# invest-skills

投资分析 **agent skill** 仓库。七个 skill，一套数据契约（5 个轻量可移植的分析/估值/基础 skill + 1 个联网数据生产者 + 1 个时空胶囊刻意练习与回溯工作台）：

| skill | 做什么 | 运行环境 | 需求单（必需 / 可选字段） | `market_series` 行情序列 |
|---|---|---|---|---|
| [`skills/invest-shared`](skills/invest-shared/SKILL.md) | **基础层**：标准字段字典、数据包契约与校验器（含 `market_series` 日 / 周 / 月序列段）、判断准则、估值口径。纯 Python 标准库 | 通用（Python 3.10+，轻量依赖） | —（定义契约） | 定义契约 |
| [`skills/valuation`](skills/valuation/SKILL.md) | **独立估值引擎（v1.0.1）**：R1–R4 校准版 DCF + Reverse DCF + G3 三分式防守底座 + 历史 PE 分位唯一生产事实源（`3r-framework` 通过同级薄代理复用） | 通用（Python 3.10+，纯标准库） | —（复用 `bundle.json` / CLI 参数） | PE 分位用 `pe_ttm` |
| [`skills/earnings-teardown`](skills/earnings-teardown/SKILL.md) | **财报拆解（v4.0.0）**：议题优先级推进（核心结论→核心议题拆解→基本盘核查→论文式附录 3.1–3.3）+ 动态分析透镜 + 三层滚动窗口（1Q/TTM/2Y）+ 五恒等式硬闸/比率桥穿透、`adapters/` 硬触发器、L1.5 原文对账与 Q1–Q3/W1/W2（STE 100%）验收 | 通用（Python 3.10+，轻量依赖） | 35 / 25 | 不要求（只要 `as_of` 时点 `close`） |
| [`skills/risk-scan`](skills/risk-scan/SKILL.md) | **财报排雷（v2.0.2）**：统一自洽规则体系（Layer 0 硬伤+公告全量扫描 / M1–M5 五模块定量红旗+C1–C7 组合预警 / Layer 2 深度穿透 / 排险偿债），8 段 `run_bundle.py` 自动体检、`adapters/` 按需插件、结论前置 6 节骨架与 Q1–Q2/S2 实质门 | 通用（Python 3.10+，轻量依赖） | 42 / 36 | `close` ≥60 点，日 / 周 |
| [`skills/3r-framework`](skills/3r-framework/SKILL.md) | **3R v3.0 穿透与估值**：M0 + B1–B6（含 `pricing_power.py` B3 提价权检验）+ P1–P2 + V1（DCF + Reverse DCF）十年序列判卷，输出买入区间 + 卖出三线 + H1–H5 证伪表；行业/场景插件在 `adapters/`（含按需触发的 G3 `scripts/g3_valuation.py`）+ **可选离线出图**（`templates/charts/render_charts.py`，matplotlib） | 通用（Python 3.10+，轻量依赖） | 22 / 33 | `close` + `pe_ttm` 各 ≥60 点，日 / 周 / 月 |
| [`skills/data-pipeline`](skills/data-pipeline/SKILL.md) | **联网数据生产者（V2 Filings-First）**：L1 财报核心（CNINFO/HKEX 全三大表解析 + SEC XBRL L1 + 港股原币归位防 HKD 污染 + L1/L2 对账告警）→ L1.5 电话会索引 → L2 行情与兜底，支持 `--symbols` 并发构建与延迟基准，按契约产出 `bundle.json` + `manifest.json`，零 `acorn` 依赖 | **联网环境**（自带 `pyproject.toml` 由 `uv` 独立管理） | —（上游生产者） | 生产 `close`（不复权增量拼接）与 `pe_ttm` |
| [`skills/invest-rehearsal`](skills/invest-rehearsal/SKILL.md) | **刻意练习与自迭代工作台（v1.0.0）**：US/HK/CN 12 案例时空胶囊（Train 7 / Holdout 5）+ 动态 1–3 年观察 + 零未来泄密审计 + 非对称护城河评分 + 停步对齐 `autoresearch` 闭环 | 通用（Python 3.10+ 纯标准库；可对接 `ai-desk` HTTP/CLI 与 `data-pipeline`） | —（编排与评测工作台） | 按案例时间锁复跑 |

以上数字均实测：标准字段表 [`standard-fields.json`](skills/invest-shared/standard-fields.json) **82 个**（利润表 29 / 资产负债表 38 / 现金流量表 9 / 行情与股本 6，全是原始科目，比率不进表）；需求单数字取自各 skill `data-requirements.md` 的 ```json 块，其中 `risk-scan` 含 2 个 A 股专属必需项（`markets: ["cn"]`），`3r-framework` 含 4 个市场过滤必需项（A 股专属 `total_revenue`/`deduct_profit`，CN/HK `sell_expense`，US `sga_expense`；5 项提价权组均为 `severity: "degraded"`）。

**核心设计：业务 skill 不碰数据源。** 每个 `data-requirements.md` 只声明要哪些标准字段、最少几期、要不要同比基期、要不要 `market_series` 行情序列；谁准备数据、从哪准备，与它无关。任何 Agent 只要能按 [`data-bundle.md`](skills/invest-shared/data-bundle.md) 准备出一个数据包（JSON，字段名用标准名，`0.0` = 确认为零、`null` = 取不到并在 `issues` 登记），就能跑三个业务 skill。

```
invest-skills/
├── README.md  LICENSE(MIT)
├── Dockerfile  .dockerignore  docker-compose.yml  .env.example  invest-docker  docker/entrypoint.sh  ← Docker 打包脚本与编排（按需构建，不强制本机常驻镜像）
├── .github/workflows/         ci.yml（全量测试门禁）、docker.yml（Docker 构建冒烟与按需发布）
└── skills/                    五个目录默认保持兄弟关系（基础层位置可用 INVEST_SHARED_HOME 覆盖）
    ├── invest-shared/         基础层（纯标准库）
    │   ├── SKILL.md           是什么、怎么用、边界、运行环境硬约束
    │   ├── cloud-manifest.txt 最小可移植子集清单（15 项，历史沿用名，不含本机编排，用于隔离自检）
    │   ├── standard-fields.json 82 个标准字段（标准名 / 中文名 / 所属表 / 来源层级 / 外部别名）
    │   ├── data-bundle.md     数据包契约（人读）：fields + market_series + issues + 需求单格式 + 校验器退出码
    │   ├── scripts/           validate_bundle.py、bundle_io.py、shared_locator.py、market_base.py、path_checker.py、report_lint.py …
    │   ├── analysis-principles/  判断准则（来源等级 L1/L2/L3 的权威定义）、valuation-params.md 估值口径
    │   ├── tests/             232 单测（含契约、底座定位、三大引擎、联合云端清单、Docker 打包、仓内卫生）
    │   └── paths.py, platform.toml, archiving.md, charting.md …  本机工作流适配，第三方可忽略
    ├── earnings-teardown/     财报拆解（v4.0 议题优先 4 段骨架 + 动态透镜 + adapters/ 硬触发器）
    │   ├── SKILL.md           方法论与流程（路径相对本目录；跨 skill 写 ../invest-shared/…）
    │   ├── data-requirements.md 需求单：35 必需 / 25 可选 + 非标量材料 + 缺失处置（分市场见 markets/）
    │   ├── adapters/          6 个硬会计与行业防坑触发插件（us-megacap / financial-subsidiary / cyclical-and-liquor / deep-interactive / incremental-check / retail-chain-media）
    │   ├── scripts/           calc_verify.py（1Q/TTM/2Y 三层滚动+五恒等式+质量穿透）、lint_report.py（含 Q1–Q3 / W1 / W2 STE 100% 验收）、accept_report.py、validate_market.py、check_paths.py …
    │   ├── examples/          sample-bundle.json、cloud-report-sample.md
    │   ├── references/        rules-methodology.md、rules-numeric.md、report-narrative.md、local-orchestration.md、archive/（含历史判例与归档案例）… ；templates/ report-template.md
    │   └── tests/             301 单测（pytest）
    ├── risk-scan/             财报排雷（v2.0 统一规则 + 8 段固化体检 + 结论前置 6 节骨架 + adapters/ 插件）
    │   ├── SKILL.md  data-requirements.md（42 必需 / 36 可选 + market_series.close；分市场见 markets/）
    │   ├── adapters/          4 个按需触发插件（industry-red-flags / financial-subsidiary / strategic-decline / long-term-scoring）
    │   ├── calculators/       run_bundle.py 统一入口：8 类固化指标（CAGR / 周转率 / 收现比 / Layer 2 / 波动率 / 偿债 / Layer 1 自动体检 / 财务子公司 OCF，纯标准库兼容）
    │   ├── scripts/           validate_market.py、lint_report.py、check_report.py、check_paths.py
    │   ├── references/        rules-methodology.md、output-format.md、pitfalls-full.md、local-orchestration.md、archive/；templates/ report-template.md；examples/
    │   └── tests/             164 单测（pytest）
    ├── 3r-framework/          3R v3.0 穿透与估值（十项核心骨架 + 提价权量化 + adapters/ 插件）
    │   ├── SKILL.md  data-requirements.md（22 必需含 5 项 degraded / 33 可选 + market_series.close / pe_ttm；分市场见 markets/）
    │   ├── adapters/          6 个按需触发插件（heavy-asset-g3 / bidding-2g2b / regulated-utility / cigar-butt / quick-screen / triage-refresh）
    │   ├── scripts/           固化计算器直接吃 bundle.json：run_3r_check.py（6 核心）、pricing_power / gold_content / pe_percentile / buyback_percentile /
    │   │                      roiic / market_position / consistency / dcf_scenario / implied_growth_revalue / g3_valuation / validate_market / lint_report / check_paths …
    │   ├── templates/charts/  render_charts.py、build_pe_series.py：可选离线出图（matplotlib + numpy）
    │   ├── references/        pricing-power-crisis-test.md、report-narrative.md、pitfalls-full.md、local-orchestration.md、archive/ …；cases/ examples/
    │   └── tests/             185 单测（pytest）
    └── data-pipeline/         联网数据生产者（V2 Filings-First；自带 pyproject.toml 由 uv 独立管理，零 acorn 依赖）
        ├── SKILL.md  pyproject.toml  uv.lock
        ├── scripts/           data_pipeline.py（9 子命令 CLI）、bench_pipeline.py（延迟基准）、core/、providers/（14 源）、builders/、storage/、tools/、check_paths.py
        ├── references/        architecture.md、providers.md、bundle-mapping.md、storage-layout.md、pitfalls.md
        ├── examples/          sample-manifest.json
        └── tests/             151 单测（uv run --project skills/data-pipeline pytest）
```

## 运行环境与依赖约定

> **运行环境说明（2026-12-25 更新）**：本仓库面向具备 Python 3.10+ 脚本执行能力的通用 Agent 环境（本机 / 服务器 / 容器）。原 Gemini 云端沙箱限制（禁 Python 3.11+ 特性、强制 5 库白名单与 `check_env.py` 静态拦截）已放开；零本机路径硬编码与 `bundle.json` 契约解耦继续保留。

- **Python 3.10+**（CI 核心套件以 Python 3.12 运行，不再禁用 `tomllib` / `datetime.UTC` / `StrEnum` 等 3.11+ 特性）。
- 核心业务脚本目前实际用到：**标准库**，以及可选的 `pandas` / `numpy`（`risk-scan/calculators/`）、`matplotlib`（`3r-framework/templates/charts/`）；`invest-shared` 与 `earnings-teardown` 当前保持纯标准库实现，不再强制 `check_env.py` 白名单硬门禁。
- 数据交换统一 **JSON**：数据包、需求单（Markdown 里的 ```json 块）、随包材料（公告标题全表、回购流水等）都是 JSON；没有 YAML、没有 CSV。
- 仓库根不带 `pyproject.toml` / `uv.lock`；核心 skill（`invest-shared` / `earnings-teardown` / `risk-scan` / `3r-framework` / `invest-rehearsal`）通过 `uv run --isolated --no-project --python 3.12 --with ...` 跑测试（环境没有 uv 时，等价于用 `python3` 直跑）。
- 联网数据生产者 `skills/data-pipeline/` 自带独立 `pyproject.toml` / `uv.lock`（`httpx` / `pymupdf` / `html2text` / `zhconv`），统一通过 `uv run --project skills/data-pipeline ...` 运行。

## 安装指南（给 AI Agent 阅读与执行）

本仓库遵循 [Agent Skills](https://agentskills.io) 约定（`SKILL.md` + `name` / `description` frontmatter），面向具备 Python 3.10+ 脚本执行能力的通用 Agent（Claude Code、Codex、Cursor、Antigravity、Hermes 或容器/服务器环境）。

### 方式 0（可选零配置开箱）：Docker 打包脚本与一键运行

仓库保留完整 Docker 打包脚本与编排文件（`Dockerfile`、`.dockerignore`、`docker/entrypoint.sh`、`docker-compose.yml`、`.env.example`、`invest-docker`、`.github/workflows/docker.yml`），**不强制本机常驻镜像**——适合新机器、Linux/Windows 或服务器免配 Python 3.10、`uv`、Node 22/`westock` 与中文字体一键开跑；本机已配齐 `uv` + Node 时，直接走下方「标准本机安装方式」更轻快。

- **与宿主 Agent 协作**：宿主机照常挂载 `skills/` 给 AI Agent（Claude Code、Codex、Cursor、Antigravity、Hermes）读 `SKILL.md`；需要跑脚本时在仓库根调用 `./invest-docker <子命令>`，宿主机 `./work` 与容器 `/app/work` 挂载一致，相对路径零转换。

```bash
git clone https://github.com/yapex/invest-skills.git && cd invest-skills

# 1) 首次运行自动构建镜像并体检（也可显式构建/无缓存重建；国内构建可传 PIP_INDEX_URL / UV_DEFAULT_INDEX / NPM_REGISTRY）
./invest-docker doctor
./invest-docker build-image
./invest-docker rebuild

# 2) 全链路命令（与本机 work/ 路径完全一致）
./invest-docker prepare 600519.SH --target all --out work/bundle.json
./invest-docker build 600519.SH --target all --reuse --out work/bundle.json
./invest-docker validate <teardown|risk-scan|3r> work/bundle.json
./invest-docker teardown-calc work/bundle.json
./invest-docker risk-calc work/bundle.json
./invest-docker 3r-calc work/bundle.json
./invest-docker g3 --help
./invest-docker render-charts skills/3r-framework/cases/hk00700-3r-2026h1/charts.json --out work/charts
./invest-docker lint <teardown|risk-scan|3r> --md work/report.md --mode local
./invest-docker accept --md work/report.md --out work/ACCEPT.md
./invest-docker test
./invest-docker shell

# 3) Compose / 纯镜像 / 预构建镜像 / 用完清理本地镜像
HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose run --rm invest doctor
INVEST_MOUNT_REPO=0 ./invest-docker doctor
INVEST_PULL=1 INVEST_IMAGE=ghcr.io/yapex/invest-skills:main ./invest-docker doctor
docker rmi invest-skills:local   # 验证或用完无需保留镜像时随时删除，仓库只留打包脚本
```

- **可选环境变量（执行 `cp .env.example .env` 按需填写，或直接在命令行前置传入）**：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `INVEST_IMAGE` | `invest-skills:local` | 镜像标签；配合 `INVEST_PULL=1` 可直接拉取远端镜像 |
| `INVEST_DATA_DIR` / `INVEST_WORK_DIR` | `./data` / `./work` | 宿主机映射进容器 `/data`（原件/DB/缓存持久化）与 `/app/work` 的目录 |
| `INVEST_MOUNT_REPO` | `1` | `1` = 只读挂载 `./skills`（默认）；`0` = 纯镜像独立运行 |
| `LOCAL_PROXY` | 空 | 海外站（SEC EDGAR / 美财政部）代理；国内站直连；`127.0.0.1`/`localhost` 进容器自动改写为 `host.docker.internal` |
| `SEC_USER_AGENT` | `invest-data-pipeline research@example.com` | SEC EDGAR 合规 UA（建议替换为自己的联系邮箱） |
| `HITHINK_FINANCE_API_KEY` / `MCP_HEXIN_IFIND_GLOBAL_STOCK_API_KEY` | 空 | 可选商业源密钥，留空自动降级免费 L1/L2 源 |
| `TZ` | `Asia/Shanghai` | 自然日缓存与 `as_of` 日期边界时区 |

### 标准本机安装方式（不走 Docker）

**必须满足的目录契约**：`invest-shared`、`valuation`、`earnings-teardown`、`risk-scan`、`3r-framework`（及可选 `data-pipeline`、`invest-rehearsal`）默认**保持同级兄弟关系**，业务 skill 通过 `../invest-shared/…` 引用基础层（`3r-framework` 的估值脚本通过薄代理指向同级 `../valuation/scripts/`）；若 `invest-shared` 必须放在其他位置，运行前设置环境变量 `INVEST_SHARED_HOME=<path/to/invest-shared>`。

任选以下一种方式挂载本仓：

```bash
# 方式 A：通用 skills.sh CLI（自动发现 skills/ 下的 SKILL.md，含 analysis-principles）
npx skills add yapex/invest-skills -g    # 全局装到 ~/.agents/skills/；去掉 -g 装入当前项目

# 方式 B：Git Clone + 外部目录扫描（以 Hermes 为例）
git clone https://github.com/yapex/invest-skills.git <repo-root>
# 在 <hermes-home>/config.yaml（默认 ~/.hermes/config.yaml）追加：
#   skills:
#     external_dirs:
#       - <repo-root>
# 注：Hermes 会递归扫描所有含 SKILL.md 的目录（invest-shared/analysis-principles/ 也会作为独立 skill 加载，属预期行为）。

# 方式 C：手动复制或软链到宿主 Agent 的 skills 目录（如 ~/.agents/skills/、.claude/skills/）
# 必须将 skills/invest-shared、valuation、earnings-teardown、risk-scan、3r-framework 作为同级兄弟目录一起放入；
# 本机需要自动取数/核验原文时，一并放入 skills/data-pipeline。
```

**初始化与冲突清理**：

1. **旧版同名冲突清理**：若宿主 `skills/` 或 `external_dirs` 中仍存在旧版 `earnings-teardown`、`risk-scan`、`3r-framework`、`g3-valuation`、`data-pipeline`、`shared`（其内含旧版 `analysis-principles`），**先备份并移除旧目录**，避免同级扫描同名冲突。
2. **初始化联网取数生产者（需要自动联网备包时执行）**：
   ```bash
   uv sync --project <repo-root>/skills/data-pipeline --locked
   uv run --project <repo-root>/skills/data-pipeline python <repo-root>/skills/data-pipeline/scripts/data_pipeline.py doctor
   ```
3. **本机专用编排说明**：各业务 skill 下的 `references/local-orchestration.md` 与 `invest-shared/` 里的 `paths.py`、`platform.toml`、`archiving.md`、`charting.md` 为多代理/交付工作流适配，通用 Agent 无对应环境时直接忽略，按各 skill `SKILL.md` 主流程执行。

---

## 给 AI Agent 的运行协议

**一句话**：三个业务 skill 不取数。Agent 按以下固定顺序执行，禁止跳过校验或手抄算术结果（使用 Docker 封装时，第 2–5 步命令直接替换为 `./invest-docker <prepare|build|validate|teardown-calc|risk-calc|3r-calc|lint|accept>`，`work/` 路径完全一致）：

1. **加载规范**：先读目标业务 skill 的 `SKILL.md` 与 `data-requirements.md`（及对应 `markets/{cn,hk,us}/requirements.md`），同时加载 [`skills/invest-shared/analysis-principles/SKILL.md`](skills/invest-shared/analysis-principles/SKILL.md)（来源等级 L1/L2/L3 与判断准则）和 [`skills/invest-shared/data-bundle.md`](skills/invest-shared/data-bundle.md)（字段标准名见 [`standard-fields.json`](skills/invest-shared/standard-fields.json)）。
2. **备包或取包（按 `data-bundle.md` §0）**：
   - **已装 `data-pipeline`（推荐默认）**：分析新公司或新财报建议走 `prepare` 一站式备齐（默认同时落盘 `ir-materials` 财报/电话会/公告原件，并复用或生成经校验的 `bundle.json` 存 `invest-db`；只需原件不写 DB 加 `--materials-only`）；轻量只构建/复用数据包走 `build --reuse`：
     ```bash
     # 一站式准备：财报原件 + 电话会 + 公告索引/CN关键公告 + bundle.json + manifest.json（默认落库并支持当日复用）
     uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
       prepare <symbol> --target <teardown|risk-scan|3r|all> [--out work/bundle.json] [--materials-only]

     # 轻量仅构建/复用 bundle.json + manifest.json
     uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
       build <symbol> --target <teardown|risk-scan|3r|all> --reuse --years 10 --out work/bundle.json
     ```
   - **未装内置生产者（第三方自备数据）**：按目标业务 skill 的 `data-requirements.md` 自备合规 `bundle.json` + 财报原文材料；若缺必需数据且未在 `issues` 登记，按「缺失处置」暂停并列明缺口，严禁从模型记忆填数。
3. **硬校验数据包（`exit 0` 才准开工）**：
   ```bash
   python3 skills/<skill>/scripts/validate_market.py <bundle.json>
   # 或显式指定需求单：
   python3 skills/invest-shared/scripts/validate_bundle.py <bundle.json> --requirements skills/<skill>/data-requirements.md
   ```
   核对 `issues`：确认 `0.0`（已核实为零）与 `null`（缺失已登记）含义，按缺失处置表决定继续降级还是补数。
4. **运行固化计算器（直接吃 `bundle.json`）**：
   - 财报拆解：`python3 skills/earnings-teardown/scripts/calc_verify.py <bundle.json> [--period YYYYQn]`
   - 财报排雷：`python3 skills/risk-scan/calculators/run_bundle.py <bundle.json>`
   - 3R v3.0：`python3 skills/3r-framework/scripts/run_3r_check.py <bundle.json>`（串联 6 个核心计算器含 `pricing_power.py`，及按需 `dcf_scenario.py` / `implied_growth_revalue.py` / `g3_valuation.py`）
5. **成文、验收与交付**：按业务 skill `SKILL.md` 骨架写出 Markdown 报告，并在交付前过机械 lint：
   ```bash
   # earnings-teardown（推荐 lint_report.py --mode local；需落盘 ACCEPT / 侧车 JSON 可运行 accept_report.py）
   python3 skills/earnings-teardown/scripts/lint_report.py --md <report.md> --mode local
   python3 skills/earnings-teardown/scripts/accept_report.py --md <report.md> --out <ACCEPT.md>

   # risk-scan / 3r-framework（推荐 --mode local；CLI 缺省仍兼容历史 --mode cloud）
   python3 skills/<risk-scan|3r-framework>/scripts/lint_report.py --md <report.md> --mode local
   ```

**红线（禁止事项）**：往业务 skill 或 `invest-shared` 内写入取数命令或外部字段名；用 `0` 冒充缺失 `null`；用模型记忆中的财务数字替代数据包；在脚本或文档中写死本机绝对路径。

## 快速上手 / 验收命令

```bash
# 0) Docker 一键全量验收（含 check_paths / 示例包 / 核心 5 skill 与 data-pipeline 单测；验完可用 docker rmi invest-skills:local 清理镜像）
./invest-docker test

# 1) 校验示例包：拿各自的需求单校验各自的示例包，三个都应 "0 ERROR, 0 WARN, 0 缺口"（exit 0）
#    故意删一个必需字段 / 删 market_series 某条 → exit 1 并报缺哪个；缺但在 issues 登记 → exit 0，缺口照打
for s in earnings-teardown risk-scan 3r-framework; do
  uv run --python 3.10 --isolated python skills/invest-shared/scripts/validate_bundle.py \
    skills/$s/examples/sample-bundle.json --requirements skills/$s/data-requirements.md
done

# 2) 计算工具直接读包，不让模型手抄数字
uv run --python 3.10 --isolated python skills/earnings-teardown/scripts/calc_verify.py \
  skills/earnings-teardown/examples/sample-bundle.json --period 2026Q3      # 单季倒算 / YoY / 毛利率 / FCF / 股数勾稽（不传 --period 用 meta.data_through）
uv run --isolated --no-project --python 3.10 --with pandas --with numpy --with scipy \
  python skills/risk-scan/calculators/run_bundle.py skills/risk-scan/examples/sample-bundle.json   # 8 类固化指标一次出齐
uv run --isolated --no-project --python 3.10 python skills/3r-framework/scripts/gold_content.py \
  skills/3r-framework/examples/sample-bundle.json                           # 3.1–3.5 含金量自算（其余计算器见其 data-requirements.md §五）

# 3) 路径指针检查（全文档巡检）：四个 skill 均应 SUMMARY: OK=… MISS=0
for s in earnings-teardown risk-scan 3r-framework data-pipeline; do
  uv run --isolated --no-project --python 3.10 python skills/$s/scripts/check_paths.py --all-docs | tail -1
done

# 4) 核心 5 skill 隔离测试（Python 3.12）
uv run --isolated --no-project --python 3.12 \
  --with pytest --with pandas --with numpy --with matplotlib --with openpyxl \
  python -m pytest skills/invest-shared skills/earnings-teardown skills/risk-scan skills/3r-framework skills/invest-rehearsal -q

# 5) data-pipeline 本机测试、环境体检与延迟基准（独立 uv 项目，151 passed；全仓合计 1033 passed）
uv run --project skills/data-pipeline pytest skills/data-pipeline/tests/ -q
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py doctor
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/bench_pipeline.py sh600519 hk00700 usAAPL --no-cache
```

数据包长什么样、怎么填：先读 [`skills/invest-shared/data-bundle.md`](skills/invest-shared/data-bundle.md) §1 的示例（含 `market_series`），再对照 [`standard-fields.json`](skills/invest-shared/standard-fields.json) 的别名表做映射；各 skill 要哪些期次、缺了怎么处置，看它的 `data-requirements.md`。

## 已知局限

- 分部收入表、产销量、公告标题全表、电话会 transcript 这类**非标量数据不进数据包**，按各 skill `data-requirements.md`「非标量随包材料」另附，校验器不管它们。
- 作者本机工作流的适配第三方不需要：`invest-shared/` 里 `paths.py`、`platform.toml`、`archiving.md`、`charting.md`、`triage-*.md`、`scripts/triage_check.py` 等；各业务 skill 的 `references/local-orchestration.md`（本机派发、vault 归档与自主 HTML 呈现约定）。各业务 skill 仍以 Markdown（+ 可选 PNG 图表）作为计算、门禁验收与归档真源；如需交付 HTML 呈现，不再绑定固定转换器或 HTML 模板，改由 Agent 根据自身审美自由生成。
- 3R 的出图是可选离线能力：没有 matplotlib 的环境跳过，只交 Markdown。

## License

[MIT](LICENSE)
