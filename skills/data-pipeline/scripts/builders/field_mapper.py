"""Map structured financials envelopes (westock / hithink / sec_xbrl) to invest-shared standard fields."""

from __future__ import annotations

import calendar
import math
from datetime import date, datetime
from typing import Any, Optional

from builders._shared import load_standard_fields
from core.protocol import Envelope
from core.symbols import market_code

# Expenses & cash outflows normalized to positive values (contract §4)
POSITIVE_NORMALIZED_FIELDS: frozenset[str] = frozenset(
    {
        "operating_cost",
        "sell_expense",
        "admin_expense",
        "sga_expense",
        "rd_expense",
        "tax_surcharge",
        "income_tax",
        "capital_expenditure",
        "capital_expenditure_accrual",
        "interest_expense",
        "dividends_paid",
        "buyback_paid",
    }
)

# Net cash flows preserve sign
SIGNED_CASHFLOW_FIELDS: frozenset[str] = frozenset(
    {
        "operating_cash_flow",
        "investing_cash_flow",
        "financing_cash_flow",
    }
)

PER_SHARE_FIELDS: frozenset[str] = frozenset(
    {
        "basic_eps",
        "diluted_eps",
        "close",
        "dividend_per_share",
    }
)

SHARES_FIELDS: frozenset[str] = frozenset(
    {
        "total_shares",
        "circ_shares",
        "weighted_avg_shares",
    }
)

CUMULATIVE_BY_STATEMENT: dict[str, bool] = {
    "income": True,
    "cashflow": True,
    "balance": False,
    "market": False,
}

# Explicit anti-poison keys that must NEVER be mapped to standard fields
POISON_KEYS_GLOBAL: frozenset[str] = frozenset({"CashReceiptsfope"})
POISON_KEYS_HK: frozenset[str] = frozenset({"TotalAccountReceivable"})

# Additional provider-specific key mappings beyond standard-fields.json aliases.
# Format: (statement_or_any, standard_field) -> ordered candidate source keys
_EXTRA_SOURCE_KEYS: dict[str, tuple[str, ...]] = {
    "total_revenue": (
        "TotalOperatingRevenue",
        "TotalRevenue",
        "Revenue",
        "TotalRevenues",
    ),
    "operating_revenue": (
        "OperatingRevenue",
        "Revenue",
        "OperatingIncome",
        "MainOperatingRevenue",
        "主营业务收入",
    ),
    "operating_cost": (
        "OperatingCost",
        "CostOfRevenue",
        "OperExpenses",
        "CostOfSales",
        "Cost of revenue",
    ),
    "gross_profit": ("GrossProfit",),
    "sell_expense": (
        "OperatingExpense",
        "SalesExpense",
        "SellingDistributionExpenses",
        "SellingExpenses",
    ),
    "admin_expense": (
        "TotalAdminExpense",
        "AdministrationExpense",
        "AdministrativeExpenses",
        "administrative_expenses",
    ),
    "sga_expense": (
        "SGA",
        "SellingGeneralAndAdministrativeExpense",
        "SellingGeneralAdministrative",
    ),
    "rd_expense": (
        "RAndD",
        "ResearchAndDevelopmentExpense",
        "Research and development expense",
    ),
    "finance_expense": (
        "FinancialExpense",
        "FinancialCost",
        "FinanceCosts",
        "finance_cost",
    ),
    "tax_surcharge": (
        "TaxSurcharge",
        "TaxesAndSurcharges",
        "Taxes and surcharges",
    ),
    "other_income": ("OtherIncome",),
    "investment_income": ("InvestmentIncome",),
    "fair_value_change": ("FairValueChange",),
    "asset_impairment_loss": ("AssetImpairmentLoss",),
    "goodwill_impairment": ("GoodwillImpairment",),
    "credit_impairment_loss": ("CreditImpairmentLoss",),
    "non_operating_income": ("NonOperatingIncome",),
    "non_operating_expense": ("NonOperatingExpense",),
    "operating_profit": (
        "OperatingProfit",
        "OperatingIncome",
        "EBIT",
    ),
    "total_profit": (
        "TotalProfit",
        "ProfitBeforeTax",
        "PretaxIncome",
        "profit_before_tax",
    ),
    "income_tax": (
        "IncomeTaxExpense",
        "IncomeTax",
    ),
    "net_profit": (
        "NetProfit",
        "NetIncome",
        "NP",
    ),
    "parent_net_profit": (
        "NPParentCompanyOwners",
        "ProfitAttributableToOwners",
        "NetIncome",
    ),
    "minority_interest_income": (
        "ProfitToMinority",
        "NonControllingInterests",
    ),
    "deduct_profit": (
        "NPDeductNonRecurringPL",
        "AdjustedNetProfit",
    ),
    "non_ifrs_net_profit": (
        "NonIFRSNetProfit",
        "NonGAAPNetIncome",
    ),
    "basic_eps": ("BasicEPS",),
    "diluted_eps": ("DilutedEPS",),
    "weighted_avg_shares": (
        "WeightedAverageSharesBasic",
        "WeightedAverageShares",
        "BasicWeightedAverageShares",
    ),
    "depreciation_amortization": (
        "DepreciationAndAmortization",
        "D&A",
    ),
    "interest_expense": ("InterestExpense",),
    "interest_income": ("InterestIncome",),
    "total_assets": ("TotalAssets",),
    "total_liabilities": ("TotalLiability", "TotalLiabilities"),
    "total_equity": (
        "TotalShareholderEquity",
        "TotalEquity",
        "TotalOwnersEquity",
    ),
    "parent_equity": (
        "SEWithoutMI",
        "SeWithoutMinority",
        "EquityAttributableToOwners",
        "TotalShareholderEquity",
        "ShareHolderEquity",
        "CommonStockEquity",
    ),
    "minority_interest_equity": (
        "MinorityInterest",
        "MinorityInterestEquity",
    ),
    "current_assets": ("TotalCurrentAssets",),
    "non_current_assets": ("TotalNonCurrentAssets",),
    "current_liabilities": (
        "TotalCurrentLiability",
        "TotalCurrentLiabilities",
    ),
    "non_current_liabilities": ("TotalNonCurrentLiabilities",),
    "non_current_liabilities_due_1y": ("NonCurrentLiabilityDue1y", "NonCurrentLiabilityIn1Year"),
    "cash_and_equivalents": (
        "CashEquivalents",
        "Cash",
        "cash_end",
    ),
    "term_deposits": (
        "TermDeposits",
        "TimeDeposits",
    ),
    "inventory": ("Inventory", "Inventories"),
    "accounts_receivable": (
        "AccountsReceivable",
        "BillAccReceivable",
        "TotalAccountReceivable",
        "ShortTermReceivable",
    ),
    "notes_receivable": ("NotesReceivable",),
    "prepayment": ("AdvancePayment", "Prepayment", "PrepaidExpenseCurrent"),
    "other_receivables": ("OtherReceivablesED", "OtherReceivableED", "OtherReceivables"),
    "other_current_assets": ("OtherCurrentAssets",),
    "contract_assets": ("ContractAssets",),
    "adv_receipts": ("AdvanceReceipts",),
    "contract_liab": ("ContractLiability", "DeferredRevenueCurrent", "ContractWithCustomerLiabilityCurrent"),
    "deferred_revenue": ("DeferredRevenue", "DeferredIncome", "DeferredRevenueCurrent"),
    "accounts_payable": ("AccountsPayable", "NotAccountsPayable"),
    "notes_payable": ("NotesPayable",),
    "fixed_assets": ("TotalFixedAsset", "FixedAssets", "PPE"),
    "construction_in_progress": ("TConstruInProcess", "ConstruInProcess"),
    "intangible_assets": ("IntangibleAssets",),
    "long_term_deferred_expenses": ("LongTermDeferredExpenses",),
    "goodwill": ("Goodwill", "GoodWill"),
    "long_term_investment": (
        "LongTermInvestment",
        "InvestmentInAssociates",
        "InvestmentInJointVentures",
    ),
    "short_term_debt": ("ShortTermDebt", "ShortTermBorrowings", "ShortTermLoan"),
    "long_term_debt": ("LongTermDebt", "LongTermLoan", "LongtermLoan"),
    "bond_payable": ("BondPayable",),
    "interest_bearing_debt": ("InterestBearDebt", "InterestBearingDebt"),
    "share_capital": ("ShareCapital", "PaidInCapital"),
    "capital_reserve": ("CapitalReserveFund", "SharePremium"),
    "retained_earnings": ("RetainedProfit", "RetainedEarnings"),
    "accounts_receivable_related_party": ("AccountsReceivableRelatedParty",),
    "accounts_payable_related_party": ("AccountsPayableRelatedParty",),
    "operating_cash_flow": (
        "NetOperateCashFlow",
        "CFO",
        "OperatingCashFlow",
    ),
    "investing_cash_flow": ("NetInvestCashFlow", "CFI"),
    "financing_cash_flow": ("NetFinanceCashFlow", "CFF"),
    "capital_expenditure": (
        "CapEx",
        "Purcapitalassents",
        "capital_expenditure_intangible",
        "Purchases of property and equipment",
    ),
    "cash_from_sales": ("GoodsSaleServiceRenderCash",),
    "dividends_paid": (
        "DividendsPaid",
        "DiviProfDistCash",
        "CashDiviPaid",
    ),
    "buyback_paid": (
        "ShareRepurchase",
        "RepurchaseOfCommonStock",
    ),
    "taxes_paid": ("TaxesPaid",),
    "interest_paid": ("InterestPaid",),
    "total_shares": ("CommonSharesOutstanding", "TotalShares"),
    "interest_bearing_debt": ("InterestBearDebt", "InterestBearingDebt", "TotalDebt"),
}

# Market-specific extra source keys, appended AFTER the generic candidates so the
# generic keys keep winning when a source happens to expose both vocabularies.
# HK structured reprints (westock 腾讯自选股) use a completely different statement
# vocabulary from A-share ones; without these the HK bundle silently loses the
# blocking fields parent_net_profit / total_revenue / income_tax.
_MARKET_SOURCE_KEYS: dict[tuple[str, str], tuple[str, ...]] = {
    ("hk", "total_revenue"): ("OperatingIncome",),
    ("hk", "sell_expense"): ("SellExpense",),
    ("hk", "admin_expense"): ("AdminExpense",),
    ("hk", "total_profit"): ("EarningBeforeTax",),
    ("hk", "income_tax"): ("Tax",),
    ("hk", "accounts_payable"): ("TotalAccountsPayable",),
    ("hk", "current_assets"): ("CurrentAssetstota",),
    ("hk", "current_liabilities"): ("CurrentLiabilitytotl",),
    ("hk", "retained_earnings"): ("RetainedProfits",),
}

_FISCAL_MONTHS: dict[str, int] = {
    "Q1": 3,
    "Q2": 6,
    "H1": 6,
    "Q3": 9,
    "H2": 12,
    "Q4": 12,
    "FY": 12,
}


def _add_months(d: date, delta_months: int) -> date:
    m0 = (d.month - 1) + delta_months
    y = d.year + m0 // 12
    m = m0 % 12 + 1
    last_day = calendar.monthrange(y, m)[1]
    return date(y, m, min(d.day, last_day))


def _parse_iso_date(val: Any) -> Optional[date]:
    if not isinstance(val, str):
        return None
    s = val.strip()[:10]
    if len(s) != 10:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_fye(fye: Optional[str]) -> Optional[tuple[int, int]]:
    if not fye:
        return None
    parts = str(fye).strip().split("-")
    if len(parts) != 2:
        return None
    try:
        mm, dd = int(parts[0]), int(parts[1])
        date(2025, mm, dd)
        return mm, dd
    except ValueError:
        return None


def _to_number(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(val) else None
    if isinstance(val, str):
        cleaned = val.strip().replace(",", "")
        if not cleaned or cleaned in ("--", "-", "N/A", "null", "None"):
            return None
        try:
            num = float(cleaned)
            return num if math.isfinite(num) else None
        except ValueError:
            return None
    return None


def _filing_metadata_matches(
    d: date,
    fy: int,
    suffix: str,
    fye: Optional[tuple[int, int]],
    slack: int,
) -> bool:
    """Check that an explicit (fy, fp) actually points at this period end.

    SEC XBRL companyfacts repeats comparative periods inside later filings, so the `fy`/`fp`
    of such rows describe the FILING, not the period (a June-2024 quarter carried inside a
    2025 10-Q arrives with fy=2025). Trusting it relabels the whole history. Accept the
    metadata only when it is consistent with the period end; otherwise fall through to
    date-based inference.
    """
    if fye is None:
        return True
    mm, dd = fye
    try:
        target = _add_months(date(fy, mm, dd), _FISCAL_MONTHS[suffix] - 12)
    except (ValueError, KeyError):
        return False
    allowed = slack if suffix == "FY" else max(slack, 10)
    return abs((d - target).days) <= allowed


def infer_period_key(
    period_end: str,
    *,
    market: str = "cn",
    fiscal_year_end: Optional[str] = None,
    fiscal_calendar: Optional[str] = None,
    fy: Optional[Any] = None,
    fp: Optional[str] = None,
    report_type: Optional[str] = None,
    trust_fy_fp: bool = False,
) -> Optional[str]:
    """Map a period_end date (plus optional fy/fp/fiscal_year_end) to FY key (FY{YYYY} / FY{YYYY}Q{n} / FY{YYYY}H1)."""
    d = _parse_iso_date(period_end)
    if d is None:
        return None

    fye = _parse_fye(fiscal_year_end)
    slack = 7 if fiscal_calendar == "52_53_week" else 5
    # Quarterly period ends drift up to ~6 days under a 52/53-week fiscal calendar
    # (Apple's Mar-2024 quarter ends 03-30, not 03-26), so widen the tolerance.
    quarter_slack = max(slack, 10)

    # 1. Explicit fy + fp metadata from the filing itself (SEC XBRL, HKEX/CNINFO report type).
    # This is authoritative and must beat any date-based guessing: a non-calendar fiscal year
    # (e.g. Apple FY ending late September) would otherwise be relabelled as a calendar Q3.
    if fy is not None and fp is not None:
        try:
            fy_int = int(fy)
        except (TypeError, ValueError):
            fy_int = None
        fp_str = str(fp).strip().upper()
        if fy_int is not None:
            # Q2/H1 are the same half-year point under different conventions:
            # A/H 股用 H1（中报），美股用 Q2.
            if market in ("cn", "hk") and fp_str == "Q2":
                fp_str = "H1"
            elif market == "us" and fp_str == "H1":
                fp_str = "Q2"
            if fp_str in ("FY", "Q4", "ANNUAL", "YEAR"):
                suffix = "FY"
            elif fp_str in ("Q1", "Q2", "H1", "Q3"):
                suffix = fp_str
            else:
                suffix = ""
            if suffix and (
                trust_fy_fp or _filing_metadata_matches(d, fy_int, suffix, fye, slack)
            ):
                return f"FY{fy_int}" if suffix == "FY" else f"FY{fy_int}{suffix}"

    # 2. Explicit fiscal_year_end matching (works for both 12-31 and non-12-31, incl. 52/53-week)
    if fye is not None:
        mm, dd = fye
        # Try candidate fiscal years around d.year
        best: Optional[tuple[int, str]] = None
        candidates_suffix = ("FY", "Q1", "H1", "Q3") if market in ("cn", "hk") else ("FY", "Q1", "Q2", "Q3")
        # If row explicitly specifies fp, honor Q2 vs H1
        fp_norm = str(fp or "").strip().upper()
        if fp_norm == "Q2":
            candidates_suffix = ("FY", "Q1", "Q2", "Q3")
        elif fp_norm == "H1":
            candidates_suffix = ("FY", "Q1", "H1", "Q3")

        for cand_fy in (d.year - 1, d.year, d.year + 1):
            for suf in candidates_suffix:
                target = _add_months(date(cand_fy, mm, dd), _FISCAL_MONTHS[suf] - 12)
                delta = abs((d - target).days)
                if delta <= (slack if suf == "FY" else quarter_slack):
                    key = f"FY{cand_fy}" if suf == "FY" else f"FY{cand_fy}{suf}"
                    if best is None or delta < best[0]:
                        best = (delta, key)
        if best is not None:
            return best[1]

    # 3. Default calendar-year mapping (12-31 fiscal year only).
    # With a non-calendar fiscal year the month a period_end falls in says nothing about the
    # period label, so guessing here would silently mislabel the whole series.
    if fye is not None and fye != (12, 31):
        return None
    month, day = d.month, d.day
    if month == 12 and day >= 25:
        return f"FY{d.year}"
    if month == 1 and day <= 5:
        return f"FY{d.year - 1}"
    if month == 3 and day >= 25:
        return f"FY{d.year}Q1"
    if month == 4 and day <= 5:
        return f"FY{d.year}Q1"
    if month == 6 and day >= 25:
        suf = "Q2" if market == "us" else "H1"
        return f"FY{d.year}{suf}"
    if month == 7 and day <= 5:
        suf = "Q2" if market == "us" else "H1"
        return f"FY{d.year}{suf}"
    if month == 9 and day >= 25:
        return f"FY{d.year}Q3"
    if month == 10 and day <= 5:
        return f"FY{d.year}Q3"

    # Fallback using ReportType if non-standard month
    rt = str(report_type or "").strip().upper()
    if rt in ("FY", "ANNUAL", "YEAR"):
        return f"FY{d.year}"
    if rt in ("Q1", "Q2", "H1", "Q3"):
        return f"FY{d.year}{rt}"
    return None


def _canonical_period_end(pkey: str, fiscal_year_end: str) -> Optional[str]:
    """Compute the canonical period end (YYYY-MM-DD) for a FY key + fiscal year end."""
    fye = _parse_fye(fiscal_year_end)
    if fye is None:
        return None
    mm, dd = fye
    import re as _re

    match = _re.match(r"^FY(\d{4})(Q[1-4]|H[12])?$", pkey)
    if not match:
        return None
    year = int(match.group(1))
    suffix = match.group(2) or "FY"
    months = _FISCAL_MONTHS.get(suffix)
    if months is None:
        return None
    try:
        return _add_months(date(year, mm, dd), months - 12).isoformat()
    except ValueError:
        return None


def infer_fiscal_year_end(rows: list[dict[str, Any]]) -> Optional[str]:
    """Infer MM-DD fiscal_year_end from annual rows when not explicitly provided."""
    for skip_cover in (True, False):
        for row in rows:
            if skip_cover and row.get("fp_trusted"):
                continue
            fp = str(row.get("fp") or row.get("ReportType") or "").strip().upper()
            if fp in ("FY", "ANNUAL", "Q4"):
                d = _parse_iso_date(row.get("_date") or row.get("date"))
                if d is not None:
                    return f"{d.month:02d}-{d.day:02d}"
    return None


def _unit_for_field(field_name: str, currency: str) -> str:
    if field_name in SHARES_FIELDS:
        return "shares"
    if field_name in PER_SHARE_FIELDS:
        return f"{currency}_ps"
    return f"{currency}_mn"


def _scale_value(field_name: str, value: float, unit_scale: float) -> float:
    if field_name in SHARES_FIELDS or field_name in PER_SHARE_FIELDS:
        return round(value, 6)
    # Monetary values -> {currency}_mn (raw currency * unit_scale / 1e6)
    return round((value * unit_scale) / 1e6, 4)


def _allowed_source_keys(
    std_field: str,
    spec: dict[str, Any],
    market: str,
    provider: str,
) -> list[str]:
    """Build ordered source keys for std_field with anti-poison & market-specific guards."""
    # SG&A mutual exclusion: US only fills sga_expense; CN/HK only fill sell_expense/admin_expense
    if market == "us" and std_field in ("sell_expense", "admin_expense"):
        return []
    if market != "us" and std_field == "sga_expense":
        return []

    raw_keys: list[str] = []
    # For US market, Revenue maps to total_revenue (and operating_revenue as fallback);
    # for CN, OperatingRevenue maps to operating_revenue and TotalOperatingRevenue to total_revenue.
    if std_field == "operating_revenue" and market == "cn":
        raw_keys.extend(["OperatingRevenue", "主营业务收入"])
    elif std_field == "total_revenue" and market == "cn":
        raw_keys.extend(["TotalOperatingRevenue"])
    elif std_field == "operating_profit" and market == "us":
        raw_keys.extend(["OperatingIncome", "OperatingProfit", "EBIT"])
    elif std_field == "operating_revenue" and market == "us":
        # Avoid mapping US OperatingIncome (EBIT!) into operating_revenue!
        raw_keys.extend(["Revenue", "OperatingRevenue", "TotalOperatingRevenue"])
    else:
        raw_keys.extend(_EXTRA_SOURCE_KEYS.get(std_field, ()))
        for alias in spec.get("aliases", []):
            if alias not in raw_keys:
                raw_keys.append(alias)
        for extra in _MARKET_SOURCE_KEYS.get((market, std_field), ()):
            if extra not in raw_keys:
                raw_keys.append(extra)

    # Filter out poisoned keys
    filtered: list[str] = []
    for key in raw_keys:
        if key in POISON_KEYS_GLOBAL:
            continue
        if market == "hk" and std_field == "accounts_receivable" and key in POISON_KEYS_HK:
            continue
        if market == "us" and std_field == "operating_revenue" and key == "OperatingIncome":
            continue
        if key not in filtered:
            filtered.append(key)
    return filtered


def _extract_disclosure_date(row: dict[str, Any], as_of: Optional[str]) -> Optional[str]:
    as_of_d = _parse_iso_date(as_of) if as_of else None
    for key in ("disclosed_at", "InfoPublDate", "filed", "publish_date", "PublishDate"):
        d = _parse_iso_date(row.get(key))
        if d is None:
            continue
        if as_of_d is not None and d > as_of_d:
            continue
        return d.isoformat()
    return None


def _make_cell_source(
    provider: str,
    matched_key: str,
    row: dict[str, Any],
    period_end: str,
) -> dict[str, Any]:
    """Build contract-compliant cell source metadata; sec_xbrl is L1 official filing data."""
    if provider == "sec_xbrl":
        fp_u = str(row.get("fp") or "").strip().upper()
        default_form = "10-K" if fp_u in ("FY", "ANNUAL", "Q4", "") else "10-Q"
        form = str(row.get("form") or default_form).strip()
        filed = str(row.get("filed") or row.get("InfoPublDate") or period_end)[:10]
        return {
            "tier": "L1",
            "anchor": "section",
            "file": f"sec_edgar/{form}/{filed}",
            "section": f"SEC EDGAR XBRL {form} ({filed})",
            "quote": f"SEC EDGAR XBRL {form} filed {filed}",
            "provider": "sec_xbrl",
            "field": matched_key,
        }
    return {
        "tier": "L2",
        "provider": provider,
        "field": matched_key,
    }


def map_financials_envelope(
    envelope: Envelope | dict[str, Any],
    *,
    market: Optional[str] = None,
    currency: Optional[str] = None,
    fiscal_year_end: Optional[str] = None,
    fiscal_calendar: Optional[str] = None,
    as_of: Optional[str] = None,
    unit_scale: float = 1.0,
) -> tuple[dict[str, dict[str, Any]], dict[str, str], dict[str, str]]:
    """Map a financials Envelope into (fields_dict, disclosures_dict, period_ends_dict).

    Returns:
        fields_dict: {std_field: {"unit": ..., "cumulative": bool, "values": {FY_key: {...}}}}
        disclosures_dict: {FY_key: "YYYY-MM-DD"} (filtered <= as_of)
        period_ends_dict: {FY_key: "YYYY-MM-DD"}
    """
    env_dict = envelope.to_dict() if isinstance(envelope, Envelope) else dict(envelope)
    symbol = str(env_dict.get("symbol") or "")
    provider = str(env_dict.get("provider") or "unknown")
    data = env_dict.get("data") or {}
    if not isinstance(data, dict):
        return {}, {}, {}

    mkt = (market or (market_code(symbol) if symbol else "cn")).lower()
    ccy = (currency or env_dict.get("ccy") or ("USD" if mkt == "us" else "CNY")).upper()
    as_of_str = as_of or env_dict.get("as_of")
    std_fields = load_standard_fields()

    # Check if envelope data specifies a unit_scale override
    if isinstance(data.get("unit_scale"), (int, float)) and data["unit_scale"] > 0:
        unit_scale = float(data["unit_scale"])

    # Determine effective fiscal_year_end
    eff_fye = fiscal_year_end
    if eff_fye is None and mkt == "us":
        all_rows = [
            r
            for tbl in ("income", "balance", "cashflow")
            for r in (data.get(tbl) or [])
            if isinstance(r, dict)
        ]
        eff_fye = infer_fiscal_year_end(all_rows)

    # Group standard fields by statement
    fields_by_stmt: dict[str, list[tuple[str, dict[str, Any]]]] = {
        "income": [],
        "balance": [],
        "cashflow": [],
        "market": [],
    }
    for fname, spec in std_fields.items():
        stmt = spec.get("statement")
        if stmt in fields_by_stmt:
            fields_by_stmt[stmt].append((fname, spec))

    out_fields: dict[str, dict[str, Any]] = {}
    disclosures: dict[str, str] = {}
    period_ends: dict[str, str] = {}

    table_specs: list[tuple[str, list[tuple[str, dict[str, Any]]]]] = [
        ("income", fields_by_stmt["income"]),
        ("balance", fields_by_stmt["balance"] + fields_by_stmt["market"]),
        ("cashflow", fields_by_stmt["cashflow"]),
    ]

    for tbl_name, candidate_fields in table_specs:
        rows = data.get(tbl_name)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_date = row.get("_date") or row.get("date") or row.get("EndDate")
            pe_date = _parse_iso_date(raw_date)
            if pe_date is None:
                continue
            pe_iso = pe_date.isoformat()

            pkey = infer_period_key(
                pe_iso,
                market=mkt,
                fiscal_year_end=eff_fye,
                fiscal_calendar=fiscal_calendar,
                fy=row.get("fy"),
                fp=row.get("fp"),
                report_type=row.get("ReportType"),
                trust_fy_fp=bool(row.get("fp_trusted")),
            )
            if pkey is None:
                continue

            # dei cover-page facts carry the filing date, not the fiscal period end.
            pe_effective = pe_iso
            if row.get("fp_trusted") and eff_fye:
                pe_effective = _canonical_period_end(pkey, eff_fye) or pe_iso

            # Ensure period_end uniqueness per pkey
            if pkey not in period_ends:
                period_ends[pkey] = pe_effective

            disc = _extract_disclosure_date(row, as_of_str)
            if disc is not None:
                prev_disc = disclosures.get(pkey)
                if prev_disc is None or disc < prev_disc:
                    disclosures[pkey] = disc

            # Row-level unit_scale override if present
            row_scale = unit_scale
            if isinstance(row.get("unit_scale"), (int, float)) and row["unit_scale"] > 0:
                row_scale = float(row["unit_scale"])

            for fname, spec in candidate_fields:
                keys = _allowed_source_keys(fname, spec, mkt, provider)
                if not keys:
                    continue
                matched_val: Optional[float] = None
                matched_key: Optional[str] = None
                for k in keys:
                    if k in row and row[k] is not None:
                        num = _to_number(row[k])
                        if num is not None:
                            matched_val = num
                            matched_key = k
                            break
                if matched_val is None:
                    continue

                if fname in POSITIVE_NORMALIZED_FIELDS:
                    matched_val = abs(matched_val)

                scaled = _scale_value(fname, matched_val, row_scale)
                stmt = spec["statement"]
                entry = out_fields.setdefault(
                    fname,
                    {
                        "unit": _unit_for_field(fname, ccy),
                        "cumulative": CUMULATIVE_BY_STATEMENT[stmt],
                        "values": {},
                    },
                )
                if fname == "deferred_revenue":
                    # 只有「流动项」与「附注合计」两种口径，同一字段不得混装（契约 §4）。
                    entry.setdefault(
                        "basis", "current" if "Current" in matched_key else "total"
                    )
                # Keep first non-null value for a period (do not clobber with secondary rows)
                if pkey in entry["values"] and entry["values"][pkey].get("value") is not None:
                    continue

                source_obj = _make_cell_source(provider, matched_key, row, period_ends[pkey])
                cell_note: Optional[str] = None
                if fname == "sga_expense" and isinstance(row.get("_sga_derived"), dict):
                    sga_info = row["_sga_derived"]
                    source_obj["derived"] = sga_info.get(
                        "formula", "SellingAndMarketingExpense + GeneralAndAdministrativeExpense"
                    )
                    sm_mn = round(float(sga_info["sell_and_marketing"]) * row_scale / 1e6, 4)
                    ga_mn = round(float(sga_info["general_and_admin"]) * row_scale / 1e6, 4)
                    cell_note = f"S&M={sm_mn}, G&A={ga_mn} ({ccy}_mn)"
                elif fname == "fixed_assets" and row.get("_fixed_assets_derived"):
                    source_obj["derived"] = str(row["_fixed_assets_derived"])
                split_info = row.get("_split_adjusted")
                if isinstance(split_info, dict) and matched_key in split_info:
                    sp = split_info[matched_key]
                    factor = float(sp.get("factor") or 1.0)
                    sp_note = f"已按拆股因子 {factor:g}x 回溯对齐至拆股后口径"
                    cell_note = f"{cell_note}；{sp_note}" if cell_note else sp_note
                cell: dict[str, Any] = {
                    "value": scaled,
                    "period_end": period_ends[pkey],
                    "source": source_obj,
                }
                if cell_note:
                    cell["note"] = cell_note
                if scaled == 0.0:
                    cell["asserted_zero"] = True
                entry["values"][pkey] = cell

    # Special A-share quirk: some structured providers put deduct_profit (NPDeductNonRecurringPL)
    # on balance sheet rows — check balance rows if income didn't have it.
    if "deduct_profit" not in out_fields and isinstance(data.get("balance"), list):
        spec = std_fields["deduct_profit"]
        keys = _allowed_source_keys("deduct_profit", spec, mkt, provider)
        for row in data["balance"]:
            if not isinstance(row, dict):
                continue
            pe_date = _parse_iso_date(row.get("_date") or row.get("date"))
            if pe_date is None:
                continue
            pkey = infer_period_key(
                pe_date.isoformat(),
                market=mkt,
                fiscal_year_end=eff_fye,
                fiscal_calendar=fiscal_calendar,
                fy=row.get("fy"),
                fp=row.get("fp"),
            )
            if pkey is None:
                continue
            for k in keys:
                num = _to_number(row.get(k))
                if num is not None:
                    scaled = _scale_value("deduct_profit", num, unit_scale)
                    entry = out_fields.setdefault(
                        "deduct_profit",
                        {
                            "unit": _unit_for_field("deduct_profit", ccy),
                            "cumulative": True,
                            "values": {},
                        },
                    )
                    if pkey not in entry["values"]:
                        pe_str = period_ends.get(pkey, pe_date.isoformat())
                        cell = {
                            "value": scaled,
                            "period_end": pe_str,
                            "source": _make_cell_source(provider, k, row, pe_str),
                        }
                        if scaled == 0.0:
                            cell["asserted_zero"] = True
                        entry["values"][pkey] = cell
                    break

    return out_fields, disclosures, period_ends
