# charts.json 契约与通用图表规范

> **数据与呈现分离**：规则在渲染器，观点与数据在 `cases/<slug>/charts.json`；`templates/` 零公司实例数据。

## 1. 调用与环境限制

```bash
python3 templates/charts/build_pe_series.py <bundle.json> --merge cases/<slug>/charts.json --title "<论点图题>"
python3 templates/charts/render_charts.py cases/<slug>/charts.json --out <输出目录>
```

- 仅依赖 Python 3.10 标准库 + `matplotlib` / `numpy`（轻量白名单内；无 matplotlib 时跳过出图仅交 Markdown）；禁写 `str | None` 保持 3.9/3.10 兼容。
- 中文字体默认按 macOS（`PingFang SC` / `Hiragino Sans GB` / `STHeiti`）→ Linux / Docker（`Noto Sans CJK SC` / `WenQuanYi Zen Hei` / `Source Han Sans SC`）→ Windows（`Microsoft YaHei`）回退（v2.14.2 起）；Docker 环境可直接通过仓库根 `./invest-docker render-charts <charts.json> --out work/charts` 零配置出图。

## 2. JSON 字段契约

- **顶层**：`charts`（必填数组）、`figsize`（默认 `[8.6, 3.9]`）、`dpi`（默认 `170` → `1462×663` px）、`output_dir`（默认 `--out` 或 JSON 同目录）。
- **每图通用**：`file`（必填，五固定锚：`chart_roe.png` / `chart_gm.png` / `chart_cash.png` / `chart_capex.png` / `chart_pe.png`）、`kind`、`title`（**必写论点，禁写纯名词**）、`x`、`y_label`、`x_type`（`category`/`numeric`/`date`）、`ylim`、`note`（底部脚注，自动留白）、`ref_lines`（`[{y, label, color, style, lw, label_dy}]`）、`annotations`、`points`。
- **支持图型与选型指南**：
  - `bar`（同比/好坏变化）：`y`、`bar_colors`（`"auto"`=红涨绿跌 / 颜色名 / 逐柱数组）、`width`(0.62)、`value_fmt`、`y_margin`(0.16)。
  - `hbar`（增量归因）：`y`、`values`、`bar_colors`、`value_fmt`。
  - `waterfall`（期间桥接）：`steps` (`[[标签, 数值, start|delta|end]]`)、`total_color`、`y_floor`（**用了必在正文/图注标纵轴截断**）。
  - `line` / `fill`（趋势 vs 警戒线）：`series`、`legend_loc`；`fill` 加 `fill_between:{a, b, color, alpha, base}`。
  - `bar_grouped`（双指标/同业并排）：`x`、`series`（逐系列**显式写 `color`**，`"auto"` 支持逐值着色）、`group_width`(0.78)。
  - `pe`（贵不贵，PE 图惯例 `[8.6, 4.1]` → `1462×696`）：由 `build_pe_series.py` 从 `market_series.pe_ttm` 自动生成写入。
  - `panels`（双面合成一图）：2 个子图 spec + `width_ratios` + `suptitle`（禁止嵌套）。

## 3. 调色板与验收自查

- **固定调色板**（禁在 JSON 写十六进制）：`blue` #1c4e8a｜`ink` #15181d｜`line` #e5e1d8｜`amber` #b8860b｜`gray` #9aa0a8｜`red` #c0392b｜`muted` #6b6f76。
- **硬约束与常见坑**：① 每图只讲一个论点，标题写结论 ② 被一次性负基数扭曲的正同比柱禁开 `auto`，改灰/蓝逐柱配色 ③ 坐标区内无空角放图例时设 `"legend": false`，颜色写进标题 ④ 窄柱标签撞车调小 `value_size` 到 `9–9.5` 或只标本期 ⑤ 渲染后必逐张视觉检查：**无图例压柱、无标注重叠、无负号缺字形、无标签裁切**；进 HTML 后验证每张 `naturalWidth > 0`；改渲染器须对像素尺寸与视觉标注回归。
