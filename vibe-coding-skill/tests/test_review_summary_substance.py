#!/usr/bin/env python3
from __future__ import annotations
"""Tests for audit B2 (feat-review-summary-substance-gate, 2026-11-04).

The Rule 53 format gates only verify SHAPE: every changed file is
mentioned and every entry carries a line-ref signal. An agent can
rubber-stamp with "app.py: L9999 检查完毕" when the diff spans L1-L40,
or backtick a fragment that exists nowhere in the diff (audit G1-1).

B2 verifies cited line numbers / fragments against the actual diff.
Per proposal §6 the gate ships ADVISORY (collect FP rate ~2 weeks,
then flip to block via VIBE_REVIEW_SUBSTANCE=block; =off silences).

Invariants under test:
  - cited line inside a hunk (old or new numbering) passes
  - cited line outside every hunk is flagged
  - cited range passes if ANY of its lines overlaps a hunk
  - backtick fragment present verbatim in hunk body passes
  - absent fragment is flagged
  - entries whose file is not in the diff are skipped (cross-file refs)
  - auto-generated / governance entries are skipped
  - meta/title lines and fenced code blocks are never treated as entries
  - wiring: commit() calls the verifier and prints the advisory marker
    (source inspection, mirrors test_scan_cache / test_plan_checkbox_authority)
"""

import re
import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import commit  # noqa: E402


DIFF = """diff --git a/app.py b/app.py
index 1111111..2222222 100644
--- a/app.py
+++ b/app.py
@@ -10,7 +10,8 @@ def existing():
 context line old 10 / new 10
-removed line old 11
+added line new 11
 more context old 11.. wait numbering: old 12 / new 12
 final context old 13 / new 13
"""


def _hunks():
    return commit._parse_diff_hunks(DIFF)


class ParseDiffHunksTests(unittest.TestCase):
    def test_parses_file_path(self) -> None:
        self.assertIn("app.py", _hunks())

    def test_old_and_new_line_sets_cover_hunk(self) -> None:
        data = _hunks()["app.py"]
        # body lines: 1 context (10/10), -old 11, +new 11,
        # 2 context (12/12, 13/13)
        self.assertEqual(data["old"], {10, 11, 12, 13})
        self.assertEqual(data["new"], {10, 11, 12, 13})

    def test_body_contains_added_and_removed_text(self) -> None:
        body = _hunks()["app.py"]["body"]
        self.assertIn("added line new 11", body)
        self.assertIn("removed line old 11", body)
        # prefixes stripped
        self.assertNotIn("+added", body)


class VerifySubstanceTests(unittest.TestCase):
    def test_valid_line_number_passes(self) -> None:
        violations = commit._verify_review_summary_substance(
            "app.py: L11 新增 added 行, 检查无遗漏", DIFF
        )
        self.assertEqual(violations, [])

    def test_fake_line_number_flagged(self) -> None:
        violations = commit._verify_review_summary_substance(
            "app.py: L9999 检查完毕", DIFF
        )
        self.assertEqual(len(violations), 1)
        self.assertIn("L9999", violations[0])

    def test_range_passes_on_partial_overlap(self) -> None:
        # L12-L400 overlaps the hunk at old 12 — lenient by design
        violations = commit._verify_review_summary_substance(
            "app.py: L12-L400 逐行核查", DIFF
        )
        self.assertEqual(violations, [])

    def test_range_fully_outside_flagged(self) -> None:
        violations = commit._verify_review_summary_substance(
            "app.py: L500-L900 逐行核查", DIFF
        )
        self.assertEqual(len(violations), 1)

    def test_valid_fragment_passes(self) -> None:
        violations = commit._verify_review_summary_substance(
            "app.py: 新增 `added line new 11` 处理", DIFF
        )
        self.assertEqual(violations, [])

    def test_absent_fragment_flagged(self) -> None:
        violations = commit._verify_review_summary_substance(
            "app.py: 新增 `process_helper_not_there` 包装", DIFF
        )
        self.assertEqual(len(violations), 1)
        self.assertIn("process_helper_not_there", violations[0])

    def test_short_fragment_ignored(self) -> None:
        # <3 chars backtick content is too weak to be evidence; skip it
        violations = commit._verify_review_summary_substance(
            "app.py: L11 处理 `x` 边界", DIFF
        )
        self.assertEqual(violations, [])

    def test_line_number_inside_fragment_not_double_flagged(self) -> None:
        # "L11" appears inside the backtick fragment AND is real; both
        # signals resolve — must not produce spurious violations
        violations = commit._verify_review_summary_substance(
            "app.py: `added line new 11` 落在 L11", DIFF
        )
        self.assertEqual(violations, [])

    def test_file_not_in_diff_skipped(self) -> None:
        violations = commit._verify_review_summary_substance(
            "other.py: L9999 跨文件 call-site 核查", DIFF
        )
        self.assertEqual(violations, [])

    def test_auto_generated_entry_skipped(self) -> None:
        violations = commit._verify_review_summary_substance(
            ".agents/evidence/verify.md: L9999 快照", DIFF
        )
        self.assertEqual(violations, [])

    def test_governance_entry_skipped(self) -> None:
        violations = commit._verify_review_summary_substance(
            "README.md: L9999 补充说明", DIFF
        )
        self.assertEqual(violations, [])

    def test_meta_lines_and_fences_skipped(self) -> None:
        summary = (
            "Sibling-Bug-Scan: grep -rn 'pattern' src/ → 0 处\n"
            "```bash\n$ pytest -q\n327:class UserCredit(Base):\n```\n"
            "app.py: L11 新增 added 行"
        )
        violations = commit._verify_review_summary_substance(summary, DIFF)
        self.assertEqual(violations, [])

    def test_basename_matching(self) -> None:
        violations = commit._verify_review_summary_substance(
            "app.py: L9999 检查", DIFF
        )
        self.assertEqual(len(violations), 1)

    def test_empty_inputs_return_empty(self) -> None:
        self.assertEqual(commit._verify_review_summary_substance("", DIFF), [])
        self.assertEqual(commit._verify_review_summary_substance("app.py: L11", ""), [])

    def test_multiple_entries_reported_separately(self) -> None:
        diff2 = DIFF + (
            "diff --git a/utils.py b/utils.py\n"
            "--- a/utils.py\n"
            "+++ b/utils.py\n"
            "@@ -1,2 +1,3 @@\n"
            " ctx\n"
            "+new helper\n"
        )
        violations = commit._verify_review_summary_substance(
            "app.py: L777 假行号\nutils.py: `nope_fragment` 假片段", diff2
        )
        self.assertEqual(len(violations), 2)


class WiringTests(unittest.TestCase):
    """Source-level guards: the advisory must actually be wired into the
    commit flow (mirrors test_scan_cache / test_plan_checkbox_authority)."""

    def _source(self) -> str:
        return (SCRIPTS_DIR / "commit.py").read_text(encoding="utf-8")

    def test_commit_calls_verifier(self) -> None:
        src = self._source()
        self.assertIn("_verify_review_summary_substance(", src)
        # called inside the review gate flow, not just defined
        self.assertGreaterEqual(src.count("_verify_review_summary_substance("), 2)

    def test_advisory_marker_present(self) -> None:
        self.assertIn("vibe:commit_review_gate: summary_substance", self._source())

    def test_env_escape_hatch_documented_and_checked(self) -> None:
        src = self._source()
        self.assertIn('os.environ.get("VIBE_REVIEW_SUBSTANCE"', src)

    def test_gate_shares_entry_splitter_with_format_gate(self) -> None:
        src = self._source()
        # both gates must use the same splitter — two parsers would drift.
        # 3 occurrences = 1 def + 1 call in the format gate + 1 call in
        # the B2 substance gate.
        self.assertEqual(src.count("_split_review_summary_file_parts("), 3)
        self.assertIn(
            "file_parts = _split_review_summary_file_parts(review_summary)",
            src,
        )


class ReviewSummaryMetaLineTests(unittest.TestCase):
    """`Probe:` / `Known-Gap:` are META lines, not file entries.

    2026-12-02: the project-side `check_gate_honesty.py` requires both markers
    in the commit message (R-D-190 self-proof), and skill R-D-323 requires a
    `Probe:` line stating how many equivalent-form samples were run. Agents
    also paste those lines into --review-summary. The file-entry splitter did
    not whitelist them, so the line-ref gate demanded a line number for a meta
    line that can never have one — two gates deadlocked: write the marker and
    get "missing line refs", omit it and get blocked by the honesty gate.
    """

    def _parts(self, summary: str) -> list[str]:
        return commit._split_review_summary_file_parts(summary)

    def test_probe_line_is_not_a_file_entry(self) -> None:
        self.assertEqual(self._parts("Probe: probe.sh --file x → 3 红"), [])

    def test_known_gap_line_is_not_a_file_entry(self) -> None:
        self.assertEqual(self._parts("Known-Gap: 未删基线里的旧函数名"), [])

    def test_bullet_variants_are_also_skipped(self) -> None:
        """Agents write review summaries as markdown lists."""
        for line in ("- Probe: probe.sh → 3 红", "* Known-Gap: 旧函数名未删"):
            with self.subTest(line=line):
                self.assertEqual(self._parts(line), [])

    def test_full_width_colon_and_chinese_value_skipped(self) -> None:
        self.assertEqual(self._parts("Probe：变异后 3 红"), [])

    def test_real_files_named_probe_are_still_counted(self) -> None:
        """REVERSE PROBE: the whitelist must not swallow real file entries."""
        for entry in (
            "Probe_helper.py: L5 新增 helper，无副作用",
            "probe_notes.md: L2 记录探针参数",
            "scripts/commit.py: L651 白名单补 Probe/Known-Gap",
        ):
            with self.subTest(entry=entry):
                self.assertEqual(self._parts(entry), [entry])


if __name__ == "__main__":
    unittest.main()
