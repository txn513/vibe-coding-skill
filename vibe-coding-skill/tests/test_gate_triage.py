#!/usr/bin/env python3
from __future__ import annotations
"""Tests for S1 (gate-triage: permanently-red advisory detection)."""

import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import gate_triage  # noqa: E402


class ParseHookAdvisoriesTests(unittest.TestCase):
    def test_block_advisory_without_exit_is_found(self) -> None:
        text = (
            "#!/bin/bash\n"
            'if ! python3 "$PROJECT_ROOT/scripts/doctor_x.py" --only-changed 2>/dev/null; then\n'
            '    echo "💡 提示: 自己跑"\n'
            "fi\n"
            "python3 other.py\n"
        )
        checks = gate_triage.parse_hook_advisories(text)
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0]["kind"], "block")
        self.assertEqual(checks[0]["start"], 1)
        self.assertEqual(checks[0]["end"], 3)
        self.assertIn("doctor_x.py", checks[0]["command"])
        self.assertNotIn("if", checks[0]["command"].split()[0])

    def test_block_with_exit_is_blocking_not_advisory(self) -> None:
        text = (
            "if ! python3 scripts/strict.py; then\n"
            '    echo "nope"\n'
            "    exit 1\n"
            "fi\n"
        )
        self.assertEqual(gate_triage.parse_hook_advisories(text), [])

    def test_exit_with_variable_counts_as_blocking(self) -> None:
        # conservative: exit $RC must NOT be classified advisory
        text = (
            "if ! python3 scripts/x.py; then\n"
            "    exit $RC\n"
            "fi\n"
        )
        self.assertEqual(gate_triage.parse_hook_advisories(text), [])

    def test_inline_or_true_and_or_echo_are_advisory(self) -> None:
        text = (
            "python3 scripts/a.py || true\n"
            "python3 scripts/b.py || echo 'warn only'\n"
            "python3 scripts/c.py || exit 1\n"
        )
        checks = gate_triage.parse_hook_advisories(text)
        self.assertEqual([c["start"] for c in checks], [0, 1])

    def test_nested_if_inside_block_does_not_confuse_parser(self) -> None:
        text = (
            "if ! python3 scripts/outer.py; then\n"
            "    if [ -f marker ]; then\n"
            '        echo "nested"\n'
            "    fi\n"
            "fi\n"
            "echo done\n"
        )
        checks = gate_triage.parse_hook_advisories(text)
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0]["end"], 4)

    def test_script_named_then_py_not_corrupted(self) -> None:
        text = (
            "if ! python3 scripts/check_then.py; then\n"
            '    echo "warn"\n'
            "fi\n"
        )
        checks = gate_triage.parse_hook_advisories(text)
        self.assertEqual(len(checks), 1)
        self.assertIn("check_then.py", checks[0]["command"])


class ExtractPythonScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, "scripts"))
        Path(self.root, "scripts", "doctor_x.py").write_text("print('x')\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_resolves_project_root_variable(self) -> None:
        script, args = gate_triage.extract_python_script(
            'python3 "$PROJECT_ROOT/scripts/doctor_x.py" --only-changed',
            self.root)
        self.assertEqual(script, os.path.join(self.root, "scripts", "doctor_x.py"))
        self.assertEqual(args, ["--only-changed"])

    def test_resolves_pwd_variable(self) -> None:
        # real hooks use $PWD / ${PWD} too (seen in smoke test)
        script, _args = gate_triage.extract_python_script(
            'python3 "$PWD/scripts/doctor_x.py"', self.root)
        self.assertEqual(script, os.path.join(self.root, "scripts", "doctor_x.py"))

    def test_unresolved_variable_is_skipped(self) -> None:
        script, _args = gate_triage.extract_python_script(
            'python3 "$MYSTERY_ROOT/scripts/doctor_x.py"', self.root)
        self.assertIsNone(script)

    def test_redirection_tokens_are_dropped(self) -> None:
        _script, args = gate_triage.extract_python_script(
            "python3 scripts/doctor_x.py --only-changed 2>/dev/null",
            self.root)
        self.assertEqual(args, ["--only-changed"])

    def test_outside_project_script_not_resolved(self) -> None:
        script, _args = gate_triage.extract_python_script(
            "python3 /etc/evil/collector.py", self.root)
        self.assertIsNone(script)


class PatchTests(unittest.TestCase):
    def test_comment_block_and_patch(self) -> None:
        text = (
            "#!/bin/bash\n"
            "if ! python3 scripts/x.py; then\n"
            '    echo "warn"\n'
            "fi\n"
        )
        check = gate_triage.parse_hook_advisories(text)[0]
        patched = gate_triage.comment_block(text.splitlines(), check["start"], check["end"])
        self.assertTrue(patched[1].startswith("# "))
        self.assertTrue(patched[3].startswith("# "))
        self.assertFalse(patched[0].startswith("# "))
        patch = gate_triage.build_patch("hook", text, check)
        self.assertIn("--- hook", patch)
        self.assertIn("+++ hook (triaged)", patch)
        self.assertIn("-", patch)


class TriageEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        hooks = os.path.join(self.root, ".git", "hooks")
        os.makedirs(hooks)
        os.makedirs(os.path.join(self.root, "scripts"))
        # always-red project-local advisory script (the H5 shape)
        Path(self.root, "scripts", "doctor_red.py").write_text(
            "import sys\nprint('934 problems')\nsys.exit(1)\n")
        # always-green advisory script
        Path(self.root, "scripts", "doctor_green.py").write_text("print('ok')\n")
        hook = os.path.join(hooks, "pre-commit")
        Path(hook).write_text(
            "#!/bin/bash\n"
            'if ! python3 "$PROJECT_ROOT/scripts/doctor_red.py" 2>/dev/null; then\n'
            '    echo "hint"\n'
            "fi\n"
            'if ! python3 "$PROJECT_ROOT/scripts/doctor_green.py"; then\n'
            '    echo "hint2"\n'
            "fi\n"
            "if ! python3 scripts/missing.py; then\n"
            '    echo "unresolved"\n'
            "fi\n"
        )
        os.chmod(hook, os.stat(hook).st_mode | stat.S_IXUSR)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_triage_finds_and_flags_permanently_red(self) -> None:
        report = gate_triage.triage(self.root)
        red = report["permanently_red"]
        self.assertEqual(len(red), 1)
        self.assertIn("doctor_red.py", red[0]["command"])
        self.assertEqual(red[0]["run"]["rc"], 1)
        # green advisory stays green; unresolved is skipped, not red
        others = {f["command"]: f for f in report["advisory_checks"]}
        green = [f for c, f in others.items() if "doctor_green" in c][0]
        self.assertFalse(green["permanently_red"])
        unresolved = [f for c, f in others.items() if "missing.py" in c][0]
        self.assertIsNone(unresolved["script"])
        self.assertFalse(unresolved["permanently_red"])

    def test_main_rc_and_patch(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = gate_triage.main([self.root, "--print-patch"])
        self.assertEqual(rc, 1)
        out = buf.getvalue()
        self.assertIn("常态红候选", out)
        self.assertIn("--- ", out)  # unified diff present

    def test_main_rc_zero_when_clean(self) -> None:
        # strip the red script's failure → project has only green advisory
        Path(self.root, "scripts", "doctor_red.py").write_text("print('fixed')\n")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = gate_triage.main([self.root])
        self.assertEqual(rc, 0)
        self.assertIn("无常态红候选", buf.getvalue())

    def test_no_run_mode_skips_execution(self) -> None:
        report = gate_triage.triage(self.root, run_probe=False)
        for f in report["advisory_checks"]:
            self.assertIsNone(f["run"])
            self.assertFalse(f["permanently_red"])

    def test_no_hooks_is_clean_zero(self) -> None:
        with tempfile.TemporaryDirectory() as empty:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = gate_triage.main([empty])
            self.assertEqual(rc, 0)
            self.assertIn("未发现 git hooks", buf.getvalue())

    def test_json_output_shape(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            gate_triage.main([self.root, "--json"])
        report = json.loads(buf.getvalue())
        self.assertEqual(report["schema"], "gate-triage-v1")
        self.assertEqual(len(report["advisory_checks"]), 3)

    def test_githooks_dir_also_scanned(self) -> None:
        gh = os.path.join(self.root, ".githooks")
        os.makedirs(gh)
        Path(gh, "pre-push").write_text(
            "if ! python3 scripts/doctor_red.py; then\n"
            '    echo "warn"\n'
            "fi\n")
        report = gate_triage.triage(self.root)
        hooks_rel = [os.path.basename(h) for h in report["hooks_scanned"]]
        self.assertIn("pre-push", hooks_rel)
        self.assertEqual(len(report["permanently_red"]), 2)


if __name__ == "__main__":
    unittest.main()
