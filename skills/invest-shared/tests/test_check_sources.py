"""check_sources.py（溯源锚校验器）离线单测（纯标准库，fixture 落临时目录）。

跑法: cd <repo> && python3 -m unittest discover -s skills/invest-shared/tests -q
不依赖 ir-materials 真实路径：所有 fixture 文本都在临时目录里现造。
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))
import check_sources  # noqa: E402
from check_sources import (  # noqa: E402
    COLUMN_UNSURE,
    MISMATCH,
    MISSING_FILE,
    OK,
    SKIP,
    WARN,
    check_bundle,
    main,
)

FIXTURE = """合并利润表
项目 本期 上期
营业收入 1,234.50 1,100.00
营业成本 600.00 550.00
经营活动产生的现金流量净额 300.00
注释：本表单位为人民币万元
Apple announced an additional program to repurchase up to $100 billion
净利润 64,467,425,981.95 64,626,746,712.18
"""


def cell(value=1234.5, line=3, **source):
    src = {"tier": "L1", "file": "x.txt", "line": line}
    src.update(source)
    return {"value": value, "source": src}


def bundle_of(*cells, unit="", market=None):
    return {
        "meta": {"company": "测试", "code": "sh600519", "market": "cn", "currency": "CNY",
                 "data_through": "2026Q3", "as_of": "2026-12-01"},
        "fields": {"total_revenue": {"unit": unit, "cumulative": True,
                                     "values": {f"2026Q{i + 1}": c for i, c in enumerate(cells)}}},
        "market_series": market or {},
        "issues": [],
    }


class CheckSourcesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "x.txt").write_text(FIXTURE, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def check(self, *cells, **kw):
        return check_bundle(bundle_of(*cells, **kw), self.root)

    def test_quote_on_same_line_ok(self):
        rep = self.check(cell(quote="营业收入 1,234.50", column="cur"))
        self.assertEqual([r.status for r in rep.results], [OK])
        self.assertEqual(rep.exit_code, 0)
        self.assertIn("quote 命中 L3", rep.results[0].detail)
        self.assertIn("column=cur 命中第 1 个数字", rep.results[0].detail)

    def test_quote_within_two_lines_ok(self):
        rep = self.check(cell(value=300.0, line=3, quote="经营活动产生的现金流量净额"))
        self.assertEqual(rep.results[0].status, OK)
        self.assertIn("L5", rep.results[0].detail)

    def test_column_check_uses_hit_line_when_quote_offset_matches(self):
        """quote 在 line+1 命中时，column 数字比对也必须读取实际命中行 hit_line 而非原 line。"""
        # line=2 是表头 "项目 本期 上期"（无数字），line+1 (=3) 才是 "营业收入 1,234.50 1,100.00"
        rep = self.check(cell(1234.5, line=2, quote="营业收入 1,234.50", column="cur"))
        self.assertEqual(rep.results[0].status, OK, rep.results[0].detail)
        self.assertIn("column=cur 命中第 1 个数字", rep.results[0].detail)

    def test_quote_outside_tolerance_is_mismatch(self):
        rep = check_bundle(bundle_of(cell(value=300.0, line=3, quote="经营活动产生的现金流量净额")),
                           self.root, tolerance=0)
        self.assertEqual(rep.results[0].status, MISMATCH)
        self.assertEqual(rep.exit_code, 1)
        # 报错要打印该行实际内容
        self.assertIn("营业收入 1,234.50 1,100.00", rep.results[0].detail)

    def test_quote_absent_is_mismatch_exit_1(self):
        rep = self.check(cell(quote="这段原文根本不在文件里"))
        self.assertEqual(rep.results[0].status, MISMATCH)
        self.assertEqual(rep.exit_code, 1)

    def test_column_cur_prefers_first_number_prev_second(self):
        rep = self.check(
            cell(1234.5, quote="营业收入 1,234.50 1,100.00", column="cur"),
            cell(1100.0, quote="营业收入 1,234.50 1,100.00", column="prev"),
        )
        self.assertEqual([r.status for r in rep.results], [OK, OK])
        self.assertIn("命中第 1 个数字", rep.results[0].detail)
        self.assertIn("命中第 2 个数字", rep.results[1].detail)

    def test_column_cur_mismatching_value_is_unsure_not_error(self):
        rep = self.check(cell(1100.0, quote="营业收入 1,234.50 1,100.00", column="cur"))
        self.assertEqual(rep.results[0].status, COLUMN_UNSURE)
        self.assertEqual(rep.exit_code, 0)
        self.assertIn("1100", rep.results[0].detail)

    def test_column_on_single_number_line_is_unsure(self):
        rep = self.check(cell(value=300.0, line=5, quote="经营活动产生的现金流量净额", column="cur"))
        self.assertEqual(rep.results[0].status, COLUMN_UNSURE)
        self.assertEqual(rep.exit_code, 0)

    def test_column_near_equal_columns_not_confused(self):
        """本期/上期只差 0.25% 时不能被容差糊成一列（茅台 D8 的真实版式）。"""
        cur = 64467.42598195  # CNY_mn，与 L8 第一个数 64,467,425,981.95 相等
        q = "64,467,425,981.95 64,626,746,712.18"
        ok = self.check(cell(cur, line=8, quote=q, column="cur"), unit="CNY_mn")
        self.assertEqual(ok.results[0].status, OK)
        unsure = self.check(cell(cur, line=8, quote=q, column="prev"), unit="CNY_mn")
        self.assertEqual(unsure.results[0].status, COLUMN_UNSURE)
        self.assertEqual(unsure.exit_code, 0)

    def test_render_of_missing_on_derived_file_warns(self):
        (self.root / "ca_2026_derived.txt").write_text(FIXTURE, encoding="utf-8")
        rep = self.check(cell(quote="营业收入 1,234.50", file="ca_2026_derived.txt"))
        self.assertEqual([r.status for r in rep.results], [WARN, OK])
        self.assertEqual(rep.exit_code, 0)
        self.assertIn("render_of", rep.results[0].detail)

        rep2 = self.check(cell(quote="营业收入 1,234.50", file="ca_2026_derived.txt",
                               render_of="ca_2026_original.pdf"))
        self.assertEqual([r.status for r in rep2.results], [OK])

    def test_l2_source_skipped_without_reading_file(self):
        rep = check_bundle({"meta": {"currency": "CNY"},
                            "fields": {"total_revenue": {"unit": "", "values": {
                                "2026Q3": {"value": 1.0, "source": {"tier": "L2",
                                                                    "provider": "westock"}}}}}},
                           self.root / "does-not-exist")
        self.assertEqual(rep.results[0].status, SKIP)
        self.assertEqual(rep.exit_code, 0)

    def test_l1_missing_file_is_reported_but_not_fatal(self):
        rep = self.check(cell(quote="营业收入 1,234.50", file="nope.txt"))
        self.assertEqual(rep.results[0].status, MISSING_FILE)
        self.assertEqual(rep.exit_code, 0)

    def test_no_quote_skips_even_when_present(self):
        rep = self.check(cell())
        self.assertEqual(rep.results[0].status, SKIP)
        self.assertIn("无 quote", rep.results[0].detail)

    def test_quote_normalizes_whitespace_and_width(self):
        rep = self.check(cell(quote="营业收入　1,234.50"))  # 全角空格
        self.assertEqual(rep.results[0].status, OK)
        rep2 = self.check(cell(value=None, line=7,
                               quote="ANNOUNCED AN ADDITIONAL PROGRAM TO REPURCHASE"))
        self.assertEqual(rep2.results[0].status, OK)

    def test_file_resolved_via_ancestor_root(self):
        # 复刻真实老包：file 写整段 ir-materials/<code>/…，--root 已指向该目录
        sub = self.root / "ir-materials" / "sh600519"
        sub.mkdir(parents=True)
        (sub / "x.txt").write_text(FIXTURE, encoding="utf-8")
        rep = check_bundle(bundle_of(cell(quote="营业收入 1,234.50",
                                          file="ir-materials/sh600519/x.txt")), sub)
        self.assertEqual(rep.results[0].status, OK)

    def test_rejects_path_traversal(self):
        rep = self.check(cell(quote="营业收入 1,234.50", file="../x.txt"))
        self.assertEqual(rep.results[0].status, MISSING_FILE)

    def test_line_out_of_range_is_mismatch(self):
        rep = self.check(cell(line=999, quote="营业收入 1,234.50"))
        self.assertEqual(rep.results[0].status, MISMATCH)
        self.assertEqual(rep.exit_code, 1)

    def test_limit_caps_examined_entries(self):
        rep = check_bundle(bundle_of(cell(), cell(), cell()), self.root, limit=2)
        self.assertEqual(len(rep.results), 2)

    def test_market_series_l1_source_is_checked(self):
        market = {"close": {"unit": "CNY_ps", "freq": "daily",
                            "source": {"tier": "L1", "file": "x.txt", "line": 3,
                                       "quote": "营业收入 1,234.50"},
                            "values": {"2026-01-02": 1234.5}}}
        rep = check_bundle(bundle_of(market=market), self.root)
        self.assertEqual(rep.results[0].loc, "market_series.close")
        self.assertEqual(rep.results[0].status, OK)

    def test_main_exit_codes_and_summary(self):
        good = self.root / "good.json"
        good.write_text(json.dumps(bundle_of(cell(quote="营业收入 1,234.50")), ensure_ascii=False),
                        encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = main([str(good), "--root", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertIn("汇总：OK 1 / MISMATCH 0 / COLUMN_UNSURE 0 / SKIP 0", out.getvalue())

        bad = self.root / "bad.json"
        bad.write_text(json.dumps(bundle_of(cell(quote="不存在的原文")), ensure_ascii=False),
                       encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = main([str(bad), "--root", str(self.root)])
        self.assertEqual(rc, 1)
        self.assertIn("MISMATCH", out.getvalue())

    def test_main_unreadable_bundle_returns_2(self):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main([str(self.root / "missing.json"), "--root", str(self.root)])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
