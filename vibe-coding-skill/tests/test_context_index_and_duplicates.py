#!/usr/bin/env python3
"""Context embedding limits + duplicate-section detection (2026-12-03).

Measured before the change (gemkeep, 2026-12-03):
    AGENTS.md            3,105 行 / 175,558 字符
    .agents/rules/       38 文件 / 467,747 字符
Both `generate_review` 和 `generate_prompt` 把 AGENTS.md **原样**写进材料包，
所以每一轮评审、每一个任务都要重付一次这份成本。

Two failure modes have to stay distinguishable:

  · 静默截断 —— 材料包看着齐全，reviewer 却看不到后半部分
    （`_truncate_diff_by_file` 的 docstring 记着同一个教训）；
  · 重复注入 —— 同一份内容在文件里出现两次，成本翻倍且无人发现
    （commit 900dd71c6 手工贴了 186 行，没有工具报警）。

So: long files become index + excerpts + an explicit "not inlined" list,
short files stay byte-identical, and duplicates are reported but never
auto-deleted.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import upgrade_agents  # noqa: E402
from common import CONTEXT_MARKER, inline_or_index  # noqa: E402
from generate_review import generate_review  # noqa: E402


def _big_agents_md() -> str:
    """A file shaped like the measured one: a few review-relevant sections
    plus a lot of unrelated history."""
    parts = ["# 项目", ""]
    for i in range(12):
        parts += [
            f"## 附录 {i}：历史沿革",
            "",
            f"UNIQUE-APPENDIX-{i} " + ("背景叙述。" * 400),
            "",
        ]
    parts += [
        "## 安全要求",
        "",
        "SECURITY-RULE-MARKER 所有对外接口必须校验归属。",
        "",
        "### 子条款",
        "",
        "SECURITY-CHILD-MARKER 写操作需二次确认。",
        "",
        "## 编码约定",
        "",
        "CONVENTION-MARKER 不引入未使用的依赖。" + "细节。" * 900,
        "",
    ]
    return "\n".join(parts)


class InlineOrIndexTest(unittest.TestCase):
    def test_short_file_is_byte_identical(self) -> None:
        """小文件必须原样返回 —— 存量测试与轻量项目行为不变。"""
        text = "# p\n\n## 技术栈\n\nPython 3.13\n"
        self.assertEqual(inline_or_index(text, path="AGENTS.md"), text)

    def test_threshold_is_inclusive(self) -> None:
        text = "x" * 12000
        self.assertEqual(len(inline_or_index(text, path="AGENTS.md")), 12000)

    def test_long_file_is_indexed_not_truncated(self) -> None:
        text = _big_agents_md()
        out = inline_or_index(text, path="AGENTS.md")

        self.assertIn(CONTEXT_MARKER, out)
        # 索引给出可跳转的行号：每个 ## 标题都在表里
        for i in range(12):
            self.assertIn(f"## 附录 {i}：历史沿革".replace("## ", ""), out)
        self.assertIn("| 行 | 级别 | 章节 | 是否内联 |", out)
        # 审查相关章节被内联，未相关章节被显式列为"未内联"
        self.assertIn("SECURITY-RULE-MARKER", out)
        self.assertIn("SECURITY-CHILD-MARKER", out)
        self.assertIn("未内联", out)
        # 诚实信号：明确告诉 reviewer 这不是全文
        self.assertIn("未全文内联", out)
        self.assertIn("Read AGENTS.md", out)

    def test_long_file_is_much_smaller(self) -> None:
        text = _big_agents_md()
        out = inline_or_index(text, path="AGENTS.md")
        self.assertLess(len(out), len(text) / 2)
        self.assertGreater(len(out), 2000)  # 但也不是空壳

    def test_not_inlined_sections_are_listed_with_line_numbers(self) -> None:
        text = _big_agents_md()
        out = inline_or_index(text, path="AGENTS.md")
        appendix_lines = [
            i + 1 for i, line in enumerate(text.splitlines())
            if line.startswith("## 附录 0")
        ]
        self.assertTrue(appendix_lines)
        self.assertIn(f"L{appendix_lines[0]} `附录 0：历史沿革`", out)

    def test_oversized_relevant_section_is_marked_not_silent(self) -> None:
        text = "## 安全要求\n\n" + ("很长的规则。" * 3000)
        out = inline_or_index(text, path="AGENTS.md", section_limit=500)
        self.assertIn("本节省略", out)

    def test_file_without_headings_still_reports_omission(self) -> None:
        text = "没有标题的纯文本。" * 3000
        out = inline_or_index(text, path="AGENTS.md")
        self.assertIn(CONTEXT_MARKER, out)
        self.assertIn("未内联", out)

    def test_empty_text_is_returned_unchanged(self) -> None:
        self.assertEqual(inline_or_index("", path="AGENTS.md"), "")


class DuplicateSectionTest(unittest.TestCase):
    def test_detects_duplicated_h2(self) -> None:
        text = "# p\n\n## 技术栈\nA\n\n## 安全要求\nB\n\n## 技术栈\nC\n"
        dups = upgrade_agents.find_duplicate_sections(text)
        self.assertEqual(len(dups), 1)
        heading, lines = dups[0]
        self.assertEqual(heading, "技术栈")
        self.assertEqual(lines, [3, 9])

    def test_unique_headings_are_not_reported(self) -> None:
        text = "# p\n\n## 技术栈\nA\n\n## 安全要求\nB\n"
        self.assertEqual(upgrade_agents.find_duplicate_sections(text), [])

    def test_h3_duplicates_are_reported(self) -> None:
        text = "### §② 别背\nA\n\n### §② 别背\nB\n"
        dups = upgrade_agents.find_duplicate_sections(text)
        self.assertEqual(len(dups), 1)
        self.assertEqual(len(dups[0][1]), 2)

    def test_upgrade_warns_even_when_nothing_changes(self) -> None:
        """重复内容不影响 merge 结果，所以旧实现只说"已是最新"、从不报警。"""
        import contextlib
        import io

        template = "# 项目\n\n## 技术栈\n\nT\n"
        text = "# 项目\n\n## 技术栈\n\nA\n\n## 技术栈\n\nB\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AGENTS.md").write_text(text, encoding="utf-8")

            original = upgrade_agents.TEMPLATE_PATH
            with tempfile.TemporaryDirectory() as tmpl_dir:
                tmpl_path = Path(tmpl_dir) / "agents-phase-gates.md"
                tmpl_path.write_text(template, encoding="utf-8")
                upgrade_agents.TEMPLATE_PATH = str(tmpl_path)
                try:
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        upgrade_agents.upgrade_agents(str(root))
                finally:
                    upgrade_agents.TEMPLATE_PATH = original

        out = buf.getvalue()
        self.assertIn("检测到重复章节", out)
        self.assertIn("技术栈", out)


class GenerateReviewContextTest(unittest.TestCase):
    def test_large_agents_md_does_not_bloat_review(self) -> None:
        big = _big_agents_md()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AGENTS.md").write_text(big, encoding="utf-8")
            specs = root / ".agents" / "specs"
            specs.mkdir(parents=True)
            (specs / "demo.md").write_text("# demo\n\n- **AC1**: ok\n", encoding="utf-8")

            review_path = generate_review(str(root), "demo", "reviewer-x")
            self.assertIsNotNone(review_path)
            content = Path(review_path).read_text(encoding="utf-8")

        self.assertIn(CONTEXT_MARKER, content)
        self.assertIn("未全文内联", content)
        # 全文不再原样灌进去：最大的那段无关内容不应逐字出现 12 次
        self.assertLess(content.count("UNIQUE-APPENDIX-"), 12)
        self.assertIn("SECURITY-RULE-MARKER", content)

    def test_small_agents_md_is_embedded_verbatim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AGENTS.md").write_text("# p\n\n## 技术栈\n\nPython\n", encoding="utf-8")
            specs = root / ".agents" / "specs"
            specs.mkdir(parents=True)
            (specs / "demo.md").write_text("# demo\n\n- **AC1**: ok\n", encoding="utf-8")

            review_path = generate_review(str(root), "demo", "reviewer-x")
            content = Path(review_path).read_text(encoding="utf-8")

        self.assertNotIn(CONTEXT_MARKER, content)
        self.assertIn("## 技术栈", content)


if __name__ == "__main__":
    unittest.main()
