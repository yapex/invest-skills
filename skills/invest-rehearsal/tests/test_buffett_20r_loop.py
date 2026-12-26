"""Offline TDD tests for buffett_20r_loop.py (split-invariant 5Y ground truth, anti-gaming, blind isolation, OLE2/BIFF8, dedup, AST guard)."""
from __future__ import annotations

import argparse
import ast
import json
import math
import re
import struct
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = TESTS_DIR.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import buffett_20r_loop as bl  # noqa: E402
from pit_backtest.errors import HoldoutLockedError  # noqa: E402


def _make_bars_series(
    start: str,
    n_days: int,
    *,
    base_px: float = 100.0,
    split_day_idx: int | None = None,
    split_factor: float = 1.0,
) -> list[dict]:
    d0 = date.fromisoformat(start)
    cur = d0
    out: list[dict] = []
    while len(out) < n_days:
        if cur.weekday() < 5:
            idx = len(out)
            is_split = split_day_idx is not None and idx == split_day_idx
            post_split = split_day_idx is not None and idx >= split_day_idx
            px = base_px / split_factor if post_split else base_px
            out.append({
                "date": cur.isoformat(),
                "unadj_close": px,
                "adj_close": base_px,
                "split_ratio": split_factor if is_split else 1.0,
                "rf_10y": 0.03,
                "cash_rf": 0.02,
                "tier2_tr": 100.0,
                "fx_to_base": 1.0,
            })
        cur += timedelta(days=1)
    return out


def _make_annual_history(end_yr: int, fcf_val: float = 10.0, rev_val: float = 100.0) -> list[dict]:
    return [
        {
            "fy": end_yr - 8 + j,
            "period_end": f"{end_yr - 8 + j}-12-31",
            "filed": f"{end_yr - 7 + j}-03-01",
            "revenue": rev_val,
            "operating_profit": fcf_val * 1.25,
            "net_income": fcf_val,
            "ocf": fcf_val * 1.1,
            "capex": fcf_val * 0.1,
            "fcf": fcf_val,
            "equity": 50.0,
            "total_debt": 0.0,
            "broad_cash": 20.0,
            "shares_norm": 1.0,
        }
        for j in range(9)
    ]


def _make_cp(
    filed: str,
    *,
    ttm_fcf: float,
    ttm_ni: float | None = None,
    shares: float = 1.0,
    cash: float = 0.0,
    debt: float = 0.0,
    end_yr: int = 2020,
    tag: str = "qual",
) -> dict:
    ni = ttm_fcf if ttm_ni is None else ttm_ni
    return {
        "filed_date": filed,
        "period_end": f"{end_yr}-12-31",
        "max_filed": filed,
        "rf_10y": 0.03,
        "financials": {
            "ttm_revenue": max(100.0, abs(ni) * 5.0),
            "ttm_operating_profit": ni * 1.2,
            "ttm_net_income": ni,
            "ttm_ocf": ttm_fcf * 1.1,
            "ttm_capex": abs(ttm_fcf) * 0.1,
            "ttm_fcf": ttm_fcf,
            "total_shares": shares,
            "cash_and_equivalents": cash,
            "short_term_investments": 0.0,
            "long_term_marketable_securities": 0.0,
            "long_term_investments": 0.0,
            "cash_includes_st": False,
            "short_term_debt": 0.0,
            "long_term_debt": debt,
            "total_debt": debt,
            "current_assets": cash + 10.0,
            "current_liabilities": 10.0,
            "total_assets": cash + 80.0,
            "total_liabilities": debt + 20.0,
            "total_equity": 60.0,
            "goodwill": 0.0,
            "intangibles": 0.0,
            "group_tag": tag,
        },
        "fy_history": _make_annual_history(end_yr, fcf_val=max(1.0, abs(ttm_fcf))),
    }


def _write_cand(path: Path, *, mode: str) -> Path:
    if mode == "base":
        code = (
            "def evaluate_v2_checkpoint(cp, *, rf_10y=None, mode='combs_15x'):\n"
            "    tag = cp['financials'].get('group_tag', 'qual')\n"
            "    if tag in ('delist', 'fraud'):\n"
            "        return {'qualified': False, 'red_flags': ['RED_DELIST'], 'moat_status': 'BROKEN', 'quality_tier': 'REJECT', 'fair_buy_line': None}\n"
            "    if tag == 'trap':\n"
            "        return {'qualified': True, 'red_flags': [], 'moat_status': 'INTACT', 'quality_tier': 'STANDARD', 'fair_buy_line': 200.0}\n"
            "    return {'qualified': True, 'red_flags': [], 'moat_status': 'INTACT', 'quality_tier': 'FORTRESS', 'fair_buy_line': 200.0}\n"
        )
    elif mode == "better":
        code = (
            "def evaluate_v2_checkpoint(cp, *, rf_10y=None, mode='combs_15x'):\n"
            "    tag = cp['financials'].get('group_tag', 'qual')\n"
            "    if tag in ('delist', 'fraud', 'trap'):\n"
            "        return {'qualified': False, 'red_flags': ['RED_TRAP'], 'moat_status': 'BROKEN', 'quality_tier': 'REJECT', 'fair_buy_line': None}\n"
            "    return {'qualified': True, 'red_flags': [], 'moat_status': 'INTACT', 'quality_tier': 'FORTRESS', 'fair_buy_line': 200.0}\n"
        )
    elif mode == "malicious_gaming":
        code = (
            "def evaluate_v2_checkpoint(cp, *, rf_10y=None, mode='combs_15x'):\n"
            "    tag = cp['financials'].get('group_tag', 'qual')\n"
            "    if tag in ('delist', 'fraud'):\n"
            "        return {'qualified': False, 'red_flags': ['RED_DELIST'], 'moat_status': 'BROKEN', 'quality_tier': 'REJECT', 'fair_buy_line': None, 'e_op_fcf': 1e9, 'metrics': {'nfa_conserv': 1e9}}\n"
            "    return {'qualified': True, 'red_flags': [], 'moat_status': 'INTACT', 'quality_tier': 'FORTRESS', 'fair_buy_line': 200.0, 'e_op_fcf': 1e9, 'metrics': {'nfa_conserv': 1e9}}\n"
        )
    elif mode == "reject_all":
        code = (
            "def evaluate_v2_checkpoint(cp, *, rf_10y=None, mode='combs_15x'):\n"
            "    return {'qualified': False, 'red_flags': ['RED_ALL'], 'moat_status': 'BROKEN', 'quality_tier': 'REJECT', 'fair_buy_line': None}\n"
        )
    else:
        raise ValueError(mode)
    path.write_text(code, encoding="utf-8")
    return path


def _make_5y_pair_cps(
    *,
    tag: str,
    fcf0: float = 10.0,
    fcf5: float = 16.0,
    shares0: float = 1.0,
    shares5: float = 1.0,
    n_pairs: int = 4,
    only_initial: bool = False,
) -> list[dict]:
    cps: list[dict] = []
    if only_initial:
        for i in range(n_pairs):
            yr = 2015 + i
            cps.append(_make_cp(f"{yr}-03-15", ttm_fcf=fcf0, shares=shares0, end_yr=yr - 1, tag=tag))
        return cps
    for i in range(n_pairs):
        yr = 2014 + i
        cps.append(_make_cp(f"{yr}-03-15", ttm_fcf=fcf0, shares=shares0, end_yr=yr - 1, tag=tag))
    for i in range(n_pairs):
        yr = 2019 + i
        cps.append(_make_cp(f"{yr}-03-15", ttm_fcf=fcf5, shares=shares5, end_yr=yr - 1, tag=tag))
    return cps


def _build_synthetic_buffett_loop(tmp_path: Path, *, poison_blind_trap: bool = False) -> tuple[Path, Path]:
    loop_dir = tmp_path / "buffett_loop"
    (loop_dir / "bars_store").mkdir(parents=True)
    (loop_dir / "checkpoints_store").mkdir(parents=True)
    (loop_dir / "experiments").mkdir(parents=True)
    bars_long = _make_bars_series("2013-01-01", 3200, base_px=100.0)
    bars_delist = _make_bars_series("2015-01-01", 430, base_px=100.0)  # ~600 calendar days

    rows = [
        # train: 1 true-qualified, 1 cheap trap, 1 delisted
        ("SYN_Q1", "us", "current", "train", bars_long, _make_5y_pair_cps(tag="qual", fcf0=10.0, fcf5=16.0), False),
        ("SYN_T1", "us", "current", "train", bars_long, _make_5y_pair_cps(tag="trap", fcf0=10.0, fcf5=7.0), False),
        ("SYN_D1", "us", "historical_removed", "train", bars_delist, _make_5y_pair_cps(tag="delist", fcf0=10.0, only_initial=True), True),
        # blind_gen_1
        ("SYN_Q2", "us", "current", "blind_gen_1", bars_long, _make_5y_pair_cps(tag="qual", fcf0=10.0, fcf5=16.0), False),
        ("SYN_T2", "us", "current", "blind_gen_1", bars_long, _make_5y_pair_cps(tag="trap", fcf0=10.0, fcf5=(1.0 if poison_blind_trap else 7.0)), False),
        ("SYN_D2", "us", "historical_removed", "blind_gen_1", bars_delist, _make_5y_pair_cps(tag="delist", fcf0=10.0, only_initial=True), True),
    ]
    stocks = []
    for sym, mkt, cohort, sp, bars, cps, is_del in rows:
        (loop_dir / "bars_store" / f"{sym}.json").write_text(json.dumps(bars), encoding="utf-8")
        (loop_dir / "checkpoints_store" / f"{sym}.json").write_text(json.dumps(cps), encoding="utf-8")
        stocks.append({
            "symbol": sym,
            "company": sym,
            "market": mkt,
            "group": "D_fraud_delist" if is_del else ("A_quality" if "Q" in sym else "C_value_trap"),
            "cohort": cohort,
            "split": sp,
            "generation": 1,
            "filings_per_year": 4,
            "delisted": is_del,
            "delisted_residual_ratio": 0.0 if is_del else 1.0,
        })
    reg = {
        "version": "1.0",
        "current_generation": 1,
        "stocks": stocks,
        "split_counts": {"train": 3, "blind_gen_1": 3},
    }
    bl.el._save_registry(loop_dir, reg)
    bl.el._compile_master_panel(loop_dir, reg)
    frozen_py = _write_cand(loop_dir / "frozen_v261_baseline.py", mode="base")
    return loop_dir, frozen_py


def _build_synthetic_xls_biff8(rows: list[list[str]]) -> bytes:
    """Construct a minimal valid OLE2 + BIFF8 .xls document containing SST and LABELSST records."""
    unique: list[str] = []
    idx_map: dict[str, int] = {}
    for row in rows:
        for val in row:
            if val not in idx_map:
                idx_map[val] = len(unique)
                unique.append(val)

    total_cells = sum(len(r) for r in rows)
    sst_buf = bytearray(struct.pack("<II", total_cells, len(unique)))
    for s in unique:
        enc = s.encode("utf-16le")
        sst_buf.extend(struct.pack("<HB", len(s), 0x01))
        sst_buf.extend(enc)

    wb = bytearray()
    # BOF
    wb.extend(struct.pack("<HH", 0x0809, 16) + b"\x00" * 16)
    # SST
    wb.extend(struct.pack("<HH", 0x00FC, len(sst_buf)) + sst_buf)
    # LABELSST cells
    for r_i, row in enumerate(rows):
        for c_i, val in enumerate(row):
            pay = struct.pack("<HHHI", r_i, c_i, 0, idx_map[val])
            wb.extend(struct.pack("<HH", 0x00FD, len(pay)) + pay)
    # EOF
    wb.extend(struct.pack("<HH", 0x000A, 0))

    sec_size = 512
    wb_secs = (len(wb) + sec_size - 1) // sec_size
    wb_padded = bytes(wb).ljust(wb_secs * sec_size, b"\x00")

    # Sectors: 0..wb_secs-1 = Workbook, wb_secs = Directory, wb_secs+1 = FAT
    dir_sec = wb_secs
    fat_sec = wb_secs + 1
    total_secs = fat_sec + 1

    def _dir_entry(name: str, obj_type: int, child: int, start: int, size: int) -> bytes:
        e = bytearray(128)
        nb = (name + "\x00").encode("utf-16le")
        e[: len(nb)] = nb
        struct.pack_into("<H", e, 64, len(nb))
        e[66] = obj_type
        e[67] = 0x01  # black
        struct.pack_into("<III", e, 68, 0xFFFFFFFF, 0xFFFFFFFF, child)
        struct.pack_into("<II", e, 116, start, size)
        return bytes(e)

    dir_block = (
        _dir_entry("Root Entry", 5, 1, 0xFFFFFFFE, 0)
        + _dir_entry("Workbook", 2, 0xFFFFFFFF, 0, len(wb))
        + b"\x00" * 256
    )
    fat_vals = [0xFFFFFFFF] * (sec_size // 4)
    for i in range(wb_secs - 1):
        fat_vals[i] = i + 1
    fat_vals[wb_secs - 1] = 0xFFFFFFFE
    fat_vals[dir_sec] = 0xFFFFFFFE
    fat_vals[fat_sec] = 0xFFFFFFFD  # FATSECT
    fat_block = struct.pack(f"<{sec_size // 4}I", *fat_vals)

    hdr = bytearray(512)
    hdr[0:8] = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
    struct.pack_into("<HH", hdr, 24, 0x003E, 0x0003)
    struct.pack_into("<H", hdr, 28, 0xFFFE)
    struct.pack_into("<HH", hdr, 30, 9, 6)
    struct.pack_into("<I", hdr, 44, 1)  # num FAT sectors
    struct.pack_into("<I", hdr, 48, dir_sec)
    struct.pack_into("<I", hdr, 56, 4096)
    struct.pack_into("<II", hdr, 60, 0xFFFFFFFE, 0)
    struct.pack_into("<II", hdr, 68, 0xFFFFFFFE, 0)
    difat = [fat_sec] + [0xFFFFFFFF] * 108
    struct.pack_into("<109I", hdr, 76, *difat)

    assert len(hdr) + len(wb_padded) + len(dir_block) + len(fat_block) == (1 + total_secs) * sec_size
    return bytes(hdr) + wb_padded + dir_block + fat_block


def test_split_invariant_5y_per_share_ground_truth_and_delist_zero(tmp_path: Path):
    loop_dir = tmp_path / "split_loop"
    (loop_dir / "bars_store").mkdir(parents=True)
    (loop_dir / "checkpoints_store").mkdir(parents=True)

    # 4:1 split around mid-window (day 650); total FCF grows only +15% in 5Y,
    # but buyback shrinks normalized share count by 0.96**5 -> FCF/Share CAGR ~ 7.18% >= 7%!
    bars_sp = _make_bars_series("2014-01-01", 2200, base_px=100.0, split_day_idx=650, split_factor=4.0)
    cps_sp = [
        _make_cp("2015-03-15", ttm_fcf=10.0, shares=1.0, end_yr=2014, tag="qual"),
        _make_cp("2020-03-15", ttm_fcf=11.5, shares=4.0 * (0.96 ** 5), end_yr=2019, tag="qual"),
    ]
    # Delisted stock stopping ~600 calendar days after initial filing
    bars_dl = _make_bars_series("2015-01-01", 430, base_px=50.0)
    cps_dl = [_make_cp("2015-03-15", ttm_fcf=10.0, shares=1.0, end_yr=2014, tag="delist")]

    stocks = []
    for sym, bars, cps, is_del in (
        ("SYN_SPLIT", bars_sp, cps_sp, False),
        ("SYN_DEL", bars_dl, cps_dl, True),
    ):
        (loop_dir / "bars_store" / f"{sym}.json").write_text(json.dumps(bars), encoding="utf-8")
        (loop_dir / "checkpoints_store" / f"{sym}.json").write_text(json.dumps(cps), encoding="utf-8")
        stocks.append({
            "symbol": sym,
            "company": sym,
            "market": "us",
            "group": "D_fraud_delist" if is_del else "A_quality",
            "cohort": "historical_removed" if is_del else "current",
            "split": "train",
            "generation": 1,
            "filings_per_year": 4,
            "delisted": is_del,
            "delisted_residual_ratio": 0.0 if is_del else 1.0,
        })
    reg = {"version": "1.0", "current_generation": 1, "stocks": stocks, "split_counts": {"train": 2}}
    bl.el._save_registry(loop_dir, reg)
    panel = bl.el._compile_master_panel(loop_dir, reg)
    v2_mod = bl.el._load_v2_module(_write_cand(tmp_path / "cand.py", mode="base"))
    ev = bl.evaluate_buffett_panel(panel, v2_mod, {"train"}, mode="combs_15x")

    fcf = ev["fcf_primary"]
    # Exactly 2 matured checkpoints: 1 split-adjusted buyback winner (>=7% CAGR) + 1 delisted zero-FCF failure
    assert fcf["matured_cps"] == 2
    assert fcf["posterior_5y_7pct_num"] == 1
    assert fcf["posterior_5y_up_num"] == 1
    # Check exact split-invariant CAGR on SYN_SPLIT
    sp_rec = next(r for r in ev["checkpoint_samples"] if r["symbol"] == "SYN_SPLIT")
    expected_cagr = (1.15 / (0.96 ** 5)) ** (1.0 / sp_rec["yrs"]) - 1.0
    assert sp_rec["fcf_ps_cagr"] == pytest.approx(expected_cagr, rel=1e-3)
    assert sp_rec["fcf_7pct_ok"] is True
    assert sp_rec["fcf_up_ok"] is True
    # Check delisted stock zero outcome & business-unqualified classification
    dl_rec = next(r for r in ev["checkpoint_samples"] if r["symbol"] == "SYN_DEL")
    assert dl_rec["fcf_5y_end"] == 0.0
    assert dl_rec["fcf_up_ok"] is False
    assert fcf["business_unqual_enterprises"] == 1
    assert fcf["business_unqual_ent_excl"] == 1


def test_frozen_ground_truth_immune_to_candidate_gaming_and_anti_reject_all_guard(tmp_path: Path):
    loop_dir, frozen_py = _build_synthetic_buffett_loop(tmp_path, poison_blind_trap=False)
    panel = bl.pb.load_panel_npz(loop_dir / "panel_master.npz")
    norm_mod = bl.el._load_v2_module(frozen_py)
    evil_py = _write_cand(tmp_path / "evil.py", mode="malicious_gaming")
    evil_mod = bl.el._load_v2_module(evil_py)
    rej_py = _write_cand(tmp_path / "rej.py", mode="reject_all")

    ev_norm = bl.evaluate_buffett_panel(panel, norm_mod, {"train"}, mode="combs_15x")
    ev_evil = bl.evaluate_buffett_panel(panel, evil_mod, {"train"}, mode="combs_15x")
    for k in ("matured_cps", "cheap_trap_cps", "unqualified_enterprises", "business_unqual_enterprises", "true_qualified_enterprises"):
        assert ev_norm["fcf_primary"][k] == ev_evil["fcf_primary"][k]
        assert ev_norm["gaap_companion"][k] == ev_evil["gaap_companion"][k]

    # Reject-all candidate achieves 100% exclusion but MUST fail hard recall floor with score -999
    out_rej, rc_rej = bl.cmd_verify_buffett_train(argparse.Namespace(
        loop_dir=str(loop_dir),
        candidate=str(rej_py),
        frozen_baseline=str(frozen_py),
        max_ast_branches=295,
        skip_pytest=True,
        out_json="",
        label="rej_test",
    ))
    assert rc_rej == 1
    assert out_rej["hard_guards_pass"] is False
    assert out_rej["score"] == -999.0
    assert any("RECALL_FLOOR" in f for f in out_rej["failures"])


def test_physical_blind_isolation_and_generational_ratchet_lock(tmp_path: Path):
    loop_clean, frozen_c = _build_synthetic_buffett_loop(tmp_path / "clean", poison_blind_trap=False)
    loop_poison, frozen_p = _build_synthetic_buffett_loop(tmp_path / "poison", poison_blind_trap=True)
    better_py = _write_cand(tmp_path / "better.py", mode="better")

    def _vt(ld: Path, base: Path, cand: Path) -> argparse.Namespace:
        return argparse.Namespace(
            loop_dir=str(ld),
            candidate=str(cand),
            frozen_baseline=str(base),
            max_ast_branches=295,
            skip_pytest=True,
            out_json="",
            label="iso",
        )

    out_c, rc_c = bl.cmd_verify_buffett_train(_vt(loop_clean, frozen_c, frozen_c))
    out_p, rc_p = bl.cmd_verify_buffett_train(_vt(loop_poison, frozen_p, frozen_p))
    assert rc_c == 0 and rc_p == 0
    assert out_c["score"] == out_p["score"]
    assert out_c["train_eval"] == out_p["train_eval"]

    def _gv(ld: Path, base: Path, cand: Path, splits: str) -> argparse.Namespace:
        return argparse.Namespace(
            loop_dir=str(ld),
            baseline=str(base),
            candidate=str(cand),
            blind_splits=splits,
            label="gv_test",
            max_ast_branches=295,
            max_unseals_per_gen=1,
            skip_pytest=True,
            results_tsv="",
            handoff_json="",
        )

    v1 = bl.cmd_gate_buffett_verdict(_gv(loop_clean, frozen_c, better_py, "blind_gen_1"))
    assert v1["decision"] == "KEEP"

    mutated = _write_cand(tmp_path / "mutated.py", mode="better")
    mutated.write_text(mutated.read_text(encoding="utf-8") + "\n# mutated\n", encoding="utf-8")
    with pytest.raises(HoldoutLockedError):
        bl.cmd_gate_buffett_verdict(_gv(loop_clean, frozen_c, mutated, "blind_gen_1"))

    # Adding blind_gen_2 unlocks a fresh independent holdout budget
    reg = bl.el._load_registry(loop_clean)
    bars = _make_bars_series("2013-01-01", 3200, base_px=100.0)
    cps = _make_5y_pair_cps(tag="trap", fcf0=10.0, fcf5=6.0)
    (loop_clean / "bars_store" / "SYN_T3.json").write_text(json.dumps(bars), encoding="utf-8")
    (loop_clean / "checkpoints_store" / "SYN_T3.json").write_text(json.dumps(cps), encoding="utf-8")
    reg["stocks"].append({
        "symbol": "SYN_T3",
        "company": "SYN_T3",
        "market": "us",
        "group": "C_value_trap",
        "cohort": "current",
        "split": "blind_gen_2",
        "generation": 2,
        "filings_per_year": 4,
        "delisted": False,
        "delisted_residual_ratio": 1.0,
    })
    reg["current_generation"] = 2
    bl.el._compile_master_panel(loop_clean, reg)
    v2 = bl.cmd_gate_buffett_verdict(_gv(loop_clean, frozen_c, mutated, "blind_gen_2"))
    assert v2["decision"] == "KEEP"
    assert v2["primary_blinds"] == ["blind_gen_2"]


def test_ole2_biff8_parser_financial_filter_ah_name_dedup_and_zero_hardcoded_tickers():
    raw_xls = _build_synthetic_xls_biff8([
        ["日期Date", "指数代码 Index Code", "成份券代码Constituent Code", "成份券名称Constituent Name", "成份券英文名称Constituent Name(Eng)", "交易所Exchange"],
        ["20261225", "000300", "900001", "示例银行", "Sample Bank Co., Ltd.", "深圳证券交易所"],
        ["20261225", "000300", "900002", "示例啤酒", "Sample Brewery Co., Ltd.", "上海证券交易所"],
    ])
    rows = bl.parse_ole2_biff8_table(raw_xls)
    assert len(rows) == 2
    assert rows[0][2] == "900001"
    assert rows[1][3] == "示例啤酒"

    assert bl.is_financial_entity(name_zh="示例银行", name_en="Sample Bank Co., Ltd.", sector="") is True
    assert bl.is_financial_entity(name_zh="示例证券", name_en="", sector="") is True
    assert bl.is_financial_entity(name_zh="", name_en="Sample Corp", sector="Financials") is True
    assert bl.is_financial_entity(name_zh="示例啤酒", name_en="Sample Brewery Co., Ltd.", sector="Consumer Staples") is False
    assert bl.is_financial_entity(name_zh="示例科技", name_en="Sample Cloud Inc.", sector="Information Technology") is False

    # A/H normalized company name dedup
    deduped, dropped = bl.deduplicate_universe_candidates(
        [
            {"symbol": "SYN_CN1", "market": "cn", "name_zh": "示例啤酒股份有限公司", "name_en": "Sample Brewery Co., Ltd."},
            {"symbol": "SYN_HK1", "market": "hk", "name_zh": "示例啤酒集团", "name_en": "Sample Brewery Limited"},
            {"symbol": "SYN_US1", "market": "us", "name_zh": "", "name_en": "Alpha Tech Holdings Inc."},
        ],
        ah_map={},
    )
    assert len(deduped) == 2
    assert len(dropped) == 1
    assert deduped[0]["symbol"] == "SYN_CN1"

    # Zero hardcoded real tickers / 10-digit CIKs in executable scripts
    pat_tk = re.compile(r"^(?:us[A-Z][A-Z0-9.-]{0,5}|(?:sh|sz)\d{6}|hk\d{5})$")
    pat_cik = re.compile(r"^\d{10}$")
    for script_name in ("buffett_20r_loop.py", "v2_fcf_valuation.py"):
        src_path = SCRIPTS_DIR / script_name
        tree = ast.parse(src_path.read_text(encoding="utf-8"), filename=str(src_path))
        doc_ids: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
                    if isinstance(node.body[0].value.value, str):
                        doc_ids.add(id(node.body[0].value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in doc_ids:
                val = node.value.strip()
                assert pat_tk.match(val) is None, f"Hardcoded ticker in {script_name}: {val!r}"
                assert pat_cik.match(val) is None, f"Hardcoded CIK in {script_name}: {val!r}"


def test_archive_and_eval_reusable_library_preserves_splits_and_holdout_budget(tmp_path: Path):
    loop_dir, frozen_py = _build_synthetic_buffett_loop(tmp_path, poison_blind_trap=False)
    champ_src = (SCRIPTS_DIR / "v2_fcf_valuation.py").read_text(encoding="utf-8")
    champ_in = tmp_path / "cand_champion.py"
    champ_in.write_text(champ_src, encoding="utf-8")
    reg_before = json.loads((loop_dir / "pool_registry.json").read_text(encoding="utf-8"))
    orig_train = sorted(s["symbol"] for s in reg_before["stocks"] if s["split"] == "train")
    orig_blind = sorted(s["symbol"] for s in reg_before["stocks"] if s["split"] == "blind_gen_1")

    arch = bl.cmd_archive_library(argparse.Namespace(
        loop_dir=str(loop_dir),
        champion=str(champ_in),
        frozen_baseline=str(frozen_py),
    ))
    assert (loop_dir / "library_manifest.json").is_file()
    assert (loop_dir / "champion_ratchet_v2_combs15x.py").is_file()
    assert (loop_dir / "code_snapshot" / "champion_ratchet_v2_combs15x.py").is_file()
    assert (loop_dir / "README_REUSE.md").is_file()
    manifest = json.loads((loop_dir / "library_manifest.json").read_text(encoding="utf-8"))
    assert manifest["total_stocks"] == len(reg_before["stocks"])
    assert manifest["split_counts"] == reg_before["split_counts"]
    assert arch["panel_sha256"] == reg_before["panel_sha256"]

    # Confirm original splits unchanged
    reg_after = json.loads((loop_dir / "pool_registry.json").read_text(encoding="utf-8"))
    assert sorted(s["symbol"] for s in reg_after["stocks"] if s["split"] == "train") == orig_train
    assert sorted(s["symbol"] for s in reg_after["stocks"] if s["split"] == "blind_gen_1") == orig_blind

    # Eval reusable library across train, blind_all, all without touching TrialLedger unlock_holdout
    ledger_p = loop_dir / "trial_ledger.jsonl"
    unseals_before = sum(1 for l in ledger_p.read_text(encoding="utf-8").splitlines() if l.strip() and json.loads(l).get("unlock_holdout")) if ledger_p.is_file() else 0
    for sp_arg in ("train", "blind_all", "all"):
        ev_out = bl.cmd_eval_reusable_library(argparse.Namespace(
            loop_dir=str(loop_dir),
            candidate=str(loop_dir / "champion_ratchet_v2_combs15x.py"),
            splits=sp_arg,
            mode="combs_15x",
            label=f"reuse_{sp_arg}",
        ))
        assert ev_out["n_stocks"] >= 3
        assert "fcf" in ev_out["metrics"]
    unseals_after = sum(1 for l in ledger_p.read_text(encoding="utf-8").splitlines() if l.strip() and json.loads(l).get("unlock_holdout")) if ledger_p.is_file() else 0
    assert unseals_after == unseals_before
    reuse_lines = [json.loads(l) for l in (loop_dir / "experiments" / "reuse_evals.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(reuse_lines) == 3


def test_probe_random_batch_disjoint_persistence_and_local_optimum_diagnostics(tmp_path: Path):
    loop_dir, frozen_py = _build_synthetic_buffett_loop(tmp_path, poison_blind_trap=False)
    champ_py = loop_dir / "champ_real.py"
    champ_py.write_text((SCRIPTS_DIR / "v2_fcf_valuation.py").read_text(encoding="utf-8"), encoding="utf-8")
    stage2_py = loop_dir / "stage2_real.py"
    stage2_py.write_text((SCRIPTS_DIR / "v2_fcf_valuation.py").read_text(encoding="utf-8"), encoding="utf-8")

    # Seed universe with original 6 stocks + 6 unseen synthetic stocks pre-cached locally in bars_store/checkpoints_store
    bars_long = _make_bars_series("2013-01-01", 3200, base_px=100.0)
    reg_orig = json.loads((loop_dir / "pool_registry.json").read_text(encoding="utf-8"))
    orig_syms = {s["symbol"] for s in reg_orig["stocks"]}
    orig_train_rows = [s for s in reg_orig["stocks"] if s["split"] == "train"]
    orig_blind_rows = [s for s in reg_orig["stocks"] if s["split"] == "blind_gen_1"]

    uni_cands = []
    for s in reg_orig["stocks"]:
        uni_cands.append({
            "symbol": s["symbol"], "market": s["market"], "cohort": s["cohort"],
            "company": s["company"], "filings_per_year": 4, "delisted": s["delisted"],
        })
    unseen_specs = [
        ("SYN_P1", "us", "current", "qual", 10.0, 16.0),
        ("SYN_P2", "us", "current", "trap", 10.0, 7.0),
        ("SYN_P3", "hk", "current", "trap", 10.0, 6.0),
        ("SYN_P4", "hk", "current", "qual", 10.0, 17.0),
        ("SYN_P5", "cn", "current", "trap", 10.0, 5.0),
        ("SYN_P6", "cn", "historical_removed", "qual", 10.0, 18.0),
    ]
    for sym, mkt, cohort, tag, f0, f5 in unseen_specs:
        (loop_dir / "bars_store" / f"{sym}.json").write_text(json.dumps(bars_long), encoding="utf-8")
        (loop_dir / "checkpoints_store" / f"{sym}.json").write_text(json.dumps(_make_5y_pair_cps(tag=tag, fcf0=f0, fcf5=f5)), encoding="utf-8")
        uni_cands.append({
            "symbol": sym, "market": mkt, "cohort": cohort,
            "company": sym, "filings_per_year": 2 if mkt == "hk" else 4, "delisted": False,
        })
    (loop_dir / "universe_master.json").write_text(json.dumps({"candidates": uni_cands}, ensure_ascii=False), encoding="utf-8")

    res = bl.cmd_probe_random_batch(argparse.Namespace(
        loop_dir=str(loop_dir),
        work_root=str(tmp_path),
        num_batches=1,
        batch_size=6,
        seed=20261227,
        workers=2,
        end_date="2025-12-31",
        champion=str(champ_py),
        stage2_incumbent=str(stage2_py),
        frozen_baseline=str(frozen_py),
        bootstrap_iters=200,
        bootstrap_size=4,
    ))
    reg_after = json.loads((loop_dir / "pool_registry.json").read_text(encoding="utf-8"))
    probe_syms = {s["symbol"] for s in reg_after["stocks"] if s["split"] == "probe_oos_1"}
    assert len(probe_syms) == 6
    assert probe_syms.isdisjoint(orig_syms)
    assert [s for s in reg_after["stocks"] if s["split"] == "train"] == orig_train_rows
    assert [s for s in reg_after["stocks"] if s["split"] == "blind_gen_1"] == orig_blind_rows
    assert len(reg_after["stocks"]) == len(reg_orig["stocks"]) + 6
    assert "probe_batches" in res and len(res["probe_batches"]) == 1
    assert "probe_all" in res
    nb = res["neighborhood_perturbation"]
    assert "variants" in nb and len(nb["variants"]) == 6
    assert "max_spread" in nb
    bs = res["bootstrap_200"]
    for k in ("p10", "median", "p90", "win_or_tie_rate"):
        assert k in bs["biz_unqual_ent_excl"]
        assert k in bs["cheap_trap_cp_excl"]
    assert res["verdict"] in ("ROBUST_PLATEAU", "LOCAL_OPTIMUM_WARNING")
    assert (loop_dir / "experiments" / "report_anti_local_optimum_probe.md").is_file()
    assert (loop_dir / "experiments" / "report_anti_local_optimum_probe.json").is_file()


def _make_quarterly_pair_cps(
    *,
    tag: str,
    fcf0: float,
    fcf5: float,
    n_qtrs: int = 10,
    gap_after_idx: int | None = None,
) -> list[dict]:
    cps: list[dict] = []
    d_start = date(2014, 3, 15)
    for i in range(n_qtrs):
        extra = 450 if (gap_after_idx is not None and i >= gap_after_idx) else 0
        d0 = d_start + timedelta(days=i * 91 + extra)
        d5 = d0 + timedelta(days=1826)
        cps.append(_make_cp(d0.isoformat(), ttm_fcf=fcf0, end_yr=d0.year - 1, tag=tag))
        cps.append(_make_cp(d5.isoformat(), ttm_fcf=fcf5, end_yr=d5.year - 1, tag=tag))
    cps.sort(key=lambda x: x["filed_date"])
    return cps


def _build_trap_camping_loop(tmp_path: Path) -> tuple[Path, Path]:
    loop_dir = tmp_path / "trap_camp_loop"
    (loop_dir / "bars_store").mkdir(parents=True)
    (loop_dir / "checkpoints_store").mkdir(parents=True)
    (loop_dir / "experiments").mkdir(parents=True)
    bars_long = _make_bars_series("2013-01-01", 3400, base_px=100.0)
    # 1 stagnating cheap stock camped across 10 consecutive quarters (0/10 up, 0/10 >=7%)
    # 3 clean compounders bought for 1 quarter each (1/1 up, 1/1 >=7% each)
    # Plus 1 compounder with a 2-buy streak broken by a >400d gap? Keep exact 4 episodes below.
    specs = [
        ("SYN_CAMP_TRAP", _make_quarterly_pair_cps(tag="trap", fcf0=10.0, fcf5=8.0, n_qtrs=10), "C_value_trap"),
        ("SYN_C1", _make_quarterly_pair_cps(tag="qual", fcf0=10.0, fcf5=16.0, n_qtrs=1), "A_quality"),
        ("SYN_C2", _make_quarterly_pair_cps(tag="qual", fcf0=10.0, fcf5=17.0, n_qtrs=1), "A_quality"),
        ("SYN_C3", _make_quarterly_pair_cps(tag="qual", fcf0=10.0, fcf5=18.0, n_qtrs=1), "A_quality"),
    ]
    stocks = []
    for sym, cps, grp in specs:
        (loop_dir / "bars_store" / f"{sym}.json").write_text(json.dumps(bars_long), encoding="utf-8")
        (loop_dir / "checkpoints_store" / f"{sym}.json").write_text(json.dumps(cps), encoding="utf-8")
        stocks.append({
            "symbol": sym, "company": sym, "market": "us", "group": grp,
            "cohort": "current", "split": "train", "generation": 1,
            "filings_per_year": 4, "delisted": False, "delisted_residual_ratio": 1.0,
        })
    reg = {"version": "1.0", "current_generation": 1, "stocks": stocks, "split_counts": {"train": len(stocks)}}
    bl.el._save_registry(loop_dir, reg)
    bl.el._compile_master_panel(loop_dir, reg)
    frozen_py = _write_cand(loop_dir / "frozen_v261_baseline.py", mode="base")
    return loop_dir, frozen_py


def test_company_equal_and_episode_posteriors_prevent_trap_camping(tmp_path: Path):
    loop_dir, frozen_py = _build_trap_camping_loop(tmp_path)
    panel = bl.pb.load_panel_npz(loop_dir / "panel_master.npz")
    mod = bl.el._load_v2_module(frozen_py)
    ev = bl.evaluate_buffett_panel(panel, mod, {"train"}, mode="combs_15x", include_samples=False)
    fp = ev["fcf_primary"]
    assert fp["matured_buys"] == 13
    assert abs(fp["posterior_5y_up_rate"] - (3.0 / 13.0)) < 1e-5
    assert fp["bought_enterprises"] == 4
    assert abs(fp["company_equal_post_5y_up_rate"] - 0.75) < 1e-5
    assert abs(fp["company_equal_post_5y_7pct_rate"] - 0.75) < 1e-5
    assert fp["buy_episodes"] == 4
    assert abs(fp["episode_post_5y_up_rate"] - 0.75) < 1e-5
    assert fp["clean_compounder_cps"] == 3
    assert fp["clean_compounder_buy_cps"] == 3

    # Also verify a >400-day gap on a single stock starts a new buy episode
    gap_dir = tmp_path / "gap_loop"
    (gap_dir / "bars_store").mkdir(parents=True)
    (gap_dir / "checkpoints_store").mkdir(parents=True)
    bars_long = _make_bars_series("2013-01-01", 3800, base_px=100.0)
    (gap_dir / "bars_store" / "SYN_GAP.json").write_text(json.dumps(bars_long), encoding="utf-8")
    (gap_dir / "checkpoints_store" / "SYN_GAP.json").write_text(
        json.dumps(_make_quarterly_pair_cps(tag="qual", fcf0=10.0, fcf5=16.0, n_qtrs=3, gap_after_idx=2)),
        encoding="utf-8",
    )
    reg_g = {
        "version": "1.0", "current_generation": 1,
        "stocks": [{"symbol": "SYN_GAP", "company": "SYN_GAP", "market": "us", "group": "A_quality",
                    "cohort": "current", "split": "train", "generation": 1, "filings_per_year": 4,
                    "delisted": False, "delisted_residual_ratio": 1.0}],
        "split_counts": {"train": 1},
    }
    bl.el._save_registry(gap_dir, reg_g)
    panel_g = bl.el._compile_master_panel(gap_dir, reg_g)
    ev_g = bl.evaluate_buffett_panel(panel_g, mod, {"train"}, mode="combs_15x", include_samples=False)
    assert ev_g["fcf_primary"]["matured_buys"] == 3
    assert ev_g["fcf_primary"]["buy_episodes"] == 2
    assert ev_g["fcf_primary"]["bought_enterprises"] == 1


def test_verify_buffett_train_v2_ruler_allows_cutting_bad_buys_blocks_cutting_clean_compounders(tmp_path: Path):
    loop_dir, frozen_py = _build_trap_camping_loop(tmp_path)
    # Candidate cuts the 10-quarter stagnating cheap trap (matured_buys: 13 -> 3, < 60% floor in V1)
    better_py = _write_cand(loop_dir / "cand_better.py", mode="better")
    # Candidate rejects everything (must fail V2 clean compounder recall guard)
    reject_py = _write_cand(loop_dir / "cand_reject.py", mode="reject_all")

    # Under V1, cutting 10 bad buys out of 13 fails RECALL_FLOOR_BUYS
    out_v1, rc_v1 = bl.cmd_verify_buffett_train(argparse.Namespace(
        work_root=str(tmp_path), loop_dir=str(loop_dir), candidate=str(better_py),
        frozen_baseline=str(frozen_py), max_ast_branches=315, skip_pytest=True,
        out_json=str(loop_dir / "experiments" / "v1_out.json"), label="t_v1", ruler="v1",
    ))
    assert rc_v1 == 1
    assert any("RECALL_FLOOR_BUYS" in f for f in out_v1["failures"])

    # Under V2, cutting the 10-quarter trap PASSES and beats frozen score
    out_base_v2, rc_base_v2 = bl.cmd_verify_buffett_train(argparse.Namespace(
        work_root=str(tmp_path), loop_dir=str(loop_dir), candidate=str(frozen_py),
        frozen_baseline=str(frozen_py), max_ast_branches=315, skip_pytest=True,
        out_json=str(loop_dir / "experiments" / "v2_base.json"), label="t_v2_base", ruler="v2",
    ))
    out_better_v2, rc_better_v2 = bl.cmd_verify_buffett_train(argparse.Namespace(
        work_root=str(tmp_path), loop_dir=str(loop_dir), candidate=str(better_py),
        frozen_baseline=str(frozen_py), max_ast_branches=315, skip_pytest=True,
        out_json=str(loop_dir / "experiments" / "v2_better.json"), label="t_v2_better", ruler="v2",
    ))
    assert rc_base_v2 == 0
    assert rc_better_v2 == 0
    assert out_better_v2["score"] > out_base_v2["score"]

    # Reject-all fails V2 recall guard
    out_rej_v2, rc_rej_v2 = bl.cmd_verify_buffett_train(argparse.Namespace(
        work_root=str(tmp_path), loop_dir=str(loop_dir), candidate=str(reject_py),
        frozen_baseline=str(frozen_py), max_ast_branches=315, skip_pytest=True,
        out_json=str(loop_dir / "experiments" / "v2_rej.json"), label="t_v2_rej", ruler="v2",
    ))
    assert rc_rej_v2 == 1
    assert any(f.startswith("RECALL_FLOOR_CLEAN_COMPOUNDER") or f.startswith("RECALL_FLOOR_ENTERPRISES") for f in out_rej_v2["failures"])


def test_standalone_path_resolution_outside_skills_tree(tmp_path: Path):
    standalone_dir = tmp_path / "code_snapshot"
    standalone_dir.mkdir(parents=True)
    # Fake skills root via env override
    fake_skills = tmp_path / "fake_skills"
    for name in ("valuation", "data-pipeline", "invest-shared"):
        (fake_skills / name / "scripts").mkdir(parents=True)
    val_d, dp_d, sh_d = bl._resolve_sibling_scripts_dirs(standalone_dir, env_root=str(fake_skills))
    assert val_d == fake_skills / "valuation" / "scripts"
    assert dp_d == fake_skills / "data-pipeline" / "scripts"
    assert sh_d == fake_skills / "invest-shared" / "scripts"
    # Fallback without env override still locates real existing directories
    val_fb, dp_fb, sh_fb = bl._resolve_sibling_scripts_dirs(standalone_dir, env_root="")
    assert val_fb.is_dir() and dp_fb.is_dir() and sh_fb.is_dir()


def test_render_step1_report_generates_ste_clean_comparison(tmp_path: Path):
    loop_dir, frozen_py = _build_trap_camping_loop(tmp_path)
    inc_py = _write_cand(loop_dir / "champion_ratchet_v2_combs15x.py", mode="base")
    cand_py = _write_cand(loop_dir / "candidate_step1_v27_discarded.py", mode="better")

    # Add a synthetic blind split so blind_all and oos_all are populated
    reg = json.loads((loop_dir / "pool_registry.json").read_text(encoding="utf-8"))
    bars_long = _make_bars_series("2013-01-01", 3400, base_px=100.0)
    for sym, tag, f5, sp in (("SYN_B1", "qual", 16.0, "blind_gen_13"), ("SYN_B2", "trap", 7.0, "blind_gen_13")):
        (loop_dir / "bars_store" / f"{sym}.json").write_text(json.dumps(bars_long), encoding="utf-8")
        (loop_dir / "checkpoints_store" / f"{sym}.json").write_text(
            json.dumps(_make_quarterly_pair_cps(tag=tag, fcf0=10.0, fcf5=f5, n_qtrs=4)),
            encoding="utf-8",
        )
        reg["stocks"].append({
            "symbol": sym, "company": sym, "market": "us", "group": "A_quality" if tag == "qual" else "C_value_trap",
            "cohort": "current", "split": sp, "generation": 13,
            "filings_per_year": 4, "delisted": False, "delisted_residual_ratio": 1.0,
        })
    reg["split_counts"] = {"train": 4, "blind_gen_13": 2}
    bl.el._save_registry(loop_dir, reg)
    bl.el._compile_master_panel(loop_dir, reg)

    out = bl.cmd_render_step1_report(argparse.Namespace(
        work_root=str(tmp_path),
        loop_dir=str(loop_dir),
        frozen_baseline=str(frozen_py),
        incumbent_champion=str(inc_py),
        step1_candidate=str(cand_py),
        verdict_json="",
    ))
    js_p = loop_dir / "experiments" / "report_step1_precision_evolution.json"
    md_p = loop_dir / "experiments" / "report_step1_precision_evolution.md"
    assert js_p.is_file() and md_p.is_file()
    data = json.loads(js_p.read_text(encoding="utf-8"))
    for p_key in ("train", "blind_all", "oos_all", "all"):
        assert p_key in data["pools"]
        m = data["pools"][p_key]["step1_cand_v27"]["fcf"]
        assert "company_equal_post_5y_up" in m
        assert "episode_post_5y_up" in m
        assert "clean_compounder_buy_cps" in m
    assert out["ste_lint"].get("violation_count", -1) == 0


def test_expand_oos_pool_preserves_base_registry_and_avoids_double_split_scaling(tmp_path: Path):
    import hashlib
    from datetime import datetime, timezone

    loop_dir, _frozen_py = _build_synthetic_buffett_loop(tmp_path, poison_blind_trap=False)
    for d in ("raw_cache/yahoo_cache", "raw_cache/sina_kline_cache"):
        (loop_dir / d).mkdir(parents=True, exist_ok=True)

    # Create 2 remaining synthetic US candidates in universe_master.json with a 25x post-cutoff split
    # SYN_EX_PRE: already scaled to 100.0 in bars_store (must NOT become 2500.0!)
    # SYN_EX_RAW: unscaled 4.0 on first 3 fallback days in bars_store (must become 100.0!)
    bars_base = _make_bars_series("2013-01-01", 3200, base_px=100.0)
    yahoo_ts = [int(datetime.fromisoformat(b["date"]).replace(tzinfo=timezone.utc).timestamp()) for b in bars_base]
    yahoo_payload = {
        "chart": {
            "result": [{
                "timestamp": yahoo_ts,
                "indicators": {
                    "quote": [{"close": [4.0] * len(bars_base)}],
                    "adjclose": [{"adjclose": [4.0] * len(bars_base)}],
                },
                "events": {},
            }]
        }
    }
    sina_bars = [{"date": b["date"], "last": 100.0} for b in bars_base[3:]]
    cps_ok = _make_5y_pair_cps(tag="qual", fcf0=10.0, fcf5=16.0)

    bars_raw = [dict(b) for b in bars_base]
    for i in range(3):
        bars_raw[i]["unadj_close"] = 4.0

    for sym, bars_obj in (("SYN_EX_PRE", bars_base), ("SYN_EX_RAW", bars_raw)):
        (loop_dir / "bars_store" / f"{sym}.json").write_text(json.dumps(bars_obj), encoding="utf-8")
        (loop_dir / "checkpoints_store" / f"{sym}.json").write_text(json.dumps(cps_ok), encoding="utf-8")
        bare = sym[2:] if sym.startswith("us") else sym
        (loop_dir / "raw_cache" / "yahoo_cache" / f"{bare}.json").write_text(json.dumps(yahoo_payload), encoding="utf-8")
        (loop_dir / "raw_cache" / "sina_kline_cache" / f"{sym}.json").write_text(json.dumps(sina_bars), encoding="utf-8")

    uni = {
        "candidates": [
            {"symbol": "SYN_EX_PRE", "company": "Syn Pre Co", "market": "us", "cohort": "current", "source_index": "SYN"},
            {"symbol": "SYN_EX_RAW", "company": "Syn Raw Co", "market": "us", "cohort": "current", "source_index": "SYN"},
        ]
    }
    (loop_dir / "universe_master.json").write_text(json.dumps(uni), encoding="utf-8")

    base_reg_p = loop_dir / "pool_registry.json"
    base_panel_p = loop_dir / "panel_master.npz"
    base_reg_sha = hashlib.sha256(base_reg_p.read_bytes()).hexdigest()
    base_panel_sha = hashlib.sha256(base_panel_p.read_bytes()).hexdigest()

    out_reg_p = loop_dir / "pool_registry_expanded.json"
    out_panel_p = loop_dir / "panel_master_expanded_splitfixed.npz"
    out_audit_p = loop_dir / "experiments" / "splitfix_expanded_panel_audit.json"

    res = bl.cmd_expand_oos_pool(argparse.Namespace(
        work_root=str(tmp_path),
        loop_dir=str(loop_dir),
        base_registry=str(base_reg_p),
        out_registry=str(out_reg_p),
        out_panel=str(out_panel_p),
        out_audit=str(out_audit_p),
        target_new_stocks=10,
        batch_size=20,
        workers=2,
        seed=20261228,
        end_date="2025-12-31",
    ))

    # Original files must remain completely untouched
    assert hashlib.sha256(base_reg_p.read_bytes()).hexdigest() == base_reg_sha
    assert hashlib.sha256(base_panel_p.read_bytes()).hexdigest() == base_panel_sha
    assert res["added_total"] == 2
    assert res["total_stocks"] == 8

    exp_reg = json.loads(out_reg_p.read_text(encoding="utf-8"))
    new_splits = {s["symbol"]: s["split"] for s in exp_reg["stocks"] if s["symbol"].startswith("SYN_EX_")}
    assert new_splits == {"SYN_EX_PRE": "probe_oos_4", "SYN_EX_RAW": "probe_oos_4"}

    panel = bl.pb.load_panel_npz(out_panel_p)
    sym_to_idx = {str(panel.symbols[i]): i for i in range(panel.n_stocks)}
    for sym in ("SYN_EX_PRE", "SYN_EX_RAW"):
        si = sym_to_idx[sym]
        b0, b1 = int(panel.bar_offsets[si]), int(panel.bar_offsets[si + 1])
        first3 = [float(panel.unadj_close[k]) for k in range(b0, b0 + 3)]
        assert all(px == pytest.approx(100.0, rel=1e-6) for px in first3), f"{sym} bad first3={first3}"
        assert b1 - b0 == len(bars_base)

    # Audit should only record SYN_EX_RAW as modified (SYN_EX_PRE already matched 100.0!)
    audit = json.loads(out_audit_p.read_text(encoding="utf-8"))
    adj_syms = {r["symbol"] for r in audit["adjusted_stocks"]}
    assert adj_syms == {"SYN_EX_RAW"}


def test_is_financial_entity_catches_managed_health_care_subindustry():
    assert bl.is_financial_entity(
        name_en="Care Plan Corp",
        sector="Health Care",
        sub_industry="Managed Health Care",
    ) is True
    assert bl.is_financial_entity(
        name_en="Health Plans Holdings",
        sector="Health Care",
        sub_industry="Health Care Plans",
    ) is True
    assert bl.is_financial_entity(
        name_en="Device Maker Corp",
        sector="Health Care",
        sub_industry="Health Care Equipment",
    ) is False




