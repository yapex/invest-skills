# 作者本机编排（local-orchestration）

> **第三方可整体跳过本文件。** 这里是从 SKILL.md 搬出的作者本机专属编排：查库闸门、配图执行与 HTML 渲染、查库口径、平台分叉、产出归档。**不含任何分析规则**——方法论的唯一权威版仍是 SKILL.md §五 / §六 / §七 与 `../invest-shared/` 各文件；本文件只讲「在作者机器上怎么跑」。
> 文中「§三 0.5」「§八」「§十二」等编号一律指 SKILL.md 的章节。词语约定：vault = 作者本机知识库；Hermes / WorkBuddy = 两个执行平台（适配规范 `../invest-shared/platform-adapters.md`）；`$INVEST_TMP` = 平台临时目录（`../invest-shared/paths.py` 按平台解析，真源 `platform.toml`）；🔀 = 平台分叉标记。
> 2026-12-02 瘦身：批量排期段与 `references/local-ops.md` §1.5 逐字重复，只留那边一份；`delivery-pipeline.md` 的有效渲染规则已并入 §3.2（原文件已删，见 git log）；退役的 EO 预览与旧主题 verdict 框条目已删。

## 一、查库闸门（SKILL.md §三 0.5 的本机部分：vault 读侧、track.py 核销扫描、实体页读写）

vault 读侧走本机配置的共享盘路径（见 `../invest-shared/archiving.md`）。公司画像（`profiles/{公司}.md`）的查法留在 SKILL.md §三 0.5，这里只有依赖知识库的两件事：

    a) track.py 核销扫描——上次立的证伪条件/台账逐条过本期新证据，结果写进报告；
    a2) 读 `entities/{公司}.md` 与 `raw/reports/{公司}/` 下覆盖期最晚的拆解：上期核心判定与口径陷阱在报告里显式回应（承接判据与口径，不沿用其定性）；读不动就跳过并注明，别在读取上卡住；
⚠️ 实体页=当期活数据+产出物导航（每季滚动，归 vault 管）；画像=方法论（长寿，归 skill 管，git 版本化）。跟踪表的数字每季回写实体页，分析原则回写画像，别放反。

动笔前的**开工核销**（命令与落点见 §六末段）。

## 三、配图执行闭环与 HTML 渲染（SKILL.md §1.6 执行者端闭环 + §八 交付渠道 / `md2html` 链路 / 主题路由；可选，第三方可跳过）

### 3.1 执行者端闭环（原 §1.6）

**配图判断四问、「两条都『是』才配图」、张数不预设、`CHARTS-<TICKER>.md` 清单必交且判「不画」也记理由、md 回填位置：唯一处见 `references/local-ops.md` §1.6，本文件不复述（图表实作坑亦见该节「出图」指针）。**

**执行者端闭环（2026-11-27 老板定）**：配图评审、出图、md 回填、vision 自查、HTML 渲染全部由执行者在**同一张卡内**做完，交回的是成品（MD + 图 + HTML）；主会话只做验收抽查——抽 1–2 张图复看 vision + 核内嵌图数 = md 引用数，**不承担任何制作环节**。分工边界上不许再留「谁来出图 / 谁来渲染」的接口：接口两端都以为对方会做的结果就是这一步没人做（判例：港交所 2026Q3 判出 3 张图，分工栏写着「图归主会话」，结果没人接这一步，报告以纯文版归档）。链条：按清单出图 → PNG 落产物目录 `charts/`（归档时才进 vault assets）→ md 回填 `![...]` → vision **自查**（逐张查重叠/乱码/图例压柱）→ `tools/build_report_html.py`（交付层可选工具，见仓库根目录）渲染（断言见 §3.2）→ 连同 MD 交回；主会话验收时抽 1–2 张图复看，发现硬伤才打回（作者自查有盲区，抽查这一道不能省，但它是抽查不是重做）。

### 3.2 §八 交付渠道、HTML 渲染与主题路由（原 §八 条目）

- **草稿期**（未收到老板确认）：MD 只写 `$INVEST_TMP/scratch/` 缓存，改多少版都行；渲染 HTML 给老板看稿按 §八「交付渠道」推（Hermes 原生附件 / WorkBuddy present_files），应当主动做——否则老板看不到稿；**禁止的是归档动作**：写入 vault、台账入账、实体页回写。「改一版看看」不是定稿指令
- **定稿动作（顺序固定）**：写入 vault `raw/reports/{公司}/` → git commit → 台账入账 → 实体页回写（定稿时同名覆盖草稿期预览产物）
- **制作与发布分离**：渲染/生图在制作阶段单独跑并验收，发布只推定稿产物。**HTML = 临时产物，由执行者渲染、随成品交回**（2026-11-27 老板定，替换「HTML 交付时再渲染」与「子代理阶段禁产 HTML」）：HTML 与 MD 同主名落该公司本地产物目录，连同图一起随卡交回；主会话只验收与推送，**不再渲染**；**渲染后即弃、不落 vault / ir-materials** 🔀（渠道见本节末条）
- **产出命名（1104 老板定，替换 1031 EO 口径）**：HTML 与 MD 同主名，放该公司本地产物目录；期间已在文件名里，**禁加日期/版本后缀**、**禁 `index.html`**。Hermes 只产文件、不经服务端发布；要公网链接交 WorkBuddy（lamail 契约），要文件直接 MEDIA 推送——**推之前必须图片 base64 内嵌成单文件**（只发 HTML 时同目录 PNG 不跟随，收件端裂图）
- **排版本体**：WorkBuddy 架子（1080px 版心/判断卡/情景卡/灰底表头/琥珀告警框）、正文 18px/表格 16px/脚注 14px、论点式图题、图锁进容器并可点开看大图、章末序列滑表最新在左——细则见该文件
- **主题路由**：`--theme auto` 对「财报拆解」现走 **workbuddy** 主题，判断段自动转 `.judgment`；**判断段写法铁律见 `references/rules-language.md`（唯一处）**。
- **出图两条件**：**md 内有 `![图注](xx.png)` 引用** + **图源可被渲染器解析**（图在 md 同级 `charts/`，或渲染命令传 `--asset-dir <图目录>`）。缺一条 = HTML 里 0 张图。`tools/build_report_html.py`（交付层可选工具）把图渲染到产物目录、草稿 md 在 scratch，故脚本**固定传 `--asset-dir <产物目录>`**。**样式/命令唯一权威版 = 本节 + `tools/build_report_html.py`**
- **md2html 交付链路六坑（按序必踩）**：①渲染产物名必须等于交付名（`{公司名}_{期间}财报拆解.html`），禁另存 `index.html`（EO 遗留），目录里残留旧版同名文件先清掉；②图片与 md 不同目录时 `--asset-dir` 必传（不传 = 图全空白，只弹 stderr 告警）；`--asset-dir` 指向输出目录本身是安全的（渲染器已修自拷贝，SameFileError 不再出现），旧规则「图在输出目录就不传」已作废；③字体后处理只放大标题不放大正文（层次靠 CSS 分层，正文 16px 别再手工抬 18px 压掉标题层级）；④图片引用检测断言用 `<img[^>]*src=`（pandoc 输出 alt 在前 src 在后，`<img src=` 前缀匹配会假阴性）；⑤**必须从仓库根目录跑**（`cwd=<仓库根>`）——换 cwd 会静默产出 0 张图的 HTML，不报错、只是少了 `<img>`；⑥**宿主 PYTHONPATH 泄漏会让出图子进程崩**（2026-11-09 港交所案：宿主 3.14 site-packages 经 PYTHONPATH 进入 CLT 3.9，numpy 版本不符 import 崩，症状=render_charts FAILED、HTML 不产出）——`tools/build_report_html.py` 的 run() 已统一剥离，手工跑 render_charts/md2html 也要 `env -u PYTHONPATH`
- **渲染后必查**：①frontmatter 的 title 与正文第一个 `# ` h1 会各渲染一次 → 删掉正文那个 `<h1>…</h1>`（保留 header 里的）；②`grep -c` 本次新增特征串全非 0 才交付
- **一条命令跑完整条交付链 + 交付前断言**：`python3 tools/build_report_html.py --md <草稿.md> --charts <charts.json> --md2html <md2html.py> --out-dir <产物目录> --name {公司名}_{期间}财报拆解.html --title <标题>`（交付层可选工具，位于仓库根目录 `tools/`；`--md2html` 亦可用环境变量 `MD2HTML_SCRIPT` 指定）——出图 → 渲染 → 改名 → base64 内嵌 → 断言一条龙；**外链残留非 0、内嵌数 ≠ md 引用数（期望值取自 md，不取自渲染后 HTML）、或 md 有图而 HTML 0 图，三种情况一律非零退出**，不把裂图版发出去（手工渲染时张数用 `grep -c '<img'` 判）。断言口径：内嵌图数 = md 引用数、外链残留 0、图注「图 N」齐全、拷贝图 MD5 与源一致；**防裂图（1104 实测）**：`md2html` 产出的是「HTML + 同目录 PNG」，飞书只发 HTML 时图片全丢，后处理必须 base64 内嵌，并把 HTML 单独拷到空目录打开验证（每张 `img.complete && naturalWidth>0`）
- **图锁容器 + 可点开看大图（并入自原渲染篇）**：图片按 `invest/3r-framework/references/report-narrative.md` 规范加 `img{max-width:100%…cursor:zoom-in}` + lightbox 片段（照 f-string 纪律单独拼接，不内嵌 f-string）。
- 交付渠道 🔀：Hermes 渲染 HTML 后按原生格式直推飞书附件（gateway Deliverable）；WorkBuddy 先复制产物到会话工作区再 `present_files`（HTML 自动开预览面板；直推 `$INVEST_TMP` 深路径可能不弹预览），不走飞书

## 四、「我们做过哪些拆解」的查库口径（SKILL.md §1.7：vault 查库、订正版检查、增量核验分流）

只查库，不查会话记忆：

- 列表 vault `raw/reports/` 公司目录（**vault 根由配置给出（`<vault 根>`），写入接口 = skill `ob-wiki`：`cd <skills 根>/ob-wiki && uv run python scripts/wiki.py report|page|asset …`**——vault 仓库里没有 `scripts/`，别据此判「本机无知识库」；**配图一律 `wiki.py asset --file <本地png> --name <小写英文-连字符> --company <公司>` 入库，禁 `cp`/重定向直写 vault（会被「手改生产库」钩子拦）**，根下的 `raw/reports/{公司}/`、`entities/`；路径不写在 archiving.md 里，就认这一行）；文件名含「拆解」即已做，`_archive/` 里是历史版本，只认无归档后缀的现行版。**同一期的归档件可能有多份（茅台 2026Q3 就存了 6 份：10-31 四份 + 11-03 两份）——`ls -la` 一眼能看出「拆过几次」，不看就当作空白是错的。**
- `entities/` 有页面 ≠ 做过拆解（实体页也可能来自 3R/排雷）
- 判「是否最新」看报告 frontmatter 的期间与 updated，不看文件名里的日期；同目录多份时取覆盖期最晚的
- 回答分三档：**已覆盖最新期 / 已过期（列出缺哪几期）/ 完全空白**，别只答有或没有
- **交付一份历史报告前，先确认手上是订正版**：vault 当前版可能仍是「盲审前的归档快照」。查两处——①打开 vault 版看首部有无「以订正版为准」一类注记；②产出目录 `$INVEST_TMP/products/{公司}/` 是否有 `订正说明-*.md`，其「订正对象」路径即权威版。有订正版就交付订正版，并**逐条列出两版差异**告知老板（判例：归档快照保留了订正版已删的一个无源限定词，注记只写「已订正」没说改哪几处），别默认 vault 里那份就是最新。
- **用户点名「拆某公司某期」，而该期已有归档拆解 → 默认走增量核验，不重跑全篇。** 判据：`raw/reports/{公司}/` 现行版报告的覆盖期＝用户点名的那期，且归档距今 ≤30 天。三件动作：① 回复第一句先说「这期已拆过 + 归档路径 + 基线结论一句话」，不许让老板以为这是新分析；② 派增量核验卡，只查基线报告「九、接下来要盯的 N 件事」里已到期或进入窗口的观察点、最新价与 PE(TTM) 自算、以及公告/事件扫描（配方见 `references/incremental-check.md`）；③ 把「按现行 skill 规则全篇重跑」作为选项交回老板，不自行决定。理由：静默重跑＝用同一批数据盖掉旧结论、白烧一整轮；沉默不提已拆过＝把复读当新发现。**只有覆盖期已过期（缺若干期）时才走全篇流程。** 另：季报的「三季度业绩公告」通常就是 1–9 月累计口径，别去找一份不存在的「单季三季报」。

## 五、内联 Python 纪律（SKILL.md §十 坑点 0：Hermes / WorkBuddy 分叉）

- **内联 Python 纪律** 🔀（规范见 ../invest-shared/platform-adapters.md §四）：Hermes terminal 禁一切内联（触发人工审批打断老板），一律先写 `$INVEST_TMP/scratch/xx.py` 再执行；WorkBuddy Bash 可直接跑内联，长脚本仍先写文件——复算留痕

## 六、产出归档（SKILL.md §十二：vault 双写、实体页五节归位、跟踪项入账与开工核销）

> **唯一权威版：`../invest-shared/archiving.md`**（命令 / 命名策略 / 实体页五节归位 / 快照完整性 / 跟踪项入账核销 / 推送）；旧「wiki.py report 生成带日期文件 → 手工 `mv`」命令块已废止（现行=`--name` 固定名模式自动归档）。拆解专属要点：

报告完成后双写归档（命令见 `../invest-shared/archiving.md` §一）：① 报告快照按财报期建档 `--name "{财报期}财报拆解"`（如 2026H1财报拆解），不带分析日期，同期重跑自动归档旧版后覆盖，日期在 frontmatter updated；② 实体页更新（只写长期有效判断：经营趋势变化、管理层指引转向、口径陷阱记录）。分析前先读 entities/{公司}.md（若存在）：上季核心判断本次验证还是反转，要显式回应。

- report=快照，page=活页只写增量；交付时附归档路径 🔀（Hermes 推送文末附 / WorkBuddy present_files 前附）
- **实体页增量按活状态页五节归位**（判定变化→①当前判定、新承诺/核销→②台账、信号读数→③经营位置信号、新产出→④导航、一行流水→⑤更新日志；完整定义见 ../invest-shared/archiving.md §三）

### 3. 跟踪项入账 + 开工核销

- 收尾入账（「下次关键时点」+结构性异常跟踪项）与开工核销命令规则见 ../invest-shared/archiving.md §五；同来源旧 open 项被本期财报回答的先 resolve；公司不在清单不入账，报告照常交付

**开工核销**（0.5 查库闸门内追加，与 §一 的 track.py 扫描同一入口）——动笔前先看上期欠账：`track.py list --company <公司> --status open`（命令见 ../invest-shared/archiving.md §五）。上期到期项的核销结果写进「八、判断与证伪条件」开头（上期判断 ✓强化/✗反转）；`frozen` 公司 track.py 会拒绝写入——照常拆解但跳过入账。

## 七、平台适配页脚

> **平台适配**：本 skill 双平台运行（Hermes / WorkBuddy）。工具名映射、模型档位映射、行为分叉规范见 `../invest-shared/platform-adapters.md`；`$INVEST_TMP` 等路径变量由 `../invest-shared/paths.py` 按平台解析（真源 `platform.toml`）。
