"""Tests for SecEdgarProvider offset, material_preparer, and CLI prepare/error handling."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

import pymupdf
import pytest

import builders.material_preparer as mp_mod
import providers.sec_edgar as sec_edgar_mod
from builders.material_preparer import (
    _build_filing_plan,
    classify_fetch_error,
    prepare_materials,
)
from core.config import PipelineConfig, load_config
from core.engine import FallbackEngine
from core.protocol import CallerError, Envelope
from core.validator import check_envelope
from data_pipeline import main as cli_main
from providers.sec_edgar import MIN_SIZE_10K, MIN_SIZE_10Q, SecEdgarProvider
from storage.ir_materials import IrMaterialsStore


def _make_cfg(tmp_path: Path) -> PipelineConfig:
    return load_config(
        ir_root=tmp_path / "ir",
        db_root=tmp_path / "db",
        cache_dir=tmp_path / "cache",
    )


def _make_pdf_bytes(text: str, min_chars: int = 80) -> bytes:
    """Create a valid PDF with extractable text passing min_chars threshold."""
    doc = pymupdf.open()
    page = doc.new_page()
    body = text
    while len(body.replace(" ", "")) < min_chars:
        body = f"{body} financial disclosure revenue profit cashflow assets liabilities"
    page.insert_text((50, 72), body)
    data = doc.tobytes()
    doc.close()
    return data


def _make_sec_html(title: str, min_bytes: int) -> bytes:
    chunk = f"<p>{title} Consolidated Statements of Operations Revenue Net Income Cash Flow.</p>"
    repeat = max(1, (min_bytes // len(chunk)) + 5)
    return (f"<html><body><h1>{title}</h1>" + (chunk * repeat) + "</body></html>").encode("utf-8")


# ---------------------------------------------------------------------------
# 1. SecEdgarProvider offset & cache form behavior
# ---------------------------------------------------------------------------


def test_sec_edgar_offset_and_cache_forms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _make_cfg(tmp_path)
    store = IrMaterialsStore(cfg.ir_root)
    provider = SecEdgarProvider(config=cfg, store=store)

    tenq_rows = [
        ("2026-08-01", "0000320193-26-000070", "aapl-20260627.htm", "2026-06-27", "10-Q"),
        ("2026-05-01", "0000320193-26-000050", "aapl-20260328.htm", "2026-03-28", "10-Q"),
        ("2026-01-30", "0000320193-26-000010", "aapl-20251227.htm", "2025-12-27", "10-Q"),
    ]
    tenk_rows = [
        ("2025-11-01", "0000320193-25-000099", "aapl-20250927.htm", "2025-09-27", "10-K"),
    ]

    monkeypatch.setattr(provider, "_lookup_cik", lambda _ticker: "0000320193")
    monkeypatch.setattr(
        provider,
        "_listing",
        lambda _cik, forms: tenq_rows if "10-Q" in forms else tenk_rows,
    )

    download_urls: list[str] = []

    def fake_get_bytes(url: str, **kwargs: Any) -> bytes:
        download_urls.append(url)
        if "20250927" in url:
            return _make_sec_html("Apple FY2025 10-K", MIN_SIZE_10K)
        return _make_sec_html(f"Apple 10-Q {url}", MIN_SIZE_10Q)

    monkeypatch.setattr(sec_edgar_mod, "http_get_bytes", fake_get_bytes)

    # Fetch 3 recent 10-Qs via offset=0, 1, 2
    seen_rdates: list[str] = []
    for off in (0, 1, 2):
        env = provider.fetch("filings", "usAAPL", kind="quarterly", offset=off)
        ok, errs = check_envelope("filings", env.to_dict())
        assert ok, errs
        assert env.data["form"] == "10-Q"
        seen_rdates.append(env.data["report_date"])
        assert Path(env.data["txt_path"]).is_file()
    assert seen_rdates == ["2026-06-27", "2026-03-28", "2025-12-27"]
    assert len(download_urls) == 3

    # offset >= len(rows) raises RuntimeError classified as not_available
    with pytest.raises(RuntimeError, match="offset=3") as exc_info:
        provider.fetch("filings", "usAAPL", kind="quarterly", offset=3)
    assert classify_fetch_error(exc_info.value) == "not_available"

    # Negative or invalid offset raises CallerError
    with pytest.raises(CallerError):
        provider.fetch("filings", "usAAPL", kind="quarterly", offset=-1)
    with pytest.raises(CallerError):
        provider.fetch("filings", "usAAPL", kind="quarterly", offset="bad")

    # Fetch 10-K once, then verify offset=0 cache hits include `form` for both 10-K and 10-Q
    env_10k = provider.fetch("filings", "usAAPL", kind="report", offset=0)
    assert env_10k.data["form"] == "10-K"

    # Disable network downloads: offset=0 hits coarse cache and offset=1 hits exact cache
    monkeypatch.setattr(
        sec_edgar_mod,
        "http_get_bytes",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should hit local HTML cache")),
    )
    cached_10k = provider.fetch("filings", "usAAPL", kind="report", offset=0)
    assert cached_10k.data["form"] == "10-K"
    assert any("命中本地缓存" in n for n in cached_10k.notes)

    cached_10q_0 = provider.fetch("filings", "usAAPL", kind="quarterly", offset=0)
    assert cached_10q_0.data["form"] == "10-Q"
    assert cached_10q_0.data["report_date"] == "2026-06-27"

    cached_10q_1 = provider.fetch("filings", "usAAPL", kind="quarterly", offset=1)
    assert cached_10q_1.data["form"] == "10-Q"
    assert cached_10q_1.data["report_date"] == "2026-03-28"
    assert any("命中本地缓存" in n for n in cached_10q_1.notes)


# ---------------------------------------------------------------------------
# 2. CN end-to-end prepare_materials + zero invest-db writes
# ---------------------------------------------------------------------------


def test_prepare_materials_cn_end_to_end_and_zero_db_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_cfg(tmp_path)
    ir = IrMaterialsStore(cfg.ir_root)
    comp_dir = ir.company_dir("sh600519")
    comp_dir.mkdir(parents=True, exist_ok=True)
    tr_dir = ir.transcript_dir("sh600519")
    tr_dir.mkdir(parents=True, exist_ok=True)

    calls: list[tuple[str, dict[str, Any]]] = []
    build_engine_kwargs: list[dict[str, Any]] = []

    class _FakeCnProvider:
        name = "fake_cn"

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            calls.append((domain, dict(params)))
            if domain == "profile":
                return Envelope(domain="profile", symbol=symbol, provider="eastmoney", data={"name": "贵州茅台"})
            if domain == "events":
                return Envelope(
                    domain="events",
                    symbol=symbol,
                    provider="cninfo",
                    as_of="2026-12-06",
                    data={
                        "notices": [
                            {"title": "2026年中期分红派息实施公告", "time": "2026-11-20"},
                            {"title": "2026年第三季度报告", "time": "2026-10-28"},
                        ],
                        "risk_events": [],
                    },
                )
            if domain == "filings":
                kind = params.get("kind")
                if kind == "notice":
                    kw = params.get("keyword", "")
                    if kw == "分红":
                        pdf_p = comp_dir / f"600519_贵州茅台_2026_notice_{kw}.pdf"
                        pdf_p.write_bytes(_make_pdf_bytes("Kweichow Moutai 2026 Interim Dividend Plan Announcement"))
                        return Envelope(
                            domain="filings",
                            symbol=symbol,
                            provider="cninfo",
                            data={
                                "kind": "pdf",
                                "title": "2026年中期分红派息实施公告",
                                "path": str(pdf_p),
                                "pdf_path": str(pdf_p),
                            },
                        )
                    # Simulate westock notice_list fallback when CNINFO has no matching notice PDF
                    return Envelope(
                        domain="filings",
                        symbol=symbol,
                        provider="westock",
                        data={
                            "kind": "notice_list",
                            "items": [{"title": "公司日常公告"}],
                            "notices": [{"title": "公司日常公告"}],
                        },
                    )

                yr = params.get("year")
                q = params.get("quarter")
                suffix = q if q else ("ir" if kind == "semiannual" else "an")
                txt_p = comp_dir / f"600519_贵州茅台_{yr}_{suffix}.txt"
                txt_p.write_text(f"贵州茅台 {yr} {suffix} 财务报告正文营业收入净利润", encoding="utf-8")
                return Envelope(
                    domain="filings",
                    symbol=symbol,
                    provider="cninfo",
                    data={"kind": "txt", "path": str(txt_p), "txt_path": str(txt_p)},
                    as_of="2026-12-06",
                )
            if domain == "transcript":
                req_p = params.get("period") or "2026Q3"
                tr_p = tr_dir / f"{req_p}_transcript.md"
                tr_p.write_text(
                    "# 贵州茅台 2026Q3 业绩说明会\n"
                    "## Prepared Remarks\n营业收入稳健增长。\n"
                    "## Q&A\nQ: 渠道库存如何？\nA: 保持良性。",
                    encoding="utf-8",
                )
                return Envelope(
                    domain="transcript",
                    symbol=symbol,
                    provider="cninfo_ir",
                    data={"kind": "file", "period": req_p, "path": str(tr_p)},
                )
            raise AssertionError(f"Unexpected domain: {domain}")

    prov = _FakeCnProvider()
    fake_eng = FallbackEngine(
        providers={"fake_cn": prov},
        domain_chains={
            "profile": ["fake_cn"],
            "events": ["fake_cn"],
            "filings": ["fake_cn"],
            "transcript": ["fake_cn"],
        },
        cache=None,
        archive=None,
    )

    def _spy_build_engine(c: PipelineConfig, **kw: Any) -> FallbackEngine:
        build_engine_kwargs.append(dict(kw))
        return fake_eng

    monkeypatch.setattr(mp_mod, "build_engine", _spy_build_engine)

    res = prepare_materials(
        "600519.SH",
        scope="recent",
        years=2,
        with_bundle=False,
        ir_store=ir,
        config=cfg,
        as_of="2026-12-06",
    )

    # build_engine must disable archive so invest-db is never touched
    assert build_engine_kwargs and build_engine_kwargs[0]["use_archive"] is False
    assert res["bundle"]["status"] == "skipped"
    assert res["ok"] is True
    assert res["status"] == "ok"
    assert res["company_name"] == "贵州茅台"
    assert res["latest_filing"]["period"] == "FY2026Q3"

    # Notices index & key notices
    notices_idx = comp_dir / "notices_index.json"
    assert notices_idx.is_file()
    assert res["notices"]["status"] == "ok"
    assert res["notices"]["count"] == 2
    kn_by_kw = {k["keyword"]: k for k in res["notices"]["key_notices"]}
    assert kn_by_kw["分红"]["status"] == "downloaded"
    assert Path(kn_by_kw["分红"]["path"]).is_file()
    assert Path(kn_by_kw["分红"]["path"]).suffix == ".txt"
    # westock notice_list fallback must be mapped to not_available
    assert kn_by_kw["重大资产重组"]["status"] == "not_available"

    # Transcript normalized FY2026Q3 -> 2026Q3 and indexed
    tr_calls = [p for d, p in calls if d == "transcript"]
    assert tr_calls and tr_calls[0]["period"] == "2026Q3"
    assert res["transcripts"]["status"] == "downloaded"
    assert res["transcripts"]["target_period"] == "2026Q3"
    assert len(res["transcripts"]["index"]) >= 1

    # materials_index.json exists and matches returned structure
    idx_file = comp_dir / "materials_index.json"
    assert idx_file.is_file()
    assert json.loads(idx_file.read_text(encoding="utf-8"))["symbol"] == "sh600519"

    # Zero invest-db writes
    db_files = list(cfg.db_root.rglob("*")) if cfg.db_root.exists() else []
    assert db_files == []


# ---------------------------------------------------------------------------
# 3. HK missing Q3 graceful degradation & no Q1 requests
# ---------------------------------------------------------------------------


def test_prepare_materials_hk_missing_q3_and_no_q1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _make_cfg(tmp_path)
    ir = IrMaterialsStore(cfg.ir_root)
    comp_dir = ir.company_dir("hk02020")
    comp_dir.mkdir(parents=True, exist_ok=True)
    tr_dir = ir.transcript_dir("hk02020")
    tr_dir.mkdir(parents=True, exist_ok=True)

    recorded_filing_params: list[dict[str, Any]] = []

    class _FakeHkProvider:
        name = "fake_hk"

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            if domain == "profile":
                return Envelope(domain="profile", symbol=symbol, provider="eastmoney", data={"name": "安踏体育"})
            if domain == "events":
                return Envelope(
                    domain="events",
                    symbol=symbol,
                    provider="hkex",
                    data={"notices": [], "risk_events": []},
                )
            if domain == "filings":
                recorded_filing_params.append(dict(params))
                kind = params.get("kind")
                yr = params.get("year")
                if kind == "quarterly":
                    raise RuntimeError(
                        f"No HKEX filing matched for {symbol} (kind=quarterly, year={yr}, window={yr}0101..{yr}1231)"
                    )
                suffix = "ir" if kind == "semiannual" else "an"
                txt_p = comp_dir / f"02020_安踏体育_{yr}_{suffix}.txt"
                txt_p.write_text(f"安踏体育 {yr} {suffix} 綜合收益表", encoding="utf-8")
                return Envelope(
                    domain="filings",
                    symbol=symbol,
                    provider="hkex",
                    data={"kind": "txt", "path": str(txt_p), "txt_path": str(txt_p)},
                )
            if domain == "transcript":
                return Envelope(
                    domain="transcript",
                    symbol=symbol,
                    provider="ir_page",
                    data={"kind": "none", "path": ""},
                )
            raise AssertionError(f"Unexpected domain: {domain}")

    eng = FallbackEngine(
        providers={"fake_hk": _FakeHkProvider()},
        domain_chains={"profile": ["fake_hk"], "events": ["fake_hk"], "filings": ["fake_hk"], "transcript": ["fake_hk"]},
        cache=None,
        archive=None,
    )
    monkeypatch.setattr("data_pipeline.prepare_materials", lambda sym, **kw: prepare_materials(sym, engine=eng, ir_store=ir, **kw))

    # Recent scope must never request HK Q1
    recent_res = prepare_materials(
        "02020",
        scope="recent",
        years=2,
        with_bundle=False,
        engine=eng,
        ir_store=ir,
        config=cfg,
        as_of="2026-12-06",
    )
    assert all(p.get("quarter") != "q1" for p in recorded_filing_params)
    assert recent_res["ok"] is True
    assert recent_res["status"] == "ok"
    assert any(f["status"] == "not_available" and f["kind"] == "quarterly" for f in recent_res["filings"])

    # CLI with --latest-only --materials-only should exit 0 even though Q3 is not_available
    rc = cli_main(
        [
            "prepare",
            "02020",
            "--latest-only",
            "--materials-only",
            "--ir-root",
            str(cfg.ir_root),
            "--db-root",
            str(cfg.db_root),
            "--cache-dir",
            str(cfg.cache_dir),
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["status"] == "ok"


# ---------------------------------------------------------------------------
# 4. US non-calendar FY + 3 recent 10-Qs + concurrency cap <= 2
# ---------------------------------------------------------------------------


def test_prepare_materials_us_non_calendar_fy_and_concurrency_cap(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    ir = IrMaterialsStore(cfg.ir_root)
    comp_dir = ir.company_dir("usAAPL")
    comp_dir.mkdir(parents=True, exist_ok=True)
    tr_dir = ir.transcript_dir("usAAPL")
    tr_dir.mkdir(parents=True, exist_ok=True)

    lock = threading.Lock()
    active_sec = 0
    peak_sec = 0
    transcript_params_seen: list[dict[str, Any]] = []

    tenq_by_offset = [
        ("2026-06-27", "AAPL_Apple_2026-06-27_10q.txt"),
        ("2026-03-28", "AAPL_Apple_2026-03-28_10q.txt"),
        ("2025-12-27", "AAPL_Apple_2025-12-27_10q.txt"),
    ]
    tenk_by_offset = [
        ("2025-09-27", "AAPL_Apple_2025_an.txt"),
        ("2024-09-28", "AAPL_Apple_2024_an.txt"),
        ("2023-09-30", "AAPL_Apple_2023_an.txt"),
    ]

    class _FakeUsProvider:
        name = "fake_us"

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            nonlocal active_sec, peak_sec
            if domain == "profile":
                return Envelope(domain="profile", symbol=symbol, provider="sec_edgar", data={"name": "Apple Inc."})
            if domain == "events":
                return Envelope(
                    domain="events",
                    symbol=symbol,
                    provider="sec_edgar",
                    data={"notices": [], "risk_events": []},
                )
            if domain == "filings":
                with lock:
                    active_sec += 1
                    peak_sec = max(peak_sec, active_sec)
                try:
                    time.sleep(0.03)
                    kind = params.get("kind")
                    off = int(params.get("offset", 0))
                    if kind == "quarterly":
                        if off >= len(tenq_by_offset):
                            raise RuntimeError(f"No SEC EDGAR 10-Q filing found for {symbol} at offset={off}")
                        rdate, fname = tenq_by_offset[off]
                        p = comp_dir / fname
                        p.write_text(f"Apple 10-Q period ending {rdate}", encoding="utf-8")
                        return Envelope(
                            domain="filings",
                            symbol=symbol,
                            provider="sec_edgar",
                            as_of="2026-08-01",
                            data={"kind": "txt", "form": "10-Q", "report_date": rdate, "path": str(p), "txt_path": str(p)},
                        )
                    if off >= len(tenk_by_offset):
                        raise RuntimeError(f"No SEC EDGAR 10-K filing found for {symbol} at offset={off}")
                    rdate, fname = tenk_by_offset[off]
                    p = comp_dir / fname
                    p.write_text(f"Apple 10-K fiscal year ending {rdate}", encoding="utf-8")
                    return Envelope(
                        domain="filings",
                        symbol=symbol,
                        provider="sec_edgar",
                        as_of="2025-11-01",
                        data={"kind": "txt", "form": "10-K", "report_date": rdate, "path": str(p), "txt_path": str(p)},
                    )
                finally:
                    with lock:
                        active_sec -= 1
            if domain == "transcript":
                transcript_params_seen.append(dict(params))
                tr_p = tr_dir / "2026Q3_transcript.md"
                tr_p.write_text("# Apple Q3 Earnings Call\nTim Cook remarks.", encoding="utf-8")
                return Envelope(domain="transcript", symbol=symbol, provider="stockanalysis", data={"kind": "file", "path": str(tr_p)})
            raise AssertionError(f"Unexpected domain: {domain}")

    eng = FallbackEngine(
        providers={"fake_us": _FakeUsProvider()},
        domain_chains={"profile": ["fake_us"], "events": ["fake_us"], "filings": ["fake_us"], "transcript": ["fake_us"]},
        cache=None,
        archive=None,
    )

    res = prepare_materials(
        "AAPL",
        scope="recent",
        max_workers=6,
        with_bundle=False,
        engine=eng,
        ir_store=ir,
        config=cfg,
        as_of="2026-12-06",
    )
    assert peak_sec <= 2
    assert res["ok"] is True

    periods = [f["period"] for f in res["filings"]]
    assert "FY2025Q4" not in periods
    assert "10-Q_2025-12-27" in periods
    assert "10-Q_2026-03-28" in periods
    assert "10-Q_2026-06-27" in periods
    assert "FY2025" in periods
    assert res["latest_filing"]["period"] == "10-Q_2026-06-27"

    # For US non-calendar 10-Q_YYYY-MM-DD, transcript call omits period rather than inventing wrong quarter
    assert transcript_params_seen and "period" not in transcript_params_seen[0]

    # Specifically verify Apple Dec 10-Q (2025-12-27) beats Sept 10-K (2025-09-27)
    picked_q1 = mp_mod._pick_latest_filing(
        [
            {"period": "FY2025", "kind": "report", "status": "downloaded", "path": str(tmp_path / "a.txt"), "report_date": "2025-09-27"},
            {"period": "10-Q_2025-12-27", "kind": "quarterly", "status": "downloaded", "path": str(tmp_path / "b.txt"), "report_date": "2025-12-27"},
        ]
    )
    assert picked_q1 is not None and picked_q1["period"] == "10-Q_2025-12-27"


# ---------------------------------------------------------------------------
# 5. Scopes, local cache reuse, notice exclusion & classify_fetch_error
# ---------------------------------------------------------------------------


def test_classify_fetch_error_and_scopes_and_local_cache_reuse(tmp_path: Path) -> None:
    # classify_fetch_error must NOT misclassify stock codes like 600500 or dates like 2025-05-03
    assert (
        classify_fetch_error(
            RuntimeError("No CNINFO announcement matched for sh600500 (kind=quarterly, year=2025, window=2025-05-03)")
        )
        == "not_available"
    )
    assert classify_fetch_error(RuntimeError("No HKEX filing matched for hk02020 (kind=quarterly)")) == "not_available"
    assert classify_fetch_error(RuntimeError("No SEC EDGAR 10-Q filing found at offset=5")) == "not_available"
    assert classify_fetch_error(RuntimeError("HTTP 503 Service Unavailable")) == "failed"
    assert classify_fetch_error(RuntimeError("503 Service Unavailable")) == "failed"
    assert classify_fetch_error(RuntimeError("Request timed out after 15s")) == "failed"
    assert classify_fetch_error(CallerError("Invalid offset")) == "failed"

    # Scope shapes
    cn_latest = _build_filing_plan("cn", mp_mod.date(2026, 12, 6), "latest", None)
    cn_recent = _build_filing_plan("cn", mp_mod.date(2026, 12, 6), "recent", None)
    cn_full = _build_filing_plan("cn", mp_mod.date(2026, 12, 6), "full", None)
    assert len(cn_latest) == 2
    assert len(cn_recent) > len(cn_latest)
    assert len(cn_full) > len(cn_recent)

    us_recent = _build_filing_plan("us", mp_mod.date(2026, 12, 6), "recent", None)
    assert sum(1 for lbl, _ in us_recent if lbl.startswith("10-K")) == 3
    assert sum(1 for lbl, _ in us_recent if lbl.startswith("10-Q")) == 3

    # Local cache reuse + notice exclusion + provider cache-hit note detection
    cfg = _make_cfg(tmp_path)
    ir = IrMaterialsStore(cfg.ir_root)
    comp_dir = ir.company_dir("sh600500")
    comp_dir.mkdir(parents=True, exist_ok=True)
    tr_dir = ir.transcript_dir("sh600500")
    tr_dir.mkdir(parents=True, exist_ok=True)

    # Notice file containing 2025 MUST be excluded from periodic local cache lookup
    (comp_dir / "600500_公司_2025_notice_2025年度分红.txt").write_text("分红公告", encoding="utf-8")
    # Real 2025 annual txt exists locally -> hits local cache with 0 network call for FY2025
    annual_txt = comp_dir / "600500_公司_2025_an.txt"
    annual_txt.write_text("年度报告正文", encoding="utf-8")
    # 2026 Q3 exists as PDF only -> triggers local batch_pdf_to_txt conversion
    q3_pdf = comp_dir / "600500_公司_2026_q3.pdf"
    q3_pdf.write_bytes(_make_pdf_bytes("2026 Q3 Quarterly Report Operating Revenue Cashflow Balance Sheet"))

    provider_filings_called: list[Any] = []

    class _CacheNoteProvider:
        name = "cache_note"

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            if domain == "profile":
                return Envelope(domain="profile", symbol=symbol, provider="eastmoney", data={"name": "测试公司"})
            if domain == "filings":
                provider_filings_called.append(dict(params))
                if params.get("kind") == "notice":
                    txt_n = comp_dir / f"600500_测试公司_2026_notice_{params.get('keyword')}.txt"
                    txt_n.write_text("公告文本", encoding="utf-8")
                    return Envelope(
                        domain="filings",
                        symbol=symbol,
                        provider="cninfo",
                        data={"kind": "txt", "path": str(txt_n), "txt_path": str(txt_n)},
                        notes=[f"命中本地缓存 (notice)：{txt_n.name}"],
                    )
                raise AssertionError(f"Periodic slot should have hit local ir-materials cache: {params}")
            if domain == "transcript":
                tr_p = tr_dir / "2026Q3_transcript.md"
                tr_p.write_text("# Transcript 2026Q3", encoding="utf-8")
                return Envelope(
                    domain="transcript",
                    symbol=symbol,
                    provider="local_archive",
                    data={"kind": "file", "source": "本地存档", "period": "2026Q3", "path": str(tr_p)},
                    notes=["命中本地存档 2026Q3"],
                )
            raise AssertionError(f"Unexpected domain: {domain}")

    eng = FallbackEngine(
        providers={"cache_note": _CacheNoteProvider()},
        domain_chains={"profile": ["cache_note"], "filings": ["cache_note"], "transcript": ["cache_note"]},
        cache=None,
        archive=None,
    )

    res = prepare_materials(
        "600500.SH",
        scope="latest",
        include_notices=True,
        with_bundle=False,
        engine=eng,
        ir_store=ir,
        config=cfg,
        as_of="2026-12-06",
    )
    # Periodic slots bypassed network; only notices hit provider
    assert all(p.get("kind") == "notice" for p in provider_filings_called)
    by_period = {f["period"]: f for f in res["filings"]}
    assert by_period["FY2025"]["status"] == "cached"
    assert by_period["FY2026Q3"]["status"] == "cached"
    assert Path(by_period["FY2026Q3"]["path"]).is_file()
    assert res["transcripts"]["status"] == "cached"
    assert all(kn["status"] == "cached" for kn in res["notices"]["key_notices"])


# ---------------------------------------------------------------------------
# 6. CLI tests: prepare --symbols, conflicting flags, filings & transcript errors
# ---------------------------------------------------------------------------


def test_cli_prepare_multi_and_graceful_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _make_cfg(tmp_path)
    ir = IrMaterialsStore(cfg.ir_root)
    for sym in ("sh600519", "hk02020"):
        ir.company_dir(sym).mkdir(parents=True, exist_ok=True)
        ir.transcript_dir(sym).mkdir(parents=True, exist_ok=True)

    filings_calls: list[tuple[str, dict[str, Any]]] = []

    class _CliMockProvider:
        name = "cli_mock"

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            if domain == "profile":
                return Envelope(domain="profile", symbol=symbol, provider="eastmoney", data={"name": symbol})
            if domain == "events":
                return Envelope(
                    domain="events",
                    symbol=symbol,
                    provider="cninfo",
                    data={"notices": [], "risk_events": []},
                )
            if domain == "filings":
                filings_calls.append((symbol, dict(params)))
                if symbol == "hk02020" and params.get("kind") == "quarterly":
                    raise RuntimeError("No HKEX filing matched for hk02020 (kind=quarterly)")
                tag = f"{params.get('year') or 'latest'}_{params.get('quarter') or params.get('kind')}_{params.get('keyword') or 'main'}"
                p = ir.company_dir(symbol) / f"{symbol}_{tag}.txt"
                p.write_text(f"filing {symbol} {tag}", encoding="utf-8")
                return Envelope(domain="filings", symbol=symbol, provider="mock", data={"kind": "txt", "path": str(p)})
            if domain == "transcript":
                return Envelope(domain="transcript", symbol=symbol, provider="mock", data={"kind": "none"})
            raise RuntimeError(f"Unsupported domain {domain}")

    eng = FallbackEngine(
        providers={"cli_mock": _CliMockProvider()},
        domain_chains={"profile": ["cli_mock"], "events": ["cli_mock"], "filings": ["cli_mock"], "transcript": ["cli_mock"]},
        cache=None,
        archive=None,
    )
    monkeypatch.setattr(mp_mod, "build_engine", lambda *a, **kw: eng)
    monkeypatch.setattr("data_pipeline.build_engine", lambda *a, **kw: eng)

    common_flags = ["--ir-root", str(cfg.ir_root), "--db-root", str(cfg.db_root), "--cache-dir", str(cfg.cache_dir)]

    # 1) --symbols --materials-only concurrent prepare -> exit 0, zero DB files
    rc = cli_main(
        [
            "prepare",
            "--symbols",
            "sh600519,hk02020",
            "--latest-only",
            "--materials-only",
            "--workers",
            "2",
            *common_flags,
        ]
    )
    assert rc == 0
    multi_out = json.loads(capsys.readouterr().out)
    assert multi_out["ok"] is True
    assert multi_out["summary"] == {"total": 2, "succeeded": 2, "failed": 0}
    assert not cfg.db_root.exists() or list(cfg.db_root.rglob("*")) == []

    # 2) --full + --latest-only -> exit 2 JSON error
    rc_conflict = cli_main(["prepare", "sh600519", "--full", "--latest-only", *common_flags])
    assert rc_conflict == 2
    assert json.loads(capsys.readouterr().out)["status"] == "error"

    # 3) filings 02020 --kind q3 -> graceful JSON status=not_available, exit 1, zero traceback
    rc_fil = cli_main(["filings", "02020", "--kind", "q3", *common_flags])
    assert rc_fil == 1
    captured_fil = capsys.readouterr()
    assert "Traceback" not in captured_fil.out
    assert "Traceback" not in captured_fil.err
    assert json.loads(captured_fil.out)["status"] == "not_available"

    # 4) filings forwards --keyword and --refresh
    rc_kw = cli_main(["filings", "600519", "--kind", "notice", "--keyword", "分红", "--refresh", *common_flags])
    assert rc_kw == 0
    capsys.readouterr()
    _, last_params = filings_calls[-1]
    assert last_params["keyword"] == "分红"
    assert last_params["use_cache"] is False
    assert last_params["force"] is True

    # 5) transcript invalid symbol -> structured JSON error, exit 2, zero traceback
    rc_tr = cli_main(["transcript", "INVALID@@SYM", *common_flags])
    assert rc_tr == 2
    captured_tr = capsys.readouterr()
    assert "Traceback" not in captured_tr.out
    assert "Traceback" not in captured_tr.err
    assert json.loads(captured_tr.out)["status"] == "error"


# ---------------------------------------------------------------------------
# 7. All-in-one prepare (with_bundle=True) cold build, reuse, backfill & CLI
# ---------------------------------------------------------------------------


def _build_one_stop_engine(ir: IrMaterialsStore) -> FallbackEngine:
    class _OneStopProvider:
        name = "one_stop_mock"

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            comp_dir = ir.company_dir(symbol)
            comp_dir.mkdir(parents=True, exist_ok=True)
            ir.transcript_dir(symbol).mkdir(parents=True, exist_ok=True)
            if domain == "profile":
                return Envelope(domain="profile", symbol=symbol, provider="eastmoney", data={"name": f"Name-{symbol}"})
            if domain == "events":
                return Envelope(
                    domain="events",
                    symbol=symbol,
                    provider="cninfo",
                    data={"notices": [{"title": "年度报告", "time": "2026-04-01"}], "risk_events": []},
                )
            if domain == "filings":
                if params.get("kind") == "notice":
                    return Envelope(
                        domain="filings",
                        symbol=symbol,
                        provider="westock",
                        data={"kind": "notice_list", "items": [{"title": "日常公告"}]},
                    )
                tag = f"{params.get('year') or 'latest'}_{params.get('quarter') or params.get('kind')}"
                p = comp_dir / f"{symbol}_{tag}.txt"
                p.write_text(f"filing {symbol} {tag}", encoding="utf-8")
                return Envelope(domain="filings", symbol=symbol, provider="cninfo", data={"kind": "txt", "path": str(p)})
            if domain == "transcript":
                return Envelope(domain="transcript", symbol=symbol, provider="mock", data={"kind": "none"})
            raise AssertionError(f"Unexpected domain: {domain}")

    prov = _OneStopProvider()
    return FallbackEngine(
        providers={"one_stop_mock": prov},
        domain_chains={"profile": ["one_stop_mock"], "events": ["one_stop_mock"], "filings": ["one_stop_mock"], "transcript": ["one_stop_mock"]},
        cache=None,
        archive=None,
    )


def _sample_bundle_result(canon: str, as_of: str = "2026-12-06", *, passed: bool = True) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    bundle = {
        "schema_version": "1.0",
        "meta": {
            "company": f"Name-{canon}",
            "code": canon[2:],
            "market": "hk" if canon.startswith("hk") else ("us" if canon.startswith("us") else "cn"),
            "currency": "CNY",
            "quote_currency": "CNY",
            "data_through": "2026Q3",
            "as_of": as_of,
        },
        "fields": {},
        "issues": [],
    }
    summary = {
        "passed": passed,
        "error_count": 0 if passed else 2,
        "warning_count": 0,
        "gap_count": 0 if passed else 2,
        "errors": [] if passed else ["missing revenue", "missing net_profit"],
        "by_skill": {},
    }
    manifest = {
        "schema_version": "1.0",
        "symbol": canon,
        "period": "2026Q3",
        "as_of": as_of,
        "built_date": as_of,
        "validation": summary,
    }
    return bundle, manifest, summary


def test_prepare_one_stop_cold_build_and_warm_reuse_and_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from storage.invest_db import InvestDbStore

    cfg = _make_cfg(tmp_path)
    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)
    eng = _build_one_stop_engine(ir)

    build_calls: list[dict[str, Any]] = []

    def fake_build_bundle(sym: str, **kw: Any) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        build_calls.append({"sym": sym, **kw})
        bundle, manifest, summary = _sample_bundle_result(sym, passed=True)
        if kw.get("save_db") and kw.get("db_store") is not None:
            bpath = kw["db_store"].save_bundle(sym, "2026Q3", bundle)
            mpath = kw["db_store"].save_manifest(sym, "2026Q3", manifest)
            manifest["saved_paths"] = {"bundle": str(bpath), "manifest": str(mpath)}
        return bundle, manifest, summary

    monkeypatch.setattr(mp_mod, "build_bundle", fake_build_bundle)
    monkeypatch.setattr(
        mp_mod,
        "check_reusable_bundle",
        lambda *a, **kw: (None, None, None, None, None, "not_found"),
    )

    out_file = tmp_path / "work" / "bundle.json"
    res = prepare_materials(
        "600519.SH",
        scope="recent",
        target="teardown",
        out_path=out_file,
        engine=eng,
        ir_store=ir,
        db_store=db,
        config=cfg,
        as_of="2026-12-06",
    )

    assert len(build_calls) == 1
    assert build_calls[0]["auto_fetch_transcript"] is False
    assert build_calls[0]["auto_fetch_filings"] is False  # teardown 3y <= recent 3y
    assert build_calls[0]["save_db"] is True
    assert build_calls[0]["years"] == 3

    assert res["ok"] is True
    assert res["status"] == "ok"
    assert res["bundle"]["status"] == "ok"
    assert res["bundle"]["passed"] is True
    assert res["bundle"]["reused"] is False
    assert out_file.is_file()
    assert out_file.with_name("bundle_manifest.json").is_file()

    # materials_index.json contains bundle summary
    idx_data = json.loads((ir.company_dir("sh600519") / "materials_index.json").read_text(encoding="utf-8"))
    assert idx_data["bundle"]["status"] == "ok"

    # Warm reuse: check_reusable_bundle returns today's valid DB bundle -> build_bundle NOT called
    saved_b = Path(res["bundle"]["saved_paths"]["bundle"])
    saved_m = Path(res["bundle"]["saved_paths"]["manifest"])
    reused_b, reused_m, reused_s = _sample_bundle_result("sh600519", passed=True)
    reused_m["saved_paths"] = {"bundle": str(saved_b), "manifest": str(saved_m)}

    monkeypatch.setattr(
        mp_mod,
        "build_bundle",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("warm reuse should skip build_bundle")),
    )
    monkeypatch.setattr(
        mp_mod,
        "check_reusable_bundle",
        lambda *a, **kw: (reused_b, reused_m, reused_s, saved_b, saved_m, "reused"),
    )

    out_copy = tmp_path / "work_reuse" / "bundle.json"
    res_reuse = prepare_materials(
        "600519.SH",
        scope="recent",
        target="teardown",
        out_path=out_copy,
        engine=eng,
        ir_store=ir,
        db_store=db,
        config=cfg,
        as_of="2026-12-06",
    )
    assert res_reuse["ok"] is True
    assert res_reuse["bundle"]["status"] == "reused"
    assert res_reuse["bundle"]["reused"] is True
    assert out_copy.is_file()
    assert out_copy.with_name("bundle_manifest.json").is_file()

    # refresh=True bypasses check_reusable_bundle cleanly and rebuilds
    monkeypatch.setattr(mp_mod, "build_bundle", fake_build_bundle)
    monkeypatch.setattr(
        mp_mod,
        "check_reusable_bundle",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("refresh=True must skip reuse check")),
    )
    res_refresh = prepare_materials(
        "600519.SH",
        scope="recent",
        target="teardown",
        refresh=True,
        engine=eng,
        ir_store=ir,
        db_store=db,
        config=cfg,
        as_of="2026-12-06",
    )
    assert res_refresh["bundle"]["status"] == "ok"
    assert res_refresh["bundle"]["reused"] is False
    assert res_refresh["bundle"]["rebuild_reason"] == "refresh"


def test_prepare_one_stop_backfill_and_validation_failure_and_multi_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from storage.invest_db import InvestDbStore

    cfg = _make_cfg(tmp_path)
    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)
    eng = _build_one_stop_engine(ir)

    build_calls: list[dict[str, Any]] = []

    def fake_build_all(sym: str, **kw: Any) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        build_calls.append({"sym": sym, **kw})
        return _sample_bundle_result(sym, passed=True)

    monkeypatch.setattr(mp_mod, "build_bundle", fake_build_all)
    monkeypatch.setattr(
        mp_mod,
        "check_reusable_bundle",
        lambda *a, **kw: (None, None, None, None, None, "not_found"),
    )

    # scope="recent" (3y) + target="all" (10y) -> auto_fetch_filings=True
    prepare_materials(
        "600519.SH",
        scope="recent",
        target="all",
        engine=eng,
        ir_store=ir,
        db_store=db,
        config=cfg,
        as_of="2026-12-06",
    )
    assert build_calls[-1]["auto_fetch_filings"] is True
    assert build_calls[-1]["years"] == 10

    # scope="latest" + target="all" -> auto_fetch_filings=False
    prepare_materials(
        "600519.SH",
        scope="latest",
        target="all",
        engine=eng,
        ir_store=ir,
        db_store=db,
        config=cfg,
        as_of="2026-12-06",
    )
    assert build_calls[-1]["auto_fetch_filings"] is False
    assert build_calls[-1]["years"] == 10

    # Validation failure marks bundle=validation_failed, ok=False, status=partial, CLI exit=1
    monkeypatch.setattr(
        mp_mod,
        "build_bundle",
        lambda sym, **kw: _sample_bundle_result(sym, passed=False),
    )
    res_bad = prepare_materials(
        "600519.SH",
        scope="latest",
        target="teardown",
        engine=eng,
        ir_store=ir,
        db_store=db,
        config=cfg,
        as_of="2026-12-06",
    )
    assert res_bad["ok"] is False
    assert res_bad["status"] == "partial"
    assert res_bad["bundle"]["status"] == "validation_failed"
    assert res_bad["bundle"]["passed"] is False

    monkeypatch.setattr(mp_mod, "build_engine", lambda *a, **kw: eng)
    common_flags = ["--ir-root", str(cfg.ir_root), "--db-root", str(cfg.db_root), "--cache-dir", str(cfg.cache_dir)]
    rc_bad = cli_main(["prepare", "600519", "--latest-only", "--target", "teardown", *common_flags])
    assert rc_bad == 1
    capsys.readouterr()

    # Multi-symbol one-stop CLI writes <out_dir>/<canon>_bundle.json & <canon>_manifest.json
    monkeypatch.setattr(mp_mod, "build_bundle", fake_build_all)
    out_dir = tmp_path / "batch_out"
    rc_ok = cli_main(
        [
            "prepare",
            "--symbols",
            "sh600519,hk02020",
            "--target",
            "teardown",
            "--latest-only",
            "--out",
            str(out_dir),
            *common_flags,
        ]
    )
    assert rc_ok == 0
    multi_out = json.loads(capsys.readouterr().out)
    assert multi_out["ok"] is True
    for canon in ("sh600519", "hk02020"):
        assert (out_dir / f"{canon}_bundle.json").is_file()
        assert (out_dir / f"{canon}_manifest.json").is_file()


def test_prepare_reconverts_legacy_500k_truncated_txt_and_upgrades_hk_interim_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_cfg(tmp_path)
    ir = IrMaterialsStore(cfg.ir_root)
    cdir = ir.company_dir("hk09992")
    cdir.mkdir(parents=True, exist_ok=True)
    ir.transcript_dir("hk09992").mkdir(parents=True, exist_ok=True)

    # 1) Legacy 500,000-char truncated TXT alongside valid full PDF
    pdf_2025 = cdir / "09992_test_2025_an.pdf"
    pdf_2025.write_bytes(_make_pdf_bytes("Pop Mart 2025 Annual Report Consolidated Balance Sheet", min_chars=90))
    txt_2025 = cdir / "09992_test_2025_an.txt"
    txt_2025.write_text("x" * 500_000, encoding="utf-8")

    # 2) Small August HK Interim Results Notice eligible for full Interim Report upgrade after Sept 15
    txt_2026_ir = cdir / "09992_test_2026_ir.txt"
    txt_2026_ir.write_text("截至2026年6月30日止六個月的中期業績公告\n收益 17,172,921\n", encoding="utf-8")

    batch_calls: list[list[Path]] = []
    real_batch = ir.batch_pdf_to_txt

    def _spy_batch(paths: Any, **kw: Any) -> dict[Path, Path | Exception]:
        plist = [Path(p) for p in paths]
        batch_calls.append(plist)
        return real_batch(plist, **kw)

    monkeypatch.setattr(ir, "batch_pdf_to_txt", _spy_batch)

    filings_calls: list[tuple[str, dict[str, Any]]] = []

    class _MockProvider:
        name = "mock_hkex"

        def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
            if domain == "profile":
                return Envelope(domain="profile", symbol=symbol, provider="w", data={"name": "泡泡玛特"}, ccy="HKD")
            if domain == "events":
                return Envelope(domain="events", symbol=symbol, provider="w", data={"notices": []})
            if domain == "transcript":
                return Envelope(domain="transcript", symbol=symbol, provider="t", data={"kind": "none"})
            if domain == "filings":
                filings_calls.append((symbol, dict(params)))
                if params.get("kind") == "semiannual" and int(params.get("year", 0)) == 2026:
                    txt_2026_ir.write_text(
                        "二零二六年中期報告\n中期簡明綜合現金流量表\n經營活動所得現金淨額 3,637,300\n",
                        encoding="utf-8",
                    )
                    return Envelope(
                        domain="filings",
                        symbol=symbol,
                        provider="hkex",
                        data={"kind": "txt", "path": str(txt_2026_ir), "txt_path": str(txt_2026_ir), "year": 2026},
                    )
                if params.get("kind") == "quarterly":
                    raise RuntimeError("No HKEX filing matched for hk09992 (kind=quarterly)")
                p = cdir / f"09992_test_{params.get('year')}_an.txt"
                p.write_text(f"annual {params.get('year')}", encoding="utf-8")
                return Envelope(domain="filings", symbol=symbol, provider="hkex", data={"kind": "txt", "path": str(p)})
            raise RuntimeError(f"Unexpected domain {domain}")

    prov = _MockProvider()
    eng = FallbackEngine(
        providers={"mock_hkex": prov},
        domain_chains={"profile": ["mock_hkex"], "events": ["mock_hkex"], "transcript": ["mock_hkex"], "filings": ["mock_hkex"]},
        cache=None,
        archive=None,
    )

    res = prepare_materials(
        "hk09992",
        company_name="泡泡玛特",
        scope="recent",
        years=1,
        with_bundle=False,
        include_transcript=False,
        include_notices=False,
        refresh=False,
        engine=eng,
        ir_store=ir,
        config=cfg,
        as_of="2026-10-15",
    )
    assert res["ok"] is True
    assert any(pdf_2025 in batch for batch in batch_calls), "500k truncated TXT must trigger local PDF reconversion"
    assert len(txt_2025.read_text(encoding="utf-8")) < 500_000
    assert not any(p.get("kind") == "report" and p.get("year") == 2025 for _, p in filings_calls)
    ir_upgrades = [p for _, p in filings_calls if p.get("kind") == "semiannual" and p.get("year") == 2026]
    assert len(ir_upgrades) == 1
    assert ir_upgrades[0].get("force") is True and ir_upgrades[0].get("use_cache") is False
    assert "中期報告" in txt_2026_ir.read_text(encoding="utf-8")


def test_check_reusable_bundle_prefers_newer_db_over_older_out_path(tmp_path: Path) -> None:
    from builders._shared import load_standard_fields, load_validate_bundle
    from builders.bundle_builder import _register_real_gaps, _requirements_path, check_reusable_bundle
    from storage.invest_db import InvestDbStore

    today = date.today().isoformat()
    vb = load_validate_bundle()
    std_fields = load_standard_fields()
    rpath = _requirements_path("earnings-teardown", "cn")
    assert rpath is not None
    reqs = {"earnings-teardown": vb.load_requirements(rpath)}

    def _valid_bundle(tag: str) -> tuple[dict[str, Any], dict[str, Any]]:
        b = {
            "schema_version": "1.0",
            "meta": {
                "company": tag,
                "code": "600519",
                "market": "cn",
                "currency": "CNY",
                "quote_currency": "CNY",
                "data_through": "FY2025",
                "period_end": "2025-12-31",
                "as_of": today,
            },
            "fields": {},
            "issues": [],
        }
        _register_real_gaps(b, std_fields, reqs, ["earnings-teardown"])
        m = {
            "schema_version": "1.0",
            "symbol": "sh600519",
            "period": "FY2025",
            "as_of": today,
            "built_date": today,
        }
        return b, m

    out_path = tmp_path / "work" / "bundle.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    old_bundle, old_manifest = _valid_bundle("OldOutBundle")
    out_path.write_text(json.dumps(old_bundle), encoding="utf-8")
    out_path.with_name("bundle_manifest.json").write_text(json.dumps(old_manifest), encoding="utf-8")

    db = InvestDbStore(tmp_path / "db")
    new_bundle, new_manifest = _valid_bundle("NewDbBundle")
    saved_db_path = db.save_bundle("sh600519", "FY2025", new_bundle)
    db.save_manifest("sh600519", "FY2025", new_manifest)

    now_ns = time.time_ns()
    os.utime(out_path, ns=(now_ns - 10_000_000_000, now_ns - 10_000_000_000))
    os.utime(saved_db_path, ns=(now_ns + 5_000_000_000, now_ns + 5_000_000_000))

    reused_b, _reused_m, _summary, src_bpath, _src_mpath, reason = check_reusable_bundle(
        "sh600519",
        target="teardown",
        out_path=out_path,
        db_store=db,
    )
    assert reason == "reused"
    assert reused_b is not None
    assert reused_b["meta"]["company"] == "NewDbBundle"
    assert src_bpath is not None and src_bpath.resolve() == saved_db_path.resolve()


def test_prepare_normalizes_legacy_transcript_header_preserving_body_lines(
    tmp_path: Path,
) -> None:
    """Legacy transcript headers upgrade in-place without shifting body citation line numbers."""
    from providers.transcript import normalize_company_transcripts

    tdir = tmp_path / "ir" / "hk09992" / "transcripts"
    tdir.mkdir(parents=True, exist_ok=True)
    tpath = tdir / "2026Q3_transcript.md"
    legacy_lines = [
        "来源: 微信公众号转载（Comein 路演平台录音转写）",
        "原文链接: https://mp.weixin.qq.com/s/WiBGUibPOgsTLFZIQ0zs4w",
        "路演回放: https://net.comein.cn/roadshow/home/6492006231673845",
        "播出日期: 2026-10-27 | 时长: 59分31秒",
        "抓取时间: 2026-10-28",
        "========================================",
        "",
        "主要业务数据",
        "问答环节",
    ]
    tpath.write_text("\n".join(legacy_lines) + "\n", encoding="utf-8")
    qa_line_before = legacy_lines.index("问答环节") + 1

    changed = normalize_company_transcripts(tdir)
    assert changed == ["2026Q3_transcript.md"]

    updated_lines = tpath.read_text(encoding="utf-8").splitlines()
    assert len(updated_lines) == len(legacy_lines)
    assert updated_lines.index("问答环节") + 1 == qa_line_before
    head12 = "\n".join(updated_lines[:12])
    assert "来源:" in head12
    assert "https://mp.weixin.qq.com/s/WiBGUibPOgsTLFZIQ0zs4w" in head12
    assert "拉取日: 2026-10-28" in head12
    assert "层级: L3（单源第三方转写，公告数字对账后升 L1.5）" in head12
    assert "=" * 40 not in head12

    # Idempotent on subsequent runs
    assert normalize_company_transcripts(tdir) == []


def test_build_filing_plan_teardown_latest_includes_prior_year_q3_for_hk_and_cn() -> None:
    hk_plan = _build_filing_plan("hk", date(2026, 12, 22), "latest", None, target="teardown")
    hk_labels = [lbl for lbl, _ in hk_plan]
    assert "FY2026Q3" in hk_labels
    assert "FY2025Q3" in hk_labels

    hk_non_td = _build_filing_plan("hk", date(2026, 12, 22), "latest", None, target="all")
    assert "FY2025Q3" not in [lbl for lbl, _ in hk_non_td]

    cn_plan = _build_filing_plan("cn", date(2026, 12, 22), "latest", None, target="teardown")
    cn_labels = [lbl for lbl, _ in cn_plan]
    assert "FY2026Q3" in cn_labels
    assert "FY2025Q3" in cn_labels


def test_hot_cache_ttl_skips_redundant_notices_and_transcript_probes(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    ir = IrMaterialsStore(cfg.ir_root)
    cdir = ir.company_dir("09961.HK")
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "notices_index.json").write_text(
        json.dumps({"symbol": "hk09961", "count": 12, "provider": "westock", "notices": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    tr_file = cdir / "transcripts" / "2026Q3_transcript.md"
    tr_file.parent.mkdir(parents=True, exist_ok=True)
    tr_file.write_text("# hk09961 2026Q3 transcript\n", encoding="utf-8")
    (cdir / "materials_index.json").write_text(
        json.dumps(
            {
                "transcripts": {
                    "status": "downloaded",
                    "target_period": "2026Q3",
                    "latest_path": str(tr_file),
                    "provider": "transcript",
                    "index": [],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    calls: list[tuple[str, str]] = []

    class _CountingEngine:
        def get(self, domain: str, symbol: str, **_kwargs: Any) -> Envelope:
            calls.append((domain, symbol))
            raise AssertionError(f"Should have hit hot cache: {domain} {symbol}")

    notices_out, pdfs = mp_mod._prepare_notices(
        eng=_CountingEngine(),  # type: ignore[arg-type]
        ir=ir,
        canon="hk09961",
        mkt="hk",
        resolved_name="携程集团",
        ref_date=date(2026, 12, 22),
        notice_limit=30,
        refresh=False,
        max_workers=2,
    )
    assert notices_out["status"] == "cached"
    assert notices_out["hot_cache_hit"] is True
    assert notices_out["count"] == 12
    assert pdfs == []

    tr_out = mp_mod._prepare_transcript(
        eng=_CountingEngine(),  # type: ignore[arg-type]
        ir=ir,
        canon="hk09961",
        resolved_name="携程集团",
        latest_filing={"period": "FY2026Q3"},
        mkt="hk",
        ref_date=date(2026, 12, 22),
        refresh=False,
    )
    assert tr_out["status"] == "downloaded"
    assert tr_out["hot_cache_hit"] is True
    assert calls == []


def test_prepare_transcript_falls_back_to_us_dual_listed_ticker(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    ir = IrMaterialsStore(cfg.ir_root)
    us_dir = ir.company_dir("TCOM") / "transcripts"
    us_dir.mkdir(parents=True, exist_ok=True)
    us_tr = us_dir / "FY2026Q3_TCOM_transcript.md"
    us_tr.write_text("来源: 财报电话会\n\nManagement commentary\n", encoding="utf-8")

    seen: list[str] = []

    class _DualEngine:
        def get(self, domain: str, symbol: str, **_kwargs: Any) -> Envelope:
            assert domain == "transcript"
            seen.append(symbol)
            if symbol == "hk09961":
                return Envelope(domain="transcript", symbol=symbol, provider="hk_tr", data={"kind": "none"})
            if symbol == "usTCOM":
                return Envelope(
                    domain="transcript",
                    symbol=symbol,
                    provider="us_tr",
                    data={"kind": "transcript", "path": str(us_tr)},
                )
            raise AssertionError(symbol)

    out = mp_mod._prepare_transcript(
        eng=_DualEngine(),  # type: ignore[arg-type]
        ir=ir,
        canon="hk09961",
        resolved_name="携程集团",
        latest_filing={"period": "FY2026Q3"},
        mkt="hk",
        ref_date=date(2026, 12, 22),
        refresh=True,
    )
    assert seen == ["hk09961", "usTCOM"]
    assert out["status"] == "downloaded"
    assert out["dual_listed_fallback"] == "usTCOM"
    assert Path(out["latest_path"]).is_file()
    assert Path(out["latest_path"]).parent == ir.company_dir("09961.HK") / "transcripts"
