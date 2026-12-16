#!/usr/bin/env python3
"""3R 报告断言共用层：T2–T3 + S1–S5 + V1 + Q1–Q3 + W1 的唯一判据实现（纯标准库，Python 3.10+ 兼容）。

本模块供 `lint_report.py` 与测试直接调用。
判据源自 `skills/3r-framework/SKILL.md` v3.0 规则（时间尺度、十项核心骨架、
提价权实质门 Q1、People 资本配置实绩门 Q2、证伪闭环门 Q3、术语首现告警 W1 与报告结构/估值留痕）。

对外契约：
    check(md_text, mode="cloud") -> [(code, status, desc), ...]
    - mode: "cloud"（无脚本路由，V1 走正证据制且禁 *.py）
            或 "local"（本地路由，V1 认脚本输出留痕或手算台账）
    - status: "PASS" | "FAIL" | "SKIP" | "WARN"
"""
import importlib.util
import re
import sys
from pathlib import Path


def _load_market_specs():
    alias = "r3_market_specs"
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

HEADING_RE = _RL.HEADING_RE
HEADING_2_4_RE = re.compile(r"^#{2,4}\s+(.*)$")
SEP_ROW_RE = _RL.SEP_ROW_RE

# ---- T2：单季标签财务数字占比（WARN 提醒，不阻断） ----
T2_MAX_RATIO = 0.15
QUARTER_LABEL_RE = re.compile(r"本季|单季|(?<![A-Za-z])Q[1-4](?![0-9])", re.IGNORECASE)
FIN_NUM_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9.])"
    r"[+\-−]?\d+(?:,\d{3})*(?:\.\d+)?"
    r"\s*(?:%|‰|pp|个百分点|亿元|亿|万元|万|千元|千|元/股|港元/股|美元/股|元|港元|美元|CNY|HKD|USD|RMB|倍|x|X|PE|PB|PS|EV)"
    r"(?![A-Za-z0-9])"
)
FIN_TABLE_NUM_RE = re.compile(r"^[+\-−]?\d+(?:,\d{3})*(?:\.\d+)?$")
YEAR_ONLY_RE = re.compile(r"^(?:199\d|20[0-3]\d)$")

# ---- T3：十年序列期数 ----
T3_MIN_YEARS = 5
YEAR_TOKEN_RE = re.compile(r"(?<!\d)(199\d|20[0-3]\d)(?!\d|-\d{2}-\d{2}|/\d{2}/\d{2})")

# ---- S1：无投资建议结论词（豁免卖出三线制度术语与规则声明）----
S1_EXEMPT_RES = (
    re.compile(r"SELL\s*触发(?:线|条件)"),
    re.compile(r"(?:不给|禁给|禁止给出|不做|不构成|无)[^。；\n]{0,16}(?:BUY|SELL|审慎持有|建议买入|建议卖出)"),
    re.compile(r"BUY\s*/\s*SELL(?:\s*/\s*审慎持有)?\s*(?:判定权|结论权)"),
)
S1_FORBIDDEN_RE = re.compile(
    r"(?<![A-Za-z])(?:BUY|SELL)(?![A-Za-z])"
    r"|审慎持有|强烈推荐|建议买入|建议卖出|维持买入|维持卖出|给予买入|给予卖出"
    r"|(?:投资评级|综合评级|评级|结论)\s*[:：]\s*(?:买入|卖出|持有|增持|减持|推荐|BUY|SELL|HOLD)"
)

# ---- S4：元话语标签与正文零裸定位 ----
S4_META_RE = re.compile(r"结论先行|先说结论|值得强调的是")
S4_LINE_ANCHOR_RE = re.compile(r"(?<![A-Za-z0-9])L[1-9]\d+(?!\.\d|[A-Za-z0-9])|第\s*[1-9]\d*\s*行")
S4_RAW_FILE_RE = re.compile(r"[A-Za-z0-9_\-\u4e00-\u9fff]+\.(?:txt|htm|html|pdf)\b", re.IGNORECASE)
S4_CALL_RE = re.compile(r"\[call\s+([^\]]+)\]")
FENCE_RE = re.compile(r"^(```+|~~~+)")

# ---- S5：传统研报黑名单章节 ----
S5_BLACKLIST_RE = re.compile(r"公司概况|核心竞争力")

# ---- V1：估值留痕门 ----
V1_TITLE_RE = re.compile(r"附录.*(?:估值|复核|留痕)|估值计算与复核留痕")
PYSCRIPT_RE = _RL.PYSCRIPT_RE
V1_LEDGER_MARKER_RE = re.compile(
    r"手算台账|valuation-params\.md|heavy-asset-g3\.md|g3-valuation\.md|[A-Za-z0-9_./\-]*[A-Za-z0-9_]\.bc\b"
)
V1_FORMULA_RE = re.compile(r"\d+(?:\.\d+)?\s*[×÷*/+\-−=]\s*\d+")
V1_LOCAL_SCRIPT_RE = re.compile(
    r"dcf_scenario\.py|g3_valuation\.py|implied_growth_revalue\.py|pricing_power\.py|[A-Za-z0-9_./\-]*[A-Za-z0-9_]\.py\b"
)

# ---- Q1：提价权实质门 ----
Q1_TOPIC_RE = re.compile(r"提价权|定价权")
Q1_HEADING_RE = re.compile(r"提价权|定价权|(?<![A-Za-z0-9])B3(?![0-9])")
Q1_VERDICT_RE = re.compile(r"(?:[ABC]\s*级|✅✅|行业豁免|管制核价|不适用)")
Q1_EVIDENCE_KW_RE = re.compile(r"毛利率|毛销差|SG&A|ASP|吨价|客单价|单价|净息差|费率")
Q1_NUM_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|pp|个百分点|元|港元|美元|CNY|HKD|USD|倍|次)")
LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")

# ---- Q2：Right People 资本配置实绩门（含反单季退化门） ----
Q2_TITLE_RE = re.compile(r"Right\s*People", re.I)
Q2_CAP_ALLOC_RE = re.compile(r"分红|派息|回购|留存|CapEx|资本开支|SBC|增发")
Q2_MIN_NUMBERS = 2
Q2_QUARTER_RE = re.compile(
    r"本季|单季|当季|第[一二三四1-4]季度|(?<![A-Za-z])Q[1-4](?![0-9])",
    re.IGNORECASE,
)
Q2_MULTI_YEAR_RE = re.compile(
    r"(?:十年|10\s*年|多年|历年|累计|全窗|长周期|近\s*[3-9]\s*年|近\s*1\d\s*年|20\d{2}\s*[–—\-~→至]\s*20\d{2})"
)
Q2_LABEL_PREFIX_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])?\s*\*{0,2}P[12][^：:\n]{0,60}[：:]\s*")

# ---- Q3：证伪闭环门 ----
Q3_SECTION_RE = re.compile(r"证伪")
Q3_ID_RE = re.compile(r"(?<![A-Za-z0-9])H[1-5](?![0-9])")
Q3_THRESHOLD_RE = re.compile(
    r"(?:[<≤>≥]|低于|高于|下破|跌破|大于|小于|超过|下滑超?|下降超?|回撤超?)\s*\d+(?:\.\d+)?"
    r"(?:\s*(?:%|pp|个百分点|亿元|亿|元|港元|美元|CNY|HKD|USD|倍|x|X))?"
    r"|\d+(?:\.\d+)?\s*(?:%|pp|个百分点|亿元|亿|元|港元|美元|CNY|HKD|USD|倍|x|X)"
)
Q3_TIME_RE = re.compile(
    r"(?:20\d{2}|FY\s*\d{2,4})(?:H[12]|Q[1-4])?"
    r"|年报|季报|半年报|年度|季度|半年|股东会|(?<![A-Za-z])Q[1-4](?![0-9])"
)

_find_section = _RL.find_heading_section


def _extract_line_fin_numbers(line):
    """提取单行中的财务数字，返回 [(is_quarterly, raw_str), ...]。"""
    stripped = line.strip()
    if not stripped or SEP_ROW_RE.match(stripped) or HEADING_RE.match(stripped):
        return []

    found = []

    if stripped.startswith("|"):
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        row_has_q = bool(cells and QUARTER_LABEL_RE.search(cells[0]))
        for idx, cell in enumerate(cells):
            if idx == 0 and (cell == "#" or re.fullmatch(r"\d+", cell)):
                continue
            unit_matches = list(FIN_NUM_UNIT_RE.finditer(cell))
            if unit_matches:
                for m in unit_matches:
                    before = cell[max(0, m.start() - 16):m.start()]
                    after = cell[m.end():min(len(cell), m.end() + 8)]
                    is_q = row_has_q or bool(QUARTER_LABEL_RE.search(before) or QUARTER_LABEL_RE.search(after))
                    found.append((is_q, m.group(0)))
            elif idx > 0 and FIN_TABLE_NUM_RE.match(cell) and not YEAR_ONLY_RE.match(cell):
                found.append((row_has_q, cell))
        return found

    for m in FIN_NUM_UNIT_RE.finditer(line):
        before = line[max(0, m.start() - 16):m.start()]
        after = line[m.end():min(len(line), m.end() + 8)]
        is_q = bool(QUARTER_LABEL_RE.search(before) or QUARTER_LABEL_RE.search(after))
        found.append((is_q, m.group(0)))
    return found


def check_t2(lines, add):
    """T2：带「本季/单季/Q1-Q4」邻近标签的财务数字 ÷ 全文财务数字总数 ≤ 15%（超标只作 WARN 提醒）。"""
    total = 0
    quarterly = 0
    for line in lines:
        for is_q, _ in _extract_line_fin_numbers(line):
            total += 1
            if is_q:
                quarterly += 1

    if total == 0:
        add("WARN", "T2", "全文未检出定量财务数字，跳过单季标签数字占比检验")
        return

    ratio = quarterly / total
    if ratio <= T2_MAX_RATIO:
        add("PASS", "T2", f"单季标签财务数字 {quarterly}/{total}（{ratio:.1%} ≤ 15%）")
    else:
        add("WARN", "T2", f"单季标签财务数字 {quarterly}/{total}（{ratio:.1%} > 15%，提醒控制季报噪声占比）")


def _excluded_line_indices(lines, *title_res):
    """收集匹配任一章节标题正则的整节行索引集合，供 T3/Q1 排除非目标节污染。"""
    excluded = set()
    for pat in title_res:
        for i, line in enumerate(lines):
            m = HEADING_RE.match(line)
            if not m:
                continue
            level = len(m.group(1))
            if pat.search(m.group(2)):
                j = i + 1
                while j < len(lines):
                    nm = HEADING_RE.match(lines[j])
                    if nm and len(nm.group(1)) <= level:
                        break
                    j += 1
                excluded.update(range(i, j))
    return excluded


def check_t3(lines, add):
    """T3：正文单一连续定量数据表或序列中年份覆盖 ≥ 5 个不同年度（防止跨表零散未来年份拼凑）。"""
    excluded = _excluded_line_indices(lines, Q3_SECTION_RE, V1_TITLE_RE)
    best_years = set()

    def _consider(candidate):
        nonlocal best_years
        if len(candidate) > len(best_years):
            best_years = candidate

    table_years = set()
    in_table = False
    for idx, line in enumerate(lines):
        if idx in excluded:
            if in_table:
                _consider(table_years)
                table_years = set()
                in_table = False
            continue
        stripped = line.strip()
        if stripped.startswith("|") or (in_table and SEP_ROW_RE.match(stripped)):
            in_table = True
            if not SEP_ROW_RE.match(stripped):
                table_years.update(YEAR_TOKEN_RE.findall(stripped))
        else:
            if in_table:
                _consider(table_years)
                table_years = set()
                in_table = False
            if stripped and _extract_line_fin_numbers(stripped):
                _consider(set(YEAR_TOKEN_RE.findall(stripped)))
    if in_table:
        _consider(table_years)

    if len(best_years) >= T3_MIN_YEARS:
        ordered = sorted(best_years)
        add("PASS", "T3", f"定量表/序列覆盖 {len(ordered)} 个年度（{ordered[0]}–{ordered[-1]}，≥5 年）")
    else:
        ordered = sorted(best_years)
        listed = "、".join(ordered) if ordered else "无"
        add("FAIL", "T3", f"定量表/序列仅覆盖 {len(ordered)} 个年度（{listed}，<5 年）")


def _mask_s1_exemptions(line):
    cleaned = line
    for pat in S1_EXEMPT_RES:
        cleaned = pat.sub("", cleaned)
    return cleaned


def check_s1(lines, add):
    """S1：无投资建议结论词（只给区间不给结论；豁免卖出三线制度术语）。"""
    hits = []
    for idx, line in enumerate(lines, start=1):
        cleaned = _mask_s1_exemptions(line)
        m = S1_FORBIDDEN_RE.search(cleaned)
        if m:
            hits.append((idx, m.group(0), line.strip()))
    if hits:
        ln, tok, txt = hits[0]
        add("FAIL", "S1", f"检出投资建议结论词 {len(hits)} 处，首处第 {ln} 行命中「{tok}」：{txt[:60]}")
    else:
        add("PASS", "S1", "无投资建议结论词（遵守只给区间不给结论）")


def check_s2(md_text, add):
    """S2：买卖区间与卖出三线齐备（买入区间 + 卖出三线及其三要素）。"""
    missing = []
    if "买入区间" not in md_text:
        missing.append("买入区间")
    if "卖出三线" not in md_text:
        missing.append("卖出三线")
    missing_lines = [k for k in ("红线", "逻辑坏", "极端高估") if k not in md_text]
    if missing_lines:
        missing.append("卖出三线要素（缺：" + "、".join(missing_lines) + "）")

    if missing:
        add("FAIL", "S2", "缺少：" + "；".join(missing))
    else:
        add("PASS", "S2", "买入区间与卖出三线（红线/逻辑坏/极端高估）齐备")


def check_s3(lines, add):
    """S3：三段骨架齐备（Right Business / Right People / Right Price）。"""
    headings = [m.group(1) for l in lines for m in [HEADING_2_4_RE.match(l)] if m]
    joined = "\n".join(headings).lower()
    required = ("Right Business", "Right People", "Right Price")
    missing = [name for name in required if name.lower() not in joined]
    if missing:
        add("FAIL", "S3", "缺少三段骨架标题：" + "、".join(missing))
    else:
        add("PASS", "S3", "三段骨架（Right Business / Right People / Right Price）齐备")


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


def check_s4(lines, add):
    """S4：禁元话语标签（结论先行 / 先说结论 / 值得强调的是）及正文裸引用定位（须放文末附录）。"""
    hits = []
    for idx, line in enumerate(lines, start=1):
        m = S4_META_RE.search(line)
        if m:
            hits.append((idx, m.group(0), line.strip()))
    if hits:
        ln, tok, txt = hits[0]
        add("FAIL", "S4", f"检出元话语标签 {len(hits)} 处，首处第 {ln} 行命中「{tok}」：{txt[:60]}")
        return

    si, sj = _find_section(lines, V1_TITLE_RE)
    appendix_range = set(range(si, sj)) if si != -1 else set()
    inline_hits = []
    for idx, line in _iter_non_fenced(lines):
        if idx in appendix_range:
            continue
        for pat in (S4_LINE_ANCHOR_RE, S4_RAW_FILE_RE, S4_CALL_RE):
            m = pat.search(line)
            if m:
                inline_hits.append((idx + 1, m.group(0)))
                break
    if inline_hits:
        ln, tok = inline_hits[0]
        add(
            "FAIL",
            "S4",
            f"正文检出 {len(inline_hits)} 处裸引用定位（首处第 {ln} 行命中「{tok}」），请统一移至文末「附录」",
        )
        return

    add("PASS", "S4", "元话语标签全文零命中（正文零裸定位）")


def check_s5(lines, add):
    """S5：禁传统研报黑名单章节（公司概况 / 核心竞争力）。"""
    hits = []
    for idx, line in enumerate(lines, start=1):
        m = HEADING_RE.match(line)
        if m and S5_BLACKLIST_RE.search(m.group(2)):
            hits.append((idx, m.group(2).strip()))
    if hits:
        ln, title = hits[0]
        add("FAIL", "S5", f"命中传统研报黑名单章节 {len(hits)} 处，首处第 {ln} 行：{title}")
    else:
        add("PASS", "S5", "无传统研报黑名单章节")


def check_v1(lines, add, mode="cloud"):
    """V1：估值留痕门（按 mode 分叉：cloud 走正证据制且禁 *.py；local 认脚本留痕或手算台账）。"""
    si, sj = _find_section(lines, V1_TITLE_RE)
    if si == -1:
        add("FAIL", "V1", "缺少「附录：估值计算与复核留痕」节")
        return

    body = "\n".join(lines[si + 1:sj]).strip()
    if not body:
        add("FAIL", "V1", "「附录：估值计算与复核留痕」节内容为空")
        return

    has_ledger_marker = bool(V1_LEDGER_MARKER_RE.search(body))
    has_formula = bool(V1_FORMULA_RE.search(body))

    if mode == "cloud":
        scripts = PYSCRIPT_RE.findall(body)
        if scripts:
            names = []
            for s in scripts:
                name = s.rsplit("/", 1)[-1]
                if name not in names:
                    names.append(name)
            add("FAIL", "V1", f"附录不得引用脚本：{'、'.join(names)}（须给手算台账或切换 --mode local）")
            return
        if has_ledger_marker and has_formula:
            add("PASS", "V1", "附录含手算台账正证据（口径引用/手算台账 + 具体算式）且零 *.py 引用")
        else:
            add("FAIL", "V1", "附录缺手算台账正证据（须含「手算台账」或 valuation-params.md / "
                              "heavy-asset-g3.md 引用及具体算式；空话不算正证据）")
        return

    if mode == "local":
        if V1_LOCAL_SCRIPT_RE.search(body):
            add("PASS", "V1", "本地附录含估值脚本留痕（dcf_scenario.py / implied_growth_revalue.py 等）")
        elif has_ledger_marker and has_formula:
            add("PASS", "V1", "本地附录含手算台账正证据")
        else:
            add("FAIL", "V1", "本地附录缺估值计算留痕（须含估值脚本命令或输出留痕，或手算台账）")
        return

    raise ValueError(f"unsupported mode: {mode!r} (expected 'cloud' or 'local')")


def _extract_pricing_blocks(body_lines):
    """提取正文中与提价权/定价权/B3 直接相关的独立语义块（小节、独立列表项、独立表格行或自然段）。"""
    blocks = []

    # 1) 标题命中提价权/定价权/B3 的完整小节
    for i, line in enumerate(body_lines):
        m = HEADING_RE.match(line)
        if not m:
            continue
        level = len(m.group(1))
        if Q1_HEADING_RE.search(m.group(2)):
            j = i + 1
            while j < len(body_lines):
                nm = HEADING_RE.match(body_lines[j])
                if nm and len(nm.group(1)) <= level:
                    break
                j += 1
            blocks.append("\n".join(body_lines[i:j]))

    # 2) 按空行 / 标题 / 表格行 / 列表项切分正文块，仅保留命中提价权/定价权的块
    current = []

    def _flush():
        if current:
            text = "\n".join(current)
            if Q1_TOPIC_RE.search(text):
                blocks.append(text)
            current.clear()

    for line in body_lines:
        stripped = line.strip()
        if not stripped:
            _flush()
        elif HEADING_RE.match(line) or stripped.startswith("|"):
            _flush()
            if Q1_TOPIC_RE.search(line):
                blocks.append(line)
        elif LIST_ITEM_RE.match(line):
            _flush()
            current.append(line)
        else:
            current.append(line)
    _flush()
    return blocks


def check_q1(lines, md_text, add):
    """Q1：提价权实质门（须在提价权语义块内含显式定级 + 正文含毛利率/毛销差/ASP 等定量实证）。"""
    excluded = _excluded_line_indices(lines, Q3_SECTION_RE, V1_TITLE_RE)
    body_lines = [line for idx, line in enumerate(lines) if idx not in excluded]
    pricing_blocks = _extract_pricing_blocks(body_lines)

    missing = []
    if not pricing_blocks:
        missing.append("提价权/定价权论述")
    elif not any(Q1_VERDICT_RE.search(blk) for blk in pricing_blocks):
        missing.append("提价权语境内的显式定级（A/B/C 级、✅✅ 或 行业豁免/管制核价/不适用）")

    has_quant = any(
        Q1_EVIDENCE_KW_RE.search(line) and Q1_NUM_RE.search(line)
        for line in body_lines
    )
    if not has_quant:
        missing.append("毛利率/毛销差/ASP/费率定量数值实证")

    if missing:
        add("FAIL", "Q1", "提价权实质证据不足：" + "；".join(missing))
    else:
        add("PASS", "Q1", "提价权定级与毛利率/毛销差/量价实证齐备")


def _count_q2_prose_scopes(prose_lines):
    """统计 Right People 正文论述行中的总财务数字、单季标签数字与多年度/累计数字。"""
    prose_num_count = 0
    q_prose_nums = 0
    multi_prose_nums = 0
    for raw in prose_lines:
        body_line = Q2_LABEL_PREFIX_RE.sub("", raw).strip()
        if not body_line:
            continue
        for clause in re.split(r"[。；;！？\n]", body_line):
            c_txt = clause.strip()
            if not c_txt:
                continue
            c_nums = len(_extract_line_fin_numbers(c_txt))
            if c_nums == 0:
                continue
            prose_num_count += c_nums
            has_q = bool(Q2_QUARTER_RE.search(c_txt))
            has_multi = bool(Q2_MULTI_YEAR_RE.search(c_txt))
            if has_q and not has_multi:
                q_prose_nums += c_nums
            elif has_multi and not has_q:
                multi_prose_nums += c_nums
            elif has_multi and has_q:
                for sub in re.split(r"[，,、]", c_txt):
                    s_nums = len(_extract_line_fin_numbers(sub))
                    if s_nums == 0:
                        continue
                    sub_q = bool(Q2_QUARTER_RE.search(sub))
                    sub_m = bool(Q2_MULTI_YEAR_RE.search(sub))
                    if sub_q and not sub_m:
                        q_prose_nums += s_nums
                    elif sub_m or not sub_q:
                        multi_prose_nums += s_nums
    return prose_num_count, q_prose_nums, multi_prose_nums


def check_q2(lines, add):
    """Q2：Right People 资本配置实绩门（含反单季切面退化校验）。"""
    si, sj = _find_section(lines, Q2_TITLE_RE)
    if si == -1:
        add("FAIL", "Q2", "缺少 Right People 节，无法验收资本配置定量实绩")
        return

    sec_lines = lines[si + 1:sj]
    sec_text = "\n".join(sec_lines)
    has_kw = bool(Q2_CAP_ALLOC_RE.search(sec_text))
    num_count = sum(len(_extract_line_fin_numbers(l)) for l in sec_lines)

    table_lines = []
    prose_lines = []
    in_auto_cap_summary = False
    for raw in sec_lines:
        st = raw.strip()
        if not st or SEP_ROW_RE.match(st) or HEADING_RE.match(raw):
            if HEADING_RE.match(raw):
                in_auto_cap_summary = False
            continue
        if (
            st.startswith("|")
            or st.startswith("**十年《商界局外人》")
            or re.match(r"^(?:[-*+]\s+)?\*\*资本配置汇总\*\*", st)
        ):
            table_lines.append(raw)
            if re.match(r"^\*\*资本配置汇总\*\*[：:]?\s*$", st):
                in_auto_cap_summary = True
            elif not st.startswith("|"):
                in_auto_cap_summary = False
            continue
        if in_auto_cap_summary:
            if re.match(r"^[-*+]\s+", st):
                table_lines.append(raw)
                continue
            in_auto_cap_summary = False
        prose_lines.append(raw)

    table_years = set()
    table_num_count = 0
    for tl in table_lines:
        table_years.update(YEAR_TOKEN_RE.findall(tl))
        table_num_count += len(_extract_line_fin_numbers(tl))
    table_year_count = len(table_years)

    prose_num_count, q_prose_nums, multi_prose_nums = _count_q2_prose_scopes(prose_lines)
    total_multi_nums = multi_prose_nums + (table_num_count if table_year_count >= 3 else 0)

    missing = []
    if not has_kw:
        missing.append("分红/回购/留存/CapEx/SBC 等资本配置要素")
    if num_count < Q2_MIN_NUMBERS:
        missing.append(f"定量财务数字不足（检出 {num_count} 个，须 ≥{Q2_MIN_NUMBERS} 个）")
    if (
        prose_num_count >= Q2_MIN_NUMBERS
        and q_prose_nums > 0
        and (q_prose_nums / prose_num_count) >= 0.5
        and multi_prose_nums == 0
    ):
        missing.append(
            f"P1 正文退化为单季切面（检出 {q_prose_nums}/{prose_num_count} 个单季数字且无十年/多年度定量论述）"
        )
    elif table_year_count < 3 and q_prose_nums > 0 and total_multi_nums == 0:
        missing.append(
            f"P1 仅见单季切面数字（检出 {q_prose_nums} 个单季数字且缺少 ≥3 年资本配置表或十年定量论述）"
        )

    if missing:
        add("FAIL", "Q2", "Right People 资本配置实绩不足：" + "；".join(missing))
    else:
        add("PASS", "Q2", f"Right People 含资本配置实绩与 {num_count} 个定量财务数字")


def check_q3(lines, md_text, add):
    """Q3：证伪闭环门（文末证伪节须分 ≥3 行列出 ≥3 条 H1–H5 条款，且带 ≥2 处量化阈值与 ≥1 处验证时点）。"""
    si, sj = _find_section(lines, Q3_SECTION_RE)
    if si != -1:
        scope_lines = [line for line in lines[si:sj] if Q3_ID_RE.search(line)]
    else:
        scope_lines = [line for line in lines if Q3_ID_RE.search(line)]

    scope_text = "\n".join(scope_lines)
    ids = sorted(set(Q3_ID_RE.findall(scope_text)))
    thresholds = Q3_THRESHOLD_RE.findall(scope_text)
    has_time = bool(Q3_TIME_RE.search(scope_text))

    missing = []
    if len(ids) < 3:
        missing.append(f"H1–H5 条款不足 3 条（当前仅 {', '.join(ids) or '无'}）")
    elif len(scope_lines) < 3:
        missing.append(f"H1–H5 条款须逐条分行/分列（当前仅 {len(scope_lines)} 行）")
    if len(thresholds) < 2:
        missing.append(f"量化阈值不足 2 处（当前 {len(thresholds)} 处）")
    if not has_time:
        missing.append("缺少验证时点（年/季/Q1-Q4/H1/FY/年份）")

    if missing:
        add("FAIL", "Q3", "证伪闭环不完整：" + "；".join(missing))
    else:
        add("PASS", "Q3", f"证伪闭环齐备（覆盖 {'/'.join(ids)}，含 {len(thresholds)} 处量化阈值与验证时点）")


def check_w1(md_text, add):
    """W1：英文缩写与内部编号首现释义非阻断告警（PASS/WARN）。"""
    _RL.check_w1_abbreviations(md_text, add, is_html=False, code="W1")


def check(md_text, mode="cloud"):
    """运行全部 3R v3 报告断言，返回 [(code, status, desc), ...]。"""
    if mode not in ("cloud", "local"):
        raise ValueError(f"unsupported mode: {mode!r} (expected 'cloud' or 'local')")

    lines = md_text.splitlines()
    results = []

    def add(status, code, desc):
        results.append((code, status, desc))

    check_t2(lines, add)
    check_t3(lines, add)
    check_s1(lines, add)
    check_s2(md_text, add)
    check_s3(lines, add)
    check_s4(lines, add)
    check_s5(lines, add)
    check_v1(lines, add, mode=mode)
    check_q1(lines, md_text, add)
    check_q2(lines, add)
    check_q3(lines, md_text, add)
    check_w1(md_text, add)

    return results
