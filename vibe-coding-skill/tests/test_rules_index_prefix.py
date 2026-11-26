"""方案 A 的回归测试：规则索引必须带 Skill- 前缀 + 与项目规则表不撞号。

## 为什么需要

2026-11-26 实测：`{{RULES_INDEX}}` 渲染后，AGENTS.md 里 5 个号两义
（Skill-R-D-59/75/79/88/89，其中 75/88/89 是真冲突）。

修法是生成时加 `Skill-` 前缀。这个测试守住三件事：
  1. 索引表的编号列必须带 `Skill-` 前缀
  2. 必须含「与项目规则表独立」的说明
  3. SKILL.md 内部的标题仍是裸号（不改，否则 21 个标题全动）

## 为什么这些测试有牙

把 `lines.append(f"| `Skill-{rid}` | ...")` 改回 `f"| `{rid}` |"` → 红
"""
import pathlib
import sys

import pytest

_HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "scripts"))

import gen_rules_index as g  # noqa: E402


def _skill_md() -> str:
    return (_HERE.parent / "SKILL.md").read_text(encoding="utf-8")


def test_index_rows_have_skill_prefix():
    """每一行的编号列都必须是 `Skill-R-D-xx`。"""
    idx = g.build_index(_skill_md())
    rows = [ln for ln in idx.splitlines() if ln.startswith("| `")]
    assert rows, "索引表没有任何数据行（抽取规则失败？）"
    bad = [r for r in rows if "| `Skill-R-D-" not in r]
    assert not bad, f"以下行缺 Skill- 前缀：\n" + "\n".join(bad[:5])


def test_index_explains_two_namespaces():
    """必须含「与项目规则表独立」的说明，否则读者不知道为何有前缀。"""
    idx = g.build_index(_skill_md())
    assert "两个独立体系" in idx or "与项目规则表" in idx
    assert "Skill-R-D-xx" in idx, "没告诉读者前缀怎么用"


def test_bare_number_does_not_appear_as_row():
    """裸号不能出现在表格的编号列（防回退）。"""
    idx = g.build_index(_skill_md())
    # 表格行形如 `| `Skill-R-D-59` |` 就是回退了
    import re
    bare = re.findall(r"^\| `(R-D-\d+[a-z]?)` \|", idx, re.M)
    assert not bare, f"表格里仍有裸号：{bare[:5]}"


def test_skill_md_headings_carry_prefix():
    """SKILL.md 标题自带 `Skill-` 前缀（路径 1：前缀只在一处）。

    2026-11-26 从方案 A（生成器加前缀）升级到路径 1（标题自带前缀）：
    前缀逻辑从两处收敛到一处 —— SKILL.md 是唯一真相源，生成器直接读。
    """
    headings = g.extract_rules(_skill_md())
    assert headings, "抽不到规则"
    bad = [rid for rid, _t in headings if not rid.startswith("Skill-")]
    assert not bad, f"以下标题缺 Skill- 前缀：{bad[:5]}"


def test_rule_count_matches():
    """索引条数 == SKILL.md 里的 Rule 条数（防漏抽）。"""
    md = _skill_md()
    idx = g.build_index(md)
    n_rows = len([ln for ln in idx.splitlines() if ln.startswith("| `Skill-")])
    n_headings = len(g.extract_rules(md))
    assert n_rows == n_headings, f"索引 {n_rows} 行 / 标题 {n_headings} 个"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
