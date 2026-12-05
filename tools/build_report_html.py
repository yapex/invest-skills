#!/usr/bin/env python3
"""拆解报告出图 → 渲染 HTML → 改名 → 图片内嵌，一条命令跑完。

为什么要有这个脚本：md2html 的产物是「HTML + 同目录 PNG」，飞书只发 HTML 时
图片不跟随，收件端全是裂图；另外 md2html 必须从仓库根目录运行，换个 cwd 会
静默产出 0 张图（不报错）。这两点靠人记必漏，所以固化成脚本，并在末尾断言。

用法（统一 uv run；环境无 uv 时可直接 `python3`，脚本只走 subprocess）：
    python tools/build_report_html.py \
        --md <INVEST_TMP>/scratch/googl_2026Q3_拆解.md \
        --charts <charts.json 路径> \
        --md2html <md2html.py 路径> \
        --out-dir <INVEST_TMP>/us-q3-2026-earnings/谷歌Q3 \
        --name 谷歌_2026Q3财报拆解.html \
        --title "谷歌/Alphabet（GOOGL）2026 Q3 财报拆解"

依赖定位（不写死外部仓库路径）：
- `--md2html` 优先，缺省读环境变量 `MD2HTML_SCRIPT`；均未提供时报错退出。
- `--render-charts` 优先，缺省读环境变量 `RENDER_CHARTS_SCRIPT`；再缺省回落同仓 `skills/3r-framework/templates/charts/render_charts.py`。
不给 --charts 则跳过出图（报告本身无图时用）。
断言：外链 <img src="*.png"> 残留必须为 0；内嵌张数必须等于 md 里的图片引用数。
图数期望值取自 md，不取自渲染后 HTML——渲染静默丢图时 HTML 里数不出期望值，
期望值为 0 只会让断言空转，这正是本脚本要拦的事故。
"""
import argparse
import base64
import html as html_mod
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RENDER_CHARTS = REPO_ROOT / "skills" / "3r-framework" / "templates" / "charts" / "render_charts.py"


def resolve_md2html(cli_path=None):
    """解析 md2html 脚本路径：--md2html 优先 > 环境变量 MD2HTML_SCRIPT；缺省报错，不写死外部仓库。"""
    raw = (cli_path or os.environ.get("MD2HTML_SCRIPT") or "").strip()
    if not raw:
        sys.exit(
            "ERROR 未指定 md2html 脚本路径：请传 --md2html <path> 或设置环境变量 MD2HTML_SCRIPT。"
        )
    p = Path(raw).expanduser().resolve()
    if not p.is_file():
        sys.exit(f"ERROR 找不到 md2html 脚本：{p}")
    return p


def resolve_render_charts(cli_path=None):
    """解析出图脚本路径：--render-charts 优先 > 环境变量 RENDER_CHARTS_SCRIPT > 同仓缺省。"""
    raw = (cli_path or os.environ.get("RENDER_CHARTS_SCRIPT") or "").strip()
    p = Path(raw).expanduser().resolve() if raw else DEFAULT_RENDER_CHARTS
    if not p.is_file():
        sys.exit(
            f"ERROR 找不到出图脚本：{p}\n"
            "请通过 --render-charts 或环境变量 RENDER_CHARTS_SCRIPT 指定 render_charts.py 路径。"
        )
    return p


def run(cmd, cwd=None):
    env = dict(os.environ)
    # 剥 PYTHONPATH：Hermes 宿主的 python3.14 site-packages 泄漏进环境时，
    # CLT python3.9 出图会误装 3.14 编译版 numpy 而 import 崩（2026-11-09 港交所案）
    env.pop("PYTHONPATH", None)
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, env=env)
    if r.returncode != 0:
        sys.exit(f"FAILED: {' '.join(map(str, cmd))}\n{r.stderr[-800:]}")


def _python_cmd():
    return ["uv", "run", "python"] if shutil.which("uv") else [sys.executable]


def render_charts_cmd(charts_path, out_charts_dir, render_script=None):
    """出图命令：优先 uv run python，无 uv 时回退当前 Python 解释器。"""
    script = Path(render_script) if render_script else resolve_render_charts()
    return [*_python_cmd(), str(script),
            str(Path(charts_path).expanduser().resolve()),
            "--out", str(out_charts_dir)]


def check_duplicate_images(md_text, out_dir, md_dir):
    """同名图内容一致性：返回内容不一致的图名列表（只警告，不判失败）。

    md 引用的图由 render_charts 输出到 <out>/charts；历史产物也可能平铺在 out 根目录，
    故先查 out/charts/<name>，不存在再回退 out/<name>。对照 md 同目录 charts/<name>。
    """
    out, md_dir = Path(out_dir), Path(md_dir)
    bad = []
    for name in {Path(m.group(1)).name for m in
                 re.finditer(r"!\[[^\]]*\]\(([^)]+\.png)\)", md_text)}:
        src_png = out / "charts" / name
        if not src_png.is_file():
            src_png = out / name
        cached_png = md_dir / "charts" / name
        if src_png.is_file() and cached_png.is_file() and src_png.read_bytes() != cached_png.read_bytes():
            bad.append(name)
    return sorted(bad)


def verify_images(md_text, html):
    """返回失败原因列表；空列表=通过。图数期望值取自 md，不取自渲染后 HTML。"""
    expected = len(re.findall(r"!\[[^\]]*\]\(([^)]+\.png)\)", md_text))
    embedded = html.count("data:image/png;base64,")
    leftover = len(re.findall(r'src="[^"]+\.png"', html))
    failures = []
    if leftover != 0:
        failures.append(f"外链残留 {leftover} 处：交付到飞书会裂图")
    if expected > 0 and embedded != expected:
        failures.append(f"内嵌数 {embedded} 不等于 md 引用数 {expected}")
    if expected > 0 and embedded == 0:
        failures.append("md 引用了图而 HTML 一张都没内嵌（渲染可能静默丢图，必须回查）")
    # expected == 0 不是失败：合法的 0 图报告
    return failures


def main():
    ap = argparse.ArgumentParser(description="拆解报告出图、HTML 渲染与图片 base64 内嵌（交付层可选工具）")
    ap.add_argument("--md", required=True)
    ap.add_argument("--charts")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--title")
    ap.add_argument("--md2html", help="md2html.py 脚本路径（缺省读环境变量 MD2HTML_SCRIPT）")
    ap.add_argument("--render-charts", help="render_charts.py 路径（缺省读 RENDER_CHARTS_SCRIPT 或同仓 3r-framework 模板脚本）")
    a = ap.parse_args()

    out = Path(a.out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    md = Path(a.md).expanduser().resolve()
    md2html_script = resolve_md2html(a.md2html)

    if a.charts:
        # 出图到 out/charts：md 引用是 charts/<name>.png，md2html --asset-dir 按
        # out/charts/<name>.png 查找；平铺到 out 会全部找不到（静默丢图）
        render_script = resolve_render_charts(a.render_charts)
        run(render_charts_cmd(a.charts, out / "charts", render_script=render_script))

    # cwd 设为仓库根：避免 md2html 相对路径解析异常；
    # --asset-dir 指向产物目录：图由 render_charts 输出到 out/charts，md 却在别处，
    # 不指给 md2html 图源解析不到
    run([*_python_cmd(), str(md2html_script), str(md), "--out", str(out), "--theme", "auto",
         "--asset-dir", str(out)],
        cwd=str(REPO_ROOT))

    src = out / (md.stem + ".html")
    html = src.read_text(encoding="utf-8")
    if a.title:
        escaped_title = html_mod.escape(a.title)
        html = re.sub(r"<title>.*?</title>", lambda _: f"<title>{escaped_title}</title>", html, count=1, flags=re.S)

    md_text = md.read_text(encoding="utf-8")
    expected = len(re.findall(r"!\[[^\]]*\]\(([^)]+\.png)\)", md_text))

    # 同名图内容一致性：只警告不退出（11-04 历史产物存在 hash 副本，不能据此判失败）
    # 注意：a 是 argparse namespace，不可在此覆盖（历史 bug：a 被 Path 遮蔽后
    # a.name 变成 PNG 文件名，HTML 写进 .png 且真 HTML 被删）
    for name in check_duplicate_images(md_text, out, md.parent):
        print(f"WARN: 同名图内容不一致 {name}")

    out_resolved = out.resolve()

    def repl(m):
        raw_src = m.group(1).strip()
        if raw_src.startswith(("http://", "https://", "data:")) or Path(raw_src).is_absolute():
            return m.group(0)
        fp = (out_resolved / raw_src).resolve()
        if out_resolved not in fp.parents or not fp.is_file():
            return m.group(0)
        b64 = base64.b64encode(fp.read_bytes()).decode()
        return f'src="data:image/png;base64,{b64}"'

    html = re.sub(r'src="([^"]+\.png)"', repl, html)
    embedded = html.count("data:image/png;base64,")
    leftover = len(re.findall(r'src="[^"]+\.png"', html))

    dst = out / a.name
    dst.write_text(html, encoding="utf-8")
    if src.resolve() != dst.resolve():
        src.unlink()

    print(f"{dst} | md 引用 {expected} 张 | 内嵌 {embedded} 张 | 外链残留 {leftover} | {len(html)/1024:.0f}KB")
    failures = verify_images(md_text, html)
    if failures:
        for f in failures:
            print(f)
        sys.exit(1)


if __name__ == "__main__":
    main()
