"""Phase V2-3 offline tests: Filings-First L1 priority, sec_xbrl L1, HK currency guard,
L1.5 transcript indexing, reconciliation warnings, and multi-symbol concurrent build.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from builders._shared import load_standard_fields, load_validate_bundle
from builders.bundle_builder import (
    _fetch_financials_envelopes,
    build_bundle,
    build_bundles_many,
)
from builders.companion import build_manifest
from builders.field_mapper import map_financials_envelope
from builders.transcript_indexer import index_transcripts
from core.config import load_config
from core.engine import FallbackEngine
from core.protocol import Envelope
from data_pipeline import main as cli_main
from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore


class _StaticProvider:
    def __init__(self, name: str, responses: dict[tuple[str, str], Envelope]) -> None:
        self.name = name
        self._responses = responses
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        return (domain, symbol) in self._responses

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        self.calls.append((domain, symbol, dict(params)))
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
            bars.append({"date": d.isoformat(), "last": round(base_price + i * 0.25, 2)})
            i += 1
        d += timedelta(days=1)
    bars.reverse()
    return bars


# ---------------------------------------------------------------------------
# 1. sec_xbrl upgraded to L1 (anchor='section') & US short-circuit skipping westock
# ---------------------------------------------------------------------------


def test_sec_xbrl_maps_to_l1_section_anchor_and_passes_validate_bundle() -> None:
    env = Envelope(
        domain="financials",
        symbol="usAAPL",
        provider="sec_xbrl",
        as_of="2025-11-01",
        ccy="USD",
        data={
            "income": [
                {
                    "_date": "2025-09-27",
                    "filed": "2025-11-01",
                    "form": "10-K",
                    "fy": 2025,
                    "fp": "FY",
                    "Revenue": 400_000_000_000,
                    "CostOfRevenue": 210_000_000_000,
                    "GrossProfit": 190_000_000_000,
                    "SGA": 26_000_000_000,
                    "RAndD": 31_000_000_000,
                    "OperatingIncome": 133_000_000_000,
                    "NetIncome": 100_000_000_000,
                }
            ],
            "balance": [
                {
                    "_date": "2025-09-27",
                    "filed": "2025-11-01",
                    "form": "10-K",
                    "fy": 2025,
                    "fp": "FY",
                    "TotalAssets": 360_000_000_000,
                    "TotalShareholderEquity": 65_000_000_000,
                    "CommonSharesOutstanding": 15_000_000_000,
                }
            ],
            "cashflow": [
                {
                    "_date": "2025-09-27",
                    "filed": "2025-11-01",
                    "form": "10-K",
                    "fy": 2025,
                    "fp": "FY",
                    "NetOperateCashFlow": 115_000_000_000,
                    "CapEx": 10_000_000_000,
                }
            ],
        },
    )
    fields, disclosures, _ends = map_financials_envelope(
        env,
        market="us",
        currency="USD",
        fiscal_year_end="09-27",
        fiscal_calendar="52_53_week",
        as_of="2025-11-05",
    )

    rev_src = fields["total_revenue"]["values"]["FY2025"]["source"]
    assert rev_src["tier"] == "L1"
    assert rev_src["anchor"] == "section"
    assert rev_src["file"] == "sec_edgar/10-K/2025-11-01"
    assert rev_src["section"] == "SEC EDGAR XBRL 10-K (2025-11-01)"
    assert rev_src["quote"] == "SEC EDGAR XBRL 10-K filed 2025-11-01"
    assert rev_src["provider"] == "sec_xbrl"

    bundle = {
        "schema_version": "1.0",
        "meta": {
            "company": "Apple Inc.",
            "code": "AAPL",
            "market": "us",
            "currency": "USD",
            "quote_currency": "USD",
            "data_through": "FY2025",
            "period_end": "2025-09-27",
            "as_of": "2025-11-05",
            "fiscal_year_end": "09-27",
            "fiscal_calendar": "52_53_week",
            "disclosures": disclosures,
        },
        "fields": fields,
        "issues": [],
    }
    vb = load_validate_bundle()
    errs, warns, _gaps = vb.validate(bundle, load_standard_fields())
    assert errs == []
    assert warns == []


def test_us_financials_fetch_skips_westock_when_sec_xbrl_succeeds() -> None:
    sec_env = Envelope(
        domain="financials",
        symbol="usAAPL",
        provider="sec_xbrl",
        as_of="2025-11-01",
        ccy="USD",
        data={"income": [{"_date": "2025-09-27", "Revenue": 400e9}], "balance": [], "cashflow": []},
    )
    ws_env = Envelope(
        domain="financials",
        symbol="usAAPL",
        provider="westock",
        as_of="2025-11-01",
        ccy="USD",
        data={"income": [{"_date": "2025-09-27", "Revenue": 400e3}], "balance": [], "cashflow": []},
    )
    sec_prov = _StaticProvider("sec_xbrl", {("financials", "usAAPL"): sec_env})
    ws_prov = _StaticProvider("westock", {("financials", "usAAPL"): ws_env})
    eng = FallbackEngine(
        providers={"sec_xbrl": sec_prov, "westock": ws_prov},
        domain_chains={"financials": ["sec_xbrl", "westock"]},
        cache=None,
        archive=None,
    )

    envelopes, failures = _fetch_financials_envelopes(eng, "usAAPL", years=10)
    assert failures == []
    assert [p for p, _ in envelopes] == ["sec_xbrl"]
    assert len(sec_prov.calls) == 1
    assert len(ws_prov.calls) == 0  # westock was NOT called!


def test_us_financials_fetch_falls_back_to_westock_when_sec_xbrl_fails() -> None:
    class _FailingSec:
        name = "sec_xbrl"

        def supports(self, domain: str, symbol: str, **params: Any) -> bool:
            return domain == "financials"

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            raise RuntimeError("SEC rate limited")

    ws_env = Envelope(
        domain="financials",
        symbol="usAAPL",
        provider="westock",
        as_of="2025-11-01",
        ccy="USD",
        data={"income": [{"_date": "2025-09-27", "Revenue": 400e3}], "balance": [], "cashflow": []},
    )
    ws_prov = _StaticProvider("westock", {("financials", "usAAPL"): ws_env})
    eng = FallbackEngine(
        providers={"sec_xbrl": _FailingSec(), "westock": ws_prov},
        domain_chains={"financials": ["sec_xbrl", "westock"]},
        cache=None,
        archive=None,
    )

    envelopes, failures = _fetch_financials_envelopes(eng, "usAAPL", years=10)
    assert [p for p, _ in envelopes] == ["westock"]
    assert any("sec_xbrl" in f for f in failures)
    assert len(ws_prov.calls) == 1


# ---------------------------------------------------------------------------
# 2. CN Filings-First: L1 overrides L2 & >2% divergence -> reconciliation_warnings
# ---------------------------------------------------------------------------


def test_cn_l1_overrides_l2_and_records_reconciliation_warnings(tmp_path: Path) -> None:
    cfg = load_config(ir_root=tmp_path / "ir", db_root=tmp_path / "db", cache_dir=tmp_path / "cache")
    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)

    cdir = ir.company_dir("sh600519")
    cdir.mkdir(parents=True, exist_ok=True)
    # L1 filing has operating_revenue = 175,000 mn (vs L2 170,000 mn -> 2.94% diff -> warning!)
    # and operating_cost = 14,100 mn (vs L2 14,000 mn -> 0.71% diff -> no warning, still L1!)
    (cdir / "2025_an.txt").write_text(
        "合并利润表\n"
        "单位：元 币种：人民币\n"
        "营业总收入    176,000,000,000.00\n"
        "营业收入      175,000,000,000.00\n"
        "营业成本       14,100,000,000.00\n"
        "归属于母公司股东的净利润  86,000,000,000.00\n",
        encoding="utf-8",
    )

    bars = _make_daily_bars(date(2026, 1, 5), 65, 1500.0)
    as_of = bars[0]["date"]
    responses = {
        ("financials", "sh600519"): Envelope(
            domain="financials",
            symbol="sh600519",
            provider="westock",
            as_of=as_of,
            ccy="CNY",
            data={
                "income": [
                    {
                        "_date": "2025-12-31",
                        "InfoPublDate": "2026-03-30",
                        "TotalOperatingRevenue": 176_000e6,
                        "OperatingRevenue": 170_000e6,  # 2.94% off from L1 175,000
                        "OperatingCost": 14_000e6,      # 0.71% off from L1 14,100
                        "NPParentCompanyOwners": 86_000e6,
                        "NetProfit": 89_000e6,
                    },
                    {
                        "_date": "2024-12-31",
                        "InfoPublDate": "2025-03-30",
                        "TotalOperatingRevenue": 150_000e6,
                        "OperatingRevenue": 148_000e6,
                        "OperatingCost": 12_000e6,
                        "NPParentCompanyOwners": 75_000e6,
                        "NetProfit": 78_000e6,
                    },
                ],
                "balance": [
                    {
                        "_date": "2025-12-31",
                        "TotalAssets": 300_000e6,
                        "TotalShareholderEquity": 240_000e6,
                        "SEWithoutMI": 230_000e6,
                        "ShareCapital": 1_256.2,
                    }
                ],
                "cashflow": [
                    {
                        "_date": "2025-12-31",
                        "NetOperateCashFlow": 92_000e6,
                    }
                ],
            },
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
    }
    prov = _StaticProvider("westock", responses)
    eng = FallbackEngine(
        providers={"westock": prov},
        domain_chains={"financials": ["westock"], "quote": ["westock"], "kline": ["westock"]},
        cache=None,
        archive=db,
    )

    bundle, manifest, summary = build_bundle(
        "sh600519",
        target="teardown",
        engine=eng,
        config=cfg,
        ir_store=ir,
        db_store=db,
    )

    # L1 overwrote L2 for both operating_revenue and operating_cost
    rev_cell = bundle["fields"]["operating_revenue"]["values"]["FY2025"]
    assert rev_cell["value"] == pytest.approx(175000.0)
    assert rev_cell["source"]["tier"] == "L1"

    cost_cell = bundle["fields"]["operating_cost"]["values"]["FY2025"]
    assert cost_cell["value"] == pytest.approx(14100.0)
    assert cost_cell["source"]["tier"] == "L1"

    # Only >2% diff (operating_revenue) enters reconciliation_warnings
    recon = manifest["reconciliation_warnings"]
    assert len(recon) == 1
    assert recon[0]["field"] == "operating_revenue"
    assert recon[0]["period"] == "FY2025"
    assert recon[0]["l1_value"] == pytest.approx(175000.0)
    assert recon[0]["l2_value"] == pytest.approx(170000.0)
    assert recon[0]["rel_diff_pct"] > 2.0
    assert summary["error_count"] == 0


# ---------------------------------------------------------------------------
# 3. HK currency anti-pollution red line (CNY L1 drops HKD westock, triggers fxHKDCNY)
# ---------------------------------------------------------------------------


def test_hk_l1_cny_blocks_hkd_westock_pollution_and_converts_pe_ttm(tmp_path: Path) -> None:
    cfg = load_config(ir_root=tmp_path / "ir_hk", db_root=tmp_path / "db_hk", cache_dir=tmp_path / "cache_hk")
    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)

    cdir = ir.company_dir("hk00700")
    cdir.mkdir(parents=True, exist_ok=True)
    for yr, rev_cny, np_cny in ((2024, 660_000, 194_000), (2025, 720_000, 215_000)):
        (cdir / f"00700_{yr}_an.txt").write_text(
            "綜合收益表\n"
            "單位：人民幣百萬元\n"
            f"收入                {rev_cny:,}\n"
            f"收入成本            (300,000)\n"
            f"毛利                {rev_cny - 300_000:,}\n"
            f"經營盈利            240,000\n"
            f"除稅前盈利          255,000\n"
            f"所得稅開支          (35,000)\n"
            f"年度盈利            {np_cny + 5_000:,}\n"
            f"本公司權益持有人應佔盈利    {np_cny:,}\n"
            "綜合財務狀況表\n"
            "單位：人民幣百萬元\n"
            "資產總額            1,800,000\n"
            "權益總額            1,000,000\n"
            "本公司權益持有人應佔權益    950,000\n"
            f"於二零二五年十二月三十一日，已發行股份總數為 9,120,000,000股。\n"
            "綜合現金流量表\n"
            "單位：人民幣百萬元\n"
            "經營活動所得現金流量淨額    260,000\n"
            "購置物業、設備及器材        (50,000)\n"
            "購置無形資產                (10,000)\n",
            encoding="utf-8",
        )

    bars = _make_daily_bars(date(2026, 1, 5), 65, 420.0)
    as_of = bars[0]["date"]
    responses = {
        # westock returns HKD numbers (polluted currency!) plus an extra HKD-only field (RAndD)
        ("financials", "hk00700"): Envelope(
            domain="financials",
            symbol="hk00700",
            provider="westock",
            as_of=as_of,
            ccy="HKD",
            data={
                "income": [
                    {
                        "_date": "2025-12-31",
                        "InfoPublDate": "2026-03-20",
                        "OperatingIncome": 840_000e6,        # HKD! Must NOT leak into CNY bundle
                        "ProfitToShareholders": 250_000e6,   # HKD!
                        "RAndD": 80_000e6,                   # HKD-only field! Must be dropped!
                    },
                    {
                        "_date": "2024-12-31",
                        "InfoPublDate": "2025-03-20",
                        "OperatingIncome": 770_000e6,
                        "ProfitToShareholders": 226_000e6,
                        "RAndD": 72_000e6,
                    },
                ],
                "balance": [
                    {
                        "_date": "2025-12-31",
                        "TotalAssets": 2_100_000e6,          # HKD!
                    }
                ],
                "cashflow": [
                    {
                        "_date": "2025-12-31",
                        "CFO": 300_000e6,                    # HKD!
                    }
                ],
            },
        ),
        ("quote", "hk00700"): Envelope(
            domain="quote",
            symbol="hk00700",
            provider="westock",
            as_of=as_of,
            ccy="HKD",
            data={"price": 450.0, "total_shares": 9_120_000_000, "name": "腾讯控股"},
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
            data={"rate": 0.90, "pair": "HKDCNY"},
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
        },
        cache=None,
        archive=db,
    )

    bundle, manifest, summary = build_bundle(
        "hk00700",
        target="3r",
        engine=eng,
        config=cfg,
        ir_store=ir,
        db_store=db,
    )

    # Meta currency auto-detected as CNY, quote_currency stays HKD
    assert bundle["meta"]["currency"] == "CNY"
    assert bundle["meta"]["quote_currency"] == "HKD"

    # Zero HKD westock pollution: RAndD (HKD-only) must NOT exist in fields!
    assert "rd_expense" not in bundle["fields"]

    # Revenue and profit must be L1 CNY values, never HKD westock values
    assert bundle["fields"]["total_revenue"]["unit"] == "CNY_mn"
    assert bundle["fields"]["total_revenue"]["values"]["FY2025"]["value"] == pytest.approx(720000.0)
    assert bundle["fields"]["total_revenue"]["values"]["FY2025"]["source"]["tier"] == "L1"
    assert bundle["fields"]["parent_net_profit"]["values"]["FY2025"]["value"] == pytest.approx(215000.0)
    # Identity-derived total_liabilities = 1,800,000 - 1,000,000 = 800,000 CNY_mn
    assert bundle["fields"]["total_liabilities"]["values"]["FY2025"]["value"] == pytest.approx(800000.0)
    assert bundle["fields"]["total_liabilities"]["unit"] == "CNY_mn"

    # pe_ttm uses fxHKDCNY=0.90 and carries explanatory note
    pe = bundle["market_series"]["pe_ttm"]
    assert pe["values"]
    assert "0.9000" in pe["note"]
    assert "HKD" in pe["note"] and "CNY" in pe["note"]

    # Zero reconciliation warnings (cross-currency L2 was dropped, not compared)
    assert manifest["reconciliation_warnings"] == []
    assert any("港股币种保护" in n for n in manifest["fallback_notes"])
    assert summary["error_count"] == 0


# ---------------------------------------------------------------------------
# 4. L1.5 Transcript indexer & manifest integration + auto_fetch_transcript
# ---------------------------------------------------------------------------


def test_transcript_indexer_detects_en_and_cn_sections(tmp_path: Path) -> None:
    ir = IrMaterialsStore(tmp_path / "ir")
    tdir = ir.transcript_dir("usAAPL")
    tdir.mkdir(parents=True, exist_ok=True)

    (tdir / "2025Q4_transcript.md").write_text(
        "# usAAPL 2025Q4 transcript\n"
        "来源: stockanalysis.com (https://stockanalysis.com/quote/aapl/transcripts/q4-2025/)\n"
        "拉取: 2025-11-02\n"
        "\n"
        "## Prepared Remarks\n"
        "Tim Cook: Good afternoon everyone...\n"
        "Revenue grew 8% year over year.\n"
        "\n"
        "## Question-and-Answer Session\n"
        "Analyst 1: Could you comment on gross margins?\n",
        encoding="utf-8",
    )
    (tdir / "2025Q3_cn_notes.txt").write_text(
        "苹果 2025年第三季度业绩说明会纪要\n"
        "来源：巨潮资讯网投关公告\n"
        "\n"
        "一、管理层发言\n"
        "本季度服务收入再创新高。\n"
        "\n"
        "二、问答环节\n"
        "问：毛利率展望如何？\n",
        encoding="utf-8",
    )

    idx = index_transcripts(ir, "usAAPL")
    assert len(idx) == 2

    by_name = {Path(item["file"]).name: item for item in idx}
    en = by_name["2025Q4_transcript.md"]
    assert en["period"] == "FY2025Q4"
    assert en["source"].startswith("stockanalysis.com")
    assert en["line_count"] == 10
    assert en["prepared_remarks_line"] == 5
    assert en["qa_start_line"] == 9

    cn = by_name["2025Q3_cn_notes.txt"]
    assert cn["period"] == "FY2025Q3"
    assert cn["source"] == "巨潮资讯网投关公告"
    assert cn["line_count"] == 8
    assert cn["prepared_remarks_line"] == 4
    assert cn["qa_start_line"] == 7

    manifest = build_manifest("usAAPL", "FY2025Q4", ir_store=ir)
    assert len(manifest["transcript_index"]) == 2
    assert manifest["reconciliation_warnings"] == []


def test_build_bundle_auto_fetch_transcript_triggers_when_missing(tmp_path: Path) -> None:
    cfg = load_config(ir_root=tmp_path / "ir", db_root=tmp_path / "db", cache_dir=tmp_path / "cache")
    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)

    transcript_calls: list[dict[str, Any]] = []

    class _TranscriptMock:
        name = "transcript"

        def supports(self, domain: str, symbol: str, **params: Any) -> bool:
            return domain == "transcript"

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            transcript_calls.append({"symbol": symbol, **params})
            tdir = ir.transcript_dir(symbol)
            tdir.mkdir(parents=True, exist_ok=True)
            out = tdir / "2025FY_transcript.md"
            out.write_text(
                "# sh600519 2025FY transcript\n"
                "来源: 巨潮投关公告\n"
                "\n"
                "一、业绩介绍\n"
                "全年稳健增长。\n"
                "\n"
                "二、交流环节\n"
                "问：分红规划？\n",
                encoding="utf-8",
            )
            return Envelope(
                domain="transcript",
                symbol=symbol,
                provider="transcript",
                data={"kind": "file", "path": str(out), "period": "FY2025"},
                ccy="CNY",
            )

    fin_env = Envelope(
        domain="financials",
        symbol="sh600519",
        provider="westock",
        as_of="2026-04-01",
        ccy="CNY",
        data={
            "income": [{"_date": "2025-12-31", "InfoPublDate": "2026-03-30", "OperatingRevenue": 170_000e6, "NPParentCompanyOwners": 86_000e6}],
            "balance": [{"_date": "2025-12-31", "TotalAssets": 300_000e6}],
            "cashflow": [{"_date": "2025-12-31", "NetOperateCashFlow": 92_000e6}],
        },
    )
    ws = _StaticProvider("westock", {("financials", "sh600519"): fin_env})
    eng = FallbackEngine(
        providers={"westock": ws, "transcript": _TranscriptMock()},
        domain_chains={"financials": ["westock"], "transcript": ["transcript"]},
        cache=None,
        archive=db,
    )

    # Default auto_fetch_transcript=False -> must NOT call transcript provider
    _, manifest_off, _ = build_bundle(
        "sh600519", target="teardown", engine=eng, config=cfg, ir_store=ir, db_store=db, fallback_filings=False
    )
    assert transcript_calls == []
    assert manifest_off["transcript_index"] == []

    # auto_fetch_transcript=True -> calls transcript provider and indexes the saved file
    _, manifest_on, _ = build_bundle(
        "sh600519",
        target="teardown",
        engine=eng,
        config=cfg,
        ir_store=ir,
        db_store=db,
        fallback_filings=False,
        auto_fetch_transcript=True,
    )
    assert len(transcript_calls) == 1
    assert transcript_calls[0]["period"] == "FY2025"
    assert len(manifest_on["transcript_index"]) == 1
    assert manifest_on["transcript_index"][0]["qa_start_line"] == 7


# ---------------------------------------------------------------------------
# 5. Concurrent build_bundles_many & CLI --symbols --no-auto-fetch
# ---------------------------------------------------------------------------


def test_build_bundles_many_and_cli_symbols_concurrent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg = load_config(ir_root=tmp_path / "ir", db_root=tmp_path / "db", cache_dir=tmp_path / "cache")
    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)

    lock = threading.Lock()
    state = {"active": 0, "peak": 0}

    class _SlowFinProvider:
        name = "westock"

        def supports(self, domain: str, symbol: str, **params: Any) -> bool:
            return domain == "financials" and symbol in ("sh600519", "sz000333")

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            with lock:
                state["active"] += 1
                state["peak"] = max(state["peak"], state["active"])
            try:
                time.sleep(0.05)
                return Envelope(
                    domain="financials",
                    symbol=symbol,
                    provider="westock",
                    as_of="2026-04-01",
                    ccy="CNY",
                    data={
                        "income": [
                            {
                                "_date": "2025-12-31",
                                "InfoPublDate": "2026-03-30",
                                "TotalOperatingRevenue": 100_000e6,
                                "OperatingRevenue": 100_000e6,
                                "NPParentCompanyOwners": 20_000e6,
                            }
                        ],
                        "balance": [{"_date": "2025-12-31", "TotalAssets": 200_000e6}],
                        "cashflow": [{"_date": "2025-12-31", "NetOperateCashFlow": 25_000e6}],
                    },
                )
            finally:
                with lock:
                    state["active"] -= 1

    eng = FallbackEngine(
        providers={"westock": _SlowFinProvider()},
        domain_chains={"financials": ["westock"]},
        cache=None,
        archive=db,
    )

    # Test build_bundles_many concurrency + partial failure isolation
    batch = build_bundles_many(
        ["600519", "000333", "sh600000"],
        max_workers=3,
        target="teardown",
        engine=eng,
        config=cfg,
        ir_store=ir,
        db_store=db,
        fallback_filings=False,
    )
    assert set(batch.keys()) == {"sh600519", "sz000333", "sh600000"}
    assert batch["sh600519"]["ok"] is True
    assert batch["sz000333"]["ok"] is True
    assert batch["sh600000"]["ok"] is False
    assert state["peak"] >= 2

    # Test CLI --symbols --no-auto-fetch --no-auto-transcript --out <dir>
    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: eng)
    out_dir = tmp_path / "batch_out"
    rc = cli_main(
        [
            "build",
            "--symbols",
            "sh600519,sz000333",
            "--target",
            "teardown",
            "--no-auto-fetch",
            "--no-auto-transcript",
            "--no-fallback-filings",
            "--workers",
            "2",
            "--ir-root",
            str(cfg.ir_root),
            "--db-root",
            str(cfg.db_root),
            "--cache-dir",
            str(cfg.cache_dir),
            "--out",
            str(out_dir),
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["symbols"] == ["sh600519", "sz000333"]
    assert (out_dir / "sh600519_bundle.json").is_file()
    assert (out_dir / "sh600519_manifest.json").is_file()
    assert (out_dir / "sz000333_bundle.json").is_file()
    assert (out_dir / "sz000333_manifest.json").is_file()


def test_bundle_builder_zero_l2_reconcile_kline_note_dedup_leap_fye_and_hk_no_fallback(
    tmp_path: Path,
) -> None:
    from builders.bundle_builder import _apply_l1_filings_first, _fetch_kline_incremental
    from core.cache import DiskCache

    # 1) l2_val == 0 且 l1_val != 0 必须入 reconciliation_warnings
    fields = {
        "operating_revenue": {
            "unit": "CNY_mn",
            "cumulative": True,
            "values": {
                "FY2025": {"value": 0.0, "source": {"tier": "L2", "provider": "westock"}},
            },
        }
    }
    patch = {
        "fields": {
            "operating_revenue": {
                "unit": "CNY_mn",
                "cumulative": True,
                "values": {
                    "FY2025": {"value": 100.0, "source": {"tier": "L1", "file": "2025_an.txt", "line": 10, "quote": "营收 100"}},
                },
            }
        }
    }
    warnings = _apply_l1_filings_first(fields, patch, market="cn", l2_dropped=False)
    assert len(warnings) == 1
    assert warnings[0]["l2_value"] == 0.0 and warnings[0]["l1_value"] == 100.0

    # 2) _fetch_kline_incremental 连续多日续拉只保留 1 条最新「增量续拉(」说明
    today = ["2026-12-04"]
    cache = DiskCache(tmp_path / "kcache", today_fn=lambda: today[0])
    base_d = date(2026, 12, 4)
    old_bars = [{"date": (base_d - timedelta(days=i)).isoformat(), "last": 100.0} for i in range(220)]
    cache.save(
        "kline",
        "sh600519",
        Envelope(
            domain="kline",
            symbol="sh600519",
            provider="mock_k",
            data={"bars": old_bars},
            as_of="2026-12-04",
            ccy="CNY",
            notes=["增量续拉(2026-12-01→2026-12-04)"],
        ).to_dict(),
        fq="none",
        limit=260,
        provider="mock_k",
    )
    today[0] = "2026-12-05"
    k_prov = _StaticProvider(
        "mock_k",
        {
            ("kline", "sh600519"): Envelope(
                domain="kline",
                symbol="sh600519",
                provider="mock_k",
                data={"bars": [{"date": "2026-12-05", "last": 101.0}]},
                as_of="2026-12-05",
                ccy="CNY",
            )
        },
    )
    k_eng = FallbackEngine({"mock_k": k_prov}, {"kline": ["mock_k"]}, cache=cache, sleep_fn=lambda _: None)
    merged = _fetch_kline_incremental(k_eng, "sh600519", limit=260)
    assert merged is not None
    inc_notes = [n for n in merged.notes if n.startswith("增量续拉(")]
    assert len(inc_notes) == 1 and "2026-12-05" in inc_notes[0]

    # 3) 闰日 fiscal_year_end="02-29" 不误判成 52_53_week；HK --currency CNY 且 fallback_filings=False 仍拦跨币种 L2
    cfg = load_config(ir_root=tmp_path / "ir", db_root=tmp_path / "db", cache_dir=tmp_path / "cache")
    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)
    bars = _make_daily_bars(date(2026, 1, 5), 65, 100.0)
    as_of = bars[0]["date"]
    leap_prov = _StaticProvider(
        "sec_xbrl",
        {
            ("financials", "usLEAP"): Envelope(
                domain="financials",
                symbol="usLEAP",
                provider="sec_xbrl",
                as_of=as_of,
                ccy="USD",
                data={
                    "income": [
                        {
                            "_date": "2024-02-29",
                            "filed": "2024-04-30",
                            "form": "10-K",
                            "fy": 2024,
                            "fp": "FY",
                            "Revenue": 100e6,
                            "NetIncome": 10e6,
                        },
                        {
                            "_date": "2023-02-28",
                            "filed": "2023-04-30",
                            "form": "10-K",
                            "fy": 2023,
                            "fp": "FY",
                            "Revenue": 90e6,
                            "NetIncome": 9e6,
                        },
                    ],
                    "balance": [
                        {
                            "_date": "2024-02-29",
                            "filed": "2024-04-30",
                            "form": "10-K",
                            "fy": 2024,
                            "fp": "FY",
                            "TotalAssets": 200e6,
                            "TotalShareholderEquity": 100e6,
                        }
                    ],
                    "cashflow": [
                        {
                            "_date": "2024-02-29",
                            "filed": "2024-04-30",
                            "form": "10-K",
                            "fy": 2024,
                            "fp": "FY",
                            "NetOperateCashFlow": 12e6,
                            "CapEx": 3e6,
                        }
                    ],
                },
            ),
            ("quote", "usLEAP"): Envelope(domain="quote", symbol="usLEAP", provider="sec_xbrl", as_of=as_of, ccy="USD", data={"price": 50.0, "total_shares": 100e6}),
            ("kline", "usLEAP"): Envelope(domain="kline", symbol="usLEAP", provider="sec_xbrl", as_of=as_of, ccy="USD", data={"bars": bars}),
        },
    )
    leap_eng = FallbackEngine({"sec_xbrl": leap_prov}, {"financials": ["sec_xbrl"], "quote": ["sec_xbrl"], "kline": ["sec_xbrl"]}, cache=None)
    leap_b, _, _ = build_bundle(
        "usLEAP",
        target="3r",
        fiscal_year_end="02-29",
        engine=leap_eng,
        config=cfg,
        ir_store=ir,
        db_store=db,
        fallback_filings=False,
    )
    assert leap_b["meta"].get("fiscal_calendar") != "52_53_week"

    hk_prov = _StaticProvider(
        "westock",
        {
            ("financials", "hk00700"): Envelope(
                domain="financials",
                symbol="hk00700",
                provider="westock",
                as_of=as_of,
                ccy="HKD",
                data={
                    "income": [{"_date": "2025-12-31", "InfoPublDate": "2026-03-20", "OperatingIncome": 840_000e6, "ProfitToShareholders": 250_000e6}],
                    "balance": [{"_date": "2025-12-31", "TotalAssets": 2_100_000e6}],
                    "cashflow": [{"_date": "2025-12-31", "CFO": 300_000e6}],
                },
            ),
            ("quote", "hk00700"): Envelope(domain="quote", symbol="hk00700", provider="westock", as_of=as_of, ccy="HKD", data={"price": 450.0, "total_shares": 9_120_000_000}),
            ("kline", "hk00700"): Envelope(domain="kline", symbol="hk00700", provider="westock", as_of=as_of, ccy="HKD", data={"bars": bars}),
            ("fx", "fxHKDCNY"): Envelope(domain="fx", symbol="fxHKDCNY", provider="westock", as_of=as_of, ccy="CNY", data={"rate": 0.90}),
        },
    )
    hk_eng = FallbackEngine({"westock": hk_prov}, {"financials": ["westock"], "quote": ["westock"], "kline": ["westock"], "fx": ["westock"]}, cache=None)
    with pytest.raises(RuntimeError, match="no mappable fields"):
        build_bundle("hk00700", target="3r", currency="CNY", engine=hk_eng, config=cfg, ir_store=ir, db_store=db, fallback_filings=False)

