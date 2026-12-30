#!/usr/bin/env python3
"""电话会转写期间/头部的共用解析模块（accept_report.py 与 check_transcripts.py 共用）。

期间口径（2026-11-30 统一）：支持 `YYYYQn` / `YYYYH[12]` / `YYYYFY`，大小写不敏感，
归一输出统一大写（`2026Q3` / `2026H1` / `2025FY`）。主稿文件名认
`{期间}_transcript.md` 与 `{期间}_transcript_L1.md`（官方一手转写；同期两者并存时 `_L1` 优先），
带 `_src2` / `_src3` / `_summary` / `_zh` / `_ir` 等后缀的一律算辅助源，辅助源不得顶替主稿。

头部格式（2026-12-01 放宽，纯标准库正则、不引 yaml）：前 HEADER_MAX_LINES(=12) 行内找四项字段，两种写法都认——
① 无围栏：可选 `# ` 标题行之后、到首个空行为止的 `Key: Value` 行；② 标准 `---` YAML Frontmatter 块（首行 `---` 到闭合 `---`）。
四项必填（来源 / URL / 拉取日 / 层级）校验规则不变。
"""
import re

# 期间：YYYY + Q1-4 / H1-2 / FY 或 FY + YYYY + 可选 Q1-4/H1-2；前后不能紧邻字母数字/冲突标识
PERIOD_RE = re.compile(
    r"(?<![A-Za-z0-9])[Ff][Yy]\s*(\d{4})(?:\s*(?:[Qq]\s*([1-4])|[Hh]\s*([12])))?(?![A-Za-z0-9])"
    r"|(?<![Ff][Yy])(?<!\d)(\d{4})\s*(?:[Qq]\s*([1-4])|[Hh]\s*([12])|([Ff][Yy]))(?!\d)"
)
# 主稿 = 文件名恰为 {期间}[_YYYY-MM-DD]_transcript.md 或 ..._transcript_L1.md（官方一手转写）
MAIN_TRANSCRIPT_RE = re.compile(
    r"^(?:[Ff][Yy]\d{4}(?:[Qq][1-4]|[Hh][12])?|\d{4}(?:[Qq][1-4]|[Hh][12]|[Ff][Yy]))(?:_\d{4}-\d{2}-\d{2})?_transcript(?:_L1)?\.md$"
)
L1_SUFFIX = "_L1.md"
# 必须是「层级: L3」这类带标签写法，正文「引文须标来源层级」不算；
# 值域只认 L1/L3 与两个已登记标记（待重抓 / 未取得）
LEVEL_RE = re.compile(r"层级\s*(?:[:：|｜]|\s)\s*(L\s*\d+(?:\.\d+)?|待重抓|未取得)")
HEADER_FIELDS = {
    "来源": re.compile(r"来源"),
    "URL": re.compile(r"URL|https?://", re.I),
    "拉取日": re.compile(r"拉取"),
    "层级": re.compile(r"层级\s*(?:[:：|｜]|\s)\s*(?:L\s*\d|待重抓|未取得)"),
}
HEADER_MAX_LINES = 12
FRONTMATTER_RE = re.compile(r"^---\s*$")  # YAML Frontmatter 围栏行
BODY_TRANSCRIPT_START_RE = re.compile(
    r"^\s*(?:[#*>\-\s]*)(?:"
    r"prepared\s+remarks|(?:call|corporate|company)\s+participants|presentation\b|"
    r"operator\s*[:：]|questions?\s*(?:&|and)\s*answers?|Q\s*&\s*A\b|管理[层層](?:发言|發言)|"
    r"good\s+(?:morning|afternoon|evening)[,\s]+(?:everyone[,\s]+)?welcome\s+to\b|"
    r"director\s+of\s+investor\s+relations\b"
    r")",
    re.I | re.M,
)
_PAYWALL_RE = re.compile(
    r"Upgrade\s+to\s+unlock|Subscribe\s+to\s+read|Subscribe\s+to\s+continue|"
    r"Unlock\s+full\s+transcript|Sign\s+up\s+to\s+read\s+the\s+full\s+transcript|"
    r"Already\s+have\s+a\s+subscription\?\s*Sign\s+in|Already\s+premium\?\s*Sign\s+in|"
    r"finance\.yahoo\.com/plus/select-plan",
    re.I,
)
_ERROR_PAGE_PATTERNS = (
    (re.compile(r"Target URL returned error (?:40[134]|429|50\d)|403:\s*Forbidden", re.I), "HTTP 403/错误响应"),
    (
        re.compile(
            r"Title:\s*Just a moment|Performing security verification|"
            r"protect against malicious bots|challenges\.cloudflare\.com|Verify you are human",
            re.I,
        ),
        "Cloudflare/反爬安全校验拦截",
    ),
    (re.compile(r"Access Denied", re.I), "Access Denied 拒绝访问"),
    (_PAYWALL_RE, "付费墙拦截"),
)
_NAV_LINK_LINE_RE = re.compile(r"^\s*(?:[*+-]|\d+\.)\s+\[[^\]]+\]\(https?://", re.I)
_NAV_NOISE_LINE_RE = re.compile(
    r"(?:oops,\s*something\s+went\s+wrong|trending\s+tickers|skip\s+to\s+(?:navigation|main)|^\s*premium\s*$)",
    re.I,
)


def _substantive_chars(chunk):
    """统计剔除空行、导航链接与常见页头噪声后的有效非空白字符数。"""
    total = 0
    for ln in (chunk or "").splitlines():
        s = ln.strip()
        if not s:
            continue
        if _NAV_LINK_LINE_RE.match(ln) or _NAV_NOISE_LINE_RE.search(ln):
            continue
        total += len("".join(s.split()))
    return total


def _body_after_header(text):
    """跳过顶部元数据头（YAML Frontmatter 或无围栏 Key: Value 头），返回正文文本。"""
    lines = text.splitlines()
    if lines and FRONTMATTER_RE.match(lines[0]):
        limit = min(len(lines), HEADER_MAX_LINES)
        end = next((i for i in range(1, limit) if FRONTMATTER_RE.match(lines[i])), limit)
        return "\n".join(lines[end + 1:])
    for idx, ln in enumerate(lines[:10]):
        if idx > 0 and not ln.strip():
            return "\n".join(lines[idx + 1:])
    return text


def detect_error_page(text):
    """识别反爬/HTTP 错误/付费墙拦截页；不再因出现单句开场白就短电路放行被截断页面。"""
    body = _body_after_header(text or "")
    start_m = BODY_TRANSCRIPT_START_RE.search(body)
    hits = []
    for rx, label in _ERROR_PAGE_PATTERNS:
        m = rx.search(body)
        if not m:
            continue
        if label == "付费墙拦截":
            slice_start = start_m.start() if (start_m and start_m.start() < m.start()) else 0
            if _substantive_chars(body[slice_start:m.start()]) < 1500:
                hits.append(label)
        else:
            if (not start_m) or _substantive_chars(body[start_m.start():]) < 1500:
                hits.append(label)
    return " / ".join(hits) if hits else None


def main_transcript_rank(name):
    """主稿内部排序键：`_L1` 官方转写 0 < 无后缀主稿 1 < 辅助源 2。"""
    if not MAIN_TRANSCRIPT_RE.match(name):
        return 2
    return 0 if name.endswith(L1_SUFFIX) else 1


def split_main_aux(files):
    """把一组转写文件分成 (主稿, 辅助源)；主稿按 `_L1` 优先排序，辅助源按文件名排序。"""
    mains = sorted((f for f in files if MAIN_TRANSCRIPT_RE.match(f.name)),
                   key=lambda f: (main_transcript_rank(f.name), f.name))
    auxes = sorted((f for f in files if not MAIN_TRANSCRIPT_RE.match(f.name)), key=lambda f: f.name)
    return mains, auxes


def _canonical(m):
    if m.group(1):
        year, q, h = m.group(1), m.group(2), m.group(3)
    else:
        year, q, h = m.group(4), m.group(5), m.group(6)
    if q:
        return f"{year}Q{q}"
    if h:
        return f"{year}H{h}"
    return f"{year}FY"


def norm_period(s):
    """'2026q3' → '2026Q3'；'2026h1' → '2026H1'；'2025fy' → '2025FY'；不合规返回 None。"""
    m = PERIOD_RE.search(s or "")
    return _canonical(m) if m else None


def find_periods(s):
    """返回字符串里出现的全部期间（归一后，按出现顺序）。"""
    return [_canonical(m) for m in PERIOD_RE.finditer(s or "")]


def header_block(text):
    """头部文本：前 HEADER_MAX_LINES 行内找四项字段。

    ① 首行 `---`（YAML Frontmatter）→ 取到闭合 `---`（不含围栏行；12 行内没闭合就取到第 12 行）；
    ② 否则：可选 `# ` 大标题行之后、到首个空行为止的前 HEADER_MAX_LINES 行（无围栏老格式）。
    """
    lines = text.splitlines()
    if lines and FRONTMATTER_RE.match(lines[0]):
        limit = min(len(lines), HEADER_MAX_LINES)
        end = next((i for i in range(1, limit) if FRONTMATTER_RE.match(lines[i])), limit)
        return "\n".join(lines[1:end])
    start = 1 if lines and lines[0].startswith("# ") else 0
    block = []
    for line in lines[start:]:
        if not line.strip():
            break
        block.append(line)
        if len(block) >= HEADER_MAX_LINES:
            break
    return "\n".join(block)


def header_missing_fields(text):
    """头部缺哪些字段（空列表 = 来源/URL/拉取日/层级 四项齐全）。"""
    block = header_block(text)
    return [name for name, rx in HEADER_FIELDS.items() if not rx.search(block)]


def parse_header(text):
    """返回 (层级, 缺字段列表)。层级取 '层级: Lx' 的值；待重抓/未取得原样输出；无则 'L?'。"""
    block = header_block(text)
    missing = [name for name, rx in HEADER_FIELDS.items() if not rx.search(block)]
    m = LEVEL_RE.search(block)
    if not m:
        return "L?", missing
    val = m.group(1)
    if val in ("待重抓", "未取得"):
        return val, missing
    return "L" + val.lstrip("L ").strip(), missing
