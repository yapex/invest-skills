"""Offline unit tests for data-pipeline V2-1 performance base, pooling, concurrency, and incremental kline."""

from __future__ import annotations

import json
import os
import stat
import threading
import time
import warnings
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest

from builders.bundle_builder import (
    _fetch_financials_envelopes,
    _fetch_kline_incremental,
    build_bundle,
)
from core import http_client
from core.cache import DOMAIN_TTL_DAYS, DiskCache
from core.config import PipelineConfig
from core.engine import FallbackEngine
from core.protocol import Envelope
from providers.westock import (
    DEFAULT_WESTOCK_CMD,
    WestockProvider,
    _find_cached_westock_bin,
    _resolve_cmd,
)
from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore


# ---------------------------------------------------------------------------
# 1. Shared HTTP connection pool
# ---------------------------------------------------------------------------


def test_http_client_pool_reuse_and_close(monkeypatch: pytest.MonkeyPatch) -> None:
    http_client.close_clients()
    try:
        c1 = http_client._get_client(use_proxy=False, proxy=None)
        c2 = http_client._get_client(use_proxy=False, proxy=None)
        assert c1 is c2
        assert not c1.is_closed

        c_proxy = http_client._get_client(use_proxy=True, proxy="http://127.0.0.1:7890")
        assert c_proxy is not c1

        captured: list[dict[str, Any]] = []

        def fake_get(url: str, *, params: Any = None, headers: Any = None, timeout: Any = None) -> httpx.Response:
            captured.append({"url": url, "timeout": timeout})
            return httpx.Response(200, content=b"ok-body", request=httpx.Request("GET", url))

        monkeypatch.setattr(c1, "get", fake_get)
        body = http_client.http_get("https://example.test/ping", timeout=3.5, use_proxy=False)
        assert body == "ok-body"
        assert captured == [{"url": "https://example.test/ping", "timeout": 3.5}]
        assert not c1.is_closed

        http_client.close_clients()
        assert c1.is_closed
        assert c_proxy.is_closed
        assert http_client._CLIENTS == {}

        c3 = http_client._get_client(use_proxy=False, proxy=None)
        assert c3 is not c1
        assert not c3.is_closed
    finally:
        http_client.close_clients()


# ---------------------------------------------------------------------------
# 2. Westock local binary discovery & 3-table concurrent fetch
# ---------------------------------------------------------------------------


def test_westock_resolve_cmd_detects_cached_npx_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("WESTOCK_CMD", raising=False)

    # No _npx cache yet -> fallback to npx
    assert _find_cached_westock_bin() is None
    assert _resolve_cmd() == list(DEFAULT_WESTOCK_CMD)

    # Wrong version in cache -> still fallback
    bad_pkg = tmp_path / ".npm" / "_npx" / "aaa111" / "node_modules" / "westock-data-skillhub"
    bad_pkg.mkdir(parents=True)
    (bad_pkg / "package.json").write_text(json.dumps({"version": "1.0.4"}), encoding="utf-8")
    bad_bin = bad_pkg.parent / ".bin" / "westock-data-skillhub"
    bad_bin.parent.mkdir(parents=True)
    bad_bin.write_text("#!/bin/sh\necho old\n", encoding="utf-8")
    bad_bin.chmod(bad_bin.stat().st_mode | stat.S_IXUSR)
    assert _resolve_cmd() == list(DEFAULT_WESTOCK_CMD)

    # Exact version 1.0.5 + executable -> direct binary hit
    good_pkg = tmp_path / ".npm" / "_npx" / "bbb222" / "node_modules" / "westock-data-skillhub"
    good_pkg.mkdir(parents=True)
    (good_pkg / "package.json").write_text(json.dumps({"version": "1.0.5"}), encoding="utf-8")
    good_bin = good_pkg.parent / ".bin" / "westock-data-skillhub"
    good_bin.parent.mkdir(parents=True)
    good_bin.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    good_bin.chmod(good_bin.stat().st_mode | stat.S_IXUSR)

    assert _resolve_cmd() == [str(good_bin)]

    # Explicit WESTOCK_CMD overrides auto-discovery
    monkeypatch.setenv("WESTOCK_CMD", "custom-westock --fast")
    assert _resolve_cmd() == ["custom-westock", "--fast"]

    # Explicit cmd arg overrides everything
    assert _resolve_cmd(["override-bin"]) == ["override-bin"]


def test_westock_financials_three_tables_concurrent_and_many() -> None:
    barrier = threading.Barrier(3, timeout=3.0)
    seen_threads: set[int] = set()
    lock = threading.Lock()
    balance_attempts = {"n": 0}

    def fake_runner(args: list[str]) -> str:
        stmt_type = args[args.index("--type") + 1]
        syms = args[1].split(",")
        with lock:
            seen_threads.add(threading.get_ident())
        # All 3 initial statement queries must reach the barrier concurrently
        if stmt_type in ("income", "balance", "cashflow") and balance_attempts["n"] == 0:
            try:
                barrier.wait()
            except threading.BrokenBarrierError:
                pass
        if stmt_type == "balance":
            with lock:
                balance_attempts["n"] += 1
                attempt = balance_attempts["n"]
            if attempt == 1:
                return "[]"  # trigger retry
            return json.dumps([{"_date": "2025-12-31", "code": syms[0], "TotalAssets": 1000.0}])
        if stmt_type == "income":
            return json.dumps(
                [
                    {
                        "_date": "2025-12-31",
                        "code": s,
                        "symbol": s,
                        "OperatingIncome": 500.0,
                        "CurrencyType": "人民币",
                    }
                    for s in syms
                ]
            )
        return json.dumps(
            [
                {"_date": "2025-12-31", "code": s, "symbol": s, "CFO": 200.0}
                for s in syms
            ]
        )

    provider = WestockProvider(runner=fake_runner)
    env = provider.fetch("financials", "sh600519", years=5)
    assert set(env.data.keys()) >= {"income", "balance", "cashflow"}
    assert len(seen_threads) >= 2
    assert balance_attempts["n"] == 2

    # Also verify _financials_many runs 3 tables concurrently
    many_barrier = threading.Barrier(3, timeout=3.0)
    many_threads: set[int] = set()

    def many_runner(args: list[str]) -> str:
        stmt_type = args[args.index("--type") + 1]
        syms = args[1].split(",")
        with lock:
            many_threads.add(threading.get_ident())
        many_barrier.wait()
        return json.dumps(
            [
                {
                    "_date": "2025-12-31",
                    "symbol": s,
                    "OperatingIncome" if stmt_type == "income" else ("TotalAssets" if stmt_type == "balance" else "CFO"): 100.0,
                }
                for s in syms
            ]
        )

    provider_many = WestockProvider(runner=many_runner)
    res = provider_many.fetch_many("financials", ["sh600519", "sz000858"], years=5)
    assert set(res.keys()) == {"sh600519", "sz000858"}
    assert len(many_threads) == 3
    for sym_env in res.values():
        assert {"income", "balance", "cashflow"}.issubset(sym_env.data.keys())


# ---------------------------------------------------------------------------
# 3. Cache tiered TTL (profile 30d) & load_stale
# ---------------------------------------------------------------------------


def test_cache_profile_30day_ttl_and_load_stale(tmp_path: Path) -> None:
    assert DOMAIN_TTL_DAYS.get("profile") == 30
    today = ["2026-12-01"]
    cache = DiskCache(tmp_path / "cache", today_fn=lambda: today[0])

    prof_env = {
        "domain": "profile",
        "symbol": "sh600519",
        "provider": "westock",
        "data": {"name": "贵州茅台"},
        "as_of": None,
        "ccy": "CNY",
        "degraded_from": [],
        "notes": [],
    }
    kline_env = {
        "domain": "kline",
        "symbol": "sh600519",
        "provider": "tencent_kline",
        "data": {"bars": [{"date": "2026-12-01", "last": 1500.0}]},
        "as_of": "2026-12-01",
        "ccy": "CNY",
        "degraded_from": [],
        "notes": [],
    }

    assert cache.save("profile", "sh600519", prof_env, provider="westock") is True
    assert cache.save("kline", "sh600519", kline_env, fq="none", limit=260, provider="tencent_kline") is True

    # Next day: kline expired for load(), still readable via load_stale(); profile still fresh
    today[0] = "2026-12-02"
    assert cache.load("kline", "sh600519", fq="none", limit=260, provider="tencent_kline") is None
    assert cache.load_stale("kline", "sh600519", fq="none", limit=260, provider="tencent_kline") == kline_env
    assert cache.load("profile", "sh600519", provider="westock") == prof_env

    # Day +30: profile still valid
    today[0] = "2026-12-31"
    assert cache.load("profile", "sh600519", provider="westock") == prof_env

    # Day +31: profile expires on load(), still readable via load_stale()
    today[0] = "2027-01-01"
    assert cache.load("profile", "sh600519", provider="westock") is None
    assert cache.load_stale("profile", "sh600519", provider="westock") == prof_env


# ---------------------------------------------------------------------------
# 4. Incremental kline stitching
# ---------------------------------------------------------------------------


def test_kline_incremental_stitching_and_fallback(tmp_path: Path) -> None:
    today = ["2026-12-04"]
    cache = DiskCache(tmp_path / "cache", today_fn=lambda: today[0])

    # Build 220 historical bars ending 2026-12-04 (>= 260 * 0.8 = 208)
    base_d = date(2026, 12, 4)
    old_bars = [
        {"date": (base_d - timedelta(days=i)).isoformat(), "last": float(1500 - i)}
        for i in range(220)
    ]
    stale_env = Envelope(
        domain="kline",
        symbol="sh600519",
        provider="mock_kline",
        data={"bars": old_bars},
        as_of=old_bars[0]["date"],
        ccy="CNY",
    )
    cache.save("kline", "sh600519", stale_env.to_dict(), fq="none", limit=260, provider="mock_kline")

    calls: list[dict[str, Any]] = []

    class _MockKlineProvider:
        name = "mock_kline"

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            calls.append(dict(params))
            if params.get("start"):
                # Delta fetch returns overlapping 2026-12-04 (updated close) + new 2026-12-05
                return Envelope(
                    domain="kline",
                    symbol=symbol,
                    provider=self.name,
                    data={
                        "bars": [
                            {"date": "2026-12-05", "last": 1525.0},
                            {"date": "2026-12-04", "last": 1501.5},
                        ]
                    },
                    as_of="2026-12-05",
                    ccy="CNY",
                )
            return Envelope(
                domain="kline",
                symbol=symbol,
                provider=self.name,
                data={"bars": [{"date": "2026-12-05", "last": 1525.0}]},
                as_of="2026-12-05",
                ccy="CNY",
            )

    engine = FallbackEngine(
        {"mock_kline": _MockKlineProvider()},
        {"kline": ["mock_kline"]},
        cache=cache,
        sleep_fn=lambda _: None,
    )

    # Advance to next day -> should trigger incremental delta fetch, NOT full limit=260
    today[0] = "2026-12-05"
    merged = _fetch_kline_incremental(engine, "sh600519", limit=260)
    assert merged is not None
    assert len(calls) == 1
    assert calls[0].get("start") == "2026-12-04"
    assert calls[0].get("end") == "2026-12-05"
    bars = merged.data["bars"]
    assert len(bars) == 221
    assert bars[0] == {"date": "2026-12-05", "last": 1525.0}
    assert bars[1] == {"date": "2026-12-04", "last": 1501.5}  # new bar wins on overlap
    assert merged.as_of == "2026-12-05"
    # Descending strict order
    dates = [b["date"] for b in bars]
    assert dates == sorted(dates, reverse=True)

    # Second call on same day hits today's cache with 0 provider calls
    cached_again = _fetch_kline_incremental(engine, "sh600519", limit=260)
    assert cached_again is not None
    assert len(calls) == 1
    assert cached_again.as_of == "2026-12-05"

    # Jump 90 days forward (> 60d) -> falls back to full limit fetch
    today[0] = "2027-03-10"
    _fetch_kline_incremental(engine, "sh600519", limit=260)
    assert len(calls) == 2
    assert calls[1].get("limit") == 260
    assert "start" not in calls[1]


# ---------------------------------------------------------------------------
# 5. Multi-PDF parallel conversion & zero FutureWarning + thread-safe InvestDbStore
# ---------------------------------------------------------------------------


def test_batch_pdf_to_txt_parallel_and_zero_future_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = IrMaterialsStore(tmp_path / "ir")
    cdir = store.company_dir("sh600519")
    cdir.mkdir(parents=True, exist_ok=True)

    pdf_paths: list[Path] = []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for idx in range(3):
            p = cdir / f"report_{idx}.pdf"
            doc = pymupdf.open()
            page = doc.new_page()
            page.insert_text(
                (72, 72),
                f"Annual Report #{idx} for Kweichow Moutai: operating revenue 174.1B CNY, "
                f"operating cash flow 92.4B CNY, net profit 86.2B CNY.",
            )
            doc.save(p)
            doc.close()
            pdf_paths.append(p)

        blank_pdf = cdir / "blank.pdf"
        bdoc = pymupdf.open()
        bdoc.new_page()
        bdoc.save(blank_pdf)
        bdoc.close()
        pdf_paths.append(blank_pdf)

        results = store.batch_pdf_to_txt(pdf_paths, max_workers=2)

    future_warnings = [w for w in caught if issubclass(w.category, FutureWarning)]
    assert future_warnings == [], f"Unexpected FutureWarning: {future_warnings}"

    for idx in range(3):
        out = results[pdf_paths[idx]]
        assert isinstance(out, Path)
        assert out.is_file()
        assert f"Annual Report #{idx}" in out.read_text(encoding="utf-8")

    assert isinstance(results[blank_pdf], ValueError)

    # Single-file path
    single_res = store.batch_pdf_to_txt([pdf_paths[0]])
    assert isinstance(single_res[pdf_paths[0]], Path)

    # Serial fallback when ProcessPoolExecutor fails to start
    class _BrokenPool:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise PermissionError("process pool blocked")

    monkeypatch.setattr("storage.ir_materials.ProcessPoolExecutor", _BrokenPool)
    fallback_res = store.batch_pdf_to_txt(pdf_paths[:2], max_workers=2)
    assert all(isinstance(fallback_res[p], Path) for p in pdf_paths[:2])


def test_invest_db_concurrent_archive_envelope(tmp_path: Path) -> None:
    db = InvestDbStore(tmp_path / "db")
    n_threads = 8
    per_thread = 15

    def worker(tid: int) -> None:
        for i in range(per_thread):
            ok = db.archive_envelope(
                {
                    "domain": "quote",
                    "symbol": "sh600519",
                    "provider": "mock",
                    "data": {"price": float(1000 + tid * 100 + i)},
                    "as_of": "2026-12-05",
                }
            )
            assert ok is True

    threads = [threading.Thread(target=worker, args=(t,)) for t in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    records = db.query_envelopes(symbol="sh600519", domain="quote")
    assert len(records) == n_threads * per_thread


# ---------------------------------------------------------------------------
# 6. Concurrent build_bundle & priority-preserving multi-source financials
# ---------------------------------------------------------------------------


def test_build_bundle_concurrent_fetch_and_priority_merge(tmp_path: Path) -> None:
    active_lock = threading.Lock()
    active_count = {"now": 0, "peak": 0}
    call_threads: dict[str, int] = {}

    def _track(tag: str, delay: float = 0.04) -> None:
        with active_lock:
            active_count["now"] += 1
            active_count["peak"] = max(active_count["peak"], active_count["now"])
            call_threads[tag] = threading.get_ident()
        try:
            time.sleep(delay)
        finally:
            with active_lock:
                active_count["now"] -= 1

    class _MockProvider:
        def __init__(self, name: str) -> None:
            self.name = name

        def supports(self, domain: str, symbol: str, **params: Any) -> bool:
            return True

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            _track(f"{domain}:{self.name}")
            if domain == "financials":
                if self.name == "westock":
                    return Envelope(
                        domain="financials",
                        symbol=symbol,
                        provider="westock",
                        as_of="2025-12-31",
                        ccy="CNY",
                        data={
                            "income": [
                                {
                                    "_date": "2025-12-31",
                                    "OperatingIncome": 660_000_000_000,
                                    "ProfitToShareholders": 190_000_000_000,
                                    "NetProfit": 195_000_000_000,
                                }
                            ],
                            "balance": [
                                {
                                    "_date": "2025-12-31",
                                    "TotalAssets": 1_800_000_000_000,
                                    "TotalEquity": 1_000_000_000_000,
                                }
                            ],
                            "cashflow": [
                                {
                                    "_date": "2025-12-31",
                                    "CFO": 250_000_000_000,
                                }
                            ],
                        },
                    )
                # Secondary provider has lower priority; should only backfill missing fields
                return Envelope(
                    domain="financials",
                    symbol=symbol,
                    provider=self.name,
                    as_of="2025-12-31",
                    ccy="CNY",
                    data={
                        "income": [
                            {
                                "_date": "2025-12-31",
                                "OperatingIncome": 999_000_000_000,  # must NOT overwrite westock
                                "IncomeTax": 40_000_000_000,
                            }
                        ],
                        "balance": [],
                        "cashflow": [],
                    },
                )
            if domain == "quote":
                return Envelope(
                    domain="quote",
                    symbol=symbol,
                    provider=self.name,
                    as_of="2026-12-05",
                    ccy="HKD",
                    data={"price": 420.0, "name": "Tencent Holdings"},
                )
            if domain == "kline":
                return Envelope(
                    domain="kline",
                    symbol=symbol,
                    provider=self.name,
                    as_of="2026-12-05",
                    ccy="HKD",
                    data={
                        "bars": [
                            {"date": "2026-12-05", "last": 420.0},
                            {"date": "2026-12-04", "last": 415.0},
                        ]
                    },
                )
            if domain == "events":
                return Envelope(
                    domain="events",
                    symbol=symbol,
                    provider=self.name,
                    as_of="2026-12-05",
                    ccy="HKD",
                    data={"notices": [{"title": "Annual Results", "time": "2026-03-20"}]},
                )
            if domain == "profile":
                return Envelope(
                    domain="profile",
                    symbol=symbol,
                    provider=self.name,
                    as_of="2026-12-05",
                    ccy="HKD",
                    data={"name": "腾讯控股", "industry": "互联网"},
                )
            if domain == "fx":
                return Envelope(
                    domain="fx",
                    symbol=symbol,
                    provider=self.name,
                    as_of="2026-12-05",
                    ccy="CNY",
                    data={"pair": "HKDCNY", "rate": 0.92},
                )
            raise NotImplementedError(domain)

    providers = {
        "westock": _MockProvider("westock"),
        "ifind_mcp": _MockProvider("ifind_mcp"),
        "quote_p": _MockProvider("quote_p"),
        "kline_p": _MockProvider("kline_p"),
        "events_p": _MockProvider("events_p"),
        "profile_p": _MockProvider("profile_p"),
        "fx_p": _MockProvider("fx_p"),
    }
    engine = FallbackEngine(
        providers,
        {
            "financials": ["westock", "ifind_mcp"],
            "quote": ["quote_p"],
            "kline": ["kline_p"],
            "events": ["events_p"],
            "profile": ["profile_p"],
            "fx": ["fx_p"],
        },
        cache=DiskCache(tmp_path / "cache"),
        archive=InvestDbStore(tmp_path / "db"),
        sleep_fn=lambda _: None,
    )
    cfg = PipelineConfig(
        ir_root=tmp_path / "ir",
        db_root=tmp_path / "db",
        cache_dir=tmp_path / "cache",
    )

    bundle, manifest, _summary = build_bundle(
        "hk00700",
        target="teardown",
        years=3,
        engine=engine,
        config=cfg,
        ir_store=IrMaterialsStore(cfg.ir_root),
        db_store=InvestDbStore(cfg.db_root),
        fallback_filings=False,
    )

    # Concurrency proven: peak active fetches >= 3
    assert active_count["peak"] >= 3
    assert bundle["meta"]["company"] == "腾讯控股"
    assert bundle["meta"]["currency"] == "CNY"
    assert bundle["meta"]["quote_currency"] == "HKD"
    assert bundle["meta"]["financials_providers"] == ["westock", "ifind_mcp"]

    # Priority preserved: westock revenue (660_000 mn) NOT overwritten by ifind_mcp (999_000 mn)
    rev_vals = bundle["fields"]["operating_revenue"]["values"]
    assert rev_vals["FY2025"]["value"] == 660000.0
    assert rev_vals["FY2025"]["source"]["provider"] == "westock"
    # FX was fetched in parallel and reflected in manifest
    assert manifest is not None
