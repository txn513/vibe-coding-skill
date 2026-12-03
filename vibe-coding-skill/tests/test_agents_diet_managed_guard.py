"""`agents-diet` must never delete a skill-managed section (2026-12-03).

The iron-law block is currently safe only because its heading is absent from
MOVED_HEADINGS. That is accidental: if the heading were added to that set, or its
prose copied into the governance reference, `diet` would delete it, `doctor`
would report it missing, and `upgrade-agents` would re-add it — a churn loop.

This test removes the coincidence: it uses a heading that IS in MOVED_HEADINGS
and a governance file that DOES contain the section's lines, so only the
managed-marker guard can keep the section.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import agents_diet  # noqa: E402

# A heading that agents_diet is willing to remove (present in MOVED_HEADINGS).
HEADING = "不可跳过的环节（全部，无一例外）"
BODY = "| 环节 | 后果 |\n|---|---|\n| Spec | 修错方向 |"


class ManagedSectionGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _agents(self, body: str) -> None:
        (Path(self.root) / "AGENTS.md").write_text(body, encoding="utf-8")

    def _scan(self) -> dict:
        # Force the governance set to recognise the body, so the ONLY thing that
        # can keep the section is the managed-marker guard.
        original = agents_diet._governance_lines
        agents_diet._governance_lines = lambda: set(
            agents_diet._norm(line) for line in BODY.splitlines()
        )
        try:
            return agents_diet.scan(self.root)
        finally:
            agents_diet._governance_lines = original

    def test_managed_section_survives_even_when_verbtim_from_governance(self) -> None:
        self._agents(
            "# P\n\n"
            "<!-- vibe:managed:iron-law:start -->\n"
            f"## {HEADING}\n\n{BODY}\n"
            "<!-- vibe:managed:iron-law:end -->\n"
        )
        result = self._scan()
        headings = [e["heading"] for e in result["removable"]]
        self.assertNotIn(HEADING, headings)
        self.assertIn(HEADING, result["kept"])

    def test_unmanaged_identical_section_is_still_removable(self) -> None:
        """REVERSE PROBE: the guard must not disable diet for ordinary sections."""
        self._agents(f"# P\n\n## {HEADING}\n\n{BODY}\n")
        result = self._scan()
        self.assertIn(HEADING, [e["heading"] for e in result["removable"]])


if __name__ == "__main__":
    unittest.main()
