#!/usr/bin/env python3
"""投资报告通用图表渲染器：读 charts.json → 出 PNG。本文件不含任何公司数据。

用法：
    python3 render_charts.py <charts.json> [--out 输出目录]

JSON 契约见同目录 README.md。支持图型（八种，覆盖 3R / 财报拆解 / 周报全场景）：
    bar        柱状（逐柱配色、语义自动着色 bar_colors="auto"、柱顶数值 value_fmt）
    bar_grouped 分组柱（多序列并排：同业对比、本期 vs 同期、分渠道对比）
    hbar       水平条（逐项归因 / 贡献分解，正负自动红绿）
    waterfall  瀑布（期间桥接：起点总量 → 各项增减 → 终点总量，自动连接线）
    line       折线（多序列、marker、参考线、标注）
    fill       折线 + 填充（两序列之间，或对常量基线）
    pe         日期轴折线 + 分位参考线 + 当前点标注（PE 分位图）
    panels     多面板联图（左右并排两个子图，如「累计 vs 单季」+「逐项归因」）

设计原则：数据与图题全部外置，换公司只改 JSON，不改本文件。
配色语义：up=涨/改善（红）、down=跌/恶化（绿），符合 A/H 股惯例；blue 为中性主色。
"""
import datetime
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

plt.rcParams["font.sans-serif"] = [
    "PingFang SC",
    "Hiragino Sans GB",
    "STHeiti",
    "Noto Sans CJK SC",
    "WenQuanYi Zen Hei",
    "Source Han Sans SC",
    "Microsoft YaHei",
    "DejaVu Sans",
]
plt.rcParams["axes.unicode_minus"] = False

PALETTE = {
    "blue": "#1c4e8a",
    "ink": "#15181d",
    "line": "#e5e1d8",
    "amber": "#b8860b",
    "gray": "#9aa0a8",
    "red": "#c0392b",
    "muted": "#6b6f76",
    # 语义色（2026-11-03 增，财报拆解通用型）：up=涨/改善（红），down=跌/恶化（绿），
    # pos/neg=正负贡献，auto=按值正负自动取 up/down
    "up": "#c0392b",
    "down": "#1e8449",
    "lilac": "#9b59b6",   # 对比序列（非涨跌语义时用，与 blue 区分）
}


def color(name: str) -> str:
    return PALETTE.get(name, name)


def style_axes(ax, title, y_label=None):
    ax.set_title(title, fontsize=15, fontweight=650, color=PALETTE["ink"], loc="left", pad=14)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(PALETTE["line"])
    ax.tick_params(colors=PALETTE["muted"], labelsize=12)
    ax.grid(axis="y", color=PALETTE["line"], lw=0.6, alpha=0.6)
    ax.set_axisbelow(True)
    if y_label:
        ax.set_ylabel(y_label, fontsize=12, color=PALETTE["muted"])


def draw_ref_lines(ax, refs) -> None:
    for ref in refs or []:
        c = color(ref.get("color", "gray"))
        ax.axhline(
            ref["y"],
            color=c,
            lw=ref.get("lw", 1.0),
            ls=ref.get("style", "--"),
            alpha=ref.get("alpha", 1.0),
        )
        if ref.get("label"):
            ax.text(
                ref.get("label_x", 0.1),
                ref["y"] + ref.get("label_dy", 0.5),
                ref["label"],
                fontsize=ref.get("label_size", 11.5),
                color=c,
            )


def xpos(x, x_type: str, x_list):
    """把标注的 x 统一换算成绘图坐标。"""
    if x_type == "category":
        if isinstance(x, (int, float)):
            return x
        return x_list.index(x)
    if x_type == "date":
        return datetime.date.fromisoformat(x) if isinstance(x, str) else x
    return x


def draw_points(ax, points, x_type: str, x_list) -> None:
    for pt in points or []:
        ax.scatter(
            [xpos(pt["x"], x_type, x_list)],
            [pt["y"]],
            color=color(pt.get("color", "red")),
            zorder=5,
            s=pt.get("size", 42),
        )


def draw_annotations(ax, annotations, x_type: str, x_list) -> None:
    for an in annotations or []:
        ax.annotate(
            an["text"],
            xy=(xpos(an["x"], x_type, x_list), an["y"]),
            xytext=tuple(an.get("offset", (0, 10))),
            textcoords="offset points",
            fontsize=an.get("size", 12),
            color=color(an.get("color", "muted")),
            fontweight=700 if an.get("bold") else 400,
            ha=an.get("ha", "left"),
            va=an.get("va", "bottom"),
        )


def _auto_colors(values, fallback="blue"):
    """语义自动着色：值>=0 → up（红），<0 → down（绿）。"""
    return ["up" if (v is not None and v >= 0) else "down" for v in values] if values else [fallback]


def _value_labels(ax, x, y, fmt, colors, size=11.5, gap=6):
    """柱顶/柱底数值标签（负值标在下方），用像素偏移，保证不贴柱子。"""
    for xi, v, c in zip(x, y, colors):
        if v is None:
            continue
        ax.annotate(fmt.format(v), xy=(xi, v), xytext=(0, gap if v >= 0 else -gap),
                    textcoords="offset points", ha="center",
                    va="bottom" if v >= 0 else "top",
                    fontsize=size, fontweight=700, color=color(c))


def render_bar(ax, spec, x_type):
    y = spec["y"]
    x = spec.get("x") or [str(i) for i in range(len(y))]
    colors = spec.get("bar_colors", "blue")
    if colors == "auto":
        colors = _auto_colors(y)
    elif isinstance(colors, str):
        colors = [colors] * len(y)
    ax.bar(x, y, color=[color(c) for c in colors], width=spec.get("width", 0.62))
    style_axes(ax, spec["title"], spec.get("y_label"))
    vals = [v for v in y if v is not None]
    if vals and min(vals) < 0 < max(vals):  # 仅跨零时才画零轴（全正/全负图不加线，保持原貌）
        ax.axhline(0, color=PALETTE["ink"], lw=0.8)
    fmt = spec.get("value_fmt")
    if fmt:  # 只有自己标数值时才扩边距（避免改动既有图型的既视效果）
        ax.margins(y=spec.get("y_margin", 0.16))
        _value_labels(ax, x, y, fmt, colors, size=spec.get("value_size", 11.5))
    draw_ref_lines(ax, spec.get("ref_lines"))
    draw_annotations(ax, spec.get("annotations"), "category", x)
    draw_points(ax, spec.get("points"), "category", x)


def render_line(ax, spec, x_type, fill=False):
    x_raw = spec["x"]
    if x_type == "date":
        x = [datetime.date.fromisoformat(d) if isinstance(d, str) else d for d in x_raw]
    else:
        x = x_raw
    series = spec["series"]
    plotted = []
    for s in series:
        (ln,) = ax.plot(
            x,
            s["values"],
            color=color(s.get("color", "blue")),
            lw=s.get("lw", 2.2),
            marker=s.get("marker"),
            ms=s.get("ms", 4),
            ls=s.get("ls", "-"),
            label=s.get("name"),
        )
        plotted.append(ln)
    if fill and spec.get("fill_between") is not None:
        cfg = spec.get("fill_between") or {}
        a, b = cfg.get("a", 0), cfg.get("b", 1)
        if b is None:  # 基线填充：序列 a 对常量基线（default 0）
            ax.fill_between(x, series[a]["values"], cfg.get("base", 0),
                            color=color(cfg.get("color", "blue")), alpha=cfg.get("alpha", 0.08))
        elif len(series) >= 2:
            ax.fill_between(
                x,
                series[a]["values"],
                series[b]["values"],
                color=color(cfg.get("color", "blue")),
                alpha=cfg.get("alpha", 0.08),
            )
    style_axes(ax, spec["title"], spec.get("y_label"))
    draw_ref_lines(ax, spec.get("ref_lines"))
    draw_annotations(ax, spec.get("annotations"), x_type, x_raw if x_type != "date" else x)
    draw_points(ax, spec.get("points"), x_type, x_raw if x_type != "date" else x)
    if any(s.get("name") for s in series):
        ax.legend(frameon=False, fontsize=12, loc=spec.get("legend_loc", "upper left"))


def render_pe(ax, spec, x_type):
    rows = spec["series"][0]["values"]  # [[date, pe], ...]
    dates = [datetime.date.fromisoformat(r[0]) for r in rows]
    pes = [float(r[1]) for r in rows]
    ax.plot(dates, pes, color=color(spec.get("line_color", "blue")), lw=1.3)
    for ref in spec.get("ref_lines", []):
        c = color(ref.get("color", "gray"))
        ax.axhline(ref["y"], color=c, lw=0.8, ls=ref.get("style", "--"), alpha=ref.get("alpha", 0.6))
        if ref.get("label"):
            ax.text(dates[spec.get("label_at", len(dates) // 12)], ref["y"], ref["label"],
                    fontsize=11, color=c)
    cur = spec.get("current", {})
    if cur:
        ax.scatter([dates[-1]], [pes[-1]], color=color("amber"), zorder=5, s=42)
        ax.annotate(
            cur.get("label", f"{pes[-1]:.1f}"),
            xy=(dates[-1], pes[-1]),
            xytext=tuple(cur.get("offset", (-86, -26))),
            textcoords="offset points",
            fontsize=12.5,
            color=color("amber"),
            fontweight=700,
        )
    style_axes(ax, spec["title"], spec.get("y_label"))
    draw_annotations(ax, spec.get("annotations"), "date", dates)



def render_hbar(ax, spec, x_type):
    """水平条：归因桥 / 逐项贡献分解。y=标签，values=数值，bar_colors=auto 按正负红绿。"""
    labels = spec["y"]
    vals = spec["values"]
    colors = spec.get("bar_colors", "auto")
    if colors == "auto":
        colors = _auto_colors(vals)
    elif isinstance(colors, str):
        colors = [colors] * len(vals)
    ypos = list(range(len(vals)))[::-1]
    ax.barh(ypos, vals, color=[color(c) for c in colors],
            height=spec.get("width", 0.58), alpha=spec.get("alpha", 0.92))
    for yi, v, c in zip(ypos, vals, colors):
        fmt = spec.get("value_fmt", "{:+.1f}")
        ax.text(v + (max(map(abs, vals)) * 0.02) * (1 if v >= 0 else -1), yi, fmt.format(v),
                va="center", ha="left" if v >= 0 else "right",
                fontsize=spec.get("value_size", 11.5), fontweight=700, color=color(c))
    ax.set_yticks(ypos)
    ax.set_yticklabels(labels, fontsize=12)
    ax.axvline(0, color=PALETTE["ink"], lw=0.8)
    style_axes(ax, spec["title"], spec.get("y_label"))
    ax.grid(axis="x", color=PALETTE["line"], lw=0.6, alpha=0.6)
    ax.grid(axis="y", visible=False)
    lim = max(map(abs, vals)) * 1.30
    ax.set_xlim(-lim, lim)



def render_waterfall(ax, spec, x_type):
    """瀑布图：steps = [[标签, 增量, kind]]，kind: start/end=总量柱（蓝），delta=浮动柱（正红负绿）。
    start 的值是起点水平，end 的值是终点水平，delta 的值是增量。"""
    steps = spec["steps"]
    xs, bottoms, heights, cols = [], [], [], []
    run = 0.0
    for i, (lab, v, kind) in enumerate(steps):
        xs.append(i)
        if kind in ("start", "end"):
            bottoms.append(0)
            heights.append(v)
            cols.append(spec.get("total_color", "blue"))
            run = v
        else:
            if v >= 0:
                bottoms.append(run)
                heights.append(v)
            else:
                bottoms.append(run + v)
                heights.append(-v)
            cols.append("up" if v >= 0 else "down")
            run += v
    ax.bar(xs, heights, bottom=bottoms, width=spec.get("width", 0.58),
           color=[color(c) for c in cols], alpha=0.92, zorder=3)
    # 顶部连接线
    run2 = None
    tops = []
    for (lab, v, kind), b, h in zip(steps, bottoms, heights):
        tops.append(v if kind in ("start", "end") else (b + h if v >= 0 else b))
    for i in range(len(steps) - 1):
        ax.plot([i + 0.29, i + 1 - 0.29], [tops[i], tops[i]],
                color=PALETTE["muted"], lw=1.0, ls=(0, (2, 2)), zorder=2)
    # 数值标签
    fmt = spec.get("value_fmt", "{:+.2f}")
    span = max(tops) - min(bottoms)
    pad = span * 0.015
    for i, (lab, v, kind), in enumerate(steps):
        if kind in ("start", "end"):
            tfmt = spec.get("total_fmt") or ("{:,.0f}" if abs(v) >= 100 else "{:.2f}")
            ax.text(i, tops[i] + pad, tfmt.format(v),
                    ha="center", va="bottom", fontsize=12, fontweight=700, color=color(spec.get("total_color", "blue")))
        elif v >= 0:
            ax.text(i, tops[i] + pad, fmt.format(v),
                    ha="center", va="bottom", fontsize=11.5, fontweight=700, color=color("up"))
        else:
            # 负增量标签放柱体下沿之外，避免深色字压在深绿柱上（1104 修）
            ax.text(i, bottoms[i] - pad, fmt.format(v),
                    ha="center", va="top", fontsize=11.5, fontweight=700, color=color("down"))
    ax.set_xticks(xs)
    ax.set_xticklabels([s0[0] for s0 in steps], fontsize=spec.get("xtick_size", 10))
    ax.tick_params(axis="x", length=0)
    style_axes(ax, spec["title"], spec.get("y_label"))
    if spec.get("y_floor") is not None:
        ax.set_ylim(spec["y_floor"], None)
    draw_ref_lines(ax, spec.get("ref_lines"))
    draw_annotations(ax, spec.get("annotations"), "numeric", xs)


def render_bar_grouped(ax, spec, x_type):
    """分组柱：多序列并排对比（同业单季对比 / 渠道对比 / 本期 vs 同期）。
    x=类目数组，series=[{name, values, color, alpha}]；value_fmt 可选（标在柱顶）。"""
    x = spec["x"]
    series = spec["series"]
    n = len(series)
    total_w = spec.get("group_width", 0.78)
    w = total_w / n
    fmt = spec.get("value_fmt")
    extremes = []
    for i, sr in enumerate(series):
        off = -total_w / 2 + w / 2 + i * w
        pos = [xi + off for xi in range(len(x))]
        vals = sr["values"]
        cols = sr.get("color", "blue")
        if cols == "auto":
            cols = _auto_colors(vals)
            colors = [color(c) for c in cols]
        else:
            colors = [color(cols)] * len(vals)
        ax.bar(pos, vals, width=w * 0.92, color=colors,
               alpha=sr.get("alpha", 1.0), label=sr.get("name"), zorder=3)
        extremes.extend([v for v in vals if v is not None])
        if fmt:
            for xi, v, c in zip(pos, vals, colors):
                if v is None:
                    continue
                ax.annotate(fmt.format(v), xy=(xi, v), xytext=(0, 6 if v >= 0 else -6),
                            textcoords="offset points", ha="center",
                            va="bottom" if v >= 0 else "top",
                            fontsize=spec.get("value_size", 10.5), fontweight=700, color=c)
    ax.set_xticks(range(len(x)))
    ax.set_xticklabels(x, fontsize=spec.get("xtick_size", 12))
    # 左右留白：避免首/末组柱顶数值标签被坐标轴裁掉（1104 修）
    ax.margins(x=spec.get("x_margin", 0.06))
    vals_all = [v for sr in series for v in sr["values"] if v is not None]
    if vals_all and min(vals_all) < 0 < max(vals_all):
        ax.axhline(0, color=PALETTE["ink"], lw=0.8, zorder=4)
    style_axes(ax, spec["title"], spec.get("y_label"))
    if spec.get("y_margin"):
        ax.margins(y=spec["y_margin"])
    draw_ref_lines(ax, spec.get("ref_lines"))
    if spec.get("legend", True) and any(sr.get("name") for sr in series):
        ax.legend(frameon=False, fontsize=spec.get("legend_size", 11.5),
                  loc=spec.get("legend_loc", "upper right"), ncol=spec.get("legend_ncol", 1))


RENDERERS = {
    "bar": lambda ax, spec, xt: render_bar(ax, spec, xt),
    "bar_grouped": lambda ax, spec, xt: render_bar_grouped(ax, spec, xt),
    "hbar": lambda ax, spec, xt: render_hbar(ax, spec, xt),
    "waterfall": lambda ax, spec, xt: render_waterfall(ax, spec, xt),
    "line": lambda ax, spec, xt: render_line(ax, spec, xt),
    "fill": lambda ax, spec, xt: render_line(ax, spec, xt, fill=True),
    "pe": lambda ax, spec, xt: render_pe(ax, spec, xt),
}


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    spec_path = Path(sys.argv[1]).expanduser().resolve()
    raw = spec_path.read_text(encoding="utf-8")
    # 字体回退链含 U+2212（数学减号）时 matplotlib 会出豆腐块，统一降级为 ASCII 连字符
    raw = raw.replace("\u2212", "-").replace("\u2011", "-")
    cfg = json.loads(raw)

    out_dir = None
    if "--out" in sys.argv:
        out_dir = Path(sys.argv[sys.argv.index("--out") + 1]).expanduser().resolve()
    elif cfg.get("output_dir"):
        out_dir = Path(cfg["output_dir"]).expanduser().resolve()
    else:
        out_dir = spec_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    figsize = tuple(cfg.get("figsize", (8.6, 3.9)))
    dpi = cfg.get("dpi", 170)
    made = []
    for spec in cfg["charts"]:
        kind = spec["kind"]
        size = tuple(spec.get("figsize", figsize))
        if kind == "panels":
            panels = spec["panels"]
            ratios = spec.get("width_ratios") or [1] * len(panels)
            fig, axs = plt.subplots(1, len(panels), figsize=size, dpi=dpi,
                                    gridspec_kw={"width_ratios": ratios})
            if len(panels) == 1:
                axs = [axs]
            for ax, pspec in zip(axs, panels):
                k = pspec["kind"]
                if k not in RENDERERS:
                    raise SystemExit(f"未知子图型：{k}（支持 {list(RENDERERS)}）")
                RENDERERS[k](ax, pspec, pspec.get("x_type", "category"))
            has_note = bool(spec.get("note"))
            bottom = 0.10 if has_note else 0.0
            if spec.get("suptitle"):
                fig.suptitle(spec["suptitle"], fontsize=spec.get("suptitle_size", 14.5),
                             fontweight=650, color=PALETTE["ink"], y=0.975)
                bottom = max(bottom, 0.09)
            fig.tight_layout(rect=[0, bottom, 1, 0.94 if spec.get("suptitle") else 1])
        else:
            if kind not in RENDERERS:
                raise SystemExit(f"未知图型：{kind}（支持 {list(RENDERERS)} + panels）")
            fig, ax = plt.subplots(figsize=size, dpi=dpi)
            RENDERERS[kind](ax, spec, spec.get("x_type", "category"))
            if spec.get("ylim"):  # 通用纵轴区间（如顶部数据点贴边时手工留白）
                ax.set_ylim(*spec["ylim"])
            fig.tight_layout(rect=[0, 0.10 if spec.get("note") else 0, 1, 1])
        if spec.get("note"):
            fig.text(0.5, 0.015, spec["note"], ha="center", fontsize=spec.get("note_size", 10.5),
                     color=PALETTE["muted"])
        target = out_dir / spec["file"]
        fig.savefig(target, facecolor="white")
        plt.close(fig)
        made.append(target.name)
    print(f"渲染完成 {len(made)} 张 → {out_dir}")
    for name in made:
        print("  ", name)


if __name__ == "__main__":
    main()
