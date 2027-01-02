"""Phase 0 fast-path regression tests (grounding false positives, ticker-safe dedup,
strict _FILING_MD_RE, roiic, wave1+human_note, risk_gate raw_tier_code)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHARED_SCRIPTS = ROOT / "invest-shared" / "scripts"
if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))

import dossier_core  # noqa: E402
import hydrate_core  # noqa: E402


def test_grounding_exempts_segment_revenues_but_blocks_tampered_total_and_tickers() -> None:
    gt = {"revenue": [183.38]}
    prose_ok = (
        "住宿预订第三季度营收 85.39 亿元，交通票务营收 62.22 亿元，"
        "旅游度假营收 18.34 亿元，商旅管理营收 8.22 亿元，"
        "其他业务（广告与金融等）营收 64 亿元。"
    )
    res_ok = hydrate_core.audit_numeric_grounding(prose_ok, gt)
    assert res_ok["ok"] is True, res_ok

    for bad_clause in (
        "2026Q3 公司营收 299.0 亿元。",
        "本期总营收 500 亿元。",
        "2026Q3 集团营收 299 亿元。",
        "2026Q3 合并营收 299 亿元。",
        "2026Q3 营收 299.0 亿元。",
        "公司整体业务营收 299 亿元。",
        "公司核心业务营收 299 亿元。",
        "公司金融营收 299 亿元。",
        "公司国内营收 299 亿元。",
        "TCOM 营收 299 亿元。",
    ):
        res_bad = hydrate_core.audit_numeric_grounding(bad_clause, gt)
        assert res_bad["ok"] is False, f"Should have blocked: {bad_clause}"
        assert res_bad["mismatches"][0]["metric"] == "revenue"


def test_ticker_with_20xx_digits_not_mistaken_for_year_002027_and_02020(tmp_path: Path) -> None:
    mat_fm = tmp_path / "sz002027"
    mat_fm.mkdir()
    for y in (2022, 2023, 2024, 2025):
        (mat_fm / f"002027_分众传媒_{y}_an.txt").write_text(f"Annual {y}\n", encoding="utf-8")
    (mat_fm / "002027_分众传媒_2025_q3.txt").write_text("Q3 2025\n", encoding="utf-8")
    (mat_fm / "002027_分众传媒_2026_q3.txt").write_text("Q3 2026\n", encoding="utf-8")

    filings_fm, _ = dossier_core._discover_materials(mat_fm)
    names_fm = sorted(p.name for p in filings_fm)
    assert len(names_fm) == 6, names_fm
    assert "002027_分众传媒_2026_q3.txt" in names_fm
    assert "002027_分众传媒_2025_an.txt" in names_fm

    mat_anta = tmp_path / "hk02020"
    mat_anta.mkdir()
    for y in (2022, 2023, 2024, 2025):
        (mat_anta / f"02020_安踏体育_{y}_an.txt").write_text(f"Annual {y}\n", encoding="utf-8")
    filings_anta, _ = dossier_core._discover_materials(mat_anta)
    assert len(filings_anta) == 4, [p.name for p in filings_anta]


def test_md_filing_never_evicts_txt_and_human_notes_preserved(tmp_path: Path) -> None:
    mat = tmp_path / "ir"
    mat.mkdir()
    # Both .txt and .md exist: .txt MUST remain in filings; converted .md excluded from companions
    (mat / "09961_携程集团_2020_an.txt").write_text("Annual 2020 raw text\n", encoding="utf-8")
    (mat / "09961_携程集团_2020_an.md").write_text("# Annual 2020\n", encoding="utf-8")
    (mat / "09961_携程集团_2025_an.txt").write_text("Annual 2025\n", encoding="utf-8")
    (mat / "09961_携程集团_2025_an.md").write_text("# Annual 2025\n", encoding="utf-8")
    # Reviewer P1-2 negative cases: MUST stay in companions
    kept_companions = (
        "09961_2026_q3_human_notes.md",
        "moat_anchor_2025_an_review.md",
        "2025_an_supplement_manual.md",
        "09961_2025_中期假设.md",
        "prior_moat_anchor.md",
        "002027_分众传媒_2026Q3_互动易问答-20261104.md",
    )
    for fn in kept_companions:
        (mat / fn).write_text(f"# {fn}\n", encoding="utf-8")

    filings, _ = dossier_core._discover_materials(mat)
    fnames = [p.name for p in filings]
    assert "09961_携程集团_2020_an.txt" in fnames
    assert "09961_携程集团_2025_an.txt" in fnames
    assert not any(n.endswith(".md") for n in fnames)

    comps = [p.name for p in dossier_core._discover_companion_files(mat)]
    for fn in kept_companions:
        assert fn in comps, f"Companion erroneously dropped: {fn}"
    assert "09961_携程集团_2020_an.md" not in comps
    assert "09961_携程集团_2025_an.md" not in comps

    # Announcement `.md` with NO corresponding `.txt` MUST fall back to companions
    for ann_md in ("09961_携程集团_2025_H1公告.md", "09961_携程集团_2026_Q3公告.md"):
        (mat / ann_md).write_text(f"# {ann_md}\n", encoding="utf-8")
    comps2 = [p.name for p in dossier_core._discover_companion_files(mat)]
    assert "09961_携程集团_2025_H1公告.md" in comps2
    assert "09961_携程集团_2026_Q3公告.md" in comps2


def test_roiic_returns_zero_with_na_when_fewer_than_6_years(tmp_path: Path) -> None:
    bundle = {
        "meta": {"code": "09961", "company": "TestCo", "market": "hk", "currency": "CNY", "data_through": "FY2025"},
        "fields": {
            "parent_net_profit": {
                "unit": "CNY", "cumulative": True,
                "values": {f"FY{y}": {"value": 10e8} for y in (2022, 2023, 2024, 2025)},
            },
            "current_assets": {
                "unit": "CNY", "cumulative": False,
                "values": {f"FY{y}": {"value": 50e8} for y in (2022, 2023, 2024, 2025)},
            },
            "current_liabilities": {
                "unit": "CNY", "cumulative": False,
                "values": {f"FY{y}": {"value": 20e8} for y in (2022, 2023, 2024, 2025)},
            },
        },
    }
    bp = tmp_path / "short_bundle.json"
    bp.write_text(json.dumps(bundle), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-B", str(ROOT / "3r-framework" / "scripts" / "roiic.py"), str(bp)],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "N/A" in proc.stdout


def test_risk_gate_tier_normalization_and_raw_tier_code() -> None:
    rs_scripts = ROOT / "risk-scan" / "scripts"
    if str(rs_scripts) not in sys.path:
        sys.path.insert(0, str(rs_scripts))
    import hydrate_ring as rs_hr  # noqa: E402

    assert rs_hr._normalize_risk_tier_code("🟢 低风险", True) == "low"
    assert rs_hr._normalize_risk_tier_code("🟡 中风险", True) == "medium"
    assert rs_hr._normalize_risk_tier_code("中低风险", True) == "medium"
    assert rs_hr._normalize_risk_tier_code("🟠 中高风险", True) == "medium_high"
    assert rs_hr._normalize_risk_tier_code("🔴 高风险", True) == "high"
    assert rs_hr._normalize_risk_tier_code("⛔ 直接排除", True) == "exclude"
    assert rs_hr._normalize_risk_tier_code("🔴 高风险", False) == "unknown"

    gate_fail = rs_hr._build_risk_gate("🔴 高风险", "异常", "疑点", {"solvency_red_flags": ["M5"]}, False)
    assert gate_fail["tier_code"] == "unknown"
    assert gate_fail["raw_tier_code"] == "high"
    assert gate_fail["l0_passed"] is False
