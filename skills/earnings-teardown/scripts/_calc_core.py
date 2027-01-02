#!/usr/bin/env python3
"""财报拆解固化计算基础原语（纯标准库，Python 3.10 兼容；供 calc_verify 与内部子模块共用）。"""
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
    market = market_specs.normalize_market((bundle.get("meta") or {}).get("market"))
    if market == "hk" and out.get("int_exp") is None:
        fin_val = pick("finance_expense", cur_keys, True)
        if fin_val is not None:
            if fin_val < 0:
                out["int_exp"] = -fin_val
                out["int_exp_basis"] = "finance_expense"
            else:
                out["int_exp"] = 0.0
                out["int_exp_basis"] = "finance_net_income"
        else:
            out["int_exp_basis"] = None
    else:
        out["int_exp_basis"] = "interest_expense" if out.get("int_exp") is not None else None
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


def _first_known_cell(bundle, fields_, keys):
    """按字段顺序、期间顺序取第一个非 None 值 → (值, 字段名, 期间键)；全缺 → (None, None, None)。"""
    for field in fields_:
        for key in keys:
            value = _value(bundle, field, key)
            if value is not None:
                return value, field, key
    return None, None, None

