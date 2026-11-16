#!/usr/bin/env python3
"""Tests for audit B4 (feat-review-provenance, 2026-11-04).

`Reviewer:` is a self-reported string; the advance gate compares it
with string equality — catches typos, not forged independence (G1-3).
B4 adds machine-verifiable provenance to review records:

  - generate_review stamps Gen-Provenance (pid/utc/session/tokens)
  - record_review stamps Decision-Provenance with an integrity digest;
    the claimed session file is MACHINE-CHECKED (must exist and
    reference the review context file) — a session that never opened
    the material cannot satisfy it
  - set_status released gate: present-but-broken provenance (tampered
    after write) blocks; absent (legacy) is advisory only

Reverse probes per the roadmap's exit criteria (deliberate violation →
red), and R-D-190 honest scope: token summary is self-reported by
design (no host API to verify it); the digest binds whichever value
was recorded so post-hoc edits are detectable.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
# tests/ itself is not a package; import the B1 fixture module by path dir
sys.path.insert(0, str(Path(__file__).resolve().parent))

import generate_review  # noqa: E402
from common import build_review_provenance, review_provenance_status  # noqa: E402
from generate_review import generate_review  # noqa: E402
from record_review import record_review  # noqa: E402

import contextlib
import io

import init_project  # noqa: E402
import generate_plan  # noqa: E402
import generate_review as generate_review_mod  # noqa: E402
import record_evidence  # noqa: E402
import set_status  # noqa: E402

from test_workflow import VALID_SPEC, VALID_SPEC_AC_ALL  # noqa: E402

from test_record_review_gate import CANONICAL, DRIFTED  # reuse fixtures  # noqa: E402


def _write_review(project: Path, body: str, name: str = "2026-11-04-alpha.md") -> Path:
    reviews = project / ".agents" / "reviews"
    reviews.mkdir(parents=True, exist_ok=True)
    path = reviews / name
    path.write_text(body, encoding="utf-8")
    return path


class ReviewProvenanceStatusTests(unittest.TestCase):
    def test_absent_for_legacy_record(self) -> None:
        self.assertEqual(review_provenance_status(CANONICAL), "absent")

    def test_valid_for_fresh_stamp(self) -> None:
        line = build_review_provenance(4242, "2026-11-04T05:00:00Z",
                                       "/tmp/s.json", "abcd1234abcd1234", "in:12k out:3k")
        self.assertEqual(review_provenance_status(CANONICAL + line + "\n"), "valid")

    def test_invalid_when_tampered(self) -> None:
        line = build_review_provenance(4242, "2026-11-04T05:00:00Z",
                                       "/tmp/s.json", "abcd1234abcd1234", "none")
        tampered = (CANONICAL + line + "\n").replace("rec-pid=4242", "rec-pid=9999")
        self.assertEqual(review_provenance_status(tampered), "invalid")

    def test_invalid_when_session_digest_edited(self) -> None:
        line = build_review_provenance(1, "t", "s", "aaaaaaaaaaaaaaaa", "none")
        tampered = (CANONICAL + line + "\n").replace(
            "session-digest=aaaaaaaaaaaaaaaa", "session-digest=bbbbbbbbbbbbbbbb"
        )
        self.assertEqual(review_provenance_status(tampered), "invalid")


class GenerateReviewProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name) / "proj"
        (self.project / ".agents" / "specs").mkdir(parents=True)
        (self.project / ".agents" / "specs" / "alpha.md").write_text(
            "# alpha\n> 状态: review\n", encoding="utf-8"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_gen_provenance_line_stamped_with_pid(self) -> None:
        out = generate_review(str(self.project), "alpha", "reviewer-x")
        self.assertIsNotNone(out)
        text = Path(out).read_text(encoding="utf-8")
        self.assertIn(f"Gen-Provenance: pid={os.getpid()} ", text)
        self.assertIn("utc=20", text)
        self.assertIn("session=none", text)

    def test_session_file_recorded_when_provided(self) -> None:
        session = self.project / "session.jsonl"
        session.write_text("transcript", encoding="utf-8")
        out = generate_review(str(self.project), "alpha", "reviewer-x",
                              session_file=str(session))
        text = Path(out).read_text(encoding="utf-8")
        self.assertIn(f"session={session}", text)

    def test_env_fallback(self) -> None:
        old = dict(os.environ)
        try:
            os.environ["VIBE_REVIEW_SESSION_FILE"] = "/tmp/env-session.jsonl"
            os.environ["VIBE_REVIEW_TOKEN_SUMMARY"] = "in:1k out:2k"
            out = generate_review(str(self.project), "alpha", "reviewer-x")
        finally:
            os.environ.clear()
            os.environ.update(old)
        text = Path(out).read_text(encoding="utf-8")
        self.assertIn("session=/tmp/env-session.jsonl", text)
        self.assertIn("tokens=in:1k out:2k", text)


class RecordReviewProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name) / "proj"
        (self.project / ".agents").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_pending(self) -> Path:
        return _write_review(self.project, CANONICAL)

    def _record(self, **kw) -> str | None:
        return record_review(
            str(self.project), "alpha",
            conclusion="approved",
            basis="复查 backend/api.py:343 的空指针防护，覆盖 AC1",
            evidence="pytest tests/test_api.py -q 全绿",
            reviewer="lance",
            **kw,
        )

    def test_no_session_stamps_none_provenance(self) -> None:
        self._write_pending()
        out = self._record()
        self.assertIsNotNone(out)
        text = Path(out).read_text(encoding="utf-8")
        self.assertIn("> Decision-Provenance: rec-pid=", text)
        self.assertIn("session=none", text)
        self.assertEqual(review_provenance_status(text), "valid")

    def test_valid_session_file_stamped_with_digest(self) -> None:
        review_path = self._write_pending()
        session = self.project / "session.jsonl"
        session.write_text(
            f"reviewer opened {review_path.name} and reviewed AC1",
            encoding="utf-8",
        )
        out = self._record(session_file=str(session), token_summary="in:2k out:1k")
        text = Path(out).read_text(encoding="utf-8")
        self.assertIn(f"session={session}", text)
        self.assertIn("tokens=in:2k out:1k", text)
        self.assertRegex(text, r"session-digest=[0-9a-f]{16}")
        self.assertEqual(review_provenance_status(text), "valid")

    def test_missing_session_file_rejected(self) -> None:
        self._write_pending()
        with self.assertRaises(ValueError) as ctx:
            self._record(session_file="/nonexistent/session.jsonl")
        self.assertIn("不存在", str(ctx.exception))
        # nothing was stamped — record must not be half-written as valid
        reviews = list((self.project / ".agents" / "reviews").glob("*.md"))
        for path in reviews:
            self.assertNotIn("Decision-Provenance", path.read_text(encoding="utf-8"))

    def test_session_file_not_referencing_review_rejected(self) -> None:
        review_path = self._write_pending()
        session = self.project / "unrelated.jsonl"
        session.write_text("chatting about the weather", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            self._record(session_file=str(session))
        self.assertIn("未引用", str(ctx.exception))
        self.assertIn(review_path.name, str(ctx.exception))

    def test_rejection_error_gives_copyable_fix_line(self) -> None:
        """B4-B: rejection must show an actionable, copyable fix (GATE-F4 style)."""
        review_path = self._write_pending()
        session = self.project / "unrelated.jsonl"
        session.write_text("chatting about the weather", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            self._record(session_file=str(session))
        msg = str(ctx.exception)
        self.assertIn(f"> review_context: {review_path.name}", msg)
        self.assertIn("> review_context: auto", msg)

    def test_review_context_auto_declaration_accepted(self) -> None:
        """B4-A: `> review_context: auto` binds a real session to the
        spec-resolved context without hardcoding its timestamped filename.
        Not a bypass: session must exist and carry the declaration.
        """
        review_path = self._write_pending()
        session = self.project / "session-auto.md"
        session.write_text(
            "# Review Session\n> spec: alpha\n"
            "> review_context: auto（本次 advance 生成的审查上下文）\n"
            "reviewed AC1, looked at backend/api.py:343\n",
            encoding="utf-8",
        )
        out = self._record(session_file=str(session))
        self.assertIsNotNone(out)
        self.assertEqual(Path(out).name, review_path.name)
        text = Path(out).read_text(encoding="utf-8")
        self.assertIn("session=", text)
        self.assertEqual(review_provenance_status(text), "valid")

    def test_auto_declaration_without_session_file_still_requires_session(self) -> None:
        """Even with `auto` in a review file, missing --session-file is rejected."""
        self._write_pending()
        with self.assertRaises(ValueError):
            self._record(session_file="/nonexistent/no-session.md")

    def test_tampered_provenance_detected_after_write(self) -> None:
        self._write_pending()
        out = self._record()
        text = Path(out).read_text(encoding="utf-8")
        tampered = text.replace("session=none", "session=/tmp/fake.jsonl")
        Path(out).write_text(tampered, encoding="utf-8")
        self.assertEqual(review_provenance_status(tampered), "invalid")


class ReleasedGateProvenanceWiringTests(unittest.TestCase):
    """End-to-end: drive the released gate like WorkflowTests does.

    - legacy review (no provenance) → released still succeeds, advisory
      marker printed (history read-only)
    - fresh review with a verified session file → succeeds, no marker
    - provenance tampered after write → released BLOCKS with an
      actionable reason (reverse probe: deliberate violation → red)
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name) / "proj"
        init_project.init_project(str(self.project), "web")
        self._drive_to_review()
        generate_review_mod.generate_review(str(self.project), "example")
        record_evidence.record_evidence(
            str(self.project), "example", "release", "not-applicable",
            "this project has no separate release step",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _drive_to_review(self) -> None:
        spec = self.project / ".agents" / "specs" / "example.md"
        spec.write_text(
            VALID_SPEC.format(status="spec-ready"), encoding="utf-8"
        )
        generate_plan.generate_plan(str(self.project), "example")
        self.assertEqual(
            set_status.set_status(str(self.project), "example", "in-progress"),
            "in-progress",
        )
        record_evidence.record_evidence(
            str(self.project), "example", "verify", "passed",
            f"project checks passed，覆盖 {VALID_SPEC_AC_ALL}",
        )
        self.assertEqual(
            set_status.set_status(str(self.project), "example", "review"),
            "review",
        )

    def _approve(self, **kw) -> str | None:
        return record_review(
            str(self.project), "example", "approved",
            "scope and behavior reviewed at api.py:343 "
            "(final-fix path, see .agents/reviews/review.md)",
            "project checks passed",
            "reviewer-a",
            **kw,
        )

    def _advance_released(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = set_status.set_status(
                str(self.project), "example", "released"
            )
        return result, output.getvalue()

    def test_legacy_review_passes_with_absent_advisory(self) -> None:
        review_path = Path(self._approve())
        # Simulate a pre-B4 record: strip the provenance line. The
        # Decision-Record digest covers only the 4 payload fields, so the
        # remaining record still validates (exactly what legacy files
        # look like).
        stripped = "\n".join(
            ln for ln in review_path.read_text(encoding="utf-8").splitlines()
            if "Decision-Provenance:" not in ln
        ) + "\n"
        review_path.write_text(stripped, encoding="utf-8")
        self.assertEqual(review_provenance_status(stripped), "absent")
        result, text = self._advance_released()
        self.assertEqual(result, "released")
        self.assertIn("vibe:review_provenance: absent", text)

    def test_provenanced_review_passes_without_advisory(self) -> None:
        review_path = Path(
            sorted(
                (self.project / ".agents" / "reviews").glob("review-*.md")
            )[-1]
        )
        session = self.project / "session.jsonl"
        session.write_text(
            f"independent session opened {review_path.name}", encoding="utf-8"
        )
        self._approve(session_file=str(session), token_summary="in:9k out:1k")
        result, text = self._advance_released()
        self.assertEqual(result, "released")
        self.assertNotIn("vibe:review_provenance: absent", text)

    def test_tampered_provenance_blocks_released(self) -> None:
        review_path = Path(self._approve())
        text = review_path.read_text(encoding="utf-8")
        tampered = text.replace("session=none", "session=/tmp/forged.jsonl")
        review_path.write_text(tampered, encoding="utf-8")
        self.assertEqual(review_provenance_status(tampered), "invalid")
        result, _ = self._advance_released()
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
