# 投资报告配图规范

> **唯一权威版**。图是分析工具，画图暴露的口径问题须回写报告。

1. **三规则**：① 分析环节底数核验后优先对高密度对比/趋势出图，短文不硬配图；② 发布环节补图数字 100% 取自正文表格，禁现场拉新数；③ 缺图外数据禁画，回分析环节补数重画。
2. **唯一渲染器**（禁另写第二份）：`skills/3r-framework/templates/charts/render_charts.py`（契约与选型见 `skills/3r-framework/templates/charts/README.md`，支持 `bar`/`bar_grouped`/`hbar`/`waterfall`/`line`/`fill`/`pe`/`panels` 8 型）。
   ```bash
   uv run python skills/3r-framework/templates/charts/render_charts.py <charts.json> --out <dir>
   ```
3. **成图纪律**：标题禁 emoji；出图后视觉检查防重叠与缺字；命名 `<项目>-<内容>.png` 落 `{知识库根}/assets/` 并相对引用。
