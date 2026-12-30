"""TDD tests for skills/valuation/scripts/combs_fcf_screen.py and 3r shim."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

VAL_SKILL = Path(__file__).resolve().parents[1]
VAL_SCRIPTS = VAL_SKILL / "scripts"
REH_SCRIPTS = VAL_SKILL.parent / "invest-rehearsal" / "scripts"
R3_SCRIPTS = VAL_SKILL.parent / "3r-framework" / "scripts"
SHARED_DIR = VAL_SKILL.parent / "invest-shared"


def _load_mod(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return sys.modules[name]


def _make_bundle(
    *,
    code: str = "sh600001",
    company: str = "合成复利科技",
    market: str = "cn",
    currency: str = "CNY",
    quote_currency: str | None = None,
    industry: str = "家用电器",
    close_px: float = 12.0,
    shares_yi: float = 10.0,
    years: int = 10,
    rev_base: float = 100.0,
    rev_g: float = 0.10,
    fcf_margin: float = 0.20,
    ni_margin: float = 0.18,
    cash: float = 40.0,
    debt: float = 5.0,
    goodwill: float = 0.0,
    intangibles: float = 0.0,
    equity_ratio: float = 1.0,
    fixed_assets_ratio: float = 0.15,
    buyback_yi: float = 0.0,
    div_yi: float = 2.0,
    fx_rate: float | None = None,
    interim_q1: bool = False,
    fcf_margins_override: list[float] | None = None,
    end_fy: int = 2025,
) -> dict:
    """Build a minimal compliant bundle.json in memory (units in <CCY>_mn and shares_mn)."""
    unit_mn = f"{currency}_mn"
    start_fy = end_fy - years + 1
    fields: dict[str, dict] = {}

    def _put(name: str, unit: str, cum: bool, vals: dict[str, float]):
        fields[name] = {
            "unit": unit,
            "cumulative": cum,
            "values": {
                p: {"value": v, "source": {"tier": "L2", "anchor": "line", "provider": "fixture"}}
                for p, v in vals.items()
            },
        }

    rev_v, gp_v, op_v, np_v, ocf_v, cap_v = {}, {}, {}, {}, {}, {}
    eq_v, ta_v, tl_v, ca_v, cl_v, cash_v, debt_v = {}, {}, {}, {}, {}, {}, {}
    gw_v, intang_v, fa_v, ar_v, inv_v, sh_v, div_v, bb_v, int_v = {}, {}, {}, {}, {}, {}, {}, {}, {}

    for i in range(years):
        y = start_fy + i
        pk = f"FY{y}"
        rv = rev_base * ((1.0 + rev_g) ** i)
        fm = fcf_margins_override[i] if (fcf_margins_override and i < len(fcf_margins_override)) else fcf_margin
        ni = rv * ni_margin
        fcf = rv * fm
        cap = rv * 0.04
        ocf = fcf + cap
        eq = max(5.0, rv * 0.60 * equity_ratio)
        # Convert yi -> mn (*100)
        rev_v[pk] = round(rv * 100.0, 2)
        gp_v[pk] = round(rv * 0.40 * 100.0, 2)
        op_v[pk] = round(rv * (ni_margin + 0.04) * 100.0, 2)
        np_v[pk] = round(ni * 100.0, 2)
        ocf_v[pk] = round(ocf * 100.0, 2)
        cap_v[pk] = round(cap * 100.0, 2)
        eq_v[pk] = round(eq * 100.0, 2)
        fa_v[pk] = round(rv * fixed_assets_ratio * 100.0, 2)
        gw_v[pk] = round(goodwill * 100.0, 2)
        intang_v[pk] = round(intangibles * 100.0, 2)
        cash_v[pk] = round(cash * 100.0, 2)
        debt_v[pk] = round(debt * 100.0, 2)
        tl_v[pk] = round((debt + rv * 0.15) * 100.0, 2)
        ta_v[pk] = round((eq + debt + rv * 0.15) * 100.0, 2)
        ca_v[pk] = round((cash + rv * 0.12) * 100.0, 2)
        cl_v[pk] = round((rv * 0.12 + debt * 0.2) * 100.0, 2)
        ar_v[pk] = round(rv * 0.05 * 100.0, 2)
        inv_v[pk] = round(rv * 0.05 * 100.0, 2)
        sh_v[pk] = round(shares_yi * 100.0, 4)  # shares_mn
        div_v[pk] = round(div_yi * 100.0, 2)
        bb_v[pk] = round(buyback_yi * 100.0, 2)
        int_v[pk] = round(debt * 0.04 * 100.0, 2)

    data_through = f"FY{end_fy}"
    as_of = f"{end_fy + 1}-04-15"
    if interim_q1:
        y_next = end_fy + 1
        data_through = f"FY{y_next}Q1"
        as_of = f"{y_next}-05-10"
        prev_q1 = f"FY{end_fy}Q1"
        cur_q1 = f"FY{y_next}Q1"
        last_rv = rev_v[f"FY{end_fy}"]
        # Prev Q1 = 25% of FY; Cur Q1 = 25% * (1 + rev_g) so TTM steps up by rev_g * 25%
        for mp, base_val in (
            (rev_v, last_rv),
            (op_v, op_v[f"FY{end_fy}"]),
            (np_v, np_v[f"FY{end_fy}"]),
            (ocf_v, ocf_v[f"FY{end_fy}"]),
            (cap_v, cap_v[f"FY{end_fy}"]),
            (div_v, div_v[f"FY{end_fy}"]),
            (bb_v, bb_v[f"FY{end_fy}"]),
            (int_v, int_v[f"FY{end_fy}"]),
        ):
            mp[prev_q1] = round(base_val * 0.25, 2)
            mp[cur_q1] = round(base_val * 0.25 * (1.0 + rev_g), 2)
        for mp in (eq_v, ta_v, tl_v, ca_v, cl_v, cash_v, debt_v, gw_v, intang_v, fa_v, ar_v, inv_v, sh_v):
            mp[cur_q1] = mp[f"FY{end_fy}"]

    _put("operating_revenue", unit_mn, True, rev_v)
    _put("gross_profit", unit_mn, True, gp_v)
    _put("operating_profit", unit_mn, True, op_v)
    _put("parent_net_profit", unit_mn, True, np_v)
    _put("operating_cash_flow", unit_mn, True, ocf_v)
    _put("capital_expenditure", unit_mn, True, cap_v)
    _put("total_equity", unit_mn, False, eq_v)
    _put("total_assets", unit_mn, False, ta_v)
    _put("total_liabilities", unit_mn, False, tl_v)
    _put("current_assets", unit_mn, False, ca_v)
    _put("current_liabilities", unit_mn, False, cl_v)
    _put("cash_and_equivalents", unit_mn, False, cash_v)
    _put("interest_bearing_debt", unit_mn, False, debt_v)
    _put("goodwill", unit_mn, False, gw_v)
    _put("intangible_assets", unit_mn, False, intang_v)
    _put("fixed_assets", unit_mn, False, fa_v)
    _put("accounts_receivable", unit_mn, False, ar_v)
    _put("inventory", unit_mn, False, inv_v)
    _put("total_shares", "shares_mn", False, sh_v)
    _put("dividends_paid", unit_mn, True, div_v)
    _put("buyback_paid", unit_mn, True, bb_v)
    _put("interest_expense", unit_mn, True, int_v)

    qccy = quote_currency or currency
    _put("close", f"{qccy}_ps", False, {data_through: close_px})

    meta = {
        "company": company,
        "code": code,
        "market": market,
        "currency": currency,
        "quote_currency": qccy,
        "data_through": data_through,
        "as_of": as_of,
        "industry": industry,
    }
    ms = {
        "close": {
            "unit": f"{qccy}_ps",
            "freq": "daily",
            "source": "fixture",
            "values": {as_of: close_px},
        }
    }
    if fx_rate is not None and qccy != currency:
        ms["fx_rate"] = {
            "unit": "ratio",
            "freq": "daily",
            "source": "fixture",
            "values": {as_of: fx_rate},
        }
    return {"schema_version": "1.0", "meta": meta, "fields": fields, "market_series": ms}


def test_combs_fcf_screen_parity_buckets_and_dual_currency_hk():
    mod = _load_mod(VAL_SCRIPTS / "combs_fcf_screen.py", "_valuation_skill_combs_fcf_screen")
    v2 = _load_mod(REH_SCRIPTS / "v2_fcf_valuation.py", "_test_v2_fcf_ref")

    # 1) CN Bucket A (cheap strike)
    b_a = _make_bundle(code="sh600001", close_px=40.0, shares_yi=10.0, rev_base=100.0, rev_g=0.10)
    res_a = mod.screen_bundle(b_a, rf_10y=0.03)
    cp_a = mod.bundle_to_v2_checkpoint(b_a, rf_10y=0.03)
    ref_a = v2.evaluate_v2_checkpoint(cp_a, rf_10y=0.03, mode="combs_15x")
    assert res_a["bucket"] == "BUCKET_A_STRIKE"
    assert res_a["qualified"] == ref_a["qualified"]
    assert res_a["red_flags"] == ref_a["red_flags"]
    assert res_a["fair_buy_line_rep"] == pytest.approx(ref_a["fair_buy_line"], abs=1e-3)
    assert res_a["watch_12x_rep"] == pytest.approx(ref_a["v_stay_ps"], abs=1e-3)

    # 2) US Bucket B (good business, price > 15x fair buy line) with Q1 TTM rollover
    b_b = _make_bundle(code="usSYNB", market="us", currency="USD", close_px=150.0, shares_yi=10.0, interim_q1=True)
    res_b = mod.screen_bundle(b_b, rf_10y=0.03)
    assert res_b["bucket"] == "BUCKET_B_WATCH"
    assert res_b["price_to_fair_buy_ratio"] > 1.0
    assert res_b["watch_12x_quote"] < res_b["fair_buy_line_quote"] < 150.0
    assert res_b["cap_15x_quote"] > 0

    # 3) Dual-currency HK: reporting CNY, quote HKD, fx=0.92 (1 HKD = 0.92 CNY)
    b_hk = _make_bundle(
        code="hk00001", market="hk", currency="CNY", quote_currency="HKD",
        close_px=100.0, shares_yi=10.0, fx_rate=0.92,
    )
    res_hk = mod.screen_bundle(b_hk, rf_10y=0.03)
    assert res_hk["fx_rate"] == pytest.approx(0.92, abs=1e-4)
    assert res_hk["fair_buy_line_quote"] == pytest.approx(res_hk["fair_buy_line_rep"] / 0.92, rel=1e-3)


def test_combs_fcf_screen_rejects_insurer_goodwill_sawtooth_under7_and_broken():
    mod = _load_mod(VAL_SCRIPTS / "combs_fcf_screen.py", "_valuation_skill_combs_fcf_screen")

    # Insurer (Managed Health Care / 保险)
    b_ins = _make_bundle(code="usSYNI", market="us", currency="USD", industry="Managed Health Care")
    r_ins = mod.screen_bundle(b_ins, rf_10y=0.03)
    assert r_ins["bucket"] == "REJECTED"
    assert "RED_FINANCIAL_OR_INSURER" in r_ins["red_flags"]

    b_ins_cn = _make_bundle(code="sh600009", industry="医疗保险")
    assert "RED_FINANCIAL_OR_INSURER" in mod.screen_bundle(b_ins_cn, rf_10y=0.03)["red_flags"]

    # Buyback-shrunk net-cash high-ROIC leader spared goodwill/equity false alarm
    b_spare = _make_bundle(
        code="usSYNS", market="us", currency="USD",
        goodwill=60.0, intangibles=10.0, cash=120.0, debt=20.0,
        equity_ratio=0.15, rev_base=100.0, rev_g=0.10, fcf_margin=0.25, ni_margin=0.22,
    )
    r_spare = mod.screen_bundle(b_spare, rf_10y=0.03)
    assert "RED_GOODWILL_BLOAT" not in r_spare["red_flags"]

    # Leveraged goodwill bloat caught
    b_gw = _make_bundle(
        code="usSYNG", market="us", currency="USD",
        goodwill=300.0, intangibles=50.0, cash=5.0, debt=80.0,
        rev_base=100.0, rev_g=0.08, fcf_margin=0.12, ni_margin=0.12,
    )
    r_gw = mod.screen_bundle(b_gw, rf_10y=0.03)
    assert r_gw["bucket"] == "REJECTED"
    assert "RED_GOODWILL_BLOAT" in r_gw["red_flags"]

    # Heavy-asset FCF margin sawtooth caught
    b_saw = _make_bundle(
        code="sh600002", fixed_assets_ratio=0.45,
        fcf_margins_override=[0.12, 0.22, 0.08, 0.19, 0.07, 0.18, 0.09, 0.20, 0.10, 0.18],
    )
    r_saw = mod.screen_bundle(b_saw, rf_10y=0.03)
    assert r_saw["bucket"] == "REJECTED"
    assert "RED_CYCLICAL_OR_BLIND_BOX" in r_saw["red_flags"]

    # Under 7% CAGR caught
    b_slow = _make_bundle(code="sh600003", rev_g=0.02, buyback_yi=0.0)
    r_slow = mod.screen_bundle(b_slow, rf_10y=0.03)
    assert r_slow["bucket"] == "REJECTED"
    assert "RED_COMBS_UNDER_7PCT" in r_slow["red_flags"]

    # Broken moat caught (consecutive negative FCF in latest FY and interim)
    b_brk = _make_bundle(
        code="sh600004",
        fcf_margins_override=[0.18, 0.18, 0.18, 0.18, 0.18, 0.18, 0.18, 0.18, 0.18, -0.05],
    )
    r_brk = mod.screen_bundle(b_brk, rf_10y=0.03)
    assert r_brk["bucket"] == "REJECTED"
    assert r_brk["moat_status"] == "BROKEN"


def test_combs_fcf_screen_invest_db_discovery_and_tracking_sync(tmp_path: Path):
    mod = _load_mod(VAL_SCRIPTS / "combs_fcf_screen.py", "_valuation_skill_combs_fcf_screen")
    db_dir = tmp_path / "invest-db"
    d1 = db_dir / "sh600001" / "bundles"
    d1.mkdir(parents=True)
    (d1 / "FY2024.json").write_text(json.dumps(_make_bundle(code="sh600001", end_fy=2024, close_px=30.0)), encoding="utf-8")
    (d1 / "FY2025.json").write_text(json.dumps(_make_bundle(code="sh600001", end_fy=2025, close_px=35.0)), encoding="utf-8")
    (d1 / "FY2025_manifest.json").write_text(json.dumps({"not": "a bundle"}), encoding="utf-8")

    d2 = db_dir / "usSYNB" / "bundles"
    d2.mkdir(parents=True)
    (d2 / "FY2025.json").write_text(
        json.dumps(_make_bundle(code="usSYNB", company="合成观察科技", market="us", currency="USD", close_px=180.0)),
        encoding="utf-8",
    )

    d3 = db_dir / "sh600008" / "bundles"
    d3.mkdir(parents=True)
    (d3 / "FY2025.json").write_text(
        json.dumps(_make_bundle(code="sh600008", company="冻结公司", close_px=25.0)),
        encoding="utf-8",
    )

    found = mod.discover_invest_db_bundles(db_dir)
    assert len(found) == 3
    assert all("manifest" not in p.name for p in found)
    assert any(p.parent.parent.name == "sh600001" and p.name == "FY2025.json" for p in found)

    tracking_p = tmp_path / "tracking.json"
    init_tracking = {
        "updated_at": "2026-12-01",
        "companies": [
            {
                "ticker": "sh600008", "name": "冻结公司", "market": "A股", "currency": "CNY",
                "tier": "观察", "tracking_enabled": False, "added_at": "2026-11-01",
                "earnings_calendar": {}, "assumptions": [],
            }
        ],
        "items": [],
        "price_lines": [
            {
                "company": "合成复利科技", "ticker": "sh600001", "source_report": "old",
                "enabled": True, "last_checked": "2026-12-01", "last_price": 20.0,
                "lines": [
                    {"action": "合理建仓线(康姆斯上限)", "threshold": 50.0, "status": "triggered", "triggered_at": "2026-12-01", "note": "已触发"},
                ],
            }
        ],
    }
    raw_before = json.dumps(init_tracking, ensure_ascii=False, indent=2)
    tracking_p.write_text(raw_before, encoding="utf-8")

    # Dry-run must NOT touch tracking.json
    proc_dry = subprocess.run(
        [
            sys.executable, str(VAL_SCRIPTS / "combs_fcf_screen.py"),
            "--invest-db", str(db_dir),
            "--tracking-config", str(tracking_p),
            "--rf", "0.03",
            "--json",
        ],
        capture_output=True, text=True,
    )
    assert proc_dry.returncode == 0, proc_dry.stderr
    assert tracking_p.read_text(encoding="utf-8") == raw_before
    dry_payload = json.loads(proc_dry.stdout)
    assert dry_payload["summary"]["bucket_a_count"] == 2
    assert dry_payload["summary"]["bucket_b_count"] == 1
    assert dry_payload["tracking_sync"]["applied"] is False

    # --apply-tracking mutates cleanly while respecting frozen company & monotonic status
    proc_app = subprocess.run(
        [
            sys.executable, str(VAL_SCRIPTS / "combs_fcf_screen.py"),
            "--invest-db", str(db_dir),
            "--tracking-config", str(tracking_p),
            "--sync-buckets", "A",
            "--apply-tracking",
            "--rf", "0.03",
            "--json",
        ],
        capture_output=True, text=True,
    )
    assert proc_app.returncode == 0, proc_app.stderr
    after = json.loads(tracking_p.read_text(encoding="utf-8"))
    comp_map = {c["ticker"]: c for c in after["companies"]}
    assert "sh600001" in comp_map and comp_map["sh600001"]["tier"] == "观察"
    assert comp_map["sh600008"]["tracking_enabled"] is False
    assert "usSYNB" not in comp_map  # Bucket B excluded when sync-buckets=A
    pl_map = {p["ticker"]: p for p in after["price_lines"]}
    assert "sh600008" not in pl_map
    line_map = {ln["action"]: ln for ln in pl_map["sh600001"]["lines"]}
    assert line_map["合理建仓线(康姆斯上限)"]["status"] == "triggered"  # monotonic!
    assert "重仓击球线(康姆斯12x)" in line_map


def test_combs_fcf_screen_shim_and_shared_home_fail_fast(tmp_path: Path):
    val_mod = _load_mod(VAL_SCRIPTS / "combs_fcf_screen.py", "_valuation_skill_combs_fcf_screen")
    shim_mod = _load_mod(R3_SCRIPTS / "combs_fcf_screen.py", "_test_shim_combs_fcf_screen")
    assert shim_mod is val_mod

    bad_shared = tmp_path / "empty_shared"
    bad_shared.mkdir()
    env = dict(os.environ, INVEST_SHARED_HOME=str(bad_shared))
    proc = subprocess.run(
        [sys.executable, str(VAL_SCRIPTS / "combs_fcf_screen.py"), "--help"],
        env=env, capture_output=True, text=True,
    )
    assert proc.returncode != 0
    assert "INVEST_SHARED_HOME" in (proc.stdout + proc.stderr)


def test_combs_fcf_screen_sync_to_ai_desk_dry_run_and_apply():
    mod = _load_mod(VAL_SCRIPTS / "combs_fcf_screen.py", "_valuation_skill_combs_fcf_screen")
    b_a = _make_bundle(code="sh600001", company="合成复利科技", close_px=40.0, shares_yi=10.0)
    b_b = _make_bundle(code="usSYNB", company="合成观察科技", market="us", currency="USD", close_px=150.0, shares_yi=10.0)
    rows = [mod.screen_bundle(b_a, rf_10y=0.03), mod.screen_bundle(b_b, rf_10y=0.03)]

    seen: list[tuple[str, dict]] = []

    class _FakeResp:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return b'{"ok": true}'

    class _FakeOpener:
        def open(self, req, timeout=30):
            seen.append((req.full_url, json.loads(req.data.decode("utf-8"))))
            return _FakeResp()

    dry = mod.sync_to_ai_desk(rows, "http://127.0.0.1:8785/", sync_buckets="A,B", apply=False, opener=_FakeOpener())
    assert dry["applied"] is False
    assert seen == []
    assert set(dry["planned_companies"]) == {"sh600001", "usSYNB"}

    live = mod.sync_to_ai_desk(rows, "http://127.0.0.1:8785/", sync_buckets="A", apply=True, today="2026-12-26", opener=_FakeOpener())
    assert live["applied"] is True
    assert live["synced_count"] == 1
    assert [u for u, _ in seen] == [
        "http://127.0.0.1:8785/api/desk/tracked",
        "http://127.0.0.1:8785/api/desk/tracking/price-lines",
    ]
    assert seen[0][1]["tier"] == "观察"
    assert seen[1][1]["preserve_existing_status"] is True
    assert len(seen[1][1]["lines"]) == 2


def test_combs_fcf_screen_includes_fin_sub_net_lending_and_autodiscovers_manifest(tmp_path: Path):
    """P1-3 回归：随包 manifest.fin_sub_supplemental 存在时，Combs 纳入净拆出资金（拆出-吸存，下限0）；无财司时完全不变。"""
    mod = _load_mod(VAL_SCRIPTS / "combs_fcf_screen.py", "_valuation_skill_combs_fcf_screen")
    b = _make_bundle(code="sh600519", company="合成酒业", close_px=150.0, shares_yi=10.0, cash=20.0, debt=0.0)
    bpath = tmp_path / "bundle.json"
    bpath.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    # 1) Baseline without fin_sub_supplemental
    res_plain = mod.screen_bundle(b, rf_10y=0.03, source_path=str(bpath))
    assert res_plain["fin_sub_net_lending_yi"] is None
    assert res_plain["fin_sub_lending_funds_yi"] is None
    assert res_plain["fin_sub_absorbed_deposits_yi"] is None

    # 2) Explicit fin_sub_supplemental with lending > absorbed (156056.46 - 17272.31 = 138784.15 mn = 1387.84 yi)
    fin_sub = {
        f"FY{y}": {
            "unit": "CNY_mn",
            "lending_funds": 156056.46,
            "absorbed_deposits": 17272.31,
        }
        for y in range(2016, 2026)
    }
    res_adj = mod.screen_bundle(b, rf_10y=0.03, fin_sub_supplemental=fin_sub)
    assert res_adj["fin_sub_net_lending_yi"] == pytest.approx(1387.84, abs=0.05)
    assert res_adj["fin_sub_lending_funds_yi"] == pytest.approx(1560.56, abs=0.05)
    assert res_adj["fin_sub_absorbed_deposits_yi"] == pytest.approx(172.72, abs=0.05)
    assert res_adj["nfa_conserv_yi"] > res_plain["nfa_conserv_yi"] + 1000.0
    assert res_adj["cap_15x_quote"] > res_plain["cap_15x_quote"]
    # Interest deduction keeps e_op_fcf <= plain e_op_fcf
    assert res_adj["e_op_fcf_yi"] < res_plain["e_op_fcf_yi"]

    # 3) Sibling bundle_manifest.json auto-discovery matches explicit call
    mpath = tmp_path / "bundle_manifest.json"
    mpath.write_text(json.dumps({"fin_sub_supplemental": fin_sub}, ensure_ascii=False), encoding="utf-8")
    res_auto = mod.screen_bundle(b, rf_10y=0.03, source_path=str(bpath))
    assert res_auto["nfa_conserv_yi"] == pytest.approx(res_adj["nfa_conserv_yi"], abs=1e-4)
    assert res_auto["cap_15x_quote"] == pytest.approx(res_adj["cap_15x_quote"], abs=1e-4)

    # 4) Clamps at 0.0 when absorbed_deposits > lending_funds
    fin_sub_neg = {"FY2025": {"unit": "CNY_mn", "lending_funds": 1000.0, "absorbed_deposits": 2500.0}}
    res_neg = mod.screen_bundle(b, rf_10y=0.03, fin_sub_supplemental=fin_sub_neg)
    assert res_neg["fin_sub_net_lending_yi"] == 0.0
    assert res_neg["nfa_conserv_yi"] == pytest.approx(res_plain["nfa_conserv_yi"], abs=1e-4)


def test_combs_red_flag_hints_keep_hard_reject_and_emit_diagnostic_cues():
    """P2-2: Structural false-positive red flags stay REJECTED, while adding targeted diagnostic hints."""
    mod = _load_mod(VAL_SCRIPTS / "combs_fcf_screen.py", "_valuation_skill_combs_fcf_screen")

    # 1) Apple-like: high other_receivables (>8% assets) + strong cash conversion (fcf_to_ni >= 0.80)
    b_aapl = _make_bundle(code="usAAPL", company="合成苹果", market="us", currency="USD", fcf_margin=0.20, ni_margin=0.18)
    ta_2025 = b_aapl["fields"]["total_assets"]["values"]["FY2025"]["value"]
    b_aapl["fields"]["other_receivables"] = {
        "unit": "USD_mn",
        "cumulative": False,
        "values": {"FY2025": {"value": round(ta_2025 * 0.10, 2), "source": {"tier": "L1", "provider": "fixture"}}},
    }
    res_aapl = mod.screen_bundle(b_aapl, rf_10y=0.03)
    assert res_aapl["bucket"] == "REJECTED"
    assert "RED_WORKING_CAPITAL_TRAP" in res_aapl["red_flags"]
    assert "非贸易应收" in res_aapl["red_flag_hints"]["RED_WORKING_CAPITAL_TRAP"]

    # 2) Low cash conversion + high other_receivables -> NO non-trade-receivables hint
    b_bad_or = _make_bundle(code="sh600999", company="合成高其他应收", fcf_margin=0.08, ni_margin=0.20)
    ta_bad = b_bad_or["fields"]["total_assets"]["values"]["FY2025"]["value"]
    b_bad_or["fields"]["other_receivables"] = {
        "unit": "CNY_mn",
        "cumulative": False,
        "values": {"FY2025": {"value": round(ta_bad * 0.10, 2), "source": {"tier": "L1", "provider": "fixture"}}},
    }
    res_bad_or = mod.screen_bundle(b_bad_or, rf_10y=0.03)
    assert "RED_WORKING_CAPITAL_TRAP" in res_bad_or["red_flags"]
    assert "RED_WORKING_CAPITAL_TRAP" not in res_bad_or["red_flag_hints"]

    # 3) Tencent-like: steady revenue growth + all positive profit + strong FCF, one-off operating_profit spike triggers cyclical red flag
    b_tce = _make_bundle(code="hk00700", company="合成腾讯", market="hk", currency="CNY", quote_currency="HKD", fx_rate=0.86, rev_g=0.10, fcf_margin=0.22, ni_margin=0.20)
    b_tce["fields"]["operating_profit"]["values"]["FY2021"]["value"] *= 2.4
    res_tce = mod.screen_bundle(b_tce, rf_10y=0.03)
    assert res_tce["bucket"] == "REJECTED"
    assert "RED_CYCLICAL_OR_BLIND_BOX" in res_tce["red_flags"]
    assert "公允价值" in res_tce["red_flag_hints"]["RED_CYCLICAL_OR_BLIND_BOX"]

    # 4) True loss-making cyclical company -> NO fair-value hint
    b_cyc = _make_bundle(code="sh600888", company="合成周期亏损", fcf_margin=0.20, ni_margin=0.18)
    b_cyc["fields"]["parent_net_profit"]["values"]["FY2022"]["value"] = -500.0
    if "net_profit" in b_cyc["fields"]:
        b_cyc["fields"]["net_profit"]["values"]["FY2022"]["value"] = -500.0
    res_cyc = mod.screen_bundle(b_cyc, rf_10y=0.03)
    assert "RED_CYCLICAL_OR_BLIND_BOX" in res_cyc["red_flags"]
    assert "RED_CYCLICAL_OR_BLIND_BOX" not in res_cyc["red_flag_hints"]

    # 5) Clean company -> empty hints dict
    b_clean = _make_bundle(code="sh600001", company="合成净牌")
    res_clean = mod.screen_bundle(b_clean, rf_10y=0.03)
    assert res_clean["red_flag_hints"] == {}
