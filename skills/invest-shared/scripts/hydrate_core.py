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
    r"(?:分部|子分部|板块|业务板块|子业务|业务线|产品线|品类|单品|产品|品牌|渠道|门店|单店|"
    r"子公司|母公司|联营|合营|云|酒|游戏|广告|搜索|金融|软件|硬件|零售|电商|芯片|汽车|医疗|物流|地产|"
    r"服务|大中华(?:区)?|美洲(?:区)?|亚太(?:区)?|日本(?:区)?|欧洲(?:区)?|北美(?:区)?|国内|本土|区域|"
    r"住宿(?:预订)?|交通(?:票务)?|商旅(?:管理)?|旅游度假|度假|外卖|到店|酒旅|会员|订阅|穿戴|配件|"
    r"其他(?:产品|业务)?|核心业务|国际平台|海外平台|国内平台|"
    r"海外|国际|中国区|相对|占|按|(?<!主营)(?<!主)业务|"
    r"非|非主营|非经常|除|不含|扣)$"
)
_CONSOLIDATED_HEAD_RE = re.compile(r"(?:总|公司|集团|合并|整体|主营|本公司)$")
_CONSOLIDATED_ANYWHERE_RE = re.compile(r"(?:公司|集团|整体|合并|本公司)")
_TICKER_OR_DOMAIN_RE = re.compile(r"^[A-Z]{2,6}$")
_PERIOD_SUFFIX_RE = re.compile(
    r"(?:(?:20\d{2}年?)?(?:第?[一二三四1-4]季度|Q[1-4]|H[12]|上半年|下半年|全年|单季|当期|同期|本期|前三季度|TTM|LTM|YTD)|FY\d{2,4}(?:Q[1-4]|H[12])?|CY\d{2,4}(?:Q[1-4]|H[12])?)$",
    re.IGNORECASE,
)
_ASCII_SEGMENT_TOKEN_RE = re.compile(r"^[A-Za-z][A-Za-z0-9.&+-]{1,24}$")
_CONSOLIDATED_PERIOD_TOKEN_RE = re.compile(
    r"^(?:FY\d{2,4}(?:Q[1-4]|H[12])?|CY\d{2,4}(?:Q[1-4]|H[12])?|Q[1-4]|H[12]|TTM|LTM|YTD|GAAP|IFRS|Non-GAAP|Non-IFRS)$",
    re.IGNORECASE,
)
_TRAILING_DONE_RE = re.compile(r"[ \t]*(?:`|\*\*|__)?DONE(?:`|\*\*|__)?[ \t]*")


def _strip_trailing_done(raw: str) -> str:
    lines = raw.rstrip().splitlines()
    while lines and (not lines[-1].strip() or _TRAILING_DONE_RE.fullmatch(lines[-1])):
        lines.pop()
    return "\n".join(lines)


def _has_excluded_prefix(clause: str, match_start: int) -> bool:
    seg = clause[max(0, match_start - 24):match_start]
    # 1. Strip paired parentheses (e.g. "其他业务（广告与金融等）" -> "其他业务")
    seg_clean = re.sub(r"[（(][^）)]{0,24}[）)]", "", seg).strip()
    if not seg_clean:
        return False
    # Examine fragment after last major clause separator (keep spaces so "住宿预订 2026Q3" stays intact)
    frag = re.split(r"[，,、；;：:]+", seg_clean)[-1].strip().rstrip("）)")
    if not frag:
        return False
    # Consolidated entity markers anywhere in the immediate prefix (e.g. "公司整体业务", "公司金融")
    # take precedence over segment words and must NEVER be exempted.
    if _CONSOLIDATED_ANYWHERE_RE.search(frag):
        return False
    raw_tail = re.split(r"[\s（(]+", frag)[-1].rstrip("）)")
    if raw_tail and _CONSOLIDATED_HEAD_RE.search(raw_tail):
        return False
    # 2. Iteratively strip trailing period modifiers (e.g. "住宿预订第三季度" -> "住宿预订")
    stripped = frag
    for _ in range(4):
        nxt = _PERIOD_SUFFIX_RE.sub("", stripped).rstrip(" \t的")
        if nxt == stripped:
            break
        stripped = nxt
    tail = re.split(r"[\s（(]+", stripped)[-1].rstrip("）)")
    if not tail or _CONSOLIDATED_HEAD_RE.search(tail):
        return False
    if _SEGMENT_PREFIX_RE.search(tail):
        return True
    if (
        _ASCII_SEGMENT_TOKEN_RE.match(tail)
        and not _CONSOLIDATED_PERIOD_TOKEN_RE.match(tail)
        and not _TICKER_OR_DOMAIN_RE.match(tail)
    ):
        return True
    return False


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
        lead_len = len(cur) - len(cur.lstrip(" "))
        cur = cur[:lead_len] + re.sub(r"  +", " ", cur[lead_len:]).rstrip()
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
        # Skip honest "no web search performed" placeholder rows emitted in offline/no-tools mode
        raw_wid = wid.strip().strip("[]` ")
        has_url = bool(re.search(r"https?://", src_s + " " + fact_s, re.I))
        blank_src = not src_s or bool(re.fullmatch(r"[—\-–无暂无n/a]+", src_s, re.I))
        if (
            not has_url
            and (
                (not re.fullmatch(r"W\d+", raw_wid, re.I) and blank_src)
                or re.search(r"(?:无|未执行|未进行|本轮无|暂无).{0,6}(?:外部)?联网|离线单轮", dim + " " + fact_s)
            )
        ):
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


_HEADING_LINE_RE = re.compile(r"^(#{1,6})\s+(.+)$")
_LIST_LINE_RE = re.compile(r"^([ \t]*)([-*+]|\d+[.)])[ \t]+(.*)$")
_JUDGE_EMOJI_BULLET_RE = re.compile(r"^\s*[-*+]\s*[✅❓❌➖]")
_STOP_SPLIT_HEADING_RE = re.compile(
    r"^(?:数据口径|3\.3\b|一手证据来源索引|外部联网(?:与竞品核查索引|风险雷达核查索引)|计算留痕|免责声明)"
)
_TRAILING_CITE_BADGE_RE = re.compile(
    r"^(?:\s*\[(?:W|E)?\d+\])+(?:\s*[（(]\s*[✅⚠️❌🟢🟡🟠🔴]\s*[）)])?"
    r"|^(?:\s*[（(]\s*[✅⚠️❌🟢🟡🟠🔴]\s*[）)])+"
)
_CIRCLED_ENUM_CHARS = "①②③④⑤⑥⑦⑧⑨⑩"
_Q1_PRICING_TOPIC_RE = re.compile(r"提价权|定价权|(?<![A-Za-z0-9])B3(?![0-9])")
_Q1_PRICING_VERDICT_RE = re.compile(r"(?:[ABC]\s*级|✅✅|行业豁免|管制核价|不适用)")


def _scan_depth0_matches(text: str, char_set: str) -> list[int]:
    """Return 0-based indices of chars in char_set at paren/quote/backtick/bold depth 0."""
    positions: list[int] = []
    paren = 0
    quote = 0
    in_bt = False
    in_bold = False
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "`":
            in_bt = not in_bt
            i += 1
            continue
        if not in_bt:
            if text[i : i + 2] == "**":
                in_bold = not in_bold
                i += 2
                continue
            ch = text[i]
            if ch in "（(":
                paren += 1
            elif ch in "）)":
                paren = max(0, paren - 1)
            elif ch in "「“":
                quote += 1
            elif ch in "」”":
                quote = max(0, quote - 1)
            elif paren == 0 and quote == 0 and not in_bold and ch in char_set:
                positions.append(i)
        i += 1
    return positions


def _split_sentences_keep_cites(text: str) -> list[str]:
    """Split text at depth-0 sentence endings `[。！？]`, keeping trailing `[1]`/`[W1]` and `(✅)` attached."""
    s = text.strip()
    if not s:
        return []
    out: list[str] = []
    n = len(s)
    start = 0
    i = 0
    paren = 0
    quote = 0
    in_bt = False
    while i < n:
        ch = s[i]
        if ch == "`":
            in_bt = not in_bt
            i += 1
            continue
        if not in_bt:
            if s[i : i + 2] == "**":
                i += 2
                continue
            if ch in "（(":
                paren += 1
            elif ch in "）)":
                paren = max(0, paren - 1)
            elif ch in "「“":
                quote += 1
            elif ch in "」”":
                quote = max(0, quote - 1)
            elif paren == 0 and quote == 0 and ch in "。！？":
                end_pos = i + 1
                bm = _TRAILING_CITE_BADGE_RE.match(s[end_pos:])
                if bm:
                    end_pos += bm.end()
                chunk = s[start:end_pos].strip()
                if chunk:
                    out.append(chunk)
                while end_pos < n and s[end_pos] in " \t":
                    end_pos += 1
                start = end_pos
                i = end_pos
                continue
        i += 1
    if start < n:
        tail = s[start:].strip()
        if tail:
            out.append(tail)
    return out


def _split_long_sentence_on_semicolon(sent: str, max_chars: int) -> list[str]:
    """Fallback split at depth-0 semicolons ONLY when a single sentence exceeds max_chars."""
    if len(sent) <= max_chars:
        return [sent]
    positions = _scan_depth0_matches(sent, "；;")
    if not positions:
        return [sent]
    segs: list[str] = []
    start = 0
    n = len(sent)
    for pos in positions:
        cut = pos + 1
        bm = _TRAILING_CITE_BADGE_RE.match(sent[cut:])
        if bm:
            cut += bm.end()
        part = sent[start:cut].strip()
        if part:
            segs.append(part)
        while cut < n and sent[cut] in " \t":
            cut += 1
        start = cut
    if start < n:
        tail = sent[start:].strip()
        if tail:
            segs.append(tail)
    if len(segs) <= 1:
        return [sent]

    # Merge overly tiny fragments (< 28 chars) or fragments with unbalanced ** markers
    merged: list[str] = []
    for seg in segs:
        if merged and (len(seg) < 28 or len(merged[-1]) < 28 or merged[-1].count("**") % 2 == 1):
            merged[-1] = f"{merged[-1]}{seg}"
        else:
            merged.append(seg)
    if len(merged) <= 1:
        return [sent]

    # Greedy pack into <= max_chars blocks
    packed: list[str] = [merged[0]]
    for seg in merged[1:]:
        if len(packed[-1]) + len(seg) <= max_chars:
            packed[-1] = f"{packed[-1]}{seg}"
        else:
            packed.append(seg)
    return packed


def _pack_sentences_to_chunks(text: str, max_chars: int, *, preserve_q1: bool = False) -> list[str]:
    """Group sentence/semicolon pieces into short chunks (~90-155 chars) with Q1 guard & orphan merge."""
    sents = _split_sentences_keep_cites(text)
    if not sents:
        return [text.strip()] if text.strip() else []
    pieces: list[str] = []
    for s in sents:
        pieces.extend(_split_long_sentence_on_semicolon(s, max_chars))
    if len(pieces) <= 1:
        return pieces

    need_q1 = preserve_q1 and bool(_Q1_PRICING_TOPIC_RE.search(text) and _Q1_PRICING_VERDICT_RE.search(text))
    groups: list[str] = []
    cur = pieces[0]
    for nxt in pieces[1:]:
        q1_incomplete = (
            need_q1
            and len(groups) == 0
            and not (_Q1_PRICING_TOPIC_RE.search(cur) and _Q1_PRICING_VERDICT_RE.search(cur))
        )
        if q1_incomplete or (len(cur) + 1 + len(nxt) <= max_chars):
            sep = "" if cur.endswith(("。", "！", "？", "；", ";", "：", ":")) else " "
            cur = f"{cur}{sep}{nxt}"
        else:
            groups.append(cur)
            cur = nxt
    groups.append(cur)

    if len(groups) >= 2 and len(groups[-1]) < 25 and len(groups[-2]) + len(groups[-1]) <= max_chars + 40:
        groups[-2] = f"{groups[-2]}{groups[-1]}"
        groups.pop()
    return groups


def _find_inline_enumeration(text: str, max_chars: int) -> tuple[str, list[str], str] | None:
    """Detect depth-0 inline enumerations (`①②...`, `其一/其二`, `首先/其次`) and return (lead, items, tail)."""
    # 1) Circled enumerators ① ② ③ ...
    c_positions = _scan_depth0_matches(text, _CIRCLED_ENUM_CHARS)
    if len(c_positions) >= 2 and text[c_positions[0]] == "①":
        # Find where the sentence containing the last circled item ends
        enum_end = len(text)
        paren = 0
        quote = 0
        in_bt = False
        i = c_positions[-1] + 1
        while i < len(text):
            ch = text[i]
            if ch == "`":
                in_bt = not in_bt
                i += 1
                continue
            if not in_bt:
                if ch in "（(":
                    paren += 1
                elif ch in "）)":
                    paren = max(0, paren - 1)
                elif ch in "「“":
                    quote += 1
                elif ch in "」”":
                    quote = max(0, quote - 1)
                elif paren == 0 and quote == 0 and ch in "。！？":
                    enum_end = i + 1
                    bm = _TRAILING_CITE_BADGE_RE.match(text[enum_end:])
                    if bm:
                        enum_end += bm.end()
                    break
            i += 1
        lead = text[:c_positions[0]].strip()
        items: list[str] = []
        for idx, pos in enumerate(c_positions):
            nxt_pos = c_positions[idx + 1] if idx + 1 < len(c_positions) else enum_end
            item = text[pos:nxt_pos].strip()
            if item:
                items.append(item)
        tail = text[enum_end:].strip()
        if len(items) >= 2:
            return lead, items, tail

    if len(text) <= min(max_chars, 85):
        return None

    # 2) Text enumerators `其一/其二` or `首先/其次` at depth 0
    t_starts: list[int] = []
    paren = 0
    quote = 0
    in_bt = False
    for idx, ch in enumerate(text):
        if ch == "`":
            in_bt = not in_bt
            continue
        if in_bt:
            continue
        if ch in "（(":
            paren += 1
        elif ch in "）)":
            paren = max(0, paren - 1)
        elif ch in "「“":
            quote += 1
        elif ch in "」”":
            quote = max(0, quote - 1)
        elif paren == 0 and quote == 0 and idx > 0:
            prev_non_ws = text[:idx].rstrip()
            if prev_non_ws and prev_non_ws[-1] in ":：；;。":
                sub = text[idx:]
                if re.match(r"^(?:其[一二三四五]|首先|其次|再次|最后)(?=[，,：:\s为是即])", sub):
                    t_starts.append(idx)

    if len(t_starts) >= 2:
        first_tok = text[t_starts[0]:t_starts[0] + 2]
        second_tok = text[t_starts[1]:t_starts[1] + 2]
        valid_pair = (
            (first_tok.startswith("其") and second_tok.startswith("其"))
            or (first_tok == "首先" and second_tok in ("其次", "再次", "最后"))
        )
        if valid_pair:
            # Find sentence boundary ending the last enumerated clause
            enum_end = len(text)
            paren = 0
            quote = 0
            in_bt = False
            i = t_starts[-1]
            while i < len(text):
                ch = text[i]
                if ch == "`":
                    in_bt = not in_bt
                    i += 1
                    continue
                if not in_bt:
                    if ch in "（(":
                        paren += 1
                    elif ch in "）)":
                        paren = max(0, paren - 1)
                    elif ch in "「“":
                        quote += 1
                    elif ch in "」”":
                        quote = max(0, quote - 1)
                    elif paren == 0 and quote == 0 and ch in "。！？":
                        enum_end = i + 1
                        bm = _TRAILING_CITE_BADGE_RE.match(text[enum_end:])
                        if bm:
                            enum_end += bm.end()
                        break
                i += 1
            lead = text[:t_starts[0]].strip()
            items = []
            for idx, pos in enumerate(t_starts):
                nxt_pos = t_starts[idx + 1] if idx + 1 < len(t_starts) else enum_end
                item = text[pos:nxt_pos].strip()
                if item:
                    items.append(item)
            tail = text[enum_end:].strip()
            if len(items) >= 2:
                return lead, items, tail

    return None


def _render_prose_chunks(
    text: str,
    *,
    max_chars: int,
    preserve_q1: bool,
    stats: dict[str, int],
    as_list_prefix: Optional[tuple[str, str]] = None,
    sub_bullet_indent: Optional[str] = None,
) -> list[str]:
    """Expand a prose paragraph or list item into readable short lines/sub-bullets with zero word loss."""
    enum = _find_inline_enumeration(text, max_chars)
    if enum is not None:
        lead, items, tail = enum
        stats["enumerations_split"] += 1
        out: list[str] = []
        if as_list_prefix is not None:
            lws, marker = as_list_prefix
            child_ind = " " * (len(lws) + len(marker))
            if lead:
                out.append(f"{lws}{marker}{lead}")
            else:
                out.append(f"{lws}{marker}{items[0]}")
                items = items[1:]
        elif sub_bullet_indent is not None:
            child_ind = f"{sub_bullet_indent}  "
            if lead:
                out.append(f"{sub_bullet_indent}- {lead}")
            else:
                out.append(f"{sub_bullet_indent}- {items[0]}")
                items = items[1:]
        else:
            child_ind = ""
            if lead:
                lead_chunks = _pack_sentences_to_chunks(lead, max_chars, preserve_q1=preserve_q1) if len(lead) > max_chars else [lead]
                out.extend(lead_chunks)
        for it in items:
            if len(it) > max_chars:
                it_chunks = _pack_sentences_to_chunks(it, max_chars, preserve_q1=False)
                out.append(f"{child_ind}- {it_chunks[0]}")
                nest_ind = f"{child_ind}  "
                for extra in it_chunks[1:]:
                    out.append(f"{nest_ind}- {extra}")
            else:
                out.append(f"{child_ind}- {it}")
        if tail:
            if as_list_prefix is not None:
                lws, marker = as_list_prefix
                t_ind = " " * (len(lws) + len(marker))
                out.extend(
                    _render_prose_chunks(
                        tail,
                        max_chars=max_chars,
                        preserve_q1=False,
                        stats=stats,
                        as_list_prefix=None,
                        sub_bullet_indent=t_ind,
                    )
                )
            elif sub_bullet_indent is not None:
                out.extend(
                    _render_prose_chunks(
                        tail,
                        max_chars=max_chars,
                        preserve_q1=False,
                        stats=stats,
                        as_list_prefix=None,
                        sub_bullet_indent=sub_bullet_indent,
                    )
                )
            else:
                out.extend(
                    _render_prose_chunks(
                        tail,
                        max_chars=max_chars,
                        preserve_q1=False,
                        stats=stats,
                    )
                )
        return out

    chunks = _pack_sentences_to_chunks(text, max_chars, preserve_q1=preserve_q1)
    if len(chunks) <= 1:
        if as_list_prefix is not None:
            lws, marker = as_list_prefix
            return [f"{lws}{marker}{chunks[0]}" if chunks else f"{lws}{marker}{text}"]
        if sub_bullet_indent is not None:
            return [f"{sub_bullet_indent}- {chunks[0]}" if chunks else f"{sub_bullet_indent}- {text}"]
        return chunks if chunks else ([text] if text else [])

    if as_list_prefix is not None:
        lws, marker = as_list_prefix
        stats["bullets_split"] += 1
        cont_indent = " " * (len(lws) + len(marker))
        out = [f"{lws}{marker}{chunks[0]}"]
        for c in chunks[1:]:
            if len(cont_indent) >= 4:
                out.append(f"{cont_indent}- {c}")
            else:
                out.append(f"{cont_indent}{c}")
        return out
    if sub_bullet_indent is not None:
        stats["bullets_split"] += 1
        out = [f"{sub_bullet_indent}- {chunks[0]}"]
        nest_ind = f"{sub_bullet_indent}  "
        for c in chunks[1:]:
            out.append(f"{nest_ind}- {c}")
        return out
    stats["paragraphs_split"] += 1
    return chunks


def format_mobile_readability(
    md_text: str,
    *,
    max_para_chars: int = 160,
    max_bullet_chars: int = 160,
    loose_list_min_chars: int = 65,
) -> tuple[str, dict[str, int]]:
    """Split oversized paragraphs/bullets & enforce clean blank-line rhythm with zero word deletion."""
    stats: dict[str, int] = {
        "paragraphs_split": 0,
        "bullets_split": 0,
        "enumerations_split": 0,
        "blank_lines_added": 0,
    }
    raw_lines = md_text.splitlines()
    # Stage 1: line-level structured expansion (strictly skipping protected blocks & stop sections)
    expanded: list[tuple[str, str]] = []  # (kind, line_text)
    # kind in {"blank", "fence", "heading", "table", "quote", "list", "prose", "cont"}
    fence: Optional[str] = None
    stop_level: Optional[int] = None
    has_trailing_done = bool(raw_lines and raw_lines[-1].strip() == "DONE")

    for idx, line in enumerate(raw_lines):
        if has_trailing_done and idx == len(raw_lines) - 1:
            expanded.append(("prose", "DONE"))
            continue
        stripped = line.strip()
        fm = _FENCE_RE.match(line.lstrip())
        if fm:
            marker = fm.group(1)[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            expanded.append(("fence", line.rstrip()))
            continue
        if fence is not None:
            expanded.append(("fence", line.rstrip()))
            continue
        if not stripped:
            expanded.append(("blank", ""))
            continue

        hm = _HEADING_LINE_RE.match(stripped)
        if hm:
            lvl = len(hm.group(1))
            htext = hm.group(2).strip()
            if stop_level is not None and lvl <= stop_level:
                stop_level = None
            if _STOP_SPLIT_HEADING_RE.search(htext):
                stop_level = lvl
            expanded.append(("heading", line.rstrip()))
            continue

        if stripped.startswith("|"):
            expanded.append(("table", line.rstrip()))
            continue
        if stripped.startswith(">"):
            expanded.append(("quote", line.rstrip()))
            continue

        lm = _LIST_LINE_RE.match(line)
        if lm:
            lws, marker, body = lm.groups()
            if stop_level is not None or _JUDGE_EMOJI_BULLET_RE.match(line):
                expanded.append(("list", line.rstrip()))
                continue
            if len(body.strip()) > max_bullet_chars or _find_inline_enumeration(body.strip(), 85) is not None:
                rendered = _render_prose_chunks(
                    body.strip(),
                    max_chars=max_bullet_chars,
                    preserve_q1=True,
                    stats=stats,
                    as_list_prefix=(lws, f"{marker} "),
                )
                for r_i, rl in enumerate(rendered):
                    if r_i == 0:
                        expanded.append(("list", rl))
                    elif _LIST_LINE_RE.match(rl):
                        # Only add blank line between top-level siblings or long child items inside Stage 2
                        expanded.append(("list", rl))
                    else:
                        expanded.append(("cont", rl))
                continue
            expanded.append(("list", line.rstrip()))
            continue

        # Normal prose line
        if stop_level is None and not re.match(r"^\*?免责声明[：:]", stripped) and (
            len(stripped) > max_para_chars or _find_inline_enumeration(stripped, 85) is not None
        ):
            rendered = _render_prose_chunks(
                stripped,
                max_chars=max_para_chars,
                preserve_q1=True,
                stats=stats,
            )
            for r_i, rl in enumerate(rendered):
                if r_i > 0:
                    expanded.append(("blank", ""))
                expanded.append(("list" if _LIST_LINE_RE.match(rl) else "prose", rl))
            continue

        expanded.append(("prose", line.rstrip()))

    # Stage 2: enforce breathing-room blank lines cleanly
    out_lines: list[str] = []
    prev_kind: Optional[str] = None
    prev_text = ""
    prev_indent = -1
    fence_out: Optional[str] = None
    in_meta_scope = False

    def _emit_blank() -> None:
        nonlocal prev_kind, prev_text, prev_indent
        if out_lines and out_lines[-1] != "":
            out_lines.append("")
            stats["blank_lines_added"] += 1
        prev_kind = "blank"
        prev_text = ""
        prev_indent = -1

    for kind, text in expanded:
        if kind == "fence":
            fm = _FENCE_RE.match(text.lstrip())
            if fm:
                marker = fm.group(1)[0]
                if fence_out is None:
                    if prev_kind not in (None, "blank"):
                        _emit_blank()
                    fence_out = marker
                    out_lines.append(text)
                    prev_kind = "fence"
                    continue
                elif fence_out == marker:
                    out_lines.append(text)
                    fence_out = None
                    prev_kind = "fence_end"
                    prev_text = text
                    continue
            out_lines.append(text)
            prev_kind = "fence"
            continue

        if fence_out is not None:
            out_lines.append(text)
            prev_kind = "fence"
            continue

        if kind == "blank":
            if out_lines and out_lines[-1] != "":
                out_lines.append("")
            prev_kind = "blank"
            prev_text = ""
            prev_indent = -1
            continue

        if text.strip() == "DONE":
            out_lines.append("DONE")
            prev_kind = "prose"
            prev_text = "DONE"
            continue

        if prev_kind == "fence_end" and prev_kind != "blank":
            _emit_blank()

        if kind == "heading":
            hm = _HEADING_LINE_RE.match(text.strip())
            htxt = hm.group(2).strip() if hm else ""
            if "数据口径" in htxt:
                in_meta_scope = True
            elif hm and len(hm.group(1)) <= 2:
                in_meta_scope = False
            if prev_kind not in (None, "blank"):
                _emit_blank()
            out_lines.append(text)
            prev_kind = "heading"
            prev_text = text
            prev_indent = -1
            continue

        if prev_kind == "heading":
            _emit_blank()

        if kind == "table":
            if prev_kind not in (None, "blank", "table"):
                _emit_blank()
            out_lines.append(text)
            prev_kind = "table"
            prev_text = text
            prev_indent = -1
            continue
        elif prev_kind == "table":
            _emit_blank()

        if kind == "quote":
            if prev_kind not in (None, "blank", "quote"):
                _emit_blank()
            out_lines.append(text)
            prev_kind = "quote"
            prev_text = text
            prev_indent = -1
            continue
        elif prev_kind == "quote":
            _emit_blank()

        if kind == "cont":
            if prev_kind not in (None, "blank"):
                _emit_blank()
            out_lines.append(text)
            prev_kind = "cont"
            prev_text = text
            continue

        if kind == "list":
            lm = _LIST_LINE_RE.match(text)
            cur_ind = len(lm.group(1)) if lm else 0
            if prev_kind == "prose":
                _emit_blank()
            elif prev_kind == "cont":
                _emit_blank()
            elif prev_kind == "list":
                if cur_ind == prev_indent:
                    if (not in_meta_scope and (len(prev_text.strip()) >= loose_list_min_chars or len(text.strip()) >= loose_list_min_chars)):
                        _emit_blank()
                elif cur_ind < prev_indent:
                    _emit_blank()
                elif cur_ind > prev_indent and len(prev_text.strip()) >= loose_list_min_chars:
                    _emit_blank()
            out_lines.append(text)
            prev_kind = "list"
            prev_text = text
            prev_indent = cur_ind
            continue

        # prose
        if prev_kind in ("list", "cont"):
            _emit_blank()
        out_lines.append(text)
        prev_kind = "prose"
        prev_text = text
        prev_indent = -1

    while out_lines and out_lines[-1] == "":
        out_lines.pop()
    return "\n".join(out_lines) + ("\n" if md_text.endswith("\n") else ""), stats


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


_SUPER_DIGITS = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_DQ_REASON_LABELS = {
    "missed_extract": "原件已披露但未抽出",
    "undisclosed": "准则/报告期未披露",
    "basis_anomaly": "口径或合理性异常",
    "industry_na": "行业不适用",
}
_DQ_SEV_LABELS = {
    "blocking": "🔴 阻断",
    "warning": "🟡 警告",
    "info": "ℹ️ 说明",
}


def load_dossier_dq(dossier: dict[str, Any], dossier_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Load data_quality_report dict from dossier['data_quality'] or sibling data_quality_report.json."""
    dq = dossier.get("data_quality")
    if isinstance(dq, dict) and dq.get("grade"):
        return dq
    if dossier_path is not None:
        cand = dossier_path.parent / "data_quality_report.json"
        if cand.is_file():
            try:
                obj = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(obj, dict) and obj.get("grade"):
                    return obj
            except Exception:
                pass
    return None


def _sup_num(n: int) -> str:
    return f"⁽{str(n).translate(_SUPER_DIGITS)}⁾"


def render_dq_badge(dq: Optional[dict[str, Any]]) -> str:
    """Render deterministic single-line data-completeness badge for the top of a report."""
    if not isinstance(dq, dict) or not dq.get("badge"):
        return ""
    badge = str(dq.get("badge") or "")
    headline = str(dq.get("headline") or "").strip()
    if headline.startswith(badge):
        headline = headline[len(badge):].lstrip("：: ")
    return f"> **数据完整度**：{badge}｜{headline}（详见文末「数据缺失与口径异常清单」）"


def inject_dq_badge(md_text: str, dq: Optional[dict[str, Any]]) -> str:
    """Insert the data-completeness badge right after the first H1 heading (idempotent)."""
    badge_line = render_dq_badge(dq)
    if not badge_line or "**数据完整度**" in md_text:
        return md_text
    lines = md_text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("# "):
            lines.insert(i + 1, "")
            lines.insert(i + 2, badge_line)
            return "\n".join(lines)
    return badge_line + "\n\n" + md_text


def find_dq_footnote_no(field: str, period: Optional[str], dq: Optional[dict[str, Any]]) -> Optional[int]:
    """Find matching footnote_no for (field, period) in dq['items']; falls back to field-only match."""
    if not isinstance(dq, dict):
        return None
    items = dq.get("items") or []
    field_aliases = {field}
    if field in ("revenue", "total_revenue", "operating_revenue"):
        field_aliases.update({"total_revenue", "operating_revenue"})
    elif field in ("ocf", "operating_cash_flow"):
        field_aliases.add("operating_cash_flow")
    elif field in ("fcf", "free_cash_flow", "capex", "capital_expenditure"):
        field_aliases.update({"capital_expenditure", "operating_cash_flow"})
    elif field in ("core_profit", "interest_expense"):
        field_aliases.add("interest_expense")
    elif field in ("parent_np", "parent_net_profit"):
        field_aliases.add("parent_net_profit")

    if period:
        for it in items:
            if it.get("field") in field_aliases and str(it.get("period") or "") == str(period):
                return int(it["footnote_no"])
    for it in items:
        if it.get("field") in field_aliases:
            return int(it["footnote_no"])
    return None


def annotate_missing_dash(
    field: str,
    period: Optional[str],
    dq: Optional[dict[str, Any]],
    used_fns: Optional[list[int]] = None,
) -> str:
    """Return '—⁽ⁿ⁾' when a missing cell matches an item in dq, else plain '—'."""
    fn = find_dq_footnote_no(field, period, dq)
    if fn is None:
        return "—"
    if used_fns is not None and fn not in used_fns:
        used_fns.append(fn)
    return f"—{_sup_num(fn)}"


def render_dq_table_footnotes(used_fns: Sequence[int], dq: Optional[dict[str, Any]]) -> str:
    """Render compact single-paragraph footnote legend for superscripts used in a table."""
    if not used_fns or not isinstance(dq, dict):
        return ""
    by_no = {int(it["footnote_no"]): it for it in (dq.get("items") or []) if it.get("footnote_no")}
    parts: list[str] = []
    for fn in sorted(dict.fromkeys(used_fns)):
        it = by_no.get(fn)
        if not it:
            continue
        lbl = _DQ_REASON_LABELS.get(str(it.get("reason_code") or ""), str(it.get("reason_code") or ""))
        parts.append(f"{_sup_num(fn)} {it.get('field_label') or it.get('field')}（{it.get('period') or '当期'}）：{lbl}——{it.get('reason_zh') or ''}")
    if not parts:
        return ""
    return "表格缺项注脚：" + "；".join(parts) + "。"


def render_dq_gap_section(dq: Optional[dict[str, Any]], ring: str = "") -> str:
    """Deterministically render the end-of-report '## 数据缺失与口径异常清单' section."""
    if not isinstance(dq, dict) or not dq.get("grade"):
        return ""
    sc = dq.get("summary_counts") or {}
    cadence_zh = "半年度披露" if dq.get("reporting_cadence") == "semiannual" else "季度披露"
    prof_zh = "金融 / 交易所" if dq.get("industry_profile") == "exchange_or_financial" else "通用非金融企业"
    checks = dq.get("sanity_checks") or []
    hard_fails = [c["id"] for c in checks if c.get("status") == "HARD_FAIL"]
    warns = [c["id"] for c in checks if c.get("status") == "WARN"]
    check_summary = (
        f"硬校验异常（{'、'.join(hard_fails)}）"
        if hard_fails
        else (f"通过（含警示 {'、'.join(warns)}）" if warns else "全部通过")
    )

    lines = [
        "## 数据缺失与口径异常清单",
        "",
        f"- **数据完整度**：{dq.get('badge')}（阻断 {sc.get('blocking', 0)} 项 · 警告 {sc.get('warning', 0)} 项 · 准则/行业说明 {sc.get('info', 0)} 项）",
        f"- **披露节奏与行业画像**：{cadence_zh} · {prof_zh} · 合理性硬校验：{check_summary}",
        "",
    ]
    items = dq.get("items") or []
    if not items:
        lines.append("本期核心三表与合理性校验全部通过，无数据缺失或口径异常项。")
        return "\n".join(lines)

    lines.extend([
        "| 角标 | 指标 | 报告期 | 级别 | 归因类别 | 说明与处理建议 |",
        "|---|---|---|---|---|---|",
    ])
    for it in items:
        fn = int(it.get("footnote_no") or 0)
        fn_str = _sup_num(fn) if fn else "—"
        field_lbl = str(it.get("field_label") or it.get("field") or "")
        per = str(it.get("period") or "—")
        sev = _DQ_SEV_LABELS.get(str(it.get("severity") or ""), str(it.get("severity") or ""))
        rc = _DQ_REASON_LABELS.get(str(it.get("reason_code") or ""), str(it.get("reason_code") or ""))
        reason_zh = str(it.get("reason_zh") or "").replace("|", "｜")
        action = str(it.get("action") or "").replace("|", "｜")
        desc = f"{reason_zh}（建议：{action}）" if action else reason_zh
        lines.append(f"| {fn_str} | {field_lbl} | {per} | {sev} | {rc} | {desc} |")
    return "\n".join(lines)


def render_dq_workup_rollup(dq: Optional[dict[str, Any]]) -> str:
    """Compact workup-level summary block for multi-ring rollup reports."""
    if not isinstance(dq, dict) or not dq.get("grade"):
        return ""
    sc = dq.get("summary_counts") or {}
    br = sc.get("by_reason") or {}
    return "\n".join([
        "### 数据质量体检摘要",
        f"- 综合评级：{dq.get('badge')}（{dq.get('headline')}）",
        f"- 分级统计：阻断 {sc.get('blocking', 0)} · 警告 {sc.get('warning', 0)} · 说明 {sc.get('info', 0)}",
        f"- 归因分布：漏抓 {br.get('missed_extract', 0)} · 口径异常 {br.get('basis_anomaly', 0)} · 未披露 {br.get('undisclosed', 0)} · 行业不适用 {br.get('industry_na', 0)}",
    ])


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
