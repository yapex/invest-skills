# 跨市场会计坑点清单（references/pitfalls-full.md）

> 通用规则见 `references/rules-methodology.md`；财务子公司见 `adapters/financial-subsidiary.md`。

1. **A 股**：`total_assets`=资产总计；`cash_and_equivalents`=货币资金；毛/费/收现分母用 `operating_revenue`；季报无单体表 L2-5 用最近年报并声明。
2. **利息口径**：核心利润只扣「利息费用」正值（禁扣财务费用整体）；遇负号费用先看 `calculators/run_bundle.py` `warnings`。
3. **港股繁体词表**：財務費用 / 利息費用 / 遞延收入（对应 A 股 `contract_liab`/`adv_receipts`），检索必用繁体。
4. **港股原币**：L2 常折 HKD（与 CNY 差 ~10%），必核重叠年并统一原币重算。
5. **港股 OCF 与缺表**：含已收股息/利息时获现率 >1.5 注明不可直比；缺现金流表按五年概要→MD&A→L2 降级标注。
6. **港股单行及豁免**：取應收/應付賬款单行数；无商业汇票及常无单列研发/其他收益（`scripts/market_specs.py` 已豁免）。
7. **美股 US GAAP**：无 `tax_surcharge`/CAS `other_income`/母公司单体表，SG&A 合并、利息不入核心利润桥；非 12 月财年填 `meta.fiscal_year_end`。
8. **归属与并购**：缺少数权益用 `total_equity−parent_equity` 标推算；少数损益跳变 >50% 查并购/处置附注。
9. **速动与假零**：优先标准速动 `(CA−Inv)/CL`，缺项回落保守速动 `(Cash+AR)/CL`；`null` 禁填 0，差 10× 复核单位。
10. **港股混装行与错列抽查**：「預付款項、按金及其他資產」常混金融应收/版权费/应收利息/贷款，必回附注拆细；抽查数据包流动资产/负债误取比较期列或利息误取单季列，有误必回 L1 重算。
