"""Regression tests for Stage 1:
- 09992.HK core profit fallback from negative HKFRS finance_expense (abs sign alignment)
- 00700.HK HK quarterly 4-column L1 comparative column extraction (with footnote index skipping)
- invest-shared/scripts/data_quality.py (S1-S6 sanity, S4 net_profit exemption, 4 reason codes, profiles)
- validate_bundle.py S1-S4 anti-rubber-stamp gate
- hydrate_core.py deterministic DQ badge, table superscripts, gap section, and workup rollup
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SHARED_SCRIPTS = REPO_ROOT / "skills" / "invest-shared" / "scripts"
ET_SCRIPTS = REPO_ROOT / "skills" / "earnings-teardown" / "scripts"
DP_SCRIPTS = REPO_ROOT / "skills" / "data-pipeline" / "scripts"


def _load_mod(path: Path, alias: str):
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


class TestStage1DataQualityAndFixes(unittest.TestCase):
    def test_09992_hk_core_profit_fallback_uses_abs_finance_expense(self) -> None:
        """HKFRS finance_expense is negative (bracketed cost); fallback must subtract abs(finance_expense)."""
        orig_path = list(sys.path)
        orig_ms = sys.modules.get("market_specs")
        try:
            sys.path.insert(0, str(SHARED_SCRIPTS))
            sys.path.insert(0, str(ET_SCRIPTS))
            import _rolling_window as rw  # type: ignore
            import _calc_core as cc  # type: ignore

            bundle = {
                "schema_version": "1.0",
                "meta": {"code": "09992.HK", "market": "hk", "currency": "CNY", "data_through": "FY2026H1"},
                "fields": {
                    "total_revenue": {"unit": "CNY_mn", "cumulative": True, "values": {
                        "FY2024": {"value": 13037.749, "source": {"tier": "L1"}},
                        "FY2025": {"value": 37120.052, "source": {"tier": "L1"}},
                        "FY2025H1": {"value": 13876.276, "source": {"tier": "L1"}},
                        "FY2026H1": {"value": 17172.921, "source": {"tier": "L1"}},
                    }},
                    "operating_cost": {"unit": "CNY_mn", "cumulative": True, "values": {
                        "FY2024": {"value": 4329.984, "source": {"tier": "L1"}},
                        "FY2025": {"value": 10355.136, "source": {"tier": "L1"}},
                        "FY2025H1": {"value": 4115.212, "source": {"tier": "L1"}},
                        "FY2026H1": {"value": 5207.181, "source": {"tier": "L1"}},
                    }},
                    "sell_expense": {"unit": "CNY_mn", "cumulative": True, "values": {
                        "FY2024": {"value": 3650.464, "source": {"tier": "L1"}},
                        "FY2025": {"value": 8082.433, "source": {"tier": "L1"}},
                        "FY2025H1": {"value": 3192.590, "source": {"tier": "L1"}},
                        "FY2026H1": {"value": 3931.123, "source": {"tier": "L1"}},
                    }},
                    "admin_expense": {"unit": "CNY_mn", "cumulative": True, "values": {
                        "FY2024": {"value": 947.093, "source": {"tier": "L1"}},
                        "FY2025": {"value": 1770.114, "source": {"tier": "L1"}},
                        "FY2025H1": {"value": 770.405, "source": {"tier": "L1"}},
                        "FY2026H1": {"value": 926.526, "source": {"tier": "L1"}},
                    }},
                    "finance_expense": {"unit": "CNY_mn", "cumulative": True, "values": {
                        "FY2024": {"value": -48.983, "source": {"tier": "L1"}},
                        "FY2025": {"value": -82.471, "source": {"tier": "L1"}},
                        "FY2025H1": {"value": -28.364, "source": {"tier": "L1"}},
                        "FY2026H1": {"value": -81.173, "source": {"tier": "L1"}},
                    }},
                    "interest_expense": {"unit": "CNY_mn", "cumulative": True, "values": {
                        "FY2024": {"value": 42.628, "source": {"tier": "L1"}},
                        "FY2025": {"value": 81.887, "source": {"tier": "L1"}},
                    }},
                    "parent_net_profit": {"unit": "CNY_mn", "cumulative": True, "values": {
                        "FY2024": {"value": 3125.473, "source": {"tier": "L1"}},
                        "FY2025": {"value": 12775.689, "source": {"tier": "L1"}},
                        "FY2025H1": {"value": 4574.368, "source": {"tier": "L1"}},
                        "FY2026H1": {"value": 5038.384, "source": {"tier": "L1"}},
                    }},
                },
            }
            sq = rw.calc_full_single_quarter(bundle, "FY2026H1")
            ttm = rw.calc_ttm(bundle, "FY2026H1")
            pi = cc.extract_period_inputs(bundle, "FY2026H1")

            # Expected FY2026H1 core profit = 17172.921 - 5207.181 - 3931.123 - 926.526 - 81.173 = 7026.918M = 70.2692 yi
            self.assertAlmostEqual(sq["values"]["core_profit"] / 1e8, 70.2692, places=3)
            self.assertAlmostEqual(sq["values"]["core_profit_margin"], 40.92, places=1)
            self.assertIsNotNone(sq["yoy"]["core_profit"])
            self.assertAlmostEqual(ttm["values"]["core_profit_margin"], 44.75, places=1)
            self.assertAlmostEqual(pi["int_exp"], 0.8117, places=3)
            self.assertEqual(pi["int_exp_basis"], "finance_expense")
        finally:
            sys.path[:] = orig_path
            if orig_ms is None:
                sys.modules.pop("market_specs", None)
            else:
                sys.modules["market_specs"] = orig_ms

    def test_00700_hk_quarterly_comparative_column_extraction(self) -> None:
        """Extract FY2025Q3 comparative 9M column from a 4-column HK Q3 filing with footnote numbers."""
        orig_path = list(sys.path)
        try:
            sys.path.insert(0, str(DP_SCRIPTS))
            from builders import filings_fallback as ff  # type: ignore

            sample_txt = "\n".join([
                "綜合損益表",
                "截至九月三十日止三個月 截至九月三十日止九個月",
                "二零二六年 二零二五年 二零二六年 二零二五年",
                "附註 人民幣百萬元 人民幣百萬元 人民幣百萬元 人民幣百萬元",
                "收入",
                "增值服務",
                "98,326",
                "95,860",
                "292,850",
                "279,361",
                "其他",
                "2,306",
                "2,593",
                "7,118",
                "5,560",
                "2",
                "207,336",
                "192,869",
                "608,579",
                "557,395",
                "收入成本",
                "3",
                "(91,425)",
                "(84,071)",
                "(262,970)",
                "(243,091)",
                "毛利",
                "115,911",
                "108,798",
                "345,609",
                "314,304",
                "銷售及市場推廣開支",
                "3",
                "(12,144)",
                "(11,468)",
                "(35,356)",
                "(28,744)",
            ])
            rev_hit, _ = ff.extract_hk_comparative_from_text(sample_txt, "total_revenue", "hk00700/2026_q3.txt")
            cost_hit, _ = ff.extract_hk_comparative_from_text(sample_txt, "operating_cost", "hk00700/2026_q3.txt")
            gp_hit, _ = ff.extract_hk_comparative_from_text(sample_txt, "gross_profit", "hk00700/2026_q3.txt")
            sell_hit, _ = ff.extract_hk_comparative_from_text(sample_txt, "sell_expense", "hk00700/2026_q3.txt")

            assert rev_hit and cost_hit and gp_hit and sell_hit
            self.assertEqual(rev_hit.value_mn, 557395.0)
            self.assertEqual(cost_hit.value_mn, 243091.0)
            self.assertEqual(gp_hit.value_mn, 314304.0)
            self.assertEqual(sell_hit.value_mn, 28744.0)
            self.assertEqual(rev_hit.value_mn - cost_hit.value_mn, gp_hit.value_mn)
        finally:
            sys.path[:] = orig_path

    def test_data_quality_sanity_s1_s4_and_net_profit_exemption(self) -> None:
        dq = _load_mod(SHARED_SCRIPTS / "data_quality.py", "invest_shared_data_quality_test")
        vb = _load_mod(SHARED_SCRIPTS / "validate_bundle.py", "invest_shared_validate_bundle_test")

        # 1) S1 catches CN operating_revenue < 0.5 * total_revenue; S4 exempts net_profit FY < Q3
        bad_cn = {
            "schema_version": "1.0",
            "meta": {"code": "002027.SZ", "market": "cn", "currency": "CNY", "data_through": "FY2025"},
            "fields": {
                "total_revenue": {"unit": "CNY_mn", "cumulative": True, "values": {
                    "FY2025Q3": {"value": 9600.0, "source": {"tier": "L1"}},
                    "FY2025": {"value": 12758.7, "source": {"tier": "L1"}},
                }},
                "operating_revenue": {"unit": "CNY_mn", "cumulative": True, "values": {
                    "FY2025Q3": {"value": 9600.0, "source": {"tier": "L1"}},
                    "FY2025": {"value": 2857.74, "source": {"tier": "L1"}},
                }},
                "operating_cost": {"unit": "CNY_mn", "cumulative": True, "values": {
                    "FY2025Q3": {"value": 2800.0, "source": {"tier": "L1"}},
                    "FY2025": {"value": 3765.85, "source": {"tier": "L1"}},
                }},
                "parent_net_profit": {"unit": "CNY_mn", "cumulative": True, "values": {
                    "FY2025Q3": {"value": 4240.48, "source": {"tier": "L1"}},
                    "FY2025": {"value": 2946.33, "source": {"tier": "L1"}},  # Q4 real loss, must NOT trigger S4!
                }},
            },
            "issues": ["operating_revenue@FY2025: noted"],
        }
        rep = dq.evaluate_bundle(bad_cn)
        self.assertEqual(rep["grade"], "red")
        self.assertFalse(rep["gate_passed"])
        by_id = {c["id"]: c["status"] for c in rep["sanity_checks"]}
        self.assertEqual(by_id["S1"], "HARD_FAIL")
        self.assertEqual(by_id["S4"], "HARD_FAIL")  # operating_revenue FY2025 < Q3

        # Validate bundle must still report HARD_FAIL even when issues mentions operating_revenue
        std_fields = vb.load_fields(REPO_ROOT / "skills" / "invest-shared" / "standard-fields.json")
        errors, _warns, _gaps = vb.validate(bad_cn, std_fields)
        self.assertTrue(any("[data_quality/S1]" in e for e in errors))

        # 2) Fix operating_revenue -> S1 & S4 PASS even though parent_net_profit FY2025 < FY2025Q3
        good_cn = dict(bad_cn)
        good_cn["fields"] = dict(bad_cn["fields"])
        good_cn["fields"]["operating_revenue"] = {"unit": "CNY_mn", "cumulative": True, "values": {
            "FY2025Q3": {"value": 9600.0, "source": {"tier": "L1"}},
            "FY2025": {"value": 12758.7, "source": {"tier": "L1"}},
        }}
        rep_ok = dq.evaluate_bundle(good_cn)
        by_id_ok = {c["id"]: c["status"] for c in rep_ok["sanity_checks"]}
        self.assertEqual(by_id_ok["S1"], "PASS")
        self.assertEqual(by_id_ok["S4"], "PASS")

    def test_data_quality_exchange_profile_and_missed_extract(self) -> None:
        dq = _load_mod(SHARED_SCRIPTS / "data_quality.py", "invest_shared_data_quality_test")

        # Exchange (00388.HK): gross_profit/operating_cost are industry_na, HK voluntary Q3 OCF is undisclosed -> green
        hkex = {
            "schema_version": "1.0",
            "meta": {"code": "00388.HK", "market": "hk", "currency": "HKD", "data_through": "FY2026Q3"},
            "fields": {
                "total_revenue": {"unit": "HKD_mn", "cumulative": True, "values": {
                    "FY2025Q3": {"value": 15993.0, "source": {"tier": "L1"}},
                    "FY2026Q3": {"value": 18000.0, "source": {"tier": "L1"}},
                }},
                "operating_profit": {"unit": "HKD_mn", "cumulative": True, "values": {"FY2026Q3": {"value": 11000.0, "source": {"tier": "L1"}}}},
                "parent_net_profit": {"unit": "HKD_mn", "cumulative": True, "values": {"FY2026Q3": {"value": 9500.0, "source": {"tier": "L1"}}}},
                "net_profit": {"unit": "HKD_mn", "cumulative": True, "values": {"FY2026Q3": {"value": 9600.0, "source": {"tier": "L1"}}}},
            },
        }
        r_hkex = dq.evaluate_bundle(hkex)
        self.assertEqual(r_hkex["industry_profile"], "exchange_or_financial")
        self.assertEqual(r_hkex["grade"], "green")
        self.assertTrue(r_hkex["gate_passed"])
        reasons = {it["field"]: it["reason_code"] for it in r_hkex["items"]}
        self.assertEqual(reasons["gross_profit"], "industry_na")
        self.assertEqual(reasons["operating_cash_flow"], "undisclosed")

        # Missing FY2025Q3 YoY revenue with local 2026_q3.txt -> blocking missed_extract -> red
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "00700_2026_q3.txt").write_text("dummy", encoding="utf-8")
            hk_miss = {
                "schema_version": "1.0",
                "meta": {"code": "00700.HK", "market": "hk", "currency": "CNY", "data_through": "FY2026Q3"},
                "fields": {
                    "total_revenue": {"unit": "CNY_mn", "cumulative": True, "values": {
                        "FY2026Q3": {"value": 608579.0, "source": {"tier": "L1"}},
                    }},
                    "operating_cost": {"unit": "CNY_mn", "cumulative": True, "values": {"FY2026Q3": {"value": 262970.0, "source": {"tier": "L1"}}}},
                    "gross_profit": {"unit": "CNY_mn", "cumulative": True, "values": {"FY2026Q3": {"value": 345609.0, "source": {"tier": "L1"}}}},
                    "operating_profit": {"unit": "CNY_mn", "cumulative": True, "values": {"FY2026Q3": {"value": 200000.0, "source": {"tier": "L1"}}}},
                    "parent_net_profit": {"unit": "CNY_mn", "cumulative": True, "values": {"FY2026Q3": {"value": 180000.0, "source": {"tier": "L1"}}}},
                    "net_profit": {"unit": "CNY_mn", "cumulative": True, "values": {"FY2026Q3": {"value": 182000.0, "source": {"tier": "L1"}}}},
                },
            }
            r_miss = dq.evaluate_bundle(hk_miss, materials_dir=td)
            self.assertEqual(r_miss["grade"], "red")
            self.assertFalse(r_miss["gate_passed"])
            self.assertEqual(r_miss["items"][0]["reason_code"], "missed_extract")
            self.assertEqual(r_miss["items"][0]["period"], "FY2025Q3")

    def test_hydrate_core_dq_deterministic_renderers(self) -> None:
        hc = _load_mod(SHARED_SCRIPTS / "hydrate_core.py", "invest_shared_hydrate_core_test")
        dq = _load_mod(SHARED_SCRIPTS / "data_quality.py", "invest_shared_data_quality_test")
        hkex = {
            "schema_version": "1.0",
            "meta": {"code": "00388.HK", "market": "hk", "currency": "HKD", "data_through": "FY2026Q3"},
            "fields": {
                "total_revenue": {"unit": "HKD_mn", "cumulative": True, "values": {
                    "FY2025Q3": {"value": 15993.0, "source": {"tier": "L1"}},
                    "FY2026Q3": {"value": 18000.0, "source": {"tier": "L1"}},
                }},
                "operating_profit": {"unit": "HKD_mn", "cumulative": True, "values": {"FY2026Q3": {"value": 11000.0, "source": {"tier": "L1"}}}},
                "parent_net_profit": {"unit": "HKD_mn", "cumulative": True, "values": {"FY2026Q3": {"value": 9500.0, "source": {"tier": "L1"}}}},
                "net_profit": {"unit": "HKD_mn", "cumulative": True, "values": {"FY2026Q3": {"value": 9600.0, "source": {"tier": "L1"}}}},
            },
        }
        rep = dq.evaluate_bundle(hkex)
        badge = hc.render_dq_badge(rep)
        self.assertIn("数据完整度", badge)
        self.assertIn("🟢 数据完整", badge)

        injected = hc.inject_dq_badge("# 港交所财报拆解\n\n正文", rep)
        self.assertIn("**数据完整度**", injected)

        used: list[int] = []
        dash = hc.annotate_missing_dash("gross_profit", "FY2026Q3", rep, used)
        self.assertTrue(dash.startswith("—⁽"))
        self.assertEqual(len(used), 1)
        legend = hc.render_dq_table_footnotes(used, rep)
        self.assertIn("行业不适用", legend)

        sec = hc.render_dq_gap_section(rep, ring="teardown")
        self.assertIn("## 数据缺失与口径异常清单", sec)
        self.assertIn("行业不适用", sec)

        rollup = hc.render_dq_workup_rollup(rep)
        self.assertIn("数据质量体检摘要", rollup)


if __name__ == "__main__":
    unittest.main()
