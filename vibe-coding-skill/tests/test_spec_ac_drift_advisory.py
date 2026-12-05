"""D 类形态：判据段被改、evidence 却还是旧的。

2026-12-05，来源是 gate-kit 复盘 `POSTMORTEM-20261205-toothless-checks`：
r3 / r6 两次都是「判据过不了 → 改判据描述 → 报告变绿」。

`common.spec_ac_digest` + `stale_evidence_files` 早就存在，但只挂在 `vibe amend`
上。直接编辑 spec.md 不经过它，于是算得出来、没人调用、静默通过。
这里锁的是「换触发点」这件事本身，以及它的覆盖边界。
"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import commit  # noqa: E402
import common  # noqa: E402
import init_project  # noqa: E402


SPEC_TEXT = """# feat-x

> 状态: in-progress

## 目标

证明增量测试选得准，不做全量。

## 验收标准

- AC1: 19 次提交全部通过
- AC2: 增量集合覆盖改动文件

## 涉及范围

- scripts/
- tests/

## 背景

这里是可以随便改的散文。
"""


def _make_project(
    spec_text: str = SPEC_TEXT,
    with_evidence: bool = True,
    record_ac_line: bool = True,
) -> str:
    """建一个带 spec + evidence 的最小项目。用 mkdtemp 而不是 TemporaryDirectory：
    后者在函数返回时被回收，调用方拿到的是已删除的路径（今天踩过的假绿坑）。"""
    root = tempfile.mkdtemp()
    with redirect_stdout(io.StringIO()):
        init_project.init_project(root, "generic", force=True)
    spec_dir = Path(root, ".agents", "specs")
    spec_dir.mkdir(parents=True, exist_ok=True)
    (spec_dir / "feat-x.md").write_text(spec_text, encoding="utf-8")
    if with_evidence:
        ev = Path(root, ".agents", "evidence", "feat-x")
        ev.mkdir(parents=True, exist_ok=True)
        line = f"> 规格: feat-x | 规格摘要: {common.spec_digest(spec_text)}"
        if record_ac_line:
            line += f" | AC摘要: {common.spec_ac_digest(spec_text)}"
        (ev / "verify.md").write_text(line + "\n\npytest 12 passed\n", encoding="utf-8")
    return root


def _rewrite_spec(root: str, old: str, new: str) -> str:
    path = Path(root, ".agents", "specs", "feat-x.md")
    text = path.read_text(encoding="utf-8")
    assert old in text, f"夹具里没有 {old!r}"
    updated = text.replace(old, new)
    path.write_text(updated, encoding="utf-8")
    return updated


class SpecAcDriftTests(unittest.TestCase):
    def test_editing_ac_text_is_reported(self) -> None:
        """改 AC 文字（= 把标准改低）必须报出来。"""
        root = _make_project()
        _rewrite_spec(root, "- AC1: 19 次提交全部通过", "- AC1: 提交被分类")

        found = commit._spec_ac_drift_candidates(
            root, [".agents/specs/feat-x.md"]
        )
        self.assertEqual(len(found), 1)
        spec_name, stale = found[0]
        self.assertEqual(spec_name, "feat-x")
        self.assertEqual(stale, ["verify.md"])

    def test_prose_only_edit_is_not_reported(self) -> None:
        """改背景/散文不算改判据 —— 这是 59% 的 spec 提交，绝不能报。"""
        root = _make_project()
        _rewrite_spec(root, "这里是可以随便改的散文。", "这里换了说法，意思没变。")

        self.assertEqual(
            commit._spec_ac_drift_candidates(root, [".agents/specs/feat-x.md"]), []
        )

    def test_amendment_in_same_commit_suppresses(self) -> None:
        """随同提交 amendment = 明确声明需求变了，不该再提示。"""
        root = _make_project()
        _rewrite_spec(root, "- AC1: 19 次提交全部通过", "- AC1: 提交被分类")
        amend = Path(root, ".agents", "specs", "feat-x-amendments.md")
        amend.write_text("# amendments\n\n2026-12-05: AC1 措辞变更\n", encoding="utf-8")

        self.assertEqual(
            commit._spec_ac_drift_candidates(
                root,
                [".agents/specs/feat-x.md", ".agents/specs/feat-x-amendments.md"],
            ),
            [],
        )

    def test_refreshed_evidence_is_not_reported(self) -> None:
        """改了 AC 也重记了 evidence（真跑了验证）= 合法，不报。"""
        root = _make_project()
        new_text = _rewrite_spec(
            root, "- AC1: 19 次提交全部通过", "- AC1: 提交被分类"
        )
        ev = Path(root, ".agents", "evidence", "feat-x", "verify.md")
        ev.write_text(
            f"> 规格: feat-x | 规格摘要: {common.spec_digest(new_text)}"
            f" | AC摘要: {common.spec_ac_digest(new_text)}\n\npytest 12 passed\n",
            encoding="utf-8",
        )

        self.assertEqual(
            commit._spec_ac_drift_candidates(root, [".agents/specs/feat-x.md"]), []
        )

    def test_no_evidence_recorded_is_not_reported(self) -> None:
        """没有 evidence 就没有「旧 evidence」可言，不该对着空气报警。"""
        root = _make_project(with_evidence=False)
        _rewrite_spec(root, "- AC1: 19 次提交全部通过", "- AC1: 提交被分类")

        self.assertEqual(
            commit._spec_ac_drift_candidates(root, [".agents/specs/feat-x.md"]), []
        )

    def test_unrelated_commit_is_not_reported(self) -> None:
        root = _make_project()
        _rewrite_spec(root, "- AC1: 19 次提交全部通过", "- AC1: 提交被分类")

        self.assertEqual(
            commit._spec_ac_drift_candidates(root, ["scripts/commit.py", "README.md"]),
            [],
        )

    def test_legacy_evidence_without_ac_line_still_reported(self) -> None:
        """旧 evidence 只有全文件摘要、没有 AC摘要 —— 按既有语义算 stale，要报。"""
        root = _make_project(record_ac_line=False)
        _rewrite_spec(root, "- AC1: 19 次提交全部通过", "- AC1: 提交被分类")

        found = commit._spec_ac_drift_candidates(root, [".agents/specs/feat-x.md"])
        self.assertEqual([f[0] for f in found], ["feat-x"])

    def test_warning_is_single_block_with_drift_marker(self) -> None:
        """"advisory" 的含义：不改退出码、不抛异常，只打字 + 留可 grep 的 marker。

        还要防止重复：同一件事只能打一段。历史上已经有一处 diff 级提示
        （`commit_spec_ac_changed`），所以这条检查必须并进那一段，不能另起一段。
        """
        root = _make_project()
        _rewrite_spec(root, "- AC1: 19 次提交全部通过", "- AC1: 提交被分类")

        buf = io.StringIO()
        with redirect_stdout(buf):
            commit._warn_spec_ac_changes(
                root, "", [".agents/specs/feat-x.md"]
            )
        out = buf.getvalue()

        self.assertEqual(out.count("本次改动了验收标准"), 1)
        self.assertIn("<!-- vibe:spec_ac_drift: feat-x -->", out)
        self.assertIn("<!-- vibe:commit_spec_ac_changed: feat-x -->", out)
        self.assertIn("vibe amend", out)
        # 必须说清覆盖边界，否则会被当成"覆盖了 ac_checks.sh"
        self.assertIn("ac_checks.sh", out)

    def test_drift_detected_even_when_diff_text_looks_unrelated(self) -> None:
        """diff 文本里没有 `AC\d`、也不是 checkbox 时，靠摘要失配仍要报。

        这正是不单独依赖 `_specs_with_ac_changes` 的理由。
        """
        root = _make_project()
        _rewrite_spec(root, "- AC1: 19 次提交全部通过", "- AC1: 提交被分类")

        self.assertEqual(commit._specs_with_ac_changes(""), [])
        buf = io.StringIO()
        with redirect_stdout(buf):
            commit._warn_spec_ac_changes(root, "", [".agents/specs/feat-x.md"])
        self.assertIn("<!-- vibe:spec_ac_drift: feat-x -->", buf.getvalue())

    def test_amendment_in_commit_changes_tone_not_silence(self) -> None:
        """有 amendment 时不报"漂移"，但仍要提醒重记 evidence。"""
        root = _make_project()
        _rewrite_spec(root, "- AC1: 19 次提交全部通过", "- AC1: 提交被分类")
        Path(root, ".agents", "specs", "feat-x-amendments.md").write_text(
            "# amendments\n", encoding="utf-8"
        )
        diff = (
            "diff --git a/.agents/specs/feat-x.md b/.agents/specs/feat-x.md\n"
            "@@ -9,1 +9,1 @@\n- - AC1: 19 次提交全部通过\n+ - AC1: 提交被分类\n"
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            commit._warn_spec_ac_changes(
                root, diff,
                [".agents/specs/feat-x.md", ".agents/specs/feat-x-amendments.md"],
            )
        out = buf.getvalue()
        self.assertIn("amendment", out)
        self.assertNotIn("vibe:spec_ac_drift", out)
        self.assertIn("记得重记 evidence", out)

    def test_quiet_when_nothing_changed(self) -> None:
        root = _make_project()
        buf = io.StringIO()
        with redirect_stdout(buf):
            commit._warn_spec_ac_changes(root, "", [".agents/specs/feat-x.md"])
        self.assertEqual(buf.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
