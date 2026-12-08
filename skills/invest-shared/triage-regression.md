# L1 溯源门回归记录（腾讯控股 2026Q3 样本）

> 用途：验证 `scripts/triage_check.py` 对 6 处旧错（`examples/triage_samples-tencent-q3.md`）必报警、对订正版零误报。环境：Python 3.10+ stdlib only；词表 `examples/triage_lexicon-tencent.txt`。

## 一、运行命令

```bash
cd skills/invest-shared
TXT="--txt q3=<语料根>/hk00700/00700_腾讯控股_2026_q3.txt --txt h1=<语料根>/hk00700/00700_腾讯控股_2026_h1_zh.txt --txt q1=<语料根>/hk00700/00700_腾讯控股_2026Q1_业绩公告.txt --txt transcript=<INVEST_TMP>/三件套_腾讯控股/data/2026Q3_transcript.md"
LEX="--lexicon ./examples/triage_lexicon-tencent.txt"

python3 scripts/triage_check.py --selftest $TXT $LEX
python3 scripts/triage_check.py --samples ./examples/triage_samples-tencent-q3.md $TXT $LEX
python3 scripts/triage_check.py --report <订正版报告.md> $TXT $LEX
```

规则映射：R1=L1-2 行号存在、R2=L1-2 主题锚定、R3=L1-4 币种/跨币种相加、R4=L1-6 期间口径、R5=L1-8 L3 标注、R6=L1-9 复算式、R7=文件名缺失、R8=行号主题不符。

## 二、8 样本回归与订正反跑结论

| 样本 | 旧错类型 | 对应门 | 实跑结果 |
|---|---|---|---|
| F-INV-01 | 币种标签错误（亿元标港元行） | R3 / L1-4 | **命中** |
| F-INV-02 | 跨币种直接相加 | R3 / L1-4 | **命中** |
| F-INV-03 | 无单季序列支撑写「连续第 N 季」 | R4 / L1-6 | **命中** |
| F-INV-04 | 泛称标签「经营数据」+ 行号主题不符 | R2 + R8 / L1-2 | **命中**（回读升级硬伤） |
| F-INV-05 | 引用 transcript 无 L3 标注 | R5 / L1-8 | **命中** |
| F-INV-06 | 论证悬空（无支撑分句） | L2-B1 | 语义项，脚本不判，交 L2 盲审 |
| F-INV-07 | 证伪表行数 < 判断数 | L2-F1 / H7 | 行数由 `accept_report.py` H7 拦截，语义交 L2 |
| F-INV-08 | 表格引用缺文件名且行号指错表 | R8 / L1-2 | **命中（疑点）** |

- **结果**：L1 抓 6/8，L2 承接 2/8；订正版 377 行报告复跑 `33 复算全过 / 硬伤 0 / 疑点 0 / EXIT=0`；`--selftest` 15/15 OK（含 4 算式反例 + 6 R7/R8 用例，防「把行号当数值」「把判断编号当引用」假阳性）。

## 三、能力边界与指标埋点

- **脚本盲区**：语义悬空/证伪对应（交 L2）、应引未引、单行多主题词仅部分失配、中英译名差异。
- **容差与词表**：百分比 ±0.1pct、普通数 ±0.5% 相对容差；R2/R7/R8 依赖 `--lexicon` 公司词表。
- **审计埋点**：`python3 scripts/record_audit_metrics.py --report` 读写 `INVEST_AUDIT_LEDGER`（或 `<hermes-home>/state/invest-audit-metrics.jsonl`）汇总 L1 拦截/L2 硬伤/逃逸率。
