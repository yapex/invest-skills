"""销售收现比计算器（R014）

公式：
    收现比 = (营业收入 − 应收账款增加额 + 递延收入增加额) ÷ 营业收入

口径说明：
- 港股财报采用间接法，不直接披露「销售商品、提供劳务收到的现金」；
  本式用应收与递延收入的变动还原客户实际付现，属于自算近似。
- 未还原增值税：港股营业收入不含增值税，分子同样未加税，故与 1.0 基准可比；
  不得与 A 股「收现比（含税，基准 1.13）」直接横比。
- 递延收入取「流动 + 非流动」合计（含合同负债与可退还预付款）。
- 首个年份没有上期数，返回 NaN。
"""

REQUIRED_FIELDS = ["total_revenue", "accounts_receivable", "deferred_revenue"]
SUPPORTED_MARKETS = ["HK"]


def calculate(data):
    import pandas as pd

    rev = data["total_revenue"].astype(float)
    ar = data["accounts_receivable"].astype(float)
    defer = data["deferred_revenue"].astype(float)

    # 输入可能给倒序年份；先按年份升序，再算 diff()，
    # 否则「应收增加额」会被算成减少额，符号整体反转。
    idx = rev.index.union(ar.index).union(defer.index).sort_values()
    rev, ar, defer = rev.reindex(idx), ar.reindex(idx), defer.reindex(idx)

    d_ar = ar.diff()
    d_defer = defer.diff()
    ratio = (rev - d_ar + d_defer) / rev.replace(0.0, float("nan"))

    return ratio
