# 作者本机编排（local-orchestration）

> **第三方可整体跳过本文件。** 这里是从 SKILL.md 搬出的作者本机专属编排：查库闸门与快照库、计算执行环境与内联 Python 纪律、存档 / HTML 渲染 / 发布 / 推送渠道、产出归档、平台分叉、本机判例库。**不含任何分析规则**——方法论的唯一权威版仍是 SKILL.md §〇 / §三 / 买卖区间锚点与 `references/g3-valuation.md`；数据怎么来见 `data-requirements.md`。本文件只讲「在作者机器上怎么跑」。
> 文中「Step 2」「§四」「§六」等编号一律指 SKILL.md 的章节。词语约定：vault = 作者本机知识库；Hermes / WorkBuddy = 两个执行平台（适配规范 `../invest-shared/platform-adapters.md`）；`$INVEST_TMP` = 平台临时目录（`../invest-shared/paths.py` 按平台解析，真源 `platform.toml`）；🔀 = 平台分叉标记。
> **路径不进代码，只进配置**：依赖位置一律由环境变量 / 配置给出，脚本与文档不写死本机绝对路径。常用两项——`INVEST_SHARED_HOME`＝invest-shared skill 目录（缺省按同级安装约定 `../invest-shared`，`scripts/_common.py` 解析）；`$INVEST_TMP`＝平台临时目录（`../invest-shared/paths.py`）。**数据材料路径**（数据包、年报 TXT `--dir` / `--verify-dir`、快照库 `--db-root`）一律由命令行传入，不同运行环境只改传参；`IR_MATERIALS`＝原料归档根（`../invest-shared/paths.py`，环境变量覆盖）。本节及下文出现的 `<…根>` / 尖括号路径一律指「由本机配置给出」，不是缺失。
> 搬出：2026-12-01，v2.13.0。各节条目正文为原文逐字搬入（只改了已经不存在的东西：取数命令 → 数据包、旧仓库路径 → 现路径）；SKILL.md 对应位置留一行指针。

## 一、查库闸门与增量分诊（SKILL.md Step 2 / Step 2.5 的本机部分）

原 Step 2（查库闸门）：

- 规则见 `../invest-shared/gate-and-context.md` §一。台账重点：**管理层言行台账**、**上次定性判断及证伪条件**——复查首项即核销
- 🔴 **CHECKPOINT**：track 台账 + 快照库无新材料 → 🛑 STOP 等老板确认
- **track.py 核销**：`track.py list --company <公司> --status open`——上次担忧 / 证伪条件逐条过本期新证据，显式回应
- 分析前先读 entities/{公司}.md（若存在）：上次 3R 的证伪条件本次是否触发，要显式回应

快照库与分诊（原 Step 2.5 的本机部分）：

- **快照库位置**：`snapshot_3r.py` / `triage.py` 不再内置本机默认路径，一律显式传 `--db-root <沉淀库根>`（测试用 tmp 目录）；位置与管理命令另见作者本机 invest-db 说明 §三.九
- **代码归一化**：原依赖 `invest/data-pipeline/scripts/normalize.py` 的 `canonical_symbol()`（单一事实源），现内置在 `scripts/snapshot_3r.py`（600660→sh600660、00700.HK→hk00700、aapl→usAAPL，与数据包 `meta.code` 同一套规范形）；`snapshot_3r.py init` 一律写入规范目录（JSON `code` 字段也是规范形），历史非规范目录仅在读时兼容回退，并在 stderr 打印 `⚠️ 命中历史非规范目录 …，建议迁移为 …`
- **公告全表**：原由数据管线 `events` 域即时拉取，现由备包方作为随包材料提供（`triage.py --events-file <公告全表.json>`，形态见 `data-requirements.md` §二）；作者机器上仍可由数据管线导出后喂入
- **最新财报期**：取数据包 `meta.data_through`（原为管线 financials 域）；triage 对 `7974` 这类未覆盖市场代码会因包内无期间键报「未能解析出最新财报期」→ 走 FULL 并先备包

数据包口径下的对应动作：数据新鲜度看 `meta.data_through` 是否等于本次要分析的报告期、`meta.as_of` 是否为最近交易日；上一次 3R 的快照与台账作为随包材料由本机快照库 / track.py 提供。

## 二、计算执行环境与内联 Python 纪律（SKILL.md 坑点 21 的平台分叉 + Step 3/4 用法注记）

- **内联 Python 纪律** 🔀（平台差异规范见 `../invest-shared/platform-adapters.md`）：3R 全流程任何 terminal 命令都不得触发安全审批——①**禁管道进解释器**（`cmd | python3 -c` 全禁止，哪怕只是解析 JSON），解析 / 探查一律 `write_file $INVEST_TMP/scratch/xx.py` 再执行；②**禁内联 heredoc 写文件**；③计算器 / CLI 长输出用 `| tail -N` / `| grep` 收敛可以（管道终点是普通文本工具不触发审批），管道终点是解释器必触发。判据一句话：**管道另一端是谁？是 python 就停下来写脚本文件**（违反实录 2026-08-28 苹果案：写进 skill 当天就犯——每次动管道前显式自查）
  - Hermes：terminal 禁一切内联 Python（heredoc / 管道 `-c`）——触发人工审批打断老板；一律 `write_file $INVEST_TMP/scratch/xx.py` 再执行
  - WorkBuddy：Bash 可直接跑内联（heredoc / `-c` 无审批）；长脚本仍先写 `$INVEST_TMP/scratch/xx.py` 再执行——复算留痕，非权限原因
- **计算器执行方式**：统一入口是 `scripts/` 下各脚本吃 `bundle.json`（`python3 scripts/<脚本>.py <bundle.json>`，路径相对本 skill 目录）；单函数临时复算时先 `sys.path.insert(0, "<本 skill 目录>/scripts")` 再 import（脚本无包结构，直接 `from gold_content import` 会 ModuleNotFoundError）。作者机器旧标准形（`cd <旧仓库根> && uv run python invest/3r-framework/scripts/<脚本> <代码>`）已废止——脚本不再子进程调数据管线，坑点 31（PYTHONPATH 里 hermes-agent 的 `providers/` 遮蔽管线 namespace 包）随之消失
- **开工先扫已有工具**（作者机器）：估值分位用 `scripts/pe_percentile.py`；数据缺口先查 `issues` 与 `data-requirements.md`，向备包方回补，不自创取数接口。临时脚本纪律三步闭环与「固化脚本的公司无关性硬约束」见 `references/execution-notes.md` §五
- **语料索引（原 Step 4「检索主通道 = zg」的本机部分）**：作者机器用语料索引工具 zg（证据契约 `../invest-shared/zg-evidence.md`；A/B 已验证：现金流量表词族十年序列 15 查全中、数字反查一击定位、还挖出 grep 路径没有的十年零提及证据）。语料在 `<语料根>/<规范代码>/` 直接查；没有的下载后 `zg --index`。「证不存在」类（停披验证 / 认错零提及）走 `zg --rg` 全扫。第三方：随包原文 TXT + `scripts/filings_grep.py` / `scripts/txt_table_windows.py` 等价
- **出图环境**：`templates/charts/render_charts.py` 要 matplotlib——Hermes 侧 `python3` = `/usr/bin/python3`（3.9.6，自带 matplotlib 3.9.4）可直接跑；WorkBuddy 侧 PATH 首位是自带 3.13、没有 matplotlib，用 `/usr/bin/python3 templates/charts/render_charts.py <charts.json> --out <dir>`。禁写 `str | None` 这类 3.10+ 注解（3.9 一导入就 `TypeError`）

## 三、存档 / HTML 渲染 / 发布 / 推送渠道（SKILL.md §四「输出格式」的本机部分；可选，第三方可跳过）

> **归档收尾全流程唯一权威版：`../invest-shared/archiving.md`**（含命令 / 命名策略 / 实体页归位 / 快照完整性 / track.py / 推送）。本节只放 3R 专属要点。

1. **草稿与定稿的分界（1031 老板定，违反 = 返工）**：
   - **草稿期**（未收到老板确认）：MD 只写 `$INVEST_TMP/scratch/` 缓存，改多少版都行；**渲染并发布 EO 预览链接是给老板看稿的必要通道，应当主动做**——不发链接老板看不到稿、无法评审（老板原话「你也要通过 EO 发给我看呀，否则我怎么知道呢」）；**禁止的是归档动作**：写入 vault、台账入账、实体页回写——「改一版看看」不是定稿指令
   - **定稿三条件（同时满足；1108 更新）**：①**归档授权**（老板 1108 定：3R / 财报拆解 / 排雷产出**默认归档**，不再逐次请示；收到分析指令即视为授权）②自检全过（判卷表完整性 / 分位重算 / 语言规则）③关键数字回原文或数据包锚核实
   - **定稿动作（顺序固定）**：写入 vault → git commit → 台账入账 → 快照落盘（`scripts/snapshot_3r.py init` → 填 report 路径 / price_model 估值参数 → `validate` → `set-final`；FAST / INCREMENT 重估则改走 `refresh`）→ 实体页回写 → 归档双写；EO 预览已在草稿期发布，定稿时同名覆盖重发，不另起新链接
2. **HTML 渲染管线**（MD 仍是唯一真源）：渲染一律走通用管线 `uv run python <md2html.py> <md> --out <产物目录> --theme workbuddy --asset-dir <图目录>`（workbuddy = 1030 老板确认定版视觉，3R 默认主题，auto 检测亦路由此主题）——图片与 md 不同目录时 `--asset-dir` 必传（不传则图不出现）；**禁再写「一司一渲染脚本」**（把报告正文 / 数据硬编码进 python）：它让 MD 失去真源地位、每次改报告要手工同步脚本、必然失同步（实测重跑时图表全丢），历史脚本已封存留档（本仓库原 `cases/<名字>/legacy/` 目录已随数据解耦删除）。**唯一例外（1031 老板点名沿用旧版式）**：老板要求回到某版视觉时，可把对应渲染器恢复为活跃渲染器——但必须满足两条：①CSS 一律引用 `ob-wiki/scripts/themes/*.css` 单一来源，**禁在 case 目录留 CSS 拷贝**（两份 CSS 必然漂移，实测导致三判卡裸奔）；②图表 / 价格带等结构件调固化脚本（`templates/charts/`、`ob-wiki/scripts/ladder.py`）生成，禁在渲染器里手拼组件 HTML（Hermes：推送老板端；WorkBuddy：产物先复制到会话工作区再 `present_files`，直推 `$INVEST_TMP` 深路径可能不弹预览——见 `../invest-shared/platform-adapters.md` §四）
3. **配图**：关键表格值得视觉化（数据密度高 / 区间标尺 / 结构对比类）时随分析出图，PNG 落 vault assets 并 md 引用——三规则与技术规范唯一权威版：`../invest-shared/charting.md`（1030 老板定）。渲染器 `templates/charts/render_charts.py` + `cases/<名字>/charts.json`（契约 `templates/charts/README.md`）；改渲染器后必做两步回归：①用 cases 的 json 回跑，`sips -g pixelWidth -g pixelHeight` 与线上定版逐张对尺寸；②vision 逐张看（柱状图验逐柱配色 / 参考线 / 数值标注位置，折线图验散点与双向偏移标注）
4. **重跑前先查最近会话的交付形态（1030 教训）**：先 session_search 最近 1–2 天有无同公司交付 + 查 `<站点仓库>/reports/<公司>/` 现成管线，沿用而不是从默认模板重来
5. **归档双写**：wiki.py report（快照全文）+ page --type entity（增量判断 + 台账 + 证伪条件回写）

### 发布与命名纪律（1031 从 SKILL.md 外置；原 `templates/render-README.md` 的唯一权威版，该文件已随数据解耦删除）

- **制作与发布分离**：阅读版渲染 / 出图属于制作阶段——单独跑、验收过才定稿；发布只推定稿产物。**禁把「渲染 + 部署 + 推送」焊成一条命令链**：渲染一崩（如 f-string 拆台）后面的推送照样报成功，推出去的是上一版旧文件，而你会当新的报给老板。
- **发布脚本**（原 `templates/publish_3r_report.sh`，已删除）：纯发布不渲染——校验产物目录含定稿 `index.html`（图已内嵌单文件）→ EdgeOne Pages 单内容站点部署（`<站点工具根>/eo.sh`，同名覆盖，站点只保留最新一份）→ `hermes send --to feishu <url>`。**publish 每跑一次＝向老板飞书直发一条链接**：迭代验证用本地 `file://` 页面，渲染 → 双视口验收 → 线上复核全部通过后才 publish——边改边发会对老板连环轰炸多条不同 token 的链接；确需返工重发，补一句「以最新链接为准」。
- **产出命名与发布（1104 更新）**：Hermes 只产文件，命名 `{公司名}_{期间}_3R分析.html`，禁 `index.html`；公网发布交 WorkBuddy（lamail 契约，回执 2h 无则异常）。历史 EO 口径（旧文）：报告在工作目录产出（`<站点仓库>/reports/<名字>/`：`index.html` + `chart_*.png`）。**防重复的口径不是限制格式，而是「同一份报告每次用同一个名字」**——别加日期 / 版本后缀。
- **templates/ 零实例铁律**（1031 老板点名）：「怎么会有专门为某一家公司图表写的脚本？这不是写死了吗」——`templates/` 只放**不含任何公司数据**的通用件；单案例成品脚本一律进 `cases/<名字>/`。判据：通读脚本，**换公司要改代码＝它是案例不是模板**。当前形态：`templates/charts/render_charts.py`（通用渲染器，读 JSON 出图）+ `templates/charts/build_pe_series.py`（通用 PE 序列，吃数据包，`--merge` 写进 charts.json）+ `templates/charts/README.md`（JSON 契约），公司数据在 `cases/<名字>/charts.json`。
- **改 md2html.py 一律用 patch 工具**（唯一匹配校验 + 报 diff），禁在 python 脚本里用 `str.replace` 盲插补丁；收尾必跑主题回归（workbuddy / teardown / one-pager 各渲一份到临时目录，特征串在才算没改坏别的主题）；改 CSS 媒体查询后必须 390px 手机视口实测滑表可滑。

## 四、产出归档（SKILL.md §六：vault 双写、实体页更新、track.py 入账、改 skill 审核）

> **唯一权威版：`../invest-shared/archiving.md`**（命令 / 命名策略 / 实体页归位 / 快照完整性 / track.py 入账核销 / 推送全套）。3R 专属要点：

- **改 skill 必审（1031 老板定）**：每次修改本 skill 的 SKILL.md / templates 之后，必须跑作者机器上的审核脚本 `uv run python <sherlock-audit>/scripts/audit.py`（若环境提供）——正文只允许规则和动作，不允许预置观点；不通过不能提交。本仓库内的等价机械门是 `python3 scripts/check_paths.py`（MISS=0）与 SKILL.md 禁词 / 本机编排词 grep = 0
- 报告完成后双写归档（ob-wiki skill 为唯一写入接口）：

```bash
cd <ob-wiki 根> && uv run python scripts/wiki.py report --company <公司名> --title "3R分析" --name "3R分析" --file $INVEST_TMP/scratch/report.md
cd <ob-wiki 根> && uv run python scripts/wiki.py page --type entity --name <公司名> --file $INVEST_TMP/scratch/entity_update.md
```

- 固定名 `3R分析.md` 新版替换 + 旧版自动归档（`--name` 模式，禁手工 cp/mv）；`report --file /dev/null` 会真的生成空快照文件（2026-08-28 分众案实测）——正式内容写好后多出的空文件要删掉，直接 `--file $INVEST_TMP/scratch/report.md` 一次到位
- 台账承诺与 SELL 触发条件入账 track.py（archiving §五）；复查核销在 Step 2 闸门内；公司不在清单则跳过
- 快照：定稿时 `scripts/snapshot_3r.py init … --db-root <沉淀库根>` → `validate` → `set-final`；FAST / INCREMENT 重估走 `refresh`；交付时附归档路径 🔀（Hermes 推送文末附 / WorkBuddy present_files 前附）

## 五、平台适配页脚

> **平台适配**：本 skill 双平台运行（Hermes / WorkBuddy）。工具名映射、模型档位映射、行为分叉规范见 `../invest-shared/platform-adapters.md`；`$INVEST_TMP` 等路径变量由 `../invest-shared/paths.py` 按平台解析（真源 `platform.toml`）。子代理派单时模型档位由本机 config `delegation.model` 统一保证，不在 skill 层写死。

## 六、本机判例库与概念页（SKILL.md §三 提到的「判例归档」位置）

- **各公司 3R 判例**（首判例：规模成本型护城河；回购分位与后续股价对照；受攻史 / 出击史编制卡）归档在作者知识库 `<旧 vault>/`：`reports/{公司}/3R分析.md`（定稿快照）与 `entities/{公司}.md`（活页）。编制 2.2 战史与 People #2 回购分位判卷时以这些判例为参照
- **概念页**：`concepts/招投标四姿势.md`（2.8 定义链）、`concepts/G3三分式估值法.md`（G3 方法论真源，索引用于 `references/g3-valuation.md` §②）
- **第三方**：以上判例库 / 概念页不在本仓库；需要时由用户作为随包材料提供（`data-requirements.md` §二「上次 3R 快照与台账」「竞争史 / 战史材料」），没有就按 SKILL.md 规则从头编制
