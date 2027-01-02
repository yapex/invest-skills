"""P0 regression tests for 002027.SZ CN annual statement anchoring & revenue fallback."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHARED_SCRIPTS = ROOT / "invest-shared" / "scripts"
DP_SCRIPTS = ROOT / "data-pipeline" / "scripts"
ET_SCRIPTS = ROOT / "earnings-teardown" / "scripts"


def test_cn_numbered_consolidated_income_statement_beats_quarterly_summary() -> None:
    prev_path = list(sys.path)
    try:
        sys.path.insert(0, str(DP_SCRIPTS))
        from builders import filings_fallback as ff  # noqa: E402
    finally:
        sys.path[:] = prev_path

    sample_text = """
分众传媒信息技术股份有限公司2025 年年度报告全文
八、分季度主要财务指标
单位：元
第一季度
第二季度
第三季度
第四季度
营业收入
2,857,740,968.87
3,254,615,736.23
3,494,369,912.65
3,151,969,924.41

3、合并利润表
单位：元
项目
2025 年度
2024 年度
一、营业总收入
12,758,696,542.16
12,262,102,807.88
其中：营业收入
12,758,696,542.16
12,262,102,807.88
二、营业总成本
7,053,418,574.00
7,182,957,152.13
其中：营业成本
3,765,853,270.00
4,136,938,800.00
"""
    doc = ff._compact(sample_text.splitlines())
    hit_tot, err_tot = ff._extract_cn_field_from_doc(doc, "total_revenue", "002027_2025_an.txt")
    hit_op, err_op = ff._extract_cn_field_from_doc(doc, "operating_revenue", "002027_2025_an.txt")
    assert err_tot is None and hit_tot is not None
    assert err_op is None and hit_op is not None
    assert abs(hit_tot.value_mn - 12758.6965) < 0.01
    assert abs(hit_op.value_mn - 12758.6965) < 0.01


def test_revenue_for_ratios_and_rolling_window_fallback_on_corrupt_cn_operating_revenue() -> None:
    prev_path = list(sys.path)
    try:
        sys.path.insert(0, str(SHARED_SCRIPTS))
        import bundle_io  # noqa: E402
    finally:
        sys.path[:] = prev_path

    bundle = {
        "meta": {"code": "002027", "market": "cn", "currency": "CNY", "data_through": "FY2025"},
        "fields": {
            "total_revenue": {
                "unit": "CNY_mn",
                "cumulative": True,
                "values": {
                    "FY2024": {"value": 12262.10},
                    "FY2025": {"value": 12758.70},
                },
            },
            "operating_revenue": {
                "unit": "CNY_mn",
                "cumulative": True,
                "values": {
                    "FY2024": {"value": 2729.53},
                    "FY2025": {"value": 12500.00},
                },
            },
        },
    }
    v24, f24 = bundle_io.revenue_for_ratios(bundle, "FY2024")
    assert f24 == "total_revenue" and abs(v24 / 1e6 - 12262.10) < 0.01

    v25, f25 = bundle_io.revenue_for_ratios(bundle, "FY2025")
    assert f25 == "operating_revenue" and abs(v25 / 1e6 - 12500.00) < 0.01

    prev_path = list(sys.path)
    saved_ms = sys.modules.pop("market_specs", None)
    try:
        sys.path.insert(0, str(ET_SCRIPTS))
        spec = importlib.util.spec_from_file_location("p0_test_rw", ET_SCRIPTS / "_rolling_window.py")
        assert spec and spec.loader
        rw = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rw)
        rw_v24, rw_f24 = rw._rev_in_keys(bundle, ["FY2024"], "operating_revenue")
        assert rw_f24 == "total_revenue" and abs(rw_v24 / 1e6 - 12262.10) < 0.01
        rw_v25, rw_f25 = rw._rev_in_keys(bundle, ["FY2025"], "operating_revenue")
        assert rw_f25 == "operating_revenue" and abs(rw_v25 / 1e6 - 12500.00) < 0.01
    finally:
        sys.path[:] = prev_path
        sys.modules.pop("market_specs", None)
        if saved_ms is not None:
            sys.modules["market_specs"] = saved_ms
