"""数据包层离线单测（纯标准库）。
跑法: cd <repo> && python3 -m unittest discover -s tests -v
"""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))
import bundle_io  # noqa: E402
from bundle_io import merge_bundles, prev_year, series  # noqa: E402
from validate_bundle import load_fields, load_requirements, validate  # noqa: E402

FIELDS = load_fields(SKILL / "standard-fields.json")
REQ_MD = """# 需求单（测试用）
```json
{"required": [{"field": "total_revenue", "min_periods": 3},
              {"field": "capital_expenditure", "min_periods": 1, "need_yoy_base": false}],
 "optional": ["buyback_paid"]}
```
"""


def l1(v, line=977):
    return {"value": v, "source": {"tier": "L1", "file": "sh600519/x.txt", "line": line}}


def l2(v):
    return {"value": v, "source": {"tier": "L2", "provider": "x"}}


def good_bundle():
    return {
        "schema_version": "1.0",
        "meta": {"company": "贵州茅台", "code": "sh600519", "market": "cn", "currency": "CNY",
                 "data_through": "2026Q3", "report_type": "quarterly", "as_of": "2026-12-01"},
        "fields": {
            "total_revenue": {"unit": "CNY_mn", "cumulative": True,
                              "values": {"2024Q3": l2(100.0), "2025Q3": l2(120.0), "2026Q3": l2(140.0)}},
            "capital_expenditure": {"unit": "CNY_mn", "cumulative": True,
                                    "values": {"2026Q3": l1(12.5)}},
            "goodwill": {"unit": "CNY_mn", "cumulative": False, "values": {"2026Q3": l1(0.0)}},
            "total_shares": {"unit": "shares_mn", "cumulative": False, "values": {"2026Q3": l2(1256.2)}},
        },
        "issues": [],
    }


REQ = json.loads(re.search(r"```json\s*\n(.*?)```", REQ_MD, re.S).group(1))

# 旧键 → 财年键时补的名义期末（与 migrate_keys.py 对日历财年的补法一致）
_NOMINAL_END = {"Q1": "03-31", "Q2": "06-30", "H1": "06-30", "Q3": "09-30",
                "Q4": "12-31", "H2": "12-31", "FY": "12-31"}


def to_fy(bundle):
    """把旧键包整体迁成财年键 + 名义期末（测试 helper，等价于 migrate_keys.py 对日历财年的输出）。

    财年键包里每个期间条目都必须带 `period_end`（契约 §3，C14），所以凡是要测财年键行为的
    用例都从这里起手，别手搓零散的 FY 键（否则其余单元格会因缺 period_end 报 ERROR）。
    """
    for f in bundle["fields"].values():
        for block in ("values", "single_quarter"):
            cells = f.get(block)
            if not isinstance(cells, dict):
                continue
            out = {}
            for p, cell in cells.items():
                parts = bundle_io.period_parts(p)
                if not parts:
                    out[p] = cell
                    continue
                year, suffix, _ = parts
                cell = dict(cell) if isinstance(cell, dict) else cell
                if isinstance(cell, dict):
                    cell.setdefault("period_end", f"{year}-{_NOMINAL_END[suffix]}")
                out[bundle_io.period_key(year, suffix)] = cell
            f[block] = out
    meta = bundle["meta"]
    if bundle_io.period_parts(meta.get("data_through")):
        meta["data_through"] = bundle_io.canonical_period(meta["data_through"])
    return bundle



class ValidateTest(unittest.TestCase):
    def errors(self, b, req=REQ):
        return validate(b, FIELDS, req)[0]

    def test_compliant_bundle_has_no_errors(self):
        self.assertEqual(validate(good_bundle(), FIELDS, REQ), ([], [], []))

    def test_required_field_absent_and_unregistered_is_error(self):
        b = good_bundle(); del b["fields"]["total_revenue"]
        errs = self.errors(b)
        self.assertTrue(any("total_revenue" in e and "issues 未登记" in e for e in errs), errs)

    def test_registered_gap_is_not_error_but_is_reported(self):
        b = good_bundle(); del b["fields"]["total_revenue"]
        b["issues"] = ["缺 total_revenue：结构化源无此科目，原文未找到"]
        errors, _, gaps = validate(b, FIELDS, REQ)
        self.assertEqual(errors, [])
        self.assertIn(("total_revenue", None, "字段缺失"), gaps)

    def test_null_at_data_through_must_name_period(self):
        b = good_bundle(); b["fields"]["total_revenue"]["values"]["2026Q3"]["value"] = None
        b["issues"] = ["缺 total_revenue@2025Q3"]  # 登记了错的期间
        errs = self.errors(b)
        # 缺口按财年键打印（C14），但旧写法登记同样认（见下一条 append）
        self.assertTrue(any("total_revenue@FY2026Q3" in e for e in errs), errs)
        b["issues"].append("缺 total_revenue@2026Q3")
        self.assertEqual(self.errors(b), [])

    def test_yoy_base_missing(self):
        b = good_bundle(); del b["fields"]["total_revenue"]["values"]["2025Q3"]
        errs = self.errors(b)
        self.assertTrue(any("total_revenue@FY2025Q3" in e and "同比基期" in e for e in errs), errs)

    def test_min_periods_shortfall(self):
        b = good_bundle(); b["fields"]["total_revenue"]["values"] = {"2025Q3": l2(1), "2026Q3": l2(2)}
        errs = self.errors(b)
        self.assertTrue(any("期数不足 2<3" in e for e in errs), errs)

    def test_stale_issue_warns(self):
        b = good_bundle(); b["issues"] = ["缺 total_revenue@2026Q3"]
        _, warns, _ = validate(b, FIELDS, REQ)
        self.assertTrue(any("过期" in w for w in warns), warns)

    def test_cumulative_must_match_statement(self):
        b = good_bundle(); b["fields"]["total_revenue"]["cumulative"] = False
        self.assertTrue(any("cumulative" in e for e in self.errors(b)))
        b = good_bundle(); b["fields"]["goodwill"]["cumulative"] = True
        self.assertTrue(any("cumulative" in e for e in self.errors(b)))

    def test_unit_must_match_currency(self):
        b = good_bundle(); b["fields"]["total_revenue"]["unit"] = "HKD_mn"
        self.assertTrue(any("unit" in e for e in self.errors(b)))
        b = good_bundle(); b["fields"]["total_shares"]["unit"] = "CNY_mn"
        self.assertTrue(any("shares" in e for e in self.errors(b)))

    def test_tier_rules(self):
        b = good_bundle(); b["fields"]["capital_expenditure"]["values"]["2026Q3"]["source"].pop("line")
        self.assertTrue(any("file + line" in e for e in self.errors(b)))
        b = good_bundle(); b["fields"]["capital_expenditure"]["values"]["2026Q3"] = {"value": 1, "source": {"tier": "L3", "provider": "blog"}}
        self.assertTrue(any("不被允许" in e for e in self.errors(b)))
        b = good_bundle(); b["fields"]["total_revenue"]["values"]["2026Q3"] = {"value": 1, "source": {"tier": "L2"}}
        self.assertTrue(any("provider" in e for e in self.errors(b)))

    def test_unknown_field_and_bool_value_rejected(self):
        b = good_bundle(); b["fields"]["TotalOperatingRevenue"] = b["fields"].pop("total_revenue")
        self.assertTrue(any("TotalOperatingRevenue" in e and "标准字段表" in e for e in self.errors(b)))
        b = good_bundle(); b["fields"]["goodwill"]["values"]["2026Q3"]["value"] = True
        self.assertTrue(any("须为数字或 null" in e for e in self.errors(b)))

    def test_period_after_data_through_and_bad_key(self):
        b = good_bundle(); b["fields"]["total_revenue"]["values"]["2027Q1"] = l2(1)
        self.assertTrue(any("晚于 data_through" in e for e in self.errors(b)))
        b = good_bundle(); b["fields"]["total_revenue"]["values"]["2026-09"] = l2(1)
        self.assertTrue(any("非法期间键" in e for e in self.errors(b)))

    def test_fy_and_q4_or_h2_same_year_is_error(self):
        b = to_fy(good_bundle())
        vals = b["fields"]["total_revenue"]["values"]
        # 同期未并存、无 alias_of → ERROR（保留 C9 防重复计数的意图，判据从「同年」改为「同期未」）
        vals["FY2025"] = {**l2(500.0), "period_end": "2025-12-31"}
        vals["FY2025Q4"] = {**l2(500.0), "period_end": "2025-12-31"}
        errs = self.errors(b)
        self.assertTrue(any("FY2025Q4" in e and "alias_of" in e for e in errs), errs)
        # 同期未 + alias_of → 允许并存（十月财年 / Q4 累计 ≡ FY）
        vals["FY2025Q4"]["alias_of"] = "FY2025"
        self.assertEqual(self.errors(b), [])
        # 同期未不同却与 FY 并存 → FY 封闭 ERROR（旧规则下这条合法，新规则要挡）
        vals["FY2025Q4"] = {**l2(500.0), "period_end": "2025-09-27"}
        self.assertTrue(any("FY 封闭" in e for e in self.errors(b)), self.errors(b))

    def test_requirement_field_not_in_table(self):
        errs = self.errors(good_bundle(), {"required": [{"field": "rev"}]})
        self.assertTrue(any("rev" in e for e in errs), errs)

    def test_markets_filter_skips_other_markets(self):
        b = good_bundle()  # market=cn
        req = {"required": [{"field": "tax_surcharge", "markets": ["hk"]}]}
        self.assertEqual(validate(b, FIELDS, req)[0], [])
        req = {"required": [{"field": "tax_surcharge", "markets": ["cn"]}]}
        self.assertTrue(any("tax_surcharge" in e for e in self.errors(b, req)))

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            bp, rp = Path(d) / "b.json", Path(d) / "req.md"
            rp.write_text(REQ_MD, encoding="utf-8")
            cmd = [sys.executable, str(SKILL / "scripts" / "validate_bundle.py"), str(bp), "--requirements", str(rp)]
            bp.write_text(json.dumps(good_bundle(), ensure_ascii=False), encoding="utf-8")
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            b = good_bundle(); del b["fields"]["capital_expenditure"]
            bp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("capital_expenditure", r.stdout)


class FyQ4AliasTest(unittest.TestCase):
    """契约 §3（C14）：期末唯一 + FY 封闭 + `alias_of`（旧的「同年 FY 与 Q4/H2 互斥」已废）。

    判据从「同一年份」改成「同一 period_end」：苹果 `FY2025`（2025-09-27）与 `FY2026Q1`
    （2025-12-27）期末不同 → 允许并存；十月财年 `FY2026Q4` 与 `FY2026` 同期未 → 允许但必须
    `alias_of`。
    """

    def bundle(self, q4_entry, extra=None, field_alias=None, fy_entry=None):
        b = to_fy(good_bundle())
        vals = b["fields"]["total_revenue"]["values"]
        vals["FY2025"] = fy_entry if fy_entry is not None else {**l2(500.0), "period_end": "2025-12-31"}
        vals.update(extra or {})
        vals["FY2025Q4"] = q4_entry
        if field_alias:
            b["fields"]["total_revenue"]["alias_of"] = field_alias
        return b

    def errors(self, b):
        return validate(b, FIELDS, REQ)[0]

    def test_aliased_q4_may_coexist_with_fy(self):
        errs = self.errors(self.bundle({**l2(500.0), "period_end": "2025-12-31", "alias_of": "FY2025"}))
        self.assertEqual(errs, [])

    def test_field_level_alias_covers_all_q4_cells(self):
        errs = self.errors(self.bundle({**l2(500.0), "period_end": "2025-12-31"}, field_alias="FY2025"))
        self.assertEqual(errs, [])

    def test_h2_alias_is_treated_the_same_way(self):
        b = to_fy(good_bundle())
        vals = b["fields"]["total_revenue"]["values"]
        vals["FY2024"] = {**l2(400.0), "period_end": "2024-12-31"}
        vals["FY2024H2"] = {**l2(400.0), "period_end": "2024-12-31", "alias_of": "FY2024"}
        self.assertEqual(self.errors(b), [])

    def test_alias_pointing_to_missing_key_is_error(self):
        errs = self.errors(self.bundle({**l2(500.0), "period_end": "2025-12-31", "alias_of": "FY2024"}))
        self.assertTrue(any("FY2025Q4" in e and "alias_of" in e for e in errs), errs)

    def test_alias_must_be_same_year_fy_key(self):
        errs = self.errors(self.bundle({**l2(500.0), "period_end": "2025-12-31", "alias_of": "FY2024"},
                                       extra={"FY2024": {**l2(400.0), "period_end": "2024-12-31"}}))
        self.assertTrue(any("须指向同期末的 FY2025" in e for e in errs), errs)
        errs = self.errors(self.bundle({**l2(500.0), "period_end": "2025-12-31", "alias_of": "2025"}))
        self.assertTrue(any("alias_of 须指向同期末的 FY2025" in e for e in errs), errs)

    def test_alias_only_needed_when_fy_coexists(self):
        b = to_fy(good_bundle())
        b["fields"]["total_revenue"]["values"]["FY2025Q4"] = {**l2(500.0), "period_end": "2025-12-31"}
        self.assertEqual(self.errors(b), [])  # 没有 FY2025 → 无别名对象，合法

    def test_different_period_end_allows_fy_and_quarter_to_coexist(self):
        # 苹果案例：FY2025（09-27 财年末）与 FY2026Q1（12-27 季末）是两个期末，必须允许并存
        b = to_fy(good_bundle())
        vals = b["fields"]["total_revenue"]["values"]
        vals["FY2025"] = {**l2(500.0), "period_end": "2025-09-27"}
        vals["FY2026Q1"] = {**l2(120.0), "period_end": "2025-12-27"}
        self.assertEqual(self.errors(b), [])

    def test_same_period_end_two_names_is_error(self):
        b = to_fy(good_bundle())
        vals = b["fields"]["total_revenue"]["values"]
        vals["FY2025Q3"] = {**l2(300.0), "period_end": "2025-09-30"}
        vals["FY2025H1"] = {**l2(200.0), "period_end": "2025-09-30"}  # 同一期末两个名字
        errs = self.errors(b)
        self.assertTrue(any("期末唯一" in e for e in errs), errs)


def us_bundle():
    """同一份 good_bundle 换成美股/美元（字段与期间不变）。

    美股必须声明 `meta.fiscal_year_end`（契约 §3，C14）：这里用日历财年 12-31。
    """
    b = good_bundle()
    b["meta"].update({"company": "Apple", "code": "AAPL", "market": "us", "currency": "USD",
                      "fiscal_year_end": "12-31", "fiscal_calendar": "calendar"})
    for f in b["fields"].values():
        if str(f.get("unit", "")).startswith("CNY"):
            f["unit"] = "USD" + f["unit"][3:]
    return b


class MarketSplitRequirementTest(unittest.TestCase):
    """需求单按市场分档（契约 §6）：美股 SG&A 合并 / 财务费用 / 分市场期数。"""

    def errors(self, b, req):
        return validate(b, FIELDS, req)[0]

    def test_sga_required_only_for_us(self):
        req = {"required": [{"field": "sga_expense", "min_periods": 1, "markets": ["us"]}]}
        b = us_bundle()
        self.assertTrue(any("sga_expense" in e for e in self.errors(b, req)))
        b["fields"]["sga_expense"] = {"unit": "USD_mn", "cumulative": True,
                                      "values": {"2025Q3": l2(8.0), "2026Q3": l2(10.0)}}
        self.assertEqual(self.errors(b, req), [])
        # A 股包不要求（腾讯/茅台不填 sga_expense 也不算缺口）
        self.assertEqual(self.errors(good_bundle(), req), [])

    def test_sell_and_admin_not_required_for_us(self):
        req = {"required": [
            {"field": "sell_expense", "min_periods": 1, "markets": ["cn", "hk"]},
            {"field": "admin_expense", "min_periods": 1, "markets": ["cn", "hk"]},
        ]}
        self.assertEqual(self.errors(us_bundle(), req), [])
        errs = self.errors(good_bundle(), req)  # cn 包缺两项 → 两个缺口
        self.assertTrue(any("sell_expense" in e for e in errs), errs)
        self.assertTrue(any("admin_expense" in e for e in errs), errs)

    def test_total_revenue_split_periods_by_market(self):
        req = {"required": [
            {"field": "total_revenue", "min_periods": 20, "markets": ["cn"]},
            {"field": "total_revenue", "min_periods": 12, "markets": ["hk", "us"]},
        ]}
        keys = ["2025Q3", "2026Q3"] + [f"{y}FY" for y in range(2024, 2014, -1)]
        self.assertEqual(len(keys), 12)

        def with_keys(b):
            b["fields"]["total_revenue"]["values"] = {k: l2(1.0) for k in keys}
            return b

        self.assertEqual(self.errors(with_keys(us_bundle()), req), [])       # 美股 12 期即满足
        errs = self.errors(with_keys(good_bundle()), req)                     # A 股 12 期仍缺 8 期
        self.assertTrue(any("期数不足 12<20" in e for e in errs), errs)


class SgaExclusiveTest(unittest.TestCase):
    """C12：合并 SG&A（sga_expense）与销售/管理费用互斥（契约 §4）。"""

    @staticmethod
    def _fee(value=10.0):
        return {"unit": "USD_mn", "cumulative": True,
                "values": {"2025Q3": l2(value), "2026Q3": l2(value)}}

    def run3(self, b):
        return validate(b, FIELDS, None)

    def test_us_sga_only_is_clean(self):
        b = us_bundle(); b["fields"]["sga_expense"] = self._fee()
        errors, warnings, _ = self.run3(b)
        self.assertFalse([e for e in errors if "sga_expense" in e], errors)
        self.assertFalse([w for w in warnings if "sga_expense" in w], warnings)

    def test_us_sell_without_sga_warns_to_migrate(self):
        """美股把合并 SG&A 错挂 sell/admin：不报错，但必须 WARN 指名该迁 sga_expense。"""
        b = us_bundle(); b["fields"]["sell_expense"] = self._fee()
        errors, warnings, _ = self.run3(b)
        self.assertFalse([e for e in errors if "sga_expense" in e], errors)
        self.assertTrue(any("sga_expense" in w and "错挂" in w for w in warnings), warnings)

    def test_sga_plus_sell_is_error_double_deduction(self):
        b = us_bundle()
        b["fields"]["sga_expense"] = self._fee()
        b["fields"]["sell_expense"] = self._fee()
        errors, _, _ = self.run3(b)
        self.assertTrue(any("同时有值" in e and "双扣" in e for e in errors), errors)

    def test_sga_on_non_us_pack_is_error(self):
        b = good_bundle()
        b["fields"]["sga_expense"] = {"unit": "CNY_mn", "cumulative": True,
                                      "values": {"2026Q3": l2(10.0)}}
        errors, _, _ = self.run3(b)
        self.assertTrue(any("只适用于美股" in e for e in errors), errors)

    def test_existing_packs_unaffected(self):
        """cn 包只有 sell/admin、没有 sga → 三条判据一条都不触发（老包不因新规则变红）。"""
        b = good_bundle()
        b["fields"]["sell_expense"] = self._fee()
        b["fields"]["admin_expense"] = self._fee()
        errors, warnings, _ = self.run3(b)
        self.assertFalse([x for x in errors + warnings if "sga_expense" in x], (errors, warnings))


class MarketSeriesMetaMergeTest(unittest.TestCase):
    """C12：merge_bundles 除 unit/freq/source/currency 外还要搬 adjust / method / note。"""

    def test_merge_copies_adjust_method_note(self):
        base = hk_bundle()
        del base["market_series"]["close"]["adjust"]
        patch = {"market_series": {
            "close": {"adjust": "qfq", "note": "复权口径说明"},
            "pe_ttm": dict(ms_entry("ratio", "monthly", {"2026-01-31": 20.0}),
                           method="contract", note="TTM 口径说明"),
        }}
        out = merge_bundles(base, patch)
        self.assertEqual(out["market_series"]["close"]["adjust"], "qfq")
        self.assertEqual(out["market_series"]["close"]["note"], "复权口径说明")
        self.assertEqual(out["market_series"]["pe_ttm"]["method"], "contract")
        self.assertEqual(out["market_series"]["pe_ttm"]["note"], "TTM 口径说明")
        self.assertEqual(out["market_series"]["pe_ttm"]["values"], {"2026-01-31": 20.0})

    def test_merge_does_not_overwrite_existing_meta_keys(self):
        base = hk_bundle()  # close.adjust 已是 none
        out = merge_bundles(base, {"market_series": {"close": {"adjust": "qfq", "method": "adjusted"}}})
        self.assertEqual(out["market_series"]["close"]["adjust"], "none")      # 已有的不覆盖
        self.assertEqual(out["market_series"]["close"]["method"], "adjusted")  # 缺的补上


class IoTest(unittest.TestCase):
    def test_prev_year(self):
        self.assertEqual(prev_year("2026Q3"), "2025Q3")
        self.assertEqual(prev_year("2026FY"), "2025FY")
        self.assertEqual(prev_year("FY2026Q3"), "FY2025Q3")   # 财年键进、财年键出（C14）
        self.assertEqual(prev_year("FY2026"), "FY2025")
        self.assertIsNone(prev_year("2026-09"))

    def test_series_sorted_and_scaled(self):
        s = series(good_bundle(), "total_revenue")
        # 期间键统一归一到财年键（契约 §3，C14）：包里是旧键也按 FY 形式输出
        self.assertEqual([p for p, _ in s], ["FY2024Q3", "FY2025Q3", "FY2026Q3"])
        self.assertEqual(s[-1][1], 140.0 * 1e6)
        self.assertEqual(series(good_bundle(), "nope"), [])

    def test_merge_only_fills_nulls(self):
        base = good_bundle()
        base["fields"]["total_revenue"]["values"]["2026Q3"]["value"] = None
        base["fields"]["capital_expenditure"]["values"]["2026Q3"] = {"value": None, "source": {"tier": "L2", "provider": "x"}}
        base["fields"]["total_shares"]["values"]["2026Q3"]["value"] = 999.0
        patch = {"meta": {"report_type": "quarterly", "notes": "from filings"},
                 "issues": ["capex 回原文"],
                 "fields": {"capital_expenditure": {"unit": "CNY_mn", "cumulative": True, "values": {"2026Q3": l1(12.5), "2025Q3": l1(10.0)}},
                            "total_shares": {"unit": "shares_mn", "cumulative": False, "values": {"2026Q3": l1(1.0)}}}}
        out = merge_bundles(base, patch)
        self.assertEqual(out["fields"]["capital_expenditure"]["values"]["2026Q3"]["source"]["tier"], "L1")  # null 被 L1 填上
        self.assertIn("2025Q3", out["fields"]["capital_expenditure"]["values"])
        self.assertEqual(out["fields"]["total_shares"]["values"]["2026Q3"]["value"], 999.0)  # 有值不覆盖
        self.assertIsNone(out["fields"]["total_revenue"]["values"]["2026Q3"]["value"])  # patch 没给的保持 null
        self.assertEqual(out["meta"]["notes"], "from filings")
        self.assertEqual(out["issues"], ["capex 回原文"])
        self.assertIsNone(base["fields"]["capital_expenditure"]["values"]["2026Q3"]["value"])  # base 未被改动（深拷贝）


# ---------------------------------------------------------------------------
# T1 新增：Python 3.10 兼容（paths.py 去 tomllib）与 market_series 契约
# ---------------------------------------------------------------------------
import os  # noqa: E402

sys.path.insert(0, str(SKILL))
import paths  # noqa: E402
from bundle_io import market_series  # noqa: E402

import tempfile  # noqa: E402

# 与 tomllib.load(platform.toml) 的输出逐字一致（ground truth 由 3.14 tomllib 核对）
PLATFORM_TOML_GROUND_TRUTH = {
    "platform": {
        "hermes": {"invest_tmp": "invest-skills/hermes"},
        "workbuddy": {"invest_tmp": "invest-skills/workbuddy"},
    }
}


def ms_entry(unit="CNY_ps", freq="daily", values=None, source=None, **extra):
    """一条合法的 market_series 条目（默认 close 日线，3 个点含 1 个 null）。

    `extra` 直接并进条目：`adjust`（close 的复权口径，契约 §4b）、`method` / `note`（pe_ttm，§4c）。
    """
    e = {"unit": unit, "freq": freq,
         "source": source if source is not None else {"tier": "L2", "provider": "x"},
         "values": values if values is not None else {"2026-01-02": 1500.0, "2026-01-03": None, "2026-01-05": 1510.5}}
    e.update(extra)
    return e


# `pe_ttm` 存在即须 `method` + `meta.disclosures`（契约 §4c）；测试基包用这套合法值
PE_DISCLOSURES = {"2025Q3": "2025-10-30", "2025FY": "2026-03-25", "2026Q3": "2026-11-18"}


def pe_entry(values=None, method="contract", note=None, freq="monthly"):
    """一条合法的 pe_ttm 条目（method=contract，无 note）。"""
    e = {"unit": "ratio", "freq": freq, "method": method,
         "source": {"tier": "L2", "provider": "x"},
         "values": values if values is not None else {"2026-01-31": 25.0}}
    if note is not None:
        e["note"] = note
    return e


def with_ms(**metrics):
    """good_bundle() + market_series{close: 合法日线索引}，可用关键字追加/覆盖 metric。"""
    b = good_bundle()
    b["market_series"] = {"close": ms_entry(adjust="none"), **metrics}
    return b


MS_REQ = {"market_series": [{"metric": "close", "min_points": 2, "freq": ["daily"]}]}
MS_REQ_MD = """# 需求单（测试用，含 market_series）
```json
{"required": [{"field": "total_revenue", "min_periods": 3}],
 "market_series": [{"metric": "close", "min_points": 2, "freq": ["daily"]}]}
```
"""


class PathsTest(unittest.TestCase):
    def test_no_tomllib_yaml_and_parse_matches_tomllib(self):
        """paths.py 不得 import tomllib（3.11+）/ yaml；纯 3.10 标准库解析 platform.toml 的结果须与 tomllib 一致。"""
        src = (SKILL / "paths.py").read_text(encoding="utf-8")
        self.assertNotIn("tomllib", src)
        self.assertNotIn("import yaml", src)
        text = (SKILL / "platform.toml").read_text(encoding="utf-8")
        self.assertEqual(paths._parse_toml(text), PLATFORM_TOML_GROUND_TRUTH)
        self.assertEqual(paths._platform_config("hermes"), PLATFORM_TOML_GROUND_TRUTH["platform"]["hermes"])
        self.assertEqual(paths._platform_config("workbuddy"), PLATFORM_TOML_GROUND_TRUTH["platform"]["workbuddy"])
        self.assertIn(paths.PLATFORM, ("hermes", "workbuddy"))
        expected = os.environ.get("INVEST_TMP") or PLATFORM_TOML_GROUND_TRUTH["platform"][paths.PLATFORM]["invest_tmp"]
        expected_path = Path(expected).expanduser()
        if not expected_path.is_absolute():
            expected_path = Path(tempfile.gettempdir()) / expected_path
        self.assertEqual(paths.INVEST_TMP, expected_path)
        # 注释里带 [x.y] 与 =、转义引号、点分节、行尾注释、单引号串
        tricky = '# [fake.section] a = b\nk = "a=\\"b\\"" # tail\n[s.x.y]\nn = 1 # int\ne = \'\'\n'
        self.assertEqual(paths._parse_toml(tricky), {"k": 'a="b"', "s": {"x": {"y": {"n": "1", "e": ""}}}})

    def test_fresh_interpreter_import_mirrors_acceptance_cmd(self):
        """镜像验收命令：仅把 skill 目录塞进 sys.path，在干净解释器里 import paths 并打印。"""
        code = f"import sys; sys.path.insert(0, {str(SKILL)!r}); import paths; print(paths.PLATFORM, paths.INVEST_TMP)"
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), f"{paths.PLATFORM} {paths.INVEST_TMP}")


class MarketSeriesIoTest(unittest.TestCase):
    def test_market_series_sorted_scaled_ratio_passthrough_and_missing(self):
        b = with_ms(close=ms_entry(values={"2026-01-05": 1510.5, "2026-01-02": 1500.0, "2026-01-03": None}),  # 乱序输入
                    market_cap=ms_entry("CNY_bn", values={"2026-01-02": 2.5}),
                    pe_ttm=pe_entry({"2026-01-02": 25.0}, freq="weekly"),
                    total_shares=ms_entry("shares_mn", "monthly", {"2026-01-31": 1256.2}))
        self.assertEqual(market_series(b, "close"), [("2026-01-02", 1500.0), ("2026-01-03", None), ("2026-01-05", 1510.5)])
        self.assertEqual(market_series(b, "market_cap"), [("2026-01-02", 2.5e9)])  # CNY_bn → 元
        self.assertEqual(market_series(b, "pe_ttm"), [("2026-01-02", 25.0)])  # ratio 原样
        self.assertEqual(market_series(b, "total_shares"), [("2026-01-31", 1256.2e6)])  # shares_mn → 股
        self.assertEqual(market_series(b, "nope"), [])
        self.assertEqual(market_series(good_bundle(), "close"), [])  # 旧包无 market_series

    def test_merge_market_series_only_fills_missing(self):
        base = with_ms(close=ms_entry(values={"2026-01-02": 1500.0, "2026-01-03": None}))
        del base["market_series"]["close"]["freq"]  # 元数据缺失
        patch = {"issues": ["补 close"],
                 "market_series": {"close": ms_entry(values={"2026-01-02": 9999.0, "2026-01-03": 1510.5, "2026-01-06": 1520.0}),
                                   "pe_ttm": pe_entry({"2026-01-02": 25.0}, freq="weekly")}}
        out = merge_bundles(base, patch)
        oc = out["market_series"]["close"]
        self.assertEqual(oc["freq"], "daily")  # 缺的元数据补上
        self.assertEqual(oc["values"], {"2026-01-02": 1500.0, "2026-01-03": 1510.5, "2026-01-06": 1520.0})  # 有值不覆盖、null 与新日期补上
        self.assertIn("pe_ttm", out["market_series"])  # 缺的 metric 整体补上
        self.assertEqual(out["issues"], ["补 close"])
        self.assertEqual(base["market_series"]["close"]["values"], {"2026-01-02": 1500.0, "2026-01-03": None})  # base 未被改动
        self.assertNotIn("pe_ttm", base["market_series"])
        self.assertNotIn("freq", base["market_series"]["close"])
        b2 = good_bundle(); b2["market_series"] = None  # null 视同缺失，不得崩溃
        self.assertEqual(merge_bundles(b2, patch)["market_series"]["close"]["values"]["2026-01-02"], 9999.0)
        self.assertEqual(merge_bundles(base, {"fields": {}})["market_series"]["close"]["values"]["2026-01-02"], 1500.0)  # patch 无 market_series 原样保留


class MarketSeriesValidateTest(unittest.TestCase):
    def errors(self, b, req=MS_REQ):
        return validate(b, FIELDS, req)[0]

    def test_valid_market_series_passes(self):
        self.assertEqual(validate(with_ms(), FIELDS, MS_REQ), ([], [], []))
        self.assertEqual(validate(with_ms(), FIELDS, REQ), ([], [], []))  # 旧需求单 + 新包
        b = good_bundle(); b["market_series"] = None
        self.assertEqual(validate(b, FIELDS, REQ), ([], [], []))  # null 视同无
        with tempfile.TemporaryDirectory() as d:
            bp, rp = Path(d) / "b.json", Path(d) / "req.md"
            bp.write_text(json.dumps(with_ms(), ensure_ascii=False), encoding="utf-8")
            cmd = [sys.executable, str(SKILL / "scripts" / "validate_bundle.py"), str(bp)]
            r = subprocess.run(cmd, capture_output=True, text=True)  # 不带需求单
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rp.write_text(MS_REQ_MD, encoding="utf-8")
            r = subprocess.run(cmd + ["--requirements", str(rp)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_bad_date_keys_and_future_dates_are_error(self):
        for bad in ("2026/01/02", "20260102", "2026-02-30", "2026-1-2"):
            errs = self.errors(with_ms(close=ms_entry(values={bad: 1.0, "2026-01-03": 1.0})))
            self.assertTrue(any("非法日期键" in e for e in errs), (bad, errs))
        errs = self.errors(with_ms(close=ms_entry(values={"2026-12-02": 1.0})))  # as_of = 2026-12-01
        self.assertTrue(any("晚于 meta.as_of" in e for e in errs), errs)
        errs = self.errors(with_ms(close=ms_entry(values={"2026-12-01": 1.0, "2026-12-02": None})))  # null 点的日期同样不得晚于 as_of
        self.assertTrue(any("晚于 meta.as_of" in e for e in errs), errs)
        self.assertEqual(self.errors(with_ms(close=ms_entry(values={"2026-11-30": 1.0, "2026-12-01": 1.0}))), [])  # 等于 as_of 允许
        b = with_ms(); b["meta"]["as_of"] = "2026-02-30"
        self.assertTrue(any("meta.as_of 须为" in e for e in self.errors(b, REQ)), self.errors(b, REQ))

    def test_bad_freq_unit_source_and_structure_are_error(self):
        errs = self.errors(with_ms(close=ms_entry(freq="hourly")))
        self.assertTrue(any("freq" in e and "hourly" in e for e in errs), errs)
        errs = self.errors(with_ms(close=ms_entry(freq=None)))
        self.assertTrue(any("freq 须为" in e for e in errs), errs)
        errs = self.errors(with_ms(close=ms_entry(unit="USD_ps")))  # 币种不匹配
        self.assertTrue(any("unit" in e and "CNY" in e for e in errs), errs)
        errs = self.errors(with_ms(close=ms_entry(source={"tier": "L2"})))  # 缺 provider
        self.assertTrue(any("provider" in e for e in errs), errs)
        errs = self.errors(with_ms(close=ms_entry(source={"tier": "L1", "file": "f.txt"})))  # L1 缺 line
        self.assertTrue(any("file + line" in e for e in errs), errs)
        errs = self.errors(with_ms(close=ms_entry(source={"tier": "L9", "provider": "x"})))
        self.assertTrue(any("source.tier" in e for e in errs), errs)
        b = with_ms(); del b["market_series"]["close"]["source"]
        self.assertTrue(any("source.tier" in e for e in self.errors(b)), self.errors(b))
        errs = self.errors(with_ms(close="not-an-object"))
        self.assertTrue(any("必须是对象" in e for e in errs), errs)
        b = with_ms(); b["market_series"] = []
        self.assertTrue(any("market_series 必须是" in e for e in self.errors(b)), self.errors(b))
        errs = self.errors(with_ms(close=ms_entry(values={"2026-01-02": "1500", "2026-01-03": 1, "2026-01-05": True})), REQ)  # 值类型
        self.assertTrue(any("须为数字或 null" in e and "1500" in e for e in errs), errs)
        self.assertTrue(any("须为数字或 null" in e and "True" in e for e in errs), errs)

    def test_requirement_missing_metric_unregistered_is_error(self):
        errs = self.errors(good_bundle())  # 需求单要 close，包里根本没有 market_series
        self.assertTrue(any("close" in e and "序列缺失" in e and "issues 未登记" in e for e in errs), errs)
        errs = self.errors(with_ms(pe_ttm=pe_entry({"2026-01-02": 25.0}, freq="weekly"), close=None))
        self.assertTrue(any("close" in e and "序列缺失" in e and "issues 未登记" in e for e in errs), errs)
        b = good_bundle(); b["issues"] = ["缺 close：行情源无数据"]  # 登记了 → 不报错，缺口照打
        errors, _, gaps = validate(b, FIELDS, MS_REQ)
        self.assertEqual(errors, [])
        self.assertIn(("close", None, "序列缺失"), gaps)

    def test_requirement_min_points_shortfall_unregistered_is_error(self):
        errs = self.errors(with_ms(close=ms_entry(values={"2026-01-02": 1.0, "2026-01-03": None, "2026-01-05": None})))  # 非 null 仅 1 个
        self.assertTrue(any("close" in e and "点数不足 1<2" in e and "issues 未登记" in e for e in errs), errs)
        b = with_ms(close=ms_entry(values={"2026-01-02": 1.0})); b["issues"] = ["缺 close：行情源只有 1 天"]
        errors, _, gaps = validate(b, FIELDS, MS_REQ)
        self.assertEqual(errors, [])
        self.assertIn(("close", None, "点数不足 1<2"), gaps)
        self.assertEqual(self.errors(with_ms(), {"market_series": [{"metric": "close"}]}), [])  # min_points 默认 1、freq 不限

    def test_requirement_freq_mismatch_and_stale_issue(self):
        errs = self.errors(with_ms(close=ms_entry(freq="weekly")))  # 需求只允许 daily
        self.assertTrue(any("freq" in e and "weekly" in e and "允许范围" in e and "issues 未登记" in e for e in errs), errs)
        self.assertEqual(self.errors(with_ms(close=ms_entry(freq="weekly")), {"market_series": [{"metric": "close", "freq": ["daily", "weekly"]}]}), [])
        errs = self.errors(with_ms(), {"market_series": [{"metric": "close", "freq": "hourly"}]})  # 需求单自身写错
        self.assertTrue(any("非法 freq" in e for e in errs), errs)
        b = with_ms(); b["issues"] = ["缺 close：旧条目"]  # 实际齐全 → WARN
        errors, warns, _ = validate(b, FIELDS, MS_REQ)
        self.assertEqual(errors, [])
        self.assertTrue(any("close" in w and "过期" in w for w in warns), warns)

    def test_pe_ttm_null_explanation_is_not_a_stale_issue(self):
        """契约 §4c 强制「有 null 就在 issues 点名」，与「需求满足」可以同时成立，不算过期条目。"""
        req = {"market_series": [{"metric": "close", "min_points": 2}, {"metric": "pe_ttm", "min_points": 2}]}
        b = with_ms(pe_ttm=pe_entry({"2026-01-02": 25.0, "2026-01-05": None}))  # 2 点、1 个 null
        b["meta"]["disclosures"] = {"2025Q4": "2026-01-01"}
        b["issues"] = ["缺 pe_ttm：2 个交易日因上年同期累计基期不可得留 null"]
        errors, warns, _ = validate(b, FIELDS, req)
        self.assertEqual(errors, [])
        self.assertFalse(any("pe_ttm" in w and "过期" in w for w in warns), warns)

        # null 都被补齐后，同一条说明才成为过期条目
        b2 = with_ms(pe_ttm=pe_entry({"2026-01-02": 25.0, "2026-01-05": 26.0}))
        b2["meta"]["disclosures"] = {"2025Q4": "2026-01-01"}
        b2["issues"] = ["缺 pe_ttm：2 个交易日因上年同期累计基期不可得留 null"]
        errors2, warns2, _ = validate(b2, FIELDS, req)
        self.assertEqual(errors2, [])
        self.assertTrue(any("pe_ttm" in w and "过期" in w for w in warns2), warns2)

        # 非 pe_ttm 的序列不享受该豁免：close 仍按旧口径判过期
        b3 = with_ms(); b3["issues"] = ["缺 close：旧条目"]
        _, warns3, _ = validate(b3, FIELDS, MS_REQ)
        self.assertTrue(any("close" in w and "过期" in w for w in warns3), warns3)


def hk_bundle(**ms_over):
    """港股中资公司形状：报表 CNY / 行情 HKD（meta.quote_currency + metric.currency）。"""
    b = good_bundle()
    b["meta"].update({"company": "腾讯控股", "code": "hk00700", "market": "hk", "quote_currency": "HKD"})
    b["fields"]["close"] = {"unit": "HKD", "cumulative": False, "values": {"2026Q3": l2(380.0)}}
    b["market_series"] = {"close": dict(ms_entry("HKD_ps", values={"2026-01-02": 380.0, "2026-01-05": 382.5},
                                                adjust="none"), currency="HKD")}
    for k, v in ms_over.items():
        b["market_series"][k] = v
    return b


class QuoteCurrencyTest(unittest.TestCase):
    """行情独立币种（契约 §2 / §4 / §4b / §4c）。"""

    def errors(self, b, req=MS_REQ):
        return validate(b, FIELDS, req)[0]

    def test_hk_listing_quote_currency_passes(self):
        self.assertEqual(validate(hk_bundle(), FIELDS, MS_REQ), ([], [], []))
        b = hk_bundle(); del b["market_series"]["close"]["currency"]  # 缺省链到 meta.quote_currency
        self.assertEqual(validate(b, FIELDS, MS_REQ), ([], [], []))
        b = hk_bundle(); del b["market_series"]["close"]["currency"]; del b["meta"]["quote_currency"]
        errs = self.errors(b)  # 两条缺省都去掉 → 链到 meta.currency(CNY)，而 unit 是 HKD_ps
        self.assertTrue(any("market_series.close" in e and "CNY" in e for e in errs), errs)

    def test_hk_listing_cli_exit_zero(self):
        with tempfile.TemporaryDirectory() as d:
            bp = Path(d) / "b.json"
            bp.write_text(json.dumps(hk_bundle(), ensure_ascii=False), encoding="utf-8")
            cmd = [sys.executable, str(SKILL / "scripts" / "validate_bundle.py"), str(bp)]
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_market_field_unit_may_use_quote_currency(self):
        b = good_bundle(); b["meta"]["quote_currency"] = "HKD"
        for unit in ("HKD", "HKD_ps", "CNY", "CNY_ps"):  # 行情标量：两种币种都收
            b["fields"]["close"] = {"unit": unit, "cumulative": False, "values": {"2026Q3": l2(1.0)}}
            self.assertEqual(self.errors(b, REQ), [], unit)
        b["fields"]["close"]["unit"] = "USD_ps"
        errs = self.errors(b, REQ)
        self.assertTrue(any("fields.close" in e and "'CNY' / 'HKD'" in e for e in errs), errs)
        # 非 market 字段不接受 quote_currency 前缀
        b = good_bundle(); b["meta"]["quote_currency"] = "HKD"
        b["fields"]["total_revenue"]["unit"] = "HKD_mn"
        self.assertTrue(any("fields.total_revenue" in e and "unit" in e for e in self.errors(b)), self.errors(b))

    def test_metric_declared_currency_mismatch_is_error(self):
        b = hk_bundle(close=ms_entry("CNY_ps", values={"2026-01-02": 1.0, "2026-01-05": 1.0}))
        b["market_series"]["close"]["currency"] = "HKD"
        errs = self.errors(b)
        self.assertTrue(any("声明了 currency 'HKD'" in e and "前缀与之不符" in e for e in errs), errs)

    def test_currency_codes_must_be_three_upper_letters(self):
        for bad in ("HK", "hkd", "HKDD", 840, ""):
            b = good_bundle(); b["meta"]["quote_currency"] = bad
            errs = self.errors(b, REQ)
            self.assertTrue(any("meta.quote_currency" in e for e in errs), (bad, errs))
        b = hk_bundle(); b["market_series"]["close"]["currency"] = "hk"
        self.assertTrue(any("currency 须为 ISO" in e for e in self.errors(b)), self.errors(b))
        b = good_bundle(); b["meta"]["currency"] = "CN"
        self.assertTrue(any("meta.currency 须为" in e for e in self.errors(b, REQ)), self.errors(b, REQ))

    def test_legacy_bundle_without_quote_currency_unchanged(self):
        self.assertEqual(validate(with_ms(), FIELDS, MS_REQ), ([], [], []))
        b = with_ms()
        b["fields"]["close"] = {"unit": "HKD", "cumulative": False, "values": {"2026Q3": l2(1.0)}}
        errs = self.errors(b)
        self.assertTrue(any("fields.close" in e and "'CNY'" in e and "/ " not in e for e in errs), errs)

    def test_pe_ttm_note_required_when_quote_currency_differs(self):
        b = hk_bundle(pe_ttm=pe_entry({"2026-01-31": 25.0}))
        b["meta"]["disclosures"] = dict(PE_DISCLOSURES)
        errs = self.errors(b, REQ)  # 校验器选 ERROR 级（缺 note = 折算口径不可审计）
        self.assertTrue(any("market_series.pe_ttm" in e and "note" in e for e in errs), errs)
        b["market_series"]["pe_ttm"]["note"] = "按 as_of 2026-12-01 HKD/CNY 中间价 0.9123 折算"
        self.assertEqual(self.errors(b, REQ), [])
        # 行情币种 = 报表币种（无折算）时不要求 note
        b2 = with_ms(pe_ttm=pe_entry({"2026-01-31": 25.0}))
        b2["meta"]["disclosures"] = dict(PE_DISCLOSURES)
        self.assertEqual(self.errors(b2, REQ), [])


class MarketSeriesCurrencyIoTest(unittest.TestCase):
    def test_currency_chain_and_scaling(self):
        b = hk_bundle(market_cap=ms_entry("HKD_bn", "monthly", {"2026-01-31": 3.2}))
        self.assertEqual(market_series(b, "close").currency, "HKD")  # metric.currency
        ms = market_series(b, "market_cap")  # 只有 meta.quote_currency
        self.assertEqual(ms.currency, "HKD")
        self.assertEqual(ms, [("2026-01-31", 3.2e9)])  # 按 HKD 前缀换算，不按 meta.currency
        b2 = hk_bundle(market_cap=dict(ms_entry("CNY_bn", "monthly", {"2026-01-31": 3.2}), currency="CNY"))
        self.assertEqual(market_series(b2, "market_cap").currency, "CNY")  # metric 级覆盖 quote_currency
        self.assertEqual(market_series(b2, "market_cap"), [("2026-01-31", 3.2e9)])
        self.assertEqual(market_series(with_ms(), "close").currency, "CNY")  # 老包：meta.currency
        self.assertIsNone(market_series(good_bundle(), "close").currency)  # metric 不存在
        self.assertIsInstance(market_series(good_bundle(), "close"), list)  # 仍是 list，既有用法不变

    def test_merge_keeps_currency(self):
        base = hk_bundle(); del base["market_series"]["close"]["currency"]
        out = merge_bundles(base, {"market_series": {"close": {"currency": "HKD"}}})
        self.assertEqual(out["market_series"]["close"]["currency"], "HKD")  # 缺的补上
        self.assertEqual(out["market_series"]["close"]["unit"], "HKD_ps")  # 已有的不覆盖
        out2 = merge_bundles(hk_bundle(), {"market_series": {"close": {"currency": "USD"}}})
        self.assertEqual(out2["market_series"]["close"]["currency"], "HKD")


# ---------------------------------------------------------------------------
# C2b：结构化登记匹配 + any_of 二选一字段组（契约 §5 / §6）
# ---------------------------------------------------------------------------
from validate_bundle import _registered  # noqa: E402

ANY_OF_REQ = {"required": [{"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 3}]}
ANY_OF_REQ_MD = """# 需求单（测试用，含 any_of）
```json
{"required": [{"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 3}]}
```
"""

FULL_BS = {"2025Q2": l2(1.0), "2025Q3": l2(2.0), "2026Q3": l2(3.0)}  # 3 期、含 data_through 与同比基期


def with_bs(field, values=None):
    """good_bundle() + 一个资产负债表字段（时点口径，默认三期齐全）。"""
    b = good_bundle()
    b["fields"][field] = {"unit": "CNY_mn", "cumulative": False,
                          "values": dict(FULL_BS if values is None else values)}
    return b


class RegisteredStructuredTest(unittest.TestCase):
    """`_registered`：只认 `字段@期间` 紧邻 / 句首 `缺 字段@` + 同句 `@期间`。"""

    def test_adjacent_and_parallel_forms_register(self):
        issues = ["缺 cash_from_sales@2026Q3 / @2025Q3（原文两期均未单列）"]  # 并列期写法
        self.assertTrue(_registered(issues, "cash_from_sales", "2026Q3"))
        self.assertTrue(_registered(issues, "cash_from_sales", "2025Q3"))
        self.assertFalse(_registered(issues, "cash_from_sales", "2024Q3"))
        self.assertTrue(_registered(["缺 cash_from_sales@ 2026Q3：原文未列"], "cash_from_sales", "2026Q3"))  # @ 后一个空格
        self.assertTrue(_registered(["缺 cash_from_sales：原文无此科目"], "cash_from_sales", None))

    def test_prose_mention_is_not_registration(self):
        # C2 实证原文：issue 说的是 contract_liab，正文顺带提到 deferred_revenue 与 2025Q3
        issues = ["缺 contract_liab@2025Q3（腾讯将客户预收列「遞延收入」；已另填 deferred_revenue，本字段不填）"]
        self.assertFalse(_registered(issues, "deferred_revenue", "2025Q3"))
        self.assertTrue(_registered(issues, "contract_liab", "2025Q3"))
        self.assertFalse(_registered(["缺 weighted_avg_shares@2025Q3"], "avg_shares", "2025Q3"))  # 标识符边界
        self.assertFalse(_registered(["缺 deferred_revenue@2025Q30"], "deferred_revenue", "2025Q3"))  # 数字边界

    def test_prose_mention_does_not_mask_gap(self):
        b = with_bs("deferred_revenue", {"2025Q2": l2(1.0), "2025Q3": {"value": None},
                                         "2026H1": l2(2.0), "2026Q3": l2(3.0)})
        b["issues"] = ["缺 contract_liab@2025Q3（腾讯将客户预收列「遞延收入」；已另填 deferred_revenue，本字段不填）"]
        errs = validate(b, FIELDS, ANY_OF_REQ)[0]
        self.assertTrue(any("deferred_revenue@FY2025Q3" in e and "issues 未登记" in e for e in errs), errs)
        b["issues"].append("缺 deferred_revenue@2025Q3（本机无 2025 年三季报）")
        errors, _, gaps = validate(b, FIELDS, ANY_OF_REQ)
        self.assertEqual(errors, [])
        self.assertIn(("deferred_revenue", "FY2025Q3", "同比基期无值"), gaps)


class AnyOfTest(unittest.TestCase):
    """`any_of` 二选一字段组：任一成员备齐即整组通过，全不备齐才报一条组缺口。"""

    def test_either_member_satisfies(self):
        # deferred_revenue 未声明 basis → 按契约 §4 会有一条 WARN（不是本测试关心的事），故只断言无 ERROR
        errors, _, gaps = validate(with_bs("deferred_revenue"), FIELDS, ANY_OF_REQ)
        self.assertEqual((errors, gaps), ([], []))
        errors, _, gaps = validate(with_bs("contract_liab"), FIELDS, ANY_OF_REQ)
        self.assertEqual((errors, gaps), ([], []))
        b = with_bs("contract_liab", {"2026Q3": l2(1.0)})  # 一个没备齐，另一个备齐 → 整组通过
        b["fields"]["deferred_revenue"] = {"unit": "CNY_mn", "cumulative": False, "values": dict(FULL_BS)}
        self.assertEqual(validate(b, FIELDS, ANY_OF_REQ)[0], [])

    def test_min_periods_met_but_base_missing_reports_member_gap(self):
        b = with_bs("deferred_revenue", {"2025Q2": l2(1.0), "2025Q3": {"value": None},
                                         "2026H1": l2(2.0), "2026Q3": l2(3.0)})
        errors, _, gaps = validate(b, FIELDS, ANY_OF_REQ)
        self.assertEqual(gaps, [("deferred_revenue", "FY2025Q3", "同比基期无值")])
        self.assertTrue(any("deferred_revenue@FY2025Q3" in e for e in errors), errors)

    def test_both_short_reports_one_group_gap(self):
        b = with_bs("contract_liab", {"2026Q3": l2(1.0)})
        b["fields"]["deferred_revenue"] = {"unit": "CNY_mn", "cumulative": False, "values": {"2026Q3": l2(1.0)}}
        errors, _, gaps = validate(b, FIELDS, ANY_OF_REQ)
        self.assertEqual(len(gaps), 1, gaps)
        label, period, kind = gaps[0]
        self.assertEqual(label, "any_of(contract_liab|deferred_revenue)")
        self.assertIsNone(period)
        self.assertIn("min_periods=3", kind)
        self.assertIn("contract_liab 1 期", kind)
        self.assertIn("deferred_revenue 1 期", kind)
        self.assertTrue(any("any_of(contract_liab|deferred_revenue)" in e and "issues 未登记" in e for e in errors), errors)

    def test_group_gap_registered_passes_cli(self):
        b = with_bs("contract_liab", {"2026Q3": l2(1.0)})
        b["fields"]["deferred_revenue"] = {"unit": "CNY_mn", "cumulative": False, "values": {"2026Q3": l2(1.0)}}
        for issue in ("缺 any_of(contract_liab|deferred_revenue)@2026Q3：两个名目原文都未单列",
                      "缺 deferred_revenue@2026Q3：原文两种名目都没有"):  # 任一成员登记也算
            b["issues"] = [issue]
            errors, _, gaps = validate(b, FIELDS, ANY_OF_REQ)
            self.assertEqual(errors, [], issue)
            self.assertEqual(len(gaps), 1, gaps)
        with tempfile.TemporaryDirectory() as d:
            bp, rp = Path(d) / "b.json", Path(d) / "req.md"
            rp.write_text(ANY_OF_REQ_MD, encoding="utf-8")
            cmd = [sys.executable, str(SKILL / "scripts" / "validate_bundle.py"), str(bp), "--requirements", str(rp)]
            bp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")  # 已登记 → exit 0
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            del b["issues"]
            bp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")  # 未登记 → exit 1
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("any_of(contract_liab|deferred_revenue)", r.stdout)

    def test_group_markets_skips_other_market(self):
        b = good_bundle()  # market=cn，两个字段都没有
        req = {"required": [{"any_of": ["contract_liab", "deferred_revenue"], "min_periods": 3,
                             "markets": ["hk"]}]}
        self.assertEqual(validate(b, FIELDS, req), ([], [], []))
        req["required"][0]["markets"] = ["cn"]
        self.assertTrue(any("any_of(contract_liab|deferred_revenue)" in e for e in validate(b, FIELDS, req)[0]))

    def test_any_of_members_must_be_in_standard_table(self):
        errs = validate(good_bundle(), FIELDS, {"required": [{"any_of": ["contract_liab", "no_such_field"]}]})[0]
        self.assertTrue(any("no_such_field" in e and "不在标准表内" in e for e in errs), errs)


# ---------------------------------------------------------------------------
# C6：校验器语义层——混列勾稽 / 财年键 / basis / 0-null / 边界正则
# ---------------------------------------------------------------------------
from validate_bundle import _mentions  # noqa: E402

SQ_REQ = {"required": [{"field": "total_revenue", "min_periods": 3}]}


def sq_bundle(sq=None, cum=None, through="2026Q3"):
    """总营收若干累计期（默认含 is 2026Q1/H1/Q3）+ 可选 single_quarter 并列块。"""
    b = good_bundle()
    b["meta"]["data_through"] = through
    cum = cum if cum is not None else {"2025Q3": 120.0, "2026Q1": 100.0, "2026H1": 210.0, "2026Q3": 330.0}
    b["fields"]["total_revenue"]["values"] = {p: l2(v) for p, v in cum.items()}
    if sq is not None:
        b["fields"]["total_revenue"]["single_quarter"] = {p: l2(v) for p, v in sq.items()}
    return b


class SingleQuarterTest(unittest.TestCase):
    """契约 §4：`single_quarter` 与累计块逐期勾稽（容差 1% / 0.5 单位取大）。"""

    def errors(self, b, req=SQ_REQ):
        return validate(b, FIELDS, req)[0]

    def test_reconciling_single_quarter_passes(self):
        # 2026Q3: 330 − 210 = 120 ✓；2026Q1 的上年 FY 不在包里 → 无从勾稽，不报
        self.assertEqual(self.errors(sq_bundle({"2026Q1": 100.0, "2026Q3": 120.0})), [])
        # 相对 1% 容差内（120 ± 1.2）也算通过
        self.assertEqual(self.errors(sq_bundle({"2026Q3": 121.1})), [])

    def test_mismatched_single_quarter_is_error_and_prints_three_numbers(self):
        errs = self.errors(sq_bundle({"2026Q3": 200.0}))
        self.assertEqual(len(errs), 1, errs)
        msg = errs[0]
        self.assertIn("单季与累计差不符", msg)
        for num in ("200", "330", "210"):  # single_quarter / 本期累计 / 上期累计
            self.assertIn(num, msg)
        self.assertIn("2026H1", msg)  # 基准期键也打出来

    def test_no_previous_cumulative_is_not_error(self):
        # 单份 10-Q 常态：只有本期累计，倒算所需的上期累计不在包里
        b = good_bundle()
        b["fields"]["total_revenue"]["values"] = {"2026Q3": l2(330.0)}
        b["fields"]["total_revenue"]["single_quarter"] = {"2026Q3": l2(120.0)}
        self.assertEqual(validate(b, FIELDS, None)[0], [])

    def test_legacy_bundle_without_single_quarter_unchanged(self):
        errors, warns, gaps = validate(sq_bundle(None), FIELDS, SQ_REQ)
        self.assertEqual((errors, warns, gaps), ([], [], []))

    def test_single_quarter_only_on_cumulative_statements(self):
        b = good_bundle()
        b["fields"]["goodwill"]["single_quarter"] = {"2026Q3": l2(1.0)}
        errs = self.errors(b)
        self.assertTrue(any("只有 income/cashflow" in e for e in errs), errs)

    def test_single_quarter_after_data_through_and_bad_key(self):
        b = sq_bundle({"2026Q3": 120.0})
        b["fields"]["total_revenue"]["single_quarter"]["2027Q1"] = l2(1.0)
        self.assertTrue(any("晚于 data_through" in e for e in self.errors(b)), self.errors(b))
        b = sq_bundle({"2026Q3": 120.0})
        b["fields"]["total_revenue"]["single_quarter"]["2026-09"] = l2(1.0)
        self.assertTrue(any("非法期间键" in e for e in self.errors(b)), self.errors(b))

    def test_p3_shape_two_blocks_disagree_is_error(self):
        """苹果 P3 的同类形状：成本字段的累计块是 9M，`single_quarter` 又抄了 9M 那一列。

        两块同时存在却对不上 → ERROR（这是本规则能抓到的形态）。
        """
        b = good_bundle()
        b["fields"]["operating_cost"] = {
            "unit": "USD_mn", "cumulative": True,
            "values": {"2026Q1": l2(1309.28), "2026Q2": l2(1855.75)},
            "single_quarter": {"2026Q2": l2(1855.75)},  # 应为 1855.75 − 1309.28 = 546.47
        }
        b["meta"]["currency"] = "USD"
        for name in ("total_revenue", "capital_expenditure", "goodwill"):
            b["fields"][name]["unit"] = "USD_mn"
        errs = self.errors(b, None)
        self.assertTrue(any("单季与累计差不符" in e and "546.47" in e for e in errs), errs)

    def test_cross_field_column_mix_is_not_caught_documented_limitation(self):
        """已知能力边界（契约 §4 已如实写明）：跨字段混列抓不住。

        营收只填 9M 累计、成本只填 3M 单季（各自字段内部都自洽）→ 仍然 0 ERROR。
        这里把它固化成回归断言：哪天有人补上跨字段恒等检查，这条会红，提醒同步改契约与 C6-REPORT。
        """
        b = good_bundle()
        b["meta"]["currency"] = "USD"
        b["fields"]["total_revenue"] = {"unit": "USD_mn", "cumulative": True,
                                        "values": {"2025Q3": l2(3000.0), "2026Q3": l2(3643.57)}}
        b["fields"]["operating_cost"] = {"unit": "USD_mn", "cumulative": True,
                                         "values": {"2026Q3": l2(1855.75)},
                                         "single_quarter": {"2026Q3": l2(546.47)}}
        b["fields"]["capital_expenditure"]["unit"] = "USD_mn"
        b["fields"]["goodwill"]["unit"] = "USD_mn"
        b["fields"]["total_shares"]["unit"] = "shares_mn"
        self.assertEqual(validate(b, FIELDS, None)[0], [])


def fiscal_bundle(through="2026Q2", label="FY2026 Q3", end="2026-06-27"):
    """data_through 2026Q2 的小包 + 可选财年三件套（字段只到 2026Q2，避免「晚于 data_through」干扰）。"""
    b = good_bundle()
    b["meta"]["data_through"] = through
    if label is not None:
        b["meta"]["fiscal_label"] = label
    if end is not None:
        b["meta"]["period_end"] = end
    b["fields"] = {
        "total_revenue": {"unit": "CNY_mn", "cumulative": True,
                          "values": {"2025Q2": l2(100.0), "2026Q2": l2(120.0)}},
        "capital_expenditure": {"unit": "CNY_mn", "cumulative": True, "values": {"2026Q2": l1(12.5)}},
    }
    return b


class FiscalLabelTest(unittest.TestCase):
    """契约 §2/§3：`fiscal_label` + `period_end` 必须落在 `data_through` 的日历期间内（±5 天）。"""

    def test_misplaced_fiscal_label_is_error_with_three_lines(self):
        b = fiscal_bundle(through="2026Q3")  # 苹果 FY2026Q3 截至 06-27，却落 2026Q3 键
        errs = validate(b, FIELDS, None)[0]
        self.assertEqual(len(errs), 1, errs)
        msg = errs[0]
        self.assertIn("财年标签与期间键不符", msg)
        for part in ("fiscal_label = 'FY2026 Q3'", "period_key   = '2026Q3'", "period_end   = 2026-06-27"):
            self.assertIn(part, msg)

    def test_correct_period_key_passes(self):
        # 苹果 FY2026 Q3 截至 2026-06-27 → 落 2026Q2（06-30 ±5 天）
        self.assertEqual(validate(fiscal_bundle(), FIELDS, None)[0], [])
        # 财年末（FY）：只断言年份——苹果 2025-09-27 → 2025FY、阿里 2026-03-31 → 2026FY 都合规
        for through, label, end in (("2025FY", "FY2025", "2025-09-27"), ("2026FY", "FY2026", "2026-03-31")):
            b = fiscal_bundle(through, label, end)
            b["fields"] = {"total_revenue": {"unit": "CNY_mn", "cumulative": True,
                                             "values": {f"{int(through[:4]) - 1}FY": l2(100.0), through: l2(120.0)}}}
            self.assertEqual(validate(b, FIELDS, None)[0], [], (through, end))
        # 边界：±5 天以内通过，第 6 天报错
        self.assertEqual(validate(fiscal_bundle("2026Q2", "FY2026 Q3", "2026-07-05"), FIELDS, None)[0], [])
        self.assertTrue(validate(fiscal_bundle("2026Q2", "FY2026 Q3", "2026-07-06"), FIELDS, None)[0])

    def test_fy_key_year_must_match_period_end(self):
        b = fiscal_bundle("2025FY", "FY2025", "2026-09-27")
        b["fields"] = {"total_revenue": {"unit": "CNY_mn", "cumulative": True,
                                         "values": {"2024FY": l2(100.0), "2025FY": l2(120.0)}}}
        errs = validate(b, FIELDS, None)[0]
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("年份须等于财年结束日所在年份 2025", errs[0])

    def test_label_without_period_end_or_bad_date_is_error(self):
        errs = validate(fiscal_bundle(end=None), FIELDS, None)[0]
        self.assertTrue(any("缺 period_end" in e for e in errs), errs)
        errs = validate(fiscal_bundle(end="2026/06/27"), FIELDS, None)[0]
        self.assertTrue(any("period_end 须为 YYYY-MM-DD" in e for e in errs), errs)

    def test_no_fiscal_label_is_compatible_but_prints_info(self):
        b = fiscal_bundle(label=None, end=None)
        self.assertEqual(validate(b, FIELDS, None), ([], [], []))
        with tempfile.TemporaryDirectory() as d:
            bp = Path(d) / "b.json"
            bp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
            cmd = [sys.executable, str(SKILL / "scripts" / "validate_bundle.py"), str(bp)]
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("未声明 fiscal_label；期间键正确性由生产者负责", r.stdout)
            self.assertIn("[INFO]", r.stdout)
            bp.write_text(json.dumps(fiscal_bundle(), ensure_ascii=False), encoding="utf-8")
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("未声明 fiscal_label", r.stdout)


def fy_bundle(market: str = "us", fye: str | None = "09-27", cal: str | None = "52_53_week",
              through: str = "FY2026Q3", label: str | None = "FY2026 Q3",
              end: str | None = "2026-06-27", values=None):
    """财年键包（苹果形状）：`meta.fiscal_year_end` + 每期 period_end。"""
    b = {
        "schema_version": "1.0",
        "meta": {"company": "Apple", "code": "usAAPL", "market": market, "currency": "USD",
                 "data_through": through, "report_type": "quarterly", "as_of": "2026-09-25"},
        "fields": {
            "total_revenue": {"unit": "USD_mn", "cumulative": True, "values": values or {
                "FY2025": {**l2(400.0), "period_end": "2025-09-27"},
                "FY2026Q1": {**l2(120.0), "period_end": "2025-12-27"},
                "FY2026Q3": {**l2(360.0), "period_end": "2026-06-27"},
            }},
        },
        "issues": [],
    }
    if fye is not None:
        b["meta"]["fiscal_year_end"] = fye
    if cal is not None:
        b["meta"]["fiscal_calendar"] = cal
    if label is not None:
        b["meta"]["fiscal_label"] = label
    if end is not None:
        b["meta"]["period_end"] = end
    return b


class FiscalYearEndTest(unittest.TestCase):
    """契约 §3（C14）：`meta.fiscal_year_end` 核对 + 财年键强制 `period_end` + 禁止混用两种写法。"""

    def errors(self, b, req=None):
        return validate(b, FIELDS, req)[0]

    def test_us_market_requires_fiscal_year_end(self):
        b = fy_bundle(fye=None, cal=None, label=None, end=None)
        errs = self.errors(b)
        self.assertTrue(any("market='us' 但缺 fiscal_year_end" in e for e in errs), errs)

    def test_cn_market_fiscal_year_end_is_optional(self):
        b = to_fy(good_bundle())
        b["meta"]["market"] = "cn"
        self.assertEqual(self.errors(b), [])  # cn/hk 不声明也不报

    def test_calendar_quarter_end_must_match(self):
        b = fy_bundle(market="cn", fye="12-31", cal="calendar", through="FY2026Q1",
                      label=None, end=None, values={
                          "FY2026Q1": {**l2(120.0), "period_end": "2026-03-31"}})
        self.assertEqual(self.errors(b), [])
        b["fields"]["total_revenue"]["values"]["FY2026Q1"]["period_end"] = "2026-04-15"
        errs = self.errors(b)
        self.assertTrue(any("FY2026Q1 期末应为 2026-03-31 ±5 天" in e for e in errs), errs)

    def test_52_53_week_allows_seven_day_drift(self):
        # 苹果：财年结束 09-27，Q1 期末 12-27、Q3 期末 06-27、FY2025 期末 09-30（漂 3 天）都合规
        self.assertEqual(self.errors(fy_bundle()), [])
        b = fy_bundle()
        b["fields"]["total_revenue"]["values"]["FY2026Q1"]["period_end"] = "2026-01-15"
        errs = self.errors(b)
        self.assertTrue(any("FY2026Q1 期末应为 2025-12-27 ±7 天" in e for e in errs), errs)

    def test_bad_fiscal_year_end_and_calendar_enum(self):
        errs = self.errors(fy_bundle(fye="2026-09-27"))
        self.assertTrue(any("fiscal_year_end 须为 MM-DD" in e for e in errs), errs)
        errs = self.errors(fy_bundle(fye="13-40"))
        self.assertTrue(any("不是合法月日" in e for e in errs), errs)
        errs = self.errors(fy_bundle(cal="lunar"))
        self.assertTrue(any("fiscal_calendar" in e and "不在枚举" in e for e in errs), errs)

    def test_fiscal_label_must_point_to_data_through(self):
        b = fy_bundle(label="FY2026 Q2")
        errs = self.errors(b)
        self.assertTrue(any("fiscal_label 与期间键不符" in e for e in errs), errs)
        # 声明了 fiscal_year_end 后，label 写坏（非 FY 形式）也报
        errs = self.errors(fy_bundle(label="2026 三季"))
        self.assertTrue(any("须为 'FY2026' / 'FY2026 Q3' 形式" in e for e in errs), errs)

    def test_fy_style_requires_period_end_on_every_cell(self):
        b = to_fy(good_bundle())
        del b["fields"]["total_revenue"]["values"]["FY2025Q3"]["period_end"]
        errs = self.errors(b)
        self.assertTrue(any("期间条目必须带 period_end" in e for e in errs), errs)

    def test_legacy_style_without_period_end_is_compatible(self):
        # 老包（全旧键、无 period_end）不因缺期末变红——迁移由 migrate_keys.py 负责
        self.assertEqual(self.errors(good_bundle()), [])

    def test_mixed_key_styles_is_error(self):
        b = to_fy(good_bundle())
        b["fields"]["total_revenue"]["values"]["2025Q3"] = l2(120.0)  # 混进一个旧键
        errs = self.errors(b)
        self.assertTrue(any("混用财年键与旧键" in e for e in errs), errs)
        msg = next(e for e in errs if "混用财年键与旧键" in e)
        self.assertIn("2025Q3", msg)
        self.assertIn("FY", msg)

    def test_bad_period_end_format_is_error(self):
        b = to_fy(good_bundle())
        b["fields"]["total_revenue"]["values"]["FY2026Q3"]["period_end"] = "2026/09/30"
        errs = self.errors(b)
        self.assertTrue(any("period_end 须为 YYYY-MM-DD" in e for e in errs), errs)


def dr_bundle(basis=None, period_basis=None):
    """good_bundle() + deferred_revenue（字段级 basis / 逐期 basis 可分别注入）。"""
    b = good_bundle()
    f = {"unit": "CNY_mn", "cumulative": False,
         "values": {"2025Q3": l2(1.0), "2026Q3": l2(2.0)}}
    if basis is not None:
        f["basis"] = basis
    for period, pb in (period_basis or {}).items():
        f["values"][period]["basis"] = pb
    b["fields"]["deferred_revenue"] = f
    return b


class BasisTest(unittest.TestCase):
    """契约 §4：一个字段只能装一个口径；未声明 → WARN（不是 ERROR）。"""

    def test_mixed_basis_is_error(self):
        errors, warns, _ = validate(dr_bundle("current", {"2026Q3": "total"}), FIELDS, REQ)
        self.assertTrue(any("混用 basis" in e for e in errors), errors)
        self.assertFalse([w for w in warns if "未声明 basis" in w], warns)

    def test_single_basis_across_all_periods_passes(self):
        for basis in ("current", "total"):
            errors, warns, _ = validate(dr_bundle(basis), FIELDS, REQ)
            self.assertEqual((errors, warns), ([], []), basis)

    def test_undeclared_basis_warns_exactly_once(self):
        errors, warns, _ = validate(dr_bundle(), FIELDS, REQ)
        self.assertEqual(errors, [])
        basis_warns = [w for w in warns if "未声明 basis" in w]
        self.assertEqual(len(basis_warns), 1, warns)
        self.assertIn("fields.deferred_revenue", basis_warns[0])

    def test_basis_outside_enum_is_error(self):
        self.assertTrue(any("不在枚举" in e for e in validate(dr_bundle("flow"), FIELDS, REQ)[0]))
        errs = validate(dr_bundle(None, {"2026Q3": "all"}), FIELDS, REQ)[0]
        self.assertTrue(any("不在枚举" in e for e in errs), errs)


class ZeroVsNullTest(unittest.TestCase):
    """契约 §4：`0.0` 必须可溯源（source 或 asserted_zero），`null` 仍是缺口。"""

    def gw(self, cell):
        b = good_bundle()
        b["fields"]["goodwill"]["values"]["2026Q3"] = cell
        return b

    def test_zero_without_source_is_error(self):
        errs = validate(self.gw({"value": 0.0}), FIELDS, REQ)[0]
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("0 必须可溯源", errs[0])
        self.assertIn("fields.goodwill.2026Q3", errs[0])

    def test_zero_with_source_passes(self):
        self.assertEqual(validate(self.gw({"value": 0.0, "source": {"tier": "L2", "provider": "x"}}), FIELDS, REQ),
                         ([], [], []))

    def test_zero_with_asserted_zero_passes(self):
        self.assertEqual(validate(self.gw({"value": 0.0, "asserted_zero": True}), FIELDS, REQ), ([], [], []))

    def test_asserted_zero_only_allowed_on_zero(self):
        errs = validate(self.gw({"value": 5.0, "asserted_zero": True, "source": {"tier": "L2", "provider": "x"}}),
                        FIELDS, REQ)[0]
        self.assertTrue(any("asserted_zero" in e and "value == 0" in e for e in errs), errs)
        errs = validate(self.gw({"value": 0.0, "asserted_zero": "yes"}), FIELDS, REQ)[0]  # 非布尔 → 不算声明
        self.assertTrue(any("须为布尔" in e for e in errs), errs)

    def test_null_still_requires_no_source(self):
        self.assertEqual(validate(self.gw({"value": None}), FIELDS, REQ), ([], [], []))


class StaleBoundaryTest(unittest.TestCase):
    """契约 §5：过期条目 WARN 与 `_registered` 用同一套字段边界（苹果假 WARN 的回归）。"""

    def test_mentions_uses_ascii_identifier_boundary(self):
        self.assertFalse(_mentions("缺 parent_net_profit：同上，12<20", ["net_profit"]))
        self.assertTrue(_mentions("缺 net_profit@2026Q3：原文未单列", ["net_profit"]))
        self.assertFalse(_mentions("缺 weighted_avg_shares@2025Q3", ["avg_shares"]))

    def test_net_profit_does_not_hit_parent_net_profit(self):
        req = {"required": [{"field": "net_profit", "min_periods": 1, "need_yoy_base": False},
                            {"field": "parent_net_profit", "min_periods": 5, "need_yoy_base": False}]}
        b = good_bundle()
        b["fields"]["net_profit"] = {"unit": "CNY_mn", "cumulative": True, "values": {"2026Q3": l2(1.0)}}
        b["fields"]["parent_net_profit"] = {"unit": "CNY_mn", "cumulative": True, "values": {"2026Q3": l2(1.0)}}
        b["issues"] = ["缺 parent_net_profit：期数不足 1<5（季/半年累计只 2 期）"]
        errors, warns, gaps = validate(b, FIELDS, req)
        self.assertEqual(errors, [])  # parent_net_profit 已登记 → 不算未登记
        self.assertIn(("parent_net_profit", None, "期数不足 1<5"), gaps)
        self.assertEqual(warns, [])  # 关键：net_profit 不再被 parent_net_profit 的条目顶上


class PeTtmAndAdjustTest(unittest.TestCase):
    """契约 §4b/§4c：`close.adjust` 枚举 + `pe_ttm` 的 `method` / `meta.disclosures` 两道闸门。

    逐点 TTM 的前提是「每个点只用该点已披露的期」，所以校验器要求：
    pe_ttm 存在 ⇒ meta.disclosures 必需；method 必需；非 contract 必须有 note；
    点位早于最早披露日 = 该点无期可拼 ⇒ ERROR；null 点未在 issues 点名 ⇒ WARN。
    """

    def bundle(self, **ms):
        b = with_ms(**ms)
        b["meta"]["disclosures"] = dict(PE_DISCLOSURES)
        return b

    def errs(self, b):
        return validate(b, FIELDS, MS_REQ)[0]

    def test_contract_method_with_disclosures_passes(self):
        self.assertEqual(validate(self.bundle(pe_ttm=pe_entry()), FIELDS, MS_REQ), ([], [], []))

    def test_pe_ttm_without_disclosures_is_error(self):
        errs = self.errs(with_ms(pe_ttm=pe_entry()))  # meta 无 disclosures
        self.assertTrue(any("market_series.pe_ttm" in e and "meta 缺 disclosures" in e for e in errs), errs)

    def test_pe_ttm_without_method_is_error(self):
        e = pe_entry()
        del e["method"]
        errs = self.errs(self.bundle(pe_ttm=e))
        self.assertTrue(any("缺 method" in x and "market_series.pe_ttm" in x for x in errs), errs)

    def test_method_outside_enum_is_error(self):
        errs = self.errs(self.bundle(pe_ttm=pe_entry(method="blended")))
        self.assertTrue(any("method = 'blended'" in x and "不在枚举" in x for x in errs), errs)

    def test_non_contract_method_needs_note(self):
        e = pe_entry(method="price_over_ttm_eps")
        errs = self.errs(self.bundle(pe_ttm=e))
        self.assertTrue(any("缺 note" in x and "price_over_ttm_eps" in x for x in errs), errs)
        e["note"] = "用稀释 EPS 倒算，股本口径与契约的期末已发行股本不同"
        self.assertEqual(self.errs(self.bundle(pe_ttm=e)), [])

    def test_adjusted_method_needs_note(self):
        e = pe_entry(method="adjusted")
        errs = self.errs(self.bundle(pe_ttm=e))
        self.assertTrue(any("缺 note" in x for x in errs), errs)

    def test_close_without_adjust_is_warn_not_error(self):
        b = with_ms()
        del b["market_series"]["close"]["adjust"]
        errors, warns, _ = validate(b, FIELDS, MS_REQ)
        self.assertEqual(errors, [], errors)
        self.assertTrue(any("未声明 adjust" in w and "按不复权处理" in w for w in warns), warns)

    def test_adjust_outside_enum_is_error(self):
        errs = self.errs(with_ms(close=ms_entry(adjust="hfq2")))
        self.assertTrue(any("adjust = 'hfq2'" in x and "不在枚举" in x for x in errs), errs)

    def test_qfq_close_with_pe_ttm_is_error(self):
        """PE 依赖 close 口径：复权价在除息日制造台阶（契约 §4b）。"""
        b = self.bundle(close=ms_entry(adjust="qfq"), pe_ttm=pe_entry())
        errs = self.errs(b)
        self.assertTrue(any("close.adjust = 'qfq'" in x and "pe_ttm" in x for x in errs), errs)

    def test_pe_ttm_point_before_first_disclosure_is_error(self):
        b = self.bundle(pe_ttm=pe_entry({"2025-10-01": 20.0, "2026-01-31": 25.0}))  # 最早披露日 2025-10-30
        errs = self.errs(b)
        self.assertTrue(any("早于最早披露日" in x and "2025-10-01" in x for x in errs), errs)

    def test_pe_ttm_null_point_unregistered_warns(self):
        b = self.bundle(pe_ttm=pe_entry({"2026-01-31": None, "2026-02-27": 25.0}))
        errors, warns, _ = validate(b, FIELDS, MS_REQ)
        self.assertEqual(errors, [], errors)
        self.assertTrue(any("null 点" in w and "2026-01-31" in w for w in warns), warns)
        b["issues"] = ["缺 pe_ttm@2026-01-31：上年同期累计不可得，该点写 null"]
        self.assertFalse(any("null 点" in w for w in validate(b, FIELDS, MS_REQ)[1]))

    def test_disclosure_date_after_as_of_is_error(self):
        b = self.bundle(pe_ttm=pe_entry())
        b["meta"]["disclosures"]["2026Q3"] = "2027-01-15"  # as_of = 2026-12-01
        errs = self.errs(b)
        self.assertTrue(any("meta.disclosures.2026Q3" in x and "晚于 meta.as_of" in x for x in errs), errs)

    def test_disclosures_bad_key_and_date_are_error(self):
        b = self.bundle(pe_ttm=pe_entry())
        b["meta"]["disclosures"] = {"2026年三季": "2026-11-18", "2025FY": "2026/03/25"}
        errs = self.errs(b)
        self.assertTrue(any("不是报告期键" in x for x in errs), errs)
        self.assertTrue(any("首次披露日须为 YYYY-MM-DD" in x for x in errs), errs)

    def test_disclosures_not_object_is_error(self):
        b = self.bundle(pe_ttm=pe_entry())
        b["meta"]["disclosures"] = ["2026Q3"]
        errs = self.errs(b)
        self.assertTrue(any("meta.disclosures 必须是" in x for x in errs), errs)


# ---------------------------------------------------------------------------
# C13：「一包多单」——`--target` / `meta.intended_skills` 把非目标 skill 的需求单缺口降级为 WARN
# ---------------------------------------------------------------------------
from validate_bundle import NON_TARGET_PREFIX, norm_targets, skill_of_requirements  # noqa: E402


def unstocked_bundle():
    """REQ 的两个必需字段都没备料且未登记 → 两条缺口类 ERROR（降级用例的起点）。"""
    b = good_bundle()
    del b["fields"]["total_revenue"]
    del b["fields"]["capital_expenditure"]
    return b


class OneBundleManyReqsTest(unittest.TestCase):
    def test_same_skill_target_is_byte_identical(self):
        b = unstocked_bundle()
        base = validate(b, FIELDS, REQ)
        same = validate(b, FIELDS, REQ, req_skill="earnings-teardown", target="earnings-teardown")
        self.assertEqual(base, same)
        self.assertEqual(len(base[0]), 2, base[0])  # 前提：原行为确实两条 ERROR

    def test_non_target_gaps_downgraded_to_warn(self):
        b = unstocked_bundle()
        errors, warns, gaps = validate(b, FIELDS, REQ, req_skill="risk-scan", target="earnings-teardown")
        self.assertEqual(errors, [])
        downgraded = [w for w in warns if w.startswith(NON_TARGET_PREFIX)]
        self.assertEqual(len(downgraded), 2, warns)
        self.assertTrue(all("issues 未登记" in w for w in downgraded), downgraded)
        self.assertEqual(len(gaps), 2, gaps)  # 缺口照样打出来，只是不拦

    def test_data_through_and_min_periods_gaps_also_downgraded(self):
        b = good_bundle()
        b["fields"]["total_revenue"]["values"]["2026Q3"]["value"] = None
        errors, warns, gaps = validate(b, FIELDS, REQ, req_skill="risk-scan", target=["earnings-teardown"])
        self.assertEqual(errors, [], errors)
        self.assertTrue(any("data_through" in k for _, _, k in gaps), gaps)
        self.assertTrue(any("期数不足" in k for _, _, k in gaps), gaps)
        self.assertEqual(len([w for w in warns if w.startswith(NON_TARGET_PREFIX)]), len(gaps), warns)

    def test_market_series_gap_downgraded(self):
        b = good_bundle()  # 不含 market_series
        errors, warns, _ = validate(b, FIELDS, MS_REQ, req_skill="earnings-teardown", target="3r-framework")
        self.assertEqual(errors, [], errors)
        self.assertTrue(any(NON_TARGET_PREFIX in w and "close" in w for w in warns), warns)

    def test_intended_skills_used_when_no_target(self):
        b = unstocked_bundle()
        b["meta"]["intended_skills"] = ["earnings-teardown"]
        self.assertEqual(validate(b, FIELDS, REQ, req_skill="risk-scan")[0], [])
        # 目标就是本 skill → 不降级
        self.assertEqual(len(validate(b, FIELDS, REQ, req_skill="earnings-teardown")[0]), 2)

    def test_explicit_target_overrides_intended_skills(self):
        b = unstocked_bundle()
        b["meta"]["intended_skills"] = ["earnings-teardown"]
        self.assertEqual(validate(b, FIELDS, REQ, req_skill="risk-scan", target="risk-scan")[0][0][:2],
                         "缺 ", "显式 --target 应压过 intended_skills")
        self.assertEqual(len(validate(b, FIELDS, REQ, req_skill="risk-scan", target="risk-scan")[0]), 2)

    def test_malformed_intended_skills_is_error(self):
        for bad in ("earnings-teardown", [], [""], [1], {"a": 1}):
            b = good_bundle(); b["meta"]["intended_skills"] = bad
            errs = validate(b, FIELDS, REQ)[0]
            self.assertTrue(any("intended_skills" in e for e in errs), (bad, errs))

    def test_unknown_requirements_skill_does_not_downgrade(self):
        """推断不出需求单所属 skill 时宁严：--target 给了也不降级（防止路径猜错放过真缺口）。"""
        b = unstocked_bundle()
        self.assertEqual(len(validate(b, FIELDS, REQ, req_skill=None, target="earnings-teardown")[0]), 2)

    # ---- 负向：非缺口类错误一律不降级 ----
    def test_currency_errors_not_downgraded(self):
        b = unstocked_bundle()
        b["market_series"] = {"close": ms_entry(currency="usd", adjust="none")}  # 非 ISO 三字母大写
        errors, warns, _ = validate(b, FIELDS, REQ, req_skill="risk-scan", target="earnings-teardown")
        self.assertTrue(any("market_series.close: currency 须为 ISO 4217" in e for e in errors), errors)
        self.assertTrue(all(NON_TARGET_PREFIX not in e for e in errors), errors)
        b2 = good_bundle()
        b2["fields"]["total_revenue"]["unit"] = "USD_mn"  # 单位与币种币种不符
        errs = validate(b2, FIELDS, REQ, req_skill="risk-scan", target="earnings-teardown")[0]
        self.assertTrue(any("unit 'USD_mn'" in e for e in errs), errs)

    def test_amount_and_derived_value_errors_not_downgraded(self):
        b = good_bundle()
        b["fields"]["goodwill"]["values"]["2026Q3"] = {"value": 0.0}  # 0 无 source/asserted_zero
        b["fields"]["total_revenue"]["values"]["2026Q3"]["source"] = {"tier": "L1"}  # L1 缺 file/line
        errors, _, _ = validate(b, FIELDS, REQ, req_skill="risk-scan", target="earnings-teardown")
        self.assertTrue(any("0 必须可溯源" in e for e in errors), errors)
        self.assertTrue(any("L1 来源必须给 file + line" in e for e in errors), errors)

    def test_pe_ttm_errors_not_downgraded(self):
        b = with_ms(pe_ttm={"unit": "ratio", "freq": "monthly",  # 缺 method、缺 meta.disclosures
                            "source": {"tier": "L2", "provider": "x"}, "values": {"2026-01-31": 25.0}})
        errors, _, _ = validate(b, FIELDS, REQ, req_skill="risk-scan", target="earnings-teardown")
        self.assertTrue(any("缺 method" in e for e in errors), errors)
        self.assertTrue(any("meta 缺 disclosures" in e for e in errors), errors)


class TargetResolveTest(unittest.TestCase):
    """CLI 侧：`--target` / `intended_skills` / 路径推断的优先级与汇总行。"""

    def test_skill_of_requirements(self):
        self.assertEqual(skill_of_requirements("skills/risk-scan/data-requirements.md"), "risk-scan")
        self.assertEqual(skill_of_requirements("/abs/repo/skills/3r-framework/data-requirements.md"), "3r-framework")
        self.assertEqual(skill_of_requirements("/tmp/x/earnings-teardown/data-requirements.md"), "earnings-teardown")
        self.assertIsNone(skill_of_requirements("/tmp/x/req.md"))
        self.assertIsNone(skill_of_requirements(None))

    def test_norm_targets(self):
        self.assertEqual(norm_targets("risk-scan"), {"risk-scan"})
        self.assertEqual(norm_targets(["a", " b "]), {"a", "b"})
        self.assertIsNone(norm_targets([]))
        self.assertIsNone(norm_targets([1]))
        self.assertIsNone(norm_targets("  "))

    def _write(self, d, req_md):
        rp = Path(d) / "skills" / "risk-scan" / "data-requirements.md"
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(req_md, encoding="utf-8")
        return rp

    def test_cli_target_downgrades_and_reports_summary(self):
        with tempfile.TemporaryDirectory() as d:
            rp = self._write(d, REQ_MD)
            bp = Path(d) / "b.json"
            bp.write_text(json.dumps(unstocked_bundle(), ensure_ascii=False), encoding="utf-8")
            cmd = [sys.executable, str(SKILL / "scripts" / "validate_bundle.py"), str(bp), "--requirements", str(rp)]
            strict = subprocess.run(cmd + ["--target", "risk-scan"], capture_output=True, text=True)
            self.assertEqual(strict.returncode, 1, strict.stdout)
            self.assertIn("2 ERROR", strict.stdout)
            self.assertNotIn("已降级", strict.stdout)
            loose = subprocess.run(cmd + ["--target", "earnings-teardown"], capture_output=True, text=True)
            self.assertEqual(loose.returncode, 0, loose.stdout + loose.stderr)
            self.assertIn("0 ERROR", loose.stdout)
            self.assertIn("非目标缺口 2 条（已降级）", loose.stdout)
            self.assertEqual(loose.stdout.count(NON_TARGET_PREFIX), 2, loose.stdout)
            # 不给 --target → 从路径推断出 risk-scan，与原行为一致
            auto = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(auto.returncode, 1, auto.stdout)
            self.assertNotIn("已降级", auto.stdout)

    def test_cli_intended_skills_declares_target(self):
        with tempfile.TemporaryDirectory() as d:
            rp = self._write(d, REQ_MD)
            b = unstocked_bundle(); b["meta"]["intended_skills"] = ["earnings-teardown"]
            bp = Path(d) / "b.json"
            bp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
            cmd = [sys.executable, str(SKILL / "scripts" / "validate_bundle.py"), str(bp), "--requirements", str(rp)]
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("非目标缺口 2 条（已降级）", r.stdout)

    def test_cli_non_target_currency_error_still_fails(self):
        """硬断言 4：`market_series.close.currency` 写错，--target 换成别的 skill 仍必须 ERROR。"""
        with tempfile.TemporaryDirectory() as d:
            rp = self._write(d, REQ_MD)
            b = good_bundle()
            b["market_series"] = {"close": ms_entry(currency="X1Y", adjust="none")}
            bp = Path(d) / "b.json"
            bp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
            cmd = [sys.executable, str(SKILL / "scripts" / "validate_bundle.py"), str(bp), "--requirements", str(rp)]
            for target in ("earnings-teardown", "risk-scan"):
                r = subprocess.run(cmd + ["--target", target], capture_output=True, text=True)
                self.assertEqual(r.returncode, 1, (target, r.stdout))
                self.assertIn("market_series.close: currency 须为 ISO 4217", r.stdout)


# ================================================================ C16：severity / capabilities / source.anchor

def _one_field_req(severity=None, field="total_revenue", min_periods=3, **extra):
    """只含一个必需字段的需求单；`severity=None` = 老需求单写法（不写该键）。"""
    item = {"field": field, "min_periods": min_periods}
    if severity is not None:
        item["severity"] = severity
    item.update(extra)
    return {"required": [item]}


class SeverityTest(unittest.TestCase):
    """需求单 `severity`（契约 §6）：未登记缺口按档 ERROR / WARN / INFO；登记过的三档一律合规。"""

    def _run(self, req):
        info = []
        errors, warns, gaps = validate(good_bundle(), FIELDS, req, info=info)
        return errors, warns, info, gaps

    def _missing(self, severity, **kw):
        b = good_bundle()
        del b["fields"]["total_revenue"]
        info = []
        errors, warns, gaps = validate(b, FIELDS, _one_field_req(severity, **kw), info=info)
        return errors, warns, info, gaps

    def test_blocking_unregistered_gap_is_error_naming_blocking(self):
        errors, warns, info, gaps = self._missing("blocking")
        self.assertTrue(any("total_revenue" in e and "severity=blocking" in e for e in errors), errors)
        self.assertTrue(any("issues 未登记" in e for e in errors), errors)  # 旧文案前缀不变（老断言是子串）
        self.assertEqual(info, [])
        self.assertIn(("total_revenue", None, "字段缺失"), gaps)

    def test_missing_severity_defaults_to_blocking(self):
        """老需求单（risk-scan / 3r-framework 不写 severity）行为与旧版一致：仍 ERROR。"""
        errors, _, info, _ = self._missing(None)
        self.assertTrue(any("severity=blocking" in e for e in errors), errors)
        self.assertEqual(info, [])

    def test_degraded_unregistered_gap_is_warn_only(self):
        errors, warns, info, gaps = self._missing("degraded")
        self.assertEqual(errors, [])
        self.assertTrue(any("severity=degraded" in w for w in warns), warns)
        self.assertEqual(info, [])
        self.assertIn(("total_revenue", None, "字段缺失"), gaps)  # 缺口清单照样列

    def test_optional_unregistered_gap_is_info_only(self):
        errors, warns, info, gaps = self._missing("optional")
        self.assertEqual(errors, [])
        self.assertEqual(warns, [])
        self.assertTrue(any("severity=optional" in m for m in info), info)
        self.assertIn(("total_revenue", None, "字段缺失"), gaps)

    def test_registered_gap_is_compliant_for_every_severity(self):
        """「登记即合规」对三档一视同仁——腾讯/苹果那种期数不足的老包不能因分档新增 ERROR。"""
        for sev in ("blocking", "degraded", "optional"):
            b = good_bundle()
            del b["fields"]["total_revenue"]
            b["issues"] = ["缺 total_revenue：结构化源无此科目，原文未找到"]
            info = []
            errors, warns, _ = validate(b, FIELDS, _one_field_req(sev), info=info)
            self.assertEqual(errors, [], (sev, errors))
            self.assertEqual(warns, [], (sev, warns))
            self.assertEqual(info, [], (sev, info))

    def test_any_of_group_severity_applies_to_group_gap(self):
        req = {"required": [{"any_of": ["contract_liab", "deferred_revenue"],
                             "min_periods": 3, "severity": "optional"}]}
        info = []
        errors, warns, gaps = validate(good_bundle(), FIELDS, req, info=info)
        self.assertEqual(errors, [])
        self.assertEqual(warns, [])
        self.assertTrue(any("any_of(contract_liab|deferred_revenue)" in m for m in info), info)
        self.assertTrue(any(g[0] == "any_of(contract_liab|deferred_revenue)" for g in gaps), gaps)

    def test_conflicting_severity_for_same_field_is_error(self):
        req = {"required": [{"field": "total_revenue", "min_periods": 20, "severity": "blocking"},
                            {"field": "total_revenue", "min_periods": 12, "severity": "degraded"}]}
        errors, _, _ = validate(good_bundle(), FIELDS, req)
        self.assertTrue(any("severity 多处不一致" in e for e in errors), errors)

    def test_unknown_severity_is_error(self):
        req = _one_field_req("critical")
        errors, _, _ = validate(good_bundle(), FIELDS, req)
        self.assertTrue(any("severity = 'critical'" in e and "不在枚举" in e for e in errors), errors)

    def test_cli_prints_info_line_for_optional_gap(self):
        b = good_bundle()
        del b["fields"]["total_revenue"]
        with tempfile.TemporaryDirectory() as d:
            bp = Path(d) / "b.json"
            bp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
            rp = Path(d) / "skills" / "earnings-teardown" / "data-requirements.md"
            rp.parent.mkdir(parents=True)
            rp.write_text("```json\n" + json.dumps(_one_field_req("optional")) + "\n```\n", encoding="utf-8")
            r = subprocess.run([sys.executable, str(SKILL / "scripts" / "validate_bundle.py"), str(bp),
                                "--requirements", str(rp)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("[INFO]  缺 total_revenue（字段缺失）但 issues 未登记", r.stdout)
            self.assertNotIn("[ERROR]", r.stdout)


class CapabilitiesTest(unittest.TestCase):
    """`meta.capabilities`（契约 §2）：三个布尔可选键，拼错的键告警。"""

    def errors(self, caps):
        b = good_bundle()
        b["meta"]["capabilities"] = caps
        return validate(b, FIELDS, REQ)

    def test_all_keys_true_or_false_accepted(self):
        self.assertEqual(self.errors({"python": True, "web": False, "line_numbers": False}), ([], [], []))
        self.assertEqual(self.errors({"web": True}), ([], [], []))

    def test_empty_object_is_accepted(self):
        self.assertEqual(self.errors({}), ([], [], []))

    def test_non_bool_value_is_error(self):
        errors, _, _ = self.errors({"python": "true"})
        self.assertTrue(any("meta.capabilities.python 须为布尔" in e for e in errors), errors)

    def test_unknown_key_warns(self):
        errors, warns, _ = self.errors({"pyhton": True})
        self.assertEqual(errors, [])
        self.assertTrue(any("meta.capabilities.pyhton: 未知能力键" in w for w in warns), warns)

    def test_non_object_is_error(self):
        errors, _, _ = self.errors(["python"])
        self.assertTrue(any("meta.capabilities 必须是" in e for e in errors), errors)


class SourceAnchorTest(unittest.TestCase):
    """`source.anchor`（契约 §4）：line 缺省 / section 用章节 + ≥6 字 quote、不校验 line。"""

    SECTION_SRC = {"tier": "L1", "file": "sh600519/2026q3.pdf", "anchor": "section",
                   "section": "合并利润表", "quote": "营业收入 130,971,035,798.95"}

    def bundle_with(self, src):
        b = good_bundle()
        b["fields"]["total_revenue"]["values"]["2026Q3"] = {"value": 140.0, "source": dict(src)}
        return b

    def errors(self, src):
        return validate(self.bundle_with(src), FIELDS, REQ)[0]

    def test_section_anchor_with_quote_and_no_line_is_ok(self):
        self.assertEqual(self.errors(self.SECTION_SRC), [])

    def test_default_anchor_line_still_requires_line(self):
        errs = self.errors({"tier": "L1", "file": "sh600519/x.txt"})
        self.assertTrue(any("file + line" in e for e in errs), errs)

    def test_section_anchor_missing_quote_is_error(self):
        src = dict(self.SECTION_SRC); del src["quote"]
        errs = self.errors(src)
        self.assertTrue(any("anchor='section' 必须给 quote" in e for e in errs), errs)

    def test_section_anchor_short_quote_is_error(self):
        src = dict(self.SECTION_SRC); src["quote"] = "营业收入"
        errs = self.errors(src)
        self.assertTrue(any("≥6 字" in e for e in errs), errs)

    def test_section_anchor_missing_section_is_error(self):
        src = dict(self.SECTION_SRC); del src["section"]
        errs = self.errors(src)
        self.assertTrue(any("必须给 section" in e for e in errs), errs)

    def test_section_anchor_still_needs_file(self):
        src = dict(self.SECTION_SRC); del src["file"]
        errs = self.errors(src)
        self.assertTrue(any("L1 来源必须给 file" in e for e in errs), errs)

    def test_unknown_anchor_value_is_error(self):
        src = dict(self.SECTION_SRC); src["anchor"] = "page"
        errs = self.errors(src)
        self.assertTrue(any("不在枚举" in e and "anchor" in e for e in errs), errs)

    def test_cli_exit_codes_for_section_anchor(self):
        """硬断言：section 缺 quote → exit 1；有 quote 无 line → exit 0。"""
        with tempfile.TemporaryDirectory() as d:
            cmd = [sys.executable, str(SKILL / "scripts" / "validate_bundle.py")]
            good = self.bundle_with(self.SECTION_SRC)
            bp = Path(d) / "good.json"
            bp.write_text(json.dumps(good, ensure_ascii=False), encoding="utf-8")
            ok = subprocess.run(cmd + [str(bp)], capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            bad_src = dict(self.SECTION_SRC); del bad_src["quote"]
            bad = self.bundle_with(bad_src)
            bp2 = Path(d) / "bad.json"
            bp2.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
            bad_run = subprocess.run(cmd + [str(bp2)], capture_output=True, text=True)
            self.assertEqual(bad_run.returncode, 1, bad_run.stdout + bad_run.stderr)
            self.assertIn("[ERROR]", bad_run.stdout)


class ReviewBatch1ContractRegressionTest(unittest.TestCase):
    """Code Review Batch 1 回归测试：severity 比较、FY issues 登记、畸形包守卫、02-29、PERIOD_RE、双币种 series、merge 单位/期间对齐。"""

    def test_req_severity_conflict_retains_stricter_level(self):
        b = good_bundle()
        del b["fields"]["total_revenue"]
        req = {
            "required": [
                {"field": "total_revenue", "min_periods": 1, "severity": "blocking"},
                {"field": "total_revenue", "min_periods": 1, "severity": "optional"},
            ],
            "optional": [],
        }
        errs, _, gaps = validate(b, FIELDS, req)
        self.assertTrue(any("severity 多处不一致" in e for e in errs), errs)
        self.assertTrue(any("total_revenue" in e and "字段缺失" in e for e in errs), errs)
        self.assertTrue(gaps)

    def test_registered_recognizes_fy_period_keys_when_period_none(self):
        import validate_bundle as vb
        self.assertTrue(vb._registered(["cash_from_sales@FY2026Q3 未披露"], "cash_from_sales", None))
        self.assertTrue(vb._registered(["cash_from_sales@2026Q3 未披露"], "cash_from_sales", None))

    def test_malformed_meta_fields_cells_report_errors_without_attribute_error(self):
        b_bad_meta = {"schema_version": "1.0", "meta": None, "fields": [], "issues": []}
        errs, _, _ = validate(b_bad_meta, FIELDS)
        self.assertTrue(any("meta" in e for e in errs), errs)

        b_bad_cell = good_bundle()
        b_bad_cell["fields"]["total_revenue"]["values"]["2026Q3"] = 140.0
        b_bad_cell["fields"]["goodwill"] = "not_a_dict"
        errs2, _, _ = validate(b_bad_cell, FIELDS)
        self.assertTrue(any("必须是对象" in e for e in errs2), errs2)

    def test_leap_day_fiscal_year_end_02_29_valid(self):
        b = to_fy(good_bundle())
        b["meta"]["market"] = "us"
        b["meta"]["currency"] = "USD"
        b["meta"]["fiscal_year_end"] = "02-29"
        b["meta"]["data_through"] = "FY2024"
        b["meta"]["period_end"] = "2024-02-29"
        b["fields"] = {
            "total_revenue": {
                "unit": "USD_mn",
                "cumulative": True,
                "values": {"FY2024": {**l2(100.0), "period_end": "2024-02-29"}},
            }
        }
        errs, _, _ = validate(b, FIELDS)
        self.assertEqual(errs, [], errs)

    def test_period_re_matches_fy_annual_and_rejects_fy_double_fy(self):
        self.assertIsNotNone(bundle_io.PERIOD_RE.match("FY2026"))
        self.assertIsNotNone(bundle_io.PERIOD_RE.match("FY2026Q3"))
        self.assertIsNotNone(bundle_io.PERIOD_RE.match("2026FY"))
        self.assertIsNone(bundle_io.PERIOD_RE.match("FY2026FY"))

    def test_series_supports_quote_currency_for_market_scalars(self):
        b = good_bundle()
        b["meta"]["market"] = "hk"
        b["meta"]["currency"] = "CNY"
        b["meta"]["quote_currency"] = "HKD"
        b["fields"]["close"] = {"unit": "HKD", "cumulative": False, "values": {"2026Q3": l2(380.0)}}
        self.assertEqual(series(b, "close"), [("FY2026Q3", 380.0)])
        b["fields"]["total_revenue"]["unit"] = "HKD_mn"
        with self.assertRaises(ValueError):
            series(b, "total_revenue")

    def test_merge_bundles_converts_unit_and_normalizes_period_style(self):
        base = to_fy(good_bundle())
        base["fields"]["total_revenue"]["values"]["FY2026Q3"]["value"] = None
        patch = {
            "meta": {"currency": "CNY"},
            "fields": {
                "total_revenue": {
                    "unit": "CNY_k",
                    "cumulative": True,
                    "values": {
                        "2026Q3": l2(200_000.0),   # 200,000 CNY_k == 200 CNY_mn
                        "2025Q3": l2(999_999.0),   # base FY2025Q3 已有 120.0 CNY_mn，不可覆盖也不可插重键
                    },
                }
            },
            "issues": [],
        }
        merged = merge_bundles(base, patch)
        vals = merged["fields"]["total_revenue"]["values"]
        self.assertEqual(set(vals.keys()), {"FY2024Q3", "FY2025Q3", "FY2026Q3"})
        self.assertEqual(vals["FY2025Q3"]["value"], 120.0)
        self.assertAlmostEqual(vals["FY2026Q3"]["value"], 200.0)


if __name__ == "__main__":
    unittest.main()
