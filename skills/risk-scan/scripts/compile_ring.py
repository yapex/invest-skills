#!/usr/bin/env python3
"""risk-scan per-ring compiler: executes 8-stage run_bundle.py and emits brief_risk-scan.md + precalc."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = _SCRIPT_DIR.parent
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
_BIO = _MS.load_shared_module("bundle_io.py", "invest_shared_bundle_io")
YI = 1e8


def _year_sort_score(period_label: str) -> float:
    s = str(period_label).strip().rstrip("*")
    parts = _BIO.period_parts(s)
    if not parts:
        return 0.0
    yr, suf, _ = parts
    frac = {"": 1.0, "FY": 1.0, "H2": 1.0, "Q4": 1.0, "Q3": 0.75, "H1": 0.5, "Q2": 0.5, "Q1": 0.25}.get(suf, 1.0)
    return yr + frac


def _series_map(bundle: dict[str, Any], field: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for p, v in _BIO.series(bundle, field):
        if isinstance(v, (int, float)):
            out[p] = float(v)
    return out


def _build_overview_rows(bundle: dict[str, Any], spec: dict[str, Any]) -> list[dict[str, Any]]:
    rev_map: dict[str, float] = {}
    for rf in spec["revenue_fields"]:
        rev_map = _series_map(bundle, rf)
        if rev_map:
            break
    np_map = _series_map(bundle, "parent_net_profit")
    ded_map = _series_map(bundle, "deduct_profit")
    gp_map = _series_map(bundle, "gross_profit")
    cost_map = _series_map(bundle, "operating_cost")
    ocf_map = _series_map(bundle, "operating_cash_flow")
    eq_map = _series_map(bundle, "parent_equity") or _series_map(bundle, "total_equity")

    fy_periods = sorted(
        [p for p in rev_map if (_BIO.period_parts(p) or (0, "", ""))[1] == "FY"],
        key=_year_sort_score,
        reverse=True,
    )[:10]

    data_through = _BIO.canonical_period((bundle.get("meta") or {}).get("data_through") or "")
    target_periods = list(fy_periods)
    if (
        data_through
        and data_through in rev_map
        and data_through not in target_periods
        and (not fy_periods or _year_sort_score(data_through) > _year_sort_score(fy_periods[0]))
    ):
        target_periods.insert(0, data_through)

    rows: list[dict[str, Any]] = []
    for p in target_periods:
        parts = _BIO.period_parts(p)
        label = f"{parts[0]}" if (parts and parts[1] == "FY") else f"{p}*"
        rev = rev_map.get(p)
        npv = np_map.get(p)
        ded = ded_map.get(p)
        gp = gp_map.get(p) if p in gp_map else ((rev - cost_map[p]) if (rev is not None and p in cost_map) else None)
        ocf = ocf_map.get(p)
        eq = eq_map.get(p)

        gm = (gp / rev * 100.0) if (gp is not None and rev) else None
        ocf_np = (ocf / npv) if (ocf is not None and npv) else None
        roe = (npv / eq * 100.0) if (npv is not None and eq) else None

        rows.append({
            "period": p,
            "label": label,
            "revenue_yi": round(rev / YI, 2) if rev is not None else None,
            "parent_np_yi": round(npv / YI, 2) if npv is not None else None,
            "deduct_np_yi": round(ded / YI, 2) if ded is not None else None,
            "gross_margin_pct": round(gm, 1) if gm is not None else None,
            "ocf_yi": round(ocf / YI, 2) if ocf is not None else None,
            "ocf_to_np": round(ocf_np, 2) if ocf_np is not None else None,
            "roe_pct": round(roe, 1) if roe is not None else None,
        })
    return rows


def _detect_adapters(bundle: dict[str, Any], calc_json: dict[str, Any]) -> list[str]:
    adapters: list[str] = []
    meta = bundle.get("meta") or {}
    ind = str(meta.get("industry") or meta.get("sector") or "")
    if any(k in ind for k in ("互联网", "软件", "平台", "零售", "连锁", "金融", "银行", "交易所")):
        adapters.append("adapters/industry-red-flags.md")
    if calc_json.get("fin_sub_ocf"):
        adapters.append("adapters/financial-subsidiary.md")
    return adapters


def _build_brief_risk(
    bundle: dict[str, Any],
    calc_json: dict[str, Any],
    calc_txt: str,
    dossier: dict[str, Any],
    overview_rows: list[dict[str, Any]],
    focus: str,
) -> str:
    meta = bundle.get("meta") or {}
    mkt = _MS.normalize_market(meta.get("market"))
    ccy = calc_json.get("amount_unit") or "亿"
    cagr = (calc_json.get("cagr") or {}).get("value")
    cagr_str = f"{cagr:.1%}" if isinstance(cagr, (int, float)) else "—"

    lines = [
        f"# Risk-Scan 预编译快路径任务书 · {meta.get('company')} ({meta.get('code')}) · {calc_json.get('data_through')}",
        "",
        "## 执行协议（0–1 轮有界取证）",
        "- 8 段固化计算器（`run_bundle.py`）与公告/审计/附注一手摘录已内嵌，**严禁调用 Bash/Python/grep 或读其他文件**。",
        "- **默认 0 轮**：按下方 `<!-- BLOCK: ... -->` 锚点直接输出判断增量；若发现关键异常缺附注，改输出 `<!-- BLOCK: need_evidence -->` JSON 数组。",
        "- **门禁红线（极重要）**：",
        "  1. 结论置顶，**禁止选股/买卖建议**（禁 BUY/SELL/推荐买入/目标价）；",
        "  2. **每条 `- ✅/❓/❌/➖` 判定 bullet 必须 ≤ 115 字**，且所有 bullet 正文严禁出现内部编号或禁词（`R0xx`/`Layer`/`C1-C7`/`坑点`/`adj`/`【数据计算】`）；",
        "  3. 正文仅用单一报表币种代码（`CNY`/`HKD`/`USD`），禁用 `¥`；",
        "  4. **正文零裸文件名（`.txt`/`.pdf`）与零 `L行号`**，仅用 `[1]`/`[2]` 引用，完整定位写在 `evidence_rows` 块中。",
        "",
        f"## 市场口径与预计算摘要（{mkt.upper()}）",
        f"- 营收字段：`{calc_json.get('revenue_field')}`｜单位：`{ccy}`｜十年营收 CAGR：{cagr_str}",
        f"- 缺口数量：{len(calc_json.get('gaps') or [])}｜警告数量：{len(calc_json.get('warnings') or [])}",
    ]
    if focus:
        lines.append(f"- 研究重点：{focus}")
    if mkt == "cn":
        lines.append("- A 股注意：比率分母用 `operating_revenue`；核查母公司其他应收、质押与财务子公司四科目。")
    elif mkt == "hk":
        lines.append("- 港股注意：核查原币 vs 港元汇率；无单独研发列示时不误判。")
    else:
        lines.append("- 美股注意：合并 `sga_expense`，母公司口径标不适用；核查 SBC、表外承诺与 OI&E 扰动。")

    lines.extend([
        "",
        "## 十年财务速览（由近到早）",
        f"| 年度 | 营业收入（{ccy}） | 归母净利（{ccy}） | 扣非净利（{ccy}） | 毛利率 | 经营现金流（{ccy}） | 净现比 | ROE |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for r in overview_rows:
        lines.append(
            f"| {r['label']} | {r['revenue_yi'] or '—'} | {r['parent_np_yi'] or '—'} | "
            f"{r['deduct_np_yi'] or '—'} | {str(r['gross_margin_pct']) + '%' if r['gross_margin_pct'] is not None else '—'} | "
            f"{r['ocf_yi'] or '—'} | {r['ocf_to_np'] or '—'} | {str(r['roe_pct']) + '%' if r['roe_pct'] is not None else '—'} |"
        )

    lines.extend([
        "",
        "## `run_bundle.py` 8 段输出摘要",
        "```text",
        calc_txt[:4000],
        "```",
        "",
        "## 报告期公告标题与 L0 提示",
    ])
    for ann in (dossier.get("announcements") or [])[:25]:
        lines.append(f"- {'[L0风险]' if ann.get('l0_flagged') else '[公告]'} {ann.get('date') or ''} {ann['title']}".strip())

    lines.extend([
        "",
        "## 一手证据索引提示（正文只引用 `[1]`/`[2]`，完整文件+行号填入 `evidence_rows`）",
    ])
    for ev in (dossier.get("evidence_registry") or [])[:12]:
        lines.append(f"- `[{ev['ref_num']}]` {ev['file']} L{ev['line_start']}-L{ev['line_end']} ({ev['section']})")

    lines.extend([
        "",
        "## 输出格式模板（严格保留 `<!-- BLOCK: ... -->` 标签）",
        "```markdown",
        "<!-- BLOCK: meta -->",
        '```json',
        '{"risk_tier": "🟢 低风险 / 🟡 中风险 / 🟠 中高风险 / 🔴 高风险 / ⛔ 直接排除", "headline": "含核心定量指标的一句话总判", "enterprise_type": "常规制造业/轻资产平台/金融类等"}',
        '```',
        "<!-- BLOCK: conclusion_bullets -->",
        "- ✅ **硬伤红灯与公告全量扫描**：...（≤115字，含审计意见与公告扫描结果）",
        "- ✅ **核心财务印证**：...（≤115字，含至少 2 个定量指标）",
        "- ❓ **主要关注点 / 排险跟踪**：...（≤115字）",
        "<!-- BLOCK: unexcluded_doubt -->",
        "本期核心科目与公告齐全，...",
        "<!-- BLOCK: l0_section -->",
        "**节首总判**：...",
        "- ✅ **审计意见为标准无保留。** ...（≤115字）",
        "- ✅ **审计机构连续稳定。** ...（≤115字）",
        "- ✅ **大股东股权质押安全。** ...（≤115字）",
        "- ✅ **独立董事无公开质疑或反对票。** ...（≤115字）",
        "- ✅ **核心财务与董秘岗位稳定（已全量扫描报告期公告标题）。** ...（≤115字）",
        "- ✅ **无监管立案、处罚或市场禁入记录。** ...（≤115字）",
        "**节尾结论**：...",
        "<!-- BLOCK: signals_lead -->",
        "节首总判...",
        "<!-- BLOCK: signals_bullets -->",
        "- ✅ **利润质量与四分法正常。** ...",
        "- ✅ **货币资金与存贷结构健康。** ...",
        "- ✅ **应收、存货与资产结构无虚胖。** ...",
        "- ✅ **收现回款与分红覆盖扎实。** ...",
        "- ✅ **未触发高危组合预警。** ...",
        "<!-- BLOCK: signals_tail -->",
        "节尾结论...",
        "<!-- BLOCK: penetration_lead -->",
        "节首总判...",
        "<!-- BLOCK: penetration_bullets -->",
        "- ✅ **主业利润变现比达标。** ...",
        "- ✅ **上下游资金占用能力清晰。** ...",
        "- ✅ **现金流肖像稳健。** ...",
        "- ✅ **归属结构匹配，无体外藏亏迹象。** ...",
        "- ✅ **母子公司资金往来清晰。** ...",
        "- ✅ **排险偿债安全垫充裕。** ...",
        "<!-- BLOCK: penetration_tail -->",
        "节尾结论...",
        "<!-- BLOCK: premises_lead -->",
        "节首总判...",
        "<!-- BLOCK: premises_bullets -->",
        "- ✅ **利润为真：符合。** ...",
        "- ✅ **利润可持续：符合。** ...",
        "- ✅ **无需大量再投入：符合。** ...",
        "<!-- BLOCK: falsify_rows -->",
        "| 监控指标 | 作废量化阈值（如连续 2 年低于 0.70） | 观察时点（如 2026–2027 年报） | 去处 |",
        "| 监控指标 | 作废量化阈值 | 观察时点 | 去处 |",
        "<!-- BLOCK: evidence_rows -->",
        "| 审计意见 | ✅ 通过 | 标准无保留意见 | 2025 年报审计报告节 L1 |",
        "| 财务附注 | ✅ 通过 | 核心指标核对 | 2025 年报附注 L2 |",
        "```",
    ])
    return "\n".join(lines) + "\n"


def compile_ring(
    *,
    bundle_path: Path,
    dossier_path: Path,
    out_dir: Path,
    period: Optional[str] = None,
    focus: str = "",
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    precalc_dir = out_dir / "precalc"
    precalc_dir.mkdir(parents=True, exist_ok=True)

    bundle = _BIO.load_bundle(bundle_path)
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    meta = bundle.get("meta") or {}
    mkt = _MS.normalize_market(meta.get("market"))
    spec = _MS.get_market_spec(mkt)

    run_bundle_py = SKILL_DIR / "calculators" / "run_bundle.py"
    no_pyc_env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    p_json = subprocess.run(
        [sys.executable, "-B", str(run_bundle_py), str(bundle_path), "--skip-validate", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=no_pyc_env,
    )
    p_txt = subprocess.run(
        [sys.executable, "-B", str(run_bundle_py), str(bundle_path), "--skip-validate"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=no_pyc_env,
    )
    ok_calc = p_json.returncode == 0
    calc_json = json.loads(p_json.stdout) if (ok_calc and p_json.stdout.strip()) else {}
    calc_txt = (p_txt.stdout or "") + (("\n[stderr]\n" + p_txt.stderr) if p_txt.stderr else "")

    (precalc_dir / "risk_bundle.json").write_text(json.dumps(calc_json, ensure_ascii=False, indent=2), encoding="utf-8")
    (precalc_dir / "risk_bundle.txt").write_text(calc_txt, encoding="utf-8")

    overview_rows = _build_overview_rows(bundle, spec)
    l1_sig = calc_json.get("layer1_signals") or {}
    solv = calc_json.get("solvency") or {}

    risk_summary_for_3r = {
        "company": calc_json.get("company") or meta.get("company"),
        "code": calc_json.get("code") or meta.get("code"),
        "market": mkt,
        "currency": meta.get("currency") or spec["default_currency"],
        "amount_unit": calc_json.get("amount_unit") or "亿",
        "data_through": calc_json.get("data_through") or meta.get("data_through"),
        "cagr": (calc_json.get("cagr") or {}).get("value"),
        "gaps_count": len(calc_json.get("gaps") or []),
        "warnings_preview": "; ".join((calc_json.get("warnings") or [])[:3]) or "无",
        "verdict": (l1_sig.get("profit_structure") or {}).get("verdict") or "待判断",
        "solvency_red_flags": (solv.get("red_flags") or [])[:3],
        "overview_rows": overview_rows,
        "adapters": _detect_adapters(bundle, calc_json),
    }
    (precalc_dir / "risk_summary_for_3r.json").write_text(
        json.dumps(risk_summary_for_3r, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    brief_path = out_dir / "brief_risk-scan.md"
    brief_path.write_text(
        _build_brief_risk(bundle, calc_json, calc_txt, dossier, overview_rows, focus),
        encoding="utf-8",
    )

    return {
        "ok": ok_calc,
        "ring": "risk-scan",
        "brief_path": str(brief_path),
        "risk_bundle_json": str(precalc_dir / "risk_bundle.json"),
        "risk_summary_for_3r": str(precalc_dir / "risk_summary_for_3r.json"),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Compile risk-scan brief and precalc bundle outputs")
    ap.add_argument("--bundle", required=True, help="Path to bundle.json")
    ap.add_argument("--dossier", required=True, help="Path to dossier.json")
    ap.add_argument("--out-dir", required=True, help="Compiled output directory")
    ap.add_argument("--period", default=None, help="Target period")
    ap.add_argument("--focus", default="", help="Optional focus topic")
    ap.add_argument("--json", action="store_true", help="Print JSON summary")
    args = ap.parse_args(argv)

    res = compile_ring(
        bundle_path=Path(args.bundle).expanduser().resolve(),
        dossier_path=Path(args.dossier).expanduser().resolve(),
        out_dir=Path(args.out_dir).expanduser().resolve(),
        period=args.period,
        focus=args.focus,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"risk-scan compiled ok={res['ok']} -> {res['brief_path']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
