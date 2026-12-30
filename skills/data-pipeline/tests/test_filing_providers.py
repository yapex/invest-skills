"""Offline unit tests for Phase 3 filing and transcript providers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pymupdf
import pytest

from core.config import PipelineConfig
from core.protocol import CallerError
from core.validator import check_envelope
from providers import cninfo as cninfo_mod
from providers import hkex as hkex_mod
from providers import sec_edgar as sec_mod
from providers import transcript as transcript_mod
from providers.cninfo import CninfoProvider, _pick_announcement
from providers.hkex import HkexProvider, is_q3_title
from providers.sec_edgar import SecEdgarProvider, _check_html_integrity
from providers.transcript import TranscriptProvider, _extract_period
from storage.ir_materials import IrMaterialsStore


def _make_pdf_bytes(
    text: str,
    *,
    fontname: str = "china-s",
    min_bytes: int = 0,
    pages: int = 1,
) -> bytes:
    """Create a genuine PDF in memory with PyMuPDF, optionally padded to min_bytes."""
    doc = pymupdf.open()
    for page_idx in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"{text} (p{page_idx + 1})", fontname=fontname, fontsize=11)
        if min_bytes > 0:
            # Add enough distinct lines so compressed PDF stream comfortably exceeds min_bytes
            y = 96
            line_no = 0
            while y < 780:
                page.insert_text(
                    (72, y),
                    f"Line {line_no:04d} {text} 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ {line_no * 7919}",
                    fontname=fontname,
                    fontsize=9,
                )
                y += 12
                line_no += 1
    raw = doc.tobytes(deflate=False)
    if min_bytes > 0 and len(raw) < min_bytes:
        # Append valid PDF comment bytes before %%EOF so fitz opens it cleanly
        pad_len = min_bytes - len(raw) + 256
        eof_idx = raw.rfind(b"%%EOF")
        comment = b"\n%" + (b"P" * pad_len) + b"\n"
        raw = raw[:eof_idx] + comment + raw[eof_idx:]
    return raw


def _make_config(tmp_path: Path, *, proxy: str | None = None) -> PipelineConfig:
    return PipelineConfig(
        ir_root=tmp_path / "ir-materials",
        db_root=tmp_path / "invest-db",
        cache_dir=tmp_path / "cache",
        proxy=proxy,
        sec_user_agent="test-suite qa@example.com",
    )


# ---------------------------------------------------------------------------
# 1. CninfoProvider tests
# ---------------------------------------------------------------------------


def test_cninfo_pick_announcement_filtering() -> None:
    items = [
        {"announcementTitle": "<em>贵州茅台</em>2025年年度报告摘要", "adjunctUrl": "finalpage/2026-04-01/abs.PDF"},
        {"announcementTitle": "贵州茅台2025年年度报告（英文版）", "adjunctUrl": "finalpage/2026-04-01/en.PDF"},
        {"announcementTitle": "关于取消2025年年度报告说明会的公告", "adjunctUrl": "finalpage/2026-04-01/cancel.PDF"},
        {"announcementTitle": "贵州茅台2025年年度报告（更正前）", "adjunctUrl": "finalpage/2026-04-01/old.PDF"},
        {"announcementTitle": "<em>贵州茅台</em>2025年年度报告", "adjunctUrl": "finalpage/2026-04-02/full.PDF"},
        {"announcementTitle": "贵州茅台2025年半年度报告", "adjunctUrl": "finalpage/2025-08-20/hb.PDF"},
        {"announcementTitle": "贵州茅台2025年第一季度报告", "adjunctUrl": "finalpage/2025-04-28/q1.PDF"},
        {"announcementTitle": "贵州茅台2025年第三季度报告", "adjunctUrl": "finalpage/2025-10-28/q3.PDF"},
        {"announcementTitle": "贵州茅台关于回购注销股份的临时公告", "adjunctUrl": "finalpage/2025-11-01/notice.PDF"},
    ]

    an = _pick_announcement(items, kind="report", year=2025)
    assert an is not None and an["adjunctUrl"].endswith("full.PDF")

    hb = _pick_announcement(items, kind="semiannual", year=2025)
    assert hb is not None and hb["adjunctUrl"].endswith("hb.PDF")

    q1 = _pick_announcement(items, kind="quarterly", year=2025, quarter="Q1")
    assert q1 is not None and q1["adjunctUrl"].endswith("q1.PDF")

    q3 = _pick_announcement(items, kind="quarterly", year=2025, quarter=3)
    assert q3 is not None and q3["adjunctUrl"].endswith("q3.PDF")

    notice = _pick_announcement(items, kind="notice", keyword="回购注销")
    assert notice is not None and notice["adjunctUrl"].endswith("notice.PDF")


def test_cninfo_end_to_end_all_kinds_and_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_config(tmp_path)
    store = IrMaterialsStore(cfg.ir_root)
    provider = CninfoProvider(config=cfg, store=store)

    assert provider.supports("filings", "sh600519")
    assert not provider.supports("filings", "hk00700")
    assert not provider.supports("quote", "sh600519")

    announcements = [
        {
            "announcementTitle": "贵州茅台2025年年度报告摘要",
            "adjunctUrl": "finalpage/2026-04-01/abs.PDF",
            "secName": "贵州茅台",
            "announcementTime": 1775001600000,
        },
        {
            "announcementTitle": "贵州茅台2025年年度报告",
            "adjunctUrl": "finalpage/2026-04-02/2025_an.PDF",
            "secName": "贵州茅台",
            "announcementTime": 1775088000000,
        },
        {
            "announcementTitle": "贵州茅台2025年半年度报告",
            "adjunctUrl": "finalpage/2025-08-20/2025_hb.PDF",
            "secName": "贵州茅台",
            "announcementTime": 1755648000000,
        },
        {
            "announcementTitle": "贵州茅台2025年第一季度报告",
            "adjunctUrl": "finalpage/2025-04-28/2025_q1.PDF",
            "secName": "贵州茅台",
            "announcementTime": 1745798400000,
        },
        {
            "announcementTitle": "贵州茅台2025年第三季度报告",
            "adjunctUrl": "finalpage/2025-10-28/2025_q3.PDF",
            "secName": "贵州茅台",
            "announcementTime": 1761609600000,
        },
        {
            "announcementTitle": "贵州茅台关于中期分红实施的公告",
            "adjunctUrl": "finalpage/2025-11-15/dividend.PDF",
            "secName": "贵州茅台",
            "announcementTime": 1763164800000,
        },
    ]

    http_calls: list[str] = []

    def fake_post(url: str, data: dict[str, Any], **kwargs: Any) -> str:
        assert kwargs.get("use_proxy") is False
        http_calls.append(url)
        if "topSearch" in url:
            return json.dumps([{"code": "600519", "orgId": "gssh0600519"}])
        return json.dumps({"announcements": announcements})

    sample_pdf = _make_pdf_bytes(
        "贵州茅台酒股份有限公司二零二五年财务报告正文营业收入与归母净利润详细财务数据核验内容完整无缺",
        pages=2,
    )

    def fake_get_bytes(url: str, **kwargs: Any) -> bytes:
        assert kwargs.get("use_proxy") is False
        http_calls.append(url)
        return sample_pdf

    monkeypatch.setattr(cninfo_mod, "http_post_form", fake_post)
    monkeypatch.setattr(cninfo_mod, "http_get_bytes", fake_get_bytes)

    # Annual report
    env_an = provider.fetch("filings", "600519", kind="report", year=2025, name="贵州茅台")
    ok, errs = check_envelope("filings", env_an.to_dict())
    assert ok, errs
    assert Path(env_an.data["pdf_path"]).name == "600519_贵州茅台_2025_an.pdf"
    assert Path(env_an.data["txt_path"]).name == "600519_贵州茅台_2025_an.txt"
    assert "营业收入" in Path(env_an.data["txt_path"]).read_text(encoding="utf-8")

    # Cache hit should make 0 HTTP calls
    calls_before = len(http_calls)
    env_cached = provider.fetch("filings", "sh600519", kind="report", year=2025, name="贵州茅台")
    assert len(http_calls) == calls_before
    assert "本地缓存" in env_cached.notes[0]

    # use_cache=False bypasses cache
    provider.fetch("filings", "sh600519", kind="report", year=2025, name="贵州茅台", use_cache=False)
    assert len(http_calls) > calls_before

    # Semiannual
    env_hb = provider.fetch("filings", "sh600519", kind="semiannual", year=2025, name="贵州茅台")
    assert Path(env_hb.data["pdf_path"]).name == "600519_贵州茅台_2025_hb.pdf"

    # Quarterly Q1 vs Q3
    env_q1 = provider.fetch("filings", "sh600519", kind="quarterly", year=2025, quarter="Q1", name="贵州茅台")
    assert Path(env_q1.data["pdf_path"]).name == "600519_贵州茅台_2025_q1.pdf"

    env_q3 = provider.fetch("filings", "sh600519", kind="quarterly", year=2025, quarter="Q3", name="贵州茅台")
    assert Path(env_q3.data["pdf_path"]).name == "600519_贵州茅台_2025_q3.pdf"

    # Notice with keyword
    env_notice = provider.fetch("filings", "sh600519", kind="notice", keyword="中期分红", name="贵州茅台")
    assert "_notice_" in Path(env_notice.data["pdf_path"]).name
    assert "中期分红" in Path(env_notice.data["pdf_path"]).name


def test_cninfo_rejects_scanned_pdf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _make_config(tmp_path)
    provider = CninfoProvider(config=cfg)

    monkeypatch.setattr(
        cninfo_mod,
        "http_post_form",
        lambda url, data, **kw: json.dumps([{"code": "600519", "orgId": "org1"}])
        if "topSearch" in url
        else json.dumps(
            {
                "announcements": [
                    {
                        "announcementTitle": "贵州茅台2025年年度报告",
                        "adjunctUrl": "finalpage/2026-04-02/scan.PDF",
                        "secName": "贵州茅台",
                    }
                ]
            }
        ),
    )
    # Blank/English-only PDF fails Chinese char threshold
    blank_pdf = _make_pdf_bytes("scan only 12345", fontname="helv")
    monkeypatch.setattr(cninfo_mod, "http_get_bytes", lambda url, **kw: blank_pdf)

    with pytest.raises(RuntimeError, match="validation/conversion failed"):
        provider.fetch("filings", "sh600519", kind="report", year=2025, name="贵州茅台")


# ---------------------------------------------------------------------------
# 2. HkexProvider tests
# ---------------------------------------------------------------------------


def test_hkex_year_from_title_and_q3_filter() -> None:
    assert HkexProvider._year_from_title("2025年報") == 2025
    assert HkexProvider._year_from_title("二零二五年年度報告") == 2025
    assert HkexProvider._year_from_title("二〇二四年中期報告") == 2024
    assert HkexProvider._year_from_title("二○二三年第三季度最新業務狀況") == 2023

    # Reject Alibaba-style Q1 / H1 three-month notices
    assert is_q3_title("截至二零二六年六月三十日止三個月季度業績公佈") is False
    assert is_q3_title("截至二零二五年三月三十一日止三個月季度業績") is False
    assert is_q3_title("二零二五年第一季度業績公佈") is False

    # Accept Tencent 3M+9M and HKEX 9M quarterly results
    assert is_q3_title("截至二零二五年九月三十日止三個月及九個月業績公佈") is True
    assert is_q3_title("截至2025年9月30日止九個月的季度業績") is True
    assert is_q3_title("二零二五年第三季度最新業務狀況") is True


def test_hkex_end_to_end_traditional_zh_and_pdf_to_txt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_config(tmp_path, proxy="http://127.0.0.1:7890")
    store = IrMaterialsStore(cfg.ir_root)
    provider = HkexProvider(config=cfg, store=store)

    assert provider.supports("filings", "hk00700")
    assert not provider.supports("filings", "sh600519")

    search_rows = [
        {
            "TITLE": "二零二五年環境、社會及管治報告 (ESG)",
            "DATE_TIME": "25/03/2026 18:00",
            "FILE_LINK": "/listedco/listconews/sehk/2026/0325/esg_c.pdf",
        },
        {
            "TITLE": "2025 Annual Report",
            "DATE_TIME": "25/03/2026 18:00",
            "FILE_LINK": "/listedco/listconews/sehk/2026/0325/ar_e.pdf",
        },
        {
            "TITLE": "二零二五年年報",
            "DATE_TIME": "25/03/2026 18:00",
            "FILE_LINK": "/listedco/listconews/sehk/2026/0325/ar_c.pdf",
        },
        {
            "TITLE": "二零二五年中期報告",
            "DATE_TIME": "20/08/2025 18:00",
            "FILE_LINK": "/listedco/listconews/sehk/2025/0820/ir_c.pdf",
        },
        {
            "TITLE": "截至二零二五年六月三十日止三個月季度業績",
            "DATE_TIME": "15/08/2025 18:00",
            "FILE_LINK": "/listedco/listconews/sehk/2025/0815/bad_q1_c.pdf",
        },
        {
            "TITLE": "截至二零二五年九月三十日止三個月及九個月業績公佈",
            "DATE_TIME": "13/11/2025 18:00",
            "FILE_LINK": "/listedco/listconews/sehk/2025/1113/q3_c.pdf",
        },
    ]

    downloaded_urls: list[str] = []

    def fake_get(url: str, **kwargs: Any) -> str:
        assert kwargs.get("use_proxy") is True
        assert kwargs.get("proxy") == "http://127.0.0.1:7890"
        if "prefix.do" in url:
            return 'cb({"stockInfo":[{"stockId":1000000700,"code":"00700"}]})'
        return json.dumps({"result": json.dumps(search_rows)})

    big_pdf = _make_pdf_bytes("騰訊控股有限公司二零二五年財務業績報告正文營業收入及溢利數據", min_bytes=55_000)
    q3_pdf = _make_pdf_bytes("騰訊控股截至二零二五年九月三十日止三個月及九個月業績公佈", min_bytes=25_000)

    def fake_get_bytes(url: str, **kwargs: Any) -> bytes:
        downloaded_urls.append(url)
        return q3_pdf if "q3_c.pdf" in url else big_pdf

    monkeypatch.setattr(hkex_mod, "http_get", fake_get)
    monkeypatch.setattr(hkex_mod, "http_get_bytes", fake_get_bytes)

    # Annual report prefers Traditional Chinese _c.pdf over English _e.pdf and skips ESG
    env_an = provider.fetch("filings", "hk00700", kind="report", year=2025, name="腾讯控股")
    ok, errs = check_envelope("filings", env_an.to_dict())
    assert ok, errs
    assert downloaded_urls[-1].endswith("ar_c.pdf")
    assert Path(env_an.data["pdf_path"]).name == "00700_腾讯控股_2025_an.pdf"
    assert Path(env_an.data["txt_path"]).is_file()

    # Semiannual
    env_ir = provider.fetch("filings", "hk00700", kind="semiannual", year=2025, name="腾讯控股")
    assert downloaded_urls[-1].endswith("ir_c.pdf")
    assert Path(env_ir.data["pdf_path"]).name == "00700_腾讯控股_2025_ir.pdf"

    # Quarterly filters out June 3-month notice and picks 3M+9M Q3 announcement
    env_q3 = provider.fetch("filings", "hk00700", kind="quarterly", year=2025, name="腾讯控股")
    assert downloaded_urls[-1].endswith("q3_c.pdf")
    assert Path(env_q3.data["pdf_path"]).name == "00700_腾讯控股_2025_q3.pdf"


# ---------------------------------------------------------------------------
# 3. SecEdgarProvider tests
# ---------------------------------------------------------------------------


def test_sec_html_integrity_accepts_legacy_sec_ending() -> None:
    body = b"<html><body>" + (b"Financial statement revenue data. " * 4000) + b"</html>\n</TEXT>\n</DOCUMENT>\n"
    assert len(body) >= 100_000
    assert _check_html_integrity(body, min_size=100_000) is True
    assert _check_html_integrity(b"<html><body>short</body></html>", min_size=100_000) is False
    truncated = b"<html><body>" + (b"x" * 120_000)
    assert _check_html_integrity(truncated, min_size=100_000) is False


def test_sec_edgar_archive_chunks_20f_10q_and_cache_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_config(tmp_path)
    store = IrMaterialsStore(cfg.ir_root)
    provider = SecEdgarProvider(config=cfg, store=store)

    assert provider.supports("filings", "usV")
    assert provider.supports("filings", "usBRK.B")
    assert not provider.supports("filings", "sh600519")

    tickers_json = {
        "0": {"cik_str": 1403161, "ticker": "V", "title": "VISA INC."},
        "1": {"cik_str": 1577552, "ticker": "BABA", "title": "Alibaba Group Holding Ltd"},
    }
    visa_main = {
        "filings": {
            "recent": {
                "form": ["10-K", "10-Q"],
                "filingDate": ["2025-11-12", "2026-01-30"],
                "accessionNumber": ["0001403161-25-000090", "0001403161-26-000010"],
                "primaryDocument": ["v-20250930.htm", "v-20251231.htm"],
                "reportDate": ["2025-09-30", "2025-12-31"],
            },
            "files": [{"name": "CIK0001403161-submissions-001.json"}],
        }
    }
    visa_archive = {
        "form": ["10-K"],
        "filingDate": ["2013-11-22"],
        "accessionNumber": ["0001403161-13-000011"],
        "primaryDocument": ["v-20130930.htm"],
        "reportDate": ["2013-09-30"],
    }
    baba_main = {
        "filings": {
            "recent": {
                "form": ["20-F"],
                "filingDate": ["2025-06-26"],
                "accessionNumber": ["0001577552-25-000020"],
                "primaryDocument": ["baba-20250331.htm"],
                "reportDate": ["2025-03-31"],
            },
            "files": [],
        }
    }

    fail_tickers = {"flag": False}

    def fake_get(url: str, **kwargs: Any) -> str:
        assert kwargs.get("headers", {}).get("User-Agent") == "test-suite qa@example.com"
        assert kwargs.get("use_proxy") is False
        if "company_tickers.json" in url:
            if fail_tickers["flag"]:
                raise RuntimeError("transient 503 on company_tickers.json")
            return json.dumps(tickers_json)
        if "CIK0001403161.json" in url:
            return json.dumps(visa_main)
        if "CIK0001403161-submissions-001.json" in url:
            return json.dumps(visa_archive)
        if "CIK0001577552.json" in url:
            return json.dumps(baba_main)
        raise RuntimeError(f"Unexpected URL: {url}")

    legacy_10k_html = (
        b"<html><body><h1>Visa Form 10-K FY2013</h1><p>"
        + (b"Consolidated statements of operations and net revenues. " * 2500)
        + b"</p></html>\n</TEXT>\n</DOCUMENT>\n"
    )
    tenq_html = (
        b"<html><body><h1>Visa Form 10-Q Q1 FY2026</h1><p>"
        + (b"Quarterly condensed consolidated financial statements. " * 1500)
        + b"</p></body></html>"
    )
    baba_20f_html = (
        b"<html><body><h1>Alibaba Form 20-F FY2025</h1><p>"
        + (b"Annual report pursuant to Section 13 or 15(d) of the Exchange Act. " * 2000)
        + b"</p></body></html>"
    )

    def fake_get_bytes(url: str, **kwargs: Any) -> bytes:
        if "v-20130930.htm" in url:
            return legacy_10k_html
        if "v-20251231.htm" in url:
            return tenq_html
        if "baba-20250331.htm" in url:
            return baba_20f_html
        raise RuntimeError(f"Unexpected archive URL: {url}")

    monkeypatch.setattr(sec_mod, "http_get", fake_get)
    monkeypatch.setattr(sec_mod, "http_get_bytes", fake_get_bytes)

    # 1) Old FY2013 10-K located in filings.files[] archive chunk + legacy </DOCUMENT> tail
    env_2013 = provider.fetch("filings", "usV", kind="report", year=2013, name="Visa")
    ok, errs = check_envelope("filings", env_2013.to_dict())
    assert ok, errs
    assert Path(env_2013.data["html_path"]).name == "V_Visa_2013_an.html"
    assert Path(env_2013.data["txt_path"]).name == "V_Visa_2013_an.txt"
    assert "Visa Form 10-K FY2013" in Path(env_2013.data["txt_path"]).read_text(encoding="utf-8")

    # 2) 10-Q quarterly filing
    env_10q = provider.fetch("filings", "usV", kind="quarterly", year=2025, name="Visa")
    assert Path(env_10q.data["html_path"]).name == "V_Visa_2025-12-31_10q.html"
    assert env_10q.data["form"] == "10-Q"

    # 3) Simulate company_tickers.json transient failure -> fallback to cached file + 20-F ADR compatibility
    fail_tickers["flag"] = True
    provider_fresh = SecEdgarProvider(config=cfg, store=store)
    env_baba = provider_fresh.fetch("filings", "usBABA", kind="report", year=2025, name="Alibaba")
    ok, errs = check_envelope("filings", env_baba.to_dict())
    assert ok, errs
    assert env_baba.data["form"] == "20-F"
    assert Path(env_baba.data["html_path"]).name == "BABA_Alibaba_2025_an.html"


# ---------------------------------------------------------------------------
# 4. TranscriptProvider tests
# ---------------------------------------------------------------------------


def test_transcript_extract_period_formats() -> None:
    assert _extract_period("Apple Inc. FY2026Q3 Earnings Call Transcript") == "2026Q3"
    assert _extract_period("Q3 2026 Financial Results Conference Call") == "2026Q3"
    assert _extract_period("Tencent 3Q26 Earnings Call") == "2026Q3"
    assert _extract_period("Third Quarter 2026 Earnings Conference Call") == "2026Q3"
    assert _extract_period("贵州茅台2026年第三季度业绩说明会纪要") == "2026Q3"
    assert _extract_period("贵州茅台2026年半年度业绩说明会") == "2026H1"
    assert _extract_period("Interim Results 2026H2 Update") == "2026H2"
    assert _extract_period("2025年度业绩说明会记录") == "2025FY"


def test_transcript_no_stale_cache_short_circuit_and_stockanalysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_config(tmp_path)
    store = IrMaterialsStore(cfg.ir_root)
    provider = TranscriptProvider(config=cfg, store=store)

    # Seed an older 2026Q2 archive
    tdir = store.transcript_dir("usAAPL")
    tdir.mkdir(parents=True, exist_ok=True)
    old_file = tdir / "2026Q2_transcript.md"
    old_file.write_text("# usAAPL 2026Q2 transcript\nOld quarter content", encoding="utf-8")

    # Requesting period="2026Q3" MUST NOT short-circuit to 2026Q2
    index_md = (
        "# Apple Transcripts\n"
        "- [Q3 2026](https://stockanalysis.com/quote/AAPL/transcripts/q3-2026/)\n"
        "- [Q2 2026](https://stockanalysis.com/quote/AAPL/transcripts/q2-2026/)\n"
        + ("padding " * 100)
    )
    body_md = (
        "Apple Inc. Third Quarter 2026 Earnings Call Transcript\n"
        "Tim Cook: Revenue grew strongly across Services and iPhone.\n"
        + ("Detailed Q&A discussion on gross margin and capital allocation. " * 20)
    )

    def fake_get(url: str, **kwargs: Any) -> str:
        if url.endswith("/transcripts/"):
            return index_md
        if "q3-2026" in url:
            return body_md
        raise RuntimeError(f"Unexpected URL: {url}")

    monkeypatch.setattr(transcript_mod, "http_get", fake_get)

    env = provider.fetch("transcript", "usAAPL", period="2026Q3")
    ok, errs = check_envelope("transcript", env.to_dict())
    assert ok, errs
    assert env.data["period"] == "2026Q3"
    saved = Path(env.data["path"])
    assert saved.name == "2026Q3_transcript.md"
    saved_text = saved.read_text(encoding="utf-8")
    assert "Tim Cook" in saved_text
    assert "层级: L3" in saved_text
    assert "URL: https://stockanalysis.com/quote/AAPL/transcripts/q3-2026/" in saved_text

    # H8 header check compatibility via earnings-teardown/_transcript_util.py
    import importlib.util

    tu_path = Path(__file__).resolve().parents[2] / "earnings-teardown" / "scripts" / "_transcript_util.py"
    tu_spec = importlib.util.spec_from_file_location("_test_transcript_util", tu_path)
    assert tu_spec is not None and tu_spec.loader is not None
    tu_mod = importlib.util.module_from_spec(tu_spec)
    tu_spec.loader.exec_module(tu_mod)
    assert tu_mod.header_missing_fields(saved_text) == []
    assert tu_mod.parse_header(saved_text) == ("L3", [])

    # Now requesting period="2026Q3" again hits local cache without HTTP
    monkeypatch.setattr(
        transcript_mod,
        "http_get",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should hit cache")),
    )
    env_cached = provider.fetch("transcript", "usAAPL", period="2026Q3")
    assert env_cached.data["source"] == "本地存档"
    assert env_cached.data["period"] == "2026Q3"


def test_transcript_cninfo_ir_pdf_to_txt_and_empty_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_config(tmp_path)
    store = IrMaterialsStore(cfg.ir_root)
    provider = TranscriptProvider(config=cfg, store=store)

    ir_pdf = _make_pdf_bytes(
        "贵州茅台2026年半年度业绩说明会及投资者关系活动记录表管理层回答关于渠道库存与分红政策问题详细纪要",
        pages=2,
    )

    def fake_get(url: str, **kwargs: Any) -> str:
        assert kwargs.get("use_proxy") is False
        return json.dumps(
            {
                "announcements": [
                    {
                        "secCode": "600519",
                        "announcementTitle": "贵州茅台2026年半年度业绩说明会投资者关系活动记录表",
                        "adjunctUrl": "finalpage/2026-08-25/ir_2026h1.PDF",
                    }
                ]
            }
        )

    monkeypatch.setattr(transcript_mod, "http_get", fake_get)
    monkeypatch.setattr(transcript_mod, "http_get_bytes", lambda url, **kw: ir_pdf)

    # Requesting 2026Q3 when actual PDF says 2026年半年度 -> saves as 2026H1 with mismatch warning
    env = provider.fetch("transcript", "sh600519", period="2026Q3", name="贵州茅台")
    ok, errs = check_envelope("transcript", env.to_dict())
    assert ok, errs
    assert env.data["period"] == "2026H1"
    assert any("不一致" in n for n in env.notes)
    assert Path(env.data["path"]).name == "2026H1_transcript.md"
    cn_text = Path(env.data["path"]).read_text(encoding="utf-8")
    assert "渠道库存" in cn_text
    assert "层级: L1\n" in cn_text

    import importlib.util

    tu_path = Path(__file__).resolve().parents[2] / "earnings-teardown" / "scripts" / "_transcript_util.py"
    tu_spec = importlib.util.spec_from_file_location("_test_transcript_util", tu_path)
    assert tu_spec is not None and tu_spec.loader is not None
    tu_mod = importlib.util.module_from_spec(tu_spec)
    tu_spec.loader.exec_module(tu_mod)
    assert tu_mod.header_missing_fields(cn_text) == []
    assert tu_mod.parse_header(cn_text) == ("L1", [])

    # Exhausted all sources -> explicit not-found payload (must still pass envelope validation,
    # otherwise the whole domain aborts instead of returning the manual retrieval guide)
    monkeypatch.setattr(transcript_mod, "http_get", lambda *a, **kw: json.dumps({"announcements": []}))
    env_empty = provider.fetch("transcript", "sh600519", period="2026Q4", use_cache=False)
    assert env_empty.data["kind"] == "none"
    assert env_empty.data["files"] == []
    assert "path" not in env_empty.data
    empty_ok, empty_errs = check_envelope("transcript", env_empty.to_dict())
    assert empty_ok, empty_errs
    assert any("巨潮投关公告" in n for n in env_empty.notes)
    assert any("人工检索指引" in n for n in env_empty.notes)


def test_cninfo_events_paginates_and_captures_detention_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_config(tmp_path)
    provider = CninfoProvider(config=cfg, store=IrMaterialsStore(cfg.ir_root))
    calls: list[dict[str, Any]] = []

    def fake_post(url: str, data: dict[str, Any], **kwargs: Any) -> str:
        assert kwargs.get("use_proxy") is False
        if "topSearch/query" in url:
            return json.dumps([{"code": "600519", "orgId": "gssh0600519"}])
        calls.append(dict(data))
        pg = int(data.get("pageNum", 1))
        if pg == 1:
            items = [
                {
                    "announcementId": f"id-{i}",
                    "announcementTitle": f"贵州茅台2026年公告{i}",
                    "announcementTime": 1790000000000 - i * 86400000,
                    "adjunctUrl": f"finalpage/2026-09/doc_{i}.PDF",
                    "announcementTypeName": "日常经营",
                }
                for i in range(30)
            ]
        elif pg == 2:
            items = [
                {
                    "announcementId": "detention-004",
                    "announcementTitle": "贵州茅台关于收到《留置通知书》的公告（临2026-004）",
                    "announcementTime": 1775000000000,
                    "adjunctUrl": "finalpage/2026-04/detention_004.PDF",
                    "announcementTypeName": "临时公告",
                },
                {
                    "announcementId": "en-skip",
                    "announcementTitle": "Kweichow Moutai English Announcement Summary",
                    "announcementTime": 1774900000000,
                    "adjunctUrl": "finalpage/2026-04/en.PDF",
                    "announcementTypeName": "英文",
                },
            ]
        else:
            items = []
        return json.dumps({"announcements": items})

    monkeypatch.setattr(cninfo_mod, "http_post_form", fake_post)
    assert provider.supports("events", "sh600519")
    env = provider.fetch("events", "sh600519", days=540, limit=100)
    ok, errs = check_envelope("events", env.to_dict())
    assert ok, errs
    assert len(calls) == 2
    notices = env.data["notices"]
    assert any("临2026-004" in n["title"] and n["url"].startswith("https://static.cninfo.com.cn/") for n in notices)
    assert not any("English Announcement" in n["title"] for n in notices)


def test_sec_edgar_events_prioritizes_8k_and_def14a_over_form4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datetime
    from providers import sec_edgar as sec_edgar_mod

    cfg = _make_config(tmp_path)
    provider = SecEdgarProvider(config=cfg, store=IrMaterialsStore(cfg.ir_root))
    today = datetime.date.today()
    recent_date = (today - datetime.timedelta(days=10)).isoformat()
    earlier_date = (today - datetime.timedelta(days=90)).isoformat()

    forms = ["4"] * 50 + ["8-K", "DEF 14A", "10-K"]
    dates = [(today - datetime.timedelta(days=i)).isoformat() for i in range(50)] + [
        recent_date,
        earlier_date,
        earlier_date,
    ]
    accs = [f"0000320193-26-{i:06d}" for i in range(len(forms))]
    docs = [f"doc_{i}.htm" for i in range(len(forms))]
    descs = ["FORM 4"] * 50 + ["Current Report", "Proxy Statement", "Annual Report"]
    items_col: list[list[str]] = [[] for _ in range(50)] + [["5.02", "8.01"], [], []]

    def fake_get(url: str, **kwargs: Any) -> str:
        if "company_tickers.json" in url:
            return json.dumps({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}})
        if "CIK0000320193.json" in url:
            return json.dumps(
                {
                    "filings": {
                        "recent": {
                            "form": forms,
                            "filingDate": dates,
                            "reportDate": dates,
                            "accessionNumber": accs,
                            "primaryDocument": docs,
                            "primaryDocDescription": descs,
                            "items": items_col,
                        }
                    }
                }
            )
        raise RuntimeError(f"Unexpected URL: {url}")

    monkeypatch.setattr(sec_edgar_mod, "http_get", fake_get)
    assert provider.supports("events", "usAAPL")
    env = provider.fetch("events", "usAAPL", days=540, limit=100)
    ok, errs = check_envelope("events", env.to_dict())
    assert ok, errs
    notices = env.data["notices"]
    titles = [n["title"] for n in notices]
    assert any("8-K" in t and "5.02" in t for t in titles)
    assert any("DEF 14A" in t for t in titles)
    assert any("10-K" in t for t in titles)
    # Form 4 entries are capped at <= 5 so insider trades never drown material events
    form4_count = sum(1 for n in notices if n.get("form") == "4")
    assert form4_count <= 5


def test_hkex_events_and_manifest_risk_events_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from builders.companion import build_manifest
    from core.protocol import Envelope

    cfg = _make_config(tmp_path)
    provider = HkexProvider(config=cfg, store=IrMaterialsStore(cfg.ir_root))
    assert provider.supports("events", "hk00700")
    monkeypatch.setattr(provider, "_get_stock_id", lambda bare: "1000")
    monkeypatch.setattr(
        provider,
        "_search",
        lambda stock_id, d_from, d_to: [
            {"title": "2026年第三季度業績公佈", "date": "18/11/2026 17:00", "link": "/listedco/listconews/sehk/2026/1118/a.pdf"}
        ],
    )
    env = provider.fetch("events", "hk00700", days=540, limit=50)
    ok, errs = check_envelope("events", env.to_dict())
    assert ok, errs
    assert env.data["notices"][0]["time"].startswith("2026-11-18")
    assert env.data["notices"][0]["url"].startswith("https://www1.hkexnews.hk/")

    # build_manifest must read risk_events (not only risks/risk)
    cn_ev = Envelope(
        domain="events",
        symbol="sh600519",
        provider="cninfo",
        data={
            "notices": [{"title": "公告A", "time": "2026-10-30 18:00:00"}],
            "risk_events": [{"type": "监管问询", "date": "2026-05-01"}],
        },
    )
    manifest = build_manifest("sh600519", "FY2026Q3", events_env=cn_ev)
    assert manifest["events"]["risks"] == [{"type": "监管问询", "date": "2026-05-01"}]


def test_providers_caller_error_and_hygiene() -> None:
    p = CninfoProvider()
    with pytest.raises(CallerError):
        p.fetch("quote", "sh600519")
    with pytest.raises(CallerError):
        p.fetch("filings", "usAAPL")

    root = Path(__file__).resolve().parents[1] / "scripts" / "providers"
    forbidden = (
        "/Users/",
        "/home/",
        "yapex-skills",
        "acorn-mono",
        ".hermes",
        ".workbuddy",
        "openspace-shared",
        "subprocess",
    )
    for fname in ("cninfo.py", "hkex.py", "sec_edgar.py", "transcript.py"):
        content = (root / fname).read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in content, f"Forbidden token {token!r} found in {fname}"


def test_transcript_rejects_path_traversal_and_sec_edgar_honors_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_config(tmp_path, proxy="http://127.0.0.1:7890")
    store = IrMaterialsStore(cfg.ir_root)

    # 1) TranscriptProvider 拒绝路径穿越 period
    t_prov = TranscriptProvider(config=cfg, store=store)
    with pytest.raises(CallerError):
        t_prov.fetch("transcript", "usAAPL", period="../evil")

    # 2) SecEdgarProvider 在配置 proxy 时透传 use_proxy=True, proxy=cfg.proxy（不得写死 False）
    import providers.sec_edgar as sec_edgar_mod

    seen_proxy: list[tuple[bool, Any]] = []

    def fake_get(url: str, **kwargs: Any) -> str:
        seen_proxy.append((bool(kwargs.get("use_proxy")), kwargs.get("proxy")))
        if "company_tickers.json" in url:
            return json.dumps({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}})
        return json.dumps(
            {
                "filings": {
                    "recent": {
                        "form": ["10-K"],
                        "filingDate": ["2025-11-01"],
                        "accessionNumber": ["0000320193-25-000010"],
                        "primaryDocument": ["aapl-20250927.htm"],
                        "reportDate": ["2025-09-27"],
                    },
                    "files": [],
                }
            }
        )

    def fake_get_bytes(url: str, **kwargs: Any) -> bytes:
        seen_proxy.append((bool(kwargs.get("use_proxy")), kwargs.get("proxy")))
        return b"<html><body>" + (b"Apple Annual Report. " * 6000) + b"</html>"

    monkeypatch.setattr(sec_edgar_mod, "http_get", fake_get)
    monkeypatch.setattr(sec_edgar_mod, "http_get_bytes", fake_get_bytes)
    s_prov = SecEdgarProvider(config=cfg, store=store)
    env = s_prov.fetch("filings", "usAAPL", year=2025, kind="report")
    assert env.data["kind"] == "txt"
    assert env.data["format"] == "sec_10k_html"
    assert seen_proxy and all(u is True and p == "http://127.0.0.1:7890" for u, p in seen_proxy), seen_proxy


def test_transcript_roic_fetch_cleaning_and_no_hot_cache_for_not_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_config(tmp_path)
    store = IrMaterialsStore(cfg.ir_root)
    prov = TranscriptProvider(config=cfg, store=store)

    nav_lines = "\n".join(
        [
            "Title: Trip.com Group Ltd. (TCOM) Q3 FY2026 Earnings Call Transcript",
            "URL Source: https://roic.ai/quote/TCOM/transcripts/2026-year/3-quarter",
            "Published Time: 2026-12-02",
            "Markdown Content:",
            "[ROIC AI](https://www.roic.ai/)",
            "Open Transcript List",
            "# Q3 FY2026 · Earnings Call Transcript December 2, 2026",
            "Audio 0:00 54:38",
            "Operator",
        ]
    )
    body_para = (
        "Good morning and welcome to Trip.com Group third quarter of 2026 earnings conference call. "
        "International gross bookings grew roughly 50% year over year with resilient inbound demand. "
    )
    body_lines = "\n\n".join(
        [f"James Liang\n{body_para}" for _ in range(10)]
        + [f"Jane Sun\n{body_para}" for _ in range(8)]
    )
    footer_lines = "\n".join(
        [
            "## Q3 FY2026 documents",
            "[View all](https://www.roic.ai/quote/TCOM/documents)",
            "ROIC AI",
            "© 2026 ROIC AI, Inc.",
        ]
    )
    roic_page = f"{nav_lines}\n\n{body_lines}\n\n{footer_lines}\n"
    requested_urls: list[str] = []

    def fake_get(url: str, **kwargs: Any) -> str:
        requested_urls.append(url)
        if "roic.ai/quote/TCOM/transcripts/2026-year/3-quarter" in url:
            return roic_page
        return ""

    monkeypatch.setattr(transcript_mod, "http_get", fake_get)
    env = prov.fetch("transcript", "usTCOM", period="2026Q3")
    assert env.data["kind"] == "file"
    assert env.data["period"] == "2026Q3"
    saved = Path(env.data["path"])
    assert saved.name == "2026Q3_transcript.md"
    txt = saved.read_text(encoding="utf-8")
    assert "来源: roic.ai (" in txt
    assert "URL: https://roic.ai/quote/TCOM/transcripts/2026-year/3-quarter" in txt
    assert "拉取日:" in txt
    assert "层级:" in txt
    assert "Title: Trip.com Group Ltd. (TCOM) Q3 FY2026 Earnings Call Transcript" in txt
    assert "Published Time: 2026-12-02" in txt
    assert "[ROIC AI]" not in txt
    assert "## Q3 FY2026 documents" not in txt
    assert "© 2026 ROIC AI, Inc." not in txt
    assert "International gross bookings grew roughly 50%" in txt

    # Verify _prepare_transcript does NOT hot-cache "not_available"
    import importlib.util
    from datetime import date as _date

    mp_path = Path(__file__).resolve().parents[1] / "scripts" / "builders" / "material_preparer.py"
    spec = importlib.util.spec_from_file_location("_test_material_preparer", mp_path)
    assert spec and spec.loader
    mp_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mp_mod)

    cdir = store.company_dir("hk09961")
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "materials_index.json").write_text(
        json.dumps(
            {
                "transcripts": {
                    "status": "not_available",
                    "target_period": "2026Q3",
                    "latest_path": None,
                    "provider": "transcript",
                    "index": [],
                }
            }
        ),
        encoding="utf-8",
    )
    called_syms: list[str] = []

    class _FakeEng:
        def get(self, domain: str, symbol: str, **kwargs: Any) -> Any:
            called_syms.append(f"{domain}:{symbol}")
            return prov.fetch(domain, symbol, **kwargs) if symbol == "usTCOM" else type(
                "_Env", (), {"data": {"kind": "none"}, "provider": "transcript"}
            )()

    out = mp_mod._prepare_transcript(
        eng=_FakeEng(),
        ir=store,
        canon="hk09961",
        resolved_name="携程集团",
        latest_filing={"period": "2026Q3"},
        mkt="hk",
        ref_date=_date(2026, 12, 23),
        refresh=False,
    )
    assert "transcript:hk09961" in called_syms
    assert "transcript:usTCOM" in called_syms
    assert not out.get("hot_cache_hit")
    assert out["status"] in ("downloaded", "cached")
    assert out["dual_listed_fallback"] == "usTCOM"


