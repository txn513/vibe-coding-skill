#!/usr/bin/env python3
"""vibe commit --preflight：把「提交那一刻才告诉你的要求」提前一次报全。

2026-12-04 起因：第 4 组耗时复盘（gate-kit `.agents/.local/phase4-timing-analysis.md`）
里，代码十几分钟写完，提交被拦 6 次，占整体 35%。6 次里没有一次需要新信息。

测试重点不是输出文案，而是**一致性**：预检说「能过」时真门禁必须能过，
预检报的阻塞项在真门禁处必须真的会拦。两边判据分叉的话，预检比没有更糟。
"""
from __future__ import annotations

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

import commit  # noqa: E402
import set_status  # noqa: E402
import commit_preflight  # noqa: E402
import init_project  # noqa: E402


def _git(root: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)


class _PreflightHelpers:
    """只提供夹具，不含测试 —— 继承它不会重复跑父类用例。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(self.root, "generic", force=True)
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "base", "--no-verify")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, **kw) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = commit_preflight.run_preflight(self.root, **kw)
        return rc, buf.getvalue()

    def _write(self, rel: str, content: str = "x = 1\n") -> None:
        path = Path(self.root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


class CommitPreflightTests(_PreflightHelpers, unittest.TestCase):
    # ── 只读性 ────────────────────────────────────────
    def test_preflight_does_not_stage_or_mark(self) -> None:
        self._write("src/main.py")
        before = _git(self.root, "status", "--porcelain").stdout
        self._run()
        after = _git(self.root, "status", "--porcelain").stdout
        self.assertEqual(before, after, "预检改变了工作区状态")
        self.assertFalse(
            (Path(self.root) / ".agents" / ".vibe-review-pending").exists(),
            "预检写了 step-1 marker",
        )

    # ── 与真门禁一致 ──────────────────────────────────
    def test_spec_blocker_matches_the_real_gate(self) -> None:
        """预检报「业务代码无 spec」时，真门禁必须同样拦。"""
        self._write("src/main.py")
        (Path(self.root) / ".agents" / "specs" / "feat-old.md").write_text(
            "# feat-old\n\n> 状态: done\n", encoding="utf-8"
        )
        rc, out = self._run()
        self.assertEqual(rc, 1)
        self.assertIn("没有进行中的 spec", out)
        # 真门禁：同一文件集合、同一 message
        self.assertTrue(
            commit._no_spec_in_progress_block(
                self.root, "", files=["src/main.py"]
            ),
            "预检说会拦，真门禁却不拦 —— 判据分叉",
        )

    def test_non_business_path_does_not_block(self) -> None:
        """根目录 tools.py 不在业务代码前缀内，真门禁不拦，预检也不能拦。"""
        self._write("tools.py")
        rc, out = self._run()
        self.assertEqual(rc, 0, out)
        self.assertNotIn("没有进行中的 spec", out)

    def test_preflight_clear_means_the_gate_would_pass(self) -> None:
        """预检 clear → 真门禁的 spec 判据必须也放行。"""
        self._write("docs/notes.md", "# 笔记\n")
        rc, out = self._run()
        self.assertEqual(rc, 0, out)
        self.assertFalse(
            commit._no_spec_in_progress_block(self.root, "", files=["docs/notes.md"])
        )

    # ── review-summary 骨架 ───────────────────────────
    def test_review_summary_skeleton_lists_files_with_ranges(self) -> None:
        self._write("src/a.py", "x = 1\ny = 2\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "add a", "--no-verify")
        # 改第 2 行，并新增一个文件
        self._write("src/a.py", "x = 1\ny = 3\n")
        self._write("src/b.py", "z = 1\n")

        _rc, out = self._run()
        self.assertIn("review-summary 必须覆盖", out)
        self.assertIn("src/a.py: L2", out)          # 具体改动行
        self.assertIn("src/b.py: L1", out)          # 新增文件全文

    def test_governance_files_are_not_in_the_skeleton(self) -> None:
        self._write("docs/spec.md", "# doc\n")
        self._write("src/a.py", "x = 1\n")
        _rc, out = self._run()
        self.assertIn("src/a.py", out)
        self.assertNotIn("docs/spec.md: L", out)

    # ── 其他阻塞项 ────────────────────────────────────
    def test_bare_no_verify_on_runtime_code_is_a_blocker(self) -> None:
        self._write("src/a.py")
        rc, out = self._run(no_verify=True)
        self.assertEqual(rc, 1)
        self.assertIn("exit 13", out)

    def test_trivial_kind_on_runtime_code_is_a_blocker(self) -> None:
        self._write("src/a.py")
        rc, out = self._run(trivial_kind="docs")
        self.assertEqual(rc, 1)
        self.assertIn("exit 12", out)

    def test_clean_tree_is_a_usage_error(self) -> None:
        rc, _out = self._run()
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()


class PreflightNewChecksTests(_PreflightHelpers, unittest.TestCase):
    """复盘里被漏掉的三条：index.lock、空 message、范围蔓延。"""

    def test_stale_index_lock_is_a_blocker(self) -> None:
        """复盘 §1 第 6 条：git index.lock 残留导致提交直接失败。"""
        self._write("docs/notes.md", "# n\n")
        (Path(self.root) / ".git" / "index.lock").write_text("", encoding="utf-8")
        rc, out = self._run()
        self.assertEqual(rc, 1)
        self.assertIn("index.lock", out)
        self.assertIn("pgrep", out, "必须提醒先查进程再删，不能直接删")

    def test_out_of_scope_files_are_reported(self) -> None:
        """复盘 §1 第 2 条：副本同步让提交从 12 个文件涨到 21 个。"""
        (Path(self.root) / ".agents" / "specs" / "feat-y.md").write_text(
            "# feat-y\n\n> 状态: in-progress\n\n## 涉及范围\n\n"
            "- **修改文件**: `src/a.py`\n",
            encoding="utf-8",
        )
        self._write("src/a.py")
        self._write("unrelated.txt", "x\n")
        _rc, out = self._run()
        self.assertIn("不在 spec `feat-y` 的涉及范围内", out)
        self.assertIn("unrelated.txt", out)


class EmptyMessageGuardTests(unittest.TestCase):
    """空提交信息不能变成 `spec: <name>` 的垃圾 commit。

    2026-12-04 实测（复盘 §5「一次错误提交」）：`-F` 指向不存在的文件时 step 1
    静默通过，message 为空 → 自动补 `spec: <name>` → **整条提交信息的 subject
    就是 `spec: feat-x`**。git log 里无法回溯这次提交干了什么。
    """

    def _repo(self) -> str:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(root, "generic", force=True)
        wf = Path(root) / ".agents" / "workflow.json"
        data = json.loads(wf.read_text(encoding="utf-8"))
        data.setdefault("commands", {})["verify_scope"] = [["true"]]
        wf.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        (Path(root) / ".agents" / "specs" / "feat-x.md").write_text(
            "# feat-x\n\n> 状态: in-progress\n", encoding="utf-8"
        )
        (Path(root) / "src").mkdir(exist_ok=True)
        (Path(root) / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "base", "--no-verify")
        (Path(root) / "src" / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
        return root

    def test_missing_F_file_is_rejected_before_step1(self) -> None:
        root = self._repo()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = commit.run([root, "-F", "/tmp/definitely-not-here-9x.txt"])
        self.assertEqual(rc, 2)
        self.assertIn("不存在或不可读", buf.getvalue())

    def test_empty_message_does_not_produce_spec_only_subject(self) -> None:
        root = self._repo()
        with redirect_stdout(io.StringIO()):
            commit.run([root])  # step 1，不带 message
            rc = commit.run([
                root, "--reviewed", "--review-summary", "src/a.py: L2 加一行",
            ])
        self.assertEqual(rc, 15, "空主题必须被拦，不能提交 `spec: feat-x`")
        subject = _git(root, "log", "-1", "--pretty=%s").stdout.strip()
        self.assertEqual("base", subject, "不应产生新提交")

    def test_real_subject_still_commits(self) -> None:
        root = self._repo()
        with redirect_stdout(io.StringIO()):
            commit.run([root])
            rc = commit.run([
                root, "--reviewed", "--review-summary", "src/a.py: L2 加一行",
                "-m", "feat(src): 加一行",
            ])
        self.assertEqual(0, rc)
        subject = _git(root, "log", "-1", "--pretty=%s").stdout.strip()
        self.assertEqual("feat(src): 加一行", subject)


class EvidenceErrorQualityTests(unittest.TestCase):
    """record_evidence 的校验失败必须给「下一步」，不能抛裸 traceback。

    2026-12-04：复盘把「release 命令未配置」记成治理缺口而不是一条命令能解决的
    事 —— 因为报错只说「项目未配置 release 命令」，既不给配置写法，也不说
    「其实不配置也能手写录」。实测两条路都能产出同一份 release.md。
    """

    def test_unconfigured_command_error_states_both_paths(self) -> None:
        import record_evidence

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                init_project.init_project(tmp, "generic", force=True)
            (Path(tmp) / ".agents" / "specs" / "feat-x.md").write_text(
                "# feat-x\n\n> 状态: review\n", encoding="utf-8"
            )
            with self.assertRaises(ValueError) as ctx:
                record_evidence.record_evidence(
                    tmp, "feat-x", "release", "passed", "说明",
                    configured=True,
                )
            msg = str(ctx.exception)
            self.assertIn("commands.release", msg, "必须给出配置路径")
            self.assertIn("--configured", msg, "必须说明可不带它手写录")

    def test_cli_prints_clean_error_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                init_project.init_project(tmp, "generic", force=True)
            (Path(tmp) / ".agents" / "specs" / "feat-x.md").write_text(
                "# feat-x\n\n> 状态: review\n", encoding="utf-8"
            )
            # 用 vibe.py 的真实入口验证「无 traceback」（函数级测不到，
            # 因为裸异常是在 CLI 层被转成可执行错误的）
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "vibe.py"), "evidence", tmp,
                 "feat-x", "release", "passed", "x", "--configured"],
                capture_output=True, text=True, timeout=120,
            )
            self.assertNotIn("Traceback", proc.stdout + proc.stderr)
            self.assertIn("证据未记录", proc.stdout + proc.stderr)


class NoSpecReasonStrengthTests(unittest.TestCase):
    """--no-spec-reason 必须有实质理由，否则 trailer 只是形式。

    2026-12-04 实测：`--no-spec-reason "x"` 让「spec 已 done + 改业务代码」
    通过，trailer 只留 `No-Spec-Reason: x`。
    """

    def test_substantive_predicate(self) -> None:
        self.assertFalse(commit._reason_is_substantive(""))
        self.assertFalse(commit._reason_is_substantive("x"))
        self.assertFalse(commit._reason_is_substantive("1"))
        self.assertFalse(commit._reason_is_substantive("........"))
        self.assertFalse(commit._reason_is_substantive("  a  "))
        self.assertFalse(commit._reason_is_substantive("xxxx"))
        self.assertTrue(commit._reason_is_substantive("hotfix: 线上 500 先修"))
        self.assertTrue(commit._reason_is_substantive("docs-only refactor"))

    def test_short_chinese_reason_is_accepted(self) -> None:
        """首版 8 字符阈值把合理的中文理由全拦了（2026-12-04 实测）。

        `紧急修复`(4 字)、`线上故障先修`(6 字)、`hotfix`(6) 都是完整理由；
        拦下来只会逼人写废话凑长度，trailer 反而更没信息。
        """
        for reason in ("紧急修复", "线上故障先修", "hotfix", "紧急：修支付"):
            self.assertTrue(
                commit._reason_is_substantive(reason),
                f"{reason!r} 是合理理由，不应被拒",
            )

    def _repo(self) -> str:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = tmp.name
        with redirect_stdout(io.StringIO()):
            init_project.init_project(root, "generic", force=True)
        wf = Path(root) / ".agents" / "workflow.json"
        data = json.loads(wf.read_text(encoding="utf-8"))
        data.setdefault("commands", {})["verify_scope"] = [["true"]]
        wf.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        (Path(root) / ".agents" / "specs" / "feat-x.md").write_text(
            "# feat-x\n\n> 状态: in-progress\n", encoding="utf-8"
        )
        (Path(root) / "src").mkdir(exist_ok=True)
        (Path(root) / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "base", "--no-verify")
        (Path(root) / "src" / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            commit.run([root])  # step 1
        # spec 收尾后，业务代码再改就是绕门禁
        (Path(root) / ".agents" / "specs" / "feat-x.md").write_text(
            "# feat-x\n\n> 状态: done\n", encoding="utf-8"
        )
        return root

    def test_single_char_reason_is_rejected(self) -> None:
        root = self._repo()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = commit.run([
                root, "--reviewed", "--review-summary", "src/a.py: L2",
                "--no-spec-reason", "x", "-m", "feat: 试绕过",
            ])
        self.assertEqual(16, rc, buf.getvalue())
        self.assertIn("没有实质内容", buf.getvalue())

    def test_substantive_reason_passes_and_lands_in_trailer(self) -> None:
        root = self._repo()
        with redirect_stdout(io.StringIO()):
            rc = commit.run([
                root, "--reviewed", "--review-summary", "src/a.py: L2",
                "--no-spec-reason", "hotfix: 线上故障先修，spec 后续补",
                "-m", "feat: 临时放行",
            ])
        self.assertEqual(0, rc)
        body = _git(root, "log", "-1", "--pretty=%B").stdout
        self.assertIn("No-Spec-Reason: hotfix", body)


class SpecStatusNormalizationTests(unittest.TestCase):
    """带注释后缀的状态不能被判成非法流转。

    2026-12-04 实测：`> 状态: in-progress（评审返工）` + advance → review
    → `❌ 不允许的状态流转: in-progress（评审返工） → review`
    真实 spec 会带这种后缀（set_status 自己的注释就写了 `done（🔴 ...`）。
    """

    def test_annotated_status_is_not_illegal_transition(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                init_project.init_project(tmp, "generic", force=True)
            reports = Path(tmp) / ".agents" / "reports"
            reports.mkdir(exist_ok=True)
            spec = Path(tmp) / ".agents" / "specs" / "feat-x.md"
            spec.write_text(
                "# feat-x\n\n> 状态: in-progress（评审返工）\n", encoding="utf-8"
            )
            # 走真实 CLI 入口（函数名与模块同名，直接调易与实现漂移）
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "vibe.py"), "advance",
                 tmp, "feat-x", "review"],
                capture_output=True, text=True, timeout=120,
            )
            out = proc.stdout + proc.stderr
            self.assertNotIn("不允许的状态流转", out, out)

    def test_status_reader_normalizes(self) -> None:
        from common import spec_status
        self.assertEqual("in-progress", spec_status("> 状态: in-progress（评审返工）"))
        self.assertEqual("done", spec_status("> 状态: done（🔴 遗留）"))
        self.assertEqual("review", spec_status("> 状态: Review"))
