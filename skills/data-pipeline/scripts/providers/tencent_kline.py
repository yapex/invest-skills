"""tencent_kline provider — 腾讯 fqkline 直连（A股/港股不复权、前复权、后复权日 K）。

特性：
- 直连 https://web.ifzq.gtimg.cn/appstock/app/fqkline/get（use_proxy=False）
- 支持 A 股与港股（美股裸 ticker 返回残缺序列，supports() 返回 False）
- 单次上限 2000 根，长区间自动按 end 递减翻页
- 输出倒序 bars（最新在前），as_of = bars[0]["date"]
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any, Optional

from core.config import PipelineConfig
from core.http_client import http_get
from core.protocol import Envelope
from core.symbols import canonical_symbol, default_currency, market_code

PERIOD_KEY: dict[str, tuple[str, ...]] = {
    "day": ("day", "qfqday", "hfqday"),
    "week": ("week", "qfqweek", "hfqweek"),
    "month": ("month", "qfqmonth", "hfqmonth"),
}

MAX_COUNT = 2000
MAX_PAGES = 8
TIMEOUT = 30.0
BASE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"


def _parse_bar(raw: list[Any]) -> Optional[dict[str, Any]]:
    if not isinstance(raw, (list, tuple)) or len(raw) < 6:
        return None
    try:
        bar: dict[str, Any] = {
            "date": str(raw[0]),
            "open": float(raw[1]),
            "last": float(raw[2]),
            "high": float(raw[3]),
            "low": float(raw[4]),
            "volume": float(raw[5]),
        }
    except (TypeError, ValueError):
        return None
    if len(raw) > 6 and raw[6] not in (None, ""):
        try:
            bar["amount"] = float(raw[6])
        except (TypeError, ValueError):
            pass
    return bar


class TencentKline:
    """腾讯 fqkline 直连（不复权/前复权/后复权日 K，仅 A/H 股）。"""

    name = "tencent_kline"
    limitations = [
        "腾讯 fqkline 单次上限 2000 根（长区间自动翻页）",
        "仅支持 A股/港股（美股请走 sina_us_kline 或 westock）",
    ]

    def __init__(self, config: Optional[PipelineConfig] = None) -> None:
        self.config = config

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        if domain != "kline":
            return False
        fq = str(params.get("fq") or "none").lower()
        if fq not in ("none", "qfq", "hfq"):
            return False
        period = str(params.get("period") or "day").lower()
        if period not in PERIOD_KEY:
            return False
        try:
            return market_code(symbol) in ("cn", "hk")
        except ValueError:
            return False

    def _fetch_page(
        self,
        symbol: str,
        period: str,
        start: str,
        end: str,
        count: int,
        fq: str,
    ) -> list[Any]:
        fqflag = "" if fq in ("", "none") else fq
        param_str = f"{symbol},{period},{start},{end},{count},{fqflag}"
        raw = http_get(
            BASE_URL,
            params={"param": param_str},
            headers={"Referer": "https://gu.qq.com/"},
            timeout=TIMEOUT,
            use_proxy=False,
        )
        try:
            payload = json.loads(raw)
        except ValueError:
            return []
        data_node = payload.get("data") if isinstance(payload, dict) else None
        node = data_node.get(symbol) if isinstance(data_node, dict) else None
        if not isinstance(node, dict):
            return []
        for key in PERIOD_KEY.get(period, ("day",)):
            rows = node.get(key)
            if isinstance(rows, list) and rows:
                return rows
        return []

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        if not self.supports(domain, canon, **params):
            raise NotImplementedError(
                f"tencent_kline does not support domain={domain!r}, symbol={canon!r}"
            )

        fq = str(params.get("fq") or "none").lower()
        period = str(params.get("period") or "day").lower()
        start = params.get("start")
        end = params.get("end")
        limit = int(params.get("limit") or 250)

        rows: list[Any] = []
        if start and str(start) > "1990-01-01":
            cur_end = str(end or date.today().isoformat())
            start_s = str(start)
            for _ in range(MAX_PAGES):
                page = self._fetch_page(canon, period, start_s, cur_end, MAX_COUNT, fq)
                if not page:
                    break
                rows = page + rows
                first_date = str(page[0][0])
                if len(page) < MAX_COUNT or first_date <= start_s:
                    break
                prev_dt = datetime.strptime(first_date, "%Y-%m-%d").date() - timedelta(days=1)
                cur_end = prev_dt.isoformat()
        else:
            count = min(max(limit, 1), MAX_COUNT)
            rows = self._fetch_page(canon, period, "", str(end or ""), count, fq)

        if not rows:
            raise RuntimeError(f"tencent_kline returned empty for {canon}")

        bars: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_row in reversed(rows):
            bar = _parse_bar(raw_row)
            if bar is None or bar["date"] in seen:
                continue
            if start and bar["date"] < str(start):
                continue
            if end and bar["date"] > str(end):
                continue
            seen.add(bar["date"])
            bars.append(bar)

        if not bars:
            raise RuntimeError(f"tencent_kline produced no valid bars for {canon}")
        if limit and not start:
            bars = bars[:limit]

        fq_label = {"none": "不复权(真实价)", "qfq": "前复权", "hfq": "后复权"}[fq]
        return Envelope(
            domain="kline",
            symbol=canon,
            provider=self.name,
            data={"bars": bars},
            as_of=bars[0]["date"],
            ccy=default_currency(canon),
            notes=[f"腾讯 fqkline 直连，{fq_label}；K线延迟约1个交易日(非实时)"],
        )
