#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""triage_check.py — L1 溯源 checklist 里「能机械判」的那部分。

对应 ./triage-checklist.md 的条目：
  R1 L1-2 引用行号存在性       —— 行号超出源文件行数 → 硬伤
  R2 L1-2 引用主题锚定         —— 引用附近点名的专有词（--lexicon）在引用区间里找不到 → 疑点
  R3 L1-4 币种标签/跨币种相加  —— 跨币种相加、同一金额两个币种标签、港元数标成亿元 → 硬伤
  R4 L1-6 口径措辞             —— 「连续第 N 个季度」类判断缺单季序列 → 疑点
  R5 L1-8 L3 标注              —— 正文引用 transcript/亿美元类数字但附近无 L3 → 疑点
  R6 L1-9 复算式复算           —— 「A op B = C」复算不符 → 硬伤
  R7 引用文件名缺失            —— 未写文件名前缀的引用，主题词只在别的源文件同名行出现 → 疑点
  R8 行号主题不符              —— 本行主题词（--lexicon）在引用区间（含 ±3 行邻域）里全都找不到 → 疑点

扫描范围：报告的**所有行**，含表格行（`| ... | 原文 Lxxx |`）——R7/R8 正是为表格行
「载体列」写的，L346-L347 那种错就藏在表格里，只扫正文段落会漏。

用法：
  python3 triage_check.py --report <报告.md> \
      --txt q3=<q3.txt> --txt h1=<h1.txt> --txt q1=<q1.txt> --txt transcript=<t.md> \
      [--default q3] [--lexicon <词表.txt>] [--json]
  python3 triage_check.py --samples <样本.md> --txt ... --lexicon ...   # 每行一条，行首 [ID]
  python3 triage_check.py --selftest                                    # 解析器自检

退出码：0=无硬伤且≤1疑点；1=无硬伤且≥2疑点（应升级 L2）；2=有硬伤；3=有硬伤且≥2疑点（应升级 L2）。

局限（明写，别当保证）：只覆盖机械可判部分。论证悬空（L2-B1）、证伪表行数（L2-F1）、
抽样是否覆盖转抄层、语义层面「区间内容是否真在讲这个主题」仍需人工回读。
"""
import argparse
import json
import os
import re
import sys

HARD, DOUBT = "硬伤", "疑点"

SPECIFIC_PREFIX = re.compile(r"(transcript|H1|h1|中期报告|中报|Q1|q1|一季度|Q3|q3|三季)", re.I)
SPECIFIC_PREFIX_MAP = {"transcript": "transcript", "h1": "h1", "中期报告": "h1", "中报": "h1",
                       "q1": "q1", "一季度": "q1", "q3": "q3", "三季": "q3"}
PAREN_AFTER = re.compile(r"\s*[（(]([^）)]{0,60})[）)]")
GENERIC_LABELS = {"经营数据", "运营数据", "业务数据", "相关数据", "数据", "原文", "季报", "年报", "业绩"}

# 引用锚词：Lxxx 前面 14 字内出现才算「引用」，否则可能是判断编号（如证伪表里的 (L161-L164)）
ANCHOR_RE = re.compile(r"原文|来源|公告|报告|演示|新闻稿|附注|首页|transcript|H1|Q1|Q3|中期报告|中报|一季度|三季", re.I)
TOPIC_WINDOW = 3        # 主题词核区间向两侧各放宽几行（表格/换行会把一句话切断）

FW = {"＝": "=", "＋": "+", "－": "-", "−": "-", "×": "*", "÷": "/", "％": "%", "／": "/",
      "０": "0", "１": "1", "２": "2", "３": "3", "４": "4", "５": "5",
      "６": "6", "７": "7", "８": "8", "９": "9",
      "（": "(", "）": ")"}
SENT_PUNCT = set("，。；、：！？,;:!?")


def norm(s):
    for k, v in FW.items():
        s = s.replace(k, v)
    return s


NUM_RE = re.compile(r"-?\d[\d,]*\.?\d*")
AMT_RE = re.compile(r"(-?\d[\d,]*\.?\d*)\s*(亿港元|億港元|亿港币|亿人民币|亿元|億|亿|百万|萬|港元|港币|元)")
CITE_RE = re.compile(r"L(\d{2,6})(?:\s*[-–~]\s*L?(\d{2,6}))?")
KEEP = set("0123456789.,+-*/() ")


def to_float(tok):
    return float(tok.replace(",", ""))


# ---------------- 复算式（R6） ----------------

UNIT_SCALE = [("百万", 1e6), ("百萬", 1e6), ("亿港元", 1e8), ("億元", 1e8), ("亿", 1e8),
              ("萬", 1e4), ("万", 1e4), ("千元", 1e3)]


def scale_units(seg):
    """把「608,579 百万元」这类带单位的数换成纯数字，便于参与算式复算。"""
    s = norm(seg)
    for unit, scale in UNIT_SCALE:
        pat = re.compile(r"(\d[\d,]*\.?\d*)\s*" + unit)
        s = pat.sub(lambda m, sc=scale: "%.6f" % (to_float(m.group(1)) * sc), s)
    return s


def _chunks(seg):
    """把一段文字切成可解析的候选表达式：CJK/拉丁噪声按上下文允许 0-4 字，否则断句。"""
    s = scale_units(seg)
    out, buf = [], []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch in KEEP:
            buf.append(ch)
            i += 1
            continue
        j = i
        while j < n and s[j] not in KEEP:
            j += 1
        noise = s[i:j]
        prev = "".join(buf).rstrip()[-1:] or ""
        nxt = ""
        k = j
        while k < n and s[k] == " ":
            k += 1
        if k < n:
            nxt = s[k]
        allowed = (len(noise.strip()) <= 4
                   and not any(ch in SENT_PUNCT for ch in noise)
                   and ((prev in "+-*/(()" and (nxt.isdigit() or nxt == ""))
                        or (prev.isdigit() and nxt == ")")))
        if allowed:
            buf.append(" ")
        else:
            out.append("".join(buf))
            buf = []
        i = j
    out.append("".join(buf))
    return [c.strip() for c in out if c.strip()]


def _parse(cleaned):
    pos = [0]

    def peek():
        while pos[0] < len(cleaned) and cleaned[pos[0]] == " ":
            pos[0] += 1
        return cleaned[pos[0]] if pos[0] < len(cleaned) else ""

    def expr():
        val = term()
        while True:
            c = peek()
            if c and c in "+-":
                pos[0] += 1
                r = term()
                val = val + r if c == "+" else val - r
            else:
                return val

    def term():
        val = unary()
        while True:
            c = peek()
            if c and c in "*/":
                pos[0] += 1
                r = unary()
                if r == 0:
                    raise ZeroDivisionError
                val = val * r if c == "*" else val / r
            else:
                return val

    def unary():
        c = peek()
        if c == "-":
            pos[0] += 1
            return -unary()
        if c == "+":
            pos[0] += 1
            return unary()
        if c == "(":
            pos[0] += 1
            v = expr()
            if peek() != ")":
                raise ValueError
            pos[0] += 1
            return v
        m = re.match(r"\d[\d,]*\.?\d*", cleaned[pos[0]:])
        if not m:
            raise ValueError
        pos[0] += m.end()
        return to_float(m.group(0))

    try:
        v = expr()
        if peek() != "":
            return None
        return v
    except Exception:
        return None


def eval_expr(seg):
    best = None
    for chunk in _chunks(seg):
        if re.match(r"^\s*\d{4}-\d{1,2}-\d{1,2}\s*$", chunk):
            continue          # 日期不是算式
        if not re.search(r"\d\s*[+\-*/]\s*[\d(]", chunk):
            continue          # 必须是一处「数字 op 数字」的算术，不是若干数字并排
        if chunk.count("(") != chunk.count(")"):
            continue
        v = _parse(chunk)
        if v is not None:
            best = v
    return best


def first_number(seg):
    seg = norm(seg)
    for m in re.finditer(r"([-+]?\s*\d[\d,]*\.?\d*)\s*(%|pct)?", seg):
        # 「L66」「L1,234」是引用行号，不是数值——别把行号当算式结果
        if seg[:m.start(1)].rstrip()[-1:] in ("L", "l", "Ｌ"):
            continue
        return to_float(m.group(1).replace(" ", "")), bool(m.group(2))
    return None


def check_equations(line):
    ok, bad = [], []
    segs = norm(line).split("=")
    if len(segs) < 2:
        return ok, bad
    for i in range(len(segs) - 1):
        lhs = eval_expr(segs[i])
        rhs = first_number(segs[i + 1])
        if lhs is None or rhs is None:
            continue
        rv, is_pct = rhs
        target = rv / 100.0 if is_pct else rv
        if target == 0:
            continue
        expr_txt = " ".join(segs[i].split())[-55:]
        if _match(lhs, rv, is_pct):
            ok.append((expr_txt, lhs, target))
        else:
            bad.append((expr_txt, lhs, target))
    return ok, bad


# ---------------- 源文件与引用 ----------------

class Sources:
    def __init__(self, mapping, default, lexicon):
        self.mapping = {}
        for key, path in mapping.items():
            if path and os.path.exists(path):
                with open(path, encoding="utf-8", errors="replace") as fh:
                    self.mapping[key] = fh.read().split("\n")
            else:
                self.mapping[key] = None
        self.default = default
        self.lexicon = [w for w in lexicon if w]

    def pick(self, line, start):
        """取引用前最近的一个「具体」来源前缀（transcript/h1/q1/q3），没有就用默认源。"""
        return self.resolve(line, start)[0]

    def resolve(self, line, start):
        """返回 (源 key, 是否显式写了文件名/来源前缀)。"""
        key = self.default
        best = -1
        explicit = False
        for m in SPECIFIC_PREFIX.finditer(line, 0, start):
            if m.start() > best:
                best = m.start()
                explicit = True
                key = SPECIFIC_PREFIX_MAP[m.group(1).lower()]
        return key, explicit

    def exists_in(self, key, a, b):
        lines = self.mapping.get(key)
        return bool(lines) and a >= 1 and b <= len(lines)

    def window_has(self, key, a, b, word):
        """引用区间向两侧各放宽 TOPIC_WINDOW 行后，是否含该词（不分大小写）。"""
        lines = self.mapping.get(key)
        if not lines or a < 1 or b > len(lines):
            return False
        lo = max(0, a - 1 - TOPIC_WINDOW)
        seg = "\n".join(lines[lo:min(len(lines), b + TOPIC_WINDOW)])
        return word.lower() in seg.lower()

    def knows(self, key, word):
        """该词是否在这份源文件里出现过——不出现说明比不了（多为中英译名差，如 Hunyuan/混元）。"""
        lines = self.mapping.get(key)
        return bool(lines) and word.lower() in "\n".join(lines).lower()

    def span(self, key, a, b):
        lines = self.mapping.get(key)
        if not lines:
            return None
        if a < 1 or b > len(lines):
            return False
        return "\n".join(lines[a - 1:b])


def check_citations(lineno, line, src):
    hits = []
    for m in CITE_RE.finditer(line):
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else None
        key = src.pick(line, m.start())
        span = src.span(key, a, b or a)
        rng = "L%s%s" % (m.group(1), ("-L" + m.group(2)) if b else "")
        if span is None:
            hits.append((DOUBT, "R1", lineno, "引用 %s 的源文件（%s）未提供，无法核行号" % (rng, key)))
            continue
        if span is False:
            hits.append((HARD, "R1", lineno, "行号 %s 超出源文件 %s 的行数——行号不存在" % (rng, key)))
            continue
        pm = PAREN_AFTER.match(line, m.end())
        label = pm.group(1).strip() if pm else ""
        kws = [w for w in src.lexicon if label and w.lower() in label.lower()]
        if kws and not any(w.lower() in span.lower() for w in kws):
            hits.append((DOUBT, "R2", lineno,
                         "引用 %s 的括号标注点名了 %s，但该区间里找不到——疑似指到隔壁表/隔壁段"
                         % (rng, "/".join(kws[:4]))))
        elif label in GENERIC_LABELS:
            hits.append((DOUBT, "R2", lineno,
                         "引用 %s 的括号标注是泛称「%s」，无法核主题——需回原文读该区间"
                         % (rng, label)))
    return hits


def collect_cites(line):
    """抽出这一行的「真引用」：Lxxx 前 14 字内要有锚词（原文/来源/公告/附注/文件名…）。

    返回 (原串, 起, 止, 在行内的位置)。证伪表里的 (L161-L164) 这种判断编号前面没有锚词，
    不当引用处理——否则会拿判断编号去核原文行号，成假阳性。
    """
    out = []
    for m in CITE_RE.finditer(line):
        pre = line[max(0, m.start() - 14):m.start()]
        if not ANCHOR_RE.search(pre):
            continue
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else a
        out.append((m.group(0), a, b, m.start()))
    return out


def check_citation_topic(lineno, line, src):
    """R7 引用文件名缺失 / R8 行号主题不符。

    做法（按行分组，同一行多条引用视为一组）：
      1. 本行出现的词表词 = 主题词；任一条引用区间（±3 行）里能找到 → 该词算交代了。
      2. 只要有一个主题词交代了，整行不判（可能是命名差异/一词多指，交 L2）；全都交代不了才往上报。
      3. 全组都找不到时，再看「同名行号」在别的源文件里有没有这个词：
         有 → R7（该写文件名没写，指到了另一份文件）；没有 → R8（行号内容与主题不符）。
      4. 主题词在引用所指的源文件里都不出现（多为中英译名差，如 Hunyuan/混元）→ 比不了，跳过。
      5. 引用行号越界/源文件未提供 → 交给 R1，这里不重复报。
    """
    hits = []
    if not src.lexicon:
        return hits
    resolved = []
    cites = collect_cites(line)
    if not cites:
        return hits
    for tok, a, b, pos in cites:
        key, explicit = src.resolve(line, pos)
        resolved.append((tok, a, b, key, explicit))
    for tok, a, b, key, _e in resolved:
        if not src.exists_in(key, a, b):
            return hits                      # 越界/未提供 → 归 R1
    low = line.lower()
    words, seen = [], set()
    for w in src.lexicon:
        wl = w.lower()
        if wl in low and wl not in seen:
            seen.add(wl)
            words.append(w)
    pend, ok_words = [], []
    for w in words:
        # 只在本份源文件里确实出现过该词的引用上比——中英译名差（Hunyuan/混元）比不了，别报
        comparable = [(tok, a, b, key, explicit) for tok, a, b, key, explicit in resolved
                      if src.knows(key, w)]
        if not comparable:
            continue
        if any(src.window_has(key, a, b, w) for _t, a, b, key, _e in comparable):
            ok_words.append(w)
            continue                         # 这一行某条引用区间里就有，主题对得上
        pend.append((w, comparable))
    if not pend or ok_words:
        return hits          # 本行只要有一个主题词对得上，就不判（可能是命名差异，交 L2）
    for w, comparable in pend[:1]:           # 只报第一条，别刷屏
        other_hit = None
        for tok, a, b, key, explicit in comparable:
            if explicit:
                continue                     # 已写文件名，不欠前缀
            for other in src.mapping:
                if other == key:
                    continue
                if src.window_has(other, a, b, w):
                    other_hit = (tok, other, key)
                    break
            if other_hit:
                break
        if other_hit:
            tok, other, key = other_hit
            hits.append((DOUBT, "R7", lineno,
                         "引用 %s 没写文件名前缀（按默认源 %s 核），但「%s」只在 %s 的同名行出现"
                         "——疑似文件名缺失，指到了另一份文件" % (tok, key, w, other)))
        else:
            srcs = "/".join(sorted({c[3] for c in comparable}))
            hits.append((DOUBT, "R8", lineno,
                         "引用 %s 附近（%s，含 ±%d 行）找不到本行主题词「%s」——行号主题不符，"
                         "疑似指到隔壁表/隔壁段" % (comparable[0][0], srcs, TOPIC_WINDOW, w)))
    return hits


def check_currency(lineno, line):
    hits = []
    seen = {}
    for amt, unit in AMT_RE.findall(norm(line)):
        seen.setdefault(amt.replace(",", ""), set()).add(unit.replace("億", "亿").replace("港币", "港元"))
    for amt, units in seen.items():
        if len(units) > 1:
            hits.append((HARD, "R3", lineno, "同一金额 %s 出现两种币种标签：%s" % (amt, "/".join(sorted(units)))))
    pairs = re.findall(
        r"(\d[\d,]*\.?\d*)\s*(亿港元|亿元|亿)\s*[+＋]\s*[^，。；;、]{0,14}?(\d[\d,]*\.?\d*)\s*(亿港元|亿元|亿)",
        norm(line))
    for a, ua, b, ub in pairs:
        if ua != ub:
            hits.append((HARD, "R3", lineno, "跨币种直接相加：%s %s + %s %s" % (a, ua, b, ub)))
    return hits


def check_currency_label(lineno, line, src):
    hits = []
    if not re.search(r"亿(元|人民币)", line) or re.search(r"港元|港幣|港币", line):
        return hits
    for m in CITE_RE.finditer(line):
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else None
        key = src.pick(line, m.start())
        span = src.span(key, a, b or a)
        if span and re.search(r"港元|港币|港幣", span):
            hits.append((HARD, "R3", lineno,
                         "金额标为亿元，但引用区间 L%s%s（%s）是港元——币种标签错"
                         % (m.group(1), ("-L" + m.group(2)) if b else "", key)))
            break
    return hits


def check_period_claim(lineno, line):
    hits = []
    if re.search(r"连续第?[一二三四五1-9]个?季度|连续[两二三四\d]季|连续第[一二三四]季", line):
        if not re.search(r"Q1|Q2|Q3|单季", line):
            hits.append((DOUBT, "R4", lineno,
                         "出现「连续第 N 季」类判断但没有单季序列支撑（累计/单季口径可能混用）"))
    return hits


def check_l3(lineno, line, block):
    hits = []
    if line.lstrip().startswith("|"):
        return hits          # 表内数字的来源注在表下，不在单元格里
    if re.search(r"\d\s*亿美元|transcript", line, re.I) and "L3" not in block:
        hits.append((DOUBT, "R5", lineno,
                     "正文引用 transcript / 第三方数字但附近没有 L3 标注（L3 不得作结论唯一支撑）"))
    return hits


# ---------------- 主流程 ----------------

def run_report(path, src):
    with open(path, encoding="utf-8", errors="replace") as fh:
        lines = fh.read().split("\n")
    findings, eq_ok, eq_bad = [], [], []
    for i, line in enumerate(lines, 1):
        block = "\n".join(lines[max(0, i - 9):min(len(lines), i + 8)])
        findings += check_citations(i, line, src)
        findings += check_citation_topic(i, line, src)
        findings += check_currency(i, line)
        findings += check_currency_label(i, line, src)
        findings += check_period_claim(i, line)
        findings += check_l3(i, line, block)
        ok, bad = check_equations(line)
        eq_ok += [(i, e) for e in ok]
        for e in bad:
            eq_bad.append((i, e))
            findings.append((HARD, "R6", i,
                             "复算式不符：%s → 算得 %s，报告写 %s" % (e[0], round(e[1], 6), round(e[2], 6))))
    return findings, eq_ok, eq_bad, len(lines)


def run_samples(path, src):
    rows = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh.read().split("\n"):
            m = re.match(r"\[([A-Za-z0-9\-]+)\]\s*(.*)", line.strip())
            if not m:
                continue
            sid, text = m.group(1), m.group(2)
            findings = []
            findings += check_citations(0, text, src)
            findings += check_citation_topic(0, text, src)
            findings += check_currency(0, text)
            findings += check_currency_label(0, text, src)
            findings += check_period_claim(0, text)
            findings += check_l3(0, text, text)
            _, bad = check_equations(text)
            for e in bad:
                findings.append((HARD, "R6", 0, "复算式不符：%s → 算得 %s，报告写 %s"
                                 % (e[0], round(e[1], 6), round(e[2], 6))))
            rows.append((sid, text, findings))
    return rows


def _match(lhs, rv, is_pct):
    target = rv / 100.0 if is_pct else rv
    if target == 0:
        return False
    # 百分数按「0.1pct 绝对」容差（舍入），普通数值按 0.5% 相对容差 + 单位换算
    if is_pct:
        tol = max(abs(target) * 0.005, 0.001)
    else:
        tol = max(abs(target) * 0.005, 0.0005)
    for factor in (1.0, 1e2, 1e4, 1e6, 1e8):
        if abs(lhs - target * factor) <= tol * factor:
            return True
    return False


def selftest(src=None):
    good = [
        ("983.26 − 游戏 476 − 189", 318.26, False),
        ("(43,049 − 36,242) ÷ (207,336 − 192,869)", 47.1, True),
        ("70.3226 × 0.8584", 60.36, False),
        ("24,408,472,072.15 + 7,032,259,517.04", 314.40, False),
        ("(659 + 665) ÷ (591.77 + 636.52) − 1", 7.8, True),
        ("2,652 − 65,100 − 4,600 − 2,000", -69048, False),
    ]
    bad = 0
    for expr, want, is_pct in good:
        v = eval_expr(expr)
        ok = v is not None and _match(v, want, is_pct)
        print(("OK  " if ok else "FAIL") + "  %s → %s（期望 %s%s）"
              % (expr, None if v is None else round(v, 4), want, "%" if is_pct else ""))
        bad += 0 if ok else 1
    for expr in ["「9M OCF − 计提 capex」", "净债务 137 亿", "H1 回购 222.57 亿元"]:
        v = eval_expr(expr)
        ok = v is None
        print(("OK  " if ok else "FAIL") + "  (不应判为算式) %s" % expr)
        bad += 0 if ok else 1
    bad += _selftest_citations(src)
    return 1 if bad else 0


CITE_CASES = [
    # (说明, 输入句, 期望命中的规则集合)
    ("L346 原句（表格行、无文件名、L117 是 MAU 表而主题是 Hy4）",
     "| 2026-11-06 | Hy4 于 Agent Arena 榜单位列中国模型第一 | 原文 L117 脚注 4 |", {"R8"}),
    ("L346 订正后（写了文件名 q3 + 正确区间 L143-L149）",
     "| 2026-11-06 | Hy4 于 Agent Arena 榜单位列中国模型第一 | q3 公告 L143-L149（脚注 1） |", set()),
    ("L347 订正后（两条引用各写文件名）",
     "| 2026-11 上旬 | Hy4 正式版发布；Hy4 flash 开源 | q3 公告 L143-L149；Hy4 flash 定价 1/20 = transcript L66（0:06:17，L3） |",
     set()),
    ("同名行号指向 transcript 却没写文件名（q3 的 L66 是日期表）",
     "Hy4 flash 定价为 Hy4 的 1/20（原文 L66）", {"R7"}),
    ("同名行号写了文件名（transcript L66）",
     "Hy4 flash 定价为 Hy4 的 1/20（transcript L66）", set()),
    ("证伪表判断编号 (L163) 不是引用，且 Hunyuan 中英译名比不了",
     "| ③ | Hunyuan 4 发布后的 token 用量与 WorkBuddy 付费转化（L163） | 财报侧：WorkBuddy 词元消耗量中国最高（原文 L151-L153） |",
     set()),
]


def _selftest_citations(src):
    """R7/R8 用例：要真源文件才跑得起来；没给 --txt 就 SKIP（不算失败，但明写）。"""
    if src is None or not src.lexicon or not src.mapping.get("q3") or not src.mapping.get("transcript"):
        print("SKIP  R7/R8 用例需要 --txt q3=... --txt transcript=... --lexicon ...，本次未跑")
        return 0
    bad = 0
    for desc, text, want in CITE_CASES:
        got = {f[1] for f in check_citation_topic(0, text, src)}
        ok = got == want
        print(("OK  " if ok else "FAIL") + "  (R7/R8) %s → %s（期望 %s）"
              % (desc, "/".join(sorted(got)) or "不报", "/".join(sorted(want)) or "不报"))
        bad += 0 if ok else 1
    return bad


def _exit_code(hard, doubt):
    """退出码口径：0=无硬伤且≤1疑点；1=无硬伤且≥2疑点（应升级 L2）；2=有硬伤；3=有硬伤且≥2疑点（应升级 L2）。"""
    if hard:
        return 3 if len(doubt) >= 2 else 2
    return 1 if len(doubt) >= 2 else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report")
    ap.add_argument("--samples")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--txt", action="append", default=[], help="源文件映射 q3=/p/q3.txt，可重复")
    ap.add_argument("--default", default="q3")
    ap.add_argument("--lexicon", help="专有词表（一行一词），给了才开 R2")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--metrics-json", action="store_true",
                    help="只打一行审核度量 JSON（给 record_audit_metrics.py --l1-json 吃）")
    args = ap.parse_args()

    mapping = {}
    for item in args.txt:
        if "=" in item:
            k, v = item.split("=", 1)
            mapping[k] = v
    lexicon = []
    if args.lexicon and os.path.exists(args.lexicon):
        with open(args.lexicon, encoding="utf-8") as fh:
            lexicon = [l.strip() for l in fh if l.strip()]
    src = Sources(mapping, args.default, lexicon)

    if args.selftest:
        return selftest(src)

    if args.samples:
        out = []
        for sid, text, findings in run_samples(args.samples, src):
            out.append({"sample": sid, "verdict": "命中" if findings else "未命中",
                        "rules": sorted({f[1] for f in findings}),
                        "findings": [list(f) for f in findings], "text": text})
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0
        print("| 样本 | 结果 | 命中规则 | 证据 |")
        print("|---|---|---|---|")
        for r in out:
            ev = "；".join("[%s] %s" % (f[1], f[3]) for f in r["findings"]) or "无规则触发（脚本不可判 → L2/人工）"
            print("| %s | %s | %s | %s |" % (r["sample"], r["verdict"], "/".join(r["rules"]) or "—", ev))
        return 0

    if not args.report:
        ap.error("需要 --report / --samples / --selftest")
    findings, eq_ok, eq_bad, n = run_report(args.report, src)
    hard = [f for f in findings if f[0] == HARD]
    doubt = [f for f in findings if f[0] == DOUBT]
    if args.metrics_json:
        # 机器口径：一行 JSON，字段固定；不动下面的文本输出（不带 --metrics-json 时逐字不变）
        print(json.dumps({"report": args.report, "hard": len(hard), "doubt": len(doubt),
                          "equations_checked": len(eq_ok) + len(eq_bad),
                          "equations_bad": len(eq_bad)}, ensure_ascii=False))
        return _exit_code(hard, doubt)
    if args.json:
        print(json.dumps({"report": args.report, "lines": n,
                          "equations_checked": len(eq_ok) + len(eq_bad),
                          "equations_ok": len(eq_ok), "equations_bad": len(eq_bad),
                          "hard": [list(f) for f in hard], "doubt": [list(f) for f in doubt]},
                         ensure_ascii=False, indent=2))
    else:
        print("报告：%s（%d 行）" % (args.report, n))
        print("复算式复算：%d 条通过 / %d 条不符" % (len(eq_ok), len(eq_bad)))
        print("硬伤 %d 条 / 疑点 %d 条" % (len(hard), len(doubt)))
        for sev, rule, ln, msg in findings:
            print("  [%s][%s] L%d %s" % (sev, rule, ln, msg))
        print("判定：" + ("升级 L2（硬伤≥1 或疑点≥2）" if (hard or len(doubt) >= 2) else "L1 机械部分通过"))
    return _exit_code(hard, doubt)


if __name__ == "__main__":
    sys.exit(main())
