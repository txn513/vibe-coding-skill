#!/usr/bin/env python3
from __future__ import annotations
"""Tests for audit D2 (feat-governance-latency-budget, 2026-11-04)."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import latency_budget  # noqa: E402
import project_status  # noqa: E402


class LatencyBudgetTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, ".agents"))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_record_and_load_roundtrip(self) -> None:
        latency_budget.record(self.root, "next", 1234.6)
        data = latency_budget.load(self.root)
        self.assertEqual(data["next"]["last_ms"], 1235)
        self.assertIn("updated_at", data["next"])

    def test_record_is_silent_on_failure(self) -> None:
        # read-only root → write fails → must not raise
        latency_budget.record("/nonexistent-root-xyz", "next", 100.0)

    def test_summary_line_over_budget_warns(self) -> None:
        latency_budget.record(self.root, "next", 8123.0)
        latency_budget.record(self.root, "status", 800.0)
        line = latency_budget.summary_line(self.root)
        self.assertIn("⏱ 治理耗时:", line)
        self.assertIn("next=8.1s ⚠️", line)
        self.assertIn("status=0.8s", line)
        self.assertIn("治理命令超预算: next", line)

    def test_summary_line_none_when_no_data(self) -> None:
        self.assertIsNone(latency_budget.summary_line(self.root))

    def test_record_from_argv_skips_unbudgeted_ops(self) -> None:
        latency_budget.record_from_argv(["cheatsheet", self.root], 100.0)
        self.assertEqual(latency_budget.load(self.root), {})

    def test_record_from_argv_requires_agents_dir(self) -> None:
        latency_budget.record_from_argv(["next", self.root], 100.0)
        self.assertIn("next", latency_budget.load(self.root))
        latency_budget.record_from_argv(["next", "/nonexistent-xyz"], 100.0)
        # only the first recording present
        self.assertEqual(len(latency_budget.load(self.root)), 1)

    def test_record_from_argv_takes_first_positional(self) -> None:
        latency_budget.record_from_argv(
            ["status", self.root, "--brief", "extra"], 250.0)
        self.assertEqual(
            latency_budget.load(self.root)["status"]["last_ms"], 250)

    def test_status_prints_latency_line(self) -> None:
        latency_budget.record(self.root, "next", 900.0)
        buf = io.StringIO()
        with redirect_stdout(buf):
            project_status.project_status(self.root)
        self.assertIn("⏱ 治理耗时:", buf.getvalue())

    def test_file_bounded(self) -> None:
        for i in range(30):
            latency_budget.record(self.root, f"op{i}", 100.0)
        data = latency_budget.load(self.root)
        self.assertLessEqual(len(data), latency_budget._MAX_OPS)

    def test_cache_file_not_in_fingerprint_path(self) -> None:
        # .cache is excluded from the scan fingerprint — latency writes
        # must not invalidate the A2 cache
        import scan_cache
        os.makedirs(os.path.join(self.root, ".agents", "plans"), exist_ok=True)
        fp1 = scan_cache.fingerprint(self.root)
        latency_budget.record(self.root, "next", 100.0)
        fp2 = scan_cache.fingerprint(self.root)
        self.assertEqual(fp1, fp2)


if __name__ == "__main__":
    unittest.main()
