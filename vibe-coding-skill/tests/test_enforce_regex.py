"""Tests for ENFORCE regex correctness in SKILL.md.

The Pi Extension parses `<!-- ENFORCE: ... match=<regex> ... -->` comments from
SKILL.md at runtime and compiles each `match` with the JavaScript RegExp engine
(`new RegExp(rule.match, "i")`). Two failure modes have bitten us in practice:

1. A malformed pattern (e.g. the JS-incompatible inline `(?s)` flag) throws at
   compile time; the extension logs a FATAL error and **skips the rule**, so the
   gate is silently off for every project.
2. A pattern that is syntactically fine but semantically wrong: it fails to
   match a command it was written to catch (escape hatch open), or it matches a
   command it should ignore (false positive blocking legitimate work).

These tests pin the semantics with explicit positive/negative contrast cases.
A test that only asserts "the good case matches" cannot distinguish a working
rule from a broken one, so every rule below has at least one case that must NOT
match.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

SKILL_MD = Path(__file__).resolve().parents[1] / "SKILL.md"
ENFORCE_RE = re.compile(r"<!--\s*ENFORCE:\s*([^>]+?)\s*-->")


def _parse(raw: str) -> dict[str, str]:
    rule: dict[str, str] = {}
    for p in [x.strip() for x in raw.split(",") if "=" in x]:
        eq = p.index("=")
        rule[p[:eq].strip()] = p[eq + 1:].strip()
    return rule


def _all_rules() -> list[dict[str, str]]:
    content = SKILL_MD.read_text(encoding="utf-8")
    return [_parse(m.group(1)) for m in ENFORCE_RE.finditer(content)]


def _rule(rule_id: str, action: str | None = None) -> dict[str, str]:
    for r in _all_rules():
        if r.get("id") == rule_id and (action is None or r.get("action") == action):
            return r
    raise AssertionError(f"ENFORCE rule {rule_id} ({action}) not found in SKILL.md")


def _compile(rule_id: str, action: str | None = None) -> re.Pattern[str]:
    pattern = _rule(rule_id, action)["match"]
    return re.compile(pattern, re.IGNORECASE | re.MULTILINE)


class EnforceRegexSemanticsTests(unittest.TestCase):
    """Each entry: (rule id, action, description, command, should_match)."""

    CASES: list[tuple[str, str | None, str, str, bool]] = [
        # ── R30c: observe evidence must carry --configured ────────────────
        ("R30c", None, "configured + role observer -> pass",
         "vibe evidence . s observe passed 'x' --configured --role observer", False),
        ("R30c", None, "role observer without configured -> block",
         "vibe evidence . s observe passed 'x' --role observer", True),
        ("R30c", None, "plain observe -> block",
         "vibe evidence . s observe passed 'x'", True),
        ("R30c", None, "configured before observe -> pass",
         "vibe evidence . s --configured observe passed 'x'", False),
        ("R30c", None, "'observer' on verify call -> pass",
         "vibe evidence . s verify passed 'x' --role observer", False),
        ("R30c", None, "multiline observe without configured -> block",
         "vibe evidence . s observe passed 'a'\n--role observer", True),

        # ── R59: --force only for emergencies (hard block) ────────────────
        ("R59", "block_force_non_emergency", "same-line --force -> match",
         "vibe advance . s --force", True),
        ("R59", "block_force_non_emergency", "backslash-wrapped --force -> match",
         "vibe advance . s \\\n  --force", True),
        ("R59", "block_force_non_emergency", "newline before --force -> match",
         "vibe advance . s\n--force", True),
        ("R59", "block_force_non_emergency", "no --force -> no match",
         "vibe advance . s review", False),

        # ── R10 / R30: verify-passed evidence gates ───────────────────────
        ("R10", "check_bug_evidence", "same-line verify passed -> match",
         "vibe evidence . s verify passed 'x'", True),
        ("R10", "check_bug_evidence", "wrapped verify passed -> match",
         "vibe evidence . s verify \\\n  passed 'x'", True),
        ("R10", "check_bug_evidence", "reproduction evidence -> no match",
         "vibe evidence . s reproduction passed 'x'", False),
        ("R30", "check_per_ac", "wrapped verify passed -> match",
         "vibe evidence . s verify \\\n  passed 'x'", True),
        ("R30", "check_per_ac", "observe evidence -> no match",
         "vibe evidence . s observe passed 'x'", False),

        # ── R53d: /tmp script bypass ──────────────────────────────────────
        ("R53d", "block_tmp_bypass", "git commit mentioning /tmp -> match",
         "git commit -m x && rm /tmp/f.py", True),
        ("R53d", "block_tmp_bypass", "wrapped /tmp reference -> match",
         "git commit -m x \\\n  --file /tmp/msg", True),
        ("R53d", "block_tmp_bypass", "plain git commit -> no match",
         "git commit -m x", False),

        # ── Skill-R-D-72: degradation coverage lookups ──────────────────────────
        ("Skill-R-D-72", "check_degradation_coverage", "real verify call -> match",
         "vibe evidence . s verify passed 'x'", True),
        ("Skill-R-D-72", "check_degradation_coverage", "'verify-config' is not verify -> no match",
         "vibe evidence . s verify-config passed 'x'", False),
        ("Skill-R-D-72", "check_degradation_coverage", "'verifyx' is not verify -> no match",
         "vibe evidence . s verifyx passed 'x'", False),

        # ── R47: amend 后必须 bump Prompt version ─────────────────────────
        # 原 match 写的是 `vibe amend-spec` —— 这个子命令从不存在（真名是 `amend`），
        # 所以这条门禁永远不会触发。
        ("R47", "check_prompt_version", "real amend -> match",
         "vibe amend . s 'desc'", True),
        ("R47", "check_prompt_version", "unrelated command -> no match",
         "vibe advance . s review", False),
    ]

    def test_semantics(self):
        failures: list[str] = []
        for rule_id, action, desc, cmd, want in self.CASES:
            got = bool(_compile(rule_id, action).search(cmd))
            if got != want:
                failures.append(
                    f"{rule_id} [{desc}]: want {'MATCH' if want else 'no-match'}, "
                    f"got {'MATCH' if got else 'no-match'}"
                )
        self.assertEqual([], failures, "ENFORCE regex mismatch:\n" + "\n".join(failures))

    def test_no_js_incompatible_inline_flags(self):
        """`(?s)` / `(?i)` are invalid in the JS RegExp engine; the extension
        catches the compile error and disables the rule entirely."""
        offenders = []
        for r in _all_rules():
            pattern = r.get("match")
            if pattern and re.search(r"\(\?[si]x?", pattern):
                offenders.append(f"{r.get('id')}: {pattern}")
        self.assertEqual([], offenders,
                         "JS-incompatible inline flags found:\n" + "\n".join(offenders))

    def test_every_enforce_comment_reaches_runtime_parser(self):
        """A silently skipped ENFORCE comment is a gate that never runs.

        The Pi extension parses with `[^>]+`, so a `>` inside any field makes
        the whole comment unmatchable — R53c was disabled this way for months
        (`governance文件>5个时`) while still looking present in SKILL.md.
        Pin the invariant: every declared comment must be parseable.
        """
        content = SKILL_MD.read_text(encoding="utf-8")
        declared = re.findall(r"^<!-- ENFORCE:\s*id=([^,\s>]+)",
                              content, re.MULTILINE)
        parsed = [r.get("id") for r in _all_rules()]
        missing = [rid for rid in declared if rid not in parsed]
        self.assertEqual([], missing,
                         "ENFORCE comments the runtime parser will skip: "
                         + ", ".join(missing))
        self.assertEqual(len(declared), len(parsed),
                         "declared/parsed ENFORCE count mismatch")

    def test_ic6_self_check_prompt_is_self_contained(self):
        """IC6 is injected every turn into the system prompt, so it must carry
        the whole self-check by itself — after a compact, SKILL.md body text
        may be gone. Parsers split ENFORCE fields on ASCII commas, so one
        stray comma would silently truncate the four questions."""
        rule = _rule("IC6", "inject_prompt")
        self.assertEqual(rule["hook"], "before_agent_start")
        self.assertNotIn(",", rule["message"])
        for marker in ("已验证结论", "真实失败", "可交付", "受益方",
                       "follow-up", "done", "AC"):
            self.assertIn(marker, rule["message"])


if __name__ == "__main__":
    unittest.main()
