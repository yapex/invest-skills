"""Tests for data-pipeline MinerU (.md-first) integration and PyMuPDF fallback."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pymupdf
import pytest

from builders.filing_fetcher import _extract_unconverted_pdf, _pick_pdf_without_txt
from builders.filings_fallback import (
    _pick_filing_for_period,
    extract_cn_field_from_text,
    extract_hk_field_from_text,
)
from storage.ir_materials import IrMaterialsStore


def _make_sample_pdf(path: Path, text: str = "合并资产负债表 货币资金 46,508,328,658.44 单位:人民币元\n" * 4) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    try:
        for idx in (1, 2):
            page = doc.new_page(width=595, height=842)
            page.insert_text((50, 72), f"第{idx}页 {text}", fontname="china-s", fontsize=11)
        doc.save(str(path))
    finally:
        doc.close()
    return path


def _mock_convert_transport(pages: list[dict], *, fail: bool = False) -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        if fail:
            raise httpx.ConnectError("service offline", request=request)
        if request.url.path == "/v1/convert":
            return httpx.Response(
                200,
                json={
                    "markdown": "\n\n".join(p["markdown"] for p in pages),
                    "pages": pages,
                    "assets": [],
                    "meta": {"cached": False, "effective_tier": "standard", "page_count": len(pages)},
                },
            )
        return httpx.Response(404)

    return httpx.MockTransport(_handler)


def _mock_jobs_transport(results_by_path: dict[str, list[dict]]) -> httpx.MockTransport:
    submitted: dict[str, list[dict]] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/jobs" and request.method == "POST":
            body = json.loads(request.content.decode("utf-8"))
            job_id = "job-test-1"
            items = []
            for idx, item in enumerate(body["items"]):
                pages = results_by_path[item["path"]]
                items.append(
                    {
                        "index": idx,
                        "path": item["path"],
                        "status": "completed",
                        "result": {
                            "markdown": "\n\n".join(p["markdown"] for p in pages),
                            "pages": pages,
                            "assets": [],
                            "meta": {"cached": False, "effective_tier": "basic", "page_count": len(pages)},
                        },
                        "error": None,
                    }
                )
            submitted[job_id] = items
            return httpx.Response(
                202,
                json={
                    "job_id": job_id,
                    "status": "queued",
                    "total": len(items),
                    "completed": 0,
                    "failed": 0,
                    "created_at": 0.0,
                    "updated_at": 0.0,
                    "items": [],
                },
            )
        if request.url.path == "/v1/jobs/job-test-1" and request.method == "GET":
            items = submitted["job-test-1"]
            return httpx.Response(
                200,
                json={
                    "job_id": "job-test-1",
                    "status": "completed",
                    "total": len(items),
                    "completed": len(items),
                    "failed": 0,
                    "created_at": 0.0,
                    "updated_at": 0.0,
                    "items": items,
                },
            )
        return httpx.Response(404)

    return httpx.MockTransport(_handler)


def test_pdf_to_md_uses_mineru_and_writes_page_markers(tmp_path: Path) -> None:
    ir = IrMaterialsStore(tmp_path / "ir")
    pdf = _make_sample_pdf(ir.company_dir("600519.SH") / "600519_test_2025_an.pdf")
    pages = [
        {"page_number": 1, "markdown": "## 合并资产负债表\n\n单位:人民币元\n\n| 货币资金 | 1,000,000.00 |"},
        {"page_number": 2, "markdown": "## 合并利润表\n\n| 营业收入 | 2,500,000.00 |"},
    ]
    out = ir.pdf_to_md(pdf, base_url="http://mineru.local", transport=_mock_convert_transport(pages))
    assert out == pdf.with_suffix(".md")
    text = out.read_text(encoding="utf-8")
    assert "<!-- page: 1 -->" in text
    assert "<!-- page: 2 -->" in text
    assert "合并资产负债表" in text
    assert "| 营业收入 | 2,500,000.00 |" in text


def test_pdf_to_md_falls_back_to_pymupdf_when_service_offline(tmp_path: Path) -> None:
    ir = IrMaterialsStore(tmp_path / "ir")
    pdf = _make_sample_pdf(ir.company_dir("600519.SH") / "600519_offline_2025_an.pdf")
    out = ir.pdf_to_md(pdf, base_url="http://mineru.local", transport=_mock_convert_transport([], fail=True))
    assert out == pdf.with_suffix(".md")
    text = out.read_text(encoding="utf-8")
    assert "<!-- page: 1 -->" in text
    assert "货币资金" in text


def test_batch_pdf_to_txt_uses_mineru_jobs_and_writes_md(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import storage.mineru_client as mc

    ir = IrMaterialsStore(tmp_path / "ir")
    cdir = ir.company_dir("600519.SH")
    p1 = _make_sample_pdf(cdir / "600519_a_2024_an.pdf")
    p2 = _make_sample_pdf(cdir / "600519_b_2025_an.pdf")

    transport = _mock_jobs_transport(
        {
            str(p1.resolve()): [
                {
                    "page_number": 1,
                    "markdown": "## A 公司 2024 年度财务报告\n\n单位:人民币元\n\n| 项目 | 附注 | 本期发生额 | 上期发生额 |\n| --- | --- | ---: | ---: |\n| 营业收入 | (五)1 | 100,000,000.00 | 90,000,000.00 |",
                }
            ],
            str(p2.resolve()): [
                {
                    "page_number": 1,
                    "markdown": "## B 公司 2025 年度财务报告\n\n单位:人民币元\n\n| 项目 | 附注 | 本期发生额 | 上期发生额 |\n| --- | --- | ---: | ---: |\n| 营业收入 | (五)1 | 200,000,000.00 | 180,000,000.00 |",
                }
            ],
        }
    )
    monkeypatch.setenv("MINERU_SERVICE_ENABLED", "1")
    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", transport)

    res = ir.batch_pdf_to_txt([p1, p2])
    assert res[p1] == p1.with_suffix(".md")
    assert res[p2] == p2.with_suffix(".md")
    assert "<!-- page: 1 -->" in p1.with_suffix(".md").read_text(encoding="utf-8")
    assert "200" in p2.with_suffix(".md").read_text(encoding="utf-8")


def test_filings_fallback_prefers_md_over_txt_and_parses_tables(tmp_path: Path) -> None:
    ir = IrMaterialsStore(tmp_path / "ir")
    cdir = ir.company_dir("00388.HK")
    cdir.mkdir(parents=True, exist_ok=True)
    old_txt = cdir / "00388_hkex_2025_an.txt"
    old_txt.write_text("legacy empty text\n", encoding="utf-8")
    new_md = cdir / "00388_hkex_2025_an.md"
    hk_md = (
        "<!-- page: 83 -->\n\n"
        "## 綜合收益表\n\n"
        "人民幣百萬元\n\n"
        "| 項目 | 附註 | 2025 | 2024 |\n"
        "| --- | --- | ---: | ---: |\n"
        "| 收入 | 5 | 23,745 | 17,346 |\n\n"
        "<!-- page: 84 -->\n\n"
        "## 綜合財務狀況表\n\n"
        "<table><tr><td>資產總額</td><td>120,500</td><td>98,200</td></tr></table>\n"
    )
    new_md.write_text(hk_md, encoding="utf-8")

    found = ir.find_filings("00388.HK")
    assert new_md in found
    picked = _pick_filing_for_period(found, "FY2025")
    assert picked == new_md

    hk_hit, hk_err = extract_hk_field_from_text(hk_md, "total_revenue", "hk00388/00388_hkex_2025_an.md")
    assert hk_err is None and hk_hit is not None
    assert hk_hit.value_mn == pytest.approx(23745.0, abs=0.1)

    cn_md = (
        "<!-- page: 147 -->\n\n"
        "## 合并利润表\n\n"
        "单位:人民币元\n\n"
        "| 项目 | 附注 | 本期发生额 | 上期发生额 |\n"
        "| --- | --- | ---: | ---: |\n"
        "| 营业收入 | (五)1 | 46,508,328,658.44 | 36,271,488,337.03 |\n\n"
        "<table><tr><td>货币资金</td><td>(五)2</td><td>12,000,000,000.00</td><td>10,000,000,000.00</td></tr></table>\n"
    )
    cn_hit, cn_err = extract_cn_field_from_text(cn_md, "operating_revenue", "sz002415/2025_an.md")
    assert cn_err is None and cn_hit is not None
    assert cn_hit.value_mn == pytest.approx(46508.3287, abs=0.01)

    cash_hit, cash_err = extract_cn_field_from_text(cn_md, "cash_and_equivalents", "sz002415/2025_an.md")
    assert cash_err is None and cash_hit is not None
    assert cash_hit.value_mn == pytest.approx(12000.0, abs=0.01)


def test_pick_pdf_without_txt_skips_when_sibling_md_exists(tmp_path: Path) -> None:
    pdf = tmp_path / "600519_moutai_2025_an.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    md = pdf.with_suffix(".md")
    md.write_text("<!-- page: 1 -->\n\n## 2025 年报\n", encoding="utf-8")

    assert _pick_pdf_without_txt([pdf, md], "FY2025") is None
    assert _extract_unconverted_pdf({"pdf_path": str(pdf)}) is None


def test_hk_standalone_unit_header_and_exact_md_source_line() -> None:
    from builders.filings_fallback import _normalize_markdown_lines

    hk_md = "\n".join(
        [
            "<!-- page: 83 -->",  # line 1
            "",  # line 2
            "## 綜合收益表",  # line 3
            "",  # line 4
            "| 項目 | 附註 | 2025 百萬元 | 2024 百萬元 |",  # line 5
            "| --- | --- | ---: | ---: |",  # line 6
            "| 收入 | 5 | 23,745 | 17,346 |",  # line 7
            "",  # line 8
            "<!-- page: 84 -->",  # line 9
            "",  # line 10
            "<table>",  # line 11
            "<tr><td>資產總額</td><td>120,500</td></tr>",  # line 12
            "</table>",  # line 13
        ]
    )
    hit, err = extract_hk_field_from_text(hk_md, "total_revenue", "hk00388/00388_hkex_2025_an.md")
    assert err is None and hit is not None
    assert hit.value_mn == pytest.approx(23745.0, abs=0.1)
    assert hit.source["line"] == 7

    asset_hit, asset_err = extract_hk_field_from_text(hk_md, "total_assets", "hk00388/00388_hkex_2025_an.md")
    assert asset_err is None and asset_hit is not None
    assert asset_hit.value_mn == pytest.approx(120500.0, abs=0.1)
    assert asset_hit.source["line"] == 12

    # Plain .txt containing a stray pipe and angle brackets must NOT be mangled by Markdown normalization.
    raw_txt = ["科目A | 备注<注1> 123", "营业收入 456"]
    assert _normalize_markdown_lines(raw_txt, is_markdown=False) == raw_txt
    assert _normalize_markdown_lines(raw_txt, is_markdown=None) == raw_txt


def test_blank_multipage_pdf_fails_min_chars_despite_page_markers(tmp_path: Path) -> None:
    ir = IrMaterialsStore(tmp_path / "ir")
    pdf = ir.company_dir("600519.SH") / "600519_blank_2025_an.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for _ in range(5):
        doc.new_page(width=595, height=842)
    doc.save(str(pdf))
    doc.close()

    # 1) PyMuPDF fallback .md rejects 5 empty pages even though 5 `<!-- page: N -->` comments > 50 chars.
    with pytest.raises(ValueError, match="min_chars"):
        ir.pdf_to_md(pdf, base_url="http://mineru.local", transport=_mock_convert_transport([], fail=True))

    # 2) MinerU returning 5 empty pages also fails min_chars and falls through to PyMuPDF ValueError.
    empty_pages = [{"page_number": i, "markdown": ""} for i in range(1, 6)]
    with pytest.raises(ValueError, match="min_chars"):
        ir.pdf_to_md(pdf, base_url="http://mineru.local", transport=_mock_convert_transport(empty_pages))


def test_cninfo_and_hkex_step1_cache_hit_reports_md_kind(tmp_path: Path) -> None:
    from providers.cninfo import CninfoProvider
    from providers.hkex import HkexProvider

    ir = IrMaterialsStore(tmp_path / "ir")
    cn_dir = ir.company_dir("600519.SH")
    cn_dir.mkdir(parents=True, exist_ok=True)
    cn_md = cn_dir / "600519_贵州茅台_2025_an.md"
    cn_md.write_text("<!-- page: 1 -->\n\n## 2025 年报\n", encoding="utf-8")
    cn_prov = CninfoProvider(store=ir)
    cn_env = cn_prov.fetch("filings", "600519.SH", kind="report", year=2025)
    assert cn_env.data["kind"] == "md"
    assert cn_env.data["md_path"] == str(cn_md)
    assert "txt_path" not in cn_env.data

    hk_dir = ir.company_dir("00700.HK")
    hk_dir.mkdir(parents=True, exist_ok=True)
    hk_md = hk_dir / "00700_腾讯控股_2025_an.md"
    hk_md.write_text("<!-- page: 1 -->\n\n## 2025 Annual Report\n", encoding="utf-8")
    hk_prov = HkexProvider(store=ir)
    hk_env = hk_prov.fetch("filings", "00700.HK", kind="report", year=2025)
    assert hk_env.data["kind"] == "md"
    assert hk_env.data["md_path"] == str(hk_md)
    assert "txt_path" not in hk_env.data


def test_filings_fallback_ignores_deferred_section_comments_and_keeps_exact_lines() -> None:
    hk_md = "\n".join(
        [
            '<!-- section-deferred: id="sec-01" pages="1-5" title="封面與目錄" tier="C" -->',  # line 1
            "",  # line 2
            '<!-- section-deferred: id="sec-02" pages="86-120" title="企業管治報告" tier="C" -->',  # line 3
            "",  # line 4
            "<!-- page: 143 -->",  # line 5
            "",  # line 6
            "## 綜合收益表",  # line 7
            "",  # line 8
            "| 項目 | 附註 | 2025 百萬元 | 2024 百萬元 |",  # line 9
            "| --- | --- | ---: | ---: |",  # line 10
            "| 收入 | 5 | 23,745 | 17,346 |",  # line 11
        ]
    )
    hit, err = extract_hk_field_from_text(hk_md, "total_revenue", "hk00388/00388_hkex_2025_an.md")
    assert err is None and hit is not None
    assert hit.value_mn == pytest.approx(23745.0, abs=0.1)
    assert hit.source["line"] == 11


def test_batch_convert_via_mineru_defaults_to_low_priority(tmp_path: Path) -> None:
    import json
    import httpx
    from storage.mineru_client import batch_convert_via_mineru

    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    captured: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/jobs":
            body = json.loads(req.content.decode("utf-8"))
            captured.append(body)
            return httpx.Response(202, json={"job_id": "j-1"})
        if req.method == "GET" and req.url.path == "/v1/jobs/j-1":
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "items": [
                        {
                            "path": str(pdf.resolve()),
                            "status": "completed",
                            "result": {"pages": [{"page_number": 1, "markdown": "hello"}]},
                        }
                    ],
                },
            )
        return httpx.Response(404)

    out = batch_convert_via_mineru([pdf], base_url="http://mineru.local", transport=httpx.MockTransport(handler))
    assert out is not None and pdf in out
    assert captured[0]["items"][0]["priority"] == "low"
