#!/usr/bin/env python3
"""earnings-teardown per-ring compiler: runs calc_verify.py, reads optional Wave-1 digest, and emits brief_teardown.md."""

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
_DC = _MS.load_shared_module("dossier_core.py", "invest_shared_dossier_core")
YI = 1e8


def _yi(val: Optional[float]) -> Optional[float]:
    if not isinstance(val, (int, float)):
        return None
    return round(float(val) / YI, 2)


def _pct(val: Optional[float]) -> Optional[float]:
    if not isinstance(val, (int, float)):
        return None
    return round(float(val), 1)


def _build_bs_5q(
    bundle: dict[str, Any],
    period: str,
    dossier: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    cash_map = dict(_BIO.series(bundle, "cash_and_equivalents"))
    td_map = dict(_BIO.series(bundle, "term_deposits"))
    debt_map = dict(_BIO.series(bundle, "interest_bearing_debt"))
    ar_map = dict(_BIO.series(bundle, "accounts_receivable"))
    inv_map = dict(_BIO.series(bundle, "inventory"))
    cl_map = dict(_BIO.series(bundle, "contract_liab")) or dict(_BIO.series(bundle, "deferred_revenue"))
    fa_map = dict(_BIO.series(bundle, "fixed_assets"))
    cip_map = dict(_BIO.series(bundle, "construction_in_progress"))

    supp = (dossier or {}).get("filing_supplemental") or {}
    supp_td_yi = (
        supp.get("term_deposits_total_yi")
        or supp.get("term_deposits_and_other_yi")
        or supp.get("term_deposits_bs_total_yi")
    )
    eff_p = _BIO.canonical_period(period) or period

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
        cash_yi = _yi(c)
        debt_yi = _yi(d)
        net_c_yi = round(cash_yi - debt_yi, 2) if (cash_yi is not None and debt_yi is not None) else None
        td_yi = _yi(td_map.get(p))
        if td_yi is None and p == eff_p and isinstance(supp_td_yi, (int, float)):
            td_yi = round(float(supp_td_yi), 2)
        broad_net_yi = (
            round(cash_yi + td_yi - debt_yi, 2)
            if (cash_yi is not None and debt_yi is not None and td_yi is not None)
            else None
        )
        rows.append({
            "period": p,
            "cash_yi": cash_yi,
            "term_deposits_yi": td_yi,
            "debt_yi": debt_yi,
            "net_cash_yi": net_c_yi,
            "broad_net_cash_yi": broad_net_yi,
            "ar_yi": _yi(ar_map.get(p)),
            "inventory_yi": _yi(inv_map.get(p)),
            "contract_liab_yi": _yi(cl_map.get(p)),
            "fixed_assets_yi": _yi(fa_map.get(p)),
            "cip_yi": _yi(cip_map.get(p)),
        })
    return rows


def _extract_wave1_digest(wave1_paths: Sequence[Path]) -> str:
    if not wave1_paths:
        return ""
    key_pat = re.compile(
        r"^(?:#{1,3}\s+|[-*]\s*(?:✅|❓|❌|⚠️)|[^\n]*?(?:摘要定级|综合判定|最大未排除疑点|Right People|判断—证伪|核心结论|作废条件|核心财务印证|硬伤红灯))",
    )
    chunks: list[str] = []
    for p in wave1_paths:
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore").strip()
        non_empty = [ln.rstrip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("|---")]
        key_lines = [ln for ln in non_empty if key_pat.search(ln)]
        kept = key_lines[:28] if len(key_lines) >= 3 else non_empty[:22]
        snippet = "\n".join(kept)[:1300]
        chunks.append(f"### 来自 `{p.name}`\n{snippet}")
    return "\n\n".join(chunks)[:2600]


_ADAPTER_RULE_HINTS = {
    "adapters/us-megacap.md": "非日历财年须标截止日区间；排查 OI&E 公允价值扰动并剔除一次性投资损益；核算重资产租赁承诺。",
    "adapters/cyclical-and-liquor.md": "强周期/经销消费须查批价、隐性让价信号与渠道库存，周期股并列席勒 10 年均值估值。",
    "adapters/retail-chain-media.md": "连锁/点位型业务须拆门店或点位数量与单店/单点产出，识别关停低效点位导致的被动店效上升。",
    "adapters/financial-subsidiary.md": "含财务子公司集团，A 股比率分母严守 operating_revenue，并用四科目还原后主业 OCF 判获现率。",
}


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
    rev_op = _BIO.series(bundle, "operating_revenue")
    rev_tot = _BIO.series(bundle, "total_revenue")
    fin_hit = False
    if rev_op and rev_tot:
        op_last = rev_op[-1][1]
        tot_last = rev_tot[-1][1]
        if isinstance(op_last, (int, float)) and isinstance(tot_last, (int, float)) and op_last > 0 and tot_last > op_last * 1.05:
            fin_hit = True
    if fin_hit or any(k in ind for k in ("金融", "银行", "保险", "财务公司")):
        out.append("adapters/financial-subsidiary.md")
    return out


def _summarize_teardown_verify(calc_txt: str, max_chars: int = 4200) -> str:
    """Keep all calc_verify sections cleanly, always preserving quality checks, 3-layer rolling window, and identities."""
    text = calc_txt.strip()
    if not text:
        return "（无 calc_verify 输出）"
    if len(text) <= max_chars:
        return text

    sections = re.split(r"(?m)^(?=== )", text)
    priority_prefixes = (
        "== 质量穿透",
        "== 三层滚动窗口",
        "== 会计恒等式",
        "== 单季倒算",
        "== 近 3 期序列速览",
    )
    high: list[str] = []
    other: list[str] = []
    for sec in sections:
        s = sec.strip()
        if not s:
            continue
        if s.startswith(priority_prefixes):
            high.append(s)
        else:
            other.append(s)

    high_txt = "\n\n".join(high)
    rem = max(0, max_chars - len(high_txt) - 20)
    kept_other: list[str] = []
    used = 0
    for s in other:
        if used + len(s) + 2 <= rem:
            kept_other.append(s)
            used += len(s) + 2
        elif rem - used > 120:
            kept_other.append(s[: rem - used - 12] + "\n...（长序列表略）")
            break
    if kept_other:
        return "\n\n".join(kept_other) + "\n\n" + high_txt
    return high_txt


def _select_teardown_evidence(
    evidence_registry: Sequence[dict[str, Any]],
    budget_chars: int = 4200,
) -> list[dict[str, Any]]:
    priority = {
        "transcript_remarks": 0,
        "transcript_qa": 1,
        "transcript_prior": 2,
        "expense_nature": 3,
        "mda_profitability": 4,
        "segments": 5,
        "cashflow_capital": 6,
        "balance_notes": 7,
        "ma_divestiture": 8,
        "companion_disclosure": 9,
        "companion_quotes": 10,
        "companion_db": 11,
        "rpo_backlog": 12,
        "income_opex": 13,
        "transcript_quant": 14,
        "commitments": 15,
        "strategy_candor": 16,
    }
    raw = _DC.select_evidence_by_priority(
        evidence_registry,
        priority,
        budget_chars=budget_chars,
        excerpt_limit=520,
        default_priority=10,
        include_unlisted=True,
    )
    seen_eids: set[Any] = set()
    out: list[dict[str, Any]] = []
    for ev in raw:
        eid = (ev.get("ref_num"), ev.get("file"), ev.get("line_start"), ev.get("line_end"))
        if eid in seen_eids:
            continue
        seen_eids.add(eid)
        out.append(ev)
    return out


def _fmt_td(val: Any, suffix: str = "") -> str:
    if val is None:
        return "—"
    return f"{val}{suffix}"


def _build_brief_teardown(
    bundle: dict[str, Any],
    summary: dict[str, Any],
    calc_txt: str,
    dossier: dict[str, Any],
    wave1_digest: str,
    focus: str,
    human_note: str = "",
) -> str:
    meta = bundle.get("meta") or {}
    mkt = summary["market"]
    amt = summary["amount_unit"]
    sq = summary["sq"]
    sq_v = sq.get("values") or {}
    yoy = sq.get("yoy") or {}
    qoq = sq.get("qoq") or {}
    ttm = summary["ttm"]
    ann = summary["annuals"]
    a1 = ann[1] if len(ann) > 1 else {"period": "FY₋₁"}
    a0 = ann[0] if len(ann) > 0 else {"period": "FY₋₂"}
    ann_meta = summary.get("annual_comparison_meta") or {}

    lines = [
        f"# Earnings-Teardown v4 预编译快路径任务书 · {meta.get('company')} ({meta.get('code')}) · {summary['period']}",
        "",
        "## 执行协议（预编译计算底座 + 开放式侦探查证）",
        "- `calc_verify.py` 三层滚动计算、五恒等式校验与基础 L1/L1.5 摘录已内嵌，**严禁重跑已预编译计算器或修改只读文件**。",
        "- **允许并鼓励两项深度查证**：① **按需只读翻查本盒 `materials/` 完整原件**（如跨季 Q1/H1/Q3 公告、投资收益与公允价值变动附注、中报「资本承担 vs 其他承担」附注、上季与本季完整电话会逐字稿），彻底击穿异动根因；② **使用联网搜索（`google:search` / `google:browse`）**查证同季核心竞品财报（如 CapEx/云/广告增速）、独立第三方行业/MAU 格局及市场核心争议（反证搜索）。",
        "- **侦探核查五必看**（触发对应异动必查）：(a) 营业利润与归母净利背离时，查投资收益/公允价值浮盈占比并对照 Non-IFRS/扣非归母增速；(b) 按性质开支重排（算力基建+折旧 vs 雇员福利、研发人工 vs 非人工、内容成本与摊销合并）；(c) 同财年 Q1→H1→Q3 敞口/预付款/回购序列与中报承诺附注；(d) 上季 vs 本季电话会原话对比（指引口径迁移与坦诚反思）；(e) 同季外部竞品与行业反证对照（标 `[W1]`）。",
        "- **联网信源红线**：所有采信的外部联网事实必须在文末 `<!-- BLOCK: web_evidence -->` 登记 `W1..Wn`、维度、事实与日期、权威出处/URL，正文用 `[W1]` 引用；**严禁用联网数字覆盖本公司预编译 L1/L2 财务真值**。也可按需先输出 `<!-- BLOCK: need_evidence -->` 触发主机 0.2s 批量切段。",
        "- **移动端友好排版（零删减）**：保留全部定量证据与三阶核查深度，每段控制在 **2–3 句（≤140 字）**，段间、标题后与列表前后必留空行；`**异动起点**`/`**核查路径与假设检验**`/`**分层判断与护城河含义**` 各自独立成块；每条假设或基本盘条目超 120 字时拆成「加粗结论句 + 短子要点或独立短段」，禁止把整段塞成 250+ 字单行块。",
        "- **W2 中文 STE 100% 硬红线（极重要，违例告警）**：",
        "  1. 正文每句 ≤ 45 字（上限 60 字），**0 个** ≥3 逗号/分号的长句；",
        "  2. **0 个「被」字**（全改为主动句），**0 个弱动词**（禁：`进行`、`作出`、`呈现`、`录得`、`予以`、`加以`）；",
        "  3. **0 个黑话比喻与夸张词**（禁：`显著`/`大幅`/`飙升`/`暴涨`/`暴跌`/`安全垫`/`勾稽`/`穿透`/`斜率`/`放量`/`退坡`/`黑箱`/`硬闸`/`留痕`/`锚点`/`闭环`/`托底`/`门槛`/`阵痛`/`现金牛`/`失速`/`造血`/`吞噬`/`反超`/`拖累`）；",
        "  4. 英文缩写（如 `TTM`、`OCF`、`FCF`、`CapEx`、`SBC`、`PE`、`DSO`、`DIO`）首次出现必附中文全称；",
        "  5. 正文内嵌证据用 `[1]`/`[2]`、联网外部证据用 `[W1]`/`[W2]`，**禁止写裸文件名（`.txt`/`.pdf`）、`L行号` 或 `[call ...]`**（全部留给水合器放入文末 `### 3.3`）。",
        "  - *反例*：公司营收**呈现显著**增长，**被**新业务推动，毛利率**大幅**扩张。",
        "  - *正例*：公司营收同比增长 12%，新业务贡献主要增量，毛利率提升 1.4 个百分点。",
        "",
        f"## 市场口径与三层滚动核心指标预计算表（{mkt.upper()}，单位：{amt}）",
        f"- 期间：`{summary['period']}`（模式：`{sq.get('mode')}`）｜最新收盘价：`{summary.get('latest_close')}`｜总股本：`{summary.get('shares_yi')}` 亿股",
    ]
    if focus:
        lines.append(f"- 本期研究重点：{focus}")
    if human_note:
        lines.append(f"- **人工闸门关注指令（Human Gate Note）**：{human_note}")
    if summary.get("triggered_adapters"):
        lines.append("- **触发特例插件提示**：")
        for ad in summary["triggered_adapters"]:
            lines.append(f"  - `{ad}`：{_ADAPTER_RULE_HINTS.get(ad, '按对应特例规则核对口径差异。')}")

    lines.extend([
        "",
        f"| 指标（{amt} / %） | {sq.get('period')} 单期 | 同比 YoY | 环比 QoQ | TTM 滚动 | {a1['period']} | {a0['period']} |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ])
    for lbl, vk, yk, suf in (
        ("营业收入", "revenue_yi", "revenue_pct", ""),
        ("毛利", "gross_profit_yi", "gross_profit_pct", ""),
        ("毛利率", "gross_margin_pct", None, "%"),
        ("营业利润", "operating_profit_yi", "operating_profit_pct", ""),
        ("营业利润率", "operating_margin_pct", None, "%"),
        ("核心利润", "core_profit_yi", "core_profit_pct", ""),
        ("核心利润率", "core_margin_pct", None, "%"),
        ("归母净利", "parent_np_yi", "parent_np_pct", ""),
        ("净利率", "net_margin_pct", None, "%"),
        ("经营现金流(OCF)", "ocf_yi", "ocf_pct", ""),
        ("资本开支(CapEx)", "capex_yi", None, ""),
        ("自由现金流(FCF)", "fcf_yi", "fcf_pct", ""),
        ("核心获现率", "ocf_to_core", None, ""),
    ):
        yv = _fmt_td(yoy.get(yk), "%") if yk else "—"
        qv = _fmt_td(qoq.get(yk), "%") if yk else "—"
        lines.append(
            f"| {lbl} | {_fmt_td(sq_v.get(vk), suf)} | {yv} | {qv} | "
            f"{_fmt_td(ttm.get(vk), suf)} | {_fmt_td(a1.get(vk), suf)} | {_fmt_td(a0.get(vk), suf)} |"
        )
    lines.append(
        f"- **TTM 周转天数（期末 / 均值口径）**：DSO={_fmt_td(ttm.get('dso_days'), ' 天')}（均值 {_fmt_td(ttm.get('dso_days_avg'), ' 天')}）｜"
        f"DIO={_fmt_td(ttm.get('dio_days'), ' 天')}（均值 {_fmt_td(ttm.get('dio_days_avg'), ' 天')}）"
    )
    if ttm.get("cashflow_cutoff_note"):
        lines.append(f"- **现金流截面隔离提示**：{ttm['cashflow_cutoff_note']}")
    if ttm.get("spliced_prev_h2"):
        h2 = ttm["spliced_prev_h2"]
        lines.append(f"- **半年报拼接去年下半年 H2**：营收 {_fmt_td(h2.get('revenue'))} {amt}｜归母 {_fmt_td(h2.get('parent_net_profit'))} {amt}｜OCF {_fmt_td(h2.get('operating_cash_flow'))} {amt}")
    if ann_meta.get("overlap_warning"):
        lines.append(f"- **TTM 重叠提示**：{ann_meta['overlap_warning']}")

    bs_rows = summary.get("bs_5q") or []
    if bs_rows:
        has_td = any(r.get("term_deposits_yi") is not None for r in bs_rows)
        if has_td:
            lines.extend([
                "",
                f"## 近五季度资产负债表追踪（{amt}，含定期存款广义净现金）",
                "| 期末期次 | 现金 | 定期存款及其他 | 有息负债 | 广义净现金 | 应收账款 | 存货 | 合同负债 | 固定资产 | 在建工程 |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
            ])
            for row in bs_rows:
                bnc = row.get("broad_net_cash_yi")
                lines.append(
                    f"| {row['period']} | {_fmt_td(row.get('cash_yi'))} | {_fmt_td(row.get('term_deposits_yi'))} | {_fmt_td(row.get('debt_yi'))} | "
                    f"{_fmt_td(bnc)} | {_fmt_td(row.get('ar_yi'))} | {_fmt_td(row.get('inventory_yi'))} | "
                    f"{_fmt_td(row.get('contract_liab_yi'))} | {_fmt_td(row.get('fixed_assets_yi'))} | {_fmt_td(row.get('cip_yi'))} |"
                )
        else:
            lines.extend([
                "",
                f"## 近五季度资产负债表追踪（{amt}）",
                "| 期末期次 | 现金 | 有息负债 | 净现金 | 应收账款 | 存货 | 合同负债 | 固定资产 | 在建工程 |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            ])
            for row in bs_rows:
                lines.append(
                    f"| {row['period']} | {_fmt_td(row.get('cash_yi'))} | {_fmt_td(row.get('debt_yi'))} | "
                    f"{_fmt_td(row.get('net_cash_yi'))} | {_fmt_td(row.get('ar_yi'))} | {_fmt_td(row.get('inventory_yi'))} | "
                    f"{_fmt_td(row.get('contract_liab_yi'))} | {_fmt_td(row.get('fixed_assets_yi'))} | {_fmt_td(row.get('cip_yi'))} |"
                )

    lines.extend([
        "",
        "## `calc_verify.py` 质量穿透与三层核验全段输出（含比率桥、归属切割与转固监测）",
        "```text",
        _summarize_teardown_verify(calc_txt),
        "```",
    ])
    ct = summary.get("compounding_track") or {}
    if ct:
        def _fcp(v: Any) -> str:
            return f"{float(v) * 100.0:+.2f}%" if isinstance(v, (int, float)) else "暂无"
        lines.extend([
            "",
            "## 复利轨与护城河状态（前环假设量化对账）",
            f"- 营收年化增速：{_fcp(ct.get('rev_cagr'))}；自由现金流（FCF）年化增速：{_fcp(ct.get('fcf_cagr'))}；回购缩股年化：{_fcp(ct.get('share_shrink_cagr'))}；每股自由现金流年化：{_fcp(ct.get('fcf_per_share_cagr'))}。",
            f"- 五年更高轨道：{ct.get('on_5y_higher_track')}；七个百分点增速轨道：{ct.get('on_7pct_cagr_track')}；护城河状态：{ct.get('moat_status')}；跟踪状态建议：{ct.get('tracker_assumption_hint')}。",
        ])

    peers = dossier.get("peer_summaries") or []
    if peers:
        lines.extend([
            "",
            "## 离线可比同行核心指标（L1 包直算，用于三阶横向对标）",
            "| 公司 | 期次 | 营收同比 | 毛利率 | 营业利润率 | ROE | 净现比 | CapEx/营收 |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ])
        for p in peers:
            def _fp(val: Optional[float], is_pct: bool = True) -> str:
                if val is None:
                    return "—"
                return f"{val:.1%}" if is_pct else f"{val:.2f}"
            lines.append(
                f"| {p.get('company')} | {p.get('period')} | {_fp(p.get('revenue_yoy'))} | {_fp(p.get('gross_margin'))} | "
                f"{_fp(p.get('operating_margin'))} | {_fp(p.get('roe'))} | {_fp(p.get('ocf_to_np'), False)} | {_fp(p.get('capex_to_rev'))} |"
            )

    if wave1_digest:
        lines.extend(["", "## Wave-1 前置参考（3R 与排雷摘要）", wave1_digest])

    if dossier.get("anomaly_triggers"):
        lines.append("\n## 优先排进核心议题的异常触发器")
        for tr in dossier["anomaly_triggers"]:
            lines.append(f"- `{tr['code']}` {tr['title']}：{tr['detail']}")

    tr_meta = dossier.get("transcript_meta") or {}
    lines.append("\n## 电话会转写与报告期公告时间线")
    if tr_meta.get("status") == "ok" and tr_meta.get("file"):
        lines.append(
            f"- **电话会转写已就位**：`{tr_meta.get('file')}`（期次 {tr_meta.get('body_period') or tr_meta.get('period')}，"
            f"含问答={tr_meta.get('has_qa')}，清洗导航噪声 {tr_meta.get('nav_noise_stripped', 0)} 行）。"
        )
    else:
        lines.append("- **电话会缺稿提示**：本期未取得完整电话会逐字稿，严禁编造管理层口头指引。")

    anns = dossier.get("announcements") or []
    if anns:
        l0_anns = [a for a in anns if a.get("l0_flagged")]
        routine_anns = [a for a in anns if not a.get("l0_flagged")]
        lines.append(f"- 报告期公告归集共 {len(anns)} 条（L0 风险 {len(l0_anns)} 条）：")
        for ann in l0_anns:
            lines.append(f"  - [L0风险] {ann.get('date') or ''} {ann['title']}".strip())
        for ann in routine_anns[:15]:
            lines.append(f"  - [公告] {ann.get('date') or ''} {ann['title']}".strip())

    supp = dossier.get("filing_supplemental") or {}
    supp_bits: list[str] = []
    for sk, lbl in (
        ("non_ifrs_op_sq_yi", "单季 Non-IFRS 经营盈利"),
        ("non_ifrs_ex_ai_op_yi", "剔除新AI产品经营盈利"),
        ("non_ifrs_np_sq_yi", "单季 Non-IFRS 归母净利"),
        ("non_ifrs_np_ytd_yi", "累计 Non-IFRS 归母净利"),
        ("capex_accrual_sq_yi", "单季权责资本开支"),
        ("capex_accrual_ytd_yi", "累计权责资本开支"),
        ("capex_cash_sq_yi", "单季现金资本开支"),
        ("fcf_sq_yi", "单季自由现金流"),
        ("fcf_ex_prepay_sq_yi", "剔除算力预付款后 FCF"),
        ("prepayments_yi", "预付款项及按金"),
        ("term_deposits_and_other_yi", "定期存款及其他"),
        ("goodwill_yi", "账面商誉"),
        ("goodwill_addition_yi", "本期新增商誉"),
        ("interest_expense_yi", "累计利息支出"),
    ):
        if supp.get(sk) is not None:
            gw_p = supp.get("goodwill_period")
            lbl_eff = f"{gw_p}末{lbl}" if sk == "goodwill_yi" and gw_p else lbl
            supp_bits.append(f"{lbl_eff} {supp[sk]} {amt}")
    if supp_bits:
        lines.extend(["", "## L1 附注与经营补充数据（原文直抽，已纳入真值池）", "- " + "｜".join(supp_bits)])

    prior_items = dossier.get("prior_tracking_items") or []
    lines.append("\n## 上期跟踪项核销台账（严禁编造不存在的上期编号）")
    if prior_items:
        for it in prior_items[:15]:
            lines.append(f"- `{it['id']}`（`{it['file']}` L{it['line']}）：{it['text']}")
        lines.append("- **核销要求（硬门禁）**：`prior_tracking` 必须逐条覆盖上方**全部**真实编号并严格按原口径核销，漏任一编号将触发 `PRIOR_TRACKING_OMITTED` 阻断。")
    else:
        lines.append("- ⚠️ 本期未传入结构化上期跟踪台账；`prior_tracking` 块只能写「本期无预置上期跟踪台账，新建下期跟踪项如下：...」，**严禁编造**假上期跟踪编号或历史预期。")

    curated_ev = _select_teardown_evidence(dossier.get("evidence_registry") or [], budget_chars=4200)
    lines.append("\n## 分部、费用、资产与电话会 L1/L1.5 一手原文摘录（正文仅用 `[1]`/`[2]` 引用）")
    if curated_ev:
        for ev in curated_ev:
            lines.append(f"\n### `[{ev['ref_num']}]` ({ev['level']} · {ev.get('category')}) {ev['summary']}")
            lines.append(f"```text\n{ev['excerpt'][:520]}\n```")
    else:
        lines.append("- ⚠️ 暂未预抽到分部或电话会正文；若材料目录存在原件，请输出 `need_evidence` 点名补抽。")

    td_notes = [
        ni for ni in (dossier.get("note_index") or [])
        if re.search(
            r"segment|revenue|rpo|deferred|expense|lease|commit|capex|acqui|goodwill|"
            r"分部|收入|合同负债|研发|费用|承诺|商誉|固定资产|在建工程|Item\s+7",
            ni.get("heading", ""),
            re.I,
        )
    ][:20]
    if td_notes:
        lines.append("\n## 可用 1 轮 need_evidence 追查的分部/费用/固定资产附注地图")
        for ni in td_notes:
            lines.append(f"- `{ni['file']}` L{ni['line']}: {ni['heading']}")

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
        "",
        "**异动起点**。具体异常数值（2–3 句短段）。",
        "",
        "**核查路径与假设检验**。",
        "",
        "- **假设 A（解释一）→ 已证实 / 已排除。** 短句论证（超 120 字拆短段或短子要点）[1]。",
        "",
        "- **假设 B（解释二）→ 已证实。** 短句论证与同行对比 [1][W1]。",
        "",
        "**分层判断与护城河含义**。",
        "",
        "- **L1 财报实锤层**：...",
        "- **L2/L3 推论与披露缺口**：...",
        "- **对护城河的实质影响**：...",
        "",
        "> **延伸关注点（暂未展开，可按需追问）**：",
        "> 1. **延伸方向**。说明。",
        "<!-- BLOCK: baseline_and_valuation -->",
        "- **常规业务支柱**。短句分项交代各主力分部（超 120 字用分段短句展开）[1]。",
        "",
        "- **费用控制与权益归属**。...",
        "",
        "- **资本开支与资产安全**。...",
        "",
        "- **当前估值参考**：市值与市盈率（PE）仅供客观对照，不构成买卖建议。",
        "",
        "**已核实、影响不大的次要波动（确认全表已查明，不占用正文篇幅）**：",
        "",
        "1. **次要波动 1**。说明。",
        "<!-- BLOCK: falsify_rows -->",
        "| 1. 对应议题一 | 量化作废阈值（如连续两季毛利率跌破 35%） | FY2026 年报 | 重估判断 |",
        "| 2. 对应议题二 | 量化作废阈值 | FY2026 年报 | 重估判断 |",
        "<!-- BLOCK: silence_rows -->",
        "| 口径切换 | 本期无（写「未披露/沉默」前须核对 L1 摘录与附注地图如业务合并/按性质划分开支/预付款项，已披露禁写沉默） | 下期年报核实 |",
        "| 缺席量化指引 | 管理层未给出明年费用率区间 | 下期年报核实 |",
        "<!-- BLOCK: prior_tracking -->",
        "1. **跟踪项（逐条引用上方全部真实编号并按原口径核销，无台账则标新建下期跟踪项）**。本期核查结果。",
        "<!-- BLOCK: web_evidence -->",
        "| W1 | 同业/行业/反证 | 2026 年 XX 月 XX 日核实事实（含时间与关键数字） | 官方公告/权威机构出处与 URL | L1-竞品 / L3-核 |",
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
    human_note: str = "",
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
    verify_json_path = precalc_dir / "teardown_verify.json"
    tmp_json_path = precalc_dir / "teardown_verify.json.tmp"
    if tmp_json_path.exists():
        tmp_json_path.unlink()
    p_txt = subprocess.run(
        [
            sys.executable, "-B", str(calc_py), str(bundle_path),
            "--period", eff_period, "--json-out", str(tmp_json_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=no_pyc_env,
    )
    ok_calc = p_txt.returncode == 0
    if ok_calc and tmp_json_path.is_file():
        calc_json = json.loads(tmp_json_path.read_text(encoding="utf-8"))
        tmp_json_path.replace(verify_json_path)
    else:
        calc_json = {}
        if tmp_json_path.exists():
            tmp_json_path.unlink()
        if verify_json_path.exists():
            verify_json_path.unlink()
    calc_txt = (p_txt.stdout or "") + (("\n[stderr]\n" + p_txt.stderr) if p_txt.stderr else "")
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
        sga_raw = v.get("sga_expense")
        sell_raw = v.get("sell_expense")
        admin_raw = v.get("admin_expense")
        rd_raw = v.get("rd_expense")
        int_raw = v.get("interest_expense")
        op_margin = (
            round(float(op_raw) / float(rev_raw) * 100.0, 2)
            if (isinstance(rev_raw, (int, float)) and isinstance(op_raw, (int, float)) and float(rev_raw))
            else None
        )
        opex_rate = None
        if isinstance(rev_raw, (int, float)) and float(rev_raw):
            if isinstance(sga_raw, (int, float)):
                opex_rate = _pct(float(sga_raw) / float(rev_raw) * 100.0)
            elif isinstance(sell_raw, (int, float)) and isinstance(admin_raw, (int, float)):
                opex_rate = _pct((float(sell_raw) + float(admin_raw)) / float(rev_raw) * 100.0)
        rd_rate = (
            _pct(float(rd_raw) / float(rev_raw) * 100.0)
            if (isinstance(rd_raw, (int, float)) and isinstance(rev_raw, (int, float)) and float(rev_raw))
            else None
        )
        int_rate = (
            _pct(float(int_raw) / float(rev_raw) * 100.0)
            if (isinstance(int_raw, (int, float)) and isinstance(rev_raw, (int, float)) and float(rev_raw))
            else None
        )
        ocf_raw = v.get("operating_cash_flow")
        ocf_core = v.get("ocf_to_core")
        ocf_par = v.get("ocf_to_parent")
        ocf_op = (
            round(float(ocf_raw) / float(op_raw), 2)
            if (isinstance(ocf_raw, (int, float)) and isinstance(op_raw, (int, float)) and float(op_raw) != 0.0)
            else None
        )
        return {
            "revenue_yi": _yi(rev_raw),
            "operating_cost_yi": _yi(v.get("operating_cost")),
            "gross_profit_yi": _yi(v.get("gross_profit")),
            "sga_yi": _yi(sga_raw),
            "sell_yi": _yi(sell_raw),
            "admin_yi": _yi(admin_raw),
            "rd_yi": _yi(rd_raw),
            "interest_exp_yi": _yi(int_raw),
            "operating_profit_yi": _yi(op_raw),
            "core_profit_yi": _yi(v.get("core_profit")),
            "parent_np_yi": _yi(v.get("parent_net_profit")),
            "ocf_yi": _yi(ocf_raw),
            "capex_yi": _yi(abs(float(cap_raw))) if isinstance(cap_raw, (int, float)) else None,
            "fcf_yi": _yi(v.get("free_cash_flow")),
            "capex_basis": v.get("capex_basis"),
            "fcf_basis": v.get("fcf_basis"),
            "gross_margin_pct": _pct(v.get("gross_margin")),
            "opex_rate_pct": opex_rate,
            "rd_rate_pct": rd_rate,
            "int_exp_rate_pct": int_rate,
            "operating_margin_pct": op_margin,
            "core_margin_pct": _pct(v.get("core_profit_margin")),
            "net_margin_pct": _pct(v.get("parent_net_margin")),
            "ocf_to_core": round(float(ocf_core), 2) if isinstance(ocf_core, (int, float)) else None,
            "ocf_to_op": ocf_op,
            "ocf_to_parent": round(float(ocf_par), 2) if isinstance(ocf_par, (int, float)) else None,
        }

    ann_raw = rw.get("annual_comparison") or {}
    ann_cols = []
    for col in ann_raw.get("columns") or []:
        if col.get("is_ttm"):
            continue
        cv = col.get("values") or {}
        packed = _pack_vals(cv)
        packed["period"] = col.get("period")
        ann_cols.append(packed)

    spliced_h2_raw = ttm_raw.get("spliced_prev_h2")
    spliced_h2 = (
        {k: (_yi(v) if isinstance(v, (int, float)) else None) for k, v in spliced_h2_raw.items()}
        if isinstance(spliced_h2_raw, dict)
        else None
    )

    _, close_val = _BIO.series(bundle, "close")[-1] if _BIO.series(bundle, "close") else (None, None)
    _, shares_val = _BIO.series(bundle, "total_shares")[-1] if _BIO.series(bundle, "total_shares") else (None, None)

    def _chg_pct(cur_v: Any, ref_v: Any) -> Optional[float]:
        if isinstance(cur_v, (int, float)) and isinstance(ref_v, (int, float)) and ref_v != 0:
            return round((float(cur_v) - float(ref_v)) / abs(float(ref_v)) * 100.0, 1)
        return None

    sq_yoy_vals = sq_raw.get("yoy_values") or {}
    sq_qoq_vals = sq_raw.get("qoq_values") or {}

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
            "yoy_values": _pack_vals(sq_yoy_vals),
            "qoq_values": _pack_vals(sq_qoq_vals),
            "yoy": {
                "revenue_pct": _pct(sq_yoy.get("revenue")),
                "gross_profit_pct": _pct(sq_yoy.get("gross_profit")),
                "operating_profit_pct": _pct(sq_yoy.get("operating_profit")) if sq_yoy.get("operating_profit") is not None else _chg_pct(sq_vals.get("operating_profit"), sq_yoy_vals.get("operating_profit")),
                "core_profit_pct": _pct(sq_yoy.get("core_profit")),
                "parent_np_pct": _pct(sq_yoy.get("parent_net_profit")),
                "ocf_pct": _pct(sq_yoy.get("operating_cash_flow")),
                "fcf_pct": _pct(sq_yoy.get("free_cash_flow")),
            },
            "qoq": {
                "revenue_pct": _pct(sq_qoq.get("revenue")),
                "gross_profit_pct": _pct(sq_qoq.get("gross_profit")),
                "operating_profit_pct": _pct(sq_qoq.get("operating_profit")) if sq_qoq.get("operating_profit") is not None else _chg_pct(sq_vals.get("operating_profit"), sq_qoq_vals.get("operating_profit")),
                "core_profit_pct": _pct(sq_qoq.get("core_profit")),
                "parent_np_pct": _pct(sq_qoq.get("parent_net_profit")),
                "ocf_pct": _pct(sq_qoq.get("operating_cash_flow")),
                "fcf_pct": _pct(sq_qoq.get("free_cash_flow")),
            },
            "margin_bridge": sq_raw.get("margin_bridge"),
            "na_reasons": sq_raw.get("na_reasons") or {},
        },
        "ttm": {
            **_pack_vals(ttm_vals),
            "overlap_quarters": ttm_raw.get("overlap_with_prev_fy_quarters"),
            "formula_desc": ttm_raw.get("formula_desc") or "",
            "spliced_prev_h2": spliced_h2,
            "cashflow_cutoff_period": ttm_raw.get("cashflow_cutoff_period"),
            "cashflow_cutoff_ocf_yi": _yi(ttm_raw.get("cashflow_cutoff_ocf")),
            "cashflow_cutoff_fcf_yi": _yi(ttm_raw.get("cashflow_cutoff_fcf")),
            "cashflow_cutoff_note": ttm_raw.get("cashflow_cutoff_note"),
            "margin_bridge": ttm_raw.get("margin_bridge"),
            "dso_days": _pct(ttm_turn.get("dso_days")),
            "dso_days_avg": _pct(ttm_turn.get("dso_days_avg")),
            "dio_days": _pct(ttm_turn.get("dio_days")),
            "dio_days_avg": _pct(ttm_turn.get("dio_days_avg")),
        },
        "annuals": ann_cols,
        "annual_comparison_meta": {
            "fy_prev_yoy": {
                k: _pct(v)
                for k, v in (ann_raw.get("fy_prev_yoy") or {}).items()
            },
            "ttm_vs_fy_prev": ann_raw.get("ttm_vs_fy_prev") or {},
            "overlap_warning": ann_raw.get("overlap_warning"),
        },
        "bs_5q": _build_bs_5q(bundle, eff_period, dossier=dossier),
        "quality_checks": calc_json.get("quality_checks") or {},
        "compounding_track": calc_json.get("compounding_track") or {},
        "identities": calc_json.get("identities") or [],
        "triggered_adapters": _detect_adapters(bundle),
    }

    summary_path = precalc_dir / "teardown_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    w1_digest = _extract_wave1_digest(wave1_inputs)
    brief_path = out_dir / "brief_teardown.md"
    brief_path.write_text(
        _build_brief_teardown(bundle, summary, calc_txt, dossier, w1_digest, focus, human_note=human_note),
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
        print(f"teardown compiled ok={res['ok']} -> {res['brief_path']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
