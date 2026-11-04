#!/usr/bin/env python3
from __future__ import annotations
"""Tests for scan_cache.py (audit A2, 2026-11-04) and its wiring into
project_status (doctor auto-fire + _aggregate_signals).

Cache invariants under test:
  - first call computes and persists; second call with unchanged state
    returns the cached payload WITHOUT recomputing
  - any .agents/ tree change (write/delete) invalidates
  - a git HEAD move invalidates
  - cache WRITES themselves must not invalidate (the fingerprint's git
    probe uses --untracked-files=no and the tree walk skips .cache/) —
    otherwise every cache write would poison the next read
  - VIBE_NO_CACHE=1 bypasses reads
  - hard TTL ceiling re-computes even on a stable fingerprint
  - corrupt cache files fall back to recompute, never raise
  - _run_doctor_if_needed and _aggregate_signals reuse the cache
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from scan_cache import fingerprint, invalidate, load_or_compute  # noqa: E402


def _write(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class FingerprintTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        _write(self.root / ".agents" / "specs" / "a.md", "spec a")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_stable_when_nothing_changes(self) -> None:
        self.assertEqual(fingerprint(str(self.root)), fingerprint(str(self.root)))

    def test_agents_tree_change_invalidates(self) -> None:
        before = fingerprint(str(self.root))
        _write(self.root / ".agents" / "specs" / "a.md", "spec a changed")
        self.assertNotEqual(before, fingerprint(str(self.root)))
        before = fingerprint(str(self.root))
        (self.root / ".agents" / "specs" / "a.md").unlink()
        self.assertNotEqual(before, fingerprint(str(self.root)))

    def test_cache_writes_do_not_invalidate(self) -> None:
        # The self-poisoning invariant: storing a cache entry must not
        # change the fingerprint that entry is keyed under.
        before = fingerprint(str(self.root))
        cache_dir = self.root / ".agents" / ".cache"
        _write(cache_dir / "doctor.json", "{}")
        self.assertEqual(before, fingerprint(str(self.root)))

    def test_git_head_move_invalidates(self) -> None:
        import subprocess

        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.email", "t@t"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=self.root, check=True)
        _write(self.root / "f.txt")
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "one"], cwd=self.root, check=True)
        fp1 = fingerprint(str(self.root))
        subprocess.run(["git", "commit", "-qm", "two", "--allow-empty"], cwd=self.root, check=True)
        self.assertNotEqual(fp1, fingerprint(str(self.root)))

    def test_untracked_files_do_not_invalidate(self) -> None:
        import subprocess

        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.email", "t@t"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=self.root, check=True)
        _write(self.root / "tracked.txt")
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "one"], cwd=self.root, check=True)
        fp1 = fingerprint(str(self.root))
        _write(self.root / "untracked.tmp")  # untracked business file
        self.assertEqual(fp1, fingerprint(str(self.root)))


class LoadOrComputeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        _write(self.root / ".agents" / "specs" / "a.md", "spec a")
        self.calls = 0

    def tearDown(self) -> None:
        self.tempdir.cleanup()
        os.environ.pop("VIBE_NO_CACHE", None)

    def _compute(self) -> dict:
        self.calls += 1
        return {"n": self.calls}

    def test_first_call_computes_second_hits_cache(self) -> None:
        p1, cached1 = load_or_compute("t1", str(self.root), self._compute)
        self.assertFalse(cached1)
        p2, cached2 = load_or_compute("t1", str(self.root), self._compute)
        self.assertTrue(cached2)
        self.assertEqual(p1, p2)
        self.assertEqual(self.calls, 1)  # compute ran exactly once

    def test_agents_write_invalidates(self) -> None:
        load_or_compute("t2", str(self.root), self._compute)
        _write(self.root / ".agents" / "specs" / "b.md", "new spec")
        _, cached = load_or_compute("t2", str(self.root), self._compute)
        self.assertFalse(cached)
        self.assertEqual(self.calls, 2)

    def test_no_cache_env_bypasses(self) -> None:
        load_or_compute("t3", str(self.root), self._compute)
        os.environ["VIBE_NO_CACHE"] = "1"
        _, cached = load_or_compute("t3", str(self.root), self._compute)
        self.assertFalse(cached)
        self.assertEqual(self.calls, 2)

    def test_ttl_expiry_recomputes(self) -> None:
        load_or_compute("t4", str(self.root), self._compute, ttl_seconds=0)
        # ttl=0: envelope written with created=now → now-created >= 0 →
        # the strict `<` comparison treats it as expired.
        _, cached = load_or_compute("t4", str(self.root), self._compute, ttl_seconds=0)
        self.assertFalse(cached)

    def test_corrupt_cache_file_recovers(self) -> None:
        load_or_compute("t5", str(self.root), self._compute)
        cache_file = self.root / ".agents" / ".cache" / "t5.json"
        cache_file.write_text("{not json", encoding="utf-8")
        payload, cached = load_or_compute("t5", str(self.root), self._compute)
        self.assertFalse(cached)
        self.assertEqual(payload["n"], 2)
        # and the cache file is healed for the next read
        _, cached2 = load_or_compute("t5", str(self.root), self._compute)
        self.assertTrue(cached2)

    def test_report_content_rewrite_does_not_invalidate(self) -> None:
        # Poisoning-loop invariant: the aggregator rewrites timestamped
        # reports on every fresh compute; same-name rewrites must NOT
        # invalidate the entry it just wrote.
        _write(self.root / ".agents" / "reports" / "self-analyze.md", "v1")
        load_or_compute("t8", str(self.root), self._compute)
        _write(self.root / ".agents" / "reports" / "self-analyze.md",
               "v2 timestamp 2026-11-04")
        _, cached = load_or_compute("t8", str(self.root), self._compute)
        self.assertTrue(cached)
        self.assertEqual(self.calls, 1)

    def test_report_add_or_remove_invalidates(self) -> None:
        # doctor's reports/∩retros/ overlap check depends on the
        # filename SET, so add/remove must invalidate.
        load_or_compute("t9", str(self.root), self._compute)
        _write(self.root / ".agents" / "reports" / "new-report.md", "x")
        _, cached = load_or_compute("t9", str(self.root), self._compute)
        self.assertFalse(cached)
        self.assertEqual(self.calls, 2)

    def test_invalidate_drops_entry(self) -> None:
        load_or_compute("t6", str(self.root), self._compute)
        invalidate(str(self.root), "t6")
        _, cached = load_or_compute("t6", str(self.root), self._compute)
        self.assertFalse(cached)

    def test_corrupt_fingerprint_payload_roundtrip(self) -> None:
        # Envelope missing 'payload' key → treat as corrupt → recompute.
        fp = fingerprint(str(self.root))
        cache_file = self.root / ".agents" / ".cache" / "t7.json"
        _write(cache_file, json.dumps({"fingerprint": fp, "created": 9e12}))
        _, cached = load_or_compute("t7", str(self.root), self._compute)
        self.assertFalse(cached)


class ProjectStatusWiringTests(unittest.TestCase):
    """The doctor auto-fire and aggregator must reuse the persistent cache."""

    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        _write(self.root / ".agents" / "specs" / "a.md", "# a\n\n> 状态: draft\n")

    def tearDown(self) -> None:
        self.tempdir.cleanup()
        os.environ.pop("VIBE_NO_CACHE", None)
        import project_status

        project_status.doctor_cache.clear()

    def test_doctor_auto_fire_uses_persistent_cache(self) -> None:
        import project_status

        doctor_calls = []
        fake = {"issues": ["ISSUE-1"], "warnings": []}
        with mock.patch.object(
            project_status.doctor_project, "doctor",
            side_effect=lambda root: doctor_calls.append(root) or fake,
        ):
            r1 = project_status._run_doctor_if_needed(str(self.root))
            r2 = project_status._run_doctor_if_needed(str(self.root))
        self.assertEqual(r1, fake)
        self.assertEqual(r2, fake)
        self.assertEqual(len(doctor_calls), 1)  # second call came from cache

    def test_aggregate_signals_cached_and_json_safe(self) -> None:
        import project_status

        sa = {
            "governance_candidates": [
                {"failure_mode": "mode-x", "issue": "i", "action": "a", "priority": "high"}],
            "suggestions": [],
        }
        us = {"signals": []}
        calls = []
        with mock.patch.dict(sys.modules, {}):
            import self_analyze as sa_mod
            import upgrade_signals as us_mod
            with mock.patch.object(
                sa_mod, "analyze",
                side_effect=lambda root: calls.append("sa") or sa,
            ), mock.patch.object(
                us_mod, "analyze",
                side_effect=lambda root, **kw: calls.append("us") or us,
            ):
                a1 = project_status._aggregate_signals(str(self.root))
                a2 = project_status._aggregate_signals(str(self.root))
        self.assertEqual(len(calls), 2)  # one sa + one us, total, across both calls
        self.assertEqual(
            a1["skill_candidates"], a2["skill_candidates"])
        self.assertEqual(a1["skill_candidates"][0]["key"], "mode-x")
        # Cached payload must survive a JSON round-trip shape check.
        cache_file = self.root / ".agents" / ".cache" / "aggregate-signals.json"
        self.assertTrue(cache_file.exists())
        json.loads(cache_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
