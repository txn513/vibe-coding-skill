"""Skill-R-D-76 (2026-11-09): session artifacts must bind to THIS spec.

These are the four reverse probes from rd76-session-recording.md §验收,
plus the self-pollution hole found during the audit (a gate's own
`action=block` message containing "subagent" must NOT become evidence).
Pure unittest so it runs on both 3.9 pytest and 3.14 unittest.
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import record_review  # noqa: E402
import review_session  # noqa: E402

SPEC = "demo-spec"


def _project() -> str:
    root = tempfile.mkdtemp(prefix="rd76-test-")
    return root


def _write(root: str, name: str, body: str, mtime: float | None = None) -> str:
    directory = review_session.sessions_dir(root)
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, name)
    Path(path).write_text(body, encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _stamp(delta_seconds: int = 0) -> str:
    when = datetime.now(timezone.utc) + timedelta(seconds=delta_seconds)
    return when.strftime("%Y%m%dT%H%M%SZ")


def _artifact(spec: str = SPEC, verdict: str = "APPROVED",
              stamp: str | None = None,
              raw: str = "VERDICT: APPROVED\nchecked api.py:42") -> str:
    return (
        f"# Review Session Artifact — {spec}\n"
        f"> spec: {spec}\n"
        f"> recorded_at: {stamp or _stamp()}\n"
        f"> verdict: {verdict}\n"
        f"> command: pi --print --no-session 用 reviewer 评审\n"
        f"> model: demo-model\n"
        f"> output_sha256_12: abcdef123456\n"
        "\n## 原始输出（已脱敏）\n\n"
        "```text\n"
        f"{raw}\n"
        "```\n"
    )


def _enforce(root: str, spec: str = SPEC) -> tuple[str | None, str]:
    """Run the real gate; return (error_message_or_None, stdout)."""
    buf = io.StringIO()
    err = None
    with contextlib.redirect_stdout(buf):
        try:
            record_review._enforce_independent_session(
                root, "pi-agent-independent-session", spec)
        except ValueError as exc:
            err = str(exc)
    return err, buf.getvalue()


class RoundTripTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = _project()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            self.root, ignore_errors=True))
        os.environ.pop(review_session.BYPASS_ENV, None)
        self.addCleanup(os.environ.pop, review_session.BYPASS_ENV, None)

    def test_write_then_find_is_ok(self) -> None:
        path = review_session.write_artifact(
            self.root, SPEC, "VERDICT: APPROVED\napi.py:42 ok",
            command="pi --print --no-session", model="demo")
        self.assertTrue(os.path.isfile(path))
        result = review_session.find_valid_session(self.root, SPEC)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["path"], path)

    def test_project_side_format_is_recognised(self) -> None:
        # Fixture mirrors record_review_session.sh (chore-review-session-artifact-gate)
        _write(self.root, f"{SPEC}-20261109T080000Z.md", _artifact())
        self.assertEqual(
            review_session.find_valid_session(self.root, SPEC)["status"], "ok")

    def test_writer_redacts_secrets(self) -> None:
        path = review_session.write_artifact(
            self.root, SPEC, "VERDICT: APPROVED\nAPI_KEY=hunter2 TOKEN=abc")
        content = Path(path).read_text(encoding="utf-8")
        self.assertNotIn("hunter2", content)
        self.assertNotIn("TOKEN=abc", content)
        self.assertIn("[REDACTED]", content)

    def test_illegal_spec_rejected(self) -> None:
        with self.assertRaises(ValueError):
            review_session.write_artifact(self.root, "../escape", "x")
        self.assertEqual(
            review_session.find_valid_session(self.root, "../escape")["status"],
            "invalid")


class ReverseProbeTests(unittest.TestCase):
    """rd76-session-recording.md §验收: all four must go RED."""

    def setUp(self) -> None:
        self.root = _project()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            self.root, ignore_errors=True))
        os.environ.pop(review_session.BYPASS_ENV, None)
        self.addCleanup(os.environ.pop, review_session.BYPASS_ENV, None)

    def test_1_no_sessions_dir_is_advisory_not_red(self) -> None:
        err, out = _enforce(self.root)
        self.assertIsNone(err)
        self.assertIn("review_session_advisory", out)

    def test_2_dir_exists_but_no_artifact_is_red(self) -> None:
        os.makedirs(review_session.sessions_dir(self.root), exist_ok=True)
        err, _ = _enforce(self.root)
        self.assertIsNotNone(err)
        self.assertIn("Skill-R-D-76", err)

    def test_3_artifact_for_another_spec_is_red(self) -> None:
        _write(self.root, "other-spec-20261109T080000Z.md",
               _artifact(spec="other-spec"))
        err, _ = _enforce(self.root)
        self.assertIsNotNone(err)
        self.assertIn("无一有效", err)

    def test_4_invalid_verdict_is_red(self) -> None:
        _write(self.root, f"{SPEC}-20261109T080000Z.md",
               _artifact(verdict="UNKNOWN"))
        err, _ = _enforce(self.root)
        self.assertIsNotNone(err)
        self.assertIn("verdict", err)

    def test_5_empty_raw_output_is_red(self) -> None:
        body = _artifact(raw="   ")
        _write(self.root, f"{SPEC}-20261109T080000Z.md", body)
        err, _ = _enforce(self.root)
        self.assertIsNotNone(err)
        self.assertIn("原始输出", err)

    def test_6_future_recorded_at_is_red(self) -> None:
        _write(self.root, f"{SPEC}-future.md",
               _artifact(stamp=_stamp(3600)))
        err, _ = _enforce(self.root)
        self.assertIsNotNone(err)
        self.assertIn("未来时间", err)

    def test_7_valid_artifact_is_green(self) -> None:
        _write(self.root, f"{SPEC}-20261109T080000Z.md", _artifact())
        err, _ = _enforce(self.root)
        self.assertIsNone(err)


class NoLogGrepTests(unittest.TestCase):
    """The three old holes + the self-pollution hole must all stay RED."""

    def setUp(self) -> None:
        self.root = _project()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            self.root, ignore_errors=True))
        os.environ.pop(review_session.BYPASS_ENV, None)
        self.addCleanup(os.environ.pop, review_session.BYPASS_ENV, None)
        # The sessions dir EXISTS → strict mode; only log "evidence" is offered.
        os.makedirs(review_session.sessions_dir(self.root), exist_ok=True)
        self.log = os.path.join(self.root, ".agents", "enforcer-log.md")
        os.makedirs(os.path.dirname(self.log), exist_ok=True)

    def _assert_red(self, log_line: str) -> None:
        Path(self.log).write_text(log_line + "\n", encoding="utf-8")
        err, _ = _enforce(self.root)
        self.assertIsNotNone(err, f"log line wrongly accepted: {log_line}")

    def test_old_unrelated_line_mentioning_subagent(self) -> None:
        self._assert_red(
            "- `2026-07-01T00:00:00Z` `R10` `action=pass` cmd=`vibe status` "
            "message=`之前用 subagent 查过`")

    def test_failed_attempt_with_pi_print(self) -> None:
        self._assert_red(
            "- `2026-11-09T00:00:00Z` `Skill-R-D-59` `action=block` "
            "cmd=`pi --print --no-session 用 reviewer 评审` message=`blocked`")

    def test_gates_own_block_message_self_pollution(self) -> None:
        self._assert_red(
            "- `2026-11-09T00:00:00Z` `Skill-R-D-59` `action=block` "
            "cmd=`python3 scripts/record_review.py --reviewer independent` "
            "message=`Skill-R-D-59: 声称独立 review 但 enforcer-log 无独立 session "
            "调用记录。请先跑独立 subagent/session（Pi：用 reviewer 评审 …）`")

    def test_log_is_never_read_by_the_module(self) -> None:
        # A poison log plus a valid artifact: still green (log irrelevant).
        self._assert_red("message=`subagent`")  # sanity: strict mode is on
        _write(self.root, f"{SPEC}-ok.md", _artifact())
        err, _ = _enforce(self.root)
        self.assertIsNone(err)


class EscapeHatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = _project()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            self.root, ignore_errors=True))
        os.environ.pop(review_session.BYPASS_ENV, None)
        self.addCleanup(os.environ.pop, review_session.BYPASS_ENV, None)

    def test_env_off_bypasses_and_leaves_marker(self) -> None:
        os.makedirs(review_session.sessions_dir(self.root), exist_ok=True)
        os.environ[review_session.BYPASS_ENV] = "off"
        err, out = _enforce(self.root)
        self.assertIsNone(err)
        self.assertIn("review_session_gate: bypassed", out)


class ReviewFileRelativeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = _project()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            self.root, ignore_errors=True))

    def test_artifact_written_after_review_is_rejected_when_asked(self) -> None:
        review = os.path.join(self.root, "review.md")
        Path(review).write_text("pending", encoding="utf-8")
        now = datetime.now().timestamp()
        os.utime(review, (now - 100, now - 100))
        _write(self.root, f"{SPEC}-late.md", _artifact(), mtime=now)
        result = review_session.find_valid_session(
            self.root, SPEC, review_file=review)
        self.assertEqual(result["status"], "invalid")
        self.assertIn("事后补写", result["reason"])


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = _project()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            self.root, ignore_errors=True))

    def test_empty_output_rejected(self) -> None:
        out = os.path.join(self.root, "empty.txt")
        Path(out).write_text("   \n", encoding="utf-8")
        self.assertEqual(
            review_session.main([self.root, SPEC, out]), 2)

    def test_normal_recording_writes_artifact(self) -> None:
        out = os.path.join(self.root, "rv.out")
        Path(out).write_text("VERDICT: APPROVED\napi.py:42 ok",
                             encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = review_session.main([
                self.root, SPEC, out, "--command", "pi --print --no-session",
                "--model", "demo"])
        self.assertEqual(rc, 0)
        self.assertIn("已记录", buf.getvalue())
        self.assertEqual(
            review_session.find_valid_session(self.root, SPEC)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
