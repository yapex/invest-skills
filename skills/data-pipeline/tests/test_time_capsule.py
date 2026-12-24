"""Tests for SEC XBRL historical gap fixes and 3-market time-capsule builder (no network)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from core.protocol import Envelope  # noqa: E402
from providers import sec_xbrl  # noqa: E402


def _make_xbrl_facts() -> dict:
    return {
        "us-gaap": {
            "SalesRevenueNet": {
                "units": {
                    "USD": [
                        {
                            "start": "2014-09-28",
                            "end": "2015-09-26",
                            "val": 233715_000_000,
                            "fy": 2015,
                            "fp": "FY",
                            "form": "10-K",
                            "filed": "2015-10-28",
                        },
                        {
                            "start": "2014-09-28",
                            "end": "2015-09-26",
                            "val": 999999_000_000,
                            "fy": 2017,
                            "fp": "FY",
                            "form": "10-K",
                            "filed": "2018-11-05",
                        },
                        {
                            "start": "2015-09-27",
                            "end": "2016-09-24",
                            "val": 215639_000_000,
                            "fy": 2016,
                            "fp": "FY",
                            "form": "10-K",
                            "filed": "2016-10-26",
                        },
                        {
                            "start": "2016-09-25",
                            "end": "2017-09-30",
                            "val": 229234_000_000,
                            "fy": 2017,
                            "fp": "FY",
                            "form": "10-K",
                            "filed": "2017-11-03",
                        },
                    ]
                }
            },
            "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations": {
                "units": {
                    "USD": [
                        {
                            "start": "2015-09-27",
                            "end": "2016-09-24",
                            "val": -45977_000_000,
                            "fy": 2016,
                            "fp": "FY",
                            "form": "10-K",
                            "filed": "2016-10-26",
                        }
                    ]
                }
            },
            "NetCashProvidedByUsedInFinancingActivitiesContinuingOperations": {
                "units": {
                    "USD": [
                        {
                            "start": "2015-09-27",
                            "end": "2016-09-24",
                            "val": -20483_000_000,
                            "fy": 2016,
                            "fp": "FY",
                            "form": "10-K",
                            "filed": "2016-10-26",
                        }
                    ]
                }
            },
            "LongTermDebtCurrent": {
                "units": {
                    "USD": [
                        {"end": "2016-09-24", "val": 3500_000_000, "fy": 2016, "fp": "FY", "form": "10-K", "filed": "2016-10-26"}
                    ]
                }
            },
            "CommercialPaper": {
                "units": {
                    "USD": [
                        {"end": "2016-09-24", "val": 8105_000_000, "fy": 2016, "fp": "FY", "form": "10-K", "filed": "2016-10-26"}
                    ]
                }
            },
            "LongTermDebtNoncurrent": {
                "units": {
                    "USD": [
                        {"end": "2016-09-24", "val": 75427_000_000, "fy": 2016, "fp": "FY", "form": "10-K", "filed": "2016-10-26"}
                    ]
                }
            },
            "MarketableSecuritiesNoncurrent": {
                "units": {
                    "USD": [
                        {"end": "2016-09-24", "val": 170430_000_000, "fy": 2016, "fp": "FY", "form": "10-K", "filed": "2016-10-26"}
                    ]
                }
            },
            "DebtCurrent": {
                "units": {
                    "USD": [
                        # Separate period where DebtCurrent already includes CP -> must NOT double count
                        {"end": "2015-09-26", "val": 10999_000_000, "fy": 2015, "fp": "FY", "form": "10-K", "filed": "2015-10-28"}
                    ]
                }
            },
            "LongTermDebt": {
                "units": {
                    "USD": [
                        {"end": "2015-09-26", "val": 53329_000_000, "fy": 2015, "fp": "FY", "form": "10-K", "filed": "2015-10-28"}
                    ]
                }
            },
        }
    }


def test_sec_xbrl_continuing_ops_cashflows_and_commercial_paper() -> None:
    facts = _make_xbrl_facts()
    # Add CP on 2015-09-26 too, verifying DebtCurrent does NOT double-count it
    facts["us-gaap"]["CommercialPaper"]["units"]["USD"].append(
        {"end": "2015-09-26", "val": 8499_000_000, "fy": 2015, "fp": "FY", "form": "10-K", "filed": "2015-10-28"}
    )
    cf_rows, _ = sec_xbrl._extract_table(facts, sec_xbrl.CASHFLOW_SPECS, "usAAPL", is_instant=False)
    assert len(cf_rows) == 1
    assert cf_rows[0]["NetInvestCashFlow"] == pytest.approx(-45977_000_000.0)
    assert cf_rows[0]["NetFinanceCashFlow"] == pytest.approx(-20483_000_000.0)

    bs_rows, _ = sec_xbrl._extract_table(facts, sec_xbrl.BALANCE_SPECS, "usAAPL", is_instant=True)
    by_date = {r["_date"]: r for r in bs_rows}
    r16 = by_date["2016-09-24"]
    assert r16["CommercialPaper"] == pytest.approx(8105_000_000.0)
    assert r16["LongTermMarketableSecurities"] == pytest.approx(170430_000_000.0)
    # 2016: LongTermDebtCurrent (3500) + CommercialPaper (8105) + LongTermDebtNoncurrent (75427) = 87032
    assert r16["ShortTermDebt"] == pytest.approx(11605_000_000.0)
    assert r16["TotalDebt"] == pytest.approx(87032_000_000.0)
    # 2015: DebtCurrent (10999) already covers CP -> must NOT add 8499 again!
    r15 = by_date["2015-09-26"]
    assert r15["TotalDebt"] == pytest.approx(64328_000_000.0)


def test_filter_companyfacts_as_of_strips_future_filings_and_restatements() -> None:
    facts = _make_xbrl_facts()
    filtered = sec_xbrl.filter_companyfacts_as_of(facts, "2016-11-01")
    rev_items = filtered["us-gaap"]["SalesRevenueNet"]["units"]["USD"]
    assert len(rev_items) == 2
    assert all(it["filed"] <= "2016-11-01" and it["end"] <= "2016-11-01" for it in rev_items)
    fy15 = [it for it in rev_items if it["end"] == "2015-09-26"]
    assert len(fy15) == 1
    assert fy15[0]["val"] == 233715_000_000


def test_cn_hk_capsule_prunes_future_periods_and_kline_strictly(tmp_path: Path) -> None:
    import build_time_capsule as btc

    income_rows = []
    balance_rows = []
    cf_rows = []
    for yr in range(2012, 2021):
        d = f"{yr}-12-31"
        income_rows.append(
            {
                "_date": d,
                "date": d,
                "ReportType": "年报",
                "TotalRevenue": 1000.0 + yr,
                "NetProfit": 100.0 + yr,
                "ParentNetProfit": 100.0 + yr,
                "OperateProfit": 130.0 + yr,
            }
        )
        balance_rows.append(
            {
                "_date": d,
                "date": d,
                "ReportType": "年报",
                "TotalAssets": 2000.0,
                "TotalShareholderEquity": 1000.0,
                "ParentEquity": 1000.0,
                "CashEquivalents": 500.0,
            }
        )
        cf_rows.append(
            {
                "_date": d,
                "date": d,
                "ReportType": "年报",
                "NetOperateCashFlow": 120.0,
                "CapEx": 20.0,
            }
        )
    # Also inject a 2017 Q1 report ending 2017-03-31 (stat deadline 2017-04-30 -> visible on 2017-05-01)
    # and a 2017 Q2 report ending 2017-06-30 (must be pruned!)
    income_rows.append({"_date": "2017-06-30", "date": "2017-06-30", "ReportType": "中报", "TotalRevenue": 9999.0, "ParentNetProfit": 999.0})

    fin_env = Envelope(
        domain="financials",
        symbol="sh600660",
        provider="westock",
        data={"income": income_rows, "balance": balance_rows, "cashflow": cf_rows},
        as_of="2020-12-31",
        ccy="CNY",
    )
    bars = [
        {"date": "2016-12-30", "open": 18.0, "last": 18.5, "high": 18.6, "low": 17.9, "volume": 1000.0},
        {"date": "2017-04-28", "open": 21.0, "last": 21.5, "high": 21.6, "low": 20.9, "volume": 1000.0},
        {"date": "2017-05-02", "open": 22.0, "last": 22.5, "high": 22.6, "low": 21.9, "volume": 1000.0},
        {"date": "2018-01-02", "open": 28.0, "last": 28.5, "high": 28.6, "low": 27.9, "volume": 1000.0},
    ]
    kline_env = Envelope(domain="kline", symbol="sh600660", provider="tencent_kline", data={"bars": bars}, as_of="2018-01-02", ccy="CNY")

    pruned_fin, disclosures = btc.prune_cn_hk_financials_as_of(fin_env, market="cn", as_of="2017-05-01")
    kept_dates = sorted({r["_date"] for r in pruned_fin.data["income"]})
    assert "2016-12-31" in kept_dates
    assert "2017-06-30" not in kept_dates
    assert "2017-12-31" not in kept_dates
    assert "2018-12-31" not in kept_dates
    assert all(d <= "2017-05-01" for d in disclosures.values())

    k_cut = btc.prune_kline_as_of(kline_env, "2017-05-01")
    bar_dates = [b["date"] for b in k_cut.data["bars"]]
    assert bar_dates == ["2016-12-30", "2017-04-28"]


def test_capsule_validation_and_zero_prod_write(tmp_path: Path) -> None:
    import build_time_capsule as btc

    out_dir = tmp_path / "capsule_aapl"
    ir_root = tmp_path / "ir_src"
    (ir_root / "usAAPL").mkdir(parents=True)
    (ir_root / "usAAPL" / "AAPL_2016_an.txt").write_text("FY2016 10-K\n", encoding="utf-8")
    (ir_root / "usAAPL" / "AAPL_2017_an.txt").write_text("FY2017 10-K FUTURE\n", encoding="utf-8")

    facts_file = tmp_path / "AAPL.json"
    facts_file.write_text(json.dumps({"cik": 320193, "entityName": "Apple Inc.", "facts": _make_xbrl_facts()}), encoding="utf-8")

    fake_bars = [
        {"date": "2015-10-29", "open": 119.0, "last": 120.0, "high": 121.0, "low": 118.0, "volume": 100.0},
        {"date": "2016-10-27", "open": 114.0, "last": 114.5, "high": 115.0, "low": 113.0, "volume": 100.0},
        {"date": "2016-11-01", "open": 113.0, "last": 111.49, "high": 114.0, "low": 110.5, "volume": 100.0},
        {"date": "2017-11-06", "open": 172.0, "last": 174.25, "high": 175.0, "low": 171.0, "volume": 100.0},
    ]
    fake_kline_env = Envelope(domain="kline", symbol="usAAPL", provider="sina_us_kline", data={"bars": fake_bars}, as_of="2017-11-06", ccy="USD")

    with mock.patch.object(btc, "fetch_us_kline", return_value=fake_kline_env):
        meta = btc.build_time_capsule(
            symbol="usAAPL",
            as_of="2016-11-01",
            out_dir=out_dir,
            years=10,
            ir_root=ir_root,
            us_xbrl_cache_file=facts_file,
        )

    assert (out_dir / "bundle.json").is_file()
    assert (out_dir / "manifest.json").is_file()
    assert (out_dir / "capsule_meta.json").is_file()
    assert (out_dir / "ir_materials" / "usAAPL" / "AAPL_2016_an.txt").is_file()
    assert not (out_dir / "ir_materials" / "usAAPL" / "AAPL_2017_an.txt").exists()
    bundle = json.loads((out_dir / "bundle.json").read_text(encoding="utf-8"))
    assert bundle["meta"]["as_of"] == "2016-11-01"
    assert max(bundle["market_series"]["close"]["values"].keys()) <= "2016-11-01"
    assert "FY2017" not in (bundle["fields"]["total_revenue"]["values"])
    assert meta["as_of"] == "2016-11-01"


def test_cn_hk_capsule_build_disables_engine_archive(tmp_path: Path) -> None:
    import build_time_capsule as btc
    from providers.registry import build_engine as real_build_engine

    real_eng = real_build_engine(use_archive=False)
    assert real_eng.archive is None

    income_rows = [
        {
            "_date": f"{yr}-12-31",
            "date": f"{yr}-12-31",
            "ReportType": "年报",
            "TotalRevenue": 1000.0 + yr,
            "NetProfit": 100.0 + yr,
            "ParentNetProfit": 100.0 + yr,
            "OperateProfit": 130.0 + yr,
        }
        for yr in (2015, 2016)
    ]
    balance_rows = [
        {
            "_date": f"{yr}-12-31",
            "date": f"{yr}-12-31",
            "ReportType": "年报",
            "TotalAssets": 2000.0,
            "TotalShareholderEquity": 1000.0,
            "ParentEquity": 1000.0,
            "CashEquivalents": 500.0,
        }
        for yr in (2015, 2016)
    ]
    cf_rows = [
        {
            "_date": f"{yr}-12-31",
            "date": f"{yr}-12-31",
            "ReportType": "年报",
            "NetOperateCashFlow": 120.0,
            "CapEx": 20.0,
        }
        for yr in (2015, 2016)
    ]
    fin_env = Envelope(
        domain="financials",
        symbol="sh600660",
        provider="westock",
        data={"income": income_rows, "balance": balance_rows, "cashflow": cf_rows},
        as_of="2017-05-02",
        ccy="CNY",
    )
    kline_env = Envelope(
        domain="kline",
        symbol="sh600660",
        provider="tencent_kline",
        data={
            "bars": [
                {"date": "2017-04-28", "open": 21.0, "last": 21.5, "high": 21.6, "low": 20.9, "volume": 1000.0},
                {"date": "2017-05-02", "open": 22.0, "last": 22.5, "high": 22.6, "low": 21.9, "volume": 1000.0},
            ]
        },
        as_of="2017-05-02",
        ccy="CNY",
    )

    class _StubProvider:
        def fetch(self, domain: str, symbol: str, **kwargs):
            if domain == "financials":
                return fin_env
            raise AssertionError(f"unexpected domain: {domain}")

    class _StubEngine:
        domain_chains = {"financials": ["westock"]}
        providers = {"westock": _StubProvider()}
        cache = None
        archive = None
        validator = None

        @staticmethod
        def supports(provider, domain, symbol, **kwargs):
            return True

        def get(self, domain: str, symbol: str, **kwargs):
            if domain == "financials":
                return fin_env
            if domain == "kline":
                return kline_env
            raise AssertionError(f"unexpected domain: {domain}")

    calls: list[dict] = []

    def _fake_build_engine(*args, **kwargs):
        calls.append({"args": args, "kwargs": dict(kwargs)})
        return _StubEngine()

    with mock.patch.object(btc, "build_engine", side_effect=_fake_build_engine):
        btc.build_time_capsule(
            symbol="sh600660",
            as_of="2017-05-02",
            out_dir=tmp_path / "cn_cap",
            years=5,
        )

    assert len(calls) == 1
    assert calls[0]["kwargs"].get("use_archive") is False


def test_cn_capsule_merges_hithink_share_capital_and_l1_pdf(tmp_path: Path) -> None:
    import build_time_capsule as btc

    out_dir = tmp_path / "cn_cap"
    ir_root = tmp_path / "ir_src"
    src_co = ir_root / "sh600519"
    src_co.mkdir(parents=True)
    (src_co / "600519_贵州茅台_2021_an.pdf").write_bytes(b"%PDF-1.4 dummy 2021")
    (src_co / "600519_贵州茅台_2022_an.pdf").write_bytes(b"%PDF-1.4 dummy 2022")

    westock_env = Envelope(
        domain="financials",
        symbol="sh600519",
        provider="westock",
        data={
            "income": [
                {
                    "_date": "2021-12-31",
                    "date": "2021-12-31",
                    "ReportType": "年报",
                    "InfoPublDate": "2022-03-31",
                    "TotalRevenue": 109464_000_000.0,
                    "OperatingRevenue": 106190_000_000.0,
                    "NetProfit": 55721_000_000.0,
                    "NPParentCompanyOwners": 52460_000_000.0,
                    "OperateProfit": 74528_000_000.0,
                }
            ],
            "balance": [
                {
                    "_date": "2021-12-31",
                    "date": "2021-12-31",
                    "ReportType": "年报",
                    "InfoPublDate": "2022-03-31",
                    "ShareCapital": 1256_197_800.0,
                    "TotalShareholderEquity": 196213_000_000.0,
                    "ParentEquity": 189525_000_000.0,
                    "CashEquivalents": 51810_000_000.0,
                }
            ],
            "cashflow": [
                {
                    "_date": "2021-12-31",
                    "date": "2021-12-31",
                    "ReportType": "年报",
                    "InfoPublDate": "2022-03-31",
                    "NetOperateCashFlow": 64029_000_000.0,
                }
            ],
        },
        as_of="2022-05-05",
        ccy="CNY",
    )
    hithink_env = Envelope(
        domain="financials",
        symbol="sh600519",
        provider="hithink",
        data={
            "income": [
                {
                    "_date": "2021-12-31",
                    "date": "2021-12-31",
                    "fy": 2021,
                    "fp": "FY",
                    "OperatingRevenue": 106190_000_000.0,
                }
            ],
            "balance": [
                {
                    "_date": "2021-12-31",
                    "date": "2021-12-31",
                    "fy": 2021,
                    "fp": "FY",
                    "TotalAssets": 255168_000_000.0,
                }
            ],
            "cashflow": [
                {
                    "_date": "2021-12-31",
                    "date": "2021-12-31",
                    "fy": 2021,
                    "fp": "FY",
                    "CapEx": 3000_000_000.0,
                }
            ],
        },
        as_of="2022-05-05",
        ccy="CNY",
    )
    kline_env = Envelope(
        domain="kline",
        symbol="sh600519",
        provider="tencent_kline",
        data={
            "bars": [
                {"date": "2022-04-29", "open": 1790.0, "last": 1825.0, "high": 1830.0, "low": 1785.0, "volume": 1000.0},
                {"date": "2022-05-05", "open": 1800.0, "last": 1795.0, "high": 1810.0, "low": 1790.0, "volume": 1000.0},
            ]
        },
        as_of="2022-05-05",
        ccy="CNY",
    )

    class _StubEngine:
        def get(self, domain: str, symbol: str, **kwargs):
            if domain == "kline":
                return kline_env
            raise AssertionError(f"unexpected domain: {domain}")

    def _fake_pdf_to_txt(src: Path, dst: Path, **kwargs) -> Path:
        dst.write_text(
            "合并现金流量表\n"
            "单位：元 币种：人民币\n"
            "购建固定资产、无形资产和其他长期资产支付的现金 3,000,000,000.00 2,500,000,000.00\n"
            "分配股利、利润或偿付利息支付的现金 24,235,000,000.00 21,387,000,000.00\n",
            encoding="utf-8",
        )
        return dst

    with (
        mock.patch.object(btc, "build_engine", return_value=_StubEngine()),
        mock.patch.object(
            btc,
            "_fetch_financials_envelopes",
            return_value=([("westock", westock_env), ("hithink", hithink_env)], []),
        ),
        mock.patch.object(btc, "_extract_pdf_to_txt", side_effect=_fake_pdf_to_txt),
    ):
        btc.build_time_capsule(
            symbol="sh600519",
            as_of="2022-05-05",
            out_dir=out_dir,
            years=5,
            ir_root=ir_root,
        )

    assert not list(src_co.glob("*.txt"))
    iso_dir = out_dir / "ir_materials" / "sh600519"
    assert (iso_dir / "600519_贵州茅台_2021_an.txt").is_file()
    assert not list(iso_dir.glob("*2022_an*"))

    bundle = json.loads((out_dir / "bundle.json").read_text(encoding="utf-8"))
    assert "westock" in bundle["meta"]["financials_providers"]
    assert "hithink" in bundle["meta"]["financials_providers"]
    assert bundle["fields"]["total_assets"]["values"]["FY2021"]["value"] == pytest.approx(255168.0)
    assert bundle["fields"]["total_shares"]["values"]["FY2021"]["value"] == pytest.approx(1256_197_800.0)
    div_cell = bundle["fields"]["dividends_paid"]["values"]["FY2021"]
    assert div_cell["value"] == pytest.approx(24235.0)
    assert div_cell["source"]["tier"] == "L1"


def test_hk_capsule_l1_cny_drops_hkd_l2_and_uses_historical_fx(tmp_path: Path) -> None:
    import build_time_capsule as btc

    out_dir = tmp_path / "hk_cap"
    ir_root = tmp_path / "ir_src"
    src_co = ir_root / "hk00700"
    src_co.mkdir(parents=True)
    (src_co / "00700_腾讯控股_2017_an.pdf").write_bytes(b"%PDF-1.4 dummy 2017")
    (src_co / "00700_腾讯控股_2018_an.pdf").write_bytes(b"%PDF-1.4 dummy 2018")

    hkd_westock = Envelope(
        domain="financials",
        symbol="hk00700",
        provider="westock",
        data={
            "income": [
                {
                    "_date": "2017-12-31",
                    "date": "2017-12-31",
                    "ReportType": "年报",
                    "InfoPublDate": "2018-03-21",
                    "TotalRevenue": 296000_000_000.0,
                    "ParentNetProfit": 89000_000_000.0,
                }
            ],
            "balance": [],
            "cashflow": [],
        },
        as_of="2018-04-02",
        ccy="HKD",
    )
    kline_env = Envelope(
        domain="kline",
        symbol="hk00700",
        provider="tencent_kline",
        data={
            "bars": [
                {"date": "2018-03-29", "open": 405.0, "last": 409.6, "high": 412.0, "low": 404.0, "volume": 1000.0},
            ]
        },
        as_of="2018-03-29",
        ccy="HKD",
    )

    class _StubEngine:
        def get(self, domain: str, symbol: str, **kwargs):
            if domain == "kline":
                return kline_env
            raise AssertionError(f"unexpected domain: {domain}")

    fake_patch = {
        "schema_version": "1.0",
        "meta": {},
        "fields": {
            fn: {
                "unit": "shares" if fn == "total_shares" else "HKD_mn",
                "cumulative": fn in ("total_revenue", "parent_net_profit", "capital_expenditure", "dividends_paid"),
                "values": {
                    "FY2017": {
                        "value": val,
                        "period_end": "2017-12-31",
                        "source": {"tier": "L1", "file": "hk00700/00700_腾讯控股_2017_an.txt", "line": 100},
                    }
                },
            }
            for fn, val in (
                ("total_revenue", 237760.0),
                ("parent_net_profit", 71510.0),
                ("capital_expenditure", 31958.0),
                ("dividends_paid", 4970.0),
                ("total_assets", 554672.0),
                ("interest_bearing_debt", 111819.0),
                ("total_shares", 9499_000_000.0),
            )
        },
        "issues": [],
        "_fallback_notes": [],
        "_detected_currency": "CNY",
    }

    with (
        mock.patch.object(btc, "build_engine", return_value=_StubEngine()),
        mock.patch.object(
            btc,
            "_fetch_financials_envelopes",
            return_value=([("westock", hkd_westock)], []),
        ),
        mock.patch.object(btc, "_extract_pdf_to_txt", side_effect=lambda s, d, **kw: (d.write_text("dummy", encoding="utf-8") or d)),
        mock.patch.object(btc, "build_fallback_patch", return_value=fake_patch),
        mock.patch.object(btc, "fetch_historical_fx_rate", return_value=(0.80115, "2018-03-29")),
    ):
        btc.build_time_capsule(
            symbol="hk00700",
            as_of="2018-04-02",
            out_dir=out_dir,
            years=5,
            ir_root=ir_root,
        )

    iso_dir = out_dir / "ir_materials" / "hk00700"
    assert (iso_dir / "00700_腾讯控股_2017_an.txt").is_file()
    assert not list(iso_dir.glob("*2018_an*"))

    bundle = json.loads((out_dir / "bundle.json").read_text(encoding="utf-8"))
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert bundle["meta"]["currency"] == "CNY"
    assert bundle["meta"]["quote_currency"] == "HKD"
    assert bundle["meta"]["fx_rate"] == pytest.approx(0.80115)
    assert bundle["meta"]["fx_date"] == "2018-03-29"
    assert bundle["fields"]["total_revenue"]["unit"] == "CNY_mn"
    assert bundle["fields"]["total_revenue"]["values"]["FY2017"]["value"] == pytest.approx(237760.0)
    assert bundle["fields"]["total_revenue"]["values"]["FY2017"]["source"]["tier"] == "L1"
    assert any("港股币种保护" in note for note in manifest.get("fallback_notes", []))


def test_copy_filtered_ir_materials_enforces_calendar_disclosure_gate(tmp_path: Path) -> None:
    import build_time_capsule as btc

    ir_root = tmp_path / "ir_src"
    hk_dir = ir_root / "hk00700"
    (hk_dir / "early_years_2004_2013").mkdir(parents=True)
    (hk_dir / "00700_腾讯控股_2017_an.pdf").write_bytes(b"%PDF-1.4")
    (hk_dir / "00700_腾讯控股_2018_an.pdf").write_bytes(b"%PDF-1.4")
    (hk_dir / "00700_腾讯控股_2018_ir.pdf").write_bytes(b"%PDF-1.4")
    (hk_dir / "00700_腾讯控股_2017_an_annotated.pdf").write_bytes(b"%PDF-1.4")
    (hk_dir / "early_years_2004_2013" / "full.pdf").write_bytes(b"%PDF-1.4")
    (hk_dir / "tencent_shareholder_returns.md").write_text("整理日期：2026-10-06\n", encoding="utf-8")
    (hk_dir / "announcements").mkdir(parents=True)
    (hk_dir / "announcements" / "acct_change.pdf").write_bytes(b"%PDF-1.4")

    us_dir = ir_root / "usAAPL"
    us_dir.mkdir(parents=True)
    (us_dir / "AAPL_2016_an.txt").write_text("FY2016 10-K\n", encoding="utf-8")

    hk_out = tmp_path / "out_hk"
    with mock.patch.object(btc, "_extract_pdf_to_txt", side_effect=lambda s, d, **kw: (d.write_text("ok", encoding="utf-8") or d)):
        hk_copied = btc._copy_filtered_ir_materials(
            ir_root=ir_root,
            dir_name="hk00700",
            as_of="2018-04-02",
            out_dir=hk_out,
            market="hk",
            fiscal_year_end="12-31",
        )
    hk_iso = hk_out / "ir_materials" / "hk00700"
    assert (hk_iso / "00700_腾讯控股_2017_an.txt").is_file()
    assert not (hk_iso / "00700_腾讯控股_2018_an.pdf").exists()
    assert not (hk_iso / "00700_腾讯控股_2018_ir.pdf").exists()
    assert not (hk_iso / "00700_腾讯控股_2017_an_annotated.pdf").exists()
    assert not (hk_iso / "early_years_2004_2013" / "full.pdf").exists()
    assert not (hk_iso / "tencent_shareholder_returns.md").exists()
    assert not (hk_iso / "announcements" / "acct_change.pdf").exists()
    assert any("2017_an.txt" in x for x in hk_copied)

    us_out = tmp_path / "out_us"
    us_copied = btc._copy_filtered_ir_materials(
        ir_root=ir_root,
        dir_name="usAAPL",
        as_of="2016-11-01",
        out_dir=us_out,
        market="us",
        fiscal_year_end="09-24",
    )
    assert "AAPL_2016_an.txt" in us_copied


def test_hk_non_calendar_fy_end_0331_prunes_as_fy() -> None:
    import build_time_capsule as btc

    fin_env = Envelope(
        domain="financials",
        symbol="hk09988",
        provider="westock",
        data={
            "income": [
                {"_date": "2020-03-31", "date": "2020-03-31", "ReportType": "年报", "TotalRevenue": 509711.0},
                {"_date": "2021-03-31", "date": "2021-03-31", "ReportType": "年报", "TotalRevenue": 717289.0},
                {"_date": "2022-03-31", "date": "2022-03-31", "ReportType": "年报", "TotalRevenue": 853062.0},
            ],
            "balance": [],
            "cashflow": [],
        },
        as_of="2022-08-01",
        ccy="HKD",
    )
    pruned, disclosures = btc.prune_cn_hk_financials_as_of(fin_env, market="hk", as_of="2021-08-02")
    kept_dates = sorted(r["_date"] for r in pruned.data["income"])
    assert kept_dates == ["2020-03-31", "2021-03-31"]
    assert "FY2020" in disclosures
    assert "FY2021" in disclosures
    assert "FY2021Q1" not in disclosures
    assert disclosures["FY2021"] <= "2021-07-31" <= "2021-08-02"


def test_ticker_code_digits_do_not_trigger_future_year_exclusion(tmp_path: Path) -> None:
    import build_time_capsule as btc

    ir_root = tmp_path / "ir_src"
    (ir_root / "hk02020").mkdir(parents=True)
    (ir_root / "hk02020" / "02020_安踏体育_2018_an.pdf").write_bytes(b"%PDF-1.4")
    (ir_root / "sz002027").mkdir(parents=True)
    (ir_root / "sz002027" / "002027_分众传媒_2017_an.pdf").write_bytes(b"%PDF-1.4")

    with mock.patch.object(btc, "_extract_pdf_to_txt", side_effect=lambda s, d, **kw: (d.write_text("ok", encoding="utf-8") or d)):
        hk_copied = btc._copy_filtered_ir_materials(
            ir_root=ir_root, dir_name="hk02020", as_of="2019-04-01", out_dir=tmp_path / "o1", market="hk"
        )
        cn_copied = btc._copy_filtered_ir_materials(
            ir_root=ir_root, dir_name="sz002027", as_of="2018-05-02", out_dir=tmp_path / "o2", market="cn"
        )
    assert any("2018_an.txt" in x for x in hk_copied)
    assert any("2017_an.txt" in x for x in cn_copied)


def test_hk_filings_fallback_extracts_anta_income_and_rejects_numbered_tax_note() -> None:
    from builders import filings_fallback as ff

    lines = [
        "截至二零一八年十二月三十一日止年度（以人民幣列賬）",
        "綜合損益及其他全面收益表",
        "附註",
        "二零一八年",
        "人民幣千元",
        "二零一七年",
        "人民幣千元",
        "收益",
        "1",
        "24,100,039",
        "16,692,492",
        "銷售成本",
        "(11,412,761)",
        "(8,451,345)",
        "毛利",
        "12,687,278",
        "8,241,147",
        "經營溢利",
        "5,699,785",
        "3,988,719",
        "除稅前溢利",
        "5,767,345",
        "4,310,558",
        "年內溢利",
        "4,234,192",
        "3,158,892",
        "溢利分配為：",
        " 本公司股東",
        "4,102,855",
        "3,087,843",
        "全面收益分配為：",
        " 本公司股東",
        "4,491,482",
        "2,624,952",
        "5. 綜合損益及其他全面收益表內稅項",
        "收益",
        "99,999,999",
    ]
    doc = ff._compact(lines, is_markdown=False)
    rev_hit, _ = ff._extract_one_field_from_doc(doc, "hk", "total_revenue", "anta_2018.txt")
    np_hit, _ = ff._extract_one_field_from_doc(doc, "hk", "parent_net_profit", "anta_2018.txt")
    assert rev_hit is not None
    assert rev_hit.value_mn == pytest.approx(24100.039)
    assert np_hit is not None
    assert np_hit.value_mn == pytest.approx(4102.855)


def test_hk_filings_fallback_handles_footer_heading_and_gross_profit_revenue_identity() -> None:
    from builders import bundle_builder as bb
    from builders import filings_fallback as ff

    lines = [
        "截至12月31日止年度",
        "附註",
        "2020年",
        "2019年",
        "人民幣千元",
        "人民幣千元",
        "收入",
        "佣金",
        "6",
        "74,213,352",
        "65,525,997",
        "利息收入",
        "6",
        "884,897",
        "786,032",
        "其他服務及銷售",
        "6",
        "20,788,216",
        "15,376,424",
        "114,794,510",
        "97,528,531",
        "銷售成本",
        "7",
        "(80,744,368)",
        "(65,208,143)",
        "毛利",
        "34,050,142",
        "32,320,388",
        "經營溢利",
        "4,330,102",
        "2,679,860",
        "年內溢利",
        "4,707,612",
        "2,236,165",
        "本公司權益持有人",
        "4,708,313",
        "2,238,769",
        "綜合收益表",
        "153",
        "其他全面（虧損）╱ 收益：",
    ]
    doc = ff._compact(lines, is_markdown=False)
    cost_hit, _ = ff._extract_one_field_from_doc(doc, "hk", "operating_cost", "mt_2020.txt")
    gp_hit, _ = ff._extract_one_field_from_doc(doc, "hk", "gross_profit", "mt_2020.txt")
    np_hit, _ = ff._extract_one_field_from_doc(doc, "hk", "parent_net_profit", "mt_2020.txt")
    assert cost_hit is not None and cost_hit.value_mn == pytest.approx(80744.368)
    assert gp_hit is not None and gp_hit.value_mn == pytest.approx(34050.142)
    assert np_hit is not None and np_hit.value_mn == pytest.approx(4708.313)

    fields = {
        "operating_cost": {
            "unit": "CNY_mn",
            "cumulative": True,
            "values": {"FY2020": {"value": cost_hit.value_mn, "period_end": "2020-12-31", "source": {"tier": "L1"}}},
        },
        "gross_profit": {
            "unit": "CNY_mn",
            "cumulative": True,
            "values": {"FY2020": {"value": gp_hit.value_mn, "period_end": "2020-12-31", "source": {"tier": "L1"}}},
        },
    }
    derived = bb._derive_identity_fields(fields)
    assert fields["total_revenue"]["values"]["FY2020"]["value"] == pytest.approx(114794.51)
    assert fields["operating_revenue"]["values"]["FY2020"]["value"] == pytest.approx(114794.51)
    assert any("operating_cost + gross_profit" in d for d in derived)


def test_sec_xbrl_preferred_currency_cny_and_hk_dual_listed_overlay(tmp_path: Path) -> None:
    import build_time_capsule as btc

    baba_facts = {
        "us-gaap": {
            "Revenues": {
                "units": {
                    "CNY": [
                        {"start": "2018-04-01", "end": "2019-03-31", "val": 376844_000_000, "fy": 2019, "fp": "FY", "form": "20-F", "filed": "2019-06-05"},
                        {"start": "2019-04-01", "end": "2020-03-31", "val": 509711_000_000, "fy": 2020, "fp": "FY", "form": "20-F", "filed": "2020-07-09"},
                        {"start": "2020-04-01", "end": "2021-03-31", "val": 717289_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"},
                    ],
                    "USD": [
                        {"start": "2020-04-01", "end": "2021-03-31", "val": 109480_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"},
                    ],
                }
            },
            "NetIncomeLoss": {
                "units": {
                    "CNY": [
                        {"start": "2020-04-01", "end": "2021-03-31", "val": 150578_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"},
                    ]
                }
            },
        }
    }
    rows_cny, ccy_cny = sec_xbrl._extract_table(
        baba_facts, sec_xbrl.INCOME_SPECS, "usBABA", is_instant=False, preferred_currency="CNY"
    )
    assert ccy_cny == "CNY"
    assert len(rows_cny) == 3
    assert sorted(r["_date"] for r in rows_cny) == ["2019-03-31", "2020-03-31", "2021-03-31"]

    rows_default, ccy_default = sec_xbrl._extract_table(
        baba_facts, sec_xbrl.INCOME_SPECS, "usBABA", is_instant=False
    )
    assert ccy_default == "USD"
    assert len(rows_default) == 1

    # Also verify hk09988 capsule overlays usBABA CNY XBRL cleanly
    kline_env = Envelope(
        domain="kline",
        symbol="hk09988",
        provider="tencent_kline",
        data={"bars": [{"date": "2021-08-02", "open": 195.0, "last": 196.0, "high": 198.0, "low": 194.0, "volume": 100.0}]},
        as_of="2021-08-02",
        ccy="HKD",
    )
    fin_env = Envelope(
        domain="financials",
        symbol="hk09988",
        provider="westock",
        data={"income": [{"_date": "2021-03-31", "date": "2021-03-31", "ReportType": "年度报告", "TotalRevenue": 850000_000_000.0}], "balance": [], "cashflow": []},
        as_of="2021-08-02",
        ccy="HKD",
    )

    class _StubProv:
        def fetch(self, domain, symbol, **kwargs):
            return fin_env

    class _StubEng:
        domain_chains = {"financials": ["westock"]}
        providers = {"westock": _StubProv()}
        cache = None
        archive = None
        validator = None

        @staticmethod
        def supports(p, d, s, **kw):
            return True

        def get(self, domain, symbol, **kw):
            return kline_env

    with (
        mock.patch.object(btc, "build_engine", return_value=_StubEng()),
        mock.patch.object(btc, "_load_us_companyfacts", return_value={"entityName": "Alibaba", "facts": baba_facts}),
        mock.patch.object(btc, "fetch_historical_fx_rate", return_value=(0.830229, "2021-08-02")),
    ):
        btc.build_time_capsule(
            symbol="hk09988",
            as_of="2021-08-02",
            out_dir=tmp_path / "baba_cap",
            years=5,
        )
    bundle = json.loads((tmp_path / "baba_cap" / "bundle.json").read_text(encoding="utf-8"))
    assert bundle["meta"]["currency"] == "CNY"
    assert bundle["meta"]["quote_currency"] == "HKD"
    assert "sec_xbrl:usBABA" in bundle["meta"]["financials_providers"]
    assert sorted(bundle["fields"]["total_revenue"]["values"].keys()) == ["FY2019", "FY2020", "FY2021"]
    assert bundle["fields"]["total_revenue"]["values"]["FY2021"]["value"] == pytest.approx(717289.0)
    assert "sga_expense" not in bundle["fields"]


def test_extract_hk_parent_net_profit_after_oci_when_profit_attribution_header_intervenes() -> None:
    from builders import filings_fallback as ff

    lines = [
        "綜合損益及其他全面收益表",
        "截至二零一八年十二月三十一日止年度",
        "附註",
        "二零一八年",
        "二零一七年",
        "人民幣千元",
        "人民幣千元",
        "收益",
        "24,100,039",
        "16,692,469",
        "年內溢利",
        "4,234,192",
        "3,158,892",
        "年內其他全面收益",
        "174,768",
        "–",
        "年內全面收益總額",
        "4,622,819",
        "2,696,001",
        "溢利分配為：",
        "本公司股東",
        "4,102,855",
        "3,087,843",
        "非控股權益",
        "131,337",
        "71,049",
        "年內溢利",
        "4,234,192",
        "3,158,892",
        "全面收益分配為：",
        "本公司股東",
        "4,491,482",
        "2,624,952",
        "非控股權益",
        "131,337",
        "71,049",
    ]
    doc = ff._compact(lines, is_markdown=False)
    np_hit, _ = ff._extract_one_field_from_doc(doc, "hk", "parent_net_profit", "anta_2018.txt")
    mi_hit, _ = ff._extract_one_field_from_doc(doc, "hk", "minority_interest_income", "anta_2018.txt")
    assert np_hit is not None
    assert np_hit.value_mn == pytest.approx(4102.855)
    assert mi_hit is not None
    assert mi_hit.value_mn == pytest.approx(131.337)

    # OCI-only block without an intervening profit-attribution header must still be rejected.
    oci_only_lines = [
        "綜合損益及其他全面收益表",
        "截至二零一八年十二月三十一日止年度",
        "人民幣千元",
        "年內全面收益總額",
        "4,622,819",
        "2,696,001",
        "全面收益分配為：",
        "本公司股東",
        "4,491,482",
        "2,624,952",
    ]
    oci_doc = ff._compact(oci_only_lines, is_markdown=False)
    oci_np_hit, _ = ff._extract_one_field_from_doc(oci_doc, "hk", "parent_net_profit", "anta_oci_only.txt")
    assert oci_np_hit is None


def test_extract_hk_total_shares_meituan_sentence_and_thousand_unit_note() -> None:
    from builders import filings_fallback as ff

    # Case A: explicit sentence
    sent_text = "截至2019年12月31日，本公司共有5,808,400,069股已發行股份，包括735,568,783股A類股份。"
    hit_a, _ = ff.extract_hk_total_shares_from_text(sent_text, "mt_2019_sent.txt")
    assert hit_a is not None
    assert hit_a.value_mn == pytest.approx(5_808_400_069.0)

    # Case B: 2018 descending note in 千股 (must scale x1000 and pick 2018, not 2017)
    note_2018 = "\n".join([
        "已發行：普通股數目 普通股面值 股本 股份溢價 總計",
        "千股 千美元 人民幣千元 人民幣千元 人民幣千元",
        "於2018年1月1日 1,548,664 15 98 9,338,529 9,338,627",
        "於2018年12月31日 5,727,447 57 384 258,284,687 258,285,071",
        "於2017年1月1日 1,483,996 14 93 8,567,622 8,567,715",
        "於2017年12月31日 1,548,664 15 98 9,338,529 9,338,627",
    ])
    hit_b, _ = ff.extract_hk_total_shares_from_text(note_2018, "mt_2018_note.txt")
    assert hit_b is not None
    assert hit_b.value_mn == pytest.approx(5_727_447_000.0)

    # Case C: 2020 descending note using 截至2020年12月31日 in 千股
    note_2020 = "\n".join([
        "已發行：普通股數目 普通股面值 股本 股份溢價 總計",
        "千股 千美元 人民幣千元 人民幣千元 人民幣千元",
        "截至2020年1月1日 5,808,666 58 389 260,359,929 260,360,318",
        "截至2020年12月31日 5,885,649 59 395 263,155,201 263,155,596",
        "截至2019年1月1日 5,727,447 57 384 258,284,687 258,285,071",
        "截至2019年12月31日 5,808,666 58 389 260,359,929 260,360,318",
    ])
    hit_c, _ = ff.extract_hk_total_shares_from_text(note_2020, "mt_2020_note.txt")
    assert hit_c is not None
    assert hit_c.value_mn == pytest.approx(5_885_649_000.0)


def test_hk09988_uses_usbaba_xbrl_primary_with_capex_and_split(tmp_path: Path) -> None:
    import build_time_capsule as btc

    baba_facts = {
        "us-gaap": {
            "PaymentsToAcquireOtherPropertyPlantAndEquipment": {
                "units": {
                    "CNY": [
                        {
                            "start": "2019-04-01",
                            "end": "2020-03-31",
                            "val": 24662_000_000,
                            "fy": 2020,
                            "fp": "FY",
                            "form": "20-F",
                            "filed": "2020-07-09",
                        }
                    ]
                }
            }
        }
    }
    cf_rows, ccy = sec_xbrl._extract_table(
        baba_facts, sec_xbrl.CASHFLOW_SPECS, "usBABA", is_instant=False, preferred_currency="CNY"
    )
    assert ccy == "CNY"
    assert len(cf_rows) == 1
    assert cf_rows[0]["CapEx"] == pytest.approx(24662_000_000.0)

    fields = {
        "total_shares": {
            "unit": "shares",
            "cumulative": False,
            "values": {
                "FY2018": {"value": 2_571_929_843.0, "period_end": "2018-03-31", "source": {"tier": "L1"}},
                "FY2019": {"value": 20_696_476_576.0, "period_end": "2019-03-31", "source": {"tier": "L1"}},
                "FY2020": {"value": 21_491_994_944.0, "period_end": "2020-03-31", "source": {"tier": "L1"}},
            },
        }
    }
    bars = [
        {"date": "2020-01-02", "open": 210.0, "last": 210.0, "high": 212.0, "low": 208.0, "volume": 100.0},
    ]
    out_bars, applied = btc._apply_known_historical_splits("hk09988", "2021-08-02", fields, bars)
    assert applied == [{"split_date": "2019-07-30", "factor": 8.0}]
    assert fields["total_shares"]["values"]["FY2018"]["value"] == pytest.approx(20_575_438_744.0)
    assert fields["total_shares"]["values"]["FY2019"]["value"] == pytest.approx(20_696_476_576.0)
    assert fields["total_shares"]["values"]["FY2020"]["value"] == pytest.approx(21_491_994_944.0)
    assert out_bars[0]["last"] == pytest.approx(210.0)


def test_hk_meituan_multi_note_revenue_expenses_loss_profit_and_combined_capex() -> None:
    from builders import filings_fallback as ff

    lines = [
        "綜合收益表",
        "截至12月31日止年度",
        "2021年",
        "2020年",
        "附註",
        "人民幣千元",
        "人民幣千元",
        "收入",
        "5,6",
        "179,127,997",
        "114,794,510",
        "包括：利息收入",
        "1,000,004",
        "884,897",
        "銷售成本",
        "7",
        "(136,653,869)",
        "(80,744,368)",
        "毛利",
        "42,474,128",
        "34,050,142",
        "銷售及營銷開支",
        "7",
        "(40,683,166)",
        "(20,882,685)",
        "研發開支",
        "7",
        "(16,675,595)",
        "(10,892,514)",
        "一般及行政開支",
        "7",
        "(8,612,626)",
        "(5,593,895)",
        "經營（虧損）╱溢利",
        "5",
        "(23,127,199)",
        "4,330,102",
        "除所得稅前（虧損）╱溢利",
        "(23,566,184)",
        "4,437,881",
        "年內（虧損）╱溢利",
        "(23,536,198)",
        "4,707,612",
        "綜合現金流量表",
        "截至12月31日止年度",
        "人民幣千元",
        "投資活動現金流量",
        "購買和預付物業、廠房及設備和無形資產",
        "(9,010,455)",
        "(15,824,436)",
        "投資活動所用現金流量淨額",
        "(58,491,834)",
        "(15,000,000)",
    ]
    doc = ff._compact(lines, is_markdown=False)
    text = "\n".join(lines)
    rev, _ = ff._extract_one_field_from_doc(doc, "hk", "total_revenue", "mt_2021.txt")
    sell, _ = ff._extract_one_field_from_doc(doc, "hk", "sell_expense", "mt_2021.txt")
    rd, _ = ff._extract_one_field_from_doc(doc, "hk", "rd_expense", "mt_2021.txt")
    op, _ = ff._extract_one_field_from_doc(doc, "hk", "operating_profit", "mt_2021.txt")
    tp, _ = ff._extract_one_field_from_doc(doc, "hk", "total_profit", "mt_2021.txt")
    np_, _ = ff._extract_one_field_from_doc(doc, "hk", "net_profit", "mt_2021.txt")
    capex, _ = ff.extract_hk_capex_from_text(text, "mt_2021.txt")

    assert rev is not None and rev.value_mn == pytest.approx(179127.997)
    assert sell is not None and sell.value_mn == pytest.approx(40683.166)
    assert rd is not None and rd.value_mn == pytest.approx(16675.595)
    assert op is not None and op.value_mn == pytest.approx(-23127.199)
    assert tp is not None and tp.value_mn == pytest.approx(-23566.184)
    assert np_ is not None and np_.value_mn == pytest.approx(-23536.198)
    assert capex is not None and capex.value_mn == pytest.approx(9010.455)


def test_hk_anta_bank_loans_and_chinese_date_share_capital_note() -> None:
    from builders import filings_fallback as ff

    bs_text = "\n".join([
        "綜合財務狀況表",
        "於二零一八年十二月三十一日",
        "人民幣千元",
        "流動負債",
        "銀行貸款",
        "20",
        "1,243,559",
        "147,911",
        "應付貿易賬款",
        "21",
        "1,792,253",
        "1,446,651",
        "流動負債合計",
        "7,547,873",
        "4,498,352",
        "非流動負債",
        "銀行貸款",
        "20",
        "70,000",
        "–",
        "非流動負債合計",
        "306,493",
        "215,330",
        "負債總值",
        "7,854,366",
        "4,713,682",
        "資產淨值",
        "16,519,861",
        "14,360,534",
    ])
    debt_hit, _ = ff.extract_hk_interest_bearing_debt_from_text(bs_text, "anta_2018_bs.txt")
    assert debt_hit is not None
    assert debt_hit.value_mn == pytest.approx(1313.559)

    note_text = "\n".join([
        "25. 股本",
        "票面值",
        "港幣元",
        "股份數目",
        "千",
        "普通股面值",
        "港幣千元",
        "法定股本：",
        "普通股",
        "於二零一七年及二零一八年十二月三十一日",
        "0.10",
        "5,000,000",
        "500,000",
        "本公司已發行股本變動如下：",
        "票面值",
        "股份數目",
        "普通股面值",
        "港幣元",
        "千",
        "港幣千元",
        "人民幣千元",
        "已發行及繳足：",
        "於二零一七年一月一日",
        "0.10",
        "2,502,471",
        "250,247",
        "242,698",
        "於二零一八年十二月三十一日",
        "0.10",
        "2,684,904",
        "268,490",
        "259,038",
    ])
    sh_hit, _ = ff.extract_hk_total_shares_from_text(note_text, "anta_2018_note.txt")
    assert sh_hit is not None
    assert sh_hit.value_mn == pytest.approx(2_684_904_000.0)


def test_sec_xbrl_baba_debt_components_and_deferred_revenue_fallbacks() -> None:
    facts = {
        "us-gaap": {
            "LongTermLoansFromBank": {
                "units": {"CNY": [{"end": "2021-03-31", "val": 38335_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"}]}
            },
            "SeniorLongTermNotes": {
                "units": {"CNY": [{"end": "2021-03-31", "val": 97381_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"}]}
            },
            "SeniorNotesCurrent": {
                "units": {"CNY": [{"end": "2021-03-31", "val": 9831_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"}]}
            },
            "ShortTermBorrowings": {
                "units": {"CNY": [{"end": "2021-03-31", "val": 3606_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"}]}
            },
            "ContractWithCustomerLiability": {
                "units": {"CNY": [{"end": "2021-03-31", "val": 30508_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"}]}
            },
            # Separate existing US issuer row where LongTermDebtNoncurrent + DebtCurrent exist -> no double-counting
            "LongTermDebtNoncurrent": {
                "units": {"CNY": [{"end": "2020-03-31", "val": 50000_000_000, "fy": 2020, "fp": "FY", "form": "20-F", "filed": "2020-07-09"}]}
            },
            "DebtCurrent": {
                "units": {"CNY": [{"end": "2020-03-31", "val": 10000_000_000, "fy": 2020, "fp": "FY", "form": "20-F", "filed": "2020-07-09"}]}
            },
        }
    }
    facts["us-gaap"]["SeniorNotesCurrent"]["units"]["CNY"].append(
        {"end": "2020-03-31", "val": 4000_000_000, "fy": 2020, "fp": "FY", "form": "20-F", "filed": "2020-07-09"}
    )
    bs_rows, ccy = sec_xbrl._extract_table(
        facts, sec_xbrl.BALANCE_SPECS, "usBABA", is_instant=True, preferred_currency="CNY"
    )
    assert ccy == "CNY"
    by_d = {r["_date"]: r for r in bs_rows}
    r21 = by_d["2021-03-31"]
    assert r21["LongTermDebt"] == pytest.approx(135716_000_000.0)
    assert r21["ShortTermDebt"] == pytest.approx(13437_000_000.0)
    assert r21["TotalDebt"] == pytest.approx(149153_000_000.0)
    assert r21["DeferredRevenueCurrent"] == pytest.approx(30508_000_000.0)

    r20 = by_d["2020-03-31"]
    assert r20["LongTermDebt"] == pytest.approx(50000_000_000.0)
    assert r20["ShortTermDebt"] == pytest.approx(10000_000_000.0)
    assert r20["TotalDebt"] == pytest.approx(60000_000_000.0)


def test_hk09988_maps_sell_admin_gross_profit_and_fills_fy2021_hk_capex(tmp_path: Path) -> None:
    import build_time_capsule as btc

    baba_facts = {
        "us-gaap": {
            "Revenues": {
                "units": {
                    "CNY": [
                        {"start": "2019-04-01", "end": "2020-03-31", "val": 509711_000_000, "fy": 2020, "fp": "FY", "form": "20-F", "filed": "2020-07-09"},
                        {"start": "2020-04-01", "end": "2021-03-31", "val": 717289_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"},
                    ]
                }
            },
            "CostOfRevenue": {
                "units": {
                    "CNY": [
                        {"start": "2020-04-01", "end": "2021-03-31", "val": 421205_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"},
                    ]
                }
            },
            "SellingAndMarketingExpense": {
                "units": {
                    "CNY": [
                        {"start": "2020-04-01", "end": "2021-03-31", "val": 81519_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"},
                    ]
                }
            },
            "GeneralAndAdministrativeExpense": {
                "units": {
                    "CNY": [
                        {"start": "2020-04-01", "end": "2021-03-31", "val": 55224_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"},
                    ]
                }
            },
            "OperatingIncomeLoss": {
                "units": {
                    "CNY": [
                        {"start": "2020-04-01", "end": "2021-03-31", "val": 89678_000_000, "fy": 2021, "fp": "FY", "form": "20-F", "filed": "2021-07-27"},
                    ]
                }
            },
            "PaymentsToAcquireOtherPropertyPlantAndEquipment": {
                "units": {
                    "CNY": [
                        {"start": "2019-04-01", "end": "2020-03-31", "val": 24662_000_000, "fy": 2020, "fp": "FY", "form": "20-F", "filed": "2020-07-09"},
                    ]
                }
            },
        }
    }

    ir_root = tmp_path / "ir_src"
    baba_dir = ir_root / "hk09988"
    baba_dir.mkdir(parents=True)
    (baba_dir / "09988_阿里巴巴_2021_an.txt").write_text(
        "\n".join([
            "合併現金流量表",
            "截至3月31日止年度",
            "2019 2020 2021 2021",
            "人民幣 人民幣 人民幣 美元",
            "（百萬元）",
            "投資活動產生的現金流量：",
            "購置：",
            "土地使用權、物業及設備",
            "(35,482)",
            "(32,550)",
            "(41,450)",
            "(6,326)",
            "獲授權版權（附註2(x)）及其他無形資產",
            "(14,161)",
            "(12,836)",
            "(1,735)",
            "(265)",
            "投資活動所用的現金流量淨額",
            "(151,060)",
            "(108,072)",
            "(244,194)",
            "(37,271)",
        ]),
        encoding="utf-8",
    )

    kline_env = Envelope(
        domain="kline",
        symbol="hk09988",
        provider="tencent_kline",
        data={"bars": [{"date": "2021-08-02", "open": 195.0, "last": 196.0, "high": 198.0, "low": 194.0, "volume": 100.0}]},
        as_of="2021-08-02",
        ccy="HKD",
    )

    class _StubEng:
        cache = None
        archive = None
        validator = None
        def get(self, domain, symbol, **kw):
            return kline_env

    with (
        mock.patch.object(btc, "build_engine", return_value=_StubEng()),
        mock.patch.object(btc, "_load_us_companyfacts", return_value={"entityName": "Alibaba", "facts": baba_facts}),
        mock.patch.object(btc, "fetch_historical_fx_rate", return_value=(0.83126, "2021-08-02")),
    ):
        btc.build_time_capsule(
            symbol="hk09988",
            as_of="2021-08-02",
            out_dir=tmp_path / "baba_cap",
            years=5,
            ir_root=ir_root,
        )

    bundle = json.loads((tmp_path / "baba_cap" / "bundle.json").read_text(encoding="utf-8"))
    f = bundle["fields"]
    assert f["total_revenue"]["values"]["FY2021"]["value"] == pytest.approx(717289.0)
    assert f["gross_profit"]["values"]["FY2021"]["value"] == pytest.approx(296084.0)
    assert f["sell_expense"]["values"]["FY2021"]["value"] == pytest.approx(81519.0)
    assert f["admin_expense"]["values"]["FY2021"]["value"] == pytest.approx(55224.0)
    assert "sga_expense" not in f
    assert f["capital_expenditure"]["values"]["FY2020"]["value"] == pytest.approx(24662.0)
    assert f["capital_expenditure"]["values"]["FY2021"]["value"] == pytest.approx(43185.0)


def test_capsule_v2_dated_transcripts_announcements_and_intel(tmp_path: Path) -> None:
    import build_time_capsule as btc

    # 1) _ir_entry_allowed_as_of handles dated transcripts (does not get killed by Q4 Apr-30 rule)
    assert btc._ir_entry_allowed_as_of(
        Path("transcripts/2016Q4_2016-10-25_transcript.md"),
        as_of="2016-11-01",
        market="us",
        fiscal_year_end="09-30",
        allowed_yrs={2016},
        known_disclosures={},
    )
    assert not btc._ir_entry_allowed_as_of(
        Path("transcripts/2016Q4_2016-11-05_transcript.md"),
        as_of="2016-11-01",
        market="us",
        fiscal_year_end="09-30",
        allowed_yrs={2016},
        known_disclosures={},
    )
    assert btc._ir_entry_allowed_as_of(
        Path("transcripts/2016Q4_transcript.md"),
        as_of="2016-11-01",
        market="us",
        fiscal_year_end="09-30",
        allowed_yrs={2016},
        known_disclosures={},
    )

    # 2) _copy_filtered_ir_materials keeps only latest historical_intel <= as_of & valid announcement index
    src_root = tmp_path / "src_ir"
    comp = src_root / "sz002415"
    (comp / "announcements").mkdir(parents=True)
    (comp / "transcripts").mkdir(parents=True)
    (comp / "2020-05-05_historical_intel.md").write_text("# old intel\n", encoding="utf-8")
    (comp / "2021-05-05_historical_intel.md").write_text("# current intel\n", encoding="utf-8")
    (comp / "2022-05-05_historical_intel.md").write_text("# future intel\n", encoding="utf-8")
    (comp / "announcements" / "2021-05-05_announcements_index.json").write_text(
        json.dumps({"notices": [{"date": "2021-04-20", "title": "ok"}, {"date": "2021-06-01", "title": "leak"}]}),
        encoding="utf-8",
    )
    (comp / "announcements" / "2022-05-05_announcements_index.json").write_text(
        json.dumps({"notices": [{"date": "2022-04-20", "title": "future_idx"}]}),
        encoding="utf-8",
    )
    (comp / "transcripts" / "2021Q1_2021-04-30_L1_transcript.md").write_text("# tx\n", encoding="utf-8")
    (comp / "transcripts" / "2021H1_2021-08-30_L1_transcript.md").write_text("# future tx\n", encoding="utf-8")

    out_dir = tmp_path / "cap_out"
    copied = btc._copy_filtered_ir_materials(
        ir_root=src_root,
        dir_name="sz002415",
        as_of="2021-05-05",
        out_dir=out_dir,
        market="cn",
    )
    assert "2021-05-05_historical_intel.md" in copied
    assert "2020-05-05_historical_intel.md" not in copied
    assert "2022-05-05_historical_intel.md" not in copied
    assert "announcements/2021-05-05_announcements_index.json" in copied
    assert "announcements/2022-05-05_announcements_index.json" not in copied
    assert "transcripts/2021Q1_2021-04-30_L1_transcript.md" in copied
    assert "transcripts/2021H1_2021-08-30_L1_transcript.md" not in copied


def test_three_market_missing_field_fixes_and_l15_tier(tmp_path: Path) -> None:
    from builders import field_mapper as fm
    from builders import filings_fallback as ff

    # 1) CN field_mapper aliases (westock spelling fixes)
    assert "OtherReceivableED" in fm._EXTRA_SOURCE_KEYS["other_receivables"]
    assert "ShortTermLoan" in fm._EXTRA_SOURCE_KEYS["short_term_debt"]
    assert "LongtermLoan" in fm._EXTRA_SOURCE_KEYS["long_term_debt"]
    assert "NonCurrentLiabilityIn1Year" in fm._EXTRA_SOURCE_KEYS["non_current_liabilities_due_1y"]

    # 2) US sec_xbrl BALANCE_SPECS tags
    b_map = {name: tuple(t for _, t in tags) for name, _, tags in sec_xbrl.BALANCE_SPECS}
    assert "OtherPrepaidExpenseCurrent" in b_map["PrepaidExpenseCurrent"]
    assert "OtherReceivablesNetCurrent" in b_map["OtherReceivables"]
    assert "NontradeReceivablesCurrent" in b_map["OtherReceivables"]
    assert "ConstructionInProgress" in b_map["ConstruInProcess"]

    # 3) HK excluded tokens prevent historical_intel/announcements from masquerading as annual reports
    assert ff._filing_kind("2018-04-02_historical_intel.md") is None
    assert ff._pick_filing_for_period([tmp_path / "2018-04-02_historical_intel.md"], "FY2018") is None

    # 4) HK Meituan FY2019 profit phrasing & Tencent historical patterns
    meituan_txt = "\n".join([
        "綜合收益表",
        "截至12月31日止年度",
        "人民幣千元",
        "2019年 2018年",
        "毛利 32,320,388 15,104,958",
        "經營溢利╱（虧損） 2,679,860 (11,085,797)",
        "除所得稅前溢利╱（虧損） 2,762,388 (115,490,807)",
        "年內溢利╱（虧損） 2,236,165 (115,492,695)",
        "綜合財務狀況表",
        "於12月31日",
        "人民幣千元",
        "流動資產",
        "預付款項、押金及其他資產",
        "21",
        "9,591,157 9,064,945",
        "非流動資產",
        "預付款項、押金及其他資產",
        "21",
        "1,762,312 866,884",
        "流動負債",
        "借款 3,552,587 1,800,000",
        "貿易應付款項 6,766,253 5,340,963",
        "流動負債總額 36,592,563 31,825,056",
        "非流動負債",
        "借款 466,676 470,056",
        "負債總額 39,958,521 34,151,739",
        "附註16 無形資產",
        "於2019年12月31日，商譽賬面淨值為人民幣277億元。",
    ])
    doc_m = ff._compact(meituan_txt.splitlines())
    op_h, _ = ff._extract_one_field_from_doc(doc_m, "hk", "operating_profit", "m19.txt")
    tp_h, _ = ff._extract_one_field_from_doc(doc_m, "hk", "total_profit", "m19.txt")
    np_h, _ = ff._extract_one_field_from_doc(doc_m, "hk", "net_profit", "m19.txt")
    pp_h, _ = ff._extract_one_field_from_doc(doc_m, "hk", "prepayment", "m19.txt")
    sd_h, _ = ff._extract_one_field_from_doc(doc_m, "hk", "short_term_debt", "m19.txt")
    gw_h, _ = ff._extract_one_field_from_doc(doc_m, "hk", "goodwill", "m19.txt")
    assert op_h and op_h.value_mn == pytest.approx(2679.86)
    assert tp_h and tp_h.value_mn == pytest.approx(2762.388)
    assert np_h and np_h.value_mn == pytest.approx(2236.165)
    assert pp_h and pp_h.value_mn == pytest.approx(11353.469)
    assert sd_h and sd_h.value_mn == pytest.approx(3552.587)
    assert gw_h and gw_h.value_mn == pytest.approx(27700.0)

    tencent_txt = "\n".join([
        "綜合收益表",
        "人民幣百萬元",
        "財務成本淨額 2,908 1,955",
        "綜合財務狀況表",
        "人民幣百萬元",
        "固定資產 10,000 8,000",
        "綜合現金流量表",
        "人民幣百萬元",
        "購買物業、設備及器材、在建工程與投資物業 (12,000) (8,000)",
        "購買無形資產的付款╱預付款項 (15,000) (9,000)",
        "融資活動（耗用）／所得現金流量淨額 (500) 200",
        "附註12 每股盈利",
        "已發行普通股的加權平均數（百萬股計） 9,411 9,376",
    ])
    doc_t = ff._compact(tencent_txt.splitlines())
    fa_h, _ = ff._extract_one_field_from_doc(doc_t, "hk", "fixed_assets", "t17.txt")
    fe_h, _ = ff._extract_one_field_from_doc(doc_t, "hk", "finance_expense", "t17.txt")
    cx_h, _ = ff._extract_one_field_from_doc(doc_t, "hk", "capital_expenditure", "t17.txt")
    fc_h, _ = ff._extract_one_field_from_doc(doc_t, "hk", "financing_cash_flow", "t17.txt")
    ws_h, _ = ff._extract_one_field_from_doc(doc_t, "hk", "weighted_avg_shares", "t17.txt")
    assert fa_h and fa_h.value_mn == pytest.approx(10000.0)
    assert fe_h and fe_h.value_mn == pytest.approx(2908.0)
    assert cx_h and cx_h.value_mn == pytest.approx(27000.0)
    assert fc_h and fc_h.value_mn == pytest.approx(-500.0)
    assert ws_h and ws_h.value_mn == pytest.approx(9411_000_000.0)

    # 5) dossier_core L1.5 not misclassified as L1
    shared_scripts = Path(__file__).resolve().parents[2] / "invest-shared" / "scripts"
    if str(shared_scripts) not in sys.path:
        sys.path.insert(0, str(shared_scripts))
    import dossier_core as dc
    tr_file = tmp_path / "2016Q4_2016-10-25_transcript.md"
    tr_file.write_text("# usAAPL 2016Q4\n层级: L1.5\n---\nPrepared Remarks\nHello world.\n", encoding="utf-8")
    _, tr_meta = dc.extract_transcript_excerpts([tr_file], "FY2016")
    assert tr_meta["tier"] == "L1.5"


def test_ir_entry_allowed_as_of_non_calendar_us_annual_and_10q() -> None:
    import build_time_capsule as btc

    known_q1 = {"FY2016": "2016-10-26", "FY2017Q1": "2017-02-01"}
    # Non-12/31 US annual report must be blocked before filing date even within same calendar year
    assert not btc._ir_entry_allowed_as_of(
        Path("AAPL_苹果_2017_an.txt"),
        as_of="2017-02-06",
        market="us",
        fiscal_year_end="09-24",
        allowed_yrs=set(),
        known_disclosures=known_q1,
    )
    assert not btc._ir_entry_allowed_as_of(
        Path("AAPL_苹果_2017_an.txt"),
        as_of="2017-08-07",
        market="us",
        fiscal_year_end="09-24",
        allowed_yrs=set(),
        known_disclosures={"FY2016": "2016-10-26", "FY2017Q1": "2017-02-01", "FY2017Q2": "2017-05-03", "FY2017Q3": "2017-08-02"},
    )
    assert btc._ir_entry_allowed_as_of(
        Path("AAPL_苹果_2017_an.txt"),
        as_of="2017-11-06",
        market="us",
        fiscal_year_end="09-24",
        allowed_yrs=set(),
        known_disclosures={"FY2017": "2017-11-03"},
    )
    # Also blocked without known_disclosures via non-12/31 fallback (09-24 + 45d = 11-08)
    assert not btc._ir_entry_allowed_as_of(
        Path("AAPL_苹果_2017_an.txt"),
        as_of="2017-10-15",
        market="us",
        fiscal_year_end="09-24",
        allowed_yrs=set(),
        known_disclosures={},
    )
    # 10-Q ISO date is period_end, NOT filing date -> enforce filing lag
    assert not btc._ir_entry_allowed_as_of(
        Path("AAPL_苹果_2016-12-31_10q.txt"),
        as_of="2016-11-01",
        market="us",
        fiscal_year_end="09-24",
        allowed_yrs=set(),
        known_disclosures={},
    )
    assert not btc._ir_entry_allowed_as_of(
        Path("AAPL_苹果_2016-12-31_10q.txt"),
        as_of="2017-01-15",
        market="us",
        fiscal_year_end="09-24",
        allowed_yrs=set(),
        known_disclosures={},
    )
    assert btc._ir_entry_allowed_as_of(
        Path("AAPL_苹果_2016-12-31_10q.txt"),
        as_of="2017-02-06",
        market="us",
        fiscal_year_end="09-24",
        allowed_yrs=set(),
        known_disclosures=known_q1,
    )


def test_copy_filtered_ir_materials_governance_proxy_audit_exclusion_and_ex13(tmp_path: Path) -> None:
    import build_time_capsule as btc

    src_root = tmp_path / "src_ir"
    comp = src_root / "usIBM"
    comp.mkdir(parents=True)
    (comp / "2014-03-01_governance_proxy.md").write_text("# old proxy\n", encoding="utf-8")
    (comp / "2015-03-02_governance_proxy.md").write_text("# current proxy\n", encoding="utf-8")
    (comp / "2016-03-01_governance_proxy.md").write_text("# future proxy\n", encoding="utf-8")
    (comp / "2015-03-02_spoiler_audit.md").write_text("# internal audit never enter box\n", encoding="utf-8")
    (comp / "IBM_IBM_2014_2015-02-24_annual_ex13.txt").write_text("Annual Report to Stockholders\n", encoding="utf-8")

    out_ok = tmp_path / "cap_ok"
    copied_ok = btc._copy_filtered_ir_materials(
        ir_root=src_root,
        dir_name="usIBM",
        as_of="2015-03-02",
        out_dir=out_ok,
        market="us",
    )
    assert "2015-03-02_governance_proxy.md" in copied_ok
    assert "2014-03-01_governance_proxy.md" not in copied_ok
    assert "2016-03-01_governance_proxy.md" not in copied_ok
    assert "2015-03-02_spoiler_audit.md" not in copied_ok
    assert "IBM_IBM_2014_2015-02-24_annual_ex13.txt" in copied_ok

    out_early = tmp_path / "cap_early"
    copied_early = btc._copy_filtered_ir_materials(
        ir_root=src_root,
        dir_name="usIBM",
        as_of="2015-02-20",
        out_dir=out_early,
        market="us",
    )
    assert "IBM_IBM_2014_2015-02-24_annual_ex13.txt" not in copied_early
    assert "2014-03-01_governance_proxy.md" in copied_early
    assert "2015-03-02_governance_proxy.md" not in copied_early
    assert "2015-03-02_spoiler_audit.md" not in copied_early







