"""Phase 4 unit & integration tests: registry, builders, tools, CLI, and real validate_market.py checks."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from builders._shared import SKILLS_ROOT, load_bundle_io
from builders.bundle_builder import build_bundle
from builders.field_mapper import infer_period_key, map_financials_envelope
from builders.filings_fallback import (
    build_fallback_patch,
    extract_cn_field_from_text,
    extract_hk_capex_from_text,
)
from builders.market_series import build_close_series, build_pe_ttm_series
from core.config import load_config
from core.engine import FallbackEngine
from core.protocol import Envelope
from data_pipeline import main as cli_main
from providers import DOMAIN_CHAINS, __all__ as PROVIDERS_ALL, build_engine, build_providers
from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore
from tools.quote_verify import verify_quotes
from tools.research_diff import compute_research_diff


# ---------------------------------------------------------------------------
# Helpers for mock providers & realistic multi-year envelopes
# ---------------------------------------------------------------------------


class _StaticProvider:
    def __init__(self, name: str, responses: dict[tuple[str, str], Envelope]) -> None:
        self.name = name
        self._responses = responses

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        key = (domain, symbol)
        if key not in self._responses:
            raise RuntimeError(f"{self.name}: no mock response for {key}")
        return self._responses[key]


def _make_daily_bars(start: date, count: int, base_price: float) -> list[dict[str, Any]]:
    bars: list[dict[str, Any]] = []
    d = start
    i = 0
    while len(bars) < count:
        if d.weekday() < 5:
            bars.append({"date": d.isoformat(), "last": round(base_price + i * 0.5, 2)})
            i += 1
        d += timedelta(days=1)
    # Validator expects kline bars descending (newest first)
    bars.reverse()
    return bars


def _make_cn_mock_engine(tmp_path: Path) -> tuple[FallbackEngine, IrMaterialsStore, InvestDbStore]:
    cfg = load_config(
        ir_root=tmp_path / "ir",
        db_root=tmp_path / "db",
        cache_dir=tmp_path / "cache",
    )
    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)

    # Create a real L1 filing for FY2025 to exercise filings_fallback
    filing_dir = ir.company_dir("sh600519")
    filing_dir.mkdir(parents=True, exist_ok=True)
    (filing_dir / "2025_annual.txt").write_text(
        "合并利润表\n"
        "单位：元\n"
        "销售费用    5,200,000,000.00\n"
        "管理费用    8,100,000,000.00\n"
        "研发费用    210,000,000.00\n"
        "税金及附加  22,000,000,000.00\n"
        "少数股东损益 3,100,000,000.00\n"
        "合并资产负债表\n"
        "单位：元\n"
        "在建工程    4,500,000,000.00\n"
        "合并现金流量表\n"
        "单位：元\n"
        "购建固定资产、无形资产和其他长期资产支付的现金  6,300,000,000.00\n",
        encoding="utf-8",
    )

    income_rows: list[dict[str, Any]] = []
    balance_rows: list[dict[str, Any]] = []
    cashflow_rows: list[dict[str, Any]] = []

    for yr in range(2016, 2026):
        dt = f"{yr}-12-31"
        pub = f"{yr + 1}-03-30"
        rev = (80_000 + (yr - 2016) * 10_000) * 1e6
        np_p = rev * 0.50
        inc: dict[str, Any] = {
            "_date": dt,
            "InfoPublDate": pub,
            "TotalOperatingRevenue": rev * 1.01,
            "OperatingRevenue": rev,
            "OperatingCost": rev * 0.08,
            "OperatingProfit": rev * 0.70,
            "TotalProfit": rev * 0.70,
            "IncomeTaxExpense": rev * 0.175,
            "NetProfit": np_p * 1.03,
            "NPParentCompanyOwners": np_p,
            "NPDeductNonRecurringPL": np_p * 0.99,
            "BasicEPS": round(np_p / 1.256e9, 4),
            "DilutedEPS": round(np_p / 1.256e9, 4),
            "FinancialExpense": -1_500 * 1e6,
            "InterestExpense": 20 * 1e6,
        }
        # Leave sell_expense/admin_expense/rd_expense/tax_surcharge/minority_interest_income
        # missing in FY2025 so filings_fallback fills them from L1!
        if yr < 2025:
            inc["OperatingExpense"] = 4_500 * 1e6
            inc["TotalAdminExpense"] = 7_500 * 1e6
            inc["RAndD"] = 180 * 1e6
            inc["TaxSurcharge"] = 20_000 * 1e6
            inc["ProfitToMinority"] = np_p * 0.03
        income_rows.append(inc)

        bal: dict[str, Any] = {
            "_date": dt,
            "InfoPublDate": pub,
            "TotalAssets": rev * 2.0,
            "TotalCurrentAssets": rev * 1.6,
            "TotalLiability": rev * 0.35,
            "TotalCurrentLiability": rev * 0.30,
            "TotalShareholderEquity": rev * 1.65,
            "SEWithoutMI": rev * 1.60,
            "MinorityInterest": rev * 0.05,
            "CashEquivalents": rev * 0.90,
            "Inventories": rev * 0.40,
            "BillAccReceivable": 500 * 1e6,
            "AccountsPayable": 2_000 * 1e6,
            "ContractAssets": 100 * 1e6,
            "ContractLiability": 12_000 * 1e6,
            "AdvancePayment": 300 * 1e6,
            "OtherReceivablesED": 150 * 1e6,
            "TotalFixedAsset": 20_000 * 1e6,
            "Goodwill": 0.0,
            "ShortTermDebt": 0.0,
            "InterestBearDebt": 0.0,
            "TotalShares": 1_256_197_800,
        }
        if yr < 2025:
            bal["TConstruInProcess"] = 4_000 * 1e6
        balance_rows.append(bal)

        cf: dict[str, Any] = {
            "_date": dt,
            "InfoPublDate": pub,
            "NetOperateCashFlow": np_p * 1.05,
            "NetInvestCashFlow": -5_000 * 1e6,
            "NetFinanceCashFlow": -40_000 * 1e6,
            "GoodsSaleServiceRenderCash": rev * 1.13,
            "DiviProfDistCash": 38_000 * 1e6,
            "ShareRepurchase": 1_000 * 1e6,
        }
        if yr < 2025:
            cf["Purcapitalassents"] = 5_000 * 1e6
        cashflow_rows.append(cf)

    bars = _make_daily_bars(date(2026, 1, 5), 75, 1500.0)
    as_of = bars[0]["date"]

    responses = {
        ("financials", "sh600519"): Envelope(
            domain="financials",
            symbol="sh600519",
            provider="westock",
            as_of=as_of,
            ccy="CNY",
            data={"income": income_rows, "balance": balance_rows, "cashflow": cashflow_rows},
        ),
        ("quote", "sh600519"): Envelope(
            domain="quote",
            symbol="sh600519",
            provider="westock",
            as_of=as_of,
            ccy="CNY",
            data={"price": 1550.0, "total_shares": 1_256_197_800, "name": "贵州茅台"},
        ),
        ("kline", "sh600519"): Envelope(
            domain="kline",
            symbol="sh600519",
            provider="tencent_kline",
            as_of=as_of,
            ccy="CNY",
            data={"bars": bars},
        ),
        ("events", "sh600519"): Envelope(
            domain="events",
            symbol="sh600519",
            provider="westock",
            as_of=as_of,
            ccy="CNY",
            data={"notices": [{"title": "2025年年度报告", "date": "2026-03-30"}], "risks": []},
        ),
    }
    prov = _StaticProvider("mock_cn", responses)
    eng = FallbackEngine(
        providers={"mock_cn": prov},
        domain_chains={
            "financials": ["mock_cn"],
            "quote": ["mock_cn"],
            "kline": ["mock_cn"],
            "events": ["mock_cn"],
        },
        cache=None,
        archive=db,
    )
    return eng, ir, db


def _make_hk_mock_engine(tmp_path: Path) -> tuple[FallbackEngine, IrMaterialsStore, InvestDbStore]:
    cfg = load_config(
        ir_root=tmp_path / "ir_hk",
        db_root=tmp_path / "db_hk",
        cache_dir=tmp_path / "cache_hk",
    )
    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)

    # HK L1 Traditional Chinese filing for FY2025 two-line CapEx
    filing_dir = ir.company_dir("hk00700")
    filing_dir.mkdir(parents=True, exist_ok=True)
    (filing_dir / "2025_annual.txt").write_text(
        "綜合現金流量表\n"
        "單位：人民幣百萬元\n"
        "購置物業、設備及器材    (45,000)\n"
        "購置無形資產            (12,500)\n",
        encoding="utf-8",
    )

    income_rows: list[dict[str, Any]] = []
    balance_rows: list[dict[str, Any]] = []
    cashflow_rows: list[dict[str, Any]] = []

    for yr in range(2016, 2026):
        dt = f"{yr}-12-31"
        pub = f"{yr + 1}-03-20"
        rev = (300_000 + (yr - 2016) * 40_000) * 1e6
        np_p = rev * 0.28
        income_rows.append(
            {
                "_date": dt,
                "InfoPublDate": pub,
                "TotalOperatingRevenue": rev,
                "OperatingRevenue": rev,
                "OperatingCost": rev * 0.48,
                "GrossProfit": rev * 0.52,
                "OperatingExpense": rev * 0.06,
                "TotalAdminExpense": rev * 0.16,
                "RAndD": rev * 0.10,
                "FinancialCost": rev * 0.02,
                "OperatingProfit": rev * 0.30,
                "ProfitBeforeTax": rev * 0.32,
                "IncomeTaxExpense": rev * 0.04,
                "NetProfit": np_p * 1.02,
                "ProfitAttributableToOwners": np_p,
                "BasicEPS": round(np_p / 9.2e9, 4),
                "DilutedEPS": round(np_p / 9.3e9, 4),
            }
        )
        balance_rows.append(
            {
                "_date": dt,
                "InfoPublDate": pub,
                "TotalAssets": rev * 2.5,
                "TotalCurrentAssets": rev * 0.8,
                "TotalLiability": rev * 1.1,
                "TotalCurrentLiability": rev * 0.6,
                "TotalShareholderEquity": rev * 1.4,
                "EquityAttributableToOwners": rev * 1.32,
                "CashEquivalents": rev * 0.30,
                "AccountsReceivable": rev * 0.08,
                "TotalAccountReceivable": rev * 0.35,  # Poisoned HK key!
                "AccountsPayable": rev * 0.15,
                "DeferredRevenue": rev * 0.14,
                "InterestBearDebt": rev * 0.45,
                "LongTermDebt": rev * 0.35,
                "Goodwill": rev * 0.25,
                "TotalShares": 9_200_000_000,
            }
        )
        cf_row: dict[str, Any] = {
            "_date": dt,
            "InfoPublDate": pub,
            "NetOperateCashFlow": np_p * 1.25,
            "NetInvestCashFlow": -80_000 * 1e6,
            "NetFinanceCashFlow": -90_000 * 1e6,
            "DividendsPaid": 32_000 * 1e6,
            "ShareRepurchase": 80_000 * 1e6,
            "CashReceiptsfope": 1.02,  # Poisoned ratio key!
        }
        if yr < 2025:
            cf_row["Purcapitalassents"] = 40_000 * 1e6
        cashflow_rows.append(cf_row)

    bars = _make_daily_bars(date(2026, 1, 5), 75, 420.0)
    as_of = bars[0]["date"]

    responses = {
        ("financials", "hk00700"): Envelope(
            domain="financials",
            symbol="hk00700",
            provider="westock",
            as_of=as_of,
            ccy="CNY",
            data={"income": income_rows, "balance": balance_rows, "cashflow": cashflow_rows},
        ),
        ("quote", "hk00700"): Envelope(
            domain="quote",
            symbol="hk00700",
            provider="westock",
            as_of=as_of,
            ccy="HKD",
            data={"price": 450.0, "total_shares": 9_200_000_000, "name": "腾讯控股"},
        ),
        ("kline", "hk00700"): Envelope(
            domain="kline",
            symbol="hk00700",
            provider="tencent_kline",
            as_of=as_of,
            ccy="HKD",
            data={"bars": bars},
        ),
        ("fx", "fxHKDCNY"): Envelope(
            domain="fx",
            symbol="fxHKDCNY",
            provider="fx_direct",
            as_of=as_of,
            ccy="CNY",
            data={"rate": 0.92, "pair": "HKDCNY"},
        ),
    }
    prov = _StaticProvider("mock_hk", responses)
    eng = FallbackEngine(
        providers={"mock_hk": prov},
        domain_chains={
            "financials": ["mock_hk"],
            "quote": ["mock_hk"],
            "kline": ["mock_hk"],
            "fx": ["mock_hk"],
            "events": ["mock_hk"],
        },
        cache=None,
        archive=db,
    )
    return eng, ir, db


def _make_us_mock_engine(tmp_path: Path) -> tuple[FallbackEngine, IrMaterialsStore, InvestDbStore]:
    cfg = load_config(
        ir_root=tmp_path / "ir_us",
        db_root=tmp_path / "db_us",
        cache_dir=tmp_path / "cache_us",
    )
    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)

    income_rows: list[dict[str, Any]] = []
    balance_rows: list[dict[str, Any]] = []
    cashflow_rows: list[dict[str, Any]] = []

    for yr in range(2016, 2026):
        dt = f"{yr}-09-27"
        pub = f"{yr}-11-01"
        rev = (220_000 + (yr - 2016) * 20_000) * 1e6
        np_p = rev * 0.25
        income_rows.append(
            {
                "_date": dt,
                "filed": pub,
                "fy": yr,
                "fp": "FY",
                "Revenue": rev,
                "CostOfRevenue": rev * 0.55,
                "GrossProfit": rev * 0.45,
                "SGA": rev * 0.065,
                "RAndD": rev * 0.075,
                "OperatingIncome": rev * 0.31,
                "InterestExpense": 3_000 * 1e6,
                "IncomeTax": rev * 0.05,
                "NetIncome": np_p,
                "BasicEPS": round(np_p / 15.2e9, 4),
                "DilutedEPS": round(np_p / 15.3e9, 4),
                "WeightedAverageSharesBasic": 15_200_000_000,
            }
        )
        balance_rows.append(
            {
                "_date": dt,
                "filed": pub,
                "fy": yr,
                "fp": "FY",
                "TotalAssets": rev * 0.90,
                "TotalCurrentAssets": rev * 0.38,
                "TotalLiability": rev * 0.72,
                "TotalCurrentLiabilities": rev * 0.35,
                "TotalShareholderEquity": rev * 0.18,
                "CashEquivalents": rev * 0.16,
                "AccountsReceivable": rev * 0.08,
                "Inventory": rev * 0.02,
                "AccountsPayable": rev * 0.16,
                "ShortTermDebt": 10_000 * 1e6,
                "LongTermDebt": 95_000 * 1e6,
                "InterestBearDebt": 105_000 * 1e6,
                "CommonSharesOutstanding": 15_200_000_000,
            }
        )
        cashflow_rows.append(
            {
                "_date": dt,
                "filed": pub,
                "fy": yr,
                "fp": "FY",
                "NetOperateCashFlow": np_p * 1.15,
                "NetInvestCashFlow": -5_000 * 1e6,
                "NetFinanceCashFlow": -105_000 * 1e6,
                "CapEx": 10_000 * 1e6,
                "DividendsPaid": 15_000 * 1e6,
                "ShareRepurchase": 85_000 * 1e6,
            }
        )

    bars = _make_daily_bars(date(2025, 11, 3), 75, 220.0)
    as_of = bars[0]["date"]

    responses = {
        ("financials", "usAAPL"): Envelope(
            domain="financials",
            symbol="usAAPL",
            provider="sec_xbrl",
            as_of=as_of,
            ccy="USD",
            data={"income": income_rows, "balance": balance_rows, "cashflow": cashflow_rows},
        ),
        ("quote", "usAAPL"): Envelope(
            domain="quote",
            symbol="usAAPL",
            provider="westock",
            as_of=as_of,
            ccy="USD",
            data={"price": 235.0, "total_shares": 15_200_000_000, "name": "Apple Inc."},
        ),
        ("kline", "usAAPL"): Envelope(
            domain="kline",
            symbol="usAAPL",
            provider="sina_us_kline",
            as_of=as_of,
            ccy="USD",
            data={"bars": bars},
        ),
    }
    prov = _StaticProvider("mock_us", responses)
    eng = FallbackEngine(
        providers={"mock_us": prov},
        domain_chains={
            "financials": ["mock_us"],
            "quote": ["mock_us"],
            "kline": ["mock_us"],
            "events": ["mock_us"],
        },
        cache=None,
        archive=db,
    )
    return eng, ir, db


# ---------------------------------------------------------------------------
# 1. Registry tests
# ---------------------------------------------------------------------------


def test_registry_exports_all_14_providers_and_chains(tmp_path: Path) -> None:
    cfg = load_config(ir_root=tmp_path / "ir", db_root=tmp_path / "db", cache_dir=tmp_path / "cache")
    provs = build_providers(cfg)
    assert len(provs) == 13

    eng = build_engine(cfg, use_cache=True)
    assert len(eng.providers) == 14
    expected_names = {
        "westock",
        "sec_xbrl",
        "hithink",
        "calc_from_raw",
        "tencent_qt",
        "sina",
        "ifind_mcp",
        "tencent_kline",
        "sina_us_kline",
        "cninfo",
        "hkex",
        "sec_edgar",
        "transcript",
        "fx_direct",
    }
    assert set(eng.providers.keys()) == expected_names
    assert eng.cache is not None
    assert eng.archive is not None
    assert DOMAIN_CHAINS["financials"] == ["westock", "sec_xbrl", "hithink"]
    assert DOMAIN_CHAINS["filings"] == ["cninfo", "hkex", "sec_edgar", "westock"]
    assert "WestockProvider" in PROVIDERS_ALL
    assert "TranscriptProvider" in PROVIDERS_ALL


# ---------------------------------------------------------------------------
# 2. Field mapper tests (anti-poison, SG&A exclusivity, non-12-31 FY, signs)
# ---------------------------------------------------------------------------


def test_field_mapper_hk_anti_poison_and_signs() -> None:
    env = Envelope(
        domain="financials",
        symbol="hk00700",
        provider="westock",
        as_of="2026-04-01",
        ccy="CNY",
        data={
            "income": [
                {
                    "_date": "2025-12-31",
                    "InfoPublDate": "2026-03-20",
                    "TotalOperatingRevenue": 600_000_000_000,
                    "OperatingCost": -300_000_000_000,
                    "SGA": 50_000_000_000,  # Must NOT map on HK!
                    "OperatingExpense": -30_000_000_000,
                    "TotalAdminExpense": -20_000_000_000,
                }
            ],
            "balance": [
                {
                    "_date": "2025-12-31",
                    "TotalAccountReceivable": 180_000_000_000,  # Poisoned HK key!
                    "Goodwill": 0.0,
                }
            ],
            "cashflow": [
                {
                    "_date": "2025-12-31",
                    "NetOperateCashFlow": 200_000_000_000,
                    "NetInvestCashFlow": -60_000_000_000,
                    "Purcapitalassents": -40_000_000_000,
                    "CashReceiptsfope": 1.05,  # Poisoned ratio key!
                }
            ],
        },
    )
    fields, disclosures, _ = map_financials_envelope(env, market="hk", currency="CNY", as_of="2026-04-01")

    # Anti-poison red lines
    assert "accounts_receivable" not in fields
    assert "cash_from_sales" not in fields
    assert "sga_expense" not in fields

    # Positive normalization for expenses/outflows
    assert fields["operating_cost"]["values"]["FY2025"]["value"] == 300000.0
    assert fields["sell_expense"]["values"]["FY2025"]["value"] == 30000.0
    assert fields["admin_expense"]["values"]["FY2025"]["value"] == 20000.0
    assert fields["capital_expenditure"]["values"]["FY2025"]["value"] == 40000.0

    # Net cash flow preserves negative sign
    assert fields["investing_cash_flow"]["values"]["FY2025"]["value"] == -60000.0

    # Zero value carries source + asserted_zero
    gw = fields["goodwill"]["values"]["FY2025"]
    assert gw["value"] == 0.0
    assert gw["asserted_zero"] is True
    assert gw["source"]["tier"] == "L2"

    assert disclosures == {"FY2025": "2026-03-20"}


def test_field_mapper_us_sga_and_non_december_fye() -> None:
    assert (
        infer_period_key("2025-09-27", market="us", fiscal_year_end="09-27", fiscal_calendar="52_53_week")
        == "FY2025"
    )
    assert (
        infer_period_key("2025-12-27", market="us", fiscal_year_end="09-27", fiscal_calendar="52_53_week")
        == "FY2026Q1"
    )
    assert (
        infer_period_key("2026-03-28", market="us", fiscal_year_end="09-27", fiscal_calendar="52_53_week")
        == "FY2026Q2"
    )

    env = Envelope(
        domain="financials",
        symbol="usAAPL",
        provider="sec_xbrl",
        as_of="2026-02-01",
        ccy="USD",
        data={
            "income": [
                {
                    "_date": "2025-09-27",
                    "filed": "2025-11-01",
                    "fy": 2025,
                    "fp": "FY",
                    "Revenue": 400_000_000_000,
                    "SGA": 26_000_000_000,
                    "OperatingExpense": 10_000_000_000,  # Must NOT map on US
                    "TotalAdminExpense": 16_000_000_000,  # Must NOT map on US
                },
                {
                    "_date": "2025-12-27",
                    "filed": "2026-05-01",  # Future relative to as_of -> filtered out!
                    "fy": 2026,
                    "fp": "Q1",
                    "Revenue": 120_000_000_000,
                },
            ]
        },
    )
    fields, disclosures, _ = map_financials_envelope(
        env,
        market="us",
        currency="USD",
        fiscal_year_end="09-27",
        fiscal_calendar="52_53_week",
        as_of="2026-02-01",
    )
    assert "sga_expense" in fields
    assert "sell_expense" not in fields
    assert "admin_expense" not in fields
    assert "FY2025" in disclosures
    assert "FY2026Q1" not in disclosures


# ---------------------------------------------------------------------------
# 3. Filings fallback tests
# ---------------------------------------------------------------------------


def test_filings_fallback_cn_hk_and_merge_no_overwrite(tmp_path: Path) -> None:
    cn_text = (
        "合并利润表\n单位：元\n"
        "销售费用    5,200,000,000.00\n"
        "管理费用    8,100,000,000.00\n"
        "研发费用    210,000,000.00\n"
        "税金及附加  22,000,000,000.00\n"
        "少数股东损益 3,100,000,000.00\n"
        "合并资产负债表\n单位：元\n"
        "在建工程    4,500,000,000.00\n"
        "合并现金流量表\n单位：元\n"
        "购建固定资产、无形资产和其他长期资产支付的现金  6,300,000,000.00\n"
    )
    for fname, expected in [
        ("sell_expense", 5200.0),
        ("admin_expense", 8100.0),
        ("rd_expense", 210.0),
        ("tax_surcharge", 22000.0),
        ("minority_interest_income", 3100.0),
        ("construction_in_progress", 4500.0),
        ("capital_expenditure", 6300.0),
    ]:
        hit, err = extract_cn_field_from_text(cn_text, fname, "600519/2025_annual.txt")
        assert err is None and hit is not None
        assert hit.value_mn == expected
        assert hit.source["tier"] == "L1"
        assert hit.source["line"] >= 1
        assert len(hit.source["quote"]) >= 6

    # Missing line returns None + reason (never 0)
    miss_hit, miss_reason = extract_cn_field_from_text("合并利润表\n无相关行\n", "rd_expense", "x.txt")
    assert miss_hit is None
    assert miss_reason is not None

    # HK Traditional Chinese two-line CapEx sum
    hk_text = (
        "綜合現金流量表\n單位：人民幣百萬元\n"
        "購置物業、設備及器材    (45,000)\n"
        "購置無形資產            (12,500)\n"
    )
    hk_hit, hk_err = extract_hk_capex_from_text(hk_text, "00700/2025_annual.txt")
    assert hk_err is None and hk_hit is not None
    assert hk_hit.value_mn == 57500.0
    assert hk_hit.source["tier"] == "L1"

    # merge_bundles must NOT overwrite existing non-null value
    ir = IrMaterialsStore(tmp_path / "ir")
    cdir = ir.company_dir("sh600519")
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "2025_annual.txt").write_text(cn_text, encoding="utf-8")

    patch = build_fallback_patch("sh600519", ["FY2025"], ir, "CNY", period_ends={"FY2025": "2025-12-31"})
    bio = load_bundle_io()
    base = {
        "schema_version": "1.0",
        "meta": {"currency": "CNY"},
        "fields": {
            "sell_expense": {
                "unit": "CNY_mn",
                "cumulative": True,
                "values": {
                    "FY2025": {
                        "value": 9999.0,
                        "period_end": "2025-12-31",
                        "source": {"tier": "L2", "provider": "westock"},
                    }
                },
            }
        },
        "issues": [],
    }
    merged = bio.merge_bundles(base, patch)
    # Existing sell_expense stays 9999.0; missing capital_expenditure filled from L1
    assert merged["fields"]["sell_expense"]["values"]["FY2025"]["value"] == 9999.0
    assert merged["fields"]["capital_expenditure"]["values"]["FY2025"]["value"] == 6300.0
    assert merged["fields"]["capital_expenditure"]["values"]["FY2025"]["source"]["tier"] == "L1"


# ---------------------------------------------------------------------------
# 4. Market series tests (point-in-time TTM disclosure gate & cross-currency)
# ---------------------------------------------------------------------------


def test_market_series_pe_ttm_disclosure_gate_and_cross_currency() -> None:
    kline_env = Envelope(
        domain="kline",
        symbol="hk00700",
        provider="tencent_kline",
        as_of="2026-06-01",
        ccy="HKD",
        data={
            "bars": [
                {"date": "2026-06-01", "last": 400.0},
                {"date": "2026-05-20", "last": 400.0},  # After FY2026Q1 disclosure (missing FY2025Q1 -> None)
                {"date": "2026-04-10", "last": 400.0},  # After FY2025 disclosure -> uses FY2025
                {"date": "2026-03-01", "last": 400.0},  # Before earliest disclosure -> omitted!
            ]
        },
    )
    close_s = build_close_series(kline_env, "HKD", as_of="2026-06-01")
    assert list(close_s["values"].keys()) == ["2026-03-01", "2026-04-10", "2026-05-20", "2026-06-01"]
    assert close_s["adjust"] == "none"

    fields = {
        "parent_net_profit": {
            "unit": "CNY_mn",
            "cumulative": True,
            "values": {
                "FY2025": {"value": 100000.0, "period_end": "2025-12-31"},
                "FY2026Q1": {"value": 30000.0, "period_end": "2026-03-31"},
                # Intentionally missing FY2025Q1 so post-Q1-disclosure TTM must be None!
            },
        },
        "total_shares": {
            "unit": "shares",
            "cumulative": False,
            "values": {
                "FY2025": {"value": 1_000_000_000.0, "period_end": "2025-12-31"},
            },
        },
    }
    disclosures = {
        "FY2025": "2026-03-20",
        "FY2026Q1": "2026-05-15",
    }
    pe_s = build_pe_ttm_series(
        close_s,
        fields,
        disclosures,
        currency="CNY",
        quote_currency="HKD",
        fx_rate=0.92,
        fx_date="2026-06-01",
        as_of="2026-06-01",
    )
    # 2026-03-01 < earliest disclosure 2026-03-20 -> omitted
    assert "2026-03-01" not in pe_s["values"]
    # 2026-04-10 uses FY2025: 400 * 0.92 * 1e9 / 1e11 = 3.68
    assert pe_s["values"]["2026-04-10"] == pytest.approx(3.68, rel=1e-4)
    # 2026-05-20 after FY2026Q1 disclosure, missing FY2025Q1 -> None (no lookahead / no fallback)
    assert pe_s["values"]["2026-05-20"] is None
    assert pe_s["method"] == "contract"
    assert "0.9200" in pe_s["note"]
    assert "2026-06-01" in pe_s["note"]


# ---------------------------------------------------------------------------
# 5. Quote verify & research diff tests
# ---------------------------------------------------------------------------


def test_quote_verify_pass_and_direction_flip_fail(tmp_path: Path) -> None:
    src = tmp_path / "filing.txt"
    src.write_text(
        "本集團二零二五年營收實現穩健增長，歸母淨利潤同比增長 15.2%，毛利率提升至 52.3%。\n",
        encoding="utf-8",
    )

    good_report = "管理层在年报中指出「本集团二零二五年营收实现稳健增长……毛利率提升至 52.3%」。\n"
    res_ok = verify_quotes(good_report, sources=[src])
    assert res_ok["passed"] is True
    assert res_ok["matched_count"] == 1

    bad_report = "管理层在年报中指出“归母净利润同比下降 15.2%，毛利率提升至 52.3%”。\n"
    res_bad = verify_quotes(bad_report, sources=[src])
    assert res_bad["passed"] is False
    assert res_bad["failed_count"] == 1
    assert res_bad["results"][0]["best_hint"] is not None


def test_research_diff_revisions(tmp_path: Path) -> None:
    db = InvestDbStore(tmp_path / "db")
    db.archive_envelope(
        {
            "domain": "research",
            "symbol": "sh600519",
            "provider": "westock",
            "as_of": "2026-01-10",
            "data": {
                "target_price": 1800.0,
                "consensus": [
                    {"year": 2026, "eps": 70.0, "net_profit": 88000.0},
                    {"year": 2027, "eps": 78.0, "net_profit": 98000.0},
                ],
            },
        }
    )
    db.archive_envelope(
        {
            "domain": "research",
            "symbol": "sh600519",
            "provider": "westock",
            "as_of": "2026-04-01",
            "data": {
                "target_price": 1950.0,
                "consensus": [
                    {"year": 2026, "eps": 70.3, "net_profit": 84000.0},
                    {"year": 2027, "eps": 82.0, "net_profit": 98000.0},
                ],
            },
        }
    )
    diff = compute_research_diff("sh600519", db)
    assert diff["comparable"] is True
    assert diff["overall_direction"] == "上修"
    by_metric = {r["metric"]: r["direction"] for r in diff["revisions"]}
    assert by_metric["target_price"] == "上修"
    assert by_metric["eps_FY2026"] == "基本持平"
    assert by_metric["net_profit_FY2026"] == "下修"


# ---------------------------------------------------------------------------
# 6. CLI tests (--help, doctor, build --save-db)
# ---------------------------------------------------------------------------


def test_cli_help_and_doctor(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli_main(["--help"])
    assert exc.value.code == 0
    help_out = capsys.readouterr().out
    assert "data_pipeline.py" in help_out

    rc = cli_main(
        [
            "doctor",
            "--ir-root",
            str(tmp_path / "ir"),
            "--db-root",
            str(tmp_path / "db"),
            "--cache-dir",
            str(tmp_path / "cache"),
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["invest_shared"]["ok"] is True
    assert len(payload["providers"]) == 14
    assert isinstance(payload["tools"]["westock_available"], bool)
    assert isinstance(payload["tools"]["westock_cmd"], list)
    assert len(payload["tools"]["westock_cmd"]) >= 1


def test_phase4_hygiene_no_forbidden_tokens() -> None:
    scripts_root = SKILLS_ROOT / "data-pipeline" / "scripts"
    forbidden = (
        "acorn",
        "/Users/",
        "/home/",
        "yapex-skills",
        "acorn-mono",
        "ob-wiki",
        ".hermes",
        ".workbuddy",
        "tomllib",
        "datetime.UTC",
        "StrEnum",
    )
    targets = [
        scripts_root / "providers" / "registry.py",
        scripts_root / "providers" / "__init__.py",
        scripts_root / "data_pipeline.py",
        *sorted((scripts_root / "builders").glob("*.py")),
        *sorted((scripts_root / "tools").glob("*.py")),
    ]
    for path in targets:
        text = path.read_text(encoding="utf-8")
        for tok in forbidden:
            assert tok not in text, f"Forbidden token {tok!r} found in {path}"


def test_cli_build_save_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    eng, _ir, db = _make_cn_mock_engine(tmp_path)
    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: eng)

    rc = cli_main(
        [
            "build",
            "sh600519",
            "--target",
            "all",
            "--save-db",
            "--ir-root",
            str(tmp_path / "ir"),
            "--db-root",
            str(tmp_path / "db"),
            "--cache-dir",
            str(tmp_path / "cache"),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["validation"]["passed"] is True
    assert (db.root / "600519" / "bundles" / "FY2025.json").is_file()
    assert (db.root / "600519" / "bundles" / "FY2025_manifest.json").is_file()


# ---------------------------------------------------------------------------
# 7. Critical Integration Tests: CN / HK / US bundles vs REAL validate_market.py
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("market_kind", ["cn", "hk", "us"])
def test_three_market_bundles_pass_all_real_validate_market_scripts(
    tmp_path: Path,
    market_kind: str,
) -> None:
    if market_kind == "cn":
        eng, ir, db = _make_cn_mock_engine(tmp_path)
        bundle, manifest, summary = build_bundle(
            "sh600519",
            target="all",
            engine=eng,
            ir_store=ir,
            db_store=db,
            fallback_filings=True,
        )
        # Verify L1 fallback filled FY2025 capital_expenditure
        assert bundle["fields"]["capital_expenditure"]["values"]["FY2025"]["source"]["tier"] == "L1"
    elif market_kind == "hk":
        eng, ir, db = _make_hk_mock_engine(tmp_path)
        bundle, manifest, summary = build_bundle(
            "hk00700",
            target="all",
            currency="CNY",
            quote_currency="HKD",
            engine=eng,
            ir_store=ir,
            db_store=db,
            fallback_filings=True,
        )
        assert bundle["meta"]["currency"] == "CNY"
        assert bundle["meta"]["quote_currency"] == "HKD"
        assert bundle["meta"]["fx_rate"] == pytest.approx(0.92, abs=1e-4)
        assert bundle["meta"].get("fx_date")
        assert bundle["fields"]["capital_expenditure"]["values"]["FY2025"]["value"] == 57500.0
        assert "0.9200" in bundle["market_series"]["pe_ttm"]["note"]
    else:
        eng, ir, db = _make_us_mock_engine(tmp_path)
        bundle, manifest, summary = build_bundle(
            "usAAPL",
            target="all",
            fiscal_year_end="09-27",
            fiscal_calendar="52_53_week",
            engine=eng,
            ir_store=ir,
            db_store=db,
            fallback_filings=False,
        )
        assert bundle["meta"]["fiscal_year_end"] == "09-27"
        assert bundle["meta"]["fiscal_calendar"] == "52_53_week"
        assert "sga_expense" in bundle["fields"]
        assert "sell_expense" not in bundle["fields"]

    assert summary["passed"] is True, f"Internal validation failed: {summary['errors']}"
    assert manifest["validation"]["passed"] is True

    bundle_file = tmp_path / f"{market_kind}_bundle.json"
    bundle_file.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")

    # Invoke ALL THREE real skill validate_market.py scripts as subprocesses!
    for skill in ("earnings-teardown", "risk-scan", "3r-framework"):
        script = SKILLS_ROOT / skill / "scripts" / "validate_market.py"
        assert script.is_file(), f"Missing {script}"
        proc = subprocess.run(
            [sys.executable, str(script), str(bundle_file)],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, (
            f"{skill}/validate_market.py failed on {market_kind} bundle!\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


# ---------------------------------------------------------------------------
# 8. CLI build --reuse / --refresh & InvestDbStore.find_latest_bundle tests
# ---------------------------------------------------------------------------


def _build_today_cn_bundle(tmp_path: Path, *, target: str = "all") -> tuple[dict[str, Any], dict[str, Any], Any, InvestDbStore]:
    eng, ir, db = _make_cn_mock_engine(tmp_path)
    bundle, manifest, _summary = build_bundle(
        "sh600519",
        target=target,
        engine=eng,
        ir_store=ir,
        db_store=db,
        fallback_filings=True,
    )
    bundle["meta"]["as_of"] = date.today().isoformat()
    manifest["as_of"] = date.today().isoformat()
    return bundle, manifest, eng, db


def test_invest_db_find_latest_bundle(tmp_path: Path) -> None:
    db = InvestDbStore(tmp_path / "db")
    assert db.find_latest_bundle("sh600519") is None

    db.save_bundle("sh600519", "FY2024", {"meta": {"data_through": "FY2024"}})
    db.save_manifest("sh600519", "FY2024", {"period": "FY2024"})
    db.save_bundle("sh600519", "FY2025", {"meta": {"data_through": "FY2025"}})
    db.save_manifest("sh600519", "FY2025", {"period": "FY2025"})

    # Exact period & alias lookup
    exact = db.find_latest_bundle("600519.SH", period="FY2024")
    assert exact is not None
    assert exact[0].name == "FY2024.json"
    assert exact[1] is not None and exact[1].name == "FY2024_manifest.json"

    alias = db.find_latest_bundle("sh600519", period="2025FY")
    assert alias is not None and alias[0].name == "FY2025.json"

    # Latest lookup skips *_manifest.json
    latest = db.find_latest_bundle("sh600519")
    assert latest is not None and latest[0].name == "FY2025.json"
    assert latest[1] is not None and latest[1].name == "FY2025_manifest.json"
    assert db.find_latest_bundle("sh600519", period="FY2026Q1") is None


def test_cli_build_reuse_hit_same_day_skips_rebuild(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bundle, manifest, _eng, db = _build_today_cn_bundle(tmp_path, target="all")
    saved_b = db.save_bundle("sh600519", "FY2025", bundle)
    db.save_manifest("sh600519", "FY2025", manifest)

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("build_bundle should not be called when today's bundle is reusable")

    monkeypatch.setattr("data_pipeline.build_bundle", _boom)
    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: _eng)

    work_out = tmp_path / "work" / "bundle.json"
    rc = cli_main(
        [
            "build",
            "sh600519",
            "--target",
            "all",
            "--reuse",
            "--ir-root",
            str(tmp_path / "ir"),
            "--db-root",
            str(db.root),
            "--cache-dir",
            str(tmp_path / "cache"),
            "--out",
            str(work_out),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["reused"] is True
    assert out["reused_from"] == str(saved_b)
    assert out["validation"]["passed"] is True
    assert work_out.is_file()
    assert (tmp_path / "work" / "bundle_manifest.json").is_file()


def test_cli_build_reuse_rebuilds_on_stale_date(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bundle, manifest, eng, db = _build_today_cn_bundle(tmp_path, target="all")
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    bundle["meta"]["as_of"] = yesterday
    manifest["as_of"] = yesterday
    manifest["built_date"] = yesterday
    db.save_bundle("sh600519", "FY2025", bundle)
    db.save_manifest("sh600519", "FY2025", manifest)

    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: eng)
    rc = cli_main(
        [
            "build",
            "sh600519",
            "--target",
            "all",
            "--reuse",
            "--ir-root",
            str(tmp_path / "ir"),
            "--db-root",
            str(db.root),
            "--cache-dir",
            str(tmp_path / "cache"),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["reused"] is False
    assert out["rebuild_reason"] == "stale_date"


def test_cli_build_reuse_weekend_hit_via_manifest_built_date(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bundle, manifest, eng, db = _build_today_cn_bundle(tmp_path, target="all")
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    bundle["meta"]["as_of"] = yesterday
    manifest["as_of"] = yesterday
    manifest["built_date"] = date.today().isoformat()
    saved_b = db.save_bundle("sh600519", "FY2025", bundle)
    db.save_manifest("sh600519", "FY2025", manifest)

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("build_bundle should not be called for weekend/holiday built_date==today")

    monkeypatch.setattr("data_pipeline.build_bundle", _boom)
    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: eng)

    work_out = tmp_path / "weekend" / "bundle.json"
    rc = cli_main(
        [
            "build",
            "sh600519",
            "--target",
            "all",
            "--reuse",
            "--ir-root",
            str(tmp_path / "ir"),
            "--db-root",
            str(db.root),
            "--cache-dir",
            str(tmp_path / "cache"),
            "--out",
            str(work_out),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["reused"] is True
    assert out["reused_from"] == str(saved_b)
    assert work_out.is_file()
    assert (tmp_path / "weekend" / "bundle_manifest.json").is_file()

    # Too old as_of (>10 days) must still be rejected as stale_date even if built_date == today
    too_old = (date.today() - timedelta(days=20)).isoformat()
    bundle["meta"]["as_of"] = too_old
    manifest["as_of"] = too_old
    db.save_bundle("sh600519", "FY2025", bundle)
    db.save_manifest("sh600519", "FY2025", manifest)

    monkeypatch.undo()
    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: eng)
    rc2 = cli_main(
        [
            "build",
            "sh600519",
            "--target",
            "all",
            "--reuse",
            "--ir-root",
            str(tmp_path / "ir"),
            "--db-root",
            str(db.root),
            "--cache-dir",
            str(tmp_path / "cache"),
        ]
    )
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["reused"] is False
    assert out2["rebuild_reason"] == "stale_date"


def test_cli_build_reuse_rebuilds_on_validation_failed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bundle, manifest, eng, db = _build_today_cn_bundle(tmp_path, target="teardown")
    # Remove risk-scan required fields not required by teardown (and omit from issues)
    for key in ("accounts_payable", "current_assets", "current_liabilities", "interest_bearing_debt"):
        bundle["fields"].pop(key, None)
    db.save_bundle("sh600519", "FY2025", bundle)
    db.save_manifest("sh600519", "FY2025", manifest)

    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: eng)
    rc = cli_main(
        [
            "build",
            "sh600519",
            "--target",
            "risk-scan",
            "--reuse",
            "--ir-root",
            str(tmp_path / "ir"),
            "--db-root",
            str(db.root),
            "--cache-dir",
            str(tmp_path / "cache"),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["reused"] is False
    assert out["rebuild_reason"] == "validation_failed"


def test_cli_build_reuse_rebuilds_on_period_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bundle, manifest, eng, db = _build_today_cn_bundle(tmp_path, target="all")
    db.save_bundle("sh600519", "FY2025", bundle)
    db.save_manifest("sh600519", "FY2025", manifest)

    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: eng)
    rc = cli_main(
        [
            "build",
            "sh600519",
            "--target",
            "all",
            "--period",
            "FY2026Q1",
            "--reuse",
            "--ir-root",
            str(tmp_path / "ir"),
            "--db-root",
            str(db.root),
            "--cache-dir",
            str(tmp_path / "cache"),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["reused"] is False
    assert out["rebuild_reason"] == "period_mismatch"


def test_cli_build_reuse_refresh_forces_rebuild(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bundle, manifest, eng, db = _build_today_cn_bundle(tmp_path, target="all")
    db.save_bundle("sh600519", "FY2025", bundle)
    db.save_manifest("sh600519", "FY2025", manifest)

    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: eng)
    rc = cli_main(
        [
            "build",
            "sh600519",
            "--target",
            "all",
            "--reuse",
            "--refresh",
            "--ir-root",
            str(tmp_path / "ir"),
            "--db-root",
            str(db.root),
            "--cache-dir",
            str(tmp_path / "cache"),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["reused"] is False
    assert out["rebuild_reason"] == "refresh"


def test_cli_build_reuse_ignores_other_symbol_at_out_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    eng, _ir, db = _make_cn_mock_engine(tmp_path)
    other_out = tmp_path / "shared_work" / "bundle.json"
    other_out.parent.mkdir(parents=True, exist_ok=True)
    other_out.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "meta": {
                    "company": "美的集团",
                    "code": "sz000333",
                    "market": "cn",
                    "currency": "CNY",
                    "data_through": "FY2025",
                    "as_of": date.today().isoformat(),
                },
                "fields": {},
                "issues": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: eng)
    rc = cli_main(
        [
            "build",
            "sh600519",
            "--target",
            "all",
            "--reuse",
            "--ir-root",
            str(tmp_path / "ir"),
            "--db-root",
            str(db.root),
            "--cache-dir",
            str(tmp_path / "cache"),
            "--out",
            str(other_out),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["reused"] is False
    assert out["rebuild_reason"] == "symbol_mismatch"
    written = json.loads(other_out.read_text(encoding="utf-8"))
    assert written["meta"]["code"] == "600519"


def test_cli_batch_reuse_out_dir_finds_companion_manifest_on_weekend(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """batch --symbols ... --out <dir> --reuse 在周末命中 {canon}_bundle.json 时须找回 {canon}_manifest.json 并保留原字段。"""
    bundle, manifest, eng, db = _build_today_cn_bundle(tmp_path, target="all")
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    bundle["meta"]["as_of"] = yesterday
    manifest["as_of"] = yesterday
    manifest["built_date"] = date.today().isoformat()
    manifest["transcript_index"] = {"FY2025": {"prepared_line": 12}}
    manifest["reconciliation_warnings"] = [{"field": "capital_expenditure", "period": "FY2025"}]

    out_dir = tmp_path / "batch_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    bpath = out_dir / "sh600519_bundle.json"
    mpath = out_dir / "sh600519_manifest.json"
    bpath.write_text(json.dumps(bundle, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    monkeypatch.setattr(
        "data_pipeline.build_bundles_many",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("batch reuse should not rebuild")),
    )
    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: eng)

    rc = cli_main(
        [
            "build",
            "--symbols",
            "sh600519",
            "--target",
            "all",
            "--reuse",
            "--ir-root",
            str(tmp_path / "ir"),
            "--db-root",
            str(db.root),
            "--cache-dir",
            str(tmp_path / "cache"),
            "--out",
            str(out_dir),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["results"]["sh600519"]["reused"] is True
    assert out["results"]["sh600519"]["reused_from"] == str(bpath)
    preserved_m = json.loads(mpath.read_text(encoding="utf-8"))
    assert preserved_m["transcript_index"] == {"FY2025": {"prepared_line": 12}}
    assert preserved_m["reconciliation_warnings"] == [{"field": "capital_expenditure", "period": "FY2025"}]


def test_market_series_ttm_blocks_future_fy_disclosure_and_shares_fallback_uses_earliest() -> None:
    """去年 FY 已知披露日在未来时不得漏入当年 Q1 TTM；无已披露股本时回落最早股本而非未来期末股本。"""
    from builders.market_series import _pick_shares_for_date

    close_series = {
        "freq": "daily",
        "values": {
            "2025-05-05": 100.0,
        },
    }
    fields = {
        "parent_net_profit": {
            "unit": "CNY",
            "cumulative": True,
            "values": {
                "2024Q1": {"value": 10e8},
                "2024FY": {"value": 50e8},
                "2025Q1": {"value": 12e8},
            },
        },
        "total_shares": {
            "unit": "shares",
            "cumulative": False,
            "values": {
                "2024FY": {"value": 10e8},
                "2025FY": {"value": 20e8},
            },
        },
    }
    # 2024FY 披露日 2025-06-01 晚于股价日期 2025-05-05 → 不得用 2024FY 算 TTM
    disclosures = {
        "2025Q1": "2025-04-30",
        "2024FY": "2025-06-01",
    }
    pe = build_pe_ttm_series(close_series, fields, disclosures, currency="CNY", quote_currency="CNY", as_of="2025-06-30")
    assert pe["values"]["2025-05-05"] is None

    # 当已披露期内无股本时，_pick_shares_for_date 回落 shares_map 最早期（min），不偷未来期末（max）
    picked = _pick_shares_for_date({"2023FY": 10e8, "2025FY": 20e8}, ["2024Q1"])
    assert picked == pytest.approx(10e8)


def test_build_bundle_aligns_fields_close_and_market_cap_with_fresh_market_series(
    tmp_path: Path,
) -> None:
    """P1-6 回归：当 market_series.close 最新日距 as_of <= 7 天时，对齐 fields.close 与 market_cap；
    超过 7 天（陈旧 K 线）或缺 K 线时保留 quote_env 现价。"""
    eng, ir, db = _make_cn_mock_engine(tmp_path)
    cfg = load_config(ir_root=ir.root, db_root=db.root, cache_dir=tmp_path / "cache")

    # 1) Fresh kline (last bar == as_of, 1557.39 vs quote 1556.0) -> aligned + audit note
    mock_prov = eng.providers["mock_cn"]
    as_of_str = mock_prov._responses[("kline", "sh600519")].as_of
    mock_prov._responses[("quote", "sh600519")].data["price"] = 1556.0
    mock_prov._responses[("kline", "sh600519")].data["bars"][0]["last"] = 1557.39
    bundle, manifest, _ = build_bundle(
        "sh600519",
        target="3r",
        engine=eng,
        config=cfg,
        ir_store=ir,
        db_store=db,
        save_db=False,
    )
    dt_key = bundle["meta"]["data_through"]
    assert bundle["fields"]["close"]["values"][dt_key]["value"] == pytest.approx(1557.39)
    assert bundle["fields"]["close"]["values"][dt_key]["source"]["provider"] == "tencent_kline"
    expected_mcap = round(1557.39 * 1_256_197_800 / 1e6, 4)
    assert bundle["fields"]["market_cap"]["values"][dt_key]["value"] == pytest.approx(expected_mcap, abs=0.01)
    assert any("收盘价对齐" in note for note in (manifest.get("fallback_notes") or []))

    # 2) Stale kline (> 7 days before as_of) -> keep quote_env price 1556.0
    stale_as_of = (date.fromisoformat(as_of_str) + timedelta(days=15)).isoformat()
    mock_prov._responses[("quote", "sh600519")].as_of = stale_as_of
    mock_prov._responses[("quote", "sh600519")].data["price"] = 1556.0
    bundle_stale, manifest_stale, _ = build_bundle(
        "sh600519",
        target="3r",
        engine=eng,
        config=cfg,
        ir_store=ir,
        db_store=db,
        save_db=False,
    )
    dt_stale = bundle_stale["meta"]["data_through"]
    assert bundle_stale["fields"]["close"]["values"][dt_stale]["value"] == pytest.approx(1556.0)
    assert not any("收盘价对齐" in note for note in (manifest_stale.get("fallback_notes") or []))

    # 3) Missing kline -> keep quote_env price 1556.0
    eng_no_kline = FallbackEngine(
        providers={"mock_cn": mock_prov},
        domain_chains={"financials": ["mock_cn"], "quote": ["mock_cn"], "events": ["mock_cn"]},
        cache=None,
        archive=db,
    )
    bundle_nk, _manifest_nk, _ = build_bundle(
        "sh600519",
        target="3r",
        engine=eng_no_kline,
        config=cfg,
        ir_store=ir,
        db_store=db,
        save_db=False,
    )
    dt_nk = bundle_nk["meta"]["data_through"]
    assert bundle_nk["fields"]["close"]["values"][dt_nk]["value"] == pytest.approx(1556.0)


def test_cli_common_flags_work_before_after_and_override_subcommand() -> None:
    """公共参数放在子命令前、后或前后混传时，子命令默认值不得静默覆盖顶层已传值。"""
    from data_pipeline import build_parser

    parser = build_parser()

    # 1) 都不传 -> 四项均为 None
    a_none = parser.parse_args(["doctor"])
    assert (a_none.ir_root, a_none.db_root, a_none.cache_dir, a_none.log_file) == (
        None,
        None,
        None,
        None,
    )

    # 2) 仅放子命令之前 -> 全部保留
    for tail in (
        ["build", "sh600519"],
        ["prepare", "sh600519"],
        ["doctor"],
        ["fetch", "--domain", "quote", "sh600519"],
    ):
        a_before = parser.parse_args(
            [
                "--ir-root", "/A",
                "--db-root", "/B",
                "--cache-dir", "/C",
                "--log-file", "/L1",
                *tail,
            ]
        )
        assert (a_before.ir_root, a_before.db_root, a_before.cache_dir, a_before.log_file) == (
            "/A",
            "/B",
            "/C",
            "/L1",
        ), f"before-subcommand failed for {tail}"

    # 3) 仅放子命令之后 -> 全部保留
    a_after = parser.parse_args(
        [
            "build", "sh600519",
            "--ir-root", "/A",
            "--db-root", "/B",
            "--cache-dir", "/C",
            "--log-file", "/L1",
        ]
    )
    assert (a_after.ir_root, a_after.db_root, a_after.cache_dir, a_after.log_file) == (
        "/A",
        "/B",
        "/C",
        "/L1",
    )

    # 4) 前后同时传 -> 子命令覆盖重复项，未重复项保留顶层值
    a_mix = parser.parse_args(
        [
            "--ir-root", "/A",
            "--db-root", "/B",
            "--log-file", "/L1",
            "build", "sh600519",
            "--ir-root", "/A2",
        ]
    )
    assert (a_mix.ir_root, a_mix.db_root, a_mix.cache_dir, a_mix.log_file) == (
        "/A2",
        "/B",
        None,
        "/L1",
    )

