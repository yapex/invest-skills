"""Canonical symbol normalization and market metadata helpers."""

from __future__ import annotations

import re

_KNOWN_FX_CODES = {
    "USDCNY",
    "HKDCNY",
    "EURCNY",
    "JPYCNY",
    "CN10Y",
    "US10Y",
}

_CN_PREFIX_RE = re.compile(r"^(sh|sz|bj)[:.\-_]?(\d{6})$", re.IGNORECASE)
_CN_SUFFIX_RE = re.compile(r"^(\d{6})\.(sh|sz|bj|ss)$", re.IGNORECASE)
_HK_PREFIX_RE = re.compile(r"^hk[:.\-_]?(\d{1,5})$", re.IGNORECASE)
_HK_SUFFIX_RE = re.compile(r"^(\d{1,5})\.hk$", re.IGNORECASE)
_US_PREFIX_RE = re.compile(r"^us[:.\-_]?([A-Za-z][A-Za-z0-9.\-]{0,11})$", re.IGNORECASE)
_US_SUFFIX_RE = re.compile(r"^([A-Za-z][A-Za-z0-9.\-]{0,11})\.us$", re.IGNORECASE)
_FX_PREFIX_RE = re.compile(r"^fx[:.\-_]?([A-Za-z0-9/]{4,12})$", re.IGNORECASE)
_US_BARE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9.\-]{0,11}$")


def _infer_cn_prefix(code6: str) -> str:
    if code6.startswith("92"):
        return "bj"
    if code6[0] in ("6", "5", "9"):
        return "sh"
    if code6[0] in ("0", "2", "3"):
        return "sz"
    if code6[0] in ("4", "8"):
        return "bj"
    raise ValueError(f"Cannot infer CN exchange prefix for 6-digit code: {code6!r}")


def canonical_symbol(raw: str) -> str:
    """Normalize a stock or FX/rate symbol to canonical form.

    Examples:
        sh600519 / 600519 / 600519.SH -> sh600519
        sz000858 / 000858.SZ          -> sz000858
        bj430047 / 430047.BJ          -> bj430047
        hk00700 / 700.HK / 00700      -> hk00700
        usAAPL / AAPL / BRK.B         -> usAAPL / usBRK.B
        fxUSDCNY / USDCNY / USD/CNY   -> fxUSDCNY
    """
    if not isinstance(raw, str):
        raise ValueError(f"Symbol must be a string, got {type(raw).__name__}")
    text = raw.strip()
    if not text:
        raise ValueError("Symbol cannot be empty")

    # Explicit FX prefix
    m = _FX_PREFIX_RE.match(text)
    if m:
        code = m.group(1).replace("/", "").upper()
        if not code:
            raise ValueError(f"Invalid FX symbol: {raw!r}")
        return f"fx{code}"

    # Bare FX / rate alias (e.g., USDCNY, USD/CNY, CN10Y, US10Y)
    cleaned_fx = text.replace("/", "").upper()
    if cleaned_fx in _KNOWN_FX_CODES:
        return f"fx{cleaned_fx}"

    # CN prefix/suffix
    m = _CN_PREFIX_RE.match(text)
    if m:
        return f"{m.group(1).lower()}{m.group(2)}"

    m = _CN_SUFFIX_RE.match(text)
    if m:
        exch = m.group(2).lower()
        if exch == "ss":
            exch = "sh"
        return f"{exch}{m.group(1)}"

    # HK prefix/suffix
    m = _HK_PREFIX_RE.match(text)
    if m:
        return f"hk{m.group(1).zfill(5)}"

    m = _HK_SUFFIX_RE.match(text)
    if m:
        return f"hk{m.group(1).zfill(5)}"

    # US prefix/suffix
    m = _US_PREFIX_RE.match(text)
    if m:
        return f"us{m.group(1).upper()}"

    m = _US_SUFFIX_RE.match(text)
    if m:
        return f"us{m.group(1).upper()}"

    # Bare 6-digit CN code
    if text.isdigit() and len(text) == 6:
        return f"{_infer_cn_prefix(text)}{text}"

    # Bare 4-5 digit HK code
    if text.isdigit() and len(text) in (4, 5):
        return f"hk{text.zfill(5)}"

    # Bare US ticker
    if _US_BARE_RE.match(text):
        return f"us{text.upper()}"

    raise ValueError(f"Unrecognized symbol format: {raw!r}")


def market_code(sym: str) -> str:
    """Return market code: 'cn', 'hk', 'us', or 'fx'."""
    canon = canonical_symbol(sym)
    prefix = canon[:2]
    if prefix in ("sh", "sz", "bj"):
        return "cn"
    if prefix == "hk":
        return "hk"
    if prefix == "us":
        return "us"
    if prefix == "fx":
        return "fx"
    raise ValueError(f"Unsupported canonical symbol prefix: {canon!r}")


def market_zh(sym: str) -> str:
    """Return Chinese market label: 'A股', '港股', '美股', or '外汇利率'."""
    mapping = {
        "cn": "A股",
        "hk": "港股",
        "us": "美股",
        "fx": "外汇利率",
    }
    return mapping[market_code(sym)]


def default_currency(sym: str) -> str:
    """Return ISO-4217 currency code for a symbol."""
    canon = canonical_symbol(sym)
    mkt = market_code(canon)
    if mkt == "cn":
        return "CNY"
    if mkt == "hk":
        return "HKD"
    if mkt == "us":
        return "USD"
    # FX / yield curve symbols
    code = canon[2:]
    if code == "CN10Y":
        return "CNY"
    if code == "US10Y":
        return "USD"
    if len(code) == 6 and code.isalpha():
        return code[3:]
    return "USD"


def bare_code(sym: str) -> str:
    """Return symbol without the 2-letter canonical market prefix."""
    canon = canonical_symbol(sym)
    return canon[2:]
