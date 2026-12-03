"""AGENTS.md 瘦身契约：删模板原文，不删项目内容。

## 背景

2026-12-03 实测某项目：AGENTS.md 3,105 行 / 175,558 字符，`.agents/rules/` 467,747 字符，
模板要求「每轮动手前重读本文件」。其中绝大部分是**每个项目都一样的治理样板**，
同一批规则在 SKILL.md 和门禁里已各有一份。

模板改成了「入口 + 索引 + `vibe governance`」，存量迁移靠 `vibe agents-diet`。

## 这些测试在守什么

- `test_template_stays_small`：模板重新膨胀 → 红（否则下次 upgrade 把 175K 又灌回去）
- `test_verbatim_section_is_removable`：模板原文判不出来 → 红（迁移等于没做）
- `test_customized_section_is_kept`：判据太松、把项目自己的规则删了 → 红（这是最贵的错）
- `test_apply_only_removes_removable`：apply 误删其它章节 → 红
- `test_apply_is_idempotent`：第二次 apply 还能再删 → 说明判定不稳定
- `test_governance_keeps_the_lessons`：搬家时丢内容 → 红（治理正文是唯一副本）
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import agents_diet  # noqa: E402


def _section_block(name: str) -> str:
    """从治理正文里原样切出一节（含标题）。"""
    text = agents_diet.governance_text()
    lines, spans = agents_diet._section_spans(text)
    for heading, start, end in spans:
        if heading == name:
            return "".join(lines[start:end])
    raise AssertionError(f"治理正文里没有 `{name}`")


class TemplateSizeContractTests(unittest.TestCase):
    def test_template_stays_small(self) -> None:
        for name in ("agents.md", "agents-phase-gates.md"):
            with self.subTest(template=name):
                path = SKILL_DIR / "templates" / name
                text = path.read_text(encoding="utf-8")
                lines = text.count("\n") + 1
                self.assertLessEqual(
                    lines, 120,
                    f"{name} 涨到 {lines} 行 —— 模板又开始内联治理正文了",
                )
                self.assertLessEqual(
                    len(text), 9000,
                    f"{name} 涨到 {len(text)} 字符 —— 每轮上下文都会为它付费",
                )

    def test_governance_keeps_the_lessons(self) -> None:
        """搬家不能丢东西：几条真实事故教训必须还在。"""
        text = agents_diet.governance_text()
        for needle in (
            "blocked` 也算数",              # 2026-10-21 spec 状态门禁误判
            "mock 掉了**被测函数本身**",     # 89c
            "同秒还原会让 pyc 的 mtime 校验失效",  # 真实事故
            "禁止直接使用 `git commit`",
            "override_approver",
            "三道防线",
            "不可使用的逃逸路径",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)


class ScanClassificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, text: str) -> None:
        Path(self.root, "AGENTS.md").write_text(text, encoding="utf-8")

    def test_verbatim_section_is_removable(self) -> None:
        self._write(
            "# P\n\n## 技术栈\n\n- Python\n\n"
            + _section_block("阶段级约束")
            + "\n\n## 我的规则\n\n- 自定一条\n"
        )
        result = agents_diet.scan(self.root)
        self.assertEqual(
            [entry["heading"] for entry in result["removable"]], ["阶段级约束"]
        )
        self.assertIn("技术栈", result["kept"])
        self.assertIn("我的规则", result["kept"])

    def test_customized_section_is_kept(self) -> None:
        block = _section_block("全局约束").rstrip() + "\n- 本项目额外：不许直连生产库\n"
        self._write("# P\n\n" + block)
        result = agents_diet.scan(self.root)
        self.assertEqual(result["removable"], [])
        self.assertEqual([e["heading"] for e in result["customized"]], ["全局约束"])
        self.assertTrue(
            result["customized"][0]["unmatched"][0].startswith("- 本项目额外"),
            result["customized"][0]["unmatched"],
        )

    def test_non_governance_heading_is_never_removable(self) -> None:
        """标题不在搬走清单里 → 即使内容是模板原文也不动。"""
        self._write("# P\n\n## 当前状态\n\n- 当前阶段: 开发\n")
        result = agents_diet.scan(self.root)
        self.assertEqual(result["removable"], [])
        self.assertEqual(result["customized"], [])

    def test_missing_agents_md_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            agents_diet.scan(self.root)


class ApplyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.target = Path(self.root, "AGENTS.md")
        self.target.write_text(
            "# P\n\n## 技术栈\n\n- Python\n\n"
            + _section_block("阶段级约束")
            + "\n\n"
            + _section_block("三道防线").rstrip()
            + "\n- 本项目：hook 还检查 CHANGELOG\n\n"
            + "## 项目结构\n\n```\nsrc/\n```\n",
            encoding="utf-8",
        )
        self.before = self.target.read_text(encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_apply_only_removes_removable(self) -> None:
        result = agents_diet.scan(self.root)
        self.assertEqual(
            [entry["heading"] for entry in result["removable"]], ["阶段级约束"]
        )
        outcome = agents_diet.apply(self.root, result)
        after = self.target.read_text(encoding="utf-8")

        self.assertNotIn("## 阶段级约束", after)
        self.assertNotIn("Discovery（意图澄清）", after)
        # 项目内容一个字都不能少
        self.assertIn("## 技术栈", after)
        self.assertIn("## 项目结构", after)
        self.assertIn("- 本项目：hook 还检查 CHANGELOG", after)
        # 被改过的那节保留原样
        self.assertIn("## 三道防线", after)
        # 备份存在且等于原文（回退路径）
        self.assertTrue(Path(outcome["backup"]).is_file())
        self.assertEqual(Path(outcome["backup"]).read_text(encoding="utf-8"), self.before)
        self.assertLess(outcome["after_chars"], outcome["before_chars"])

    def test_apply_is_idempotent(self) -> None:
        result = agents_diet.scan(self.root)
        agents_diet.apply(self.root, result)
        second = agents_diet.scan(self.root)
        self.assertEqual(second["removable"], [], "第二次仍能删 → 判定不稳定")
        # 改过的那节本来就会一直被报为 customized —— 它不是待办，是「你自己负责」。
        self.assertEqual([e["heading"] for e in second["customized"]], ["三道防线"])


class GovernanceCliTests(unittest.TestCase):
    def test_keyword_prints_only_matching_sections(self) -> None:
        import io
        import contextlib

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            rc = agents_diet.print_governance(["测试有效性"])
        self.assertEqual(rc, 0)
        output = buffer.getvalue()
        self.assertIn("89c", output)
        self.assertNotIn("不可使用的逃逸路径", output)

    def test_unknown_keyword_lists_sections_and_fails(self) -> None:
        import io
        import contextlib

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            rc = agents_diet.print_governance(["不存在的章节"])
        self.assertEqual(rc, 1)
        self.assertIn("阶段级约束", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
