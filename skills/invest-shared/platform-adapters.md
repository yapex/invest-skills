# invest 域平台适配规范（唯一权威版，2026-09-24 建立）

> **消费者**：invest 组全部 SKILL.md（正文工具名/路径/编排差异）。各 SKILL.md 文末引用本文件一行收口，不逐处复述。
> **真源分工**：代码消费的路径 → `platform.toml` + `paths.py`；散文消费的差异 → 本文件。

## 〇、判断自己在哪个平台

- 系统提示自报 WorkBuddy / 环境含 `WORKBUDDY_*` 变量 / 工具名为 PascalCase（Write/Read/Bash）→ **WorkBuddy**
- 系统提示为巨蛙人格 / 工具名为 snake_case（write_file/read_file/delegate_task）→ **Hermes**

读到自己平台的段就执行；另一段是给另一个平台的，忽略。

## 一、工具名映射（正文出现旧词时按本表换算，不逐处改写 SKILL.md）

| 能力 | Hermes | WorkBuddy |
|---|---|---|
| 写文件 | write_file | Write |
| 读文件 | read_file | Read |
| 搜文件名 | search_files | Glob |
| 搜内容 | search_files / grep | Grep |
| 执行命令 | terminal | Bash |
| Python 环境 | execute_code | Bash（`cd <repo> && uv run python …`；无 uv 用 `python3`） |
| 网页抓取 | browser_tool / fetch | WebFetch |
| 联网搜索 | web_search | WebSearch |
| 派子代理 | delegate_task | Agent 工具 |

## 二、模型档位映射

| 语义档位 | Hermes | WorkBuddy（Agent 工具 model 参数） |
|---|---|---|
| 推理档（判卷/证据/交叉验证，错不起） | reason | reasoning |
| 快速档（搬运/摘要） | fast | lite 或 default |
| 无指定 | 平台默认 | default（继承主会话） |

## 三、行为分叉规范（🔀 标记）

**写法**：正文关键位点用 `🔀` 前缀 + 两个子弹（`- Hermes：…` / `- WorkBuddy：…`）。静态文件用分叉；**运行时生成的任务书/编排指令在生成时按当前平台特化，不写分叉**。

**何时分叉**：仅行为真分叉（流程不同、权限不同、命令不同）。名字互换走 §一映射表不分叉；路径走 `$INVEST_TMP` 抽象不分叉。

**审计**：`rg '🔀' skills/` 可盘点全部分叉位点。

## 四、已知行为分叉（收口清单）

| 位点 | Hermes | WorkBuddy |
|---|---|---|
| 内联 Python | 禁（terminal 内联触发人工审批）→ 一律先 write_file 再执行 | 允许（Bash heredoc/`-c` 直接跑）；长脚本仍先写文件——复算留痕，非权限原因 |
| 子代理派单 | delegate_task 串行（三环依赖序，非并发上限；上限读 `delegation.max_concurrent_children`），child_timeout=900s | Agent 工具串行逐个派；`mode` 按需；无 600s 硬超时，预算压力小 |
| 600s 阵亡预案 | 任务书必带断点.md 条款 | 不需要硬性条款；长任务仍建议断点留痕（中断恢复通用） |
| 交付 | md2html 渲染 → 推送老板端 | md2html 渲染 → **产物先复制到当前会话工作区目录再 `present_files`**（2026-09-25 实测：直接推 `$INVEST_TMP` 深路径可能不弹预览） |
| 归档推送 | wiki.py report/page + 推送 | 相同（CLI 双平台可跑）；推送环节换 present_files |
| 临时目录 | `~/.hermes/cache/terminal/<agent>/invest`（gateway 每小时清 >72h，交付物禁放） | `~/.workbuddy/cache/invest`（无自动清扫，收尾自觉清） |
| 数据源补充 | 无 tdx MCP，主链照旧 | 会话接了 `tdx-connector`（通达信 MCP）时作交叉验证/兜底源——定位与披露纪律见 data-pipeline SKILL「平台补充源」节；不替代 CLI 主链 |

## 五、执行纪律（双平台通用，从旧 SKILL.md 收口）

- 数据源纪律不变：一手 > 结构化 > 官方 > 媒体；降级必须显式披露
- 依赖纪律不变：`cd <repo> && uv run python <脚本>`（无 uv 用 `python3`），禁 pip 装系统/user 目录
- 长脚本先写 `$INVEST_TMP/scratch/` 再执行（Hermes 是权限约束，WB 是留痕习惯）
