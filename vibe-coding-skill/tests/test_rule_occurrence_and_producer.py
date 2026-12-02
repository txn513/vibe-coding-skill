"""守卫两条 2026-12-02 落地的规则（89f + R-D-324）。

## 为什么需要

两条规则各自对应一类**测试/AC 长得对、但护错地方**的失效，且都是靠反向探针或
独立评审才发现的（测试本身全绿）。删掉规则文本 = 这两类失效重新无声通过，
所以至少要有文本级守卫。

## 为什么这些测试有牙

把 SKILL.md 里的 `### 89f.` 段或 `## Rule Skill-R-D-324` 段删掉 → 红。
弱断言（只查"出现过 89f"）不算——所以下面每条都断言**载荷短语**，而不是编号。
"""

import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
SKILL_MD = HERE.parent / "SKILL.md"


def _text() -> str:
    return SKILL_MD.read_text(encoding="utf-8")


def _section(heading_pattern: str) -> str:
    """Return the body of a heading up to the next heading of same-or-higher level."""
    text = _text()
    m = re.search(heading_pattern, text)
    assert m, f"找不到段落: {heading_pattern}"
    start = m.end()
    nxt = re.search(r"\n#{2,3} ", text[start:])
    return text[start:start + nxt.start()] if nxt else text[start:]


class TestOccurrenceCoverageRule:
    """89f: 同一模式出现 N 次必须断言 N 次。"""

    def test_89f_section_exists(self):
        body = _section(r"\n### 89f\. ")
        assert "N times" in body

    def test_89f_bans_any_occurrence_forms(self):
        body = _section(r"\n### 89f\. ")
        for banned in ('assert "X" in src', "count(...) >= 1", "any match wins"):
            assert banned in body, f"缺少被禁写法的说明: {banned}"

    def test_89f_requires_expected_count(self):
        body = _section(r"\n### 89f\. ")
        assert "expected count" in body
        assert "each occurrence" in body

    def test_89f_cites_both_field_failures(self):
        body = _section(r"\n### 89f\. ")
        assert "_post_bytes" in body
        assert "retry" in body  # 正则跨到重试循环那处 break

    def test_89f_states_known_limits(self):
        body = _section(r"\n### 89f\. ")
        assert "Known limits" in body
        assert "wrong PLACE" in body or "wrong place" in body


class TestProducerCheckRule:
    """R-D-324: 给消费者供数前必须证明它的输入有生产者。"""

    def test_324_section_exists(self):
        body = _section(r"\n## Rule Skill-R-D-324: ")
        assert body.strip()

    def test_324_requires_all_three_checks(self):
        body = _section(r"\n## Rule Skill-R-D-324: ")
        for needle in ("Does Y exist?", "Is Y reachable?", "write the position Y reads"):
            assert needle in body, f"缺少核对项: {needle}"

    def test_324_declares_ac_void_when_no_writer(self):
        body = _section(r"\n## Rule Skill-R-D-324: ")
        assert "the AC is void" in body
        assert "0 hits" in body

    def test_324_cites_field_case(self):
        body = _section(r"\n## Rule Skill-R-D-324: ")
        assert "_showWarnTip" in body
        assert "bookmark-warn" in body

    def test_324_separates_from_dead_code_cleanup(self):
        body = _section(r"\n## Rule Skill-R-D-324: ")
        assert "dead-code cleanup" in body
        assert "Known limits" in body

    def test_324_mirror_rule_stated(self):
        body = _section(r"\n## Rule Skill-R-D-324: ")
        assert "Mirror rule" in body


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([__file__, "-v"]))
