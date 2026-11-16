#!/usr/bin/env python3
from __future__ import annotations
"""S8 (2026-11-17): `vibe advance --help` must not teach the unsafe order.

argparse's default usage renders options before positionals:

    usage: vibe.py advance [-h] [--actor ACTOR] ... project_root spec_name ...

Read literally that says "options first". But several Pi gate versions parse
the command TEXT; with ``advance --actor lance feat-x review`` they resolve
the spec as ``lance`` (file missing -> silently pass) or match nothing at all
(the feature gate is skipped). Two agents following the help text therefore
got zero gate coverage.

Locked here:
  1. usage line puts positionals first
  2. epilog explains the order requirement and the failure mode
"""
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
VIBE = SCRIPTS / "vibe.py"


class AdvanceHelpOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = subprocess.run(
            [sys.executable, str(VIBE), "advance", "--help"],
            capture_output=True, text=True, check=False,
        )
        cls.out = cls.result.stdout + cls.result.stderr

    def test_help_exits_zero(self) -> None:
        self.assertEqual(self.result.returncode, 0, self.out[:500])

    def test_usage_lists_positionals_before_options(self) -> None:
        usage_line = next(
            (line for line in self.out.splitlines() if line.startswith("usage:")),
            "",
        )
        self.assertIn("<project_root>", usage_line)
        self.assertIn("<spec_name>", usage_line)
        self.assertIn("<status>", usage_line)
        self.assertLess(
            usage_line.index("<project_root>"),
            usage_line.index("[options]"),
        )

    def test_epilog_warns_about_argument_order(self) -> None:
        self.assertIn("Argument order", self.out)
        self.assertIn("positional arguments BEFORE options", self.out)
        self.assertIn("silently", self.out)


if __name__ == "__main__":
    unittest.main()
