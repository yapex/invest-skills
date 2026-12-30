#!/usr/bin/env python3
"""报告断言共用层：H1/H3/H4/H5/H7/H8 + Q1–Q3 实质门 + W1 缩写首现 / W2 STE 表达告警 + F2/F3 的唯一一份判据实现。

`lint_report.py`（统一入口，支持 `--mode cloud|local` 与 `--html` 扫描）与
`accept_report.py`（本机执行器，含 ACCEPT 落盘与侧车 JSON）共用本模块的 `check()`。

对外契约：
    check(md_text, charts_exists=False, skip_fieldwork=False, md_path=None,
          transcripts_dir=None, skip_h8=False, h8_mode="local", charts_optional=True)
        -> [(编号, "PASS"|"FAIL"|"SKIP"|"WARN", 说明), ...]
"""
import importlib.util
import re
import sys
from pathlib import Path


def _load_market_specs():
    alias = "et_market_specs"
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, Path(__file__).resolve().parent / "market_specs.py")
    if spec is None or spec.loader is None:
        raise ImportError("无法加载同目录 market_specs.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


_RL = _load_market_specs().load_shared_module("report_lint.py", "invest_shared_report_lint")

# 以脚本方式直接运行与被 pytest 导入都要能找到同目录的 _transcript_util
_SELF_DIR = Path(__file__).resolve().parent
if str(_SELF_DIR) not in sys.path:
    sys.path.insert(0, str(_SELF_DIR))

from _transcript_util import (  # noqa: E402
    detect_error_page,
    find_periods,
    header_missing_fields,
    norm_period,
    split_main_aux,
)

# ---- H5：精准拦截自我修正过程语（不误杀「此前公司指引」「协议变更为」「系统升级为」）----
FORBIDDEN_RE = re.compile(r"改判|修正为|原判断|上期认为|此前判断|此前认为|此前定性|原定性|此前结论")
EXEMPT_MARKS = ("✓兑现", "✗未兑现", "上期判据核销")
CONCL_HEADING_RE = re.compile(r"^##\s+(?:核心结论|结论)(?:\s|$)")
V4_CONCL_HEADING_RE = re.compile(r"^##\s+核心结论(?:\s|$)")
FALSIFY_SECTION_H2_RE = re.compile(r"^##\s+.*(?:判断与证伪|证伪条件)")
FALSIFY_HDR_RE = re.compile(r"作废|证伪|阈值|条件")
SEP_ROW_RE = _RL.SEP_ROW_RE
HEADING_RE = _RL.HEADING_RE
HEADING2_RE = re.compile(r"^#{2,4}\s")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)

# ---- H3：结论节编号判断带数正则（剔除「个/家/笔」等非金融泛计数单位）----
H3_NUM_RE = re.compile(
    r"[+\-−]?\d+(?:,\d{3})*(?:\.\d+)?\s*"
    r"(?:%|‰|pp|个百分点|亿元|亿|万元|万|千元|千|元/股|港元/股|美元/股|元|港元|美元|CNY|HKD|USD|RMB|倍|x|X|天)"
    r"|(?:收现比|净现比|PE|PB|ROE|ROIC)\s*[:：]?\s*\d+(?:\.\d+)?"
)

# ---- H7：证伪对照表量化阈值 + 验证时点 ----
FALSIFY_KEYS = ("### 5.1", "### 8.3", "证伪对照表")
H7_THRESHOLD_RE = re.compile(
    r"(?:[<≤>≥]|低于|高于|下破|跌破|大于|小于|超过|下滑超?|下降超?|回撤超?|连续\s*\d+\s*季)\s*[+\-−]?\d+(?:\.\d+)?"
    r"|[+\-−]?\d+(?:\.\d+)?\s*(?:%|‰|pp|个百分点|亿元|亿|万元|万|元|港元|美元|CNY|HKD|USD|RMB|倍|x|X|天)"
)
H7_TIME_RE = re.compile(
    r"(?:20\d{2}|FY\s*\d{2,4})(?:H[12]|Q[1-4])?"
    r"|年报|季报|半年报|中报|年度|季度|(?<![0-9A-Za-z])Q[1-4](?![0-9])|(?<![0-9A-Za-z])H[12](?![0-9])|下期|下次|连续\s*\d+\s*季"
)

# ---- Q1：三层滚动定量实质门（1Q 主重 / 4Q TTM 次之 / 同比与前两年年报对照，反估值倍数绕过）----
FIN_NUM_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9.])"
    r"[+\-−]?\d+(?:,\d{3})*(?:\.\d+)?"
    r"\s*(?:%|‰|pp|个百分点|亿元|亿|万元|万|千元|千|元/股|港元/股|美元/股|元|港元|美元|CNY|HKD|USD|RMB|倍|x|X|PE|PB|PS|EV)"
    r"(?![A-Za-z0-9])"
)
FIN_OPERATING_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9.])"
    r"[+\-−]?\d+(?:,\d{3})*(?:\.\d+)?"
    r"\s*(?:%|‰|pp|个百分点|亿元|亿|万元|万|千元|千|元/股|港元/股|美元/股|元|港元|美元|CNY|HKD|USD|RMB|天)"
    r"(?![A-Za-z0-9])"
)
FIN_TABLE_NUM_RE = re.compile(r"^[+\-−]?\d+(?:,\d{3})*(?:\.\d+)?$")
YEAR_ONLY_RE = re.compile(r"^(?:199\d|20[0-3]\d)$")
SINGLE_QUARTER_KW_RE = re.compile(r"单季|单季度|本季|(?<![0-9A-Za-z])Q[1-4](?![0-9])")
SINGLE_QUARTER_RIGHT_RE = re.compile(r"^\s*[（(]\s*(?:单季|单季度|本季|Q[1-4])\s*[）)]")
CUM_SCOPE_KW_RE = re.compile(r"累计|前三季|上半年|全年|年度")
CUM_YOY_KW_RE = re.compile(r"累计|前三季|上半年|全年|年度|同比|YoY|较上年|较年初|前两年|(?<![0-9A-Za-z])FY\s*20\d{2}(?![HQhq\d])|20\d{2}\s*年报")
TTM_KW_RE = re.compile(r"(?<![A-Za-z])TTM(?![A-Za-z])|近\s*4\s*季|近四季|近\s*12\s*个?月|滚动\s*(?:一年|四季|4季|12个?月|全年)")
SEMI_SCOPE_KW_RE = re.compile(r"上半年|半年度|中期|(?<![0-9A-Za-z])H[12](?![0-9])")
ANNUAL_SCOPE_KW_RE = re.compile(r"全年|年度|(?<![0-9A-Za-z])FY\s*20\d{2}(?![HQhq\d])|20\d{2}\s*年报")
VALUATION_ONLY_KW_RE = re.compile(r"市盈率|市销率|市净率|倍数|(?<![A-Za-z])(?:PE|PB|PS|P/S|P/OP|EV/OP|EV/EBITDA)(?![A-Za-z])")
SEMI_TITLE_KW_RE = re.compile(r"半年报|中报|中期业绩|中期报告")
QUARTER_TITLE_KW_RE = re.compile(r"一季报|三季报|四季报|季报")
ANNUAL_TITLE_KW_RE = re.compile(r"(?<!半)年报|年度报告|年度业绩|(?<![0-9A-Za-z])FY\s*20\d{2}(?![HQhq\d])|20\d{2}\s*FY")
QUALITY_DIM_RES = (
    ("毛利率", re.compile(r"毛利率")),
    ("核心利润/盈利", re.compile(r"核心利润|扣非|经营利润|净利率")),
    ("经营现金流/收现", re.compile(r"经营现金流|OCF|收现比|净现比")),
    ("自由现金流/CapEx", re.compile(r"自由现金流|FCF|资本开支|CapEx")),
)
DISCLAIMER_HEADING_RE = re.compile(r"^##\s+.*免责声明")

# ---- Q2：一手溯源实质门（L10+ 行号防误认 L0/L1/L1.5/L2/L3 证据层级标签；正文零裸定位）----
LINE_ANCHOR_RE = re.compile(r"(?<![A-Za-z0-9])L[1-9]\d+(?!\.\d|[A-Za-z0-9])|第\s*[1-9]\d*\s*行")
BODY_RAW_FILE_RE = re.compile(r"[A-Za-z0-9_\-\u4e00-\u9fff]+\.(?:txt|htm|html|pdf)\b", re.IGNORECASE)
FENCE_RE = re.compile(r"^(```+|~~~+)")
FILING_CARRIER_RE = re.compile(r"(?<![下明来])(?:年报|中报|半年报|季报|三季报|一季报|业绩公告|10-Q|10-K|20-F|公告)")
FILING_SECTION_RE = re.compile(
    r"利润表|资产负债表|现金流量表|附注|分部|MD&A|经营数据|销售情况|主要会计数据|业绩摘要|管理层讨论|报表|章节|收益表|現金流量表|資產負債表"
)

# ---- Q3：沉默与未解闭环门 ----
SILENCE_HEADING_RE = re.compile(r"沉默登记|未答之问|没答完")
BOLD_SILENCE_RE = re.compile(r"^\s*\*\*[^*\n]*(?:沉默登记|沉默与未答|口径变化与沉默|关键沉默区|未答之问)[^*\n]*\*\*")
DASH_EMPTY_CELL_RE = re.compile(r"^[\s—–\-/·.*]*$")

# ---- F3 双正证据制（cloud 模式）与 .py 留痕（local 模式）----
SOURCES_HEADING_RE = re.compile(
    r"^#{2,3}\s+.*(?:资料链接|手算台账|自算留痕|数据引用索引|数据引用与原文定位|验算记录)"
)
CLOUD_ALLOWED_SCRIPTS = frozenset({"calc_verify.py"})
F3_LEDGER_RES = (
    re.compile(r"rules-[A-Za-z0-9_\-]*\.md"),
    re.compile(r"[A-Za-z0-9_./\-]*[A-Za-z0-9_]\.bc\b"),
    re.compile(r"手算台账"),
)
F3_PYSCRIPT_RE = _RL.PYSCRIPT_RE
F3_DENIAL_RE = re.compile(r"(?:未|不|无)\s*(?:使用|运行|跑|调用|执行|启用|附)\s*(?:任何)?[^。\n]{0,16}\.py")
F3_CALC_CMD_RE = re.compile(
    r"calc_verify\.py\s+(?:[A-Za-z0-9_./\-]+\.json|--(?:rev|period|cost|np|ocf)\b)"
)
F3_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
F3_FORMULA_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|亿|万|百万|元|USD|HKD|CNY|B|mn)?\s*"
    r"[+\-−×*/÷]\s*[|(（]?\s*\d+(?:\.\d+)?[^\n=]{0,120}=\s*[−\-]?\d+(?:\.\d+)?"
)

# ---- H8 转写留档 ----
DEFAULT_TRANSCRIPTS_DIRNAME = "transcripts"
CALL_RE = re.compile(r"\[call\s+([^\]]+)\]")
BARE_Q_RE = re.compile(r"(?<![A-Za-z0-9])[Qq]([1-4])(?![0-9])")


def _strip_html_comments(md_text):
    return HTML_COMMENT_RE.sub("", md_text)


def _section(lines, startswith):
    """从首个以 startswith 开头的行起到下一个 '## ' 行（或文末）；找不到返回 ("", -1, -1)。"""
    for i, line in enumerate(lines):
        if line.startswith(startswith):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("## "):
                j += 1
            return "\n".join(lines[i:j]), i, j
    return "", -1, -1


def _conclusion_section(lines):
    """定位「## 核心结论」或「## 结论」节，返回 (文本, 起行, 止行, 是否v4核心结论)。"""
    for i, line in _iter_non_fenced(lines):
        if CONCL_HEADING_RE.match(line):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("## "):
                j += 1
            return "\n".join(lines[i:j]), i, j, bool(V4_CONCL_HEADING_RE.match(line))
    return "", -1, -1, False


def _sources_section(lines):
    """定位文末资料定位/自算留痕节（兼容 v3 `## 六、` 与 v4 `### 3.3 数据引用索引与验算记录`，跳过代码块）。"""
    for i, line in _iter_non_fenced(lines):
        if SOURCES_HEADING_RE.match(line):
            _, end_j = _heading_section_range(lines, i)
            return "\n".join(lines[i:end_j]), i, end_j
    return "", -1, -1


def _heading_section_range(lines, start_idx):
    m = HEADING_RE.match(lines[start_idx])
    level = len(m.group(1)) if m else 2
    for j, line in _iter_non_fenced(lines[start_idx + 1 :]):
        nm = HEADING_RE.match(line)
        if nm and len(nm.group(1)) <= level:
            return start_idx + 1, start_idx + 1 + j
    return start_idx + 1, len(lines)


def _falsify_section(lines):
    """定位判断—证伪对照表节：'### 5.1' / '### 8.3' 或含「证伪对照表」的标题行（跳过代码块）。"""
    for i, line in _iter_non_fenced(lines):
        if line.startswith(FALSIFY_KEYS[0]) or line.startswith(FALSIFY_KEYS[1]) or (
            HEADING2_RE.match(line) and FALSIFY_KEYS[2] in line
        ):
            a, b = _heading_section_range(lines, i)
            return lines[a:b], i, b
    return [], -1, -1


def _table_headers_and_rows(sec_lines):
    """提取 (表头列表_or_None, 数据行单元格列表) 元组清单（跳过表头与分隔行）。"""
    out = []
    cur_headers = None
    i, n = 0, len(sec_lines)
    while i < n:
        line = sec_lines[i]
        if line.lstrip().startswith("|"):
            nxt = sec_lines[i + 1] if i + 1 < n else ""
            if SEP_ROW_RE.match(nxt):
                cur_headers = [c.strip() for c in line.strip().strip("|").split("|")]
                i += 2
                continue
            if SEP_ROW_RE.match(line):
                i += 1
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            out.append((cur_headers, cells))
        else:
            cur_headers = None
        i += 1
    return out


def _table_data_lines(sec_lines):
    """提取表格数据行（跳过表头与 |---| 分隔行）。"""
    out = []
    i, n = 0, len(sec_lines)
    while i < n:
        line = sec_lines[i]
        if line.lstrip().startswith("|"):
            nxt = sec_lines[i + 1] if i + 1 < n else ""
            if SEP_ROW_RE.match(nxt):
                i += 2
                continue
            if SEP_ROW_RE.match(line):
                i += 1
                continue
            out.append(line)
        i += 1
    return out


_table_data_rows = _RL.count_table_data_rows


def _transcript_header_missing(path):
    """该转写头部缺哪些字段（空列表 = 来源/URL/拉取日/层级 四项齐全）。读不了返回 ['(读取失败)']。"""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ["(读取失败)"]
    return header_missing_fields(text)


def _report_period(md_text, md_path):
    """报告期间：文件名优先，其次标题/frontmatter 前 12 行。"""
    sources = ([Path(md_path).name] if md_path else []) + md_text.splitlines()[:12]
    for s in sources:
        periods = find_periods(s)
        if periods:
            return periods[0], None
    for s in sources:
        m = BARE_Q_RE.search(s)
        if m:
            return None, f"Q{m.group(1)}"
    return None, None


def _call_periods(md_text, report_period):
    """数 `[call ...]` 标记（同一行多个也逐个计入），取标记内期间；无期间回落报告期。"""
    periods, n = set(), 0
    for line in md_text.splitlines():
        for m in CALL_RE.finditer(line):
            n += 1
            seg = m.group(1)
            full = find_periods(seg)
            periods.update(full)
            if full:
                continue
            bare = [f"{report_period[:4]}Q{q}" for q in BARE_Q_RE.findall(seg)] if report_period else []
            periods.update(bare)
            if not bare and report_period:
                periods.add(report_period)
    return n, periods


def _call_marks_without_period(md_text):
    """标记内未带期间的个数。"""
    return sum(1 for line in md_text.splitlines() for m in CALL_RE.finditer(line)
               if not find_periods(m.group(1)) and not BARE_Q_RE.findall(m.group(1)))


def _nested_transcripts_dir(d):
    sub = d / DEFAULT_TRANSCRIPTS_DIRNAME
    if sub.is_dir() and any(sub.glob("*_transcript*.md")) and not any(d.glob("*_transcript*.md")):
        return sub
    return d


def _company_dir(md_text, root):
    dirs = [p for p in root.iterdir() if p.is_dir()] if root.is_dir() else []
    m = re.search(r"transcripts/+(?P<name>[^/\s`'\"()]+)/", md_text)
    if m:
        hit = next((p for p in dirs if p.name == m.group("name")), None)
        if hit:
            return _nested_transcripts_dir(hit)
    counts = {p.name: md_text.count(p.name) for p in dirs if p.name in md_text}
    if not counts:
        return None
    best = max(counts.values())
    winners = [name for name, c in counts.items() if c == best]
    hit = next((p for p in dirs if p.name == winners[0]), None) if len(winners) == 1 else None
    return _nested_transcripts_dir(hit) if hit else None


def _check_transcript_archive(md_text, md_path, transcripts_dir, skip_h8=False, h8_mode="local"):
    """H8：报告引用电话会（`[call `）时同期转写须存在且头部四项齐全。"""
    if skip_h8:
        return "SKIP", "(manual override) 已通过 --skip-h8 跳过 H8 转写留档检查", set()
    if h8_mode == "skip":
        return "SKIP", "跨环境执行器不探本机转写目录，H8 不判（恒 SKIP）", set()
    report_period, bare_q = _report_period(md_text, md_path)
    n_marks, periods = _call_periods(md_text, report_period)
    if not n_marks:
        return "SKIP", "无 [call 标记（正文未引用电话会），跳过转写留档检查", set()
    n_fallback = _call_marks_without_period(md_text)
    fallback_note = (f"；其中 {n_fallback} 处标记未带期间，H8 期间取报告期（标记未带期间）"
                     if n_fallback else "")

    if transcripts_dir:
        root = Path(transcripts_dir).expanduser()
    elif md_path:
        root = Path(md_path).expanduser().resolve().parent / DEFAULT_TRANSCRIPTS_DIRNAME
    else:
        root = None
    if root is None or not root.is_dir():
        return "FAIL", (f"{n_marks} 处 [call 标记，但转写根目录不存在：{root}"
                        f"（默认取报告同目录 {DEFAULT_TRANSCRIPTS_DIRNAME}/，可用 --transcripts-dir 指定）"
                        f"{fallback_note}"), periods
    if any(root.glob("*_transcript*.md")):
        cdir = root
    else:
        cdir = _company_dir(md_text, root)
    if cdir is None:
        return "FAIL", (f"{n_marks} 处 [call 标记，但正文无法唯一确定公司转写目录"
                        f"（{root} 下未引用或引用多家）；涉及期间 {'、'.join(sorted(periods)) or '未解析出'}"
                        f"{fallback_note}"), periods

    by_period = {}
    for f in sorted(cdir.glob("*_transcript*.md")):
        period = norm_period(f.name)
        if period:
            by_period.setdefault(period, []).append(f)
    if not periods and bare_q:
        periods = {p for p in by_period if p.endswith(bare_q)} or {bare_q}
    if not periods:
        return "FAIL", (f"{n_marks} 处 [call 标记，但期间解析不出"
                        f"（标记与报告文件名/标题均无 YYYYQn，无法定位同期转写）"), periods

    problems, ok = [], []
    for p in sorted(periods):
        files = by_period.get(p, [])
        mains, auxes = split_main_aux(files)
        if not files:
            problems.append(f"{p} 主稿文件不存在（该期无任何转写文件）")
            continue
        if not mains:
            problems.append(f"{p} 缺主稿（仅有辅助源：{'、'.join(f.name for f in auxes)}）")
            continue
        main = mains[0]
        try:
            main_text = Path(main).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            problems.append(f"{p} 主稿 {main.name} 头字段不全（缺 (读取失败)）")
            continue
        missing = header_missing_fields(main_text)
        err_reason = detect_error_page(main_text)
        if missing:
            problems.append(f"{p} 主稿 {main.name} 头字段不全（缺 {'、'.join(missing)}）")
        elif err_reason:
            problems.append(f"{p} 主稿 {main.name} 为反爬/错误拦截页（{err_reason}），不可作为 L1.5 凭证")
        else:
            ok.append(main.name)

    involved = "、".join(sorted(periods)) or "未解析出"
    if problems:
        return "FAIL", (f"{n_marks} 处 [call 标记，涉及期间 {involved}；{cdir.name}："
                        + "；".join(problems) + fallback_note), periods
    return "PASS", (f"{n_marks} 处 [call 标记，涉及期间 {involved}；"
                    f"{cdir.name} 主稿头部四项齐全（{'、'.join(ok)}）{fallback_note}"), periods


# ---------------------------------------------------------------- 逐条断言

def _iter_non_fenced(lines):
    """遍历不在 ``` / ~~~ 围栏代码块内的 (行号索引, 行内容)。"""
    fence = None
    for i, line in enumerate(lines):
        m = re.match(r"^(```+|~~~+)", line.lstrip())
        if m:
            marker = m.group(1)[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            continue
        if fence is None:
            yield i, line


def check_h1(lines, add):
    """H1：结论前置（`## 结论` 或 `## 核心结论` 存在且是文档首个 `## ` 节，忽略围栏代码块内的 `##` 行）。"""
    non_fenced = list(_iter_non_fenced(lines))
    concl_idx = next((i for i, l in non_fenced if CONCL_HEADING_RE.match(l)), -1)
    first_h2 = next((i for i, l in non_fenced if l.startswith("## ")), -1)
    if concl_idx == -1:
        add("FAIL", "H1", "缺少「## 结论」或「## 核心结论」节")
    elif concl_idx != first_h2:
        add("FAIL", "H1", f"结论节在第 {concl_idx + 1} 行，未置于首个二级节（第 {first_h2 + 1} 行）之前")
    else:
        add("PASS", "H1", f"结论节置于全篇首位（第 {concl_idx + 1} 行）")


def check_h3(judged, add, min_items=3):
    """H3：结论节编号判断 ≥min_items 条（v3 为 3 条，v4 核心结论议题为 2 条），且至少 2 条含定量数字支撑。"""
    if len(judged) < min_items:
        add("FAIL", "H3", f"结论节编号判断仅 {len(judged)} 条（<{min_items}）")
        return
    quant = sum(1 for l in judged if H3_NUM_RE.search(re.sub(r"^\s*\d+\.\s*", "", l)))
    if quant < 2:
        add("FAIL", "H3", f"结论节编号判断 {len(judged)} 条，但仅 {quant} 条含定量数字（须 ≥2 条带数支撑）")
    else:
        add("PASS", "H3", f"结论节编号判断 {len(judged)} 条（其中 {quant} 条含定量支撑）")


def check_h4(concl, add):
    """H4：结论节含「未答之问」或「核心未决事项 / 未决事项」。"""
    if re.search(r"未答之问|核心未决事项|未决事项", concl):
        add("PASS", "H4", "结论节含未答/未决事项提示")
    else:
        add("FAIL", "H4", "结论节未见「未答之问」或「未决事项」")


def check_h5(lines, add):
    """H5：去重与叙事纯洁门（证伪节禁重复评分表；全文禁自我修正过程语，判据核销行豁免）。"""
    for i, line in enumerate(lines):
        if FALSIFY_SECTION_H2_RE.match(line):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("## "):
                j += 1
            sec_text = "\n".join(lines[i:j])
            bad = [s for s in ("| 维度 | 评分 |", "| 评分 |", "一句话总判") if s in sec_text]
            if bad:
                add("FAIL", "H5", "证伪节重复出现：" + "、".join(bad))
                return

    hits = [(i + 1, l.strip()) for i, l in enumerate(lines)
            if not any(m in l for m in EXEMPT_MARKS) and FORBIDDEN_RE.search(l)]
    if hits:
        ln, txt = hits[0]
        add("FAIL", "H5", f"自我修正过程语命中 {len(hits)} 处，首处第 {ln} 行：{txt[:80]}")
    else:
        add("PASS", "H5", "无重复评分表且无自我修正过程语")


def check_h7(lines, judged, add):
    """H7：证伪闭环实质门（证伪表数据行 ≥ 判断数 + ≥min(N,2) 条量化阈值在作废条件列 + 验证时点）。"""
    falsify, fi, _ = _falsify_section(lines)
    if fi == -1:
        add("FAIL", "H7", "缺少判断—证伪对照表（未找到「### 5.1」「### 8.3」或含「证伪对照表」的节）")
        return
    if not judged:
        add("FAIL", "H7", "结论节无编号判断，无法核证伪")
        return

    table_rows = _table_headers_and_rows(falsify)
    if any(hdrs and any(FALSIFY_HDR_RE.search(h) for h in hdrs) for hdrs, _ in table_rows):
        table_rows = [
            (hdrs, cells) for hdrs, cells in table_rows
            if hdrs and any(FALSIFY_HDR_RE.search(h) for h in hdrs)
        ]
    m = len(table_rows)
    if m < len(judged):
        add("FAIL", "H7", f"证伪表仅 {m} 行 < 判断 {len(judged)} 条")
        return

    req_quant = min(len(judged), 2)
    quant_rows = 0
    has_time = False
    for hdrs, cells in table_rows:
        cond_idx = None
        time_idx = None
        if hdrs:
            for idx, h in enumerate(hdrs):
                if cond_idx is None and FALSIFY_HDR_RE.search(h):
                    cond_idx = idx
                if time_idx is None and re.search(r"时点|验证|复核|窗口|期限|核验", h):
                    time_idx = idx
        if cond_idx is not None and cond_idx < len(cells):
            cond_txt = cells[cond_idx]
        elif len(cells) >= 3:
            cond_txt = " ".join(c for i, c in enumerate(cells[1:-1], 1) if i != time_idx)
        elif len(cells) == 2:
            cond_txt = cells[1]
        else:
            cond_txt = ""
        if H7_THRESHOLD_RE.search(cond_txt):
            quant_rows += 1

        if len(cells) >= 2 and H7_TIME_RE.search(" ".join(cells[1:])):
            has_time = True
        elif not hdrs and len(cells) == 1 and H7_TIME_RE.search(cells[0]):
            has_time = True

    missing = []
    if quant_rows < req_quant:
        missing.append(f"作废条件列含可观测量化阈值的行仅 {quant_rows} 行（须 ≥{req_quant} 行）")
    if not has_time:
        missing.append("缺少明确验证时点（年报/季报/Q1-Q4/年份等）")
    if missing:
        add("FAIL", "H7", "证伪表实质证据不足：" + "；".join(missing))
    else:
        add("PASS", "H7", f"证伪表 {m} 行 ≥ 判断 {len(judged)} 条（含 {quant_rows} 条量化阈值与验证时点）")


def check_h8(md_text, md_path, transcripts_dir, skip_h8, add, h8_mode="local"):
    """H8：电话会转写留档门。"""
    h8_status, h8_desc, h8_periods = _check_transcript_archive(
        md_text, md_path, transcripts_dir, skip_h8=skip_h8, h8_mode=h8_mode)
    add(h8_status, "H8", h8_desc)
    if h8_status == "FAIL":
        print(f"H8 转写留档 FAIL，涉及期间：{'、'.join(sorted(h8_periods)) or '未解析出'}",
              file=sys.stderr)


def _body_lines_for_q1(lines):
    """排除资料链接与免责声明节及注释块后的正文行。"""
    excluded = set()
    for pat in (SOURCES_HEADING_RE, DISCLAIMER_HEADING_RE):
        for i, line in enumerate(lines):
            if pat.match(line):
                j = i + 1
                while j < len(lines) and not lines[j].startswith("## "):
                    j += 1
                excluded.update(range(i, j))
    return [line for idx, line in enumerate(lines) if idx not in excluded]


def _cell_has_fin_num(cell, is_col_after_first=False):
    if FIN_NUM_UNIT_RE.search(cell):
        return True
    stripped = cell.strip()
    return is_col_after_first and bool(FIN_TABLE_NUM_RE.match(stripped)) and not bool(YEAR_ONLY_RE.match(stripped))


def _report_period_kind(lines, md_path=None):
    """识别报告期间类型：'annual'（年报 FY）/ 'semiannual'（半年报 H1/H2）/ 'quarterly'（季报 Q1/Q3 等）。"""
    preamble = []
    for line in lines[:12]:
        if line.startswith("## "):
            break
        preamble.append(line)
    title_line = next((l for l in preamble if l.startswith("# ")), preamble[0] if preamble else "")
    preamble_txt = "\n".join(preamble)
    sources = [title_line, preamble_txt]
    if md_path:
        sources.append(Path(md_path).name)

    for txt in sources:
        periods = find_periods(txt)
        if periods:
            p0 = periods[0]
            if p0.endswith(("H1", "H2")):
                return "semiannual"
            if p0.endswith("FY"):
                return "annual"
            return "quarterly"
        if QUARTER_TITLE_KW_RE.search(txt):
            return "quarterly"
        if SEMI_TITLE_KW_RE.search(txt):
            return "semiannual"
        if ANNUAL_TITLE_KW_RE.search(txt):
            return "annual"
    return "quarterly"


def _is_semiannual_report(lines, md_path=None):
    """识别半年报/中报（兼容既有调用方）。"""
    return _report_period_kind(lines, md_path=md_path) == "semiannual"


def _prose_num_scopes(line):
    """判断正文行中金融数字附近的尺度定位（±16 字符窗口，且全年/累计不得比单季更近）。"""
    sq, cum = False, False
    for m in FIN_NUM_UNIT_RE.finditer(line):
        clause = re.split(r"[。；;！？\n]", line[:m.start()])[-1]
        left = clause[-16:]
        sq_hits = list(SINGLE_QUARTER_KW_RE.finditer(left))
        cum_hits = list(CUM_SCOPE_KW_RE.finditer(left))
        sq_pos = sq_hits[-1].end() if sq_hits else -1
        cum_pos = cum_hits[-1].end() if cum_hits else -1
        right_sq = bool(SINGLE_QUARTER_RIGHT_RE.match(line[m.end():m.end() + 10]))
        if (sq_pos != -1 and sq_pos > cum_pos) or right_sq:
            sq = True
        if CUM_YOY_KW_RE.search(left):
            cum = True
    return sq, cum


def _prose_has_operating_scope(line, scope_re, reject_valuation=False):
    """正文行中 scope_re 是否紧邻真实经营/财务数值（剔除仅出现在 PE/市盈率等估值倍数处的绕过）。"""
    for m in FIN_OPERATING_UNIT_RE.finditer(line):
        clause = re.split(r"[。；;！？\n]", line[:m.start()])[-1]
        left = clause[-24:]
        right = line[m.end():m.end() + 14]
        window = left + " " + right
        if scope_re.search(window):
            if reject_valuation and VALUATION_ONLY_KW_RE.search(left[-14:]):
                continue
            return True
    return False


def _cell_has_operating_num(cell, is_col_after_first=False):
    if FIN_OPERATING_UNIT_RE.search(cell):
        return True
    stripped = cell.strip()
    return is_col_after_first and bool(FIN_TABLE_NUM_RE.match(stripped)) and not bool(YEAR_ONLY_RE.match(stripped))


CORE_PNL_ROW_RE = re.compile(
    r"^(?:营业收入|营业总收入|营收|净收入|毛利(?:（毛利率）)?|核心利润|营业利润|经营利润|归母净利润)"
)
REV_ROW_RE = re.compile(r"^(?:营业收入|营业总收入|营收|净收入)")


def _find_blank_pnl_tables(body_lines):
    """检测核心财务指标表或表 A 中营收/利润行全为「—」/空的静默渲染失败。"""
    blank = []
    tables = []
    cur = []
    for raw in body_lines:
        stripped = raw.strip()
        if stripped.startswith("|"):
            cur.append(stripped)
        elif cur:
            tables.append(cur)
            cur = []
    if cur:
        tables.append(cur)

    for tbl in tables:
        data_rows = []
        i = 0
        while i < len(tbl):
            nxt = tbl[i + 1] if i + 1 < len(tbl) else ""
            if SEP_ROW_RE.match(nxt):
                i += 2
                continue
            if SEP_ROW_RE.match(tbl[i]):
                i += 1
                continue
            cells = [c.strip() for c in tbl[i].strip("|").split("|")]
            data_rows.append(cells)
            i += 1
        pnl_rows = [cells for cells in data_rows if cells and CORE_PNL_ROW_RE.match(cells[0])]
        if len(pnl_rows) < 2:
            continue
        any_digit = any(re.search(r"\d", cell) for cells in pnl_rows for cell in cells[1:])
        rev_rows = [cells for cells in pnl_rows if REV_ROW_RE.match(cells[0])]
        rev_blank = bool(rev_rows) and all(
            not re.search(r"\d", cell) for cells in rev_rows for cell in cells[1:]
        )
        if not any_digit or rev_blank:
            blank.append(pnl_rows[0][0])
    return blank


def check_q1(lines, add, md_path=None):
    """Q1：三层滚动定量实质门（v3.0.0）。

    - 季报（Q1/Q3）：须含 1Q 单季定量 + 近 4 季滚动（TTM）经营定量 + 同比/前两年对照 + ≥2 组核心质量维度；
    - 半年报（H1/中报）：豁免拆单季，须含半年度定量 + 拼接去年下半年 TTM 经营定量 + 同比/前两年对照 + ≥2 组质量维度；
    - 年报（FY）：全年本身天然是 12 个月 TTM，须含全年定量 + 同比/前两年对照 + ≥2 组核心质量维度。
    估值倍数（如「市盈率（TTM）15 倍」）不计入经营 TTM 定量。
    """
    period_kind = _report_period_kind(lines, md_path=md_path)
    body_lines = _body_lines_for_q1(lines)
    has_sq = False
    has_semi = False
    has_annual = False
    has_ttm = False
    has_cum_yoy = False
    hit_groups = set()
    table_headers = []

    for i, raw in enumerate(body_lines):
        line = CALL_RE.sub("", raw)
        stripped = line.strip()
        if not stripped or SEP_ROW_RE.match(stripped) or HEADING_RE.match(stripped) or stripped.startswith(">"):
            if not stripped:
                table_headers = []
            continue

        if stripped.startswith("|"):
            nxt = body_lines[i + 1].strip() if i + 1 < len(body_lines) else ""
            if SEP_ROW_RE.match(nxt):
                table_headers = [c.strip() for c in stripped.strip("|").split("|")]
                continue
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            row_label = cells[0] if cells else ""
            row_is_val_only = bool(VALUATION_ONLY_KW_RE.search(row_label))
            for idx, cell in enumerate(cells):
                if not _cell_has_fin_num(cell, is_col_after_first=(idx > 0)):
                    continue
                hdr = table_headers[idx] if idx < len(table_headers) else ""
                ctx = f"{row_label} {hdr} {cell}"
                if SINGLE_QUARTER_KW_RE.search(hdr):
                    has_sq = True
                elif SINGLE_QUARTER_KW_RE.search(cell):
                    if FIN_NUM_UNIT_RE.search(cell):
                        if _prose_num_scopes(cell)[0]:
                            has_sq = True
                    elif not CUM_SCOPE_KW_RE.search(cell):
                        has_sq = True
                elif SINGLE_QUARTER_KW_RE.search(row_label) and not CUM_SCOPE_KW_RE.search(hdr) and not CUM_YOY_KW_RE.search(hdr):
                    has_sq = True
                if CUM_YOY_KW_RE.search(ctx):
                    has_cum_yoy = True
                if _cell_has_operating_num(cell, is_col_after_first=(idx > 0)):
                    hdr_is_val_only = bool(VALUATION_ONLY_KW_RE.search(hdr))
                    if not row_is_val_only and not hdr_is_val_only:
                        if TTM_KW_RE.search(hdr) or TTM_KW_RE.search(row_label) or (
                            TTM_KW_RE.search(cell) and not VALUATION_ONLY_KW_RE.search(cell)
                        ):
                            has_ttm = True
                    if SEMI_SCOPE_KW_RE.search(ctx):
                        has_semi = True
                    if ANNUAL_SCOPE_KW_RE.search(ctx):
                        has_annual = True
                for gname, gre in QUALITY_DIM_RES:
                    if gre.search(ctx):
                        hit_groups.add(gname)
            continue

        table_headers = []
        if FIN_NUM_UNIT_RE.search(line):
            sq, cum = _prose_num_scopes(line)
            if sq:
                has_sq = True
            if cum:
                has_cum_yoy = True
            if _prose_has_operating_scope(line, TTM_KW_RE, reject_valuation=True):
                has_ttm = True
            if _prose_has_operating_scope(line, SEMI_SCOPE_KW_RE):
                has_semi = True
            if _prose_has_operating_scope(line, ANNUAL_SCOPE_KW_RE):
                has_annual = True
            for gname, gre in QUALITY_DIM_RES:
                if gre.search(line):
                    hit_groups.add(gname)

    missing = []
    if period_kind == "quarterly":
        if not has_sq:
            missing.append("单季尺度定量实证（单季/本季/Q1-Q4 + 数值）")
        if not has_ttm:
            missing.append("近 4 季滚动（TTM）经营定量实证（TTM/近4季/近12月 + 营收/利润/现金流等经营数值，估值倍数不计）")
    elif period_kind == "semiannual":
        if not has_semi and not has_sq:
            missing.append("半年度尺度定量实证（上半年/半年度/H1 + 数值）")
        if not has_ttm:
            missing.append("拼接去年下半年 TTM 经营定量实证（TTM/近12月/近4季 + 经营数值，估值倍数不计）")
    else:  # annual
        if not has_annual:
            missing.append("年报全年尺度定量实证（全年/年度/FY20xx + 数值）")

    if not has_cum_yoy:
        missing.append("同比/前两年年报对照定量实证（同比/YoY/前两年年报/累计 + 数值）")
    if len(hit_groups) < 2:
        missing.append(f"核心质量维度定量不足（仅命中 {len(hit_groups)} 组，须 ≥2 组：毛利率/核心利润/经营现金流/自由现金流）")
    if _find_blank_pnl_tables(body_lines):
        missing.append("核心财务指标表关键营收/利润行全为空或占位符「—」（严禁空表通过质检，请先核查 bundle.json 与预计算输出）")

    dims_str = "/".join(sorted(hit_groups))
    if missing:
        add("FAIL", "Q1", "三层滚动定量实证不足：" + "；".join(missing))
    elif period_kind == "semiannual":
        add("PASS", "Q1", f"半年报/中报口径（半年度 + 拼接 TTM + 同比对照）定量实证齐备（覆盖 {dims_str}）")
    elif period_kind == "annual":
        add("PASS", "Q1", f"年报口径（全年 FY 即 TTM + 同比/前两年对照）定量实证齐备（覆盖 {dims_str}）")
    else:
        add("PASS", "Q1", f"三层滚动（1Q 单季 + 4Q TTM + 同比/前两年对照）定量实证齐备（覆盖 {dims_str}）")


def _iter_non_fenced(lines):
    """遍历不在 ``` / ~~~ 围栏代码块内的 (0-based 索引, 原行)。"""
    fence = None
    for i, raw in enumerate(lines):
        m = FENCE_RE.match(raw.lstrip())
        if m:
            marker = m.group(1)[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            continue
        if fence is None:
            yield i, raw


def check_q2(lines, add):
    """Q2：一手溯源实质门（正文禁穿插裸行号/原始文件名/[call ...]；全部定位统一放文末资料节且 ≥1 处实证）。"""
    tail_excluded = set()
    _, src_i, src_j = _sources_section(lines)
    if src_i != -1:
        tail_excluded.update(range(src_i, src_j))
    for i, line in enumerate(lines):
        if DISCLAIMER_HEADING_RE.match(line):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("## "):
                j += 1
            tail_excluded.update(range(i, j))

    inline_hits = []
    for idx, line in _iter_non_fenced(lines):
        if idx in tail_excluded:
            continue
        for pat in (LINE_ANCHOR_RE, BODY_RAW_FILE_RE, CALL_RE):
            m = pat.search(line)
            if m:
                inline_hits.append((idx + 1, m.group(0)))
                break
    if inline_hits:
        ln, tok = inline_hits[0]
        add(
            "FAIL",
            "Q2",
            f"正文检出 {len(inline_hits)} 处裸引用定位（首处第 {ln} 行命中「{tok}」），"
            "请将数据引用定位全部移至文末「资料链接与自算留痕」节",
        )
        return

    excluded = set()
    for i, line in enumerate(lines):
        if re.match(r"^#{2,3}\s+.*(?:判断[—\-与]证伪|证伪条件|接下来要盯|沉默登记|没答完)", line):
            _, end_j = _heading_section_range(lines, i)
            excluded.update(range(i, end_j))

    hits = 0
    for idx, line in _iter_non_fenced(lines):
        if idx in excluded or "最大的未答之问" in line:
            continue
        if LINE_ANCHOR_RE.search(line):
            hits += 1
        elif FILING_CARRIER_RE.search(line) and FILING_SECTION_RE.search(line):
            hits += 1
        elif CALL_RE.search(line):
            hits += 1
    if hits:
        add("PASS", "Q2", f"一手原文/电话会出处锚点齐备且定位全部后置文末（检出 {hits} 处）")
    else:
        add("FAIL", "Q2", "缺少一手溯源锚点（须在文末资料定位节附财报原文 L行号/第X行、[call ...] 定位，或在正文自然引用具体报表章节/附注名）")


def _extract_silence_blocks(lines):
    """提取所有沉默/未答跟踪段落（优先专用小节或粗体沉默块，不让证伪表顶包沉默登记）。"""
    dedicated = []
    for i, line in enumerate(lines):
        if HEADING_RE.match(line) and SILENCE_HEADING_RE.search(line) and "证伪" not in line:
            a, b = _heading_section_range(lines, i)
            dedicated.append(lines[a:b])
    if dedicated:
        return dedicated

    bold_blocks = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if BOLD_SILENCE_RE.match(line):
            blk = []
            tail = re.sub(r"^\s*\*\*[^*\n]+\*\*\s*[：:]?\s*", "", line).strip()
            if tail:
                blk.append(tail)
            k = i + 1
            while k < n:
                nxt = lines[k]
                if HEADING_RE.match(nxt) or re.match(r"^\s*---+\s*$", nxt):
                    break
                if re.match(r"^\s*\*\*[^*\n]+\*\*", nxt):
                    break
                blk.append(nxt)
                k += 1
            bold_blocks.append(blk)
            i = k
            continue
        i += 1
    if bold_blocks:
        return bold_blocks

    combined = []
    for i, line in enumerate(lines):
        if HEADING_RE.match(line) and SILENCE_HEADING_RE.search(line):
            a, b = _heading_section_range(lines, i)
            # 跳过内嵌的「证伪」子节与证伪表格
            filtered = []
            k = a
            in_falsify_table = False
            while k < b:
                if HEADING_RE.match(lines[k]) and "证伪" in lines[k]:
                    _, sub_b = _heading_section_range(lines, k)
                    k = sub_b
                    in_falsify_table = False
                    continue
                cur = lines[k].lstrip()
                if cur.startswith("|"):
                    nxt_line = lines[k + 1] if k + 1 < b else ""
                    if SEP_ROW_RE.match(nxt_line):
                        hdrs = [c.strip() for c in cur.strip().strip("|").split("|")]
                        in_falsify_table = any(FALSIFY_HDR_RE.search(h) for h in hdrs)
                    if in_falsify_table:
                        k += 1
                        continue
                else:
                    in_falsify_table = False
                filtered.append(lines[k])
                k += 1
            combined.append(filtered)
    return combined


def check_q3(lines, add):
    """Q3：沉默与未解闭环门（须存在非空沉默/未答登记节，且不得只写空洞的「数据不足」）。"""
    blocks = _extract_silence_blocks(lines)
    if not blocks:
        add("FAIL", "Q3", "缺少沉默登记或未答之问节（须含「沉默登记」「未答之问」或「没答完」节）")
        return

    content_lines = []
    for blk in blocks:
        i, n = 0, len(blk)
        while i < n:
            line = blk[i]
            stripped = line.strip()
            if not stripped or HEADING_RE.match(stripped) or stripped.startswith(">"):
                i += 1
                continue
            if stripped.startswith("|"):
                nxt = blk[i + 1].strip() if i + 1 < n else ""
                if SEP_ROW_RE.match(nxt):
                    i += 2
                    continue
                if SEP_ROW_RE.match(stripped):
                    i += 1
                    continue
                cells = [c.strip() for c in stripped.strip("|").split("|")]
                if all(DASH_EMPTY_CELL_RE.match(c) for c in cells) or (
                    len(cells) >= 2 and all(DASH_EMPTY_CELL_RE.match(c) for c in cells[1:])
                ):
                    i += 1
                    continue
            else:
                cleaned_bullet = re.sub(r"^(?:[-*+]|\d+[.)])\s*", "", stripped).strip()
                if DASH_EMPTY_CELL_RE.match(cleaned_bullet):
                    i += 1
                    continue
            content_lines.append(stripped)
            i += 1

    if not content_lines:
        add("FAIL", "Q3", "沉默与未答之问节为空（仅有标题或表头），无实质登记（无异常须显式写「本期无」）")
        return

    for line in content_lines:
        if line.startswith("|"):
            cells = [c.strip(" 。；，,、—-") for c in line.strip("|").split("|")]
            if any(c == "数据不足" for c in cells):
                add("FAIL", "Q3", "沉默/未答之问不得仅写「数据不足」敷衍，须说明缺何信息与补查路径")
                return
        else:
            cleaned = re.sub(r"^(?:[-*+]|\d+[.)])\s*", "", line).strip(" 。；，,、—-")
            if cleaned in ("数据不足", "问题：数据不足", "问题: 数据不足"):
                add("FAIL", "Q3", "沉默/未答之问不得仅写「数据不足」敷衍，须说明缺何信息与补查路径")
                return

    add("PASS", "Q3", f"沉默与未答闭环登记完整（{len(content_lines)} 条实质记录）")


def check_f2(charts_exists, add, charts_optional=True):
    """F2：按需配图门（未传 --charts 时不阻断；仅显式传 --charts 且缺失/为空时 FAIL）。"""
    if charts_exists:
        add("PASS", "F2", "配图评审清单存在且非空")
    elif charts_optional:
        add("SKIP", "F2", "无配图清单（按需配图，未传 --charts 不阻断）")
    else:
        add("FAIL", "F2", "显式指定的配图评审清单缺失或为空（--charts）")


def check_f3(lines, add, h8_mode="local"):
    """F3：资料链接/自算留痕节（cloud 模式走双正证据制，local 模式要求 .py 留痕）。"""
    sec_src, i, j = _sources_section(lines)
    if h8_mode == "skip":
        body = "\n".join(lines[i + 1:j]) if i != -1 else ""
        if not body.strip():
            add("FAIL", "F3", "F3 缺自算留痕/手算台账（无「资料链接/手算台账/自算留痕」节或该节为空）")
            return
        if any(r.search(body) for r in F3_LEDGER_RES):
            add("PASS", "F3", "含手算台账正证据（rules 引用 / bc 记录 / 手算台账）")
            return
        scripts = F3_PYSCRIPT_RE.findall(body)
        if scripts:
            bad_scripts = [s for s in scripts if s.rsplit("/", 1)[-1] not in CLOUD_ALLOWED_SCRIPTS]
            if bad_scripts:
                name = bad_scripts[0].rsplit("/", 1)[-1]
                add("FAIL", "F3", f"F3 云端模式不得引用未上云脚本：{name}（仅允许 calc_verify.py 实算留痕或手算台账）")
                return
            body_no_dates = F3_DATE_RE.sub("", body)
            if F3_CALC_CMD_RE.search(body) and F3_FORMULA_RE.search(body_no_dates):
                add("PASS", "F3", "含 calc_verify.py 实算留痕（命令+可复核算式）")
                return
            add("FAIL", "F3", "F3 引用 calc_verify.py 但缺少可执行命令（含输入 JSON/参数）或可复核算式，不算正证据")
            return
        add("FAIL", "F3", "F3 缺自算留痕/手算台账（须有 rules-*.md / .bc / 「手算台账」或 calc_verify.py 命令+算式；"
                          "「本稿无脚本参与」「以人工计算为准」这类话不算正证据）")
        return
    has_py_evidence = any(
        F3_PYSCRIPT_RE.search(line) and not F3_DENIAL_RE.search(line)
        for line in sec_src.splitlines()
    )
    if has_py_evidence:
        add("PASS", "F3", "资料链接节含 .py 自算留痕")
    else:
        add("FAIL", "F3", "资料链接节未见有效 .py 路径或 calc_verify.py 自算留痕")


def check_w1(text, add, *, is_html=False, code="W1"):
    """W1：英文缩写与内部编号首现释义非阻断告警（PASS/WARN）。"""
    hits = _RL.scan_unexplained_abbreviations(text, is_html=is_html)
    if not hits:
        add("PASS", code, "常见英文缩写与内部编号首现释义规范（0 处裸现）")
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


def check_w2(text, add, *, is_html=False, code="W2"):
    """W2：中文 STE 100% 简洁主动表达非阻断告警（PASS/WARN）。"""
    _RL.check_w2_ste(text, add, is_html=is_html, code=code)


def check(md_text, charts_exists=False, skip_fieldwork=False, md_path=None, transcripts_dir=None,
          skip_h8=False, h8_mode="local", charts_optional=True):
    """跑全部断言，返回 [(编号, 状态, 说明)]，状态 ∈ PASS/FAIL/SKIP/WARN。"""
    clean_text = _strip_html_comments(md_text)
    lines = clean_text.splitlines()
    results = []

    def add(status, code, desc):
        results.append((code, status, desc))

    concl, ci, cj, is_v4_concl = _conclusion_section(lines)
    sec_lines = lines[ci + 1:cj] if ci != -1 else []
    judged = [l for l in sec_lines if re.match(r"^\s*\d+\.\s", l)]

    check_h1(lines, add)
    check_h3(judged, add, min_items=2 if is_v4_concl else 3)
    check_h4(concl, add)
    check_h5(lines, add)
    check_h7(lines, judged, add)
    check_h8(clean_text, md_path, transcripts_dir, skip_h8, add, h8_mode=h8_mode)
    check_q1(lines, add, md_path=md_path)
    check_q2(lines, add)
    check_q3(lines, add)
    check_w1(md_text, add)
    check_w2(md_text, add)

    if skip_fieldwork:
        for code in ("F2", "F3"):
            add("SKIP", code, "--skip-fieldwork 跳过配图与自算留痕检查")
    else:
        check_f2(charts_exists, add, charts_optional=charts_optional)
        check_f3(lines, add, h8_mode=h8_mode)

    return results
