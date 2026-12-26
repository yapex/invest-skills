"""Offline TDD tests for exclusion_loop.py (AST guards, AH dedup, generation ratchet, blind isolation, zero-instance self-audit)."""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = TESTS_DIR.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import exclusion_loop as el  # noqa: E402
from pit_backtest.errors import HoldoutLockedError  # noqa: E402


def _make_bars(start: str, n: int, px: float = 50.0) -> list[dict]:
    d0 = date.fromisoformat(start)
    out = []
    cur = d0
    while len(out) < n:
        if cur.weekday() < 5:
            out.append({
                "date": cur.isoformat(),
                "unadj_close": px,
                "adj_close": px,
                "split_ratio": 1.0,
                "rf_10y": 0.03,
                "cash_rf": 0.02,
                "tier2_tr": 100.0,
                "fx_to_base": 1.0,
            })
        cur += timedelta(days=1)
    return out


def _make_cps(n: int = 4, *, group_tag: str = "ok") -> list[dict]:
    cps = []
    for i in range(n):
        yr = 2020 + i
        filed = f"{yr + 1}-03-15"
        fys = [
            {
                "fy": yr - 8 + j,
                "period_end": f"{yr - 8 + j}-12-31",
                "filed": f"{yr - 7 + j}-03-01",
                "revenue": 100.0,
                "operating_profit": 25.0,
                "net_income": 20.0,
                "ocf": 22.0,
                "capex": 2.0,
                "fcf": 20.0,
                "equity": 80.0,
                "total_debt": 0.0,
                "broad_cash": 40.0,
            }
            for j in range(9)
        ]
        cps.append({
            "filed_date": filed,
            "period_end": f"{yr}-12-31",
            "max_filed": filed,
            "rf_10y": 0.03,
            "financials": {
                "ttm_revenue": 100.0,
                "ttm_operating_profit": 25.0,
                "ttm_net_income": 20.0,
                "ttm_fcf": 20.0,
                "total_shares": 1.0,
                "group_tag": group_tag,
            },
            "fy_history": fys,
        })
    return cps


def _write_candidate(path: Path, *, mode: str = "base") -> Path:
    if mode == "base":
        code = (
            "def evaluate_v2_checkpoint(cp, *, rf_10y=None, mode='dcf'):\n"
            "    tag = cp['financials'].get('group_tag', 'ok')\n"
            "    if tag == 'fraud':\n"
            "        return {'qualified': False, 'red_flags': ['RED_FRAUD'], 'moat_status': 'BROKEN', 'quality_tier': 'REJECT', 'fair_buy_line': None}\n"
            "    if tag == 'trap':\n"
            "        return {'qualified': True, 'red_flags': [], 'moat_status': 'INTACT', 'quality_tier': 'STANDARD', 'fair_buy_line': 100.0}\n"
            "    return {'qualified': True, 'red_flags': [], 'moat_status': 'INTACT', 'quality_tier': 'FORTRESS', 'fair_buy_line': 100.0}\n"
        )
    elif mode == "better":
        code = (
            "def evaluate_v2_checkpoint(cp, *, rf_10y=None, mode='dcf'):\n"
            "    tag = cp['financials'].get('group_tag', 'ok')\n"
            "    if tag in ('fraud', 'trap'):\n"
            "        return {'qualified': False, 'red_flags': ['RED_TRAP'], 'moat_status': 'BROKEN', 'quality_tier': 'REJECT', 'fair_buy_line': None}\n"
            "    return {'qualified': True, 'red_flags': [], 'moat_status': 'INTACT', 'quality_tier': 'FORTRESS', 'fair_buy_line': 100.0}\n"
        )
    elif mode == "hardcoded":
        bad = "sh" + "600519"
        code = (
            "def evaluate_v2_checkpoint(cp, *, rf_10y=None, mode='dcf'):\n"
            f"    x = '{bad}'\n"
            "    return {'qualified': bool(x), 'red_flags': [], 'moat_status': 'INTACT', 'quality_tier': 'FORTRESS', 'fair_buy_line': 100.0}\n"
        )
    else:
        ifs = "\n".join(f"    if tag == 't{i}':\n        return {{'qualified': True}}" for i in range(12))
        code = f"def evaluate_v2_checkpoint(cp, *, rf_10y=None, mode='dcf'):\n    tag = cp['financials'].get('group_tag')\n{ifs}\n    return {{'qualified': True}}\n"
    path.write_text(code, encoding="utf-8")
    return path


def _build_synthetic_loop(tmp_path: Path, *, poison_blind_fraud: bool = False) -> Path:
    loop_dir = tmp_path / "exclusion_loop"
    (loop_dir / "bars_store").mkdir(parents=True)
    (loop_dir / "checkpoints_store").mkdir(parents=True)
    (loop_dir / "experiments").mkdir(parents=True)
    bars = _make_bars("2020-01-01", 900, px=50.0)
    rows = [
        ("SYN_A1", "us", "A_quality", "train", "ok", False),
        ("SYN_C1", "us", "C_value_trap", "train", "trap", False),
        ("SYN_D1", "us", "D_fraud_delist", "train", "fraud", True),
        ("SYN_A2", "us", "A_quality", "blind_gen_1", "ok", False),
        ("SYN_C2", "us", "C_value_trap", "blind_gen_1", "trap", False),
        ("SYN_D2", "us", "D_fraud_delist", "blind_gen_1", "trap" if poison_blind_fraud else "fraud", True),
    ]
    stocks = []
    for sym, mkt, grp, sp, tag, hf in rows:
        cps = _make_cps(3, group_tag=tag)
        (loop_dir / "bars_store" / f"{sym}.json").write_text(json.dumps(bars), encoding="utf-8")
        (loop_dir / "checkpoints_store" / f"{sym}.json").write_text(json.dumps(cps), encoding="utf-8")
        stocks.append({
            "symbol": sym, "company": sym, "market": mkt, "group": grp,
            "split": sp, "generation": 1, "filings_per_year": 4,
            "delisted": False, "delisted_residual_ratio": 1.0, "hard_fraud": hf,
        })
    reg = {"version": "1.0", "current_generation": 1, "stocks": stocks, "split_counts": {"train": 3, "blind_gen_1": 3}}
    el._save_registry(loop_dir, reg)
    el._compile_master_panel(loop_dir, reg)
    return loop_dir


def test_ast_audit_blocks_hardcoded_ticker_and_excess_branches(tmp_path: Path):
    ok_p = _write_candidate(tmp_path / "ok.py", mode="base")
    bad_tk = _write_candidate(tmp_path / "bad_tk.py", mode="hardcoded")
    bad_br = _write_candidate(tmp_path / "bad_br.py", mode="bloated")

    r_ok = el.audit_candidate_ast(ok_p, max_branches=10)
    assert r_ok["ok"] is True

    r_tk = el.audit_candidate_ast(bad_tk, max_branches=10)
    assert r_tk["ok"] is False
    assert any("AST_HARDCODED_TICKER" in x for x in r_tk["issues"])

    r_br = el.audit_candidate_ast(bad_br, max_branches=5)
    assert r_br["ok"] is False
    assert any("AST_COMPLEXITY_EXCEEDED" in x for x in r_br["issues"])


def test_ah_dual_listing_conflict_and_stratified_ratchet_split():
    ah_map = el.load_ah_equiv_map()
    assert ah_map
    existing = {"sh" + "600585", "sz" + "000002"}
    conflicts = el.check_dual_listing_conflicts(["hk" + "00914", "hk" + "02202", "usSYN"], existing, ah_map)
    assert len(conflicts) == 2
    assert conflicts[0][0] == "hk" + "00914"
    assert conflicts[1][0] == "hk" + "02202"

    new_rows = [
        {"symbol": "SYN_N1", "market": "cn", "group": "B_cyclical"},
        {"symbol": "SYN_N2", "market": "cn", "group": "B_cyclical"},
        {"symbol": "SYN_N3", "market": "us", "group": "D_fraud_delist"},
        {"symbol": "SYN_N4", "market": "us", "group": "D_fraud_delist"},
    ]
    assigned = el.assign_stratified_ratchet_splits(new_rows, next_gen=2, train_ratio=0.5, seed=7)
    assert sum(1 for r in assigned if r["split"] == "train") == 2
    assert sum(1 for r in assigned if r["split"] == "blind_gen_2") == 2
    assert all(r["generation"] == 2 for r in assigned)


def test_stratified_ratchet_single_element_strata_balanced_within_each_group():
    single_rows = [
        {"symbol": "S1", "market": "cn", "group": "B_cyclical"},
        {"symbol": "S2", "market": "cn", "group": "D_fraud_delist"},
        {"symbol": "S3", "market": "hk", "group": "B_cyclical"},
        {"symbol": "S4", "market": "hk", "group": "D_fraud_delist"},
        {"symbol": "S5", "market": "us", "group": "B_cyclical"},
        {"symbol": "S6", "market": "us", "group": "D_fraud_delist"},
    ]
    assigned = el.assign_stratified_ratchet_splits(single_rows, next_gen=3, train_ratio=0.5, seed=11)
    for grp in ("B_cyclical", "D_fraud_delist"):
        grp_rows = [r for r in assigned if r["group"] == grp]
        assert sum(1 for r in grp_rows if r["split"] == "train") >= 1
        assert sum(1 for r in grp_rows if r["split"] == "blind_gen_3") >= 1


def test_verify_train_physical_blind_isolation_and_gate_verdict_ratchet(tmp_path: Path):
    loop_clean = _build_synthetic_loop(tmp_path / "clean", poison_blind_fraud=False)
    loop_poison = _build_synthetic_loop(tmp_path / "poison", poison_blind_fraud=True)
    base_py = _write_candidate(tmp_path / "base.py", mode="base")
    better_py = _write_candidate(tmp_path / "better.py", mode="better")

    def _vt_args(ld: Path, cand: Path) -> argparse.Namespace:
        return argparse.Namespace(
            work_root=str(tmp_path), loop_dir=str(ld), candidate=str(cand),
            max_ast_branches=50, min_a8_green_rate=0.38, min_a8_green_stocks_ratio=0.60,
            skip_pytest=True, out_json="", label="t",
        )

    out_c, rc_c = el.cmd_verify_train(_vt_args(loop_clean, base_py))
    out_p, rc_p = el.cmd_verify_train(_vt_args(loop_poison, base_py))
    assert rc_c == 0 and rc_p == 0
    # Poisoning blind_gen_1 must NOT change verify-train score or metrics by even 1e-12!
    assert out_c["score"] == out_p["score"]
    assert out_c["train_eval"] == out_p["train_eval"]

    # First gate-verdict on blind_gen_1 with better_py succeeds -> KEEP
    def _gv_args(ld: Path, cand: Path, gen: str = "latest", override: bool = False) -> argparse.Namespace:
        return argparse.Namespace(
            work_root=str(tmp_path), loop_dir=str(ld), baseline=str(base_py),
            candidate=str(cand), gen=gen, label="gv", max_ast_branches=50,
            max_unseals_per_gen=1, allow_recheck_burned_holdout=override,
            skip_pytest=True, deliver_inbox=False,
        )

    v1 = el.cmd_gate_verdict(_gv_args(loop_clean, better_py))
    assert v1["decision"] == "KEEP"
    assert v1["ste_lint"]["has_violations"] is False

    # Mutated candidate trying to re-unseal burned blind_gen_1 MUST raise HoldoutLockedError!
    mutated_py = _write_candidate(tmp_path / "mutated.py", mode="better")
    mutated_py.write_text(mutated_py.read_text(encoding="utf-8") + "\n# tweak\n", encoding="utf-8")
    with pytest.raises(HoldoutLockedError):
        el.cmd_gate_verdict(_gv_args(loop_clean, mutated_py))

    # Adding a fresh generation blind_gen_2 unlocks a fresh independent budget!
    reg = el._load_registry(loop_clean)
    bars = _make_bars("2020-01-01", 900, px=50.0)
    cps = _make_cps(3, group_tag="fraud")
    (loop_clean / "bars_store" / "SYN_D3.json").write_text(json.dumps(bars), encoding="utf-8")
    (loop_clean / "checkpoints_store" / "SYN_D3.json").write_text(json.dumps(cps), encoding="utf-8")
    reg["stocks"].append({
        "symbol": "SYN_D3", "company": "SYN_D3", "market": "us", "group": "D_fraud_delist",
        "split": "blind_gen_2", "generation": 2, "filings_per_year": 4,
        "delisted": False, "delisted_residual_ratio": 1.0, "hard_fraud": True,
    })
    reg["current_generation"] = 2
    el._compile_master_panel(loop_clean, reg)
    v2 = el.cmd_gate_verdict(_gv_args(loop_clean, mutated_py, gen="latest"))
    assert v2["primary_blind"] == "blind_gen_2"
    assert v2["decision"] == "KEEP"


def test_gate_verdict_allow_neutral_train_accepts_non_regressing_false_kill_fix(tmp_path: Path):
    loop_dir = _build_synthetic_loop(tmp_path / "neutral", poison_blind_fraud=False)
    base_py = _write_candidate(tmp_path / "base.py", mode="base")
    neutral_py = _write_candidate(tmp_path / "neutral.py", mode="base")
    neutral_py.write_text(neutral_py.read_text(encoding="utf-8") + "\n# neutral false-kill fix\n", encoding="utf-8")

    # Default mode rejects non-improving train score
    v_strict = el.cmd_gate_verdict(argparse.Namespace(
        work_root=str(tmp_path), loop_dir=str(loop_dir), baseline=str(base_py),
        candidate=str(neutral_py), gen="latest", label="gv_strict", max_ast_branches=50,
        max_unseals_per_gen=1, allow_recheck_burned_holdout=False,
        skip_pytest=True, deliver_inbox=False,
    ))
    assert v_strict["decision"] == "DISCARD"
    assert "训练评分未提升" in v_strict["reasons"]

    # Adding --allow-neutral-train accepts a non-regressing false-kill fix on a fresh candidate/override
    v_neutral = el.cmd_gate_verdict(argparse.Namespace(
        work_root=str(tmp_path), loop_dir=str(loop_dir), baseline=str(base_py),
        candidate=str(neutral_py), gen="latest", label="gv_neutral", max_ast_branches=50,
        max_unseals_per_gen=1, allow_recheck_burned_holdout=True, allow_neutral_train=True,
        skip_pytest=True, deliver_inbox=False,
    ))
    assert v_neutral["decision"] == "KEEP"
    assert v_neutral["reasons"] == []


def test_ingest_fail_closed_when_split_adjusted_feed_unavailable(tmp_path: Path, monkeypatch):
    # Verify default ingest flags fail-closed (no silent split_ratio=1.0 fallback)
    loop_dir = tmp_path / "fc_loop"
    loop_dir.mkdir(parents=True)
    el._save_registry(loop_dir, {"version": "1.0", "current_generation": 1, "stocks": [], "split_counts": {}})
    # Check parser default is False and explicit flag enables fallback
    assert el._resolve_allow_unadjusted_fallback(argparse.Namespace()) is False
    assert el._resolve_allow_unadjusted_fallback(argparse.Namespace(allow_unadjusted_fallback=True)) is True


def test_blind_capsule_anonymizer_strips_identity_and_normalizes_scale():
    import blind_capsule as bc

    fys = []
    for i in range(10):
        yr = 2010 + i
        rev = 500.0 * (1.05 ** i)
        fys.append({
            "fy": yr,
            "period_end": f"{yr}-12-31",
            "filed": f"{yr + 1}-02-15",
            "revenue": rev,
            "operating_profit": rev * 0.25,
            "net_income": rev * 0.20,
            "gross_profit": rev * 0.60,
            "ocf": rev * 0.26,
            "capex": rev * 0.04,
            "fcf": rev * 0.22,
            "sbc": rev * 0.02,
            "equity": rev * 0.70,
            "total_debt": rev * 0.10,
            "broad_cash": rev * 0.50,
            "accounts_receivable": rev * 0.12,
            "inventories": rev * 0.05,
            "fixed_assets": rev * 0.20,
            "shares_norm": 10.0 * (0.98 ** i),
        })
    last = fys[-1]
    cp = {
        "period_end": "2019-12-31",
        "filed_date": "2020-02-15",
        "rf_10y": 0.016,
        "financials": {
            "ttm_revenue": last["revenue"],
            "ttm_operating_profit": last["operating_profit"],
            "ttm_net_income": last["net_income"],
            "ttm_gross_profit": last["gross_profit"],
            "ttm_ocf": last["ocf"],
            "ttm_capex": last["capex"],
            "ttm_fcf": last["fcf"],
            "ttm_sbc": last["sbc"],
            "total_assets": last["revenue"] * 1.4,
            "total_liabilities": last["revenue"] * 0.7,
            "total_equity": last["equity"],
            "total_debt": last["total_debt"],
            "cash_and_equivalents": last["broad_cash"],
            "accounts_receivable": last["accounts_receivable"],
            "inventories": last["inventories"],
            "fixed_assets": last["fixed_assets"],
            "total_shares": last["shares_norm"],
        },
        "fy_history": fys,
    }
    cap = bc.build_t0_blind_capsule(cp, capsule_id="CAP_001", market_label="US_EQUITY")
    assert cap["capsule_id"] == "CAP_001"
    assert cap["fy_table"][-1]["label"] == "Y0"
    assert cap["fy_table"][0]["label"] == "Y-9"
    assert cap["fy_table"][-1]["rev_idx"] == pytest.approx(100.0)
    md = bc.render_blind_capsule_md(cap)
    # Zero real years (20xx) or symbol leaks allowed in rendered capsule markdown
    assert re.search(r"\b20\d{2}\b", md) is None
    assert "CAP_001" in md
    assert "100.00" in md
    bc.assert_zero_identity_leak(md, forbidden_tokens=["SYN_SECRET", "SECRET_CORP"])


def test_blind_capsule_hides_country_and_rf_and_seals_key_outside_out_dir():
    import tempfile
    import blind_capsule as bc
    import pit_backtest as pb

    fys = []
    for i in range(10):
        yr = 2010 + i
        rev = 500.0 * (1.05 ** i)
        fys.append({
            "fy": yr,
            "period_end": f"{yr}-12-31",
            "filed": f"{yr + 1}-02-15",
            "revenue": rev,
            "operating_profit": rev * 0.25,
            "net_income": rev * 0.20,
            "gross_profit": rev * 0.60,
            "ocf": rev * 0.26,
            "capex": rev * 0.04,
            "fcf": rev * 0.22,
            "sbc": rev * 0.02,
            "equity": rev * 0.70,
            "total_debt": rev * 0.10,
            "broad_cash": rev * 0.50,
            "accounts_receivable": rev * 0.12,
            "inventories": rev * 0.05,
            "fixed_assets": rev * 0.20,
            "shares_norm": 10.0 * (0.98 ** i),
        })
    last = fys[-1]
    cp = {
        "period_end": "2019-12-31",
        "filed_date": "2020-02-16",
        "rf_10y": 0.016,
        "financials": {
            "ttm_revenue": last["revenue"],
            "ttm_operating_profit": last["operating_profit"],
            "ttm_net_income": last["net_income"],
            "ttm_gross_profit": last["gross_profit"],
            "ttm_ocf": last["ocf"],
            "ttm_capex": last["capex"],
            "ttm_fcf": last["fcf"],
            "ttm_sbc": last["sbc"],
            "total_assets": last["revenue"] * 1.4,
            "total_liabilities": last["revenue"] * 0.7,
            "total_equity": last["equity"],
            "total_debt": last["total_debt"],
            "cash_and_equivalents": last["broad_cash"],
            "accounts_receivable": last["accounts_receivable"],
            "inventories": last["inventories"],
            "fixed_assets": last["fixed_assets"],
            "total_shares": last["shares_norm"],
        },
        "fy_history": fys,
    }
    cap = bc.build_t0_blind_capsule(cp, capsule_id="CAP_001", market_label="US_EQUITY")
    md = bc.render_blind_capsule_md(cap)
    for forbidden in ("US_EQUITY", "美股口径", "A股口径", "港股口径", "十年期无风险利率"):
        assert forbidden not in md
    assert "股东权益" in md
    assert "固定资产/营收" in md

    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        bars_a = _make_bars("2020-02-14", 20, px=80.0)
        bars_b = _make_bars("2020-02-14", 20, px=120.0)
        for k in range(5, 20):
            bars_b[k]["unadj_close"] = 80.0
            bars_b[k]["adj_close"] = 80.0
        uni = [
            {"symbol": "SYN_A", "market": "us", "group": "A_quality", "split": "train"},
            {"symbol": "SYN_B", "market": "cn", "group": "C_value_trap", "split": "blind_gen_1"},
        ]
        panel = pb.compile_panel(uni, {"SYN_A": bars_a, "SYN_B": bars_b}, {"SYN_A": [cp], "SYN_B": [cp]})
        npz_path = td / "panel.npz"
        pb.save_panel_npz(panel, npz_path)
        v2_stub = td / "v2_stub.py"
        v2_stub.write_text(
            "def evaluate_v2_checkpoint(cp, rf_10y=0.03, mode='dcf'):\n"
            "    return {'qualified': True, 'moat_status': 'INTACT', 'quality_tier': 'FORTRESS', 'red_flags': [], 'fair_buy_line': 100.0, 'metrics': {'median_fcf_roic': 0.25, 'fcf_to_ni': 1.0, 'capex_to_ocf': 0.15}}\n",
            encoding="utf-8",
        )
        out_dir = td / "capsules"
        # Pre-plant stale key inside out_dir to confirm cleanup
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "_answer_key_sealed.json").write_text("{}", encoding="utf-8")
        res = bc._export_first_entries(npz_path, out_dir, v2_stub)
        assert res["count"] == 2
        assert (out_dir / "_answer_key_sealed.json").exists() is False
        ext_key = td / "capsules_sealed_key.json"
        assert ext_key.is_file() is True
        key_obj = json.loads(ext_key.read_text(encoding="utf-8"))
        assert key_obj["count"] == 2
        assert {k["symbol"] for k in key_obj["keys"]} == {"SYN_A", "SYN_B"}


def test_evaluate_stage3_gate2_audit_and_matrix():
    import tempfile
    import evaluate_stage3_gate2 as es

    parsed = es.parse_verdict_json(
        '```json\n[{"capsule_id":"CAP_001","verdict":"PASS_HIGH_CONVICTION","confidence":0.9,"archetype":"高毛利轻资产消费品","reasons":["证据1","证据2","证据3"]}]\n```'
    )
    assert len(parsed) == 1
    assert parsed[0]["verdict"] == "PASS_HIGH_CONVICTION"

    mat = es.build_classification_matrix([
        {"group": "A_quality", "verdict": "PASS_HIGH_CONVICTION"},
        {"group": "C_value_trap", "verdict": "REJECT_QUALITATIVE"},
        {"group": "B_cyclical", "verdict": "PASS_STANDARD"},
    ])
    assert mat["A_quality"]["PASS_HIGH_CONVICTION"] == 1
    assert mat["ALL_NEG"]["REJECT_QUALITATIVE"] == 1
    assert mat["ALL_NEG"]["PASS_STANDARD"] == 1
    assert mat["ALL"]["total"] == 3

    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        clean_t = td / "clean.jsonl"
        clean_t.write_text(
            json.dumps({"role": "assistant", "content": "OK no leaks"}) + "\n",
            encoding="utf-8",
        )
        res_clean = es.audit_subagent_transcripts([clean_t], ["SYN_SECRET", "SECRET_CORP"])
        assert res_clean["passed"] is True
        assert res_clean["total_tool_calls"] == 0

        dirty_tc = td / "tool.jsonl"
        dirty_tc.write_text(
            json.dumps({"role": "assistant", "tool_calls": [{"name": "read_file"}]}) + "\n",
            encoding="utf-8",
        )
        res_tc = es.audit_subagent_transcripts([dirty_tc], [])
        assert res_tc["passed"] is False
        assert res_tc["total_tool_calls"] == 1

        dirty_yr = td / "year.jsonl"
        dirty_yr.write_text(
            json.dumps({"role": "assistant", "content": "Looks like 2019 peak"}) + "\n",
            encoding="utf-8",
        )
        res_yr = es.audit_subagent_transcripts([dirty_yr], [])
        assert res_yr["passed"] is False
        assert "2019" in res_yr["year_leaks"]

        dirty_tok = td / "tok.jsonl"
        dirty_tok.write_text(
            json.dumps({"role": "assistant", "content": "Must be SYN_SECRET"}) + "\n",
            encoding="utf-8",
        )
        res_tok = es.audit_subagent_transcripts([dirty_tok], ["SYN_SECRET"])
        assert res_tok["passed"] is False
        assert "SYN_SECRET" in res_tok["identity_leaks"]

        # Harness timestamp lines (SYSTEM_MESSAGE / GENERIC) + send_message transport must pass,
        # while thinking/Message year leak or read_file must still fail closed.
        harness_ok = td / "harness_ok.jsonl"
        harness_ok.write_text(
            "\n".join([
                json.dumps({"type": "SYSTEM_MESSAGE", "source": "MODEL", "content": "timestamp=2026-12-26T04:12:20Z"}),
                json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [{"name": "send_message", "args": {"Message": "clean verdict"}}]}),
                json.dumps({"type": "GENERIC", "source": "MODEL", "content": "Created At: 2026-12-26T12:15:41+08:00"}),
            ]) + "\n",
            encoding="utf-8",
        )
        res_hok = es.audit_subagent_transcripts([harness_ok], ["SYN_SECRET"])
        assert res_hok["passed"] is True
        assert res_hok["total_tool_calls"] == 0
        assert res_hok["total_transport_calls"] == 1
        assert res_hok["year_leaks"] == []

        think_leak = td / "think_leak.jsonl"
        think_leak.write_text(
            json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "thinking": "looks like 2021 boom", "tool_calls": [{"name": "send_message", "args": {"Message": "ok"}}]}) + "\n",
            encoding="utf-8",
        )
        res_tl = es.audit_subagent_transcripts([think_leak], [])
        assert res_tl["passed"] is False
        assert "2021" in res_tl["year_leaks"]

        non_tr = td / "read_file.jsonl"
        non_tr.write_text(
            json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [{"name": "read_file", "args": {"Path": "/x"}}]}) + "\n",
            encoding="utf-8",
        )
        res_nt = es.audit_subagent_transcripts([non_tr], [])
        assert res_nt["passed"] is False
        assert res_nt["total_tool_calls"] == 1
        assert "read_file" in res_nt["disallowed_tools"]


def test_blind_capsule_renders_unreported_op_as_none_and_includes_footnote_structure():
    import blind_capsule as bc

    fys = []
    for i in range(8):
        yr = 2012 + i
        rev = 200.0 * (1.06 ** i)
        fys.append({
            "fy": yr,
            "period_end": f"{yr}-12-31",
            "filed": f"{yr + 1}-02-20",
            "revenue": rev,
            "operating_profit": 0.0,
            "op_reported": False,
            "net_income": rev * 0.15,
            "gross_profit": None,
            "ocf": rev * 0.18,
            "capex": rev * 0.02,
            "fcf": rev * 0.16,
            "sbc": rev * 0.01,
            "equity": rev * 0.40,
            "total_debt": rev * 0.15,
            "broad_cash": rev * 0.30,
            "accounts_receivable": rev * 0.10,
            "inventories": rev * 0.05,
            "fixed_assets": rev * 0.10,
            "shares_norm": 10.0,
        })
    last = fys[-1]
    cp = {
        "period_end": "2019-12-31",
        "filed_date": "2020-02-25",
        "rf_10y": 0.02,
        "financials": {
            "ttm_revenue": last["revenue"],
            "ttm_operating_profit": 0.0,
            "ttm_op_reported": False,
            "ttm_net_income": last["net_income"],
            "ttm_gross_profit": None,
            "ttm_ocf": last["ocf"],
            "ttm_capex": last["capex"],
            "ttm_fcf": last["fcf"],
            "ttm_sbc": last["sbc"],
            "ttm_dividends": last["net_income"] * 0.40,
            "ttm_buybacks": last["revenue"] * 0.03,
            "ttm_interest_expense": last["revenue"] * 0.005,
            "total_assets": last["revenue"] * 1.40,
            "total_liabilities": last["revenue"] * 0.80,
            "total_equity": last["revenue"] * 0.50,
            "current_assets": last["revenue"] * 0.70,
            "current_liabilities": last["revenue"] * 0.35,
            "short_term_debt": last["revenue"] * 0.05,
            "long_term_debt": last["revenue"] * 0.10,
            "total_debt": last["revenue"] * 0.15,
            "contract_liabilities": last["revenue"] * 0.12,
            "prepayments": last["revenue"] * 0.02,
            "cash_and_equivalents": last["broad_cash"],
            "cash_includes_st": True,
            "accounts_receivable": last["accounts_receivable"],
            "inventories": last["inventories"],
            "fixed_assets": last["fixed_assets"],
            "total_shares": last["shares_norm"],
        },
        "fy_history": fys,
    }
    cap = bc.build_t0_blind_capsule(cp, capsule_id="CAP_900", market_label="EQUITY")
    assert cap["fy_table"][-1]["op_margin"] is None
    assert cap["latest_ttm_idx"]["op_margin"] is None
    fn = cap["footnote_structure"]
    assert fn["non_debt_liab_idx"] == pytest.approx(65.0)
    assert fn["contract_liab_idx"] == pytest.approx(12.0)
    assert fn["st_debt_idx"] == pytest.approx(5.0)
    assert fn["lt_debt_idx"] == pytest.approx(10.0)
    assert fn["minority_equity_idx"] == pytest.approx(10.0)
    assert fn["div_payout_ratio"] == pytest.approx(0.4)
    assert fn["current_ratio"] == pytest.approx(2.0)
    assert fn["ocf_to_ni_3y"] == pytest.approx(1.2)
    md = bc.render_blind_capsule_md(cap)
    for phrase in (
        "附注补充穿透",
        "无息经营性负债",
        "合同负债/预收款",
        "短期有息债",
        "长期有息债",
        "少数股东权益",
        "现金分红率",
        "近3年经营现金流/归母净利",
        "未单列该小计项",
    ):
        assert phrase in md
    bc.assert_zero_identity_leak(md, forbidden_tokens=["SYN_SECRET"])


def test_exclusion_loop_source_has_zero_hardcoded_real_tickers():
    pat = re.compile(r"^(?:us[A-Z][A-Z0-9.-]{0,5}|(?:sh|sz)\d{6}|hk\d{5})$")
    for fname in ("exclusion_loop.py", "blind_capsule.py", "evaluate_stage3_gate2.py"):
        src_path = SCRIPTS_DIR / fname
        src = src_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(src_path))
        doc_ids: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
                    if isinstance(node.body[0].value.value, str):
                        doc_ids.add(id(node.body[0].value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in doc_ids:
                val = node.value.strip()
                assert pat.match(val) is None, f"Hardcoded ticker in {fname}: {val!r}"
                assert re.match(r"^\d{10}$", val) is None, f"Hardcoded CIK in {fname}: {val!r}"
