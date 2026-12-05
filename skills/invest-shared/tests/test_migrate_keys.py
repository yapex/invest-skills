"""`migrate_keys.py` 单测（契约 §3，C14）：旧键 → 财年键 + 补 period_end + 非日历财年拒迁。"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))
import migrate_keys  # noqa: E402
from bundle_io import canonical_period, period_parts  # noqa: E402

SCRIPT = SKILL / "scripts" / "migrate_keys.py"


def l2(v):
    return {"value": v, "source": {"tier": "L2", "provider": "x"}}


def calendar_bundle():
    """日历财年（cn）包：旧键、无 period_end、带 disclosures。"""
    return {
        "schema_version": "1.0",
        "meta": {"company": "贵州茅台", "code": "sh600519", "market": "cn", "currency": "CNY",
                 "data_through": "2026Q3", "report_type": "quarterly", "as_of": "2026-12-01",
                 "disclosures": {"2025FY": "2026-03-30", "2026Q1": "2026-04-29", "2026Q3": "2026-10-30"}},
        "fields": {
            "total_revenue": {"unit": "CNY_mn", "cumulative": True,
                              "values": {"2025FY": l2(100.0), "2026Q1": l2(30.0), "2026Q3": l2(90.0)}},
            "parent_net_profit": {"unit": "CNY_mn", "cumulative": True,
                                  "values": {"2025FY": l2(50.0), "2026Q3": l2(45.0)},
                                  "single_quarter": {"2026Q3": l2(15.0)}},
        },
        "issues": [],
    }


def apple_shaped_bundle():
    """非日历财年（9 月财年）：旧键是日历标签，FY 前缀会写错，必须拒绝自动迁移。"""
    b = calendar_bundle()
    b["meta"].update({"market": "us", "currency": "USD", "fiscal_label": "FY2026 Q3",
                      "period_end": "2026-06-27", "data_through": "2026Q2",
                      "disclosures": {"2025FY": "2025-10-31", "2026Q1": "2026-05-01"}})
    b["fields"]["total_revenue"]["values"] = {"2025FY": l2(400.0), "2026Q1": l2(80.0), "2026Q2": l2(90.0)}
    return b


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


class MigrateTest(unittest.TestCase):
    def test_calendar_bundle_renames_keys_and_fills_period_end(self):
        new, changes = migrate_keys.migrate(calendar_bundle())
        vals = new["fields"]["total_revenue"]["values"]
        self.assertEqual(list(vals), ["FY2025", "FY2026Q1", "FY2026Q3"])
        self.assertEqual(vals["FY2026Q1"]["period_end"], "2026-03-31")
        self.assertEqual(vals["FY2025"]["period_end"], "2025-12-31")
        self.assertEqual(new["meta"]["data_through"], "FY2026Q3")
        self.assertEqual(list(new["meta"]["disclosures"]), ["FY2025", "FY2026Q1", "FY2026Q3"])
        # single_quarter 块同样迁移
        sq = new["fields"]["parent_net_profit"]["single_quarter"]
        self.assertEqual(sq["FY2026Q3"]["period_end"], "2026-09-30")
        self.assertTrue(any(c[1] == "2026Q3" and c[2] == "FY2026Q3" for c in changes))

    def test_values_and_sources_are_untouched(self):
        old = calendar_bundle()
        new, _ = migrate_keys.migrate(old)
        for name, f in old["fields"].items():
            for block in ("values", "single_quarter"):
                for period, cell in (f.get(block) or {}).items():
                    target = new["fields"][name][block][canonical_period(period)]
                    self.assertEqual(target["value"], cell["value"], (name, period))
                    self.assertEqual(target["source"], cell["source"], (name, period))
        self.assertEqual(new["issues"], old["issues"])
        self.assertEqual(new["schema_version"], old["schema_version"])

    def test_already_migrated_is_idempotent(self):
        new, _ = migrate_keys.migrate(calendar_bundle())
        again, changes = migrate_keys.migrate(new)
        self.assertEqual(changes, [])
        self.assertEqual(again, new)

    def test_non_calendar_bundle_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "b.json"
            p.write_text(json.dumps(apple_shaped_bundle(), ensure_ascii=False), encoding="utf-8")
            r = run(str(p), "--check")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("拒绝自动迁移", r.stderr)
            self.assertIn("FY2026 Q3", r.stderr)
            self.assertIn("2026Q2", r.stderr)          # 需要人工确认的键
            self.assertEqual(p.read_text(encoding="utf-8"),
                             json.dumps(apple_shaped_bundle(), ensure_ascii=False))  # 没动文件

    def test_fiscal_year_end_other_than_dec31_is_refused(self):
        b = calendar_bundle()
        b["meta"]["fiscal_year_end"] = "09-27"
        self.assertIsNotNone(migrate_keys._non_calendar_reason(b["meta"]))

    def test_check_reports_diff_and_exit_code(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "b.json"
            p.write_text(json.dumps(calendar_bundle(), ensure_ascii=False), encoding="utf-8")
            r = run(str(p), "--check")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("需要迁移", r.stdout)
            self.assertIn("2026Q3 → FY2026Q3", r.stdout)
            # 已迁移的包 --check 返回 0
            q = Path(d) / "ok.json"
            new, _ = migrate_keys.migrate(calendar_bundle())
            q.write_text(json.dumps(new, ensure_ascii=False), encoding="utf-8")
            r = run(str(q), "--check")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_stdout_mode_emits_only_json(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "b.json"
            p.write_text(json.dumps(calendar_bundle(), ensure_ascii=False), encoding="utf-8")
            r = run(str(p))
            self.assertEqual(r.returncode, 0, r.stderr)
            parsed = json.loads(r.stdout)                     # stdout 必须是纯 JSON
            self.assertEqual(parsed["meta"]["data_through"], "FY2026Q3")

    def test_in_place_writes_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "b.json"
            p.write_text(json.dumps(calendar_bundle(), ensure_ascii=False), encoding="utf-8")
            r = run(str(p), "--in-place")
            self.assertEqual(r.returncode, 0, r.stderr)
            saved = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(saved["meta"]["data_through"], "FY2026Q3")
            self.assertTrue(all(period_parts(p)[2] == "fy"
                                for f in saved["fields"].values()
                                for block in ("values", "single_quarter")
                                for p in (f.get(block) or {})))


if __name__ == "__main__":
    unittest.main()
