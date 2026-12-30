# 3R 报告叙事、排版与图表规范（v3.0）

> 通用表达铁律（来源分级、币种代码 `USD/HKD/JPY`、术语与内部编号首现中文释义 `W1`、正文零裸定位文末集中、短段排版、反数据易得性偏差与黑箱归因分层）见 `../invest-shared/analysis-principles/SKILL.md` 与 `../invest-shared/attribution-protocol.md`（不复述）。

## 1. 骨架、语序与 3R 专属表达

1. **语序与眉标**：开篇固定 `Business > People > Price`——一句定级 + 2×2 总表后直入 Right Business，价格仅一行锚点带过。眉标必填 `as_of`、`data_through`（含财年口径）、`PE口径`、汇率基准。
2. **章号与滑表**：章节只用数字 `1 / 2 / 3 / 4`（禁「树干一」「Tree 1」）；十年序列**最新年在左**，最新中报/季报置最左首列，不硬造「第零部分」；空值写 `—`/`N/A`（禁 0 冒充）。
3. **直陈与去噪**：禁流程自白、禁自我修正口水话、标题与结论写论点不写纯名词、口径差异并列表达；正文用 🟢L1/🟡L2/🔴L3 或 `[1]`，**`## 附录` 之前严禁 `*.txt/*.htm/*.pdf`、`L10+`/`第N行` 或 `[call ...]`**（`S4` 阻断）。

| 节 | 占比 | 必备内容 |
|---|---|---|
| **开篇摘要与 2×2 总表** | ≤1 屏 | 一句定级 + 存在/独占与提价/含金量与回报/People 四格 + 一行价格锚 |
| **1. Right Business（B1–B6）** | ~60% | M0 → **B1** 客户侧抹掉测试 → **B2** 进攻者侧等额资金绝望测试 + 战史与鱼塘 4 指标表 → **B3** `A/B/C 级`/行业豁免 + 量价毛销差实证 → **B4–B5** 十年含金量与 ROIC/ROIIC → **B6** 侵蚀因子 |
| **2. Right People（P1–P2）** | ~20% | **P1** 10 年 FCF 五分账 + 留存 $1 + MOIC → **P2** 小股东保护/SBC/战略兑现 + 收口两问 |
| **3. Right Price（V1）** | **≤10%** | 扣非/扣 SBC 基数、三情景 DCF、Reverse DCF 隐含 g、康姆斯 15× 校验、PE 分位、双档买入线与卖出三线（推导全入附录） |
| **4. 边界：H1–H5 证伪表** | ~5% | 固定列 `条款 \| 监控指标 \| 数字阈值 \| 验证时点 \| 触发动作`（≥3 条量化+时点）+ 最新季报延续 |
| **附录：估值计算与复核留痕** | 附录 | 估值脚本留痕、敏感性矩阵、全篇一手证据定位表、缺失与勘误 |

## 2. 素净排版、图表与交付真源

- **门禁验收（`scripts/lint_report.py`）**：过 `T2–T3`、`S1–S5`、`V1`、`Q1`（B3 提价权定级+数字）、`Q2`（P1 多年定量资本配置）、`Q3`（H1–H5 量化证伪）及 `W1`/`W1-HTML`（首现释义告警）。
- **素净排版**：仅 `**判断：**` 加粗，节间不画 `---`，每段 2–3 句（≤150 字）留空行；比同行毛利率/ROE 先对齐业务结构（`references/pitfalls-full.md` #32），多空大分歧于节末以「正面假设 vs 反面证伪」直答。
- **5 图固定锚点与色板**：`templates/charts/render_charts.py` 产出 `chart_roe.png` / `chart_gm.png` / `chart_cash.png` / `chart_capex.png` / `chart_pe.png`（PE 图禁绝对股价线；常规 `1462×663`，PE `1462×696`）；`charts.json` 禁用裸色值，仅用 `blue #1c4e8a` / `amber #b8860b` / `red #c0392b` / `ink #15181d` / `muted #6b6f76` / `gray #9aa0a8` / `line #e5e1d8`。
- **交付边界**：Markdown + `charts.json`/PNG 为计算、验收与归档真源；如需 HTML，由 Agent 按自身**审美**自由生成（字号 `≥16px`、适配 `color-scheme: light dark` 高对比度，成稿跑 `python3 scripts/lint_report.py --html <报告.html>` 自检，见 `references/local-orchestration.md` §3）。
