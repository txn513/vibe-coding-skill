#!/usr/bin/env python3
from __future__ import annotations
"""Check ENFORCE comment consistency between SKILL.md and CLI scripts.

Pi Extension parses SKILL.md ENFORCE comments at runtime.
CLI scripts have hard-coded gate logic in commit.py, record_evidence.py, etc.

This module checks: for each ENFORCE rule, is there a corresponding
CLI implementation? Mismatches are warnings (not errors) — they help
catch "added ENFORCE but forgot CLI" or vice versa.
"""

import os
import re
from pathlib import Path

# 只在「逗号 + 另一个 key=」处切分。ENFORCE 的 match/message 里本来就可能带逗号
# （例：message 写成「a, b 都缺」），按 "," 裸切会把后半句当成新字段。
_PAIR_SPLIT = re.compile(r",\s*(?=[A-Za-z_][\w.-]*\s*=)")
_ENFORCE_RE = re.compile(r"<!--\s*ENFORCE:\s*([^>]+?)\s*-->")


def _parse_pairs(raw: str) -> dict[str, str]:
    rule: dict[str, str] = {}
    for p in _PAIR_SPLIT.split(raw.strip()):
        p = p.strip()
        if "=" not in p:
            continue
        k, v = p.split("=", 1)
        rule[k.strip()] = v.strip()
    return rule


def _find_skill_md() -> Path:
    """Locate SKILL.md relative to this script."""
    script_dir = Path(__file__).parent.resolve()
    skill_md = script_dir.parent / "SKILL.md"
    return skill_md


def parse_enforce_rules(skill_md: Path) -> list[dict]:
    """Parse all <!-- ENFORCE: ... --> comments from SKILL.md."""
    if not skill_md.exists():
        return []
    content = skill_md.read_text(encoding="utf-8")
    rules = []
    for m in _ENFORCE_RE.finditer(content):
        rule = _parse_pairs(m[1])
        if rule.get("id") and rule.get("hook"):
            rule["_line"] = content[: m.start()].count("\n") + 1
            rules.append(rule)
    return rules


# ── 动作级一致性：声明了门禁，扩展里真有那条分支吗 ──────────────
#
# 扩展的分发是硬编码的 if 链：`if (id === "R53b" && rule.action === "block_runtime_bypass")`。
# 它读的是注释里的 action **逐字**。所以 SKILL.md 把 action 写成
# `block_without_verify`、而代码里写的是 `verify_commands` 时，分支永不进入 ——
# 没有报错、没有日志、没有警告，门禁就这样静默失效（2026-12-04 查出 6 条）。
# 这与「声明已修复但没落盘」是同一类病：**声明与执行是两份真相**。
_ENFORCER_REL = ("pi-extension", "vibe-enforcer.ts")
_HANDLER_PAIR = re.compile(
    r'id\s*===\s*"([^"]+)"\s*&&\s*rule\.action\s*===\s*"([^"]+)"'
)
_ACTION_ONLY = re.compile(r'rule\.action\s*===\s*"([^"]+)"')


def _enforcer_handlers(enforcer: Path) -> tuple[set[tuple[str, str]], set[str]]:
    """返回 (id, action) 对，以及不绑定 id 的全局 action（如 inject_prompt）。"""
    if not enforcer.exists():
        return set(), set()
    src = enforcer.read_text(encoding="utf-8", errors="replace")
    matches = list(_HANDLER_PAIR.finditer(src))
    pairs = {(m[1], m[2]) for m in matches}
    spans = [m.span() for m in matches]
    globals_: set[str] = set()
    for m in _ACTION_ONLY.finditer(src):
        if any(a <= m.start() < b for a, b in spans):
            continue
        globals_.add(m[1])
    return pairs, globals_


# 已声明但扩展没有分支的条数上限（ratchet：只许降，不许升）。
# 这些是历史欠账：要真正生效需要在 vibe-enforcer.ts 里写分支并测；
# 别为了让数字好看去删 ENFORCE 注释 —— 那等于把「没检查」伪装成「检查了」。
ACTION_PARITY_BASELINE = 19

# 这 3 条的 action **故意不改**成扩展里那个名字 —— 改了就得到一个假门禁：
#   R22 : 分支只是 notify，且 match=vibe\s+next 会在每次 next 上无条件喊“gate 不满足”；
#         真实判定在 `vibe next` 自己的 blockers 输出里。
#   R62 : check_call_sites 只回报“配置了 N 条检查”，永远 ok；真正挡人的是
#         commit.py 的 commands.call_site_check（exit 8）。改成它 = 假绿。
#   R28b: 同 id 的分支实现的是另一条规则（mock-only network 提示）；改名会让
#         advance→done 时弹出无关的 mock 提醒。
_DRIFT_EXPLAINED = {
    "R22": "分支是每次 next 都喊的 notify，不是真检查；判定在 next 的 blockers",
    "R62": "扩展侧是永远 ok 的桩；真门禁是 commit.py 的 call_site_check",
    "R28b": "同 id 分支实现的是 mock-only network 那条，语义不同",
}


def check_action_parity(skill_md: Path | None = None,
                        enforcer_path: Path | None = None) -> dict[str, list[str]]:
    """declared action vs handled action（drift），以及完全没处理器的（missing）。"""
    skill_md = skill_md or _find_skill_md()
    enforcer = enforcer_path or skill_md.parent.joinpath(*_ENFORCER_REL)
    pairs, globals_ = _enforcer_handlers(Path(enforcer))
    by_id: dict[str, set[str]] = {}
    for rid, act in pairs:
        by_id.setdefault(rid, set()).add(act)

    drift: list[str] = []
    missing: list[str] = []
    for rule in parse_enforce_rules(skill_md):
        rid = rule["id"]
        act = rule.get("action", "")
        if (rid, act) in pairs or act in globals_:
            continue
        where = f"SKILL.md:{rule.get('_line', '?')} {rid}"
        if rid in by_id:
            note = _DRIFT_EXPLAINED.get(rid, "")
            drift.append(
                f"{where}: 声明 action={act}，扩展只处理 {sorted(by_id[rid])}"
                + (f"（已知且故意：{note}）" if note else "")
            )
        else:
            missing.append(
                f"{where}: action={act} 无处理分支（hook={rule['hook']}）"
            )
    return {"drift": drift, "missing": missing}


# ENFORCE rules that are Pi Extension only (no CLI equivalent by design).
_PURE_EXTENSION_RULES = {
    # R1: agent_end gate check — purely Agent lifecycle, no CLI equivalent
    "R1",
    # R4, R5, R10, R22, R25, R30, R47, R62, R66: tool_call / before_agent_start
    # interceptors — Pi Extension hooks into Agent tool calls / startup
    "R4",
    "R5",
    "R5b",   # block self-review session
    "R5c",   # block solo review without declaration
    "R5d",   # block same-session review, require independent subagent/session
    "R10",
    "R10p",  # block sandbox async DB
    "R22",
    "R25",
    "R28b",  # block advance to done without user evidence
    "R29b",  # block advance to review without review doc
    "R30",
    "R30b",  # block advance to released without changelog
    "R30c",  # block observe evidence without --configured
    "R47",
    "R53c",  # block governance batch without --quick
    "R53d",  # block /tmp script bypass
    "R59",   # block --force non-emergency
    "R60",
    "R60f",  # block advance done with unresolved follow-up
    "R62",
    "R66",
    "R67",   # block self-override
    "R68",   # block write when spec not in-progress
    "R68e",  # block edit when spec not in-progress
    "R69",   # check ignored .agents/ files
    "R8.43", # block VIBE_SKIP_COMMIT_MSG_HOOK
    "Skill-R-D-71", # ghost test ban (advisory)
    "Skill-R-D-72", # degradation-path coverage (advisory)
    "Skill-R-D-73", # AC numeric grep verification (advisory)
    "Skill-R-D-74", # snapshot recency tolerance
    "Skill-R-D-75", # follow-up tag must include spec-id
    "Skill-R-D-76", # review must be verifiably independent (script-path gate)
    "Skill-R-D-76-fallback", # grep-based fallback justification
    "R-D-77", # medium/high-risk cannot use grep fallback
    "Skill-R-D-79", # bug diagnosis three-layer evidence method
    "Skill-R-D-80", # operator precedence trap
    "Skill-R-D-81", # spec scope locked before plan
    "Skill-R-D-82", # verify command exit code policy
    "Skill-R-D-83", # medium-risk spec >=3 review rounds (R-D-77 v2)
    "Skill-R-D-84", # pi-agent short prompt fallback template
    "Skill-R-D-87", # project documentation discipline (docs/ maintenance)
    "IC6",    # before_agent_start self-check prompt (Interaction Contract #6);
              # pure extension — no CLI gate by design (a self-check, not a block)
}

# Known CLI gate functions / markers mapped by ENFORCE id.
# Maps id → list of (script_name, expected_symbol_substring)
_KNOWN_CLI_IMPLS: dict[str, list[tuple[str, str]]] = {
    "R53": [
        ("commit.py", "review_summary"),
    ],
    "R53b": [
        ("commit.py", "block_runtime_bypass"),
    ],
    "R8.43": [
        ("commit.py", "commit_msg_hook"),
    ],
    "Skill-R-D-59": [
        ("set_status.py", "independent_review"),
    ],
    "R-D-68": [
        ("doctor_project.py", "spec_status_drift"),
    ],
}


def check_cli_implementations(skill_md: Path, project_root: str | None = None) -> list[str]:
    """Return list of warnings about ENFORCE/CLI mismatches."""
    warnings: list[str] = []
    rules = parse_enforce_rules(skill_md)
    if not rules:
        return warnings

    scripts_dir = skill_md.parent / "scripts"

    for rule in rules:
        rid = rule["id"]
        if rid in _PURE_EXTENSION_RULES:
            continue

        expected = _KNOWN_CLI_IMPLS.get(rid)
        if expected is None:
            warnings.append(
                f"ENFORCE {rid} not in _PURE_EXTENSION_RULES or _KNOWN_CLI_IMPLS — "
                "add it to one of those lists in enforce_consistency_check.py"
            )
            continue

        found = False
        for script_name, symbol in expected:
            script_path = scripts_dir / script_name
            if not script_path.exists():
                warnings.append(f"ENFORCE {rid}: expected script {script_name} missing")
                continue
            content = script_path.read_text(encoding="utf-8")
            if symbol in content:
                found = True
                break

        if not found:
            warnings.append(
                f"ENFORCE {rid}: no CLI implementation found "
                f"(expected in {expected}). Did you add ENFORCE but forget CLI gate?"
            )

    return warnings


if __name__ == "__main__":
    import sys

    skill_md = _find_skill_md()
    if "--actions" in sys.argv:
        parity = check_action_parity(skill_md)
        print(f"ENFORCE 动作级: drift={len(parity['drift'])} "
              f"missing={len(parity['missing'])} "
              f"(baseline={ACTION_PARITY_BASELINE})")
        for w in parity["drift"]:
            print(f"  ❌ drift   {w}")
        for w in parity["missing"]:
            print(f"  ⚠️  missing {w}")
        raise SystemExit(1 if parity["drift"] else 0)

    results = check_cli_implementations(skill_md)
    if results:
        print(f"ENFORCE consistency: {len(results)} warning(s)")
        for w in results:
            print(f"  ⚠️  {w}")
    else:
        print("ENFORCE consistency: OK")
