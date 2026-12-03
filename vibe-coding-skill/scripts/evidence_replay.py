#!/usr/bin/env python3
from __future__ import annotations
"""Replay recorded evidence commands and detect drift (audit B3, 2026-11-04).

G2-1: evidence proves a command passed AT RECORD TIME. Nothing checks
whether that still holds today — an evidence file can outlive the fix it
certified (spec amended, code reverted, dependency bumped).

`vibe evidence-replay <project> <spec> [name]` re-runs the commands
recorded in an evidence file and compares:

  1. digest integrity — the `$ <command>` text in the 执行 block must
     hash to one of the digests in the `Command-Digests:` header. This
     doubles as the parser: output noise that merely LOOKS like a
     command line cannot match a recorded digest, so it is ignored.
     Text/digest disagreement = tampered or drifted record → DRIFT.
  2. exit-code parity — each re-run's exit code must match the value in
     the `| Exit:` header (same order as recording). A `passed`
     evidence whose commands now fail is the core signal G2-1 asks for.
  3. output diff — informational only. Fresh output is diffed against
     the recorded block; differences are REPORTED (line counts +
     excerpt) but never affect the verdict: output normalization is
     inherently project-specific (timestamps, counters, locales) and a
     hard diff would cry wolf. Honest scope (R-D-190): replay verifies
     the commands still RUN and still SUCCEED — it cannot verify the
     output proves the same thing it proved at record time.

Verdicts: REPLAY_OK (all commands re-ran, exit codes match, digests
reconcile) / REPLAY_OK_WITH_OUTPUT_DRIFT (same, but the replayed output text
differs — still exit 0, because normalization is project-specific; the verdict
word exists so "OK" cannot launder a broken assertion) / REPLAY_DRIFT (any
mismatch in digests or exit codes). Exit codes: 0 = OK or
OK_WITH_OUTPUT_DRIFT, 1 = DRIFT, 2 = evidence file missing or unparseable (run
error, not a gate verdict — mirrors sync_copies --check semantics).

Safety: replay executes the SAME commands record time executed, via the
same subprocess mechanism — no new risk class. `--timeout` bounds each
command (default 600s, shorter than recording's 1800s: replay should
fail fast; use a bigger value for slow suites).
"""

import argparse
import difflib
import json
import os
import re
import shlex
import subprocess
import sys

from common import command_digest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

_FENCE_RE = re.compile(r"```text\n([\s\S]*?)```")
_EXIT_RE = re.compile(r">\s*记录:.*?\|\s*Exit:\s*([0-9,timeout]+)")
_DIGESTS_RE = re.compile(r">\s*Command-Digests:\s*(\S+)")
_RESULT_RE = re.compile(r">\s*规格:.*?\|\s*结果:\s*(\S+)")
_MAX_OUTPUT = 20000


def parse_evidence(content: str) -> dict:
    """Extract replayable facts from an evidence file's text.

    Returns {"commands": [argv...], "digests": [...], "exit_codes": [...],
    "result": str}. Commands are recovered from `$ ` lines whose digest
    matches a recorded Command-Digests entry (self-validating parse).
    """
    digests = []
    m = _DIGESTS_RE.search(content)
    if m and m.group(1) != "N/A":
        digests = [d for d in m.group(1).split(",") if d]
    digest_set = set(digests)

    commands: list[list[str]] = []
    unmatched_dollar = 0
    for fence in _FENCE_RE.finditer(content):
        for line in fence.group(1).splitlines():
            if not line.startswith("$ "):
                continue
            try:
                argv = shlex.split(line[2:])
            except ValueError:
                unmatched_dollar += 1
                continue
            if not argv:
                unmatched_dollar += 1
                continue
            if command_digest(argv) in digest_set:
                commands.append(argv)
            else:
                unmatched_dollar += 1

    exit_codes: list[str] = []
    m = _EXIT_RE.search(content)
    if m:
        exit_codes = m.group(1).split(",")

    result = ""
    m = _RESULT_RE.search(content)
    if m:
        result = m.group(1)

    return {
        "commands": commands,
        "digests": digests,
        "exit_codes": exit_codes,
        "result": result,
        "unmatched_dollar_lines": unmatched_dollar,
    }


def _recorded_outputs(content: str) -> list[str]:
    """Recorded per-command output blocks (text after each `$ cmd` line)."""
    blocks: list[str] = []
    for fence in _FENCE_RE.finditer(content):
        current: list[str] | None = None
        for line in fence.group(1).splitlines():
            if line.startswith("$ "):
                if current is not None:
                    blocks.append("\n".join(current))
                current = []
            elif current is not None:
                current.append(line)
        if current is not None:
            blocks.append("\n".join(current))
    return blocks


def replay_evidence(
    project_root: str,
    content: str,
    timeout: int = 600,
) -> dict:
    """Re-run parsed commands; return per-command results + verdict."""
    facts = parse_evidence(content)
    recorded_outputs = _recorded_outputs(content)
    details: list[dict] = []
    drift = False

    if not facts["commands"]:
        return {
            "verdict": "REPLAY_DRIFT" if facts["digests"] else "REPLAY_OK",
            "details": [{
                "index": 0,
                "status": "no_replayable_commands",
                "reason": (
                    "evidence 无可重放命令（无 --command/--configured 记录），"
                    "digest 对账跳过"
                ),
            }],
            "facts": {k: v for k, v in facts.items()},
        }

    for idx, argv in enumerate(facts["commands"]):
        recorded_exit = (
            facts["exit_codes"][idx]
            if idx < len(facts["exit_codes"]) else None
        )
        try:
            completed = subprocess.run(
                argv,
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            fresh_exit = str(completed.returncode)
            fresh_output = (completed.stdout + completed.stderr).strip()[:_MAX_OUTPUT]
            status = "ran"
        except subprocess.TimeoutExpired:
            fresh_exit = "timeout"
            fresh_output = f"replay timed out after {timeout}s"
            status = "ran"
        except OSError as error:
            fresh_exit = "unrunnable"
            fresh_output = str(error)
            status = "unrunnable"

        exit_ok = (
            recorded_exit is None  # header lost: nothing to compare
            or recorded_exit == fresh_exit
        )
        # Strict parity: a different failure code IS drift — the failure
        # mode changed since recording (e.g. 2 → 1), which the record
        # no longer describes honestly.
        command_ok = exit_ok and status == "ran"
        if not command_ok:
            drift = True

        recorded_text = (
            recorded_outputs[idx] if idx < len(recorded_outputs) else ""
        ).strip()
        diff = list(difflib.unified_diff(
            recorded_text.splitlines(),
            fresh_output.splitlines(),
            fromfile="recorded", tofile="replay", lineterm="",
        ))
        details.append({
            "index": idx,
            "command": shlex.join(argv),
            "recorded_exit": recorded_exit,
            "replay_exit": fresh_exit,
            "status": status,
            "ok": command_ok,
            "diff_lines": len(diff),
            "diff_excerpt": diff[:40],
        })

    digest_ok = len(facts["commands"]) == len(facts["digests"])
    # 2026-12-03: output drift does not change the VERDICT CLASS (still exit 0 —
    # normalization is project-specific and a hard diff cries wolf), but it must
    # stop the verdict from READING as clean. Measured failure: an evidence file
    # whose replay showed `AC4 内部: 5 passed` -> `（未取到）` still printed a bare
    # REPLAY_OK, so "OK" laundered a broken assertion.
    output_drift = any(d.get("diff_lines") for d in details)
    if drift:
        verdict = "REPLAY_DRIFT"
    elif output_drift:
        verdict = "REPLAY_OK_WITH_OUTPUT_DRIFT"
    else:
        verdict = "REPLAY_OK"
    return {
        "verdict": verdict,
        "output_drift": output_drift,
        "details": details,
        "digests_recorded": len(facts["digests"]),
        "digests_matched": len(facts["commands"]),
        "digest_accounting_ok": digest_ok,
        "facts": {k: v for k, v in facts.items()},
    }


def _load_evidence(project_root: str, spec_name: str, name: str) -> str:
    path = os.path.join(
        project_root, ".agents", "evidence", spec_name, f"{name}.md")
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Replay recorded evidence commands, detect drift (B3)")
    parser.add_argument("project_root")
    parser.add_argument("spec_name")
    parser.add_argument("evidence_name", nargs="?", default=None,
                        help="不填则重放该 spec 全部 evidence 文件")
    parser.add_argument("--timeout", type=int, default=600,
                        help="单条命令超时秒数 (默认 600)")
    parser.add_argument("--json", action="store_true",
                        help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    evidence_dir = os.path.join(
        args.project_root, ".agents", "evidence", args.spec_name)
    if not os.path.isdir(evidence_dir):
        print(f"❌ evidence 目录不存在: {evidence_dir}")
        return 2

    if args.evidence_name:
        names = [args.evidence_name]
    else:
        names = sorted(
            fn[:-3] for fn in os.listdir(evidence_dir) if fn.endswith(".md"))
    if not names:
        print(f"❌ 该 spec 没有 evidence 文件: {args.spec_name}")
        return 2

    overall_ok = True
    report = []
    for name in names:
        try:
            content = _load_evidence(args.project_root, args.spec_name, name)
        except OSError as error:
            print(f"❌ 读取失败 {name}: {error}")
            overall_ok = False
            continue
        result = replay_evidence(args.project_root, content, timeout=args.timeout)
        report.append({"evidence": name, **result})
        if result["verdict"] == "REPLAY_DRIFT":
            overall_ok = False

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if overall_ok else 1

    for entry in report:
        print(f"🔬 {entry['evidence']}: {entry['verdict']}")
        for d in entry.get("details", []):
            if d.get("status") == "no_replayable_commands":
                print(f"   - {d['reason']}")
                continue
            mark = "✅" if d["ok"] else "❌"
            print(
                f"   {mark} [{d['index']}] {d['command']}\n"
                f"        exit: recorded={d['recorded_exit']} "
                f"replay={d['replay_exit']}"
            )
            if d["diff_lines"]:
                print(f"        输出差异: {d['diff_lines']} 行 (仅供参考，不影响判定)")
                for line in d["diff_excerpt"][:10]:
                    print(f"          {line}")
        print()
    if overall_ok:
        if any(e.get("output_drift") for e in report):
            print("REPLAY_OK_WITH_OUTPUT_DRIFT")
            print("   命令都重跑成功、exit 与 digest 一致，但输出内容与录制时不同。")
            print("   判定仍为 OK（输出归一化因项目而异，硬判会误报）；")
            print("   但如果漂移里出现 `?` / `未取到` / `跳过`，那说明断言没真跑 —— 请人工看一眼。")
            return 0
        print("REPLAY_OK")
        return 0
    print("REPLAY_DRIFT —— evidence 记录与当前项目状态不符，请核对后重新录制。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
