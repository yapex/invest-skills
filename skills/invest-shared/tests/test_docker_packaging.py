"""Turnkey Docker 打包文件、入口脚本与双 venv 隔离静态契约测试（纯标准库，Python 3.10+ 兼容）。"""
import os
import re
import stat
import subprocess
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SKILL_DIR.parents[1]

BANNED_ASSET_RE = re.compile(
    r"~/|/Users/|/home/|yapex-skills|acorn-mono|ob-wiki|\.hermes|\.workbuddy"
)


class DockerPackagingTest(unittest.TestCase):
    def test_docker_files_exist_and_scripts_executable(self):
        required = (
            "Dockerfile",
            ".dockerignore",
            "docker-compose.yml",
            ".env.example",
            "docker/entrypoint.sh",
            "invest-docker",
            ".github/workflows/docker.yml",
        )
        for rel in required:
            p = REPO_ROOT / rel
            self.assertTrue(p.is_file(), f"缺少 Docker 交付文件: {rel}")

        for exe_rel in ("docker/entrypoint.sh", "invest-docker"):
            mode = (REPO_ROOT / exe_rel).stat().st_mode
            self.assertTrue(mode & stat.S_IXUSR, f"脚本缺少可执行权限 (+x): {exe_rel}")

    def test_shell_scripts_syntax_and_help(self):
        for rel in ("docker/entrypoint.sh", "invest-docker"):
            proc = subprocess.run(
                ["bash", "-n", str(REPO_ROOT / rel)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"{rel} 语法错误: {proc.stderr}")

        help_proc = subprocess.run(
            [str(REPO_ROOT / "invest-docker"), "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(help_proc.returncode, 0, help_proc.stderr)
        for cmd in ("build-image", "doctor", "prepare", "validate", "render-charts", "lint", "test"):
            self.assertIn(cmd, help_proc.stdout, f"invest-docker --help 缺少子命令说明: {cmd}")

    def test_dockerfile_preserves_dual_venv_and_westock_isolation(self):
        dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("/opt/venvs/core", dockerfile)
        self.assertIn("/opt/venvs/pipeline", dockerfile)
        self.assertIn("westock-data-skillhub@1.0.5", dockerfile)
        self.assertIn("WESTOCK_CMD=", dockerfile)
        self.assertIn("fonts-wqy-zenhei", dockerfile)
        self.assertIn("pyproject.toml", dockerfile)
        self.assertIn("uv.lock", dockerfile)

        # Ensure /opt/venvs/core install block only installs whitelist packages, not pipeline packages
        core_section = dockerfile.split("# Venv 1:", 1)[1].split("# Venv 2:", 1)[0]
        for forbidden in ("httpx", "pymupdf", "html2text", "zhconv", "pyyaml"):
            self.assertNotIn(forbidden, core_section.lower(), f"core venv 不得包含 {forbidden}")

    def test_docker_assets_have_no_hardcoded_host_paths_or_secrets(self):
        targets = (
            "Dockerfile",
            ".dockerignore",
            "docker-compose.yml",
            ".env.example",
            "docker/entrypoint.sh",
            "invest-docker",
            ".github/workflows/docker.yml",
        )
        hits = []
        for rel in targets:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), 1):
                if BANNED_ASSET_RE.search(line):
                    hits.append(f"{rel}:{lineno}: {line.strip()}")
        self.assertEqual(hits, [], "\n".join(hits))

    def test_entrypoint_test_covers_valuation_skill(self):
        ep = (REPO_ROOT / "docker/entrypoint.sh").read_text(encoding="utf-8")
        self.assertIn("/app/skills/valuation", ep)
        self.assertIn("for s in valuation ", ep)

    def test_dockerfile_dual_track_mirror_preserves_locked_and_hashes(self):
        dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        pipeline_section = dockerfile.split("# Venv 2:", 1)[1].split("COPY . /app", 1)[0]
        self.assertIn("uv sync --project /app/skills/data-pipeline", pipeline_section)
        self.assertIn("--locked", pipeline_section)
        self.assertIn("uv export --project /app/skills/data-pipeline --frozen --no-emit-project", pipeline_section)
        self.assertIn("--require-hashes", pipeline_section)
        self.assertIn('--default-index "$IDX"', pipeline_section)
