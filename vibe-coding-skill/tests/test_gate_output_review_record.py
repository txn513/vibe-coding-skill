#!/usr/bin/env python3
from __future__ import annotations
"""Reverse probes for S2a + S4 of the gate-output proposal (2026-11-17).

S2a: review-decision landing spot must be printed BEFORE the write, and the
     advance gate must show a per-candidate table (which review file failed
     and why) instead of one generic blocker.
S4:  vibe-written audit logs (gate_stats.jsonl / ledger-gate-audit.jsonl)
     must be exempt from the review-summary "mention every file" gate, while
     an off-list .jsonl must still be enforced (reverse probe / anti-bypass).

All probes assert on OUTPUT CONTENT or gate predicates, per R-D-119:
deleting the implementation turns the probe red.
"""

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import commit  # noqa: E402
import record_review  # noqa: E402
import set_status  # noqa: E402


class S4AuditLogWhitelistTests(unittest.TestCase):
    def test_gate_stats_and_ledger_are_whitelisted(self) -> None:
        for path in (
            ".agents/gate_stats.jsonl",
            ".agents/ledger-gate-audit.jsonl",
        ):
            self.assertTrue(commit._is_governance_file(path), path)
            self.assertTrue(commit._is_auto_generated_path(path), path)

    def test_off_list_jsonl_still_enforced(self) -> None:
        """REVERSE PROBE: a renamed audit log must NOT slip through."""
        for path in (
            ".agents/OTHER.jsonl",
            ".agents/gate_stats.jsonl.bak",
            "src/gate_stats.jsonl",
        ):
            self.assertFalse(commit._is_governance_file(path), path)
            self.assertFalse(commit._is_auto_generated_path(path), path)

    def test_business_code_never_whitelisted(self) -> None:
        self.assertFalse(commit._is_governance_file("backend/api.py"))
        self.assertFalse(commit._is_auto_generated_path("backend/api.py"))


class S2aLandingSpotTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, ".agents", "specs"))
        os.makedirs(os.path.join(self.root, ".agents", "reviews"))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_spec(self) -> None:
        with open(
            os.path.join(self.root, ".agents", "specs", "demo.md"), "w",
            encoding="utf-8",
        ) as fh:
            fh.write("# demo\n\n> 状态: review\n> 风险: high\n\n**AC1**: x\n")

    def _write_pending_review(self, name="review-code-r1.md") -> str:
        path = os.path.join(self.root, ".agents", "reviews", name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(
                "# Review demo\n\n"
                "规格: demo\n"
                "| 项目 | 值 |\n| --- | --- |\n| 结论: pending |\n\n"
                "Reviewer: TBD |\n\n"
                "- 结论依据: TBD\n"
                "- 已核对的验证证据: TBD\n"
                "> Decision-Record: pending\n"
            )
        return path

    def test_landing_spot_printed_before_write(self) -> None:
        """With a pending context, record_review prints the chosen path."""
        self._write_spec()
        self._write_pending_review()
        buf = io.StringIO()
        with redirect_stdout(buf):
            record_review.record_review(
                self.root, "demo", conclusion="approved",
                basis="复查 backend/api.py:343 空指针防护覆盖 AC1",
                evidence="pytest tests/test_api.py -q 全绿",
                reviewer="reviewer-x",
            )
        out = buf.getvalue()
        self.assertIn("审查记录落点", out)
        self.assertIn("review-code-r1.md", out)
        self.assertIn("命中本 spec", out)

    def test_multiple_pending_candidates_listed(self) -> None:
        """When two pending contexts exist, the unselected one is named."""
        self._write_spec()
        self._write_pending_review("review-code-r1.md")
        self._write_pending_review("review-plan-v2.md")
        buf = io.StringIO()
        with redirect_stdout(buf):
            record_review.record_review(
                self.root, "demo", conclusion="approved",
                basis="复查 backend/api.py:343 空指针防护覆盖 AC1",
                evidence="pytest tests/test_api.py -q 全绿",
                reviewer="reviewer-x",
            )
        out = buf.getvalue()
        self.assertIn("另有 1 个 pending 候选未选中", out)
        self.assertIn("review-code-r1.md", out)
        self.assertIn("review-plan-v2.md", out)

    def test_new_context_creation_reported(self) -> None:
        """With no pending context, a new review context is created+reported."""
        self._write_spec()
        # generate_review returns a fresh path OUTSIDE reviews/ so the scan
        # finds no pending candidate (that is the "no pending" branch).
        real = os.path.join(self.root, ".agents", "new-r.md")
        with open(real, "w", encoding="utf-8") as fh:
            fh.write("规格: demo\n| 结论: pending |\n")
        with mock.patch.object(
            record_review, "generate_review", return_value=real
        ), mock.patch.object(
            record_review, "_clear_pending_review_marker"
        ), redirect_stdout(io.StringIO()) as buf:
            record_review.record_review(
                self.root, "demo", conclusion="approved",
                basis="复查 backend/api.py:343 空指针防护覆盖 AC1",
                evidence="pytest tests/test_api.py -q 全绿",
                reviewer="reviewer-x",
            )
        self.assertIn("无 pending 上下文，已新建", buf.getvalue())


class S2aCandidateTableTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, ".agents", "specs"))
        os.makedirs(os.path.join(self.root, ".agents", "reviews"))
        with open(
            os.path.join(self.root, ".agents", "specs", "demo.md"), "w",
            encoding="utf-8",
        ) as fh:
            fh.write("# demo\n> 状态: review\n> 风险: high\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_candidate_table_marks_snapshot_stale_vs_valid(self) -> None:
        """A stale-snapshot file and a valid file → ✗/✓ table with reason."""
        spec_content = open(
            os.path.join(self.root, ".agents", "specs", "demo.md"), encoding="utf-8"
        ).read()
        # Two review files bound to this spec; one will be reported stale.
        for name in ("stale.md", "valid.md"):
            with open(
                os.path.join(self.root, ".agents", "reviews", name), "w",
                encoding="utf-8",
            ) as fh:
                fh.write(
                    f"# {name}\n规格: demo\n规格摘要: d\n上下文摘要: c\n"
                    "| 结论: approved |\n"
                    "- 结论依据: 复查 backend/api.py:343 防护覆盖 AC1\n"
                    "- 已核对的验证证据: pytest -q\n"
                )
        with mock.patch.object(set_status, "spec_digest", return_value="d"), \
             mock.patch.object(set_status, "project_context_digest", return_value="c"), \
             mock.patch.object(set_status, "git_snapshot", return_value={"snapshot": "NEWSNAP", "worktree": "clean"}), \
             mock.patch.object(set_status, "_review_decision_valid", return_value=True), \
             mock.patch.object(set_status, "review_provenance_status", return_value="valid"), \
             mock.patch.object(set_status, "_snapshot_recent_enough", side_effect=lambda t, max_age_seconds=1800: "valid.md" in t):
            lines = set_status._review_candidates_diagnostic(
                self.root, "demo", spec_content
            )
        joined = "\n".join(lines)
        self.assertIn("stale.md", joined)
        self.assertIn("valid.md", joined)
        self.assertIn("Snapshot 过期", joined)
        self.assertIn("✓ 通过", joined)

    def test_candidate_table_is_spec_scoped(self) -> None:
        """Review files for a different spec are excluded."""
        with open(
            os.path.join(self.root, ".agents", "reviews", "other.md"), "w",
            encoding="utf-8",
        ) as fh:
            fh.write("规格: other-spec\n| 结论: approved |\n")
        lines = set_status._review_candidates_diagnostic(
            self.root, "demo", "# demo\n> 状态: review\n"
        )
        self.assertEqual(lines, [])


if __name__ == "__main__":
    unittest.main()
