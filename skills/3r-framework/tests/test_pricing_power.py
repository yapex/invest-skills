"""B3 提价权量化计算器（pricing_power.py）单元与 CLI 测试（Python 3.10+ 兼容）。"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
SCRIPT = SCRIPTS / "pricing_power.py"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import pricing_power as pp  # noqa: E402


def _clone_bundle() -> dict:
    return copy.deepcopy(json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8")))


def _run_cli(bundle_path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(bundle_path), *args],
        capture_output=True,
        text=True,
    )


def test_cn_sample_bundle_passes_with_derived_gm_and_zero_alerts():
    proc = _run_cli(SAMPLE_BUNDLE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "B3 提价权量化检验 (market=cn, ccy=CNY" in proc.stdout
    assert "稳态高毛利" in proc.stdout
    assert "毛销差同步守住/改善" in proc.stdout
    assert "无明显渠道压货信号" in proc.stdout
    assert "必查 L1 原文核对单" in proc.stdout

    proc_json = _run_cli(SAMPLE_BUNDLE, "--json")
    assert proc_json.returncode == 0, proc_json.stderr
    data = json.loads(proc_json.stdout)
    assert data["degraded"] is False
    assert data["market"] == "cn"
    assert data["exp_field"] == "sell_expense"
    assert data["summary"]["gm_years"] == 10
    assert data["summary"]["gm_median_pct"] >= 40.0
    assert data["alerts"] == []
    assert len(data["l1_checklist"]) == 4


def test_us_bundle_uses_sga_expense_and_prints_note(tmp_path):
    doc = _clone_bundle()
    doc["meta"]["market"] = "us"
    doc["meta"]["code"] = "usAAPL"
    doc["meta"]["currency"] = "USD"
    doc["meta"]["fiscal_year_end"] = "09-26"
    doc["fields"].pop("deduct_profit", None)
    doc["fields"]["sga_expense"] = doc["fields"].pop("sell_expense")
    for f in doc["fields"].values():
        if str(f.get("unit", "")).startswith("CNY"):
            f["unit"] = "USD" + f["unit"][3:]
    p = tmp_path / "us_bundle.json"
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    proc = _run_cli(p)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "SG&A率" in proc.stdout
    assert "毛-SG&A差" in proc.stdout
    assert "美股口径用合并 sga_expense（含管理费用）" in proc.stdout

    res = pp.analyze_bundle(doc)
    assert res["exp_field"] == "sga_expense"
    assert res["spread_label"] == "毛-SG&A差"
    assert res["alerts"] == []


def test_hk_bundle_with_direct_gross_profit_and_deferred_revenue(tmp_path):
    doc = _clone_bundle()
    doc["meta"]["market"] = "hk"
    doc["meta"]["code"] = "hk00700"
    doc["meta"]["currency"] = "CNY"
    doc["meta"]["quote_currency"] = "HKD"
    doc["fields"].pop("deduct_profit", None)

    rev_vals = doc["fields"]["operating_revenue"]["values"]
    cost_vals = doc["fields"].pop("operating_cost")["values"]
    gp_vals = {}
    for k, rv in rev_vals.items():
        gp_vals[k] = {
            "value": round(rv["value"] - cost_vals[k]["value"], 4),
            "source": rv["source"],
            "period_end": rv["period_end"],
        }
    doc["fields"]["gross_profit"] = {"unit": "CNY_mn", "cumulative": True, "values": gp_vals}
    dr = doc["fields"].pop("contract_liab")
    dr["basis"] = "current"
    doc["fields"]["deferred_revenue"] = dr

    res = pp.analyze_bundle(doc)
    assert res["degraded"] is False
    assert res["market"] == "hk"
    assert all(row["gp_source"] == "gross_profit" for row in res["yearly"])
    assert all(row["prepay_ratio_pct"] is not None for row in res["yearly"])


def test_pseudo_pricing_4_expense_offset_warning():
    doc = _clone_bundle()
    rev_vals = doc["fields"]["operating_revenue"]["values"]
    cost_vals = doc["fields"]["operating_cost"]["values"]
    sell_vals = doc["fields"]["sell_expense"]["values"]
    op_vals = doc["fields"]["operating_profit"]["values"]
    for y in ("FY2023", "FY2024", "FY2025"):
        rev = rev_vals[y]["value"]
        # 毛利率抬升约 +5pp，但销售费用率同步大涨 +7pp，营业利润率下滑
        cost_vals[y]["value"] = round(rev * 0.52, 4)
        sell_vals[y]["value"] = round(rev * 0.145, 4)
        op_vals[y]["value"] = round(rev * 0.10, 4)

    res = pp.analyze_bundle(doc)
    assert res["summary"]["expense_check"]["offset_warning"] is True
    assert any("费用对冲预警（伪提价 #4）" in a for a in res["alerts"])
    txt = pp.format_report(res)
    assert "费用对冲预警（伪提价 #4）" in txt


def test_pseudo_pricing_3_channel_stuffing_ar_and_contract_liab():
    doc = _clone_bundle()
    ar_2023 = doc["fields"]["accounts_receivable"]["values"]["FY2023"]["value"]
    doc["fields"]["accounts_receivable"]["values"]["FY2024"]["value"] = round(ar_2023 * 1.55, 4)
    cl_2023 = doc["fields"]["contract_liab"]["values"]["FY2023"]["value"]
    doc["fields"]["contract_liab"]["values"]["FY2024"]["value"] = round(cl_2023 * 0.55, 4)

    res = pp.analyze_bundle(doc)
    assert any(a["year"] == 2024 for a in res["summary"]["ar_alerts"])
    assert any(a["year"] == 2024 for a in res["summary"]["prepay_alerts"])
    assert any("渠道压货预警（伪提价 #3）：2024" in a for a in res["alerts"])
    assert any("渠道蓄水池缩水预警（伪提价 #3）：2024" in a for a in res["alerts"])


def test_pseudo_pricing_5_stress_year_drawdown():
    doc = _clone_bundle()
    # FY2021 为样本中营收增速最低年（+5.3%），压低当年毛利率 7pp 触发危机承压
    rev_2021 = doc["fields"]["operating_revenue"]["values"]["FY2021"]["value"]
    doc["fields"]["operating_cost"]["values"]["FY2021"]["value"] = round(rev_2021 * 0.66, 4)

    res = pp.analyze_bundle(doc)
    assert res["summary"]["stress_warning"] is True
    assert any(sr["year"] == 2021 and sr["breached"] for sr in res["summary"]["stress_years"])
    assert any("危机承压（伪提价 #5）" in a for a in res["alerts"])


def test_financial_bundle_degrades_gracefully_without_gm(tmp_path):
    doc = _clone_bundle()
    doc["fields"].pop("operating_cost", None)
    doc["fields"].pop("gross_profit", None)
    p = tmp_path / "bank.json"
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    proc = _run_cli(p)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "[降级/金融豁免]" in proc.stdout

    proc_json = _run_cli(p, "--json")
    assert proc_json.returncode == 0
    data = json.loads(proc_json.stdout)
    assert data["degraded"] is True
    assert data["yearly"] == []
