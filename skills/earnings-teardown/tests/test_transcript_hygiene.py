"""Tests for transcript period mismatch and leading navigation noise warnings in check_transcripts.py."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "check_transcripts.py"


def test_check_transcripts_flags_period_mismatch_and_nav_noise(tmp_path: Path) -> None:
    tdir = tmp_path / "usGOOGL" / "transcripts"
    tdir.mkdir(parents=True)

    # File named 2026Q4_transcript.md, but body is Q3 2026 and starts with 25 nav noise lines
    nav = "\n".join([f"* [Menu {i}](https://finance.yahoo.com/menu/{i})" for i in range(25)])
    bad_file = tdir / "2026Q4_transcript.md"
    bad_file.write_text(
        "# usGOOGL 2026Q4 transcript\n"
        "来源: Yahoo Finance\n"
        "URL: https://finance.yahoo.com/quote/GOOGL/q3-2026\n"
        "拉取日: 2026-12-13\n"
        "层级: L3\n\n"
        "Title: Alphabet Inc. Q3 2026 Earnings Call Transcript\n"
        "Oops, something went wrong\n"
        "Trending Tickers\n"
        f"{nav}\n\n"
        "Prepared Remarks\n"
        "Q&A: Question from analyst.\n",
        encoding="utf-8",
    )

    good_file = tdir / "2026Q2_transcript.md"
    good_file.write_text(
        "# usGOOGL 2026Q2 transcript\n"
        "来源: stockanalysis\n"
        "URL: https://stockanalysis.com/quote/GOOGL/transcripts/q2-2026\n"
        "拉取日: 2026-12-13\n"
        "层级: L3\n\n"
        "Alphabet Q2 2026 Earnings Call Transcript\n"
        "Prepared Remarks\n"
        "Q&A: Question.\n",
        encoding="utf-8",
    )

    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--transcripts-dir", str(tmp_path), "--company", "usGOOGL", "--json"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    by_file = {r["file"]: r for r in payload["rows"]}

    bad_row = by_file["2026Q4_transcript.md"]
    assert bad_row["body_period"] == "2026Q3"
    assert bad_row["period_mismatch"] is True
    assert bad_row["nav_noise_lines"] >= 25

    good_row = by_file["2026Q2_transcript.md"]
    assert good_row["body_period"] == "2026Q2"
    assert good_row["period_mismatch"] is False
    assert good_row["nav_noise_lines"] == 0
