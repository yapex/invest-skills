# 投资报告配图规范

> 2026-10-30 老板定稿（web-hub 上线后的分层讨论）。本文件 = 配图规范唯一权威版；各分析技能只放指针。

## 原则

**图跟着数据走**——分析时配图为主，发布/渲染环节只做排版拼装，不现场造图。
图不是文的装饰，是分析工具：画图过程暴露的口径/数据问题要回写报告。

## 三规则

1. **分析环节画（首选，覆盖 90%）**：分析时底数在手（数据包 / 财报原文核验过），
   关键表格值得视觉化（数据密度高/结构对比/区间标尺/趋势序列类）→ matplotlib 出图，
   PNG 随报告落 `{知识库根}/assets/`，报告 md 相对引用（如 `![标题](../../../assets/xxx.png)`）。
   叙事型短文不硬配图。
2. **发布环节只允许「表格直译」**：拿到无图报告且报告内自带完整底表时，渲染环节可补画，
   但**每个数字必须能在报告原文里找到**（范式：2026-10-30 腾讯 3R 三图——回购价位记分卡/
   净现金瀑布/买入区间标尺，全部数据来自报告表格）。禁止为配图现场拉新数据。
3. **需报告外数据的图，发布环节禁画**：回分析环节补数重画——防止图与文的时点/口径分叉。

## 唯一实现：通用渲染器（2026-11-03 立）

**所有报告的图都走同一个渲染器，禁止另写第二份**（与「样式只能一处来源」同一条纪律）：

```
skills/3r-framework/templates/charts/render_charts.py  ← 唯一实现，零公司数据
skills/3r-framework/templates/charts/README.md         ← JSON 契约 + 选型指引
cases/<slug>/charts.json                               ← 公司数据（3R 在 cases/；拆解报告不存公司级实例，图由交付层 tools/build_report_html.py 从 --charts 指定的 json 出）
```

支持八种图型：`bar`（带符号柱）、`bar_grouped`（分组柱）、`hbar`（归因横条）、`waterfall`（瀑布桥）、
`line`、`fill`（含常量基线填充）、`pe`（PE 分位）、`panels`（双联图）。

**共性 / 个性的分界**：坐标轴、配色语义（红涨绿跌）、数值标签、参考线、连接线、留白、DPI 是「笔法」，
写死在渲染器里；选哪个指标、切哪个维度、图题那句话是「论点」，只能每次人写，落在 JSON。
所以「自动生成图表」是伪需求——通用的是画法，不是画什么。

调用（无系统全局 matplotlib 时用 `uv run`）：
```bash
uv run python skills/3r-framework/templates/charts/render_charts.py <charts.json> --out <dir>
```

## 技术规范

- matplotlib，Agg 后端，dpi=150；中文字体：`font_manager.addfont("/System/Library/Fonts/STHeiti Medium.ttc")`
  + `rcParams["font.family"] = ["Heiti SC", "STHeiti", "Arial Unicode MS"]`（PingFang 在 matplotlib 不可用，勿用）
- **标题里禁 emoji**（字形缺失渲染成方框）；负号设置 `axes.unicode_minus = False`
- 数字标注防重叠：出图后必须 vision 检查一遍（标注重叠/缺字形/乱码），修完才交付——结构对 ≠ 视听对
- 文件命名 `<项目>-<内容>.png`（如 `tencent3r-buyback.png`），落 `{知识库根}/assets/`，git 提交
- 渲染分发：Markdown 渲染器 `md2html.py`（图片引用自动拷贝到输出目录；若环境提供）→ 站点 `/reports` 路由托管
  → serveo 隧道推送裸链接（链接消息前后零字符，见 deliverable-push skill）
