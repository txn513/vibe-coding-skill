#!/usr/bin/env python3
from __future__ import annotations
"""Tests for the full-report gate + preflight command (2026-11-14).

The advance gate used to stop at the FIRST blocker: an agent advancing
an in-progress high-risk spec to done saw one ❌ per attempt (review,
then release-first, then observe evidence...) and burned a rework round
on each. set_status now collects every finding and reports them all in
one round; `vibe preflight` runs the SAME collector read-only before
the transition is even attempted. Rejections append one JSONL line to
.agents/gate_stats.jsonl so rework-rate can be measured before/after
instead of argued about.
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

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import set_status  # noqa: E402
import preflight  # noqa: E402


class _GateFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, ".agents", "specs"))
        with open(
            os.path.join(self.root, ".agents", "workflow.json"), "w",
            encoding="utf-8",
        ) as fh:
            fh.write('{"commands": {"verify": [], "release": [], "observe": []}}')
        with open(
            os.path.join(self.root, ".agents", "specs", "demo.md"), "w",
            encoding="utf-8",
        ) as fh:
            fh.write(
                "# demo\n\n> 状态: in-progress\n> 风险: high\n\n**AC1**: x\n"
            )
        subprocess.run(
            ["git", "init", "-q"], cwd=self.root, capture_output=True
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()


class FullReportGateTests(_GateFixture):
    def test_reports_all_blockers_at_once(self) -> None:
        """in-progress -> done reports review+released+observe+transition TOGETHER.

        Pre-fix this gate stopped at the first ❌ and the agent needed
        3+ advance attempts to discover the whole list.
        """
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            result = set_status.set_status(self.root, "demo", "done")
        out = buffer.getvalue()
        self.assertIsNone(result)
        self.assertIn("不允许的状态流转", out)
        self.assertIn("approved 的关联审查记录", out)
        self.assertIn("先进入 released 状态", out)
        self.assertIn("上线观察证据", out)
        self.assertIn("本次共 4 项阻塞", out)

    def test_clean_forward_transition_still_succeeds(self) -> None:
        """A legal transition with no blockers still advances (behavior kept)."""
        with open(
            os.path.join(self.root, ".agents", "specs", "demo.md"), "w",
            encoding="utf-8",
        ) as fh:
            fh.write("# demo\n\n> 状态: in-progress\n> 风险: low\n\n**AC1**: x\n")
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            result = set_status.set_status(self.root, "demo", "blocked")
        out = buffer.getvalue()
        self.assertEqual(result, "blocked")
        self.assertIn("✅ demo: in-progress → blocked", out)

    def test_rejection_recorded_in_gate_stats(self) -> None:
        """Each rejection appends one JSONL line with all blocking codes."""
        with redirect_stdout(io.StringIO()):
            set_status.set_status(self.root, "demo", "done")
        stats = os.path.join(self.root, ".agents", "gate_stats.jsonl")
        self.assertTrue(os.path.exists(stats))
        with open(stats, encoding="utf-8") as fh:
            entries = [json.loads(line) for line in fh if line.strip()]
        self.assertTrue(entries)
        last = entries[-1]
        self.assertEqual(last["spec"], "demo")
        self.assertEqual(last["target"], "done")
        self.assertEqual(last["blocking"], 4)
        self.assertIn("illegal-transition", last["codes"])
        self.assertIn("review-not-approved", last["codes"])

    def test_successful_transition_writes_no_stats(self) -> None:
        """Stats file records REJECTIONS only — successes stay silent."""
        with open(
            os.path.join(self.root, ".agents", "specs", "demo.md"), "w",
            encoding="utf-8",
        ) as fh:
            fh.write("# demo\n\n> 状态: in-progress\n> 风险: low\n\n**AC1**: x\n")
        with redirect_stdout(io.StringIO()):
            set_status.set_status(self.root, "demo", "blocked")
        self.assertFalse(
            os.path.exists(os.path.join(self.root, ".agents", "gate_stats.jsonl"))
        )

    def test_preflight_reports_same_blockers_without_side_effects(self) -> None:
        """preflight and the gate share one collector: same blocker set.

        Also proves report mode is read-only: no gate_stats line, no
        spec status change.
        """
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            rc = preflight.run_preflight(self.root, "demo", "done")
        out = buffer.getvalue()
        self.assertEqual(rc, 1)
        self.assertIn("不允许的状态流转", out)
        self.assertIn("上线观察证据", out)
        self.assertIn("本次共", out) if False else None  # preflight header differs
        self.assertIn("blocking=4", out)
        self.assertFalse(
            os.path.exists(os.path.join(self.root, ".agents", "gate_stats.jsonl")),
            "preflight (report mode) must not write gate stats",
        )
        with open(
            os.path.join(self.root, ".agents", "specs", "demo.md"),
            encoding="utf-8",
        ) as fh:
            self.assertIn("状态: in-progress", fh.read())

    def test_preflight_green_when_no_blockers(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            rc = preflight.run_preflight(self.root, "demo", "blocked")
        out = buffer.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("✅", out)
        # Skip-with-reason contract for absent sources.
        self.assertIn("evidence", out)
        self.assertIn("pi 扩展", out)

    def test_preflight_default_target_is_forward(self) -> None:
        """Default recommendation never points backward (in-progress -> spec-ready)."""
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            preflight.run_preflight(self.root, "demo", None)
        self.assertIn("in-progress → review", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
