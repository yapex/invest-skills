"""Offline unit tests for 3Y/5Y outcome verification and H1-H5 audit."""

from __future__ import annotations

import json
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _make_bundle(market: str, ccy: str, years_data: dict[int, dict[str, float]], *, fye: str = "12-31") -> dict:
    fields: dict[str, dict] = {}
    disclosures: dict[str, str] = {}
    for fy, vals in years_data.items():
        disclosures[f"FY{fy}"] = f"{fy + 1}-03-31" if fye == "12-31" else f"{fy}-10-26"
        for k, v in vals.items():
            entry = fields.setdefault(k, {"unit": f"{ccy}_mn", "values": {}})
            entry["values"][f"FY{fy}"] = {"value": v, "period_end": f"{fy}-{fye}"}
    return {
        "schema_version": "1.0",
        "meta": {
            "market": market,
            "currency": ccy,
            "fiscal_year_end": fye,
            "as_of": "2026-12-24",
            "data_through": f"FY{max(years_data)}",
            "disclosures": disclosures,
        },
        "fields": fields,
    }


def test_compute_actual_3y5y_widening_and_partial_4y() -> None:
    import verify_outcomes as vo
    from schema import CaseSpec

    case = CaseSpec(
        case_id="demo_pos",
        symbol="usDEMO",
        name="Demo Corp",
        market="us",
        split="train",
        observation_dates=["2016-11-01", "2017-11-06"],
        forbidden_future_regex="NEVER",
        ground_truth={"true_class": "positive", "true_moat_trajectory": "widening"},
    )
    yrs = {}
    for i, fy in enumerate(range(2015, 2022)):
        rev = 1000.0 * (1.12 ** i)
        yrs[fy] = {
            "total_revenue": rev,
            "gross_profit": rev * (0.38 + 0.01 * i),
            "sga_expense": rev * 0.08,
            "operating_profit": rev * (0.24 + 0.01 * i),
            "parent_net_profit": rev * (0.19 + 0.008 * i),
            "operating_cash_flow": rev * 0.24,
            "capital_expenditure": rev * 0.04,
            "income_tax": rev * 0.04,
            "total_profit": rev * 0.23,
            "parent_equity": 1500.0,
            "total_equity": 1500.0,
            "interest_bearing_debt": 300.0,
            "cash_and_equivalents": 400.0,
            "accounts_receivable": rev * 0.07,
            "inventory": rev * 0.02,
            "operating_cost": rev * 0.55,
        }
    bundle = _make_bundle("us", "USD", yrs, fye="09-24")
    res = vo.compute_actual_3y5y(case, bundle, t_final_as_of="2017-11-06")
    assert res["anchor_t0"]["anchor_fy"] == "FY2016"
    assert res["anchor_t0"]["status"] == "complete_5y"
    assert res["anchor_t0"]["rev_cagr_long_pct"] > 10.0
    assert res["anchor_t0"]["gm_delta_long_pp"] == 5.0
    assert res["anchor_t_final"]["anchor_fy"] == "FY2017"
    assert res["objective_moat_trajectory"] == "widening"
    assert res["gt_exact_match"] is True

    # Partial 4Y pending 5Y case
    yrs_4y = {fy: v for fy, v in yrs.items() if fy <= 2020}
    res_4y = vo.compute_actual_3y5y(case, _make_bundle("us", "USD", yrs_4y, fye="09-24"))
    assert res_4y["anchor_t0"]["status"] == "partial_4y_pending_5y"
    assert res_4y["anchor_t0"]["pending_fy"] == "FY2021"


def test_h_row_audit_and_eroding_detection(tmp_path: Path) -> None:
    import verify_outcomes as vo
    from schema import CaseSpec

    case = CaseSpec(
        case_id="demo_neg",
        symbol="sz009999",
        name="TrapCo",
        market="cn",
        split="train",
        observation_dates=["2021-05-05"],
        forbidden_future_regex="NEVER",
        ground_truth={"true_class": "negative", "true_moat_trajectory": "eroding"},
    )
    yrs = {}
    for i, fy in enumerate(range(2019, 2026)):
        rev = 10000.0 * (0.96 ** i)
        gm = 0.48 - 0.02 * i
        yrs[fy] = {
            "operating_revenue": rev,
            "total_revenue": rev,
            "gross_profit": rev * gm,
            "sell_expense": rev * 0.12,
            "operating_profit": rev * (gm - 0.20),
            "parent_net_profit": rev * (gm - 0.24),
            "operating_cash_flow": rev * 0.05,
            "capital_expenditure": rev * 0.04,
            "income_tax": rev * 0.02,
            "total_profit": rev * 0.12,
            "parent_equity": 10000.0,
            "total_equity": 10000.0,
            "interest_bearing_debt": 2000.0,
            "cash_and_equivalents": 1000.0,
            "accounts_receivable": rev * (0.30 + 0.02 * i),
            "inventory": 12000.0 + 1000.0 * i,
            "operating_cost": rev * (1.0 - gm),
        }
    actual = vo.compute_actual_3y5y(case, _make_bundle("cn", "CNY", yrs))
    assert actual["objective_moat_trajectory"] == "eroding"
    assert actual["gt_exact_match"] is True

    r3 = tmp_path / "01_3r.md"
    r3.write_text(
        "\n".join([
            "**摘要定级**：**观察**——边际恶化。",
            "### B6 侵蚀因子",
            "- 政府预算收缩叠加应收上升。",
            "| 编号 | 维度 | 触发阈值 | 窗口 | 动作 |",
            "|---|---|---|---|---|",
            "| H1 | 毛利率与毛销差 | 综合毛利率跌破 42%，或毛销差跌破 30% | FY2022–FY2024 | 降级 |",
            "| H2 | 存货上限 | 存货超过 140 亿 | FY2022–FY2024 | 预警 |",
            "| H3 | 大客户订单 | 某海外渠道流失超 20% | FY2022–FY2024 | 复核 |",
        ]),
        encoding="utf-8",
    )
    cr = tmp_path / "case_run.json"
    cr.write_text(
        json.dumps({
            "final_action": "CONCLUDE",
            "steps": [{"step_idx": 0, "as_of": "2021-05-05", "report_3r_path": str(r3), "report_rs_path": ""}],
        }),
        encoding="utf-8",
    )
    aud = vo.audit_case_against_actual(case, actual, case_run_path=cr)
    assert aud["h_stats"]["triggered"] == 2
    assert aud["h_stats"]["operational_event"] == 1
    md = vo.render_outcomes_markdown([aud], title="Demo Outcomes", as_of="2026-12-24")
    assert "TrapCo" in md
    assert "触发证伪" in md
    assert "市场先生参考注脚" in md


def test_evaluate_h_item_skips_segment_scoped_opm_threshold() -> None:
    import verify_outcomes as vo

    post_rows = [
        {"fy": 2018, "operating_margin_pct": 26.69, "gross_margin_pct": 38.34, "rev_yoy_pct": 15.86, "ocf_to_np": 1.30},
        {"fy": 2019, "operating_margin_pct": 24.57, "gross_margin_pct": 37.82, "rev_yoy_pct": -2.04, "ocf_to_np": 1.25},
        {"fy": 2020, "operating_margin_pct": 24.15, "gross_margin_pct": 38.23, "rev_yoy_pct": 5.51, "ocf_to_np": 1.40},
    ]
    h1_seg = {
        "id": "H1",
        "dimension": "iPhone出货与大中华区分部盈利",
        "trigger_condition": "iPhone年度出货量连续2年同比下滑超10%，或大中华区营收再降且分部营业利润率（OPM）跌破30%",
    }
    res = vo._evaluate_h_row(h1_seg, post_rows, pending_fy="FY2020")
    assert res["checks"] == []
    assert "非三表经营/事件指标" in res["status"]

    # Consolidated OPM threshold MUST still evaluate mechanically
    h3_cons = {
        "id": "H3",
        "dimension": "合并盈利底线",
        "trigger_condition": "连续2年营业利润率跌破25%",
    }
    res_cons = vo._evaluate_h_row(h3_cons, post_rows, pending_fy="FY2020")
    assert any(c["triggered"] for c in res_cons["checks"])
    assert "触发证伪" in res_cons["status"]
