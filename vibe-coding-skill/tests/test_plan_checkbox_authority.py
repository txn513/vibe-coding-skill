#!/usr/bin/env python3
from __future__ import annotations
"""Tests for audit C2 (chore-plan-checkbox-authority, 2026-11-04).

The plan checkbox signal was measured dead: 247/942 (26%) done specs
had plans at 0% checked. Fix: terminal transitions (done/released)
auto-check remaining boxes — the status machine is the authority, the
checkbox view is derived from it.

Invariants under test:
  - advancing to done/released flips every remaining `- [ ]`
    (list markers `-`/`*`/`+`, any indent) to `- [x]`
  - a machine marker `vibe:plan_autochecked` is appended with
    target/count/spec for provenance
  - non-terminal targets (review/in-progress/...) never touch the plan
  - fully-checked plans are a byte-level no-op (no duplicate markers)
  - missing plan → no-op, never raises
  - unreadable plan → no-op, never raises (must not fail the transition)
  - VIBE_NO_AUTOCHECK=1 escape hatch
  - wiring: the advance flow actually calls autocheck_plan_tasks and
    skips it under --force (source inspection, mirrors test_scan_cache)
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from set_status import autocheck_plan_tasks  # noqa: E402


PLAN = """# fix-demo — 实施计划

## 前置检查

- [x] 决策 D1 已确认
- [ ] 决策 D2 待确认

## 任务列表

### Phase 1: 核心实现
- [x] 实现核心逻辑
- [ ] 编写单元测试

### Phase 2: 收尾
* [ ] 代码审查
  + [ ] 浏览器 smoke

## 风险点

- 普通无 checkbox 列表行不受影响
"""


class AutocheckPlanTasksTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.plans_dir = Path(self.root) / ".agents" / "plans"
        self.plans_dir.mkdir(parents=True)
        self.plan_file = self.plans_dir / "fix-demo.md"
        self.plan_file.write_text(PLAN, encoding="utf-8")
        # Fresh environment per test: no stray VIBE_NO_AUTOCHECK.
        env_patcher = mock.patch.dict(os.environ, {}, clear=False)
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        os.environ.pop("VIBE_NO_AUTOCHECK", None)

    def _read(self) -> str:
        return self.plan_file.read_text(encoding="utf-8")

    def test_done_flips_all_unchecked_and_appends_marker(self) -> None:
        count = autocheck_plan_tasks(self.root, "fix-demo", "done")
        self.assertEqual(count, 4)
        text = self._read()
        self.assertNotIn("- [ ]", text)
        self.assertNotIn("* [ ]", text)
        self.assertNotIn("+ [ ]", text)
        self.assertIn("- [x] 决策 D2 待确认", text)
        self.assertIn("- [x] 编写单元测试", text)
        self.assertIn("* [x] 代码审查", text)
        self.assertIn("  + [x] 浏览器 smoke", text)
        # Untouched lines stay untouched.
        self.assertIn("- 普通无 checkbox 列表行不受影响", text)
        self.assertIn("- [x] 决策 D1 已确认", text)
        # Marker provenance.
        self.assertIn("<!-- vibe:plan_autochecked:", text)
        self.assertIn("target=done", text)
        self.assertIn("count=4", text)
        self.assertIn("spec=fix-demo", text)

    def test_released_target_also_autochecks(self) -> None:
        count = autocheck_plan_tasks(self.root, "fix-demo", "released")
        self.assertEqual(count, 4)
        self.assertIn("target=released", self._read())

    def test_review_target_never_touches_plan(self) -> None:
        before = self._read()
        self.assertEqual(autocheck_plan_tasks(self.root, "fix-demo", "review"), 0)
        self.assertEqual(self._read(), before)

    def test_in_progress_target_never_touches_plan(self) -> None:
        before = self._read()
        self.assertEqual(
            autocheck_plan_tasks(self.root, "fix-demo", "in-progress"), 0
        )
        self.assertEqual(self._read(), before)

    def test_fully_checked_plan_is_byte_level_noop(self) -> None:
        autocheck_plan_tasks(self.root, "fix-demo", "done")
        once = self._read()
        # Second run: everything already checked → no write, no
        # duplicate marker.
        self.assertEqual(autocheck_plan_tasks(self.root, "fix-demo", "done"), 0)
        self.assertEqual(self._read(), once)
        self.assertEqual(once.count("vibe:plan_autochecked"), 1)

    def test_missing_plan_is_noop(self) -> None:
        self.assertEqual(
            autocheck_plan_tasks(self.root, "no-such-spec", "done"), 0
        )

    def test_unreadable_plan_is_noop_not_crash(self) -> None:
        self.plan_file.chmod(0o000)
        self.addCleanup(self.plan_file.chmod, 0o644)
        # Running as root would ignore 0o000; only assert when the open
        # actually fails.
        try:
            with open(self.plan_file, encoding="utf-8") as handle:
                handle.read()
        except OSError:
            self.assertEqual(
                autocheck_plan_tasks(self.root, "fix-demo", "done"), 0
            )

    def test_vibe_no_autockeck_escape_hatch(self) -> None:
        os.environ["VIBE_NO_AUTOCHECK"] = "1"
        before = self._read()
        self.assertEqual(autocheck_plan_tasks(self.root, "fix-demo", "done"), 0)
        self.assertEqual(self._read(), before)

    def test_no_plan_dir_at_all(self) -> None:
        import tempfile as _tf
        with _tf.TemporaryDirectory() as empty_root:
            self.assertEqual(
                autocheck_plan_tasks(empty_root, "fix-demo", "done"), 0
            )


class WiringTests(unittest.TestCase):
    """接线检查：闸门必须真的被调用，且 --force 必须跳过。"""

    SOURCE = (SCRIPTS_DIR / "set_status.py").read_text(encoding="utf-8")

    def test_advance_flow_calls_autocheck(self) -> None:
        self.assertIn("autocheck_plan_tasks(project_root, spec_name, new_status)",
                      self.SOURCE)

    def test_autocheck_skipped_under_force(self) -> None:
        # The call site must sit behind a `if not force:` guard.
        idx = self.SOURCE.index("autocheck_plan_tasks(project_root")
        guard = self.SOURCE[:idx].rstrip()
        self.assertTrue(
            guard.endswith("if not force:"),
            "autocheck_plan_tasks call must be guarded by `if not force:`",
        )


if __name__ == "__main__":
    unittest.main()
