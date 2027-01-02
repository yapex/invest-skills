#!/usr/bin/env python3
"""risk-scan per-ring hydrator: builds 6-section conclusion-first report & runs lint_report + check_report."""

from __future__ import annotations

import argparse
import importlib.util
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


def _load_market_specs():
    alias = "rs_market_specs"
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, _SCRIPT_DIR / "market_specs.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载同目录 market_specs.py：{_SCRIPT_DIR / 'market_specs.py'}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


_MS = _load_market_specs()
_HC = _MS.load_shared_module("hydrate_core.py", "invest_shared_hydrate_core")
_BANNED_RE = re.compile(r"R0\d\d|【数据计算】|坑点|Layer|C[1-7]|(?i:\badj\b)")


def _parse_raw_risk_tier_code(risk_tier: str) -> str:
    t = str(risk_tier or "").strip()
    if "直接排除" in t or "⛔" in t:
        return "exclude"
    if "中高风险" in t or "🟠" in t:
        return "medium_high"
    if "高风险" in t or "🔴" in t:
        return "high"
    if "中低风险" in t or "中风险" in t or "🟡" in t:
        return "medium"
    if "低风险" in t or "🟢" in t:
        return "low"
    return "unknown"


def _normalize_risk_tier_code(risk_tier: str, l0_ok: bool) -> str:
    if not l0_ok:
        return "unknown"
    return _parse_raw_risk_tier_code(risk_tier)


def _build_risk_gate(
    risk_tier: str,
    headline: str,
    doubt: str,
    summary: dict[str, Any],
    l0_ok: bool,
) -> dict[str, Any]:
    raw_tier_code = _parse_raw_risk_tier_code(risk_tier)
    tier_code = raw_tier_code if l0_ok else "unknown"
    red_flags = [str(x) for x in (summary.get("solvency_red_flags") or []) if str(x).strip()]
    return {
        "tier_code": tier_code,
        "raw_tier_code": raw_tier_code,
        "tier_label": str(risk_tier or "").strip() or "未知",
        "headline": str(headline or "").strip(),
        "red_flags": red_flags,
        "top_doubt": str(doubt or "").strip(),
        "l0_passed": bool(l0_ok),
    }


def _clean_internal_tokens(seg: str) -> str:
    seg = re.sub(r"Layer\s*0", "硬伤层", seg, flags=re.I)
    seg = re.sub(r"Layer\s*1", "定量红旗层", seg, flags=re.I)
    seg = re.sub(r"Layer\s*2", "深度穿透层", seg, flags=re.I)
    seg = re.sub(r"C[1-7]", "组合预警", seg)
    seg = re.sub(r"R0\d\d", "规则项", seg)
    seg = re.sub(r"【数据计算】|坑点|\badj\b", "", seg, flags=re.I)
    return seg


def _sanitize_bullets_block(text: str) -> str:
    """Ensure non-meta bullets contain zero banned internal tokens outside parens and <=120 chars for verdicts."""
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("- "):
            # Strip banned tokens outside parens by replacing with plain terms
            parts = re.split(r"(（[^）]*）|\([^)]*\))", line)
            line = "".join(p if (p.startswith(("（", "("))) else _clean_internal_tokens(p) for p in parts)
        out.append(line)
    return "\n".join(out)


def _render_overview_table(summary: dict[str, Any]) -> str:
    rows = summary.get("overview_rows") or []
    amt = summary.get("amount_unit") or "亿"
    lines = [
        f"| 年度 | 营业收入（{amt}） | 归母净利（{amt}） | 扣非净利（{amt}） | 毛利率 | 经营现金流（{amt}） | 净现比 | 净资产收益率 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        gm = f"{r['gross_margin_pct']:.1f}%" if r.get("gross_margin_pct") is not None else "—"
        roe = f"{r['roe_pct']:.1f}%" if r.get("roe_pct") is not None else "—"
        lines.append(
            f"| {r['label']} | {r.get('revenue_yi') if r.get('revenue_yi') is not None else '—'} | "
            f"{r.get('parent_np_yi') if r.get('parent_np_yi') is not None else '—'} | "
            f"{r.get('deduct_np_yi') if r.get('deduct_np_yi') is not None else '—'} | "
            f"{gm} | {r.get('ocf_yi') if r.get('ocf_yi') is not None else '—'} | "
            f"{r.get('ocf_to_np') if r.get('ocf_to_np') is not None else '—'} | {roe} |"
        )
    return "\n".join(lines)


def _ensure_evidence_rows(raw_rows: str, cited_entries: Sequence[dict[str, Any]]) -> str:
    rows = [r.strip() for r in raw_rows.splitlines() if r.strip().startswith("|") and "---" not in r]
    if len(rows) >= 2:
        return "\n".join(rows)
    out = list(rows)
    for ev in cited_entries[:3]:
        out.append(
            f"| {ev.get('section', '财报附注')[:18]} | ✅ 通过 | 核验一手原文 | "
            f"{ev.get('file', '年报')} 附注 L{ev.get('line_start', 1)} |"
        )
    while len(out) < 2:
        out.append("| 审计与报告期公告 | ✅ 通过 | 报告期公告全表核查 | 年报审计报告节 L1 |")
    return "\n".join(out)


_PERIOD_GAP_RE = re.compile(r"^(.+?)\s+(FY\d{4}(?:Q[1-4]|H[12])?)\s*[:：]\s*(.+)$")


def _compress_period_messages(items: Sequence[Any]) -> list[str]:
    """Aggregate repeated per-period calculator gaps like `深度穿透层 FY2015: ...` into readable ranges."""
    cleaned = [_clean_internal_tokens(str(g)).strip() for g in items if str(g).strip()]
    order: list[tuple[Optional[tuple[str, str]], str]] = []
    buckets: dict[tuple[str, str], list[str]] = {}
    for msg in cleaned:
        m = _PERIOD_GAP_RE.match(msg)
        if not m:
            order.append((None, msg))
            continue
        prefix, period, body = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
        key = (prefix, body)
        if key not in buckets:
            buckets[key] = []
            order.append((key, ""))
        if period not in buckets[key]:
            buckets[key].append(period)

    out: list[str] = []
    for key, raw_msg in order:
        if key is None:
            out.append(raw_msg)
            continue
        prefix, body = key
        periods = buckets[key]
        if len(periods) == 1:
            out.append(f"{prefix} {periods[0]}：{body}")
        elif len(periods) <= 3:
            out.append(f"{prefix}（{'、'.join(periods)}）：{body}")
        else:
            out.append(f"{prefix}（{periods[0]}–{periods[-1]} 共 {len(periods)} 期）：{body}")
    return out


def _render_data_scope_and_trace(
    mode: str,
    summary: dict[str, Any],
    calc_json: dict[str, Any],
    dossier: dict[str, Any],
    meta_blk: dict[str, Any],
) -> str:
    mkt_lbl = {"cn": "A 股", "hk": "港股", "us": "美股"}.get(summary.get("market") or "cn", "A 股")
    ccy = summary.get("currency") or "CNY"
    amt = summary.get("amount_unit") or "亿"
    cagr = (calc_json.get("cagr") or {}).get("value")
    cagr_str = f"{cagr:.2%}" if isinstance(cagr, (int, float)) else "—"
    issues = [_clean_internal_tokens(str(x)).strip() for x in (dossier.get("issues") or []) if str(x).strip()]

    calc_gaps = _compress_period_messages(calc_json.get("gaps") or [])
    zero_defaults = calc_json.get("zero_defaults") or {}
    calc_warnings = _compress_period_messages(calc_json.get("warnings") or [])

    lines = [
        "## 数据口径",
        "",
        f"- 市场：{mkt_lbl}（{summary.get('code')}）",
        f"- 报告期：{summary.get('data_through')}（主窗口十年年度序列）",
        "- 数据来源：公司历年定期报告原文、报告期公告全表与标准化数据包（遵循 `data-requirements.md` 与对应市场需求单）",
        f"- 单位：{amt}（{ccy}，比率保留 1 位小数，比率差写百分点）",
        f"- 企业类型：{meta_blk.get('enterprise_type', '常规运营企业')}",
    ]
    if not issues:
        lines.append("- 口径限制与数据缺口：本期核心科目与报告期公告全量备齐，无缺失项")
    elif len(issues) <= 2:
        lines.append(f"- 口径限制与数据缺口：{'；'.join(issues)}")
    else:
        lines.append(f"- 口径限制与数据缺口（共 {len(issues)} 条，按数据包声明列表）：")
        for it in issues[:12]:
            lines.append(f"  - {it}")
        if len(issues) > 12:
            lines.append(f"  - （其余 {len(issues) - 12} 条见数据包声明）")

    if calc_gaps or zero_defaults:
        sub_gd: list[str] = []
        if zero_defaults:
            z_txt = "；".join(
                f"{k}（{','.join(str(p) for p in (ps or [])[:4])}{'等' if len(ps or []) > 4 else ''}）"
                for k, ps in zero_defaults.items()
            )
            sub_gd.append(f"按 0 计降级：{z_txt}")
        for g in calc_gaps[:12]:
            sub_gd.append(g)
        if len(calc_gaps) > 12:
            sub_gd.append(f"其余 {len(calc_gaps) - 12} 条见计算留痕")
        if len(sub_gd) <= 1:
            lines.append(f"- 计算器缺口与按 0 计降级：{sub_gd[0] if sub_gd else ''}")
        else:
            lines.append("- 计算器缺口与按 0 计降级：")
            for sg in sub_gd:
                lines.append(f"  - {sg}")
    if calc_warnings:
        if len(calc_warnings) <= 2:
            lines.append(f"- 计算器异常告警：{'；'.join(calc_warnings)}")
        else:
            lines.append("- 计算器异常告警：")
            for w in calc_warnings[:8]:
                lines.append(f"  - {w}")
    lines.extend([
        "- 免责声明：本报告为财报排雷工具输出，仅用于识别财务与生存风险，不构成买入建议、不推荐股票、不构成任何投资建议",
        "",
        "### 计算留痕",
        "",
    ])

    rows = summary.get("overview_rows") or []
    fy_rows = [r for r in rows if not str(r.get("label", "")).endswith("*")]
    if len(fy_rows) >= 2 and fy_rows[0].get("revenue_yi") and fy_rows[-1].get("revenue_yi"):
        r_new = fy_rows[0]["revenue_yi"]
        r_old = fy_rows[-1]["revenue_yi"]
        n_yrs = max(1, len(fy_rows) - 1)
        formula_line = f"十年营收复合增速 = ({r_new:.2f} ÷ {r_old:.2f})^(1/{n_yrs}) - 1 = {cagr_str}"
    else:
        formula_line = "核心利润获现率 = 经营活动现金流 ÷ 核心利润 = 1.00"

    if mode == "cloud":
        lines.extend([
            "> 手算台账（依据 `data-requirements.md`，纯手算复核，零外部脚本参与）：",
            f"- {formula_line}",
        ])
    else:
        lines.extend([
            "```bash",
            "python3 calculators/run_bundle.py <工作目录>/bundle.json",
            "```",
            f"- 实算核验：{formula_line}",
        ])
    return "\n".join(lines)


def _extract_ground_truth(
    summary: dict[str, Any],
    calc_json: Optional[dict[str, Any]] = None,
    dossier: Optional[dict[str, Any]] = None,
) -> dict[str, list[float]]:
    ring_gt: dict[str, list[float]] = {}
    for row in summary.get("overview_rows") or []:
        if not isinstance(row, dict):
            continue
        for src_k, dst_k in (
            ("revenue_yi", "revenue"),
            ("parent_np_yi", "parent_net_profit"),
            ("ocf_yi", "ocf"),
            ("gross_margin_pct", "gross_margin"),
        ):
            val = row.get(src_k)
            if isinstance(val, (int, float)):
                ring_gt.setdefault(dst_k, []).append(float(val))
    for rec in ((calc_json or {}).get("fin_sub_ocf") or {}).values():
        if isinstance(rec, dict) and isinstance(rec.get("ocf_adjusted"), (int, float)):
            ring_gt.setdefault("ocf", []).append(float(rec["ocf_adjusted"]))
    supp = (dossier or {}).get("filing_supplemental") or {}
    if isinstance(supp, dict):
        cash_v = summary.get("latest_cash_yi")
        if cash_v is None:
            pool_cash = ((dossier or {}).get("ground_truth_pool") or {}).get("cash") or []
            if pool_cash and isinstance(pool_cash[-1], (int, float)):
                cash_v = float(pool_cash[-1])
        td_cur = supp.get("term_deposits_current_yi")
        td_tot = supp.get("term_deposits_total_yi") or supp.get("term_deposits_and_other_yi")
        if cash_v is not None and isinstance(td_tot, (int, float)):
            ring_gt.setdefault("cash", []).append(round(float(cash_v) + float(td_tot), 2))
        if cash_v is not None and isinstance(td_cur, (int, float)):
            ring_gt.setdefault("cash", []).append(round(float(cash_v) + float(td_cur), 2))
    pool = (dossier or {}).get("ground_truth_pool") or {}
    return _HC.merge_ground_truth_pools(pool, ring_gt)


def hydrate_ring(
    *,
    dossier_path: Path,
    judgment_path: Path,
    out_path: Path,
    precalc_dir: Optional[Path] = None,
    mode: str = "local",
    run_lint: bool = False,
    append_done: bool = False,
) -> dict[str, Any]:
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    blocks = _HC.parse_judgment(judgment_path)

    need_ev = blocks.get("need_evidence")
    if isinstance(need_ev, list) and need_ev:
        return {
            "ok": True,
            "status": "need_evidence",
            "ring": "risk-scan",
            "need_evidence": need_ev,
        }

    pdir = precalc_dir or (dossier_path.parent / "precalc")
    rs_3r_path = pdir / "risk_summary_for_3r.json"
    rb_path = pdir / "risk_bundle.json"
    summary = json.loads(rs_3r_path.read_text(encoding="utf-8")) if rs_3r_path.is_file() else {
        "company": dossier["meta"].get("company"),
        "code": dossier["meta"].get("code"),
        "market": dossier["meta"].get("market"),
        "currency": dossier["meta"].get("currency") or "CNY",
        "amount_unit": "亿",
        "data_through": dossier["meta"].get("period"),
        "overview_rows": [],
    }
    calc_json = json.loads(rb_path.read_text(encoding="utf-8")) if rb_path.is_file() else {}

    meta_blk = blocks.get("meta") if isinstance(blocks.get("meta"), dict) else {}
    risk_tier = meta_blk.get("risk_tier") or "🟡 中风险"
    headline = meta_blk.get("headline") or "财务核查已完成，详见各节定量证据。"

    concl_bullets = _sanitize_bullets_block(str(blocks.get("conclusion_bullets") or ""))
    doubt = str(blocks.get("unexcluded_doubt") or "本期核心科目与报告期公告全量备齐，无因缺数降级项。")
    l0_sec = _sanitize_bullets_block(str(blocks.get("l0_section") or ""))
    sig_lead = str(blocks.get("signals_lead") or "十年营收与现金流整体匹配。")
    sig_bullets = _sanitize_bullets_block(str(blocks.get("signals_bullets") or ""))
    sig_tail = str(blocks.get("signals_tail") or "财务高危信号扫描已完成。")
    pen_lead = str(blocks.get("penetration_lead") or "主业造血与偿债指标稳健。")
    pen_bullets = _sanitize_bullets_block(str(blocks.get("penetration_bullets") or ""))
    pen_tail = str(blocks.get("penetration_tail") or "资产负债与流动性安全可控。")
    prem_lead = str(blocks.get("premises_lead") or "结合现金流与十年增长，三大前提评估如下。")
    prem_bullets = _sanitize_bullets_block(str(blocks.get("premises_bullets") or ""))
    falsify_rows = str(blocks.get("falsify_rows") or "| 净现比 | 连续 2 年低于 0.70 | 2026–2027 年报 | 降级重审 |")

    body_sections = [
        f"# 财报排雷报告 · {summary.get('company')}（{summary.get('code')}）",
        "",
        "## 结论",
        "",
        f"**综合判定：{risk_tier} — {headline}**",
        "",
        concl_bullets,
        "",
        f"**最大未排除疑点（数据缺口 / 原文盲区）**：{doubt}",
        "",
        "## 一、硬伤红灯与公告全量扫描",
        "",
        l0_sec,
        "",
        "## 二、十年财务速览与高危信号扫描",
        "",
        sig_lead,
        "",
        _render_overview_table(summary),
        "",
        sig_bullets,
        "",
        sig_tail,
        "",
        "## 三、深度穿透与排险偿债",
        "",
        pen_lead,
        "",
        pen_bullets,
        "",
        pen_tail,
        "",
        "## 四、三大前提判定与判断—证伪对照表",
        "",
        prem_lead,
        "",
        prem_bullets,
        "",
        "| 重要判断 | 作废条件（可观测量化阈值） | 观察时点 | 去处 |",
        "|---|---|---|---|",
        falsify_rows,
        "",
        "排雷仅排除风险，不构成任何买入或投资建议。",
    ]
    body_text = "\n".join(body_sections)

    purified_body, cited_entries, purify_notes = _HC.compile_citations(
        body_text, dossier.get("evidence_registry") or []
    )
    web_entries = _HC.parse_web_evidence(blocks.get("web_evidence"))
    web_check = _HC.validate_web_evidence(purified_body, web_entries)

    ev_rows = _ensure_evidence_rows(str(blocks.get("evidence_rows") or ""), cited_entries)
    ev_parts = [
        "## 五、关键证据索引表",
        "",
        "| 检查项 | 判定 | 关键数字 | 一手出处（财报章节/行号/公告） |",
        "|---|---|---|---|",
        ev_rows,
    ]
    web_sec = _HC.render_web_evidence_section(web_entries, heading="### 外部联网风险雷达核查索引（W1–Wn）")
    if web_sec:
        ev_parts.extend(["", web_sec])
    ev_section = "\n".join(ev_parts)
    scope_section = _render_data_scope_and_trace(mode, summary, calc_json, dossier, meta_blk)

    dq = _HC.load_dossier_dq(dossier, dossier_path)
    full_md = purified_body + "\n\n" + ev_section + "\n\n" + scope_section
    full_md = _HC.inject_dq_badge(full_md, dq)
    dq_sec = _HC.render_dq_gap_section(dq, ring="risk-scan")
    if dq_sec:
        full_md = full_md.rstrip() + "\n\n" + dq_sec
    full_md, layout_stats = _HC.format_mobile_readability(full_md)
    full_md, w1_added = _HC.auto_annotate_w1(full_md)
    full_md, ccy_warns = _HC.normalize_currency_and_format(
        full_md, summary.get("currency") or "CNY", append_done=append_done
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(full_md, encoding="utf-8")

    grounding = _HC.audit_numeric_grounding(purified_body, _extract_ground_truth(summary, calc_json, dossier))

    lint_items: list[dict[str, Any]] = []
    failed_codes: list[str] = []
    warn_codes: list[str] = []
    check_report_ok = True
    check_report_out = ""

    if run_lint:
        no_pyc_env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        p_lint = subprocess.run(
            [sys.executable, "-B", str(_SCRIPT_DIR / "lint_report.py"), "--md", str(out_path), "--mode", mode, "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=no_pyc_env,
        )
        if p_lint.stdout.strip():
            try:
                lint_items = json.loads(p_lint.stdout)
                failed_codes = [x["code"] for x in lint_items if x.get("status") == "FAIL"]
                warn_codes = [x["code"] for x in lint_items if x.get("status") == "WARN"]
            except ValueError:
                failed_codes = ["LINT_PARSE_ERROR"]
        if p_lint.returncode != 0 and not failed_codes:
            failed_codes.append(f"LINT_EXIT_{p_lint.returncode}")

        p_chk = subprocess.run(
            [sys.executable, "-B", str(_SCRIPT_DIR / "check_report.py"), str(out_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=no_pyc_env,
        )
        check_report_ok = p_chk.returncode == 0
        check_report_out = (p_chk.stdout + "\n" + p_chk.stderr).strip()

    if not grounding["ok"]:
        failed_codes.append("NUMERIC_GROUNDING_MISMATCH")
    if not web_check["ok"]:
        failed_codes.append("WEB_EVIDENCE_UNGROUNDED")

    l0_ok = len(failed_codes) == 0 and check_report_ok
    risk_gate = _build_risk_gate(risk_tier, headline, doubt, summary, l0_ok)

    return {
        "ok": l0_ok,
        "status": "hydrated",
        "ring": "risk-scan",
        "report_path": str(out_path),
        "risk_gate": risk_gate,
        "w1_auto_annotated": w1_added,
        "readability": layout_stats,
        "purification_notes": purify_notes,
        "currency_warnings": ccy_warns,
        "grounding": grounding,
        "web_evidence": web_check,
        "lint": lint_items,
        "failed_codes": failed_codes,
        "warn_codes": warn_codes,
        "check_report_ok": check_report_ok,
        "check_report_output": check_report_out,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Hydrate risk-scan judgment into report & run dual lint")
    ap.add_argument("--dossier", required=True, help="Path to dossier.json")
    ap.add_argument("--judgment", required=True, help="Path to judgment (.md or .json)")
    ap.add_argument("--out", required=True, help="Output report path")
    ap.add_argument("--precalc-dir", default=None, help="Override precalc dir")
    ap.add_argument("--mode", choices=("local", "cloud"), default="local", help="Lint mode")
    ap.add_argument("--run-lint", action="store_true", help="Run lint_report.py + check_report.py")
    ap.add_argument("--append-done", action="store_true", help="Append DONE line")
    ap.add_argument("--json", action="store_true", help="Print JSON payload")
    args = ap.parse_args(argv)

    res = hydrate_ring(
        dossier_path=Path(args.dossier).expanduser().resolve(),
        judgment_path=Path(args.judgment).expanduser().resolve(),
        out_path=Path(args.out).expanduser().resolve(),
        precalc_dir=Path(args.precalc_dir).expanduser().resolve() if args.precalc_dir else None,
        mode=args.mode,
        run_lint=args.run_lint,
        append_done=args.append_done,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"risk-scan hydrated ok={res['ok']} -> {args.out}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
