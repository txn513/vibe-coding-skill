#!/usr/bin/env python3
from __future__ import annotations
"""Tests for audit A3 (chore-agents-archive-gc, 2026-11-04).

Covers: dry-run default (no mutation), keep-N by recency, protected
dirs and archive-stale stamp dirs never packed, tar+manifest roundtrip,
member verification, single-spec restore, CLI wiring in vibe.py.
"""

import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import gc_agents_archive  # noqa: E402


def _touch(path: Path, mtime: float, content: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    os.utime(path, (mtime, mtime))


class GcAgentsArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.archive = self.root / ".agents" / "archive"
        base = 1_700_000_000.0
        # 60 spec dirs: spec-00..spec-59, newer spec = higher index
        for i in range(60):
            _touch(self.archive / f"spec-{i:02d}" / "evidence" / "v1.md",
                   base + i)
        # functional dirs that must never be packed
        _touch(self.archive / "skill-upgrade-candidates" / "cand-1.md", base)
        _touch(self.archive / "prune" / "log.md", base)
        _touch(self.archive / "changelogs" / "v1.md", base)
        _touch(self.archive / "reports" / "r.md", base)
        # an archive-stale stamp dir
        _touch(self.archive / "20261103T023540Z" / "manifest.json", base)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _plans(self, keep: int = 10) -> dict:
        return gc_agents_archive.plan_gc(str(self.root), keep=keep)

    # ---------- classification ----------

    def test_protected_dirs_never_packed(self) -> None:
        plan = self._plans()
        for protected in ("skill-upgrade-candidates", "prune",
                          "changelogs", "reports"):
            self.assertNotIn(protected, plan["pack"])
            self.assertIn(protected, plan["protected"])

    def test_stamp_dirs_not_packed(self) -> None:
        plan = self._plans()
        self.assertNotIn("20261103T023540Z", plan["pack"])
        self.assertIn("20261103T023540Z", plan["stamps"])

    def test_keep_n_newest_by_recency(self) -> None:
        plan = self._plans(keep=10)
        # newest 10 survive (spec-50..59), oldest 50 packed
        self.assertEqual(len(plan["keep"]), 10)
        self.assertIn("spec-59", plan["keep"])
        self.assertNotIn("spec-49", plan["keep"])
        self.assertEqual(len(plan["pack"]), 50)
        self.assertIn("spec-00", plan["pack"])
        self.assertNotIn("spec-59", plan["pack"])

    def test_plan_reports_sizes(self) -> None:
        plan = self._plans(keep=0)
        self.assertEqual(plan["pack_files"], 60)
        self.assertGreater(plan["pack_bytes"], 0)

    # ---------- dry-run semantics ----------

    def test_plan_gc_is_read_only(self) -> None:
        before = sorted(str(p.relative_to(self.root))
                        for p in self.root.rglob("*"))
        self._plans(keep=5)
        after = sorted(str(p.relative_to(self.root))
                       for p in self.root.rglob("*"))
        self.assertEqual(before, after)

    def test_main_without_apply_leaves_tree_untouched(self) -> None:
        rc = gc_agents_archive.main([str(self.root)])
        self.assertEqual(rc, 0)
        self.assertTrue((self.archive / "spec-00" / "evidence" / "v1.md").exists())
        self.assertFalse((self.archive / "gc").exists())

    # ---------- apply ----------

    def test_apply_packs_and_removes_only_packed_dirs(self) -> None:
        result = gc_agents_archive.gc_archive(str(self.root), keep=10)
        self.assertTrue(result["applied"])
        # kept dirs untouched
        self.assertTrue((self.archive / "spec-59" / "evidence" / "v1.md").exists())
        # packed dirs gone
        self.assertFalse((self.archive / "spec-00").exists())
        self.assertTrue((self.archive / "spec-49").exists() is False)
        # protected + stamp survive
        self.assertTrue((self.archive / "skill-upgrade-candidates" / "cand-1.md").exists())
        self.assertTrue((self.archive / "20261103T023540Z" / "manifest.json").exists())
        # exactly one tarball + one manifest
        gc_files = sorted(p.name for p in (self.archive / "gc").iterdir())
        self.assertEqual(len([f for f in gc_files if "-gc.tar." in f]), 1)
        self.assertEqual(len([f for f in gc_files if f.endswith("-manifest.json")]), 1)

    def test_tarball_roundtrip_content_identical(self) -> None:
        original = {
            str(p.relative_to(self.archive)): p.read_text(encoding="utf-8")
            for p in self.root.rglob("*")
            if p.is_file() and "spec-0" in str(p) and "spec-1" not in str(p)
        }
        gc_agents_archive.gc_archive(str(self.root), keep=10)
        tar_path = next((self.archive / "gc").glob("*-gc.tar.*"))
        with tarfile.open(tar_path, mode="r") as tar:
            extracted = {
                m.name: tar.extractfile(m).read().decode("utf-8")
                for m in tar.getmembers() if m.isfile()
            }
        for rel, content in original.items():
            self.assertIn(rel, extracted)
            self.assertEqual(extracted[rel], content)

    def test_manifest_maps_spec_to_members(self) -> None:
        gc_agents_archive.gc_archive(str(self.root), keep=10)
        manifest_path = next(
            (self.archive / "gc").glob("*-gc-manifest.json"))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        specs = {e["spec"] for e in manifest["packed"]}
        self.assertIn("spec-00", specs)
        self.assertNotIn("spec-59", specs)
        tar_rel = manifest["tar"]
        self.assertTrue((self.root / tar_rel).exists())

    def test_second_gc_no_op_when_nothing_cold(self) -> None:
        gc_agents_archive.gc_archive(str(self.root), keep=10)
        result = gc_agents_archive.gc_archive(str(self.root), keep=10)
        self.assertEqual(result["pack"], [])
        self.assertIsNone(result["tar"])

    # ---------- restore ----------

    def test_restore_single_spec(self) -> None:
        gc_agents_archive.gc_archive(str(self.root), keep=10)
        restored = gc_agents_archive.restore_spec(str(self.root), "spec-03")
        self.assertIsNotNone(restored)
        self.assertTrue(
            (self.archive / "spec-03" / "evidence" / "v1.md").exists())

    def test_restore_refuses_to_clobber_existing(self) -> None:
        gc_agents_archive.gc_archive(str(self.root), keep=10)
        result = gc_agents_archive.restore_spec(str(self.root), "spec-59")
        self.assertIsNone(result)  # spec-59 was kept, dir still exists

    def test_restore_unknown_spec_returns_none(self) -> None:
        gc_agents_archive.gc_archive(str(self.root), keep=10)
        self.assertIsNone(gc_agents_archive.restore_spec(str(self.root), "nope"))

    # ---------- CLI wiring ----------

    def test_vibe_cli_registers_gc_archive(self) -> None:
        src = (SCRIPTS / "vibe.py").read_text(encoding="utf-8")
        self.assertIn('"gc-archive"', src)
        self.assertIn("gc-archive", src)


if __name__ == "__main__":
    unittest.main()
