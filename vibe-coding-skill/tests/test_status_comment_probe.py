#!/usr/bin/env python3
from __future__ import annotations
"""Reverse probes for status-parsing vs quoted gate text (R-D-119 class).

A spec may legitimately quote gate lines inside HTML comments (e.g.
"删第二行 `> 状态: in-progress`"). Before the 2026-11-15 fix, the
unanchored literal search in _get_in_progress_specs matched the QUOTED
text — a blocked spec looked in-progress, ghost entries silently
disarmed the no-spec commit gate and the gate preview. These tests
lock the fix: strip comments, anchor to line start.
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

import commit  # noqa: E402
import preflight  # noqa: E402


GHOST_COMMENT = (
    "<!-- 注 2026-11-03：删第二行 `> 状态: in-progress`（废弃重影；"
    "权威状态以首行 + activity 为准）-->"
)


class StatusRegexCommentProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, ".agents", "specs"))
        os.environ.pop("VIBE_SKIP_GATE_PREVIEW", None)

    def tearDown(self) -> None:
        os.environ.pop("VIBE_SKIP_GATE_PREVIEW", None)
        self._tmp.cleanup()

    def _write_spec(self, name: str, text: str) -> None:
        (Path(self.root) / ".agents" / "specs" / f"{name}.md").write_text(
            text, encoding="utf-8"
        )

    # ---------- 1. the exact real-project ghost ----------

    def test_blocked_spec_quoting_inprogress_in_comment_is_not_in_progress(self):
        self._write_spec("ghost", (
            "> 状态: blocked | 创建: 2026-10-29 | 更新: 2026-11-03\n"
            "> Blocked-Kind: acceptance-env\n\n"
            "# ghost\n\n" + GHOST_COMMENT + "\n"
        ))
        self.assertEqual(
            commit._get_in_progress_specs(self.root), [],
            "a comment quoting `> 状态: in-progress` must NOT count as "
            "in-progress (this ghost silently disarmed the no-spec gate)",
        )

    def test_genuinely_in_progress_spec_with_amendment_comment_still_detected(self):
        self._write_spec("real", (
            "> 状态: in-progress | 创建: 2026-11-01\n\n"
            "# real\n\n" + GHOST_COMMENT + "\n"
        ))
        self.assertEqual(
            commit._get_in_progress_specs(self.root), ["real"],
            "anchoring must not lose specs whose REAL status line follows "
            "a comment quoting another status",
        )

    def test_multiline_comment_block_containing_status_line_is_stripped(self):
        # Defense in depth: a multi-line comment block whose inner line
        # STARTS with `> 状态:` — anchoring alone would still match it.
        self._write_spec("blk", (
            "> 状态: blocked\n\n"
            "<!--\n> 状态: review\n历史记录，不要删\n-->\n"
        ))
        self.assertEqual(commit._get_in_progress_specs(self.root), [])

    def test_preflight_parses_blocked_not_ghost(self):
        self._write_spec("ghost", (
            "> 状态: blocked\n\n" + GHOST_COMMENT + "\n"
        ))
        buf, io_buf = None, io.StringIO()
        with redirect_stdout(io_buf):
            rc = preflight.run_preflight(self.root, "ghost")
        out = io_buf.getvalue()
        # blocked has no canonical forward path to done -> visible skip
        # naming the CORRECT status (pre-fix the ghost made it parse
        # in-progress and list fake remaining gates instead).
        self.assertEqual(rc, 0)
        self.assertIn("blocked", out)
        self.assertNotIn("in-progress → done", out)

    # ---------- 2. gate integration: ghost must not disarm gates ----------

    def test_no_spec_gate_fires_when_only_ghost_exists(self):
        # A project where the ONLY spec is the blocked ghost: before the
        # fix, _no_spec_in_progress_block() returned False (ghost counted)
        # and every business-code commit sailed through.
        self._write_spec("ghost", (
            "> 状态: blocked\n\n" + GHOST_COMMENT + "\n"
        ))
        # The gate also requires staged business code to judge at all.
        os.makedirs(os.path.join(self.root, "src"))
        (Path(self.root) / "src" / "main.py").write_text("x = 1\n")
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True,
                       stdout=subprocess.DEVNULL, env=env)
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True,
                       stdout=subprocess.DEVNULL, env=env)
        self.assertTrue(
            commit._no_spec_in_progress_block(self.root),
            "blocked spec + ghost comment must still count as 'no "
            "in-progress spec' for the commit gate",
        )

    def test_common_spec_status_ignores_comment(self):
        from common import spec_status
        self.assertEqual(spec_status("> 状态: blocked\n" + GHOST_COMMENT), "blocked")
        self.assertEqual(spec_status(GHOST_COMMENT), "draft")


if __name__ == "__main__":
    unittest.main()
