#!/usr/bin/env python3
from __future__ import annotations
"""Record a requirements change (amendment) to a spec.

Creates an amendment record in .agents/specs/<name>-amendments.md
and appends a change note to the spec's amendment log section.

Usage:
    python3 spec_amend.py <project_root> <spec_name> "变更描述"
"""

import argparse
import os
import re
import shutil
from datetime import datetime, timezone

from common import atomic_write, set_spec_status, validate_artifact_name


def amend_spec(project_root: str, spec_name: str, description: str, apply: bool = False) -> str | None:
    # Rule 66: Session-state check at mutating command entry.
    from project_status import _check_session_state
    _check_session_state(project_root, threshold_minutes=5)

    spec_name = validate_artifact_name(spec_name, "规格名称")
    description = " ".join(description.split()).replace("|", r"\|")
    if not description:
        raise ValueError("变更描述不能为空")
    spec_file = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
    if not os.path.exists(spec_file):
        print(f"❌ 规格不存在: {spec_name}")
        return None

    # Destructive-operation warning (Rule 19 + Rule 7 + Rule 47)
    with open(spec_file, encoding="utf-8") as f:
        current_spec = f.read()
    status_match = re.search(r">\s*状态:\s*(\S+)", current_spec)
    current_status = status_match.group(1) if status_match else "draft"
    is_destructive = current_status not in {"draft", "cancelled"}

    if is_destructive:
        print("📋 Dry-run — 以下变更将被执行（加 --apply 实际执行）:")
        print(f"   - 重置状态: {current_status} → draft（Rule 19）")
        print("   - 归档现有 review/evidence 到 .agents/archive/<spec>/<timestamp>/（Rule 7）")
        print("   - bump Prompt version N → N+1（Rule 47）")
        print("   - 现有 review-decision 结论将被作废（digest mismatch）")
        print("   如果只是修格式/标签，考虑直接编辑 spec 而不用 amend。")
    else:
        print("📋 Dry-run — 以下变更将被执行（加 --apply 实际执行）:")
        print("   - 追加变更记录表格")
        print("   - bump Prompt version N → N+1（Rule 47）")
        print("   - 重置风险确认为 pending")
        # 2026-11-30 实测：非破坏性 amend **同样会归档** evidence/plans/prompts
        # （归档段在函数级、无 if 包裹）。原文案只列了 3 项 → 用户以为 evidence 会留着。
        print("   - 归档现有 evidence / plans / prompts 到 .agents/archive/<spec>/<timestamp>/")
        print("     （⚠️ 非破坏性 amend 也归档，只是不重置状态）")
        print("   如果只是想改措辞并保留 evidence，改用：直接编辑 spec + vibe digest-cascade")

    if not apply:
        print()
        print("💡 加 --apply 实际执行。")
        print("<!-- vibe:amend_dry_run: preview_only -->")
        return None

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    now_short = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")

    # 1. Create/append to amendment log file
    amend_file = os.path.join(project_root, ".agents", "specs", f"{spec_name}-amendments.md")
    amend_entry = f"""### 变更 {now_short}

- **时间**: {now}
- **描述**: {description}
- **影响**: （请补充此变更影响了哪些验收标准、约束或涉及范围）

---
"""
    if os.path.exists(amend_file):
        with open(amend_file) as f:
            existing = f.read()
        new_content = existing.rstrip() + "\n\n" + amend_entry
    else:
        new_content = f"""# {spec_name} — 变更记录

> 规格文件: {spec_name}.md

{amend_entry}
"""

    atomic_write(amend_file, new_content)

    # 2. Append amendment note to spec file
    with open(spec_file) as f:
        spec = f.read()
    status_match = re.search(r">\s*状态:\s*(\S+)", spec)
    previous_status = status_match.group(1) if status_match else "draft"

    amend_note = f"""
---

## 变更记录

| 时间 | 描述 |
|------|------|
| {now} | {description} |
"""

    if "## 变更记录" in spec:
        table_header = "|------|------|"
        row = f"\n| {now} | {description} |"
        header_index = spec.find(table_header, spec.find("## 变更记录"))
        if header_index == -1:
            spec = spec.rstrip() + f"\n\n| {now} | {description} |\n"
        else:
            insert_at = spec.find("\n", header_index)
            spec = spec[:insert_at] + row + spec[insert_at:]
    else:
        spec = spec.rstrip() + "\n" + amend_note

    spec = set_spec_status(spec, "draft", now)

    risk_confirmation = re.search(
        r"^>\s*风险确认:\s*\S+.*$", spec, re.MULTILINE
    )
    if risk_confirmation:
        spec = (
            spec[:risk_confirmation.start()]
            + "> 风险确认: pending"
            + spec[risk_confirmation.end():]
        )
    else:
        risk_line = re.search(r"^>\s*风险:.*$", spec, re.MULTILINE)
        insert_at = risk_line.end() if risk_line else 0
        spec = spec[:insert_at] + "\n> 风险确认: pending" + spec[insert_at:]

    # Bump Prompt version on amendment (Rule 47).
    prompt_version_match = re.search(r"^>\s*Prompt version:\s*(\d+)\s*$", spec, re.MULTILINE)
    if prompt_version_match:
        new_version = int(prompt_version_match.group(1)) + 1
        spec = (
            spec[:prompt_version_match.start()]
            + f"> Prompt version: {new_version}"
            + spec[prompt_version_match.end():]
        )
    else:
        # No Prompt version line — append one so amended specs carry it forward.
        risk_line = re.search(r"^>\s*风险确认:.*$", spec, re.MULTILINE)
        insert_at = (risk_line.end() + 1) if risk_line else 0
        spec = spec[:insert_at] + "> Prompt version: 2\n" + spec[insert_at:]

    atomic_write(spec_file, spec)

    # 2026-07-13g: Auto-refresh plan digest after spec amend (R-plan-auto-refresh).
    # When a spec is amended, its content digest changes. If a plan exists,
    # the plan header's spec digest becomes stale immediately. Refresh it
    # silently so doctor/next do not report false-positive stale-plan issues.
    # This is a best-effort advisory: if the plan does not exist or the
    # refresh fails, we log a warning and continue — we never block the amend.
    plan_file = os.path.join(project_root, ".agents", "plans", f"{spec_name}.md")
    if os.path.exists(plan_file):
        try:
            import subprocess as _subprocess
            vibe_py = os.path.join(os.path.dirname(__file__), "vibe.py")
            result = _subprocess.run(
                ["python3", vibe_py, "plan", project_root, spec_name, "--refresh-digest-only"],
                capture_output=True, text=True, timeout=30,
            )
            if result.returncode == 0:
                print(f"✅ plan digest 已自动刷新: {spec_name}")
            else:
                stderr = result.stderr.strip()[:200] if result.stderr else "unknown"
                print(f"⚠️  plan digest 刷新跳过 ({spec_name}): {stderr}")
        except Exception as e:
            print(f"⚠️  plan digest 刷新异常 ({spec_name}): {e}")
    else:
        print(f"ℹ️  无 plan 文件，跳过 digest 刷新: {spec_name}")

    # 2026-11-30: 删除原 C3 的 cascade 块。原因（实测 + AST 证实）：
    #   C3 的注释假设「non-destructive amend keeps review/evidence in place」，
    #   但归档段在**函数级、无 if 包裹**（L196 起），即**任何 amend 都会归档**
    #   evidence/reviews/plans/prompts。于是 cascade 刚把下游摘要刷成新 digest，
    #   下一刻这些文件就被 `shutil.move` 移进 archive/ —— cascade 是**无效功**，
    #   而且会让人误以为「摘要已对齐、无需重录」。
    #   真正需要 cascade 的场景是「**直接编辑 spec**（不走 amend）」，那由独立命令
    #   `vibe digest-cascade <root> <spec> --apply` 负责，与 amend 无关。
    #   原测试 `test_digest_cascade.py::test_amend_wires_cascade_for_non_destructive`
    #   只 grep 源码字符串（不测行为），已换成同文件的行为用例
    #   `test_amend_does_not_cascade_because_it_archives`。
    #   （更正：这条注释初版写「无测试守护」是错的 —— 当时只 grep 了
    #    tests/test_workflow.py，漏了 tests/test_digest_cascade.py。）

    # Governance upgrade candidate 2026-07-13: warn about stale evidence digests.
    from common import print_evidence_digest_advisory
    print_evidence_digest_advisory(project_root, spec_name, strict=True)

    # Existing execution artifacts are based on the old requirements.
    archive_dir = os.path.join(
        project_root, ".agents", "archive", spec_name, now_short
    )
    archived = []
    for relative in (
        os.path.join("plans", f"{spec_name}.md"),
        os.path.join("prompts", f"{spec_name}.md"),
    ):
        source = os.path.join(project_root, ".agents", relative)
        if os.path.exists(source):
            os.makedirs(archive_dir, exist_ok=True)
            source_kind = os.path.basename(os.path.dirname(source))
            target = os.path.join(
                archive_dir, f"{source_kind}-{os.path.basename(source)}"
            )
            shutil.move(source, target)
            archived.append(target)

    reviews_dir = os.path.join(project_root, ".agents", "reviews")
    if os.path.exists(reviews_dir):
        review_pattern = re.compile(
            rf"^>\s*规格:\s*{re.escape(spec_name)}\s*\|",
            re.MULTILINE,
        )
        for filename in sorted(os.listdir(reviews_dir)):
            source = os.path.join(reviews_dir, filename)
            if not filename.endswith(".md") or not os.path.isfile(source):
                continue
            with open(source, encoding="utf-8") as handle:
                if not review_pattern.search(handle.read()):
                    continue
            os.makedirs(archive_dir, exist_ok=True)
            target = os.path.join(archive_dir, f"reviews-{filename}")
            shutil.move(source, target)
            archived.append(target)

    evidence_dir = os.path.join(project_root, ".agents", "evidence", spec_name)
    if os.path.exists(evidence_dir):
        os.makedirs(archive_dir, exist_ok=True)
        target = os.path.join(archive_dir, "evidence")
        shutil.move(evidence_dir, target)
        archived.append(target)

    print(f"✅ 变更已记录: {spec_name}")
    print(f"   变更日志: {amend_file}")
    print(f"   规格文件已追加变更记录表格")
    print(f"   状态已从 {previous_status} 重置为 draft")
    print("   风险确认已重置为 pending")
    if archived:
        print(f"   旧计划、提示词或审查记录已归档到: {archive_dir}")
    print()
    print("💡 请更新受影响的规格内容，并重新确认风险等级。")
    return amend_file


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Record a spec amendment")
    p.add_argument("project_root", help="Project root directory")
    p.add_argument("spec_name", help="Spec name")
    p.add_argument("description", help="Description of the change")
    p.add_argument("--apply", action="store_true", help="Actually execute the amend; default is dry-run preview")
    p.add_argument("--yes", action="store_true", help="Skip confirmation prompt (requires --apply)")
    args = p.parse_args()
    amend_spec(os.path.abspath(args.project_root), args.spec_name, args.description, apply=args.apply)
