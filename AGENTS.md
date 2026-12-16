# AGENTS.md — 项目知识

> 给在这里干活与安装/运行本仓的 Agent 读。仓库全貌与人工上手见 `README.md`，这里放**安装执行顺序、轻量依赖护栏与会做错事的硬规则**。
> 最后更新：2026-12-16

## 一、这是什么

`invest-skills` 是三个业务分析 skill + 一层共享契约 + 一个本机联网数据生产者。业务 skill **不取数**：外部或 `data-pipeline` 按 `data-requirements.md` 准备 JSON 数据包，业务 skill 负责校验、计算、按方法论成文。

```
skills/
├── invest-shared/       字段字典、数据包契约、校验器、判断准则（基础层，纯标准库，必须与其余 skill 同级安装）
├── earnings-teardown/   财报拆解 v4.0（议题优先级推进 + 动态分析透镜 + 4 段论文式骨架 + 1Q/4Q TTM/2Y 三层滚动引擎 + adapters/ 硬触发器 + Q1–Q3/W1/W2(STE 100%) 验收，纯标准库）
├── risk-scan/           财报排雷 v2.0（统一自洽规则 + 8 段 run_bundle + 结论前置 6 节骨架 + adapters/ 插件，纯标准库兼容）
├── 3r-framework/        3R v3.0 十项核心 + B3 提价权检验 + adapters/ 触发插件（标准库 + 可选 matplotlib）
└── data-pipeline/       联网数据生产者（V2 Filings-First：L1 财报核心 → L1.5 电话会 → L2 兜底与行情；独立 pyproject.toml + uv 管理第三方依赖，零 acorn 依赖）
```

## 二、安装与运行（给 AI 读）

详细示例命令见 `README.md`「安装指南」与「运行协议」：

- **可选 Docker 打包脚本与零配置运行**：仓库仅保留打包脚本与编排文件（`Dockerfile`、`.dockerignore`、`docker/entrypoint.sh`、`docker-compose.yml`、`.env.example`、`./invest-docker`、`.github/workflows/docker.yml`，内置双隔离 venv `/opt/venvs/core` 与 `/opt/venvs/pipeline`、Node 22 + 预装 `westock-data-skillhub@1.0.5` 与 `fonts-wqy-zenhei`），供新机/跨平台/服务器免配置一键开箱；**本机已有 `uv` + Node 的日常开发直接原生运行，无需常驻本地镜像**（验证构建后可用 `docker rmi invest-skills:local` 清理），详见 `README.md`「方式 0」。
- **遵循 Agent Skills 标准发现机制**：每个可加载目录含 `SKILL.md`（`name` / `description` frontmatter）。支持三种标准装法：
  1. `npx skills add yapex/invest-skills -g`（通用 CLI，装入 `~/.agents/skills/`）；
  2. 将仓库根加入宿主配置扫描路径（如 Hermes `<hermes-home>/config.yaml` 的 `skills.external_dirs`，会连同 `invest-shared/analysis-principles/` 一起扫描）；
  3. 手动将 `skills/{invest-shared,earnings-teardown,risk-scan,3r-framework}`（需要自动联网取数时加 `data-pipeline`）**保持同级兄弟关系**放入宿主 `skills/` 目录。
- **异地底座与冲突排查**：若 `invest-shared` 未放在业务 skill 同级目录，必须显式设置 `INVEST_SHARED_HOME` 指向 `invest-shared`（或 `invest-shared/scripts/`）；若已有同级旧目录（旧版 `earnings-teardown` / `risk-scan` / `3r-framework` / `g3-valuation` / `data-pipeline` / `shared`），先备份再删除，防止同级扫描同名冲突。
- **通用运行流程**：
  1. 联网备包初始化：`uv sync --project skills/data-pipeline --locked`，再用 `data_pipeline.py doctor` 自检；
  2. 一站式备料或轻量备包：`prepare <symbol>` 或 `build <symbol> --target <teardown|risk-scan|3r|all> --reuse --out <bundle.json>`（无内置生产者时由调用方按 `data-requirements.md` 自备合规包）；
  3. 契约预检：`python3 skills/<skill>/scripts/validate_market.py <bundle.json>`（`exit 0` 才开工）；
  4. 跑固化计算器（`calc_verify.py` / `run_bundle.py` / `run_3r_check.py` 等）→ 成文 → `lint_report.py --mode local`（或拆解 `accept_report.py`）验收。

## 三、运行环境定位与轻量依赖护栏

> **2026-12-07 目标调整**：实测确认 Gemini 云端沙箱无法执行脚本，项目不再以 Gemini + Google Drive 为运行目标，统一聚焦具备 Python 3.10+ 脚本执行能力的通用 Agent 环境（本机 / 服务器 / 容器）。

此前为跨环境保留的底层约束继续作为工程护栏：

| 维度 | 护栏约束 | 工程收益 |
|---|---|---|
| Python | 3.10+，**禁 3.11+ 特性**（`tomllib`、`datetime.UTC`、`StrEnum`、`str \| None` 注解需谨慎） | 兼容较宽泛的 Python 运行环境，不因新语法直接报错 |
| 依赖白名单 | 4 个核心 skill 只用标准库 + 轻量白名单 5 库（`pandas`/`numpy`/`scipy`/`matplotlib`/`openpyxl`）；**禁 `pyyaml` 及其他第三方** | 分析与校验零重型依赖，装好 Python 即可跑；联网第三方包隔离在 `skills/data-pipeline/pyproject.toml` |
| 零本机硬编码 | 业务脚本与文档不写死 `/Users/...`、`~/...` 或特定宿主目录 | 本机、Worktree、服务器、容器一致通过环境变量或参数传路径 |
| 原文定位双档 | 支持 `source.tier: line`（行号）与 `source.anchor: "section"`（段落定位） | 兼容 PDF 直读、SEC XBRL/HTML 等无稳定行号原件 |
| 契约解耦 | 业务 skill 通过 `bundle.json` 与数据源完全解耦 | 换生产者或离线测试不改业务计算与校验代码 |

> **历史云端命名与测试留存说明**：仓库内现有的 `cloud-manifest.txt`、`examples/cloud-report-sample.md`、`lint_report.py` 缺省 `--mode cloud` 及对应隔离测试暂保留（充当「无本机编排的最小可移植子集」与 919 测试基线；如需彻底移除另开一轮代码重构）。

## 四、怎么验轻量依赖与 3.10 兼容（静态 + 动态，缺一不可）

### 静态：扫 import

```bash
python3 skills/invest-shared/scripts/check_env.py            # 全仓
```

判据：只允许标准库 + 5 库；`try` 体内 import 且 handler 捕获 `ImportError` → 记 OPTIONAL（只报 INFO）；`try` 体内但没有捕获 `ImportError` → 判「假降级」违规。`skills/<name>/` 下带 `pyproject.toml` 的联网 skill（如 `skills/data-pipeline/`）默认跳过（可加 `--include-local` 强制扫描）；其余 4 个核心 skill 100% 严格扫描不变。

静态抓「声明了什么」，抓不到「运行时才 import 的分支」。

### 动态：在 3.10 纯标准库环境里真跑

```bash
# 只有标准库 —— 任何第三方 import 立刻 ImportError
uv run --isolated --no-project --python 3.10 <script> --help

# 标准库 + 白名单库
uv run --isolated --no-project --python 3.10 \
  --with pandas --with numpy <script> --help
```

**三个参数缺一不可**：

| 参数 | 作用 | 漏了会怎样 |
|---|---|---|
| `--no-project` | 不读当前 `pyproject.toml` | 项目依赖被悄悄装上，测不出真实依赖 |
| `--python 3.10` | 锁解释器版本 | 用本机高版本跑，3.11+ 语法问题测不出 |
| `--isolated` | 不吃 uv 用户级配置 | 继承全局配置，环境不干净 |

### 已知坑：裸 `uv run --isolated` 不算隔离

- 它只忽略项目 venv，仍会解析依赖并安装，也不锁 Python 版本。
- **环境变量的优先级高于 uv 现造的临时 venv**：`PYTHONPATH` 等会穿透，实测仍能 `ImportError` 或反过来误加载。
- 需要真正干净时用 `python -E`（忽略 `PYTHON*` 环境变量）或仓库里的 `runclean` 包装。`--isolated` 与 `-E` 是两层隔离，不是二选一。

### 动态能盖住什么、盖不住什么

| 约束 | uv 模拟 | 备注 |
|---|---|---|
| 标准库 + 5 库白名单 | ✅ | `--no-project` 下 import 第三方即报错 |
| Python 3.10 语法 | ✅ | 跨版本特性直接报错 |
| 无网络 | ⚠️ 部分 | uv 不拦 socket，需代码审查 |
| 绝对路径不存在 | ⚠️ 部分 | 本地仍能读到 `/Users/...`，靠静态扫 + 代码审查 |
| 内存 / 超时 | ❌ | 只有真跑才知道 |

## 五、数据契约硬规则

- **`0.0` = 已核实为 0；`null` = 取不到。** 禁止用 0 冒充缺失。表格里每个 0 都要能说出恒等式来源。
- **缺必需字段必须登记 `issues`**：未登记 → ERROR；登记后 → 合规，缺口照打。字段按 `severity` 三档报（`blocking` / `degraded` / `optional`）。
- **一手优先且不可降级**：L1 财报原文 > L2 结构化转载 > L3 第三方。财报科目永不接受 L3。
- **每个值带来源**：`tier` + `provider`（或原文 `file`+`line`+`quote` / `section`）；派生值标 `derived` 并绑公式。
- **口径决策留在主会话**，卡里只写机械可判的东西（字段名、容差、输出格式）。

## 六、改动纪律

- **只搬不改**：重构允许搬家、改引用、改字段名；判断规则、阈值、公式一个字不动。要动判据就另开一轮。
- **「没改判据」要用机械证据证明**，不是承诺。可靠做法：
  - `git diff <commit>^ <commit> -- <判据文件…>` 输出为空；
  - 拆分前后逐行比对（原件 474 行，456 行逐字保留，18 行只换指针，0 处语义变）。
- **不为让测试变绿而放宽**：删断言、放宽阈值、注释掉检查都算违规。确要放宽，**必须同时补一条能抓住原错误的新断言**。
- **放宽一条断言 = 让这条断言消失**。SKIP 分支尤其危险：`SKIP` 会把「有证据」和「一片空白」变成同一个结果。
- **反造假判据要立在可核性上，不要立在措辞上**。判断「是否说谎」做不到；判断「有没有给出能打开核对的凭证」可以。
- **搬家先用程序，不手抄**：写切分脚本 + 逐行比对脚本，比人工校对可靠一个数量级，且可重跑。
- **改功能必升版本号**：凡改动任意 skill 的方法论、数据契约、计算器、校验/验收规则、`cloud-manifest.txt` 或 CLI 接口，提交前必须同步递增对应 skill 的 SemVer（`SKILL.md` frontmatter/标题/页脚、`references/CHANGELOG.md`、`pyproject.toml` + `uv.lock`），并保证版本一致性单测通过。

## 七、验收基线

```bash
# 静态环境检查（4 个核心 skill 0 违规）
python3 skills/invest-shared/scripts/check_env.py
# 示例包：三个业务 skill 各自 0 ERROR / 0 WARN / 0 缺口
# 路径指针：check_paths.py --all-docs 四个 skill（含 data-pipeline）均 MISS=0
# 4 个核心 skill 测试（Python 3.10，只装白名单依赖）
uv run --isolated --no-project --python 3.10 \
  --with pytest --with pandas --with numpy --with matplotlib --with openpyxl \
  python -m pytest skills/invest-shared skills/earnings-teardown skills/risk-scan skills/3r-framework -q
# data-pipeline 本机测试（独立 uv 项目）
uv run --project skills/data-pipeline pytest skills/data-pipeline/tests/ -q
```

当前基线：**invest-shared 256 / earnings-teardown 313 / risk-scan 174 / 3r-framework 203**（4 个核心 skill 合计 **946 passed**）+ **data-pipeline 158 passed**（全仓合计 **1104 passed**）。
测试数量**只许增不许减**；删文件不许删测试。

## 八、提交纪律

- **逐个点名 `git add <文件>`，禁 `git add -A` / `git add .`**（会把缓存和再生文件混进提交）。
- 每个 commit 只装一个主题；提交后 `git show --stat` 自证只含该主题文件。
- 推送公开远端前，核对不含本机绝对路径、密钥与个人标识信息。

## 九、已知遗留

| 项 | 状态 |
|---|---|
| Markdown → HTML 渲染剥离与自主生成 | 已调整（2026-12-09）：已移除 `tools/build_report_html.py` 及 `3r-framework` / `risk-scan` 归档 HTML 模板（原 2026-12-05 自 `earnings-teardown` 迁出）；业务 skill 仍以 Markdown + 可选 PNG 图表为计算、验收与归档真源，如需交付 HTML 呈现则不绑固定转换器或模板，由 Agent 根据自身审美自由生成 |
| `invest-db` 半剥离 | 拆解只产「候选提取物」（原文片段 + 行号 + 用途），入库归独立流程 |
| 单期包期数门槛 | 只拿一期季报组包会因期数不足判 ERROR，需逐条登记 `issues`；属契约设计 |
| 3R 沙箱兼容 | 已完成（静态 `check_env.py` 56 文件 0 违规 + Python 3.10 纯标准库动态冒烟 `test_sandbox_compat.py` 全过） |
| 数据依赖路径 | 已全部可配置（2026-12-05）：3R 数据包 / `--dir` / `--verify-dir` / `--db-root` 一律传参，`invest-shared` 位置由 `INVEST_SHARED_HOME` 覆盖；拆解转写根由 `--transcripts-dir` / `TRANSCRIPTS_DIR` / `IR_MATERIALS` 解析，本地与云端同一开关；文档零本机绝对路径（测试机械扫描） |
| risk-scan 重构（三市场 + 固化 + 瘦身 + 沙箱兼容） | 已完成并合并回 `main`（2026-12-05）：三市场一等公民 `market_specs.py` / `markets/{cn,hk,us}/requirements.md` / `validate_market.py`；固化 `calc_solvency.py` 与 `calc_fin_sub_ocf.py` 并接入 7 段 `run_bundle.py`；`report_assertions.py` / `lint_report.py` 双模验收 + 云端样例；`SKILL.md` 571→127 行瘦身与外部引用可选化；三市场真实一手数据实跑修补 3 处跨市场口径缺陷；静态 `check_env.py` 62 文件 0 违规 + 3.10 沙箱动态验收全过 |
| data-pipeline 数据源分层重构（Filings-First）+ 10× 性能引擎 | 已完成并合并回 `main`（2026-12-05）：数据源层级反转为 L1 财报原文（CNINFO/HKEX 三表解析 / SEC XBRL）→ L1.5 电话会索引 → L2 结构化转载，L1 覆盖 L2、偏差 >2% 入 `reconciliation_warnings`、港股原币自动归位（`currency=CNY` / `quote_currency=HKD`）；并发 + 连接池 + 本地直调 + 多核 PDF + 持久化解析缓存，端到端 3–8×、批量约 65×；六只真实标的（茅台/腾讯/苹果/美的/安踏/耐克）18/18 skill 校验组合 0 ERROR；静态 `check_env.py` 66 文件 0 违规 + 全量 **852 passed** |
| 全仓自下而上架构回归重构 | 已完成（2026-12-05）：下沉 `shared_locator` / `path_checker` / `market_base` / `report_lint` 至 `invest-shared`；`paths.py` / `platform.toml` / `record_audit_metrics.py` 去本机硬编码；补齐 `invest-shared/cloud-manifest.txt` 与联合云端隔离闭环测试；三 skill 补齐 `check_paths.py --all-docs` 与 Python 3.10 沙箱兼容测试对称性；静态 `check_env.py` 66 文件 0 违规 + 全量 **732 passed** |
| 语义拔插全程粘合（`invest-shared` 中性契约 + `data-pipeline --reuse`） | 已完成（2026-12-05）：三业务 skill 零改动、`invest-shared` 零生产者耦合；`data-bundle.md` §0 补齐中性发现与复用两步快检契约（单测守门）；`data-pipeline` `build` 支持 `--reuse`（`manifest.built_date` + `meta.as_of` 双轨新鲜度 + 期次 + 目标需求单四重快检）与 `--refresh`，`SKILL.md` 对齐下游唤醒词与交接协议；全仓合计 **861 passed**（沙箱 4 skill 735 + `data-pipeline` 126） |
| 放弃 Gemini 云端运行目标 | 已调整（2026-12-07）：实测确认 Gemini 沙箱无法执行脚本，项目不再以 Gemini + Google Drive 为运行目标，统一聚焦本机/服务器/容器等具备 Python 脚本执行能力的通用 Agent 环境；保留轻量依赖白名单、Python 3.10 兼容与零本机路径硬编码作为可移植护栏；历史 `cloud-manifest.txt` / `--mode cloud` / 样例测试暂保留以维持 919 基线，后续按需另开代码清理 |
| Docker 打包脚本与零配置运行方案 | 已完成并验证（2026-12-08）：新增 `Dockerfile`（双隔离 venv + Node 22 + 预装 `westock-data-skillhub@1.0.5` + `fonts-wqy-zenhei`）、`.dockerignore`、`docker/entrypoint.sh`（自动改写 loopback `LOCAL_PROXY`）、`docker-compose.yml`、`.env.example`、`./invest-docker`、`.github/workflows/docker.yml`、`test_docker_packaging.py` 与 `render_charts.py` 跨平台中文字体回退（`3r-framework` v2.14.2）；实测镜像构建（1.07GB）与容器内 `924 passed` / 双 venv 隔离 / CJK 出图全过（合入 `main` 后全量 **930 passed**）；仓库仅保留打包脚本，本地验证镜像已清理不常驻 |
| `3r-framework` v3.0 重构与提价权闭环 | 已完成并验证（2026-12-09，v3.0.1；2026-12-10 v3.0.2 对齐去 HTML 转换器）：三市场需求单将毛利/成本、`sell_expense`（CN/HK）/ `sga_expense`（US）、应收、合同负债/`adv_receipts`/递延收入升为 `degraded`；新增 `scripts/pricing_power.py` 接入 `run_3r_check.py`（6 核心计算器，含 CAS 2020 `adv_receipts` 合并、毛销差恶化预警、负号费用拦截与高增无危机提示）；`SKILL.md` 重构为 `M0 + B1–B6 + P1–P2 + V1` 十项骨架（80 行），G3 / 招投标 / 公用事业 / 烟蒂 / 快筛 / 分诊抽离至 `adapters/`，历史文档归档 `references/archive/`；`report_assertions.py` 移除机械 `T1`、`T2` 降为 `WARN`、新增防绕过 `Q1–Q3` 实质门；`invest-shared` `path_checker.py` 原生支持 `adapters/`（v1.2.1 → v1.2.2）；全仓合计 **951 passed**（沙箱 4 skill `800` + `data-pipeline` `151`） |
| `earnings-teardown` v2.0 瘦身重构与实质门闭环 | 已完成并验证（2026-12-10，v2.0.0 → v2.0.2）：`calc_verify.py` 新增 `calc_margin_bridge` / `calc_attribution_check` / `calc_capex_asset_check`；5 必读 + 2 本机文档精简重构 + 6 插件抽离 `adapters/`；7 节模板与 `Q1–Q3` 实质门闭环 |
| `earnings-teardown` v3.0 三层滚动窗口与侦探式三阶六向雷达重构 | 已完成并验证（2026-12-11 `v3.0.0`；2026-12-12 `v3.0.1` 携程伴读 3 条整改）：`v3.0.0` 拆分 `calc_verify.py`、新增 `_rolling_window.py`（1Q/TTM/2Y-FY 三层滚动）、确立侦探式三阶六向破案法并升级 `Q1` 实质门；`v3.0.1` 落地反数据易得性偏差同行雷达、披露黑箱禁打包单因归因（严格隔离 L1 实锤与 L3 推论）及 `W1` MD/HTML 英文缩写与内部编号首现释义告警（协同 `invest-shared v1.2.4` + `analysis-principles v1.1.1`）；全仓核心 4 skill **867 passed**（含 `data-pipeline` 合计 **1018 passed**） |
| `risk-scan` v2.0 统一规则、Layer 1 固化体检与实质门重构 | 已完成并验证（2026-12-10，v2.0.0 → v2.0.2）：新增纯标准库 `calculators/calc_layer1_signals.py` 接入 `run_bundle.py` `[8/8]`（存贷双高与季报自动年化现金收益率 / 严格相邻年度与同年对齐的存货周转与资产背离 / 存货陷阱三信号 / 减值优先利润四分法与扣非占比 / 严格相邻净现比与 R066 透支分红）；修补港股 `core_optional_other_income_absent=True`、`calc_solvency.py` 标准速动 `(current_assets - inventory) / current_liabilities` 口径对齐与负成本/费用 `warnings` 告警；`SKILL.md` 并行加载 `analysis-principles` 并精简为 6 步主干，`rules-methodology.md` 建立自洽闭环 `Layer 0 + M1–M5 + C1–C7 + Layer 2` 规则表（废除冲突的 `segments/01–10`、`DISTILLED.md` 与误留 HTML，说明归档 `references/archive/README.md`），非制造业/财务子公司/主动被动下滑/可选排优抽离至 `adapters/` 4 插件；新建结论前置 6 节模板 `templates/report-template.md`，`report_assertions.py` 放宽普通说明 bullet 误杀但全量拦截内部禁词、升级结论置顶 `S1` 与反绕过 `S2`/`Q1`/`Q2`/`V1`（10 项全绿）；移除固定 HTML 转换脚本绑定；全仓合计 **994 passed**（沙箱 4 skill `843` + `data-pipeline` `151`） |
| 携程伴读 3 条反馈推广至 `3r-framework` 与 `risk-scan` | 已完成并验证（2026-12-12）：① `invest-shared v1.2.5` 下沉共用 `check_w1_abbreviations` 与 `run_lint_cli(..., with_html=True)`，`analysis-principles v1.1.2` 同步分工表；② `3r-framework v3.0.4` 与 `risk-scan v2.0.4` 接入 `W1` / `--html`（`W1-HTML`）非阻断告警、补齐样例与模板首现中文释义，并落地反数据易得性偏差（必纳全球透明上市龙头、综合巨头 L1+定性互证、上游供给查上市上游 L1）与披露黑箱禁打包单因归因规则；核心 4 skill **873 passed**，全仓合计 **1024 passed** |
| `earnings-teardown` v4.0.0 议题优先架构重构与 STE 100% 升级 | 已完成并验证（2026-12-12）：① `invest-shared v1.3.0` + `analysis-principles v1.2.0` 新增 `check_w2_ste`（MD/HTML 含 SVG 中文 STE 100% 简洁主动无黑话告警，`W2` / `W2-HTML`）；② `earnings-teardown v4.0.0` 重构为「核心结论 → 一、核心议题拆解 → 二、基本盘与财务状况核查 → 三、研究附录（3.1/3.2/3.3）」论文式 4 段骨架与「动态分析透镜」，去除隐喻化表达与三行样板，`adapters/` 收敛为硬会计与行业防坑触发器（不固化公司档案/竞品清单）；③ `report_assertions.py` 与 `lint_report.py` / `accept_report.py` 双向兼容 v4/v3 骨架并接入 `W2`，新增 `test_report_gates_v4.py`（+7 单测）；核心 4 skill **882 passed**，全仓合计 **1033 passed** |
| 编译—研判—水合 10× 预编译快路径架构与上游原件卫生加固 | 已完成并验证（2026-12-13）：① `data-pipeline v0.3.0` 补齐 US XBRL `SellExpense+AdminExpense→SGA`、扩充 `InterestExpense`、`PPE_Gross−PPE_AccumDep→TotalFixedAsset`、`ShareBasedCompensation` 与 `manifest.xbrl_supplemental`，升级 HTMLParser 栈剥离 `<ix:header>/<ix:hidden>` 隐藏块与脏 TXT 自动重构、同报告期去重、网页电话会导航清洗与标题优先期次校核（同步 `3r-framework` `sec_html2txt.py` 与 `earnings-teardown` `check_transcripts.py`）；② `invest-shared v1.4.1` 新增业务无关内核 `dossier_core.py`、`hydrate_core.py`、`compile_dossier.py`、`hydrate_report.py`，提供 0–1 轮有界补证（`--resolve-evidence` + Wave 2 复用 `--out-dir` 保留补证）、严格 `≤24 KB` UTF-8 字节封顶、`parse_judgment` 剥离末行 `DONE`、`audit_numeric_grounding` 多期全口径数池（FY/YTD/SQ/TTM/财司还原）与 `core_margin`/`operating_margin` 分离审计及 `--check-cross-ring` 跨环冲突校验；③ `3r-framework v3.1.1` / `risk-scan v2.1.1` / `earnings-teardown v4.1.1` 各自落盘 `compile_ring.py` 与 `hydrate_ring.py`（声明式 `valuation_params` 含港股双币种 `fx` 与 `UNRESOLVED_PLACEHOLDER` 强校验、进程内实跑 `dcf_scenario`/`implied_growth_revalue`、`W2` 中文 STE 100% 内嵌、全门禁零放宽、无静默 `--skip-h8` 且子进程透传 `-B` 兼容只读目录），新增 3 市场端到端测试与对接文档 `docs/handoff-compiled-fastpath-10x.md`；核心 4 skill **910 passed**，全仓合计 **1064 passed** |
| 单类股美股 `sec_xbrl` `dei` 股本封面行挤占 `FY` 配额修复 | 已完成并验证（2026-12-14，`data-pipeline v0.3.1`）：`sec_xbrl.py` 新增 `_has_statement_fields()` 并在 `_filter_by_years()` 与同日 `FY/Q` 去重时过滤仅含 `dei:EntityCommonStockSharesOutstanding` 封面股本的虚增 `FY` 行，防止 `SPGI`/`AAPL`/`MSFT` 等单类股美股 10 年资产负债表被腰斩及误覆盖 `10-Q`；同步 `field_mapper.py` `infer_fiscal_year_end()` 跳过 `fp_trusted` 封面行防错猜 `02-07`；全仓 **1065 passed**（910 + 155） |
| 预编译快路径 3R 跨年定性深度与《商界局外人》10 年 5 方向资本配置补全（方案 A） | 已完成并验证（2026-12-14，`invest-shared v1.4.2` + `3r-framework v3.1.2`）：`dossier_core.py` 扩充 `ma_divestiture`/`capital_allocation`/`strategy_candor` 锚点、倒序年报分层窗口（近 1 中报 + 至多 4 年报，历史年报预留纵向配额）与电话会管理层 Q&A 关键词；`compile_ring.py` 新增 `_summarize_3r_check` 全 6 计算器摘要、`_build_outsiders_capital_ledger`（10 年 5 方向台账）与 `_select_qualitative_evidence`（跨年原文摘录与战略漂移 5 步核验）；`hydrate_ring.py` 落盘 `Right People` 10 年资本配置台账表；全仓 **1067 passed**（912 + 155） |
| 预编译快路径跨环截断修复（`dossier_core` + `risk-scan` + `earnings-teardown`） | 已完成并验证（2026-12-14，`invest-shared v1.4.3` + `risk-scan v2.1.2` + `earnings-teardown v4.1.2`）：① `dossier_core.py` 扩充 L0 风险词、改公告按同桶日期降序、改 `build_note_index` 按最新中报+年报倒序分文件配额，并在 `render_dossier_markdown` 实现按分类轮询均衡配额与 `>24 KB` 省略提示；② `risk-scan` `compile_ring.py` 新增 `_summarize_run_bundle` 保留 `[1/8]`–`[8/8]` 全段（重点保 `[7/8]` 排险红灯/`[8/8]` Layer 1/告警/缺口）、修复 `0.0` 真零显示、输出全量公告统计与缺公告护栏、直嵌审计/承诺原文与附注地图并扩充 `risk_summary_for_3r.json`，`hydrate_ring.py` 在 `## 数据口径` 显式回填计算器 `gaps`/`zero_defaults`/`warnings`；③ `earnings-teardown` `compile_ring.py` 在 `brief_teardown.md` 完整内嵌三层滚动核心表、近五季资产负债表、`calc_verify.py` 质量穿透（比率桥/归属切割/转固监测）、同业对比、公告/电话会原文 L1/L1.5 摘录、附注地图与结构化 Wave-1 摘要，`hydrate_ring.py` 补全表 B（费用率/核心获现率/DSO-DIO）与表 C（存货/固定资产）且保持 `W1`/`W2` 零告警；全仓 **1070 passed**（915 + 155） |
| P1 十年《商界局外人》资本配置全口径补全、同年季报排序与 `Q2` 反单季退化门禁 | 已完成并验证（2026-12-16，`data-pipeline v0.3.2` + `invest-shared v1.4.4` + `3r-framework v3.1.3`）：① `data-pipeline` `sec_xbrl.py` 与 `bundle_builder.py` 新增 `AcquisitionsPaid`/`DebtIssued`/`DebtRepaid`/`net_debt_issued` 透出至 `manifest.xbrl_supplemental`；② `invest-shared` `dossier_core.py` 升级 `_filing_year_desc_key` 精确识别完整日期与期次确保同年选最新季报（Q3 优先于 Q1），并对季报主摘录设 45% 上限防 10-Q 饿死最新年报；③ `3r-framework` 新增纯标准库 `scripts/capital_allocation.py`（接入 `compile_ring.py` 与 `cloud-manifest.txt`），补齐 `interest_bearing_debt` 优先有息负债、单位自适应 `xbrl_supplemental`、分红+回购+并购资金来源判定（`funding_verdict`）、诚实 `shares_span` 股本缩减+加权股本交叉核验、同匹配年份 SBC 占比及「`NOPAT ÷ 期末投入资本（含商誉）`」重大并购前后 ROIC 追踪；`hydrate_ring.py` 扩展 P1 资本配置表（含累计/变动列、OCF/SBC/净外部融资或净发债/含商誉 ROIC 行及汇总结论）并将 10 年累计 OCF/CapEx/FCF 入真值池；`report_assertions.py` `check_q2()` 严禁正文 P1 退化为单季切面；全仓 **1075 passed**（919 + 156） |
| 预编译底座 + 开放式侦探查证（联网检索与原件翻查解封 + `web_evidence` 契约 + `TX-*` 硬核销门） | 已完成并验证（2026-12-16）：① `invest-shared`：`hydrate_core.py` 新增 `parse_web_evidence`/`validate_web_evidence`/`render_web_evidence_section` 及 `[W*]`/`L3-核`/`L1-竞品` 外部句子真值隔离（本公司财务指标仍 100% 零放宽审计）；`dossier_core.py` 支持 `prior_moat_anchor.md` 与结构化 `prior_tracking.json` 摄入、扩充港股投资收益/公允价值/其他承担锚点并放宽上季电话会至 3 组关键词窗；② `3r-framework`：B2 模板升格为「受攻史+侵略者经济账 / 出击史边界 / 锁定三层与 L3 分发 / 鱼塘四指标表 / 反证搜索」，优先保留 `prior_moat_anchor` 并水合 `web_evidence`（缺出处或日期阻断 `WEB_EVIDENCE_UNGROUNDED`）；③ `earnings-teardown`：解封盒内原件跨季追查与原生联网竞品/反证核查，新增 `PRIOR_TRACKING_OMITTED` 阻断门禁防漏核销上期 `TX-*` 台账；④ `risk-scan`：解封外部 L0 监管/诉讼/做空联网风险雷达并接入 `web_evidence` 水合；全仓 **1099 passed**（941 + 158，另外部 `gemini-dock` 解封 `google:search`/`google:browse`、只读翻查 `materials/` 与 `stage_prior_context` 单测 **13 tests OK**） |
| 预编译快路径三市场（A/US/HK）单位、口径与真值接地 12 项缺陷全量修复 | 已完成并验证（2026-12-16）：① `invest-shared`：单位上溯缩放识别人民币`元`/`in millions`/`千元`、US BS 升序取最新列（`bs_pick_last`）与负债权益切段/`预付款项`、L1 利息 `interest_expense_horizon`（`ytd`/`fy`/`sq`）与商誉/利息期次标注、剔除虚构占位词并泛化 Non-IFRS 剔 AI 正则、`bundle_io` 反向 FX 倒数与去歧义兜底、`hydrate_core` 收缩假定语态免误杀真实扣减（P0 #1/P1 #5/#9a/P2 #10/#11/#12）；② `data-pipeline`：`filings_fallback` 新增英文资产负债表与 `in millions/thousands` 单位识别，修复港股双空格 5 列年报/三季报`資本開支`回溯 50 行表头选列（P0 #2/P1 #9b）；③ `earnings-teardown`：表 C 缺定期存款历史期次严格标「—」禁以狭义净现金混充、L1 商誉冠名期次（P1 #9/表 C 混拼）；④ `risk-scan`：`compile_ring` 透出 `latest_cash_yi` 至 `hydrate_ring._extract_ground_truth` 修复死路径、bundle 已有 `interest_expense` 或口径/期次不匹配时跳过误除并补 `FYxxxx末` 商誉跨期警示（P0 #3/#4/P1 #9c）；⑤ `3r-framework`：禁陈旧年报股本覆盖最新 bundle、`ten_year_metrics` 缺年折线保 `null`/柱图剔缺年禁补零、`goodwill_yi` 标期次（P1 #6/#7/#9d）；实跑 CN/US/HK 离线探针全过，全仓 **1095 passed**（937 + 158，另外部 `gemini-dock` HK 核数师泛化 **12 tests OK**） |
| 预编译快路径 7 项功能退化全量修复（港股 L1 解析 + 三环编译/水合保真） | 已完成并验证（2026-12-16，`invest-shared v1.5.0` + `3r-framework v3.2.0` + `risk-scan v2.2.0` + `earnings-teardown v4.2.0` + `data-pipeline v0.4.0`）：① `invest-shared` 新增 `term_deposits`/`non_ifrs_net_profit`（87 字段）、`bundle_io.extract_fx_rate`、`TTM` 释义与 `W1` 连字符/`非`/行内代码防误报、`dossier_core` 港股双空格 PDF/目录行拦截/`佔收入總額百分比`/`股份回購及註銷`/非空行窗口/轮询预算/`(?<![A-Za-z0-9])` 期次筛选/`inventory`+`AR` 实质性门控/同伴文档与 L1 附注抽取及 `select_evidence_by_priority` 跨分类轮询防饥饿（`Audit Opinion` 组内第 0）；② `3r-framework` `run_3r_check` 自动透传 FX/股本联动 `gold_content` 与 `roiic`、`compile_ring` 取消 `0.92`/`0.45`/`18.0` 硬编码并增补同业摘要与 `buyback_percentile`、分层轮询保底 `capital_allocation`/`strategy_candor`/`ma_divestiture`/`transcripts`、`hydrate_ring` 渲染同业表与 `--charts-dir` 可选出图；③ `risk-scan` 新增 `## L1 财报附注补充穿透`（审计意见置顶、广义流动比率、L1 利息保障、商誉及新增+预付防误判、应计/现金 CapEx 与扣预付 FCF）、轮询 `10 KB` 证据预算及缺附注必先 `need_evidence` 门禁；④ `earnings-teardown` 五季表/表 C 新增定期存款与广义净现金、核心利润缺项回退营业利润、单季同比/环比、轮询 `14.5 KB` 证据（保 `2026Q2_transcript_ir.md`/`Note 16`/`2026H1.json`）、L1 附注与经营补充数据、前次跟踪项防伪造及 STE 禁词扩充；⑤ `data-pipeline` 持久化 `meta.fx_rate`/`fx_date` 并将 `filings_fallback` 升至 `PARSER_VERSION 2.7` 解析港股定期存款/预付/利息/应计 CapEx/Non-IFRS 净利（同步更新三环 `hk/requirements.md`）；全仓 **1090 passed**（核心 4 skill **933 passed** + `data-pipeline` **157 passed**） |
| 移动端友好短段排版与零删减全链升级 | 已完成并验证（2026-12-16，`invest-shared v1.5.1` + `3r-framework v3.2.1` + `earnings-teardown v4.2.1` + `risk-scan v2.2.1`）：① `invest-shared` `analysis-principles v1.2.1` §六 #17 立规「移动端友好短段排版（零删减）」，`hydrate_core.py` 新增纯标准库 `format_mobile_readability()`（深度 0 断句、大括号/引文/加粗/表格/代码块/排雷结论标记/尾注安全保护与 3R `Q1` 提价权首块锁定）及 `compile_citations()` 保留列表缩进修复；② `3r-framework v3.2.1` 将原单行超长 `**资本配置汇总**` 拆为分层子条、`report_assertions.check_q2` 增 `in_auto_cap_summary` 状态机防退化、`compile_ring` 升级子标题蓝图；③ `earnings-teardown v4.2.1` 增补 `上期跟踪项复核` 空行与模板呼吸感；④ `risk-scan v2.2.1` 新增 `_compress_period_messages()` 折叠跨期重复缺口并列表化告警，严格保持 11 项 lint 输出不变（另外部 `gemini-dock` `wrap_fast_brief` 同步排版提醒）；全仓 **1103 passed**（核心 4 skill **945 passed** + `data-pipeline` **158 passed**，另外部 `gemini-dock` **13 tests OK**） |
| `3r-framework v3.2.2` 引入 B2「等额资金绝望测试」 | 已完成并验证（2026-12-16）：① `SKILL.md` 与 `references/report-narrative.md` 确立 `B1` 客户侧「抹掉测试」（防衰退物种与伪需求）× `B2` 进攻者侧「等额资金绝望测试」（给你同样多的钱复刻相同/类似服务，最绝望的「钱买不到」结构性卡点在哪，防烧钱/先发假护城河）双门分工；② `references/competitive-history-research.md` 新增 `§0 等额资金绝望测试` 并与 `§1–§3` 受攻战史及侵略者经济账交叉印证（更新 `§6`）；③ `scripts/compile_ring.py` 预编译指南与 `B1`/`B2` 输出模板及外部 `gemini-dock` `wrap_fast_brief` 同步落地（新增单测验证，`check_env.py` 84 文件 0 违规、`check_paths.py` OK=137 MISS=0、`3r-framework` **203 passed**、外部 `gemini-dock` **13 tests OK**） |

## 十、常见坑

1. **巨件会淹掉判据**：`CHANGELOG`、`history` 类文档不要进正文引用链；版本史用 `git log`。
2. **行号并非所有原件都有**：PDF 直读、SEC XBRL/HTML 等无稳定行号原件需保留 `section` 段落定位路径。
3. **删文件先查引用**：删一个文件必须同时改掉所有指向它的引用，否则留下死链（`check_paths.py` 能抓 `references/…` 这类指针，但抓不到正文里的散落提及）。
4. **`0` 最危险**：读成「没有」还是「取不到」，决定后面所有比率是否有意义。
5. **指标是尺子不是成绩单**：目标没达成就报差距和原因，不要改口径去凑。
