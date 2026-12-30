"""Offline tests for data-pipeline unified JSONL run_logger integration (v0.6.0)."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from builders._shared import SKILLS_ROOT
from builders.bundle_builder import build_bundle
from builders.material_preparer import prepare_materials
from core.cache import DiskCache
from core.config import load_config
from core.engine import FallbackEngine
from core.protocol import Envelope
from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore


class _FnProvider:
    def __init__(self, name: str, fn) -> None:
        self.name = name
        self._fn = fn

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        return self._fn(domain, symbol, **params)


def _read_events(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _clear_log_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("INVEST_RUN_ID", "INVEST_LOG_FILE", "INVEST_LOG_DIR", "INVEST_PARENT_SPAN", "INVEST_RUNS_INDEX"):
        monkeypatch.delenv(k, raising=False)


def _make_daily_bars(start: date, count: int, base_price: float) -> list[dict[str, Any]]:
    bars: list[dict[str, Any]] = []
    d = start
    i = 0
    while len(bars) < count:
        if d.weekday() < 5:
            bars.append({"date": d.isoformat(), "last": round(base_price + i * 0.5, 2)})
            i += 1
        d += timedelta(days=1)
    bars.reverse()
    return bars


def _make_mock_cn_env(tmp_path: Path, *, with_l1_mismatch: bool = True) -> tuple[Any, FallbackEngine, IrMaterialsStore, InvestDbStore, str]:
    cfg = load_config(
        ir_root=tmp_path / "ir",
        db_root=tmp_path / "db",
        cache_dir=tmp_path / "cache",
    )
    ir = IrMaterialsStore(cfg.ir_root)
    db = InvestDbStore(cfg.db_root)

    fdir = ir.company_dir("sh600519")
    fdir.mkdir(parents=True, exist_ok=True)
    # Deliberately set FY2025 销售费用 = 6,500,000,000 vs L2 5,000,000,000 (>2% diff -> L1_L2_MISMATCH)
    sell_l1 = "6,500,000,000.00" if with_l1_mismatch else "5,000,000,000.00"
    (fdir / "600519_贵州茅台_2025_an.txt").write_text(
        "合并利润表\n"
        "单位：元\n"
        f"销售费用    {sell_l1}\n"
        "管理费用    8,000,000,000.00\n"
        "研发费用    200,000,000.00\n"
        "税金及附加  22,000,000,000.00\n"
        "少数股东损益 3,100,000,000.00\n"
        "合并资产负债表\n"
        "单位：元\n"
        "在建工程    4,500,000,000.00\n"
        "合并现金流量表\n"
        "单位：元\n"
        "购建固定资产、无形资产和其他长期资产支付的现金  6,300,000,000.00\n",
        encoding="utf-8",
    )
    tdir = ir.transcript_dir("sh600519")
    tdir.mkdir(parents=True, exist_ok=True)
    (tdir / "2025FY_transcript.md").write_text(
        "# sh600519 2025FY transcript\n"
        "来源: 公司官网\n"
        "URL: https://example.com/2025fy\n"
        "拉取日: 2026-04-01\n"
        "层级: L1\n\n"
        "Prepared Remarks\n"
        "Q&A: Question.\n",
        encoding="utf-8",
    )

    income_rows: list[dict[str, Any]] = []
    balance_rows: list[dict[str, Any]] = []
    cashflow_rows: list[dict[str, Any]] = []
    for yr in range(2016, 2026):
        dt = f"{yr}-12-31"
        pub = f"{yr + 1}-03-30"
        rev = (80_000 + (yr - 2016) * 10_000) * 1e6
        np_p = rev * 0.50
        income_rows.append({
            "_date": dt,
            "InfoPublDate": pub,
            "TotalOperatingRevenue": rev * 1.01,
            "OperatingRevenue": rev,
            "OperatingCost": rev * 0.08,
            "OperatingProfit": rev * 0.70,
            "TotalProfit": rev * 0.70,
            "IncomeTaxExpense": rev * 0.175,
            "NetProfit": np_p * 1.03,
            "NPParentCompanyOwners": np_p,
            "NPDeductNonRecurringPL": np_p * 0.99,
            "BasicEPS": round(np_p / 1.256e9, 4),
            "DilutedEPS": round(np_p / 1.256e9, 4),
            "FinancialExpense": -1_500 * 1e6,
            "InterestExpense": 20 * 1e6,
            "OperatingExpense": 5_000 * 1e6,
            "TotalAdminExpense": 8_000 * 1e6,
            "RAndD": 200 * 1e6,
            "TaxSurcharge": 22_000 * 1e6,
            "ProfitToMinority": 3_100 * 1e6,
        })
        balance_rows.append({
            "_date": dt,
            "InfoPublDate": pub,
            "TotalAssets": rev * 2.0,
            "TotalCurrentAssets": rev * 1.6,
            "TotalLiability": rev * 0.35,
            "TotalCurrentLiability": rev * 0.30,
            "TotalShareholderEquity": rev * 1.65,
            "SEWithoutMI": rev * 1.60,
            "MinorityInterest": rev * 0.05,
            "CashEquivalents": rev * 0.90,
            "Inventories": rev * 0.40,
            "BillAccReceivable": 500 * 1e6,
            "AccountsPayable": 2_000 * 1e6,
            "ContractAssets": 100 * 1e6,
            "ContractLiability": 12_000 * 1e6,
            "AdvancePayment": 300 * 1e6,
            "OtherReceivablesED": 150 * 1e6,
            "TotalFixedAsset": 20_000 * 1e6,
            "TConstruInProcess": 4_500 * 1e6,
            "Goodwill": 0.0,
            "ShortTermDebt": 0.0,
            "InterestBearDebt": 0.0,
            "TotalShares": 1_256_197_800,
        })
        cashflow_rows.append({
            "_date": dt,
            "InfoPublDate": pub,
            "NetOperateCashFlow": np_p * 1.05,
            "NetInvestCashFlow": -5_000 * 1e6,
            "NetFinanceCashFlow": -40_000 * 1e6,
            "GoodsSaleServiceRenderCash": rev * 1.13,
            "DiviProfDistCash": 38_000 * 1e6,
            "ShareRepurchase": 1_000 * 1e6,
            "Purcapitalassents": 6_300 * 1e6,
        })

    bars = _make_daily_bars(date.today() - timedelta(days=110), 75, 1500.0)
    as_of = bars[0]["date"]
    responses: dict[tuple[str, str], Envelope] = {
        ("financials", "sh600519"): Envelope(
            domain="financials", symbol="sh600519", provider="westock", as_of=as_of, ccy="CNY",
            data={"income": income_rows, "balance": balance_rows, "cashflow": cashflow_rows},
        ),
        ("quote", "sh600519"): Envelope(
            domain="quote", symbol="sh600519", provider="westock", as_of=as_of, ccy="CNY",
            data={"price": 1550.0, "total_shares": 1_256_197_800, "name": "贵州茅台"},
        ),
        ("kline", "sh600519"): Envelope(
            domain="kline", symbol="sh600519", provider="tencent_kline", as_of=as_of, ccy="CNY",
            data={"bars": bars, "fq": "none"},
        ),
        ("events", "sh600519"): Envelope(
            domain="events", symbol="sh600519", provider="cninfo", as_of=as_of,
            data={"notices": [], "risk_events": []},
        ),
        ("profile", "sh600519"): Envelope(
            domain="profile", symbol="sh600519", provider="westock", as_of=as_of,
            data={"name": "贵州茅台", "industry": "白酒"},
        ),
        ("transcript", "sh600519"): Envelope(
            domain="transcript", symbol="sh600519", provider="mock_tx", as_of=as_of,
            data={"kind": "file", "path": str(tdir / "2025FY_transcript.md"), "period": "2025FY"},
        ),
        ("filings", "sh600519"): Envelope(
            domain="filings", symbol="sh600519", provider="mock_fil", as_of=as_of,
            data={"kind": "annual", "path": str(fdir / "600519_贵州茅台_2025_an.txt")},
        ),
    }

    def _fetch(domain: str, sym: str, **params: Any) -> Envelope:
        if (domain, sym) in responses:
            return responses[(domain, sym)]
        raise RuntimeError(f"no mock response for {(domain, sym)}")

    eng = FallbackEngine(
        providers={"mock": _FnProvider("mock", _fetch)},
        domain_chains={d: ["mock"] for d in ("financials", "quote", "kline", "events", "profile", "transcript", "filings")},
        validator=None,
    )
    return cfg, eng, ir, db, as_of


def test_pipeline_logging_noop_when_env_unset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_log_env(monkeypatch)
    cache = DiskCache(tmp_path / "cache")
    eng = FallbackEngine(
        providers={"p1": _FnProvider("p1", lambda d, s, **kw: Envelope(domain=d, symbol=s, provider="p1", data={"price": 10.0}))},
        domain_chains={"quote": ["p1"]},
        cache=cache,
        validator=None,
    )
    eng.get("quote", "sh600519")
    assert list(tmp_path.rglob("*.jsonl")) == []

    cfg, mock_eng, ir, db, as_of = _make_mock_cn_env(tmp_path / "b")
    build_bundle("sh600519", target="risk-scan", engine=mock_eng, config=cfg, ir_store=ir, db_store=db, auto_fetch_filings=False, auto_fetch_transcript=False)
    prepare_materials("sh600519", target="risk-scan", scope="latest", include_notices=False, engine=mock_eng, config=cfg, ir_store=ir, db_store=db, as_of=as_of)
    assert list(tmp_path.rglob("*.jsonl")) == []


def test_fallback_engine_emits_cache_error_validation_degraded_and_all_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_log_env(monkeypatch)
    log_file = tmp_path / "engine_events.jsonl"
    monkeypatch.setenv("INVEST_RUN_ID", "run_eng_01")
    monkeypatch.setenv("INVEST_LOG_FILE", str(log_file))

    cache = DiskCache(tmp_path / "cache")
    p_timeout = _FnProvider("p_timeout", lambda d, s, **kw: (_ for _ in ()).throw(TimeoutError("read timed out")))
    p_403 = _FnProvider("p_403", lambda d, s, **kw: (_ for _ in ()).throw(RuntimeError("HTTP 403 Forbidden Cloudflare")))
    p_bad = _FnProvider("p_bad", lambda d, s, **kw: Envelope(domain=d, symbol=s, provider="p_bad", data={}))
    p_ok = _FnProvider("p_ok", lambda d, s, **kw: Envelope(domain=d, symbol=s, provider="p_ok", data={"price": 42.0}))

    def _val(domain: str, payload: dict[str, Any]) -> tuple[bool, list[str]]:
        if not payload.get("data"):
            return False, ["empty data"]
        return True, []

    eng = FallbackEngine(
        providers={"p_timeout": p_timeout, "p_403": p_403, "p_bad": p_bad, "p_ok": p_ok},
        domain_chains={"quote": ["p_timeout", "p_403", "p_bad", "p_ok"], "fx": ["p_timeout", "p_403"]},
        cache=cache,
        validator=_val,
        sleep_fn=lambda _: None,
    )

    env = eng.get("quote", "sh600519")
    assert env.provider == "p_ok"
    assert len(env.degraded_from) == 3
    # Second call hits disk cache
    env2 = eng.get("quote", "sh600519")
    assert env2.provider == "p_ok"
    # Full chain failure
    with pytest.raises(RuntimeError, match="All providers failed"):
        eng.get("fx", "HKDCNY")

    rows = _read_events(log_file)
    assert all(r["run_id"] == "run_eng_01" for r in rows)
    errs = [r for r in rows if r["event"] == "provider.error"]
    assert any(r["reason_code"] == "PROVIDER_TIMEOUT" for r in errs)
    assert any(r["reason_code"] == "HTTP_403_CLOUDFLARE" for r in errs)
    assert any(r["event"] == "provider.validation_failed" and r["reason_code"] == "VALIDATION_FAILED" for r in rows)
    fetch_ev = next(r for r in rows if r["event"] == "provider.fetch")
    assert fetch_ev["status"] == "degraded"
    assert len(fetch_ev["detail"]["degraded_from"]) == 3
    assert any(r["event"] == "provider.cache_hit" and r["reason_code"] == "CACHE_HIT" for r in rows)
    assert any(r["event"] == "provider.all_failed" and r["level"] == "ERROR" for r in rows)


def test_build_prepare_reuse_events_and_inspect_logs_compat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_log_env(monkeypatch)
    log_file = tmp_path / "trace" / "events.jsonl"
    monkeypatch.setenv("INVEST_RUN_ID", "run_prep_01")
    monkeypatch.setenv("INVEST_LOG_FILE", str(log_file))

    cfg, mock_eng, ir, db, as_of = _make_mock_cn_env(tmp_path / "work", with_l1_mismatch=True)
    # First run builds bundle with L1 vs L2 >2% mismatch
    res1 = prepare_materials(
        "sh600519",
        target="risk-scan",
        scope="latest",
        include_notices=False,
        engine=mock_eng,
        config=cfg,
        ir_store=ir,
        db_store=db,
        as_of=as_of,
    )
    assert res1["bundle"]["reused"] is False
    # Second run reuses today's valid bundle
    res2 = prepare_materials(
        "sh600519",
        target="risk-scan",
        scope="latest",
        include_notices=False,
        engine=mock_eng,
        config=cfg,
        ir_store=ir,
        db_store=db,
        as_of=as_of,
    )
    assert res2["bundle"]["reused"] is True

    rows = _read_events(log_file)
    assert all(r["run_id"] == "run_prep_01" for r in rows)
    names = {r["event"] for r in rows}
    assert {
        "prepare.start",
        "prepare.filings",
        "prepare.transcript",
        "bundle.build.start",
        "bundle.build.end",
        "data.reconciliation_mismatch",
        "bundle.validated",
        "bundle.reuse",
        "prepare.end",
    }.issubset(names)
    assert any(r["event"] == "data.reconciliation_mismatch" and r["reason_code"] == "L1_L2_MISMATCH" for r in rows)
    assert any(r["event"] == "bundle.reuse" and r["reason_code"] == "CACHE_REUSE" for r in rows)

    inspect_cli = SKILLS_ROOT / "invest-shared" / "scripts" / "inspect_logs.py"
    p_tail = subprocess.run([sys.executable, str(inspect_cli), "tail", str(log_file)], capture_output=True, text=True)
    assert p_tail.returncode == 0, p_tail.stderr
    assert "L1_L2_MISMATCH" in p_tail.stdout and "CACHE_REUSE" in p_tail.stdout

    p_fail = subprocess.run([sys.executable, str(inspect_cli), "failures", str(log_file), "--json"], capture_output=True, text=True)
    assert p_fail.returncode == 0, p_fail.stderr
    fj = json.loads(p_fail.stdout)
    assert any(item["reason_code"] == "L1_L2_MISMATCH" for item in fj["top_reason_codes"])


def test_cli_log_file_flag_preserves_json_stdout(tmp_path: Path) -> None:
    log_file = tmp_path / "cli_events.jsonl"
    dp_cli = Path(__file__).resolve().parents[1] / "scripts" / "data_pipeline.py"
    proc = subprocess.run(
        [sys.executable, str(dp_cli), "doctor", "--log-file", str(log_file)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert "providers" in payload and payload["invest_shared"]["ok"] is True
