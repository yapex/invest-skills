#!/usr/bin/env python3
"""校验一个数据包是否合规（纯标准库）。契约见 ../data-bundle.md。

用法:
    python3 scripts/validate_bundle.py bundle.json [--requirements <skill>/data-requirements.md]
                                      [--target <skill>] [--fields standard-fields.json]

做三类事：
  1. 结构 / 字段名 / 口径：meta 齐全、字段名在标准表内、累计 vs 时点、单位与币种（含行情独立币种
     `meta.quote_currency` / `market_series.*.currency` 的缺省链）、期间键、来源层级（L1 必须给原文定位）、
     财年键与期末（契约 §3，C14：`FY{YYYY}` / `FY{YYYY}H{n}` / `FY{YYYY}Q{n}`，每个期间条目必须带
     `period_end`，同一包不得混用旧键 `2026Q3`）、
     期末唯一（同一 `period_end` 只能有一个键）+ FY 封闭（同财年 Q4/H2 期末必须等于 FY 期末，
     相等时须带 `alias_of` 指向该 FY）、`meta.fiscal_year_end` 与各期期末的逻辑核对（契约 §3）、
     `0.0` 必须可溯源或标 `asserted_zero`（契约 §4）、口径子键 `basis` 同一字段不得混用（契约 §4）、
     可选并列块 `single_quarter` 与累计块的逐期勾稽（契约 §4）、
     `market_series.close.adjust` 复权口径（未声明 WARN，枚举外 ERROR，有 `pe_ttm` 时非 `none` ERROR）、
     `pe_ttm` 的 `method` / `meta.disclosures` / 披露日闸门（契约 §4c：缺任一必填项 ERROR，
     点位早于最早披露日 ERROR，null 点未在 issues 点名 WARN）
  2. 需求单覆盖（给了 --requirements 才做）：每个必需字段在 data_through 有值、同比基期有值、期数够；
     必需项可以是单个字段，也可以是 `{"any_of": [...]}` 二选一组（任一成员备齐即整组通过）。
     每条第 3 步的**缺失严重度**由需求单条目的 `severity` 决定（契约 §6）：
     `blocking`（缺省，老需求单行为不变）/ `degraded` / `optional`；
     未登记的缺口按档进 ERROR / WARN / INFO，登记过的缺口一律合规（契约 §5）。
  3. 缺失是否登记：任何缺口都必须在 issues 里**结构化**点名（`字段@期间` 紧邻 / 句首 `缺 字段@` + 同句 `@期间`），
     正文里顺带提到字段名不算；未登记 → 按 severity 报错（见上）。
    （过期条目的 WARN 同样按字段边界匹配，`net_profit` 不会命中 `parent_net_profit`）
  4. 环境能力与定位粒度（契约 §2 / §4，可选，缺省不影响老包）：
     `meta.capabilities` = `{python, web, line_numbers}` 布尔自报；
     `source.anchor` = `line`（缺省，行号定位）/ `section`（章节 + ≥6 字 quote 定位，
     此时**不校验** line，L1 仍须给 file）。

`--target <skill>`（契约 §2「一包多单」）：本次校验的目标 skill。缺省先取包内 `meta.intended_skills`，
再缺省从 `--requirements` 路径推断（`…/skills/<skill>/data-requirements.md` → `<skill>`）。
当目标 skill 与需求单所属 skill **不同**时，相对该需求单产生的「缺字段 / 期数不足 / 基期缺值且 issues 未登记」
类 ERROR 降级为 WARN（前缀 `[非目标 skill] `），汇总行单列「非目标缺口 N 条（已降级）」；
格式 / 币种 / 口径 / 派生值 / 语义类 ERROR **一律不降级**——只放宽「本 skill 要不要这个字段」这一件事。
目标与需求单 skill 相同时行为与未加 `--target` 逐字一致。

退出码：0 合规（含"缺但已诚实登记"）；1 有 ERROR。WARN 不影响退出码。
"""
import argparse
import calendar
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle_io import (PERIOD_NAMES, canonical_period, metric_currency, parse_period, period_key,  # noqa: E402
                       period_parts, period_style, period_variants, prev_year, quote_currency, resolve_period)

HERE = Path(__file__).resolve().parent
CUMULATIVE = {"income": True, "cashflow": True, "balance": False, "market": False}
META_REQUIRED = ("company", "code", "market", "currency", "data_through", "as_of")
TIERS = ("L1", "L2", "L3")
UNITS = ("", "_k", "_mn", "_bn", "_ps")
FREQS = ("daily", "weekly", "monthly")
MS_SPECIAL_UNITS = ("shares", "shares_mn", "ratio", "pct")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ISO_CCY_RE = re.compile(r"[A-Z]{3}")
# `issues` 登记匹配用（契约 §5）：字段名按 ASCII 标识符边界、期间按 `@` 前缀 + 数字边界
ID_BOUND_L = r"(?<![A-Za-z0-9_])"
ID_BOUND_R = r"(?![A-Za-z0-9_])"
_SENT_SPLIT = re.compile(r"[。；;\n！？!?]")
# 财年标签落键校验（契约 §3）：旧键（未声明 fiscal_year_end 的老包）沿用日历口径——
# 季度键 → 期末名义日历日，允许 ±5 天覆盖非标准月末；FY/H2 是「财年末累计」，键的年份 = 财年结束日所在日历年。
# 声明了 `meta.fiscal_year_end` 的包一律按该财年结束日推各期期末（见 _fiscal_target）。
PERIOD_END_TARGET = {"Q1": (3, 31), "Q2": (6, 30), "H1": (6, 30), "Q3": (9, 30), "Q4": (12, 31)}
PERIOD_END_YEAR_ONLY = ("FY", "H2")
PERIOD_END_SLACK_DAYS = 5
# `meta.fiscal_year_end`（契约 §3，C14）：MM-DD + 可选 fiscal_calendar 枚举；52/53 周财年容差 ±7 天
FYE_RE = re.compile(r"^(\d{2})-(\d{2})$")
FISCAL_LABEL_RE = re.compile(r"^FY\s*(\d{4})(?:\s*(Q[1-4]|H[12]))?$")
FISCAL_CALENDARS = ("calendar", "52_53_week")
FISCAL_SLACK_DAYS = {"calendar": 5, "52_53_week": 7}
# 财年结束日 → 该财年第 n 期期末的月份偏移（Q1 在财年结束前 9 个月，FY/H2/Q4 即财年结束日）
_FISCAL_MONTHS = {"Q1": 3, "Q2": 6, "H1": 6, "Q3": 9, "H2": 12, "Q4": 12, "FY": 12}
# 单季并列块勾稽容差（契约 §4）：相对 1% 与 0.5 个单位取大者
SQ_REL_TOL = 0.01
SQ_ABS_TOL = 0.5

# `close.adjust`（契约 §4b）：复权口径枚举。PE / 市值 / 回撤类一律 `none`，收益率类才用 qfq/hfq
CLOSE_ADJUST = ("none", "qfq", "hfq")
# `pe_ttm.method`（契约 §4c）：三个口径都自称 PE(TTM)，必须显式标
PE_METHODS = ("contract", "price_over_ttm_eps", "adjusted")
# 合并 SG&A（契约 §4）：美股用 `sga_expense` 替代销售费用 + 管理费用，两侧不得同时有值
SGA_FIELD = "sga_expense"
FEE_SPLIT_FIELDS = ("sell_expense", "admin_expense")
# 「一包多单」（契约 §2）：非目标 skill 的**需求单缺口**降级为 WARN，其余错误不降级
NON_TARGET_PREFIX = "[非目标 skill] "
REQUIREMENTS_FILENAME = "data-requirements.md"
# 缺失严重度（契约 §6）：需求单 required 条目可标 severity，缺省 blocking（老需求单行为不变）
SEVERITIES = ("blocking", "degraded", "optional")
DEFAULT_SEVERITY = "blocking"
SEVERITY_DUTY = {
    "blocking": "缺它算不出核心指标，拒绝出结论",
    "degraded": "相关判断降级为「不判」，不阻断合规",
    "optional": "只在缺口清单列一行，不影响合规",
}
# 定位粒度（契约 §4）：source.anchor 缺省 line。`section` 时用章节名 + quote 定位，不再要求 line。
SRC_ANCHORS = ("line", "section")
MIN_QUOTE_CHARS = 6
# 环境能力自报（契约 §2）：可选键，值是布尔；拼错的键只告警（否则声明静默丢失）
CAPABILITY_KEYS = ("python", "web", "line_numbers")


def skill_of_requirements(path):
    """从需求单路径推断所属 skill：`…/skills/<skill>/data-requirements.md` → `<skill>`。

    优先取 `skills/<skill>/` 一级目录；路径里没有 `skills` 段时退回「文件名是
    data-requirements.md 则取父目录名」。推断不出返回 None（调用方须按「不降级」处理，
    宁可严也不要因为路径猜错把真缺口放过去）。
    """
    if not path:
        return None
    p = Path(path)
    parts = p.parts
    for i, part in enumerate(parts[:-1]):
        if part == "skills" and i + 1 < len(parts) - 1:
            return parts[i + 1]
    if p.name == REQUIREMENTS_FILENAME and p.parent.name:
        return p.parent.name
    return None


def norm_targets(target):
    """把 `--target` 统一成 skill 名集合；脏值返回 None（= 不声明）。"""
    if target is None:
        return None
    if isinstance(target, str):
        name = target.strip()
        return {name} if name else None
    if isinstance(target, (list, tuple, set, frozenset)):
        names = {s.strip() for s in target if isinstance(s, str) and s.strip()}
        return names or None
    return None


def intended_targets(meta):
    """`meta.intended_skills` → skill 名集合。未声明返回 None；写坏（非字符串数组 / 空数组）也返回 None，
    由 `validate()` 单独报 ERROR——裸字符串不算合法声明（契约 §2 要求字符串数组）。"""
    declared = meta.get("intended_skills") if isinstance(meta, dict) else None
    if declared is None:
        return None
    if isinstance(declared, list) and declared and all(isinstance(s, str) and s.strip() for s in declared):
        return {s.strip() for s in declared}
    return None


def _gap_error_sink(errors, warnings, downgrade):
    """需求单缺口类 ERROR 的落点：目标 skill 不同 → 降级成带前缀的 WARN，否则原样进 errors。"""
    if downgrade:
        return lambda msg: warnings.append(NON_TARGET_PREFIX + msg)
    return errors.append


def _requirement_severities(req, errors):
    """需求单 required 条目 → {字段名 / `any_of(...)` 组标签: severity}（契约 §6）。

    缺省 `blocking`——没写 severity 的老需求单（risk-scan / 3r-framework）行为与旧版逐字一致。
    同一字段在多条条目里出现（如 `total_revenue` 按市场拆两条）必须标同一档，不一致 → ERROR，
    并保留更严的一档（宁可严）。
    """
    out = {}
    for item in req.get("required", []):
        sev = item.get("severity", DEFAULT_SEVERITY)
        tokens = ([("any_of(" + "|".join(item["any_of"]) + ")")] + list(item["any_of"])
                  if isinstance(item.get("any_of"), list) else [item.get("field")])
        if sev not in SEVERITIES:
            errors.append(f"需求单 {tokens[0]}: severity = {sev!r} 不在枚举 {SEVERITIES} 内")
            continue
        for t in tokens:
            if not t:
                continue
            prev = out.get(t)
            if prev is not None and prev != sev:
                errors.append(f"需求单字段 {t}: severity 多处不一致（{prev} / {sev}）——"
                              f"同一字段只能有一档，否则缺失行为不确定（契约 §6）")
                if SEVERITIES.index(sev) < SEVERITIES.index(prev):
                    out[t] = sev
                continue
            out[t] = sev
    return out


def _report_gap(sev, msg_base, errors, warnings, info, gap_err):
    """未登记的缺口按缺失严重度分派：blocking → ERROR / degraded → WARN / optional → INFO（契约 §6）。

    已登记（issues 点名）的缺口不走这里——契约 §5 的「登记即合规」对三档一视同仁，
    老包（腾讯/苹果的期数不足、基期缺值都已登记）因此不因分档新增 ERROR。
    """
    msg = f"{msg_base}——禁止静默留空（severity={sev}：{SEVERITY_DUTY[sev]}）"
    if sev == "blocking":
        gap_err(msg)
    elif sev == "degraded":
        warnings.append(msg)
    elif info is not None:
        info.append(msg)


def _check_capabilities(errors, warnings, meta):
    """`meta.capabilities`（契约 §2）：环境能力自报 `{python, web, line_numbers}`，可选键。

    三项都是布尔；拼错的键只告警（静默丢声明会让下游误以为环境没有这个能力）。
    """
    caps = meta.get("capabilities")
    if caps is None:
        return
    if not isinstance(caps, dict):
        errors.append("meta.capabilities 必须是 {python/web/line_numbers: bool} 对象（契约 §2）")
        return
    for key, val in caps.items():
        if key not in CAPABILITY_KEYS:
            warnings.append(f"meta.capabilities.{key}: 未知能力键（只认 {'/'.join(CAPABILITY_KEYS)}）——"
                            f"拼错会让能力声明静默丢失")
        elif not isinstance(val, bool):
            errors.append(f"meta.capabilities.{key} 须为布尔 true/false，现为 {val!r}（契约 §2）")


def _period_pat(period):
    """`@<period>`，`@` 后允许一个空格，期间后不得紧跟数字（2025Q3 不匹配 2025Q30）。"""
    return r"@\s?" + re.escape(period) + r"(?![0-9])"


def load_fields(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["fields"]


def load_requirements(path):
    """从 data-requirements.md 里抠第一个 ```json 块。"""
    text = Path(path).read_text(encoding="utf-8")
    m = re.search(r"```json\s*\n(.*?)```", text, re.S)
    if not m:
        raise ValueError(f"{path}: 找不到 ```json 需求单块")
    return json.loads(m.group(1))


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _parse_date(s):
    if not isinstance(s, str) or not DATE_RE.fullmatch(s):
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _registered(issues, field, period):
    """结构化登记匹配：只认明确点名「字段 + 期间」的写法，子串顺带提到不算。

    合法写法（契约 §5）：
      1. `字段@期间` 紧邻——`@` 后允许一个空格，如 `缺 cash_from_sales@2026Q3`；
      2. 句子以 `缺 <field>@` 开头，且同一句里出现 `@<period>`——覆盖并列期写法
         `缺 cash_from_sales@2026Q3 / @2025Q3（…）`。
    period 为 None（字段缺失 / 期数不足这类不带期间的缺口）：认 `字段@任一期间`
    或句子以 `缺 <field>` 开头。
    字段名按 ASCII 标识符边界匹配，期间按 `@` 前缀 + 数字边界匹配；正文里
    「已另填 deferred_revenue」这种顺带提及一律不算登记。
    """
    tok = ID_BOUND_L + re.escape(field) + ID_BOUND_R
    if period:
        # 期间两种写法都认（包内旧键 `2026Q3` / 财年键 `FY2026Q3` 的 issues 都能登记上）
        for per in period_variants(period):
            adjacent = re.compile(tok + _period_pat(per))
            head = re.compile(r"\s*缺\s*" + re.escape(field) + r"@")
            same_sent = re.compile(_period_pat(per))
            for s in issues:
                if adjacent.search(s):
                    return True
                for sent in _SENT_SPLIT.split(s):
                    if head.match(sent) and same_sent.search(sent):
                        return True
        return False
    any_period = re.compile(tok + r"@\s?(?:FY)?\d")
    head_any = re.compile(r"\s*缺\s*" + re.escape(field) + ID_BOUND_R)
    for s in issues:
        if any_period.search(s):
            return True
        for sent in _SENT_SPLIT.split(s):
            if head_any.match(sent):
                return True
    return False


def _mentions(text, tokens):
    """字段名按 ASCII 标识符边界出现（`net_profit` 不命中 `parent_net_profit`）。"""
    return any(re.search(ID_BOUND_L + re.escape(t) + ID_BOUND_R, text) for t in tokens)


def _prev_cum_keys(period):
    """同一财年内「上一个累计期」的候选键（契约 §4 single_quarter 勾稽），返回财年键。

    Q2 是本年 Q1；Q3 是本年 H1 或 Q2；FY/H2/Q4 是本年 Q3。Q1 没有同财年的上期累计
    （单季 = 累计，期初为 0），返回空列表。第一个有数值的候选即为基准。
    """
    pk = parse_period(period)
    if not pk:
        return []
    year, order = pk
    if order == 1:
        return []
    return [period_key(year, s) for s in PERIOD_NAMES[order - 1]]


def _cell(values, period):
    """按期间取单元格（两种写法都认）；不存在返回 None。"""
    k = resolve_period(values, period)
    return values.get(k) if k else None


def _check_value(errors, loc, entry, spec, label=None):
    """单个 `{value, source, asserted_zero}` 单元格的类型 / 溯源 / 0 语义（契约 §4）。

    返回可用的数值（合法数字），null 或非法返回 None。规则：
      - value 须为数字或 null；
      - `0.0` 必须带 `source`，或带 `asserted_zero: true`（0 不可溯源 ⇒ 视同缺失，ERROR）；
      - `asserted_zero` 只能标在 value == 0 的单元格上。
    """
    v = entry.get("value")
    if not _is_num(v) and v is not None:
        errors.append(f"{loc}: value 须为数字或 null，现为 {v!r}")
        return None
    if v is None:
        return None
    az = entry.get("asserted_zero")
    if az is not None and not isinstance(az, bool):
        errors.append(f"{loc}: asserted_zero 须为布尔 true，现为 {az!r}")
    asserted = az is True
    if asserted and v != 0:
        errors.append(f"{loc}: asserted_zero 只能标在 value == 0 的单元格上（现为 {v!r}）")
    src = entry.get("source")
    if v == 0 and src is None and not asserted:
        errors.append(f"{loc}: value 为 0 但既无 source 也无 asserted_zero——"
                      f"0 必须可溯源，否则视同缺失（确认为零请加 asserted_zero: true）")
        return v
    if src is None and not asserted:
        _validate_source(errors, loc, {}, allowed_tiers=spec["tiers"], label=label)
        return v
    if src is not None:
        _validate_source(errors, loc, src, allowed_tiers=spec["tiers"], label=label)
    return v


def _check_single_quarter(errors, name, f, spec, through_key=None, through=None):
    """`fields.<name>.single_quarter`：原文单季列 + 与累计块逐期勾稽（契约 §4）。

    `single_quarter[p] ≈ values[p] − values[上一累计期]`，容差 max(1% 相对, 0.5 单位)。
    上期累计不在包里（单份 10-Q 常态）时无从勾稽，不报错。
    """
    sq = f.get("single_quarter")
    if sq is None:
        return
    loc = f"fields.{name}.single_quarter"
    if spec["statement"] not in ("income", "cashflow"):
        errors.append(f"{loc}: 只有 income/cashflow（累计口径）字段可以带 single_quarter 块，"
                      f"{name} 是 {spec['statement']} 项")
        return
    if not isinstance(sq, dict):
        errors.append(f"{loc}: 必须是 {{期间: {{value, source}}}} 对象")
        return
    values = f.get("values") or {}
    for period, entry in sq.items():
        ploc = f"{loc}.{period}"
        pk = parse_period(period)
        if not pk:
            errors.append(f"{ploc}: 非法期间键")
            continue
        if through_key and pk > through_key:
            errors.append(f"{ploc}: 晚于 data_through {through}")
        if not isinstance(entry, dict):
            errors.append(f"{ploc}: 必须是 {{value, source}} 对象")
            continue
        v = _check_value(errors, ploc, entry, spec, name)
        if v is None:
            continue
        cum_entry = _cell(values, period)
        cum = cum_entry.get("value") if isinstance(cum_entry, dict) else None
        if not _is_num(cum):
            continue  # 同期没有累计值 ⇒ 无从勾稽
        base = []
        for k in _prev_cum_keys(period):
            e = _cell(values, k)
            bv = e.get("value") if isinstance(e, dict) else None
            if _is_num(bv):
                base.append((k, bv))
        if not base:
            if pk[1] == 1:
                base = [("期初", 0.0)]  # Q1：单季 = 累计，期初累计为 0
            else:
                continue
        base_key, base_val = base[0]
        expected = cum - base_val
        tol = max(abs(expected) * SQ_REL_TOL, SQ_ABS_TOL)
        if abs(v - expected) > tol:
            errors.append(f"{ploc}: 单季与累计差不符——single_quarter={v:g}，"
                          f"累计 {cum:g}@{period} − {base_val:g}@{base_key} = {expected:g}，"
                          f"差 {abs(v - expected):g} 超容差 {tol:g}（契约 §4 混列勾稽）")


def _check_basis(errors, warnings, name, f, spec):
    """口径子键 `basis`（契约 §4，目前只有 deferred_revenue 有枚举）。

    一个字段只能装一个口径：字段级与逐期 basis 合起来出现两种以上取值 ⇒ ERROR；
    一处都没声明 ⇒ WARN（老包不因缺 basis 变红）。
    """
    enum = spec.get("basis_enum")
    if not enum:
        return
    declared = []
    fb = f.get("basis")
    if fb is not None:
        if fb not in enum:
            errors.append(f"fields.{name}.basis = {fb!r} 不在枚举 {enum} 内")
        else:
            declared.append((f"{name}.basis", fb))
    for period, v in (f.get("values") or {}).items():
        if not isinstance(v, dict) or v.get("basis") is None:
            continue
        pb = v["basis"]
        if pb not in enum:
            errors.append(f"fields.{name}.{period}.basis = {pb!r} 不在枚举 {enum} 内")
        else:
            declared.append((f"{name}@{period}", pb))
    kinds = {b for _, b in declared}
    if len(kinds) > 1:
        detail = "、".join(f"{where}={b}" for where, b in declared)
        errors.append(f"fields.{name}: 同一字段不同期间混用 basis 口径（{detail}）——"
                      f"一个字段只能装一个口径（契约 §4）")
    elif not declared:
        warnings.append(f"fields.{name}: 未声明 basis（{'/'.join(enum)}）——"
                        f"同一字段可能混装流动项与合计口径，下游无法判断")


def _add_months(d, months):
    """日期加/减自然月（月末不足时夹到当月最后一天）。"""
    y = d.year + (d.month - 1 + months) // 12
    m = (d.month - 1 + months) % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _fiscal_year_end_of(meta):
    """`meta.fiscal_year_end` → `(月, 日)`；未声明或非法返回 None（非法另有报错）。"""
    raw = meta.get("fiscal_year_end")
    m = FYE_RE.match(str(raw or ""))
    if not m:
        return None
    mm, dd = int(m.group(1)), int(m.group(2))
    try:
        date(2024, mm, dd)
    except ValueError:
        return None
    return mm, dd


def _fiscal_target(year, suffix, fye):
    """财年 `year` 的第 `suffix` 期期末名义日：由财年结束日回推，不是硬编码日历。

    例：财年结束 09-27，`FY2026Q1` → 2025-12-27；`FY2026` → 2026-09-27。
    """
    mm, dd = fye
    y = int(year)
    return _add_months(date(y, mm, min(dd, calendar.monthrange(y, mm)[1])), _FISCAL_MONTHS[suffix] - 12)


def _fiscal_slack(meta):
    """财年核对容差：calendar ±5 天，52_53_week ±7 天（周末漂移）。"""
    return FISCAL_SLACK_DAYS.get(meta.get("fiscal_calendar") or "calendar", FISCAL_SLACK_DAYS["calendar"])


def _check_fiscal_year_end(errors, meta, bundle):
    """`meta.fiscal_year_end`（契约 §3，C14）：声明即严格核对各期期末。

    - `meta.market == "us"` 时必需（缺 → ERROR）：美股财年常非 12 月，不声明就无从核对键位；
    - 其它市场可选；声明了才核对，未声明时老包行为不变（不做任何断言）；
    - 核对「period_end − fiscal_year_end 的逻辑关系」：`FY{YYYY}Q{n}` 的期末须落在该财年第 n 季末
      ±5 天（`calendar`）/ ±7 天（`52_53_week`）。逐条看 `values` 与 `single_quarter` 里带 `period_end` 的单元格。
    """
    raw = meta.get("fiscal_year_end")
    if raw is None:
        if meta.get("market") == "us":
            errors.append("meta.market='us' 但缺 fiscal_year_end（MM-DD）——美股财年常非 12 月，"
                          "不声明就无法核对期间键与期末（契约 §3）")
        return
    if not FYE_RE.match(str(raw)):
        errors.append(f"meta.fiscal_year_end 须为 MM-DD（如 09-27 / 12-31），现为 {raw!r}")
        return
    fye = _fiscal_year_end_of(meta)
    if fye is None:
        errors.append(f"meta.fiscal_year_end = {raw!r} 不是合法月日（MM-DD）")
        return
    cal = meta.get("fiscal_calendar")
    if cal is not None and cal not in FISCAL_CALENDARS:
        errors.append(f"meta.fiscal_calendar = {cal!r} 不在枚举 {FISCAL_CALENDARS} 内")
        return
    tol = _fiscal_slack(meta)
    raw_fields = bundle.get("fields")
    fields_iter = raw_fields.items() if isinstance(raw_fields, dict) else ()
    for name, f in fields_iter:
        if not isinstance(f, dict):
            continue
        for block in ("values", "single_quarter"):
            cells = f.get(block) if isinstance(f.get(block), dict) else {}
            for period, cell in cells.items():
                if not isinstance(cell, dict):
                    continue
                pe = cell.get("period_end")
                parts = period_parts(period)
                if not pe or not parts:
                    continue  # 缺 period_end / 非法键另有报错
                d = _parse_date(str(pe))
                if d is None:
                    continue
                target = _fiscal_target(parts[0], parts[1], fye)
                delta = (d - target).days
                if abs(delta) > tol:
                    errors.append(
                        f"fields.{name}.{block}.{period}: period_end={pe} 与财年结束日 "
                        f"{fye[0]:02d}-{fye[1]:02d} 不符——{canonical_period(period)} 期末应为 "
                        f"{target.isoformat()} ±{tol} 天（{cal or 'calendar'}），实际差 {delta} 天（契约 §3）")


def _check_period_style(errors, bundle, meta):
    """同一包不得混用财年键与旧键（契约 §3，C14）：混用 → ERROR，文案点名两处。"""
    styles = {}
    raw_fields = bundle.get("fields")
    fields_iter = raw_fields.items() if isinstance(raw_fields, dict) else ()
    for name, f in fields_iter:
        if not isinstance(f, dict):
            continue
        for block in ("values", "single_quarter"):
            cells = f.get(block) if isinstance(f.get(block), dict) else {}
            for period in cells:
                st = period_style(period)
                if st:
                    styles.setdefault(st, []).append(f"fields.{name}.{block}.{period}")
    meta_keys = [("meta.data_through", meta.get("data_through"))]
    disc = meta.get("disclosures")
    if isinstance(disc, dict):
        meta_keys += [(f"meta.disclosures.{p}", p) for p in disc]
    for where, p in meta_keys:
        st = period_style(p)
        if st:
            styles.setdefault(st, []).append(f"{where}（{p}）")
    if len(styles) > 1:
        fy_ex = sorted(styles.get("fy") or [])[0]
        old_ex = sorted(styles.get("legacy") or [])[0]
        errors.append(f"同一包内混用财年键与旧键：{fy_ex} 是 FY 形式，{old_ex} 是旧形式——"
                      f"一个包只能有一种写法，跑 scripts/migrate_keys.py 统一成 FY 形式（契约 §3）")


def _period_end_of(cell):
    if isinstance(cell, dict) and cell.get("period_end"):
        return _parse_date(str(cell["period_end"]))
    return None


def _alias_of(f, cell):
    """`alias_of` 允许写在单期单元格（推荐）或字段级；没写返回 None。"""
    alias = (cell or {}).get("alias_of")
    return alias if alias is not None else f.get("alias_of")


def _alias_group_ok(f, values, keys):
    """同一 `period_end` 的键组是否构成合法别名组：`FY{YYYY}` + 同年 `Q4`/`H2` 且都带 alias_of。"""
    years, fy_keys = set(), []
    for p in keys:
        parts = period_parts(p)
        if not parts:
            return False
        years.add(parts[0])
        if parts[1] == "FY":
            fy_keys.append(p)
    if len(years) != 1 or len(fy_keys) != 1:
        return False
    fy_key = fy_keys[0]
    for p in keys:
        if p == fy_key:
            continue
        parts = period_parts(p)
        if not parts or parts[1] not in ("Q4", "H2"):
            return False
        alias = _alias_of(f, values.get(p))
        if alias is None or canonical_period(alias) != canonical_period(fy_key):
            return False
    return True


def _check_period_identity(errors, name, f, values):
    """期末唯一 + FY 封闭（契约 §3，C14，替代旧的「同年 FY 与 Q4/H2 互斥」）。

    1. **期末唯一**：`period_end` 相同的两个期间键不得并存（同一期末只能有一个名字）；
       唯一例外是 `FY{YYYY}` 与同年 `Q4`/`H2` 期末相等且 Q4/H2 带 `alias_of` 指向该 FY
       （保留 C9「防同一笔累计算两期」的意图，只是把判据从「同年」改成「同期未」）。
    2. **FY 封闭**：同一 `FY{YYYY}` 内，`Q4`/`H2` 的 `period_end` 必须等于该 FY 的 `period_end`；
       相等时允许并存，但必须带 `alias_of`。
    没有 `period_end` 的单元格（旧键老包）不参与这两条——期末是唯一事实锚，没有锚就不猜。
    """
    ends = {}
    for p, cell in values.items():
        d = _period_end_of(cell)
        if d is not None:
            ends[p] = d
    for p, d in sorted(ends.items()):
        parts = period_parts(p)
        if not parts or parts[1] not in ("Q4", "H2"):
            continue
        fy_key = resolve_period(values, period_key(parts[0], "FY"))
        if fy_key is None:
            continue
        fy_end = ends.get(fy_key)
        if fy_end is None:
            continue
        if fy_end != d:
            errors.append(
                f"fields.{name}.{p}: FY 封闭——{canonical_period(p)} 的 period_end={d.isoformat()} 必须等于 "
                f"{canonical_period(fy_key)} 的 period_end={fy_end.isoformat()}（同一财年 Q4/H2 与 FY 是同一期末，契约 §3）")
            continue
        alias = _alias_of(f, values.get(p))
        if alias is None:
            errors.append(
                f"fields.{name}.{p}: {canonical_period(fy_key)} 与 {canonical_period(p)} 同一期末并存——"
                f"须在 {canonical_period(p)} 上写 alias_of: \"{canonical_period(fy_key)}\"，"
                f"否则下游会把同一笔累计算两期（契约 §3）")
        elif canonical_period(alias) != canonical_period(fy_key):
            errors.append(
                f"fields.{name}.{p}: alias_of 须指向同期末的 {canonical_period(fy_key)}，现为 {alias!r}")
    by_end = {}
    for p, d in ends.items():
        by_end.setdefault(d, []).append(p)
    for d, keys in sorted(by_end.items()):
        if len(keys) < 2 or _alias_group_ok(f, values, keys):
            continue
        detail = "、".join(p if canonical_period(p) == p else f"{p}（{canonical_period(p)}）"
                          for p in sorted(keys))
        errors.append(f"fields.{name}: period_end={d.isoformat()} 被 {len(keys)} 个期间键共用（{detail}）——"
                      f"同一期末只能有一个名字（契约 §3 期末唯一）")


def _check_period_end(errors, loc, period, cell, fy_style):
    """每个期间条目必须带 `period_end`（契约 §3，C14）。

    财年键包（新写法）缺 `period_end` → ERROR：期末是唯一事实锚，键名不再承担年份语义。
    旧键包（老包兼容路径）不报——老包没有期末字段，`migrate_keys.py` 负责补。
    """
    if not isinstance(cell, dict):
        return
    pe = cell.get("period_end")
    if pe is None:
        if fy_style:
            errors.append(f"{loc}: 期间条目必须带 period_end（YYYY-MM-DD）——期末是唯一事实锚（契约 §3）")
        return
    if _parse_date(str(pe)) is None:
        errors.append(f"{loc}: period_end 须为 YYYY-MM-DD，现为 {pe!r}")


def _check_fiscal_meta(errors, meta, through):
    """财年标签落键（契约 §2/§3）。

    声明了 `meta.fiscal_year_end`：按该财年结束日推出各期期末，核对 `fiscal_label` 与 `data_through`
    是否同期间、`meta.period_end` 是否落在推出的期末（±5 / ±7 天）——苹果 9 月财年用这条。
    未声明（老包）：沿用旧日历口径，`period_end` 必须落在 `data_through` 的日历期间内（±5 天）。
    缺 `fiscal_label` 时不做任何断言（老包兼容），INFO 由 main() 打。
    """
    label = meta.get("fiscal_label")
    if not label:
        return
    if not isinstance(label, str):
        errors.append(f"meta.fiscal_label 须为字符串（公司自用标签，如 'FY2026 Q3'），现为 {label!r}")
        return
    pe = meta.get("period_end")
    fye = _fiscal_year_end_of(meta)
    if fye is not None:
        m = FISCAL_LABEL_RE.match(label.strip())
        if not m:
            errors.append(f"meta.fiscal_label 须为 'FY2026' / 'FY2026 Q3' 形式，现为 {label!r}")
            return
        ly, lsuffix = int(m.group(1)), (m.group(2) or "FY")
        tp = period_parts(through) if through else None
        if tp and (tp[0], tp[1]) != (ly, lsuffix):
            errors.append(
                f"meta.fiscal_label 与期间键不符：\n"
                f"  fiscal_label = {label!r}\n"
                f"  period_key   = {through!r}（{canonical_period(through)}）\n"
                f"  标签须指向 data_through 的财年期间（契约 §2/§3）")
        if not pe:
            errors.append("meta 声明了 fiscal_label 但缺 period_end——财年标签无法落键校验")
            return
        d = _parse_date(str(pe))
        if d is None:
            errors.append(f"meta.period_end 须为 YYYY-MM-DD，现为 {pe!r}")
            return
        tol = _fiscal_slack(meta)
        target = _fiscal_target(ly, lsuffix, fye)
        delta = (d - target).days
        if abs(delta) > tol:
            errors.append(
                "财年标签与期末不符（fiscal_label → period_key → period_end）：\n"
                f"  fiscal_label = {label!r}\n"
                f"  period_key   = {through!r}\n"
                f"  period_end   = {pe}（按财年结束日 {fye[0]:02d}-{fye[1]:02d} 推出应为 "
                f"{target.isoformat()} ±{tol} 天，实际差 {delta} 天）")
        return
    if not pe:
        errors.append("meta 声明了 fiscal_label 但缺 period_end——财年标签无法落键校验")
        return
    d = _parse_date(str(pe))
    if d is None:
        errors.append(f"meta.period_end 须为 YYYY-MM-DD，现为 {pe!r}")
        return
    tp = period_parts(through) if through else None
    if not tp:
        return  # data_through 非法另有报错
    year, suffix = tp[0], tp[1]
    if suffix in PERIOD_END_YEAR_ONLY:
        # 财年末：契约 §3 只认「结束日所在日历年」，月日无法断言（苹果 9 月财年、阿里 3 月财年都合法）。
        # 允许落在次年 1 月 1–5 日（12-31 财年末遇到周末/结算日的常见挪动）。
        ok = d.year == year or (d.year == year + 1 and (d - date(year, 12, 31)).days <= PERIOD_END_SLACK_DAYS)
        if not ok:
            errors.append(
                "财年标签与期间键不符（fiscal_label → period_key → period_end）：\n"
                f"  fiscal_label = {label!r}\n"
                f"  period_key   = {through!r}（{suffix} 键的年份须等于财年结束日所在年份 {year}）\n"
                f"  period_end   = {pe}（落在 {d.year} 年，与键差 {d.year - year} 年）"
            )
        return
    month, day = PERIOD_END_TARGET[suffix]
    target = date(year, month, day)
    delta = (d - target).days
    if abs(delta) > PERIOD_END_SLACK_DAYS:
        errors.append(
            "财年标签与期间键不符（fiscal_label → period_key → period_end）：\n"
            f"  fiscal_label = {label!r}\n"
            f"  period_key   = {through!r}（按日历期间应截至 {target.isoformat()} ±{PERIOD_END_SLACK_DAYS} 天）\n"
            f"  period_end   = {pe}（与 {target.isoformat()} 差 {delta} 天）"
        )


def _check_anchor(errors, loc, src):
    """定位粒度 `source.anchor`（契约 §4）：`line`（缺省）/ `section`。

    `section` 用「章节名 + ≥6 字原文片段」定位，**不校验 line**（云端/无行号渲染本只能这样定位）；
    返回实际生效的粒度，供 `_validate_source` 决定要不要强制 `file + line`。
    """
    anchor = src.get("anchor", "line")
    if anchor not in SRC_ANCHORS:
        errors.append(f"{loc}: source.anchor = {anchor!r} 不在枚举 {SRC_ANCHORS} 内"
                      f"（line = 行号定位，section = 章节 + quote 定位，契约 §4）")
        return "line"
    if anchor == "line":
        return anchor
    sec = src.get("section")
    if not (isinstance(sec, str) and sec.strip()):
        errors.append(f"{loc}: source.anchor='section' 必须给 section（章节名/标题）——"
                      f"没有章节名就无从定位（契约 §4）")
    quote = src.get("quote")
    if not (isinstance(quote, str) and len(quote.strip()) >= MIN_QUOTE_CHARS):
        errors.append(f"{loc}: source.anchor='section' 必须给 quote（≥{MIN_QUOTE_CHARS} 字原文片段），"
                      f"现为 {quote!r}（契约 §4）")
    return anchor


def _validate_source(errors, loc, src, allowed_tiers=TIERS, label=None):
    if not isinstance(src, dict):
        errors.append(f"{loc}: source 必须是对象")
        return
    tier = src.get("tier")
    anchor = _check_anchor(errors, loc, src)
    if tier not in TIERS:
        errors.append(f"{loc}: source.tier 须为 L1/L2/L3，现为 {tier!r}")
    elif tier not in allowed_tiers:
        errors.append(f"{loc}: 来源 {tier} 不被允许（{label or loc} 只认 {'/'.join(allowed_tiers)}）")
    elif tier == "L1":
        if anchor == "section":
            if not src.get("file"):
                errors.append(f"{loc}: L1 来源必须给 file（原文文件名）——章节锚靠 file + section 定位（契约 §4）")
        elif not (src.get("file") and src.get("line")):
            errors.append(f"{loc}: L1 来源必须给 file + line（原文定位）；"
                          f"拿不到行号请改 source.anchor='section' 并给 section + quote（契约 §4）")
    elif tier != "L1" and not src.get("provider"):
        errors.append(f"{loc}: {tier} 来源必须给 provider")


def _check_disclosures(errors, meta, as_of_date):
    """`meta.disclosures`（契约 §4c）：报告期 → 首次披露日，逐点 TTM 的披露日闸门靠它。

    返回 {报告期: date}（只含合法的）；未声明返回 None。存在 `market_series.pe_ttm` 时必需，
    缺了无法验证「历史点是否偷用了还没披露的利润」，由 `_check_pe_ttm` 报 ERROR。
    """
    disc = meta.get("disclosures")
    if disc is None:
        return None
    if not isinstance(disc, dict):
        errors.append("meta.disclosures 必须是 {报告期: 首次披露日 YYYY-MM-DD} 对象（契约 §4c）")
        return None
    out = {}
    for period, disclosed in disc.items():
        if not parse_period(period):
            errors.append(f"meta.disclosures 的键 {period!r} 不是报告期键（应为 FY2026Q3 / FY2026H1 / FY2025，"
                          f"旧写法 2026Q3 也接受）")
            continue
        d = _parse_date(str(disclosed))
        if d is None:
            errors.append(f"meta.disclosures.{period}: 首次披露日须为 YYYY-MM-DD，现为 {disclosed!r}")
            continue
        if as_of_date and d > as_of_date:
            errors.append(f"meta.disclosures.{period} = {disclosed} 晚于 meta.as_of {as_of_date.isoformat()}——"
                          f"披露日不可能在未来")
        out[period] = d
    return out


def _check_close_adjust(errors, warnings, m):
    """`market_series.close.adjust`（契约 §4b）：复权口径显式声明，缺省按不复权但先提醒。"""
    loc = "market_series.close"
    if "adjust" not in m:
        warnings.append(f"{loc}: 未声明 adjust（none/qfq/hfq），按不复权处理——"
                        f"PE / 市值 / 回撤类必须用 none（真实价），收益率类另声明 qfq/hfq，禁混用同一序列（契约 §4b）")
        return
    adj = m.get("adjust")
    if adj not in CLOSE_ADJUST:
        errors.append(f"{loc}.adjust = {adj!r} 不在枚举 {CLOSE_ADJUST} 内")


def _issues_mention(issues, token):
    """issues 里是否有条目按字段边界提到 token（用于 null 点是否交代过原因）。"""
    return any(re.search(ID_BOUND_L + re.escape(token) + ID_BOUND_R, s) for s in issues)


def _field_has_value(bundle, name):
    """字段是否有任一非 null 值（不看期间，整字段口径）。"""
    blk = (bundle.get("fields") or {}).get(name)
    if not isinstance(blk, dict):
        return False
    return any(isinstance(v, dict) and v.get("value") is not None for v in (blk.get("values") or {}).values())


def _check_sga_exclusive(errors, warnings, bundle, meta):
    """合并 SG&A 与销售/管理费用互斥（契约 §4：美股用 `sga_expense` 替代 sell/admin）。

    三条判据（C12）：
      - `sga_expense` 与 `sell_expense`/`admin_expense` 同时有值 ⇒ ERROR（同一笔费用装两处 = 双扣）；
      - `market != "us"` 却有 `sga_expense` ⇒ ERROR（A 股/港股必须拆成销售费用 + 管理费用）；
      - `market == "us"` 且 sell/admin 有值 ⇒ WARN（疑似把合并 SG&A 错挂到 sell/admin，应迁 sga_expense）。
    「有值」按整字段口径（任一期间非 null）——只在某期填了三处也是双扣。
    """
    sga = _field_has_value(bundle, SGA_FIELD)
    split = [f for f in FEE_SPLIT_FIELDS if _field_has_value(bundle, f)]
    market = meta.get("market")
    if sga and split:
        errors.append(
            f"fields.{SGA_FIELD} 与 {'、'.join('fields.' + f for f in split)} 同时有值——"
            f"合并 SG&A 与销售/管理费用二选一，同填即双扣（契约 §4）；美股只填 {SGA_FIELD}，"
            f"A 股/港股只填 sell/admin")
    if sga and market != "us":
        errors.append(
            f"fields.{SGA_FIELD} 只适用于美股（market='us'），本包 market={market!r}——"
            f"{SGA_FIELD} 是美股合并 SG&A 行，A 股/港股请拆成 sell_expense + admin_expense"
            f"（需求单已按 markets 限定）")
    if split and market == "us":
        warnings.append(
            f"market='us' 但 {'/'.join('fields.' + f for f in split)} 有值——美股疑似把合并 SG&A "
            f"错挂到 sell/admin，应迁到 {SGA_FIELD}（契约 §4：美股用合并 SG&A 替代销售/管理费用）")


def _check_pe_ttm(errors, warnings, m, ms, meta, disclosures, issues):
    """`market_series.pe_ttm`（契约 §4c）：method 必填 + meta.disclosures 必需 + 逐点披露日闸门。

    逐点 TTM 的含义是「每个点只许用该点已披露的最新报告期」，所以：
      - 没有 `meta.disclosures` ⇒ 无从验证是否偷未来 ⇒ ERROR；
      - `method` 缺失/不在枚举 ⇒ ERROR（三个口径都自称 PE(TTM)，报告里必须能对上号）；
      - `method != contract` 且无 `note` ⇒ ERROR（须写明与契约口径的差异）；
      - 任何点位早于「最早披露日」⇒ 该点无任何已披露报告期可拼 TTM ⇒ ERROR（应写 null 并登记）；
      - 序列里有 null 点但 issues 未点名 pe_ttm ⇒ WARN（契约要求点名原因）。
    本函数抓不住「某个中段点用了更晚的期」——那需要逐点重算，属组包方与复算脚本的职责（能力边界写在契约里）。
    """
    loc = "market_series.pe_ttm"
    if disclosures is None:
        errors.append(f"{loc}: 存在 pe_ttm 序列但 meta 缺 disclosures（报告期→首次披露日）——"
                      f"无法验证历史点是否偷用了未披露的利润（契约 §4c）")
    method = m.get("method")
    if method is None:
        errors.append(f"{loc}: 缺 method（须为 contract / price_over_ttm_eps / adjusted）——"
                      f"三个口径都自称 PE(TTM)，不标就无从复核（契约 §4c）")
    elif method not in PE_METHODS:
        errors.append(f"{loc}.method = {method!r} 不在枚举 {PE_METHODS} 内")
    elif method != "contract" and not str(m.get("note") or "").strip():
        errors.append(f"{loc}: method = {method!r} 但缺 note——须写明它与契约口径"
                      f"（close × 期末已发行股本 ÷ TTM 归母）的差异（契约 §4c）")

    close = ms.get("close") if isinstance(ms.get("close"), dict) else None
    adj = (close or {}).get("adjust")
    if adj in ("qfq", "hfq"):
        errors.append(f"{loc}: 依赖 market_series.close 计算，而 close.adjust = {adj!r}——"
                      f"复权价在除息日会制造 PE 台阶，PE / 市值 / 回撤类必须用 none（契约 §4b/§4c）")

    values = m.get("values") or {}
    dated = [(d, v) for d, v in values.items() if _parse_date(d)]
    if disclosures and dated:
        first = min(disclosures.values())
        early = sorted(d for d, _ in dated if _parse_date(d) < first)
        if early:
            errors.append(f"{loc}: {len(early)} 个点位早于最早披露日 {first.isoformat()}（最早 {early[0]}）——"
                          f"该点没有任何已披露报告期可拼 TTM，必须写 null 并在 issues 点名，不得沿用别的期（契约 §4c）")
    nulls = sorted(d for d, v in dated if v is None)
    if nulls and not _issues_mention(issues, "pe_ttm"):
        warnings.append(f"{loc}: {len(nulls)} 个 null 点（如 {nulls[0]}）未在 issues 说明原因——"
                        f"契约 §4c 要求点名（上年同期累计不可得时应写 null 而非沿用）")


def _validate_market_series(errors, warnings, ms, meta, as_of_date, disclosures=None, issues=None):
    issues = issues or []
    if not isinstance(ms, dict):
        errors.append("market_series 必须是 {metric: {...}} 对象")
        return
    for metric, m in ms.items():
        loc = f"market_series.{metric}"
        if not isinstance(m, dict):
            errors.append(f"{loc}: 必须是对象")
            continue
        freq = m.get("freq")
        if freq not in FREQS:
            errors.append(f"{loc}: freq 须为 daily/weekly/monthly，现为 {freq!r}")
        declared = m.get("currency")
        ccy = metric_currency(meta, m) or ""
        if declared is not None and not (isinstance(declared, str) and ISO_CCY_RE.fullmatch(declared)):
            errors.append(f"{loc}: currency 须为 ISO 4217 三字母大写，现为 {declared!r}")
            ccy = quote_currency(meta) or ""  # 回落到缺省链，避免叠加无意义的 unit 报错
        unit = m.get("unit")
        if unit is None:
            errors.append(f"{loc}: 缺 unit")
        elif unit not in MS_SPECIAL_UNITS and not any(unit == ccy + suf for suf in UNITS):
            if declared:
                errors.append(f"{loc}: 声明了 currency {declared!r} 但 unit {unit!r} 前缀与之不符（契约 §4b）")
            else:
                errors.append(f"{loc}: unit {unit!r} 与币种 {ccy!r} 不匹配或不在允许列表")
        if metric == "pe_ttm" and ccy and ccy != meta.get("currency") and not str(m.get("note") or "").strip():
            errors.append(f"{loc}: 行情币种 {ccy!r} ≠ 报表币种 {meta.get('currency')!r}，缺 note"
                          f"（须写明折算汇率值与日期，契约 §4c）")
        _validate_source(errors, loc, m.get("source") if m.get("source") is not None else {})
        if metric == "close":
            _check_close_adjust(errors, warnings, m)
        if metric == "pe_ttm":
            _check_pe_ttm(errors, warnings, m, ms, meta, disclosures, issues)
        values = m.get("values")
        if not isinstance(values, dict):
            errors.append(f"{loc}: values 必须是 {{YYYY-MM-DD: number|null}} 对象")
            continue
        for d_str, val in values.items():
            dk = _parse_date(d_str)
            if dk is None:
                errors.append(f"{loc}.{d_str}: 非法日期键（须为 YYYY-MM-DD）")
                continue
            if as_of_date and dk > as_of_date:
                errors.append(f"{loc}.{d_str}: 日期晚于 meta.as_of {as_of_date.isoformat()}")
            if not _is_num(val) and val is not None:
                errors.append(f"{loc}.{d_str}: value 须为数字或 null，现为 {val!r}")


def _validate_ms_requirements(errors, warnings, gaps, bundle, req, meta, issues, gap_err=None):
    gap_err = gap_err or errors.append
    ms_map = bundle.get("market_series")
    if not isinstance(ms_map, dict):
        ms_map = {}
    for item in req.get("market_series", []):
        metric = item["metric"]
        min_points = int(item.get("min_points", 1))
        allowed_freq = item.get("freq")
        if isinstance(allowed_freq, str):
            allowed_freq = [allowed_freq]
        if allowed_freq:
            bad = [fq for fq in allowed_freq if fq not in FREQS]
            if bad:
                errors.append(f"需求单 market_series.{metric} 包含非法 freq {bad!r}")
        if item.get("markets") and meta.get("market") not in item["markets"]:
            continue
        local = []
        entry = ms_map.get(metric)
        if not isinstance(entry, dict):
            local.append((metric, None, "序列缺失"))
        else:
            if allowed_freq and entry.get("freq") not in allowed_freq:
                local.append((metric, None, f"freq {entry.get('freq')!r} 不在允许范围 {allowed_freq}"))
            vals = entry.get("values")
            n = sum(1 for x in vals.values() if _is_num(x)) if isinstance(vals, dict) else 0
            if n < min_points:
                local.append((metric, None, f"点数不足 {n}<{min_points}"))
        for field, period, kind in local:
            gaps.append((field, period, kind))
            if not _registered(issues, field, period):
                gap_err(f"缺 {field}（{kind}）但 issues 未登记——禁止静默留空")
        if not local:
            stale = [s for s in issues if _mentions(s, [metric])]
            # pe_ttm 是唯一被契约 §4c 强制「有 null 就必须在 issues 点名原因」的序列：
            # 需求（点数）满足与 null 说明可以同时成立，此时说明不是过期条目。
            # 其他 metric（如 close）没有这条强制，仍然照旧判过期。
            nulls_are_explained_by_contract = (
                metric == "pe_ttm"
                and isinstance(entry, dict)
                and any(not _is_num(x) for x in (entry.get("values") or {}).values())
            )
            if stale and not nulls_are_explained_by_contract:
                warnings.append(f"issues 提到 {metric} 但需求满足，疑似过期条目：{stale[0]!r}")


def _field_gaps(bundle, name, min_periods, need_yoy, through):
    """单个 required 字段的缺口列表 [(field, period|None, kind)]（老口径，一行不改）。

    期间一律按财年键归一口径比较/输出（`2026Q3` 与 `FY2026Q3` 视为同一期）。
    """
    raw_fields = bundle.get("fields")
    blk = raw_fields.get(name) if isinstance(raw_fields, dict) else None
    values = blk.get("values") if isinstance(blk, dict) and isinstance(blk.get("values"), dict) else {}
    present = {
        (canonical_period(p) or p): (v.get("value") if isinstance(v, dict) else None)
        for p, v in values.items()
    }
    through = canonical_period(through) or through
    local = []
    if not isinstance(raw_fields, dict) or name not in raw_fields:
        local.append((name, None, "字段缺失"))
    else:
        if through and present.get(through) is None:
            local.append((name, through, "data_through 无值"))
        base = prev_year(through) if need_yoy and through else None
        if base and present.get(base) is None:
            local.append((name, base, "同比基期无值"))
        n = sum(1 for x in present.values() if x is not None)
        if n < min_periods:
            local.append((name, None, f"期数不足 {n}<{min_periods}"))
    return local


def _is_shortfall(local):
    """「字段缺失 / 期数不足」= 该字段在本包根本没备齐（any_of 判定只看这两类）。"""
    return any(k == "字段缺失" or k.startswith("期数不足") for _, _, k in local)


def _group_gaps(bundle, members, min_periods, need_yoy, through):
    """any_of 组：任一成员备齐（满足 min_periods）则整组通过，只报该成员的基期缺口；
    全组都不备齐才报一条 any_of(...) 缺口，并列出各成员实际期数。

    返回 [(field, period|None, kind, tokens)]：tokens = 该条缺口认哪几个名字的登记。
    成员级缺口只认**它自己**的登记（拿另一个成员的登记来蒙就是缺陷 A 的翻版）；
    组级缺口认 `any_of(...)` 或任一成员。"""
    per = {m: _field_gaps(bundle, m, min_periods, need_yoy, through) for m in members}
    ok = [m for m in members if not _is_shortfall(per[m])]
    if ok:
        return [(f, p, k, [f]) for m in ok for (f, p, k) in per[m]]
    label = "any_of(" + "|".join(members) + ")"
    counts = " / ".join(f"{m} {_count_nonnull(bundle, m)} 期" for m in members)
    return [(label, None, f"全体成员都不满足 min_periods={min_periods}（{counts}）", [label] + list(members))]


def _count_nonnull(bundle, name):
    raw_fields = bundle.get("fields")
    blk = raw_fields.get(name) if isinstance(raw_fields, dict) else None
    values = blk.get("values") if isinstance(blk, dict) and isinstance(blk.get("values"), dict) else {}
    return sum(1 for v in values.values() if isinstance(v, dict) and v.get("value") is not None)


def _bundle_uses_fy_style(bundle, meta):
    """包里是否已有财年键（`FY2026Q3`）。有 → 按新写法强制 `period_end`。"""
    raw_fields = bundle.get("fields")
    fields_vals = raw_fields.values() if isinstance(raw_fields, dict) else ()
    for f in fields_vals:
        if not isinstance(f, dict):
            continue
        for block in ("values", "single_quarter"):
            cells = f.get(block) if isinstance(f.get(block), dict) else {}
            if any(period_style(p) == "fy" for p in cells):
                return True
    if period_style(meta.get("data_through")) == "fy":
        return True
    disc = meta.get("disclosures")
    return isinstance(disc, dict) and any(period_style(p) == "fy" for p in disc)


def cumulative_error(name, f, spec):
    """cumulative 语义判定（唯一实现，validate() 与外部入口共用这一份）。

    返回错误文案或 None：`cumulative` 必须等于 standard-fields 里该字段 statement 的应有值
    （income/cashflow=True，balance/market=False）。文案格式与历史 validate 输出逐字一致。
    """
    cum = f.get("cumulative")
    if cum is CUMULATIVE[spec["statement"]]:
        return None
    return f"fields.{name}: cumulative={cum!r}，{spec['statement']} 项必须为 {CUMULATIVE[spec['statement']]}"


def validate(bundle, fields, req=None, req_skill=None, target=None, info=None):
    """返回 (errors, warnings, gaps)。gaps = [(field, period_or_None, kind)]，供调用方决定怎么处置。

    `req_skill` = 需求单所属 skill；`target` = 本次校验的目标 skill（str 或字符串列表）。
    两者都存在且 target 不含 req_skill 时启用「一包多单」降级：需求单缺口类 ERROR 变 WARN。
    `info` = 可选列表；传入时，`severity=optional` 的未登记缺口追加进去（不传则只留在 gaps 里），
    返回形状仍是三元组（契约 §6）。
    """
    errors, warnings, gaps = [], [], []
    if not isinstance(bundle, dict):
        errors.append("数据包顶层必须是 JSON 对象")
        return errors, warnings, gaps
    raw_meta = bundle.get("meta")
    if not isinstance(raw_meta, dict):
        errors.append("meta 必须是对象")
        meta = {}
    else:
        meta = raw_meta
    issues = bundle.get("issues", [])
    declared = meta.get("intended_skills")
    declared_targets = intended_targets(meta)
    if declared is not None and declared_targets is None:
        errors.append('meta.intended_skills 须为非空 skill 名字符串数组（如 ["earnings-teardown"]）——'
                      '校验器据此判断非目标缺口，写坏了无从降级')
    targets = norm_targets(target)
    if targets is None:
        targets = declared_targets
    downgrade = bool(targets and req_skill and req_skill not in targets)
    gap_err = _gap_error_sink(errors, warnings, downgrade)
    if bundle.get("schema_version") != "1.0":
        errors.append("schema_version 必须为 '1.0'")
    for k in META_REQUIRED:
        if not meta.get(k):
            errors.append(f"meta 缺 {k}")
    if not isinstance(issues, list) or not all(isinstance(s, str) for s in issues):
        errors.append("issues 必须是字符串数组")
        issues = []
    ccy = meta.get("currency", "")
    if ccy and not ISO_CCY_RE.fullmatch(ccy):
        errors.append(f"meta.currency 须为 ISO 4217 三字母大写，现为 {ccy!r}")
    qccy = meta.get("quote_currency")
    if qccy is not None:
        if not (isinstance(qccy, str) and ISO_CCY_RE.fullmatch(qccy)):
            errors.append(f"meta.quote_currency 须为 ISO 4217 三字母大写，现为 {qccy!r}")
            qccy = None  # 非法则回落 meta.currency，不再叠加下游 unit 报错
    market_ccys = [c for c in (ccy, qccy) if c]
    as_of_date = _parse_date(str(meta["as_of"])) if meta.get("as_of") else None
    if meta.get("as_of") and as_of_date is None:
        errors.append(f"meta.as_of 须为 YYYY-MM-DD，现为 {meta['as_of']!r}")
    through = meta.get("data_through")
    if through and not parse_period(through):
        errors.append(f"meta.data_through 非法期间键 {through!r}（应为 FY2026Q3 / FY2026H1 / FY2026）")
    through_key = parse_period(through) if through else None
    _check_period_style(errors, bundle, meta)
    _check_capabilities(errors, warnings, meta)
    fy_style = _bundle_uses_fy_style(bundle, meta)
    _check_fiscal_year_end(errors, meta, bundle)
    _check_fiscal_meta(errors, meta, through)
    disclosures = _check_disclosures(errors, meta, as_of_date)

    raw_fields = bundle.get("fields")
    if raw_fields is not None and not isinstance(raw_fields, dict):
        errors.append("fields 必须是 {字段名: {...}} 对象")
        raw_fields = {}
    for name, f in (raw_fields or {}).items():
        spec = fields.get(name)
        if spec is None:
            errors.append(f"fields.{name}: 不在标准字段表内（外部字段名没映射？）")
            continue
        if not isinstance(f, dict):
            errors.append(f"fields.{name}: 必须是对象")
            continue
        unit = f.get("unit")
        if unit is None:
            errors.append(f"fields.{name}: 缺 unit")
        elif name.endswith("_shares"):
            if unit not in ("shares", "shares_mn"):
                errors.append(f"fields.{name}: 股本类 unit 须为 shares/shares_mn，现为 {unit!r}")
        elif spec["statement"] == "market":
            # 行情类标量：unit 前缀允许 currency 或 quote_currency（契约 §4、§2）
            if not any(unit == c + suf for c in market_ccys for suf in UNITS):
                allowed = " / ".join(repr(c) for c in market_ccys) or repr(ccy)
                errors.append(f"fields.{name}: unit {unit!r} 与币种 {allowed} 不匹配")
        elif not any(unit == ccy + suf for suf in UNITS):
            errors.append(f"fields.{name}: unit {unit!r} 与币种 {ccy!r} 不匹配")
        cum_err = cumulative_error(name, f, spec)   # 判据只一份：本文件单纯的 cumulative_error
        if cum_err:
            errors.append(cum_err)
        values = f.get("values") or {}
        if not isinstance(values, dict):
            errors.append(f"fields.{name}: values 必须是 {{期间: {{...}}}} 对象")
            continue
        # 期末唯一 + FY 封闭（契约 §3）：只对带 period_end 的单元格生效
        _check_period_identity(errors, name, f, values)
        for period, v in values.items():
            pk = parse_period(period)
            if not pk:
                errors.append(f"fields.{name}.{period}: 非法期间键")
                continue
            if through_key and pk > through_key:
                errors.append(f"fields.{name}.{period}: 晚于 data_through {through}")
            if not isinstance(v, dict):
                errors.append(f"fields.{name}.{period}: 单元格必须是对象")
                continue
            _check_value(errors, f"fields.{name}.{period}", v, spec, name)  # null 不要求来源，缺的原因写进 issues
            _check_period_end(errors, f"fields.{name}.{period}", period, v, fy_style)
        _check_basis(errors, warnings, name, f, spec)
        _check_single_quarter(errors, name, f, spec, through_key, through)
        for period, v in (f.get("single_quarter") if isinstance(f.get("single_quarter"), dict) else {}).items():
            _check_period_end(errors, f"fields.{name}.single_quarter.{period}", period, v, fy_style)

    _check_sga_exclusive(errors, warnings, bundle, meta)

    if "market_series" in bundle and bundle["market_series"] is not None:
        _validate_market_series(errors, warnings, bundle["market_series"], meta, as_of_date,
                                disclosures=disclosures, issues=issues)

    if req:
        known = set(fields)
        for item in req.get("required", []):
            names = item.get("any_of") if isinstance(item.get("any_of"), list) else [item.get("field")]
            for name in names:
                if name not in known:
                    errors.append(f"需求单字段 {name} 不在标准表内")
        for name in req.get("optional", []):
            if name not in known:
                errors.append(f"需求单 optional 字段 {name} 不在标准表内")
        sev_of = _requirement_severities(req, errors)
        for item in req.get("required", []):
            min_periods = int(item.get("min_periods", 1))
            need_yoy = item.get("need_yoy_base", True)
            if item.get("markets") and meta.get("market") not in item["markets"]:
                continue  # 市场专属科目（如 A 股税金及附加）对其他市场不强制
            if "any_of" in item:
                members = item["any_of"]
                if not isinstance(members, list) or not members:
                    errors.append("需求单 any_of 必须是非空字段名数组")
                    continue
                local = _group_gaps(bundle, members, min_periods, need_yoy, through)
                stale_tokens = list(members)
            else:
                name = item["field"]
                local = [(f, p, k, [name]) for (f, p, k) in _field_gaps(bundle, name, min_periods, need_yoy, through)]
                stale_tokens = [name]
            for field, period, kind, tokens in local:
                gaps.append((field, period, kind))
                where = f"{field}@{period}" if period else field
                if not any(_registered(issues, t, period) for t in tokens):
                    sev = next((sev_of[t] for t in [field] + list(tokens) if t in sev_of), DEFAULT_SEVERITY)
                    _report_gap(sev, f"缺 {where}（{kind}）但 issues 未登记",
                                errors, warnings, info, gap_err)
            if not local:
                stale = [s for s in issues if _mentions(s, stale_tokens)]
                if stale:
                    warnings.append(f"issues 提到 {stale_tokens[0]} 但必需期次齐全，疑似过期条目：{stale[0]!r}")
        _validate_ms_requirements(errors, warnings, gaps, bundle, req, meta, issues, gap_err)

    # 数据质量硬合理性防线（S1–S4）：不可被 issues 橡皮图章静音
    try:
        import data_quality as _dq  # noqa: E402
        dq_rep = _dq.evaluate_bundle(bundle)
        for chk in dq_rep.get("sanity_checks") or []:
            if chk.get("status") == "HARD_FAIL":
                errors.append(f"[data_quality/{chk.get('id')}] {chk.get('detail')}")
    except Exception as exc:
        warnings.append(f"[data_quality] 校验执行异常（未静默跳过）：{exc}")
    return errors, warnings, gaps


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bundle")
    ap.add_argument("--requirements", help="业务 skill 的 data-requirements.md（含 ```json 需求单）")
    ap.add_argument("--target",
                    help="本次校验的目标 skill（如 earnings-teardown）。缺省取包内 meta.intended_skills，"
                         "再缺省从 --requirements 路径推断；与需求单 skill 不同时非目标缺口降级为 WARN")
    ap.add_argument("--fields", default=str(HERE.parent / "standard-fields.json"))
    a = ap.parse_args()
    try:
        bundle = json.load(open(a.bundle, encoding="utf-8"))
        fields = load_fields(a.fields)
        req = load_requirements(a.requirements) if a.requirements else None
    except (OSError, ValueError, KeyError) as e:
        print(f"读入失败: {e}", file=sys.stderr)
        sys.exit(2)
    req_skill = skill_of_requirements(a.requirements)
    targets = norm_targets(a.target) or intended_targets(bundle.get("meta"))
    info = []
    errors, warnings, gaps = validate(bundle, fields, req, req_skill=req_skill, target=targets, info=info)
    for f, p, kind in gaps:
        print(f"[gap]   {f}@{p or '-'}: {kind}")
    for w in warnings:
        print(f"[WARN]  {w}")
    for m in info:
        print(f"[INFO]  {m}")
    for e in errors:
        print(f"[ERROR] {e}")
    downgraded = sum(1 for w in warnings if w.startswith(NON_TARGET_PREFIX))
    tail = f"== {a.bundle}: {len(errors)} ERROR, {len(warnings)} WARN, {len(gaps)} 缺口"
    if targets and req_skill and req_skill not in targets:
        tail += (f" | 目标 {'/'.join(sorted(targets))} ≠ 需求单 {req_skill}，"
                 f"非目标缺口 {downgraded} 条（已降级）")
    print(tail + "==")
    meta = bundle.get("meta") or {}
    if not meta.get("fiscal_label"):
        print("[INFO]  未声明 fiscal_label；期间键正确性由生产者负责")
    if not _bundle_uses_fy_style(bundle, meta):
        print("[INFO]  包内仍是旧键（2026Q3 形式），未带 period_end——兼容路径，"
              "跑 scripts/migrate_keys.py 可迁到财年键（契约 §3）")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
