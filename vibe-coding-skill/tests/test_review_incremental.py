"""Incremental review round (2026-12-04).

Before: every round re-read the full spec + full diff + the same four-dimension
checklist, and did not carry the previous round's findings. So a 5-line tweak
cost a full review, which is why "each small fix needs a long re-review".

Now `--since-last` reuses the `> Commit:` already stamped in the material:
the round carries the prior blocking findings and the changes since that
commit, and states exactly what is not inlined. Never silently degrades — if no
usable prior record exists it says so and generates a full round.
"""

import io
import os
import re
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


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


class IncrementalReviewTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(self.root, "generic", force=True)
        (Path(self.root) / ".agents" / "specs" / "feat-x.md").write_text(
            "# feat-x\n\n> 状态: in-progress\n\n## 目标\n\n- 让 X 正常\n",
            encoding="utf-8",
        )
        (Path(self.root) / "a.py").write_text("x = 1\n", encoding="utf-8")
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "t@e.com")
        _git(self.root, "config", "user.name", "t")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "init", "--no-verify")
        self.base = _git(self.root, "rev-parse", "HEAD").stdout.strip()

    def tearDown(self):
        self._tmp.cleanup()

    def _decided_review(self, blocking: str) -> str:
        with redirect_stdout(io.StringIO()):
            path = generate_review.generate_review(self.root, "feat-x")
        text = Path(path).read_text(encoding="utf-8")
        text = text.replace("> Decision-Record: pending", "> Decision-Record: abc123def456")
        Path(path).write_text(text + f"\n- BLK-1 {blocking}\n", encoding="utf-8")
        return path

    def _material(self, since_last: bool) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            path = generate_review.generate_review(
                self.root, "feat-x", since_last=since_last
            )
        return Path(path).read_text(encoding="utf-8")

    def test_delta_round_carries_prior_findings_and_narrows_the_mandate(self):
        self._decided_review("边界情况没处理：x 为 0 时会崩")
        (Path(self.root) / "a.py").write_text("x = 1\ny = 3\n", encoding="utf-8")

        text = self._material(since_last=True)
        self.assertIn("## 上一轮结论", text)
        self.assertIn("BLK-1 边界情况没处理", text)
        self.assertIn("本轮是**复审**", text)
        self.assertIn("逐条核验", text)
        self.assertIn("y = 3", text)          # the diff under review
        # must NOT claim to hide unchanged code: the diff is the same one
        self.assertNotIn("未改动部分不再内联", text)

    def test_full_round_is_unchanged_behaviour(self):
        """首轮（没有上一轮 decided）仍是全量 —— 这部分行为不变。

        2026-12-04 改了默认值：有上一轮就自动增量。所以「不传 flag 就全量」
        只在首轮成立；复审的全量要用 `--full`（见 AutoDeltaTests）。
        """
        self._decided_review("某问题")
        text = self._material(since_last=False)
        self.assertIn("## 上一轮结论", text)  # 默认已是增量
        full = generate_review.generate_review(self.root, "feat-x", full=True)
        self.assertNotIn("## 上一轮结论", Path(full).read_text(encoding="utf-8"))
        self.assertIn("## 变更内容 (git diff", Path(full).read_text(encoding="utf-8"))

    def test_no_prior_record_degrades_loudly(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            generate_review.generate_review(self.root, "feat-x", since_last=True)
        self.assertIn("没找到可用的上一轮记录", buf.getvalue())

    def test_delta_round_does_not_recompute_the_diff(self):
        """Regression: the first draft recomputed `git diff <Commit>`, which
        duplicated the material's own diff and produced a LARGER file."""
        self._decided_review("某问题")
        (Path(self.root) / "a.py").write_text("x = 2\n", encoding="utf-8")
        full = self._material(since_last=False)
        delta = self._material(since_last=True)
        self.assertLess(len(delta) - len(full), 1200)  # only the prior section + instruction
        self.assertEqual(delta.count("```diff"), full.count("```diff"))


if __name__ == "__main__":
    unittest.main()


class PlanReferenceTests(unittest.TestCase):
    """The code round must not re-open decisions the plan round settled."""

    def test_points_at_the_latest_plan_review(self):
        with tempfile.TemporaryDirectory() as root:
            with redirect_stdout(io.StringIO()):
                init_project.init_project(root, "generic", force=True)
            (Path(root) / ".agents" / "specs" / "feat-x.md").write_text(
                "# feat-x\n\n> 状态: in-progress\n", encoding="utf-8"
            )
            reviews = Path(root) / ".agents" / "reviews"
            (reviews / "review-feat-x-plan-v1.md").write_text("v1", encoding="utf-8")
            (reviews / "review-feat-x-plan-v2.md").write_text("v2", encoding="utf-8")
            line = generate_review._plan_reference(root, "feat-x")
            self.assertIn("review-feat-x-plan-v2.md", line)
            self.assertIn("以 plan 为准", line)

    def test_empty_when_no_plan_review(self):
        with tempfile.TemporaryDirectory() as root:
            with redirect_stdout(io.StringIO()):
                init_project.init_project(root, "generic", force=True)
            self.assertEqual(generate_review._plan_reference(root, "feat-x"), "")


class ClaimMappingTests(unittest.TestCase):
    """'申报已修' 必须是可映射的声明，否则 blocking (2026-12-04).

    Root cause of 8 of 13 rounds in one incident (42 min): the author wrote
    "已删除/已刷新" in the commit message and the artifact never changed. The
    review believed the narrative; the next round found a zero delta.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(self.root, "generic", force=True)
        (Path(self.root) / "a.py").write_text("x = 1\n", encoding="utf-8")
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "t@e.com")
        _git(self.root, "config", "user.name", "t")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "init", "--no-verify")
        self.base = _git(self.root, "rev-parse", "HEAD").stdout.strip()

    def tearDown(self):
        self._tmp.cleanup()

    def _commit(self, message: str) -> str:
        (Path(self.root) / "a.py").write_text(
            message + "\n", encoding="utf-8"
        )
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", message, "--no-verify")
        return _git(self.root, "rev-parse", "--short", "HEAD").stdout.strip()

    def test_extracts_claims_with_sha(self):
        sha = self._commit("fix: 已修复边界问题")
        claims, note = generate_review._claims_since(self.root, self.base)
        self.assertEqual(note, "")
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]["sha"], sha)
        self.assertIn("已修复", claims[0]["text"])

    def test_ignores_non_claims(self):
        self._commit("chore: 顺手改了注释")
        claims, _ = generate_review._claims_since(self.root, self.base)
        self.assertEqual(claims, [])

    def test_empty_base_is_explained(self):
        claims, note = generate_review._claims_since(self.root, "")
        self.assertEqual(claims, [])
        self.assertIn("没记录基线提交", note)

    def _decided(self):
        """A decided round is what makes the NEXT round a re-review."""
        (Path(self.root) / ".agents" / "specs" / "feat-x.md").write_text(
            "# feat-x\n\n> 状态: in-progress\n", encoding="utf-8"
        )
        with redirect_stdout(io.StringIO()):
            path = generate_review.generate_review(self.root, "feat-x")
        text = Path(path).read_text(encoding="utf-8").replace(
            "> Decision-Record: pending", "> Decision-Record: " + "a" * 16
        )
        Path(path).write_text(text, encoding="utf-8")

    def _re_review(self) -> str:
        with redirect_stdout(io.StringIO()):
            path = generate_review.generate_review(
                self.root, "feat-x", since_last=True
            )
        return Path(path).read_text(encoding="utf-8")

    def test_material_lists_claims_with_mapping_rule(self):
        self._decided()
        self._commit("fix: 已删除旧守卫")
        text = self._re_review()
        self.assertIn("映射不到的声明 = 未落盘 = blocking", text)
        self.assertIn("待映射 hunk", text)

    def test_material_says_when_no_claims_found(self):
        self._decided()
        self._commit("chore: 顺手改了注释")
        text = self._re_review()
        self.assertIn("未从提交信息里识别到", text)


class CliReachabilityTests(unittest.TestCase):
    """The feature must be reachable from `vibe review`, not just the function.

    2026-12-04: `--since-last` was added to generate_review.main() only, so the
    CLI died with "unrecognized arguments: --since-last" — the incremental
    review shipped, was tested, and was unusable. Every test called the function
    directly, which is the same "verified the function, not the entry point"
    mistake as the earlier `--all` flags.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(self.root, "generic", force=True)
        (Path(self.root) / ".agents" / "specs" / "feat-x.md").write_text(
            "# feat-x\n\n> 状态: in-progress\n\n## 目标\n\n- X\n", encoding="utf-8"
        )
        (Path(self.root) / "a.py").write_text("x = 1\n", encoding="utf-8")
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "t@e.com")
        _git(self.root, "config", "user.name", "t")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "init", "--no-verify")

    def tearDown(self):
        self._tmp.cleanup()

    def _cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "vibe.py"), "review", self.root, "feat-x", *args],
            capture_output=True, text=True,
        )

    def test_since_last_is_accepted_by_the_cli(self):
        first = self._cli()
        self.assertEqual(first.returncode, 0, first.stderr[-400:])
        path = [l for l in first.stdout.splitlines() if "review-" in l][0].split(": ")[-1]
        text = Path(path).read_text(encoding="utf-8").replace(
            "> Decision-Record: pending", "> Decision-Record: " + "a" * 16
        )
        Path(path).write_text(text, encoding="utf-8")

        (Path(self.root) / "a.py").write_text("x = 2\n", encoding="utf-8")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "fix: 已删除旧守卫", "--no-verify")

        second = self._cli("--since-last")
        self.assertEqual(second.returncode, 0, second.stderr[-400:])
        self.assertNotIn("unrecognized arguments", second.stderr)
        material = Path([l for l in second.stdout.splitlines() if "review-" in l][-1].split(": ")[-1])
        body = material.read_text(encoding="utf-8")
        self.assertIn("## 上一轮结论", body)
        self.assertIn("已删除旧守卫", body)

    def test_missing_baseline_is_announced_not_silent(self):
        """Committed work + no evidence: say WHY the probe section is absent."""
        (Path(self.root) / "b.py").write_text("y = 1\n", encoding="utf-8")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "feat: add b", "--no-verify")
        proc = self._cli()
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        self.assertIn("未包含「变异探针」节", proc.stdout)
        self.assertIn("找不到基线", proc.stdout)

    def test_baseline_with_nothing_after_it_says_so(self):
        """REVERSE PROBE: "no baseline" and "nothing since baseline" are
        different facts; conflating them produced a misleading message."""
        first = self._cli()
        path = [l for l in first.stdout.splitlines() if "review-" in l][0].split(": ")[-1]
        text = Path(path).read_text(encoding="utf-8").replace(
            "> Decision-Record: pending", "> Decision-Record: " + "a" * 16
        )
        Path(path).write_text(text, encoding="utf-8")
        proc = self._cli("--since-last")
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        self.assertIn("没有新的运行时改动", proc.stdout)
        self.assertNotIn("找不到基线", proc.stdout)


class BlockingExtractionTests(unittest.TestCase):
    """上一轮 blocking 必须能被机械提取 —— 否则复审等于没有清单。

    2026-12-04 实测：gate-kit 8 份 decided 材料里 `BLK-` 编号出现 **0 次**，
    真实写法是 `结论依据: … r1 两条 blocking：B1（工具未登记 registry …）、
    B2（AC3 两条 claim 零证据 …）`。旧实现只认 `BLK-N`，于是每轮都打印
    「（上一轮没有记录 blocking 条目）」——把「有 3 条」说成「没有」。
    """

    def _parse(self, body: str):
        return generate_review._extract_blocking(body)

    def test_reads_chinese_paren_B_items(self) -> None:
        text = (
            "> Decision-Record: abc123\n"
            "- 结论依据: 第 3 轮终审 APPROVED。r1 两条 blocking："
            "B1（工具未登记 registry → gk check 从绿变红）、"
            "B2（AC3 两条 claim 零证据）。\n"
            "- 必须修复的问题 (引用具体文件和行号):\n\n"
            "  B1（工具未登记 registry → gk check 从绿变红）\n"
            "  B2（AC3 两条 claim 零证据，测试无 AC3 用例）\n\n"
            "- 已核对的验证证据: x\n"
            "- Blocking: 2\n"
        )
        items, note = self._parse(text)
        self.assertEqual(len(items), 2, items)
        self.assertTrue(any("registry" in i for i in items))
        self.assertIn("2 条", note)

    def test_historical_narrative_is_not_treated_as_todo(self) -> None:
        """终审材料的结论依据会回顾历史 blocking（已闭环），那不是待办。"""
        text = (
            "> Decision-Record: abc123\n"
            "- 结论依据: 第 3 轮终审 APPROVED（3 轮收敛）。r1 两条 blocking："
            "B1（工具未登记 registry）、B2（AC3 零证据）。r3 确认三条均真修。\n"
            "- 必须修复的问题 (引用具体文件和行号):\n\n"
            "  无 blocking。r1 的 N1~N8 均按收敛原则记 follow-up。\n\n"
            "- 已核对的验证证据: x\n"
            "- Blocking: 0\n"
        )
        items, note = self._parse(text)
        self.assertEqual(items, [], items)

    def test_declared_count_without_parseable_items_is_said_out_loud(self) -> None:
        """自报 3 条却提取不到 —— 必须明说，不能静默当 0。"""
        text = (
            "> Decision-Record: abc123\n"
            "- 必须修复的问题:\n\n  见附件（没有编号）\n\n"
            "- 已核对的验证证据: x\n- Blocking: 3\n"
        )
        items, note = self._parse(text)
        self.assertEqual(items, [])
        self.assertIn("3", note)
        self.assertIn("直接读上一轮材料", note)

    def test_blk_style_still_works(self) -> None:
        text = (
            "> Decision-Record: abc123\n"
            "- 必须修复的问题:\n\n  - BLK-1 边界情况没处理\n  - BLK-2 没有回归测试\n\n"
            "- Blocking: 2\n"
        )
        items, _ = self._parse(text)
        self.assertEqual(len(items), 2)

    def test_pending_material_is_not_a_decided_round(self) -> None:
        """待决材料的模板自带 `> Decision-Record: pending`，不能当成上一轮。

        实测后果：基线被指到一个刚生成、没人评审的材料上，增量复审于是
        「对比的是自己」——既看不到上一轮的改动，还把那份 pending 的 Commit
        当成基线。
        """
        with tempfile.TemporaryDirectory() as root:
            reviews = Path(root) / ".agents" / "reviews"
            reviews.mkdir(parents=True)
            decided = reviews / "review-20261204-010000-000001.md"
            decided.write_text(
                "> 规格: feat-x\n> Commit: " + "a" * 8 + "\n"
                "> Decision-Record: abc123\n- 必须修复的问题:\n\n  无 blocking。\n",
                encoding="utf-8",
            )
            pending = reviews / "review-20261204-020000-000002.md"
            pending.write_text(
                "> 规格: feat-x\n> Commit: " + "b" * 8 + "\n"
                "> Decision-Record: pending\n",
                encoding="utf-8",
            )
            picked = generate_review._last_decision(root, "feat-x")
            self.assertEqual(Path(picked["path"]).name, decided.name)
            self.assertEqual(picked["commit"], "a" * 8)

    def test_latest_material_wins_by_timestamp(self) -> None:
        """无时间戳的 `review-feat-x-code-r1.md` 不能挤掉带时间戳的较新一份。"""
        with tempfile.TemporaryDirectory() as root:
            reviews = Path(root) / ".agents" / "reviews"
            reviews.mkdir(parents=True)
            older = reviews / "review-20261204-010000-000001.md"
            newer = reviews / "review-20261204-020000-000002.md"
            body = (
                "> 规格: feat-x\n> Commit: {c}\n> Decision-Record: abc\n"
                "- 必须修复的问题:\n\n  无 blocking。\n- Blocking: 0\n"
            )
            older.write_text(body.format(c="a" * 8), encoding="utf-8")
            newer.write_text(body.format(c="b" * 8), encoding="utf-8")
            (reviews / "review-feat-x-code-r1.md").write_text(
                body.format(c="c" * 8), encoding="utf-8"
            )
            picked = generate_review._last_decision(root, "feat-x")
            self.assertEqual(Path(picked["path"]).name, newer.name)


class AutoDeltaTests(IncrementalReviewTests):
    """复审默认增量，不再依赖 agent 记得加 --since-last。

    2026-12-04：`--since-last` 是 opt-in，所以复审有没有上一轮清单，全看
    agent 记不记得传 flag —— 这正是「把机制的事交给语言约束」。改成默认：
    有上一轮 decided 就增量，没有就静默全量；`--full` 强制全量。
    """

    def test_second_round_is_delta_by_default(self) -> None:
        self._decided_review("边界没处理")
        text = self._material(since_last=False)  # 不传任何 flag
        self.assertIn("## 上一轮结论", text)
        self.assertIn("BLK-1 边界没处理", text)
        self.assertIn("本轮为增量复审", text)

    def test_first_round_is_full_and_quiet(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            path = generate_review.generate_review(self.root, "feat-x")
        text = Path(path).read_text(encoding="utf-8")
        self.assertNotIn("## 上一轮结论", text)
        self.assertNotIn("本轮为增量复审", text)
        # 没有上一轮不是异常，不该吵
        self.assertNotIn("没找到可用的上一轮记录", buf.getvalue())

    def test_full_flag_forces_a_full_round(self) -> None:
        self._decided_review("某问题")
        buf = io.StringIO()
        with redirect_stdout(buf):
            path = generate_review.generate_review(self.root, "feat-x", full=True)
        text = Path(path).read_text(encoding="utf-8")
        self.assertNotIn("## 上一轮结论", text)
        self.assertIn("全量评审", text)

    def test_explicit_since_last_still_warns_when_unavailable(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            generate_review.generate_review(self.root, "feat-x", since_last=True)
        self.assertIn("没找到可用的上一轮记录", buf.getvalue())


class SpecScopeFilterTests(unittest.TestCase):
    """增量复审的 diff = 基线（上一轮 Commit）× 边界（spec 涉及范围）。

    2026-12-04 实测：r3 材料 13 KB 的 diff 里混着两个 `docs/proposal-*.md`
    ——另一个 spec 的在途工作。reviewer 每次都在读别人的东西。
    两个维度缺一不可：只换基线 → 混入别的 spec；只加边界 → 看不到已提交改动。
    """

    SCOPE_SPEC = """# feat-x

> 状态: in-progress

## 目标

- 让 X 正常

## 涉及范围

- **新增文件**: `code.py`、`tests/test_code.py`
- **修改文件**: `config.json`
- **不动文件**: `vendor/**`、`docs/**`
"""

    def _repo(self, scope: bool = True) -> str:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(root, "generic", force=True)
        spec = self.SCOPE_SPEC if scope else "# feat-x\n\n> 状态: in-progress\n\n## 目标\n\n- X\n"
        (Path(root) / ".agents" / "specs" / "feat-x.md").write_text(spec, encoding="utf-8")
        (Path(root) / "code.py").write_text("x = 1\n", encoding="utf-8")
        _git(root, "init", "-q")
        _git(root, "config", "user.email", "t@e.com")
        _git(root, "config", "user.name", "t")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "base", "--no-verify")
        return root

    def _decide(self, root: str, blocking: str = "B1（边界没处理）") -> str:
        with redirect_stdout(io.StringIO()):
            path = generate_review.generate_review(root, "feat-x", full=True)
        text = Path(path).read_text(encoding="utf-8")
        text = text.replace("> Decision-Record: pending", "> Decision-Record: abc123")
        Path(path).write_text(
            text + f"\n- 必须修复的问题 (引用具体文件和行号):\n\n  {blocking}\n", encoding="utf-8"
        )
        return path

    def _material(self, root: str, **kw) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            path = generate_review.generate_review(root, "feat-x", **kw)
        return Path(path).read_text(encoding="utf-8")

    def test_scope_paths_parsed_and_excludes_untouchable_sections(self) -> None:
        root = self._repo()
        paths = generate_review._spec_scope_paths(root, "feat-x")
        self.assertIn("code.py", paths)
        self.assertIn("tests/test_code.py", paths)
        self.assertIn("config.json", paths)
        # 「不动文件」是禁区，不能变成边界
        self.assertNotIn("vendor/**", paths)
        self.assertNotIn("docs/**", paths)

    def test_out_of_scope_changes_are_excluded_and_named(self) -> None:
        root = self._repo()
        self._decide(root)
        (Path(root) / "code.py").write_text("x = 2\n", encoding="utf-8")
        (Path(root) / "other.py").write_text("belongs_to_other_spec = 1\n", encoding="utf-8")
        (Path(root) / "docs").mkdir(exist_ok=True)
        (Path(root) / "docs" / "p.md").write_text("other spec doc\n", encoding="utf-8")

        text = self._material(root)
        self.assertIn("x = 2", text)                     # 本 spec 的改动在内
        self.assertNotIn("belongs_to_other_spec", text)  # 别人的代码内容不内联
        self.assertIn("本次 diff 已按 spec 边界过滤", text)
        self.assertIn("other.py", text)                  # 但必须点名排除项
        self.assertIn("docs/p.md", text)

    def test_without_declared_scope_falls_back_to_unfiltered(self) -> None:
        """spec 没写涉及范围 → 不过滤。只用「自带产物」过滤会把真代码排除掉。"""
        root = self._repo(scope=False)
        self._decide(root)
        (Path(root) / "code.py").write_text("x = 9\n", encoding="utf-8")
        text = self._material(root)
        self.assertIn("x = 9", text)
        self.assertNotIn("本次 diff 已按 spec 边界过滤", text)

    def test_baseline_is_the_previous_review_commit(self) -> None:
        """已提交的改动必须出现在复审材料里（HEAD..worktree 看不见它们）。"""
        root = self._repo()
        self._decide(root)
        (Path(root) / "code.py").write_text("x = 7\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "fix: 修 B1", "--no-verify")

        text = self._material(root)
        self.assertIn("x = 7", text)
        self.assertIn("基线为上一轮评审提交", text)
