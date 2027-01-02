#!/usr/bin/env python3
"""数据包读写 / 合并 / 取序列（纯标准库）。契约见 ../data-bundle.md。

用法:
    from bundle_io import load_bundle, save_bundle, merge_bundles, series, market_series, prev_year
    b = load_bundle("bundle.json")
    series(b, "total_revenue")            # [(period, value), ...] 按期间升序，已换算成 meta.currency 基本单位
    market_series(b, "close")             # [(date_str, value), ...] 按 YYYY-MM-DD 升序
    b2 = merge_bundles(structured, filings_fallback)  # 只填 null，不覆盖有值
"""
import json
import math
import re
from pathlib import Path

# 期间键两种写法（契约 §3，C14）：
#   财年键（唯一推荐写法）：`FY2026` / `FY2026H1` / `FY2026Q3`——YYYY = 公司自己的财年标签；
#   旧键（兼容保留）：`2026FY` / `2026H1` / `2026Q3`——YYYY = 期末所在日历年。
# 同一包内不得混用（校验器报 ERROR），输出一律打印财年键。
_FY_STYLE_RE = re.compile(r"^FY(\d{4})(H[12]|Q[1-4])?$")
_LEGACY_STYLE_RE = re.compile(r"^(\d{4})(FY|H[12]|Q[1-4])$")
PERIOD_RE = re.compile(r"^(?:FY(\d{4})(H[12]|Q[1-4])?|(\d{4})(FY|H[12]|Q[1-4]))$")
_MARKET_SCALAR_FIELDS = frozenset({"close", "market_cap", "circ_market_cap", "dividend_per_share"})
_PERIOD_ORDER = {"Q1": 1, "H1": 2, "Q2": 2, "Q3": 3, "H2": 4, "FY": 4, "Q4": 4}
# 同一累计序位的各种写法：序位 2 的累计可以是 H1 或 Q2 键，序位 4 可以是 FY / H2 / Q4
PERIOD_NAMES = {1: ("Q1",), 2: ("H1", "Q2"), 3: ("Q3",), 4: ("FY", "H2", "Q4")}
_SCALE = {"": 1, "_k": 1e3, "_mn": 1e6, "_bn": 1e9}


def period_parts(p):
    """期间键 → `(财年/日历年, 后缀, 写法)`；后缀 ∈ FY/H1/H2/Q1..Q4，写法 ∈ `"fy"`/`"legacy"`；非法 None。

    `FY2026Q3` → `(2026, "Q3", "fy")`；`2026Q3` → `(2026, "Q3", "legacy")`。
    """
    s = str(p or "")
    m = _FY_STYLE_RE.match(s)
    if m:
        return int(m.group(1)), (m.group(2) or "FY"), "fy"
    m = _LEGACY_STYLE_RE.match(s)
    if m:
        return int(m.group(1)), m.group(2), "legacy"
    return None


def parse_period(p):
    """'FY2026Q3' / '2026Q3' -> (2026, 3)；非法返回 None。

    期间键 = 报告期；序位 1/2/3/4 = Q1 / H1(=Q2) / Q3 / FY(=H2=Q4) 累计。
    两种写法（财年键 / 旧键）都接受——`YYYY` 的含义由写法决定（财年键 = 公司财年标签）。
    """
    parts = period_parts(p)
    return (parts[0], _PERIOD_ORDER[parts[1]]) if parts else None


def period_style(p):
    """期间键写法：`"fy"`（FY 形式）/ `"legacy"`（旧形式）/ None（非法）。"""
    parts = period_parts(p)
    return parts[2] if parts else None


def period_key(year, suffix):
    """`(2026, "FY")` → `'FY2026'`；`(2026, "Q3")` → `'FY2026Q3'`（财年键是唯一输出形式）。"""
    year = int(year)
    return f"FY{year}" if suffix == "FY" else f"FY{year}{suffix}"


def canonical_period(p):
    """任意写法 → 财年键（`2026Q3` → `FY2026Q3`）；非法 None。"""
    parts = period_parts(p)
    return period_key(parts[0], parts[1]) if parts else None


def legacy_period(p):
    """任意写法 → 旧键（`FY2026Q3` → `2026Q3`）；非法 None。"""
    parts = period_parts(p)
    return f"{parts[0]}{parts[1]}" if parts else None


def period_variants(p):
    """同一期间的两种写法（财年键在前）；非法返回 []。"""
    parts = period_parts(p)
    if not parts:
        return []
    return list(dict.fromkeys([period_key(parts[0], parts[1]), f"{parts[0]}{parts[1]}"]))


def resolve_period(values, p):
    """`values` 里该期间实际使用的键（精确优先，其次另一写法）；不存在返回 None。"""
    if not isinstance(values, dict):
        return None
    if p in values:
        return p
    for k in period_variants(p):
        if k in values:
            return k
    return None


def prev_year(p):
    """同比基期：'FY2026Q3' -> 'FY2025Q3'；'2026FY' -> '2025FY'；非法返回 None。

    保留输入写法（财年键进、财年键出），比较时再用 `canonical_period` 归一。
    """
    parts = period_parts(p)
    if not parts:
        return None
    year, suffix, style = parts
    return period_key(year - 1, suffix) if style == "fy" else f"{year - 1}{suffix}"


def scale_factor(unit, currency):
    """unit -> 换算到货币基本单位（元/股本数）的倍数；非法 unit 抛 ValueError。"""
    if unit in ("shares", "shares_mn"):
        return _SCALE["_mn"] if unit == "shares_mn" else 1
    if unit == currency + "_ps":
        return 1
    for suf, f in _SCALE.items():
        if unit == currency + suf:
            return f
    raise ValueError(f"unit {unit!r} 与 currency {currency!r} 不匹配")


def quote_currency(meta):
    """行情/估值类数据的计价币种：`meta.quote_currency` → 缺省回落 `meta.currency`。"""
    meta = meta or {}
    return meta.get("quote_currency") or meta.get("currency")


def extract_fx_rate(bundle):
    """解析双币种即期汇率 `1 quote_currency = fx currency`；单币种或缺失返回 None。

    优先级：① `meta.fx_rate` / `meta.fx_direct`；② `market_series.pe_ttm.note` 汇率标注。
    绝不返回硬编码假汇率。
    """
    if not isinstance(bundle, dict):
        return None
    meta = bundle.get("meta") or {}
    for key in ("fx_rate", "fx_direct"):
        raw = meta.get(key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            val = float(raw)
            if math.isfinite(val) and val > 0:
                return round(val, 6)

    ccy = str(meta.get("currency") or "").strip().upper()
    qccy = str(quote_currency(meta) or ccy).strip().upper()
    if ccy and qccy and ccy != qccy:
        note = str(((bundle.get("market_series") or {}).get("pe_ttm") or {}).get("note") or "")
        if note:
            m = re.search(rf"{re.escape(qccy)}\s*/\s*{re.escape(ccy)}\s*=\s*([0-9]+(?:\.[0-9]+)?)", note, re.I)
            inverted = False
            if not m:
                m = re.search(rf"{re.escape(ccy)}\s*/\s*{re.escape(qccy)}\s*=\s*([0-9]+(?:\.[0-9]+)?)", note, re.I)
                inverted = bool(m)
            if m:
                try:
                    val = float(m.group(1))
                except ValueError:
                    val = 0.0
                if inverted and val > 0:
                    val = 1.0 / val
                if math.isfinite(val) and val > 0:
                    return round(val, 6)
    return None


def metric_currency(meta, metric_entry):
    """单个 market_series metric 的计价币种：`metric.currency` → `meta.quote_currency` → `meta.currency`。"""
    if isinstance(metric_entry, dict) and metric_entry.get("currency"):
        return metric_entry["currency"]
    return quote_currency(meta)


class MarketSeries(list):
    """`[(date_str, value), ...]` 列表，额外带出该 metric 的计价币种 `currency`（契约 §4b 缺省链）。

    仍是 list：按下标/迭代/相等比较的既有用法一字不变，只是多了 `.currency` 供业务脚本判币种。
    """

    def __init__(self, rows=(), currency=None):
        super().__init__(rows)
        self.currency = currency


def load_bundle(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_bundle(bundle, path):
    Path(path).write_text(json.dumps(bundle, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def merge_bundles(base, patch):
    """patch 只填 base 里缺的（字段不存在或值为 null）；base 有值的一律保留。issues 取并集。

    典型：结构化转载层（L2）做 base，财报原文兜底（L1）做 patch——
    兜底去覆盖一个本来正确的值就是倒退。
    """
    out = json.loads(json.dumps(base))
    out["meta"].update({k: v for k, v in patch.get("meta", {}).items() if k not in out.get("meta", {})})
    out["issues"] = sorted(set(out.get("issues", [])) | set(patch.get("issues", [])))
    fields = out.setdefault("fields", {})
    out_meta = out.get("meta") or {}
    main_ccy = out_meta.get("currency") or (patch.get("meta") or {}).get("currency")
    q_ccy = out_meta.get("quote_currency") or (patch.get("meta") or {}).get("quote_currency")
    for name, pf in patch.get("fields", {}).items():
        bf = fields.get(name)
        if bf is None:
            fields[name] = json.loads(json.dumps(pf))
            continue
        bvals = bf.setdefault("values", {})
        base_style = next((st for k in bvals if (st := period_style(k))), None)
        b_unit = bf.get("unit") or ""
        p_unit = pf.get("unit") or ""
        unit_ratio = 1.0
        if b_unit and p_unit and b_unit != p_unit:
            ccy_cands = (
                [c for c in (main_ccy, q_ccy) if c]
                if name in _MARKET_SCALAR_FIELDS
                else [c for c in (main_ccy,) if c]
            )
            ratio = None
            for c in ccy_cands:
                try:
                    ratio = scale_factor(p_unit, c) / scale_factor(b_unit, c)
                    break
                except ValueError:
                    continue
            if ratio is None:
                # 退一步支持 shares <-> shares_mn 无币种单位
                if b_unit in ("shares", "shares_mn") and p_unit in ("shares", "shares_mn"):
                    ratio = scale_factor(p_unit, "") / scale_factor(b_unit, "")
                else:
                    raise ValueError(f"merge_bundles fields.{name}: unit {p_unit!r} 与 {b_unit!r} 不兼容")
            unit_ratio = ratio
        for period, pv in pf.get("values", {}).items():
            existing_key = resolve_period(bvals, period)
            if existing_key is not None:
                if (bvals.get(existing_key) or {}).get("value") is not None:
                    continue
                dst_key = existing_key
            elif base_style == "fy":
                dst_key = canonical_period(period) or period
            elif base_style == "legacy":
                dst_key = legacy_period(period) or period
            else:
                dst_key = period
            cell = json.loads(json.dumps(pv))
            if isinstance(cell, dict) and cell.get("value") is not None and unit_ratio != 1.0:
                cell["value"] = cell["value"] * unit_ratio
            bvals[dst_key] = cell
    if isinstance(patch.get("market_series"), dict):
        ms = out["market_series"] = out.get("market_series") or {}  # null 视同缺失，与校验器一致
        for metric, pm in patch["market_series"].items():
            bm = ms.get(metric)
            if bm is None:
                ms[metric] = json.loads(json.dumps(pm))
                continue
            for k in ("unit", "freq", "source", "currency", "adjust", "method", "note"):
                if k not in bm and k in pm:
                    bm[k] = json.loads(json.dumps(pm[k]))
            bvals = bm.setdefault("values", {})
            for d_str, pv in (pm.get("values") or {}).items():
                if bvals.get(d_str) is None:
                    bvals[d_str] = pv
    return out


def series(bundle, field):
    """[(period, value_or_None), ...] 期间升序；值已按 unit 换算成 meta.currency 基本单位。字段不存在返回 []。

    期间键一律归一成财年键（`2026Q3` → `FY2026Q3`，契约 §3 C14）：输出只有一种写法，
    业务脚本按财年键取值即可，不必关心包里存的是哪种。
    """
    f = bundle.get("fields", {}).get(field)
    if not f:
        return []
    unit = f.get("unit", "")
    meta = bundle.get("meta") or {}
    main_ccy = meta.get("currency", "")
    q_ccy = meta.get("quote_currency")
    if field in _MARKET_SCALAR_FIELDS and q_ccy:
        try:
            k = scale_factor(unit, main_ccy)
        except ValueError:
            k = scale_factor(unit, q_ccy)
    else:
        k = scale_factor(unit, main_ccy)
    rows = [(canonical_period(p) or p, v.get("value")) for p, v in f.get("values", {}).items()]
    return [(p, None if x is None else x * k) for p, x in sorted(rows, key=lambda r: parse_period(r[0]) or (0, 0))]


def revenue_for_ratios(bundle, period):
    """按市场选「比率分母」用的收入口径，返回 `(value, field_name)`。

    规则（契约 data-bundle.md「口径派生与缺省」§）：

    - `meta.market == "cn"`：优先 `operating_revenue`（营业收入）；`total_revenue`（营业总收入）
      含财务子公司利息等非营业收入（茅台 2026Q3 差 23.13 亿），只作 1.3 序列对照，不当比率分母；
    - `hk` / `us`：优先 `total_revenue`（两者通常同值，无差别）；缺则回落 `operating_revenue`；
    - 都缺 → `(None, None)`，调用方必须报缺，**不得**按 0 计。

    `period` 可传单个期间键，也可传同序位键列表（如 `["2026H1", "2026Q2"]`，按顺序取第一个有值的）。
    值已按字段 unit 换算成 `meta.currency` 基本单位。
    """
    market = (bundle.get("meta") or {}).get("market")
    order = ("operating_revenue", "total_revenue") if market == "cn" else ("total_revenue", "operating_revenue")
    raw = [period] if isinstance(period, str) else list(period or [])
    keys = [canonical_period(p) or p for p in raw]
    op_vals = dict(series(bundle, "operating_revenue"))
    tot_vals = dict(series(bundle, "total_revenue"))
    for field in order:
        vals = op_vals if field == "operating_revenue" else tot_vals
        for p in keys:
            v = vals.get(p)
            if v is not None:
                # Guard against corrupt CN operating_revenue (e.g. quarterly table / parent-only row
                # accidentally extracted into FY, < 50% of consolidated total_revenue).
                if (
                    market == "cn"
                    and field == "operating_revenue"
                    and v > 0
                    and (tot_v := tot_vals.get(p)) is not None
                    and tot_v > 0
                    and v < tot_v * 0.5
                ):
                    return tot_v, "total_revenue"
                return v, field
    return None, None


def market_series(bundle, metric):
    """[(date_str, value_or_None), ...] 按 YYYY-MM-DD 升序；货币/股本 unit 按 scale_factor 换算，ratio/pct 原样返回。不存在返回 []。

    返回对象是 `MarketSeries`（list 子类），额外带 `.currency` = 该 metric 的计价币种
    （`metric.currency` → `meta.quote_currency` → `meta.currency`），供业务脚本判断。
    换算按该 metric 的币种做，不再一律按 `meta.currency`（港股中资公司 close 是 HKD、报表是 CNY）。
    """
    m = (bundle.get("market_series") or {}).get(metric)
    if not m:
        return MarketSeries()
    unit = m.get("unit", "")
    ccy = metric_currency(bundle.get("meta") or {}, m)
    rows = sorted((m.get("values") or {}).items(), key=lambda r: r[0])
    if unit in ("ratio", "pct"):
        return MarketSeries(rows, ccy)
    k = scale_factor(unit, ccy)
    return MarketSeries([(d, None if v is None else v * k) for d, v in rows], ccy)
