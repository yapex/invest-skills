#!/usr/bin/env python3
"""Business-agnostic report hydrator & cross-ring conflict check CLI (pure stdlib).

Dispatches per-ring `<skills_root>/<skill>/scripts/hydrate_ring.py` via subprocess
while keeping invest-shared free of business-skill imports.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import hydrate_core  # noqa: E402

RING_TO_SKILL: dict[str, str] = {
    "3r": "3r-framework",
    "risk-scan": "risk-scan",
    "teardown": "earnings-teardown",
}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Hydrate LLM judgment increment into compliant report & run lint")
    ap.add_argument("--ring", choices=tuple(RING_TO_SKILL), default=None, help="Target ring")
    ap.add_argument("--dossier", default=None, help="Path to dossier.json")
    ap.add_argument("--judgment", default=None, help="Path to LLM judgment (.md or .json)")
    ap.add_argument("--out", default=None, help="Output final report Markdown path")
    ap.add_argument("--precalc-dir", default=None, help="Override precalc directory")
    ap.add_argument("--skills-root", default=None, help="Override skills root directory")
    ap.add_argument("--mode", choices=("local", "cloud"), default="local", help="Lint mode")
    ap.add_argument("--run-lint", action="store_true", help="Run original skill lint gates after hydration")
    ap.add_argument("--append-done", action="store_true", help="Append standalone DONE line at EOF")
    ap.add_argument("--check-cross-ring", action="store_true", help="Check Wave-1/Wave-2 cross-ring conflicts")
    ap.add_argument("--3r-report", dest="r3_report", default=None, help="3R report path for cross-ring check")
    ap.add_argument("--risk-report", default=None, help="Risk-scan report path for cross-ring check")
    ap.add_argument("--teardown-report", default=None, help="Optional teardown report path for cross-ring check")
    ap.add_argument("--json", action="store_true", help="Print JSON payload")
    args = ap.parse_args(argv)

    if args.check_cross_ring:
        if not args.r3_report or not args.risk_report:
            ap.error("--check-cross-ring requires --3r-report and --risk-report")
        res = hydrate_core.check_cross_ring_conflicts(
            Path(args.r3_report).read_text(encoding="utf-8"),
            Path(args.risk_report).read_text(encoding="utf-8"),
            Path(args.teardown_report).read_text(encoding="utf-8") if args.teardown_report else None,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 1 if res["has_blocking_conflict"] else 0

    for req_name in ("ring", "dossier", "judgment", "out"):
        if not getattr(args, req_name):
            ap.error(f"--{req_name} is required")

    sroot = Path(args.skills_root).expanduser().resolve() if args.skills_root else _SCRIPT_DIR.parents[1]
    skill = RING_TO_SKILL[args.ring]
    hydrator = sroot / skill / "scripts" / "hydrate_ring.py"
    if not hydrator.is_file():
        err = {"ok": False, "error": f"missing {hydrator}"}
        print(json.dumps(err, ensure_ascii=False) if args.json else err["error"], file=sys.stderr)
        return 2

    cmd = [
        sys.executable,
        "-B",
        str(hydrator),
        "--dossier",
        str(Path(args.dossier).expanduser().resolve()),
        "--judgment",
        str(Path(args.judgment).expanduser().resolve()),
        "--out",
        str(Path(args.out).expanduser().resolve()),
        "--mode",
        args.mode,
    ]
    if args.precalc_dir:
        cmd.extend(["--precalc-dir", str(Path(args.precalc_dir).expanduser().resolve())])
    if args.run_lint:
        cmd.append("--run-lint")
    if args.append_done:
        cmd.append("--append-done")
    if args.json:
        cmd.append("--json")

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
    )
    if proc.stdout:
        print(proc.stdout.rstrip())
    if proc.stderr:
        print(proc.stderr.rstrip(), file=sys.stderr)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
