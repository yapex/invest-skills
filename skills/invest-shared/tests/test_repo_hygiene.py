"""跨仓底座定位（shared_locator）、路径脱敏与全仓脚本零硬编码卫生测试（纯标准库）。"""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
REPO_ROOT = SKILL.parents[1]
SCRIPTS = SKILL / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import shared_locator  # noqa: E402

BANNED_PATH_RE = re.compile(
    r"~/|/Users/|/home/|yapex-skills|acorn-mono|ob-wiki|data-pipeline|\.hermes|\.workbuddy"
)
DATA_PIPELINE_BANNED_PATH_RE = re.compile(
    r"~/|/Users/|/home/|yapex-skills|acorn-mono|ob-wiki|\.hermes|\.workbuddy"
)


class SharedLocatorTest(unittest.TestCase):
    def test_resolve_and_require_defaults_to_sibling_shared(self):
        fake_skill = REPO_ROOT / "skills" / "3r-framework"
        old = os.environ.pop("INVEST_SHARED_HOME", None)
        try:
            self.assertEqual(shared_locator.resolve_shared_scripts_dir(fake_skill), SCRIPTS)
            self.assertEqual(shared_locator.require_shared_scripts_dir(fake_skill, "3r"), SCRIPTS)
            self.assertEqual(shared_locator.shared_root_dir(fake_skill, "3r"), SKILL)
        finally:
            if old is not None:
                os.environ["INVEST_SHARED_HOME"] = old

    def test_resolve_honors_env_root_or_scripts_dir(self):
        with tempfile.TemporaryDirectory() as d:
            custom = Path(d) / "custom-shared"
            (custom / "scripts").mkdir(parents=True)
            (custom / "scripts" / "bundle_io.py").write_text("# ok\n", encoding="utf-8")
            old = os.environ.get("INVEST_SHARED_HOME")
            try:
                os.environ["INVEST_SHARED_HOME"] = str(custom)
                self.assertEqual(
                    shared_locator.require_shared_scripts_dir(Path(d) / "any-skill"),
                    (custom / "scripts").resolve(),
                )
                os.environ["INVEST_SHARED_HOME"] = str(custom / "scripts")
                self.assertEqual(
                    shared_locator.require_shared_scripts_dir(Path(d) / "any-skill"),
                    (custom / "scripts").resolve(),
                )
            finally:
                if old is None:
                    os.environ.pop("INVEST_SHARED_HOME", None)
                else:
                    os.environ["INVEST_SHARED_HOME"] = old

    def test_require_raises_readable_error_when_missing(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "nope"
            bad.mkdir()
            old = os.environ.get("INVEST_SHARED_HOME")
            try:
                os.environ["INVEST_SHARED_HOME"] = str(bad)
                with self.assertRaises(RuntimeError) as ctx:
                    shared_locator.require_shared_scripts_dir(Path(d) / "any-skill", "demo-skill")
                msg = str(ctx.exception)
                self.assertIn("INVEST_SHARED_HOME", msg)
                self.assertIn("bundle_io.py", msg)
                self.assertIn("demo-skill", msg)
            finally:
                if old is None:
                    os.environ.pop("INVEST_SHARED_HOME", None)
                else:
                    os.environ["INVEST_SHARED_HOME"] = old

    def test_load_local_module_isolates_alias(self):
        with tempfile.TemporaryDirectory() as d:
            m1 = Path(d) / "a" / "dup.py"
            m2 = Path(d) / "b" / "dup.py"
            m1.parent.mkdir()
            m2.parent.mkdir()
            m1.write_text("TAG = 'A'\n", encoding="utf-8")
            m2.write_text("TAG = 'B'\n", encoding="utf-8")
            mod_a = shared_locator.load_local_module(m1, "_test_hygiene_dup_a")
            mod_b = shared_locator.load_local_module(m2, "_test_hygiene_dup_b")
            self.assertEqual(mod_a.TAG, "A")
            self.assertEqual(mod_b.TAG, "B")


class PathsAndAuditDefaultsTest(unittest.TestCase):
    def test_paths_and_record_audit_metrics_avoid_hardcoded_home_paths(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2]); "
            "import paths, record_audit_metrics; "
            "print(paths.INVEST_TMP); print(paths.IR_MATERIALS); print(paths.FIN_DOWN_DIR); "
            "print(record_audit_metrics.DEFAULT_LEDGER)"
        )
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("INVEST_TMP", "IR_MATERIALS", "FIN_DOWN_DIR", "ACORN_BIN", "INVEST_AUDIT_LEDGER")
        }
        proc = subprocess.run(
            [sys.executable, "-c", code, str(SKILL), str(SCRIPTS)],
            capture_output=True,
            text=True,
            env=clean_env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.strip().splitlines()
        self.assertEqual(len(lines), 4)
        for line in lines:
            self.assertNotIn(".hermes", line)
            self.assertNotIn(".workbuddy", line)
            self.assertNotIn("acorn-mono", line)


class RepoScriptHygieneTest(unittest.TestCase):
    def test_all_non_test_python_scripts_have_no_hardcoded_external_paths(self):
        """所有技能脚本与独立工具脚本中不得写死本机家目录、用户名或外部仓库路径。"""
        hits = []
        for base_name in ("skills", "tools"):
            base = REPO_ROOT / base_name
            if not base.exists():
                continue
            for p in sorted(base.rglob("*.py")):
                if "tests" in p.parts or "__pycache__" in p.parts or ".venv" in p.parts:
                    continue
                rel = p.relative_to(REPO_ROOT)
                pattern = (
                    DATA_PIPELINE_BANNED_PATH_RE
                    if rel.parts[:2] in (("skills", "data-pipeline"), ("skills", "invest-rehearsal"))
                    else BANNED_PATH_RE
                )
                for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                    if pattern.search(line):
                        hits.append(f"{rel}:{i}: {line.strip()}")
        self.assertEqual(hits, [], "\n".join(hits))

    def test_all_skills_declare_valid_semver_version(self):
        """所有技能根目录 SKILL.md 必须声明规范的 YAML frontmatter SemVer version。"""
        skill_dirs = (
            "invest-shared",
            "invest-shared/analysis-principles",
            "earnings-teardown",
            "risk-scan",
            "3r-framework",
            "data-pipeline",
            "invest-rehearsal",
        )
        for rel in skill_dirs:
            skill_md = REPO_ROOT / "skills" / rel / "SKILL.md"
            text = skill_md.read_text(encoding="utf-8")
            parts = text.split("---", 2)
            self.assertGreaterEqual(len(parts), 3, f"{rel}/SKILL.md 缺少 YAML frontmatter")
            self.assertRegex(parts[1], r"(?m)^version:\s*\d+\.\d+\.\d+$", f"{rel}/SKILL.md 缺少合法 SemVer version")


class SharedContractCouplingTest(unittest.TestCase):
    def test_shared_docs_zero_coupling_and_neutral_discovery_clauses(self):
        """invest-shared 契约文档不得耦合具体生产者名，且必须包含中性发现与复用两步快检口径。"""
        skill_md = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        bundle_md = (SKILL / "data-bundle.md").read_text(encoding="utf-8")
        for name, text in (("SKILL.md", skill_md), ("data-bundle.md", bundle_md)):
            self.assertNotIn("data-pipeline", text.lower(), f"{name} 不得出现具体生产者名称")
        for keyword in ("生产者", "meta.as_of", "meta.data_through", "validate_market.py"):
            self.assertIn(keyword, bundle_md, f"data-bundle.md 缺少中性复用契约关键字：{keyword}")

    def test_invest_shared_home_fails_fast_without_sibling_fallback_and_toml_escapes(self):
        """设置无效 INVEST_SHARED_HOME 必须在全仓入口快失败且不静默回退兄弟目录；paths._parse_toml 正确转义并跳过节注释。"""
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "empty_shared"
            bad.mkdir()
            env = dict(os.environ, INVEST_SHARED_HOME=str(bad))
            targets = [
                REPO_ROOT / "skills" / "earnings-teardown" / "scripts" / "lint_report.py",
                REPO_ROOT / "skills" / "earnings-teardown" / "scripts" / "check_paths.py",
                REPO_ROOT / "skills" / "earnings-teardown" / "scripts" / "validate_market.py",
                REPO_ROOT / "skills" / "risk-scan" / "scripts" / "lint_report.py",
                REPO_ROOT / "skills" / "risk-scan" / "scripts" / "check_paths.py",
                REPO_ROOT / "skills" / "risk-scan" / "scripts" / "validate_market.py",
                REPO_ROOT / "skills" / "3r-framework" / "scripts" / "lint_report.py",
                REPO_ROOT / "skills" / "3r-framework" / "scripts" / "check_paths.py",
                REPO_ROOT / "skills" / "3r-framework" / "scripts" / "validate_market.py",
                REPO_ROOT / "skills" / "data-pipeline" / "scripts" / "check_paths.py",
            ]
            for script in targets:
                proc = subprocess.run(
                    [sys.executable, str(script), "--help"],
                    capture_output=True,
                    text=True,
                    env=env,
                )
                combined = proc.stdout + proc.stderr
                self.assertNotEqual(proc.returncode, 0, f"{script} 静默回退了兄弟目录：{combined}")
                self.assertIn("INVEST_SHARED_HOME", combined, f"{script} 报错缺少 INVEST_SHARED_HOME：{combined}")

            dp_shared = REPO_ROOT / "skills" / "data-pipeline" / "scripts" / "builders" / "_shared.py"
            proc_dp = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import importlib.util, sys; "
                        "s = importlib.util.spec_from_file_location('_dp_shared', sys.argv[1]); "
                        "m = importlib.util.module_from_spec(s); s.loader.exec_module(m); "
                        "m.get_shared_scripts_dir()"
                    ),
                    str(dp_shared),
                ],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertNotEqual(proc_dp.returncode, 0, proc_dp.stdout + proc_dp.stderr)
            self.assertIn("INVEST_SHARED_HOME", proc_dp.stdout + proc_dp.stderr)

        sys.path.insert(0, str(SKILL))
        try:
            import paths as shared_paths
        finally:
            sys.path.remove(str(SKILL))

        parsed = shared_paths._parse_toml(
            '[platform.hermes] # inline section comment\n'
            'note = "line1\\nline2\\t\\"q\\"\\\\end # keep"\n'
        )
        self.assertIn("platform", parsed)
        self.assertEqual(parsed["platform"]["hermes"]["note"], 'line1\nline2\t"q"\\end # keep')

