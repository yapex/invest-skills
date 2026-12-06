"""Offline unit tests for data-pipeline core engine and storage adapters."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Sequence

import httpx
import pymupdf
import pytest

from core.cache import DiskCache
from core.config import DEFAULT_SEC_USER_AGENT, load_config
from core.engine import RETRY_BACKOFF, FallbackEngine
from core.protocol import BatchProvider, CallerError, Envelope, Provider, SidecarProvider
from core.symbols import bare_code, canonical_symbol, default_currency, market_code, market_zh
from core.validator import check_envelope
from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore


# ---------------------------------------------------------------------------
# 1. Config tests
# ---------------------------------------------------------------------------


def test_config_defaults_and_file_fallbacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for env_key in (
        "IR_MATERIALS",
        "INVEST_DB_ROOT",
        "DATA_PIPELINE_CACHE_DIR",
        "LOCAL_PROXY",
        "HITHINK_FINANCE_API_KEY",
        "MCP_HEXIN_IFIND_GLOBAL_STOCK_API_KEY",
        "SEC_USER_AGENT",
    ):
        monkeypatch.delenv(env_key, raising=False)

    # Without config files
    cfg = load_config()
    assert cfg.ir_root == tmp_path / "workspace" / "ir-materials"
    assert cfg.db_root == tmp_path / "workspace" / "invest-db"
    assert cfg.cache_dir == tmp_path / ".cache" / "invest_data"
    assert cfg.proxy is None
    assert cfg.hithink_api_key is None
    assert cfg.ifind_api_key is None
    assert cfg.sec_user_agent == DEFAULT_SEC_USER_AGENT

    # With local-proxy and credentials.env files
    (tmp_path / ".config").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".config" / "local-proxy").write_text("http://127.0.0.1:7890\n", encoding="utf-8")
    creds_dir = tmp_path / ".config" / "invest"
    creds_dir.mkdir(parents=True, exist_ok=True)
    (creds_dir / "credentials.env").write_text(
        'export HITHINK_FINANCE_API_KEY="ht-file-key"\n'
        "MCP_HEXIN_IFIND_GLOBAL_STOCK_API_KEY='ifind-file-key'\n",
        encoding="utf-8",
    )

    cfg_file = load_config()
    assert cfg_file.proxy == "http://127.0.0.1:7890"
    assert cfg_file.hithink_api_key == "ht-file-key"
    assert cfg_file.ifind_api_key == "ifind-file-key"


def test_config_env_and_explicit_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("IR_MATERIALS", str(tmp_path / "env_ir"))
    monkeypatch.setenv("INVEST_DB_ROOT", str(tmp_path / "env_db"))
    monkeypatch.setenv("DATA_PIPELINE_CACHE_DIR", str(tmp_path / "env_cache"))
    monkeypatch.setenv("LOCAL_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setenv("HITHINK_FINANCE_API_KEY", "ht-env")
    monkeypatch.setenv("MCP_HEXIN_IFIND_GLOBAL_STOCK_API_KEY", "ifind-env")
    monkeypatch.setenv("SEC_USER_AGENT", "custom-agent dev@example.com")

    cfg_env = load_config()
    assert cfg_env.ir_root == tmp_path / "env_ir"
    assert cfg_env.db_root == tmp_path / "env_db"
    assert cfg_env.cache_dir == tmp_path / "env_cache"
    assert cfg_env.proxy == "http://127.0.0.1:8888"
    assert cfg_env.hithink_api_key == "ht-env"
    assert cfg_env.ifind_api_key == "ifind-env"
    assert cfg_env.sec_user_agent == "custom-agent dev@example.com"

    cfg_ov = load_config(ir_root=tmp_path / "ov_ir", proxy=None, hithink_api_key="ht-ov")
    assert cfg_ov.ir_root == tmp_path / "ov_ir"
    assert cfg_ov.proxy is None
    assert cfg_ov.hithink_api_key == "ht-ov"

    with pytest.raises(TypeError):
        load_config(nonexistent_key="x")


# ---------------------------------------------------------------------------
# 2. Symbols tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected", "mkt", "zh", "ccy", "code"),
    [
        ("sh600519", "sh600519", "cn", "A股", "CNY", "600519"),
        ("600519.SH", "sh600519", "cn", "A股", "CNY", "600519"),
        ("600519", "sh600519", "cn", "A股", "CNY", "600519"),
        ("sz000858", "sz000858", "cn", "A股", "CNY", "000858"),
        ("000858", "sz000858", "cn", "A股", "CNY", "000858"),
        ("bj430047", "bj430047", "cn", "A股", "CNY", "430047"),
        ("920001", "bj920001", "cn", "A股", "CNY", "920001"),
        ("hk00700", "hk00700", "hk", "港股", "HKD", "00700"),
        ("700.HK", "hk00700", "hk", "港股", "HKD", "00700"),
        ("00700", "hk00700", "hk", "港股", "HKD", "00700"),
        ("usAAPL", "usAAPL", "us", "美股", "USD", "AAPL"),
        ("AAPL", "usAAPL", "us", "美股", "USD", "AAPL"),
        ("BRK.B", "usBRK.B", "us", "美股", "USD", "BRK.B"),
        ("fxUSDCNY", "fxUSDCNY", "fx", "外汇利率", "CNY", "USDCNY"),
        ("USD/CNY", "fxUSDCNY", "fx", "外汇利率", "CNY", "USDCNY"),
        ("fxHKDCNY", "fxHKDCNY", "fx", "外汇利率", "CNY", "HKDCNY"),
        ("fxEURCNY", "fxEURCNY", "fx", "外汇利率", "CNY", "EURCNY"),
        ("fxJPYCNY", "fxJPYCNY", "fx", "外汇利率", "CNY", "JPYCNY"),
        ("fxCN10Y", "fxCN10Y", "fx", "外汇利率", "CNY", "CN10Y"),
        ("fxUS10Y", "fxUS10Y", "fx", "外汇利率", "USD", "US10Y"),
    ],
)
def test_symbols_normalization(
    raw: str, expected: str, mkt: str, zh: str, ccy: str, code: str
) -> None:
    assert canonical_symbol(raw) == expected
    assert market_code(raw) == mkt
    assert market_zh(raw) == zh
    assert default_currency(raw) == ccy
    assert bare_code(raw) == code


def test_symbols_invalid() -> None:
    for bad in ("", "   ", "123", "!!!"):
        with pytest.raises(ValueError):
            canonical_symbol(bad)


# ---------------------------------------------------------------------------
# 3. Validator tests
# ---------------------------------------------------------------------------


def _make_env(domain: str, data: dict[str, Any], **extra: Any) -> dict[str, Any]:
    env: dict[str, Any] = {
        "domain": domain,
        "symbol": "sh600519",
        "provider": "mock",
        "data": data,
        "as_of": None,
        "ccy": "CNY",
        "degraded_from": [],
        "notes": [],
    }
    env.update(extra)
    return env


def test_validator_financials_rejects_empty_shell_income() -> None:
    good = _make_env(
        "financials",
        {
            "income": [{"_date": "2025-12-31", "revenue": 100.0}],
            "balance": [{"_date": "2025-12-31", "total_assets": 200.0}],
            "cashflow": [{"_date": "2025-12-31", "ocf": 50.0}],
        },
    )
    ok, errs = check_envelope("financials", good)
    assert ok and errs == []

    shell_only = _make_env(
        "financials",
        {
            "income": [{"_date": "2025-12-31", "_source": "x", "revenue": None}],
            "balance": [{"_date": "2025-12-31", "total_assets": 200.0}],
        },
    )
    ok, errs = check_envelope("financials", shell_only)
    assert not ok
    assert any("empty shell" in e for e in errs)

    missing_date = _make_env("financials", {"income": [{"revenue": 100.0}]})
    ok, errs = check_envelope("financials", missing_date)
    assert not ok
    assert any("_date" in e for e in errs)


def test_validator_kline_order_and_as_of() -> None:
    good = _make_env(
        "kline",
        {
            "bars": [
                {"date": "2025-12-31", "last": 1500.0},
                {"date": "2025-12-30", "last": 1490.0},
            ]
        },
        as_of="2025-12-31",
    )
    ok, errs = check_envelope("kline", good)
    assert ok and errs == []

    # Ascending (wrong order) must be rejected
    ascending = _make_env(
        "kline",
        {
            "bars": [
                {"date": "2025-12-30", "last": 1490.0},
                {"date": "2025-12-31", "last": 1500.0},
            ]
        },
    )
    ok, errs = check_envelope("kline", ascending)
    assert not ok
    assert any("descending" in e for e in errs)

    # as_of mismatch must be rejected
    bad_as_of = _make_env(
        "kline",
        {"bars": [{"date": "2025-12-31", "last": 1500.0}]},
        as_of="2025-12-30",
    )
    ok, errs = check_envelope("kline", bad_as_of)
    assert not ok
    assert any("as_of" in e for e in errs)


def test_validator_other_domains() -> None:
    assert check_envelope("quote", _make_env("quote", {"price": 1520.5}))[0]
    assert not check_envelope("quote", _make_env("quote", {"price": "1520.5"}))[0]

    assert check_envelope(
        "derived",
        _make_env("derived", {"annual": [{"year": 2025, "revenue": 100.0, "parent_net_profit": 50.0}]}),
    )[0]
    assert not check_envelope("derived", _make_env("derived", {"annual": [{"year": 2025}]}))[0]

    assert check_envelope("research", _make_env("research", {"rating": {"ratingCnt": 12}}))[0]
    assert check_envelope(
        "research", _make_env("research", {"rating_trend": [{"month": "2025-12", "score": 4.8}]})
    )[0]
    assert not check_envelope("research", _make_env("research", {"rating": {}}))[0]
    assert not check_envelope("research", _make_env("research", {"rating_trend": [{"score": 4.8}]}))[0]

    assert check_envelope(
        "events",
        _make_env("events", {"notices": [{"title": "Annual Report", "time": "2026-04-01"}]}),
    )[0]
    assert not check_envelope("events", _make_env("events", {"notices": [{"title": "Only title"}]}))[0]

    assert check_envelope(
        "filings", _make_env("filings", {"kind": "annual_report", "path": "600519/2025.txt"})
    )[0]
    assert not check_envelope("filings", _make_env("filings", {"kind": "annual_report"}))[0]

    assert check_envelope(
        "transcript", _make_env("transcript", {"kind": "earnings_call", "files": ["2025Q3.txt"]})
    )[0]
    assert not check_envelope("transcript", _make_env("transcript", {"kind": ""}))[0]

    assert check_envelope(
        "fx", _make_env("fx", {"pair": "USDCNY", "rate": 7.18}, symbol="fxUSDCNY")
    )[0]
    assert not check_envelope(
        "fx", _make_env("fx", {"pair": "USDCNY", "rate": None}, symbol="fxUSDCNY")
    )[0]


# ---------------------------------------------------------------------------
# 4. Cache tests
# ---------------------------------------------------------------------------


def test_cache_whitelist_ttl_skip_and_financials_tables(tmp_path: Path) -> None:
    current_day = ["2026-12-05"]
    cache = DiskCache(tmp_path / "cache", today_fn=lambda: current_day[0])

    # Whitelist key ignores unknown params
    k1 = cache.make_key("kline", "sh600519", start="2025-01-01", ignored_param="abc")
    k2 = cache.make_key("kline", "sh600519", start="2025-01-01", ignored_param="xyz")
    k3 = cache.make_key("kline", "sh600519", start="2025-02-01")
    assert k1 == k2
    assert k1 != k3

    # Basic save + load + natural-day TTL expiration
    quote_env = _make_env("quote", {"price": 1500.0})
    assert cache.save("quote", "sh600519", quote_env) is True
    assert cache.load("quote", "sh600519") == quote_env

    current_day[0] = "2026-12-06"
    assert cache.load("quote", "sh600519") is None

    # SKIP_DOMAINS never cache
    transcript_env = _make_env("transcript", {"kind": "call", "path": "a.txt"})
    assert cache.save("transcript", "sh600519", transcript_env) is False
    assert cache.load("transcript", "sh600519") is None

    # Financials missing requested tables: refuse save & treat partial cache hit as miss
    partial_fin = _make_env(
        "financials",
        {"income": [{"_date": "2025-12-31", "revenue": 100.0}]},
    )
    assert cache.save("financials", "sh600519", partial_fin, tables=["income", "balance"]) is False
    assert cache.save("financials", "sh600519", partial_fin, tables=["income"]) is True
    assert cache.load("financials", "sh600519", tables=["income"]) == partial_fin
    assert cache.load("financials", "sh600519", tables=["income", "balance"]) is None

    # Batch load_many / save_many
    q_map = {
        "sh600519": _make_env("quote", {"price": 1500.0}, symbol="sh600519"),
        "sz000858": _make_env("quote", {"price": 150.0}, symbol="sz000858"),
    }
    assert cache.save_many("quote", q_map) == 2
    hits = cache.load_many("quote", ["sh600519", "sz000858", "hk00700"])
    assert set(hits.keys()) == {"sh600519", "sz000858"}


# ---------------------------------------------------------------------------
# 5. FallbackEngine tests
# ---------------------------------------------------------------------------


class _FuncProvider:
    def __init__(self, name: str, fn: Any) -> None:
        self.name = name
        self._fn = fn

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        return self._fn(domain, symbol, **params)


class _SidecarMockProvider:
    def __init__(self, name: str) -> None:
        self.name = name

    def fetch_with_sidecars(
        self, domain: str, symbol: str, **params: Any
    ) -> tuple[Envelope, list[Envelope]]:
        primary = Envelope(domain=domain, symbol=symbol, provider=self.name, data={"price": 100.0})
        sidecar = Envelope(
            domain="fx",
            symbol="fxUSDCNY",
            provider=self.name,
            data={"pair": "USDCNY", "rate": 7.2},
        )
        return primary, [sidecar]


class _BatchMockProvider:
    def __init__(self, name: str, fn: Any) -> None:
        self.name = name
        self._fn = fn

    def fetch_many(
        self, domain: str, symbols: Sequence[str], **params: Any
    ) -> dict[str, Envelope]:
        return self._fn(domain, symbols, **params)


def test_engine_caller_error_fail_fast() -> None:
    calls: list[str] = []

    def bad_caller(domain: str, symbol: str, **params: Any) -> Envelope:
        calls.append("p1")
        raise CallerError("invalid symbol")

    def backup(domain: str, symbol: str, **params: Any) -> Envelope:
        calls.append("p2")
        return Envelope(domain=domain, symbol=symbol, provider="p2", data={"price": 10.0})

    archived: list[dict[str, Any]] = []
    engine = FallbackEngine(
        {"p1": _FuncProvider("p1", bad_caller), "p2": _FuncProvider("p2", backup)},
        {"quote": ["p1", "p2"]},
        archive=archived.append,
        sleep_fn=lambda _: None,
    )
    assert isinstance(engine.providers["p1"], Provider)

    with pytest.raises(CallerError):
        engine.get("quote", "BAD")
    assert calls == ["p1"]
    assert archived == []


def test_engine_transient_retry_succeeds_without_degraded() -> None:
    attempts = [0]
    sleeps: list[float] = []

    def flaky(domain: str, symbol: str, **params: Any) -> Envelope:
        attempts[0] += 1
        if attempts[0] < 3:
            raise TimeoutError("transient timeout")
        return Envelope(domain=domain, symbol=symbol, provider="p1", data={"price": 88.8})

    archived: list[dict[str, Any]] = []
    engine = FallbackEngine(
        {"p1": _FuncProvider("p1", flaky)},
        {"quote": ["p1"]},
        archive=archived.append,
        sleep_fn=sleeps.append,
    )

    env = engine.get("quote", "sh600519")
    assert env.data["price"] == 88.8
    assert env.degraded_from == []
    assert sleeps == list(RETRY_BACKOFF)
    assert len(archived) == 1


def test_engine_validation_failure_degrades_and_all_fail_archives(tmp_path: Path) -> None:
    def invalid_quote(domain: str, symbol: str, **params: Any) -> Envelope:
        return Envelope(domain=domain, symbol=symbol, provider="p1", data={"price": "bad"})

    def valid_quote(domain: str, symbol: str, **params: Any) -> Envelope:
        return Envelope(domain=domain, symbol=symbol, provider="p2", data={"price": 123.4})

    archived: list[dict[str, Any]] = []
    cache = DiskCache(tmp_path / "cache")
    engine = FallbackEngine(
        {
            "p1": _FuncProvider("p1", invalid_quote),
            "p2": _FuncProvider("p2", valid_quote),
        },
        {"quote": ["p1", "p2"]},
        cache=cache,
        archive=archived.append,
        sleep_fn=lambda _: None,
    )

    env = engine.get("quote", "sh600519")
    assert env.provider == "p2"
    assert len(env.degraded_from) == 1
    assert "validation_failed" in env.degraded_from[0]
    assert len(archived) == 1

    # Cache hit does not re-archive
    env2 = engine.get("quote", "sh600519")
    assert env2.provider == "p2"
    assert len(archived) == 1

    # All fail archives failure record and raises RuntimeError
    fail_archived: list[dict[str, Any]] = []
    fail_engine = FallbackEngine(
        {"p1": _FuncProvider("p1", invalid_quote)},
        {"quote": ["p1"]},
        archive=fail_archived.append,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(RuntimeError):
        fail_engine.get("quote", "sh600519")
    assert len(fail_archived) == 1
    assert fail_archived[0]["provider"] == "none"
    assert "all_providers_failed" in fail_archived[0]["notes"]


def test_engine_sidecar_and_batch_fallback(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path / "cache")
    db = InvestDbStore(tmp_path / "db")

    sc_provider = _SidecarMockProvider("sc1")
    assert isinstance(sc_provider, SidecarProvider)
    engine_sc = FallbackEngine(
        {"sc1": sc_provider},
        {"quote": ["sc1"]},
        cache=cache,
        archive=db,
        sleep_fn=lambda _: None,
    )
    env = engine_sc.get("quote", "usAAPL")
    assert env.data["price"] == 100.0
    # Sidecar landed in both cache and archive
    cached_fx = cache.load("fx", "fxUSDCNY")
    assert cached_fx is not None and cached_fx["data"]["rate"] == 7.2
    archived_fx = db.query_envelopes(symbol="fxUSDCNY", domain="fx")
    assert len(archived_fx) == 1

    # Batch provider returns partial valid + invalid, fallback fills remaining
    def batch_p1(domain: str, symbols: Sequence[str], **params: Any) -> dict[str, Envelope]:
        return {
            "sh600519": Envelope(domain=domain, symbol="sh600519", provider="b1", data={"price": 1500.0}),
            "sz000858": Envelope(domain=domain, symbol="sz000858", provider="b1", data={"price": None}),
        }

    def single_p2(domain: str, symbol: str, **params: Any) -> Envelope:
        return Envelope(domain=domain, symbol=symbol, provider="p2", data={"price": 140.0})

    bp = _BatchMockProvider("b1", batch_p1)
    assert isinstance(bp, BatchProvider)
    engine_batch = FallbackEngine(
        {"b1": bp, "p2": _FuncProvider("p2", single_p2)},
        {"quote": ["b1", "p2"]},
        cache=cache,
        archive=db,
        sleep_fn=lambda _: None,
    )
    out = engine_batch.get_many("quote", ["sh600519", "sz000858", "hk00700"])
    assert set(out.keys()) == {"sh600519", "sz000858", "hk00700"}
    assert out["sh600519"].provider == "b1"
    assert out["sz000858"].provider == "p2"
    assert any("validation_failed" in d for d in out["sz000858"].degraded_from)
    assert out["hk00700"].provider == "p2"
    assert any("missing_in_batch_response" in d for d in out["hk00700"].degraded_from)


def test_engine_get_many_preserves_unsupported_across_fallback_and_sidecar_hits_engine_get(
    tmp_path: Path,
) -> None:
    cache = DiskCache(tmp_path / "cache")

    class _UnsupportedFirstBatch(BatchProvider):
        name = "cn_only_batch"
        supports_batch = True

        def supports(self, domain: str, symbol: str, **params: Any) -> bool:
            return not symbol.startswith("us")

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            raise AssertionError("batch provider fetch should not be called directly")

        def fetch_many(
            self, domain: str, symbols: Sequence[str], **params: Any
        ) -> dict[str, Envelope]:
            raise RuntimeError("cn provider transient failure")

    class _UsCapableProvider:
        name = "us_fallback"

        def supports(self, domain: str, symbol: str, **params: Any) -> bool:
            return True

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            return Envelope(domain=domain, symbol=symbol, provider=self.name, data={"price": 210.0})

    eng_batch = FallbackEngine(
        {"cn_only_batch": _UnsupportedFirstBatch(), "us_fallback": _UsCapableProvider()},
        {"quote": ["cn_only_batch", "us_fallback"]},
        cache=cache,
        sleep_fn=lambda _: None,
    )
    # 1) All remaining symbols unsupported by first provider
    res_all_us = eng_batch.get_many("quote", ["usAAPL", "usMSFT"])
    assert set(res_all_us.keys()) == {"usAAPL", "usMSFT"}
    assert res_all_us["usAAPL"].provider == "us_fallback"

    # 2) Partial unsupported + batch exception on supported subset
    res_mixed = eng_batch.get_many("quote", ["usNVDA", "sh600519"])
    assert set(res_mixed.keys()) == {"usNVDA", "sh600519"}
    assert res_mixed["usNVDA"].provider == "us_fallback"
    assert res_mixed["sh600519"].provider == "us_fallback"

    # 3) Sidecar saved by FallbackEngine must be cache-hit by subsequent engine.get(sidecar.domain, ...)
    fx_calls = 0

    class _FxCountingProvider:
        name = "fx_net"

        def supports(self, domain: str, symbol: str, **params: Any) -> bool:
            return True

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            nonlocal fx_calls
            fx_calls += 1
            return Envelope(domain=domain, symbol=symbol, provider=self.name, data={"rate": 9.9})

    eng_sc = FallbackEngine(
        {"sc1": _SidecarMockProvider("sc1"), "fx_net": _FxCountingProvider()},
        {"quote": ["sc1"], "fx": ["fx_net"]},
        cache=cache,
        sleep_fn=lambda _: None,
    )
    eng_sc.get("quote", "usAAPL")
    fx_env = eng_sc.get("fx", "fxUSDCNY")
    assert fx_env.data["rate"] == 7.2
    assert fx_calls == 0


# ---------------------------------------------------------------------------
# 6. IrMaterialsStore tests
# ---------------------------------------------------------------------------


def test_ir_materials_pdf_html_and_discovery(tmp_path: Path) -> None:
    store = IrMaterialsStore(tmp_path / "ir")
    cdir = store.company_dir("sh600519")
    tdir = store.transcript_dir("sh600519")
    cdir.mkdir(parents=True, exist_ok=True)
    tdir.mkdir(parents=True, exist_ok=True)

    # Generate a real text PDF with PyMuPDF
    text_pdf = cdir / "2025_annual_report.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "Kweichow Moutai 2025 Annual Report. Total operating revenue reached 174.1 billion CNY "
        "with strong operating cash flow and net profit growth.",
    )
    doc.save(text_pdf)
    doc.close()

    txt_out = store.pdf_to_txt(text_pdf)
    assert txt_out == cdir / "2025_annual_report.txt"
    extracted = txt_out.read_text(encoding="utf-8")
    assert "Kweichow Moutai 2025 Annual Report" in extracted

    # Generate a blank PDF (simulating scanned PDF with no text layer)
    blank_pdf = cdir / "2025_scanned.pdf"
    blank_doc = pymupdf.open()
    blank_doc.new_page()
    blank_doc.save(blank_pdf)
    blank_doc.close()

    with pytest.raises(ValueError, match="scanned or blank"):
        store.pdf_to_txt(blank_pdf, min_pages=1, min_chars=50)

    # HTML to TXT conversion
    html_file = cdir / "2025_q3_filing.html"
    html_file.write_text(
        "<html><body><h1>Q3 2025 Filing</h1><p>Revenue increased 15% YoY.</p></body></html>",
        encoding="utf-8",
    )
    html_txt = store.html_to_txt(html_file)
    assert html_txt.is_file()
    html_extracted = html_txt.read_text(encoding="utf-8")
    assert "Q3 2025 Filing" in html_extracted
    assert "Revenue increased 15% YoY." in html_extracted

    # Discovery excludes transcripts/ from find_filings
    tr_file = tdir / "2025Q3_earnings_call.txt"
    tr_file.write_text("Q&A transcript content", encoding="utf-8")

    filings_2025 = store.find_filings("sh600519", year=2025, kind="annual")
    assert all("transcripts" not in p.parts for p in filings_2025)
    assert text_pdf in filings_2025
    assert txt_out in filings_2025

    transcripts = store.find_transcripts("sh600519", period="2025Q3")
    assert transcripts == [tr_file]


# ---------------------------------------------------------------------------
# 7. InvestDbStore tests
# ---------------------------------------------------------------------------


def test_invest_db_archive_query_bundles_and_inventory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = InvestDbStore(tmp_path / "db")

    # Archive skips transcript/filings, writes others
    assert store.archive_envelope(_make_env("transcript", {"kind": "call", "path": "x.txt"})) is False
    assert store.archive_envelope(_make_env("filings", {"kind": "10-K", "path": "x.txt"})) is False
    assert (
        store.archive_envelope(
            _make_env("quote", {"price": 1500.0}, symbol="sh600519", as_of="2026-12-05")
        )
        is True
    )
    assert (
        store.archive_envelope(
            _make_env("quote", {"price": 380.0}, symbol="hk00700", as_of="2026-12-04")
        )
        is True
    )

    q_moutai = store.query_envelopes(symbol="600519", domain="quote", date="2026-12-05")
    assert len(q_moutai) == 1
    assert q_moutai[0]["data"]["price"] == 1500.0

    # Unwritable root does not raise, prints warning to stderr
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("file", encoding="utf-8")
    bad_store = InvestDbStore(blocker)
    assert bad_store.archive_envelope(_make_env("quote", {"price": 1.0})) is False
    captured = capsys.readouterr()
    assert "WARNING" in captured.err

    # Atomic save_bundle & save_manifest
    b_path = store.save_bundle("sh600519", "2025FY", {"revenue": 100})
    m_path = store.save_manifest("sh600519", "2025FY", {"sources": ["cninfo"]})
    assert b_path == tmp_path / "db" / "600519" / "bundles" / "2025FY.json"
    assert m_path == tmp_path / "db" / "600519" / "bundles" / "2025FY_manifest.json"
    assert json.loads(b_path.read_text(encoding="utf-8")) == {"revenue": 100}
    assert json.loads(m_path.read_text(encoding="utf-8")) == {"sources": ["cninfo"]}

    # Read-only inventory never creates or overwrites disclosures/ or quotes/
    disc_dir = tmp_path / "db" / "600519" / "disclosures"
    disc_dir.mkdir(parents=True, exist_ok=True)
    disc_file = disc_dir / "2025_annual.json"
    disc_file.write_text('{"keep": true}', encoding="utf-8")

    inv = store.read_inventory("sh600519")
    assert inv["disclosures"] == ["2025_annual.json"]
    assert inv["quotes"] == []
    assert inv["snapshots"] == []
    assert inv["bundles"] == ["2025FY.json", "2025FY_manifest.json"]
    assert not (tmp_path / "db" / "600519" / "quotes").exists()
    assert disc_file.read_text(encoding="utf-8") == '{"keep": true}'


# ---------------------------------------------------------------------------
# 8. Static hygiene & Python 3.10 compatibility scan
# ---------------------------------------------------------------------------


def test_no_forbidden_hardcoded_paths_or_acorn_or_py311_syntax() -> None:
    scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
    forbidden_tokens = (
        "/Users/",
        "/home/",
        "yapex-skills",
        "acorn-mono",
        "acorn_vi",
        "fin_down",
        "ob-wiki",
        ".hermes",
        ".workbuddy",
        "tomllib",
        "datetime.UTC",
        "StrEnum",
    )
    py_files = sorted(scripts_dir.rglob("*.py"))
    assert len(py_files) >= 10

    for py_file in py_files:
        text = py_file.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            assert token not in text, f"Forbidden token {token!r} found in {py_file}"


def test_io_utils_sanitize_period_and_atomic_writes_and_flock(tmp_path: Path) -> None:
    import inspect
    import threading
    from core.io_utils import (
        atomic_write_bytes,
        atomic_write_json,
        atomic_write_text,
        sanitize_period_token,
    )

    for bad in ("../etc/passwd", "2026/Q1", ".hidden", "", "   ", "a..b", "a\\b"):
        with pytest.raises(ValueError):
            sanitize_period_token(bad)

    assert sanitize_period_token(" 2026Q3 ") == "2026Q3"
    assert sanitize_period_token("FY2025") == "FY2025"

    bin_p = tmp_path / "sub" / "a.bin"
    atomic_write_bytes(bin_p, b"\x00\x01\x02")
    assert bin_p.read_bytes() == b"\x00\x01\x02"

    txt_p = tmp_path / "sub" / "a.txt"
    atomic_write_text(txt_p, "hello\n")
    assert txt_p.read_text(encoding="utf-8") == "hello\n"

    js_p = tmp_path / "sub" / "a.json"
    atomic_write_json(js_p, {"ok": True})
    assert json.loads(js_p.read_text(encoding="utf-8")) == {"ok": True}
    assert not any(".tmp." in p.name for p in (tmp_path / "sub").iterdir())

    # InvestDbStore.archive_envelope 须含 OS 级 flock 且多线程并发写不损坏
    src = inspect.getsource(InvestDbStore.archive_envelope)
    assert "flock" in src
    db = InvestDbStore(tmp_path / "db")

    def _w(tid: int) -> None:
        for i in range(10):
            assert db.archive_envelope({"domain": "quote", "symbol": "sh600519", "tid": tid, "i": i}) is True

    ts = [threading.Thread(target=_w, args=(t,)) for t in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(db.query_envelopes(symbol="sh600519", domain="quote")) == 40


def test_skill_md_and_pyproject_version_match() -> None:
    skill_dir = Path(__file__).resolve().parents[1]
    skill_fm = (skill_dir / "SKILL.md").read_text(encoding="utf-8").split("---", 2)[1]
    skill_ver = re.search(r"^version:\s*(\d+\.\d+\.\d+)$", skill_fm, re.M)
    pyproject_text = (skill_dir / "pyproject.toml").read_text(encoding="utf-8")
    pyproject_ver = re.search(r'^version\s*=\s*"(\d+\.\d+\.\d+)"$', pyproject_text, re.M)
    assert skill_ver is not None, "SKILL.md frontmatter missing SemVer version"
    assert pyproject_ver is not None, "pyproject.toml missing SemVer version"
    assert skill_ver.group(1) == pyproject_ver.group(1)

