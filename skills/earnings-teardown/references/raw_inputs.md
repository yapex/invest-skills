# 原文直提输入 `raw_inputs.json`（calc_verify 的第二条入口）

> 用途：手上有财报原文、没有（或不想先建）结构化数据包时，按原文**逐值直提**成一份 `raw_inputs.json`，
> 直接喂 `scripts/calc_verify.py`，得到与 `bundle.json` **逐位一致**的核验数。
> 字段名、期间键、单位、`0.0`/`null` 语义一律沿用 [`../../invest-shared/data-bundle.md`](../../invest-shared/data-bundle.md)；
> 本文只规定**另一层形状**（值带 locator）与两条额外纪律（locator 两档、blocking 闸门）。
> 机器校验：`calc_verify.py` 入口自带（见 §7），没有独立校验器。

## 1. 两条路的关系

| | `bundle.json` | `raw_inputs.json` |
|---|---|---|
| 形态 | `fields.<字段名>.values.<期间>.value` | `periods.<期间>.<字段名>.v` |
| 来源锚 | `source`（tier / file / line / quote / anchor…） | `locator`（tier=line / section） |
| 缺字段处置 | `issues` 登记 | 不登记；blocking 缺 → 拒绝计算，非 blocking 缺 → 该指标 N/A |
| 适用 | 多期序列、行情、跨 skill 复用 | 单期/少数期、以原文为主的即时核算 |

**两条路共用同一套公式函数，不存在第二份实现。** `calc_verify.py` 在入口把 `raw_inputs` 换成内存里的
等价 bundle（`raw_to_bundle()`），之后 `extract_period_inputs` / `calc_single_quarter` / `calc_core_profit` /
`bundle_series_summary` 原样执行——所以同一期同一公司，两条路的数只可能相同，不可能"算得不一样"。
`grep -c "def calc_core_profit" calc_verify.py` 必须恒为 1，单测锁住这条。

## 2. 顶层结构

```json
{
  "meta": {"company": "贵州茅台", "code": "sh600519", "market": "cn",
           "currency": "CNY", "data_through": "FY2026Q3",
           "capabilities": {"python": true, "web": false, "line_numbers": true}},
  "periods": {
    "FY2026Q3": {
      "period_end": "2026-09-30",
      "operating_revenue": {"v": 130970.744, "unit": "CNY_mn",
        "locator": {"tier": "line", "file": "ir-materials/sh600519/600519_贵州茅台_2026_q3.txt",
                    "line": 693, "quote": "营业收入"}},
      "operating_cost": {"v": 13645.72, "unit": "CNY_mn", "locator": {"tier": "section",
        "file": "ir-materials/sh600519/600519_贵州茅台_2026_q3.pdf",
        "section": "合并利润表", "quote": "营业成本 13,645,72"}}
    },
    "FY2025Q3": { "period_end": "2025-09-30", "...": "同比基期，键与本期同序位" }
  },
  "segments": {
    "FY2026Q3": [{"name": "茅台酒", "revenue": {"v": 124500.0, "unit": "CNY_mn", "locator": {"...": "..."}}, "is_sub": false}],
    "FY2025Q3": [{"name": "茅台酒", "revenue": {"v": 118000.0, "unit": "CNY_mn", "locator": {"...": "..."}}, "is_sub": false}]
  }
}
```

顶层只认三个键：`meta`（必填）、`periods`（必填）、`segments`（可选）。

## 3. `meta`

| 键 | 必填 | 规则 |
|---|---|---|
| `market` | 是 | `cn` / `hk` / `us`。收入口径、核心利润费用项、CapEx 口径与 blocking 边界统一由 `scripts/market_specs.py` 声明 |
| `fiscal_year_end` | `us` 必填 | `MM-DD`（如 `09-27`、`12-31`）。美股财年常非 12 月，缺之或格式非法直接拒绝计算（exit 1），与 `validate_bundle.py` 一致 |
| `currency` | 是 | ISO 4217 三字母；所有 `unit` 的货币前缀按它校验 |
| `data_through` | 是 | 合法期间键（`FY2026Q3` / `FY2026H1` / `FY2026`，旧写法 `2026Q3` 也接受）；不传 `--period` 时用它 |
| `company` / `code` | 否 | 仅供人读与打印，不参与计算 |
| `capabilities` | 否 | `{python, web, line_numbers}` 布尔自报；语义同 `data-bundle.md` §2「环境能力声明」。`line_numbers: false` 时只能给 `tier=section` 锚 |
| `as_of` | 否 | 生产日期 `YYYY-MM-DD`（行情/估值快照用；`calc_verify` 当前不读） |
| `period_end` | 否 | 当 `data_through` 那一期的期末日。**优先写在期内的保留键上**（见 §4），这里是给单期文件的省事写法 |

## 4. `periods`

`periods.<期间键>.<标准字段名>` = 值对象：

| 键 | 必填 | 规则 |
|---|---|---|
| `v` | 是 | 数字或 `null`。`0.0` = 已核实确为零；`null` = 取不到（**不许拿 0 冒充缺失**） |
| `unit` | 是 | `{currency}` / `_k` / `_mn` / `_bn` / `_ps`；股本用 `shares` / `shares_mn`。前缀须等于 `meta.currency`（每股口径用 `_ps`）。换算与数据包同一套（`bundle_io.scale_factor`） |
| `locator` | `v` 非 null 时必填 | 来源定位，两档见 §5 |
| `derived` | 否 | `true` = 该值由其他字段推算而来（如「归母 ÷ EPS」反推加权平均股数）。派生值不能用于自证类勾稽（输出 `SKIP（… 自证无效）`），语义同 `data-bundle.md` §4d ② |
| `note` | 否 | 字符串备注（如「推算：归母净利 ÷ 基本 EPS」）；老包 `derived` 的兜底识别也看这里 |

**期内保留键**：`periods.<期间>.period_end` = 该期期末日 `YYYY-MM-DD`（字符串，不是字段值对象）。
它是 blocking 八项之一（见 §6），财年键包里必须给；`periods.<期间>` 里除它以外**所有键都必须是
`standard-fields.json` 里的标准名**，拼错/外部名（`TotalOperatingRevenue`）= 校验失败。

期间键与数据包同一套（财年键唯一推荐，旧键兼容）；字段名表在
[`../../invest-shared/standard-fields.json`](../../invest-shared/standard-fields.json)。
`null` 值可以不写 `locator`（本来就没有原文可锚），但该期若属 blocking 字段，就是「缺」→ §6 拒绝计算。

## 5. `locator`：两档定位

```json
{"tier": "line",    "file": "600519_贵州茅台_2026_q3.txt", "line": 693, "quote": "营业收入"}
{"tier": "section", "file": "600519_贵州茅台_2026_q3.pdf", "section": "合并利润表", "quote": "营业收入 130,971,035,798.95"}
```

| `tier` | 必须给 | 校验行为 |
|---|---|---|
| `line`（缺省） | `file`（非空）、`line`（正整数）、`quote`（非空） | 三项缺任一 → 校验失败（exit 1）。`quote` 是行内片段，比对由 `check_sources` 那一层做，本入口只查结构 |
| `section` | `section`（非空章节名）、`quote`（**≥6 字**） | **不要求 `line`**，写了也不校验（PDF/HTML 直读等无稳定行号原件的常态）。`file` 建议给，不强制 |

- `tier` 只认 `line` / `section`，其它值（含拼错）→ 校验失败。
- `column` / `render_of` 可照数据包写法带上（原样透传到 `source`），本入口不校验。
- 换算成数据包 `source` 时：`tier` 固定 `L1`（原文直提），`section` 档同时写 `anchor: "section"`。
- 命名提醒：数据包里的 `source.tier` 是**来源层级**（L1/L2/L3），这里的 `locator.tier` 是**定位粒度**
  （line/section）；两者同名不同义，别跨格式照抄。

## 6. 三市场 `blocking` 闸门：按法定披露边界硬拦（口径源 `scripts/market_specs.py`）

各市场各自作为一等公民声明满血 blocking 字段，缺任一项打印缺项清单并 **exit 1**，一个数都不算：

| 市场 | 报告类型 | 满血 blocking 字段 | 额外硬规则 |
|---|---|---|---|
| **A 股（`cn`）** | 全部（Q1/H1/Q3/FY，法定完整三表） | `operating_revenue`、`operating_cost`、`parent_net_profit`、`operating_cash_flow`、`total_assets`、`parent_equity`、`total_shares`、`period_end`（8 项全拦） | 收入行严格认 `operating_revenue`（`total_revenue` 含财务子公司利息，绝不顶替）；CapEx 仅认现金口径 |
| **港股（`hk`）** | 年报/中报（`FY` / `H1` / `Q2` / `Q4`，法定完整三表） | `total_revenue`（可回落 `operating_revenue`）、`operating_cost`、`parent_net_profit`、`operating_cash_flow`、`total_assets`、`parent_equity`、`total_shares`、`period_end`（8 项全拦） | CapEx 仅认现金口径 `capital_expenditure`，不得拿计提口径顶替；核心利润四项（无 `tax_surcharge`） |
| **港股（`hk`）** | 季报（`Q1` / `Q3`，自愿业绩公告，法定不强制完整三表与期末股本） | `total_revenue`（可回落 `operating_revenue`）、`operating_cost`、`parent_net_profit`、`weighted_avg_shares`（或 `total_shares` 二选一）、`period_end`（5 项） | 若公告披露了 `operating_cash_flow` / `total_assets` / `parent_equity` / `total_shares` 则照常全量计算；未披露不阻断，但 stdout 明示「港股季报未披露项：...」；CapEx 允许回退 `capital_expenditure_accrual` 并强制带 `(计提口径)` 标签 |
| **美股（`us`）** | 全部（10-K / 10-Q，法定完整三表） | `total_revenue`（可回落 `operating_revenue`）、`operating_cost`、`parent_net_profit`、`operating_cash_flow`、`total_assets`、`parent_equity`、`total_shares`、`period_end`（8 项全拦） | 必填 `meta.fiscal_year_end`（`MM-DD`）；费用侧用 `sga_expense` + `rd_expense`，**严禁同时填 `sga_expense` 与 `sell_expense`/`admin_expense`**（双填直接 exit 1）；CapEx 仅认现金口径 |

- 目标期（`--period`，缺省 `meta.data_through`）**任一 blocking 项为 `null` 或不写** → 打印缺哪几个、**exit 1**，一个数都不算。
- `period_end` 认两处：`periods.<期间>.period_end` 优先，其次 `meta.period_end`（仅当它指同一期）。
- 除 blocking 之外缺字段**不拒绝计算**：该指标按既有口径给 `N/A`（不按 0 计），行为与数据包路径一致。
- 登记的缺口（`issues`）是数据包的概念；raw 不设 `issues`——原文直提靠「缺就写 null + blocking 闸门」表达。

## 7. 自动识别与退出码

`calc_verify.py` 只按顶层键判形态：

| 输入 | 判定 |
|---|---|
| 有 `fields` | 走**数据包**路径（行为与旧版逐字一致） |
| 有 `periods` | 走**原文直提**路径（本文） |
| 两个都有 / 都没有 | 打印「输入形态错误」→ exit 1（不猜） |

raw 路径的退出码：

| 码 | 含义 |
|---|---|
| 0 | 校验通过且 blocking 齐（含港股季报 `Q1`/`Q3` 的 `total_shares` 有条件豁免）→ 正常输出全部核验段 |
| 1 | 形态错误 / 结构或 locator 不合格 / 缺 blocking 字段（错误逐条打到 stderr） |
| 2 | 文件读不进来（`json.load` 抛错） |

```bash
# 单期文件：期间取 meta.data_through
python3 scripts/calc_verify.py raw_inputs.json
# 指定期（同比基期按同一序位自动找）
python3 scripts/calc_verify.py raw_inputs.json --period FY2026Q3
# 显式 CLI 标量照旧优先于文件里的值
python3 scripts/calc_verify.py raw_inputs.json --rev 100
```

## 8. `segments`（可选）

```json
"segments": {
  "FY2026Q3": [{"name": "茅台酒", "revenue": {"v": 124500.0, "unit": "CNY_mn", "locator": {"...": "..."}}, "is_sub": false}],
  "FY2025Q3": [{"name": "茅台酒", "revenue": {"v": 118000.0, "unit": "CNY_mn", "locator": {"...": "..."}}, "is_sub": false}]
}
```

- 目标期与**同比基期**两套都要有，按 `name` 配对；配不上的条目跳过（不造 0，不硬凑）。
- `is_sub: true` = 子项，**不计入分部加总核验**（否则同一笔收入被两层重复计数）；只是结构信息。
- 换算成 `calc_segment_metrics` 的 `--seg` 串后走原公式（YoY / 增量贡献 / 加总核验 / 剔除明星子项），
  公式与数据包路径同一份。
- 两期分部都拿不到 → 不输出分部段（与「本期未取分部」的旧行为一致）。

## 9. 示例：最小可跑片段（A 股，两期）

```json
{
  "meta": {"company": "示例公司", "code": "sh600000", "market": "cn", "currency": "CNY",
           "data_through": "FY2026Q3",
           "capabilities": {"python": true, "web": false, "line_numbers": true}},
  "periods": {
    "FY2026Q3": {
      "period_end": "2026-09-30",
      "operating_revenue":      {"v": 130970.744, "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 693, "quote": "营业收入"}},
      "operating_cost":         {"v": 13645.72,   "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 701, "quote": "营业成本"}},
      "parent_net_profit":      {"v": 64467.43,   "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 806, "quote": "归属于母公司"}},
      "operating_cash_flow":    {"v": 84058.98,   "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 958, "quote": "经营活动产生的现金流量净额"}},
      "total_assets":           {"v": 300000.0,   "unit": "CNY_mn", "locator": {"tier": "section", "section": "合并资产负债表", "quote": "资产总计 3,000.00"}},
      "parent_equity":          {"v": 250000.0,   "unit": "CNY_mn", "locator": {"tier": "section", "section": "合并资产负债表", "quote": "归属于母公司所有者权益"}},
      "total_shares":           {"v": 1250.08,    "unit": "shares_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 642, "quote": "股份总数"}},
      "tax_surcharge":          {"v": 20776.02,   "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 715, "quote": "税金及附加"}},
      "sell_expense":           {"v": 4830.63,    "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 716, "quote": "销售费用"}},
      "admin_expense":          {"v": 5322.62,    "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 717, "quote": "管理费用"}},
      "rd_expense":             {"v": 147.65,     "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 718, "quote": "研发费用"}},
      "interest_expense":       {"v": 31.91,      "unit": "CNY_mn", "locator": {"tier": "line", "file": "2026_q3.txt", "line": 721, "quote": "利息费用"}}
    },
    "FY2025Q3": {"period_end": "2025-09-30", "operating_revenue": {"v": 128453.71, "unit": "CNY_mn", "locator": {"tier": "line", "file": "2025_q3.txt", "line": 700, "quote": "营业收入"}}}
  }
}
```

跑这类的账：毛利率、核心利润、YoY、FCF、获现率、单季倒算、近 3 期——段段与等价 bundle 的输出逐字相同
（单测 `test_raw_cli_matches_bundle_metrics_block` 用容差 0 的字符串比较锁死）。

## 10. 边界

- **不改口径**：本格式只是另一层形状；公式、阈值、市场分支、`0.0` vs `null`、CapEx 双口径、股数两口径全按
  `data-bundle.md` 与 `data-requirements.md` 执行，没有 raw 专属算法。
- **不是组包的替代品**：raw 适合单期/少数期核算；多期序列、行情、跨 skill 复用仍应建 bundle。
- **不写 `issues`**：raw 的缺口表达是 `null` + blocking 闸门；要登记缺口请落 bundle。
- **不落派生值**：`derived: true` 只允许是「原文没给、由其他披露值算出来」的那种（如加权平均股数）；
  反推值不能用来验证它的来源字段。
