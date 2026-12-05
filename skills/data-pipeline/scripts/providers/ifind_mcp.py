"""ifind_mcp provider — 同花顺 iFinD 托管 MCP 网关（港美股行情/K 线链尾兜底）。

特性与坑位处理：
- 仅支持港股/美股的 quote 与 kline（仅 fq="none"）
- 凭据取自 PipelineConfig.ifind_api_key
- JSON-RPC over HTTP 调用 global_stock_quotes（直连优先，有代理时失败回退代理）
- 港股代码必须 4 位（0700.HK），美股 {ticker}.O，日期无连字符（YYYYMMDD）
- 列名去括号单位、剔除开盘价与成交量同空的非交易日占位行、中文单位（万/亿/千）解析
- 空结果原地重试一次
"""

from __future__ import annotations

import json
import re
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

from core.config import PipelineConfig, load_config
from core.http_client import http_post_json
from core.protocol import Envelope
from core.symbols import bare_code, canonical_symbol, default_currency, market_code

SERVER = "hexin-ifind-ds-global-stock-mcp"
URL = f"https://api-mcp.51ifind.com:8643/ds-mcp-servers/{SERVER}"
TIMEOUT = 60.0

_UNITS: dict[str, float] = {"万": 1e4, "亿": 1e8, "千": 1e3}
INDICATORS = "开盘价、最高价、最低价、收盘价、成交量"


class _RateLimitError(RuntimeError):
    """Non-retryable rate-limit response (code=4001)."""


def _ths_code(symbol: str) -> str:
    canon = canonical_symbol(symbol)
    mkt = market_code(canon)
    code = bare_code(canon)
    if mkt == "hk":
        return f"{int(code):04d}.HK"
    if mkt == "us":
        return f"{code}.O"
    raise ValueError(f"ifind_mcp 只服务港股/美股: {symbol!r}")


def _num(val: Any) -> Optional[float]:
    if val is None:
        return None
    text = str(val).strip().replace(",", "")
    if not text or text in ("-", "--"):
        return None
    match = re.match(r"^(-?[\d.]+)\s*([万亿千]?)$", text)
    if not match:
        return None
    num = float(match.group(1))
    return num * _UNITS.get(match.group(2), 1.0)


def _clean_key(key: str) -> str:
    return re.sub(r"[（(].*?[)）]", "", str(key)).strip()


def _parse_tables(answer: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    header: Optional[list[str]] = None
    for raw_line in (answer or "").splitlines():
        line = raw_line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if cells and all(set(c) <= set("-: ") for c in cells if c):
            continue
        keys = [_clean_key(c) for c in cells]
        if "日期" in keys:
            header = keys
            continue
        if header and len(cells) == len(header):
            rows.append(dict(zip(header, cells)))
    return rows


def _parse_rpc_response(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        text = raw.lstrip()
        if text.startswith("{"):
            return json.loads(text)
        for line in reversed(raw.splitlines()):
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
    raise RuntimeError("ifind_mcp 响应无法解析")


class IfindMcpProvider:
    """港美股日频行情（不复权）— iFinD 托管 MCP 网关直连。"""

    name = "ifind_mcp"
    limitations = [
        "仅港股/美股行情（不复权日频）",
        "只支持 fq=none（不复权）",
        "不提供财务三表",
    ]

    def __init__(
        self,
        config: Optional[PipelineConfig] = None,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config or load_config()
        self._sleep = sleep_fn
        self.last_error: list[str] = []

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        if domain not in ("quote", "kline"):
            return False
        if domain == "kline":
            fq = str(params.get("fq") or "none").lower()
            if fq != "none":
                return False
        try:
            return market_code(symbol) in ("hk", "us")
        except ValueError:
            return False

    def _post(self, payload: dict[str, Any], token: str, *, use_proxy: bool) -> dict[str, Any]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
        }
        raw = http_post_json(
            URL,
            payload=payload,
            headers=headers,
            timeout=TIMEOUT,
            use_proxy=use_proxy,
            proxy=self.config.proxy if use_proxy else None,
        )
        return _parse_rpc_response(raw)

    def _call_tool(self, tool_name: str, args: dict[str, Any], token: str) -> Optional[dict[str, Any]]:
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "invest-pipeline", "version": "1.0"},
            },
        }
        call_payload = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": args},
        }
        proxy_modes = (False, True) if self.config.proxy else (False,)
        last_exc: Optional[Exception] = None
        for use_proxy in proxy_modes:
            try:
                self._post(init_payload, token, use_proxy=use_proxy)
                resp = self._post(call_payload, token, use_proxy=use_proxy)
                content = (resp.get("result") or {}).get("content") or []
                text = content[0].get("text", "") if content and isinstance(content[0], dict) else ""
                code: Any = None
                try:
                    payload = json.loads(text)
                    code = payload.get("code")
                    data = payload.get("data")
                    if isinstance(data, str):
                        raise RuntimeError(f"ifind_mcp 未解析：{data[:120]}")
                    if code == 1 and isinstance(data, dict):
                        return data
                except (ValueError, TypeError):
                    pass
                if code == 4001:
                    raise _RateLimitError("ifind_mcp 限流 4001：请求过于频繁")
                return None
            except _RateLimitError:
                raise
            except Exception as exc:
                last_exc = exc
        raise RuntimeError(f"ifind_mcp 调用失败: {type(last_exc).__name__}: {last_exc}")

    @staticmethod
    def _rows_to_bars(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
        bars: list[dict[str, Any]] = []
        for r in rows:
            d = str(r.get("日期") or "").strip()
            if len(d) != 8 or not d.isdigit():
                continue
            close = _num(r.get("收盘价"))
            open_ = _num(r.get("开盘价"))
            vol = _num(r.get("成交量"))
            if close is None:
                continue
            # 剔除开盘价与成交量同空的非交易日占位行
            if open_ is None and vol is None:
                continue
            bars.append(
                {
                    "date": f"{d[:4]}-{d[4:6]}-{d[6:]}",
                    "open": open_,
                    "high": _num(r.get("最高价")),
                    "low": _num(r.get("最低价")),
                    "last": close,
                    "volume": vol,
                }
            )
        bars.sort(key=lambda b: b["date"])
        return bars

    def _series(self, symbol: str, start: date, end: date) -> list[dict[str, Any]]:
        token = self.config.ifind_api_key
        if not token:
            raise RuntimeError("ifind_mcp 凭据缺失（MCP_HEXIN_IFIND_GLOBAL_STOCK_API_KEY）")
        code = _ths_code(symbol)
        query = f"{code}{start.strftime('%Y%m%d')}至{end.strftime('%Y%m%d')}的{INDICATORS}"
        bars: list[dict[str, Any]] = []
        # 空结果原地重试一次
        for attempt in range(2):
            data = self._call_tool("global_stock_quotes", {"query": query}, token)
            if data:
                bars = self._rows_to_bars(_parse_tables(str(data.get("answer") or "")))
            if bars or attempt == 1:
                break
            self._sleep(3.0)
        return bars

    def fetch_kline(self, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        fq = str(params.get("fq") or "none").lower()
        if fq != "none":
            raise NotImplementedError(f"ifind_mcp kline only supports fq='none', got {fq!r}")
        limit = int(params.get("limit") or 250)
        start_s = params.get("start")
        end_s = params.get("end")
        end_dt = datetime.strptime(str(end_s), "%Y-%m-%d").date() if end_s else date.today()
        if start_s:
            start_dt = datetime.strptime(str(start_s), "%Y-%m-%d").date()
        else:
            start_dt = end_dt - timedelta(days=int(max(limit * 2.2, 40)))

        bars = self._series(canon, start_dt, end_dt)
        if start_s:
            bars = [b for b in bars if start_dt.isoformat() <= b["date"] <= end_dt.isoformat()]
        if not bars:
            raise RuntimeError(f"ifind_mcp kline returned empty for {canon}")
        if not start_s and limit:
            bars = bars[-limit:]
        bars.reverse()
        return Envelope(
            domain="kline",
            symbol=canon,
            provider=self.name,
            data={"bars": bars},
            as_of=bars[0]["date"],
            ccy=default_currency(canon),
            notes=["同花顺 iFinD 网关（global_stock_quotes）日K，不复权；非交易日占位行已剔除"],
        )

    def fetch_quote(self, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        end_dt = date.today()
        bars = self._series(canon, end_dt - timedelta(days=12), end_dt)
        if not bars:
            raise RuntimeError(f"ifind_mcp quote returned empty for {canon}")
        cur = bars[-1]
        prev = bars[-2] if len(bars) > 1 else None
        change_pct = (
            round((cur["last"] / prev["last"] - 1.0) * 100.0, 4)
            if prev and prev["last"]
            else None
        )
        return Envelope(
            domain="quote",
            symbol=canon,
            provider=self.name,
            data={
                "price": cur["last"],
                "prev_close": prev["last"] if prev else None,
                "open": cur["open"],
                "high": cur["high"],
                "low": cur["low"],
                "change_pct": change_pct,
                "volume": cur["volume"],
                "date": cur["date"],
            },
            as_of=cur["date"],
            ccy=default_currency(canon),
            notes=["同花顺 iFinD 网关收盘价口径（最近交易日，非实时）"],
        )

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        self.last_error = []
        canon = canonical_symbol(symbol)
        if not self.supports(domain, canon, **params):
            raise NotImplementedError(
                f"ifind_mcp does not support domain={domain!r}, symbol={canon!r}"
            )
        try:
            if domain == "kline":
                return self.fetch_kline(canon, **params)
            if domain == "quote":
                return self.fetch_quote(canon, **params)
        except Exception as exc:
            self.last_error = [str(exc)[:200]]
            raise
        raise NotImplementedError(f"ifind_mcp unsupported domain={domain!r}")
