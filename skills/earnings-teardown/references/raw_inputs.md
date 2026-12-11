# 原文直提输入 `raw_inputs.json`（`calc_verify.py` 第二入口）

> 无 `bundle.json` 时按原文逐值直提 `raw_inputs.json` 喂 `scripts/calc_verify.py`，内部经 `raw_to_bundle()` 复用同一套公式，与数据包输出逐字等价。字段名/期间键/单位/`0.0` vs `null` 沿用 [`../../invest-shared/data-bundle.md`](../../invest-shared/data-bundle.md) 与 [`../../invest-shared/standard-fields.json`](../../invest-shared/standard-fields.json)。

## 1. 顶层与 `meta` / `periods` / `segments`

- 顶层仅认 `meta`（必填）、`periods`（必填，与 `fields` 互斥，并存或均无 exit 1）、`segments`（可选）。
- **`meta`**：必填 `market`（`cn`/`hk`/`us`）、`currency`、`data_through`、`fiscal_year_end`（`us` 必填 `MM-DD`）；可选 `company`、`code`、`capabilities`（`line_numbers: false` 时仅用 `section`）、`as_of`、`period_end`。
- **`periods.<期间>.<标准字段>`**：`{v, unit, locator, [derived], [note]}`；`periods.<期间>.period_end` 为期级保留字符串键（blocking 必查）。`null` 值可不写 `locator`；`derived: true` 不可作自证勾稽分母。
- **`segments.<期间>`**（可选）：`[{"name", "revenue": {v, unit, locator}, "is_sub"}]`，须含目标期与同比基期并按 `name` 配对；`is_sub: true` 不计入加总。

## 2. `locator` 两档（对应 `source.anchor`，固定转 `tier: "L1"`）

| `locator.tier` | 必填字段 | 校验行为 |
|---|---|---|
| `"line"`（缺省） | `file`、`line`（正整数）、`quote`（非空） | 缺任一 → exit 1 |
| `"section"` | `section`（非空）、`quote`（≥6 字）；建议给 `file` | 不要求也不校验 `line` |

可透传 `column`/`render_of`；`tier` 非法报 exit 1。

## 3. 三市场 `blocking` 硬闸（`scripts/market_specs.py`，缺任一 exit 1 不出数）

| 市场 | 报告类型 | blocking 字段 | 硬规则 |
|---|---|---|---|
| **cn** | 全部 | `operating_revenue`, `operating_cost`, `parent_net_profit`, `operating_cash_flow`, `total_assets`, `parent_equity`, `total_shares`, `period_end`（8 项） | 禁拿 `total_revenue` 替 `operating_revenue`；CapEx 仅现金口径 |
| **hk** | FY / H1 / Q2 / Q4 | `total_revenue`（可回落 `operating_revenue`）, `operating_cost`, `parent_net_profit`, `operating_cash_flow`, `total_assets`, `parent_equity`, `total_shares`, `period_end`（8 项） | CapEx 仅现金口径，禁替 `capital_expenditure_accrual`；核心利润无 `tax_surcharge` |
| **hk** | Q1 / Q3 季报 | `total_revenue`, `operating_cost`, `parent_net_profit`, `weighted_avg_shares`（或 `total_shares`）, `period_end`（5 项） | 缺 BS/OCF 不阻断并 stdout 明示未披露项；CapEx 允许回退 accrual 并标 `(计提口径)` |
| **us** | 全部（10-K/10-Q） | `total_revenue`, `operating_cost`, `parent_net_profit`, `operating_cash_flow`, `total_assets`, `parent_equity`, `total_shares`, `period_end`（8 项） | 必填 `meta.fiscal_year_end`；用 `sga_expense` + `rd_expense`，**严禁与 `sell_expense`/`admin_expense` 双填**；CapEx 仅现金口径 |

## 4. 退出码与最小示例

- **退出码**：`0` 合规输出｜`1` 形态/locator/blocking 错｜`2` JSON 读入错。CLI：`python3 scripts/calc_verify.py raw_inputs.json [--period FY2026Q3] [--json]`。
- **三层滚动窗口取期建议（v3.0.0）**：只需在 `periods` 中补齐「当期累计 + 同财年上期累计（Q2/Q3/FY 倒算单季用）+ 上年同期累计 + 上年年报 `FY₋₁` + 前年年报 `FY₋₂`」，`calc_verify.py` 即可自动完成 1Q 全科单季、4Q TTM（`YTD + FY₋₁ − YTD_prev`）与前两年年报对照；缺历史期时明确标出所缺期键不阻断。

```json
{
  "meta": {"company": "示例公司", "code": "sh600000", "market": "cn", "currency": "CNY", "data_through": "FY2026Q3"},
  "periods": {
    "FY2026Q3": {
      "period_end": "2026-09-30",
      "operating_revenue":   {"v": 130970.744, "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 693, "quote": "营业收入"}},
      "operating_cost":      {"v": 13645.72,   "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 701, "quote": "营业成本"}},
      "parent_net_profit":   {"v": 64467.43,   "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 806, "quote": "归属于母公司"}},
      "operating_cash_flow": {"v": 84058.98,   "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 958, "quote": "经营活动产生的现金流量净额"}},
      "total_assets":        {"v": 300000.0,   "unit": "CNY_mn", "locator": {"tier": "section", "section": "合并资产负债表", "quote": "资产总计 3,000.00"}},
      "parent_equity":       {"v": 250000.0,   "unit": "CNY_mn", "locator": {"tier": "section", "section": "合并资产负债表", "quote": "归属于母公司所有者权益"}},
      "total_shares":        {"v": 1250.08,    "unit": "shares_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 642, "quote": "股份总数"}}
    },
    "FY2025Q3": {"period_end": "2025-09-30", "operating_revenue": {"v": 128453.71, "unit": "CNY_mn", "locator": {"tier": "line", "file": "2025_q3.txt", "line": 700, "quote": "营业收入"}}}
  }
}
```
