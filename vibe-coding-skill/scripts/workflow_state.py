#!/usr/bin/env python3
"""Project-local workflow schema and migration helpers."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from common import (
    DEFAULT_SPEC_TYPE,
    atomic_write_json,
    parse_spec_risk,
    parse_spec_type,
)

SCHEMA_VERSION = 11


def default_workflow(project_name: str) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "project_id": project_name,
        "roles": {
            "owner": "",
            "builder": "",
            "reviewer": "",
            "releaser": "",
            "observer": "",
            "override_approver": "",
        },
        "risk_profiles": {
            "low": {
                "require_plan": False,
                "require_verify": True,
                "require_review": True,
                "require_release": False,
                "require_observe": False,
                "require_role_separation": False,
                "require_clean_worktree": False,
            },
            "medium": {
                "require_plan": True,
                "require_verify": True,
                "require_review": True,
                "require_release": True,
                "require_observe": False,
                "require_role_separation": False,
                "require_clean_worktree": False,
            },
            "high": {
                "require_plan": True,
                "require_verify": True,
                "require_review": True,
                "require_release": True,
                "require_observe": True,
                "require_role_separation": True,
                "require_clean_worktree": True,
            },
        },
        "commands": {"verify": [], "verify_scope": [], "verify_full": [], "release": [], "observe": []},
        "model_tiers": {},
        "repositories": [],
        "archive": {
            "thresholds_days": {
                "evidence": 90,
                "rule_unreferenced": 180,
                "spec_untouched": 365,
            },
            "scan_paths": [
                ".agents/specs",
                ".agents/evidence",
                ".agents/rules",
            ],
            "exclude_paths": [
                ".agents/archive",
            ],
        },
        "stage_stall_sla": {
            "low_hours": 72,
            "medium_hours": 24,
            "high_hours": 8,
        },
        "risk_required_rules": {
            "high": [],
            "medium": [],
            "low": [],
        },
        "review_separation": {
            "required_for": ["high"],
        },
        "bugs": {
            "inbox": False,
            "ledger": False,
        },
        "plan_eval": {
            "required": False,
            "max_rounds": 5,
        },
    }


def ensure_workflow(project_root: str) -> tuple[dict, bool]:
    root = Path(project_root)
    path = root / ".agents" / "workflow.json"
    if not path.exists():
        value = default_workflow(root.name)
        atomic_write_json(path, value)
        return value, True
    value = json.loads(path.read_text(encoding="utf-8"))
    changed = migrate(value, root.name)
    if changed:
        atomic_write_json(path, value)
    return value, changed


def migrate(value: dict, project_name: str) -> bool:
    changed = False
    defaults = default_workflow(project_name)
    for key in (
        "project_id", "roles", "risk_profiles", "commands", "model_tiers",
        "repositories", "archive", "stage_stall_sla", "risk_required_rules",
        "review_separation", "bugs", "plan_eval",
    ):
        if key not in value:
            value[key] = defaults[key]
            changed = True
    for role, default in defaults["roles"].items():
        if role not in value["roles"]:
            value["roles"][role] = default
            changed = True
    for phase, default in defaults["commands"].items():
        if phase not in value["commands"]:
            value["commands"][phase] = default
            changed = True
    for risk, profile in defaults["risk_profiles"].items():
        if risk not in value["risk_profiles"]:
            value["risk_profiles"][risk] = profile
            changed = True
        else:
            for key, default in profile.items():
                if key not in value["risk_profiles"][risk]:
                    value["risk_profiles"][risk][key] = default
                    changed = True
    # Migration: features.inbox (Rule 65 v1) was renamed to bugs.inbox (Rule 65 v2).
    # If a project already has features.inbox = True, copy it to bugs.inbox so the
    # inbox opt-in is preserved across the rename, then drop the legacy features dict.
    legacy_features = value.get("features")
    if isinstance(legacy_features, dict) and "inbox" in legacy_features:
        legacy_inbox = bool(legacy_features.get("inbox"))
        bugs_block = value.setdefault("bugs", {})
        if not isinstance(bugs_block, dict):
            bugs_block = {}
            value["bugs"] = bugs_block
        # Always overwrite the default False with the legacy value so opt-in
        # is preserved across the rename. The default loop above already added
        # bugs.inbox = False, so we set it unconditionally here.
        bugs_block["inbox"] = legacy_inbox
        changed = True
        # Drop legacy features dict (was only ever used for inbox).
        value.pop("features", None)
        changed = True
    # Deep merge: ensure bugs.ledger exists (added in schema 11)
    bugs_block = value.get("bugs", {})
    if isinstance(bugs_block, dict) and "ledger" not in bugs_block:
        bugs_block["ledger"] = False
        changed = True

    if value.get("schema_version") != SCHEMA_VERSION:
        value["schema_version"] = SCHEMA_VERSION
        changed = True
    return changed


def configured_commands(workflow: dict, phase: str) -> list[list[str]]:
    """Normalize project commands to argv lists without invoking a shell."""
    commands = workflow.get("commands", {}).get(phase, [])
    normalized = []
    for command in commands if isinstance(commands, list) else []:
        if isinstance(command, str):
            argv = shlex.split(command)
        elif isinstance(command, list) and all(isinstance(part, str) for part in command):
            argv = command
        elif isinstance(command, dict) and isinstance(command.get("command"), list) and all(isinstance(part, str) for part in command["command"]):
            argv = command["command"]
        else:
            continue
        if argv:
            # 2026-08-05: shell operators in an argv list are NOT executed
            # by subprocess.run(shell=False). They become literal arguments
            # (or the command fails), so a workflow command like
            # ["pytest && echo done"] silently does not run the whole
            # pipeline. Print a warning so the project can switch to
            # ["bash", "-c", "pytest && echo done"].
            # bash -c / sh -c wrappers ARE the documented fix: the operator
            # lives in the shell string and is interpreted correctly, so do
            # not warn for them.
            if argv[:2] == ["bash", "-c"] or argv[:2] == ["sh", "-c"]:
                normalized.append(argv)
                continue
            shell_ops = [op for op in ("&&", "||", ";") if any(op in part for part in argv)]
            if shell_ops:
                print(
                    f"⚠️  workflow.json {phase} 命令含 shell 操作符 "
                    f"({' '.join(shell_ops)})，subprocess 不会解释它们。"
                    ' 若想执行管道，请写成 ["bash", "-c", "<完整命令>"]。'
                )
            normalized.append(argv)
    return normalized


def dependency_cycles(project_root: str) -> list[list[str]]:
    """Return dependency cycles found among project specs."""
    specs_dir = Path(project_root) / ".agents" / "specs"
    graph: dict[str, list[str]] = {}
    if specs_dir.exists():
        for path in specs_dir.glob("*.md"):
            if path.name.endswith("-amendments.md"):
                continue
            graph[path.stem] = spec_metadata(path.read_text(encoding="utf-8"))["dependencies"]

    cycles: list[list[str]] = []
    visiting: list[str] = []
    visited: set[str] = set()

    def visit(node: str) -> None:
        if node in visiting:
            cycle = visiting[visiting.index(node):] + [node]
            if cycle not in cycles:
                cycles.append(cycle)
            return
        if node in visited or node not in graph:
            return
        visiting.append(node)
        for dependency in graph[node]:
            visit(dependency)
        visiting.pop()
        visited.add(node)

    for node in graph:
        visit(node)
    return cycles


def spec_metadata(content: str) -> dict:
    import re

    def field(name: str, default: str = "") -> str:
        # Take first token only, filtering out parenthetical annotations
        # e.g. "> 风险: low（CSS 修复）" → "low", not "low（CSS 修复）"
        match = re.search(rf"^>\s*{re.escape(name)}:\s*(\S+)", content, re.MULTILINE)
        return match.group(1).strip().rstrip("*").rstrip(":") if match else default

    def rest_of_line(name: str, default: str = "") -> str:
        # Whole value, spaces preserved. Needed for fields whose legal value
        # itself contains a space (e.g. "> 目标归属: 单 spec" — field() would
        # return just "单"). Trailing markdown emphasis is stripped.
        match = re.search(rf"^>\s*{re.escape(name)}:\s*(.+?)\s*$", content, re.MULTILINE)
        return match.group(1).strip().strip("*").strip() if match else default

    dependencies = []
    for item in field("依赖", "无").replace("，", ",").split(","):
        item = item.strip()
        if not item or item.lower() in {"无", "无依赖", "none", "n/a"}:
            continue
        # Trim parenthetical status annotations: "foo (done)" → "foo"
        m = re.match(r"^(\S+?)\s*[（(].*$", item)
        if m:
            item = m.group(1)
        # Trim trailing status phrases: "foo 已 done" / "foo 已全部 released"
        item = re.sub(
            r"\s*(?:已\s*)?(?:全部\s*)?(?:done|released|完成|上线|交付)\s*$",
            "",
            item,
            flags=re.IGNORECASE,
        ).strip()
        dependencies.append(item)
    return {
        # 风险/类型走**单一解析入口**（2026-11-23）—— 不再各自写正则。
        # 旧口径：`field()` 用 `(\S+)` 捕获，括号注释没被剥离 →
        #   `> 风险: low（CSS 修复）` 实测得到 `low（CSS` → risk_profile() 落默认 medium
        #   → low spec 被当 medium 走独立评审门禁。
        # 读不到风险行 → 落默认 medium（与旧 `field("风险", "medium")` 一致）
        "risk": parse_spec_risk(content) or "medium",
        # 无类型行 → 落默认 feature（与旧 `field("类型", "feature")` 语义一致）
        "spec_type": parse_spec_type(content) or DEFAULT_SPEC_TYPE,
        "risk_confirmation": field("风险确认", "confirmed"),
        "owner": field("负责人", ""),
        "dependencies": dependencies,
        "release": field("发布组", ""),
        "regression_from": field("回归来源", ""),
        # Whole-line: legal values include a space ("单 spec").
        "goal_owner": rest_of_line("目标归属", ""),
    }


def spec_last_touched(content):
    import re
    from datetime import datetime, timezone
    m = re.search(r"^>\s*状态:\s*\S+(?:\s*\|\s*创建:\s*[^|]+)?\s*\|\s*更新:\s*(.+?)\s*$", content, re.MULTILINE)
    if not m: return None
    try: return datetime.strptime(m.group(1).strip(), "%Y-%m-%d %H:%M UTC").replace(tzinfo=timezone.utc)
    except ValueError: return None

def risk_profile(project_root: str, spec_content: str) -> dict:
    workflow, _ = ensure_workflow(project_root)
    risk = spec_metadata(spec_content)["risk"]
    return workflow["risk_profiles"].get(risk, workflow["risk_profiles"]["medium"])


def gate_sequence(profile: dict, workflow: dict | None = None) -> list[tuple[str, str]]:
    """Hard-gate sequence for a risk profile (single source of truth).

    Consumed by create_spec (full preview before creation) and set_status
    (remaining gates printed at the in-progress transition). The gate and
    `vibe preflight` share the underlying collector; this function shares
    the *sequence* so the three surfaces cannot drift apart.

    Returns (target_status, description) pairs in lifecycle order.
    `workflow` enables the Rule 71 plan-eval entry when plan_eval.required
    is configured for the project.
    """
    gates: list[tuple[str, str]] = [
        ("spec-ready", "规格 validate + 风险规则 readiness"),
    ]
    if profile.get("require_plan"):
        gates.append(("in-progress", "实施计划 digest 一致"))
    if workflow and (workflow.get("plan_eval") or {}).get("required"):
        gates.append(("in-progress", "独立方案评估循环 (Rule 71)"))
    if profile.get("require_verify"):
        gates.append(("review", "当前版本 verify 证据 (含 AC 引用 + digest 子集)"))
    if profile.get("require_review"):
        gates.append(("released", "approved 审查记录 (身份/separation)"))
    if profile.get("require_release"):
        gates.append(("released", "release 证据"))
    if profile.get("require_observe"):
        gates.append(("done", "observe 证据 + retro 实质自证 (Skill-R-D-69)"))
    return gates
