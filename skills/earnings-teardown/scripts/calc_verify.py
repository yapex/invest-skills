#!/usr/bin/env python3
"""三件套自算核验清单 — 拆解+排雷+3R 共用的指标批量计算器（2026-08-29 茅台三件套复跑固化；2026-12-01 改吃数据包）

用法:
    python3 scripts/calc_verify.py <bundle.json> --period 2026Q3 [--rev 100 ...]
        # 本期 + 同比基期标量直接从数据包取（extract_period_inputs），显式 CLI 参数优先；不传 --period 用 meta.data_through
    python3 scripts/calc_verify.py [<bundle.json>] --rev 本期营收亿 --cost 本期成本亿 --np 本期归母亿 \
        [--rev-prev 上期营收亿 --np-prev 上期归母亿] [--ocf 本期OCF亿 --capex 本期CapEx亿] [--eps 本期EPS --shares 期末已发行股本亿股] \
        [--seg "名称:上期,本期;名称:上期,本期;..."] [--tax-surcharge 税金附加亿 --sell-exp 销售费用亿 --admin-exp 管理费用亿 --rd 研发亿 --int-exp 利息费用亿] \
        [--no-strict] [--show-financing]

bundle.json: ../invest-shared/data-bundle.md 契约的数据包（传了输出合同负债/净现比序列、单季倒算、近 3 期科目速览；配 --period 时还直接取数）。字段名只用标准名。
输出: 毛利率、FCF、股数勾稽、分部YoY+增量贡献率+加总核验+剔除明星子项剩余增速、净现比、
      核心利润与获现率——全部附算式（拆解第六节清单 + 排雷 Layer2 口径）

口径（契约 data-bundle.md「口径派生与缺省」）：
- 收入口径按市场选：cn → operating_revenue（营业收入）优先；hk/us → total_revenue 优先；都缺 → 报缺；
- 费用侧二选一：包内有 `sga_expense`（美股合并 SG&A）就只用它；没有才用 sell_expense + admin_expense。
  两者同时有值 → 只用 sga（避免双扣）并打警告，口径裁决交校验器（ERROR）；
- 费用项缺任一 → 核心利润 N/A（缺值不按 0，绝不拿经营利润冒充核心利润）；美股没有
  税金及附加 / 利息费用科目（需求单 markets 限定），这两项不算缺项、公式里也不含；
- 加权平均股数若由归母÷EPS 反推（derived:true / note 标「推算」）→ 股数勾稽 SKIP（自证无效）；
- 预收取候选组：contract_liab 优先，缺则 deferred_revenue，输出标明实际字段。

入口硬闸（阶段2）：算指标前先跑五条会计恒等式（毛利勾稽 / 归属切割 / 股数勾稽 / 分部加总 / FCF），
任一 FAIL → 打印 `FAIL <编号> <等式> 左值=X 右值=Y 差=Z 容差=T` 并 exit 1，**一个字的报告都不出**；
缺数据 → `SKIP <编号> <原因>`（不算失败）。判定段追加在全部既有输出之后，原有打印一行不动。
纯 CLI 参数（无 bundle / raw_inputs）没有可比对的原始披露，不做恒等式；`--no-strict` 跳过五条并在
输出首行打 `WARNING: 恒等式未校验`。判据细则见 references/rules-numeric.md §14。

标量参数单位=亿元（EPS=元、股本=亿股）；数据包内数值按 unit 自动换算成 meta.currency 基本单位。
现金流三项（operating_cash_flow / capital_expenditure 现金口径 / financing_cash_flow）单季一律按「累计差」
倒算：Q3 = 9M − 6M。基期累计缺时该科目单季 N/A，但文案必须点名缺哪期、该补哪份报告
（`N/A（缺 6M 累计，无法倒算单季；需补半年报）`），不许只写 N/A；raw 与 bundle 两个入口走同一套。
核心计算已拆为纯函数（calc_gross_margin / calc_fcf / calc_segment_metrics /
calc_single_quarter / bundle_series_summary / extract_period_inputs / calc_core_profit /
calc_margin_bridge / calc_attribution_check / calc_capex_asset_check /
calc_full_single_quarter / calc_ttm / calc_annual_comparison / calc_rolling_summary），
可被单测与其他脚本直接 import。
"""
import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))
try:
    import market_specs  # noqa: E402  三市场一等公民声明式配置（含 INVEST_SHARED_HOME 解析）
    _SHARED_SCRIPTS = market_specs.require_shared_scripts_dir()
    if str(_SHARED_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SHARED_SCRIPTS))
    from bundle_io import (PERIOD_NAMES, canonical_period, parse_period, period_key, prev_year,  # noqa: E402
                           resolve_period, revenue_for_ratios, scale_factor, series)
    import validate_bundle  # noqa: E402  D5：cumulative 语义判据复用同一份实现
except (ImportError, RuntimeError) as exc:
    # 依赖不全时给人话，不抛裸 traceback（D1）。exit 2 = 环境问题，不是数据问题。
    print(
        f"ERROR 缺 invest-shared：{exc}\n"
        "请把 invest-shared 与 earnings-teardown 装在同一 skills 目录下，或设置 INVEST_SHARED_HOME 指向 invest-shared 目录（见 SKILL.md 安装要求）",
        file=sys.stderr,
    )
    sys.exit(2)


from _calc_core import (  # noqa: E402
    ACCRUAL_TAG,
    CAPEX_ACCRUAL_FIELD,
    CAPEX_FIELD,
    CASH_FLOW_SQ_FIELDS,
    CORE_EXPENSE_KEYS,
    CORE_EXPENSE_LABELS,
    DERIVED_NOTE_MARKERS,
    FCF_FIELD,
    FEE_SUM_KEYS,
    IDENTITY_EQ,
    IDENTITY_SEGMENT_TOL_REL,
    IDENTITY_SHARES_TOL_REL,
    IDENTITY_TOL_ABS,
    IDENTITY_TOL_REL,
    NA_DIV,
    NA_MISS,
    PERIOD_INPUT_FIELDS,
    SHARES_FIELD,
    SHARES_WA_FIELD,
    SQ_BASE_REPORT,
    SQ_FIELDS,
    SUMMARY_FIELDS,
    SUMMARY_GROUPS,
    _CORE_TERM_FMT,
    _capex_with_basis,
    _chg_val,
    _core_missing_hint,
    _first_known_cell,
    _first_value,
    _first_value_with_field,
    _is_derived,
    _money_suffix,
    _pct,
    _periods,
    _print_segments,
    _same_order_keys,
    _seg_val,
    _show,
    _sq_cell,
    _value,
    calc_core_profit,
    calc_fcf,
    calc_gross_margin,
    calc_segment_metrics,
    calc_single_quarter,
    extract_period_inputs,
    safe_div,
    sq_missing_base_note,
)
from _quality_checks import (  # noqa: E402
    _BRIDGE_ABSENT_MAP,
    _BRIDGE_ITEMS,
    _BRIDGE_SIGN_CHECK_FIELDS,
    _print_compounding_track,
    _print_quality_checks,
    bundle_series_summary,
    calc_attribution_check,
    calc_capex_asset_check,
    calc_compounding_track,
    calc_margin_bridge,
)
from _raw_inputs import (  # noqa: E402
    BLOCKING_FIELDS,
    CUMULATIVE_GATE_FIELDS,
    PERIOD_END_KEY,
    RAW_QUOTE_MIN,
    RAW_RESERVED_KEYS,
    STANDARD_FIELDS_JSON,
    _CUMULATIVE_STATEMENTS,
    _STANDARD_CACHE,
    _has_raw_value,
    _locator_errors,
    _locator_to_source,
    _raw_amount_yi,
    _raw_period_end,
    _segment_errors,
    _standard_field_meta,
    cumulative_errors,
    hk_quarter_undisclosed_fields,
    input_kind,
    missing_blocking_fields,
    raw_segments_arg,
    raw_to_bundle,
    validate_raw_inputs,
)
from _identities import (  # noqa: E402
    _identity_num,
    _identity_result_rows_unusable,
    _money_tol,
    _segment_revenue_sum,
    check_identities,
    identity_line,
    print_identities,
)
from _rolling_window import (  # noqa: E402
    calc_annual_comparison,
    calc_full_single_quarter,
    calc_rolling_summary,
    calc_ttm,
    print_rolling_summary,
)

def _print_bundle(bundle, show_financing=False):
    """序列/单季/近 3 期速览。show_financing：需求单要融资净现金流时把 `fin=` 一并打出来（默认不打）。"""
    E = 1e8
    fmt = lambda v, d=1: f"{v / E:,.{d}f}" if v is not None else "N/A"
    # 单季倒算段：两位小数（两位小数对账/冷启动验收直接取数）；只改展示精度，不改任何计算。
    fmt_sq = lambda v, d=2: f"{v / E:,.{d}f}" if v is not None else "N/A"
    print("\n== 序列速览（数据包） ==")
    # 预收候选组：合同负债优先，缺则递延收入；打印实际用的字段（D6：美股只有 deferred_revenue）
    cl, cl_field = [], None
    for f in SUMMARY_GROUPS[2]:
        cl = [(p, v) for p, v in series(bundle, f) if v is not None]
        if cl:
            cl_field = f
            break
    if cl:
        print(f"-- 预收序列(亿，字段={cl_field}) --")
        for p, v in cl[-8:]:
            print(f"  {p}: {v / E:,.1f}")
    np_ = dict(series(bundle, "parent_net_profit"))
    ncr = [(p, safe_div(v, np_[p])) for p, v in series(bundle, "operating_cash_flow")
           if v is not None and np_.get(p) is not None]
    ncr = [(p, r) for p, r in ncr if r is not None]
    if ncr:
        print("-- 净现比序列 --")
        for p, r in ncr[-10:]:
            print(f"  {p}: {r:.2f}")

    print("\n== 单季倒算（累计差） ==")
    sq = calc_single_quarter(bundle)
    if not sq:
        print(f"  {NA_MISS}（无累计报告期）")
    else:
        for period in list(sq)[-4:]:
            r = sq[period]
            gm = f"{r['gross_margin']:.2f}%" if r["gross_margin"] is not None else "N/A"
            capex_tag = ACCRUAL_TAG if r.get("capex_basis") == "accrual" else ""
            fcf_tag = ACCRUAL_TAG if r.get("fcf_basis") == "accrual" else ""
            fin = (f" fin={_sq_cell(r, 'financing_cash_flow', fmt_sq)}" if show_financing else "")
            print(f"  {period}: rev={_sq_cell(r, 'total_revenue', fmt_sq)}({r.get('revenue_field') or 'N/A'}) "
                  f"cost={_sq_cell(r, 'operating_cost', fmt_sq)} 毛利率={gm} "
                  f"np={_sq_cell(r, 'parent_net_profit', fmt_sq)} "
                  f"ocf={_sq_cell(r, 'operating_cash_flow', fmt_sq)} "
                  f"capex={_sq_cell(r, 'capital_expenditure', fmt_sq)}{capex_tag} "
                  f"fcf={_sq_cell(r, 'free_cash_flow', fmt_sq)}{fcf_tag}{fin}")

    print("\n== 近 3 期序列速览 ==")
    rows = bundle_series_summary(bundle, 3)
    if not rows:
        print(f"  {NA_MISS}（数据包无可用科目）")
    for r in rows:
        gm = f"{r['gross_margin']:.2f}%" if r["gross_margin"] is not None else "N/A"
        dl = r["summary_field"].get("contract_liab") or "contract_liab/deferred_revenue"
        chg = "  ".join(
            f"{label} {_chg_val(r['chg'][field], r.get('chg_na', {}).get(field))}"
            for field, label in (("accounts_receivable", "应收"), ("inventory", "存货"),
                                 ("contract_liab", "预收"), ("gross_margin", "毛利率"))
        )
        print(f"  {r['period']}: 应收={fmt(r['accounts_receivable'])} 存货={fmt(r['inventory'])} "
              f"预收={fmt(r['contract_liab'])}({dl}) 毛利率={gm} | 环比 {chg}")


def _load_run_logger():
    rl_path = _SHARED_SCRIPTS / "run_logger.py"
    if not rl_path.is_file():
        return None
    alias = "invest_shared_run_logger"
    if alias in sys.modules:
        return sys.modules[alias]
    try:
        spec = importlib.util.spec_from_file_location(alias, rl_path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[alias] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def _emit_verify_event(*, bundle, period, identities, track, has_seg, seg_scope, duration_ms, failed_hard=False):
    rl = _load_run_logger()
    if rl is None:
        return
    meta = (bundle or {}).get("meta") or {}
    logger = rl.RunLogger(
        layer="calc",
        component="earnings-teardown.calc_verify",
        symbol=str(meta.get("code") or ""),
        period=str(period or ""),
    )
    if not logger.enabled:
        return
    failed_ids = [r.get("no") for r in (identities or []) if r.get("status") == "FAIL"]
    split_suspected = bool((track or {}).get("share_split_suspected")) if isinstance(track, dict) else False
    if failed_hard or failed_ids:
        level, status, rc = ("ERROR" if failed_hard else "WARN"), "fail", "VALIDATION_FAILED"
    elif split_suspected:
        level, status, rc = "WARN", "warn", "SHARE_SPLIT_SUSPECTED"
    else:
        level, status, rc = "INFO", "ok", ""
    logger.emit(
        "calc.verify",
        level=level,
        status=status,
        reason_code=rc,
        duration_ms=duration_ms,
        metrics={
            "identity_count": len(identities or []),
            "failed_identity_count": len(failed_ids),
            "share_split_suspected": split_suspected,
            "has_segment_check": bool(has_seg),
        },
        detail={
            "failed_identities": failed_ids,
            "seg_scope": str(seg_scope or ""),
        },
    )


def main():
    _t0 = time.monotonic()
    ap = argparse.ArgumentParser()
    ap.add_argument("json", nargs="?", default=None, help="数据包 bundle.json（可选，传了输出序列/单季倒算）")
    ap.add_argument("--period", default=None, help="本期期间键（如 2026Q3）：从 bundle.json 直接取本期与同比基期标量，缺省用 meta.data_through")
    ap.add_argument("--anchor-period", dest="anchor_period", default=None, help="可选复利轨起始财年锚点（如 FY2021）")
    ap.add_argument("--rev", type=float, help="本期营收(亿)")
    ap.add_argument("--cost", type=float, help="本期营业成本(亿)")
    ap.add_argument("--np", type=float, help="本期归母(亿)")
    ap.add_argument("--rev-prev", type=float, default=None)
    ap.add_argument("--np-prev", type=float, default=None)
    ap.add_argument("--ocf", type=float, default=None)
    ap.add_argument("--capex", type=float, default=None)
    ap.add_argument("--eps", type=float, default=None)
    ap.add_argument("--shares", type=float, default=None, help="期末总股本(亿股)")
    ap.add_argument("--seg", default=None, help='分部 "名称:上期,本期;名称:上期,本期"（两期绝对值，单位：亿）')
    ap.add_argument("--seg-scope", dest="seg_scope", choices=("period", "sq"), default="period",
                    help="分部核验分母口径：period=本期累计/年报营收（默认）；sq=单季倒算营收（适合年报 Q4 单季分部核验）")
    ap.add_argument("--tax-surcharge", type=float, default=None)
    ap.add_argument("--sell-exp", type=float, default=None)
    ap.add_argument("--admin-exp", type=float, default=None)
    ap.add_argument("--sga-exp", dest="sga", type=float, default=None,
                    help="合并 SG&A（美股 sga_expense；与 sell/admin 二选一，同时给只用它）")
    ap.add_argument("--rd", type=float, default=None)
    ap.add_argument("--int-exp", type=float, default=None, help="利息费用（科目正值，非财务费用整体）")
    ap.add_argument("--no-strict", dest="no_strict", action="store_true",
                    help="跳过五条会计恒等式硬闸（输出首行打 WARNING: 恒等式未校验）")
    ap.add_argument("--show-financing", dest="show_financing", action="store_true",
                    help="单季倒算一行额外打出融资净现金流（fin=；需求单要这项时才用，默认不打）")
    ap.add_argument("--json", dest="as_json", action="store_true",
                    help="以结构化 JSON 输出三层滚动窗口、质量穿透与五恒等式结果（便于程序/Agent 直接消费）")
    ap.add_argument("--json-out", dest="json_out", default=None,
                    help="可选：将结构化 JSON 同步写入指定路径，同时正常输出文本报告（避免重复执行）")
    a = ap.parse_args()
    if a.no_strict and not a.as_json:
        print("WARNING: 恒等式未校验")   # 必须是首行输出（--no-strict 的硬要求）
    a.shares_wa = None       # 加权平均股数（亿股）；只有包里取到才有值
    a.shares_basis = None    # 勾稽分母口径：weighted_avg / period_end / None
    explicit_rev = False     # 显式 --rev 优先时不打「收入口径」标注（值不是从包里取的）

    bundle = None
    doc = None
    kind = None
    if a.json:
        with open(a.json, encoding="utf-8") as fh:
            doc = json.load(fh)
        try:
            kind = input_kind(doc)
        except ValueError as exc:
            print(f"输入形态错误：{exc}", file=sys.stderr)
            sys.exit(1)
    elif a.period:
        print("提示：--period 需搭配数据包参数，本次忽略", file=sys.stderr)
    if kind == "raw" and doc is not None:
        errors = validate_raw_inputs(doc)
        if errors:
            print("raw_inputs 校验失败，拒绝计算：", file=sys.stderr)
            for err in errors:
                print(f"  - {err}", file=sys.stderr)
            sys.exit(1)
        raw_period = a.period or (doc.get("meta") or {}).get("data_through")
        missing = missing_blocking_fields(doc, raw_period)
        if missing:
            print(f"拒绝计算：{raw_period} 缺 blocking 字段 {len(missing)} 个：{'、'.join(missing)}", file=sys.stderr)
            print("  blocking 口径见 data-requirements.md §零；缺任一不许出结论，先回补数据。", file=sys.stderr)
            sys.exit(1)
        undisclosed = hk_quarter_undisclosed_fields(doc, raw_period)
        if undisclosed and not a.as_json:
            print(f"港股季报未披露项（{raw_period}）：{'、'.join(undisclosed)}")
            if SHARES_FIELD in undisclosed:
                print(f"降级提示：{raw_period}（港股季报）缺期末 total_shares（期末已发行股本）——"
                      "市值/每股净资产/PB 不可算（不按 0 计）；股数勾稽走 weighted_avg_shares 加权平均口径")
        bundle = raw_to_bundle(doc)          # 只换形状；以下所有公式函数与 bundle 路径完全同一份
        if a.seg is None:
            a.seg = raw_segments_arg(doc, raw_period)
        if not a.as_json:
            print(f"== 原始输入取数 == 期间 {raw_period}（raw_inputs；与数据包共用同一套公式）")
    elif kind == "bundle":
        bundle = doc
    if kind == "bundle":
        # D5 入口闸：cumulative 语义（最小集）不合格 → 只报错、不出报告段、exit 1。
        cum_errs = cumulative_errors(bundle)
        if cum_errs:
            for err in cum_errs:
                print(f"ERROR {err}", file=sys.stderr)
            print("cumulative 语义错误：balance / market 项必须 cumulative=False（判据同 invest-shared "
                  "validate_bundle）→ 不出报告，先回改数据包", file=sys.stderr)
            sys.exit(1)
    if bundle and (a.period or a.rev is None):
        # 显式 CLI 参数优先；没传的才用包里的值（显式 --capex 是用户自报口径，不继承包里的口径标签）
        explicit_capex = a.capex is not None
        explicit_shares = a.shares is not None
        explicit_rev = a.rev is not None
        extracted = extract_period_inputs(bundle, a.period)
        for key, val in extracted.items():
            if not hasattr(a, key) or getattr(a, key) is None:
                setattr(a, key, val)
        if explicit_capex:
            a.capex_basis = None
        if explicit_shares:  # 用户自报的 --shares 按期末口径处理（契约：--shares 是期末已发行股本）
            a.shares_basis = "period_end"
        rev_hint = "" if explicit_rev else ("；收入口径=" + (getattr(a, "rev_field", None) or "N/A"))
        period_label = a.period or bundle["meta"].get("data_through")
        if not a.as_json:
            if kind == "raw":
                print(f"  期间 {period_label}（显式 CLI 参数优先{rev_hint}）")
            else:
                print(f"== 数据包取数 == 期间 {period_label}（--period；显式 CLI 参数优先{rev_hint}）")
    if a.shares_basis is None and a.shares is not None:
        a.shares_basis = "period_end"  # 没走包取数（纯 CLI / 显式 --shares）：按期末已发行口径

    # 五条会计恒等式硬闸：先判、后打印——任一 FAIL 立即 exit 1，一个字的报告都不出。
    # 纯 CLI 参数（没有数据包 / raw_inputs）没有可比对的原始披露，不做恒等式（也就不打印该段）。
    identity_period = a.period or ((bundle or {}).get("meta") or {}).get("data_through")
    identities = check_identities(doc, bundle, identity_period) if bundle else []
    if identities and not a.no_strict:
        failed = [r for r in identities if r["status"] == "FAIL"]
        if failed:
            for r in failed:
                print(identity_line(r), file=sys.stderr if a.as_json else sys.stdout)
            _emit_verify_event(
                bundle=bundle,
                period=identity_period,
                identities=identities,
                track=None,
                has_seg=bool(a.seg),
                seg_scope=a.seg_scope,
                duration_ms=(time.monotonic() - _t0) * 1000.0,
                failed_hard=True,
            )
            print(f"恒等式失败 {len(failed)} 条（期间 {identity_period}）→ 不出报告，exit 1", file=sys.stderr)
            sys.exit(1)

    rolling = calc_rolling_summary(bundle, identity_period) if bundle else None
    seg_rev = a.rev
    seg_rev_prev = a.rev_prev
    seg_scope_eff = a.seg_scope
    seg_scope_note = None
    if a.seg and a.seg_scope == "sq":
        sq_obj = (rolling or {}).get("single_quarter") if rolling else None
        sq_vals = (sq_obj or {}).get("values") or {}
        sq_yoy_vals = (sq_obj or {}).get("yoy_values") or {}
        if sq_vals.get("revenue") is not None and sq_yoy_vals.get("revenue") is not None:
            seg_rev = round(sq_vals["revenue"] / 1e8, 4)
            seg_rev_prev = round(sq_yoy_vals["revenue"] / 1e8, 4)
            seg_scope_note = f"按单季倒算营收校核（{sq_obj.get('label') or 'SQ'}={seg_rev:.2f}亿，基期={seg_rev_prev:.2f}亿）"
        else:
            seg_scope_eff = "period"
            seg_scope_note = "⚠️ 单季倒算营收缺失，--seg-scope sq 已回退至 period 口径"

    if a.as_json or a.json_out:
        segment_check = None
        if a.seg:
            if seg_rev is not None and seg_rev_prev is not None:
                segment_check = {
                    "scope": seg_scope_eff,
                    "rev_base_yi": seg_rev,
                    "rev_prev_yi": seg_rev_prev,
                    "note": seg_scope_note,
                    "result": calc_segment_metrics(a.seg, seg_rev, seg_rev_prev),
                }
            else:
                segment_check = {
                    "scope": seg_scope_eff,
                    "rev_base_yi": seg_rev,
                    "rev_prev_yi": seg_rev_prev,
                    "note": seg_scope_note or "缺少本期或基期营收，无法执行分部核验",
                    "result": None,
                }
        track_obj = calc_compounding_track(bundle, identity_period, anchor_period=a.anchor_period) if bundle else None
        payload = {
            "period": canonical_period(identity_period or "") or identity_period,
            "strict_identities_checked": not a.no_strict,
            "rolling_window": rolling,
            "quality_checks": (
                {
                    "margin_bridge": calc_margin_bridge(bundle, identity_period),
                    "attribution": calc_attribution_check(bundle, identity_period),
                    "capex_assets": calc_capex_asset_check(bundle, n=3),
                }
                if bundle else None
            ),
            "compounding_track": track_obj,
            "identities": identities if not a.no_strict else [],
        }
        if segment_check is not None:
            payload["segment_check"] = segment_check
        if a.json_out:
            with open(a.json_out, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
        if a.as_json:
            _emit_verify_event(
                bundle=bundle,
                period=payload["period"],
                identities=identities if not a.no_strict else [],
                track=track_obj,
                has_seg=bool(a.seg),
                seg_scope=seg_scope_eff,
                duration_ms=(time.monotonic() - _t0) * 1000.0,
            )
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return

    print("== 拆解核验 ==")
    rev_field = getattr(a, "rev_field", None)
    if rev_field and not explicit_rev:
        market = market_specs.normalize_market((bundle or {}).get("meta", {}).get("market"))
        spec = market_specs.get_market_spec(market)
        rule = spec["revenue_rule"]
        primary_rev = spec["revenue_fields"][0]
        if rev_field != primary_rev:
            if primary_rev == "operating_revenue":
                rule += "；本包无营业收入，回落营业总收入（口径混用，比率需注明）"
            else:
                rule += "；本包无营业总收入，回落营业收入"
        print(f"收入口径: {rev_field}（{rule}）")
    if a.rev is not None and a.cost is not None:
        _show("毛利率", f"({a.rev}-{a.cost})/{a.rev}", calc_gross_margin(a.rev, a.cost))
    if a.rev is not None and a.rev_prev is not None:
        _show("营收YoY", f"({a.rev}-{a.rev_prev})/{a.rev_prev}", _pct(a.rev - a.rev_prev, a.rev_prev))
    if a.np is not None and a.np_prev is not None:
        _show("归母YoY", f"({a.np}-{a.np_prev})/{a.np_prev}", _pct(a.np - a.np_prev, a.np_prev))
    capex_tag = ACCRUAL_TAG if getattr(a, "capex_basis", None) == "accrual" else ""
    if a.ocf is not None:
        if a.capex is None:
            print(f"FCF{capex_tag}: N/A（现金口径与计提口径 CapEx 都缺，不按 0 计）")
        else:
            _show(f"FCF{capex_tag}", f"{a.ocf}-|{a.capex}|", calc_fcf(a.ocf, a.capex), _money_suffix(bundle))
            if capex_tag:
                print(f"  口径：CapEx 取自 {CAPEX_ACCRUAL_FIELD}（投入/计提口径）——现金付款口径该期缺，FCF 按计提口径计")
    if a.np is not None and a.eps is not None:
        implied = safe_div(a.np, a.eps)
        basis = a.shares_basis
        den = a.shares_wa if basis == "weighted_avg" else (a.shares if basis == "period_end" else None)
        den_label = "加权平均" if basis == "weighted_avg" else ("期末已发行" if basis == "period_end" else "")
        tag = f"shares={basis}" if basis else "shares=N/A"
        if basis == "weighted_avg" and getattr(a, "shares_wa_derived", False):
            # 自证：加权平均股数本身就是归母÷EPS 反推出来的，再拿归母÷EPS 验证偏差恒 0
            print(f"股数勾稽({tag}): SKIP（加权平均股数由 EPS 反推，自证无效）")
        elif implied is None:
            print(f"股数勾稽({tag}): {a.np}/{a.eps} = {NA_DIV}")
        elif den is None:
            print(f"股数勾稽({tag}): 归母/eps={implied:.3f}亿股，但 weighted_avg_shares 与 total_shares 都缺 → 不做判定（不当 0）")
        else:
            dev = _pct(implied - den, den)
            if dev is None:
                print(f"股数勾稽({tag}): {a.np}/{a.eps}={implied:.3f}亿股 vs {den_label}{den}亿股 = {NA_DIV}")
            else:
                flag = "✓容差内" if abs(dev) <= 2 else "✗ 超2%必须查明"
                print(f"股数勾稽({tag}): {a.np}/{a.eps}={implied:.3f}亿股 vs {den_label}{den}亿股, 偏差{dev:+.2f}%")
                print(f"  判定: {flag}")
        if basis == "period_end":
            print("  口径：weighted_avg_shares 缺 → 勾稽回退 total_shares（期末口径，与 EPS 分母口径不同）")
        if a.shares is not None and basis == "weighted_avg":
            print(f"  期末股本(total_shares)={a.shares}亿股：市值/每股净资产用它，EPS 分母用加权平均")
    if a.seg and seg_rev is not None and seg_rev_prev is not None:
        if seg_scope_note:
            print(f"分部口径: {seg_scope_note}")
        _print_segments(calc_segment_metrics(a.seg, seg_rev, seg_rev_prev), seg_rev)

    print("\n== 排雷/穿透核验 ==")
    if a.ocf is not None and a.np is not None:
        _show("净现比", f"{a.ocf}/{a.np}", safe_div(a.ocf, a.np), "")
    core = None
    market = ((bundle or {}).get("meta") or {}).get("market")
    core_vals = {"rev": a.rev, "cost": a.cost}
    core_vals.update({k: getattr(a, k, None) for k in CORE_EXPENSE_KEYS})
    core_info = calc_core_profit(core_vals, market)
    money = _money_suffix(bundle)
    if core_info["warning"]:
        print(f"警告: {core_info['warning']}", file=sys.stderr)
    if a.rev is None or a.cost is None:
        print("核心利润: N/A（缺 营业收入或营业成本，不按 0 计）")
    elif core_info["missing"]:
        # 缺项不按 0：苹果无管理费用/财务费用（利息费用）→ 核心利润 ≡ 经营利润的伪结果不再输出
        hint = _core_missing_hint(core_info["missing"], market)
        print(f"核心利润: N/A（缺 {'、'.join(core_info['missing'])}，不按 0 计{hint}）")
    else:
        core = core_info["value"]
        _show("核心利润", core_info["formula"], core, money)
        for n in core_info.get("notes") or []:
            print(f"  注：{n}")
    if core is None:
        print(f"核心利润获现率: N/A（核心利润 N/A，不参与任何比值）")
    elif a.ocf is not None:
        _show("核心利润获现率", f"{a.ocf}/{core:.2f}", safe_div(a.ocf, core), "")

    track_obj = None
    if bundle:
        _print_bundle(bundle, show_financing=a.show_financing)
        _print_quality_checks(bundle, identity_period)
        print_rolling_summary(calc_rolling_summary(bundle, identity_period), bundle)
        track_obj = calc_compounding_track(bundle, identity_period, anchor_period=a.anchor_period)
        _print_compounding_track(track_obj)

    if identities and not a.no_strict:
        print_identities(identities, identity_period)
    _emit_verify_event(
        bundle=bundle,
        period=identity_period,
        identities=identities if not a.no_strict else [],
        track=track_obj,
        has_seg=bool(a.seg),
        seg_scope=seg_scope_eff,
        duration_ms=(time.monotonic() - _t0) * 1000.0,
    )


if __name__ == "__main__":
    main()
