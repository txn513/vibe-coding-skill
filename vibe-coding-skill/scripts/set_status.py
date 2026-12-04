#!/usr/bin/env python3
from __future__ import annotations
"""Update a spec's status without manually editing markdown.

Usage:
    python3 set_status.py <project_root> <spec_name> <status>
    python3 set_status.py <project_root> <spec_name>          # shows current status

Valid statuses: draft, spec-ready, in-progress, review, done, blocked
"""

import argparse
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from common import (
    atomic_write,
    command_digest,
    git_snapshot,
    parse_spec_risk,
    project_context_digest,
    project_rule_status,
    review_provenance_status,
    set_spec_status,
    artifact_digest_matches,
    spec_ac_digest,
    spec_digest,
    spec_status,
    strip_html_comments,
    text_digest,
    validate_artifact_name,
)
from policy_sources import unresolved_conflicts
import generate_changelog
import advance_checklist
from workflow_state import (
    configured_commands,
    dependency_cycles,
    ensure_workflow,
    risk_profile,
    spec_metadata,
)
import doctor_project
import generate_plan

VALID_STATUSES = [
    "draft", "spec-ready", "in-progress", "review", "released", "done", "blocked",
    "cancelled", "superseded",
]

# S3 (SKILL-PROPOSAL-20261103-DONE-BUT-NOT-CLOSED): a bare `blocked` makes
# the next agent re-diagnose from scratch, and the unlock paths differ
# completely by category (find a decider vs find a device). Kind is stored
# as a `> Blocked-Kind:` line under the status line — never inside the
# status token itself (status parsers match `状态:\s*(\S+)` exactly).
BLOCKED_REASON_KINDS = {
    "acceptance-env",     # 验收环境不具备（真机/外网/特定账号）
    "external-dep",       # 外部依赖未就绪（第三方白名单/商店审核）
    "product-decision",   # 缺产品口径（定价/政策/体验取舍）
    "tech-blocked",       # 技术前提不成立
}
ALLOWED_TRANSITIONS = {
    "draft": {"spec-ready", "blocked", "cancelled", "superseded"},
    "spec-ready": {"draft", "in-progress", "blocked", "cancelled", "superseded"},
    "in-progress": {"spec-ready", "review", "blocked", "cancelled", "superseded"},
    "review": {"in-progress", "released", "done", "blocked", "cancelled", "superseded"},
    "released": {"done", "blocked", "cancelled", "superseded"},
    "blocked": {"draft", "spec-ready", "in-progress", "review", "released", "cancelled", "superseded"},
    "done": set(),
    "cancelled": set(),
    "superseded": set(),
}
PLAN_PROGRESS_WARNING_THRESHOLD = 80


def _is_critical_warning(warning):
    critical_keywords = [
        "retro gap",
        "reproduction",
        "runtime trace",
        "missing dependency",
    ]
    w_lower = warning.lower()
    return any(kw in w_lower for kw in critical_keywords)


# ---------------------------------------------------------------------------
# Gate finding collection (2026-11-14, preflight / full-report rework).
#
# The advance gate used to evaluate its checks serially with
# `print(❌); return None` at every blocker: an agent advancing to done
# with missing review AND release AND observe evidence saw one error per
# attempt and burned a full rework round on each. collect_gate_findings()
# now runs every check for the target status and returns them all, so:
#   - set_status() prints the FULL blocker list on rejection (one round
#     of fixes instead of N), and
#   - `vibe preflight <spec>` can evaluate the SAME code read-only
#     before the agent commits to the transition.
# Single source of truth: the gate and the preflight share this
# collector, so they cannot disagree (same discipline as
# _evidence_gap_reasons, 2026-10-21).
# ---------------------------------------------------------------------------
GATE_STATS_FILE = os.path.join(".agents", "gate_stats.jsonl")


class GateFinding:
    """One collected gate-check result."""

    __slots__ = ("code", "message", "detail", "blocking")

    def __init__(
        self,
        code: str,
        message: str,
        detail: str = "",
        blocking: bool = True,
    ):
        self.code = code
        self.message = message
        self.detail = detail
        self.blocking = blocking


def _record_gate_rejection(
    project_root: str,
    spec_name: str,
    target: str,
    findings: list[GateFinding],
) -> None:
    """Append one JSONL line per gate rejection (rework-rate baseline).

    Deliberately cheapest-possible telemetry: no aggregation, no lock,
    append-and-forget. Lets a project measure "advance rejections per
    week" before/after the full-report change instead of arguing about
    whether rework went down. Failure to write must never break the gate.
    """
    import json

    codes = [f.code for f in findings if f.blocking]
    if not codes:
        return
    path = os.path.join(project_root, GATE_STATS_FILE)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        entry = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "spec": spec_name,
            "target": target,
            "blocking": len(codes),
            "codes": codes,
        }
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _evidence_older_than_code(project_root: str, spec_name: str) -> str | None:
    """``released``/``done`` 前：evidence 的 mtime 必须晚于该 spec 最后一次**代码** commit。

    为什么需要（2026-11-25 真实事故，``fix-time-utc-residual-writes``）：
      evidence 录于 11:25，之后又落了 3 个 commit（11:32 / 11:46 / 12:07）却没重录 →
      独立评审 r3-B1 用 ``stat`` 一眼看穿「证据证的不是交付物」，
      并列出 AC13 段还是上一版的旧期望（2 passed，而实际交付是 29 例 / 13/13）。
      ``advance_checklist`` 的 13 条 ``_check_*`` **全是 advisory**（print 后不阻断）→ 挡不住。

    排除 ``.agents/``（关键）：治理资产（spec/review/retro/evidence）提交不改交付物。
      本次真实提交序列：代码 c1a45edc1(12:01) → evidence(12:08) → docs(12:21)。
      若把 docs 也算 → evidence(12:08) < commit(12:21) → **误拦正确做法**。

    fail-open（只在能确认「有更新的代码 commit」时才报）：
      · 无 ``Vibe-Commit`` 匹配 → 不查（旧 spec / 手写 commit 不能一上就红）
      · git 不可用 / 超时 / 非仓库 → 不查（门禁不能自己制造故障）
      · 无 evidence 目录 → 不查（上游 evidence-phase 检查会管）
    """
    import subprocess

    ev_dir = os.path.join(project_root, ".agents", "evidence", spec_name)
    if not os.path.isdir(ev_dir):
        return None
    try:
        proc = subprocess.run(
            [
                "git", "-C", project_root, "log", "-1", "--format=%ct",
                "--grep", f"Vibe-Commit:.*{spec_name}",
                "--", ".", ":(exclude).agents",
            ],
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return None
    try:
        code_ts = int(proc.stdout.strip().splitlines()[0])
    except (ValueError, IndexError):
        return None

    stale: list[tuple[str, float]] = []
    try:
        names = sorted(os.listdir(ev_dir))
    except OSError:
        return None
    for name in names:
        if not name.endswith(".md"):
            continue
        try:
            mtime = os.path.getmtime(os.path.join(ev_dir, name))
        except OSError:
            continue
        if mtime < code_ts:
            stale.append((name, mtime))
    if not stale:
        return None

    lines = []
    for name, mtime in stale:
        lines.append(
            f"   - .agents/evidence/{spec_name}/{name}: 录于 "
            f"{datetime.fromtimestamp(mtime, timezone.utc):%Y-%m-%d %H:%M} UTC，"
            f"但代码 commit 到 "
            f"{datetime.fromtimestamp(code_ts, timezone.utc):%Y-%m-%d %H:%M} UTC"
        )
    lines.append(
        "   💡 顺序必须是「代码全部提交 → spec 定稿 → **最后一次性**录全部 evidence」。\n"
        "      修法: `vibe evidence <root> <spec> verify passed ... --force-overwrite`\n"
        "      （只重录早于代码的那几个文件即可）"
    )
    return "\n".join(lines)


def collect_gate_findings(
    project_root: str,
    spec_name: str,
    content: str,
    current_status: str,
    new_status: str,
    workflow: dict,
    profile: dict,
    metadata_fields: dict,
    actor: str = "",
    role: str = "",
    force_reason: str = "",
    mode: str = "apply",
) -> list[GateFinding]:
    """Evaluate every hard gate for `<current_status> -> <new_status>`.

    Returns ALL blocking/advisory findings instead of stopping at the
    first one. mode="apply" (set_status) keeps the original auto-repair
    side effect (stale plan digest refresh); mode="report" (preflight)
    is strictly read-only and downgrades the auto-repairable check to an
    advisory. Transition legality is evaluated FIRST (it used to run
    last, after a pile of path-specific checks that were moot anyway).
    """
    findings: list[GateFinding] = []

    # -- transition legality (was the LAST check, now the first) ---------
    if new_status not in ALLOWED_TRANSITIONS.get(current_status, set()):
        allowed = ", ".join(sorted(ALLOWED_TRANSITIONS.get(current_status, set()))) or "无"
        findings.append(GateFinding(
            "illegal-transition",
            f"不允许的状态流转: {current_status} → {new_status}",
            "   💡 标准顺序: draft → spec-ready → in-progress → review → released → done\n"
            f"   当前可流转到: {allowed}\n"
            "   确实需要跳过流程时使用 --force",
        ))

    # -- spec-ready path --------------------------------------------------
    if new_status == "spec-ready":
        conflicts = unresolved_conflicts(
            Path(project_root), spec_name=spec_name, severity="high"
        )
        if conflicts:
            detail = "".join(
                f"   - {c.get('id')}: {c.get('topic')}\n" for c in conflicts
            ) + "   先明确适用规则并记录 resolution"
            findings.append(GateFinding(
                "policy-conflict",
                "存在影响当前规格的未解决高风险规范冲突",
                detail,
            ))
        if metadata_fields.get("risk_confirmation") != "confirmed":
            findings.append(GateFinding(
                "risk-not-confirmed",
                "需求变更后必须重新确认风险等级",
                "   使用 confirm_risk.py 记录风险等级和理由",
            ))
        import validate_spec

        validation = validate_spec.validate_spec(
            os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
        )
        if validation["errors"] or validation["warnings"]:
            detail_lines = []
            for issue in validation.get("issues", []):
                if issue["severity"] == "info":
                    continue
                detail_lines.append(f"   [{issue['severity']}] {issue['msg']}")
                for d in issue.get("detail", []):
                    detail_lines.append(f"      {d}")
            findings.append(GateFinding(
                "spec-not-ready",
                "规格尚未达到 spec-ready",
                "\n".join(detail_lines),
            ))
        rule_blockers = _check_risk_required_rules(project_root, content)
        if rule_blockers:
            findings.append(GateFinding(
                "risk-required-rules",
                "高风险 / 项目要求规则的 readiness 未通过:",
                "".join(f"   - {b}\n" for b in rule_blockers)
                + "   在 .agents/rules/ 补齐对应 rule 文件并标记为 adopted\n"
                "   (或在 workflow.json.risk_required_rules 里移除该 stem)",
            ))

    # -- in-progress path --------------------------------------------------
    if new_status == "in-progress":
        findings.extend(
            _goal_membership_findings(project_root, spec_name, metadata_fields)
        )
        if any(spec_name in cycle for cycle in dependency_cycles(project_root)):
            findings.append(GateFinding(
                "dependency-cycle",
                "规格依赖存在循环，必须先修复依赖图",
            ))
        if not _dependencies_done(project_root, metadata_fields["dependencies"]):
            findings.append(GateFinding(
                "dependencies-not-done",
                "规格依赖尚未全部完成",
            ))
        if profile["require_plan"]:
            plan_file = os.path.join(
                project_root, ".agents", "plans", f"{spec_name}.md"
            )
            if not os.path.exists(plan_file):
                findings.append(GateFinding(
                    "plan-missing",
                    "开始实施前必须先生成并确认实施计划",
                ))
            else:
                with open(plan_file, encoding="utf-8") as handle:
                    plan_content = handle.read()
                digest_match = re.search(
                    r"规格摘要:\s*([0-9a-f]{16})", plan_content
                )
                context_match = re.search(
                    r"上下文摘要:\s*([0-9a-f]{16})", plan_content
                )
                stale_plan = False
                if not digest_match or digest_match.group(1) != spec_digest(content):
                    stale_plan = True
                if not context_match or context_match.group(1) != project_context_digest(project_root):
                    stale_plan = True
                if stale_plan and mode == "apply":
                    # Original side effect: auto-refresh then re-judge.
                    refreshed = generate_plan.refresh_plan_digests_only(
                        project_root, spec_name
                    )
                    if refreshed:
                        with open(plan_file, encoding="utf-8") as handle:
                            plan_content = handle.read()
                        digest_match = re.search(
                            r"规格摘要:\s*([0-9a-f]{16})", plan_content
                        )
                        context_match = re.search(
                            r"上下文摘要:\s*([0-9a-f]{16})", plan_content
                        )
                if not digest_match or digest_match.group(1) != spec_digest(content):
                    if mode == "report" and stale_plan:
                        findings.append(GateFinding(
                            "plan-spec-digest-stale",
                            "实施计划对应的规格版本已过期",
                            "   (advisory: `vibe advance` 会自动刷新 plan digest 后重判，"
                            "单独只有这个问题时不阻塞)",
                            blocking=False,
                        ))
                    else:
                        findings.append(GateFinding(
                            "plan-spec-digest-stale",
                            "实施计划对应的规格版本已过期，请重新生成计划",
                        ))
                if not context_match or context_match.group(1) != project_context_digest(project_root):
                    findings.append(GateFinding(
                        "plan-context-digest-stale",
                        "项目规则或上下文已变化，请重新生成计划",
                    ))
                plan_eval_cfg = workflow.get("plan_eval", {}) or {}
                if plan_eval_cfg.get("required") and advance_checklist.plan_eval_required(
                    project_root, spec_name, content, plan_content,
                ):
                    mismatch_hint = advance_checklist.plan_eval_version_mismatch_hint(
                        project_root, spec_name, plan_content)
                    _conclusion, _eval_file = advance_checklist.plan_eval_latest_conclusion(
                        project_root, spec_name, plan_content)
                    _verdict_line = (
                        f"\n   机器读到的结论: {_conclusion}（{_eval_file}）"
                        if _conclusion else ""
                    )
                    findings.append(GateFinding(
                        "plan-eval-missing",
                        "high/medium-risk spec 需要完成独立方案评估循环 (Rule 71)",
                        "   至少 1 轮独立 APPROVED；如有修改必须升 Plan-Version 后重评，\n"
                        "   直到 APPROVED 且无修改。评估记录: .agents/reviews/review-<spec>-plan-vN.md"
                        + _verdict_line
                        + ("\n  " + mismatch_hint.lstrip("；") if mismatch_hint else ""),
                    ))
                # Rule Skill-R-D-88 —— plan 的技术断言必须标 M/S/U。
                # 只查「有没有这一段」而不是查「每条有没有标」：
                #   「技术断言」无法机械识别，逐条硬判只会逼出假标记（变形式门禁）。
                # 因此本项是 advisory；真正的执行点是 plan 评估：
                #   U 级断言无验证计划 = blocking（Rule Skill-R-D-88 第 2 款）。
                if "证据等级" not in plan_content:
                    findings.append(GateFinding(
                        "plan-claim-grades-missing",
                        "plan 缺「技术断言与证据等级」段 (Rule Skill-R-D-88)",
                        "   给每条技术断言标 M(实测) / S(源码) / U(未验证)；\n"
                        "   U 级必须写「未实测」+ 验证命令，且评估时视为 blocking。\n"
                        "   这一段由 templates/plan.md 提供 —— 用旧模板生成的 plan 需手工补。",
                        blocking=False,
                    ))
        if not _identity_matches(workflow, "builder", actor, role):
            findings.append(GateFinding(
                "builder-identity",
                "当前 actor 与项目配置的 builder 不一致",
                "   修复: 显式传身份，如:\n"
                f"     set_status.py . {spec_name} {new_status} "
                "--actor <你的ID> --role builder\n"
                "   或确认 workflow.json roles.builder 配置的 identity。",
            ))

    # -- review path --------------------------------------------------------
    if new_status == "review":
        if profile["require_verify"]:
            if metadata_fields.get("spec_type") == "bug":
                bug_ok, bug_reason = _has_bug_evidence(
                    project_root, spec_name, content, profile, workflow
                )
                if not bug_ok:
                    detail = ""
                    if bug_reason:
                        detail += f"   Bug 证据缺口: {bug_reason}\n"
                    for _purpose in ("reproduction", "fix-regression"):
                        _missing_d, _cfg_cmds = _missing_command_digests(
                            project_root, spec_name, "verify", workflow,
                            purpose=_purpose,
                        )
                        if _missing_d:
                            detail += (
                                f"   ⚠️ verify-{_purpose} Command-Digests 不匹配: "
                                f"{', '.join(_missing_d)}\n"
                            )
                            if _cfg_cmds:
                                detail += (
                                    f"      期望命令: "
                                    f"{' '.join(_cfg_cmds[0]) if _cfg_cmds else 'N/A'}\n"
                                )
                            detail += (
                                f"      修复: vibe evidence . {spec_name} verify passed "
                                f"--purpose {_purpose} --configured\n"
                            )
                    detail += (
                        "   💡 标准顺序: in-progress → record reproduction → "
                        "修复 bug → record fix-regression → review"
                    )
                    findings.append(GateFinding(
                        "bug-evidence-incomplete",
                        "Bug 进入审查前需要 reproduction 与 fix-regression 双向证据"
                        if not bug_reason
                        else f"Bug 进入审查前证据不完整: {bug_reason}",
                        detail,
                    ))
                else:
                    _emit_fix_state_advisory(project_root, spec_name)
            elif not _has_current_evidence(
                project_root, spec_name, content, "verify", profile, workflow
            ):
                detail_lines = [
                    f"   - {_gap}" for _gap in _evidence_gap_reasons(
                        project_root, spec_name, content, "verify", profile, workflow
                    )
                ]
                missing_ac = _missing_acceptance_criteria_references(
                    content,
                    _read_evidence(project_root, spec_name, "verify"),
                    metadata_fields.get("risk", "medium"),
                )
                if missing_ac:
                    detail_lines.append(
                        f"   verify 证据缺少验收标准引用: {', '.join(missing_ac)}"
                    )
                missing_digests, _configured = _missing_command_digests(
                    project_root, spec_name, "verify", workflow,
                )
                if missing_digests:
                    detail_lines.append(
                        f"   💡 Missing Command-Digests: {', '.join(missing_digests)}"
                    )
                    detail_lines.append(
                        f"   💡 工作区验证失败时 retry 路径: "
                        f"`vibe evidence {project_root} {spec_name} verify "
                        f"passed <...> --configured` 自动抓 workflow.json "
                        f"verify 命令 digest; "
                        f"或 `--purpose fix-regression --configured` (bug spec)"
                    )
                detail_lines.append(
                    "   使用 record_evidence.py 记录 passed 或 not-applicable"
                )
                findings.append(GateFinding(
                    "verify-evidence-missing",
                    "进入审查前需要当前规格版本的 verify 证据",
                    "\n".join(detail_lines),
                ))

    # -- released / done path ----------------------------------------------
    if new_status in {"released", "done"}:
        if profile["require_review"]:
            review_ok, review_reason = _has_approved_review(
                project_root, spec_name, content, profile, workflow,
                actor=actor, role=role, force_reason=force_reason or "",
            )
            if not review_ok:
                if review_reason:
                    detail = ""
                    if "Snapshot 已过期" in review_reason:
                        detail += (
                            "   5 段字段已齐；重跑 `vibe review` 生成新记录，再 "
                            "`vibe review-decision` 刷新 Snapshot/Created-At。\n"
                            "   ⚠️ 不要手改审查文件的元数据行（会破坏 Decision-Record 完整性）。\n"
                        )
                    elif "reviewer 身份不匹配" in review_reason:
                        detail += (
                            "   用 workflow.json roles.reviewer 配置的身份重跑 review-decision，"
                            "或把 roles.reviewer 改成审查记录中的身份\n"
                        )
                    else:
                        detail += (
                            "   调整 workflow.json.review_separation.required_for "
                            "或使用不同身份重审\n"
                        )
                    if "digest" in review_reason.lower() or "摘要" in review_reason:
                        detail += (
                            "   💡 Spec frontmatter 变更会导致 digest 不匹配，"
                            "需重跑 review-decision\n"
                        )
                    if "审查身份与构建者身份相同" in review_reason:
                        detail += (
                            "\n"
                            "   🛟 Single-actor escape hatch (no --force needed):\n"
                            "      vibe advance <spec> released \\\n"
                            "        --actor <your-identity> \\\n"
                            "        --role override_approver \\\n"
                            "        --reason \"single-actor self-review acknowledged\"\n"
                            "\n"
                            "   三条必备：(a) role 必须是 override_approver；\n"
                            "              (b) --reason 非空；\n"
                            "              (c) --actor 等于 workflow.json roles.override_approver。\n"
                        )
                    # S2a (2026-11-17): append a per-candidate table so the
                    # agent sees WHICH review file failed and WHY, instead of
                    # opening source to guess. Reuses the gate's own predicates.
                    candidates = _review_candidates_diagnostic(
                        project_root, spec_name, content
                    )
                    if candidates:
                        detail += (
                            "\n   🗂️  审查记录候选（本 spec）:\n"
                            + "\n".join(candidates)
                            + "\n   💡 过期/校验失败的记录请重跑 "
                            "`vibe review` + `vibe review-decision`；"
                            "不要手改元数据。\n"
                        )
                    findings.append(GateFinding(
                        "review-not-approved",
                        review_reason,
                        detail,
                    ))
                else:
                    findings.append(GateFinding(
                        "review-not-approved",
                        "标记 done 前需要一份结论为 approved 的关联审查记录",
                        "   先运行 generate_review.py，并由独立审查者填写结论\n"
                        "\n"
                        "   review-decision 必须填齐 5 段必备字段 (缺一段都过不了 review gate):\n"
                        "     1. > Decision-Record: <16-hex sha>  (record_review.py 自动算)\n"
                        "     2. | 结论: approved                    (或 changes-requested)\n"
                        "     3. - 结论依据: <file:line + 业务结论>  (含 grep / call-site / 影响面)\n"
                        "     4. - 已核对的验证证据: <evidence path 或 AC 引用>\n"
                        "     5. | Reviewer: <identity, 跟 builder 不同 (high-risk) 或相同可走 override>\n"
                        "\n"
                        "   命令: vibe review-decision <project> <spec> approved "
                        "\"<file:line 业务结论>\" \"<evidence/path 或 AC 引用>\" "
                        "--reviewer <identity>\n"
                        "   (advisory: 错误消息列出必填字段，避免 retry 几次才搞清楚 "
                        "record_review CLI 三参数)\n"
                        "<!-- vibe:review_decision_fields_remind: 5_fields -->",
                    ))
        if new_status == "released" and profile["require_release"] and not _has_current_evidence(
            project_root, spec_name, content, "release", profile, workflow
        ):
            detail_lines = [
                f"   - {_gap}" for _gap in _evidence_gap_reasons(
                    project_root, spec_name, content, "release", profile, workflow
                )
            ]
            detail_lines.append(
                "   使用 record_evidence.py 记录 passed 或 not-applicable"
            )
            findings.append(GateFinding(
                "release-evidence-missing",
                "标记 released 前需要当前规格版本的 release 证据",
                "\n".join(detail_lines),
            ))
        if new_status == "done":
            if profile["require_release"] and current_status != "released":
                findings.append(GateFinding(
                    "released-first",
                    "此风险等级要求先进入 released 状态",
                ))
            invalid_out_of_scope = _untagged_out_of_scope_items(content)
            if invalid_out_of_scope:
                findings.append(GateFinding(
                    "out-of-scope-untagged",
                    "标记 done 前需要为 Out of Scope 项标注去向",
                    "".join(
                        f"   - {item}\n" for item in invalid_out_of_scope[:5]
                    )
                    + "   使用 [included]、[follow-up: spec-id] 或 [abandoned]",
                ))
            # 2026-11-25（fix-time-utc-residual-writes r3-B1）—— evidence 必须晚于代码。
            #   advance_checklist 的 13 条 _check_* 全是 advisory，挡不住，故落到硬门禁。
            _stale_ev = _evidence_older_than_code(project_root, spec_name)
            if _stale_ev:
                findings.append(GateFinding(
                    "evidence-older-than-code",
                    "evidence 早于代码 commit —— 它证的不是当前交付物",
                    _stale_ev,
                ))
            if profile.get("require_observe", False) and not _has_current_evidence(
                project_root, spec_name, content, "observe", profile, workflow
            ):
                detail_lines = [
                    f"   - {_gap}" for _gap in _evidence_gap_reasons(
                        project_root, spec_name, content, "observe", profile, workflow
                    )
                ]
                missing_digests, _configured = _missing_command_digests(
                    project_root, spec_name, "observe", workflow,
                    purpose="standard",
                )
                if missing_digests:
                    detail_lines.append(
                        f"   💡 Missing Command-Digests: {', '.join(missing_digests)}"
                    )
                    detail_lines.append(
                        f"   💡 修复: 重跑 `vibe evidence {project_root} "
                        f"{spec_name} observe passed <...> --configured` "
                        f"自动抓 workflow.json observe 命令 digest"
                    )
                findings.append(GateFinding(
                    "observe-evidence-missing",
                    "标记 done 前需要当前版本的上线观察证据",
                    "\n".join(detail_lines),
                ))
            # 2026-07-22: Skill-R-D-69 retro self-proof audit check
            _retro_path = os.path.join(
                project_root, ".agents", "retros", f"{spec_name}.md"
            )
            if os.path.exists(_retro_path):
                with open(_retro_path, encoding="utf-8") as _rf:
                    _retro_content = _rf.read()
                if "实质合规自证" not in _retro_content:
                    findings.append(GateFinding(
                        "retro-selfproof-missing",
                        "retro 缺少'实质合规自证 (Skill-R-D-69)'段",
                        "   在 retro 中补充 5 条自检: evidence 命令真实执行 / review 真正独立 /\n"
                        "   observe 真实输出 / spec Fix Scope 一致 / AC 逐条验证\n"
                        "   缺失 = retro 不完整 = 阻塞 done",
                    ))
                else:
                    _lazy_patterns = [
                        r"evidence 命令是否真实执行.*:\s*是\s*$",
                        r"review 是否真正独立.*:\s*是\s*$",
                        r"AC 验证.*:\s*是\s*$",
                    ]
                    for _pat in _lazy_patterns:
                        if re.search(_pat, _retro_content, re.MULTILINE | re.IGNORECASE):
                            findings.append(GateFinding(
                                "retro-selfproof-lazy",
                                "retro Skill-R-D-69 自证段有敷衍回答（只填'是'无具体证据）",
                                "   每条自检必须附具体证据：命令 + 输出 + 文件引用\n"
                                "   示例: '是，跑了 pytest tests/ -v → 9/9 passed (exit 0)'",
                            ))
                            break

    return findings


def _print_gate_findings(findings: list[GateFinding]) -> None:
    """Print all findings in the legacy gate-output style."""
    for f in findings:
        print(f"❌ {f.message}")
        if f.detail:
            print(f.detail)
    if len(findings) > 1:
        print()
        print(
            f"ℹ️  本次共 {len(findings)} 项阻塞 — 以上已全部列出，修完再推，"
            "无需逐项重试。"
        )
        print(
            "   复查: `vibe preflight . <spec> <target>` 推进前预检全部门禁。"
        )


def _print_later_gates_hint(
    profile: dict,
    workflow: dict | None,
    new_status: str,
) -> None:
    """2026-11-17: on a gate rejection, print the remaining hard-gate
    sequence AFTER the failed transition, explicitly marked UNVERIFIED.

    Failure is an unavoidable choke point (unlike `vibe preflight`, which
    agents never run). Front-loading the full sequence here means the agent
    no longer discovers gates one transition at a time. The list reuses
    `workflow_state.gate_sequence` (the same single source as create_spec /
    in-progress preview / preflight), so adding a gate cannot make it drift.

    Never blocks; never claims the later gates passed ("尚未校验"). Purely
    additive output — no allow/reject predicate changes.
    """
    try:
        from workflow_state import gate_sequence

        seq = gate_sequence(profile, workflow)
        # Lifecycle order of status targets; gate_sequence may repeat a target
        # (e.g. in-progress appears for plan + Rule 71) — group descriptions
        # under each target for a compact display.
        order = ["spec-ready", "in-progress", "review", "released", "done"]
        try:
            from_idx = order.index(new_status) + 1
        except ValueError:
            from_idx = len(order)
        later = [t for t in order[from_idx:] if any(g[0] == t for g in seq)]
        if not later:
            return
        print()
        print("🗺️  后续硬门（尚未校验，提前给出，避免一跳一跳撞）:")
        for target in later:
            descs = [d for t, d in seq if t == target]
            print(f"   → {target}: {'；'.join(descs)}")
        print("   💡 想一次看全（含 details）: vibe preflight . <spec> <target>")
    except Exception:
        pass  # advisory hint must never break the gate rejection path


def set_status(
    project_root: str,
    spec_name: str,
    new_status: str | None = None,
    force: bool = False,
    force_reason: str | None = None,
    actor: str = "",
    role: str = "",
    auto_changelog: bool = False,
    changelog_version: str = "",
    allow_dirty: bool = False,
    no_checklist: bool = False,
    reason_kind: str = "",
) -> str | None:
    spec_name = validate_artifact_name(spec_name, "规格名称")
    spec_file = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
    if not os.path.exists(spec_file):
        print(f"❌ 规格不存在: {spec_file}")
        return None

    with open(spec_file) as f:
        content = f.read()
    workflow, _ = ensure_workflow(project_root)
    profile = risk_profile(project_root, content)
    metadata_fields = spec_metadata(content)

    # Extract current status (2026-11-15: strip comments + anchor — a
    # comment quoting `> 状态: ...` must never become the gate's input)
    # 2026-12-04: 改用集中解析器。真实 spec 头部会带注释后缀
    # （`in-progress（评审返工）`、`done（🔴 ...）`），裸正则取 `(\S+)` 会
    # 把这些整串当状态，于是 `ALLOWED_TRANSITIONS.get(整串)` 返回空集 →
    # 合法流转被报成「不允许的状态流转」。实测：
    #   > 状态: in-progress（评审返工） + advance → review
    #   → ❌ 不允许的状态流转: in-progress（评审返工） → review
    # 而同一仓里依赖检查（_dependency_done）与 preflight 各自写了 local
    # workaround（re.sub 去非 ASCII）——三处三套。集中到 spec_status()：
    # 它会 strip_html_comments + normalize_spec_status（取首个 ASCII 词）。
    current_status = spec_status(content)

    if new_status is None:
        # Just show current status
        status_icons = {
            "draft": "📝", "spec-ready": "✅", "in-progress": "🔨",
            "review": "👀", "done": "🎉", "blocked": "🚫"
        }
        icon = status_icons.get(current_status, "❓")
        print(f"{icon} {spec_name}: {current_status}")
        return current_status

    if new_status not in VALID_STATUSES:
        print(f"❌ 无效状态: {new_status}")
        print(f"   有效状态: {', '.join(VALID_STATUSES)}")
        return None

    if new_status == current_status:
        print(f"⚠️  状态未变: {spec_name} 已经是 {current_status}")
        return current_status

    # Pre-advance action checklist (advisory). Surfaces missing evidence,
    # high-risk reviewer-separation, dirty worktree, and stale plan digest
    # before the agent runs into a hard gate failure.
    if not no_checklist:
        advance_checklist.print_advance_checklist(
            project_root, spec_name, content, current_status, new_status,
            profile, workflow, actor, role,
            spec_type=metadata_fields.get("spec_type", ""),
        )

    # Doctor critical warnings advisory (2026-07-12).
    # Soft advisory: doesn't block advance, but surfaces project-level
    # debt so agents don't silently ignore it.
    if new_status and not no_checklist:
        try:
            doctor_result = doctor_project.doctor(project_root, budget_s=5.0)
            all_warnings = doctor_result.get("warnings", [])
            # R-D-160: a budget-skip must be visible even though it is not a
            # "critical" debt warning — never silently drop advisories.
            for w in all_warnings:
                if w.startswith("advisory skipped:"):
                    print(f"⚠️  {w}")
                    print("<!-- vibe:doctor_budget_skip: surfaced -->")
            critical = [w for w in all_warnings
                        if _is_critical_warning(w)]
            if critical:
                print()
                print(f"🚨 项目有 {len(critical)} 个关键 doctor 问题未处理 (推进 {spec_name} 前建议清理):")
                for w in critical[:3]:
                    print(f"   🔴 {w[:120]}")
                if len(critical) > 3:
                    print(f"   ... 还有 {len(critical) - 3} 个")
                print("   💡 运行: vibe doctor <project> 查看全部")
                print("   (advisory: 不阻塞 advance，但建议优先处理)")
                print()
        except Exception:
            pass

    if force and not (force_reason or "").strip():
        print("❌ 使用 --force 时必须通过 --reason 记录绕过原因")
        return None
    if force and (not actor.strip() or role != "override_approver"):
        print("❌ 使用 --force 时必须记录 actor 且 role 必须为 override_approver")
        return None
    if force and not _identity_matches(
        workflow, "override_approver", actor, role
    ):
        print("❌ 当前 actor 无权批准流程绕过")
        return None
    if new_status in {"cancelled", "superseded"} and not (force_reason or "").strip():
        print("❌ cancelled/superseded 必须通过 --reason 记录原因")
        return None

    # S3 (SKILL-PROPOSAL-20261103-DONE-BUT-NOT-CLOSED): blocked 分类
    if reason_kind and new_status != "blocked":
        print(f"❌ --reason-kind 仅在推进到 blocked 时有效（当前目标: {new_status}）")
        return None
    if new_status == "blocked":
        if reason_kind and reason_kind not in BLOCKED_REASON_KINDS:
            print(f"❌ 未知的 --reason-kind: {reason_kind}"
                  f"（可选: {', '.join(sorted(BLOCKED_REASON_KINDS))}）")
            return None
        if reason_kind and not (force_reason or "").strip():
            print("❌ --reason-kind 必须与 --reason 同用（分类之外还要写清具体卡点）")
            return None
        if not reason_kind and not no_checklist:
            print("ℹ️  建议 blocked 时给出分类 --reason-kind <kind>（不阻塞）:")
            print("     acceptance-env    验收环境不具备（真机/外网/特定账号）→ 写清缺什么、谁能提供")
            print("     external-dep      外部依赖未就绪（第三方白名单/商店审核）→ 写清卡在哪一方")
            print("     product-decision  缺产品口径（定价/政策/取舍）→ 写清要问的 1~2 个问题")
            print("     tech-blocked      技术前提不成立 → 写清复现证据")
            print("   不同分类的解锁路径完全不同，分类能让下一个 Agent 不必重新判断。")

    # Full-report gate evaluation (2026-11-14): every check for the
    # target status runs and ALL blockers are reported at once. The
    # collector is the single source of truth shared with
    # `vibe preflight`. --force keeps skipping every hard gate, exactly
    # as before.
    if not force:
        findings = collect_gate_findings(
            project_root, spec_name, content, current_status, new_status,
            workflow, profile, metadata_fields,
            actor=actor, role=role, force_reason=force_reason or "",
            mode="apply",
        )
        if any(f.blocking for f in findings):
            _print_gate_findings(findings)
            _print_later_gates_hint(profile, workflow, new_status)
            _record_gate_rejection(project_root, spec_name, new_status, findings)
            return None

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    content = set_spec_status(content, new_status, now)
    content = _apply_blocked_kind_line(content, new_status, reason_kind)

    atomic_write(spec_file, content)
    _record_activity(project_root, spec_name, current_status, new_status, actor, role, now)
    if force:
        _record_override(
            project_root,
            spec_name,
            current_status,
            new_status,
            force_reason or "",
            now,
        )
    elif new_status in {"cancelled", "superseded"}:
        _record_override(
            project_root,
            spec_name,
            current_status,
            new_status,
            force_reason or "",
            now,
        )

    transition = f"{current_status} → {new_status}"
    print(f"✅ {spec_name}: {transition}")
    # 2026-11-14 / 2026-11-17: remaining-gate preview. The in-progress
    # transition keeps the full remaining list (agent starts coding here);
    # every OTHER non-terminal transition gets a 1-line next-hop preview so
    # "what's needed next" is pinned at completion time, when the agent is
    # most likely to read it. Same single source (gate_sequence) as
    # create_spec / preflight / the failure-path hint. Advisory, never blocks.
    #
    # 2026-11-17 P5: the trailing "💡 推进前预检: vibe preflight" line is
    # removed — measured 0 executions despite appearing 8+ times. The
    # full-sequence information now lives at the unavoidable choke points
    # (failure output + this preview); preflight remains available for anyone
    # who wants details, but the flow no longer depends on it being run.
    if not force and new_status != "done":
        try:
            from workflow_state import gate_sequence

            seq = gate_sequence(profile, workflow)
            if new_status == "in-progress":
                remaining = [
                    (target, desc) for target, desc in seq
                    if target in {"review", "released", "done"}
                ]
                if remaining:
                    print("🗺️  剩余硬门 (in-progress → done):")
                    for target, desc in remaining:
                        print(f"   → {target}: {desc}")
            else:
                order = ["spec-ready", "in-progress", "review", "released", "done"]
                try:
                    idx = order.index(new_status) + 1
                    next_target = next(
                        (t for t in order[idx:] if any(g[0] == t for g in seq)),
                        None,
                    )
                except ValueError:
                    next_target = None
                if next_target:
                    descs = [d for t, d in seq if t == next_target]
                    print(
                        f"➡️ 下一跳 → {next_target}：{'；'.join(descs)}"
                        f"（细节 vibe preflight . {spec_name} {next_target}）"
                    )
        except Exception:
            pass  # preview must never block the transition
    # Post-advance retro reminder. Lifecycle complete (done is the final
    # stage), so this is the natural moment to nudge the agent to write
    # retro. Without this nudge, agents walk from done back to next-spec
    # and only discover missing retro when `vibe status` lists them via
    # `<!-- vibe:missing_retros: N -->`. Pushing the nudge here keeps the
    # retro writing in the same cognitive context as the just-finished
    # work. Mirrors _print_commit_reminder_at_transition pattern (soft
    # advisory, machine marker, no gate interference). 2026-07-11.
    if new_status == "done" and not force:
        _print_retro_reminder_at_done(project_root, spec_name)
    # 2026-07-22: Improvement A — advance to review prints independent review prompt
    if new_status == "review" and not force:
        _print_independent_review_prompt(project_root, spec_name)
    # Rule 50: machine-readable gate verdict.
    verdict = "pass"
    if force:
        verdict = "forced"
    print(f"<!-- vibe:gate_verdict: {verdict} spec={spec_name} transition={current_status}->{new_status} -->")
    # Soft commit reminder at the workflow boundary. The agent just
    # closed a logical unit of work (status transition); reminding it
    # to commit RIGHT NOW keeps each commit scoped to one logical unit
    # instead of accumulating drive-by edits across multiple transitions.
    # Default reminder is non-blocking; --allow-dirty opts out for cases
    # where the transition genuinely does not involve code (docs-only,
    # rule-only). This is the workflow-natural counterpart to Rule 53's
    # pre-commit verify gate — same rhythm, opposite direction.
    _print_commit_reminder_at_transition(
        project_root, spec_name, current_status, new_status, allow_dirty
    )
    if new_status == "review" and not force:
        _print_plan_progress_reminder(project_root, spec_name)
    # Audit C2 (2026-11-04): terminal transitions own the checkbox signal.
    # No-ops for every non-terminal target and when the plan has no
    # unchecked boxes left; skipped under --force (see function docstring).
    if not force:
        autocheck_plan_tasks(project_root, spec_name, new_status)

    # Auto-generate changelog on a successful released transition.
    # Skipped on --force (user opted out of the workflow) and when
    # auto_changelog is explicitly disabled.
    #
    # 🔴 2026-11-26: default flipped True -> False. Measured in one real project:
    # 1020 changelog files, 640 of them `unreleased-<timestamp>`, up to 52 in a
    # single day. Every `released` transition minted a file nobody read. The
    # generator itself is fine — the *automatic* trigger was the problem.
    # Explicit `vibe changelog` still works; passing auto_changelog=True still
    # auto-generates. This is a subtraction, not a new rule.
    if new_status == "released" and not force and auto_changelog:
        version = changelog_version.strip() or (
            "unreleased-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        )
        try:
            generate_changelog.generate_changelog(
                project_root, version, force=False, release_group="",
            )
        except Exception as exc:  # noqa: BLE001 — never block the status write
            print(f"⚠️  自动 changelog 失败（状态已推进）: {exc}", file=__import__("sys").stderr)

    return new_status


def _is_retro_placeholder(retro_path: str) -> bool:
    """True if the retro file is essentially an unedited template (2026-07-12e).

    Heuristic: count non-placeholder lines. A genuine retro will have
    at least a few lines that are not template defaults.
    """
    try:
        with open(retro_path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return True  # can't read → treat as empty

    # Lines that are still template placeholders (parenthesised descriptions)
    placeholder_line = re.compile(r"^\s*(?:[-*]\s*)?\([^)]*\)\s*$")
    # Lines that are section headers or empty
    non_content = re.compile(r"^\s*(?:#{1,3}\s*|$)")

    meaningful_lines = 0
    for line in text.splitlines():
        if non_content.match(line):
            continue
        if placeholder_line.match(line):
            continue
        meaningful_lines += 1

    # If fewer than 5 meaningful lines, it's likely an unedited template
    return meaningful_lines < 5


def _print_independent_review_prompt(project_root: str, spec_name: str) -> None:
    """Print independent review startup command after advancing to review.

    2026-07-22 (Improvement A Layer 1): Skill-R-D-59 requires independent
    review. This prompt makes the correct startup command discoverable
    at the exact moment the agent needs it — after advance to review.
    """
    # Get current commit hash for the review context
    import subprocess as _sp
    try:
        head = _sp.run(
            ["git", "-C", project_root, "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
        commit_hash = head.stdout.strip() if head.returncode == 0 else "HEAD"
    except (OSError, _sp.TimeoutExpired):
        commit_hash = "HEAD"
    print()
    print("📋 Review 阶段 — 需要独立 reviewer (Skill-R-D-59)")
    print()
    print("请用以下方式启动独立 review session:")
    print("  Pi 主 Agent: pi --print --no-session \"用 reviewer 评审 <prompt>\"")
    print("  其他 Agent: 用自身 subagent，或 codex exec --allowedTools Read,Bash,Grep")
    print()
    print("将以下内容作为 prompt:")
    print("  ---")
    print(f"  请审查 spec: {spec_name}")
    print(f"  项目路径: {project_root}")
    print(f"  Spec 文件: .agents/specs/{spec_name}.md")
    print(f"  Commit: {commit_hash}")
    print(f"  Evidence: .agents/evidence/{spec_name}/")
    print("  ---")
    print()
    print("审查完成后运行:")
    print(f"  vibe review-decision {project_root} {spec_name} approved '<审查结论>'")
    print()
    print("<!-- vibe:independent_review_prompt: spec={spec_name} -->")


def _print_retro_reminder_at_done(project_root: str, spec_name: str) -> None:
    """Surface retro writing as the natural next step after spec=done.

    Soft advisory that fires on the done transition (not force). Goal
    is reminder, not gate — agent can still go straight to next spec
    if appropriate. Tied to the new Skill-候选 categorization in
    retrospective.run_retrospective which surfaces 沉淀落点 → Skill
    候选 vs 项目沉淀 decision right at retro-writing time.
    """
    retro_path = os.path.join(
        project_root, ".agents", "retros", f"{spec_name}.md"
    )
    if not os.path.exists(retro_path):
        print()
        print("📝 下一步建议: 写 retro (Rule 54)")
        print(f"   spec 已完成 lifecycle, 现在是复盘时机:")
        print(f'   vibe retrospective {project_root} {spec_name}')
        print("   (会自动跑 self_analyze 找跨项目失败模式 + 列出 Skill 候选 vs 项目沉淀)")
        print("   (advisory: 跳过也可以, 但下次 vibe status 会再次提醒这个 spec 缺 retro)")
        print(f"<!-- vibe:retro_reminder: spec={spec_name} transition=done -->")
        return

    # Retro file exists — check if it's an unedited template (2026-07-12e)
    if _is_retro_placeholder(retro_path):
        print()
        print("❌ Retro 文件存在但内容为空模板 (Rule 54)")
        print(f"   {retro_path}")
        print("   当前 retro 全是占位符, 没有实质内容。请填写后再跳过。")
        print("   必填: 失败模式、目标回顾、做对了什么、做错了什么、结论证据")
        print(f'   vibe retrospective {project_root} {spec_name}')
        print(f"<!-- vibe:retro_placeholder: spec={spec_name} transition=done -->")


def _print_commit_reminder_at_transition(
    project_root: str,
    spec_name: str,
    from_status: str,
    to_status: str,
    allow_dirty: bool,
) -> None:
    """Soft reminder: 'you just advanced a spec — commit your changes'.

    Fires after a successful status transition when the worktree is
    dirty. Default is a non-blocking print; --allow-dirty silences it
    for cases where the transition was docs/rules only.

    The reminder is intentionally embedded at the workflow boundary
    (right after the transition succeeds) rather than as a count-based
    threshold. The point is: every transition is a "logical unit just
    finished" signal, so commit happens at logical units, not after
    the pile gets too big.
    """
    if allow_dirty:
        return
    # Only nudge on forward transitions; backward transitions (rolling
    # back to draft, blocked, cancelled) typically represent rejection
    # or abandonment, not "I just finished work".
    FORWARD = {
        "draft": {"spec-ready", "blocked", "cancelled"},
        "spec-ready": {"in-progress", "blocked", "cancelled"},
        "in-progress": {"review", "released", "done", "blocked", "cancelled"},
        "review": {"released", "done", "in-progress", "blocked"},
        "released": {"done", "blocked"},
    }
    if to_status not in FORWARD.get(from_status, set()):
        return
    # If the transition is purely non-code (e.g. cancelling a spec
    # that was never implemented), dirty files would be unrelated and
    # the reminder would be noise. The cheap heuristic: only remind
    # when dirty files intersect with non-`.agents/` paths — those are
    # almost always the code changes the transition is supposed to be
    # committing.
    import subprocess
    try:
        completed = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=project_root, capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return
    if completed.returncode != 0:
        return
    dirty = [
        line for line in completed.stdout.splitlines()
        if line.strip() and not line[3:].strip().startswith(".agents/")
    ]
    if not dirty:
        return  # Only `.agents/` changes — governance only, not code.
    print()
    print(f"💾 工作区还有 {len(dirty)} 个代码改动未提交。")
    print("   这次状态推进是新逻辑单元的终点，建议立刻:")
    print('     `vibe commit -m "<描述这一批改动>"`  (Rule 53: 跑 verify + review diff)')
    print("   如果本次推进不涉及代码（纯文档 / 规则），加 --allow-dirty 跳过此提醒。")
    print(f"<!-- vibe:commit_reminder: {len(dirty)} files spec={spec_name} transition={from_status}->{to_status} -->")


def _print_plan_progress_reminder(project_root: str, spec_name: str) -> None:
    progress = _plan_progress(project_root, spec_name)
    if not progress or progress["total"] <= 0:
        return
    pct = int(progress["done"] / progress["total"] * 100)
    if pct >= PLAN_PROGRESS_WARNING_THRESHOLD:
        return
    print(
        "⚠️  Plan checkbox progress is "
        f"{progress['done']}/{progress['total']} tasks ({pct}%). "
        "Sync checkboxes or record moved/deferred tasks so vibe status stays trustworthy."
    )


def _plan_progress(project_root: str, spec_name: str) -> dict | None:
    plan_file = os.path.join(project_root, ".agents", "plans", f"{spec_name}.md")
    if not os.path.exists(plan_file):
        return None
    with open(plan_file, encoding="utf-8") as handle:
        content = handle.read()
    return {
        "done": len(re.findall(r"- \[x\]", content)),
        "total": len(re.findall(r"- \[.\]", content)),
    }


# 2026-11-04 (audit C2, chore-plan-checkbox-authority): plan checkbox
# authority transfers to the status machine at terminal transitions.
# Audit G2-2 measured 247/942 (26%) done specs whose plan stayed 0%
# checked — a dead signal agents are told to maintain by hand and
# predictably do not. Instead of one more reminder, advancing to
# done/released now auto-checks the remaining boxes: those transitions
# already passed the evidence and review gates, so "all tasks done" is
# the state machine's own claim and the checkbox view is derived from
# it. The review-time advisory reminder stays (review is not terminal —
# a plan's "Code Review" task is still genuinely open there). Escape
# hatch: VIBE_NO_AUTOCHECK=1. `--force` skips it (the caller opted out
# of the workflow, so no derived state should be written on its behalf).
_PLAN_AUTOCHECK_TARGETS = {"done", "released"}
_PLAN_AUTOCHECK_MARKER = (
    "<!-- vibe:plan_autochecked: {ts} target={target} count={count} spec={spec} -->"
)


def autocheck_plan_tasks(project_root: str, spec_name: str, to_status: str) -> int:
    """Auto-check remaining `- [ ]` boxes in the plan on terminal advance.

    Returns the number of boxes flipped (0 = nothing written). Never
    raises into the advance flow: a plan write failure must not fail a
    transition that already passed its gates, and a missing/legacy plan
    is simply not this transition's job.
    """
    if to_status not in _PLAN_AUTOCHECK_TARGETS:
        return 0
    if os.environ.get("VIBE_NO_AUTOCHECK") == "1":
        return 0
    plan_file = os.path.join(project_root, ".agents", "plans", f"{spec_name}.md")
    if not os.path.exists(plan_file):
        return 0
    try:
        with open(plan_file, encoding="utf-8") as handle:
            content = handle.read()
    except OSError:
        return 0
    new_content, count = re.subn(
        r"^(\s*[-*+] )\[ \]", r"\1[x]", content, flags=re.MULTILINE,
    )
    if count == 0:
        return 0
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    marker = _PLAN_AUTOCHECK_MARKER.format(
        ts=timestamp, target=to_status, count=count, spec=spec_name,
    )
    new_content = new_content.rstrip("\n") + "\n\n" + marker + "\n"
    try:
        atomic_write(plan_file, new_content)
    except OSError:
        return 0
    print(
        f"✅ plan 勾选已自动同步: {spec_name} ({count} 项 → 100%, "
        "checkbox 权威归状态机 — 审计 C2)"
    )
    return count


def _has_approved_review(
    project_root: str,
    spec_name: str,
    spec_content: str,
    profile: dict,
    workflow: dict,
    actor: str = "",
    role: str = "",
    force_reason: str = "",
) -> tuple[bool, str | None]:
    """Return (ok, reason). reason is non-None only when ok is False and the
    caller may want to surface a specific blocker to the user. Three cases
    qualify: review-separation (reviewer == builder when the risk profile
    requires independence), reviewer-identity mismatch (an otherwise
    complete approved review whose Reviewer string does not exactly match
    workflow.json roles.reviewer), and snapshot staleness (2026-11-17: an
    otherwise complete approved review whose Created-At aged past the 30-min
    tolerance — previously collapsed into the generic 5-field checklist,
    causing repeated blind retries). All other failures collapse to
    (False, None).
    """
    reviews_dir = os.path.join(project_root, ".agents", "reviews")
    if not os.path.exists(reviews_dir):
        return False, None
    expected_digest = spec_digest(spec_content)
    expected_ac_digest = spec_ac_digest(spec_content)
    expected_context = project_context_digest(project_root)
    git = git_snapshot(project_root)
    separation_reason: str | None = None
    # Track the case where reviewer identity is the ONLY failing condition.
    # Without this the reviewer-identity mismatch collapses into the generic
    # "you need an approved review record" message, which sends the agent off
    # rewriting the 5 required fields when the record is in fact complete and
    # only the Reviewer string differs from workflow.json roles.reviewer
    # (exact match). Captured only when every other condition passes, so an
    # unrelated stale review in the directory cannot produce a misleading
    # message. Declared at function scope so an empty reviews/ directory does
    # not leave it unbound at the return below.
    identity_reason: str | None = None
    # B4: captured when provenance integrity is the ONLY failing
    # condition, so the message points at tampering instead of the
    # generic 5-field checklist (same rationale as identity_reason).
    prov_reason: str | None = None
    # 2026-11-17: captured when snapshot staleness is the ONLY failing
    # condition (Created-At aged past the 30-min tolerance). Previously
    # this collapsed into the generic 5-field checklist, sending agents
    # into blind retries — a real case re-recorded 12 times in one spec.
    # Declared at function scope for the same reason as identity_reason.
    snapshot_reason: str | None = None
    for filename in os.listdir(reviews_dir):
        if not filename.endswith(".md"):
            continue
        with open(os.path.join(reviews_dir, filename), encoding="utf-8") as handle:
            review = handle.read()
            has_basis = re.search(r"^-\s*结论依据:\s*\S.+$", review, re.MULTILINE)
            has_evidence = re.search(
                r"^-\s*已核对的验证证据:\s*\S.+$", review, re.MULTILINE
            )
            context_ok = f"上下文摘要: {expected_context}" in review
            # 2026-08-05: mirror evidence-side tolerance. Recording a
            # review then committing the review file moves HEAD, making
            # the Snapshot stale and forcing an infinite re-record loop.
            # A review created within 30 min is accepted, matching
            # _has_current_evidence.
            snapshot_ok = (
                f"Snapshot: {git.get('snapshot', 'N/A')}" in review
                or _snapshot_recent_enough(review, max_age_seconds=1800)
            )
            reviewer_match = re.search(r"Reviewer:\s*([^|\n]+)", review)
            reviewer = reviewer_match.group(1).strip() if reviewer_match else ""
            role_match = re.search(r"Role:\s*([^|\n]+)", review)
            reviewer_role = role_match.group(1).strip() if role_match else ""
            reviewer_ok = _identity_matches(
                workflow, "reviewer", reviewer, reviewer_role
            )
            decision_ok = _review_decision_valid(review)
            # B4 provenance (audit G1-3, 2026-11-04): a present-but-broken
            # provenance line means the record was edited after it was
            # written — hard fail. Absent = legacy record (history is
            # read-only): advisory only, never blocks. Advisory-first
            # mirrors B2: once the FP window closes, "absent" may tighten.
            prov_status = review_provenance_status(review)
            prov_valid = prov_status != "invalid"
            spec_risk = spec_metadata(spec_content).get("risk", "medium")
            required_for = (
                workflow.get("review_separation", {}).get("required_for")
                or ["high"]
            )
            separated = True
            if spec_risk in required_for:
                builder = _last_actor(project_root, spec_name, "in-progress")
                separated = bool(reviewer and builder and reviewer != builder)
                # Single-actor bypass (2026-07-08c, 提案 1b 方案 B):
                # When the project is single-actor (builder == reviewer),
                # the agent can satisfy review-separation by explicitly
                # declaring `override_approver` role with a non-empty
                # reason. This is the same as `--force --role
                # override_approver --reason "..."` semantically, but
                # preserves the review file gate (all OTHER review checks
                # still run: review file exists, approved, has basis,
                # has evidence, etc.). Without this bypass, every
                # medium-risk bug spec in a single-actor project hits
                # this gate and the agent resorts to `--force`, which
                # ALSO skips all other review checks — a strictly
                # weaker guard. Bypass requires:
                #   1. role == "override_approver" (explicit intent)
                #   2. force_reason non-empty (audit trail preserved)
                #   3. actor matches the workflow's override_approver
                #      identity (forged override rejected by
                #      _identity_matches below)
                if not separated and role == "override_approver" and force_reason.strip():
                    override_approver = (
                        workflow.get("roles", {}).get("override_approver", "")
                    )
                    if actor and override_approver and actor == override_approver:
                        separated = True
                if not separated:
                    separation_reason = (
                        f"审查身份与构建者身份相同；当前 risk 等级 ({spec_risk}) 在 "
                        "workflow.json.review_separation.required_for 中要求独立审查者。"
                        "  单 actor 项目可走 `vibe advance --role override_approver --reason '...'`"
                        " 承认 self-review (无需 --force, 其他 review 检查仍生效)。"
                    )
                    # Discovery hint: 让上层 vibe.py advance 输出 bypass 模板样板
                    # (与 e6d40ed 帮助 epilog 同类做法：把新 gate 主动暴露在错误信息里)
                    print("<!-- vibe:review_separation_bypass_hint: "
                          "reason=self-review; try --role override_approver --reason ... -->")
            clean_ok = not profile["require_clean_worktree"] or git["worktree"] == "clean"
            if (
                f"规格: {spec_name}" in review
                and f"规格摘要: {expected_digest}" in review
                and re.search(r"\|\s*结论:\s*approved(?:\s*\||\s*$)", review)
                and has_basis
                and has_evidence
                and context_ok
                and snapshot_ok
                and reviewer_ok
                and decision_ok
                and prov_valid
                and separated
                and clean_ok
            ):
                if prov_status == "absent":
                    # Legacy record (pre-B4). Non-blocking hint so the
                    # ecosystem migrates gradually; silently passing would
                    # make the migration invisible.
                    print("💡 该 review 无 Decision-Provenance（B4 之前的记录）。"
                          "新记录请用 vibe review-decision --session-file <会话转录> 提供可验证溯源。")
                    print("<!-- vibe:review_provenance: absent (advisory) -->")
                return True, None
            if not reviewer_ok and separation_reason is None:
                others_ok = (
                    f"规格: {spec_name}" in review
                    and f"规格摘要: {expected_digest}" in review
                    and re.search(r"\|\s*结论:\s*approved(?:\s*\||\s*$)", review)
                    and has_basis
                    and has_evidence
                    and context_ok
                    and snapshot_ok
                    and decision_ok
                    and separated
                    and clean_ok
                )
                if others_ok:
                    configured_reviewer = (
                        (workflow.get("roles", {}) or {}).get("reviewer", "") or ""
                    ).strip()
                    override_actor = (
                        (workflow.get("roles", {}) or {}).get("override_approver", "") or ""
                    ).strip()
                    # 2026-11-22: the old text offered "把 roles.reviewer 改成
                    # 记录中的身份" as an equal option. That permanently
                    # disables the independence constraint for EVERY future
                    # review — it must not sit beside the correct fixes. Lead
                    # with the (now working) override path when the project
                    # has one configured, then the re-record path, and demote
                    # the config edit with an explicit warning.
                    override_hint = ""
                    if override_actor:
                        override_hint = (
                            f"若这是人类收尾（评审轮次到顶 / 轮次上限已尽等），走 override 路径重跑："
                            f"vibe review-decision <project> {spec_name} approved "
                            f"\"<file:line 结论>\" \"<证据>\" --reviewer {reviewer} "
                            f"--role override_approver --reason \"<为什么由人类代行>\""
                            f"（--reviewer 必须等于 roles.override_approver="
                            f"{override_actor!r}，Role 会被写进记录）。"
                        )
                    else:
                        # 2026-12-03: without this branch the message named no
                        # legal exit at all when the project never configured the
                        # escape — a dead end whose fix (one config key) was
                        # nowhere in the output. The escape is opt-in, so the
                        # hint has to include the opt-in step.
                        override_hint = (
                            "若需要人类代行（评审轮次到顶 / 轮次上限已尽等），本项目**尚未配置** "
                            "override 身份：先在 .agents/workflow.json 的 roles 里加 "
                            "`\"override_approver\": \"<人类的名字>\"`（一次性配置），"
                            "再按 `vibe review-decision … --reviewer <该名字> "
                            "--role override_approver --reason \"<为什么由人类代行>\"` 重跑。"
                            "不配置的话，这条路径在本项目不存在。"
                        )
                    identity_reason = (
                        f"reviewer 身份不匹配: 审查记录 {filename} 中的 Reviewer 是 "
                        f"{reviewer!r}，而 workflow.json roles.reviewer 是 "
                        f"{configured_reviewer!r}（精确匹配）。"
                        f"审查记录其余条件均已满足。"
                        f"{override_hint}"
                        f"常规路径: 用配置身份重跑 review-decision "
                        f"（--reviewer {configured_reviewer}）。"
                        f"改 Reviewer 文本会破坏 Decision-Record 摘要，必须重跑 review-decision。"
                        f"⚠️ 把 roles.reviewer 改成记录中的身份 = 永久取消该项目的评审独立性约束，"
                        f"仅当配置本来写错时才用。"
                    )
            if not prov_valid and separation_reason is None:
                prov_others_ok = (
                    f"规格: {spec_name}" in review
                    and f"规格摘要: {expected_digest}" in review
                    and re.search(r"\|\s*结论:\s*approved(?:\s*\||\s*$)", review)
                    and has_basis
                    and has_evidence
                    and context_ok
                    and snapshot_ok
                    and reviewer_ok
                    and decision_ok
                    and separated
                    and clean_ok
                )
                if prov_others_ok:
                    prov_reason = (
                        f"审查记录 {filename} 的 Decision-Provenance 完整性校验失败"
                        "（Provenance-Digest 与字段不符）——记录在写入后被修改过。"
                        "Decision-Provenance 行不可手改；删除该 review 后重跑 "
                        "`vibe review` + `vibe review-decision`。"
                    )
            # 2026-11-17: snapshot staleness as the ONLY failing condition.
            # 30-min tolerance already expired; all 5 fields are present, so
            # the generic checklist misdirects the agent into rewriting them.
            if not snapshot_ok and separation_reason is None:
                snp_others_ok = (
                    f"规格: {spec_name}" in review
                    and f"规格摘要: {expected_digest}" in review
                    and re.search(r"\|\s*结论:\s*approved(?:\s*\||\s*$)", review)
                    and has_basis
                    and has_evidence
                    and context_ok
                    and reviewer_ok
                    and decision_ok
                    and prov_valid
                    and separated
                    and clean_ok
                )
                if snp_others_ok:
                    recorded = re.search(r"Snapshot:\s*(\S+)", review)
                    created = re.search(r"Created-At:\s*(\S+)", review)
                    snapshot_reason = (
                        f"审查记录 {filename} 的 Snapshot 已过期"
                        f"（记录 {recorded.group(1) if recorded else 'N/A'} → "
                        f"当前 {git.get('snapshot', 'N/A')}；"
                        f"Created-At: {created.group(1) if created else 'N/A'} "
                        "已超出 30 分钟宽容窗口）。5 段必备字段均已齐，无需改写。"
                        "请重跑 review + review-decision 刷新元数据；"
                        "不要手改 Snapshot/Created-At（会破坏 Decision-Record 完整性）。"
                    )
    return False, separation_reason or prov_reason or identity_reason or snapshot_reason


def _review_candidates_diagnostic(
    project_root: str,
    spec_name: str,
    spec_content: str,
) -> list[str]:
    """S2a (2026-11-17): per-candidate pass/fail lines for the review gate.

    When no review record passes, agents used to see one generic blocker and
    had to read set_status source to learn which of several review files was
    stale. This produces a compact table — one line per review file bound to
    this spec — with the FIRST concrete reason it fails (or ✓ if it passes),
    reusing the same predicates as the gate so the table cannot disagree with
    the verdict. Read-only; purely diagnostic.

    Checked per file, in the same order/precedence as _has_approved_review:
    conclusion, decision-record validity, provenance, reviewer identity,
    spec/context digest, and snapshot freshness. Only the first failure is
    reported per file (that is the actionable one).
    """
    reviews_dir = os.path.join(project_root, ".agents", "reviews")
    if not os.path.isdir(reviews_dir):
        return []
    expected_digest = spec_digest(spec_content)
    expected_ac_digest = spec_ac_digest(spec_content)
    expected_context = project_context_digest(project_root)
    git = git_snapshot(project_root)
    lines: list[str] = []
    for filename in sorted(os.listdir(reviews_dir)):
        if not filename.endswith(".md"):
            continue
        path = os.path.join(reviews_dir, filename)
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            continue
        # Only files bound to this spec are candidates.
        if f"规格: {spec_name}" not in text:
            continue
        reason = _first_review_failure(
            text, filename, spec_name, expected_digest,
            expected_context, git, project_root,
            expected_ac_digest=expected_ac_digest,
        )
        mark = "✓ 通过" if reason is None else f"✗ {reason}"
        lines.append(f"     {filename}  {mark}")
    return lines


def _first_review_failure(
    text: str,
    filename: str,
    spec_name: str,
    expected_digest: str,
    expected_context: str,
    git: dict,
    project_root: str,
    expected_ac_digest: str = "",
) -> str | None:
    """First concrete failure reason for ONE review file (diagnostic only)."""
    if not re.search(r"\|\s*结论:\s*approved(?:\s*\||\s*$)", text):
        return "结论非 approved"
    if not _review_decision_valid(text):
        return "Decision-Record 校验失败"
    if review_provenance_status(text) == "invalid":
        return "Decision-Provenance 被改动"
    if not re.search(r"^-\s*结论依据:\s*\S.+$", text, re.MULTILINE):
        return "缺结论依据"
    if not re.search(r"^-\s*已核对的验证证据:\s*\S.+$", text, re.MULTILINE):
        return "缺验证证据"
    if not artifact_digest_matches(text, expected_digest, expected_ac_digest):
        return "规格摘要不匹配"
    if f"上下文摘要: {expected_context}" not in text:
        return "上下文摘要不匹配"
    if (
        f"Snapshot: {git.get('snapshot', 'N/A')}" not in text
        and not _snapshot_recent_enough(text, max_age_seconds=1800)
    ):
        recorded = re.search(r"Snapshot:\s*(\S+)", text)
        return (f"Snapshot 过期"
                f"（{recorded.group(1)[:8] if recorded else 'N/A'} → "
                f"{git.get('snapshot', 'N/A')[:8]}）")
    return None


def _check_risk_required_rules(project_root: str, spec_content: str) -> list[str]:
    """Return a list of blocking messages when this spec violates risk_required_rules.

    A spec violates risk_required_rules when its risk level is one of
    {"low", "medium", "high"} AND workflow.json.risk_required_rules[<risk>]
    contains rule stems that are not present as adopted project rules.

    Returns [] when the spec passes. The function never raises; missing
    files and unreadable rule stems are surfaced as blocking messages
    rather than silently passed.
    """
    # 单一解析入口（2026-11-23）—— 旧写法拿到 `medium（真钱` 这类脏值后
    # 直接 `return []`（放行）→ 风险等级校验被静默跳过。
    risk = parse_spec_risk(spec_content)
    if risk not in {"low", "medium", "high"}:
        return []
    workflow, _ = ensure_workflow(project_root)
    required = workflow.get("risk_required_rules", {}).get(risk, []) or []
    if not required:
        return []
    rules_dir = os.path.join(project_root, ".agents", "rules")
    blockers: list[str] = []
    for stem in required:
        path = os.path.join(rules_dir, f"{stem}.md")
        if not os.path.exists(path):
            blockers.append(
                f"risk={risk} requires rule file '{stem}.md' under .agents/rules/, "
                "but it does not exist"
            )
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                status = project_rule_status(handle.read())
        except OSError:
            blockers.append(f"rule file '{stem}.md' exists but could not be read")
            continue
        if status != "adopted":
            blockers.append(
                f"risk={risk} requires rule '{stem}.md' to be adopted, "
                f"but its current status is '{status}'"
            )
    return blockers


def _record_override(
    project_root: str,
    spec_name: str,
    current_status: str,
    new_status: str,
    reason: str,
    now: str,
) -> None:
    audit_file = os.path.join(project_root, ".agents", "audit.md")
    if os.path.exists(audit_file):
        with open(audit_file, encoding="utf-8") as handle:
            content = handle.read().rstrip()
    else:
        content = "# Workflow Overrides"
    entry = (
        f"\n\n- **{now}** `{spec_name}`: "
        f"`{current_status}` → `{new_status}` — {reason.strip()}\n"
    )
    atomic_write(audit_file, content + entry)


def _allowed_result_for_purpose(purpose: str) -> str:
    """Result values accepted by the evidence frontmatter for a given purpose.

    Standard and fix-regression demand the change worked (`passed` or
    `not-applicable`). Reproduction additionally accepts `failed` because the
    point of reproduction evidence is to prove the bug exists, which by
    definition means the command exits non-zero.
    """
    if purpose == "reproduction":
        return "passed|failed|not-applicable"
    return "passed|not-applicable"


def _snapshot_recent_enough(evidence: str, max_age_seconds: int = 1800) -> bool:
    """Return True if the evidence's Created-At is within `max_age_seconds`.

    2026-07-12c snapshot-staleness-after-commit fix: when an agent
    records evidence and then commits (e.g. commit `.agents/evidence/`
    files), the git HEAD SHA moves but the evidence file content —
    including the captured Created-At and Snapshot fields —
    remains valid evidence. Forcing the agent to re-record evidence
    just to refresh the Snapshot line wastes a round and creates a
    loop (re-recorded evidence → re-commit → snapshot moves again).

    The 30-minute default is intentionally generous: a single
    evidence-record → commit → advance cycle fits well within
    30 minutes, while cross-session stale evidence (>30 min old)
    still triggers the hard gate. Returns False on parse failure
    so callers fall through to the strict equality branch.
    """
    from datetime import datetime, timezone
    match = re.search(r"Created-At:\s*(\S+)", evidence)
    if not match:
        return False
    raw = match.group(1).strip()
    # Accept both 2026-07-12T18:34:21Z and 2026-07-12T18:34:21+00:00
    iso = raw.replace("Z", "+00:00") if raw.endswith("Z") else raw
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - dt).total_seconds()
    return 0 <= age <= max_age_seconds


def _missing_command_digests(
    project_root: str,
    spec_name: str,
    phase: str,
    workflow: dict,
    purpose: str = "standard",
) -> tuple[list[str], list[list[str]]]:
    """Return (missing_digests, expected_commands) when the evidence file
    is present but lacks Command-Digests that match workflow.json's
    configured commands. Returned for diagnostic output at advance gate.

    Returns ([], []) when there is nothing configured or evidence already
    covers the digest set — caller suppresses the diagnostic hint.
    """
    configured = configured_commands(workflow, phase)
    if not configured:
        return [], []
    expected = [command_digest(c) for c in configured]
    evidence_name = phase if purpose == "standard" else f"{phase}-{purpose}"
    evidence_file = os.path.join(
        project_root, ".agents", "evidence", spec_name, f"{evidence_name}.md",
    )
    if not os.path.exists(evidence_file):
        return [], []
    with open(evidence_file, encoding="utf-8") as handle:
        evidence = handle.read()
    digest_match = re.search(
        r"^>\s*Command-Digests:\s*(.+)$", evidence, re.MULTILINE,
    )
    actual = set()
    if digest_match and digest_match.group(1).strip() != "N/A":
        actual = {
            item.strip()
            for item in digest_match.group(1).split(",")
            if item.strip()
        }
    missing = [d for d in expected if d not in actual]
    return missing, configured


def _evidence_gap_reasons(
    project_root: str,
    spec_name: str,
    spec_content: str,
    phase: str,
    profile: dict,
    workflow: dict,
    purpose: str = "standard",
    require_current_snapshot: bool = True,
    require_configured_commands: bool = True,
) -> list[str]:
    """Return why the evidence does NOT satisfy the gate (empty list == OK).

    2026-10-21: this gate used to be a bare boolean, so the review gate could
    only print "需要当前规格版本的 verify 证据". A project agent re-recorded
    the *wrong purpose* four times because nothing said which artifact was
    missing — the real gap was "no `verify.md` at all" (the spec was typed
    `feature`, so its reproduction / fix-regression files could not stand in),
    and an AGENTS.md edit had additionally drifted the context digest. The
    gate and its diagnostic now share one function so they cannot disagree.
    """
    reasons: list[str] = []
    evidence_name = phase if purpose == "standard" else f"{phase}-{purpose}"
    evidence_file = os.path.join(
        project_root, ".agents", "evidence", spec_name, f"{evidence_name}.md"
    )
    if not os.path.exists(evidence_file):
        reasons.append(
            f"缺少证据文件: {os.path.relpath(evidence_file, project_root)}"
        )
        evidence_dir = os.path.dirname(evidence_file)
        siblings: list[str] = []
        if os.path.isdir(evidence_dir):
            siblings = sorted(
                name for name in os.listdir(evidence_dir)
                if name.startswith(f"{phase}") and name.endswith(".md")
            )
        if siblings:
            reasons.append(
                f"该 spec 现有的 {phase} 证据: {', '.join(siblings)}"
                " —— 用途不匹配不会顶替（非 bug spec 需要 standard "
                f"{phase}.md；reproduction/fix-regression 只对 bug spec 生效）"
            )
        else:
            reasons.append(f"该 spec 还没有任何 {phase} 证据")
        return reasons

    with open(evidence_file, encoding="utf-8") as handle:
        evidence = handle.read()

    if f"规格: {spec_name}" not in evidence:
        reasons.append(f"证据里的 spec 名不是 {spec_name}")

    expected_digest = spec_digest(spec_content)
    if f"规格摘要: {expected_digest}" not in evidence:
        found = re.search(r"规格摘要:\s*([0-9a-f]{16})", evidence)
        reasons.append(
            f"规格摘要不匹配: 当前 spec = {expected_digest}, "
            f"证据 = {found.group(1) if found else '缺失'}"
        )

    if f"阶段: {phase}" not in evidence:
        reasons.append(f"证据的阶段不是 {phase}")

    if f"用途: {purpose}" not in evidence:
        found_purpose = re.search(r"用途:\s*(\S+)", evidence)
        reasons.append(
            f"用途不匹配: 需要 {purpose}, "
            f"证据 = {found_purpose.group(1) if found_purpose else '缺失'}"
        )

    allowed_result = _allowed_result_for_purpose(purpose)
    if not re.search(
        rf"\|\s*结果:\s*(?:{allowed_result})\s*$", evidence, re.MULTILINE
    ):
        found_result = re.search(r"结果:\s*(\S+)", evidence)
        reasons.append(
            f"结果不被接受: {purpose} 只接受 {allowed_result}, "
            f"证据 = {found_result.group(1) if found_result else '缺失'}"
        )

    expected_context = project_context_digest(project_root)
    if f"上下文摘要: {expected_context}" not in evidence:
        found_context = re.search(r"上下文摘要:\s*([0-9a-f]{16})", evidence)
        reasons.append(
            f"上下文摘要不匹配: 当前 = {expected_context}, "
            f"证据 = {found_context.group(1) if found_context else '缺失'}"
            " —— 改过 AGENTS.md / adopted rules / checklists / workflow 命令"
            "都会让它失效，重录证据即可"
        )

    git = git_snapshot(project_root)
    if (
        require_current_snapshot
        and f"Snapshot: {git.get('snapshot', 'N/A')}" not in evidence
        # 2026-07-12c: accept evidence written within the last 30 min
        # even when current git HEAD differs. Solves the
        # "record evidence → commit → snapshot stale → re-record → loop"
        # failure mode where the only thing that changed is the commit
        # SHA itself (not the spec / evidence content). Beyond 30 min
        # the gate still rejects — strong consistency is preserved for
        # genuine staleness cases.
        and not _snapshot_recent_enough(evidence, max_age_seconds=1800)
    ):
        found_snapshot = re.search(r"Snapshot:\s*(\S+)", evidence)
        reasons.append(
            f"Snapshot 过期: 当前 = {git.get('snapshot', 'N/A')}, "
            f"证据 = {found_snapshot.group(1) if found_snapshot else '缺失'}"
            "（30 分钟内记录的证据可豁免）"
        )

    if profile["require_clean_worktree"] and git["worktree"] != "clean":
        reasons.append(f"工作区不干净: {git['worktree']}（该风险等级要求 clean）")

    actor_match = re.search(r"Actor:\s*([^|\n]+)", evidence)
    evidence_actor = actor_match.group(1).strip() if actor_match else ""
    if evidence_actor == "未记录":
        evidence_actor = ""
    role_match = re.search(r"Role:\s*([^|\n]+)", evidence)
    evidence_role = role_match.group(1).strip() if role_match else ""
    if evidence_role == "未记录":
        evidence_role = ""
    expected_role = {
        "verify": "builder",
        "release": "releaser",
        "observe": "observer",
    }[phase]
    if not _identity_matches(
        workflow, expected_role, evidence_actor, evidence_role
    ):
        reasons.append(
            f"身份不匹配: 需要 role={expected_role}, "
            f"证据 = actor={evidence_actor or '缺失'} "
            f"role={evidence_role or '缺失'}"
        )

    configured = configured_commands(workflow, phase) if require_configured_commands else []
    expected_commands = {command_digest(command) for command in configured}
    digest_match = re.search(r"^>\s*Command-Digests:\s*(.+)$", evidence, re.MULTILINE)
    actual_commands = set()
    if digest_match and digest_match.group(1).strip() != "N/A":
        actual_commands = {
            item.strip() for item in digest_match.group(1).split(",") if item.strip()
        }
    if expected_commands and not expected_commands.issubset(actual_commands):
        missing_commands = sorted(expected_commands - actual_commands)
        reasons.append(
            f"Command-Digests 缺少: {', '.join(missing_commands)}"
            "（用 `--configured` 重录）"
        )

    if phase == "verify" and purpose == "standard":
        missing_ac = _missing_acceptance_criteria_references(
            spec_content, evidence, spec_metadata(spec_content).get("risk", "medium")
        )
        if missing_ac:
            reasons.append(f"verify 证据缺少验收标准引用: {', '.join(missing_ac)}")

    return reasons


def _has_current_evidence(
    project_root: str,
    spec_name: str,
    spec_content: str,
    phase: str,
    profile: dict,
    workflow: dict,
    purpose: str = "standard",
    require_current_snapshot: bool = True,
    require_configured_commands: bool = True,
) -> bool:
    return not _evidence_gap_reasons(
        project_root,
        spec_name,
        spec_content,
        phase,
        profile,
        workflow,
        purpose=purpose,
        require_current_snapshot=require_current_snapshot,
        require_configured_commands=require_configured_commands,
    )


def _verify_evidence_references_acceptance_criteria(
    spec_content: str,
    evidence: str,
    risk: str,
) -> bool:
    return not _missing_acceptance_criteria_references(spec_content, evidence, risk)


def _missing_acceptance_criteria_references(
    spec_content: str,
    evidence: str,
    risk: str,
) -> list[str]:
    if risk == "low":
        return []
    criteria = _acceptance_criteria_ids(spec_content)
    if not criteria:
        return []
    evidence_tokens = set(re.findall(r"\bAC\s*-?\s*(\d+)\b", evidence, re.IGNORECASE))
    return [f"AC{index}" for index in criteria if str(index) not in evidence_tokens]


def _acceptance_criteria_ids(spec_content: str) -> list[int]:
    section = _markdown_section(spec_content, "验收标准")
    if not section:
        section = _markdown_section(spec_content, "Acceptance Criteria")
    if not section:
        return []
    explicit = {
        int(match.group(1))
        for match in re.finditer(r"\bAC\s*-?\s*(\d+)\b", section, re.IGNORECASE)
    }
    if explicit:
        return sorted(explicit)
    count = 0
    for line in section.splitlines():
        stripped = line.strip()
        if re.match(r"^(?:[-*]\s+|\d+[.)]\s+)", stripped):
            if not re.match(r"^[-*]\s*\[[ xX]\]\s+", stripped):
                count += 1
    return list(range(1, count + 1))


def _markdown_section(content: str, title: str) -> str:
    pattern = re.compile(
        rf"^##\s+.*{re.escape(title)}.*$([\s\S]*?)(?=^##\s+|\Z)",
        re.MULTILINE,
    )
    match = pattern.search(content)
    return match.group(1) if match else ""


def _read_evidence(project_root: str, spec_name: str, evidence_name: str) -> str:
    evidence_file = os.path.join(
        project_root, ".agents", "evidence", spec_name, f"{evidence_name}.md"
    )
    if not os.path.exists(evidence_file):
        return ""
    with open(evidence_file, encoding="utf-8") as handle:
        return handle.read()


def _untagged_out_of_scope_items(spec_content: str) -> list[str]:
    section = _out_of_scope_section(spec_content)
    if not section:
        return []
    invalid = []
    tag_pattern = re.compile(
        r"^\s*[-*]\s+\[(?:included|abandoned|follow-up:\s*[A-Za-z0-9_.-]+)\](?=\s|[\u4e00-\u9fff]|$)",
        re.IGNORECASE,
    )
    for line in section.splitlines():
        stripped = line.strip()
        if not stripped.startswith(("-", "*")):
            continue
        if re.fullmatch(r"[-*_]{3,}", stripped):
            continue  # horizontal rule, not a list item
        if "{{" in stripped or "(请" in stripped or not re.search(r"\S", stripped[1:]):
            continue
        if not tag_pattern.match(stripped):
            invalid.append(stripped)
    return invalid


def _out_of_scope_section(spec_content: str) -> str:
    pattern = re.compile(
        r"^#{2,6}\s+.*(?:明确不做什么|Out of Scope).*$"
        r"([\s\S]*?)(?=^#{1,6}\s+|\Z)",
        re.MULTILINE | re.IGNORECASE,
    )
    match = pattern.search(spec_content)
    return match.group(1) if match else ""


# Bilingual fix-state phrases that make it explicit which code state the
# evidence was captured against. Project authors can include any of these
# in their evidence text to satisfy the advisory; absence triggers a
# warning at spec-ready so the reviewer can decide whether the evidence
# is real or self-fulfilling (Rule 25 'evidence exists, but does not prove
# the claimed behavior'). The advisory is non-blocking: Rule 39 keeps
# review gates advisory by default.
_FIX_BEFORE_PHRASES = (
    # Chinese
    "未应用 fix", "未应用修复",
    "还原到 fix 前", "还原到修复前",
    "fix 前", "修复前",
    # English
    "before fix", "before the fix", "pre-fix",
    "revert", "reverted to", "without the fix",
)
_FIX_AFTER_PHRASES = (
    # Chinese
    "应用 fix", "应用修复",
    "fix 后", "修复后", "带上 fix",
    # English
    "after fix", "after the fix", "with the fix",
    "on fixed commit",
)


def _has_fix_state_anchor(evidence_text: str, kind: str) -> bool:
    """Return True if the evidence text explicitly references the code state

    (fix-before for reproduction, fix-after for fix-regression) it was
    captured against. The check is advisory: it is intentionally permissive
    (any of the bilingual phrases matches) and never blocks the gate. The
    reviewer's job is to decide whether the captured state is real; the
    Skill only ensures the evidence author stated which state they used.
    """
    phrases = _FIX_BEFORE_PHRASES if kind == "before" else _FIX_AFTER_PHRASES
    lowered = evidence_text.lower()
    for phrase in phrases:
        if phrase.lower() in lowered:
            return True
    return False


def _load_evidence_text(project_root: str, spec_name: str, evidence_name: str) -> str:
    """Read an evidence file and return its text. Empty string when missing."""
    path = os.path.join(
        project_root, ".agents", "evidence", spec_name, evidence_name
    )
    if not os.path.exists(path):
        return ""
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""

def _parse_evidence_created_at(evidence_text: str):
    """Extract Created-At timestamp from evidence frontmatter."""
    import re
    from datetime import datetime, timezone
    match = re.search(r">\s*Created-At:\s*(\S+)", evidence_text)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _has_bug_evidence(
    project_root: str,
    spec_name: str,
    spec_content: str,
    profile: dict,
    workflow: dict,
) -> tuple[bool, str | None]:
    """Return (ok, reason) where reason is None when ok, or a diagnostic string.

    2026-07-12d: changed from bool-only to (bool, str) so callers can surface
    precise error messages (missing vs out-of-order) instead of a single
    catch-all "need dual evidence" message.
    """
    evidence_dir = os.path.join(project_root, ".agents", "evidence", spec_name)
    reproduction_path = os.path.join(evidence_dir, "verify-reproduction.md")
    fixed_path = os.path.join(evidence_dir, "verify-fix-regression.md")
    reproduction = _has_current_evidence(
        project_root,
        spec_name,
        spec_content,
        "verify",
        profile,
        workflow,
        purpose="reproduction",
        require_current_snapshot=False,
        require_configured_commands=False,
    )
    fixed = _has_current_evidence(
        project_root,
        spec_name,
        spec_content,
        "verify",
        profile,
        workflow,
        purpose="fix-regression",
    )
    # Use Created-At metadata for ordering instead of filesystem mtime.
    # mtime is fragile: same-second evidence writes, git checkout, and
    # file copies all break mtime ordering. Created-At in the evidence
    # frontmatter is the authoritative logical creation timestamp.
    ordered = False
    if os.path.exists(reproduction_path) and os.path.exists(fixed_path):
        ordered = True  # both exist
        try:
            with open(reproduction_path, encoding="utf-8") as f:
                repro_text = f.read()
            with open(fixed_path, encoding="utf-8") as f:
                fix_text = f.read()
            repro_dt = _parse_evidence_created_at(repro_text)
            fix_dt = _parse_evidence_created_at(fix_text)
            if repro_dt and fix_dt:
                ordered = repro_dt <= fix_dt
            else:
                # Fallback to mtime if Created-At not present (pre-patch evidence)
                ordered = os.path.getmtime(reproduction_path) <= os.path.getmtime(fixed_path)
        except OSError:
            ordered = True  # If we can't read, assume ordered
    if not reproduction:
        return False, "缺少 verify-reproduction.md 证据 (reproduction 场景)"
    if not fixed:
        return False, "缺少 verify-fix-regression.md 证据 (修复后回归测试)"
    if not ordered:
        return False, (
            "reproduction 必须在 fix-regression 之前 record (repro_dt <= fix_dt 失败).\n"
            "   根因: fix-regression 的 Created-At 早于 reproduction, 说明先修了 bug 后补 reproduction.\n"
            "   修法: 删除 verify-fix-regression.md 重新 record 让时间戳更晚,\n"
            "         或删除 verify-reproduction.md 重新 record 让时间戳更早.\n"
            "   标准顺序: in-progress → record reproduction → 修复 bug → record fix-regression → review"
        )
    return True, None


# Artifact dependency reference: `spec@<commit>` (SKILL-PROPOSAL-20261026).
# Declares "this spec consumes artifacts already merged under that commit",
# letting a child spec advance while the parent spec waits on unrelated work.
_ARTIFACT_REF_RE = re.compile(r"^(\S+)@([0-9a-fA-F]{7,40})$")


def _artifact_ref_satisfied(project_root: str, spec_name: str, commit_hash: str) -> bool:
    """True iff the referenced commit is merged AND bound to `spec_name`.

    Three mechanical checks (admin review 2026-11-04 — tightened from the
    proposal's bare "commit exists"):
    1. commit exists in history (`git log` resolves any short hash);
    2. reachable from HEAD (i.e. actually merged into the current line —
       a commit parked on a side branch does not count);
    3. its message carries a `spec: <spec_name>` trailer, anchoring the
       artifact to the declared parent spec (prevents citing an unrelated
       commit to satisfy the gate).
    """
    try:
        log = subprocess.run(
            ["git", "log", "-1", "--format=%H%x09%B", commit_hash],
            cwd=project_root, capture_output=True, text=True, timeout=15,
        )
        if log.returncode != 0 or not log.stdout:
            return False
        full_hash, _, message = log.stdout.partition("\t")
        trailer = re.search(
            rf"^spec:\s*{re.escape(spec_name)}\s*$", message, re.MULTILINE)
        if not trailer:
            return False
        merged = subprocess.run(
            ["git", "merge-base", "--is-ancestor", full_hash, "HEAD"],
            cwd=project_root, capture_output=True, text=True, timeout=15,
        )
        return merged.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# --- goal membership (feat-goal-anchor) ------------------------------------
# Opt-in per project: only projects that own `.agents/goals/` declare goals.
# A goal file carries membership + a one-line objective — never per-spec
# status, which stays in each spec's own `> 状态:` header (single source).

GOAL_SINGLE = "单 spec"


def _goal_root(project_root: str):
    from pathlib import Path as _Path

    return _Path(project_root) / ".agents" / "goals"


def _goal_file(project_root: str, goal_id: str):
    """Return (path, archived) for a goal id, or (None, False).

    Archived goals live in `goals/archive/`. A goal whose header already says
    `> 状态: archived` but was not moved yet is also treated as archived —
    otherwise the archived branch would be unreachable (report r2-B3).
    """
    root = _goal_root(project_root)
    archived = root / "archive" / f"{goal_id}.md"
    if archived.is_file():
        return archived, True
    active = root / f"{goal_id}.md"
    if not active.is_file():
        return None, False
    try:
        head = active.read_text(encoding="utf-8", errors="ignore")[:2000]
    except OSError:
        return active, False
    import re as _re

    m = _re.search(r"^>\s*状态:\s*(\S+)", head, _re.MULTILINE)
    return active, bool(m and m.group(1) == "archived")


def _goal_members(path) -> list[str]:
    """Members listed under `## 规格集合` (one `- <spec-name>` per line)."""
    import re as _re

    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    section = _re.search(
        r"^##\s+规格集合[^\n]*\n([\s\S]*?)(?=^##\s|\Z)", text, _re.MULTILINE
    )
    body = section.group(1) if section else ""
    return _re.findall(r"^-\s*([A-Za-z0-9_.\-]+)\s*$", body, _re.MULTILINE)


def _goal_membership_findings(
    project_root: str,
    spec_name: str,
    metadata_fields: dict,
    assume_opt_in: bool = False,
) -> list["GateFinding"]:
    """Four-state goal gate.

    `assume_opt_in=True` forces the check even when `.agents/goals/` does not
    exist yet — used by `goal_status.py --dry-run-gate` to list the backlog a
    project will face the moment it adopts goals (otherwise opt-in short-circuits
    to "0 blocked" = false green).
    """
    root = _goal_root(project_root)
    if not root.is_dir() and not assume_opt_in:
        return []          # opt-in gate: project has not adopted goals
    owner = (metadata_fields.get("goal_owner") or "").strip()
    if not owner:
        return [GateFinding(
            "goal-owner-missing",
            "缺少目标归属声明（项目已启用 .agents/goals/）",
            "   修法（二选一，加到 spec 头部）：\n"
            f"     > 目标归属: <goal-id>      ← 属于某个多 spec 目标\n"
            f"     > 目标归属: {GOAL_SINGLE}       ← 只有它一个",
        )]
    if owner == GOAL_SINGLE or owner.startswith("单"):
        return []
    path, archived = _goal_file(project_root, owner)
    if path is None:
        return [GateFinding(
            "goal-missing",
            f"目标归属指向不存在的 goal: {owner}",
            f"   修法：创建 .agents/goals/{owner}.md（模板 templates/goal.md），\n"
            f"   或把 spec 头部改成 `> 目标归属: {GOAL_SINGLE}`",
        )]
    if archived:
        return [GateFinding(
            "goal-archived",
            f"目标归属指向已归档的 goal: {owner}",
            f"   两条出路：\n"
            f"     ① 目标复活 → git mv .agents/goals/archive/{owner}.md .agents/goals/ 并把状态改回 active\n"
            f"     ② 本 spec 不属于它 → 改 `> 目标归属: {GOAL_SINGLE}` 或指向其它 goal",
        )]
    members = _goal_members(path)
    if spec_name not in members:
        return [GateFinding(
            "goal-member-missing",
            f"{spec_name} 声明归属 {owner}，但该 goal 的「规格集合」里没有它",
            f"   修法：往 .agents/goals/{owner}.md 的「## 规格集合」追加一行：\n"
            f"     - {spec_name}",
        )]
    return []   # bidirectional OK


def _dependencies_done(project_root: str, dependencies: list[str]) -> bool:
    for dependency in dependencies:
        artifact_ref = _ARTIFACT_REF_RE.match(dependency)
        if artifact_ref:
            if not _artifact_ref_satisfied(
                    project_root, artifact_ref.group(1), artifact_ref.group(2)):
                return False
            continue
        path = os.path.join(project_root, ".agents", "specs", f"{dependency}.md")
        if not os.path.exists(path):
            return False
        with open(path, encoding="utf-8") as handle:
            match = re.search(r">\s*状态:\s*(\S+)", handle.read())
        if not match:
            return False
        # Real spec files carry annotated status tokens (`done（🔴 ...`);
        # strip the non-ASCII suffix before comparing — same convention
        # as impl_trace. Exact comparison used to reject annotated done.
        base_status = re.sub(r"[^\x00-\x7f].*$", "", match.group(1)) or match.group(1)
        if base_status != "done":
            return False
    return True


def _identity_matches(workflow: dict, expected_role: str, actor: str, role: str) -> bool:
    configured = workflow.get("roles", {}).get(expected_role, "").strip()
    if configured:
        # override_approver can act as builder/reviewer when configured
        if role == "override_approver":
            override = workflow.get("roles", {}).get("override_approver", "").strip()
            if override and override == actor:
                return True
        return configured == actor and role == expected_role
    if actor or role:
        return role == expected_role
    return True


def _review_decision_valid(review: str) -> bool:
    marker = re.search(r"^>\s*Decision-Record:\s*([0-9a-f]{16})$", review, re.MULTILINE)
    conclusion = re.search(
        r"\|\s*结论:\s*(approved|changes-requested)(?:\s*\||\s*$)", review
    )
    basis = re.search(r"^-\s*结论依据:\s*(\S.+)$", review, re.MULTILINE)
    evidence = re.search(r"^-\s*已核对的验证证据:\s*(\S.+)$", review, re.MULTILINE)
    reviewer = re.search(r"Reviewer:\s*([^|\n]+)", review)
    if not all((marker, conclusion, basis, evidence, reviewer)):
        return False
    fields = [
        conclusion.group(1).strip(),
        basis.group(1).strip(),
        evidence.group(1).strip(),
        reviewer.group(1).strip(),
    ]
    # 2026-11-22: records written with a non-default role carry the role in the
    # digest (record_review appends it to the payload). A missing Role line, or
    # `Role: reviewer`, keeps the historical 4-field payload so every existing
    # record still validates. Flipping `Role: reviewer` to `override_approver`
    # by hand changes which payload shape is expected and therefore fails here
    # (fail-closed) instead of silently unlocking the override path.
    role_match = re.search(r"Role:\s*([^|\n]+)", review)
    role_norm = (role_match.group(1).strip().lower() if role_match else "reviewer")
    if role_norm and role_norm != "reviewer":
        fields.append(role_norm)
    payload = "\n".join(fields)
    return marker.group(1) == text_digest(payload)


def _record_activity(
    project_root: str,
    spec_name: str,
    current_status: str,
    new_status: str,
    actor: str,
    role: str,
    now: str,
) -> None:
    path = os.path.join(project_root, ".agents", "activity.md")
    existing = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            existing = handle.read().rstrip()
    else:
        existing = "# Workflow Activity"
    entry = (
        f"\n\n- **{now}** `{spec_name}`: `{current_status}` → `{new_status}`"
        f" | Actor: {actor or '未记录'} | Role: {role or '未记录'}\n"
    )
    atomic_write(path, existing + entry)


def _last_actor(project_root: str, spec_name: str, status: str) -> str:
    path = os.path.join(project_root, ".agents", "activity.md")
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as handle:
        content = handle.read()
    matches = re.findall(
        rf"`{re.escape(spec_name)}`: `[^`]+` → `{re.escape(status)}`"
        rf"\s*\|\s*Actor:\s*([^|\n]+)",
        content,
    )
    return matches[-1].strip() if matches else ""




def _emit_fix_state_advisory(project_root: str, spec_name: str) -> None:
    """Advisory: warn the reviewer when bug evidence lacks fix-state anchor.

    'evidence exists, but does not prove the claimed behavior' (Rule 25)
    is a known failure mode where a reproduction or fix-regression test
    passes against the wrong code state (e.g. mocks its own function,
    runs against the wrong commit). The Skill cannot run the tests for the
    user (project-specific tooling, snapshot strategy, network mocks), but
    it CAN require the evidence author to state which code state they used.

    This advisory surfaces missing anchors at spec-ready time. It is
    intentionally advisory (Rule 39: default behaviour, opt-out) so the
    reviewer can decide whether the evidence is real or self-fulfilling.
    Never blocks the gate.
    """
    reproduction_text = _load_evidence_text(
        project_root, spec_name, "verify-reproduction.md"
    )
    fixed_text = _load_evidence_text(
        project_root, spec_name, "verify-fix-regression.md"
    )
    repro_ok = _has_fix_state_anchor(reproduction_text, "before")
    fix_ok = _has_fix_state_anchor(fixed_text, "after")
    if repro_ok and fix_ok:
        return
    missing: list[str] = []
    if not repro_ok:
        missing.append('reproduction evidence missing fix-before state anchor')
    if not fix_ok:
        missing.append('fix-regression evidence missing fix-after state anchor')
    print("WARN  Bug evidence fix-state anchor missing (Rule 25 shared failure mode:")
    print("   evidence exists, but does not prove the claimed behavior):")
    for m in missing:
        print("   - " + m)
    print("   Suggestion: include explicit anchors such as commit hash / revert to X / applied fix / with the fix")
    print("   This is advisory and does NOT block the gate. The reviewer must judge whether the evidence truly depends on the fix code.")

_BLOCKED_KIND_LINE_RE = re.compile(r"^> Blocked-Kind:.*\n?", re.MULTILINE)


def _apply_blocked_kind_line(content: str, new_status: str, reason_kind: str) -> str:
    """Clear any stale `> Blocked-Kind:` line; re-add it when (re)blocking.

    Keeping the kind OUT of the status token preserves the exact-match
    contract of `状态:\\s*(\\S+)` parsers everywhere.
    """
    content = _BLOCKED_KIND_LINE_RE.sub("", content)
    if new_status == "blocked" and reason_kind:
        content = re.sub(
            r"^(> 状态:.*\n)",
            lambda m: m.group(1) + f"> Blocked-Kind: {reason_kind}\n",
            content, count=1, flags=re.MULTILINE,
        )
    return content


def read_blocked_kind(spec_content: str) -> str:
    """Return the spec's Blocked-Kind value ('' when absent)."""
    match = re.search(r"^> Blocked-Kind:\s*(\S+)", spec_content, re.MULTILINE)
    return match.group(1) if match else ""


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Update spec status")
    p.add_argument("project_root", help="Project root directory")
    p.add_argument("spec_name", help="Spec name")
    p.add_argument("status", nargs="?", default=None,
                   help=f"New status: {', '.join(VALID_STATUSES)}")
    p.add_argument("--force", action="store_true", help="Allow non-standard status transition")
    p.add_argument("--reason", default="", help="Required reason when using --force")
    p.add_argument(
        "--reason-kind", default="", choices=sorted(BLOCKED_REASON_KINDS),
        help="blocked 分类（acceptance-env/external-dep/product-decision/tech-blocked），须与 --reason 同用",
    )
    p.add_argument("--actor", default="", help="Person or agent identity")
    p.add_argument("--role", default="", help="Workflow role")
    p.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Suppress the post-transition 'commit your changes' reminder "
        "when the worktree is dirty. Use for documentation-only or "
        "rule-only advances where there is genuinely no code change to "
        "commit. Most code-bearing transitions should commit instead.",
    )
    args = p.parse_args()

    result = set_status(
        os.path.abspath(args.project_root),
        args.spec_name,
        args.status,
        args.force,
        args.reason,
        args.actor,
        args.role,
        allow_dirty=args.allow_dirty,
        reason_kind=args.reason_kind,
    )
    if result is None:
        # Gate rejected the transition (or spec missing / invalid status).
        # Function-level contract: truthy new_status on success, None on
        # rejection — `vibe advance` relies on the same convention. Exit
        # non-zero so batch callers checking returncode don't read a
        # rejection as success (FEEDBACK-20261031 defect 1: exit 0 on
        # gate failure made 12/12 specs report ✓ while 0 advanced).
        raise SystemExit(1)
