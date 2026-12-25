"""westock provider — 腾讯自选股官方数据（npx westock-data-skillhub）。

支持域：
- financials: A/H 全历史三大表（区间模式），US 近 7 年（深历史交 sec_xbrl）
- kline: 三地日 K（仅 qfq/hfq；fq=none 时 supports() 返回 False 让位给不复权源）
- quote: 收盘价口径（复用 kline limit=2, fq=qfq，并产出 kline 侧信道）
- events: risk(仅A股) + notice 列表
- research: report(仅A股) / consensus(A,H) / rating(HK,US，自动拆 rating + rating_trend)
- filings: 仅 kind="notice"（公告列表兜底位）
"""

from __future__ import annotations

import datetime
import json
import os
import shlex
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from core.config import PipelineConfig
from core.protocol import Envelope
from core.symbols import canonical_symbol, default_currency, market_code, market_zh

_WESTOCK_PKG = "westock-data-skillhub"
_WESTOCK_VERSION = "1.0.5"
DEFAULT_WESTOCK_CMD: tuple[str, ...] = ("npx", "-y", f"{_WESTOCK_PKG}@{_WESTOCK_VERSION}")

MCC_MAP: dict[str, str] = {
    "人民币": "CNY",
    "港币": "HKD",
    "港元": "HKD",
    "美元": "USD",
}

HK_FX_NOTE = (
    "westock 港股按各期期末汇率折算为 HKD，跨期增速或人民币本位币绝对值须回原币财报核对"
)


def _find_cached_westock_bin(npx_root: Optional[Path] = None) -> Optional[str]:
    """Locate a cached executable westock-data-skillhub binary matching the pinned version."""
    root = npx_root if npx_root is not None else (Path.home() / ".npm" / "_npx")
    if not root.is_dir():
        return None
    try:
        candidates = sorted(root.glob(f"*/node_modules/{_WESTOCK_PKG}/package.json"))
    except OSError:
        return None
    for pkg_json in candidates:
        try:
            meta = json.loads(pkg_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict) or meta.get("version") != _WESTOCK_VERSION:
            continue
        bin_path = pkg_json.parent.parent / ".bin" / _WESTOCK_PKG
        if bin_path.is_file() and os.access(bin_path, os.X_OK):
            return str(bin_path)
    return None


def _resolve_cmd(cmd: Optional[Sequence[str]] = None) -> list[str]:
    if cmd is not None:
        return [str(x) for x in cmd]
    env_cmd = os.environ.get("WESTOCK_CMD", "").strip()
    if env_cmd:
        return shlex.split(env_cmd)
    global_bin = shutil.which(_WESTOCK_PKG)
    if global_bin:
        return [global_bin]
    cached_bin = _find_cached_westock_bin()
    if cached_bin:
        return [cached_bin]
    return list(DEFAULT_WESTOCK_CMD)


def westock_runtime_status() -> dict[str, Any]:
    """Inspect the resolved westock CLI command and whether its executable is runnable."""
    cmd = _resolve_cmd()
    exe = cmd[0] if cmd else ""
    available = bool(
        exe
        and (
            (Path(exe).is_file() and os.access(exe, os.X_OK))
            or shutil.which(exe) is not None
        )
    )
    return {
        "available": available,
        "cmd": cmd,
    }


def _parse_rows(raw_stdout: str) -> list[Any]:
    if not raw_stdout or not raw_stdout.strip():
        return []
    try:
        parsed = json.loads(raw_stdout)
    except ValueError:
        return []
    if isinstance(parsed, dict):
        parsed = parsed.get("sections", [parsed])
    if isinstance(parsed, list) and parsed and isinstance(parsed[0], list):
        parsed = [item for sub in parsed if isinstance(sub, list) for item in sub]
    return parsed if isinstance(parsed, list) else []


def _subtract_years(d: datetime.date, years: int) -> datetime.date:
    target_year = d.year - years
    try:
        return d.replace(year=target_year)
    except ValueError:
        # Handle Feb 29 -> Feb 28
        return d.replace(year=target_year, day=28)


class WestockProvider:
    """腾讯自选股 CLI 适配器，支持 BatchProvider 与 SidecarProvider 协议。"""

    name = "westock"
    BATCH_DOMAINS = ("kline", "quote", "financials")
    limitations = [
        "US 财务仅近 7 年（更早历史交由 sec_xbrl）",
        "批量须按同市场分批且代码带市场前缀",
        "kline 仅支持 qfq/hfq，不复权让位给 tencent_kline / sina_us_kline",
    ]

    def __init__(
        self,
        *,
        config: Optional[PipelineConfig] = None,
        cmd: Optional[Sequence[str]] = None,
        runner: Optional[Callable[[list[str]], str]] = None,
        timeout: int = 120,
    ) -> None:
        self.config = config
        self._cmd = _resolve_cmd(cmd)
        self._runner = runner
        self._timeout = timeout
        self._local = threading.local()
        self._err_lock = threading.Lock()
        self.last_error: list[str] = []

    def _get_sidecars_buf(self) -> list[Envelope]:
        buf = getattr(self._local, "sidecars", None)
        if buf is None:
            buf = []
            self._local.sidecars = buf
        return buf

    def _run(self, args: list[str]) -> str:
        if self._runner is not None:
            return self._runner(list(args))
        proc = subprocess.run(
            self._cmd + list(args),
            capture_output=True,
            text=True,
            timeout=self._timeout,
        )
        if proc.stderr and proc.stderr.strip():
            with self._err_lock:
                self.last_error = [proc.stderr.strip()[:200]]
        return proc.stdout

    def take_sidecars(self) -> list[Envelope]:
        """取走并清空最近一次调用产生的侧信道信封列表。"""
        out = self._get_sidecars_buf()
        self._local.sidecars = []
        return out

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        if domain not in ("financials", "kline", "quote", "events", "research", "filings", "profile"):
            return False
        try:
            mkt = market_code(symbol)
        except ValueError:
            return False
        if mkt not in ("cn", "hk", "us"):
            return False
        if domain == "kline":
            fq = str(params.get("fq") or "qfq").lower()
            if fq not in ("qfq", "hfq"):
                return False
        if domain == "filings" and params.get("kind", "report") != "notice":
            return False
        return True

    def fetch_with_sidecars(
        self,
        domain: str,
        symbol: str,
        **params: Any,
    ) -> tuple[Envelope, list[Envelope]]:
        """SidecarProvider 接口：返回主信封以及本次请求附带的侧信道信封。"""
        self._local.sidecars = []
        env = self.fetch(domain, symbol, **params)
        return env, self.take_sidecars()

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        canon = canonical_symbol(symbol)
        if not self.supports(domain, canon, **params):
            raise NotImplementedError(
                f"westock does not support domain={domain!r}, symbol={canon!r}, params={params!r}"
            )
        with self._err_lock:
            self.last_error = []
        if domain == "financials":
            return self._financials(canon, params)
        if domain == "kline":
            return self._kline(canon, params)
        if domain == "quote":
            return self._quote(canon, params)
        if domain == "events":
            return self._events(canon, params)
        if domain == "research":
            return self._research(canon, params)
        if domain == "filings":
            return self._notice(canon, params)
        if domain == "profile":
            return self._profile(canon)
        raise NotImplementedError(f"Unsupported domain for westock: {domain!r}")

    # ---- financials ------------------------------------------------------

    def _query_stmt_rows(
        self,
        symbol: str,
        stmt_type: str,
        start: datetime.date,
        end: datetime.date,
    ) -> list[dict[str, Any]]:
        rows = _parse_rows(
            self._run(
                [
                    "finance",
                    symbol,
                    "--type",
                    stmt_type,
                    "--start",
                    start.isoformat(),
                    "--end",
                    end.isoformat(),
                    "--raw",
                ]
            )
        )
        target = symbol.lower()
        return [
            r
            for r in rows
            if isinstance(r, dict)
            and r.get("_date")
            and (
                not r.get("code")
                or str(r.get("code")).lower() == target
                or self._safe_canon(str(r.get("code"))) == symbol
            )
        ]

    @staticmethod
    def _safe_canon(raw: str) -> Optional[str]:
        try:
            return canonical_symbol(raw)
        except ValueError:
            return None

    def _financials(self, symbol: str, params: dict[str, Any]) -> Envelope:
        years = int(params.get("years") or 10)
        stmt = tuple(params.get("statements") or ("income", "balance", "cashflow"))
        end = datetime.date.today()
        start = _subtract_years(end, years + 1)

        def _fetch_tables(targets: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
            if len(targets) <= 1:
                return {t: self._query_stmt_rows(symbol, t, start, end) for t in targets}
            fetched: dict[str, list[dict[str, Any]]] = {}
            with ThreadPoolExecutor(max_workers=min(3, len(targets))) as pool:
                futs = {
                    t: pool.submit(self._query_stmt_rows, symbol, t, start, end)
                    for t in targets
                }
                for t in targets:
                    fetched[t] = futs[t].result()
            return fetched

        tables: dict[str, list[dict[str, Any]]] = {}
        missing: list[str] = []
        initial = _fetch_tables(stmt)
        for t in stmt:
            rows = initial.get(t) or []
            if rows:
                tables[t] = rows
            else:
                missing.append(t)

        # 缺表补重试 2 次（westock 分表独立调用偶发瞬时空）
        for _ in range(2):
            if not missing:
                break
            retried = _fetch_tables(missing)
            still_missing: list[str] = []
            for t in missing:
                rows = retried.get(t) or []
                if rows:
                    tables[t] = rows
                else:
                    still_missing.append(t)
            missing = still_missing

        if not tables:
            raise RuntimeError(f"westock financials returned empty for {symbol}")
        return self._financials_env(symbol, tables, missing, years, end)

    def _financials_env(
        self,
        symbol: str,
        tables: dict[str, list[dict[str, Any]]],
        missing: list[str],
        years: int,
        end: datetime.date,
    ) -> Envelope:
        ccy: Optional[str] = None
        for rows in tables.values():
            if rows and rows[0].get("CurrencyType"):
                ccy = MCC_MAP.get(str(rows[0]["CurrencyType"]), ccy)
                if ccy:
                    break
        if ccy is None:
            ccy = default_currency(symbol)

        dates = [str(r.get("_date", "")) for rows in tables.values() for r in rows if r.get("_date")]
        latest = max(dates) if dates else None
        earliest = min(dates) if dates else ""

        notes: list[str] = []
        data: dict[str, Any] = dict(tables)
        if market_code(symbol) == "us":
            # 美股三大表的金额单位是百万美元，CN/HK 是原币种基本单位。
            # 不声明 unit_scale 会被当成原币种再除以 1e6，数值会小 6 个数量级。
            data["unit_scale"] = 1e6
            notes.append("美股报表原始单位为百万美元(unit_scale=1e6)")
        if missing:
            notes.append(
                f"缺表 {','.join(missing)}：westock 重试后仍返回空（其余表正常），下游勿将缺失当零值"
            )
        if market_code(symbol) == "hk":
            notes.append(HK_FX_NOTE)
        if earliest[:4].isdigit() and int(earliest[:4]) > end.year - years + 1:
            notes.append(
                f"覆盖不足: 请求{years}年, 实际最早 {earliest}（美股深历史请走 sec_xbrl）"
            )

        return Envelope(
            domain="financials",
            symbol=symbol,
            provider=self.name,
            data=data,
            as_of=latest,
            ccy=ccy,
            notes=notes,
        )

    def _financials_many(
        self,
        symbols: list[str],
        params: dict[str, Any],
    ) -> dict[str, Envelope]:
        years = int(params.get("years") or 10)
        stmt = tuple(params.get("statements") or ("income", "balance", "cashflow"))
        end = datetime.date.today()
        start = _subtract_years(end, years + 1)

        def _query_many_stmt(stmt_type: str) -> list[dict[str, Any]]:
            rows = _parse_rows(
                self._run(
                    [
                        "finance",
                        ",".join(symbols),
                        "--type",
                        stmt_type,
                        "--start",
                        start.isoformat(),
                        "--end",
                        end.isoformat(),
                        "--raw",
                    ]
                )
            )
            return [r for r in rows if isinstance(r, dict) and r.get("_date")]

        stmt_rows: dict[str, list[dict[str, Any]]] = {}
        if len(stmt) <= 1:
            for t in stmt:
                stmt_rows[t] = _query_many_stmt(t)
        else:
            with ThreadPoolExecutor(max_workers=min(3, len(stmt))) as pool:
                futs = {t: pool.submit(_query_many_stmt, t) for t in stmt}
                for t in stmt:
                    stmt_rows[t] = futs[t].result()

        per: dict[str, dict[str, list[dict[str, Any]]]] = {s: {} for s in symbols}
        for t in stmt:
            valid_rows = stmt_rows.get(t) or []
            if len(symbols) == 1:
                if valid_rows:
                    per[symbols[0]][t] = valid_rows
                continue
            for r in valid_rows:
                raw_sym = r.get("symbol") or r.get("code") or ""
                s = self._safe_canon(str(raw_sym)) if raw_sym else None
                if s and s in per:
                    per[s].setdefault(t, []).append(r)

        out: dict[str, Envelope] = {}
        for s in symbols:
            missing = [t for t in stmt if t not in per[s]]
            if not per[s]:
                continue
            if missing:
                try:
                    single = self._financials(s, params)
                    for k, v in single.data.items():
                        if k not in per[s] and v:
                            per[s][k] = v
                    missing = [t for t in stmt if t not in per[s]]
                except Exception:
                    pass
            out[s] = self._financials_env(s, per[s], missing, years, end)
        return out

    # ---- kline / quote ---------------------------------------------------

    def _kline(self, symbol: str, params: dict[str, Any]) -> Envelope:
        start = params.get("start")
        end = params.get("end")
        limit = int(params.get("limit") or 250)
        fq = str(params.get("fq") or "qfq").lower()
        if fq not in ("qfq", "hfq"):
            raise NotImplementedError(f"westock kline only supports qfq/hfq, got fq={fq!r}")

        args = ["kline", symbol, "--period", "day", "--fq", fq, "--raw"]
        if start or end:
            args += [
                "--start",
                str(start or "1990-01-01"),
                "--end",
                str(end or datetime.date.today().isoformat()),
            ]
        else:
            args += ["--limit", str(limit)]

        rows = _parse_rows(self._run(args))
        env = self._kline_env(symbol, rows)
        if env is None:
            raise RuntimeError(f"westock kline returned empty for {symbol}")
        return env

    def _kline_env(self, symbol: str, rows: list[Any]) -> Optional[Envelope]:
        cleaned: list[dict[str, Any]] = []
        for r in rows:
            if not isinstance(r, dict) or not r.get("date"):
                continue
            if r.get("last") is None:
                continue
            try:
                item = dict(r)
                item["date"] = str(r["date"])
                item["last"] = float(r["last"])
                if r.get("open") is not None:
                    item["open"] = float(r["open"])
                if r.get("high") is not None:
                    item["high"] = float(r["high"])
                if r.get("low") is not None:
                    item["low"] = float(r["low"])
                cleaned.append(item)
            except (TypeError, ValueError):
                continue
        if not cleaned:
            return None
        cleaned.sort(key=lambda x: x["date"], reverse=True)
        return Envelope(
            domain="kline",
            symbol=symbol,
            provider=self.name,
            data={"bars": cleaned},
            as_of=cleaned[0]["date"],
            ccy=default_currency(symbol),
            notes=["K线延迟约1个交易日(非实时)"],
        )

    def _quote_env(self, symbol: str, bars: list[dict[str, Any]]) -> Optional[Envelope]:
        valid = [b for b in bars if isinstance(b, dict) and b.get("date")]
        if not valid:
            return None
        valid.sort(key=lambda b: str(b["date"]), reverse=True)
        last = valid[0]
        prev = valid[1] if len(valid) > 1 else None
        try:
            price = float(last["last"])
            open_ = float(last["open"])
            high = float(last["high"])
            low = float(last["low"])
        except (KeyError, TypeError, ValueError):
            return None
        prev_close = (
            float(prev["last"])
            if prev and prev.get("last") is not None
            else (open_ or price)
        )
        chg = round((price / prev_close - 1.0) * 100.0, 2) if prev_close else None
        return Envelope(
            domain="quote",
            symbol=symbol,
            provider=self.name,
            data={
                "price": price,
                "prev_close": prev_close,
                "open": open_,
                "high": high,
                "low": low,
                "change_pct": chg,
                "date": last["date"],
            },
            as_of=last["date"],
            ccy=default_currency(symbol),
            notes=[f"收盘价口径(最新K线 {last['date']},非实时)"],
        )

    def _quote(self, symbol: str, params: dict[str, Any]) -> Envelope:
        k_env = self._kline(symbol, {"limit": 2, "fq": "qfq"})
        self._get_sidecars_buf().append(k_env)
        q_env = self._quote_env(symbol, k_env.data["bars"])
        if q_env is None:
            raise RuntimeError(f"westock quote failed to parse bars for {symbol}")
        return q_env

    # ---- BatchProvider ---------------------------------------------------

    def fetch_many(
        self,
        domain: str,
        symbols: Sequence[str],
        **params: Any,
    ) -> dict[str, Envelope]:
        """批量取数：同市场分批处理 kline/quote，按表类型批量处理 financials。"""
        if domain not in self.BATCH_DOMAINS:
            return {}
        with self._err_lock:
            self.last_error = []

        canon_pairs: list[tuple[str, str]] = []
        for raw_sym in symbols:
            try:
                canon_pairs.append((raw_sym, canonical_symbol(raw_sym)))
            except ValueError:
                continue
        if not canon_pairs:
            return {}

        if domain == "financials":
            canon_syms = [c for _, c in canon_pairs]
            res_map = self._financials_many(canon_syms, params)
            return {orig: res_map[c] for orig, c in canon_pairs if c in res_map}

        if domain == "kline":
            fq = str(params.get("fq") or "qfq").lower()
            if fq not in ("qfq", "hfq"):
                return {}
        else:
            fq = "qfq"

        if params.get("start") or params.get("end"):
            out: dict[str, Envelope] = {}
            for orig, canon in canon_pairs:
                try:
                    out[orig] = self.fetch(domain, canon, **params)
                except Exception:
                    continue
            return out

        limit = 2 if domain == "quote" else int(params.get("limit") or 250)
        groups: dict[str, list[tuple[str, str]]] = {}
        for orig, canon in canon_pairs:
            mkt = market_code(canon)
            if mkt in ("cn", "hk", "us"):
                groups.setdefault(mkt, []).append((orig, canon))

        out = {}
        for _mkt, pairs in groups.items():
            syms = [c for _, c in pairs]
            rows = [
                r
                for r in _parse_rows(
                    self._run(
                        [
                            "kline",
                            ",".join(syms),
                            "--period",
                            "day",
                            "--fq",
                            fq,
                            "--raw",
                            "--limit",
                            str(limit),
                        ]
                    )
                )
                if isinstance(r, dict) and r.get("date")
            ]
            by_sym: dict[str, list[dict[str, Any]]] = {}
            if len(syms) == 1:
                # 单标的响应不带 symbol 字段
                by_sym[syms[0]] = rows
            else:
                for r in rows:
                    raw_key = r.get("symbol") or r.get("code")
                    key = self._safe_canon(str(raw_key)) if raw_key else None
                    if key and key in syms:
                        by_sym.setdefault(key, []).append(r)

            for orig, canon in pairs:
                bars = by_sym.get(canon) or []
                if not bars:
                    continue
                if domain == "kline":
                    env = self._kline_env(canon, bars)
                    if env is not None:
                        out[orig] = env
                else:
                    q_env = self._quote_env(canon, bars)
                    k_env = self._kline_env(canon, bars)
                    if k_env is not None:
                        self._get_sidecars_buf().append(k_env)
                    if q_env is not None:
                        out[orig] = q_env
        return out

    # ---- profile ---------------------------------------------------------

    def _profile(self, symbol: str, params: Optional[dict[str, Any]] = None) -> Envelope:
        """股票简况：公司名、行业、上市日（bundle.meta.company 的唯一可靠来源）。"""
        rows = _parse_rows(self._run(["profile", symbol, "--raw"]))
        row: Optional[dict[str, Any]] = None
        if len(rows) == 1 and isinstance(rows[0], dict) and isinstance(rows[0].get("data"), dict):
            row = rows[0]["data"]
        else:
            for cand in rows:
                if isinstance(cand, dict) and cand.get("name"):
                    row = cand
                    break
        if not row or not row.get("name"):
            raise RuntimeError(f"westock profile returned no name for {symbol}")
        data: dict[str, Any] = {
            "name": str(row.get("name")),
            "industry": row.get("industry"),
            "sector": row.get("sector"),
            "listed_date": row.get("listedDate"),
        }
        if row.get("regCapital") is not None:
            data["reg_capital_wan"] = row.get("regCapital")
        return Envelope(
            domain="profile",
            symbol=symbol,
            provider=self.name,
            data={k: v for k, v in data.items() if v not in (None, "")},
            ccy=default_currency(symbol),
            notes=["股票简况（腾讯自选股）"],
        )

    # ---- events / research / filings(notice) -----------------------------

    def _events(self, symbol: str, params: dict[str, Any]) -> Envelope:
        mkt_zh = market_zh(symbol)
        data: dict[str, Any] = {}
        notes: list[str] = []
        if market_code(symbol) == "cn":
            types = params.get("types")
            args = ["risk", symbol, "--raw"]
            if types:
                args += ["--types", ",".join(types)]
            risk_rows = [r for r in _parse_rows(self._run(args)) if isinstance(r, dict)]
            if risk_rows:
                data["risk_events"] = risk_rows
        else:
            notes.append(f"风险事件(risk)仅支持A股,当前{mkt_zh}跳过")

        notice_rows = [
            r
            for r in _parse_rows(
                self._run(
                    [
                        "notice",
                        "list",
                        symbol,
                        "--limit",
                        str(params.get("limit", 10)),
                        "--raw",
                    ]
                )
            )
            if isinstance(r, dict)
        ]
        if notice_rows:
            data["notices"] = notice_rows
        if not data:
            raise RuntimeError(f"westock events returned empty for {symbol}")
        return Envelope(
            domain="events",
            symbol=symbol,
            provider=self.name,
            data=data,
            ccy=default_currency(symbol),
            notes=notes,
        )

    @staticmethod
    def _split_rating(rows: list[Any]) -> tuple[Optional[dict[str, Any]], list[dict[str, Any]]]:
        summary_rows = [r for r in rows if isinstance(r, dict) and r.get("ratingCnt") is not None]
        trend_rows = [r for r in rows if isinstance(r, dict) and r.get("month")]
        summary = summary_rows[0] if summary_rows else None
        return summary, trend_rows

    def _research(self, symbol: str, params: dict[str, Any]) -> Envelope:
        mkt = market_code(symbol)
        data: dict[str, Any] = {}
        notes: list[str] = []
        limit = str(params.get("limit", 5))

        if mkt == "cn":
            reports = [
                r
                for r in _parse_rows(self._run(["report", "list", symbol, "--limit", limit, "--raw"]))
                if isinstance(r, dict)
            ]
            if reports:
                data["broker_reports"] = reports
            consensus = [
                r
                for r in _parse_rows(self._run(["consensus", symbol, "--raw"]))
                if isinstance(r, dict)
            ]
            if consensus:
                data["consensus"] = consensus
        else:
            if mkt == "hk":
                consensus = [
                    r
                    for r in _parse_rows(self._run(["consensus", symbol, "--raw"]))
                    if isinstance(r, dict)
                ]
                if consensus:
                    data["consensus"] = consensus
            rating_rows = _parse_rows(self._run(["rating", symbol, "--raw"]))
            if rating_rows:
                summary, trend = self._split_rating(rating_rows)
                if summary is not None:
                    data["rating"] = summary
                if trend:
                    data["rating_trend"] = trend
            if mkt == "us":
                notes.append("美股无consensus,仅rating")

        if not data:
            raise RuntimeError(f"westock research returned empty for {symbol}")
        notes.append("研报/预期/评级为参考性来源，须分析发言者立场，数字回到原始数核验")
        return Envelope(
            domain="research",
            symbol=symbol,
            provider=self.name,
            data=data,
            ccy=default_currency(symbol),
            notes=notes,
        )

    def _notice(self, symbol: str, params: dict[str, Any]) -> Envelope:
        rows = [
            r
            for r in _parse_rows(
                self._run(
                    [
                        "notice",
                        "list",
                        symbol,
                        "--limit",
                        str(params.get("limit", 10)),
                        "--raw",
                    ]
                )
            )
            if isinstance(r, dict)
        ]
        if not rows:
            raise RuntimeError(f"westock notice returned empty for {symbol}")
        return Envelope(
            domain="filings",
            symbol=symbol,
            provider=self.name,
            data={"kind": "notice_list", "items": rows, "notices": rows},
            ccy=default_currency(symbol),
            notes=["westock公告列表(非PDF原文,filings兜底位)"],
        )
