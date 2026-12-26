#!/usr/bin/env python3
"""Step 2 Double-Blind T0 Annual-Report Qualitative Gate 2 Funnel Engine.

Runs strictly on quantitative Gate-1 (V2.6.2) survivor episodes (~7% of universe):
  1. `extract-episodes`: extracts >400d buy episodes matching `evaluate_buffett_panel` 1-for-1.
  2. `fetch-t0-filings`: downloads/reuses strictly pre-T0 (`filing_as_of <= t0_date`) official L1
     annual filings into isolated `gate2_ir/` (`MINERU_SERVICE_ENABLED=0` fast PyMuPDF) and slices
     Business/MD&A/Risk excerpts into `gate2_sealed/raw_excerpts/`.
  3. `build-blind-capsules`: merges Stage-3B normalized 10Y tables + footnotes with de-identified
     T0 business fact sheets, runs fail-closed `assert_zero_capsule_leak`, shuffles all train+OOS
     episodes into `gate2_blind_capsules/CAP_xxx.{md,json}`, stores sealed key outside.
  4. `evaluate-gate2-funnel`: audits reviewer transcripts (`total_tool_calls == 0`, zero year/id
     leaks), joins blind verdicts, evaluates two-layer funnel across all pools, and renders
     STE/W1-clean comparison reports.

Zero hardcoded real stock tickers, company names, or 10-digit CIKs in executable code.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import random
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

os.environ.setdefault("MINERU_SERVICE_ENABLED", "0")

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


def _resolve_root_dirs() -> tuple[Path, Path, Path, Path]:
    env_root = os.environ.get("INVEST_SKILLS_ROOT", "").strip()
    candidates: list[Path] = []
    if env_root:
        er = Path(env_root).expanduser()
        candidates.extend([er, er / "skills"])
    candidates.extend([
        REPO_SKILLS,
        _resolve_repo_checkout_root(REPO_SKILLS) / "skills",
        Path.home() / "workspace" / "invest-skills" / "skills",
    ])
    for root in candidates:
        dp = root / "data-pipeline" / "scripts"
        val = root / "valuation" / "scripts"
        sh = root / "invest-shared" / "scripts"
        reh = root / "invest-rehearsal" / "scripts"
        if dp.is_dir() and val.is_dir():
            return reh, dp, val, sh
    return REPO_SKILLS / "invest-rehearsal" / "scripts", REPO_SKILLS / "data-pipeline" / "scripts", REPO_SKILLS / "valuation" / "scripts", REPO_SKILLS / "invest-shared" / "scripts"


REH_SCRIPTS, DP_SCRIPTS, VAL_SCRIPTS, SHARED_SCRIPTS = _resolve_root_dirs()
for _p in (str(REH_SCRIPTS), str(DP_SCRIPTS), str(VAL_SCRIPTS)):
    if _p not in sys.path:
        sys.path.append(_p)
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
elif sys.path[0] != str(SCRIPTS_DIR):
    sys.path.remove(str(SCRIPTS_DIR))
    sys.path.insert(0, str(SCRIPTS_DIR))

import blind_capsule as bc  # noqa: E402
import buffett_20r_loop as bl  # noqa: E402
import evaluate_stage3_gate2 as es3  # noqa: E402

el = bl.el

FACT_FIELDS: tuple[tuple[str, str], ...] = (
    ("product_and_revenue_model", "产品与收入模式"),
    ("customer_and_channel_structure", "客户与渠道结构"),
    ("competition_and_substitution_exposure", "竞争格局与替代风险"),
    ("pricing_power_and_recurrence", "定价权与复购属性"),
    ("growth_driver_and_capital_allocation", "增长驱动与资本配置"),
    ("top3_disclosed_operating_risks", "年报前三大经营风险"),
)

_GEO_CURRENCY_TOKENS: tuple[str, ...] = (
    "美元", "港元", "港币", "人民币", "USD", "HKD", "CNY", "RMB",
    "美国", "中国", "香港", "澳门", "港澳", "陆客", "内地访客", "自由行",
    "上海", "深圳", "北京", "贵州", "仁怀", "四川", "泸州", "宜宾",
    "珠海", "佛山", "漯河", "晋江", "杭州", "硅谷", "加州",
)
_CN_YEAR_RE = re.compile(
    r"(?:二[零〇][零一二][零一二三四五六七八九〇]|(?:199|20[0-2])\d\s*年)"
)
_ASCII_YEAR_RE = re.compile(r"(?<!\.)\b(?:199\d|20[0-2]\d)\b(?!\.\d)")


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def assert_zero_capsule_leak(
    text: str,
    *,
    forbidden_tokens: Sequence[str] = (),
) -> None:
    """Fail closed on calendar years, Chinese years, geo/currency giveaways, tickers, names, or brands."""
    m_yr = _ASCII_YEAR_RE.search(text)
    if m_yr:
        raise ValueError(f"Calendar year leaked in blind capsule: {m_yr.group(0)!r}")
    m_cn_yr = _CN_YEAR_RE.search(text)
    if m_cn_yr:
        raise ValueError(f"Chinese year leaked in blind capsule: {m_cn_yr.group(0)!r}")
    low = text.lower()
    for tok in _GEO_CURRENCY_TOKENS:
        if len(tok) <= 3 and tok.isascii():
            if re.search(r"\b" + re.escape(tok) + r"\b", text):
                raise ValueError(f"Geo/currency token leaked in blind capsule: {tok!r}")
        elif tok.lower() in low:
            raise ValueError(f"Geo/currency token leaked in blind capsule: {tok!r}")
    for tok in forbidden_tokens:
        t = str(tok or "").strip()
        if len(t) < 2:
            continue
        if len(t) <= 3 and t.isascii():
            if re.search(r"\b" + re.escape(t) + r"\b", text):
                raise ValueError(f"Forbidden identity token leaked in blind capsule: {t!r}")
        elif t.lower() in low:
            raise ValueError(f"Forbidden identity token leaked in blind capsule: {t!r}")


def _collect_forbidden_tokens(
    reg: Mapping[str, Any],
    symbols: Sequence[str],
    extra_tokens_path: Optional[Path] = None,
) -> list[str]:
    toks: set[str] = set()
    sym_set = set(symbols)
    for sym in sym_set:
        s = str(sym or "").strip()
        if len(s) >= 4:
            toks.add(s)
        if len(s) > 4 and s[:2].lower() in ("us", "sh", "sz", "hk"):
            bare = s[2:]
            if len(bare) >= 2:
                toks.add(bare)
    for row in reg.get("stocks") or []:
        if str(row.get("symbol") or "") not in sym_set:
            continue
        comp = str(row.get("company") or "").strip()
        if len(comp) >= 2:
            toks.add(comp)
            # Also split out core company stem (remove spaces / Inc / Corp / Group / Ltd / Holdings)
            cleaned = re.sub(r"\b(?:Inc\.?|Corp\.?|Corporation|Group|Ltd\.?|Limited|Holdings?|Company|Co\.?|Auto)\b", "", comp, flags=re.I)
            cleaned = re.sub(r"[,.\s]+", " ", cleaned).strip()
            if len(cleaned) >= 3:
                toks.add(cleaned)
            compact = cleaned.replace(" ", "")
            if len(compact) >= 2:
                toks.add(compact)
    if extra_tokens_path and extra_tokens_path.is_file():
        raw_extra = json.loads(extra_tokens_path.read_text(encoding="utf-8"))
        if isinstance(raw_extra, list):
            for t in raw_extra:
                if str(t or "").strip():
                    toks.add(str(t).strip())
        elif isinstance(raw_extra, dict):
            for v in raw_extra.values():
                if isinstance(v, list):
                    for t in v:
                        if str(t or "").strip():
                            toks.add(str(t).strip())
    return sorted(toks)


def _expansion_splits(all_splits: set[str]) -> set[str]:
    return {
        s for s in all_splits
        if s.startswith("probe_oos_") and s.split("_")[-1].isdigit() and int(s.split("_")[-1]) >= 4
    }


def _load_registry_from_args(loop_dir: Path, registry_path: str = "") -> dict[str, Any]:
    if registry_path:
        return json.loads(Path(registry_path).expanduser().resolve().read_text(encoding="utf-8"))
    return el._load_registry(loop_dir)


def extract_survivor_episodes(
    panel: Any,
    v2_mod: Any,
    reg: Mapping[str, Any],
    *,
    allow_splits: Optional[set[str]] = None,
    mode: str = "combs_15x",
    ep_offset: int = 0,
) -> list[dict[str, Any]]:
    """Extract >400d independent matured buy episodes matching `evaluate_buffett_panel` 1-for-1."""
    if allow_splits is None:
        allow_splits = {str(s["split"]) for s in reg.get("stocks") or []}
    meta = {str(s["symbol"]): s for s in reg.get("stocks") or []}
    ev = bl.evaluate_buffett_panel(panel, v2_mod, allow_splits, mode=mode, include_samples=True)
    sym_to_idx = {str(panel.symbols[i]): i for i in range(panel.n_stocks)}

    by_sym: dict[str, list[dict[str, Any]]] = {}
    for row in ev["checkpoint_samples"]:
        if row["buy_ok"]:
            by_sym.setdefault(str(row["symbol"]), []).append(row)

    episodes: list[dict[str, Any]] = []
    ep_num = 0
    for sym in sorted(by_sym):
        s_idx = sym_to_idx[sym]
        cps = panel.checkpoints[s_idx]
        filed_to_idx: dict[str, int] = {}
        for c_i, cp in enumerate(cps):
            fd = str(cp.get("filed_date") or "")
            if fd and fd not in filed_to_idx:
                filed_to_idx[fd] = c_i
        m = meta.get(sym, {})
        prev_ord: Optional[int] = None
        cur_ep: Optional[dict[str, Any]] = None
        for b in by_sym[sym]:
            fd = str(b["filed"])
            d_ord = dt.date.fromisoformat(fd[:10]).toordinal()
            cp_idx = filed_to_idx[fd]
            if prev_ord is None or (d_ord - prev_ord) > 400:
                ep_num += 1
                cp0 = cps[cp_idx]
                fys = cp0.get("fy_history") or []
                last_fy = int(fys[-1]["fy"]) if fys and fys[-1].get("fy") is not None else int(fd[:4]) - 1
                last_pe = str(fys[-1].get("period_end") or "") if fys else f"{last_fy}-12-31"
                cur_ep = {
                    "ep_key": f"EP_{ep_num + int(ep_offset):02d}",
                    "symbol": sym,
                    "company": str(m.get("company") or sym),
                    "market": str(panel.markets[s_idx]).lower(),
                    "split": str(panel.splits[s_idx]),
                    "stock_idx": s_idx,
                    "entry_cp_idx": cp_idx,
                    "t0_date": fd,
                    "end_t0_date": fd,
                    "episode_cp_indices": [cp_idx],
                    "episode_filed_dates": [fd],
                    "fy_y0": last_fy,
                    "period_end_y0": last_pe,
                }
                episodes.append(cur_ep)
            else:
                assert cur_ep is not None
                cur_ep["end_t0_date"] = fd
                cur_ep["episode_cp_indices"].append(cp_idx)
                cur_ep["episode_filed_dates"].append(fd)
            prev_ord = d_ord
    return episodes


def cmd_extract_episodes(args: argparse.Namespace) -> dict[str, Any]:
    loop_dir = Path(args.loop_dir).expanduser().resolve()
    reg = _load_registry_from_args(loop_dir, str(getattr(args, "registry_path", "") or ""))
    panel_p = (
        Path(args.panel_path).expanduser().resolve()
        if getattr(args, "panel_path", "")
        else (loop_dir / "panel_master.npz")
    )
    panel = bl.pb.load_panel_npz(panel_p)
    v2_path = Path(args.v2_path or (loop_dir / "champion_ratchet_v2_combs15x.py")).resolve()
    v2_mod = el._load_v2_module(v2_path)
    all_splits = {str(s["split"]) for s in reg.get("stocks") or []}
    only_raw = str(getattr(args, "only_splits", "") or "").strip()
    if only_raw == "oos_expansion":
        allow_splits = _expansion_splits(all_splits)
    elif only_raw:
        allow_splits = {x.strip() for x in only_raw.split(",") if x.strip()} & all_splits
    else:
        allow_splits = all_splits
    ep_offset = int(getattr(args, "ep_offset", 0) or 0)
    episodes = extract_survivor_episodes(
        panel, v2_mod, reg, allow_splits=allow_splits, mode="combs_15x", ep_offset=ep_offset
    )
    out_p = (
        Path(args.out_index).expanduser().resolve()
        if getattr(args, "out_index", "")
        else (loop_dir / "gate2_sealed" / "episodes_index_sealed.json")
    )
    out_p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": _now_iso(),
        "v2_path": str(v2_path),
        "v2_sha256": el._sha256_file(v2_path),
        "panel_path": str(panel_p),
        "panel_file_sha256": el._sha256_file(panel_p),
        "only_splits": sorted(allow_splits),
        "ep_offset": ep_offset,
        "episode_count": len(episodes),
        "company_count": len({e["symbol"] for e in episodes}),
        "total_buy_cps": sum(len(e["episode_cp_indices"]) for e in episodes),
        "episodes": episodes,
    }
    out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "out_path": str(out_p),
        "episode_count": payload["episode_count"],
        "company_count": payload["company_count"],
        "total_buy_cps": payload["total_buy_cps"],
    }


def _html_to_plain(raw_html: str) -> str:
    txt = re.sub(r"(?is)<(script|style|noscript|ix:header|ix:hidden|ix:resources)[^>]*>.*?</\1>", " ", raw_html or "")
    txt = re.sub(r"(?i)<br\s*/?>", "\n", txt)
    txt = re.sub(r"(?i)</(?:p|div|li|h[1-6]|tr|section|article|table)>", "\n", txt)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in txt.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _pdf_to_text_fast(pdf_path: Path) -> str:
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    parts: list[str] = []
    try:
        for page in doc:
            parts.append(page.get_text("text"))
    finally:
        doc.close()
    return "\n".join(parts)


def _find_body_heading(text: str, patterns: Sequence[str], *, min_offset: int = 800) -> int:
    """Find a section heading in the body text (preferring occurrences past the table of contents)."""
    best_idx = -1
    for pat in patterns:
        matches = [m.start() for m in re.finditer(pat, text, flags=re.IGNORECASE)]
        body_hits = [pos for pos in matches if pos >= min_offset]
        if body_hits:
            # For US 10-K, the second hit is almost always the body past the TOC; pick first past min_offset
            cand = body_hits[0]
            if best_idx < 0 or cand < best_idx:
                best_idx = cand
        elif matches and best_idx < 0:
            best_idx = matches[0]
    return best_idx


def slice_t0_business_and_risk_excerpt(
    text: str,
    *,
    market: str,
    filing_as_of: str,
    t0_date: str,
    max_chars: int = 18000,
) -> str:
    """Fail-closed PIT check + deterministic extraction of Business/MD&A and Risk sections."""
    if not filing_as_of or filing_as_of > t0_date:
        raise ValueError(f"PIT violation: filing_as_of={filing_as_of!r} > t0_date={t0_date!r}")
    norm = re.sub(r"\n{3,}", "\n\n", (text or "").replace("\r\n", "\n")).strip()
    if len(norm) <= max_chars:
        return norm

    chunks: list[str] = []
    if market == "us":
        i_b = _find_body_heading(norm, (r"ITEM\s+1\\?\.\s*(?:\|\s*)?BUSINESS", r"PART\s+I\s*(?:\n|\s|\|)+\s*ITEM\s+1\b"), min_offset=3500)
        i_r = _find_body_heading(norm, (r"ITEM\s+1A\\?\.\s*(?:\|\s*)?RISK\s+FACTORS",), min_offset=5000)
        i_m = _find_body_heading(norm, (r"ITEM\s+7\\?\.\s*(?:\|\s*)?MANAGEMENT['’]?S\s+DISCUSSION",), min_offset=9000)
        if i_b >= 0:
            chunks.append("[SECTION: BUSINESS]\n" + norm[i_b : i_b + 8500])
        if i_r >= 0:
            chunks.append("[SECTION: RISK FACTORS]\n" + norm[i_r : i_r + 6500])
        if i_m >= 0:
            chunks.append("[SECTION: MD&A OVERVIEW]\n" + norm[i_m : i_m + 3000])
    elif market == "cn":
        i_b = _find_body_heading(norm, (r"公司业务概要", r"主营业务分析", r"经营情况讨论与分析", r"管理层讨论与分析"), min_offset=2000)
        i_r = _find_body_heading(norm, (r"核心竞争力", r"可能面对的风险", r"风险因素", r"未来发展的展望"), min_offset=3000)
        if i_b >= 0:
            chunks.append("[SECTION: BUSINESS & MD&A]\n" + norm[i_b : i_b + 11000])
        if i_r >= 0:
            chunks.append("[SECTION: COMPETITION & RISKS]\n" + norm[i_r : i_r + 6500])
    else:
        i_b = _find_body_heading(norm, (r"主席報告", r"主席报告", r"業務回顧", r"业务回顾", r"管理層討論及分析", r"管理层讨论及分析", r"Management Discussion", r"Business Review"), min_offset=1500)
        i_r = _find_body_heading(norm, (r"主要風險", r"主要风险", r"前景", r"展望", r"Outlook", r"Principal Risks", r"Risk Factors"), min_offset=2500)
        if i_b >= 0:
            chunks.append("[SECTION: BUSINESS & MD&A]\n" + norm[i_b : i_b + 11500])
        if i_r >= 0:
            chunks.append("[SECTION: OUTLOOK & RISKS]\n" + norm[i_r : i_r + 6000])

    if not chunks:
        return norm[:max_chars]
    joined = "\n\n".join(chunks)
    return joined[:max_chars]


def _check_local_prod_filing(sym: str, fy_y0: int, market: str, gate2_ir: Path) -> Optional[tuple[Path, str, str]]:
    """Read-only lookup in local ir-materials / rehearsal_ir for unambiguous fy_y0 annual report."""
    env_ir = os.environ.get("IR_MATERIALS", "").strip()
    search_roots_list: list[Path] = []
    if env_ir:
        search_roots_list.append(Path(env_ir).expanduser())
    data_root = gate2_ir.parent.parent
    search_roots_list.extend([
        data_root.parent / "ir-materials",
        data_root / "rehearsal_ir",
        Path.home() / "invest_data" / "ir-materials",
        Path.home() / "invest_data" / "rehearsal" / "rehearsal_ir",
    ])
    search_roots = tuple(search_roots_list)
    ys = str(fy_y0)
    for root in search_roots:
        d = root / sym
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if not f.is_file() or f.name.startswith("."):
                continue
            low = f.name.lower()
            if ys in low and any(tag in low for tag in ("_an.", "_ar.", "10-k")):
                if f.suffix.lower() in (".txt", ".md") and f.stat().st_size > 20000:
                    dst = gate2_ir / sym / f.name
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if not dst.exists():
                        shutil.copy2(f, dst)
                    return dst, f"{fy_y0 + 1}-04-30", f"local_cache:{f.name}"
                if f.suffix.lower() == ".pdf" and f.stat().st_size > 50000:
                    out_txt = gate2_ir / sym / f"{f.stem}.txt"
                    out_txt.parent.mkdir(parents=True, exist_ok=True)
                    if not out_txt.is_file():
                        out_txt.write_text(_pdf_to_text_fast(f), encoding="utf-8")
                    if out_txt.stat().st_size > 10000:
                        return out_txt, f"{fy_y0 + 1}-04-30", f"local_pdf:{f.name}"
    return None


def _fetch_us_t0(ep: Mapping[str, Any], loop_dir: Path, gate2_ir: Path, cfg: Any, sec_prov: Any) -> tuple[str, str, str]:
    from core.http_client import http_get_bytes
    from core.symbols import bare_code

    sym = str(ep["symbol"])
    t0 = str(ep["t0_date"])
    bare = bare_code(sym)
    cik = ""
    for xp in (
        loop_dir / "raw_cache" / "xbrl_cache" / f"{sym}_companyfacts.json",
        loop_dir.parent / "exclusion_loop" / "raw_cache" / "xbrl_cache" / f"{sym}_companyfacts.json",
        Path.home() / "invest_data" / "rehearsal" / "exclusion_loop" / "raw_cache" / "xbrl_cache" / f"{sym}_companyfacts.json",
    ):
        if xp.is_file():
            try:
                pay = json.loads(xp.read_text(encoding="utf-8"))
                if pay.get("cik") is not None:
                    cik = str(pay["cik"]).zfill(10)
                    break
            except Exception:
                pass
    if not cik:
        cik = sec_prov._lookup_cik(bare) or ""
    if not cik:
        raise RuntimeError(f"SEC CIK missing for {sym}")

    rows = sec_prov._listing(cik, ("10-K", "20-F", "40-F"))
    pre_rows = [r for r in rows if r[0] and r[0] <= t0]
    if not pre_rows:
        raise RuntimeError(f"No SEC 10-K/20-F/40-F filed <= {t0} for {sym} (CIK={cik})")
    fdate, acc, doc, rdate, matched_form = pre_rows[0]
    acc_nodash = acc.replace("-", "")
    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc_nodash}/{doc}"
    comp_dir = gate2_ir / sym
    comp_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{sym}_{fdate}_{matched_form.replace('/', '_')}"
    raw_p = comp_dir / f"{stem}.html"
    txt_p = comp_dir / f"{stem}.txt"
    if not (txt_p.is_file() and txt_p.stat().st_size > 15000):
        raw_bytes = http_get_bytes(
            url,
            headers=sec_prov._headers(),
            timeout=180.0,
            use_proxy=bool(cfg.proxy),
            proxy=cfg.proxy,
        )
        raw_p.write_bytes(raw_bytes)
        try:
            sec_prov.store.html_to_txt(raw_p, txt_p)
        except Exception:
            txt_p.write_text(_html_to_plain(raw_bytes.decode("utf-8", errors="ignore")), encoding="utf-8")
        if not txt_p.is_file() or txt_p.stat().st_size < 10000:
            txt_p.write_text(_html_to_plain(raw_bytes.decode("utf-8", errors="ignore")), encoding="utf-8")
    return txt_p.read_text(encoding="utf-8", errors="ignore"), fdate, f"SEC {matched_form} (rdate={rdate}, filed={fdate})"


def _fetch_cn_t0(ep: Mapping[str, Any], gate2_ir: Path, cn_prov: Any) -> tuple[str, str, str]:
    from core.http_client import http_get_bytes, http_post_form
    from core.symbols import bare_code
    from providers.cninfo import DEFAULT_EXCLUDE, _CNINFO_HEADERS, _clean_title

    sym = str(ep["symbol"])
    t0 = str(ep["t0_date"])
    code6 = bare_code(sym)
    org_id = cn_prov._get_org_id(code6)
    col = "sse" if sym.startswith("sh") else "szse"
    stock_param = f"{code6},{org_id}" if org_id else code6
    se_from = f"{int(t0[:4]) - 2}-01-01"
    for cat, kws in (("category_ndbg_szsh", ("年度报告", "年报")), ("category_bndbg_szsh", ("半年度报告", "中期报告"))):
        payload = {
            "pageNum": 1, "pageSize": 30, "column": col, "tabName": "fulltext", "plate": "",
            "stock": stock_param, "searchkey": "", "secid": "", "category": cat, "trade": "",
            "seDate": f"{se_from}~{t0}", "sortName": "", "sortType": "", "isHLtitle": "false",
        }
        raw = http_post_form("https://www.cninfo.com.cn/new/hisAnnouncement/query", payload, headers=_CNINFO_HEADERS, timeout=30.0, use_proxy=False)
        parsed = json.loads(raw)
        items = parsed.get("announcements") or []
        matched: list[tuple[str, str, str]] = []
        for it in items:
            title = _clean_title(it.get("announcementTitle"))
            adj = str(it.get("adjunctUrl") or "").lstrip("/")
            ts_ms = it.get("announcementTime")
            if not title or not adj or not isinstance(ts_ms, (int, float)):
                continue
            if any(ex in title for ex in DEFAULT_EXCLUDE):
                continue
            if not any(k in title for k in kws):
                continue
            adate = dt.date.fromtimestamp(ts_ms / 1000.0).isoformat()
            if adate <= t0:
                matched.append((adate, title, adj))
        matched.sort(key=lambda x: x[0], reverse=True)
        for adate, title, adj in matched:
            comp_dir = gate2_ir / sym
            comp_dir.mkdir(parents=True, exist_ok=True)
            pdf_p = comp_dir / f"{sym}_{adate}_{cat}.pdf"
            txt_p = pdf_p.with_suffix(".txt")
            if not (txt_p.is_file() and txt_p.stat().st_size > 10000):
                url = f"https://static.cninfo.com.cn/{adj}"
                b = http_get_bytes(url, headers=_CNINFO_HEADERS, timeout=120.0, use_proxy=False)
                if not b.startswith(b"%PDF"):
                    continue
                pdf_p.write_bytes(b)
                txt = _pdf_to_text_fast(pdf_p)
                if len(re.findall(r"[\u4e00-\u9fff]", txt)) < 1500:
                    continue
                txt_p.write_text(txt, encoding="utf-8")
            return txt_p.read_text(encoding="utf-8", errors="ignore"), adate, f"CNINFO {title} (filed={adate})"
    raise RuntimeError(f"No readable CNINFO annual/semiannual PDF <= {t0} for {sym}")


def _fetch_hk_t0(ep: Mapping[str, Any], gate2_ir: Path, hk_prov: Any) -> tuple[str, str, str]:
    from core.http_client import http_get_bytes
    from core.symbols import bare_code
    from providers.hkex import EXCLUDE_MARKERS, _HKEX_HEADERS

    sym = str(ep["symbol"])
    t0 = str(ep["t0_date"])
    bare = bare_code(sym)
    stock_id = hk_prov._get_stock_id(bare)
    if not stock_id:
        raise RuntimeError(f"HKEX stockId missing for {sym}")
    d_from = f"{int(t0[:4]) - 2}0101"
    d_to = t0.replace("-", "")
    docs = hk_prov._search(stock_id, d_from, d_to)

    extra_hk_excl = ("海外監管公告", "海外监管公告", "通知信函", "申請表格", "申请表格", "發佈通知", "发布通知", "演示材料", "Presentation", "Notification Letter", "Proxy", "通函", "Circular", "附屬", "附属")
    ar_cands: list[tuple[str, int, str, str]] = []
    res_cands: list[tuple[str, int, str, str]] = []
    for doc in docs:
        title = str(doc.get("title") or "")
        link = str(doc.get("link") or "")
        d_raw = str(doc.get("date") or "")
        if not title or not link:
            continue
        if any(ex in title for ex in EXCLUDE_MARKERS) or any(ex in title for ex in extra_hk_excl):
            continue
        adate = hk_prov._iso_date_from_hkex(d_raw)
        if not adate or adate > t0:
            continue
        zh_rank = 1 if (link.lower().endswith("_c.pdf") or re.search(r"[\u4e00-\u9fff]", title)) else 0
        if any(k in title for k in ("年報", "年报", "年度報告", "年度报告", "Annual Report")):
            ar_cands.append((adate, zh_rank, title, link))
        elif any(k in title for k in ("全年業績", "全年业绩", "Annual Results", "末期業績")):
            res_cands.append((adate, zh_rank, title, link))

    ar_cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
    res_cands.sort(key=lambda x: (x[0], x[1]), reverse=True)

    def _is_real_hk_report(txt: str) -> bool:
        head = (txt or "")[:1500]
        if len(txt) < 12000:
            return False
        if ("NOTIFICATION LETTER" in head.upper() or "通 知 信 函" in head or "通知信函" in head) and len(txt) < 25000:
            return False
        return True

    def _download_first_real(cands: list[tuple[str, int, str, str]], tag: str) -> Optional[tuple[str, str, str]]:
        comp_dir = gate2_ir / sym
        comp_dir.mkdir(parents=True, exist_ok=True)
        for adate, _zr, title, link in cands:
            safe_h = str(abs(hash(link)) % 100000)
            pdf_p = comp_dir / f"{sym}_{adate}_{tag}_{safe_h}.pdf"
            txt_p = pdf_p.with_suffix(".txt")
            if not (txt_p.is_file() and txt_p.stat().st_size > 10000):
                url = link if link.startswith("http") else f"https://www1.hkexnews.hk{link}"
                b = http_get_bytes(url, headers=_HKEX_HEADERS, timeout=180.0, **hk_prov._proxy_kwargs())
                if not b.startswith(b"%PDF"):
                    continue
                pdf_p.write_bytes(b)
                txt = _pdf_to_text_fast(pdf_p)
                if not _is_real_hk_report(txt):
                    continue
                txt_p.write_text(txt, encoding="utf-8")
            txt_val = txt_p.read_text(encoding="utf-8", errors="ignore")
            if _is_real_hk_report(txt_val):
                return adate, title, txt_val
        return None

    texts: list[str] = []
    titles: list[str] = []
    max_date = ""
    ar_hit = _download_first_real(ar_cands, "ar")
    res_hit = _download_first_real(res_cands, "res") if (res_cands and (not ar_hit or res_cands[0][0] > ar_hit[0])) else None
    for hit in (res_hit, ar_hit):
        if hit is not None:
            adate, title, txt_val = hit
            texts.append(f"=== {title} (filed={adate}) ===\n" + txt_val)
            titles.append(f"{title} ({adate})")
            if adate > max_date:
                max_date = adate
    if not texts:
        raise RuntimeError(f"Failed to extract readable HKEX PDF <= {t0} for {sym}")
    return "\n\n".join(texts), max_date, " + ".join(titles)


def cmd_fetch_t0_filings(args: argparse.Namespace) -> dict[str, Any]:
    from core.config import load_config
    from providers.cninfo import CninfoProvider
    from providers.hkex import HkexProvider
    from providers.sec_edgar import SecEdgarProvider
    from storage.ir_materials import IrMaterialsStore

    loop_dir = Path(args.loop_dir).expanduser().resolve()
    idx_p = (
        Path(args.index_json).expanduser().resolve()
        if getattr(args, "index_json", "")
        else (loop_dir / "gate2_sealed" / "episodes_index_sealed.json")
    )
    idx_obj = json.loads(idx_p.read_text(encoding="utf-8"))
    episodes: list[dict[str, Any]] = idx_obj["episodes"]
    gate2_ir = loop_dir / "gate2_ir"
    exc_dir = (
        Path(args.excerpts_dir).expanduser().resolve()
        if getattr(args, "excerpts_dir", "")
        else (loop_dir / "gate2_sealed" / "raw_excerpts")
    )
    gate2_ir.mkdir(parents=True, exist_ok=True)
    exc_dir.mkdir(parents=True, exist_ok=True)

    cfg = load_config()
    store = IrMaterialsStore(gate2_ir)
    sec_prov = SecEdgarProvider(config=cfg, store=store)
    cn_prov = CninfoProvider(config=cfg, store=store)
    hk_prov = HkexProvider(config=cfg, store=store)

    results: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    only_keys = {k.strip() for k in str(getattr(args, "only", "") or "").split(",") if k.strip()}

    for ep in episodes:
        ep_key = str(ep["ep_key"])
        if only_keys and ep_key not in only_keys:
            continue
        out_p = exc_dir / f"{ep_key}.json"
        if out_p.is_file() and not getattr(args, "force", False):
            cached = json.loads(out_p.read_text(encoding="utf-8"))
            if cached.get("filing_as_of", "9999") <= ep["t0_date"] and int(cached.get("excerpt_chars", 0)) >= 2000:
                results.append({"ep_key": ep_key, "symbol": ep["symbol"], "status": "cached", "filing_as_of": cached["filing_as_of"], "excerpt_chars": cached["excerpt_chars"]})
                continue
        sym = str(ep["symbol"])
        mkt = str(ep["market"])
        t0 = str(ep["t0_date"])
        fy_y0 = int(ep["fy_y0"])
        try:
            loc_hit = _check_local_prod_filing(sym, fy_y0, mkt, gate2_ir)
            if loc_hit is not None and loc_hit[1] <= t0:
                txt_p, fdate, ftitle = loc_hit
                full_text = txt_p.read_text(encoding="utf-8", errors="ignore")
            elif mkt == "us":
                full_text, fdate, ftitle = _fetch_us_t0(ep, loop_dir, gate2_ir, cfg, sec_prov)
            elif mkt == "cn":
                full_text, fdate, ftitle = _fetch_cn_t0(ep, gate2_ir, cn_prov)
            else:
                full_text, fdate, ftitle = _fetch_hk_t0(ep, gate2_ir, hk_prov)
            excerpt = slice_t0_business_and_risk_excerpt(full_text, market=mkt, filing_as_of=fdate, t0_date=t0)
            if len(excerpt) < 1500:
                raise RuntimeError(f"Excerpt too short ({len(excerpt)} chars)")
            # Write ONLY ep_key, t0_date, filing metadata, and excerpt_text (zero split or 5Y outcome!)
            rec = {
                "ep_key": ep_key,
                "t0_date": t0,
                "filing_as_of": fdate,
                "filing_title": ftitle,
                "excerpt_chars": len(excerpt),
                "excerpt_text": excerpt,
            }
            out_p.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            row = {"ep_key": ep_key, "symbol": sym, "market": mkt, "status": "ok", "filing_as_of": fdate, "excerpt_chars": len(excerpt), "filing_title": ftitle[:90]}
            results.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
        except Exception as exc:
            err = {"ep_key": ep_key, "symbol": sym, "market": mkt, "t0_date": t0, "error": str(exc)[:260]}
            failures.append(err)
            print(json.dumps(err, ensure_ascii=False), flush=True)

    return {"ok_count": len(results), "fail_count": len(failures), "results": results, "failures": failures}


def _render_capsule_with_facts(base_md: str, fact_sheet: Mapping[str, Any]) -> str:
    lines = [
        base_md.rstrip(),
        "",
        "## 脱敏业务与风险事实（仅摘自 T0 之前官方年报/业绩公告）",
        "",
    ]
    for fk, lbl in FACT_FIELDS:
        val = str(fact_sheet.get(fk) or "").strip()
        if not val:
            raise ValueError(f"Missing de-identified fact field {fk!r}")
        lines.append(f"- **{lbl}**：{val}")
    lines.append("")
    return "\n".join(lines)


def cmd_build_blind_capsules(args: argparse.Namespace) -> dict[str, Any]:
    loop_dir = Path(args.loop_dir).expanduser().resolve()
    reg = _load_registry_from_args(loop_dir, str(getattr(args, "registry_path", "") or ""))
    panel_p = (
        Path(args.panel_path).expanduser().resolve()
        if getattr(args, "panel_path", "")
        else (loop_dir / "panel_master.npz")
    )
    panel = bl.pb.load_panel_npz(panel_p)
    sym_to_idx = {str(panel.symbols[i]): i for i in range(panel.n_stocks)}
    v2_path = Path(args.v2_path or (loop_dir / "champion_ratchet_v2_combs15x.py")).resolve()
    v2_mod = el._load_v2_module(v2_path)
    idx_p = (
        Path(args.index_json).expanduser().resolve()
        if getattr(args, "index_json", "")
        else (loop_dir / "gate2_sealed" / "episodes_index_sealed.json")
    )
    idx_obj = json.loads(idx_p.read_text(encoding="utf-8"))
    episodes: list[dict[str, Any]] = list(idx_obj["episodes"])
    facts_path = Path(args.facts_json or (loop_dir / "gate2_sealed" / "deidentified_facts.json")).resolve()
    facts_map: dict[str, dict[str, Any]] = json.loads(facts_path.read_text(encoding="utf-8"))

    missing_keys = [ep["ep_key"] for ep in episodes if ep["ep_key"] not in facts_map]
    if missing_keys:
        raise ValueError(f"Missing de-identified facts for episodes: {missing_keys}")

    extra_tok_p = (
        Path(args.extra_tokens_json).expanduser().resolve()
        if getattr(args, "extra_tokens_json", "")
        else (loop_dir / "gate2_sealed" / "extra_forbidden_tokens.json")
    )
    forbidden = _collect_forbidden_tokens(reg, [ep["symbol"] for ep in episodes], extra_tok_p)

    # Shuffle ALL episodes together before assigning CAP_(offset+1)..CAP_(offset+N)
    rng = random.Random(int(args.shuffle_seed))
    shuffled = list(episodes)
    rng.shuffle(shuffled)
    cap_offset = int(getattr(args, "capsule_offset", 0) or 0)

    cap_dir = (
        Path(args.capsules_dir).expanduser().resolve()
        if getattr(args, "capsules_dir", "")
        else (loop_dir / "gate2_blind_capsules")
    )
    cap_dir.mkdir(parents=True, exist_ok=True)
    for old_f in cap_dir.glob("CAP_*"):
        old_f.unlink()

    manifest_rows: list[dict[str, Any]] = []
    key_rows: list[dict[str, Any]] = []
    leaks: list[dict[str, str]] = []
    rendered_pairs: list[tuple[str, dict[str, Any], str, dict[str, Any]]] = []

    for idx, ep in enumerate(shuffled, 1):
        cid = f"CAP_{idx + cap_offset:03d}"
        s_idx = sym_to_idx.get(str(ep["symbol"]), int(ep["stock_idx"]))
        cp_idx = int(ep["entry_cp_idx"])
        cp = panel.checkpoints[s_idx][cp_idx]
        rf0 = float(cp.get("rf_10y") or 0.03)
        ev = v2_mod.evaluate_v2_checkpoint(cp, rf_10y=rf0, mode="combs_15x")
        cap = bc.build_t0_blind_capsule(cp, capsule_id=cid, market_label="EQUITY", evaluation=ev)
        cap["deidentified_business_facts"] = {fk: str(facts_map[ep["ep_key"]][fk]).strip() for fk, _ in FACT_FIELDS}
        base_md = bc.render_blind_capsule_md(cap)
        full_md = _render_capsule_with_facts(base_md, cap["deidentified_business_facts"])
        try:
            assert_zero_capsule_leak(full_md, forbidden_tokens=forbidden)
        except ValueError as exc:
            leaks.append({"capsule_id": cid, "ep_key": ep["ep_key"], "error": str(exc)})
        rendered_pairs.append((cid, cap, full_md, ep))

    if leaks:
        raise ValueError(f"Blind capsule leak check failed ({len(leaks)} leaks): {leaks[:8]}")

    for cid, cap, full_md, ep in rendered_pairs:
        (cap_dir / f"{cid}.json").write_text(json.dumps(cap, ensure_ascii=False, indent=2), encoding="utf-8")
        (cap_dir / f"{cid}.md").write_text(full_md, encoding="utf-8")
        manifest_rows.append({"capsule_id": cid, "md_file": f"{cid}.md", "json_file": f"{cid}.json"})
        key_rows.append({
            "capsule_id": cid,
            "ep_key": ep["ep_key"],
            "symbol": ep["symbol"],
            "company": ep["company"],
            "market": ep["market"],
            "split": ep["split"],
            "t0_date": ep["t0_date"],
            "end_t0_date": ep["end_t0_date"],
            "episode_filed_dates": ep["episode_filed_dates"],
        })

    (cap_dir / "capsules_manifest.json").write_text(
        json.dumps({"count": len(manifest_rows), "shuffle_seed": int(args.shuffle_seed), "capsule_offset": cap_offset, "capsules": manifest_rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    key_out = (
        Path(args.out_sealed_key).expanduser().resolve()
        if getattr(args, "out_sealed_key", "")
        else (loop_dir / "gate2_sealed" / "gate2_sealed_key.json")
    )
    key_out.parent.mkdir(parents=True, exist_ok=True)
    key_out.write_text(
        json.dumps({"count": len(key_rows), "shuffle_seed": int(args.shuffle_seed), "capsule_offset": cap_offset, "keys": key_rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "count": len(manifest_rows),
        "cap_dir": str(cap_dir),
        "sealed_key": str(key_out),
        "zero_leak_verified": True,
        "forbidden_token_count": len(forbidden),
    }


def build_splitfixed_panel_from_registry(
    *,
    loop_dir: Path,
    reg: Mapping[str, Any],
    out_panel_p: Path,
    out_audit_p: Path,
    end_date: str = "2025-12-31",
) -> dict[str, Any]:
    """Build a traceable, idempotent split-calibrated panel without modifying original stores."""
    import val_backtest

    orig_panel_p = loop_dir / "panel_master.npz"
    if out_panel_p.resolve() == orig_panel_p.resolve():
        raise ValueError("Refusing to overwrite original panel_master.npz; use a separate --out-panel.")

    raw_cache = loop_dir / "raw_cache"
    bars_dir = loop_dir / "bars_store"
    cps_dir = loop_dir / "checkpoints_store"

    uni: list[dict[str, Any]] = []
    bars_map: dict[str, list[dict[str, Any]]] = {}
    cps_map: dict[str, list[dict[str, Any]]] = {}
    adjusted_stocks: list[dict[str, Any]] = []
    warnings_out: list[dict[str, Any]] = []

    for row in reg["stocks"]:
        sym = str(row["symbol"])
        mkt = str(row["market"]).lower()
        bars = json.loads((bars_dir / f"{sym}.json").read_text(encoding="utf-8"))
        cps = json.loads((cps_dir / f"{sym}.json").read_text(encoding="utf-8"))
        yt = str(row.get("yahoo_ticker") or el.derive_yahoo_ticker(sym, mkt))
        yp = raw_cache / "yahoo_cache" / f"{yt}.json"
        prim_p = (
            (raw_cache / "sina_kline_cache" / f"{sym}.json")
            if mkt == "us"
            else (raw_cache / "tk_none_cache" / f"{sym}.json")
        )
        if yp.is_file() and prim_p.is_file():
            y_raw = json.loads(yp.read_text(encoding="utf-8"))
            y_rows, splits = val_backtest._parse_yahoo_series(y_raw)
            prim_bars = json.loads(prim_p.read_text(encoding="utf-8"))
            prim_map = {
                str(b["date"])[:10]: float(b.get("last") or b.get("close") or 0.0)
                for b in prim_bars
                if isinstance(b, dict) and b.get("date")
            }
            sorted_splits = sorted(splits.items(), key=lambda x: x[0], reverse=True)
            fb_scale, splice_warn = val_backtest.calibrate_yahoo_fallback_scale(
                y_rows, sorted_splits, prim_map, end_date=end_date
            )
            fb_indices = [
                i for i, b in enumerate(bars)
                if not prim_map.get(str(b["date"])[:10]) or prim_map[str(b["date"])[:10]] <= 0
            ]
            if splice_warn:
                warnings_out.append({
                    "symbol": sym,
                    "market": mkt,
                    "split": str(row.get("split") or ""),
                    "fallback_days": len(fb_indices),
                    "warning": splice_warn,
                })
            elif fb_scale != 1.0 and fb_indices:
                # Build absolute target unadjusted price map from Yahoo so calibration is strictly idempotent
                y_unadj_raw_map: dict[str, float] = {}
                for yr in y_rows:
                    d_y = str(yr["date"])
                    if d_y > end_date:
                        continue
                    fut_mult = 1.0
                    for sd, ratio in sorted_splits:
                        if sd > d_y:
                            fut_mult *= ratio
                        else:
                            break
                    y_unadj_raw_map[d_y] = float(yr["y_close"]) * fut_mult

                changed_indices: list[int] = []
                new_bars = list(bars)
                for i in fb_indices:
                    d_b = str(bars[i]["date"])[:10]
                    if d_b not in y_unadj_raw_map:
                        continue
                    target_px = y_unadj_raw_map[d_b] * fb_scale
                    cur_px = float(bars[i]["unadj_close"])
                    if abs(cur_px - target_px) / max(abs(target_px), 1e-12) > 1e-3:
                        new_bars[i] = {**bars[i], "unadj_close": target_px}
                        changed_indices.append(i)
                if changed_indices:
                    adjusted_stocks.append({
                        "symbol": sym,
                        "market": mkt,
                        "split": str(row.get("split") or ""),
                        "scale": round(fb_scale, 6),
                        "fallback_days": len(changed_indices),
                        "first_fallback_date": str(bars[changed_indices[0]]["date"]),
                        "last_fallback_date": str(bars[changed_indices[-1]]["date"]),
                    })
                    bars = new_bars
        bars_map[sym] = bars
        cps_map[sym] = cps
        uni.append({
            "symbol": sym,
            "market": row["market"],
            "group": row["group"],
            "split": row["split"],
            "filings_per_year": int(row.get("filings_per_year") or 4),
            "delisted": bool(row.get("delisted", False)),
            "delisted_residual_ratio": float(row.get("delisted_residual_ratio", 0.0 if row.get("delisted") else 1.0)),
        })

    panel = bl.pb.compile_panel(uni, bars_map, cps_map)
    out_panel_p.parent.mkdir(parents=True, exist_ok=True)
    bl.pb.save_panel_npz(panel, out_panel_p)

    audit_payload = {
        "generated_at": _now_iso(),
        "end_date": end_date,
        "total_stocks": len(uni),
        "orig_panel_path": str(orig_panel_p),
        "orig_panel_file_sha256": el._sha256_file(orig_panel_p) if orig_panel_p.is_file() else "",
        "orig_panel_source_sha256": str(reg.get("panel_sha256") or ""),
        "splitfixed_panel_path": str(out_panel_p),
        "splitfixed_panel_file_sha256": el._sha256_file(out_panel_p),
        "splitfixed_source_sha256": panel.source_sha256,
        "adjusted_count": len(adjusted_stocks),
        "adjusted_stocks": adjusted_stocks,
        "warning_count": len(warnings_out),
        "warnings": warnings_out,
    }
    out_audit_p.parent.mkdir(parents=True, exist_ok=True)
    out_audit_p.write_text(json.dumps(audit_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "out_panel": str(out_panel_p),
        "out_audit": str(out_audit_p),
        "adjusted_count": len(adjusted_stocks),
        "adjusted_stocks": adjusted_stocks,
        "warning_count": len(warnings_out),
        "warnings": warnings_out,
        "splitfixed_panel_file_sha256": audit_payload["splitfixed_panel_file_sha256"],
        "splitfixed_source_sha256": audit_payload["splitfixed_source_sha256"],
    }


def cmd_build_splitfixed_panel(args: argparse.Namespace) -> dict[str, Any]:
    """Build a traceable split-calibrated panel without modifying original stores or registry."""
    loop_dir = Path(args.loop_dir).expanduser().resolve()
    reg = _load_registry_from_args(loop_dir, str(getattr(args, "registry_path", "") or ""))
    out_panel_p = (
        Path(args.out_panel).expanduser().resolve()
        if getattr(args, "out_panel", "")
        else (loop_dir / "panel_master_splitfixed.npz")
    )
    out_audit_p = (
        Path(args.out_audit).expanduser().resolve()
        if getattr(args, "out_audit", "")
        else (loop_dir / "experiments" / "splitfix_panel_audit.json")
    )
    end_date = str(getattr(args, "end_date", "") or "2025-12-31")
    return build_splitfixed_panel_from_registry(
        loop_dir=loop_dir,
        reg=reg,
        out_panel_p=out_panel_p,
        out_audit_p=out_audit_p,
        end_date=end_date,
    )


def cmd_evaluate_gate2_funnel(args: argparse.Namespace) -> dict[str, Any]:
    loop_dir = Path(args.loop_dir).expanduser().resolve()
    reg = _load_registry_from_args(loop_dir, str(getattr(args, "registry_path", "") or ""))
    panel_path = (
        Path(args.panel_path).expanduser().resolve()
        if getattr(args, "panel_path", "")
        else (loop_dir / "panel_master.npz")
    )
    panel_file_sha = el._sha256_file(panel_path)
    panel = bl.pb.load_panel_npz(panel_path)
    v2_path = Path(args.v2_path or (loop_dir / "champion_ratchet_v2_combs15x.py")).resolve()
    v2_mod = el._load_v2_module(v2_path)

    waves: list[dict[str, str]] = [{
        "wave": "wave_1",
        "verdicts_json": str(args.verdicts_json),
        "sealed_key_json": str(args.sealed_key_json),
        "transcripts": str(args.transcripts or ""),
        "extra_tokens_json": str(getattr(args, "extra_tokens_json", "") or (loop_dir / "gate2_sealed" / "extra_forbidden_tokens.json")),
    }]
    extra_waves_arg = str(getattr(args, "extra_waves_json", "") or "").strip()
    if extra_waves_arg:
        raw_ew = json.loads(Path(extra_waves_arg).expanduser().resolve().read_text(encoding="utf-8"))
        for wi, ew in enumerate(raw_ew, 2):
            waves.append({
                "wave": str(ew.get("wave") or f"wave_{wi}"),
                "verdicts_json": str(ew["verdicts_json"]),
                "sealed_key_json": str(ew["sealed_key_json"]),
                "transcripts": str(ew.get("transcripts") or ""),
                "extra_tokens_json": str(ew.get("extra_tokens_json") or ""),
            })

    vmap: dict[str, dict[str, Any]] = {}
    kmap: dict[str, dict[str, Any]] = {}
    wave_audits: list[dict[str, Any]] = []
    all_passed = True
    total_tr_cnt = 0
    total_tc = 0
    all_yr_leaks: list[str] = []
    all_id_leaks: list[str] = []

    for w in waves:
        raw_v = json.loads(Path(w["verdicts_json"]).expanduser().resolve().read_text(encoding="utf-8"))
        w_verdicts = raw_v["verdicts"] if (isinstance(raw_v, dict) and "verdicts" in raw_v) else raw_v
        w_verdicts = es3.parse_verdict_json(json.dumps(w_verdicts, ensure_ascii=False))
        w_keys = json.loads(Path(w["sealed_key_json"]).expanduser().resolve().read_text(encoding="utf-8"))["keys"]

        wvmap = {r["capsule_id"]: r for r in w_verdicts}
        wkmap = {r["capsule_id"]: r for r in w_keys}
        if set(wvmap) != set(wkmap):
            raise ValueError(f"Capsule ID mismatch in {w['wave']}: missing={sorted(set(wkmap) - set(wvmap))}, extra={sorted(set(wvmap) - set(wkmap))}")
        dup_cids = sorted(set(kmap) & set(wkmap))
        if dup_cids:
            raise ValueError(f"Duplicate capsule_id across waves in {w['wave']}: {dup_cids}")

        extra_tok_p = Path(w["extra_tokens_json"]).expanduser().resolve() if w["extra_tokens_json"] else None
        forbidden = _collect_forbidden_tokens(reg, [r["symbol"] for r in w_keys], extra_tok_p) + list(_GEO_CURRENCY_TOKENS)
        t_paths = [Path(x.strip()) for x in w["transcripts"].split(",") if x.strip()]
        resp_texts = [json.dumps(w_verdicts, ensure_ascii=False)]
        w_audit = es3.audit_subagent_transcripts(t_paths, forbidden, response_texts=resp_texts)
        wave_audits.append({"wave": w["wave"], **w_audit})
        if not w_audit["passed"]:
            all_passed = False
        total_tr_cnt += int(w_audit["transcript_count"])
        total_tc += int(w_audit["total_tool_calls"])
        all_yr_leaks.extend(w_audit.get("year_leaks") or [])
        all_id_leaks.extend(w_audit.get("identity_leaks") or [])

        vmap.update(wvmap)
        kmap.update(wkmap)

    audit: dict[str, Any] = {
        "transcript_count": total_tr_cnt,
        "total_tool_calls": total_tc,
        "year_leaks": sorted(set(all_yr_leaks)),
        "identity_leaks": sorted(set(all_id_leaks)),
        "passed": all_passed,
        "waves": wave_audits,
    }
    if not audit["passed"]:
        raise RuntimeError(f"Anti-cheat audit failed: {json.dumps(audit, ensure_ascii=False)}")

    # Build blocked checkpoint sets for both Gate-2 modes
    blocked_reject_only: set[tuple[str, str]] = set()
    blocked_non_hc: set[tuple[str, str]] = set()
    joined: list[dict[str, Any]] = []
    for cid in sorted(kmap):
        kr = kmap[cid]
        vr = vmap[cid]
        if vr["verdict"] == "REJECT_QUALITATIVE":
            for fd in kr["episode_filed_dates"]:
                blocked_reject_only.add((kr["symbol"], fd))
        if vr["verdict"] != "PASS_HIGH_CONVICTION":
            for fd in kr["episode_filed_dates"]:
                blocked_non_hc.add((kr["symbol"], fd))
        joined.append({
            "capsule_id": cid,
            "ep_key": kr.get("ep_key"),
            "symbol": kr["symbol"],
            "company": kr.get("company", kr["symbol"]),
            "market": kr["market"],
            "split": kr["split"],
            "t0_date": kr["t0_date"],
            "end_t0_date": kr.get("end_t0_date", kr["t0_date"]),
            "buys_in_episode": len(kr["episode_filed_dates"]),
            "verdict": vr["verdict"],
            "confidence": vr["confidence"],
            "archetype": vr["archetype"],
            "reasons": vr["reasons"],
        })

    all_splits = {str(s["split"]) for s in reg["stocks"]}
    fresh_blinds = {f"blind_gen_{i}" for i in range(13, 21)} & all_splits
    exp_splits = _expansion_splits(all_splits)
    pools_spec: list[tuple[str, str, set[str]]] = [
        ("train", "训练池", bl._resolve_split_names("train", reg)),
        ("blind_new", "新开封盲测池", fresh_blinds if fresh_blinds else bl._resolve_split_names("blind_all", reg)),
        ("blind_all", "全量盲测池", bl._resolve_split_names("blind_all", reg)),
        ("probe_all", "随机探针池", bl._resolve_split_names("probe_all", reg)),
    ]
    if exp_splits:
        prior_oos = bl._resolve_split_names("blind_all", reg) | ({f"probe_oos_{i}" for i in (1, 2, 3)} & all_splits)
        pools_spec.append(("oos_prior", "原样本外池", prior_oos))
        pools_spec.append(("oos_expansion", "新增扩容样本外池", exp_splits))
    pools_spec.extend([
        ("oos_all", "合并样本外池", bl._resolve_split_names("oos_all", reg)),
        ("all", "全库总池", bl._resolve_split_names("all", reg)),
    ])

    variants = [
        ("gate1_v262_only", "第一关 V2.6.2", None),
        ("funnel_gate2_pass_all", "双层漏斗（通过全部）", blocked_reject_only),
        ("funnel_gate2_high_conviction", "双层漏斗（仅高确信）", blocked_non_hc),
    ]

    pools_out: dict[str, dict[str, Any]] = {}
    for p_key, _lbl, sp_set in pools_spec:
        if not sp_set:
            continue
        pools_out[p_key] = {}
        for v_key, _vlbl, blocked_set in variants:
            ev = bl.evaluate_buffett_panel(
                panel, v2_mod, sp_set, mode="combs_15x", include_samples=False,
                blocked_buy_checkpoints=blocked_set,
            )
            pools_out[p_key][v_key] = bl._compact_metrics(ev)

    # Enrich joined episodes with realized 5Y outcomes AFTER blind review for transparent post-mortem
    ev_full = bl.evaluate_buffett_panel(panel, v2_mod, all_splits, mode="combs_15x", include_samples=True)
    cp_map = {(str(r["symbol"]), str(r["filed"])): r for r in ev_full["checkpoint_samples"]}
    for item in joined:
        kr = kmap[item["capsule_id"]]
        orig_fds = list(kr["episode_filed_dates"])
        ep_buy_rows = [
            cp_map[(kr["symbol"], fd)]
            for fd in orig_fds
            if (kr["symbol"], fd) in cp_map and cp_map[(kr["symbol"], fd)]["buy_ok"]
        ]
        item["original_episode_buys"] = len(orig_fds)
        item["buys_in_episode"] = len(ep_buy_rows)
        item["fcf_5y_up_buys"] = sum(1 for r in ep_buy_rows if r["fcf_up_ok"])
        item["fcf_5y_7pct_buys"] = sum(1 for r in ep_buy_rows if r["fcf_7pct_ok"])
        item["first_buy_5y_up"] = bool(ep_buy_rows[0]["fcf_up_ok"]) if ep_buy_rows else False
        item["first_buy_5y_7pct"] = bool(ep_buy_rows[0]["fcf_7pct_ok"]) if ep_buy_rows else False

    # STE-clean, W1-compliant Markdown report
    fmt = bl._fmt_pct
    oos_g1 = pools_out.get("oos_all", pools_out["all"])["gate1_v262_only"]["fcf"]
    oos_g2 = pools_out.get("oos_all", pools_out["all"])["funnel_gate2_pass_all"]["fcf"]
    oos_hc = pools_out.get("oos_all", pools_out["all"])["funnel_gate2_high_conviction"]["fcf"]
    tr_g1 = pools_out["train"]["gate1_v262_only"]["fcf"]
    tr_g2 = pools_out["train"]["funnel_gate2_pass_all"]["fcf"]
    oos_n = pools_out.get("oos_all", pools_out["all"])["gate1_v262_only"]["n_stocks"]
    tr_n = pools_out["train"]["gate1_v262_only"]["n_stocks"]

    n_rej = sum(1 for j in joined if j["verdict"] == "REJECT_QUALITATIVE")
    n_std = sum(1 for j in joined if j["verdict"] == "PASS_STANDARD")
    n_hc = sum(1 for j in joined if j["verdict"] == "PASS_HIGH_CONVICTION")

    md_lines = [
        "---",
        "title: 第二步双盲年报定性审查与双层漏斗实测报告",
        f"date: {dt.date.today().isoformat()}",
        "tags: [巴菲特三条件, 双层漏斗, 双盲年报, Gate2]",
        "---",
        "",
        "# 第二步双盲年报定性审查与双层漏斗实测报告",
        "",
        "## 一、核心结论",
        "",
        f"本轮在第一关 V2.6.2 基础上，对全部 {len(joined)} 个独立买点批次执行零工具双盲年报定性审查。",
        f"盲评共判定否决 {n_rej} 批、常规通过 {n_std} 批、高确信通过 {n_hc} 批。",
        f"反作弊审计核验 {audit['transcript_count']} 份转录本，工具调用 {audit['total_tool_calls']} 次，年份与身份泄露均为零。",
        f"在合并样本外池 {oos_n} 家企业中，双层漏斗将低估值陷阱排除率从 {fmt(oos_g1['cheap_trap_cp_excl_rate'])} 提至 {fmt(oos_g2['cheap_trap_cp_excl_rate'])}。",
        f"样本外池放行买点的 5 年现金流更高比例从 {fmt(oos_g1['post_5y_up'])} 变至 {fmt(oos_g2['post_5y_up'])}。",
        f"样本外池独立批次 5 年更高比例从 {fmt(oos_g1['episode_post_5y_up'])} 变至 {fmt(oos_g2['episode_post_5y_up'])}。",
        f"样本外池仅高确信档的 5 年更高比例为 {fmt(oos_hc['post_5y_up'])}，5 年达标增速比例为 {fmt(oos_hc['post_5y_7pct'])}。",
        f"训练池 {tr_n} 家企业中，双层漏斗将 5 年更高比例从 {fmt(tr_g1['post_5y_up'])} 提至 {fmt(tr_g2['post_5y_up'])}。",
        "",
        "本文缩写：自由现金流（FCF，经营现金流减资本开支）、年复合增长率（CAGR，跨年均化增速）。",
        "其余缩写：公认会计准则（GAAP，报表净利润口径）、样本外独立池（OOS，未参与训练调参的股票集合）。",
        "",
        "## 二、多样本池双层漏斗对比（FCF 主口径）",
        "",
        "| 样本池 | 方案 | 股数 | 买期 | 公司数 | 批次数 | 公司等权 5 年更高 | 独立批次 5 年更高 | 原始 5 年更高 | 公司等权 CAGR>=7% | 独立批次 CAGR>=7% | 原始 CAGR>=7% | 陷阱时点排除 | 整股排除 | 违约退市买期 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for p_key, p_lbl, _sp in pools_spec:
        if p_key not in pools_out:
            continue
        for v_key, v_lbl, _blk in variants:
            pk = pools_out[p_key][v_key]
            f = pk["fcf"]
            md_lines.append(
                f"| {p_lbl} | {v_lbl} | {pk['n_stocks']} | {f['matured_buys']} | {f['bought_enterprises']} | {f['buy_episodes']} "
                f"| {fmt(f['company_equal_post_5y_up'])} | {fmt(f['episode_post_5y_up'])} | {fmt(f['post_5y_up'])} "
                f"| {fmt(f['company_equal_post_5y_7pct'])} | {fmt(f['episode_post_5y_7pct'])} | {fmt(f['post_5y_7pct'])} "
                f"| {fmt(f['cheap_trap_cp_excl_rate'])} | {fmt(f['biz_unqual_ent_excl_rate'])} | {pk['distress_delist_buy_cps']} |"
            )

    md_lines.extend([
        "",
        "## 三、逐批双盲裁决与事后对账",
        "",
        "| 胶囊 | 代码 | 名称 | 分片 | 首买日 | 买期 | 盲评裁决 | 置信度 | 事后 5 年更高 | 事后 CAGR>=7% |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    vd_cn = {
        "PASS_HIGH_CONVICTION": "高确信通过",
        "PASS_STANDARD": "常规通过",
        "REJECT_QUALITATIVE": "定性否决",
    }
    for item in sorted(joined, key=lambda x: (0 if x["split"] == "train" else 1, x["symbol"], x["t0_date"])):
        md_lines.append(
            f"| `{item['capsule_id']}` | `{item['symbol']}` | {item['company']} | {item['split']} | {item['t0_date']} "
            f"| {item['buys_in_episode']} | {vd_cn.get(item['verdict'], item['verdict'])} | {item['confidence']:.2f} "
            f"| {item['fcf_5y_up_buys']}/{item['buys_in_episode']} | {item['fcf_5y_7pct_buys']}/{item['buys_in_episode']} |"
        )

    md_lines.extend([
        "",
        "## 四、反作弊审计与校验索引",
        "",
        "| 项目 | 值 |",
        "| --- | --- |",
        f"| 第一关模型校验值 | `{el._sha256_file(v2_path)[:16]}` |",
        f"| 总池数据指纹 | `{reg.get('panel_sha256', '')[:16]}` |",
        f"| 面板文件 | `{panel_path.name}` |",
        f"| 面板文件校验值 | `{panel_file_sha[:16]}` |",
        f"| 转录本审计数 | `{audit['transcript_count']}` |",
        f"| 非传输工具调用 | `{audit['total_tool_calls']}` |",
        f"| 报告生成时间 | `{_now_iso()}` |",
        "",
    ])
    md_txt = "\n".join(md_lines)
    md_p = (
        Path(args.out_md).expanduser().resolve()
        if getattr(args, "out_md", "")
        else (loop_dir / "experiments" / "report_step2_gate2_funnel.md")
    )
    md_p.parent.mkdir(parents=True, exist_ok=True)
    md_p.write_text(md_txt, encoding="utf-8")

    ste_res: dict[str, Any] = {}
    w1_res: list[Any] = []
    if str(SHARED_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SHARED_SCRIPTS))
    try:
        import report_lint
        raw_ste = report_lint.scan_ste_violations(md_txt)
        ste_res = dict(raw_ste) if isinstance(raw_ste, dict) else {"raw": raw_ste}
        if "violation_count" not in ste_res:
            ste_res["violation_count"] = (
                len(ste_res.get("passive_bei") or [])
                + len(ste_res.get("long_sents") or [])
                + len(ste_res.get("ge3_commas") or [])
            )
        w1_res = list(report_lint.scan_unexplained_abbreviations(md_txt)) if hasattr(report_lint, "scan_unexplained_abbreviations") else []
    except Exception as exc:
        ste_res = {"error": str(exc), "violation_count": -1}

    payload = {
        "generated_at": _now_iso(),
        "total_library_stocks": len(reg["stocks"]),
        "panel_path": str(panel_path),
        "panel_file_sha256": panel_file_sha,
        "anti_cheat_audit": audit,
        "verdict_counts": {"PASS_HIGH_CONVICTION": n_hc, "PASS_STANDARD": n_std, "REJECT_QUALITATIVE": n_rej},
        "pools": pools_out,
        "episodes_joined": joined,
        "ste_lint": ste_res,
        "w1_lint": w1_res,
        "report_path": str(md_p),
    }
    js_p = (
        Path(args.out_json).expanduser().resolve()
        if getattr(args, "out_json", "")
        else (loop_dir / "experiments" / "report_step2_gate2_funnel.json")
    )
    js_p.parent.mkdir(parents=True, exist_ok=True)
    js_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    payload["json_path"] = str(js_p)
    return payload


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Step 2 double-blind T0 Gate 2 funnel engine.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ex = sub.add_parser("extract-episodes")
    p_ex.add_argument("--loop-dir", required=True)
    p_ex.add_argument("--v2-path", default="")
    p_ex.add_argument("--registry-path", default="")
    p_ex.add_argument("--panel-path", default="")
    p_ex.add_argument("--only-splits", default="")
    p_ex.add_argument("--ep-offset", type=int, default=0)
    p_ex.add_argument("--out-index", default="")

    p_ft = sub.add_parser("fetch-t0-filings")
    p_ft.add_argument("--loop-dir", required=True)
    p_ft.add_argument("--index-json", default="")
    p_ft.add_argument("--excerpts-dir", default="")
    p_ft.add_argument("--only", default="")
    p_ft.add_argument("--force", action="store_true")

    p_bc = sub.add_parser("build-blind-capsules")
    p_bc.add_argument("--loop-dir", required=True)
    p_bc.add_argument("--v2-path", default="")
    p_bc.add_argument("--registry-path", default="")
    p_bc.add_argument("--panel-path", default="")
    p_bc.add_argument("--index-json", default="")
    p_bc.add_argument("--facts-json", default="")
    p_bc.add_argument("--extra-tokens-json", default="")
    p_bc.add_argument("--capsules-dir", default="")
    p_bc.add_argument("--out-sealed-key", default="")
    p_bc.add_argument("--capsule-offset", type=int, default=0)
    p_bc.add_argument("--shuffle-seed", type=int, default=20261226)

    p_sf = sub.add_parser("build-splitfixed-panel")
    p_sf.add_argument("--loop-dir", required=True)
    p_sf.add_argument("--registry-path", default="")
    p_sf.add_argument("--out-panel", default="")
    p_sf.add_argument("--out-audit", default="")
    p_sf.add_argument("--end-date", default="2025-12-31")

    p_ev = sub.add_parser("evaluate-gate2-funnel")
    p_ev.add_argument("--loop-dir", required=True)
    p_ev.add_argument("--v2-path", default="")
    p_ev.add_argument("--registry-path", default="")
    p_ev.add_argument("--panel-path", default="")
    p_ev.add_argument("--out-md", default="")
    p_ev.add_argument("--out-json", default="")
    p_ev.add_argument("--verdicts-json", required=True)
    p_ev.add_argument("--sealed-key-json", required=True)
    p_ev.add_argument("--extra-tokens-json", default="")
    p_ev.add_argument("--extra-waves-json", default="")
    p_ev.add_argument("--transcripts", default="")

    args = ap.parse_args(argv)
    if args.cmd == "extract-episodes":
        print(json.dumps(cmd_extract_episodes(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "fetch-t0-filings":
        res = cmd_fetch_t0_filings(args)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["fail_count"] == 0 else 1
    if args.cmd == "build-blind-capsules":
        print(json.dumps(cmd_build_blind_capsules(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "build-splitfixed-panel":
        print(json.dumps(cmd_build_splitfixed_panel(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "evaluate-gate2-funnel":
        res = cmd_evaluate_gate2_funnel(args)
        print(json.dumps({"ok": True, "audit_passed": res["anti_cheat_audit"]["passed"], "ste_violations": res["ste_lint"].get("violation_count"), "w1_count": len(res["w1_lint"]), "report_path": res["report_path"]}, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
