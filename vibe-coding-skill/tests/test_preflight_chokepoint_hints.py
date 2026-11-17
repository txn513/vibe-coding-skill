#!/usr/bin/env python3
from __future__ import annotations
"""Reverse probes for the preflight-skipped fix (2026-11-17, P1-P5).

`vibe preflight` was measured at 0 executions despite appearing 8+ times:
it is an optional command, so agents hand-writing a spec never see the
gate list. The fix moves that information onto the UNAVOIDABLE paths:

  P1  failure output  -> "后续硬门（尚未校验）" full remaining sequence
  P2  success output  -> "➡️ 下一跳" one-line next-hop preview
  P3  review gate     -> precise "Snapshot 已过期" reason (not generic 5-field)
  P4  vibe status     -> aggregate rejection counts from gate_stats.jsonl
  P5  success output  -> NO stale "💡 推进前预检" line

Every probe asserts on OUTPUT CONTENT, not on a function merely existing,
per the R-D-119 "gate must have teeth" discipline: deleting the
implementation turns the corresponding probe red.
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import set_status  # noqa: E402
import project_status  # noqa: E402


class _Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, ".agents", "specs"))
        with open(
            os.path.join(self.root, ".agents", "workflow.json"), "w",
            encoding="utf-8",
        ) as fh:
            fh.write(
                '{"commands": {"verify": [], "release": [], "observe": []}, '
                '"plan_eval": {"required": true}}'
            )
        subprocess.run(["git", "init", "-q"], cwd=self.root, capture_output=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_spec(self, status: str, risk: str = "high") -> None:
        with open(
            os.path.join(self.root, ".agents", "specs", "demo.md"), "w",
            encoding="utf-8",
        ) as fh:
            fh.write(
                f"# demo\n\n> 状态: {status}\n> 风险: {risk}\n\n**AC1**: x\n"
            )


class P1FailureOutputTests(_Fixture):
    def test_rejection_shows_current_blockers_and_later_gates(self) -> None:
        """spec-ready -> in-progress (high risk, plan_eval): failure shows both.

        Chosen because the failed hop has LATER gates (review/released/done),
        so the P1 full-sequence hint has something to print. Using a terminal
        target like `done` would leave no later gates by design.
        """
        self._write_spec("spec-ready")
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = set_status.set_status(self.root, "demo", "in-progress")
        out = buf.getvalue()
        self.assertIsNone(result, "gate must still reject")
        self.assertIn("❌", out, "current-hop blocker still shown")
        self.assertIn("后续硬门（尚未校验", out, "P1: later full sequence")
        self.assertIn("→ review:", out)
        self.assertIn("→ released:", out)
        self.assertIn("→ done:", out)

    def test_no_later_gates_hint_when_failed_hop_is_terminal(self) -> None:
        """A failure on the last hop has no later gates (no false promise)."""
        self._write_spec("released", risk="low")
        with mock.patch.object(set_status, "_has_approved_review", return_value=(False, None)):
            buf = io.StringIO()
            with redirect_stdout(buf):
                set_status.set_status(self.root, "demo", "done")
        self.assertNotIn("后续硬门", buf.getvalue())


class P2P5SuccessOutputTests(_Fixture):
    def test_inprogress_success_shows_remaining_and_no_stale_hint(self) -> None:
        """spec-ready -> in-progress: remaining list, no 💡 preflight."""
        self._write_spec("spec-ready", risk="low")
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = set_status.set_status(self.root, "demo", "in-progress")
        out = buf.getvalue()
        self.assertEqual(result, "in-progress")
        self.assertIn("剩余硬门 (in-progress → done):", out)
        self.assertNotIn("💡 推进前预检", out, "P5: stale hint must be gone")

    def test_non_inprogress_success_shows_one_line_next_hop(self) -> None:
        """review -> released on HIGH risk: 1-line ➡️ preview of `done`.

        Isolate the review predicate so the probe tests the OUTPUT layer,
        not review-file construction. high risk keeps a `done` gate so the
        next-hop preview has a target.
        """
        self._write_spec("review", risk="high")
        with mock.patch.object(
            set_status, "_has_approved_review", return_value=(True, None)
        ), mock.patch.object(
            set_status, "_has_current_evidence", return_value=True
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                result = set_status.set_status(self.root, "demo", "released")
        out = buf.getvalue()
        self.assertEqual(result, "released", f"unexpected blockers: {out}")
        self.assertIn("➡️ 下一跳 → done", out)
        self.assertNotIn("💡 推进前预检", out)


class P3SnapshotReasonTests(_Fixture):
    """Snapshot staleness as the ONLY failing condition must say so.

    Build a real approved review file via generate_review + record_review,
    then monkeypatch only the snapshot-freshness helpers and every OTHER
    predicate to green. Asserts the NEW branch returns the precise reason.
    """

    def _approved_review(self) -> str:
        import generate_review
        import record_review

        out = generate_review.generate_review(self.root, "demo", "reviewer-x")
        # builder activity makes separation pass for high risk
        activity = os.path.join(self.root, ".agents", "activity.md")
        with open(activity, "w", encoding="utf-8") as fh:
            fh.write(
                "| ts | spec | event | role |\n"
                "| --- | --- | --- | --- |\n"
                "| 2026-11-17T00:00:00Z | demo | in-progress → review | builder-x |\n"
            )
        with redirect_stdout(io.StringIO()):
            record_review.record_review(
                self.root, "demo",
                conclusion="approved",
                basis="复查 backend/api.py:343 的空指针防护，覆盖 AC1",
                evidence="pytest tests/test_api.py -q 全绿",
                reviewer="reviewer-x",
            )
        return out

    def _call_predicate(self) -> tuple[bool, str | None]:
        self._write_spec("review")
        with open(
            os.path.join(self.root, ".agents", "specs", "demo.md"),
            encoding="utf-8",
        ) as fh:
            content = fh.read()
        workflow, _ = set_status.ensure_workflow(self.root)
        profile = set_status.risk_profile(self.root, content)
        # Need a genuine review file present in reviews/ (the predicate scans
        # that dir); generate_review writes it there.
        review_path = Path(self._approved_review())
        review_text = review_path.read_text(encoding="utf-8")
        import re
        rec_spec = re.search(r"规格摘要: (\S+)", review_text)
        rec_ctx = re.search(r"上下文摘要: (\S+)", review_text)
        found_spec = rec_spec.group(1) if rec_spec else ""
        found_ctx = rec_ctx.group(1) if rec_ctx else ""
        # Snapshot stale; everything else green. Digest mocks return exactly
        # what the review recorded, so the "all 5 fields present" branch can
        # be isolated from snapshot staleness.
        with mock.patch.object(set_status, "spec_digest", return_value=found_spec), \
             mock.patch.object(set_status, "project_context_digest", return_value=found_ctx), \
             mock.patch.object(set_status, "_identity_matches", return_value=True), \
             mock.patch.object(set_status, "_review_decision_valid", return_value=True), \
             mock.patch.object(set_status, "review_provenance_status", return_value="valid"), \
             mock.patch.object(set_status, "_snapshot_recent_enough", return_value=False), \
             mock.patch.object(set_status, "git_snapshot", return_value={"snapshot": "NEW-SNAPSHOT", "worktree": "clean", "commit": "x"}), \
             mock.patch.object(set_status, "_last_actor", return_value="builder-x"), \
             mock.patch.dict(profile, {"require_clean_worktree": False}):
            return set_status._has_approved_review(
                self.root, "demo", content, profile, workflow
            )

    def test_snapshot_only_failure_returns_precise_reason(self) -> None:
        ok, reason = self._call_predicate()
        self.assertFalse(ok)
        self.assertIsNotNone(reason, "a snapshot-only failure MUST return a reason")
        assert reason is not None
        self.assertIn("Snapshot 已过期", reason)
        self.assertIn("5 段必备字段均已齐", reason)
        self.assertIn("重跑 review", reason)
        self.assertIn("不要手改 Snapshot/Created-At", reason)

    def test_precise_reason_is_not_generic_checklist(self) -> None:
        _ok, reason = self._call_predicate()
        self.assertIsNotNone(reason)
        assert reason is not None
        self.assertNotIn("5 段必备字段缺失", reason)
        self.assertIn("Snapshot 已过期", reason)


class P4RejectionStatsTests(_Fixture):
    def test_aggregates_counts_per_spec_and_code(self) -> None:
        stats_path = os.path.join(self.root, ".agents", "gate_stats.jsonl")
        rows = [
            {"ts": "t1", "spec": "demo", "target": "in-progress",
             "blocking": 1, "codes": ["plan-eval-missing"]},
            {"ts": "t2", "spec": "demo", "target": "released",
             "blocking": 1, "codes": ["review-not-approved"]},
            {"ts": "t3", "spec": "demo", "target": "released",
             "blocking": 2, "codes": ["review-not-approved", "builder-identity"]},
            {"ts": "t4", "spec": "other", "target": "done",
             "blocking": 1, "codes": ["review-not-approved"]},
        ]
        with open(stats_path, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")

        stats = project_status.gate_rejection_stats(self.root)
        self.assertEqual(stats["total"], 4)
        by_spec = {s["spec"]: s for s in stats["specs"]}
        self.assertEqual(by_spec["demo"]["count"], 3)
        self.assertEqual(by_spec["other"]["count"], 1)
        self.assertIn("review-not-approved",
                      dict(by_spec["demo"]["top_codes"]))
        self.assertEqual(stats["top_codes"][0], ("review-not-approved", 3))

    def test_skips_malformed_lines(self) -> None:
        stats_path = os.path.join(self.root, ".agents", "gate_stats.jsonl")
        with open(stats_path, "w", encoding="utf-8") as fh:
            fh.write('{"spec": "demo", "codes": ["x"]}\n')
            fh.write("{broken json\n")
            fh.write("\n")
        stats = project_status.gate_rejection_stats(self.root)
        self.assertEqual(stats["total"], 1)

    def test_missing_file_returns_empty(self) -> None:
        stats = project_status.gate_rejection_stats(self.root)
        self.assertEqual(stats["total"], 0)
        self.assertEqual(stats["specs"], [])

    def test_print_shows_metric_and_top_reason(self) -> None:
        stats_path = os.path.join(self.root, ".agents", "gate_stats.jsonl")
        with open(stats_path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"spec": "demo", "codes": ["review-not-approved"]}) + "\n")
        buf = io.StringIO()
        with redirect_stdout(buf):
            project_status._print_gate_rejection_stats(self.root)
        out = buf.getvalue()
        self.assertIn("门禁拒绝记录: 共 1 次", out)
        self.assertIn("review-not-approved", out)


if __name__ == "__main__":
    unittest.main()
