"""Unit tests for enrich_capsule.py fail-closed gates and dossier_core historical_intel ingestion."""

from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import enrich_capsule as ec  # noqa: E402


def test_clean_intel_item_three_fail_closed_gates() -> None:
    forb = r"iPhone X|TCJA|2024.{0,4}暴跌"

    # Valid historical item passes
    ok_item, reason = ec._clean_intel_item(
        "Apple <b>FY2016</b> services margin expansion",
        "Competition intensifies with Android OEMs in 2016.",
        "https://news.google.com/rss/articles/abc123",
        "Reuters",
        "https://www.reuters.com",
        "Mon, 24 Oct 2016 12:00:00 GMT",
        as_of="2016-11-01",
        forbidden_regex=forb,
    )
    assert reason is None and ok_item is not None
    assert ok_item["date"] == "2016-10-24"
    assert "<b>" not in ok_item["title"]

    # Missing pub date dropped
    item, reason = ec._clean_intel_item(
        "Apple risk", "", "https://reuters.com/a", "Reuters", "https://reuters.com", "",
        as_of="2016-11-01", forbidden_regex=forb,
    )
    assert item is None and reason == "missing_pub_date"

    # Future pub date dropped
    item, reason = ec._clean_intel_item(
        "Apple Q4", "", "https://reuters.com/a", "Reuters", "https://reuters.com", "Fri, 04 Nov 2016 12:00:00 GMT",
        as_of="2016-11-01", forbidden_regex=forb,
    )
    assert item is None and reason == "future_pub_date"

    # Blocked evergreen domain/source dropped
    item, reason = ec._clean_intel_item(
        "Apple Inc.", "", "https://en.wikipedia.org/wiki/Apple_Inc.", "Wikipedia", "https://en.wikipedia.org",
        "Mon, 24 Oct 2016 12:00:00 GMT", as_of="2016-11-01", forbidden_regex=forb,
    )
    assert item is None and reason == "blocked_domain"

    # Forbidden regex dropped
    item, reason = ec._clean_intel_item(
        "Upcoming iPhone X rumors", "", "https://reuters.com/a", "Reuters", "https://reuters.com",
        "Mon, 24 Oct 2016 12:00:00 GMT", as_of="2016-11-01", forbidden_regex=forb,
    )
    assert item is None and reason is not None and reason.startswith("forbidden_regex")

    # Future year (> cutoff_year) dropped
    item, reason = ec._clean_intel_item(
        "Apple 2017 outlook", "", "https://reuters.com/a", "Reuters", "https://reuters.com",
        "Mon, 24 Oct 2016 12:00:00 GMT", as_of="2016-11-01", forbidden_regex=forb,
    )
    assert item is None and reason == "future_year:2017"

    # Future ISO date dropped
    item, reason = ec._clean_intel_item(
        "Apple event on 2016-11-15", "", "https://reuters.com/a", "Reuters", "https://reuters.com",
        "Mon, 24 Oct 2016 12:00:00 GMT", as_of="2016-11-01", forbidden_regex=forb,
    )
    assert item is None and reason == "future_iso_date:2016-11-15"


def test_clean_and_check_transcript_strips_modern_footer_but_keeps_guidance() -> None:
    body = (
        "Prepared Remarks\n"
        "Operator: Welcome to the Q4 2016 earnings call.\n"
        "CFO: Looking into fiscal 2017 we guide revenue between 76 and 78 billion dollars. "
        + ("Gross margin expectations remain stable across our ecosystem products and services. " * 10)
        + "\nCopyright © 2026 StockAnalysis.com All Rights Reserved\n"
    )
    cleaned, reason = ec._clean_and_check_transcript(body, as_of="2016-11-01", forbidden_regex=r"iPhone X")
    assert reason is None and cleaned is not None
    assert "fiscal 2017" in cleaned
    assert "2026 StockAnalysis" not in cleaned

    bad_cleaned, bad_reason = ec._clean_and_check_transcript(
        body + "\nWe later launched iPhone X.", as_of="2016-11-01", forbidden_regex=r"iPhone X"
    )
    assert bad_cleaned is None and bad_reason == "forbidden_regex:iPhone X"


def test_infer_cn_period() -> None:
    assert ec._infer_cn_period("2021年第一季度业绩说明会", "2021-04-30") == "2021Q1"
    assert ec._infer_cn_period("2020年度业绩说明会", "2021-04-20") == "2020FY"
    assert ec._infer_cn_period("海康威视：2021年4月18日-2021年4月30日投资者关系活动记录表", "2021-04-30") == "2021Q1"


def test_dossier_core_ingests_historical_intel_as_l3(tmp_path: Path) -> None:
    shared_scripts = Path(__file__).resolve().parents[2] / "invest-shared" / "scripts"
    if str(shared_scripts) not in sys.path:
        sys.path.insert(0, str(shared_scripts))
    import dossier_core as dc

    f = tmp_path / "2021-05-05_historical_intel.md"
    f.write_text("# 海康威视历史外部情报简报\n- [2020-08-18] 实体清单梳理\n", encoding="utf-8")
    assert dc._classify_companion(f, f.name) == "historical_intel"
    entries, _ = dc.extract_companion_materials([f], budget_chars=12000, start_ref_num=10, materials_dir=tmp_path)
    assert len(entries) == 1
    assert entries[0]["category"] == "historical_intel"
    assert entries[0]["level"] == "L3-历史情报"
    assert entries[0]["ref_num"] == 10


def test_extract_us_page_call_date_from_raw_html() -> None:
    raw_html = '<script>window.__DATA__ = {"date":"2016-10-25"};</script>'
    assert ec._extract_us_page_call_date(raw_html, "Prepared Remarks\nHello", period="2016Q4") == "2016-10-25"
    raw_html2 = '<header><span>Jan 19, 2016</span></header>'
    assert ec._extract_us_page_call_date(raw_html2, "Prepared Remarks\nHello", period="2015Q4") == "2016-01-19"


def test_clean_intel_item_rejects_retrospective_framing() -> None:
    for title in (
        "Looking back at Apple's services pivot years later",
        "In hindsight, IBM missed the cloud transition",
        "回过头看分众传媒当年的点位扩张",
        "Apple 2016 analysis (updated in 2020)",
    ):
        item, reason = ec._clean_intel_item(
            title, "", "https://reuters.com/a", "Reuters", "https://reuters.com",
            "Mon, 24 Oct 2016 12:00:00 GMT", as_of="2016-11-01", forbidden_regex=r"NEVER",
        )
        assert item is None and reason is not None and reason.startswith("retrospective"), (title, item, reason)


def test_extract_def14a_sections_and_spoiler_audit_isolation(tmp_path: Path) -> None:
    proxy_text = "\n".join([
        "PROPOSAL NO. 1 — ELECTION OF DIRECTORS",
        "The Board recommends a vote FOR each of the director nominees.",
        "PROPOSAL NO. 4 — SHAREHOLDER PROPOSAL ON PROXY ACCESS",
        "Board of Directors' Statement in Opposition: The Board recommends a vote AGAINST this proposal.",
        "Compensation Discussion and Analysis",
        "Annual cash incentive performance metrics are based on net sales and operating income.",
        "Summary Compensation Table",
        "Tim Cook Chief Executive Officer $3,000,000 $5,374,000 $8,747,719",
        "Independent Directors and Lead Independent Director",
        "Six of the seven nominees are independent directors under listing standards.",
        "Security Ownership of Certain Beneficial Owners",
        "Vanguard Group beneficially owns 6.1% of common stock.",
        "Audit Fees paid to Ernst & Young LLP totaled $14,200,000 in 2016.",
    ])
    digest = ec._extract_def14a_sections(proxy_text, max_chars=3200)
    assert "Board recommends a vote FOR" in digest
    assert "AGAINST" in digest
    assert "operating income" in digest
    assert "Independent Directors" in digest or "independent directors" in digest
    assert "Ernst & Young" in digest

    # Audit report must live strictly under work_root/audit/, never rehearsal_ir/
    audit_path = ec._write_spoiler_audit(
        work_root=tmp_path,
        case_id="us_aapl_2016",
        symbol="usAAPL",
        as_of="2016-11-01",
        bucket_stats={"competitors_share": {"raw": 10, "kept": 3, "dropped": {"future_year": 2}}},
        kept_by_bucket={"competitors_share": [{"date": "2016-10-25", "title": "Google targets Apple", "source": "Bloomberg"}]},
        dropped_samples=[{"bucket": "competitors_share", "date": "2016-10-20", "title": "In hindsight", "reason": "retrospective"}],
    )
    assert audit_path == tmp_path / "audit" / "us_aapl_2016" / "2016-11-01_spoiler_audit.md"
    assert audit_path.is_file()
    assert not list((tmp_path / "rehearsal_ir").rglob("*spoiler_audit*")) if (tmp_path / "rehearsal_ir").exists() else True
    txt = audit_path.read_text(encoding="utf-8")
    assert "retrospective" in txt and "Google targets Apple" in txt


def test_reconcile_us_call_date_with_8k_item202() -> None:
    notices = [
        {"date": "2017-01-31", "title": "8-K (Item 2.02,9.01) period=2017-01-31"},
        {"date": "2016-10-25", "title": "8-K (Item 2.02,9.01) period=2016-10-25"},
    ]
    eff, note = ec._reconcile_us_call_date("2017-02-16", notices)
    assert eff == "2017-01-31"
    assert "8-K" in note
    # Close date (within 10 days) keeps original date unchanged
    eff2, note2 = ec._reconcile_us_call_date("2017-02-01", notices)
    assert eff2 == "2017-02-01"
    assert note2 == ""

