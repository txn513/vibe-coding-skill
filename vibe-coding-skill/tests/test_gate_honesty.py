#!/usr/bin/env python3
from __future__ import annotations
"""Tests for audit D1 (feat-gate-honesty-ratchet, 2026-11-04).

The test suite IS the CI: running --all must be green, and the probe
for a deliberately broken gate must go red (ratchet self-check).
"""

import io
import sys
import pathlib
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


class TestCliWiring(unittest.TestCase):
    def test_cli_list_works(self):
        """反向前提：修之前这条必红（AttributeError）。"""
        import subprocess
        import sys
        cli = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "vibe.py"
        r = subprocess.run(
            [sys.executable, str(cli), "check-gate-honesty", "--list"],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, f"CLI 报错:\n{r.stderr[-800:]}")
        self.assertIn("b1_record_review_selfcheck", r.stdout)


if __name__ == "__main__":
    unittest.main()

# ── CLI 接线回归（2026-11-29 修的既有 bug）────────────────────────────
#
# 背景：check-gate-honesty 的 parser 从未定义 project_root，而 vibe.py 的
# `root = os.path.abspath(args.project_root)` 无条件访问它 → 该子命令走 CLI
# 一直报 AttributeError，**从来没工作过**（但模块直接调用正常，所以单测没发现）。
#
# 这个测试跑**真实 CLI 进程**，不是 import 模块 —— 只有这样才守得住接线。
