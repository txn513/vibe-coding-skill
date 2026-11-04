#!/usr/bin/env python3
from __future__ import annotations
"""Advisory gate triage — find permanently-red, never-blocking checks (S1).

The cost audit (proposal-governance-cost-audit.md H5) found the pattern:
a pre-commit check that never exits non-zero carries ZERO information —
P(red|problem) = P(red|clean) = 1 — while still paying its wall time and
flooding the warning pool on every commit (934 findings × 876ms in the
audited project). This module turns that one-off discovery into a
reusable command:

  1. parse the project's git hooks for ADVISORY checks (`if ! cmd; then`
     bodies without any `exit N`, or `cmd || true` / `cmd || echo ...`);
  2. run each project-local script once and record its status —
     rc != 0 ⇒ 常态红候选 (permanently-red candidate);
  3. emit a demote suggestion plus a ready-to-apply unified diff
     (`--print-patch`) that comments the advisory block out.

Safety boundaries (R-D-190 honesty):
  - read-only by default; the tool NEVER edits hooks — the project
    applies (or rejects) the printed patch itself;
  - only scripts resolving INSIDE the project root are executed;
    anything else is reported as `skipped (unresolved)`;
  - running a project script IS the project's own gate logic — the
    same thing its hook does on every commit.

rc: 0 = no permanently-red advisory found, 1 = candidates found,
2 = usage/IO error (mirrors evidence_replay's 0/1/2 contract).
"""

import argparse
import difflib
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

_RUN_TIMEOUT_S = 120
_HOOK_DIRS = ((".git", "hooks"), (".githooks",))
_ADVISORY_TAG = "[gate-triage demote 建议]"


# -- hook parsing ------------------------------------------------------------

def parse_hook_advisories(text: str) -> list[dict]:
    """Extract advisory checks from hook source.

    Two shapes recognized (v1 scope, documented honestly):
      A. block:   `if ! <cmd...>; then` ... `fi`   with NO `exit N` inside
      B. inline:  `<cmd...> || true` / `<cmd...> || echo ...`
    Returns [{kind, command, start, end}] with 0-based inclusive line
    indexes covering the whole check (block includes if/then/fi).
    """
    lines = text.splitlines()
    checks: list[dict] = []
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        block = None
        if stripped.startswith("if !") and stripped.endswith("then"):
            command = stripped[3:].strip()          # drop leading "if"
            if command.endswith("; then"):
                command = command[:-len("; then")]  # suffix-strip, never
            elif command.endswith("then"):          # .replace — a script
                command = command[:-len("then")]    # named *then*.py would
            command = command.strip().lstrip("!").strip()  # corrupt otherwise
            j = i
            body: list[str] = []
            depth = 1
            while j + 1 < len(lines):
                j += 1
                s = lines[j].strip()
                if s == "fi" or s.startswith("fi") and not s[2:3].isalnum():
                    depth -= 1
                    if depth == 0:
                        break
                elif s.startswith("if "):
                    depth += 1
                body.append(lines[j])
            # conservative: ANY exit in the body ⇒ treat as blocking
            # (a false "blocking" skips a report; a false "advisory"
            # would suggest deleting a gate that actually fires)
            blocking = any("exit" in b for b in body)
            if not blocking:
                checks.append({
                    "kind": "block", "command": command,
                    "start": i, "end": j, "blocking": False,
                })
            i = j + 1
            continue
        if stripped.startswith("if "):
            # skip other if-blocks wholesale (don't misclassify bodies)
            j = i
            depth = 1
            while j + 1 < len(lines):
                j += 1
                s = lines[j].strip()
                if s == "fi":
                    depth -= 1
                    if depth == 0:
                        break
                elif s.startswith("if "):
                    depth += 1
            i = j + 1
            continue
        if "||" in stripped and not stripped.startswith("#"):
            left, _, right = stripped.partition("||")
            right = right.strip()
            if right == "true" or right.startswith("echo"):
                checks.append({
                    "kind": "inline", "command": left.strip(),
                    "start": i, "end": i, "blocking": False,
                })
        i += 1
    return checks


def extract_python_script(command: str, project_root: str) -> tuple[str | None, list[str]]:
    """Resolve `python3 .../x.py args...` to a project-local path + args.

    `$PROJECT_ROOT` / `${PROJECT_ROOT}` are substituted (the convention
    used by the audited project's hooks). Returns (script, args) with
    script=None when nothing resolvable is found.
    """
    expanded = command
    for var in ("${PROJECT_ROOT}", "$PROJECT_ROOT",
                "${PWD}", "$PWD", "${ROOT}", "$ROOT"):
        expanded = expanded.replace(var, project_root)
    try:
        tokens = shlex.split(expanded)
    except ValueError:
        return None, []
    # drop shell redirection tokens (`2>/dev/null`, `>&2`, …) — they are
    # shell syntax, not argv, and subprocess.run must not receive them
    tokens = [t for t in tokens if not (
        ">" in t and not t.startswith("-") and "=" not in t.split(">")[0])]
    script = None
    for idx, tok in enumerate(tokens):
        if tok.endswith(".py"):
            # resolve relative paths against the project root (hooks run
            # with cwd=repo root; the test process's cwd is irrelevant)
            candidate = os.path.abspath(os.path.join(project_root, tok))
            root = os.path.abspath(project_root)
            if candidate.startswith(root + os.sep) and os.path.isfile(candidate):
                script = candidate
                rest = tokens[idx + 1:]
                break
    if script is None:
        return None, []
    return script, rest


def comment_block(lines: list[str], start: int, end: int) -> list[str]:
    """Comment out lines[start..end] (inclusive) with '# '."""
    out = list(lines)
    for idx in range(start, min(end, len(lines) - 1) + 1):
        if out[idx].strip():
            out[idx] = "# " + _ADVISORY_TAG + " " + out[idx]
        else:
            out[idx] = "#"
    return out


def build_patch(hook_path: str, text: str, check: dict) -> str:
    lines = text.splitlines()
    patched = comment_block(lines, check["start"], check["end"])
    return "\n".join(difflib.unified_diff(
        lines, patched,
        fromfile=hook_path, tofile=hook_path + " (triaged)",
        lineterm=""))


# -- probing -----------------------------------------------------------------

def _run_script(script: str, args: list[str], project_root: str) -> dict:
    try:
        proc = subprocess.run(  # noqa: S603 — project's own gate script
            [sys.executable, script, *args],
            cwd=project_root, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=_RUN_TIMEOUT_S,
        )
        out = proc.stdout or b""
        return {
            "rc": proc.returncode,
            "output_bytes": len(out),
            "output_lines": len(out.decode("utf-8", errors="replace").splitlines()),
            "error": None,
        }
    except subprocess.TimeoutExpired:
        return {"rc": None, "output_bytes": 0, "output_lines": 0,
                "error": f"timeout after {_RUN_TIMEOUT_S}s"}
    except OSError as exc:
        return {"rc": None, "output_bytes": 0, "output_lines": 0,
                "error": str(exc)}


def triage(project_root: str, run_probe: bool = True) -> dict:
    """Full triage → machine-readable report dict."""
    root = os.path.abspath(project_root)
    hooks: list[str] = []
    for parts in _HOOK_DIRS:
        d = os.path.join(root, *parts)
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                if name.endswith(".sample"):
                    continue
                p = os.path.join(d, name)
                if os.path.isfile(p) and not os.path.islink(p):
                    hooks.append(p)

    findings: list[dict] = []
    for hook in hooks:
        try:
            with open(hook, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        checks = parse_hook_advisories(text)
        if not checks:
            continue
        for check in checks:
            script, args = extract_python_script(check["command"], root)
            entry = {
                "hook": os.path.relpath(hook, root),
                "kind": check["kind"],
                "command": check["command"][:160],
                "script": os.path.relpath(script, root) if script else None,
                "run": None,
                "permanently_red": False,
                "patch": None,
            }
            if run_probe and script:
                entry["run"] = _run_script(script, args, root)
                entry["permanently_red"] = entry["run"]["rc"] not in (None, 0)
                if entry["permanently_red"]:
                    entry["patch"] = build_patch(
                        entry["hook"], text, check)
            elif run_probe and not script:
                entry["run"] = {"rc": None, "output_bytes": 0,
                                "output_lines": 0,
                                "error": "skipped (unresolved/non-project-local)"}
            findings.append(entry)

    red = [f for f in findings if f["permanently_red"]]
    return {
        "schema": "gate-triage-v1",
        "hooks_scanned": hooks,
        "advisory_checks": findings,
        "permanently_red": red,
    }


def _render(report: dict) -> str:
    if not report["hooks_scanned"]:
        return "🔍 未发现 git hooks（.git/hooks/ 与 .githooks/ 都为空）—— 无可分诊项"
    if not report["advisory_checks"]:
        return (
            f"🔍 扫描了 {len(report['hooks_scanned'])} 个 hook："
            "没有发现非阻塞检查（advisory），无可分诊项")
    lines = [
        f"🔍 分诊 {len(report['hooks_scanned'])} 个 hook，"
        f"发现 {len(report['advisory_checks'])} 个 advisory 检查:"]
    for f in report["advisory_checks"]:
        status = "?"
        if f["run"]:
            r = f["run"]
            status = (f"rc={r['rc']}" if r["error"] is None
                      else r["error"])
        mark = "🔴 常态红候选" if f["permanently_red"] else "🟢 当前绿"
        lines.append(f"   {mark}  {f['hook']}: {f['command'][:80]}  ({status})")
        if f["permanently_red"]:
            lines.append(
                "      建议: 从 commit 阶段移除（用 --print-patch 取补丁），"
                "移到 spec 进 review 时跑一次 + 分流存量")
    red = report["permanently_red"]
    lines.append("")
    if red:
        lines.append(
            f"❌ {len(red)} 个常态红候选 —— 永不拦的检查不携带信息量"
            "（P(红|有问题)=P(红|没问题)=1）")
    else:
        lines.append("✅ 无常态红候选")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="常态红门禁探测 (S1): 扫描 hooks 中永不拦的 advisory 检查")
    parser.add_argument("project_root")
    parser.add_argument("--no-run", action="store_true",
                        help="只解析不执行脚本（不跑探测）")
    parser.add_argument("--print-patch", action="store_true",
                        help="为常态红候选输出可套用的 unified diff")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    root = os.path.abspath(args.project_root)
    if not os.path.isdir(root):
        print(f"❌ 项目根不存在: {root}", file=sys.stderr)
        return 2

    report = triage(root, run_probe=not args.no_run)
    red_count = len(report["permanently_red"])

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_render(report))

    if args.print_patch:
        patches = [f["patch"] for f in report["permanently_red"] if f["patch"]]
        if patches:
            print("\n" + "\n\n".join(patches))
        elif not args.json:
            print("\n（无常态红候选，无补丁可输出）")

    return 1 if red_count else 0


if __name__ == "__main__":
    sys.exit(main())
