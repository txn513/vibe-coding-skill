#!/usr/bin/env python3
"""Tests for the no-spec commit gate (2026-11-14).

Business-code commits with no in-progress spec mean the workflow was
bypassed entirely (spec-ready validation, plan / Rule 71 eval never
ran). The gate lives in vibe commit — the one choke point every commit
passes (R53 blocks raw git commit). Also covers gate_sequence, the
single source shared by create_spec preview and set_status's
in-progress remaining-gate preview.
"""

import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "scripts"
))

import commit  # noqa: E402
from workflow_state import gate_sequence  # noqa: E402


def _git(repo, *args):
    subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True,
    )


class NoSpecCommitGateTests(unittest.TestCase):
    """Behavioral contract of _no_spec_in_progress_block + exit 11."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="nospec-gate-")
        os.makedirs(os.path.join(self.root, ".agents", "specs"))
        os.makedirs(os.path.join(self.root, "src"))
        with open(os.path.join(self.root, ".agents", "workflow.json"), "w") as f:
            f.write('{"risk_profiles": {"medium": {}}}')
        with open(os.path.join(self.root, "src", "main.py"), "w") as f:
            f.write("x = 1\n")
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "t@t")
        _git(self.root, "config", "user.name", "t")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "init")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def _stage_business_change(self):
        with open(os.path.join(self.root, "src", "main.py"), "a") as f:
            f.write("y = 2\n")
        _git(self.root, "add", "src/main.py")

    # ---------- 1. business code + no in-progress spec -> exit 11 ----------

    def test_business_code_no_in_progress_blocks(self):
        self._stage_business_change()
        rc = commit.commit(self.root, ["-m", "wip"])
        self.assertEqual(
            rc, 11,
            "business-code commit with no in-progress spec must block "
            "with exit 11 (the workflow-bypass choke point)",
        )

    # ---------- 2. in-progress spec present -> gate passes ----------

    def test_in_progress_spec_passes_gate(self):
        self._stage_business_change()
        with open(os.path.join(
                self.root, ".agents", "specs", "demo.md"), "w") as f:
            f.write("# demo\n\n> 状态: in-progress\n> 风险: medium\n")
        self.assertFalse(
            commit._no_spec_in_progress_block(self.root),
            "an in-progress spec means the workflow is being followed; "
            "the gate must not block",
        )

    # ---------- 3. docs-only commits never block ----------

    def test_docs_only_not_blocked(self):
        os.makedirs(os.path.join(self.root, "docs"))
        with open(os.path.join(self.root, "docs", "a.md"), "w") as f:
            f.write("hello\n")
        _git(self.root, "add", "-A")
        self.assertFalse(
            commit._no_spec_in_progress_block(self.root),
            "docs-only commits are not business code; gate must skip",
        )

    # ---------- 4. project without specs dir skips the gate ----------

    def test_no_specs_dir_skips(self):
        import shutil
        shutil.rmtree(os.path.join(self.root, ".agents", "specs"))
        self._stage_business_change()
        self.assertFalse(
            commit._no_spec_in_progress_block(self.root),
            "projects that don't use the spec flow at all must not "
            "fake-red on every business commit",
        )

    # ---------- 5. --no-spec-reason exemption never hits exit 11 ----------

    def test_exempt_reason_avoids_gate(self):
        self._stage_business_change()
        rc = commit.commit(self.root, ["-m", "wip"], no_spec_reason="infra chore")
        self.assertNotEqual(rc, 11, "--no-spec-reason must bypass the gate")

    # ---------- 6. argv parsing ----------

    def test_parse_no_spec_reason(self):
        cleaned, state = commit._parse_manual_argv(
            ["proj", "--no-spec-reason", "hotfix", "-m", "x"]
        )
        self.assertEqual(state["no_spec_reason"], "hotfix")
        self.assertNotIn("--no-spec-reason", cleaned)
        self.assertNotIn("hotfix", cleaned)


class GateSequenceTests(unittest.TestCase):
    """Single source shared by create_spec preview / set_status preview."""

    FULL_PROFILE = {
        "require_plan": True, "require_verify": True,
        "require_review": True, "require_release": True,
        "require_observe": True,
    }

    def test_full_profile_ordered_lifecycle(self):
        seq = gate_sequence(self.FULL_PROFILE)
        targets = [t for t, _ in seq]
        self.assertEqual(
            targets,
            ["spec-ready", "in-progress", "review", "released",
             "released", "done"],
        )

    def test_plan_eval_entry_when_required(self):
        workflow = {"plan_eval": {"required": True}}
        seq = gate_sequence(self.FULL_PROFILE, workflow)
        in_progress = [d for t, d in seq if t == "in-progress"]
        self.assertEqual(len(in_progress), 2)
        self.assertTrue(
            any("Rule 71" in d for d in in_progress),
            "plan_eval.required must surface the Rule 71 independent "
            "eval gate in the sequence",
        )

    def test_minimal_profile_only_spec_ready(self):
        seq = gate_sequence({})
        self.assertEqual([t for t, _ in seq], ["spec-ready"])


if __name__ == "__main__":
    unittest.main()
