#!/usr/bin/env python3
"""Review 材料不得包含凭据原文，也不应塞二进制内容。

2026-12-05 实测：`_git_diff` 会把误提交的私钥整段写进 review 文档，
而 review 文档会入库、会被送给 LLM 审查 —— 这是一条真实的泄露路径，
不是"省时间"问题。同时 `--binary` 会把二进制编码进材料，体积大且无法阅读。

刻意**不排除**测试文件：测试本身的假绿要靠 review 发现
（2026-12-05 刚踩过 TemporaryDirectory 被回收导致测试静默通过）。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import generate_review as gr  # noqa: E402


def _repo() -> str:
    root = tempfile.mkdtemp()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    Path(root, "app").mkdir()
    Path(root, "app", "main.py").write_text("x = 1\n", encoding="utf-8")
    Path(root, "id_rsa").write_text(
        "-----BEGIN OPENSSH PRIVATE KEY-----\nLEAKME\n", encoding="utf-8"
    )
    Path(root, ".env").write_text("TOKEN=supersecret\n", encoding="utf-8")
    Path(root, "package-lock.json").write_text('{"v":1}\n', encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base", "--no-verify")
    # 制造改动
    Path(root, "app", "main.py").write_text("x = 2\n", encoding="utf-8")
    Path(root, "id_rsa").write_text(
        "-----BEGIN OPENSSH PRIVATE KEY-----\nLEAKME2\n", encoding="utf-8"
    )
    Path(root, ".env").write_text("TOKEN=rotated\n", encoding="utf-8")
    Path(root, "package-lock.json").write_text('{"v":2}\n', encoding="utf-8")
    return root


def _git(root: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", root, *args], capture_output=True, text=True, timeout=20
    )


class SensitiveExclusionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = _repo()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))

    def test_private_key_never_reaches_material(self) -> None:
        diff, report = gr._git_diff(self.root)
        self.assertNotIn("PRIVATE KEY", diff, "私钥原文进了 review 材料")
        self.assertNotIn("LEAKME2", diff)
        self.assertIn("id_rsa", report.get("sensitive", []))

    def test_env_and_lockfile_excluded(self) -> None:
        diff, _ = gr._git_diff(self.root)
        self.assertNotIn("supersecret", diff)
        self.assertNotIn("rotated", diff)
        self.assertNotIn("package-lock.json", diff)

    def test_normal_code_still_included(self) -> None:
        diff, _ = gr._git_diff(self.root)
        self.assertIn("app/main.py", diff, "普通代码被误排除了")
        self.assertIn("x = 2", diff)

    def test_sensitive_path_predicate(self) -> None:
        for name in ("id_rsa", "a/b/id_rsa", "k.pem", "a/.ssh/id_rsa",
                     ".env", "a/.env.local", "go.sum"):
            self.assertTrue(gr._is_sensitive_path(name), name)
        for name in ("app/main.py", "README.md", "tests/test_x.py", "src/env.py"):
            self.assertFalse(gr._is_sensitive_path(name), name)

    def test_test_files_are_not_excluded(self) -> None:
        """测试文件必须留在材料里 —— 它们的假绿要靠 review 发现。"""
        self.assertFalse(gr._is_sensitive_path("tests/test_foo.py"))
        self.assertFalse(gr._is_sensitive_path("src/__tests__/a.test.ts"))

    def test_binary_shows_summary_not_payload(self) -> None:
        Path(self.root, "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x01\x02")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "png", "--no-verify")
        Path(self.root, "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe")
        diff, _ = gr._git_diff(self.root)
        self.assertIn("Binary files", diff, "二进制应显示一行摘要")
        self.assertNotIn("GIT binary patch", diff, "--binary 不该再用")

    def test_scope_filter_still_works(self) -> None:
        Path(self.root, "other").mkdir()
        Path(self.root, "other", "x.py").write_text("y = 1\n", encoding="utf-8")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "other", "--no-verify")
        Path(self.root, "other", "x.py").write_text("y = 2\n", encoding="utf-8")
        diff, report = gr._git_diff(self.root, scope=["app"])
        self.assertNotIn("other/x.py", diff)
        self.assertIn("other/x.py", report.get("excluded", []))


if __name__ == "__main__":
    unittest.main()
