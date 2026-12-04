from __future__ import annotations

from common import parse_spec_risk, review_conclusion
"""Pre-advance action checklist for `vibe advance`.

Before `vibe advance` runs the hard gate (per-spec risk profile + spec
metadata + evidence freshness), it asks this module for a list of soft
reminders — things the agent should confirm but the gate does not
enforce. Examples:

  - "verify evidence exists but release evidence is missing"
  - "advance to review requires an independent reviewer (current
    --actor matches builder, expected different)"
  - "worktree is dirty; commit before advancing"
  - "advance to released but release evidence not yet recorded"

Output is advisory only. The advance gate itself remains the source of
truth for hard blocking. To suppress, pass `--no-checklist` to
`vibe advance` (escape hatch for emergencies, mirrors the existing
`--no-verify` / `--quick` family).
"""


import os
import re
from datetime import datetime, timezone
from pathlib import Path


# Phase → expected role for the evidence file that should exist.
# Mirrors the table in record_evidence and set_status (line 644). Kept
# in sync by tests in test_workflow.py.
_PHASE_TO_ROLE = {
    "verify": "builder",
    "release": "releaser",
    "observe": "observer",
}


FUND_SPEC_KEYWORDS = re.compile(
    r"积分|余额|充值|扣费|迁移|删除|价格|支付|退款|"
    r"credit|balance|refund|payment|price",
    re.IGNORECASE,
)


def _evidence_file(project_root: str, spec_name: str, phase: str) -> str:
    return os.path.join(
        project_root, ".agents", "evidence", spec_name, f"{phase}.md"
    )


def _has_evidence_file(project_root: str, spec_name: str, phase: str) -> bool:
    return os.path.exists(_evidence_file(project_root, spec_name, phase))


def _worktree_state(project_root: str) -> str:
    """Return 'clean', 'dirty', or 'not-a-git-repo'."""
    try:
        import subprocess
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=project_root, capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            return "not-a-git-repo"
        return "dirty" if result.stdout.strip() else "clean"
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return "not-a-git-repo"


def _plan_digest_matches(project_root: str, spec_name: str, spec_content: str) -> bool:
    """True if .agents/plans/<spec>.md exists and its 规格摘要 matches the spec."""
    from common import spec_digest
    plan_file = os.path.join(project_root, ".agents", "plans", f"{spec_name}.md")
    if not os.path.exists(plan_file):
        return False
    with open(plan_file, encoding="utf-8") as handle:
        plan_content = handle.read()
    match = re.search(r"规格摘要:\s*([0-9a-f]{16})", plan_content)
    if not match:
        return False
    return match.group(1) == spec_digest(spec_content)


# Phases the agent must have already recorded for the CURRENT transition.
# Mapping: target status → set of evidence phases that should already exist.
# Verify evidence is required before reaching `review`; release before `done`; observe before `released`.
_TARGET_REQUIRES_EVIDENCE = {
    "spec-ready": set(),
    "in-progress": set(),
    "review": {"verify"},
    "released": {"verify", "release"},
    "done": {"verify", "release"},
    "blocked": set(),
    "cancelled": set(),
    "superseded": set(),
    "draft": set(),
}


def _check_evidence_phase(
    project_root: str, spec_name: str, phase: str, profile: dict,
    target: str, spec_type: str = "",
) -> str | None:
    """Return a checklist hint if `phase` is required for the target status
    but no evidence file exists for it. Returns None otherwise.

    `spec_type="bug"` switches the verify hint to require the dual
    reproduction + fix-regression evidence files (mirrors set_status
    `_has_bug_evidence` logic). Other spec types keep the standard
    single verify.md hint.
    """
    if phase not in _TARGET_REQUIRES_EVIDENCE.get(target, set()):
        return None
    # Phases have a 1:1 mapping to risk-profile require_* flags.
    phase_to_flag = {
        "verify": "require_verify",
        "release": "require_release",
        "observe": "require_observe",
    }
    flag = phase_to_flag.get(phase)
    if not flag or not profile.get(flag, False):
        return None

    # Bug spec needs dual evidence at verify gate: reproduction + fix-regression.
    # Mirrors set_status._has_bug_evidence — single verify.md is not enough.
    if phase == "verify" and spec_type == "bug":
        reproduction_path = os.path.join(
            project_root, ".agents", "evidence", spec_name,
            "verify-reproduction.md",
        )
        fixed_path = os.path.join(
            project_root, ".agents", "evidence", spec_name,
            "verify-fix-regression.md",
        )
        missing = []
        if not os.path.exists(reproduction_path):
            missing.append("reproduction")
        if not os.path.exists(fixed_path):
            missing.append("fix-regression")
        if not missing:
            return None
        missing_list = " + ".join(missing)
        return (
            f"advance 前确认: bug spec verify 双向证据缺失 ({missing_list}); "
            f"需要 `verify-reproduction.md` + `verify-fix-regression.md` 双文件 — "
            f"记录命令: `vibe evidence {project_root} {spec_name} verify passed "
            f"--purpose reproduction --configured` + "
            f"`vibe evidence {project_root} {spec_name} verify passed "
            f"--purpose fix-regression --configured`"
        )

    if _has_evidence_file(project_root, spec_name, phase):
        return None
    role = _PHASE_TO_ROLE[phase]
    return (
        f"advance 前确认: {phase} 证据缺失 — 期望 role=`{role}` 记录 "
        f"`vibe evidence {project_root} {spec_name} {phase} passed <...>`"
    )


def _check_reviewer_separation(
    project_root: str, spec_name: str, spec_content: str,
    actor: str, role: str, profile: dict, workflow: dict,
) -> str | None:
    """High-risk: reviewer must not be the same identity as the builder.

    Only fires when:
    - profile is high-risk
    - transition target is "review" or "done" (i.e. review gate applies)
    - workflow.review_separation.required_for includes "high"
    - actor/role match the configured builder (would mean self-review)
    """
    if profile.get("require_role_separation") is False:
        return None
    review_sep = workflow.get("review_separation", {})
    if "high" not in review_sep.get("required_for", []):
        return None
    if not actor or role != "builder":
        return None
    builder = (workflow.get("roles") or {}).get("builder", "")
    if not builder or builder != actor:
        # Either no builder configured (let real gate fail) OR actor is
        # already independent of the builder (no self-review risk).
        return None
    return (
        "advance 前确认: 高风险 + review gate 要求独立 reviewer；"
        f"当前 --actor=`{actor}` 与 builder=`{builder}` 相同，"
        "请换 session 或 `--role override_approver --reason ...`"
    )


def _check_worktree_state(project_root: str) -> str | None:
    state = _worktree_state(project_root)
    if state == "dirty":
        return (
            "advance 前确认: 工作区有未 commit 改动（`vibe commit` 走 Rule 53 gate）"
        )
    return None


def _check_done_clean_worktree(project_root: str, target: str) -> str | None:
    """2026-08-10: done before clean worktree causes snapshot/review loops."""
    if target != "done":
        return None
    if _worktree_state(project_root) != "dirty":
        return None
    return (
        "advance 前确认: done 前工作区应 clean；先提交 evidence/修复文件，"
        "再确认最新 review-decision Snapshot 与当前 HEAD 匹配，避免反复重录审查"
    )


def _check_plan_digest(
    project_root: str, spec_name: str, spec_content: str,
    current_status: str,
) -> str | None:
    """Plan digest mismatch — only relevant when spec is in-progress or later."""
    in_progress_states = {"in-progress", "review", "done"}
    if current_status not in in_progress_states:
        return None
    if _plan_digest_matches(project_root, spec_name, spec_content):
        return None
    return (
        f"advance 前确认: 实施计划 (.agents/plans/{spec_name}.md) 摘要已过期，"
        f"重新生成后再 advance（`vibe plan <project_root> {spec_name}`）"
    )


def _plan_version(content: str) -> int:
    """Return numeric Plan-Version, defaulting to 1 for legacy plans."""
    match = re.search(r"Plan-Version:\s*v?(\d+)", content, re.IGNORECASE)
    return int(match.group(1)) if match else 1


def _plan_eval_files(project_root: str, spec_name: str) -> dict[int, str]:
    """Return {version: filename} for review-<spec>-plan-vN files."""
    reviews_dir = os.path.join(project_root, ".agents", "reviews")
    if not os.path.isdir(reviews_dir):
        return {}
    versions: dict[int, str] = {}
    for filename in os.listdir(reviews_dir):
        match = re.fullmatch(
            rf"review-{re.escape(spec_name.lower())}-plan-v(\d+)\.md",
            filename.lower(),
        )
        if match:
            versions[int(match.group(1))] = filename
    return versions


def _near_plan_eval_files(project_root: str, spec_name: str) -> list[str]:
    """Return plan-eval-looking files that do not match the strict name."""
    reviews_dir = os.path.join(project_root, ".agents", "reviews")
    if not os.path.isdir(reviews_dir):
        return []
    prefix = f"review-{spec_name.lower()}-plan"
    result = []
    for filename in os.listdir(reviews_dir):
        lowered = filename.lower()
        if not lowered.startswith(prefix) or not re.search(r"plan-v", lowered):
            continue
        exact = re.fullmatch(
            rf"review-{re.escape(spec_name.lower())}-plan-v\d+\.md",
            lowered,
        )
        if not exact:
            result.append(filename)
    return sorted(result)


def plan_eval_approved(project_root: str, spec_name: str, plan_content: str) -> bool:
    """True when the latest plan eval file matches Plan-Version and is APPROVED."""
    versions = _plan_eval_files(project_root, spec_name)
    if not versions:
        return False
    latest_version = max(versions)
    if latest_version != _plan_version(plan_content):
        return False
    path = os.path.join(project_root, ".agents", "reviews", versions[latest_version])
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return False

    # 2026-12-04：结构化结论优先。正文扫描（下面那段 legacy 兜底）会把
    # 「结论依据」里的历史叙述当成本轮结论 —— 一份头部 approved、正文写到
    # 「r1/r2/r3/r4 均 CHANGES_REQUESTED」的评审因此被判未通过；反过来，
    # 在否决记录末尾追加一句 VERDICT APPROVED 就能翻转判定。结论只有一个
    # 权威来源：`record_review` 写入并被 Decision-Record 覆盖的那个字段。
    structured = review_conclusion(text)
    if structured:
        return structured == "approved"

    # legacy（无结构化字段的旧记录）：保持原行为，绝不把「读不到」当「没通过」
    lowered = text.lower()
    not_approved_re = re.search(r"NOT\s+APPROVED|未通过|未批准", text, re.IGNORECASE)
    approved_positions = [
        m.end()
        for m in re.finditer(
            r"(?:VERDICT\s*[-:：]\s*|结论\s*[:：]\s*)?APPROVED\b",
            text,
            re.IGNORECASE,
        )
    ]
    changes_positions = [
        m.end()
        for m in re.finditer(
            r"(?:VERDICT\s*[-:：]\s*|结论\s*[:：]\s*)?CHANGES_REQUESTED\b",
            text,
            re.IGNORECASE,
        )
    ]
    if not approved_positions and not changes_positions:
        return False
    last_verdict = max(approved_positions + changes_positions)
    if last_verdict in changes_positions:
        return False
    return not bool(not_approved_re)


def plan_eval_version_mismatch_hint(
    project_root: str,
    spec_name: str,
    plan_content: str,
) -> str:
    """Actionable hint when plan-eval files outrun Plan-Version (GATE-F1).

    Rule 71 requires latest review-file version == Plan-Version. Two
    different situations produce the SAME mismatch, and they need OPPOSITE
    actions:

      (a) verdict-only confirmation round — the review is named after the
          ROUND (vN+1) while plan content did not change, so Plan-Version
          stays N. Correct action: append the confirmation to the CURRENT
          vN file instead of creating vN+1.
      (b) the plan genuinely changed — Plan-Version is stale and the vN+1
          review is the right file. Correct action: bump Plan-Version.

    Before 2026-11-18 the hint stated only (a), so an agent whose plan HAD
    changed read "若是 verdict-only..." and had nothing to act on — it spent
    an extra round guessing (measured: 1 wasted round in the source spec).
    The hint now names both branches with their concrete action. There is no
    `--bump` command; (b) is a one-line metadata edit, which this text says
    explicitly rather than leaving the agent to invent one.

    Pure hint; the judging predicate is untouched.
    """
    versions = _plan_eval_files(project_root, spec_name)
    if not versions:
        return ""
    latest = max(versions)
    plan_ver = _plan_version(plan_content)
    if latest <= plan_ver:
        return ""
    return (
        f"；评审文件已是 v{latest} 但 Plan-Version 仍是 v{plan_ver}，"
        f"先判断是哪种情况："
        f"(a) verdict-only 确认轮（plan 内容未改）→ 把确认段追加到当前 "
        f"review-<spec>-plan-v{plan_ver}.md，不要新建 v{latest} 文件；"
        f"(b) plan 内容确实改过 → 把 plan 头部 `> Plan-Version: v{plan_ver}` "
        f"改为 v{latest}（无 --bump 命令，手改这一行即可），再重跑 plan 评估"
    )


def plan_eval_latest_conclusion(
    project_root: str, spec_name: str, plan_content: str
) -> tuple[str, str]:
    """最新一版（且 Plan-Version 匹配的）plan 评估的结构化结论 + 文件名。

    2026-12-04：阻断文案原来只说「至少 1 轮独立 APPROVED」，agent 无法区分
    「根本没评过」和「评了但结论是 changes-requested」—— 前者写评估，后者再
    跑一轮，动作完全不同。这里把机器实际读到的结论报出来。
    """
    versions = _plan_eval_files(project_root, spec_name)
    if not versions:
        return "", ""
    latest = max(versions)
    name = versions[latest]
    if latest != _plan_version(plan_content):
        return "", name
    try:
        with open(os.path.join(project_root, ".agents", "reviews", name),
                  encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return "", name
    return review_conclusion(text), name


def plan_eval_required(
    project_root: str,
    spec_name: str,
    spec_content: str,
    plan_content: str,
) -> bool:
    """Rule 71: high/medium-risk plans need approved independent eval."""
    # 单一解析入口（2026-11-23）—— 旧写法无行首锚点 + 只认枚举值，
    # `> 风险: low（CSS 修复）` 匹配不到 → 落默认 medium（low 被当 medium）。
    risk = parse_spec_risk(spec_content)
    if risk == "low":
        return False
    return not plan_eval_approved(project_root, spec_name, plan_content)


def _check_fund_spec_plan_eval_rounds(
    project_root: str,
    spec_name: str,
    spec_content: str,
    target_status: str,
    max_rounds: int = 5,
) -> str | None:
    """Rule 71: high/medium plans require independent eval until approved."""
    if target_status != "in-progress":
        return None
    plan_file = os.path.join(project_root, ".agents", "plans", f"{spec_name}.md")
    if not os.path.exists(plan_file):
        return None
    with open(plan_file, encoding="utf-8") as handle:
        plan_content = handle.read()
    versions = _plan_eval_files(project_root, spec_name)
    latest = max(versions) if versions else 0
    plan_ver = _plan_version(plan_content)
    # Round count is the Plan-Version, which is monotonic, NOT the number of
    # surviving review files. A loop that ran 11 rounds may leave only
    # review-<spec>-plan-v11.md behind (earlier rounds deleted or never
    # committed), so len(versions) undercounts badly: 11 rounds read as 1 and
    # the cap check silently passed.
    rounds = max(plan_ver, latest, len(versions))
    cap_hit = bool(max_rounds) and rounds >= max_rounds
    approved = not plan_eval_required(project_root, spec_name, spec_content, plan_content)
    if approved:
        # The loop converged. Still surface an exceeded cap: the project cap
        # exists to catch runaway evaluation, and "converged on round 11 of 5"
        # is exactly the runaway the cap is meant to expose.
        if cap_hit:
            return (
                f"方案评估循环已跑 {rounds} 轮（超过上限 {max_rounds}）后才 APPROVED："
                f"请上报管理员复盘为何未提前收敛 (Rule 71/Skill-R-D-83b)"
            )
        return None
    near = _near_plan_eval_files(project_root, spec_name)
    near_msg = ""
    if near:
        near_msg = (
            "；发现相似但命名不合规的文件: "
            + ", ".join(near[:3])
            + "（正确格式: review-<spec>-plan-vN.md，版本纯数字、无后缀）"
        )
    limit_msg = ""
    if cap_hit:
        limit_msg = f"；已达评估轮次上限（{rounds}/{max_rounds}），请上报管理员处理"
    mismatch_msg = plan_eval_version_mismatch_hint(
        project_root, spec_name, plan_content)
    return (
        f"high/medium-risk spec 进入 in-progress 前需完成独立方案评估循环："
        f"当前 Plan-Version v{plan_ver}，识别到 {len(versions)} 个 plan 评估文件"
        f"（最新 v{latest}）。请用独立 session 评估；如有修改则升 Plan-Version 后重评，"
        f"直到 APPROVED 且无修改 (Rule 71){near_msg}{mismatch_msg}{limit_msg}"
    )


def _check_changelog_pre_done(
    project_root: str, spec_name: str, target: str,
) -> str | None:
    """If advancing to done/released, warn if no changelog entry exists.

    Changelog is auto-generated by `vibe advance` to `released` via
    set_status, but specs that go directly to `done` (common in projects
    that don't use released status) skip the check. 142 done specs in the
    Gemkeep project had no changelog entry because of this gap.
    """
    if target not in ("done", "released"):
        return None
    changelogs_dir = os.path.join(project_root, ".agents", "changelogs")
    if not os.path.isdir(changelogs_dir):
        return (
            "advance 前确认: 目标=" + target + " 但 changelogs 目录不存在 —— "
            "先 `vibe changelog <project_root>` 生成 changelog"
        )
    # Check if any changelog file mentions the spec name
    for fname in sorted(os.listdir(changelogs_dir)):
        if not fname.startswith("CHANGELOG-"):
            continue
        fpath = os.path.join(changelogs_dir, fname)
        try:
            with open(fpath, encoding="utf-8") as handle:
                if spec_name in handle.read():
                    return None  # found in changelog
        except OSError:
            continue
    return (
        "advance 前确认: 目标=" + target + " 但 spec `" + spec_name
        + "` 未出现在任何 changelog 中 —— "
        "先 `vibe changelog <project_root>` 更新 changelog"
    )


def _check_release_evidence_pre_done(
    project_root: str, spec_name: str, profile: dict, target: str,
) -> str | None:
    """If user is advancing to done but release evidence not recorded."""
    if target != "done":
        return None
    if not profile.get("require_release", False):
        return None
    if _has_evidence_file(project_root, spec_name, "release"):
        return None
    return (
        "advance 前确认: 目标=done 但 release 证据未 record —— "
        f"先 `vibe evidence {project_root} {spec_name} release passed <...>`"
    )


# 2026-07-12c 候选 1 方案 A: evidence record 后还没 commit, advance 之前提示
# "record → commit → snapshot stale → fail → re-record" 死循环路径。
# 配套 set_status._snapshot_recent_enough (1800s 容差) 工作: gate 已放宽,
# hint 在前端提醒 agent 避免 evidence record 完先 commit 再 advance 的踩坑。
# 仅 advisory, 不阻塞 advance gate; 用 --no-checklist 跳过。
_RECENT_EVIDENCE_WINDOW_SECONDS = 1800


def _check_recent_evidence_pending_commit(
    project_root: str, spec_name: str, target_status: str,
) -> str | None:
    """Advisory: 必填 evidence 在 30 分钟内 record 且工作区 dirty。

    提示 "先 commit 再 advance 会让 Snapshot stale 触发 snapshot 不匹配
    gate fail; 直接 advance 会过 (gate 已放宽 30 分钟 recency 容差)"。
    """
    phase_required = _TARGET_REQUIRES_EVIDENCE.get(target_status, set())
    if not phase_required:
        return None
    if _worktree_state(project_root) != "dirty":
        return None
    for phase in sorted(phase_required):
        evidence_path = _evidence_file(project_root, spec_name, phase)
        if not os.path.exists(evidence_path):
            continue
        try:
            with open(evidence_path, encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            continue
        match = re.search(r">\s*Created-At:\s*(\S+)", text)
        if not match:
            continue
        raw = match.group(1).strip()
        iso = raw.replace("Z", "+00:00") if raw.endswith("Z") else raw
        try:
            created_dt = datetime.fromisoformat(iso)
        except ValueError:
            continue
        if created_dt.tzinfo is None:
            created_dt = created_dt.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - created_dt).total_seconds()
        if age > _RECENT_EVIDENCE_WINDOW_SECONDS or age < 0:
            continue
        return (
            f"advance 前确认: {phase} 证据在 {int(age)}秒前 record，"
            f"工作区 dirty —— 若先 `vibe commit` 再 advance，"
            f"Snapshot 字段会 stale 触发 snapshot 不匹配 gate fail。\n"
            f"   路径 A (推荐): 直接 advance (gate 已放宽 30 分钟 recency 容差, 会接受)\n"
            f"   路径 B: 先 commit, 再 record 一份新 evidence 让 Snapshot 跟上 HEAD, 再 advance"
        )
    return None
# Frontend / browser-affecting spec detection (advisory, R55 form-pass-safe).
# Real bug retro: fix-membership-tier-stale-cache 是 localStorage + DOM bug,
# verify 阶段只跑 pytest 1674 pass, 没浏览器实测 → 误判已覆盖。
#
# Heuristic keywords are universal web-dev terms (no project-specific names).
# Trigger only when verify evidence file exists but lacks any browser smoke
# trace — if no verify evidence at all, the upstream evidence-phase check
# already flags that, no need to duplicate.
_FRONTEND_KEYWORDS = re.compile(
    r"frontend/|浏览器|localStorage|DOM|UI 渲染|浏览器实测|browser smoke"
    r"|browser\s*test|chrome|safari|firefox|devtools",
    re.IGNORECASE,
)
_BROWSER_SMOKE_KEYWORDS = re.compile(
    r"browser|chrome|safari|firefox|手动|实测|smoke|devtools"
    r"|playwright|puppeteer|selenium",
    re.IGNORECASE,
)


def _check_frontend_browser_test(
    project_root: str, spec_name: str, spec_content: str, target: str,
) -> str | None:
    """Frontend / browser-affecting spec — verify evidence 应含浏览器实测痕迹。

    Advisory only: 不阻塞 advance, 仅在 spec 命中前端关键词且 verify evidence
    找不到任何 browser smoke 痕迹时, 给 agent 一个提醒。
    """
    if target not in {"review", "released", "done"}:
        return None
    if not _FRONTEND_KEYWORDS.search(spec_content):
        return None
    # Only fire when verify evidence exists (otherwise evidence-phase check
    # upstream already handles "missing verify" — don't duplicate).
    if not _has_evidence_file(project_root, spec_name, "verify"):
        return None
    verify_path = _evidence_file(project_root, spec_name, "verify")
    try:
        with open(verify_path, encoding="utf-8") as handle:
            verify_text = handle.read()
    except OSError:
        return None
    if _BROWSER_SMOKE_KEYWORDS.search(verify_text):
        return None
    return (
        "spec 涉及前端 / 浏览器 (localStorage / DOM / UI), "
        "verify 证据未发现浏览器实测痕迹 (browser / chrome / playwright 等), "
        "建议补充 PC + 移动端浏览器 smoke (advisory, 不阻塞)"
    )



# 2026-07-19 候选 1: degradation-path 验证覆盖 advisory。
# 4/259 retro 出现 "happy-path verified, degradation-path missing"。
# Agent 只验证正常路径，未验证降级/异常路径，导致 bug 在生产环境才暴露。
# 跟 R28 互补: R28 说"不够", 本检查说"缺什么"。
_DEGRADATION_KEYWORDS = re.compile(
    r"错误处理|异常|降级|fallback|容错|retry|timeout|边界|空值|null|none|empty"
    r"|条件分支|多角色|权限|denied|forbidden|403|404|500|error|exception"
    r"|on.error|catch|except|try",
    re.IGNORECASE,
)
_HAPPY_PATH_ONLY_SIGNALS = re.compile(
    r"测试通过|已验证|verified|all.pass|100%.pass|全量通过",
    re.IGNORECASE,
)
_NON_HAPPY_PATH_SIGNALS = re.compile(
    r"error|exception|fail|denied|forbidden|403|404|500|timeout|retry"
    r"|fallback|降级|空值|null|none|empty|边界|异常",
    re.IGNORECASE,
)


def _check_degradation_path_coverage(
    project_root: str, spec_name: str, spec_content: str, target: str,
) -> str | None:
    """Advisory: spec 涉及降级/异常逻辑但 verify evidence 只含 happy path。

    只在以下条件同时满足时触发:
    1. target 是 review/released/done (verify 阶段已完成)
    2. spec 内容含降级/异常/错误处理关键词
    3. verify evidence 存在
    4. verify evidence 含 "测试通过" 类信号但不含任何非 happy path 信号
    """
    if target not in {"review", "released", "done"}:
        return None
    if not _DEGRADATION_KEYWORDS.search(spec_content):
        return None
    if not _has_evidence_file(project_root, spec_name, "verify"):
        return None
    verify_path = _evidence_file(project_root, spec_name, "verify")
    try:
        with open(verify_path, encoding="utf-8") as handle:
            verify_text = handle.read()
    except OSError:
        return None
    has_happy_claim = bool(_HAPPY_PATH_ONLY_SIGNALS.search(verify_text))
    has_non_happy = bool(_NON_HAPPY_PATH_SIGNALS.search(verify_text))
    if not has_happy_claim or has_non_happy:
        return None
    return (
        "spec 涉及降级/异常/错误处理逻辑, verify evidence 只含 happy path 声明, "
        "未发现降级路径验证 (error/exception/timeout/fallback/空值等)。 "
        "建议补充 degradation path 验证 (advisory, 不阻塞)"
    )



# Rule 57.1: plan structure check
def _check_rule57_plan_structure(
    project_root: str, spec_name: str, target: str,
) -> str | None:
    """Advisory: plan should have phase/task sub-bullets with descriptions."""
    if target not in {"in-progress", "review", "released", "done"}:
        return None
    plan_file = os.path.join(project_root, ".agents", "plans", f"{spec_name}.md")
    if not os.path.exists(plan_file):
        return None
    try:
        with open(plan_file, encoding="utf-8") as handle:
            plan_text = handle.read()
    except OSError:
        return None
    # Check for ### sections with bullet content
    sections = re.findall(r'###\s+.+?\n((?:[^\n]|\n(?!\s*###))*)', plan_text, re.DOTALL)
    if not sections:
        return None
    empty_sections = 0
    for section in sections:
        # Count bullets with actual description (not just checkbox)
        bullets = re.findall(r'^\s*-+\s*(?:\[.\]\s*)?(.+)', section, re.MULTILINE)
        meaningful = [b for b in bullets if len(b.strip()) > 5 and b.strip() not in {"TBD", "TODO", "待定"}]
        if not meaningful:
            empty_sections += 1
    if empty_sections > 0:
        return (
            f"plan 有 {empty_sections} 个 phase 段缺少 sub-bullets 描述 (Rule 57.1); "
            "每个 task bullet 应含: 做什么 + 怎么验证 + 涉及文件"
        )
    return None


# Rule 12/44: composed-path and impact analysis checks
_MULTI_COMPONENT_RE = re.compile(
    r"parser.*download|download.*upload|frontend.*backend|"
    r"client.*server|api.*db|ui.*api",
    re.IGNORECASE,
)
_MODIFICATION_RE = re.compile(
    r"修改|重构|替换|refactor|replace|rewrite|modify|改写",
    re.IGNORECASE,
)


def _check_composed_path_coverage(
    project_root: str, spec_name: str, spec_content: str, target: str,
) -> str | None:
    """Advisory (Rule 12): spec involving multiple components should verify composed paths."""
    if target not in {"review", "released", "done"}:
        return None
    if not _MULTI_COMPONENT_RE.search(spec_content):
        return None
    if not _has_evidence_file(project_root, spec_name, "verify"):
        return None
    verify_path = _evidence_file(project_root, spec_name, "verify")
    try:
        with open(verify_path, encoding="utf-8") as handle:
            verify_text = handle.read()
    except OSError:
        return None
    # Check if evidence mentions composed/combined/integration path
    composed_re = re.compile(
        r"组合|composed|combined|integration|端到端|e2e|end.to.end|全链路",
        re.IGNORECASE,
    )
    if composed_re.search(verify_text):
        return None
    return (
        "spec 涉及多组件组合 (Rule 12), verify evidence 未发现组合路径验证, "
        "建议补充端到端或组合路径测试 (advisory, 不阻塞)"
    )


def _check_impact_analysis_table(
    spec_content: str, target: str,
) -> str | None:
    """Advisory (Rule 44): spec modifying existing features should have impact analysis."""
    if target not in {"review", "released", "done"}:
        return None
    if not _MODIFICATION_RE.search(spec_content):
        return None
    # Check if spec has impact analysis section
    impact_re = re.compile(
        r"##\s+(?:影响分析|Impact.Analysis|影响范围分析|Read-Path Impact)",
        re.IGNORECASE,
    )
    if impact_re.search(spec_content):
        return None
    return (
        "spec 涉及修改现有功能 (Rule 44), 建议补 Impact Analysis Table, "
        "列出每个受影响的调用点/消费者 (advisory, 不阻塞)"
    )

def build_advance_checklist(
    project_root: str,
    spec_name: str,
    spec_content: str,
    current_status: str,
    target_status: str,
    profile: dict,
    workflow: dict,
    actor: str = "",
    role: str = "",
    spec_type: str = "",
) -> list[str]:
    """Return a list of soft reminder strings, in priority order.

    Empty list means "nothing to flag" — advance gate can run as usual.
    """
    hints: list[str] = []

    # 1. Phase-evidence hints (verify / release / observe).
    #    Done for all transitions where the phase is required, because the
    #    agent may have forgotten to record evidence for a phase that was
    #    already enforced by the previous gate.
    for phase in ("verify", "release", "observe"):
        hint = _check_evidence_phase(
            project_root, spec_name, phase, profile, target_status,
            spec_type=spec_type,
        )
        if hint:
            hints.append(hint)

    # 2. Release-evidence-before-done (explicit reminder even if release
    #    evidence is not required by profile — it's a common case).
    hint = _check_release_evidence_pre_done(
        project_root, spec_name, profile, target_status,
    )
    if hint:
        hints.append(hint)

    # 3. Reviewer separation (high-risk only).
    hint = _check_reviewer_separation(
        project_root, spec_name, spec_content, actor, role, profile, workflow,
    )
    if hint:
        hints.append(hint)

    # 4. Worktree cleanliness — only when profile requires it.
    if profile.get("require_clean_worktree", False):
        hint = _check_worktree_state(project_root)
        if hint:
            hints.append(hint)

    # 5. Plan digest freshness — for in-progress or later.
    hint = _check_plan_digest(project_root, spec_name, spec_content, current_status)
    if hint:
        hints.append(hint)

    # 6. Changelog check before done/released (advisory).
    hint = _check_changelog_pre_done(project_root, spec_name, target_status)
    if hint:
        hints.append(hint)

    # 7. Frontend / browser smoke coverage (advisory, 2026-07-10 retro).
    hint = _check_frontend_browser_test(
        project_root, spec_name, spec_content, target_status,
    )
    if hint:
        hints.append(hint)

    # 7. Recent evidence pending commit (2026-07-12c 候选 1 方案 A).
    #    Advisory only — 配套 set_status._snapshot_recent_enough 30 分钟容差,
    #    提醒 agent "evidence record → commit → snapshot stale → fail" 死循环路径。
    hint = _check_recent_evidence_pending_commit(
        project_root, spec_name, target_status,
    )
    if hint:
        hints.append(hint)

    # 8. Degradation-path coverage (2026-07-19 候选 1).
    #    Advisory: spec 涉及降级/异常逻辑但 verify evidence 只含 happy path。
    hint = _check_degradation_path_coverage(
        project_root, spec_name, spec_content, target_status,
    )
    if hint:
        hints.append(hint)

    # 9. Plan structure (Rule 57.1): plan should have sub-bullets.
    hint = _check_rule57_plan_structure(
        project_root, spec_name, target_status,
    )
    if hint:
        hints.append(hint)

    # 10. Composed-path coverage (Rule 12): multi-component specs.
    hint = _check_composed_path_coverage(
        project_root, spec_name, spec_content, target_status,
    )
    if hint:
        hints.append(hint)

    # 11. Impact analysis table (Rule 44): modification specs.
    hint = _check_impact_analysis_table(
        spec_content, target_status,
    )
    if hint:
        hints.append(hint)

    # 12. Fund-related plan evaluation depth (2026-08-06).
    hint = _check_fund_spec_plan_eval_rounds(
        project_root, spec_name, spec_content, target_status,
        max_rounds=(workflow.get("plan_eval", {}) or {}).get("max_rounds", 5),
    )
    if hint:
        hints.append(hint)

    # 13. Done-before-clean-worktree guard (2026-08-10).
    hint = _check_done_clean_worktree(project_root, target_status)
    if hint:
        hints.append(hint)

    # 14. Knowledge artifact for feature specs (2026-10-28,
    #     SKILL-PROPOSAL-20261028-spec-knowledge-artifact).
    hint = _check_knowledge_artifact(spec_content, spec_type, target_status)
    if hint:
        hints.append(hint)

    # 15. Done-but-not-closed guard (2026-11-03,
    #     SKILL-PROPOSAL-20261103-DONE-BUT-NOT-CLOSED).
    hint = _check_impl_trace(project_root, spec_name, current_status, target_status)
    if hint:
        hints.append(hint)

    return hints


def _check_impl_trace(
    project_root: str, spec_name: str, current_status: str, target_status: str,
) -> str | None:
    """Spec not yet in-progress but implementation commits already exist.

    2026-11-03: 7 such specs found in one session (oldest 37 days, one in
    production 35 days) — implementation landed while the spec stayed at
    spec-ready, so the queue read as 未开工 and agents nearly re-implemented
    ~1500 lines. If someone now advances such a spec (start work or block
    it), remind them closing work comes first: re-verify the existing
    implementation instead of writing it again. Advisory only — a trace is
    a prioritization signal, not proof of correctness.
    """
    if current_status not in {"draft", "spec-ready"}:
        return None
    try:
        from impl_trace import scan_impl_traces
        trace = scan_impl_traces(project_root).get(spec_name)
    except Exception:  # noqa: BLE001 — never break the checklist
        return None
    if not trace:
        return None
    return (
        f"该 spec 已有实现痕迹（{trace['count']} commits, 最新 {trace['last_date']}）"
        f"但状态仍是 {current_status} —— 属「做完没关」：先复验已有实现并走完状态机"
        f"（vibe advance {spec_name} review），不要重新实施"
    )


def _check_knowledge_artifact(
    spec_content: str, spec_type: str, target_status: str,
) -> str | None:
    """2026-10-28 (SKILL-PROPOSAL-20261028-spec-knowledge-artifact).

    Feature specs reaching review/released/done should have answered
    "what long-term knowledge does this leave behind" (evergreen
    module doc / ADR equivalent). A real conclusion = non-empty line
    under 「## 知识产物」 after HTML comments are stripped — the
    template stub ships comment-only, so an unfilled stub reads as
    missing. Advisory hint only; strict enforcement belongs to
    project extensions (they can check file existence / index
    registration at write time, earlier than any CLI gate could).
    """
    if spec_type != "feature":
        return None
    if target_status not in {"review", "released", "done"}:
        return None
    if "## 知识产物" not in spec_content:
        return (
            "知识产物未回答（推荐）：新功能应留下长期知识 —— "
            "建/沿用常青文档（如 docs/modules/<功能>.md），或在 spec 中写明豁免理由"
        )
    body = re.sub(r"<!--.*?-->", "", spec_content, flags=re.DOTALL)
    m = re.search(
        r"^##\s*知识产物\s*\n(.*?)(?=^##\s|\Z)", body, re.MULTILINE | re.DOTALL
    )
    if not m or not m.group(1).strip():
        return (
            "「知识产物」段仍只有注释、没有结论："
            "建/沿用常青文档，或写明豁免理由"
        )
    return None


def print_advance_checklist(
    project_root: str,
    spec_name: str,
    spec_content: str,
    current_status: str,
    target_status: str,
    profile: dict,
    workflow: dict,
    actor: str = "",
    role: str = "",
    spec_type: str = "",
) -> int:
    """Print the checklist; return the hint count (0 means no checklist)."""
    hints = build_advance_checklist(
        project_root, spec_name, spec_content, current_status, target_status,
        profile, workflow, actor, role, spec_type=spec_type,
    )
    if not hints:
        return 0
    print()
    print(f"📋 Advance 前 action checklist — {spec_name} ({current_status} → {target_status}):")
    for index, hint in enumerate(hints, 1):
        print(f"   [{index}/{len(hints)}] {hint}")
    print("   (advisory only, 不阻塞 advance; 如确认全部完成可继续)")
    print("   (跳过: `vibe advance --no-checklist`)")
    print(f"<!-- vibe:advance_checklist: count={len(hints)} spec={spec_name} transition={current_status}->{target_status} -->")
    return len(hints)
