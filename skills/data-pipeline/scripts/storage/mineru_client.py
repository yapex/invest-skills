"""Lightweight HTTP client for local unified mineru_service (trust_env=False, pytest-isolated)."""

from __future__ import annotations

import html
import os
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Sequence

import httpx

DEFAULT_MINERU_URL = "http://127.0.0.1:8792"

# Test hook: unit tests may monkeypatch this to inject an httpx.MockTransport without touching live :8792.
_DEFAULT_TRANSPORT: httpx.BaseTransport | None = None

_HTML_TABLE_RE = re.compile(r"<table\b[^>]*>(.*?)</table>", re.IGNORECASE | re.DOTALL)
_HTML_TR_RE = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.IGNORECASE | re.DOTALL)
_HTML_CELL_RE = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MD_SEP_ROW_RE = re.compile(r"^\|\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+")
_MD_IMG_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_INLINE_WS_RE = re.compile(r"[ \t]+")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


def resolve_mineru_url(base_url: str | None = None) -> str:
    raw = (base_url or os.environ.get("MINERU_SERVICE_URL") or DEFAULT_MINERU_URL).strip()
    return raw.rstrip("/")


def is_mineru_enabled(
    *,
    base_url: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> bool:
    """Return True when mineru_service should be attempted.

    Disabled automatically under pytest unless MINERU_SERVICE_ENABLED=1, an explicit
    base_url, or an injected transport is provided.
    """
    flag = os.environ.get("MINERU_SERVICE_ENABLED", "").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    if transport is not None or _DEFAULT_TRANSPORT is not None or base_url:
        return True
    if flag in ("1", "true", "yes", "on"):
        return True
    if "PYTEST_CURRENT_TEST" in os.environ:
        return False
    return True


def join_pages_markdown(pages: Sequence[dict[str, Any]], fallback_md: str = "") -> str:
    """Join per-page Markdown with stable `<!-- page: N -->` markers for fast downstream slicing."""
    parts: list[str] = []
    for p in pages:
        pno = p.get("page_number")
        md = str(p.get("markdown") or "").strip()
        if pno is not None:
            if md:
                parts.append(f"<!-- page: {int(pno)} -->\n\n{md}")
            else:
                parts.append(f"<!-- page: {int(pno)} -->")
        elif md:
            parts.append(md)
    if parts:
        return unicodedata.normalize("NFC", "\n\n".join(parts)).strip() + "\n"
    cleaned = unicodedata.normalize("NFC", (fallback_md or "").strip())
    return (cleaned + "\n") if cleaned else ""


def _unwrap_html_table(match: re.Match[str]) -> str:
    rows: list[str] = []
    for tr_m in _HTML_TR_RE.finditer(match.group(1)):
        cells: list[str] = []
        for c_m in _HTML_CELL_RE.finditer(tr_m.group(1)):
            txt = _HTML_TAG_RE.sub(" ", c_m.group(1))
            txt = html.unescape(txt)
            txt = _INLINE_WS_RE.sub(" ", txt).strip()
            if txt:
                cells.append(txt)
        if cells:
            rows.append(" ".join(cells))
    return ("\n" + "\n".join(rows) + "\n") if rows else "\n"


def markdown_to_plain_text(md_text: str) -> str:
    """Project Markdown (incl. HTML/pipe tables) into clean line-oriented plain text."""
    if not md_text:
        return ""
    out = unicodedata.normalize("NFC", md_text).replace("\r\n", "\n").replace("\r", "\n")
    out = _MD_IMG_RE.sub("", out)
    out = _HTML_TABLE_RE.sub(_unwrap_html_table, out)
    out_lines: list[str] = []
    for raw in out.splitlines():
        s = raw.strip()
        if not s:
            out_lines.append("")
            continue
        if s.startswith("<!--") and s.endswith("-->"):
            continue
        if _MD_SEP_ROW_RE.match(s):
            continue
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 2:
            cells = [c.strip() for c in s.strip("|").split("|")]
            joined = " ".join(c for c in cells if c)
            if joined:
                out_lines.append(_INLINE_WS_RE.sub(" ", joined))
            continue
        s = _MD_HEADING_RE.sub("", s)
        s = html.unescape(_HTML_TAG_RE.sub(" ", s))
        s = _INLINE_WS_RE.sub(" ", s).strip()
        if s:
            out_lines.append(s)
    joined = _MULTI_BLANK_RE.sub("\n\n", "\n".join(out_lines)).strip()
    return (joined + "\n") if joined else ""


def convert_pdf_via_mineru(
    pdf_path: Path,
    *,
    tier: str = "auto",
    priority: str = "normal",
    page_range: str = "",
    timeout: float = 900.0,
    base_url: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> str | None:
    """Convert a local PDF via mineru_service; return page-marked Markdown or None on failure/offline."""
    if not is_mineru_enabled(base_url=base_url, transport=transport):
        return None
    eff_transport = transport if transport is not None else _DEFAULT_TRANSPORT
    url = resolve_mineru_url(base_url)
    payload = {
        "path": str(Path(pdf_path).expanduser().resolve()),
        "tier": tier,
        "page_range": page_range,
        "parse_mode": "auto",
        "priority": priority,
        "include_pages": True,
        "include_blocks": False,
        "image_mode": "strip",
    }
    try:
        with httpx.Client(base_url=url, timeout=timeout, trust_env=False, transport=eff_transport) as cli:
            resp = cli.post("/v1/convert", json=payload)
            if resp.status_code != 200:
                return None
            data = resp.json()
            pages = data.get("pages") or []
            fallback_md = str(data.get("markdown") or "")
            out = join_pages_markdown(pages, fallback_md)
            return out if out.strip() else None
    except Exception:
        return None


def batch_convert_via_mineru(
    pdf_paths: Sequence[Path],
    *,
    tier: str = "auto",
    priority: str = "normal",
    timeout: float = 1800.0,
    poll_interval: float = 0.5,
    base_url: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[Path, str] | None:
    """Submit PDFs to mineru_service POST /v1/jobs and return {path: page_marked_md} for completed items."""
    if not pdf_paths or not is_mineru_enabled(base_url=base_url, transport=transport):
        return None
    eff_transport = transport if transport is not None else _DEFAULT_TRANSPORT
    url = resolve_mineru_url(base_url)
    resolved_map = {str(Path(p).expanduser().resolve()): Path(p) for p in pdf_paths}
    items = [
        {
            "path": rp,
            "tier": tier,
            "page_range": "all",
            "parse_mode": "auto",
            "priority": priority,
            "include_pages": True,
            "include_blocks": False,
            "image_mode": "strip",
        }
        for rp in resolved_map
    ]
    try:
        with httpx.Client(base_url=url, timeout=min(timeout, 60.0), trust_env=False, transport=eff_transport) as cli:
            create_resp = cli.post("/v1/jobs", json={"items": items})
            if create_resp.status_code not in (200, 202):
                return None
            job_id = create_resp.json().get("job_id")
            if not job_id:
                return None

            deadline = time.monotonic() + timeout
            while True:
                st_resp = cli.get(f"/v1/jobs/{job_id}")
                if st_resp.status_code != 200:
                    return None
                state = st_resp.json()
                status = state.get("status")
                if status in ("completed", "partial", "failed"):
                    out: dict[Path, str] = {}
                    for it in state.get("items") or []:
                        if it.get("status") != "completed" or not isinstance(it.get("result"), dict):
                            continue
                        orig_p = resolved_map.get(str(it.get("path") or ""))
                        if orig_p is None:
                            continue
                        res_obj = it["result"]
                        md = join_pages_markdown(
                            res_obj.get("pages") or [],
                            str(res_obj.get("markdown") or ""),
                        )
                        if md.strip():
                            out[orig_p] = md
                    return out
                if time.monotonic() >= deadline:
                    return None
                time.sleep(poll_interval)
    except Exception:
        return None
