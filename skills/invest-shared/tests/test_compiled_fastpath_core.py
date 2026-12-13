"""Red-first tests for invest-shared compiled fast-path core (dossier_core, hydrate_core, compile_dossier, hydrate_report)."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

SHARED_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SHARED_DIR / "scripts"
SAMPLE_BUNDLE = SHARED_DIR.parent / "earnings-teardown" / "examples" / "sample-bundle.json"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def test_help_isolated_mode_exits_zero() -> None:
    for name in ("dossier_core.py", "hydrate_core.py", "compile_dossier.py", "hydrate_report.py"):
        script = SCRIPTS_DIR / name
        assert script.is_file(), f"missing {script}"
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(script), "--help"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"{name} -I -B --help failed: {proc.stderr}"


def test_dossier_core_clean_transcript_line_map_and_bounded_escalation(tmp_path: Path) -> None:
    import dossier_core

    # 1) Transcript cleaning preserves exact original 1-based line numbers
    raw_lines = [
        "# usGOOGL 2026Q3 transcript",
        "来源: Yahoo Finance",
        "URL: https://finance.yahoo.com/quote/GOOGL/q3-2026",
        "拉取日: 2026-12-13",
        "层级: L3",
        "",
        "Oops, something went wrong",
        "Trending Tickers",
        "* [Home](https://finance.yahoo.com/)",
        "* [News](https://finance.yahoo.com/news)",
        "* [Finance](https://finance.yahoo.com/finance)",
        "* [Sports](https://finance.yahoo.com/sports)",
        "Prepared Remarks",  # line 13
        "Sundar Pichai: Cloud revenue accelerated and backlog reached $560.8B.",  # line 14
        "Questions and Answers",  # line 15
        "Anat Ashkenazi: CapEx guidance remains disciplined for Q4.",  # line 16
        "Related Quotes",  # line 17
        "Terms and Privacy Policy",  # line 18
    ]
    kept, stripped_cnt = dossier_core.clean_transcript_with_line_map("\n".join(raw_lines))
    assert stripped_cnt >= 4
    kept_map = dict(kept)
    assert kept_map[13] == "Prepared Remarks"
    assert kept_map[14].startswith("Sundar Pichai:")
    assert 7 not in kept_map
    assert 18 not in kept_map

    # 2) Materials setup + note index + deduplication + bounded escalation
    mat_dir = tmp_path / "materials"
    tr_dir = mat_dir / "transcripts"
    tr_dir.mkdir(parents=True)

    dirty_10k = mat_dir / "GOOGL_谷歌_2025_an.txt"
    clean_10k = mat_dir / "GOOGL_Alphabet_2025_an.txt"
    dirty_10k.write_text(("Z" * 12000) + "\nForm 10-K\n", encoding="utf-8")
    clean_10k.write_text(
        "\n".join([
            "Form 10-K Annual Report",
            "Item 1A. Risk Factors",
            "Note 1. Summary of Significant Accounting Policies",
            "Consolidated Statements of Income",
            "Revenues $350,000 million",
            "Note 8. Commitments and Contingencies",
            "Unconditional purchase obligations totaled $107.68 billion.",
            "Note 15. Segment Reporting",
            "Google Cloud operating income reached $6.1 billion.",
            "Report of Independent Registered Public Accounting Firm",
            "Unqualified opinion by Ernst & Young LLP.",
            "Note 17. Unrelated Dealer Rebate Schedule",
            "Special dealer rebate accrual policy adjusted by 2.4 billion.",
        ]),
        encoding="utf-8",
    )
    (tr_dir / "2026Q3_transcript.md").write_text("\n".join(raw_lines), encoding="utf-8")

    deduped = dossier_core.deduplicate_filings([dirty_10k, clean_10k])
    assert deduped == [clean_10k]

    note_idx = dossier_core.build_note_index(deduped, market="us")
    assert any("Commitments and Contingencies" in item["heading"] for item in note_idx)
    assert any("Segment Reporting" in item["heading"] for item in note_idx)

    manifest = {
        "events": {
            "notices": [
                {"title": "2026Q3 Earnings Release & Buyback Update", "date": "2026-10-29"},
                {"title": "Notice of CFO Retention Agreement", "date": "2026-09-15"},
            ],
            "risks": [],
        }
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    # Build a synthetic US bundle from sample-bundle base
    raw_us = SAMPLE_BUNDLE.read_text(encoding="utf-8").replace("CNY_", "USD_")
    b = copy.deepcopy(json.loads(raw_us))
    b["meta"]["market"] = "us"
    b["meta"]["currency"] = "USD"
    b["meta"]["quote_currency"] = "USD"
    b["meta"]["fiscal_year_end"] = "12-31"
    b["meta"]["data_through"] = "FY2026Q3"
    # Inject a huge CapEx jump & negative FCF for anomaly trigger check
    b["fields"]["capital_expenditure"]["values"]["FY2026Q3"]["value"] = 800.0
    b["fields"]["operating_cash_flow"]["values"]["FY2026Q3"]["value"] = 500.0
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    peer_bundle = copy.deepcopy(b)
    peer_bundle["meta"]["company"] = "Peer Corp"
    peer_bundle["meta"]["code"] = "PEER"
    peer_path = tmp_path / "peer_bundle.json"
    peer_path.write_text(json.dumps(peer_bundle, ensure_ascii=False), encoding="utf-8")

    dossier = dossier_core.build_shared_dossier(
        bundle_path,
        manifest_path=manifest_path,
        materials_dir=mat_dir,
        period="FY2026Q3",
        peer_paths=[peer_path],
        focus="AI CapEx ROI",
    )
    assert dossier["note_index"]
    assert dossier["announcements"]
    assert dossier["evidence_registry"]
    assert any(tr["code"] == "fcf_negative" for tr in dossier["anomaly_triggers"])
    assert len(dossier["peer_summaries"]) == 1
    assert dossier["peer_summaries"][0]["company"] == "Peer Corp"

    md = dossier_core.render_dossier_markdown(dossier)
    assert len(md.encode("utf-8")) <= 26000
    assert "Note 8. Commitments and Contingencies" in md

    # Bounded escalation for unknown Note 17
    extra = dossier_core.resolve_evidence_requests(
        [{"file": "GOOGL_Alphabet_2025_an.txt", "query_or_section": "Dealer Rebate", "reason": "check rebate policy"}],
        materials_dir=mat_dir,
        existing_registry=dossier["evidence_registry"],
    )
    assert len(extra) == 1
    assert "2.4 billion" in extra[0]["excerpt"]
    assert extra[0]["id"].startswith("E")


def test_hydrate_core_protocol_citations_w1_grounding_and_conflicts(tmp_path: Path) -> None:
    import hydrate_core
    import report_lint

    judgment_md = """<!-- BLOCK: meta -->
```json
{"verdict": "合格", "tier": "core"}
```

<!-- BLOCK: summary -->
公司 FY2026Q3 营收为 1,275.77 亿元，TTM 口径增长 14.5%，FCF 为 -90.65 亿元，CapEx 为 513.55 亿元 [1]。
参考原件 GOOGL_Alphabet_2025_an.txt L120 与 [call 2026Q3 Anat] 表述，单季毛利率达到 58.2%。
本期花费 ¥ 5 亿元用于营销。
"""
    parsed = hydrate_core.parse_judgment(judgment_md)
    assert parsed["meta"] == {"verdict": "合格", "tier": "core"}
    assert "1,275.77" in parsed["summary"]

    # Placeholders
    rendered, unresolved = hydrate_core.render_placeholders(
        "区间 {{dcf.buy_zone}}，目标 {{dcf.missing_key}}",
        {"dcf": {"buy_zone": "120-150 USD"}},
    )
    assert rendered == "区间 120-150 USD，目标 {{dcf.missing_key}}"
    assert unresolved == ["dcf.missing_key"]

    # Citation compilation & body purification
    registry = [
        {
            "id": "E1",
            "ref_num": 1,
            "level": "L1",
            "file": "GOOGL_Alphabet_2025_an.txt",
            "line_start": 100,
            "line_end": 130,
            "section": "Consolidated Statements",
            "summary": "Q3 Revenue and CapEx",
        }
    ]
    purified, cited, notes = hydrate_core.compile_citations(parsed["summary"], registry)
    assert "GOOGL_Alphabet_2025_an.txt" not in purified
    assert "L120" not in purified
    assert "[call 2026Q3 Anat]" not in purified
    assert len(cited) == 1
    assert len(notes) >= 2

    # W1 auto annotation yields 0 remaining unexplained abbreviations
    annotated, added = hydrate_core.auto_annotate_w1(purified)
    assert added
    remaining = report_lint.scan_unexplained_abbreviations(annotated, is_html=False)
    assert remaining == [], f"remaining W1: {remaining}"

    # Bare currency symbol normalized
    norm_md, ccy_warns = hydrate_core.normalize_currency_and_format(annotated, "USD", append_done=True)
    assert "¥" not in norm_md
    assert "USD" in norm_md
    assert norm_md.rstrip().endswith("DONE")
    assert ccy_warns

    # Numeric grounding audit catches fabricated revenue/margin while passing accurate claims
    gt = {"revenue": 1275.77, "fcf": -90.65, "capex": 513.55, "gross_margin": 58.2}
    ok_audit = hydrate_core.audit_numeric_grounding(parsed["summary"], gt)
    assert ok_audit["ok"] is True
    bad_audit = hydrate_core.audit_numeric_grounding("本期营收为 2,500.00 亿元，毛利率为 85.0%。", gt)
    assert bad_audit["ok"] is False
    assert len(bad_audit["mismatches"]) == 2

    # Cross-ring conflict check flags ⛔ exclusion vs 合格
    conflict = hydrate_core.check_cross_ring_conflicts(
        "**摘要定级**：**优秀**——护城河稳固。",
        "## 结论\n**综合判定：⛔ 直接排除 — 审计出具无法表示意见。**",
    )
    assert conflict["has_conflict"] is True
    assert conflict["conflicts"]

    # URL protection in auto_annotate_w1
    url_line = "见 [报告](https://example.com/FCF/details) 的 FCF 指标与 `TTM`。"
    ann_url, _ = hydrate_core.auto_annotate_w1(url_line)
    assert "https://example.com/FCF/details" in ann_url
    assert "FCF（自由现金流）" in ann_url

    # compute_cache_key differentiates extra_sig
    import dossier_core
    k1 = dossier_core.compute_cache_key(SAMPLE_BUNDLE, "FY2026Q3", None, ["3r"], extra_sig="focus=a")
    k2 = dossier_core.compute_cache_key(SAMPLE_BUNDLE, "FY2026Q3", None, ["3r"], extra_sig="focus=b")
    assert k1 != k2


def test_compile_all_does_not_cache_failed_compilation(tmp_path: Path) -> None:
    import compile_dossier

    bad_bundle = tmp_path / "bad_bundle.json"
    bad_bundle.write_text(
        json.dumps({"schema_version": "1.0", "meta": {"company": "Broken", "code": "000001", "market": "cn"}, "fields": {}, "issues": []}),
        encoding="utf-8",
    )
    out_dir = tmp_path / "compiled_fail"
    res = compile_dossier.compile_all(bundle_path=bad_bundle, out_dir=out_dir, rings=["3r"])
    assert res["ok"] is False
    assert not (out_dir / ".compile_cache.json").exists()
