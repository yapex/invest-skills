#!/usr/bin/env python3
"""3R 报告断言共用层：T1–T3 + S1–S5 + V1 的唯一判据实现（纯标准库，Python 3.10+ 兼容）。

本模块供 `lint_report.py`（跨环境 / 本机 CLI）与测试直接调用。
判据全部源自 `skills/3r-framework/SKILL.md` 明文规则（§〇 时间尺度三条量化门槛、
§三 3R 清单本体、§四 输出格式），不新增口径、不放宽原阈值。

对外契约：
    check(md_text, mode="cloud") -> [(code, status, desc), ...]
    - mode: "cloud"（云端无 Python 路由，V1 走正证据制且禁 *.py）
            或 "local"（本机路由，V1 认脚本输出留痕或手算台账）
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

# ---- T1：当期变化 / 第零部分 ----
T1_TITLE_RE = re.compile(r"第零部分|经营状态分栏|当期变化")
T1_MAX_RATIO = 0.05

# ---- T2：单季标签财务数字占比 ----
T2_MAX_RATIO = 0.15
QUARTER_LABEL_RE = re.compile(r"本季|单季|(?<![A-Za-z])Q[1-4](?![0-9])", re.IGNORECASE)
# 财务数字：带显式量纲/单位的数字（排除孤立年份与章节编号）
FIN_NUM_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9.])"
    r"[+\-−]?\d+(?:,\d{3})*(?:\.\d+)?"
    r"\s*(?:%|‰|pp|个百分点|亿元|亿|万元|万|千元|千|元/股|港元/股|美元/股|元|港元|美元|CNY|HKD|USD|RMB|倍|x|X|PE|PB|PS|EV)"
    r"(?![A-Za-z0-9])"
)
# 表格单元格里的纯小数/数值（排除 4 位年份和序号）
FIN_TABLE_NUM_RE = re.compile(r"^[+\-−]?\d+(?:,\d{3})*(?:\.\d+)?$")
YEAR_ONLY_RE = re.compile(r"^(?:199\d|20[0-3]\d)$")

# ---- T3：十年序列期数 ----
T3_MIN_YEARS = 5
# 匹配独立 4 位年度（支持 2016年 / 2016FY / 2016），排除 YYYY-MM-DD 日期中的年份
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

# ---- S4：元话语标签 ----
S4_META_RE = re.compile(r"结论先行|先说结论|值得强调的是")

# ---- S5：传统研报黑名单章节 ----
S5_BLACKLIST_RE = re.compile(r"公司概况|核心竞争力")

# ---- V1：估值留痕门 ----
V1_TITLE_RE = re.compile(r"附录.*(?:估值|复核|留痕)|估值计算与复核留痕")
PYSCRIPT_RE = _RL.PYSCRIPT_RE
V1_LEDGER_MARKER_RE = re.compile(
    r"手算台账|valuation-params\.md|g3-valuation\.md|[A-Za-z0-9_./\-]*[A-Za-z0-9_]\.bc\b"
)
V1_FORMULA_RE = re.compile(r"\d+(?:\.\d+)?\s*[×÷*/+\-−=]\s*\d+")
V1_LOCAL_SCRIPT_RE = re.compile(
    r"dcf_scenario\.py|g3_valuation\.py|[A-Za-z0-9_./\-]*[A-Za-z0-9_]\.py\b"
)


_find_section = _RL.find_heading_section


def check_t1(lines, add):
    """T1：第零部分 / 当期变化节非空行数 ÷ 全文非空行数 ≤ 5%。"""
    total_nonempty = sum(1 for l in lines if l.strip())
    if total_nonempty == 0:
        add("FAIL", "T1", "报告正文为空，缺少第零部分经营状态分栏")
        return

    si, sj = _find_section(lines, T1_TITLE_RE)
    if si == -1:
        add("FAIL", "T1", "缺少第零部分（经营状态分栏 / 当期变化节）")
        return

    body_nonempty = sum(1 for l in lines[si + 1:sj] if l.strip())
    if body_nonempty == 0:
        add("FAIL", "T1", "第零部分（经营状态分栏 / 当期变化节）内容为空")
        return

    sec_nonempty = sum(1 for l in lines[si:sj] if l.strip())
    ratio = sec_nonempty / total_nonempty
    if ratio <= T1_MAX_RATIO:
        add("PASS", "T1", f"当期变化节占全文 {sec_nonempty}/{total_nonempty} 非空行（{ratio:.1%} ≤ 5%）")
    else:
        add("FAIL", "T1", f"当期变化节占全文 {sec_nonempty}/{total_nonempty} 非空行（{ratio:.1%} > 5%）")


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
    """T2：带「本季/单季/Q1-Q4」邻近标签的财务数字 ÷ 全文财务数字总数 ≤ 15%。"""
    total = 0
    quarterly = 0
    for line in lines:
        for is_q, _ in _extract_line_fin_numbers(line):
            total += 1
            if is_q:
                quarterly += 1

    if total == 0:
        add("FAIL", "T2", "全文未检出定量财务数字，无法核验单季标签数字占比")
        return

    ratio = quarterly / total
    if ratio <= T2_MAX_RATIO:
        add("PASS", "T2", f"单季标签财务数字 {quarterly}/{total}（{ratio:.1%} ≤ 15%）")
    else:
        add("FAIL", "T2", f"单季标签财务数字 {quarterly}/{total}（{ratio:.1%} > 15%）")


def check_t3(lines, add):
    """T3：正文定量数据表/序列中年份覆盖 ≥ 5 个不同年度。"""
    years = set()
    for line in lines:
        stripped = line.strip()
        if not stripped or SEP_ROW_RE.match(stripped):
            continue
        if stripped.startswith("|"):
            years.update(YEAR_TOKEN_RE.findall(stripped))
        else:
            row_years = set(YEAR_TOKEN_RE.findall(stripped))
            if len(row_years) >= T3_MIN_YEARS:
                years.update(row_years)

    if len(years) >= T3_MIN_YEARS:
        ordered = sorted(years)
        add("PASS", "T3", f"定量表/序列覆盖 {len(ordered)} 个年度（{ordered[0]}–{ordered[-1]}，≥5 年）")
    else:
        ordered = sorted(years)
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


def check_s4(lines, add):
    """S4：禁元话语标签（结论先行 / 先说结论 / 值得强调的是）。"""
    hits = []
    for idx, line in enumerate(lines, start=1):
        m = S4_META_RE.search(line)
        if m:
            hits.append((idx, m.group(0), line.strip()))
    if hits:
        ln, tok, txt = hits[0]
        add("FAIL", "S4", f"检出元话语标签 {len(hits)} 处，首处第 {ln} 行命中「{tok}」：{txt[:60]}")
    else:
        add("PASS", "S4", "元话语标签全文零命中")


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
            add("FAIL", "V1", f"云端附录不得引用脚本：{'、'.join(names)}（云端无此文件；须给纯手算台账）")
            return
        if has_ledger_marker and has_formula:
            add("PASS", "V1", "云端附录含手算台账正证据（口径引用/手算台账 + 具体算式）且零 *.py 引用")
        else:
            add("FAIL", "V1", "云端附录缺手算台账正证据（须含「手算台账」或 valuation-params.md / "
                              "g3-valuation.md 引用及具体算式；空话不算正证据）")
        return

    if mode == "local":
        if V1_LOCAL_SCRIPT_RE.search(body):
            add("PASS", "V1", "本地附录含估值脚本留痕（dcf_scenario.py / g3_valuation.py 等）")
        elif has_ledger_marker and has_formula:
            add("PASS", "V1", "本地附录含手算台账正证据")
        else:
            add("FAIL", "V1", "本地附录缺估值计算留痕（须含 dcf_scenario.py / g3_valuation.py 命令或输出留痕，或手算台账）")
        return

    raise ValueError(f"unsupported mode: {mode!r} (expected 'cloud' or 'local')")


def check(md_text, mode="cloud"):
    """运行全部 3R 报告断言，返回 [(code, status, desc), ...]。"""
    if mode not in ("cloud", "local"):
        raise ValueError(f"unsupported mode: {mode!r} (expected 'cloud' or 'local')")

    lines = md_text.splitlines()
    results = []

    def add(status, code, desc):
        results.append((code, status, desc))

    check_t1(lines, add)
    check_t2(lines, add)
    check_t3(lines, add)
    check_s1(lines, add)
    check_s2(md_text, add)
    check_s3(lines, add)
    check_s4(lines, add)
    check_s5(lines, add)
    check_v1(lines, add, mode=mode)

    return results
