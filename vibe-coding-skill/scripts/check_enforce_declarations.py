#!/usr/bin/env python3
from __future__ import annotations
"""ENFORCE 声明 × 扩展实现 的一致性检查。

2026-12-04 实测发现的失效模式：SKILL.md 用

    <!-- ENFORCE: id=R62, hook=tool_call, match=..., action=block_unverified_call_sites -->

声明「commit 前必须 grep 所有受影响调用点，没查不能 commit」，而
pi-extension/vibe-enforcer.ts 里的分支是

    if (id === "R62" && rule.action === "check_call_sites") { notify(..., "warning") }

**action 名对不上 → 分支永不执行**。于是规范读起来是硬拦，实际连 warning 都没有。
同一形态共 19/42 条（R5b / R22 / R62 / R68 / R66 / R69 / R30b / Skill-R-D-59 /
-R-D-71 / -R-D-72 / -R-D-73 / -R-D-75 / -R-D-76 / -R-D-79 …）。

这不是「懒得实现」，是**声明与实现各改一处、漂移后无人发现**：
`ENFORCE-SCHEMA.md` 承诺「一个规则只改一处（SKILL.md），Extension 启动时自动同步」，
而真实分发是硬编码 if 链，没有任何一致性校验。

用法：
    python3 scripts/check_enforce_declarations.py <skill_root>
rc: 0 = 无新增漂移（历史存量见 baseline），1 = 有新增漂移。
"""

import json
import re
import sys
from pathlib import Path

# 历史存量：声明存在但扩展里没有对应分支。逐条要人决定「补实现」还是
# 「改声明强度」——机器无法判断某条规则的**真实**意图是 block 还是 notify。
# 新出现的漂移一律视为回归（exit 1），不再往这里加。
KNOWN_DEAD = {
    ("R5b", "block_self_review_session"),
    ("R22", "block_gate_violation"),
    ("R62", "block_unverified_call_sites"),
    ("R68", "block_spec_state"),
    ("R68e", "block_spec_state"),
    ("R28b", "block_no_user_evidence"),
    ("R29b", "block_no_review_doc"),
    ("R30b", "block_no_changelog"),
    ("R69", "check_ignored_agents"),
    ("R66", "block_no_vibe_status"),
    ("Skill-R-D-59", "block_fake_independent_review"),
    ("Skill-R-D-71", "check_ghost_tests"),
    ("Skill-R-D-72", "check_degradation_coverage"),
    ("Skill-R-D-73", "check_ac_numeric_grep"),
    ("Skill-R-D-75", "check_followup_format"),
    ("Skill-R-D-76", "verify_independent_session"),
    ("Skill-R-D-76-fallback", "check_fallback_justification"),
    ("R-D-77", "block_grep_fallback_for_medium_high"),
    ("Skill-R-D-79", "check_diagnosis_rounds"),
}

_DECL_RE = re.compile(
    r"ENFORCE:\s*id=([^,\s]+)[^\n]*?action=([A-Za-z0-9_]+)"
)
# 扩展里真正会执行的分支：`rule.action === "x"`（id 在同一 if 条件里）
_IMPL_RE = re.compile(
    r'id\s*===\s*"([^"]+)"\s*&&\s*rule\.action\s*===\s*"([^"]+)"'
)
# 通用分支：只按 action 分发、不钉 id（如 inject_prompt 对所有规则一视同仁）。
# 漏掉这一类会把 IC6 这种「按 action 通用处理」的规则误报成死声明。
_ACTION_ONLY_RE = re.compile(r'rule\.action\s*===\s*"([^"]+)"')
_ID_PINNED_RE = re.compile(r'id\s*===\s*"[^"]+"\s*&&\s*rule\.action')


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def collect(skill_root: Path) -> tuple[set[tuple[str, str]], set[tuple[str, str]], set[str]]:
    """(声明的 id+action, 扩展按 id 实现的, 扩展按 action 通用实现的)"""
    declared = set(_DECL_RE.findall(_read(skill_root / "SKILL.md")))
    implemented: set[tuple[str, str]] = set()
    generic: set[str] = set()
    for ext in (skill_root / "pi-extension").rglob("*.ts"):
        text = _read(ext)
        implemented |= set(_IMPL_RE.findall(text))
        for line in text.splitlines():
            if not _ACTION_ONLY_RE.search(line):
                continue
            if _ID_PINNED_RE.search(line):
                continue  # 这一条是钉了 id 的，不算通用
            for action in _ACTION_ONLY_RE.findall(line):
                generic.add(action)
    return declared, implemented, generic


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = Path(argv[0]).resolve() if argv else Path(__file__).resolve().parent.parent
    declared, implemented, generic = collect(root)

    # 通用分支覆盖同 action 的所有声明
    handled = implemented | {(rid, act) for rid, act in declared if act in generic}
    dead = sorted(declared - handled)
    orphan = sorted(implemented - declared)
    new_dead = [d for d in dead if d not in KNOWN_DEAD]
    fixed = sorted(KNOWN_DEAD - set(dead))

    print(f"ENFORCE 声明 {len(declared)} 条，扩展实现 {len(implemented)} 条")
    print(f"声明但无实现（历史存量）: {len(dead) - len(new_dead)}")
    for rid, action in dead:
        mark = "🔴 新增" if (rid, action) in new_dead else "  ·"
        print(f"  {mark} {rid:22} action={action}")
    if orphan:
        print(f"实现了但没声明（改声明时漏了？）: {len(orphan)}")
        for rid, action in orphan:
            print(f"     {rid:22} action={action}")
    if fixed:
        print(f"已修复（baseline 可删）: {len(fixed)}")
        for rid, action in fixed:
            print(f"     {rid:22} {action}")

    if new_dead:
        print()
        print("🔴 新增漂移：规范里声明了，扩展里不会执行。")
        print("   修法二选一：(a) 在 vibe-enforcer.ts 补 `rule.action === \"<action>\"` 分支；")
        print("              (b) 改 SKILL.md 的 action 名/强度，让它与真实行为一致。")
        print("   不要往 KNOWN_DEAD 里加新条目——那是存量清单，不是豁免通道。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
