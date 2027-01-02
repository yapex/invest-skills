"""Phase 0 fast-path regression tests (grounding false positives, dedup, roiic, wave1+human_note, risk_gate)."""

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


def test_grounding_exempts_segment_revenues_but_blocks_tampered_total() -> None:
    gt = {"revenue": [183.38]}
    # Segment revenues with period modifiers, extended names, and parentheticals must NOT false-positive
    prose_ok = (
        "住宿预订第三季度营收 85.39 亿元，交通票务营收 62.22 亿元，"
        "旅游度假营收 18.34 亿元，商旅管理营收 8.22 亿元，"
        "其他业务（广告与金融等）营收 64 亿元。"
    )
    res_ok = hydrate_core.audit_numeric_grounding(prose_ok, gt)
    assert res_ok["ok"] is True, res_ok

    # Tampered consolidated revenues MUST still be 100% intercepted
    for bad_clause in (
        "2026Q3 公司营收 299.0 亿元。",
        "本期总营收 500 亿元。",
        "2026Q3 集团营收 299 亿元。",
        "2026Q3 合并营收 299 亿元。",
        "2026Q3 营收 299.0 亿元。",
    ):
        res_bad = hydrate_core.audit_numeric_grounding(bad_clause, gt)
        assert res_bad["ok"] is False, f"Should have blocked: {bad_clause}"
        assert res_bad["mismatches"][0]["metric"] == "revenue"


def test_annual_filing_md_txt_dedup_preserves_companion_anchor(tmp_path: Path) -> None:
    mat = tmp_path / "ir"
    mat.mkdir()
    (mat / "09961_2025_an.txt").write_text("Annual report 2025\nRevenue 183\n", encoding="utf-8")
    (mat / "09961_2025_an.md").write_text("# Annual report 2025\nRevenue 183\n", encoding="utf-8")
    (mat / "09961_2024_an.txt").write_text("Annual report 2024\n", encoding="utf-8")
    (mat / "TCOM_2024_an.md").write_text("# Annual report 2024\n", encoding="utf-8")
    pc = mat / "prior_context"
    pc.mkdir()
    (pc / "prior_moat_anchor.md").write_text("# Moat anchor\n", encoding="utf-8")

    filings, _ = dossier_core._discover_materials(mat)
    names = [p.name for p in filings]
    assert len([n for n in names if "2025" in n]) == 1, names
    assert len([n for n in names if "2024" in n]) == 1, names

    comps = dossier_core._discover_companion_files(mat)
    comp_names = [p.name for p in comps]
    assert "prior_moat_anchor.md" in comp_names
    assert "09961_2025_an.md" not in comp_names
    assert "TCOM_2024_an.md" not in comp_names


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


def test_risk_gate_tier_normalization() -> None:
    rs_scripts = ROOT / "risk-scan" / "scripts"
    if str(rs_scripts) not in sys.path:
        sys.path.insert(0, str(rs_scripts))
    import hydrate_ring as rs_hr  # noqa: E402

    assert rs_hr._normalize_risk_tier_code("🟢 低风险", True) == "low"
    assert rs_hr._normalize_risk_tier_code("🟡 中风险", True) == "medium"
    assert rs_hr._normalize_risk_tier_code("🟠 中高风险", True) == "medium_high"
    assert rs_hr._normalize_risk_tier_code("🔴 高风险", True) == "high"
    assert rs_hr._normalize_risk_tier_code("⛔ 直接排除", True) == "exclude"
    assert rs_hr._normalize_risk_tier_code("🟢 低风险", False) == "unknown"
    gate = rs_hr._build_risk_gate("🟡 中风险", "现金流稳健", "无大疑点", {"solvency_red_flags": ["M1"]}, True)
    assert gate["tier_code"] == "medium"
    assert gate["red_flags"] == ["M1"]
    assert gate["l0_passed"] is True
