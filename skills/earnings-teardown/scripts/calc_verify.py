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
calc_margin_bridge / calc_attribution_check / calc_capex_asset_check），可被单测与其他脚本直接 import。
"""
import argparse
import json
import sys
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

NA_DIV = "N/A（分母为0）"
NA_MISS = "N/A（缺字段）"
# CapEx 双口径：capital_expenditure=现金付款口径；capital_expenditure_accrual=投入/计提口径（港股 MD&A 資本開支）。
# 两口径同期可差 20%+，混用就是错——回退到 accrual 时输出必须带标签，不许静默替换。
CAPEX_FIELD = "capital_expenditure"
CAPEX_ACCRUAL_FIELD = "capital_expenditure_accrual"
ACCRUAL_TAG = "(计提口径)"
# 股数两口径：total_shares=期末已发行（剔库存股，市值/每股净资产用）；weighted_avg_shares=期间加权平均（EPS 分母）。
# 勾稽（净利÷EPS≈股数）优先加权平均，缺失才回退期末口径；输出必须标明用的是哪一个，不许静默换口径。
SHARES_FIELD = "total_shares"
SHARES_WA_FIELD = "weighted_avg_shares"
# 五条会计恒等式硬闸（阶段2）。容差与「缺任一项 → SKIP」都写死在这里：改阈值＝改规则，
# 必须同步改 references/rules-numeric.md §14 与 tests/test_earnings_teardown.py。
IDENTITY_TOL_REL = 0.005            # 金额类相对容差 0.5%
IDENTITY_TOL_ABS = 1e6              # 金额类绝对容差：1 百万本位币
IDENTITY_SHARES_TOL_REL = 0.01      # 股数类容差 1%
IDENTITY_SEGMENT_TOL_REL = 0.03     # 分部加总容差 3%
# 恒等式 ⑤ 的右值：包内独立披露的 FCF。standard-fields.json 里没有这个字段，
# 只有显式登记了披露值的包才会走到判定；没有就是「缺任一项」→ SKIP，不拿现算值自证。
FCF_FIELD = "free_cash_flow"
IDENTITY_EQ = {
    1: "revenue-cost=gross_profit",
    2: "net_profit=parent_net_profit+minority_interest_income",
    3: "parent_net_profit/basic_eps=weighted_avg_shares",
    4: "sum(segment.revenue)=total_revenue",
    5: "fcf=operating_cash_flow-|capital_expenditure|",
}


# ---------------------------------------------------------------- 纯函数

def safe_div(num, den):
    """安全除法：分子/分母缺失或分母为 0 → None（不抛 ZeroDivisionError）。"""
    if num is None or den is None or den == 0:
        return None
    return num / den


def _pct(num, den):
    r = safe_div(num, den)
    return None if r is None else r * 100


def calc_gross_margin(rev, cost):
    """毛利率（%）。cost == 0 是合法输入（毛利率 100%），不能按 truthiness 跳过。"""
    if rev is None or cost is None:
        return None
    return _pct(rev - cost, rev)


def calc_fcf(ocf, capex):
    """FCF = OCF − |CapEx|；缺失任一 → None。capex 正负号都按流出处理。

    本函数只管算术，不管口径：调用方必须自己保证传进来的是同一口径的 capex，
    且 accrual 口径（投入/计提）要在输出里标「(计提口径)」（见 _capex_with_basis）。
    """
    if ocf is None or capex is None:
        return None
    return ocf - abs(capex)


def calc_segment_metrics(seg, rev, rev_prev):
    """分部 YoY / 增量贡献 / 加总核验 / 剔除明星子项后的剩余增速。

    seg 形如 "名称:上期,本期;名称:上期,本期"（单位=亿元）。
    返回 dict；所有除零场景给 None，不抛异常。
    """
    total_inc = rev - rev_prev if rev is not None and rev_prev is not None else None
    segments = []
    for item in (seg or "").split(";"):
        item = item.strip()
        if not item:
            continue
        name, _, pair = item.partition(":")
        b_s, _, c_s = pair.partition(",")
        try:
            b, c = float(b_s), float(c_s)
        except ValueError:
            continue
        segments.append({
            "name": name.strip(), "prev": b, "curr": c, "inc": c - b,
            "yoy": _pct(c - b, b), "contrib": None,
        })
    for s in segments:
        s["contrib"] = _pct(s["inc"], total_inc)

    sum_prev = sum(s["prev"] for s in segments)
    sum_curr = sum(s["curr"] for s in segments)
    sum_diff = sum_curr - rev if rev is not None else None
    sum_dev_pct = _pct(sum_diff, rev) if sum_diff is not None else None

    star = max(segments, key=lambda s: s["inc"]) if segments else None
    star_contrib = _pct(star["inc"], total_inc) if star is not None else None
    remaining = None
    if star is not None and total_inc is not None and rev_prev is not None:
        remaining = _pct(total_inc - star["inc"], rev_prev - star["prev"])

    return {
        "segments": segments,
        "total_inc": total_inc,
        "sum_prev": sum_prev,
        "sum_curr": sum_curr,
        "sum_diff": sum_diff,
        "sum_dev_pct": sum_dev_pct,
        "star_name": star["name"] if star is not None else None,
        "star_prev": star["prev"] if star is not None else None,
        "star_inc": star["inc"] if star is not None else None,
        "star_contrib_pct": star_contrib,
        "remaining_growth": remaining,
    }


# ---------------------------------------------------------------- 数据包（../invest-shared/data-bundle.md）

# 单季倒算用的累计科目；收入口径不在这里定，统一走 bundle_io.revenue_for_ratios（按市场选分母口径）
# capital_expenditure 的口径回退单独走 _capex_with_basis（要带口径标签），这里只为兼容保留候选组
# 现金流三项都要能倒算：OCF / CapEx（现金口径）/ 融资净现金流。美股 10-Q 现金流量表常只给 9 个月累计，
# 单季只能靠「9M − 6M」倒出来；financing_cash_flow 属需求单可选，只倒算、默认不打印（--show-financing 打开）。
CASH_FLOW_SQ_FIELDS = ("operating_cash_flow", CAPEX_FIELD, "financing_cash_flow")
SQ_FIELDS = (("total_revenue", "operating_revenue"), ("operating_cost",), ("parent_net_profit",),
             ("operating_cash_flow",), (CAPEX_FIELD,), ("financing_cash_flow",))
# 单季倒算的累计基期（序位 1 的 Q1 不需要上期）。基期缺时文案必须点名缺哪期累计、该补哪份报告，
# 不许只写 N/A——美股 10-Q 只给 9M 累计时，这是唯一正确出口（任务卡 t_d4e84fa2）。
SQ_BASE_REPORT = {2: ("Q1", "一季报"), 3: ("6M", "半年报"), 4: ("9M", "三季报")}


def sq_missing_base_note(order):
    """累计序位 → 缺基期文案（`缺 6M 累计，无法倒算单季；需补半年报`）；Q1 无基期 → None。"""
    info = SQ_BASE_REPORT.get(order)
    if info is None:
        return None
    label, report = info
    return f"缺 {label} 累计，无法倒算单季；需补{report}"


# 近 3 期摘要：前三个是时点科目组（组内首个优先，缺则回落），gross_margin 现算
SUMMARY_GROUPS = (("accounts_receivable",), ("inventory",), ("contract_liab", "deferred_revenue"),
                  ("gross_margin",))
SUMMARY_FIELDS = tuple(g[0] for g in SUMMARY_GROUPS)
# 核心利润要扣的费用项：缺任一项 → 核心利润 N/A（不按 0 计）；字段有值 0.0 且带 source（公司确认无此科目）→ 照常计入
CORE_EXPENSE_LABELS = {"tax_surcharge": "税金及附加", "sell_exp": "销售费用", "admin_exp": "管理费用",
                       "sga": "合并 SG&A（sga_expense）",
                       "rd": "研发费用", "int_exp": "利息费用"}
CORE_EXPENSE_KEYS = ("tax_surcharge", "sell_exp", "admin_exp", "sga", "rd", "int_exp")
# 费用侧二选一（契约 §4 / 市场配置 market_specs.py）：美股用 sga_expense 替代 sell_expense + admin_expense；
# 两侧同时有值 = 同一笔费用装两处（双扣）。各市场结构性不存在的费用项统一由 market_specs.MARKET_SPECS 声明。
FEE_SUM_KEYS = ("sell_exp", "admin_exp")
_CORE_TERM_FMT = {"tax_surcharge": "-税附{}", "sell_exp": "-销售{}", "admin_exp": "-管理{}",
                  "sga": "-SG&A{}", "rd": "-研发{}", "int_exp": "-利息{}"}
# 派生值兜底识别：组包脚本用「归母÷EPS」反推加权平均股数时，字段块/单元格可标 derived:true；
# 没标注的老包按 note 里的「推算/反推」字样识别。派生值不能用于自证类勾稽。
DERIVED_NOTE_MARKERS = ("推算", "反推")


def _value(bundle, field, period):
    """数据包某字段某期的值（已换算成货币基本单位）；缺字段/缺期 → None。

    期间键两种写法都认（`series()` 已统一成财年键，这里把查询键归一，见契约 §3 C14）。
    """
    return dict(series(bundle, field)).get(canonical_period(period) or period)


def _is_derived(bundle, field, period):
    """该字段该期的值是否由其他字段推算而来（契约可选键 derived:true；老包 note 兜底）。

    `period` 可以是任一写法——按包内实际键取单元格（契约 §3 C14）。
    """
    blk = (bundle.get("fields") or {}).get(field) or {}
    if blk.get("derived") is True:
        return True
    values = blk.get("values") or {}
    key = resolve_period(values, period) or period
    cell = values.get(key) or {}
    if isinstance(cell, dict):
        if cell.get("derived") is True:
            return True
        note = str(cell.get("note") or "")
        if any(m in note for m in DERIVED_NOTE_MARKERS):
            return True
    return False


def _first_value(bundle, candidates, period):
    for f in candidates:
        v = _value(bundle, f, period)
        if v is not None:
            return v
    return None


def _first_value_with_field(bundle, candidates, period):
    """按候选组顺序取首个有值的字段，返回 (值, 字段名)；全缺 → (None, None)。"""
    for f in candidates:
        v = _value(bundle, f, period)
        if v is not None:
            return v, f
    return None, None


def _capex_with_basis(bundle, keys):
    """按 keys 顺序取 CapEx 累计值，返回 (值, 口径)。

    口径优先级：现金付款口径 capital_expenditure 优先；该期缺失时，港股中报/年报（H1/FY）
    不回退计提口径（由 market_specs.capex_allows_accrual 约束）；港股季报（Q1/Q3）及显式带
    capital_expenditure_accrual 的通用测试包允许回退投入/计提口径并强制标「(计提口径)」。
    """
    for p in keys:
        v = _value(bundle, CAPEX_FIELD, p)
        if v is not None:
            return v, "cash"
    market = str(((bundle or {}).get("meta") or {}).get("market") or "").strip().lower()
    if market == "hk" and keys and not market_specs.capex_allows_accrual("hk", keys[0]):
        return None, None
    for p in keys:
        v = _value(bundle, CAPEX_ACCRUAL_FIELD, p)
        if v is not None:
            return v, "accrual"
    return None, None


def _same_order_keys(period):
    """同一累计序位的全部期间键（财年形式）：FY2025H1 → FY2025H1 / FY2025Q2；FY2025 → FY2025 / FY2025H2 / FY2025Q4。"""
    pk = parse_period(period)
    return [period_key(pk[0], n) for n in PERIOD_NAMES[pk[1]]] if pk else []


# --period 取数的字段映射：键 = CLI 参数名（连字符转下划线），值 = (候选标准名, 是否除以 1e8 换成亿)
# rev / rev_prev 不在这里定口径：统一走 bundle_io.revenue_for_ratios（cn → operating_revenue 优先）
PERIOD_INPUT_FIELDS = {
    "rev": (("operating_revenue", "total_revenue"), True), "cost": (("operating_cost",), True),
    "np": (("parent_net_profit",), True), "rev_prev": (("operating_revenue", "total_revenue"), True),
    "np_prev": (("parent_net_profit",), True), "ocf": (("operating_cash_flow",), True),
    "capex": ((CAPEX_FIELD,), True), "eps": (("basic_eps", "diluted_eps"), False),
    "shares": ((SHARES_FIELD,), True), "shares_wa": ((SHARES_WA_FIELD,), True),
    "tax_surcharge": (("tax_surcharge",), True),
    "sell_exp": (("sell_expense",), True), "admin_exp": (("admin_expense",), True),
    "sga": (("sga_expense",), True),
    "rd": (("rd_expense",), True), "int_exp": (("interest_expense",), True),
}
# 注：费用项缺了不再默认 0.0（缺值不得按 0 参与计算）。字段在本期有值 0.0 且带 source
# （公司确认无此科目）照常计入——_value 返回 0.0，与「缺字段」的 None 可区分。
# sga 与 sell_exp/admin_exp 二选一，怎么选见 calc_core_profit（不在这里判，取数只取本期值）。


def extract_period_inputs(bundle, period=None):
    """直接从数据包取本期（period，缺省 meta.data_through）与同比基期（prev_year，同序位键兼容）的核验标量。

    返回 {CLI 参数名: 值}：金额亿元（四舍五入到万元）、eps 元/股、shares 亿股；包里缺的项为 None。
    rev / eps 的候选字段按本期哪个有值选定一个，同比基期沿用同一字段（营收、EPS 两期必须同口径）。
    收入口径走 bundle_io.revenue_for_ratios：cn 优先 operating_revenue、hk/us 优先 total_revenue；
    实际用的字段放在返回值的 rev_field 里。
    额外返回 capex_basis："cash" / "accrual"（回退到计提口径时打印必须带标签）/ None；
    以及 shares（期末已发行 total_shares，亿股）、shares_wa（期间加权平均 weighted_avg_shares，亿股）、
    shares_basis："weighted_avg" / "period_end" / None —— 股数勾稽优先加权平均，缺失才回退期末口径，
    打印必须标明用的是哪一个（期末口径只用于市值/每股净资产，EPS 分母是加权平均）。
    shares_wa_derived：加权平均股数是否由其他字段推算（derived:true / note 标「推算」），派生值勾稽无效。
    """
    cur = period or bundle.get("meta", {}).get("data_through")
    cur_keys = _same_order_keys(cur)  # 精确键在前，同序位别名在后
    base_keys = _same_order_keys(prev_year(cur)) if cur else []

    def pick(field, keys, to_yi):
        for p in keys:
            v = _value(bundle, field, p)
            if v is not None:
                return round(v / 1e8, 4) if to_yi else v
        return None

    def first_key(field, keys):
        return next((p for p in keys if _value(bundle, field, p) is not None), None)

    def chosen(cands):
        return next((f for f in cands if any(_value(bundle, f, p) is not None for p in cur_keys)), cands[0])

    out = {}
    for key, (cands, to_yi) in PERIOD_INPUT_FIELDS.items():
        if key == "capex":
            # 现金口径优先，缺则回退计提口径；口径随值一起交给调用方打标签
            v, basis = _capex_with_basis(bundle, cur_keys)
            out["capex"] = round(v / 1e8, 4) if v is not None else None
            out["capex_basis"] = basis
        elif key == "rev":
            v, field = revenue_for_ratios(bundle, cur_keys)
            out["rev"] = round(v / 1e8, 4) if v is not None else None
            out["rev_field"] = field
        elif key == "rev_prev":
            out[key] = pick(out.get("rev_field") or chosen(cands), base_keys, to_yi)
        elif key == "np_prev":
            out[key] = pick(chosen(PERIOD_INPUT_FIELDS["np"][0]), base_keys, to_yi)
        else:
            out[key] = pick(chosen(cands), cur_keys, to_yi)
    # 勾稽分母口径：weighted_avg_shares 优先（EPS 就是按它算的），缺失才回退 total_shares（期末口径）
    out["shares_basis"] = ("weighted_avg" if out.get("shares_wa") is not None
                           else "period_end" if out.get("shares") is not None else None)
    wa_key = first_key(SHARES_WA_FIELD, cur_keys) if out["shares_basis"] == "weighted_avg" else None
    out["shares_wa_derived"] = bool(wa_key and _is_derived(bundle, SHARES_WA_FIELD, wa_key))
    return out


def _money_suffix(bundle):
    """金额单位后缀：人民币沿用「亿」（中文报告惯例）；非人民币量纲+币种连写（亿 USD / 亿 HKD）。"""
    ccy = str(((bundle or {}).get("meta") or {}).get("currency") or "CNY").upper()
    return " 亿" if ccy == "CNY" else f" 亿 {ccy}"


def _core_missing_hint(missing, market):
    """核心利润 N/A 时补一句「去哪取」，别让人对着一个 optional 字段干瞪眼。"""
    hints = []
    if "利息费用" in (missing or []) and (market or "cn") != "us":
        hints.append("利息费用取利润表「其中：利息费用」行；需求单标 degraded，缺它核心利润不可算")
    if "研发费用" in (missing or []):
        hints.append("研发费用须单列；若原文并入一般及行政开支，按港股口径留空即可（不阻断）")
    return ("；" + "；".join(hints)) if hints else ""


def calc_core_profit(vals, market=None):
    """核心利润（口径派生，契约 data-bundle.md「口径派生与缺省」）。

    核心利润 = 营业收入 − 营业成本 − 税金及附加 − 费用侧 − 研发费用 − 利息费用。

    费用侧二选一：包内有 `sga_expense`（美股合并 SG&A）就**只用它**，不得再加 sell/admin
    （两处装同一笔就是双扣）；没有 sga_expense 才用 sell_expense + admin_expense，缺任一项 → None。
    美股（market == "us"）报表里没有「税金及附加」「利息费用」科目（需求单 markets 限定），
    这两项不算缺项、公式里也不含；其余市场维持原样（缺则 N/A，不按 0）。

    vals 键：rev / cost / tax_surcharge / sell_exp / admin_exp / sga / rd / int_exp（单位须一致）。
    返回 dict：value（None = 算不出）、missing（中文标签清单）、formula（算式串）、warning（双扣提示）。
    """
    rev, cost = vals.get("rev"), vals.get("cost")
    spec = market_specs.get_market_spec(market_specs.normalize_market(market)) if market else None
    absent = set(spec["core_absent_keys"]) if spec else set()
    uses_sga = bool(spec["uses_sga"]) if spec else False
    sga = vals.get("sga")
    missing_keys, fee_terms, warning = [], [], None

    if sga is not None:
        if any(vals.get(k) is not None for k in FEE_SUM_KEYS):
            warning = ("数据包 sga_expense 与 sell_expense/admin_expense 同时有值——本次只用 sga_expense"
                       "（避免双扣），另一侧应删空；校验器对此判 ERROR")
        fee_terms = [("sga", sga)]
    elif uses_sga:
        # 美股只有合并 SG&A 一行：缺就按「合并 SG&A」报缺，不说「管理费用」（美股没有这个科目）
        if all(vals.get(k) is not None for k in FEE_SUM_KEYS):
            fee_terms = [(k, vals[k]) for k in FEE_SUM_KEYS]
        else:
            missing_keys.append("sga")
    else:
        for k in FEE_SUM_KEYS:
            if vals.get(k) is None:
                missing_keys.append(k)
            else:
                fee_terms.append((k, vals[k]))

    terms, notes = [], []
    if vals.get("tax_surcharge") is not None:
        terms.append(("tax_surcharge", vals["tax_surcharge"]))
    elif "tax_surcharge" not in absent:
        missing_keys.append("tax_surcharge")
    terms.extend(fee_terms)
    for k in ("rd", "int_exp"):
        if vals.get(k) is not None:
            terms.append((k, vals[k]))
        elif k not in absent:
            missing_keys.append(k)
    if vals.get("rd") is None and "rd" in absent:
        notes.append("研发未单列（已含于一般及行政开支），未重复扣减")

    order = {k: i for i, k in enumerate(CORE_EXPENSE_KEYS)}
    missing = [CORE_EXPENSE_LABELS[k] for k in sorted(dict.fromkeys(missing_keys), key=lambda k: order[k])]
    if missing or rev is None or cost is None:
        return {"value": None, "missing": missing, "formula": None, "warning": warning,
                "terms": terms, "notes": notes}
    value = rev - cost - sum(v for _, v in terms)
    formula = f"{rev}-{cost}" + "".join(_CORE_TERM_FMT[k].format(v) for k, v in terms)
    return {"value": value, "missing": [], "formula": formula, "warning": warning,
            "terms": terms, "notes": notes}


def _periods(bundle, fields):
    return sorted({p for f in fields for p in (bundle.get("fields", {}).get(f, {}).get("values") or {})
                   if parse_period(p)}, key=parse_period)


def calc_single_quarter(bundle):
    """从累计报告期倒算单季：Q1=Q1，Q2=H1−Q1，Q3=Q3−H1，Q4=FY−Q3（H2/Q4 键视同年末累计）。

    返回 {"YYYYQn": {total_revenue, revenue_field, operating_cost, parent_net_profit, operating_cash_flow,
    capital_expenditure, capex_basis, financing_cash_flow, free_cash_flow, fcf_basis, gross_margin,
    na_reasons}}；缺上期累计或字段缺失给 None，不崩。
    收入口径走 revenue_for_ratios（cn → operating_revenue 优先）：本期按市场选定字段后，倒差的累计基期
    只认同一字段（该期缺就整行给 None），不拿 total_revenue 与 operating_revenue 混算。
    CapEx 两期必须同口径做差：两期都有现金口径就用现金口径（capex_basis="cash"）；否则两期都有的
    计提口径（"accrual"，输出必须带「(计提口径)」）；两头口径凑不成对就给 None，严禁跨口径相减、
    也不许因单期各自贪心选口径而静默丢成 N/A。
    现金流三项（OCF / CapEx / financing_cash_flow）同走这一套累计差：本期累计有值但基期累计缺时，
    该科目单季给 None 并把成因写进 row["na_reasons"][字段]（「缺 6M 累计，无法倒算单季；需补半年报」），
    调用方据此打印，不许只写 N/A（美股 10-Q 只给 9M 累计的常态）。
    """
    out = {}
    market = str(((bundle or {}).get("meta") or {}).get("market") or "").strip().lower()
    all_fields = [f for cands in SQ_FIELDS for f in cands] + [CAPEX_ACCRUAL_FIELD]
    for period in _periods(bundle, all_fields):
        year, order = parse_period(period)
        row, notes = {}, {}
        for cands in SQ_FIELDS:
            if cands[0] == CAPEX_FIELD:
                v, basis = _capex_with_basis(bundle, [period])
                row[CAPEX_FIELD], row["capex_basis"] = v, basis
            elif cands[0] == "total_revenue":
                v, field = revenue_for_ratios(bundle, [period])
                row["total_revenue"], row["revenue_field"] = v, field
            else:
                row[cands[0]] = _first_value(bundle, cands, period)
        if order > 1:
            prev_keys = [period_key(year, n) for n in PERIOD_NAMES[order - 1]]
            base_note = sq_missing_base_note(order)      # 缺基期时的成因文案（Q1 永远不会走到这里）
            allow_accrual = not (market == "hk" and not market_specs.capex_allows_accrual("hk", period))
            for cands in SQ_FIELDS:
                if cands[0] == CAPEX_FIELD:
                    # 两期同口径才做差：现金口径两侧都有优先，否则两侧都用计提口径（港股 H1/FY 禁回退，都缺 → None）
                    cur_cash = _value(bundle, CAPEX_FIELD, period)
                    prev_cash = next((v for k in prev_keys if (v := _value(bundle, CAPEX_FIELD, k)) is not None), None)
                    cur_acc = _value(bundle, CAPEX_ACCRUAL_FIELD, period)
                    prev_acc = next((v for k in prev_keys
                                     if (v := _value(bundle, CAPEX_ACCRUAL_FIELD, k)) is not None), None)
                    if cur_cash is not None and prev_cash is not None:
                        row[CAPEX_FIELD], row["capex_basis"] = cur_cash - prev_cash, "cash"
                    elif allow_accrual and cur_acc is not None and prev_acc is not None:
                        row[CAPEX_FIELD], row["capex_basis"] = cur_acc - prev_acc, "accrual"
                    else:
                        row[CAPEX_FIELD], row["capex_basis"] = None, None
                        # 本期有可用口径 CapEx、基期无对应口径 → 成因透传（缺 6M/9M 的提示不能丢）
                        if (cur_cash is not None or (allow_accrual and cur_acc is not None)) and prev_cash is None and (not allow_accrual or prev_acc is None):
                            notes[CAPEX_FIELD] = base_note
                    continue
                if cands[0] == "total_revenue":
                    field = row.get("revenue_field")
                    prev_v = next((v for k in prev_keys if field and (v := _value(bundle, field, k)) is not None), None)
                else:
                    prev_v = next((v for k in prev_keys if (v := _first_value(bundle, cands, k)) is not None), None)
                cur_v = row[cands[0]]
                if cur_v is not None and prev_v is None:
                    notes[cands[0]] = base_note
                row[cands[0]] = None if (cur_v is None or prev_v is None) else cur_v - prev_v
        row["free_cash_flow"] = calc_fcf(row["operating_cash_flow"], row[CAPEX_FIELD])
        row["fcf_basis"] = row["capex_basis"] if row["free_cash_flow"] is not None else None
        if row["free_cash_flow"] is None:
            # FCF 缺的成因要能追到源头：OCF / CapEx 任一项因基期缺失而不可倒算 → 透传同一条文案，
            # 否则「FCF=N/A（缺字段）」会把「该补半年报」这个可执行动作藏起来。
            for field in ("operating_cash_flow", CAPEX_FIELD):
                if field in notes:
                    notes["free_cash_flow"] = notes[field]
                    break
        row["na_reasons"] = notes
        row["gross_margin"] = calc_gross_margin(row["total_revenue"], row["operating_cost"])
        out[period_key(year, f"Q{order}")] = row
    return out


def bundle_series_summary(bundle, n=3):
    """近 n 期关键时点科目（应收/存货/预收）+ 累计毛利率，及环比变化率（%）。

    预收是候选组：先 contract_liab（合同负债）、缺则 deferred_revenue（递延收入），
    每行把实际用的字段记在 row["summary_field"]（如 {"contract_liab": "deferred_revenue"}）；
    环比只在两期用同一字段时才算，避免 deferred_revenue 减 contract_liab 这种混口径。
    """
    group_fields = tuple(f for g in SUMMARY_GROUPS if g[0] != "gross_margin" for f in g)
    income_fields = ("total_revenue", "operating_revenue", "operating_cost")
    rows, prev = [], None
    for period in _periods(bundle, group_fields + income_fields):
        rev, _ = revenue_for_ratios(bundle, [period])
        row = {
            "period": canonical_period(period) or period,
            "gross_margin": calc_gross_margin(rev, _value(bundle, "operating_cost", period)),
            "summary_field": {},
        }
        for grp in SUMMARY_GROUPS:
            if grp[0] == "gross_margin":
                continue
            row[grp[0]], row["summary_field"][grp[0]] = _first_value_with_field(bundle, grp, period)
        chg, chg_na = {}, {}
        for field in SUMMARY_FIELDS:
            cur_v, prev_v = row[field], (prev or {}).get(field)
            same_field = (prev is not None and
                          prev.get("summary_field", {}).get(field) == row["summary_field"].get(field))
            if field == "gross_margin":
                same_field = True
            # 算不出来要分清是「没有值」还是「分母真是 0」——上期缺值说成「分母为0」是错因。
            reason = None
            if cur_v is None:
                reason = "本期无值"
            elif prev is None:
                reason = "无上期"
            elif prev_v is None:
                reason = "上期无值"
            elif not same_field:
                reason = "口径不同"
            elif prev_v == 0:
                reason = "分母为0"
            chg[field] = _pct(cur_v - prev_v, prev_v) if reason is None else None
            chg_na[field] = reason
        row["chg"] = chg
        row["chg_na"] = chg_na
        rows.append(row)
        prev = row
    return rows[-n:] if n else rows


def _show(label, expr, val, unit="%"):
    if val is None:
        print(f"{label}: {expr} = {NA_DIV}")
    else:
        print(f"{label}: {expr} = {val:.2f}{unit}")


def _seg_val(v, fmt, suffix=""):
    return f"{v:{fmt}}{suffix}" if v is not None else NA_DIV


def _chg_val(v, reason):
    """环比单元格：算得出就带符号百分比，算不出就写清原因（上期无值 ≠ 分母为 0）。"""
    if v is not None:
        return f"{v:+.2f}%"
    return f"N/A（{reason or '缺字段'}）"


def _sq_cell(row, field, num):
    """单季单元格：有值给数值；缺值且有成因（累计基期缺）→ `N/A（成因）`；缺值无成因 → 裸 `N/A`。

    成因文案由 calc_single_quarter 写在 row["na_reasons"]（如「缺 6M 累计，无法倒算单季；需补半年报」），
    这里只负责显示——不许把成因丢掉退回裸 N/A。
    """
    value = row.get(field)
    if value is not None:
        return num(value)
    note = (row.get("na_reasons") or {}).get(field)
    return f"N/A（{note}）" if note else "N/A"


def _print_segments(m, rev):
    total = m["total_inc"]
    print(f"\n-- 分部 YoY + 增量贡献率（总增量 {_seg_val(total, '+.1f', ' 亿')}）--")
    for s in m["segments"]:
        print(f"  {s['name']}: {s['prev']:,.1f} → {s['curr']:,.1f}  "
              f"YoY {_seg_val(s['yoy'], '+.1f', '%')}  "
              f"增量贡献 {_seg_val(s['contrib'], '+.0f', '%')}")

    print("  -- 分部加总核验 --")
    if m["sum_dev_pct"] is None:
        print(f"  本期分部之和 {m['sum_curr']:,.1f} vs 营收 = {NA_DIV}")
    else:
        print(f"  本期分部之和 {m['sum_curr']:,.1f} vs 营收 {rev:,.1f}，"
              f"差额 {m['sum_diff']:+.1f}（偏差 {m['sum_dev_pct']:+.2f}%）")
        if abs(m["sum_dev_pct"]) > 1:
            print("  提示：偏差 >1%，差额倒算其他/抵消项，回原文分部表核对")

    if m["star_name"] is None:
        print(f"  明星子项: {NA_MISS}")
    else:
        print(f"  明星子项: {m['star_name']}（增量 {m['star_inc']:+.1f} 亿，"
              f"贡献 {_seg_val(m['star_contrib_pct'], '+.0f', '%')}）")
    print(f"  剔除明星子项后剩余增速: {_seg_val(m['remaining_growth'], '+.2f', '%')}")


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


# ---------------------------------------------------------------- 质量穿透（比率桥 / 归属 / 资产端）

_BRIDGE_ITEMS = (
    ("gross_margin", "毛利率"),
    ("tax_surcharge_rate", "税附率"),
    ("opex_rate", "费用率"),
    ("rd_rate", "研发费用率"),
    ("int_exp_rate", "利息费用率"),
    ("core_profit_margin", "核心利润率"),
    ("parent_net_margin", "归母净利率"),
)


_BRIDGE_ABSENT_MAP = {
    "tax_surcharge_rate": "tax_surcharge",
    "rd_rate": "rd",
    "int_exp_rate": "int_exp",
}

_BRIDGE_SIGN_CHECK_FIELDS = (
    ("operating_cost", "成本"),
    ("tax_surcharge", "税附"),
    ("sell_expense", "销售"),
    ("admin_expense", "管理"),
    ("sga_expense", "SG&A"),
    ("rd_expense", "研发"),
    ("interest_expense", "利息"),
)


def calc_margin_bridge(bundle, period=None):
    """毛利率→净利率比率桥（目标期 vs 上年同期，全缺失项为 None 不按 0 计）。"""
    meta = (bundle or {}).get("meta") or {}
    market = market_specs.normalize_market(meta.get("market"))
    spec = market_specs.get_market_spec(market)
    absent = set(spec["core_absent_keys"])
    cur = period or meta.get("data_through")
    cur_canon = (canonical_period(cur) or cur) if cur else None
    prev = prev_year(cur_canon) if cur_canon else None
    prev_canon = (canonical_period(prev) or prev) if prev else None
    cur_keys = _same_order_keys(cur_canon) if cur_canon else []
    prev_keys = _same_order_keys(prev_canon) if prev_canon else []

    rev_cur, rev_field = revenue_for_ratios(bundle, cur_keys) if cur_keys else (None, None)
    if prev_keys and rev_field:
        rev_prev = _first_known_cell(bundle, (rev_field,), prev_keys)[0]
    elif prev_keys:
        rev_prev, _ = revenue_for_ratios(bundle, prev_keys)
    else:
        rev_prev = None

    money = _money_suffix(bundle)
    warnings = []

    def _rates_for(label_period, keys, rev_val):
        if not keys or rev_val is None or rev_val == 0:
            return {k: None for k, _ in _BRIDGE_ITEMS}, None
        cost = _first_known_cell(bundle, ("operating_cost",), keys)[0]
        tax = _first_known_cell(bundle, ("tax_surcharge",), keys)[0]
        sell = _first_known_cell(bundle, ("sell_expense",), keys)[0]
        admin = _first_known_cell(bundle, ("admin_expense",), keys)[0]
        sga = _first_known_cell(bundle, ("sga_expense",), keys)[0]
        rd = _first_known_cell(bundle, ("rd_expense",), keys)[0]
        int_exp = _first_known_cell(bundle, ("interest_expense",), keys)[0]
        parent_np = _first_known_cell(bundle, ("parent_net_profit",), keys)[0]

        val_map = {
            "operating_cost": cost,
            "tax_surcharge": tax,
            "sell_expense": sell,
            "admin_expense": admin,
            "sga_expense": sga,
            "rd_expense": rd,
            "interest_expense": int_exp,
        }
        neg_hits = [
            f"{fname}({flabel})={val_map[fname] / 1e8:.2f}{money}"
            for fname, flabel in _BRIDGE_SIGN_CHECK_FIELDS
            if val_map[fname] is not None and val_map[fname] < 0
        ]
        if neg_hits:
            warnings.append(
                f"{label_period or keys[0]} 存在负成本/费用项 [{', '.join(neg_hits)}]，"
                "请核对数据源正负号口径（支出按负列示或净利息收入）；比率桥按原值计算"
            )

        opex_rate = None
        opex_basis = None
        if sga is not None:
            opex_rate = _pct(sga, rev_val)
            opex_basis = "sga"
        elif sell is not None and admin is not None:
            opex_rate = _pct(sell + admin, rev_val)
            opex_basis = "sell+admin"

        core_info = calc_core_profit(
            {
                "rev": rev_val,
                "cost": cost,
                "tax_surcharge": tax,
                "sell_exp": sell,
                "admin_exp": admin,
                "sga": sga,
                "rd": rd,
                "int_exp": int_exp,
            },
            market,
        )
        if core_info.get("warning"):
            warnings.append(f"{label_period or keys[0]}: {core_info['warning']}")
        core_margin = _pct(core_info["value"], rev_val) if core_info["value"] is not None else None
        rates = {
            "gross_margin": calc_gross_margin(rev_val, cost),
            "tax_surcharge_rate": None if "tax_surcharge" in absent else _pct(tax, rev_val),
            "opex_rate": opex_rate,
            "rd_rate": _pct(rd, rev_val),
            "int_exp_rate": None if "int_exp" in absent else _pct(int_exp, rev_val),
            "core_profit_margin": core_margin,
            "parent_net_margin": _pct(parent_np, rev_val),
        }
        return rates, opex_basis

    cur_rates, cur_opex_basis = _rates_for(cur_canon, cur_keys, rev_cur)
    prev_rates, prev_opex_basis = _rates_for(prev_canon, prev_keys, rev_prev)
    items = []
    for key, label in _BRIDGE_ITEMS:
        absent_key = _BRIDGE_ABSENT_MAP.get(key)
        c_val = cur_rates.get(key)
        p_val = prev_rates.get(key)
        if absent_key in ("tax_surcharge", "int_exp") and absent_key in absent:
            exempt = True
            exempt_reason = "该市场无此科目，不报缺"
        elif absent_key == "rd" and "rd" in absent and c_val is None and p_val is None:
            exempt = True
            exempt_reason = "研发未单列（已含于一般及行政开支），不报缺"
        else:
            exempt = False
            exempt_reason = None
        if key == "opex_rate" and cur_opex_basis and prev_opex_basis and cur_opex_basis != prev_opex_basis:
            delta_pp = None
        elif c_val is not None and p_val is not None:
            delta_pp = c_val - p_val
        else:
            delta_pp = None
        items.append({
            "key": key,
            "label": label,
            "curr": c_val,
            "prev": p_val,
            "delta_pp": delta_pp,
            "exempt": exempt,
            "exempt_reason": exempt_reason,
        })
    return {
        "period": cur_canon,
        "prev_period": prev_canon,
        "market": market,
        "rev_field": rev_field,
        "opex_basis": cur_opex_basis,
        "items": items,
        "warnings": warnings,
    }


def calc_attribution_check(bundle, period=None):
    """归属切割三行核对（归母 + 少数 vs 净利）及少数损益/权益占比背离预警。"""
    meta = (bundle or {}).get("meta") or {}
    cur = period or meta.get("data_through")
    cur_canon = (canonical_period(cur) or cur) if cur else None
    keys = _same_order_keys(cur_canon) if cur_canon else []

    net = _first_known_cell(bundle, ("net_profit",), keys)[0] if keys else None
    parent = _first_known_cell(bundle, ("parent_net_profit",), keys)[0] if keys else None
    mi_inc = _first_known_cell(bundle, ("minority_interest_income",), keys)[0] if keys else None
    tot_eq = _first_known_cell(bundle, ("total_equity",), keys)[0] if keys else None
    mi_eq = _first_known_cell(bundle, ("minority_interest_equity",), keys)[0] if keys else None

    sum_diff_pct = (
        _pct((parent + mi_inc) - net, abs(net))
        if net is not None and net != 0 and parent is not None and mi_inc is not None
        else None
    )
    mi_income_ratio = (
        _pct(mi_inc, net)
        if net is not None and net > 0 and mi_inc is not None
        else None
    )
    mi_equity_ratio = (
        _pct(mi_eq, tot_eq)
        if tot_eq is not None and tot_eq > 0 and mi_eq is not None
        else None
    )
    ratio_gap_pp = (
        mi_income_ratio - mi_equity_ratio
        if mi_income_ratio is not None and mi_equity_ratio is not None
        else None
    )
    warning = (
        "少数损益占比与少数权益占比背离超10pct，提示核查明股实债/体外藏亏嫌疑（可联动 risk-scan R065）"
        if ratio_gap_pp is not None and abs(ratio_gap_pp) > 10.0
        else None
    )
    return {
        "period": cur_canon,
        "net_profit": net,
        "parent_net_profit": parent,
        "minority_interest_income": mi_inc,
        "total_equity": tot_eq,
        "minority_interest_equity": mi_eq,
        "sum_diff_pct": sum_diff_pct,
        "mi_income_ratio": mi_income_ratio,
        "mi_equity_ratio": mi_equity_ratio,
        "ratio_gap_pp": ratio_gap_pp,
        "warning": warning,
    }


def calc_capex_asset_check(bundle, n=3):
    """资产端固定资产/在建工程近 n 期绝对值（亿元）、环比变化与疑似转固信号。"""
    E = 1e8
    rows, prev = [], None
    for period in _periods(bundle, ("fixed_assets", "construction_in_progress")):
        fa_raw = _value(bundle, "fixed_assets", period)
        cip_raw = _value(bundle, "construction_in_progress", period)
        chg, chg_na = {}, {}
        for field, cur_v in (("fixed_assets", fa_raw), ("construction_in_progress", cip_raw)):
            prev_v = prev["_raw"][field] if prev is not None else None
            if cur_v is None:
                reason = "本期无值"
            elif prev is None:
                reason = "无上期"
            elif prev_v is None:
                reason = "上期无值"
            elif prev_v == 0:
                reason = "分母为0"
            else:
                reason = None
            chg[field] = _pct(cur_v - prev_v, prev_v) if reason is None else None
            chg_na[field] = reason
        fa_chg = chg["fixed_assets"]
        cip_chg = chg["construction_in_progress"]
        transfer_signal = (
            cip_chg is not None and fa_chg is not None and cip_chg < 0 and fa_chg > 0
        )
        row = {
            "period": canonical_period(period) or period,
            "fixed_assets": round(fa_raw / E, 4) if fa_raw is not None else None,
            "construction_in_progress": round(cip_raw / E, 4) if cip_raw is not None else None,
            "chg": chg,
            "chg_na": chg_na,
            "transfer_signal": transfer_signal,
            "signal_note": "在建工程环比下降且固定资产环比上升，疑似转固信号，前瞻折旧成本压力" if transfer_signal else None,
            "_raw": {"fixed_assets": fa_raw, "construction_in_progress": cip_raw},
        }
        rows.append(row)
        prev = row
    out = rows[-n:] if n else rows
    return [{k: v for k, v in r.items() if k != "_raw"} for r in out]


def _print_quality_checks(bundle, period):
    """打印质量穿透段（比率桥 / 归属切割 / 资产端转固监测）。"""
    print("\n== 质量穿透（比率桥 / 归属 / 资产端） ==")
    bridge = calc_margin_bridge(bundle, period)
    p_cur = bridge.get("period") or "（未指定）"
    p_prev = bridge.get("prev_period") or "N/A"
    print(f"-- 毛利率→净利率比率桥（{p_cur} vs {p_prev}） --")
    items = bridge.get("items") or []
    if all(it["curr"] is None for it in items):
        print(f"  {NA_MISS}")
    else:
        for it in items:
            if it["exempt"]:
                reason = it.get("exempt_reason") or "该市场无此科目，不报缺"
                print(f"  {it['label']}: N/A（{reason}）")
                continue
            cur_s = f"{it['curr']:.2f}%" if it["curr"] is not None else "N/A"
            prev_s = f"{it['prev']:.2f}%" if it["prev"] is not None else "N/A"
            delta_s = f"（{it['delta_pp']:+.2f}pp）" if it["delta_pp"] is not None else ""
            print(f"  {it['label']}: 本期 {cur_s} vs 上年同期 {prev_s}{delta_s}")
        for w in bridge.get("warnings") or []:
            print(f"  提示：{w}")

    attr = calc_attribution_check(bundle, period)
    print(f"-- 归属切割核验（{attr.get('period') or p_cur}） --")
    if all(attr.get(k) is None for k in ("sum_diff_pct", "mi_income_ratio", "mi_equity_ratio")):
        print(f"  {NA_MISS}")
    else:
        diff_s = f"{attr['sum_diff_pct']:+.4f}%" if attr["sum_diff_pct"] is not None else "N/A"
        mi_inc_s = f"{attr['mi_income_ratio']:.2f}%" if attr["mi_income_ratio"] is not None else "N/A"
        mi_eq_s = f"{attr['mi_equity_ratio']:.2f}%" if attr["mi_equity_ratio"] is not None else "N/A"
        gap_s = f"{attr['ratio_gap_pp']:+.2f}pp" if attr["ratio_gap_pp"] is not None else "N/A"
        print(f"  归属切割差={diff_s}  少数损益占比={mi_inc_s}  少数权益占比={mi_eq_s}  占比差={gap_s}")
        if attr.get("warning"):
            print(f"  提示：{attr['warning']}")

    assets = calc_capex_asset_check(bundle, n=3)
    print("-- 资产端转固监测（近 3 期） --")
    if not assets:
        print(f"  {NA_MISS}")
    else:
        money = _money_suffix(bundle)
        fmt = lambda v: f"{v:,.2f}{money}" if v is not None else "N/A"
        for r in assets:
            fa_chg = _chg_val(r["chg"]["fixed_assets"], r["chg_na"]["fixed_assets"])
            cip_chg = _chg_val(r["chg"]["construction_in_progress"], r["chg_na"]["construction_in_progress"])
            sig = f"  [转固信号：{r['signal_note']}]" if r["transfer_signal"] else ""
            print(f"  {r['period']}: 固定资产={fmt(r['fixed_assets'])}(环比 {fa_chg}) "
                  f"在建工程={fmt(r['construction_in_progress'])}(环比 {cip_chg}){sig}")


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


def _identity_result_rows_unusable(reason):
    """五条恒等式统一给 SKIP（连单位都换算不了时用，五条都判不了）。"""
    return [{"no": n, "eq": IDENTITY_EQ[n], "status": "SKIP", "left": None, "right": None,
             "diff": None, "tol": None, "reason": reason} for n in sorted(IDENTITY_EQ)]


def _money_tol(right):
    """金额类容差：max(0.5%, 1 百万本位币)。"""
    return max(abs(right) * IDENTITY_TOL_REL, IDENTITY_TOL_ABS)


def _first_known_cell(bundle, fields_, keys):
    """按字段顺序、期间顺序取第一个非 None 值 → (值, 字段名, 期间键)；全缺 → (None, None, None)。"""
    for field in fields_:
        for key in keys:
            value = _value(bundle, field, key)
            if value is not None:
                return value, field, key
    return None, None, None


def _segment_revenue_sum(doc, period, currency):
    """该期 `segments` 收入合计（本位币基本单位）→ (合计, 用了几行)；无数据 → (None, 0)。

    `is_sub: true` 的子项不计入（会重复计数）；单位取不到的行走不到就跳过，不按 0 计。
    """
    segments = doc.get("segments") if isinstance(doc, dict) else None
    if not isinstance(segments, dict) or not isinstance(currency, str) or not currency:
        return None, 0
    key = resolve_period(segments, period or "")
    if key is None:
        return None, 0
    total, used = 0.0, 0
    for row in segments.get(key) or []:
        if not isinstance(row, dict) or row.get("is_sub"):
            continue
        rev = row.get("revenue") if isinstance(row.get("revenue"), dict) else {}
        value = rev.get("v")
        if value is None:
            continue
        try:
            factor = scale_factor(rev.get("unit") or "", currency)
        except (ValueError, TypeError):
            continue
        total += value * factor
        used += 1
    return (total, used) if used else (None, 0)


def check_identities(doc, bundle, period):
    """五条会计恒等式硬校验（只判 `period` 这一期）。返回按编号升序的结果清单。

    每条：`{no, eq, status(PASS/FAIL/SKIP), left, right, diff, tol, reason}`。
    判据（细则见 references/rules-numeric.md §14）：
    - 容差：金额类 max(0.5%, 1 百万本位币)；股数类 1%；分部加总 3%（比例都对右值取）；
    - 缺输入 → SKIP（不算失败，但必须打印原因）；派生值（`derived:true` / note 标「推算」）不能自证 → SKIP；
    - 期间取值与核验段同一套（`_same_order_keys`），单位一律换算成本位币基本单位（元 / 股）。
    - 恒等式 ⑤ 的右值是**包内独立披露的 FCF**（`free_cash_flow`，standard-fields 里没有该字段）：
      包内没有 → 缺任一项 → SKIP，绝不拿「ocf−|capex| 现算的同一个值」自证。
    """
    meta = ((bundle or {}).get("meta") or {})
    currency = meta.get("currency")
    if not isinstance(currency, str) or not currency:
        return _identity_result_rows_unusable("meta.currency 缺失（无法换算单位）")
    keys = _same_order_keys(period) if period else []
    rows = []

    def add(no, status, left=None, right=None, tol=None, reason=None):
        diff = None if left is None or right is None else left - right
        rows.append({"no": no, "eq": IDENTITY_EQ[no], "status": status, "left": left, "right": right,
                     "diff": diff, "tol": tol, "reason": reason})

    def judge(no, left, right, tol):
        add(no, "PASS" if abs(left - right) <= tol else "FAIL", left, right, tol)

    # ① 毛利勾稽：revenue − cost ≈ gross_profit（只在披露了 gross_profit 时才判）
    rev, _rev_field = revenue_for_ratios(bundle, keys)
    cost, _cost_f, _cost_k = _first_known_cell(bundle, ("operating_cost",), keys)
    gross, gross_f, gross_k = _first_known_cell(bundle, ("gross_profit",), keys)
    if gross is None:
        add(1, "SKIP", reason="无 gross_profit 披露值（毛利勾稽无对账基准）")
    elif _is_derived(bundle, gross_f, gross_k):
        add(1, "SKIP", reason="gross_profit 由其他字段推算（自证无效）")
    elif rev is None or cost is None:
        add(1, "SKIP", reason="缺 revenue 或 operating_cost")
    else:
        assert rev is not None and cost is not None
        judge(1, rev - cost, gross, _money_tol(gross))

    # ② 归属切割：net_profit = parent_net_profit + minority_interest_income
    net, net_f, net_k = _first_known_cell(bundle, ("net_profit",), keys)
    parent, par_f, par_k = _first_known_cell(bundle, ("parent_net_profit",), keys)
    minority, mi_f, mi_k = _first_known_cell(bundle, ("minority_interest_income",), keys)
    missing = [name for name, value in (("net_profit", net), ("parent_net_profit", parent),
                                        ("minority_interest_income", minority)) if value is None]
    if missing:
        add(2, "SKIP", reason=f"缺 {'、'.join(missing)}")
    elif any(_is_derived(bundle, f, k) for f, k in ((net_f, net_k), (par_f, par_k), (mi_f, mi_k))):
        add(2, "SKIP", reason="净利/归母/少数股东损益含推算值（自证无效）")
    else:
        assert parent is not None and minority is not None and net is not None
        judge(2, parent + minority, net, _money_tol(net))

    # ③ 股数勾稽：parent_net_profit ÷ basic_eps ≈ weighted_avg_shares（容差 1%）
    eps, eps_f, eps_k = _first_known_cell(bundle, ("basic_eps",), keys)
    wa, wa_f, wa_k = _first_known_cell(bundle, (SHARES_WA_FIELD,), keys)
    if parent is None:
        add(3, "SKIP", reason="缺 parent_net_profit")
    elif eps is None:
        add(3, "SKIP", reason="缺 basic_eps")
    elif wa is None:
        add(3, "SKIP", reason="缺 weighted_avg_shares")
    elif _is_derived(bundle, wa_f, wa_k) or _is_derived(bundle, eps_f, eps_k):
        add(3, "SKIP", reason="加权平均股数由 EPS 反推（自证无效）")
    elif eps == 0:
        add(3, "SKIP", reason="basic_eps 为 0（分母为 0）")
    else:
        assert parent is not None and eps is not None and wa is not None
        judge(3, parent / eps, wa, abs(wa) * IDENTITY_SHARES_TOL_REL)

    # ④ 分部加总：Σ segment.revenue ≈ total_revenue（容差 3%）
    seg_sum, _seg_n = _segment_revenue_sum(doc, period, currency)
    total_rev, _tr_f, _tr_k = _first_known_cell(bundle, ("total_revenue",), keys)
    if seg_sum is None:
        add(4, "SKIP", reason="无 segments（该期没有分部数据）")
    elif total_rev is None:
        add(4, "SKIP", reason="缺 total_revenue")
    else:
        assert seg_sum is not None and total_rev is not None
        judge(4, seg_sum, total_rev, abs(total_rev) * IDENTITY_SEGMENT_TOL_REL)

    # ⑤ FCF：fcf = operating_cash_flow − |capital_expenditure|（现金口径；计提口径不得顶替）
    ocf, _ocf_f, _ocf_k = _first_known_cell(bundle, ("operating_cash_flow",), keys)
    capex, capex_f, capex_k = _first_known_cell(bundle, (CAPEX_FIELD,), keys)
    fcf, fcf_f, fcf_k = _first_known_cell(bundle, (FCF_FIELD,), keys)
    if ocf is None:
        add(5, "SKIP", reason="缺 operating_cash_flow")
    elif capex is None:
        add(5, "SKIP", reason="缺 capital_expenditure（现金口径；不拿计提口径顶替）")
    elif _is_derived(bundle, capex_f, capex_k):
        add(5, "SKIP", reason="capital_expenditure 由其他字段推算（自证无效）")
    elif fcf is None:
        add(5, "SKIP", reason="包内无 free_cash_flow 独立披露值（缺任一项）")
    elif _is_derived(bundle, fcf_f, fcf_k):
        add(5, "SKIP", reason="free_cash_flow 由其他字段推算（自证无效）")
    else:
        assert ocf is not None and capex is not None and fcf is not None
        judge(5, ocf - abs(capex), fcf, _money_tol(fcf))
    return rows


def _identity_num(value):
    return "None" if value is None else f"{value:.2f}"


def identity_line(row):
    """单条恒等式输出行：SKIP 只打原因；PASS/FAIL 打 `左值/右值/差/容差`（FAIL 格式由任务书固定）。"""
    if row["status"] == "SKIP":
        return f"SKIP {row['no']} {row['reason']}"
    return (f"{row['status']} {row['no']} {row['eq']} 左值={_identity_num(row['left'])} "
            f"右值={_identity_num(row['right'])} 差={_identity_num(row['diff'])} "
            f"容差={_identity_num(row['tol'])}")


def print_identities(rows, period):
    """恒等式段：追加在全部既有输出之后（不改动前面任何一行打印）。"""
    print("\n== 会计恒等式（硬闸） ==")
    print(f"期间 {period or '（未指定）'}；单位=本位币基本单位（金额 元 / 股数 股）；"
          f"容差 金额 max(0.5%, 1,000,000) / 股数 1% / 分部 3%")
    for row in rows:
        print(identity_line(row))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("json", nargs="?", default=None, help="数据包 bundle.json（可选，传了输出序列/单季倒算）")
    ap.add_argument("--period", default=None, help="本期期间键（如 2026Q3）：从 bundle.json 直接取本期与同比基期标量，缺省用 meta.data_through")
    ap.add_argument("--rev", type=float, help="本期营收(亿)")
    ap.add_argument("--cost", type=float, help="本期营业成本(亿)")
    ap.add_argument("--np", type=float, help="本期归母(亿)")
    ap.add_argument("--rev-prev", type=float, default=None)
    ap.add_argument("--np-prev", type=float, default=None)
    ap.add_argument("--ocf", type=float, default=None)
    ap.add_argument("--capex", type=float, default=None)
    ap.add_argument("--eps", type=float, default=None)
    ap.add_argument("--shares", type=float, default=None, help="期末总股本(亿股)")
    ap.add_argument("--seg", default=None, help='分部 "名称:上期,本期;名称:上期,本期"（两期绝对值）')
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
    a = ap.parse_args()
    if a.no_strict:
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
        if undisclosed:
            print(f"港股季报未披露项（{raw_period}）：{'、'.join(undisclosed)}")
            if SHARES_FIELD in undisclosed:
                print(f"降级提示：{raw_period}（港股季报）缺期末 total_shares（期末已发行股本）——"
                      "市值/每股净资产/PB 不可算（不按 0 计）；股数勾稽走 weighted_avg_shares 加权平均口径")
        bundle = raw_to_bundle(doc)          # 只换形状；以下所有公式函数与 bundle 路径完全同一份
        if a.seg is None:
            a.seg = raw_segments_arg(doc, raw_period)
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
                print(identity_line(r))
            print(f"恒等式失败 {len(failed)} 条（期间 {identity_period}）→ 不出报告，exit 1", file=sys.stderr)
            sys.exit(1)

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
    if a.seg and a.rev is not None and a.rev_prev is not None:
        _print_segments(calc_segment_metrics(a.seg, a.rev, a.rev_prev), a.rev)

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

    if bundle:
        _print_bundle(bundle, show_financing=a.show_financing)
        _print_quality_checks(bundle, identity_period)

    if identities and not a.no_strict:
        print_identities(identities, identity_period)


if __name__ == "__main__":
    main()
