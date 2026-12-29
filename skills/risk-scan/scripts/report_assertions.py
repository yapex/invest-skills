#!/usr/bin/env python3
"""risk-scan 报告断言共用层（v2.0）：格式门（F1–F4）+ 结构/红线（S1–S3）+ 实质门（Q1–Q2）+ 计算留痕（V1）+ 术语首现（W1）。

纯标准库，Python 3.10+ 兼容。供 `check_report.py`（格式薄壳）、`lint_report.py`（全套 CLI）
与测试直接调用。

对外契约：
    check_format(lines) -> (bullets, fails, warns)
        保留原 check_report.py 全部核心格式检查（F1–F4），仅对判定 bullet（✅/❓/❌/➖）强制 120 字上限与禁词，
        不再误杀普通补充说明 bullet。
    check(md_text, mode="cloud") -> [(code, status, desc), ...]
        - mode: "cloud"（手算台账正证据制且禁 *.py）或 "local"（有效 *.py 留痕或手算台账）
        - status: "PASS" | "FAIL" | "SKIP" | "WARN"
        - 输出 11 项：F1–F4 / S1–S3 / Q1–Q2 / V1 / W1
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path


def _load_market_specs():
    alias = "rs_market_specs"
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

# ---- 格式规范常量（check_report.py 向后兼容导出）----
EMOJI = ("✅", "❓", "❌", "➖")
BANNED = re.compile(r"(?<![A-Za-z0-9])R0\d\d(?![A-Za-z0-9])|【数据计算】|坑点|Layer|(?<![A-Za-z0-9])C[1-7](?![A-Za-z0-9])|(?i:\badj\b)")
YEAR = re.compile(r"^(\d{4})(H1|H2|Q[1-4])?\*?$")
YEAR_FY_PREFIX = re.compile(r"^FY(\d{4})(H[12]|Q[1-4])?\*?$", re.IGNORECASE)
YEAR_FY_SUFFIX = re.compile(r"^(\d{4})FY\*?$", re.IGNORECASE)
JUDGE_WORDS = ("通过", "关注", "不适用", "无法判断", "不合格")
META_KEYS = ("市场", "报告期", "数据来源")
CURRENCY = re.compile(r"\b(CNY|HKD|USD|JPY)\b")

# ---- 结构 / 红线 / 实质门 / 留痕正则 ----
HEADING_RE = _RL.HEADING_RE
SEP_ROW_RE = _RL.SEP_ROW_RE
FENCE_RE = re.compile(r"^(```+|~~~+)")

# S1：v2.0 结论前置 6 节精简骨架 + 文末数据口径（每组至少命中其一）
S1_REQUIRED_GROUPS = (
    ("结论", ("结论",)),
    ("硬伤红灯", ("硬伤红灯",)),
    ("财务速览与高危信号", ("财务速览", "高危信号", "规则逐条判定")),
    ("深度穿透与排险偿债", ("深度穿透", "排险偿债", "偿债")),
    ("判断—证伪对照表", ("证伪",)),
    ("关键证据索引表", ("证据索引", "证据对照表")),
    ("数据口径", ("数据口径",)),
)

# S2：证伪对照表量化阈值 + 验证时点实质门（排除 个/家/季/月 等泛计数单位）
S2_TITLE_RE = re.compile(r"证伪")
S2_REQUIRED_COLS = ("作废条件", "观察时点", "去处")
S2_EMPTY_RE = re.compile(r"^[\s\-—–_/·.*]*$")
S2_THRESHOLD_RE = re.compile(
    r"(?:[<≤>≥]|低于|高于|下破|跌破|突破|大于|小于|超过|下滑超?|下降超?|回撤超?|连续\s*\d+\s*[年季])\s*[+\-−]?\d+(?:\.\d+)?"
    r"|[+\-−]?\d+(?:\.\d+)?\s*(?:%|‰|pp|个百分点|亿元|亿|万元|万|元|港元|美元|CNY|HKD|USD|JPY|RMB|倍|x|X|天)"
    r"|(?:净现比|获现率|收现比|负债率|现金比率|速动比率|流动比率|利息保障|毛利率|ROE)\s*(?:[<≤>≥]|低于|高于|跌破|突破|降[至到]|升[至到])\s*[+\-−]?\d+(?:\.\d+)?"
)
S2_TIME_RE = re.compile(
    r"(?:20\d{2}|FY\s*\d{2,4})(?:H[12]|Q[1-4])?"
    r"|年报|季报|半年报|中报|年度|季度|(?<![0-9A-Za-z])Q[1-4](?![0-9])|(?<![0-9A-Za-z])H[12](?![0-9])|下期|下次|逐年|连续\s*(?:\d+|两|三)\s*[年季]"
)

# S3：严禁荐股与买卖建议
S3_EXEMPT_RES = (
    re.compile(
        r"(?:不构成|不给|禁给|禁止给出|不做|非|无|严禁)[^。；\n]{0,20}"
        r"(?:买入建议|卖出建议|买卖建议|投资建议|股票推荐|荐股|推荐股票|BUY|SELL|目标价|投资评级)"
    ),
    re.compile(r"(?:不推荐股票|禁止推荐股票|不做买卖建议|不提供买卖建议|不作为买卖依据|不构成任何投资建议)"),
    re.compile(r"排雷(?:工具)?[^。；\n]{0,12}(?:不是选股|≠\s*选股|不构成买入)"),
)
S3_FORBIDDEN_RE = re.compile(
    r"(?<![A-Za-z])(?:BUY|SELL)(?![A-Za-z])"
    r"|强烈推荐|建议买入|建议卖出|维持买入|维持卖出|给予买入|给予卖出|目标价"
    r"|(?:投资评级|综合评级|评级|投资建议|操作建议)\s*[:：]\s*"
    r"(?:买入|卖出|持有|增持|减持|推荐|强烈推荐|BUY|SELL|HOLD)"
)

# Q1：结论定量支撑 + 硬伤/公告全量扫描实质门
Q1_RISK_TIER_RE = re.compile(r"低风险|中风险|中高风险|高风险|直接排除")
Q1_FIN_NUM_RE = re.compile(
    r"[+\-−]?\d+(?:,\d{3})*(?:\.\d+)?\s*"
    r"(?:%|‰|pp|个百分点|亿元|亿|万元|万|千元|千|元|港元|美元|CNY|HKD|USD|JPY|RMB|倍|x|X|天)"
    r"|(?:净现比|获现率|收现比|负债率|现金比率|速动比率|利息保障|CAGR|ROE|ROIC|毛利率)\s*[:：=]?\s*[+\-−]?\d+(?:\.\d+)?"
)
Q1_AUDIT_RE = re.compile(r"审计意见|标准无保留|保留意见|否定意见|无法表示")
Q1_ANNOUNCE_RE = re.compile(r"公告标题|公告全表|全量扫描|全量公告|年度公告|报告期公告|缺公告|未取得公告")
Q1_SKIP_DENIAL_RE = re.compile(r"(?:未(?!排除|取得|见)|暂未|跳过|不做|未做|未曾|尚未)\s*(?:核查|检查|扫描|查阅|做|对)?[^。；\n]{0,16}(?:审计意见|公告)")

# Q2：一手财报/公告出处溯源实质门（L10+ 防误认 L0/L1/L1.5/L2/L3；剔除「报表/章节」泛词；正文零裸定位）
Q2_LINE_ANCHOR_RE = re.compile(r"(?<![A-Za-z0-9])L[1-9]\d+(?!\.\d|[A-Za-z0-9])|第\s*[1-9]\d*\s*行")
Q2_RAW_FILE_RE = re.compile(r"[A-Za-z0-9_\-\u4e00-\u9fff]+\.(?:txt|htm|html|pdf)\b", re.IGNORECASE)
Q2_CARRIER_RE = re.compile(r"(?<![下明来])(?:年报|中报|半年报|季报|三季报|一季报|业绩公告|年度公告|报告期公告|10-K|10-Q|20-F|8-K)")
Q2_SECTION_RE = re.compile(
    r"利润表|资产负债表|现金流量表|权益变动表|附注|审计报告|公司治理|股本变动|独立董事述职|公告全表"
    r"|母公司报表|MD&A|分部附注|监管报表|三表|收益表|現金流量表|資產負債表"
)

# V1：计算留痕反绕过（拦截任意长度否定 .py 句式与规则编号/日期/年份区间冒充算式）
V1_SECTION_TITLE_RE = re.compile(
    r"数据口径|关键证据索引表|判定[—\-–－]证据对照表|证据对照表|附录.*(?:计算|复核|留痕)"
)
PYSCRIPT_RE = _RL.PYSCRIPT_RE
V1_DENIAL_RE = re.compile(r"(?:未|不|无)\s*(?:使用|运行|跑|调用|执行|启用|附)[^。；\n]*\.py")
V1_LEDGER_MARKER_RE = re.compile(
    r"手算台账|references/|data-requirements\.md|[A-Za-z0-9_./\-]*[A-Za-z0-9_]\.bc\b"
)
V1_DATE_OR_RANGE_RE = re.compile(
    r"\b\d{4}-\d{1,2}(?:-\d{1,2})?\b|\b(?:19|20)\d{2}\s*[—–\-]\s*(?:19|20)\d{2}\b|\b[LMCR]\d+\s*[—–\-]\s*[LMCR]?\d+\b"
)
V1_FORMULA_RE = re.compile(
    r"(?<![A-Za-z0-9_.])\d+(?:\.\d+)?\s*(?:%|亿|亿元|万|百万|元|USD|HKD|CNY|JPY|倍)?\s*"
    r"[+\-−×*/÷]\s*[|(（]?\s*\d+(?:\.\d+)?[0-9.\s+\-−×*/÷()（）|%亿万元USDHKDCNYJPY倍]{0,80}=\s*[+\-−]?\d+(?:\.\d+)?"
)


strip_parens = _RL.strip_parens


def _iter_non_fenced(lines: list):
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


def _first_non_fenced_h2_idx(lines: list):
    for i, raw in _iter_non_fenced(lines):
        if raw.startswith("## "):
            return i
    return None


def year_key(cell: str):
    s = re.sub(r"\s", "", cell)
    m = YEAR_FY_SUFFIX.match(s)
    if m:
        return float(m.group(1)) + 1.0
    m = YEAR_FY_PREFIX.match(s)
    if m:
        y = int(m.group(1))
        half = (m.group(2) or "").upper()
        frac = {"": 1.0, "H1": 0.5, "H2": 1.0, "Q1": 0.25, "Q2": 0.5, "Q3": 0.75, "Q4": 1.0}.get(half, 1.0)
        return y + frac
    m = YEAR.match(s)
    if not m:
        return None
    y = int(m.group(1))
    half = m.group(2) or ""
    frac = {"": 1.0, "H1": 0.5, "H2": 1.0, "Q1": 0.25, "Q2": 0.5, "Q3": 0.75, "Q4": 1.0}.get(half, 1.0)
    return y + frac


def _count_meta_keys(text: str) -> int:
    return sum(1 for k in META_KEYS if k in text)


def check_meta_front(prefix: list, fails: list) -> None:
    """§6.8：报告第一屏（第一个 ## 章节之前）不得罗列元信息。"""
    quote = "\n".join(l for l in prefix if l.strip().startswith(">"))
    if _count_meta_keys(quote) >= 2:
        fails.append("§6.8 违例：元信息必须放文末「## 数据口径」节（第一屏出现市场/报告期/数据来源引用块）")
        return
    keys = set()
    run = False
    for line in prefix + [""]:
        s = line.strip()
        hit = (
            bool(s)
            and not s.startswith("#")
            and _count_meta_keys(s) >= 1
            and any(sep in s for sep in ("：", ":", "｜", "|"))
        )
        if hit:
            keys.update(k for k in META_KEYS if k in s)
            run = True
        else:
            if run and len(keys) >= 2:
                fails.append("§6.8 违例：元信息必须放文末「## 数据口径」节（第一屏连续罗列市场/报告期/数据来源）")
                return
            keys.clear()
            run = False


def check_currency(lines: list, fails: list) -> None:
    """§6.7：正文只允许一种明确币种代码；另币种只能出现在原文引用括注或数据口径节。"""
    found = {}
    skip = False
    for i, raw in _iter_non_fenced(lines):
        no = i + 1
        line = raw.rstrip()
        if line.startswith("## "):
            skip = ("数据口径" in line) or ("免责" in line)
            continue
        if skip:
            continue
        for m in CURRENCY.finditer(strip_parens(line)):
            found.setdefault(m.group(1), no)
    if len(found) >= 2:
        fails.append(
            "§6.7 违例：正文出现多种币种 "
            + "/".join(sorted(found))
            + "（另币种仅可在原文引用括注处出现）"
        )


def check_table(rows: list, start_no: int, fails: list, warns: list) -> None:
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    if len(cells) < 2:
        return
    header = cells[0]
    body = cells[1:]
    # 1) 判定列裸词
    for j, h in enumerate(header):
        if not any(w in h for w in ("判定", "结果", "档位")):
            continue
        for i, row in enumerate(body):
            if j >= len(row):
                continue
            v = row[j]
            if any(w in v for w in JUDGE_WORDS) and not any(e in v for e in EMOJI):
                warns.append(f"表头 L{start_no} 第 {i + 2} 行判定列缺 emoji: {v[:30]}")
    # 2) 年份倒序：表头或首列
    hdr_years = [year_key(c) for c in header if year_key(c) is not None]
    if len(hdr_years) >= 3:
        if hdr_years != sorted(hdr_years, reverse=True):
            fails.append(f"表头 L{start_no} 年份列未按由近到早排列: {hdr_years}")
    col_years = [year_key(r[0]) for r in body if r and year_key(r[0]) is not None]
    if len(col_years) >= 3:
        if col_years != sorted(col_years, reverse=True):
            fails.append(f"表头 L{start_no} 首列年份未按由近到早排列: {col_years}")


def _check_bullets(lines: list):
    """核验正文 bullet：全部非元信息 bullet 禁内部黑话；判定条目（`- ✅/❓/❌/➖`）强制 120 字上限。"""
    bullets = 0
    fails = []
    in_meta = False
    for i, raw in _iter_non_fenced(lines):
        no = i + 1
        line = raw.rstrip()
        if line.startswith("## "):
            in_meta = ("数据口径" in line) or ("免责" in line)
            continue
        if in_meta or not line.startswith("- "):
            continue
        body = strip_parens(line)
        hit = BANNED.search(body)
        if hit:
            fails.append(f"L{no} 正文含内部编号「{hit.group(0)}」: {line[:40]}")
        if not any(line.startswith("- " + e) for e in EMOJI):
            # 普通说明性 bullet 不强制要求 emoji 与 120 字，避免误杀；仍拦截内部禁词
            continue
        bullets += 1
        n = len(re.sub(r"\s", "", line))
        if n > 120:
            fails.append(f"L{no} 超 120 字（{n}）: {line[:40]}")
    return bullets, fails


def _check_tables(lines: list):
    fails = []
    warns = []
    table = []
    start_no = 1
    for i, raw in _iter_non_fenced(lines):
        no = i + 1
        line = raw.rstrip()
        if line.startswith("|"):
            if not table:
                start_no = no
            table.append(line)
            continue
        if table:
            check_table(table, start_no, fails, warns)
            table = []
    if table:
        check_table(table, start_no, fails, warns)
    return fails, warns


def check_format(lines: list):
    """格式门全套检查（供 check_report.py 与 F1–F4 复用），返回 (bullets, fails, warns)。"""
    fails = []
    first_h2 = _first_non_fenced_h2_idx(lines)
    prefix = [raw for i, raw in _iter_non_fenced(lines) if first_h2 is None or i < first_h2]
    if first_h2 is None:
        prefix = prefix[:40]
    check_meta_front(prefix, fails)
    check_currency(lines, fails)

    bullets, bullet_fails = _check_bullets(lines)
    fails.extend(bullet_fails)

    table_fails, warns = _check_tables(lines)
    fails.extend(table_fails)
    return bullets, fails, warns


def _iter_h2_sections(lines: list):
    """遍历所有非代码块内的 `## ` 章节，生成 (title, start_idx, end_idx)。"""
    h2_positions = []
    for i, raw in _iter_non_fenced(lines):
        m = HEADING_RE.match(raw)
        if m and len(m.group(1)) == 2:
            h2_positions.append((m.group(2).strip(), i))

    for idx, (title, start) in enumerate(h2_positions):
        end = h2_positions[idx + 1][1] if idx + 1 < len(h2_positions) else len(lines)
        yield title, start, end


def _extract_tables(lines: list):
    """提取给定行段内（跳过代码块）的全部 Markdown 表格行组。"""
    tables = []
    cur = []
    for _, raw in _iter_non_fenced(lines):
        s = raw.strip()
        if s.startswith("|"):
            cur.append(raw.rstrip())
        else:
            if cur:
                tables.append(cur)
                cur = []
    if cur:
        tables.append(cur)
    return tables


def check_f1(lines: list, add) -> None:
    """F1：判定条目格式（≥1 条以 ✅/❓/❌/➖ 开头的判定 bullet、≤120 字、禁内部黑话）。"""
    bullets, fails = _check_bullets(lines)
    if bullets == 0:
        add("FAIL", "F1", "全文未检出任何判定条目（须至少有 1 条以 ✅/❓/❌/➖ 开头的判定 bullet）")
        return
    if fails:
        add("FAIL", "F1", f"判定条目格式违例 {len(fails)} 处，首处：{fails[0]}")
    else:
        add("PASS", "F1", f"判定条目 {bullets} 条，标记/字数(≤120)/禁词全部合规")


def check_f2(lines: list, add) -> None:
    """F2：表格规范（年份倒序 FAIL；判定列裸词缺 emoji WARN）。"""
    fails, warns = _check_tables(lines)
    if fails:
        suffix = f"（另含 {len(warns)} 处判定列缺 emoji）" if warns else ""
        add("FAIL", "F2", f"表格年份排序违例 {len(fails)} 处，首处：{fails[0]}{suffix}")
    elif warns:
        add("WARN", "F2", f"表格判定列缺 emoji {len(warns)} 处，首处：{warns[0]}")
    else:
        add("PASS", "F2", "表格年份倒序与判定列 emoji 均合规")


def check_f3(lines: list, add) -> None:
    """F3：元信息后置（第一屏不得出现含市场/报告期/数据来源 ≥2 项的块或键值行）。"""
    first_h2 = _first_non_fenced_h2_idx(lines)
    prefix = [raw for i, raw in _iter_non_fenced(lines) if first_h2 is None or i < first_h2]
    if first_h2 is None:
        prefix = prefix[:40]
    fails = []
    check_meta_front(prefix, fails)
    if fails:
        add("FAIL", "F3", fails[0])
    else:
        add("PASS", "F3", "第一屏无前置元信息，符合元信息后置规范")


def check_f4(lines: list, add) -> None:
    """F4：单一币种（正文括号外不得出现 ≥2 种币种代码）。"""
    fails = []
    check_currency(lines, fails)
    if fails:
        add("FAIL", "F4", fails[0])
    else:
        add("PASS", "F4", "正文金额币种单一")


def check_s1(lines: list, add) -> None:
    """S1：v2.0 结论置顶与 6 节精简骨架 + 文末数据口径齐备。"""
    sections = list(_iter_h2_sections(lines))
    titles = [t for t, _, _ in sections]
    if not titles:
        add("FAIL", "S1", "文档缺少任何二级章节（## ）")
        return

    missing = [
        label for label, kws in S1_REQUIRED_GROUPS
        if not any(any(kw in t for kw in kws) for t in titles)
    ]
    if missing:
        add("FAIL", "S1", "缺少必需 ## 章节：" + "、".join(missing))
        return

    if not titles[0].startswith("结论"):
        add("FAIL", "S1", f"「## 结论」未置于全篇首个二级节（当前首个二级节为「{titles[0]}」）")
        return

    add("PASS", "S1", f"结论置顶且 v2.0 精简骨架齐备（{len(S1_REQUIRED_GROUPS)}/{len(S1_REQUIRED_GROUPS)}）")


def check_s2(lines: list, add) -> None:
    """S2：证伪闭环实质门（表头含作废条件/观察时点/去处 + 非空行 + 作废条件列量化阈值 + 观察时点列真实时点）。"""
    matched_sections = [
        (title, start, end)
        for title, start, end in _iter_h2_sections(lines)
        if S2_TITLE_RE.search(title)
    ]
    if not matched_sections:
        add("FAIL", "S2", "缺少「判断—证伪对照表」章节（需存在标题含「证伪」的 ## 节）")
        return

    found_valid_header = False
    for _, start, end in matched_sections:
        sec_lines = lines[start + 1:end]
        for tbl in _extract_tables(sec_lines):
            if len(tbl) < 2:
                continue
            header_cells = [c.strip() for c in tbl[0].strip().strip("|").split("|")]
            col_map = {}
            for req in S2_REQUIRED_COLS:
                idx = next((i for i, h in enumerate(header_cells) if req in h), None)
                if idx is not None:
                    col_map[req] = idx
            if len(col_map) < len(S2_REQUIRED_COLS):
                continue
            found_valid_header = True

            data_rows = []
            for row in tbl[1:]:
                if SEP_ROW_RE.match(row):
                    continue
                cells = [c.strip() for c in row.strip().strip("|").split("|")]
                if all(
                    idx < len(cells) and not S2_EMPTY_RE.match(cells[idx])
                    for idx in col_map.values()
                ):
                    data_rows.append(cells)

            if not data_rows:
                continue

            cond_idx = col_map["作废条件"]
            time_idx = col_map["观察时点"]
            quant_rows = sum(1 for r in data_rows if S2_THRESHOLD_RE.search(r[cond_idx]))
            time_rows = sum(1 for r in data_rows if S2_TIME_RE.search(r[time_idx]))
            req_quant = min(len(data_rows), 2)

            problems = []
            if quant_rows < req_quant:
                problems.append(f"作废条件列含可观测量化阈值的行仅 {quant_rows} 行（须 ≥{req_quant} 行）")
            if time_rows < req_quant:
                problems.append(f"观察时点列含明确披露时点的行仅 {time_rows} 行（须 ≥{req_quant} 行）")
            if problems:
                add("FAIL", "S2", "判断—证伪对照表实质证据不足：" + "；".join(problems))
            else:
                add(
                    "PASS",
                    "S2",
                    f"判断—证伪对照表齐备（有效 {len(data_rows)} 行，含 {quant_rows} 条量化阈值与 {time_rows} 条明确时点）",
                )
            return

    if found_valid_header:
        add("FAIL", "S2", "判断—证伪对照表缺少有效非空数据行（作废条件/观察时点/去处均须填实）")
    else:
        add("FAIL", "S2", "「证伪」节缺少合规对照表（表头须包含：作废条件、观察时点、去处）")


def _mask_s3_exemptions(line: str) -> str:
    cleaned = line
    for pat in S3_EXEMPT_RES:
        cleaned = pat.sub("", cleaned)
    return cleaned


def check_s3(lines: list, add) -> None:
    """S3：无荐股与买卖建议词（排雷≠选股；豁免规则声明句）。"""
    hits = []
    for i, line in _iter_non_fenced(lines):
        cleaned = _mask_s3_exemptions(line)
        m = S3_FORBIDDEN_RE.search(cleaned)
        if m:
            hits.append((i + 1, m.group(0), line.strip()))
    if hits:
        ln, tok, txt = hits[0]
        add("FAIL", "S3", f"检出荐股/买卖建议词 {len(hits)} 处，首处第 {ln} 行命中「{tok}」：{txt[:60]}")
    else:
        add("PASS", "S3", "无荐股与买卖建议词（遵守排雷≠选股）")


def check_q1(lines: list, add) -> None:
    """Q1：结论定量支撑与 Layer 0 硬伤/公告全量扫描实质门。"""
    sections = list(_iter_h2_sections(lines))
    concl_body = ""
    l0_lines = []
    for title, start, end in sections:
        if title.startswith("结论") and not concl_body:
            concl_body = "\n".join(lines[start + 1:end])
        if "硬伤红灯" in title and not l0_lines:
            l0_lines = lines[start + 1:end]

    missing = []
    if not Q1_RISK_TIER_RE.search(concl_body):
        missing.append("结论节未明确五档风险等级（低风险/中风险/中高风险/高风险/直接排除）")
    fin_hits = Q1_FIN_NUM_RE.findall(concl_body)
    if len(fin_hits) < 2:
        missing.append(f"结论节金融定量支撑不足（仅 {len(fin_hits)} 处，须 ≥2 处带单位或财务比率数值）")

    l0_content = [
        l for l in l0_lines
        if l.strip() and not HEADING_RE.match(l.strip()) and not SEP_ROW_RE.match(l.strip())
    ]
    if not l0_content:
        missing.append("硬伤红灯节内容为空，须逐项给出核查结果")

    raw_scan = concl_body + "\n" + "\n".join(l0_lines)
    if Q1_SKIP_DENIAL_RE.search(raw_scan):
        missing.append("不得跳过或声称暂未核查审计意见与报告期公告（缺原件须标「缺公告/未取得公告」）")

    valid_scan = "\n".join(
        l for l in (concl_body.splitlines() + l0_lines)
        if not Q1_SKIP_DENIAL_RE.search(l)
    )
    if not Q1_AUDIT_RE.search(valid_scan):
        missing.append("硬伤红灯节未明确审计意见核查结论")
    if not Q1_ANNOUNCE_RE.search(valid_scan):
        missing.append("硬伤红灯节未声明报告期公告标题全量扫描（或明确缺公告无法判断）")

    if missing:
        add("FAIL", "Q1", "结论定量或硬伤扫描证据不足：" + "；".join(missing))
    else:
        add("PASS", "Q1", f"结论含明确风险等级与 {len(fin_hits)} 处定量支撑，审计意见与公告全量扫描齐备")


def check_q2(lines: list, add) -> None:
    """Q2：一手财报/公告溯源实质门（正文禁穿插裸行号/原始文件名；全部定位集中放文末关键证据索引表且 ≥2 处）。"""
    sections = list(_iter_h2_sections(lines))
    end_sections = set()
    excluded = set()
    ev_sections = []
    for title, start, end in sections:
        if re.search(r"证据索引|证据对照表|数据口径|免责", title):
            end_sections.update(range(start, end))
        if "证伪" in title or "数据口径" in title or "免责" in title:
            excluded.update(range(start, end))
        if re.search(r"证据索引|证据对照表", title):
            ev_sections.append((title, start, end))

    inline_hits = []
    for i, line in _iter_non_fenced(lines):
        if i in end_sections:
            continue
        for pat in (Q2_LINE_ANCHOR_RE, Q2_RAW_FILE_RE):
            m = pat.search(line)
            if m:
                inline_hits.append((i + 1, m.group(0)))
                break
    if inline_hits:
        ln, tok = inline_hits[0]
        add(
            "FAIL",
            "Q2",
            f"正文检出 {len(inline_hits)} 处裸引用定位（首处第 {ln} 行命中「{tok}」），"
            "请将数据引用定位全部移至文末「关键证据索引表」",
        )
        return

    if ev_sections:
        ev_has_anchor = False
        for _, s, e in ev_sections:
            for tbl in _extract_tables(lines[s + 1:e]):
                for row in tbl[1:]:
                    if SEP_ROW_RE.match(row):
                        continue
                    if Q2_LINE_ANCHOR_RE.search(row) or (Q2_CARRIER_RE.search(row) and Q2_SECTION_RE.search(row)):
                        ev_has_anchor = True
                        break
                if ev_has_anchor:
                    break
        if not ev_has_anchor:
            add("FAIL", "Q2", "关键证据索引表缺少带一手财报/公告/L10+行号锚点的有效数据行")
            return

    hits = 0
    for i, line in _iter_non_fenced(lines):
        if i in excluded:
            continue
        if Q2_LINE_ANCHOR_RE.search(line):
            hits += 1
        elif Q2_CARRIER_RE.search(line) and Q2_SECTION_RE.search(line):
            hits += 1

    if hits >= 2:
        add("PASS", "Q2", f"一手财报/公告出处锚点齐备且裸定位全部后置文末（检出 {hits} 处）")
    else:
        add("FAIL", "Q2", f"一手溯源锚点不足（仅 {hits} 处，须 ≥2 处 L10+/第X行 或 财报载体+具体报表章节/公告全表）")


def _unique_ordered(items: list) -> list:
    seen = set()
    out = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def check_v1(lines: list, add, mode: str = "cloud") -> None:
    """V1：计算留痕反绕过门（按 mode 分叉，拒绝否定 .py 句式与日期冒充算式）。"""
    trace_parts = []
    for _, start, end in _iter_h2_sections(lines):
        if V1_SECTION_TITLE_RE.search(lines[start]):
            body = "\n".join(lines[start + 1:end]).strip()
            if body:
                trace_parts.append(body)

    trace_text = "\n\n".join(trace_parts).strip()
    if not trace_text:
        add(
            "FAIL",
            "V1",
            "缺少计算留痕内容（须在「数据口径」「关键证据索引表」或「附录：计算/复核/留痕」节提供留痕）",
        )
        return

    has_ledger_marker = bool(V1_LEDGER_MARKER_RE.search(trace_text))
    trace_no_dates = V1_DATE_OR_RANGE_RE.sub("", trace_text)
    has_formula = bool(V1_FORMULA_RE.search(trace_no_dates))

    if mode == "cloud":
        full_text = "\n".join(lines)
        scripts = _unique_ordered(PYSCRIPT_RE.findall(full_text))
        if scripts:
            add(
                "FAIL",
                "V1",
                f"云端报告不得引用脚本：{'、'.join(scripts)}（云端须走纯手算台账，禁止出现 *.py）",
            )
            return
        if has_ledger_marker and has_formula:
            add("PASS", "V1", "云端留痕含手算台账正证据（标识 + 可复核算式）且全文零 *.py 引用")
        else:
            add(
                "FAIL",
                "V1",
                "云端留痕缺手算台账正证据（须同时含「手算台账」/references//data-requirements.md/*.bc 标识"
                "与可复核算式〔含运算符及=结果，日期不算算式〕；空话不算正证据）",
            )
        return

    if mode == "local":
        positive_scripts = _unique_ordered(
            s
            for line in trace_text.splitlines()
            if not V1_DENIAL_RE.search(line)
            for s in PYSCRIPT_RE.findall(line)
        )
        if positive_scripts:
            add("PASS", "V1", f"本地留痕含计算脚本留痕（{'、'.join(positive_scripts[:5])}）")
        elif has_ledger_marker and has_formula:
            add("PASS", "V1", "本地留痕含手算台账正证据（标识 + 可复核算式）")
        else:
            add(
                "FAIL",
                "V1",
                "本地留痕缺有效计算依据（须在留痕节包含有效 *.py 脚本执行留痕，或手算台账标识 + 可复核算式）",
            )
        return

    raise ValueError(f"unsupported mode: {mode!r} (expected 'cloud' or 'local')")


def check_w1(md_text: str, add) -> None:
    """W1：英文缩写与内部编号首现释义非阻断告警（PASS/WARN）。"""
    _RL.check_w1_abbreviations(md_text, add, is_html=False, code="W1")


def check(md_text: str, mode: str = "cloud") -> list:
    """运行全部 risk-scan 报告断言，返回 [(code, status, desc), ...]。"""
    if mode not in ("cloud", "local"):
        raise ValueError(f"unsupported mode: {mode!r} (expected 'cloud' or 'local')")

    lines = md_text.splitlines()
    results = []

    def add(status: str, code: str, desc: str) -> None:
        results.append((code, status, desc))

    check_f1(lines, add)
    check_f2(lines, add)
    check_f3(lines, add)
    check_f4(lines, add)
    check_s1(lines, add)
    check_s2(lines, add)
    check_s3(lines, add)
    check_q1(lines, add)
    check_q2(lines, add)
    check_v1(lines, add, mode=mode)
    check_w1(md_text, add)
    return results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="risk-scan 报告断言共用层（F1–F4 / S1–S3 / Q1–Q2 / V1 / W1）；推荐通过 lint_report.py 调用"
    )
    ap.add_argument("--md", default=None, help="可选：直接验收指定 Markdown 报告")
    ap.add_argument("--mode", choices=("cloud", "local"), default="cloud", help="验收模式（默认 cloud）")
    args = ap.parse_args(argv)
    if not args.md:
        ap.print_help()
        return 0
    md_text = Path(args.md).expanduser().read_text(encoding="utf-8")
    results = check(md_text, mode=args.mode)
    for code, status, desc in results:
        print(f"{status}  {code} {desc}" if status != "PASS" else f"{status}  {code}")
    return 1 if any(st == "FAIL" for _, st, _ in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
