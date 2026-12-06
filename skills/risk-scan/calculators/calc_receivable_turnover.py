"""
应收账款周转率计算器（美股）
应收账款周转率 = 营收 / 应收账款
"""

REQUIRED_FIELDS = ["total_revenue", "accounts_receivable"]
SUPPORTED_MARKETS = ["A", "HK", "US"]

def calculate(data):
    """
    计算应收账款周转率

    公式: 应收账款周转率 = 营收 / 应收账款

    Args:
        data: dict[str, pd.Series] - 字段数据

    Returns:
        pd.Series - 计算结果
    """
    from pathlib import Path
    import sys

    calc_dir = str(Path(__file__).resolve().parent)
    if calc_dir not in sys.path:
        sys.path.insert(0, calc_dir)
    from _series_compat import make_series

    for field in REQUIRED_FIELDS:
        if field not in data:
            return make_series(dtype=float)
        if data[field].isna().all():
            return make_series(dtype=float)

    result = data["total_revenue"] / data["accounts_receivable"].replace(0, float('nan'))
    return result
