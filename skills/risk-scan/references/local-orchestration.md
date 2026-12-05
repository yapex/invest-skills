# 作者本机编排（local-orchestration）

> **第三方可整体跳过本文件。** 这里是从 SKILL.md 搬出的作者本机专属编排：查库闸门、计算执行环境与内联 Python 纪律、存档 / HTML 渲染 / 推送渠道、产出归档、平台分叉。**不含任何分析规则**——方法论的唯一权威版仍是 SKILL.md §四 / §五 / §六 / §七 / §八 与 `../invest-shared/` 各文件；本文件只讲「在作者机器上怎么跑」。
> 文中「Step 0.5」「§十」「§十二」等编号一律指 SKILL.md 的章节。词语约定：vault = 作者本机知识库；Hermes / WorkBuddy = 两个执行平台（适配规范 `../invest-shared/platform-adapters.md`）；`$INVEST_TMP` = 平台临时目录（`../invest-shared/paths.py` 按平台解析，真源 `platform.toml`）；🔀 = 平台分叉标记。
> 搬出：2026-12-01，v1.3.0。各节条目正文为原文逐字搬入；SKILL.md 对应位置留一行指针。

## 一、查库闸门（SKILL.md Step 0.5 的本机部分：track.py 核销、vault 读侧、查新材料）

原 Step 0.5（2026-08-25 增；vault 读侧 2026-09-02 全废——读实体页随「查旧产出」一并废止，iCloud 假死随机挂死，职责由 track/invest-db/画像接管，见 `../invest-shared/gate-and-context.md` §一）：

- **track.py 核销**：`track.py list --company <公司> --status open`——上次担忧/证伪条件逐条过本期新证据，显式回应
- **查新材料**：`eval $RUN $PIPE events {code}` 最新公告/财报是否晚于上次排雷基准（变量定义与原 Step 1 命令块完全一致：`cd <旧仓库根>` + 数据管道 CLI + `RUN="cd <旧仓库根> && uv run python"`，本步起全程复用）
（「查 vault 旧排雷报告再决定是否重扫」已废止 2026-09-02——数据新鲜度由 DataPipeline 缓存保证，见 `../invest-shared/gate-and-context.md` §一）

数据包口径下的对应动作：数据新鲜度看 `meta.data_through` 是否等于本次要扫的报告期、`meta.as_of` 是否为最近交易日；上一次排雷的担忧 / 证伪条件作为随包材料（`data-requirements.md` §二「上一次排雷报告与跟踪项」）由本机 track.py 或用户提供。

## 二、计算执行环境与内联 Python 纪律（SKILL.md 坑点 0 的平台分叉 + Step 3 用法注记）

- **内联 Python 纪律** 🔀（平台差异规范见 `../invest-shared/platform-adapters.md`）
  - Hermes：terminal 禁一切内联 Python（heredoc/管道 `-c`）——触发人工审批打断老板；一律 `write_file $INVEST_TMP/scratch/xx.py` 再执行
  - WorkBuddy：Bash 可直接跑内联（heredoc/`-c` 无审批）；长脚本仍先写 `$INVEST_TMP/scratch/xx.py` 再执行——复算留痕，非权限原因
- **calculators 执行方式**（作者机器）：统一入口 `python3 calculators/run_bundle.py <bundle.json> --json`；单函数临时复算时先 `sys.path.insert(0, "<本 skill 目录>/calculators")` 再 import（脚本无包结构，直接 `from calc_cagr import` 会 ModuleNotFoundError），写成 `$INVEST_TMP/scratch/calc_xx.py` 用 uv run python 执行（内联纪律同上）。第三方只需 pandas / numpy，不需要 uv。
- **开工先扫已有工具**（作者机器）：估值分位用作者自己的估值分位脚本；数据缺口先查数据管线有无对应域，不自创接口。第三方：缺口回 `issues`，向生产者回补。

## 三、存档 / HTML 渲染 / 推送渠道（SKILL.md §十「存档」+ §六 产物条目的 md2html / 配图部分；可选，第三方可跳过）

> **归档收尾全流程唯一权威版：`../invest-shared/archiving.md`**（含命令/命名策略/实体页归位/快照完整性/track.py/推送）。⚠️ 本节旧命令块里的「生成带日期文件→手工 `mv` 去日期」流程**已废止**（2026-09-01 重构时修正：现行=wiki.py report `--name` 固定名模式自动归档+覆盖+log，禁手工 cp/mv）。排雷专属要点：

1. **知识沉淀快照（md）→ 唯一真源，必须完整**，走 wiki.py：快照=报告逐节全文，禁止摘要式快照；归档后自检排雷报告 ≥9 个 ## 节（细则见 `../invest-shared/archiving.md` §四）
   ```bash
   cd <ob-wiki 根> && uv run python scripts/wiki.py report --company 分众传媒 --title "排雷报告" --name "排雷报告" --file $INVEST_TMP/scratch/report.md
   # 实体活页更新（只写风险维度增量：新增/解除的雷点，风险等级变化）
   cd <ob-wiki 根> && uv run python scripts/wiki.py page --type entity --name 分众传媒 --file $INVEST_TMP/scratch/entity_update.md
   ```
2. **HTML = 临时产物，不落任何持久目录**：md2html 即时渲染 → `$INVEST_TMP/hermes_reports/`（`../invest-shared/archiving.md` §〇）→ 交付后即弃 🔀
   - Hermes：推送老板端（细则见 `../invest-shared/archiving.md` §四）
   - WorkBuddy：产物先复制到会话工作区再 `present_files` 打开预览（直推 `$INVEST_TMP` 深路径可能不弹预览——见 `../invest-shared/platform-adapters.md` §四）
   - ⚠️ **md2html 输出恒为 `report.html`、`<title>` 取源文件名（形如 `report.md`）**：渲染完立即重命名为 `{公司}-{报告类型}-{期}.html` 并替换 `<title>`。重渲染会覆盖回 `report.html` 和 `report.md` 标题——**改名与改标题必须放在最后一次渲染之后**，否则老板打开看到的标签页写着「report.md」。
3. 旧路径 `<旧 vault>/股票分析/` 已废弃，禁止再写入
4. **产物形态（SKILL.md §六 产物条目的本机部分）**：Markdown 排雷报告是唯一真源，**禁止直接产出 HTML**（0831 苹果三件套教训：子代理按旧 HTML 模板流程走，与编排层"禁HTML"要求打架，600s 超时阵亡）。HTML 只在交付时由 md2html 从 MD 即时渲染。**配图**：信号打分区/阈值对照表值得视觉化时随分析出图，PNG 落 vault assets 并 md 引用——三规则与技术规范唯一权威版：`../invest-shared/charting.md`（1030 老板定）。第三方：出图与渲染均可跳过，只交 Markdown。

## 四、产出归档（SKILL.md §十二：vault 双写、实体页更新、track.py 入账与开工核销）

> **唯一权威版：`../invest-shared/archiving.md`**（命令/命名策略/实体页归位/快照完整性/track.py 入账核销/推送全套）。排雷专属要点：

报告完成后双写归档（ob-wiki skill 为唯一写入接口）：

```bash
# 1. 报告快照（固定名 --name 模式，自动归档+覆盖+log，禁手工 mv）
cd <ob-wiki 根> && uv run python scripts/wiki.py report --company <公司名> --title "排雷报告" --name "排雷报告" --file $INVEST_TMP/scratch/report.md
# 2. 实体页更新（只写风险维度增量：新增/解除的雷点，风险等级变化）
cd <ob-wiki 根> && uv run python scripts/wiki.py page --type entity --name <公司名> --file $INVEST_TMP/scratch/entity_update.md
```

- 分析前先读 entities/{公司}.md（若存在）：上次排雷的担忧本次是否解除，要显式回应
- **改本 skill 必审**：每次修改 SKILL.md 或 references 后跑作者机器上的产出物审查脚本（sherlock-audit 技能的 audit.py），0 违规才提交（正文只允许规则与动作，不允许预置观点）；本仓库内的等价机械门是 `python3 scripts/check_paths.py`（MISS=0）与 SKILL.md 禁词 grep = 0
- report=快照，page=活页只写增量；交付时附归档路径 🔀（Hermes：推送文末附路径；WorkBuddy：present_files 前附路径）

### 跟踪项入账 + 开工核销

- 收尾入账（R007 验证点/临近 FAIL 信号逐条）与开工核销（`track.py list --company <公司> --status open`）命令与规则见 `../invest-shared/archiving.md` §五；上次排雷立的验证点本次验证/解除 → resolve 并在报告「排雷结论」显式回应；公司不在清单则跳过

## 五、平台适配页脚

> **平台适配**：本 skill 双平台运行（Hermes / WorkBuddy）。工具名映射、模型档位映射、行为分叉规范见 `../invest-shared/platform-adapters.md`；`$INVEST_TMP` 等路径变量由 `../invest-shared/paths.py` 按平台解析（真源 `platform.toml`）。
