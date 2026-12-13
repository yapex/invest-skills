#!/usr/bin/env python3
"""earnings-teardown per-ring compiler: runs calc_verify.py, reads optional Wave-1 digest, and emits brief_teardown.md."""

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
    alias = "et_market_specs"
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
_MB = _MS.load_shared_module("market_base.py", "invest_shared_market_base")
YI = 1e8


def _yi(val: Optional[float]) -> Optional[float]:
    if not isinstance(val, (int, float)):
        return None
    return round(float(val) / YI, 2)


def _pct(val: Optional[float]) -> Optional[float]:
    if not isinstance(val, (int, float)):
        return None
    return round(float(val), 1)


def _build_bs_5q(bundle: dict[str, Any], period: str) -> list[dict[str, Any]]:
    cash_map = dict(_BIO.series(bundle, "cash_and_equivalents"))
    debt_map = dict(_BIO.series(bundle, "interest_bearing_debt"))
    ar_map = dict(_BIO.series(bundle, "accounts_receivable"))
    cl_map = dict(_BIO.series(bundle, "contract_liab")) or dict(_BIO.series(bundle, "deferred_revenue"))

    all_periods = sorted(
        {p for p, _ in _BIO.series(bundle, "cash_and_equivalents")},
        key=lambda p: _BIO.parse_period(p) or (0, 0),
        reverse=True,
    )
    cutoff = _BIO.parse_period(period)
    if cutoff:
        all_periods = [p for p in all_periods if (_BIO.parse_period(p) or (0, 0)) <= cutoff]
    chosen = all_periods[:5]
    rows: list[dict[str, Any]] = []
    for p in chosen:
        c = cash_map.get(p)
        d = debt_map.get(p)
        net_c = (c - d) if (isinstance(c, (int, float)) and isinstance(d, (int, float))) else None
        rows.append({
            "period": p,
            "cash_yi": _yi(c),
            "debt_yi": _yi(d),
            "net_cash_yi": _yi(net_c),
            "ar_yi": _yi(ar_map.get(p)),
            "contract_liab_yi": _yi(cl_map.get(p)),
        })
    return rows


def _extract_wave1_digest(wave1_paths: Sequence[Path]) -> str:
    if not wave1_paths:
        return ""
    chunks: list[str] = []
    for p in wave1_paths:
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore").strip()
        # Keep concise heading + key conclusion lines (budgeted <= 950 chars each)
        kept = [ln for ln in text.splitlines() if ln.strip()][:18]
        snippet = "\n".join(kept)[:900]
        chunks.append(f"### 来自 `{p.name}`\n{snippet}")
    return "\n\n".join(chunks)[:1900]


def _detect_adapters(bundle: dict[str, Any]) -> list[str]:
    meta = bundle.get("meta") or {}
    mkt = _MS.normalize_market(meta.get("market"))
    ind = str(meta.get("industry") or meta.get("sector") or "")
    out: list[str] = []
    if mkt == "us" or meta.get("fiscal_year_end") not in (None, "12-31"):
        out.append("adapters/us-megacap.md")
    if any(k in ind for k in ("酒", "化工", "周期", "能源")):
        out.append("adapters/cyclical-and-liquor.md")
    if any(k in ind for k in ("零售", "连锁", "餐饮", "传媒")):
        out.append("adapters/retail-chain-media.md")
    return out


def _build_brief_teardown(
    bundle: dict[str, Any],
    summary: dict[str, Any],
    dossier: dict[str, Any],
    wave1_digest: str,
    focus: str,
) -> str:
    meta = bundle.get("meta") or {}
    mkt = summary["market"]
    amt = summary["amount_unit"]
    sq = summary["sq"]
    ttm = summary["ttm"]
    ann = summary["annuals"]

    lines = [
        f"# Earnings-Teardown v4 预编译快路径任务书 · {meta.get('company')} ({meta.get('code')}) · {summary['period']}",
        "",
        "## 执行协议（0–1 轮有界取证）",
        "- `calc_verify.py` 三层滚动计算、五恒等式校验与 L1/L1.5 证据已内嵌，**严禁调用 Bash/Python/grep 或读其他文件**。",
        "- **默认 0 轮**：按下方 `<!-- BLOCK: ... -->` 锚点直接输出判断增量；若发现核心异动缺附注，改输出 `<!-- BLOCK: need_evidence -->` JSON 数组。",
        "- **W2 中文 STE 100% 硬红线（极重要，违例告警）**：",
        "  1. 正文每句 ≤ 45 字（上限 60 字），**0 个** ≥3 逗号/分号的长句；",
        "  2. **0 个「被」字**（全改为主动句），**0 个弱动词**（禁：`进行`、`作出`、`呈现`、`录得`、`予以`、`加以`）；",
        "  3. **0 个黑话比喻与夸张词**（禁：`显著`/`大幅`/`飙升`/`暴涨`/`暴跌`/`安全垫`/`勾稽`/`穿透`/`斜率`/`放量`/`退坡`/`黑箱`/`硬闸`/`留痕`/`锚点`/`闭环`/`托底`/`门槛`/`阵痛`/`现金牛`）；",
        "  4. 英文缩写（如 `TTM`、`OCF`、`FCF`、`CapEx`、`SBC`、`PE`）首次出现必附中文全称；",
        "  5. 正文只用 `[1]`、`[2]` 轻量编号，**禁止写裸文件名（`.txt`/`.pdf`）、`L行号` 或 `[call ...]`**（全部留给水合器放入文末 `### 3.3`）。",
        "  - *反例*：公司营收**呈现显著**增长，**被**新业务推动，毛利率**大幅**扩张。",
        "  - *正例*：公司营收同比增长 12%，新业务贡献主要增量，毛利率提升 1.4 个百分点。",
        "",
        f"## 市场口径与三层滚动预计算结果（{mkt.upper()}，单位：{amt}）",
        f"- 期间：`{summary['period']}`（模式：`{sq.get('mode')}`）｜最新单期营收 `{sq['values'].get('revenue_yi')}` {amt}（同比 `{sq['yoy'].get('revenue_pct')}%` / 环比 `{sq['qoq'].get('revenue_pct')}%`）",
        f"- TTM 营收 `{ttm.get('revenue_yi')}` {amt}｜TTM 核心利润 `{ttm.get('core_profit_yi')}` {amt}｜TTM 经营现金流 `{ttm.get('ocf_yi')}` {amt}｜TTM 自由现金流 `{ttm.get('fcf_yi')}` {amt}",
        f"- TTM 毛利率 `{ttm.get('gross_margin_pct')}%`｜TTM 核心利润率 `{ttm.get('core_margin_pct')}%`｜TTM 净利率 `{ttm.get('net_margin_pct')}%`",
        f"- 前两年年报对照：{', '.join(a['period'] + ' 营收 ' + str(a.get('revenue_yi')) for a in ann[:2])}",
    ]
    if focus:
        lines.append(f"- 本期研究重点：{focus}")
    if summary.get("triggered_adapters"):
        lines.append(f"- 触发特例插件提示：{', '.join(summary['triggered_adapters'])}")
    if wave1_digest:
        lines.extend(["", "## Wave-1 前置参考（3R 与排雷摘要）", wave1_digest])

    if dossier.get("anomaly_triggers"):
        lines.append("\n## 优先排进核心议题的异常触发器")
        for tr in dossier["anomaly_triggers"]:
            lines.append(f"- `{tr['code']}` {tr['title']}：{tr['detail']}")

    lines.append("\n## 一手证据索引提示（正文用 `[1]`/`[2]` 引用）")
    for ev in (dossier.get("evidence_registry") or [])[:12]:
        lines.append(f"- `[{ev['ref_num']}]` ({ev['level']}) {ev['summary']}")

    lines.extend([
        "",
        "## 输出格式模板（严格保留 `<!-- BLOCK: ... -->` 标签，全篇遵守 STE 短句主动无黑话规范）",
        "```markdown",
        "<!-- BLOCK: meta -->",
        '```json',
        '{"accounting_standard": "中国企业会计准则/IFRS/US GAAP", "report_period_label": "2026 年第三季度", "dynamic_lens": "本期 2-3 维核心分析重点", "verdict_summary": "1 段平实定性结论（短句主动，无被字无黑话）。"}',
        '```',
        "<!-- BLOCK: core_overview -->",
        "2-3 段短句总览（含单季与 TTM 定量数据及 `[1][2]` 引用）。",
        "<!-- BLOCK: issues_list -->",
        "1. **议题一（最高优先级｜主题）**：含定量数据的核心问题。",
        "2. **议题二（次高优先级｜主题）**：含定量数据的核心问题。",
        "<!-- BLOCK: open_question -->",
        "一句话说明走完核查仍缺少的信息及下期验证报告。",
        "<!-- BLOCK: issues_detail -->",
        "### 1.1 议题一：标题",
        "**异动起点**。具体异常数值。",
        "**核查路径与假设检验**。...",
        "- **假设 A（解释一）→ 已证实 / 已排除。** 短句论证 [1]。",
        "**分层判断与护城河含义**。",
        "- **L1 财报实锤层**：...",
        "- **L2/L3 推论与披露缺口**：...",
        "- **对护城河的实质影响**：...",
        "> **延伸关注点（暂未展开，可按需追问）**：",
        "> 1. **延伸方向**。说明。",
        "<!-- BLOCK: baseline_and_valuation -->",
        "- **常规业务支柱**。...",
        "- **费用控制与权益归属**。...",
        "- **资本开支与资产安全**。...",
        "- **当前估值参考**：市值与市盈率（PE）仅供客观对照，不构成买卖建议。",
        "**已核实、影响不大的次要波动（确认全表已查明，不占用正文篇幅）**：",
        "1. **次要波动 1**。说明。",
        "<!-- BLOCK: falsify_rows -->",
        "| 1. 对应议题一 | 量化作废阈值（如连续两季毛利率跌破 35%） | FY2026 年报 | 重估判断 |",
        "| 2. 对应议题二 | 量化作废阈值 | FY2026 年报 | 重估判断 |",
        "<!-- BLOCK: silence_rows -->",
        "| 口径切换 | 本期无 | 下期年报核实 |",
        "| 缺席量化指引 | 管理层未给出明年费用率区间 | 下期年报核实 |",
        "<!-- BLOCK: prior_tracking -->",
        "1. **上期跟踪项 1**。本期核查结果。",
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
    wave1_inputs: Sequence[Path] = (),
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    precalc_dir = out_dir / "precalc"
    precalc_dir.mkdir(parents=True, exist_ok=True)

    bundle = _BIO.load_bundle(bundle_path)
    dossier = json.loads(dossier_path.read_text(encoding="utf-8"))
    meta = bundle.get("meta") or {}
    mkt = _MS.normalize_market(meta.get("market"))
    spec = _MS.get_market_spec(mkt)
    ccy = meta.get("currency") or spec["default_currency"]
    eff_period = _BIO.canonical_period(period or meta.get("data_through") or "") or str(meta.get("data_through") or "")

    calc_py = _SCRIPT_DIR / "calc_verify.py"
    no_pyc_env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    p_json = subprocess.run(
        [sys.executable, "-B", str(calc_py), str(bundle_path), "--period", eff_period, "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=no_pyc_env,
    )
    p_txt = subprocess.run(
        [sys.executable, "-B", str(calc_py), str(bundle_path), "--period", eff_period],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=no_pyc_env,
    )
    ok_calc = p_json.returncode == 0
    calc_json = json.loads(p_json.stdout) if (ok_calc and p_json.stdout.strip()) else {}
    calc_txt = (p_txt.stdout or "") + (("\n[stderr]\n" + p_txt.stderr) if p_txt.stderr else "")

    (precalc_dir / "teardown_verify.json").write_text(json.dumps(calc_json, ensure_ascii=False, indent=2), encoding="utf-8")
    (precalc_dir / "teardown_verify.txt").write_text(calc_txt, encoding="utf-8")

    rw = calc_json.get("rolling_window") or {}
    sq_raw = rw.get("single_quarter") or {}
    sq_vals = sq_raw.get("values") or {}
    sq_yoy = sq_raw.get("yoy") or {}
    sq_qoq = sq_raw.get("qoq") or {}
    ttm_raw = rw.get("ttm") or {}
    ttm_vals = ttm_raw.get("values") or {}
    ttm_turn = ttm_raw.get("turnover") or {}

    def _pack_vals(v: dict[str, Any]) -> dict[str, Any]:
        rev_raw = v.get("revenue")
        op_raw = v.get("operating_profit")
        cap_raw = v.get("capital_expenditure")
        op_margin = (
            round(float(op_raw) / float(rev_raw) * 100.0, 2)
            if (isinstance(rev_raw, (int, float)) and isinstance(op_raw, (int, float)) and float(rev_raw))
            else None
        )
        return {
            "revenue_yi": _yi(rev_raw),
            "operating_cost_yi": _yi(v.get("operating_cost")),
            "gross_profit_yi": _yi(v.get("gross_profit")),
            "operating_profit_yi": _yi(op_raw),
            "core_profit_yi": _yi(v.get("core_profit")),
            "parent_np_yi": _yi(v.get("parent_net_profit")),
            "ocf_yi": _yi(v.get("operating_cash_flow")),
            "capex_yi": _yi(abs(float(cap_raw))) if isinstance(cap_raw, (int, float)) else None,
            "fcf_yi": _yi(v.get("free_cash_flow")),
            "gross_margin_pct": _pct(v.get("gross_margin")),
            "operating_margin_pct": op_margin,
            "core_margin_pct": _pct(v.get("core_profit_margin")),
            "net_margin_pct": _pct(v.get("parent_net_margin")),
        }

    ann_cols = []
    for col in (rw.get("annual_comparison") or {}).get("columns") or []:
        if col.get("is_ttm"):
            continue
        cv = col.get("values") or {}
        packed = _pack_vals(cv)
        packed["period"] = col.get("period")
        ann_cols.append(packed)

    _, close_val = _BIO.series(bundle, "close")[-1] if _BIO.series(bundle, "close") else (None, None)
    _, shares_val = _BIO.series(bundle, "total_shares")[-1] if _BIO.series(bundle, "total_shares") else (None, None)

    summary = {
        "ok": ok_calc,
        "company": meta.get("company") or meta.get("code") or "",
        "code": meta.get("code") or "",
        "market": mkt,
        "currency": ccy,
        "quote_currency": _BIO.quote_currency(meta) or ccy,
        "amount_unit": _MB.currency_unit_suffix(ccy),
        "period": eff_period,
        "as_of": meta.get("as_of") or "",
        "latest_close": round(float(close_val), 2) if isinstance(close_val, (int, float)) else None,
        "shares_yi": round(float(shares_val) / YI, 2) if isinstance(shares_val, (int, float)) else None,
        "sq": {
            "period": sq_raw.get("period") or eff_period,
            "label": sq_raw.get("label") or eff_period,
            "mode": sq_raw.get("mode") or "quarter",
            "yoy_period": sq_raw.get("yoy_period") or "",
            "qoq_period": sq_raw.get("qoq_period") or "",
            "values": _pack_vals(sq_vals),
            "yoy_values": _pack_vals(sq_raw.get("yoy_values") or {}),
            "qoq_values": _pack_vals(sq_raw.get("qoq_values") or {}),
            "yoy": {
                "revenue_pct": _pct(sq_yoy.get("revenue")),
                "gross_profit_pct": _pct(sq_yoy.get("gross_profit")),
                "core_profit_pct": _pct(sq_yoy.get("core_profit")),
                "parent_np_pct": _pct(sq_yoy.get("parent_net_profit")),
                "ocf_pct": _pct(sq_yoy.get("operating_cash_flow")),
                "fcf_pct": _pct(sq_yoy.get("free_cash_flow")),
            },
            "qoq": {
                "revenue_pct": _pct(sq_qoq.get("revenue")),
                "gross_profit_pct": _pct(sq_qoq.get("gross_profit")),
                "core_profit_pct": _pct(sq_qoq.get("core_profit")),
                "parent_np_pct": _pct(sq_qoq.get("parent_net_profit")),
                "ocf_pct": _pct(sq_qoq.get("operating_cash_flow")),
                "fcf_pct": _pct(sq_qoq.get("free_cash_flow")),
            },
        },
        "ttm": {
            **_pack_vals(ttm_vals),
            "overlap_quarters": ttm_raw.get("overlap_with_prev_fy_quarters"),
            "dso_days": _pct(ttm_turn.get("dso_days")),
            "dio_days": _pct(ttm_turn.get("dio_days")),
        },
        "annuals": ann_cols,
        "bs_5q": _build_bs_5q(bundle, eff_period),
        "identities": calc_json.get("identities") or [],
        "triggered_adapters": _detect_adapters(bundle),
    }

    summary_path = precalc_dir / "teardown_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    w1_digest = _extract_wave1_digest(wave1_inputs)
    brief_path = out_dir / "brief_teardown.md"
    brief_path.write_text(
        _build_brief_teardown(bundle, summary, dossier, w1_digest, focus),
        encoding="utf-8",
    )

    return {
        "ok": ok_calc,
        "ring": "teardown",
        "brief_path": str(brief_path),
        "summary_path": str(summary_path),
        "verify_json_path": str(precalc_dir / "teardown_verify.json"),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Compile earnings-teardown brief and rolling-window precalc")
    ap.add_argument("--bundle", required=True, help="Path to bundle.json")
    ap.add_argument("--dossier", required=True, help="Path to dossier.json")
    ap.add_argument("--out-dir", required=True, help="Compiled output directory")
    ap.add_argument("--period", default=None, help="Target period")
    ap.add_argument("--focus", default="", help="Optional focus topic")
    ap.add_argument("--wave1-inputs", default="", help="Comma-separated Wave-1 judgment/report paths")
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
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"teardown compiled ok={res['ok']} -> {res['brief_path']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
