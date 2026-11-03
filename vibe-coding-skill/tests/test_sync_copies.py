"""Dedicated tests for scripts/sync_copies.py (audit gap 2026-11-03 P1).

The sync must be provable: mirror source → copies, then assert drift == 0.
--check is the gate mode: exit 1 on any drift, without writing.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from sync_copies import _excluded, _git_dirty, compute_drift, sync  # noqa: E402


class SyncCopiesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.base = Path(self.tempdir.name)
        self.source = self.base / "src"
        self.copy_a = self.base / "copies" / "a"
        self.copy_b = self.base / "copies" / "b"
        self.source.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _write(self, root: Path, rel: str, content: str) -> None:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_fresh_sync_copies_everything(self) -> None:
        self._write(self.source, "SKILL.md", "# skill")
        self._write(self.source, "scripts/vibe.py", "print(1)")
        rc = sync(str(self.source), [str(self.copy_a), str(self.copy_b)])
        self.assertEqual(rc, 0)
        self.assertEqual(
            (self.copy_a / "scripts" / "vibe.py").read_text(encoding="utf-8"),
            "print(1)")
        # Nested directories are created on demand.
        self.assertTrue((self.copy_b / "SKILL.md").is_file())

    def test_sync_is_idempotent(self) -> None:
        self._write(self.source, "SKILL.md", "# skill")
        sync(str(self.source), [str(self.copy_a)])
        first = os.stat(self.copy_a / "SKILL.md").st_mtime_ns
        rc = sync(str(self.source), [str(self.copy_a)])
        self.assertEqual(rc, 0)
        self.assertEqual(
            os.stat(self.copy_a / "SKILL.md").st_mtime_ns, first)

    def test_sync_updates_changed_file(self) -> None:
        self._write(self.source, "SKILL.md", "v1")
        sync(str(self.source), [str(self.copy_a)])
        self._write(self.source, "SKILL.md", "v2")
        rc = sync(str(self.source), [str(self.copy_a)])
        self.assertEqual(rc, 0)
        self.assertEqual(
            (self.copy_a / "SKILL.md").read_text(encoding="utf-8"), "v2")

    def test_sync_removes_extra_file_in_copy(self) -> None:
        self._write(self.source, "SKILL.md", "# skill")
        sync(str(self.source), [str(self.copy_a)])
        self._write(self.copy_a, "stale-leftover.py", "old")
        rc = sync(str(self.source), [str(self.copy_a)])
        self.assertEqual(rc, 0)
        self.assertFalse((self.copy_a / "stale-leftover.py").exists())

    def test_check_detects_all_drift_kinds(self) -> None:
        self._write(self.source, "kept.md", "s")
        self._write(self.source, "changed.md", "s")
        sync(str(self.source), [str(self.copy_a)])
        # missing: new source file never synced
        self._write(self.source, "new.md", "s")
        # differing: copy edited behind source's back
        self._write(self.copy_a, "changed.md", "hacked")
        # extra: copy-only file
        self._write(self.copy_a, "extra.md", "x")
        report = compute_drift(str(self.source), [str(self.copy_a)])
        d = report[str(self.copy_a)]
        self.assertEqual(d["missing"], ["new.md"])
        self.assertEqual(d["differing"], ["changed.md"])
        self.assertEqual(d["extra"], ["extra.md"])

    def test_check_clean_after_sync(self) -> None:
        self._write(self.source, "a.md", "1")
        self._write(self.source, "sub/b.md", "2")
        sync(str(self.source), [str(self.copy_a)])
        report = compute_drift(str(self.source), [str(self.copy_a)])
        d = report[str(self.copy_a)]
        self.assertEqual((d["missing"], d["differing"], d["extra"]),
                         ([], [], []))

    def test_absent_copy_reported(self) -> None:
        self._write(self.source, "a.md", "1")
        report = compute_drift(str(self.source), [str(self.copy_a)])
        self.assertTrue(report[str(self.copy_a)]["absent"])

    def test_excludes(self) -> None:
        self.assertTrue(_excluded(".git/config"))
        self.assertTrue(_excluded("scripts/__pycache__/vibe.cpython-314.pyc"))
        self.assertTrue(_excluded("scripts/x.pyc"))
        self.assertTrue(_excluded(".DS_Store"))
        self.assertTrue(_excluded(".pytest_cache/v/cache/lastfailed"))
        self.assertTrue(_excluded("FEEDBACK-20261103-AGENT.md"))
        # .agents/workflow.json is git-tracked and MUST sync.
        self.assertFalse(_excluded(".agents/workflow.json"))
        self.assertFalse(_excluded("SKILL.md"))

    def test_excluded_files_not_synced(self) -> None:
        self._write(self.source, "SKILL.md", "# skill")
        self._write(self.source, "FEEDBACK-20261103-AGENT.md", "source-only")
        self._write(self.source, "__pycache__/junk.pyc", "noise")
        rc = sync(str(self.source), [str(self.copy_a)])
        self.assertEqual(rc, 0)
        self.assertFalse((self.copy_a / "FEEDBACK-20261103-AGENT.md").exists())
        self.assertFalse((self.copy_a / "__pycache__").exists())
        self.assertTrue((self.copy_a / "SKILL.md").is_file())


class GitDirtyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.repo = Path(self.tempdir.name) / "repo"
        self.repo.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=str(self.repo),
                       capture_output=True, check=True)

    def test_non_git_dir_returns_none(self) -> None:
        self.assertIsNone(_git_dirty(str(self.repo)))

    def test_clean_repo_returns_empty(self) -> None:
        self._git("init")
        self._git("config", "user.email", "t@t")
        self._git("config", "user.name", "T")
        (self.repo / "f.txt").write_text("x", encoding="utf-8")
        self._git("add", "-A")
        self._git("commit", "-m", "init")
        self.assertEqual(_git_dirty(str(self.repo)), [])

    def test_uncommitted_change_detected(self) -> None:
        self._git("init")
        self._git("config", "user.email", "t@t")
        self._git("config", "user.name", "T")
        (self.repo / "f.txt").write_text("x", encoding="utf-8")
        self._git("add", "-A")
        self._git("commit", "-m", "init")
        (self.repo / "f.txt").write_text("y", encoding="utf-8")
        dirty = _git_dirty(str(self.repo))
        self.assertEqual(len(dirty), 1)
        self.assertIn("f.txt", dirty[0])


class DoctorDeployGateTests(unittest.TestCase):
    """_audit_skill_deploy_gate: doctor-mounted deploy-integrity check."""

    def setUp(self) -> None:
        import doctor_project
        self.doctor_project = doctor_project
        self.tempdir = tempfile.TemporaryDirectory()
        self.base = Path(self.tempdir.name)
        self.source = self.base / "src"
        self.copy_a = self.base / "copies" / "a"
        self.source.mkdir(parents=True)
        (self.source / "SKILL.md").write_text("# skill", encoding="utf-8")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _write(self, root: Path, rel: str, content: str) -> None:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def _committed_source(self) -> None:
        subprocess.run(["git", "init"], cwd=str(self.source),
                       capture_output=True, check=True)
        for arg in (("user.email", "t@t"), ("user.name", "T")):
            subprocess.run(["git", "config", *arg], cwd=str(self.source),
                           capture_output=True, check=True)
        subprocess.run(["git", "add", "-A"], cwd=str(self.source),
                       capture_output=True, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(self.source),
                       capture_output=True, check=True)

    def test_missing_source_is_silent(self) -> None:
        warnings: list[str] = []
        self.doctor_project._audit_skill_deploy_gate(
            warnings, source=str(self.base / "nope"))
        self.assertEqual(warnings, [])

    def test_dirty_source_warns(self) -> None:
        self._committed_source()
        self._write(self.source, "uncommitted.md", "x")
        warnings: list[str] = []
        self.doctor_project._audit_skill_deploy_gate(
            warnings, source=str(self.source),
            running_dir=str(self.copy_a))  # copy absent → also drifts
        self.assertTrue(any("未提交" in w for w in warnings), warnings)

    def test_copy_drift_warns(self) -> None:
        self._committed_source()
        sync(str(self.source), [str(self.copy_a)])
        self._write(self.source, "new.md", "added")
        warnings: list[str] = []
        self.doctor_project._audit_skill_deploy_gate(
            warnings, source=str(self.source), running_dir=str(self.copy_a))
        self.assertTrue(any("漂移" in w for w in warnings), warnings)

    def test_clean_deploy_is_silent(self) -> None:
        self._committed_source()
        sync(str(self.source), [str(self.copy_a)])
        warnings: list[str] = []
        self.doctor_project._audit_skill_deploy_gate(
            warnings, source=str(self.source), running_dir=str(self.copy_a))
        self.assertEqual(warnings, [])

    def test_running_from_source_checks_all_copies(self) -> None:
        self._committed_source()
        sync(str(self.source), [str(self.copy_a)])
        self._write(self.source, "new.md", "added")  # copy_a behind now
        warnings: list[str] = []
        self.doctor_project._audit_skill_deploy_gate(
            warnings, source=str(self.source), running_dir=str(self.source))
        self.assertTrue(any("漂移" in w for w in warnings), warnings)


class GateCLITests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.base = Path(self.tempdir.name)
        self.source = self.base / "src"
        self.copy_a = self.base / "copies" / "a"
        self.source.mkdir(parents=True)
        (self.source / "SKILL.md").write_text("# skill", encoding="utf-8")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _run_cli(self, *extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "sync_copies.py"),
             "--source", str(self.source), "--copy", str(self.copy_a),
             *extra],
            capture_output=True, text=True,
        )

    def test_check_exits_zero_when_clean(self) -> None:
        shutil.copytree(self.source, self.copy_a)
        result = self._run_cli("--check")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_check_exits_one_on_drift(self) -> None:
        # Gate semantics: drift MUST be a non-zero exit, not just a warning.
        result = self._run_cli("--check")  # copy absent → all files missing
        self.assertEqual(result.returncode, 1)
        self.assertTrue(
            ("副本不存在" in result.stderr) or ("漂移" in result.stderr),
            result.stderr)

    def test_sync_then_check_roundtrip(self) -> None:
        result = self._run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.copy_a / "SKILL.md").is_file())
        self.assertEqual(self._run_cli("--check").returncode, 0)


if __name__ == "__main__":
    unittest.main()
