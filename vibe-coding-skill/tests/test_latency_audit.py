#!/usr/bin/env python3
from __future__ import annotations
"""Tests for S2 (latency-audit: governance perf baseline, 2026-11-04)."""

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


def _stub_runner(runs_ms: float, output: bytes):
    """Runner stub: constant latency, fixed output — deterministic tests."""
    def run(cmd, project_root, timeout_s=None):
        return runs_ms, output
    return run


class TreeStatsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        agents = os.path.join(self.root, ".agents")
        for sub, names in (
            ("archive", ("a.md", "b.md", "blob.bin")),
            ("reviews", ("r1.md",)),
            ("specs", ("s1.md",)),
        ):
            d = os.path.join(agents, sub)
            os.makedirs(d)
            for name in names:
                Path(d, name).write_text("x" * 10)
        # nested archive dir must roll up to its top-level dir
        nested = os.path.join(agents, "archive", "20261104", "spec-x")
        os.makedirs(nested)
        Path(nested, "n.md").write_text("y" * 20)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_tree_stats_rolls_up_and_counts(self) -> None:
        stats = latency_budget.tree_stats(self.root)
        self.assertEqual(stats["total_md"], 5)
        # archive: a.md(10) + b.md(10) + blob.bin(10) + nested n.md(20)
        self.assertEqual(stats["dirs"]["archive"]["md_files"], 3)
        self.assertEqual(stats["dirs"]["archive"]["bytes"], 50)
        # sorted by bytes desc — archive first
        top = list(stats["dirs"])
        self.assertEqual(top[0], "archive")

    def test_tree_stats_empty_project(self) -> None:
        with tempfile.TemporaryDirectory() as empty:
            stats = latency_budget.tree_stats(empty)
            self.assertEqual(stats["total_md"], 0)
            self.assertEqual(stats["total_bytes"], 0)


class IoBaselineTests(unittest.TestCase):
    def test_reads_all_bytes_and_measures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = os.path.join(tmp, ".agents", "reviews")
            os.makedirs(d)
            Path(d, "a.md").write_text("z" * 1000)
            out = latency_budget.io_baseline(tmp, ["reviews"])
            self.assertEqual(out["reviews"]["bytes"], 1000)
            self.assertGreaterEqual(out["reviews"]["ms"], 0)

    def test_missing_dir_is_zero_not_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = latency_budget.io_baseline(tmp, ["nope"])
            self.assertEqual(out["nope"]["bytes"], 0)


class RunAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, ".agents", "reviews"))
        Path(self.root, ".agents", "reviews", "r.md").write_text("x" * 512)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_run_audit_shape_with_stub_runner(self) -> None:
        out = b"line1\n" + b"x" * 300 + b"\nline3\n"
        report = latency_budget.run_audit(
            self.root, runs=3, runner=_stub_runner(1234.0, out))
        self.assertEqual(report["schema"], "latency-audit-v1")
        self.assertEqual(
            sorted(report["commands"]),
            ["next", "resume", "status", "status --brief"])
        m = report["commands"]["next"]
        self.assertEqual(m["runs_ms"], [1234, 1234, 1234])
        self.assertEqual(m["min_ms"], 1234)
        self.assertFalse(m["over_budget"])
        self.assertEqual(report["tree"]["total_md"], 1)
        self.assertIn("reviews", report["io_baseline"])

    def test_measure_command_flags_over_budget(self) -> None:
        m = latency_budget.measure_command(
            ["next"], self.root, runs=2, runner=_stub_runner(9000.0, b"ok\n"))
        self.assertTrue(m["over_budget"])


class CompareTests(unittest.TestCase):
    @staticmethod
    def _report(max_ms: float, bytes_: int, tree_bytes: int) -> dict:
        return {
            "generated_at": "2026-11-04T00:00:00",
            "commands": {
                "next": {"max_ms": max_ms, "min_ms": max_ms,
                         "output_bytes": bytes_, "output_lines": 3,
                         "longest_line": 100, "runs_ms": [max_ms],
                         "over_budget": False},
            },
            "tree": {"total_md": 5, "total_bytes": tree_bytes, "dirs": {}},
            "io_baseline": {},
        }

    def test_improvement_is_not_regression(self) -> None:
        base = self._report(80_000, 80_000, 900 * 1048576)
        cur = self._report(2_000, 4_000, 200 * 1048576)
        diff = latency_budget.compare_reports(base, cur)
        self.assertEqual(diff["regressions"], [])
        self.assertEqual(diff["tree_bytes"]["delta"], -700 * 1048576)

    def test_latency_regression_flagged(self) -> None:
        base = self._report(2_000, 4_000, 100)
        cur = self._report(10_000, 4_000, 100)
        diff = latency_budget.compare_reports(base, cur)
        self.assertTrue(any("next" in r and "慢" in r
                            for r in diff["regressions"]))

    def test_small_noise_is_not_regression(self) -> None:
        base = self._report(2_000, 4_000, 100)
        cur = self._report(2_300, 4_200, 100)  # +15% / +5% — inside grace
        diff = latency_budget.compare_reports(base, cur)
        self.assertEqual(diff["regressions"], [])

    def test_output_growth_flagged(self) -> None:
        base = self._report(2_000, 4_000, 100)
        cur = self._report(2_000, 80_000, 100)
        diff = latency_budget.compare_reports(base, cur)
        self.assertTrue(any("输出" in r for r in diff["regressions"]))

    def test_new_command_reported_as_new(self) -> None:
        base = self._report(2_000, 4_000, 100)
        cur = self._report(2_000, 4_000, 100)
        cur["commands"]["resume"] = dict(cur["commands"]["next"])
        diff = latency_budget.compare_reports(base, cur)
        new_rows = [r for r in diff["rows"] if r[1] is None]
        self.assertEqual(len(new_rows), 1)
        self.assertEqual(new_rows[0][3], "new")


class ArchiveHintTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, ".agents", ".cache"))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_baseline(self, archive_bytes: int) -> None:
        report = {
            "tree": {"total_md": 1, "total_bytes": archive_bytes,
                     "dirs": {"archive": {"md_files": 1,
                                          "bytes": archive_bytes}}},
        }
        Path(self.root, ".agents", ".cache", "latency-baseline.json").write_text(
            json.dumps(report), encoding="utf-8")

    def test_hint_when_archive_over_threshold(self) -> None:
        self._write_baseline(latency_budget.ARCHIVE_HINT_THRESHOLD_BYTES + 1)
        line = latency_budget.archive_hint_line(self.root)
        self.assertIsNotNone(line)
        self.assertIn("gc-archive", line)

    def test_no_hint_under_threshold(self) -> None:
        self._write_baseline(1024)
        self.assertIsNone(latency_budget.archive_hint_line(self.root))

    def test_no_baseline_no_hint_no_crash(self) -> None:
        self.assertIsNone(latency_budget.archive_hint_line(self.root))

    def test_status_prints_archive_hint_when_baseline_present(self) -> None:
        # S3 wiring: hint flows through `vibe status` output
        import project_status
        self._write_baseline(latency_budget.ARCHIVE_HINT_THRESHOLD_BYTES + 1)
        buf = io.StringIO()
        with redirect_stdout(buf):
            project_status.project_status(self.root)
        self.assertIn("gc-archive", buf.getvalue())


class MainCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, ".agents"))
        self._orig_run_audit = latency_budget.run_audit

    def tearDown(self) -> None:
        latency_budget.run_audit = self._orig_run_audit
        self._tmp.cleanup()

    def _patch_audit(self) -> dict:
        # stub runner: hermetic + fast — NEVER spawn real vibe subprocesses
        # here (they would write real project files and shift the fingerprint)
        report = latency_budget.run_audit(
            self.root, runs=1, runner=_stub_runner(1500.0, b"out\n"))
        latency_budget.run_audit = (
            lambda root, runs=3, runner=None: report)
        return report

    def test_main_save_then_compare_clean(self) -> None:
        self._patch_audit()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = latency_budget.main([self.root, "--runs", "1", "--save"])
        self.assertEqual(rc, 0)
        self.assertIn("基线已存", buf.getvalue())
        baseline_path = Path(self.root, ".agents", ".cache",
                             "latency-baseline.json")
        self.assertTrue(baseline_path.exists())
        # same report again → no regression
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = latency_budget.main([self.root, "--runs", "1", "--compare"])
        self.assertEqual(rc, 0)
        self.assertIn("无回归", buf.getvalue())

    def test_main_compare_flags_regression(self) -> None:
        first = self._patch_audit()
        cache_dir = Path(self.root, ".agents", ".cache")
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "latency-baseline.json").write_text(
            json.dumps(first), encoding="utf-8")
        # now the world got much slower
        slower = json.loads(json.dumps(first))
        for m in slower["commands"].values():
            m["max_ms"] = m["max_ms"] * 10 + 5_000
            m["min_ms"] = m["max_ms"]
            m["runs_ms"] = [m["max_ms"]]
        latency_budget.run_audit = lambda root, runs=3, runner=None: slower
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = latency_budget.main([self.root, "--runs", "1", "--compare"])
        self.assertEqual(rc, 1)
        self.assertIn("回归", buf.getvalue())

    def test_main_requires_agents_dir(self) -> None:
        with tempfile.TemporaryDirectory() as bare:
            with redirect_stdout(io.StringIO()) as _:
                pass
            err = io.StringIO()
            from contextlib import redirect_stderr
            with redirect_stderr(err):
                rc = latency_budget.main([bare])
        self.assertEqual(rc, 2)

    def test_main_missing_baseline_is_actionable_error(self) -> None:
        self._patch_audit()
        err = io.StringIO()
        from contextlib import redirect_stderr
        with redirect_stderr(err):
            rc = latency_budget.main([self.root, "--compare"])
        self.assertEqual(rc, 2)
        self.assertIn("读不到基线", err.getvalue())

    def test_main_over_budget_rc_one(self) -> None:
        report = latency_budget.run_audit(self.root, runs=1)
        for m in report["commands"].values():
            m["min_ms"] = m["max_ms"] = 90_000
            m["over_budget"] = True
        latency_budget.run_audit = lambda root, runs=3, runner=None: report
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = latency_budget.main([self.root, "--runs", "1"])
        self.assertEqual(rc, 1)
        self.assertIn("超预算", buf.getvalue())

    def test_baseline_not_in_scan_fingerprint(self) -> None:
        # audit baseline writes must not invalidate the A2 scan cache
        import scan_cache
        fp1 = scan_cache.fingerprint(self.root)
        self._patch_audit()
        buf = io.StringIO()
        with redirect_stdout(buf):
            latency_budget.main([self.root, "--runs", "1", "--save"])
        fp2 = scan_cache.fingerprint(self.root)
        self.assertEqual(fp1, fp2)


if __name__ == "__main__":
    unittest.main()
