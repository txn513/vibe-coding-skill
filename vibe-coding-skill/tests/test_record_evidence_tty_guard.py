#!/usr/bin/env python3
"""非交互环境下 `vibe evidence` 不得因 input() 阻塞。

来源：proposals/PROPOSAL-20261205-tty-guard-record-evidence.md

关键区分（提案 §1）：`except EOFError` 只挡「stdin 已关闭」。
第三种情况是 stdin **已打开但永远不会产出**（pre-commit hook / 父进程持有管道），
那时 input() 永久阻塞、无异常、无提示。2026-12-05 实测：挂到外层 8s 超时被杀。

AC4（反向探针）在这里的等价形式：`test_non_tty_does_not_call_input` ——
如果有人把 isatty 判断删掉，input() 就会被调用，该测试立刻变红。
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import init_project  # noqa: E402
import record_evidence  # noqa: E402


class _FakeStdin:
    def __init__(self, tty: bool) -> None:
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def _project_with_gap() -> str:
    """建一个能被 scan_retro_gaps 命中候选的最小项目。

    用 mkdtemp 而不是 TemporaryDirectory：后者在函数返回时被回收，
    目录会被立刻删掉 —— 调用方拿到的是一个已经不存在的路径。
    """
    root = tempfile.mkdtemp()
    with redirect_stdout(io.StringIO()):
        init_project.init_project(root, "generic", force=True)
    (Path(root) / ".agents" / "specs").mkdir(parents=True, exist_ok=True)
    (Path(root) / ".agents" / "specs" / "feat-x.md").write_text(
        "# feat-x\n\n> 状态: in-progress\n\n## 验收标准\n\n- AC1: 能跑\n",
        encoding="utf-8",
    )
    retros = Path(root) / ".agents" / "retros"
    retros.mkdir(parents=True, exist_ok=True)
    (retros / "retro-a.md").write_text(
        "# retro-a\n\n## Gap\n\n- feat-x 还没补回归测试\n", encoding="utf-8"
    )
    return root


class TtyGuardTests(unittest.TestCase):
    def test_non_tty_does_not_call_input(self) -> None:
        """AC4 反向探针：非 TTY 时 input() 一次都不能被调用。"""
        root = _project_with_gap()
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        called = False

        def _boom(*_a, **_kw):
            nonlocal called
            called = True
            raise AssertionError("非交互环境不应调用 input()")

        buf = io.StringIO()
        with patch.object(sys, "stdin", _FakeStdin(False)), \
             patch("builtins.input", _boom), \
             redirect_stdout(buf):
            record_evidence._maybe_prompt_retro_gap_closure(
                root, "feat-x", "跑了 pytest，AC1 通过", "verify"
            )
        self.assertFalse(called, "input() 被调用了 —— isatty 判断失效")
        self.assertIn("非交互环境", buf.getvalue())

    def test_tty_still_prompts(self) -> None:
        """交互终端行为不变：仍提示、仍能选。"""
        root = _project_with_gap()
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        buf = io.StringIO()
        with patch.object(sys, "stdin", _FakeStdin(True)), \
             patch("builtins.input", lambda *_a, **_kw: "n"), \
             redirect_stdout(buf):
            record_evidence._maybe_prompt_retro_gap_closure(
                root, "feat-x", "跑了 pytest，AC1 通过", "verify"
            )
        out = buf.getvalue()
        self.assertNotIn("非交互环境", out)
        self.assertIn("跳过本次提示", out)

    def test_phase_other_than_verify_never_prompts(self) -> None:
        root = _project_with_gap()
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        with patch("builtins.input", side_effect=AssertionError("不该提示")):
            buf = io.StringIO()
            with redirect_stdout(buf):
                record_evidence._maybe_prompt_retro_gap_closure(
                    root, "feat-x", "x", "release"
                )
            self.assertEqual("", buf.getvalue())

    def test_end_to_end_pipe_stin_returns_fast(self) -> None:
        """AC1+AC2：真子进程 + 打开但不产出的管道，5 秒内返回。"""
        root = _project_with_gap()
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        r, w = os.pipe()
        self.addCleanup(lambda: (os.close(r), os.close(w)))
        t0 = time.monotonic()
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "vibe.py"), "evidence", root,
             "feat-x", "verify", "passed", "跑了 pytest，AC1 通过"],
            stdin=r, capture_output=True, text=True, timeout=20,
        )
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 5.0, f"耗时 {elapsed:.1f}s，疑似阻塞")
        self.assertEqual(0, proc.returncode, proc.stderr[-500:])
        self.assertIn("非交互环境", proc.stdout)


if __name__ == "__main__":
    unittest.main()
