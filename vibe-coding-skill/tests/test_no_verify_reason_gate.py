#!/usr/bin/env python3
"""空理由 `--no-verify` 不再是隐形逃生舱（2026-12-04）。

量的漏检：skill 仓库 40 条 `--no-verify` 里 9 条空理由，而 SKILL.md 明写
「Every --no-verify usage must carry a reason」。原先 bare form 明确被允许
（commit.py 注释 "remains valid for backward compat"），只发 advisory。

边界（避免过度拦截）：
  · 运行时代码 + 空理由 → rc 13（硬拦）
  · 运行时代码 + 有理由 → 放行（理由写进 Vibe-Commit trailer）
  · docs/config/测试 + 空理由 → 放行（向后兼容，快道已覆盖这类省时需求）

**通过 CLI 入口测**（`commit.run`），不直接调判定函数 —— 2026-12-04 一天里
`--all`×2 / `--since-last` / 裸解释器全是「函数对了、入口没接线」，
这次不能重蹈覆辙。
"""
from __future__ import annotations

import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import commit  # noqa: E402


class _Repo(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self._git("init", "-q", "-b", "main")
        self._git("config", "user.email", "t@e.com")
        self._git("config", "user.name", "t")
        (Path(self.root) / "code.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        (Path(self.root) / "notes.md").write_text("# notes\n", encoding="utf-8")
        self._git("add", "-A")
        self._git("commit", "-qm", "base", "--no-verify")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _git(self, *args: str) -> str:
        p = subprocess.run(["git", "-C", self.root, *args], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def _run_commit(self, *args: str) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = commit.run([self.root, "--no-verify", *args])
        return rc, buf.getvalue()


class NoVerifyReasonTests(_Repo):
    def test_runtime_code_without_reason_is_blocked(self) -> None:
        (Path(self.root) / "code.py").write_text("def f():\n    return 2\n", encoding="utf-8")
        self._git("add", "code.py")
        rc, out = self._run_commit("-m", "change code")
        self.assertEqual(rc, 13, out)
        self.assertIn("必须带理由", out)
        self.assertIn("code.py", out)
        self.assertIn("commit_no_verify_reason_reject", out)

    def test_runtime_code_with_reason_is_allowed(self) -> None:
        (Path(self.root) / "code.py").write_text("def f():\n    return 2\n", encoding="utf-8")
        self._git("add", "code.py")
        rc, out = self._run_commit("P1 热修: 服务 500", "-m", "change code")
        self.assertEqual(rc, 0, out)
        body = self._git("log", "-1", "--format=%B")
        self.assertIn("no-verify: P1 热修", body)

    def test_docs_only_without_reason_stays_compatible(self) -> None:
        (Path(self.root) / "notes.md").write_text("# notes v2\n", encoding="utf-8")
        self._git("add", "notes.md")
        rc, out = self._run_commit("-m", "docs only")
        self.assertEqual(rc, 0, out)

    def test_unstaged_runtime_change_also_blocked(self) -> None:
        """没 add 也要挡 —— `_gate_changed_files` 会回退到 worktree diff。"""
        (Path(self.root) / "code.py").write_text("def f():\n    return 3\n", encoding="utf-8")
        rc, out = self._run_commit("-m", "forgot to stage")
        self.assertEqual(rc, 13, out)

    def test_reason_that_looks_like_flag_is_not_swallowed(self) -> None:
        """解析边界：`--no-verify` 后紧跟 flag 不得被吃成理由。"""
        cleaned, state = commit._parse_manual_argv(["--no-verify", "-m", "x"])
        self.assertEqual(state.get("no_verify_reason"), "")
        self.assertIn("-m", cleaned)


if __name__ == "__main__":
    unittest.main()
