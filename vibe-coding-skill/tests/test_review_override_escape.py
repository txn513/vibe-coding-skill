#!/usr/bin/env python3
from __future__ import annotations
"""Reverse probes for the dead override escape hatch (2026-11-22).

`vibe review-decision --role override_approver` was validated and then
DISCARDED: record_review only substituted Reviewer/basis/evidence, so the
record kept the template's `Role: reviewer`. set_status reads Role FROM THE
RECORD, so `_identity_matches` never saw "override_approver" and the escape
failed with "reviewer 身份不匹配" every single time — the agent could re-run
the command forever and never get through. The only remaining path was
`--force` with a fake "emergency" reason, i.e. the gate forced dishonest
audit records.

What the fix must guarantee:
  1. the declared role is persisted where the gate reads it;
  2. the override reason survives (audit trail), it used to be dropped;
  3. the digest stays backward compatible (existing records still validate);
  4. the role is tamper-evident for non-default values (hand-flipping
     `Role: reviewer` -> `override_approver` must FAIL, not unlock);
  5. the identity-mismatch message no longer offers "把 roles.reviewer 改成
     记录中的身份" as an equal option (that permanently kills independence).

Every assertion is on content/behaviour, so deleting the fix turns them red.
"""

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import generate_review  # noqa: E402
import record_review  # noqa: E402
import set_status  # noqa: E402

BASIS = "复查 backend/api.py:343 的空指针防护，覆盖 AC1"
EVIDENCE = "pytest tests/test_api.py -q 全绿"


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        subprocess.run(["git", "init", "-q"], cwd=self.root, capture_output=True)
        os.makedirs(os.path.join(self.root, ".agents", "specs"))
        with open(
            os.path.join(self.root, ".agents", "workflow.json"), "w",
            encoding="utf-8",
        ) as fh:
            json.dump({
                "commands": {"verify": [], "release": [], "observe": []},
                "roles": {
                    "reviewer": "pi-agent-independent-session",
                    "builder": "lance",
                    "override_approver": "lance",
                },
            }, fh)
        with open(
            os.path.join(self.root, ".agents", "specs", "demo.md"), "w",
            encoding="utf-8",
        ) as fh:
            fh.write("# demo\n\n> 状态: review\n> 风险: low\n\n**AC1**: x\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _record(self, reviewer="lance", role="", reason="") -> str:
        with redirect_stdout(io.StringIO()):
            generate_review.generate_review(self.root, "demo", reviewer)
            path = record_review.record_review(
                self.root, "demo", conclusion="approved",
                basis=BASIS, evidence=EVIDENCE,
                reviewer=reviewer, role=role, reason=reason,
            )
        return path

    def _review_gate(self, path: str) -> tuple[bool, str | None]:
        """Run the real gate predicate with only freshness/digest isolated.

        Context digest legitimately changes once the review file exists, so it
        is pinned to the value the record captured. Everything else (identity,
        separation, decision digest) runs for real.
        """
        text = Path(path).read_text(encoding="utf-8")
        rec_digest = re.search(r"规格摘要: (\S+)", text).group(1)
        rec_context = re.search(r"上下文摘要: (\S+)", text).group(1)
        spec_content = Path(
            os.path.join(self.root, ".agents", "specs", "demo.md")
        ).read_text(encoding="utf-8")
        workflow, _ = set_status.ensure_workflow(self.root)
        profile = set_status.risk_profile(self.root, spec_content)
        with mock.patch.object(set_status, "spec_digest", return_value=rec_digest), \
             mock.patch.object(set_status, "project_context_digest", return_value=rec_context), \
             mock.patch.object(set_status, "_snapshot_recent_enough", return_value=True), \
             mock.patch.object(set_status, "review_provenance_status", return_value="valid"), \
             mock.patch.object(set_status, "_last_actor", return_value="builder-x"), \
             mock.patch.dict(profile, {"require_clean_worktree": False}):
            return set_status._has_approved_review(
                self.root, "demo", spec_content, profile, workflow
            )


class RolePersistenceTests(_Base):
    def test_override_role_is_written_to_record(self) -> None:
        """The pre-fix bug: this line said `reviewer` no matter what you passed."""
        path = self._record(role="override_approver", reason="评审三轮到顶，人类收尾")
        text = Path(path).read_text(encoding="utf-8")
        self.assertRegex(text, r"Role:\s*override_approver")
        self.assertIn("Override-Reason: 评审三轮到顶，人类收尾", text)

    def test_default_role_still_reviewer(self) -> None:
        path = self._record(role="")
        self.assertRegex(Path(path).read_text(encoding="utf-8"), r"Role:\s*reviewer")

    def test_override_without_reason_is_rejected(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            with redirect_stdout(io.StringIO()):
                generate_review.generate_review(self.root, "demo", "lance")
                record_review.record_review(
                    self.root, "demo", conclusion="approved",
                    basis=BASIS, evidence=EVIDENCE,
                    reviewer="lance", role="override_approver", reason="",
                )
        self.assertIn("override_approver", str(ctx.exception))


class DigestCompatibilityTests(_Base):
    def test_legacy_four_field_record_still_valid(self) -> None:
        """A record with Role: reviewer must validate with the ORIGINAL payload."""
        path = self._record(role="")
        self.assertTrue(set_status._review_decision_valid(
            Path(path).read_text(encoding="utf-8")))

    def test_override_record_is_valid(self) -> None:
        path = self._record(role="override_approver", reason="人类收尾")
        self.assertTrue(set_status._review_decision_valid(
            Path(path).read_text(encoding="utf-8")))

    def test_hand_flipping_role_breaks_digest(self) -> None:
        """REVERSE PROBE: editing Role by hand must FAIL, not unlock the gate."""
        path = self._record(role="")
        text = Path(path).read_text(encoding="utf-8")
        tampered = re.sub(r"Role:\s*reviewer", "Role: override_approver", text, count=1)
        self.assertNotEqual(text, tampered)
        self.assertFalse(set_status._review_decision_valid(tampered))


class GateReachabilityTests(_Base):
    def test_override_escape_actually_passes_the_gate(self) -> None:
        """End-to-end: the escape must WORK (pre-fix it never could)."""
        path = self._record(role="override_approver", reason="评审三轮到顶，人类收尾")
        ok, reason = self._review_gate(path)
        self.assertTrue(ok, f"override should pass, got reason={reason!r}")

    def test_plain_record_with_wrong_reviewer_still_blocks(self) -> None:
        """No regression: a plain self-review record is still rejected."""
        path = self._record(reviewer="lance", role="")
        ok, reason = self._review_gate(path)
        self.assertFalse(ok)
        self.assertIsNotNone(reason)
        assert reason is not None
        self.assertIn("reviewer 身份不匹配", reason)

    def test_mismatch_message_explains_how_to_configure_override(self) -> None:
        """2026-12-03: the escape is opt-in; if it isn't configured, the message
        must say so AND how to add it — otherwise the project has no legal exit
        and no hint that one exists."""
        with open(
            os.path.join(self.root, ".agents", "workflow.json"), "w", encoding="utf-8"
        ) as fh:
            json.dump({
                "commands": {"verify": [], "release": [], "observe": []},
                "roles": {"reviewer": "pi-agent-independent-session", "builder": "lance"},
            }, fh)
        path = self._record(reviewer="lance", role="")
        _ok, reason = self._review_gate(path)
        assert reason is not None
        self.assertIn("尚未配置", reason)
        self.assertIn("override_approver", reason)

    def test_mismatch_message_leads_with_override_and_warns_on_config_edit(self) -> None:
        path = self._record(reviewer="lance", role="")
        _ok, reason = self._review_gate(path)
        assert reason is not None
        self.assertIn("--role override_approver", reason)
        self.assertIn("永久取消", reason)


if __name__ == "__main__":
    unittest.main()
