"""Rework scan: how much of this spec was written and then thrown away? (2026-12-04)

D-class was 16% of one 172-min incident: a wrong approach patched three times,
then deleted ("删掉 ~40 行自动改写", "verify.sh 整份重写"). The resolution each time
was to stop guessing — adding a 4th rule would have cost 2-4 more rounds.

Rework is the only mechanical trace of that. The tests pin the parsing (only
lines ADDED inside the range count as rework when deleted later), the verdict
thresholds, and the material section that carries the decision question.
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

import churn_scan  # noqa: E402
import generate_review  # noqa: E402
import init_project  # noqa: E402

ADDED_THEN_REMOVED = """@@@aaa1111 feat: add guard
diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -0,0 +1,3 @@
+if guard_one:
+    do_first_thing()
+    do_second_thing()
@@@bbb2222 fix: remove the guard
diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1,3 +0,0 @@
-if guard_one:
-    do_first_thing()
-    do_second_thing()
"""

DELETED_BASE_LINES = """@@@ccc3333 refactor: drop old block
diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1,2 +0,0 @@
-legacy_call_one()
-legacy_call_two()
"""


def keep_runtime(path: str) -> bool:
    return path.endswith(".py")


class ParseTests(unittest.TestCase):
    def test_added_then_removed_counts_as_rework(self):
        data = churn_scan._parse_rework(ADDED_THEN_REMOVED, keep_runtime)
        self.assertEqual(data["added"], 3)
        self.assertEqual(data["rework"], 3)
        self.assertEqual(data["commits"][0]["sha"], "bbb2222")

    def test_deleting_pre_existing_lines_is_not_rework(self):
        data = churn_scan._parse_rework(DELETED_BASE_LINES, keep_runtime)
        self.assertEqual(data["added"], 0)
        self.assertEqual(data["removed"], 2)
        self.assertEqual(data["rework"], 0)

    def test_non_runtime_files_are_ignored(self):
        text = ADDED_THEN_REMOVED.replace("app.py", "notes.md")
        data = churn_scan._parse_rework(text, keep_runtime)
        self.assertFalse(data["saw_files"])
        self.assertEqual(data["added"], 0)

    def test_removal_matches_at_most_what_was_added(self):
        """Two removals of the same text, only one addition: rework is 1."""
        text = (
            "@@@aaa1 x\ndiff --git a/a.py b/a.py\n+dup()\n"
            "@@@bbb2 y\ndiff --git a/a.py b/a.py\n-dup()\n-dup()\n"
        )
        data = churn_scan._parse_rework(text, keep_runtime)
        self.assertEqual(data["added"], 1)
        self.assertEqual(data["rework"], 1)


class _Repo(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(self.root, "generic", force=True)
        (Path(self.root) / ".agents" / "specs" / "feat-x.md").write_text(
            "# feat-x\n\n> 状态: in-progress\n\n## 目标\n\n- X\n", encoding="utf-8"
        )
        self._write("base.py", "BASE = 0\n")
        self._git("init", "-q")
        self._git("config", "user.email", "t@e.com")
        self._git("config", "user.name", "t")
        self._git("add", "-A")
        self._git("commit", "-qm", "base", "--no-verify")
        self.base = self._git("rev-parse", "HEAD").stdout.strip()

    def tearDown(self):
        self._tmp.cleanup()

    def _git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.root, capture_output=True, text=True
        )

    def _write(self, name, text):
        (Path(self.root) / name).write_text(text, encoding="utf-8")

    def _commit(self, message):
        self._git("add", "-A")
        self._git("commit", "-qm", message, "--no-verify")


class VerdictTests(_Repo):
    def test_additive_work_is_low(self):
        self._write("app.py", "\n".join(f"line_{i} = {i}" for i in range(30)) + "\n")
        self._commit("feat: add thirty lines")
        result = churn_scan.scan(self.root, "feat-x", base=self.base)
        self.assertEqual(result["verdict"], churn_scan.VERDICT_LOW)
        self.assertEqual(result["rework"], 0)

    def test_written_then_deleted_is_high(self):
        # trailing newline matters: without it git reports the last line as
        # changed, adding one phantom line of rework (21 instead of 20).
        self._write("app.py", "\n".join(f"guard_{i} = {i}" for i in range(30)) + "\n")
        self._commit("feat: add guards")
        self._write("app.py", "\n".join(f"guard_{i} = {i}" for i in range(10)) + "\n")
        self._commit("fix: drop twenty guards")
        result = churn_scan.scan(self.root, "feat-x", base=self.base)
        self.assertEqual(result["verdict"], churn_scan.VERDICT_HIGH)
        self.assertEqual(result["rework"], 20)
        self.assertTrue(result["commits"])

    def test_single_big_reversal_is_high_even_when_additions_were_large(self):
        """50 of 500 lines is only 10%, but one commit deleting 50 lines it had
        just written is a decision reversal, not drafting noise."""
        self._write("app.py", "\n".join(f"keep_{i} = {i}" for i in range(450)) + "\n")
        self._commit("feat: add bulk")
        self._write(
            "app.py",
            "\n".join([f"keep_{i} = {i}" for i in range(450)]
                      + [f"tmp_{i} = {i}" for i in range(50)]) + "\n",
        )
        self._commit("feat: add scaffolding")
        self._write("app.py", "\n".join(f"keep_{i} = {i}" for i in range(450)) + "\n")
        self._commit("revert: drop scaffolding")
        result = churn_scan.scan(self.root, "feat-x", base=self.base)
        self.assertEqual(result["max_commit_rework"], 50)
        self.assertEqual(result["verdict"], churn_scan.VERDICT_HIGH)

    def test_bad_base_is_reported_not_guessed(self):
        result = churn_scan.scan(self.root, "feat-x", base="deadbeef")
        self.assertEqual(result["verdict"], "CHURN_UNKNOWN")
        self.assertIn("不是有效提交", result["reason"])

    def test_docs_only_range_is_low_and_says_why(self):
        self._write("notes.md", "hi\n")
        self._commit("docs: note")
        result = churn_scan.scan(self.root, "feat-x", base=self.base)
        self.assertEqual(result["verdict"], churn_scan.VERDICT_LOW)
        self.assertIn("没有运行时文件", result["reason"])


class MaterialTests(_Repo):
    def _material(self) -> str:
        # generate_review resolves the rework baseline from evidence, so a spec
        # without recorded evidence legitimately has nothing to scan.
        evidence = Path(self.root) / ".agents" / "evidence" / "feat-x"
        evidence.mkdir(parents=True, exist_ok=True)
        (evidence / "verify.md").write_text(
            f"> 规格: feat-x | 规格摘要: x\n> Commit: {self.base}\n\n## 执行\n",
            encoding="utf-8",
        )
        with redirect_stdout(io.StringIO()):
            path = generate_review.generate_review(self.root, "feat-x")
        return Path(path).read_text(encoding="utf-8")

    def test_material_carries_the_question_on_high_rework(self):
        self._write("app.py", "\n".join(f"guard_{i} = {i}" for i in range(30)) + "\n")
        self._commit("feat: add guards")
        self._write("app.py", "")
        self._commit("fix: drop guards")
        text = self._material()
        self.assertIn("## 返工信号", text)
        self.assertIn("第 N+1 条规则", text)
        self.assertIn("先加后删", text)

    def test_material_stays_quiet_without_rework(self):
        self._write("app.py", "\n".join(f"line_{i} = {i}" for i in range(30)) + "\n")
        self._commit("feat: add lines")
        self.assertNotIn("## 返工信号", self._material())


if __name__ == "__main__":
    unittest.main()


class PatchChainTests(_Repo):
    """The other D shape: rules accrete instead of code being deleted.

    Measured incident: "为修 r1/r2 的『猜哪行算接线』不断加规则" — rework stayed 0,
    so the rework metric alone was blind to it.
    """

    def _fix_commit(self, message, line):
        current = ""
        path = Path(self.root) / "app.py"
        if path.exists():
            current = path.read_text(encoding="utf-8")
        self._write("app.py", current + line + "\n")
        self._commit(message)

    def test_three_repairs_on_one_file_is_high_without_rework(self):
        self._fix_commit("feat: 接线判定", "RULE = 0")
        self._fix_commit("fix: 补一条规则认 X", "RULE_X = 1")
        self._fix_commit("fix: 再补一条规则认 Y", "RULE_Y = 2")
        self._fix_commit("fix: r3 闭环，补 Z", "RULE_Z = 3")
        result = churn_scan.scan(self.root, "feat-x", base=self.base)
        self.assertEqual(result["rework"], 0)
        self.assertEqual(result["verdict"], churn_scan.VERDICT_HIGH)
        self.assertIn("app.py", result["patch_chain"])

    def test_two_repairs_is_still_low(self):
        self._fix_commit("feat: 接线判定", "RULE = 0")
        self._fix_commit("fix: 补一条规则认 X", "RULE_X = 1")
        self._fix_commit("fix: 再补一条规则认 Y", "RULE_Y = 2")
        result = churn_scan.scan(self.root, "feat-x", base=self.base)
        self.assertEqual(result["verdict"], churn_scan.VERDICT_LOW)
        self.assertEqual(result["patch_chain"], {})

    def test_repairs_spread_across_files_are_not_a_chain(self):
        for index, name in enumerate(("a.py", "b.py", "c.py")):
            self._write(name, f"VALUE = {index}\n")
            self._commit(f"fix: 修 {name}")
        result = churn_scan.scan(self.root, "feat-x", base=self.base)
        self.assertEqual(result["patch_chain"], {})
        self.assertEqual(result["verdict"], churn_scan.VERDICT_LOW)
