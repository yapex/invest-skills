#!/usr/bin/env python3
"""原文直提输入（raw_inputs.json）校验、三市场 blocking 硬闸与 bundle 等价换算模块。"""
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))
import market_specs  # noqa: E402

_SHARED_SCRIPTS = market_specs.require_shared_scripts_dir()
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))
from bundle_io import (  # noqa: E402
    PERIOD_NAMES,
    canonical_period,
    parse_period,
    period_key,
    prev_year,
    resolve_period,
    revenue_for_ratios,
    scale_factor,
    series,
)
import json  # noqa: E402
import validate_bundle  # noqa: E402

# ---------------------------------------------------------------- 原文直提（raw_inputs，契约 references/raw_inputs.md）
# 双轨输入：bundle.json（结构化包，字段块）与 raw_inputs.json（原文直提，periods）。
# 两条路**共用同一套公式函数**：raw 只在入口被换算成内存里的等价 bundle（raw_to_bundle），
# 之后 extract_period_inputs / calc_single_quarter / calc_core_profit / bundle_series_summary 原样复用。
# 所以「不许复制公式」不是靠自觉，是结构上没有第二份公式可复制。
STANDARD_FIELDS_JSON = market_specs.shared_root_dir() / "standard-fields.json"
# blocking 字段基线（A 股 7 标准字段，与 data-requirements.md §零同源；各市场完整规格见 market_specs.py）。
BLOCKING_FIELDS = market_specs.MARKET_SPECS["cn"]["blocking_fields"]
PERIOD_END_KEY = market_specs.PERIOD_END_KEY  # periods[<期间>] 里的保留键：该期期末日（YYYY-MM-DD），不是标准字段
RAW_RESERVED_KEYS = (PERIOD_END_KEY,)
RAW_QUOTE_MIN = 6                  # tier=section 的 quote 最少字数（与 data-bundle.md §4 一致）
_CUMULATIVE_STATEMENTS = ("income", "cashflow")
_STANDARD_CACHE = {}


def _standard_field_meta():
    """standard-fields.json 的 fields 段（字段名 → statement 等）；读不到返回空 dict（不因此崩）。"""
    if not _STANDARD_CACHE:
        try:
            _STANDARD_CACHE.update(json.loads(STANDARD_FIELDS_JSON.read_text(encoding="utf-8")).get("fields") or {})
        except (OSError, ValueError):
            return {}
    return _STANDARD_CACHE


# ---------------------------------------------------------------- 入口校验（D5）
# cumulative 语义最小集：这三项标 cumulative=True 会把「时点/市值」当累计序列用，
# 一路静默算到报告。判定不在这里复制——直接调 invest-shared/validate_bundle.cumulative_error
# （与 validate_bundle.py 同一份实现、同一份 standard-fields 表、同一句文案）。
CUMULATIVE_GATE_FIELDS = ("total_assets", "parent_equity", "total_shares")


def cumulative_errors(bundle):
    """入口闸：最小集的 cumulative 语义与标准表不符 → 返回错误清单（空 = 合格）。

    只查 `fields` 块（raw_inputs 没有 cumulative 元数据）。standard-fields.json 读不到时返回空，
    不误报也不崩——那是环境问题，交给 D1 的依赖提示。
    """
    fields = (bundle or {}).get("fields")
    if not isinstance(fields, dict):
        return []
    specs = _standard_field_meta()
    errs = []
    for name in CUMULATIVE_GATE_FIELDS:
        f = fields.get(name)
        spec = specs.get(name)
        if not isinstance(f, dict) or not isinstance(spec, dict):
            continue
        err = validate_bundle.cumulative_error(name, f, spec)
        if err:
            errs.append(err)
    return errs


def input_kind(doc):
    """输入形态：有 `fields` → "bundle"；有 `periods` → "raw"；两者都有/都没有 → ValueError。

    只按顶层键判形态，不猜内容——猜错会拿错口径算数。
    """
    has_fields = isinstance(doc, dict) and isinstance(doc.get("fields"), dict)
    has_periods = isinstance(doc, dict) and isinstance(doc.get("periods"), dict)
    if has_fields and has_periods:
        raise ValueError("输入同时含 fields 与 periods：一条路径只能有一种形态（bundle 或 raw_inputs）")
    if has_fields:
        return "bundle"
    if has_periods:
        return "raw"
    raise ValueError("输入既没有 fields（数据包）也没有 periods（raw_inputs），无法识别形态")


def _raw_period_end(doc, period):
    """该期期末日：periods[<期间>].period_end 优先；缺则 meta.period_end（仅当它指同一期，与包契约一致）。"""
    body = (doc.get("periods") or {}).get(period) or {}
    pe = body.get(PERIOD_END_KEY) if isinstance(body, dict) else None
    if isinstance(pe, str) and pe.strip():
        return pe.strip()
    meta = doc.get("meta") or {}
    if canonical_period(meta.get("data_through") or "") == canonical_period(period):
        if isinstance(meta.get(PERIOD_END_KEY), str) and meta[PERIOD_END_KEY].strip():
            return meta[PERIOD_END_KEY].strip()
    return None


def _locator_errors(loc):
    """locator 两档校验（只有结构，不读文件）：

    - tier=line（缺省）：必须 file + 正整数 line + 非空 quote；
    - tier=section：必须 section + quote ≥6 字，**不要求 line**（没有行号的环境也能给证据）。
    """
    if not isinstance(loc, dict):
        return ["locator 缺失（原文直提的每个非空值都必须带 locator）"]
    tier = loc.get("tier", "line")
    quote = loc.get("quote")
    errs = []
    if tier == "line":
        if not isinstance(loc.get("file"), str) or not loc["file"].strip():
            errs.append("tier=line 必须给 file")
        line = loc.get("line")
        if not isinstance(line, int) or isinstance(line, bool) or line < 1:
            errs.append("tier=line 必须给正整数 line")
        if not isinstance(quote, str) or not quote.strip():
            errs.append("tier=line 必须给 quote")
    elif tier == "section":
        if not isinstance(loc.get("section"), str) or not loc["section"].strip():
            errs.append("tier=section 必须给 section")
        if not isinstance(quote, str) or len(quote.strip()) < RAW_QUOTE_MIN:
            errs.append(f"tier=section 的 quote 必须 ≥{RAW_QUOTE_MIN} 字")
    else:
        errs.append(f"locator.tier 必须是 line / section（实为 {tier!r}）")
    return errs


def validate_raw_inputs(doc):
    """raw_inputs 结构与 locator 校验，返回错误清单（空 = 合格）。只查结构，不读文件系统。

    与 blocking 闸门分工：这里查「格式/字段名/单位/locator 对不对」，`missing_blocking_fields` 查
    「算核心指标要的字段齐不齐」。两者任一不过都拒绝计算（exit 1）。
    """
    meta = doc.get("meta")
    if not isinstance(meta, dict):
        return ["meta 缺失或不是对象"]
    errors = []
    market = meta.get("market")
    if market not in market_specs.SUPPORTED_MARKETS:
        errors.append(f"meta.market 必须是 {' / '.join(market_specs.SUPPORTED_MARKETS)}（实为 {market!r}）")
    else:
        spec = market_specs.get_market_spec(market)
        fye_raw = meta.get("fiscal_year_end")
        if fye_raw is None:
            if spec["require_fiscal_year_end"]:
                errors.append("meta.market='us' 但缺 fiscal_year_end（MM-DD）——美股财年常非 12 月，"
                              "不声明就无法核对期间键与期末（契约 §3）")
        elif not validate_bundle.FYE_RE.match(str(fye_raw)):
            errors.append(f"meta.fiscal_year_end 须为 MM-DD（如 09-27 / 12-31），现为 {fye_raw!r}")
        elif validate_bundle._fiscal_year_end_of(meta) is None:
            errors.append(f"meta.fiscal_year_end = {fye_raw!r} 不是合法月日（MM-DD）")
    currency = meta.get("currency")
    if not isinstance(currency, str) or not currency.strip():
        errors.append("meta.currency 缺失（unit 的货币前缀靠它校验）")
    if not parse_period(meta.get("data_through") or ""):
        errors.append(f"meta.data_through 缺失或不是合法期间键（实为 {meta.get('data_through')!r}）")
    caps = meta.get("capabilities")
    if caps is not None:
        if not isinstance(caps, dict):
            errors.append("meta.capabilities 必须是对象")
        else:
            for key in ("python", "web", "line_numbers"):
                if key in caps and not isinstance(caps[key], bool):
                    errors.append(f"meta.capabilities.{key} 必须是布尔值")
    periods = doc.get("periods")
    if not isinstance(periods, dict) or not periods:
        errors.append("periods 必须是非空对象（期间键 → 字段值）")
        return errors
    std = _standard_field_meta()
    for period, body in periods.items():
        if not parse_period(period):
            errors.append(f"期间键 {period!r} 非法（用财年键 FY2026Q3 / FY2026H1 / FY2026）")
            continue
        if not isinstance(body, dict) or not body:
            errors.append(f"periods[{period}] 必须是非空对象")
            continue
        for name, entry in body.items():
            if name in RAW_RESERVED_KEYS:
                continue
            where = f"periods[{period}].{name}"
            if std and name not in std:
                errors.append(f"{where}：{name!r} 不是 standard-fields.json 里的标准名")
            if not isinstance(entry, dict):
                errors.append(f"{where} 必须是对象 {{v, unit, locator}}")
                continue
            for req in ("v", "unit"):
                if req not in entry:
                    errors.append(f"{where} 缺 {req}")
            value = entry.get("v")
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
                errors.append(f"{where}.v 必须是数字或 null")
            if "derived" in entry and not isinstance(entry["derived"], bool):
                errors.append(f"{where}.derived 必须是布尔值")
            if "note" in entry and not isinstance(entry["note"], str):
                errors.append(f"{where}.note 必须是字符串")
            unit = entry.get("unit")
            if isinstance(currency, str) and isinstance(unit, str) and unit:
                try:
                    scale_factor(unit, currency)
                except ValueError as exc:
                    errors.append(f"{where}.unit：{exc}")
            if value is not None:
                errors.extend(f"{where}.locator：{e}" for e in _locator_errors(entry.get("locator")))
        # 费用侧互斥（契约 §4）：sga_expense 与 sell_expense / admin_expense 不得同时有非空值
        sga_cell = body.get("sga_expense")
        if isinstance(sga_cell, dict) and sga_cell.get("v") is not None:
            for split_f in ("sell_expense", "admin_expense"):
                split_cell = body.get(split_f)
                if isinstance(split_cell, dict) and split_cell.get("v") is not None:
                    errors.append(
                        f"periods[{period}]：sga_expense 与 {split_f} 同时有值——合并 SG&A 与拆分费用不得双填（会造成核心利润双扣）"
                    )
    errors.extend(_segment_errors(doc, currency, std))
    return errors


def _segment_errors(doc, currency, std):
    """`segments`（可选）结构校验：期间键 → [{name, revenue:{v,unit,locator}, is_sub}]。"""
    segments = doc.get("segments")
    if segments is None:
        return []
    if not isinstance(segments, dict):
        return ["segments 必须是对象（期间键 → 分部数组）"]
    errors = []
    for period, rows in segments.items():
        if not parse_period(period):
            errors.append(f"segments[{period}]：期间键非法")
            continue
        if not isinstance(rows, list):
            errors.append(f"segments[{period}] 必须是数组")
            continue
        for idx, row in enumerate(rows):
            where = f"segments[{period}][{idx}]"
            if not isinstance(row, dict):
                errors.append(f"{where} 必须是对象")
                continue
            if not isinstance(row.get("name"), str) or not row["name"].strip():
                errors.append(f"{where}.name 缺失")
            rev = row.get("revenue")
            if not isinstance(rev, dict):
                errors.append(f"{where}.revenue 必须是对象 {{v, unit, locator}}")
                continue
            if rev.get("v") is not None and (isinstance(rev.get("v"), bool) or
                                             not isinstance(rev.get("v"), (int, float))):
                errors.append(f"{where}.revenue.v 必须是数字或 null")
            if isinstance(currency, str) and isinstance(rev.get("unit"), str) and rev.get("unit"):
                try:
                    scale_factor(rev["unit"], currency)
                except ValueError as exc:
                    errors.append(f"{where}.revenue.unit：{exc}")
            if rev.get("v") is not None:
                errors.extend(f"{where}.revenue.locator：{e}" for e in _locator_errors(rev.get("locator")))
    return errors


def _has_raw_value(body, field):
    cell = body.get(field)
    return isinstance(cell, dict) and cell.get("v") is not None


def hk_quarter_undisclosed_fields(doc, period):
    """港股季报（Q1/Q3）中未披露的自愿项清单（非港股或非季报返回空列表）。"""
    market = market_specs.normalize_market((doc.get("meta") or {}).get("market"))
    if not market_specs.is_hk_quarter(market, period):
        return []
    periods = doc.get("periods") or {}
    key = resolve_period(periods, period or "")
    body = periods.get(key) if key else None
    if not isinstance(body, dict):
        return []
    return [f for f in market_specs.HK_QUARTER_OPTIONAL_DISCLOSURES if not _has_raw_value(body, f)]


def missing_blocking_fields(doc, period=None):
    """该期缺哪些 blocking 字段（含 period_end）；返回字段清单，空 = 齐。

    统一消费 market_specs.py 的市场一等公民规则：
    - cn：8 项全拦，收入行严格要求 operating_revenue（绝不拿 total_revenue 顶替）；
    - us：8 项全拦，收入行认 total_revenue（可回落 operating_revenue）；
    - hk：年报/中报（FY/H1/Q2/Q4）8 项全拦；季报（Q1/Q3）法定不强制完整三表与期末股本，
      要求 total_revenue / operating_cost / parent_net_profit / (weighted_avg_shares 或 total_shares) / period_end。
    """
    periods = doc.get("periods") or {}
    wanted = period or (doc.get("meta") or {}).get("data_through")
    key = resolve_period(periods, wanted or "")
    if key is None:
        return [f"期间 {wanted}（periods 里没有这个期间）"]
    body = periods.get(key) or {}
    market = market_specs.normalize_market((doc.get("meta") or {}).get("market"))
    spec = market_specs.get_market_spec(market)
    required = market_specs.blocking_fields_for(market, key)
    rev_cands = spec["revenue_fields"]
    primary_rev = rev_cands[0]
    hk_q = market_specs.is_hk_quarter(market, key)
    shares_any = spec.get("quarter_shares_any_of", ()) if hk_q else ()

    missing = []
    for f in required:
        if f == PERIOD_END_KEY:
            if not _raw_period_end(doc, key):
                missing.append(PERIOD_END_KEY)
        elif f == primary_rev:
            if not any(_has_raw_value(body, rf) for rf in rev_cands):
                missing.append(primary_rev)
        elif shares_any and f in shares_any:
            if not any(_has_raw_value(body, sf) for sf in shares_any):
                for sf in shares_any:
                    if sf not in missing:
                        missing.append(sf)
        else:
            if not _has_raw_value(body, f):
                missing.append(f)
    return missing


def _locator_to_source(loc):
    """locator → 数据包的 source（tier 固定 L1＝原文；section 档写 anchor=section）。"""
    loc = loc or {}
    src = {"tier": "L1"}
    for key in ("file", "line", "quote", "column", "render_of", "section"):
        if loc.get(key) not in (None, ""):
            src[key] = loc[key]
    if loc.get("tier") == "section":
        src["anchor"] = "section"
    return src


def raw_to_bundle(doc):
    """raw_inputs → 等价的 bundle 字典（只换形状，不算任何指标）。

    字段名/期间键/单位语义与数据包一致，所以换算完直接喂既有的取数与公式函数。
    调用前须先过 validate_raw_inputs + missing_blocking_fields（本函数不重复校验）。
    """
    meta = {k: v for k, v in (doc.get("meta") or {}).items() if k != PERIOD_END_KEY}
    std = _standard_field_meta()
    main_ccy = meta.get("currency")
    quote_ccy = meta.get("quote_currency")
    fields = {}
    for period, body in (doc.get("periods") or {}).items():
        pkey = canonical_period(period) or period
        for name, entry in (body or {}).items():
            if name in RAW_RESERVED_KEYS or not isinstance(entry, dict):
                continue
            statement = (std.get(name) or {}).get("statement")
            entry_unit = entry.get("unit") or ""
            field = fields.setdefault(name, {"unit": entry_unit,
                                             "cumulative": statement in _CUMULATIVE_STATEMENTS,
                                             "values": {}})
            field_unit = field.get("unit") or ""
            if not field_unit and entry_unit:
                field["unit"] = entry_unit
                field_unit = entry_unit
            val = entry.get("v")
            if val is not None and entry_unit and field_unit and entry_unit != field_unit:
                ccy_cands = (
                    [c for c in (main_ccy, quote_ccy) if c]
                    if statement == "market"
                    else [c for c in (main_ccy,) if c]
                )
                converted = None
                for c in ccy_cands:
                    try:
                        converted = val * (scale_factor(entry_unit, c) / scale_factor(field_unit, c))
                        break
                    except ValueError:
                        continue
                if converted is None:
                    raise ValueError(f"raw_inputs {name}@{pkey}: unit {entry_unit!r} 与 {field_unit!r} 无法换算")
                val = converted
            cell = {"value": val, "source": _locator_to_source(entry.get("locator"))}
            for key in ("derived", "note"):
                if key in entry:
                    cell[key] = entry[key]
            period_end = _raw_period_end(doc, period)
            if period_end:
                cell["period_end"] = period_end
            field["values"][pkey] = cell
    meta["data_through"] = canonical_period(meta.get("data_through") or "") or meta.get("data_through")
    return {"schema_version": "1.0", "meta": meta, "fields": fields, "issues": []}


def _raw_amount_yi(entry, currency):
    """raw 的分部金额 → 亿（四舍五入 4 位）；缺值/单位不匹配 → None。"""
    if not isinstance(entry, dict) or entry.get("v") is None:
        return None
    try:
        return round(entry["v"] * scale_factor(entry.get("unit") or "", currency) / 1e8, 4)
    except (ValueError, TypeError):
        return None


def raw_segments_arg(doc, period):
    """raw.segments → `calc_segment_metrics` 吃的 "名称:上期,本期;..."（单位亿）。

    `is_sub: true` 的子项不计入加总（否则分部加总核验会重复计数）；缺上期或金额取不到的条目跳过。
    返回 None = 没有可用的两期分部数据（保持原有「未取分部」行为，不造空行）。
    """
    segments = doc.get("segments") or {}
    currency = (doc.get("meta") or {}).get("currency")
    cur_key = resolve_period(segments, period or "")
    base_key = resolve_period(segments, prev_year(period)) if period else None
    if cur_key is None or base_key is None:
        return None
    base_rows = {str(r.get("name") or "").strip(): r for r in (segments.get(base_key) or []) if isinstance(r, dict)}
    parts = []
    for row in segments.get(cur_key) or []:
        if not isinstance(row, dict) or row.get("is_sub"):
            continue
        name = str(row.get("name") or "").strip()
        base = base_rows.get(name)
        cur_v = _raw_amount_yi(row.get("revenue"), currency)
        base_v = _raw_amount_yi((base or {}).get("revenue"), currency)
        if not name or cur_v is None or base_v is None:
            continue
        parts.append(f"{name}:{base_v},{cur_v}")
    return ";".join(parts) or None

