"""DOCTOR-SCOPED-ADVISORY (2026-11-16): fast advisory for `vibe advance`.

Two fixes under test, both advisory-only (hard gates untouched):
  1. frontmatter-trap audit skips read-only history dirs (archive/retros/
     changelogs/evidence/.local/tmp/scratch) but still scans active dirs.
  2. doctor(budget_s=N) stops the advisory audit phase when over budget and
     appends an EXPLICIT 'advisory skipped' warning (never silent, R-D-160).
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import doctor_project  # noqa: E402

BARE_TRAP = "# x\n\n---\n\n## body\n\n---\n\ntext\n\n---\n"


class FrontmatterSkipDirTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, rel: str) -> None:
        path = self.project / ".agents" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(BARE_TRAP, encoding="utf-8")

    def _warnings(self) -> list[str]:
        warns: list[str] = []
        doctor_project._audit_markdown_frontmatter_trap(
            str(self.project), warns)
        return warns

    def test_active_dirs_still_scanned(self) -> None:
        for d in ("specs", "plans", "reviews", "rules", "notes"):
            self._write(f"{d}/x.md")
        warns = self._warnings()
        self.assertTrue(any("裸 `---`" in w for w in warns), warns)
        # All 5 active files flagged.
        hit = next(w for w in warns if "裸 `---`" in w)
        for d in ("specs", "plans", "reviews", "rules", "notes"):
            self.assertIn(f".agents/{d}/x.md", hit)

    def test_history_dirs_skipped(self) -> None:
        for d in sorted(doctor_project._FRONTMATTER_SKIP_DIRS):
            self._write(f"{d}/x.md")
        self.assertEqual(self._warnings(), [],
                         "history/cache dirs must not trigger frontmatter trap")

    def test_nested_history_under_active_dir_skipped(self) -> None:
        self._write("specs/archive/x.md")
        self.assertEqual(self._warnings(), [])


class DoctorBudgetTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name)
        (self.project / ".agents").mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_no_budget_runs_all_audits(self) -> None:
        result = doctor_project.doctor(str(self.project), budget_s=None)
        self.assertFalse(any(
            w.startswith("advisory skipped:") for w in result["warnings"]))

    def test_zero_budget_skips_audits_with_explicit_warning(self) -> None:
        # budget_s=0 forces the very first audit to trip the budget check.
        result = doctor_project.doctor(str(self.project), budget_s=0.0)
        skipped = [w for w in result["warnings"]
                   if w.startswith("advisory skipped:")]
        self.assertEqual(len(skipped), 1, result["warnings"])
        self.assertIn("vibe doctor", skipped[0])
        self.assertIn("hard gates unaffected", skipped[0])

    def test_budget_warning_is_not_counted_as_critical_debt(self) -> None:
        # The skip warning exists to be surfaced by set_status separately;
        # it must not masquerade as a critical retro/runtime debt warning.
        from set_status import _is_critical_warning
        result = doctor_project.doctor(str(self.project), budget_s=0.0)
        skip = next(w for w in result["warnings"]
                    if w.startswith("advisory skipped:"))
        self.assertFalse(_is_critical_warning(skip))


if __name__ == "__main__":
    unittest.main()
