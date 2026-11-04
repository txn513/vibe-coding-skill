"""Dedicated tests for the dependency gate (SKILL-PROPOSAL-20261026).

Covers `_dependencies_done`: plain status deps (done / not-done /
annotated-done), artifact refs `spec@<commit>` (merged+bound → pass;
unknown hash, side-branch commit, unbound commit → fail), and the
annotated-done bug fix (`done（🔴 ...` used to be rejected by exact
comparison).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from set_status import _dependencies_done  # noqa: E402


def _git(project: Path, *args: str, msg_file: str | None = None) -> None:
    cmd = ["git", *args]
    if msg_file:
        cmd += ["-F", msg_file]
    subprocess.run(cmd, cwd=str(project), capture_output=True, check=True)


def _commit(project: Path, message: str, branch: str | None = None) -> str:
    """Empty commit with `spec:` trailer; returns short hash."""
    msg_path = project / f".commitmsg-{abs(hash(message))}"
    msg_path.write_text(message, encoding="utf-8")
    _git(project, "commit", "--allow-empty", "-F", str(msg_path))
    msg_path.unlink()
    result = subprocess.run(["git", "rev-parse", "--short=8", "HEAD"],
                            cwd=str(project), capture_output=True, text=True)
    return result.stdout.strip()


class DependencyGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.project = Path(self.tempdir.name)
        _git(self.project, "init")
        _git(self.project, "config", "user.email", "test@vibe.test")
        _git(self.project, "config", "user.name", "Vibe Test")
        self.specs = self.project / ".agents" / "specs"
        self.specs.mkdir(parents=True)
        # Works on an unborn branch (rev-parse --abbrev-ref HEAD does not).
        self.main_branch = subprocess.run(
            ["git", "symbolic-ref", "--short", "HEAD"],
            cwd=str(self.project), capture_output=True, text=True,
        ).stdout.strip()

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _write_spec(self, name: str, status: str) -> None:
        (self.specs / f"{name}.md").write_text(
            f"# {name}\n\n> 状态: {status}\n", encoding="utf-8")

    # --- plain status dependencies -----------------------------------

    def test_plain_dep_done_passes(self) -> None:
        self._write_spec("parent", "done")
        self.assertTrue(_dependencies_done(str(self.project), ["parent"]))

    def test_plain_dep_not_done_fails(self) -> None:
        self._write_spec("parent", "review")
        self.assertFalse(_dependencies_done(str(self.project), ["parent"]))

    def test_missing_dep_spec_fails(self) -> None:
        self.assertFalse(_dependencies_done(str(self.project), ["ghost"]))

    def test_annotated_done_passes(self) -> None:
        # Bug fix: exact `!= "done"` rejected annotated tokens.
        self._write_spec("parent", "done（🔴 已验收 2026-10-20）")
        self.assertTrue(_dependencies_done(str(self.project), ["parent"]))

    def test_annotated_released_still_fails(self) -> None:
        # Annotation stripping must not soften non-done statuses.
        self._write_spec("parent", "released（🟢 已上线）")
        self.assertFalse(_dependencies_done(str(self.project), ["parent"]))

    # --- artifact references spec@<commit> ---------------------------

    def _parent_with_merged_commit(self) -> str:
        self._write_spec("parent", "review")
        _git(self.project, "add", "-A")
        return _commit(self.project, "feat: parent artifacts\n\nspec: parent")

    def test_artifact_ref_merged_and_bound_passes(self) -> None:
        commit = self._parent_with_merged_commit()
        self.assertTrue(
            _dependencies_done(str(self.project), [f"parent@{commit}"]))

    def test_artifact_ref_unknown_hash_fails(self) -> None:
        self.assertFalse(
            _dependencies_done(str(self.project), ["parent@deadbee"]))

    def test_artifact_ref_unbound_commit_fails(self) -> None:
        # Commit exists and is merged, but message lacks `spec: parent`.
        _commit(self.project, "feat: nothing to do with parent")
        commit = subprocess.run(["git", "rev-parse", "--short=8", "HEAD"],
                                cwd=str(self.project), capture_output=True,
                                text=True).stdout.strip()
        self.assertFalse(
            _dependencies_done(str(self.project), [f"parent@{commit}"]))

    def test_artifact_ref_wrong_spec_trailer_fails(self) -> None:
        _commit(self.project, "feat: other spec\n\nspec: other")
        commit = subprocess.run(["git", "rev-parse", "--short=8", "HEAD"],
                                cwd=str(self.project), capture_output=True,
                                text=True).stdout.strip()
        self.assertFalse(
            _dependencies_done(str(self.project), [f"parent@{commit}"]))

    def test_artifact_ref_side_branch_commit_fails(self) -> None:
        # Exists in repo, carries the right trailer, but not merged.
        self._write_spec("parent", "review")
        _git(self.project, "add", "-A")
        _commit(self.project, "chore: init")  # main must exist before branching
        _git(self.project, "checkout", "-q", "-b", "side")
        side_commit = _commit(self.project, "feat: side\n\nspec: parent")
        _git(self.project, "checkout", "-q", self.main_branch)
        self.assertFalse(
            _dependencies_done(str(self.project), [f"parent@{side_commit}"]))
        # And the same commit passes once merged.
        _git(self.project, "merge", "-q", "--no-edit", "side")
        self.assertTrue(
            _dependencies_done(str(self.project), [f"parent@{side_commit}"]))
        _git(self.project, "branch", "-q", "-d", "side")

    def test_mixed_dependency_list(self) -> None:
        self._write_spec("other", "done")
        commit = self._parent_with_merged_commit()
        self.assertTrue(_dependencies_done(
            str(self.project), [f"parent@{commit}", "other"]))
        self._write_spec("other", "in-progress")
        self.assertFalse(_dependencies_done(
            str(self.project), [f"parent@{commit}", "other"]))

    def test_dep_parent_status_irrelevant_for_artifact_ref(self) -> None:
        # The whole point: parent parked in review (not done) must not
        # block a child that only consumes merged artifacts.
        self._write_spec("parent", "review")
        _git(self.project, "add", "-A")
        commit = _commit(self.project, "feat: merged\n\nspec: parent")
        self._write_spec("parent", "review")  # stays non-done
        self.assertTrue(
            _dependencies_done(str(self.project), [f"parent@{commit}"]))


if __name__ == "__main__":
    unittest.main()
