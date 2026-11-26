#!/usr/bin/env python3
from __future__ import annotations
"""Tests for audit C4 (chore-rules-triage, 2026-11-04)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import rules_triage  # noqa: E402

BOUND = """> 状态: adopted

## R53 review-summary 格式

内容。Skill-R-D-76 独立评审校验。
<!-- ENFORCE: id=R30c, hook=tool_call -->
"""

HINT = """> 状态: adopted

## 数据口径经验

R-D-290 曾经踩过的坑：时区换算两轮错。
"""


class RulesTriageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.rules = self.root / ".agents" / "rules"
        self.rules.mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_enforce_and_referenced_files_kept(self) -> None:
        (self.rules / "review-gate.md").write_text(BOUND, encoding="utf-8")
        inv = rules_triage.inventory(str(self.root))
        names = {e["file"] for e in inv["keep"]}
        self.assertIn("review-gate.md", names)
        self.assertEqual(inv["hints"], [])

    def test_unreferenced_file_is_hint(self) -> None:
        (self.rules / "tz-lesson.md").write_text(HINT, encoding="utf-8")
        inv = rules_triage.inventory(str(self.root))
        self.assertEqual([e["file"] for e in inv["hints"]], ["tz-lesson.md"])
        self.assertEqual(inv["keep"], [])

    def test_skill_template_files_kept(self) -> None:
        # any file matching templates/rules/ names is kept by definition
        skill_rules = Path(rules_triage.SCRIPT_DIR).parent / "templates" / "rules"
        if not skill_rules.is_dir():
            self.skipTest("no skill rules template dir")
        name = next(skill_rules.glob("*.md")).name
        (self.rules / name).write_text("无 ID 的模板内容", encoding="utf-8")
        inv = rules_triage.inventory(str(self.root))
        self.assertIn(name, {e["file"] for e in inv["keep"]})

    def test_mixed_file_reported(self) -> None:
        (self.rules / "mixed.md").write_text(
            BOUND + "\n额外经验 R-D-291。\n", encoding="utf-8")
        inv = rules_triage.inventory(str(self.root))
        self.assertEqual(len(inv["mixed"]), 1)
        self.assertEqual(inv["mixed"][0]["unreferenced_ids"], 1)

    def test_apply_moves_hints_and_writes_index(self) -> None:
        (self.rules / "tz-lesson.md").write_text(HINT, encoding="utf-8")
        (self.rules / "review-gate.md").write_text(BOUND, encoding="utf-8")
        result = rules_triage.apply_triage(str(self.root))
        self.assertEqual(result["moved"], ["tz-lesson.md"])
        self.assertFalse((self.rules / "tz-lesson.md").exists())
        self.assertTrue(
            (self.rules / "references" / "tz-lesson.md").exists())
        index = (self.rules / "references" / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("tz-lesson.md", index)
        # kept file stays put
        self.assertTrue((self.rules / "review-gate.md").exists())

    def test_missing_rules_dir_raises(self) -> None:
        empty = Path(tempfile.mkdtemp())
        try:
            with self.assertRaises(FileNotFoundError):
                rules_triage.inventory(str(empty))
        finally:
            os.rmdir(empty)

    def test_cli_registered_in_vibe(self) -> None:
        src = (SCRIPTS / "vibe.py").read_text(encoding="utf-8")
        self.assertIn('"rules-triage"', src)


if __name__ == "__main__":
    unittest.main()
