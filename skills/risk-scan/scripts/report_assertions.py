#!/usr/bin/env python3
"""risk-scan 报告断言共用层：格式规范（F1–F4）+ 结构/红线（S1–S3）+ 计算留痕（V1）。

纯标准库，Python 3.10+ 兼容。供 `check_report.py`（格式薄壳）、`lint_report.py`（全套 CLI）
与测试直接调用。

对外契约：
    check_format(lines) -> (bullets, fails, warns)
        保留原 check_report.py 全部格式检查规则（§6.1/§6.2/§6.6/§6.7/§6.8）。
    check(md_text, mode="cloud") -> [(code, status, desc), ...]
        - mode: "cloud"（云端手算台账正证据制且禁 *.py）或 "local"（本机脚本留痕或手算台账）
        - status: "PASS" | "FAIL" | "SKIP" | "WARN"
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

# ---- 原 check_report.py 格式规范常量（一字不改）----
EMOJI = ("✅", "❓", "❌", "➖")
BANNED = re.compile(r"R0\d\d|【数据计算】|坑点|Layer|C[1-7]|(?i:\badj\b)")
YEAR = re.compile(r"^(\d{4})(H1|H2|Q[1-4])?\*?$")
YEAR_FY_PREFIX = re.compile(r"^FY(\d{4})(H[12]|Q[1-4])?\*?$", re.IGNORECASE)
YEAR_FY_SUFFIX = re.compile(r"^(\d{4})FY\*?$", re.IGNORECASE)
JUDGE_WORDS = ("通过", "关注", "不适用", "无法判断", "不合格")
META_KEYS = ("市场", "报告期", "数据来源")
CURRENCY = re.compile(r"\b(CNY|HKD|USD|JPY)\b")

# ---- 结构 / 红线 / 留痕正则 ----
HEADING_RE = _RL.HEADING_RE
SEP_ROW_RE = _RL.SEP_ROW_RE

S1_REQUIRED_SECTIONS = (
    "基础财务速览",
    "硬伤红灯",
    "规则逐条判定",
    "组合信号",
    "评分汇总",
    "深度穿透层",
    "三大前提",
    "排雷结论",
    "数据口径",
)

S2_TITLE_RE = re.compile(r"证伪")
S2_REQUIRED_COLS = ("作废条件", "观察时点", "去处")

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

V1_SECTION_TITLE_RE = re.compile(
    r"数据口径|判定[—\-–－]证据对照表|证据对照表|附录.*(?:计算|复核|留痕)"
)
PYSCRIPT_RE = _RL.PYSCRIPT_RE
V1_LEDGER_MARKER_RE = re.compile(
    r"手算台账|references/|data-requirements\.md|[A-Za-z0-9_./\-]*[A-Za-z0-9_]\.bc\b"
)
V1_FORMULA_RE = re.compile(r"\d+(?:\.\d+)?\s*[×÷*/+\-−=]\s*\d+")


strip_parens = _RL.strip_parens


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
    """§6.7：正文只允许一种明确币种代码；另币种只能出现在原文引用括注里。"""
    found = {}
    in_code = False
    skip = False
    for no, raw in enumerate(lines, 1):
        line = raw.rstrip()
        if line.startswith("## "):
            skip = ("数据口径" in line) or ("免责" in line)
            in_code = False
            continue
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code or skip:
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
    bullets = 0
    fails = []
    in_code = False
    in_meta = False
    for no, raw in enumerate(lines, 1):
        line = raw.rstrip()
        if line.startswith("## "):
            in_meta = ("数据口径" in line) or ("免责" in line)
            continue
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code or in_meta or not line.startswith("- "):
            continue
        bullets += 1
        if not any(line.startswith("- " + e) for e in EMOJI):
            fails.append(f"L{no} 缺判定标记（✅/❓/❌/➖）: {line[:40]}")
        n = len(re.sub(r"\s", "", line))
        if n > 120:
            fails.append(f"L{no} 超 120 字（{n}）: {line[:40]}")
        body = strip_parens(line)
        hit = BANNED.search(body)
        if hit:
            fails.append(f"L{no} 正文含内部编号「{hit.group(0)}」: {line[:40]}")
    return bullets, fails


def _check_tables(lines: list):
    fails = []
    warns = []
    table = []
    for no, raw in enumerate(lines, 1):
        line = raw.rstrip()
        if line.startswith("|"):
            table.append(line)
            continue
        if table:
            check_table(table, no - len(table) - 1, fails, warns)
            table = []
    if table:
        check_table(table, len(lines) - len(table) + 1, fails, warns)
    return fails, warns


def check_format(lines: list):
    """原 check_report.py 全套格式检查，返回 (bullets, fails, warns)。"""
    fails = []
    first_h2 = next((i for i, l in enumerate(lines) if l.startswith("## ")), None)
    prefix = lines[:first_h2] if first_h2 is not None else lines[:40]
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
    in_code = False
    for i, raw in enumerate(lines):
        s = raw.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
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
    in_code = False
    for raw in lines:
        s = raw.strip()
        if s.startswith("```"):
            if cur:
                tables.append(cur)
                cur = []
            in_code = not in_code
            continue
        if in_code:
            continue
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
    """F1：判定条目格式（§6.1/§6.2/§6.7），且全文须至少含 1 条判定 bullet。"""
    bullets, fails = _check_bullets(lines)
    if bullets == 0:
        add("FAIL", "F1", "全文未检出任何判定条目（须至少有 1 条以 ✅/❓/❌/➖ 开头的判定 bullet）")
        return
    if fails:
        add("FAIL", "F1", f"判定条目格式违例 {len(fails)} 处，首处：{fails[0]}")
    else:
        add("PASS", "F1", f"判定条目 {bullets} 条，标记/字数(≤120)/禁词全部合规")


def check_f2(lines: list, add) -> None:
    """F2：表格规范（§6.6 年份倒序 FAIL；判定列裸词缺 emoji WARN）。"""
    fails, warns = _check_tables(lines)
    if fails:
        suffix = f"（另含 {len(warns)} 处判定列缺 emoji）" if warns else ""
        add("FAIL", "F2", f"表格年份排序违例 {len(fails)} 处，首处：{fails[0]}{suffix}")
    elif warns:
        add("WARN", "F2", f"表格判定列缺 emoji {len(warns)} 处，首处：{warns[0]}")
    else:
        add("PASS", "F2", "表格年份倒序与判定列 emoji 均合规")


def check_f3(lines: list, add) -> None:
    """F3：元信息后置（§6.8 第一屏不得出现含市场/报告期/数据来源 ≥2 项的块或键值行）。"""
    first_h2 = next((i for i, l in enumerate(lines) if l.startswith("## ")), None)
    prefix = lines[:first_h2] if first_h2 is not None else lines[:40]
    fails = []
    check_meta_front(prefix, fails)
    if fails:
        add("FAIL", "F3", fails[0])
    else:
        add("PASS", "F3", "第一屏无前置元信息，符合 §6.8 元信息后置规范")


def check_f4(lines: list, add) -> None:
    """F4：单一币种（§6.7 正文括号外不得出现 ≥2 种币种代码）。"""
    fails = []
    check_currency(lines, fails)
    if fails:
        add("FAIL", "F4", fails[0])
    else:
        add("PASS", "F4", "正文金额币种单一（符合 §6.7）")


def check_s1(lines: list, add) -> None:
    """S1：排雷九节主体与数据口径节齐备。"""
    titles = [t for t, _, _ in _iter_h2_sections(lines)]
    missing = [name for name in S1_REQUIRED_SECTIONS if not any(name in t for t in titles)]
    if missing:
        add("FAIL", "S1", "缺少必需 ## 章节：" + "、".join(missing))
    else:
        add("PASS", "S1", f"排雷主体与数据口径节齐备（{len(S1_REQUIRED_SECTIONS)}/{len(S1_REQUIRED_SECTIONS)}）")


def check_s2(lines: list, add) -> None:
    """S2：判断—证伪对照表（含「证伪」的 ## 节 + 表头含作废条件/观察时点/去处 + ≥1 非空数据行）。"""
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
            col_indices = []
            for req in S2_REQUIRED_COLS:
                idx = next((i for i, h in enumerate(header_cells) if req in h), None)
                if idx is not None:
                    col_indices.append(idx)
            if len(col_indices) < len(S2_REQUIRED_COLS):
                continue
            found_valid_header = True
            data_rows = []
            for row in tbl[1:]:
                if SEP_ROW_RE.match(row):
                    continue
                cells = [c.strip() for c in row.strip().strip("|").split("|")]
                if all(
                    i < len(cells) and bool(re.sub(r"[\s\-—–_]", "", cells[i]))
                    for i in col_indices
                ):
                    data_rows.append(cells)
            if data_rows:
                add("PASS", "S2", f"判断—证伪对照表齐备（含作废条件/观察时点/去处，非空数据行 {len(data_rows)} 条）")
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
    for idx, line in enumerate(lines, start=1):
        cleaned = _mask_s3_exemptions(line)
        m = S3_FORBIDDEN_RE.search(cleaned)
        if m:
            hits.append((idx, m.group(0), line.strip()))
    if hits:
        ln, tok, txt = hits[0]
        add("FAIL", "S3", f"检出荐股/买卖建议词 {len(hits)} 处，首处第 {ln} 行命中「{tok}」：{txt[:60]}")
    else:
        add("PASS", "S3", "无荐股与买卖建议词（遵守排雷≠选股）")


def _unique_ordered(items: list) -> list:
    seen = set()
    out = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def check_v1(lines: list, add, mode: str = "cloud") -> None:
    """V1：计算留痕门（按 mode 分叉，正证据制，拒绝空话绕过）。"""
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
            "缺少计算留痕内容（须在「数据口径」「判定—证据对照表」或「附录：计算/复核/留痕」节提供留痕）",
        )
        return

    has_ledger_marker = bool(V1_LEDGER_MARKER_RE.search(trace_text))
    has_formula = bool(V1_FORMULA_RE.search(trace_text))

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
            add("PASS", "V1", "云端留痕含手算台账正证据（标识 + 具体算式）且全文零 *.py 引用")
        else:
            add(
                "FAIL",
                "V1",
                "云端留痕缺手算台账正证据（须同时含「手算台账」/references//data-requirements.md/*.bc 标识"
                "与具体算式；空话不算正证据）",
            )
        return

    if mode == "local":
        scripts = _unique_ordered(PYSCRIPT_RE.findall(trace_text))
        if scripts:
            add("PASS", "V1", f"本地留痕含计算脚本留痕（{'、'.join(scripts[:5])}）")
        elif has_ledger_marker and has_formula:
            add("PASS", "V1", "本地留痕含手算台账正证据（标识 + 具体算式）")
        else:
            add(
                "FAIL",
                "V1",
                "本地留痕缺计算依据（须在留痕节包含 *.py 脚本留痕，或手算台账标识 + 具体算式）",
            )
        return

    raise ValueError(f"unsupported mode: {mode!r} (expected 'cloud' or 'local')")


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
    check_v1(lines, add, mode=mode)
    return results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="risk-scan 报告断言共用层（F1–F4 / S1–S3 / V1）；推荐通过 lint_report.py 调用"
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
