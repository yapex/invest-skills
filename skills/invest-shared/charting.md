# 投资报告配图规范

> **唯一权威版**。各分析技能只放指针。图是分析工具，画图暴露的口径问题须回写报告。

## 三规则

1. **分析环节出图（首选 90%）**：底数核验后对高密度/对比/标尺/趋势表用 matplotlib 出图，PNG 落 `{知识库根}/assets/` 并相对引用；叙事短文不硬配图。
2. **发布环节仅限表格直译**：补图数字必须 100% 来自报告正文表格，严禁现场拉新数。
3. **缺图外数据禁画**：须回分析环节补数重画，防图文口径分叉。

## 唯一渲染器

禁止另写第二份渲染脚本：
- 渲染器：`skills/3r-framework/templates/charts/render_charts.py`（零公司数据）
- 契约与选型：`skills/3r-framework/templates/charts/README.md`
- 数据配置：`cases/<slug>/charts.json`（3R 存 `cases/`；拆解按 `charts.json` 直接调用 `render_charts.py` 出图）
- 支持 8 型：`bar`、`bar_grouped`、`hbar`、`waterfall`、`line`、`fill`、`pe`、`panels`；调用：`uv run python skills/3r-framework/templates/charts/render_charts.py <charts.json> --out <dir>`。

## 技术规范

- `matplotlib` Agg 后端，`dpi=150`；字体 `/System/Library/Fonts/STHeiti Medium.ttc` + `["Heiti SC", "STHeiti", "Arial Unicode MS"]`（禁 PingFang）；`axes.unicode_minus = False`；**标题禁 emoji**。
- 出图后须 vision 检查防重叠/缺字；命名 `<项目>-<内容>.png` 落 `{知识库根}/assets/` 并提交；供 Markdown 报告引用或 Agent 自由生成 HTML 时嵌入。
