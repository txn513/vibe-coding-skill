#!/usr/bin/env python3
from __future__ import annotations
"""Tests for audit C3 (feat-digest-cascade-autorefresh, 2026-11-04)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import digest_cascade  # noqa: E402
from common import spec_digest  # noqa: E402

SPEC_V1 = """> 状态: in-progress

# demo spec

验收标准: A1 正常
"""
SPEC_V2 = """> 状态: in-progress

# demo spec

验收标准: A1 正常运行
"""


def _plan(digest: str) -> str:
    return f"# plan\n\n> 规格: demo | 规格摘要: {digest} | 上下文摘要: x | 结论: pending\n"


def _evidence(digest: str) -> str:
    return f"# demo — verify\n\n> 规格: demo | 规格摘要: {digest} | 阶段: verify | 结果: passed\n\n## 证据\n\nok\n"


class DigestCascadeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / ".agents" / "specs").mkdir(parents=True)
        (self.root / ".agents" / "plans").mkdir(parents=True)
        (self.root / ".agents" / "evidence" / "demo").mkdir(parents=True)
        (self.root / ".agents" / "reviews").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_all(self, spec_text: str, digest: str) -> None:
        (self.root / ".agents" / "specs" / "demo.md").write_text(spec_text, encoding="utf-8")
        (self.root / ".agents" / "plans" / "demo.md").write_text(_plan(digest), encoding="utf-8")
        (self.root / ".agents" / "evidence" / "demo" / "verify.md").write_text(
            _evidence(digest), encoding="utf-8")
        (self.root / ".agents" / "reviews" / "review-1.md").write_text(
            _evidence(digest).replace("verify", "review"), encoding="utf-8")

    def test_dry_run_reports_without_writing(self) -> None:
        old = spec_digest(SPEC_V1)
        self._write_all(SPEC_V1, old)
        (self.root / ".agents" / "specs" / "demo.md").write_text(SPEC_V2, encoding="utf-8")
        result = digest_cascade.cascade(str(self.root), "demo", apply=False)
        self.assertEqual(len(result["touched"]), 3)
        self.assertFalse(result["applied"])
        # files untouched
        content = (self.root / ".agents" / "plans" / "demo.md").read_text(encoding="utf-8")
        self.assertIn(old, content)

    def test_apply_rewrites_all_three_kinds_with_marker(self) -> None:
        old = spec_digest(SPEC_V1)
        self._write_all(SPEC_V1, old)
        (self.root / ".agents" / "specs" / "demo.md").write_text(SPEC_V2, encoding="utf-8")
        result = digest_cascade.cascade(str(self.root), "demo", apply=True)
        self.assertEqual(len(result["touched"]), 3)
        kinds = {info["kind"] for info in result["touched"]}
        self.assertEqual(kinds, {"plan", "evidence", "review"})
        current = spec_digest(SPEC_V2)
        for rel in (".agents/plans/demo.md", ".agents/evidence/demo/verify.md",
                    ".agents/reviews/review-1.md"):
            content = (self.root / rel).read_text(encoding="utf-8")
            self.assertIn(current, content)
            self.assertIn("vibe:digest-cascade:", content)
            self.assertIn(f"refreshed=3", content)

    def test_already_consistent_files_are_skipped(self) -> None:
        current = spec_digest(SPEC_V1)
        self._write_all(SPEC_V1, current)
        result = digest_cascade.cascade(str(self.root), "demo", apply=True)
        self.assertEqual(result["touched"], [])
        self.assertEqual(result["skipped"], 3)

    def test_unbound_review_files_not_touched(self) -> None:
        old = spec_digest(SPEC_V1)
        self._write_all(SPEC_V1, old)
        (self.root / ".agents" / "specs" / "demo.md").write_text(SPEC_V2, encoding="utf-8")
        other = self.root / ".agents" / "reviews" / "review-other.md"
        other.write_text("> 规格: other-spec | 规格摘要: aaa\n", encoding="utf-8")
        result = digest_cascade.cascade(str(self.root), "demo", apply=True)
        self.assertEqual(len(result["touched"]), 3)  # other-review untouched
        self.assertIn("other-spec", other.read_text(encoding="utf-8"))

    def test_missing_spec_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            digest_cascade.cascade(str(self.root), "ghost", apply=False)

    def test_cli_registered_in_vibe(self) -> None:
        src = (SCRIPTS / "vibe.py").read_text(encoding="utf-8")
        self.assertIn('"digest-cascade"', src)

    def test_amend_wires_cascade_for_non_destructive(self) -> None:
        src = (SCRIPTS / "spec_amend.py").read_text(encoding="utf-8")
        self.assertIn("digest_cascade", src)
        self.assertIn("not is_destructive", src)


if __name__ == "__main__":
    unittest.main()
