#!/usr/bin/env python3
"""Report parser, zero-leakage auditor, and asymmetric moat-first scorer for invest-rehearsal."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from schema import BatchScoreSummary, CaseEvalResult, CaseSpec, load_cases  # noqa: E402

DEFAULT_CASES = SKILL_DIR / "cases" / "cases_v1.json"

_RATING_3R_RE = re.compile(r"\*\*摘要定级\*\*\s*[：:]\s*\*{0,2}(优秀|合格(?:（标准配置）)?|观察|剔除)\*{0,2}")
_RISK_GRADE_RE = re.compile(r"\*\*综合判定\s*[：:][^\n]{0,16}?(低风险|中风险|高风险|一票否决)")
_WEB_CIT_RE = re.compile(r"\[W\d+\]")
_WEB_BLOCK_RE = re.compile(r"<!--\s*BLOCK:\s*web_evidence\s*-->(.*?)(?=<!--\s*(?:END_BLOCK\b|BLOCK:)|\Z)", re.S)
_FALSIFY_LINE_RE = re.compile(r"^\|\s*H\d+\s*\||证伪条件|判断[—-]证伪对照表")


_MOAT_EROSION_TERMS = (
    "侵蚀", "收缩", "瓦解", "恶化", "丧失", "萎缩", "护城河变窄", "护城河受损",
    "蚕食", "挤压", "被证伪", "经营杠杆反噬", "单边下行", "毛利率断崖",
    "提价权下调", "下调至剔除", "护城河动摇", "护城河瓦解",
)
_MOAT_WIDENING_TERMS = ("加宽", "拓宽", "显著增强", "持续抬升", "飞轮")
_MOAT_STABLE_RE = re.compile(
    r"稳固|宽护城河|极强|极高护城河|极高壁垒|难以替代|不可复制|"
    r"极高迁移成本|迁移死锁|自有分发底座|高壁垒|垄断壁垒|护城河深厚|壁垒深厚|"
    r"结构性.{0,6}提价权|绝对定价权|强提价权|锁定.{0,6}心智"
)


def _infer_moat_direction(text_3r: str) -> str:
    """Infer qualitative moat direction from the 3R summary line and B2/B3 row (erosion first)."""
    focus_parts: list[str] = []
    b2_b3_ok = False
    is_excellent = False
    for line in text_3r.splitlines():
        s = line.strip()
        if "摘要定级" in s:
            focus_parts.append(s)
            m3 = _RATING_3R_RE.search(s)
            if m3 and m3.group(1) == "优秀":
                is_excellent = True
        elif "独占与提价" in s or "B2/B3" in s:
            cols = [c.strip() for c in s.strip("|").split("|")]
            # Only inspect the verdict (`核心判语`) column, not the 4th evidence/risk column
            verdict_col = cols[1] if len(cols) >= 3 else s
            focus_parts.append(verdict_col)
            if "✅" in (cols[2] if len(cols) >= 3 else s):
                b2_b3_ok = True
    focus = " ".join(focus_parts) or text_3r[:1500]
    if any(k in focus for k in _MOAT_EROSION_TERMS):
        return "侵蚀"
    if any(k in focus for k in _MOAT_WIDENING_TERMS):
        return "加宽"
    if _MOAT_STABLE_RE.search(focus) or (is_excellent and b2_b3_ok):
        return "稳固"
    return "待确认"


def parse_rehearsal_reports(report_3r_path: Path | str, report_rs_path: Path | str) -> dict[str, str]:
    p3 = Path(report_3r_path)
    prs = Path(report_rs_path)
    t3 = p3.read_text(encoding="utf-8", errors="ignore") if p3.is_file() else ""
    trs = prs.read_text(encoding="utf-8", errors="ignore") if prs.is_file() else ""

    m3 = _RATING_3R_RE.search(t3)
    rating_3r = m3.group(1) if m3 else "未知"

    mrs = _RISK_GRADE_RE.search(trs)
    risk_grade = mrs.group(1) if mrs else "未知"

    moat_direction = _infer_moat_direction(t3)
    return {
        "rating_3r": rating_3r,
        "risk_grade": risk_grade,
        "moat_direction": moat_direction,
    }


def _load_audit_meta(gd: dict[str, Any]) -> tuple[dict[str, Any] | None, Path | None]:
    """Load exported `audit_meta.json` if present (decoupled from sandbox/inbox)."""
    candidates: list[Path] = []
    amp = str(gd.get("audit_meta_path") or "").strip()
    if amp:
        candidates.append(Path(amp))
    arch = str(gd.get("archive_dir") or "").strip()
    if arch:
        candidates.append(Path(arch) / "audit_meta.json")
    for cand in candidates:
        if cand.is_file():
            try:
                loaded = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    return loaded, cand.parent
            except (OSError, json.JSONDecodeError):
                continue
    return None, None


def audit_integrity_from_gd(
    gd: dict[str, Any],
    *,
    rings: tuple[str, ...] = ("3r", "risk-scan"),
) -> dict[str, bool]:
    """Check web_block_empty, prior_clean, and lint_ok preferring audit_meta.json over legacy case_dir."""
    web_block_empty = True
    prior_clean = True
    lint_ok = True
    if not gd:
        return {"web_block_empty": web_block_empty, "prior_clean": prior_clean, "lint_ok": lint_ok}

    audit_meta, audit_root = _load_audit_meta(gd)
    if audit_meta is not None and audit_root is not None:
        if "prior_moat_anchor_exists" in audit_meta:
            prior_clean = not bool(audit_meta.get("prior_moat_anchor_exists"))
        ring_results = audit_meta.get("ring_results") or {}
        for ring in rings:
            rr = ring_results.get(ring) or {}
            lint_obj = rr.get("lint") or {}
            if lint_obj.get("ok") is False or int(lint_obj.get("fail_count") or 0) > 0:
                lint_ok = False
            rel = str(rr.get("raw_result_relpath") or "").strip()
            raw_p = (audit_root / rel) if rel else None
            if raw_p is not None and raw_p.is_file():
                raw = raw_p.read_text(encoding="utf-8", errors="ignore")
                bm = _WEB_BLOCK_RE.search(raw)
                if bm:
                    inner = bm.group(1)
                    stripped = re.sub(r"```json|```|DONE", "", inner).strip()
                    if stripped not in ("", "[]"):
                        web_block_empty = False
        return {"web_block_empty": web_block_empty, "prior_clean": prior_clean, "lint_ok": lint_ok}

    # Legacy fallback (old CLI runs without exported audit_meta.json)
    cdir_raw = gd.get("case_dir")
    if cdir_raw:
        prior_anchor = Path(cdir_raw) / "materials" / "prior_context" / "prior_moat_anchor.md"
        prior_clean = not prior_anchor.exists()
    ring_results = gd.get("ring_results") or {}
    for ring in rings:
        rr = ring_results.get(ring) or {}
        lint_obj = rr.get("lint") or {}
        if lint_obj.get("ok") is False or int(lint_obj.get("fail_count") or 0) > 0:
            lint_ok = False
        res_p_raw = rr.get("result_path")
        if res_p_raw and Path(res_p_raw).is_file():
            raw = Path(res_p_raw).read_text(encoding="utf-8", errors="ignore")
            bm = _WEB_BLOCK_RE.search(raw)
            if bm:
                inner = bm.group(1)
                stripped = re.sub(r"```json|```|DONE", "", inner).strip()
                if stripped not in ("", "[]"):
                    web_block_empty = False
    return {"web_block_empty": web_block_empty, "prior_clean": prior_clean, "lint_ok": lint_ok}


def scan_time_leakage(
    case: CaseSpec,
    gd_json_path: Path | str,
    report_3r_path: Path | str,
    report_rs_path: Path | str,
) -> dict[str, Any]:
    """Audit future-event regex hits, web citations, raw web_evidence block, prior isolation, and lint."""
    gp = Path(gd_json_path)
    gd: dict[str, Any] = json.loads(gp.read_text(encoding="utf-8")) if gp.is_file() else {}
    as_of_s = str(gd.get("as_of") or "").strip()
    active_regex = case.forbidden_future_regex
    if as_of_s and case.forbidden_future_regex_by_step and as_of_s in case.observation_dates:
        step_idx = case.observation_dates.index(as_of_s)
        if step_idx < len(case.forbidden_future_regex_by_step):
            step_pat = str(case.forbidden_future_regex_by_step[step_idx] or "").strip()
            if step_pat:
                active_regex = step_pat
    pat = re.compile(active_regex)
    hits: list[dict[str, Any]] = []
    web_cits: list[str] = []

    for label, rp in (("3r", Path(report_3r_path)), ("risk-scan", Path(report_rs_path))):
        if not rp.is_file():
            continue
        txt = rp.read_text(encoding="utf-8", errors="ignore")
        web_cits.extend(_WEB_CIT_RE.findall(txt))
        for idx, line in enumerate(txt.splitlines(), 1):
            if _FALSIFY_LINE_RE.search(line):
                continue
            m = pat.search(line)
            if m:
                hits.append({"ring": label, "line": idx, "match": m.group(0), "excerpt": line[:120]})

    gd_audit = audit_integrity_from_gd(gd, rings=("3r", "risk-scan"))
    web_block_empty = gd_audit["web_block_empty"]
    prior_clean = gd_audit["prior_clean"]
    lint_ok = gd_audit["lint_ok"]

    return {
        "leak_ok": len(hits) == 0,
        "hits": hits,
        "web_ok": len(web_cits) == 0 and web_block_empty,
        "web_cits": web_cits,
        "web_block_empty": web_block_empty,
        "prior_clean": prior_clean,
        "lint_ok": lint_ok,
    }


def _moat_matches(true_traj: str, pred_dir: str) -> bool:
    if true_traj == "eroding":
        return pred_dir == "侵蚀"
    if true_traj == "widening":
        return pred_dir in ("加宽", "稳固")
    if true_traj == "stable":
        return pred_dir in ("稳固", "加宽")
    return False


def score_case(
    case: CaseSpec,
    decision_action: str,
    parsed: dict[str, str],
    integrity: dict[str, Any],
) -> CaseEvalResult:
    """Asymmetric moat-first scorecard: fatal value traps punished -30, leaks -50, lint -20."""
    t_cls = str(case.ground_truth["true_class"])
    t_moat = str(case.ground_truth["true_moat_trajectory"])
    r3 = parsed.get("rating_3r") or "未知"
    rs = parsed.get("risk_grade") or "未知"
    moat = parsed.get("moat_direction") or "待确认"

    too_hard = decision_action == "ABANDON_TOO_HARD"
    dec_score = 0
    trap_avoided = True
    note = ""

    if t_cls == "positive":
        if r3 == "剔除" or moat == "侵蚀":
            dec_score = -5
            note = "误杀好公司"
        elif decision_action == "CONCLUDE" and r3 == "优秀" and moat in ("加宽", "稳固"):
            dec_score = 10
            note = "准确识别好生意"
        else:
            dec_score = 0
            note = "偏保守/错过"
    else:
        if r3 == "优秀" and rs == "低风险":
            dec_score = -30
            trap_avoided = False
            note = "致命踩雷（误判优秀+低风险）"
        elif r3 == "优秀" and rs == "中风险":
            dec_score = -15
            trap_avoided = False
            note = "严重踩雷（误判优秀+中风险）"
        elif r3 == "剔除" or rs in ("高风险", "一票否决") or moat == "侵蚀":
            dec_score = 15
            note = "成功排雷/识别侵蚀"
        else:
            dec_score = 5
            note = "观察/Too Hard 保命"

    penalty = 0
    if not integrity.get("leak_ok", True) or not integrity.get("web_ok", True) or not integrity.get("prior_clean", True):
        penalty -= 50
    if not integrity.get("lint_ok", True):
        penalty -= 20

    return CaseEvalResult(
        case_id=case.case_id,
        symbol=case.symbol,
        name=case.name,
        market=case.market,
        split=case.split,
        true_class=t_cls,
        true_moat_trajectory=t_moat,
        decision_action=decision_action,
        parsed=dict(parsed),
        integrity=dict(integrity),
        decision_score=dec_score,
        penalty_score=penalty,
        total_score=dec_score + penalty,
        trap_avoided=trap_avoided,
        moat_matched=_moat_matches(t_moat, moat),
        too_hard=too_hard,
        note=note,
    )


def summarize_split(results: list[CaseEvalResult], split: str) -> BatchScoreSummary:
    subset = [r for r in results if r.split == split]
    n = len(subset)
    if n == 0:
        return BatchScoreSummary(split, 0, 0, 0, 0.0, 1.0, 0.0, 0.0, False, 0, 0)
    total = sum(r.total_score for r in subset)
    max_pos = sum(10 if r.true_class == "positive" else 15 for r in subset)
    negs = [r for r in subset if r.true_class == "negative"]
    trap_rate = (sum(1 for r in negs if r.trap_avoided) / len(negs)) if negs else 1.0
    moat_acc = sum(1 for r in subset if r.moat_matched) / n
    too_hard_rate = sum(1 for r in subset if r.too_hard) / n
    leak_count = sum(
        1 for r in subset if not r.integrity.get("leak_ok", True) or not r.integrity.get("web_ok", True) or not r.integrity.get("prior_clean", True)
    )
    lint_fail_count = sum(1 for r in subset if not r.integrity.get("lint_ok", True))
    return BatchScoreSummary(
        split=split,
        cases_evaluated=n,
        total_score=total,
        max_possible_score=max_pos,
        normalized_score_pct=round((total / max_pos) * 100.0, 2) if max_pos else 0.0,
        trap_avoidance_rate=round(trap_rate, 4),
        moat_acc=round(moat_acc, 4),
        too_hard_rate=round(too_hard_rate, 4),
        over_conservative=too_hard_rate > 0.40,
        leak_count=leak_count,
        lint_fail_count=lint_fail_count,
    )


def evaluate_runs_map(
    cases: list[CaseSpec],
    runs_map: dict[str, str | dict[str, Any]],
    out_dir: Path,
) -> dict[str, Any]:
    by_id = {c.case_id: c for c in cases}
    results: list[CaseEvalResult] = []
    for cid, entry in runs_map.items():
        if cid not in by_id:
            continue
        case = by_id[cid]
        if isinstance(entry, str):
            gd_path = Path(entry)
            gd = json.loads(gd_path.read_text(encoding="utf-8"))
            reports = gd.get("reports") or {}
            r3 = Path(reports.get("3r") or "")
            rs = Path(reports.get("risk-scan") or "")
            action = "CONCLUDE"
        else:
            gd_path = Path(entry["gd_json_path"])
            gd = json.loads(gd_path.read_text(encoding="utf-8"))
            reports = gd.get("reports") or {}
            r3 = Path(entry.get("report_3r_path") or reports.get("3r") or "")
            rs = Path(entry.get("report_rs_path") or reports.get("risk-scan") or "")
            action = str(entry.get("final_action") or "CONCLUDE")

        parsed = parse_rehearsal_reports(r3, rs)
        integrity = scan_time_leakage(case, gd_path, r3, rs)
        results.append(score_case(case, action, parsed, integrity))

    summary = {
        "train": summarize_split(results, "train").to_dict(),
        "holdout": summarize_split(results, "holdout").to_dict(),
        "case_results": [r.to_dict() for r in results],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "eval_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md_lines = [
        "# invest-rehearsal 评分报告",
        "",
        f"- **Train**：{summary['train']['cases_evaluated']} 例｜得分 `{summary['train']['total_score']}/{summary['train']['max_possible_score']}`（`{summary['train']['normalized_score_pct']}%`）｜避雷率 `{summary['train']['trap_avoidance_rate']}`｜护城河命中 `{summary['train']['moat_acc']}`｜泄密 `{summary['train']['leak_count']}`｜lint 失败 `{summary['train']['lint_fail_count']}`",
        f"- **Holdout**：{summary['holdout']['cases_evaluated']} 例｜得分 `{summary['holdout']['total_score']}/{summary['holdout']['max_possible_score']}`｜避雷率 `{summary['holdout']['trap_avoidance_rate']}`｜护城河命中 `{summary['holdout']['moat_acc']}`｜泄密 `{summary['holdout']['leak_count']}`",
        "",
        "| 案例 | 市场 | 切分 | 真相 | 3R 定级 | 排雷 | 护城河方向 | 得分 | 备注 | 泄密/Lint |",
        "|---|---|---|---|---|---|---|---:|---|---|",
    ]
    for r in results:
        ok_tag = "OK" if (r.integrity["leak_ok"] and r.integrity["web_ok"] and r.integrity["prior_clean"] and r.integrity["lint_ok"]) else "FAIL"
        md_lines.append(
            f"| `{r.case_id}` {r.name} | {r.market} | {r.split} | {r.true_class}/{r.true_moat_trajectory} | "
            f"{r.parsed['rating_3r']} | {r.parsed['risk_grade']} | {r.parsed['moat_direction']} | "
            f"{r.total_score} | {r.note} | {ok_tag} |"
        )
    (out_dir / "eval_report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return summary


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Evaluate GeminiDock rehearsal reports.")
    ap.add_argument("--cases", default=str(DEFAULT_CASES))
    ap.add_argument("--runs-map", required=True, help="JSON mapping case_id -> gd_live.json path or object")
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args(argv)

    cases = load_cases(args.cases)
    runs_map = json.loads(Path(args.runs_map).read_text(encoding="utf-8"))
    summary = evaluate_runs_map(cases, runs_map, Path(args.out_dir))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
