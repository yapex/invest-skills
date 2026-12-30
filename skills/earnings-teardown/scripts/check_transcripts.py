#!/usr/bin/env python3
"""电话会转写覆盖清单：扫 transcripts/{公司}/ 下 *_transcript*.md，列期间/层级/字符数/Q&A。

用法：
    python3 check_transcripts.py                       # 全量清单，退出码恒 0
    python3 check_transcripts.py --company 00700        # 单家公司（接受 hk00700 / 00700）
    python3 check_transcripts.py --json                 # 机读格式
    python3 check_transcripts.py --company 00700 --require 2025Q2,2025Q3,2025Q4
                                                            # 缺期 → stderr 报缺失期 + 退出码 1
    python3 check_transcripts.py --transcripts-dir <转写根>

转写根目录不写死：`--transcripts-dir` 优先，缺省依次读环境变量 `TRANSCRIPTS_DIR`、`IR_MATERIALS`
（本地与云端同一开关；`IR_MATERIALS` 命中嵌套布局 `<root>/<company>/transcripts/`）；两者都没给 → 报错退出（exit 2）。

统计口径：
- 目录布局：<root>/<company>/*.md 与 ir-materials 嵌套 <root>/<company>/transcripts/*.md 都支持；
  --transcripts-dir 也可直接指到 <company> 或 <company>/transcripts。只扫 *_transcript*.md。
- 字符数 = len(读入全文)，不是字节数。
- 期间从文件名解析 YYYYQn / YYYYHn / YYYYFY（大小写均可），输出统一大写；解析不出的文件进「格式不合规」区。
- 头部字段取标题行之后、到首个空行为止的前 6 行（≤6），检查 来源 / URL / 拉取日 / 层级 四项；
  缺「层级」标 L?，缺任一项进「头部不合规」区。

--require 语义：给了 --company 就只查那家公司；不给则对每个公司目录分别查（缺哪家报哪家）。
"""
import argparse
import importlib.util
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

# 以脚本方式直接运行与被 pytest 导入都要能找到同目录的 _transcript_util
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

# 兼容旧调用方：这些名字原先定义在本模块，现统一由 _transcript_util 提供并在此 re-export
from _transcript_util import (  # noqa: E402,F401
    BODY_TRANSCRIPT_START_RE,
    HEADER_FIELDS,
    HEADER_MAX_LINES,
    LEVEL_RE,
    detect_error_page,
    header_block,
    norm_period,
    parse_header,
)

DEFAULT_DIR_ENV = "TRANSCRIPTS_DIR"   # 转写根目录的配置开关（本地 / 云端同一口径）
IR_MATERIALS_ENV = "IR_MATERIALS"     # 备用开关：原料归档根（支持 <root>/<company>/transcripts/ 嵌套布局）
TRANSCRIPTS_SUBDIR = "transcripts"  # ir-materials 嵌套布局：<root>/<company>/transcripts/*.md
QA_RE = re.compile(r"Q&A|Question|问答", re.I)
_BODY_NAV_LINE_RE = re.compile(
    r"(?:oops,\s*something\s+went\s+wrong|trending\s+tickers|finance\.yahoo\.com|^\s*\*\s*\[[^\]]+\]\(https?://)",
    re.I,
)
_EN_Q_MAP = {"first": "1", "second": "2", "third": "3", "fourth": "4"}
_CN_Q_MAP = {"一": "1", "二": "2", "三": "3", "四": "4", "1": "1", "2": "2", "3": "3", "4": "4"}


def _detect_body_period(text):
    """从转写正文（跳过顶部元数据头）识别实际财报期次，返回 YYYYQn / YYYYHn / YYYYFY 或 None。"""
    lines = text.splitlines()
    # Skip top metadata header (# header + 来源/URL/拉取日/层级) up to first blank line
    body_start = 0
    for idx, ln in enumerate(lines[:10]):
        if idx > 0 and not ln.strip():
            body_start = idx + 1
            break
    body_lines = lines[body_start:]
    title_lines = [ln for ln in body_lines[:15] if ln.strip().lower().startswith("title:")]
    hay = "\n".join(title_lines) + "\n" + "\n".join(body_lines)[:6000]
    for pat, fmt in (
        (r"\b(?:FY)?(20\d{2})\s*[-_/]?\s*Q([1-4])\b", lambda m: f"{m.group(1)}Q{m.group(2)}"),
        (r"\bQ([1-4])\s*[-_,/]?\s*(?:FY)?(20\d{2})\b", lambda m: f"{m.group(2)}Q{m.group(1)}"),
        (r"\b([1-4])Q(20\d{2}|\d{2})\b", lambda m: f"{m.group(2) if len(m.group(2)) == 4 else '20' + m.group(2)}Q{m.group(1)}"),
        (r"\b(first|second|third|fourth)\s+quarter\s+(?:of\s+)?(?:fiscal\s+)?(?:FY)?(20\d{2})\b", lambda m: f"{m.group(2)}Q{_EN_Q_MAP[m.group(1).lower()]}"),
        (r"(20\d{2})\s*年\s*第?([一二三四1-4])\s*季", lambda m: f"{m.group(1)}Q{_CN_Q_MAP[m.group(2)]}"),
        (r"(20\d{2})\s*年\s*(?:半年度|中期)", lambda m: f"{m.group(1)}H1"),
        (r"\b(20\d{2})\s*[-_/]?\s*H([12])\b", lambda m: f"{m.group(1)}H{m.group(2)}"),
        (r"\bH([12])\s*[-_/,]?\s*(?:FY)?\s*(20\d{2})\b", lambda m: f"{m.group(2)}H{m.group(1)}"),
        (r"(20\d{2})\s*年度", lambda m: f"{m.group(1)}FY"),
        (r"\b(?:FY|Full\s+Year)\s*(20\d{2})\b", lambda m: f"{m.group(1)}FY"),
    ):
        m = re.search(pat, hay, re.I)
        if m:
            return fmt(m)
    return None


def _count_leading_nav_noise(text):
    """统计正文开头（Prepared Remarks 之前）的网页导航噪声行数。"""
    lines = text.splitlines()
    body_start = 0
    for idx, ln in enumerate(lines[:10]):
        if idx > 0 and not ln.strip():
            body_start = idx + 1
            break
    body = lines[body_start:]
    start_idx = None
    for idx, ln in enumerate(body):
        if BODY_TRANSCRIPT_START_RE.search(ln):
            start_idx = idx
            break
    if start_idx is None or start_idx == 0:
        return 0
    prefix = body[:start_idx]
    noise_hits = sum(1 for ln in prefix if _BODY_NAV_LINE_RE.search(ln))
    if noise_hits >= 2:
        return noise_hits
    return 0


def default_transcripts_dir():
    """转写根目录默认值：TRANSCRIPTS_DIR > IR_MATERIALS；都未配置返回 None（由调用方报错）。"""
    for var in (DEFAULT_DIR_ENV, IR_MATERIALS_ENV):
        raw = os.environ.get(var)
        if raw:
            return Path(raw).expanduser()
    return None


def _company_name(d):
    """公司名：目录叫 transcripts 时取上层（.../materials/transcripts 再取上层）。"""
    if d.name == TRANSCRIPTS_SUBDIR:
        if d.parent.name == "materials" and d.parent.parent.name:
            return d.parent.parent.name
        return d.parent.name
    return d.name


def _has_transcripts(d):
    return d.is_dir() and any(d.glob("*_transcript*.md"))


def company_dirs(root):
    """返回 [(公司名, 转写目录)]。

    兼容三种布局：① 扁平 <root>/<company>/*.md；② ir-materials 嵌套 <root>/<company>/transcripts/*.md；
    ③ root 自身就是公司目录（直接含 *_transcript*.md，或含 transcripts/ 子目录）。只认 *.md 转写文件。
    """
    if not root.is_dir():
        return []
    sub = root / TRANSCRIPTS_SUBDIR
    if _has_transcripts(sub):
        return [(_company_name(root), sub)]
    if _has_transcripts(root):
        return [(_company_name(root), root)]
    units = []
    for p in sorted(root.iterdir()):
        if not p.is_dir() or p.name.startswith("."):
            continue
        psub = p / TRANSCRIPTS_SUBDIR
        if _has_transcripts(psub):
            units.append((p.name, psub))
        elif _has_transcripts(p):
            units.append((p.name, p))
    return units


def resolve_companies(root, company):
    """过滤公司（接受 hk00700 / 00700），返回 [(公司名, 转写目录)]。"""
    units = company_dirs(root)
    if not company:
        return units
    key = company.strip()
    return [(n, d) for n, d in units if n == key or n.endswith(key) or key in n]


def scan(root, company=None):
    """返回 (rows, noncompliant, incomplete)。"""
    rows, noncompliant, incomplete = [], [], []
    for name, cdir in resolve_companies(root, company):
        for f in sorted(cdir.glob("*_transcript*.md")):
            try:
                text = f.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                noncompliant.append({"company": name, "file": f.name, "reason": f"读取失败：{exc}"})
                continue
            period = norm_period(f.name)
            level, missing = parse_header(text)
            qa = bool(QA_RE.search(text))
            chars = len(text)
            body_period = _detect_body_period(text)
            period_mismatch = bool(period and body_period and period != body_period)
            nav_noise_lines = _count_leading_nav_noise(text)
            if period is None:
                noncompliant.append({"company": name, "file": f.name,
                                     "reason": "文件名解析不出 YYYYQn 期间", "chars": chars, "level": level})
            elif (err_reason := detect_error_page(text)):
                noncompliant.append({"company": name, "file": f.name, "period": period,
                                     "reason": f"反爬/错误拦截页（{err_reason}），非有效转写",
                                     "chars": chars, "level": level})
            else:
                rows.append({"company": name, "period": period, "file": f.name,
                             "path": str(f), "level": level, "chars": chars, "has_qa": qa,
                             "missing_fields": missing,
                             "body_period": body_period,
                             "period_mismatch": period_mismatch,
                             "nav_noise_lines": nav_noise_lines})
            if missing:
                incomplete.append({"company": name, "file": f.name, "period": period,
                                   "missing": missing})
    rows.sort(key=lambda r: (r["company"], r["period"], r["file"]))
    return rows, noncompliant, incomplete


def check_require(rows, companies, required):
    """返回 {(company, period)} 缺失集合；不给 company 时对每个目录分别查。"""
    have = {(r["company"], r["period"]) for r in rows}
    missing = set()
    targets = [name for name, _ in companies] or sorted({r["company"] for r in rows})
    for comp in targets:
        for p in required:
            if (comp, p) not in have:
                missing.add((comp, p))
    return missing


def _load_run_logger():
    try:
        import market_specs  # noqa: E402
        rl_path = market_specs.shared_scripts_dir() / "run_logger.py"
    except Exception:
        return None
    if not rl_path.is_file():
        return None
    alias = "invest_shared_run_logger"
    if alias in sys.modules:
        return sys.modules[alias]
    try:
        spec = importlib.util.spec_from_file_location(alias, rl_path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[alias] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def _emit_transcripts_event(*, root, company, rows, noncompliant, incomplete, hygiene_warns, missing, duration_ms):
    rl = _load_run_logger()
    if rl is None:
        return
    logger = rl.RunLogger(layer="gate", component="earnings-teardown.check_transcripts", symbol=str(company or ""))
    if not logger.enabled:
        return
    if missing:
        level, status, rc = "ERROR", "fail", "GATE_FAIL"
    elif any("付费墙" in str(n.get("reason") or "") for n in noncompliant):
        level, status, rc = "WARN", "warn", "PAYWALL_STUB"
    elif any(("Cloudflare" in str(n.get("reason") or "") or "403" in str(n.get("reason") or "")) for n in noncompliant):
        level, status, rc = "WARN", "warn", "HTTP_403_CLOUDFLARE"
    elif any(r.get("nav_noise_lines", 0) >= 20 for r in hygiene_warns):
        level, status, rc = "WARN", "warn", "NAV_NOISE_HIGH"
    elif noncompliant or incomplete or hygiene_warns:
        level, status, rc = "WARN", "warn", "GATE_WARN"
    else:
        level, status, rc = "INFO", "ok", ""
    logger.emit(
        "gate.transcripts",
        level=level,
        status=status,
        reason_code=rc,
        duration_ms=duration_ms,
        metrics={
            "valid_count": len(rows),
            "noncompliant_count": len(noncompliant),
            "incomplete_count": len(incomplete),
            "missing_count": len(missing),
            "hygiene_warn_count": len(hygiene_warns),
        },
        detail={
            "transcripts_dir": str(root),
            "noncompliant": [f"{n['company']}/{n['file']}" for n in noncompliant[:10]],
            "missing": [f"{c}/{p}" for c, p in sorted(missing)[:10]],
        },
    )


def main():
    t0 = time.monotonic()
    ap = argparse.ArgumentParser(description="电话会转写覆盖清单（期间/层级/字符数/Q&A）")
    ap.add_argument("--transcripts-dir", default=None,
                    help=f"转写根目录（缺省读环境变量 {DEFAULT_DIR_ENV}，再退 {IR_MATERIALS_ENV}）")
    ap.add_argument("--company", help="只查一家公司（接受 hk00700 / 00700）")
    ap.add_argument("--json", action="store_true", help="输出机读 JSON")
    ap.add_argument("--require", help="逗号分隔的期间，如 2025Q2,2025Q3；缺 → 退出码 1")
    a = ap.parse_args()

    if a.transcripts_dir is None:
        default_dir = default_transcripts_dir()
        if default_dir is None:
            ap.error(f"缺转写根目录：传 --transcripts-dir 或设环境变量 {DEFAULT_DIR_ENV} / {IR_MATERIALS_ENV}"
                     "（本地与云端同一开关）")
        a.transcripts_dir = str(default_dir)

    root = Path(a.transcripts_dir).expanduser()
    if not root.is_dir():
        print(f"错误：转写根目录不存在：{root}", file=sys.stderr)
        sys.exit(2)

    required = []
    if a.require:
        for item in [x.strip() for x in a.require.split(",") if x.strip()]:
            p = norm_period(item)
            if p is None:
                print(f"错误：--require 期间格式不合规：{item}（要 YYYYQn / YYYYHn / YYYYFY，如 2025Q2、2026H1、2025FY）", file=sys.stderr)
                sys.exit(2)
            required.append(p)

    companies = resolve_companies(root, a.company)
    if a.company and not companies:
        print(f"错误：--company {a.company} 在 {root} 下找不到对应目录", file=sys.stderr)
        sys.exit(2)

    rows, noncompliant, incomplete = scan(root, a.company)
    missing = check_require(rows, companies, required) if required else set()
    hygiene_warns = [r for r in rows if r.get("period_mismatch") or r.get("nav_noise_lines", 0) >= 20]

    if a.json:
        print(json.dumps({
            "transcripts_dir": str(root),
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "company_filter": a.company,
            "rows": rows,
            "noncompliant": noncompliant,
            "incomplete_headers": incomplete,
            "require": required,
            "missing": [{"company": c, "period": p} for c, p in sorted(missing)],
            "exit": 1 if missing else 0,
        }, ensure_ascii=False, indent=2))
    else:
        print(f"# 电话会转写覆盖清单  root={root}  " + (f"company={a.company}  " if a.company else "company=ALL"))
        print("公司代码 | 期间 | 文件名 | 层级 | 字符数 | Q&A")
        print("---|---|---|---|---|---")
        for r in rows:
            print(f"{r['company']} | {r['period']} | {r['file']} | {r['level']} | {r['chars']} | {'Y' if r['has_qa'] else 'N'}")
        print(f"\n合计 {len(rows)} 份转写，覆盖 {len({r['company'] for r in rows})} 家公司"
              f"（字符数按 len(read()) 计，非字节数）")

        if noncompliant:
            print("\n## 不合规 / 无效转写（解析失败或反爬拦截页，未计入上表）")
            for n in noncompliant:
                print(f"- {n['company']}/{n['file']}：{n['reason']}")
        if incomplete:
            print("\n## 头部不合规（缺 来源/URL/拉取日/层级 之一，层级标 L?）")
            for n in incomplete:
                print(f"- {n['company']}/{n['file']}（期间 {n['period']}）：缺 {'、'.join(n['missing'])}")
        if hygiene_warns:
            print("\n## 期次错配 / 网页噪声告警")
            for r in hygiene_warns:
                msgs = []
                if r.get("period_mismatch"):
                    msgs.append(f"文件名 {r['period']} vs 正文识别 {r['body_period']}")
                if r.get("nav_noise_lines", 0) >= 20:
                    msgs.append(f"前导导航噪声 {r['nav_noise_lines']} 行")
                print(f"- {r['company']}/{r['file']}：{'；'.join(msgs)}")
        if required:
            print(f"\n## --require 检查：{', '.join(required)}")
            if missing:
                for comp, p in sorted(missing):
                    print(f"- 缺：{comp} {p}")
            else:
                print("- 全部齐全")

    _emit_transcripts_event(
        root=root,
        company=a.company,
        rows=rows,
        noncompliant=noncompliant,
        incomplete=incomplete,
        hygiene_warns=hygiene_warns,
        missing=missing,
        duration_ms=(time.monotonic() - t0) * 1000.0,
    )
    if missing:
        for comp, p in sorted(missing):
            print(f"缺失期间：{comp} {p}", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
