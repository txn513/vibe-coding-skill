#!/usr/bin/env python3
from __future__ import annotations
"""Upgrade project's AGENTS.md from template, preserving user content."""

import argparse
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
TEMPLATE_PATH = os.path.join(SKILL_DIR, "templates", "agents-phase-gates.md")


def _parse_sections(text: str) -> list[tuple[str, str]]:
    """Parse markdown into ordered ``(heading, content)`` pairs.

    A list is used instead of a dict so that section order is preserved and
    duplicate headings are not silently collapsed. The preamble before the
    first heading is keyed as ``__header__``.
    """
    sections: list[tuple[str, str]] = []
    current_heading = "__header__"
    current_lines: list[str] = []

    for line in text.splitlines(keepends=True):
        heading_match = re.match(r"^(#{2,3})\s+(.+)$", line)
        if heading_match:
            # Save previous section
            if current_lines:
                sections.append((current_heading, "".join(current_lines).rstrip("\n")))
            current_heading = heading_match.group(2).strip()
            current_lines = [line]
        else:
            current_lines.append(line)

    # Save last section
    if current_lines:
        sections.append((current_heading, "".join(current_lines).rstrip("\n")))

    return sections


def _display_heading(heading: str) -> str:
    return "文件头" if heading == "__header__" else heading


_HEADING_LINE_RE = re.compile(r"(?m)^(#{2,3})[ \t]+(.+?)[ \t]*$")


def find_duplicate_sections(text: str) -> list[tuple[str, list[int]]]:
    """Return ``(heading, [line, ...])`` for headings that appear 2+ times.

    2026-12-03: gemkeep's AGENTS.md picked up a **second copy** of
    `技术栈 / 项目结构 / 编码约定 / 架构约束 / 安全要求 / 不让 Agent 做的事 /
    当前状态` plus `场景触发表` in commit 900dd71c6 (2026-11-26) — a hand edit
    that inserted 186 lines and deleted nothing. Nothing noticed: the file grew
    by ~5K chars and every review round afterwards paid for the duplicated half.

    Detection only. The duplicate is never removed here, because the two copies
    can legitimately differ (in that repo they do: 5,336 vs 5,098 chars) and
    picking one is a content decision, not a mechanical one.
    """
    seen: dict[str, list[int]] = {}
    for match in _HEADING_LINE_RE.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        seen.setdefault(match.group(2), []).append(line)
    return [(heading, lines) for heading, lines in seen.items() if len(lines) > 1]


def _join_sections(sections: list[tuple[str, str]], trailing_newline: bool) -> str:
    text = "\n\n".join(content for _, content in sections)
    if trailing_newline:
        text += "\n"
    return text


def _insertion_index(
    result: list[tuple[str, str]], heading: str, template_rank: dict[str, int]
) -> int:
    """Return where a missing template section should be inserted.

    Places it immediately after the last already-present section that precedes
    it in template order, so a new governance section lands next to its
    neighbours instead of being appended after unrelated user content.
    """
    target = template_rank[heading]
    position = 0
    for index, (existing_heading, _) in enumerate(result):
        rank = template_rank.get(existing_heading)
        if rank is not None and rank < target:
            position = index + 1
    return position


def _is_placeholder_content(text: str) -> bool:
    """Return True if section content is still mostly template placeholders."""
    lines = [l for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]
    if not lines:
        return True
    placeholder_count = sum(
        1 for l in lines
        if re.search(r"\{\{[^}]+\}\}|（请|待确认|待填写|TODO|FIXME", l)
    )
    return placeholder_count > len(lines) * 0.5


def merge_agents(existing_text: str, template_text: str) -> tuple[str, list[str]]:
    """Merge existing AGENTS.md with template, preserving user content.

    Strategy (order-preserving, idempotent):
    - Existing sections keep their original position and content.
    - Existing section that is placeholder-only -> replaced by template content.
    - Template section missing from existing -> inserted near its template
      neighbours.
    - Existing sections the template does not know about -> left untouched.

    When nothing needs to change the original text is returned byte-for-byte,
    so a no-op upgrade never rewrites the file (no reorder churn).
    """
    existing_sections = _parse_sections(existing_text)
    template_sections = _parse_sections(template_text)

    template_content = {heading: content for heading, content in template_sections}
    template_rank: dict[str, int] = {}
    for index, (heading, _) in enumerate(template_sections):
        template_rank.setdefault(heading, index)
    existing_headings = {heading for heading, _ in existing_sections}

    changes: list[str] = []
    result: list[tuple[str, str]] = []
    replaced = False

    # Pass 1: keep the existing file's order; only swap placeholder-only sections.
    for heading, content in existing_sections:
        tmpl_content = template_content.get(heading)
        if (
            tmpl_content is not None
            and _is_placeholder_content(content)
            and not _is_placeholder_content(tmpl_content)
        ):
            result.append((heading, tmpl_content))
            replaced = True
            changes.append(f"替换: {_display_heading(heading)} (原内容仍是占位符)")
        else:
            result.append((heading, content))
            if tmpl_content is not None:
                changes.append(f"保留: {_display_heading(heading)}")
            else:
                changes.append(f"保留自定义: {_display_heading(heading)}")

    # Pass 2: insert template sections that the existing file is missing.
    inserted = False
    for heading, tmpl_content in template_sections:
        if heading in existing_headings:
            continue
        position = _insertion_index(result, heading, template_rank)
        result.insert(position, (heading, tmpl_content))
        inserted = True
        changes.append(f"新增: {_display_heading(heading)}")

    if not replaced and not inserted:
        # Nothing changed: return the original text byte-for-byte (no churn).
        return existing_text, changes

    return _join_sections(result, existing_text.endswith("\n")), changes

def _inject_mandatory_section(existing_text: str, template_text: str) -> tuple[str, list[str]]:
    """Inject AGENT-MANDATORY section if missing from existing AGENTS.md.

    Extracts the Session Recovery section (marked by AGENT-MANDATORY comment)
    from templates/agents.md and prepends it to the existing AGENTS.md if not present.
    Returns (modified_text, changes).
    """
    changes = []

    if "<!-- AGENT-MANDATORY" in existing_text:
        return existing_text, changes

    # Read the section from templates/agents.md (not agents-phase-gates.md)
    import os
    skill_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    agents_md_path = os.path.join(skill_dir, "templates", "agents.md")

    try:
        with open(agents_md_path, encoding="utf-8") as f:
            agents_md_text = f.read()
    except OSError:
        changes.append("无法读取 templates/agents.md")
        return existing_text, changes

    marker_idx = agents_md_text.find("<!-- AGENT-MANDATORY")
    if marker_idx == -1:
        changes.append("模板中未找到 AGENT-MANDATORY 标记")
        return existing_text, changes

    section_lines = []
    for i, line in enumerate(agents_md_text[marker_idx:].splitlines()):
        if i == 0:
            section_lines.append(line)
            continue
        if line.startswith("##") and "Session" not in line:
            break
        if line.startswith("###"):
            break
        section_lines.append(line)

    if not section_lines:
        changes.append("模板中未找到 Session 恢复节")
        return existing_text, changes

    mandatory_block = "\n".join(section_lines).rstrip() + "\n\n"

    existing_lines = existing_text.splitlines(keepends=True)
    result = existing_lines[0] + "\n" + mandatory_block + "".join(existing_lines[1:])

    changes.append("新增: AGENT-MANDATORY Session 恢复节 (老项目 retrofit)")
    return result, changes





_MANAGED_RE = re.compile(
    r"<!-- vibe:managed:([\w-]+):start -->\n.*?\n<!-- vibe:managed:\1:end -->",
    re.DOTALL,
)


def _managed_insert_point(text: str) -> int:
    """Where to insert a missing managed block.

    Order of preference: after YAML front matter, else after the leading H1
    title, else the top. Inserting before the project's own title reads wrong
    ("铁律" above the project name) and, for a file starting with `---`, would
    break the front matter entirely.
    """
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            next_line = text.find("\n", end + 4)
            return len(text) if next_line == -1 else next_line + 1
    if text.startswith("# "):
        next_line = text.find("\n", 2)
        if next_line != -1:
            return next_line + 1
    return 0


def sync_managed_blocks(existing_text: str, template_text: str) -> tuple[str, list[str]]:
    """Rewrite each `<!-- vibe:managed:<id>:... -->` block to match the template.

    2026-12-03: the iron-law section only exists in templates/agents.md, while
    this upgrader renders from agents-phase-gates.md — so a rule added to the
    template reached NEW projects and never existing ones. Same class as the
    rules-index bug fixed 2026-11-26, and it uses the same answer: the section
    is marked as skill-managed and regenerated in place.

    Safety rules (each has a test):
      · replace only when BOTH markers are present exactly once, in order —
        a half-deleted block would otherwise swallow the rest of the file;
      · never touch anything outside the markers (string splice, so untouched
        bytes stay byte-identical — no line-ending churn);
      · missing block is INSERTED (after front matter), never merged by guess;
      · idempotent: a second run reports no change.
    """
    changes: list[str] = []
    for match in _MANAGED_RE.finditer(template_text):
        block_id = match.group(1)
        block = match.group(0)
        start_tag = f"<!-- vibe:managed:{block_id}:start -->"
        end_tag = f"<!-- vibe:managed:{block_id}:end -->"
        starts = existing_text.count(start_tag)
        ends = existing_text.count(end_tag)
        if starts == 1 and ends == 1:
            span_start = existing_text.index(start_tag)
            span_end = existing_text.index(end_tag, span_start) + len(end_tag)
            if existing_text[span_start:span_end] == block:
                continue                # already current — idempotent
            existing_text = existing_text[:span_start] + block + existing_text[span_end:]
            changes.append(f"托管段: {block_id}（按模板重写）")
        elif starts or ends:
            # Half-present markers: refuse to guess. Rewriting here would delete
            # everything between a stray start tag and end-of-file.
            changes.append(f"托管段: {block_id} 标记不完整（start={starts} end={ends}），已跳过")
        else:
            at = _managed_insert_point(existing_text)
            existing_text = existing_text[:at] + block + "\n\n" + existing_text[at:]
            changes.append(f"托管段: {block_id}（缺失，已插入）")
    return existing_text, changes


def upgrade_agents(project_root: str, dry_run: bool = False) -> int:
    """Upgrade AGENTS.md from template. Returns exit code."""
    agents_path = os.path.join(project_root, "AGENTS.md")

    if not os.path.exists(agents_path):
        print(f"❌ AGENTS.md 不存在: {agents_path}")
        print("   先运行 `vibe init` 初始化项目")
        return 1

    if not os.path.exists(TEMPLATE_PATH):
        print(f"❌ 模板不存在: {TEMPLATE_PATH}")
        return 1

    with open(agents_path, encoding="utf-8") as f:
        existing = f.read()

    with open(TEMPLATE_PATH, encoding="utf-8") as f:
        template = f.read()

    merged, changes = merge_agents(existing, template)

    # 规则索引（自动生成）—— 两件事都要做：
    #
    # ① 占位符还在（首次渲染 / 模板刚升级）→ 替换 `{{RULES_INDEX}}`
    # ② 占位符已不在（存量项目渲染过一次）→ **按特征找到旧索引段整段替换**
    #
    # ② 是 2026-11-26 修的第二个 bug：`merge_agents` 逐段合并时保留 existing，
    # 所以第一次渲染后占位符就没了 → 后续新增 skill 规则**永远不会同步**进
    # 存量项目的 AGENTS.md。实测：SKILL.md 已 22 条，本项目索引仍写「21 条」。
    try:
        from gen_rules_index import build_index

        skill_md = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "SKILL.md"
        )
        with open(skill_md, encoding="utf-8") as _f:
            new_index = build_index(_f.read())

        if "{{RULES_INDEX}}" in merged:
            merged = merged.replace("{{RULES_INDEX}}", new_index)
            changes.append("渲染: 规则索引（{{RULES_INDEX}} 从 SKILL.md 生成）")
        else:
            # ② 找已渲染的索引段并整段替换
            import re as _re

            # 起始：`本 Skill 共 **N 条** Rule。`（gen_rules_index 的固定开头）
            m = _re.search(r"^本 Skill 共 \*\*\d+ 条\*\* Rule。", merged, _re.M)
            if m:
                start = m.start()
                # 结束：下一个 `## ` 标题（索引段本身不含 ## 标题）
                nxt = _re.search(r"^## ", merged[start:], _re.M)
                end = start + nxt.start() if nxt else len(merged)
                old_block = merged[start:end]
                if old_block.rstrip() != new_index.rstrip():
                    merged = merged[:start] + new_index + "\n\n" + merged[end:].lstrip("\n")
                    changes.append("刷新: 规则索引（存量项目按段替换）")
    except Exception as _exc:  # noqa: BLE001
        if "{{RULES_INDEX}}" in merged:
            merged = merged.replace(
                "{{RULES_INDEX}}",
                f"> ⚠️ 规则索引渲染失败：{_exc}（请检查 Skill 安装完整性）",
            )
            changes.append(f"警告: 规则索引渲染失败（{_exc}）")

    # Retrofit: inject AGENT-MANDATORY Session Recovery section if missing (2026-07-14)
    merged, mandatory_changes = _inject_mandatory_section(merged, template)
    changes += mandatory_changes

    # 2026-12-03: skill-managed blocks (e.g. the iron-law section) live in
    # templates/agents.md, which this function does NOT render from. Rewriting
    # them by marker is what lets a rule reach EXISTING projects at all.
    agents_template_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "templates", "agents.md",
    )
    if os.path.exists(agents_template_path):
        try:
            with open(agents_template_path, encoding="utf-8") as _tf:
                agents_template = _tf.read()
            merged, managed_changes = sync_managed_blocks(merged, agents_template)
            changes += managed_changes
        except OSError as _exc:
            changes.append(f"警告: 托管段同步失败（{_exc}）")

    # 2026-12-03: duplicate sections are reported here because this is the one
    # command that already reads both the file and the template — and because
    # the failure mode is invisible otherwise (see find_duplicate_sections).
    duplicates = find_duplicate_sections(merged)
    if duplicates:
        print("⚠️  检测到重复章节 —— 同一标题出现多次（review 材料包与实现提示词"
              "都会整段注入，重复即双倍上下文）：")
        for heading, lines in duplicates:
            where = ", ".join(f"L{n}" for n in lines)
            print(f"   - {heading}  ×{len(lines)}  （{where}）")
        print("   未自动删除：两份内容可能不同，保留哪一份属于内容决策。")

    if merged.strip() == existing.strip():
        print("✅ AGENTS.md 已是最新，无需更新")
        return 0

    print(f"📝 AGENTS.md 升级预览 ({len(changes)} 项变更):")
    for change in changes:
        prefix = change.split(":")[0]
        if "新增" in prefix:
            icon = "➕"
        elif "替换" in prefix:
            icon = "🔄"
        elif "自定义" in prefix:
            icon = "📌"
        else:
            icon = "✅"
        print(f"   {icon} {change}")

    if dry_run:
        print("\n(dry-run 模式，未写入)")
        return 0

    # Write merged content
    with open(agents_path, "w", encoding="utf-8") as f:
        f.write(merged)

    print(f"\n✅ AGENTS.md 已更新: {agents_path}")
    print("   请检查内容，特别是新增和替换的部分")
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Upgrade AGENTS.md from template")
    p.add_argument("project_root", help="Project root directory")
    p.add_argument("--dry-run", action="store_true", help="Preview changes without writing")
    args = p.parse_args()
    raise SystemExit(upgrade_agents(args.project_root, dry_run=args.dry_run))
