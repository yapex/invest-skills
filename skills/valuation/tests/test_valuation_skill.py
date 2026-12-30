"""Tests for standalone skills/valuation/ and transparent 3r-framework compatibility shims."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

VAL_SKILL = Path(__file__).resolve().parents[1]
VAL_SCRIPTS = VAL_SKILL / "scripts"
R3_SCRIPTS = VAL_SKILL.parent / "3r-framework" / "scripts"
SAMPLE_BUNDLE = VAL_SKILL.parent / "3r-framework" / "examples" / "sample-bundle.json"

NAMES = ("dcf_scenario", "implied_growth_revalue", "g3_valuation", "pe_percentile", "combs_fcf_screen")


def _load_fresh(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return sys.modules[name]


def test_valuation_scripts_direct_and_shim_identity():
    for name in NAMES:
        val_mod = _load_fresh(VAL_SCRIPTS / f"{name}.py", f"_valuation_skill_{name}")
        shim_mod = _load_fresh(R3_SCRIPTS / f"{name}.py", f"_test_shim_{name}")
        assert shim_mod is val_mod, f"{name} shim did not resolve to identical module object"


def test_valuation_dcf_r1_r4_rules_and_cli_parity():
    dcf = _load_fresh(VAL_SCRIPTS / "dcf_scenario.py", "_valuation_skill_dcf_scenario")
    assert dcf.TIER_PREMIUM == {
        "utility": (0.040, 0.075),
        "core": (0.050, 0.085),
        "volatile": (0.060, 0.105),
    }
    assert dcf.STD_DISCOUNT == {"high": 0.20, "normal": 0.30}
    assert dcf.DEEP_DISCOUNT == {"high": 0.30, "normal": 0.35}
    assert dcf.SELL_FLOOR_MULT == {"high": 1.35, "normal": 1.25}
    assert dcf.DEFAULT_CASH_HAIRCUT == 0.85

    args = ["820", "--shares", "12.5008", "--certainty", "high", "--rf", "0.02", "--payout", "0.5"]
    p_val = subprocess.run([sys.executable, str(VAL_SCRIPTS / "dcf_scenario.py"), *args], capture_output=True, text=True)
    p_r3 = subprocess.run([sys.executable, str(R3_SCRIPTS / "dcf_scenario.py"), *args], capture_output=True, text=True)
    assert p_val.returncode == 0, p_val.stderr
    assert p_r3.returncode == 0, p_r3.stderr
    assert p_val.stdout == p_r3.stdout


def test_valuation_all_four_clis_run():
    p_dcf = subprocess.run([sys.executable, str(VAL_SCRIPTS / "dcf_scenario.py"), "100", "--shares", "10"], capture_output=True, text=True)
    assert p_dcf.returncode == 0, p_dcf.stderr
    p_igr = subprocess.run(
        [sys.executable, str(VAL_SCRIPTS / "implied_growth_revalue.py"), "--price", "20", "--shares", "10", "--ni-fwd", "10"],
        capture_output=True, text=True,
    )
    assert p_igr.returncode == 0, p_igr.stderr
    p_pe = subprocess.run([sys.executable, str(VAL_SCRIPTS / "pe_percentile.py"), str(SAMPLE_BUNDLE)], capture_output=True, text=True)
    assert p_pe.returncode == 0, p_pe.stderr
    p_g3 = subprocess.run([sys.executable, str(VAL_SCRIPTS / "g3_valuation.py"), "--help"], capture_output=True, text=True)
    assert p_g3.returncode == 0, p_g3.stderr


def test_valuation_no_reverse_dependency_on_3r_framework():
    for py_name in ("_val_common.py", "dcf_scenario.py", "implied_growth_revalue.py", "g3_valuation.py", "pe_percentile.py", "combs_fcf_screen.py"):
        src = (VAL_SCRIPTS / py_name).read_text(encoding="utf-8")
        assert "3r-framework" not in src, f"{py_name} unexpectedly references 3r-framework"
    skill_md = (VAL_SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert "严禁直接作为买入依据" in skill_md
    assert "certainty normal" in skill_md


def test_valuation_check_paths_all_docs():
    proc = subprocess.run(
        [sys.executable, str(VAL_SCRIPTS / "check_paths.py"), "--all-docs"],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "MISS=0" in proc.stdout


def test_valuation_deterministic_net_cash_and_g1_helpers():
    dcf = _load_fresh(VAL_SCRIPTS / "dcf_scenario.py", "_valuation_skill_dcf_scenario")

    # Rich cash company (separate ST investments)
    nc = dcf.compute_excess_net_cash_from_balance(
        cash_and_equivalents=204.84,
        short_term_investments=466.71,
        long_term_marketable_securities=1704.30,
        cash_includes_st=False,
        short_term_debt=116.05,
        long_term_debt=754.27,
        total_debt=870.32,
        current_assets=1068.69,
        current_liabilities=790.06,
        revenue=2156.39,
        rf_10y=0.0183,
    )
    assert nc["broad_cash"] == pytest.approx(2375.85, abs=1e-4)
    assert nc["excess_gross"] == pytest.approx(1228.66, abs=1e-2)
    assert nc["excess_conserv"] == pytest.approx(nc["excess_gross"] * 0.85, abs=1e-4)

    # Merged cash tag must NOT double-count short_term_investments
    nc_merged = dcf.compute_excess_net_cash_from_balance(
        cash_and_equivalents=671.55,
        short_term_investments=466.71,
        long_term_marketable_securities=1704.30,
        cash_includes_st=True,
        short_term_debt=116.05,
        long_term_debt=754.27,
        total_debt=870.32,
        current_assets=1068.69,
        current_liabilities=790.06,
        revenue=2156.39,
        rf_10y=0.0183,
    )
    assert nc_merged["broad_cash"] == pytest.approx(nc["broad_cash"], abs=1e-4)

    # Net-debt company -> 0 excess cash
    nc_debt = dcf.compute_excess_net_cash_from_balance(
        cash_and_equivalents=15.0,
        total_debt=100.0,
        revenue=400.0,
        rf_10y=0.02,
    )
    assert nc_debt["excess_gross"] == 0.0
    assert nc_debt["excess_conserv"] == 0.0
    assert nc_debt["interest_deduction"] == 0.0

    # Conservative g1 derivation
    stagnant = [
        {"fy": 2021, "revenue": 100.0, "net_income": 20.0},
        {"fy": 2022, "revenue": 102.0, "net_income": 19.8},
        {"fy": 2023, "revenue": 104.0, "net_income": 19.5},
        {"fy": 2024, "revenue": 105.0, "net_income": 19.4},
    ]
    assert dcf.derive_conservative_g1(stagnant) == [0.02, 0.04, 0.07]

    fast = [
        {"fy": 2019, "revenue": 100.0, "net_income": 10.0},
        {"fy": 2020, "revenue": 130.0, "net_income": 14.0},
        {"fy": 2021, "revenue": 170.0, "net_income": 20.0},
        {"fy": 2022, "revenue": 220.0, "net_income": 28.0},
        {"fy": 2023, "revenue": 290.0, "net_income": 40.0},
        {"fy": 2024, "revenue": 380.0, "net_income": 55.0},
    ]
    assert dcf.derive_conservative_g1(fast) == [0.09, 0.12, 0.15]


def test_pe_percentile_isolated_importlib_load_succeeds():
    code = (
        "import importlib.util, pathlib; "
        f"p = pathlib.Path({str(VAL_SCRIPTS / 'pe_percentile.py')!r}).resolve(); "
        "spec = importlib.util.spec_from_file_location('pe_isolated', p); "
        "mod = importlib.util.module_from_spec(spec); "
        "spec.loader.exec_module(mod); "
        "assert hasattr(mod, 'percentile')"
    )
    proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_check_paths_respects_invest_shared_home(tmp_path: Path):
    import os
    import shutil

    isolated_val = tmp_path / "standalone" / "valuation" / "scripts"
    isolated_val.mkdir(parents=True)
    shutil.copy2(VAL_SCRIPTS / "check_paths.py", isolated_val / "check_paths.py")

    env = dict(os.environ)
    env["INVEST_SHARED_HOME"] = str((VAL_SKILL.parent / "invest-shared").resolve())
    proc = subprocess.run(
        [sys.executable, str(isolated_val / "check_paths.py"), "--help"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_dcf_scenario_cli_rejects_out_of_range_payout_and_discounts():
    for bad_args in (
        ["100", "--shares", "10", "--payout", "-0.1"],
        ["100", "--shares", "10", "--payout", "1.2"],
        ["100", "--shares", "10", "--std-discount", "1.0"],
        ["100", "--shares", "10", "--deep-discount", "-0.05"],
    ):
        proc = subprocess.run(
            [sys.executable, str(VAL_SCRIPTS / "dcf_scenario.py"), *bad_args],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 2, f"Expected exit 2 for {bad_args}, got {proc.returncode}: {proc.stdout}"


def test_implied_growth_revalue_excess_net_cash_and_r_centered_table():
    igr = _load_fresh(VAL_SCRIPTS / "implied_growth_revalue.py", "_valuation_skill_implied_growth_revalue")
    expected_g = igr.g_two_stage(800.0, 50.0, 0.085, 0.03, 10)
    assert expected_g is not None

    proc = subprocess.run(
        [
            sys.executable,
            str(VAL_SCRIPTS / "implied_growth_revalue.py"),
            "--price", "100",
            "--shares", "10",
            "--ni-fwd", "50",
            "--r", "0.085",
            "--excess-net-cash", "200",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "7.5%" in proc.stdout and "8.5%" in proc.stdout and "9.5%" in proc.stdout
    assert f"{expected_g:+.1%}" in proc.stdout


def test_3r_shim_missing_valuation_raises_clear_import_error(tmp_path: Path):
    import shutil

    shim_dir = tmp_path / "isolated_skills" / "3r-framework" / "scripts"
    shim_dir.mkdir(parents=True)
    shutil.copy2(R3_SCRIPTS / "dcf_scenario.py", shim_dir / "dcf_scenario.py")
    proc = subprocess.run(
        [sys.executable, str(shim_dir / "dcf_scenario.py"), "--help"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "ImportError" in proc.stderr
    assert "valuation" in proc.stderr


def test_dcf_label_implied_growth_warning_and_pe_staleness(tmp_path: Path):
    import json

    for extra in ((), ("--markdown",)):
        p_dcf = subprocess.run(
            [sys.executable, str(VAL_SCRIPTS / "dcf_scenario.py"), "100", "--shares", "10", "--price", "20", *extra],
            capture_output=True, text=True,
        )
        assert p_dcf.returncode == 0, p_dcf.stderr
        assert "唐朝口径" not in p_dcf.stdout
        assert "极端泡沫硬卖线" in p_dcf.stdout

    # +4.9% diff should NOT trigger toxic warning
    p_igr_ok = subprocess.run(
        [sys.executable, str(VAL_SCRIPTS / "implied_growth_revalue.py"),
         "--price", "300", "--shares", "90", "--ni-ttm", "2359.9", "--ni-norm", "2249.2", "--ni-fwd", "2249.2"],
        capture_output=True, text=True,
    )
    assert p_igr_ok.returncode == 0, p_igr_ok.stderr
    assert "E 有毒" not in p_igr_ok.stdout

    # +75% diff MUST trigger toxic warning
    p_igr_bad = subprocess.run(
        [sys.executable, str(VAL_SCRIPTS / "implied_growth_revalue.py"),
         "--price", "131", "--shares", "13.4", "--ni-ttm", "134.4", "--ni-norm", "76.8", "--ni-fwd", "84.4"],
        capture_output=True, text=True,
    )
    assert p_igr_bad.returncode == 0, p_igr_bad.stderr
    assert "E 有毒" in p_igr_bad.stdout

    # STALE + <60 months
    stale_bundle = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    stale_bundle["meta"]["as_of"] = "2026-12-28"
    pts = {f"2023-{m:02d}-28": 15.0 + m * 0.1 for m in range(1, 13)}
    pts["2026-11-17"] = 12.41
    stale_bundle["market_series"]["pe_ttm"]["values"] = pts
    sb_path = tmp_path / "stale_pe.json"
    sb_path.write_text(json.dumps(stale_bundle, ensure_ascii=False), encoding="utf-8")
    p_stale = subprocess.run([sys.executable, str(VAL_SCRIPTS / "pe_percentile.py"), str(sb_path)], capture_output=True, text=True)
    assert p_stale.returncode == 0, p_stale.stderr
    assert "[STALE]" in p_stale.stdout
    assert "样本窗不足" in p_stale.stdout

    # Fresh (<10 days lag) MUST NOT print [STALE]
    stale_bundle["meta"]["as_of"] = "2026-11-20"
    fb_path = tmp_path / "fresh_pe.json"
    fb_path.write_text(json.dumps(stale_bundle, ensure_ascii=False), encoding="utf-8")
    p_fresh = subprocess.run([sys.executable, str(VAL_SCRIPTS / "pe_percentile.py"), str(fb_path)], capture_output=True, text=True)
    assert p_fresh.returncode == 0, p_fresh.stderr
    assert "[STALE]" not in p_fresh.stdout


def test_implied_growth_fallback_and_net_cash_help(tmp_path: Path):
    p_help = subprocess.run(
        [sys.executable, str(VAL_SCRIPTS / "implied_growth_revalue.py"), "--help"],
        capture_output=True, text=True,
    )
    assert p_help.returncode == 0, p_help.stderr
    assert "已乘 85%" in p_help.stdout

    p_fb = subprocess.run(
        [
            sys.executable, str(VAL_SCRIPTS / "implied_growth_revalue.py"),
            "--price", "200", "--shares", "10", "--ni-norm", "100",
            "--excess-net-cash", "200", "--ladder", "160:低档,200:现价",
        ],
        capture_output=True, text=True,
    )
    assert p_fb.returncode == 0, p_fb.stderr
    assert "自动回退使用 --ni-norm = 100.00 亿" in p_fb.stdout
    assert "经营估值 1,800 亿（超额净现金按已乘85%保守口径计）" in p_fb.stdout
    assert "== 表2：DCF 反推隐含增长（NI₀ = 常态化 100.0 亿）==" in p_fb.stdout
    assert "== 表3：价格阶梯" in p_fb.stdout
    assert "低档" in p_fb.stdout and "现价" in p_fb.stdout



