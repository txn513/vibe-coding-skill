"""rules_triage must see the PROJECT's own gate scripts (2026-12-03).

`--apply` moves "experience hint" files into `rules/references/`, i.e. out of the
always-read set. The classifier only scanned the skill's `scripts/`, so a rule
enforced by the project's own `check_*.py` looked unreferenced.

Measured on a real project before the fix: 3 of 12 hint files were cited by
project scripts — including `workflow-enforcement.md`, which holds the
"no in-progress spec, no business code" rule. `--apply` would have demoted it.

Deleting the project-script scan turns `test_project_script_reference_counts`
red.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import rules_triage  # noqa: E402


class ProjectScriptScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        (Path(self.root) / ".agents" / "rules").mkdir(parents=True)
        (Path(self.root) / "scripts").mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _rule(self, name: str, body: str) -> None:
        (Path(self.root) / ".agents" / "rules" / name).write_text(
            body, encoding="utf-8"
        )

    def _script(self, name: str, body: str) -> None:
        (Path(self.root) / "scripts" / name).write_text(body, encoding="utf-8")

    def test_project_script_reference_counts(self) -> None:
        """REVERSE PROBE: without the project scan this file is a 'hint'."""
        self._rule("workflow-enforcement.md", "# 铁律\n\nR-D-13 改代码前必须有 spec\n")
        self._script("check_spec.py", "# enforces R-D-13\nraise SystemExit(1)\n")

        inv = rules_triage.inventory(self.root)
        names = [e["file"] for e in inv["keep"] + inv["mixed"]]
        self.assertIn("workflow-enforcement.md", names)
        self.assertNotIn(
            "workflow-enforcement.md", [e["file"] for e in inv["hints"]]
        )

    def test_shell_scripts_are_scanned_too(self) -> None:
        self._rule("baseline.md", "R-D-140 红线基线\n")
        self._script("guard.sh", 'echo "R-D-140"\n')

        inv = rules_triage.inventory(self.root)
        self.assertNotIn("baseline.md", [e["file"] for e in inv["hints"]])

    def test_unreferenced_rule_is_still_a_hint(self) -> None:
        """No over-keep: a rule nobody references must still be demotable."""
        self._rule("orphan.md", "R-D-999 没人引用的经验\n")
        self._script("check.py", "print('unrelated')\n")

        inv = rules_triage.inventory(self.root)
        self.assertIn("orphan.md", [e["file"] for e in inv["hints"]])

    def test_skill_only_reference_still_works(self) -> None:
        """The original (skill-script) source is unchanged by the new scan."""
        ids = rules_triage._script_rule_ids()
        self.assertTrue(ids, "skill scripts should reference at least one rule ID")


if __name__ == "__main__":
    unittest.main()
