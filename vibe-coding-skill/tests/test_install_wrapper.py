"""Dedicated tests for scripts/install_wrapper.py (SKILL-PROPOSAL-20261101).

The 2026-11-01 incident root cause: hand-written whitelist `case` shims
silently dropped subcommands. The official wrapper must forward ALL
arguments, be idempotent, back up before --force overwrite, and refuse to
uninstall foreign content without --force.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import install_wrapper  # noqa: E402


class BuildWrapperContentTests(unittest.TestCase):
    def test_contains_every_candidate(self) -> None:
        content = install_wrapper.build_wrapper_content()
        for candidate in install_wrapper.CANDIDATE_CHAIN:
            self.assertIn(candidate, content)

    def test_no_whitelist_case(self) -> None:
        # The 2026-11-01 incident: a `case` whitelist drops subcommands.
        # (The wrapper's *comment* mentions the word — strip comments first.)
        content = install_wrapper.build_wrapper_content()
        code_lines = [ln for ln in content.splitlines()
                      if not ln.lstrip().startswith("#")]
        self.assertFalse(any(re.match(r"\s*case\b", ln) for ln in code_lines))

    def test_forwards_all_args(self) -> None:
        self.assertIn('"$@"', install_wrapper.build_wrapper_content())

    def test_unset_vibe_skill_dir_guard(self) -> None:
        # `${VIBE_SKILL_DIR:-}` expands to "" when unset → must be skipped
        # by the `[ -n "$p" ]` guard, otherwise exec fails.
        content = install_wrapper.build_wrapper_content()
        self.assertIn('[ -n "$p" ]', content)


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.base = Path(self.tempdir.name)
        self.target_dir = self.base / "bin"
        self.target = str(self.target_dir / "vibe")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_fresh_install_creates_executable(self) -> None:
        rc = install_wrapper.install(self.target, force=False, print_only=False)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isfile(self.target))
        mode = stat.S_IMODE(os.stat(self.target).st_mode)
        self.assertTrue(mode & stat.S_IXUSR)
        with open(self.target, encoding="utf-8") as f:
            self.assertEqual(f.read(), install_wrapper.build_wrapper_content())

    def test_idempotent_reinstall(self) -> None:
        install_wrapper.install(self.target, force=False, print_only=False)
        first_mtime = os.stat(self.target).st_mtime_ns
        rc = install_wrapper.install(self.target, force=False, print_only=False)
        self.assertEqual(rc, 0)
        self.assertEqual(os.stat(self.target).st_mtime_ns, first_mtime)

    def test_differing_target_refused_without_force(self) -> None:
        os.makedirs(self.target_dir)
        with open(self.target, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho hand-written shim\n")
        rc = install_wrapper.install(self.target, force=False, print_only=False)
        self.assertEqual(rc, 1)
        with open(self.target, encoding="utf-8") as f:
            self.assertIn("hand-written shim", f.read())  # untouched

    def test_force_overwrite_backs_up(self) -> None:
        os.makedirs(self.target_dir)
        with open(self.target, "w", encoding="utf-8") as f:
            f.write("old content\n")
        os.chmod(self.target, 0o644)
        rc = install_wrapper.install(self.target, force=True, print_only=False)
        self.assertEqual(rc, 0)
        backups = list(self.target_dir.glob("vibe.bak-*"))
        self.assertEqual(len(backups), 1)
        with open(backups[0], encoding="utf-8") as f:
            self.assertEqual(f.read(), "old content\n")
        with open(self.target, encoding="utf-8") as f:
            self.assertEqual(f.read(), install_wrapper.build_wrapper_content())

    def test_print_only_writes_nothing(self) -> None:
        import contextlib
        import io
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            rc = install_wrapper.install(self.target, force=False,
                                         print_only=True)
        self.assertEqual(rc, 0)
        self.assertIn('for p in "${CANDIDATES[@]}"', buffer.getvalue())
        self.assertFalse(os.path.exists(self.target))

    def test_target_is_directory_rejected(self) -> None:
        os.makedirs(self.target)
        rc = install_wrapper.install(self.target, force=False, print_only=False)
        self.assertEqual(rc, 2)


class UninstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.base = Path(self.tempdir.name)
        self.target_dir = self.base / "bin"
        self.target = str(self.target_dir / "vibe")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_uninstall_missing_is_noop(self) -> None:
        self.assertEqual(
            install_wrapper.uninstall(self.target, force=False), 0)

    def test_uninstall_official_wrapper(self) -> None:
        install_wrapper.install(self.target, force=False, print_only=False)
        self.assertEqual(
            install_wrapper.uninstall(self.target, force=False), 0)
        self.assertFalse(os.path.exists(self.target))

    def test_uninstall_foreign_refused_without_force(self) -> None:
        os.makedirs(self.target_dir)
        with open(self.target, "w", encoding="utf-8") as f:
            f.write("hand-written\n")
        self.assertEqual(
            install_wrapper.uninstall(self.target, force=False), 1)
        self.assertTrue(os.path.exists(self.target))

    def test_uninstall_foreign_with_force(self) -> None:
        os.makedirs(self.target_dir)
        with open(self.target, "w", encoding="utf-8") as f:
            f.write("hand-written\n")
        self.assertEqual(install_wrapper.uninstall(self.target, force=True), 0)
        self.assertFalse(os.path.exists(self.target))


class CLITests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.target_dir = Path(self.tempdir.name) / "bin"

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_cli_target_dir_semantics(self) -> None:
        # S5 spec: --target DIR writes <DIR>/vibe (DIR, not the file itself).
        result = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "install_wrapper.py"),
             "--target", str(self.target_dir)],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.target_dir / "vibe").is_file())


if __name__ == "__main__":
    unittest.main()
