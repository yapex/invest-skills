"""Offline unit tests for Phase 2 market/financials/FX/calc providers."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from core.config import PipelineConfig
from core.engine import FallbackEngine
from core.protocol import BatchProvider, Envelope, Provider, SidecarProvider
from core.validator import check_envelope
from providers import (
    CalcFromRaw,
    FxDirectProvider,
    HithinkProvider,
    IfindMcpProvider,
    SecXbrlProvider,
    SinaQuote,
    SinaUsKline,
    TencentKline,
    TencentQt,
    WestockProvider,
)


def _make_config(tmp_path: Path, **overrides: Any) -> PipelineConfig:
    defaults: dict[str, Any] = {
        "ir_root": tmp_path / "ir",
        "db_root": tmp_path / "db",
        "cache_dir": tmp_path / "cache",
        "proxy": None,
        "hithink_api_key": "test-hithink-key",
        "ifind_api_key": "test-ifind-key",
        "sec_user_agent": "test-agent test@example.com",
    }
    defaults.update(overrides)
    return PipelineConfig(**defaults)


def _assert_valid_envelope(domain: str, env: Envelope) -> None:
    ok, errs = check_envelope(domain, env.to_dict())
    assert ok, f"Envelope failed check_envelope({domain!r}): {errs}"


# ---------------------------------------------------------------------------
# 1. WestockProvider
# ---------------------------------------------------------------------------


def test_westock_supports_and_fq_guard():
    provider = WestockProvider(runner=lambda args: "[]")
    assert isinstance(provider, Provider)
    assert isinstance(provider, BatchProvider)
    assert isinstance(provider, SidecarProvider)

    assert provider.supports("kline", "sh600519", fq="qfq") is True
    assert provider.supports("kline", "sh600519", fq="hfq") is True
    assert provider.supports("kline", "sh600519", fq="none") is False
    assert provider.supports("filings", "sh600519", kind="notice") is True
    assert provider.supports("filings", "sh600519", kind="report") is False
    assert provider.supports("fx", "fxUSDCNY") is False

    with pytest.raises(NotImplementedError):
        provider.fetch("kline", "sh600519", fq="none")


def test_westock_financials_retry_missing_and_hk_note():
    calls: list[list[str]] = []
    cashflow_attempts = {"n": 0}

    def fake_runner(args: list[str]) -> str:
        calls.append(args)
        stmt_type = args[args.index("--type") + 1]
        sym = args[1]
        if stmt_type == "income":
            return json.dumps(
                [
                    {
                        "_date": "2024-12-31",
                        "code": sym,
                        "OperatingIncome": 600_000_000_000,
                        "ProfitToShareholders": 150_000_000_000,
                        "CurrencyType": "港币",
                    }
                ]
            )
        if stmt_type == "balance":
            # Always missing even after 2 retries
            return "[]"
        if stmt_type == "cashflow":
            cashflow_attempts["n"] += 1
            if cashflow_attempts["n"] == 1:
                return "[]"  # Transient empty on first attempt
            return json.dumps(
                [{"_date": "2024-12-31", "code": sym, "CFO": 200_000_000_000}]
            )
        return "[]"

    provider = WestockProvider(runner=fake_runner)
    env = provider.fetch("financials", "00700.HK", years=5)
    _assert_valid_envelope("financials", env)
    assert env.symbol == "hk00700"
    assert env.ccy == "HKD"
    assert "income" in env.data and "cashflow" in env.data
    assert "balance" not in env.data
    assert cashflow_attempts["n"] == 2
    assert any("缺表 balance" in n for n in env.notes)
    assert any(
        "westock 港股按各期期末汇率折算为 HKD" in n for n in env.notes
    )


def test_westock_quote_sidecar_and_batch():
    batch_calls: list[list[str]] = []

    def fake_runner(args: list[str]) -> str:
        batch_calls.append(args)
        syms = args[1].split(",")
        if len(syms) == 1:
            # Single-symbol response has NO 'symbol' field
            return json.dumps(
                [
                    {"date": "2025-04-01", "open": 100.0, "high": 105.0, "low": 99.0, "last": 102.0},
                    {"date": "2025-04-02", "open": 102.0, "high": 108.0, "low": 101.0, "last": 107.1},
                ]
            )
        # Multi-symbol response carries 'symbol'
        out = []
        for idx, s in enumerate(syms):
            base = 50.0 + idx * 10
            out.append(
                {
                    "symbol": s,
                    "date": "2025-04-01",
                    "open": base,
                    "high": base + 2,
                    "low": base - 1,
                    "last": base,
                }
            )
            out.append(
                {
                    "symbol": s,
                    "date": "2025-04-02",
                    "open": base + 1,
                    "high": base + 3,
                    "low": base,
                    "last": base + 2,
                }
            )
        return json.dumps(out)

    provider = WestockProvider(runner=fake_runner)
    q_env, sidecars = provider.fetch_with_sidecars("quote", "sh600519")
    _assert_valid_envelope("quote", q_env)
    assert q_env.data["price"] == 107.1
    assert q_env.data["prev_close"] == 102.0
    assert q_env.data["change_pct"] == 5.0
    assert len(sidecars) == 1
    _assert_valid_envelope("kline", sidecars[0])
    assert sidecars[0].as_of == "2025-04-02"

    # Batch across mixed markets: splits into CN group (2 syms) and HK group (1 sym)
    batch_calls.clear()
    res = provider.fetch_many("quote", ["sh600519", "sz000858", "hk00700"])
    assert set(res.keys()) == {"sh600519", "sz000858", "hk00700"}
    assert len(batch_calls) == 2  # one call per market
    for env in res.values():
        _assert_valid_envelope("quote", env)
    batch_sidecars = provider.take_sidecars()
    assert len(batch_sidecars) == 3


def test_westock_research_rating_split_and_events_and_notice():
    def fake_runner(args: list[str]) -> str:
        cmd = args[0]
        if cmd == "rating":
            return json.dumps(
                [
                    {"ratingCnt": 42, "buyCnt": 35, "targetPriceAvg": 240.0},
                    {"month": "2025-03", "closePrice": 210.0, "targetPriceAvg": 238.0},
                    {"month": "2025-02", "closePrice": 205.0, "targetPriceAvg": 235.0},
                ]
            )
        if cmd == "notice":
            return json.dumps(
                [{"title": "2024 Annual Report", "time": "2025-03-20"}]
            )
        if cmd == "risk":
            return json.dumps([{"type": "pledge", "desc": "low risk"}])
        return "[]"

    provider = WestockProvider(runner=fake_runner)

    res_env = provider.fetch("research", "usAAPL")
    _assert_valid_envelope("research", res_env)
    assert isinstance(res_env.data["rating"], dict)
    assert res_env.data["rating"]["ratingCnt"] == 42
    assert len(res_env.data["rating_trend"]) == 2

    ev_env = provider.fetch("events", "sh600519")
    _assert_valid_envelope("events", ev_env)
    assert len(ev_env.data["risk_events"]) == 1
    assert len(ev_env.data["notices"]) == 1

    fil_env = provider.fetch("filings", "sh600519", kind="notice")
    _assert_valid_envelope("filings", fil_env)
    assert fil_env.data["kind"] == "notice_list"
    assert len(fil_env.data["items"]) == 1


def test_westock_resolve_cmd_prefers_global_bin_and_runtime_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    from providers import westock

    fake_bin = tmp_path / "westock-data-skillhub"
    fake_bin.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    fake_bin.chmod(0o755)

    # 1. WESTOCK_CMD unset + global binary on PATH -> prefers global bin before cache/npx
    monkeypatch.delenv("WESTOCK_CMD", raising=False)
    monkeypatch.setattr(
        westock.shutil,
        "which",
        lambda name: str(fake_bin) if name == "westock-data-skillhub" else None,
    )
    monkeypatch.setattr(
        westock,
        "_find_cached_westock_bin",
        lambda: (_ for _ in ()).throw(AssertionError("should not probe npx cache when global bin exists")),
    )
    assert westock._resolve_cmd() == [str(fake_bin)]
    assert westock.westock_runtime_status() == {"available": True, "cmd": [str(fake_bin)]}

    # 2. WESTOCK_CMD points to nonexistent path -> honored as-is, available is False
    missing_cmd = "/nonexistent/westock-data-skillhub"
    monkeypatch.setenv("WESTOCK_CMD", missing_cmd)
    monkeypatch.setattr(westock.shutil, "which", lambda _name: None)
    assert westock._resolve_cmd() == [missing_cmd]
    status_missing = westock.westock_runtime_status()
    assert status_missing["available"] is False
    assert status_missing["cmd"] == [missing_cmd]

    # 3. WESTOCK_CMD unset, no global bin, no npx, no cache -> falls back to npx, available is False
    monkeypatch.delenv("WESTOCK_CMD", raising=False)
    monkeypatch.setattr(westock.shutil, "which", lambda _name: None)
    monkeypatch.setattr(westock, "_find_cached_westock_bin", lambda: None)
    status_absent = westock.westock_runtime_status()
    assert status_absent["available"] is False
    assert status_absent["cmd"][0] == "npx"


# ---------------------------------------------------------------------------
# 2. HithinkProvider
# ---------------------------------------------------------------------------


def test_hithink_financials_kline_quote_and_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _make_config(tmp_path)
    provider = HithinkProvider(config=cfg)
    assert provider.supports("financials", "sh600519") is True
    assert provider.supports("financials", "hk00700") is False
    assert provider.supports("kline", "sz000858", fq="none") is True

    captured_proxy_flags: list[bool] = []

    def fake_http_get(url: str, **kwargs: Any) -> str:
        captured_proxy_flags.append(bool(kwargs.get("use_proxy")))
        assert kwargs["headers"]["X-api-key"] == "test-hithink-key"
        if "income-statements" in url:
            return json.dumps(
                {
                    "code": 0,
                    "data": {
                        "item": [
                            {
                                "period_end_ms": 1735603200000,  # 2024-12-31
                                "operating_income": 170_000_000_000,
                                "operating_costs": 14_000_000_000,
                                "parent_holder_net_profit": 86_000_000_000,
                            }
                        ]
                    },
                }
            )
        if "balance-sheets" in url:
            return json.dumps(
                {
                    "code": 0,
                    "data": {
                        "item": [
                            {
                                "period_end_ms": 1735603200000,
                                "assets_total": 290_000_000_000,
                                "total_debt": 55_000_000_000,
                                "holder_equity_total": 235_000_000_000,
                            }
                        ]
                    },
                }
            )
        if "cash-flow-statements" in url:
            return json.dumps(
                {
                    "code": 0,
                    "data": {
                        "item": [
                            {
                                "period_end_ms": 1735603200000,
                                "act_cash_flow_net": 92_000_000_000,
                            }
                        ]
                    },
                }
            )
        if "prices/historical" in url:
            return json.dumps(
                {
                    "code": 0,
                    "data": {
                        "item": [
                            {
                                "date_ms": 1743465600000,  # 2025-04-01
                                "open_price": 1500.0,
                                "close_price": 1520.0,
                                "high_price": 1530.0,
                                "low_price": 1495.0,
                                "volume": 20000,
                                "turnover": 30400000.0,
                            },
                            {
                                "date_ms": 1743552000000,  # 2025-04-02
                                "open_price": 1525.0,
                                "close_price": 1550.4,
                                "high_price": 1560.0,
                                "low_price": 1520.0,
                                "volume": 25000,
                                "turnover": 38760000.0,
                            },
                        ]
                    },
                }
            )
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr("providers.hithink.http_get", fake_http_get)

    fin_env = provider.fetch("financials", "600519", years=2)
    _assert_valid_envelope("financials", fin_env)
    inc_row = fin_env.data["income"][0]
    assert inc_row["OperatingRevenue"] == 170_000_000_000
    assert "TotalOperatingRevenue" not in inc_row
    assert any("OperatingRevenue" in n for n in fin_env.notes)

    k_env = provider.fetch("kline", "sh600519", start="2010-01-01", end="2025-04-02", fq="none")
    _assert_valid_envelope("kline", k_env)
    assert k_env.data["bars"][0]["date"] > k_env.data["bars"][1]["date"]

    q_env = provider.fetch("quote", "sh600519")
    _assert_valid_envelope("quote", q_env)
    assert q_env.data["price"] == 1550.4
    assert all(flag is False for flag in captured_proxy_flags)

    # 4001 / 5xxx raise RuntimeError
    monkeypatch.setattr(
        "providers.hithink.http_get",
        lambda url, **kw: json.dumps({"code": 4001, "msg": "rate limit"}),
    )
    with pytest.raises(RuntimeError, match="4001"):
        provider.fetch("quote", "sh600519")

    monkeypatch.setattr(
        "providers.hithink.http_get",
        lambda url, **kw: json.dumps({"code": 5002, "msg": "server err"}),
    )
    with pytest.raises(RuntimeError, match="5002"):
        provider.fetch("quote", "sh600519")


# ---------------------------------------------------------------------------
# 3. IfindMcpProvider
# ---------------------------------------------------------------------------


def test_ifind_mcp_hk_code_units_placeholder_and_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _make_config(tmp_path)
    provider = IfindMcpProvider(config=cfg, sleep_fn=lambda _: None)
    assert provider.supports("kline", "hk00700", fq="none") is True
    assert provider.supports("kline", "hk00700", fq="qfq") is False
    assert provider.supports("kline", "sh600519", fq="none") is False

    queries_seen: list[str] = []
    call_count = {"n": 0}

    md_table = "\n".join(
        [
            "| 日期 | 开盘价（港元） | 最高价(港元) | 最低价(港元) | 收盘价（单位：港元） | 成交量(股) |",
            "| --- | --- | --- | --- | --- | --- |",
            "| 20250401 | 400.0 | 410.0 | 398.0 | 405.0 | 1234.5万 |",
            "| 20250402 | -- | -- | -- | 405.0 | -- |",  # non-trading placeholder
            "| 20250403 | 406.0 | 415.0 | 404.0 | 413.1 | 0.25亿 |",
        ]
    )

    def fake_post_json(url: str, payload: Any = None, **kwargs: Any) -> dict[str, Any]:
        if payload["method"] == "initialize":
            return {"jsonrpc": "2.0", "id": 1, "result": {}}
        query = payload["params"]["arguments"]["query"]
        queries_seen.append(query)
        call_count["n"] += 1
        if call_count["n"] == 1:
            # First attempt returns empty -> triggers in-place retry
            return {
                "jsonrpc": "2.0",
                "id": 2,
                "result": {"content": [{"text": json.dumps({"code": 1, "data": {"answer": ""}})}]},
            }
        return {
            "jsonrpc": "2.0",
            "id": 2,
            "result": {"content": [{"text": json.dumps({"code": 1, "data": {"answer": md_table}})}]},
        }

    monkeypatch.setattr("providers.ifind_mcp.http_post_json", fake_post_json)

    k_env = provider.fetch("kline", "hk00700", start="2025-04-01", end="2025-04-03", fq="none")
    _assert_valid_envelope("kline", k_env)
    assert call_count["n"] == 2
    assert queries_seen[0].startswith("0700.HK20250401至20250403")
    bars = k_env.data["bars"]
    assert len(bars) == 2  # placeholder 20250402 stripped
    assert bars[0]["date"] == "2025-04-03"
    assert bars[0]["volume"] == 25_000_000.0
    assert bars[1]["date"] == "2025-04-01"
    assert bars[1]["volume"] == 12_345_000.0

    q_env = provider.fetch("quote", "hk00700")
    _assert_valid_envelope("quote", q_env)
    assert q_env.data["price"] == 413.1
    assert q_env.data["prev_close"] == 405.0
    assert q_env.data["change_pct"] == 2.0


# ---------------------------------------------------------------------------
# 4. SecXbrlProvider
# ---------------------------------------------------------------------------


def test_sec_xbrl_us_gaap_deep_history_dedup_and_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _make_config(tmp_path, proxy="http://127.0.0.1:7890")
    provider = SecXbrlProvider(config=cfg)
    assert provider.supports("financials", "usAAPL") is True
    assert provider.supports("financials", "sh600519") is False
    assert provider.supports("quote", "usAAPL") is False

    tickers_payload = {
        "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
        "1": {"cik_str": 1067983, "ticker": "BRK-B", "title": "Berkshire Hathaway"},
    }

    # Build 11 years of annual revenue switching tags (SalesRevenueNet -> RevenueFromContract...)
    old_rev = []
    new_rev = []
    net_inc = []
    assets = []
    liab = []
    equity = []
    ocf = []
    capex = []

    for yr in range(2014, 2025):
        start = f"{yr - 1}-10-01"
        end = f"{yr}-09-28"
        filed = f"{yr}-11-01"
        rev_val = (180 + (yr - 2014) * 20) * 1_000_000_000
        if yr <= 2018:
            old_rev.append(
                {
                    "start": start,
                    "end": end,
                    "val": rev_val,
                    "form": "10-K",
                    "filed": filed,
                    "fy": yr,
                    "fp": "FY",
                    "frame": f"CY{yr}",
                }
            )
        else:
            new_rev.append(
                {
                    "start": start,
                    "end": end,
                    "val": rev_val,
                    "form": "10-K",
                    "filed": filed,
                    "fy": yr,
                    "fp": "FY",
                    "frame": f"CY{yr}",
                }
            )
        net_inc.append(
            {
                "start": start,
                "end": end,
                "val": rev_val * 0.25,
                "form": "10-K",
                "filed": filed,
                "fy": yr,
                "fp": "FY",
            }
        )
        assets.append({"end": end, "val": 350_000_000_000, "form": "10-K", "filed": filed, "fy": yr, "fp": "FY"})
        liab.append({"end": end, "val": 280_000_000_000, "form": "10-K", "filed": filed, "fy": yr, "fp": "FY"})
        equity.append({"end": end, "val": 70_000_000_000, "form": "10-K", "filed": filed, "fy": yr, "fp": "FY"})
        ocf.append({"start": start, "end": end, "val": rev_val * 0.30, "form": "10-K", "filed": filed, "fy": yr, "fp": "FY"})
        capex.append({"start": start, "end": end, "val": 10_000_000_000, "form": "10-K", "filed": filed, "fy": yr, "fp": "FY"})

    # Add a newer restated filing for FY2023 revenue -> must win by latest filed date
    new_rev.append(
        {
            "start": "2022-10-01",
            "end": "2023-09-28",
            "val": 383_285_000_000,
            "form": "10-K",
            "filed": "2024-11-01",
            "fy": 2024,
            "fp": "FY",
        }
    )
    # Add a 10-Q single quarter
    new_rev.append(
        {
            "start": "2024-09-29",
            "end": "2024-12-28",
            "val": 124_300_000_000,
            "form": "10-Q",
            "filed": "2025-01-31",
            "fy": 2025,
            "fp": "Q1",
            "frame": "CY2024Q4",
        }
    )

    facts_payload = {
        "entityName": "Apple Inc.",
        "facts": {
            "us-gaap": {
                "SalesRevenueNet": {"units": {"USD": old_rev}},
                "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": new_rev}},
                "NetIncomeLoss": {"units": {"USD": net_inc}},
                "EarningsPerShareDiluted": {
                    "units": {
                        "USD/shares": [
                            {
                                "start": "2023-10-01",
                                "end": "2024-09-28",
                                "val": 6.08,
                                "form": "10-K",
                                "filed": "2024-11-01",
                                "fy": 2024,
                                "fp": "FY",
                            }
                        ]
                    }
                },
                "Assets": {"units": {"USD": assets}},
                "Liabilities": {"units": {"USD": liab}},
                "StockholdersEquity": {"units": {"USD": equity}},
                "LongTermDebtNoncurrent": {
                    "units": {
                        "USD": [
                            {"end": "2024-09-28", "val": 85_000_000_000, "form": "10-K", "filed": "2024-11-01", "fy": 2024, "fp": "FY"}
                        ]
                    }
                },
                "ShortTermBorrowings": {
                    "units": {
                        "USD": [
                            {"end": "2024-09-28", "val": 10_000_000_000, "form": "10-K", "filed": "2024-11-01", "fy": 2024, "fp": "FY"}
                        ]
                    }
                },
                "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": ocf}},
                "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": capex}},
            },
            "dei": {
                "EntityCommonStockSharesOutstanding": {
                    "units": {
                        "shares": [
                            {"end": "2024-09-28", "val": 15_115_823_000, "form": "10-K", "filed": "2024-11-01", "fy": 2024, "fp": "FY"}
                        ]
                    }
                }
            },
        },
    }

    fetched_urls: list[str] = []

    def fake_http_get(url: str, **kwargs: Any) -> str:
        fetched_urls.append(url)
        assert kwargs["headers"]["User-Agent"] == "test-agent test@example.com"
        assert kwargs["use_proxy"] is True
        assert kwargs["proxy"] == "http://127.0.0.1:7890"
        if "company_tickers.json" in url:
            return json.dumps(tickers_payload)
        if "CIK0000320193.json" in url:
            return json.dumps(facts_payload)
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr("providers.sec_xbrl.http_get", fake_http_get)

    env = provider.fetch("financials", "AAPL", years=12)
    _assert_valid_envelope("financials", env)
    assert env.ccy == "USD"
    assert (cfg.cache_dir / "sec_company_tickers.json").is_file()

    # Check 11 annual rows + 1 quarterly row
    inc_rows = env.data["income"]
    fy_rows = [r for r in inc_rows if r["fp"] == "FY"]
    q_rows = [r for r in inc_rows if r["fp"] != "FY"]
    assert len(fy_rows) == 11
    assert len(q_rows) == 1
    assert q_rows[0]["_date"] == "2024-12-28"
    assert q_rows[0]["form"] == "10-Q"

    # Check restated FY2023 value won by newer filed date
    fy2023 = next(r for r in fy_rows if r["_date"] == "2023-09-28")
    assert fy2023["Revenue"] == 383_285_000_000
    assert fy2023["filed"] == "2024-11-01"

    # Check tag switch stitched 2014 (SalesRevenueNet) seamlessly
    fy2014 = next(r for r in fy_rows if r["_date"] == "2014-09-28")
    assert fy2014["Revenue"] == 180_000_000_000

    # Check derived TotalDebt and dei shares on 2024 balance row
    bal2024 = next(r for r in env.data["balance"] if r["_date"] == "2024-09-28")
    assert bal2024["TotalDebt"] == 95_000_000_000.0
    assert bal2024["CommonSharesOutstanding"] == 15_115_823_000.0

    # Check BRK.B dot->dash CIK resolution uses cached ticker file without refetching
    provider2 = SecXbrlProvider(config=cfg)
    assert provider2.resolve_cik("usBRK.B") == "0001067983"
    assert len([u for u in fetched_urls if "company_tickers.json" in u]) == 1


def test_sec_xbrl_ifrs_20f_support(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _make_config(tmp_path)
    cache_path = cfg.cache_dir / "sec_company_tickers.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps({"0": {"cik_str": 1577552, "ticker": "BABA", "title": "Alibaba"}}),
        encoding="utf-8",
    )

    ifrs_payload = {
        "entityName": "Alibaba Group Holding Ltd",
        "facts": {
            "ifrs-full": {
                "Revenue": {
                    "units": {
                        "CNY": [
                            {
                                "start": "2023-04-01",
                                "end": "2024-03-31",
                                "val": 941_168_000_000,
                                "form": "20-F",
                                "filed": "2024-05-23",
                                "fy": 2024,
                                "fp": "FY",
                            }
                        ]
                    }
                },
                "ProfitLossAttributableToOwnersOfParent": {
                    "units": {
                        "CNY": [
                            {
                                "start": "2023-04-01",
                                "end": "2024-03-31",
                                "val": 79_741_000_000,
                                "form": "20-F",
                                "filed": "2024-05-23",
                                "fy": 2024,
                                "fp": "FY",
                            }
                        ]
                    }
                },
            }
        },
    }

    monkeypatch.setattr("providers.sec_xbrl.http_get", lambda url, **kw: json.dumps(ifrs_payload))
    provider = SecXbrlProvider(config=cfg)
    env = provider.fetch("financials", "usBABA")
    _assert_valid_envelope("financials", env)
    assert env.ccy == "CNY"
    assert env.data["income"][0]["Revenue"] == 941_168_000_000.0
    assert env.data["income"][0]["form"] == "20-F"


# ---------------------------------------------------------------------------
# 5. TencentKline & SinaUsKline
# ---------------------------------------------------------------------------


def test_tencent_kline_pagination_and_descending(monkeypatch: pytest.MonkeyPatch):
    provider = TencentKline()
    assert provider.supports("kline", "sh600519", fq="none") is True
    assert provider.supports("kline", "hk00700", fq="qfq") is True
    assert provider.supports("kline", "usAAPL", fq="none") is False

    # Override MAX_COUNT to 2 to verify multi-page end-decrement pagination
    monkeypatch.setattr("providers.tencent_kline.MAX_COUNT", 2)

    page_calls: list[str] = []

    def fake_http_get(url: str, **kwargs: Any) -> str:
        assert kwargs["use_proxy"] is False
        param = kwargs["params"]["param"]
        page_calls.append(param)
        if "2025-04-04" in param:
            rows = [
                ["2025-04-03", "103", "104", "105", "102", "1000", "104000"],
                ["2025-04-04", "104", "106", "107", "103", "1200", "127200"],
            ]
        else:
            rows = [
                ["2025-04-01", "100", "102", "103", "99", "900", "91800"],
                ["2025-04-02", "102", "103", "104", "101", "950", "97850"],
            ]
        return json.dumps({"data": {"sh600519": {"day": rows}}})

    monkeypatch.setattr("providers.tencent_kline.http_get", fake_http_get)

    env = provider.fetch("kline", "sh600519", start="2025-04-01", end="2025-04-04", fq="none")
    _assert_valid_envelope("kline", env)
    assert len(page_calls) == 2
    dates = [b["date"] for b in env.data["bars"]]
    assert dates == ["2025-04-04", "2025-04-03", "2025-04-02", "2025-04-01"]
    assert env.as_of == "2025-04-04"


def test_sina_us_kline_jsonp_and_filters(monkeypatch: pytest.MonkeyPatch):
    provider = SinaUsKline()
    assert provider.supports("kline", "usAAPL", fq="none") is True
    assert provider.supports("kline", "usAAPL", fq="qfq") is False
    assert provider.supports("kline", "sh600519", fq="none") is False

    jsonp = '/*comment*/ var _X_=([{"d":"2025-03-31","o":"210","h":"215","l":"209","c":"212","v":"1000"},{"d":"2025-04-01","o":"212","h":"218","l":"211","c":"217","v":"1500"},{"d":"2025-04-02","o":"217","h":"220","l":"216","c":"219","v":"1200"}]);'

    def fake_http_get(url: str, **kwargs: Any) -> str:
        assert kwargs["use_proxy"] is False
        assert kwargs["params"]["symbol"] == "AAPL"
        return jsonp

    monkeypatch.setattr("providers.sina_us_kline.http_get", fake_http_get)

    env = provider.fetch("kline", "usAAPL", start="2025-04-01", end="2025-04-02", fq="none")
    _assert_valid_envelope("kline", env)
    assert [b["date"] for b in env.data["bars"]] == ["2025-04-02", "2025-04-01"]
    assert env.as_of == "2025-04-02"
    assert env.ccy == "USD"


# ---------------------------------------------------------------------------
# 6. TencentQt & SinaQuote
# ---------------------------------------------------------------------------


def test_quote_direct_tencent_and_sina(monkeypatch: pytest.MonkeyPatch):
    tqt = TencentQt()
    sq = SinaQuote()
    assert tqt.supports("quote", "hk00700") is True
    assert tqt.supports("quote", "usAAPL") is False
    assert sq.supports("quote", "usAAPL") is True
    assert sq.supports("quote", "sh600519") is False

    # Build a 50-field Tencent quote payload with market_cap at index 44
    fields = ["0"] * 52
    fields[1] = "腾讯控股"
    fields[3] = "410.0"
    fields[4] = "400.0"
    fields[5] = "402.0"
    fields[33] = "415.0"
    fields[34] = "399.0"
    fields[37] = "9999999"  # volume, NOT market cap
    fields[39] = "21.5"
    fields[44] = "38500.5"  # market cap
    tencent_raw = f'v_hk00700="{"~".join(fields)}";'

    sina_fields = ["0"] * 36
    sina_fields[0] = "苹果"
    sina_fields[1] = "225.5"
    sina_fields[2] = "1.25"
    sina_fields[4] = "223.0"
    sina_fields[5] = "226.0"
    sina_fields[6] = "222.5"
    sina_fields[12] = "3400000000000"
    sina_fields[13] = "6.50"
    sina_fields[14] = "34.69"
    sina_raw = f'var hq_str_gb_aapl="{",".join(sina_fields)}";'

    def fake_http_get(url: str, **kwargs: Any) -> str:
        assert kwargs["use_proxy"] is False
        assert kwargs["encoding"] == "gbk"
        if "qt.gtimg.cn" in url:
            return tencent_raw
        if "hq.sinajs.cn" in url:
            return sina_raw
        raise AssertionError(url)

    monkeypatch.setattr("providers.quote_direct.http_get", fake_http_get)

    hk_env = tqt.fetch("quote", "hk00700")
    _assert_valid_envelope("quote", hk_env)
    assert hk_env.data["price"] == 410.0
    assert hk_env.data["market_cap"] == 38500.5
    assert hk_env.data["change_pct"] == 2.5
    assert hk_env.ccy == "HKD"

    us_env = sq.fetch("quote", "usAAPL")
    _assert_valid_envelope("quote", us_env)
    assert us_env.data["price"] == 225.5
    assert us_env.data["pe_ttm"] == 34.69
    assert us_env.data["market_cap"] == 3_400_000_000_000.0
    assert us_env.ccy == "USD"


# ---------------------------------------------------------------------------
# 7. FxDirectProvider
# ---------------------------------------------------------------------------


def test_fx_direct_ccpr_jpy_sina_fallback_and_rates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg = _make_config(tmp_path, proxy="http://127.0.0.1:7890")
    provider = FxDirectProvider(config=cfg)
    assert provider.supports("fx", "fxUSDCNY") is True
    assert provider.supports("fx", "fxJPYCNY") is True
    assert provider.supports("fx", "fxUS10Y") is True
    assert provider.supports("fx", "fxCN10Y") is True
    assert provider.supports("fx", "sh600519") is False

    ccpr_json = json.dumps(
        {
            "data": {"lastDate": "2025-04-02 09:15"},
            "records": [
                {"vrtEName": "USD/CNY", "price": "7.1850"},
                {"vrtEName": "100JPY/CNY", "price": "4.8200"},
            ],
        }
    )
    sina_hkd = 'var hq_str_fx_shkdcny="09:15:00,0.9235,0,0,0,0,0,0,0.9240,2025-04-02";'
    us10y_csv = "Date,1 Mo,10 Yr,30 Yr\n04/01/2025,4.30,4.18,4.52\n04/02/2025,4.31,4.25,4.55\n"
    cn10y_json = json.dumps(
        {
            "data": {"endDateCN": "2025-04-02"},
            "records": [
                {"yearTermStr": "5.0", "maturityYieldStr": "1.65"},
                {"yearTermStr": "10.0", "maturityYieldStr": "1.81", "newDateValueCN": "2025-04-02"},
            ],
        }
    )

    def fake_http_get(url: str, **kwargs: Any) -> str:
        if "ccpr.json" in url:
            assert kwargs["use_proxy"] is False
            return ccpr_json
        if "hq.sinajs.cn" in url:
            assert kwargs["use_proxy"] is False
            return sina_hkd
        if "home.treasury.gov" in url:
            assert kwargs["use_proxy"] is True
            assert kwargs["proxy"] == "http://127.0.0.1:7890"
            return us10y_csv
        if "ClsYldCurvHis" in url:
            assert kwargs["use_proxy"] is False
            return cn10y_json
        raise AssertionError(url)

    monkeypatch.setattr("providers.fx_direct.http_get", fake_http_get)

    usd_env = provider.fetch("fx", "fxUSDCNY")
    _assert_valid_envelope("fx", usd_env)
    assert usd_env.data["rate"] == 7.185

    jpy_env = provider.fetch("fx", "fxJPYCNY")
    _assert_valid_envelope("fx", jpy_env)
    assert jpy_env.data["rate"] == 0.0482

    # HKDCNY absent in ccpr_json -> falls back to Sina FX
    hkd_env = provider.fetch("fx", "fxHKDCNY")
    _assert_valid_envelope("fx", hkd_env)
    assert hkd_env.data["rate"] == 0.924
    assert any("新浪外汇" in n for n in hkd_env.notes)

    us10y_env = provider.fetch("fx", "fxUS10Y")
    _assert_valid_envelope("fx", us10y_env)
    assert us10y_env.data["rate"] == 4.25
    assert us10y_env.as_of == "2025-04-02"

    cn10y_env = provider.fetch("fx", "fxCN10Y")
    _assert_valid_envelope("fx", cn10y_env)
    assert cn10y_env.data["rate"] == 1.81


# ---------------------------------------------------------------------------
# 8. CalcFromRaw (CN annual + US quarterly aggregation + non-12-31 FY)
# ---------------------------------------------------------------------------


class _StubFinancialsProvider:
    name = "westock"

    def __init__(self, payloads: dict[str, Envelope]) -> None:
        self._payloads = payloads

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        return self._payloads[symbol]


def test_calc_from_raw_cn_and_us_quarterly_non_calendar_fy():
    cn_fin = Envelope(
        domain="financials",
        symbol="sh600519",
        provider="westock",
        as_of="2024-12-31",
        ccy="CNY",
        data={
            "income": [
                {
                    "_date": "2024-12-31",
                    "TotalOperatingRevenue": 174_000.0,
                    "OperatingCost": 14_000.0,
                    "NPParentCompanyOwners": 86_000.0,
                },
                {
                    "_date": "2023-12-31",
                    "TotalOperatingRevenue": 150_000.0,
                    "OperatingCost": 12_000.0,
                    "NPParentCompanyOwners": 74_700.0,
                },
            ],
            "balance": [
                {
                    "_date": "2024-12-31",
                    "TotalShareholderEquity": 235_000.0,
                    "TotalLiability": 55_000.0,
                    "TotalAssets": 290_000.0,
                },
                {
                    "_date": "2023-12-31",
                    "TotalShareholderEquity": 215_000.0,
                    "TotalLiability": 50_000.0,
                    "TotalAssets": 265_000.0,
                },
            ],
            "cashflow": [
                {"_date": "2024-12-31", "NetOperateCashFlow": 92_000.0},
                {"_date": "2023-12-31", "NetOperateCashFlow": 66_000.0},
            ],
        },
    )

    # US stock with non-12-31 fiscal year (09-30) and quarterly-only income rows
    us_fin = Envelope(
        domain="financials",
        symbol="usAAPL",
        provider="westock",
        as_of="2024-09-30",
        ccy="USD",
        data={
            "income": [
                {"_date": "2024-09-30", "Sales_Q": 100.0, "NetIncome_Q": 25.0, "GrossMargin_Q": 46.0},
                {"_date": "2024-06-30", "Sales_Q": 90.0, "NetIncome_Q": 22.0, "GrossMargin_Q": 46.0},
                {"_date": "2024-03-31", "Sales_Q": 95.0, "NetIncome_Q": 23.0, "GrossMargin_Q": 46.0},
                {"_date": "2023-12-31", "Sales_Q": 115.0, "NetIncome_Q": 30.0, "GrossMargin_Q": 46.0},
                {"_date": "2023-09-30", "Sales_Q": 90.0, "NetIncome_Q": 22.0, "GrossMargin_Q": 44.0},
                {"_date": "2023-06-30", "Sales_Q": 85.0, "NetIncome_Q": 20.0, "GrossMargin_Q": 44.0},
                {"_date": "2023-03-31", "Sales_Q": 95.0, "NetIncome_Q": 24.0, "GrossMargin_Q": 44.0},
                {"_date": "2022-12-31", "Sales_Q": 110.0, "NetIncome_Q": 29.0, "GrossMargin_Q": 44.0},
            ],
            "balance": [
                {"_date": "2024-09-30", "TotalShareholderEquity": 60.0, "TotalLiability": 300.0, "TotalAssets": 360.0},
                {"_date": "2023-09-30", "TotalShareholderEquity": 62.0, "TotalLiability": 290.0, "TotalAssets": 352.0},
            ],
            "cashflow": [
                {"_date": "2024-09-30", "NetOperateCashFlow": 118.0},
                {"_date": "2023-09-30", "NetOperateCashFlow": 110.0},
            ],
        },
    )

    stub = _StubFinancialsProvider({"sh600519": cn_fin, "usAAPL": us_fin})
    engine = FallbackEngine(
        providers={"westock": stub},
        domain_chains={"financials": ["westock"]},
    )
    calc = CalcFromRaw(engine)
    assert calc.supports("derived", "sh600519") is True
    assert calc.supports("quote", "sh600519") is False

    cn_env = calc.fetch("derived", "sh600519", years=5)
    _assert_valid_envelope("derived", cn_env)
    row_2024 = cn_env.data["annual"][-1]
    assert row_2024["year"] == "2024"
    assert row_2024["revenue"] == 174_000.0
    assert row_2024["revenue_yoy"] == 16.0
    assert row_2024["gross_margin"] == 91.95
    assert row_2024["ocf_to_np"] == 1.07

    us_env = calc.fetch("derived", "usAAPL", years=5)
    _assert_valid_envelope("derived", us_env)
    assert len(us_env.data["annual"]) == 2
    us_2024 = us_env.data["annual"][-1]
    assert us_2024["year"] == "2024"
    assert us_2024["revenue"] == 400.0
    assert us_2024["parent_net_profit"] == 100.0
    assert us_2024["gross_margin"] == 46.0
    assert any("4 季单季行累加" in n for n in us_env.notes)


# ---------------------------------------------------------------------------
# 9. Hard constraint hygiene check (no acorn, no local paths)
# ---------------------------------------------------------------------------


def test_providers_hygiene_no_forbidden_tokens():
    providers_dir = Path(__file__).resolve().parents[1] / "scripts" / "providers"
    forbidden = ("acorn", "/Users/", "/home/", "yapex-skills", ".hermes", ".workbuddy")
    checked = 0
    for py_file in sorted(providers_dir.glob("*.py")):
        content = py_file.read_text(encoding="utf-8")
        checked += 1
        for token in forbidden:
            assert token not in content, f"Forbidden token {token!r} found in {py_file.name}"
    assert checked >= 10


def test_ifind_4001_no_proxy_retry_hithink_no_redirect_and_sec_xbrl_ticker_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    import providers.hithink as hithink_mod
    import providers.ifind_mcp as ifind_mod
    import providers.sec_xbrl as sec_xbrl_mod

    # 1) ifind_mcp 4001 限流不回退代理重试
    cfg_proxy = _make_config(tmp_path, proxy="http://127.0.0.1:7890")
    ifind_prov = IfindMcpProvider(config=cfg_proxy, sleep_fn=lambda _: None)
    post_calls: list[bool] = []

    def fake_ifind_post(payload: dict[str, Any], token: str, *, use_proxy: bool) -> dict[str, Any]:
        if payload["method"] == "initialize":
            return {"jsonrpc": "2.0", "id": 1, "result": {}}
        post_calls.append(use_proxy)
        return {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"text": json.dumps({"code": 4001})}]}}

    monkeypatch.setattr(ifind_prov, "_post", fake_ifind_post)
    with pytest.raises(RuntimeError, match="4001"):
        ifind_prov.fetch("quote", "hk00700")
    assert post_calls == [False], post_calls

    # 2) hithink 显式传 follow_redirects=False，防 X-api-key 随重定向泄漏
    ht_prov = HithinkProvider(config=_make_config(tmp_path))
    ht_kwargs: list[dict[str, Any]] = []

    def fake_ht_get(url: str, **kwargs: Any) -> str:
        ht_kwargs.append(dict(kwargs))
        return json.dumps({"code": 0, "data": {}})

    monkeypatch.setattr(hithink_mod, "http_get", fake_ht_get)
    ht_prov._get("/quote", {"code": "600519"})
    assert ht_kwargs and ht_kwargs[0].get("follow_redirects") is False

    # 3) sec_xbrl 多线程并发 _load_ticker_map 只发 1 次 HTTP
    xb_prov = SecXbrlProvider(config=cfg_proxy)
    xb_calls = {"n": 0}
    xb_lock = threading.Lock()
    barrier = threading.Barrier(4)

    def fake_xb_get(url: str, **kwargs: Any) -> str:
        with xb_lock:
            xb_calls["n"] += 1
        return json.dumps({"0": {"cik_str": 320193, "ticker": "AAPL"}})

    monkeypatch.setattr(sec_xbrl_mod, "http_get", fake_xb_get)
    out_maps: list[dict[str, str]] = []

    def _worker() -> None:
        barrier.wait()
        out_maps.append(xb_prov._load_ticker_map())

    ts = [threading.Thread(target=_worker) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert xb_calls["n"] == 1
    assert all(m.get("AAPL") == "0000320193" for m in out_maps)

