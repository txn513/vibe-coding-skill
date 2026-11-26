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
    # Match <!-- ENFORCE: key=val, key2=val2, ... -->
    pattern = re.compile(r"<!--\s*ENFORCE:\s*([^>]+)\s*-->")
    for m in pattern.finditer(content):
        raw = m[1].strip()
        pairs = [p.strip() for p in raw.split(",") if "=" in p]
        rule = {}
        for p in pairs:
            eq = p.index("=")
            rule[p[:eq].strip()] = p[eq + 1 :].strip()
        if rule.get("id") and rule.get("hook"):
            rules.append(rule)
    return rules


# ENFORCE rules that are Pi Extension only (no CLI equivalent by design).
# If a rule is NOT in this list, we expect some CLI gate implementation.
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
    skill_md = _find_skill_md()
    results = check_cli_implementations(skill_md)
    if results:
        print(f"ENFORCE consistency: {len(results)} warning(s)")
        for w in results:
            print(f"  ⚠️  {w}")
    else:
        print("ENFORCE consistency: OK")
