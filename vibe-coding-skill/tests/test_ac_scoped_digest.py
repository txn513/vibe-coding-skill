"""Prose-only spec edits must not invalidate evidence (2026-12-04).

Measured: 233 commits touched a spec, 139 (59%) changed only prose/formatting —
yet all of them invalidated evidence and review, forcing a full re-verify. The
cause was `spec_digest` hashing the whole file. Evidence is too coarse to re-run
per AC (median 5 ACs per file), so the fix is the digest's scope: a second
digest over 目标 / 验收标准 / 涉及范围.

Additive: records without `AC摘要` behave exactly as before, so no migration.
"""

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import common  # noqa: E402
import set_status  # noqa: E402

SPEC = """# feat-x

> 状态: in-progress

## 目标

- 让 A 能跑

## 验收标准

- [ ] AC1 能用

## 备注

旧备注
"""


class AcDigestTests(unittest.TestCase):
    def test_prose_edit_leaves_ac_digest_unchanged(self):
        edited = SPEC.replace("旧备注", "新备注（改写措辞）")
        self.assertNotEqual(common.spec_digest(SPEC), common.spec_digest(edited))
        self.assertEqual(common.spec_ac_digest(SPEC), common.spec_ac_digest(edited))

    def test_ac_edit_changes_ac_digest(self):
        edited = SPEC.replace("- [ ] AC1 能用", "- [ ] AC1 能用且断网时降级")
        self.assertNotEqual(common.spec_ac_digest(SPEC), common.spec_ac_digest(edited))

    def test_goal_edit_changes_ac_digest(self):
        edited = SPEC.replace("让 A 能跑", "让 B 能跑")
        self.assertNotEqual(common.spec_ac_digest(SPEC), common.spec_ac_digest(edited))

    def test_unrecognised_shape_falls_back_to_whole_digest(self):
        plain = "no sections here\n"
        self.assertEqual(
            common.spec_ac_digest(plain), common.spec_digest(plain)
        )


class EvidenceStalenessTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        (Path(self.root) / ".agents" / "specs").mkdir(parents=True)
        (Path(self.root) / ".agents" / "evidence" / "feat-x").mkdir(parents=True)
        self._write_spec(SPEC)

    def tearDown(self):
        self._tmp.cleanup()

    def _write_spec(self, text):
        (Path(self.root) / ".agents" / "specs" / "feat-x.md").write_text(
            text, encoding="utf-8"
        )

    def _write_evidence(self, spec_text, with_ac=True):
        ac = f" | AC摘要: {common.spec_ac_digest(spec_text)}" if with_ac else ""
        (Path(self.root) / ".agents" / "evidence" / "feat-x" / "verify.md").write_text(
            f"> 规格: feat-x | 规格摘要: {common.spec_digest(spec_text)}{ac}\n\n"
            "```\n$ true\n0\n```\n",
            encoding="utf-8",
        )

    def test_prose_edit_keeps_evidence_fresh(self):
        self._write_evidence(SPEC)
        self._write_spec(SPEC.replace("旧备注", "新备注"))
        self.assertEqual(common.stale_evidence_files(self.root, "feat-x"), [])

    def test_ac_edit_makes_evidence_stale(self):
        self._write_evidence(SPEC)
        self._write_spec(SPEC.replace("AC1 能用", "AC1 能用且降级"))
        self.assertEqual(
            common.stale_evidence_files(self.root, "feat-x"), ["verify.md"]
        )

    def test_legacy_evidence_without_ac_digest_stays_strict(self):
        self._write_evidence(SPEC, with_ac=False)
        self._write_spec(SPEC.replace("旧备注", "新备注"))
        self.assertEqual(
            common.stale_evidence_files(self.root, "feat-x"), ["verify.md"]
        )


if __name__ == "__main__":
    unittest.main()


class ReviewGateToleranceTests(unittest.TestCase):
    """The review gate uses the same rule: prose edit keeps the approval."""

    WHOLE = common.spec_digest(SPEC)
    AC = common.spec_ac_digest(SPEC)

    def _review(self, whole, ac=None):
        line = f"> 规格: feat-x | 规格摘要: {whole}"
        if ac:
            line += f"\n> AC摘要: {ac}"
        return line + "\n\n- 结论依据: ...\n"

    def test_exact_digest_matches(self):
        self.assertTrue(
            common.artifact_digest_matches(self._review(self.WHOLE), self.WHOLE, self.AC)
        )

    def test_prose_edit_still_matches_when_ac_digest_agrees(self):
        self.assertTrue(
            common.artifact_digest_matches(
                self._review("deadbeefdeadbeef", self.AC), self.WHOLE, self.AC
            )
        )

    def test_ac_edit_does_not_match(self):
        self.assertFalse(
            common.artifact_digest_matches(
                self._review("deadbeefdeadbeef", self.AC), self.WHOLE, "ffffffffffffffff"
            )
        )

    def test_legacy_record_without_ac_digest_stays_strict(self):
        self.assertFalse(
            common.artifact_digest_matches(
                self._review("deadbeefdeadbeef"), self.WHOLE, self.AC
            )
        )


class AmendStrictnessTests(unittest.TestCase):
    """`vibe amend` must NOT get the prose tolerance (2026-12-04).

    amend is an explicit "the requirement changed" declaration, and it works by
    appending prose — so without this, amend would never warn about stale
    evidence and the two integration tests would be asserting a dead path.
    """

    def test_strict_mode_ignores_ac_tolerance(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / ".agents" / "specs").mkdir(parents=True)
            (Path(root) / ".agents" / "evidence" / "feat-x").mkdir(parents=True)
            spec_path = Path(root) / ".agents" / "specs" / "feat-x.md"
            spec_path.write_text(SPEC, encoding="utf-8")
            (Path(root) / ".agents" / "evidence" / "feat-x" / "verify.md").write_text(
                f"> 规格: feat-x | 规格摘要: {common.spec_digest(SPEC)}"
                f" | AC摘要: {common.spec_ac_digest(SPEC)}\n",
                encoding="utf-8",
            )
            # prose-only edit: tolerant mode says fresh, strict mode says stale
            spec_path.write_text(SPEC.replace("旧备注", "新备注"), encoding="utf-8")
            self.assertEqual(common.stale_evidence_files(root, "feat-x"), [])
            self.assertEqual(
                common.stale_evidence_files(root, "feat-x", strict=True), ["verify.md"]
            )
