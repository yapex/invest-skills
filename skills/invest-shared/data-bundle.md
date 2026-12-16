# 数据包契约（data-bundle.md）

> 数据包 = **单公司 × 多报告期**标准字段值 + 来源定位 + 缺口登记。业务 skill 仅认本格式；**生产者**按此写包，校验器：`python3 scripts/validate_bundle.py bundle.json --requirements <skill>/data-requirements.md`。
> **跨 skill 复用先算差集**：`python3 scripts/requirements_diff.py bundle.json --src <A.md> --dst <B.md>`。
> **溯源锚核对**：`python3 scripts/check_sources.py bundle.json --root <材料根目录>`（独立校验，不读文件不进 `validate_bundle`）。无 Python 环境时按 §4–§5 人工逐条核对。

## 0. 获取与复用合规数据包（生产者中立契约）

1. **发现与备包优先级**：缺 `bundle.json` 时，先查环境内是否有声明遵循本契约的**生产者** skill；有则由其按目标需求单构建（优先超集包以利跨 skill 复用），禁跳过生产者手拼 JSON；无则由调用方按 `data-requirements.md` 自备（或走 `raw_inputs.json`）。
2. **两步快检复用**：工作目录或本地库已有 `bundle.json` 时，同时满足三条件即可复用，否则重建（用户要求刷新或有新财报发布时直接重建）：
   1. `meta.as_of` 为当日，或该包当日构建且 `meta.as_of` 为最近有效交易日；
   2. `meta.data_through` 覆盖目标报告期；
   3. 目标 skill `scripts/validate_market.py <bundle.json>` 返回 `exit 0`。
   - **盘中提示**：`meta.as_of` 为盘中时点须显式标注，禁用作收盘价断言。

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

## 2. `meta` 字段（除标「可选」外均必填）

| 键 | 规则 |
|---|---|
| `company` / `code` / `market` | 公司名、规范码（`sh600519`/`hk00700`/`msft`）、`cn`/`hk`/`us` |
| `currency` / `quote_currency` | `currency` 为 ISO 4217 报表币种；`quote_currency` 可选（行情币种，缺省= `currency`） |
| `fx_rate` / `fx_date` | 可选（双币种时推荐）：`1 quote_currency = fx_rate currency` 及汇率日期 `YYYY-MM-DD` |
| `data_through` / `as_of` | 最新报告期（行情字段以此为键）与生产日期 `YYYY-MM-DD` |
| `report_type` | 可选：`quarterly` / `half_year` / `annual` |
| `fiscal_label` / `period_end` | 可选；声明 `fiscal_label`（如 `"FY2026 Q3"`）须配 `period_end`（`YYYY-MM-DD`）用于校验期间落键 |
| `fiscal_year_end` | **`market=us` 必填**（`"MM-DD"`）；声明即按它校验每期 `period_end` |
| `fiscal_calendar` | 可选：`"calendar"`（容差 ±5 天，默认）/ `"52_53_week"`（容差 ±7 天） |
| `disclosures` | 含 `market_series.pe_ttm` 时必填：`{报告期: 首次披露日 YYYY-MM-DD}`（不晚于 `as_of`） |
| `intended_skills` | 可选，字符串数组（如 `["earnings-teardown"]`），用于跨 skill 非目标缺口降级为 WARN |
| `capabilities` | 可选：`{"python": bool, "web": bool, "line_numbers": bool}`，未知键报 WARN，非布尔报 ERROR |

**一包多单降级**：传 `--target <skill>` 或声明 `meta.intended_skills`（优先级：`--target` > `intended_skills` > `--requirements` 路径推断）时，相对**非目标需求单**的「缺字段 / 期数不足 / 同比基期无值且未登记」ERROR 降级为 `[非目标 skill]` WARN；格式、币种、单位、期间、财年落键、`basis`、`single_quarter`、`pe_ttm`、`close.adjust`、SG&A 互斥、`0` 溯源、来源层级、`issues` 类型**一律不降级**。

## 3. 期间键与财年核对

- **唯一推荐财年键**：`FY{YYYY}` / `FY{YYYY}H{1|2}` / `FY{YYYY}Q{1..4}`（`YYYY` 为公司财年标签）。每期**必须**含 `period_end`（缺则 ERROR）。旧日历键（`2026Q3`）兼容但包内**禁混用**（混用 ERROR）；迁移走 `scripts/migrate_keys.py [--in-place] [--check]`（非日历财年拒绝自动迁移并 exit 2）。`bundle_io.series` 统一输出 `FY` 键。
- **互斥与合并（两条）**：
  1. **期末唯一**：同 `period_end` 不得有两个无关联期间键并存。
  2. **FY 封闭**：同一 `FY{YYYY}` 内 `Q4`/`H2` 的 `period_end` 必须等于 `FY` 期末；相等且并存时，`Q4`/`H2` 必须带 `"alias_of": "FY{YYYY}"`（单期或字段级；缺 `alias_of` 报 ERROR；不等报 ERROR）。下游不得把 Q4 与 FY 当两期重复计入序列。
- **`fiscal_year_end` 校验**：按 `fiscal_year_end` 回推各季末校验每期 `period_end`（`calendar` ±5 天、`52_53_week` ±7 天）；若声明 `meta.fiscal_label` + `meta.period_end` 须与 `data_through` 一致，否则 ERROR。

## 4. `fields` 规则

| 键 | 规则 |
|---|---|
| 字段名 | 仅限 `standard-fields.json` 标准名（出现外部名报错） |
| `unit` | `{currency}` / `_k` / `_mn` / `_bn` / `_ps`；股本用 `shares` / `shares_mn`。前缀须等于 `meta.currency`（`statement=market` 可用 `meta.quote_currency`） |
| `cumulative` | `income`/`cashflow` 必须 `true`（累计口径，单季由业务 skill 倒算）；`balance`/`market` 必须 `false` |
| `values` | `{期间键: {value, source, period_end, [alias_of]}}` |
| `single_quarter` | 可选，仅限 `income`/`cashflow` 并列存原文单季列；同期间须满足 `single_quarter[p] ≈ values[p] − values[上一累计期]`（容差 `max(1%, 0.5 unit)`，超差 ERROR；缺基期不报错；不抓跨字段混列） |
| `basis` | 可选，仅 `deferred_revenue` 用 `basis_enum`（`current`/`total`）；全字段必须单一口径（混填/非法值 ERROR，全缺 WARN） |

### 值、来源与定位

- **`0.0` vs `null`**：`0.0` = 已核实为零，**必须**带 `source` 或 `"asserted_zero": true`（均无 → ERROR）；`null` = 缺失（不带 `source`，记入 `issues`）。
- **`source`**：财报科目仅认 `L1`（需 `file`+`line`）/ `L2`（需 `provider`），禁 L3；行情可到 `L3`。`quote`/`column`/`render_of` 为可选溯源锚（`file` 为渲染本时必填 `render_of`；`quote` ≥6 字符；`column` ∈ `cur`/`prev`/`na`），由 `scripts/check_sources.py --root <dir> [--tolerance 2]` 独立核对（仅在存在 `MISMATCH` 时 exit 1）。
- **`source.anchor`**：`"line"`（缺省，验 `file`+`line`）或 `"section"`（流式无行号环境：验 `file`+`section`+≥6 字 `quote`，不验 `line`）。

## 4b. `market_series`（可选顶层对象）

| 键 | 规则 |
|---|---|
| `freq` | `"daily"` / `"weekly"` / `"monthly"` |
| `adjust` | 可选（仅 `close`）：`none`（缺省）/ `qfq` / `hfq`。PE/市值/回撤限 `none`（未声明 WARN；含 `pe_ttm` 且 `close.adjust != none` → ERROR） |
| `currency` / `unit` | `currency` 缺省取 `meta.quote_currency`→`meta.currency`，须与 `unit` 货币前缀一致；`unit` 另支持 `ratio` / `pct` |
| `source` | 规则同 `fields` |
| `values` | `{"YYYY-MM-DD": number \| null}`，日期不晚于 `meta.as_of` |

## 4c. `pe_ttm` 口径（逐点 TTM + 披露日闸门）

- **公式**：`pe_ttm(d) = close@d × d时点已披露最新期末已发行股本(total_shares) ÷ TTM(d) 归母净利`；`TTM(d) = 最近FY + P期累计 − P上年同期累计`（按 `meta.disclosures` 严格防未来函数；缺基期写 `null` 并记 `issues`）。
- **币种与单位**：`unit` 固定 `ratio`；`meta.quote_currency != meta.currency` 时须按 `as_of` 汇率折算并在 `source` 同级加 `note` 写明汇率与日期（缺 `note` ERROR）。
- **`meta.disclosures`**：存在 `pe_ttm` 时必填（缺则 ERROR）；日期不得晚于 `meta.as_of`。
- **`pe_ttm.method`（必填枚举）**：`contract`（默认契约式）/ `price_over_ttm_eps` / `adjusted`（非 `contract` 必须写 `note` 说明差异或剔除项，缺 `method` 或缺 `note` ERROR）。

## 4d. 口径派生与缺省

1. **比率分母收入（`bundle_io.revenue_for_ratios`）**：`cn` 优先 `operating_revenue` 回落 `total_revenue`；`hk`/`us` 优先 `total_revenue` 回落 `operating_revenue`；单季倒算两端同字段；全缺返回 `(None, None)`。
2. **派生值 `derived: true`**：用于反推字段（如 A 股反推 `weighted_avg_shares`），禁止用于「自证类」校验（脚本输出 `SKIP`）。
3. **缺值禁按 0 算**：`null`/缺失指标一律报 `N/A`；若下游临时按 0 计（如应付/利息）必标 `⚠按0计` 并将 verdict 降为「不判」。

## 5. `issues` 缺口登记

- 需求单要求但缺失的字段或 `market_series`（不存在 / `data_through` 无值 / 同比基期无值 / 期数不足）**必须**在 `issues` 登记，未登记 ERROR，登记后 exit 0（照常打印缺口）；多余登记（字段齐全）WARN。非必需字段 `null` 不强制登记。
- **仅认两种结构化写法**（按 ASCII 字段名与期间数字边界匹配）：
  1. `缺 <field>@<period>：原因`（允许 `@` 后 1 空格）；
  2. 多期同句：`缺 <field>@<p1> / @<p2>（原因）`；无期间缺口写 `缺 <field>：原因`。

## 6. 需求单（`data-requirements.md`）

Markdown 内放 ```json 块，字段含 `required`、`optional`、`market_series`（字段名须全在 `standard-fields.json` 内）：
- `min_periods`（默认 1）、`need_yoy_base`（默认 `true`）、`markets`（如 `["cn"]`；同字段分市场不同期数拆多条）。
- `any_of`：替代 `field` 的二选一数组（如 `["contract_liab", "deferred_revenue"]`），组内任一满足即通过；登记认 `any_of(a|b)@<period>` 或任一成员 `字段@期间`。
- `severity`（默认 `blocking`）：未登记缺口 `blocking`→ERROR、`degraded`→WARN、`optional`→INFO；已登记一律合规（同字段多条须同档）。
- `market_series`：`{metric, min_points=1, [freq]}`，缺失或不足且未登记报错。

## 7. 合并与退出码

- **`bundle_io.merge_bundles(base, patch)`**：`patch` 仅补 `base` 缺失或 `null` 处（不覆盖有值），`issues` 取并集（典型：L2 作 `base`、L1 补 `patch`）。
- **退出码**：`validate_bundle.py`（0 合规 / 1 ERROR / 2 读入失败；非目标缺口、`degraded`、`optional` 均不置 1）；`migrate_keys.py`（0 成功或无需改 / 1 `--check` 有差 / 2 拒绝迁移或键冲突 / 3 读入失败）。

## 8. 生产者实操提示

- 披露当日结构化源常滞后一期，若 `data_through` 对不上本期则本期全取原文。
- 字符串数值写入前必转 float；年报五年摘要先核左右年份列序；港股关键词用繁体（負債/溢利/回購/資本開支）。
- 毛/净 capex、GAAP/经调整口径仅填一版并在 `note` 注明，勿取平均；分部/产销量/电话会/指引等非标量随包另附。

## 9. 第二入口：`raw_inputs.json`（可选）

仅持财报原文不先建数据包时，按 [`../earnings-teardown/references/raw_inputs.md`](../earnings-teardown/references/raw_inputs.md) 写 `raw_inputs.json` 喂 `calc_verify.py`：
- 顶层含 `periods`（与 `fields` 互斥，并存或均无 exit 1），字段/期间/单位/`0.0` vs `null` 规则与本契约完全一致（复用同一套计算函数，双轨输出逐字等价）。
- 定位改用 `locator`（`tier: "line"` 验 `file`+`line`+`quote`；`tier: "section"` 验 `section`+≥6 字 `quote`）。
- 须过目标期三市场 `blocking` 硬闸（缺项即 exit 1），无 `issues` 数组。
