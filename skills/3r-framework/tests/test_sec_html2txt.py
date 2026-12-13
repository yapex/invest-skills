"""Tests for sec_html2txt.py skipping inline XBRL hidden blocks and hidden styles."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "sec_html2txt.py"


def test_sec_html2txt_skips_inline_xbrl_hidden_and_display_none(tmp_path: Path) -> None:
    src = tmp_path / "sample_10q.html"
    dst = tmp_path / "sample_10q.txt"
    junk = " ".join(["xbrl-hidden-junk"] * 500)
    src.write_text(
        "<html><body>"
        f"<ix:header><ix:hidden><ix:nonNumeric>{junk}</ix:nonNumeric></ix:hidden>"
        "<ix:resources><xbrli:context id='c1'>ctx</xbrli:context></ix:resources>"
        "<ix:references>ref</ix:references></ix:header>"
        f'<div style="DISPLAY: NONE; color: black">{junk}</div>'
        '<p style="visibility: hidden">hidden-paragraph</p>'
        "<style>.hidden { display: none; }</style>"
        "<script>var secret = 1;</script>"
        "<h1>Consolidated Statements of Income</h1>"
        "<p>Revenues: $102,300 million</p>"
        "</body></html>",
        encoding="utf-8",
    )

    proc = subprocess.run(
        [sys.executable, str(SCRIPT), str(src), str(dst)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    out = dst.read_text(encoding="utf-8")
    lines = out.splitlines()
    assert lines[0].startswith("L1 ")
    assert len(lines[0]) < 200
    assert "xbrl-hidden-junk" not in out
    assert "hidden-paragraph" not in out
    assert "Consolidated Statements of Income" in out
    assert "Revenues: $102,300 million" in out
