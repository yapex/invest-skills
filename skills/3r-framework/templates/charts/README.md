# charts.json 契约

投资报告（3R / 财报拆解 / 周报）的图**数据与呈现分离**：数据、图题、标注全部写在 `charts.json` 里，由 `render_charts.py` 统一渲染。
本目录不含任何公司数据；公司数据放 `cases/<名字>/charts.json`（参考实例见 `cases/hk00700-3r-2026h1/`）。

## 顶层字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `charts` | ✓ | 图的数组，按顺序渲染 |
| `figsize` | | `[宽, 高]`，英寸，默认 `[8.6, 3.9]` |
| `dpi` | | 默认 170（8.6×3.9 @170dpi ≈ 1462×663 px，与正文版心匹配） |
| `output_dir` | | 输出目录；不给则用 `--out` 参数，再不给就落到 json 同目录 |

## 每张图的通用字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `file` | ✓ | 输出文件名，如 `chart_capex.png`（图名固定，见下方命名） |
| `kind` | ✓ | `bar` / `line` / `fill` / `pe` |
| `title` | ✓ | **写论点，不写名词**（「维持这门生意的成本：十年趴在 5-7%，AI 两年把它抬到 24%」） |
| `x` | ✓ | 横轴刻度数组 |
| `y_label` | | 纵轴标签 |
| `x_type` | | `category`（默认，字符串/索引）或 `numeric`（数值轴）或 `date`（日期轴） |
| `ref_lines` | | 水平参考线：`[{y, label, color, style, lw, label_dy}]` |
| `annotations` | | 文字标注：`[{x, y, text, color, size, bold, offset:[dx,dy], ha, va}]` |
| `points` | | 散点：`[{x, y, color, size}]` |

## 按图型

**bar**：`y`（数值数组）、`bar_colors`（颜色名 / 逐柱数组 / **`"auto"` = 按值正负自动红涨绿跌**）、
`width`（柱宽，默认 0.62）、`value_fmt`（柱顶数值格式，如 `"{:+.2f}%"`，不给则不标）、
`value_size`、`y_margin`（上下留白，默认 0.16，防止标签撞刻度）

**hbar**（水平条·归因分解）：`y`（标签数组）、`values`（数值数组）、`bar_colors`（默认 `auto`）、
`value_fmt`（默认 `"{:+.1f}"`）、`width`。正值标右、负值标左，自动对称 xlim。

**waterfall**（瀑布·期间桥接）：`steps` = `[[标签, 数值, kind], ...]`，`kind` ∈
`start`（起点总量）/ `delta`（增减项）/ `end`（终点总量）。增量柱自动正红负绿、自动画连接线、
自动标注数值；`total_color`（默认 blue）、`value_fmt`（默认 `"{:+.2f}"`）、`total_fmt`（起终点数值格式，
默认 ≥100 显示整数、否则两位小数）、`y_floor`（纵轴下限，放大 ±10 亿量级变化时用，
**用了必须在正文或图注写明纵轴截断**）、`xtick_size`。负增量标签落在柱体下沿之外（不压在深绿柱内）。

**line**：`series` = `[{name, values, color, marker, ms, lw, ls}]`、`legend_loc`（默认 upper left）
`name` 不给就不画图例。

**fill**：同 line，额外 `fill_between` = `{a: 序列下标, b: 序列下标, color, alpha}`；
`b: null` 时改为「序列 a 对常量基线填充」，基线值用 `base`（默认 0）——单序列趋势图用这个

**pe**：`series[0].values` = `[[日期, PE], ...]`、`ref_lines`（中位数/分位线）、`current` = `{label, offset}`、可单独给 `figsize`（PE 图惯例 8.6×4.1）
PE 图规格不用手贴：`build_pe_series.py <bundle.json> --merge <charts.json>` 从数据包 `market_series.pe_ttm` 取月度序列、算好分位线并写入/替换该 json 里的 pe 图。

**bar_grouped**（分组柱·多序列并排）：`x`（类目）、`series` = `[{name, values, color, alpha}]`、
`value_fmt`、`group_width`（一组总宽，默认 0.78）、`y_margin`、`legend_loc` / `legend_ncol` / `legend_size`。
`series[].color` 支持 `"auto"`（逐值按正负取色）——同业对比里「营收/归母同比」两列都这样用。

**panels**（多面板联图）：`panels` = 两个子图 spec（各含自己的 `kind`、`title`），
`width_ratios`（默认等宽）、`suptitle`（总标题，写整张图的论点）。用于「累计 vs 单季」并排归因、
「结构对比 ｜ 搬家算术」、「同业对比 ｜ 历史周期」这类一张图讲两层意思的场合。
子图 spec 用任意支持的单图型，不许嵌套 panels。

**所有单图型通用**：`ylim`（纵轴区间，如 `[0, 88]`）、`note`（图脚注，小字落图底部，**用了就自动给底部留白**）、`figsize`、`title`、`y_label`

## 配色（固定，勿逐图自定义）

`blue` #1c4e8a · `ink` #15181d · `line` #e5e1d8 · `amber` #b8860b · `gray` #9aa0a8 · `red` #c0392b · `muted` #6b6f76
需新色时在 `render_charts.py` 的 `PALETTE` 加，不在 JSON 里写十六进制。

## 图名约定

五主题固定：`chart_roe.png`（一问）· `chart_gm.png`（独特性判定）· `chart_cash.png`（三问）·
`chart_capex.png`（四问）· `chart_pe.png`（Right Price）。图名固定才能与正文 `<img>` 锚点对上。

## 选型指引：你要说哪句话，就用哪种图

图型不是素材库，是「论点的形状」。先想清楚这一句要说什么，再对号：

| 要说的话 | 图型 | 典型场景 |
|---|---|---|
| 「这个变化是好是坏」 | `bar` + `bar_colors: "auto"` | 同比增速、分渠道/分产品增减、逐年对比 |
| 「利润/现金流从 A 走到 B，中间靠什么」 | `waterfall` | 利润桥、OCF 归因桥、毛利到净利拆解 |
| 「增量里谁贡献最多、谁在拖」 | `hbar` | 现金流量表逐项归因、分部增量贡献 |
| 「这个指标现在离警戒线有多远」 | `fill` + `ref_lines` | 合同负债、存货、负债率对阈值线的距离 |
| 「两个口径谁跑赢谁」 | `line`（多序列） | ROE vs 资本成本、净利 vs 经营现金流 |
| 「两个对象谁高谁低」 | `bar_grouped` | 同业单季对比、本期 vs 同期、分渠道对比 |
| 「贵不贵」 | `pe` | PE-TTM 十年序列 + 分位线 + 当前点 |
| 「两个层面合成一张」 | `panels` | 左「累计 vs 单季」+ 右「逐项归因」；左「同业」+ 右「周期」 |

**两条硬约束**（1030/1031 老板定，别破）：每图只讲一个论点；图题写结论不写名词
（「蓄水池五期缩水 73%」而不是「合同负债趋势」）。图必须替掉一段文字才挣得到版面。

## 共性 vs 个性：哪些能通用，哪些不能

**能通用的（本渲染器覆盖）**：坐标轴、配色语义（红涨绿跌）、数值标签、参考线、标注、
中文字体、留白、DPI、连接线、纵轴截断。这些是「画法」，跨公司跨行业不变，写死在代码里。

**不能通用的（必须每次人写）**：**选哪个指标**、**切哪个维度**、**图题那句话**、
**哪些项归到一组**。这些是「论点」，同一家公司换个季度就变。它们全部落在 JSON 里，
不污染代码——这正是 `templates/` 零公司数据、`cases/<名字>/charts.json` 存数据的理由。

一句话：**通用的是笔法，不通用的是要画什么。** 追求「自动生成图表」是伪需求——
自动生成的只能是没有观点的图；这里保住观点，只把「怎么画」标准化。

## 用法

路径相对本 skill 目录。

```bash
# 生成 PE 序列并直接 merge 进 charts.json（吃数据包 market_series.pe_ttm；不给 --merge 则只往 stdout 打 JSON）
python3 templates/charts/build_pe_series.py <bundle.json> --merge cases/<名字>/charts.json --title "<论点式图题>"

# 渲染（输出到 json 同目录，或 --out 指定）
python3 templates/charts/render_charts.py cases/<名字>/charts.json --out <产物目录>
```

**运行环境约束**：两个脚本只用 Python 3.10 标准库 + `matplotlib` / `numpy`（轻量白名单内），不联网、不依赖任何外部仓库路径；`render_charts.py` 是**可选离线出图能力**——没有 matplotlib 的环境可跳过，只交 Markdown。中文字体默认按 macOS（`PingFang SC` / `Hiragino Sans GB` / `STHeiti`）→ Linux / Docker（`Noto Sans CJK SC` / `WenQuanYi Zen Hei` / `Source Han Sans SC`）→ Windows（`Microsoft YaHei`）回退（v2.14.1 起）；Docker 环境可直接通过仓库根 `./invest-docker render-charts <charts.json> --out work/charts` 零配置出图。`build_pe_series.py` 吃数据包（`../invest-shared/data-bundle.md` 的 `market_series.pe_ttm`，缺失时按 `data-requirements.md` 要求由备包方补齐）；禁写 `str | None` 这类 3.10+ 注解（作者本机 3.9 环境一导入就 `TypeError`），需要新语法时用 `Optional` 或干脆不注解。作者本机两个平台的 python 环境差异见 `references/local-orchestration.md` §二。

## 常见坑（出图前自查）

- **bar_grouped 不给 color = 两个序列同色**：默认色是同一个 blue，图例两格颜色相同，读者分不出本期与上期。逐序列显式写 `color`：同期对比用 `gray`（上年）/ `blue`（本期），两个指标并列用 `blue` / `amber`。
- **图例默认落在坐标区内、会压柱**：`legend_loc` 只在 axes 内部选位，柱子接近顶端时 upper right 必撞。先判断哪一角是空的再指定；没有空角就 `"legend": false`，把颜色含义写进标题（「蓝=毛利率，金=经营利润率」）——不要在柱子上硬塞图例。
- **窄柱上的数值标签会互相重叠**：一组两三根柱时 11.5 号字放不下，`value_size` 降到 9–9.5、`figsize` 加宽 0.8–1.0 英寸；仍挤就只标本期序列，另一序列靠图例读。
- **`bar_colors: "auto"` 按正负着色，不按好坏**：被一次性项目压低的基期柱是正数，auto 会给它刷成「上涨红」，正好把「基数失真」讲反。这类图改逐柱显式配色：灰=被扭曲口径，蓝=干净口径。
- **瀑布图负增量标签**：已改为落在柱体下沿之外（旧版压在深绿柱内、深色字看不清）；起终点数值用 `total_fmt` 控制。
- **每张图过一遍 vision**：查四样——图例压柱、数值标注重叠、负号缺字形（方框）、标签被画布裁掉。尺寸对不等于视觉对。

## 验收

渲染后逐张看：图题是论点、无文字压线/截断、柱子高亮正确、参考线标签不压数据。

**进 HTML 后再验一层**（作者本机渲染链，见 `references/local-orchestration.md` §三）：浏览器打开产物，`document.images` 每张 `naturalWidth > 0`——路径错时页面不报错，只是图空白。

**改渲染器后的回归口径（两步，缺一不可）**：
1. 像素：用 `cases/` 的 json 回跑，`sips -g pixelWidth -g pixelHeight` 与线上定版逐张对（3R 图 1462×663、PE 图 1462×696）——尺寸漂移说明 figsize/dpi/tight_layout 被动了。
2. 视觉：vision 逐张比对，柱状图验「逐柱配色/参考线/数值标注位置」，折线图验「散点/双向偏移标注」。尺寸对但标注跑位是最常见的回归形态，只比尺寸查不出来。
