# invest-skills

投资分析 **agent skill** 仓库。五个 skill，一套数据契约（4 个沙箱兼容的分析/基础 skill + 1 个本机联网数据生产者）：

| skill | 做什么 | 运行环境 | 需求单（必需 / 可选字段） | `market_series` 行情序列 |
|---|---|---|---|---|
| [`skills/invest-shared`](skills/invest-shared/SKILL.md) | **基础层**：标准字段字典、数据包契约与校验器（含 `market_series` 日 / 周 / 月序列段）、判断准则、估值口径。纯 Python 标准库 | 双端（本机 / 云端沙箱） | —（定义契约） | 定义契约 |
| [`skills/earnings-teardown`](skills/earnings-teardown/SKILL.md) | **财报拆解**：对已发布的季报 / 中报 / 年报做结论前置、问题驱动的逐项拆解（12 类证据全覆盖、自算核验、管理层解释须引原文） | 双端（本机 / 云端沙箱） | 35 / 25 | 不要求（只要 `as_of` 时点 `close`） |
| [`skills/risk-scan`](skills/risk-scan/SKILL.md) | **财报排雷**：66 条信号规则（Layer 0 硬伤一票否决 / Layer 1 加权评分 / Layer 2 穿透验证），输出风险等级 + 证据引用 + 判断—证伪对照表 | 双端（本机 / 云端沙箱） | 42 / 36 | `close` ≥60 点，日 / 周 |
| [`skills/3r-framework`](skills/3r-framework/SKILL.md) | **3R 穿透与估值**：right business / people / price 十年序列判卷，输出带买入区间 + 卖出三线的报告（只给区间不给 BUY/SELL）；**含 G3 三分式估值模块**（`scripts/g3_valuation.py`、`references/g3-valuation.md`）与**可选离线出图**（`templates/charts/render_charts.py`，matplotlib） | 双端（本机 / 云端沙箱） | 17 / 39 | `close` + `pe_ttm` 各 ≥60 点，日 / 周 / 月 |
| [`skills/data-pipeline`](skills/data-pipeline/SKILL.md) | **本机联网数据生产者（V2 Filings-First）**：L1 财报核心（CNINFO/HKEX 全三大表解析 + SEC XBRL L1 + 港股原币归位防 HKD 污染 + L1/L2 对账告警）→ L1.5 电话会索引 → L2 行情与兜底，支持 `--symbols` 并发构建与延迟基准，按契约产出 `bundle.json` + `manifest.json`，零 `acorn` 依赖 | **仅本机联网**（自带 `pyproject.toml` 由 `uv` 独立管理，不进云端沙箱） | —（上游生产者） | 生产 `close`（不复权增量拼接）与 `pe_ttm` |

以上数字均实测：标准字段表 [`standard-fields.json`](skills/invest-shared/standard-fields.json) **82 个**（利润表 29 / 资产负债表 38 / 现金流量表 9 / 行情与股本 6，全是原始科目，比率不进表）；需求单数字取自各 skill `data-requirements.md` 的 ```json 块，其中 `risk-scan` 与 `3r-framework` 各有 2 个 A 股专属必需项（`markets: ["cn"]`），港美股不强制。

**核心设计：业务 skill 不碰数据源。** 每个 `data-requirements.md` 只声明要哪些标准字段、最少几期、要不要同比基期、要不要 `market_series` 行情序列；谁准备数据、从哪准备，与它无关。任何 Agent 只要能按 [`data-bundle.md`](skills/invest-shared/data-bundle.md) 准备出一个数据包（JSON，字段名用标准名，`0.0` = 确认为零、`null` = 取不到并在 `issues` 登记），就能跑三个业务 skill。

```
invest-skills/
├── README.md  LICENSE(MIT)
├── tools/                     build_report_html.py（交付层可选工具：出图 → md2html → base64 内嵌）
└── skills/                    五个目录默认保持兄弟关系（基础层位置可用 INVEST_SHARED_HOME 覆盖）
    ├── invest-shared/         基础层（纯标准库）
    │   ├── SKILL.md           是什么、怎么用、边界、运行环境硬约束
    │   ├── cloud-manifest.txt 云端最小交付集（15 项，与三子 skill 配套打包）
    │   ├── standard-fields.json 82 个标准字段（标准名 / 中文名 / 所属表 / 来源层级 / 外部别名）
    │   ├── data-bundle.md     数据包契约（人读）：fields + market_series + issues + 需求单格式 + 校验器退出码
    │   ├── scripts/           validate_bundle.py、bundle_io.py、shared_locator.py、market_base.py、path_checker.py、report_lint.py …
    │   ├── analysis-principles/  判断准则（来源等级 L1/L2/L3 的权威定义）、valuation-params.md 估值口径
    │   ├── tests/             221 单测（含契约、底座定位、三大引擎、联合云端清单、仓内卫生）
    │   └── paths.py, platform.toml, archiving.md, charting.md …  本机工作流适配，第三方可忽略
    ├── earnings-teardown/     财报拆解
    │   ├── SKILL.md           方法论与流程（路径相对本目录；跨 skill 写 ../invest-shared/…）
    │   ├── data-requirements.md 需求单：35 必需 / 25 可选 + 非标量材料 + 缺失处置（分市场见 markets/）
    │   ├── scripts/           calc_verify.py（--period 自算核验）、accept_report.py、validate_market.py、lint_report.py、check_paths.py …
    │   ├── examples/          sample-bundle.json、cloud-report-sample.md
    │   ├── profiles/          公司画像（口径陷阱、拆分框架、对照组）
    │   ├── references/        local-orchestration.md（本机编排）… ；templates/ report-template.md
    │   └── tests/             250 单测（pytest）
    ├── risk-scan/             财报排雷
    │   ├── SKILL.md  data-requirements.md（42 必需 / 36 可选 + market_series.close；分市场见 markets/）
    │   ├── calculators/       run_bundle.py 统一入口：7 类固化指标（CAGR / 周转率 / 收现比 / Layer 2 / 波动率 / 偿债 / 财务子公司 OCF，pandas + numpy）
    │   ├── scripts/           validate_market.py、lint_report.py、check_report.py、check_paths.py
    │   ├── references/        rules-methodology.md、output-format.md、segments/、local-orchestration.md …；examples/
    │   └── tests/             142 单测（pytest）
    ├── 3r-framework/          3R 穿透与估值（含 G3）
    │   ├── SKILL.md  data-requirements.md（17 必需 / 39 可选 + market_series.close / pe_ttm；分市场见 markets/）
    │   ├── scripts/           固化计算器直接吃 bundle.json：run_3r_check.py、gold_content / pe_percentile / buyback_percentile /
    │   │                      roiic / market_position / consistency / dcf_scenario / g3_valuation / validate_market / lint_report / check_paths …
    │   ├── templates/charts/  render_charts.py、build_pe_series.py：可选离线出图（matplotlib + numpy）
    │   ├── references/        g3-valuation.md、pitfalls-full.md、local-orchestration.md …；cases/ examples/
    │   └── tests/             158 单测（pytest）
    └── data-pipeline/         本机联网数据生产者（V2 Filings-First；不进云端沙箱，自带 pyproject.toml 由 uv 独立管理，零 acorn 依赖）
        ├── SKILL.md  pyproject.toml  uv.lock
        ├── scripts/           data_pipeline.py（8 子命令 CLI）、bench_pipeline.py（延迟基准）、core/、providers/（14 源）、builders/、storage/、tools/、check_paths.py
        ├── references/        architecture.md、providers.md、bundle-mapping.md、storage-layout.md、pitfalls.md
        ├── examples/          sample-manifest.json
        └── tests/             148 单测（uv run --project skills/data-pipeline pytest）
```

## 运行环境与依赖白名单

- **Python 3.10+**（禁 3.11+ 特性：`tomllib`、`datetime.UTC`、`StrEnum` 等）。
- 业务脚本只允许 **标准库 + 沙盒预装 5 库**：`pandas` / `numpy` / `scipy` / `matplotlib` / `openpyxl`；**禁 `pyyaml`（`import yaml`）**及其他第三方包。当前实际用到：`pandas` / `numpy`（`risk-scan/calculators/`）、`matplotlib`（`3r-framework/templates/charts/`，可选）；`invest-shared` 与 `earnings-teardown` 纯标准库。
- 数据交换统一 **JSON**：数据包、需求单（Markdown 里的 ```json 块）、随包材料（公告标题全表、回购流水等）都是 JSON；没有 YAML、没有 CSV。
- 仓库根不带 `pyproject.toml` / `uv.lock`；沙箱 4 skill（`invest-shared` / `earnings-teardown` / `risk-scan` / `3r-framework`）必须通过 `uv run --isolated --no-project --python 3.10 [--with …]` 复现云端沙箱环境——**三个参数缺一不可**，漏 `--no-project` 会读项目依赖、漏 `--python 3.10` 测不出 3.11+ 语法问题（详见 `AGENTS.md` §四）；**环境没有 uv 时，等价于用对应版本的 `python3` 直跑**（依赖自行装齐，见上条白名单）。
- 本机联网生产者 `skills/data-pipeline/` 自带独立 `pyproject.toml` / `uv.lock`（`httpx` / `pymupdf` / `html2text` / `zhconv`），统一通过 `uv run --project skills/data-pipeline ...` 运行，不进入云端沙箱。

## 安装指南（给 AI Agent 阅读与执行）

本仓库遵循 [Agent Skills](https://agentskills.io) 约定（`SKILL.md` + `name` / `description` frontmatter）。按目标运行环境选择**本地**或**云端**安装方式。

### 1. 安装到本地（通用 Agent）

适用：Claude Code、Codex、Cursor、Antigravity、Hermes 或任何支持 `SKILL.md` 目录扫描的本机 Agent。

**必须满足的目录契约**：`invest-shared`、`earnings-teardown`、`risk-scan`、`3r-framework`（及可选 `data-pipeline`）默认**保持同级兄弟关系**，业务 skill 通过 `../invest-shared/…` 引用基础层；若 `invest-shared` 必须放在其他位置，运行前设置环境变量 `INVEST_SHARED_HOME=<path/to/invest-shared>`。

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
# 必须将 skills/invest-shared、earnings-teardown、risk-scan、3r-framework 作为同级兄弟目录一起放入；
# 本机需要自动取数/核验原文时，一并放入 skills/data-pipeline。
```

**本机额外初始化与冲突清理**：

1. **旧版同名冲突清理**：若宿主 `skills/` 或 `external_dirs` 中仍存在旧版 `earnings-teardown`、`risk-scan`、`3r-framework`、`g3-valuation`、`data-pipeline`、`shared`（其内含旧版 `analysis-principles`），**先备份并移除旧目录**，避免同级扫描同名冲突。
2. **初始化本机联网取数生产者（仅本机需要自动备包时执行）**：
   ```bash
   uv sync --project <repo-root>/skills/data-pipeline --locked
   uv run --project <repo-root>/skills/data-pipeline python <repo-root>/skills/data-pipeline/scripts/data_pipeline.py doctor
   ```
3. **本机专用编排说明**：各业务 skill 下的 `references/local-orchestration.md` 与 `invest-shared/` 里的 `paths.py`、`platform.toml`、`archiving.md`、`charting.md` 为多代理/交付工作流适配，通用 Agent 无对应环境时直接忽略，按各 skill `SKILL.md` 主流程执行。

---

### 2. 安装到云端（Gemini + Google Drive）

适用：在云端 Gemini（代码执行沙箱）+ Google Drive 中运行分析 skill。

**核心边界（必读）**：
- **仅上云 4 个沙箱兼容 skill**：`invest-shared`、`earnings-teardown`、`risk-scan`、`3r-framework`。
- **严禁上云**：`skills/data-pipeline/`（含 `pyproject.toml` 第三方依赖且需联网，**绝不进入云端沙箱**）、`tools/`、各目录 `tests/` 与 `references/local-orchestration.md` 等本机专属文件。
- **最小交付清单 = `cloud-manifest.txt`**：四个上云目录下各有逐文件清单（共 118 项，已由集成测试保证在隔离空目录零依赖跑通 `validate_market.py`、`calc_verify.py` 与 `lint_report.py`）：
  - `skills/invest-shared/cloud-manifest.txt`（15 项）
  - `skills/earnings-teardown/cloud-manifest.txt`（21 项）
  - `skills/risk-scan/cloud-manifest.txt`（38 项）
  - `skills/3r-framework/cloud-manifest.txt`（44 项）

**Google Drive 双根分区约定**：

| Drive 根目录 | 用途 | 写入策略（防覆盖） |
|---|---|---|
| `YAPEX-skills/invest-skills/skills/` | 静态方法论与计算脚本，严格镜像 `invest-shared/`、`earnings-teardown/`、`risk-scan/`、`3r-framework/` 四个**兄弟目录** | **本机一次性 `rclone copy`，禁止 `rclone sync` 与定时覆盖**（云端侧可能微调或加注） |
| `Invest-Hub/{canonical_code}/` | 每家公司的数据包与分析产物：`teardown/`、`risk-scan/`、`3r/` 放本机生产的 `bundle.json` + `manifest.json`；`reports/` 放云端产出 Markdown | 读写分区：`bundle.json` 只由本机写，`reports/` 只由云端写 |
| `Invest-Hub/materials/{canonical_code}/` | 未加工年报、公告与电话会原文（只读原料） | 可用 `rclone sync` 单向镜像，须排除 `.zvec-grep/**`、`.DS_Store` |

**本机按 `cloud-manifest.txt` 打包并上传到 Google Drive（示例命令）**：

```bash
# 在 <repo-root> 执行：按 4 份 cloud-manifest.txt 提取云端最小集到暂存目录
STAGE="${TMPDIR:-/tmp}/invest-skills-cloud"
rm -rf "$STAGE"
for s in invest-shared earnings-teardown risk-scan 3r-framework; do
  while IFS= read -r rel; do
    [ -z "$rel" ] && continue
    mkdir -p "$STAGE/$s/$(dirname "$rel")"
    cp "skills/$s/$rel" "$STAGE/$s/$rel"
  done < "skills/$s/cloud-manifest.txt"
done

# 先 --dry-run 确认清单无误，再用 rclone copy（禁 sync）一次性传到 Google Drive
rclone copy "$STAGE/" "<gdrive-remote>:YAPEX-skills/invest-skills/skills/" --dry-run
rclone copy "$STAGE/" "<gdrive-remote>:YAPEX-skills/invest-skills/skills/"
```

**云端 Gemini 运行约束**：
- **Python 沙箱**：支持 Python 3.10+ 标准库 + 预装 5 库（`pandas` / `numpy` / `scipy` / `matplotlib` / `openpyxl`），**不可 `pip install`**、**无网络**。
- **路径与定位**：四个 skill 在 Drive 上维持兄弟目录，业务脚本可直接解析 `../invest-shared/...`；若路径布局不同，在运行环境中将 `INVEST_SHARED_HOME` 设为 `invest-shared` 目录路径。
- **引用降级**：云端流式读取文件通常拿不到原文精确行号，引用来源从 `tier: line` 自动降级为 `tier: section`（章节/段落定位）。

---

## 给 AI Agent 的运行协议（本机与云端通用）

**一句话**：三个业务 skill 不取数。Agent 按以下固定顺序执行，禁止跳过校验或手抄算术结果：

1. **加载规范**：先读目标业务 skill 的 `SKILL.md` 与 `data-requirements.md`（及对应 `markets/{cn,hk,us}/requirements.md`），同时加载 [`skills/invest-shared/analysis-principles/SKILL.md`](skills/invest-shared/analysis-principles/SKILL.md)（来源等级 L1/L2/L3 与判断准则）和 [`skills/invest-shared/data-bundle.md`](skills/invest-shared/data-bundle.md)（字段标准名见 [`standard-fields.json`](skills/invest-shared/standard-fields.json)）。
2. **备包或取包（按 `data-bundle.md` §0）**：
   - **本机（已装 `data-pipeline`）**：分析新公司或新财报建议走 `prepare` 一站式备齐（默认同时落盘 `ir-materials` 财报/电话会/公告原件，并复用或生成经校验的 `bundle.json` 存 `invest-db`；只需原件不写 DB 加 `--materials-only`）；轻量只构建/复用数据包走 `build --reuse`：
     ```bash
     # 一站式准备：财报原件 + 电话会 + 公告索引/CN关键公告 + bundle.json + manifest.json（默认落库并支持当日复用）
     uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
       prepare <symbol> --target <teardown|risk-scan|3r|all> [--out work/bundle.json] [--materials-only]

     # 轻量仅构建/复用 bundle.json + manifest.json
     uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py \
       build <symbol> --target <teardown|risk-scan|3r|all> --reuse --years 10 --out work/bundle.json
     ```
   - **云端（Gemini + Drive）**：从 `Invest-Hub/{canonical_code}/` 读取预备好的 `bundle.json` + `manifest.json`（及 `Invest-Hub/materials/{canonical_code}/` 原文）；若缺必需数据且未在 `issues` 登记，按 `data-requirements.md`「缺失处置」暂停并列明缺口，严禁从模型记忆填数。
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
   - 3R + G3：`python3 skills/3r-framework/scripts/run_3r_check.py <bundle.json>`（及按需调用 `gold_content.py` / `g3_valuation.py` / `dcf_scenario.py` 等）
5. **成文、验收与交付**：按业务 skill `SKILL.md` 骨架写出 Markdown 报告，并在交付前过机械 lint：
   ```bash
   # earnings-teardown（云端跳过实地/配图加 --skip-fieldwork；本机全检另跑 accept_report.py）
   python3 skills/earnings-teardown/scripts/lint_report.py --md <report.md> [--skip-fieldwork]

   # risk-scan / 3r-framework（云端传 --mode cloud，本机传 --mode local）
   python3 skills/<risk-scan|3r-framework>/scripts/lint_report.py --md <report.md> --mode <cloud|local>
   ```

**红线（禁止事项）**：往业务 skill 或 `invest-shared` 内写入取数命令或外部字段名；用 `0` 冒充缺失 `null`；用模型记忆中的财务数字替代数据包；在脚本或文档中写死本机绝对路径。

## 快速上手 / 验收命令

```bash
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
  python skills/risk-scan/calculators/run_bundle.py skills/risk-scan/examples/sample-bundle.json   # 7 类固化指标一次出齐
uv run --isolated --no-project --python 3.10 python skills/3r-framework/scripts/gold_content.py \
  skills/3r-framework/examples/sample-bundle.json                           # 3.1–3.5 含金量自算（其余计算器见其 data-requirements.md §五）

# 3) 路径指针检查（全文档巡检）：四个 skill 均应 SUMMARY: OK=… MISS=0
for s in earnings-teardown risk-scan 3r-framework data-pipeline; do
  uv run --isolated --no-project --python 3.10 python skills/$s/scripts/check_paths.py --all-docs | tail -1
done

# 4) 沙箱 4 skill 测试：Python 3.10 隔离环境，只装白名单依赖（221 + 250 + 142 + 158 = 771）
uv run --isolated --no-project --python 3.10 \
  --with pytest --with pandas --with numpy --with matplotlib --with openpyxl \
  python -m pytest skills/invest-shared skills/earnings-teardown skills/risk-scan skills/3r-framework -q

# 5) data-pipeline 本机测试、环境体检与延迟基准（独立 uv 项目，148 passed；全仓合计 919 passed）
uv run --project skills/data-pipeline pytest skills/data-pipeline/tests/ -q
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/data_pipeline.py doctor
uv run --project skills/data-pipeline python skills/data-pipeline/scripts/bench_pipeline.py sh600519 hk00700 usAAPL --no-cache
```

数据包长什么样、怎么填：先读 [`skills/invest-shared/data-bundle.md`](skills/invest-shared/data-bundle.md) §1 的示例（含 `market_series`），再对照 [`standard-fields.json`](skills/invest-shared/standard-fields.json) 的别名表做映射；各 skill 要哪些期次、缺了怎么处置，看它的 `data-requirements.md`。

## 已知局限

- 分部收入表、产销量、公告标题全表、电话会 transcript 这类**非标量数据不进数据包**，按各 skill `data-requirements.md`「非标量随包材料」另附，校验器不管它们。
- 作者本机工作流的适配第三方不需要：`invest-shared/` 里 `paths.py`、`platform.toml`、`archiving.md`、`charting.md`、`triage-*.md`、`scripts/triage_check.py` 等；各业务 skill 的 `references/local-orchestration.md`（Hermes / WorkBuddy 派发、vault 归档、HTML 渲染）；`tools/build_report_html.py`（交付层可选工具，依赖外部 `md2html` 脚本，只交 Markdown 可跳过）。
- 3R 的出图是可选离线能力：没有 matplotlib 的环境跳过，只交 Markdown。

## License

[MIT](LICENSE)
