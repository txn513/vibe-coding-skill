#!/usr/bin/env python3
from __future__ import annotations
"""Read-only resume report: reconstruct where you left off.

Usage:
    python3 resume_report.py <project_root> [--spec NAME] [--json] [--recent-commits N]

Design contract (see .agents/specs/... / plan v26):
- Strictly read-only: never writes files, never advances state, never calls
  the gate stack. It does NOT import project_status / archive_status /
  doctor_project / set_status (those drag in ensure_workflow() side effects).
- Only imports the pure text helpers spec_metadata / spec_last_touched from
  workflow_state. It must not call ensure_workflow / risk_profile.
- The next-step is a deterministic read-only rule table. It is advisory;
  the authoritative gate verdict always comes from `vibe next`.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# Pure text helpers only. Importing these does not mutate anything.
from workflow_state import spec_metadata, spec_last_touched

VALID_STATUSES = [
    "draft", "spec-ready", "in-progress", "review", "released", "done",
    "blocked", "cancelled", "superseded",
]

# Focus priority: released > review > in-progress > blocked > spec-ready >
# draft > done > cancelled > superseded.
FOCUS_PRIORITY = [
    "released", "review", "in-progress", "blocked", "spec-ready", "draft",
    "done", "cancelled", "superseded",
]
TERMINAL_STATUSES = {"done", "released", "cancelled", "superseded"}

RISK_RANK = {"high": 0, "medium": 1, "low": 2}

EVIDENCE_WHITELIST = {
    "verify.md", "observe.md", "release.md",
    "verify-reproduction.md", "verify-fix-regression.md",
}

DEGRADABLE_SOURCES = {"git", "activity", "spec_parse", "plan_parse", "review_parse"}

STATUS_LINE_RE = re.compile(r"^>\s*状态:\s*(\S+)", re.MULTILINE)


# --------------------------------------------------------------------------
# Data sources (all read-only)
# --------------------------------------------------------------------------

def _normalize_risk(value: str | None) -> str:
    """Normalize a risk field to one of high/medium/low (strip annotations)."""
    if not value:
        return "medium"
    m = re.match(r"\s*(high|medium|low)", value.strip().lower())
    return m.group(1) if m else "medium"

def _read_specs(agents_dir: Path, degraded: list[str]) -> list[dict]:
    """Return [{name, status, risk, content}] for every parseable spec."""
    specs_dir = agents_dir / "specs"
    results = []
    if not specs_dir.is_dir():
        return results
    for path in sorted(specs_dir.glob("*.md")):
        try:
            content = path.read_text(encoding="utf-8")
            m = STATUS_LINE_RE.search(content)
            if not m:
                raise ValueError("no status line")
            status = m.group(1).strip().rstrip("*")
            meta = spec_metadata(content)
            results.append({
                "name": path.stem,
                "status": status,
                "risk": _normalize_risk(meta.get("risk")),
                "content": content,
                "last_touched": spec_last_touched(content),
            })
        except Exception:
            if "spec_parse" not in degraded:
                degraded.append("spec_parse")
            continue
    return results


def _extract_task_section(content: str) -> str | None:
    """Return the body of a '## 任务列表' section, or None."""
    lines = content.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^##\s+任务列表\s*$", line.strip()):
            start = i + 1
            break
    if start is None:
        return None
    body = []
    for line in lines[start:]:
        if re.match(r"^##\s", line):
            break
        body.append(line)
    return "\n".join(body)


_NON_TASK_SECTION_RE = re.compile(r"^(?:前置检查|验证门禁|验收$|checklist)", re.IGNORECASE)


def _fallback_task_count(content: str) -> tuple[int, int]:
    """Count checkboxes outside non-task sections.

    Skips sections whose heading starts with 前置检查 / 验证门禁, is exactly
    验收, or matches ^checklist. `## 验收标准` is NOT excluded.
    done counts [x]/[X]; total counts any [.]. Intentionally broader than
    project_status._list_plans (which only counts lowercase [x]).
    """
    lines = content.splitlines()
    done = total = 0
    include = True
    for line in lines:
        m = re.match(r"^##\s+(.*)$", line)
        if m:
            include = not bool(_NON_TASK_SECTION_RE.match(m.group(1).strip()))
            continue
        if not include:
            continue
        if re.match(r"^\s*- \[[xX]\]", line):
            done += 1
            total += 1
        elif re.match(r"^\s*- \[.\]", line):
            total += 1
    return done, total


def _plan_breakpoint(agents_dir: Path, spec: str, degraded: list[str]) -> dict | None:
    """Plan progress. source in {task-section, fallback, missing}."""
    path = agents_dir / "plans" / f"{spec}.md"
    if not path.is_file():
        if "plan_parse" not in degraded:
            degraded.append("plan_parse")
        return {"done": 0, "total": 0, "current_task": None, "source": "missing"}
    try:
        content = path.read_text(encoding="utf-8")
    except Exception:
        if "plan_parse" not in degraded:
            degraded.append("plan_parse")
        return {"done": 0, "total": 0, "current_task": None, "source": "missing"}

    section = _extract_task_section(content)
    if section is not None:
        done = len(re.findall(r"^\s*- \[[xX]\]", section, re.MULTILINE))
        total = len(re.findall(r"^\s*- \[.\]", section, re.MULTILINE))
        source = "task-section"
        body = section
    else:
        done, total = _fallback_task_count(content)
        source = "fallback"
        body = content

    current = None
    for line in body.splitlines():
        if re.match(r"^\s*- \[ \]", line):
            current = re.sub(r"^\s*- \[ \]\s*", "", line).strip()
            break
    return {
        "done": done,
        "total": total,
        "current_task": current,
        "source": source,
    }


def _evidence_present(agents_dir: Path, spec: str) -> bool:
    d = agents_dir / "evidence" / spec
    if d.is_dir():
        for p in d.rglob("*.md"):
            try:
                rel = p.relative_to(d)
            except ValueError:
                continue
            if any(part.startswith(".") for part in rel.parts):
                continue
            if p.name in EVIDENCE_WHITELIST:
                return True
        return False  # dir exists -> no flat fallback
    return (agents_dir / "evidence" / f"{spec}.md").exists()


def _review_present(agents_dir: Path, spec: str, degraded: list[str]) -> bool:
    reviews_dir = agents_dir / "reviews"
    if not reviews_dir.is_dir():
        return False
    for path in sorted(reviews_dir.glob("review-*.md")):
        try:
            head = "\n".join(path.read_text(encoding="utf-8").splitlines()[:40])
        except Exception:
            if "review_parse" not in degraded:
                degraded.append("review_parse")
            continue
        if re.search(rf"^>\s*规格:\s*{re.escape(spec)}\b", head, re.MULTILINE):
            return True
    return False


def _retro_present(agents_dir: Path, spec: str) -> bool:
    return (agents_dir / "retros" / f"{spec}.md").exists()


def _read_artifacts(agents_dir: Path, spec: str, degraded: list[str]) -> dict:
    return {
        "plan": (agents_dir / "plans" / f"{spec}.md").is_file(),
        "evidence": _evidence_present(agents_dir, spec),
        "review": _review_present(agents_dir, spec, degraded),
        "retro": _retro_present(agents_dir, spec),
    }


def _read_activity(agents_dir: Path, degraded: list[str]) -> tuple[str | None, list[dict]]:
    path = agents_dir / "activity.md"
    if not path.is_file():
        if "activity" not in degraded:
            degraded.append("activity")
        return None, []
    try:
        content = path.read_text(encoding="utf-8")
    except Exception:
        if "activity" not in degraded:
            degraded.append("activity")
        return None, []
    pattern = re.compile(
        r"^-\s*\*\*([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} UTC)\*\*\s*(.*)$",
        re.MULTILINE,
    )
    entries = [{"timestamp": ts, "text": txt.strip()} for ts, txt in pattern.findall(content)]
    if not entries:
        if "activity" not in degraded:
            degraded.append("activity")
        return None, []
    return entries[-1]["timestamp"], entries[-5:]


def _parse_commits(raw: str) -> list[dict]:
    commits = []
    for entry in raw.split("\x00COMMIT\x00"):
        entry = entry.strip("\n")
        if not entry:
            continue
        parts = entry.split("\x00", 3)
        if len(parts) < 4:
            parts += [""] * (4 - len(parts))
        files = [f for f in parts[3].splitlines() if f.strip()]
        commits.append({
            "hash": parts[0].strip(),
            "subject": parts[1].strip(),
            "body": parts[2].strip(),
            "files": files,
        })
    return commits


def _read_commits(project_root: Path, limit: int, degraded: list[str]) -> list[dict]:
    if limit <= 0:
        return []
    cmd = [
        "git", "-c", "core.quotepath=false", "log", "--no-merges",
        "--name-only", "--format=%x00COMMIT%x00%H%x00%s%x00%b%x00",
        "-n", str(limit),
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=str(project_root), capture_output=True, text=True, timeout=15,
        )
        if proc.returncode != 0:
            if "git" not in degraded:
                degraded.append("git")
            return []
        return _parse_commits(proc.stdout)
    except Exception:
        if "git" not in degraded:
            degraded.append("git")
        return []


# --------------------------------------------------------------------------
# Focus + next-step rule table
# --------------------------------------------------------------------------

def _select_focus(specs: list[dict]) -> dict | None:
    active = [s for s in specs if s["status"] not in TERMINAL_STATUSES]
    if not active:
        return None

    def sort_key(s):
        status_rank = FOCUS_PRIORITY.index(s["status"]) if s["status"] in FOCUS_PRIORITY else len(FOCUS_PRIORITY)
        return (status_rank, RISK_RANK.get(s["risk"], 1), s["name"])

    return sorted(active, key=sort_key)[0]


def _next_step(focus: dict | None, plan: dict | None, artifacts: dict | None) -> dict:
    """Deterministic read-only rule table. Returns action/reason/blockers."""
    blockers: list[str] = []

    if focus is None:
        return {
            "action": "查看最近交付上下文，确认是否需要新 spec",
            "reason": "当前无 active spec",
            "guidance_path": "vibe next",
            "blockers": blockers,
        }

    status = focus["status"]

    if status == "draft":
        return {"action": "完成 spec 并推进到 spec-ready", "reason": "spec 仍在 draft",
                "guidance_path": "vibe next", "blockers": blockers}

    if status == "spec-ready":
        if not (artifacts or {}).get("plan"):
            return {"action": "生成实施 plan", "reason": "spec-ready 缺 plan",
                    "guidance_path": "vibe next", "blockers": blockers}
        return {"action": "推进 spec 到 in-progress", "reason": "spec-ready 且 plan 已存在",
                "guidance_path": "vibe next", "blockers": blockers}

    if status == "in-progress":
        if artifacts and not artifacts.get("retro"):
            pass  # retro only matters at terminal states
        source = (plan or {}).get("source")
        if source == "missing":
            return {"action": "补齐实施 plan", "reason": "in-progress 但 plan 不存在",
                    "guidance_path": "vibe next", "blockers": blockers}
        if plan and plan["total"] == 0:
            return {"action": "补齐 plan 任务列表", "reason": "plan 存在但没有可执行任务项",
                    "guidance_path": "vibe next", "blockers": blockers}
        if plan and plan["done"] < plan["total"]:
            suffix = "（任务区间为回退解析）" if source == "fallback" else ""
            return {"action": "继续执行 plan 当前任务",
                    "reason": f"plan 尚未完成{suffix}",
                    "guidance_path": "vibe next", "blockers": blockers}
        # plan complete
        if (artifacts or {}).get("evidence"):
            return {"action": "推进 spec 到 review", "reason": "plan 已完成且 evidence 已记录",
                    "guidance_path": "vibe next", "blockers": blockers}
        return {"action": "记录 verify 证据", "reason": "plan 已完成但缺 evidence",
                "guidance_path": "vibe next", "blockers": blockers}

    if status == "review":
        if not (artifacts or {}).get("review"):
            if artifacts and not artifacts.get("retro"):
                blockers.append("缺 retro")
            return {"action": "运行独立 reviewer 并记录结论", "reason": "review 阶段缺审查产物",
                    "guidance_path": "vibe next", "blockers": blockers}
        if artifacts and not artifacts.get("retro"):
            blockers.append("缺 retro")
        return {"action": "处理审查结论并推进", "reason": "review 结论待处理",
                "guidance_path": "vibe next", "blockers": blockers}

    if status == "blocked":
        return {"action": "解决阻塞项后恢复推进", "reason": "状态为 blocked",
                "guidance_path": "vibe next", "blockers": blockers}

    if status in ("done", "released"):
        if not (artifacts or {}).get("retro"):
            blockers.append("缺 retro")
            return {"action": "补写 retro", "reason": "完成态缺回顾",
                    "guidance_path": "vibe next", "blockers": blockers}
        return {"action": "复盘该交付并开始下一个 spec", "reason": "该 spec 已交付完成",
                "guidance_path": "vibe next", "blockers": blockers}

    if status in ("cancelled", "superseded"):
        return {"action": "查看最近交付上下文，确认是否需要新 spec",
                "reason": "该 spec 已终止",
                "guidance_path": "vibe next", "blockers": blockers}

    return {"action": "用 vibe next 获取权威下一步", "reason": "只读规则未覆盖该状态",
            "guidance_path": "vibe next", "blockers": blockers}


# --------------------------------------------------------------------------
# Commit association
# --------------------------------------------------------------------------

def _commit_relevant(commit: dict, spec: str) -> bool:
    low_subject = commit["subject"].lower()
    low_body = commit["body"].lower()
    if spec.lower() in low_subject or spec.lower() in low_body:
        return True
    prefixes = [
        f".agents/specs/{spec}.md",
        f".agents/plans/{spec}.md",
        f".agents/evidence/{spec}/",
        f".agents/retros/{spec}.md",
    ]
    for path in commit["files"]:
        for prefix in prefixes:
            if path == prefix or path.startswith(prefix if prefix.endswith("/") else prefix + "/"):
                return True
    if re.search(rf"(?mi)^\s*spec:\s*{re.escape(spec)}\s*$", commit["body"]):
        return True
    return False


# --------------------------------------------------------------------------
# Report assembly
# --------------------------------------------------------------------------

def _gap_text(last_iso: datetime | None, now: datetime) -> str:
    if last_iso is None:
        return "未知"
    delta = now - last_iso
    secs = int(delta.total_seconds())
    if secs < 0:
        secs = 0
    if secs < 3600:
        return f"{secs // 60} 分钟"
    if secs < 86400:
        return f"{secs // 3600} 小时"
    return f"{secs // 86400} 天"


def _activity_dt(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%d %H:%M UTC").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def build_resume_report(project_root: str, spec: str | None = None,
                        recent_commits: int = 5, now: datetime | None = None) -> dict:
    project_root = os.path.abspath(project_root)
    agents_dir = Path(project_root) / ".agents"
    now = now or datetime.now(timezone.utc)
    degraded: list[str] = []

    if not agents_dir.is_dir():
        report = {
            "project_root": project_root,
            "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "last_activity": None,
            "focus": None,
            "plan": None,
            "artifacts": None,
            "next": _next_step(None, None, None),
            "project_tip": "vibe status",
            "confidence": "low",
            "degraded_sources": ["spec_parse"],
        }
        return report

    specs = _read_specs(agents_dir, degraded)

    if spec is not None:
        match = next((s for s in specs if s["name"] == spec), None)
        if match is None:
            raise SystemExit(2)
        focus_spec = match
    else:
        focus_spec = _select_focus(specs)

    last_activity, activity_entries = _read_activity(agents_dir, degraded)
    commits = _read_commits(Path(project_root), recent_commits, degraded)

    if focus_spec is None:
        plan = None
        artifacts = None
        focus_json = None
    else:
        plan = _plan_breakpoint(agents_dir, focus_spec["name"], degraded)
        artifacts = _read_artifacts(agents_dir, focus_spec["name"], degraded)
        focus_json = {
            "spec": focus_spec["name"],
            "status": focus_spec["status"],
            "risk": focus_spec["risk"],
        }

    next_step = _next_step(focus_spec, plan, artifacts)

    # confidence
    spec_ok = bool(specs) if focus_spec is None else True
    plan_ok = plan is None or plan["source"] != "missing"
    activity_ok = last_activity is not None
    if not specs:
        confidence = "low"
    elif spec_ok and plan_ok and activity_ok:
        confidence = "high"
    else:
        confidence = "medium"

    if focus_json is None or confidence == "low":
        project_tip = "vibe status"
    else:
        project_tip = None

    # relevant commits for focus
    if focus_spec is not None:
        relevant = [c for c in commits if _commit_relevant(c, focus_spec["name"])]
    else:
        relevant = []
    shown = relevant[:3] if relevant else commits[:1]
    shown_marked = [
        {"hash": c["hash"][:12], "subject": c["subject"], "relevant": c in relevant}
        for c in shown
    ]

    return {
        "project_root": project_root,
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last_activity": last_activity,
        "gap": _gap_text(
            _activity_dt(last_activity)
            or (spec_last_touched(focus_spec["content"]) if focus_spec else None),
            now,
        ),
        "focus": focus_json,
        "plan": plan,
        "artifacts": artifacts,
        "next": next_step,
        "project_tip": project_tip,
        "confidence": confidence,
        "degraded_sources": degraded,
        "activity": activity_entries,
        "commits": shown_marked,
    }


def print_resume_report(report: dict) -> None:
    print("## RESUME")
    print()
    print(f"项目: {os.path.basename(report['project_root'])}")
    activity = report.get("last_activity") or "未知"
    gap = report.get("gap", "未知")
    print(f"上次 activity: {activity}（{gap} 前）")
    focus = report.get("focus")
    if focus:
        print(f"聚焦任务: {focus['spec']} | 状态: {focus['status']} | 风险: {focus['risk']}")
    else:
        print("聚焦任务: 无 active spec")
    print(f"恢复置信度: {report['confidence']}")

    plan = report.get("plan")
    if plan:
        print()
        print("### 当前断点")
        print(f"Plan: {plan['done']}/{plan['total']}（来源: {plan['source']}）")
        if plan.get("current_task"):
            print(f"- 当前: {plan['current_task']}")

    artifacts = report.get("artifacts")
    if artifacts:
        print()
        print("### 已有产物")
        marks = " ".join(
            f"{k} {'✓' if v else '✗'}" for k, v in artifacts.items()
        )
        print(marks)

    nxt = report["next"]
    print()
    print("### 下一步")
    print(f"动作: {nxt['action']}")
    print(f"依据: {nxt['reason']}")
    print(f"规范入口: {nxt['guidance_path']} --brief（诊断时才用全量）")
    if nxt.get("blockers"):
        print(f"阻塞项: {', '.join(nxt['blockers'])}")
    print()
    print("> 下一步为只读推断；权威门禁结论以 `vibe next --brief` 为准 "
          "（同一个门禁结论，实测输出 6.7KB → 1.1KB）。")
    if report.get("project_tip"):
        print(f"> 项目级优先级提示入口: {report['project_tip']}")
    if report.get("degraded_sources"):
        print(f"> 降级数据源: {', '.join(report['degraded_sources'])}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only resume report")
    parser.add_argument("project_root")
    parser.add_argument("--spec", default=None)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--recent-commits", type=int, choices=range(0, 21), default=5,
                        metavar="0-20")
    args = parser.parse_args(argv)

    report = build_resume_report(
        args.project_root, spec=args.spec, recent_commits=args.recent_commits,
    )
    if args.json:
        printable = {k: v for k, v in report.items() if k not in ("activity", "commits")}
        printable["commits"] = report.get("commits", [])
        print(json.dumps(printable, ensure_ascii=False, indent=2))
    else:
        print_resume_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
