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


if __name__ == "__main__":
    unittest.main()
