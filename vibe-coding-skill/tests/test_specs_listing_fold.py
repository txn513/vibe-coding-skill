"""`vibe specs` must not dump history (2026-12-03).

Measured on a project with 1,590 specs: 9,543 lines / 473 KB (≈120K tokens) of
`状态/新增/修改/不动` for work that finished months ago. Default now folds
terminal specs to a count and lists only actionable ones; `--all` restores.

The CLI case exists because the first attempt registered `--all` on a parser
that never receives `specs` (it was added inside a loop over five other command
names), so the flag silently did not exist — argparse errored and the command
printed nothing. A unit test on `_list_specs` alone would not have caught it.
"""

import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import init_project  # noqa: E402
import manage_specs  # noqa: E402


def _spec(name: str, status: str) -> dict:
    return {
        "name": name,
        "status": status,
        "new_files": [],
        "mod_files": [],
        "dont_touch": [],
    }


class ListSpecsFoldTests(unittest.TestCase):
    def _render(self, specs, show_all=False) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            manage_specs._list_specs(specs, show_all=show_all)
        return buf.getvalue()

    def test_terminal_specs_fold_to_counts(self):
        specs = [_spec(f"done-{i}", "done") for i in range(30)]
        specs.append(_spec("live", "in-progress"))
        out = self._render(specs)
        self.assertIn("live", out)
        self.assertNotIn("done-0", out)
        self.assertIn("done 30", out)

    def test_show_all_lists_everything(self):
        specs = [_spec(f"done-{i}", "done") for i in range(3)]
        out = self._render(specs, show_all=True)
        for i in range(3):
            self.assertIn(f"done-{i}", out)

    def test_unknown_status_is_bucketed_not_echoed(self):
        specs = [_spec("weird", "done（🔴 1")]
        out = self._render(specs)
        self.assertIn("status 未规范", out)
        self.assertNotIn("🔴", out)


class SpecsCliFlagTests(unittest.TestCase):
    """The flag must exist on the parser that actually serves `specs`."""

    def test_all_flag_is_accepted(self):
        with tempfile.TemporaryDirectory() as root:
            with redirect_stdout(io.StringIO()):
                init_project.init_project(root, "generic", force=True)
            (Path(root) / ".agents" / "specs" / "feat-x.md").write_text(
                "# feat-x\n\n> 状态: done\n\n## 涉及范围\n\n- 新增: a.py\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "vibe.py"), "specs", root, "--all"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
            self.assertIn("feat-x", proc.stdout)


if __name__ == "__main__":
    unittest.main()
