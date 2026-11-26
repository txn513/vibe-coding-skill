"""生成规则索引：从 SKILL.md 自动抽取所有 `## Rule R-D-xx: <title>`。

## 解决的机制问题（用户 2026-11-26）

「以后如果有新增的规范，能不能自动加入到这个规则里面？新项目安装也能读到，
而不用每次增加新的规范还要重新改造。」

现状：新增一条 Rule → 只有 SKILL.md 有 → 新项目不读 → 要手工往
`templates/agents-phase-gates.md` 加摘要段（Skill-R-D-89 就是这么手工加的）。

改成：模板里放 `{{RULES_INDEX}}` 占位符，`vibe init` / `vibe upgrade-agents` 时
**从 SKILL.md 实时抽取**生成 → 新增规则自动进索引，零手工。

## 为什么用「标题」而不是手写摘要

手写摘要要给 21 条各写一句，且新增规则时**还要记得写**——又回到「靠记性」。
标题是规则的天然元数据（写规则时必然有），零维护。
标题偏长没关系：索引的用途是**让人知道有这条规则 + 编号可 grep**，不是替代正文。
"""
from __future__ import annotations

import re

HEADING_RE = re.compile(r"^## Rule ((?:Skill-)?R-D-\d+[a-z]?):\s*(.+)$", re.MULTILINE)


def extract_rules(skill_md: str) -> list[tuple[str, str]]:
    """[(rule_id, title), ...] —— 按文档顺序，去重（同号只留第一次）。"""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in HEADING_RE.finditer(skill_md):
        rid, title = m.group(1), m.group(2).strip()
        if rid in seen:
            continue
        seen.add(rid)
        out.append((rid, title))
    return out


def build_index(skill_md: str) -> str:
    """生成 markdown 表格。空规则列表 → 明确说明（不静默返回空表）。"""
    rules = extract_rules(skill_md)
    if not rules:
        return "> ⚠️ 未能从 SKILL.md 抽取到任何规则（正则或文件结构可能变了）—— 请检查 `gen_rules_index.py`。"

    lines = [
        f"本 Skill 共 **{len(rules)} 条** Rule。下表由 `scripts/gen_rules_index.py` "
        "**从 SKILL.md 自动生成**（新增规则无需改模板）。",
        "",
        "> ⚠️ **编号自带 `Skill-` 前缀（定义在 SKILL.md 标题），与项目规则表是两个独立体系**：",
        "> skill 规则跨项目通用，项目规则（`.agents/rules/`）只服务本项目，",
        "> 两者各自独立递增 → 裸编号会撞车（实测 5 处，如裸 `R-D-88` 在两边指不同规则）。",
        "> 看到 `Skill-R-D-xx` = 查 SKILL.md；看到 `R-D-xx` = 查本项目 `.agents/rules/`。",
        "",
        "| Skill 规则 | 标题 |",
        "|---|---|",
    ]
    for rid, title in rules:
        lines.append(f"| `{rid}` | {title} |")
    lines.append("")
    lines.append(
        "> 需要正文时：`grep -A 40 \"^## Rule Skill-R-D-xx:\" <skill>/SKILL.md`"
        "（SKILL.md 标题与索引同号；或直接问 Agent「按 Skill-R-D-xx 做」）。"
    )
    return "\n".join(lines)


if __name__ == "__main__":
    import pathlib
    import sys

    skill = pathlib.Path(__file__).resolve().parents[1] / "SKILL.md"
    if not skill.exists():
        print(f"❌ 找不到 {skill}")
        sys.exit(1)
    rules = extract_rules(skill.read_text(encoding="utf-8"))
    print(f"✅ 抽取到 {len(rules)} 条规则")
    for rid, title in rules[:3]:
        print(f"   {rid}: {title[:60]}")
    print("   ...")
    print()
    print(build_index(skill.read_text(encoding="utf-8"))[:400])
