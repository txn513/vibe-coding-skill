#!/usr/bin/env python3
from __future__ import annotations
"""Regression tests for skill-upgrade-candidate-20261111-proj (2026-11-11).

The proposal claimed `--command` was recorded but never executed. Review
proved the opposite: record_evidence has TWO execution blocks (an
independent configured-commands block added 2026-07-22 04:32 and the main
`if commands:` block), and the main block already executes every command
including `--command`. The real bug was the independent block: after a
same-day follow-up (12:03) taught the main block to capture
execute_outputs, the independent block became a pure duplicate — every
configured command ran TWICE per verify record.

Fix: removed the independent block; the main block is now the only
execution path, and its captured output always carries an explicit
`[exit=...]` marker.

These tests lock the post-fix behavior:
  1. configured commands execute exactly once (runs.txt sentinel)
  2. --command is really executed (SPEC_AC sentinel appears in evidence)
  3. captured output carries the [exit=0] marker
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

from record_evidence import record_evidence  # noqa: E402


SPEC_MD = """# demo

> 状态: draft

**AC1**: 某个可验证行为。
"""


class EvidenceSingleExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        specs = os.path.join(self.root, ".agents", "specs")
        os.makedirs(specs, exist_ok=True)
        with open(os.path.join(specs, "demo.md"), "w", encoding="utf-8") as f:
            f.write(SPEC_MD)
        # Configured verify command: append a sentinel line to runs.txt
        # (execution counter) and print its own marker.
        workflow_path = os.path.join(self.root, ".agents", "workflow.json")
        with open(workflow_path, "w", encoding="utf-8") as f:
            f.write(
                '{"commands": {"verify": '
                '["bash -c \'echo CFG_ONCE >> runs.txt && echo CFG_OUT\'"]}}'
            )
        # git_snapshot tolerates non-repos, but a repo keeps output tidy.
        subprocess.run(
            ["git", "init", "-q"], cwd=self.root, capture_output=True
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _evidence_path(self) -> str:
        return os.path.join(
            self.root, ".agents", "evidence", "demo", "verify.md"
        )

    def _runs_count(self) -> int:
        runs = os.path.join(self.root, "runs.txt")
        if not os.path.exists(runs):
            return 0
        with open(runs, encoding="utf-8") as f:
            return sum(1 for line in f if line.strip() == "CFG_ONCE")

    def _auto_section(self, content: str) -> str:
        """Return the "## 自动执行输出" section (up to the next section)."""
        start = content.find("## 自动执行输出")
        if start < 0:
            return ""
        nxt = content.find("\n## ", start + 5)
        return content[start:nxt if nxt >= 0 else len(content)]

    # ---------- 1. configured command must run exactly once ----------

    def test_configured_command_runs_exactly_once(self) -> None:
        record_evidence(
            self.root, "demo", "verify", "passed",
            "AC1 sentinel test", configured=True,
        )
        self.assertEqual(
            self._runs_count(), 1,
            "configured verify command must execute exactly once "
            "(pre-fix it ran twice: duplicate execution block)",
        )
        with open(self._evidence_path(), encoding="utf-8") as f:
            content = f.read()
        # The auto-execute section must hold the command output exactly
        # once (pre-fix it held two copies — duplicate execution block).
        # CFG_OUT also appears on the "$ ..." command line itself, so
        # count only the standalone output line.
        auto = self._auto_section(content)
        self.assertEqual(
            auto.count("\nCFG_OUT\n"), 1,
            "configured command output must appear once in the "
            "auto-execute section, not duplicated",
        )
        self.assertEqual(
            auto.count("$ bash"), 1,
            "the configured command must be listed once in the "
            "auto-execute section",
        )

    # ---------- 2. --command must be really executed ----------

    def test_command_only_is_executed(self) -> None:
        record_evidence(
            self.root, "demo", "verify", "passed",
            "AC1 command-only test",
            command=["echo", "SPEC_AC_CMD"], execute=True,
        )
        with open(self._evidence_path(), encoding="utf-8") as f:
            content = f.read()
        self.assertIn("SPEC_AC_CMD", content)
        # Digest present for the custom command.
        self.assertNotIn("Command-Digests: N/A", content)
        self.assertEqual(self._runs_count(), 0)

    def test_configured_and_command_together(self) -> None:
        record_evidence(
            self.root, "demo", "verify", "passed",
            "AC1 combined test", configured=True,
            command=["echo", "SPEC_AC_CMD"],
        )
        with open(self._evidence_path(), encoding="utf-8") as f:
            content = f.read()
        self.assertEqual(
            self._runs_count(), 1,
            "adding --command must not re-execute configured commands",
        )
        self.assertIn("SPEC_AC_CMD", content)
        self.assertEqual(self._auto_section(content).count("\nCFG_OUT\n"), 1)
        self.assertEqual(self._auto_section(content).count("$ bash"), 1)
        self.assertEqual(self._auto_section(content).count("$ echo"), 1)
        # Both digests recorded (merge, not overwrite).
        self.assertNotIn("Command-Digests: N/A", content)

    # ---------- 3. explicit exit marker on captured output ----------

    def test_exit_marker_present(self) -> None:
        record_evidence(
            self.root, "demo", "verify", "passed",
            "AC1 exit marker test", configured=True,
        )
        with open(self._evidence_path(), encoding="utf-8") as f:
            content = f.read()
        self.assertIn(
            "[exit=0]", content,
            "captured output must carry an explicit exit marker",
        )

    def test_nonzero_exit_keeps_result_failed(self) -> None:
        workflow_path = os.path.join(self.root, ".agents", "workflow.json")
        with open(workflow_path, "w", encoding="utf-8") as f:
            f.write('{"commands": {"verify": ["/usr/bin/false"]}}')
        record_evidence(
            self.root, "demo", "verify", "passed",
            "AC1 failure override test", configured=True,
        )
        with open(self._evidence_path(), encoding="utf-8") as f:
            content = f.read()
        # Declared passed but command exited 1 -> result overridden to failed,
        # and the explicit [exit=1] marker is recorded.
        self.assertIn("[exit=1]", content)
        self.assertIn("| 结果: failed", content)

    # ---------- 4. un-runnable compound command: no crash, no false green ----------

    def test_compound_command_records_failed_with_hint_not_crash(self) -> None:
        """EVIDENCE-COMMAND-ATOMIC (revised): `--command "cd x && cmd"` used to
        raise a bare FileNotFoundError traceback. It must instead record a
        truthful `failed` evidence with an actionable bash -c hint — never a
        false `passed`, never an uncaught crash (R-D-164/166 fail-closed).
        """
        record_evidence(
            self.root, "demo", "verify", "passed",
            "AC1 compound command test",
            command=["cd /tmp && echo HI"], configured=False,
        )
        with open(self._evidence_path(), encoding="utf-8") as f:
            content = f.read()
        self.assertIn("[exit=not-run]", content)
        self.assertIn("| 结果: failed", content)
        self.assertIn("bash -c", content)
        self.assertIn("命令无法执行", content)
        self.assertNotIn("| 结果: passed", content)


if __name__ == "__main__":
    unittest.main()
