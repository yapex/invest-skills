#!/usr/bin/env python3
"""Business-agnostic report hydration, W1/Q2/currency normalization, and grounding audit core (pure stdlib)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import report_lint  # noqa: E402

_BLOCK_RE = re.compile(r"^\s*<!--\s*BLOCK\s*:\s*([A-Za-z0-9_.\-]+)\s*-->\s*$", re.MULTILINE)
_FENCED_JSON_RE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.DOTALL | re.IGNORECASE)
_PLACEHOLDER_RE = re.compile(r"\{\{([A-Za-z0-9_.\-]+)\}\}")

_RAW_FILE_RE = re.compile(r"`?[A-Za-z0-9_\-\u4e00-\u9fff]+\.(?:txt|htm|html|pdf)`?", re.IGNORECASE)
_LINE_ANCHOR_RE = re.compile(r"(?<![A-Za-z0-9])L[1-9]\d+(?:[-–—]L?\d+)?(?!\.\d|[A-Za-z0-9])|第\s*[1-9]\d*\s*行")
_CALL_TAG_RE = re.compile(r"\[call\s+[^\]]+\]", re.IGNORECASE)
_CITE_ID_RE = re.compile(r"\[(?:E)?(\d+)\]")
_WEB_CITE_ID_RE = re.compile(r"\[(W\d+)\]", re.IGNORECASE)
_WEB_DATE_RE = re.compile(r"20\d{2}(?:[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?)?|\s*Q[1-4]|Q[1-4]|H[12]|年)?")
_EXTERNAL_WEB_CLAUSE_RE = re.compile(r"\[W\d+\]|L3-核|L1-竞品", re.IGNORECASE)
_FENCE_RE = re.compile(r"^(```+|~~~+)")

ABBR_DEFAULT_ZH: dict[str, str] = {
    "DSO": "应收账款周转天数",
    "DIO": "存货周转天数",
    "DPO": "应付账款周转天数",
    "TTM": "近 4 季滚动",
    "OCF": "经营现金流",
    "FCF": "自由现金流",
    "SBC": "股权激励费用",
    "HTM": "持有至到期",
    "RevPAR": "单房收益",
    "SAMR": "市场监管总局",
    "EBITDA": "息税折旧摊销前利润",
    "EBIT": "息税前利润",
    "CapEx": "资本开支",
    "OpEx": "营业费用",
    "SG&A": "销售及管理费用",
    "Non-GAAP": "非通用会计准则",
    "GAAP": "通用会计准则",
    "Non-IFRS": "非国际财务报告准则",
    "IFRS": "国际财务报告准则",
    "GMV": "商品交易总额",
    "ARPU": "每用户平均收入",
    "DAU": "日活跃用户",
    "MAU": "月活跃用户",
    "CAGR": "年均复合增速",
    "YoY": "同比",
    "QoQ": "环比",
    "ROIC": "投入资本回报率",
    "WACC": "加权平均资本成本",
    "DCF": "自由现金流折现",
}

_ABBR_SPEC_MAP = {name: tok_re for name, tok_re, _ in report_lint.ABBR_GLOSS_SPECS}

_GAP = r"[^。\n|，,、；;%且与及但而]{0,10}?(?:为|达到|达|约|合计|共计|实现|至|=|：|:)?\s*"
_AMT = r"([+\-−]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:亿|亿元)"
_PCT = r"([+\-−]?\d+(?:\.\d+)?)\s*%"

_GROUNDING_METRICS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("revenue", "amount", re.compile(rf"(?:营业总?收入|营收){_GAP}{_AMT}")),
    ("operating_profit", "amount", re.compile(rf"营业利润(?!率){_GAP}{_AMT}")),
    ("parent_net_profit", "amount", re.compile(rf"(?:归母净利(?:润)?|净利润){_GAP}{_AMT}")),
    ("ocf", "amount", re.compile(rf"(?:经营(?:活动)?现金流|OCF){_GAP}{_AMT}")),
    ("capex", "amount", re.compile(rf"(?:资本开支|CapEx){_GAP}{_AMT}")),
    ("fcf", "amount", re.compile(rf"(?:自由现金流|FCF){_GAP}{_AMT}")),
    ("gross_margin", "pct", re.compile(rf"毛利率{_GAP}{_PCT}")),
    ("operating_margin", "pct", re.compile(rf"营业利润率{_GAP}{_PCT}")),
    ("core_margin", "pct", re.compile(rf"核心利润率{_GAP}{_PCT}")),
    ("net_margin", "pct", re.compile(rf"(?:归母)?净利率{_GAP}{_PCT}")),
)
_HYPOTHETICAL_CLAUSE_RE = re.compile(
    r"低于|高于|跌破|突破|下破|小于|大于|若|如果|假设|作废|阈值|目标|悲观|乐观|情景|"
    r"十年|多年|近\s*\d+\s*年|以上|以下|之间|区间|均值|波动|极差|中位数|复合|"
    r"指引|预期|预测|一致预期|同行|竞品|对手|行业均值|基准|"
    r"分部|子业务|业务线|产品线|品类|单品|板块|区域|海外业务|国内业务|直营|直销|经销|渠道|"
    r"还原后|剔除|扣除(?:算力|预付|一次性|股份|非经常|影响|上述)|扣减(?:算力|预付|一次性|股份|非经常|影响|上述)|若不计|不含|撇除|排除|管理层口径|"
    r"经调整|调整后|Non-GAAP|Non-IFRS|扣非|常态化"
)
_SEGMENT_PREFIX_RE = re.compile(
    r"(?:分部|板块|子业务|业务线|产品线|品类|单品|产品|品牌|渠道|门店|单店|"
    r"子公司|母公司|联营|合营|云|酒|游戏|广告|搜索|金融|软件|硬件|零售|电商|芯片|汽车|医疗|物流|地产|"
    r"海外|国际|中国区|北美|欧洲|相对|占|按|(?<!主营)(?<!主)业务|"
    r"非|非主营|非经常|除|不含|扣)$"
)
_TRAILING_DONE_RE = re.compile(r"[ \t]*(?:`|\*\*|__)?DONE(?:`|\*\*|__)?[ \t]*")


def _strip_trailing_done(raw: str) -> str:
    lines = raw.rstrip().splitlines()
    while lines and (not lines[-1].strip() or _TRAILING_DONE_RE.fullmatch(lines[-1])):
        lines.pop()
    return "\n".join(lines)


def _has_excluded_prefix(clause: str, match_start: int) -> bool:
    seg = clause[max(0, match_start - 18):match_start]
    # Examine the token immediately preceding the metric after the last separator/space
    tail = re.split(r"[，,、；;：:\s（(]+", seg.strip())[-1]
    if not tail:
        return False
    return bool(_SEGMENT_PREFIX_RE.search(tail))


def parse_judgment(source: str | Path) -> dict[str, Any]:
    """Parse LLM judgment from Markdown `<!-- BLOCK: name -->` format or JSON fallback."""
    if isinstance(source, Path):
        raw = source.read_text(encoding="utf-8")
    else:
        p_str = str(source)
        if "\n" not in p_str and len(p_str) < 260 and Path(p_str).is_file():
            raw = Path(p_str).read_text(encoding="utf-8")
        else:
            raw = p_str

    raw = _strip_trailing_done(raw)
    stripped = raw.strip()
    if stripped.startswith("{"):
        try:
            obj = json.loads(stripped)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass

    matches = list(_BLOCK_RE.finditer(raw))
    if not matches:
        return {"raw_text": stripped}

    out: dict[str, Any] = {}
    for idx, m in enumerate(matches):
        name = m.group(1).strip()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
        body = _strip_trailing_done(raw[start:end]).strip()
        jm = _FENCED_JSON_RE.match(body)
        if jm:
            try:
                out[name] = json.loads(jm.group(1))
                continue
            except ValueError:
                pass
        elif body.startswith("{") or body.startswith("["):
            try:
                out[name] = json.loads(body)
                continue
            except ValueError:
                pass
        out[name] = body
    return out


def _lookup_path(context: dict[str, Any], key_path: str) -> tuple[bool, Any]:
    cur: Any = context
    for part in key_path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def render_placeholders(text: str, context: dict[str, Any]) -> tuple[str, list[str]]:
    """Replace `{{a.b}}` placeholders from nested context dict, returning (text, unresolved_keys)."""
    unresolved: list[str] = []

    def _repl(m: re.Match[str]) -> str:
        key = m.group(1)
        ok, val = _lookup_path(context, key)
        if not ok or val is None:
            if key not in unresolved:
                unresolved.append(key)
            return m.group(0)
        return str(val)

    return _PLACEHOLDER_RE.sub(_repl, text), unresolved


def compile_citations(
    body_text: str,
    evidence_registry: Sequence[dict[str, Any]],
    *,
    strip_call_tags: bool = True,
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Normalize `[E1]` -> `[1]`, strip raw filenames/line anchors/`[call ...]` from body, return cited entries."""
    by_num: dict[int, dict[str, Any]] = {}
    for item in evidence_registry:
        try:
            num = int(item.get("ref_num") or 0)
        except (TypeError, ValueError):
            continue
        if num > 0:
            by_num[num] = dict(item)

    cited_nums: list[int] = []

    def _norm_cite(m: re.Match[str]) -> str:
        num = int(m.group(1))
        if num in by_num and num not in cited_nums:
            cited_nums.append(num)
        return f"[{num}]"

    text = _CITE_ID_RE.sub(_norm_cite, body_text)
    notes: list[str] = []

    out_lines: list[str] = []
    fence: Optional[str] = None
    for idx, line in enumerate(text.splitlines(), 1):
        fm = _FENCE_RE.match(line.lstrip())
        if fm:
            marker = fm.group(1)[0]
            fence = marker if fence is None else (None if fence == marker else fence)
            out_lines.append(line)
            continue
        if fence is not None:
            out_lines.append(line)
            continue

        cur = line
        if _RAW_FILE_RE.search(cur):
            cur = _RAW_FILE_RE.sub("", cur)
            notes.append(f"L{idx}: 已净化正文裸文件名")
        if _LINE_ANCHOR_RE.search(cur):
            cur = _LINE_ANCHOR_RE.sub("", cur)
            notes.append(f"L{idx}: 已净化正文裸行号定位")
        if strip_call_tags and _CALL_TAG_RE.search(cur):
            cur = _CALL_TAG_RE.sub("", cur)
            notes.append(f"L{idx}: 已净化正文 [call ...] 标记")
        # Clean stray double spaces or empty parens caused by stripping
        cur = re.sub(r"[（(]\s*[）)]", "", cur)
        cur = re.sub(r"  +", " ", cur).rstrip()
        out_lines.append(cur)

    cited_entries = [by_num[n] for n in cited_nums if n in by_num]
    if not cited_entries and evidence_registry:
        cited_entries = [dict(x) for x in list(evidence_registry)[:5]]
    return "\n".join(out_lines), cited_entries, notes


def parse_web_evidence(raw_block: Any) -> list[dict[str, str]]:
    """Parse `<!-- BLOCK: web_evidence -->` from JSON list or Markdown table into normalized entries."""
    if not raw_block:
        return []
    entries: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    def _add(wid: str, dim: str, fact: str, source: str, level: str = "") -> None:
        cid = wid.strip().strip("[]` ").upper()
        if not re.fullmatch(r"W\d+", cid):
            cid = f"W{len(entries) + 1}"
        if cid in seen_ids:
            return
        fact_s = fact.strip()
        src_s = source.strip()
        if not fact_s and not src_s:
            return
        lvl_s = level.strip()
        if not lvl_s:
            lvl_s = "L1-竞品" if re.search(r"10-[KQ]|20-F|公告|年报|季报|业绩|sec\.gov|hkexnews|cninfo|alibabagroup|ir\.", src_s + " " + fact_s, re.I) else "L3-核"
        seen_ids.add(cid)
        entries.append({
            "id": cid,
            "dimension": dim.strip() or "外部核查",
            "fact": fact_s,
            "source": src_s,
            "level": lvl_s,
        })

    if isinstance(raw_block, list):
        for idx, item in enumerate(raw_block, 1):
            if not isinstance(item, dict):
                continue
            _add(
                str(item.get("id") or f"W{idx}"),
                str(item.get("dimension") or item.get("category") or "外部核查"),
                str(item.get("fact") or item.get("summary") or ""),
                str(item.get("source") or item.get("url") or ""),
                str(item.get("level") or ""),
            )
        return entries

    text = str(raw_block).strip()
    if not text or re.fullmatch(r"(?:无|暂无|本期无外部联网核查|none|n/a)[。.]?", text, re.I):
        return []

    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("|"):
            if re.match(r"^\|[\s:\-|]+\|?$", s):
                continue
            cells = [c.strip() for c in s.strip("|").split("|")]
            if len(cells) < 3:
                continue
            if re.search(r"编号|维度|事实|来源", cells[0] + cells[1]) and not re.search(r"W\d+", cells[0], re.I):
                continue
            if len(cells) >= 5:
                _add(cells[0], cells[1], cells[2], cells[3], cells[4])
            elif len(cells) == 4:
                _add(cells[0], cells[1], cells[2], cells[3])
            else:
                _add(cells[0], "外部核查", cells[1], cells[2])
        else:
            m = re.match(r"^[-*+]?\s*\[?(W\d+)\]?\s*[：:｜|]\s*(.+)$", s, re.I)
            if m:
                wid, rest = m.group(1), m.group(2)
                parts = [p.strip() for p in re.split(r"[｜|]", rest) if p.strip()]
                if len(parts) >= 3:
                    _add(wid, parts[0], parts[1], parts[2], parts[3] if len(parts) >= 4 else "")
                elif len(parts) == 2:
                    _add(wid, "外部核查", parts[0], parts[1])
                else:
                    url_m = re.search(r"(https?://\S+)", rest)
                    _add(wid, "外部核查", rest, url_m.group(1) if url_m else "")
    return entries


def validate_web_evidence(body_text: str, entries: Sequence[dict[str, str]]) -> dict[str, Any]:
    """Validate that cited `[W*]` references exist and every web evidence row carries source + date."""
    by_id = {str(e.get("id") or "").upper(): e for e in entries if e.get("id")}
    cited_ids: list[str] = []
    for m in _WEB_CITE_ID_RE.finditer(body_text or ""):
        wid = m.group(1).upper()
        if wid not in cited_ids:
            cited_ids.append(wid)
    missing_ids = [wid for wid in cited_ids if wid not in by_id]
    bad_entries: list[str] = []
    for e in entries:
        wid = str(e.get("id") or "W?")
        src = str(e.get("source") or "").strip()
        fact = str(e.get("fact") or "").strip()
        has_src = len(src) >= 4 and not re.fullmatch(r"[—\-无暂无n/a]+", src, re.I)
        has_date = bool(_WEB_DATE_RE.search(fact) or _WEB_DATE_RE.search(src))
        if not has_src or not has_date:
            bad_entries.append(f"{wid}(缺{'出处' if not has_src else ''}{'/' if (not has_src and not has_date) else ''}{'日期' if not has_date else ''})")
    ok = (len(missing_ids) == 0) and (len(bad_entries) == 0)
    return {
        "ok": ok,
        "count": len(entries),
        "cited_ids": cited_ids,
        "missing_ids": missing_ids,
        "undated_or_unsourced": bad_entries,
    }


def render_web_evidence_section(
    entries: Sequence[dict[str, str]],
    *,
    heading: str = "### 外部联网与竞品核查索引（W1–Wn）",
) -> str:
    """Render external web research evidence table cleanly for report appendix."""
    if not entries:
        return ""
    lines = [
        heading,
        "",
        "| 编号 | 核查维度 | 核实事实与日期 | 来源出处 / URL | 级别 |",
        "|---|---|---|---|---|",
    ]
    for e in entries:
        wid = e.get("id") or "W?"
        dim = str(e.get("dimension") or "外部核查").replace("|", "/")
        fact = str(e.get("fact") or "").replace("|", "/")
        src = str(e.get("source") or "").replace("|", "/")
        lvl = str(e.get("level") or "L3-核").replace("|", "/")
        lines.append(f"| [{wid}] | {dim} | {fact} | {src} | {lvl} |")
    return "\n".join(lines)


def _find_unprotected_match(line: str, rx: re.Pattern[str]) -> Optional[re.Match[str]]:
    """Find first match of rx on line outside URLs, markdown link targets, and inline code spans."""
    protected: list[tuple[int, int]] = []
    for pat in (re.compile(r"https?://\S+"), re.compile(r"\]\([^)]*\)"), re.compile(r"`[^`]*`")):
        for pm in pat.finditer(line):
            protected.append((pm.start(), pm.end()))
    for m in rx.finditer(line):
        if any(s <= m.start() < e for s, e in protected):
            continue
        return m
    return None


def _find_inline_code_match(line: str, rx: re.Pattern[str]) -> Optional[tuple[re.Match[str], int, int]]:
    """Find first match of rx inside inline backtick code outside URLs/link targets.

    Returns `(match, code_span_start, code_span_end)`.
    """
    protected: list[tuple[int, int]] = []
    for pat in (re.compile(r"https?://\S+"), re.compile(r"\]\([^)]*\)")):
        for pm in pat.finditer(line):
            protected.append((pm.start(), pm.end()))
    for cm in re.compile(r"`[^`]*`").finditer(line):
        if any(s <= cm.start() < e for s, e in protected):
            continue
        inner_m = rx.search(line, cm.start() + 1, cm.end() - 1)
        if inner_m:
            return inner_m, cm.start(), cm.end()
    return None


def auto_annotate_w1(md_text: str) -> tuple[str, list[str]]:
    """Safety-net W1 auto-annotator: inserts Chinese gloss at first unexplained abbr/internal ID."""
    hits = report_lint.scan_unexplained_abbreviations(md_text, is_html=False)
    if not hits:
        return md_text, []

    lines = md_text.splitlines()
    added: list[str] = []

    # Process by line; one pass per flagged item using exact flagged line numbers
    for hit in hits:
        lineno = int(hit["line"]) - 1
        if lineno < 0 or lineno >= len(lines):
            continue
        tok = hit["token"]
        kind = hit["kind"]
        raw_line = lines[lineno]
        if kind == "abbr":
            zh = ABBR_DEFAULT_ZH.get(tok)
            tok_re = _ABBR_SPEC_MAP.get(tok)
            if not zh or tok_re is None:
                continue
            m = _find_unprotected_match(raw_line, tok_re)
            if m is not None:
                span_s, ins_pos = m.start(), m.end()
            else:
                bt_hit = _find_inline_code_match(raw_line, tok_re)
                if bt_hit is None:
                    continue
                m, span_s, ins_pos = bt_hit
            before_ch = raw_line[span_s - 1] if span_s > 0 else ""
            after = raw_line[ins_pos:]
            if before_ch in ("（", "(") and after.startswith(("）", ")")):
                rep = f"{raw_line[span_s:ins_pos]}：{zh}"
            elif after.startswith(("（", "(")):
                rep = f"{raw_line[span_s:ins_pos]}（{zh}） "
            else:
                rep = f"{raw_line[span_s:ins_pos]}（{zh}）"
            lines[lineno] = raw_line[:span_s] + rep + after
            added.append(f"{tok}（{zh}）@L{hit['line']}")
        elif kind == "internal_id":
            id_rx = re.compile(rf"(?<![A-Za-z0-9]){re.escape(tok)}(?![A-Za-z0-9])")
            m = _find_unprotected_match(raw_line, id_rx)
            if not m:
                continue
            lines[lineno] = raw_line[:m.end()] + "（内部跟踪编号）" + raw_line[m.end():]
            added.append(f"{tok}（内部跟踪编号）@L{hit['line']}")

    return "\n".join(lines), added


def normalize_currency_and_format(
    md_text: str,
    currency: str,
    *,
    append_done: bool = False,
) -> tuple[str, list[str]]:
    """Block/replace bare currency symbols outside code fences and normalize trailing whitespace/DONE."""
    ccy = (currency or "CNY").strip().upper()
    warns: list[str] = []
    lines = md_text.splitlines()
    out: list[str] = []
    fence: Optional[str] = None

    for idx, line in enumerate(lines, 1):
        fm = _FENCE_RE.match(line.lstrip())
        if fm:
            marker = fm.group(1)[0]
            fence = marker if fence is None else (None if fence == marker else fence)
            out.append(line.rstrip())
            continue
        if fence is None and "¥" in line:
            warns.append(f"L{idx}: 检出并替换裸币种符号为 {ccy}")
            line = re.sub(r"¥\s*", f"{ccy} ", line)
        out.append(line.rstrip())

    while out and not out[-1].strip():
        out.pop()
    if append_done:
        if out and out[-1].strip() != "DONE":
            out.append("DONE")
        elif not out:
            out.append("DONE")
    return "\n".join(out) + "\n", warns


def merge_ground_truth_pools(*sources: dict[str, Any]) -> dict[str, list[float]]:
    """Merge multiple ground-truth dicts (single float or float lists) into sorted unique candidate lists."""
    merged: dict[str, set[float]] = {}
    for src in sources:
        for k, raw_val in (src or {}).items():
            if raw_val is None:
                continue
            vals = raw_val if isinstance(raw_val, (list, tuple, set)) else (raw_val,)
            for x in vals:
                if isinstance(x, (int, float)):
                    merged.setdefault(k, set()).add(round(float(x), 4))
    return {k: sorted(v) for k, v in merged.items() if v}


def _normalize_gt_pool(ground_truth: dict[str, Any]) -> dict[str, list[float]]:
    return merge_ground_truth_pools(ground_truth)


def audit_numeric_grounding(
    judgment_text: str,
    ground_truth: dict[str, Any],
    *,
    rel_tol: float = 0.03,
    pp_tol: float = 0.8,
) -> dict[str, Any]:
    """Cross-check explicit numeric claims in LLM judgment prose against multi-horizon ground-truth sets."""
    gt_pool = _normalize_gt_pool(ground_truth)
    if not gt_pool:
        return {"checked": 0, "mismatches": [], "ok": True}

    checked = 0
    mismatches: list[dict[str, Any]] = []
    for lineno, raw in enumerate(judgment_text.splitlines(), 1):
        if raw.lstrip().startswith(("#", "|", "<!--", "```")):
            continue
        for clause in re.split(r"[。；;！？\n]", raw):
            if not clause.strip() or _HYPOTHETICAL_CLAUSE_RE.search(clause) or _EXTERNAL_WEB_CLAUSE_RE.search(clause):
                continue
            for metric_key, kind, rx in _GROUNDING_METRICS:
                candidates = gt_pool.get(metric_key)
                if not candidates:
                    continue
                for m in rx.finditer(clause):
                    if _has_excluded_prefix(clause, m.start()):
                        continue
                    try:
                        claimed = float(m.group(1).replace(",", "").replace("−", "-"))
                    except ValueError:
                        continue
                    checked += 1
                    matched = False
                    nearest = candidates[0]
                    best_dist = float("inf")
                    for exp in candidates:
                        if kind == "pct":
                            dist = abs(claimed - exp)
                            ok_one = dist <= pp_tol
                        else:
                            denom = max(abs(exp), 1.0)
                            dist = abs(claimed - exp) / denom
                            ok_one = dist <= rel_tol
                        if dist < best_dist:
                            best_dist = dist
                            nearest = exp
                        if ok_one:
                            matched = True
                            break
                    if not matched:
                        mismatches.append({
                            "line": lineno,
                            "metric": metric_key,
                            "claimed": claimed,
                            "expected": round(nearest, 4),
                            "candidates": [round(x, 4) for x in candidates[:8]],
                            "clause": clause.strip()[:100],
                        })
    return {"checked": checked, "mismatches": mismatches, "ok": len(mismatches) == 0}


def check_cross_ring_conflicts(
    three_r_md: str,
    risk_md: str,
    teardown_md: Optional[str] = None,
) -> dict[str, Any]:
    """Detect deterministic contradictions across Wave-1 [3r // risk-scan] and Wave-2 teardown reports."""
    conflicts: list[dict[str, str]] = []

    risk_excluded = bool(re.search(r"⛔\s*直接排除|综合判定[：:]\s*[^\n]*直接排除", risk_md))
    risk_high = bool(re.search(r"🔴\s*高风险|综合判定[：:]\s*[^\n]*高风险", risk_md))
    r3_positive = bool(re.search(r"摘要定级[^。\n]{0,30}(?:优秀|合格)", three_r_md))

    if risk_excluded and r3_positive:
        conflicts.append({
            "code": "CROSS_RISK_EXCLUDE_VS_3R_PASS",
            "severity": "error",
            "message": "risk-scan 判「⛔ 直接排除」，但 3r 仍给「优秀/合格」定级，须强制复核降级为剔除",
        })
    elif risk_high and re.search(r"摘要定级[^。\n]{0,30}优秀", three_r_md):
        conflicts.append({
            "code": "CROSS_RISK_HIGH_VS_3R_EXCELLENT",
            "severity": "warning",
            "message": "risk-scan 判「🔴 高风险」，但 3r 定级为「优秀」，须复核 People/含金量扣分项",
        })

    if teardown_md:
        td_fcf_neg = bool(re.search(r"自由现金流[^。\n]{0,20}(?:转负|为负|-\d)", teardown_md))
        r3_cash_cow = bool(re.search(r"B4[^。\n]{0,25}✅", three_r_md))
        if td_fcf_neg and r3_cash_cow:
            conflicts.append({
                "code": "CROSS_FCF_NEG_NOTE",
                "severity": "info",
                "message": "teardown 提示当期 FCF 为负而 3r B4 标绿，需确认总览已说明周期性/扩张性 CapEx 差异",
            })

    has_error = any(c["severity"] == "error" for c in conflicts)
    return {
        "has_conflict": bool(conflicts),
        "has_blocking_conflict": has_error,
        "conflicts": conflicts,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Hydration core utilities & W1/STE/conflict checks")
    ap.add_argument("--check-conflicts", action="store_true", help="Check cross-ring conflicts")
    ap.add_argument("--r3", default=None, help="3R report path")
    ap.add_argument("--risk", default=None, help="Risk-scan report path")
    ap.add_argument("--teardown", default=None, help="Optional teardown report path")
    args = ap.parse_args(argv)

    if args.check_conflicts:
        if not args.r3 or not args.risk:
            ap.error("--check-conflicts requires --r3 and --risk")
        res = check_cross_ring_conflicts(
            Path(args.r3).read_text(encoding="utf-8"),
            Path(args.risk).read_text(encoding="utf-8"),
            Path(args.teardown).read_text(encoding="utf-8") if args.teardown else None,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 1 if res["has_blocking_conflict"] else 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
