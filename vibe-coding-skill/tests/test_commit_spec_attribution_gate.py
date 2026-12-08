#!/usr/bin/env python3
"""Tests: commit 期「业务代码须有 active spec」门禁认「本次提交的 spec」（2026-11-30）。

背景（真实事故形态）：
  老判据 `_no_spec_in_progress_block` 问的是「**这个项目里有没有人在干活**」
  （全项目扫 in-progress 的 spec）。于是 **review 态的 spec 改代码会被误伤** ——
  而「评审提 blocking → 改代码 → 重审」是合法流程（review → in-progress
  是状态机允许的流转）。

  实测某项目连续 2 个 spec 在 review 态修评审 blocking 时被这条门禁拦了 4 次，
  每次都得写 `--no-spec-reason` 绕过 → 门禁日志被污染，后人分不清
  「真绕过流程」和「评审返工」。

新判据（分层，两层门禁不重叠）：
  ① commit message 的 `spec: <name>` trailer 指认的 spec 若处于
     in-progress 或 review → 放行
  ② 其余（无 trailer / trailer 指向终态或不存在的 spec）→ 退回老逻辑
     → **仍然拦**（核心防护没削弱）

⚠️ 与 deploy 期门禁的分工：gate-kit 的 spec-lifecycle 检查器在 deploy/merge 期
拦「review 态的代码上线」—— 那是「未审代码上线」的真缺陷，**本组门禁不管那件事，
也不削弱它**。
"""

import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "scripts"
))

import commit  # noqa: E402
from common import SPEC_ACTIVE_STATUSES, spec_is_active  # noqa: E402


def _git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


class CommitSpecAttributionGateTests(unittest.TestCase):
    """本次提交声明的 spec 处于 active → 放行；否则退回老逻辑。"""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="spec-attr-gate-")
        os.makedirs(os.path.join(self.root, ".agents", "specs"))
        os.makedirs(os.path.join(self.root, "src"))
        with open(os.path.join(self.root, ".agents", "workflow.json"), "w") as f:
            f.write('{"risk_profiles": {"medium": {}}}')
        with open(os.path.join(self.root, "src", "main.py"), "w") as f:
            f.write("x = 1\n")
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "t@t")
        _git(self.root, "config", "user.name", "t")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "init")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def _stage_business_change(self):
        with open(os.path.join(self.root, "src", "main.py"), "a") as f:
            f.write("y = 2\n")
        _git(self.root, "add", "src/main.py")

    def _write_spec(self, name, status):
        with open(os.path.join(self.root, ".agents", "specs", name + ".md"), "w") as f:
            f.write(f"# {name}\n\n> 状态: {status}\n> 风险: medium\n")

    # ---------- 核心：review 态的 spec 不再被误伤 ----------

    def test_review_state_spec_passes_gate(self):
        """🔴 核心回归：review 态的 spec 提交业务代码 → 放行。

        这正是被误伤的场景：评审提 blocking → 改代码 → 重审。
        """
        self._stage_business_change()
        self._write_spec("demo", "review")
        self.assertFalse(
            commit._no_spec_in_progress_block(
                self.root, "fix(gate): 修评审 blocking\n\nspec: demo"
            ),
            "review 态的 spec 在评审返工时提交业务代码必须放行 —— "
            "review → in-progress 是状态机允许的流转，拦它等于逼迫 agent "
            "用 --no-spec-reason 绕过（门禁日志被污染）",
        )

    def test_in_progress_spec_with_trailer_passes(self):
        """in-progress 态 + trailer → 放行（新路径）。"""
        self._stage_business_change()
        self._write_spec("demo", "in-progress")
        self.assertFalse(
            commit._no_spec_in_progress_block(self.root, "feat: x\n\nspec: demo"),
            "in-progress 态的 spec 必须放行",
        )

    # ---------- 核心防护不能削弱 ----------

    def test_terminal_spec_with_trailer_still_blocks(self):
        """🔴 终态 spec 的业务提交 → 仍然拦（本门禁的核心防护）。"""
        self._stage_business_change()
        for status in ("done", "cancelled", "superseded"):
            with self.subTest(status=status):
                self._write_spec("demo", status)
                self.assertTrue(
                    commit._no_spec_in_progress_block(self.root, "feat: x\n\nspec: demo"),
                    f"{status} 态的 spec 的业务提交必须被拦 —— 否则就真的开口子了",
                )

    def test_trailer_pointing_to_missing_spec_blocks(self):
        """trailer 指向不存在的 spec → 拦（fail-closed）。"""
        self._stage_business_change()
        self.assertTrue(
            commit._no_spec_in_progress_block(self.root, "feat: x\n\nspec: ghost-spec"),
            "trailer 指向不存在的 spec 必须拦（fail-closed）",
        )

    def test_no_trailer_uses_legacy_logic(self):
        """无 trailer → 退回老逻辑（项目里无 in-progress → 拦）。"""
        self._stage_business_change()
        self.assertTrue(
            commit._no_spec_in_progress_block(self.root, "feat: x"),
            "无 trailer 时必须退回老逻辑，不能放宽",
        )

    def test_no_trailer_with_in_progress_spec_passes(self):
        """无 trailer 但项目里有 in-progress spec → 老逻辑放行（行为不变）。"""
        self._stage_business_change()
        self._write_spec("demo", "in-progress")
        self.assertFalse(
            commit._no_spec_in_progress_block(self.root, "feat: x"),
            "老逻辑（有 in-progress 就放行）必须保持不变",
        )

    # ---------- 状态集合定义 ----------

    def test_active_statuses_contains_review_and_in_progress(self):
        self.assertEqual(SPEC_ACTIVE_STATUSES, frozenset({"in-progress", "review"}))
        self.assertTrue(spec_is_active("> 状态: in-progress"))
        self.assertTrue(spec_is_active("> 状态: review"))
        for terminal in ("done", "cancelled", "superseded", "draft", "spec-ready"):
            with self.subTest(status=terminal):
                self.assertFalse(
                    spec_is_active(f"> 状态: {terminal}"),
                    f"{terminal} 不是 active —— 终态的 spec 提交业务代码要拦",
                )

    def test_comment_quoted_status_not_counted(self):
        """注释里引用的状态不能算数（R-D-119 同款：幽灵 in-progress）。"""
        content = "<!-- > 状态: in-progress -->\n> 状态: done\n"
        self.assertFalse(spec_is_active(content))

    # ---------- active spec 列表 ----------

    def test_get_active_specs_includes_review(self):
        self._write_spec("demo", "review")
        self.assertIn("demo", commit._get_active_specs(self.root))
        self.assertNotIn(
            "demo", commit._get_in_progress_specs(self.root),
            "review 态不该出现在 in-progress 列表里（老函数语义不变）",
        )

    def test_get_active_specs_excludes_terminal(self):
        self._write_spec("demo", "done")
        self.assertNotIn("demo", commit._get_active_specs(self.root))


if __name__ == "__main__":
    unittest.main()


class Step2MarkerFallbackTests(unittest.TestCase):
    """2026-11-30 实测发现的缺口：`vibe commit` 两步制的 step 2 通常**不带 `-m`**。

    message 在 step 1 写进了 marker。若门禁不兜底读 marker，`_no_spec_in_progress_block`
    拿到的 message 是空串 → 看不到 `spec:` trailer → 退化成「全项目扫 in-progress」
    → **review 态的合法返工又被误拦**（正是当天修复要解决的问题）。

    真实症状：spec=review + step1 带 trailer + step2 不带 -m 时被
    `vibe:commit_no_spec_gate: blocked` 拒绝，agent 只能写 --no-spec-reason 绕过。
    """

    def setUp(self):
        import tempfile
        self.root = tempfile.mkdtemp(prefix="step2-marker-")
        import os
        os.makedirs(os.path.join(self.root, ".agents", "specs"))
        os.makedirs(os.path.join(self.root, "src"))
        with open(os.path.join(self.root, ".agents", "workflow.json"), "w") as f:
            f.write('{"risk_profiles": {"medium": {}}}')
        with open(os.path.join(self.root, "src", "main.py"), "w") as f:
            f.write("x = 1\n")
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "t@t")
        _git(self.root, "config", "user.name", "t")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "init")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def test_no_message_no_marker_returns_empty(self):
        """两个来源都没有 → 空串（走老逻辑，不放宽）。"""
        self.assertEqual(
            commit._resolve_gate_message(self.root, []), "",
            "无 -m 且无 marker 时必须返回空串 → 门禁走老逻辑",
        )

    def test_step2_message_comes_from_marker(self):
        """🔴 核心：step 2 不带 -m 时，message 必须从 marker 读到。

        这是当天实测的缺口：不兜底 → 空串 → 看不到 trailer → review 态返工被误拦。
        """
        commit._write_review_marker(
            self.root, commit_message="fix: x\n\nspec: demo", scope="full"
        )
        self.assertEqual(
            commit._resolve_gate_message(self.root, []),
            "fix: x\n\nspec: demo",
            "marker 里的 message 必须被读出（step 2 的兜底路径）",
        )

    def test_argv_message_takes_priority(self):
        """argv 有 -m 时优先用它（不读 marker）—— 保持单步流程行为不变。"""
        commit._write_review_marker(
            self.root, commit_message="old: gone\n\nspec: demo", scope="full"
        )
        got = commit._resolve_gate_message(self.root, ["-m", "new: here\n\nspec: demo"])
        self.assertEqual(got, "new: here\n\nspec: demo", "-m 必须优先于 marker")

    def test_review_spec_passes_with_marker_message(self):
        """端到端：review 态 spec + 仅 marker 里的 trailer → 放行。"""
        import os
        with open(os.path.join(self.root, ".agents", "specs", "demo.md"), "w") as f:
            f.write("# demo\n\n> 状态: review\n> 风险: medium\n")
        with open(os.path.join(self.root, "src", "main.py"), "a") as f:
            f.write("y = 2\n")
        _git(self.root, "add", "src/main.py")
        commit._write_review_marker(
            self.root, commit_message="fix: x\n\nspec: demo", scope="full"
        )
        msg = commit._resolve_gate_message(self.root, [])
        self.assertFalse(
            commit._no_spec_in_progress_block(self.root, msg),
            "review 态 + marker 里的 trailer → 必须放行（step 2 的真实场景）",
        )


class TerminalSpecReopenHintTests(unittest.TestCase):
    """终态 spec 被拦时，文案必须给出**能跑通**的重开命令（2026-12-08）。

    事故形态：门禁原文案说「属于该 spec 的返工 → 先 vibe advance <name>
    in-progress 再提交」，但 done/cancelled/superseded 在 ALLOWED_TRANSITIONS
    里没有出口，这条命令必然失败（`❌ 不允许的状态流转` + `当前可流转到: 无`）。
    agent 照做被拒，只能退回 `--no-spec-reason` —— 实测某项目 85 条绕过里
    29 条正是这个场景（理由写着「spec 已 done，业务提交单独走」）。

    这条测试锁两件事：
      ① 文案里那句错命令不能再出现；
      ② 必须给出 `--role override_approver`（唯一能真正重开的形态）。
    """

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="terminal-reopen-hint-")
        os.makedirs(os.path.join(self.root, ".agents", "specs"))
        os.makedirs(os.path.join(self.root, "src"))
        with open(os.path.join(self.root, ".agents", "workflow.json"), "w") as f:
            f.write('{"risk_profiles": {"medium": {}}}')
        with open(os.path.join(self.root, ".agents", "specs", "demo.md"), "w") as f:
            f.write("# demo\n\n> 状态: done\n")
        with open(os.path.join(self.root, "src", "a.py"), "w") as f:
            f.write("x = 1\n")
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "t@t")
        _git(self.root, "config", "user.name", "t")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "init")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def _run_commit(self):
        vibe = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "vibe.py"
        )
        with open(os.path.join(self.root, "src", "a.py"), "a") as f:
            f.write("y = 2\n")
        _git(self.root, "add", "src/a.py")
        return subprocess.run(
            [sys.executable, vibe, "commit", ".", "-m", "fix: x\n\nspec: demo"],
            cwd=self.root, capture_output=True, text=True, timeout=120,
        )

    def test_hint_gives_a_command_that_actually_works(self):
        proc = self._run_commit()
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 11, f"应停在 no-spec 门禁，实际 {proc.returncode}")
        self.assertIn(
            "--role override_approver", out,
            "终态 spec 的重开必须给出 --force + override_approver（唯一生效形态）",
        )
        self.assertNotIn(
            "先 vibe advance <name> in-progress 再提交", out,
            "那条命令对终态必然失败，不能再让 agent 照做",
        )
