#!/usr/bin/env python3
"""Pre-2013 shifted stress test & 3-part generalizability evaluator for V2 execution rules.

Zero company/ticker hardcoding, strict worktree self-import isolation.
Never mutates standard v5 caches under `<work_root>/val_backtest/{checkpoints,daily_bars}/`;
pre-2013 shifted US artifacts are stored strictly under `<work_root>/val_backtest/shifted_2011/`.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import statistics
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
REPO_ROOT = SKILL_DIR.parent.parent
VALUATION_SCRIPTS = SKILL_DIR.parent / "valuation" / "scripts"
DATA_PIPELINE_SCRIPTS = SKILL_DIR.parent / "data-pipeline" / "scripts"

for _p in (str(VALUATION_SCRIPTS), str(SCRIPTS_DIR)):
    while _p in sys.path:
        sys.path.remove(_p)
    sys.path.insert(0, _p)

import eval_trade_cadence as etc  # noqa: E402
import pit_us_data  # noqa: E402
import v2_fcf_valuation  # noqa: E402
import val_backtest  # noqa: E402
from schema import resolve_work_root  # noqa: E402

assert str(Path(val_backtest.__file__).resolve()).startswith(str(REPO_ROOT.resolve()))
assert str(Path(v2_fcf_valuation.__file__).resolve()).startswith(str(REPO_ROOT.resolve()))

BASE_CFG = dict(etc.BASELINE_EXEC_CFG)
ARMS: tuple[tuple[str, str, dict[str, Any]], ...] = (
    ("Arm0_Fixed_T1", "原基线：固定财报次日 T+1 收盘检查", dict(BASE_CFG)),
    (
        "Arm1_FirstHit_All",
        "全合格股：每季首个跌入买入区间的交易日收盘买 1 次",
        dict(BASE_CFG, buy_check_stride_days=1, one_buy_per_window=True, intra_quarter_fortress_only=False),
    ),
    (
        "Arm2_FirstHit_Fortress",
        "仅最高档：最高档季内等首个买点买 1 次，普通股维持 T+1",
        dict(BASE_CFG, buy_check_stride_days=1, one_buy_per_window=True, intra_quarter_fortress_only=True),
    ),
    (
        "Arm3_FirstHit_Fortress_SlowSell",
        "仅最高档 + 半年慢止盈：Arm2 叠加 126 日冷却与 1.0~1.6 倍阶梯",
        dict(
            BASE_CFG,
            buy_check_stride_days=1,
            one_buy_per_window=True,
            intra_quarter_fortress_only=True,
            sell_cooldown_days=126,
            sell_ladder_mults=[1.0, 1.2, 1.4, 1.6],
        ),
    ),
)

COOLDOWN_GRID = (90, 126, 160)
LADDER_GRID: tuple[tuple[str, list[float]], ...] = (
    ("1.00-1.45", [1.0, 1.15, 1.30, 1.45]),
    ("1.00-1.60", [1.0, 1.20, 1.40, 1.60]),
    ("1.00-1.75", [1.0, 1.25, 1.50, 1.75]),
)
BUY_MULT_GRID = (0.90, 0.95, 1.00, 1.05, 1.10)


def _geo(vals: list[float]) -> float:
    pos = [max(1e-6, float(v)) for v in vals]
    return math.exp(sum(math.log(v) for v in pos) / len(pos)) if pos else 1.0


def _load_us_rates_multi(
    years: list[int],
    search_dirs: list[Path],
    fetch_dir: Path,
) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    fetch_dir.mkdir(parents=True, exist_ok=True)
    pts_10y: dict[str, float] = {}
    pts_3m: dict[str, float] = {}
    for yr in years:
        csv_path: Path | None = None
        for sd in search_dirs:
            cand = sd / f"{yr}.csv"
            if cand.is_file() and cand.stat().st_size > 100:
                csv_path = cand
                break
        if csv_path is None:
            csv_path = pit_us_data.fetch_treasury_10y_csv(yr, fetch_dir)
        reader = csv.DictReader(io.StringIO(csv_path.read_text(encoding="utf-8-sig")))
        for row in reader:
            d_raw = (row.get("Date") or "").strip()
            if not d_raw:
                continue
            try:
                iso = datetime.strptime(d_raw, "%m/%d/%Y").strftime("%Y-%m-%d")
            except ValueError:
                continue
            y10_raw = (row.get("10 Yr") or "").strip()
            if y10_raw:
                try:
                    pts_10y[iso] = float(y10_raw) / 100.0
                except ValueError:
                    pass
            y3m_raw = (row.get("3 Mo") or row.get("1 Mo") or row.get("6 Mo") or "").strip()
            if y3m_raw:
                try:
                    pts_3m[iso] = float(y3m_raw) / 100.0
                except ValueError:
                    pass
    return sorted(pts_10y.items(), key=lambda x: x[0]), sorted(pts_3m.items(), key=lambda x: x[0])


def build_or_load_shifted_us(
    *,
    work_root: Path,
    shift_start: str,
    end_date: str = "2025-12-31",
) -> tuple[dict[str, Any], dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]], dict[str, Any]]:
    if str(DATA_PIPELINE_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(DATA_PIPELINE_SCRIPTS))
    from providers.sec_xbrl import BALANCE_SPECS, SecXbrlProvider  # noqa: E402
    from providers.sina_us_kline import SinaUsKline  # noqa: E402
    from core.config import load_config  # noqa: E402

    base_reg = val_backtest.load_backtest_registry(etc.DEFAULT_US_REG)
    bt_root = work_root / "val_backtest"
    cal_root = work_root / "val_calibration"
    shift_root = bt_root / f"shifted_{shift_start[:4]}"
    for d in ("treasury_csv", "yahoo_cache", "sina_kline_cache", "checkpoints", "daily_bars"):
        (shift_root / d).mkdir(parents=True, exist_ok=True)

    shifted_uni: list[dict[str, Any]] = []
    for row in base_reg["universe"]:
        r2 = dict(row)
        orig_s = str(row["start_date"])
        # Keep post-2013 spin-offs/mergers at their original start_date (no ticker hardcoding).
        if orig_s <= "2013-01-15":
            r2["start_date"] = min(orig_s, shift_start)
        shifted_uni.append(r2)
    shifted_reg = dict(base_reg, universe=shifted_uni, end_date=end_date)

    end_dt = date.fromisoformat(end_date[:10])
    min_start_yr = min(int(str(r["start_date"])[:4]) for r in shifted_uni)
    fetch_start_yr = min_start_yr - 1
    p1_ts = int(datetime(fetch_start_yr, 1, 1, tzinfo=timezone.utc).timestamp())
    p2_ts = int(datetime(end_dt.year, end_dt.month, end_dt.day, tzinfo=timezone.utc).timestamp()) + 5 * 86400
    sina_fresh_cutoff = date.fromordinal(end_dt.toordinal() - 5).isoformat()

    us10y_pts, us3m_pts = _load_us_rates_multi(
        list(range(fetch_start_yr, end_dt.year + 1)),
        [shift_root / "treasury_csv", cal_root / "treasury_csv", bt_root / "treasury_csv"],
        shift_root / "treasury_csv",
    )
    sp_raw = val_backtest._fetch_yahoo_chart(
        "^SP500TR", shift_root / "yahoo_cache" / "SP500TR.json", p1=p1_ts, p2=p2_ts
    )
    sp_rows, _ = val_backtest._parse_yahoo_series(sp_raw)

    cfg = load_config()
    sec = SecXbrlProvider(cfg)
    sina = SinaUsKline()
    bal_tags = {name: tags for name, _uk, tags in BALANCE_SPECS}

    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}
    audit_rows: list[dict[str, Any]] = []
    for row in shifted_uni:
        sym = str(row["symbol"])
        ticker = sym[2:]
        start_d = str(row["start_date"])
        bp = shift_root / "daily_bars" / f"{sym}.json"
        cp_p = shift_root / "checkpoints" / f"{sym}.json"

        bars: list[dict[str, Any]] | None = None
        cps: list[dict[str, Any]] | None = None
        bar_audit: dict[str, Any] = {}
        if bp.is_file() and bp.stat().st_size > 100 and cp_p.is_file() and cp_p.stat().st_size > 100:
            b_obj = json.loads(bp.read_text(encoding="utf-8"))
            c_obj = json.loads(cp_p.read_text(encoding="utf-8"))
            if isinstance(c_obj, dict) and c_obj.get("schema_version") == val_backtest.CHECKPOINT_SCHEMA_VERSION:
                bars = b_obj["bars"]
                bar_audit = b_obj.get("audit") or {}
                cps = c_obj["checkpoints"]

        if bars is None or cps is None:
            # 1. Reuse existing SEC companyfacts strictly read-only.
            cal_xp = cal_root / "xbrl_cache" / f"{sym}_companyfacts.json"
            bt_xp = bt_root / "xbrl_cache" / f"{sym}_companyfacts.json"
            if cal_xp.is_file() and cal_xp.stat().st_size > 1000:
                xp = cal_xp
            elif bt_xp.is_file() and bt_xp.stat().st_size > 1000:
                xp = bt_xp
            else:
                raise FileNotFoundError(f"Missing cached SEC companyfacts for {sym}")

            # 2. Sina unadjusted kline (reuse val_calibration cache if it covers pre-2010/2010-01-15 & end_date).
            sina_bars: list[dict[str, Any]] = []
            cal_kp = cal_root / "kline_cache" / f"{sym}.json"
            sh_kp = shift_root / "sina_kline_cache" / f"{sym}.json"
            need_start = f"{fetch_start_yr}-01-15"
            for kp in (cal_kp, sh_kp):
                if kp.is_file() and kp.stat().st_size > 100:
                    cand = json.loads(kp.read_text(encoding="utf-8"))
                    if (
                        cand
                        and str(cand[0].get("date") or "") <= need_start
                        and str(cand[-1].get("date") or "") >= sina_fresh_cutoff
                    ):
                        sina_bars = cand
                        break
            if not sina_bars:
                env = sina.fetch("kline", sym, start=f"{fetch_start_yr}-01-01", end=end_date, fq="none")
                sina_bars = sorted(
                    [dict(b) for b in ((env.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")],
                    key=lambda x: str(x["date"]),
                )
                sh_kp.write_text(json.dumps(sina_bars, ensure_ascii=False), encoding="utf-8")
                time.sleep(0.15)

            # 3. Yahoo chart (total return adjclose + splits from fetch_start_yr).
            y_raw = val_backtest._fetch_yahoo_chart(
                ticker, shift_root / "yahoo_cache" / f"{ticker}.json", p1=p1_ts, p2=p2_ts
            )
            y_rows, splits = val_backtest._parse_yahoo_series(y_raw)

            # 4. Merge daily bars into shifted_root only.
            bars, bar_audit = val_backtest._merge_daily_bars(
                y_rows, splits, sina_bars, sp_rows, us10y_pts, us3m_pts=us3m_pts, end_date=end_date
            )
            bp.write_text(json.dumps({"bars": bars, "audit": bar_audit}, ensure_ascii=False), encoding="utf-8")

            # 5. Extract PIT checkpoints into shifted_root only.
            cps = val_backtest._extract_checkpoints_for_symbol(
                sym,
                xp,
                sec,
                bal_tags,
                us10y_pts,
                start_date=start_d,
                end_date=end_date,
                splits_by_date=splits,
            )
            cp_p.write_text(
                json.dumps(
                    {"schema_version": val_backtest.CHECKPOINT_SCHEMA_VERSION, "checkpoints": cps},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

        data_map[sym] = (bars, cps)
        audit_rows.append({
            "symbol": sym,
            "group": row["group"],
            "start_date_req": start_d,
            "first_bar": bars[0]["date"] if bars else None,
            "first_cp": cps[0]["filed_date"] if cps else None,
            "checkpoints": len(cps),
            **bar_audit,
        })

    meta = {
        "shift_root": str(shift_root),
        "shift_start": shift_start,
        "end_date": end_date,
        "us10y_points": len(us10y_pts),
        "us3m_points": len(us3m_pts),
        "us10y_range": [us10y_pts[0][0], us10y_pts[-1][0]] if us10y_pts else [],
        "sp500_range": [sp_rows[0]["date"], sp_rows[-1]["date"]] if sp_rows else [],
        "symbols": audit_rows,
    }
    (shift_root / "fetch_summary.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return shifted_reg, data_map, meta


def _eval_subset(
    rows: list[dict[str, Any]],
    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    v2_mode: str,
    exec_cfg: dict[str, Any],
) -> dict[str, Any]:
    results = [
        val_backtest.simulate_single_stock_v2(
            r, data_map[str(r["symbol"])][0], data_map[str(r["symbol"])][1], v2_mode=v2_mode, exec_cfg=exec_cfg
        )
        for r in rows
    ]
    groups = {
        g: {
            "mode_a": val_backtest._summarize_group([r for r in results if r["group"] == g], "mode_a"),
            "mode_b": val_backtest._summarize_group([r for r in results if r["group"] == g], "mode_b"),
        }
        for g in ("A_quality", "B_cyclical", "C_value_trap")
    }
    return {
        "total_data_leaks": sum(int(r["data_leaks"]) for r in results),
        "groups": groups,
        "results": results,
    }


def _compute_cohort_score(ev_cand: dict[str, Any], ev_base: dict[str, Any]) -> dict[str, float]:
    a_res = [r for r in ev_cand["results"] if r["group"] == "A_quality"]
    if not a_res:
        return {"geo_a": 1.0, "geo_b": 1.0, "raw_geo": 1.0, "mdd_ab": 0.0, "penalty": 0.0, "score": 1.0}
    return etc.compute_train_score(ev_cand, ev_base)


def run_focus_timeline(
    reg: dict[str, Any],
    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    focus_symbol: str,
    start_dates: list[str],
    end_date: str,
) -> dict[str, Any]:
    row = next((r for r in reg["universe"] if str(r["symbol"]) == focus_symbol), None)
    if row is None:
        raise ValueError(f"Focus symbol {focus_symbol!r} not found in US registry")
    bars, cps = data_map[focus_symbol]
    dates = [str(b["date"])[:10] for b in bars]
    split_prefix = val_backtest._build_split_prefix(bars)
    by_idx, _ = val_backtest._map_filing_decision_dates(dates, cps)

    # Filing-by-filing diagnostic timeline through end of 2016
    timeline: list[dict[str, Any]] = []
    for idx in sorted(by_idx.keys()):
        d_str = dates[idx]
        if d_str > "2016-12-31":
            break
        cp = by_idx[idx]
        split_since = val_backtest._split_mult_between(dates, split_prefix, str(cp["filed_date"])[:10], idx)
        cp_eval, _ = val_backtest._scale_checkpoint_for_splits(cp, split_since)
        rf = float(bars[idx].get("rf_10y") or cp.get("rf_10y") or 0.03)
        unadj = float(bars[idx]["unadj_close"])
        ev_dcf = v2_fcf_valuation.evaluate_v2_checkpoint(cp_eval, rf_10y=rf, mode="dcf")
        ev_cmb = v2_fcf_valuation.evaluate_v2_checkpoint(cp_eval, rf_10y=rf, mode="combs_15x")
        timeline.append({
            "t1_date": d_str,
            "filed_date": cp["filed_date"],
            "period_end": cp.get("period_end"),
            "t1_unadj": round(unadj, 2),
            "rf_10y": round(rf, 4),
            "qualified": bool(ev_dcf["qualified"]),
            "quality_tier": ev_dcf["quality_tier"],
            "moat_status": ev_dcf["moat_status"],
            "red_flags": ev_dcf["red_flags"],
            "dcf_fair": round(ev_dcf["fair_buy_line"], 2) if ev_dcf.get("fair_buy_line") is not None else None,
            "dcf_heavy": round(ev_dcf["heavy_buy_line"], 2) if ev_dcf.get("heavy_buy_line") is not None else None,
            "cmb_fair": round(ev_cmb["fair_buy_line"], 2) if ev_cmb.get("fair_buy_line") is not None else None,
            "cmb_heavy": round(ev_cmb["heavy_buy_line"], 2) if ev_cmb.get("heavy_buy_line") is not None else None,
        })

    by_mode: dict[str, Any] = {}
    total_leaks = 0
    for v2_mode in ("dcf", "combs_15x"):
        entries: dict[str, Any] = {}
        for sd in start_dates:
            sub_bars, sub_cps, _ = val_backtest.slice_cohort_window(bars, cps, start_date=sd, end_date=end_date)
            arm_out: dict[str, Any] = {}
            for arm_name, _, arm_cfg in ARMS:
                res = val_backtest.simulate_single_stock_v2(row, sub_bars, sub_cps, v2_mode=v2_mode, exec_cfg=arm_cfg)
                total_leaks += int(res["data_leaks"])
                arm_out[arm_name] = {
                    "start_date": res["start_date"],
                    "end_date": res["end_date"],
                    "tier1_final_nav": res["tier1_final_nav"],
                    "tbill_final_nav": res["tbill_final_nav"],
                    "tier2_final_nav": res["tier2_final_nav"],
                    "stock_bh_final_nav": res["stock_bh_final_nav"],
                    "gate0_pass_filings": res["gate0_pass_filings"],
                    "gate0_red_filings": res["gate0_red_filings"],
                    "fortress_filings": res["fortress_filings"],
                    "moat_broken_exits": res["moat_broken_exits"],
                    "primary_red_flag": res["primary_red_flag"],
                    "mode_a": {k: res["mode_a"][k] for k in (
                        "final_nav", "cagr", "max_drawdown", "max_deployed_pct", "final_bullets_pct",
                        "buy_events", "delayed_buy_events", "sell_events", "first_buy_date",
                        "first_full_date", "filings_to_full", "trades",
                    )},
                    "mode_b": {k: res["mode_b"][k] for k in (
                        "final_nav", "cagr", "max_drawdown", "max_deployed_pct", "final_bullets_pct",
                        "buy_events", "delayed_buy_events", "sell_events", "first_buy_date",
                        "first_full_date", "filings_to_full", "trades",
                    )},
                }
            entries[sd] = arm_out
        by_mode[v2_mode] = entries

    # Compare all US C_value_trap & B_cyclical stocks at 2011-01-01 vs 2013-01-01 (dcf & combs_15x)
    peers: dict[str, Any] = {}
    for v2_mode in ("dcf", "combs_15x"):
        rows_out = []
        for r in reg["universe"]:
            if r["group"] not in ("C_value_trap", "B_cyclical"):
                continue
            sym = str(r["symbol"])
            b, c = data_map[sym]
            sd_map = {}
            for sd in ("2011-01-01", "2013-01-01"):
                sb, sc, is_act = val_backtest.slice_cohort_window(b, c, start_date=sd, end_date=end_date)
                if not is_act:
                    sd_map[sd] = {"active": False}
                    continue
                ao = {}
                for arm_name, _, arm_cfg in ARMS:
                    res = val_backtest.simulate_single_stock_v2(r, sb, sc, v2_mode=v2_mode, exec_cfg=arm_cfg)
                    total_leaks += int(res["data_leaks"])
                    ao[arm_name] = {
                        "a_nav": res["mode_a"]["final_nav"],
                        "b_nav": res["mode_b"]["final_nav"],
                        "a_mdd": res["mode_a"]["max_drawdown"],
                        "b_mdd": res["mode_b"]["max_drawdown"],
                        "a_dep": res["mode_a"]["max_deployed_pct"],
                        "a_buys": res["mode_a"]["buy_events"],
                        "moat_exits": res["moat_broken_exits"],
                        "bh_nav": res["stock_bh_final_nav"],
                        "t1_nav": res["tier1_final_nav"],
                        "t2_nav": res["tier2_final_nav"],
                    }
                sd_map[sd] = {"active": True, "arms": ao}
            rows_out.append({"symbol": sym, "group": r["group"], "starts": sd_map})
        peers[v2_mode] = rows_out

    return {
        "focus_symbol": focus_symbol,
        "total_data_leaks": total_leaks,
        "timeline_thru_2016": timeline,
        "start_dates": start_dates,
        "by_mode": by_mode,
        "bc_peers_2011_vs_2013": peers,
    }


def run_rolling_cohorts(
    reg: dict[str, Any],
    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    years: list[int],
    end_date: str,
    v2_mode: str,
    active_only: bool,
) -> dict[str, Any]:
    total_leaks = 0
    cohorts: dict[str, Any] = {}
    for yr in years:
        sd = f"{yr}-01-01"
        sub_rows: list[dict[str, Any]] = []
        sub_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}
        for r in reg["universe"]:
            sym = str(r["symbol"])
            sb, sc, is_act = val_backtest.slice_cohort_window(
                data_map[sym][0], data_map[sym][1], start_date=sd, end_date=end_date
            )
            if not sc:
                continue
            if active_only and not is_act:
                continue
            sub_rows.append(r)
            sub_map[sym] = (sb, sc)
        if not sub_rows:
            continue
        arm_evs: dict[str, Any] = {}
        for arm_name, _, arm_cfg in ARMS:
            ev = _eval_subset(sub_rows, sub_map, v2_mode=v2_mode, exec_cfg=arm_cfg)
            total_leaks += int(ev["total_data_leaks"])
            arm_evs[arm_name] = ev
        base_ev = arm_evs["Arm0_Fixed_T1"]
        scores = {an: _compute_cohort_score(ae, base_ev) for an, ae in arm_evs.items()}
        grp_counts = {
            g: sum(1 for r in sub_rows if r["group"] == g)
            for g in ("A_quality", "B_cyclical", "C_value_trap")
        }
        arm_summary: dict[str, Any] = {}
        for an, ae in arm_evs.items():
            a_g = ae["groups"]["A_quality"]
            b_g = ae["groups"]["B_cyclical"]
            c_g = ae["groups"]["C_value_trap"]
            arm_summary[an] = {
                "score": scores[an]["score"],
                "geo_a": scores[an]["geo_a"],
                "geo_b": scores[an]["geo_b"],
                "raw_geo": scores[an]["raw_geo"],
                "mdd_ab": scores[an]["mdd_ab"],
                "a_win_t1_a": a_g["mode_a"].get("win_tier1", 0) if a_g["mode_a"] else 0,
                "a_win_t2_a": a_g["mode_a"].get("win_tier2", 0) if a_g["mode_a"] else 0,
                "a_win_t1_b": a_g["mode_b"].get("win_tier1", 0) if a_g["mode_b"] else 0,
                "a_win_t2_b": a_g["mode_b"].get("win_tier2", 0) if a_g["mode_b"] else 0,
                "a_n": a_g["mode_a"].get("n", 0) if a_g["mode_a"] else 0,
                "b_avg_mdd_a": b_g["mode_a"].get("avg_mdd", 0.0) if b_g["mode_a"] else 0.0,
                "b_worst_mdd_a": b_g["mode_a"].get("worst_stock_mdd", 0.0) if b_g["mode_a"] else 0.0,
                "c_avg_mdd_a": c_g["mode_a"].get("avg_mdd", 0.0) if c_g["mode_a"] else 0.0,
                "c_worst_mdd_a": c_g["mode_a"].get("worst_stock_mdd", 0.0) if c_g["mode_a"] else 0.0,
                "c_avg_mdd_b": c_g["mode_b"].get("avg_mdd", 0.0) if c_g["mode_b"] else 0.0,
                "c_worst_mdd_b": c_g["mode_b"].get("worst_stock_mdd", 0.0) if c_g["mode_b"] else 0.0,
                "c_avg_nav_a": c_g["mode_a"].get("avg_nav", 1.0) if c_g["mode_a"] else 1.0,
                "c_avg_nav_b": c_g["mode_b"].get("avg_nav", 1.0) if c_g["mode_b"] else 1.0,
            }
        cohorts[str(yr)] = {"n_total": len(sub_rows), "group_counts": grp_counts, "arms": arm_summary}

    # Aggregate across cohorts
    agg: dict[str, Any] = {}
    yr_keys = sorted(cohorts.keys())
    n_c = len(yr_keys)
    for an, _, _ in ARMS:
        sc_vals = [cohorts[y]["arms"][an]["score"] for y in yr_keys]
        ga_vals = [cohorts[y]["arms"][an]["geo_a"] for y in yr_keys]
        gb_vals = [cohorts[y]["arms"][an]["geo_b"] for y in yr_keys]
        rg_vals = [cohorts[y]["arms"][an]["raw_geo"] for y in yr_keys]
        d_sc = [cohorts[y]["arms"][an]["score"] - cohorts[y]["arms"]["Arm0_Fixed_T1"]["score"] for y in yr_keys]
        d_rg = [cohorts[y]["arms"][an]["raw_geo"] - cohorts[y]["arms"]["Arm0_Fixed_T1"]["raw_geo"] for y in yr_keys]
        c_mdd_a = [cohorts[y]["arms"][an]["c_avg_mdd_a"] for y in yr_keys]
        c_wmdd_a = [cohorts[y]["arms"][an]["c_worst_mdd_a"] for y in yr_keys]
        b_wmdd_a = [cohorts[y]["arms"][an]["b_worst_mdd_a"] for y in yr_keys]
        agg[an] = {
            "cohorts": n_c,
            "beat_arm0_score_count": sum(1 for x in d_sc if x > 1e-6),
            "tie_arm0_score_count": sum(1 for x in d_sc if abs(x) <= 1e-6),
            "lose_arm0_score_count": sum(1 for x in d_sc if x < -1e-6),
            "beat_arm0_geo_count": sum(1 for x in d_rg if x > 1e-6),
            "mean_score": round(statistics.mean(sc_vals), 4),
            "median_score": round(statistics.median(sc_vals), 4),
            "min_score": round(min(sc_vals), 4),
            "std_score": round(statistics.stdev(sc_vals), 4) if n_c >= 2 else 0.0,
            "mean_delta_score_vs_arm0": round(statistics.mean(d_sc), 4),
            "min_delta_score_vs_arm0": round(min(d_sc), 4),
            "max_delta_score_vs_arm0": round(max(d_sc), 4),
            "mean_geo_a": round(statistics.mean(ga_vals), 4),
            "mean_geo_b": round(statistics.mean(gb_vals), 4),
            "mean_raw_geo": round(statistics.mean(rg_vals), 4),
            "min_raw_geo": round(min(rg_vals), 4),
            "mean_c_avg_mdd_a": round(statistics.mean(c_mdd_a), 4),
            "worst_c_stock_mdd_a": round(min(c_wmdd_a), 4),
            "worst_b_stock_mdd_a": round(min(b_wmdd_a), 4),
            "mean_a_win_t1_b_rate": round(
                sum(cohorts[y]["arms"][an]["a_win_t1_b"] for y in yr_keys)
                / max(1, sum(cohorts[y]["arms"][an]["a_n"] for y in yr_keys)),
                4,
            ),
            "mean_a_win_t2_b_rate": round(
                sum(cohorts[y]["arms"][an]["a_win_t2_b"] for y in yr_keys)
                / max(1, sum(cohorts[y]["arms"][an]["a_n"] for y in yr_keys)),
                4,
            ),
        }
    return {
        "v2_mode": v2_mode,
        "active_only": active_only,
        "total_data_leaks": total_leaks,
        "aggregate": agg,
        "cohorts": cohorts,
    }


def run_plateau_test(
    reg: dict[str, Any],
    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    v2_mode: str = "dcf",
    start_filter: str | None = None,
    end_date: str = "2025-12-31",
) -> dict[str, Any]:
    if start_filter:
        rows = []
        dmap = {}
        for r in reg["universe"]:
            sym = str(r["symbol"])
            sb, sc, is_act = val_backtest.slice_cohort_window(
                data_map[sym][0], data_map[sym][1], start_date=start_filter, end_date=end_date
            )
            if not is_act:
                continue
            rows.append(r)
            dmap[sym] = (sb, sc)
    else:
        rows = list(reg["universe"])
        dmap = data_map

    total_leaks = 0
    base_ev = _eval_subset(rows, dmap, v2_mode=v2_mode, exec_cfg=ARMS[0][2])
    total_leaks += int(base_ev["total_data_leaks"])
    base_c_mdd_a = abs(float(base_ev["groups"]["C_value_trap"]["mode_a"]["avg_mdd"]))

    def _pt(cfg: dict[str, Any]) -> dict[str, Any]:
        nonlocal total_leaks
        ev = _eval_subset(rows, dmap, v2_mode=v2_mode, exec_cfg=cfg)
        total_leaks += int(ev["total_data_leaks"])
        sc = _compute_cohort_score(ev, base_ev)
        c_mdd_a = abs(float(ev["groups"]["C_value_trap"]["mode_a"]["avg_mdd"]))
        return {
            "score": sc["score"],
            "raw_geo": sc["raw_geo"],
            "mdd_ab": sc["mdd_ab"],
            "c_avg_mdd_a": round(-c_mdd_a, 4),
            "c_guard_ok": c_mdd_a <= base_c_mdd_a + 0.02,
        }

    buy_mult_arm2: dict[str, Any] = {}
    buy_mult_arm3: dict[str, Any] = {}
    for m in BUY_MULT_GRID:
        buy_mult_arm2[f"{m:.2f}"] = _pt(dict(ARMS[2][2], buy_line_mult=m))
        buy_mult_arm3[f"{m:.2f}"] = _pt(dict(ARMS[3][2], buy_line_mult=m))

    sell_grid: dict[str, Any] = {}
    for cd in COOLDOWN_GRID:
        for lad_lbl, lad in LADDER_GRID:
            sell_grid[f"cd{cd}_{lad_lbl}"] = _pt(dict(ARMS[3][2], sell_cooldown_days=cd, sell_ladder_mults=lad))

    base_sc = _compute_cohort_score(base_ev, base_ev)["score"]
    arm2_center = buy_mult_arm2["1.00"]["score"]
    arm3_center = buy_mult_arm3["1.00"]["score"]
    sell_scores = [v["score"] for v in sell_grid.values()]
    buy2_scores = [v["score"] for v in buy_mult_arm2.values()]
    buy3_scores = [v["score"] for v in buy_mult_arm3.values()]
    return {
        "v2_mode": v2_mode,
        "start_filter": start_filter,
        "active_n": len(rows),
        "total_data_leaks": total_leaks,
        "arm0_score": base_sc,
        "buy_mult_arm2": buy_mult_arm2,
        "buy_mult_arm3": buy_mult_arm3,
        "sell_grid_arm3": sell_grid,
        "summary": {
            "arm2_buy_min_over_center": round(min(buy2_scores) / arm2_center, 4) if arm2_center > 0 else 0.0,
            "arm3_buy_min_over_center": round(min(buy3_scores) / arm3_center, 4) if arm3_center > 0 else 0.0,
            "arm3_sell_min_over_center": round(min(sell_scores) / arm3_center, 4) if arm3_center > 0 else 0.0,
            "arm3_sell_beats_arm0_count": sum(1 for s in sell_scores if s > base_sc),
            "arm3_sell_grid_n": len(sell_scores),
            "arm3_sell_c_guard_pass": sum(1 for v in sell_grid.values() if v["c_guard_ok"]),
        },
    }


def _render_report(payload: dict[str, Any]) -> str:
    focus = payload["focus"]
    sym = focus["focus_symbol"]
    lines = [
        f"# 策略泛用性与 `{sym}` 起点前移两年（`{payload['shift_start']}`）压力测试报告（`strategy_generalizability_v1`）",
        "",
        f"- **生成时间**：`{datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}`",
        f"- **零前视审计**：全实验（前移样本 + 滚动起点队列 + 参数微扰）总泄密数 = `{payload['total_data_leaks']}`。",
        "- **四臂定义**：`Arm0_Fixed_T1`（固定财报次日 T+1）｜`Arm1_FirstHit_All`（全合格股每季首次触线买 1 次）｜`Arm2_FirstHit_Fortress`（仅最高档季内等首个买点）｜`Arm3_FirstHit_Fortress_SlowSell`（`Arm2` + 126 日卖出冷却 + `1.0~1.6×` 阶梯）。",
        "",
        f"## 一、核心验证：`{sym}` 起点从 `2013-01-01` 前移至 `{payload['shift_start']}`",
        "",
        f"### 1.1 `{sym}` 2011–2016 逐期质量档位与估值线演变（PIT）",
        "",
        "| 财报 T+1 | 披露日 | 报告期末 | 不复权价 | 10Y利率 | 档位 / 护城河 | 红灯标记 | `V2_FCF` 合理/重仓 | `15×FCF` 合理/重仓 |",
        "|---|---|---|---:|---:|---|---|---|---|",
    ]
    for r in focus["timeline_thru_2016"]:
        dcf_s = f"{r['dcf_fair']:.2f} / {r['dcf_heavy']:.2f}" if r["dcf_fair"] is not None else "—"
        cmb_s = f"{r['cmb_fair']:.2f} / {r['cmb_heavy']:.2f}" if r["cmb_fair"] is not None else "—"
        flgs = ", ".join(r["red_flags"]) if r["red_flags"] else "—"
        lines.append(
            f"| {r['t1_date']} | {r['filed_date']} | {r['period_end']} | {r['t1_unadj']:.2f} | {r['rf_10y']:.2%} | "
            f"{r['quality_tier']} / {r['moat_status']} | `{flgs}` | {dcf_s} | {cmb_s} |"
        )

    for mode_k, mode_lbl in (("dcf", "自由现金流折现（`V2_FCF`）"), ("combs_15x", "15倍自由现金流（`V2_Combs15x`）")):
        lines.extend([
            "",
            f"### 1.2 `{sym}` 多起点（`2011..2015`）对比 · {mode_lbl}",
            "",
            "| 起点 | 实验臂 | A终值/回撤 | B终值/回撤 | 最高仓位(A) | 买次/延后(A) | 首买 / 满仓 | 护城河破损退出 | 同期短债/T1/T2/持股 |",
            "|---|---|---|---|---:|---|---|---:|---|",
        ])
        for sd in focus["start_dates"]:
            for an, _, _ in ARMS:
                x = focus["by_mode"][mode_k][sd][an]
                ma, mb = x["mode_a"], x["mode_b"]
                lines.append(
                    f"| `{sd}` | `{an}` | {ma['final_nav']:.2f} / {ma['max_drawdown']:.1%} | "
                    f"{mb['final_nav']:.2f} / {mb['max_drawdown']:.1%} | {ma['max_deployed_pct']:.1f}% | "
                    f"{ma['buy_events']}/{ma['delayed_buy_events']} | "
                    f"{ma['first_buy_date'] or '—'} / {ma['first_full_date'] or '—'} | "
                    f"{x['moat_broken_exits']} | "
                    f"{x['tbill_final_nav']:.2f}/{x['tier1_final_nav']:.2f}/{x['tier2_final_nav']:.2f}/{x['stock_bh_final_nav']:.2f} |"
                )
        lines.extend([
            "",
            f"### 1.3 `{sym}` `2011-01-01` vs `2013-01-01` Mode A 关键成交明细（{mode_lbl}）",
            "",
        ])
        for sd in ("2011-01-01", "2013-01-01"):
            for an in ("Arm0_Fixed_T1", "Arm1_FirstHit_All", "Arm2_FirstHit_Fortress"):
                trs = focus["by_mode"][mode_k][sd][an]["mode_a"]["trades"]
                tr_s = "；".join(
                    f"{t['date']} {t['side']} @{t['price']:.2f}" + (f" ({t['bullets']:.1f}份)" if "bullets" in t else "")
                    for t in trs
                )
                lines.append(f"- `{sd}` · `{an}`：{tr_s or '无交易'}")

        lines.extend([
            "",
            f"### 1.4 全部美股 B/C 组股票 `2011-01-01` vs `2013-01-01` 对照（{mode_lbl}）",
            "",
            "| 分组 | 代码 | 起点 | `Arm0` A/回撤(仓) | `Arm1` A/回撤(仓) | `Arm2` A/回撤(仓) | `Arm3` B/回撤 | 退出次 | 持股/T1/T2 |",
            "|---|---|---|---|---|---|---|---|---|",
        ])
        for p in focus["bc_peers_2011_vs_2013"][mode_k]:
            for sd in ("2011-01-01", "2013-01-01"):
                s_obj = p["starts"][sd]
                if not s_obj["active"]:
                    lines.append(f"| {p['group'][0]} | `{p['symbol']}` | `{sd}` | 未上市/未合入 | — | — | — | — | — |")
                    continue
                ao = s_obj["arms"]
                a0, a1, a2, a3 = ao["Arm0_Fixed_T1"], ao["Arm1_FirstHit_All"], ao["Arm2_FirstHit_Fortress"], ao["Arm3_FirstHit_Fortress_SlowSell"]
                lines.append(
                    f"| {p['group'][0]} | `{p['symbol']}` | `{sd}` | "
                    f"{a0['a_nav']:.2f}/{a0['a_mdd']:.1%}({a0['a_dep']:.0f}%) | "
                    f"{a1['a_nav']:.2f}/{a1['a_mdd']:.1%}({a1['a_dep']:.0f}%) | "
                    f"{a2['a_nav']:.2f}/{a2['a_mdd']:.1%}({a2['a_dep']:.0f}%) | "
                    f"{a3['b_nav']:.2f}/{a3['b_mdd']:.1%} | {a2['moat_exits']} | "
                    f"{a0['bh_nav']:.2f}/{a0['t1_nav']:.2f}/{a0['t2_nav']:.2f} |"
                )

    lines.extend(["", "## 二、支柱 1：滚动起点队列回测（消除单一起点运气）", ""])
    for ck, title in (
        ("us_active_dcf", "2.1 美股 15 股 · 活跃队列 `2011–2021`（11 批起点）· `V2_FCF`"),
        ("us_active_combs", "2.2 美股 15 股 · 活跃队列 `2011–2021`（11 批起点）· `V2_Combs15x`"),
        ("cnhk_active_dcf", "2.3 A+H 16 股 · 活跃队列 `2013–2021`（9 批起点）· `V2_FCF`"),
        ("cnhk_active_combs", "2.4 A+H 16 股 · 活跃队列 `2013–2021`（9 批起点）· `V2_Combs15x`"),
    ):
        rc = payload["rolling"][ck]
        lines.extend([
            f"### {title}",
            "",
            "| 实验臂 | 赢`Arm0`(得分) / 平 / 输 | 均值/中位/最低得分 | 相对`Arm0`均值Δ(最小~最大) | 几何均值A/B | 最差起点C组均回撤/单票最差回撤(A) | B组单票最差回撤(A) | A组赢T1/T2(B) |",
            "|---|---|---|---|---:|---|---|---|",
        ])
        for an, _, _ in ARMS:
            ag = rc["aggregate"][an]
            lines.append(
                f"| `{an}` | {ag['beat_arm0_score_count']}/{ag['tie_arm0_score_count']}/{ag['lose_arm0_score_count']} (/{ag['cohorts']}) | "
                f"{ag['mean_score']:.3f} / {ag['median_score']:.3f} / {ag['min_score']:.3f} | "
                f"{ag['mean_delta_score_vs_arm0']:+.3f} ({ag['min_delta_score_vs_arm0']:+.3f}~{ag['max_delta_score_vs_arm0']:+.3f}) | "
                f"{ag['mean_geo_a']:.2f} / {ag['mean_geo_b']:.2f} | "
                f"{ag['mean_c_avg_mdd_a']:.1%} / {ag['worst_c_stock_mdd_a']:.1%} | "
                f"{ag['worst_b_stock_mdd_a']:.1%} | "
                f"{ag['mean_a_win_t1_b_rate']:.0%} / {ag['mean_a_win_t2_b_rate']:.0%} |"
            )
        lines.extend([
            "",
            "| 起点年份 | 活跃数(A/B/C) | `Arm0` 得分 | `Arm1` 得分(Δ) | `Arm2` 得分(Δ) | `Arm3` 得分(Δ) | C组均回撤 `Arm0`→`Arm1`→`Arm2` |",
            "|---|---|---:|---:|---:|---:|---|",
        ])
        for yr in sorted(rc["cohorts"].keys()):
            co = rc["cohorts"][yr]
            gc = co["group_counts"]
            s0 = co["arms"]["Arm0_Fixed_T1"]["score"]
            s1 = co["arms"]["Arm1_FirstHit_All"]["score"]
            s2 = co["arms"]["Arm2_FirstHit_Fortress"]["score"]
            s3 = co["arms"]["Arm3_FirstHit_Fortress_SlowSell"]["score"]
            cm0 = co["arms"]["Arm0_Fixed_T1"]["c_avg_mdd_a"]
            cm1 = co["arms"]["Arm1_FirstHit_All"]["c_avg_mdd_a"]
            cm2 = co["arms"]["Arm2_FirstHit_Fortress"]["c_avg_mdd_a"]
            lines.append(
                f"| `{yr}` | {co['n_total']} ({gc['A_quality']}/{gc['B_cyclical']}/{gc['C_value_trap']}) | "
                f"{s0:.3f} | {s1:.3f} ({s1 - s0:+.3f}) | {s2:.3f} ({s2 - s0:+.3f}) | {s3:.3f} ({s3 - s0:+.3f}) | "
                f"{cm0:.1%} → {cm1:.1%} → {cm2:.1%} |"
            )
        lines.append("")

    lines.extend(["## 三、支柱 3：参数邻域平坦度检验（防尖峰过拟合）", ""])
    for pk, title in (
        ("us_2011_dcf", "3.1 美股 14 活跃股（`2011-01-01` 起）· `V2_FCF`"),
        ("us_2013_dcf", "3.2 美股 14 活跃股（`2013-01-01` 起）· `V2_FCF`"),
        ("cnhk_2013_dcf", "3.3 A+H 16 股（`2013-01-01` 起）· `V2_FCF`"),
    ):
        pl = payload["plateau"][pk]
        ps = pl["summary"]
        lines.extend([
            f"### {title}",
            f"- `Arm0` 基线得分：`{pl['arm0_score']:.3f}`｜`Arm2` 买线微扰 `min/center` = `{ps['arm2_buy_min_over_center']:.3f}`｜`Arm3` 买线微扰 `min/center` = `{ps['arm3_buy_min_over_center']:.3f}`｜`Arm3` 卖端 9 点网格 `min/center` = `{ps['arm3_sell_min_over_center']:.3f}`（赢 `Arm0`: `{ps['arm3_sell_beats_arm0_count']}/{ps['arm3_sell_grid_n']}`，C组防守过线: `{ps['arm3_sell_c_guard_pass']}/{ps['arm3_sell_grid_n']}`）。",
            "",
            "| 买线倍数 | `0.90×` | `0.95×` | `1.00×` | `1.05×` | `1.10×` |",
            "|---|---:|---:|---:|---:|---:|",
            "| `Arm2` 得分 | " + " | ".join(f"{pl['buy_mult_arm2'][f'{m:.2f}']['score']:.3f}" for m in BUY_MULT_GRID) + " |",
            "| `Arm3` 得分 | " + " | ".join(f"{pl['buy_mult_arm3'][f'{m:.2f}']['score']:.3f}" for m in BUY_MULT_GRID) + " |",
            "",
            "| 卖出冷却 \\ 阶梯 | `1.00-1.45` | `1.00-1.60` | `1.00-1.75` |",
            "|---|---:|---:|---:|",
        ])
        for cd in COOLDOWN_GRID:
            vals = " | ".join(
                f"{pl['sell_grid_arm3'][f'cd{cd}_{ll}']['score']:.3f} ({'✓' if pl['sell_grid_arm3'][f'cd{cd}_{ll}']['c_guard_ok'] else '✗'})"
                for ll, _ in LADDER_GRID
            )
            lines.append(f"| `{cd}` 交易日 | {vals} |")
        lines.append("")

    lines.extend([
        "## 四、支柱 4：全新未见样本单次盲测协议（下一步建议）",
        "",
        "- 当前 31 股（美股 15 + A+H 16）已在多轮迭代中重复查看，统计盲测预算已部分耗尽。",
        "- 在任何新规则晋升 `skills/valuation/` 之前，先预注册 **15–18 只完全未碰过的美股 / A股 / 港股 Batch-2 新名单**（含曾经优秀但后来衰落的价值陷阱），冻结全部规则与参数后只跑 **1 次**盲测。",
        "- 通过标准：赢 `Arm0` 比例不退化、A 组跨队列中位不降、C 组最差回撤不恶化且总前视泄密数为 `0`。",
        "",
    ])
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Run pre-2013 shifted stress test & 3-part generalizability eval")
    ap.add_argument("--shift-start", default="2011-01-01")
    ap.add_argument("--end-date", default="2025-12-31")
    ap.add_argument("--focus-symbol", required=True)
    ap.add_argument("--deliver", action="store_true")
    args = ap.parse_args()

    work_root = resolve_work_root()
    us_reg, us_data, shift_meta = build_or_load_shifted_us(
        work_root=work_root, shift_start=args.shift_start, end_date=args.end_date
    )
    hk_reg, hk_data = etc._load_cached_dataset(etc.DEFAULT_CNHK_REG, work_root)

    focus = run_focus_timeline(
        us_reg,
        us_data,
        focus_symbol=args.focus_symbol,
        start_dates=["2011-01-01", "2012-01-01", "2013-01-01", "2014-01-01", "2015-01-01"],
        end_date=args.end_date,
    )

    rolling = {
        "us_active_dcf": run_rolling_cohorts(us_reg, us_data, years=list(range(2011, 2022)), end_date=args.end_date, v2_mode="dcf", active_only=True),
        "us_active_combs": run_rolling_cohorts(us_reg, us_data, years=list(range(2011, 2022)), end_date=args.end_date, v2_mode="combs_15x", active_only=True),
        "us_full_dcf": run_rolling_cohorts(us_reg, us_data, years=list(range(2011, 2022)), end_date=args.end_date, v2_mode="dcf", active_only=False),
        "cnhk_active_dcf": run_rolling_cohorts(hk_reg, hk_data, years=list(range(2013, 2022)), end_date=args.end_date, v2_mode="dcf", active_only=True),
        "cnhk_active_combs": run_rolling_cohorts(hk_reg, hk_data, years=list(range(2013, 2022)), end_date=args.end_date, v2_mode="combs_15x", active_only=True),
        "cnhk_full_dcf": run_rolling_cohorts(hk_reg, hk_data, years=list(range(2013, 2022)), end_date=args.end_date, v2_mode="dcf", active_only=False),
    }

    plateau = {
        "us_2011_dcf": run_plateau_test(us_reg, us_data, v2_mode="dcf", start_filter="2011-01-01", end_date=args.end_date),
        "us_2013_dcf": run_plateau_test(us_reg, us_data, v2_mode="dcf", start_filter="2013-01-01", end_date=args.end_date),
        "cnhk_2013_dcf": run_plateau_test(hk_reg, hk_data, v2_mode="dcf", start_filter="2013-01-01", end_date=args.end_date),
    }

    total_leaks = (
        int(focus["total_data_leaks"])
        + sum(int(v["total_data_leaks"]) for v in rolling.values())
        + sum(int(v["total_data_leaks"]) for v in plateau.values())
    )
    if total_leaks != 0:
        raise RuntimeError(f"PIT leak check failed: total_data_leaks={total_leaks}")

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "shift_start": args.shift_start,
        "end_date": args.end_date,
        "total_data_leaks": total_leaks,
        "shift_meta": shift_meta,
        "focus": focus,
        "rolling": rolling,
        "plateau": plateau,
    }

    out_dir = work_root / "val_backtest"
    md_path = out_dir / "report_strategy_generalizability_v1.md"
    json_path = out_dir / "strategy_generalizability_v1.json"
    md_path.write_text(_render_report(payload), encoding="utf-8")
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    summary: dict[str, Any] = {
        "total_data_leaks": total_leaks,
        "shift_root": shift_meta["shift_root"],
        "report_md": str(md_path),
        "json": str(json_path),
        "rolling_agg": {k: {an: {kk: av[kk] for kk in ("beat_arm0_score_count", "tie_arm0_score_count", "lose_arm0_score_count", "mean_score", "mean_delta_score_vs_arm0", "mean_geo_a", "mean_geo_b", "worst_c_stock_mdd_a")} for an, av in v["aggregate"].items()} for k, v in rolling.items() if "active" in k},
        "plateau_summary": {k: v["summary"] for k, v in plateau.items()},
    }
    if args.deliver:
        inbox = val_backtest._deliver_inbox(
            md_path,
            title=f"策略泛用性与 {args.focus_symbol} 前移两年（{args.shift_start}）压力测试 · strategy_generalizability_v1",
            source_key="rehearsal://val_backtest/strategy_generalizability_v1",
        )
        summary["inbox_doc_id"] = inbox.get("doc_id")
        summary["inbox_url_path"] = inbox.get("url_path")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
