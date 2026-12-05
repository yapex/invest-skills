"""hithink provider — 同花顺金融数据服务（REST，fuyao.aicubes.cn）。

定位：A 股专用链尾兜底（financials / quote / kline）。
- 认证：Header `X-api-key`（取自 PipelineConfig.hithink_api_key）
- 直连国内站（use_proxy=False）
- financials 映射到 westock 词表：明确只映 OperatingRevenue，不冒充 TotalOperatingRevenue
- kline 支持 none / qfq / hfq 与 9 年分段翻页
- 限流 4001 / 5xxx 抛 RuntimeError 交引擎处理
"""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta
from typing import Any, Optional

from core.config import PipelineConfig, load_config
from core.http_client import http_get
from core.protocol import Envelope
from core.symbols import canonical_symbol, market_code

BASE = "https://fuyao.aicubes.cn"
TIMEOUT = 30.0

_MKT_SUFFIX: dict[str, str] = {"sh": "SH", "sz": "SZ", "bj": "BJ"}

INCOME_MAP: dict[str, tuple[str, ...]] = {
    # 同花顺仅提供「营业收入」(operating_income)，无「营业总收入」；
    # 明确只映射到 OperatingRevenue，不冒充 TotalOperatingRevenue。
    "operating_income": ("OperatingRevenue",),
    "operating_costs": ("OperatingCost",),
    "operating_expenses": ("TotalOperatingCost",),
    "operating_profit": ("OperatingProfit",),
    "profit_total": ("TotalProfit",),
    "net_profit": ("NetProfit",),
    "parent_holder_net_profit": ("NPParentCompanyOwners",),
    "basic_eps": ("BasicEPS",),
    "sales_fee": ("SalesExpense",),
    "manage_fee": ("TotalAdminExpense",),
    "research_and_development_expenses": ("RAndD",),
    "interest_expenses": ("InterestExpense",),
    "income_tax_expense": ("IncomeTaxExpense",),
}

BALANCE_MAP: dict[str, tuple[str, ...]] = {
    "assets_total": ("TotalAssets",),
    "total_current_assets": ("TotalCurrentAssets",),
    "non_current_nets_total": ("TotalNonCurrentAssets",),
    "cash": ("CashEquivalents",),
    "accounts_receivable": ("AccountsReceivable",),
    "total_debt": ("TotalLiability",),
    "holder_equity_total": ("TotalShareholderEquity",),
}

CASHFLOW_MAP: dict[str, tuple[str, ...]] = {
    "act_cash_flow_net": ("NetOperateCashFlow",),
    "invest_cash_flow_net": ("NetInvestCashFlow",),
    "financing_cash_flow_net": ("NetFinanceCashFlow",),
    # 购建固定资产、无形资产和其他长期资产支付的现金 = 现金口径 CapEx
    "pay_fixed_assets_etc_cash": ("CapEx",),
}

ADJUST: dict[str, str] = {"none": "none", "qfq": "forward", "hfq": "backward"}
_MAX_WINDOW_DAYS = 9 * 365


def _thscode(symbol: str) -> str:
    canon = canonical_symbol(symbol)
    prefix = canon[:2]
    if prefix not in _MKT_SUFFIX:
        raise ValueError(f"hithink 仅支持 A 股代码: {symbol!r}")
    return f"{canon[2:]}.{_MKT_SUFFIX[prefix]}"


def _ms(d: date) -> int:
    return int(time.mktime(d.timetuple())) * 1000


def _iso_from_ms(ms: Any) -> str:
    return datetime.fromtimestamp(int(ms) / 1000.0).date().isoformat()


def _map_row(
    raw: dict[str, Any],
    mapping: dict[str, tuple[str, ...]],
    date_iso: str,
    code: str,
) -> dict[str, Any]:
    row: dict[str, Any] = {"_date": date_iso, "date": date_iso, "code": code}
    # 期间元数据直接来自数据源：`fiscal_period` 为 FY → 年报；Q4 在 A/H 股为全年累计。
    fy = raw.get("fiscal_year")
    fp = raw.get("fiscal_period")
    if fy is not None:
        row["fy"] = fy
    if fp:
        row["fp"] = str(fp).upper()
    for src, targets in mapping.items():
        val = raw.get(src)
        if val is None:
            continue
        for target in targets:
            row[target] = val
    return row


class HithinkProvider:
    """同花顺 REST — A 股链尾兜底（financials / quote / kline）。"""

    name = "hithink"
    limitations = [
        "仅支持 A 股（不含港美股）",
        "营业收入仅提供 OperatingRevenue，无 TotalOperatingRevenue",
        "行情为最近交易日收盘口径，非实时",
    ]

    def __init__(self, config: Optional[PipelineConfig] = None) -> None:
        self.config = config or load_config()
        self.last_error: list[str] = []

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        if domain not in ("financials", "quote", "kline"):
            return False
        if domain == "kline":
            fq = str(params.get("fq") or "none").lower()
            if fq not in ADJUST:
                return False
        try:
            return market_code(symbol) == "cn"
        except ValueError:
            return False

    def _get(self, path: str, params: dict[str, Any]) -> Optional[dict[str, Any]]:
        key = self.config.hithink_api_key
        if not key:
            raise RuntimeError("hithink 凭据缺失（HITHINK_FINANCE_API_KEY）")
        raw_text = http_get(
            f"{BASE}{path}",
            params=params,
            headers={"X-api-key": key},
            timeout=TIMEOUT,
            use_proxy=False,
            follow_redirects=False,
        )
        try:
            body = json.loads(raw_text)
        except ValueError as exc:
            raise RuntimeError(f"hithink 响应非 JSON: {exc}") from exc
        code = body.get("code")
        if code == 4001:
            raise RuntimeError("hithink 限流 4001：请求过于频繁")
        if isinstance(code, int) and 5000 <= code < 6000:
            raise RuntimeError(f"hithink 服务端异常 {code}")
        if code != 0:
            return None
        data = body.get("data")
        return data if isinstance(data, dict) else None

    def _historical(
        self,
        symbol: str,
        start: date,
        end: date,
        adjust: str,
    ) -> list[dict[str, Any]]:
        data = self._get(
            "/api/a-share/prices/historical",
            {
                "thscode": _thscode(symbol),
                "interval": "1d",
                "start": _ms(start),
                "end": _ms(end),
                "adjust": adjust,
            },
        )
        items = (data or {}).get("item") or []
        return [it for it in items if isinstance(it, dict)]

    def fetch_financials(self, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        ths = _thscode(canon)
        years = int(params.get("years") or 10)
        stmt = tuple(params.get("statements") or ("income", "balance", "cashflow"))
        horizons = min(max(years, 1), 30)

        ep_map = {
            "income": ("income-statements", INCOME_MAP),
            "balance": ("balance-sheets", BALANCE_MAP),
            "cashflow": ("cash-flow-statements", CASHFLOW_MAP),
        }
        today = date.today()
        segments: list[tuple[date, date]] = []
        cur_end, cur_days = today, horizons * 366
        while cur_days > 0:
            span = min(cur_days, _MAX_WINDOW_DAYS)
            segments.append((cur_end - timedelta(days=span), cur_end))
            cur_end = cur_end - timedelta(days=span)
            cur_days -= span

        tables: dict[str, list[dict[str, Any]]] = {}
        for section in stmt:
            if section not in ep_map:
                continue
            ep_path, mapping = ep_map[section]
            # 年报口径字段最全（含 CapEx / 所得税 / 应收），季报口径覆盖当期序列，
            # 两者按期末日合并：同日已取到的科目不被季报空值覆盖。
            by_date: dict[str, dict[str, Any]] = {}
            for period_mode in ("annual", "quarterly"):
                seen: set[str] = set()
                for seg_start, seg_end in segments:
                    data = self._get(
                        f"/api/a-share/financials/{ep_path}",
                        {
                            "thscode": ths,
                            "period": period_mode,
                            "start": _ms(seg_start),
                            "end": _ms(seg_end),
                        },
                    )
                    for item in (data or {}).get("item") or []:
                        if not isinstance(item, dict):
                            continue
                        iso = _iso_from_ms(item.get("period_end_ms") or 0)
                        if not iso or (period_mode, iso) in seen:
                            continue
                        seen.add((period_mode, iso))
                        mapped = _map_row(item, mapping, iso, canon)
                        row = by_date.setdefault(iso, {})
                        for key, val in mapped.items():
                            if key in ("_date", "date", "code"):
                                row[key] = val
                                continue
                            if row.get(key) in (None, ""):
                                row[key] = val
            rows = sorted(by_date.values(), key=lambda r: r["_date"], reverse=True)
            tables[section] = rows

        if not any(tables.values()):
            raise RuntimeError(f"hithink financials returned empty for {canon}")

        latest = max(r["_date"] for rows in tables.values() for r in rows)
        return Envelope(
            domain="financials",
            symbol=canon,
            provider=self.name,
            data=tables,
            as_of=latest,
            ccy="CNY",
            notes=[
                f"同花顺 REST 三表（年报口径 + 季度累计口径合并），{years} 年窗口，原币种 CNY",
                "营收口径差异：同花顺仅提供「营业收入」(OperatingRevenue)，无「营业总收入」；"
                "与 westock TotalOperatingRevenue（含利息/其他业务收入）存在口径差",
            ],
        )

    def fetch_quote(self, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        today = date.today()
        bars = self._historical(canon, today - timedelta(days=14), today, "none")
        if not bars:
            raise RuntimeError(f"hithink quote returned empty for {canon}")
        cur = bars[-1]
        prev_close = bars[-2].get("close_price") if len(bars) > 1 else None
        price = float(cur["close_price"])
        change_pct = (
            round((price / float(prev_close) - 1.0) * 100.0, 4)
            if prev_close not in (None, 0)
            else None
        )
        bar_date = _iso_from_ms(cur["date_ms"])
        return Envelope(
            domain="quote",
            symbol=canon,
            provider=self.name,
            data={
                "price": price,
                "prev_close": float(prev_close) if prev_close is not None else None,
                "open": float(cur["open_price"]) if cur.get("open_price") is not None else None,
                "high": float(cur["high_price"]) if cur.get("high_price") is not None else None,
                "low": float(cur["low_price"]) if cur.get("low_price") is not None else None,
                "change_pct": change_pct,
                "volume": cur.get("volume"),
                "date": bar_date,
            },
            as_of=bar_date,
            ccy="CNY",
            notes=["同花顺 REST 收盘价口径（最近交易日，非实时）"],
        )

    def fetch_kline(self, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        fq = str(params.get("fq") or "none").lower()
        if fq not in ADJUST:
            raise NotImplementedError(f"hithink kline unsupported fq={fq!r}")
        adjust = ADJUST[fq]
        limit = int(params.get("limit") or 250)
        start_s = params.get("start")
        end_s = params.get("end")
        end_dt = datetime.strptime(str(end_s), "%Y-%m-%d").date() if end_s else date.today()

        rows: list[dict[str, Any]] = []
        if start_s:
            start_dt = datetime.strptime(str(start_s), "%Y-%m-%d").date()
            cur_end = end_dt
            for _ in range(12):
                seg_start = max(cur_end - timedelta(days=_MAX_WINDOW_DAYS), start_dt)
                rows = self._historical(canon, seg_start, cur_end, adjust) + rows
                if seg_start <= start_dt:
                    break
                cur_end = seg_start - timedelta(days=1)
        else:
            start_dt = end_dt - timedelta(days=max(int(limit * 1.8), 30))
            rows = self._historical(canon, start_dt, end_dt, adjust)

        if not rows:
            raise RuntimeError(f"hithink kline returned empty for {canon}")

        bars: list[dict[str, Any]] = []
        seen: set[str] = set()
        for r in reversed(rows):
            d_iso = _iso_from_ms(r["date_ms"])
            if d_iso in seen or r.get("close_price") is None:
                continue
            seen.add(d_iso)
            bars.append(
                {
                    "date": d_iso,
                    "open": float(r["open_price"]) if r.get("open_price") is not None else None,
                    "last": float(r["close_price"]),
                    "high": float(r["high_price"]) if r.get("high_price") is not None else None,
                    "low": float(r["low_price"]) if r.get("low_price") is not None else None,
                    "volume": r.get("volume"),
                    "amount": r.get("turnover"),
                }
            )
        if not bars:
            raise RuntimeError(f"hithink kline produced no valid bars for {canon}")
        if not start_s and limit:
            bars = bars[:limit]

        fq_label = {"none": "不复权(真实价)", "qfq": "前复权", "hfq": "后复权"}[fq]
        return Envelope(
            domain="kline",
            symbol=canon,
            provider=self.name,
            data={"bars": bars},
            as_of=bars[0]["date"],
            ccy="CNY",
            notes=[f"同花顺 REST 日K，{fq_label}；最近交易日收盘口径（非实时）"],
        )

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        self.last_error = []
        canon = canonical_symbol(symbol)
        if not self.supports(domain, canon, **params):
            raise NotImplementedError(
                f"hithink does not support domain={domain!r}, symbol={canon!r}"
            )
        try:
            if domain == "financials":
                return self.fetch_financials(canon, **params)
            if domain == "quote":
                return self.fetch_quote(canon, **params)
            if domain == "kline":
                return self.fetch_kline(canon, **params)
        except Exception as exc:
            self.last_error = [str(exc)[:200]]
            raise
        raise NotImplementedError(f"hithink unsupported domain={domain!r}")
