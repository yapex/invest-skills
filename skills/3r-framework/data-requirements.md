# 3r-framework 数据需求单

> 本 skill **只声明要什么**。契约与校验见 `../invest-shared/data-bundle.md`；开工前必跑 `python3 scripts/validate_market.py <bundle.json>`（按 `meta.market` 路由至 `markets/cn/requirements.md` / `markets/hk/requirements.md` / `markets/us/requirements.md` 并调 `../invest-shared/scripts/validate_bundle.py`，`exit 0` 才动手；配置表见 `scripts/market_specs.py`）。字段名取自 `../invest-shared/standard-fields.json`；财报科目禁 L3。

```json
{
  "required": [
    {"field": "operating_revenue", "min_periods": 10},
    {"field": "total_revenue", "min_periods": 10, "markets": ["cn"]},
    {"field": "parent_net_profit", "min_periods": 10},
    {"field": "deduct_profit", "min_periods": 10, "markets": ["cn"]},
    {"field": "operating_profit", "min_periods": 10},
    {"field": "operating_cash_flow", "min_periods": 10},
    {"field": "capital_expenditure", "min_periods": 10},
    {"field": "dividends_paid", "min_periods": 10},
    {"field": "buyback_paid", "min_periods": 10},
    {"field": "financing_cash_flow", "min_periods": 10},
    {"field": "parent_equity", "min_periods": 10},
    {"field": "total_equity", "min_periods": 10},
    {"field": "total_assets", "min_periods": 10},
    {"field": "cash_and_equivalents", "min_periods": 10},
    {"field": "interest_bearing_debt", "min_periods": 10},
    {"field": "total_shares", "min_periods": 1, "need_yoy_base": false},
    {"field": "close", "min_periods": 1, "need_yoy_base": false},
    {"any_of": ["gross_profit", "operating_cost"], "min_periods": 10, "severity": "degraded"},
    {"field": "sell_expense", "min_periods": 10, "markets": ["cn", "hk"], "severity": "degraded"},
    {"field": "sga_expense", "min_periods": 10, "markets": ["us"], "severity": "degraded"},
    {"field": "accounts_receivable", "min_periods": 10, "severity": "degraded"},
    {"any_of": ["contract_liab", "adv_receipts", "deferred_revenue"], "min_periods": 10, "severity": "degraded"}
  ],
  "optional": [
    "investing_cash_flow", "net_profit", "minority_interest_income",
    "admin_expense", "rd_expense", "depreciation_amortization", "basic_eps", "diluted_eps",
    "total_liabilities", "minority_interest_equity", "current_assets", "current_liabilities",
    "short_term_debt", "long_term_debt", "bond_payable", "non_current_liabilities_due_1y",
    "fixed_assets", "construction_in_progress", "intangible_assets", "goodwill", "long_term_investment",
    "inventory", "accounts_payable",
    "other_current_assets", "share_capital", "capital_reserve", "retained_earnings", "taxes_paid", "interest_paid",
    "market_cap", "circ_market_cap", "circ_shares", "dividend_per_share"
  ],
  "market_series": [
    {"metric": "close", "min_points": 60, "freq": ["daily", "weekly", "monthly"]},
    {"metric": "pe_ttm", "min_points": 60, "freq": ["daily", "weekly", "monthly"]}
  ]
}
```

- **期间与键**：`min_periods: 10` = 10 个 `FY{YYYY}`（非自然年声明 `meta.fiscal_year_end`；旧键用 `../invest-shared/scripts/migrate_keys.py`）+ 最新累计期 `FY{YYYY}Q{n}/H{n}` 及同比基期；**比率不进包**。`market_series` 月末取点 ≥60 点（不足入 `issues`）。

## 一、关键跨市场口径边界（非显而易见项）

- **A 股**：`total_revenue` 仅作 1.3 营收序列优先口径（防财务公司利息干扰），其余分母用 `operating_revenue`；`deduct_profit` 作 3.6 分子优先口径；`dividends_paid` 含付息须在 `note` 标注；2020 前 `adv_receipts` 与 2020 起 `contract_liab` 由脚本合并；入包前须对年报归母净利（0.5% 容差，坑点 40）。
- **港股**：报表原币（如 `CNY`）与行情 `HKD` 不一致时，财务序列一律按**年报本位币重算**（坑点 41）；`capital_expenditure` 必取「物业设备 + 无形资产」现金付款两行合计（计提口径禁入包，坑点 35）；实付股息核次年中报；缺现金表按「五年概要→MD&A→结构化」降级。
- **美/日股**：美股只填 `sga_expense`（禁与 `sell_expense` 混填），10 年走 SEC XBRL 10-K（350–380 天）并按 `filed` 日逐条修拆股（坑点 23，`references/us-market-field-map.md`）；日股走决算短信 PDF + XLS + Yahoo Finance（`references/japan-market-data.md`）。
- **资产/股本/行情**：`cash_and_equivalents` 原文优先；`goodwill` 无则写 `0.0`；`total_shares` 回购注销须逐期更新（坑点 36）；`close` 的 `adjust` 必为 `none`；**`market_series.pe_ttm` 逐点取该日已披露最新 TTM**（禁沿用 `as_of` TTM，null 禁填 0/沿用邻期，有效点 `<80%` 仅参考）；**市值一律自建 `close × total_shares`**，`market_cap` 仅作 >20% 校验（坑点 19）。
- **缺失处置 6 条**：① 本期核心字段缺→不入文 ② 历史缺先补原文，否则注明禁编数 ③ `null ≠ 0` ④ 全 0 表停查映射（坑点 14）⑤ 指标冲突并列标签 ⑥ 降级源不降标准。

## 二、随包材料与计算器速查

- **外部传参材料（无内置默认路径）**：10 年+最新年报 TXT（`consistency.py --verify-dir` / `annual_cf_extract.py` / `annual_series_extract.py`）、公告全表（`triage.py --events-file`）、回购流水（`buyback_percentile.py --buyback-file`）、同行包与行业总量（`market_position.py --peers --l2-file`，缺 L2 禁称行业份额）、清噪序列（`--np-file`）、追溯重述（内置 `scripts/data/restated.json`）、近 2–4 期电话会纪要（缺则禁拍脑袋写悲观投入）、快照 `snapshot_3r.json`（`references/local-orchestration.md`）、当日汇率与 G3 六参数。
- **核心脚本（`scripts/`）**：`run_3r_check.py`（统一串联预检 + 六计算器：`consistency.py` / `pricing_power.py` / `gold_content.py` `--shares` 传股 `--mv-base 年:亿` / `shareholder_return.py` / `roiic.py` / `pe_percentile.py`）；专项与估值：`market_position.py`、`buyback_percentile.py`、`g3_valuation.py` / `dcf_scenario.py` / `implied_growth_revalue.py`（`--shares` 传亿股，港股必 `--e0-pre --fx-to-cny`）、`triage.py`、`build_pe_series.py`。

## 三、坑点去向与跨 skill 复用

- 取数工程坑点已收敛入本单；判卷规则坑点（11/11c/13/15–17/20/24–30/32–34/37/39）见 `references/pitfalls-full.md`；本机环境与归档（12/18/21）见 `references/local-orchestration.md`。
- 跨 skill 复用前先跑 `python3 ../invest-shared/scripts/requirements_diff.py <bundle.json> --src <源需求单> --dst markets/<cn|hk|us>/requirements.md`（加 `--strict` 阻断缺口），确认补齐或显式 `run_3r_check.py --skip-validate` 降级执行。
