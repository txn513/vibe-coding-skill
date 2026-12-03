"""Mutation probe: revert the change, does verification go red? (2026-12-04)

Measured incident (172 min, 13 rounds): 47% of the time was B-class — criteria
that stayed green no matter what (a fixture that already contained the expected
string, a bare grep, a test exercising a neighbour). The author answered the
question by hand 3-4 times per round because nothing automated it.

These tests pin the four verdicts, because a probe that cannot be trusted to
distinguish them is worse than no probe: it would certify "有牙" for exactly the
criteria that are toothless.
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import generate_review  # noqa: E402
import init_project  # noqa: E402
import mutation_probe  # noqa: E402

SPEC = "# feat-x\n\n> 状态: in-progress\n\n## 目标\n\n- X\n\n## 验收标准\n\n- [ ] AC1\n"


def _git(root, *args):
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True
    )


class _Repo(unittest.TestCase):
    """A repo whose HEAD differs from `base` by one implementation file."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(self.root, "generic", force=True)
        (Path(self.root) / ".agents" / "specs" / "feat-x.md").write_text(
            SPEC, encoding="utf-8"
        )
        self._write("mod.py", "def add(a, b):\n    return a - b\n")
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "t@e.com")
        _git(self.root, "config", "user.name", "t")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "base", "--no-verify")
        self.base = _git(self.root, "rev-parse", "HEAD").stdout.strip()

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, name, text):
        (Path(self.root) / name).write_text(text, encoding="utf-8")

    def _commit_fix(self, text="def add(a, b):\n    return a + b\n", message="fix"):
        self._write("mod.py", text)
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", message, "--no-verify")

    def _probe(self, verify: list[str], **kw) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mutation_probe.probe(
                self.root, "feat-x", base=self.base, run=verify, timeout=120, **kw
            )
        return rc, buf.getvalue()


class VerdictTests(_Repo):
    # A verify command that really asserts the behaviour.
    CONTRACT = [sys.executable, "-c", "import mod; assert mod.add(2, 3) == 5"]

    def test_reverting_covered_change_goes_red(self):
        self._commit_fix()
        rc, out = self._probe(self.CONTRACT)
        self.assertEqual(rc, 0, out)
        self.assertIn("判据有牙", out)
        self.assertIn("verdict=PROBE_BITE", out)

    def test_vacuous_criterion_is_named(self):
        """The incident's `12 行 ✓ scripts/xxx` shape: true either way."""
        self._commit_fix()
        rc, out = self._probe([sys.executable, "-c", "assert True"])
        self.assertEqual(rc, 2, out)
        self.assertIn("仍然全绿", out)
        self.assertIn("toothless=mod.py", out)

    def test_structural_failure_is_weak_not_bite(self):
        """ImportError proves the file is referenced, not that behaviour is checked."""
        self._commit_fix("def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n")
        rc, out = self._probe([sys.executable, "-c", "from mod import add, sub"])
        self.assertEqual(rc, 0, out)
        self.assertIn("weak=mod.py", out)
        self.assertIn("verdict=PROBE_WEAK", out)
        self.assertIn("断言并未执行", out)

    def test_red_baseline_refuses_to_judge(self):
        """If verify already fails, 'revert makes it fail' proves nothing."""
        self._commit_fix()
        rc, out = self._probe([sys.executable, "-c", "raise SystemExit(3)"])
        self.assertEqual(rc, 4, out)
        self.assertIn("基线不绿", out)


class TargetSelectionTests(_Repo):
    def test_docs_only_change_has_nothing_to_probe(self):
        (Path(self.root) / "notes.md").write_text("hi\n", encoding="utf-8")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "docs", "--no-verify")
        rc, out = self._probe([sys.executable, "-c", "assert True"])
        self.assertEqual(rc, 4, out)
        self.assertIn("没有可执行的运行时文件", out)

    def test_tests_and_agents_dir_are_not_probed(self):
        (Path(self.root) / ".agents" / "specs" / "feat-x.md").write_text(
            SPEC + "\n- [ ] AC2\n", encoding="utf-8"
        )
        (Path(self.root) / "test_mod.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "spec+test", "--no-verify")
        rc, out = self._probe([sys.executable, "-c", "assert True"])
        self.assertEqual(rc, 4, out)

    def test_runtime_filter_is_shared_with_commit(self):
        """Not a copy: `.mjs` drifted once already, so it must stay one list."""
        files = ["a.mjs", "b.py", "c.md", "d.css"]
        self.assertEqual(
            mutation_probe._probe_targets(self.root, files),
            ["a.mjs", "b.py", "d.css"],
        )


class MaterialTests(_Repo):
    def _material(self) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            path = generate_review.generate_review(self.root, "feat-x")
        return Path(path).read_text(encoding="utf-8")

    def test_runtime_change_gets_probe_section(self):
        self._write("mod.py", "def add(a, b):\n    return a + b\n")
        text = self._material()
        self.assertIn("## 变异探针（判据是否有牙）", text)
        self.assertIn("第一条 blocking", text)

    def test_docs_only_change_gets_no_section(self):
        (Path(self.root) / "notes.md").write_text("hi\n", encoding="utf-8")
        text = self._material()
        self.assertNotIn("## 变异探针", text)

    def test_committed_work_still_gets_the_nudge(self):
        """A late reviewer must not lose the nudge just because work is committed."""
        evidence = Path(self.root) / ".agents" / "evidence" / "feat-x"
        evidence.mkdir(parents=True, exist_ok=True)
        (evidence / "verify.md").write_text(
            f"> 规格: feat-x | 规格摘要: x\n> Commit: {self.base}\n\n## 执行\n",
            encoding="utf-8",
        )
        self._commit_fix()
        text = self._material()
        self.assertIn("## 变异探针", text)
        self.assertIn("改动已提交", text)


class RecordTests(_Repo):
    def test_record_replaces_the_placeholder(self):
        self._commit_fix()
        buf = io.StringIO()
        with redirect_stdout(buf):
            path = generate_review.generate_review(self.root, "feat-x")
        rc, out = self._probe(
            [sys.executable, "-c", "import mod; assert mod.add(2, 3) == 5"],
            record=True,
        )
        self.assertEqual(rc, 0, out)
        text = Path(path).read_text(encoding="utf-8")
        self.assertNotIn("(等待作者粘贴 probe 结论)", text)
        self.assertIn("verdict=PROBE_BITE", text)

    def test_record_without_material_says_so(self):
        self._commit_fix()
        rc, out = self._probe([sys.executable, "-c", "assert True"], record=True)
        self.assertIn("没有找到待决的评审材料", out)


class DiffScanTests(unittest.TestCase):
    def test_extracts_runtime_files_from_a_diff(self):
        diff = "diff --git a/x.py b/x.py\n+++ b/x.py\n@@\n+1\n"
        self.assertEqual(generate_review._runtime_files_in_diff(diff), ["x.py"])

    def test_docs_diff_yields_nothing(self):
        diff = "diff --git a/x.md b/x.md\n+++ b/x.md\n@@\n+1\n"
        self.assertEqual(generate_review._runtime_files_in_diff(diff), [])


class MarkerStalenessTests(_Repo):
    """A recorded verdict must be bound to the code it measured."""

    def _marker(self, digest: str) -> str:
        return (
            "<!-- vibe:probe: verdict=PROBE_BITE; "
            f"base={self.base[:12]}; diff={digest}; "
            "toothless=-; weak=-; bite=mod.py -->"
        )

    def test_fresh_marker_is_not_stale(self):
        self._commit_fix()
        digest = mutation_probe._probed_diff_digest(self.root, self.base)
        self.assertTrue(digest)
        self.assertEqual(
            mutation_probe.stale_probe_reason(self.root, self._marker(digest)), ""
        )

    def test_code_changed_after_probe_is_flagged(self):
        self._commit_fix()
        digest = mutation_probe._probed_diff_digest(self.root, self.base)
        self._write("mod.py", "def add(a, b):\n    return a + b + 0\n")
        reason = mutation_probe.stale_probe_reason(self.root, self._marker(digest))
        self.assertIn("旧代码", reason)

    def test_no_marker_means_nothing_to_check(self):
        self.assertEqual(mutation_probe.stale_probe_reason(self.root, "no marker"), "")


if __name__ == "__main__":
    unittest.main()


class UncommittedWorkTests(_Repo):
    """The common case: fix, review, THEN commit.

    Probing only `base..HEAD` here would report "no changes" and the tool would
    be useless exactly when it is needed.
    """

    CONTRACT = [sys.executable, "-c", "import mod; assert mod.add(2, 3) == 5"]

    def test_uncommitted_fix_is_probed(self):
        self._write("mod.py", "def add(a, b):\n    return a + b\n")  # not committed
        rc, out = self._probe(self.CONTRACT)
        self.assertEqual(rc, 0, out)
        self.assertIn("包含未提交改动", out)
        self.assertIn("verdict=PROBE_BITE", out)

    def test_uncommitted_vacuous_criterion_is_named(self):
        self._write("mod.py", "def add(a, b):\n    return a + b\n")
        rc, out = self._probe([sys.executable, "-c", "assert True"])
        self.assertEqual(rc, 2, out)
        self.assertIn("toothless=mod.py", out)

    def test_each_file_is_judged_against_the_same_baseline(self):
        """REVERSE PROBE: restoring from HEAD instead of the snapshot wipes the
        uncommitted edit, so every later file looks red for the wrong reason.

        a.py is modified and covered; b.py is modified and covered by nothing.
        Correct run: bite=a.py, toothless=b.py. With the HEAD-restore bug,
        b.py would come out `bite` too — the assertion would fail because a.py
        had been rolled back, not because b.py matters.
        """
        self._write("a.py", "X = 0\n")
        self._write("b.py", "UNUSED = 1\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "add modules", "--no-verify")
        self.base = _git(self.root, "rev-parse", "HEAD").stdout.strip()
        self._write("a.py", "X = 1\n")
        self._write("b.py", "UNUSED = 2\n")

        rc, out = self._probe(
            [sys.executable, "-c", "import a; assert a.X == 1"]
        )
        self.assertEqual(rc, 2, out)
        self.assertIn("toothless=b.py", out)
        self.assertIn("bite=a.py", out)

    def test_new_file_revert_is_structural_not_bite(self):
        """Reverting an ADDED file deletes it, so the failure is ImportError —
        reported as weak: it proves the file is required, not that behaviour is
        asserted. Claiming `bite` here would overstate what was proved."""
        self._write("extra.py", "VALUE = 7\n")
        rc, out = self._probe(
            [sys.executable, "-c", "import extra; assert extra.VALUE == 7"]
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("weak=extra.py", out)
        self.assertIn("verdict=PROBE_WEAK", out)


if __name__ == "__main__":
    unittest.main()


class GuardTests(_Repo):
    def test_old_baseline_is_refused(self):
        """Measured on a real project: one spec's evidence Commit was 15,966
        files behind HEAD. Probing that would judge a state nobody remembers."""
        self._write("a.py", "A = 1\n")
        self._write("b.py", "B = 1\n")
        original = mutation_probe._MAX_DELTA_FILES
        mutation_probe._MAX_DELTA_FILES = 1
        self.addCleanup(setattr, mutation_probe, "_MAX_DELTA_FILES", original)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mutation_probe.probe(
                self.root, "feat-x", base=self.base, run=[sys.executable, "-c", "pass"]
            )
        self.assertEqual(rc, 4)
        self.assertIn("基线太旧", buf.getvalue())

    def test_symbolic_base_is_resolved_for_the_marker(self):
        """`11f8b749f~1` satisfies git but not the marker's sha field, which
        silently disabled the staleness check on a real project."""
        self._write("mod.py", "def add(a, b):\n    return a + b\n")  # uncommitted
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mutation_probe.probe(
                self.root, "feat-x", base="HEAD",  # symbolic, not a sha
                run=[sys.executable, "-c", "import mod; assert mod.add(2, 3) == 5"],
            )
        self.assertEqual(rc, 0, buf.getvalue())
        marker = [l for l in buf.getvalue().splitlines() if "vibe:probe:" in l][0]
        base_field = marker.split("base=")[1].split(";")[0]
        self.assertRegex(base_field, r"^[0-9a-f]{12}$")


class VerifyCommandShapeTests(_Repo):
    """The probe must run what the project actually claims as verify.

    Found in an end-to-end rehearsal: `verify` written as a flat argv list
    (`["python3", "-m", "pytest"]`) is FOUR separate commands, so `commands[0]`
    was the bare `["python3"]` — it read stdin, exited 0, and the probe reported
    PROBE_TOOTHLESS with full confidence. Confidently wrong is worse than silent.
    """

    def _config(self, verify):
        path = Path(self.root) / ".agents" / "workflow.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data.setdefault("commands", {})["verify"] = verify
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _probe_config(self) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mutation_probe.probe(
                self.root, "feat-x", base=self.base, timeout=120
            )
        return rc, buf.getvalue()

    def test_every_configured_command_runs_not_just_the_first(self):
        self._commit_fix()
        self._config([
            [sys.executable, "-c", "pass"],
            [sys.executable, "-c", "import mod; assert mod.add(2, 3) == 5"],
        ])
        rc, out = self._probe_config()
        self.assertEqual(rc, 0, out)
        self.assertIn("2 条 verify 命令全部通过", out)
        self.assertIn("verdict=PROBE_BITE", out)

    def test_red_baseline_in_any_command_refuses(self):
        self._commit_fix()
        self._config([[sys.executable, "-c", "pass"], [sys.executable, "-c", "raise SystemExit(3)"]])
        rc, out = self._probe_config()
        self.assertEqual(rc, 4, out)
        self.assertIn("第 2 条命令 exit 3", out)

    def test_bare_interpreter_config_is_refused(self):
        """REVERSE PROBE: without the guard this returns PROBE_TOOTHLESS."""
        self._commit_fix()
        self._config([sys.executable])
        rc, out = self._probe_config()
        self.assertEqual(rc, 4, out)
        self.assertIn("裸解释器", out)
        self.assertIn("任何结论都是假的", out)

    def test_versioned_interpreter_names_count_as_bare(self):
        """`python3.11` / `node18` 也是裸解释器。

        真实项目里 `/usr/bin/python3.11` 比 `python3` 更常见；只认无版本号的
        名字，在那些机器上会把 `["python3.11"]` 当正常命令跑掉 —— exit 0、
        什么都没验，然后报 TOOTHLESS。这个用例在 2026-12-04 用 homebrew
        python3.10 跑全量时暴露（原来的名字集合不含带版本号的）。
        """
        for name in ("python3.11", "python3.10", "python", "node18", "ruby3.2", "/usr/bin/python3.11"):
            with self.subTest(name=name):
                self.assertTrue(mutation_probe._looks_bare_interpreter([name]))
        # 真正的命令不能被误判
        for argv in (["pytest"], ["python3", "-m", "pytest"], ["node", "check.js"], ["python3-config"]):
            with self.subTest(argv=argv):
                self.assertFalse(mutation_probe._looks_bare_interpreter(argv))



class RefactorExemptionTests(_Repo):
    """行为不变的重构不该被判成「判据无牙」。

    实测（2026-12-04）：把 `calc_total` 改名成 `compute_total`（3 文件、零行为
    变化），探针给出 PROBE_TOOTHLESS 并断言「同一批改动不可能既改了行为又
    verify 全过」—— 这句话对重构是假的。它会把作者逼去写一个"钉住改名"的
    测试，或者跟工具吵一轮。

    同一套体系里 churn 已经写明「legitimate refactors delete their own
    scaffolding」，探针却没给同样的宽容 —— 这个类锁住这份宽容的边界：
    **只按 spec 自述的 `> 类型: refactor` 生效**，同一份 diff 用 feature 声明
    仍然照常判 TOOTHLESS。
    """

    VACUOUS = [sys.executable, "-c", "assert True"]

    def _probe_as(self, spec_name: str, verify: list[str]) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mutation_probe.probe(
                self.root, spec_name, base=self.base, run=verify, timeout=120
            )
        return rc, buf.getvalue()

    def _write_refactor_spec(self, name: str = "refac-y") -> str:
        path = Path(self.root) / ".agents" / "specs" / f"{name}.md"
        path.write_text(
            f"# {name}\n\n> 状态: in-progress\n> 类型: refactor\n\n"
            "## 验收标准\n\n- [ ] AC1 行为不变（现有测试全绿）\n",
            encoding="utf-8",
        )
        return name

    def test_refactor_spec_skips_mutations_and_says_why(self):
        self._commit_fix()
        rc, out = self._probe_as(self._write_refactor_spec(), self.VACUOUS)
        self.assertEqual(rc, 0, out)
        self.assertIn("verdict=PROBE_NA_REFACTOR", out)
        self.assertIn("未做变异回滚", out)
        self.assertIn("省下 1 组 verify", out)
        # 不能悄悄跳过：必须说清是「预期」而不是「有牙」
        self.assertNotIn("判据有牙", out)

    def test_same_diff_under_feature_type_is_still_toothless(self):
        """豁免只认声明，不认代码形状 —— 同一份 diff 换个类型就该恢复严格。"""
        self._commit_fix()
        self._write_refactor_spec()
        strict_rc, strict_out = self._probe_as("feat-x", self.VACUOUS)
        self.assertEqual(strict_rc, 2, strict_out)
        self.assertIn("verdict=PROBE_TOOTHLESS", strict_out)

    def test_missing_spec_falls_back_to_strict(self):
        self._commit_fix()
        rc, out = self._probe_as("no-such-spec", self.VACUOUS)
        self.assertEqual(rc, 2, out)
        self.assertIn("verdict=PROBE_TOOTHLESS", out)

    def test_na_marker_keeps_base_and_diff_for_staleness_check(self):
        self._commit_fix()
        rc, out = self._probe_as(self._write_refactor_spec(), self.VACUOUS)
        self.assertEqual(rc, 0, out)
        marker = [l for l in out.splitlines() if "vibe:probe:" in l][0]
        self.assertIn(f"base={self.base[:12]}", marker)
        self.assertRegex(marker, r"diff=[0-9a-f]{6,}")

    def test_refactor_touching_tests_gets_an_assertion_warning(self):
        self._commit_fix()
        self._write("test_mod.py", "from mod import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "test", "--no-verify")
        rc, out = self._probe_as(self._write_refactor_spec(), self.VACUOUS)
        self.assertEqual(rc, 0, out)
        self.assertIn("测试文件", out)
        self.assertIn("断言没有被放宽", out)
