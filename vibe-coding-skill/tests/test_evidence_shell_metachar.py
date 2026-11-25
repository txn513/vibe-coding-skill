#!/usr/bin/env python3
from __future__ import annotations
"""S3 (2026-11-17): reject bare shell metacharacters in --command.

``--command`` runs with shell=False. A token list like

    --command rm -rf out && pytest

hands ``rm`` the extra arguments ``&&`` and ``pytest``; it can exit 0 with
no output and the evidence records a fake pass. Only EXACT metachar tokens
are rejected — ``bash -c 'cd x && pytest'`` keeps them inside one token and
stays legitimate (that is the documented correct usage).

Locked here:
  1. bare ``&&`` / ``;`` are flagged
  2. quoted compound inside ``bash -c`` is not flagged
  3. CLI exits 2 with a copy-pasteable fix (not a traceback)
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import record_evidence  # noqa: E402

SCRIPT = SCRIPTS / "record_evidence.py"


class ShellMetacharDetectionTests(unittest.TestCase):
    def test_bare_and_is_flagged(self) -> None:
        got = record_evidence.shell_metachar_tokens(
            ["rm", "-rf", "out", "&&", "pytest", "-q"]
        )
        self.assertEqual(got, ["&&"])

    def test_bare_semicolon_and_pipe_flagged(self) -> None:
        self.assertEqual(
            record_evidence.shell_metachar_tokens(["pytest", ";", "echo"]), [";"]
        )
        self.assertEqual(
            record_evidence.shell_metachar_tokens(["cat", "a", "|", "grep", "x"]), ["|"]
        )

    def test_bash_c_compound_is_allowed(self) -> None:
        got = record_evidence.shell_metachar_tokens(
            ["bash", "-c", "cd backend && pytest -q"]
        )
        self.assertEqual(got, [])

    def test_single_quoted_whole_command_is_allowed_here(self) -> None:
        """It is one token; it fails later with FileNotFoundError, not here."""
        got = record_evidence.shell_metachar_tokens(["cd /tmp && echo HI"])
        self.assertEqual(got, [])

    def test_token_containing_metachar_is_allowed(self) -> None:
        got = record_evidence.shell_metachar_tokens(["awk", "-F;", "file"])
        self.assertEqual(got, [])


class CliRejectionTests(unittest.TestCase):
    def _run(self, argv: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *argv],
            capture_output=True, text=True, check=False,
        )

    def test_bare_and_exits_2_with_fix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run([
                tmp, "demo", "verify", "passed", "7 passed",
                "--no-configured",
                "--command", "rm", "-rf", "out", "&&", "pytest", "-q",
            ])
        self.assertEqual(result.returncode, 2)
        combined = result.stdout + result.stderr
        self.assertIn("shell 复合命令", combined)
        self.assertIn("bash -c", combined)
        self.assertNotIn("Traceback", combined)

    def test_bash_c_form_passes_the_parser(self) -> None:
        """No metachar rejection for the documented form.

        It proceeds to the spec lookup and stops there (demo spec missing),
        which is far enough to prove the argv gate let it through.
        """
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run([
                tmp, "demo", "verify", "passed", "7 passed",
                "--no-configured", "--no-execute",
                "--command", "bash", "-c", "true",
            ])
        combined = result.stdout + result.stderr
        self.assertNotIn("shell 复合命令", combined)


class VibeSubcommandRejectionTests(unittest.TestCase):
    """2026-11-25: 守卫原本只装在 record_evidence.py 的**独立 CLI main** 里，
    `vibe evidence` 子命令（**主入口**）完全绕过 → 真实事故：

        vibe evidence . <spec> verify failed "旧代码 6 条全红" \
          --command "git worktree add X && cd backend && pytest"

    `&&` 变成 `git worktree add` 的普通参数 → git 打用法提示、exit 129、
    零业务输出 —— 却写成了「6 条全红」的证词（假绿）。

    这组用例锁的是**主入口**也必须拒（R-D-160：机制存在 ≠ 主路径调用）。
    """

    VIBE = SCRIPTS / "vibe.py"

    def _run(self, argv: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(self.VIBE), *argv],
            capture_output=True, text=True, check=False,
        )

    def test_bare_and_rejected_on_main_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run([
                "evidence", tmp, "demo", "verify", "passed", "7 passed",
                "--no-configured",
                "--command", "git status && echo done",
            ])
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        combined = result.stdout + result.stderr
        self.assertIn("shell 复合命令", combined)

    def test_bash_c_compound_allowed_on_main_entry(self) -> None:
        """🔴 2026-11-25 回归：官方**推荐**的写法必须放行。

        第一版修复用 `shlex.split(" ".join(args.exec_command))` → 把
        `bash -c "cd backend && ..."` 的引号剥掉 → 裸 `&&` → **把推荐写法也拦了**。
        正确：先看原始 token（REMAINDER 保留引号），干净就用它。
        """
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run([
                "evidence", tmp, "demo", "verify", "passed", "7 passed",
                "--no-configured",
                "--command", "bash", "-c", "echo hello",
            ])
        combined = result.stdout + result.stderr
        self.assertNotIn(
            "shell 复合命令", combined,
            "bash -c 形式是官方推荐写法，不应被拦（回归：第一版修复把它误拦了）",
        )

    def test_bash_c_allowed_on_main_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run([
                "evidence", tmp, "demo", "verify", "passed", "7 passed",
                "--no-configured",
                "--command", "bash", "-c", "true",
            ])
        combined = result.stdout + result.stderr
        self.assertNotIn("shell 复合命令", combined)


if __name__ == "__main__":
    unittest.main()
