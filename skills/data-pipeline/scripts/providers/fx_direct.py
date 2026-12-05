"""fx_direct provider — 汇率（央行中间价优先 + 新浪兜底）与 10Y 无风险利率基准。

支持标的：
- fxUSDCNY / fxHKDCNY / fxEURCNY / fxJPYCNY：中国货币网央行中间价（100JPY 折算 1JPY）-> 新浪外汇兜底
- fxUS10Y：美国财政部每日国债收益率曲线 CSV（单位 %，按 config 决定代理）
- fxCN10Y：中国货币网 10 年期国债到期收益率 JSON（单位 %，直连）
"""

from __future__ import annotations

import csv
import datetime
import io
import json
import re
from typing import Any, Optional

from core.config import PipelineConfig, load_config
from core.http_client import http_get
from core.protocol import Envelope
from core.symbols import bare_code, canonical_symbol, market_code

SUPPORTED_FX = frozenset({"USDCNY", "HKDCNY", "EURCNY", "JPYCNY"})
SUPPORTED_RATES = frozenset({"CN10Y", "US10Y"})

CCPR_URL = "https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/fx/ccpr.json"
CN10Y_URL = (
    "https://www.chinamoney.com.cn/ags/ms/cm-u-bk-currency/"
    "ClsYldCurvHis?lang=CN&reference=1&bondType=CYCC000&termId=1"
)
US_TREASURY_URL_TMPL = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
    "daily-treasury-rates.csv/{year}/all"
    "?type=daily_treasury_yield_curve&field_tdr_date_value={year}&page&_format=csv"
)


def _parse_ccpr(raw: str, pair: str) -> Optional[tuple[float, str]]:
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    last_date = str((payload.get("data") or {}).get("lastDate") or "")[:10]
    target = f"{pair[:3]}/{pair[3:]}"
    for rec in payload.get("records") or []:
        if not isinstance(rec, dict):
            continue
        ename = str(rec.get("vrtEName") or "").replace(" ", "").upper()
        if ename == target or (pair == "JPYCNY" and ename == "100JPY/CNY"):
            try:
                val = float(rec["price"])
            except (KeyError, TypeError, ValueError):
                return None
            if pair == "JPYCNY" and val > 1.0:
                val = round(val / 100.0, 6)
            return val, last_date or datetime.date.today().isoformat()
    return None


def _parse_sina_fx(raw: str, pair: str) -> Optional[tuple[float, str]]:
    if not raw:
        return None
    match = re.search(r'"([^"]+)"', raw)
    if not match:
        return None
    parts = match.group(1).split(",")
    if len(parts) < 9:
        return None
    try:
        rate = float(parts[8] or parts[1])
    except (ValueError, IndexError):
        return None
    dt = ""
    for part in reversed(parts):
        cleaned = part.strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", cleaned):
            dt = cleaned
            break
    return rate, dt or datetime.date.today().isoformat()


def _parse_us_treasury(raw: str) -> Optional[tuple[float, str]]:
    if not raw or "10 Yr" not in raw:
        return None
    reader = csv.DictReader(io.StringIO(raw.strip()))
    parsed: list[tuple[str, float]] = []
    for row in reader:
        if not row.get("10 Yr") or not row.get("Date"):
            continue
        try:
            dt = datetime.datetime.strptime(row["Date"].strip(), "%m/%d/%Y").date().isoformat()
            val = float(row["10 Yr"].strip())
            parsed.append((dt, val))
        except ValueError:
            continue
    if not parsed:
        return None
    parsed.sort(key=lambda x: x[0], reverse=True)
    return parsed[0][1], parsed[0][0]


def _parse_cn10y(raw: str) -> Optional[tuple[float, str]]:
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    for row in payload.get("records") or []:
        if not isinstance(row, dict):
            continue
        try:
            term = float(row.get("yearTermStr", ""))
        except (TypeError, ValueError):
            continue
        if abs(term - 10.0) < 1e-6 and row.get("maturityYieldStr") not in (None, ""):
            try:
                val = float(row["maturityYieldStr"])
            except ValueError:
                return None
            dt = str(
                row.get("newDateValueCN")
                or (payload.get("data") or {}).get("endDateCN")
                or ""
            )[:10]
            return val, dt or datetime.date.today().isoformat()
    return None


class FxDirectProvider:
    """汇率与 10Y 国债收益率基准直连 provider。"""

    name = "fx_direct"
    limitations = [
        "汇率优先中国货币网央行中间价，新浪外汇兜底",
        "US10Y 来自美国财政部官方每日收益率曲线（单位 %）",
        "CN10Y 来自中国货币网国债收益率曲线 CYCC000（单位 %）",
    ]

    def __init__(self, config: Optional[PipelineConfig] = None) -> None:
        self.config = config or load_config()

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        if domain != "fx":
            return False
        try:
            canon = canonical_symbol(symbol)
            if market_code(canon) != "fx":
                return False
            code = bare_code(canon).upper()
        except ValueError:
            return False
        return code in SUPPORTED_FX or code in SUPPORTED_RATES

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        if not self.supports(domain, canon, **params):
            raise NotImplementedError(
                f"fx_direct does not support domain={domain!r}, symbol={canon!r}"
            )
        code = bare_code(canon).upper()

        if code in SUPPORTED_FX:
            res: Optional[tuple[float, str]] = None
            src_note = "中国货币网央行中间价(一手官方)"
            try:
                raw_ccpr = http_get(
                    CCPR_URL,
                    headers={"Referer": "https://www.chinamoney.com.cn/"},
                    timeout=15.0,
                    use_proxy=False,
                )
                res = _parse_ccpr(raw_ccpr, code)
            except Exception:
                res = None

            if res is None:
                s_code = f"fx_s{code.lower()}"
                raw_sina = http_get(
                    f"https://hq.sinajs.cn/list={s_code}",
                    headers={"Referer": "https://finance.sina.com.cn/"},
                    timeout=15.0,
                    use_proxy=False,
                    encoding="gbk",
                )
                res = _parse_sina_fx(raw_sina, code)
                src_note = "新浪外汇兜底(非央行中间价)"

            if res is None:
                raise RuntimeError(f"fx_direct failed to fetch FX rate for {canon}")
            rate, dt = res
            return Envelope(
                domain="fx",
                symbol=canon,
                provider=self.name,
                data={
                    "pair": code,
                    "rate": rate,
                    "base": code[:3],
                    "quote": code[3:],
                    "date": dt,
                },
                as_of=dt,
                ccy=code[3:],
                notes=[src_note],
            )

        if code == "US10Y":
            yr = int(params.get("year") or datetime.date.today().year)
            raw_csv = http_get(
                US_TREASURY_URL_TMPL.format(year=yr),
                timeout=25.0,
                use_proxy=bool(self.config.proxy),
                proxy=self.config.proxy,
            )
            res = _parse_us_treasury(raw_csv)
            if res is None:
                raise RuntimeError("fx_direct failed to parse US10Y Treasury CSV")
            rate, dt = res
            return Envelope(
                domain="fx",
                symbol=canon,
                provider=self.name,
                data={
                    "pair": "US10Y",
                    "rate": rate,
                    "base": "US10Y",
                    "quote": "%",
                    "unit": "%",
                    "date": dt,
                },
                as_of=dt,
                ccy="USD",
                notes=["美国财政部每日 10 年期国债收益率(一手官方，单位 %)"],
            )

        if code == "CN10Y":
            raw_json = http_get(
                CN10Y_URL,
                headers={"Referer": "https://www.chinamoney.com.cn/"},
                timeout=15.0,
                use_proxy=False,
            )
            res = _parse_cn10y(raw_json)
            if res is None:
                raise RuntimeError("fx_direct failed to parse CN10Y yield curve JSON")
            rate, dt = res
            return Envelope(
                domain="fx",
                symbol=canon,
                provider=self.name,
                data={
                    "pair": "CN10Y",
                    "rate": rate,
                    "base": "CN10Y",
                    "quote": "%",
                    "unit": "%",
                    "date": dt,
                },
                as_of=dt,
                ccy="CNY",
                notes=["中国货币网 10 年期国债到期收益率 CYCC000(一手官方，单位 %)"],
            )

        raise NotImplementedError(f"fx_direct unsupported symbol={canon!r}")
