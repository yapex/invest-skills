"""check_env.py 的离线单测（纯标准库）。

跑法: cd <repo> && python3 -m unittest discover -s skills/invest-shared/tests -v
或:   uv run --python 3.10 --isolated python -m unittest discover -s skills/invest-shared/tests -q
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_env.py"

CLEAN = """import json
import os
from pathlib import Path


def main():
    return json.dumps({"ok": True}), Path(".").name


if __name__ == "__main__":
    main()
"""

# 可选依赖：try 体内 import，handler 捕获 ImportError 并降级 → 只报 OPTIONAL。
OPTIONAL_OK = """def to_local(s):
    try:
        from yaml import safe_load
        return safe_load(s)
    except ImportError:
        return s
"""

# 假降级：try 体内 import，但 handler 不捕获 ImportError → 仍判违规。
OPTIONAL_FAKE = """def to_local(s):
    try:
        from yaml import safe_load
        return safe_load(s)
    except ValueError:
        return s
"""


def run_checker(root, extra_args=()):
    """在给定的根目录上跑一遍 check_env.py，返回 CompletedProcess（stdout/stderr 都用 UTF-8）。"""
    return subprocess.run(
        [sys.executable, str(SCRIPT), *extra_args, str(root)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


class CheckEnvTest(unittest.TestCase):
    def test_clean_sample_exits_zero(self):
        """干净样例（标准库 + 仓内本地模块）→ exit 0，汇总行 0 违规 0 可选。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
            (root / "main.py").write_text(CLEAN + "import helper\n", encoding="utf-8")
            proc = run_checker(root)
            out = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, out)
            self.assertIn("scanned 2 files, 0 violations, 0 optional", proc.stdout, out)

    def test_non_whitelisted_import_fails(self):
        """顶层 import yaml（无 try 包裹）→ exit 1，输出点名文件、行号与模块名。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.py").write_text("import json\nimport yaml\n", encoding="utf-8")
            proc = run_checker(root)
            out = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 1, out)
            self.assertIn("bad.py:2 ", proc.stdout, out)
            self.assertIn("yaml", proc.stdout, out)
            self.assertIn("non-whitelisted", proc.stdout, out)

    def test_python311_usage_fails(self):
        """注入 3.11+ 才有的 TOML 模块导入 → exit 1，输出含 `3.11`。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "future.py").write_text("import json\nimport tomllib\n", encoding="utf-8")
            proc = run_checker(root)
            out = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 1, out)
            self.assertIn("3.11", proc.stdout, out)
            self.assertIn("future.py:2 ", proc.stdout, out)
            self.assertIn("1 violations", proc.stdout, out)

    def test_optional_import_with_importerror_handler_passes(self):
        """try 体内 import yaml + except ImportError 降级 → exit 0，只报一行 OPTIONAL。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "opt.py").write_text(OPTIONAL_OK, encoding="utf-8")
            proc = run_checker(root)
            out = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, out)
            self.assertIn("opt.py:3 OPTIONAL yaml", proc.stdout, out)
            self.assertIn("scanned 1 files, 0 violations, 1 optional", proc.stdout, out)
            self.assertNotIn("fake-fallback", proc.stdout, out)

    def test_try_without_importerror_handler_still_fails(self):
        """try 体内 import yaml 但 except ValueError → 假降级，exit 1。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "fake.py").write_text(OPTIONAL_FAKE, encoding="utf-8")
            proc = run_checker(root)
            out = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 1, out)
            self.assertIn("fake.py:3 ", proc.stdout, out)
            self.assertIn("yaml", proc.stdout, out)
            self.assertIn("fake-fallback", proc.stdout, out)
            self.assertIn("1 violations, 0 optional", proc.stdout, out)

    def test_local_uv_skill_with_pyproject_skipped_unless_include_local(self):
        """skills/<local>/ 含 pyproject.toml 时默认跳过，普通目录及 --include-local 照常抓违规。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_skill = root / "skills" / "local-producer"
            (local_skill / "scripts").mkdir(parents=True)
            (local_skill / "pyproject.toml").write_text("[project]\nname = 'local-producer'\n", encoding="utf-8")
            (local_skill / "scripts" / "fetch.py").write_text("import httpx\n", encoding="utf-8")

            sandbox_skill = root / "skills" / "sandbox-skill"
            (sandbox_skill / "scripts").mkdir(parents=True)
            (sandbox_skill / "scripts" / "clean.py").write_text(CLEAN, encoding="utf-8")

            # 默认跳过含 pyproject.toml 的 local-producer，只扫 sandbox-skill
            proc = run_checker(root)
            out = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, out)
            self.assertIn("scanned 1 files, 0 violations, 0 optional", proc.stdout, out)

            # --include-local 强制包含 local-producer，抓出 httpx 违规
            proc_inc = run_checker(root, extra_args=("--include-local",))
            out_inc = proc_inc.stdout + proc_inc.stderr
            self.assertEqual(proc_inc.returncode, 1, out_inc)
            self.assertIn("skills/local-producer/scripts/fetch.py:1 non-whitelisted httpx", proc_inc.stdout, out_inc)

            # 普通目录（无 pyproject.toml）同样照常抓违规
            (sandbox_skill / "scripts" / "bad.py").write_text("import yaml\n", encoding="utf-8")
            proc_bad = run_checker(root)
            out_bad = proc_bad.stdout + proc_bad.stderr
            self.assertEqual(proc_bad.returncode, 1, out_bad)
            self.assertIn("skills/sandbox-skill/scripts/bad.py:1 non-whitelisted yaml", proc_bad.stdout, out_bad)

    def test_python311_from_imports_fail(self):
        """from-import 引入 Python 3.11+ 符号也必须判 3.11+ 违规（且同行不重复计数）。"""
        cases = (
            "from datetime import UTC\n",
            "from typing import Self\n",
            "from enum import " + "Str" + "Enum\n",
            "from asyncio import " + "Task" + "Group\n",
            "from hashlib import file_digest\n",
            "from contextlib import chdir\n",
        )
        for src in cases:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "bad311.py").write_text(src, encoding="utf-8")
                proc = run_checker(root)
                out = proc.stdout + proc.stderr
                self.assertEqual(proc.returncode, 1, f"{src!r}: {out}")
                self.assertIn("3.11+", proc.stdout, f"{src!r}: {out}")
                self.assertIn("bad311.py:1 ", proc.stdout, f"{src!r}: {out}")
                self.assertIn("1 violations", proc.stdout, f"{src!r}: {out}")



if __name__ == "__main__":
    unittest.main()
