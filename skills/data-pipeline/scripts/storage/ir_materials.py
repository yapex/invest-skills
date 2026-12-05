"""IR materials local store: directory resolution, PDF/HTML to TXT conversion, and discovery."""

from __future__ import annotations

import os
import re
import threading
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Optional, Sequence

import html2text
import pymupdf

from core.io_utils import atomic_write_text
from core.symbols import bare_code, canonical_symbol

_FILING_EXTS = frozenset({".pdf", ".txt", ".html", ".htm"})
_TRANSCRIPT_EXTS = frozenset({".txt", ".md", ".pdf", ".html", ".htm"})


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

    def pdf_to_txt(
        self,
        pdf_path: Path | str,
        txt_path: Optional[Path | str] = None,
        *,
        min_pages: int = 1,
        min_chars: int = 50,
    ) -> Path:
        """Extract text page-by-page using PyMuPDF, rejecting scanned/blank PDFs, and write UTF-8 atomically."""
        src = Path(pdf_path)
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
        """Convert multiple PDFs to TXT in parallel across CPU cores, falling back to serial on error."""
        paths = [Path(p) for p in pdf_paths]
        if not paths:
            return {}

        results: dict[Path, Path | Exception] = {}
        if len(paths) == 1:
            p = paths[0]
            try:
                results[p] = self.pdf_to_txt(p, min_pages=min_pages, min_chars=min_chars)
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
                    results[p] = self.pdf_to_txt(p, min_pages=min_pages, min_chars=min_chars)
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
        html_content = _read_html_text(src)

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
