#!/usr/bin/env python3
from __future__ import annotations
"""Read-only preflight: evaluate EVERY gate for a status transition.

`vibe preflight <project> <spec> [target]` runs the SAME gate collector
as `vibe advance` (set_status.collect_gate_findings, mode="report") and
prints ALL blockers at once — before the agent commits to the
transition. It never blocks anything and never executes a configured
verify command: evidence outputs are quoted from the evidence files that
record_evidence already captured, so a preflight round-trip is
milliseconds, not minutes.

Design constraints (skill-upgrade-candidate review 2026-11-14):
  - single source of truth: the gate and this preflight share one
    collector, so they cannot disagree;
  - report mode is strictly read-only (the one auto-repair the gate
    performs — stale plan digest refresh — is downgraded to an advisory
    here and labeled as such);
  - token discipline: pass-lines collapse to a count, only findings
    expand;
  - environments that do not apply (no pi, no hooks, no CI) are skipped
    with an explicit reason — never silently, never as a failure.

rc contract (mirrors evidence_replay): 0 = no blocker, 1 = blockers
found, 2 = usage/IO error.
"""

import argparse
import os
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import set_status  # noqa: E402
from common import strip_html_comments  # noqa: E402
from set_status import ALLOWED_TRANSITIONS, GateFinding  # noqa: E402

# Lifecycle order used to recommend the next status when no target given.
_LIFECYCLE_ORDER = [
    "draft", "spec-ready", "in-progress", "review", "released", "done",
]


def _recommend_target(current_status: str) -> str | None:
    """First FORWARD lifecycle status that is a legal transition.

    Only statuses after the current one in lifecycle order qualify —
    backward transitions (in-progress -> spec-ready) are legal but are
    not a "next step" recommendation.
    """
    legal = ALLOWED_TRANSITIONS.get(current_status, set())
    try:
        start = _LIFECYCLE_ORDER.index(current_status)
    except ValueError:
        # blocked / cancelled / superseded: any legal forward target.
        for status in _LIFECYCLE_ORDER:
            if status in legal:
                return status
        return None
    for status in _LIFECYCLE_ORDER[start + 1:]:
        if status in legal:
            return status
    return None


def _evidence_summary(project_root: str, spec_name: str) -> list[str]:
    """One line per evidence file: quote what record_evidence captured.

    Read-only and re-run free: the Exit / Command-Digests lines are the
    ones the gate actually checks (via Command-Digests subset matching),
    quoted here so the agent sees the state without executing anything.
    """
    evidence_dir = os.path.join(project_root, ".agents", "evidence", spec_name)
    if not os.path.isdir(evidence_dir):
        return ["  ⏭️ evidence: 无任何已记录证据 (advance 时按需检查)"]
    lines = []
    for name in sorted(os.listdir(evidence_dir)):
        if not name.endswith(".md"):
            continue
        path = os.path.join(evidence_dir, name)
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            continue
        result = re.search(r"^\|?\s*.*\|\s*结果:\s*(\S+)", text, re.MULTILINE)
        exits = re.search(r"^>.*Exit:\s*(\S+)", text, re.MULTILINE)
        digests = re.search(r"^>\s*Command-Digests:\s*(\S+)", text, re.MULTILINE)
        lines.append(
            f"  📄 {name}: 结果={result.group(1) if result else '?'} "
            f"Exit={exits.group(1) if exits else '?'} "
            f"Digests={'有' if digests and digests.group(1) != 'N/A' else '无'}"
        )
    return lines or ["  ⏭️ evidence: 目录存在但无证据文件"]


def _pi_extensions_summary(project_root: str) -> str:
    """List-level (not syntax-level) pi extension inventory.

    Enforcing gates often live in pi extensions (global vibe-enforcer +
    project-local redline gates). This is an inventory, NOT a syntax
    check: node --check cannot parse TS type annotations and importing
    the extension would execute it (side effects). A broken extension
    surfaces at pi startup; this line only tells the agent which gate
    files exist. Project-local extensions only load for trusted projects
    — noted because "extension present" ≠ "gate actually armed" there.
    """
    global_dir = os.path.expanduser("~/.pi/agent/extensions")
    project_dir = os.path.join(project_root, ".pi", "extensions")
    global_n = project_n = 0
    if os.path.isdir(global_dir):
        global_n = len([
            f for f in os.listdir(global_dir)
            if f.endswith((".ts", ".js")) and not f.endswith(".bak")
        ])
    project_n = 0
    if os.path.isdir(project_dir):
        project_n = len([
            f for f in os.listdir(project_dir)
            if f.endswith((".ts", ".js", ".mjs")) and not f.endswith(".bak")
        ])
    parts = []
    if global_n:
        parts.append(f"全局 {global_n} 个")
    if project_n:
        parts.append(f"项目级 {project_n} 个 (trust 后加载)")
    if not parts:
        return "  ⏭️ pi 扩展: 未检测到 (~/.pi/agent/extensions 与 .pi/extensions 均不存在)"
    return f"  🧩 pi 扩展: {'; '.join(parts)} — 编辑/命令时即时拦截 (此处不预判其判定)"


def _hooks_ci_summary(project_root: str) -> list[str]:
    lines = []
    hooks_dir = os.path.join(project_root, ".git", "hooks")
    if os.path.isdir(hooks_dir):
        active = [
            f for f in os.listdir(hooks_dir)
            if not f.endswith(".sample") and os.path.isfile(os.path.join(hooks_dir, f))
        ]
        lines.append(
            f"  🪝 git hooks: {len(active)} 个激活 ({', '.join(sorted(active))})"
            if active else "  ⏭️ git hooks: 无激活 hook"
        )
    else:
        lines.append("  ⏭️ git hooks: 非 git 仓库或无 hooks 目录")
    ci_dir = os.path.join(project_root, ".github", "workflows")
    if os.path.isdir(ci_dir):
        workflows = [f for f in os.listdir(ci_dir) if f.endswith((".yml", ".yaml"))]
        if workflows:
            lines.append(
                f"  ☁️ CI: {len(workflows)} 个 workflow (push 后触发，本地不可预检): "
                f"{', '.join(sorted(workflows))}"
            )
    return lines


def run_preflight(
    project_root: str,
    spec_name: str,
    target: str | None = None,
    actor: str = "",
    role: str = "",
) -> int:
    try:
        spec_name = set_status.validate_artifact_name(spec_name, "规格名称")
    except SystemExit:
        print("❌ 无效的规格名称")
        return 2
    spec_file = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
    if not os.path.exists(spec_file):
        print(f"❌ 规格不存在: {spec_file}")
        return 2
    with open(spec_file, encoding="utf-8") as fh:
        content = fh.read()

    current_match = re.search(
        r"^>\s*状态:\s*(\S+)", strip_html_comments(content), re.MULTILINE
    )
    current_status = current_match.group(1) if current_match else "draft"
    base_status = re.sub(r"[^\x00-\x7f].*$", "", current_status) or current_status

    if target is None:
        target = _recommend_target(base_status)
        if target is None:
            print(f"ℹ️ {spec_name}: 当前状态 {base_status} 无前向流转目标 (终态)。")
            return 0
    elif target not in set_status.VALID_STATUSES:
        print(f"❌ 无效状态: {target}")
        return 2

    workflow, _ = set_status.ensure_workflow(project_root)
    profile = set_status.risk_profile(project_root, content)
    metadata_fields = set_status.spec_metadata(content)

    findings = set_status.collect_gate_findings(
        project_root, spec_name, content, base_status, target,
        workflow, profile, metadata_fields,
        actor=actor, role=role, force_reason="",
        mode="report",
    )

    blocking = [f for f in findings if f.blocking]
    advisories = [f for f in findings if not f.blocking]

    print(f"🔍 preflight: {spec_name}  {base_status} → {target}")
    print()
    if not blocking:
        print(f"✅ 该流转的 {len(advisories) or '全部'} 项硬门检查通过" if not advisories
              else f"✅ 硬门检查全部通过 ({len(advisories)} 条 advisory 见下)")
    else:
        print(f"❌ {len(blocking)} 项将阻塞 advance — 全部列出，一次修完:")
        print()
        for f in blocking:
            print(f"❌ {f.message}")
            if f.detail:
                print(f.detail)
            print()
        if blocking and not advisories:
            pass
    if advisories:
        print("💡 advisory (不阻塞):")
        for f in advisories:
            print(f"  • {f.message}")
            if f.detail:
                for line in f.detail.splitlines():
                    print(f"    {line}")
        print()
    print("── 其余来源 ──")
    for line in _evidence_summary(project_root, spec_name):
        print(line)
    print(_pi_extensions_summary(project_root))
    for line in _hooks_ci_summary(project_root):
        print(line)
    print()
    print(
        "<!-- vibe:preflight: "
        f"spec={spec_name} target={target} blocking={len(blocking)} "
        f"advisory={len(advisories)} -->"
    )
    return 1 if blocking else 0


def _forward_path(current: str, target: str) -> list[str]:
    """Greedy forward lifecycle path from `current` to `target`.

    collect_gate_findings is single-hop (<current> -> <new>), so "what's
    still missing before done" must walk the lifecycle hop by hop:
    in-progress -> review -> released -> done. Backward transitions are
    never taken; returns [] when target is unreachable going forward.
    """
    path: list[str] = []
    status = current
    seen: set[str] = set()
    while status != target and status not in seen:
        seen.add(status)
        legal = ALLOWED_TRANSITIONS.get(status, set())
        try:
            start = _LIFECYCLE_ORDER.index(status)
        except ValueError:
            return []  # blocked/cancelled/superseded: no canonical path
        nxt = next(
            (c for c in _LIFECYCLE_ORDER[start + 1:] if c in legal), None
        )
        if nxt is None:
            return []
        path.append(nxt)
        status = nxt
    return path if status == target else []


def print_remaining_gates(
    project_root: str,
    spec_name: str,
    target: str = "done",
    max_lines: int = 8,
) -> None:
    """Choke-point preview: what hard gates remain before `target`.

    Called from commit.py when exactly one in-progress spec exists, so
    the agent sees "what's still missing" at the one point it cannot
    skip — instead of discovering it one advance rejection at a time.

    Contract (mirrors the five-source collector skip rules):
      - strictly read-only (mode="report"): no gate_stats row, no status
        change, no plan-digest refresh;
      - never raises past its caller silently: any failure prints one
        ⏭️ line (visible skip, never a fake green, never a block);
      - VIBE_SKIP_GATE_PREVIEW=1 opts out entirely (noise escape hatch);
      - line budget: header + <=max_lines-2 findings + tail, per the
        commit-path token discipline.
    """
    if os.environ.get("VIBE_SKIP_GATE_PREVIEW") == "1":
        return
    try:
        spec_file = os.path.join(
            project_root, ".agents", "specs", f"{spec_name}.md"
        )
        if not os.path.exists(spec_file):
            print(f"  ⏭️ 剩余硬门预览跳过: spec 不存在 {spec_name}")
            return
        with open(spec_file, encoding="utf-8") as fh:
            content = fh.read()
        current_match = re.search(
            r"^>\s*状态:\s*(\S+)",
            strip_html_comments(content),
            re.MULTILINE,
        )
        current_status = current_match.group(1) if current_match else "draft"
        base_status = (
            re.sub(r"[^\x00-\x7f].*$", "", current_status) or current_status
        )
        if base_status == target:
            return  # nothing left to preview
        path = _forward_path(base_status, target)
        if not path:
            print(
                f"  ⏭️ 剩余硬门预览跳过: {base_status} 前向无法到达 {target}"
            )
            return

        workflow, _ = set_status.ensure_workflow(project_root)
        profile = set_status.risk_profile(project_root, content)
        metadata_fields = set_status.spec_metadata(content)

        findings: list[tuple[str, GateFinding]] = []
        seen_msgs: set[str] = set()
        status = base_status
        for nxt in path:
            hop = set_status.collect_gate_findings(
                project_root, spec_name, content, status, nxt,
                workflow, profile, metadata_fields,
                actor="", role="", force_reason="",
                mode="report",
            )
            for f in hop:
                # Cross-hop dedup: the same requirement (e.g. approved
                # review) is re-checked at every later hop; showing it
                # once at its EARLIEST hop avoids cascading noise.
                if f.blocking and f.message not in seen_msgs:
                    seen_msgs.add(f.message)
                    findings.append((f"{status}→{nxt}", f))
            status = nxt

        if not findings:
            print(f"  ✅ 剩余硬门预览: 到 {target} 的硬门当前全部满足")
            return
        budget = max(1, max_lines - 2)
        print(f"  🗺️ 剩余硬门 ({base_status} → {target}): {len(findings)} 项待补:")
        for hop_label, f in findings[:budget]:
            first_line = (f.message or "").splitlines()[0] if f.message else f.code
            print(f"     [{hop_label}] ❌ {first_line}")
        if len(findings) > budget:
            print(f"     …另 {len(findings) - budget} 项未列")
        print(f"     💡 完整明细: vibe preflight . {spec_name}")
    except Exception as exc:  # preview must never break the commit path
        print(f"  ⏭️ 剩余硬门预览跳过: {type(exc).__name__}: {exc}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only advance preflight — list ALL gate blockers at once"
    )
    parser.add_argument("project_root")
    parser.add_argument("spec_name")
    parser.add_argument(
        "target", nargs="?", default=None,
        help="目标状态 (默认: 生命周期内的下一个合法状态)",
    )
    parser.add_argument("--actor", default="", help="模拟的 actor 身份")
    parser.add_argument("--role", default="", help="模拟的 role")
    args = parser.parse_args(argv)
    project_root = os.path.abspath(args.project_root)
    if not os.path.isdir(project_root):
        print(f"❌ 项目目录不存在: {project_root}")
        return 2
    return run_preflight(
        project_root, args.spec_name, args.target,
        actor=args.actor, role=args.role,
    )


if __name__ == "__main__":
    raise SystemExit(main())
