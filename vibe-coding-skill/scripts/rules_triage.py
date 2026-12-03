#!/usr/bin/env python3
from __future__ import annotations
"""Rules triage: gate-bindable vs experience hints (audit C4, 2026-11-04).

H4: the rule corpus grows monotonically and agents are told to re-read
it every turn — but only a fraction is machine-enforced. This tool
classifies `.agents/rules/*.md` files into:

  gate-bindable  — the skill's scripts OR the project's own scripts
                   reference one of the rule IDs in the file, or the file
                   carries an `ENFORCE:` hook marker, or the file ships with
                   the skill itself (templates/rules/). These stay
                   front-and-centre. (2026-12-03: project scripts were missing;
                   a rule enforced by the project's own check_*.py was being
                   demoted to references/.)
  experience hint — nothing references it mechanically. These move to
                   `.agents/rules/references/` (on --apply) with an
                   INDEX.md, retrievable on demand instead of paid for
                   every turn.

Honest scope (R-D-190):
  - the unit is the FILE, not the individual R-D entry: a file mixing
    gate-bound and hint content is classified by its strongest binding
    and reported as `mixed` so the project can split it by hand;
  - "not machine-referenced" ≠ "not valuable" — hints are knowledge,
    just not gate fuel. The INDEX.md keeps them discoverable;
  - AGENTS.md-embedded rule sections are NOT rewritten (project prose,
    project call). The tool reports the R-D ids it found so the project
    can prune its own AGENTS.md with the same evidence.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_RULES = SCRIPT_DIR.parent / "templates" / "rules"

_ID_RE = re.compile(r"\bR-D-\d+\b|\bR\d{1,3}[a-z]?\b")
_ENFORCE_RE = re.compile(r"ENFORCE:\s*id=")
_REFERENCES_DIR = "references"


def _script_rule_ids(project_root: str | None = None) -> set[str]:
    """Rule IDs referenced by executable code: the skill's scripts AND the
    project's own scripts.

    2026-12-03: project scripts were not scanned, so a project rule enforced by
    the project's own gate (`check_*.py`, `*.sh`) looked unreferenced and was
    offered for demotion to rules/references/. Measured on one project: 3 of 12
    "experience hint" files were cited by project scripts — including
    `workflow-enforcement.md`, the file holding the "no spec, no code" rule.
    Scanning 233 scripts costs ~96 ms and only ever keeps MORE files in the hot
    set (over-keep is the safe direction; a wrong move is not).
    """
    ids: set[str] = set()
    for py in SCRIPT_DIR.glob("*.py"):
        try:
            text = py.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        ids.update(_ID_RE.findall(text))
    if project_root:
        scripts_dir = Path(project_root) / "scripts"
        if scripts_dir.is_dir():
            for pattern in ("**/*.py", "**/*.sh"):
                for src in scripts_dir.glob(pattern):
                    if not src.is_file():
                        continue
                    try:
                        text = src.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    ids.update(_ID_RE.findall(text))
    return ids


def inventory(project_root: str) -> dict:
    """Classify rule files. Returns {"keep": [...], "hints": [...],
    "mixed": [...], "ids_found": n, "ids_referenced": n}."""
    rules_dir = Path(project_root) / ".agents" / "rules"
    if not rules_dir.is_dir():
        raise FileNotFoundError(f"规则目录不存在: {rules_dir}")

    script_ids = _script_rule_ids(project_root)
    skill_files = {p.name for p in SKILL_RULES.glob("*.md")} if SKILL_RULES.is_dir() else set()

    keep, hints, mixed = [], [], []
    total_ids = 0
    referenced_ids = 0
    for path in sorted(rules_dir.glob("*.md")):
        if not path.is_file():
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        ids = set(_ID_RE.findall(content))
        total_ids += len(ids)
        referenced = ids & script_ids
        referenced_ids += len(referenced)
        has_enforce = bool(_ENFORCE_RE.search(content))
        is_skill_template = path.name in skill_files
        if referenced or has_enforce or is_skill_template:
            entry = {
                "file": path.name,
                "reason": (
                    "skill-template" if is_skill_template
                    else "enforce-hook" if has_enforce
                    else f"referenced({', '.join(sorted(referenced)[:3])})"
                ),
            }
            # a file also carrying unreferenced ids is mixed content
            unreferenced = ids - referenced
            if unreferenced and (referenced or has_enforce):
                entry["unreferenced_ids"] = len(unreferenced)
                mixed.append(entry)
            else:
                keep.append(entry)
        else:
            hints.append({
                "file": path.name,
                "ids": len(ids),
            })

    return {
        "keep": keep,
        "mixed": mixed,
        "hints": hints,
        "ids_found": total_ids,
        "ids_referenced": referenced_ids,
    }


def apply_triage(project_root: str) -> dict:
    """Move hint files to rules/references/ and write INDEX.md."""
    inv = inventory(project_root)
    rules_dir = Path(project_root) / ".agents" / "rules"
    ref_dir = rules_dir / _REFERENCES_DIR
    ref_dir.mkdir(exist_ok=True)

    moved = []
    for hint in inv["hints"]:
        src = rules_dir / hint["file"]
        dst = ref_dir / hint["file"]
        if src.exists():
            src.rename(dst)
            moved.append(hint["file"])

    index_lines = [
        "# Rules References Index",
        "",
        f"> 由 vibe rules-triage 生成于 {datetime.now(timezone.utc).isoformat()}",
        "> 经验提示规则：不参与门禁，按需检索。判定依据见 scripts/rules_triage.py。",
        "",
    ]
    for name in sorted(moved):
        index_lines.append(f"- [{name}]({name})")
    (ref_dir / "INDEX.md").write_text("\n".join(index_lines) + "\n", encoding="utf-8")
    return {**inv, "moved": moved, "index": str(ref_dir / "INDEX.md")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Classify rules: gate-bindable vs experience hints (C4)")
    parser.add_argument("project_root")
    parser.add_argument("--apply", action="store_true",
                        help="实际迁移经验提示文件；默认 dry-run 报告")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    if not args.apply:
        inv = inventory(args.project_root)
        if args.json:
            print(json.dumps(inv, ensure_ascii=False, indent=2))
            return 0
        print(
            f"📚 规则分诊: 保留 {len(inv['keep'])} / 混合 {len(inv['mixed'])} / "
            f"经验提示 {len(inv['hints'])} 个文件"
        )
        print(
            f"   规则 ID: 发现 {inv['ids_found']} 个，"
            f"脚本引用 {inv['ids_referenced']} 个（skill + 项目 scripts/）"
        )
        for e in inv["keep"]:
            print(f"   ✅ {e['file']} ({e['reason']})")
        for e in inv["mixed"]:
            print(f"   🔀 {e['file']} (门禁绑定但含 {e.get('unreferenced_ids', 0)} 个未引用 ID —— 建议手工拆分)")
        for e in inv["hints"]:
            print(f"   💡 {e['file']} ({e['ids']} 个 ID，无机器引用)")
        print("\nℹ️  这是 dry-run。要迁移经验提示文件，运行: vibe rules-triage <root> --apply")
        return 0

    result = apply_triage(args.project_root)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print(f"✅ 已迁移 {len(result['moved'])} 个经验提示文件 → rules/references/")
    print(f"   索引: {result['index']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
