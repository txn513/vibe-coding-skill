#!/usr/bin/env python3
from __future__ import annotations
"""S5 (2026-11-17): a stale COMMIT_EDITMSG must not be reusable.

Incident: step 2 got rejected by the review-summary gate, the agent then ran
the documented recovery path ``git commit -F .git/COMMIT_EDITMSG``, and that
file still held the PREVIOUS commit's message. gate-kit ended up with two
commits sharing one message (``137ae16`` / ``a325259``) while their contents
differed.

Fix: ``vibe commit`` truncates COMMIT_EDITMSG at the start of every run.
An EMPTY message makes git abort ("Aborting commit due to empty commit
message."); a comment-only placeholder does NOT (git commits it), which is
why the fix writes an empty file rather than a notice.

Locked here:
  1. non-empty stale file -> emptied, previous content kept in .prev
  2. already-empty file    -> untouched, no .prev
  3. missing file          -> no crash
  4. real git repo         -> `git commit -F` on the emptied file aborts
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import commit  # noqa: E402


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, text=True, check=False,
    )


def _make_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "tester")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    return repo


class ResetStaleEditmsgTests(unittest.TestCase):
    def test_stale_message_is_cleared_and_backed_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            editmsg = repo / ".git" / "COMMIT_EDITMSG"
            editmsg.write_text("fix: 上一次提交的 message\n", encoding="utf-8")

            commit._reset_stale_editmsg(str(repo))

            self.assertEqual(editmsg.read_text(encoding="utf-8"), "")
            self.assertEqual(
                (repo / ".git" / "COMMIT_EDITMSG.prev").read_text(encoding="utf-8"),
                "fix: 上一次提交的 message\n",
            )

    def test_empty_message_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            editmsg = repo / ".git" / "COMMIT_EDITMSG"
            editmsg.write_text("   \n", encoding="utf-8")

            commit._reset_stale_editmsg(str(repo))

            self.assertEqual(editmsg.read_text(encoding="utf-8"), "   \n")
            self.assertFalse((repo / ".git" / "COMMIT_EDITMSG.prev").exists())

    def test_missing_file_does_not_raise(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            (repo / ".git" / "COMMIT_EDITMSG").unlink(missing_ok=True)
            commit._reset_stale_editmsg(str(repo))  # must not raise

    def test_git_aborts_on_emptied_file(self) -> None:
        """The whole point: the recovery path fails closed."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            editmsg = repo / ".git" / "COMMIT_EDITMSG"
            editmsg.write_text("stale message from last commit\n", encoding="utf-8")

            commit._reset_stale_editmsg(str(repo))
            result = _git(repo, "commit", "-F", str(editmsg))

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("empty commit message", result.stderr.lower())

    def test_normal_flow_still_commits(self) -> None:
        """Guard against over-reach: a real message still commits."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            editmsg = repo / ".git" / "COMMIT_EDITMSG"
            commit._reset_stale_editmsg(str(repo))
            editmsg.write_text("feat: real message\n", encoding="utf-8")

            result = _git(repo, "commit", "-F", str(editmsg))

            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
