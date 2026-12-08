# 本机运维（local-ops.md）

> 本机执行细则（更深知识库/HTML/推送编排见 `references/local-orchestration.md`）。

## 1. 读数据包与原始材料覆盖

过 `validate_market.py`（exit 0）后通读 `issues`（本期核心缺回源补，历史期缺降级，详见 `data-requirements.md` §二）。必覆盖原数：分部两期原值、利润表逐项、现金流表三段（融资段逐行）、一次性项脚注、业绩指引（标来源）、股数（基本+稀释）、**临时公告逐份**（`ir-materials/<code>/announcements/` 与顶层 `YYYY-MM-DD_*.txt`，防漏调价与人事留置）。

## 1.5 批量拆解排期（≥2 家，落盘 `$INVEST_TMP/<批次>/TASK-teardown-<TICKER>.md`）

1. **先出队列**：列公司/期间/顺序/产出（已覆盖最新期剔除，查库口径见 `references/local-orchestration.md` §四）。
2. **派发前置闸**：每家逐条确认 ① `data_through` 等于本期且校验 exit 0 ② 原文可取 ③ 电话会可取，任一不通先补数据。
3. **任务书落盘、串行派发（并发=1）**：长文放任务书文件，上下文仅放路径+硬约束；一家验收过再派下一家。
4. **脚本验收**：跑 `python3 scripts/accept_report.py --md <草稿.md> --out <批次>/ACCEPT-<TICKER>.md`（不达标打回重跑，禁手工补；H8 强制核 `[call ` 对应 `transcripts/` 主稿 `{期间}_transcript.md` 或 `_L1.md`，四项头部齐，辅助源 `_src2`/`_summary`/`_zh`/`_ir` 不可顶替，`--skip-h8` 标 SKIP）。
5. **抽查预算与 L1 溯源**：抽查 ≤3 个数字时**至少 1 个给转抄层**（打开被引文件按行号对质、重算跨币种汇率），交付前过 `../invest-shared/triage-checklist.md`（季报 L1 过可免 L2，中/年报默认 L2）。每家完即交草稿。

## 1.6 配图判断（文字稿后进行，禁预设张数）

逐节问两问：①讲结构/趋势/桥接吗 ②表格要算而图一眼能看清吗？**全「是」才配**（一两数说清/需精确对账/无时序结构对比/需额外拉数 → 不画）。图题写论点（见 `../invest-shared/charting.md`），落 `<批次>/CHARTS-<TICKER>.md`（0 张也记理由，`accept_report.py` F2 必查），回填在对应表后、解释文字前（PNG 放 md 同目录 `charts/`）。出图与 HTML 见 `references/local-orchestration.md` §三。

## 1.7 增量核验分流

见 `references/local-orchestration.md` §四与 `references/incremental-check.md`。

## 四、数据包、执行器对照与手算（来源等级见 `references/rules-call.md`）

```bash
python3 ../invest-shared/scripts/validate_bundle.py <工作目录>/bundle.json --requirements data-requirements.md
python3 scripts/calc_verify.py <工作目录>/bundle.json --period 2026Q3
python3 scripts/calc_verify.py <工作目录>/bundle.json --period 2026Q3 --rev 100 --cost 60
```

- 仅用标准名；`income`/`cashflow` 为累计口径（`0.0`=真零，`null`=缺失禁填 0）；A 股精确营收对照用 `operating_revenue`。无 Python 环境按 `references/rules-numeric.md` §0–§12 手算（与脚本逐位一致）。
- **执行器对照**：`calc_verify.py` 覆盖第 1–10 条中的 8 类单期标量；其余核验写临时脚本落盘 `<工作目录>/<TICKER>_calc.py` 并附命令串与输出至报告「十三、资料链接与自算留痕」（`accept_report.py` 检查）。

## 7.7⑤ 转写留档与 7.8 港股官方录音（webcast）取法

- **7.7⑤**：`transcripts/{代码}/{期间}_transcript.md`（或 `_L1.md`）存在且头部四项（来源/URL/拉取日/层级）齐；校验用 `python3 scripts/check_transcripts.py --company {代码} --require {期间}`（根目录走 `--transcripts-dir` 或 `TRANSCRIPTS_DIR`/`IR_MATERIALS`）。
- **7.8 港股 webcast 音轨（腾讯实证，L1 标「ASR 未人工校对」）**：
  1. 取 `results/` 页 `Webcast` 短码（被 EdgeOne 拦时用 Wayback `curl -L https://web.archive.org/save/<URL>` 抓页面拿短码，或用不被拦的 `static.www.tencent.com`/`webcast.tencent.com`）。
  2. `curl -sS -X POST https://api.webcast.tencent.com/webcast/v1/status/query -H 'Content-Type: application/json' -H 'Origin: https://webcast.tencent.com' -d '{"webcastId":"<短码>"}'` 取 `data.vod`、`data.keyMark.list`、`data.title`（`verify` 给 `startUtc` 自证场次）。
  3. `ffprobe` 验时长（<30 分多为片头）→ `whisper.cpp large-v3-turbo -l en -mc 0`（防长音频复读崩坏）。
  4. 质量三查：无 >12s 空档、词频 110–160 词/分、关键数字段用第二引擎（faster-whisper `vad_filter=False`）复听交叉验证；说话人按主持报幕识别并用第三方稿仅校对人名拼写。

## 十、坑点 0 & 十一、原文检索 & 十二、收尾与候选提取物

- **坑点 0**：长脚本先写文件再跑（平台分叉见 `references/local-orchestration.md` §五）；缺数找生产者，并列任务拆 checklist 逐项打勾。
- **十一、`scripts/filing_extract.py`**：年/中报 TXT 正则带行号提取（`--range 480:516` / 默认上下文 / `--after 40`）。
- **十二、收尾**：改 skill 必跑 `python3 scripts/check_paths.py --all-docs`（MISS=0）；每期必做上期判据核销落「八、判断与证伪条件」（指标失真时作废旧条件重设，写清「条件✓但判据已废」）；双写归档与 `track.py` 见 `references/local-orchestration.md` §六。
- **候选提取物（半剥离）**：拆解仅产出 `原文片段 + 行号 + 用途`，不调用 `db.py` 写接口。
