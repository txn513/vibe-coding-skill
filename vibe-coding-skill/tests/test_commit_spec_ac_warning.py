"""Warn about AC changes at commit time, not at advance time (2026-12-04).

Measured: 233 commits touched a spec, 139 of them (59%) changed only
prose/formatting — yet every one invalidated evidence and review, because both
digest the WHOLE spec. And the failure surfaced at `advance`, after the commit
had already landed. This warns where it is still cheap, and only when an AC line
actually changed, so the 59% stay quiet.
"""

import io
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

SPEC_DIFF = """diff --git a/.agents/specs/feat-x.md b/.agents/specs/feat-x.md
--- a/.agents/specs/feat-x.md
+++ b/.agents/specs/feat-x.md
@@ -10,3 +10,4 @@
 ## 验收标准
 
 - [ ] AC1 能用
+- [ ] AC2 新增判据
"""

PROSE_DIFF = """diff --git a/.agents/specs/feat-x.md b/.agents/specs/feat-x.md
--- a/.agents/specs/feat-x.md
+++ b/.agents/specs/feat-x.md
@@ -1,3 +1,4 @@
 # feat-x
+
+补充说明：来龙去脉。
"""

CODE_DIFF = """diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1 +1 @@
-x = 1
+x = 2
"""


class AcDetectionTests(unittest.TestCase):
    def test_detects_added_ac(self):
        self.assertEqual(commit._specs_with_ac_changes(SPEC_DIFF), ["feat-x"])

    def test_ignores_prose_only_spec_edit(self):
        self.assertEqual(commit._specs_with_ac_changes(PROSE_DIFF), [])

    def test_ignores_code_diff(self):
        self.assertEqual(commit._specs_with_ac_changes(CODE_DIFF), [])

    def test_detects_checkbox_change_without_ac_prefix(self):
        # real diff shape: a REMOVED checkbox line arrives as `-- [ ] …`
        diff = (
            "diff --git a/.agents/specs/feat-y.md b/.agents/specs/feat-y.md\n"
            "@@ -5,1 +5,2 @@\n-- [ ] 旧判据\n+- [ ] 新判据\n"
        )
        self.assertEqual(commit._specs_with_ac_changes(diff), ["feat-y"])


class WarningOutputTests(unittest.TestCase):
    def _warn(self, diff: str) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            commit._warn_spec_ac_changes("/tmp", diff)
        return buf.getvalue()

    def test_warns_with_marker_and_next_steps(self):
        out = self._warn(SPEC_DIFF)
        self.assertIn("验收标准", out)
        self.assertIn("vibe verify", out)
        self.assertIn("<!-- vibe:commit_spec_ac_changed: feat-x -->", out)

    def test_silent_on_prose_only(self):
        self.assertEqual(self._warn(PROSE_DIFF), "")


class CommitIntegrationTests(unittest.TestCase):
    """End-to-end: the warning appears in step 1 only for AC edits."""

    def _run(self, edit) -> str:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = tmp.name
        import json

        import init_project

        with redirect_stdout(io.StringIO()):
            init_project.init_project(root, "generic", force=True)
        wf = os.path.join(root, ".agents", "workflow.json")
        data = json.load(open(wf, encoding="utf-8"))
        data.setdefault("commands", {})["verify"] = ["true"]
        json.dump(data, open(wf, "w", encoding="utf-8"), ensure_ascii=False)
        spec = os.path.join(root, ".agents", "specs", "feat-x.md")
        Path(spec).write_text(
            "# feat-x\n\n> 状态: in-progress\n\n## 目标\n\n- X\n\n## 验收标准\n\n- [ ] AC1\n",
            encoding="utf-8",
        )

        def sh(*a):
            return subprocess.run(["git", *a], cwd=root, capture_output=True, text=True)

        sh("init", "-q")
        sh("config", "user.email", "t@e.com")
        sh("config", "user.name", "t")
        sh("add", "-A")
        sh("commit", "-qm", "init", "--no-verify")
        edit(spec)
        sh("add", "-A")
        buf = io.StringIO()
        with redirect_stdout(buf):
            commit.commit(root, ["-m", "docs: x"])
        return buf.getvalue()

    def test_ac_edit_prints_marker(self):
        out = self._run(lambda p: open(p, "a", encoding="utf-8").write("- [ ] AC2\n"))
        self.assertIn("commit_spec_ac_changed", out)

    def test_prose_edit_stays_silent(self):
        out = self._run(
            lambda p: open(p, "a", encoding="utf-8").write("\n补充说明。\n")
        )
        self.assertNotIn("commit_spec_ac_changed", out)


if __name__ == "__main__":
    unittest.main()
