"""Offline unit tests for CN/HK PIT balance-sheet normalization and report-kind classification."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pit_cn_hk_data  # noqa: E402


def _base_hk_income_and_cf(pe: str, filed: str, *, rt: str = "年度报告") -> tuple[dict, dict]:
    inc = {
        "_date": pe,
        "EndDate": pe,
        "InfoPublDate": filed,
        "ReportType": rt,
        "OperatingIncome": 400e8,
        "OperatingProfit": 120e8,
        "FinancialCost": -5e8,
        "ProfitToShareholders": 100e8,
        "BasicEPS": 2.0,
    }
    cf = {
        "_date": pe,
        "EndDate": pe,
        "InfoPublDate": filed,
        "ReportType": rt,
        "CFO": 130e8,
        "Purcapitalassents": 30e8,
    }
    return inc, cf


def test_hk_non_classified_balance_sheet_reconstructs_assets_and_drops_corrupted_short_term_loan():
    assert pit_cn_hk_data._classify_report_kind({"ReportType": "中期报告"}, "2024-09-30") == "H1"
    inc, cf = _base_hk_income_and_cf("2024-12-31", "2025-03-20")
    bal = {
        "_date": "2024-12-31",
        "EndDate": "2024-12-31",
        "InfoPublDate": "2025-03-20",
        "ReportType": "年度报告",
        "Cash": 200e8,
        "TotalAssets": None,
        "TotalCurrentAssets": None,
        "TotalNonCurrentAssets": None,
        "TotalCurrentLiability": None,
        "TotalNonCurrentLiability": None,
        "TotalLiability": 1000e8,
        "TotalEquity": 1500e8,
        "SeWithoutMinority": 1490e8,
        "ShortTermLoan": 2500e8,
        "LongTermLoan": None,
    }
    cps = pit_cn_hk_data.extract_cn_hk_checkpoints(
        market="hk",
        westock_tables={"income": [inc], "balance": [bal], "cashflow": [cf]},
        cn10y_pts=[("2024-01-01", 0.025)],
        yahoo_divs=[],
        splits_by_date={},
        start_date="2025-01-01",
        end_date="2025-12-31",
        filings_per_year=2,
    )
    assert len(cps) == 1
    fin = cps[0]["financials"]
    assert fin["total_assets"] == pytest.approx(2500.0)
    assert fin["short_term_debt"] == pytest.approx(0.0)
    assert fin["long_term_debt"] == pytest.approx(0.0)
    assert fin["total_debt"] == pytest.approx(0.0)


def test_hk_classified_balance_sheet_preserves_valid_short_and_long_term_debt():
    inc, cf = _base_hk_income_and_cf("2024-12-31", "2025-03-20")
    bal = {
        "_date": "2024-12-31",
        "EndDate": "2024-12-31",
        "InfoPublDate": "2025-03-20",
        "ReportType": "年度报告",
        "Cash": 100e8,
        "TotalAssets": 1600e8,
        "TotalCurrentAssets": 700e8,
        "TotalNonCurrentAssets": 900e8,
        "TotalCurrentLiability": 400e8,
        "TotalNonCurrentLiability": 400e8,
        "TotalLiability": 800e8,
        "TotalEquity": 800e8,
        "SeWithoutMinority": 780e8,
        "ShortTermLoan": 150e8,
        "LongTermLoan": 250e8,
    }
    cps = pit_cn_hk_data.extract_cn_hk_checkpoints(
        market="hk",
        westock_tables={"income": [inc], "balance": [bal], "cashflow": [cf]},
        cn10y_pts=[("2024-01-01", 0.025)],
        yahoo_divs=[],
        splits_by_date={},
        start_date="2025-01-01",
        end_date="2025-12-31",
        filings_per_year=2,
    )
    assert len(cps) == 1
    fin = cps[0]["financials"]
    assert fin["total_assets"] == pytest.approx(1600.0)
    assert fin["short_term_debt"] == pytest.approx(150.0)
    assert fin["long_term_debt"] == pytest.approx(250.0)
    assert fin["total_debt"] == pytest.approx(400.0)


def test_cn_non_1rmb_par_paid_in_capital_falls_back_to_ni_div_basic_eps():
    inc = {
        "_date": "2024-12-31",
        "EndDate": "2024-12-31",
        "InfoPublDate": "2025-04-20",
        "ReportType": "年度报告",
        "OperatingRevenue": 120e8,
        "OperatingProfit": 60e8,
        "NPParentCompanyOwners": 48e8,
        "BasicEPS": 0.3333,
    }
    bal = {
        "_date": "2024-12-31",
        "EndDate": "2024-12-31",
        "InfoPublDate": "2025-04-20",
        "ReportType": "年度报告",
        "PaidInCapital": 3.28e8,  # Reverse-merger par value != 1.00 RMB
        "CashEquivalents": 40e8,
        "TotalAssets": 200e8,
        "TotalLiability": 50e8,
        "SEWithoutMI": 150e8,
    }
    cf = {
        "_date": "2024-12-31",
        "EndDate": "2024-12-31",
        "InfoPublDate": "2025-04-20",
        "ReportType": "年度报告",
        "NetOperateCashFlow": 60e8,
    }
    cps = pit_cn_hk_data.extract_cn_hk_checkpoints(
        market="cn",
        westock_tables={"income": [inc], "balance": [bal], "cashflow": [cf]},
        cn10y_pts=[("2024-01-01", 0.025)],
        yahoo_divs=[],
        splits_by_date={},
        start_date="2025-01-01",
        end_date="2025-12-31",
        filings_per_year=4,
    )
    assert len(cps) == 1
    assert cps[0]["shares_source"] == "NI_div_BasicEPS"
    assert cps[0]["financials"]["total_shares"] == pytest.approx(48.0 / 0.3333, rel=1e-3)
    assert cps[0]["fy_history"][0]["shares_norm"] == pytest.approx(48.0 / 0.3333, rel=1e-3)


def test_hk_micro_eps_rounding_falls_back_to_revenue_per_share_and_ignores_stale_cf_bs():
    inc_fy = {
        "_date": "2015-12-31",
        "EndDate": "2015-12-31",
        "InfoPublDate": "2016-03-20",
        "ReportType": "年度报告",
        "OperatingIncome": 500e8,
        "OperatingProfit": 40e8,
        "ProfitToShareholders": 15e8,
        "BasicEPS": 0.10,
        "MainincomePS": 3.3333,
    }
    inc_h1 = {
        "_date": "2016-06-30",
        "EndDate": "2016-06-30",
        "InfoPublDate": "2016-08-25",
        "ReportType": "中期报告",
        "OperatingIncome": 240e8,
        "OperatingProfit": 5e8,
        "ProfitToShareholders": 0.6e8,
        "BasicEPS": 0.0002,  # micro-EPS rounding -> naive 3000e8 shares (20x phantom!)
        "MainincomePS": 1.60,
    }
    stale_cf = {
        "_date": "2014-12-31",
        "EndDate": "2014-12-31",
        "InfoPublDate": "2015-03-25",
        "ReportType": "年度报告",
        "CFO": 30e8,
    }
    stale_bal = {
        "_date": "2014-12-31",
        "EndDate": "2014-12-31",
        "InfoPublDate": "2015-03-25",
        "ReportType": "年度报告",
        "Cash": 50e8,
        "TotalAssets": 400e8,
        "TotalLiability": 100e8,
        "TotalEquity": 300e8,
    }
    cps = pit_cn_hk_data.extract_cn_hk_checkpoints(
        market="hk",
        westock_tables={"income": [inc_fy, inc_h1], "balance": [stale_bal], "cashflow": [stale_cf]},
        cn10y_pts=[("2015-01-01", 0.03)],
        yahoo_divs=[],
        splits_by_date={},
        start_date="2016-08-01",
        end_date="2016-12-31",
        filings_per_year=2,
    )
    assert len(cps) == 1
    assert cps[0]["financials"]["total_shares"] == pytest.approx(150.0, rel=0.05)
    assert cps[0]["financials"]["ttm_fcf"] is None
    assert cps[0]["financials"]["total_assets"] == pytest.approx(0.0)


def test_cn_and_hk_risk_scan_fields_extract_and_missing_stays_none():
    cn_inc = {
        "_date": "2024-12-31",
        "EndDate": "2024-12-31",
        "InfoPublDate": "2025-04-20",
        "ReportType": "年度报告",
        "OperatingRevenue": 500e8,
        "OperatingCost": 200e8,
        "OperatingProfit": 150e8,
        "NPParentCompanyOwners": 120e8,
        "BasicEPS": 1.2,
    }
    cn_bal = {
        "_date": "2024-12-31",
        "EndDate": "2024-12-31",
        "InfoPublDate": "2025-04-20",
        "ReportType": "年度报告",
        "PaidInCapital": 100e8,
        "CashEquivalents": 100e8,
        "TotalAssets": 800e8,
        "TotalLiability": 200e8,
        "SEWithoutMI": 600e8,
        "BillAccReceivable": 30e8,
        "AccountReceivable": 25e8,  # must NOT double-count with BillAccReceivable
        "ReceivablesFin": 10e8,
        "Inventories": 50e8,
        "AdvancePayment": 5e8,
        "OtherReceivableED": 8e8,
        "TotalFixedAsset": 110e8,
        "TConstruInProcess": 15e8,
        "ContractLiability": 20e8,
        "AdvanceReceipts": 2e8,
    }
    cn_cf = {
        "_date": "2024-12-31",
        "EndDate": "2024-12-31",
        "InfoPublDate": "2025-04-20",
        "ReportType": "年度报告",
        "NetOperateCashFlow": 130e8,
    }
    cps_cn = pit_cn_hk_data.extract_cn_hk_checkpoints(
        market="cn",
        westock_tables={"income": [cn_inc], "balance": [cn_bal], "cashflow": [cn_cf]},
        cn10y_pts=[("2024-01-01", 0.025)],
        yahoo_divs=[],
        splits_by_date={},
        start_date="2025-01-01",
        end_date="2025-12-31",
        filings_per_year=4,
    )
    f_cn = cps_cn[0]["financials"]
    assert f_cn["ttm_gross_profit"] == pytest.approx(300.0)
    assert f_cn["accounts_receivable"] == pytest.approx(40.0)
    assert f_cn["inventories"] == pytest.approx(50.0)
    assert f_cn["prepayments"] == pytest.approx(5.0)
    assert f_cn["other_receivables"] == pytest.approx(8.0)
    assert f_cn["fixed_assets"] == pytest.approx(125.0)
    assert f_cn["contract_liabilities"] == pytest.approx(22.0)
    assert cps_cn[0]["fy_history"][0]["gross_profit"] == pytest.approx(300.0)

    hk_inc = {
        "_date": "2024-12-31",
        "EndDate": "2024-12-31",
        "InfoPublDate": "2025-03-20",
        "ReportType": "年度报告",
        "OperatingIncome": 400e8,
        "GrossIncomeRatio": 55.0,
        "OperatingProfit": 120e8,
        "ProfitToShareholders": 100e8,
        "BasicEPS": 2.0,
    }
    hk_bal = {
        "_date": "2024-12-31",
        "EndDate": "2024-12-31",
        "InfoPublDate": "2025-03-20",
        "ReportType": "年度报告",
        "Cash": 100e8,
        "TotalAssets": 900e8,
        "TotalLiability": 300e8,
        "TotalEquity": 600e8,
        "TotalAccountReceivable": 60e8,
        "FixedAssets": 200e8,
        "ConstruInProcess": 30e8,
    }
    hk_cf = {
        "_date": "2024-12-31",
        "EndDate": "2024-12-31",
        "InfoPublDate": "2025-03-20",
        "ReportType": "年度报告",
        "CFO": 120e8,
    }
    cps_hk = pit_cn_hk_data.extract_cn_hk_checkpoints(
        market="hk",
        westock_tables={"income": [hk_inc], "balance": [hk_bal], "cashflow": [hk_cf]},
        cn10y_pts=[("2024-01-01", 0.025)],
        yahoo_divs=[],
        splits_by_date={},
        start_date="2025-01-01",
        end_date="2025-12-31",
        filings_per_year=2,
    )
    f_hk = cps_hk[0]["financials"]
    assert f_hk["ttm_gross_profit"] == pytest.approx(220.0)
    assert f_hk["accounts_receivable"] == pytest.approx(60.0)
    assert f_hk["inventories"] is None
    assert f_hk["prepayments"] is None
    assert f_hk["other_receivables"] is None
    assert f_hk["fixed_assets"] == pytest.approx(230.0)
    assert f_hk["contract_liabilities"] is None
