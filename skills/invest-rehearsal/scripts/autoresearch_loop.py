#!/usr/bin/env python3
"""Stop-and-align autoresearch controller for invest-rehearsal (Train-only hypotheses, Holdout gate)."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from schema import resolve_ai_desk_url, resolve_work_root  # noqa: E402

TSV_HEADER = (
    "exp_id\ttimestamp\tstatus\tsplit\tcases_evaluated\ttotal_score\t"
    "trap_avoidance_rate\tmoat_acc\ttoo_hard_rate\tleak_count\thypothesis\tholdout_verdict\n"
)


def _now_ts() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _ensure_tsv(tsv_path: Path) -> None:
    tsv_path.parent.mkdir(parents=True, exist_ok=True)
    if not tsv_path.is_file():
        tsv_path.write_text(TSV_HEADER, encoding="utf-8")


def _append_tsv(tsv_path: Path, row: list[Any]) -> None:
    _ensure_tsv(tsv_path)
    clean = [str(x).replace("\t", " ").replace("\n", " ") for x in row]
    with tsv_path.open("a", encoding="utf-8") as fh:
        fh.write("\t".join(clean) + "\n")


def _deliver_inbox(md_path: Path, *, title: str, source_key: str) -> dict[str, Any]:
    payload = {
        "title": title,
        "format": "markdown",
        "content": md_path.read_text(encoding="utf-8"),
        "source_key": source_key,
        "source_hint": "invest-rehearsal",
    }
    req = urllib.request.Request(
        f"{resolve_ai_desk_url()}/api/docs",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _build_train_proposal(eval_summary: dict[str, Any], label: str) -> str:
    train_cases = [c for c in (eval_summary.get("case_results") or []) if c.get("split") == "train"]
    weak = sorted(train_cases, key=lambda c: c.get("total_score", 0))
    lines = [
        f"# autoresearch 单条方法论对齐单（`{label}`）",
        "",
        "- **状态**：`WAITING_USER_ALIGNMENT`（严禁未经用户确认擅自修改业务 skill）",
        "- **隔离纪律**：以下分析**仅使用 `train` 集样本**，严禁偷看 `holdout` 集错题做定向修改。",
        "",
        "## Train 集表现摘要",
        f"- 评估案例数：`{eval_summary['train']['cases_evaluated']}`｜总分：`{eval_summary['train']['total_score']}`｜避雷率：`{eval_summary['train']['trap_avoidance_rate']}`｜护城河命中：`{eval_summary['train']['moat_acc']}`｜泄密：`{eval_summary['train']['leak_count']}`",
        "",
        "## 优先排查样本（仅 Train）",
    ]
    for c in weak[:3]:
        lines.append(
            f"- `{c['case_id']}`：得分 `{c['total_score']}`，解析 `{c.get('parsed')}`，备注：{c.get('note', '')}"
        )
    lines.extend(
        [
            "",
            "## 单条候选假设（待补全全量 Train 7 例后敲定）",
            "- 若尚未跑满 7 例 Train（尤其 4 例反向样本），**先完成剩余 Train 基线实跑，再提单条护城河方法论修改**。",
            "- 每次仅允许修改 **1 条**核心方法论规则（优先护城河方向判定与防踩雷逻辑，估值/价格放第二阶段）。",
        ]
    )
    return "\n".join(lines) + "\n"


def record_baseline(
    eval_summary: dict[str, Any],
    *,
    work_root: Path,
    label: str = "baseline",
    deliver: bool = True,
) -> dict[str, Any]:
    exp_dir = work_root / "experiments"
    tsv = exp_dir / "results.tsv"
    tr = eval_summary["train"]
    _append_tsv(
        tsv,
        [
            label,
            _now_ts(),
            "baseline",
            "train",
            tr["cases_evaluated"],
            tr["total_score"],
            tr["trap_avoidance_rate"],
            tr["moat_acc"],
            tr["too_hard_rate"],
            tr["leak_count"],
            "initial baseline snapshot",
            f"holdout_n={eval_summary.get('holdout', {}).get('cases_evaluated', 0)}",
        ],
    )
    prop_path = exp_dir / f"proposal_{label}.md"
    prop_path.write_text(_build_train_proposal(eval_summary, label), encoding="utf-8")
    inbox_res: Optional[dict[str, Any]] = None
    if deliver:
        try:
            inbox_res = _deliver_inbox(
                prop_path,
                title=f"autoresearch 基线与对齐单 · {label}",
                source_key=f"rehearsal://proposal/{label}",
            )
        except Exception as exc:
            inbox_res = {"ok": False, "error": str(exc)}
    return {
        "status": "WAITING_USER_ALIGNMENT",
        "tsv_path": str(tsv),
        "proposal_path": str(prop_path),
        "inbox": inbox_res,
    }


def evaluate_candidate(
    baseline_eval: dict[str, Any],
    candidate_eval: dict[str, Any],
    *,
    work_root: Path,
    label: str,
    hypothesis: str,
    deliver: bool = True,
) -> dict[str, Any]:
    """Keep candidate ONLY if train improves, holdout does not regress, zero leaks/lint fails, too_hard <= 0.40."""
    bt, bh = baseline_eval["train"], baseline_eval["holdout"]
    ct, ch = candidate_eval["train"], candidate_eval["holdout"]

    reasons: list[str] = []
    if ct.get("leak_count", 0) > 0 or ch.get("leak_count", 0) > 0:
        reasons.append("leak_count > 0")
    if ct.get("lint_fail_count", 0) > 0 or ch.get("lint_fail_count", 0) > 0:
        reasons.append("lint_fail_count > 0")
    if ct.get("total_score", 0) <= bt.get("total_score", 0):
        reasons.append("train total_score did not improve")
    if ct.get("trap_avoidance_rate", 0.0) < bt.get("trap_avoidance_rate", 0.0):
        reasons.append("train trap_avoidance_rate regressed")
    if ct.get("too_hard_rate", 0.0) > 0.40:
        reasons.append("train too_hard_rate > 0.40")
    if ch.get("cases_evaluated", 0) > 0:
        if ch.get("total_score", 0) < bh.get("total_score", 0):
            reasons.append("holdout total_score regressed")
        if ch.get("trap_avoidance_rate", 0.0) < bh.get("trap_avoidance_rate", 0.0):
            reasons.append("holdout trap_avoidance_rate regressed")

    decision = "keep" if not reasons else "discard"
    holdout_verdict = (
        "PASS"
        if (ch.get("cases_evaluated", 0) == 0 or (ch["total_score"] >= bh["total_score"] and ch["trap_avoidance_rate"] >= bh["trap_avoidance_rate"]))
        else "REGRESSED"
    )
    exp_dir = work_root / "experiments"
    tsv = exp_dir / "results.tsv"
    _append_tsv(
        tsv,
        [
            label,
            _now_ts(),
            decision,
            "train+holdout",
            ct["cases_evaluated"],
            ct["total_score"],
            ct["trap_avoidance_rate"],
            ct["moat_acc"],
            ct["too_hard_rate"],
            ct["leak_count"],
            hypothesis,
            holdout_verdict,
        ],
    )
    cmp_path = exp_dir / f"verdict_{label}.md"
    cmp_path.write_text(
        f"# autoresearch 候选裁决：`{label}` → **{decision.upper()}**\n\n"
        f"- 假设：{hypothesis}\n"
        f"- Train：{bt['total_score']} → {ct['total_score']}（避雷率 {bt['trap_avoidance_rate']} → {ct['trap_avoidance_rate']}）\n"
        f"- Holdout：{bh['total_score']} → {ch['total_score']}（避雷率 {bh['trap_avoidance_rate']} → {ch['trap_avoidance_rate']}）\n"
        f"- 未过闸原因：{', '.join(reasons) if reasons else '无'}\n",
        encoding="utf-8",
    )
    inbox_res: Optional[dict[str, Any]] = None
    if deliver:
        try:
            inbox_res = _deliver_inbox(
                cmp_path,
                title=f"autoresearch 裁决 · {label} ({decision})",
                source_key=f"rehearsal://verdict/{label}",
            )
        except Exception as exc:
            inbox_res = {"ok": False, "error": str(exc)}
    return {
        "decision": decision,
        "holdout_verdict": holdout_verdict,
        "reasons": reasons,
        "tsv_path": str(tsv),
        "verdict_path": str(cmp_path),
        "inbox": inbox_res,
    }


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Stop-and-align autoresearch controller.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_base = sub.add_parser("record-baseline")
    p_base.add_argument("--eval-json", required=True)
    p_base.add_argument("--work-root", default="")
    p_base.add_argument("--label", default="baseline")
    p_base.add_argument("--no-deliver", action="store_true")

    p_prop = sub.add_parser("propose-next")
    p_prop.add_argument("--eval-json", required=True)
    p_prop.add_argument("--work-root", default="")
    p_prop.add_argument("--label", default="next_proposal")
    p_prop.add_argument("--no-deliver", action="store_true")

    p_cand = sub.add_parser("evaluate-candidate")
    p_cand.add_argument("--baseline-json", required=True)
    p_cand.add_argument("--candidate-json", required=True)
    p_cand.add_argument("--work-root", default="")
    p_cand.add_argument("--label", required=True)
    p_cand.add_argument("--hypothesis", required=True)
    p_cand.add_argument("--no-deliver", action="store_true")

    args = ap.parse_args(argv)
    work_root = resolve_work_root(args.work_root or None)

    if args.cmd == "record-baseline":
        ev = json.loads(Path(args.eval_json).read_text(encoding="utf-8"))
        out = record_baseline(ev, work_root=work_root, label=args.label, deliver=not args.no_deliver)
    elif args.cmd == "propose-next":
        ev = json.loads(Path(args.eval_json).read_text(encoding="utf-8"))
        exp_dir = work_root / "experiments"
        exp_dir.mkdir(parents=True, exist_ok=True)
        prop_path = exp_dir / f"proposal_{args.label}.md"
        prop_path.write_text(_build_train_proposal(ev, args.label), encoding="utf-8")
        out = {"status": "WAITING_USER_ALIGNMENT", "proposal_path": str(prop_path)}
    else:
        be = json.loads(Path(args.baseline_json).read_text(encoding="utf-8"))
        ce = json.loads(Path(args.candidate_json).read_text(encoding="utf-8"))
        out = evaluate_candidate(
            be, ce, work_root=work_root, label=args.label, hypothesis=args.hypothesis, deliver=not args.no_deliver
        )

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
