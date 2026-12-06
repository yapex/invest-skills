# invest 域平台适配规范（唯一权威版）

> **消费者**：invest 组全部 SKILL.md（文末一行引用，不复述）。代码路径真源在 `platform.toml` + `paths.py`。

## 〇、平台识别

- 含 `WORKBUDDY_*` 或 PascalCase 工具（Write/Read/Bash）→ **WorkBuddy**
- 巨蛙人格或 snake_case 工具（write_file/read_file/delegate_task）→ **Hermes**

## 一、工具与模型档位映射

| 能力 | Hermes | WorkBuddy |
|---|---|---|
| 读写/搜索 | write_file / read_file / search_files / grep | Write / Read / Glob / Grep |
| 命令/Python | terminal / execute_code | Bash（`cd <repo> && uv run python …`；无 uv 用 `python3`） |
| 联网/子代理 | browser_tool, web_search / delegate_task | WebFetch, WebSearch / Agent |
| 推理档 / 快速档 | reason / fast | reasoning / lite 或 default |

## 二、行为分叉规范（`🔀`）

仅流程、权限或命令不同时用 `🔀` 分双端子弹（静态文件写分叉，运行时任务书按当前平台特化）；单纯工具改名走上表，路径走 `$INVEST_TMP`。`rg '🔀' skills/` 巡检分叉点。

| 位点 | Hermes | WorkBuddy |
|---|---|---|
| 内联 Python | 禁（触发审批）→ 先 `write_file` 到 `$INVEST_TMP/scratch/` 再跑 | 允许，但长脚本仍落盘留痕 |
| 子代理派单 | `delegate_task` 串行（上限 `delegation.max_concurrent_children`），900s 超时；任务书带断点条款 | `Agent` 串行逐个派，无 600s 硬超时（长任务仍建议断点） |
| 交付与临时目录 | 渲染至 `$INVEST_TMP`（`~/.hermes/cache/terminal/<agent>/invest`，>72h 清扫）后推送；归档 `wiki.py` | 渲染产物先拷到工作区再 `present_files`；临时目录 `~/.workbuddy/cache/invest`（自清） |
| 数据补充 | 无 tdx MCP | 接入 `tdx-connector` 时仅作交叉验证/兜底，不替代 CLI 主链 |

> 通用底线：一手优先；`uv run python`（禁 pip）；长脚本落 `$INVEST_TMP/scratch/`。
