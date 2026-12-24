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


def test_audit_numeric_grounding_multi_horizon_and_segment_filter() -> None:
    import hydrate_core

    gt_pool = {
        "revenue": [2073.36, 8029.5, 1850.0],
        "capex": [514.0, 914.47],
        "ocf": [840.59, 912.3],
        "gross_margin": [55.4, 59.7],
        "operating_margin": [31.81, 30.5],
        "core_margin": [31.0, 29.8],
    }
    valid_prose = "\n".join([
        "2022 年毛利率 55.4%，2025 年毛利率提升至 59.7%。",
        "2026Q3 单季资本开支 514 亿元，TTM 营收 8,029.5 亿元。",
        "2026Q3 集团营业利润率 31.81%，核心利润率 31.0%。",
        "谷歌云营业利润率 36.2%，茅台酒分部营收 1,459 亿元。",
        "前三季表观 OCF 840.59 亿元，还原后主业 OCF 912.3 亿元。",
        "股东回报相对营收 3.3% 且同期回购注销逾 270.1 亿元。",
    ])
    ok_res = hydrate_core.audit_numeric_grounding(valid_prose, gt_pool)
    assert ok_res["ok"] is True, f"unexpected false positives: {ok_res['mismatches']}"
    assert ok_res["checked"] >= 5

    fabricated_prose = "本期营收为 9,999 亿元，营业利润率为 79.5%，核心利润率 75.0%。"
    bad_res = hydrate_core.audit_numeric_grounding(fabricated_prose, gt_pool)
    assert bad_res["ok"] is False
    assert {m["metric"] for m in bad_res["mismatches"]} == {"revenue", "operating_margin", "core_margin"}

    # Segment/product/region revenues (English & Chinese) must NOT trigger consolidated revenue mismatches
    segment_prose = "\n".join([
        "FY2017Q2 Services 营收 70.41 亿元，Mac 营收 58.44 亿元，iPhone 营收 332.49 亿元。",
        "大中华区营收 107.26 亿元，美洲区营收 211.57 亿元，服务业务营收 70.41 亿元。",
        "Trip.com 营收 65.2 亿元，住宿预订营收 73.1 亿元，交通票务营收 55.3 亿元。",
        "本期 TTM 营收 8,029.5 亿元，FY2026Q3 营收 2,073.36 亿元。",
    ])
    seg_res = hydrate_core.audit_numeric_grounding(segment_prose, gt_pool)
    assert seg_res["ok"] is True, f"segment false positives: {seg_res['mismatches']}"
    assert seg_res["checked"] >= 2

    # Consolidated period-prefixed revenue MUST still be caught if fabricated
    bad_period = hydrate_core.audit_numeric_grounding("FY2026Q3 营收 9,111.0 亿元，TTM 营收 12,345.0 亿元。", gt_pool)
    assert bad_period["ok"] is False
    assert len(bad_period["mismatches"]) == 2


def test_parse_judgment_strips_trailing_done_preserving_need_evidence_and_tables() -> None:
    import hydrate_core

    esc_raw = (
        '<!-- BLOCK: need_evidence -->\n'
        '[{"file": "2025_an.txt", "query_or_section": "Note 8", "reason": "check lease"}]\n'
        'DONE\n'
    )
    parsed_esc = hydrate_core.parse_judgment(esc_raw)
    assert isinstance(parsed_esc["need_evidence"], list)
    assert parsed_esc["need_evidence"][0]["query_or_section"] == "Note 8"

    fenced_esc = (
        '<!-- BLOCK: need_evidence -->\n```json\n'
        '[{"file": "2026_q3.txt", "query_or_section": "Segment"}]\n```\n\n**DONE**\n'
    )
    assert isinstance(hydrate_core.parse_judgment(fenced_esc)["need_evidence"], list)

    tbl_raw = (
        "<!-- BLOCK: meta -->\n```json\n{\"headline\": \"ok\"}\n```\n"
        "<!-- BLOCK: falsify_rows -->\n| H1 | 毛利率 | <30% | FY2027 | 卖出 |\n`DONE`\n"
    )
    parsed_tbl = hydrate_core.parse_judgment(tbl_raw)
    assert "DONE" not in parsed_tbl["falsify_rows"]
    assert parsed_tbl["falsify_rows"].endswith("卖出 |")


def test_wave2_recompile_preserves_wave1_escalated_evidence(tmp_path: Path) -> None:
    import bundle_io
    import compile_dossier

    rs = bundle_io.load_bundle(SHARED_DIR.parent / "risk-scan" / "examples" / "sample-bundle.json")
    et = bundle_io.load_bundle(SAMPLE_BUNDLE)
    r3 = bundle_io.load_bundle(SHARED_DIR.parent / "3r-framework" / "examples" / "sample-bundle.json")
    b = bundle_io.merge_bundles(bundle_io.merge_bundles(rs, et), r3)
    code = (b.get("meta") or {}).get("code") or "sample"
    bpath = tmp_path / "bundle.json"
    bpath.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    mat_dir = tmp_path / "materials"
    mat_dir.mkdir()
    (mat_dir / f"{code}_2025_an.txt").write_text(
        "Audit Report\nNote 1. Revenue\nNote 19. Special Reserve Detail\nSpecial reserve balance is 1.25 billion.\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "compiled"
    r1 = compile_dossier.compile_all(
        bundle_path=bpath, materials_dir=mat_dir, period="FY2026Q3", out_dir=out_dir, rings=["3r"]
    )
    assert r1["ok"] is True

    req_file = tmp_path / "need.json"
    req_file.write_text(
        json.dumps([{"file": f"{code}_2025_an.txt", "query_or_section": "Special Reserve", "reason": "wave1 check"}]),
        encoding="utf-8",
    )
    esc = compile_dossier.resolve_evidence_command(out_dir, req_file, mat_dir)
    assert esc["added_count"] == 1

    w1_note = tmp_path / "w1_3r.md"
    w1_note.write_text("# 3R\n核心结论。\n", encoding="utf-8")
    r2 = compile_dossier.compile_all(
        bundle_path=bpath,
        materials_dir=mat_dir,
        period="FY2026Q3",
        out_dir=out_dir,
        rings=["teardown"],
        wave1_inputs=[w1_note],
    )
    assert r2["ok"] is True
    dossier_after = json.loads((out_dir / "dossier.json").read_text(encoding="utf-8"))
    assert any(
        ev.get("category") == "escalated" and "1.25 billion" in ev.get("excerpt", "")
        for ev in dossier_after["evidence_registry"]
    )
    assert "1.25 billion" in (out_dir / "dossier.md").read_text(encoding="utf-8")


def test_render_dossier_markdown_enforces_strict_utf8_byte_cap() -> None:
    import dossier_core

    heavy_cjk = "公司披露多期经营数据与重要会计政策附注明细" * 20
    dossier = {
        "meta": {
            "company": "示例大型集团股份有限公司",
            "code": "00700",
            "market": "hk",
            "currency": "CNY",
            "quote_currency": "HKD",
            "period": "FY2026Q3",
            "as_of": "2026-12-13",
        },
        "transcript_meta": {"status": "ok", "file": "2026Q3_transcript.md", "body_period": "2026Q3", "has_qa": True},
        "issues": [],
        "anomaly_triggers": [],
        "peer_summaries": [],
        "announcements": [
            {"date": f"2026-10-{i + 1:02d}", "title": f"重点监管问询与高管变动公告第{i}号：" + ("详细事项" * 12), "l0_flagged": i == 30}
            for i in range(35)
        ],
        "note_index": [
            {"file": "00700_2025_an.txt", "line": 100 + i * 20, "heading": f"附注 {i}：" + ("长期股权投资与合并范围变动" * 6)}
            for i in range(40)
        ],
        "evidence_registry": [
            {
                "id": f"E{i + 1}",
                "ref_num": i + 1,
                "level": "L1",
                "file": "00700_2025_an.txt",
                "line_start": 10 + i * 50,
                "line_end": 50 + i * 50,
                "section": f"Note {i + 1}",
                "excerpt": heavy_cjk,
            }
            for i in range(15)
        ],
    }
    md = dossier_core.render_dossier_markdown(dossier)
    assert len(md.encode("utf-8")) <= 24_576
    assert "[L0风险]" in md
    assert md.count("```") % 2 == 0


def test_extract_evidence_prioritizes_multiyear_annual_qualitative_and_transcript_capital(tmp_path: Path) -> None:
    import dossier_core

    filings: list[Path] = []
    for name in ("SPGI_2025_q1.txt", "SPGI_2025_q2.txt", "SPGI_2025_q3.txt", "SPGI_2026_q1.txt"):
        p = tmp_path / name
        p.write_text(f"Consolidated Statements of Income for {name}\nSales and marketing 100\n", encoding="utf-8")
        filings.append(p)

    pad = "\n".join(f"Supplemental filler disclosure paragraph {i}." for i in range(16))
    annual_texts = {
        "SPGI_2025_10k.txt": (
            f"Consolidated Statements of Income 2025\nRevenues 15,000\n{pad}\n"
            f"Note 4. Acquisitions and Divestitures\nCompleted Mobility spin-off evaluation and goodwill impairment test.\n{pad}\n"
            f"Capital Allocation Framework\nCommitted to returning at least 85% of free cash flow via dividends and share repurchase program.\n{pad}\n"
            "Management Discussion: Strategic Priorities and Headwinds\nManagement acknowledged execution challenges in Engineering Solutions and restated targets.\n"
        ),
        "SPGI_2024_10k.txt": (
            f"Business Combinations and Goodwill\nCompleted integration of IHS Markit merger with cost synergies.\n{pad}\n"
            "Capital Allocation: Announced accelerated share repurchase authorization and 2.5x leverage target.\n"
        ),
        "SPGI_2023_10k.txt": (
            "Strategic Initiatives and Restructuring Charges\nRecorded $140 million restructuring plan following market headwinds.\n"
        ),
        "SPGI_2022_10k.txt": (
            "Acquisition of IHS Markit\nClosed transformational merger on February 28, 2022 and initiated long-term financial framework.\n"
        ),
    }
    for fname, txt in annual_texts.items():
        p = tmp_path / fname
        p.write_text(txt, encoding="utf-8")
        filings.append(p)

    entries = dossier_core.extract_evidence_windows(filings, "us", budget_chars=20000)
    files_covered = {e["file"] for e in entries}
    cats_covered = {e["category"] for e in entries}

    # Newest 10-Q included, while old 10-Qs do NOT crowd out the 4 historical 10-Ks (2022..2025)
    assert "SPGI_2026_q1.txt" in files_covered
    assert "SPGI_2025_q1.txt" not in files_covered
    for k in annual_texts:
        assert k in files_covered, f"missing historical annual {k} in {files_covered}"
    assert {"ma_divestiture", "capital_allocation", "strategy_candor"} <= cats_covered

    # Transcript Q&A qualitative capital/candor keywords extracted
    tr_file = tmp_path / "SPGI_2025_Q4_transcript.md"
    tr_file.write_text(
        "# SPGI 2025Q4 transcript\n来源: SEC\nURL: https://example.com\n拉取日: 2026-12-14\n层级: L1.5\n\n"
        "Prepared Remarks\n" + "\n".join(["Opening overview line."] * 26) + "\n"
        "Questions and Answers\n" + "\n".join(["General question on segments."] * 30) + "\n"
        "Analyst: Could you explain your capital allocation priority between M&A, buyback timing, and past restructuring challenges?\n"
        "CEO: We admitted missteps in our legacy divestiture pacing and now anchor executive ROIC targets directly to free cash flow.\n",
        encoding="utf-8",
    )
    tr_entries, tr_meta = dossier_core.extract_transcript_excerpts([tr_file], "FY2025", budget_chars=7500)
    assert tr_meta["has_qa"] is True
    assert any("buyback timing" in e["excerpt"] or "admitted missteps" in e["excerpt"] for e in tr_entries)


def test_dossier_note_index_announcements_and_balanced_md_retention(tmp_path: Path) -> None:
    import dossier_core

    # 1) Reverse-chronological build_note_index with per-file cap prevents old annuals from exhausting 80 slots
    filings: list[Path] = []
    for yr in (2018, 2019, 2020):
        p = tmp_path / f"COMP_{yr}_an.txt"
        p.write_text("\n".join(f"Note {i}. Old Accounting Schedule {yr}" for i in range(1, 55)), encoding="utf-8")
        filings.append(p)
    p_2025 = tmp_path / "COMP_2025_an.txt"
    p_2025.write_text("Note 1. Accounting Policies\nNote 14. Goodwill and Audit Committee 2025\n", encoding="utf-8")
    p_q3 = tmp_path / "COMP_2026_q3.txt"
    p_q3.write_text("Note 2. Revenue Disaggregation 2026Q3\nNote 9. Commitments and Contingencies 2026Q3\n", encoding="utf-8")
    filings.extend([p_2025, p_q3])

    # Sort ascending by path (worst-case alphabetical order)
    note_idx = dossier_core.build_note_index(sorted(filings), market="us", max_entries=80)
    idx_files = {item["file"] for item in note_idx}
    assert "COMP_2026_q3.txt" in idx_files
    assert "COMP_2025_an.txt" in idx_files
    assert any("Commitments and Contingencies 2026Q3" in item["heading"] for item in note_idx)
    assert sum(1 for item in note_idx if item["file"] == "COMP_2018_an.txt") <= 20

    # 2) extract_announcements keeps L0 flagged first, newest date first within buckets, & avoids English 'st' false alarms
    manifest = {
        "events": {
            "notices": [
                {"title": "常规股东大会决议公告", "date": "2024-02-01"},
                {"title": "Routine First Quarter Cost Statement", "date": "2026-08-01"},
                {"title": "常规经营月报更新", "date": "2026-11-15"},
                {"title": "公司收到SEC问询函 comment letter", "date": "2026-10-01"},
                {"title": "财务总监离任及变更公告", "date": "2026-09-01"},
                {"title": "公司股票交易被实施*ST退市风险警示", "date": "2025-05-01"},
            ],
            "risks": [],
        }
    }
    anns = dossier_core.extract_announcements(manifest, materials_dir=None, max_items=120)
    by_title = {a["title"]: a for a in anns}
    assert by_title["公司收到SEC问询函 comment letter"]["l0_flagged"] is True
    assert by_title["财务总监离任及变更公告"]["l0_flagged"] is True
    assert by_title["公司股票交易被实施*ST退市风险警示"]["l0_flagged"] is True
    assert by_title["Routine First Quarter Cost Statement"]["l0_flagged"] is False
    # All L0 precede routine; newest routine (2026-11-15) precedes older routine (2024-02-01)
    first_routine_idx = next(i for i, a in enumerate(anns) if not a["l0_flagged"])
    assert all(a["l0_flagged"] for a in anns[:first_routine_idx])
    routine_dates = [a["date"] for a in anns[first_routine_idx:]]
    assert routine_dates == sorted(routine_dates, reverse=True)

    # 3) render_dossier_markdown keeps category-balanced evidence (audit + transcript) within <= 24,576 UTF-8 bytes
    heavy_body = "\n".join(f"L{k}: Detail disclosure paragraph line with financial numbers {k * 17}." for k in range(1, 35))
    registry = [
        {
            "id": f"E{i}",
            "ref_num": i,
            "level": "L1",
            "file": "COMP_2025_an.txt",
            "line_start": i * 40,
            "line_end": i * 40 + 34,
            "section": f"Income Item {i}",
            "category": "income_opex",
            "excerpt": heavy_body,
        }
        for i in range(1, 13)
    ] + [
        {
            "id": "E13",
            "ref_num": 13,
            "level": "L1",
            "file": "COMP_2025_an.txt",
            "line_start": 600,
            "line_end": 620,
            "section": "Report of Independent Auditor",
            "category": "audit_governance",
            "excerpt": "L600: Unqualified audit opinion issued by Deloitte.",
        },
        {
            "id": "E14",
            "ref_num": 14,
            "level": "L1",
            "file": "COMP_2025_an.txt",
            "line_start": 700,
            "line_end": 720,
            "section": "Commitments",
            "category": "commitments",
            "excerpt": "L700: Total unconditional purchase obligations $45 billion.",
        },
        {
            "id": "E15",
            "ref_num": 15,
            "level": "L1.5",
            "file": "2026Q3_transcript.md",
            "line_start": 20,
            "line_end": 45,
            "section": "Prepared Remarks",
            "category": "transcript_remarks",
            "excerpt": "L20: CEO prepared remarks highlight cloud demand acceleration.",
        },
    ]
    dossier = {
        "meta": {"company": "Test Co", "code": "TEST", "market": "us", "currency": "USD", "quote_currency": "USD", "period": "FY2026Q3", "as_of": "2026-12-14"},
        "transcript_meta": {"status": "ok", "file": "2026Q3_transcript.md", "body_period": "FY2026Q3", "has_qa": True},
        "issues": [],
        "anomaly_triggers": [],
        "peer_summaries": [],
        "announcements": anns,
        "note_index": note_idx[:20],
        "evidence_registry": registry,
    }
    md = dossier_core.render_dossier_markdown(dossier)
    assert len(md.encode("utf-8")) <= 24_576
    assert md.count("```") % 2 == 0
    assert "CEO prepared remarks highlight cloud demand acceleration" in md
    assert "Unqualified audit opinion issued by Deloitte" in md
    assert "受 24 KB 上限限制" in md


def test_filing_sort_picks_latest_quarter_and_interim_does_not_starve_annual(tmp_path: Path) -> None:
    import dossier_core

    def _heavy_10q_body(tag: str) -> str:
        anchors = [
            f"Note 1. Summary ({tag}) - Consolidated Statements of Income and Sales and marketing",
            f"Note 2. Operating Expenses ({tag}) - General and administrative expense details",
            f"Note 3. Cash Flow ({tag}) - Consolidated Statements of Cash Flows and Repurchases of stock",
            f"Note 4. Capital Cash Flow ({tag}) - Purchases of property and equipment and Share-based compensation",
            f"Note 5. Segments ({tag}) - Revenue by segment and Segment Reporting schedule",
            f"Note 6. Segment Cloud ({tag}) - Cloud operating performance breakdown",
            f"Note 7. Backlog ({tag}) - Deferred revenue and remaining performance obligations",
            f"Note 8. Unearned ({tag}) - Unearned revenue rollforward disclosure",
            f"Note 9. Commitments ({tag}) - Commitments and Contingencies and Operating lease liabilities",
            f"Note 10. Purchase ({tag}) - Unconditional purchase obligations schedule",
            f"Note 11. Audit ({tag}) - Report of Independent Registered Public Accounting Firm KPMG",
            f"Note 12. Opinion ({tag}) - Unqualified opinion review disclosure",
            f"Note 13. M&A ({tag}) - Business Combinations and Goodwill and Intangible assets",
            f"Note 14. Divest ({tag}) - Acquisitions and Divestitures and Discontinued Operations",
            f"Note 15. CapAlloc ({tag}) - Capital allocation and share repurchase program authorization",
            f"Note 16. Dividend ({tag}) - Dividend policy and leverage target review",
            f"Note 17. Strategy ({tag}) - Strategic priorities and long-term targets overview",
            f"Note 18. Restructuring ({tag}) - Restructuring plan and headwinds faced in {tag}",
        ]
        blocks = []
        for idx, hdr in enumerate(anchors):
            lines = [hdr] + [
                f"{tag} line {idx}-{k}: Detailed financial disclosure narrative and numeric reconciliation table value {idx * 100 + k}."
                for k in range(28)
            ]
            blocks.append("\n".join(lines))
        return "\n".join(blocks)

    q1 = tmp_path / "MCO_MCO_2026-03-31_10q.txt"
    q2 = tmp_path / "MCO_MCO_2026-06-30_10q.txt"
    q3 = tmp_path / "MCO_MCO_2026-09-30_10q.txt"
    q1.write_text(_heavy_10q_body("2026Q1"), encoding="utf-8")
    q2.write_text(_heavy_10q_body("2026Q2"), encoding="utf-8")
    q3.write_text(_heavy_10q_body("2026Q3"), encoding="utf-8")

    pad = "\n".join(f"Annual report filler paragraph {i}." for i in range(16))
    an25 = tmp_path / "MCO_MCO_2025_an.txt"
    an25.write_text(
        f"\n{pad}\n".join([
            "Item 1. Business Overview 2025",
            "Note 1. Consolidated Statements of Income 2025\nSales and marketing and General and administrative expenses 2025",
            "Consolidated Statements of Cash Flows 2025: Repurchases of common stock $1,607 million",
            "Note 8. Business Combinations and Goodwill: acquisition of RMS and Numerated integration",
            "Item 7. Capital Allocation Framework: share repurchase program and dividend policy",
            "Item 7. Strategic Priorities: restructuring charges and challenges faced",
            "Report of Independent Registered Public Accounting Firm: Unqualified opinion by KPMG",
        ]),
        encoding="utf-8",
    )
    an24 = tmp_path / "MCO_MCO_2024_an.txt"
    an24.write_text(
        "Note 8. Business Combinations: RMS integration 2024\n"
        "Capital Allocation: share repurchase authorization 2024\n",
        encoding="utf-8",
    )

    entries = dossier_core.extract_evidence_windows([q1, q2, q3, an25, an24], market="us", budget_chars=20000)
    files_covered = {e["file"] for e in entries}
    assert "MCO_MCO_2026-09-30_10q.txt" in files_covered
    assert "MCO_MCO_2026-03-31_10q.txt" not in files_covered
    assert "MCO_MCO_2026-06-30_10q.txt" not in files_covered

    an25_entries = [e for e in entries if e["file"] == "MCO_MCO_2025_an.txt"]
    assert len(an25_entries) >= 3, f"expected >=3 entries from 2025 annual report, got {len(an25_entries)}"
    assert any(e["category"] in ("ma_divestiture", "capital_allocation") for e in an25_entries)

    note_idx = dossier_core.build_note_index([q1, q2, q3, an25, an24], market="us", max_entries=80)
    assert note_idx, "expected non-empty note_index"
    assert note_idx[0]["file"] == "MCO_MCO_2026-09-30_10q.txt"

    # A/H naming convention within the same year: q3 > hb > q1
    cn_q1 = tmp_path / "COMP_2026_q1.txt"
    cn_hb = tmp_path / "COMP_2026_hb.txt"
    cn_q3 = tmp_path / "COMP_2026_q3.txt"
    cn_an = tmp_path / "COMP_2025_an.txt"
    cn_q1.write_text("第一节 合并利润表 营业收入 Q1\n", encoding="utf-8")
    cn_hb.write_text("第一节 合并利润表 营业收入 H1\n", encoding="utf-8")
    cn_q3.write_text("第一节 合并利润表 营业收入 Q3\n", encoding="utf-8")
    cn_an.write_text("第一节 合并利润表 营业收入 2025年报\n资本配置与股东回报规划\n", encoding="utf-8")

    cn_entries = dossier_core.extract_evidence_windows([cn_q1, cn_hb, cn_q3, cn_an], market="cn", budget_chars=20000)
    cn_files = {e["file"] for e in cn_entries}
    assert "COMP_2026_q3.txt" in cn_files
    assert "COMP_2026_q1.txt" not in cn_files
    assert "COMP_2026_hb.txt" not in cn_files
    cn_notes = dossier_core.build_note_index([cn_q1, cn_hb, cn_q3, cn_an], market="cn", max_entries=80)
    assert cn_notes[0]["file"] == "COMP_2026_q3.txt"


def test_bundle_io_extract_fx_rate() -> None:
    import bundle_io

    assert bundle_io.extract_fx_rate({"meta": {"currency": "CNY", "quote_currency": "HKD", "fx_rate": 0.8565}}) == 0.8565
    b_note = {
        "meta": {"currency": "CNY", "quote_currency": "HKD"},
        "market_series": {"pe_ttm": {"note": "行情币种 HKD 折算报表币种 CNY：汇率 HKD/CNY=0.8565（日期 2026-12-11）"}},
    }
    assert bundle_io.extract_fx_rate(b_note) == 0.8565
    b_missing = {"meta": {"currency": "CNY", "quote_currency": "HKD"}, "market_series": {}}
    assert bundle_io.extract_fx_rate(b_missing) is None


def test_w1_ttm_twelve_months_and_inline_backtick_annotation() -> None:
    import hydrate_core
    import report_lint

    ok_line = "近 12 个月即滚动十二个月（`TTM`）与滚动十二个月（TTM）口径一致。"
    assert report_lint.scan_unexplained_abbreviations(ok_line, is_html=False) == []
    assert report_lint.scan_unexplained_abbreviations("契约口径滚动十二个月（`TTM`）指标。", is_html=False) == []

    bare_bt = "契约口径`TTM`市盈率指标。"
    annotated, added = hydrate_core.auto_annotate_w1(bare_bt)
    assert added
    assert "`TTM`（近 4 季滚动）" in annotated
    assert "TTM（TTM" not in annotated
    assert report_lint.scan_unexplained_abbreviations(annotated, is_html=False) == []


def test_hydrate_grounding_excludes_negation_and_deduction_clauses() -> None:
    import hydrate_core

    gt = {"capex": [651.0], "fcf": [-691.0]}
    prose = (
        "非资本开支投资现金净流出合计 7,791.06 亿 CNY。\n"
        "扣除算力采购预付款后第三季度自由现金流可转正至169亿CNY。\n"
    )
    res = hydrate_core.audit_numeric_grounding(prose, gt)
    assert res["ok"] is True, res["mismatches"]

    bad = hydrate_core.audit_numeric_grounding("公司第三季度资本开支为 9,999 亿元。", gt)
    assert bad["ok"] is False
    assert bad["mismatches"][0]["metric"] == "capex"


def test_dossier_transcript_skips_index_table_and_collects_prior_call(tmp_path: Path) -> None:
    import dossier_core

    tr_q3 = tmp_path / "2026Q3_transcript_L1.md"
    filler = "\n".join(f"[{m:02d}:00] Opening management remark line {m}." for m in range(1, 35))
    tr_q3.write_text(
        "\n".join([
            "# 2026Q3 Transcript",
            "层级: L1",
            "| 官方回放页章节索引 | Management Presentation 0:00、Q&A Session 26:13、AI ROI 69:06 |",
            "---",
            "## 0 · 开场与免责声明",
            filler,
            "## 5 · Q&A（录音 26:14）",
            "### Q1 · Analyst",
            "Analyst: What is your AI infrastructure CapEx and Cloud GPU utilization plan?",
            "President: WorkBuddy revenue reached 500M USD, MaaS grew 3x+, and Cloud jumped +35%.",
        ]),
        encoding="utf-8",
    )
    tr_q2 = tmp_path / "2026Q2_transcript_ir.md"
    tr_q2.write_text(
        "\n".join([
            "# 2026Q2 Transcript",
            "层级: L1.5",
            "## Management Presentation",
            "President: Q2 AI capex is a lump sum investment to support cloud and ads.",
            "## Q&A Session",
            "Analyst: Why is AI capex shifting?",
        ]),
        encoding="utf-8",
    )
    tr_q1 = tmp_path / "2026Q1_transcript.md"
    tr_q1.write_text(
        "\n".join([
            "# 2026Q1 Transcript",
            "层级: L1.5",
            "## Management Presentation",
            "President: Q1 baseline commentary.",
        ]),
        encoding="utf-8",
    )
    entries, meta = dossier_core.extract_transcript_excerpts([tr_q1, tr_q2, tr_q3], "FY2026Q3", budget_chars=11000)
    assert meta["file"] == "2026Q3_transcript_L1.md"
    assert meta.get("prior_file") == "2026Q2_transcript_ir.md"
    qa_entries = [e for e in entries if e["category"] == "transcript_qa"]
    assert qa_entries and qa_entries[0]["line_start"] > 10
    assert "WorkBuddy revenue reached 500M USD" in "\n".join(e["excerpt"] for e in entries)
    prior_entries = [e for e in entries if e["category"] == "transcript_prior"]
    assert prior_entries and "lump sum investment" in prior_entries[0]["excerpt"]


def test_dossier_double_spaced_hk_pdf_layout_and_note3(tmp_path: Path) -> None:
    import dossier_core

    mat = tmp_path / "materials"
    mat.mkdir(parents=True)
    hk_q3 = mat / "00700_comp_2026_q3.txt"
    hk_q3.write_text(
        "\n".join([
            "經營盈利。二零二六年第三季的經營盈利同比下降 7%至人民幣 591億元。非國際財",
            "",
            "務報告準則經營盈利同比下降 6%至人民幣 681億元。若剔除新AI產品 3貢獻，非國",
            "",
            "際財務報告準則經營盈利同比增長 8%至人民幣 833億元。",
            "",
            "收入 佔收入總額百分比",
            "",
            "增值服務 98,326 95,860 3% 47% 50%",
            "",
            "若剔除算力",
            "",
            "採購的預付款，我們的自由現金流將轉正至人民幣 169億元。",
            "",
            "按性質劃分的開支",
            "",
            "僱員福利開支 32,585 32,386",
            "",
            "技術基礎設施運營成本（不包括折舊） 19,991 8,623",
        ]),
        encoding="utf-8",
    )
    hk_an = mat / "00700_comp_2025_an.txt"
    hk_an.write_text(
        "\n".join([
            "目錄",
            "120 獨立核數師報告",
            "",
            "獨立核數師報告",
            "我們的意見",
            "我們認為財務報表真實而中肯。",
        ]),
        encoding="utf-8",
    )
    supp = dossier_core.extract_filing_supplemental([hk_q3, hk_an], "hk", "FY2026Q3")
    assert pytest.approx(supp["non_ifrs_ex_ai_op_yi"], rel=1e-3) == 833.0
    assert pytest.approx(supp["fcf_ex_prepay_sq_yi"], rel=1e-3) == 169.0
    evs = dossier_core.extract_evidence_windows([hk_q3, hk_an], "hk", budget_chars=32000)
    all_ex = "\n".join(e["excerpt"] for e in evs)
    assert "833億元" in all_ex
    assert "增值服務 98,326" in all_ex
    assert "32,585" in all_ex and "19,991" in all_ex
    assert not any(e["file"] == "00700_comp_2025_an.txt" and "120 獨立核數師報告" in e.get("section", "") for e in evs)


def test_dossier_hk_windows_inventory_gate_companion_and_supplemental(tmp_path: Path) -> None:
    import dossier_core

    mat = tmp_path / "materials"
    (mat / "disclosures").mkdir(parents=True)
    (mat / "quotes").mkdir(parents=True)
    (mat / "transcripts").mkdir(parents=True)

    (mat / "DB.md").write_text(
        "# DB\n- TX-001: 跟踪 AI 费用拐点\n- TX-002: 跟踪云业务增速\n",
        encoding="utf-8",
    )
    (mat / "shareholder_returns.md").write_text(
        "# 回报台账\nIPO 17.5 亿 -> 累计回报 6,542 亿（373 倍）\n",
        encoding="utf-8",
    )
    (mat / "disclosures" / "2026H1.json").write_text('{"q2_ex_ai_op_yi": 861.0}\n', encoding="utf-8")
    (mat / "quotes" / "2026H1.md").write_text("Management quote: AI compute rental priority.\n", encoding="utf-8")

    hk_q3 = mat / "00700_comp_2026_q3.txt"
    hk_q3.write_text(
        "\n".join([
            "釋義：獨立核數師報告指年報所載核數師意見。",
            "截至二零二六年九月三十日止三個月（人民幣百萬元）",
            "收入 207,336 192,869 8%",
            "非國際財務報告準則經營盈利 68,073 72,570 -6% 75,636 -10%",
            "非國際財務報告準則本公司",
            " 權益持有人應佔盈利 66,519 70,551 -6% 68,415 -3%",
            "若剔除新AI產品貢獻，非國際財務報告準則經營盈利同比增長 8%至人民幣 833億元。",
            "利息及相關開支 3,672 3,212 3,206 10,018 10,133",
            "資本開支 (d) 81,433 52,784 12,983 166,153 59,566",
            "二零二六年第三季，本集團錄得負自由現金流人民幣 691億元，被資本開支付款人民幣 651億元超額抵銷。",
            "若剔除算力採購的預付款，我們的自由現金流將轉正至人民幣 169億元。",
            "簡明綜合財務狀況表（人民幣百萬元）",
            "非流動資產",
            " 無形資產 199,993 205,999",
            " 預付款項、按金及其他資產 162,901 24,540",
            " 定期存款 41,215 70,302",
            "流動資產",
            " 存貨 727 530",
            " 預付款項、按金及其他資產 160,469 111,270",
            " 定期存款 215,944 236,801",
            " 現金及現金等價物 231,717 141,041",
            "資產總額 2,346,717 2,038,986",
            "簡明綜合權益變動表",
            "股份回購及註銷 – – 3,450 – – (30,460) (27,010) – (27,010)",
            "股份回購（將註銷） – – (518) – – – (518) – (518)",
            "業務合併產生的非控制性權益 – – – – – – – 5 5",
            "分部資料",
            "以下呈列可報告分部：",
            "（人民幣百萬元）",
            "增值服務 98,326 95,860 3%",
            "營銷服務 43,049 36,242 19%",
            "16 業務合併",
            "總代價約為人民幣 140億元。",
            "本集團因該交易確認商譽約人民幣 92億元。",
        ]),
        encoding="utf-8",
    )
    hk_h1 = mat / "00700_comp_2026_h1_zh.txt"
    hk_h1.write_text(
        "已發行股份總數為 9,092,234,841股。\n",
        encoding="utf-8",
    )
    hk_an = mat / "00700_comp_2025_an.txt"
    hk_an.write_text(
        "\n".join([
            "釋義 獨立核數師報告 指 核數師報告",
            "目錄 獨立核數師報告 ...... 120",
            "獨立核數師報告",
            "致股東",
            "我們的意見",
            "我們認為，該等綜合財務報表已根據國際財務報告會計準則真實而中肯地反映財務狀況。",
            "21 無形資產",
            "商譽 及技術 合計",
            "人民幣百萬元 人民幣百萬元 人民幣百萬元",
            "年末賬面淨值 153,789 5,212 205,999",
        ]),
        encoding="utf-8",
    )

    bundle = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bundle["meta"]["market"] = "hk"
    bundle["meta"]["currency"] = "CNY"
    bundle["meta"]["quote_currency"] = "HKD"
    bundle["meta"]["data_through"] = "FY2026Q3"
    bundle["fields"]["inventory"]["values"]["FY2026Q3"] = {"value": 7.27e8, "period_end": "2026-09-30"}
    bundle["fields"]["inventory"]["values"]["FY2025Q3"] = {"value": 5.30e8, "period_end": "2025-09-30"}
    bundle["fields"]["total_assets"]["values"]["FY2026Q3"] = {"value": 23467.17e8, "period_end": "2026-09-30"}
    bpath = tmp_path / "hk_bundle.json"
    bpath.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")

    dossier = dossier_core.build_shared_dossier(bpath, materials_dir=mat, period="FY2026Q3")

    # 1) Tiny inventory should NOT emit inventory_divergence; large inventory SHOULD
    assert not any(t["code"] == "inventory_divergence" for t in dossier["anomaly_triggers"])
    bundle["fields"]["inventory"]["values"]["FY2026Q3"] = {"value": 2000e8, "period_end": "2026-09-30"}
    bundle["fields"]["inventory"]["values"]["FY2025Q3"] = {"value": 1000e8, "period_end": "2025-09-30"}
    tr_large = dossier_core.detect_anomaly_triggers(bundle, period="FY2026Q3")
    assert any(t["code"] == "inventory_divergence" for t in tr_large)

    # 2) Buyback main line (27,010) preserved alongside (518); segment table rows & audit opinion body preserved
    all_ex = "\n".join(e["excerpt"] for e in dossier["evidence_registry"])
    assert "股份回購及註銷" in all_ex and "(27,010)" in all_ex
    assert "增值服務 98,326" in all_ex
    assert "真實而中肯" in all_ex
    assert "累計回報 6,542" in all_ex or "6,542" in all_ex

    # 3) Companion tracking items parsed
    ids = {x["id"] for x in dossier.get("prior_tracking_items") or []}
    assert {"TX-001", "TX-002"} <= ids

    # 4) Filing supplemental & ground_truth_pool
    supp = dossier.get("filing_supplemental") or {}
    assert pytest.approx(supp["term_deposits_bs_total_yi"], rel=1e-3) == 2571.59
    assert pytest.approx(supp["prepayments_yi"], rel=1e-3) == 3233.70
    assert pytest.approx(supp["interest_expense_yi"], rel=1e-3) == 100.18
    assert pytest.approx(supp["capex_accrual_sq_yi"], rel=1e-3) == 814.33
    assert pytest.approx(supp["capex_accrual_ytd_yi"], rel=1e-3) == 1661.53
    assert pytest.approx(supp["capex_cash_sq_yi"], rel=1e-3) == 651.0
    assert pytest.approx(supp["fcf_ex_prepay_sq_yi"], rel=1e-3) == 169.0
    assert pytest.approx(supp["non_ifrs_op_sq_yi"], rel=1e-3) == 680.73
    assert pytest.approx(supp["non_ifrs_np_sq_yi"], rel=1e-3) == 665.19
    assert pytest.approx(supp["non_ifrs_ex_ai_op_yi"], rel=1e-3) == 833.0
    assert pytest.approx(supp["goodwill_yi"], rel=1e-3) == 1537.89
    assert pytest.approx(supp["goodwill_addition_yi"], rel=1e-3) == 92.0
    assert pytest.approx(supp["latest_shares_yi"], rel=1e-3) == 90.9223
    assert "真實而中肯" in (supp.get("audit_opinion_excerpt") or {}).get("text", "")

    pool = dossier["ground_truth_pool"]
    assert 814.33 in pool["capex"] or any(abs(v - 814.33) < 0.01 for v in pool["capex"])
    assert 1661.53 in pool["capex"] or any(abs(v - 1661.53) < 0.01 for v in pool["capex"])
    assert 833.0 in pool["operating_profit"] or any(abs(v - 833.0) < 0.01 for v in pool["operating_profit"])


def test_select_evidence_by_priority_round_robin_and_audit_opinion_first() -> None:
    import dossier_core

    pad = "X" * 900
    registry = [
        {"ref_num": 1, "category": "audit_governance", "section": "Definitions", "excerpt": f"glossary {pad}"},
        {"ref_num": 2, "category": "strategy_candor", "section": "2026Q3", "excerpt": f"candor1 {pad}"},
        {"ref_num": 3, "category": "strategy_candor", "section": "2025AN", "excerpt": f"candor2 {pad}"},
        {"ref_num": 4, "category": "strategy_candor", "section": "2024AN", "excerpt": f"candor3 {pad}"},
        {"ref_num": 5, "category": "ma_divestiture", "section": "2026Q3", "excerpt": f"ma1 {pad}"},
        {"ref_num": 6, "category": "ma_divestiture", "section": "2025AN", "excerpt": f"ma2 {pad}"},
        {"ref_num": 7, "category": "capital_allocation", "section": "Equity", "excerpt": f"股份回購及註銷 (27,010) {pad}"},
        {"ref_num": 8, "category": "audit_governance", "section": "Audit Opinion", "excerpt": f"真實而中肯 {pad[:400]}"},
    ]
    prio = {"audit_governance": 0, "strategy_candor": 1, "ma_divestiture": 2, "capital_allocation": 3}
    chosen = dossier_core.select_evidence_by_priority(
        registry, prio, budget_chars=4500, excerpt_limit=1000
    )
    refs = [e["ref_num"] for e in chosen]
    # Round 0 must pull Audit Opinion (ref 8) ahead of Glossary (ref 1), plus 1 each from candor, ma, capital_allocation
    assert refs[0] == 8
    assert {8, 2, 5, 7} <= set(refs)
    assert 1 not in refs[:4]


def test_cross_market_unit_scale_us_bs_order_fx_direction_and_grounding_precision(tmp_path: Path) -> None:
    import bundle_io
    import dossier_core
    import hydrate_core

    # 1) CN filing in yuan despite prose mentioning 百万 + TOC balance sheet line should be skipped
    cn_q3 = tmp_path / "600519_测试_2026_q3.txt"
    cn_q3.write_text(
        "\n".join([
            "目录",
            "合并资产负债表 ...... 5",
            "管理层讨论：去年投入约百万元级别研发。",
            "合并资产负债表",
            "单位：元 币种：人民币",
            "流动资产",
            "预付款项 120,000,000.00 100,000,000.00",
            "非流动资产",
            "商誉 50,000,000.00 50,000,000.00",
            "负债合计 10,000,000.00 10,000,000.00",
            "合并利润表",
            "2026年 1—9月",
            "单位：元 币种：人民币",
            "利息支出 131,040,110.66 136,006,174.86",
        ]),
        encoding="utf-8",
    )
    supp_cn = dossier_core.extract_filing_supplemental([cn_q3], "cn", target_period="FY2026Q3")
    assert supp_cn["interest_expense_yi"] == pytest.approx(1.31, abs=0.01)
    assert supp_cn["interest_expense_horizon"] == "ytd"
    assert supp_cn["prepayments_yi"] == pytest.approx(1.20, abs=0.01)
    assert supp_cn["goodwill_yi"] == pytest.approx(0.50, abs=0.01)
    assert supp_cn["goodwill_period"] == "FY2026Q3"

    # 2) US 10-Q BS in millions with ascending date columns (older left -> newer right)
    us_q3 = tmp_path / "GOOGL_谷歌_2026-09-30_10q.txt"
    us_q3.write_text(
        "\n".join([
            "CONSOLIDATED BALANCE SHEETS",
            "(in millions, except per share amounts)",
            "| As of December 31, 2025 | As of September 30, 2026 |",
            "Current assets:",
            "Prepayments 1,200 | 1,800",
            "Non-current assets:",
            "Goodwill| 33,380 | | | 58,117 |",
            "Liabilities and Stockholders' Equity",
            "Goodwill 999 | 999",
        ]),
        encoding="utf-8",
    )
    supp_us = dossier_core.extract_filing_supplemental([us_q3], "us", target_period="FY2026Q3")
    assert supp_us["goodwill_yi"] == pytest.approx(581.17, abs=0.01)
    assert supp_us["goodwill_period"] == "FY2026Q3"
    assert supp_us["prepayments_yi"] == pytest.approx(18.00, abs=0.01)

    # 3) HK filing in 千元 (1e-5) instead of default 百萬元 (0.01)
    hk_ir = tmp_path / "01234_港股_2026_ir.txt"
    hk_ir.write_text(
        "\n".join([
            "簡明綜合財務狀況表",
            "（以人民幣千元計）",
            "流動資產",
            "定期存款 200,000 100,000",
            "非流動負債",
        ]),
        encoding="utf-8",
    )
    supp_hk = dossier_core.extract_filing_supplemental([hk_ir], "hk")
    assert supp_hk["term_deposits_current_yi"] == pytest.approx(2.00, abs=0.01)

    # 4) FX direction check: inverted pair computes reciprocal; ambiguous note without currency pair returns None
    b_inv = {
        "meta": {"currency": "CNY", "quote_currency": "HKD"},
        "market_series": {"pe_ttm": {"note": "即时汇率 CNY/HKD = 1.1675"}},
    }
    assert bundle_io.extract_fx_rate(b_inv) == pytest.approx(1.0 / 1.1675, rel=1e-4)
    b_ambig = {
        "meta": {"currency": "CNY", "quote_currency": "HKD"},
        "market_series": {"pe_ttm": {"note": "汇率 0.8565 参考"}},
    }
    assert bundle_io.extract_fx_rate(b_ambig) is None

    # 5) Grounding must reject broad `测算` / `按此` false claims while still allowing `扣除算力预付款`
    gt = {"revenue": [2073.36], "fcf": [-691.0]}
    bad = hydrate_core.audit_numeric_grounding("经我们测算，公司营业收入 99999 亿元。", gt)
    assert bad["ok"] is False and bad["mismatches"][0]["metric"] == "revenue"
    good = hydrate_core.audit_numeric_grounding("扣除算力采购预付款后第三季度自由现金流可转正至169亿元。", gt)
    assert good["ok"] is True


def test_web_evidence_contract_grounding_isolation_and_prior_context_ingestion(tmp_path: Path) -> None:
    import dossier_core
    import hydrate_core

    # 1) Markdown table parsing, validation, rendering
    raw_tbl = """
| W1 | 同业对标 | 2026 年 11 月 19 日阿里公告显示九月季资本开支 504.77 亿元（同比增 60%） | https://data.alibabagroup.com/q3-2026.pdf | L1-竞品 |
| W2 | 反证搜索 | 2026 年 11 月第三方监测显示豆包月活达 3 亿级 | QuestMobile 2026-11 | L3-核 |
"""
    entries = hydrate_core.parse_web_evidence(raw_tbl)
    assert len(entries) == 2
    assert entries[0]["id"] == "W1" and entries[0]["level"] == "L1-竞品"
    assert entries[1]["id"] == "W2" and entries[1]["level"] == "L3-核"

    val_ok = hydrate_core.validate_web_evidence("同季阿里资本开支 504.77 亿元 [W1]，豆包月活领先 [W2]。", entries)
    assert val_ok["ok"] is True and val_ok["cited_ids"] == ["W1", "W2"]

    val_missing = hydrate_core.validate_web_evidence("引用不存在条目 [W9]。", entries)
    assert val_missing["ok"] is False and val_missing["missing_ids"] == ["W9"]

    bad_entries = hydrate_core.parse_web_evidence("| W1 | 竞品 | 未写年份的传闻 | — |")
    val_bad = hydrate_core.validate_web_evidence("传闻 [W1]。", bad_entries)
    assert val_bad["ok"] is False and val_bad["undated_or_unsourced"]

    rendered = hydrate_core.render_web_evidence_section(entries)
    assert "### 外部联网与竞品核查索引" in rendered and "| [W1] |" in rendered

    # 2) [W1] / L1-竞品 / L3-核 clause exempts external peer numbers from target grounding, while unmarked target claims stay strict
    gt = {"capex": [651.0], "revenue": [2073.36]}
    peer_ok = hydrate_core.audit_numeric_grounding("阿里巴巴同季资本开支 504.77 亿元 [W1]。", gt)
    assert peer_ok["ok"] is True
    target_bad = hydrate_core.audit_numeric_grounding("公司当季资本开支 504.77 亿元。", gt)
    assert target_bad["ok"] is False and target_bad["mismatches"][0]["metric"] == "capex"

    # 3) prior_tracking.json (structured) + prior_moat_anchor.md ingestion in dossier_core
    mat = tmp_path / "materials"
    pc = mat / "prior_context"
    pc.mkdir(parents=True)
    (pc / "prior_tracking.json").write_text(
        json.dumps(
            {
                "items": [
                    {"id": "TX-005", "title": "新AI单季亏损是否收窄", "caliber": "剔除新AI非IFRS经营盈利差额", "status": "open"},
                    {"id": "TX-006", "title": "算力预付款余额是否回落", "threshold": "<2286亿", "status": "open"},
                    {"id": "TX-999", "title": "已关闭项", "status": "closed"},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (pc / "prior_moat_anchor.md").write_text(
        "# 历史双向战史锚点\n受攻史：米聊/来往/多闪/朝夕光年均未击穿关系链。\n出击史：拍拍/微视失利，微信红包/视频号胜出。\n",
        encoding="utf-8",
    )
    comps = dossier_core._discover_companion_files(mat)
    evs, t_items = dossier_core.extract_companion_materials(comps, budget_chars=8000, materials_dir=mat)
    t_ids = [t["id"] for t in t_items]
    assert t_ids == ["TX-005", "TX-006"]
    assert "剔除新AI非IFRS经营盈利差额" in t_items[0]["text"]
    assert any(e["category"] == "prior_moat_anchor" for e in evs)


def test_format_mobile_readability_zero_loss_and_structure_guards() -> None:
    import re
    import hydrate_core

    def _strip_layout_tokens(s: str) -> str:
        # Remove only layout whitespace, newlines, and list/sub-bullet markers added at line starts
        lines = []
        for ln in s.splitlines():
            t = re.sub(r"^\s*-\s+", "", ln.strip())
            lines.append(t)
        return re.sub(r"\s+", "", "".join(lines))

    sample = "\n".join([
        "# 样本公司（00001）3R 分析",
        "## 1. Right Business",
        "- **M0 赚钱机制**：公司以「主平台 + 内容 + 支付」为底座，2026Q3 营收为 2073.36 亿元（同比增长 8%）[1]：其一为游戏收入 983.26 亿元，包括自研与代理流水 [1]；其二为广告收入 430.49 亿元，依托微信视频号生态变现 [1]；其三为金融科技收入 636.55 亿元，提供商业支付与云计算服务 [1][W1]。",
        "- **B3 提价权（危机压力测试）**：过去十年毛利率从 45.0% 稳步升至 56.2%，毛销差同步扩至 50.7%，不存在高费用换增长的伪提价信号。2022 年行业逆风下营收微降 1.0%，但 2024 年迅速恢复至 52.9% 且无压货。综合判定为 **B 级（温和结构性提价权）** [1]。",
        "- **反证搜索**：空头提出两大质疑：① **算力开支大增**：单季资本开支达 651.00 亿元且自由现金流转负为 -691.00 亿元 [W1]；② **外部管制收紧**：限制措施可能延长下代模型训练周期（含括号内①非列表②数字不受影响）[W2]。**实证回应**：首先，若剔除算力采购预付款，当季自由现金流仍为正 169.00 亿元；其次，非人工成本外主业利润率稳定在 40.2% [1]；再次，推理可迁移至替代算力平台 [W2]。",
        "第一段超长散文说明公司本季营收达到 2073.36 亿元，同比增长 7.5%，毛利率维持在 55.9% 高位 [1]。同时经营活动现金流为 26.52 亿元，主要是算力预付款集中支付导致短期现金流出扩大，应收账款周转天数仍然保持在 22.8 天健康水平 [1]。另一方面期末净现金转为净债务 137.02 亿元，但广义现金储备高达 5257.27 亿元，流动性覆盖倍数充足且无短期违约风险 [1]。",
        "**节首总判**：主线指标总体稳健，以下为核查明细。",
        "- ✅ **审计意见为标准无保留。** 这是一条超长超过一百二十字的红旗判定文本但不得被拆行因为排雷门禁对判定条目按单行校验且已受一百二十字上线限制所以必须原样保护不被拆行 [1]。",
        "**节尾结论**：内部防线完好。",
        "| 指标 | 2026Q3 | 2025 |",
        "|---|---:|---:|",
        "| 营业收入 | 2073.36 | 7517.66 |",
        "> 引用提示：长句超过 160 字的引用块应当保持紧凑不被拆散。这里特意凑足两百字确认引用保护机制严格生效，不会把连续引用行切开或改写里面的字符与标点符号，保持原文结构稳定。[1]",
        "```python",
        "long_code = '这里有一百六十多个字以上的代码字符串。第一句。第二句。①不应该拆分；②也不应该插入空行。' * 2",
        "```",
        "### 3.3 数据引用索引与验算记录",
        "- `calc_verify.py` 复核 `2073.36 - 914.25 = 1159.11`。禁止拆分这里的长句即使超过两百字也是如此，以确保计算留痕和公网出处链接 https://example.com/a.pdf?x=1&y=2。安全留存完整。",
        "DONE",
    ]) + "\n"

    formatted, stats = hydrate_core.format_mobile_readability(sample)
    assert stats["enumerations_split"] >= 2
    assert stats["paragraphs_split"] >= 1
    assert stats["blank_lines_added"] >= 4

    # 1) Zero character deletion guarantee across the document
    assert _strip_layout_tokens(formatted) == _strip_layout_tokens(sample)

    # 2) Leading/nested indentation preserved & no accidental >=4 space continuation paragraphs
    assert "  - 其一为游戏收入" in formatted
    assert "  - ① **算力开支大增**" in formatted
    assert "  - **实证回应**：" in formatted
    assert "    - 首先，若剔除算力采购预付款" in formatted
    assert "含括号内①非列表②数字" in formatted  # parens untouched

    # 3) Breathing blank lines around headings, tables, prose<->list, code fences, blockquotes
    assert "## 1. Right Business\n\n-" in formatted
    assert "**节首总判**：主线指标总体稳健，以下为核查明细。\n\n- ✅" in formatted
    assert "\n\n**节尾结论**：内部防线完好。\n\n|" in formatted
    assert "| 营业收入 | 2073.36 | 7517.66 |\n\n> 引用提示" in formatted

    # 4) Protected blocks untouched: emoji bullet, code fence, blockquote, ### 3.3, DONE at last line
    assert "- ✅ **审计意见为标准无保留。** 这是一条超长超过一百二十字" in formatted
    assert formatted.splitlines()[-1] == "DONE"
    assert "https://example.com/a.pdf?x=1&y=2。安全留存完整。" in formatted

    # 5) 3R Q1 guard: B3 first chunk must contain both 提价权 and B 级 in one block (isolated load, zero sys.path pollution)
    import importlib.util as _ilu
    r3_ra_path = Path(__file__).resolve().parents[2] / "3r-framework" / "scripts" / "report_assertions.py"
    spec = _ilu.spec_from_file_location("isolated_3r_ra_mob", r3_ra_path)
    assert spec is not None and spec.loader is not None
    r3_ra = _ilu.module_from_spec(spec)
    spec.loader.exec_module(r3_ra)
    q1_res: list[tuple[str, str, str]] = []
    r3_ra.check_q1(formatted.splitlines(), formatted, lambda st, code, desc: q1_res.append((code, st, desc)))
    assert q1_res and q1_res[0][1] == "PASS", f"Q1 broke after split: {q1_res}"


def test_extract_companion_materials_governance_proxy_coexists_with_intel(tmp_path: Path) -> None:
    import dossier_core

    gov = tmp_path / "2016-11-01_governance_proxy.md"
    intel = tmp_path / "2016-11-01_historical_intel.md"
    gov.write_text("# Apple Governance Proxy\n" + ("Board recommends FOR Proposal 1.\n" * 160), encoding="utf-8")
    intel.write_text("# Apple Historical Intel\n" + ("- [2016-10-25] Competitor launch note.\n" * 120), encoding="utf-8")

    assert dossier_core._classify_companion(gov, gov.name) == "governance_proxy"
    entries, _ = dossier_core.extract_companion_materials([gov, intel], materials_dir=tmp_path)
    by_cat = {e["category"]: e for e in entries}
    assert "governance_proxy" in by_cat
    assert "historical_intel" in by_cat
    assert by_cat["governance_proxy"]["level"] == "L1-治理与公告"
    assert by_cat["historical_intel"]["level"] == "L3-历史情报"






