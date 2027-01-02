"""Table-driven L1 original filing extractor for full three-statement financials (CN & HK)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Optional, Sequence

from builders._shared import load_standard_fields
from builders.field_mapper import (
    CUMULATIVE_BY_STATEMENT,
    PER_SHARE_FIELDS,
    POSITIVE_NORMALIZED_FIELDS,
    SHARES_FIELDS,
)
from builders.l1_cache import L1ParseCache
from core.symbols import canonical_symbol, market_code
from storage.ir_materials import IrMaterialsStore

PARSER_VERSION = "2.17"

_LEADING_EN_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9\s,&/\-()'’]*?\s+(?=[\u4e00-\u9fff])")
_CN_DIGIT_TRANS = str.maketrans("零〇○一二三四五六七八九", "000123456789")
_HK_CF_DIR = (
    r"(?:所得|產生|所用|耗用|所使用"
    r"|[（(]?(?:所得|產生|所用|耗用|所?使用)[）)]?"
    r"(?:[/╱／][（(]?(?:所得|產生|所用|耗用|所?使用)[）)]?)?)"
)

# Numeric token pattern: optional parens or minus, digits with optional commas and decimals
_NUM_RE = re.compile(r"\(\s*\d[\d,]*(?:\.\d+)?\s*\)|-?\d[\d,]*(?:\.\d+)?")
_NUM_OR_DASH_RE = re.compile(
    r"\(\s*\d[\d,]*(?:\.\d+)?\s*\)|-?\d[\d,]*(?:\.\d+)?|(?<!\S)[–—\-－](?!\S)"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_NOTE_REF_RE = re.compile(r"[（(]?\s*附[註注]\s*\d{0,3}(?:\([a-z0-9]+\))*\s*[）)]?", re.IGNORECASE)
_CN_SEC_NOTE_REF_RE = re.compile(
    r"(?:(?:[一二三四五六七八九十百]+[、.．]?[（(]\d{1,3}[）)]|[（(][一二三四五六七八九十百]+[）)]\s*\d{1,3})(?:[（(][a-z0-9]{1,4}[）)])*[\s,，、;；]*)+",
    re.IGNORECASE,
)
_SUB_NOTE_RE = re.compile(r"(?:\([a-z]{1,3}\)|\([ivx]{1,4}\))+", re.IGNORECASE)
_CN_HINT_PAREN_RE = re.compile(
    r"[（(][^）)\n]{0,24}(?:填列|股东权益|所有者权益|亏损|损失|减少)[^）)\n]{0,12}[）)]"
)
_ALLOWANCE_PAREN_RE = re.compile(
    r"[（(][^）)\n]{0,96}(?:信貸虧損|信用損失|撥備|备抵|allowance|net\s+of)[^）)\n]{0,48}[）)]",
    re.IGNORECASE,
)
_PROSE_UNIT_SUFFIX_RE = re.compile(r"^\s*[亿億万萬%％倍年月日个個家项項]")
_MAX_VALUE_GAP = 16
_YEAR_LIKE_RE = re.compile(r"^(?:19|20)\d{2}$")

# Unit multiplier -> raw currency units (before converting to {currency}_mn)
# Single scanner for every unit marker we understand. One match => one scale, so the
# document's dominant unit can be counted without the patterns shadowing each other
# (「单位：千元」 would otherwise also satisfy the looser 「单位：元」 rule).
_UNIT_ANY_RE = re.compile(
    r"(?:单位|單位)\s*(?:[：:]|为|為)\s*[^\n]{0,20}?(亿元|億元|百万元|百萬元|万元|萬元|千元|元)"
    r"|以\s*(?:人民幣|人民币|港幣|港币|港元|美元|RMB|HK\$|US\$)?\s*(億元|亿元|百萬元|百万元|萬元|万元|千元)\s*列[示報报]"
    r"|(人民幣百萬元|人民币百万元|人民幣千元|人民币千元"
    r"|港幣百萬元|港元百萬元|港幣千元|港元千元"
    r"|美元百萬元|美元百万元|美元千元"
    r"|(?:\bin\s+|(?:RMB|HK\$|HKD|US\$|USD)\s*(?:in\s+)?)(?:millions?|thousands?))"
    r"|(?:人民幣|人民币|港幣|港币|港元|美元|RMB|HK\$|HKD|US\$|USD)\s*[（(]\s*(?:in\s+)?(百萬元|百万元|千元|millions?|thousands?)\s*[）)]"
    r"|[（(]\s*in\s+(millions?|thousands?)(?:\s*,|\s*[）)])"
    r"|(?:(?:19|20)\d{2}|止(?:[三六九]個?月|年度|季度)|附[註注]|未經審核|經審核)\s*(百萬元|百万元|千元)(?=$|\s|[）)\|])"
    r"|(?m:^\s*(?:[（(]\s*)?(百萬元|百万元|千元)(?:\s*[）)])?(?:\s+(?:[（(]\s*)?(?:百萬元|百万元|千元)(?:\s*[）)])?)*\s*$)",
    re.IGNORECASE,
)
_UNIT_WORD_SCALE: dict[str, float] = {
    "亿元": 1e8,
    "億元": 1e8,
    "百万元": 1e6,
    "百萬元": 1e6,
    "万元": 1e4,
    "萬元": 1e4,
    "千元": 1e3,
    "元": 1.0,
}
_UNIT_CONTEXT_SCALE: dict[str, float] = {
    "人民幣百萬元": 1e6,
    "人民币百万元": 1e6,
    "rmb million": 1e6,
    "人民幣千元": 1e3,
    "人民币千元": 1e3,
    "rmb thousand": 1e3,
    "港幣百萬元": 1e6,
    "港元百萬元": 1e6,
    "hk$ million": 1e6,
    "港幣千元": 1e3,
    "港元千元": 1e3,
    "hk$ thousand": 1e3,
    "美元百萬元": 1e6,
    "美元百万元": 1e6,
    "us$ million": 1e6,
    "美元千元": 1e3,
    "us$ thousand": 1e3,
}

# Currency detection in unit declarations (statement headers / currency clauses)
_CCY_DECLARATION_RE = re.compile(
    r"(?:币种|幣種)\s*[：:]\s*(人民币|人民幣|RMB|港元|港币|港幣|HK\$|美元|US\$)"
    r"|(?:单位|單位)\s*[：:]\s*[^\n]{0,24}?(人民币|人民幣|RMB|港元|港币|港幣|HK\$|美元|US\$)"
    r"|(人民幣|人民币|RMB)[（(\s]*(?:in\s+)?(?:百萬元|百万元|千元|萬元|万元|億元|亿元|millions?|thousands?)"
    r"|(港幣|港币|港元|HK\$)[（(\s]*(?:in\s+)?(?:百萬元|百万元|千元|萬元|万元|億元|亿元|millions?|thousands?)"
    r"|(美元|US\$)[（(\s]*(?:in\s+)?(?:百萬元|百万元|千元|萬元|万元|億元|亿元|millions?|thousands?)"
    r"|以\s*(人民幣|人民币|RMB|港元|港幣|港币|美元)\s*(?:列[示報报]|為單位|为单位|呈列)",
    re.IGNORECASE,
)
_CCY_BROAD_RE = re.compile(
    r"(人民幣|人民币|\bRMB\b)|(港幣|港币|港元|HK\$)|(美元|US\$)",
    re.IGNORECASE,
)


def _normalize_ccy_token(tok: str) -> Optional[str]:
    low = tok.strip().lower()
    if low in ("人民币", "人民幣", "rmb"):
        return "CNY"
    if low in ("港币", "港幣", "港元", "hk$"):
        return "HKD"
    if low in ("美元", "us$"):
        return "USD"
    return None


def detect_filing_currency(text: str) -> Optional[str]:
    """Detect dominant reporting currency from unit/currency declarations in a filing.

    Counts currency occurrences in statement unit declarations first (e.g.
    「单位：元 币种：人民币」, 「人民幣百萬元」, 「HK$ million」, 「美元千元」);
    falls back to broad currency token frequency only when no unit declaration exists.
    """
    if not text:
        return None

    counts: dict[str, int] = {}
    for m in _CCY_DECLARATION_RE.finditer(text):
        for grp in m.groups():
            if grp:
                ccy = _normalize_ccy_token(grp)
                if ccy:
                    counts[ccy] = counts.get(ccy, 0) + 1
                break

    if not counts:
        for m in _CCY_BROAD_RE.finditer(text):
            for grp in m.groups():
                if grp:
                    ccy = _normalize_ccy_token(grp)
                    if ccy:
                        counts[ccy] = counts.get(ccy, 0) + 1
                    break

    if not counts:
        return None
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _scale_of_unit_match(m: "re.Match[str]") -> Optional[float]:
    for grp in m.groups():
        if not grp:
            continue
        token = grp.strip()
        if token in _UNIT_WORD_SCALE:
            return _UNIT_WORD_SCALE[token]
        ctx = re.sub(r"\s+", " ", token.lower())
        if ctx in _UNIT_CONTEXT_SCALE:
            return _UNIT_CONTEXT_SCALE[ctx]
        if ctx.endswith(("millions", "million")):
            return 1e6
        if ctx.endswith(("thousands", "thousand")):
            return 1e3
    return None


@dataclass(frozen=True)
class ExtractionHit:
    value_mn: float
    source: dict[str, Any]
    note: Optional[str] = None
    is_single_quarter: bool = False


# ---------------------------------------------------------------------------
# CN (A-share Simplified Chinese) full three-statement extraction rules
# ---------------------------------------------------------------------------
# Labels are matched against the compacted stream (see `_compact`), so no line-boundary
# anchors: PDF text extraction routinely splits a label across two or three lines.
_CN_INCOME_HINTS: tuple[str, ...] = ("合并及公司利润表", "合并利润表", "利润表")
_CN_BALANCE_HINTS: tuple[str, ...] = ("合并及公司资产负债表", "合并资产负债表", "资产负债表")
_CN_CASHFLOW_HINTS: tuple[str, ...] = ("合并及公司现金流量表", "合并现金流量表", "现金流量表")

CN_EXTRACTION_RULES: dict[str, tuple[tuple[re.Pattern[str], ...], tuple[str, ...]]] = {
    # Income statement
    "total_revenue": (
        (re.compile(r"营业总收入"),),
        _CN_INCOME_HINTS,
    ),
    "operating_revenue": (
        (re.compile(r"(?<![总非他主])营业收入"),),
        _CN_INCOME_HINTS,
    ),
    "operating_cost": (
        (re.compile(r"(?<![总非他主])营业成本"),),
        _CN_INCOME_HINTS,
    ),
    "sell_expense": (
        (re.compile(r"销售费用"),),
        _CN_INCOME_HINTS,
    ),
    "admin_expense": (
        (re.compile(r"管理费用"),),
        _CN_INCOME_HINTS,
    ),
    "rd_expense": (
        (re.compile(r"研发费用"),),
        _CN_INCOME_HINTS,
    ),
    "finance_expense": (
        (re.compile(r"财务费用"),),
        _CN_INCOME_HINTS,
    ),
    "other_income": (
        (
            re.compile(r"加[：:]\s*其他收益(?!率)"),
            re.compile(r"(?<!综合)其他收益(?!率)"),
        ),
        _CN_INCOME_HINTS,
    ),
    "tax_surcharge": (
        (re.compile(r"税金及附加"),),
        _CN_INCOME_HINTS,
    ),
    "interest_expense": (
        (re.compile(r"其中[：:]\s*利息费用"),),
        _CN_INCOME_HINTS,
    ),
    "interest_income": (
        (re.compile(r"(?<!其中[：:])利息收入"),),
        _CN_INCOME_HINTS,
    ),
    "operating_profit": (
        (re.compile(r"营业利润"),),
        _CN_INCOME_HINTS,
    ),
    "total_profit": (
        (re.compile(r"利润总额"),),
        _CN_INCOME_HINTS,
    ),
    "income_tax": (
        (re.compile(r"所得税费用"),),
        _CN_INCOME_HINTS,
    ),
    "net_profit": (
        (re.compile(r"(?<![的营扣])净利润"),),
        _CN_INCOME_HINTS,
    ),
    "parent_net_profit": (
        (
            re.compile(r"归属于母公司(?:股东|所有者)的净利润"),
            re.compile(r"归属于上市公司股东的净利润"),
        ),
        _CN_INCOME_HINTS,
    ),
    "minority_interest_income": (
        (
            re.compile(r"少数股东损益"),
            re.compile(r"归属于少数股东的(?:净利润|损益)"),
        ),
        _CN_INCOME_HINTS,
    ),
    # Balance sheet
    "cash_and_equivalents": (
        (re.compile(r"货币资金"),),
        _CN_BALANCE_HINTS,
    ),
    "accounts_receivable": (
        (re.compile(r"(?<![他及和])应收账款"),),
        _CN_BALANCE_HINTS,
    ),
    "inventory": (
        (re.compile(r"存货"),),
        _CN_BALANCE_HINTS,
    ),
    "contract_liab": (
        (re.compile(r"合同负债"),),
        _CN_BALANCE_HINTS,
    ),
    "contract_assets": (
        (re.compile(r"合同资产"),),
        _CN_BALANCE_HINTS,
    ),
    "adv_receipts": (
        (re.compile(r"预收款项"),),
        _CN_BALANCE_HINTS,
    ),
    "prepayment": (
        (re.compile(r"预付款项"),),
        _CN_BALANCE_HINTS,
    ),
    "other_receivables": (
        (re.compile(r"其他应收款(?![（(]合计[）)])|其他应收款"),),
        _CN_BALANCE_HINTS,
    ),
    "short_term_debt": (
        (re.compile(r"短期借款"),),
        _CN_BALANCE_HINTS,
    ),
    "long_term_debt": (
        (re.compile(r"长期借款"),),
        _CN_BALANCE_HINTS,
    ),
    "non_current_liabilities_due_1y": (
        (re.compile(r"一年内到期的非流动负债"),),
        _CN_BALANCE_HINTS,
    ),
    "bond_payable": (
        (re.compile(r"应付债券"),),
        _CN_BALANCE_HINTS,
    ),
    "fixed_assets": (
        (re.compile(r"(?<![建置买])固定资产(?!清理|折旧|减值)"),),
        _CN_BALANCE_HINTS,
    ),
    "construction_in_progress": (
        (re.compile(r"在建工程"),),
        _CN_BALANCE_HINTS,
    ),
    "goodwill": (
        (re.compile(r"商誉(?!减值)"),),
        _CN_BALANCE_HINTS,
    ),
    "total_assets": (
        (re.compile(r"资产总计"),),
        _CN_BALANCE_HINTS,
    ),
    "total_liabilities": (
        (re.compile(r"(?<![动動])负债合计"),),
        _CN_BALANCE_HINTS,
    ),
    "parent_equity": (
        (
            re.compile(r"归属于母公司(?:所有者|股东)权益(?:[（(][^）)]{0,10}[）)])?合计"),
            re.compile(r"归属于母公司(?:所有者|股东)权益"),
        ),
        _CN_BALANCE_HINTS,
    ),
    "total_equity": (
        (
            re.compile(r"(?<![司和])(?:所有者|股东)权益(?:[（(][^）)]{0,10}[）)])?合计"),
        ),
        _CN_BALANCE_HINTS,
    ),
    # Cash flow statement
    "operating_cash_flow": (
        (
            re.compile(
                r"经营活动(?:产生(?:[/╱][（(]使用[）)])?|[（(]使用[）)][/╱]产生)的现金流量净额"
            ),
        ),
        _CN_CASHFLOW_HINTS,
    ),
    "investing_cash_flow": (
        (
            re.compile(
                r"投资活动(?:产生(?:[/╱][（(]使用[）)])?|[（(]使用[）)][/╱]产生)的现金流量净额"
            ),
        ),
        _CN_CASHFLOW_HINTS,
    ),
    "financing_cash_flow": (
        (
            re.compile(
                r"筹资活动(?:产生(?:[/╱][（(]使用[）)])?|[（(]使用[）)][/╱]产生)的现金流量净额"
            ),
        ),
        _CN_CASHFLOW_HINTS,
    ),
    "capital_expenditure": (
        (
            re.compile(r"购建固定资产、无形资产和其他长期资产所?支付的现金"),
            re.compile(r"购建固定资产、无形资产和其他长期资产所?支付现金"),
        ),
        _CN_CASHFLOW_HINTS,
    ),
    "cash_from_sales": (
        (re.compile(r"销售商品、提供劳务收到的现金"),),
        _CN_CASHFLOW_HINTS,
    ),
    "dividends_paid": (
        (re.compile(r"分配股利、利润或偿付利息所?支付的现金"),),
        _CN_CASHFLOW_HINTS,
    ),
    "buyback_paid": (
        (re.compile(r"回购股份所?支付的现金"),),
        _CN_CASHFLOW_HINTS,
    ),
}

# Optional field-level notes for CN L1 extraction
_CN_FIELD_NOTES: dict[str, str] = {
    "dividends_paid": "A股合并现金流量表口径含偿付利息",
}

# CN consolidated statement stop-markers so empty rows in consolidated statements
# never spill over into parent-only statements or subsequent statements.
_CN_STATEMENT_STOP_HINTS: dict[str, tuple[str, ...]] = {
    "合并资产负债表": ("母公司资产负债表", "合并利润表", "合并及公司利润表"),
    "合并及公司资产负债表": ("合并及公司利润表", "合并利润表"),
    "合并利润表": ("母公司利润表", "合并现金流量表", "合并及公司现金流量表"),
    "合并及公司利润表": ("合并及公司现金流量表", "合并现金流量表", "母公司利润表"),
    "合并现金流量表": (
        "母公司现金流量表",
        "合并所有者权益变动表",
        "合并及公司股东权益变动表",
        "合并及公司所有者权益变动表",
    ),
    "合并及公司现金流量表": (
        "合并及公司股东权益变动表",
        "合并及公司所有者权益变动表",
        "合并所有者权益变动表",
        "财务报表附注",
    ),
}

# CN fields that may legitimately be absent/blank on a statement; do not scan
# outside the matched consolidated statement into footnotes/narrative.
_CN_STRICT_SECTION_FIELDS: frozenset[str] = frozenset(
    {
        "goodwill", "buyback_paid", "contract_liab", "contract_assets",
        "adv_receipts", "accounts_receivable", "rd_expense",
        "interest_expense", "interest_income", "other_income",
        "short_term_debt", "long_term_debt",
        "non_current_liabilities_due_1y", "bond_payable",
    }
)

# ---------------------------------------------------------------------------
# HK (Traditional Chinese) full three-statement extraction rules
# ---------------------------------------------------------------------------
# For HK capital_expenditure, sum two lines from Consolidated Cash Flow Statement (綜合現金流量表)
HK_CAPEX_COMBINED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:購買|購置)(?:和|及)?(?:預付)?物業[、,，]?(?:廠房及)?設備(?:和|及)(?:其他)?無形資產"),
    re.compile(r"(?:購買|購置)物業[、,，]?設備及軟件"),
    re.compile(r"Purchases?ofproperty,?equipmentandsoftware", re.IGNORECASE),
)
HK_CAPEX_LINE_PATTERNS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "ppe",
        (
            re.compile(r"購[置物買](?:物業[、,，]?設備及器材|固定資產)(?:[、,，]?在建工程(?:[和與及]投資物業)?)?"),
            re.compile(r"購[置物買]物業[、,，]?廠房及設備"),
        ),
    ),
    (
        "intangible",
        (
            re.compile(r"購[置物買]無形資產(?:的付款(?:[╱/／]預付款項)?)?"),
        ),
    ),
)

_HK_INCOME_HINTS: tuple[str, ...] = (
    "綜合收益表",
    "綜合損益及其他全面收益表",
    "綜合損益表",
    "合併損益表",
    "綜合利潤及全面利潤表",
    "综合利潤及全面利潤表",
    "綜合利潤(虧損)及全面利潤(虧損)表",
    "综合利潤(虧損)及全面利潤(虧損)表",
    "综合利潤（虧損)及全面利潤（虧損)表",
    "综合(虧損)利潤及全面(虧損)利潤表",
    "綜合(虧損)利潤及全面(虧損)利潤表",
    "未經審核綜合利潤/(虧損)表",
    "未經審核綜合利潤╱（虧損）表",
    "綜合利潤/(虧損)表",
    "綜合利潤╱（虧損）表",
    "綜合利潤(虧損)表",
    "綜合利潤表",
    "利潤/(虧損)表",
    "損益表",
    "收益表",
    "簡明綜合收益表",
    "簡明綜合損益表",
    "簡明綜合損益及其他全面收益表",
    "中期簡明綜合損益及其他全面收益表",
    "ConsolidatedStatementsOfIncomeAndComprehensiveIncome",
    "UnauditedConsolidatedStatementsOfIncome/(Loss)",
    "UnauditedConsolidatedStatementsOfIncome",
    "ConsolidatedStatementsOfIncome",
    "ConsolidatedStatementOfIncome",
    "ConsolidatedStatementsOfOperations",
    "ConsolidatedStatementOfOperations",
    "ConsolidatedStatementOfProfitOrLoss",
)
_HK_BALANCE_HINTS: tuple[str, ...] = (
    "綜合財務狀況表",
    "綜合資產負債表",
    "合併資產負債表",
    "資產負債表",
    "簡明綜合財務狀況表",
    "簡明綜合資產負債表",
    "中期簡明綜合資產負債表",
    "UnauditedConsolidatedBalanceSheets",
    "ConsolidatedBalanceSheets",
    "ConsolidatedBalanceSheet",
    "ConsolidatedStatementofFinancialPosition",
    "CondensedConsolidatedBalanceSheet",
    "CondensedConsolidatedStatementofFinancialPosition",
)
_HK_CASHFLOW_HINTS: tuple[str, ...] = (
    "綜合現金流量表",
    "現金流量表",
    "簡明綜合現金流量表",
    "中期簡明綜合現金流量表",
    "ConsolidatedStatementsOfCashFlows",
    "ConsolidatedStatementOfCashFlows",
    "CondensedConsolidatedStatementsOfCashFlows",
)

_EN_BS_STOP_HINTS: tuple[str, ...] = (
    "UnauditedConsolidatedStatementsOfIncome",
    "ConsolidatedStatementsOfIncome",
    "ConsolidatedStatementOfIncome",
    "ConsolidatedStatementsOfShareholdersEquity",
    "ConsolidatedStatementofChangesinEquity",
    "ConsolidatedStatementsOfCashFlows",
    "ConsolidatedStatementofCashFlows",
    "CondensedConsolidatedStatementofChangesinEquity",
    "CondensedConsolidatedStatementofCashFlows",
    "ReconciliationBetween",
    "ReconciliationOf",
    "NotesToTheConsolidatedFinancialStatements",
    "NotesToTheCondensedConsolidatedFinancialInformation",
)

_HK_USGAAP_IS_STOP_HINTS: tuple[str, ...] = (
    "綜合全面收益表",
    "綜合財務狀況表",
    "綜合資產負債表",
    "綜合權益變動表",
    "綜合股東權益表",
    "綜合現金流量表",
    "未經審核採用公認會計準則",
    "採用公認會計準則與非公認會計準則",
    "UnauditedReconciliation",
    "ReconciliationOf",
    "ReconciliationBetween",
    "ConsolidatedBalanceSheets",
    "ConsolidatedBalanceSheet",
    "ConsolidatedStatementsOfShareholdersEquity",
    "ConsolidatedStatementsOfCashFlows",
)

_HK_USGAAP_BS_STOP_HINTS: tuple[str, ...] = (
    "未經審核綜合利潤",
    "綜合利潤",
    "綜合權益變動表",
    "綜合股東權益表",
    "綜合現金流量表",
    "綜合財務報表附註",
    "財務報表附註",
    "UnauditedConsolidatedStatementsOfIncome",
    "ConsolidatedStatementsOfIncome",
    "ConsolidatedStatementsOfShareholdersEquity",
    "ConsolidatedStatementsOfCashFlows",
    "ReconciliationBetween",
    "ReconciliationOf",
)

_HK_STATEMENT_STOP_HINTS: dict[str, tuple[str, ...]] = {
    "綜合收益表": ("綜合全面收益表", "綜合財務狀況表", "綜合資產負債表", "綜合權益變動表"),
    "綜合損益及其他全面收益表": ("綜合財務狀況表", "綜合資產負債表", "綜合權益變動表"),
    "綜合損益表": ("綜合全面收益表", "綜合財務狀況表", "綜合資產負債表", "綜合權益變動表"),
    "綜合利潤及全面利潤表": _HK_USGAAP_IS_STOP_HINTS,
    "综合利潤及全面利潤表": _HK_USGAAP_IS_STOP_HINTS,
    "綜合利潤(虧損)及全面利潤(虧損)表": _HK_USGAAP_IS_STOP_HINTS,
    "综合利潤(虧損)及全面利潤(虧損)表": _HK_USGAAP_IS_STOP_HINTS,
    "综合利潤（虧損)及全面利潤（虧損)表": _HK_USGAAP_IS_STOP_HINTS,
    "综合(虧損)利潤及全面(虧損)利潤表": _HK_USGAAP_IS_STOP_HINTS,
    "綜合(虧損)利潤及全面(虧損)利潤表": _HK_USGAAP_IS_STOP_HINTS,
    "未經審核綜合利潤/(虧損)表": _HK_USGAAP_IS_STOP_HINTS,
    "未經審核綜合利潤╱（虧損）表": _HK_USGAAP_IS_STOP_HINTS,
    "綜合利潤/(虧損)表": _HK_USGAAP_IS_STOP_HINTS,
    "綜合利潤╱（虧損）表": _HK_USGAAP_IS_STOP_HINTS,
    "綜合利潤(虧損)表": _HK_USGAAP_IS_STOP_HINTS,
    "綜合利潤表": _HK_USGAAP_IS_STOP_HINTS,
    "利潤/(虧損)表": _HK_USGAAP_IS_STOP_HINTS,
    "ConsolidatedStatementsOfIncomeAndComprehensiveIncome": _HK_USGAAP_IS_STOP_HINTS,
    "UnauditedConsolidatedStatementsOfIncome/(Loss)": _HK_USGAAP_IS_STOP_HINTS,
    "UnauditedConsolidatedStatementsOfIncome": _HK_USGAAP_IS_STOP_HINTS,
    "ConsolidatedStatementsOfIncome": _HK_USGAAP_IS_STOP_HINTS,
    "ConsolidatedStatementOfIncome": _HK_USGAAP_IS_STOP_HINTS,
    "ConsolidatedStatementsOfOperations": _HK_USGAAP_IS_STOP_HINTS,
    "ConsolidatedStatementOfOperations": _HK_USGAAP_IS_STOP_HINTS,
    "ConsolidatedStatementOfProfitOrLoss": _HK_USGAAP_IS_STOP_HINTS,
    "簡明綜合收益表": ("簡明綜合全面收益表", "簡明綜合財務狀況表", "簡明綜合資產負債表", "簡明綜合權益變動表"),
    "簡明綜合損益及其他全面收益表": ("簡明綜合財務狀況表", "簡明綜合資產負債表", "簡明綜合權益變動表", "中期簡明綜合資產負債表"),
    "中期簡明綜合損益及其他全面收益表": ("中期簡明綜合資產負債表", "簡明綜合資產負債表", "綜合資產負債表", "中期簡明綜合權益變動表"),
    "綜合財務狀況表": ("綜合權益變動表", "綜合股東權益表", "綜合現金流量表", "綜合財務報表附註", "財務報表附註"),
    "綜合資產負債表": _HK_USGAAP_BS_STOP_HINTS,
    "簡明綜合資產負債表": ("簡明綜合權益變動表", "簡明綜合現金流量表", "綜合權益變動表", "綜合現金流量表", "中期財務資料附註", "財務報表附註"),
    "中期簡明綜合資產負債表": ("中期簡明綜合權益變動表", "中期簡明綜合現金流量表", "綜合權益變動表", "綜合現金流量表", "中期財務資料附註", "財務報表附註"),
    "綜合現金流量表": ("綜合財務報表附註", "財務報表附註"),
    "簡明綜合現金流量表": ("簡明綜合財務報表附註", "中期財務資料附註", "綜合財務報表附註", "財務報表附註"),
    "中期簡明綜合現金流量表": ("中期財務資料附註", "簡明綜合財務報表附註", "綜合財務報表附註", "財務報表附註"),
    "ConsolidatedStatementsOfCashFlows": ("NotesToTheConsolidatedFinancialStatements", "綜合財務報表附註", "財務報表附註"),
    "ConsolidatedStatementOfCashFlows": ("NotesToTheConsolidatedFinancialStatements", "綜合財務報表附註", "財務報表附註"),
    "CondensedConsolidatedStatementsOfCashFlows": ("NotesToTheCondensedConsolidatedFinancialInformation", "NotesToTheConsolidatedFinancialStatements"),
    "UnauditedConsolidatedBalanceSheets": _EN_BS_STOP_HINTS,
    "ConsolidatedBalanceSheets": _EN_BS_STOP_HINTS,
    "ConsolidatedBalanceSheet": _EN_BS_STOP_HINTS,
    "ConsolidatedStatementofFinancialPosition": _EN_BS_STOP_HINTS,
    "CondensedConsolidatedBalanceSheet": _EN_BS_STOP_HINTS,
    "CondensedConsolidatedStatementofFinancialPosition": _EN_BS_STOP_HINTS,
}

# Table-driven HK (Traditional Chinese & English US-GAAP) three-statement extraction rules.
# Rules may hold either a single regex or a prioritized tuple of regexes.
# The structured HK source exposes `TotalAccountReceivable`, which is poisoned on purpose
# (it bundles prepayments and other receivables), so trade receivables must come from L1.
_HK_NET_REV_RE = re.compile(
    r"淨營業收入合計|凈營業收入合計|(?<![的佔占總总])淨營業收入|(?<![的佔占總总])凈營業收入"
    r"|(?<![的佔占總总其分業业])淨收入|(?<![的佔占總总其分業业])凈收入"
    r"|Totalnetrevenues?|(?<![a-z])Netrevenues?",
    re.IGNORECASE,
)
_HK_GENERIC_REV_RE = re.compile(
    r"(?<![淨净其分業业總总息他面全延金])(?:收入|收益|營業額)(?!成本|合計|總額|總計)",
)
HK_EXTRACTION_RULES: dict[str, tuple[re.Pattern[str] | tuple[re.Pattern[str], ...], tuple[str, ...]]] = {
    # Income statement
    "operating_revenue": (
        (_HK_NET_REV_RE, _HK_GENERIC_REV_RE),
        _HK_INCOME_HINTS,
    ),
    "total_revenue": (
        (_HK_NET_REV_RE, _HK_GENERIC_REV_RE),
        _HK_INCOME_HINTS,
    ),
    "operating_cost": (
        re.compile(r"收入成本|銷售成本|營業成本|Costofrevenues?|Costofsales", re.IGNORECASE),
        _HK_INCOME_HINTS,
    ),
    "gross_profit": (
        re.compile(r"毛利潤|毛利(?!率)|Grossprofit", re.IGNORECASE),
        _HK_INCOME_HINTS,
    ),
    "sell_expense": (
        re.compile(
            r"銷售及市場推廣開支|銷售及營銷開支|銷售及分銷開支|經銷及銷售開支|分銷及銷售開支|銷售開支"
            r"|銷售及營銷\*?|Salesandmarketing\*?",
            re.IGNORECASE,
        ),
        _HK_INCOME_HINTS,
    ),
    "rd_expense": (
        re.compile(
            r"研發開支|研究及開發開支|研究與開發開支|研發費用|產品研發\*?|Productdevelopment\*?",
            re.IGNORECASE,
        ),
        _HK_INCOME_HINTS,
    ),
    "admin_expense": (
        re.compile(
            r"一般及行政開支|行政開支|一般及行政\*?|Generalandadministrative\*?",
            re.IGNORECASE,
        ),
        _HK_INCOME_HINTS,
    ),
    "finance_expense": (
        re.compile(r"財務成本(?:[，,－\-—–]?淨額)?|融資成本(?:[，,－\-—–]?淨額)?|財務開支(?:[，,－\-—–]?淨額)?"),
        _HK_INCOME_HINTS,
    ),
    "operating_profit": (
        re.compile(
            r"經營(?:[（(]?虧損[）)]?[/╱／])?(?:盈利|溢利)(?:[/╱／][（(]?虧損[）)]?)?|經營虧損"
            r"|營業(?:[（(]?虧損[）)]?[/╱／]?)?(?:利潤|盈利|溢利)(?:[/╱／][（(]?虧損[）)]?)?|營業虧損"
            r"|Income(?:/\(loss\))?fromoperations",
            re.IGNORECASE,
        ),
        _HK_INCOME_HINTS,
    ),
    "total_profit": (
        re.compile(
            r"(?:除所得稅前|除稅前)(?:[（(]?虧損[）)]?[/╱／])?(?:盈利|溢利)(?:[/╱／][（(]?虧損[）)]?)?|(?:除所得稅前|除稅前)虧損"
            r"|除所得[稅税]支出及於聯營公司[^。\n]{0,36}?(?:利潤|盈利|溢利|\(虧損\)/利潤)(?:[/╱／][（(]?虧損[）)]?)?"
            r"|Income(?:/\(loss\))?beforeincometaxexpense(?:andequityin(?:\(loss\)/)?income(?:/\(loss\))?ofaffiliates)?",
            re.IGNORECASE,
        ),
        _HK_INCOME_HINTS,
    ),
    "income_tax": (
        re.compile(
            r"所得[稅税](?:開支|支出)|所得[稅税](?!資產|負債|項)|(?<![得遞延即期])稅項(?!資產|負債)"
            r"|Incometaxexpense",
            re.IGNORECASE,
        ),
        _HK_INCOME_HINTS,
    ),
    "net_profit": (
        (
            re.compile(
                r"(?:期內|年度|年內)(?:[（(]?虧[損损][）)]?[/╱／])?(?:盈利|溢利)(?:[/╱／][（(]?虧[損损][）)]?)?|(?:期內|年度|年內)虧[損损]"
                r"|(?<![的之屬属損损益])(?:淨|凈|浮)(?:[（(]?虧[損损][）)]?[/╱／]?)?(?:利潤|利润|盈利|溢利)(?:[/╱／][（(]?虧[損损][）)]?)?"
                r"|(?<![a-z])Netincome(?:/\(loss\))?(?!attributable|before)",
                re.IGNORECASE,
            ),
        ),
        _HK_INCOME_HINTS,
    ),
    "parent_net_profit": (
        (
            re.compile(
                r"(?<!準則)本公司權益持有人應佔盈利|(?<!準則)本公司擁有人應佔溢利|(?<!準則)本公司股東應佔溢利"
                r"|(?<!準則)本公司權益持有人(?!應佔)|(?<!準則)本公司擁有人(?!應佔)|(?<!準則)本公司股東(?!應佔)"
                r"|歸[屬属](?!非控股|非控制性|少數)[\u4e00-\u9fff]{2,20}(?:有限公司)?(?:淨|凈|浮)(?:[（(]?虧[損损][）)]?[/╱／]?)?(?:利潤|利润)(?:[/╱／][（(]?虧[損损][）)]?)?"
                r"|Netincome(?:/\(loss\))?attributableto(?!non-?controlling)[A-Za-z0-9.,&\s'\u2019-]{2,40}?(?:Limited|Inc\.?|Corp\.?|Group)",
                re.IGNORECASE,
            ),
        ),
        _HK_INCOME_HINTS,
    ),
    "minority_interest_income": (
        (
            re.compile(
                r"非控制性權益應佔盈利|非控股權益應佔溢利"
                r"|歸[屬属]非控股(?:權益|权益)[^。\n]{0,24}?(?:淨利潤|淨虧損|\(利潤\)|\(虧損\)|利潤|利润)"
                r"|Net(?:loss/)?income(?:/\(loss\))?attributabletonon-?controllinginterests(?:andmezzanineclassifiednon-?controllinginterests)?",
                re.IGNORECASE,
            ),
            re.compile(r"非控制性權益|非控股權益"),
        ),
        _HK_INCOME_HINTS,
    ),
    # Balance sheet
    "cash_and_equivalents": (
        re.compile(
            r"現金及現金等價物|現金[,，、]?現金等價物及受限制現金"
            r"|Cash,?cashequivalentsandrestrictedcash|Cashandcashequivalents",
            re.IGNORECASE,
        ),
        _HK_BALANCE_HINTS,
    ),
    "accounts_receivable": (
        re.compile(
            r"應收貿易賬款|貿易應收賬款|貿易應收款項|應收賬款(?:[淨凈]額)?|應收貿易款項"
            r"|Accountsreceivable,?net|Accountsreceivable",
            re.IGNORECASE,
        ),
        _HK_BALANCE_HINTS,
    ),
    "inventory": (
        re.compile(r"存貨(?!撇|減|估)"),
        _HK_BALANCE_HINTS,
    ),
    "deferred_revenue": (
        re.compile(r"遞延收入"),
        ("流動負債",) + _HK_BALANCE_HINTS,
    ),
    "contract_liab": (
        re.compile(r"合約負債|客戶預付款|Advancesfromcustomers", re.IGNORECASE),
        _HK_BALANCE_HINTS,
    ),
    "accounts_payable": (
        re.compile(
            r"應付貿易賬款|貿易應付賬款|貿易應付款項|應付貿易款項|應付賬款|Accountspayable",
            re.IGNORECASE,
        ),
        _HK_BALANCE_HINTS,
    ),
    "fixed_assets": (
        re.compile(
            r"物業[、,，]?設備及器材|物業[、,，]?廠房及設備|物業[、,，]?設備及軟件"
            r"|Property,?equipmentandsoftware|Property,?plantandequipment"
            r"|(?<![買購置建])固定資產(?!折舊|減值|清理)",
            re.IGNORECASE,
        ),
        _HK_BALANCE_HINTS,
    ),
    "goodwill": (
        re.compile(r"商譽(?!減值)|Goodwill", re.IGNORECASE),
        _HK_BALANCE_HINTS,
    ),
    "total_assets": (
        (
            re.compile(
                r"(?<![動动及平均])(?:資產總額|總資產|資產總值)|(?<![a-z])Totalassets",
                re.IGNORECASE,
            ),
            re.compile(
                r"負債[、,，]?夾層股權及股東權益總額|負債及股東權益總額"
                r"|Totalliabilities,?(?:mezzanineequityand)?shareholders['\u2019]?equity",
                re.IGNORECASE,
            ),
        ),
        _HK_BALANCE_HINTS,
    ),
    "total_liabilities": (
        re.compile(
            r"(?<![動动及])負債總額|(?<![動动及])總負債|(?<![動动及])負債總值"
            r"|(?<!current)Totalliabilities(?!,)",
            re.IGNORECASE,
        ),
        _HK_BALANCE_HINTS,
    ),
    "parent_equity": (
        re.compile(
            r"本公司權益持有人應佔權益(?:總額|總值)?|本公司擁有人應佔權益(?:總額|總值)?"
            r"|本公司股東應佔權益(?:總額|總值)?"
            r"|(?<!非控股)[\u4e00-\u9fff]{2,20}有限公司股東權益總額"
            r"|Total(?!(?:shareholders|liabilities))[A-Za-z0-9.,&'\u2019-]{2,40}shareholders['\u2019]?equity",
            re.IGNORECASE,
        ),
        _HK_BALANCE_HINTS,
    ),
    "total_equity": (
        re.compile(
            r"(?<![司限組團債及佔占])股東權益總額|(?<![東东司限組團債及佔占])權益總額"
            r"|(?<![債及佔占])總權益|(?<![債及佔占])權益總值|(?<![動动])資產淨值"
            r"|(?<!GroupLimited)(?<!Limited)(?<!and)(?<!equityand)Totalshareholders['\u2019]?equity|(?<![a-z])Totalequity",
            re.IGNORECASE,
        ),
        _HK_BALANCE_HINTS,
    ),
    # Balance-sheet section totals & items the first V2 pass missed
    "current_assets": (
        # 必須排除「非流動資產合計」及「總非流動資產」，否则取到非流动资产小计
        re.compile(r"(?<!非)流動資產(?:合計|總額|總值)|(?<!非)總流動資產|Totalcurrentassets", re.IGNORECASE),
        _HK_BALANCE_HINTS,
    ),
    "current_liabilities": (
        re.compile(r"(?<!非)流動負債(?:合計|總額|總值)|(?<!非)總流動負債|Totalcurrentliabilities", re.IGNORECASE),
        _HK_BALANCE_HINTS,
    ),
    "non_current_assets": (
        re.compile(r"非流動資產(?:合計|總額|總值)|總非流動資產"),
        _HK_BALANCE_HINTS,
    ),
    "non_current_liabilities": (
        re.compile(r"非流動負債(?:合計|總額|總值)|總非流動負債"),
        _HK_BALANCE_HINTS,
    ),
    "minority_interest_equity": (
        re.compile(r"非控制性權益(?!應佔)|非控股權益(?!應佔)|Non-?controllinginterests", re.IGNORECASE),
        _HK_BALANCE_HINTS,
    ),
    "intangible_assets": (
        re.compile(r"無形資產(?:及土地使用權)?(?!攤銷|減值)|Intangibleassets(?:andlanduserights)?", re.IGNORECASE),
        _HK_BALANCE_HINTS,
    ),
    "construction_in_progress": (
        re.compile(r"在建工程|在建物業"),
        _HK_BALANCE_HINTS,
    ),
    "long_term_debt": (
        re.compile(r"長期借款|長期借貸|非流動借款|長期銀行借款|長期債務|(?<!of)Long-?termdebt", re.IGNORECASE),
        _HK_BALANCE_HINTS,
    ),
    "other_current_assets": (
        re.compile(r"其他流動資產"),
        _HK_BALANCE_HINTS,
    ),
    "basic_eps": (
        re.compile(
            r"(?:每股基本(?:盈利|溢利)|基本每股(?:盈利|溢利)|[－\-—–一]\s*基本|基本(?=[（(][^）)]{0,16}每股))(?:[（(][^）)]{0,20}[）)])?"
            r"|[—–\-]\s*Basic\b",
            re.IGNORECASE,
        ),
        _HK_INCOME_HINTS,
    ),
    "diluted_eps": (
        re.compile(
            r"(?:每股攤薄(?:盈利|溢利)|攤薄每股(?:盈利|溢利)|[－\-—–一]\s*攤薄|攤薄(?=[（(][^）)]{0,16}每股))(?:[（(][^）)]{0,20}[）)])?"
            r"|[—–\-]\s*Diluted\b",
            re.IGNORECASE,
        ),
        _HK_INCOME_HINTS,
    ),
    # Cash flow statement
    "operating_cash_flow": (
        re.compile(
            rf"經營活動(?:{_HK_CF_DIR}|所提供)[之的]?現金(?:流量)?[淨凈]額"
            r"|Netcashprovidedbyoperatingactivities",
            re.IGNORECASE,
        ),
        _HK_CASHFLOW_HINTS,
    ),
    "investing_cash_flow": (
        re.compile(
            rf"投資活動(?:{_HK_CF_DIR}|所提供[/╱／]\(所用\)|所提供)[之的]?現金(?:流量)?[淨凈]額"
            r"|Netcash(?:usedin|providedby)investingactivities",
            re.IGNORECASE,
        ),
        _HK_CASHFLOW_HINTS,
    ),
    "financing_cash_flow": (
        re.compile(
            rf"融資活動(?:{_HK_CF_DIR}|所提供[/╱／]\(所用\)|所提供)[之的]?現金(?:流量)?[淨凈]額"
            r"|Netcash(?:usedin|providedby)financingactivities",
            re.IGNORECASE,
        ),
        _HK_CASHFLOW_HINTS,
    ),
    # 現金流量表「融資活動」中的派息行：向本公司股東支付股息（不含少數股東股息）
    "dividends_paid": (
        re.compile(
            r"已付本公司股東之股息|向本公司股東支付股息|向股東支付股息|股息分派"
            r"|(?<!非控股股東)(?<!非控制性權益)(?:已付股息|派付股息|支付股息|已付股息款項)"
        ),
        _HK_CASHFLOW_HINTS + ("融資活動產生的現金流量", "融資活動現金流量", "融資活動"),
    ),
    "buyback_paid": (
        re.compile(
            r"購回(?:自身)?股份(?:所?付款項|付款)?|回購(?:自身)?股份(?:所?付款項|付款)?|購買自身股份(?:所?付款項|付款)"
            r"|就回購普通股支付現金"
        ),
        _HK_CASHFLOW_HINTS + ("融資活動產生的現金流量", "融資活動現金流量", "融資活動"),
    ),
}

# HK fields that must stay inside their matched statement section (prevent matching
# unrelated footnote/narrative numbers when a company has no goodwill/contract_liab/etc.)
_HK_STRICT_SECTION_FIELDS: frozenset[str] = frozenset(
    {
        "operating_revenue",
        "total_revenue",
        "operating_cost",
        "gross_profit",
        "sell_expense",
        "rd_expense",
        "admin_expense",
        "finance_expense",
        "operating_profit",
        "total_profit",
        "income_tax",
        "net_profit",
        "parent_net_profit",
        "minority_interest_income",
        "basic_eps",
        "diluted_eps",
        "buyback_paid",
        "goodwill",
        "contract_liab",
        "deferred_revenue",
        "inventory",
        "parent_equity",
        "minority_interest_equity",
        "intangible_assets",
        "construction_in_progress",
        "long_term_debt",
        "other_current_assets",
        "current_assets",
        "current_liabilities",
        "non_current_assets",
        "non_current_liabilities",
    }
)

# Short HK labels that appear as suffixes inside unrelated line items (e.g. 價值變動收益,
# 遞延收入, 利息收入, 存貨撇減); require them to start their source line.
_HK_LINE_START_FIELDS: frozenset[str] = frozenset(
    {"operating_revenue", "total_revenue", "gross_profit", "inventory"}
)

# 「於二零二五年十二月三十一日，已發行股份總數為 9,120,235,999股。」
HK_TOTAL_SHARES_RE = re.compile(r"已發行股份總數為\s*([\d,]+)\s*股")
HK_ISSUED_SHARES_RE = re.compile(r"已發行股份(?:數目|总数|總數)[為为]?\s*([\d,]{6,})")
HK_COMPANY_TOTAL_SHARES_RE = re.compile(r"本公司共有\s*([\d,]{7,})\s*股已發行股份")

# Multi-year summary table detector (e.g. 5-year summary ordered oldest -> newest)
_CN_YEAR_RE = re.compile(r"二零[一二]\d年|20\d{2}年?")


def _parse_amount_token(token: str) -> Optional[float]:
    s = token.strip()
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip()
    s = s.replace(",", "")
    try:
        val = float(s)
    except ValueError:
        return None
    return -val if neg else val


def _detect_dominant_unit_scale(lines: Sequence[str]) -> float:
    counts: dict[float, int] = {}
    for m in _UNIT_ANY_RE.finditer("\n".join(lines)):
        scale = _scale_of_unit_match(m)
        if scale:
            counts[scale] = counts.get(scale, 0) + 1
    if counts:
        return max(counts.items(), key=lambda kv: kv[1])[0]
    return 1.0


def _detect_unit_scale(
    lines: Sequence[str],
    near_index: int,
    *,
    dominant_scale: Optional[float] = None,
) -> float:
    """Detect the statement unit (to raw currency units) for the row at `near_index`.

    1. nearest 「单位：千元」 / 「人民幣百萬元」 marker above the row (statements put it in the header);
    2. otherwise the document's dominant marker (a statement header may be hundreds of lines above,
       and long annual reports repeat it per statement);
    3. otherwise 1.0 (raw currency units).
    """
    start = max(0, near_index - 600)
    window = "\n".join(lines[start : near_index + 1])
    nearest = list(_UNIT_ANY_RE.finditer(window))
    if nearest:
        scale = _scale_of_unit_match(nearest[-1])
        if scale:
            return scale

    if dominant_scale is not None:
        return dominant_scale
    return _detect_dominant_unit_scale(lines)


_MD_HTML_TABLE_RE = re.compile(r"<table\b[^>]*>(.*?)</table>", re.IGNORECASE | re.DOTALL)
_MD_HTML_TR_RE = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.IGNORECASE | re.DOTALL)
_MD_HTML_CELL_RE = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", re.IGNORECASE | re.DOTALL)
_MD_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MD_SEP_ROW_RE = re.compile(r"^\|\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+")
_MD_IMG_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_MD_INLINE_WS_RE = re.compile(r"[ \t]+")


def _looks_like_markdown(joined: str) -> bool:
    low = joined.lower()
    if "<table" in low or "<!-- page:" in low:
        return True
    if re.search(r"(?m)^#{1,6}\s+", joined):
        return True
    if re.search(r"(?m)^\|\s*:?-{2,}:?\s*\|", joined):
        return True
    return False


def _normalize_markdown_lines_with_map(
    lines: Sequence[str],
    *,
    is_markdown: Optional[bool] = None,
) -> tuple[list[str], list[int]]:
    """Unwrap Markdown/HTML tables into row-oriented lines while retaining 0-based source line indices."""
    orig_lines = list(lines)
    if not orig_lines or is_markdown is False:
        return orig_lines, list(range(len(orig_lines)))

    joined = "\n".join(orig_lines)
    if is_markdown is None and not _looks_like_markdown(joined):
        return orig_lines, list(range(len(orig_lines)))

    import html as _html

    out_lines: list[str] = []
    src_map: list[int] = []

    def _emit_plain_segment(seg: str, start_char: int) -> None:
        base_line = joined.count("\n", 0, start_char)
        for offset, raw in enumerate(seg.split("\n")):
            orig_idx = base_line + offset
            s = _MD_IMG_RE.sub("", raw).strip()
            if not s:
                continue
            if s.startswith("<!--") and s.endswith("-->"):
                continue
            if _MD_SEP_ROW_RE.match(s):
                continue
            if s.startswith("|") and s.endswith("|") and s.count("|") >= 2:
                cells = [c.strip() for c in s.strip("|").split("|")]
                row_txt = _MD_INLINE_WS_RE.sub(" ", " ".join(c for c in cells if c)).strip()
                if row_txt:
                    out_lines.append(row_txt)
                    src_map.append(orig_idx)
                continue
            s = _MD_HEADING_RE.sub("", s)
            s = _html.unescape(_MD_HTML_TAG_RE.sub(" ", s))
            s = _MD_INLINE_WS_RE.sub(" ", s).strip()
            if s:
                out_lines.append(s)
                src_map.append(orig_idx)

    cursor = 0
    for tm in _MD_HTML_TABLE_RE.finditer(joined):
        if tm.start() > cursor:
            _emit_plain_segment(joined[cursor : tm.start()], cursor)
        table_start_line = joined.count("\n", 0, tm.start())
        body = tm.group(1)
        body_start_char = tm.start(1)
        for tr_m in _MD_HTML_TR_RE.finditer(body):
            cells: list[str] = []
            for c_m in _MD_HTML_CELL_RE.finditer(tr_m.group(1)):
                cell_txt = _MD_HTML_TAG_RE.sub(" ", c_m.group(1))
                cell_txt = _html.unescape(cell_txt)
                cell_txt = _MD_INLINE_WS_RE.sub(" ", cell_txt).strip()
                if cell_txt:
                    cells.append(cell_txt)
            if cells:
                orig_idx = table_start_line + joined.count("\n", tm.start(), body_start_char + tr_m.start())
                out_lines.append(" ".join(cells))
                src_map.append(orig_idx)
        cursor = tm.end()
    if cursor < len(joined):
        _emit_plain_segment(joined[cursor:], cursor)

    if not out_lines:
        return orig_lines, list(range(len(orig_lines)))
    return out_lines, src_map


def _normalize_markdown_lines(lines: Sequence[str], *, is_markdown: Optional[bool] = None) -> list[str]:
    norm_lines, _src_map = _normalize_markdown_lines_with_map(lines, is_markdown=is_markdown)
    return norm_lines


class _Text:
    """Two views of one filing text, both needed by the extractors.

    PDF->TXT conversion produces two annoying layouts:
      * a long Chinese label wrapped across lines (「购建固定资产、无形资产和其他长期资」 + 「产支付的现金」);
      * one table cell per line (「應收貿易賬款」 / 「18」 / 「4,616」).
    Labels are therefore matched on `flat` (all whitespace removed), while numbers are read
    from `stream` (lines joined by a single space) so that adjacent cells never merge into a
    bogus token ("18" + "4,616" must not become "184,616").
    """

    __slots__ = ("lines", "src_lines", "stream", "flat", "flat_to_stream", "flat_line", "_dominant_unit_scale")

    def __init__(self, lines: Sequence[str], *, is_markdown: Optional[bool] = None) -> None:
        self.lines, self.src_lines = _normalize_markdown_lines_with_map(lines, is_markdown=is_markdown)
        parts: list[str] = []
        flat_chars: list[str] = []
        flat_to_stream: list[int] = []
        flat_line: list[int] = []
        pos = 0
        for idx, raw in enumerate(self.lines):
            text = raw.strip()
            if not text:
                continue
            if parts:
                parts.append(" ")
                pos += 1
            for offset, ch in enumerate(text):
                if ch.isspace():
                    continue
                flat_chars.append(ch)
                flat_to_stream.append(pos + offset)
                flat_line.append(idx)
            parts.append(text)
            pos += len(text)
        self.stream = "".join(parts)
        self.flat = "".join(flat_chars)
        self.flat_to_stream = flat_to_stream
        self.flat_line = flat_line
        self._dominant_unit_scale: Optional[float] = None

    @property
    def dominant_unit_scale(self) -> float:
        if self._dominant_unit_scale is None:
            self._dominant_unit_scale = _detect_dominant_unit_scale(self.lines)
        return self._dominant_unit_scale

    def stream_pos(self, flat_pos: int) -> int:
        if not self.flat_to_stream:
            return 0
        idx = min(max(flat_pos, 0), len(self.flat_to_stream) - 1)
        return self.flat_to_stream[idx]

    def line_of(self, flat_pos: int) -> int:
        if not self.flat_line:
            return 0
        idx = min(max(flat_pos, 0), len(self.flat_line) - 1)
        return self.flat_line[idx]

    def src_line_1based(self, line_idx: int) -> int:
        if not self.src_lines:
            return line_idx + 1
        idx = min(max(line_idx, 0), len(self.src_lines) - 1)
        return self.src_lines[idx] + 1

    def source_line_of(self, flat_pos: int) -> int:
        return self.src_line_1based(self.line_of(flat_pos))

    def quote(self, flat_pos: int) -> str:
        line_no = self.line_of(flat_pos)
        text = _make_quote(self.lines[line_no]) if line_no < len(self.lines) else ""
        if len(text) < 6:
            text = _make_quote(" ".join(self.lines[line_no : line_no + 3]))
        return text


def _compact(lines: Sequence[str], *, is_markdown: Optional[bool] = None) -> _Text:
    return _Text(lines, is_markdown=is_markdown)


def _is_markdown_rel_file(rel_file: str) -> Optional[bool]:
    low = (rel_file or "").lower()
    if low.endswith(".md"):
        return True
    if low.endswith(".txt"):
        return False
    return None


_TOC_OTHER_STATEMENTS: tuple[str, ...] = (
    "綜合損益及其他全面收益表",
    "綜合全面收益表",
    "綜合財務狀況表",
    "綜合資產負債表",
    "綜合權益變動表",
    "綜合現金流量表",
    "財務報表附註",
    "合并资产负债表",
    "合并利润表",
    "合并现金流量表",
    "母公司资产负债表",
    "母公司利润表",
    "合并所有者权益变动表",
    "合并及公司资产负债表",
    "合并及公司利润表",
    "合并及公司现金流量表",
    "财务报表附注",
)

_PROSE_BEFORE_HINT_CHARS: frozenset[str] = frozenset("於在自之的入與或為由從對載按將該其")
_PROSE_AFTER_HINT_RE = re.compile(
    r"^(?:附[註注]\s*\d|（續）\s*附[註注]|[。，、；]|內(?:確認|列|稅項|之)|中(?:確認|呈列)|的(?:行政|行|相|其)|呈列|確認|扣除|有|載|應與)"
)
_LEADING_NUMBERED_HEADING_RE = re.compile(r"^\d{1,3}(?:[、.．]\s*|\s+)(?!年)")
_CN_NUMBERED_CONSOLIDATED_STMT_RE = re.compile(
    r"^[1-8][、.．]\s*(?:合并(?:及母公司|及公司)?(?:资产负债表|利润表|现金流量表))$"
)


def _normalize_year_token(tok: str) -> str:
    return tok.rstrip("年").translate(_CN_DIGIT_TRANS)


_SUMMARY_BAD_CJK_TOKENS: tuple[str, ...] = (
    "的調整",
    "調整",
    "調節表",
    "對賬",
    "对账",
    "對照",
    "數據表",
    "数据表",
    "數據",
    "数据",
)
_SUMMARY_BAD_EN_TOKENS: tuple[str, ...] = (
    "reconciliation",
    "selected",
    "schedule",
    "summary",
)
_HEADING_TRAILING_PAREN_RE = re.compile(r"[（(][^）)\n]{0,48}[）)]\s*$")
_HEADING_TRAILING_DATE_RE = re.compile(
    r"(?:截至|於|for\s+the\s+(?:years?|three\s+months?|six\s+months?|nine\s+months?)\s+ended|as\s+of).*$",
    re.IGNORECASE,
)
_HEADING_COMPANY_PREFIX_RE = re.compile(
    r"^.{1,40}(?:Limited|Inc\.?|Corp\.?|Group)\s+",
    re.IGNORECASE,
)


def _strip_heading_clauses(line_text: str) -> str:
    s = line_text.strip()
    s = re.sub(r"\*{1,2}", "", s).strip()
    for _ in range(2):
        s2 = _HEADING_TRAILING_PAREN_RE.sub("", s).strip()
        if s2 == s:
            break
        s = s2
    s = _HEADING_TRAILING_DATE_RE.sub("", s).strip()
    for _ in range(2):
        s2 = _HEADING_TRAILING_PAREN_RE.sub("", s).strip()
        if s2 == s:
            break
        s = s2
    s = _HEADING_COMPANY_PREFIX_RE.sub("", s).strip()
    return s


_EN_PROSE_SPAN_RE = re.compile(
    r"\b(?:and\s+the\s+related|for\s+each\s+of\s+the|referred\s+to\s+above|included\s+in|accompanying|attached)\b",
    re.IGNORECASE,
)


def _is_summary_span(doc: _Text, pos: int, needle_len: int = 0) -> bool:
    """Return True if the heading at `pos` belongs to a 5-year summary, TOC/auditor list, reconciliation, or prose mention."""
    line_no = doc.line_of(pos)
    line_text = doc.lines[line_no].strip() if line_no < len(doc.lines) else ""
    if re.match(r"^\[.+\]\(#", line_text) or "](#" in line_text:
        return True
    # Reject full prose sentences (including wrapped auditor-report lines) before stripping date clauses.
    if any(p in line_text for p in ("。", "；")):
        return True
    if _EN_PROSE_SPAN_RE.search(line_text):
        return True
    if line_text.startswith(("“", '"')) or (line_text and line_text[0].isascii() and line_text[0].islower()):
        return True
    core_heading = _strip_heading_clauses(line_text)
    core_low = core_heading.lower()
    if any(tok in core_heading for tok in _SUMMARY_BAD_CJK_TOKENS):
        return True
    if any(tok in core_low for tok in _SUMMARY_BAD_EN_TOKENS):
        return True
    if len(core_heading) > 64 or any(
        p in core_heading
        for p in ("。", "，", "；", "：", "確認", "載於", "貸入", "确认", "载于", "應與", "上述", "以上", "附註", "附注")
    ):
        return True
    if _LEADING_NUMBERED_HEADING_RE.match(line_text) and not _CN_NUMBERED_CONSOLIDATED_STMT_RE.match(line_text):
        return True
    if re.search(r"[\.·…]{3,}\s*\d+$", line_text):
        return True
    head_pos = pos
    for _ in range(3):
        if doc.flat[max(0, head_pos - 4) : head_pos].endswith("未經審核"):
            head_pos -= 4
        elif doc.flat[max(0, head_pos - 3) : head_pos].endswith("經審核"):
            head_pos -= 3
        elif doc.flat[max(0, head_pos - 2) : head_pos] in ("中期", "簡明"):
            head_pos -= 2
        else:
            break
    if head_pos > 0 and doc.flat[head_pos - 1] in _PROSE_BEFORE_HINT_CHARS:
        return True
    if needle_len > 0:
        after = doc.flat[pos + needle_len : min(pos + needle_len + 16, len(doc.flat))]
        if _PROSE_AFTER_HINT_RE.match(after):
            return True
    around = doc.flat[max(0, pos - 24) : min(pos + 32, len(doc.flat))]
    if any(tok in around for tok in ("摘要", "概要", "分季度", "主要会计数据", "主要财务指标", "目录")):
        return True
    header = doc.flat[pos : min(pos + 220, len(doc.flat))]
    years = list(dict.fromkeys(_normalize_year_token(y) for y in _CN_YEAR_RE.findall(header)))
    if len(years) >= 4:
        return True
    # Table-of-contents or auditor report listing multiple statement titles right after this heading
    # (real statements carry formatted financial amounts, whereas TOC/auditor lists do not)
    near = doc.flat[pos : min(pos + 140, len(doc.flat))]
    other_stmts = sum(1 for tok in _TOC_OTHER_STATEMENTS if tok in near)
    if other_stmts >= 2 and not re.search(r"\d,\d{3}", near):
        return True
    return False


def _find_anchored_spans(
    doc: _Text,
    section_hints: Sequence[str],
    *,
    window: int = 12000,
    stop_hints_map: Optional[dict[str, tuple[str, ...]]] = None,
    skip_summary: bool = False,
) -> tuple[list[tuple[int, int]], bool]:
    """Return (spans, has_anchor) where `has_anchor` is True iff a statement hint matched."""
    if not section_hints:
        return [(0, len(doc.flat))], False
    flat_lower = doc.flat.lower()
    best_condensed: Optional[list[tuple[int, int]]] = None
    for hint in section_hints:
        spans: list[tuple[int, int]] = []
        non_condensed: list[tuple[int, int]] = []
        is_ascii = hint.isascii()
        hay = flat_lower if is_ascii else doc.flat
        needle = re.sub(r"\s+", "", hint).lower() if is_ascii else hint
        start = 0
        while len(spans) < 40:
            pos = hay.find(needle, start)
            if pos < 0:
                break
            # Do not let "流動負債" match inside "非流動負債"
            if hint == "流動負債" and pos > 0 and doc.flat[pos - 1] == "非":
                start = pos + 1
                continue
            # Do not let short "收益表"/"損益表" match inside a standalone Other Comprehensive Income statement
            if hint in ("收益表", "損益表") and "全面" in doc.flat[max(0, pos - 6) : pos]:
                start = pos + 1
                continue
            if skip_summary and _is_summary_span(doc, pos, len(needle)):
                start = pos + 1
                continue
            end = min(pos + window, len(doc.flat))
            if stop_hints_map and hint in stop_hints_map:
                for stop_h in stop_hints_map[hint]:
                    stop_hay = flat_lower if stop_h.isascii() else doc.flat
                    stop_needle = stop_h.lower() if stop_h.isascii() else stop_h
                    stop_pos = stop_hay.find(stop_needle, pos + len(needle), end)
                    if stop_pos > pos:
                        end = min(end, stop_pos)
            span_start = pos
            # PDF footer-heading layout (e.g. Meituan 2020 puts 綜合收益表 at page bottom before OCI):
            # if the forward window has no cost/gross-profit lines, look back up to 4000 chars for the table.
            if hint in ("綜合收益表", "綜合損益表", "綜合損益及其他全面收益表", "合併損益表"):
                fwd_chunk = doc.flat[pos:end]
                if not any(tok in fwd_chunk for tok in ("銷售成本", "收入成本", "毛利")):
                    back_from = max(0, pos - 4000)
                    back_chunk = doc.flat[back_from:pos]
                    if any(tok in back_chunk for tok in ("銷售成本", "收入成本")):
                        hdr_matches = list(re.finditer(r"截至.{0,16}止年度", back_chunk))
                        if hdr_matches:
                            span_start = back_from + hdr_matches[-1].start()
            spans.append((span_start, end))
            hint_window = doc.flat[max(0, pos - 10) : min(len(doc.flat), pos + len(needle))]
            if "簡明" not in hint_window and "简明" not in hint_window:
                non_condensed.append((span_start, end))
            start = pos + 1
        if non_condensed:
            return non_condensed, True
        if spans and best_condensed is None:
            best_condensed = spans
    if best_condensed is not None:
        return best_condensed, True
    return [(0, len(doc.flat))], False


def _find_section_spans(
    doc: _Text,
    section_hints: Sequence[str],
    *,
    window: int = 12000,
    stop_hints_map: Optional[dict[str, tuple[str, ...]]] = None,
    skip_summary: bool = False,
) -> list[tuple[int, int]]:
    """Return (start_flat, end_flat) spans anchored on the requested statement headings."""
    spans, _has_anchor = _find_anchored_spans(
        doc,
        section_hints,
        window=window,
        stop_hints_map=stop_hints_map,
        skip_summary=skip_summary,
    )
    return spans


def _candidate_windows(
    doc: _Text,
    section_hints: Sequence[str],
    *,
    window: int = 8000,
) -> list[tuple[int, int]]:
    """Windows worth scanning: anchored on section hints when present, else sliding over the doc.

    PDF text extraction frequently drops statement titles (Tencent's 綜合資產負債表 heading is
    lost), so a hint-only scan finds nothing; sliding windows plus a best-hit selection keeps
    the extraction working without silently falling back to 「first number in the document」.
    """
    spans = _find_section_spans(doc, section_hints, window=window, skip_summary=True)
    whole_doc = len(spans) == 1 and spans[0][1] >= len(doc.flat) - 1
    if not whole_doc:
        return [(start, min(start + window, len(doc.flat))) for start, _ in spans[:40]]
    step = max(window // 2, 1)
    return [
        (pos, min(pos + window, len(doc.flat)))
        for pos in range(0, max(len(doc.flat), 1), step)
    ]


def _extract_first_amount(
    line: str,
    label_end: int,
    next_line: Optional[str] = None,
    *,
    relaxed: bool = False,
    col_index: int = 0,
) -> Optional[float]:
    """Extract the `col_index`-th numeric value after a label, rejecting narrative false positives.

    The characters between the label and the first number must be blank, a footnote
    reference (including sub-note markers like `12(a)` or `6(c)(i)`), or a standard CN
    parenthetical sign-convention hint; if real prose intervenes, the match is rejected.
    """
    pat = _NUM_OR_DASH_RE
    tail = line[label_end:]
    while tail:
        stripped = tail.lstrip(" ,，、;；")
        for prefix_re in (_CN_SEC_NOTE_REF_RE, _NOTE_REF_RE, _CN_HINT_PAREN_RE, _ALLOWANCE_PAREN_RE):
            pm = prefix_re.match(stripped)
            if pm:
                stripped = stripped[pm.end() :]
        if stripped == tail:
            break
        tail = stripped
    matches = list(pat.finditer(tail))
    if not matches and next_line is not None:
        tail = next_line
        matches = list(pat.finditer(tail))
    if not matches:
        return None

    # Count how many value tokens belong to this row (before a label/CJK/word boundary)
    row_token_count = 0
    row_scan = 0
    for rm in matches:
        rgap = _CN_SEC_NOTE_REF_RE.sub("", tail[row_scan : rm.start()])
        rgap = _NOTE_REF_RE.sub("", rgap)
        rgap = _CN_HINT_PAREN_RE.sub("", rgap)
        rgap = _ALLOWANCE_PAREN_RE.sub("", rgap)
        rgap = _SUB_NOTE_RE.sub("", rgap)
        if row_token_count > 0 and (len(rgap) > _MAX_VALUE_GAP or _CJK_RE.search(rgap) or re.search(r"[A-Za-z]", rgap)):
            break
        row_token_count += 1
        row_scan = rm.end()

    scan_start = 0
    collected: list[float] = []
    for i, m in enumerate(matches):
        raw_gap = tail[scan_start : m.start()]
        gap = _CN_SEC_NOTE_REF_RE.sub("", raw_gap)
        gap = _NOTE_REF_RE.sub("", gap)
        gap = _CN_HINT_PAREN_RE.sub("", gap)
        gap = _ALLOWANCE_PAREN_RE.sub("", gap)
        gap = _SUB_NOTE_RE.sub("", gap)
        if relaxed:
            # 港股现金流量表科目常把补充说明写在同一行（「購買物業、廠房及設備所付款項 (1,208)」），
            # 放宽中文字符限制，但仍限制间距长度以排除正文句子。
            if len(gap) > 60 or gap.rstrip().endswith(("。", "，")):
                break
        elif len(gap) > _MAX_VALUE_GAP or _CJK_RE.search(gap):
            break
        if _PROSE_UNIT_SUFFIX_RE.match(tail[m.end() : m.end() + 8]):
            if not collected:
                return None
            break
        token = m.group(0).strip()
        if token in ("–", "—", "-", "－"):
            after_dash = tail[m.end() :].lstrip()
            if after_dash and _CJK_RE.match(after_dash[0]):
                if relaxed:
                    scan_start = m.end()
                    continue
                break
            if not collected and col_index == 0:
                if i + 1 < len(matches):
                    between = tail[m.end() : matches[i + 1].start()]
                    if not between.strip() and len(between) <= _MAX_VALUE_GAP:
                        return 0.0
                return None
            collected.append(0.0)
            scan_start = m.end()
            if len(collected) > col_index:
                return collected[col_index]
            continue
        # A bare 4-digit year (「税金及附加 2025 年度」 or next-page header 「資產總額 242,581 2024 2025」) is never an amount.
        if _YEAR_LIKE_RE.match(token):
            if not collected:
                return None
            after_tok = tail[m.end() : m.end() + 16].lstrip()
            first_after = after_tok.split(" ", 1)[0] if after_tok else ""
            if _YEAR_LIKE_RE.match(first_after) or after_tok.startswith(
                ("年", "人民幣", "人民币", "港幣", "港元", "美元", "RMB", "HK$", "USD", "US$")
            ):
                break
        # Footnote index like 「應收賬款 31 49,930」 or multi-note 「收入 5,6 179,127,997」:
        # skip bare 1-2 digit note index(es) only when skipping leaves enough columns for `col_index`
        # (protects legitimate 2-digit amounts like Trip.com 2022 `Income from operations 88 11,324 14,177 1,943`).
        _min_tokens_for_note_skip = (
            (col_index + 1) if (col_index % 2 == 1) else (col_index + 2 if col_index > 0 else 1)
        )
        if (
            not collected
            and i < len(matches) - 1
            and row_token_count > _min_tokens_for_note_skip
            and ((token.isdigit() and len(token) <= 2) or re.match(r"^\d{1,2}(?:,\d{1,2})+$", token))
        ):
            nxt = matches[i + 1].group(0).strip()
            if "," in nxt or "." in nxt or nxt.startswith("(") or nxt.startswith("-") or nxt in ("–", "—", "-", "－"):
                scan_start = m.end()
                continue
        val = _parse_amount_token(token)
        if val is None:
            break
        collected.append(val)
        scan_start = m.end()
        if len(collected) > col_index:
            return collected[col_index]
    return None


def _make_quote(line: str) -> str:
    cleaned = " ".join(line.strip().split())
    if len(cleaned) > 120:
        return cleaned[:120]
    return cleaned


def _find_section_ranges(lines: Sequence[str], section_hints: Sequence[str]) -> list[tuple[int, int]]:
    """Return candidate line ranges preferring sections matching section_hints."""
    if not section_hints:
        return [(0, len(lines))]
    starts: list[int] = []
    for idx, line in enumerate(lines):
        for hint in section_hints:
            if hint in line:
                starts.append(idx)
                break
    if not starts:
        return [(0, len(lines))]
    return [(s, min(len(lines), s + 250)) for s in starts]


def _hit_from_flat(
    doc: _Text,
    flat_pos: int,
    raw_value: float,
    rel_file: str,
    *,
    field_name: str,
    as_shares: bool = False,
    note: Optional[str] = None,
    relax_quote: bool = True,
    is_single_quarter: bool = False,
) -> ExtractionHit:
    line_no = doc.line_of(flat_pos)
    unit_scale = _detect_unit_scale(
        doc.lines,
        line_no,
        dominant_scale=doc.dominant_unit_scale,
    )
    if as_shares or field_name in PER_SHARE_FIELDS:
        value = float(raw_value)
    else:
        value = round((raw_value * unit_scale) / 1e6, 4)
        if field_name in POSITIVE_NORMALIZED_FIELDS:
            value = abs(value)
    source = {
        "tier": "L1",
        "file": rel_file,
        "line": doc.src_line_1based(line_no),
        "quote": doc.quote(flat_pos) if relax_quote else _make_quote(doc.lines[line_no]),
    }
    return ExtractionHit(value_mn=value, source=source, note=note, is_single_quarter=is_single_quarter)


def _extract_cn_field_from_doc(
    doc: _Text,
    field_name: str,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    rule = CN_EXTRACTION_RULES.get(field_name)
    if rule is None:
        return None, f"不支持的 A 股原文抽取字段: {field_name}"
    if not doc.lines:
        return None, f"原文 {rel_file} 为空"

    patterns, section_hints = rule
    anchored = _find_section_spans(
        doc,
        section_hints,
        window=16000,
        stop_hints_map=_CN_STATEMENT_STOP_HINTS,
        skip_summary=True,
    )
    scan_rounds: tuple[list[tuple[int, int]], ...] = (anchored,)

    field_note = _CN_FIELD_NOTES.get(field_name)
    for spans in scan_rounds:
        for span_start, span_end in spans:
            window = doc.flat[span_start:span_end]
            for pat in patterns:
                for m in pat.finditer(window):
                    flat_end = span_start + m.end()
                    stream_pos = doc.stream_pos(flat_end)
                    raw_val = _extract_first_amount(doc.stream[stream_pos : stream_pos + 160], 0)
                    if raw_val is None:
                        continue
                    return (
                        _hit_from_flat(
                            doc,
                            span_start + m.start(),
                            raw_val,
                            rel_file,
                            field_name=field_name,
                            note=field_note,
                        ),
                        None,
                    )

    return None, f"原文 {rel_file} 未匹配到 {field_name} 对应科目行"


def extract_cn_field_from_text(
    text: str,
    field_name: str,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Extract a single CN standard field from filing plain text."""
    return _extract_one_field_from_doc(
        _compact(text.splitlines(), is_markdown=_is_markdown_rel_file(rel_file)),
        "cn",
        field_name,
        rel_file,
    )


_CN_FINANCE_SUB_STOP_RE = re.compile(
    r"加[：:]\s*其他收益|其他收益|资产减值损失|信用减值损失|投资收益|公允价值变动收益|营业利润|三、营业利润"
)
_CN_FIN_SUB_NOTE_ONLY_RE = re.compile(
    r"^(?:\d{1,2}(?:[、,，]\d{1,2})*(?:\([a-z0-9]+\))*|\([a-z0-9]+\)|[一二三四五六七八九十]+[（(]\d+[）)])$",
    re.IGNORECASE,
)
_CN_BUYBACK_ROW_RE = re.compile(r"回购(?:股票|股份)(?:所?支付|支付)?的?(?:金额|现金)?")
_CN_BUYBACK_NOTE_HEAD_RE = re.compile(r"支付的?其他与筹资活动有关的现金")
_CN_BUYBACK_NOTE_STOP_RE = re.compile(
    r"筹资活动产生的各项负债变动情况|收到的其他与筹资|支付的其他与投资|外币货币性项目|其他现金流量"
)
_CN_FIN_SUB_BS_SPECS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("absorbed_deposits", re.compile(r"吸收存款及同业存放")),
    ("lending_funds", re.compile(r"拆出资金(?!净增加)")),
    ("loans_and_advances", re.compile(r"发放贷款和垫款")),
    ("reverse_repo_assets", re.compile(r"买入返售金融资产")),
)
_CN_FIN_SUB_CF_SPECS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("customer_deposits_net", re.compile(r"客户存款和同业存放款项净增加额")),
    ("customer_loans_net", re.compile(r"客户贷款及垫款净增加额")),
    ("central_bank_deposits_net", re.compile(r"存放中央银行和同业款项净增加额")),
    ("interbank_lending_net", re.compile(r"拆出资金净增加额")),
    ("interest_fee_cash_in", re.compile(r"收取利息[、,，]?手续费及佣金的现金")),
    ("interest_fee_cash_out", re.compile(r"支付利息[、,，]?手续费及佣金的现金")),
)
_CN_FIN_SUB_IS_SPECS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fin_sub_interest_income", re.compile(r"(?<!其中[：:])利息收入")),
    ("fin_sub_interest_expense", re.compile(r"(?<!其中[：:])利息支出")),
)
_CN_FIN_SUB_OCF_KEYS: tuple[str, ...] = (
    "customer_deposits_net",
    "customer_loans_net",
    "central_bank_deposits_net",
    "interbank_lending_net",
)


def _cn_row_tokens_with_gaps(
    doc: _Text,
    label_flat_end: int,
    *,
    max_lookahead_lines: int = 10,
) -> tuple[list[tuple[int, float]], int, Optional[int]]:
    """Collect ``(line_idx, parsed_float)`` tokens for one CN table row using source line gaps.

    Returns ``(tokens, label_end_line_idx, next_label_line_idx)``.
    Skips a leading bare 1-2 digit footnote index when followed by a formatted amount or dash.
    """
    end_idx = max(0, label_flat_end - 1)
    label_line = doc.line_of(end_idx)
    stream_end = doc.stream_pos(end_idx)

    # Check inline suffix on the same line after the label
    raw_label_line = doc.lines[label_line] if label_line < len(doc.lines) else ""
    line_char_offset = 0
    if raw_label_line:
        target_ch_pos = end_idx
        non_ws_before = 0
        k = target_ch_pos
        while k > 0 and doc.line_of(k - 1) == label_line:
            non_ws_before += 1
            k -= 1
        seen = 0
        for ci, ch in enumerate(raw_label_line):
            if not ch.isspace():
                if seen == non_ws_before:
                    line_char_offset = ci + 1
                    break
                seen += 1
        else:
            line_char_offset = len(raw_label_line)
    _ = stream_end

    raw_items: list[tuple[int, str]] = []
    next_label_idx: Optional[int] = None

    def _scan_text(txt: str, line_idx: int) -> bool:
        """Scan one line segment; return False to stop scanning further lines."""
        nonlocal next_label_idx
        s = txt.strip()
        if not s:
            return True
        if _CN_FIN_SUB_NOTE_ONLY_RE.match(s) and not raw_items:
            return True
        cleaned = _CN_SEC_NOTE_REF_RE.sub("", s)
        cleaned = _NOTE_REF_RE.sub("", cleaned).strip()
        if not cleaned and not raw_items:
            return True
        if _CJK_RE.search(cleaned) or re.search(r"[A-Za-z]", cleaned):
            next_label_idx = line_idx
            return False
        matches = list(_NUM_OR_DASH_RE.finditer(cleaned))
        if not matches:
            next_label_idx = line_idx
            return False
        for m in matches:
            tok = m.group(0).strip()
            if _YEAR_LIKE_RE.match(tok) and not raw_items:
                next_label_idx = line_idx
                return False
            raw_items.append((line_idx, tok))
        return True

    tail_inline = raw_label_line[line_char_offset:] if line_char_offset < len(raw_label_line) else ""
    if tail_inline.strip():
        if not _scan_text(tail_inline, label_line):
            pass
    if next_label_idx is None:
        stop_line = min(len(doc.lines), label_line + max_lookahead_lines + 1)
        for li in range(label_line + 1, stop_line):
            if not _scan_text(doc.lines[li], li):
                break
            if len(raw_items) >= 4:
                break

    # Drop leading bare 1-2 digit note index when followed by a formatted amount or dash
    if (
        len(raw_items) >= 2
        and raw_items[0][1].isdigit()
        and len(raw_items[0][1]) <= 2
        and (
            "," in raw_items[1][1]
            or "." in raw_items[1][1]
            or raw_items[1][1].startswith(("(", "-"))
            or raw_items[1][1] in ("–", "—", "-", "－")
        )
    ):
        raw_items = raw_items[1:]

    tokens: list[tuple[int, float]] = []
    for li, tok in raw_items:
        if tok in ("–", "—", "-", "－"):
            tokens.append((li, 0.0))
            continue
        val = _parse_amount_token(tok)
        if val is None:
            break
        tokens.append((li, val))
    return tokens, label_line, next_label_idx


def _cn_single_token_gaps(
    doc: _Text,
    label_line: int,
    val_line: int,
    next_label_idx: Optional[int],
) -> tuple[int, int]:
    """Return ``(gap_before, gap_after)`` in original source lines for a single-value cell."""
    src = doc.src_lines
    def _sl(idx: int) -> int:
        return src[idx] if 0 <= idx < len(src) else idx
    gap_before = max(0, _sl(val_line) - _sl(label_line) - 1)
    gap_after = max(0, _sl(next_label_idx) - _sl(val_line) - 1) if next_label_idx is not None else 0
    return gap_before, gap_after


def _extract_cn_finance_subitem_from_doc(
    doc: _Text,
    field_name: str,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Extract CN ``interest_expense`` / ``interest_income`` strictly inside 财务费用 sub-section."""
    if not doc.lines:
        return None, f"原文 {rel_file} 为空"
    sub_pat = (
        re.compile(r"其中[：:]\s*利息费用")
        if field_name == "interest_expense"
        else re.compile(r"利息收入")
    )
    spans = _find_section_spans(
        doc,
        _CN_INCOME_HINTS,
        window=16000,
        stop_hints_map=_CN_STATEMENT_STOP_HINTS,
        skip_summary=True,
    )
    for span_start, span_end in spans:
        window = doc.flat[span_start:span_end]
        for fm in re.finditer(r"财务费用", window):
            sub_start = span_start + fm.end()
            sub_tail = doc.flat[sub_start : min(span_end, sub_start + 800)]
            stop_m = _CN_FINANCE_SUB_STOP_RE.search(sub_tail)
            sub_end = sub_start + stop_m.start() if stop_m else min(span_end, sub_start + 800)
            sub_text = doc.flat[sub_start:sub_end]
            m = sub_pat.search(sub_text)
            if not m:
                continue
            label_start = sub_start + m.start()
            label_end = sub_start + m.end()
            tokens, label_line, next_label_idx = _cn_row_tokens_with_gaps(doc, label_end)
            if not tokens:
                return (
                    _hit_from_flat(
                        doc,
                        label_start,
                        0.0,
                        rel_file,
                        field_name=field_name,
                        note="财务费用附列项本期与上期均为空白，确认 0.0",
                    ),
                    None,
                )
            if len(tokens) == 1:
                val_line, val = tokens[0]
                gap_before, gap_after = _cn_single_token_gaps(doc, label_line, val_line, next_label_idx)
                if gap_before >= 2 and gap_after == 0:
                    return (
                        _hit_from_flat(
                            doc,
                            label_start,
                            0.0,
                            rel_file,
                            field_name=field_name,
                            note="单值位于上期列（空行间隔推断），本期确认 0.0",
                        ),
                        None,
                    )
                return _hit_from_flat(doc, label_start, val, rel_file, field_name=field_name), None
            return _hit_from_flat(doc, label_start, tokens[0][1], rel_file, field_name=field_name), None

    return None, f"原文 {rel_file} 合并利润表财务费用附列项未匹配到 {field_name}"


def _extract_cn_buyback_from_doc(
    doc: _Text,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Extract CN ``buyback_paid`` from main CF statement first, else 支付的其他与筹资活动有关的现金 note."""
    hit, _reason = _extract_cn_field_from_doc(doc, "buyback_paid", rel_file)
    if hit is not None:
        return hit, None
    if not doc.lines:
        return None, f"原文 {rel_file} 为空"

    flat = doc.flat
    for hm in _CN_BUYBACK_NOTE_HEAD_RE.finditer(flat):
        head_after = flat[hm.end() : hm.end() + 40]
        if "√适用" not in head_after or ("□适用" in head_after and head_after.find("□适用") < head_after.find("√适用")):
            if "不适用" in head_after and "√适用" not in head_after:
                continue
            if "√适用" not in head_after:
                continue
        tbl_start = hm.end()
        tbl_chunk = flat[tbl_start : tbl_start + 1600]
        stop_m = _CN_BUYBACK_NOTE_STOP_RE.search(tbl_chunk)
        total_m = re.search(r"合计", tbl_chunk[: stop_m.start()] if stop_m else tbl_chunk)
        if total_m is None:
            continue
        tbl_end = tbl_start + total_m.start()
        tbl_body = flat[tbl_start:tbl_end]

        # Extract total current-column amount when available to verify single-token buyback alignment
        total_curr: Optional[float] = None
        tot_tokens, _, _ = _cn_row_tokens_with_gaps(doc, tbl_start + total_m.end())
        if tot_tokens:
            total_curr = tot_tokens[0][1]

        bb_m = _CN_BUYBACK_ROW_RE.search(tbl_body)
        if bb_m is None:
            return (
                _hit_from_flat(
                    doc,
                    hm.start(),
                    0.0,
                    rel_file,
                    field_name="buyback_paid",
                    note="支付的其他与筹资活动有关的现金附注无回购项，确认 0.0",
                ),
                None,
            )

        bb_start = tbl_start + bb_m.start()
        bb_end = tbl_start + bb_m.end()
        tokens, label_line, next_label_idx = _cn_row_tokens_with_gaps(doc, bb_end)
        if not tokens:
            return (
                _hit_from_flat(
                    doc,
                    bb_start,
                    0.0,
                    rel_file,
                    field_name="buyback_paid",
                    note="附注回购行当期空白，确认 0.0",
                ),
                None,
            )
        if len(tokens) == 1:
            val_line, val = tokens[0]
            gap_before, gap_after = _cn_single_token_gaps(doc, label_line, val_line, next_label_idx)
            if gap_before >= 2 and gap_after == 0:
                return (
                    _hit_from_flat(
                        doc,
                        bb_start,
                        0.0,
                        rel_file,
                        field_name="buyback_paid",
                        note="附注回购行单值位于上期列（空行间隔推断），本期确认 0.0",
                    ),
                    None,
                )
            if total_curr is not None and gap_before == 0 and gap_after == 0:
                # Reconcile sibling rows against 本期合计 when blank cells were stripped
                other_sum = 0.0
                other_ok = True
                cur_line = doc.line_of(tbl_start)
                bb_line = doc.line_of(bb_start)
                tot_line = doc.line_of(tbl_start + total_m.start())
                li = cur_line
                while li < tot_line:
                    if li == bb_line:
                        li = (next_label_idx if next_label_idx is not None else li + 1)
                        continue
                    s = doc.lines[li].strip()
                    if s and _CJK_RE.search(s) and not any(
                        kw in s for kw in ("单位", "币种", "项目", "本期发生额", "上期发生额", "适用")
                    ):
                        nums_here: list[float] = []
                        j = li + 1
                        while j < tot_line:
                            sj = doc.lines[j].strip()
                            if not sj:
                                j += 1
                                continue
                            if _CJK_RE.search(sj):
                                break
                            for mm in _NUM_OR_DASH_RE.finditer(sj):
                                tk = mm.group(0).strip()
                                v = 0.0 if tk in ("–", "—", "-", "－") else _parse_amount_token(tk)
                                if v is not None:
                                    nums_here.append(v)
                            j += 1
                        if len(nums_here) >= 2:
                            other_sum += nums_here[0]
                        elif len(nums_here) == 1:
                            other_ok = False
                        li = j
                        continue
                    li += 1
                if other_ok and abs(other_sum - total_curr) <= 1.0 and val > 1.0:
                    return (
                        _hit_from_flat(
                            doc,
                            bb_start,
                            0.0,
                            rel_file,
                            field_name="buyback_paid",
                            note="附注其余项之和已等于本期合计，回购单值归属上期列，本期确认 0.0",
                        ),
                        None,
                    )
            return (
                _hit_from_flat(
                    doc,
                    bb_start,
                    val,
                    rel_file,
                    field_name="buyback_paid",
                    note="A股现金流量表附注「支付的其他与筹资活动有关的现金」",
                ),
                None,
            )
        return (
            _hit_from_flat(
                doc,
                bb_start,
                tokens[0][1],
                rel_file,
                field_name="buyback_paid",
                note="A股现金流量表附注「支付的其他与筹资活动有关的现金」",
            ),
            None,
        )

    return None, f"原文 {rel_file} 未披露回购现金流或对应附注表"


def _extract_cn_fin_sub_from_doc(
    doc: _Text,
    rel_file: str,
    currency: str = "CNY",
) -> Optional[dict[str, Any]]:
    """Extract signed CN financial-subsidiary supplemental items from consolidated statements."""
    if not doc.lines:
        return None
    values: dict[str, float] = {}
    sources: dict[str, dict[str, Any]] = {}

    def _record_signed(key: str, label_start: int, raw_val: float) -> None:
        line_no = doc.line_of(label_start)
        unit_scale = _detect_unit_scale(
            doc.lines,
            line_no,
            dominant_scale=doc.dominant_unit_scale,
        )
        values[key] = round((raw_val * unit_scale) / 1e6, 4)
        sources[key] = {
            "tier": "L1",
            "file": rel_file,
            "line": doc.src_line_1based(line_no),
            "quote": doc.quote(label_start),
        }

    def _scan_section(
        hints: tuple[str, ...],
        specs: tuple[tuple[str, re.Pattern[str]], ...],
        *,
        stop_before_finance_expense: bool = False,
    ) -> bool:
        spans = _find_section_spans(
            doc,
            hints,
            window=16000,
            stop_hints_map=_CN_STATEMENT_STOP_HINTS,
            skip_summary=True,
        )
        has_anchor = not (len(spans) == 1 and spans[0][0] == 0 and spans[0][1] >= len(doc.flat) - 1)
        if not has_anchor:
            return False
        for span_start, span_end in spans:
            eff_end = span_end
            if stop_before_finance_expense:
                fm = re.search(r"财务费用", doc.flat[span_start:span_end])
                if fm:
                    eff_end = span_start + fm.start()
            window = doc.flat[span_start:eff_end]
            for key, pat in specs:
                if key in values:
                    continue
                m = pat.search(window)
                if not m:
                    continue
                label_start = span_start + m.start()
                label_end = span_start + m.end()
                tokens, label_line, next_label_idx = _cn_row_tokens_with_gaps(doc, label_end)
                if not tokens:
                    continue
                if len(tokens) == 1:
                    val_line, val = tokens[0]
                    gap_before, gap_after = _cn_single_token_gaps(doc, label_line, val_line, next_label_idx)
                    # Reject ambiguous single-value cells on 2-column statements
                    # (e.g. Moutai 2026Q3 买入返售金融资产 where blank cells were stripped or val is prior-col)
                    if (gap_before >= 2 and gap_after == 0) or (gap_before == 0 and gap_after == 0):
                        continue
                    _record_signed(key, label_start, val)
                else:
                    _record_signed(key, label_start, tokens[0][1])
        return True

    _scan_section(_CN_BALANCE_HINTS, _CN_FIN_SUB_BS_SPECS)
    has_cf = _scan_section(_CN_CASHFLOW_HINTS, _CN_FIN_SUB_CF_SPECS)
    _scan_section(_CN_INCOME_HINTS, _CN_FIN_SUB_IS_SPECS, stop_before_finance_expense=True)

    if not values:
        return None
    if has_cf:
        for k in _CN_FIN_SUB_OCF_KEYS:
            values.setdefault(k, 0.0)
    out: dict[str, Any] = {"unit": f"{currency.upper()}_mn"}
    out.update(values)
    out["sources"] = sources
    return out


def _is_multi_year_row(doc: _Text, flat_pos: int) -> bool:
    """Return True if the source line at `flat_pos` carries >= 5 formatted amounts (5-year summary row)."""
    line_no = doc.line_of(flat_pos)
    raw_line = doc.lines[line_no] if line_no < len(doc.lines) else ""
    nums = _NUM_RE.findall(raw_line)
    formatted = [t for t in nums if "," in t or "." in t]
    return len(formatted) >= 5


# Statements that print a section subtotal as a bare number line (Tencent: the
# current-asset block ends with 「595,460 496,180」 and no 「流動資產合計」 label) need a
# structural fallback: take the last all-numeric line before the next section header.
_HK_SECTION_TOTAL_SPECS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "current_assets": (("流動資產",), ("流動負債", "非流動資產", "資產總額", "總資產", "總流動負債", "總非流動負債", "權益")),
    "current_liabilities": (("流動負債",), ("非流動負債", "負債總額", "總負債", "總非流動負債", "權益", "資產總額", "總資產")),
    "non_current_assets": (("非流動資產",), ("流動資產", "總流動資產", "資產總額", "總資產", "權益")),
    "non_current_liabilities": (("非流動負債",), ("流動負債", "總流動負債", "負債總額", "總負債", "權益")),
}

_NUMERIC_LINE_RE = re.compile(r"^[\s\d,\.\(\)\-–]+$")


def _numeric_tokens(line: str) -> list[str]:
    if not line or not _NUMERIC_LINE_RE.match(line):
        return []
    return _NUM_RE.findall(line)


_HK_UNTITLED_IS_HDR_RE = re.compile(
    r"(?:截至(?:\d{4}年\d{1,2}月\d{1,2}日|以下日期)止[3三6六9九]個月|ThreeMonthsEnded)",
    re.IGNORECASE,
)
_HK_UNTITLED_IS_REV_RE = re.compile(
    r"淨營業收入|凈營業收入|收入合計|淨收入|凈收入|Totalnetrevenues?|Netrevenues?",
    re.IGNORECASE,
)
_HK_UNTITLED_IS_COST_RE = re.compile(
    r"營業成本|銷售成本|收入成本|Costofrevenues?",
    re.IGNORECASE,
)
_HK_UNTITLED_IS_STOP_RE = re.compile(
    r"未經審核採用公認會計準則|採用公認會計準則|UnauditedReconciliation|ReconciliationBetween|ReconciliationOf|綜合資產負債表|附註",
    re.IGNORECASE,
)
_HK_UNTITLED_BS_START_RE = re.compile(r"流動資產|Currentassets", re.IGNORECASE)
_HK_UNTITLED_BS_ASSETS_RE = re.compile(r"資產總額|總資產|Totalassets", re.IGNORECASE)
_HK_UNTITLED_BS_LIAB_RE = re.compile(r"流動負債|負債總額|Totalliabilities", re.IGNORECASE)
_HK_UNTITLED_BS_STOP_RE = re.compile(
    r"未經審核綜合利潤|綜合利潤|截至(?:\d{4}年\d{1,2}月\d{1,2}日|以下日期)止[3三6六9九]個月|ThreeMonthsEnded|綜合股東權益|綜合現金流量|Reconciliation",
    re.IGNORECASE,
)
_HK_CCY_COL_TOKEN_RE = re.compile(
    r"(人民幣|人民币|\bRMB\b)|(港幣|港元|HK\$|\bHKD\b)|(美元|US\$|\bUSD\b)",
    re.IGNORECASE,
)
_HK_MONTH_MAP: dict[str, int] = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
_HK_DATE_COL_RE = re.compile(
    r"((?:20\d{2}|二零[零〇一二三四五六七八九]{2}))\s*年\s*(\d{1,2})\s*月"
    r"|(?:(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s*(20\d{2}))"
    r"|(?<!\d)(20\d{2})(?!\d)",
    re.IGNORECASE,
)
_HK_3M_HDR_RE = re.compile(r"止\s*[3三]\s*[個个]月|three\s+months?\s+ended", re.IGNORECASE)
_HK_LONGER_HDR_RE = re.compile(
    r"止\s*(?:[6六9九]|12|十二)\s*[個个]月|止年度|six\s+months?\s+ended|nine\s+months?\s+ended|years?\s+ended|twelve\s+months?\s+ended",
    re.IGNORECASE,
)
_HK_DATA_LINE_RE = re.compile(r"(?:\(\s*\d[\d,]*(?:\.\d+)?\s*\)|\d{1,3}(?:,\d{3})+|\d+\.\d+)")
_HK_TITLE_LINE_RE = re.compile(
    r"除股份及每股|除百分比|in\s+millions|consolidated\s+(?:balance|statements?)|綜合(?:利潤|損益|收益|資產負債|現金流量|財務狀況)|未經審核|limited$",
    re.IGNORECASE,
)


def _find_hk_statement_spans(
    doc: _Text,
    section_hints: Sequence[str],
    *,
    window: int = 12000,
) -> tuple[list[tuple[int, int]], bool]:
    """Find HK statement spans, falling back to untitled-table detection when MinerU drops page headers."""
    anchored, has_anchor = _find_anchored_spans(
        doc,
        section_hints,
        window=window,
        stop_hints_map=_HK_STATEMENT_STOP_HINTS,
        skip_summary=True,
    )
    if has_anchor:
        return anchored, True

    if section_hints is _HK_INCOME_HINTS:
        spans: list[tuple[int, int]] = []
        for m in _HK_UNTITLED_IS_HDR_RE.finditer(doc.flat):
            ln_no = doc.line_of(m.start())
            ln_txt = doc.lines[ln_no].strip() if ln_no < len(doc.lines) else ""
            if any(p in ln_txt for p in ("。", "；", "中期報告", "業績公告")):
                continue
            before = doc.flat[max(0, m.start() - 120) : m.start()]
            if any(tok in before for tok in ("對賬", "調節", "非公認會計準則")) or "reconciliation" in before.lower():
                continue
            probe_end = min(len(doc.flat), m.start() + 1500)
            probe = doc.flat[m.start() : probe_end]
            if not (
                _HK_UNTITLED_IS_REV_RE.search(probe)
                and _HK_UNTITLED_IS_COST_RE.search(probe)
                and re.search(r"\d,\d{3}", probe)
            ):
                continue
            end = min(len(doc.flat), m.start() + window)
            stop_m = _HK_UNTITLED_IS_STOP_RE.search(doc.flat, m.end(), end)
            if stop_m:
                end = stop_m.start()
            spans.append((m.start(), end))
            if len(spans) >= 4:
                break
        if spans:
            return spans, True

    if section_hints is _HK_BALANCE_HINTS:
        spans = []
        for m in _HK_UNTITLED_BS_START_RE.finditer(doc.flat):
            probe_end = min(len(doc.flat), m.start() + 3000)
            probe = doc.flat[m.start() : probe_end]
            if not (_HK_UNTITLED_BS_ASSETS_RE.search(probe) and _HK_UNTITLED_BS_LIAB_RE.search(probe)):
                continue
            # Back up up to 4 lines to include the column date/currency header row above 流動資產
            cur_line = doc.line_of(m.start())
            hdr_line = cur_line
            for back in range(cur_line - 1, max(-1, cur_line - 5), -1):
                bt = doc.lines[back].strip()
                if not bt:
                    continue
                if any(tok in bt for tok in ("20", "人民幣", "人民币", "RMB", "港幣", "港元", "美元", "USD", "ASSETS")):
                    hdr_line = back
                elif len(bt) > 60 or any(tok in bt for tok in ("。", "電郵", "聯繫")):
                    break
            span_start = m.start()
            if hdr_line < cur_line:
                # Find the flat offset matching hdr_line via binary search on doc.flat_line
                lo, hi = 0, m.start()
                while lo < hi:
                    mid = (lo + hi) // 2
                    if doc.flat_line[mid] < hdr_line:
                        lo = mid + 1
                    else:
                        hi = mid
                span_start = lo
            end = min(len(doc.flat), m.start() + window)
            stop_m = _HK_UNTITLED_BS_STOP_RE.search(doc.flat, m.end(), end)
            if stop_m:
                end = stop_m.start()
            spans.append((span_start, end))
            if len(spans) >= 4:
                break
        if spans:
            return spans, True

    return anchored, False


def _extract_col_dates(text: str) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for m in _HK_DATE_COL_RE.finditer(text):
        if m.group(1) and m.group(2):
            yr = int(m.group(1).translate(_CN_DIGIT_TRANS))
            mo = int(m.group(2))
            out.append((yr, mo))
        elif m.group(3) and m.group(4):
            mo = _HK_MONTH_MAP[m.group(3).lower()]
            yr = int(m.group(4))
            out.append((yr, mo))
        elif m.group(5):
            out.append((int(m.group(5)), 12))
    return out


def _extract_col_currencies(text: str) -> list[str]:
    out: list[str] = []
    for m in _HK_CCY_COL_TOKEN_RE.finditer(text):
        if m.group(1):
            out.append("CNY")
        elif m.group(2):
            out.append("HKD")
        elif m.group(3):
            out.append("USD")
    return out


def _col_plan_from_header_lines(
    hdr_lines: Sequence[str],
    *,
    is_income: bool,
    window_fallback: str = "",
) -> tuple[int, bool]:
    col_lines: list[str] = []
    for ln in hdr_lines:
        s = ln.strip()
        if not s:
            continue
        # Skip statement title lines and unit-only parentheticals like `(除股份及每股數據外，以百萬元列示)`
        if _HK_TITLE_LINE_RE.search(s) and not _HK_CCY_COL_TOKEN_RE.search(s) and not re.search(r"stop|止\s*[3三6六9九]|months?\s+ended", s, re.I):
            continue
        if re.match(r"^[（(].*(?:除股份|in\s+millions|以百萬元列示).*[）)]$", s, re.I):
            continue
        col_lines.append(s)

    hdr_joined = "\n".join(col_lines) if col_lines else "\n".join(hdr_lines)
    if is_income:
        has_3m = bool(_HK_3M_HDR_RE.search(hdr_joined))
        has_longer = bool(_HK_LONGER_HDR_RE.search(hdr_joined))
        is_3m_only = bool(has_3m and not has_longer)
    else:
        is_3m_only = False

    ccys = _extract_col_currencies(hdr_joined)
    dates = _extract_col_dates(hdr_joined)
    if len(ccys) >= 3 and ccys[-1] == "USD" and ccys[0] != "USD":
        non_usd_dates = dates[: len(ccys) - 1] if len(dates) >= len(ccys) else dates
        is_asc = (
            len(non_usd_dates) >= 2
            and non_usd_dates[0] <= non_usd_dates[-1]
            and any(non_usd_dates[i] < non_usd_dates[i + 1] for i in range(len(non_usd_dates) - 1))
        )
        if is_asc:
            return len(ccys) - 2, is_3m_only

    if is_income:
        cum_idx = _hk_cumulative_col_index(window_fallback or hdr_joined)
        if cum_idx > 0:
            return cum_idx, is_3m_only

    for ln in col_lines:
        ln_dates = _extract_col_dates(ln)
        if 2 <= len(ln_dates) <= 3:
            if all(ln_dates[i] < ln_dates[i + 1] for i in range(len(ln_dates) - 1)):
                return len(ln_dates) - 1, is_3m_only
    return 0, is_3m_only


def _hk_statement_col_plan(
    doc: _Text,
    span_start: int,
    span_end: int,
    *,
    is_income: bool,
) -> tuple[int, bool]:
    """Return (col_index, is_3m_only) for an HK statement span."""
    line_from = doc.line_of(span_start)
    line_to = min(doc.line_of(span_end), line_from + 28, len(doc.lines) - 1)
    hdr_lines: list[str] = []
    for idx in range(line_from, line_to + 1):
        s = doc.lines[idx].strip()
        if not s:
            continue
        # Stop at the first actual financial data line (formatted amount that isn't a pure header/date line)
        if idx > line_from and _HK_DATA_LINE_RE.search(s) and not re.search(
            r"截至|止\s*[3三6六9九]|months?\s+ended|人民幣|人民币|美元|港幣|港元|\bRMB\b|\bUSD\b|million|thousand",
            s,
            re.I,
        ):
            break
        hdr_lines.append(s)
    return _col_plan_from_header_lines(
        hdr_lines,
        is_income=is_income,
        window_fallback=doc.flat[span_start : min(span_end, span_start + 350)],
    )


_HK_PAGE_BREAK_NEIGHBOR_RE = re.compile(
    r"年報|中期報告|季報|業績公告|有限公司|綜合財務狀況表|簡明綜合財務狀況表|綜合資產負債表|簡明綜合資產負債表|財務狀況表|於二零|於20\d{2}|未經審核|經審核|人民幣百萬元|人民幣千元|港幣百萬元|港元百萬元"
)
_HK_BS_HEADER_META_RE = re.compile(
    r"年報|中期報告|季報|業績公告|有限公司|綜合財務狀況表|簡明綜合財務狀況表|綜合資產負債表|簡明綜合資產負債表|財務狀況表|於二零|於20\d{2}|於(?:十?[一二]|三|六|九)月|未經審核|經審核|附註|人民幣|港幣|港元|美元|百萬元|千元|（百萬元）|\(百萬元\)|^(?:二零[零〇一二三四五六七八九]{2}|20\d{2})年?$|^(?:十?[一二]|三|六|九)月(?:三十一?|二十[一-九])日$"
)
_HK_NOTE_REF_ONLY_RE = re.compile(
    r"^\d{1,2}(?:\.\d+)?(?:\([a-z0-9]+\))*(?:\s*[,、]\s*\d{1,2}(?:\.\d+)?(?:\([a-z0-9]+\))*)*$",
    re.I,
)
_HK_BARE_PAGE_NUM_RE = re.compile(r"^\d{1,4}$")
_HK_PCT_TABLE_HDR_RE = re.compile(
    r"(?:人民幣|人民币|港幣|港元|美元|RMB|HK\$|US\$|USD)\s*[%％]",
    re.IGNORECASE,
)


def _is_page_number_line(lines: Sequence[str], idx: int) -> bool:
    """Return True if `lines[idx]` is a bare page number adjacent to running/page-break headers."""
    s = lines[idx].strip()
    if not _HK_BARE_PAGE_NUM_RE.match(s):
        return False
    val = int(s)
    if val < 1 or val > 2000:
        return False
    if idx > 0 and _numeric_tokens(lines[idx - 1].strip()):
        return False
    if idx + 1 < len(lines) and _numeric_tokens(lines[idx + 1].strip()):
        return False
    nearby_nonempty: list[str] = []
    for direction in (-1, 1):
        found = 0
        for step in range(1, 5):
            pos = idx + direction * step
            if pos < 0 or pos >= len(lines):
                break
            st = lines[pos].strip()
            if not st:
                continue
            nearby_nonempty.append(st)
            found += 1
            if found >= 2:
                break
    return any(_HK_PAGE_BREAK_NEIGHBOR_RE.search(st) for st in nearby_nonempty)


def _is_year_header_block(lines: Sequence[str], block: Sequence[tuple[int, str]]) -> bool:
    """Return True if a pure-numeric block represents calendar year column headers (e.g. 2025 / 2024)."""
    if not block:
        return False
    if not all(_YEAR_LIKE_RE.match(tok.strip()) for _ln, tok in block):
        return False
    years = [int(tok.strip()) for _ln, tok in block]
    if any(abs(years[k] - years[k + 1]) == 1 for k in range(len(years) - 1)):
        return True
    lo = max(0, block[0][0] - 4)
    hi = min(len(lines), block[-1][0] + 5)
    window = "\n".join(lines[lo:hi])
    return bool(re.search(r"百萬元|千元|附註|綜合財務狀況表|綜合資產負債表", window))


def _prev_has_num_or_dash(lines: Sequence[str], before_idx: int) -> bool:
    """Return True if the nearest non-empty, non-note-ref line before `before_idx` carries a digit or dash."""
    for pos in range(before_idx - 1, max(-1, before_idx - 10), -1):
        st = lines[pos].strip()
        if not st or _HK_NOTE_REF_ONLY_RE.match(st):
            continue
        return bool(_NUM_RE.search(st) or st in ("–", "—", "-", "－"))
    return False


def _extract_hk_section_total_from_doc(
    doc: _Text,
    field_name: str,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Take a balance-sheet section subtotal from the layout (no label on the total line)."""
    spec = _HK_SECTION_TOTAL_SPECS.get(field_name)
    if spec is None:
        return None, None
    header_hints, stop_hints = spec
    if not doc.lines:
        return None, f"原文 {rel_file} 为空"

    spans, _has_anchor = _find_hk_statement_spans(doc, _HK_BALANCE_HINTS)
    for span_start, span_end in spans:
        col_index, _ = _hk_statement_col_plan(doc, span_start, span_end, is_income=False)
        line_from = doc.line_of(span_start)
        line_to = min(doc.line_of(span_end), len(doc.lines) - 1)

        header_idx: Optional[int] = None
        for idx in range(line_from, line_to + 1):
            stripped = doc.lines[idx].strip()
            if any(stripped == hint or stripped.startswith(hint) for hint in header_hints):
                if _numeric_tokens(stripped):  # a labelled total, handled by the label rules
                    continue
                header_idx = idx
                break
        if header_idx is None:
            continue

        blocks: list[list[tuple[int, str]]] = []
        cur_block: list[tuple[int, str]] = []
        seen_item_label = False

        def _flush_block() -> None:
            nonlocal cur_block
            if cur_block:
                blocks.append(cur_block)
                cur_block = []

        for idx in range(header_idx + 1, min(header_idx + 160, len(doc.lines))):
            stripped = doc.lines[idx].strip()
            if not stripped:
                _flush_block()
                continue
            if any(stripped.startswith(hint) for hint in stop_hints):
                _flush_block()
                break
            if _is_page_number_line(doc.lines, idx):
                _flush_block()
                continue
            tokens = _numeric_tokens(stripped)
            if not tokens:
                _flush_block()
                if not _HK_NOTE_REF_ONLY_RE.match(stripped) and not _HK_BS_HEADER_META_RE.search(stripped):
                    seen_item_label = True
                continue
            if _HK_NOTE_REF_ONLY_RE.match(stripped) and not stripped.isdigit():
                _flush_block()
                continue
            if len(tokens) >= 2:
                _flush_block()
                blocks.append([(idx, t) for t in tokens])
            else:
                cur_block.append((idx, tokens[0]))
        _flush_block()

        if not seen_item_label or not blocks:
            continue

        valid_blocks: list[list[tuple[int, str]]] = []
        for blk in blocks:
            if _is_year_header_block(doc.lines, blk):
                continue
            if all(abs(_parse_amount_token(t) or 0.0) < 100 for _ln, t in blk):
                continue
            valid_blocks.append(blk)
        if not valid_blocks:
            continue

        norm_blocks: list[list[tuple[int, str]]] = []
        for blk in valid_blocks:
            cand_blk = blk
            if (
                len(cand_blk) >= 3
                and re.fullmatch(r"\d{1,2}", cand_blk[0][1].strip())
                and not _prev_has_num_or_dash(doc.lines, cand_blk[0][0])
                and any("," in t or abs(_parse_amount_token(t) or 0.0) >= 100 for _ln, t in cand_blk[1:])
            ):
                cand_blk = cand_blk[1:]
            norm_blocks.append(cand_blk)
        valid_blocks = norm_blocks

        col_counts: dict[int, int] = {}
        for blk in valid_blocks:
            if 2 <= len(blk) <= 4:
                col_counts[len(blk)] = col_counts.get(len(blk), 0) + 1
        if col_counts:
            expected_cols = max(col_counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
        else:
            expected_cols = max(2, col_index + 1)

        chosen: Optional[tuple[int, str]] = None
        for blk in reversed(valid_blocks):
            cand = blk
            if (
                expected_cols in (2, 3, 4)
                and len(cand) == 2 * expected_cols
                and not _prev_has_num_or_dash(doc.lines, cand[0][0])
            ):
                cand = cand[-expected_cols:]
            elif len(cand) >= 5:
                continue
            elif not _prev_has_num_or_dash(doc.lines, cand[0][0]):
                continue
            picked_idx, picked_tok = cand[col_index] if col_index < len(cand) else cand[0]
            raw_val = _parse_amount_token(picked_tok)
            if raw_val is None or abs(raw_val) < 100:
                continue
            chosen = (picked_idx, picked_tok)
            break
        if chosen is None:
            continue

        picked_idx, picked_tok = chosen
        raw_val = _parse_amount_token(picked_tok)
        if raw_val is None:
            continue
        unit_scale = _detect_unit_scale(
            doc.lines,
            picked_idx,
            dominant_scale=doc.dominant_unit_scale,
        )
        value_mn = abs(round((raw_val * unit_scale) / 1e6, 4))
        src_l = doc.src_line_1based(picked_idx)
        source = {
            "tier": "L1",
            "file": rel_file,
            "line": src_l,
            "quote": _make_quote(doc.lines[picked_idx]),
        }
        note = (
            f"资产负债表小节合计（原表无科目名，取「{header_hints[0]}」段内合计行 "
            f"L{src_l}）"
        )
        return ExtractionHit(value_mn=value_mn, source=source, note=note), None

    return None, f"原文 {rel_file} 未在「{header_hints[0]}」段内找到小计行"


def _hk_cumulative_col_index(window: str) -> int:
    """Return 2 when an HK condensed income statement puts [3M, 3M] before [6M/9M, 6M/9M], else 0."""
    header = window[:350]
    pos_3m = -1
    for tok in ("三個月", "三个月"):
        p = header.find(tok)
        if p >= 0:
            pos_3m = p if pos_3m < 0 else min(pos_3m, p)
    if pos_3m < 0:
        return 0
    pos_cum = -1
    for tok in ("六個月", "六个月", "九個月", "九个月"):
        p = header.find(tok)
        if p >= 0:
            pos_cum = p if pos_cum < 0 else min(pos_cum, p)
    if pos_cum > pos_3m:
        return 2
    return 0


def _extract_hk_revenue_subtotal_from_span(
    doc: _Text,
    span_start: int,
    span_end: int,
    rel_file: str,
    field_name: str,
    col_index: int,
    *,
    col_offset: int = 0,
) -> Optional[ExtractionHit]:
    """Handle Tencent-style HK income statements where `收入` is an un-numbered header followed by segment rows and a bare total row before `收入成本`/`銷售成本`."""
    line_from = doc.line_of(span_start)
    line_to = min(doc.line_of(span_end), len(doc.lines) - 1)
    rev_idx: Optional[int] = None
    cost_idx: Optional[int] = None
    for idx in range(line_from, line_to + 1):
        s = doc.lines[idx].strip()
        if rev_idx is None and s == "收入":
            rev_idx = idx
            continue
        if rev_idx is not None and (s.startswith("收入成本") or s.startswith("銷售成本")):
            cost_idx = idx
            break
        if rev_idx is not None and idx - rev_idx > 30:
            break
    if rev_idx is None or cost_idx is None:
        return None

    # Collect trailing numeric-only lines right before cost_idx (after the last CJK sub-row).
    tail_lines: list[int] = []
    for idx in range(cost_idx - 1, rev_idx, -1):
        s = doc.lines[idx].strip()
        if not s:
            continue
        if _CJK_RE.search(s):
            break
        tail_lines.append(idx)
    if not tail_lines:
        return None
    tail_lines.reverse()
    joined = " ".join(doc.lines[i].strip() for i in tail_lines)
    expected_cols = 4 if col_index == 2 else 2
    formatted_vals: list[float] = []
    for tok in _NUM_RE.findall(joined):
        s = tok.strip()
        if "," not in s and "." not in s and s.isdigit() and len(s) <= 2:
            continue
        val = _parse_amount_token(s)
        if val is not None:
            formatted_vals.append(val)
    if len(formatted_vals) >= expected_cols:
        raw_val: Optional[float] = formatted_vals[-1] if col_offset == 1 else formatted_vals[-2]
    else:
        raw_val = _extract_first_amount(joined, 0, col_index=col_index + col_offset)
    if raw_val is None or abs(raw_val) < 100:
        return None
    anchor_idx = tail_lines[0] if len(tail_lines) == 1 else tail_lines[min(1, len(tail_lines) - 1)]
    unit_scale = _detect_unit_scale(
        doc.lines,
        anchor_idx,
        dominant_scale=doc.dominant_unit_scale,
    )
    value_mn = abs(round((raw_val * unit_scale) / 1e6, 4))
    source = {
        "tier": "L1",
        "file": rel_file,
        "line": doc.src_line_1based(anchor_idx),
        "quote": _make_quote(joined),
    }
    note = "综合收益表分部汇总后收入合计行（比较列）" if col_offset == 1 else "综合收益表分部汇总后收入合计行"
    return ExtractionHit(value_mn=value_mn, source=source, note=note)


_HK_DUAL_CCY_RMB_RE = re.compile(r"人民幣|人民币|\bRMB\b|\bCNY\b", re.I)
_HK_DUAL_CCY_USD_RE = re.compile(r"美元|美金|\bUSD\b|US\$", re.I)


def _hk_span_has_dual_currency_usd_col(doc: _Text, span_start: int, span_end: int) -> bool:
    """Return True when an HK statement header mixes RMB and USD translation columns (e.g. Trip.com 09961)."""
    line_from = doc.line_of(span_start)
    line_to = min(doc.line_of(span_end), line_from + 30, len(doc.lines) - 1)
    hdr = "\n".join(doc.lines[line_from : line_to + 1])
    return bool(_HK_DUAL_CCY_RMB_RE.search(hdr) and _HK_DUAL_CCY_USD_RE.search(hdr))


def _extract_hk_field_from_doc(
    doc: _Text,
    field_name: str,
    rel_file: str,
    *,
    col_offset: int = 0,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    rule = HK_EXTRACTION_RULES.get(field_name)
    if rule is None:
        return None, f"不支持的港股原文抽取字段: {field_name}"
    if not doc.lines:
        return None, f"原文 {rel_file} 为空"

    rule_pat, section_hints = rule
    patterns: tuple[re.Pattern[str], ...] = rule_pat if isinstance(rule_pat, tuple) else (rule_pat,)
    anchored, has_statement_anchor = _find_hk_statement_spans(doc, section_hints)

    if has_statement_anchor and field_name in _HK_STRICT_SECTION_FIELDS:
        scan_rounds: tuple[list[tuple[int, int]], ...] = (anchored,)
    else:
        scan_rounds = (anchored, [(0, len(doc.flat))])

    for spans in scan_rounds:
        for span_start, span_end in spans:
            window = doc.flat[span_start:span_end]
            is_income_span = has_statement_anchor and section_hints is _HK_INCOME_HINTS
            is_cf_span = has_statement_anchor and (
                section_hints is _HK_CASHFLOW_HINTS
                or section_hints[: len(_HK_CASHFLOW_HINTS)] == _HK_CASHFLOW_HINTS
            )
            if has_statement_anchor and (
                section_hints in (_HK_INCOME_HINTS, _HK_BALANCE_HINTS) or is_cf_span
            ):
                if col_offset == 1 and _hk_span_has_dual_currency_usd_col(doc, span_start, span_end):
                    continue
                col_index, is_3m_only = _hk_statement_col_plan(
                    doc, span_start, span_end, is_income=is_income_span
                )
            else:
                if col_offset == 1 and _hk_span_has_dual_currency_usd_col(doc, span_start, span_end):
                    continue
                col_index, is_3m_only = 0, False
            for pattern in patterns:
                for m in pattern.finditer(window):
                    flat_start = span_start + m.start()
                    flat_end = span_start + m.end()
                    if field_name in ("parent_net_profit", "minority_interest_income"):
                        ctx_before = doc.flat[max(span_start, flat_start - 140) : flat_start]
                        oci_pos = max(
                            ctx_before.rfind("全面收益"),
                            ctx_before.rfind("全面利潤"),
                            ctx_before.rfind("全面虧損"),
                            ctx_before.rfind("全面(虧損)"),
                            ctx_before.lower().rfind("comprehensive"),
                        )
                        if oci_pos >= 0:
                            profit_pos = max(
                                (
                                    ctx_before.rfind(tok)
                                    for tok in (
                                        "溢利分配",
                                        "利潤分配",
                                        "虧損分配",
                                        "溢利歸屬",
                                        "利潤歸屬",
                                        "應佔溢利",
                                        "應佔利潤",
                                        "應佔虧損",
                                    )
                                ),
                                default=-1,
                            )
                            if oci_pos > profit_pos:
                                continue
                    if field_name in _HK_LINE_START_FIELDS:
                        line_no = doc.line_of(flat_start)
                        raw_line = doc.lines[line_no].lstrip() if line_no < len(doc.lines) else ""
                        stripped_en = _LEADING_EN_LABEL_RE.sub("", raw_line)
                        matched_low = m.group(0).lower()
                        raw_cmp = re.sub(r"\s+", "", raw_line).lower()
                        en_cmp = re.sub(r"\s+", "", stripped_en).lower()
                        if not raw_cmp.startswith(matched_low) and not en_cmp.startswith(matched_low):
                            continue
                    stream_pos = doc.stream_pos(flat_end)
                    snippet = doc.stream[stream_pos : stream_pos + 240]
                    if col_index == 0 and _is_multi_year_row(doc, flat_start):
                        continue
                    eff_col = col_index + col_offset
                    raw_val = _extract_first_amount(snippet, 0, col_index=eff_col)
                    if raw_val is None:
                        continue
                    if field_name in PER_SHARE_FIELDS and abs(raw_val) >= 10_000:
                        continue
                    # Guard against picking footnote numbers or tiny stray integers in prose
                    if (
                        field_name not in PER_SHARE_FIELDS
                        and eff_col == 0
                        and raw_val > 0
                        and abs(raw_val) < 100
                        and "," not in snippet[:40]
                        and "." not in snippet[:40]
                        and len(_NUM_RE.findall(snippet[:80])) < 2
                    ):
                        continue
                    hit = _hit_from_flat(
                        doc,
                        flat_start,
                        raw_val,
                        rel_file,
                        field_name=field_name,
                        is_single_quarter=bool(is_income_span and is_3m_only),
                    )
                    if col_offset == 1 and not hit.note:
                        hit = ExtractionHit(
                            value_mn=hit.value_mn,
                            source=hit.source,
                            note="取自次年同期财报比较列",
                            is_single_quarter=hit.is_single_quarter,
                        )
                    return hit, None
            if has_statement_anchor and field_name in ("operating_revenue", "total_revenue"):
                sub_hit = _extract_hk_revenue_subtotal_from_span(
                    doc, span_start, span_end, rel_file, field_name, col_index, col_offset=col_offset
                )
                if sub_hit is not None:
                    return sub_hit, None

    return None, f"原文 {rel_file} 未匹配到 {field_name} 对应科目行"


_HK_COMPARATIVE_INCOME_FIELDS: tuple[str, ...] = (
    "total_revenue",
    "operating_revenue",
    "operating_cost",
    "gross_profit",
    "sell_expense",
    "admin_expense",
    "rd_expense",
    "finance_expense",
    "operating_profit",
    "total_profit",
    "income_tax",
    "net_profit",
    "parent_net_profit",
    "minority_interest_income",
    "basic_eps",
    "diluted_eps",
)


def extract_hk_comparative_from_text(
    text: str,
    field_name: str,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Extract prior-year comparative column (col_index + 1) for HK income fields from a next-year filing."""
    if field_name not in _HK_COMPARATIVE_INCOME_FIELDS:
        return None, f"字段 {field_name} 不在港股比较列支持列表内"
    doc = _compact(text.splitlines(), is_markdown=_is_markdown_rel_file(rel_file))
    return _extract_hk_field_from_doc(doc, field_name, rel_file, col_offset=1)


def extract_hk_field_from_text(
    text: str,
    field_name: str,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Extract a single HK standard field from filing plain text."""
    return _extract_one_field_from_doc(
        _compact(text.splitlines(), is_markdown=_is_markdown_rel_file(rel_file)),
        "hk",
        field_name,
        rel_file,
    )


_HK_CLOSING_BALANCE_ROW_RE = re.compile(
    r"(?:於|截至)(?:20\d{2}年(?:1[0-2]|[1-9])月\d{1,2}日[、及]?)+"
    r"(?:20\d{2}年)?(?:及20\d{2}年)?(?:12月31日|6月30日|3月31日|9月30日)(?:的結餘)?"
    r"|(?:於|截至)20\d{2}年(?:及20\d{2}年)?(?:12月31日|6月30日|3月31日|9月30日)(?:的結餘)?"
    r"|(?:於|截至)(?:二零[零〇一二三四五六七八九]{2}年(?:及(?:於)?二零[零〇一二三四五六七八九]{2}年)?)(?:十二月三十一日|六月三十日|三月三十一日|九月三十日)(?:的結餘)?"
)
_HK_WEIGHTED_SHARES_RE = re.compile(
    r"(?:已發行普通股(?:的)?加權平均數|加權平均普通股數目)[^。]{0,48}?[（(](千股|百萬股|股)計?[）)]"
)
_HK_COMMA_INT_RE = re.compile(r"^\s*(?:0\.\d+\s+)?(\d{1,3}(?:,\d{3})+)(?!\.\d)")


def _extract_hk_total_shares_from_doc(
    doc: _Text,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    for pattern in (HK_TOTAL_SHARES_RE, HK_ISSUED_SHARES_RE, HK_COMPANY_TOTAL_SHARES_RE):
        m = pattern.search(doc.flat)
        if not m:
            continue
        try:
            shares = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if shares <= 0:
            continue
        line_no = doc.line_of(m.start())
        source = {
            "tier": "L1",
            "file": rel_file,
            "line": doc.src_line_1based(line_no),
            "quote": _make_quote(doc.flat[m.start() : m.end() + 8]),
        }
        return ExtractionHit(value_mn=shares, source=source), None

    # Fallback: Share Capital Note「已發行及繳足普通股」schedule (exclude「法定」authorised & share-award tables)
    for m_tbl in re.finditer(r"普通股數目|股份數目", doc.flat):
        near_before = doc.flat[max(0, m_tbl.start() - 24) : m_tbl.start()]
        if any(bad in near_before for bad in ("獎勵", "購股權", "信託", "期權", "受限制", "註銷", "回購")):
            continue
        before = doc.flat[max(0, m_tbl.start() - 120) : m_tbl.start()]
        auth_idx = max(before.rfind("法定"), before.lower().rfind("authorised"))
        issued_idx = max(before.rfind("已發行"), before.lower().rfind("issued"))
        if auth_idx >= 0 and issued_idx < auth_idx:
            continue

        raw_win = doc.flat[m_tbl.start() : min(len(doc.flat), m_tbl.start() + 1800)]
        stop_dot = raw_win.find("。")
        tbl_win = raw_win[:stop_dot] if stop_dot >= 0 else raw_win
        row_matches = list(_HK_CLOSING_BALANCE_ROW_RE.finditer(tbl_win))
        if not row_matches:
            continue

        tbl_hdr = tbl_win[:160]
        unit_scale = (
            1_000_000.0
            if ("百萬股" in tbl_hdr or re.search(r"股份數目.{0,24}?百萬(?!元)", tbl_hdr))
            else (
                1_000.0
                if ("千股" in tbl_hdr or re.search(r"股份數目.{0,24}?千(?!元)", tbl_hdr))
                else 1.0
            )
        )

        best_key: Optional[tuple[int, int]] = None
        best_val: Optional[float] = None
        best_pos: Optional[int] = None
        for row_idx, rm in enumerate(row_matches):
            prefix_in_tbl = tbl_win[: rm.start()]
            last_auth = prefix_in_tbl.rfind("法定")
            last_iss = prefix_in_tbl.rfind("已發行")
            if last_auth >= 0 and last_iss < last_auth:
                continue
            flat_end = m_tbl.start() + rm.end()
            spos = doc.stream_pos(flat_end)
            cm = _HK_COMMA_INT_RE.match(doc.stream[spos : spos + 40])
            if not cm:
                continue
            try:
                cand = float(cm.group(1).replace(",", ""))
            except ValueError:
                continue
            scaled = cand * unit_scale
            if scaled < 1_000_000:
                continue
            yr_text = rm.group(0).translate(_CN_DIGIT_TRANS)
            max_yr = max((int(y) for y in re.findall(r"20\d{2}", yr_text)), default=0)
            key = (max_yr, row_idx)
            if best_key is None or key > best_key:
                best_key = key
                best_val = scaled
                best_pos = m_tbl.start() + rm.start()
        if best_val is not None and best_pos is not None:
            line_no = doc.line_of(best_pos)
            source = {
                "tier": "L1",
                "file": rel_file,
                "line": doc.src_line_1based(line_no),
                "quote": doc.quote(best_pos),
            }
            return (
                ExtractionHit(
                    value_mn=best_val,
                    source=source,
                    note="L1 股本附註「已發行及繳足普通股」期末普通股數目",
                ),
                None,
            )

    return None, f"原文 {rel_file} 未匹配到已发行股份总数"


def _extract_hk_weighted_avg_shares_from_doc(
    doc: _Text,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    unit_mult = {"千股": 1e3, "百萬股": 1e6, "股": 1.0}
    for m in _HK_WEIGHTED_SHARES_RE.finditer(doc.flat):
        scale = unit_mult.get(m.group(1))
        if scale is None:
            continue
        flat_start = m.start()
        flat_end = m.end()
        hdr_win = doc.flat[max(0, flat_start - 350) : flat_start]
        col_index = _hk_cumulative_col_index(hdr_win)
        spos = doc.stream_pos(flat_end)
        val = _extract_first_amount(doc.stream[spos : spos + 180], 0, col_index=col_index)
        if val is None or val <= 0:
            continue
        line_no = doc.line_of(flat_start)
        source = {
            "tier": "L1",
            "file": rel_file,
            "line": doc.src_line_1based(line_no),
            "quote": doc.quote(flat_start),
        }
        return ExtractionHit(value_mn=round(val * scale, 2), source=source), None
    return None, f"原文 {rel_file} 未匹配到加权平均股数"


def extract_hk_total_shares_from_text(
    text: str,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Extract HK issued share count from the annual report (已發行股份總數為 9,120,235,999股)."""
    return _extract_hk_total_shares_from_doc(
        _compact(text.splitlines(), is_markdown=_is_markdown_rel_file(rel_file)),
        rel_file,
    )


# 有息負債 = 借貸/借款 + 應付票據 (+ 應付債券) / US-GAAP 短期負債及長期負債的即期部分 + 長期債務。
HK_DEBT_LABELS: tuple[str, ...] = (
    "借貸",
    "借款",
    "銀行貸款",
    "應付票據",
    "應付債券",
    "短期負債及長期負債的即期部分",
    "長期債務",
    "Short-termdebtandcurrentportionoflong-termdebt",
    "Long-termdebt",
)


def _extract_hk_interest_bearing_debt_from_doc(
    doc: _Text,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    if not doc.lines:
        return None, f"原文 {rel_file} 为空"

    bs_spans, is_anchored_bs = _find_hk_statement_spans(doc, _HK_BALANCE_HINTS)
    if is_anchored_bs:
        spans = bs_spans
    else:
        spans = _candidate_windows(doc, ("非流動負債", "流動負債", "總權益", "資產淨值", "權益總額"))
        cur_spans, has_cur = _find_anchored_spans(doc, ("流動負債",), window=8000, skip_summary=True)
        if has_cur:
            spans = [(s, min(s + 8000, len(doc.flat))) for s, _ in cur_spans[:40]] + spans
    best: Optional[tuple[int, float, list[tuple[str, float, int]]]] = None
    for span_start, span_end in spans:
        col_index = (
            _hk_statement_col_plan(doc, span_start, span_end, is_income=False)[0]
            if is_anchored_bs
            else 0
        )
        seen: dict[str, int] = {}
        hits: list[tuple[str, float, int]] = []
        total = 0.0
        seg = doc.flat[span_start:span_end]
        for label in HK_DEBT_LABELS:
            limit = 2 if label != "應付債券" else 3
            pat_str = (r"(?<!of)" if label == "Long-termdebt" else "") + re.escape(label)
            for m in re.finditer(pat_str, seg, re.IGNORECASE if label.isascii() else 0):
                if seen.get(label, 0) >= limit:
                    break
                flat_end = span_start + m.end()
                stream_pos = doc.stream_pos(flat_end)
                val = _extract_first_amount(
                    doc.stream[stream_pos : stream_pos + 240], 0, col_index=col_index
                )
                if val is None or abs(val) < 1:
                    continue
                # The label's own line decides whether this is a movement line
                # (「償還短期借款 (121,385)」) — the value may sit on the next line.
                label_line = doc.line_of(flat_end - 1)
                head = doc.lines[label_line] if label_line < len(doc.lines) else ""
                if any(tok in head for tok in ("償還", "所得款項", "發行", "還款")):
                    continue
                seen[label] = seen.get(label, 0) + 1
                hits.append((label, abs(val), label_line))
                total += abs(val)
        if total <= 0:
            continue
        if best is None or len(hits) > best[0]:
            best = (len(hits), total, hits)

    if best is None:
        if is_anchored_bs:
            for bs_start, bs_end in bs_spans:
                bs_flat = doc.flat[bs_start:bs_end]
                if "流動負債" in bs_flat and any(
                    tok in bs_flat for tok in ("總負債", "負債總額", "負債總值")
                ):
                    liab_line = doc.line_of(bs_start + bs_flat.find("流動負債"))
                    source = {
                        "tier": "L1",
                        "file": rel_file,
                        "line": doc.src_line_1based(liab_line),
                        "quote": doc.quote(bs_start + bs_flat.find("流動負債")),
                    }
                    return (
                        ExtractionHit(
                            value_mn=0.0,
                            source=source,
                            note="资产负债表负债段已核实无借款/借贷/应付票据/应付债券科目",
                        ),
                        None,
                    )
        return None, f"原文 {rel_file} 未匹配到借款/借貸/应付票据科目行"

    _count, total, hits = best
    unit_scale = _detect_unit_scale(
        doc.lines,
        hits[0][2],
        dominant_scale=doc.dominant_unit_scale,
    )
    val_mn = round((total * unit_scale) / 1e6, 4)
    first_line = hits[0][2]
    detail = " + ".join(f"{ln}{v:,.0f}(L{doc.src_line_1based(i)})" for ln, v, i in hits)
    source = {
        "tier": "L1",
        "file": rel_file,
        "line": doc.src_line_1based(first_line),
        "quote": _make_quote(doc.lines[first_line]) if first_line < len(doc.lines) else rel_file,
    }
    return (
        ExtractionHit(value_mn=val_mn, source=source, note=f"有息负债合计: {detail}"),
        None,
    )


def extract_hk_interest_bearing_debt_from_text(
    text: str,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Sum the consolidated balance-sheet borrowing lines into interest_bearing_debt."""
    return _extract_hk_interest_bearing_debt_from_doc(
        _compact(text.splitlines(), is_markdown=_is_markdown_rel_file(rel_file)),
        rel_file,
    )


def _extract_hk_short_term_debt_from_doc(
    doc: _Text,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Sum current-liability borrowings/notes strictly inside HK consolidated balance sheet."""
    if not doc.lines:
        return None, f"原文 {rel_file} 为空"
    bs_spans, is_anchored = _find_hk_statement_spans(doc, _HK_BALANCE_HINTS)
    if not bs_spans or not is_anchored:
        return None, f"原文 {rel_file} 未定位到綜合財務狀況表流動負債段"
    for bs_start, bs_end in bs_spans:
        col_index, _ = _hk_statement_col_plan(doc, bs_start, bs_end, is_income=False)
        bs_flat = doc.flat[bs_start:bs_end]
        cm = re.search(r"(?<!非)流動負債|Currentliabilities", bs_flat, re.IGNORECASE)
        if not cm:
            continue
        cur_start = bs_start + cm.end()
        tail_flat = doc.flat[cur_start:bs_end]
        stop_m = re.search(
            r"(?<!非)流動負債(?:合計|總額|總值)|(?<!非)總流動負債|非流動負債|負債總額|總負債|Totalcurrentliabilities|Totalliabilities",
            tail_flat,
            re.IGNORECASE,
        )
        cur_end = (cur_start + stop_m.start()) if stop_m else min(cur_start + 6000, bs_end)
        seg = doc.flat[cur_start:cur_end]
        hits: list[tuple[str, float, int]] = []
        seen_label: dict[str, int] = {}
        total = 0.0
        for label in HK_DEBT_LABELS:
            if label in ("長期債務", "Long-termdebt"):
                continue
            for m in re.finditer(re.escape(label), seg, re.IGNORECASE if label.isascii() else 0):
                if seen_label.get(label, 0) >= 2:
                    break
                flat_end = cur_start + m.end()
                label_line = doc.line_of(flat_end - 1)
                head = doc.lines[label_line] if label_line < len(doc.lines) else ""
                if any(tok in head for tok in ("償還", "所得款項", "發行", "還款")):
                    continue
                stream_pos = doc.stream_pos(flat_end)
                val = _extract_first_amount(
                    doc.stream[stream_pos : stream_pos + 240], 0, col_index=col_index
                )
                if val is None or abs(val) < 1:
                    continue
                seen_label[label] = seen_label.get(label, 0) + 1
                hits.append((label, abs(val), label_line))
                total += abs(val)
        if hits and total > 0:
            unit_scale = _detect_unit_scale(doc.lines, hits[0][2], dominant_scale=doc.dominant_unit_scale)
            val_mn = round((total * unit_scale) / 1e6, 4)
            detail = " + ".join(f"{ln}{v:,.0f}(L{doc.src_line_1based(i)})" for ln, v, i in hits)
            source = {
                "tier": "L1",
                "file": rel_file,
                "line": doc.src_line_1based(hits[0][2]),
                "quote": _make_quote(doc.lines[hits[0][2]]),
            }
            return ExtractionHit(value_mn=val_mn, source=source, note=f"流動負債短期有息債務合計: {detail}"), None
        if stop_m:
            return None, f"原文 {rel_file} 流動負債段内無短期借款/票據"
    return None, f"原文 {rel_file} 未匹配到流動負債短期有息債務"


def _extract_hk_goodwill_note_from_doc(
    doc: _Text,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Fallback goodwill extractor from Intangible Assets note table or narrative carrying value."""
    if not doc.lines:
        return None, f"原文 {rel_file} 为空"
    # 1) Exact narrative disclosure on flattened stream (handles PyMuPDF line breaks between digits and unit)
    prose_re = re.compile(
        r"商譽(?:的)?賬面淨值(?:為|約為)\s*(?:人民幣|港幣|港元|RMB|HK\$)?\s*([\d,\.]+)\s*(億元|百萬元|萬元|千元)"
    )
    unit_to_mn = {"億元": 100.0, "百萬元": 1.0, "萬元": 0.01, "千元": 0.001}
    m = prose_re.search(doc.flat)
    if m:
        val = _parse_amount_token(m.group(1))
        mult = unit_to_mn.get(m.group(2))
        if val is not None and mult is not None and val > 0:
            ln_no = doc.line_of(m.start())
            source = {
                "tier": "L1",
                "file": rel_file,
                "line": doc.src_line_1based(ln_no),
                "quote": _make_quote(doc.flat[m.start() : m.end()]),
            }
            return ExtractionHit(value_mn=round(val * mult, 4), source=source, note="L1 附註正文商譽賬面淨值"), None

    # 2) Intangible assets note table (supports same-line and PyMuPDF column-per-line layout)
    for idx, ln in enumerate(doc.lines):
        st = ln.strip()
        if not re.match(r"^(?:附[註注]\s*)?\d+\s*無形資產\b|^無形資產\s*$", st):
            continue
        hdr_slice = doc.lines[idx : min(len(doc.lines), idx + 25)]
        gw_hdr_idx = next((idx + k for k, h in enumerate(hdr_slice) if "商譽" in h and "減值" not in h and "包括" not in h), None)
        if gw_hdr_idx is None:
            continue
        hdr_end = min(len(doc.lines), idx + 30)
        hdr_blob = "\n".join(doc.lines[idx:hdr_end])
        if "合計" not in hdr_blob and "總計" not in hdr_blob:
            continue
        # Detect exact unit scale from the note header block first (avoids 1000x shifts between 千元 and 百萬元 years)
        if re.search(r"百萬元|百萬|million", hdr_blob, re.I):
            unit_scale = 1e6
        elif re.search(r"千元|thousand", hdr_blob, re.I):
            unit_scale = 1e3
        else:
            unit_scale = _detect_unit_scale(doc.lines, gw_hdr_idx + 2, dominant_scale=doc.dominant_unit_scale)
        best_gw: Optional[tuple[int, float, str]] = None
        for j in range(gw_hdr_idx + 1, min(len(doc.lines), idx + 140)):
            sj = doc.lines[j].strip()
            if not sj:
                continue
            if j > idx + 30 and re.match(r"^(?:附[註注]\s*)?\d+\s+[^\d]", sj):
                break
            if re.match(r"^(?:年末|期末)?賬面淨值\b", sj):
                nums: list[float] = []
                for tok in _NUM_RE.findall(sj):
                    if re.fullmatch(r"20\d{2}", tok.strip()):
                        continue
                    pv = _parse_amount_token(tok)
                    if pv is not None:
                        nums.append(pv)
                src_line = j
                if not nums:
                    for k in range(j + 1, min(len(doc.lines), j + 6)):
                        sk = doc.lines[k].strip()
                        if not sk or re.search(r"(?:20\d{2}|二零[零〇一二]\d)年\s*(?:\d+|十?[一二])月", sk):
                            continue
                        for tok in _NUM_RE.findall(sk):
                            if re.fullmatch(r"20\d{2}", tok.strip()):
                                continue
                            pv = _parse_amount_token(tok)
                            if pv is not None:
                                nums.append(pv)
                        if nums:
                            src_line = k
                            break
                if nums and abs(nums[0]) > 0:
                    best_gw = (src_line, round((abs(nums[0]) * unit_scale) / 1e6, 4), doc.lines[src_line].strip())
        if best_gw is not None:
            source = {
                "tier": "L1",
                "file": rel_file,
                "line": doc.src_line_1based(best_gw[0]),
                "quote": _make_quote(best_gw[2]),
            }
            return ExtractionHit(value_mn=best_gw[1], source=source, note="L1 無形資產附註表商譽賬面淨值"), None

    return None, f"原文 {rel_file} 未匹配到商譽附註賬面淨值"


def _extract_hk_capex_from_doc(
    doc: _Text,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    if not doc.lines:
        return None, f"原文 {rel_file} 为空"

    # First check combined single-line CapEx (e.g. Meituan 2021-2022, Trip.com 購買物業、設備及軟件)
    cf_spans, has_cf_anchor = _find_hk_statement_spans(doc, _HK_CASHFLOW_HINTS, window=20000)
    search_cf_spans = cf_spans if has_cf_anchor else []
    for span_start, span_end in search_cf_spans + [
        sp
        for hint in ("投資活動", "現金流量表")
        for sp in _find_section_spans(doc, (hint,), window=20000, skip_summary=True)
    ]:
        col_index = (
            _hk_statement_col_plan(doc, span_start, span_end, is_income=False)[0]
            if has_cf_anchor
            else 0
        )
        window = doc.flat[span_start:span_end]
        for pat in HK_CAPEX_COMBINED_PATTERNS:
            for m in pat.finditer(window):
                flat_end = span_start + m.end()
                stream_pos = doc.stream_pos(flat_end)
                raw_val = _extract_first_amount(
                    doc.stream[stream_pos : stream_pos + 240], 0, relaxed=True, col_index=col_index
                )
                if raw_val is None or abs(raw_val) < 10:
                    continue
                ln_no = doc.line_of(flat_end)
                unit_scale = _detect_unit_scale(
                    doc.lines, ln_no, dominant_scale=doc.dominant_unit_scale
                )
                total_mn = round((abs(raw_val) * unit_scale) / 1e6, 4)
                source = {
                    "tier": "L1",
                    "file": rel_file,
                    "line": doc.src_line_1based(ln_no),
                    "quote": _make_quote(doc.lines[ln_no]),
                }
                return (
                    ExtractionHit(
                        value_mn=total_mn,
                        source=source,
                        note="港股合并单行 CapEx（物业设备及无形资产/软件）",
                    ),
                    None,
                )

    found: dict[str, tuple[float, int]] = {}
    for hint in ("投資活動", "融資活動", "現金流量表", None):
        for span_start, span_end in _find_section_spans(
            doc, (hint,) if hint else (), window=20000, skip_summary=True
        ):
            window = doc.flat[span_start:span_end]
            for part_name, pats in HK_CAPEX_LINE_PATTERNS:
                if part_name in found:
                    continue
                for pat in pats:
                    matched = False
                    for m in pat.finditer(window):
                        flat_end = span_start + m.end()
                        stream_pos = doc.stream_pos(flat_end)
                        raw_val = _extract_first_amount(
                            doc.stream[stream_pos : stream_pos + 120], 0, relaxed=True
                        )
                        if raw_val is None or abs(raw_val) < 10:
                            continue
                        found[part_name] = (abs(raw_val), doc.line_of(flat_end))
                        matched = True
                        break
                    if matched:
                        break
        if "ppe" in found and "intangible" in found:
            break

    if "ppe" not in found or "intangible" not in found:
        missing = [p for p in ("ppe", "intangible") if p not in found]
        return None, f"港股原文 {rel_file} 缺少 CapEx 组成项: {', '.join(missing)}"

    ppe_val, ppe_line = found["ppe"]
    int_val, int_line = found["intangible"]
    unit_scale = _detect_unit_scale(
        doc.lines,
        ppe_line,
        dominant_scale=doc.dominant_unit_scale,
    )
    total_mn = round(((ppe_val + int_val) * unit_scale) / 1e6, 4)
    source = {
        "tier": "L1",
        "file": rel_file,
        "line": doc.src_line_1based(ppe_line),
        "quote": _make_quote(f"{doc.lines[ppe_line]} + {doc.lines[int_line]}"),
    }
    note = (
        f"港股两行合计: 購置物業設備({ppe_val}, L{doc.src_line_1based(ppe_line)}) + "
        f"購置無形資產({int_val}, L{doc.src_line_1based(int_line)})"
    )
    return ExtractionHit(value_mn=total_mn, source=source, note=note), None


def extract_hk_capex_from_text(
    text: str,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Extract HK capital_expenditure as sum of PPE + Intangible asset purchases (cash-flow basis)."""
    return _extract_hk_capex_from_doc(
        _compact(text.splitlines(), is_markdown=_is_markdown_rel_file(rel_file)),
        rel_file,
    )


# Filename tokens that identify the report kind. `filings` writes `<code>_<name>_<year>_<an|q1|q3|interim>`
# while legacy archives use `2025_annual.txt`; both must be recognised.
_KIND_TOKENS: dict[str, tuple[str, ...]] = {
    "FY": ("annual", "_an.", "_an_", "年报", "年報", "10-k", "10k"),
    "H1": ("interim", "semiannual", "半年", "中报", "中期", "_h1", "_hb", "_ir.", "_ir_", "10-q", "10q"),
    "Q1": ("_q1", "q1", "一季", "第一季"),
    "Q3": ("_q3", "q3", "三季", "第三季"),
}
_EXCLUDED_NAME_TOKENS: tuple[str, ...] = ("摘要", "英文", "english", "annotated", "取消", "更正前", "historical_intel", "announcements")
_LEADING_CODE_PREFIX_RE = re.compile(r"^(?:(?:sh|sz|bj|hk)\d{4,6}|\d{5,6})[_\-]", re.IGNORECASE)


def _filename_matches_year(name: str, year: str) -> bool:
    """Match a 4-digit report year in a filing filename without matching leading ticker codes (e.g. 02020_)."""
    stem = Path(name).stem
    body = _LEADING_CODE_PREFIX_RE.sub("", stem, count=1)
    return re.search(rf"(?<!\d){re.escape(year)}(?!\d)", body) is not None


def _filing_kind(name: str) -> Optional[str]:
    """Best-effort report kind from a filing filename; None when the name carries no tag."""
    lowered = name.lower()
    if any(tok in lowered for tok in _EXCLUDED_NAME_TOKENS):
        return None
    for kind in ("Q1", "Q3", "H1", "FY"):
        for tok in _KIND_TOKENS[kind]:
            if tok in lowered:
                return kind
    return None


def _pick_filing_for_period(files: Sequence[Path], period: str) -> Optional[Path]:
    """Select the .md (preferred) or .txt filing matching a period key (FY2025 / FY2025Q3 / FY2025H1).

    Returns None rather than a best-effort guess: attaching an annual-report figure to a
    quarterly period is silent data corruption, and the caller records the miss as a note.
    """
    text_files = [
        p for p in files
        if p.suffix.lower() in (".md", ".txt")
        and not any(tok in p.name.lower() for tok in _EXCLUDED_NAME_TOKENS)
    ]
    if not text_files:
        return None
    m = re.match(r"^FY(\d{4})(Q[1-4]|H[12])?$", period)
    if not m:
        return None
    year = m.group(1)
    suffix = m.group(2) or "FY"
    wanted_kind = {"FY": "FY", "H1": "H1", "H2": "FY", "Q1": "Q1", "Q2": "H1", "Q3": "Q3", "Q4": "FY"}[suffix]

    year_matches = [p for p in text_files if _filename_matches_year(p.name, year)]
    if not year_matches:
        return None

    def _rank(p: Path) -> tuple[int, int, str]:
        return (0 if p.suffix.lower() == ".md" else 1, len(p.name), p.name)

    exact = [p for p in year_matches if _filing_kind(p.name) == wanted_kind]
    if exact:
        exact.sort(key=_rank)
        return exact[0]

    if wanted_kind == "FY":
        untagged = [p for p in year_matches if _filing_kind(p.name) is None]
        if untagged:
            untagged.sort(key=_rank)
            return untagged[0]
    return None


def _default_period_end(period: str) -> Optional[str]:
    m = re.match(r"^FY(\d{4})(Q[1-4]|H[12])?$", period)
    if not m:
        return None
    y = m.group(1)
    suf = m.group(2) or "FY"
    md = {
        "FY": "12-31",
        "Q4": "12-31",
        "H2": "12-31",
        "Q1": "03-31",
        "Q2": "06-30",
        "H1": "06-30",
        "Q3": "09-30",
    }.get(suf)
    return f"{y}-{md}" if md else None


def _extract_hk_bs_multi_sum_from_doc(
    doc: _Text,
    rel_file: str,
    *,
    field_name: str,
    row_re: re.Pattern[str],
    exclude_substr: Optional[str] = None,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Sum matching current + non-current balance-sheet rows (e.g. term_deposits, prepayment)."""
    if not doc.lines:
        return None, f"原文 {rel_file} 为空"
    spans, _has_anchor = _find_hk_statement_spans(doc, _HK_BALANCE_HINTS)
    for span_start, span_end in spans:
        col_index, _ = _hk_statement_col_plan(doc, span_start, span_end, is_income=False)
        line_from = doc.line_of(span_start)
        line_to = min(doc.line_of(span_end), len(doc.lines) - 1)
        hits: list[tuple[float, int, str]] = []
        for idx in range(line_from, line_to + 1):
            s = doc.lines[idx].strip()
            if not s or "。" in s or (exclude_substr and exclude_substr in s):
                continue
            if re.search(r"[\.·…]{3,}\s*\d+$", s):
                continue
            m = row_re.match(s)
            if not m:
                continue
            col_vals: list[tuple[float, int]] = []
            for tok in _NUM_RE.findall(s[m.end() :]):
                clean_tok = tok.strip()
                if "," not in clean_tok and "." not in clean_tok and clean_tok.isdigit() and len(clean_tok) <= 2:
                    continue
                pv = _parse_amount_token(clean_tok)
                if pv is not None:
                    col_vals.append((pv, idx))
            if not col_vals:
                # PyMuPDF often splits label and numeric columns onto following lines (one cell per line).
                for j in range(idx + 1, min(line_to + 1, idx + 8)):
                    sj = doc.lines[j].strip()
                    if not sj:
                        if col_vals:
                            break
                        continue
                    if not col_vals and _HK_NOTE_REF_ONLY_RE.match(sj):
                        continue
                    if sj in ("–", "—", "-", "－"):
                        if col_vals:
                            col_vals.append((0.0, j))
                            continue
                        has_next_num = False
                        for k in range(j + 1, min(line_to + 1, j + 4)):
                            sk = doc.lines[k].strip()
                            if not sk:
                                continue
                            has_next_num = bool(_NUM_RE.search(sk) or sk in ("–", "—", "-", "－"))
                            break
                        if has_next_num:
                            col_vals.append((0.0, j))
                            continue
                        break
                    if _CJK_RE.search(sj) or re.search(r"[A-Za-z]", sj):
                        if not col_vals and re.search(r"(?:附[註注]|二零|人民幣|港幣|港元|美元|百萬元|千元)", sj):
                            continue
                        break
                    row_nums: list[tuple[float, int]] = []
                    for m_tok in _NUM_RE.finditer(sj):
                        after = sj[m_tok.end() : m_tok.end() + 2]
                        if after and after[0] in ("%", "％"):
                            continue
                        clean_tok = m_tok.group(0).strip()
                        pv = _parse_amount_token(clean_tok)
                        if pv is not None:
                            row_nums.append((pv, j))
                    if not row_nums:
                        if col_vals:
                            break
                        continue
                    if len(row_nums) >= 2:
                        col_vals.extend(row_nums)
                        break
                    col_vals.append(row_nums[0])
                    if len(col_vals) >= 6:
                        break
            if not col_vals:
                continue
            picked_num, src_idx = col_vals[col_index] if col_index < len(col_vals) else col_vals[0]
            val = abs(picked_num)
            if val < 1.0:
                continue
            hits.append((val, src_idx, s))
            if len(hits) >= 2:
                break
        if hits:
            first_line = hits[0][1]
            unit_scale = _detect_unit_scale(
                doc.lines,
                first_line,
                dominant_scale=doc.dominant_unit_scale,
            )
            total_mn = round((sum(h[0] for h in hits) * unit_scale) / 1e6, 4)
            source = {
                "tier": "L1",
                "file": rel_file,
                "line": doc.src_line_1based(first_line),
                "quote": _make_quote(hits[0][2]),
            }
            note = f"L1 BS 合计 ({len(hits)} 行): " + " + ".join(
                f"{h[0]:,.0f}(L{doc.src_line_1based(h[1])})" for h in hits
            )
            return ExtractionHit(value_mn=total_mn, source=source, note=note), None
    return None, f"原文 {rel_file} 未匹配到 {field_name} 对应 BS 科目行"


_HK_CUM_HDR_TRIGGER_RE = re.compile(
    r"截至|months?\s+ended|years?\s+ended|止\s*[3三6六9九]\s*[個个]?月|止年度|^\d{1,2}\s*財務成本",
    re.IGNORECASE,
)


def _extract_hk_cumulative_row_from_doc(
    doc: _Text,
    rel_file: str,
    *,
    field_name: str,
    label_re: re.Pattern[str],
    join_next_line: bool = False,
    abs_val: bool = True,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    """Extract YTD/annual column value for HK note/summary rows (supports 4/5-col, vertical cells & 3M vs 9M)."""
    if not doc.lines:
        return None, f"原文 {rel_file} 为空"
    is_spans, has_is_anchor = _find_hk_statement_spans(doc, _HK_INCOME_HINTS)
    is_line_ranges: list[tuple[int, int]] = (
        [(doc.line_of(sp_s), doc.line_of(sp_e)) for sp_s, sp_e in is_spans]
        if has_is_anchor
        else []
    )
    cands: list[tuple[int, int, float, int, str, bool]] = []
    for i, raw in enumerate(doc.lines):
        s = raw.strip()
        if not s or "。" in s or re.search(r"[\.·…]{3,}\s*\d+$", s):
            continue
        m = label_re.match(s)
        label_end_line = i
        tail = s[m.end() :] if m is not None else ""
        if m is None and join_next_line:
            next_idx: Optional[int] = None
            for j in range(i + 1, min(len(doc.lines), i + 5)):
                sj = doc.lines[j].strip()
                if sj:
                    next_idx = j
                    break
            if next_idx is not None:
                sj = doc.lines[next_idx].strip()
                match_str = re.sub(r"\s+", " ", f"{s} {sj}")
                m = label_re.match(match_str)
                if m is not None:
                    label_end_line = next_idx
                    offset_in_next = m.end() - (len(s) + 1)
                    tail = sj[max(0, offset_in_next) :]
        if m is None:
            continue
        # Skip rows inside IFRS/GAAP reconciliation appendix tables
        near_ctx = "\n".join(doc.lines[max(0, i - 30) : i])
        if re.search(r"IFRS調整|綜合損益表的調整|Reconciliation\s+of\s+unaudited|對賬", near_ctx, re.I) and not re.search(
            r"綜合利潤|綜合收益表|綜合損益表|Consolidated\s+Statements?\s+of\s+Income", near_ctx, re.I
        ):
            continue
        col_vals: list[tuple[float, int]] = []
        for m_num in _NUM_RE.finditer(tail):
            after = tail[m_num.end() : m_num.end() + 2]
            if after and after[0] in ("%", "％"):
                continue
            tok = m_num.group(0).strip()
            if "," not in tok and "." not in tok and tok.isdigit() and len(tok) <= 2:
                continue
            pv = _parse_amount_token(tok)
            if pv is not None:
                col_vals.append((pv, label_end_line))
        if not col_vals and join_next_line:
            for j in range(label_end_line + 1, min(len(doc.lines), label_end_line + 13)):
                sj = doc.lines[j].strip()
                if not sj:
                    if col_vals:
                        break
                    continue
                if not col_vals and _HK_NOTE_REF_ONLY_RE.match(sj):
                    nxt_fmt = False
                    for k in range(j + 1, min(len(doc.lines), j + 4)):
                        sk = doc.lines[k].strip()
                        if not sk:
                            continue
                        nxt_fmt = bool(
                            re.search(r"\(\s*\d|\d,\d|\d+\.\d|-\d", sk)
                        )
                        break
                    if nxt_fmt:
                        continue
                if sj in ("–", "—", "-", "－"):
                    if col_vals:
                        col_vals.append((0.0, j))
                        continue
                    nxt_num = False
                    for k in range(j + 1, min(len(doc.lines), j + 4)):
                        sk = doc.lines[k].strip()
                        if not sk:
                            continue
                        nxt_num = bool(_numeric_tokens(sk))
                        break
                    if nxt_num:
                        col_vals.append((0.0, j))
                        continue
                    break
                if _CJK_RE.search(sj) or re.search(r"[A-Za-z]", sj) or sj.endswith(("%", "％")):
                    break
                row_nums: list[tuple[float, int]] = []
                for m_num in _NUM_RE.finditer(sj):
                    after = sj[m_num.end() : m_num.end() + 2]
                    if after and after[0] in ("%", "％"):
                        continue
                    tok = m_num.group(0).strip()
                    pv = _parse_amount_token(tok)
                    if pv is not None:
                        row_nums.append((pv, j))
                if not row_nums:
                    if col_vals:
                        break
                    continue
                if len(row_nums) >= 2:
                    col_vals.extend(row_nums)
                    break
                col_vals.append(row_nums[0])
                if len(col_vals) >= 8:
                    break
        if not col_vals:
            continue

        matched_is_range = next(((a, b) for a, b in is_line_ranges if a <= i <= b), None)
        in_primary_is = matched_is_range is not None

        # Walk upward up to 120 lines to find the closest explicit period table header
        hdr_slice: list[str] = []
        hdr_anchor: Optional[int] = None
        for hk in range(i - 1, max(-1, i - 121), -1):
            hl = doc.lines[hk].strip()
            if not hl:
                continue
            if _HK_CUM_HDR_TRIGGER_RE.search(hl):
                if (
                    ("截至" in hl or "months ended" in hl.lower() or "years ended" in hl.lower())
                    and not any(
                        tok in hl.lower()
                        for tok in (
                            "三個月", "三个月", "3個月", "六個月", "六个月", "6個月",
                            "九個月", "九个月", "9個月", "年度", "十二個月", "months ended", "years ended",
                        )
                    )
                ):
                    # Split vertical header like 「截至2026年」/「9月30日」/「止3個月」
                    sub_join = " ".join(
                        doc.lines[k].strip() for k in range(hk, min(i, hk + 4)) if doc.lines[k].strip()
                    )
                    if not any(
                        tok in sub_join.lower()
                        for tok in (
                            "三個月", "三个月", "3個月", "六個月", "六个月", "6個月",
                            "九個月", "九个月", "9個月", "年度", "十二個月", "months ended", "years ended",
                        )
                    ):
                        continue
                hdr_anchor = hk
                break
        if hdr_anchor is not None:
            top = hdr_anchor
            if not re.search(
                r"未經審核綜合利潤|綜合利潤|Consolidated\s+Statements?",
                doc.lines[hdr_anchor].strip(),
                re.I,
            ):
                for uk in range(hdr_anchor - 1, max(-1, hdr_anchor - 17), -1):
                    ul = doc.lines[uk].strip()
                    if not ul:
                        continue
                    if "。" in ul or "；" in ul or _HK_PCT_TABLE_HDR_RE.search(ul):
                        break
                    if _HK_DATA_LINE_RE.search(ul) and not re.search(
                        r"截至|止\s*[3三6六9九]|months?\s+ended|years?\s+ended|人民幣|人民币|美元|港幣|港元|\bRMB\b|\bUSD\b|million|thousand",
                        ul,
                        re.I,
                    ):
                        break
                    top = uk
                    if re.search(r"未經審核綜合利潤|綜合利潤|Consolidated\s+Statements?", ul, re.I):
                        break
            bot = hdr_anchor + 1
            for dk in range(hdr_anchor + 1, min(i, hdr_anchor + 25)):
                dl = doc.lines[dk].strip()
                if not dl:
                    bot = dk + 1
                    continue
                if _HK_DATA_LINE_RE.search(dl) and not re.search(
                    r"截至|止\s*[3三6六9九]|months?\s+ended|years?\s+ended|人民幣|人民币|美元|港幣|港元|\bRMB\b|\bUSD\b|million|thousand",
                    dl,
                    re.I,
                ):
                    break
                bot = dk + 1
            hdr_slice = list(doc.lines[top:bot])
        elif matched_is_range is not None:
            sp_from, sp_to = matched_is_range
            for dk in range(sp_from, min(sp_to, sp_from + 28, len(doc.lines) - 1) + 1):
                dl = doc.lines[dk].strip()
                if not dl:
                    continue
                if dk > sp_from and _HK_DATA_LINE_RE.search(dl) and not re.search(
                    r"截至|止\s*[3三6六9九]|months?\s+ended|years?\s+ended|人民幣|人民币|美元|港幣|港元|\bRMB\b|\bUSD\b|million|thousand",
                    dl,
                    re.I,
                ):
                    break
                hdr_slice.append(dl)
        else:
            hdr_slice = list(doc.lines[max(0, i - 35) : i])

        hdr_win = "\n".join(hdr_slice)
        pre_ctx = "\n".join(doc.lines[max(0, i - 10) : i])
        if (
            _HK_PCT_TABLE_HDR_RE.search(hdr_win)
            or "佔收入合計的百分比" in pre_ctx
            or "百分比列示" in pre_ctx
        ):
            continue

        plan_col, is_3m_only = _col_plan_from_header_lines(hdr_slice, is_income=True, window_fallback=hdr_win)
        has_3m = bool(_HK_3M_HDR_RE.search(hdr_win))
        has_cum = bool(re.search(r"九個月|九个月|9個月|六個月|六个月|6個月|six\s+months?\s+ended|nine\s+months?\s+ended", hdr_win, re.I))
        has_fy = bool(re.search(r"年度|十二個月|全年|years?\s+ended", hdr_win, re.I))
        ccys = _extract_col_currencies(hdr_win)
        n_cols = len(col_vals)
        if len(ccys) >= 3 and ccys[-1] == "USD" and ccys[0] != "USD" and plan_col < n_cols:
            pick_idx = plan_col
        elif n_cols >= 5 and has_3m and (has_cum or has_fy):
            pick_idx = 3
        elif n_cols == 4 and has_3m and (has_cum or has_fy):
            pick_idx = 2
        elif 0 < plan_col < n_cols:
            pick_idx = plan_col
        else:
            pick_idx = 0
        picked, picked_line = col_vals[pick_idx]
        if abs_val:
            picked = abs(picked)
        if abs(picked) < 1.0:
            continue
        unit_scale = _detect_unit_scale(
            doc.lines,
            picked_line,
            dominant_scale=doc.dominant_unit_scale,
        )
        val_mn = round((picked * unit_scale) / 1e6, 4)
        if in_primary_is and (has_cum or has_fy or not has_3m):
            prio = 3
        elif has_cum or has_fy:
            prio = 2
        elif not has_3m:
            prio = 1
        else:
            prio = 0
        cands.append((prio, -i, val_mn, picked_line, doc.lines[picked_line].strip(), is_3m_only))
    if not cands:
        return None, f"原文 {rel_file} 未匹配到 {field_name} 对应科目行"
    cands.sort(reverse=True)
    _prio, _neg_i, val_mn, src_line, quote_line, is_3m_only = cands[0]
    source = {
        "tier": "L1",
        "file": rel_file,
        "line": doc.src_line_1based(src_line),
        "quote": _make_quote(quote_line),
    }
    return ExtractionHit(value_mn=val_mn, source=source, is_single_quarter=is_3m_only), None


def _default_fields_for_market(mkt: str) -> list[str]:
    if mkt == "cn":
        return list(CN_EXTRACTION_RULES.keys())
    if mkt == "hk":
        hk_fields = list(HK_EXTRACTION_RULES.keys())
        for special in (
            "capital_expenditure",
            "total_shares",
            "weighted_avg_shares",
            "interest_bearing_debt",
            "short_term_debt",
            "term_deposits",
            "prepayment",
            "interest_expense",
            "capital_expenditure_accrual",
            "non_ifrs_net_profit",
        ):
            if special not in hk_fields:
                hk_fields.append(special)
        return hk_fields
    return []


def _extract_one_field_from_doc(
    doc: _Text,
    mkt: str,
    fname: str,
    rel_file: str,
) -> tuple[Optional[ExtractionHit], Optional[str]]:
    if mkt == "cn":
        if fname in ("interest_expense", "interest_income"):
            return _extract_cn_finance_subitem_from_doc(doc, fname, rel_file)
        if fname == "buyback_paid":
            return _extract_cn_buyback_from_doc(doc, rel_file)
        return _extract_cn_field_from_doc(doc, fname, rel_file)
    if mkt == "hk":
        if fname == "capital_expenditure":
            return _extract_hk_capex_from_doc(doc, rel_file)
        if fname == "total_shares":
            return _extract_hk_total_shares_from_doc(doc, rel_file)
        if fname == "weighted_avg_shares":
            return _extract_hk_weighted_avg_shares_from_doc(doc, rel_file)
        if fname == "interest_bearing_debt":
            return _extract_hk_interest_bearing_debt_from_doc(doc, rel_file)
        if fname == "short_term_debt":
            return _extract_hk_short_term_debt_from_doc(doc, rel_file)
        if fname == "term_deposits":
            return _extract_hk_bs_multi_sum_from_doc(
                doc,
                rel_file,
                field_name="term_deposits",
                row_re=re.compile(r"^(?:定期存款|Term\s+deposits)\b", re.I),
                exclude_substr="及其他",
            )
        if fname == "prepayment":
            return _extract_hk_bs_multi_sum_from_doc(
                doc,
                rel_file,
                field_name="prepayment",
                row_re=re.compile(r"^(?:預付款項[、,，]?(?:按金|押金)及其他(?:應收款項|流動資產|資產)|預付款項|預付賬款|Prepayments)\b", re.I),
            )
        if fname == "interest_expense":
            return _extract_hk_cumulative_row_from_doc(
                doc,
                rel_file,
                field_name="interest_expense",
                label_re=re.compile(
                    r"^(?:[－\-—–]\s*)?(?:利息及相關開支|借款利息開支|銀行借款利息|借款利息|租賃負債利息開支|利息開支|利息支出|利息費用|Interest\s+expense)(?:\s|$|\()",
                    re.IGNORECASE,
                ),
                join_next_line=True,
                abs_val=True,
            )
        if fname == "capital_expenditure_accrual":
            return _extract_hk_cumulative_row_from_doc(
                doc,
                rel_file,
                field_name="capital_expenditure_accrual",
                label_re=re.compile(r"^資本開支\s*(?:\([a-z]\))?(?:\s|$)"),
                join_next_line=True,
                abs_val=True,
            )
        if fname == "non_ifrs_net_profit":
            return _extract_hk_cumulative_row_from_doc(
                doc,
                rel_file,
                field_name="non_ifrs_net_profit",
                label_re=re.compile(r"^非國際財務報告準則本公司\s*(?:權益持有人|擁有人)應佔(?:盈利|溢利)\b"),
                join_next_line=True,
                abs_val=False,
            )
        hit, reason = _extract_hk_field_from_doc(doc, fname, rel_file)
        if hit is not None:
            return hit, reason
        if fname == "goodwill":
            gw_hit, gw_reason = _extract_hk_goodwill_note_from_doc(doc, rel_file)
            if gw_hit is not None:
                return gw_hit, None
            return None, f"{reason}；{gw_reason}"
        if fname not in _HK_SECTION_TOTAL_SPECS:
            return hit, reason
        struct_hit, struct_reason = _extract_hk_section_total_from_doc(doc, fname, rel_file)
        if struct_hit is not None:
            return struct_hit, None
        return struct_hit, f"{reason}；{struct_reason}"
    return None, None


def _parse_filing_cached(
    filing_path: Path,
    rel_file: str,
    mkt: str,
    fields_to_try: Sequence[str],
    cache: Optional[L1ParseCache],
) -> tuple[Optional[str], dict[str, dict[str, Any]], dict[str, str], Optional[dict[str, Any]]]:
    """Parse one filing with optional persistent L1ParseCache lookup & write-back.

    Returns ``(detected_currency, hits_map, misses_map, fin_sub)``.
    """
    cache_ver = f"{PARSER_VERSION}:{mkt}"
    cached_payload = cache.load(filing_path, cache_ver) if cache is not None else None

    hits_map: dict[str, dict[str, Any]] = {}
    misses_map: dict[str, str] = {}
    detected_ccy: Optional[str] = None
    cached_fields: set[str] = set()
    fin_sub: Optional[dict[str, Any]] = None
    has_cached_fin_sub = False

    if isinstance(cached_payload, dict):
        raw_ccy = cached_payload.get("detected_currency")
        detected_ccy = raw_ccy if isinstance(raw_ccy, str) else None
        raw_hits = cached_payload.get("hits")
        if isinstance(raw_hits, dict):
            hits_map = dict(raw_hits)
        raw_misses = cached_payload.get("misses")
        if isinstance(raw_misses, dict):
            misses_map = dict(raw_misses)
        raw_done = cached_payload.get("extracted_fields")
        if isinstance(raw_done, list):
            cached_fields = {str(x) for x in raw_done}
        if "fin_sub" in cached_payload:
            raw_fs = cached_payload.get("fin_sub")
            fin_sub = dict(raw_fs) if isinstance(raw_fs, dict) else None
            has_cached_fin_sub = True

    remaining = [f for f in fields_to_try if f not in cached_fields]
    need_fin_sub = mkt == "cn" and not has_cached_fin_sub
    if not remaining and not need_fin_sub and cached_payload is not None:
        return detected_ccy, hits_map, misses_map, fin_sub

    try:
        text = filing_path.read_text(encoding="utf-8")
    except OSError:
        return detected_ccy, hits_map, misses_map, fin_sub

    if detected_ccy is None:
        detected_ccy = detect_filing_currency(text)

    doc = _compact(text.splitlines(), is_markdown=(filing_path.suffix.lower() == ".md"))
    for fname in remaining:
        hit, reason = _extract_one_field_from_doc(doc, mkt, fname, rel_file)
        if hit is not None:
            entry: dict[str, Any] = {
                "value_mn": hit.value_mn,
                "source": hit.source,
            }
            if hit.note:
                entry["note"] = hit.note
            if hit.is_single_quarter:
                entry["is_single_quarter"] = True
            hits_map[fname] = entry
            misses_map.pop(fname, None)
        elif reason:
            misses_map[fname] = reason
        cached_fields.add(fname)

    if need_fin_sub:
        fin_sub = _extract_cn_fin_sub_from_doc(doc, rel_file, detected_ccy or "CNY")

    if cache is not None:
        cache.save(
            filing_path,
            cache_ver,
            {
                "detected_currency": detected_ccy,
                "hits": hits_map,
                "misses": misses_map,
                "extracted_fields": sorted(cached_fields),
                "fin_sub": fin_sub,
            },
        )

    return detected_ccy, hits_map, misses_map, fin_sub


def derive_ytd_from_single_quarter(fields: dict[str, dict[str, Any]]) -> list[str]:
    """Derive cumulative YTD values from prior cumulative + standalone single_quarter without overwriting real data."""
    notes: list[str] = []
    for fname, entry in fields.items():
        if fname in PER_SHARE_FIELDS or fname in SHARES_FIELDS:
            continue
        if not isinstance(entry, dict) or not entry.get("cumulative"):
            continue
        sq_map = entry.get("single_quarter")
        if not isinstance(sq_map, dict) or not sq_map:
            continue
        vals = entry.setdefault("values", {})
        for sq_period in sorted(sq_map.keys()):
            sq_cell = sq_map.get(sq_period)
            if not isinstance(sq_cell, dict):
                continue
            sq_val = sq_cell.get("value")
            if not isinstance(sq_val, (int, float)) or isinstance(sq_val, bool):
                continue
            if isinstance(vals.get(sq_period), dict) and vals[sq_period].get("value") is not None:
                continue
            m = re.match(r"^FY(\d{4})(Q[1-3])$", sq_period)
            if not m:
                continue
            yr, qtr = m.group(1), m.group(2)
            if qtr == "Q1":
                src = dict(sq_cell.get("source") or {})
                vals[sq_period] = {
                    "value": round(float(sq_val), 4),
                    **({"period_end": sq_cell["period_end"]} if sq_cell.get("period_end") else {}),
                    "source": src,
                }
                notes.append(f"{fname}@{sq_period} = single_quarter.{sq_period}")
                continue
            base_keys = (f"FY{yr}H1", f"FY{yr}Q2") if qtr == "Q3" else (f"FY{yr}Q1",)
            base_key = next(
                (
                    bk
                    for bk in base_keys
                    if isinstance(vals.get(bk), dict)
                    and isinstance(vals[bk].get("value"), (int, float))
                    and not isinstance(vals[bk].get("value"), bool)
                ),
                None,
            )
            if base_key is None:
                continue
            ytd_val = round(float(vals[base_key]["value"]) + float(sq_val), 4)
            src = dict(sq_cell.get("source") or {})
            formula = f"{base_key} + single_quarter.{sq_period}"
            src["derived"] = formula
            cell: dict[str, Any] = {
                "value": ytd_val,
                "source": src,
                "note": f"由 {base_key} 累计 + {sq_period} 单季推导累计口径",
            }
            if sq_cell.get("period_end"):
                cell["period_end"] = sq_cell["period_end"]
            if ytd_val == 0.0:
                cell["asserted_zero"] = True
            vals[sq_period] = cell
            notes.append(f"{fname}@{sq_period} = {formula}")
    return notes


def build_fallback_patch(
    symbol: str,
    periods: Sequence[str],
    ir_store: IrMaterialsStore,
    currency: str,
    *,
    period_ends: Optional[dict[str, str]] = None,
    market: Optional[str] = None,
    target_fields: Optional[Sequence[str]] = None,
    cache_dir: Optional[Path] = None,
    max_workers: int = 4,
) -> dict[str, Any]:
    """Build an incremental L1 patch bundle from local IR filing .txt files.

    Designed to be merged with `bundle_io.merge_bundles(base, patch)` so existing
    non-null values are never overwritten. Supports persistent `L1ParseCache`
    lookup and multi-threaded parallel parsing across periods.
    """
    canon = canonical_symbol(symbol)
    mkt = (market or market_code(canon)).lower()
    ccy = currency.upper()
    std_fields = load_standard_fields()
    all_files = ir_store.find_filings(canon)
    cdir = ir_store.company_dir(canon)

    if target_fields is not None:
        fields_to_try = [f for f in target_fields if f in std_fields]
    else:
        fields_to_try = [f for f in _default_fields_for_market(mkt) if f in std_fields]

    cache = L1ParseCache(cache_dir) if cache_dir is not None else None

    from builders.filing_fetcher import is_truncated_pdf_txt

    tasks: list[tuple[str, Path, str]] = []
    for period in periods:
        filing_path = _pick_filing_for_period(all_files, period)
        if filing_path is None:
            continue
        if is_truncated_pdf_txt(filing_path):
            pdf_sib = filing_path.with_suffix(".pdf")
            try:
                ir_store.pdf_to_txt(pdf_sib, filing_path)
            except Exception:
                pass
        try:
            rel_file = filing_path.relative_to(cdir.parent).as_posix()
        except ValueError:
            rel_file = filing_path.name
        tasks.append((period, filing_path, rel_file))

    parsed_by_period: dict[
        str,
        tuple[Optional[str], dict[str, dict[str, Any]], dict[str, str], Optional[dict[str, Any]]],
    ] = {}
    if len(tasks) <= 1:
        for period, filing_path, rel_file in tasks:
            parsed_by_period[period] = _parse_filing_cached(
                filing_path, rel_file, mkt, fields_to_try, cache
            )
    else:
        workers = max(1, min(max_workers, len(tasks)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            fut_map = {
                period: pool.submit(
                    _parse_filing_cached, filing_path, rel_file, mkt, fields_to_try, cache
                )
                for period, filing_path, rel_file in tasks
            }
            for period, fut in fut_map.items():
                parsed_by_period[period] = fut.result()

    ccy_counts: dict[str, int] = {}
    for _period, (det_ccy, _hits, _misses, _fs) in parsed_by_period.items():
        if det_ccy:
            ccy_counts[det_ccy] = ccy_counts.get(det_ccy, 0) + 1
    detected_currency: Optional[str] = (
        max(ccy_counts.items(), key=lambda kv: kv[1])[0] if ccy_counts else None
    )

    patch_fields: dict[str, dict[str, Any]] = {}
    fin_sub_supplemental: dict[str, dict[str, Any]] = {}
    notes: list[str] = []

    for period, _filing_path, _rel_file in tasks:
        _det_ccy, hits_map, misses_map, fs_data = parsed_by_period[period]
        if isinstance(fs_data, dict) and fs_data:
            fs_copy = dict(fs_data)
            fs_copy["unit"] = f"{ccy}_mn"
            fin_sub_supplemental[period] = fs_copy
        pe = (period_ends or {}).get(period) or _default_period_end(period)

        for fname in fields_to_try:
            spec = std_fields.get(fname)
            if spec is None:
                continue
            hit_data = hits_map.get(fname)
            if hit_data is None:
                reason = misses_map.get(fname)
                if reason:
                    notes.append(f"{fname}@{period}: {reason}")
                continue

            is_shares = fname in SHARES_FIELDS
            unit_val = (
                "shares"
                if is_shares
                else (f"{ccy}_ps" if fname in PER_SHARE_FIELDS else f"{ccy}_mn")
            )
            entry = patch_fields.setdefault(
                fname,
                {
                    "unit": unit_val,
                    "cumulative": CUMULATIVE_BY_STATEMENT[spec["statement"]],
                    "values": {},
                },
            )
            if fname == "deferred_revenue":
                entry.setdefault("basis", "current")
            val_num = float(hit_data["value_mn"])
            cell: dict[str, Any] = {
                "value": val_num,
                "source": dict(hit_data["source"]),
            }
            if pe:
                cell["period_end"] = pe
            if hit_data.get("note"):
                cell["note"] = hit_data["note"]
            if val_num == 0.0:
                cell["asserted_zero"] = True
            if (
                hit_data.get("is_single_quarter")
                and spec["statement"] == "income"
                and not period.endswith("Q1")
            ):
                cell.setdefault("note", "原表仅披露单季（止3个月），无累计列")
                entry.setdefault("single_quarter", {})[period] = cell
            else:
                entry["values"][period] = cell

    ytd_notes = derive_ytd_from_single_quarter(patch_fields)
    if ytd_notes:
        notes.extend(f"单季推导累计: {n}" for n in ytd_notes)

    # HK comparative-column backfill: when a requested period (e.g. FY2025Q3) has no standalone
    # filing on disk, fall back to the prior-year comparative column of next year's same-period
    # filing (e.g. FY2026Q3) for income statement items.
    if mkt == "hk":
        period_set = {p for p, _, _ in tasks}
        comp_fields = [f for f in fields_to_try if f in _HK_COMPARATIVE_INCOME_FIELDS]
        if comp_fields:
            for req_p in periods:
                if req_p in period_set:
                    continue
                m_per = re.match(r"^FY(\d{4})(Q[1-4]|H[12])?$", str(req_p or ""))
                if not m_per:
                    continue
                next_p = f"FY{int(m_per.group(1)) + 1}{m_per.group(2) or ''}"
                next_filing = _pick_filing_for_period(all_files, next_p)
                if next_filing is None:
                    continue
                try:
                    rel_next = next_filing.relative_to(cdir.parent).as_posix()
                except ValueError:
                    rel_next = next_filing.name
                try:
                    raw_text = next_filing.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                doc_next = _compact(raw_text.splitlines(), is_markdown=_is_markdown_rel_file(rel_next))
                pe_comp = (period_ends or {}).get(req_p) or _default_period_end(req_p)
                for fname in comp_fields:
                    spec = std_fields.get(fname)
                    if spec is None:
                        continue
                    existing_vals = (patch_fields.get(fname) or {}).get("values") or {}
                    if req_p in existing_vals:
                        continue
                    hit, _err = _extract_hk_field_from_doc(doc_next, fname, rel_next, col_offset=1)
                    if hit is None:
                        continue
                    val_num = float(hit.value_mn)
                    # Magnitude guard against multi-currency / column-shift errors (e.g. USD column ~1/7 of RMB):
                    # require ratio vs adjacent same-field period in [0.2, 5.0] when reference exists.
                    ref_val: Optional[float] = None
                    if next_p in existing_vals and isinstance(existing_vals[next_p], dict):
                        rv = existing_vals[next_p].get("value")
                        if isinstance(rv, (int, float)) and abs(float(rv)) > 0:
                            ref_val = float(rv)
                    if ref_val is None:
                        for _pk, _cv in existing_vals.items():
                            if isinstance(_cv, dict) and isinstance(_cv.get("value"), (int, float)) and abs(float(_cv["value"])) > 0:
                                ref_val = float(_cv["value"])
                                break
                    if ref_val is not None and abs(val_num) > 0:
                        ratio = abs(val_num) / abs(ref_val)
                        if ratio < 0.2 or ratio > 5.0:
                            notes.append(
                                f"{fname}@{req_p}: 比较列量级校验拒绝（{val_num} vs 相邻期 {ref_val}，比值 {ratio:.2f} 超出 [0.2, 5.0]）"
                            )
                            continue
                    unit_val = f"{ccy}_ps" if fname in PER_SHARE_FIELDS else f"{ccy}_mn"
                    entry = patch_fields.setdefault(
                        fname,
                        {
                            "unit": unit_val,
                            "cumulative": CUMULATIVE_BY_STATEMENT[spec["statement"]],
                            "values": {},
                        },
                    )
                    cell: dict[str, Any] = {
                        "value": val_num,
                        "source": dict(hit.source),
                    }
                    if pe_comp:
                        cell["period_end"] = pe_comp
                    if hit.note:
                        cell["note"] = hit.note
                    if val_num == 0.0:
                        cell["asserted_zero"] = True
                    if (
                        hit.is_single_quarter
                        and spec["statement"] == "income"
                        and not req_p.endswith("Q1")
                    ):
                        entry.setdefault("single_quarter", {})[req_p] = cell
                    else:
                        entry["values"][req_p] = cell

    result: dict[str, Any] = {
        "schema_version": "1.0",
        "meta": {},
        "fields": patch_fields,
        "issues": [],
        "_fallback_notes": notes,
        "_detected_currency": detected_currency,
    }
    if fin_sub_supplemental:
        result["_fin_sub_supplemental"] = fin_sub_supplemental
    return result
