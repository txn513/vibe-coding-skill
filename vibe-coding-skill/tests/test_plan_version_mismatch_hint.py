"""GATE-F1: version-mismatch error must tell agents the confirmation-round
convention (append to current Plan-Version file, don't create vN+1).

The Rule 71 judging predicate is unchanged — these tests only cover the
actionable hint text, both in the advisory path and the hard-gate hint.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import advance_checklist  # noqa: E402


class PlanVersionMismatchHintTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name)
        (self.project / ".agents" / "reviews").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _review(self, name: str, verdict: str = "APPROVED") -> None:
        (self.project / ".agents" / "reviews" / name).write_text(
            f"模式: verdict-only\nVERDICT: {verdict}\n", encoding="utf-8")

    def test_hint_when_review_file_ahead_of_plan_version(self) -> None:
        """Confirmation round named v3 but plan content stayed v2."""
        self._review("review-demo-plan-v1.md")
        self._review("review-demo-plan-v2.md")
        self._review("review-demo-plan-v3.md")
        hint = advance_checklist.plan_eval_version_mismatch_hint(
            str(self.project), "demo", "> Plan-Version: 2\n")
        self.assertIn("review-<spec>-plan-v2.md", hint)
        self.assertIn("确认", hint)
        self.assertIn("不要新建 v3", hint)

    def test_hint_names_both_branches(self) -> None:
        """2026-11-18: the hint must cover BOTH cases.

        verdict-only (append to the current vN file) AND plan-actually-
        changed (bump the Plan-Version metadata). Before this fix the text
        stated only the append branch, so an agent whose plan HAD changed
        read "若是 verdict-only..." and had no actionable next step — it
        burned an extra round guessing. Reverse probe: delete branch (b)
        from the hint and this test turns red.
        """
        self._review("review-demo-plan-v1.md")
        self._review("review-demo-plan-v3.md")
        hint = advance_checklist.plan_eval_version_mismatch_hint(
            str(self.project), "demo", "> Plan-Version: 1\n")
        self.assertIn("(a)", hint)
        self.assertIn("(b)", hint)
        self.assertIn("verdict-only", hint)
        # Branch (b) must give the concrete edit + target value, and must say
        # there is no --bump command (so the agent does not hunt for one).
        self.assertIn("v3", hint)
        self.assertIn("Plan-Version", hint)
        self.assertIn("无 --bump 命令", hint)
        self.assertIn("重跑 plan 评估", hint)

    def test_no_hint_when_versions_match(self) -> None:
        """Normal converged case: latest review vN == Plan-Version N."""
        self._review("review-demo-plan-v2.md")
        hint = advance_checklist.plan_eval_version_mismatch_hint(
            str(self.project), "demo", "> Plan-Version: 2\n")
        self.assertEqual(hint, "")

    def test_no_hint_when_plan_version_ahead(self) -> None:
        """Plan bumped to v3 but only v2 reviewed — different failure, no hint."""
        self._review("review-demo-plan-v2.md")
        hint = advance_checklist.plan_eval_version_mismatch_hint(
            str(self.project), "demo", "> Plan-Version: 3\n")
        self.assertEqual(hint, "")

    def test_no_hint_when_no_review_files(self) -> None:
        hint = advance_checklist.plan_eval_version_mismatch_hint(
            str(self.project), "demo", "> Plan-Version: 2\n")
        self.assertEqual(hint, "")

    def test_predicate_unchanged_mismatch_still_rejected(self) -> None:
        """Sanity: the hint does not make a mismatched eval pass."""
        self._review("review-demo-plan-v3.md")
        self.assertFalse(advance_checklist.plan_eval_approved(
            str(self.project), "demo", "> Plan-Version: 2\n"))


if __name__ == "__main__":
    unittest.main()


class StructuredConclusionWinsTests(unittest.TestCase):
    """结论只认文件头的结构化字段，不认正文里最后一个 verdict token。

    2026-12-04 实测（gate-kit 真实记录）：
      · `review-20261203-080213-945857.md` 头部 `结论: approved`，正文的
        「结论依据」里写着「r1/r2/r3/r4 均 CHANGES_REQUESTED」—— 按正文扫描
        会被判未通过，一份已通过的评审被误杀。
      · 反向：把否决记录末尾追加一句 `VERDICT APPROVED` 就能翻转判定，
        而 Provenance-Digest 只覆盖 provenance 字段、不覆盖结论。
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name)
        (self.project / ".agents" / "reviews").mkdir(parents=True)
        self.plan = "Plan-Version: v1\n"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, header: str, body: str) -> None:
        (self.project / ".agents" / "reviews" / "review-feat-x-plan-v1.md").write_text(
            f"# Review\n\n> 规格: feat-x | 结论: {header} | 分支: main\n\n{body}\n",
            encoding="utf-8",
        )

    def test_approved_header_survives_historical_mentions_in_body(self) -> None:
        self._write(
            "approved",
            "- 结论依据: r1/r2/r3 均 CHANGES_REQUESTED，r4 已修，本轮通过。",
        )
        self.assertTrue(
            advance_checklist.plan_eval_approved(str(self.project), "feat-x", self.plan)
        )

    def test_appended_approved_cannot_flip_a_rejected_record(self) -> None:
        self._write("changes-requested", "- 有 2 条 blocking。\n\nVERDICT APPROVED")
        self.assertFalse(
            advance_checklist.plan_eval_approved(str(self.project), "feat-x", self.plan)
        )

    def test_legacy_record_without_header_still_uses_body(self) -> None:
        (self.project / ".agents" / "reviews" / "review-feat-x-plan-v1.md").write_text(
            "# Review\n\nAPPROVED\n", encoding="utf-8"
        )
        self.assertTrue(
            advance_checklist.plan_eval_approved(str(self.project), "feat-x", self.plan)
        )
