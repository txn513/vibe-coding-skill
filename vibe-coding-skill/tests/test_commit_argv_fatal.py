#!/usr/bin/env python3
from __future__ import annotations
"""Error-path contract test for --review-summary-file (2026-11-15).

Pre-fix: _parse_manual_argv returned bare `1` on OSError reading the
summary file while its contract (and its only caller) expects
(cleaned_argv, state) — run()'s unpack then raised TypeError, burying
the real "cannot read" message in a traceback. Locked here: the error
path must return the tuple with state["fatal"], and run() must exit 2
(usage error) without ever raising.
"""
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import commit  # noqa: E402


class ReviewSummaryFileFatalTests(unittest.TestCase):
    def test_parser_returns_tuple_with_fatal_not_int(self) -> None:
        """Direct probe of the old crash: type must stay a 2-tuple."""
        cleaned, state = commit._parse_manual_argv(
            ["--reviewed", "--review-summary-file", "/tmp/nope-rs.txt",
             "-m", "x"]
        )
        self.assertIn("fatal", state)
        self.assertIn("无法读取", state["fatal"])
        # The unreadable flag+path must NOT leak into git args.
        self.assertNotIn("--review-summary-file", cleaned)

    def test_parser_fatal_message_includes_absolute_path(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            commit._parse_manual_argv(
                ["--review-summary-file", "no-such-dir/rs.txt", "-m", "x"]
            )
        out = buf.getvalue()
        self.assertIn("cannot read", out)
        self.assertIn("绝对路径", out)

    def test_run_returns_2_without_raising(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = commit.run(
                ["proj", "--reviewed",
                 "--review-summary-file", "/tmp/nope-rs.txt", "-m", "x"]
            )
        out = buf.getvalue()
        self.assertEqual(rc, 2)
        self.assertIn("cannot read", out)
        self.assertNotIn("Traceback", out)
        self.assertNotIn("TypeError", out)

    def test_normal_path_has_no_fatal_key_leak(self) -> None:
        cleaned, state = commit._parse_manual_argv(["proj", "-m", "ok"])
        self.assertIsNone(state.get("fatal"))
        self.assertEqual(cleaned, ["proj", "-m", "ok"])


if __name__ == "__main__":
    unittest.main()
