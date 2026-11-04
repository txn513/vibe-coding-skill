#!/usr/bin/env python3
from __future__ import annotations
"""Tests for S4 (long_run_batch: bounded batches + fake-green judge)."""

import io
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import long_run_batch as lrb  # noqa: E402

GOOD_LOG = (
    "============================= test session starts\n"
    "test_a.py PASSED\n"
    "FAILED test_b.py::test_x - assert 1 == 2\n"
    "FAILED test_b.py::test_x - assert 1 == 2\n"  # duplicate → sort -u
    "16 failed, 842 passed, 4011 warnings in 866.86s\n"
)
KILLED_AT_16 = "........[8%] ........[16%] ......"  # no summary — the audited loss


def _write_batch(root: str, name: str, log: str, exit_raw: str | None,
                 files: str | None = "a.py\n") -> None:
    p = lrb.batch_paths(root, name)
    Path(p["log"]).write_text(log, encoding="utf-8")
    if exit_raw is not None:
        Path(p["exit"]).write_text(exit_raw + "\n", encoding="utf-8")
    if files is not None:
        Path(p["files"]).write_text(files, encoding="utf-8")


class SplitTests(unittest.TestCase):
    def test_even_and_remainder_split(self) -> None:
        self.assertEqual(lrb.split_list([f"f{i}" for i in range(7)], 3),
                         [["f0", "f1", "f2"], ["f3", "f4", "f5"], ["f6"]])

    def test_deterministic_order_preserved(self) -> None:
        lines = [f"f{i:02d}" for i in range(25)]
        chunks = lrb.split_list(lines, 10)
        self.assertEqual([c for chunk in chunks for c in chunk], lines)

    def test_blank_lines_and_strips(self) -> None:
        self.assertEqual(lrb.split_list(["a", "  ", "b\n"], 10),
                         [["a", "b"]])

    def test_empty_input_rejected(self) -> None:
        with self.assertRaises(ValueError):
            lrb.split_list(["", "  "], 5)

    def test_cmd_split_writes_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp, "all.txt")
            src.write_text("\n".join(f"f{i}" for i in range(12)) + "\n")
            out = lrb.cmd_split(str(src), str(Path(tmp, "manifest")), 5)
            self.assertEqual(len(out), 3)
            self.assertTrue(all(os.path.exists(p) for p in out))
            # 3-file triple contract starts from explicit lists, not globs
            self.assertEqual(
                Path(out[2]).read_text().strip().split(), ["f10", "f11"])


class RunTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.manifest = Path(self.root, "manifest-01.txt")
        self.manifest.write_text("a.py\nb.py\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_run_persists_triple_with_numeric_exit(self) -> None:
        logs = os.path.join(self.root, "logs")
        rc = lrb.cmd_run(
            f"{sys.executable} -c 'print(\"3 passed\")' {{files}}",
            str(self.manifest), logs)
        self.assertEqual(rc, 0)
        p = lrb.batch_paths(logs, "manifest-01")
        self.assertTrue(all(os.path.exists(v) for v in p.values()))
        self.assertRegex(Path(p["exit"]).read_text(), r"^\d+$")
        self.assertEqual(
            Path(p["files"]).read_text(), self.manifest.read_text())

    def test_run_rejects_template_without_files_placeholder(self) -> None:
        err = io.StringIO()
        from contextlib import redirect_stderr
        with redirect_stderr(err):
            rc = lrb.cmd_run("pytest -q", str(self.manifest),
                             os.path.join(self.root, "logs2"))
        self.assertEqual(rc, 2)
        self.assertIn("{files}", err.getvalue())

    def test_timeout_writes_timeout_not_green(self) -> None:
        logs = os.path.join(self.root, "logs3")
        lrb.cmd_run(f"{sys.executable} -c 'import time; time.sleep(30)' {{files}}",
                    str(self.manifest), logs, timeout_s=1)
        exit_raw = Path(
            lrb.batch_paths(logs, "manifest-01")["exit"]).read_text().strip()
        self.assertEqual(exit_raw, "timeout")
        verdict = lrb.judge_batch(
            lrb.batch_paths(logs, "manifest-01"), lrb.DEFAULT_SUMMARY_RE)
        self.assertFalse(verdict["valid"])


class JudgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _judge(self, name: str, log: str, exit_raw: str | None,
               files: str | None = "a.py\n") -> dict:
        _write_batch(self.root, name, log, exit_raw, files)
        return lrb.judge_batch(lrb.batch_paths(self.root, name),
                               lrb.DEFAULT_SUMMARY_RE)

    def test_valid_batch_with_failures(self) -> None:
        v = self._judge("batch-1", GOOD_LOG, "1")
        self.assertTrue(v["valid"])
        self.assertEqual(v["summary_matches"], 1)
        self.assertEqual(v["failures"],
                         ["FAILED test_b.py::test_x - assert 1 == 2"])

    def test_missing_exit_is_kill_not_green(self) -> None:
        v = self._judge("batch-2", KILLED_AT_16, None)
        self.assertFalse(v["valid"])
        self.assertIn("exit 文件缺失", v["reason"])

    def test_timeout_exit_invalid(self) -> None:
        v = self._judge("batch-3", GOOD_LOG, "timeout")
        self.assertFalse(v["valid"])

    def test_internalerror_invalid_even_with_summary_like_line(self) -> None:
        log = "INTERNALERROR> SystemExit: 1\n0 passed in 0.01s\n"
        v = self._judge("batch-4", log, "1")
        self.assertFalse(v["valid"])
        self.assertIn("INTERNALERROR", v["reason"])

    def test_no_tests_ran_invalid(self) -> None:
        v = self._judge("batch-5", "no tests ran in 0.01s", "0")
        self.assertFalse(v["valid"])

    def test_missing_summary_invalid(self) -> None:
        # the audited 16% loss shape: killed mid-run, exit written by a
        # wrapper but no summary → still invalid, never "0 failures = pass"
        v = self._judge("batch-6", KILLED_AT_16, "1")
        self.assertFalse(v["valid"])
        self.assertIn("无汇总行", v["reason"])

    def test_missing_log_invalid(self) -> None:
        _write_batch(self.root, "batch-7", "", "0")  # exit present, log gone
        os.unlink(lrb.batch_paths(self.root, "batch-7")["log"])
        v = lrb.judge_batch(lrb.batch_paths(self.root, "batch-7"),
                            lrb.DEFAULT_SUMMARY_RE)
        self.assertFalse(v["valid"])
        self.assertIn("log 文件缺失", v["reason"])

    def test_custom_summary_re(self) -> None:
        log = "ok 42\nFAIL 1\n"  # jest-ish shape
        v = self._judge("batch-8", log, "0")  # pytest re → invalid here
        self.assertFalse(v["valid"])
        _write_batch(self.root, "batch-8", log, "0")
        v = lrb.judge_batch(lrb.batch_paths(self.root, "batch-8"), r"^\d+ tests? ok")
        self.assertFalse(v["valid"])
        _write_batch(self.root, "batch-8", "Tests: 42 ok, 1 skipped\n", "0")
        v = lrb.judge_batch(lrb.batch_paths(self.root, "batch-8"),
                            r"Tests: \d+ ok")
        self.assertTrue(v["valid"])


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_validate_rc1_on_any_invalid(self) -> None:
        _write_batch(self.root, "batch-1", GOOD_LOG, "0")
        _write_batch(self.root, "batch-2", KILLED_AT_16, "1")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = lrb.main(["validate", self.root])
        self.assertEqual(rc, 1)
        self.assertIn("无效", buf.getvalue())

    def test_validate_rc0_all_valid(self) -> None:
        _write_batch(self.root, "batch-1", GOOD_LOG, "0")
        _write_batch(self.root, "batch-2", "1 passed in 0.1s\n", "0")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = lrb.main(["validate", self.root])
        self.assertEqual(rc, 0)

    def test_validate_missing_dir_rc2(self) -> None:
        err = io.StringIO()
        from contextlib import redirect_stderr
        with redirect_stderr(err):
            rc = lrb.main(["validate", os.path.join(self.root, "nope")])
        self.assertEqual(rc, 2)

    def test_aggregate_is_same_judge_as_validate(self) -> None:
        # two names, ONE judge — the anti-drift point
        _write_batch(self.root, "batch-1", GOOD_LOG, "0")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_a = lrb.main(["validate", self.root])
        _write_batch(self.root, "batch-1", GOOD_LOG, "0")
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc_b = lrb.main(["aggregate", self.root])
        self.assertEqual(rc_a, rc_b)
        self.assertEqual(buf.getvalue(), buf2.getvalue())

    def test_json_shape(self) -> None:
        _write_batch(self.root, "batch-1", GOOD_LOG, "0")
        buf = io.StringIO()
        with redirect_stdout(buf):
            lrb.main(["aggregate", self.root, "--json"])
        import json
        report = json.loads(buf.getvalue())
        self.assertEqual(report["schema"], "long-run-batch-v1")
        self.assertEqual(report["invalid"], 0)
        self.assertEqual(report["valid"], 1)


if __name__ == "__main__":
    unittest.main()
