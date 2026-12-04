#!/usr/bin/env python3
"""vibe commit --preflight：把「提交那一刻才告诉你的要求」提前一次报全。

2026-12-04 起因：第 4 组耗时复盘（gate-kit `.agents/.local/phase4-timing-analysis.md`）
里，代码十几分钟写完，提交被拦 6 次，占整体 35%。6 次里没有一次需要新信息。

测试重点不是输出文案，而是**一致性**：预检说「能过」时真门禁必须能过，
预检报的阻塞项在真门禁处必须真的会拦。两边判据分叉的话，预检比没有更糟。
"""
from __future__ import annotations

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
import commit_preflight  # noqa: E402
import init_project  # noqa: E402


def _git(root: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)


class CommitPreflightTests(unittest.TestCase):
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
