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


def test_check_transcripts_and_h8_reject_cloudflare_403_and_fix_materials_company(tmp_path: Path) -> None:
    # Nested .../AAPL_2026FY/materials/transcripts layout
    tdir = tmp_path / "AAPL_2026FY" / "materials" / "transcripts"
    tdir.mkdir(parents=True)

    cf_file = tdir / "2026Q4_transcript.md"
    cf_file.write_text(
        "# usAAPL 2026Q4 transcript\n"
        "来源: stockanalysis.com\n"
        "URL: https://stockanalysis.com/stocks/aapl/transcripts/q4-2026/\n"
        "拉取日: 2026-12-28\n"
        "层级: L3（单源第三方转写）\n\n"
        "Title: Just a moment...\n"
        "Warning: Target URL returned error 403: Forbidden\n"
        "Performing security verification\n"
        "This website uses a security service to protect against malicious bots.\n",
        encoding="utf-8",
    )

    nav_lines = "\n".join([f"* [Menu {i}](https://finance.yahoo.com/menu/{i})" for i in range(25)])
    yahoo_file = tdir / "2026Q3_transcript.md"
    yahoo_file.write_text(
        "# usAAPL 2026Q3 transcript\n"
        "来源: Yahoo Finance\n"
        "URL: https://finance.yahoo.com/quote/AAPL/q3-2026\n"
        "拉取日: 2026-12-05\n"
        "层级: L3\n\n"
        "Oops, something went wrong\n"
        "Trending Tickers\n"
        f"{nav_lines}\n\n"
        "Good afternoon, welcome to the Apple Q3 fiscal year 2026 earnings conference call.\n"
        "Q&A: Question from analyst.\n",
        encoding="utf-8",
    )

    # 1) check_transcripts JSON: 2026Q4 -> noncompliant, 2026Q3 -> rows with nav noise >= 20, company != "materials"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--transcripts-dir", str(tdir), "--json", "--require", "2026Q4"],
        capture_output=True, text=True,
    )
    assert proc.returncode == 1
    pay = json.loads(proc.stdout)
    assert [r["file"] for r in pay["rows"]] == ["2026Q3_transcript.md"]
    assert pay["rows"][0]["company"] == "AAPL_2026FY"
    assert pay["rows"][0]["nav_noise_lines"] >= 20
    assert len(pay["noncompliant"]) == 1
    assert pay["noncompliant"][0]["file"] == "2026Q4_transcript.md"
    assert pay["noncompliant"][0]["company"] == "AAPL_2026FY"
    assert "拦截页" in pay["noncompliant"][0]["reason"]

    # 2) report_assertions H8 MUST FAIL on Cloudflare 403 main transcript
    sys.path.insert(0, str(SKILL_DIR / "scripts"))
    import report_assertions as ra
    status, desc, _ = ra._check_transcript_archive(
        "# 苹果 2026Q4 拆解\n\n[call 2026Q4 01:23] 管理层表示稳健。\n",
        None,
        str(tdir),
    )
    assert status == "FAIL"
    assert "拦截页" in desc
