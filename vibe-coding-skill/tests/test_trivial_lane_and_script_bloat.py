"""S1 trivial lane + R4 verify-script bloat brake (2026-12-03).

Background (RETRO-swap-overhead): a 5-line config change cost 3h45m / 52 files /
+7368 lines / 9 review rounds, because the only lane available was the
architecture-grade one (spec → 10 ACs → plan review → 571 lines of verify
scripts → 3 code review rounds). Meanwhile 20/81 `--quick` commits were business
code — the existing advisory was ignored.

Two mechanisms, both asserted here:
  · `--trivial-kind docs|config|agents-md` — a sanctioned lane for changes that
    touch no executable file, with a HARD extension-based runtime check (so it
    cannot become the backdoor `--quick` was);
  · a bloat brake that says out loud when changed verify scripts dwarf the code
    they verify.

Every assertion is behavioural, so removing either mechanism turns these red.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import commit  # noqa: E402
import record_evidence  # noqa: E402


def _git(root: str, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)


class _Repo(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "t@example.com")
        _git(self.root, "config", "user.name", "t")
        Path(self.root, "README.md").write_text("init\n", encoding="utf-8")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "init")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, rel: str, content: str) -> None:
        path = Path(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def _stage_all(self) -> None:
        _git(self.root, "add", "-A")


class TrivialKindParsingTests(unittest.TestCase):
    def test_accepts_each_kind(self) -> None:
        for kind in ("docs", "config", "agents-md"):
            with self.subTest(kind=kind):
                _cleaned, state = commit._parse_manual_argv(
                    ["--trivial-kind", kind, "-m", "x"]
                )
                self.assertEqual(state.get("trivial_kind"), kind)
                self.assertNotIn("fatal", state)

    def test_missing_value_is_fatal(self) -> None:
        _cleaned, state = commit._parse_manual_argv(["--trivial-kind"])
        self.assertIn("fatal", state)

    def test_invalid_value_is_fatal(self) -> None:
        _cleaned, state = commit._parse_manual_argv(
            ["--trivial-kind", "whatever", "-m", "x"]
        )
        self.assertIn("fatal", state)

    def test_flag_is_stripped_from_git_argv(self) -> None:
        cleaned, _state = commit._parse_manual_argv(
            ["--trivial-kind", "docs", "-m", "x"]
        )
        self.assertNotIn("--trivial-kind", cleaned)
        self.assertNotIn("docs", cleaned)


class RuntimeDetectionTests(unittest.TestCase):
    def test_extension_beats_layout(self) -> None:
        """A shell script is runtime even in a directory no prefix list names."""
        hits = commit._runtime_files_by_extension(["deploy/prod.sh", "docs/a.md"])
        self.assertEqual(hits, ["deploy/prod.sh"])

    def test_tests_are_exempt(self) -> None:
        files = ["backend/tests/test_x.py", "src/app.test.ts", "src/app.py"]
        self.assertEqual(
            commit._runtime_files_by_extension(files), ["src/app.py"]
        )

    def test_gate_config_counts_as_runtime(self) -> None:
        """A "config" change that weakens CI is not trivial."""
        for path in (".github/workflows/ci.yml", ".gitlab-ci.yml", "Jenkinsfile"):
            with self.subTest(path=path):
                self.assertEqual(
                    commit._runtime_files_by_extension([path]), [path]
                )

    def test_extensionless_shebang_script_is_runtime(self) -> None:
        """A wrapper script without an extension would pass as docs otherwise."""
        with tempfile.TemporaryDirectory() as root:
            target = Path(root, "bin", "tool")
            target.parent.mkdir(parents=True)
            target.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
            hits = commit._runtime_files_by_extension(
                ["bin/tool"], project_root=root
            )
            self.assertEqual(hits, ["bin/tool"])

    def test_extensionless_binary_without_signal_is_ignored(self) -> None:
        """No extension, no shebang, no exec bit: treated as data (safe default
        is over-blocking, but a blob that looks like nothing must not break
        legitimate asset commits)."""
        with tempfile.TemporaryDirectory() as root:
            target = Path(root, "assets", "logo")
            target.parent.mkdir(parents=True)
            target.write_bytes(b"\x89PNG\r\n")
            self.assertEqual(
                commit._runtime_files_by_extension(["assets/logo"], project_root=root),
                [],
            )

    def test_esm_cjs_extensions_are_runtime(self) -> None:
        """D1 (2026-12-03): `.mjs`/`.cjs` are the real ESM/CJS extensions and
        were missing, so a gate's own logic (`lane-guard-logic.mjs`) or an
        evidence producer (`verify*.mjs`) could pass as a "config" trivial
        commit — the exact hole the lane exists to close."""
        for path in (
            "pi-packages/incremental-lane/extensions/lane-guard-logic.mjs",
            "tools/convert.cjs",
            "src/a.mts",
            "src/b.cts",
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    commit._runtime_files_by_extension([path]), [path]
                )

    def test_stylesheet_and_markup_are_runtime(self) -> None:
        """D2: a frontend `.css`/`.html` is user-visible runtime output — one
        stylesheet edit misaligns the page — so it must not count as trivial."""
        for path in ("frontend/styles.css", "frontend/index.html", "public/a.htm"):
            with self.subTest(path=path):
                self.assertEqual(
                    commit._runtime_files_by_extension([path]), [path]
                )

    def test_docs_only_commit_stays_trivial(self) -> None:
        """Widening the list must not swallow real docs changes."""
        self.assertEqual(
            commit._runtime_files_by_extension(
                ["README.md", "docs/guide.md", ".agents/AGENTS.md"]
            ),
            [],
        )

    def test_is_test_path_variants(self) -> None:
        for path in ("tests/a.py", "backend/tests/a.py", "test_a.py",
                     "a_test.py", "x.spec.js", "x.test.ts"):
            with self.subTest(path=path):
                self.assertTrue(commit._is_test_path(path))
        for path in ("backend/app.py", "src/testing_utils.py", ".agents/specs/a.md"):
            with self.subTest(path=path):
                self.assertFalse(commit._is_test_path(path))


class BypassLaneGateTests(_Repo):
    def test_trivial_lane_rejects_runtime_code(self) -> None:
        self._write("backend/app.py", "x = 1\n")
        self._stage_all()
        violation = commit._bypass_lane_violation(self.root, "config", False)
        self.assertIsNotNone(violation)
        assert violation is not None
        self.assertEqual(violation[0], "trivial")
        self.assertIn("backend/app.py", violation[1])

    def test_trivial_lane_allows_docs_and_config(self) -> None:
        self._write("AGENTS.md", "docs\n")
        self._write("config/app.yaml", "a: 1\n")
        self._stage_all()
        self.assertIsNone(commit._bypass_lane_violation(self.root, "docs", False))

    def test_trivial_lane_allows_test_only_changes(self) -> None:
        self._write("backend/tests/test_a.py", "def test_a():\n    assert 1\n")
        self._stage_all()
        self.assertIsNone(commit._bypass_lane_violation(self.root, "config", False))

    def test_quick_is_hard_blocked_on_runtime_code(self) -> None:
        self._write("backend/app.py", "x = 1\n")
        self._stage_all()
        violation = commit._bypass_lane_violation(self.root, "", True)
        self.assertIsNotNone(violation)
        assert violation is not None
        self.assertEqual(violation[0], "quick")

    def test_quick_still_allowed_for_governance_only(self) -> None:
        self._write(".agents/specs/x.md", "> 状态: done\n")
        self._stage_all()
        self.assertIsNone(commit._bypass_lane_violation(self.root, "", True))

    def test_no_bypass_flags_no_violation(self) -> None:
        self._write("backend/app.py", "x = 1\n")
        self._stage_all()
        self.assertIsNone(commit._bypass_lane_violation(self.root, "", False))


class ScriptBloatBrakeTests(_Repo):
    SCRIPT = "\n".join(f"echo step{i}" for i in range(60)) + "\n"

    def test_fires_when_scripts_dwarf_a_docs_change(self) -> None:
        self._write("AGENTS.md", "tweaked\n")
        self._write(".agents/.local/verify.sh", self.SCRIPT)
        self._stage_all()
        msg = record_evidence._verification_script_bloat(self.root)
        self.assertIsNotNone(msg)
        assert msg is not None
        self.assertIn("验证脚本相对改动过大", msg)

    def test_quiet_for_a_normal_change(self) -> None:
        self._write("backend/app.py", "\n".join(f"x{i} = {i}" for i in range(300)))
        self._write(".agents/.local/verify.sh", self.SCRIPT)
        self._stage_all()
        self.assertIsNone(record_evidence._verification_script_bloat(self.root))

    def test_quiet_below_minimum_size(self) -> None:
        self._write("AGENTS.md", "tweaked\n")
        self._write(".agents/.local/verify.sh", "echo one\n")
        self._stage_all()
        self.assertIsNone(record_evidence._verification_script_bloat(self.root))

    def test_quiet_without_scripts(self) -> None:
        self._write("AGENTS.md", "tweaked\n")
        self._stage_all()
        self.assertIsNone(record_evidence._verification_script_bloat(self.root))


if __name__ == "__main__":
    unittest.main()


class TrivialLaneUsageTests(_Repo):
    """The trailer must be readable back, or over-use is invisible."""

    def _commit_with(self, subject: str, trailer: str) -> None:
        path = Path(self.root, "doc.md")
        path.write_text(subject + "\n", encoding="utf-8")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", f"{subject}\n\n{trailer}")

    def test_quiet_below_threshold(self) -> None:
        import doctor_project

        self._commit_with("docs: one", "Trivial-Kind: docs")
        warnings = []
        doctor_project._check_trivial_lane_usage(self.root, warnings)
        self.assertEqual(warnings, [])

    def test_warns_on_a_pattern(self) -> None:
        import doctor_project

        for i in range(3):
            self._commit_with(f"docs: {i}", "Trivial-Kind: config")
        warnings = []
        doctor_project._check_trivial_lane_usage(self.root, warnings)
        self.assertEqual(len(warnings), 1)
        self.assertIn("trivial 快道", warnings[0])
        self.assertIn("3", warnings[0])

    def test_ignores_commits_without_trailer(self) -> None:
        import doctor_project

        for i in range(3):
            self._commit_with(f"feat: {i}", "Vibe-Commit: yes")
        warnings = []
        doctor_project._check_trivial_lane_usage(self.root, warnings)
        self.assertEqual(warnings, [])
