# AGENTS.md — 项目知识

> 给在这个仓库干活的 Agent 读。人读的安装/使用说明在 `README.md`，这里只放**会做错事的那些事**。
> 最后更新：2026-12-05

## 一、这是什么

`invest-skills` 是三个业务分析 skill + 一层共享契约 + 一个本机联网数据生产者。业务 skill **不取数**：外部或 `data-pipeline` 按 `data-requirements.md` 准备 JSON 数据包，业务 skill 负责校验、计算、按方法论成文。

```
skills/
├── invest-shared/       字段字典、数据包契约、校验器、判断准则（基础层，双端兼容，必须与其余 skill 同级安装）
├── earnings-teardown/   财报拆解（双端兼容）
├── risk-scan/           财报排雷（双端兼容）
├── 3r-framework/        3R 分析含 G3 估值（双端兼容）
└── data-pipeline/       本机联网数据生产者（V2 Filings-First：L1 财报核心 → L1.5 电话会 → L2 兜底与行情；独立 pyproject.toml + uv 管理第三方依赖，零 acorn 依赖，不进 Gemini 沙箱）
```

## 二、双端运行：本机 与 Gemini 沙箱

同一份 skill 要在两种环境里跑：本机（Hermes，完整能力）与 Gemini 沙箱（受限）。

**先纠正一个常见误解：沙箱里有 Python，不是「无 Python 环境」。** 真实约束是下面这张表。

| 维度 | 沙箱约束 | 后果 |
|---|---|---|
| Python | 3.10+，**禁 3.11+ 特性**（`tomllib`、`datetime.UTC`、`StrEnum`、`str \| None` 注解需谨慎） | 用 3.11 语法直接 SyntaxError / AttributeError |
| 依赖 | 标准库 + **预装 5 库**（`pandas`/`numpy`/`scipy`/`matplotlib`/`openpyxl`）；**禁 `pyyaml` 及其他第三方** | 业务脚本一律纯标准库；`pandas`/`matplotlib` 只在允许处用 |
| 是否可装包 | **不保证**能 pip 安装 | 任何「缺了再装」的思路都不成立，必须在白名单内 |
| 文件读取 | **流式**，拿不到行号 | `source.tier: line`（文件+行号+原文片段）在沙箱不可用，只能降到 `tier: section`（段落定位） |
| 文件系统 | Google Drive 上的 JSON / Markdown 读写 | 路径只能用相对路径或 Drive 路径；不得依赖本机绝对路径 |
| 数据 | 对端按 `data-requirements.md` 自备数据包 | 不由我们代跑取数 |

推论：**纯标准库的脚本本来就该能在沙箱里跑**。设计「云端方案」时不要假设「没有 Python」——那个假设会导出一整条不必要的手工路径。

## 三、怎么验沙箱兼容（静态 + 动态，缺一不可）

### 静态：扫 import

```bash
python3 skills/invest-shared/scripts/check_env.py            # 全仓
```

判据：只允许标准库 + 5 库；`try` 体内 import 且 handler 捕获 `ImportError` → 记 OPTIONAL（只报 INFO）；`try` 体内但没有捕获 `ImportError` → 判「假降级」违规。`skills/<name>/` 下带 `pyproject.toml` 的本机联网 skill（如 `skills/data-pipeline/`）默认跳过（可加 `--include-local` 强制扫描）；其余 4 个沙箱 skill 与 `tools/` 100% 严格扫描不变。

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
| 流式读、拿不到行号 | ❌ | 对端 API 限制，本地模拟不出 |
| 绝对路径不存在 | ⚠️ 部分 | 本地仍能读到 `/Users/...`，靠静态扫 + 代码审查 |
| 内存 / 超时 | ❌ | 只有真跑才知道 |

## 四、数据契约硬规则

- **`0.0` = 已核实为 0；`null` = 取不到。** 禁止用 0 冒充缺失。表格里每个 0 都要能说出恒等式来源。
- **缺必需字段必须登记 `issues`**：未登记 → ERROR；登记后 → 合规，缺口照打。字段按 `severity` 三档报（`blocking` / `degraded` / `optional`）。
- **一手优先且不可降级**：L1 财报原文 > L2 结构化转载 > L3 第三方。财报科目永不接受 L3。
- **每个值带来源**：`tier` + `provider`（或原文 `file`+`line`+`quote` / `section`）；派生值标 `derived` 并绑公式。
- **口径决策留在主会话**，卡里只写机械可判的东西（字段名、容差、输出格式）。

## 五、改动纪律

- **只搬不改**：重构允许搬家、改引用、改字段名；判断规则、阈值、公式一个字不动。要动判据就另开一轮。
- **「没改判据」要用机械证据证明**，不是承诺。可靠做法：
  - `git diff <commit>^ <commit> -- <判据文件…>` 输出为空；
  - 拆分前后逐行比对（原件 474 行，456 行逐字保留，18 行只换指针，0 处语义变）。
- **不为让测试变绿而放宽**：删断言、放宽阈值、注释掉检查都算违规。确要放宽，**必须同时补一条能抓住原错误的新断言**。
- **放宽一条断言 = 让这条断言消失**。SKIP 分支尤其危险：`SKIP` 会把「有证据」和「一片空白」变成同一个结果。
- **反造假判据要立在可核性上，不要立在措辞上**。判断「是否说谎」做不到；判断「有没有给出能打开核对的凭证」可以。
- **搬家先用程序，不手抄**：写切分脚本 + 逐行比对脚本，比人工校对可靠一个数量级，且可重跑。

## 六、验收基线

```bash
# 静态环境检查（沙箱 4 skill + tools/ 0 违规）
python3 skills/invest-shared/scripts/check_env.py
# 示例包：三个业务 skill 各自 0 ERROR / 0 WARN / 0 缺口
# 路径指针：check_paths.py --all-docs 四个 skill（含 data-pipeline）均 MISS=0
# 沙箱 4 skill 测试（Python 3.10，只装白名单依赖）
uv run --isolated --no-project --python 3.10 \
  --with pytest --with pandas --with numpy --with matplotlib --with openpyxl \
  python -m pytest skills/invest-shared skills/earnings-teardown skills/risk-scan skills/3r-framework -q
# data-pipeline 本机测试（独立 uv 项目）
uv run --project skills/data-pipeline pytest skills/data-pipeline/tests/ -q
```

当前基线：**invest-shared 220 / earnings-teardown 243 / risk-scan 142 / 3r-framework 158**（沙箱 4 skill 合计 **763 passed**）+ **data-pipeline 139 passed**（全仓合计 **902 passed**）。
测试数量**只许增不许减**；删文件不许删测试。

## 七、提交纪律

- **逐个点名 `git add <文件>`，禁 `git add -A` / `git add .`**（会把缓存和再生文件混进提交）。
- 每个 commit 只装一个主题；提交后 `git show --stat` 自证只含该主题文件。
- 推送公开远端前，核对不含本机绝对路径、密钥与个人标识信息。

## 八、已知遗留

| 项 | 状态 |
|---|---|
| Markdown → HTML 渲染剥离 | 已完成（2026-12-05）：`build_report_html.py` 已从 `earnings-teardown` 迁出至独立交付工具 `tools/build_report_html.py`，业务 skill 只交 Markdown + 图表清单，且零外部仓库硬编码 |
| `invest-db` 半剥离 | 拆解只产「候选提取物」（原文片段 + 行号 + 用途），入库归独立流程 |
| 单期包期数门槛 | 只拿一期季报组包会因期数不足判 ERROR，需逐条登记 `issues`；属契约设计 |
| 3R 沙箱兼容 | 已完成（静态 `check_env.py` 56 文件 0 违规 + Python 3.10 纯标准库动态冒烟 `test_sandbox_compat.py` 全过） |
| 数据依赖路径 | 已全部可配置（2026-12-05）：3R 数据包 / `--dir` / `--verify-dir` / `--db-root` 一律传参，`invest-shared` 位置由 `INVEST_SHARED_HOME` 覆盖；拆解转写根由 `--transcripts-dir` / `TRANSCRIPTS_DIR` / `IR_MATERIALS` 解析，本地与云端同一开关；文档零本机绝对路径（测试机械扫描） |
| risk-scan 重构（三市场 + 固化 + 瘦身 + 沙箱兼容） | 已完成并合并回 `main`（2026-12-05）：三市场一等公民 `market_specs.py` / `markets/{cn,hk,us}/requirements.md` / `validate_market.py`；固化 `calc_solvency.py` 与 `calc_fin_sub_ocf.py` 并接入 7 段 `run_bundle.py`；`report_assertions.py` / `lint_report.py` 双模验收 + 云端样例；`SKILL.md` 571→127 行瘦身与外部引用可选化；三市场真实一手数据实跑修补 3 处跨市场口径缺陷；静态 `check_env.py` 62 文件 0 违规 + 3.10 沙箱动态验收全过 |
| data-pipeline 数据源分层重构（Filings-First）+ 10× 性能引擎 | 已完成并合并回 `main`（2026-12-05）：数据源层级反转为 L1 财报原文（CNINFO/HKEX 三表解析 / SEC XBRL）→ L1.5 电话会索引 → L2 结构化转载，L1 覆盖 L2、偏差 >2% 入 `reconciliation_warnings`、港股原币自动归位（`currency=CNY` / `quote_currency=HKD`）；并发 + 连接池 + 本地直调 + 多核 PDF + 持久化解析缓存，端到端 3–8×、批量约 65×；六只真实标的（茅台/腾讯/苹果/美的/安踏/耐克）18/18 skill 校验组合 0 ERROR；静态 `check_env.py` 66 文件 0 违规 + 全量 **852 passed** |
| 全仓自下而上架构回归重构 | 已完成（2026-12-05）：下沉 `shared_locator` / `path_checker` / `market_base` / `report_lint` 至 `invest-shared`；`paths.py` / `platform.toml` / `record_audit_metrics.py` 去本机硬编码；补齐 `invest-shared/cloud-manifest.txt` 与联合云端隔离闭环测试；三 skill 补齐 `check_paths.py --all-docs` 与 Python 3.10 沙箱兼容测试对称性；静态 `check_env.py` 66 文件 0 违规 + 全量 **732 passed** |
| 语义拔插全程粘合（`invest-shared` 中性契约 + `data-pipeline --reuse`） | 已完成（2026-12-05）：三业务 skill 零改动、`invest-shared` 零生产者耦合；`data-bundle.md` §0 补齐中性发现与复用两步快检契约（单测守门）；`data-pipeline` `build` 支持 `--reuse`（`manifest.built_date` + `meta.as_of` 双轨新鲜度 + 期次 + 目标需求单四重快检）与 `--refresh`，`SKILL.md` 对齐下游唤醒词与交接协议；全仓合计 **861 passed**（沙箱 4 skill 735 + `data-pipeline` 126） |

## 九、常见坑

1. **巨件会淹掉判据**：`CHANGELOG`、`history` 类文档不要进正文引用链；版本史用 `git log`。
2. **行号依赖是单端的**：`tier: line` 只在本机成立；任何跨端设计都要有 `section` 降级路径。
3. **删文件先查引用**：删一个文件必须同时改掉所有指向它的引用，否则留下死链（`check_paths.py` 能抓 `references/…` 这类指针，但抓不到正文里的散落提及）。
4. **`0` 最危险**：读成「没有」还是「取不到」，决定后面所有比率是否有意义。
5. **指标是尺子不是成绩单**：目标没达成就报差距和原因，不要改口径去凑。
