"""calc_from_raw provider — derived 域：从 financials 原始三表自算年频比率序列。

特性：
- 通过 engine.get("financials", symbol, years=years + 1) 获取原始三表
- 支持 A股 / 港股 / 美股（兼容 westock、hithink、sec_xbrl 字段词表）
- 自动识别非 12-31 财年（如 03-31 / 06-30 / 09-30 / 01-31）
- 支持 westock 美股纯单季利润表（Sales_Q / NetIncome_Q）4 季滚动累加为完整财年
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Optional

from core.protocol import Envelope
from core.symbols import canonical_symbol, market_code, market_zh

REV_KEYS: dict[str, list[str]] = {
    "A股": ["TotalOperatingRevenue", "OperatingRevenue"],
    "港股": ["OperatingIncome", "TotalOperatingRevenue"],
    "美股": ["Revenue", "TotalRevenue", "Sales", "Sales_Q"],
}
NP_KEYS: dict[str, list[str]] = {
    "A股": ["NPParentCompanyOwners"],
    "港股": ["ProfitToShareholders"],
    "美股": ["NetIncome", "NPParentCompanyOwners", "NetIncome_Q"],
}
EQ_KEYS: dict[str, list[str]] = {
    "A股": ["TotalShareholderEquity"],
    "港股": ["TotalEquity"],
    "美股": ["TotalShareholderEquity", "TotalEquity", "StockholdersEquity"],
}
LIAB_KEYS: dict[str, list[str]] = {
    "A股": ["TotalLiability"],
    "港股": ["TotalLiability"],
    "美股": ["TotalLiability", "TotalLiabilities"],
}
ASSET_KEYS: dict[str, list[str]] = {
    "A股": ["TotalAssets"],
    "港股": ["TotalAssets"],
    "美股": ["TotalAssets"],
}
OCF_KEYS: dict[str, list[str]] = {
    "A股": ["NetOperateCashFlow"],
    "港股": ["CFO", "NetOperateCashFlow"],
    "美股": ["NetOperateCashFlow", "CFO", "OperatingCashFlow"],
}
COST_KEYS: dict[str, list[str]] = {
    "A股": ["OperatingCost"],
    "港股": [],
    "美股": ["CostOfRevenue"],
}
GM_PROXY: dict[str, str] = {
    "港股": "GrossIncomeRatio",
    "美股": "GrossMargin_Q",
}


def _pick(row: dict[str, Any], keys: list[str]) -> Optional[float]:
    for key in keys:
        val = row.get(key)
        if val not in (None, ""):
            try:
                return float(val)
            except (TypeError, ValueError):
                continue
    return None


def _detect_fiscal_md(rows: list[dict[str, Any]]) -> str:
    """推断年报期末月日（支持 12-31 以及 09-30 / 06-30 / 03-31 / 01-31 等非自然年财年）。"""
    dated = [str(r.get("_date", "")) for r in rows if len(str(r.get("_date", ""))) >= 10]
    if not dated:
        return "12-31"
    for r in rows:
        rt = str(r.get("ReportType") or r.get("reportType") or "").lower()
        fp = str(r.get("fp") or "").upper()
        d = str(r.get("_date", ""))
        if len(d) >= 10 and (
            fp == "FY"
            or any(k in rt for k in ("年报", "年度", "annual", "10-k", "20-f"))
        ):
            return d[5:10]
    cnt = Counter(d[5:10] for d in dated)
    if cnt.get("12-31", 0) >= 2 or (len(dated) <= 4 and "12-31" in cnt):
        return "12-31"
    return cnt.most_common(1)[0][0]


def _annual(
    rows: list[dict[str, Any]],
    years: int,
    fiscal_md: Optional[str] = None,
) -> list[dict[str, Any]]:
    if not rows:
        return []
    # 如果显式带有 fp=="FY" 标记（如 sec_xbrl，且兼容 52/53 周财年末日期微漂移），优先按标记筛选
    explicit_fy = [r for r in rows if str(r.get("fp") or "").upper() == "FY"]
    if explicit_fy:
        explicit_fy.sort(key=lambda r: str(r.get("_date", "")), reverse=True)
        return explicit_fy[:years]

    md = fiscal_md or _detect_fiscal_md(rows)
    ann = [r for r in rows if str(r.get("_date", "")).endswith(md)]
    ann.sort(key=lambda r: str(r.get("_date", "")), reverse=True)
    return ann[:years]


def _is_quarterly_only_us(rows: list[dict[str, Any]]) -> bool:
    if not rows:
        return False
    return any("Sales_Q" in r for r in rows) and not any(
        any(k in r for k in ("Revenue", "TotalRevenue", "Sales")) for r in rows
    )


def _aggregate_us_quarters(
    rows: list[dict[str, Any]],
    years: int,
    fiscal_md: Optional[str] = None,
) -> list[dict[str, Any]]:
    valid = [r for r in rows if len(str(r.get("_date", ""))) >= 10]
    valid.sort(key=lambda r: str(r["_date"]), reverse=True)
    if len(valid) < 4:
        return []

    start_idx = 0
    if fiscal_md:
        for i, r in enumerate(valid):
            if str(r["_date"]).endswith(fiscal_md):
                start_idx = i
                break

    out: list[dict[str, Any]] = []
    idx = start_idx
    while idx + 4 <= len(valid) and len(out) < years:
        chunk = valid[idx : idx + 4]
        revs = [_pick(x, ["Sales_Q"]) for x in chunk]
        nps = [_pick(x, ["NetIncome_Q"]) for x in chunk]
        gms = [g for g in (_pick(x, ["GrossMargin_Q"]) for x in chunk) if g is not None]
        rev_sum = sum(v for v in revs if v is not None) if all(v is not None for v in revs) else None
        np_sum = sum(v for v in nps if v is not None) if all(v is not None for v in nps) else None
        agg: dict[str, Any] = {"_date": chunk[0]["_date"]}
        if rev_sum is not None:
            agg["Sales"] = rev_sum
        if np_sum is not None:
            agg["NetIncome"] = np_sum
        if gms:
            agg["GrossMargin_Q"] = round(sum(gms) / len(gms), 2)
        out.append(agg)
        idx += 4
    return out


class CalcFromRaw:
    """derived 域 — 从 financials 原始三表自算年频比率序列。"""

    name = "calc_from_raw"
    limitations = [
        "roe 使用期末权益（非平均权益）",
        "westock 美股单季利润表按 4 季滚动累加合并为财年",
    ]

    def __init__(self, engine: Any) -> None:
        self.engine = engine

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        if domain != "derived":
            return False
        try:
            return market_code(symbol) in ("cn", "hk", "us")
        except ValueError:
            return False

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        if not self.supports(domain, canon, **params):
            raise NotImplementedError(
                f"calc_from_raw does not support domain={domain!r}, symbol={canon!r}"
            )

        years = int(params.get("years") or 10)
        env = self.engine.get("financials", canon, years=years + 1)
        if env is None or not env.provider or env.provider == "none":
            raise RuntimeError(f"calc_from_raw: upstream financials unavailable for {canon}")

        mkt = market_zh(canon)
        raw_inc = env.data.get("income") or []
        raw_bal = env.data.get("balance") or []
        raw_cf = env.data.get("cashflow") or []
        extra_notes: list[str] = []

        if mkt == "美股" and _is_quarterly_only_us(raw_inc):
            fiscal_md = _detect_fiscal_md(raw_bal) if raw_bal else _detect_fiscal_md(raw_inc)
            income = _aggregate_us_quarters(raw_inc, years + 1, fiscal_md=fiscal_md)
            extra_notes.append(f"美股年频由 4 季单季行累加(财年末 {fiscal_md})")
        else:
            fiscal_md = _detect_fiscal_md(raw_inc)
            income = _annual(raw_inc, years + 1, fiscal_md=fiscal_md)

        balance = _annual(raw_bal, years + 1, fiscal_md=fiscal_md)
        cash = _annual(raw_cf, years + 1, fiscal_md=fiscal_md)

        if not income:
            raise RuntimeError(f"calc_from_raw: no annual income rows derived for {canon}")

        series: list[dict[str, Any]] = []
        for r in income:
            year = str(r["_date"])[:4]
            rev = _pick(r, REV_KEYS[mkt])
            np_ = _pick(r, NP_KEYS[mkt])
            row: dict[str, Any] = {
                "year": year,
                "revenue": rev,
                "parent_net_profit": np_,
            }
            if rev and np_ is not None:
                row["net_margin"] = round(np_ / rev * 100.0, 2)

            cost = _pick(r, COST_KEYS[mkt])
            if rev and cost is not None:
                row["gross_margin"] = round((rev - cost) / rev * 100.0, 2)
            elif mkt in GM_PROXY and r.get(GM_PROXY[mkt]) not in (None, ""):
                try:
                    row["gross_margin"] = round(float(r[GM_PROXY[mkt]]), 2)
                    row["gross_margin_src"] = "westock现成比率(无原始成本字段)"
                except (TypeError, ValueError):
                    pass

            b = next((x for x in balance if str(x.get("_date", ""))[:4] == year), {})
            eq = _pick(b, EQ_KEYS[mkt])
            liab = _pick(b, LIAB_KEYS[mkt])
            assets = _pick(b, ASSET_KEYS[mkt])
            if eq is not None and liab is not None:
                total_assets = assets or (eq + liab)
                if eq:
                    row["roe"] = round(np_ / eq * 100.0, 2) if np_ is not None else None
                if total_assets:
                    row["debt_ratio"] = round(liab / total_assets * 100.0, 2)

            c = next((x for x in cash if str(x.get("_date", ""))[:4] == year), {})
            ocf = _pick(c, OCF_KEYS[mkt])
            if ocf is not None and np_:
                row["ocf_to_np"] = round(ocf / np_, 2)

            series.append(row)

        series.sort(key=lambda x: x["year"])
        for i, row in enumerate(series):
            if i == 0:
                continue
            prev = series[i - 1]
            if row.get("revenue") is not None and prev.get("revenue"):
                row["revenue_yoy"] = round((row["revenue"] / prev["revenue"] - 1.0) * 100.0, 2)
            if row.get("parent_net_profit") is not None and prev.get("parent_net_profit"):
                row["np_yoy"] = round(
                    (row["parent_net_profit"] / prev["parent_net_profit"] - 1.0) * 100.0, 2
                )
        series = series[-years:]

        notes = [f"全部指标由 {env.provider} 原始数自算"] + extra_notes
        if mkt == "港股" and env.provider == "westock" and env.ccy == "HKD":
            notes.append(
                "港股 westock 财务绝对值按各期期末汇率折算为 HKD："
                "若公司报表本位币为 CNY，revenue_yoy/np_yoy 含汇率波动，跨期增速请回原币财报核对"
            )
        if env.notes:
            notes.extend(env.notes)

        return Envelope(
            domain="derived",
            symbol=canon,
            provider=self.name,
            data={"annual": series},
            as_of=env.as_of,
            ccy=env.ccy,
            notes=notes,
        )
