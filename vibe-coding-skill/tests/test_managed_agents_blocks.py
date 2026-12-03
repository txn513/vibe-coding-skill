"""Skill-managed AGENTS.md blocks (2026-12-03).

Why: a rule added to `templates/agents.md` reached only NEW projects —
`vibe upgrade-agents` renders from `agents-phase-gates.md` and never touched the
iron-law section. The `--trivial-kind` clause is the first casualty; it sits in
that section.

Each risk the design claims to handle has a case here: over-replacement,
half-deleted markers, duplicate insertion, front matter, idempotency.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import doctor_project  # noqa: E402
import upgrade_agents  # noqa: E402

BLOCK = """<!-- vibe:managed:iron-law:start -->
<!-- 托管段说明 -->
## 铁律

> 正文
<!-- vibe:managed:iron-law:end -->"""


class SyncManagedBlocksTests(unittest.TestCase):
    def test_inserts_when_missing_and_leaves_the_rest_alone(self):
        existing = "---\ntitle: x\n---\n\n# 项目\n\n我自己的内容\n"
        new, changes = upgrade_agents.sync_managed_blocks(existing, BLOCK + "\n")
        self.assertIn("托管段: iron-law（缺失，已插入）", changes)
        # inserted after the front matter, before the project's own heading
        self.assertTrue(new.startswith("---\ntitle: x\n---\n"))
        self.assertLess(
            new.index("<!-- vibe:managed:iron-law:start -->"),
            new.index("# 项目"),
        )
        self.assertIn("我自己的内容", new)

    def test_inserts_after_the_leading_title(self):
        """A block above "# 项目" reads wrong; after the title is right."""
        new, _changes = upgrade_agents.sync_managed_blocks("# 项目\n\n正文\n", BLOCK + "\n")
        self.assertTrue(new.startswith("# 项目\n"))
        self.assertLess(
            new.index("<!-- vibe:managed:iron-law:start -->"), new.index("正文")
        )

    def test_replaces_drift_and_keeps_text_outside_markers(self):
        existing = (
            "# 项目\n\n"
            "<!-- vibe:managed:iron-law:start -->\n旧内容\n<!-- vibe:managed:iron-law:end -->\n\n"
            "块外内容，必须原样保留\n"
        )
        new, changes = upgrade_agents.sync_managed_blocks(existing, BLOCK + "\n")
        self.assertIn("托管段: iron-law（按模板重写）", changes)
        self.assertIn("旧内容", existing)      # guard: fixture really had drift
        self.assertNotIn("旧内容", new)
        self.assertIn("块外内容，必须原样保留", new)

    def test_is_idempotent(self):
        current = "# 项目\n\n" + BLOCK + "\n\n尾\n"
        new, changes = upgrade_agents.sync_managed_blocks(current, BLOCK + "\n")
        self.assertEqual(new, current)
        self.assertEqual(changes, [])

    def test_half_deleted_markers_are_skipped_not_guessed(self):
        """A stray start tag must never eat the rest of the file."""
        existing = (
            "# 项目\n\n<!-- vibe:managed:iron-law:start -->\n"
            "开始标记还在，结束标记没了\n\n后面全是用户内容\n"
        )
        new, changes = upgrade_agents.sync_managed_blocks(existing, BLOCK + "\n")
        self.assertEqual(new, existing)
        self.assertTrue(any("标记不完整" in c for c in changes))

    def test_multiple_blocks_are_independent(self):
        template = (
            BLOCK + "\n\n"
            "<!-- vibe:managed:other:start -->\nB 段\n<!-- vibe:managed:other:end -->"
        )
        existing = "<!-- vibe:managed:iron-law:start -->\n旧\n<!-- vibe:managed:iron-law:end -->\n"
        new, changes = upgrade_agents.sync_managed_blocks(existing, template)
        self.assertIn("iron-law（按模板重写）", " ".join(changes))
        self.assertIn("other（缺失，已插入）", " ".join(changes))
        self.assertEqual(new.count("vibe:managed:other:start"), 1)


class DoctorManagedBlockTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        (Path(self.root) / ".agents" / "specs").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _agents(self, text):
        (Path(self.root) / "AGENTS.md").write_text(text, encoding="utf-8")

    def _warnings(self):
        warnings = []
        doctor_project._check_agents_managed_blocks(self.root, warnings)
        return warnings

    def test_warns_when_managed_block_missing(self):
        self._agents("# 项目\n")
        warnings = self._warnings()
        self.assertEqual(len(warnings), 1)
        self.assertIn("iron-law", warnings[0])
        self.assertIn("vibe upgrade-agents", warnings[0])

    def test_silent_when_block_is_current(self):
        """Take the real block out of the real template — no fixture drift."""
        import re

        template = (Path(SCRIPTS).parent / "templates" / "agents.md").read_text(
            encoding="utf-8"
        )
        match = re.search(
            r"<!-- vibe:managed:iron-law:start -->\n.*?\n<!-- vibe:managed:iron-law:end -->",
            template,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        self._agents("# 项目\n\n" + match.group(0) + "\n")
        self.assertEqual(self._warnings(), [])

    def test_warns_when_block_is_stale(self):
        self._agents(
            "# 项目\n\n<!-- vibe:managed:iron-law:start -->\n旧\n"
            "<!-- vibe:managed:iron-law:end -->\n"
        )
        warnings = self._warnings()
        self.assertEqual(len(warnings), 1)
        self.assertIn("内容落后", warnings[0])


if __name__ == "__main__":
    unittest.main()
