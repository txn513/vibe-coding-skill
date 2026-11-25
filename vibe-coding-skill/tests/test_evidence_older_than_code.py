#!/usr/bin/env python3
"""2026-11-25: evidence 必须晚于代码（`_evidence_older_than_code`）。

真实事故（Gemkeep spec `fix-time-utc-residual-writes`，评审 r3-B1）：

    evidence 录于 11:25，之后又落了 3 个 commit（11:32 / 11:46 / 12:07）却没重录
    → 独立评审用 `stat` 一眼看穿「证据证的不是交付物」，
      并列出 AC13 段还是上一版的旧期望（2 passed，而实际交付 29 例 / 13/13）。

`advance_checklist` 的 13 条 `_check_*` **全是 advisory**（print 后不阻断）→ 挡不住。
所以本判据落在 `set_status.collect_gate_findings` 的硬门禁里。

锁的 6 个行为（前 4 条是「不误拦」，第 5 条是「真拦」，第 6 条是 fail-open）：
  1. 无 evidence 目录 → None
  2. evidence 新于代码 → None
  3. 只有 `.agents/` commit（docs/spec/review）→ None（**关键：否则正确做法被误拦**）
  4. 不存在的 spec → None
  5. 代码 commit 晚于 evidence → 返回说明文本
  6. 非 git 目录 → None（门禁不能自己制造故障）
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import set_status  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, check=False,
    )


def _init_repo(repo: Path) -> None:
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")


def _commit(repo: Path, msg: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", msg)


class EvidenceOlderThanCodeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _init_repo(self.root)
        (self.root / ".agents" / "specs").mkdir(parents=True)
        (self.root / ".agents" / "specs" / "demo.md").write_text(
            "# demo\n> 状态: released\n", encoding="utf-8"
        )
        (self.root / "app.py").write_text("x = 1\n", encoding="utf-8")
        _commit(self.root, "chore: init\n\nVibe-Commit: spec demo")
        self.ev_dir = self.root / ".agents" / "evidence" / "demo"
        self.ev_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # 1 ── 无 evidence 文件
    def test_no_evidence_dir_returns_none(self) -> None:
        import shutil

        shutil.rmtree(self.ev_dir)
        self.assertIsNone(set_status._evidence_older_than_code(str(self.root), "demo"))

    # 2 ── evidence 新于代码
    def test_fresh_evidence_passes(self) -> None:
        (self.ev_dir / "verify.md").write_text("e", encoding="utf-8")
        self.assertIsNone(set_status._evidence_older_than_code(str(self.root), "demo"))

    # 3 ── 只有 .agents commit（关键：不能误拦）
    def test_agents_only_commit_does_not_trip(self) -> None:
        (self.ev_dir / "verify.md").write_text("e", encoding="utf-8")
        time.sleep(1.05)                       # git 的 %ct 是秒级
        (self.root / ".agents" / "specs" / "demo2.md").write_text(
            "# d2\n", encoding="utf-8"
        )
        _commit(self.root, "docs: touch spec\n\nVibe-Commit: spec demo")
        self.assertIsNone(
            set_status._evidence_older_than_code(str(self.root), "demo"),
            "只改 .agents 的提交不得判 stale（否则「录完证据再提交 retro」会被误拦）",
        )

    # 4 ── 不存在的 spec
    def test_unknown_spec_returns_none(self) -> None:
        self.assertIsNone(
            set_status._evidence_older_than_code(str(self.root), "no-such-spec")
        )

    # 5 ── 代码 commit 晚于 evidence → 必须报
    def test_stale_evidence_is_reported(self) -> None:
        (self.ev_dir / "verify.md").write_text("e", encoding="utf-8")
        time.sleep(1.05)
        (self.root / "app.py").write_text("x = 2\n", encoding="utf-8")
        _commit(self.root, "fix: change code\n\nVibe-Commit: spec demo")
        got = set_status._evidence_older_than_code(str(self.root), "demo")
        self.assertIsNotNone(got, "代码晚于 evidence 时必须是 STALE")
        assert got is not None
        self.assertIn("verify.md", got)
        self.assertIn("最后一次性", got)

    # 6 ── 非 git 目录 → fail-open
    def test_non_git_dir_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as plain:
            ev = Path(plain) / ".agents" / "evidence" / "demo"
            ev.mkdir(parents=True)
            (ev / "verify.md").write_text("e", encoding="utf-8")
            self.assertIsNone(set_status._evidence_older_than_code(plain, "demo"))


if __name__ == "__main__":
    unittest.main()
