#!/usr/bin/env python3
"""Controlled 4-arm experiment for first-qualifying-day-per-quarter execution.

Zero company/ticker hardcoding, strict worktree self-import isolation, read-only cache access.
Compares:
  - Arm0_Fixed_T1: filing T+1 close only (V2.1 baseline)
  - Arm1_FirstHit_All: first trading day >= T+1 hitting <= fair_line (1 buy/quarter, all qualified+INTACT)
  - Arm2_FirstHit_Fortress: same as Arm1, but intra-quarter wait enabled only for FORTRESS tier
  - Arm3_FirstHit_Fortress_SlowSell: Arm2 + 126d sell cooldown + [1.0, 1.2, 1.4, 1.6] ladder
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
REPO_ROOT = SKILL_DIR.parent.parent
VALUATION_SCRIPTS = SKILL_DIR.parent / "valuation" / "scripts"

for _p in (str(VALUATION_SCRIPTS), str(SCRIPTS_DIR)):
    while _p in sys.path:
        sys.path.remove(_p)
    sys.path.insert(0, _p)

import eval_trade_cadence as etc  # noqa: E402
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
        "纯新规（全合格股）：每季首个跌入买入区间的交易日收盘买 1 次",
        dict(BASE_CFG, buy_check_stride_days=1, one_buy_per_window=True, intra_quarter_fortress_only=False),
    ),
    (
        "Arm2_FirstHit_Fortress",
        "新规（仅最高档）：最高档季内等待首个买点买 1 次，普通股维持 T+1",
        dict(BASE_CFG, buy_check_stride_days=1, one_buy_per_window=True, intra_quarter_fortress_only=True),
    ),
    (
        "Arm3_FirstHit_Fortress_SlowSell",
        "新规 + 半年慢止盈：Arm2 叠加 126 日卖出冷却与 1.0~1.6 倍阶梯",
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


def _geo(vals: list[float]) -> float:
    pos = [max(1e-6, float(v)) for v in vals]
    return math.exp(sum(math.log(v) for v in pos) / len(pos)) if pos else 1.0


def _collect_delayed_details(
    reg: dict[str, Any],
    data_map: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    v2_mode: str,
    arm_cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    for row in reg["universe"]:
        sym = str(row["symbol"])
        bars, cps = data_map[sym]
        dates = [str(b["date"])[:10] for b in bars]
        by_idx, _ = val_backtest._map_filing_decision_dates(dates, cps)
        filing_by_date = {dates[idx]: (idx, by_idx[idx]) for idx in by_idx}
        res = val_backtest.simulate_single_stock_v2(row, bars, cps, v2_mode=v2_mode, exec_cfg=arm_cfg)
        f_dates = sorted(filing_by_date.keys())
        for tr in res["mode_a"]["trades"]:
            if not str(tr["side"]).startswith("BUY_"):
                continue
            td = str(tr["date"])
            if td in filing_by_date:
                continue
            # Find preceding filing T+1 date in same quarter
            prev_t1 = max((fd for fd in f_dates if fd < td), default=None)
            if prev_t1 is None:
                continue
            p_idx = filing_by_date[prev_t1][0]
            t1_px = float(bars[p_idx]["unadj_close"])
            buy_px = float(tr["price"])
            details.append({
                "group": row["group"],
                "symbol": sym,
                "mode": v2_mode,
                "t1_date": prev_t1,
                "t1_close": round(t1_px, 2),
                "buy_date": td,
                "buy_close": round(buy_px, 2),
                "side": tr["side"],
                "bullets": tr["bullets"],
                "chg_vs_t1_pct": round((buy_px / t1_px - 1.0) * 100.0, 2) if t1_px > 0 else 0.0,
            })
    return details


def _render_md(all_data: dict[str, Any]) -> str:
    lines = [
        "# 每季首次落入买入区间交易日收盘成交（每季至多 1 次）四臂对照报告（`first_qualifying_day_v1`）",
        "",
        f"- **生成时间**：`{datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}`",
        "- **零前视审计**：全市场 × 双标尺 × 四臂总泄密数 = "
        f"`{all_data['total_data_leaks']}`。",
        "- **变量控制**：`Arm0` / `Arm1` / `Arm2` 共用完全相同的卖出端（`sell_cooldown_days=0`，阶梯 `[1.00, 1.15, 1.30, 1.45]`），仅改变季内买入触发机制；`Arm3` 额外叠加半年慢止盈。",
        "",
        "## 零、四臂定义",
        "",
        "| 实验臂 | 规则说明 |",
        "|---|---|",
    ]
    for arm_name, desc, _ in ARMS:
        lines.append(f"| `{arm_name}` | {desc} |")
    lines.append("")

    for key, title in (
        ("us_dcf", "一、美股 15 股 · 自由现金流折现（`V2_FCF`）"),
        ("cnhk_dcf", "二、A股与港股 16 股 · 自由现金流折现（`V2_FCF`）"),
        ("us_combs_15x", "三、美股 15 股 · 15倍自由现金流标尺（`V2_Combs15x`）"),
        ("cnhk_combs_15x", "四、A股与港股 16 股 · 15倍自由现金流标尺（`V2_Combs15x`）"),
    ):
        sec = all_data["sections"][key]
        lines.extend([
            f"## {title}",
            "",
            "| 分组 | 实验臂 | 综合得分 | 均值A/B | 几何均值A/B | 中位A/B | 去头名A/B | 均回撤/最差回撤(A) | 均回撤(B) | 延后首触买次(A) |",
            "|---|---|---:|---:|---:|---:|---:|---|---|---:|",
        ])
        for grp in ("A_quality", "B_cyclical", "C_value_trap"):
            for arm_name, _, _ in ARMS:
                a_ev = sec["arms"][arm_name]
                ga = a_ev["groups"][grp]["mode_a"]
                gb = a_ev["groups"][grp]["mode_b"]
                rows_g = [r for r in a_ev["results"] if r["group"] == grp]
                delayed_g = sum(int(r["mode_a"]["delayed_buy_events"]) for r in rows_g)
                score_s = f"{sec['scores'][arm_name]['score']:.6f}" if grp == "A_quality" else "—"
                lines.append(
                    f"| {val_backtest.GROUP_LABELS[grp]} | `{arm_name}` | {score_s} | "
                    f"{ga['avg_nav']:.2f}/{gb['avg_nav']:.2f} | "
                    f"{_geo([r['mode_a']['final_nav'] for r in rows_g]):.2f}/{_geo([r['mode_b']['final_nav'] for r in rows_g]):.2f} | "
                    f"{ga['median_nav']:.2f}/{gb['median_nav']:.2f} | "
                    f"{ga['trimmed_top1_avg_nav']:.2f}/{gb['trimmed_top1_avg_nav']:.2f} | "
                    f"{ga['avg_mdd']:.1%} / {ga['worst_stock_mdd']:.1%} | {gb['avg_mdd']:.1%} | {delayed_g} |"
                )
        lines.extend([
            "",
            "### 发生净值或回撤变化的逐票对照（相对 `Arm0_Fixed_T1`）",
            "",
            "| 分组 | 代码 | `Arm0` A/B (买/延/回撤A) | `Arm1_All` A/B (买/延/回撤A) | `Arm2_Fort` A/B (买/延/回撤A) | `Arm3_SlowSell` A/B (买/延/回撤B) |",
            "|---|---|---|---|---|---|",
        ])
        r0 = {r["symbol"]: r for r in sec["arms"]["Arm0_Fixed_T1"]["results"]}
        r1 = {r["symbol"]: r for r in sec["arms"]["Arm1_FirstHit_All"]["results"]}
        r2 = {r["symbol"]: r for r in sec["arms"]["Arm2_FirstHit_Fortress"]["results"]}
        r3 = {r["symbol"]: r for r in sec["arms"]["Arm3_FirstHit_Fortress_SlowSell"]["results"]}
        changed = 0
        for sym, x0 in r0.items():
            x1, x2, x3 = r1[sym], r2[sym], r3[sym]
            sig0 = (x0["mode_a"]["final_nav"], x0["mode_b"]["final_nav"], x0["mode_a"]["buy_events"])
            sig1 = (x1["mode_a"]["final_nav"], x1["mode_b"]["final_nav"], x1["mode_a"]["buy_events"])
            sig2 = (x2["mode_a"]["final_nav"], x2["mode_b"]["final_nav"], x2["mode_a"]["buy_events"])
            sig3 = (x3["mode_a"]["final_nav"], x3["mode_b"]["final_nav"], x3["mode_a"]["buy_events"])
            if sig0 == sig1 == sig2 == sig3:
                continue
            changed += 1
            lines.append(
                f"| {x0['group'][0]} | `{sym}` | "
                f"{x0['mode_a']['final_nav']:.2f}/{x0['mode_b']['final_nav']:.2f} ({x0['mode_a']['buy_events']}/{x0['mode_a']['delayed_buy_events']}/{x0['mode_a']['max_drawdown']:.1%}) | "
                f"{x1['mode_a']['final_nav']:.2f}/{x1['mode_b']['final_nav']:.2f} ({x1['mode_a']['buy_events']}/{x1['mode_a']['delayed_buy_events']}/{x1['mode_a']['max_drawdown']:.1%}) | "
                f"{x2['mode_a']['final_nav']:.2f}/{x2['mode_b']['final_nav']:.2f} ({x2['mode_a']['buy_events']}/{x2['mode_a']['delayed_buy_events']}/{x2['mode_a']['max_drawdown']:.1%}) | "
                f"{x3['mode_a']['final_nav']:.2f}/{x3['mode_b']['final_nav']:.2f} ({x3['mode_a']['buy_events']}/{x3['mode_a']['delayed_buy_events']}/{x3['mode_b']['max_drawdown']:.1%}) |"
            )
        if changed == 0:
            lines.append("| — | — | 无变化 | 无变化 | 无变化 | 无变化 |")
        lines.extend([
            "",
            "### `Arm1_FirstHit_All` 延后成交明细（Mode A，相对原 `T+1` 收盘价）",
            "",
            "| 分组 | 代码 | 原 `T+1` 日期 / 收盘 | 实际首次成交日 / 收盘 | 较 `T+1` 价差 | 方向 / 份数 |",
            "|---|---|---|---|---:|---|",
        ])
        dets = sec["delayed_details_arm1"]
        if not dets:
            lines.append("| — | — | 无延后成交 | — | — | — |")
        for d in dets:
            lines.append(
                f"| {d['group'][0]} | `{d['symbol']}` | {d['t1_date']} / {d['t1_close']:.2f} | "
                f"{d['buy_date']} / {d['buy_close']:.2f} | {d['chg_vs_t1_pct']:+.2f}% | {d['side']} / {d['bullets']:.1f} |"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Run first-qualifying-day-per-quarter 4-arm backtest")
    ap.add_argument("--deliver", action="store_true")
    args = ap.parse_args()

    work_root = resolve_work_root()
    us_reg, us_data = etc._load_cached_dataset(etc.DEFAULT_US_REG, work_root)
    hk_reg, hk_data = etc._load_cached_dataset(etc.DEFAULT_CNHK_REG, work_root)

    sections: dict[str, Any] = {}
    total_leaks = 0
    for key, reg, dmap, v2_mode in (
        ("us_dcf", us_reg, us_data, "dcf"),
        ("cnhk_dcf", hk_reg, hk_data, "dcf"),
        ("us_combs_15x", us_reg, us_data, "combs_15x"),
        ("cnhk_combs_15x", hk_reg, hk_data, "combs_15x"),
    ):
        arm_evs: dict[str, Any] = {}
        scores: dict[str, Any] = {}
        for arm_name, _, cfg in ARMS:
            ev = etc._eval_universe(reg, dmap, v2_mode=v2_mode, exec_cfg=cfg)
            total_leaks += int(ev["total_data_leaks"])
            arm_evs[arm_name] = ev
        base_ev = arm_evs["Arm0_Fixed_T1"]
        for arm_name, _, _ in ARMS:
            scores[arm_name] = etc.compute_train_score(arm_evs[arm_name], base_ev)
        delayed_arm1 = _collect_delayed_details(reg, dmap, v2_mode=v2_mode, arm_cfg=ARMS[1][2])
        sections[key] = {
            "arms": arm_evs,
            "scores": scores,
            "delayed_details_arm1": delayed_arm1,
        }

    all_data = {"total_data_leaks": total_leaks, "sections": sections}
    out_dir = work_root / "val_backtest"
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "report_first_qualifying_day_v1.md"
    json_path = out_dir / "first_qualifying_day_v1.json"

    md_text = _render_md(all_data)
    md_path.write_text(md_text, encoding="utf-8")

    # Compact JSON summary (strip huge per-bar arrays not present; keep groups, scores, delayed_details)
    compact = {
        "total_data_leaks": total_leaks,
        "sections": {
            k: {
                "scores": v["scores"],
                "delayed_details_arm1": v["delayed_details_arm1"],
                "groups": {an: ae["groups"] for an, ae in v["arms"].items()},
            }
            for k, v in sections.items()
        },
    }
    json_path.write_text(json.dumps(compact, ensure_ascii=False, indent=2), encoding="utf-8")

    summary: dict[str, Any] = {"total_data_leaks": total_leaks, "report_md": str(md_path), "json": str(json_path)}
    summary["scores"] = {k: {an: sc["score"] for an, sc in v["scores"].items()} for k, v in sections.items()}
    summary["delayed_counts_arm1"] = {k: len(v["delayed_details_arm1"]) for k, v in sections.items()}

    if args.deliver:
        inbox = val_backtest._deliver_inbox(
            md_path,
            title="每季首个跌入买入区间交易日成交（每季至多 1 次）对照 · first_qualifying_day_v1",
            source_key="rehearsal://val_backtest/first_qualifying_day_v1",
        )
        summary["inbox_doc_id"] = inbox.get("doc_id")
        summary["inbox_url_path"] = inbox.get("url_path")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
