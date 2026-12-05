"""quote_direct providers — 腾讯 qt.gtimg.cn (A/H) 与新浪 hq.sinajs.cn (US) 实时行情兜底。

特性与坑位：
- GBK 解码，国内站直连（use_proxy=False）
- 腾讯港股市值取 [44]（[37] 为成交量）
- 新浪美股 36 字段格式：[0]名 [1]现价 [2]涨跌% [4]开 [5]高 [6]低 [12]市值 [13]EPS(TTM) [14]PE(TTM)
"""

from __future__ import annotations

import datetime
import re
from typing import Any, Optional

from core.config import PipelineConfig
from core.http_client import http_get
from core.protocol import Envelope
from core.symbols import bare_code, canonical_symbol, default_currency, market_code

TIMEOUT = 10.0


def _num(val: Any) -> Optional[float]:
    if val in (None, "", "-", "--"):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _parse_tencent_qt(raw: str) -> Optional[dict[str, Any]]:
    match = re.search(r'"([^"]+)"', raw or "")
    if not match:
        return None
    parts = match.group(1).split("~")
    if len(parts) < 50:
        return None
    price = _num(parts[3])
    prev = _num(parts[4])
    if price is None or price <= 0:
        return None
    return {
        "price": price,
        "prev_close": prev,
        "open": _num(parts[5]),
        "high": _num(parts[33]),
        "low": _num(parts[34]),
        "change_pct": round((price / prev - 1.0) * 100.0, 2) if prev else None,
        "pe_ttm": _num(parts[39]),
        "market_cap": _num(parts[44]),
        "name": parts[1],
    }


def _parse_sina_us(raw: str) -> Optional[dict[str, Any]]:
    match = re.search(r'"([^"]+)"', raw or "")
    if not match:
        return None
    parts = match.group(1).split(",")
    if len(parts) < 10:
        return None
    price = _num(parts[1])
    if price is None or price <= 0:
        return None
    return {
        "price": price,
        "change_pct": _num(parts[2]),
        "open": _num(parts[4]),
        "high": _num(parts[5]),
        "low": _num(parts[6]),
        "market_cap": _num(parts[12]) if len(parts) > 12 else None,
        "eps_ttm": _num(parts[13]) if len(parts) > 13 else None,
        "pe_ttm": _num(parts[14]) if len(parts) > 14 else None,
        "name": parts[0],
    }


class TencentQt:
    """腾讯 qt.gtimg.cn 实时行情兜底（A股 / 港股）。"""

    name = "tencent_qt"
    limitations = ["无K线", "仅支持 A股/港股", "港股PB字段不可靠"]

    def __init__(self, config: Optional[PipelineConfig] = None) -> None:
        self.config = config

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        if domain != "quote":
            return False
        try:
            return market_code(symbol) in ("cn", "hk")
        except ValueError:
            return False

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        if not self.supports(domain, canon, **params):
            raise NotImplementedError(
                f"tencent_qt does not support domain={domain!r}, symbol={canon!r}"
            )
        raw = http_get(
            f"https://qt.gtimg.cn/q={canon}",
            headers={"Referer": "https://gu.qq.com"},
            timeout=TIMEOUT,
            use_proxy=False,
            encoding="gbk",
        )
        data = _parse_tencent_qt(raw)
        if not data:
            raise RuntimeError(f"tencent_qt returned empty or invalid quote for {canon}")
        return Envelope(
            domain="quote",
            symbol=canon,
            provider=self.name,
            data=data,
            as_of=datetime.date.today().isoformat(),
            ccy=default_currency(canon),
            notes=["实时行情(腾讯直连)"],
        )


class SinaQuote:
    """新浪 hq.sinajs.cn 实时行情兜底（美股）。"""

    name = "sina"
    limitations = ["无K线", "仅支持美股实时行情"]

    def __init__(self, config: Optional[PipelineConfig] = None) -> None:
        self.config = config

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        if domain != "quote":
            return False
        try:
            return market_code(symbol) == "us"
        except ValueError:
            return False

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        if not self.supports(domain, canon, **params):
            raise NotImplementedError(
                f"sina does not support domain={domain!r}, symbol={canon!r}"
            )
        ticker = bare_code(canon).lower()
        raw = http_get(
            f"https://hq.sinajs.cn/list=gb_{ticker}",
            headers={"Referer": "https://finance.sina.com.cn"},
            timeout=TIMEOUT,
            use_proxy=False,
            encoding="gbk",
        )
        data = _parse_sina_us(raw)
        if not data:
            raise RuntimeError(f"sina returned empty or invalid quote for {canon}")
        return Envelope(
            domain="quote",
            symbol=canon,
            provider=self.name,
            data=data,
            as_of=datetime.date.today().isoformat(),
            ccy="USD",
            notes=["实时行情(新浪美股直连)"],
        )
