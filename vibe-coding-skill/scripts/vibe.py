#!/usr/bin/env python3
from __future__ import annotations
"""Single dispatcher for the Vibe Coding workflow.

Codex should invoke this internally after interpreting the user's natural language.
"""

import argparse
import subprocess
import json
import os
import sys
from pathlib import Path

import confirm_risk
import install_auxiliary
import install_wrapper
import create_retro
import create_intent
import create_spec
import create_ui_contract
import doctor_project
import generate_plan
import generate_prompt
import generate_review
import generate_changelog
import knowledge_gate
import manage_specs
import migrate_project
import archive_status
import commit
import upgrade
import version_bump
import tidy
import verify_only
import policy_sources
import project_status
import shlex
import record_evidence
import workflow_state
import record_review

# 2026-12-04: `vibe commit` parses these in commit.py's _parse_manual_argv
# (argparse.REMAINDER swallows them otherwise), so they never appeared in
# `--help` — an agent that discovers the CLI through help would never find
# the trivial lane or the no-spec exemption. Listed here, one line each,
# only to make them discoverable; the real parsing stays in commit.py.
_COMMIT_MANUAL_FLAGS = """\
vibe-specific flags (parsed by commit.py, must come BEFORE git args):
  --preflight           Read-only: report EVERY blocker at once (spec gate,
                        --no-verify reason, trivial-kind vs runtime code) plus
                        the exact review-summary skeleton with line ranges.
                        Does not stage, verify, or write a marker.
  --trivial-kind {docs|config|agents-md}  Fast lane: no spec/plan/independent
                        review. Rejected for runtime code (executable extensions).
  --no-verify [reason]  Escape hatch: skip verify. Runtime code REQUIRES a
                        reason since 2026-12-04 (exit 13 otherwise).
  --no-spec-reason [r]  Exemption for the no-spec gate; the reason lands in a
                        No-Spec-Reason trailer.
  --reviewed --review-summary / --review-summary-file
                        Step 2 of the two-step flow; records the review claim.
"""
# 2026-07-10 (09f candidate 2): surfaced in `vibe evidence --help` so
# agents that DO read help get the correct --command invocation
# pattern. R36 misplaced_vibe_options catches the wrong case (vibe
# flag inside --command value); this epilog catches the right case
# (multi-shell-command pipe / quote). Real bug retro: 反思 2 — agent
# passed --command twice and bash ate the second flag as an argument.
EVIDENCE_EPILOG = """\
examples:
  # OK — single shell command:
  vibe evidence . spec-name verify passed --command "pytest tests/ -v"

  # OK — multi-command via bash -c (avoids bash eating --command twice):
  vibe evidence . spec-name verify passed \
    --command "bash -c 'git show HEAD~1:frontend/app.js | grep -n hardcode'"

  # OK — multi-command via pipe:
  vibe evidence . spec-name verify passed \
    --command "git show HEAD~1:frontend/app.js | grep -n hardcode"

  # WRONG (R36 misplaced_vibe_options fail-fast):
  vibe evidence . spec-name verify passed --command pytest --configured

  # WRONG (bash eats second --command):
  vibe evidence . spec-name verify passed --command "git log" --command "pytest -v"

troubleshooting:
  Bash 把 --command 解释成第一个命令的参数 → 用 bash -c 包住整段 shell
  pipe | 在 --command value 里被 quote escape 弄坏 → 用 bash -c 或 shlex 拆分
  vibe flag (--configured / --actor / --role) 出现在 --command 之后 → R36 报错

AC reference format (verify phase 必须):
  ✅ AC1, AC2, AC3, AC4, AC5, AC6, AC7    ← 每个 AC token 单独写
  ✅ AC1 AC2 AC3 AC4 AC5 AC6 AC7           ← 空格分隔
  ❌ AC1-7                                  ← 区间写法, gate 正则只匹配首个数字
  ❌ AC1~7 / AC1..7                         ← 同上

  Gate regex: AC + 可选连字符 + 可选空白 + 数字 (每个 ACn token 必须独立匹配)
  区间写法会被打回, 然后每个 AC 重写一次。Retro: fix-membership-tier-stale-cache
  advance to review 第一次报 "缺少验收标准引用: AC2-AC7", 根因是 description
  写 "AC1-7" — AC1 匹配了, AC2-7 没匹配。

参数位置 (2026-07-11 候选 1):
  vibe evidence <project_root> <spec_name> <phase> <result> [--purpose P] [--configured]

  phase:    observe | release | verify       (位置 3, 必填)
  result:   passed | failed | not-applicable (位置 4, 必填)
  purpose:  --purpose 标志                  (默认 standard, 不是位置参数)

常见错误:
  ❌ vibe evidence . my-spec verify fix-regression passed --configured
     (把 --purpose 值写到 <result> 位置, argparse 报 invalid choice: 'fix-regression')
  ✅ vibe evidence . my-spec verify passed --purpose fix-regression --configured

  ❌ vibe evidence . my-spec verify passed
     (缺 non-empty evidence 描述, gate 报 "证据说明不能为空")
  ✅ vibe evidence . my-spec verify passed "ran pytest tests/ -v"
  ✅ vibe evidence . my-spec verify passed --command "pytest tests/ -v"

Position order (REQUIRED — argparse nargs=REMAINDER on --command 吞掉后续 flag):
  vibe evidence <project_root> <spec_name> <phase> <result> [description...]
        [before --command flags]
        --actor <name> --role <role> --purpose <purpose> --configured
        --append --force-overwrite
        --command "<cmd>"        <- must come LAST (REMAINDER swallows later flags)

常见错误 (retro-empirical 2026-07-12):
  ❌ --command 在前, --actor / --role / --purpose 在后
       → argparse 报 "options must appear before --command: --purpose" 等
       → 修复: 调整顺序, --command 放最末
  ❌ vibe evidence . <spec> verify passed --command "..." --purpose reproduction
       → 同样 R36 反模式; --purpose 必须放 --command 前面
  ❌ vibe evidence . <spec> verify passed --command "pytest -v" --append
       → --append 被 REMAINDER 吞进 command, 不生效且反复报“请显式选择 --append/--force-overwrite”
  ✅ vibe evidence . <spec> verify passed --append --command "pytest -v"
  ❌ --command 写了两次 (两个独立命令)
       → bash 把第二个 --command 当成前一个命令的参数吞掉
       → 修复: 用 `bash -c 'cmd1 && cmd2'` 合并到单 --command
  ✅ vibe evidence . <spec> verify passed \
        --actor lance --role builder --purpose reproduction --configured \
        --command "pytest tests/ -v"
"""

import refresh_context
import rule_status
import set_status
import self_analyze
import propose_skill_upgrade
import security_scan
import spec_amend
import retrospective
import update_agents


_ADVANCE_EPILOG = """\
Review-separation escape hatch (single-actor projects):

  When workflow.json.review_separation.required_for contains the spec's
  risk level (defaults to ["high"]; add "medium" to opt in) and the
  project genuinely has no second human identity available, advance to
  released/done can declare the override inline:

      vibe advance <spec> released \\
        --actor <identity> \\
        --role override_approver \\
        --reason "<why>"

  All three conditions are enforced by the advance gate:
    (a) role must be exactly "override_approver";
    (b) --reason must be non-empty (audit trail);
    (c) --actor must equal workflow.json roles.override_approver,
        so a forged override is rejected by the identity check.

  This is narrower than --force, which skips every gate. Other review
  checks (review file exists, approved, has basis, has evidence,
  context/snapshot digest, reviewer identity, decision validity,
  clean worktree) still run under the override.

  Helper Skills 'vibe-coding-reviewer' / 'vibe-coding-debugger' in a
  fresh session are preferred whenever a second identity is reachable.
  Reserve the override for solo work where no second session is
  feasible; reserve --force for emergencies and log --reason.

Argument order (2026-11-17, S8):

  Prefer positional arguments BEFORE options:

      vibe advance <project_root> <spec_name> <status> [options]

  argparse accepts either order, but several Pi gate versions parse the
  command TEXT and mis-resolve the spec when options come first, e.g.

      vibe advance --actor lance feat-x review

  is read by those gates as spec="lance" (file missing -> silently pass)
  or as no match at all (the whole feature gate is skipped). gate-kit is
  fixing its parsers; until every consumer is upgraded, keep positionals
  first so no gate silently no-ops.
"""

def _signal_ack(project_root: str, candidate_key: str) -> None:
    """Append a candidate key to .acknowledged-candidates.txt."""
    import re as _re
    normalized = _re.sub(r"[^a-z0-9\\u4e00-\\u9fff]+", "-", candidate_key.lower()).strip("-")
    path = os.path.join(project_root, ".agents", ".acknowledged-candidates.txt")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    existing: set = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fp:
            for line in fp:
                line = line.strip()
                if line and not line.startswith("#"):
                    existing.add(_re.sub(r"[^a-z0-9\\u4e00-\\u9fff]+", "-", line.lower()).strip("-"))
    if normalized in existing:
        print(f"ℹ️  {normalized} 已在已确认列表中")
        return
    existing.add(normalized)
    with open(path, "w", encoding="utf-8") as fp:
        fp.write("# Acknowledged aggregator candidates (P1+ 2026-07-11)\n")
        fp.write("# Agent has decided to dismiss these; they will not surface again.\n")
        for k in sorted(existing):
            fp.write(k + "\n")
    print(f"✅ 已确认候选: {normalized}")
    print(f"   下次 `vibe next` / `vibe retrospective` 不会再刷这条")


def _signal_unack(project_root: str, candidate_key: str) -> None:
    """Remove a candidate key from .acknowledged-candidates.txt."""
    import re as _re
    normalized = _re.sub(r"[^a-z0-9\\u4e00-\\u9fff]+", "-", candidate_key.lower()).strip("-")
    path = os.path.join(project_root, ".agents", ".acknowledged-candidates.txt")
    if not os.path.exists(path):
        print(f"ℹ️  无 .acknowledged-candidates.txt 文件")
        return
    remaining: list = []
    found = False
    with open(path, encoding="utf-8") as fp:
        for line in fp:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                key_norm = _re.sub(r"[^a-z0-9\\u4e00-\\u9fff]+", "-", stripped.lower()).strip("-")
                if key_norm == normalized:
                    found = True
                    continue
            remaining.append(line)
    if not found:
        print(f"ℹ️  {normalized} 不在已确认列表中")
        return
    with open(path, "w", encoding="utf-8") as fp:
        fp.writelines(remaining)
    print(f"✅ 已恢复候选: {normalized} (下次 `vibe next` 会重新刷出)")


def _signal_list(project_root: str) -> None:
    """Print all acknowledged candidates."""
    path = os.path.join(project_root, ".agents", ".acknowledged-candidates.txt")
    if not os.path.exists(path):
        print("ℹ️  无 .acknowledged-candidates.txt 文件 (没有已确认的候选)")
        return
    print("📋 已确认候选 (不会再刷出):")
    with open(path, encoding="utf-8") as fp:
        for line in fp:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                print(f"   - {stripped}")



def _print_rules_summary() -> None:
    """Print a concise summary of the most important Skill rules."""
    print("Vibe Coding Key Rules (full rules in SKILL.md):")
    print()
    rules = [
        ("Rule 53", "Every commit needs two-step review: vibe commit -> vibe commit --reviewed"),
        ("Rule 53b", "--quick / --no-verify are for docs-only, not runtime code"),
        ("Rule 53d", "Bypass writes pending marker, vibe next/status reminds to review"),
        ("Rule 53e", "Commit auto-triggers context advisories based on staged file paths"),
        ("Rule 28b", "Network behavior fixes need at least 1 non-mock test"),
        ("Rule 25.1", "Retro failure-mode section must not be empty"),
        ("Rule 54", "Retro is mandatory after done, vibe next blocks skip"),
        ("Rule 12", "Multi-component specs must verify composed paths end-to-end"),
        ("Rule 18", "Skill core has no project knowledge, upgrades need cross-project evidence"),
        ("Rule 64", "asyncio.create_task + shared AsyncSession triggers advisory"),
    ]
    for i, (rule, desc) in enumerate(rules, 1):
        print(f"  {i}. {rule}: {desc}")
    print()
    print("Run `vibe doctor <project>` for project health status.")
    print("<!-- vibe:rules_summary: shown -->")


def _maybe_print_first_contact_hint(project_root: str) -> None:
    """Print a one-time hint about vibe rules-summary on first contact."""
    marker = os.path.join(project_root, ".agents", ".first-contact-shown")
    if os.path.exists(marker):
        return
    print("First time with Vibe Coding? Run `vibe rules-summary` for key rules.")
    print("<!-- vibe:first_contact_hint: shown -->")
    os.makedirs(os.path.dirname(marker), exist_ok=True)
    with open(marker, "w") as f:
        f.write("shown")
    # Ensure .gitignore covers the marker
    gitignore = os.path.join(project_root, ".gitignore")
    relpath = ".agents/.first-contact-shown"
    existing = ""
    if os.path.exists(gitignore):
        with open(gitignore, "r") as gi:
            existing = gi.read()
    if relpath not in existing.splitlines():
        with open(gitignore, "a") as gi:
            if existing and not existing.endswith("\n"):
                gi.write("\n")
            gi.write(relpath + "\n")

def main() -> None:
    parser = argparse.ArgumentParser(description="Unified Vibe Coding workflow dispatcher")
    sub = parser.add_subparsers(dest="operation", required=True)

    # init — must be before the generic commands so it's discoverable
    init_cmd = sub.add_parser("init", help="初始化项目 Vibe Coding 结构")
    init_cmd.add_argument("project_root", nargs="?", default=".", help="项目路径 (默认: 当前目录)")
    init_cmd.add_argument("--type", choices=["generic", "web", "api", "cli"], default="generic")
    init_cmd.add_argument("--force", action="store_true", help="覆盖现有 AGENTS.md")

    for name in ("status", "next", "migrate", "doctor", "context-refresh"):
        command = sub.add_parser(name)
        command.add_argument("project_root")
        if name == "migrate":
            command.add_argument("--apply", action="store_true")
        if name == "doctor":
            command.add_argument("--smoke", action="store_true")
            # 2026-12-03: output is capped at 5 warnings by default (measured:
            # 1,845 lines / 276 KB on a mature project, re-printed on every
            # next/status). --all restores the full list.
            command.add_argument("--all", action="store_true",
                                 help="打印全部 warning（默认只显示前 5 条 + 计数）")
        # P1+ (2026-07-11): escape hatch for self_analyze auto-fire
        # in `vibe next` — when test environments or batch jobs need to
        # bypass the analyzer (eg, freeze retros to compare scan output,
        # or sandbox without .agents/retros/ written yet).
        command.add_argument("--skip-self-analyze", action="store_true")
        # P1+ architecture (2026-07-11): escape hatch for upgrade_signals
        # auto-fire — when batch jobs want only retros-based signals and
        # don't want proposal-file scans polluting the aggregator output.
        command.add_argument("--skip-upgrade-signals", action="store_true")
        # A1 (proposal-governance-gate-audit): compressed per-turn output.
        # Default render unchanged; --brief folds done specs to counts and
        # collapses the hint tail to a top-5 warning digest.
        if name in ("status", "next"):
            command.add_argument("--brief", action="store_true",
                                 help="压缩输出：done 折叠计数、提示折叠为 top-5 告警 + 总数")
        if name == "status":
            command.add_argument("--full", action="store_true",
                                 help="强制完整输出（spec >100 个时默认自动折叠）")


    # resume — registered independently so it does NOT inherit the
    # next-only escape hatches (--skip-self-analyze / --skip-upgrade-signals).
    # resume is strictly read-only and must not expose those flags.
    resume_cmd = sub.add_parser("resume", help="恢复上下文：只读输出当前断点与下一步")
    resume_cmd.add_argument("project_root")
    resume_cmd.add_argument("--spec", default=None, help="显式指定 active spec（不支持 archive 恢复）")
    resume_cmd.add_argument("--json", action="store_true", help="输出机器可读报告")
    resume_cmd.add_argument("--recent-commits", type=int, choices=range(0, 21), default=5, metavar="0-20")

    install_aux = sub.add_parser("install-auxiliary")
    install_aux.add_argument("name", nargs="?", default="")
    install_aux.add_argument("--all", action="store_true")
    install_aux.add_argument("--suite-root", default="<inferred>")
    install_aux.add_argument("--codex-home", default=os.path.expanduser("~/.codex"))
    install_aux.add_argument("--force", action="store_true")
    install_aux.add_argument("--list", action="store_true")

    install_wrap = sub.add_parser(
        "install-wrapper",
        help="安装官方全局 vibe CLI wrapper（转发全部子命令，覆盖前备份）",
    )
    install_wrap.add_argument("--target", default=None,
                              help="安装目录或完整路径（默认 ~/.local/bin/vibe）")
    install_wrap.add_argument("--force", action="store_true",
                              help="目标已存在且内容不同时，先备份再覆盖")
    install_wrap.add_argument("--uninstall", action="store_true", help="卸载 wrapper")
    install_wrap.add_argument("--print-only", action="store_true",
                              help="只打印将写入的 wrapper 内容，不落盘")

    sync_copies_p = sub.add_parser(
        "sync-copies",
        help="同步 skill 源仓库到三个部署副本；--check 作门禁（漂移退 1）",
    )
    sync_copies_p.add_argument("--check", action="store_true",
                               help="只校验不写入；有漂移时退出码 1")
    sync_copies_p.add_argument("--quiet", action="store_true",
                               help="干净时不输出（门禁用）")

    specs = sub.add_parser("specs")
    specs.add_argument("project_root")
    specs.add_argument("--conflicts", action="store_true")
    specs.add_argument("--priority", action="store_true")
    # 2026-12-03: default folds terminal specs to a count. Measured 1,590 specs
    # -> 9,543 lines / 473 KB (≈120K tokens) per call.
    specs.add_argument("--all", action="store_true",
                       help="列出全部 spec（默认只列非终态，历史折叠为计数）")

    boundary = sub.add_parser("boundary")
    boundary.add_argument("project_root")
    boundary.add_argument("--skill-root", default=os.path.dirname(os.path.dirname(__file__)))

    intent = sub.add_parser("intent")
    intent.add_argument("project_root")
    intent.add_argument("name")

    spec = sub.add_parser("spec")
    spec.add_argument("project_root")
    spec.add_argument("name")
    spec.add_argument("--type", choices=["feature", "bug", "refactor"], default="feature")
    spec.add_argument("--risk", choices=["low", "medium", "high"], default="medium")
    spec.add_argument("--owner", default="")
    spec.add_argument("--depends-on", default="无")
    spec.add_argument("--release-group", default="")
    spec.add_argument("--regression-from", default="")

    for name in ("plan", "prompt", "review"):
        command = sub.add_parser(name)
        command.add_argument("project_root")
        command.add_argument("spec_name")
        if name == "review":
            command.add_argument("--reviewer", default="")
            # B4 provenance (audit G1-3): stamp machine facts into the
            # review context header.
            command.add_argument("--session-file", default="",
                                 help="Reviewer session transcript path (B4)")
            command.add_argument("--token-summary", default="",
                                 help="Token usage summary (B4, self-reported)")
            # 2026-12-04: this flag existed in generate_review.main() only, so
            # `vibe review --since-last` died with "unrecognized arguments" and
            # the whole incremental-review path was unreachable from the CLI.
            # Every test called the function directly, which is exactly the
            # "verified the function, not the entry point" mistake.
            command.add_argument(
                "--since-last",
                action="store_true",
                help="增量复审：带上上一轮 blocking + 作者声明映射，只审本轮 diff"
                     "（默认在存在上一轮 decided 材料时自动启用，无需显式传）",
            )
            command.add_argument(
                "--full",
                action="store_true",
                help="强制全量评审：当改动已超出「局部修补」（重写实现 / 范围变了）时用",
            )
        if name == "plan":
            command.add_argument(
                "--force",
                action="store_true",
                help="Overwrite an existing plan",
            )
            command.add_argument(
                "--refresh-context",
                action="store_true",
                help=(
                    "Refresh an existing plan's spec and project-context "
                    "digests after adopted rules, AGENTS.md, or other "
                    "project guidance change; archives the previous plan."
                ),
            )
            command.add_argument(
                "--refresh-digest-only",
                action="store_true",
                help=(
                    "Patch only the spec + context digest header lines on "
                    "an existing plan, leaving the plan body untouched. "
                    "Use this when a small spec edit only changed the "
                    "digest (eg added/removed a Risk 确认), not the scope. "
                    "Unlike --refresh-context, this works regardless of "
                    "spec status (done/released are valid) because it does "
                    "not re-render the plan from template."
                ),
            )

    for name in ("ui-contract", "ui-redesign-contract"):
        command = sub.add_parser(name)
        command.add_argument("project_root")
        command.add_argument("spec_name")
        command.add_argument(
            "--source-type",
            default="manual",
            choices=sorted(create_ui_contract.SOURCE_TYPES),
        )
        command.add_argument("--source-artifacts", default="")
        command.add_argument("--generated-by", default="")
        command.add_argument(
            "--model-capability",
            default="unknown",
            choices=sorted(create_ui_contract.MODEL_CAPABILITIES),
        )

    changelog_cmd = sub.add_parser("changelog")
    changelog_cmd.add_argument("project_root")
    changelog_cmd.add_argument("--version", default="")
    changelog_cmd.add_argument("--force", action="store_true")
    changelog_cmd.add_argument("--release-group", default="")

    retro = sub.add_parser("retro")
    retro.add_argument("project_root")
    retro.add_argument("spec_name")

    retrospective_cmd = sub.add_parser("retrospective")
    retrospective_cmd.add_argument("project_root")
    retrospective_cmd.add_argument("spec_name", nargs="?", default="")
    retrospective_cmd.add_argument(
        "--strict", action="store_true",
        help="严格模式: 结论证据缺失时 fail-fast (默认仅 warning, 候选 2 retro 落地)",
    )

    self_analyze_cmd = sub.add_parser("self-analyze")
    self_analyze_cmd.add_argument("project_root")
    self_analyze_cmd.add_argument("--output", default="")

    signal_cmd = sub.add_parser(
        "signal",
        help="Manage aggregator signal acknowledgment (P1+ 2026-07-11).",
    )
    signal_sub = signal_cmd.add_subparsers(dest="signal_op")
    signal_ack = signal_sub.add_parser(
        "ack",
        help="Acknowledge a candidate so it stops surfacing.",
    )
    signal_ack.add_argument("project_root")
    signal_ack.add_argument("candidate_key", help="Normalized candidate key (kebab-case)")
    signal_unack = signal_sub.add_parser(
        "unack",
        help="Remove acknowledgment (candidate will surface again).",
    )
    signal_unack.add_argument("project_root")
    signal_unack.add_argument("candidate_key")
    signal_list = signal_sub.add_parser(
        "list",
        help="Show acknowledged candidates (audit trail).",
    )
    signal_list.add_argument("project_root")

    advance = sub.add_parser(
        "advance",
        # 2026-11-17 (S8): show positionals first. The default argparse
        # usage renders "[options] project_root spec_name" which reads as
        # "options come first" — that order makes older Pi gates silently
        # mis-parse the spec. See _ADVANCE_EPILOG "Argument order".
        usage="%(prog)s [-h] <project_root> <spec_name> <status> [options]",
        epilog=_ADVANCE_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    advance.add_argument("project_root")
    advance.add_argument("spec_name")
    advance.add_argument("status", choices=set_status.VALID_STATUSES)
    advance.add_argument("--actor", default="")
    advance.add_argument("--role", default="")
    advance.add_argument("--force", action="store_true")
    advance.add_argument("--reason", default="")
    advance.add_argument("--reason-kind", dest="reason_kind", default="",
                         choices=sorted(set_status.BLOCKED_REASON_KINDS),
                         help="blocked 分类（acceptance-env/external-dep/product-decision/tech-blocked）")
    advance.add_argument("--skip-changelog", action="store_true",
                        help="released 推进时不自动生成 changelog")
    advance.add_argument("--changelog-version", default="",
                        help="released 推进时使用的 changelog 版本号（默认按时间戳）")
    advance.add_argument("--no-checklist", action="store_true",
                        help="跳过 advance 前的 advisory action checklist")

    preflight = sub.add_parser(
        "preflight",
        help="只读预检：一次列出目标流转的全部 gate 阻塞项 (2026-11-14)",
        description=(
            "推进前预检。与 advance 共用同一判据 collector（不会分歧），"
            "一次报出全部阻塞项，不执行任何 verify 命令（引用 evidence 已捕获结果）。"
            "rc: 0=可推进 1=有阻塞 2=用法错误。"
        ),
    )
    preflight.add_argument("project_root")
    preflight.add_argument("spec_name")
    preflight.add_argument("target", nargs="?", default=None,
                           help="目标状态 (默认: 生命周期内下一个合法状态)")
    preflight.add_argument("--actor", default="")
    preflight.add_argument("--role", default="")

    archive_stale = sub.add_parser("archive-stale")
    archive_stale.add_argument("project_root")
    archive_stale.add_argument("--apply", action="store_true",
                               help="实际移动文件到 .agents/archive/<时间戳>/，默认 dry-run")
    archive_stale.add_argument("--json", action="store_true",
                               help="输出机器可读 JSON")
    archive_stale.add_argument("--all", action="store_true",
                               help="列出全部陈旧文件（默认只列最早 10 个 + 计数）")

    gc_cmd = sub.add_parser(
        "gc-archive", help="把 .agents/archive 冷目录打包成单个 tarball (A3)")
    gc_cmd.add_argument("project_root")
    gc_cmd.add_argument("--apply", action="store_true",
                        help="实际执行打包；默认 dry-run")
    gc_cmd.add_argument("--keep", type=int, default=50,
                        help="保留最近 N 个 spec 归档目录 (默认 50)")
    gc_cmd.add_argument("--restore", metavar="SPEC",
                        help="从 gc tarball 恢复指定 spec 的归档目录")
    gc_cmd.add_argument("--json", action="store_true", help="输出机器可读 JSON")

    cascade_cmd = sub.add_parser(
        "digest-cascade",
        help="刷新下游 plan/evidence/review 的规格摘要 (C3, H3)")
    cascade_cmd.add_argument("project_root")
    cascade_cmd.add_argument("spec_name")
    cascade_cmd.add_argument("--apply", action="store_true",
                             help="实际刷新；默认 dry-run")
    cascade_cmd.add_argument("--json", action="store_true", help="输出机器可读 JSON")

    triage_cmd = sub.add_parser(
        "rules-triage",
        help="规则分诊：可绑门禁 vs 经验提示 (C4, H4)")
    triage_cmd.add_argument("project_root")
    triage_cmd.add_argument("--apply", action="store_true",
                            help="实际迁移经验提示文件到 rules/references/")
    triage_cmd.add_argument("--json", action="store_true", help="输出机器可读 JSON")

    honesty_cmd = sub.add_parser(
        "check-gate-honesty",
        help="门禁诚实性探针：构造违规 → 断言变红 (D1)")
    honesty_cmd.add_argument("--all", action="store_true", help="运行全部注册探针")
    honesty_cmd.add_argument("--list", action="store_true", help="列出注册探针")
    honesty_cmd.add_argument("--json", action="store_true", help="输出机器可读 JSON")

    triage_gates = sub.add_parser(
        "gate-triage",
        help="常态红门禁探测：hooks 里永不拦的 advisory 检查 (S1)")
    triage_gates.add_argument("project_root")
    triage_gates.add_argument("--no-run", action="store_true",
                              help="只解析 hook，不执行探测脚本")
    triage_gates.add_argument("--print-patch", action="store_true",
                              help="为常态红候选输出可套用 unified diff")
    triage_gates.add_argument("--json", action="store_true", help="输出机器可读 JSON")

    latency_audit = sub.add_parser(
        "latency-audit",
        help="治理性能审计基线：一条命令产出 §1.2 全套指标 (S2)")
    latency_audit.add_argument("project_root")
    latency_audit.add_argument("--runs", type=int, default=3,
                               help="每条命令测量次数 (默认 3)")
    latency_audit.add_argument("--save", action="store_true",
                               help="存为基线 (.agents/.cache/latency-baseline.json)")
    latency_audit.add_argument("--compare", nargs="?", const="__default__",
                               default=None, metavar="BASELINE",
                               help="与基线对比（缺省用 --save 存的路径）")
    latency_audit.add_argument("--json", action="store_true", help="输出机器可读 JSON")

    long_run = sub.add_parser(
        "long-run",
        help="长跑批处理：bounded batch + 三件套 + 假绿门禁 (S4)")
    long_run.add_argument("subargs", nargs=argparse.REMAINDER,
                          metavar="SUBCOMMAND",
                          help="split|run|validate|aggregate 及其参数"
                               "（--help 看 long_run_batch.py）")

    tidy_cmd = sub.add_parser("tidy", help="清理 .agents/ 目录结构 (Directory Contract)")
    tidy_cmd.add_argument("project_root")
    tidy_cmd.add_argument("--dry-run", action="store_true", default=True,
                          help="预览清理操作，不实际执行 (默认: dry-run)")
    tidy_cmd.add_argument("--apply", action="store_true",
                          help="执行清理操作")

    docs_init_cmd = sub.add_parser("docs-init", help="初始化 docs/ 目录骨架 (Skill-R-D-87)")
    docs_init_cmd.add_argument("project_root")
    docs_init_cmd.add_argument("--dry-run", action="store_true", default=True,
                               help="预览，不实际创建 (默认)")
    docs_init_cmd.add_argument("--apply", action="store_true", help="实际创建文件")

    cheatsheet_cmd = sub.add_parser(
        "cheatsheet",
        help="打印命令速查表 (按工作流阶段分组)",
    )
    cheatsheet_cmd.add_argument("project_root", nargs="?", default=".", help="项目路径 (默认: 当前目录, 但 cheatsheet 不需要)")
    cheatsheet_cmd.add_argument("--filter", help="只显示包含关键字的命令, 例 'docs' 或 'commit'")

    # propose-skill-upgrade — create a skill upgrade candidate proposal
    propose_skill = sub.add_parser(
        "propose-skill-upgrade",
        help="创建 Skill 升级候选提案 (存入 .agents/skill-upgrade-candidates/)",
    )
    propose_skill.add_argument("project_root")
    propose_skill.add_argument("title", help="提案短标题")

    # security-scan — detect OAuth credential leakage and other security issues
    _security_scan_parser = sub.add_parser(
        "security-scan",
        help="安全扫描: 检测 OAuth credential 泄露等安全问题",
    )
    _security_scan_parser.add_argument("project_root")
    _security_scan_parser.add_argument("--fix", action="store_true",
                                   help="自动修复（如可用）")

    evidence = sub.add_parser("evidence")
    evidence.add_argument("project_root")
    evidence.add_argument("spec_name")
    evidence.add_argument("phase", choices=sorted(record_evidence.PHASES))
    evidence.add_argument("result", choices=sorted(record_evidence.RESULTS))
    evidence.add_argument("description", nargs="*", default=[])  # 0+ tokens; shlex.join when dispatching
    evidence.add_argument("--actor", default="")
    evidence.add_argument("--role", default="")
    evidence.add_argument(
        "--command", dest="exec_command", nargs=argparse.REMAINDER, metavar="CMD",
        help="Capture argv + digest for the command (REMAINDER: must come LAST).",
    )
    evidence.add_argument("--configured", action="store_true",
                          help="Auto-capture digests from workflow.json [commands.<phase>]")
    evidence.add_argument("--no-configured", action="store_true",
                          help="Disable auto-inferred --configured (2026-08-05)")
    evidence.add_argument("--purpose", choices=sorted(record_evidence.PURPOSES), default="standard")
    evidence.add_argument("--append", dest="append_mode", action="store_true",
                          help="Append new evidence to existing file")
    evidence.add_argument("--force-overwrite", dest="force_overwrite", action="store_true",
                          help="Force overwrite existing evidence file")
    evidence.add_argument("--check", dest="check_only", action="store_true",
                          help="只校验现有 evidence 的规格摘要是否匹配当前 spec（不写文件）")
    evidence.epilog = EVIDENCE_EPILOG
    evidence.formatter_class = argparse.RawDescriptionHelpFormatter

    replay = sub.add_parser(
        "evidence-replay",
        help="重放 evidence 记录的命令，检测漂移 (B3; REPLAY_OK/REPLAY_DRIFT)")
    replay.add_argument("project_root")
    replay.add_argument("spec_name")
    replay.add_argument("evidence_name", nargs="?", default=None,
                        help="不填则重放该 spec 全部 evidence 文件")
    replay.add_argument("--timeout", type=int, default=600,
                        help="单条命令超时秒数 (默认 600)")
    replay.add_argument("--json", action="store_true", help="输出机器可读 JSON")

    churn = sub.add_parser(
        "churn",
        help="返工扫描：本 spec 有多少行是「写完又删掉」的 (D 类「做法本身错」的信号)")
    churn.add_argument("project_root")
    churn.add_argument("spec_name")
    churn.add_argument("--base", default="", help="改动起点（默认取 evidence 的 Commit）")
    churn.add_argument("--json", action="store_true")

    probe = sub.add_parser(
        "probe",
        help="变异探针：回滚改动，验证判据会不会变红 (B 类「判据无牙」)")
    probe.add_argument("project_root")
    probe.add_argument("spec_name")
    probe.add_argument("--base", default="",
                       help="改动开始前的提交（默认取 evidence 里的 Commit）")
    probe.add_argument("--run", default="", help="覆盖 verify 命令（单个命令行字符串）")
    probe.add_argument("--mode", choices=("files", "all"), default="files",
                       help="files: 逐文件回滚（默认）；all: 一次全回滚")
    probe.add_argument("--max-files", type=int, default=8)
    probe.add_argument("--timeout", type=int, default=600, help="单次 verify 超时秒数")
    probe.add_argument("--record", action="store_true",
                       help="把结论写进该 spec 待决的评审材料")
    probe.add_argument("--json", action="store_true")

    decision = sub.add_parser("review-decision")
    decision.add_argument("project_root")
    decision.add_argument("spec_name")
    decision.add_argument("conclusion", choices=sorted(record_review.CONCLUSIONS))
    decision.add_argument("basis")
    decision.add_argument("evidence")
    decision.add_argument("--reviewer", required=True)
    decision.add_argument("--role", default="")
    decision.add_argument("--reason", default="")
    # B4 provenance (audit G1-3): session file is machine-verified
    # (must exist AND reference the review context file).
    decision.add_argument("--session-file", default="",
                          help="Reviewer session transcript (B4; verified)")
    decision.add_argument("--token-summary", default="",
                          help="Token usage summary (B4, self-reported)")

    session = sub.add_parser(
        "session-record",
        help="落盘独立评审原始输出为 session 产物 (Skill-R-D-76; 只记录不发起)")
    session.add_argument("project_root")
    session.add_argument("spec")
    session.add_argument("output_file", help="独立评审命令的原始输出文件")
    session.add_argument("--command", default="", help="发起会话的命令（自报）")
    session.add_argument("--model", default="", help="模型标识（自报）")

    amend = sub.add_parser("amend")
    amend.add_argument("project_root")
    amend.add_argument("spec_name")
    amend.add_argument("description")
    amend.add_argument("--apply", action="store_true", help="Execute the amend; default is dry-run preview")

    risk = sub.add_parser("risk")
    risk.add_argument("project_root")
    risk.add_argument("spec_name")
    risk.add_argument("risk", choices=sorted(confirm_risk.RISKS))
    risk.add_argument("--reason", required=True)

    rule = sub.add_parser("rule-status")
    rule.add_argument("project_root")
    rule.add_argument("rule_name")
    rule.add_argument("status", nargs="?", choices=sorted(rule_status.RULE_STATUSES))
    rule.add_argument("--reason", default="")

    upgrade_cmd = sub.add_parser("upgrade")
    upgrade_cmd.add_argument("project_root", help="Project root to upgrade")

    upgrade_agents_cmd = sub.add_parser("upgrade-agents")
    upgrade_agents_cmd.add_argument("project_root", help="Project root to upgrade AGENTS.md for")
    upgrade_agents_cmd.add_argument("--dry-run", action="store_true", help="Preview changes without writing")

    doctor_retrofit_cmd = sub.add_parser("doctor-retrofit")
    doctor_retrofit_cmd.add_argument("project_root", help="Project root to retrofit")
    doctor_retrofit_cmd.add_argument("--spec", help="Retrofit only this spec (default: all done specs)")
    doctor_retrofit_cmd.add_argument("--apply", action="store_true", help="Actually modify files (default: dry-run)")
    doctor_retrofit_cmd.add_argument("--no-plan-refresh", action="store_true", help="Skip plan digest refresh")

    install_hook_cmd = sub.add_parser("install-precommit-hook")
    install_hook_cmd.add_argument("project_root", help="Project root to install pre-commit hook for")

    rules_summary = sub.add_parser(
        "rules-summary",
        help="Print key rules summary (recommended on first contact)",
    )
    rules_summary.add_argument("project_root", nargs="?", default=".", help="Project root")

    agents_diet_cmd = sub.add_parser(
        "agents-diet",
        help="List AGENTS.md sections that are verbatim template boilerplate (now in `vibe governance`)",
    )
    agents_diet_cmd.add_argument("project_root", nargs="?", default=".", help="Project root")
    agents_diet_cmd.add_argument("--apply", action="store_true", help="Back up, then remove the removable sections")
    agents_diet_cmd.add_argument("--json", action="store_true", help="Machine-readable output")

    governance_cmd = sub.add_parser(
        "governance",
        help="Print the governance text AGENTS.md no longer inlines (stage constraints, test validity, …)",
    )
    governance_cmd.add_argument("keyword", nargs="?", default="", help="Only print sections matching this keyword")

    version_bump_cmd = sub.add_parser(
        "version-bump",
        help="Skill self-maintenance: write VERSION = <HEAD>-<feat-slug> and land a chore commit. "
             "Run from inside the Skill repo. Idempotent: no-op if HEAD is already a bump commit "
             "and the tree is clean, or if VERSION content already matches what would be written.",
    )

    verify_cmd = sub.add_parser("verify")
    verify_cmd.add_argument("project_root")
    verify_cmd.add_argument(
        "--scope", action="store_true",
        help="Run verify_scope (fast, scoped to changed files) instead of full suite",
    )
    verify_cmd.add_argument(
        "--full", action="store_true",
        help="Run verify_full (includes integration/e2e) instead of default verify",
    )

    commit_cmd = sub.add_parser(
        "commit",
        epilog=_COMMIT_MANUAL_FLAGS + "\n\n" + getattr(commit, "REVIEW_SUMMARY_TEMPLATE", ""),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commit_cmd.add_argument("project_root")
    # R6.12 fix: --paths, --staged, and vibe-specific flags must come
    # BEFORE git_args (nargs=REMAINDER), otherwise argparse swallows them.
    commit_cmd.add_argument(
        "--no-verify", action="store_true",
        help="Skip Rule 53 verify gate (escape hatch)",
    )
    commit_cmd.add_argument(
        "--no-async-gate", action="store_true",
        help="Skip Rule 64 advisory scan (asyncio.create_task + shared "
             "AsyncSession commit pattern). The scan is advisory only; "
             "this escape hatch is for actor-model projects with independent "
             "session factories or one-shot background writes that have "
             "already been audited.",
    )
    commit_cmd.add_argument(
        "--staged", action="store_true",
        help="Commit only what is already staged (no auto `git add -A`). "
        "Use with `git add <paths>` to split a dirty tree into multiple "
        "focused commits, one per logical unit.",
    )
    commit_cmd.add_argument(
        "--paths", nargs="+", metavar="PATHS",
        help="Stage only the given paths (comma-separated or repeated), "
        "then commit. Most explicit way to scope a commit to a specific "
        "logical unit when the worktree has many pending changes.",
    )
    commit_cmd.add_argument(
        "--full-verify", action="store_true",
        help="Run verify_full (full test suite) instead of verify_scope. "
        "Use for the final commit in a batch to confirm complete integration.",
    )
    commit_cmd.add_argument(
        "--reviewed", action="store_true",
        help="Declare that you have inspected the diff content (Rule 53 review gate). "
        "Without this flag, vibe commit blocks at the review step.",
    )
    commit_cmd.add_argument(
        "--quick", action="store_true",
        help="Skip review gate for docs-only or low-risk commits. "
        "Still runs verify. Trailer becomes Vibe-Commit: quick.",
    )
    commit_cmd.add_argument(
        "--review-summary",
        help="Mandatory with --reviewed: a short description of what you actually "
        "found while reading the diff. Empty string is rejected (exit 7). "
        "Non-empty value is written to the commit as Review-Summary: <text> trailer.",
    )
    commit_cmd.add_argument(
        "git_args", nargs=argparse.REMAINDER,
        help="Arguments forwarded to `git commit`",
    )

    policy_scan = sub.add_parser("policy-scan")
    policy_scan.add_argument("project_root")
    policy_scan.add_argument("--apply", action="store_true")

    policy_add = sub.add_parser("policy-conflict-add")
    policy_add.add_argument("project_root")
    policy_add.add_argument("conflict_id")
    policy_add.add_argument("--topic", required=True)
    policy_add.add_argument("--sources", required=True)
    policy_add.add_argument("--severity", choices=sorted(policy_sources.SEVERITIES), required=True)
    policy_add.add_argument("--description", required=True)
    policy_add.add_argument("--scope", default="*")

    policy_resolve = sub.add_parser("policy-conflict-resolve")
    policy_resolve.add_argument("project_root")
    policy_resolve.add_argument("conflict_id")
    policy_resolve.add_argument("--resolution", required=True)
    policy_resolve.add_argument("--accept", action="store_true")

    policy_override = sub.add_parser("policy-override-add")
    policy_override.add_argument("project_root")
    policy_override.add_argument("source_id")
    policy_override.add_argument("--reason", required=True)
    policy_override.add_argument("--actor", default="")

    update_agents_cmd = sub.add_parser("update-agents")
    update_agents_cmd.add_argument("project_root")
    update_agents_cmd.add_argument("--force", action="store_true")

    args = parser.parse_args()

    # install-auxiliary: project_root 不需要；直接转发到 install_auxiliary.main()
    if args.operation == "install-auxiliary":
        saved_argv = sys.argv
        try:
            argv = [saved_argv[0]]
            if args.list:
                argv.append("--list")
            if args.all:
                argv.append("--all")
            if args.name:
                argv.append(args.name)
            if args.suite_root != "<inferred>":
                argv += ["--suite-root", args.suite_root]
            if args.codex_home != os.path.expanduser("~/.codex"):
                argv += ["--codex-home", args.codex_home]
            if args.force:
                argv.append("--force")
            sys.argv = argv
            install_auxiliary.main()
        finally:
            sys.argv = saved_argv
        return

    # install-wrapper: project_root 不需要；直接转发到 install_wrapper.main()
    if args.operation == "install-wrapper":
        saved_argv = sys.argv
        try:
            argv = [saved_argv[0]]
            if args.target:
                argv += ["--target", args.target]
            if args.force:
                argv.append("--force")
            if args.uninstall:
                argv.append("--uninstall")
            if args.print_only:
                argv.append("--print-only")
            sys.argv = argv
            install_wrapper.main()
        finally:
            sys.argv = saved_argv
        return

    # sync-copies: project_root 不需要；直接转发到 sync_copies.main()
    if args.operation == "sync-copies":
        import sync_copies
        saved_argv = sys.argv
        try:
            argv = [saved_argv[0]]
            if args.check:
                argv.append("--check")
            if args.quiet:
                argv.append("--quiet")
            sys.argv = argv
            sync_copies.main()
        finally:
            sys.argv = saved_argv
        return

    # version-bump is self-maintenance; doesn't need a project_root.
    if args.operation == "rules-summary":
        _print_rules_summary()
        return

    if args.operation == "version-bump":
        raise SystemExit(version_bump.bump())

    if args.operation == "init":
        import init_project
        init_project.init_project(args.project_root, args.type, args.force)
        return

    if args.operation == "long-run":
        # root-less utility (S4): subargs carry their own paths
        import long_run_batch as _lrb
        subargs = [a for a in args.subargs if a != "--"]
        rc = _lrb.main(subargs if subargs else ["--help"])
        if rc:
            raise SystemExit(rc)
        return

    # root-less 子命令：不需要 project_root（2026-11-29 修既有 bug ——
    # `vibe check-gate-honesty` 的 parser 从未定义 project_root，而下面的
    # `root = os.path.abspath(args.project_root)` 无条件访问它 → 该子命令一直报
    # AttributeError，从来没工作过。同步把 getattr 兜底，防未来新命令再犯。）
    if args.operation == "check-gate-honesty":
        import gate_probe_ratchet as _honesty
        rc = _honesty.main([
            *(["--all"] if args.all else []),
            *(["--list"] if args.list else []),
            *(["--json"] if args.json else []),
        ])
        if rc:
            raise SystemExit(rc)
        return

    root = os.path.abspath(getattr(args, "project_root", os.getcwd()))
    if args.operation == "status":
        # 2026-12-03: a mature project carries 1,590 specs, and the full listing
        # is 118 KB / 803 lines (≈30K tokens) of names nobody reads end to end —
        # the single largest thing an agent pays for on `vibe status`. The brief
        # renderer already existed (8.5 KB, −93%); the problem was that nothing
        # told the caller to use it. Auto-fold above the threshold, say so, and
        # keep --full as the escape hatch.
        _fold, _count = project_status.should_autofold_status(root, args)
        if _fold:
            args.brief = True
            print(
                f"ℹ️  本项目有 {_count} 个 spec，已自动折叠为 brief 输出"
                f"（体积 −93%）；`vibe status --full` 看完整清单。"
            )
        project_status.project_status(root, args=args)
    elif args.operation == "next":
        project_status.project_next(root, args=args)
    elif args.operation == "resume":
        import resume_report
        if args.spec:
            specs_dir = os.path.join(root, ".agents", "specs")
            found = os.path.exists(os.path.join(specs_dir, args.spec + ".md"))
            if not found:
                sys.stderr.write(
                    f"❌ 未找到 active spec: {args.spec} (resume 不支持 archive 恢复)\n"
                )
                raise SystemExit(2)
        report = resume_report.build_resume_report(
            root, spec=args.spec, recent_commits=args.recent_commits,
        )
        if args.json:
            import json as _json
            printable = {k: v for k, v in report.items() if k != "activity"}
            print(_json.dumps(printable, ensure_ascii=False, indent=2))
        else:
            resume_report.print_resume_report(report)
    elif args.operation == "migrate":
        migrate_project.migrate_project(root, args.apply)
    elif args.operation == "specs":
        manage_specs.manage_specs(
            root, show_conflicts=args.conflicts, show_priority=args.priority,
            show_all=getattr(args, "all", False),
        )
    elif args.operation == "doctor":
        result = doctor_project.doctor(root, verbose=getattr(args, "all", False))
        if getattr(args, 'smoke', False):
            smoke_result = doctor_project._smoke_commands(root)
            result["smoke"] = smoke_result
            if smoke_result:
                for cmd_result in smoke_result:
                    if not cmd_result.get("passed"):
                        result["issues"].append(
                            f"smoke: {cmd_result['phase']} command failed: "
                            f"{cmd_result.get('error', cmd_result.get('argv'))}"
                        )
        raise SystemExit(1 if result["issues"] else 0)
    elif args.operation == "context-refresh":
        refresh_context.refresh_context(root)
    elif args.operation == "update-agents":
        result = update_agents.update_agents(root, args.force)
        print(result["message"])
        if not result["success"]:
            raise SystemExit(1)
    elif args.operation == "boundary":
        result = knowledge_gate.audit_skill(args.skill_root, root)
        knowledge_gate.print_audit(result)
        raise SystemExit(1 if result["issues"] else 0)
    elif args.operation == "intent":
        create_intent.create_intent(root, args.name)
    elif args.operation == "spec":
        create_spec.create_spec(
            root, args.name, args.type, args.risk, args.owner,
            args.depends_on, args.release_group,
            args.regression_from,
        )
    elif args.operation == "plan":
        if getattr(args, "refresh_digest_only", False):
            result = generate_plan.refresh_plan_digests_only(
                root, args.spec_name
            )
        elif getattr(args, "refresh_context", False):
            result = generate_plan.refresh_plan_context(root, args.spec_name)
        else:
            result = generate_plan.generate_plan(
                root, args.spec_name, force=getattr(args, "force", False)
            )
        if not result:
            raise SystemExit(1)
    elif args.operation == "prompt":
        generate_prompt.generate_and_save(root, args.spec_name)
    elif args.operation == "review":
        generate_review.generate_review(
            root, args.spec_name, args.reviewer,
            session_file=getattr(args, "session_file", ""),
            token_summary=getattr(args, "token_summary", ""),
            since_last=getattr(args, "since_last", False),
            full=getattr(args, "full", False),
        )
    elif args.operation in {"ui-contract", "ui-redesign-contract"}:
        result = create_ui_contract.create_ui_contract(
            root,
            args.spec_name,
            redesign=args.operation == "ui-redesign-contract",
            source_type=args.source_type,
            source_artifacts=args.source_artifacts,
            generated_by=args.generated_by,
            model_capability=args.model_capability,
        )
        if not result:
            raise SystemExit(1)
    elif args.operation == "changelog":
        generate_changelog.generate_changelog(
            root, args.version, args.force, args.release_group,
        )
    elif args.operation == "retro":
        create_retro.create_retro(root, args.spec_name)
    elif args.operation == "retrospective":
        result = retrospective.run_retrospective(root, args.spec_name)
        if result is None:
            raise SystemExit(1)
        # 候选 2 retro 落地: --strict 模式下若 retro 内容 claim_evidence_warnings 非空, fail-fast
        if getattr(args, "strict", False):
            retro_path = result.get("retro_file") if isinstance(result, dict) else None
            if retro_path and os.path.exists(retro_path):
                content = open(retro_path, encoding="utf-8").read()
                warnings = create_retro.claim_evidence_warnings(content)
                if warnings:
                    print("❌ --strict 模式下 retro 校验未通过:")
                    for warning in warnings:
                        print(f"   {warning}")
                    raise SystemExit(1)
                print("✅ --strict 模式下 retro 校验通过")
    elif args.operation == "self-analyze":
        findings = self_analyze.analyze(root)
        self_analyze.print_report(findings)
        if args.output:
            path = self_analyze.save_report(findings, args.output)
            print(f"\n📄 报告已保存: {path}")
    elif args.operation == "signal":
        if args.signal_op == "ack":
            _signal_ack(root, args.candidate_key)
        elif args.signal_op == "unack":
            _signal_unack(root, args.candidate_key)
        elif args.signal_op == "list":
            _signal_list(root)
        else:
            print("❌ 请指定 signal 子命令: ack | unack | list")
            raise SystemExit(1)
    elif args.operation == "advance":
        result = set_status.set_status(
            root, args.spec_name, args.status, args.force, args.reason,
            args.actor, args.role,
            auto_changelog=not args.skip_changelog,
            changelog_version=args.changelog_version,
            no_checklist=args.no_checklist,
            reason_kind=getattr(args, "reason_kind", ""),
        )
        if result is None:
            raise SystemExit(1)
    elif args.operation == "preflight":
        import preflight as _preflight
        raise SystemExit(_preflight.run_preflight(
            root, args.spec_name, getattr(args, "target", None),
            actor=args.actor, role=args.role,
        ))
    elif args.operation == "tidy":
        tidy.tidy(root, dry_run=not getattr(args, 'apply', False))
    elif args.operation == "docs-init":
        import docs_init as _docs_init_mod
        _docs_init_mod.docs_init(root, dry_run=not getattr(args, 'apply', True))
    elif args.operation == "cheatsheet":
        _print_cheatsheet(filter_kw=getattr(args, "filter", ""))
    elif args.operation == "archive-stale":
        import json as _json
        findings = archive_status.find_stale(args.project_root)
        if args.json:
            print(_json.dumps({"stale": findings, "applied": args.apply}, ensure_ascii=False, indent=2))
            if not args.apply or not findings:
                return
        if not findings:
            print("✅ 没有发现陈旧文件 (.agents/archive 不会被扫描)")
            return
        # 2026-12-03: measured 548 lines / 39 KB on a mature project — same
        # class as the doctor flood. The list is the answer, just not at that
        # size; show the oldest few and count the rest.
        shown = findings if getattr(args, "all", False) else findings[:10]
        print(f"📦 发现 {len(findings)} 个陈旧文件:")
        for finding in shown:
            print(f"   - [{finding['kind']}] {finding['path']}  ({finding['age_days']}d / 阈值 {finding['threshold_days']}d)")
            print(f"       {finding['reason']}")
        if len(shown) < len(findings):
            print(f"   … 还有 {len(findings) - len(shown)} 个（`--all` 查看全部）")
        if not args.apply:
            print("\nℹ️  这是 dry-run。要执行归档，运行: vibe archive-stale <project_root> --apply")
            return
        moved = archive_status.archive(args.project_root, findings)
        print(f"\n✅ 已归档 {len(moved)} 个文件。")

    elif args.operation == "gc-archive":
        import gc_agents_archive as _gc
        rc = _gc.main([
            args.project_root,
            *(["--apply"] if args.apply else []),
            "--keep", str(args.keep),
            *(["--restore", args.restore] if args.restore else []),
            *(["--json"] if args.json else []),
        ])
        if rc:
            raise SystemExit(rc)

    elif args.operation == "digest-cascade":
        import digest_cascade as _cascade
        rc = _cascade.main([
            args.project_root,
            args.spec_name,
            *(["--apply"] if args.apply else []),
            *(["--json"] if args.json else []),
        ])
        if rc:
            raise SystemExit(rc)

    elif args.operation == "rules-triage":
        import rules_triage as _triage
        rc = _triage.main([
            args.project_root,
            *(["--apply"] if args.apply else []),
            *(["--json"] if args.json else []),
        ])
        if rc:
            raise SystemExit(rc)

    elif args.operation == "gate-triage":
        import gate_triage as _gt
        rc = _gt.main([
            args.project_root,
            *(["--no-run"] if args.no_run else []),
            *(["--print-patch"] if args.print_patch else []),
            *(["--json"] if args.json else []),
        ])
        if rc:
            raise SystemExit(rc)

    elif args.operation == "latency-audit":
        import latency_budget as _lb
        rc = _lb.main([
            args.project_root,
            "--runs", str(args.runs),
            *(["--save"] if args.save else []),
            *(["--compare"] +
              ([] if args.compare == "__default__" else [args.compare])
              if args.compare else []),
            *(["--json"] if args.json else []),
        ])
        if rc:
            raise SystemExit(rc)

    elif args.operation == "propose-skill-upgrade":
        propose_skill_upgrade.propose_skill_upgrade(
            root, args.title,
        )

    elif args.operation == "security-scan":
        raise SystemExit(security_scan.main(root, fix=args.fix))

    elif args.operation == "churn":
        import churn_scan as _churn
        rc = _churn.main([
            args.project_root,
            args.spec_name,
            *(["--base", args.base] if args.base else []),
            *(["--json"] if args.json else []),
        ])
        if rc:
            raise SystemExit(rc)

    elif args.operation == "probe":
        import mutation_probe as _probe
        rc = _probe.main([
            args.project_root,
            args.spec_name,
            "--base", args.base,
            "--mode", args.mode,
            "--max-files", str(args.max_files),
            "--timeout", str(args.timeout),
            *(["--run", args.run] if args.run else []),
            *(["--record"] if args.record else []),
            *(["--json"] if args.json else []),
        ])
        if rc:
            raise SystemExit(rc)

    elif args.operation == "evidence-replay":
        import evidence_replay as _replay
        rc = _replay.main([
            args.project_root,
            args.spec_name,
            *( [args.evidence_name] if args.evidence_name else [] ),
            "--timeout", str(args.timeout),
            *( ["--json"] if args.json else [] ),
        ])
        if rc:
            raise SystemExit(rc)

    elif args.operation == "evidence":
        misplaced = record_evidence.misplaced_vibe_options(args.exec_command)
        if misplaced:
            parser.error(
                "vibe evidence options must appear before --command: "
                + ", ".join(misplaced)
                + "\n   💡 --command 用 nargs=REMAINDER, 会吞掉后续所有 token"
                + "\n   ✅ 正确顺序: --actor --role --purpose --configured --command"
            )
        # argparse.REMAINDER keeps quoted strings as one token. Resplit with
        # shlex so a quoted command such as `node /tmp/x.cjs` becomes the
        # argv list ['node', '/tmp/x.cjs']. If the user already passed an
        # unquoted argv, joining then splitting is a no-op.
        exec_command = None
        if args.exec_command:
            _raw = " ".join(args.exec_command)
            # 🔴 2026-11-25: 与 record_evidence.py 的独立 CLI 入口**同源**。
            #   该守卫原本只写在 record_evidence 的 `__main__` 里 → 走 `vibe evidence` 子命令
            #   **完全绕过**（R-D-160：机制存在 ≠ 主路径调用）。
            #   真实事故：--command "git worktree add X && cd backend && pytest" 被 shlex 拆成
            #   含裸 `&&` 的 argv → git 报用法错误（exit 129）零业务输出 → 却写成
            #   「旧代码 6 条全红」的证词（假绿）。
            #
            # 🔴🔴 2026-11-25 **修自己的 bug**（连修两次才对）：
            #   ① 第一版：对 REMAINDER token 又做 `shlex.split` → 剥掉 `bash -c "..."` 的引号
            #      → 裸 `&&` → **把官方推荐写法也拦了**。
            #   ② 第二版：虽然先查了原始 token，但后面又算了一次 `_split` 的 metachar
            #      → 同样的坑（`_split != list(tokens)` 恒为真）→ 仍然被拦。
            #   正确逻辑只有一条：**裸 metachar 只可能出现在「原始 token」里** ——
            #     `bash -c "a && b"` 的 `&&` 在第 3 个 token **内部**，不是裸 token。
            #   唯一需要 split 的情况：**单个 token 且含空格**（`--command "sh /tmp/x.sh"`，
            #     2026-11-16 契约 `test_evidence_command_accepts_quoted_string`）。
            #   检查口径：**原始 token**（REMAINDER 保留引号）→ `bash -c 'a && b'` 放行。
            #   执行口径：**多 token → 保留原结构**（`bash -c 'a && b'` 的第三个 token
            #     必须完整，否则 `bash -c` 收到的是散掉的 argv）；
            #   **单 token 含空格 → split**（2026-11-16 契约：quoted string 要变 argv）。
            #   digest 用同口径（`command_digest(argv)` 是对账键，两处必须同源）。
            _tok = list(args.exec_command)
            _exec_argv = (
                shlex.split(_tok[0])
                if len(_tok) == 1 and (" " in _tok[0] or "\t" in _tok[0])
                else _tok
            )
            _meta = record_evidence.shell_metachar_tokens(_tok)
            if not _meta:
                # 原始 token 干净但 split 后出现裸 metachar（如 `--command "a && b"`）
                # → 拦（这才是真事故形态）
                _meta = record_evidence.shell_metachar_tokens(_exec_argv)
            if _meta:
                parser.error(
                    "--command 不接受 shell 复合命令（检测到裸 token: "
                    + ", ".join(_meta)
                    + "）\n"
                    "  原因: argv 不经 shell 解释，`&&` 会被当成普通参数传给前一个可执行文件\n"
                    "        → 可能零输出但 Exit 0，形成假绿\n"
                    "  正确做法（任选其一）:\n"
                    "    --command bash -c 'cd backend && pytest -q'\n"
                    "    --command bash scripts/xxx_evidence.sh   # 多命令一律写脚本"
                )
            # 🔴 2026-11-25 **digest 口径必须不变**：`command_digest(argv)` 是
            #   advance 门禁与 evidence 的对账键（`set_status.py:1715/1875`）→
            #   argv 形态变了 → digest 变 → 「evidence 存在但 digest 不匹配」。
            #   → 单 token 含空格的形态**仍按 shlex.split 结果**（与 2026-11-16 契约一致）。
            #   → 多 token 形态**保留原结构**（`bash -c 'a && b'` 的第三个 token 必须完整）。
            exec_command = _exec_argv
        # 2026-08-05: auto-infer --configured when the project has commands.
        if not args.configured and not getattr(args, "no_configured", False):
            _auto_wf, _ = workflow_state.ensure_workflow(root)
            _auto_cmds = (
                workflow_state.configured_commands(_auto_wf, args.phase)
                or workflow_state.configured_commands(_auto_wf, "verify")
                or []
            )
            if _auto_cmds:
                print(
                    f"ℹ️  自动启用 --configured: 项目配置了 {len(_auto_cmds)} 条 "
                    f"{args.phase} 命令 (显式 --no-configured 可关闭)"
                )
                args.configured = True
        # description is now nargs="*" (list of tokens); shlex.join to restore the
        # user-typed free-form string. Empty list joins to "" (record_evidence
        # raises ValueError when both evidence and command are empty).
        description_text = shlex.join(args.description) if args.description else ""
        if getattr(args, "check_only", False):
            raise SystemExit(record_evidence._check_evidence_digest(
                root, args.spec_name, args.phase, args.purpose,
            ))
        try:
            result = record_evidence.record_evidence(
                root, args.spec_name, args.phase, args.result, description_text,
                args.actor, args.role, exec_command,
                args.configured, args.purpose,
                append_mode=args.append_mode,
                force_overwrite=args.force_overwrite,
            )
        except ValueError as exc:
            # 2026-12-04: record_evidence 的 8 处校验都用裸 ValueError（无效阶段/
            # 说明为空/项目未配置 X 命令…）。裸抛的结果是一段 traceback，
            # 读起来像「工具崩了」，而实际是「你少给了一个参数」或「配置缺一项」——
            # 两者修法完全不同。这里统一转成可执行的错误输出（exit 2，无栈）。
            print(f"❌ 证据未记录：{exc}")
            print("   本次没有写入任何文件。修好上面这一条后重跑即可。")
            print("   <!-- vibe:evidence_rejected -->")
            return 2
        if result is None:
            raise SystemExit(1)
        # Verify passed → print a compact next-action hint (Rule 22 follow-through).
        # Only fire when evidence actually recorded AND it was verify+passed, so
        # failed reproduction or release/observe evidence don't get a "advance"
        # suggestion they shouldn't act on.
        if (
            result is not None
            and args.phase == "verify"
            and args.result == "passed"
            and args.purpose == "standard"
        ):
            project_status.post_verify_hint(root, args.spec_name)
    elif args.operation == "review-decision":
        result = record_review.record_review(
            root, args.spec_name, args.conclusion, args.basis,
            args.evidence, args.reviewer,
            role=args.role, reason=args.reason,
            session_file=getattr(args, "session_file", ""),
            token_summary=getattr(args, "token_summary", ""),
        )
        if result is None:
            raise SystemExit(1)
    elif args.operation == "session-record":
        import review_session
        raise SystemExit(review_session.main([
            args.project_root, args.spec, args.output_file,
            "--command", args.command, "--model", args.model,
        ]))
    elif args.operation == "amend":
        spec_amend.amend_spec(root, args.spec_name, args.description, apply=args.apply)
    elif args.operation == "risk":
        confirm_risk.confirm_risk(root, args.spec_name, args.risk, args.reason)
    elif args.operation == "upgrade":
        raise SystemExit(upgrade.upgrade(args.project_root))
    elif args.operation == "upgrade-agents":
        import upgrade_agents
        raise SystemExit(upgrade_agents.upgrade_agents(args.project_root, dry_run=getattr(args, "dry_run", False)))
    elif args.operation == "doctor-retrofit":
        import doctor_retrofit
        raise SystemExit(doctor_retrofit.main(
            project_root=args.project_root,
            spec=getattr(args, "spec", None),
            apply=getattr(args, "apply", False),
            no_plan_refresh=getattr(args, "no_plan_refresh", False),
        ))
    elif args.operation == "install-precommit-hook":
        import install_precommit_hook
        raise SystemExit(install_precommit_hook.install_hook(args.project_root))
    elif args.operation == "agents-diet":
        import agents_diet as _diet
        raise SystemExit(_diet.main([
            args.project_root,
            *(["--apply"] if args.apply else []),
            *(["--json"] if args.json else []),
        ]))
    elif args.operation == "governance":
        import agents_diet as _diet
        raise SystemExit(
            _diet.print_governance([args.keyword] if args.keyword else [])
        )
    elif args.operation == "version-bump":
        raise SystemExit(version_bump.bump())
    elif args.operation == "verify":
        tier = "verify_full" if getattr(args, "full", False) else ("verify_scope" if getattr(args, "scope", False) else "verify")
        raise SystemExit(verify_only.verify(root, tier))
    elif args.operation == "commit":
        # Pass the raw CLI tail directly to commit.run. argparse
        # REMAINDER + manual flag reconstruction made `--no-verify`
        # swallow the project root as its inline reason (2026-08-06).
        raise SystemExit(commit.run(sys.argv[2:]))
    elif args.operation == "rule-status":
        rule_status.set_rule_status(root, args.rule_name, args.status, args.reason)
    elif args.operation == "policy-scan":
        result = policy_sources.scan_policy_sources(
            Path(root), apply=args.apply
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.operation == "policy-conflict-add":
        result = policy_sources.add_conflict(
            Path(root),
            args.conflict_id,
            args.topic,
            [item.strip() for item in args.sources.split(",") if item.strip()],
            args.severity,
            args.description,
            [item.strip() for item in args.scope.split(",") if item.strip()],
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.operation == "policy-conflict-resolve":
        result = policy_sources.resolve_conflict(
            Path(root),
            args.conflict_id,
            args.resolution,
            "accepted" if args.accept else "resolved",
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.operation == "policy-override-add":
        actor = args.actor.strip() or os.environ.get("USER", "unknown")
        result = policy_sources.add_override(
            Path(root), args.source_id, args.reason, actor,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))


def _print_cheatsheet(filter_kw: str = "") -> None:
    """Print a quick reference of all vibe commands, grouped by workflow phase.

    Filter by keyword: `vibe cheatsheet --filter docs` shows only docs-related.
    """
    groups = [
        ("1. Bootstrap (one-time)", [
            ("vibe init <path>", "Initialize project: AGENTS.md + .agents/ + docs/ (Skill-R-D-87)"),
            ("vibe install-auxiliary", "Install skill + pi extension into codex/claude/etc."),
            ("vibe install-precommit-hook", "Install pre-commit hook (blocks raw git commit)"),
        ]),
        ("2. Project health", [
            ("vibe status <path>", "Show spec status, evidence, drift, next-step hints"),
            ("vibe next <path>", "Recommend next action based on current project state"),
            ("vibe doctor <path>", "Audit project (advisories, not blocking)"),
            ("vibe upgrade <path>", "Sync Skill version into project's .skill-version"),
        ]),
        ("3. Spec workflow", [
            ("vibe intent <path> <name>", "Start Discovery (intent doc)"),
            ("vibe spec <path> <name>", "Generate spec skeleton"),
            ("vibe design <path> <name>", "Generate design doc (optional)"),
            ("vibe plan <path> <name>", "Generate plan from spec"),
            ("vibe prompt <path> <name>", "Generate implementation prompt"),
        ]),
        ("4. Execute", [
            ("vibe evidence <path> <spec> <phase> <result>", "Record evidence (verify / release / observe)"),
            ("vibe review-decision <path> <spec> <conclusion>", "Record reviewer decision (Skill-R-D-59/77/83)"),
            ("vibe session-record <path> <spec> <out-file>", "Persist independent-review output (Skill-R-D-76)"),
            ("vibe commit", "Use instead of `git commit` (Rule 53 review + verify gate)"),
            ("vibe changelog <path> <spec>", "Generate changelog for released spec"),
            ("vibe retro <path> <spec>", "Create retro doc"),
        ]),
        ("5. Spec lifecycle", [
            ("vibe advance <path> <spec> <to>", "Move spec between states (Rule 22)"),
            ("vibe amend <path> <spec> <desc>", "Amend spec + recompute digest (Rule 47)"),
            ("vibe risk <path> <spec> <level>", "Confirm risk level (required for in-progress)"),
        ]),
        ("6. Housekeeping (Skill-R-D-87 docs maintenance)", [
            ("vibe docs-init <path>", "Create/update docs/ skeleton (idempotent)"),
            ("vibe tidy <path>", "Tidy .agents/ and docs/ (--apply to execute)"),
            ("vibe archive-stale <path>", "Archive old evidence / plans"),
            ("vibe gc-archive <path>", "Pack cold archive dirs into one tarball (A3)"),
            ("vibe gate-triage <path>", "Find never-blocking, always-red advisory checks (S1)"),
            ("vibe latency-audit <path>", "Governance perf baseline: timings, sizes, I/O (S2)"),
            ("vibe long-run split|run|validate", "Bounded test batches + fake-green judge (S4)"),
            ("vibe propose-skill-upgrade <path> <title>", "Create Skill upgrade candidate"),
        ]),
        ("7. Skill admin (admin only)", [
            ("vibe migrate <path>", "Migrate .agents/ between Skill versions"),
            ("vibe self-analyze <path>", "Aggregate retro findings for skill-upgrade candidates"),
            ("vibe self-upgrade", "Apply pending skill upgrades from approved proposals"),
            ("vibe install-auxiliary --list", "List available auxiliary skills"),
        ]),
    ]

    if filter_kw:
        groups = [
            (title, [(cmd, desc) for cmd, desc in cmds if filter_kw.lower() in cmd.lower() or filter_kw.lower() in desc.lower()])
            for title, cmds in groups
        ]
        groups = [(t, c) for t, c in groups if c]

    print("=" * 60)
    print("VIBE CHEATSHEET")
    if filter_kw:
        print(f"filter: {filter_kw}")
    print("=" * 60)
    for title, cmds in groups:
        print()
        print(title)
        for cmd, desc in cmds:
            print(f"  {cmd:<48} {desc}")
    print()
    print("Tip: `vibe <command> --help` for command-specific options")
    print("     `vibe cheatsheet --filter <keyword>` to filter")



if __name__ == "__main__":
    import time as _time
    _t0 = _time.monotonic()
    # 2026-12-04: 派发层统一异常转译。各子模块的输入校验用裸 ValueError /
    # FileNotFoundError（policy_sources 11 处、record_review 13 处、common 4 处…），
    # 裸抛的结果是一段 traceback —— 读起来像工具崩了，实际是「参数/配置不对」。
    # 2026-12-04 实测 `vibe policy-override-add . id --reason ""` 就是这样。
    # 只捕获用户可修复的那几类；真正的内部错误仍然原样抛，避免掩盖 bug。
    # 需要栈时用 VIBE_DEBUG=1。
    _USER_FIXABLE = (ValueError, FileNotFoundError, FileExistsError,
                     IsADirectoryError, PermissionError, NotADirectoryError)
    try:
        main()
    except _USER_FIXABLE as _exc:
        if os.environ.get("VIBE_DEBUG"):
            raise
        print(f"❌ 未完成：{_exc}")
        print("   这是参数/配置层面的拒绝，不是工具内部错误（没有栈是故意的）。")
        print("   需要完整调用栈时加 VIBE_DEBUG=1 重跑。")
        print("<!-- vibe:dispatch_error: rejected -->")
        sys.exit(2)
    finally:
        # D2 (audit 2026-11-04): governance latency budget — record wall
        # time (imports + dispatch) for budgeted ops. Silent on failure.
        try:
            import latency_budget as _lb
            _lb.record_from_argv(sys.argv[1:], (_time.monotonic() - _t0) * 1000)
        except Exception:
            pass
