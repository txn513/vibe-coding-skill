#!/usr/bin/env python3
from __future__ import annotations
"""Tests for the commit choke-point remaining-gate preview (2026-11-15).

Covers skill-upgrade-candidate-20261114-proj candidate 1: when a commit
passes WITH an in-progress spec, the agent must see what hard gates
remain before done — read-only, non-blocking, <=8 lines, opt-out via
VIBE_SKIP_GATE_PREVIEW=1, cross-hop dedup, visible skip on failure.
"""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import preflight  # noqa: E402
import commit  # noqa: E402


def _git(*args: str, cwd: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
    )


class CommitGatePreviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self._tmp.name, "proj")
        os.makedirs(os.path.join(self.root, ".agents", "specs"))
        os.makedirs(os.path.join(self.root, "src"))
        (Path(self.root) / ".agents" / "workflow.json").write_text(
            '{"risk_profiles":{"medium":{"require_verify":true,'
            '"require_review":true,"require_release":true,'
            '"require_plan":false}}}',
            encoding="utf-8",
        )
        _git("init", "-q", cwd=self.root)
        (Path(self.root) / "src" / "main.py").write_text("x = 1\n")
        _git("add", "-A", cwd=self.root)
        _git("commit", "-qm", "init", cwd=self.root)
        os.environ.pop("VIBE_SKIP_GATE_PREVIEW", None)

    def tearDown(self) -> None:
        os.environ.pop("VIBE_SKIP_GATE_PREVIEW", None)
        self._tmp.cleanup()

    def _write_spec(self, name: str, status: str, risk: str = "medium") -> None:
        (Path(self.root) / ".agents" / "specs" / f"{name}.md").write_text(
            f"# {name}\n\n> 状态: {status}\n> 风险: {risk}\n\n"
            f"**AC1**: 可验证行为。\n",
            encoding="utf-8",
        )

    def _capture(self, fn, *args, **kwargs) -> tuple[int | None, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = fn(*args, **kwargs)
        return rc, buf.getvalue()

    # ---------- 1. in-progress spec: blockers listed, read-only ----------

    def test_preview_lists_remaining_blockers_and_is_read_only(self) -> None:
        self._write_spec("demo", "in-progress")
        _, out = self._capture(
            preflight.print_remaining_gates, self.root, "demo"
        )
        self.assertIn("剩余硬门", out)
        # Multi-hop aggregation: verify evidence (first hop) AND the
        # later-hop review/release requirements are all surfaced.
        self.assertIn("verify 证据", out)
        self.assertIn("released", out)
        self.assertIn("vibe preflight", out)
        # Cross-hop dedup: approved-review required at two hops -> once.
        self.assertEqual(out.count("approved 的关联审查记录"), 1)
        # Line budget: header + findings + guidance, <= 8.
        self.assertLessEqual(len(out.strip().splitlines()), 8)
        # Read-only: no rejection telemetry, no status change.
        self.assertFalse(
            (Path(self.root) / ".agents" / "gate_stats.jsonl").exists()
        )
        content = (Path(self.root) / ".agents" / "specs" / "demo.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("> 状态: in-progress", content)

    def test_preview_silent_when_target_reached(self) -> None:
        self._write_spec("done-spec", "done")
        _, out = self._capture(
            preflight.print_remaining_gates, self.root, "done-spec"
        )
        self.assertEqual(out, "")

    def test_preview_visible_skip_when_spec_missing(self) -> None:
        _, out = self._capture(
            preflight.print_remaining_gates, self.root, "no-such-spec"
        )
        self.assertIn("⏭️", out)
        self.assertIn("不存在", out)

    def test_preview_skip_when_forward_path_unreachable(self) -> None:
        self._write_spec("blk", "blocked")
        _, out = self._capture(
            preflight.print_remaining_gates, self.root, "blk"
        )
        self.assertIn("⏭️", out)

    def test_preview_env_opt_out(self) -> None:
        self._write_spec("demo", "in-progress")
        os.environ["VIBE_SKIP_GATE_PREVIEW"] = "1"
        _, out = self._capture(
            preflight.print_remaining_gates, self.root, "demo"
        )
        self.assertEqual(out, "")

    # ---------- 2. commit integration ----------

    def _stage_business_change(self) -> None:
        (Path(self.root) / "src" / "main.py").write_text("x = 2\n")
        _git("add", "src/main.py", cwd=self.root)

    def test_commit_with_in_progress_spec_prints_preview(self) -> None:
        self._write_spec("demo", "in-progress")
        self._stage_business_change()
        rc, out = self._capture(
            commit.commit, self.root, ["-m", "wip"]
        )
        self.assertNotEqual(rc, 11)  # gate passes: spec exists
        self.assertIn("剩余硬门", out)
        self.assertIn("verify 证据", out)

    def test_commit_exempt_skips_preview(self) -> None:
        self._write_spec("demo", "spec-ready")
        self._stage_business_change()
        rc, out = self._capture(
            commit.commit, self.root,
            ["-m", "wip"], no_spec_reason="infra chore",
        )
        self.assertNotEqual(rc, 11)
        self.assertNotIn("剩余硬门", out)

    def test_commit_multiple_in_progress_single_line(self) -> None:
        self._write_spec("demo", "in-progress")
        self._write_spec("second", "in-progress")
        self._stage_business_change()
        rc, out = self._capture(
            commit.commit, self.root, ["-m", "wip"]
        )
        self.assertNotEqual(rc, 11)
        self.assertIn("2 个 in-progress spec", out)
        self.assertNotIn("🗺️", out)


if __name__ == "__main__":
    unittest.main()
