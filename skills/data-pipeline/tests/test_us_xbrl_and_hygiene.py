"""Red-first tests for US XBRL field completion, inline XBRL stripping, and transcript hygiene."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from builders.bundle_builder import build_bundle, validate_bundle_for_target
from core.config import PipelineConfig
from core.engine import FallbackEngine
from core.protocol import Envelope
from providers import sec_edgar as sec_edgar_mod
from providers import sec_xbrl as sec_xbrl_mod
from providers import transcript as transcript_mod
from providers.sec_edgar import SecEdgarProvider
from providers.sec_xbrl import SecXbrlProvider
from providers.transcript import TranscriptProvider
from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore


def _make_cfg(tmp_path: Path) -> PipelineConfig:
    return PipelineConfig(
        ir_root=tmp_path / "ir_materials",
        db_root=tmp_path / "invest_db",
        cache_dir=tmp_path / "cache",
        sec_user_agent="test-suite qa@example.com",
        proxy=None,
    )


def _fact(start: str | None, end: str, val: float, *, form: str = "10-K", fy: int = 2025, fp: str = "FY", filed: str = "2026-02-01") -> dict[str, Any]:
    out: dict[str, Any] = {"end": end, "val": val, "form": form, "fy": fy, "fp": fp, "filed": filed}
    if start is not None:
        out["start"] = start
    return out


class _DummyProvider:
    def __init__(self, name: str, domain: str, data: dict[str, Any], as_of: str = "2026-11-05") -> None:
        self.name = name
        self._domain = domain
        self._data = data
        self._as_of = as_of

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        return domain == self._domain

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        return Envelope(
            domain=domain,
            symbol=symbol,
            provider=self.name,
            data=self._data,
            as_of=self._as_of,
            ccy="USD",
        )


def test_us_xbrl_fills_split_sga_interest_ppe_and_manifest_supplemental(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_cfg(tmp_path)
    sec_provider = SecXbrlProvider(config=cfg)

    # Build 10 annual periods (2016..2025) + 2026Q3 where SGA is split into S&M + G&A,
    # InterestExpense uses InterestAndDebtExpense, 2026Q3 PPE uses Gross - AccumDep, and SBC exists.
    us_gaap: dict[str, Any] = {
        "Revenues": {"units": {"USD": []}},
        "CostOfRevenue": {"units": {"USD": []}},
        "GrossProfit": {"units": {"USD": []}},
        "SellingAndMarketingExpense": {"units": {"USD": []}},
        "GeneralAndAdministrativeExpense": {"units": {"USD": []}},
        "ResearchAndDevelopmentExpense": {"units": {"USD": []}},
        "OperatingIncomeLoss": {"units": {"USD": []}},
        "InterestAndDebtExpense": {"units": {"USD": []}},
        "IncomeTaxExpenseBenefit": {"units": {"USD": []}},
        "NetIncomeLoss": {"units": {"USD": []}},
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": {"units": {"USD": []}},
        "EarningsPerShareBasic": {"units": {"USD/shares": []}},
        "EarningsPerShareDiluted": {"units": {"USD/shares": []}},
        "WeightedAverageNumberOfSharesOutstandingBasic": {"units": {"shares": []}},
        "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": []}},
        "Assets": {"units": {"USD": []}},
        "AssetsCurrent": {"units": {"USD": []}},
        "Liabilities": {"units": {"USD": []}},
        "LiabilitiesCurrent": {"units": {"USD": []}},
        "StockholdersEquity": {"units": {"USD": []}},
        "CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": []}},
        "ShortTermInvestments": {"units": {"USD": []}},
        "AccountsReceivableNetCurrent": {"units": {"USD": []}},
        "InventoryNet": {"units": {"USD": []}},
        "LongTermDebtNoncurrent": {"units": {"USD": []}},
        "ShortTermBorrowings": {"units": {"USD": []}},
        "PropertyPlantAndEquipmentNet": {"units": {"USD": []}},
        "PropertyPlantAndEquipmentGross": {"units": {"USD": []}},
        "AccumulatedDepreciationDepletionAndAmortizationPropertyPlantAndEquipment": {"units": {"USD": []}},
        "AccountsPayableCurrent": {"units": {"USD": []}},
        "ContractWithCustomerLiabilityCurrent": {"units": {"USD": []}},
        "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": []}},
        "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": []}},
        "PaymentsOfDividends": {"units": {"USD": []}},
        "PaymentsForRepurchaseOfCommonStock": {"units": {"USD": []}},
        "NetCashProvidedByUsedInInvestingActivities": {"units": {"USD": []}},
        "NetCashProvidedByUsedInFinancingActivities": {"units": {"USD": []}},
        "DepreciationDepletionAndAmortization": {"units": {"USD": []}},
        "ShareBasedCompensation": {"units": {"USD": []}},
    }

    for yr in range(2016, 2026):
        s, e = f"{yr}-01-01", f"{yr}-12-31"
        filed = f"{yr + 1}-02-15"
        rev = 100e9 + (yr - 2016) * 20e9
        cost = rev * 0.42
        gp = rev - cost
        sm = rev * 0.08
        ga = rev * 0.05
        rd = rev * 0.14
        op = gp - sm - ga - rd
        tax = op * 0.16
        ni = op - tax
        us_gaap["Revenues"]["units"]["USD"].append(_fact(s, e, rev, fy=yr, filed=filed))
        us_gaap["CostOfRevenue"]["units"]["USD"].append(_fact(s, e, cost, fy=yr, filed=filed))
        us_gaap["GrossProfit"]["units"]["USD"].append(_fact(s, e, gp, fy=yr, filed=filed))
        us_gaap["SellingAndMarketingExpense"]["units"]["USD"].append(_fact(s, e, sm, fy=yr, filed=filed))
        us_gaap["GeneralAndAdministrativeExpense"]["units"]["USD"].append(_fact(s, e, ga, fy=yr, filed=filed))
        us_gaap["ResearchAndDevelopmentExpense"]["units"]["USD"].append(_fact(s, e, rd, fy=yr, filed=filed))
        us_gaap["OperatingIncomeLoss"]["units"]["USD"].append(_fact(s, e, op, fy=yr, filed=filed))
        us_gaap["InterestAndDebtExpense"]["units"]["USD"].append(_fact(s, e, 0.3e9, fy=yr, filed=filed))
        us_gaap["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"]["units"]["USD"].append(_fact(s, e, op, fy=yr, filed=filed))
        us_gaap["IncomeTaxExpenseBenefit"]["units"]["USD"].append(_fact(s, e, tax, fy=yr, filed=filed))
        us_gaap["NetIncomeLoss"]["units"]["USD"].append(_fact(s, e, ni, fy=yr, filed=filed))
        us_gaap["EarningsPerShareBasic"]["units"]["USD/shares"].append(_fact(s, e, ni / 12e9, fy=yr, filed=filed))
        us_gaap["EarningsPerShareDiluted"]["units"]["USD/shares"].append(_fact(s, e, ni / 12.2e9, fy=yr, filed=filed))
        us_gaap["WeightedAverageNumberOfSharesOutstandingBasic"]["units"]["shares"].append(_fact(s, e, 12e9, fy=yr, filed=filed))
        us_gaap["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"].append(_fact(s, e, 12.2e9, fy=yr, filed=filed))

        us_gaap["Assets"]["units"]["USD"].append(_fact(None, e, 400e9, fy=yr, filed=filed))
        us_gaap["AssetsCurrent"]["units"]["USD"].append(_fact(None, e, 160e9, fy=yr, filed=filed))
        us_gaap["Liabilities"]["units"]["USD"].append(_fact(None, e, 120e9, fy=yr, filed=filed))
        us_gaap["LiabilitiesCurrent"]["units"]["USD"].append(_fact(None, e, 80e9, fy=yr, filed=filed))
        us_gaap["StockholdersEquity"]["units"]["USD"].append(_fact(None, e, 280e9, fy=yr, filed=filed))
        us_gaap["CashAndCashEquivalentsAtCarryingValue"]["units"]["USD"].append(_fact(None, e, 30e9, fy=yr, filed=filed))
        us_gaap["ShortTermInvestments"]["units"]["USD"].append(_fact(None, e, 70e9, fy=yr, filed=filed))
        us_gaap["AccountsReceivableNetCurrent"]["units"]["USD"].append(_fact(None, e, 40e9, fy=yr, filed=filed))
        us_gaap["InventoryNet"]["units"]["USD"].append(_fact(None, e, 3e9, fy=yr, filed=filed))
        us_gaap["LongTermDebtNoncurrent"]["units"]["USD"].append(_fact(None, e, 15e9, fy=yr, filed=filed))
        us_gaap["ShortTermBorrowings"]["units"]["USD"].append(_fact(None, e, 2e9, fy=yr, filed=filed))
        us_gaap["PropertyPlantAndEquipmentNet"]["units"]["USD"].append(_fact(None, e, 100e9 + (yr - 2016) * 8e9, fy=yr, filed=filed))
        us_gaap["AccountsPayableCurrent"]["units"]["USD"].append(_fact(None, e, 10e9, fy=yr, filed=filed))
        us_gaap["ContractWithCustomerLiabilityCurrent"]["units"]["USD"].append(_fact(None, e, 5e9, fy=yr, filed=filed))

        us_gaap["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"].append(_fact(s, e, ni * 1.15, fy=yr, filed=filed))
        us_gaap["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"].append(_fact(s, e, 30e9, fy=yr, filed=filed))
        us_gaap["PaymentsOfDividends"]["units"]["USD"].append(_fact(s, e, 5e9, fy=yr, filed=filed))
        us_gaap["PaymentsForRepurchaseOfCommonStock"]["units"]["USD"].append(_fact(s, e, 40e9, fy=yr, filed=filed))
        us_gaap["NetCashProvidedByUsedInInvestingActivities"]["units"]["USD"].append(_fact(s, e, -35e9, fy=yr, filed=filed))
        us_gaap["NetCashProvidedByUsedInFinancingActivities"]["units"]["USD"].append(_fact(s, e, -45e9, fy=yr, filed=filed))
        us_gaap["DepreciationDepletionAndAmortization"]["units"]["USD"].append(_fact(s, e, 14e9, fy=yr, filed=filed))
        us_gaap["ShareBasedCompensation"]["units"]["USD"].append(_fact(s, e, 22e9, fy=yr, filed=filed))

    # Add 2025Q3 and 2026Q3 cumulative (10-Q) where PropertyPlantAndEquipmentNet is omitted and Gross - AccumDep is reported
    for yr in (2025, 2026):
        s, e = f"{yr}-01-01", f"{yr}-09-30"
        filed = f"{yr}-10-30"
        rev = 260e9 if yr == 2025 else 300e9
        cost = rev * 0.40
        gp = rev - cost
        sm = rev * 0.075
        ga = rev * 0.045
        rd = rev * 0.14
        op = gp - sm - ga - rd
        tax = op * 0.16
        ni = op - tax
        us_gaap["Revenues"]["units"]["USD"].append(_fact(s, e, rev, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["CostOfRevenue"]["units"]["USD"].append(_fact(s, e, cost, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["GrossProfit"]["units"]["USD"].append(_fact(s, e, gp, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["SellingAndMarketingExpense"]["units"]["USD"].append(_fact(s, e, sm, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["GeneralAndAdministrativeExpense"]["units"]["USD"].append(_fact(s, e, ga, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["ResearchAndDevelopmentExpense"]["units"]["USD"].append(_fact(s, e, rd, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["OperatingIncomeLoss"]["units"]["USD"].append(_fact(s, e, op, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["InterestAndDebtExpense"]["units"]["USD"].append(_fact(s, e, 0.25e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"]["units"]["USD"].append(_fact(s, e, op, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["IncomeTaxExpenseBenefit"]["units"]["USD"].append(_fact(s, e, tax, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["NetIncomeLoss"]["units"]["USD"].append(_fact(s, e, ni, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["EarningsPerShareBasic"]["units"]["USD/shares"].append(_fact(s, e, ni / 12e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["EarningsPerShareDiluted"]["units"]["USD/shares"].append(_fact(s, e, ni / 12.2e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["WeightedAverageNumberOfSharesOutstandingBasic"]["units"]["shares"].append(_fact(s, e, 12e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"].append(_fact(s, e, 12.2e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["Assets"]["units"]["USD"].append(_fact(None, e, 480e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["AssetsCurrent"]["units"]["USD"].append(_fact(None, e, 175e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["Liabilities"]["units"]["USD"].append(_fact(None, e, 140e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["LiabilitiesCurrent"]["units"]["USD"].append(_fact(None, e, 85e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["StockholdersEquity"]["units"]["USD"].append(_fact(None, e, 340e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["CashAndCashEquivalentsAtCarryingValue"]["units"]["USD"].append(_fact(None, e, 35e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["ShortTermInvestments"]["units"]["USD"].append(_fact(None, e, 65e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["AccountsReceivableNetCurrent"]["units"]["USD"].append(_fact(None, e, 45e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["InventoryNet"]["units"]["USD"].append(_fact(None, e, 4e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["LongTermDebtNoncurrent"]["units"]["USD"].append(_fact(None, e, 25e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["ShortTermBorrowings"]["units"]["USD"].append(_fact(None, e, 2e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["PropertyPlantAndEquipmentGross"]["units"]["USD"].append(_fact(None, e, 280e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["AccumulatedDepreciationDepletionAndAmortizationPropertyPlantAndEquipment"]["units"]["USD"].append(_fact(None, e, 80e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["AccountsPayableCurrent"]["units"]["USD"].append(_fact(None, e, 11e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["ContractWithCustomerLiabilityCurrent"]["units"]["USD"].append(_fact(None, e, 6e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"].append(_fact(s, e, ni * 1.1, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"].append(_fact(s, e, 50e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["PaymentsOfDividends"]["units"]["USD"].append(_fact(s, e, 4e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["PaymentsForRepurchaseOfCommonStock"]["units"]["USD"].append(_fact(s, e, 30e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["NetCashProvidedByUsedInInvestingActivities"]["units"]["USD"].append(_fact(s, e, -52e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["NetCashProvidedByUsedInFinancingActivities"]["units"]["USD"].append(_fact(s, e, -34e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["DepreciationDepletionAndAmortization"]["units"]["USD"].append(_fact(s, e, 15e9, form="10-Q", fy=yr, fp="Q3", filed=filed))
        us_gaap["ShareBasedCompensation"]["units"]["USD"].append(_fact(s, e, 18e9, form="10-Q", fy=yr, fp="Q3", filed=filed))

    companyfacts = {"entityName": "Alphabet Test Inc.", "facts": {"us-gaap": us_gaap}}

    def fake_get(url: str, **kwargs: Any) -> str:
        if "company_tickers.json" in url:
            return json.dumps({"0": {"cik_str": 1652044, "ticker": "GOOGL", "title": "Alphabet Inc."}})
        if "CIK0001652044.json" in url:
            return json.dumps(companyfacts)
        raise RuntimeError(f"Unexpected URL: {url}")

    monkeypatch.setattr(sec_xbrl_mod, "http_get", fake_get)

    quote_prov = _DummyProvider("quote_direct", "quote", {"price": 180.0, "total_shares": 12e9, "market_cap": 2160e9})
    kline_prov = _DummyProvider(
        "sina_us_kline",
        "kline",
        {"bars": [{"date": "2026-11-05", "close": 180.0}, {"date": "2025-11-05", "close": 150.0}]},
    )
    engine = FallbackEngine(
        providers={
            "sec_xbrl": sec_provider,
            "quote_direct": quote_prov,
            "sina_us_kline": kline_prov,
        },
        domain_chains={"financials": ["sec_xbrl"], "quote": ["quote_direct"], "kline": ["sina_us_kline"]},
    )

    bundle, manifest, summary = build_bundle(
        "usGOOGL",
        target="all",
        period="FY2026Q3",
        config=cfg,
        engine=engine,
        ir_store=IrMaterialsStore(cfg.ir_root),
        db_store=InvestDbStore(cfg.db_root),
        fallback_filings=False,
        auto_fetch_transcript=False,
        save_db=False,
    )

    fields = bundle["fields"]
    # 1) sga_expense derived cleanly from S&M + G&A; sell_expense / admin_expense absent per US contract
    assert "sell_expense" not in fields
    assert "admin_expense" not in fields
    sga_q3 = fields["sga_expense"]["values"]["FY2026Q3"]
    assert sga_q3["value"] == pytest.approx(36000.0, rel=1e-4)  # (0.075 + 0.045) * 300B = 36B = 36000M
    assert "derived" in sga_q3["source"]
    assert "SellingAndMarketingExpense" in sga_q3["source"]["derived"]

    # 2) interest_expense captured via InterestAndDebtExpense
    assert fields["interest_expense"]["values"]["FY2026Q3"]["value"] == pytest.approx(250.0, rel=1e-4)
    assert fields["interest_expense"]["values"]["FY2025"]["value"] == pytest.approx(300.0, rel=1e-4)

    # 3) fixed_assets@FY2026Q3 derived from Gross - AccumDep
    assert fields["fixed_assets"]["values"]["FY2026Q3"]["value"] == pytest.approx(200000.0, rel=1e-4)

    # 4) manifest carries supplemental S&M/G&A breakdown and SBC
    supp = manifest.get("xbrl_supplemental") or {}
    assert supp["FY2026Q3"]["sell_and_marketing"] == pytest.approx(22500.0, rel=1e-4)
    assert supp["FY2026Q3"]["general_and_admin"] == pytest.approx(13500.0, rel=1e-4)
    assert supp["FY2026Q3"]["sbc_expense"] == pytest.approx(18000.0, rel=1e-4)
    assert supp["FY2026Q3"]["buyback_paid"] == pytest.approx(30000.0, rel=1e-4)

    # 5) bundle passes strict 3-skill validation
    assert summary["passed"] is True, summary["errors"]


def test_ir_materials_strips_inline_xbrl_hidden_and_sec_edgar_regenerates_dirty_cache(
    tmp_path: Path,
) -> None:
    cfg = _make_cfg(tmp_path)
    store = IrMaterialsStore(cfg.ir_root)
    cdir = store.company_dir("usGOOGL")
    cdir.mkdir(parents=True, exist_ok=True)

    hidden_blob = " ".join(["us-gaap:Revenues 2026-09-30 1234567890"] * 1800)  # > 50 KB
    html = (
        "<html><head><title>10-Q</title></head><body>"
        f"<ix:header><ix:hidden>{hidden_blob}</ix:hidden><ix:references>ref</ix:references></ix:header>"
        f"<div style=\"display: none\">{hidden_blob}</div>"
        f"<span style=\"visibility:hidden\">secret xbrl</span>"
        "<h1>Item 1. Financial Statements</h1>"
        "<p>Total Revenues: $100,000 million.</p>"
        "</body></html>"
    )
    html_path = cdir / "GOOGL_谷歌_2026-09-30_10q.html"
    txt_path = cdir / "GOOGL_谷歌_2026-09-30_10q.txt"
    html_path.write_text(html, encoding="utf-8")

    # Simulate a dirty legacy cached TXT with a 52KB line 1
    txt_path.write_text(("X" * 52_000) + "\nOld content\n", encoding="utf-8")

    provider = SecEdgarProvider(config=cfg, store=store)
    env = provider.fetch("filings", "usGOOGL", kind="quarterly", year=2026)
    cleaned_txt = Path(env.data["txt_path"]).read_text(encoding="utf-8")
    first_line = cleaned_txt.splitlines()[0]
    assert len(first_line) < 500
    assert "us-gaap:Revenues" not in cleaned_txt
    assert "secret xbrl" not in cleaned_txt
    assert "Total Revenues: $100,000 million." in cleaned_txt

    # Deduplication prefers clean Alphabet file over dirty duplicate if both exist
    dirty_dup = cdir / "GOOGL_谷歌_2025_an.txt"
    clean_dup = cdir / "GOOGL_Alphabet_2025_an.txt"
    dirty_dup.write_text(("Y" * 37_000) + "\n2025 10-K\n", encoding="utf-8")
    clean_dup.write_text("# Form 10-K 2025\nClean content\n", encoding="utf-8")
    deduped = store.deduplicate_filing_paths([dirty_dup, clean_dup])
    assert deduped == [clean_dup]


def test_transcript_strips_yahoo_nav_noise_and_fixes_period_from_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_cfg(tmp_path)
    store = IrMaterialsStore(cfg.ir_root)
    provider = TranscriptProvider(config=cfg, store=store)

    nav_lines = ["* [Home](https://finance.yahoo.com/)", "Oops, something went wrong", "Trending Tickers"] * 120
    body_lines = [
        "Title: Alphabet Inc. (GOOGL) Q3 2026 Earnings Call Transcript",
        "URL Source: https://finance.yahoo.com/quote/GOOGL/earnings_call/q3-2026.html",
        "",
        *nav_lines,
        "Prepared Remarks",
        "Operator: Good afternoon, and welcome to Alphabet's third quarter 2026 earnings call.",
        "Sundar Pichai: Search and Cloud delivered strong momentum in Q3 2026.",
        "Questions and Answers",
        "Analyst: Can you comment on CapEx?",
        "Anat Ashkenazi: CapEx was $51.4 billion year-to-date.",
        "Related Quotes",
        "GOOGL 180.00 +1.2%",
        "Terms and Privacy Policy",
    ]
    raw_jina = "\n".join(body_lines)

    monkeypatch.setattr(provider, "_jina", lambda url, timeout=60.0: raw_jina)

    env = provider.fetch(
        "transcript",
        "usGOOGL",
        period="2026Q4",
        transcript_url="https://finance.yahoo.com/quote/GOOGL/earnings_call/q3-2026.html",
    )
    saved_path = Path(env.data["path"])
    assert saved_path.name == "2026Q3_transcript.md"
    assert env.data["period"] == "2026Q3"

    saved_text = saved_path.read_text(encoding="utf-8")
    assert "Oops, something went wrong" not in saved_text
    assert "Trending Tickers" not in saved_text
    assert "Terms and Privacy Policy" not in saved_text
    assert "Prepared Remarks" in saved_text
    assert "Sundar Pichai" in saved_text
    assert any("2026Q3" in n and "2026Q4" in n for n in env.notes)


def test_sec_xbrl_dei_cover_rows_do_not_halve_balance_sheet_years(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Single-class US issuers report dei:EntityCommonStockSharesOutstanding on cover dates (~Feb);
    _filter_by_years must count substantive FY balance-sheet rows instead of letting dei-only FY rows
    consume half the requested year budget.
    """
    from builders.field_mapper import infer_fiscal_year_end, map_financials_envelope

    cfg = _make_cfg(tmp_path)
    provider = SecXbrlProvider(config=cfg)

    assets: list[dict[str, Any]] = []
    liab: list[dict[str, Any]] = []
    equity: list[dict[str, Any]] = []
    dei_shares: list[dict[str, Any]] = []
    rev: list[dict[str, Any]] = []

    for yr in range(2014, 2026):
        pe = f"{yr}-12-31"
        cover_dt = f"{yr + 1}-02-07"
        filed = f"{yr + 1}-02-10"
        rev.append(_fact(f"{yr}-01-01", pe, 10e9 + (yr - 2014) * 1e9, fy=yr, filed=filed))
        assets.append(_fact(None, pe, 20e9 + (yr - 2014) * 2e9, fy=yr, filed=filed))
        liab.append(_fact(None, pe, 8e9 + (yr - 2014) * 0.5e9, fy=yr, filed=filed))
        equity.append(_fact(None, pe, 12e9 + (yr - 2014) * 1.5e9, fy=yr, filed=filed))
        dei_shares.append(_fact(None, cover_dt, 315_000_000 - (yr - 2014) * 2_000_000, form="10-K", fy=yr, fp="FY", filed=filed))

    # Add a 10-K/A DEI-only cover row landing on a quarter-end date + a real 10-Q row on the same date
    dei_shares.append({"end": "2025-03-31", "val": 310_000_000, "form": "10-K/A", "fy": 2024, "fp": "FY", "filed": "2025-04-02"})
    assets.append(_fact(None, "2025-03-31", 43e9, form="10-Q", fy=2025, fp="Q1", filed="2025-04-29"))
    liab.append(_fact(None, "2025-03-31", 14e9, form="10-Q", fy=2025, fp="Q1", filed="2025-04-29"))
    equity.append(_fact(None, "2025-03-31", 29e9, form="10-Q", fy=2025, fp="Q1", filed="2025-04-29"))

    facts_payload = {
        "entityName": "S&P Global Inc.",
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": rev}},
                "Assets": {"units": {"USD": assets}},
                "Liabilities": {"units": {"USD": liab}},
                "StockholdersEquity": {"units": {"USD": equity}},
            },
            "dei": {
                "EntityCommonStockSharesOutstanding": {"units": {"shares": dei_shares}},
            },
        },
    }

    def fake_get(url: str, **kwargs: Any) -> str:
        if "company_tickers.json" in url:
            return json.dumps({"0": {"cik_str": 64040, "ticker": "SPGI", "title": "S&P Global Inc."}})
        if "CIK0000064040.json" in url:
            return json.dumps(facts_payload)
        raise RuntimeError(f"Unexpected URL: {url}")

    monkeypatch.setattr(sec_xbrl_mod, "http_get", fake_get)

    env = provider.fetch("financials", "SPGI", years=10)
    bal_rows = env.data["balance"]

    real_fy_dates = sorted(
        r["_date"] for r in bal_rows if r.get("fp") == "FY" and r.get("TotalAssets") is not None
    )
    assert len(real_fy_dates) == 10, f"expected 10 real FY balance rows, got {real_fy_dates}"
    assert real_fy_dates[0] == "2016-12-31"
    assert real_fy_dates[-1] == "2025-12-31"

    dei_fy_rows = [r for r in bal_rows if r.get("fp_trusted") and r.get("CommonSharesOutstanding") is not None]
    assert len(dei_fy_rows) >= 10

    q1_2025_rows = [r for r in bal_rows if r["_date"] == "2025-03-31" and r.get("TotalAssets") is not None]
    assert len(q1_2025_rows) == 1

    # infer_fiscal_year_end must skip fp_trusted DEI cover rows (e.g. 02-07 / 03-31)
    assert infer_fiscal_year_end(bal_rows) == "12-31"

    fields, _, _ = map_financials_envelope(env, market="us")
    ta_vals = fields["total_assets"]["values"]
    ts_vals = fields["total_shares"]["values"]
    for yr in range(2016, 2026):
        assert f"FY{yr}" in ta_vals, f"missing FY{yr} in total_assets"
        assert f"FY{yr}" in ts_vals, f"missing FY{yr} in total_shares"


def test_us_xbrl_extracts_acquisitions_and_debt_issuance_into_supplemental(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_cfg(tmp_path)
    sec_provider = SecXbrlProvider(config=cfg)

    us_gaap: dict[str, Any] = {
        "Revenues": {"units": {"USD": []}},
        "CostOfRevenue": {"units": {"USD": []}},
        "GrossProfit": {"units": {"USD": []}},
        "SellingGeneralAndAdministrativeExpense": {"units": {"USD": []}},
        "OperatingIncomeLoss": {"units": {"USD": []}},
        "IncomeTaxExpenseBenefit": {"units": {"USD": []}},
        "NetIncomeLoss": {"units": {"USD": []}},
        "Assets": {"units": {"USD": []}},
        "Liabilities": {"units": {"USD": []}},
        "StockholdersEquity": {"units": {"USD": []}},
        "CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": []}},
        "AccountsReceivableNetCurrent": {"units": {"USD": []}},
        "LongTermDebtNoncurrent": {"units": {"USD": []}},
        "ContractWithCustomerLiabilityCurrent": {"units": {"USD": []}},
        "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": []}},
        "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": []}},
        "PaymentsOfDividends": {"units": {"USD": []}},
        "PaymentsForRepurchaseOfCommonStock": {"units": {"USD": []}},
        "NetCashProvidedByUsedInInvestingActivities": {"units": {"USD": []}},
        "NetCashProvidedByUsedInFinancingActivities": {"units": {"USD": []}},
        "PaymentsToAcquireBusinessesNetOfCashAcquired": {"units": {"USD": []}},
        "ProceedsFromIssuanceOfLongTermDebt": {"units": {"USD": []}},
        "RepaymentsOfLongTermDebt": {"units": {"USD": []}},
    }

    for yr in range(2016, 2026):
        s, e = f"{yr}-01-01", f"{yr}-12-31"
        filed = f"{yr + 1}-02-15"
        rev = 50e9 + (yr - 2016) * 5e9
        cost = rev * 0.30
        gp = rev - cost
        sga = rev * 0.25
        op = gp - sga
        tax = op * 0.21
        ni = op - tax
        us_gaap["Revenues"]["units"]["USD"].append(_fact(s, e, rev, fy=yr, filed=filed))
        us_gaap["CostOfRevenue"]["units"]["USD"].append(_fact(s, e, cost, fy=yr, filed=filed))
        us_gaap["GrossProfit"]["units"]["USD"].append(_fact(s, e, gp, fy=yr, filed=filed))
        us_gaap["SellingGeneralAndAdministrativeExpense"]["units"]["USD"].append(_fact(s, e, sga, fy=yr, filed=filed))
        us_gaap["OperatingIncomeLoss"]["units"]["USD"].append(_fact(s, e, op, fy=yr, filed=filed))
        us_gaap["IncomeTaxExpenseBenefit"]["units"]["USD"].append(_fact(s, e, tax, fy=yr, filed=filed))
        us_gaap["NetIncomeLoss"]["units"]["USD"].append(_fact(s, e, ni, fy=yr, filed=filed))
        us_gaap["Assets"]["units"]["USD"].append(_fact(None, e, 150e9, fy=yr, filed=filed))
        us_gaap["Liabilities"]["units"]["USD"].append(_fact(None, e, 90e9, fy=yr, filed=filed))
        us_gaap["StockholdersEquity"]["units"]["USD"].append(_fact(None, e, 60e9, fy=yr, filed=filed))
        us_gaap["CashAndCashEquivalentsAtCarryingValue"]["units"]["USD"].append(_fact(None, e, 20e9, fy=yr, filed=filed))
        us_gaap["AccountsReceivableNetCurrent"]["units"]["USD"].append(_fact(None, e, 12e9, fy=yr, filed=filed))
        us_gaap["LongTermDebtNoncurrent"]["units"]["USD"].append(_fact(None, e, 55e9, fy=yr, filed=filed))
        us_gaap["ContractWithCustomerLiabilityCurrent"]["units"]["USD"].append(_fact(None, e, 10e9, fy=yr, filed=filed))
        us_gaap["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"].append(_fact(s, e, ni * 1.15, fy=yr, filed=filed))
        us_gaap["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"].append(_fact(s, e, 3e9, fy=yr, filed=filed))
        us_gaap["PaymentsOfDividends"]["units"]["USD"].append(_fact(s, e, 4e9, fy=yr, filed=filed))
        us_gaap["PaymentsForRepurchaseOfCommonStock"]["units"]["USD"].append(_fact(s, e, 8e9, fy=yr, filed=filed))
        us_gaap["NetCashProvidedByUsedInInvestingActivities"]["units"]["USD"].append(_fact(s, e, -12e9 if yr == 2025 else -3e9, fy=yr, filed=filed))
        us_gaap["NetCashProvidedByUsedInFinancingActivities"]["units"]["USD"].append(_fact(s, e, -8e9, fy=yr, filed=filed))

    # FY2025: both acquisitions, debt issuance, and debt repayment present
    us_gaap["PaymentsToAcquireBusinessesNetOfCashAcquired"]["units"]["USD"].append(
        _fact("2025-01-01", "2025-12-31", 1250e6, fy=2025, filed="2026-02-15")
    )
    us_gaap["ProceedsFromIssuanceOfLongTermDebt"]["units"]["USD"].append(
        _fact("2025-01-01", "2025-12-31", 1500e6, fy=2025, filed="2026-02-15")
    )
    us_gaap["RepaymentsOfLongTermDebt"]["units"]["USD"].append(
        _fact("2025-01-01", "2025-12-31", 400e6, fy=2025, filed="2026-02-15")
    )
    # FY2024: only debt issuance present (single-sided net_debt_issued)
    us_gaap["ProceedsFromIssuanceOfLongTermDebt"]["units"]["USD"].append(
        _fact("2024-01-01", "2024-12-31", 600e6, fy=2024, filed="2025-02-15")
    )
    # FY2023: only debt repayment present (negative single-sided net_debt_issued)
    us_gaap["RepaymentsOfLongTermDebt"]["units"]["USD"].append(
        _fact("2023-01-01", "2023-12-31", 350e6, fy=2023, filed="2024-02-15")
    )

    companyfacts = {"entityName": "Moody's Test Corp.", "facts": {"us-gaap": us_gaap}}

    def fake_get(url: str, **kwargs: Any) -> str:
        if "company_tickers.json" in url:
            return json.dumps({"0": {"cik_str": 1059556, "ticker": "MCO", "title": "Moody's Corp."}})
        if "CIK0001059556.json" in url:
            return json.dumps(companyfacts)
        raise RuntimeError(f"Unexpected URL: {url}")

    monkeypatch.setattr(sec_xbrl_mod, "http_get", fake_get)

    quote_prov = _DummyProvider("quote_direct", "quote", {"price": 475.0, "total_shares": 1.724e8, "market_cap": 81.89e9})
    kline_prov = _DummyProvider(
        "sina_us_kline",
        "kline",
        {"bars": [{"date": "2026-02-20", "close": 475.0}, {"date": "2025-02-20", "close": 450.0}]},
    )
    engine = FallbackEngine(
        providers={"sec_xbrl": sec_provider, "quote_direct": quote_prov, "sina_us_kline": kline_prov},
        domain_chains={"financials": ["sec_xbrl"], "quote": ["quote_direct"], "kline": ["sina_us_kline"]},
    )

    _bundle, manifest, summary = build_bundle(
        "usMCO",
        target="all",
        period="FY2025",
        config=cfg,
        engine=engine,
        ir_store=IrMaterialsStore(cfg.ir_root),
        db_store=InvestDbStore(cfg.db_root),
        fallback_filings=False,
        auto_fetch_transcript=False,
        save_db=False,
    )
    supp = manifest.get("xbrl_supplemental") or {}
    fy25 = supp.get("FY2025") or {}
    assert fy25.get("unit") == "USD_mn"
    assert fy25.get("acquisitions_paid") == pytest.approx(1250.0, rel=1e-4)
    assert fy25.get("debt_issued") == pytest.approx(1500.0, rel=1e-4)
    assert fy25.get("debt_repaid") == pytest.approx(400.0, rel=1e-4)
    assert fy25.get("net_debt_issued") == pytest.approx(1100.0, rel=1e-4)

    fy24 = supp.get("FY2024") or {}
    assert fy24.get("debt_issued") == pytest.approx(600.0, rel=1e-4)
    assert fy24.get("net_debt_issued") == pytest.approx(600.0, rel=1e-4)

    fy23 = supp.get("FY2023") or {}
    assert fy23.get("debt_repaid") == pytest.approx(350.0, rel=1e-4)
    assert fy23.get("net_debt_issued") == pytest.approx(-350.0, rel=1e-4)
    assert summary["passed"] is True, summary["errors"]


def test_sec_xbrl_drops_partial_subsegment_cost_of_services_but_keeps_pure_service() -> None:
    import providers.sec_xbrl as sec_xbrl_mod

    # 1) Multi-segment software/hardware issuer (Oracle FY2014 pattern):
    #    Revenues=38.275B, SalesRevenueServicesNet=3.704B (9.7% of rev), CostOfServices=2.954B, no GrossProfit.
    #    CostOfServices MUST NOT be treated as consolidated CostOfRevenue (would fabricate 92.3% gross margin).
    orcl_facts = {
        "us-gaap": {
            "Revenues": {"units": {"USD": [_fact("2013-06-01", "2014-05-31", 38275e6, form="10-K", fy=2014, fp="FY", filed="2014-06-26")]}},
            "SalesRevenueServicesNet": {"units": {"USD": [_fact("2013-06-01", "2014-05-31", 3704e6, form="10-K", fy=2014, fp="FY", filed="2014-06-26")]}},
            "CostOfServices": {"units": {"USD": [_fact("2013-06-01", "2014-05-31", 2954e6, form="10-K", fy=2014, fp="FY", filed="2014-06-26")]}},
            "OperatingIncomeLoss": {"units": {"USD": [_fact("2013-06-01", "2014-05-31", 14759e6, form="10-K", fy=2014, fp="FY", filed="2014-06-26")]}},
        }
    }
    orcl_rows, _ = sec_xbrl_mod._extract_table(orcl_facts, sec_xbrl_mod.INCOME_SPECS, "usORCL", is_instant=False)
    assert len(orcl_rows) == 1
    assert orcl_rows[0]["Revenue"] == pytest.approx(38275e6)
    assert "CostOfRevenue" not in orcl_rows[0]

    # 2) Pure-service issuer (SalesRevenueServicesNet >= 85% of Revenues): CostOfServices MUST be preserved
    pure_svc_facts = {
        "us-gaap": {
            "Revenues": {"units": {"USD": [_fact("2013-09-01", "2014-08-31", 30000e6, form="10-K", fy=2014, fp="FY", filed="2014-10-24")]}},
            "SalesRevenueServicesNet": {"units": {"USD": [_fact("2013-09-01", "2014-08-31", 29500e6, form="10-K", fy=2014, fp="FY", filed="2014-10-24")]}},
            "CostOfServices": {"units": {"USD": [_fact("2013-09-01", "2014-08-31", 20400e6, form="10-K", fy=2014, fp="FY", filed="2014-10-24")]}},
            "OperatingIncomeLoss": {"units": {"USD": [_fact("2013-09-01", "2014-08-31", 4300e6, form="10-K", fy=2014, fp="FY", filed="2014-10-24")]}},
        }
    }
    svc_rows, _ = sec_xbrl_mod._extract_table(pure_svc_facts, sec_xbrl_mod.INCOME_SPECS, "usACN", is_instant=False)
    assert len(svc_rows) == 1
    assert svc_rows[0]["CostOfRevenue"] == pytest.approx(20400e6)


def test_sec_xbrl_fetch_accepts_preparsed_companyfacts_payload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _make_cfg(tmp_path)
    provider = SecXbrlProvider(config=cfg)
    payload = {
        "cik": 320193,
        "entityName": "TestCo",
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            _fact("2023-01-01", "2023-12-31", 100e9, form="10-K", fy=2023, fp="FY", filed="2024-02-01"),
                            _fact("2024-01-01", "2024-12-31", 120e9, form="10-K", fy=2024, fp="FY", filed="2025-02-01"),
                        ]
                    }
                },
            }
        },
    }

    def forbid_http(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("http_get should not be called when companyfacts_payload is supplied")

    monkeypatch.setattr(sec_xbrl_mod, "http_get", forbid_http)
    env = provider.fetch("financials", "usTEST", companyfacts_payload=payload, as_of="2024-06-01", years=5)
    inc = env.data["income"]
    assert len(inc) == 1
    assert inc[0]["_date"] == "2023-12-31"
    assert inc[0]["Revenue"] == pytest.approx(100e9)


def test_sec_xbrl_retroactively_aligns_stock_split_and_prevents_future_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """4:1 split filed in FY2020 10-K must restate FY2017-2019 DEI shares and FY2017 EPS/w_shares,
    while respecting as_of before the split filing (zero future leak).
    """
    from builders.field_mapper import map_financials_envelope

    cfg = _make_cfg(tmp_path)
    provider = SecXbrlProvider(config=cfg)

    facts_payload = {
        "cik": 320193,
        "entityName": "Apple Split Test Corp.",
        "facts": {
            "us-gaap": {
                "StockholdersEquityNoteStockSplitConversionRatio1": {
                    "units": {
                        "pure": [
                            {"end": "2020-08-28", "val": 4, "form": "10-K", "fy": 2020, "fp": "FY", "filed": "2020-10-30"},
                        ]
                    }
                },
                "Revenues": {
                    "units": {
                        "USD": [
                            _fact("2016-09-25", "2017-09-30", 229234e6, fy=2017, filed="2017-11-03"),
                            _fact("2017-10-01", "2018-09-29", 265595e6, fy=2018, filed="2018-11-05"),
                            _fact("2018-09-30", "2019-09-28", 260174e6, fy=2019, filed="2019-10-31"),
                            _fact("2019-09-29", "2020-09-26", 274515e6, fy=2020, filed="2020-10-30"),
                        ]
                    }
                },
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            _fact("2016-09-25", "2017-09-30", 48351e6, fy=2017, filed="2017-11-03"),
                            _fact("2017-10-01", "2018-09-29", 59531e6, fy=2018, filed="2018-11-05"),
                            _fact("2018-09-30", "2019-09-28", 55256e6, fy=2019, filed="2019-10-31"),
                            _fact("2019-09-29", "2020-09-26", 57411e6, fy=2020, filed="2020-10-30"),
                        ]
                    }
                },
                "WeightedAverageNumberOfSharesOutstandingBasic": {
                    "units": {
                        "shares": [
                            _fact("2016-09-25", "2017-09-30", 5217242000, fy=2017, filed="2017-11-03"),
                            _fact("2016-09-25", "2017-09-30", 5217242000, fy=2019, filed="2019-10-31"),
                            _fact("2017-10-01", "2018-09-29", 4955377000, fy=2018, filed="2018-11-05"),
                            _fact("2017-10-01", "2018-09-29", 4955377000, fy=2019, filed="2019-10-31"),
                            _fact("2017-10-01", "2018-09-29", 19821510000, fy=2020, filed="2020-10-30"),
                            _fact("2018-09-30", "2019-09-28", 4617834000, fy=2019, filed="2019-10-31"),
                            _fact("2018-09-30", "2019-09-28", 18471336000, fy=2020, filed="2020-10-30"),
                            _fact("2019-09-29", "2020-09-26", 17352119000, fy=2020, filed="2020-10-30"),
                        ]
                    }
                },
                "EarningsPerShareBasic": {
                    "units": {
                        "USD/shares": [
                            _fact("2016-09-25", "2017-09-30", 9.27, fy=2017, filed="2017-11-03"),
                            _fact("2017-10-01", "2018-09-29", 12.01, fy=2019, filed="2019-10-31"),
                            _fact("2017-10-01", "2018-09-29", 3.00, fy=2020, filed="2020-10-30"),
                            _fact("2018-09-30", "2019-09-28", 11.97, fy=2019, filed="2019-10-31"),
                            _fact("2018-09-30", "2019-09-28", 2.99, fy=2020, filed="2020-10-30"),
                            _fact("2019-09-29", "2020-09-26", 3.31, fy=2020, filed="2020-10-30"),
                        ]
                    }
                },
                "EarningsPerShareDiluted": {
                    "units": {
                        "USD/shares": [
                            _fact("2016-09-25", "2017-09-30", 9.21, fy=2017, filed="2017-11-03"),
                            _fact("2017-10-01", "2018-09-29", 11.91, fy=2019, filed="2019-10-31"),
                            _fact("2017-10-01", "2018-09-29", 2.98, fy=2020, filed="2020-10-30"),
                            _fact("2018-09-30", "2019-09-28", 11.89, fy=2019, filed="2019-10-31"),
                            _fact("2018-09-30", "2019-09-28", 2.97, fy=2020, filed="2020-10-30"),
                            _fact("2019-09-29", "2020-09-26", 3.28, fy=2020, filed="2020-10-30"),
                        ]
                    }
                },
                "Assets": {
                    "units": {
                        "USD": [
                            _fact(None, "2017-09-30", 375e9, fy=2017, filed="2017-11-03"),
                            _fact(None, "2018-09-29", 365e9, fy=2018, filed="2018-11-05"),
                            _fact(None, "2019-09-28", 338e9, fy=2019, filed="2019-10-31"),
                            _fact(None, "2020-09-26", 323e9, fy=2020, filed="2020-10-30"),
                        ]
                    }
                },
            },
            "dei": {
                "EntityCommonStockSharesOutstanding": {
                    "units": {
                        "shares": [
                            _fact(None, "2017-10-20", 5134312000, form="10-K", fy=2017, fp="FY", filed="2017-11-03"),
                            _fact(None, "2018-10-26", 4745398000, form="10-K", fy=2018, fp="FY", filed="2018-11-05"),
                            _fact(None, "2019-10-18", 4443265000, form="10-K", fy=2019, fp="FY", filed="2019-10-31"),
                            _fact(None, "2020-10-16", 17001802000, form="10-K", fy=2020, fp="FY", filed="2020-10-30"),
                        ]
                    }
                }
            },
        },
    }

    env = provider.fetch("financials", "usAAPL", companyfacts_payload=facts_payload, years=10)
    assert len(env.data.get("split_events") or []) == 1
    ev = env.data["split_events"][0]
    assert ev["ratio"] == pytest.approx(4.0)
    assert ev["effective_date"] == "2020-08-28"
    assert ev["first_post_split_filed"] == "2020-10-30"

    fields, _, _ = map_financials_envelope(env, market="us", fiscal_year_end="09-26", fiscal_calendar="52_53_week")
    assert fields["total_shares"]["values"]["FY2017"]["value"] == pytest.approx(5134312000 * 4)
    assert fields["total_shares"]["values"]["FY2018"]["value"] == pytest.approx(4745398000 * 4)
    assert fields["total_shares"]["values"]["FY2019"]["value"] == pytest.approx(4443265000 * 4)
    assert fields["total_shares"]["values"]["FY2020"]["value"] == pytest.approx(17001802000)
    assert "4x" in (fields["total_shares"]["values"]["FY2017"].get("note") or "")
    assert fields["weighted_avg_shares"]["values"]["FY2017"]["value"] == pytest.approx(5217242000 * 4)
    assert fields["diluted_eps"]["values"]["FY2017"]["value"] == pytest.approx(9.21 / 4, rel=1e-4)
    assert fields["basic_eps"]["values"]["FY2017"]["value"] == pytest.approx(9.27 / 4, rel=1e-4)
    assert fields["diluted_eps"]["values"]["FY2018"]["value"] == pytest.approx(2.98)

    # Point-in-time as_of before split filing -> zero future leak!
    env_pre = provider.fetch("financials", "usAAPL", companyfacts_payload=facts_payload, as_of="2020-06-01", years=10)
    assert not env_pre.data.get("split_events")
    fields_pre, _, _ = map_financials_envelope(env_pre, market="us", fiscal_year_end="09-26", fiscal_calendar="52_53_week")
    assert fields_pre["total_shares"]["values"]["FY2017"]["value"] == pytest.approx(5134312000)
    assert fields_pre["diluted_eps"]["values"]["FY2017"]["value"] == pytest.approx(9.21)


def test_sec_xbrl_ignores_unit_typo_0001x_and_no_split_tag_one() -> None:
    """YUMC-style 1000x unit typo where EPS stays unchanged and split tag == 1 must NOT trigger split adjustment."""
    facts = {
        "us-gaap": {
            "StockholdersEquityNoteStockSplitConversionRatio1": {
                "units": {"pure": [{"end": "2016-10-31", "val": 1, "form": "10-Q", "fy": 2019, "fp": "Q1", "filed": "2019-05-10"}]}
            },
            "WeightedAverageNumberOfSharesOutstandingBasic": {
                "units": {
                    "shares": [
                        _fact("2015-01-01", "2015-12-31", 363758219000.0, fy=2015, filed="2017-03-08"),
                        _fact("2015-01-01", "2015-12-31", 363758219.0, fy=2016, filed="2018-02-27"),
                        _fact("2016-01-01", "2016-12-31", 367744992000.0, fy=2016, filed="2017-03-08"),
                        _fact("2016-01-01", "2016-12-31", 367744992.0, fy=2017, filed="2018-02-27"),
                    ]
                }
            },
            "EarningsPerShareBasic": {
                "units": {
                    "USD/shares": [
                        _fact("2015-01-01", "2015-12-31", 0.89, fy=2015, filed="2017-03-08"),
                        _fact("2015-01-01", "2015-12-31", 0.89, fy=2016, filed="2018-02-27"),
                        _fact("2016-01-01", "2016-12-31", 1.36, fy=2016, filed="2017-03-08"),
                        _fact("2016-01-01", "2016-12-31", 1.36, fy=2017, filed="2018-02-27"),
                    ]
                }
            },
        }
    }
    assert sec_xbrl_mod._detect_split_events(facts) == []


def test_build_pe_ttm_series_adjusts_unadjusted_close_across_20x_split() -> None:
    """Unadjusted close dropping from 2400 -> 120 on a 20:1 split must keep PE(TTM) continuous."""
    from builders.market_series import build_pe_ttm_series

    close_series = {
        "freq": "daily",
        "adjust": "none",
        "unit": "USD_ps",
        "currency": "USD",
        "values": {
            "2022-06-03": 2400.0,
            "2022-06-06": 120.0,
        },
    }
    fields = {
        "parent_net_profit": {
            "unit": "USD_mn",
            "cumulative": True,
            "values": {"FY2021": {"value": 30000.0, "period_end": "2021-12-31"}},
        },
        "total_shares": {
            "unit": "shares",
            "cumulative": False,
            "values": {"FY2021": {"value": 10000000000.0, "period_end": "2021-12-31"}},  # post-split 20x
        },
    }
    disclosures = {"FY2021": "2022-02-04"}
    splits = [{"ratio": 20.0, "effective_date": "2022-05-27", "first_post_split_filed": "2023-02-03"}]
    pe = build_pe_ttm_series(
        close_series,
        fields,
        disclosures,
        currency="USD",
        quote_currency="USD",
        as_of="2022-06-10",
        split_events=splits,
    )
    assert pe["values"]["2022-06-03"] == pytest.approx(40.0, rel=1e-4)
    assert pe["values"]["2022-06-06"] == pytest.approx(40.0, rel=1e-4)


def test_transcript_blocks_cloudflare_403_and_yahoo_paywall_shells(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cloudflare 403 challenge and Yahoo paywall truncation shells must be rejected by
    inspect_transcript_quality, skipped by TranscriptProvider cache & fetcher, and marked
    valid=False by transcript_indexer (with prepared_remarks_line=None).
    """
    from builders.transcript_indexer import index_transcripts

    cfg = _make_cfg(tmp_path)
    store = IrMaterialsStore(cfg.ir_root)
    provider = TranscriptProvider(config=cfg, store=store)

    cf_403 = (
        "# usAAPL 2026Q4 transcript\n"
        "来源: stockanalysis.com (https://stockanalysis.com/stocks/aapl/transcripts/702819-q4-2026/)\n"
        "URL: https://stockanalysis.com/stocks/aapl/transcripts/702819-q4-2026/\n"
        "拉取日: 2026-12-28\n"
        "层级: L3（单源第三方转写，公告数字对账后升 L1.5）\n\n"
        "Title: Just a moment...\n\n"
        "Warning: Target URL returned error 403: Forbidden\n\n"
        "## Performing security verification\n\n"
        "This website uses a security service to protect against malicious bots.\n"
        "Verify you are human or check challenges.cloudflare.com.\n"
    )
    ok_cf, reason_cf = transcript_mod.inspect_transcript_quality(cf_403)
    assert not ok_cf
    assert reason_cf in ("anti_bot_challenge", "http_error_page")

    yahoo_paywall = (
        "# usAAPL 2026Q3 transcript\n"
        "来源: Yahoo Finance (https://finance.yahoo.com/quote/AAPL/earnings/AAPL-Q3-2026-earnings_call-658553.html)\n"
        "URL: https://finance.yahoo.com/quote/AAPL/earnings/AAPL-Q3-2026-earnings_call-658553.html\n"
        "拉取日: 2026-12-05\n"
        "层级: L3（单源第三方转写，公告数字对账后升 L1.5）\n\n"
        "Oops, something went wrong\n"
        + "\n".join(f"* [Link {i}](https://finance.yahoo.com/news/{i})" for i in range(60))
        + "\nGood afternoon, welcome to the Apple Q3 fiscal year 2026 earnings conference call.\n"
        "Premium\n"
        "## Upgrade to unlock our full archive of historical earnings transcripts and get so much more.\n"
        "[Already have a subscription? Sign in](https://login.yahoo.com/config/login)\n"
    )
    ok_pw, reason_pw = transcript_mod.inspect_transcript_quality(yahoo_paywall)
    assert not ok_pw
    assert reason_pw == "paywall_truncated"

    # Write both bad shells into local transcripts dir
    tdir = store.transcript_dir("usAAPL")
    tdir.mkdir(parents=True, exist_ok=True)
    (tdir / "2026Q4_transcript.md").write_text(cf_403, encoding="utf-8")
    (tdir / "2026Q3_transcript.md").write_text(yahoo_paywall, encoding="utf-8")

    # Indexer must flag both invalid and clear prepared_remarks_line
    idx = index_transcripts(store, "usAAPL")
    by_file = {Path(it["file"]).name: it for it in idx}
    assert by_file["2026Q4_transcript.md"]["valid"] is False
    assert by_file["2026Q4_transcript.md"]["prepared_remarks_line"] is None
    assert by_file["2026Q3_transcript.md"]["valid"] is False
    assert by_file["2026Q3_transcript.md"]["prepared_remarks_line"] is None

    # TranscriptProvider must NOT return the bad cached shell and must NOT persist a bad fetched page
    monkeypatch.setattr(provider, "_jina", lambda url, timeout=60.0: cf_403)
    env = provider.fetch("transcript", "usAAPL", period="2026Q4")
    assert env.data["kind"] == "none"


def test_transcript_promotes_valid_raw_file_over_corrupted_shell_without_flooding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """raw/702819-q4-2026.txt must be promoted into top-level 2026Q4_transcript.md when the
    top-level file is missing or corrupted (403 shell), matching FY2026 <-> 2026Q4 without
    dumping 2011 ancient transcripts to top level.
    """
    cfg = _make_cfg(tmp_path)
    store = IrMaterialsStore(cfg.ir_root)
    tdir = store.transcript_dir("usAAPL")
    raw_dir = tdir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    # Corrupted 403 shell at top level
    (tdir / "2026Q4_transcript.md").write_text(
        "# usAAPL 2026Q4 transcript\n来源: stockanalysis.com\nURL: https://example.com\n"
        "拉取日: 2026-12-28\n层级: L3\n\nTitle: Just a moment...\nWarning: Target URL returned error 403: Forbidden\n",
        encoding="utf-8",
    )
    # Valid raw transcript for Q4 2026 + ancient Q4 2011
    valid_body = (
        "Operator, may we have the first question, please?\n"
        "Operator\nOur first question is from Michael Ng of Goldman Sachs.\n"
        + ("John Ternus CEO, Apple: We delivered strong services and hardware growth this quarter. " * 30)
    )
    (raw_dir / "702819-q4-2026.txt").write_text(valid_body, encoding="utf-8")
    (raw_dir / "63345-q4-2011.txt").write_text(valid_body, encoding="utf-8")
    (raw_dir / "manifest.json").write_text(
        json.dumps(
            {
                "rows": [
                    {
                        "id": "702819",
                        "slug": "q4-2026",
                        "url": "https://stockanalysis.com/stocks/aapl/transcripts/702819-q4-2026/",
                        "source": "stockanalysis",
                        "checked": "2026-11-11",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    provider = TranscriptProvider(config=cfg, store=store)
    monkeypatch.setattr(provider, "_jina", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not hit network")))

    env = provider.fetch("transcript", "usAAPL", period="2026FY")
    assert env.data["kind"] == "file"
    promoted_path = Path(env.data["path"])
    assert promoted_path.name == "2026Q4_transcript.md"
    promoted_text = promoted_path.read_text(encoding="utf-8")
    assert "John Ternus" in promoted_text
    assert "Just a moment" not in promoted_text
    assert "https://stockanalysis.com/stocks/aapl/transcripts/702819-q4-2026/" in promoted_text
    assert "层级: L3" in promoted_text
    # Ancient 2011 raw transcript must NOT be dumped into top level
    assert not (tdir / "2011Q4_transcript.md").exists()

