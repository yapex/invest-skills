"""
复合年增长率计算器
CAGR = (终值/初值)^(1/n) - 1
衡量一段时间内的平均年增长率
"""

REQUIRED_FIELDS = ["total_revenue"]
SUPPORTED_MARKETS = ["A", "HK", "US"]

import re


def _cagr_years(index):
    """按首末期间标签提取真实年跨度（如 FY2021..FY2025 → 4），缺 4 位年份或非递增时回退 len - 1。"""
    def _year(label):
        m = re.search(r"(\d{4})", str(label))
        return int(m.group(1)) if m else None

    if len(index) >= 2:
        y0, y1 = _year(index[0]), _year(index[-1])
        if y0 is not None and y1 is not None and y1 > y0:
            return y1 - y0
    return len(index) - 1


def calculate(data):
    """
    计算复合年增长率 CAGR

    公式: CAGR = (终值/初值)^(1/n) - 1
    n 为首末之间的年数，返回单值（标量）

    Args:
        data: dict[str, pd.Series] - 字段数据，Series index 为年份

    Returns:
        pd.Series - 仅最新年份有值的 Series
    """
    from pathlib import Path
    import sys

    calc_dir = str(Path(__file__).resolve().parent)
    if calc_dir not in sys.path:
        sys.path.insert(0, calc_dir)
    from _series_compat import isna, make_series

    series = data["total_revenue"].dropna()

    if len(series) < 2:
        return make_series(dtype=float)

    start_value = series.iloc[0]
    end_value = series.iloc[-1]

    if start_value <= 0 or end_value <= 0 or isna(start_value) or isna(end_value):
        return make_series(dtype=float)

    n = _cagr_years(series.index)
    if n <= 0:
        return make_series(dtype=float)
    cagr = (end_value / start_value) ** (1 / n) - 1

    result = make_series(dtype=float)
    result[series.index[-1]] = float(cagr)
    return result
