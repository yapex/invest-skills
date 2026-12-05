# 第一段：核心数据展示

> 历史细则参考：现行报告表达采用六档中文（见 ../../references/output-format.md §6.1），组合加分以 C1–C7 为准；本文件仅作维度与阈值细则参考。

财务快照，让读者快速了解公司全貌。

---

## 1. 需要的数据与计算

### 数据来源

数据包 `bundle.json`（标准字段序列，十年；需求单见 `data-requirements.md`）：net_profit, operating_revenue（A股另给 total_revenue）, total_assets, total_equity, operating_cash_flow, gross_profit, operating_profit, total_liabilities, cash_and_equivalents, interest_bearing_debt, ROE 自算=parent_net_profit/parent_equity

### 需要的字段

| 类别 | 字段 |
|------|------|
| 利润表 | `total_revenue`, `net_profit`, `gross_profit`, `operating_profit` |
| 资产负债表 | `total_assets`, `total_equity`, `total_liabilities` |
| 现金流量表 | `operating_cash_flow` |
| 计算器 | `roe` |

### 计算公式（内部计算）

| 指标 | 公式 |
|------|------|
| 毛利率 | `(total_revenue - gross_profit) / total_revenue` |
| 净利率 | `net_profit / total_revenue` |
| 资产负债率 | `total_liabilities / total_assets` |
| 现金流/净利润 | `operating_cash_flow / net_profit` |
| 净资产收益率 | 直接取 `roe` 字段 |

---

## 2. 展示样例

### 核心财务指标表（10年）

| 年份 | 营收 | 净利润 | 毛利率 | 净利率 | ROE | 现金流/净利润 | 资产负债率 |
|------|------|--------|--------|--------|-----|---------------|------------|
| 2015 | 100亿 | 10亿 | 45% | 10% | 15% | 1.2✅ | 45% |
| 2016 | 115亿 | 12亿 | 44% | 10.4% | 14% | 1.1✅ | 48% |
| 2017 | 130亿 | 14亿 | 43% | 10.8% | 16% | 0.9⚠️ | 50% |
| ... | ... | ... | ... | ... | ... | ... | ... |

> 趋势符号：↑ 增长 / → 持平 / ↓ 下降

### 资产与权益

| 年份 | 总资产 | 总负债 | 净资产 | 有息负债 | 现金/有息 |
|------|--------|--------|--------|----------|-----------|
| 2015 | 500亿 | 225亿 | 275亿 | 100亿 | 1.5✅ |
| ... | ... | ... | ... | ... | ... |

---

## 3. 核查结果

### 数据完整性检查

| 检查项 | 结果 |
|--------|------|
| 数据年限 | ✅ 10年（2015-2024） |
| 营收数据 | ✅ 完整 |
| 净利润数据 | ✅ 完整 |
| 资产负债数据 | ✅ 完整 |
| 现金流数据 | ✅ 完整 |
| ROE 数据 | ✅ 完整 |
| 🟡 缺失项 | `gross_profit` 2016-2018 缺失 |

### 数据平衡检查

| 检查项 | 结果 |
|--------|------|
| 资产负债平衡 | ✅ 总资产 ≈ 总负债 + 净资产 |
| 利润表与现金流 | ✅ 净利润与经营现金流同向 |
| 趋势合理性 | ✅ 营收逐年增长，无异常跳变 |

---

## 4. 数据溯源声明

```
数据来源：数据包 bundle.json（L1 / L2 来源层级已标，十年）
数据年限：2015-2024（共10年）
数据完整性：[完整/🟡部分缺失：gross_profit 2016-2018]
分析日期：YYYY-MM-DD
```
