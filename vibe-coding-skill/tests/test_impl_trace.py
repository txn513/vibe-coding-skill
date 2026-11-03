"""Dedicated tests for scripts/impl_trace.py (SKILL-PROPOSAL-20261103).

Covers the "done but not closed" detection: positive cases (draft/
spec-ready/blocked specs with `spec:` trailer commits are surfaced),
negative cases (done/cancelled/in-progress specs, foreign names, prefix
collisions, non-git dirs) and the --since window boundary.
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

from impl_trace import non_done_specs_with_traces, scan_impl_traces  # noqa: E402


def _git(project: Path, *args: str, date: str | None = None) -> None:
    env = dict(os.environ)
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    subprocess.run(["git", *args], cwd=str(project), env=env,
                   capture_output=True, check=True)


def _make_repo(project: Path) -> None:
    project.mkdir(parents=True, exist_ok=True)
    _git(project, "init")
    _git(project, "config", "user.email", "test@vibe.test")
    _git(project, "config", "user.name", "Vibe Test")


def _write_spec(project: Path, name: str, status: str) -> None:
    specs = project / ".agents" / "specs"
    specs.mkdir(parents=True, exist_ok=True)
    (specs / f"{name}.md").write_text(
        f"# Spec {name}\n\n> 状态: {status}\n", encoding="utf-8")


def _commit_with_trailer(project: Path, message: str,
                         date: str | None = None) -> None:
    _git(project, "add", "-A")
    _git(project, "commit", "--allow-empty", "-m", message, date=date)


class ImplTraceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.project = Path(self.tempdir.name)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_non_git_dir_returns_empty(self) -> None:
        (self.project / ".agents" / "specs").mkdir(parents=True)
        self.assertEqual(scan_impl_traces(str(self.project)), {})
        self.assertEqual(non_done_specs_with_traces(str(self.project)), [])

    def test_no_specs_dir_returns_empty(self) -> None:
        _make_repo(self.project)
        _commit_with_trailer(self.project, "feat: x\n\nspec: ghost")
        self.assertEqual(scan_impl_traces(str(self.project)), {})

    def test_draft_spec_with_trace_is_surfaced(self) -> None:
        _make_repo(self.project)
        _write_spec(self.project, "alpha", "draft")
        _commit_with_trailer(self.project, "feat: build alpha\n\nspec: alpha")
        surfaced = non_done_specs_with_traces(str(self.project))
        self.assertEqual([name for name, _, _ in surfaced], ["alpha"])
        trace = surfaced[0][2]
        self.assertEqual(trace["count"], 1)
        self.assertTrue(trace["last_hash"])      # 8-char hash present
        self.assertRegex(trace["last_date"], r"^\d{4}-\d{2}-\d{2}$")

    def test_both_trailer_forms_counted(self) -> None:
        _make_repo(self.project)
        _write_spec(self.project, "alpha", "spec-ready")
        _commit_with_trailer(self.project, "feat: a\n\nspec: alpha")
        _commit_with_trailer(self.project, "feat: b\n\nspec:alpha")
        trace = scan_impl_traces(str(self.project))["alpha"]
        self.assertEqual(trace["count"], 2)

    def test_done_spec_not_surfaced(self) -> None:
        _make_repo(self.project)
        _write_spec(self.project, "alpha", "done")
        _commit_with_trailer(self.project, "feat: a\n\nspec: alpha")
        self.assertEqual(non_done_specs_with_traces(str(self.project)), [])

    def test_annotated_done_status_not_surfaced(self) -> None:
        # Real spec files carry non-ASCII suffixes: `done（🔴 ...`
        _make_repo(self.project)
        _write_spec(self.project, "alpha", "done（🔴 已验收）")
        _commit_with_trailer(self.project, "feat: a\n\nspec: alpha")
        self.assertEqual(non_done_specs_with_traces(str(self.project)), [])

    def test_in_progress_spec_not_surfaced(self) -> None:
        # in-progress legitimately carries implementation commits.
        _make_repo(self.project)
        _write_spec(self.project, "alpha", "in-progress")
        _commit_with_trailer(self.project, "feat: a\n\nspec: alpha")
        self.assertEqual(non_done_specs_with_traces(str(self.project)), [])

    def test_blocked_spec_with_trace_is_surfaced(self) -> None:
        _make_repo(self.project)
        _write_spec(self.project, "alpha", "blocked")
        _commit_with_trailer(self.project, "feat: a\n\nspec: alpha")
        self.assertEqual(
            [name for name, _, _ in non_done_specs_with_traces(str(self.project))],
            ["alpha"])

    def test_foreign_spec_name_ignored(self) -> None:
        # Trailer names without a matching .agents/specs/<name>.md must not
        # create phantom traces (other projects' history).
        _make_repo(self.project)
        _write_spec(self.project, "alpha", "draft")
        _commit_with_trailer(self.project, "feat: a\n\nspec: other-project-spec")
        self.assertEqual(scan_impl_traces(str(self.project)), {})

    def test_prefix_collision_not_matched(self) -> None:
        # `spec: foo` must NOT count as a trace for spec `foobar`
        # (end-of-line anchor; measured false positive before the fix).
        _make_repo(self.project)
        _write_spec(self.project, "foobar", "draft")
        _commit_with_trailer(self.project, "feat: a\n\nspec: foo")
        self.assertEqual(scan_impl_traces(str(self.project)), {})
        _commit_with_trailer(self.project, "feat: b\n\nspec: foobar")
        self.assertEqual(
            list(scan_impl_traces(str(self.project))), ["foobar"])

    def test_trailer_inside_sentence_not_matched(self) -> None:
        # Only whole-line trailers count; inline mentions are noise.
        _make_repo(self.project)
        _write_spec(self.project, "alpha", "draft")
        _commit_with_trailer(self.project, "feat: refs spec: alpha inline")
        self.assertEqual(scan_impl_traces(str(self.project)), {})

    def test_since_window_excludes_old_commits(self) -> None:
        _make_repo(self.project)
        _write_spec(self.project, "alpha", "draft")
        _commit_with_trailer(self.project, "feat: old\n\nspec: alpha",
                             date="2020-01-01T00:00:00")
        self.assertEqual(scan_impl_traces(str(self.project)), {})
        self.assertEqual(scan_impl_traces(str(self.project), since_days=10000),
                         {"alpha": {"count": 1,
                                    "last_date": "2020-01-01",
                                    "last_hash": scan_impl_traces(
                                        str(self.project), since_days=10000
                                    )["alpha"]["last_hash"]}})

    def test_last_hash_tracks_newest_commit(self) -> None:
        # Two same-day commits: git log returns newest first, so the
        # first-seen record wins `last_hash` even though the date tie
        # means `cdate > last_date` never fires again.
        _make_repo(self.project)
        _write_spec(self.project, "alpha", "draft")
        _commit_with_trailer(self.project, "feat: first\n\nspec: alpha")
        _commit_with_trailer(self.project, "feat: second\n\nspec: alpha")
        trace = scan_impl_traces(str(self.project))["alpha"]
        self.assertEqual(trace["count"], 2)
        head = subprocess.run(["git", "rev-parse", "--short=8", "HEAD"],
                              cwd=str(self.project), capture_output=True,
                              text=True).stdout.strip()
        self.assertEqual(trace["last_hash"], head)

    def test_spec_deleted_after_trace_is_dropped(self) -> None:
        # Trace exists in history but the spec file is gone → no crash, no row.
        _make_repo(self.project)
        _commit_with_trailer(self.project, "feat: a\n\nspec: alpha")
        self.assertEqual(non_done_specs_with_traces(str(self.project)), [])


if __name__ == "__main__":
    unittest.main()
