"""sina_us_kline provider — 新浪美股不复权全历史日线直连。

特性：
- 直连新浪美股 JSONP 接口（use_proxy=False）
- 仅服务美股 fq="none"（不复权真实成交价）；请求 qfq/hfq 时 supports() 返回 False 让位给 westock
- 支持 start / end / limit 过滤，输出倒序 bars（最新在前）
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from core.config import PipelineConfig
from core.http_client import http_get
from core.protocol import Envelope
from core.symbols import bare_code, canonical_symbol, market_code

TIMEOUT = 30.0
BASE_URL = (
    "https://stock.finance.sina.com.cn/usstock/api/jsonp_v2.php/"
    "var%20_X_/US_MinKService.getDailyK"
)


def _parse_jsonp(raw: str) -> list[dict[str, Any]]:
    if not raw:
        return []
    match = re.search(r"(\[\s*\{.*\}\s*\])", raw, re.S)
    if not match:
        return []
    try:
        items = json.loads(match.group(1))
    except ValueError:
        return []
    out: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict) or not it.get("d") or it.get("c") in (None, ""):
            continue
        try:
            out.append(
                {
                    "date": str(it["d"])[:10],
                    "open": float(it["o"]),
                    "last": float(it["c"]),
                    "high": float(it["h"]),
                    "low": float(it["l"]),
                    "volume": float(it.get("v") or 0),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return out


class SinaUsKline:
    """新浪美股不复权日线直连。"""

    name = "sina_us_kline"
    limitations = [
        "仅支持美股不复权(fq=none)日线",
        "不复权真实成交价，跨拆股日做回撤/分位须另做拆股修正",
    ]

    def __init__(self, config: Optional[PipelineConfig] = None) -> None:
        self.config = config

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        if domain != "kline":
            return False
        fq = str(params.get("fq") or "none").lower()
        if fq not in ("none", ""):
            return False
        try:
            return market_code(symbol) == "us"
        except ValueError:
            return False

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        if not self.supports(domain, canon, **params):
            raise NotImplementedError(
                f"sina_us_kline does not support domain={domain!r}, symbol={canon!r}"
            )

        ticker = bare_code(canon)
        raw = http_get(
            BASE_URL,
            params={"symbol": ticker, "___qn": "3"},
            headers={"Referer": "https://finance.sina.com.cn/"},
            timeout=TIMEOUT,
            use_proxy=False,
        )
        rows = _parse_jsonp(raw)
        if not rows:
            raise RuntimeError(f"sina_us_kline returned empty for {canon}")

        start = params.get("start")
        end = params.get("end")
        limit = int(params.get("limit") or 250)
        if start:
            rows = [r for r in rows if r["date"] >= str(start)]
        if end:
            rows = [r for r in rows if r["date"] <= str(end)]
        if not rows:
            raise RuntimeError(f"sina_us_kline has no bars in range for {canon}")

        seen: set[str] = set()
        uniq: list[dict[str, Any]] = []
        for r in reversed(rows):
            if r["date"] in seen:
                continue
            seen.add(r["date"])
            uniq.append(r)
        if limit and not start:
            uniq = uniq[:limit]
        if not uniq:
            raise RuntimeError(f"sina_us_kline produced empty bars for {canon}")

        return Envelope(
            domain="kline",
            symbol=canon,
            provider=self.name,
            data={"bars": uniq},
            as_of=uniq[0]["date"],
            ccy="USD",
            notes=["新浪美股日线直连，不复权(真实成交价)；跨拆股日做回撤/分位须另做拆股修正"],
        )
