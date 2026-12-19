"""IR materials local store: directory resolution, PDF/HTML to TXT conversion, and discovery."""

from __future__ import annotations

import html
from html.parser import HTMLParser
import os
import re
import threading
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Optional, Sequence

import httpx
import html2text
import pymupdf

from core.io_utils import atomic_write_text
from core.symbols import bare_code, canonical_symbol
from storage.mineru_client import (
    batch_convert_via_mineru,
    convert_pdf_via_mineru,
    is_mineru_enabled,
    markdown_to_plain_text,
)

_FILING_EXTS = frozenset({".pdf", ".md", ".txt", ".html", ".htm"})
_TRANSCRIPT_EXTS = frozenset({".txt", ".md", ".pdf", ".html", ".htm"})
_PAGE_MARKER_RE = re.compile(r"<!--\s*page:\s*(\d+)\s*-->", re.IGNORECASE)


def _effective_non_ws_chars(text: str) -> int:
    """Count non-whitespace characters excluding synthetic `<!-- page: N -->` markers."""
    stripped = _PAGE_MARKER_RE.sub("", text or "")
    return len("".join(stripped.split()))


def _mineru_md_meets_thresholds(md_text: str, *, min_pages: int, min_chars: int) -> bool:
    if not md_text:
        return False
    if _effective_non_ws_chars(md_text) < min_chars:
        return False
    markers = _PAGE_MARKER_RE.findall(md_text)
    if markers and len(markers) < min_pages:
        return False
    return True

_VOID_HTML_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
_HIDDEN_XBRL_TAGS = frozenset({
    "script", "style", "ix:header", "ix:hidden", "ix:resources", "ix:references",
})
_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.IGNORECASE
)
_DUP_FILING_RE = re.compile(
    r"^([A-Za-z0-9._-]+?)_.*_(\d{4}(?:-\d{2}-\d{2})?)_(10q|an|hb|q[1-4]|ir|ar)\.(md|txt|html|htm|pdf)$",
    re.IGNORECASE,
)


class _HiddenXbrlStripper(HTMLParser):
    """Strip inline XBRL hidden blocks, scripts/styles, and display:none/visibility:hidden elements."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self._skip_stack: list[str] = []

    def _should_skip(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> bool:
        t = tag.lower()
        if t in _HIDDEN_XBRL_TAGS:
            return True
        for k, v in attrs:
            if (k or "").lower() == "style" and v and _HIDDEN_STYLE_RE.search(v):
                return True
        return False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if self._skip_stack:
            if t not in _VOID_HTML_TAGS:
                self._skip_stack.append(t)
            return
        if self._should_skip(t, attrs):
            if t not in _VOID_HTML_TAGS:
                self._skip_stack.append(t)
            return
        attr_parts = []
        for k, v in attrs:
            if v is None:
                attr_parts.append(k)
            else:
                attr_parts.append(f'{k}="{html.escape(v, quote=True)}"')
        attr_str = (" " + " ".join(attr_parts)) if attr_parts else ""
        self.parts.append(f"<{tag}{attr_str}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if self._skip_stack or self._should_skip(tag.lower(), attrs):
            return
        attr_parts = []
        for k, v in attrs:
            if v is None:
                attr_parts.append(k)
            else:
                attr_parts.append(f'{k}="{html.escape(v, quote=True)}"')
        attr_str = (" " + " ".join(attr_parts)) if attr_parts else ""
        self.parts.append(f"<{tag}{attr_str}/>")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._skip_stack:
            if t == self._skip_stack[-1]:
                self._skip_stack.pop()
            elif t in self._skip_stack:
                while self._skip_stack and self._skip_stack[-1] != t:
                    self._skip_stack.pop()
                if self._skip_stack:
                    self._skip_stack.pop()
            return
        self.parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self._skip_stack:
            self.parts.append(data)

    def handle_entityref(self, name: str) -> None:
        if not self._skip_stack:
            self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if not self._skip_stack:
            self.parts.append(f"&#{name};")

    def handle_decl(self, decl: str) -> None:
        if not self._skip_stack:
            self.parts.append(f"<!{decl}>")


def strip_hidden_xbrl_html(html_text: str) -> str:
    """Remove <ix:header>/<ix:hidden>, script/style, and display:none elements from SEC HTML."""
    if not html_text:
        return html_text
    parser = _HiddenXbrlStripper()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        return html_text
    cleaned = "".join(parser.parts)
    return cleaned if cleaned.strip() else html_text


def _cleanliness_score(path: Path) -> tuple[int, int, int, str]:
    """Lower tuple is cleaner (prefers line1 < 5000 chars and compact lines)."""
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            head_lines = [f.readline() for _ in range(10)]
        first_len = len(head_lines[0].rstrip("\r\n")) if head_lines else 0
        max_head = max((len(ln.rstrip("\r\n")) for ln in head_lines), default=0)
        return (
            1 if first_len >= 5000 else 0,
            1 if max_head >= 5000 else 0,
            first_len,
            path.name,
        )
    except OSError:
        return (2, 2, 10**9, path.name)


def deduplicate_filing_paths(paths: Sequence[Path]) -> list[Path]:
    """Deduplicate duplicate same-(ticker, stamp, kind, ext) filings, keeping the cleanest version."""
    grouped: dict[tuple[str, str, str, str], list[Path]] = {}
    passthrough: list[Path] = []
    for p in paths:
        m = _DUP_FILING_RE.match(p.name)
        if not m:
            passthrough.append(p)
            continue
        key = (m.group(1).upper(), m.group(2), m.group(3).lower(), m.group(4).lower())
        grouped.setdefault(key, []).append(p)

    selected: list[Path] = list(passthrough)
    for cands in grouped.values():
        if len(cands) == 1:
            selected.append(cands[0])
        else:
            selected.append(min(cands, key=_cleanliness_score))
    selected.sort(key=lambda p: p.as_posix())
    return selected


def _atomic_write_text(path: Path, text: str) -> None:
    atomic_write_text(path, text, newline="\n")


def _read_html_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8", "gb18030", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_pdf_to_txt(
    src: Path,
    dst: Path,
    *,
    min_pages: int = 1,
    min_chars: int = 50,
) -> Path:
    if not src.is_file():
        raise FileNotFoundError(f"PDF file not found: {src}")

    pages_text: list[str] = []
    with pymupdf.open(src) as doc:
        page_count = len(doc)
        if page_count < min_pages:
            raise ValueError(
                f"PDF {src.name} has {page_count} page(s), below min_pages={min_pages}"
            )
        for idx in range(page_count):
            page = doc.load_page(idx)
            text = page.get_text("text") or ""
            pages_text.append(text.strip())

    combined = "\n\n".join(p for p in pages_text if p)
    non_ws_chars = len("".join(combined.split()))
    if non_ws_chars < min_chars:
        raise ValueError(
            f"PDF {src.name} extracted only {non_ws_chars} non-whitespace char(s) "
            f"(min_chars={min_chars}); likely scanned or blank PDF"
        )

    _atomic_write_text(dst, combined + "\n")
    return dst


def _extract_pdf_to_md_pymupdf(
    src: Path,
    dst: Path,
    *,
    min_pages: int = 1,
    min_chars: int = 50,
) -> Path:
    if not src.is_file():
        raise FileNotFoundError(f"PDF file not found: {src}")

    parts: list[str] = []
    with pymupdf.open(src) as doc:
        page_count = len(doc)
        if page_count < min_pages:
            raise ValueError(
                f"PDF {src.name} has {page_count} page(s), below min_pages={min_pages}"
            )
        for idx in range(page_count):
            text = (doc.load_page(idx).get_text("text") or "").strip()
            if text:
                parts.append(f"<!-- page: {idx + 1} -->\n\n{text}")
            else:
                parts.append(f"<!-- page: {idx + 1} -->")

    combined = "\n\n".join(parts)
    non_ws_chars = _effective_non_ws_chars(combined)
    if non_ws_chars < min_chars:
        raise ValueError(
            f"PDF {src.name} extracted only {non_ws_chars} non-whitespace char(s) "
            f"(min_chars={min_chars}); likely scanned or blank PDF"
        )
    _atomic_write_text(dst, combined + "\n")
    return dst


def _convert_one_pdf(
    args: tuple[str, Optional[str], int, int],
) -> tuple[str, str]:
    """Module-level worker for ProcessPoolExecutor PDF-to-TXT conversion."""
    pdf_path_str, txt_path_str, min_pages, min_chars = args
    src = Path(pdf_path_str)
    dst = Path(txt_path_str) if txt_path_str is not None else src.with_suffix(".txt")
    out = _extract_pdf_to_txt(src, dst, min_pages=min_pages, min_chars=min_chars)
    return str(src), str(out)


class IrMaterialsStore:
    """Manage local IR filings and transcripts under a configurable root directory."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).expanduser()

    def company_dir(self, symbol: str) -> Path:
        """Company directory: canonical (`sh600519` / `hk00700` / `usAAPL`), legacy bare dir respected.

        New downloads must land in the canonical directory so that one symbol never ends up
        split across `600519/` and `sh600519/`; a pre-existing bare-code directory (older
        archives) is still read in place.
        """
        canon = canonical_symbol(symbol)
        code = bare_code(canon)
        bare_dir = self.root / code
        canon_dir = self.root / canon
        if bare_dir.is_dir() and not canon_dir.is_dir():
            return bare_dir
        return canon_dir

    def transcript_dir(self, symbol: str) -> Path:
        return self.company_dir(symbol) / "transcripts"

    def pdf_to_md(
        self,
        pdf_path: Path | str,
        md_path: Optional[Path | str] = None,
        *,
        tier: str = "auto",
        min_pages: int = 1,
        min_chars: int = 50,
        base_url: Optional[str] = None,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> Path:
        """Convert PDF to page-marked Markdown via mineru_service, falling back to PyMuPDF."""
        src = Path(pdf_path)
        dst = Path(md_path) if md_path is not None else src.with_suffix(".md")
        if not src.is_file():
            raise FileNotFoundError(f"PDF file not found: {src}")

        md_text = convert_pdf_via_mineru(
            src,
            tier=tier,
            priority="normal",
            base_url=base_url,
            transport=transport,
        )
        if md_text is not None and _mineru_md_meets_thresholds(md_text, min_pages=min_pages, min_chars=min_chars):
            _atomic_write_text(dst, md_text)
            return dst

        return _extract_pdf_to_md_pymupdf(src, dst, min_pages=min_pages, min_chars=min_chars)

    def batch_pdf_to_md(
        self,
        pdf_paths: Sequence[Path | str],
        *,
        tier: str = "auto",
        max_workers: Optional[int] = None,
        min_pages: int = 1,
        min_chars: int = 50,
        base_url: Optional[str] = None,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> dict[Path, Path | Exception]:
        """Batch-convert PDFs to sibling .md via mineru_service /v1/jobs, falling back per file to PyMuPDF."""
        paths = [Path(p) for p in pdf_paths]
        if not paths:
            return {}

        results: dict[Path, Path | Exception] = {}
        pending: list[Path] = []

        if is_mineru_enabled(base_url=base_url, transport=transport):
            mineru_out = batch_convert_via_mineru(
                paths,
                tier=tier,
                priority="normal",
                base_url=base_url,
                transport=transport,
            )
            if mineru_out is not None:
                for p in paths:
                    md_text = mineru_out.get(p)
                    if md_text and _mineru_md_meets_thresholds(md_text, min_pages=min_pages, min_chars=min_chars):
                        dst = p.with_suffix(".md")
                        try:
                            _atomic_write_text(dst, md_text)
                            results[p] = dst
                        except Exception as exc:
                            results[p] = exc
                    else:
                        pending.append(p)
            else:
                pending = list(paths)
        else:
            pending = list(paths)

        for p in pending:
            try:
                results[p] = _extract_pdf_to_md_pymupdf(p, p.with_suffix(".md"), min_pages=min_pages, min_chars=min_chars)
            except Exception as exc:
                results[p] = exc
        return results

    def pdf_to_txt(
        self,
        pdf_path: Path | str,
        txt_path: Optional[Path | str] = None,
        *,
        min_pages: int = 1,
        min_chars: int = 50,
    ) -> Path:
        """Convert PDF; prefers mineru_service (.md-first) when enabled, else PyMuPDF .txt."""
        src = Path(pdf_path)
        if is_mineru_enabled():
            md_text = convert_pdf_via_mineru(src, tier="auto", priority="normal")
            if md_text is not None and _mineru_md_meets_thresholds(md_text, min_pages=min_pages, min_chars=min_chars):
                md_dst = src.with_suffix(".md")
                _atomic_write_text(md_dst, md_text)
                if txt_path is not None and Path(txt_path).suffix.lower() == ".txt":
                    _atomic_write_text(Path(txt_path), markdown_to_plain_text(md_text))
                    return Path(txt_path)
                return md_dst

        dst = Path(txt_path) if txt_path is not None else src.with_suffix(".txt")
        return _extract_pdf_to_txt(src, dst, min_pages=min_pages, min_chars=min_chars)

    def batch_pdf_to_txt(
        self,
        pdf_paths: Sequence[Path | str],
        *,
        max_workers: Optional[int] = None,
        min_pages: int = 1,
        min_chars: int = 50,
    ) -> dict[Path, Path | Exception]:
        """Convert multiple PDFs; uses mineru_service (.md-first) when enabled, else parallel PyMuPDF .txt."""
        paths = [Path(p) for p in pdf_paths]
        if not paths:
            return {}

        if is_mineru_enabled():
            mineru_out = batch_convert_via_mineru(paths, tier="auto", priority="normal")
            if mineru_out is not None:
                results: dict[Path, Path | Exception] = {}
                fallback_paths: list[Path] = []
                for p in paths:
                    md_text = mineru_out.get(p)
                    if md_text and _mineru_md_meets_thresholds(md_text, min_pages=min_pages, min_chars=min_chars):
                        dst = p.with_suffix(".md")
                        try:
                            _atomic_write_text(dst, md_text)
                            results[p] = dst
                        except Exception as exc:
                            results[p] = exc
                    else:
                        fallback_paths.append(p)
                if not fallback_paths:
                    return results
                for p in fallback_paths:
                    try:
                        results[p] = _extract_pdf_to_txt(
                            p, p.with_suffix(".txt"), min_pages=min_pages, min_chars=min_chars
                        )
                    except Exception as exc:
                        results[p] = exc
                return results

        results = {}
        if len(paths) == 1:
            p = paths[0]
            try:
                results[p] = _extract_pdf_to_txt(
                    p, p.with_suffix(".txt"), min_pages=min_pages, min_chars=min_chars
                )
            except Exception as exc:
                results[p] = exc
            return results

        workers = max_workers if max_workers is not None else min(len(paths), os.cpu_count() or 1)
        workers = max(1, workers)
        try:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                fut_map = {
                    pool.submit(_convert_one_pdf, (str(p), None, min_pages, min_chars)): p
                    for p in paths
                }
                for fut, p in fut_map.items():
                    try:
                        _, dst_str = fut.result()
                        results[p] = Path(dst_str)
                    except Exception as exc:
                        results[p] = exc
        except (OSError, RuntimeError, PermissionError):
            for p in paths:
                if p in results:
                    continue
                try:
                    results[p] = _extract_pdf_to_txt(
                        p, p.with_suffix(".txt"), min_pages=min_pages, min_chars=min_chars
                    )
                except Exception as exc:
                    results[p] = exc
        return results

    def html_to_txt(
        self,
        html_path: Path | str,
        txt_path: Optional[Path | str] = None,
    ) -> Path:
        """Convert HTML filing/transcript into clean plain text via html2text and write atomically."""
        src = Path(html_path)
        if not src.is_file():
            raise FileNotFoundError(f"HTML file not found: {src}")

        dst = Path(txt_path) if txt_path is not None else src.with_suffix(".txt")
        html_content = strip_hidden_xbrl_html(_read_html_text(src))

        converter = html2text.HTML2Text()
        converter.ignore_links = True
        converter.ignore_images = True
        converter.ignore_emphasis = False
        converter.body_width = 0

        raw_txt = converter.handle(html_content)
        lines = [line.rstrip() for line in raw_txt.splitlines()]
        cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"

        _atomic_write_text(dst, cleaned)
        return dst

    def find_filings(
        self,
        symbol: str,
        *,
        year: Optional[int | str] = None,
        kind: Optional[str] = None,
    ) -> list[Path]:
        """Find filing files for a symbol (excluding transcripts/), optionally filtered by year and kind."""
        cdir = self.company_dir(symbol)
        if not cdir.is_dir():
            return []

        year_str = str(year).strip() if year is not None else None
        kind_lower = kind.strip().lower() if kind is not None and kind.strip() else None

        matches: list[Path] = []
        for path in cdir.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(cdir)
            if rel.parts and rel.parts[0].lower() == "transcripts":
                continue
            if path.suffix.lower() not in _FILING_EXTS:
                continue
            rel_str = rel.as_posix()
            if year_str and year_str not in rel_str:
                continue
            if kind_lower and kind_lower not in rel_str.lower():
                continue
            matches.append(path)

        matches.sort(key=lambda p: p.as_posix())
        return matches

    def deduplicate_filing_paths(self, paths: Sequence[Path]) -> list[Path]:
        """Deduplicate same-(ticker, period, kind, ext) filings, preferring clean non-XBRL-blob files."""
        return deduplicate_filing_paths(paths)

    def find_transcripts(
        self,
        symbol: str,
        *,
        period: Optional[str] = None,
    ) -> list[Path]:
        """Find transcript files for a symbol, optionally filtered by period substring."""
        tdir = self.transcript_dir(symbol)
        if not tdir.is_dir():
            return []

        period_lower = period.strip().lower() if period is not None and period.strip() else None
        matches: list[Path] = []
        for path in tdir.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() not in _TRANSCRIPT_EXTS:
                continue
            rel_str = path.relative_to(tdir).as_posix()
            if period_lower and period_lower not in rel_str.lower():
                continue
            matches.append(path)

        matches.sort(key=lambda p: p.as_posix())
        return matches
