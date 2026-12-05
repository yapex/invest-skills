# 本机运维（local-ops.md）

> 收录：§三 1.5 批量排期 / 1.6 配图判断 / 1.7 增量核验；§四 数据包与脚本（来源等级表见 references/rules-call.md）；§七 7.7⑤ 转写留档；§八 配图 bullet；§十 坑点 0 执行纪律；§十一 原文检索工具；§十二 收尾与归档。
> 只影响「在本机怎么跑」的规则归本文件；更深的本机编排（知识库实体页 / HTML 渲染 / 推送渠道）见 references/local-orchestration.md。
> 拆自 `SKILL.md` v1.17.0（阶段3 结构拆分，2026-12-02）。**判据文字逐字保留，未改写、未精简。**
> 文内 `§N` / `§三.1` 等一律指**原 SKILL.md 节号**；原节号 → 现文件对照见 SKILL.md「文件地图」。

---

### 1. 读数据包（先看 issues，再动笔）

需求单在 `data-requirements.md`（35 必需 / 25 可选 + 非标量材料）。校验 exit 0 之后通读 `issues`：核心字段（营收 / 成本 / 归母 / OCF / capex 本期值）有缺 → 回源补数，不进成文；历史期缺 → 对应分析降级（处置总则见需求单 §二）。
数据包必须覆盖的原始数字（不是总结），缺一不可：
- 分部收入表两期原值（随包材料，含小行，不许漏项）
- 利润表逐项（毛利率自算的原料；单季由本 skill 从累计倒算）
- 现金流表三段逐行——尤其融资段：回购、分红、增发、发债、还债（原文融资段逐行读）
- 一次性项官方脚注（税前 / 税后 / 对 EPS 影响）
- 业绩指引（标注来源：财报原文 or 电话会）
- 股数（基本 + 稀释，`total_shares` 与 EPS 勾稽）
- **临时公告逐份**（调价 / 人事 / 回购注销 / 渠道政策）——事件时间线的原料，本机落在 `ir-materials/<code>/announcements/` 与顶层 `YYYY-MM-DD_*.txt`，开工先 `ls` 两份目录（判例：2026Q3 茅台只读了 07-18 调价公告、漏了 03-31 那份，于是「年内累计提价 +17.11%」被写成单次 +7.9%，人事留置事件整段没进时间线）

---

### 1.5 批量拆解排期（一次点名多家公司）

触发：一次点名 ≥2 家（「依次把这几家都拆一下」「安排好任务」）。本机落盘位置：`$INVEST_TMP/<批次>/TASK-teardown-<TICKER>.md`（其余条目任何环境都适用；编号沿用，§五引用「第 5 条」）：

1. **先出队列再开工**：列公司→期间→顺序→每家产出；已覆盖最新期的公司剔除并说明为什么（查库口径见 references/local-orchestration.md §四）。
2. **派发前置闸（主会话自测，不交给子代理去发现）**：每家派发前逐条确认 ①数据包 data_through = 本期且校验 exit 0 ②本期原文可取 ③电话会 transcript 可取。任一不通先补数据；补不上就不派，先报告。
3. **任务书落盘**：范围四要素 / 必读 skill / 数据整备路径 / 查库闸门结果 / 本期待验证线索（标「待验证证词」）/ 产出路径 / 完成定义写成长文件，子代理上下文只放任务书路径 + 5-8 条硬约束（长文放文件，省它的上下文）；落盘位置见本节开头。
4. **串行派发**：并发上限 1，一家验收通过再派下一家（同批写同一知识库与 git 会撞归档；前一家暴露的管道问题也能在下一家修正）。
5. **每家验收由脚本做（执行者自述不可信）**：先跑 `python3 scripts/accept_report.py --md <草稿.md> --out <批次>/ACCEPT-<TICKER>.md`，由脚本按 §五机械断言、禁词正则、勘查记录块、核验输出留痕逐条给 PASS/FAIL 与退出码；人工再抽 5 个关键数字回原文、抽查自算式。**无 ACCEPT 文件或脚本 FAIL，不得交付**；不达标打回重跑，不手工补。H8 转写留档默认强制：含 `[call ` 引用则同期转写主稿须在报告同目录 `transcripts/` 下（扁平 `{期间}_transcript.md` 优先，回退 `<公司>/{期间}_transcript.md`；`--transcripts-dir` 可覆盖，头部四项来源 / URL / 拉取日 / 层级，`---` Frontmatter 或 `Key: Value` 均可）；确需人工跳过用 `--skip-h8`，结果标 SKIP（manual override）而非 PASS。
   **抽查预算必须分给转抄层（2026-11-20 盲审判例，硬规则）**：报告里凡是标了「（XX 报告）」「（上期拆解）」「（原文 LNNN）」的数字，验收时**打开被引文件按行号对质**，不能只抽一手报表数字。
   - 判例（具体公司与数字见 `references/cases-1126.md` 第 3、4 条）：验收抽的 3 个数字全在一手报表层且全部通过，盲审却抓出多处硬伤，**全在转抄层**——回购金额被换币种、上期验证点被换项、引用行号指到隔壁表。
   - 根因：验收默认了「标了出处＝出处核对过」。一手层扎实**推不出**转抄层正确。
   - 机械做法：抽查 ≤3 个时，**至少 1 个必须花在转抄层**；凡港元↔人民币折算，用报告自定汇率重乘一遍再除分母（判例：同一笔回购金额出现过三个汇率版本，偏差近 1 个百分点——见 `references/cases-1126.md` 第 3 条）。
   - **L1 溯源 checklist（2026-11-20 定）**：交付前按 `../invest-shared/triage-checklist.md` 跑 L1；季报 L1 全过可免 L2，年报/中报默认 L2。
6. **交付节奏**：每家完成即交草稿，不等整批；验收通过即视为可交付（未过 ACCEPT 脚本检查的仍不得交付；本机推送与归档节奏见 references/local-orchestration.md §六）。

---

### 1.6 配图判断（文字稿完成后；1104 老板定流程）

**顺序不可颠倒：先把文字稿写完，再判断哪里需要图。禁止动笔前预设图表数量（「必出三张」这类配额是错的）。**

逐节扫文字稿，对每个候选位置问两条：

1. 这一段是否在讲**结构、趋势、桥接**？（占比变化、多期序列、从 A 到 B 的每一步）
2. 这个对比是不是「用表格要读者自己算、用图一眼能看出」？

**两条都「是」才配图；只有一条「是」不配。**
- 一两个数字能说清的 → 不画。
- 需要精确对账的 → 表格优先（图会失真）。
- 没有时间序列、没有结构对比的 → 不画。
- 为配图要额外拉数据 → 不画（图必须只用文字稿里已有的数）。

**数量由文字稿决定：可以是 0 张，也可以是 6 张。** 图题写论点不写名词（`../invest-shared/charting.md`）。

**配图评审清单是必交产物**：评审结论落成 `<批次>/CHARTS-<TICKER>.md`（位置 / 图型 / 一句话理由；**判「不画」的也记理由，整篇 0 张也写明理由**），`accept_report.py` F2 检查该文件存在且非空。

**回填位置**：放在它所解释的那张表/那段论证的**后面**、解释性文字的前面——读者先看数、再看图、再读判断。同一图不重复插两次。

**出图、vision 自查与 HTML 渲染（可选 / 第三方可跳过）**：执行者端闭环、`tools/build_report_html.py`（交付层可选工具）一条命令链、交付链路六坑、主题路由 → `references/local-orchestration.md` §三；无出图能力时只交 MD + 配图评审清单。

---

### 1.7 「我们做过哪些拆解」与增量核验分流（本机知识库口径，第三方可跳过）

只查库不查会话记忆、三档回答（已覆盖最新期 / 已过期（列出缺哪几期）/ 完全空白）、交付前订正版检查、「点名的那期已拆过 → 默认增量核验不重跑全篇」的判据与三件动作（配方 `references/incremental-check.md`）→ `references/local-orchestration.md` §四。

---

## 四、数据包（本技能零数据源命令、零外部字段名；原 §四，来源等级表见 references/rules-call.md）

**唯一入口**：`data-requirements.md` 声明要什么；生产者按 `../invest-shared/data-bundle.md` 备包；本技能只做三件事——校验、读、算。合规包的真实形状见 `examples/sample-bundle.json`（A 股样本、脱敏、35 必需字段齐全、`issues` 为空），可直接喂给下面两条命令。

```bash
python3 ../invest-shared/scripts/validate_bundle.py <工作目录>/bundle.json --requirements data-requirements.md
# exit 0 = 合规（含"缺但已在 issues 登记"）；exit 1 = 结构/口径错误或缺口未登记；exit 2 = 读不进来
python3 scripts/calc_verify.py <工作目录>/bundle.json --period 2026Q3                      # 本期 + 同比基期标量直接从包里取；不传 --period 用 meta.data_through
python3 scripts/calc_verify.py <工作目录>/bundle.json --period 2026Q3 --rev 100 --cost 60  # 显式参数优先于包内值，其余仍从包取
python3 scripts/calc_verify.py --rev ... --cost ... --np ... [--seg "..."] [费用/OCF/eps/shares]   # 不传包、手给标量（旧用法不变）
```

> 无 Python 环境时，按 `references/rules-numeric.md` §0–§7 手算（§0 取数与单位 → §1 收入口径 → §2 毛利率 → §3 FCF → §4 核心利润 → §5 获现率 → §6 股数勾稽 → §7 单季倒算），结果与脚本应逐位一致；一致性怎么机器核验见该文件 §13。

- **字段名只用标准名**（`../invest-shared/standard-fields.json`）。报告里出现外部字段名 = 没映射；`validate_bundle.py` 对不在表内的键直接报错
- **口径**：`income` / `cashflow` 项是累计口径，单季由本 skill 倒算（`calc_verify.py` 单季倒算段）；`balance` / `market` 项是时点口径；A 股 Q3 报 = 前 9 个月累计，别去找"单季三季报"。无 Python 环境时，按 `references/rules-numeric.md` §7 手算，结果与脚本应逐位一致。
- **`0.0` = 已核实为 0，`null` = 取不到**。任何 `null` 不当 0 用；`issues` 里点名的缺口按 `data-requirements.md` §二处置
- **来源标注**：数据包字段带 `source.tier`（L1 原文给 file+line / L2 结构化 / L3 第三方）——报告【来源】直接抄 tier + provider 或原文行号
- **原文检索**：定性材料（管理层讨论、附注、分部说明）从财报 TXT 用 `scripts/filing_extract.py` 定位（带行号；`--range` / context / `--after` 三模式，见 §十一）；索引工具的用法与教训见 `../invest-shared/zg-evidence.md`。港股 TXT 是繁体，关键词用繁体

- **执行器对照（2026-11-05 修；判例：11-04 美股五家各写临时 `*_calc.py`，无一调用 calc_verify.py）**：`calc_verify.py` 只吃单期标量，覆盖第六节 1–10 条中的 8 类，**不得再称作「24 条清单的执行器」**。其余 16 条允许写临时核验脚本，但**必须落成文件**（`<工作目录>/<TICKER>_calc.py`）并附执行输出，报告「十、资料链接」给出该脚本路径或 `calc_verify.py` 命令串；`accept_report.py` 会检查这一留痕。无 Python 环境时，按 `references/rules-numeric.md` §1–§12 手算，结果与脚本应逐位一致。
- 数据缺失标 N/A，禁止模型记忆数字
- A 股营收口径注意：数据包 `total_revenue`（营业总收入）与年报「营业收入」（`operating_revenue`）可能有财务子公司利息差，精确对比以年报原文为准（口径坑详见坑点 1）

---

## 8 配图（原 §八 配图 bullet）

- **配图**：文字稿完成后走 1.6 节，按论证需要决定画与不画、画几张；**禁预设张数**。PNG 落 md 同目录的 `charts/` 子目录（md 相对引用）；三规则与技术规范唯一权威版：`../invest-shared/charting.md`（1030 老板定）；出图、vision 自查与 HTML 内嵌见 references/local-orchestration.md §三（可选 / 第三方可跳过）

---

## 7.7 ⑤ 本期转写已留档（原 §七 7.7⑤）

**本期转写已留档**：`transcripts/{代码}/{期间}_transcript.md` 存在且头三行（来源/URL/拉取日/层级）齐全；覆盖检查用 `scripts/check_transcripts.py --company {代码} --require {期间}`（退出码 1 = 缺档；转写根目录由 `--transcripts-dir` 或环境变量 `TRANSCRIPTS_DIR` / `IR_MATERIALS` 给出，本地与云端同一开关，脚本不内置默认路径）。**该条已机器化（`accept_report.py` 的 H8）：只看主稿**——文件名恰为 `{期间}_transcript.md` 或 `{期间}_transcript_L1.md` 的那份必须头部四项齐全（两者并存时 `_L1` 优先），`_src2` / `_src3` / `_summary` / `_zh` / `_ir` 一律算辅助源，**辅助源齐全不能替主稿过关**（报告引的是主稿行号）；仅有辅助源或主稿文件不存在均判 FAIL。

---

## 7.8 港股业绩会官方录音（webcast）取法 — 腾讯实证

> 原 `hk-webcast-audio.md`（已删除），2026-12-04 并入本文件（同属本机取数操作）。

用途：把港股电话会从第三方转写（L3）升到官方录音（L1）。腾讯 2026Q3 实证通过，全场 80:59 音轨落地本地。

### 一、结论先行

腾讯**不发布官方逐字稿**（IR 业绩页只有 Earnings Releases / Earnings Presentation / Webcast Replay / HKEX Announcement），但**发布官方 webcast 回放音轨**。所以 L1 的正确形态是「官方录音 + ASR 转写（未人工校对）」，不是「等官方稿」。

### 二、取流四步

1. **拿回放页短码**：`https://www.tencent.com/investors/results/` 当年最新条目下的 `Webcast` 链接，形如 `https://webcast.tencent.com/<6位短码>`。
2. **问官方 API 要音轨直链**（不需要注册、不需要 sessionId）：
   ```
   curl -sS -X POST https://api.webcast.tencent.com/webcast/v1/status/query \
     -H 'Content-Type: application/json' -H 'Origin: https://webcast.tencent.com' \
     -d '{"webcastId":"<短码>"}'
   ```
   返回 `data.status=vod` 与 `data.vod=https://<id>.vod2.myqcloud.com/.../<xxx>.mp3`，同时返回 `data.keyMark.list`（官方章节索引，含 Q&A / 各议题起始秒）与 `data.title`。
   - 同目录还有 `verify`（含 `title` + `startUtc`，可自证是那一场）、`guest/register`（只有页面前端填表用，取流不需要）、`doc/query`（返回幻灯片图片 URL 数组，需 sessionId）。
3. **ffprobe 验时长**：<30 分钟多半是片头或摘要。2026Q3 实测 194,359,718 字节 / 4858.91 秒 / MP3 320kbps / 32kHz 单声道。
4. **转写**：whisper.cpp large-v3-turbo（`-l en -mc 0`），坑见下节。

### 三、两个必踩的坑

- **`www.tencent.com` 被 TencentEdgeOne 拦**：直连与 本机代理 均返 HTTP 567「请求已被站点安全策略拦截」，curl 换全套浏览器头、真实 Chrome headless 也一样。`static.www.tencent.com`（CDN 静态资源）与 `webcast.tencent.com`（SPA）**不被拦**。要读被拦的 IR 页面，用 Wayback **Save Page Now** 即时抓一份：`curl -L https://web.archive.org/save/<URL>`（本机需经 本机代理；archive.org 直连会超时）。抓回的 HTML 里就有当期短码。
- **whisper.cpp 长音频会复读崩坏**：80 分钟音频默认设置跑到 26 分钟（正好 Q&A 开始处）起退化成同一句幻觉循环、之后整段丢失，且不报错。必须 `-mc 0`（关上下文条件）。发现方式：看 `.txt` 是否出现高频重复行（`sort | uniq -c | sort -rn`）。

### 四、质量三查（交 L1 前的机械动作）

1. 无 >12 秒空档（扫相邻 segment 间隔），证明没有整段漏听；
2. 词/分钟落在 110–160（英文电话会实证 127），偏差 >40% 说明漏段；
3. **关键数字段用第二个引擎复听**：第二引擎环境由本机配置给出（`<ASR venv>`）的 faster-whisper large-v3（CPU float32，`vad_filter=False`）+ 切片，与主转写逐句对比。实证价值：主转写漏读「2026」（`in 26, 27` 被读成 `in 2027`），若不交叉复听会误判成第三方稿出错。

### 五、层级与诚实标注

- 官方录音 + ASR = L1，但必须标「ASR 转写，未人工校对」；校对后才算完全 L1。
- 说话人：webcast 音轨通常**无声纹分离**。腾讯实践上可用录音内主持人报幕（「I will now pass it to Pony / hand over to Martin / …」「The next question comes from X from Y」）与互称（「what James has talked about」）确定章节与提问者；报幕人名 ASR 易错（JPMorgan → Jitlinfurt），拼写只能用第三方稿校订并注明「仅用于标识提问者」。
- 官方 API 返回的 `title` + `startUtc` 是「这一场」的自证，落档案要抄进去。

## 十、坑点 0：执行纪律（原 §十 坑点 0）

0. **执行纪律（2026-08-25 复盘，最高优先级）**：
   - **内联 Python 纪律**：复算脚本先写成文件再执行（`<工作目录>/<TICKER>_calc.py`），留痕可复核；作者本机各执行平台的分叉规范见 references/local-orchestration.md §五
   - **开工先扫已有工具**：数据缺口先查生产者侧有无对应能力；业务 skill 内不自创取数接口
   - **并列任务拆清单**：多重要求接收即拆 todo 逐项打勾，交付前核对无漏项

---

## 十一、原文检索工具

- **`scripts/filing_extract.py`**（2026-08-29 固化）：年报/中报 TXT 正则上下文提取，带行号可直接引用（「中报 L459」体例）。三模式：`--range 480:516`（已知区间）/ 默认命中+前后 context / `--after 40`（表格段落）。替代临时 inline 脚本

---

## 十二、收尾：判据核销落表 + 归档（归档为本机编排，可选 / 第三方可跳过）

- **改 skill 必审（1031 老板定）**：每次修改本 skill 的 SKILL.md / templates / profiles 之后，必须跑指针检查 `python3 scripts/check_paths.py`（SKILL.md 内所有 `../invest-shared/...`、`references/...`、`templates/...`、`scripts/...` 指针逐条验存在，MISS 即非零退出）——正文只允许规则和动作，不允许预置观点；不通过不能提交
- **上期判据核销落表（每期必做，与有无知识库无关）**：上期拆解立的证伪条件/跟踪项，本期逐条核销，结果写进「八、判断与证伪条件」开头（上期判断 ✓强化/✗反转）；上期核心判断本次验证还是反转，要显式回应（承接判据与口径，不沿用其定性）。首次拆解或无上期材料时，核销表注明「无上期基线」。上期材料与核销扫描（`track.py`）的查库入口见 references/local-orchestration.md §一、§六。
- **台账条件要跟得上画像判据（1031 判例）**：核销前先看这条条件的衡量指标现在还算不算数——若画像已判定该指标失真（如某指标失真 → 改用替代观察项），旧条件就**作废重设**而不是机械核销；报告里要写清「条件 ✓ 但判据已废」并给新条件，不能因为指标数字变了就判兑现/未兑现。
- 报告快照、实体页更新（只写长期有效判断：经营趋势变化、管理层指引转向、口径陷阱记录）、跟踪项入账与开工核销的命令和归位规则 → `references/local-orchestration.md` §六（唯一权威版 `../invest-shared/archiving.md`）；公司不在跟踪清单不入账，报告照常交付

---

## 归档候选提取物（2026-12-02 老板定，invest-db 按 B 半剥离）

- 拆解只产出**候选提取物**：原文片段 + 行号 + 用途（哪个字段、哪一节要用）。
- **不调用 `db.py` 写接口**；入库、校验、勾稽由独立流程负责。
- `../invest-shared/gate-and-context.md` 的数据整备闸门同步为「候选提取物由独立流程入库」。
