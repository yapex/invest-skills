# 数据包契约（data-bundle.md）

> 数据包 = **单公司 × 多报告期**标准字段值 + 来源定位 + 缺口登记。校验：`python3 scripts/validate_bundle.py bundle.json --requirements <skill>/data-requirements.md`；差集：`scripts/requirements_diff.py`；溯源核对：`scripts/check_sources.py --root <dir>`。

## 0. 获取与复用（生产者中立契约）

1. **发现与备包**：缺 `bundle.json` 时优先调用遵循本契约的**生产者** skill 构建（优先超集包），禁跳过生产者手拼 JSON；无生产者时按 `data-requirements.md` 自备（或走 `raw_inputs.json`）。
2. **两步快检复用**：同时满足 ① `meta.as_of` 为当日（或当日构建且为最近交易日）② `meta.data_through` 覆盖目标期 ③ 目标 skill `scripts/validate_market.py <bundle.json>` 返回 `exit 0` 即可复用；否则重建（盘中 `meta.as_of` 须标明，禁用作收盘价）。

## 1. 结构示例

```json
{
  "schema_version": "1.0",
  "meta": {
    "company": "贵州茅台", "code": "sh600519", "market": "cn",
    "currency": "CNY", "report_type": "quarterly",
    "data_through": "FY2026Q3", "as_of": "2026-12-01",
    "fiscal_year_end": "12-31", "fiscal_calendar": "calendar"
  },
  "fields": {
    "tax_surcharge": {
      "unit": "CNY_mn", "cumulative": true,
      "values": {
        "FY2026Q3": {"value": 1234.5, "period_end": "2026-09-30", "source": {"tier": "L1", "file": "sh600519/2026q3.txt", "line": 977}},
        "FY2025Q3": {"value": 1100.0, "period_end": "2025-09-30", "source": {"tier": "L2", "provider": "westock"}}
      }
    },
    "capital_expenditure": {
      "unit": "CNY_mn", "cumulative": true,
      "values": {"FY2026Q3": {"value": null, "period_end": "2026-09-30"}}
    }
  },
  "market_series": {
    "close": {"unit": "CNY_ps", "freq": "daily", "adjust": "none", "source": {"tier": "L2", "provider": "exchange_quotes"}, "values": {"2026-01-02": 1500.0}}
  },
  "issues": ["缺 capital_expenditure@FY2026Q3：原文该行未找到"]
}
```

## 2. `meta` 字段（未标「可选」均必填）

| 键 | 规则 |
|---|---|
| `company` / `code` / `market` | 公司名、规范码（`sh600519`/`hk00700`/`msft`）、`cn`/`hk`/`us` |
| `currency` / `quote_currency` | `currency` 为 ISO 4217 报表币种；`quote_currency` 可选（缺省=`currency`） |
| `fx_rate` / `fx_date` | 可选：`1 quote_currency = fx_rate currency` 及 `YYYY-MM-DD` |
| `data_through` / `as_of` | 最新报告期（行情字段以此为键）与生产日期 `YYYY-MM-DD` |
| `report_type` / `fiscal_label` / `period_end` | 可选；声明 `fiscal_label` 须配 `period_end` 校验落键 |
| `fiscal_year_end` / `fiscal_calendar` | `market=us` 必填 `MM-DD`；`calendar`（±5 天，默认）/ `52_53_week`（±7 天） |
| `disclosures` | 含 `market_series.pe_ttm` 时必填：`{报告期: 首次披露日 YYYY-MM-DD}`（≤ `as_of`） |
| `intended_skills` / `capabilities` | 可选：目标 skill 数组（非目标缺口降 WARN，结构与口径错误不降级）；`{"python","web","line_numbers"}` 布尔映射 |

## 3. 期间键与财年核对

- 唯一推荐财年键 `FY{YYYY}` / `FY{YYYY}H{1|2}` / `FY{YYYY}Q{1..4}`，每期必填 `period_end`；兼容旧日历键但包内禁混用（迁移：`scripts/migrate_keys.py`）。
- **互斥与封闭**：同 `period_end` 禁并存无关联期间键；同 `FY` 内 `Q4`/`H2` 期末必等于 `FY` 期末，并存须带 `"alias_of": "FY{YYYY}"`（下游禁重复计入）。
- 声明 `fiscal_year_end` 时按其回推季末校验每期 `period_end`；声明 `fiscal_label`+`period_end` 须与 `data_through` 一致。

## 4. `fields`、`0.0` vs `null` 与来源

| 键 | 规则 |
|---|---|
| 字段名 | 仅限 `standard-fields.json` 标准名（禁用外部别名）；毛/净 CapEx、GAAP/经调整仅填单口径并在 `note` 注明 |
| `unit` | `{currency}`/`_k`/`_mn`/`_bn`/`_ps` 或 `shares`/`shares_mn`；前缀须匹配 `meta.currency`（`statement=market` 可用 `quote_currency`） |
| `cumulative` | `income`/`cashflow` 必 `true`；`balance`/`market` 必 `false` |
| `values` / `single_quarter` / `basis` | `{期间键: {value, source, period_end, [alias_of]}}`；`single_quarter` 须与累计差容差 `max(1%, 0.5 unit)` 内；`deferred_revenue` 用单一口径 `basis`（`current`/`total`） |

- **`0.0` vs `null`**：`0.0` 必带 `source` 或 `"asserted_zero": true`；`null` 表示缺失（无 `source`，登记 `issues`）。
- **`source`**：财报科目仅认 L1（`file`+`line`，或 `anchor: "section"` 验 `file`+`section`+≥6 字 `quote`）/ L2（`provider`），禁 L3；行情可到 L3。渲染本必填 `render_of`；`check_sources.py` 仅 `MISMATCH` 时 `exit 1`。

## 4b. `market_series` 与 `pe_ttm`

- **`market_series`**（可选）：`freq`（`daily`/`weekly`/`monthly`）、`adjust`（仅 `close`，PE/市值限 `none`，含 `pe_ttm` 且非 `none` → ERROR）、`currency`/`unit`（另支持 `ratio`/`pct`）、`source`、`values`（日期 ≤ `as_of`）。
- **`pe_ttm`**：`close@d × d时点已披露最新 total_shares ÷ TTM(d) 归母净利`（按 `meta.disclosures` 防未来）；`unit="ratio"`；双币种必在 `source` 同级加 `note` 注明汇率与日期；`method` 必填 `contract` / `price_over_ttm_eps` / `adjusted`（非 `contract` 必带 `note`）。

## 4c. 口径派生与缺省

- **比率分母收入**（`bundle_io.revenue_for_ratios`）：`cn` 优先 `operating_revenue` 回落 `total_revenue`；`hk`/`us` 优先 `total_revenue` 回落 `operating_revenue`（两端同字段）。
- **派生值 `derived: true`**：禁作自证类校验分母（脚本 `SKIP`）；缺值禁按 0 算（临时按 0 计必标 `⚠按0计` 并将 verdict 降「不判」）。

## 5. `issues` 与需求单（`data-requirements.md`）

- 必需字段或 `market_series` 缺失/期数不足/缺同比基期**必须**登记 `issues`（未登记 ERROR，登记后 exit 0 照打缺口；多余登记 WARN）。仅认两种结构化写法：`缺 <field>@<period>：原因` 或 `缺 <field>@<p1> / @<p2>（原因）`（无期间：`缺 <field>：原因`）。
- `data-requirements.md` 内用 `json` 块声明 `required`/`optional`/`market_series`：`min_periods`（默认 1）、`need_yoy_base`（默认 `true`）、`markets`、`any_of`、`severity`（`blocking`→ERROR / `degraded`→WARN / `optional`→INFO；已登记一律合规）。

## 6. 合并、退出码与第二入口

- **`bundle_io.merge_bundles(base, patch)`**：只补 `null`/缺失，不覆盖有值，`issues` 取并集。
- **退出码**：`validate_bundle.py`（0 合规 / 1 ERROR / 2 读入失败）；`migrate_keys.py`（0 成功 / 1 `--check` 有差 / 2 拒绝迁移或冲突 / 3 读入失败）。
- **第二入口 `raw_inputs.json`**（可选）：仅持财报原文时按 [`../earnings-teardown/references/raw_inputs.md`](../earnings-teardown/references/raw_inputs.md) 构建喂 `calc_verify.py`（顶层 `periods` 与 `fields` 互斥，定位改用 `locator`，过三市场 `blocking` 硬闸）。
