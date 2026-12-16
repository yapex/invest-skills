#!/usr/bin/env python3
"""3r-framework 脚本共享底座——数据包读取、年报（FY）序列、字段优先级、日期键年报行识别。

存在理由（2026-11-30 P0 工程止血；2026-12-01 数据解耦）：
- 业务 skill 不碰数据源：所有脚本只吃 `../invest-shared/data-bundle.md` 契约的 `bundle.json`
  （十年 FY 序列 + 最新期 + `market_series`），不再有任何取数命令；
- 各脚本重复实现序列截取 / 字段优先级，口径漂移无人兜底。

路径约定：`scripts/_common.py` 的上一级是 skill 目录，基础层 `invest-shared` 默认取同级
`../invest-shared/scripts`（两个 skill 装在同一 skills 目录下）；换安装位置时用环境变量
`INVEST_SHARED_HOME` 指向 invest-shared skill 目录（或它的 scripts 目录），不改代码。
"""
import os
import sys
from collections import Counter, OrderedDict
from datetime import date, timedelta
from pathlib import Path
import re

_THIS_DIR = Path(__file__).resolve().parent
SKILL_DIR = _THIS_DIR.parent                                      # .../skills/3r-framework


def _import_shared_locator():
    """加载 shared_locator：若设置 INVEST_SHARED_HOME 则严格只查该路径（不回退兄弟目录）；未设置时查 ../invest-shared/scripts。"""
    raw = (os.environ.get("INVEST_SHARED_HOME") or "").strip()
    if raw:
        p = Path(raw).expanduser().resolve()
        candidates = (p, p / "scripts")
    else:
        candidates = (SKILL_DIR.parent / "invest-shared" / "scripts",)
    for cand in candidates:
        if (cand / "shared_locator.py").is_file():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            import shared_locator  # noqa: E402
            return shared_locator
    raise RuntimeError(
        "找不到基础层 invest-shared/scripts/bundle_io.py（缺 shared_locator.py）。\n"
        "请把 invest-shared 与 3r-framework 装在同一 skills 目录，或用 INVEST_SHARED_HOME 指向 invest-shared 目录。"
    )


_shared_locator = _import_shared_locator()


def shared_scripts_dir() -> Path:
    """基础层脚本目录：`INVEST_SHARED_HOME` 优先，缺省按同级安装约定 ../invest-shared/scripts。

    环境变量可指向 invest-shared skill 目录（含 scripts/bundle_io.py）或其 scripts 目录本身。
    """
    return _shared_locator.resolve_shared_scripts_dir(SKILL_DIR)


SHARED_SCRIPTS = _shared_locator.require_shared_scripts_dir(SKILL_DIR, skill_name="3r-framework")
if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))
from bundle_io import (canonical_period, extract_fx_rate, load_bundle, market_series, parse_period,  # noqa: E402,F401
                       period_parts, prev_year, quote_currency, resolve_period, scale_factor, series)


def _load_local_module(filename, alias):
    """按路径加载同目录模块并挂到专属别名，避免与兄弟 skill 同名模块在 sys.modules 冲突。"""
    return _shared_locator.load_local_module(_THIS_DIR / filename, alias)


_market_specs = _load_local_module("market_specs.py", "r3_market_specs")
MARKET_SPECS = _market_specs.MARKET_SPECS
SUPPORTED_MARKETS = _market_specs.SUPPORTED_MARKETS
currency_unit_suffix = _market_specs.currency_unit_suffix
get_market_spec = _market_specs.get_market_spec
infer_market_from_code = _market_specs.infer_market_from_code
normalize_market = _market_specs.normalize_market
requirements_path_for = _market_specs.requirements_path_for

YI = 1e8  # 数据包基本单位（元/股本数）→ 亿


def fy(bundle, field):
    """{year_int: value} 年报读数（期间键后缀 FY，财年键 `FY2026` / 旧键 `2026FY` 都认），
    值已换算为 meta.currency 基本单位；缺（null）的年份不出现。"""
    return {int(period_parts(p)[0]): v for p, v in series(bundle, field)
            if (period_parts(p) or (0, "", ""))[1] == "FY" and v is not None}


def at(bundle, field, period):
    """某期取值（基本单位）；无该期 / null → None。期间键两种写法都认（契约 §3 C14）。"""
    return dict(series(bundle, field)).get(canonical_period(period) or period) if period else None


def latest(bundle, field):
    """(data_through, value) 最新一期取值；无 → (data_through, None)。"""
    period = (bundle.get("meta") or {}).get("data_through")
    return period, at(bundle, field, period)


def pick_value(values, keys):
    """{字段: 值} 按优先级取第一个非 None 字段 → (字段名, 值)；全缺 (None, None)。

    与 pick() 的区别：这里不把缺值当 0——数据包语义 `null` = 取不到，禁止用 0 冒充。
    """
    for k in keys:
        if values.get(k) is not None:
            return k, values[k]
    return None, None


def latest_close(bundle):
    """读取包内最新收盘价 → (price, date_or_period, ccy)；无值返回 (None, None, quote_ccy)。

    兼容双币种港股包（如 meta.currency='CNY'、meta.quote_currency='HKD'、fields.close.unit='HKD'）：
    先按 quote_currency / currency 读 fields.close@data_through，无值时回落 market_series.close 末点。
    """
    meta = bundle.get("meta") or {}
    qccy = quote_currency(meta)
    through = meta.get("data_through")
    f = (bundle.get("fields") or {}).get("close")
    if isinstance(f, dict) and through:
        vals = f.get("values") or {}
        k = resolve_period(vals, through)
        raw = vals.get(k, {}).get("value") if k else None
        if raw is not None:
            unit = f.get("unit", "")
            ccy_candidates = [c for c in (qccy, meta.get("currency")) if c]
            for c in ccy_candidates:
                try:
                    return float(raw) * scale_factor(unit, c), str(meta.get("as_of") or through), c
                except ValueError:
                    continue
            raise ValueError(f"close 字段 unit {unit!r} 与 currency/quote_currency {ccy_candidates!r} 不匹配")
    ms = market_series(bundle, "close")
    pts = [(d, v) for d, v in ms if v is not None]
    if pts:
        return float(pts[-1][1]), pts[-1][0], (ms.currency or qccy)
    return None, None, qccy


def year_end_close(bundle, year, window=None):
    """财年末/年末（或 window 内最后一个交易日）收盘价 → (price, date)；序列里没有该窗 → (None, None)。

    当 window 未显式传入时：
    - 自然年（缺省或 meta.fiscal_year_end == '12-31'）沿用 ('12-15', '12-31')；
    - 非自然年（如苹果 '09-26'、微软 '06-30'）自动按 [fiscal_year_end - 16 天, fiscal_year_end + 5 天]
      构造日期窗（覆盖 52/53 周财年浮动与节假日），不再写死 12 月。
    """
    ms = market_series(bundle, "close")
    if window is not None:
        s = [(d, v) for d, v in ms if v is not None
             and d.startswith(str(year)) and window[0] <= d[5:] <= window[1]]
        return (s[-1][1], s[-1][0]) if s else (None, None)

    fye = str((bundle.get("meta") or {}).get("fiscal_year_end") or "").strip()
    if fye and fye != "12-31" and re.fullmatch(r"\d{2}-\d{2}", fye):
        try:
            anchor = date(int(year), int(fye[:2]), int(fye[3:]))
            lo = (anchor - timedelta(days=16)).isoformat()
            hi = (anchor + timedelta(days=5)).isoformat()
            s = [(d, v) for d, v in ms if v is not None and lo <= d <= hi]
            return (s[-1][1], s[-1][0]) if s else (None, None)
        except ValueError:
            pass

    s = [(d, v) for d, v in ms if v is not None
         and d.startswith(str(year)) and "12-15" <= d[5:] <= "12-31"]
    return (s[-1][1], s[-1][0]) if s else (None, None)


# ─────────────────────────── 以下为日期键行（原文抽取 / 旧格式）的纯函数，保留原签名 ───────────────────────────

def num(v):
    """字段值可能是 str/None/数字/'-'——统一兜底为 float（空值=0.0）。只用于已确认「空=0」的场合。"""
    if v in (None, "", "None", "-"):
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def pick(row, keys):
    """按优先级返回 (命中字段名, 数值)；全缺返回 (None, None)。"""
    for k in keys:
        if row.get(k) not in (None, "", "None", "-"):
            return k, num(row[k])
    return None, None


def _row_date(r):
    return str(r.get("EndDate") or r.get("date") or r.get("_date") or "")[:10]


def annual_period_end(rows):
    """识别年报期末 MM-DD：有 12-31 时沿用；否则取出现频次最高的期末月日。

    兼容非自然年财年：苹果 09-30、微软 06-30、阿里 03-31。
    无可用日期时返回 None。
    """
    dates = [_row_date(r) for r in rows or []]
    dates = [d for d in dates if len(d) == 10 and d[4] == "-" and d[7] == "-"]
    ends = [d[5:] for d in dates]
    if not ends:
        return None
    if "12-31" in ends:
        return "12-31"
    return Counter(ends).most_common(1)[0][0]


def by_annual(rows):
    """{year_str: row} 年报行索引（自动识别自然年/非自然年财年期末）。同年覆盖取最新。

    输入是带日期键（`EndDate` / `date` / `_date`）的行；数据包期间键（`YYYYFY`）请用 fy()。
    """
    out = OrderedDict()
    end = annual_period_end(rows)
    if end is None:
        return out
    suffix = "-" + end
    for r in rows or []:
        d = _row_date(r)
        if d.endswith(suffix):
            out[d[:4]] = r
    return out


# ─────────────────────────── 年报 TXT 原文抽取辅助（单位识别 / 报表锚定 / 数值解析） ───────────────────────────

_TXT_UNIT_RE = re.compile(
    r"(?:单位|單位)\s*(?:[：:]|为|為)\s*[^\n]{0,20}?(亿元|億元|百万元|百萬元|万元|萬元|千元|元)"
    r"|(?:人民币|人民幣|RMB|港币|港幣|港元|HK\$|美元|US\$)\s*(百萬元|百万元|千元|萬元|万元|億元|亿元)",
    re.IGNORECASE,
)
_TXT_UNIT_SCALE = {
    "亿元": 1e8,
    "億元": 1e8,
    "百万元": 1e6,
    "百萬元": 1e6,
    "万元": 1e4,
    "萬元": 1e4,
    "千元": 1e3,
    "元": 1.0,
}
_STMT_YEAR_RE = re.compile(r"二零[一二]\d年|20\d{2}")
_TOC_DOT_RE = re.compile(r"[\.·…]{3,}\s*\d+$")
_TOC_PAGE_PREFIX_RE = re.compile(r"^\d{1,4}[\s\t]+(?!年度?)")
_CN_NOTE_REF_RE = re.compile(
    r"^(?:[一二三四五六七八九十百]+[、.．]?[（(]\d{1,3}[）)](?:[（(][a-z0-9]{1,4}[）)])*[\s,，、;；]*)+",
    re.IGNORECASE,
)
_EN_SUBNOTE_REF_RE = re.compile(r"^(?:\d{1,2}\s*(?:\([a-z]{1,3}\)|\([ivx]{1,4}\))+|附[註注]\s*\d{0,3}(?:\([a-z0-9]+\))*)[\s,，;；]*", re.I)
_INLINE_UNIT_RE = re.compile(r"^[（(]\s*(亿元|億元|百万元|百萬元|万元|萬元|千元|元)\s*[）)][\s,，;；]*")
_TXT_NUM_OR_DASH_RE = re.compile(
    r"\(\s*\d[\d,]*(?:\.\d+)?\s*\)|-?\d[\d,]*(?:\.\d+)?|(?<!\S)[–—](?!\S)"
)
_PROSE_SUFFIX_RE = re.compile(r"^\s*[亿億万萬%％倍年月日个個家项項]")


def _scale_of_txt_unit_match(m):
    tok = (m.group(1) or m.group(2) or "").strip()
    return _TXT_UNIT_SCALE.get(tok)


def detect_txt_unit_scale(text, near_pos=None, prefer_after=False, default=1.0):
    """识别年报 TXT 局部金额单位倍率（转为基本货币单位元）：元=1 / 千元=1e3 / 万元=1e4 / 百万元=1e6 / 亿元=1e8。"""
    if not text:
        return default
    if near_pos is not None:
        before_win = text[max(0, near_pos - 2000) : near_pos]
        after_win = text[near_pos : min(len(text), near_pos + 500)]
        order = (after_win, before_win) if prefer_after else (before_win, after_win)
        for win_idx, win in enumerate(order):
            matches = list(_TXT_UNIT_RE.finditer(win))
            if matches:
                # prefer_after 时表头单位常紧跟标题之后，取第一个；向上回溯时取离行最近的最后一个
                pick_m = matches[0] if (prefer_after and win_idx == 0) else matches[-1]
                sc = _scale_of_txt_unit_match(pick_m)
                if sc is not None:
                    return sc

    counts = {}
    for m in _TXT_UNIT_RE.finditer(text):
        sc = _scale_of_txt_unit_match(m)
        if sc is not None:
            counts[sc] = counts.get(sc, 0) + 1
    if counts:
        return max(counts.items(), key=lambda kv: kv[1])[0]
    return default


def _is_non_statement_heading(text, pos, hint, other_stmts=()):
    ls = text.rfind("\n", 0, pos) + 1
    le = text.find("\n", pos)
    if le < 0:
        le = len(text)
    line = text[ls:le].strip()
    if len(line) > 36 or any(p in line for p in ("。", "，", "；", "：", "確認", "載於", "貸入", "确认", "载于", "•", "‧", "·")):
        return True
    if any(tok in line for tok in ("项目附注", "項目附註", "补充资料", "補充資料")):
        return True
    if _TOC_DOT_RE.search(line) or _TOC_PAGE_PREFIX_RE.match(line):
        return True
    around = text[max(0, pos - 20) : min(len(text), pos + 180)]
    if any(tok in around for tok in ("摘要", "概要", "目錄", "目录", "主要會計數據", "主要財務指標", "主要会计数据", "主要财务指标", "分季度")):
        return True
    header = text[pos : min(len(text), pos + 350)]
    if len(set(_STMT_YEAR_RE.findall(header))) >= 4:
        return True
    near = text[pos : min(len(text), pos + 180)]
    other_hits = sum(1 for tok in other_stmts if tok != hint and tok in near)
    if other_hits >= 2:
        return True
    return False


def find_statement_pos(text, hints, other_stmts=(), skip_condensed=True):
    """在年报 TXT 中定位主财务报表起点（自动跳过目录 / 审计报告列表 / 五年摘要 / 简明报表）。"""
    for hint in hints:
        condensed = None
        start = 0
        while True:
            pos = text.find(hint, start)
            if pos < 0:
                break
            if not _is_non_statement_heading(text, pos, hint, other_stmts=other_stmts):
                prefix = text[max(0, pos - 4) : pos]
                if skip_condensed and ("簡明" in prefix or "简明" in prefix):
                    if condensed is None:
                        condensed = pos
                else:
                    return pos
            start = pos + 1
        if condensed is not None:
            return condensed
    return None


def parse_txt_amount_with_unit(tail):
    """从标签后文本解析首个报表数值及可选内联单位 -> (float_value | None, inline_scale | None)。"""
    s = re.sub(r"[\s\u3000]+", " ", tail or "")
    inline_scale = None
    while s:
        s2 = s.lstrip(" ,，、;；")
        um = _INLINE_UNIT_RE.match(s2)
        if um:
            inline_scale = _TXT_UNIT_SCALE.get(um.group(1), inline_scale)
            s2 = s2[um.end() :]
        for pat in (_CN_NOTE_REF_RE, _EN_SUBNOTE_REF_RE):
            pm = pat.match(s2)
            if pm:
                s2 = s2[pm.end() :]
        if s2 == s:
            break
        s = s2

    matches = list(_TXT_NUM_OR_DASH_RE.finditer(s[:160]))
    if not matches:
        return None, inline_scale

    scan_start = 0
    for i, m in enumerate(matches):
        gap = s[scan_start : m.start()].strip()
        if len(gap) > 24 or re.search(r"[\u4e00-\u9fff。，；：]", gap):
            return None, inline_scale
        if _PROSE_SUFFIX_RE.match(s[m.end() : m.end() + 8]):
            return None, inline_scale
        tok = m.group(0).strip()
        if tok in ("–", "—"):
            return None, inline_scale
        # 跳过纯 1-2 位附注编号（后面紧跟带千分位/小数/括号/负号/破折号的数字）
        if i < len(matches) - 1 and tok.isdigit() and len(tok) <= 2:
            nxt = matches[i + 1].group(0).strip()
            if "," in nxt or "." in nxt or nxt.startswith(("(", "-", "–", "—")):
                scan_start = m.end()
                continue
        neg = tok.startswith("(") and tok.endswith(")")
        cleaned = tok[1:-1].strip() if neg else tok
        cleaned = cleaned.replace(",", "")
        try:
            val = float(cleaned)
        except ValueError:
            return None, inline_scale
        return (-val if neg else val), inline_scale
    return None, inline_scale
