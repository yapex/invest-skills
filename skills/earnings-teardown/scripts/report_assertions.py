#!/usr/bin/env python3
"""报告断言共用层：H1–H8 + F1–F3 的唯一一份判据实现。

`accept_report.py`（本机执行器，含转写留档与 ACCEPT 落盘）与
`lint_report.py`（跨环境执行器，不依赖本机路径）都调本模块的 `check()`，
不许各写一套。判据文字逐字迁移自 2026-12-02 的 accept_report.py，未新增未改写。

对外契约：
    check(md_text, charts_exists, skip_fieldwork=False, md_path=None,
          transcripts_dir=None, skip_h8=False, h8_mode="local")
        -> [(编号, "PASS"|"FAIL"|"SKIP", 说明), ...]        # 编号在前
    h8_mode="skip"：跨环境执行器没有本机转写目录，H8 恒 SKIP（不探任何路径）。

内部 helper（_section / _call_periods 等）保留原名与签名，accept_report 继续对外
re-export，历史测试不受影响。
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
    find_periods,
    header_missing_fields,
    norm_period,
    split_main_aux,
)

FORBIDDEN_RE = re.compile(r"此前|改判|修正为|原判断|上期认为|升级为|变更为")
EXEMPT_MARKS = ("✓兑现", "✗未兑现", "上期判据核销")  # 判据核销表历史台账行豁免
FIELDWORK_SECTIONS = ("报告期事件时间线", "反证搜索", "盲区三分清单", "配图评审清单")
SEP_ROW_RE = _RL.SEP_ROW_RE  # markdown 表格的 |---| 分隔行
HEADING2_RE = re.compile(r"^#{2,4}\s")  # 二级及以下标题（文档大标题 '# ' 不算节）
FALSIFY_KEYS = ("### 8.3", "证伪对照表")  # 判断—证伪对照表节的两个定位方式

# ---- F3 双正证据制（跨环境 / 云端沙箱与无 Python 兜底）----
# 定位「## ... 资料链接 / 手算台账 / 自算留痕」节（兼容 14 节版 ## 十三、与旧 11 节版 ## 十、）。
# 云端正证据（任一）：
#   ① 可复核手算台账：`rules-*.md` 引用 / `.bc` 记录 / 「手算台账」字样 → PASS；
#   ② 已随 cloud-manifest.txt 上云的 `calc_verify.py` 可执行命令（含 .json 输入或指标参数）+ 算式（`A op B = C`，已先剔除 YYYY-MM-DD 日期防误判）→ PASS；
# 拦截（FAIL）：
#   - 缺节或空节；
#   - 引用未上云脚本（accept_report.py / 自定义 *.py 等）；
#   - 只写 `calc_verify.py` 名称（无可执行命令或无算式）；
#   - 「本稿无脚本参与」「以人工计算为准」等空话。
SOURCES_HEADING_RE = re.compile(r"^##\s+.*(?:资料链接|手算台账|自算留痕)")
CLOUD_ALLOWED_SCRIPTS = frozenset({"calc_verify.py"})
F3_LEDGER_RES = (
    re.compile(r"rules-[A-Za-z0-9_\-]*\.md"),      # 指向 rules 文件（rules-numeric.md 等）
    re.compile(r"[A-Za-z0-9_./\-]*[A-Za-z0-9_]\.bc\b"),  # bc 记录（calc_B.bc）
    re.compile(r"手算台账"),                        # 明确台账字样
)
F3_PYSCRIPT_RE = _RL.PYSCRIPT_RE
F3_CALC_CMD_RE = re.compile(
    r"calc_verify\.py\s+(?:[A-Za-z0-9_./\-]+\.json|--(?:rev|period|cost|np|ocf)\b)"
)
F3_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
F3_FORMULA_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|亿|万|百万|元|USD|HKD|CNY|B|mn)?\s*"
    r"[+\-−×*/÷]\s*[|(（]?\s*\d+(?:\.\d+)?[^\n=]{0,120}=\s*[−\-]?\d+(?:\.\d+)?"
)

# ---- H8 转写留档 ----
DEFAULT_TRANSCRIPTS_DIRNAME = "transcripts"  # 未传 --transcripts-dir 时取 <报告同目录>/transcripts
CALL_RE = re.compile(r"\[call\s+([^\]]+)\]")
BARE_Q_RE = re.compile(r"(?<![A-Za-z0-9])[Qq]([1-4])(?![0-9])")


def _section(lines, startswith):
    """从首个以 startswith 开头的行起到下一个 '## ' 行（或文末）；找不到返回 ("", -1, -1)。"""
    for i, line in enumerate(lines):
        if line.startswith(startswith):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("## "):
                j += 1
            return "\n".join(lines[i:j]), i, j
    return "", -1, -1


def _sources_section(lines):
    """定位「资料链接 / 手算台账 / 自算留痕」节（兼容十/十三节号），找不到返回 ("", -1, -1)。"""
    for i, line in enumerate(lines):
        if SOURCES_HEADING_RE.match(line):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("## "):
                j += 1
            return "\n".join(lines[i:j]), i, j
    return "", -1, -1


def _falsify_section(lines):
    """定位判断—证伪对照表节：'### 8.3' 标题，或含「证伪对照表」的标题行。

    节范围到下一个 '## ' / '### ' 标题（或文末），返回该节行（不含标题本身）。
    找不到返回 ([], -1, -1)。
    """
    for i, line in enumerate(lines):
        if line.startswith(FALSIFY_KEYS[0]) or (HEADING2_RE.match(line) and FALSIFY_KEYS[1] in line):
            j = i + 1
            while j < len(lines) and not (lines[j].startswith("## ") or lines[j].startswith("### ")):
                j += 1
            return lines[i + 1:j], i, j
    return [], -1, -1


_table_data_rows = _RL.count_table_data_rows


def _transcript_header_missing(path):
    """该转写头部缺哪些字段（空列表 = 来源/URL/拉取日/层级 四项齐全）。读不了返回 ['(读取失败)']。"""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ["(读取失败)"]
    return header_missing_fields(text)


def _report_period(md_text, md_path):
    """报告期间：文件名优先，其次标题/frontmatter 前 12 行。

    返回 (完整期间 | None, 裸 Qn | None)；完整期间支持 YYYYQn / YYYYHn / YYYYFY，
    裸 Qn 保留旧行为，由调用方用报告年份补齐。
    """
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
    """数 `[call ...]` 标记（同一行多个也逐个计入），取标记内期间。

    期间支持 YYYYQn / YYYYHn / YYYYFY；裸 Qn 用报告年份补齐。
    **标记内没有期间时回落到报告期**（契约 §7.7② 二选一：`[call mm:ss]` 或 `[call 节名]`）：
    本机转写没有 mm:ss 时间戳，报告只能写 `[call Q&A 第三问]` / `[call L155]`；
    这些引用指向的就是本场电话会，期间取报告期，否则「规范要求带 mm:ss」与「H8 要求带期间」互斥，
    两种写法必有一种被判死。回落的次数由 `_call_marks_without_period` 单列进 ACCEPT 说明。
    """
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
                periods.add(report_period)  # 节名 / 行号式标记：期间取报告期
    return n, periods


def _call_marks_without_period(md_text):
    """标记内未带期间的个数（H8 说明里注明「期间取报告期」用）。"""
    return sum(1 for line in md_text.splitlines() for m in CALL_RE.finditer(line)
               if not find_periods(m.group(1)) and not BARE_Q_RE.findall(m.group(1)))


def _nested_transcripts_dir(d):
    """ir-materials 嵌套布局：公司目录自身没有转写文件、而它的 transcripts/ 子目录有时，返回子目录。"""
    sub = d / DEFAULT_TRANSCRIPTS_DIRNAME
    if sub.is_dir() and any(sub.glob("*_transcript*.md")) and not any(d.glob("*_transcript*.md")):
        return sub
    return d


def _company_dir(md_text, root):
    """定位公司转写目录：优先 transcripts/<dir>/ 路径引用，其次目录名在正文出现最多的那个。

    扁平 `<root>/<company>/*.md` 与 ir-materials 嵌套 `<root>/<company>/transcripts/*.md` 同等对待
    （与 check_transcripts.py 的 company_dirs 同一口径：公司目录没有转写文件时回落它的 transcripts/）。
    """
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
    """H8：报告引用电话会（`[call `）时同期转写须存在且头部四项齐全。

    返回 (状态, 说明, 涉及期间集合)。skip_h8 → SKIP「(manual override)」；无 `[call ` 标记 → SKIP。
    转写根目录：transcripts_dir 显式给定 > <报告同目录>/transcripts；两级查找（扁平优先，回退公司子目录）。
    h8_mode="skip"（lint 跨环境执行器）→ 不探任何本机路径，直接 SKIP。
    """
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
        cdir = root  # 两级查找 ①：扁平布局 <transcripts_dir>/{期间}_transcript.md 优先
    else:
        cdir = _company_dir(md_text, root)  # 两级查找 ②：回退多公司子目录布局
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
        mains, auxes = split_main_aux(files)  # 主稿 = `{期间}_transcript.md` / `..._transcript_L1.md`（后者优先）
        if not files:
            # FAIL 型 1：该期一份文件都没有（连辅助源也无）
            problems.append(f"{p} 主稿文件不存在（该期无任何转写文件）")
            continue
        if not mains:
            # FAIL 型 2：只有辅助源，缺主稿（辅助源头部齐全也不算过）
            problems.append(f"{p} 缺主稿（仅有辅助源：{'、'.join(f.name for f in auxes)}）")
            continue
        main = mains[0]
        missing = _transcript_header_missing(main)
        if missing:
            # FAIL 型 3：主稿在，但自身头字段不全
            problems.append(f"{p} 主稿 {main.name} 头字段不全（缺 {'、'.join(missing)}）")
        else:
            ok.append(main.name)

    involved = "、".join(sorted(periods)) or "未解析出"
    if problems:
        return "FAIL", (f"{n_marks} 处 [call 标记，涉及期间 {involved}；{cdir.name}："
                        + "；".join(problems) + fallback_note), periods
    return "PASS", (f"{n_marks} 处 [call 标记，涉及期间 {involved}；"
                    f"{cdir.name} 主稿头部四项齐全（{'、'.join(ok)}）{fallback_note}"), periods


# ---------------------------------------------------------------- 逐条断言
# 每个 check_hN / check_fN 的判据与文案逐字照搬原 accept_report.check_report 内联块，
# 只把内层 add(status, code, desc) 换成调用方传入的 add，便于两个执行器共用。

def check_h1(lines, add):
    # ---- 硬断言：H1 结论前置 ----
    concl_idx = next((i for i, l in enumerate(lines) if l.startswith("## 结论")), -1)
    doubt_idx = next((i for i, l in enumerate(lines) if "个疑问" in l), -1)
    if concl_idx == -1:
        add("FAIL", "H1", "缺少「## 结论」节")
    elif doubt_idx == -1:
        add("FAIL", "H1", "全文未见「个疑问」疑问清单")
    elif concl_idx >= doubt_idx:
        add("FAIL", "H1", f"结论节在第 {concl_idx + 1} 行，未前置于第 {doubt_idx + 1} 行的疑问清单")
    else:
        add("PASS", "H1", f"结论节（第 {concl_idx + 1} 行）前置于疑问清单（第 {doubt_idx + 1} 行）")


def check_h2(sec_lines, add):
    # ---- 硬断言：H2 结论节六维评分表 ----
    table_rows = _table_data_rows(sec_lines)
    if table_rows >= 6:
        add("PASS", "H2", f"结论节表格行 {table_rows} 行（≥6，六维评分表齐）")
    else:
        add("FAIL", "H2", f"结论节表格行仅 {table_rows} 行（<6，六维评分表缺失或不全）")


def check_h3(judged, add):
    # ---- 硬断言：H3 结论节编号判断 ≥3 ----
    if len(judged) >= 3:
        add("PASS", "H3", f"结论节编号判断 {len(judged)} 条（≥3）")
    else:
        add("FAIL", "H3", f"结论节编号判断仅 {len(judged)} 条（<3）")


def check_h4(concl, add):
    # ---- 硬断言：H4 结论节含「未答之问」----
    if "未答之问" in concl:
        add("PASS", "H4", "结论节含「未答之问」")
    else:
        add("FAIL", "H4", "结论节未见「未答之问」")


def check_h5(lines, add):
    # ---- 硬断言：H5 第八节不得重复评分表/总判 ----
    sec8, _, _ = _section(lines, "## 八、")
    if not sec8:
        add("FAIL", "H5", "缺少「## 八、」判断与证伪条件节")
    else:
        bad = [s for s in ("| 维度 | 评分 |", "| 评分 |", "一句话总判") if s in sec8]
        if bad:
            add("FAIL", "H5", "第八节重复出现：" + "、".join(bad))
        else:
            add("PASS", "H5", "第八节无评分表/一句话总判残留")


def check_h6(lines, add):
    # ---- 硬断言：H6 禁词（判据核销台账行豁免）----
    hits = [(i + 1, l.strip()) for i, l in enumerate(lines)
            if not any(m in l for m in EXEMPT_MARKS) and FORBIDDEN_RE.search(l)]
    if hits:
        ln, txt = hits[0]
        add("FAIL", "H6", f"禁词命中 {len(hits)} 处，首处第 {ln} 行：{txt[:80]}")
    else:
        add("PASS", "H6", "禁词全文零命中")


def check_h7(lines, judged, add):
    # ---- 硬断言：H7 证伪表数据行数 ≥ 结论节编号判断数 ----
    falsify, fi, _ = _falsify_section(lines)
    if fi == -1:
        add("FAIL", "H7", "缺少判断—证伪对照表（未找到「### 8.3」或含「证伪对照表」的节）")
    elif not judged:
        add("FAIL", "H7", "结论节无编号判断，无法核证伪")
    else:
        m = _table_data_rows(falsify)
        if m >= len(judged):
            add("PASS", "H7", f"证伪表 {m} 行 ≥ 判断 {len(judged)} 条")
        else:
            add("FAIL", "H7", f"证伪表仅 {m} 行 < 判断 {len(judged)} 条")


def check_h8(md_text, md_path, transcripts_dir, skip_h8, add, h8_mode="local"):
    # ---- 硬断言：H8 转写留档（含 [call 标记则同期转写必须存在且头部齐全；--skip-h8 → SKIP manual override）----
    h8_status, h8_desc, h8_periods = _check_transcript_archive(
        md_text, md_path, transcripts_dir, skip_h8=skip_h8, h8_mode=h8_mode)
    add(h8_status, "H8", h8_desc)
    if h8_status == "FAIL":
        print(f"H8 转写留档 FAIL，涉及期间：{'、'.join(sorted(h8_periods)) or '未解析出'}",
              file=sys.stderr)


def check_f1(lines, add):
    # ---- 新稿检查：F1 四个勘查记录小节 ----
    heads = {l.strip() for l in lines if l.startswith("###")}
    missing = [s for s in FIELDWORK_SECTIONS if f"### 勘查记录·{s}" not in heads]
    if missing:
        add("FAIL", "F1", "缺少勘查记录小节：" + "、".join(missing))
    else:
        add("PASS", "F1", "四个「### 勘查记录·」小节齐全")


def check_f2(charts_exists, add, charts_optional=False):
    # ---- 新稿检查：F2 配图评审清单 ----
    if charts_exists:
        add("PASS", "F2", "配图评审清单存在且非空")
    elif charts_optional:
        # 跨环境执行器（lint_report）：云端不上图，报告目录没有配图清单属正常 → SKIP，不判 FAIL
        add("SKIP", "F2", "无配图清单（云端不上图）")
    else:
        add("FAIL", "F2", "配图评审清单缺失或为空（--charts 或 md 同目录 CHARTS-*.md）")


def check_f3(lines, add, h8_mode="local"):
    # ---- 新稿检查：资料链接/手算台账节自算留痕（跨环境走双正证据制，本机要求 .py）----
    sec_src, i, j = _sources_section(lines)
    if h8_mode == "skip":
        body = "\n".join(lines[i + 1:j]) if i != -1 else ""
        if not body.strip():
            add("FAIL", "F3", "F3 云端稿缺自算留痕/手算台账（无「资料链接/手算台账」节或该节为空）")
            return
        if any(r.search(body) for r in F3_LEDGER_RES):
            add("PASS", "F3", "云端稿含手算台账正证据（rules 引用 / bc 记录 / 手算台账）")
            return
        scripts = F3_PYSCRIPT_RE.findall(body)
        if scripts:
            bad_scripts = [s for s in scripts if s.rsplit("/", 1)[-1] not in CLOUD_ALLOWED_SCRIPTS]
            if bad_scripts:
                name = bad_scripts[0].rsplit("/", 1)[-1]
                add("FAIL", "F3", f"F3 云端稿不得引用未上云脚本：{name}（仅允许 calc_verify.py 实算留痕或手算台账）")
                return
            body_no_dates = F3_DATE_RE.sub("", body)
            if F3_CALC_CMD_RE.search(body) and F3_FORMULA_RE.search(body_no_dates):
                add("PASS", "F3", "云端稿含 calc_verify.py 实算留痕（命令+可复核算式）")
                return
            add("FAIL", "F3", "F3 云端稿引用 calc_verify.py 但缺少可执行命令（含输入 JSON/参数）或可复核算式，不算正证据")
            return
        add("FAIL", "F3", "F3 云端稿缺自算留痕/手算台账（须有 rules-*.md / .bc / 「手算台账」或 calc_verify.py 命令+算式；"
                          "「本稿无脚本参与」「以人工计算为准」这类话不算正证据）")
        return
    if ".py" in sec_src:  # 含 .py 路径即涵盖 calc_verify.py 字样
        add("PASS", "F3", "资料链接节含 .py 自算留痕")
    else:
        add("FAIL", "F3", "资料链接节未见 .py 路径或 calc_verify.py 字样")


def check(md_text, charts_exists, skip_fieldwork=False, md_path=None, transcripts_dir=None,
          skip_h8=False, h8_mode="local", charts_optional=False):
    """跑全部断言，返回 [(编号, 状态, 说明)]，状态 ∈ PASS/FAIL/SKIP。

    md_path 只用于 H8 的期间默认值（文件名）与默认转写目录；h8_mode="skip" 时完全不用，
    lint 执行器据此不依赖任何本机路径。
    charts_optional=True：没有配图清单属该执行器的正常情形（云端不上图），F2 判 SKIP 而非 FAIL。
    """
    lines = md_text.splitlines()
    results = []

    def add(status, code, desc):
        results.append((code, status, desc))

    concl, ci, cj = _section(lines, "## 结论")
    sec_lines = lines[ci + 1:cj] if ci != -1 else []
    judged = [l for l in sec_lines if re.match(r"^\s*\d+\.\s", l)]

    check_h1(lines, add)
    check_h2(sec_lines, add)
    check_h3(judged, add)
    check_h4(concl, add)
    check_h5(lines, add)
    check_h6(lines, add)
    check_h7(lines, judged, add)
    check_h8(md_text, md_path, transcripts_dir, skip_h8, add, h8_mode=h8_mode)

    # ---- 新稿检查：--skip-fieldwork 时一律 SKIP ----
    if skip_fieldwork:
        for code in ("F1", "F2", "F3"):
            add("SKIP", code, "--skip-fieldwork 跳过新稿检查")
    else:
        check_f1(lines, add)
        check_f2(charts_exists, add, charts_optional=charts_optional)
        check_f3(lines, add, h8_mode=h8_mode)

    return results
