"""Offline TDD tests for gate2_buffett_funnel.py (episode extraction, zero-leak capsules, funnel eval, anti-cheat audit)."""
from __future__ import annotations

import argparse
import json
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
import gate2_buffett_funnel as g2  # noqa: E402


def _make_bars_series(start: str, n_days: int, *, base_px: float = 100.0) -> list[dict]:
    cur = date.fromisoformat(start)
    out: list[dict] = []
    while len(out) < n_days:
        if cur.weekday() < 5:
            out.append({
                "date": cur.isoformat(),
                "unadj_close": base_px,
                "adj_close": base_px,
                "split_ratio": 1.0,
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


def _make_cp(filed: str, *, ttm_fcf: float, end_yr: int, tag: str) -> dict:
    return {
        "filed_date": filed,
        "period_end": f"{end_yr}-12-31",
        "max_filed": filed,
        "rf_10y": 0.03,
        "financials": {
            "ttm_revenue": 100.0,
            "ttm_operating_profit": ttm_fcf * 1.2,
            "ttm_net_income": ttm_fcf,
            "ttm_ocf": ttm_fcf * 1.1,
            "ttm_capex": abs(ttm_fcf) * 0.1,
            "ttm_fcf": ttm_fcf,
            "total_shares": 1.0,
            "cash_and_equivalents": 20.0,
            "short_term_investments": 0.0,
            "long_term_marketable_securities": 0.0,
            "long_term_investments": 0.0,
            "cash_includes_st": False,
            "short_term_debt": 0.0,
            "long_term_debt": 0.0,
            "total_debt": 0.0,
            "current_assets": 30.0,
            "current_liabilities": 10.0,
            "total_assets": 100.0,
            "total_liabilities": 20.0,
            "total_equity": 80.0,
            "goodwill": 0.0,
            "intangibles": 0.0,
            "group_tag": tag,
        },
        "fy_history": _make_annual_history(end_yr, fcf_val=max(1.0, abs(ttm_fcf))),
    }


def _make_pair_cps(*, tag: str, fcf0: float, fcf5: float, n_qtrs: int, gap_after: int | None = None) -> list[dict]:
    cps: list[dict] = []
    d_start = date(2014, 3, 15)
    for i in range(n_qtrs):
        extra = 460 if (gap_after is not None and i >= gap_after) else 0
        d0 = d_start + timedelta(days=i * 91 + extra)
        d5 = d0 + timedelta(days=1826)
        cps.append(_make_cp(d0.isoformat(), ttm_fcf=fcf0, end_yr=d0.year - 1, tag=tag))
        cps.append(_make_cp(d5.isoformat(), ttm_fcf=fcf5, end_yr=d5.year - 1, tag=tag))
    cps.sort(key=lambda x: x["filed_date"])
    return cps


def _write_gate1_stub(path: Path) -> Path:
    code = (
        "def evaluate_v2_checkpoint(cp, *, rf_10y=None, mode='combs_15x'):\n"
        "    tag = cp['financials'].get('group_tag', 'qual')\n"
        "    if tag == 'reject_g1':\n"
        "        return {'qualified': False, 'red_flags': ['RED_G1'], 'moat_status': 'BROKEN', 'quality_tier': 'REJECT', 'fair_buy_line': None, 'metrics': {}}\n"
        "    return {'qualified': True, 'red_flags': [], 'moat_status': 'INTACT', 'quality_tier': 'FORTRESS', 'fair_buy_line': 200.0, 'metrics': {'median_fcf_roic': 0.25, 'fcf_to_ni': 1.0, 'capex_to_ocf': 0.1}}\n"
    )
    path.write_text(code, encoding="utf-8")
    return path


def _build_syn_gate2_loop(tmp_path: Path) -> tuple[Path, Path]:
    loop_dir = tmp_path / "syn_g2"
    for d in ("bars_store", "checkpoints_store", "gate2_sealed", "gate2_blind_capsules", "experiments"):
        (loop_dir / d).mkdir(parents=True)
    bars_long = _make_bars_series("2013-01-01", 3900, base_px=100.0)
    specs = [
        ("SYN_WIN_TR", "Alpha Win Corp", "us", "train", _make_pair_cps(tag="qual", fcf0=10.0, fcf5=17.0, n_qtrs=2)),
        ("SYN_TRAP_TR", "Beta Trap Corp", "cn", "train", _make_pair_cps(tag="trap", fcf0=10.0, fcf5=6.0, n_qtrs=4)),
        ("SYN_WIN_BL", "Gamma Moat Ltd", "us", "blind_gen_13", _make_pair_cps(tag="qual", fcf0=10.0, fcf5=18.0, n_qtrs=3, gap_after=2)),
        ("SYN_TRAP_BL", "Delta Fad Inc", "hk", "blind_gen_13", _make_pair_cps(tag="trap", fcf0=10.0, fcf5=5.0, n_qtrs=3)),
    ]
    stocks = []
    for sym, comp, mkt, sp, cps in specs:
        (loop_dir / "bars_store" / f"{sym}.json").write_text(json.dumps(bars_long), encoding="utf-8")
        (loop_dir / "checkpoints_store" / f"{sym}.json").write_text(json.dumps(cps), encoding="utf-8")
        stocks.append({
            "symbol": sym, "company": comp, "market": mkt, "group": "INDEX_POOL",
            "cohort": "current", "split": sp, "generation": 13 if sp != "train" else 1,
            "filings_per_year": 4, "delisted": False, "delisted_residual_ratio": 1.0,
        })
    reg = {"version": "1.0", "current_generation": 13, "stocks": stocks, "split_counts": {"train": 2, "blind_gen_13": 2}}
    bl.el._save_registry(loop_dir, reg)
    bl.el._compile_master_panel(loop_dir, reg)
    v2_path = _write_gate1_stub(loop_dir / "champion_ratchet_v2_combs15x.py")
    return loop_dir, v2_path


def test_extract_survivor_episodes_and_zero_leak_capsule_builder(tmp_path: Path):
    loop_dir, v2_path = _build_syn_gate2_loop(tmp_path)
    idx_out = g2.cmd_extract_episodes(argparse.Namespace(
        loop_dir=str(loop_dir),
        v2_path=str(v2_path),
    ))
    # SYN_WIN_TR (1 ep) + SYN_TRAP_TR (1 ep) + SYN_WIN_BL (2 eps due to gap_after=2) + SYN_TRAP_BL (1 ep) = 5 episodes
    assert idx_out["episode_count"] == 5
    panel = bl.pb.load_panel_npz(loop_dir / "panel_master.npz")
    mod = bl.el._load_v2_module(v2_path)
    ev_all = bl.evaluate_buffett_panel(panel, mod, {"train", "blind_gen_13"}, mode="combs_15x", include_samples=False)
    assert idx_out["episode_count"] == ev_all["fcf_primary"]["buy_episodes"]

    # Leak detector must fail closed on calendar years, Chinese years, currency/geo tokens, company/brand names
    for bad_text in (
        "Revenue rose in 2018.",
        "二零一八年销量增长",
        "二〇二〇年恢复",
        "2019年毛利",
        "主要面向香港零售客流",
        "以美元计价结算",
        "Alpha Win Corp flagship product",
        "SecretBrandXYZ dominates shelves",
    ):
        with pytest.raises(ValueError):
            g2.assert_zero_capsule_leak(bad_text, forbidden_tokens=("Alpha Win Corp", "SecretBrandXYZ"))

    # Clean de-identified facts succeed and produce shuffled CAP_001..CAP_005 with key stored strictly outside capsules dir
    ep_data = json.loads((loop_dir / "gate2_sealed" / "episodes_index_sealed.json").read_text(encoding="utf-8"))
    facts = {}
    for ep in ep_data["episodes"]:
        facts[ep["ep_key"]] = {
            "product_and_revenue_model": "高毛利消费耐用品与经常性配件销售。",
            "customer_and_channel_structure": "分散终端家庭客户，直营与线上双渠道并行。",
            "competition_and_substitution_exposure": "行业集中度高，暂未披露颠覆性技术替代。",
            "pricing_power_and_recurrence": "具备持续品牌提价与复购能力。",
            "growth_driver_and_capital_allocation": "自然增长驱动，现金流主要用于分红与小额回购。",
            "top3_disclosed_operating_risks": "原材料波动、渠道库存管理、行业价格竞争。",
        }
    facts_p = loop_dir / "gate2_sealed" / "deidentified_facts.json"
    facts_p.write_text(json.dumps(facts, ensure_ascii=False, indent=2), encoding="utf-8")

    cap_res = g2.cmd_build_blind_capsules(argparse.Namespace(
        loop_dir=str(loop_dir),
        v2_path=str(v2_path),
        facts_json=str(facts_p),
        shuffle_seed=20261226,
    ))
    assert cap_res["count"] == 5
    assert cap_res["zero_leak_verified"] is True
    cap_dir = loop_dir / "gate2_blind_capsules"
    assert sorted(p.name for p in cap_dir.glob("CAP_*.md")) == [f"CAP_{i:03d}.md" for i in range(1, 6)]
    assert not any("key" in p.name.lower() for p in cap_dir.iterdir())
    assert (loop_dir / "gate2_sealed" / "gate2_sealed_key.json").is_file()
    sample_md = (cap_dir / "CAP_001.md").read_text(encoding="utf-8")
    assert "脱敏业务与风险事实" in sample_md


def test_evaluate_gate2_funnel_blocks_rejected_episodes_and_audits_transcripts(tmp_path: Path):
    loop_dir, v2_path = _build_syn_gate2_loop(tmp_path)
    g2.cmd_extract_episodes(argparse.Namespace(loop_dir=str(loop_dir), v2_path=str(v2_path)))
    ep_data = json.loads((loop_dir / "gate2_sealed" / "episodes_index_sealed.json").read_text(encoding="utf-8"))
    facts = {
        ep["ep_key"]: {
            "product_and_revenue_model": "通用主营产品与服务。",
            "customer_and_channel_structure": "分散客户群体。",
            "competition_and_substitution_exposure": "常规市场竞争。",
            "pricing_power_and_recurrence": "中等复购。",
            "growth_driver_and_capital_allocation": "自然经营驱动。",
            "top3_disclosed_operating_risks": "需求周期波动风险。",
        }
        for ep in ep_data["episodes"]
    }
    facts_p = loop_dir / "gate2_sealed" / "deidentified_facts.json"
    facts_p.write_text(json.dumps(facts, ensure_ascii=False), encoding="utf-8")
    g2.cmd_build_blind_capsules(argparse.Namespace(
        loop_dir=str(loop_dir), v2_path=str(v2_path), facts_json=str(facts_p), shuffle_seed=20261226,
    ))

    sealed_key = json.loads((loop_dir / "gate2_sealed" / "gate2_sealed_key.json").read_text(encoding="utf-8"))
    verdicts = []
    for k in sealed_key["keys"]:
        is_trap = "TRAP" in k["symbol"]
        verdicts.append({
            "capsule_id": k["capsule_id"],
            "verdict": "REJECT_QUALITATIVE" if is_trap else "PASS_HIGH_CONVICTION",
            "confidence": 0.85,
            "archetype": "fragile_channel" if is_trap else "moat_compounder",
            "reasons": ["渠道脆弱"] if is_trap else ["高复购与净现金护城河"],
        })
    v_p = loop_dir / "experiments" / "gate2_raw_verdicts.json"
    v_p.write_text(json.dumps(verdicts, ensure_ascii=False), encoding="utf-8")

    # Clean zero-tool transcript passes
    clean_tr = tmp_path / "clean_transcript.jsonl"
    clean_tr.write_text(json.dumps({"role": "assistant", "content": "已完成盲评并输出JSON。"}) + "\n", encoding="utf-8")

    res = g2.cmd_evaluate_gate2_funnel(argparse.Namespace(
        loop_dir=str(loop_dir),
        v2_path=str(v2_path),
        verdicts_json=str(v_p),
        sealed_key_json=str(loop_dir / "gate2_sealed" / "gate2_sealed_key.json"),
        transcripts=str(clean_tr),
    ))
    assert res["anti_cheat_audit"]["passed"] is True
    assert res["anti_cheat_audit"]["total_tool_calls"] == 0
    oos_g1 = res["pools"]["oos_all"]["gate1_v262_only"]["fcf"]
    oos_g2 = res["pools"]["oos_all"]["funnel_gate2_pass_all"]["fcf"]
    assert oos_g1["post_5y_up"] < 1.0
    assert oos_g2["post_5y_up"] == 1.0
    assert oos_g2["post_5y_7pct"] == 1.0
    assert oos_g2["cheap_trap_cp_excl_rate"] == 1.0
    assert res["ste_lint"]["violation_count"] == 0
    assert res["w1_lint"] == []

    # Dirty transcript with a tool call MUST fail closed (raise ValueError / SystemExit-free nonzero)
    bad_tr = tmp_path / "bad_transcript.jsonl"
    bad_tr.write_text(json.dumps({"type": "tool_call", "name": "read_file", "args": {}}) + "\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="audit failed"):
        g2.cmd_evaluate_gate2_funnel(argparse.Namespace(
            loop_dir=str(loop_dir),
            v2_path=str(v2_path),
            verdicts_json=str(v_p),
            sealed_key_json=str(loop_dir / "gate2_sealed" / "gate2_sealed_key.json"),
            transcripts=str(bad_tr),
        ))


def test_evaluate_gate2_funnel_custom_panel_path_and_recomputed_episode_buys(tmp_path: Path):
    loop_dir, v2_path = _build_syn_gate2_loop(tmp_path)
    g2.cmd_extract_episodes(argparse.Namespace(loop_dir=str(loop_dir), v2_path=str(v2_path)))
    ep_data = json.loads((loop_dir / "gate2_sealed" / "episodes_index_sealed.json").read_text(encoding="utf-8"))
    facts = {
        ep["ep_key"]: {
            "product_and_revenue_model": "通用主营产品与服务。",
            "customer_and_channel_structure": "分散客户群体。",
            "competition_and_substitution_exposure": "常规市场竞争。",
            "pricing_power_and_recurrence": "中等复购。",
            "growth_driver_and_capital_allocation": "自然经营驱动。",
            "top3_disclosed_operating_risks": "需求周期波动风险。",
        }
        for ep in ep_data["episodes"]
    }
    facts_p = loop_dir / "gate2_sealed" / "deidentified_facts.json"
    facts_p.write_text(json.dumps(facts, ensure_ascii=False), encoding="utf-8")
    g2.cmd_build_blind_capsules(argparse.Namespace(
        loop_dir=str(loop_dir), v2_path=str(v2_path), facts_json=str(facts_p), shuffle_seed=20261226,
    ))
    sealed_key = json.loads((loop_dir / "gate2_sealed" / "gate2_sealed_key.json").read_text(encoding="utf-8"))
    verdicts = [
        {
            "capsule_id": k["capsule_id"],
            "verdict": "REJECT_QUALITATIVE" if "TRAP" in k["symbol"] else "PASS_STANDARD",
            "confidence": 0.80,
            "archetype": "fragile_channel" if "TRAP" in k["symbol"] else "steady_compounder",
            "reasons": ["渠道脆弱"] if "TRAP" in k["symbol"] else ["现金流稳健"],
        }
        for k in sealed_key["keys"]
    ]
    v_p = loop_dir / "experiments" / "gate2_raw_verdicts.json"
    v_p.write_text(json.dumps(verdicts, ensure_ascii=False), encoding="utf-8")
    clean_tr = tmp_path / "clean_transcript.jsonl"
    clean_tr.write_text(json.dumps({"role": "assistant", "content": "已完成盲评并输出JSON。"}) + "\n", encoding="utf-8")

    # Build an alternate panel where SYN_TRAP_BL unadj_close is 25x higher (above fair_buy_line=200.0)
    reg = bl.el._load_registry(loop_dir)
    bars_map = {}
    cps_map = {}
    uni = []
    for row in reg["stocks"]:
        sym = row["symbol"]
        bars = json.loads((loop_dir / "bars_store" / f"{sym}.json").read_text(encoding="utf-8"))
        if sym == "SYN_TRAP_BL":
            bars = [{**b, "unadj_close": b["unadj_close"] * 25.0} for b in bars]
        bars_map[sym] = bars
        cps_map[sym] = json.loads((loop_dir / "checkpoints_store" / f"{sym}.json").read_text(encoding="utf-8"))
        uni.append({
            "symbol": sym, "market": row["market"], "group": row["group"], "split": row["split"],
            "filings_per_year": row["filings_per_year"], "delisted": False, "delisted_residual_ratio": 1.0,
        })
    alt_panel = bl.pb.compile_panel(uni, bars_map, cps_map)
    alt_panel_p = loop_dir / "panel_master_splitfixed.npz"
    bl.pb.save_panel_npz(alt_panel, alt_panel_p)

    orig_md = loop_dir / "experiments" / "report_step2_gate2_funnel.md"
    orig_js = loop_dir / "experiments" / "report_step2_gate2_funnel.json"
    alt_md = loop_dir / "experiments" / "report_step2_gate2_funnel_splitfixed.md"
    alt_js = loop_dir / "experiments" / "report_step2_gate2_funnel_splitfixed.json"

    res = g2.cmd_evaluate_gate2_funnel(argparse.Namespace(
        loop_dir=str(loop_dir),
        v2_path=str(v2_path),
        verdicts_json=str(v_p),
        sealed_key_json=str(loop_dir / "gate2_sealed" / "gate2_sealed_key.json"),
        transcripts=str(clean_tr),
        panel_path=str(alt_panel_p),
        out_md=str(alt_md),
        out_json=str(alt_js),
    ))
    assert not orig_md.exists() and not orig_js.exists()
    assert alt_md.is_file() and alt_js.is_file()
    assert res["panel_file_sha256"] == bl.el._sha256_file(alt_panel_p)
    assert res["panel_path"] == str(alt_panel_p.resolve())
    trap_ep = [j for j in res["episodes_joined"] if j["symbol"] == "SYN_TRAP_BL"][0]
    assert trap_ep["buys_in_episode"] == 0
    assert trap_ep["original_episode_buys"] == 3
    assert res["ste_lint"]["violation_count"] == 0
    assert res["w1_lint"] == []


def test_multi_wave_expansion_capsules_and_funnel_eval(tmp_path: Path):
    loop_dir, v2_path = _build_syn_gate2_loop(tmp_path)
    # Wave 1: original 5 episodes (CAP_001..CAP_005)
    g2.cmd_extract_episodes(argparse.Namespace(loop_dir=str(loop_dir), v2_path=str(v2_path)))
    ep1 = json.loads((loop_dir / "gate2_sealed" / "episodes_index_sealed.json").read_text(encoding="utf-8"))
    base_facts = {
        "product_and_revenue_model": "通用主营产品与服务。",
        "customer_and_channel_structure": "分散客户群体。",
        "competition_and_substitution_exposure": "常规市场竞争。",
        "pricing_power_and_recurrence": "中等复购。",
        "growth_driver_and_capital_allocation": "自然经营驱动。",
        "top3_disclosed_operating_risks": "需求周期波动风险。",
    }
    facts1_p = loop_dir / "gate2_sealed" / "deidentified_facts.json"
    facts1_p.write_text(json.dumps({ep["ep_key"]: base_facts for ep in ep1["episodes"]}, ensure_ascii=False), encoding="utf-8")
    g2.cmd_build_blind_capsules(argparse.Namespace(
        loop_dir=str(loop_dir), v2_path=str(v2_path), facts_json=str(facts1_p), shuffle_seed=20261226,
    ))
    key1 = json.loads((loop_dir / "gate2_sealed" / "gate2_sealed_key.json").read_text(encoding="utf-8"))
    v1_p = loop_dir / "experiments" / "gate2_raw_verdicts.json"
    v1_p.write_text(json.dumps([
        {
            "capsule_id": k["capsule_id"],
            "verdict": "REJECT_QUALITATIVE" if "TRAP" in k["symbol"] else "PASS_STANDARD",
            "confidence": 0.80,
            "archetype": "脆弱渠道" if "TRAP" in k["symbol"] else "稳健复利",
            "reasons": ["渠道偏弱"] if "TRAP" in k["symbol"] else ["现金流稳健"],
        }
        for k in key1["keys"]
    ], ensure_ascii=False), encoding="utf-8")
    tr1 = tmp_path / "wave1_tr.jsonl"
    tr1.write_text(json.dumps({"role": "assistant", "content": "已完成首轮盲评。"}) + "\n", encoding="utf-8")

    # Build expanded registry & panel adding probe_oos_1 and probe_oos_4
    reg_exp = bl.el._load_registry(loop_dir)
    bars_long = _make_bars_series("2013-01-01", 3900, base_px=100.0)
    extra_specs = [
        ("SYN_PRB1", "Echo Prior Corp", "us", "probe_oos_1", _make_pair_cps(tag="qual", fcf0=10.0, fcf5=16.0, n_qtrs=2)),
        ("SYN_EXP_WIN", "Foxtrot Exp Ltd", "us", "probe_oos_4", _make_pair_cps(tag="qual", fcf0=10.0, fcf5=18.0, n_qtrs=2)),
        ("SYN_EXP_TRAP", "Golf Exp Inc", "cn", "probe_oos_4", _make_pair_cps(tag="trap", fcf0=10.0, fcf5=5.0, n_qtrs=2)),
    ]
    for sym, comp, mkt, sp, cps in extra_specs:
        (loop_dir / "bars_store" / f"{sym}.json").write_text(json.dumps(bars_long), encoding="utf-8")
        (loop_dir / "checkpoints_store" / f"{sym}.json").write_text(json.dumps(cps), encoding="utf-8")
        reg_exp["stocks"].append({
            "symbol": sym, "company": comp, "market": mkt, "group": "INDEX_POOL",
            "cohort": "current", "split": sp, "generation": 20,
            "filings_per_year": 4, "delisted": False, "delisted_residual_ratio": 1.0,
        })
    reg_exp_p = loop_dir / "pool_registry_expanded.json"
    reg_exp_p.write_text(json.dumps(reg_exp, ensure_ascii=False, indent=2), encoding="utf-8")
    bars_map = {r["symbol"]: json.loads((loop_dir / "bars_store" / f"{r['symbol']}.json").read_text(encoding="utf-8")) for r in reg_exp["stocks"]}
    cps_map = {r["symbol"]: json.loads((loop_dir / "checkpoints_store" / f"{r['symbol']}.json").read_text(encoding="utf-8")) for r in reg_exp["stocks"]}
    uni = [{
        "symbol": r["symbol"], "market": r["market"], "group": r["group"], "split": r["split"],
        "filings_per_year": r["filings_per_year"], "delisted": False, "delisted_residual_ratio": 1.0,
    } for r in reg_exp["stocks"]]
    panel_exp_p = loop_dir / "panel_master_expanded_splitfixed.npz"
    bl.pb.save_panel_npz(bl.pb.compile_panel(uni, bars_map, cps_map), panel_exp_p)

    # Wave 2: extract strictly oos_expansion with ep_offset=100
    idx_exp_p = loop_dir / "gate2_sealed_exp" / "episodes_index_sealed.json"
    ex2 = g2.cmd_extract_episodes(argparse.Namespace(
        loop_dir=str(loop_dir),
        v2_path=str(v2_path),
        registry_path=str(reg_exp_p),
        panel_path=str(panel_exp_p),
        only_splits="oos_expansion",
        ep_offset=100,
        out_index=str(idx_exp_p),
    ))
    assert ex2["episode_count"] == 2
    ep2 = json.loads(idx_exp_p.read_text(encoding="utf-8"))
    assert [e["ep_key"] for e in ep2["episodes"]] == ["EP_101", "EP_102"]

    facts2_p = loop_dir / "gate2_sealed_exp" / "deidentified_facts.json"
    facts2_p.write_text(json.dumps({e["ep_key"]: base_facts for e in ep2["episodes"]}, ensure_ascii=False), encoding="utf-8")
    cap_exp_dir = loop_dir / "gate2_blind_capsules_exp"
    key2_p = loop_dir / "gate2_sealed_exp" / "gate2_sealed_key.json"
    extra_tok_p = loop_dir / "gate2_sealed_exp" / "extra_forbidden_tokens.json"
    extra_tok_p.write_text(json.dumps(["SecretExpBrand"]), encoding="utf-8")

    bc2 = g2.cmd_build_blind_capsules(argparse.Namespace(
        loop_dir=str(loop_dir),
        v2_path=str(v2_path),
        registry_path=str(reg_exp_p),
        panel_path=str(panel_exp_p),
        index_json=str(idx_exp_p),
        facts_json=str(facts2_p),
        extra_tokens_json=str(extra_tok_p),
        capsules_dir=str(cap_exp_dir),
        out_sealed_key=str(key2_p),
        capsule_offset=100,
        shuffle_seed=20261228,
    ))
    assert bc2["count"] == 2
    assert sorted(p.name for p in cap_exp_dir.glob("CAP_*.md")) == ["CAP_101.md", "CAP_102.md"]

    key2 = json.loads(key2_p.read_text(encoding="utf-8"))
    v2_p = loop_dir / "experiments" / "gate2_expansion_raw_verdicts.json"
    v2_p.write_text(json.dumps([
        {
            "capsule_id": k["capsule_id"],
            "verdict": "REJECT_QUALITATIVE" if "TRAP" in k["symbol"] else "PASS_HIGH_CONVICTION",
            "confidence": 0.90,
            "archetype": "周期陷阱" if "TRAP" in k["symbol"] else "持久护城河",
            "reasons": ["需求萎缩"] if "TRAP" in k["symbol"] else ["现金流持续增长"],
        }
        for k in key2["keys"]
    ], ensure_ascii=False), encoding="utf-8")
    tr2_ok = tmp_path / "wave2_tr_ok.jsonl"
    tr2_ok.write_text(json.dumps({"role": "assistant", "content": "已完成二轮盲评。"}) + "\n", encoding="utf-8")
    extra_waves_p = loop_dir / "experiments" / "gate2_extra_waves.json"
    extra_waves_p.write_text(json.dumps([{
        "verdicts_json": str(v2_p),
        "sealed_key_json": str(key2_p),
        "transcripts": str(tr2_ok),
        "extra_tokens_json": str(extra_tok_p),
    }], ensure_ascii=False), encoding="utf-8")

    out_md = loop_dir / "experiments" / "report_step2_gate2_funnel_expanded.md"
    out_js = loop_dir / "experiments" / "report_step2_gate2_funnel_expanded.json"
    res = g2.cmd_evaluate_gate2_funnel(argparse.Namespace(
        loop_dir=str(loop_dir),
        v2_path=str(v2_path),
        registry_path=str(reg_exp_p),
        panel_path=str(panel_exp_p),
        verdicts_json=str(v1_p),
        sealed_key_json=str(loop_dir / "gate2_sealed" / "gate2_sealed_key.json"),
        transcripts=str(tr1),
        extra_waves_json=str(extra_waves_p),
        out_md=str(out_md),
        out_json=str(out_js),
    ))
    assert res["anti_cheat_audit"]["passed"] is True
    assert res["anti_cheat_audit"]["transcript_count"] == 2
    assert res["anti_cheat_audit"]["total_tool_calls"] == 0
    for pk in ("oos_prior", "oos_expansion", "oos_all", "all"):
        assert pk in res["pools"]
    assert res["pools"]["oos_expansion"]["funnel_gate2_pass_all"]["fcf"]["post_5y_up"] == 1.0
    assert res["pools"]["oos_expansion"]["funnel_gate2_pass_all"]["fcf"]["cheap_trap_cp_excl_rate"] == 1.0
    assert res["ste_lint"]["violation_count"] == 0
    assert res["w1_lint"] == []

    # Dirty Wave-2 transcript with a tool call MUST fail closed
    tr2_bad = tmp_path / "wave2_tr_bad.jsonl"
    tr2_bad.write_text(json.dumps({"type": "tool_call", "name": "read_file", "args": {}}) + "\n", encoding="utf-8")
    extra_waves_bad = loop_dir / "experiments" / "gate2_extra_waves_bad.json"
    extra_waves_bad.write_text(json.dumps([{
        "verdicts_json": str(v2_p),
        "sealed_key_json": str(key2_p),
        "transcripts": str(tr2_bad),
        "extra_tokens_json": str(extra_tok_p),
    }], ensure_ascii=False), encoding="utf-8")
    with pytest.raises(RuntimeError, match="audit failed"):
        g2.cmd_evaluate_gate2_funnel(argparse.Namespace(
            loop_dir=str(loop_dir),
            v2_path=str(v2_path),
            registry_path=str(reg_exp_p),
            panel_path=str(panel_exp_p),
            verdicts_json=str(v1_p),
            sealed_key_json=str(loop_dir / "gate2_sealed" / "gate2_sealed_key.json"),
            transcripts=str(tr1),
            extra_waves_json=str(extra_waves_bad),
            out_md=str(out_md),
            out_json=str(out_js),
        ))


