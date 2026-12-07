# 数据包契约（data-bundle.md）

> 一个数据包 = **一家公司 × 若干个报告期** 的标准字段值，加来源定位，加缺口登记。
> 业务 skill 只认这个格式，不认任何数据源的原始格式。生产者的全部工作就是把它填对。
> 机器校验：`python3 scripts/validate_bundle.py bundle.json --requirements <skill>/data-requirements.md`。
> **跨 skill 复用先算差集**：各 skill 需求单不互为子集（按 A 备的包过 B 会被挡）。
> `python3 scripts/requirements_diff.py bundle.json --src <A.md> --dst <B.md>` 打印「按 A 备的包过 B 还缺什么」与「A 根本没要求的字段」，复用前先看这张表，别到运行期才发现（2026-12-04 加）。
> 溯源锚（`source.quote` / `column` / `render_of`）需要读原文文件才能核，用独立的
> `python3 scripts/check_sources.py bundle.json --root <材料根目录>`（见 §4「溯源锚」）；
> 它不进 `validate_bundle`，主校验因此不依赖本机文件系统。
> **在无法执行 Python 的只读环境时，按本文 §4–§5 的契约逐条人工自检；`scripts/validate_bundle.py` 只是把这些条款机械化。** 逐项算指标的口径与公式另见 `../earnings-teardown/references/rules-numeric.md`。

## 0. 获取与复用合规数据包（生产者中立契约）

1. **语义发现与备包优先级**：
   - 当业务分析需要 `bundle.json` 而用户未直接提供现成文件时，先检查当前环境已安装的 skills 中是否存在声明「按 `invest-shared/data-bundle.md` 契约生成数据包 / 构建 `bundle.json`」的数据生产者 skill；
   - **存在** → 自动交由该生产者按目标市场需求单构建 `bundle.json` 与随包清单（默认优先构建覆盖多 skill 的全量超集包以支持跨 skill 复用）；**禁止**跳过生产者自行上网零散抓取并手拼 JSON；
   - **不存在**（如第三方独立环境）→ 按对应业务 skill 的 `data-requirements.md` 请用户自备 `bundle.json`（或按随附财报原文走 `raw_inputs` 路径）。
2. **已有包复用与刷新两步快检**：
   - 若工作目录或本地数据包库中已存在目标标的的 `bundle.json`，同时满足以下 3 条可直接复用，否则触发生产者重建：
     1. `meta.as_of` 为当日，或该包系当日由生产者最新构建且 `meta.as_of` 为最近有效交易日（周末/节假日/盘前场景下 `meta.as_of` 保持真实最近交易日）；跨日未刷新不默认复用；
     2. `meta.data_through` 覆盖目标报告期；
     3. 目标业务 skill 的 `scripts/validate_market.py <bundle.json>` 返回 `exit 0`（0 ERROR；不通过说明跨 skill 缺字段或口径不合，须重建/补数）。
   - 若用户明确要求「最新 / 刷新」或有新财报发布，跳过复用直接重建。
   - **盘中提示**：若 `meta.as_of` 位于交易时段盘中，估值与行情类结论须显式标注盘中快照，禁止盘中跑收盘价断言。

## 1. 结构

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
      "unit": "CNY_mn",
      "cumulative": true,
      "values": {
        "FY2026Q3": {"value": 1234.5, "period_end": "2026-09-30", "source": {"tier": "L1", "file": "sh600519/2026q3.txt", "line": 977}},
        "FY2025Q3": {"value": 1100.0, "period_end": "2025-09-30", "source": {"tier": "L2", "provider": "westock"}}
      }
    },
    "capital_expenditure": {
      "unit": "CNY_mn", "cumulative": true,
      "values": {"FY2026Q3": {"value": null, "period_end": "2026-09-30"}, "FY2025Q3": {"value": null, "period_end": "2025-09-30"}}
    },
    "goodwill": {"unit": "CNY_mn", "cumulative": false, "values": {"FY2026Q3": {"value": 0.0, "period_end": "2026-09-30", "source": {"tier": "L2", "provider": "westock"}}}},
    "close": {"unit": "CNY", "cumulative": false, "values": {"FY2026Q3": {"value": 1481.06, "period_end": "2026-09-30", "source": {"tier": "L2", "provider": "quote"}}}}
  },
  "market_series": {
    "close": {
      "unit": "CNY_ps",
      "freq": "daily",
      "source": { "tier": "L2", "provider": "exchange_quotes" },
      "values": {
        "2026-01-02": 1500.0,
        "2026-01-03": 1510.5
      }
    }
  },
  "issues": ["缺 capital_expenditure@FY2026Q3：现金流量表只有三个净额，原文该行未找到"]
}
```

## 2. `meta`（除注明「可选」外全部必填）

| 键 | 说明 |
|---|---|
| `company` / `code` / `market` | 公司名、规范化代码（A `sh600519` / 港 `hk00700` / 美 `msft`）、市场 `cn` / `hk` / `us` |
| `currency` | ISO 4217 三字母。**报表币种**——财报科目与比率一律用它；行情另有 `quote_currency`（见下一行）。A+H 两地上市的港元数字另打一个包，不混 |
| `quote_currency` | **可选**。行情 / 估值类数据的**计价币种**，缺省等于 `currency`。港股中资公司典型为报表 `CNY` / 行情 `HKD` |
| `data_through` | 包里最新的报告期。行情字段的值以它为键，表示 `as_of` 日的快照 |
| `as_of` | 生产日期 `YYYY-MM-DD`。行情是这一天的，禁用记忆旧价 |
| `report_type` | `quarterly` / `half_year` / `annual`（可选） |
| `fiscal_label` | **可选**。公司自用的财年标签，如 `"FY2026 Q3"`。声明了就必须同时给 `period_end`，校验器据此断言期间键落键没落错（见 §3）；不声明则校验器只在输出末尾打一行 INFO |
| `period_end` | **可选**。`data_through` 那一期的结束日 `YYYY-MM-DD`，如苹果 FY2026 Q3 截至 `"2026-06-27"`。只与 `fiscal_label` 配套使用（逐期期末写在每个期间条目的 `period_end` 上，见 §3） |
| `fiscal_year_end` | **`market=us` 时必需**，其它市场可选。财年结束日的月日 `"MM-DD"`（苹果 `"09-27"`、自然年 `"12-31"`）。声明了校验器就按它核对每个期间条目的 `period_end`（见 §3）；美股不声明 → ERROR |
| `fiscal_calendar` | **可选**。`"calendar"` / `"52_53_week"`，缺省 `calendar`。`52_53_week` 允许期末在周末附近漂移，容差 ±7 天（`calendar` 是 ±5 天） |
| `disclosures` | **可选，但存在 `market_series.pe_ttm` 时必需**。报告期 → 首次披露日 `{"FY2026Q3": "2026-11-18"}`，逐点 TTM 的披露日闸门靠它（见 §4c）；缺它而包里有 `pe_ttm` → ERROR |
| `intended_skills` | **可选**。本包是为哪个（哪些）skill 备的料，字符串数组，如 `["earnings-teardown"]`。校验器据此判断「非目标 skill 的缺口」并降级为 WARN（见下） |
| `capabilities` | **可选**。环境能力自报，`{"python": bool, "web": bool, "line_numbers": bool}`，三个键都可省（见下「环境能力声明」） |

**一包多单：一份包可以只满足一个 skill 的需求单。** 主线拆解按 `earnings-teardown` 备料，风险扫描/3R 另要十年序列与行情，
同一份包同时喂三份需求单时必然出现「对这张单子没备的字段」。**这不算包错**——跨 skill 使用同一份包时，用
`--target <skill>`（或包内 `intended_skills`）显式声明本包服务的目标，校验器据此把**相对非目标需求单**产生的
「缺字段 / 期数不足 / 同比基期无值且 issues 未登记」类 ERROR 降级为 WARN（文案前缀 `[非目标 skill] `，
汇总行单列「非目标缺口 N 条（已降级）」），而不是要求包为所有 skill 备料。

降级边界（只放宽「本 skill 要不要这个字段」这一件事）：格式、币种、单位、期间键、财年落键、`basis` 口径、
`single_quarter` 勾稽、`pe_ttm` / `close.adjust`、SG&A 互斥、`0` 必须可溯源、来源层级、`issues` 类型——
这些**一律不降级**，非目标 skill 下照样 ERROR。`--target` 与需求单所属 skill 相同时，行为与不加 `--target` 逐字一致；
推断不出需求单所属 skill 时也不降级（宁可严）。

优先级：`--target` > 包内 `meta.intended_skills` > 从 `--requirements` 路径推断（`…/skills/<skill>/data-requirements.md`）。

### 环境能力声明 `meta.capabilities`（可选）

不同执行环境的能力边界不同（是否有 Python、是否联网、原件是否有行号），先把环境能力写进包里，下游才知道哪些动作该降级：

```json
"meta": {"capabilities": {"python": true, "web": false, "line_numbers": true}}
```

| 键 | 含义 | 缺省语义 |
|---|---|---|
| `python` | 有 Python 解释器（能跑 `validate_bundle` / `calc_verify`） | 未声明 = 未知，按**有**处理（与旧包一致） |
| `web` | 能联网取行情 / 汇率 / 同业 | 未声明 = 未知 |
| `line_numbers` | 材料有可用的行号（渲染本 / 文本本）；`false` 时来源只能用 `source.anchor = "section"` | 未声明 = 未知 |

- 三个键**都可省**；值是布尔（写 `"true"` 字符串 → ERROR）。
- 未知键（含拼错，如 `pyhton`）→ WARN：能力声明拼错会被静默丢掉，下游会当环境没这个能力。
- 校验器只查结构，不据此改任何判定——「按环境能力该降级什么」由业务 skill 读这三个键自己决定。

## 3. 期间键

**财年键（唯一推荐写法，C14 起）**：

```
FY{YYYY}          ← 财年（例 FY2026）
FY{YYYY}H{n}      ← 半年（n=1|2）
FY{YYYY}Q{n}      ← 季度（n=1..4）
```

- `YYYY` = **公司自己的财年标签**，不是日历年。苹果 FY2026 Q3（截至 2026-06-27）就写 `FY2026Q3`；同一期在旧写法里叫 `2026Q2`。
- 每个期间条目**必须**带 `period_end`（`YYYY-MM-DD`），这是唯一的事实锚：键名只表达「哪个财年的第几期」，期末由日期说了算。
- **兼容**：旧键 `2026Q3` 视同 `FY2026Q3`，校验器继续接受（老包不用改就能过）；但**同一个包内不得混用两种写法**（混用 → ERROR，文案点名两处）。`scripts/migrate_keys.py` 一键迁移。业务脚本（`bundle_io.series`）输出一律是 `FY` 形式。
- 财年键包里每个期间条目都缺 `period_end` → ERROR（期末是唯一事实锚）；旧键老包不报（迁移脚本负责补）。

**互斥规则（两条，替代旧的「同年 FY 与 Q4/H2 互斥」）**：

1. **期末唯一**：`period_end` 相同的两个期间键不得并存——同一期末只能有一个名字。
2. **FY 封闭**：同一 `FY{YYYY}` 内，`Q4` / `H2` 的 `period_end` 必须等于该 FY 的 `period_end`；相等时**允许并存**，但 `Q4`/`H2` 条目必须带 `alias_of: "FY{YYYY}"`（保留「同一笔累计不能当两期重复入序列」的意图）。

为什么改：日历键对任何非 12 月财年的公司都会撞。苹果 `2025FY` 止于 2025-09-27，2025 年 12 月季止于 2025-12-27——两个不同期末，旧规则却因「同年」判它们互斥，导致该季度（`FY2026Q1`）无法与 `FY2025` 并存，逐点 PE 只能写 null。

```json
"values": {
  "FY2025":    {"value": 391035, "period_end": "2025-09-27", "source": {...}},
  "FY2026Q1":  {"value": 124300, "period_end": "2025-12-27", "source": {...}}
}
```

**Q4 ≡ FY 的公司（`alias_of`）**：十月财年之类 Q4 累计恰好等于 FY，两个键都存才是完整证据：

```json
"values": {
  "FY2026":   {"value": 391035, "period_end": "2026-09-30", "source": {...}},
  "FY2026Q4": {"value": 391035, "period_end": "2026-09-30", "source": {...}, "alias_of": "FY2026"}
}
```

- `alias_of` 值必须指向**同期末**的 `FY{YYYY}` 键，且该键必须在本字段里真实存在；写在单期单元格上（推荐，逐期精确）或字段级（该字段所有 Q4/H2 共用）。旧写法 `"2026FY"` 也认（按同期间归一比较）。
- 同期末并存但**没带** `alias_of` → ERROR（两个键共用期末，等于同一笔累计被算两期）。
- 同财年内 Q4/H2 期末 ≠ FY 期末 → ERROR（FY 封闭）。
- 下游纪律：**业务脚本按 `FY` 取值，不得把 Q4 与 FY 当两期分别计入序列**；要「单季 Q4」请用 `single_quarter` 块或 FY − Q3 倒算。

**财年结束日核对（`meta.fiscal_year_end`，美股必需）**：声明了就严格核对每个期间条目的 `period_end`：

- `calendar`：`FY{YYYY}Q{n}` 的期末须落在该财年第 n 季末（由 `fiscal_year_end` 回推，如 12-31 → Q1 03-31、Q2 06-30、Q3 09-30），容差 **±5 天**；
- `52_53_week`：同上，容差 **±7 天**（允许财年结束日在周末附近漂移：苹果 09-27 财年，FY2025 期末 2025-09-27、FY2026Q1 期末 2025-12-27、FY2026Q3 期末 2026-06-27 都在容差内）。
- 核对的是「`period_end` − `fiscal_year_end` 的逻辑关系」，不是硬编码日历；未声明 `fiscal_year_end` 的市场不做断言（老包行为不变）。
- 另：`meta.fiscal_label` + `meta.period_end` 若声明，`fiscal_label` 必须指向 `data_through` 的同一财年期间，`period_end` 必须落在按财年推出的期末（±5 / ±7 天），不符 → ERROR 并打印「fiscal_label → period_key → period_end」三行。

```json
"meta": {"data_through": "FY2026Q3", "fiscal_label": "FY2026 Q3", "period_end": "2026-06-27",
         "fiscal_year_end": "09-27", "fiscal_calendar": "52_53_week"}
```

不填 `fiscal_label` 的包不做这条断言，校验器只在输出末尾打一行 INFO：`未声明 fiscal_label；期间键正确性由生产者负责`；仍是旧键的包另打一行 INFO 提示跑 `migrate_keys.py`。

**迁移**：`scripts/migrate_keys.py <bundle.json> [--in-place] [--check]`——旧键改财年键并补 `period_end`；`meta.fiscal_label` 存在且是**非日历财年**（如苹果 9 月财年）时**拒绝自动迁移**（旧键是日历标签，加 `FY` 前缀会把财年标签写错），打印需人工按 `period_end` 映射的键，退出码 2。

## 4. `fields`：每个标准字段一条

| 键 | 规则 |
|---|---|
| 字段名 | **只用 `standard-fields.json` 里的标准名**。出现 `TotalOperatingRevenue` 这种外部名 = 没映射，校验直接报错 |
| `unit` | `{currency}` / `{currency}_k` / `{currency}_mn` / `{currency}_bn` / `{currency}_ps`（每股）；股本用 `shares` / `shares_mn`。校验要求前缀 = `meta.currency`；**`statement: market` 的字段可用 `meta.currency` 或 `meta.quote_currency`**（见下「值与来源」） |
| `cumulative` | `income` / `cashflow` 项必须 `true`（累计口径：Q3 报 = 前 9 个月合计，**单季由业务 skill 倒算，生产者不要自己算好塞进来**）；`balance` / `market` 项必须 `false` |
| `values` | `{期间键: {value, source, period_end}}`，一个期间一个值；财年键包里 `period_end` 必填（见 §3）。`Q4`/`H2` 与同期末 `FY` 并存时该期可带 `"alias_of": "FY{YYYY}"`（见 §3） |
| `single_quarter` | **可选**。`income` / `cashflow` 字段的**并列块**，结构与 `values` 相同、期间键相同，语义「**原文单季列**」（10-Q 里与 9 个月累计列并排的那一列）。填了就必须与累计块逐期勾稽（见下）；不填等于没这回事，老包不受影响 |
| `basis` | **可选**。口径子键，**目前仅 `deferred_revenue` 有枚举**（`current` / `total`，见 `standard-fields.json` 的 `basis_enum`）。可写在字段级或单期值上；同一字段的所有期间只能有一个口径（混填 ERROR），一处都没声明 → WARN |

### 值与来源

- `value`：数字或 `null`。**`0.0` = 已核实确实为 0**（如无商誉）；**`null` = 取不到 / 数学无解**。禁止用 0 冒充缺失，禁止把 null 写成 0。`null` 不要求带 `source`，缺的原因写进 `issues`。
- **`0.0` 必须可溯源（机器强制）**：`value == 0.0` 时要么带 `source`（原文/接口里确实写着 0），要么带 `"asserted_zero": true`（生产者已确认这一格确为零，只是原文没给单独行）。两者都没有 → ERROR「0 必须可溯源，否则视同缺失」。`asserted_zero` 只能标在 `value == 0.0` 的单元格上。
  - 这样「确认为零」与「取不到」才区分得开：`0.0` + `source`/`asserted_zero` 进计算；`null` 是缺口（要登记 `issues`）。
- `source.tier`：`L1` 财报原文（必须给 `file` + `line`）/ `L2` 结构化转载层（必须给 `provider`）/ `L3` 第三方（必须给 `provider`）。等级定义见 `analysis-principles/SKILL.md` §一。
- `source.quote` / `source.column` / `source.render_of`：**可选**的溯源锚，规则见下「溯源锚」。不写不影响校验，写了才可能被 `check_sources.py` 核对。
- `source.anchor`：**可选**的**定位粒度**，`"line"`（缺省）/ `"section"`。`section` 时用 `section` + `quote`（≥6 字）定位、**不校验 `line`**，L1 仍须给 `file`（见下「定位粒度」）。
- 财报科目只认 L1/L2；**L3 永远不能作财报科目的来源**。行情可到 L3。
- 同一字段不同期间可以不同来源（结构化有的用 L2，缺的回原文补 L1）。
- `statement: market` 的标量字段（`close` / `market_cap` / `circ_market_cap` / `dividend_per_share`）的 `unit` 货币前缀**允许等于 `meta.currency` 或 `meta.quote_currency`**。港股中资公司：报表科目 `CNY_mn`、`fields.close` 写 `HKD`（或 `HKD_ps` 形式的每股口径），两者都合规。行情与报表同币种时两者相同，写哪个都行。

### 溯源锚 `quote` / `column` / `render_of`（可选）

`file + line` 单独用不可复现：同一份 10-Q 在本机可能有两个渲染本（行号差几千行），HTML 原件渲染出来又常把全文挤成几行；A 股同一行还并排「本期 / 上期」两列。这三个人工锚把「行号指向那个数」变成可复核的事实：

| 键 | 取值 | 语义 |
|---|---|---|
| `quote` | 字符串（**≥6 字符**） | 该行原文片段。核对时在 `line` 前后 ±2 行内找它（NFKC 归一 + 去空白 + 大小写不敏感），命中才算这一行真的指向这个数 |
| `column` | `"cur"` / `"prev"` / `"na"` | 同一行有多列时指明取的是本期还是上期；单列报表写 `"na"`（等同不声明） |
| `render_of` | 字符串 | 仅当 `file` 是**渲染/转换本**（非原件）时必填，写原件路径 |

```json
"2026Q3": {"value": 1234.5, "source": {
  "tier": "L1", "file": "AAPL_苹果_2026-06-27_10q.txt", "line": 1256,
  "quote": "announced an additional program to repurchase up to $100 billion",
  "column": "na",
  "render_of": "aapl/2026-06-27_10q.htm"}}
```

- **`file` 指向渲染本时必须带 `render_of`**：没有它，下一个人不知道该去哪个原件复核，也不知道这个行号属于哪一版排版。
- **同一数字在原件与渲染本中的行号不通用**（实测同一句话在两个渲染本里分别在 L1256 与 L5083）。换渲染本 = 换行号，`line` 必须跟着改，不能照抄。
- `quote` 是**行内片段**，不是整句抄写：取能唯一定位这一行的最短片段即可；行内换行/表格制表符的空白差异由归一化吸收。
- 校验分工：`validate_bundle.py` 只查结构（L1 有 `file` + `line`），**不读文件系统**；上面三条由 `check_sources.py` 单独核：

```bash
python3 scripts/check_sources.py bundle.json --root /path/to/ir-materials/<code> [--tolerance 2] [--limit N]
```

  - 只查 `tier == "L1"`；`L2`/`L3` 一律 SKIP；
  - 无 `quote` 的条目 → SKIP（缺锚不算错，补不补由生产者按重要性决定）；
  - `quote` 在 ±`tolerance` 行内找不到 → `MISMATCH`，并打印该行实际内容；
  - `column` 只是提示：该行 ≥2 个数字时按「cur = 第一个、prev = 第二个」核对，版式对不上报 `COLUMN_UNSURE`，**不判错**（版式不统一，只提示人工看）；
  - 汇总 `OK / MISMATCH / COLUMN_UNSURE / SKIP`（另列 `MISSING_FILE` / `WARN`），**exit 1 当且仅当存在 MISMATCH**；只读，不改包。

### 定位粒度 `source.anchor`（可选，缺省 `line`）

行号不是所有环境都拿得到：PDF 直接读、SEC XBRL / HTML 原件把全文挤成几行——这些场景能给的是「哪个章节 + 原文怎么说」。两种粒度显式声明：

```json
{"tier": "L1", "file": "sh600519/2026q3.txt", "line": 693,
 "quote": "营业收入 130,971,035,798.95"}
{"tier": "L1", "file": "sh600519/2026q3.pdf", "anchor": "section",
 "section": "合并利润表", "quote": "营业收入 130,971,035,798.95"}
```

| 取值 | 要求 | 校验器行为 |
|---|---|---|
| `"line"`（缺省） | L1 必须给 `file` + `line`；`quote` / `column` / `render_of` 照旧可选 | 与 C14 前逐字一致（老包不受影响） |
| `"section"` | 必须给 `section`（非空章节名）与 `quote`（**≥6 字**原文片段）；L1 仍须给 `file`；**不校验 `line`** | 缺 `section` / `quote` / `quote` 不足 6 字 → ERROR |

- `anchor` 写在 `source` 里，与 `tier` 平级；取值不在 `line` / `section` 内 → ERROR。
- `anchor = "section"` 时 `line` 可以不写、写了也不校验（两种粒度的行号不通用，§4「同一数字在原件与渲染本中的行号不通用」）。
- **命名说明**：阶段计划里这一档原写作 `source.tier: "line" | "section"`；落地时发现 `source.tier` 已经是**来源层级**（`L1`/`L2`/`L3`，见上），同名两义会把每个来源的等级校验整条打掉，因此改用 `source.anchor`。语义与计划一致（line = 行号定位，section = 章节 + 原文片段定位）。
- 能力联动：`meta.capabilities.line_numbers = false` 的环境只能产 `section` 锚；校验器不强制这一步（自报是声明不是承诺），但组包时应保持一致。
- `check_sources.py` 目前只核 `tier == "L1"` 且带 `line` 的条目；`section` 锚条目在它那里按 SKIP 处理（本契约只要求结构在位）。

### 单季并列块 `single_quarter`（可选）

10-Q / 半年报常常同时给「本季 3 个月」与「年初至今」两列。`values` 只装累计列（`cumulative: true` 的纪律不变），原文那一列单季数放**同字段的并列块** `single_quarter`，结构与 `values` 完全一致：

```json
"operating_cost": {
  "unit": "USD_mn", "cumulative": true,
  "values": {"2026Q2": {"value": 1855.75, "source": {"tier": "L1", "file": "aapl/10q.txt", "line": 42}}},
  "single_quarter": {"2026Q2": {"value": 546.47, "source": {"tier": "L1", "file": "aapl/10q.txt", "line": 40}}}
}
```

校验器对**同一字段同一期间**同时存在累计块与 `single_quarter` 块时做勾稽：

```
single_quarter[p] ≈ values[p] − values[上一累计期]
```

- 「上一累计期」按同一累进序位取：`Q1` 取上年 `FY`/`H2`/`Q4`；`Q2`/`H1` 取本年 `Q1`；`Q3` 取本年 `H1` 或 `Q2`；`FY`/`H2`/`Q4` 取本年 `Q3`。第一个有值的即为基准。
- 容差：**相对 1%** 或 **0.5 个单位**（按该字段 `unit` 计）取大者。超差 → ERROR，并把三个数（`single_quarter` 值、本期累计、上期累计）打出来。
- 上期累计不在包里（只拿到单份 10-Q 的常态）→ 无从勾稽，**不报错**；`single_quarter` 允许比 `values` 多期间，只有两边都有值的期间才比。
- `single_quarter` 只允许出现在 `income` / `cashflow`（累计口径）字段上，`balance` / `market` 带了报 ERROR。
- **能力边界（如实声明）**：这条只抓「同一字段的累计与单季两个块互相对不上」。它抓不住**跨字段混列**——比如营收取 9 个月累计、成本取 3 个月单季，两个字段各自内部都自洽，毛利率却能凭空从 49% 变成 85%。跨字段混列要靠生产者按本契约「收入与成本同口径、同期间取列」的纪律，校验器无从判断（除非再引入毛利恒等式与独立的分部数据源，不在本契约范围）。

### 口径子键 `basis`（可选，`deferred_revenue` 用）

同一个标准字段在原文里可能有多个口径。第一个遇到的是 `deferred_revenue`：资产负债表流动项（苹果 9,538）与附注流动+非流动合计（14.9B）差 56%，两种都「合规」，下游没法比。契约要求显式声明：

```json
"deferred_revenue": {
  "unit": "USD_mn", "cumulative": false, "basis": "current",
  "values": {"2026Q2": {"value": 9538, "source": {"tier": "L1", "file": "aapl/10q.txt", "line": 88}}}
}
```

- 取值见 `standard-fields.json` 的 `basis_enum`（`current` = 资产负债表流动项，`total` = 附注合计）。
- 可写在字段级（`fields.X.basis`）或单期值上（`fields.X.values.<period>.basis`）。
- **同一字段所有期间只能一个口径**：字段级与逐期合起来出现两种取值 → ERROR；取值不在枚举内 → ERROR。
- 一处都没声明 → **WARN**（不是 ERROR，老包不因缺 `basis` 变红，但下游要当心口径不明）。

## 4b. `market_series`：日/周/月行情序列（可选）

与 `fields` 同级的可选顶层对象，用于存放日/周/月行情与估值时间序列（如 `close` / `pe_ttm` / `pb` / `market_cap` / `dividend_yield` 等）：

```json
"market_series": {
  "close": {
    "unit": "CNY_ps",
    "freq": "daily",
    "adjust": "none",
    "source": { "tier": "L2", "provider": "exchange_quotes" },
    "values": {
      "2026-01-02": 1500.0,
      "2026-01-03": 1510.5
    }
  }
}
```

| 键 | 规则 |
|---|---|
| `freq` | 必须为 `"daily"` / `"weekly"` / `"monthly"` 之一 |
| `adjust` | **可选，目前只有 `close` 有意义**。复权口径枚举 `none` / `qfq` / `hfq`，缺省按 `none`（不复权真实价）。**PE / 市值 / 回撤类一律用 `none`**；收益率类要用 `qfq`/`hfq` 就另打一个包（`close.adjust: "qfq"`），**禁止用同一序列既算 PE/市值又算收益率**。未声明 → WARN「未声明复权口径，按不复权处理」；包里有 `pe_ttm` 而 `close.adjust` 不是 `none` → ERROR（除息日会制造 PE 台阶） |
| `currency` | **可选**。该 metric 的计价币种，缺省取 `meta.quote_currency`，再缺省取 `meta.currency`；声明了就必须与 `unit` 的货币前缀一致（不一致 ERROR） |
| `unit` | 允许 `{currency}` / `{currency}_k` / `{currency}_mn` / `{currency}_bn` / `{currency}_ps` / `shares` / `shares_mn` / `ratio` / `pct`（货币前缀须等于**该 metric 的 `currency`**，未声明时等于 `meta.quote_currency`，再缺省等于 `meta.currency`） |
| `source` | 规则同 `fields`：`tier` ∈ `L1`/`L2`/`L3`；`L1` 须含 `file` + `line`；`L2`/`L3` 须含 `provider`。溯源锚 `quote` / `column` / `render_of`（§4）同样适用（`column` 对 metric 级 source 无单元格值可比，`check_sources` 只核 `quote`） |
| `values` | `{"YYYY-MM-DD": number \| null}` 对象：日期键须为合法 `YYYY-MM-DD` 且**不晚于 `meta.as_of`**；`0.0` vs `null` 语义不变；非数字非 `null` 报 ERROR |

港股中资公司（报表 CNY / 行情 HKD）的形状：

```json
"meta": {"company": "腾讯控股", "code": "hk00700", "market": "hk",
         "currency": "CNY", "quote_currency": "HKD",
         "data_through": "2026Q3", "as_of": "2026-12-01"},
"market_series": {
  "close": {
    "unit": "HKD_ps",
    "currency": "HKD",
    "freq": "daily",
    "source": { "tier": "L2", "provider": "exchange_quotes" },
    "values": { "2026-01-02": 380.0, "2026-01-05": 382.5 }
  }
}
```

`meta.currency=CNY`（财报科目照旧 `CNY_mn`）+ `meta.quote_currency=HKD` + `market_series.close.currency=HKD` + `unit=HKD_ps`。metric 级 `currency` 可省（省了就是 `HKD`，来自 `meta.quote_currency`）；写明只是为了自证。

## 4c. `pe_ttm` 的计算口径（逐点 TTM + 披露日闸门）

`market_series.pe_ttm` 每个点一律按同一条公式算，禁止现算市值 / 净利、禁止抄别家 PE：

**pe_ttm(d) = `close`@d × d 时点已披露的最新报告期期末已发行股本 ÷ TTM(d) 归母净利**

### 逐点 TTM（不是「全序列一个 TTM」）

对序列里的每一个日期 `d`，取 `d` 时点**已披露**的最新报告期 `P`（按 `meta.disclosures` 判定），

```text
TTM(d) = 最近一个 FY 归母 + P 期累计归母 − P 上年同期累计归母
```

- 例：`d = 2026-11-20` 时 `FY2026Q3`（2026-11-18 披露）已出 → `TTM = FY2026Q3 + FY2025 − FY2025Q3`；同一个包里 `d = 2026-05-01` 只认 `FY2025`（`TTM = FY2025`）。**禁止把 FY2026Q3 的利润用到 2025-11 的点上**——实测缺陷：腾讯包 250 个点全部沿用 2026Q3 一个 TTM，2025-11 的点用了 2026 年才披露的利润，PE 历史分位整体失真。
- **上年同期累计不可得**（如缺 `FY2025Q3`）→ 该点写 `null` 并在 `issues` 点名 `pe_ttm@<日期>`，**不得沿用别的期**。null 点不参与分位，`pe_percentile.py` 打印 `有效点数 / 总点数`。
- **财年键是这条规则的前提**：非 12 月财年公司（苹果 9 月财年）的「最近一个 FY + P 期累计 − P 上年同期」在日历键下会撞（`FY2025` 与 12 月季无法并存），C14 起一律用财年键，见 §3。
- **股本**：取 `P` 期末的**已发行股本（剔库存股）**，口径与 `fields.total_shares` 完全一致；**不得用加权平均股本**（那是 EPS 分母，与市值口径不是一回事）。只能拿到加权平均时必须在 `note` 写明——那是降档，分位只能当同口径参考。
- **币种**：`close` 与归母净利必须同币种。`meta.quote_currency` ≠ `meta.currency` 时，按 `meta.as_of` **当日汇率把行情侧折算到报表币种**再除，并在该 metric 的 `source` 同级加 `note` 写明汇率值与日期，例：`"note": "按 as_of 2026-12-01 HKD/CNY 中间价 0.9123 折算"`。**缺这条 `note` 报 ERROR**。
- `unit` 固定 `ratio`（不加货币前缀）。

### `meta.disclosures`：报告期 → 首次披露日（有 `pe_ttm` 时必需）

```json
"meta": {"disclosures": {"FY2026Q3": "2026-11-18", "FY2026H1": "2026-08-13", "FY2025": "2026-03-18"}}
```

- **存在 `market_series.pe_ttm` 而缺 `meta.disclosures` → ERROR**：没有它就无法验证历史点是否偷用了还没披露的利润。
- 键须是报告期键（`FY{YYYY}` / `FY{YYYY}Hn` / `FY{YYYY}Qn`，旧写法 `YYYYQn` 也接受），值须是 `YYYY-MM-DD`；披露日晚于 `meta.as_of` → ERROR（披露日不可能是未来）。格式不符同样 ERROR。
- **能力边界（如实声明）**：校验器能抓「缺 disclosures」「点位早于最早披露日」「缺 method / 非契约口径缺 note」，**抓不住「中段某一点用了更晚的期」**——那要逐点重算，属组包方与复算脚本的职责。少一条 `disclosures` 与错一个点之间，机器只保前者。

### `pe_ttm.method`（必需，字符串枚举）

三个口径都自称 PE(TTM)，不标就无从复核：

| `method` | 公式 | 适用场景 |
|---|---|---|
| `contract` | `close × 期末已发行股本 ÷ TTM 归母` | **默认口径**，报告里引用的 PE(TTM) 优先用它（§4c 上文即此式） |
| `price_over_ttm_eps` | `close ÷ TTM EPS` | 只能拿到 EPS、拿不到期末已发行股本的包（美股常只给稀释 EPS）；**股本口径与契约不同，必须在 `note` 写明差异** |
| `adjusted` | 剔一次性后的净利 / EPS | 一次性项（关税退款、减值、诉讼赔偿）量级足以扭曲当期 PE 时；**必须在 `note` 写明剔了什么、剔了多少** |

- 缺 `method` → ERROR；不在枚举内 → ERROR；`method != contract` 且该 metric 无 `note` → ERROR。
- 报告里写 PE(TTM) 必须写清口径（`pe_percentile.py` 输出行带 `PE口径=<method>`，能算时并列契约口径对照值）；三个数并列时以 `contract` 为准，另两个只作敏感性参考。
- `pe_ttm` 依赖 `market_series.close` 计算 → `close.adjust` 必须是 `none`：复权价在除息日制造台阶。包里有 `pe_ttm` 而 `close.adjust` 为 `qfq`/`hfq` → ERROR。

## 4d. 口径派生与缺省

三条规则，业务脚本（`calc_verify.py` / `run_bundle.py`）与组包脚本都按它走：

**① 比率分母的收入选择（`bundle_io.revenue_for_ratios(bundle, period)`）**

| `meta.market` | 优先字段 | 回落 | 理由 |
|---|---|---|---|
| `cn` | `operating_revenue`（营业收入） | `total_revenue` | `total_revenue`（营业总收入）含财务子公司利息等非营业收入：茅台 2026Q3 营业总收入 1,332.84 亿 vs 营业收入 1,309.71 亿，差 23.13 亿。拿总收入当毛利率分母 → 89.76%（应 89.58%），单季收入 410.06 亿（应 402.67） |
| `hk` / `us` | `total_revenue` | `operating_revenue` | 两者通常同值，选哪个都不影响；取披露口径更全的那个 |

- 两个字段都缺 → 返回 `(None, None)`，调用方**必须报缺**，不得按 0 计。
- `total_revenue` 仍要照常入包（1.3 收入序列/增速用），只是**不当比率分母**。
- `period` 可传同序位键列表（`["2026H1","2026Q2"]`）：单季倒算时本期与累计基期必须取同一字段，该字段基期缺就整行给 `None`，不许 `total_revenue − operating_revenue` 混算。

**② 派生值 `derived: true`（可选）**

字段块或单期单元格可标 `"derived": true`，表示该值由其他字段推算而来（典型：A 股不披露加权平均股数，组包时用「归母净利 ÷ 基本 EPS」反推 `weighted_avg_shares`）：

```json
"weighted_avg_shares": {
  "unit": "shares", "derived": true,
  "values": {"2026Q3": {"value": 1251065903, "source": {"tier": "L1", "file": "…", "line": 892},
                        "note": "推算：归母净利(元) ÷ 基本每股收益(元/股)，非披露值"}}
}
```

- **派生值不得用于「自证」类校验**：拿它当分母再去验证「归母 ÷ EPS ≈ 股数」，偏差恒为 0，核验等于没做 → 业务脚本遇到派生值输出 `SKIP（… 自证无效）`，不许打「✓容差内」。
- 没标 `derived` 的老包，脚本可退回识别单期 `note` 里的「推算 / 反推」字样（兜底，非契约强制）；**新包请显式标 `derived: true`**。
- 派生值本身可以正常参与其他计算（EPS、每股净资产等），只是不能反过来验证它的来源字段。

**③ 缺值不得按 0 参与计算**

- `null` / 字段不存在 = 缺，**不是 0**。缺输入时指标给 `None` / `N/A` 并点名缺哪个字段。
- 费用项缺失（如苹果无「管理费用」「利息费用」）时，`核心利润` 直接给 `N/A`——按 0 计会让核心利润 ≡ 经营利润（1,224.32 亿的伪结果）。
- **例外**：公司确认无此科目时，写 `0.0` **且带 `source`**（有出处）→ 照常计入，属真实值而非缺省。
- 下游指标若用了「按 0 计」的输入（如 `risk-scan` 的应付账款/利息费用），必须在指标行标 `⚠按0计`、在汇总区列「按 0 计的字段清单」，并把 verdict 降级为「不判」而不是给分。

## 5. `issues`：缺口登记（不许静默留空）

- 字符串数组，每条**点名字段 + 期间**，例：`缺 tax_surcharge@2024Q3：原文该期未披露`。
- **合法登记只有两种写法**（校验器按结构匹配，别的写法不算登记）：
  1. `字段@期间` 紧邻（`@` 后允许一个空格）：`缺 cash_from_sales@2026Q3：…`；
  2. 句子以 `缺 <field>@` 开头，且同一句里出现 `@<period>`，覆盖并列期写法：`缺 cash_from_sales@2026Q3 / @2025Q3（原文两期均未单列）` → 两个期间都算登记。
  字段名按 ASCII 标识符边界匹配、期间按 `@` 前缀 + 数字边界匹配。**只是正文里提到字段名（如写「已另填 deferred_revenue」）不算登记**——提到的地方必须就是这个 `字段@期间` 形态，否则该缺口仍按未登记报 ERROR。
- 不带期间的缺口（`字段缺失` / `期数不足 n<N`）登记为 `缺 <field>：原因` 或 `缺 <field>@<任一期间>：原因` 即可。
- 规则：**需求单要求的字段，凡是缺的（字段不存在 / `data_through` 无值 / 同比基期无值 / 期数不够），必须在 `issues` 里有对应条目**；需求单要求的 `market_series` 序列同理（序列缺失 / 点数不足 / `freq` 不符，登记时点名 `metric`）。没登记 → 校验 ERROR。登记了 → 包合规（exit 0），缺口照样打印出来，由业务 skill 决定怎么处置。
- 登记了但其实齐全的条目 → WARN（过期条目，请删）。判定同样按**字段名 ASCII 标识符边界**匹配：`net_profit` 的过期判定不会被 `parent_net_profit` 的条目顶上（也不会反过来）。
- 非必需字段的 `null` 不强制登记。

## 6. 需求单（业务 skill 侧，`data-requirements.md`）

Markdown 里放一个 ```json 块，校验器读它：

```json
{
  "required": [
    {"field": "total_revenue", "min_periods": 8},
    {"field": "capital_expenditure", "min_periods": 8, "need_yoy_base": false},
    {"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 3}
  ],
  "optional": ["buyback_paid"],
  "market_series": [
    {"metric": "close", "min_points": 250, "freq": ["daily", "weekly"]}
  ]
}
```

- `min_periods`（默认 1）：至少几期有非 null 值
- `need_yoy_base`（默认 `true`）：`data_through` 的同比基期（一年前同期）必须有值
- `markets`（可选）：只对列出的市场强制，如 `["cn"]` 用于 A 股专属科目（税金及附加）；对 `any_of` 条目是**组级**生效。**同一字段要按市场分档期数就写两条**（按条目顺序判定，互不覆盖）：`{"field":"total_revenue","min_periods":20,"markets":["cn"]}` + `{"field":"total_revenue","min_periods":12,"markets":["hk","us"]}`；同理 `sell_expense` 标 `["cn","hk"]`、`sga_expense` 标 `["us"]` 承接美股合并 SG&A
- `any_of`（可选，替代 `field`）：**二选一字段组**，形如 `{"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 3}`。语义：组内任一字段满足 `min_periods`（`need_yoy_base` 按成员算）即整组通过；全组都不满足才产生一条缺口，标签写 `any_of(contract_liab|deferred_revenue)`，kind 里列出各成员实际期数。登记匹配认 `any_of(contract_liab|deferred_revenue)@<period>` 或**任一成员**的 `字段@期间`（同样按 §5 的结构化写法，不许子串蒙）。用途：同一笔客户预收在不同市场按不同名目列示（A 股「合同负债」/ 港股「合約負債」或「遞延收入」/ 美股「Deferred revenue」）。
- `severity`（**可选，缺省 `blocking`**）：该条必需字段缺失时的严重度，`blocking` / `degraded` / `optional`。**未登记**的缺口按档报：`blocking` → ERROR（exit 1）/ `degraded` → WARN / `optional` → INFO；**已登记的缺口（`issues` 点名「字段@期间」）三档一律合规**——分档只决定未登记缺口的噪音级别，不改变 §5「登记即合规」。不写 `severity` 的老需求单（risk-scan / 3r-framework）行为与旧版逐字一致。同一字段在多条条目里出现（如 `total_revenue` 按市场拆两条）必须同档，不一致 → ERROR。
- `optional`：只做字段名合法性检查，不参与缺口判定
- `market_series`（可选）：声明所需行情序列，每项形如 `{"metric": "close", "min_points": 250, "freq": ["daily", "weekly"]}`（`freq` 可选，`min_points` 默认 1）。缺 `metric`、非 `null` 点数不足 `min_points`、或 `freq` 不在允许范围时，若未在 `issues` 登记该 `metric`，报 ERROR（与 `fields` 缺失登记规则一致）
- `required` / `optional` 字段名必须都在标准表内，否则校验报错（防手滑）

## 7. 合并（`bundle_io.merge_bundles`）

`patch` 只填 `base` 里**缺的**（`fields` 中字段不存在或值为 `null`；`market_series` 中 metric 不存在或日期值为 `null`），`base` 有值的一律保留；`issues` 取并集。
典型用法：结构化转载层（L2）做 `base`，财报原文兜底（L1）做 `patch`。兜底去覆盖一个本来正确的值就是倒退。

## 8. 校验器退出码

| 码 | 含义 |
|---|---|
| 0 | 合规（含"缺但已登记 issues"） |
| 1 | 有 ERROR：结构 / 口径 / 未登记缺口 / 需求单字段名打错 |
| 2 | 文件读不进来 |

用了 `--target`（或 `intended_skills`）且与需求单所属 skill 不同时，**非目标缺口已降级为 WARN，不影响退出码**；
其余 ERROR 照旧 exit 1（见 §2「一包多单」）。

`severity=degraded` 的未登记缺口是 WARN、`severity=optional` 的是 INFO，两者都不影响退出码（见 §6）。
已登记的缺口（含 `blocking`）仍是 exit 0，缺口照样逐条打印。

`scripts/migrate_keys.py` 的退出码另算：0 无需迁移 / 迁移成功，1 `--check` 发现差异，2 拒绝迁移（非日历财年需人工映射）或迁移后键冲突，3 读入失败。

## 9. 生产者提示（实测踩过的坑，与工具无关）

- **结构化源在披露当日可能滞后一期**：拿到的最新期还是上季。`data_through` 必须等于本次要拆的报告期；对不上就把本期全部数字从原文取，结构化数据只用来验证历史序列。
- **来源值常是字符串**：`"1234.5"` 直接 `isinstance(x, float)` 判断会静默丢掉全部期间（不报错、拿到空表）。写入前一律转成数字。
- **原文表格列序要先确认**：年报"五年财务摘要"类表格常是左旧右新，直接取首列会把五年前的数当本年。取完与同年正文同句交叉确认首尾两年再落序列。
- **港股公告是繁体**：找科目用繁体关键词（負債/溢利/回購/資本開支），简体搜不到。
- **同一指标两个数字先判口径**：毛 capex vs 净 capex、GAAP vs 经调整——不同口径不是错数，生产者按标准名只填一个口径时在 `note` 写明，不要取平均。
- **非标量数据不进包**：分部表、产销量、电话会原文、业绩指引这些不是单值字段，随包另附（格式由业务 skill 的 `data-requirements.md` 说明），校验器不管它们。

## 10. 第二条入口：`raw_inputs.json`（原文直提，可选）

本契约描述的是**结构化数据包**。手上只有财报原文、不想先建包时，可以按
[`../earnings-teardown/references/raw_inputs.md`](../earnings-teardown/references/raw_inputs.md) 写一份
`raw_inputs.json`，直接喂 `earnings-teardown/scripts/calc_verify.py`：

```json
{
  "meta": {"company": "贵州茅台", "code": "sh600519", "market": "cn", "currency": "CNY",
           "data_through": "FY2026Q3", "capabilities": {"python": true, "web": false, "line_numbers": true}},
  "periods": {"FY2026Q3": {"period_end": "2026-09-30",
    "operating_revenue": {"v": 130970.744, "unit": "CNY_mn",
      "locator": {"tier": "line", "file": "ir-materials/sh600519/600519_贵州茅台_2026_q3.txt",
                  "line": 693, "quote": "营业收入"}}}},
  "segments": {"FY2026Q3": [{"name": "茅台酒", "revenue": {"v": 124500.0, "unit": "CNY_mn", "locator": {"...": "..."}}, "is_sub": false}]}
}
```

- **形态识别**：顶层有 `fields` → 按本契约走数据包路径；有 `periods` → 走 raw 路径；两者都有或都没有 → 拒绝计算（exit 1）。
- **字段与口径不变**：字段名仍取自 `standard-fields.json`，期间键、单位（换算）、`0.0` vs `null`、
  收入口径按市场、CapEx 双口径、股数两口径全部沿用本契约 §3–§4d；raw 没有专属算法。
- **定位换成 `locator` 两档**：`tier=line` 校验 `file` + 正整数 `line` + 非空 `quote`；`tier=section` 只校验
  `section` + `quote`（**≥6 字**），无 `line` 也接受——对应本契约 §4 的 `source.anchor`（`line` / `section`）。
- **blocking 闸门**：目标期缺 `blocking` 字段（7 个标准字段 + 期内保留键 `period_end`，口径见
  `earnings-teardown/data-requirements.md` §零）→ 打印缺项、exit 1，一个数都不算。
- **双轨同数**：`calc_verify.py` 把 raw 换成内存里的等价 bundle 后复用同一套公式函数，两条路对同一期同一公司
  的输出逐字一致（不存在第二份公式实现）。
- raw **不设 `issues`**：缺口靠 `null` + blocking 闸门表达；多期序列、行情、跨 skill 复用仍请建数据包。
