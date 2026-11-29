#!/usr/bin/env python3
from __future__ import annotations
"""Tests for audit D1 (feat-gate-honesty-ratchet, 2026-11-04).

The test suite IS the CI: running --all must be green, and the probe
for a deliberately broken gate must go red (ratchet self-check).
"""

import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import gate_probe_ratchet  # noqa: E402


class GateHonestyTests(unittest.TestCase):
    def test_all_registered_probes_green(self) -> None:
        """CI: every registered gate flags its constructed violation."""
        results = gate_probe_ratchet.run_all()
        self.assertGreaterEqual(len(results), 5)
        for name, (ok, detail) in results.items():
            self.assertTrue(ok, f"probe {name} red: {detail}")

    def test_main_rc0_on_green(self) -> None:
        buf, err = io.StringIO(), io.StringIO()
        with redirect_stdout(buf), redirect_stderr(err):
            rc = gate_probe_ratchet.main(["--all"])
        self.assertEqual(rc, 0)

    def test_list_shows_registry(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = gate_probe_ratchet.main(["--list"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        for name in gate_probe_ratchet.GATE_PROBES:
            self.assertIn(name, out)

    def test_broken_probe_turns_ratchet_red(self) -> None:
        """Ratchet self-check: a lying probe must fail run_all."""
        original = gate_probe_ratchet.GATE_PROBES["b2_review_summary_substance"]
        gate_probe_ratchet.GATE_PROBES["b2_review_summary_substance"] = (
            lambda: (False, "deliberately broken for ratchet self-check")
        )
        try:
            results = gate_probe_ratchet.run_all()
            self.assertFalse(results["b2_review_summary_substance"][0])
        finally:
            gate_probe_ratchet.GATE_PROBES["b2_review_summary_substance"] = original

    def test_crashing_probe_is_red_not_fatal(self) -> None:
        def boom() -> tuple[bool, str]:
            raise RuntimeError("gate exploded")

        gate_probe_ratchet.GATE_PROBES["_test_crash"] = boom
        try:
            results = gate_probe_ratchet.run_all()
            ok, detail = results["_test_crash"]
            self.assertFalse(ok)
            self.assertIn("crashed", detail)
        finally:
            del gate_probe_ratchet.GATE_PROBES["_test_crash"]

    def test_cli_registered_in_vibe(self) -> None:
        src = (SCRIPTS / "vibe.py").read_text(encoding="utf-8")
        self.assertIn('"check-gate-honesty"', src)


if __name__ == "__main__":
    unittest.main()
