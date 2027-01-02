#!/usr/bin/env python3
"""Read-only evaluator & guard for intra-quarter V2 execution cadence autoresearch.

Strictly zero company/ticker hardcoding, zero lookahead, strict worktree self-import isolation.
Reads cached v5 PIT checkpoints & daily bars from `<work_root>/val_backtest/`.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
REPO_ROOT = SKILL_DIR.parent.parent
VALUATION_SCRIPTS = SKILL_DIR.parent / "valuation" / "scripts"

# Worktree isolation: always prepend worktree-local script directories ahead of any other path.
for _p in (str(VALUATION_SCRIPTS), str(SCRIPTS_DIR)):
    while _p in sys.path:
        sys.path.remove(_p)
    sys.path.insert(0, _p)

import v2_fcf_valuation  # noqa: E402
import val_backtest  # noqa: E402
from schema import resolve_work_root  # noqa: E402

# Assert strict worktree isolation (never silently import from main checkout).
assert str(Path(val_backtest.__file__).resolve()).startswith(str(REPO_ROOT.resolve())), (
    f"Isolation violation: val_backtest imported from {val_backtest.__file__}, expected under {REPO_ROOT}"
)
assert str(Path(v2_fcf_valuation.__file__).resolve()).startswith(str(REPO_ROOT.resolve())), (
    f"Isolation violation: v2_fcf_valuation imported from {v2_fcf_valuation.__file__}, expected under {REPO_ROOT}"
)

DEFAULT_US_REG = SKILL_DIR / "cases" / "buffett_backtest_us_v1.json"
DEFAULT_CNHK_REG = SKILL_DIR / "cases" / "cn_hk_backtest_v1.json"

BASELINE_EXEC_CFG: dict[str, Any] = {
    "buy_check_stride_days": 0,
    "window_trading_days": 0,
    "window_fair_cap_bullets": 1.0,
    "window_mid_cap_bullets": 0.0,
    "window_heavy_cap_bullets": 2.0,
    "deep_heavy_ratio": 0.0,
    "window_deep_cap_bullets": 2.0,
    "deep_min_step_down_ratio": 0.92,
    "min_buy_cooldown_days": 0,
    "step_down_ratio": 1.0,
    "stabilize_close": False,
    "max_anchor_age_days": 0,
    "allow_post_trim_reentry": True,
    "one_buy_per_window": False,
    "intra_quarter_fortress_only": False,
    "persistent_fortress_min_years": 0.0,
    "persistent_fortress_stride_days": 0,
    "persistent_fortress_mid_cap_bullets": 0.0,
    "sell_cooldown_days": 0,
    "sell_ladder_mults": list(val_backtest.DEFAULT_SELL_LADDER),
}


def _load_cached_dataset(reg_path: Path, work_root: Path) -> tuple[dict[str, Any], dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]]]:
    reg = val_backtest.load_backtest_registry(reg_path)
    bt_root = work_root / "val_backtest"
    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}
    for row in reg["universe"]:
        sym = str(row["symbol"])
        bp = bt_root / "daily_bars" / f"{sym}.json"
        cp = bt_root / "checkpoints" / f"{sym}.json"
        if not bp.is_file() or not cp.is_file():
            raise FileNotFoundError(f"Missing cached PIT artifacts for {sym}: {bp} / {cp}")
        bars = json.loads(bp.read_text(encoding="utf-8"))["bars"]
        cps = json.loads(cp.read_text(encoding="utf-8"))["checkpoints"]
        data_map[sym] = (bars, cps)
    return reg, data_map


def _eval_universe(
    reg: dict[str, Any],
    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    v2_mode: str = "dcf",
    exec_cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    results = [
        val_backtest.simulate_single_stock_v2(
            row,
            data_map[str(row["symbol"])][0],
            data_map[str(row["symbol"])][1],
            v2_mode=v2_mode,
            exec_cfg=exec_cfg,
        )
        for row in reg["universe"]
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


def _geo_mean(vals: list[float]) -> float:
    pos = [max(1e-6, float(v)) for v in vals]
    return math.exp(sum(math.log(v) for v in pos) / len(pos)) if pos else 1.0


def compute_train_score(ev_cand: dict[str, Any], ev_base: dict[str, Any]) -> dict[str, float]:
    a_res = [r for r in ev_cand["results"] if r["group"] == "A_quality"]
    geo_a = _geo_mean([r["mode_a"]["final_nav"] for r in a_res])
    geo_b = _geo_mean([r["mode_b"]["final_nav"] for r in a_res])
    raw_geo = 0.5 * (geo_a + geo_b)

    ca = ev_cand["groups"]["A_quality"]["mode_a"]
    cb = ev_cand["groups"]["A_quality"]["mode_b"]
    ba = ev_base["groups"]["A_quality"]["mode_a"]
    bb = ev_base["groups"]["A_quality"]["mode_b"]
    mdd_ab = 0.5 * (abs(float(ca["avg_mdd"])) + abs(float(cb["avg_mdd"])))
    base_mdd_ab = 0.5 * (abs(float(ba["avg_mdd"])) + abs(float(bb["avg_mdd"])))
    excess_mdd = max(0.0, mdd_ab - base_mdd_ab - 0.02)
    penalty = 2.0 * excess_mdd
    return {
        "geo_a": round(geo_a, 6),
        "geo_b": round(geo_b, 6),
        "raw_geo": round(raw_geo, 6),
        "mdd_ab": round(mdd_ab, 6),
        "base_mdd_ab": round(base_mdd_ab, 6),
        "penalty": round(penalty, 6),
        "score": round(raw_geo - penalty, 6),
    }


def _check_hardcoding_clean() -> list[str]:
    src = Path(__file__).resolve().read_text(encoding="utf-8")
    code_lines = []
    in_doc = False
    for line in src.splitlines():
        s = line.strip()
        if s.startswith(('"""', "'''")):
            if s.count('"""') == 1 or s.count("'''") == 1:
                in_doc = not in_doc
            continue
        if in_doc or s.startswith("#"):
            continue
        code_lines.append(line)
    blob = "\n".join(code_lines)
    hits: list[str] = []
    for rp in (DEFAULT_US_REG, DEFAULT_CNHK_REG):
        reg = val_backtest.load_backtest_registry(rp)
        for row in reg["universe"]:
            sym = str(row["symbol"])
            pat = r"\b" + re.escape(sym) + r"\b"
            if re.search(pat, blob):
                hits.append(sym)
    return sorted(set(hits))


def _fmt_pct(v: float | None) -> str:
    return f"{v:+.1%}" if v is not None else "—"


def _fmt_mdd(v: float | None) -> str:
    return f"{v:.1%}" if v is not None else "—"


def _render_holdout_report(
    *,
    us_base_fcf: dict[str, Any],
    us_cand_fcf: dict[str, Any],
    us_base_cmb: dict[str, Any],
    us_cand_cmb: dict[str, Any],
    hk_base_fcf: dict[str, Any],
    hk_cand_fcf: dict[str, Any],
    hk_base_cmb: dict[str, Any],
    hk_cand_cmb: dict[str, Any],
    us_score_base: dict[str, float],
    us_score_cand: dict[str, float],
    hk_score_base: dict[str, float],
    hk_score_cand: dict[str, float],
    checks: dict[str, bool],
    verdict: str,
    active_cfg: dict[str, Any],
) -> str:
    lines = [
        "# Autoresearch 季内交易决策频率与配额机制选优及 A+H 盲验报告（`trade_cadence_v1`）",
        "",
        f"- **生成时间**：`{datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}`",
        f"- **最终盲验裁决（A+H 16 股冻结盲验集）**：**`{verdict}`**",
        f"- **盲验校验项**：`{json.dumps(checks, ensure_ascii=False)}`",
        f"- **零前视泄密**：US baseline/cand = `{us_base_fcf['total_data_leaks']}/{us_cand_fcf['total_data_leaks']}`｜CN+HK baseline/cand = `{hk_base_fcf['total_data_leaks']}/{hk_cand_fcf['total_data_leaks']}`",
        f"- **选优集得分（US A组 Mode A/B 几何均值净值 - 回撤惩罚）**：`{us_score_base['score']:.6f}` → **`{us_score_cand['score']:.6f}`**（`Δ = {us_score_cand['score'] - us_score_base['score']:+.6f}`）",
        f"- **盲验集得分（A+H A组 Mode A/B 几何均值净值 - 回撤惩罚）**：`{hk_score_base['score']:.6f}` → **`{hk_score_cand['score']:.6f}`**（`Δ = {hk_score_cand['score'] - hk_score_base['score']:+.6f}`）",
        "",
        "## 零、胜出季内执行配置（相对 V2.1 `T+1` 季报单日基线）",
        "",
        "```json",
        json.dumps(active_cfg, ensure_ascii=False, indent=2),
        "```",
        "",
    ]

    def _emit_group_compare(title: str, base_ev: dict[str, Any], cand_ev: dict[str, Any]) -> None:
        lines.extend([
            f"## {title}",
            "",
            "| 分组 | 模式 | 实验臂 | 赢T1/T2 | 均值净值 | 中位净值 | 几何均值 | 去头名均值 | 已投XIRR | 均回撤 / 最差回撤 | 均最高仓位 | 总买次 |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|---|---:|---:|",
        ])
        for grp in ("A_quality", "B_cyclical", "C_value_trap"):
            for mode_k, mode_lbl in (("mode_a", "A·长持/止损"), ("mode_b", "B·阶梯卖")):
                for arm_lbl, ev in (("V2.1_Base", base_ev), ("Cadence_Win", cand_ev)):
                    gs = ev["groups"][grp][mode_k]
                    rows_g = [r for r in ev["results"] if r["group"] == grp]
                    geo_g = _geo_mean([r[mode_k]["final_nav"] for r in rows_g])
                    tot_buys = sum(int(r[mode_k]["buy_events"]) for r in rows_g)
                    lines.append(
                        f"| {val_backtest.GROUP_LABELS[grp]} | {mode_lbl} | `{arm_lbl}` | "
                        f"{gs['win_tier1']}/{gs['n']} / {gs['win_tier2']}/{gs['n']} | "
                        f"{gs['avg_nav']:.2f} | {gs['median_nav']:.2f} | {geo_g:.2f} | "
                        f"{gs['trimmed_top1_avg_nav']:.2f} | {_fmt_pct(gs['avg_xirr'])} | "
                        f"{_fmt_mdd(gs['avg_mdd'])} / {_fmt_mdd(gs['worst_stock_mdd'])} | "
                        f"{gs['avg_max_deployed_pct']:.1f}% | {tot_buys} |"
                    )
        lines.append("")

    def _emit_stock_compare(title: str, base_ev: dict[str, Any], cand_ev: dict[str, Any]) -> None:
        lines.extend([
            f"## {title}",
            "",
            "| 分组 | 代码 | `Base` A/B | `Win` A/B | 买次 (`Base`→`Win`) | 卖次 (`Base`→`Win`) | 均回撤B (`Base`→`Win`) | 最高仓位 (`Base`→`Win`) |",
            "|---|---|---:|---:|---|---|---|---|",
        ])
        bmap = {r["symbol"]: r for r in base_ev["results"]}
        cmap = {r["symbol"]: r for r in cand_ev["results"]}
        for grp in ("A_quality", "B_cyclical", "C_value_trap"):
            for sym, rb in bmap.items():
                if rb["group"] != grp:
                    continue
                rc = cmap[sym]
                lines.append(
                    f"| {grp[0]} | `{sym}` | "
                    f"{rb['mode_a']['final_nav']:.2f}/{rb['mode_b']['final_nav']:.2f} | "
                    f"{rc['mode_a']['final_nav']:.2f}/{rc['mode_b']['final_nav']:.2f} | "
                    f"{rb['mode_a']['buy_events']}/{rb['mode_b']['buy_events']} → {rc['mode_a']['buy_events']}/{rc['mode_b']['buy_events']} | "
                    f"{rb['mode_b']['sell_events']} → {rc['mode_b']['sell_events']} | "
                    f"{_fmt_mdd(rb['mode_b']['max_drawdown'])} → {_fmt_mdd(rc['mode_b']['max_drawdown'])} | "
                    f"{rb['mode_a']['max_deployed_pct']:.0f}% → {rc['mode_a']['max_deployed_pct']:.0f}% |"
                )
        lines.append("")

    _emit_group_compare("一、选优集（美股 15 股 · `V2_FCF`）分组对比", us_base_fcf, us_cand_fcf)
    _emit_stock_compare("二、选优集（美股 15 股 · `V2_FCF`）逐票变化", us_base_fcf, us_cand_fcf)
    _emit_group_compare("三、选优集（美股 15 股 · `V2_Combs15x` 交叉检验）分组对比", us_base_cmb, us_cand_cmb)
    _emit_group_compare("四、冻结盲验集（A+H 16 股 · `V2_FCF`）分组对比", hk_base_fcf, hk_cand_fcf)
    _emit_stock_compare("五、冻结盲验集（A+H 16 股 · `V2_FCF`）逐票变化", hk_base_fcf, hk_cand_fcf)
    _emit_group_compare("六、冻结盲验集（A+H 16 股 · `V2_Combs15x` 交叉检验）分组对比", hk_base_cmb, hk_cand_cmb)
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Intra-quarter V2 trade cadence evaluator")
    parser.add_argument("--mode", choices=("train", "guard", "holdout-report"), required=True)
    parser.add_argument("--metric-only", action="store_true")
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--work-root", type=Path, default=None)
    args = parser.parse_args()

    work_root = args.work_root or resolve_work_root()
    us_reg, us_data = _load_cached_dataset(DEFAULT_US_REG, work_root)
    us_base = _eval_universe(us_reg, us_data, v2_mode="dcf", exec_cfg=BASELINE_EXEC_CFG)
    us_cand = _eval_universe(us_reg, us_data, v2_mode="dcf", exec_cfg=val_backtest.ACTIVE_V2_EXEC_CFG)
    us_score_cand = compute_train_score(us_cand, us_base)

    if args.mode == "train":
        if args.metric_only:
            print(f"{us_score_cand['score']:.6f}")
        else:
            print(json.dumps({
                "base": compute_train_score(us_base, us_base),
                "cand": us_score_cand,
                "active_cfg": val_backtest.ACTIVE_V2_EXEC_CFG,
            }, ensure_ascii=False, indent=2))
        return 0

    if args.mode == "guard":
        fails: list[str] = []
        hc_hits = _check_hardcoding_clean()
        if hc_hits:
            fails.append(f"hardcoding_hits={hc_hits}")
        if us_cand["total_data_leaks"] != 0:
            fails.append(f"data_leaks={us_cand['total_data_leaks']}")

        b_cand_a = us_cand["groups"]["B_cyclical"]["mode_a"]
        if float(b_cand_a["avg_max_deployed_pct"]) > 0.0:
            fails.append(f"B_deployed={b_cand_a['avg_max_deployed_pct']}")

        for mode_k in ("mode_a", "mode_b"):
            c_base = us_base["groups"]["C_value_trap"][mode_k]
            c_cand = us_cand["groups"]["C_value_trap"][mode_k]
            if float(c_cand["avg_nav"]) < float(c_base["avg_nav"]) - 0.02:
                fails.append(f"C_{mode_k}_nav={c_cand['avg_nav']}<{float(c_base['avg_nav'])-0.02:.3f}")
            if abs(float(c_cand["worst_stock_mdd"])) > abs(float(c_base["worst_stock_mdd"])) + 0.03:
                fails.append(f"C_{mode_k}_worst_mdd={c_cand['worst_stock_mdd']}")

            a_base = us_base["groups"]["A_quality"][mode_k]
            a_cand = us_cand["groups"]["A_quality"][mode_k]
            if abs(float(a_cand["worst_stock_mdd"])) > abs(float(a_base["worst_stock_mdd"])) + 0.05:
                fails.append(f"A_{mode_k}_worst_mdd={a_cand['worst_stock_mdd']}")

        pytest_cmd = [
            sys.executable, "-m", "pytest",
            str(SKILL_DIR / "tests"), "-q",
        ]
        pr = subprocess.run(pytest_cmd, capture_output=True, text=True, check=False)
        if pr.returncode != 0:
            fails.append(f"pytest_rc={pr.returncode}")
            print(pr.stdout)
            print(pr.stderr, file=sys.stderr)

        if fails:
            print("GUARD_FAIL: " + "; ".join(fails))
            return 1
        print(f"GUARD_OK score={us_score_cand['score']:.6f} leaks=0 B_dep=0.0 pytest=PASS")
        return 0

    # holdout-report: run once at end of autoresearch loop
    cnhk_reg, cnhk_data = _load_cached_dataset(DEFAULT_CNHK_REG, work_root)
    us_base_cmb = _eval_universe(us_reg, us_data, v2_mode="combs_15x", exec_cfg=BASELINE_EXEC_CFG)
    us_cand_cmb = _eval_universe(us_reg, us_data, v2_mode="combs_15x", exec_cfg=val_backtest.ACTIVE_V2_EXEC_CFG)
    hk_base_fcf = _eval_universe(cnhk_reg, cnhk_data, v2_mode="dcf", exec_cfg=BASELINE_EXEC_CFG)
    hk_cand_fcf = _eval_universe(cnhk_reg, cnhk_data, v2_mode="dcf", exec_cfg=val_backtest.ACTIVE_V2_EXEC_CFG)
    hk_base_cmb = _eval_universe(cnhk_reg, cnhk_data, v2_mode="combs_15x", exec_cfg=BASELINE_EXEC_CFG)
    hk_cand_cmb = _eval_universe(cnhk_reg, cnhk_data, v2_mode="combs_15x", exec_cfg=val_backtest.ACTIVE_V2_EXEC_CFG)

    us_score_base = compute_train_score(us_base, us_base)
    hk_score_base = compute_train_score(hk_base_fcf, hk_base_fcf)
    hk_score_cand = compute_train_score(hk_cand_fcf, hk_base_fcf)

    checks = {
        "zero_leaks": (hk_cand_fcf["total_data_leaks"] == 0 and us_cand["total_data_leaks"] == 0),
        "cnhk_geo_score_improves_or_ties": hk_score_cand["score"] >= hk_score_base["score"],
        "cnhk_c_trap_nav_no_regress": (
            hk_cand_fcf["groups"]["C_value_trap"]["mode_a"]["avg_nav"] >= hk_base_fcf["groups"]["C_value_trap"]["mode_a"]["avg_nav"] - 0.02
            and hk_cand_fcf["groups"]["C_value_trap"]["mode_b"]["avg_nav"] >= hk_base_fcf["groups"]["C_value_trap"]["mode_b"]["avg_nav"] - 0.02
        ),
        "cnhk_b_cyc_mdd_no_blowup": (
            abs(hk_cand_fcf["groups"]["B_cyclical"]["mode_a"]["worst_stock_mdd"]) <= abs(hk_base_fcf["groups"]["B_cyclical"]["mode_a"]["worst_stock_mdd"]) + 0.05
        ),
        "cnhk_a_win_tier1_no_regress": (
            hk_cand_fcf["groups"]["A_quality"]["mode_a"]["win_tier1"] >= hk_base_fcf["groups"]["A_quality"]["mode_a"]["win_tier1"]
            and hk_cand_fcf["groups"]["A_quality"]["mode_b"]["win_tier1"] >= hk_base_fcf["groups"]["A_quality"]["mode_b"]["win_tier1"]
        ),
    }
    verdict = "KEEP" if all(checks.values()) and (hk_score_cand["score"] > hk_score_base["score"] or us_score_cand["score"] > us_score_base["score"]) else "DISCARD"

    md = _render_holdout_report(
        us_base_fcf=us_base,
        us_cand_fcf=us_cand,
        us_base_cmb=us_base_cmb,
        us_cand_cmb=us_cand_cmb,
        hk_base_fcf=hk_base_fcf,
        hk_cand_fcf=hk_cand_fcf,
        hk_base_cmb=hk_base_cmb,
        hk_cand_cmb=hk_cand_cmb,
        us_score_base=us_score_base,
        us_score_cand=us_score_cand,
        hk_score_base=hk_score_base,
        hk_score_cand=hk_score_cand,
        checks=checks,
        verdict=verdict,
        active_cfg=val_backtest.ACTIVE_V2_EXEC_CFG,
    )
    out_dir = args.out_dir or (work_root / "val_backtest" / "autoresearch_trade_cadence")
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = work_root / "val_backtest" / "report_autoresearch_trade_cadence_v1.md"
    json_path = out_dir / "holdout_result.json"
    report_path.write_text(md, encoding="utf-8")
    payload = {
        "verdict": verdict,
        "checks": checks,
        "active_cfg": val_backtest.ACTIVE_V2_EXEC_CFG,
        "us_score_base": us_score_base,
        "us_score_cand": us_score_cand,
        "hk_score_base": hk_score_base,
        "hk_score_cand": hk_score_cand,
        "us_base_fcf": us_base["groups"],
        "us_cand_fcf": us_cand["groups"],
        "hk_base_fcf": hk_base_fcf["groups"],
        "hk_cand_fcf": hk_cand_fcf["groups"],
        "us_base_cmb": us_base_cmb["groups"],
        "us_cand_cmb": us_cand_cmb["groups"],
        "hk_base_cmb": hk_base_cmb["groups"],
        "hk_cand_cmb": hk_cand_cmb["groups"],
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"verdict": verdict, "checks": checks, "us_delta": round(us_score_cand["score"] - us_score_base["score"], 6), "hk_delta": round(hk_score_cand["score"] - hk_score_base["score"], 6), "report_md": str(report_path), "json": str(json_path)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
