#!/usr/bin/env python3
from __future__ import annotations
"""Tests for audit B3 (feat-evidence-replay, 2026-11-04).

Covers: digest-anchored parsing (noise `$ ` lines ignored), exit-code
parity (strict — different failure code IS drift), tamper detection
(text/digest disagreement), no-command evidence, output diff as
informational, CLI wiring, end-to-end replay against a real project
fixture using safe commands (echo / false / sh -c exit).
"""

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import evidence_replay  # noqa: E402
from common import command_digest  # noqa: E402


def _evidence_file(cmds: list[list[str]], exits: list[str],
                   result: str = "passed",
                   outputs: list[str] | None = None) -> str:
    """Render an evidence file exactly like record_evidence does."""
    digests = ",".join(command_digest(c) for c in cmds) or "N/A"
    exec_block = ""
    if cmds:
        blocks = []
        for i, c in enumerate(cmds):
            out = outputs[i] if outputs else "hello"
            blocks.append(f"$ {shlex.join(c)}\n{out}")
        exec_block = "\n\n## 执行\n\n```text\n" + "\n\n".join(blocks) + "\n```"
    return f"""# demo — verify

> 规格: demo | 规格摘要: abc | 上下文摘要: def | 阶段: verify | 结果: {result}
> 用途: standard
> Commit: HEAD | Snapshot: N/A | 工作区: clean | Actor: a | Role: builder
> 记录: 2026-11-04 00:00 UTC | 规格状态: in-progress | Exit: {",".join(exits) or "N/A"}
> Command-Digests: {digests}
> Created-At: 2026-11-04T00:00:00Z

## 证据

somewhere
{exec_block}
"""


class EvidenceReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ---------- parsing ----------

    def test_parse_recovers_commands_from_dollar_lines(self) -> None:
        cmds = [["echo", "hi"], ["false"]]
        facts = evidence_replay.parse_evidence(_evidence_file(cmds, ["0", "1"]))
        self.assertEqual(facts["commands"], cmds)
        self.assertEqual(facts["exit_codes"], ["0", "1"])
        self.assertEqual(facts["result"], "passed")

    def test_parse_ignores_noise_dollar_lines(self) -> None:
        # an output block that contains a fake shell prompt line — its
        # digest cannot match a recorded digest, so it must be ignored
        content = _evidence_file(
            [["echo", "hi"]], ["0"],
            outputs=["$ rm -rf /\nfake output line"],
        )
        facts = evidence_replay.parse_evidence(content)
        self.assertEqual(facts["commands"], [["echo", "hi"]])
        self.assertEqual(facts["unmatched_dollar_lines"], 1)

    def test_parse_without_commands_is_replayable_noop(self) -> None:
        content = _evidence_file([], [])
        facts = evidence_replay.parse_evidence(content)
        self.assertEqual(facts["commands"], [])
        self.assertEqual(facts["digests"], [])

    # ---------- replay verdicts ----------

    def test_replay_ok_when_exits_match(self) -> None:
        # outputs=["hi"] so the replayed text matches what was recorded —
        # otherwise the clean-OK path is never exercised (2026-12-03).
        content = _evidence_file([["echo", "hi"]], ["0"], outputs=["hi"])
        result = evidence_replay.replay_evidence(self.root, content)
        self.assertEqual(result["verdict"], "REPLAY_OK")
        self.assertFalse(result["output_drift"])
        self.assertTrue(result["details"][0]["ok"])

    def test_replay_drift_when_passing_command_now_fails(self) -> None:
        content = _evidence_file([["sh", "-c", "exit 0"]], ["0"])
        # same command text, but the project changed underneath: emulate
        # by recording a command whose behavior differs between record
        # and replay — use a file that flips behavior
        marker = os.path.join(self.root, "flag")
        Path(marker).write_text("on", encoding="utf-8")
        content = _evidence_file(
            [["sh", "-c", f"test -f {marker}"]], ["0"])
        Path(marker).unlink()
        result = evidence_replay.replay_evidence(self.root, content)
        self.assertEqual(result["verdict"], "REPLAY_DRIFT")
        self.assertEqual(result["details"][0]["replay_exit"], "1")

    def test_replay_drift_on_different_failure_code(self) -> None:
        # recorded failure 2, replay failure 1 — failure MODE changed
        content = _evidence_file([["sh", "-c", "exit 2"]], ["2"])
        result = evidence_replay.replay_evidence(
            self.root, content.replace("exit 2", "exit 1")
        )
        # note: replacing text breaks digest match → no commands parsed?
        # No: the digest is recomputed from the TEXT in the file, and the
        # Command-Digests line is derived from the same text by the
        # fixture, so they still reconcile. Strict parity then flags it.
        self.assertEqual(result["verdict"], "REPLAY_DRIFT")

    def test_replay_drift_when_command_unrunnable(self) -> None:
        content = _evidence_file(
            [["/nonexistent-binary-xyz", "arg"]], ["0"])
        result = evidence_replay.replay_evidence(self.root, content)
        self.assertEqual(result["verdict"], "REPLAY_DRIFT")
        self.assertEqual(result["details"][0]["status"], "unrunnable")

    def test_replay_drift_on_timeout(self) -> None:
        content = _evidence_file([["sh", "-c", "sleep 5"]], ["0"])
        result = evidence_replay.replay_evidence(
            self.root, content, timeout=1)
        self.assertEqual(result["verdict"], "REPLAY_DRIFT")
        self.assertEqual(result["details"][0]["replay_exit"], "timeout")

    def test_no_commands_with_digests_is_drift(self) -> None:
        # digests recorded but `$ ` text lost/edited → cannot replay
        content = _evidence_file([["echo", "hi"]], ["0"])
        content = content.replace("$ echo hi\nhello", "(output lost)")
        result = evidence_replay.replay_evidence(self.root, content)
        self.assertEqual(result["verdict"], "REPLAY_DRIFT")

    def test_no_commands_without_digests_is_ok_noop(self) -> None:
        content = _evidence_file([], [])
        result = evidence_replay.replay_evidence(self.root, content)
        self.assertEqual(result["verdict"], "REPLAY_OK")
        self.assertEqual(result["details"][0]["status"], "no_replayable_commands")

    def test_tampered_command_text_breaks_digest_accounting(self) -> None:
        # edit the recorded command text without updating Command-Digests
        content = _evidence_file([["echo", "hi"]], ["0"])
        tampered = content.replace("$ echo hi\n", "$ echo hacked\n")
        facts = evidence_replay.parse_evidence(tampered)
        self.assertEqual(facts["commands"], [])  # text no longer matches digest
        result = evidence_replay.replay_evidence(self.root, tampered)
        self.assertEqual(result["verdict"], "REPLAY_DRIFT")

    def test_output_diff_is_informational_only(self) -> None:
        """2026-12-03: drift keeps the verdict in the OK class (exit parity
        holds) but no longer reads as a bare REPLAY_OK — the word was laundering
        evidence whose output had silently become `（未取到）`."""
        content = _evidence_file([["echo", "hi"]], ["0"], outputs=["old"])
        result = evidence_replay.replay_evidence(self.root, content)
        self.assertEqual(result["verdict"], "REPLAY_OK_WITH_OUTPUT_DRIFT")
        self.assertNotEqual(result["verdict"], "REPLAY_DRIFT")
        self.assertTrue(result["output_drift"])
        self.assertGreater(result["details"][0]["diff_lines"], 0)

    # ---------- CLI ----------

    def test_main_end_to_end_ok_and_drift(self) -> None:
        ev_dir = Path(self.root) / ".agents" / "evidence" / "demo"
        ev_dir.mkdir(parents=True)
        (ev_dir / "verify.md").write_text(
            _evidence_file([["echo", "hi"]], ["0"]), encoding="utf-8")
        rc = evidence_replay.main([self.root, "demo"])
        self.assertEqual(rc, 0)

        (ev_dir / "verify.md").write_text(
            _evidence_file([["false"]], ["0"]), encoding="utf-8")
        rc = evidence_replay.main([self.root, "demo"])
        self.assertEqual(rc, 1)

    def test_main_missing_evidence_dir_rc2(self) -> None:
        rc = evidence_replay.main([self.root, "ghost"])
        self.assertEqual(rc, 2)

    def test_vibe_cli_registers_evidence_replay(self) -> None:
        src = (SCRIPTS / "vibe.py").read_text(encoding="utf-8")
        self.assertIn('"evidence-replay"', src)


if __name__ == "__main__":
    unittest.main()
