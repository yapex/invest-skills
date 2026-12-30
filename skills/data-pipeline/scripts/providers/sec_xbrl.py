"""sec_xbrl provider — SEC EDGAR XBRL Company Facts（美股深历史财务一等公民）。

功能：
- 直连 https://data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json
- Ticker -> CIK 映射缓存于 PipelineConfig.cache_dir / "sec_company_tickers.json"
- 同时解析 us-gaap 与 ifrs-full（兼容中概 ADR 20-F），以及 dei 股本概念
- 按 10-K / 10-Q / 20-F 表单与 start/end/filed 提取完整年报（FY）与单季报（Q）序列（10 年+）
- 同期间同科目按 filed 最新去重，跨财年自动衔接历史 XBRL tag 变更
- 每行附带 _date / date / code / filed / form / fy / fp / frame / ReportType 元数据
"""

from __future__ import annotations

import json
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from core.config import PipelineConfig, load_config
from core.http_client import http_get
from core.io_utils import atomic_write_text
from core.protocol import Envelope
from core.symbols import bare_code, canonical_symbol, market_code

_TICKER_MAP_LOCK = threading.Lock()

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
TICKER_CACHE_FILENAME = "sec_company_tickers.json"
TICKER_CACHE_TTL_SECONDS = 7 * 86400
TIMEOUT = 30.0

_ANNUAL_FORMS = frozenset({"10-K", "10-K/A", "20-F", "20-F/A"})
_QUARTERLY_FORMS = frozenset({"10-Q", "10-Q/A"})
_ALLOWED_FORMS = _ANNUAL_FORMS | _QUARTERLY_FORMS

# (target_field, unit_kind, [(taxonomy, tag), ...])
# unit_kind: "currency" | "per_share" | "shares"
FieldSpec = tuple[str, str, tuple[tuple[str, str], ...]]

INCOME_SPECS: tuple[FieldSpec, ...] = (
    (
        "Revenue",
        "currency",
        (
            ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
            ("us-gaap", "Revenues"),
            ("us-gaap", "SalesRevenueNet"),
            ("us-gaap", "SalesRevenueGoodsNet"),
            ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax"),
            ("us-gaap", "SalesRevenueServicesNet"),
            ("ifrs-full", "Revenue"),
            ("ifrs-full", "RevenueFromContractsWithCustomers"),
        ),
    ),
    (
        "CostOfRevenue",
        "currency",
        (
            ("us-gaap", "CostOfGoodsAndServicesSold"),
            ("us-gaap", "CostOfRevenue"),
            ("us-gaap", "CostOfGoodsSold"),
            ("us-gaap", "CostOfServices"),
            ("ifrs-full", "CostOfSales"),
        ),
    ),
    (
        "GrossProfit",
        "currency",
        (
            ("us-gaap", "GrossProfit"),
            ("ifrs-full", "GrossProfit"),
        ),
    ),
    (
        "_ServicesRevenue",
        "currency",
        (
            ("us-gaap", "SalesRevenueServicesNet"),
        ),
    ),
    (
        "_GoodsRevenue",
        "currency",
        (
            ("us-gaap", "SalesRevenueGoodsNet"),
        ),
    ),
    (
        "_CostOfServices",
        "currency",
        (
            ("us-gaap", "CostOfServices"),
        ),
    ),
    (
        "OperatingIncome",
        "currency",
        (
            ("us-gaap", "OperatingIncomeLoss"),
            ("ifrs-full", "ProfitLossFromOperatingActivities"),
        ),
    ),
    (
        "NetIncome",
        "currency",
        (
            ("us-gaap", "NetIncomeLoss"),
            ("us-gaap", "ProfitLoss"),
            ("us-gaap", "NetIncomeLossAvailableToCommonStockholdersBasic"),
            ("ifrs-full", "ProfitLossAttributableToOwnersOfParent"),
            ("ifrs-full", "ProfitLoss"),
        ),
    ),
    (
        "BasicEPS",
        "per_share",
        (
            ("us-gaap", "EarningsPerShareBasic"),
            ("ifrs-full", "BasicEarningsLossPerShare"),
        ),
    ),
    (
        "DilutedEPS",
        "per_share",
        (
            ("us-gaap", "EarningsPerShareDiluted"),
            ("ifrs-full", "DilutedEarningsLossPerShare"),
        ),
    ),
    (
        "RAndD",
        "currency",
        (
            ("us-gaap", "ResearchAndDevelopmentExpense"),
            ("ifrs-full", "ResearchAndDevelopmentExpense"),
        ),
    ),
    (
        "SellExpense",
        "currency",
        (
            ("us-gaap", "SellingAndMarketingExpense"),
            ("us-gaap", "SellingExpense"),
            ("ifrs-full", "DistributionCosts"),
        ),
    ),
    (
        "AdminExpense",
        "currency",
        (
            ("us-gaap", "GeneralAndAdministrativeExpense"),
            ("ifrs-full", "AdministrativeExpense"),
        ),
    ),
    (
        "SGA",
        "currency",
        (
            ("us-gaap", "SellingGeneralAndAdministrativeExpense"),
            ("ifrs-full", "SellingGeneralAndAdministrativeExpense"),
        ),
    ),
    (
        "InterestExpense",
        "currency",
        (
            ("us-gaap", "InterestExpense"),
            ("us-gaap", "InterestExpenseDebt"),
            ("us-gaap", "InterestAndDebtExpense"),
            ("us-gaap", "InterestExpenseNonoperating"),
            ("us-gaap", "InterestExpenseBorrowings"),
            ("us-gaap", "InterestExpenseOther"),
            ("ifrs-full", "FinanceCosts"),
        ),
    ),
    (
        "IncomeTax",
        "currency",
        (
            ("us-gaap", "IncomeTaxExpenseBenefit"),
            ("ifrs-full", "IncomeTaxExpenseContinuingOperations"),
        ),
    ),
    (
        "TotalProfit",
        "currency",
        (
            (
                "us-gaap",
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
            ),
            ("us-gaap", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"),
            ("ifrs-full", "ProfitLossBeforeTax"),
        ),
    ),
    (
        "WeightedAverageSharesBasic",
        "shares",
        (
            ("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic"),
            ("ifrs-full", "WeightedAverageShares"),
        ),
    ),
    (
        "WeightedAverageSharesDiluted",
        "shares",
        (
            ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding"),
            ("ifrs-full", "AdjustedWeightedAverageShares"),
        ),
    ),
)

BALANCE_SPECS: tuple[FieldSpec, ...] = (
    (
        "TotalAssets",
        "currency",
        (
            ("us-gaap", "Assets"),
            ("ifrs-full", "Assets"),
        ),
    ),
    (
        "TotalCurrentAssets",
        "currency",
        (
            ("us-gaap", "AssetsCurrent"),
            ("ifrs-full", "CurrentAssets"),
        ),
    ),
    (
        "TotalLiability",
        "currency",
        (
            ("us-gaap", "Liabilities"),
            ("ifrs-full", "Liabilities"),
        ),
    ),
    (
        "TotalCurrentLiabilities",
        "currency",
        (
            ("us-gaap", "LiabilitiesCurrent"),
            ("ifrs-full", "CurrentLiabilities"),
        ),
    ),
    (
        "TotalShareholderEquity",
        "currency",
        (
            ("us-gaap", "StockholdersEquity"),
            ("us-gaap", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
            ("ifrs-full", "EquityAttributableToOwnersOfParent"),
            ("ifrs-full", "Equity"),
        ),
    ),
    (
        "CashEquivalents",
        "currency",
        (
            ("us-gaap", "CashAndCashEquivalentsAtCarryingValue"),
            ("us-gaap", "CashCashEquivalentsAndShortTermInvestments"),
            ("us-gaap", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"),
            ("ifrs-full", "CashAndCashEquivalents"),
        ),
    ),
    (
        "ShortTermInvestments",
        "currency",
        (
            ("us-gaap", "ShortTermInvestments"),
            ("us-gaap", "MarketableSecuritiesCurrent"),
            ("us-gaap", "AvailableForSaleSecuritiesDebtSecuritiesCurrent"),
            ("us-gaap", "AvailableForSaleSecuritiesCurrent"),
            ("ifrs-full", "CurrentFinancialAssets"),
        ),
    ),
    (
        "AccountsReceivable",
        "currency",
        (
            ("us-gaap", "AccountsReceivableNetCurrent"),
            ("us-gaap", "ReceivablesNetCurrent"),
            ("ifrs-full", "TradeAndOtherCurrentReceivables"),
        ),
    ),
    (
        "Inventory",
        "currency",
        (
            ("us-gaap", "InventoryNet"),
            ("us-gaap", "InventoryFinishedGoodsNetOfReserves"),
            ("us-gaap", "InventoryFinishedGoods"),
            ("ifrs-full", "Inventories"),
        ),
    ),
    (
        "LongTermDebt",
        "currency",
        (
            ("us-gaap", "LongTermDebtNoncurrent"),
            ("us-gaap", "LongTermDebt"),
            ("us-gaap", "LongTermDebtAndCapitalLeaseObligations"),
            ("ifrs-full", "NoncurrentBorrowings"),
            ("ifrs-full", "Borrowings"),
        ),
    ),
    (
        "ShortTermDebt",
        "currency",
        (
            ("us-gaap", "ShortTermBorrowings"),
            ("us-gaap", "DebtCurrent"),
            ("us-gaap", "LongTermDebtCurrent"),
            ("us-gaap", "CommercialPaper"),
            ("ifrs-full", "CurrentBorrowings"),
        ),
    ),
    (
        "CommercialPaper",
        "currency",
        (("us-gaap", "CommercialPaper"),),
    ),
    (
        "LongTermMarketableSecurities",
        "currency",
        (
            ("us-gaap", "MarketableSecuritiesNoncurrent"),
            ("us-gaap", "AvailableForSaleSecuritiesDebtSecuritiesNoncurrent"),
            ("us-gaap", "AvailableForSaleSecuritiesNoncurrent"),
        ),
    ),
    (
        "Goodwill",
        "currency",
        (
            ("us-gaap", "Goodwill"),
            ("ifrs-full", "Goodwill"),
        ),
    ),
    (
        "TotalFixedAsset",
        "currency",
        (
            ("us-gaap", "PropertyPlantAndEquipmentNet"),
            (
                "us-gaap",
                "PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization",
            ),
            ("ifrs-full", "PropertyPlantAndEquipment"),
        ),
    ),
    (
        "PPE_Gross",
        "currency",
        (
            ("us-gaap", "PropertyPlantAndEquipmentGross"),
        ),
    ),
    (
        "PPE_AccumDep",
        "currency",
        (
            ("us-gaap", "AccumulatedDepreciationDepletionAndAmortizationPropertyPlantAndEquipment"),
        ),
    ),
    (
        "LongTermBankLoans",
        "currency",
        (("us-gaap", "LongTermLoansFromBank"),),
    ),
    (
        "SeniorLongTermNotes",
        "currency",
        (("us-gaap", "SeniorLongTermNotes"),),
    ),
    (
        "SeniorNotesCurrent",
        "currency",
        (("us-gaap", "SeniorNotesCurrent"),),
    ),
    (
        "DeferredRevenueCurrent",
        "currency",
        (
            ("us-gaap", "ContractWithCustomerLiabilityCurrent"),
            ("us-gaap", "DeferredRevenueCurrent"),
            ("ifrs-full", "ContractLiabilitiesCurrent"),
            ("ifrs-full", "DeferredIncomeCurrent"),
            ("us-gaap", "ContractWithCustomerLiability"),
            ("us-gaap", "DeferredRevenue"),
        ),
    ),
    (
        "MinorityInterest",
        "currency",
        (
            ("us-gaap", "MinorityInterest"),
            ("ifrs-full", "NoncontrollingInterests"),
        ),
    ),
    (
        "AccountsPayable",
        "currency",
        (
            ("us-gaap", "AccountsPayableCurrent"),
            ("ifrs-full", "TradeAndOtherCurrentPayables"),
        ),
    ),
    (
        "PrepaidExpenseCurrent",
        "currency",
        (
            ("us-gaap", "PrepaidExpense"),
            ("us-gaap", "PrepaidExpenseCurrent"),
            ("us-gaap", "OtherPrepaidExpenseCurrent"),
            ("us-gaap", "PrepaidExpenseAndOtherAssetsCurrent"),
            ("ifrs-full", "PrepaidExpenses"),
        ),
    ),
    (
        "OtherReceivables",
        "currency",
        (
            ("us-gaap", "OtherReceivablesNetCurrent"),
            ("us-gaap", "NontradeReceivablesCurrent"),
            ("us-gaap", "OtherReceivables"),
            ("ifrs-full", "OtherCurrentReceivables"),
        ),
    ),
    (
        "ConstruInProcess",
        "currency",
        (
            ("us-gaap", "ConstructionInProgressGross"),
            ("us-gaap", "ConstructionInProgress"),
            ("ifrs-full", "ConstructionInProgress"),
        ),
    ),
    (
        "CommonSharesOutstanding",
        "shares",
        (
            ("us-gaap", "CommonStockSharesOutstanding"),
            ("dei", "EntityCommonStockSharesOutstanding"),
            ("ifrs-full", "NumberOfSharesIssued"),
        ),
    ),
)

CASHFLOW_SPECS: tuple[FieldSpec, ...] = (
    (
        "NetOperateCashFlow",
        "currency",
        (
            ("us-gaap", "NetCashProvidedByUsedInOperatingActivities"),
            ("us-gaap", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
            ("ifrs-full", "CashFlowsFromUsedInOperatingActivities"),
        ),
    ),
    (
        "CapEx",
        "currency",
        (
            ("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment"),
            ("us-gaap", "CapitalExpendituresIncurredButNotYetPaid"),
            ("us-gaap", "PaymentsToAcquireProductiveAssets"),
            ("us-gaap", "PaymentsToAcquireOtherPropertyPlantAndEquipment"),
            ("ifrs-full", "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"),
        ),
    ),
    (
        "DividendsPaid",
        "currency",
        (
            ("us-gaap", "PaymentsOfDividendsCommonStock"),
            ("us-gaap", "PaymentsOfDividends"),
            ("us-gaap", "PaymentsOfOrdinaryDividends"),
            ("ifrs-full", "DividendsPaidClassifiedAsFinancingActivities"),
        ),
    ),
    (
        "ShareRepurchase",
        "currency",
        (
            ("us-gaap", "PaymentsForRepurchaseOfCommonStock"),
            ("us-gaap", "PaymentsForRepurchaseOfEquity"),
            ("ifrs-full", "PurchaseOfTreasuryShares"),
        ),
    ),
    (
        "NetInvestCashFlow",
        "currency",
        (
            ("us-gaap", "NetCashProvidedByUsedInInvestingActivities"),
            ("us-gaap", "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations"),
            ("ifrs-full", "CashFlowsFromUsedInInvestingActivities"),
        ),
    ),
    (
        "NetFinanceCashFlow",
        "currency",
        (
            ("us-gaap", "NetCashProvidedByUsedInFinancingActivities"),
            ("us-gaap", "NetCashProvidedByUsedInFinancingActivitiesContinuingOperations"),
            ("ifrs-full", "CashFlowsFromUsedInFinancingActivities"),
        ),
    ),
    (
        "DepreciationAndAmortization",
        "currency",
        (
            ("us-gaap", "DepreciationDepletionAndAmortization"),
            ("us-gaap", "DepreciationAndAmortization"),
            ("us-gaap", "Depreciation"),
            ("ifrs-full", "DepreciationAndAmortisationExpense"),
        ),
    ),
    (
        "ShareBasedCompensation",
        "currency",
        (
            ("us-gaap", "ShareBasedCompensation"),
            ("us-gaap", "AllocatedShareBasedCompensationExpense"),
            ("ifrs-full", "ExpenseFromSharebasedPaymentTransactionsWithEmployees"),
        ),
    ),
    (
        "AcquisitionsPaid",
        "currency",
        (
            ("us-gaap", "PaymentsToAcquireBusinessesNetOfCashAcquired"),
            ("us-gaap", "PaymentsToAcquireBusinessesGross"),
            (
                "ifrs-full",
                "CashFlowsUsedInObtainingControlOfSubsidiariesOrOtherBusinessesClassifiedAsInvestingActivities",
            ),
        ),
    ),
    (
        "DebtIssued",
        "currency",
        (
            ("us-gaap", "ProceedsFromIssuanceOfLongTermDebt"),
            ("us-gaap", "ProceedsFromIssuanceOfDebt"),
            ("us-gaap", "ProceedsFromDebtNetOfIssuanceCosts"),
            ("ifrs-full", "ProceedsFromBorrowingsClassifiedAsFinancingActivities"),
        ),
    ),
    (
        "DebtRepaid",
        "currency",
        (
            ("us-gaap", "RepaymentsOfLongTermDebt"),
            ("us-gaap", "RepaymentsOfDebt"),
            ("ifrs-full", "RepaymentsOfBorrowingsClassifiedAsFinancingActivities"),
        ),
    ),
)


def _parse_iso_date(val: Any) -> Optional[date]:
    if not isinstance(val, str) or len(val) < 10:
        return None
    try:
        return datetime.strptime(val[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _select_unit_items(
    units: dict[str, Any],
    unit_kind: str,
    *,
    preferred_currency: Optional[str] = None,
) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Select the best unit bucket from a XBRL concept's units map."""
    if not isinstance(units, dict) or not units:
        return [], None

    pref = (preferred_currency or "").strip().upper() or None

    if unit_kind == "shares":
        for key in ("shares", "pure"):
            if isinstance(units.get(key), list):
                return units[key], None
        for key, items in units.items():
            if "share" in key.lower() and isinstance(items, list):
                return items, None
        return [], None

    if unit_kind == "per_share":
        ps_order = ("USD/shares", "CNY/shares", "HKD/shares", "EUR/shares")
        if pref:
            ps_order = (f"{pref}/shares",) + tuple(k for k in ps_order if k != f"{pref}/shares")
        for key in ps_order:
            if isinstance(units.get(key), list):
                return units[key], key.split("/")[0]
        for key, items in units.items():
            if "/" in key and "share" in key.lower() and isinstance(items, list):
                return items, key.split("/")[0].upper()
        return [], None

    # currency
    ccy_order = ("USD", "CNY", "HKD", "EUR", "GBP", "JPY")
    if pref:
        ccy_order = (pref,) + tuple(k for k in ccy_order if k != pref)
    for key in ccy_order:
        if isinstance(units.get(key), list):
            return units[key], key
    for key, items in units.items():
        if len(key) == 3 and key.isalpha() and isinstance(items, list):
            return items, key.upper()
    return [], None


def _classify_period(
    item: dict[str, Any], *, is_instant: bool
) -> Optional[tuple[str, Optional[int]]]:
    """Classify a fact as ('FY'|'Q', duration_days).

    10-Q income/cash-flow statements report **year-to-date** columns next to the single
    quarter, so durations of ~3, ~6 and ~9 months are all quarterly-period facts. The
    contract stores cumulative income/cash-flow values, so the caller keeps the longest
    duration for a given period end.
    """
    form = str(item.get("form") or "").upper()
    if form not in _ALLOWED_FORMS:
        return None

    end_dt = _parse_iso_date(item.get("end"))
    if end_dt is None:
        return None

    if is_instant:
        if form in _ANNUAL_FORMS:
            return "FY", None
        if form in _QUARTERLY_FORMS:
            return "Q", None
        return None

    start_dt = _parse_iso_date(item.get("start"))
    if start_dt is None:
        return None
    days = (end_dt - start_dt).days

    if form in _ANNUAL_FORMS and 300 <= days <= 400:
        return "FY", days
    # 3-month single quarter up to 9-month YTD cumulative.
    if form in _QUARTERLY_FORMS and 60 <= days <= 300:
        return "Q", days
    return None


_ROW_META_KEYS = frozenset({
    "_date", "date", "code", "filed", "form", "fy", "fp", "frame",
    "ReportType", "fp_trusted", "disclosed_at",
    "_fixed_assets_derived", "_sga_components", "_sga_derived",
    "_split_adjusted",
})
_NON_STATEMENT_FIELDS = frozenset({"CommonSharesOutstanding"})

_SPLIT_TAG_CONCEPTS: tuple[tuple[str, str], ...] = (
    ("us-gaap", "StockholdersEquityNoteStockSplitConversionRatio1"),
    ("us-gaap", "StockholdersEquityNoteStockSplitConversionRatio"),
)
_SPLIT_SHARE_CONCEPTS: tuple[tuple[str, str, bool], ...] = (
    ("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic", False),
    ("us-gaap", "WeightedAverageNumberOfSharesOutstandingDiluted", False),
    ("us-gaap", "CommonStockSharesOutstanding", True),
    ("ifrs-full", "WeightedAverageShares", False),
    ("ifrs-full", "AdjustedWeightedAverageShares", False),
    ("ifrs-full", "NumberOfSharesIssued", True),
)
_SPLIT_EPS_CONCEPTS: tuple[tuple[str, str], ...] = (
    ("us-gaap", "EarningsPerShareBasic"),
    ("us-gaap", "EarningsPerShareDiluted"),
    ("ifrs-full", "BasicEarningsLossPerShare"),
    ("ifrs-full", "DilutedEarningsLossPerShare"),
)
_CANONICAL_SPLIT_RATIOS: tuple[float, ...] = (
    tuple(float(n) for n in range(2, 101))
    + (1.5, 1.25, 4.0 / 3.0)
    + tuple(1.0 / float(n) for n in range(2, 101))
)


def _snap_split_ratio(ratio: float, *, tol: float = 0.015) -> float:
    for cand in _CANONICAL_SPLIT_RATIOS:
        if abs(ratio - cand) / cand <= tol:
            return cand
    return ratio


def _is_standard_split_ratio(ratio: float, *, tol: float = 0.015) -> bool:
    return any(abs(ratio - cand) / cand <= tol for cand in _CANONICAL_SPLIT_RATIOS)


def _ratio_close(a: float, b: float, *, tol: float = 0.05) -> bool:
    if a <= 0 or b <= 0:
        return False
    return abs(a - b) / max(a, b) <= tol


def _detect_split_events(facts: dict[str, Any]) -> list[dict[str, Any]]:
    """Detect confirmed stock-split/reverse-split events from XBRL split tags and comparative restatements."""
    if not isinstance(facts, dict):
        return []

    # Signal A: explicit XBRL stock-split conversion ratio tags
    tag_events: list[dict[str, Any]] = []
    for taxonomy, tag in _SPLIT_TAG_CONCEPTS:
        concept = (facts.get(taxonomy) or {}).get(tag)
        if not isinstance(concept, dict):
            continue
        for items in (concept.get("units") or {}).values():
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                val = it.get("val")
                if not isinstance(val, (int, float)) or isinstance(val, bool):
                    continue
                r = float(val)
                if r <= 0 or abs(r - 1.0) <= 0.05:
                    continue
                end_iso = str(it.get("end") or "")[:10]
                filed_iso = str(it.get("filed") or "")[:10]
                if not end_iso and not filed_iso:
                    continue
                tag_events.append(
                    {
                        "effective_date": end_iso or filed_iso,
                        "ratio": r,
                        "filed": filed_iso or end_iso,
                        "tag": f"{taxonomy}:{tag}",
                    }
                )

    # Signal B: comparative restatement jumps across allowed periodic filings
    jumps: list[dict[str, Any]] = []

    def _collect_jumps(
        taxonomy: str,
        tag: str,
        unit_kind: str,
        *,
        is_instant: bool,
        kind_label: str,
    ) -> None:
        concept = (facts.get(taxonomy) or {}).get(tag)
        if not isinstance(concept, dict):
            return
        items, _ccy = _select_unit_items(concept.get("units") or {}, unit_kind)
        if not items:
            return
        by_span: dict[tuple[str, str], dict[str, float]] = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            form = str(it.get("form") or "").upper()
            if form not in _ALLOWED_FORMS:
                continue
            val = it.get("val")
            if not isinstance(val, (int, float)) or isinstance(val, bool):
                continue
            end_iso = str(it.get("end") or "")[:10]
            filed_iso = str(it.get("filed") or "")[:10]
            if not end_iso or not filed_iso:
                continue
            if is_instant:
                span_key = ("", end_iso)
            else:
                start_iso = str(it.get("start") or "")[:10]
                if not start_iso:
                    continue
                span_key = (start_iso, end_iso)
            by_span.setdefault(span_key, {})[filed_iso] = float(val)

        for span_key, obs_map in by_span.items():
            obs = sorted(obs_map.items())
            for i in range(len(obs) - 1):
                f_prev, v_prev = obs[i]
                f_next, v_next = obs[i + 1]
                if f_prev >= f_next:
                    continue
                if kind_label == "share":
                    if v_prev <= 0 or v_next <= 0:
                        continue
                    ratio = v_next / v_prev
                else:
                    # EPS moves inversely to share count on a split
                    if v_prev == 0 or v_next == 0 or (v_prev > 0) != (v_next > 0):
                        continue
                    if abs(v_prev) < 0.05 or abs(v_next) < 0.05:
                        continue
                    ratio = v_prev / v_next
                if ratio >= 1.2 or (0.005 <= ratio <= 0.85):
                    jumps.append(
                        {
                            "kind": kind_label,
                            "span": span_key,
                            "filed_prev": f_prev,
                            "filed_next": f_next,
                            "ratio": ratio,
                        }
                    )

    for tax, tag, is_inst in _SPLIT_SHARE_CONCEPTS:
        _collect_jumps(tax, tag, "shares", is_instant=is_inst, kind_label="share")
    for tax, tag in _SPLIT_EPS_CONCEPTS:
        _collect_jumps(tax, tag, "per_share", is_instant=False, kind_label="eps")

    if not jumps:
        return []

    # Also build EPS unchanged observations for contradiction checking
    eps_unchanged: list[tuple[str, str]] = []
    for tax, tag in _SPLIT_EPS_CONCEPTS:
        concept = (facts.get(tax) or {}).get(tag)
        if not isinstance(concept, dict):
            continue
        items, _ccy = _select_unit_items(concept.get("units") or {}, "per_share")
        by_span: dict[tuple[str, str], dict[str, float]] = {}
        for it in items:
            if not isinstance(it, dict) or str(it.get("form") or "").upper() not in _ALLOWED_FORMS:
                continue
            val = it.get("val")
            if not isinstance(val, (int, float)) or isinstance(val, bool) or abs(float(val)) < 0.05:
                continue
            s_iso, e_iso, f_iso = str(it.get("start") or "")[:10], str(it.get("end") or "")[:10], str(it.get("filed") or "")[:10]
            if s_iso and e_iso and f_iso:
                by_span.setdefault((s_iso, e_iso), {})[f_iso] = float(val)
        for obs_map in by_span.values():
            obs = sorted(obs_map.items())
            for i in range(len(obs) - 1):
                f_prev, v_prev = obs[i]
                f_next, v_next = obs[i + 1]
                if v_prev != 0 and abs((v_prev / v_next) - 1.0) <= 0.05:
                    eps_unchanged.append((f_prev, f_next))

    # Cluster jumps with ratio within 5% and overlapping [filed_prev, filed_next] intervals
    clusters: list[dict[str, Any]] = []
    for jmp in sorted(jumps, key=lambda j: (j["filed_next"], j["filed_prev"])):
        placed = False
        for cl in clusters:
            max_pre = max(cl["max_pre"], jmp["filed_prev"])
            min_post = min(cl["min_post"], jmp["filed_next"])
            if max_pre < min_post and _ratio_close(cl["ref_ratio"], jmp["ratio"], tol=0.05):
                cl["items"].append(jmp)
                cl["max_pre"] = max_pre
                cl["min_post"] = min_post
                ratios = sorted(x["ratio"] for x in cl["items"])
                cl["ref_ratio"] = ratios[len(ratios) // 2]
                placed = True
                break
        if not placed:
            clusters.append(
                {
                    "items": [jmp],
                    "max_pre": jmp["filed_prev"],
                    "min_post": jmp["filed_next"],
                    "ref_ratio": jmp["ratio"],
                }
            )

    confirmed: list[dict[str, Any]] = []
    for cl in clusters:
        items = cl["items"]
        max_pre = cl["max_pre"]
        min_post = cl["min_post"]
        ratios = sorted(x["ratio"] for x in items)
        r_med = ratios[len(ratios) // 2]
        share_items = [x for x in items if x["kind"] == "share"]
        eps_items = [x for x in items if x["kind"] == "eps"]

        d_max_pre = _parse_iso_date(max_pre)
        d_min_post = _parse_iso_date(min_post)

        # Match explicit XBRL split tags
        matched_tags: list[dict[str, Any]] = []
        for tev in tag_events:
            if not _ratio_close(tev["ratio"], r_med, tol=0.05):
                continue
            d_end = _parse_iso_date(tev["effective_date"])
            d_filed = _parse_iso_date(tev["filed"])
            end_ok = (
                d_end is not None
                and d_max_pre is not None
                and d_min_post is not None
                and (d_max_pre.toordinal() - 120) < d_end.toordinal() <= d_min_post.toordinal()
            )
            filed_ok = (
                d_filed is not None
                and d_max_pre is not None
                and d_min_post is not None
                and d_max_pre.toordinal() < d_filed.toordinal() <= (d_min_post.toordinal() + 400)
            )
            if end_ok or filed_ok:
                matched_tags.append(tev)

        distinct_share_spans = {x["span"] for x in share_items}
        eps_contradicts = any(f_prev <= max_pre and min_post <= f_next for f_prev, f_next in eps_unchanged)

        cond_share_eps = bool(share_items and eps_items)
        cond_tag = bool(matched_tags and share_items)
        cond_multi_share = (
            len(distinct_share_spans) >= 2
            and _is_standard_split_ratio(r_med, tol=0.015)
            and not eps_contradicts
        )
        if not (cond_share_eps or cond_tag or cond_multi_share):
            continue

        if matched_tags:
            final_ratio = round(float(matched_tags[0]["ratio"]), 6)
            pre_or_at = [t["effective_date"] for t in matched_tags if t["effective_date"] <= min_post]
            eff_date = max(pre_or_at) if pre_or_at else min(t["effective_date"] for t in matched_tags)
            src_label = "xbrl_tag+restatement"
        else:
            final_ratio = round(_snap_split_ratio(r_med, tol=0.015), 6)
            eff_date = min_post
            src_label = "restatement_share_eps" if cond_share_eps else "restatement_multi_share"

        confirmed.append(
            {
                "ratio": final_ratio,
                "first_post_split_filed": min_post,
                "effective_date": eff_date,
                "source": src_label,
            }
        )

    confirmed.sort(key=lambda e: (e["first_post_split_filed"], e["effective_date"]))
    return confirmed


def _has_statement_fields(row: dict[str, Any]) -> bool:
    """Return True if row has at least one substantive financial statement field beyond cover-page share counts."""
    return any(
        k not in _ROW_META_KEYS and k not in _NON_STATEMENT_FIELDS and row.get(k) is not None
        for k in row
    )


def filter_companyfacts_as_of(facts: dict[str, Any], as_of: str) -> dict[str, Any]:
    """Return a copy of SEC XBRL `facts` keeping only records with `filed <= as_of` and `end <= as_of`."""
    cutoff = str(as_of or "").strip()[:10]
    if not cutoff:
        return facts
    out: dict[str, Any] = {}
    for tax, concepts in (facts or {}).items():
        if not isinstance(concepts, dict):
            continue
        new_concepts: dict[str, Any] = {}
        for tag, cobj in concepts.items():
            if not isinstance(cobj, dict):
                continue
            units = cobj.get("units")
            if not isinstance(units, dict):
                continue
            new_units: dict[str, Any] = {}
            for uname, items in units.items():
                kept = [
                    it
                    for it in (items or [])
                    if isinstance(it, dict)
                    and str(it.get("filed") or "9999-99-99")[:10] <= cutoff
                    and str(it.get("end") or "9999-99-99")[:10] <= cutoff
                ]
                if kept:
                    new_units[uname] = kept
            if new_units:
                new_concepts[tag] = {**cobj, "units": new_units}
        if new_concepts:
            out[tax] = new_concepts
    return out


def _extract_table(
    facts: dict[str, Any],
    specs: tuple[FieldSpec, ...],
    symbol: str,
    *,
    is_instant: bool,
    preferred_currency: Optional[str] = None,
    split_events: Optional[list[dict[str, Any]]] = None,
) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Extract period rows for one financial statement from SEC companyfacts."""
    # key = (end_iso, period_type) -> row dict
    rows_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    # key = (end_iso, period_type, field) -> (priority_idx, filed_iso, form_rank)
    best_meta: dict[tuple[str, str, str], tuple[int, str, int]] = {}
    # Earliest first-filing date per period (for point-in-time pe_ttm disclosure gating;
    # later 10-K/10-Q comparative rows repeat historical ends with newer filed dates).
    earliest_filed: dict[tuple[str, str], str] = {}
    detected_ccy: Optional[str] = None
    unit_kind_map: dict[str, str] = {fn: uk for fn, uk, _tcs in specs}

    candidates: list[tuple[str, int, dict[str, Any], str, Optional[int], float]] = []
    for field_name, unit_kind, tag_candidates in specs:
        for prio_idx, (taxonomy, tag) in enumerate(tag_candidates):
            concept = (facts.get(taxonomy) or {}).get(tag)
            if not isinstance(concept, dict):
                continue
            items, ccy = _select_unit_items(
                concept.get("units") or {},
                unit_kind,
                preferred_currency=preferred_currency,
            )
            if ccy and detected_ccy is None:
                detected_ccy = ccy

            for item in items:
                if not isinstance(item, dict):
                    continue
                val = item.get("val")
                if not isinstance(val, (int, float)) or isinstance(val, bool):
                    continue

                classified = _classify_period(item, is_instant=is_instant)
                if classified is None:
                    continue
                period_type, days = classified
                if taxonomy == "dei":
                    item = dict(item)
                    item["_fp_trusted"] = True
                candidates.append((field_name, prio_idx, item, period_type, days, float(val)))

    # Cumulative contract: for one period end, the longest duration (YTD column) wins.
    longest: dict[tuple[str, str], int] = {}
    for _f, _p, item, period_type, days, _v in candidates:
        if days is None:
            continue
        key = (str(item["end"])[:10], period_type)
        if days > longest.get(key, 0):
            longest[key] = days

    # Track winning XBRL tag per (row_key, field_name) for disjoint ShortTermDebt + CommercialPaper check.
    winning_tags: dict[tuple[str, str, str], str] = {}
    spec_tag_map: dict[tuple[str, int], str] = {
        (fn, idx): tag
        for fn, _uk, tcs in specs
        for idx, (_tx, tag) in enumerate(tcs)
    }

    for field_name, prio_idx, item, period_type, days, val in candidates:
        if days is not None and days < longest.get((str(item["end"])[:10], period_type), 0):
            continue
        end_iso = str(item["end"])[:10]
        filed_iso = str(item.get("filed") or "")[:10]
        form = str(item.get("form") or "").upper()
        # Amended filings (/A) with same or newer filed date win; among same priority, latest filed wins.
        amend_rank = 1 if form.endswith("/A") else 0
        row_key = (end_iso, period_type)
        cell_key = (end_iso, period_type, field_name)

        if filed_iso and filed_iso >= end_iso and not item.get("_fp_trusted"):
            prev_ef = earliest_filed.get(row_key)
            if prev_ef is None or filed_iso < prev_ef:
                earliest_filed[row_key] = filed_iso

        prev = best_meta.get(cell_key)
        if prev is not None:
            prev_prio, prev_filed, prev_amend = prev
            # Lower priority index (higher-priority tag) always wins for a given period;
            # within the same tag priority, latest filed date wins.
            if prio_idx > prev_prio:
                continue
            if prio_idx == prev_prio and (filed_iso, amend_rank) <= (prev_filed, prev_amend):
                continue

        best_meta[cell_key] = (prio_idx, filed_iso, amend_rank)
        winning_tags[cell_key] = spec_tag_map.get((field_name, prio_idx), "")
        row = rows_by_key.get(row_key)
        if row is None:
            row = {
                "_date": end_iso,
                "date": end_iso,
                "code": symbol,
                "filed": filed_iso or None,
                "form": form,
                "fy": item.get("fy"),
                "fp": "FY" if period_type == "FY" else (item.get("fp") or "Q"),
                "ReportType": "年报" if period_type == "FY" else "季报",
            }
            if item.get("_fp_trusted"):
                # dei cover-page facts (share counts) are dated by the filing cover, not by
                # the fiscal period end, so their period comes from fy/fp, not from `end`.
                row["fp_trusted"] = True
            if item.get("frame"):
                row["frame"] = str(item["frame"])
            rows_by_key[row_key] = row
        else:
            # Keep the newest filing metadata on the row
            cur_filed = str(row.get("filed") or "")
            if filed_iso and filed_iso >= cur_filed:
                row["filed"] = filed_iso
                row["form"] = form
                if item.get("fy") is not None:
                    row["fy"] = item.get("fy")
            if item.get("frame") and not row.get("frame"):
                row["frame"] = str(item["frame"])

        row[field_name] = val

    # Retroactively align pre-split share counts and per-share amounts to latest post-split basis.
    if split_events:
        for row_key, row in rows_by_key.items():
            end_iso, pt = row_key
            for fname, uk in unit_kind_map.items():
                if uk not in ("shares", "per_share") or fname not in row or row[fname] is None:
                    continue
                meta_tuple = best_meta.get((end_iso, pt, fname))
                if meta_tuple is None:
                    continue
                cell_filed = meta_tuple[1]
                if not cell_filed:
                    continue
                cum_factor = 1.0
                for ev in split_events:
                    if cell_filed < str(ev.get("first_post_split_filed") or ""):
                        cum_factor *= float(ev["ratio"])
                if abs(cum_factor - 1.0) <= 1e-6:
                    continue
                if uk == "shares":
                    row[fname] = round(float(row[fname]) * cum_factor, 2)
                else:
                    row[fname] = round(float(row[fname]) / cum_factor, 6)
                row.setdefault("_split_adjusted", {})[fname] = {
                    "factor": round(cum_factor, 6),
                    "filed": cell_filed,
                }

    # For instant balance sheets, if both FY and Q exist on the exact same end date, keep FY.
    if is_instant:
        fy_dates = {
            end
            for (end, pt), row in rows_by_key.items()
            if pt == "FY" and _has_statement_fields(row)
        }
        rows_by_key = {
            k: v
            for k, v in rows_by_key.items()
            if not (k[1] == "Q" and k[0] in fy_dates)
        }
        # Derive TotalDebt when LongTermDebt or ShortTermDebt is present;
        # add CommercialPaper when ShortTermDebt came strictly from LongTermDebtCurrent (disjoint in US-GAAP).
        # Derive TotalFixedAsset from PPE_Gross - PPE_AccumDep when net tag is omitted.
        for rk, row in rows_by_key.items():
            lt = row.get("LongTermDebt")
            if lt is None and (
                row.get("LongTermBankLoans") is not None or row.get("SeniorLongTermNotes") is not None
            ):
                lt = float(row.get("LongTermBankLoans") or 0.0) + float(row.get("SeniorLongTermNotes") or 0.0)
                row["LongTermDebt"] = lt
            st = row.get("ShortTermDebt")
            cp = row.get("CommercialPaper")
            st_tag = winning_tags.get((rk[0], rk[1], "ShortTermDebt"), "")
            if cp is not None and st_tag == "LongTermDebtCurrent":
                st = float(st or 0.0) + float(cp)
                row["ShortTermDebt"] = st
                row["_st_debt_includes_cp"] = True
            if row.get("SeniorNotesCurrent") is not None and st_tag != "DebtCurrent":
                st = float(st or 0.0) + float(row["SeniorNotesCurrent"])
                row["ShortTermDebt"] = st
            if lt is not None or st is not None:
                row["TotalDebt"] = float(lt or 0.0) + float(st or 0.0)
            if (
                row.get("TotalFixedAsset") is None
                and row.get("PPE_Gross") is not None
                and row.get("PPE_AccumDep") is not None
            ):
                row["TotalFixedAsset"] = float(row["PPE_Gross"]) - abs(float(row["PPE_AccumDep"]))
                row["_fixed_assets_derived"] = (
                    "PropertyPlantAndEquipmentGross - "
                    "AccumulatedDepreciationDepletionAndAmortizationPropertyPlantAndEquipment"
                )
    else:
        # Derive SGA = SellExpense + AdminExpense when US issuers report S&M and G&A separately.
        # Guard against partial sub-segment CostOfServices / CostOfGoodsSold masquerading as consolidated CostOfRevenue.
        for rk, row in rows_by_key.items():
            svc_rev = row.pop("_ServicesRevenue", None)
            goods_rev = row.pop("_GoodsRevenue", None)
            svc_cost = row.pop("_CostOfServices", None)
            cost_tag = winning_tags.get((rk[0], rk[1], "CostOfRevenue"), "")
            rev_val = row.get("Revenue")
            if (
                row.get("GrossProfit") is None
                and row.get("CostOfRevenue") is not None
                and rev_val is not None
                and float(rev_val) > 0
            ):
                rev_f = float(rev_val)
                if cost_tag == "CostOfServices" and svc_rev is not None and 0 < float(svc_rev) < 0.85 * rev_f:
                    row.pop("CostOfRevenue", None)
                elif cost_tag == "CostOfGoodsSold" and goods_rev is not None and 0 < float(goods_rev) < 0.85 * rev_f:
                    if (
                        svc_cost is not None
                        and svc_rev is not None
                        and (float(goods_rev) + float(svc_rev)) >= 0.85 * rev_f
                    ):
                        row["CostOfRevenue"] = float(row["CostOfRevenue"]) + float(svc_cost)
                    else:
                        row.pop("CostOfRevenue", None)

            sm = row.get("SellExpense")
            ga = row.get("AdminExpense")
            if sm is not None or ga is not None:
                row["_sga_components"] = {
                    "sell_and_marketing": float(sm) if sm is not None else None,
                    "general_and_admin": float(ga) if ga is not None else None,
                }
            if row.get("SGA") is None and sm is not None and ga is not None:
                row["SGA"] = float(sm) + float(ga)
                row["_sga_derived"] = {
                    "sell_and_marketing": float(sm),
                    "general_and_admin": float(ga),
                    "formula": "SellingAndMarketingExpense + GeneralAndAdministrativeExpense",
                }

    # Record earliest original filing date in `disclosed_at` while keeping latest `filed`
    for row_key, row in rows_by_key.items():
        row["disclosed_at"] = earliest_filed.get(row_key) or row.get("filed")

    # Sort descending by _date, with FY before Q on tie
    ordered = sorted(
        rows_by_key.values(),
        key=lambda r: (str(r["_date"]), 1 if r.get("fp") == "FY" else 0),
        reverse=True,
    )
    return ordered, detected_ccy


def _filter_by_years(rows: list[dict[str, Any]], years: int) -> list[dict[str, Any]]:
    if not rows or years <= 0:
        return rows
    fy_dates = [
        r["_date"]
        for r in rows
        if r.get("fp") == "FY" and _has_statement_fields(r)
    ]
    if not fy_dates:
        fy_dates = [r["_date"] for r in rows if r.get("fp") == "FY"]
    if len(fy_dates) <= years:
        return rows
    cutoff = fy_dates[years - 1]
    return [r for r in rows if r["_date"] >= cutoff]


class SecXbrlProvider:
    """SEC EDGAR XBRL Company Facts — 美股深历史财务一等公民。"""

    name = "sec_xbrl"
    limitations = [
        "仅支持美股 SEC 申报主体（10-K / 10-Q / 20-F）",
        "部分公司历史上切换 XBRL tag，已按期间优先级自动衔接",
    ]

    def __init__(self, config: Optional[PipelineConfig] = None) -> None:
        self.config = config or load_config()
        self._ticker_map_cache: Optional[dict[str, str]] = None
        self._ticker_lock = threading.Lock()

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        if domain != "financials":
            return False
        try:
            return market_code(symbol) == "us"
        except ValueError:
            return False

    def _sec_headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.config.sec_user_agent,
            "Accept": "application/json",
        }

    def _ticker_cache_path(self) -> Path:
        return self.config.cache_dir / TICKER_CACHE_FILENAME

    def _load_ticker_map(self) -> dict[str, str]:
        if self._ticker_map_cache is not None:
            return self._ticker_map_cache

        with _TICKER_MAP_LOCK, self._ticker_lock:
            if self._ticker_map_cache is not None:
                return self._ticker_map_cache

            cache_path = self._ticker_cache_path()
            raw_json: Optional[str] = None
            if cache_path.is_file():
                try:
                    age = time.time() - cache_path.stat().st_mtime
                    if age < TICKER_CACHE_TTL_SECONDS:
                        raw_json = cache_path.read_text(encoding="utf-8")
                except OSError:
                    raw_json = None

            if raw_json is None:
                raw_json = http_get(
                    SEC_TICKERS_URL,
                    headers=self._sec_headers(),
                    timeout=TIMEOUT,
                    use_proxy=bool(self.config.proxy),
                    proxy=self.config.proxy,
                )
                try:
                    atomic_write_text(cache_path, raw_json)
                except OSError:
                    pass

            parsed = json.loads(raw_json)
            mapping: dict[str, str] = {}
            entries = parsed.values() if isinstance(parsed, dict) else parsed
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                ticker = str(entry.get("ticker") or "").strip().upper()
                cik_raw = entry.get("cik_str")
                if ticker and cik_raw is not None:
                    try:
                        mapping[ticker] = f"{int(cik_raw):010d}"
                    except (TypeError, ValueError):
                        continue
            self._ticker_map_cache = mapping
            return mapping

    def resolve_cik(self, symbol: str) -> str:
        canon = canonical_symbol(symbol)
        ticker = bare_code(canon).upper()
        mapping = self._load_ticker_map()
        candidates = [
            ticker,
            ticker.replace(".", "-"),
            ticker.replace("-", "."),
        ]
        for cand in candidates:
            if cand in mapping:
                return mapping[cand]
        raise RuntimeError(f"sec_xbrl: CIK not found for ticker {ticker!r}")

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        if not self.supports(domain, canon, **params):
            raise NotImplementedError(
                f"sec_xbrl does not support domain={domain!r}, symbol={canon!r}"
            )

        companyfacts_payload = params.get("companyfacts_payload")
        companyfacts_file = params.get("companyfacts_file")
        as_of_filter = str(params.get("as_of") or "").strip()[:10]
        if isinstance(companyfacts_payload, dict):
            payload = companyfacts_payload
            cik10 = str(payload.get("cik") or "").zfill(10)
        elif companyfacts_file:
            raw_text = Path(companyfacts_file).read_text(encoding="utf-8")
            payload = json.loads(raw_text)
            cik10 = str(payload.get("cik") or "").zfill(10)
        else:
            cik10 = self.resolve_cik(canon)
            raw_text = http_get(
                SEC_COMPANYFACTS_URL.format(cik=cik10),
                headers=self._sec_headers(),
                timeout=TIMEOUT,
                use_proxy=bool(self.config.proxy),
                proxy=self.config.proxy,
            )
            payload = json.loads(raw_text)
        facts = payload.get("facts")
        if not isinstance(facts, dict):
            raise RuntimeError(f"sec_xbrl: missing 'facts' in companyfacts for {canon} (CIK {cik10})")
        if as_of_filter:
            facts = filter_companyfacts_as_of(facts, as_of_filter)

        years = int(params.get("years") or 12)
        stmt = tuple(params.get("statements") or ("income", "balance", "cashflow"))
        period_filter = str(params.get("period") or "all").lower()

        split_events = _detect_split_events(facts)

        spec_map = {
            "income": (INCOME_SPECS, False),
            "balance": (BALANCE_SPECS, True),
            "cashflow": (CASHFLOW_SPECS, False),
        }
        tables: dict[str, Any] = {}
        ccy: Optional[str] = None
        for section in stmt:
            if section not in spec_map:
                continue
            specs, is_instant = spec_map[section]
            rows, sec_ccy = _extract_table(
                facts,
                specs,
                canon,
                is_instant=is_instant,
                split_events=split_events,
            )
            if period_filter == "annual":
                rows = [r for r in rows if r.get("fp") == "FY"]
            rows = _filter_by_years(rows, years)
            if rows:
                tables[section] = rows
            if sec_ccy and ccy is None:
                ccy = sec_ccy

        if not tables:
            raise RuntimeError(f"sec_xbrl: no financial rows extracted for {canon} (CIK {cik10})")

        latest = max(
            r["_date"]
            for sec_name in ("income", "balance", "cashflow")
            for r in (tables.get(sec_name) or [])
        )
        entity_name = str(payload.get("entityName") or "").strip()
        taxonomies = [t for t in ("us-gaap", "ifrs-full") if t in facts]
        tax_label = "/".join(taxonomies) if taxonomies else "unknown"
        notes = [
            f"SEC EDGAR XBRL Company Facts 一手官方数据（CIK {cik10}"
            + (f", {entity_name}" if entity_name else "")
            + f", taxonomy={tax_label}）",
            "同期间同科目按最新 filed 披露日去重，每行附带 filed/form/fy/fp 元数据",
        ]
        if split_events:
            tables["split_events"] = split_events
            summary_txt = ", ".join(
                f"{ev['effective_date']} {ev['ratio']:g}:1" for ev in split_events
            )
            notes.append(f"已按拆股事件回溯对齐历史股本与每股收益: {summary_txt}")
        return Envelope(
            domain="financials",
            symbol=canon,
            provider=self.name,
            data=tables,
            as_of=latest,
            ccy=ccy or "USD",
            notes=notes,
        )
