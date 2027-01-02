#!/usr/bin/env python3
"""3r-framework per-ring compiler: runs 6 core calculators and emits brief_3r.md + precalc/3r_summary.json."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import _common  # noqa: E402
import capital_allocation  # noqa: E402
import combs_fcf_screen  # noqa: E402
import dcf_scenario  # noqa: E402
import pricing_power  # noqa: E402

_DC = _common._shared_locator.load_local_module(_common.SHARED_SCRIPTS / "dossier_core.py", "invest_shared_dossier_core")

SKILL_DIR = _SCRIPT_DIR.parent


def _run_3r_calculators(
    bundle_path: Path,
    precalc_dir: Path,
    *,
    fx_rate: Optional[float] = None,
    shares_raw: Optional[float] = None,
) -> tuple[bool, str]:
    cmd = [sys.executable, "-B", str(_SCRIPT_DIR / "run_3r_check.py"), str(bundle_path), "--skip-validate"]
    if fx_rate is not None and fx_rate > 0:
        cmd.extend(["--fx", f"{fx_rate:.6f}"])
    if shares_raw is not None and shares_raw > 0:
        cmd.extend(["--shares", str(int(round(shares_raw)))])
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
    )
    txt = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
    (precalc_dir / "3r_check.txt").write_text(txt, encoding="utf-8")
    ok_calc = proc.returncode == 0
    if (
        not ok_calc
        and "[汇总] 1/6 个核心计算器失败：roiic.py(exit 1)" in txt
        and "FATAL: 有效年度不足6年" in txt
    ):
        ok_calc = True
    return ok_calc, txt


def _period_ord_key(period_str: Optional[str]) -> tuple[int, int]:
    if not period_str:
        return (0, 0)
    canon = _common.canonical_period(period_str) or ""
    parts = _common.period_parts(canon)
    if parts:
        yr, suf, _ = parts
        ord_v = {"FY": 5, "Q4": 4, "H2": 4, "Q3": 3, "Q2": 2, "H1": 2, "Q1": 1}.get(suf, 0)
        return (yr, ord_v)
    m = re.search(r"(20\d{2})", str(period_str))
    yr = int(m.group(1)) if m else 0
    low = str(period_str).lower()
    if "_an" in low or "_ar" in low or "年" in low:
        return (yr, 5)
    if "_q3" in low or "q3" in low:
        return (yr, 3)
    if "_h1" in low or "_hb" in low or "_ir" in low or "q2" in low or "中" in low:
        return (yr, 2)
    if "_q1" in low or "q1" in low:
        return (yr, 1)
    return (yr, 0)


def _resolve_shares_yi(
    bundle: dict[str, Any],
    dossier: dict[str, Any],
    eff_period: str,
) -> Optional[float]:
    sh_series = [(p, float(v)) for p, v in _common.series(bundle, "total_shares") if isinstance(v, (int, float)) and v > 0]
    sh_series.sort(key=lambda item: _period_ord_key(item[0]))
    bundle_p, bundle_val = sh_series[-1] if sh_series else (None, None)
    bundle_yi = round(bundle_val / _common.YI, 4) if bundle_val is not None else None

    supp = dossier.get("filing_supplemental") or {}
    supp_yi = supp.get("latest_shares_yi")
    if isinstance(supp_yi, (int, float)) and supp_yi > 0:
        src_file = ((supp.get("sources") or {}).get("latest_shares_yi") or {}).get("file") or ""
        src_ord = _period_ord_key(src_file)
        if bundle_yi is None or (src_ord > (0, 0) and src_ord >= _period_ord_key(bundle_p)):
            return round(float(supp_yi), 4)
    return bundle_yi


def _compute_ttm_parent_np_yi(bundle: dict[str, Any], eff_period: str) -> Optional[float]:
    np_map = {p: float(v) for p, v in _common.series(bundle, "parent_net_profit") if isinstance(v, (int, float))}
    canon = _common.canonical_period(eff_period) or eff_period
    parts = _common.period_parts(canon)
    if not parts:
        return None
    yr, suf, _ = parts
    if suf == "FY" and canon in np_map:
        return round(np_map[canon] / _common.YI, 2)
    prev_p = _common.canonical_period(_common.prev_year(canon) or "")
    prev_fy = _common.canonical_period(f"FY{yr - 1}") or f"FY{yr - 1}"
    if suf in ("Q1", "Q2", "H1", "Q3") and canon in np_map and prev_p and prev_p in np_map and prev_fy in np_map:
        ttm_raw = np_map[prev_fy] + np_map[canon] - np_map[prev_p]
        return round(ttm_raw / _common.YI, 2)
    return None


def _derive_default_payout(
    bundle: dict[str, Any],
    cap_ledger: dict[str, Any],
) -> Optional[float]:
    years = list(cap_ledger.get("years") or [])[:3]
    py = cap_ledger.get("per_year") or {}
    np_fy = _common.fy(bundle, "parent_net_profit")
    ret_sum = 0.0
    np_sum = 0.0
    any_ret_field = False
    for y in years:
        row = py.get(str(y)) or {}
        div_v = row.get("dividends_yi")
        bb_v = row.get("buyback_yi")
        np_raw = np_fy.get(y)
        if (div_v is None and bb_v is None) or np_raw is None or np_raw <= 0:
            continue
        any_ret_field = True
        ret_sum += float(div_v or 0.0) + float(bb_v or 0.0)
        np_sum += float(np_raw) / _common.YI
    if not any_ret_field or np_sum <= 0:
        return None
    if ret_sum <= 0:
        return 0.0
    return round(min(0.95, max(0.05, ret_sum / np_sum)), 2)


def _run_buyback_percentile_optional(bundle_path: Path, dossier: dict[str, Any], precalc_dir: Path) -> str:
    cand_dirs: list[Path] = []
    meta_mat = (dossier.get("meta") or {}).get("materials_dir")
    if meta_mat:
        cand_dirs.append(Path(str(meta_mat)))
    cand_dirs.extend([bundle_path.parent.parent / "materials", bundle_path.parent])
    bb_files: list[Path] = []
    for d in cand_dirs:
        if d.is_dir():
            bb_files.extend(sorted(d.rglob("*buyback*.json")))
    if not bb_files:
        return ""
    proc = subprocess.run(
        [sys.executable, "-B", str(_SCRIPT_DIR / "buyback_percentile.py"), str(bundle_path), "--buyback-file", str(bb_files[0])],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
    )
    if proc.returncode == 0 and proc.stdout.strip():
        txt = proc.stdout.strip()
        (precalc_dir / "buyback_percentile.txt").write_text(txt, encoding="utf-8")
        return txt
    return ""


def _build_ten_year_rows(bundle: dict[str, Any]) -> tuple[list[int], dict[str, dict[str, Optional[float]]]]:
    meta = bundle.get("meta") or {}
    mkt = _common.normalize_market(meta.get("market"))
    spec = _common.get_market_spec(mkt)

    rev_map: dict[int, float] = {}
    for rf in spec["revenue_fields"]:
        cand = _common.fy(bundle, rf)
        if cand:
            rev_map = cand
            break

    np_map = _common.fy(bundle, "parent_net_profit")
    ocf_map = _common.fy(bundle, "operating_cash_flow")
    capex_map = _common.fy(bundle, "capital_expenditure")
    gp_map = _common.fy(bundle, "gross_profit")
    cost_map = _common.fy(bundle, "operating_cost")
    eq_map = _common.fy(bundle, "parent_equity") or _common.fy(bundle, "total_equity")
    exp_field = "sga_expense" if mkt == "us" else "sell_expense"
    exp_map = _common.fy(bundle, exp_field)

    years = sorted(set(rev_map) | set(np_map), reverse=True)[:10]
    metrics: dict[str, dict[str, Optional[float]]] = {}
    for y in years:
        rev = rev_map.get(y)
        npv = np_map.get(y)
        ocf = ocf_map.get(y)
        cap = capex_map.get(y)
        gp = gp_map.get(y) if y in gp_map else ((rev - cost_map[y]) if (rev is not None and y in cost_map) else None)
        eq = eq_map.get(y)
        expv = exp_map.get(y)

        gm = (gp / rev * 100.0) if (gp is not None and rev) else None
        exp_pct = (abs(expv) / rev * 100.0) if (expv is not None and rev) else None
        spread = (gm - exp_pct) if (gm is not None and exp_pct is not None) else None
        roe = (npv / eq * 100.0) if (npv is not None and eq) else None
        ocf_np = (ocf / npv) if (ocf is not None and npv) else None

        metrics[str(y)] = {
            "revenue_yi": round(rev / _common.YI, 2) if rev is not None else None,
            "parent_np_yi": round(npv / _common.YI, 2) if npv is not None else None,
            "ocf_yi": round(ocf / _common.YI, 2) if ocf is not None else None,
            "capex_yi": round(abs(cap) / _common.YI, 2) if cap is not None else None,
            "gross_margin_pct": round(gm, 1) if gm is not None else None,
            "gross_sell_spread_pct": round(spread, 1) if spread is not None else None,
            "roe_pct": round(roe, 1) if roe is not None else None,
            "ocf_to_np": round(ocf_np, 2) if ocf_np is not None else None,
        }
    return years, metrics


def _detect_adapters(bundle: dict[str, Any], pp_summary: dict[str, Any]) -> list[str]:
    meta = bundle.get("meta") or {}
    ind = str(meta.get("industry") or meta.get("sector") or "")
    adapters: list[str] = []
    if any(k in ind for k in ("电力", "水电", "燃气", "公用", "Utility")):
        adapters.append("adapters/regulated-utility.md")
    if any(k in ind for k in ("化工", "钢铁", "煤炭", "周期", "机械", "能源", "制造")):
        adapters.append("adapters/heavy-asset-g3.md")
    return adapters


def _summarize_3r_check(calc_txt: str, per_section_limit: int = 440) -> str:
    """Keep header + conclusion/verdict tail of ALL 6 run_3r_check sections without mid-run truncation."""
    if not calc_txt.strip():
        return "（无计算器输出）"
    parts = re.split(r"(?=^={6,}\s*\[\d+/\d+\][^\n]*={6,}$)", calc_txt.strip(), flags=re.M)
    rendered: list[str] = []
    for part in parts:
        chunk = part.strip()
        if not chunk:
            continue
        if len(chunk) <= per_section_limit:
            rendered.append(chunk)
            continue
        lines = chunk.splitlines()
        head = lines[:4]
        head_txt = "\n".join(head)
        marker = "  ...（逐年明细已并入上方总表，保留计算器核心判语与预警如下）..."
        rem = per_section_limit - len(head_txt) - len(marker) - 4
        tail_lines: list[str] = []
        used = 0
        for ln in reversed(lines[4:]):
            cost = len(ln) + 1
            if used + cost > rem and tail_lines:
                break
            tail_lines.append(ln)
            used += cost
        tail_lines.reverse()
        rendered.append("\n".join([head_txt, marker, *tail_lines]))
    return "\n\n".join(rendered)


def _compute_buyback_pe_timing(
    bundle: dict[str, Any],
    bb_by_year: dict[int, float],
) -> tuple[Optional[float], str]:
    """Compute value-weighted PE-TTM percentile across positive buyback years (Thorndike timing)."""
    return capital_allocation.compute_buyback_pe_timing(bundle, bb_by_year)


def _build_outsiders_capital_ledger(bundle: dict[str, Any], dossier: dict[str, Any]) -> dict[str, Any]:
    """Compile 10-year 5-lever The Outsiders capital allocation ledger from bundle + manifest."""
    return capital_allocation.compute_capital_allocation_ledger(
        bundle,
        xbrl_supplemental=dossier.get("xbrl_supplemental") or {},
    )


_BOILERPLATE_RISK_RE = re.compile(
    r"^\s*(?:L\d+:\s*)?(?:我們可能無法實現|我们可能无法实现|風險因素|风险因素|Risk\s+Factors|Forward[- ]Looking\s+Statements|我們面臨|我们面临)",
    re.IGNORECASE,
)


def _filter_boilerplate_excerpt(excerpt: str, category: str) -> str:
    if category not in ("ma_divestiture", "strategy_candor", "capital_allocation"):
        return excerpt
    kept: list[str] = []
    for ln in excerpt.splitlines():
        if _BOILERPLATE_RISK_RE.search(ln) and not re.search(r"\d", ln):
            continue
        kept.append(ln)
    return "\n".join(kept).strip() or excerpt


def _extract_wave1_risk_note(wave1_paths: Sequence[Path]) -> str:
    if not wave1_paths:
        return ""
    key_pat = re.compile(
        r"^(?:#{1,3}\s+|[-*]\s*(?:✅|❓|❌|⚠️)|[^\n]*?(?:综合判定|最大未排除疑点|硬伤红灯|排险红灯|判断—证伪|核心财务印证))",
    )
    chunks: list[str] = []
    for p in wave1_paths:
        if not p.is_file():
            continue
        raw = p.read_text(encoding="utf-8", errors="ignore").strip()
        if p.suffix.lower() == ".json":
            try:
                obj = json.loads(raw)
                rg = obj.get("risk_gate") if isinstance(obj, dict) and isinstance(obj.get("risk_gate"), dict) else obj
                if isinstance(rg, dict):
                    parts = [
                        f"风险档位={rg.get('tier_label') or rg.get('tier_code') or rg.get('verdict') or '未知'}",
                        f"总判={rg.get('headline') or ''}",
                        f"红灯={rg.get('red_flags') or rg.get('solvency_red_flags') or '无'}",
                        f"最大疑点={rg.get('top_doubt') or ''}",
                    ]
                    chunks.append(f"### 来自 `{p.name}`\n- " + "｜".join(x for x in parts if x.split("=", 1)[-1]))
                    continue
            except Exception:
                pass
        non_empty = [ln.rstrip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("|---")]
        key_lines = [ln for ln in non_empty if key_pat.search(ln)]
        kept = key_lines[:10] if len(key_lines) >= 2 else non_empty[:8]
        chunks.append(f"### 来自 `{p.name}`\n" + "\n".join(kept)[:600])
    return "\n\n".join(chunks)[:900]


def _select_qualitative_evidence(
    evidence_registry: Sequence[dict[str, Any]],
    budget_chars: int = 3400,
    excerpt_limit: int = 320,
) -> list[dict[str, Any]]:
    """Per-category guaranteed quota + cross-year longitudinal coverage so key categories are never starved."""
    cat_order = (
        "prior_moat_anchor",
        "companion_returns",
        "companion_db",
        "governance_proxy",
        "capital_allocation",
        "strategy_candor",
        "ma_divestiture",
        "transcript_remarks",
        "transcript_qa",
        "transcript_prior",
        "transcript_quant",
        "balance_notes",
        "commitments",
        "historical_intel",
        "segments",
        "mda_profitability",
        "expense_nature",
        "audit_governance",
    )
    deduped: list[dict[str, Any]] = []
    seen_sigs: set[Any] = set()
    for ev in evidence_registry:
        sig = (ev.get("ref_num"), ev.get("file"), ev.get("line_start"), ev.get("line_end"))
        if sig in seen_sigs:
            continue
        seen_sigs.add(sig)
        cat = str(ev.get("category") or "")
        ex = _filter_boilerplate_excerpt(str(ev.get("excerpt") or ""), cat)
        if not ex:
            continue
        ev_copy = dict(ev)
        ev_copy["excerpt"] = ex
        deduped.append(ev_copy)

    by_cat: dict[str, list[dict[str, Any]]] = {}
    for ev in deduped:
        by_cat.setdefault(str(ev.get("category") or ""), []).append(ev)

    chosen: list[dict[str, Any]] = []
    rendered_eids: set[Any] = set()
    used = 0

    def _try_add(ev: dict[str, Any], cap: int) -> bool:
        nonlocal used
        rn = ev.get("ref_num")
        if rn in rendered_eids:
            return False
        cost = len(str(ev.get("excerpt") or "")[:cap]) + 80
        if used + cost > budget_chars and chosen:
            return False
        chosen.append(ev)
        rendered_eids.add(rn)
        used += cost
        return True

    # Pass 1: guarantee at least 1 item per present key category
    for cat in cat_order:
        items = by_cat.get(cat) or []
        if items:
            _try_add(items[0], excerpt_limit)

    # Pass 2: guarantee cross-year longitudinal coverage (e.g., 2024/2023 annual filings)
    seen_years: set[str] = set()
    for ev in chosen:
        ym = re.search(r"[_\-](20\d{2})[_\-]", str(ev.get("file") or ""))
        if ym:
            seen_years.add(ym.group(1))
    for ev in deduped:
        if ev.get("ref_num") in rendered_eids:
            continue
        ym = re.search(r"[_\-](20\d{2})[_\-]", str(ev.get("file") or ""))
        if ym and ym.group(1) not in seen_years:
            if _try_add(ev, excerpt_limit):
                seen_years.add(ym.group(1))

    # Pass 3: fill remaining budget round-robin
    for cat in cat_order:
        for ev in (by_cat.get(cat) or [])[1:]:
            if used >= budget_chars:
                break
            _try_add(ev, excerpt_limit)
    return chosen


def _build_brief_3r(
    bundle: dict[str, Any],
    summary: dict[str, Any],
    dossier: dict[str, Any],
    risk_digest: Optional[dict[str, Any]],
    focus: str,
    wave1_risk_note: str = "",
    human_note: str = "",
) -> str:
    meta = bundle.get("meta") or {}
    mkt = summary["market"]
    ccy = summary["currency"]
    qccy = summary["quote_currency"]
    years = summary["years"]
    metrics = summary["ten_year_metrics"]

    lines = [
        f"# 3R 预编译快路径任务书 · {meta.get('company')} ({meta.get('code')}) · {summary['period']}",
        "",
        "## 执行协议（预编译计算底座 + 开放式查证）",
        "- 全部十年财务计算、提价权量化、资本配置总账与估值脚本均已由主机预编译/水合兜底，**严禁重跑已预编译计算器（`run_3r_check.py`/`dcf_scenario.py` 等）或修改只读文件**。",
        "- **允许并鼓励两项深度查证**：① **按需只读翻查本盒 `materials/` 原件**（如附注/跨年年报/完整电话会逐字稿，补齐预编译摘要未展开的细节）；② **使用联网搜索（`google:search` / `google:browse`）**补齐 B2 等额资金绝望测试与双向战史（受攻史/出击史/侵略者经济账）、上市竞品最新四指标（缺离线 `--peers` 时直查 2–3 家龙头官方财报）及至少 1 轮反证搜索（空头核心质疑/份额流失/监管风险）。",
        "- **联网信源红线**：每条采信的外部联网事实必须在文末 `<!-- BLOCK: web_evidence -->` 登记编号 `W1..Wn`、维度、事实与日期、权威出处/URL，正文用 `[W1]` 引用；**严禁用联网来源覆盖本公司预编译 L1/L2 财务真值**。",
        "- **按需 1 轮本地补证**：若需主机批量切片，也可先输出 `<!-- BLOCK: need_evidence -->` JSON 数组（含 `file`、`query_or_section`、`reason`），否则按下方 `<!-- BLOCK: ... -->` 锚点直接输出完整判断增量 Markdown。",
        "- **声明式估值**：你只需在 `valuation_params` 填正常化股东盈余基数（亿元）、`g1` 三档、`g2`、`risk_tier`、`certainty`、`payout`；正文中用占位符 `{{dcf.buy_zone}}`、`{{dcf.pess_ps}}`、`{{dcf.neutral_ps}}`、`{{dcf.opt_ps}}`、`{{dcf.implied_g_10y}}`、`{{dcf.sell_extreme}}`，水合阶段自动实跑 `dcf_scenario.py` 回填精确结果。",
        "- **门禁红线**：正文禁出现 `BUY`/`SELL`（卖出三线说明除外）、`结论先行`/`先说结论`、裸文件名（`.txt`/`.pdf`）、`L行号`、`[call ...]`、`¥`；内嵌一手证据用 `[1]`/`[2]`、联网外部证据用 `[W1]`/`[W2]`；英文缩写（含 `TTM`、`PE`、`OCF`、`FCF`、`CapEx`、`ROIC`、`ROIIC`、`SBC`、`MOIC`）首次出现必附中文全称。",
        "- **移动端友好排版（零删减）**：保留全部数字、事实与引用，但禁止把整节塞成 250+ 字单行巨型列表项；建议用 `###`/`####` 小标题 + 短段落（每段 2–3 句、≤140 字，段间空行）或「一句引导结论 + 2–3 条短子要点（每条 ≤100 字）」展开 `M0 / B1 / B2 / B3 / B4–B5 / B6 / P1 / P2`。",
        "",
        f"## 市场口径（{mkt.upper()}）",
        f"- 报表币种：`{ccy}`（金额单位 `{summary['amount_unit']}`）｜行情币种：`{qccy}`｜现价：`{summary.get('latest_close')}`｜总股本：`{summary.get('shares_yi')}` 亿股｜TTM 归母净利：`{summary.get('ttm_parent_np_yi') or '—'}` {summary['amount_unit']}",
    ]
    if summary.get("default_payout") is not None:
        lines.append(f"- 近 3 年平均股东回报率（分红+回购 / 归母净利）：**{summary['default_payout']:.2f}**（已填入下方估值模板，可根据前瞻配资微调）。")
    if mkt == "us":
        lines.append("- 美股规则：合并 `sga_expense`（不拆 sell/admin），非日历财年须注明截止日，SBC 需扣减或单列。")
    elif mkt == "hk":
        lines.append("- 港股规则：注意财报原币与港元行情汇兑隔离；CapEx 认年报现金两行合计。")
    else:
        lines.append("- A 股规则：比率分母优先 `operating_revenue`，防财务子公司利息扰动。")
    if ccy != qccy:
        fx_disp = f"{summary['fx_rate']:.6f}" if summary.get("fx_rate") else "未提取到（须先查材料或填 null 报错，严禁拍脑袋假设固定汇率）"
        lines.append(
            f"- **双币种换算（1 {qccy} = {fx_disp} {ccy}）**：当前报表基数为 `{ccy}` 而行情为 `{qccy}`，"
            f"`valuation_params.fx` 必须填真实汇率，水合器会将现价统一折算为 `{ccy}` 计算 IRR 与卖点，并按报表与行情双币种输出买入区间。"
        )
    if focus:
        lines.append(f"- 研究重点：{focus}")
    if summary.get("triggered_adapters"):
        lines.append(f"- 触发特例提示：{', '.join(summary['triggered_adapters'])}")
    if risk_digest:
        lines.append(f"- 排雷前置风险摘要（Wave-1 同步）：判定={risk_digest.get('verdict')}｜缺口={risk_digest.get('gaps_count')}｜预警={risk_digest.get('warnings_preview')}")
    if wave1_risk_note:
        lines.extend(["", "## Wave-1 排雷先行结论摘要（Risk-First 透传）", wave1_risk_note])
    if human_note:
        lines.extend(["", "## 人工闸门关注指令（Human Gate Note）", f"- {human_note}"])

    lines.extend([
        "",
        "## 已预计算十年序列摘要（最新年在左）",
        f"| 指标（{summary['amount_unit']} / %） | " + " | ".join(str(y) for y in years) + " |",
        "|---|" + "|".join(["---:"] * len(years)) + "|",
    ])
    for lbl, key in (
        ("营收", "revenue_yi"),
        ("归母净利", "parent_np_yi"),
        ("经营现金流", "ocf_yi"),
        ("资本开支", "capex_yi"),
        ("毛利率%", "gross_margin_pct"),
        ("毛销差%", "gross_sell_spread_pct"),
        ("ROE%", "roe_pct"),
        ("净现比", "ocf_to_np"),
    ):
        vals = [str(metrics[str(y)].get(key) if metrics[str(y)].get(key) is not None else "—") for y in years]
        lines.append(f"| {lbl} | " + " | ".join(vals) + " |")

    lines.extend([
        "",
        "## 预计算 6 大核心计算器核心判语与预警摘要（`run_3r_check.py` 1–6）",
        "```text",
        _summarize_3r_check(summary["check_excerpt"]),
        "```",
    ])

    cap = summary.get("outsiders_capital_allocation") or {}
    amt_u = summary["amount_unit"]
    cap_md = capital_allocation.format_ledger_markdown(cap, amt_u)
    if cap_md:
        lines.extend(["", cap_md])

    peers = dossier.get("peer_summaries") or []
    if peers:
        lines.extend([
            "",
            "## 离线可比同行核心指标（用于 B2 鱼塘与竞品对标）",
            "| 公司 | 期次 | 营收同比 | 毛利率 | 营业利润率 | ROE | 净现比 | CapEx/营收 |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ])
        for p in peers:
            def _fp(val: Any, is_pct: bool = True) -> str:
                if val is None:
                    return "—"
                return f"{val:.1%}" if is_pct else f"{val:.2f}"
            lines.append(
                f"| {p.get('company')} | {p.get('period')} | {_fp(p.get('revenue_yoy'))} | {_fp(p.get('gross_margin'))} | "
                f"{_fp(p.get('operating_margin'))} | {_fp(p.get('roe'))} | {_fp(p.get('ocf_to_np'), False)} | {_fp(p.get('capex_to_rev'))} |"
            )

    supp = dossier.get("filing_supplemental") or {}
    supp_lines: list[str] = []
    if supp.get("latest_shares_yi") is not None:
        supp_lines.append(f"最新股本 {supp['latest_shares_yi']} 亿股")
    if supp.get("non_ifrs_np_ytd_yi") is not None:
        supp_lines.append(f"本期累计非国际财务报告准则归母净利 {supp['non_ifrs_np_ytd_yi']} {amt_u}")
    if supp.get("non_ifrs_ex_ai_op_yi") is not None:
        supp_lines.append(f"剔除新AI产品经营盈利 {supp['non_ifrs_ex_ai_op_yi']} {amt_u}")
    if supp.get("goodwill_yi") is not None:
        gw_p = supp.get("goodwill_period")
        gw_lbl = f"{gw_p}末账面商誉" if gw_p else "账面商誉"
        supp_lines.append(f"{gw_lbl} {supp['goodwill_yi']} {amt_u}")
    if supp.get("goodwill_addition_yi") is not None:
        supp_lines.append(f"本期新增商誉约 {supp['goodwill_addition_yi']} {amt_u}")
    if supp.get("capex_accrual_ytd_yi") is not None:
        supp_lines.append(f"累计权责资本开支 {supp['capex_accrual_ytd_yi']} {amt_u}")
    if supp_lines:
        lines.extend(["", "## 当期 L1 附注与经营补充（供 P1/V1 核对最新进展）", "- " + "｜".join(supp_lines)])

    if summary.get("buyback_percentile_txt"):
        lines.extend(["", "## 回购价位分位记分卡（`buyback_percentile.py`）", "```text", summary["buyback_percentile_txt"][:1600], "```"])

    curated_ev = _select_qualitative_evidence(dossier.get("evidence_registry") or [], budget_chars=2050, excerpt_limit=200)
    lines.extend([
        "",
        "## 跨年定性与治理一手原文摘录（按类别保底 + 跨年覆盖；正文仅用 `[ref]` 引用）",
    ])
    rendered_eids: set[Any] = set()
    for ev in curated_ev:
        if ev.get("ref_num") in rendered_eids:
            continue
        rendered_eids.add(ev.get("ref_num"))
        ex_limit = 280 if ev.get("category") in ("governance_proxy", "historical_intel") else 200
        lines.append(f"\n### `[{ev['ref_num']}]` ({ev['level']} · {ev.get('category')}) {ev['summary']}")
        lines.append(f"```text\n{ev['excerpt'][:ex_limit]}\n```")

    gov_notes = [
        ni for ni in (dossier.get("note_index") or [])
        if re.search(r"acquisition|goodwill|divest|debt|equity|compensation|restructur|并购|收购|出售|商誉|负债|股权激励|重组|承诺|Item\s+(?:1A|7|8|11)", ni.get("heading", ""), re.I)
    ][:8]
    if gov_notes:
        lines.append("\n## 可用 1 轮 need_evidence 追查的并购/战略/治理附注地图")
        for ni in gov_notes:
            lines.append(f"- `{ni['file']}` L{ni['line']}: {ni['heading']}")

    if dossier.get("anomaly_triggers"):
        lines.append("\n## 异常触发器")
        for tr in dossier["anomaly_triggers"]:
            lines.append(f"- `{tr['code']}` {tr['title']}：{tr['detail']}")

    val_tpl: dict[str, Any] = {
        "owner_earnings_base": summary.get("suggested_owner_earnings_base"),
        "g1": [0.05, 0.08, 0.11],
        "g2": 0.03,
        "risk_tier": "core",
        "rf": 0.02,
        "certainty": "auto",
        "excess_net_cash": 0,
        "payout": summary.get("default_payout"),
    }
    if ccy != qccy:
        val_tpl["fx"] = summary.get("fx_rate")
    val_tpl["base_reason"] = "填正常化扣非/Non-IFRS/自由现金流基数与依据"
    val_tpl_json = json.dumps(val_tpl, ensure_ascii=False)

    nc_hint = summary.get("bundle_excess_net_cash_hint_yi")
    nc_hint_line = (
        f"  - 数据包保守参考下界（未含长期有价证券等附注）：约 `{nc_hint}` {amt_u}；请回最新 L1 资产负债表核实广义现金后再填。"
        if isinstance(nc_hint, (int, float))
        else "  - 请回最新 L1 资产负债表核实货币资金、短期及长期有价证券与总有息负债后填列。"
    )

    lines.extend([
        "",
        "## 巴菲特/康姆斯 15x 周期归一化经营 FCF 并列校验线",
    ])
    cc = summary.get("combs_15x_crosscheck") or {}
    if cc:
        flags_txt = ", ".join(cc.get("red_flags") or []) or "无"
        lines.append(
            f"- 分桶=`{cc.get('bucket')}`｜档位=`{cc.get('quality_tier')}`｜护城河=`{cc.get('moat_status')}`｜"
            f"归一化经营 FCF=`{cc.get('e_op_c_yi')}` {amt_u}｜12x 击球线=`{cc.get('watch_12x_quote')}`｜"
            f"合理上限（{cc.get('buy_mult')}x）=`{cc.get('fair_buy_line_quote')}`｜15x 上限=`{cc.get('cap_15x_quote')}`｜红灯=`{flags_txt}`"
        )
    lines.append("- **并列校验纪律（2A）**：保留三情景折现（DCF）主线公式不变；若 DCF 合理建仓线高于上述归一化 15x 上限，须在定价说明中明确写出超越周期中枢增速的护城河溢价理由。")

    lines.extend([
        "",
        "## 定级硬闸门：反后视镜降档闸门（边际恶化 × 外生约束 × 营运资金）",
        "- 即使历史 10 年 ROIC/ROE/FCF 亮眼，只要当期**同时触发 ≥ 2 项**下列边际转弱前兆，首期（`T0`）**禁止直接评为「优秀」**（`B1/B2/B3` 不得全绿 `✅`），必须先定级为 **「观察」** 并将对应阈值写入未来 1–2 年证伪追踪：",
        "  1. **增速与量双重换挡**：近 3 年营收增速连续下行且最新完整财年物理出货量/核心量指标停滞或转负；",
        "  2. **外生准入/供应链硬约束**：核心市场遭遇实体清单、贸易管制或监管准入限制，且伴随存货明显高于历史常态（周转率显著下滑）；",
        "  3. **下游付费与营运资本背离**：强依赖政府或大 B 端财政预算、应收占营收高企或上下游净资金占用扩大，且毛销差较历史峰值回落 ≥ 4pp。",
        "- **盲测新增两条商业模式降档硬规则**：",
        "  1. **单品脉冲与专利悬崖排伪**：核心利润来自一次性治愈疗程或单一买断大单品且存量渗透见顶、主力专利剩余保护期短于 5 年时，禁评「优秀/合格」；",
        "  2. **人力外包与年度比稿限档**：按人头工时计费或年度比稿续约、缺乏高转换成本锁客能力的企业服务业务，最高评「观察」并强制收紧折扣。",
        "",
        "## Right Price 估值参数填报指引（R1/R2/R3/R4 生产规范）",
        "- **R1 超额净现金（`excess_net_cash`）**：单位同 `owner_earnings_base`（`亿` 报表币种）；务必核对最新 L1 资产负债表，按 `max(0, 广义现金(含短期投资+非流动可售金融资产/有价证券，防重加) − 总有息负债 − max(2%×营收, max(0, (流动负债−短借)−(流动资产−流动口径广义现金))))` 填入**税前**超额净现金（净负债填 `0`），水合器将自动做利息去重与 85% 保守折算。",
        nc_hint_line,
        "- **R2 双档买入线（`certainty`）**：保持 `\"auto\"`（定级「优秀」自动用 20%/30% 折扣，「合格」用 30%/35%），自动产出「合理建仓线（底仓）」与「重仓击球区（加仓）」。",
        "- **R3 利率锚定折现率（`rf`）**：填入 `as_of` 当期 10 年期国债收益率小数（如 `0.0183`），`core` 档自动按 `max(rf + 5.0pp, 8.5%)` 计算（`utility` `4.0pp/7.5%`，`volatile` `6.0pp/10.5%`）。",
        "- **R4 卖出换仓线（`payout`）**：填近 3 年总股东回报率（现金分红 + 股票回购 ÷ 归母净利，上限 `0.95`；模板已自动预填）；水合器按定级自动叠加持有保护下限（优秀 `1.35×` 中性 / 合格 `1.25×` 中性），消除卖出线低于中性值倒挂。",
        "",
        "## 输出格式模板（严格保留 `<!-- BLOCK: ... -->` 标签）",
        "```markdown",
        "<!-- BLOCK: meta -->",
        '```json',
        '{"tier_label": "优秀/合格（标准配置）/观察/剔除", "headline": "一句话定级理由", "pricing_grade": "A 级/B 级/C 级/行业豁免"}',
        '```',
        "<!-- BLOCK: valuation_params -->",
        "```json",
        val_tpl_json,
        "```",
        "<!-- BLOCK: summary_table_rows -->",
        "| 1. 存在性（B1） | ... | ✅ | ... | H1（2026–2027 年） |",
        "| 2. 独占与提价（B2/B3） | ... | ✅ | ... | H2（年度监测） |",
        "| 3. 含金量与回报（B4/B5） | ... | ✅ | ... | H3（2027 年） |",
        "| 4. Right People（P1/P2） | ... | ✅ | ... | H4（年度股东会） |",
        "<!-- BLOCK: business -->",
        "### M0 赚钱机制",
        "",
        "一句话点明向谁卖什么、如何收费及三类飞轮总营收，其下用 2–3 条短子要点（每条 ≤100 字）分列主力分部变现逻辑 [1]。",
        "",
        "### B1 需求长青与抹掉测试",
        "",
        "2–3 句短段交代底层需求稳定性与客户侧「明天抹掉它是否无法无缝补位」的痛感 [1]，另一短段交代薄弱环节或注意力分流证据 [W1]。",
        "",
        "### B2 护城河战史与鱼塘份额（等额资金绝望测试 + 双向战史双账 + 侵略者经济账 + 同行四指标 + 反证）",
        "",
        "#### 1. 等额资金绝望测试、受攻史与侵略者经济账",
        "",
        "先直答「给你同样多的钱复刻类似服务，最让你绝望的『钱买不到』卡点是什么」（禁只写品牌强/粘性高等空话，必须指明同步迁移死锁、历史共识背书或物理排他等具体死结）；再起短段用近 5–10 年正面受攻战役、对手投入/收缩结局及 `prior_moat_anchor` 历史锚点实证强敌是否真的死在该卡点上，并对照最新格局变化与防御纵深 [W1]。",
        "",
        "#### 2. 出击史与能力圈边界",
        "",
        "短段分清何处靠传导取胜、何处受阻止损，及对外股权版图/实物分派退出边界 [1]。",
        "",
        "#### 3. 护城河四形态、锁定三层与 L3 分发层判定",
        "",
        "短段明确核心壁垒形态、三层锁定，以及独占自建分发 vs 外部买量的费用率实证 [1]。",
        "",
        "#### 4. 鱼塘横向四指标对照表",
        "",
        "与 ≥2 家全球/本土透明上市龙头对比营收规模、毛利率、营业利润率、CapEx/营收（优先离线 `--peers`，缺时联网查对手官方财报标 `[W*]` 并注明结构差异）。",
        "",
        "#### 5. 反证搜索结论",
        "",
        "列举空头三大核心质疑（短条或 `①/②/③` 分条），另起 `**实证回应**：` 逐条短句反驳 [W*]。",
        "<!-- BLOCK: pricing_power -->",
        "### B3 提价权（危机压力测试）",
        "",
        "**B 级（温和/结构性提价权）**。",
        "",
        "- **定量检验**：毛利率与毛销差十年区间、前 3 年 vs 后 3 年对比与成本传导剪刀差 [1]。",
        "- **压力年与反证核查**：低增长期表现、应收/预收压货排查与实质提价方式 [1]。",
        "<!-- BLOCK: moat_and_roic -->",
        "### B4–B5 含金量与复利引擎",
        "",
        "- **现金含金量（B4）**：十年净现比、累计 OCF/CapEx/FCF 及当期预付扰动还原 [1]。",
        "- **复利引擎与 ROIIC（B5）**：十年增量回报（ROIIC）、含商誉 ROIC 走势与留存 1 元创造市值 [1]。",
        "",
        "### B6 侵蚀因子",
        "",
        "- **因子一（利润背离/费用压力）**：用短句与核心定量数值说清侵蚀机制 [1]。",
        "- **因子二（表外承担/算力与地缘约束）**：给出刚性承诺与短期流动性覆盖倍数 [1][W*]。",
        "<!-- BLOCK: people -->",
        "### P1 十年资本配置能力（《商界局外人》五方向长周期评价）",
        "",
        "**严禁以最新单季/单期季报替代十年总账**（当期回购分红仅作附注）。用以下 5 条短要点或 `####` 分段逐一作答：",
        "",
        "- **1. 有机再投资**：十年累计 OCF、CapEx、FCF、CapEx/OCF 占比与 ROIIC 档位 [1]。",
        "- **2. 并购与剥离**：十年非 CapEx 投资流、商誉变动、重大并购年份含商誉 ROIC 追踪及剥离纪律（标明「本地年报窗口边界」严禁编造）[1]。",
        "- **3. 分红、回购与资金来源闭环**：十年分红+回购占 FCF 比，对照上方 `资金判定` 确认是否靠净举债补缺口 [1]。",
        "- **4. 股本缩减、SBC 对冲与回购择时**：起止股本净变动+加权股本交叉验证、累计 SBC 占比及 PE 分位择时表现 [1]。",
        "- **5. 债务纪律与股东总账**：有息负债变动与结构、IPO 以来累计回报倍数（MOIC）及末句附注本年截至最新季进度 [1]。",
        "",
        "### P2 诚信、战略漂移与坦诚认错（三红线 + 跨年核销）",
        "",
        "- **1. 3–5 年战略承诺兑现与漂移核销**：列出带年份目标 → 实际结局 → 披露纪律评分（🟢/🟡/🔴），分开评价商业判断与口径迁移 [2]。",
        "- **2. 坦诚认错与面对逆风**：核查管理层直面管制/失误的程度，注明「本地材料窗口边界」严禁编造 [2][W*]。",
        "- **3. 小股东保护与治理红线**：审计意见、管治守则偏离、SBC 占比 [1]。",
        "- **4. 收口两问**：私有化自营会这样配资吗？能安心持有睡 5 年吗？",
        "<!-- BLOCK: price_narrative -->",
        "理想买入区间 **{{dcf.buy_zone}}**（中性 {{dcf.neutral_ps}}，悲观 {{dcf.pess_ps}}，乐观 {{dcf.opt_ps}}），现价隐含十年增速 **{{dcf.implied_g_10y}}**；红线/逻辑坏/极端高估 **{{dcf.sell_extreme}}**。",
        "<!-- BLOCK: falsify_rows -->",
        "| H1 | 指标 | 阈值（如连续 2 年低于 32%） | FY2026–FY2027 年报 | 动作 |",
        "| H2 | 指标 | 阈值 | FY2027 年报 | 动作 |",
        "| H3 | 指标 | 阈值 | FY2027 年报 | 动作 |",
        "<!-- BLOCK: web_evidence -->",
        "| W1 | 战史/竞品/反证 | 2026 年 XX 月 XX 日核实事实（含时间与关键数字） | 官方公告/权威机构出处与 URL | L1-竞品 / L3-核 |",
        "```",
    ])
    return "\n".join(lines) + "\n"


def _estimate_bundle_excess_net_cash_hint(bundle: dict[str, Any]) -> Optional[float]:
    """Conservative lower-bound excess net cash hint (亿 report currency) delegating to dcf_scenario R1 formula."""
    _, cash = _common.latest(bundle, "cash_and_equivalents")
    if not isinstance(cash, (int, float)):
        return None
    _, ib_debt = _common.latest(bundle, "interest_bearing_debt")
    _, st_debt = _common.latest(bundle, "short_term_debt")
    _, lt_debt = _common.latest(bundle, "long_term_debt")
    total_debt = float(ib_debt) if isinstance(ib_debt, (int, float)) else None
    _, ca = _common.latest(bundle, "current_assets")
    _, cl = _common.latest(bundle, "current_liabilities")
    _, rev = _common.latest(bundle, "operating_revenue")
    if not isinstance(rev, (int, float)):
        _, rev = _common.latest(bundle, "total_revenue")
    nc = dcf_scenario.compute_excess_net_cash_from_balance(
        cash_and_equivalents=float(cash),
        short_term_debt=float(st_debt or 0.0),
        long_term_debt=float(lt_debt or 0.0),
        total_debt=total_debt,
        current_assets=float(ca or 0.0),
        current_liabilities=float(cl or 0.0),
        revenue=float(rev or 0.0),
    )
    return round(nc["excess_gross"] / _common.YI, 2)


def compile_ring(
    *,
    bundle_path: Path,
    dossier_path: Path,
    out_dir: Path,
    period: Optional[str] = None,
    focus: str = "",
    wave1_inputs: Sequence[Path] = (),
    human_note: str = "",
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    precalc_dir = out_dir / "precalc"
    precalc_dir.mkdir(parents=True, exist_ok=True)

    bundle = _common.load_bundle(bundle_path)
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    meta = bundle.get("meta") or {}
    mkt = _common.normalize_market(meta.get("market"))
    spec = _common.get_market_spec(mkt)
    ccy = meta.get("currency") or spec["default_currency"]
    qccy = _common.quote_currency(meta) or ccy
    eff_period = _common.canonical_period(period or meta.get("data_through") or "") or str(meta.get("data_through") or "")

    fx_raw = _common.extract_fx_rate(bundle)
    fx_rate: Optional[float] = round(float(fx_raw), 6) if (isinstance(fx_raw, (int, float)) and fx_raw > 0) else None

    shares_yi = _resolve_shares_yi(bundle, dossier, eff_period)
    shares_raw = shares_yi * _common.YI if shares_yi is not None else None
    ok_calc, calc_txt = _run_3r_calculators(bundle_path, precalc_dir, fx_rate=fx_rate, shares_raw=shares_raw)
    pp_res = pricing_power.analyze_bundle(bundle)
    years, ten_year_metrics = _build_ten_year_rows(bundle)
    outsiders_cap = _build_outsiders_capital_ledger(bundle, dossier)
    default_payout = _derive_default_payout(bundle, outsiders_cap)
    ttm_np_yi = _compute_ttm_parent_np_yi(bundle, eff_period)
    bb_pct_txt = _run_buyback_percentile_optional(bundle_path, dossier, precalc_dir)

    _, latest_close = _common.latest(bundle, "close")
    if latest_close is None:
        ms_close = _common.market_series(bundle, "close")
        latest_close = ms_close[-1][1] if ms_close else None

    latest_fy = str(years[0]) if years else None
    latest_fy_metrics = ten_year_metrics.get(latest_fy, {}) if latest_fy else {}
    suggested_base = ttm_np_yi if ttm_np_yi is not None else latest_fy_metrics.get("parent_np_yi")

    combs_cc = combs_fcf_screen.screen_bundle(
        bundle, rf_10y=0.03, fx_override=fx_rate, shares_override_yi=shares_yi, source_path=str(bundle_path),
    )
    summary = {
        "ok": ok_calc,
        "company": meta.get("company") or meta.get("code") or "",
        "code": meta.get("code") or "",
        "market": mkt,
        "currency": ccy,
        "quote_currency": qccy,
        "fx_rate": fx_rate,
        "amount_unit": _common.currency_unit_suffix(ccy),
        "period": eff_period,
        "as_of": meta.get("as_of") or "",
        "years": years,
        "ten_year_metrics": ten_year_metrics,
        "latest_fy": latest_fy,
        "latest_fy_metrics": latest_fy_metrics,
        "ttm_parent_np_yi": ttm_np_yi,
        "suggested_owner_earnings_base": suggested_base,
        "default_payout": default_payout,
        "bundle_excess_net_cash_hint_yi": _estimate_bundle_excess_net_cash_hint(bundle),
        "combs_15x_crosscheck": combs_cc,
        "latest_close": round(float(latest_close), 4) if isinstance(latest_close, (int, float)) else None,
        "shares_yi": shares_yi,
        "pricing_power_summary": {k: v for k, v in pp_res.items() if k != "rows"},
        "outsiders_capital_allocation": outsiders_cap,
        "triggered_adapters": _detect_adapters(bundle, pp_res),
        "buyback_percentile_txt": bb_pct_txt,
        "check_excerpt": calc_txt,
    }
    summary_path = precalc_dir / "3r_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    risk_digest = None
    risk_sum_path = precalc_dir / "risk_summary_for_3r.json"
    if risk_sum_path.is_file():
        try:
            risk_digest = json.loads(risk_sum_path.read_text(encoding="utf-8"))
        except Exception:
            risk_digest = None

    wave1_risk_note = _extract_wave1_risk_note(wave1_inputs)
    brief_path = out_dir / "brief_3r.md"
    brief_path.write_text(
        _build_brief_3r(
            bundle, summary, dossier, risk_digest, focus,
            wave1_risk_note=wave1_risk_note, human_note=human_note,
        ),
        encoding="utf-8",
    )

    return {
        "ok": ok_calc,
        "ring": "3r",
        "brief_path": str(brief_path),
        "summary_path": str(summary_path),
        "check_txt_path": str(precalc_dir / "3r_check.txt"),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Compile 3r-framework brief and precalc summary")
    ap.add_argument("--bundle", required=True, help="Path to bundle.json")
    ap.add_argument("--dossier", required=True, help="Path to shared dossier.json")
    ap.add_argument("--out-dir", required=True, help="Compiled output directory")
    ap.add_argument("--period", default=None, help="Target period")
    ap.add_argument("--focus", default="", help="Optional focus topic")
    ap.add_argument("--wave1-inputs", default="", help="Optional comma-separated Wave-1 risk-scan report/json paths")
    ap.add_argument("--human-note", default="", help="Optional human gate note")
    ap.add_argument("--json", action="store_true", help="Print JSON summary")
    args = ap.parse_args(argv)

    w1 = [Path(x.strip()).expanduser().resolve() for x in args.wave1_inputs.split(",") if x.strip()]
    res = compile_ring(
        bundle_path=Path(args.bundle).expanduser().resolve(),
        dossier_path=Path(args.dossier).expanduser().resolve(),
        out_dir=Path(args.out_dir).expanduser().resolve(),
        period=args.period,
        focus=args.focus,
        wave1_inputs=w1,
        human_note=args.human_note,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"3r compiled ok={res['ok']} -> {res['brief_path']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
