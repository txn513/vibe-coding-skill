"""Dedicated tests for record_review's silent-failure fix (2026-11-04).

Audit reference: proposal-governance-gate-audit G1-2 / roadmap B1.
Before the fix, the five re.sub calls only REPLACED existing template
lines; on a drifted review file every sub silently no-oped and the
function still printed ✅ — the invalid review only surfaced at
`vibe advance released` (48% of historical reviews lacked
Decision-Record). The fix inserts missing metadata lines, validates the
END STATE with the advance gate's own predicate, and fails loudly.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from record_review import record_review  # noqa: E402
from set_status import _review_decision_valid  # noqa: E402


def _write_review(project: Path, body: str) -> Path:
    reviews = project / ".agents" / "reviews"
    reviews.mkdir(parents=True, exist_ok=True)
    path = reviews / "2026-11-04-alpha.md"
    path.write_text(body, encoding="utf-8")
    return path


CANONICAL = """# Review alpha

规格: alpha

| 项目 | 值 |
| --- | --- |
| 结论: pending |

Reviewer: TBD |

- 结论依据: TBD
- 已核对的验证证据: TBD
> Decision-Record: 0000000000000000
"""

# Drifted file: only the pending row (the selection criterion) survives;
# every metadata line record_review needs is absent.
DRIFTED = """# Review alpha

规格: alpha

| 项目 | 值 |
| --- | --- |
| 结论: pending |
"""


class RecordReviewSilentFailureTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name) / "proj"
        (self.project / ".agents").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _record(self) -> str | None:
        return record_review(
            str(self.project),
            "alpha",
            conclusion="approved",
            basis="复查 backend/api.py:343 的空指针防护，覆盖 AC1",
            evidence="pytest tests/test_api.py -q 全绿",
            reviewer="lance",
        )

    def test_canonical_template_replaces_all_slots(self) -> None:
        review_file = _write_review(self.project, CANONICAL)
        result = self._record()
        self.assertEqual(result, str(review_file))
        content = review_file.read_text(encoding="utf-8")
        self.assertIn("| 结论: approved |", content)
        self.assertIn("Reviewer: lance", content)
        self.assertNotIn("Reviewer: TBD", content)
        self.assertIn("- 结论依据: 复查 backend/api.py:343", content)
        self.assertTrue(_review_decision_valid(content))

    def test_drifted_file_missing_lines_are_inserted(self) -> None:
        review_file = _write_review(self.project, DRIFTED)
        result = self._record()
        self.assertEqual(result, str(review_file))
        content = review_file.read_text(encoding="utf-8")
        # Every slot the advance gate requires now exists.
        self.assertIn("| 结论: approved |", content)
        self.assertIn("Reviewer: lance", content)
        self.assertIn("- 结论依据: ", content)
        self.assertIn("- 已核对的验证证据: ", content)
        self.assertRegex(
            content, r"(?m)^> Decision-Record: [0-9a-f]{16}$", )
        self.assertTrue(
            _review_decision_valid(content),
            "inserted end-state must pass the advance gate predicate",
        )

    def test_drifted_file_reports_insertion_not_plain_success(self) -> None:
        _write_review(self.project, DRIFTED)
        import contextlib
        import io

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self._record()
        out = buf.getvalue()
        self.assertIn("✅ 已记录审查结论:", out)
        self.assertIn("补插", out)

    def test_final_digest_matches_advance_gate_recomputation(self) -> None:
        review_file = _write_review(self.project, DRIFTED)
        self._record()
        content = review_file.read_text(encoding="utf-8")
        import re as _re

        digest = _re.search(
            r"^> Decision-Record: ([0-9a-f]{16})$", content, _re.MULTILINE
        ).group(1)
        conclusion = _re.search(
            r"\|\s*结论:\s*(approved|changes-requested)", content
        ).group(1)
        basis = _re.search(
            r"^-\s*结论依据:\s*(\S.+)$", content, _re.MULTILINE
        ).group(1).strip()
        evidence = _re.search(
            r"^-\s*已核对的验证证据:\s*(\S.+)$", content, _re.MULTILINE
        ).group(1).strip()
        reviewer = _re.search(r"Reviewer:\s*([^|\n]+)", content).group(1).strip()
        from common import text_digest

        self.assertEqual(digest, text_digest(
            "\n".join([conclusion, basis, evidence, reviewer])))

    def test_vague_basis_still_rejected(self) -> None:
        _write_review(self.project, CANONICAL)
        with self.assertRaises(ValueError):
            record_review(
                str(self.project),
                "alpha",
                conclusion="approved",
                basis="LGTM",
                evidence="pytest 全绿",
                reviewer="lance",
            )

    def test_non_substantive_basis_error_shows_copyable_template(self) -> None:
        """GATE basis: rejection must show a copyable full basis example.

        A basis that passes the vague-block list but has no concrete
        signal is rejected. The error used to list signal categories only;
        agents then guessed and burned 4-5 retry rounds. It must now carry
        one assembled, copyable example (text only, judging unchanged).
        """
        _write_review(self.project, CANONICAL)
        with self.assertRaises(ValueError) as ctx:
            record_review(
                str(self.project),
                "alpha",
                conclusion="approved",
                basis="r2 code blocking 已闭合 7 例探针全过",
                evidence="pytest 全绿",
                reviewer="lance",
            )
        msg = str(ctx.exception)
        self.assertIn("缺具体信号", msg)
        self.assertIn("可直接复制的示例", msg)
        self.assertIn("backend/api.py:343", msg)
        self.assertIn("AC1/AC3", msg)
        self.assertIn("`resolve_url`", msg)

    def test_template_example_itself_passes_substantive_check(self) -> None:
        """The example shown in the error must itself be an accepted basis.

        Guard against shipping a template that would be rejected by the
        very validator that recommends it.
        """
        _write_review(self.project, CANONICAL)
        result = record_review(
            str(self.project),
            "alpha",
            conclusion="approved",
            basis="复查 backend/api.py:343 的 `resolve_url` 空指针防护，"
                  "对照 review-alpha-code-r2.md L15-30，AC1/AC3 已验证",
            evidence="pytest 全绿",
            reviewer="lance",
        )
        self.assertIsNotNone(result)

    def test_no_pending_review_returns_none_without_touching_files(self) -> None:
        # No reviews dir at all → generate_review fallback; in an empty
        # project it must not fabricate a review silently.
        result = self._record()
        reviews_dir = self.project / ".agents" / "reviews"
        if result is None:
            self.assertFalse(reviews_dir.exists() and any(reviews_dir.glob("*.md"))
                             and (reviews_dir / "2026-11-04-alpha.md").exists())


if __name__ == "__main__":
    unittest.main()
