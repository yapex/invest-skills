# risk-scan 跨市场与会计口径坑点清单

> 只列跨市场高发硬坑；通用规则见 `references/rules-methodology.md`，缺口总则见 `data-requirements.md`，本机流程见 `references/local-orchestration.md`，财务子公司还原见 `adapters/financial-subsidiary.md`。

1. **A 股四口径**：`total_assets` 取资产总计；`cash_and_equivalents` 取货币资金；毛利/费用/收现比分母一律用 `operating_revenue`；季报无母公司单体表时 L2-5 用最近年报并声明。
2. **核心利润利息口径**：只扣「利息费用」正值，禁扣「财务费用」整体（净现金公司会虚高）；遇负号费用先核 `calculators/run_bundle.py` 的 `warnings`。
3. **港股繁体词表**：財務費用→`finance_expense`、利息费用→`interest_expense`、遞延收入→`deferred_revenue`（A 股 `contract_liab`/`adv_receipts`）；检索原件必须用繁体。
4. **港股原币防 HKD 污染**：中资港股 L2 源常按期末汇率折算 HKD（与原币 CNY 差 ~10%）；须核重叠年并统一用原币重算，禁混算。
5. **港股 OCF 含股息与 TXT 缺表**：HKFRS 下 OCF 可能含已收股息/利息，获现率 >1.5 须注明不可直比；缺现金流表按「五年概要→MD&A→L2」降级标注。
6. **港股单行应收应付及豁免**：取「應收賬款/應付賬款」单行数（禁汇总口径），港股無中国商业汇票且常无单列研发/其他收益（`scripts/market_specs.py` 已豁免）。
7. **美股 US GAAP 差异**：无 `tax_surcharge`、利息不在核心经营利润桥、SG&A 合并不可强拆、无 CAS `other_income` 与母公司单体表；非 12 月财年必填 `meta.fiscal_year_end`。
8. **归属结构与并购跳变**：少数权益缺则 `total_equity − parent_equity` 标推算；并购/处置期少数股东损益跳变 >50% 须查附注，勿机械判藏亏。
9. **速动双口径与零假零**：`calculators/run_bundle.py` 优先标准速动 `(current_assets − inventory) / current_liabilities`，缺项才回落保守速动 `(cash + AR) / CL`；`null` 禁填 0，量级差 10 倍必复核单位。
10. **港股预付款项混合行与数据包错列抽查**：港股「預付款項、按金及其他資產」常混装金融服务应收、游戏版权费、应收利息与投资方贷款，须回附注拆细；同时抽查港股数据包是否存在流动资产/负债误取比较期列或利息费用误取单季列等问题，有误必以一手原件重算修正。
