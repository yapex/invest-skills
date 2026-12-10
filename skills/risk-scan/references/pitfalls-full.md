# risk-scan 跨市场与会计口径坑点清单

> 本清单只保留实操高发、易导致计算或判断失真的跨市场与会计口径坑点（通用规则见 `references/rules-methodology.md`，缺口总则见 `data-requirements.md`，本机执行分叉见 `references/local-orchestration.md`）。

1. **A 股四口径铁律**：① `total_assets` 取「资产总计」；② `cash_and_equivalents` 取「货币资金」；③ 毛利/费用/收现比分母严格用 `operating_revenue`（非含财务公司利息的 `total_revenue`）；④ 季报无母公司单体表，L2-5 用最近年报并在数据缺失栏说明。
2. **核心利润利息口径**：只扣利润表「利息费用」正值，严禁扣「财务费用」整体——净现金型公司财务费用为负，整扣会虚高核心利润；若数据源将成本/费用按负号列示，核对 `run_bundle.py` 输出的 `warnings` 告警。
3. **港股词表与繁体检索**：財務費用 → `finance_expense`、利息费用行 → `interest_expense`、遞延收入 → `deferred_revenue`（A 股合同负债 → `contract_liab`、预收 → `adv_receipts`）；港股原件检索必须用繁体关键词。
4. **港股原币防 HKD 折算污染**：中资港股结构化源常按期末汇率折算 HKD，与原币 CNY 差 ~10% 且扭曲比率；须核重叠年，全包统一用年报原币重算，禁两币种混算。
5. **港股 OCF 含投资股息与 TXT 缺现金流表**：HKFRS 下 OCF 可能含已收股息/利息，获现率 >1.5 时须核查并注明不可与 A/美股直接横比；若港股年报 TXT 缺现金流表，按「五年财务概要 → MD&A 现金叙述 → L2 序列交叉核对」降级并标注。
6. **港股贸易应收/应付单行口径**：禁拿汇总口径冒充贸易应收应付，须取原文「應收賬款/應付賬款」单行数；其他应收未单列写「无法判断」；港股无中国商业汇票（應付票據常属债券/有息负债）且常将研发并入一般及行政开支、无 CAS 其他收益单列行（`market_specs.py` 已内置豁免）。
7. **美股口径差异**：US GAAP 无 `tax_surcharge`、利息费用不在核心经营利润桥中、SG&A 合并不可强拆、无 CAS `other_income` 单列行、无母公司单体披露（L2-5 标不适用）；LIFO 存货与含息 OCF 跨境对比须注明；非 12 月财年必须声明 `meta.fiscal_year_end`。
8. **财务子公司集团 OCF 还原**：合并表出现吸收存款/拆出资金/买入返售/发放贷款 → 必须先按 `adapters/financial-subsidiary.md` 与 `calculators/calc_fin_sub_ocf.py` 四科目还原主业 OCF，再判净现比、获现率与偿债覆盖，并重算归因（防把真实回款变慢错推给金融板块）。
9. **轻资产/平台与蛮牛型防误报**：平台型公司先加载 `adapters/industry-red-flags.md` 声明裁剪制造业规则；OCF 强劲且净现金充裕的「蛮牛型（+-+）」属主动扩产，不判 C6 高危，降级关注并跟踪转固回报。
10. **归属结构取数细节**：少数损益（A 股所有权归属段 / 港股非控制性權益 / 美股 "not material" 标通过）、少数权益（缺则 `total_equity − parent_equity` 标推算）；并购/处置期 MI 跳变 >50% 须查附注归因，勿机械判藏亏。
11. **速动比率双口径一致**：`calculators/calc_solvency.py` 与 `run_bundle.py` 优先采用标准速动 `(current_assets − inventory) / current_liabilities`，仅当缺 `inventory` 或 `current_assets` 时回落保守速动 `(cash + accounts_receivable) / current_liabilities`；手算台账须保持同口径。
12. **固化计算器优先与零假零**：所有指标走 `calculators/run_bundle.py`，可交叉对照 `../earnings-teardown/scripts/calc_verify.py`；`0.0` 须有附注或恒等式支撑，`null` 严禁填 0；净现金/市值/权益量级差 10 倍必复核单位。
