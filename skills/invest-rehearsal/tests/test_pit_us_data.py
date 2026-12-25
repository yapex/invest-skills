"""Point-in-time freshness and cutoff guard tests for pit_us_data.py."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pit_us_data  # noqa: E402


def test_extract_ttm_flow_rejects_stale_discontinued_dividends():
    rows = [
        {"_date": "2024-03-31", "fp": "Q1", "filed": "2024-05-01", "OperatingCashFlow": 500.0},
        {"_date": "2023-12-31", "fp": "FY", "filed": "2024-02-20", "OperatingCashFlow": 2000.0},
        {"_date": "2021-12-31", "fp": "FY", "filed": "2022-02-20", "DividendsPaid": 300.0},
    ]
    val, filed = pit_us_data.extract_ttm_flow(rows, "DividendsPaid", as_of="2024-05-01", max_lag_days=200)
    assert val is None and filed is None


def test_extract_ttm_flow_strict_latest_detects_missing_current_ni():
    rows = [
        {"_date": "2024-06-30", "fp": "Q2", "filed": "2024-08-01", "Revenue": 1000.0},
        {"_date": "2024-03-31", "fp": "Q1", "filed": "2024-05-01", "Revenue": 500.0, "NetIncome": 80.0},
        {"_date": "2023-12-31", "fp": "FY", "filed": "2024-02-20", "Revenue": 2000.0, "NetIncome": 300.0},
        {"_date": "2023-03-31", "fp": "Q1", "filed": "2023-05-01", "Revenue": 480.0, "NetIncome": 75.0},
    ]
    val, filed = pit_us_data.extract_ttm_flow(
        rows, "NetIncome", as_of="2024-08-01", max_lag_days=200, strict_latest=True
    )
    assert val is None and filed is None


def test_extract_ttm_flow_rejects_future_rows_and_stale_prev_fy():
    future_rows = [
        {"_date": "2025-03-31", "fp": "Q1", "filed": "2025-05-01", "NetIncome": 999.0},
        {"_date": "2024-03-31", "fp": "Q1", "filed": "2024-05-01", "NetIncome": 100.0},
        {"_date": "2023-12-31", "fp": "FY", "filed": "2024-02-20", "NetIncome": 400.0},
        {"_date": "2023-03-31", "fp": "Q1", "filed": "2023-05-01", "NetIncome": 90.0},
    ]
    val, _ = pit_us_data.extract_ttm_flow(future_rows, "NetIncome", as_of="2024-05-01", max_lag_days=200)
    assert val == 410.0

    stale_prev_fy_rows = [
        {"_date": "2024-06-30", "fp": "Q2", "filed": "2024-08-01", "DividendsPaid": 50.0},
        {"_date": "2021-12-31", "fp": "FY", "filed": "2022-02-20", "DividendsPaid": 100.0},
    ]
    val2, filed2 = pit_us_data.extract_ttm_flow(stale_prev_fy_rows, "DividendsPaid", as_of="2024-08-01", max_lag_days=200)
    assert val2 is None and filed2 is None


def test_select_fresh_shares_rejects_future_dates():
    bal_rows = [
        {"_date": "2025-01-15", "filed": "2025-01-20", "CommonSharesOutstanding": 9.9e9},
        {"_date": "2024-09-28", "filed": "2024-11-01", "CommonSharesOutstanding": 5.0e9},
    ]
    inc_rows = [
        {"_date": "2025-01-15", "filed": "2025-01-20", "WeightedAverageSharesDiluted": 9.8e9},
    ]
    val, filed, src = pit_us_data.select_fresh_shares(bal_rows, inc_rows, "2024-11-05")
    assert val == 5.0e9
    assert filed == "2024-11-01"
    assert src == "CommonSharesOutstanding@2024-09-28"


def test_pick_winning_tag_value_enforces_as_of_and_instant_filter():
    facts = {
        "us-gaap": {
            "CashAndCashEquivalentsAtCarryingValue": {
                "units": {
                    "USD": [
                        {"form": "10-K", "end": "2018-09-29", "filed": "2018-11-05", "val": 250.0},
                        {"form": "10-K", "end": "2018-09-29", "filed": "2020-10-30", "val": 999.0},
                        {"form": "10-K", "end": "2018-09-29", "start": "2017-10-01", "filed": "2018-11-06", "val": 777.0},
                    ]
                }
            }
        }
    }
    val, tag, filed = pit_us_data.pick_winning_tag_value(
        facts,
        (("us-gaap", "CashAndCashEquivalentsAtCarryingValue"),),
        "2018-09-29",
        is_instant=True,
        as_of="2019-01-01",
    )
    assert val == 250.0
    assert tag == "CashAndCashEquivalentsAtCarryingValue"
    assert filed == "2018-11-05"


def test_lookup_us10y_refreshes_stale_current_year_cache(tmp_path: Path, monkeypatch):
    cur_yr = date.today().year
    csv_path = tmp_path / f"{cur_yr}.csv"
    csv_path.write_text(f"Date,10 Yr\n01/05/{cur_yr},4.10\n", encoding="utf-8")

    refreshed_calls: list[bool] = []

    def fake_fetch(year: int, cache_dir: Path, *, force_refresh: bool = False) -> Path:
        refreshed_calls.append(force_refresh)
        if force_refresh and year == cur_yr:
            csv_path.write_text(
                f"Date,10 Yr\n01/05/{cur_yr},4.10\n06/15/{cur_yr},4.55\n",
                encoding="utf-8",
            )
        return csv_path

    monkeypatch.setattr(pit_us_data, "fetch_treasury_10y_csv", fake_fetch)
    rate, iso = pit_us_data.lookup_us10y_as_of(f"{cur_yr}-06-20", tmp_path)
    assert True in refreshed_calls
    assert iso == f"{cur_yr}-06-15"
    assert abs(rate - 0.0455) < 1e-6
