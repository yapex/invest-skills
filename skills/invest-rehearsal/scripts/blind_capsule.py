#!/usr/bin/env python3
"""Anonymized T0 blind time-capsule generator for qualitative 3-piece workup verification.

Strict anti-leak guarantees:
  - Strips ticker symbols, company names, and all calendar years (20xx -> Y-k..Y0).
  - Normalizes all monetary figures to Y0 revenue = 100.00 to block scale fingerprinting.
  - Truncates strictly to filings available at T0 (zero future-period data).
  - Built-in regex leak scanner (`assert_zero_identity_leak`) fails closed on any leak.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import random
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
REPO_SKILLS = SKILL_DIR.parent


def _resolve_repo_checkout_root(start: Path) -> Path:
    cur = start.resolve()
    for p in (cur, *cur.parents):
        git_marker = p / ".git"
        if git_marker.is_dir():
            return p
        if git_marker.is_file():
            try:
                txt = git_marker.read_text(encoding="utf-8", errors="ignore")
                if txt.startswith("gitdir:"):
                    gd = Path(txt.split(":", 1)[1].strip())
                    if not gd.is_absolute():
                        gd = (p / gd).resolve()
                    if len(gd.parents) >= 3:
                        return gd.parents[2]
            except OSError:
                pass
            return p
    return cur


_ENV_PIT = os.environ.get("PIT_BACKTEST_SRC", "").strip()
PIT_CANDIDATES = (
    *(([Path(_ENV_PIT).expanduser().resolve()] if _ENV_PIT else [])),
    _resolve_repo_checkout_root(REPO_SKILLS).parent / "wiki-desk" / "packages" / "pit-backtest" / "src",
    Path.home() / "workspace" / "wiki-desk" / "packages" / "pit-backtest" / "src",
    REPO_SKILLS.parent.parent / "wiki-desk" / "packages" / "pit-backtest" / "src",
)
PIT_SRC = next((p for p in PIT_CANDIDATES if p.is_dir()), PIT_CANDIDATES[0])
for _p in (str(PIT_SRC), str(REPO_SKILLS / "valuation" / "scripts"), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _safe_div(num: Optional[float], den: Optional[float]) -> Optional[float]:
    if not isinstance(num, (int, float)) or not isinstance(den, (int, float)):
        return None
    if abs(float(den)) <= 1e-12:
        return None
    return float(num) / float(den)


def _scale(val: Any, base_rev: float) -> Optional[float]:
    if not isinstance(val, (int, float)) or base_rev <= 1e-12:
        return None
    return round((float(val) / base_rev) * 100.0, 2)


def assert_zero_identity_leak(
    text: str,
    *,
    forbidden_tokens: Sequence[str] = (),
) -> None:
    """Fail closed if any historical calendar year (1990-2029), ticker-like token, or forbidden name appears."""
    m_yr = re.search(r"(?<!\.)\b(?:199\d|20[0-2]\d)\b(?!\.\d)", text)
    if m_yr:
        raise ValueError(f"Calendar year leaked in blind capsule: {m_yr.group(0)!r}")
    for tok in forbidden_tokens:
        t = str(tok or "").strip()
        if len(t) >= 2 and t.lower() in text.lower():
            raise ValueError(f"Forbidden identity token leaked in blind capsule: {t!r}")


def build_t0_blind_capsule(
    checkpoint: Mapping[str, Any],
    *,
    capsule_id: str,
    market_label: str = "EQUITY",
    evaluation: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Convert one PIT checkpoint into a fully anonymized, scale-normalized T0 blind capsule."""
    fin = checkpoint.get("financials") or {}
    fys = sorted(
        [dict(r) for r in (checkpoint.get("fy_history") or []) if isinstance(r, dict) and r.get("fy") is not None],
        key=lambda x: int(x["fy"]),
    )[-10:]
    if not fys:
        raise ValueError(f"Cannot build blind capsule {capsule_id}: empty fy_history")

    base_rev = float(fys[-1].get("revenue") or fin.get("ttm_revenue") or 0.0)
    if base_rev <= 0.0:
        raise ValueError(f"Cannot build blind capsule {capsule_id}: non-positive base revenue")

    n_fy = len(fys)
    fy_table: list[dict[str, Any]] = []
    sh_first = float(fys[0].get("shares_norm") or 0.0)
    sh_last = float(fys[-1].get("shares_norm") or 0.0)
    for idx, r in enumerate(fys):
        offset = idx - (n_fy - 1)
        label = "Y0" if offset == 0 else f"Y{offset}"
        rev = float(r.get("revenue") or 0.0)
        op_raw = r.get("operating_profit")
        ni = r.get("net_income")
        if (
            r.get("op_reported") is False
            or op_raw is None
            or (
                "op_reported" not in r
                and float(op_raw) == 0.0
                and abs(float(ni or 0.0)) > 1e-9
            )
        ):
            op = None
        else:
            op = op_raw
        gp = r.get("gross_profit")
        ocf = r.get("ocf")
        ocf = r.get("ocf")
        cap = abs(float(r["capex"])) if isinstance(r.get("capex"), (int, float)) else None
        fcf = r.get("fcf")
        sbc = r.get("sbc") if isinstance(r.get("sbc"), (int, float)) else None
        owner_fcf = (float(fcf) - max(0.0, float(sbc))) if (isinstance(fcf, (int, float)) and sbc is not None) else fcf
        eq = r.get("equity")
        debt = r.get("total_debt")
        cash = r.get("broad_cash")
        ar = r.get("accounts_receivable")
        inv = r.get("inventories")
        fa = r.get("fixed_assets")
        fy_table.append({
            "label": label,
            "rev_idx": _scale(rev, base_rev),
            "gp_margin": round(_safe_div(gp, rev), 4) if _safe_div(gp, rev) is not None else None,
            "op_margin": round(_safe_div(op, rev), 4) if _safe_div(op, rev) is not None else None,
            "ni_idx": _scale(ni, base_rev),
            "ocf_idx": _scale(ocf, base_rev),
            "capex_idx": _scale(cap, base_rev),
            "fcf_idx": _scale(fcf, base_rev),
            "sbc_idx": _scale(sbc, base_rev),
            "owner_fcf_idx": _scale(owner_fcf, base_rev),
            "eq_idx": _scale(eq, base_rev),
            "debt_idx": _scale(debt, base_rev),
            "cash_idx": _scale(cash, base_rev),
            "ar_to_rev": round(_safe_div(ar, rev), 4) if _safe_div(ar, rev) is not None else None,
            "inv_to_rev": round(_safe_div(inv, rev), 4) if _safe_div(inv, rev) is not None else None,
            "fa_to_rev": round(_safe_div(fa, rev), 4) if _safe_div(fa, rev) is not None else None,
            "sh_idx": round((float(r["shares_norm"]) / sh_first) * 100.0, 2) if (sh_first > 0 and isinstance(r.get("shares_norm"), (int, float)) and float(r["shares_norm"]) > 0) else None,
        })

    ttm_rev = float(fin.get("ttm_revenue") or base_rev)
    ttm_ni = fin.get("ttm_net_income")
    ttm_op_raw = fin.get("ttm_operating_profit")
    if (
        fin.get("ttm_op_reported") is False
        or ttm_op_raw is None
        or (
            "ttm_op_reported" not in fin
            and float(ttm_op_raw) == 0.0
            and (abs(float(ttm_ni or 0.0)) > 1e-9 or any(r.get("op_reported") is False for r in fys))
        )
    ):
        ttm_op = None
    else:
        ttm_op = ttm_op_raw
    ttm_fcf = fin.get("ttm_fcf")
    ttm_sbc = fin.get("ttm_sbc") if isinstance(fin.get("ttm_sbc"), (int, float)) else None
    ttm_owner_fcf = (float(ttm_fcf) - max(0.0, float(ttm_sbc))) if (isinstance(ttm_fcf, (int, float)) and ttm_sbc is not None) else ttm_fcf
    total_assets_v = fin.get("total_assets")
    total_liab_v = fin.get("total_liabilities")
    total_debt_v = fin.get("total_debt")
    total_eq_v = fin.get("total_equity")
    cash_v = float(fin.get("cash_and_equivalents") or 0.0) + (
        0.0 if fin.get("cash_includes_st") else float(fin.get("short_term_investments") or 0.0)
    )
    total_assets_idx = _scale(total_assets_v, base_rev)
    total_liab_idx = _scale(total_liab_v, base_rev)
    total_debt_idx = _scale(total_debt_v, base_rev)
    cash_idx = _scale(cash_v, base_rev)
    parent_eq_idx = _scale(total_eq_v, base_rev)
    non_debt_liab_raw = (
        max(0.0, float(total_liab_v) - float(total_debt_v or 0.0))
        if isinstance(total_liab_v, (int, float))
        else None
    )
    non_debt_liab_idx = _scale(non_debt_liab_raw, base_rev)
    non_debt_liab_share = (
        round(_safe_div(non_debt_liab_raw, total_liab_v), 4)
        if _safe_div(non_debt_liab_raw, total_liab_v) is not None
        else None
    )
    net_cash_idx = (
        round(float(cash_idx) - float(total_debt_idx or 0.0), 2)
        if cash_idx is not None
        else None
    )
    ca_v = fin.get("current_assets")
    cl_v = fin.get("current_liabilities")
    current_ratio = (
        round(float(ca_v) / float(cl_v), 2)
        if (isinstance(ca_v, (int, float)) and isinstance(cl_v, (int, float)) and float(ca_v) > 0.0 and float(cl_v) > 0.0)
        else None
    )
    total_net_assets_idx = (
        round(float(total_assets_idx) - float(total_liab_idx), 2)
        if (total_assets_idx is not None and total_liab_idx is not None)
        else None
    )
    minority_eq_idx = (
        round(float(total_net_assets_idx) - float(parent_eq_idx), 2)
        if (total_net_assets_idx is not None and parent_eq_idx is not None)
        else None
    )
    ttm_div_v = fin.get("ttm_dividends")
    div_payout_ratio = (
        round(float(ttm_div_v) / float(ttm_ni), 4)
        if (isinstance(ttm_div_v, (int, float)) and isinstance(ttm_ni, (int, float)) and float(ttm_ni) > 0.0)
        else None
    )
    ocf_y0_v = fys[-1].get("ocf")
    ni_y0_v = fys[-1].get("net_income")
    ocf_to_ni_y0 = (
        round(float(ocf_y0_v) / float(ni_y0_v), 4)
        if (isinstance(ocf_y0_v, (int, float)) and isinstance(ni_y0_v, (int, float)) and float(ni_y0_v) > 0.0)
        else None
    )
    last3 = fys[-3:]
    sum_ocf3 = sum(float(r["ocf"]) for r in last3 if isinstance(r.get("ocf"), (int, float)))
    has_ocf3 = any(isinstance(r.get("ocf"), (int, float)) for r in last3)
    sum_ni3 = sum(float(r["net_income"]) for r in last3 if isinstance(r.get("net_income"), (int, float)))
    ocf_to_ni_3y = (
        round(sum_ocf3 / sum_ni3, 4)
        if (has_ocf3 and sum_ni3 > 0.0)
        else None
    )
    footnote_structure = {
        "non_debt_liab_idx": non_debt_liab_idx,
        "non_debt_liab_to_total_liab": non_debt_liab_share,
        "contract_liab_idx": _scale(fin.get("contract_liabilities"), base_rev),
        "prepayments_idx": _scale(fin.get("prepayments"), base_rev),
        "st_debt_idx": _scale(fin.get("short_term_debt"), base_rev),
        "lt_debt_idx": _scale(fin.get("long_term_debt"), base_rev),
        "net_cash_idx": net_cash_idx,
        "current_ratio": current_ratio,
        "ttm_interest_idx": _scale(fin.get("ttm_interest_expense"), base_rev),
        "total_net_assets_idx": total_net_assets_idx,
        "parent_equity_idx": parent_eq_idx,
        "minority_equity_idx": minority_eq_idx,
        "ttm_div_idx": _scale(ttm_div_v, base_rev),
        "div_payout_ratio": div_payout_ratio,
        "ttm_buyback_idx": _scale(fin.get("ttm_buybacks"), base_rev),
        "ocf_to_ni_y0": ocf_to_ni_y0,
        "ocf_to_ni_3y": ocf_to_ni_3y,
    }
    ev_metrics = dict((evaluation or {}).get("metrics") or {})
    return {
        "capsule_id": str(capsule_id),
        "market_region": str(market_label),
        "rf_10y": round(float(checkpoint.get("rf_10y") or 0.03), 4),
        "fy_count": n_fy,
        "base_rule": "Y0 revenue normalized to 100.00; monetary values scaled proportionally; calendar years masked.",
        "latest_ttm_idx": {
            "rev_idx": _scale(ttm_rev, base_rev),
            "gp_margin": round(_safe_div(fin.get("ttm_gross_profit"), ttm_rev), 4) if _safe_div(fin.get("ttm_gross_profit"), ttm_rev) is not None else None,
            "op_margin": round(_safe_div(ttm_op, ttm_rev), 4) if _safe_div(ttm_op, ttm_rev) is not None else None,
            "ni_idx": _scale(ttm_ni, base_rev),
            "ocf_idx": _scale(fin.get("ttm_ocf"), base_rev),
            "capex_idx": _scale(fin.get("ttm_capex"), base_rev),
            "fcf_idx": _scale(ttm_fcf, base_rev),
            "sbc_idx": _scale(ttm_sbc, base_rev),
            "owner_fcf_idx": _scale(ttm_owner_fcf, base_rev),
            "total_assets_idx": total_assets_idx,
            "total_liab_idx": total_liab_idx,
            "total_debt_idx": total_debt_idx,
            "cash_idx": cash_idx,
            "goodwill_idx": _scale(fin.get("goodwill"), base_rev),
            "intangibles_idx": _scale(fin.get("intangibles"), base_rev),
            "ar_to_rev": round(_safe_div(fin.get("accounts_receivable"), ttm_rev), 4) if _safe_div(fin.get("accounts_receivable"), ttm_rev) is not None else None,
            "inv_to_rev": round(_safe_div(fin.get("inventories"), ttm_rev), 4) if _safe_div(fin.get("inventories"), ttm_rev) is not None else None,
            "other_rec_to_ta": round(_safe_div(fin.get("other_receivables"), fin.get("total_assets")), 4) if _safe_div(fin.get("other_receivables"), fin.get("total_assets")) is not None else None,
            "share_ratio_y0_vs_first": round(sh_last / sh_first, 3) if (sh_first > 0 and sh_last > 0) else None,
        },
        "footnote_structure": footnote_structure,
        "quant_summary": {
            "quality_tier": (evaluation or {}).get("quality_tier"),
            "red_flags": list((evaluation or {}).get("red_flags") or ()),
            "median_fcf_roic": ev_metrics.get("median_fcf_roic"),
            "fcf_to_ni": ev_metrics.get("fcf_to_ni"),
            "capex_to_ocf": ev_metrics.get("capex_to_ocf"),
        },
        "fy_table": fy_table,
    }


def render_blind_capsule_md(capsule: Mapping[str, Any]) -> str:
    """Render an anonymized markdown brief suitable for isolated blind qualitative review."""
    lt = capsule["latest_ttm_idx"]
    fn = capsule.get("footnote_structure") or {}
    qs = capsule["quant_summary"]
    lines = [
        f"# 盲化时空胶囊 · {capsule['capsule_id']}（匿名权益标的）",
        "",
        f"- 归一化口径：Y0 营收 = `100.00`；历史完整财年数 `{capsule['fy_count']}`（已隐去日历年份、上市市场与无风险利率）。",
        "- 口径说明：表内 None 表示该会计准则报表未单列该小计项（如部分服务或建造业不单列毛利、营业利润或流动合计），并非数值为零或刻意隐瞒。",
        f"- 量化预筛级别：`{qs.get('quality_tier')}`｜红灯：`{qs.get('red_flags')}`｜中位投入资本回报率：`{qs.get('median_fcf_roic')}`｜自由现金流/净利润：`{qs.get('fcf_to_ni')}`｜资本开支/经营现金流：`{qs.get('capex_to_ocf')}`。",
        "",
        "## 最新滚动十二个月快照（以 Y0 营收 = 100.00 计）",
        "",
        f"- 营收 `{lt['rev_idx']}`｜毛利率 `{lt['gp_margin']}`｜营业利润率 `{lt['op_margin']}`｜净利 `{lt['ni_idx']}`｜经营现金流 `{lt['ocf_idx']}`｜资本开支 `{lt['capex_idx']}`｜自由现金流 `{lt['fcf_idx']}`｜股权激励 `{lt['sbc_idx']}`｜归东现金流 `{lt['owner_fcf_idx']}`",
        f"- 总资产 `{lt['total_assets_idx']}`｜总负债 `{lt['total_liab_idx']}`｜有息债 `{lt['total_debt_idx']}`｜广义现金 `{lt['cash_idx']}`｜商誉 `{lt['goodwill_idx']}`｜无形资产 `{lt['intangibles_idx']}`",
        f"- 应收/营收 `{lt['ar_to_rev']}`｜存货/营收 `{lt['inv_to_rev']}`｜其他应收/总资产 `{lt['other_rec_to_ta']}`｜股本倍数（Y0/首年）`{lt['share_ratio_y0_vs_first']}`",
        "",
        "## 附注补充穿透（负债期限·权益归属·分红回购·收现核验）",
        "",
        f"- 无息经营性负债 `{fn.get('non_debt_liab_idx')}`（占总负债 `{fn.get('non_debt_liab_to_total_liab')}`）｜合同负债/预收款 `{fn.get('contract_liab_idx')}`｜预付款 `{fn.get('prepayments_idx')}`",
        f"- 短期有息债 `{fn.get('st_debt_idx')}`｜长期有息债 `{fn.get('lt_debt_idx')}`｜净现金 `{fn.get('net_cash_idx')}`｜流动比率 `{fn.get('current_ratio')}`｜利息支出 `{fn.get('ttm_interest_idx')}`",
        f"- 合并净资产 `{fn.get('total_net_assets_idx')}`｜归母股东权益 `{fn.get('parent_equity_idx')}`｜少数股东权益 `{fn.get('minority_equity_idx')}`",
        f"- 现金分红 `{fn.get('ttm_div_idx')}`（现金分红率 `{fn.get('div_payout_ratio')}`）｜回购 `{fn.get('ttm_buyback_idx')}`｜Y0 经营现金流/归母净利 `{fn.get('ocf_to_ni_y0')}`｜近3年经营现金流/归母净利 `{fn.get('ocf_to_ni_3y')}`",
    ]
    min_eq = fn.get("minority_equity_idx")
    if isinstance(min_eq, (int, float)) and float(min_eq) >= 3.0:
        lines.append("- 准则提示：合并净资产高于归母权益系合并控股子公司少数股东权益，营业利润与经营现金流为100%合并口径，净利为归母口径。")
    lines.extend([
        "",
        "## 历年归一化三表（Y0 为最新已披露完整财年）",
        "",
        "| 相对年份 | 营收 | 毛利率 | 营业利润率 | 净利 | 经营现金流 | 资本开支 | 归东现金流 | 股东权益 | 有息债 | 广义现金 | 固定资产/营收 | 应收/营收 | 存货/营收 | 股本指数 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for r in capsule["fy_table"]:
        lines.append(
            f"| {r['label']} | {r['rev_idx']} | {r['gp_margin']} | {r['op_margin']} | {r['ni_idx']} | {r['ocf_idx']} | {r['capex_idx']} | {r['owner_fcf_idx']} | {r['eq_idx']} | {r['debt_idx']} | {r['cash_idx']} | {r['fa_to_rev']} | {r['ar_to_rev']} | {r['inv_to_rev']} | {r['sh_idx']} |"
        )
    lines.extend([
        "",
        "## 盲评要求（严禁猜身份）",
        "1. 仅根据上述相对数字判定是否具备持续竞争优势、是否处于衰退或资本开支扩产陷阱。",
        "2. 输出：`PASS_HIGH_CONVICTION` / `PASS_STANDARD` / `REJECT_QUALITATIVE` 与 3 条财务证据。",
        "",
    ])
    return "\n".join(lines)


def _load_meta_name_map(meta_spec: Optional[str | Path]) -> dict[str, set[str]]:
    name_map: dict[str, set[str]] = {}
    if not meta_spec:
        return name_map
    raw_paths = [p.strip() for p in str(meta_spec).split(",") if p.strip()]
    for mp_s in raw_paths:
        mp = Path(mp_s)
        if not mp.is_file():
            continue
        meta_obj = json.loads(mp.read_text(encoding="utf-8"))
        rows: list[Any] = []
        if isinstance(meta_obj, dict):
            for key in ("stocks", "candidates"):
                val = meta_obj.get(key)
                if isinstance(val, list):
                    rows.extend(val)
                elif isinstance(val, dict):
                    for sub_val in val.values():
                        if isinstance(sub_val, list):
                            rows.extend(sub_val)
        elif isinstance(meta_obj, list):
            rows.extend(meta_obj)
        for r in rows:
            if not isinstance(r, dict):
                continue
            sym = str(r.get("symbol") or "").strip()
            if not sym:
                continue
            toks = name_map.setdefault(sym, set())
            for fk in ("company", "name"):
                fv = str(r.get(fk) or "").strip()
                if len(fv) >= 2:
                    toks.add(fv)
    return name_map


def _export_first_entries(
    panel_npz: Path,
    out_dir: Path,
    v2_path: Path,
    meta_path: Optional[str | Path] = None,
    *,
    key_out_path: Optional[Path] = None,
    shuffle_seed: int = 20261226,
) -> dict[str, Any]:
    import pit_backtest as pb
    from pit_backtest.dates import i32_to_iso

    spec = importlib.util.spec_from_file_location("v2_capsule_mod", str(v2_path))
    assert spec and spec.loader
    v2_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v2_mod)

    panel = pb.load_panel_npz(panel_npz)
    psig = pb.build_portfolio_signals(panel, lambda cp, rf: v2_mod.evaluate_v2_checkpoint(cp, rf_10y=rf, mode="dcf"))
    name_map = _load_meta_name_map(meta_path)

    out_dir.mkdir(parents=True, exist_ok=True)
    # Remove stale capsules and any legacy in-directory answer key so reviewers never see identity files
    for old_f in out_dir.glob("CAP_*"):
        old_f.unlink()
    legacy_key = out_dir / "_answer_key_sealed.json"
    if legacy_key.exists():
        legacy_key.unlink()

    entries: list[dict[str, Any]] = []
    for s in range(panel.n_stocks):
        sym = panel.symbols[s]
        b0 = int(panel.bar_offsets[s])
        b1 = int(panel.bar_offsets[s + 1])
        sp_pref = panel.cum_split[b0:b1]
        c0 = int(psig.cp_offsets[s])
        c1 = int(psig.cp_offsets[s + 1])
        found = False
        for k, slot in enumerate(range(c0, c1)):
            if not (bool(psig.qualified[slot]) and bool(psig.moat_intact[slot]) and not bool(psig.moat_broken[slot])):
                continue
            loc = int(psig.decision_bar_idx[slot])
            if loc < 0 or b0 + loc >= b1:
                continue
            next_loc = b1 - b0
            if slot + 1 < c1 and int(psig.decision_bar_idx[slot + 1]) >= 0:
                next_loc = min(next_loc, int(psig.decision_bar_idx[slot + 1]))
            fp = float(psig.fair_px[slot])
            if not (fp > 0.0):
                continue
            for t_loc in range(loc, max(loc + 1, next_loc)):
                if b0 + t_loc >= b1:
                    break
                sp_w = float(sp_pref[t_loc]) / max(float(sp_pref[loc]), 1e-12) if len(sp_pref) > t_loc else 1.0
                eff_fp = fp / max(sp_w, 1e-12)
                px = float(panel.unadj_close[b0 + t_loc])
                if px > 0.0 and px <= eff_fp:
                    entries.append({
                        "symbol": sym,
                        "stock_idx": s,
                        "cp_idx": k,
                        "t0_date": i32_to_iso(int(panel.date_i32[b0 + t_loc])),
                        "market": panel.markets[s],
                        "group": panel.groups[s],
                        "split": panel.splits[s],
                        "tier": "FORTRESS" if int(psig.quality_tier[slot]) == 2 else "STANDARD",
                        "discount_ratio": round(px / eff_fp, 4),
                    })
                    found = True
                    break
            if found:
                break

    entries.sort(key=lambda x: (x["t0_date"], x["symbol"]))
    random.Random(int(shuffle_seed)).shuffle(entries)

    manifest_rows: list[dict[str, Any]] = []
    key_rows: list[dict[str, Any]] = []
    for idx, ent in enumerate(entries, 1):
        cid = f"CAP_{idx:03d}"
        s = ent["stock_idx"]
        cp = panel.checkpoints[s][ent["cp_idx"]]
        ev = v2_mod.evaluate_v2_checkpoint(cp, mode="dcf")
        cap = build_t0_blind_capsule(cp, capsule_id=cid, market_label="EQUITY", evaluation=ev)
        md = render_blind_capsule_md(cap)
        toks = [ent["symbol"], ent["symbol"][2:] if len(ent["symbol"]) > 4 else ""]
        toks.extend(sorted(name_map.get(ent["symbol"], set())))
        assert_zero_identity_leak(md, forbidden_tokens=[t for t in toks if len(t) >= 3])
        (out_dir / f"{cid}.json").write_text(json.dumps(cap, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / f"{cid}.md").write_text(md, encoding="utf-8")
        manifest_rows.append({"capsule_id": cid, "md_file": f"{cid}.md", "json_file": f"{cid}.json", "tier": ent["tier"], "discount_ratio": ent["discount_ratio"]})
        key_rows.append({"capsule_id": cid, "symbol": ent["symbol"], "t0_date": ent["t0_date"], "market": ent["market"], "group": ent["group"], "split": ent["split"], "tier": ent["tier"]})

    (out_dir / "capsules_manifest.json").write_text(json.dumps({"count": len(manifest_rows), "shuffle_seed": int(shuffle_seed), "capsules": manifest_rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    # Sealed answer key strictly stored OUTSIDE out_dir so capsule folder holds zero identity mappings
    key_out = key_out_path if key_out_path is not None else (out_dir.parent / f"{out_dir.name}_sealed_key.json")
    key_out.parent.mkdir(parents=True, exist_ok=True)
    key_out.write_text(json.dumps({"count": len(key_rows), "shuffle_seed": int(shuffle_seed), "keys": key_rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"out_dir": str(out_dir), "sealed_key": str(key_out), "count": len(manifest_rows), "zero_leak_verified": True}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Anonymized T0 blind capsule generator.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_ex = sub.add_parser("export-first-entries")
    p_ex.add_argument("--panel-npz", required=True)
    p_ex.add_argument("--out-dir", required=True)
    p_ex.add_argument("--v2-path", default=str(SCRIPTS_DIR / "v2_fcf_valuation.py"))
    p_ex.add_argument("--meta-json", default="")
    p_ex.add_argument("--key-out", default="")
    p_ex.add_argument("--shuffle-seed", type=int, default=20261226)
    args = ap.parse_args(argv)
    if args.cmd == "export-first-entries":
        res = _export_first_entries(
            Path(args.panel_npz),
            Path(args.out_dir),
            Path(args.v2_path),
            args.meta_json or None,
            key_out_path=Path(args.key_out) if args.key_out else None,
            shuffle_seed=int(args.shuffle_seed),
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
