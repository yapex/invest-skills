#!/usr/bin/env python3
"""报告 lint CLI 驱动与通用 Markdown 解析工具（纯标准库，Python 3.10 兼容）。

供各业务 skill 的 `scripts/lint_report.py` 与 `scripts/report_assertions.py` 复用：
- `load_assertions_module`：按路径以独立别名加载同目录断言模块，避免跨 skill 同名冲突
- `format_lint_results`：统一输出格式化（PASS 只打编号，FAIL/SKIP/WARN 展开说明，--json）
- `run_lint_cli`：统一 CLI 驱动（支持 `--mode cloud|local`、`--html` 与 `--charts`/`--skip-fieldwork` 参数）
- `check_w1_abbreviations`：共用的 MD/HTML 英文缩写与内部编号首现释义扫描告警（`W1` / `W1-HTML`）
- `scan_ste_violations` / `check_w2_ste`：共用的 MD/HTML 中文 STE 100% 简洁主动表达扫描告警（`W2` / `W2-HTML`）
- Markdown 解析工具：`HEADING_RE`、`SEP_ROW_RE`、`PYSCRIPT_RE`、`strip_parens`、
  `find_heading_section`、`count_table_data_rows`
"""
import argparse
import importlib.util
import json
import re
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_SCRIPT_DIR = Path(__file__).resolve().parent

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
SEP_ROW_RE = re.compile(r"^\s*\|[\s:|\-]+\|\s*$")
PYSCRIPT_RE = re.compile(r"[A-Za-z0-9_./\-]*[A-Za-z0-9_]\.py\b")


def strip_parens(s: str) -> str:
    """移除中文与英文圆括号及其内容（用于剔除正文括注后再扫描币种/禁词）。"""
    return re.sub(r"（[^）]*）|\([^)]*\)", "", s)


def iter_non_fenced_lines(lines):
    """遍历不在 Markdown 围栏代码块（``` / ~~~）内的 (0-based 索引, 原行)。"""
    fence_char: Optional[str] = None
    fence_len = 0
    for i, raw in enumerate(lines):
        stripped = raw.lstrip()
        fm = _FENCE_RE.match(stripped)
        if fm:
            tok = fm.group(1)
            if fence_char is None:
                fence_char = tok[0]
                fence_len = len(tok)
            elif tok[0] == fence_char and len(tok) >= fence_len and not stripped[len(tok):].strip():
                fence_char = None
                fence_len = 0
            continue
        if fence_char is None:
            yield i, raw


def find_heading_section(lines, title_re) -> Tuple[int, int]:
    """定位首个非代码块标题匹配 title_re 的节，返回 (start_idx, end_idx)；找不到返回 (-1, -1)。

    节边界为下一个非代码块的同级或更高级标题（例如 ## 节到下一个 ## 或 # 为止）。
    """
    non_fenced = list(iter_non_fenced_lines(lines))
    for pos, (i, line) in enumerate(non_fenced):
        m = HEADING_RE.match(line)
        if not m:
            continue
        level = len(m.group(1))
        if title_re.search(m.group(2)):
            end_idx = len(lines)
            for j, nxt_line in non_fenced[pos + 1 :]:
                nm = HEADING_RE.match(nxt_line)
                if nm and len(nm.group(1)) <= level:
                    end_idx = j
                    break
            return i, end_idx
    return -1, -1


def count_table_data_rows(sec_lines) -> int:
    """数 markdown 表格数据行：跳过表头行及其后的 |---| 分隔行，其余以 | 开头的行计数。"""
    rows = 0
    i, n = 0, len(sec_lines)
    while i < n:
        line = sec_lines[i]
        if line.lstrip().startswith("|"):
            nxt = sec_lines[i + 1] if i + 1 < n else ""
            if SEP_ROW_RE.match(nxt):  # 表头 + 分隔行，成对跳过
                i += 2
                continue
            if SEP_ROW_RE.match(line):  # 孤立分隔行（无表头）
                i += 1
                continue
            rows += 1
        i += 1
    return rows


def _load_shared_locator():
    if "shared_locator" in sys.modules:
        return sys.modules["shared_locator"]
    spec = importlib.util.spec_from_file_location("shared_locator", _SCRIPT_DIR / "shared_locator.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 shared_locator：{_SCRIPT_DIR / 'shared_locator.py'}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared_locator"] = mod
    spec.loader.exec_module(mod)
    return mod


def load_assertions_module(assertions_path, alias: str):
    """按文件路径以独立模块名加载断言模块，委托 shared_locator 避免跨 skill 同名冲突。"""
    path = Path(assertions_path)
    if not path.is_file():
        raise ImportError(f"无法加载断言模块：{path}")
    return _load_shared_locator().load_local_module(path, alias)


def format_lint_results(results, as_json: bool = False) -> Tuple[str, int]:
    """将 [(code, status, desc), ...] 格式化为 (输出文本, 退出码)。"""
    npass = sum(1 for _, st, _ in results if st == "PASS")
    nfail = sum(1 for _, st, _ in results if st == "FAIL")
    nskip = sum(1 for _, st, _ in results if st == "SKIP")
    nwarn = sum(1 for _, st, _ in results if st == "WARN")
    code = 1 if nfail else 0

    if as_json:
        text = json.dumps(
            [{"code": c, "status": st, "desc": d} for c, st, d in results],
            ensure_ascii=False,
            indent=2,
        )
        return text, code

    lines = [f"{st}  {c} {d}" if st != "PASS" else f"{st}  {c}" for c, st, d in results]
    tail = f"LINT: PASS={npass} FAIL={nfail} SKIP={nskip}"
    if nwarn:
        tail += f" WARN={nwarn}"
    lines.append(tail + f" exit={code}")
    return "\n".join(lines), code


def _load_run_logger():
    rl_path = _SCRIPT_DIR / "run_logger.py"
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


def emit_lint_event(
    results,
    *,
    skill_name: str,
    component: Optional[str] = None,
    md_path: str = "",
    html_path: str = "",
    mode: str = "",
    duration_ms: Optional[float] = None,
) -> None:
    """Emit structured gate.result event when INVEST_LOG_FILE/INVEST_LOG_DIR is enabled (zero-I/O otherwise)."""
    rl = _load_run_logger()
    if rl is None:
        return
    logger = rl.RunLogger(layer="gate", component=component or f"{skill_name}.lint")
    if not logger.enabled:
        return
    pass_count = sum(1 for _, st, _ in results if st == "PASS")
    warn_codes = [str(c) for c, st, _ in results if st == "WARN"]
    fail_codes = [str(c) for c, st, _ in results if st == "FAIL"]
    skip_count = sum(1 for _, st, _ in results if st == "SKIP")
    if fail_codes:
        level, status, rc = "ERROR", "fail", "GATE_FAIL"
    elif warn_codes:
        level, status, rc = "WARN", "warn", "GATE_WARN"
    else:
        level, status, rc = "INFO", "ok", ""
    logger.emit(
        "gate.result",
        level=level,
        status=status,
        reason_code=rc,
        duration_ms=duration_ms,
        metrics={
            "pass_count": pass_count,
            "fail_count": len(fail_codes),
            "warn_count": len(warn_codes),
            "skip_count": skip_count,
        },
        detail={
            "skill": skill_name,
            "mode": mode,
            "md": str(md_path or ""),
            "html": str(html_path or ""),
            "failed_codes": fail_codes,
            "warn_codes": warn_codes,
        },
    )


def run_lint_cli(
    check_fn,
    description: str,
    *,
    with_mode: bool = True,
    with_charts: bool = False,
    with_html: bool = False,
    with_ste: bool = False,
    md_help: str = "待 lint 的报告 md",
    mode_help: str = "验收模式：cloud（默认，云端手算台账正证据制且禁 *.py）或 local（本机脚本留痕）",
    html_help: str = "可选：待检查英文缩写/内部编号首现释义的 HTML 文件（可单独使用或与 --md 同用）",
    json_help: str = "输出 JSON 结果数组（code / status / desc）",
    argv=None,
) -> int:
    """统一报告 lint CLI 入口，返回退出码（0 / 1；参数不足退出 2）。"""
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument("--md", required=not with_html, default=None, help=md_help)
    if with_html:
        ap.add_argument("--html", default=None, help=html_help)
    if with_mode:
        ap.add_argument(
            "--mode",
            choices=("cloud", "local"),
            default="cloud",
            help=mode_help,
        )
    if with_charts:
        ap.add_argument("--charts", help="配图评审清单路径（缺省时在 md 同目录 glob CHARTS-*.md）")
        ap.add_argument("--skip-fieldwork", action="store_true", help="F1-F3 一律 SKIP")
    ap.add_argument("--json", action="store_true", help=json_help)
    args = ap.parse_args(argv)

    if with_html and not args.md and not getattr(args, "html", None):
        ap.error("请至少提供 --md 或 --html 之一")

    t0 = time.monotonic()
    results = []
    if args.md:
        md = Path(args.md).expanduser().resolve()
        md_text = md.read_text(encoding="utf-8")

        if with_charts:
            if args.charts:
                c = Path(args.charts).expanduser()
                charts_exists = c.is_file() and c.stat().st_size > 0
                charts_optional = False
            else:
                charts_exists = any(
                    f.is_file() and f.stat().st_size > 0
                    for f in md.parent.glob("CHARTS-*.md")
                )
                charts_optional = True
            results = list(check_fn(
                md_text,
                charts_exists,
                skip_fieldwork=args.skip_fieldwork,
                md_path=None,
                transcripts_dir=None,
                h8_mode="skip",
                charts_optional=charts_optional,
            ))
        elif with_mode:
            results = list(check_fn(md_text, mode=args.mode))
        else:
            results = list(check_fn(md_text))
        if with_ste and not any(c == "W2" for c, _, _ in results):
            check_w2_ste(
                md_text,
                lambda st, c, d: results.append((c, st, d)),
                is_html=False,
                code="W2",
            )

    if with_html and args.html:
        html_text = Path(args.html).expanduser().resolve().read_text(encoding="utf-8")
        check_w1_abbreviations(
            html_text,
            lambda st, c, d: results.append((c, st, d)),
            is_html=True,
            code="W1-HTML" if args.md else "W1",
        )
        if with_ste:
            check_w2_ste(
                html_text,
                lambda st, c, d: results.append((c, st, d)),
                is_html=True,
                code="W2-HTML" if args.md else "W2",
            )

    elapsed_ms = (time.monotonic() - t0) * 1000.0
    skill_guess = Path(sys.argv[0]).resolve().parent.parent.name if sys.argv else "report"
    emit_lint_event(
        results,
        skill_name=skill_guess,
        md_path=str(args.md or ""),
        html_path=str(getattr(args, "html", "") or ""),
        mode=str(getattr(args, "mode", "") or ""),
        duration_ms=elapsed_ms,
    )
    text, code = format_lint_results(results, as_json=args.json)
    print(text)
    return code


# ─────────────────────── 术语缩写与内部编号首现扫描（MD / HTML） ───────────────────────

TAIL_EXCLUDE_HEADING_RE = re.compile(
    r"(?:资料链接|手算台账|自算留痕|关键证据索引|证据索引|附录|免责声明)"
)
_FENCE_RE = re.compile(r"^(```+|~~~+)")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_URL_RE = re.compile(r"https?://\S+")
_MD_LINK_TARGET_RE = re.compile(r"\]\([^)]*\)")
_FILENAME_RE = re.compile(
    r"[A-Za-z0-9_\-\u4e00-\u9fff]+\.(?:py|md|json|txt|htm|html|pdf|png|jpg|jpeg|svg|csv)\b",
    re.IGNORECASE,
)

ABBR_GLOSS_SPECS: Tuple[Tuple[str, re.Pattern, re.Pattern], ...] = (
    ("DSO", re.compile(r"(?<![A-Za-z0-9])DSO(?![A-Za-z0-9])"), re.compile(r"应收[^。\n|]{0,10}(?:周转|天数|账期)")),
    ("DIO", re.compile(r"(?<![A-Za-z0-9])DIO(?![A-Za-z0-9])"), re.compile(r"存货[^。\n|]{0,10}(?:周转|天数)")),
    ("DPO", re.compile(r"(?<![A-Za-z0-9])DPO(?![A-Za-z0-9])"), re.compile(r"应付[^。\n|]{0,10}(?:周转|天数|账期)")),
    (
        "TTM",
        re.compile(r"(?<![A-Za-z0-9])TTM(?![A-Za-z0-9])"),
        re.compile(r"近\s*[4四]\s*季|近\s*12\s*个?月|滚动\s*(?:一年|四季|4季|12个?月|十二个?月|全年|年化)|过去\s*(?:4|四)\s*季|过去\s*(?:12|十二)\s*个?月"),
    ),
    ("OCF", re.compile(r"(?<![A-Za-z0-9])OCF(?![A-Za-z0-9])"), re.compile(r"经营(?:性|活动)?(?:产生的)?现金流")),
    ("FCF", re.compile(r"(?<![A-Za-z0-9])FCF(?![A-Za-z0-9])"), re.compile(r"自由现金流")),
    ("SBC", re.compile(r"(?<![A-Za-z0-9])SBC(?![A-Za-z0-9])"), re.compile(r"股权激励|股份支付|以股份为基础")),
    ("HTM", re.compile(r"(?<![A-Za-z0-9])HTM(?![A-Za-z0-9])"), re.compile(r"持有至到期")),
    (
        "RevPAR",
        re.compile(r"(?<![A-Za-z0-9])RevPAR(?![A-Za-z0-9])"),
        re.compile(r"每间可供出租客房|单房收益|平均客房收入|每间房收入|平均每间客房"),
    ),
    ("SAMR", re.compile(r"(?<![A-Za-z0-9])SAMR(?![A-Za-z0-9])"), re.compile(r"国家市场监督管理总局|市场监管总局|市监总局")),
    ("EBITDA", re.compile(r"(?<![A-Za-z0-9])EBITDA(?![A-Za-z0-9])"), re.compile(r"(?:息税|税息)折旧摊销前")),
    ("EBIT", re.compile(r"(?<![A-Za-z0-9])EBIT(?![A-Za-z0-9])"), re.compile(r"息税前(?:营业)?利润")),
    ("CapEx", re.compile(r"(?<![A-Za-z0-9])(?:CapEx|CAPEX)(?![A-Za-z0-9])"), re.compile(r"资本开支|资本性支出|购建固定资产")),
    ("OpEx", re.compile(r"(?<![A-Za-z0-9])(?:OpEx|OPEX)(?![A-Za-z0-9])"), re.compile(r"营业费用|运营费用|经营费用")),
    ("SG&A", re.compile(r"(?<![A-Za-z0-9])(?:SG&A|SGA)(?![A-Za-z0-9])"), re.compile(r"销售及?管理|销售与管理|销售及行政|销售[、与和]?一般及行政|销管费用")),
    (
        "Non-GAAP",
        re.compile(r"(?<![A-Za-z0-9\-])(?:Non-GAAP|non-GAAP)(?![A-Za-z0-9])"),
        re.compile(r"非通用会计准则|非公认会计准则|经调整|剔除|剔"),
    ),
    (
        "GAAP",
        re.compile(r"(?<![A-Za-z0-9\-])GAAP(?![A-Za-z0-9])"),
        re.compile(r"通用会计准则|公认会计准则|美国会计准则|法定准则"),
    ),
    (
        "Non-IFRS",
        re.compile(r"(?<![A-Za-z0-9\-])(?:Non-IFRS|non-IFRS)(?![A-Za-z0-9])"),
        re.compile(r"非国际财务报告准则|经调整|剔除|剔"),
    ),
    (
        "IFRS",
        re.compile(r"(?<![A-Za-z0-9\-])IFRS(?![A-Za-z0-9]|\-\d)"),
        re.compile(r"国际财务报告准则|国际会计准则"),
    ),
    ("GMV", re.compile(r"(?<![A-Za-z0-9])GMV(?![A-Za-z0-9])"), re.compile(r"交易总额|商品交易总额|成交总额|总交易额")),
    ("ARPU", re.compile(r"(?<![A-Za-z0-9])ARPU(?![A-Za-z0-9])"), re.compile(r"每用户平均收入|单用户平均收入|户均收入|客单价")),
    ("DAU", re.compile(r"(?<![A-Za-z0-9])DAU(?![A-Za-z0-9])"), re.compile(r"日活|日度?活跃用户")),
    ("MAU", re.compile(r"(?<![A-Za-z0-9])MAU(?![A-Za-z0-9])"), re.compile(r"月活|月度?活跃用户")),
    ("CAGR", re.compile(r"(?<![A-Za-z0-9])CAGR(?![A-Za-z0-9])"), re.compile(r"复合(?:年均?)?增长率|年均复合|年化复合|复合增速")),
    ("YoY", re.compile(r"(?<![A-Za-z0-9])YoY(?![A-Za-z0-9])"), re.compile(r"同比")),
    ("QoQ", re.compile(r"(?<![A-Za-z0-9])QoQ(?![A-Za-z0-9])"), re.compile(r"环比")),
    ("ROIC", re.compile(r"(?<![A-Za-z0-9])ROIC(?![A-Za-z0-9])"), re.compile(r"投入资本回报率|资本回报率")),
    ("WACC", re.compile(r"(?<![A-Za-z0-9])WACC(?![A-Za-z0-9])"), re.compile(r"加权平均资本成本")),
    ("DCF", re.compile(r"(?<![A-Za-z0-9])DCF(?![A-Za-z0-9])"), re.compile(r"现金流折现|自由现金流折现|折现现金流")),
)

INTERNAL_ID_RE = re.compile(r"(?<![A-Za-z0-9/._\-])(?:([A-Z]{2,4})-(\d{2,4})|(R0\d{2}))(?![A-Za-z0-9\-])")
EXEMPT_ID_PREFIXES = frozenset({
    "FY", "ASC", "IAS", "CAS", "IFRS", "HKAS", "HKFRS", "US", "CN", "HK",
    "ISO", "GB", "COVID", "SARS", "FORM", "SEC", "ITEM", "NOTE",
})
INTERNAL_ID_EXPLAIN_RE = re.compile(r"台账|跟踪编号|追踪编号|内部编号|跟踪项|追踪项")


class _VisibleTextExtractor(HTMLParser):
    """提取 HTML 正文可见行及对应源码行号，跳过 head/style/script 及文末资料定位节。"""

    _SKIP_TAGS = frozenset({"head", "style", "script", "noscript", "template"})
    _BLOCK_TAGS = frozenset({
        "h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "section",
        "article", "header", "footer", "li", "tr", "br", "hr", "text", "tspan",
    })
    _CELL_TAGS = frozenset({"td", "th"})

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_h2 = False
        self._h2_parts: List[str] = []
        self._in_tail = False
        self._buf: List[str] = []
        self._buf_line: Optional[int] = None
        self.lines: List[Tuple[int, str]] = []

    def _flush(self) -> None:
        if self._buf:
            text = re.sub(r"[ \t\r\n]+", " ", "".join(self._buf).replace("\xa0", " ")).strip()
            if text and self._buf_line is not None and not self._in_tail:
                self.lines.append((self._buf_line, text))
            self._buf = []
            self._buf_line = None

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._flush()
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "h2":
            self._flush()
            self._in_h2 = True
            self._h2_parts = []
            self._in_tail = False
            return
        if t in self._BLOCK_TAGS:
            self._flush()
        elif t in self._CELL_TAGS and self._buf:
            self._buf.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t == "h2":
            h2_text = "".join(self._h2_parts).strip()
            self._in_h2 = False
            self._h2_parts = []
            if TAIL_EXCLUDE_HEADING_RE.search(h2_text):
                self._buf = []
                self._buf_line = None
                self._in_tail = True
                return
            self._flush()
            return
        if t in self._BLOCK_TAGS:
            self._flush()
        elif t in self._CELL_TAGS and self._buf:
            self._buf.append(" | ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_h2:
            self._h2_parts.append(data)
        if self._in_tail:
            return
        if self._buf_line is None:
            stripped = data.lstrip(" \t\r\n\xa0")
            if not stripped:
                return
            lead_newlines = data[: len(data) - len(stripped)].count("\n")
            self._buf_line = self.getpos()[0] + lead_newlines
        self._buf.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


def strip_html_to_text(html_text: str) -> List[Tuple[int, str]]:
    """提取 HTML 可见正文行列表 [(源码行号, 文本), ...]。"""
    parser = _VisibleTextExtractor()
    parser.feed(html_text)
    parser.close()
    return parser.lines


def _iter_markdown_body_lines(md_text: str) -> List[Tuple[int, str]]:
    """遍历 Markdown 正文有效行（保留原行号，跳过注释、围栏代码块及文末资料/免责节）。"""
    cleaned = _HTML_COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), md_text)
    raw_lines = cleaned.splitlines()
    out: List[Tuple[int, str]] = []
    fence: Optional[str] = None
    tail_level: Optional[int] = None

    for idx, line in enumerate(raw_lines, start=1):
        fm = _FENCE_RE.match(line.lstrip())
        if fm:
            marker = fm.group(1)[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            continue
        if fence is not None:
            continue

        hm = HEADING_RE.match(line)
        if hm:
            lvl = len(hm.group(1))
            if tail_level is not None and lvl <= tail_level:
                tail_level = None
            if lvl == 2 and TAIL_EXCLUDE_HEADING_RE.search(hm.group(2)):
                tail_level = lvl
                continue

        if tail_level is not None:
            continue
        out.append((idx, line))
    return out


def _sanitize_for_abbr_scan(line: str) -> str:
    s = _URL_RE.sub(" ", line)
    s = _MD_LINK_TARGET_RE.sub("]()", s)
    s = _FILENAME_RE.sub(" ", s)
    return s


def _clause_around(line: str, start: int, end: int) -> Tuple[str, int, int]:
    """按 。！？；| 切分出命中位置的子句，并返回 (子句文本, 命中的子句内起止)。"""
    left_sep = -1
    for ch in ("。", "！", "？", "；", "|"):
        pos = line.rfind(ch, 0, start)
        if pos > left_sep:
            left_sep = pos
    right_sep = len(line)
    for ch in ("。", "！", "？", "；", "|"):
        pos = line.find(ch, end)
        if pos != -1 and pos < right_sep:
            right_sep = pos
    c_start = left_sep + 1
    return line[c_start:right_sep], start - c_start, end - c_start


def scan_unexplained_abbreviations(
    text: str,
    *,
    is_html: bool = False,
    extra_watchlist: Optional[Tuple[Tuple[str, re.Pattern, re.Pattern], ...]] = None,
) -> List[dict]:
    """扫描 MD 或 HTML 正文中首次出现却未附中文释义的英文缩写与内部编号。"""
    visible_lines = strip_html_to_text(text) if is_html else _iter_markdown_body_lines(text)
    specs = list(ABBR_GLOSS_SPECS) + (list(extra_watchlist) if extra_watchlist else [])
    seen_abbr = set()
    seen_ids = set()
    findings: List[dict] = []

    for lineno, raw_line in visible_lines:
        line = _sanitize_for_abbr_scan(raw_line)
        if not line.strip():
            continue

        for name, tok_re, gloss_re in specs:
            if name in seen_abbr:
                continue
            m = tok_re.search(line)
            if not m:
                continue
            seen_abbr.add(name)
            clause, rel_s, rel_e = _clause_around(line, m.start(), m.end())
            win = clause[max(0, rel_s - 45) : min(len(clause), rel_e + 45)]
            if not gloss_re.search(win):
                findings.append({
                    "token": name,
                    "kind": "abbr",
                    "line": lineno,
                    "snippet": clause.strip()[:80],
                })

        for im in INTERNAL_ID_RE.finditer(line):
            prefix, digits, rcode = im.group(1), im.group(2), im.group(3)
            if prefix is not None:
                if prefix in EXEMPT_ID_PREFIXES:
                    continue
                if len(digits) == 4 and digits[:2] in ("19", "20"):
                    continue
            tok = im.group(0)
            if tok in seen_ids:
                continue
            seen_ids.add(tok)
            clause, rel_s, rel_e = _clause_around(line, im.start(), im.end())
            win = clause[max(0, rel_s - 45) : min(len(clause), rel_e + 45)]
            if not INTERNAL_ID_EXPLAIN_RE.search(win):
                findings.append({
                    "token": tok,
                    "kind": "internal_id",
                    "line": lineno,
                    "snippet": clause.strip()[:80],
                })

    findings.sort(key=lambda item: (item["line"], item["token"]))
    return findings


def check_w1_abbreviations(
    text: str,
    add,
    *,
    is_html: bool = False,
    code: str = "W1",
) -> None:
    """W1：扫描 MD 或 HTML 正文英文缩写与内部编号首现释义（非阻断 PASS/WARN）。"""
    hits = scan_unexplained_abbreviations(text, is_html=is_html)
    prefix = "HTML " if is_html else ""
    if not hits:
        add("PASS", code, f"{prefix}常见英文缩写与内部编号首现释义规范（0 处裸现）")
        return
    parts = []
    for h in hits[:12]:
        suffix = "·内部编号" if h["kind"] == "internal_id" else ""
        parts.append(f"{h['token']}@L{h['line']}{suffix}")
    if len(hits) > 12:
        parts.append(f"等共 {len(hits)} 处")
    preview = "、".join(parts)
    add(
        "WARN",
        code,
        f"检出 {len(hits)} 处首现未释义英文缩写/内部编号（{preview}），请于全文首次出现处补中文全称与简明释义",
    )


def _main_abbr_cli(argv=None) -> int:
    ap = argparse.ArgumentParser(description="扫描 MD/HTML 报告中术语缩写首现释义（W1）或中文 STE 100% 表达规范（W2）")
    grp = ap.add_mutually_exclusive_group(required=True)
    grp.add_argument("--check-abbr", default=None, help="待检查缩写与内部编号首现释义（W1）的 Markdown 或 HTML 文件路径")
    grp.add_argument("--check-ste", default=None, help="待检查中文 STE 100%% 表达规范（W2）的 Markdown 或 HTML 文件路径")
    ap.add_argument("--html", action="store_true", help="显式按 HTML 解析（.html/.htm 后缀自动识别）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 结果")
    args = ap.parse_args(argv)

    target_arg = args.check_abbr or args.check_ste
    target = Path(target_arg).expanduser().resolve()
    content = target.read_text(encoding="utf-8")
    is_html = args.html or target.suffix.lower() in (".html", ".htm")

    if args.check_ste:
        res = scan_ste_violations(content, is_html=is_html)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif not res["has_violations"]:
            print(
                f"PASS  W2 STE 100% 简洁主动表达规范"
                f"（长句>60字 {len(res['long_sents'])}/{res['total_sents']}={res['long_ratio']*100:.1f}%，0 违例）"
            )
        else:
            events: List[Tuple[str, str, str]] = []
            check_w2_ste(content, lambda st, c, d: events.append((c, st, d)), is_html=is_html, code="W2")
            print(f"{events[0][1]}  {events[0][0]} {events[0][2]}")
            details: List[Tuple[int, str]] = []
            if res["long_ratio_exceeded"]:
                for h in res["long_sents"]:
                    details.append((h["line"], f"[长句] L{h['line']} ({h['length']}字): {h['text']}"))
            for h in res["ge3_commas"]:
                details.append((h["line"], f"[逗号链] L{h['line']} ({h['commas']}处): {h['text']}"))
            for h in res["passive_bei"]:
                details.append((h["line"], f"[被字] L{h['line']}: {h['snippet']}"))
            for h in res["weak_verbs"]:
                details.append((h["line"], f"[弱动词] L{h['line']} {h['token']}: {h['snippet']}"))
            for h in res["blacklist"]:
                details.append((h["line"], f"[黑话] L{h['line']} {h['token']}: {h['snippet']}"))
            details.sort(key=lambda item: item[0])
            for _, line_msg in details[:20]:
                print(f"  - {line_msg}")
            if len(details) > 20:
                print(f"  ...（其余 {len(details) - 20} 处略，可用 --json 查看全量）")
        return 0

    hits = scan_unexplained_abbreviations(content, is_html=is_html)
    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=2))
    elif not hits:
        print("PASS  W1 常见英文缩写与内部编号首现释义规范（0 处裸现）")
    else:
        for h in hits:
            kind_lbl = "内部编号" if h["kind"] == "internal_id" else "英文缩写"
            print(f"WARN  L{h['line']} [{kind_lbl}] {h['token']} -> {h['snippet']}")
    return 0


# ─────────────────────── 中文 STE 100% 简洁主动表达扫描（W2，MD / HTML） ───────────────────────

STE_WEAK_VERB_RE = re.compile(r"进行|作出|呈现|录得|予以|加以")
STE_BLACKLIST_RE = re.compile(
    r"现金牛|冷热分化|冲出|砸钱|砸重|重金砸|扛两千|撑住|画饼|铁与电|烧钱|踩过坑|踩坑|火车头|裂痕|断崖|"
    r"军备竞赛|跑赢|跑出|跑通|起量|走平|零轴|夹击|阵痛|造血|止血|黑箱|天花板|防线|老本事|拓荒|崩塌|击穿|瓦解|"
    r"见顶|失速|内卷|完好无损|一模一样|罕见|空前|极其|极度|极低|极厚|严苛|强悍|厚实|显著|大幅|剧烈|飙升|"
    r"暴涨|暴跌|骤降|激增|锐减|跳增|跳升|缩水|耗空|花光|老主业|实打实|余钱|门槛|本钱|押注|吞噬|反超|逆势|"
    r"资本密度|结构性上移|制度性收敛|稳态复利|利润率中枢|盈利中枢|斜率|换挡|抓手|势能|赋能|闭环|摩擦|赔率|"
    r"物理规律|心智|降维|锚点|坐标|硬闸|留痕|勾稽|晴雨表|剪刀差|安全垫|托底|买量|退坡|放量|失血|顺延|挂账|双尺子|穿透"
)
STE_PROSE_STOP_HEADING_RE = re.compile(
    r"(?:^|[\s、：:])(?:3\.2|3\.3|完整财务|资料链接|手算台账|自算留痕|数据引用|免责声明)"
)
STE_FULL_STOP_HEADING_RE = re.compile(
    r"(?:^|[\s、：:])(?:3\.3|6\.1|6\.2|资料链接|手算台账|自算留痕|数据引用索引|数据引用与原文定位|免责声明)"
)
_STE_MD_META_QUOTE_RE = re.compile(
    r"^\s*>\s*(?:市场|准则|口径|报告期|报告类型|本期分析重点|行情与汇率截至|数据截至|数据来源|运行环境)[：:\s]"
)
_STE_DISCLAIMER_LINE_RE = re.compile(r"^\s*\*?\s*免责声明[：:]")
_STE_SENT_SPLIT_RE = re.compile(r"[。！？]+")
_STE_CLEAN_MARKERS_RE = re.compile(r"\*\*|\*|`")
_STE_MD_INLINE_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_STE_LIST_PREFIX_RE = re.compile(r"^\s*(?:>\s*)?(?:[-*+]|\d+\.)\s*")
_STE_REF_TAG_RE = re.compile(r"\[\d+\]")
_STE_DIV_NON_PROSE_CLASS_RE = re.compile(r"(?:^|\s)(?:kpi-grid|disclaimer)(?:\s|$)", re.I)


class _STEHtmlExtractor(HTMLParser):
    """提取 HTML 报告的正文句行与全文本可见行，分别用于 STE 句长与用词审计。"""

    _SKIP_TAGS = frozenset({"head", "style", "script", "noscript", "template"})
    _NON_PROSE_TAGS = frozenset({"header", "table", "svg", "h1", "h2", "h3", "h4", "h5", "h6"})
    _BLOCK_TAGS = frozenset({
        "h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "section",
        "article", "header", "footer", "li", "tr", "br", "hr", "text", "tspan",
    })
    _CELL_TAGS = frozenset({"td", "th"})

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._sup_depth = 0
        self._non_prose_depth = 0
        self._div_stack: List[Tuple[bool, bool]] = []  # (is_non_prose, is_disclaimer)
        self._disclaimer_depth = 0
        self._heading_tag: Optional[str] = None
        self._heading_parts: List[str] = []
        self._prose_stop_level: Optional[int] = None
        self._full_stop_level: Optional[int] = None
        self._buf: List[str] = []
        self._buf_line: Optional[int] = None
        self._buf_is_prose = False
        self.visible_lines: List[Tuple[int, str]] = []
        self.prose_lines: List[Tuple[int, str]] = []

    def _current_is_prose(self) -> bool:
        return (
            self._prose_stop_level is None
            and self._full_stop_level is None
            and self._non_prose_depth == 0
            and self._disclaimer_depth == 0
        )

    def _flush(self) -> None:
        if self._buf:
            text = re.sub(r"[ \t\r\n]+", " ", "".join(self._buf).replace("\xa0", " ")).strip()
            if (
                text
                and self._buf_line is not None
                and self._full_stop_level is None
                and self._disclaimer_depth == 0
                and not _STE_DISCLAIMER_LINE_RE.match(text)
            ):
                self.visible_lines.append((self._buf_line, text))
                if self._buf_is_prose:
                    self.prose_lines.append((self._buf_line, text))
            self._buf = []
            self._buf_line = None
            self._buf_is_prose = False

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._flush()
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "sup":
            self._sup_depth += 1
            return
        if t in ("h2", "h3"):
            self._flush()
            self._heading_tag = t
            self._heading_parts = []
            self._non_prose_depth += 1
            return
        if t in self._BLOCK_TAGS:
            self._flush()
        elif t in self._CELL_TAGS and self._buf:
            self._buf.append(" | ")
        if t in self._NON_PROSE_TAGS:
            self._non_prose_depth += 1
        elif t == "div":
            cls = ""
            for k, v in attrs:
                if k.lower() == "class" and v:
                    cls = v
                    break
            is_disc = bool(re.search(r"(?:^|\s)disclaimer(?:\s|$)", cls, re.I))
            is_np = bool(_STE_DIV_NON_PROSE_CLASS_RE.search(cls))
            self._div_stack.append((is_np, is_disc))
            if is_np:
                self._non_prose_depth += 1
            if is_disc:
                self._disclaimer_depth += 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t == "sup":
            if self._sup_depth > 0:
                self._sup_depth -= 1
            return
        if t in ("h2", "h3") and self._heading_tag == t:
            htext = re.sub(r"[ \t\r\n]+", " ", "".join(self._heading_parts)).strip()
            lvl = 2 if t == "h2" else 3
            self._heading_tag = None
            self._heading_parts = []
            if self._full_stop_level is not None and lvl <= self._full_stop_level:
                self._full_stop_level = None
            if self._prose_stop_level is not None and lvl <= self._prose_stop_level:
                self._prose_stop_level = None
            if STE_FULL_STOP_HEADING_RE.search(htext):
                self._full_stop_level = lvl
                self._prose_stop_level = lvl
            elif STE_PROSE_STOP_HEADING_RE.search(htext):
                self._prose_stop_level = lvl
            self._flush()
            if self._non_prose_depth > 0:
                self._non_prose_depth -= 1
            return
        if t in self._BLOCK_TAGS:
            self._flush()
        elif t in self._CELL_TAGS and self._buf:
            self._buf.append(" | ")
        if t in self._NON_PROSE_TAGS and self._non_prose_depth > 0:
            self._non_prose_depth -= 1
        elif t == "div" and self._div_stack:
            is_np, is_disc = self._div_stack.pop()
            if is_np and self._non_prose_depth > 0:
                self._non_prose_depth -= 1
            if is_disc and self._disclaimer_depth > 0:
                self._disclaimer_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or self._sup_depth > 0:
            return
        if self._heading_tag is not None:
            self._heading_parts.append(data)
        if self._full_stop_level is not None or self._disclaimer_depth > 0:
            return
        if self._buf_line is None:
            stripped = data.lstrip(" \t\r\n\xa0")
            if not stripped:
                return
            lead_newlines = data[: len(data) - len(stripped)].count("\n")
            self._buf_line = self.getpos()[0] + lead_newlines
            self._buf_is_prose = self._current_is_prose()
        self._buf.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


def _extract_md_ste_lines(md_text: str) -> Tuple[List[Tuple[int, str]], List[Tuple[int, str]]]:
    """提取 Markdown 的 (全篇可见行含标题表格, 正文纯散文行)，均在 ### 3.3 / ## 六、处止步。"""
    cleaned = _HTML_COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), md_text)
    raw_lines = cleaned.splitlines()
    visible_lines: List[Tuple[int, str]] = []
    prose_lines: List[Tuple[int, str]] = []
    fence: Optional[str] = None
    prose_stop_level: Optional[int] = None
    full_stop_level: Optional[int] = None

    for idx, line in enumerate(raw_lines, start=1):
        fm = _FENCE_RE.match(line.lstrip())
        if fm:
            marker = fm.group(1)[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            continue
        if fence is not None:
            continue

        hm = HEADING_RE.match(line)
        if hm:
            lvl = len(hm.group(1))
            htext = hm.group(2).strip()
            if full_stop_level is not None and lvl <= full_stop_level:
                full_stop_level = None
            if prose_stop_level is not None and lvl <= prose_stop_level:
                prose_stop_level = None
            if STE_FULL_STOP_HEADING_RE.search(htext):
                full_stop_level = lvl
                prose_stop_level = lvl
            elif STE_PROSE_STOP_HEADING_RE.search(htext):
                prose_stop_level = lvl

        if full_stop_level is not None or _STE_DISCLAIMER_LINE_RE.match(line):
            continue

        visible_lines.append((idx, line))
        stripped = line.strip()
        if prose_stop_level is not None or not stripped:
            continue
        if stripped.startswith(("|", "---", "#")) or _STE_MD_META_QUOTE_RE.match(line):
            continue
        prose_lines.append((idx, line))

    return visible_lines, prose_lines


def _extract_html_ste_lines(html_text: str) -> Tuple[List[Tuple[int, str]], List[Tuple[int, str]]]:
    parser = _STEHtmlExtractor()
    parser.feed(html_text)
    parser.close()
    return parser.visible_lines, parser.prose_lines


def scan_ste_violations(
    text: str,
    *,
    is_html: bool = False,
    max_long_ratio: float = 0.05,
) -> Dict[str, Any]:
    """扫描 MD 或 HTML 是否符合中文 STE 100% 表达规范。"""
    if is_html:
        visible_lines, prose_lines = _extract_html_ste_lines(text)
    else:
        visible_lines, prose_lines = _extract_md_ste_lines(text)

    total_sents = 0
    long_sents: List[Dict[str, Any]] = []
    ge3_commas: List[Dict[str, Any]] = []

    for lineno, raw_line in prose_lines:
        if _STE_MD_META_QUOTE_RE.match(raw_line) or _STE_DISCLAIMER_LINE_RE.match(raw_line):
            continue
        line = _STE_MD_INLINE_LINK_RE.sub(r"\1", raw_line)
        for seg in _STE_SENT_SPLIT_RE.split(line):
            s = _STE_LIST_PREFIX_RE.sub("", seg).strip()
            s = _STE_REF_TAG_RE.sub("", s)
            s = _STE_CLEAN_MARKERS_RE.sub("", s)
            s = strip_parens(s).strip()
            if len(s) < 8:
                continue
            total_sents += 1
            if len(s) > 60:
                long_sents.append({"line": lineno, "length": len(s), "text": s[:80]})
            commas = s.count("，") + s.count("；")
            if commas >= 3:
                ge3_commas.append({"line": lineno, "commas": commas, "text": s[:80]})

    long_ratio = (len(long_sents) / total_sents) if total_sents else 0.0
    long_ratio_exceeded = len(long_sents) >= 2 and long_ratio > max_long_ratio

    passive_bei: List[Dict[str, Any]] = []
    weak_verbs: List[Dict[str, Any]] = []
    blacklist: List[Dict[str, Any]] = []

    for lineno, raw_line in visible_lines:
        line = _sanitize_for_abbr_scan(raw_line)
        if not line.strip():
            continue
        for m in re.finditer(r"被", line):
            s_i = max(0, m.start() - 8)
            e_i = min(len(line), m.end() + 8)
            passive_bei.append({"line": lineno, "token": "被", "snippet": line[s_i:e_i].strip()})
        for m in STE_WEAK_VERB_RE.finditer(line):
            s_i = max(0, m.start() - 6)
            e_i = min(len(line), m.end() + 6)
            weak_verbs.append({"line": lineno, "token": m.group(0), "snippet": line[s_i:e_i].strip()})
        for m in STE_BLACKLIST_RE.finditer(line):
            s_i = max(0, m.start() - 6)
            e_i = min(len(line), m.end() + 6)
            blacklist.append({"line": lineno, "token": m.group(0), "snippet": line[s_i:e_i].strip()})

    has_violations = bool(
        long_ratio_exceeded or ge3_commas or passive_bei or weak_verbs or blacklist
    )
    return {
        "total_sents": total_sents,
        "long_sents": long_sents,
        "long_ratio": long_ratio,
        "long_ratio_exceeded": long_ratio_exceeded,
        "ge3_commas": ge3_commas,
        "passive_bei": passive_bei,
        "weak_verbs": weak_verbs,
        "blacklist": blacklist,
        "has_violations": has_violations,
    }


def check_w2_ste(
    text: str,
    add,
    *,
    is_html: bool = False,
    code: str = "W2",
    max_long_ratio: float = 0.05,
) -> None:
    """W2：扫描 MD 或 HTML 是否符合中文 STE 100% 简洁主动表达规范（非阻断 PASS/WARN）。"""
    res = scan_ste_violations(text, is_html=is_html, max_long_ratio=max_long_ratio)
    prefix = "HTML " if is_html else ""
    if not res["has_violations"]:
        add(
            "PASS",
            code,
            f"{prefix}STE 100% 简洁主动表达规范（长句>60字 {len(res['long_sents'])}/{res['total_sents']}={res['long_ratio']*100:.1f}%，逗号链/被字/弱动词/黑话均 0）",
        )
        return

    parts: List[str] = []
    if res["long_ratio_exceeded"]:
        first_l = res["long_sents"][0]["line"]
        parts.append(
            f"超60字长句 {len(res['long_sents'])}/{res['total_sents']}={res['long_ratio']*100:.1f}%"
            f"（上限 {max_long_ratio*100:.0f}%，首处@L{first_l}）"
        )
    if res["ge3_commas"]:
        first_c = res["ge3_commas"][0]["line"]
        parts.append(f"≥3逗号/分号句 {len(res['ge3_commas'])} 处（首处@L{first_c}）")
    if res["passive_bei"]:
        first_b = res["passive_bei"][0]["line"]
        parts.append(f"「被」字 {len(res['passive_bei'])} 处（首处@L{first_b}）")
    if res["weak_verbs"]:
        uniq_w: List[str] = []
        seen_w = set()
        for h in res["weak_verbs"]:
            lbl = f"{h['token']}@L{h['line']}"
            if h["token"] not in seen_w:
                seen_w.add(h["token"])
                uniq_w.append(lbl)
        parts.append(f"弱动词 {len(res['weak_verbs'])} 处（{'、'.join(uniq_w[:4])}）")
    if res["blacklist"]:
        uniq_bl: List[str] = []
        seen_bl = set()
        for h in res["blacklist"]:
            lbl = f"{h['token']}@L{h['line']}"
            if h["token"] not in seen_bl:
                seen_bl.add(h["token"])
                uniq_bl.append(lbl)
        parts.append(f"黑话/比喻/夸张词 {len(res['blacklist'])} 处（{'、'.join(uniq_bl[:6])}）")

    add("WARN", code, f"{prefix}检出 STE 100% 表达待改项：{'；'.join(parts)}")


if __name__ == "__main__":
    raise SystemExit(_main_abbr_cli())
