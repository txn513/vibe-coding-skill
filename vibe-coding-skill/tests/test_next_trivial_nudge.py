"""`vibe next` must not push every change into a spec (2026-12-03).

RETRO-swap-overhead: with no active work, `vibe next` offered exactly one
direction — "create a spec". A 5-line config change followed it and produced
10 ACs, 571 lines of verify scripts and 9 review rounds. The trivial lane
existed (`--trivial-kind`) but no decision point ever named it.

Deleting the `note=` from the idle branch turns this red.
"""

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import init_project  # noqa: E402
import project_status  # noqa: E402


class IdleRecommendationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(self.root, "generic", force=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _rec(self) -> dict:
        with redirect_stdout(io.StringIO()):
            return project_status.recommend_next(self.root)

    def test_idle_recommendation_mentions_the_trivial_lane(self) -> None:
        note = self._rec().get("note", "")
        self.assertIn("--trivial-kind", note)
        self.assertIn("不需要", note)

    def test_note_is_rendered(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            project_status._print_recommendation(self._rec())
        self.assertIn("--trivial-kind", buf.getvalue())

    def test_spec_recommendation_is_unchanged(self) -> None:
        """The nudge belongs to the idle branch only."""
        specs_dir = os.path.join(self.root, ".agents", "specs")
        with open(os.path.join(specs_dir, "feat-x.md"), "w", encoding="utf-8") as fh:
            fh.write("# feat-x\n\n> 状态: in-progress\n\n## 目标\n\n- x\n")
        rec = self._rec()
        self.assertNotIn("--trivial-kind", rec.get("note", ""))


if __name__ == "__main__":
    unittest.main()
