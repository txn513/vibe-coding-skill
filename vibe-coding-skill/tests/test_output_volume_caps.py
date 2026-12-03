"""Output volume is a cost (2026-12-03 audit).

Measured on a mature project (1,605 specs) before this change:

    vibe next    281 KB / 1,961 lines, of which 276 KB were 1,845 raw
                 `Warning:` lines printed by doctor — and next/status/advance
                 all auto-fire doctor, so every session start paid for it
    vibe status  118 KB / 803 lines, mostly a full listing of 1,590 spec names

Both had a cheap renderer already available (brief: 8.5 KB). Nothing told the
caller to use it, and nothing capped the warning dump.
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


class _Args:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class DoctorWarningCapTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(self.root, "generic", force=True)
        # Six undeclared .agents/ dirs -> at least six Directory Contract warnings
        for i in range(6):
            os.makedirs(os.path.join(self.root, ".agents", f"undeclared{i}"))

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, verbose=False):
        import doctor_project

        buf = io.StringIO()
        with redirect_stdout(buf):
            doctor_project.doctor(self.root, verbose=verbose)
        return buf.getvalue()

    def test_default_caps_and_says_so(self):
        out = self._run()
        warnings = [l for l in out.splitlines() if l.startswith("Warning:")]
        # 5 shown + 1 summary line
        self.assertLessEqual(len(warnings), 6)
        self.assertIn("还有", out)
        self.assertIn("vibe doctor --all", out)

    def test_verbose_prints_everything(self):
        capped = self._run(verbose=False)
        full = self._run(verbose=True)
        self.assertGreater(len(full), len(capped))
        self.assertNotIn("还有", [l for l in full.splitlines() if l.startswith("Warning:")][-1])


class StatusAutofoldTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        specs = Path(self.root, ".agents", "specs")
        specs.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _specs(self, n):
        for i in range(n):
            Path(self.root, ".agents", "specs", f"feat-{i}.md").write_text(
                f"# feat-{i}\n\n> 状态: done\n", encoding="utf-8"
            )

    def test_folds_above_threshold(self):
        self._specs(101)
        fold, count = project_status.should_autofold_status(self.root, _Args())
        self.assertTrue(fold)
        self.assertEqual(count, 101)

    def test_does_not_fold_small_projects(self):
        self._specs(20)
        fold, _count = project_status.should_autofold_status(self.root, _Args())
        self.assertFalse(fold)

    def test_full_flag_bypasses(self):
        self._specs(101)
        fold, _count = project_status.should_autofold_status(self.root, _Args(full=True))
        self.assertFalse(fold)

    def test_brief_flag_bypasses_the_decision(self):
        self._specs(101)
        fold, _count = project_status.should_autofold_status(self.root, _Args(brief=True))
        self.assertFalse(fold)


class ArchiveStaleFlagTests(unittest.TestCase):
    """Flag-on-the-wrong-parser bit twice (specs, archive-stale): assert argparse
    actually accepts it on the command that runs."""

    def test_all_flag_is_accepted(self):
        import subprocess

        with tempfile.TemporaryDirectory() as root:
            with redirect_stdout(io.StringIO()):
                init_project.init_project(root, "generic", force=True)
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "vibe.py"), "archive-stale", root, "--all"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
            self.assertNotIn("unrecognized arguments", proc.stderr)


if __name__ == "__main__":
    unittest.main()