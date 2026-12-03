"""Doctor must remind the project to wire the trivial lane (2026-12-03).

`--trivial-kind` only bypasses the SKILL's spec gate. A project-owned pre-commit
hook that enforces "business code needs a matching spec" keeps blocking it
unless it accepts the `Trivial-Kind:` trailer. Without a trigger, that wiring is
forgotten and the lane silently dies — this check is the trigger.

Narrow by design: only fires when the hook exists, mentions spec enforcement,
and does not already mention Trivial-Kind. Deleting the check turns
`test_warns_when_hook_does_not_recognise_trailer` red.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import doctor_project  # noqa: E402


class TrivialLaneWiringTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        subprocess.run(["git", "init", "-q"], cwd=self.root, capture_output=True)
        (Path(self.root) / ".git" / "hooks").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _hook(self, body: str) -> None:
        path = Path(self.root) / ".git" / "hooks" / "pre-commit"
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)

    def _warnings(self) -> list[str]:
        warnings: list[str] = []
        doctor_project._check_trivial_lane_hook_wiring(self.root, warnings)
        return warnings

    def test_warns_when_hook_does_not_recognise_trailer(self) -> None:
        self._hook(
            "#!/bin/sh\n"
            "# 业务代码 + 无匹配 spec -> exit 1\n"
            "grep -q 'spec:' \"$1\" || exit 1\n"
        )
        warnings = self._warnings()
        self.assertEqual(len(warnings), 1)
        self.assertIn("Trivial-Kind", warnings[0])

    def test_silent_when_hook_already_wired(self) -> None:
        self._hook(
            "#!/bin/sh\n"
            "# spec gate, but honours the trivial lane\n"
            "grep -q 'Trivial-Kind:' \"$1\" && exit 0\n"
            "grep -q 'spec:' \"$1\" || exit 1\n"
        )
        self.assertEqual(self._warnings(), [])

    def test_silent_when_no_hook(self) -> None:
        self.assertEqual(self._warnings(), [])

    def test_silent_when_hook_is_not_a_spec_gate(self) -> None:
        self._hook("#!/bin/sh\necho linting\n")
        self.assertEqual(self._warnings(), [])


class CommitPreflightWarningTests(unittest.TestCase):
    """The warning must also appear at the moment the lane is used."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        subprocess.run(["git", "init", "-q"], cwd=self.root, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=self.root)
        subprocess.run(["git", "config", "user.name", "t"], cwd=self.root)
        (Path(self.root) / ".git" / "hooks").mkdir(parents=True, exist_ok=True)
        Path(self.root, "AGENTS.md").write_text("init\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=self.root, capture_output=True)
        subprocess.run(
            ["git", "commit", "-qm", "init"], cwd=self.root, capture_output=True
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_warning_printed_before_handoff(self) -> None:
        import io
        from contextlib import redirect_stdout

        import commit as commit_mod

        hook = Path(self.root) / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\ngrep -q 'spec:' \"$1\" || exit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        Path(self.root, "AGENTS.md").write_text("changed\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=self.root, capture_output=True)

        buffer = io.StringIO()
        with redirect_stdout(buffer):
            commit_mod.commit(
                self.root, ["-m", "docs: x"], trivial_kind="docs", reviewed=True,
                review_summary="AGENTS.md: L1 tweak",
            )
        out = buffer.getvalue()
        self.assertIn("commit_trivial_hook_mismatch", out)
        self.assertIn("Trivial-Kind", out)


if __name__ == "__main__":
    unittest.main()


class CommitMsgHookVersionTests(unittest.TestCase):
    """2026-12-03: a stale or missing commit-msg hook was invisible.

    Found live on a real project: `.git/hooks/commit-msg.vibe` was a 2026-11-09
    v1 template with no marker — a silently stale guard.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        subprocess.run(["git", "init", "-q"], cwd=self.root, capture_output=True)
        (Path(self.root) / ".agents" / "specs").mkdir(parents=True)
        (Path(self.root) / ".git" / "hooks").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _warnings(self) -> list[str]:
        warnings: list[str] = []
        doctor_project._check_commit_msg_hook(self.root, warnings)
        return warnings

    def test_warns_when_hook_missing(self) -> None:
        warnings = self._warnings()
        self.assertEqual(len(warnings), 1)
        self.assertIn("未安装", warnings[0])

    def test_warns_when_hook_is_an_old_template(self) -> None:
        (Path(self.root) / ".git" / "hooks" / "commit-msg.vibe").write_text(
            "#!/bin/sh\n# Vibe Coding commit-msg hook\ngrep Vibe-Commit: \"$1\"\n",
            encoding="utf-8",
        )
        warnings = self._warnings()
        self.assertEqual(len(warnings), 1)
        self.assertIn("旧版", warnings[0])
        self.assertIn("commit-msg.vibe", warnings[0])

    def test_silent_when_hook_is_current(self) -> None:
        from install_precommit_hook import HOOK_MARKER

        (Path(self.root) / ".git" / "hooks" / "commit-msg").write_text(
            f"#!/bin/sh\n{HOOK_MARKER}\nVibe-Commit:\n", encoding="utf-8"
        )
        self.assertEqual(self._warnings(), [])

    def test_silent_for_user_authored_hook(self) -> None:
        (Path(self.root) / ".git" / "hooks" / "commit-msg").write_text(
            "#!/bin/sh\necho my own hook\n", encoding="utf-8"
        )
        self.assertEqual(self._warnings(), [])

    def test_silent_when_project_does_not_use_specs(self) -> None:
        import shutil

        shutil.rmtree(Path(self.root) / ".agents" / "specs")
        self.assertEqual(self._warnings(), [])
