"""`vibe commit` step 1 must not dump a 20k-line diff (2026-12-03).

Measured over 300 commits: median diff 244 lines (fine), but 22% exceed 1,000
and the tail reaches 20,130 — 40-120 KB of stdout per commit for those.

Rule: fold above 400 lines into a per-file summary, and never claim the diff was
shown when it was not (`diff_shown` vs `diff_folded`).
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import commit  # noqa: E402
import init_project  # noqa: E402


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


class DiffFoldingTests(unittest.TestCase):
    def _project(self, extra_lines: int) -> str:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(root, "generic", force=True)
        wf = os.path.join(root, ".agents", "workflow.json")
        data = json.load(open(wf, encoding="utf-8"))
        data.setdefault("commands", {})["verify"] = ["true"]
        json.dump(data, open(wf, "w", encoding="utf-8"), ensure_ascii=False)
        _git(root, "init", "-q")
        _git(root, "config", "user.email", "t@e.com")
        _git(root, "config", "user.name", "t")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "init", "--no-verify")
        with open(os.path.join(root, "AGENTS.md"), "a", encoding="utf-8") as fh:
            fh.write("\n".join(f"行{i}" for i in range(extra_lines)) + "\n")
        _git(root, "add", "-A")
        return root

    def _run(self, root, **kw) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            commit.commit(root, ["-m", "docs: x"], trivial_kind="docs", **kw)
        return buf.getvalue()

    def test_small_diff_is_printed_in_full(self):
        out = self._run(self._project(20))
        self.assertIn("📝 完整 diff:", out)
        self.assertIn("diff_shown", out)
        self.assertNotIn("diff_folded", out)

    def test_large_diff_is_folded_and_says_so(self):
        out = self._run(self._project(600))
        self.assertIn("已折叠", out)
        self.assertIn("--full-diff", out)
        # honesty: a folded render must not claim the diff was shown
        self.assertIn("diff_folded", out)
        self.assertNotIn("<!-- vibe:commit_review: diff_shown -->", out)

    def test_full_diff_flag_restores_the_dump(self):
        out = self._run(self._project(600), print_full_diff=True)
        self.assertIn("📝 完整 diff:", out)
        self.assertIn("diff_shown", out)
        # the content the folded render dropped must be back
        self.assertIn("行599", out)

    def test_summary_lists_each_file_with_counts(self):
        rows, total = commit._summarize_diff(
            "diff --git a/x.py b/x.py\n+one\n+two\n-old\n"
            "diff --git a/y.md b/y.md\n+only\n"
        )
        self.assertEqual(rows, [("x.py", 2, 1), ("y.md", 1, 0)])
        self.assertEqual(total, 6)


if __name__ == "__main__":
    unittest.main()
