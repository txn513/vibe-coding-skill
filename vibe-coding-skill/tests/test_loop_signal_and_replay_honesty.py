"""S2/S3/S4/N2 (2026-12-03) — loop signal, replay honesty, retirement accuracy.

Each case pins one measured defect from RETRO-swap-overhead / FEEDBACK-20261203.
Deleting the corresponding fix turns the case red.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import archive_status  # noqa: E402
import record_review  # noqa: E402


class BlockingCountTests(unittest.TestCase):
    """S3: the loop needs a blocking signal, and it must not fake a zero."""

    def test_counts_blk_ids(self):
        text = "## BLK-1 路径错\n## BLK-2 假绿\n## BLK-3 口径"
        self.assertEqual(record_review._count_blocking(text, "changes-requested"), "3")

    def test_counts_blocking_labels(self):
        text = "- blocking: 死检查\n- blocking: 父会话写死\n- nit: 命名"
        self.assertEqual(record_review._count_blocking(text, "changes-requested"), "2")

    def test_approved_without_markers_is_zero(self):
        self.assertEqual(record_review._count_blocking("LGTM", "approved"), "0")

    def test_changes_requested_without_markers_is_unparseable_not_zero(self):
        """REVERSE PROBE: a zero here would print 已收敛 over an unresolved review."""
        self.assertEqual(
            record_review._count_blocking("有些地方要改", "changes-requested"),
            "无法解析",
        )


class ReplayVerdictTests(unittest.TestCase):
    """S2: output drift must not read as a clean OK."""

    def test_verdict_word_exists(self):
        src = (SCRIPTS / "evidence_replay.py").read_text(encoding="utf-8")
        self.assertIn('"REPLAY_OK_WITH_OUTPUT_DRIFT"', src)
        self.assertIn('"output_drift"', src)
        # exit code must stay 0 for the drift case (verdict word only)
        tail = src.split("if overall_ok:")[1][:600]
        self.assertIn("return 0", tail)


class RuleReferenceScanTests(unittest.TestCase):
    """S4: reviews count as references, or cited rules look dead."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        for sub in ("specs", "plans", "retros", "designs", "intents", "reviews", "rules"):
            os.makedirs(os.path.join(self.root, ".agents", sub), exist_ok=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, rel, text):
        Path(self.root, rel).write_text(text, encoding="utf-8")

    def test_rule_cited_only_in_a_review_is_referenced(self):
        """Unit is the rule FILE (see rules_triage's honest scope), so a review
        citing `dev.md` must count as a reference."""
        self._write(".agents/rules/dev.md", "# dev\n")
        self._write(
            ".agents/reviews/review-20261203-101010-1.md",
            "对照 dev.md 的 R-D-216：[won't-fix: 理由] 合规\n",
        )
        self.assertTrue(archive_status._rule_stem_referenced(self.root, "dev"))

    def test_unreferenced_rule_still_reported(self):
        self._write(".agents/rules/dev.md", "# dev\n")
        self._write(".agents/specs/x.md", "无关内容\n")
        self.assertFalse(archive_status._rule_stem_referenced(self.root, "dev"))


class EnvironmentValueRuleTests(unittest.TestCase):
    """N2: a measured value must state whether it is config or a field observation."""

    def test_rule_text_present(self):
        text = (Path(__file__).resolve().parent.parent / "SKILL.md").read_text(
            encoding="utf-8"
        )
        section = text.split("## Rule Skill-R-D-88", 1)[1].split("## Rule Skill-R-D-89", 1)[0]
        self.assertIn("carries its environment", section)
        self.assertIn("field observation", section)
        self.assertIn("PI_MODEL", section)


if __name__ == "__main__":
    unittest.main()


class BlockingTrendHygieneTests(unittest.TestCase):
    """Only DECIDED records belong in the trend (2026-12-03).

    Material packages carry no decision. Counting them put `?` in the trend,
    and because the trend is ordered by filename, a package written after the
    last decision made the tail `?` — read as "unresolvable last round" and
    silently suppressing 已收敛.
    """

    def setUp(self):
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        import os

        os.makedirs(os.path.join(self.root, ".agents", "reviews"))

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, name, body):
        from pathlib import Path

        Path(self.root, ".agents", "reviews", name).write_text(
            body, encoding="utf-8"
        )

    def test_material_packages_are_ignored(self):
        self._write(
            "review-20261203-090000-1.md",
            "# material\n\n> 规格: demo\n\n## 变更内容\n\ndiff\n",
        )
        self._write(
            "review-20261203-100000-1.md",
            "# r1\n\n> 规格: demo\n\n- Blocking: 0\n\n> Decision-Record: abc\n",
        )
        # a package written AFTER the last decision must not become the tail
        self._write(
            "review-20261203-110000-9.md",
            "# later material\n\n> 规格: demo\n\n## 变更内容\n\ndiff\n",
        )
        self.assertEqual(record_review._blocking_trend(self.root, "demo"), ["0"])

    def test_decided_but_unparseable_still_shows_question_mark(self):
        """REVERSE PROBE: the `?` marker must survive for real ambiguity."""
        self._write(
            "review-20261203-100000-1.md",
            "# r1\n\n> 规格: demo\n\n> Decision-Record: abc\n",
        )
        self.assertEqual(
            record_review._blocking_trend(self.root, "demo"), ["?"]
        )
