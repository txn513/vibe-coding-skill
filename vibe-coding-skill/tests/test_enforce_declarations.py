#!/usr/bin/env python3
"""ENFORCE 声明必须真的会在扩展里执行。

2026-12-04 实测的失效模式：SKILL.md 声明 `action=block_unverified_call_sites`
（"没查不能 commit"），扩展里写的是 `rule.action === "check_call_sites"`
（只 notify warning）。name 不匹配 → **分支永不执行**，规范读起来是硬拦，
实际连 warning 都没有。同日共 19/42 条处于这种状态。

这个测试守的是「不许再新增」——存量清单在 KNOWN_DEAD 里，逐条要人决定
「补实现」还是「改声明强度」，机器判不出某条规则的真实意图。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import check_enforce_declarations as ced  # noqa: E402

SKILL_ROOT = Path(__file__).resolve().parent.parent


class EnforceDeclarationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.declared, self.implemented, self.generic = ced.collect(SKILL_ROOT)
        self.handled = self.implemented | {
            (rid, act) for rid, act in self.declared if act in self.generic
        }

    def test_declarations_are_found(self) -> None:
        # 解析器失效（比如 SKILL.md 改了注释格式）会让下面两条静默通过
        self.assertGreater(len(self.declared), 30, "ENFORCE 声明解析不到，检查正则")

    def test_no_new_dead_declarations(self) -> None:
        dead = {pair for pair in self.declared - self.handled}
        new_dead = sorted(dead - ced.KNOWN_DEAD)
        self.assertEqual(
            [], new_dead,
            "新增了「声明了但扩展不会执行」的规则。修法二选一：\n"
            "  (a) 在 vibe-enforcer.ts 补 `rule.action === \"<action>\"` 分支\n"
            "  (b) 改 SKILL.md 的 action 名/强度，与真实行为一致\n"
            "不要往 KNOWN_DEAD 里加条目 —— 那是存量清单，不是豁免通道。",
        )

    def test_action_only_handlers_count_as_implemented(self) -> None:
        """按 action 通用分发（不钉 id）也必须算已实现。

        `inject_prompt` 对所有规则一视同仁，只按 id 匹配会把 IC6 误报成死声明。
        """
        self.assertIn("inject_prompt", self.generic, "通用分支识别失效")

    def test_baseline_does_not_rot(self) -> None:
        """存量清单里的条目若已修复，应删掉 —— 否则清单越滚越大没人看。"""
        dead = self.declared - self.handled
        fixed = sorted(ced.KNOWN_DEAD - dead)
        self.assertEqual(
            [], fixed,
            f"这些已修复，请从 KNOWN_DEAD 删除: {fixed}",
        )


if __name__ == "__main__":
    unittest.main()
