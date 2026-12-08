#!/usr/bin/env python3
from __future__ import annotations
"""vibe commit — Rule 53 pre-commit verification gate.

Wraps `git commit` with three discipline steps that the agent is
otherwise likely to skip:

  1. Review — show the full diff so the Agent can inspect actual
     changes, not just file names and line counts. The Agent must
     review the diff content for unintended modifications, scope
     creep, or regressions before proceeding (Rule 53). If issues
     are found, the Agent must fix them before committing.
  2. Verify — run every command listed in workflow.json's
     commands.verify phase. If any fails, the commit is aborted
     before a single byte is added to the project history.
  3. Commit — only if both steps pass, hand off to `git commit`
     with the user's argv appended unchanged.

This module is the executable half of Rule 53. The advisory text
in SKILL.md is the policy half. The wrapper is opt-in: agents
that call raw `git commit` are not blocked at the file level,
but the user can wire a pre-commit hook (one-line install) to
enforce `vibe commit` for everyone.
"""


import argparse
import os
import re
import signal
import subprocess
import time as _time_mod
import sys
import code_pattern_gate

from common import (
    SPEC_ACTIVE_STATUSES,
    parse_spec_type,
    spec_is_active,
    spec_is_terminal,
    spec_status,
    stale_evidence_files,
    strip_html_comments,
)
from workflow_state import (
    SCHEMA_VERSION,
    configured_commands,
    ensure_workflow,
)

# Shared review-summary template. Surfaced via:
#   - `vibe commit --help` (argparse epilog, see scripts/vibe.py commit
#     subparser)
#   - line-ref hard-gate failure message in this module
# Centralised so the dispatcher and the gate stay in sync.
REVIEW_SUMMARY_TEMPLATE = """--review-summary 模板 (per-file + 行号 + 业务结论三件套):
  app.py: L25-L30 fast-path 加 closed 检查, 无锁开销; 业务逻辑等价
  utils.py: 新增 `process_helper` 包装, 调用点 grep 已确认
  test_x.py: L100-L120 新增 fixture, 不影响旧测试

接受的行号信号: L25 / line 25 / :25 / `code_fragment`
无行号 → exit 9 (硬门禁, --quick 或 --no-verify 可绕过)

文件名 = 第一个 `:` 之前的内容 (2026-10-21):
  `app.js: L5053-L5060 修文案` → 文件名 `app.js`, 结论 ` L5053-L5060 修文案` ✓
  `app.js L5053: 修文案`        → 文件名 `app.js L5053` ✗ (行号混进文件名, 判为缺行号)
  每条结论里不要塞第二个 `:` 之前的内容以外的说明, 行号必须写在 `:` 之后。

元信息行 (2026-10-21):
  `Sibling-Bug-Scan` / `业务结论` / `变更文件` / `结论依据` / `同类问题` /
  `同根因` / `Bypass` 等行**不会被当文件条目**, 但必须**顶格单独一行**:
  ✅ `Sibling-Bug-Scan: grep -rn '<模式>' src/ → N 处, 已排查/无同类`
  ❌ `- Sibling-Bug-Scan: ...` (加 `-`/`*` 列表符号会被当文件条目 → 缺行号)

例外: .agents/evidence/ / .agents/plans/ / .agents/reviews/ /
      .agents/changelogs/ / .agents/activity.md 等 vibe 自动生成
      文件不需要行号引用 (Rule 55 排除自动生成文件, 2026-07-10)。

Archive 子目录 (line range 易漏, 2026-07-10 retro):
  .agents/archive/<spec>/<timestamp>/evidence/<file>    ← 需 line range
  .agents/archive/<spec>/<timestamp>/reviews/<file>     ← 需 line range
  .agents/archive/<spec>/<timestamp>/verify/<file>      ← 需 line range

  ❌ "归档版本" 不带 line range → R53 missing_line_refs 拦下
  ✅ archive/<spec>/20260710-133016/evidence/verify.md: line 1-33 旧 verify 快照
  ✅ basename 也可: verify.md: L1-L33 旧 verify 快照 (path entry 包含 basename)

  根因: archive 路径深 + 时间戳命名, agent mental check 易跳过行号;
  gate 不会因为路径深就豁免 line-ref 要求 (auto-generated 白名单不含 archive)。

Multi-file 写法 (推荐换行分隔, 2026-07-11):
  splittersplit 用 [\\n;]+ 切分; 优先换行, 描述里出现 ; 不影响 splitter 边界.

  ✅ 多文件换行 (推荐, 抗 ; 干扰):
    --review-summary 'app.py: L25-L30 检查加 closed
    utils.py: L42-L55 加 helper 包装
    test_x.py: L100-L120 新增 fixture'

  ✅ 单行 ; 分隔 (仍兼容):
    --review-summary 'app.py: L25-L30 检查; utils.py: 加 helper; test_x.py: 加 fixture'

  ❌ 描述内嵌 ; 跟分隔符冲突 (retro 撞过, 2026-07-08):
    --review-summary 'app.py: L789 area; L1130 area; utils.py: 加 helper'
                            ^^^^^^^^ splitter 切开, 后续 part 缺 : 触发 missing_line_refs

纯版本串 / 机械替换文件 (2026-11-26 实测踩坑):
  整份 diff 只有版本号/日期串替换的文件（如 index.html 的 `?v=` 批量 bump）
  仍然需要行号 —— 但写法要说明「整份都是替换」，否则会被判缺行号。

  ❌ `index.html: 全部资源引用行都改了`        ← 无 L 号 → missing_line_refs
  ✅ `index.html: L30-34 等全部资源引用行——全 diff 82 行均为版本串替换`
  ✅ `sw.js: L1-L5 CACHE_NAME 递增——其余无改动`

  判据: 至少给一个 L 号（可以是范围），再加一句「其余是什么」。
  同类: admin.html / 404.html 等 7 页的 `?v=` 批量替换。

  默认行为: 换行最稳, 描述里出现 ; 时也用换行更安全."""



# Path prefixes / exact paths for files that vibe generates automatically
# and that do NOT require line-ref citations in review-summary. The line-ref
# gate exists to prevent agents from rubber-stamping their own code without
# reading the diff; auto-generated files are written by scripts and have no
# human-readable "lines" worth citing. Forcing line refs on them is
# form-pass overhead that does not improve review quality.
#
# Whitelist is intentionally explicit (not glob) so an agent cannot bypass
# the gate by renaming an auto-generated file with an off-list prefix.
AUTO_GENERATED_PATH_PREFIXES = (
    ".agents/evidence/",
    ".agents/plans/",
    ".agents/reviews/",
    ".agents/changelogs/",
    ".agents/specs/",
    ".agents/intents/",
    ".agents/retros/",
    ".agents/skill-upgrade-candidates/",
)
AUTO_GENERATED_PATH_EXACT = {
    ".agents/activity.md",
    ".agents/audit.md",
    # 2026-11-17 (S4): gate/audit logs are written by vibe itself. Requiring
    # the agent to cite a "review conclusion" for its own telemetry is pure
    # form-pass overhead (observed: 1 rejection where the agent could only
    # add a boilerplate mention). Exact paths (not a .jsonl glob) keep the
    # bypass narrow — renaming to an off-list path still triggers the gate.
    ".agents/gate_stats.jsonl",
    ".agents/ledger-gate-audit.jsonl",
}


def _is_auto_generated_path(filepath: str) -> bool:
    """True if filepath is a vibe-managed artifact that does not need
    a line-ref citation in review-summary."""
    if filepath in AUTO_GENERATED_PATH_EXACT:
        return True
    return any(filepath.startswith(p) for p in AUTO_GENERATED_PATH_PREFIXES)

# Governance file extensions that do not need per-file line refs.
# Used by commit gate to skip line-ref requirement for pure-docs commits.
GOVERNANCE_FILE_EXTS = frozenset([
    ".md", ".txt", ".json", ".yml", ".yaml", ".toml",
    ".gitignore", ".gitattributes",
])


def _is_governance_file(filepath: str) -> bool:
    """True if filepath is a governance/docs/config file without logic.

    When ALL changed files in a commit are governance files, the commit
    gate skips per-file line-ref requirement (missing_line_refs gate).
    This eliminates the need for --quick on pure governance commits
    (e.g., retro write, rule update, AGENTS.md housekeeping).

    The missing_file_review gate (exit 8) still requires every file
    to be mentioned in review-summary; only line-ref gate (exit 9)
    is relaxed for governance-only commits.
    """
    # Exact filenames that are always governance
    if filepath in {
        ".agents/activity.md", "AGENTS.md", "README.md", "VERSION",
        # S4 (2026-11-17): vibe-written audit logs; no human code to review.
        ".agents/gate_stats.jsonl", ".agents/ledger-gate-audit.jsonl",
    }:
        return True
    # Extension-based check
    ext = os.path.splitext(filepath)[1].lower()
    if ext in GOVERNANCE_FILE_EXTS:
        return True
    # Directory-based: anything under .agents/rules/, .agents/retros/, docs/
    if filepath.startswith((".agents/rules/", ".agents/retros/", ".agents/notes/", "docs/")):
        return True
    return False



# 2026-07-12b: step 2 (vibe commit --reviewed) accepts a marker that
# was written within this many seconds. After the window, the agent
# must re-run step 1 — protects against crashes / Ctrl-C / mid-flow
# distraction leaving a stale marker.
REVIEW_MARKER_TTL_SECONDS = 1800  # 30 min — allows full verify runs


def _get_in_progress_specs(project_root: str) -> list[str]:
    """Return list of spec names currently in-progress.
    
    Used by vibe commit to auto-add spec: <name> trailer (Improvement B).
    """
    specs_dir = os.path.join(project_root, ".agents", "specs")
    if not os.path.isdir(specs_dir):
        return []
    in_progress = []
    for entry in os.listdir(specs_dir):
        if not entry.endswith(".md") or entry.endswith("-amendments.md"):
            continue
        path = os.path.join(specs_dir, entry)
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        # 2026-11-15 (R-D-119 class): strip HTML comments + anchor to
        # line start. The unanchored literal search used to match QUOTED
        # text inside comments (a spec saying 删第二行 `> 状态:
        # in-progress` looked in-progress while actually blocked) —
        # ghost entries made the no-spec gate never fire and the gate
        # preview pick the wrong spec. Comment lines start with `<!--`,
        # so anchoring alone blocks them; stripping also covers quoted
        # lines inside multi-line comment blocks.
        if re.search(
            r"^>\s*状态:\s*in-progress\b",
            strip_html_comments(text),
            re.MULTILINE,
        ):
            in_progress.append(entry[:-3])
    return in_progress


def _get_active_specs(project_root: str) -> list[str]:
    """Return spec names currently in an ACTIVE state (in-progress or review).

    2026-11-30: 与 `_get_in_progress_specs` 的区别 —— 「评审阶段」也算 active，
    因为「评审提 blocking → 改代码 → 重审」是合法流程（review → in-progress
    是状态机允许的流转，见 set_status.py ALLOWED_TRANSITIONS）。

    本函数用于两处**不该被误伤**的判定：
      · auto-add `spec:` trailer（review 态的 spec 也该被自动标记）
      · gate preview（提示还缺哪些门禁）
    门禁的**老逻辑兜底**仍用 `_get_in_progress_specs`（保守，不放宽）。
    """
    specs_dir = os.path.join(project_root, ".agents", "specs")
    if not os.path.isdir(specs_dir):
        return []
    active: list[str] = []
    for entry in sorted(os.listdir(specs_dir)):
        if not entry.endswith(".md") or entry.endswith("-amendments.md"):
            continue
        path = os.path.join(specs_dir, entry)
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        if spec_is_active(text):
            active.append(entry[:-3])
    return active


def _commit_spec_status(project_root: str, commit_message: str) -> str | None:
    """Status of the spec THIS commit declares itself to belong to.

    2026-11-30: 判据从「全项目有没有 in-progress 的 spec」改成「本次提交
    属于哪个 spec、那个 spec 此刻是什么状态」。

    为什么需要：老判据 `_no_spec_in_progress_block` 问的是「项目里有没有人
    在干活」，于是 **review 态的 spec 改代码会被误伤** —— 而那是合法流程。
    实测某项目连续 2 个 spec 在 review 态修评审 blocking 被拦了 4 次，每次
    都要写 --no-spec-reason 绕过（门禁日志被污染）。

    判据用 commit message 里的 `spec: <name>` trailer：
      · vibe commit 会在有 active spec 时自动加（见 auto-add 逻辑）
      · agent 也可以手写（实测该项目的业务 commit 88% 带这个 trailer）
    找不到 trailer / spec 文件不存在 / 状态读不出 → 返回 None → 走老逻辑
    （**不放宽**：那 13% 无 trailer 的提交仍按老判据处理）。
    """
    match = re.search(r"^spec:\s*([A-Za-z0-9._-]+)[ \t]*$", commit_message, re.MULTILINE)
    if not match:
        return None
    spec_name = match.group(1)
    spec_file = os.path.join(project_root, ".agents", "specs", spec_name + ".md")
    if not os.path.isfile(spec_file):
        return None
    try:
        with open(spec_file, encoding="utf-8") as handle:
            return spec_status(handle.read())
    except OSError:
        return None


def _resolve_gate_message(project_root: str, commit_argv: list[str]) -> str:
    """门禁要用的 commit message —— 先看 argv 的 `-m`，再退回 step-1 marker。

    2026-11-30 实测缺口：`vibe commit` 两步制的 **step 2 通常不带 `-m`**
    （message 在 step 1 写进了 marker）。不兜底的话这里拿到空串 → 看不到
    `spec:` trailer → 退化成「全项目扫 in-progress」→ **review 态的合法返工又被误拦**。
    真实症状：spec=review + step1 带 trailer + step2 不带 -m 时被
    `vibe:commit_no_spec_gate: blocked` 拒绝。

    抽成独立函数是为了**可测**：直接调 `_no_spec_in_progress_block(msg)` 测不到
    「marker 兜底」这条路径（那样写出来的测试是幽灵测试，删掉兜底也不会红）。
    """
    msg = _extract_commit_message(commit_argv)
    if msg:
        return msg
    marker = _read_review_marker(project_root)
    if not marker:
        return ""
    try:
        import json as _json_gate
        return _json_gate.loads(marker).get("commit_message", "") or ""
    except (ValueError, TypeError):
        return ""


def _business_code_files(project_root: str, files: list[str]) -> list[str]:
    """Return files that look like business code (2026-11-14).

    Default prefixes mirror the pi enforcer's checkWriteSpecState intent;
    workflow.json code_paths extends the list. Used by the no-spec commit
    gate — the enforcer-side check exists but is currently dead code
    (defined, never wired), so the choke-point gate lives here.
    """
    prefixes = ["src/", "backend/", "frontend/", "lib/", "app/"]
    workflow_path = os.path.join(project_root, ".agents", "workflow.json")
    if os.path.isfile(workflow_path):
        try:
            import json as _json
            with open(workflow_path, encoding="utf-8") as fh:
                code_paths = _json.load(fh).get("code_paths")
            if isinstance(code_paths, list):
                prefixes.extend(p for p in code_paths if isinstance(p, str))
        except (OSError, ValueError):
            pass
    return [f for f in files if any(f.startswith(p) for p in prefixes)]


def _no_spec_in_progress_block(
    project_root: str, commit_message: str = "", files: list[str] | None = None
) -> bool:
    """True when the commit contains business code but no spec is active for it.

    Projects without .agents/specs/ don't use the spec flow and are
    skipped (no fake red). Docs/governance-only changes are skipped —
    only business code proves the workflow was bypassed.

    2026-11-30 判据分层（先认「本次提交的 spec」，再退回老逻辑）：
      ① commit message 里的 `spec: <name>` trailer 指认的 spec 若处于
         in-progress 或 review → **放行**。
         「review」必须算：评审提 blocking → 改代码 → 重审是合法流程
         （review → in-progress 是状态机允许的流转），把它拦下等于逼迫
         agent 用 --no-spec-reason 绕过 —— 门禁日志被污染，后人分不清
         「真绕过流程」和「评审返工」。
      ② 其余情况（无 trailer / trailer 指向的 spec 是终态或不存在）
         → 退回老逻辑（全项目扫 in-progress），**不放宽**。
         终态 spec 的业务提交仍然被拦 —— 这是本门禁的核心防护。
    """
    specs_dir = os.path.join(project_root, ".agents", "specs")
    if not os.path.isdir(specs_dir):
        return False
    if files is None:
        rc, out, _ = _run(["git", "diff", "--cached", "--name-only"], project_root)
        if rc != 0 or not out.strip():
            return False
        staged = [f.strip() for f in out.strip().splitlines() if f.strip()]
    else:
        # 2026-12-04: `vibe commit --preflight` 是只读的，不能靠暂存来凑这个
        # 前置条件。允许调用方传入「本次会提交的文件集合」，让预检与真门禁
        # 共用同一个判定函数 —— 判据分叉正是这类门禁反复失效的根因。
        staged = list(files)
        if not staged:
            return False
    if not _business_code_files(project_root, staged):
        return False
    # ① 本次提交声明的 spec 处于 active（in-progress / review）→ 放行
    if commit_message:
        status = _commit_spec_status(project_root, commit_message)
        if status in SPEC_ACTIVE_STATUSES:
            return False
    # ② 退回老逻辑：全项目没有 in-progress 的 spec → 拦
    return not _get_in_progress_specs(project_root)


def _review_marker_path(project_root: str) -> str:
    """Path to the marker file that records "step 1 (diff shown) was run".

    Forces the two-step commit pattern by requiring --reviewed to come
    after a prior vibe commit that showed the diff. The marker is removed
    after a successful --reviewed commit, so the next commit must repeat
    step 1.
    """
    return os.path.join(project_root, ".agents", ".vibe-review-pending")


def _append_enforcer_log_step1(project_root: str) -> None:
    """Write a step-1 entry to .agents/enforcer-log.md.

    2026-07-22 (gate-process-integrity): commit.py step 1 previously
    only wrote the .vibe-review-pending marker file, but the Pi
    extension R53b block_without_review checks enforcer-log for step 1
    evidence. This mismatch caused false blocks and incentivized agents
    to inject fake enforcer-log entries. Now step 1 writes both.
    """
    import time as _time
    log_path = os.path.join(project_root, ".agents", "enforcer-log.md")
    ts = _time.strftime("%Y-%m-%dT%H:%M:%S.000Z", _time.gmtime())
    # Truncate to match TypeScript appendEnforcerLog (cmd: 120, message: 200)
    _cmd_str = "vibe commit (step 1 diff shown)"[:120]
    _msg_str = "Step 1 diff shown, review marker written"[:200]
    line = (
        f"- `{ts}` `R53b` `action=pass` "
        f"cmd=`{_cmd_str}` "
        f"message=`{_msg_str}`\n"
    )
    try:
        if not os.path.exists(log_path):
            with open(log_path, "w", encoding="utf-8") as f:
                f.write("# Vibe Coding Enforcer Audit Log\n\n> Auto-generated. Do not edit.\n\n")
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass  # Non-critical; marker file is the primary record


def _write_review_marker(
    project_root: str, commit_message: str = "", scope: str = ""
) -> None:
    """Write the marker after step 1 (vibe commit shows diff).

    Also ensures `.gitignore` (at the project root) ignores the marker,
    so `git add -A` during commit does not pick it up. Idempotent.

    2026-07-12b: marker now carries `created_at` (timestamp) and
    `project_root` (abs path) — step 2 enforces a TTL window so
    agents that step 1 → fail → fix → step 2 within 10 minutes don't
    trip the "step 1 skipped" gate. `project_root` survives cross-project
    marker confusion (agent switches mid-flow).
    """
    import json as _json
    import time as _time
    path = _review_marker_path(project_root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {
        "step1": "diff shown, ready for step2 (vibe commit --reviewed)",
        "created_at": _time.time(),
        "project_root": os.path.realpath(project_root),
        "commit_message": commit_message,
        "scope": scope,
    }
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(_json.dumps(payload, ensure_ascii=False))
    # Ensure .gitignore covers the marker so `git add -A` doesn't include it.
    gitignore = os.path.join(project_root, ".gitignore")
    marker_relpath = ".agents/.vibe-review-pending"
    existing = ""
    if os.path.exists(gitignore):
        with open(gitignore, "r", encoding="utf-8") as gi:
            existing = gi.read()
    if marker_relpath not in existing.splitlines():
        with open(gitignore, "a", encoding="utf-8") as gi:
            if existing and not existing.endswith("\n"):
                gi.write("\n")
            gi.write(f"{marker_relpath}\n")


def _clear_review_marker(project_root: str) -> None:
    """Remove the step-1 marker after a successful gate pass."""
    path = _review_marker_path(project_root)
    try:
        os.remove(path)
    except OSError:
        pass


def _read_review_marker(project_root: str) -> str | None:
    """Read the marker without consuming it. Returns its content or None.

    2026-07-12b (TTL window + cross-project guard): marker payload is
    JSON with created_at + project_root. Step 2 considers the marker
    valid only when:
      - created_at within REVIEW_MARKER_TTL_SECONDS (default 1800s = 30min)
      - project_root matches abs path of current project (prevents
        cross-project marker confusion when agent switches mid-flow)
      - JSON parseable (older plain-text markers fall through to
        stale-rebuild path; do NOT crash)
    Returns the JSON string (for the `<!-- ... -->` marker in step 2
    output) when accepted, None otherwise.
    """
    import json as _json
    import time as _time
    path = _review_marker_path(project_root)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read()
        payload = _json.loads(raw)
    except (ValueError, OSError):
        # Old-format marker (plain text written before the TTL upgrade)
        # — accept it as immediate-use. Path is project-local
        # (`.agents/.vibe-review-pending`) so cross-project confusion
        # is impossible: project A's marker never appears under B's root.
        # Returning the raw bytes is enough for the gate to proceed.
        return raw
    # Cross-project guard (only when JSON carries a project_root)
    marker_proj = payload.get("project_root", "")
    if marker_proj and marker_proj != os.path.realpath(project_root):
        try:
            os.remove(path)
        except OSError:
            pass
        return None
    # TTL check
    created_at = payload.get("created_at", 0)
    age = _time.time() - float(created_at)
    if age > REVIEW_MARKER_TTL_SECONDS:
        try:
            os.remove(path)
        except OSError:
            pass
        return None
    with open(path, "r", encoding="utf-8") as handle:
        content = handle.read()
    return content


def _read_marker_scope(project_root: str) -> str:
    """Return the commit scope recorded by step 1 ("declared" | "full" | "").

    2026-10-08 (S4): step 1 already knows whether the agent declared the
    file set (--paths / --staged / pre-existing index) or asked for a full
    `git add -A`. Recording that decision in the step-1 marker lets step 2
    distinguish "agent deliberately staged a subset" from "step 1 staged
    the whole worktree", which is otherwise indistinguishable once
    `git add -A` has run.
    """
    content = _read_review_marker(project_root)
    if content is None:
        return ""
    try:
        import json as _json
        payload = _json.loads(content)
    except (ValueError, TypeError):
        return ""
    scope = payload.get("scope", "")
    return scope if scope in ("declared", "full") else ""


def _print_evidence_grep(project_root: str, diff_text: str) -> None:
    """Highlight sensitive patterns in the diff for Agent attention.

    Grep for patterns that commonly hide data-semantic bugs:
    emit/write/INSERT/DELETE/UPDATE that change data shapes.
    This is advisory (not blocking), just highlights risk areas.
    """
    if not diff_text or diff_text == "(no tracked changes)":
        return
    import re
    # Patterns that change data shape — these are the most common
    # hiding spots for "test passes but data semantics are wrong" bugs
    patterns = {
        "emit/emit": "事件发射（字段名/值是否跟 schema 一致？）",
        "write": "写入调用（写入的数据结构是否跟下游期望一致？）",
        "INSERT": "SQL INSERT（列名/值是否跟表定义一致？）",
        "UPDATE": "SQL UPDATE（更新字段是否正确？是否遗漏了关联字段？）",
        "DELETE": "SQL DELETE / 删除操作（是否有级联影响？）",
        "fetch": "POST 请求（请求体字段是否跟 API 接口一致？）",
        "json.dumps": "JSON 序列化（键名是否跟消费端期望一致？）",
    }
    hits = {}
    for pattern, hint in patterns.items():
        matches = re.findall(re.escape(pattern), diff_text, re.IGNORECASE)
        if matches:
            hits[pattern] = (len(matches), hint)
    if hits:
        print("🔍 数据语义高亮 (Rule 53): diff 中发现以下敏感模式：")
        for pattern, (count, hint) in hits.items():
            print(f"   - {pattern}: {count} 处 → {hint}")
        print()




def _print_evidence_sufficiency_hint(review_summary: str) -> None:
    """Advisory: review-summary claims verification but lacks concrete signals.

    2/259 retros showed 'evidence exists, but does not prove the claimed behavior'.
    The agent writes '测试通过' / '已验证' in review-summary but doesn't cite
    HOW it verified (grep call-site / e2e / runtime trace / specific test names).

    This is a soft check — it only prints an advisory, never blocks.
    Complements degradation-path check (2026-07-19 候选 1): that one checks
    'is there a degradation path test', this one checks 'does the review-summary
    actually describe HOW verification was done'.
    """
    import re
    if not review_summary:
        return
    # Claims of verification without concrete method
    claim_re = re.compile(
        r"测试通过|已验证|verified|all.pass|全量通过|确认无问题|no.issues",
        re.IGNORECASE,
    )
    # Concrete verification signals
    method_re = re.compile(
        r"grep|call.site|e2e|playwright|selenium|runtime|trace|pytest|unittest"
        r"|test_|spec.assert|snapshot|regression|degradation|error.path"
        r"|exception.path|边界|空值|降级",
        re.IGNORECASE,
    )
    has_claim = bool(claim_re.search(review_summary))
    has_method = bool(method_re.search(review_summary))
    if has_claim and not has_method:
        print("⚠️  evidence-sufficiency advisory (2026-07-19 候选 3):")
        print("   review-summary 声称验证通过但未引用具体验证方式")
        print("   (grep call-site / e2e / runtime trace / 具体测试名 / 降级路径)")
        print("   建议补充: 你是怎么验证的？测了哪些路径？")
        print("<!-- vibe:commit_evidence_sufficiency: advisory -->")
        print()


# 2026-07-22: strip fenced code blocks before splitting into parts.
# Fenced blocks (```bash\n...\n```) contain grep/curl/pytest output
# that looks like "327:class UserCredit(Base):" - this has a colon
# and would be misidentified as a file-entry conclusion, triggering
# false missing_line_refs. Real file-entry lines are outside blocks.
_FENCED_BLOCK_RE = re.compile(r"`{3}[a-z]*\n[\s\S]+?\n`{3}")

# 2026-07-25e: NON_FILE_PATTERNS whitelist — skip lines that look
# like titles/meta info but contain ":", which the partition(":")
# splitter would otherwise misclassify as file-entries. Common
# false-positive triggers:
#   "业务结论 (line refs):" — Chinese title line with colon
#   "变更文件: ..." — section header
#   "Bypass: <reason>" — meta line
# The whitelist is conservative: only matches explicit title/meta
# patterns. Real file-entry lines (which start with "<path>:" or
# "- <path>:") are unaffected.
# Add CJK range (\u4e00-\u9fff) so titles like "变更文件审查结论:"
# (CJK char directly after "变更文件") are still recognized.
# 2026-10-21: tolerate a leading markdown bullet. Agents naturally
# write review-summary lines as a list, so the R70 hint line
# "Sibling-Bug-Scan: grep ..." frequently arrives as
# "- Sibling-Bug-Scan: grep ...". The old `^`-anchored pattern missed
# the bullet, the line was classified as a file entry, and the
# line-ref gate demanded a line number for a meta line that can never
# have one. That produced a two-gate deadlock impression (R70 passes,
# R53 blocks on the R70 hint itself). Reproduced with 4 bullet
# variants before this fix.
_NON_FILE_TITLE_PATTERNS = re.compile(
    r"^(?:[-*+\u2022]\s*)?"
    r"(?:"
    r"业务结论|审查要点|变更文件|结论依据|已核对的验证证据|"
    r"Sibling-Bug-Scan|同类问题|同根因|同类位置|sibling|"
    r"Verify|Review|Bypass|Hotfix|"
    # 2026-12-01: `Probe:` / `Known-Gap:` are META lines, but they were not
    # whitelisted → the line-ref gate demanded a line number for a line that
    # can never have one. Both markers are REQUIRED elsewhere:
    #   - project-side `scripts/check_gate_honesty.py` (R-D-190 self-proof)
    #     mandates `Probe:` + `Known-Gap:` in the commit message;
    #   - skill Skill-R-D-323 requires a `Probe:` line stating how many
    #     literal / equivalent-form samples were run.
    # So writing them was judged a missing line ref, and omitting them was
    # blocked by the honesty gate — a two-gate deadlock. Measured:
    # `Probe: probe.sh ...` and `Known-Gap: 未删基线里的 ...` both misfired.
    # Note the trailing delimiter class keeps real files such as
    # `Probe_helper.py:` / `probe_notes.md:` out of the whitelist.
    r"Probe|Known-Gap|"
    r")(?:[\s\u4e00-\u9fff(:：])",
    re.UNICODE | re.IGNORECASE,
)
# 2026-10-21: same bullet tolerance as _NON_FILE_TITLE_PATTERNS above
# (sibling-bug scan for the R53 deadlock report). Without it a line
# like "- spec: fix-foo" is classified as a file entry.
_SPEC_TITLE_PATTERN = re.compile(
    r"^(?:[-*+\u2022]\s*)?spec[:\s]", re.UNICODE | re.IGNORECASE
)


def _split_review_summary_file_parts(review_summary: str) -> list[str]:
    """Split a review-summary into file-entry parts.

    Module-level (extracted 2026-11-04, audit B2) so the Rule 53
    format gate and the B2 substance gate parse entries IDENTICALLY —
    two diverging parsers would let an entry pass one gate and fail
    the other for purely syntactic reasons.

    2026-07-08: accept either newline OR ";" as file-entry separator.
    The original ";" separator collided with descriptions that contain
    ";" (eg "L789 area; L1130 area"), causing false missing-line-ref
    hits when the post-split tail lacked a colon. Newline is preferred
    because review-summary templates now routinely emit multi-line
    forms, but ";" remains as a compatibility fallback so existing
    agent output still parses.
    """
    summary_stripped = _FENCED_BLOCK_RE.sub("", review_summary)
    file_parts = []
    for part in re.split(r"[\n;]+", summary_stripped):
        part = part.strip()
        if not part:
            continue
        if _NON_FILE_TITLE_PATTERNS.match(part) or _SPEC_TITLE_PATTERN.match(part):
            continue  # skip title/meta lines
        file_parts.append(part)
    return file_parts


def _parse_diff_hunks(diff_text: str) -> dict[str, dict]:
    """Parse a unified diff into per-file hunk data for the B2
    substance gate.

    Returns {path: {"old": set[int], "new": set[int], "body": str}}
    where old/new are ALL line numbers covered by hunks (context lines
    included — a reviewer may legitimately cite a line they read in
    context) and body is the concatenated hunk content (without
    +/-/space prefix) for plain-substring fragment search.
    """
    per_file: dict[str, dict] = {}
    current: dict | None = None
    old_ln = new_ln = 0
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            path = line[4:]
            if path.startswith("b/"):
                path = path[2:]
            path = _decode_git_path(path)
            current = per_file.setdefault(
                path, {"old": set(), "new": set(), "body": []}
            )
            continue
        if line.startswith("--- ") or line.startswith("diff ") or line.startswith("index "):
            continue
        if line.startswith("@@"):
            m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
            if m and current is not None:
                old_ln = int(m.group(1))
                new_ln = int(m.group(2))
            continue
        if current is None:
            continue
        if line.startswith("+"):
            current["new"].add(new_ln)
            new_ln += 1
        elif line.startswith("-"):
            current["old"].add(old_ln)
            old_ln += 1
        elif line.startswith("\\"):
            pass  # "\ No newline at end of file"
        else:
            # context line (may be empty string for blank context)
            current["old"].add(old_ln)
            old_ln += 1
            current["new"].add(new_ln)
            new_ln += 1
        current["body"].append(line[1:])
    return {
        path: {
            "old": data["old"],
            "new": data["new"],
            "body": "\n".join(data["body"]),
        }
        for path, data in per_file.items()
    }


# Cited signals inside a review-summary conclusion (B2). Mirrors the
# line-ref gate's accepted signals: L25 / L25-L30 / line 25 / :25 /
# `fragment`. Backtick fragments shorter than 3 chars are ignored —
# single-char fragments (`x`) match too easily to be evidence.
_CITED_LINE_RE = re.compile(r"L(\d+)(?:\s*-\s*L?(\d+))?", re.IGNORECASE)
_CITED_LINERE_RE = re.compile(r"\bline\s+(\d+)", re.IGNORECASE)
_CITED_COLON_RE = re.compile(r":(\d+)")
_CITED_FRAGMENT_RE = re.compile(r"`([^`\n]{3,})`")


def _verify_review_summary_substance(
    review_summary: str, diff_text: str
) -> list[str]:
    """B2 substance gate (audit G1-1, proposal-governance-gate-audit).

    The Rule 53 format gates only verify SHAPE: every changed file is
    mentioned, and every entry contains a line-ref signal. An agent
    can rubber-stamp with "app.py: L9999 检查完毕" where the diff only
    spans L1-L40, or backtick a fragment that appears nowhere. This
    function verifies that:
      - each cited line number (or any line of a cited range) falls
        inside one of that file's diff hunks (old or new numbering)
      - each backtick fragment appears verbatim in that file's hunk
        body

    Returns a list of human-readable violation strings (empty = pass).
    Advisory by default; the caller decides advisory vs block.
    Conservative by design (false positives erode trust in gates):
      - entries whose file is not in the diff are skipped (cross-file
        references are legitimate)
      - auto-generated / governance file entries are skipped
      - a cited range passes if ANY of its lines overlaps a hunk
    """
    if not review_summary or not diff_text:
        return []
    per_file = _parse_diff_hunks(diff_text)
    by_basename: dict[str, list[str]] = {}
    for path in per_file:
        by_basename.setdefault(os.path.basename(path), []).append(path)

    violations: list[str] = []
    for part in _split_review_summary_file_parts(review_summary):
        if ":" not in part:
            continue
        filepath, _, conclusion = part.partition(":")
        filepath = re.sub(r"^[-\s]+", "", filepath).strip()
        if _is_auto_generated_path(filepath) or _is_governance_file(filepath):
            continue
        diff_entry = per_file.get(filepath)
        if diff_entry is None:
            candidates = by_basename.get(os.path.basename(filepath), [])
            diff_entry = per_file.get(candidates[0]) if candidates else None
        if diff_entry is None:
            continue  # file not in diff — nothing to verify against
        covered = diff_entry["old"] | diff_entry["new"]
        body = diff_entry["body"]

        bad_citations: list[str] = []
        for m in _CITED_LINE_RE.finditer(conclusion):
            lo = int(m.group(1))
            hi = int(m.group(2)) if m.group(2) else lo
            if not any(ln in covered for ln in range(lo, hi + 1)):
                bad_citations.append(
                    f"L{lo}" if lo == hi else f"L{lo}-L{hi}"
                )
        for m in _CITED_LINERE_RE.finditer(conclusion):
            ln = int(m.group(1))
            if ln not in covered:
                bad_citations.append(f"line {ln}")
        for m in _CITED_COLON_RE.finditer(conclusion):
            ln = int(m.group(1))
            if ln not in covered:
                bad_citations.append(f":{ln}")
        for m in _CITED_FRAGMENT_RE.finditer(conclusion):
            fragment = m.group(1)
            if fragment not in body:
                bad_citations.append(f"`{fragment[:40]}{'…' if len(fragment) > 40 else ''}`")

        if bad_citations:
            preview = part[:80] + ("..." if len(part) > 80 else "")
            violations.append(
                f"{preview} → 不在 diff 中: {', '.join(bad_citations[:4])}"
                + (f" 等 {len(bad_citations)} 处" if len(bad_citations) > 4 else "")
            )
    return violations


TRIVIAL_KINDS = ("docs", "config", "agents-md")

# Extension-based runtime detection. Deliberately NOT the prefix list used by
# `_business_code_files` (src/ backend/ frontend/ …): those prefixes are one
# project's layout, while a "trivial" commit is defined by touching no
# executable file at all. 2026-12-03.
#
# 2026-12-03 (feedback D1/D2): three classes were missing and each one is a real
# hole, measured — not hypothetical:
#   · `.mjs`/`.cjs` (+ TS `.mts`/`.cts`): the actual ESM/CJS extensions. gate-kit
#     had 3 non-test `.mjs`, one of them `lane-guard-logic.mjs` — a GATE's own
#     logic — so "config" could rewrite what runs. gemkeep had 64, including the
#     `verify*.mjs` scripts that produce evidence conclusions.
#   · `.css`/`.html`: gemkeep's frontend had 45 `.css` + 8 `.html`, all
#     user-visible runtime artifacts. One `styles.css` edit misaligns the page,
#     yet the old list called it non-runtime. "No executable file" is the
#     lane's self-defence; a stylesheet is runtime enough to break that claim.
_RUNTIME_EXTENSIONS = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx",
    ".go", ".rs", ".java",
    ".rb", ".php", ".c", ".cpp", ".h", ".hpp", ".swift", ".kt",
    ".scala", ".sh", ".bash", ".sql",
    ".css", ".html", ".htm",
}


def _is_test_path(path: str) -> bool:
    """True for test files — they are not shipped, so they don't make a
    commit "runtime" for the trivial/quick lanes.

    KNOWN MISS, on purpose (2026-12-03, feedback D4): a commit that ONLY edits
    tests can therefore take the trivial lane. Tests ARE executable code — just
    not published — so this exempts a real hole in the lane's own justification
    ("trivial = touches no executable file"). Kept because the alternative
    (tests count as runtime) would send every test-only fix through the full
    spec lane, which is exactly the cost this lane exists to avoid. Callers that
    must not accept a test-only commit pass `include_tests=True`
    (`_runtime_files_by_extension(..., include_tests=True)`).
    """
    parts = path.replace("\\", "/").split("/")
    if any(p in {"tests", "test", "__tests__", "_test"} for p in parts[:-1]):
        return True
    base = parts[-1]
    return (
        base.startswith("test_")
        or base.endswith("_test.py")
        or ".test." in base
        or ".spec." in base
    )


# Paths whose content decides what RUNS, even though they look like config.
# A "config" trivial commit that weakens CI is the same class of change as
# editing the gate itself, so the trivial lane must not touch them.
_GATE_CONFIG_PATHS = (
    ".github/workflows/",
    ".circleci/",
    ".gitlab-ci.yml",
    "Jenkinsfile",
    "azure-pipelines.yml",
)


def _extensionless_is_executable(project_root: str, rel_path: str) -> bool:
    """True for a file with no extension that is executable in substance.

    Two signals, both cheap and portable: a `#!` shebang (works on Windows) or
    the POSIX execute bit (only trusted off Windows — `os.access(X_OK)` is true
    for almost any existing file there, which would block every trivial commit).
    """
    if os.path.splitext(rel_path)[1]:
        return False
    full = os.path.join(project_root, rel_path)
    try:
        with open(full, "rb") as handle:
            if handle.read(2) == b"#!":
                return True
    except OSError:
        return False
    if os.name != "nt" and os.access(full, os.X_OK):
        return True
    return False


def _runtime_files_by_extension(
    files: list[str], include_tests: bool = False, project_root: str = ""
) -> list[str]:
    """Files whose EXTENSION (or shape) marks them as executable.

    Three tests, in this order:
      1. runtime extension (.py/.js/.sh/…) — the portable axis;
      2. a GATE-CONFIG path (.github/workflows/…) — config, but it decides what
         runs, so "trivial" must not cover it;
      3. an extension-less file with a shebang or the exec bit — a compiled tool
         or a wrapper script has no extension and would otherwise pass as docs.
    """
    hits = []
    for f in files:
        if not include_tests and _is_test_path(f):
            continue
        if any(f.startswith(p) or f == p for p in _GATE_CONFIG_PATHS):
            hits.append(f)
            continue
        if os.path.splitext(f)[1].lower() in _RUNTIME_EXTENSIONS:
            hits.append(f)
            continue
        if project_root and _extensionless_is_executable(project_root, f):
            hits.append(f)
    return hits


def _gate_changed_files(project_root: str) -> list[str]:
    """Files this commit will include (staged, else all dirty)."""
    rc, out, _ = _run(["git", "diff", "--cached", "--name-only"], project_root)
    if rc != 0 or not out.strip():
        rc, out, _ = _run(["git", "diff", "--name-only", "HEAD"], project_root)
    if rc != 0 or not out.strip():
        return []
    return [f.strip() for f in out.strip().splitlines() if f.strip()]


def _bypass_lane_violation(
    project_root: str, trivial_kind: str, quick: bool
) -> tuple[str, list[str]] | None:
    """Return (lane, runtime_files) when a bypass flag is used on runtime code.

    Extracted from commit() so the decision is testable without running a full
    commit (the gate is otherwise inline and needs git staging, verify commands
    and a two-step review to reach).
    """
    hits = _runtime_files_by_extension(
        _gate_changed_files(project_root), project_root=project_root
    )
    if not hits:
        return None
    if trivial_kind:
        return ("trivial", hits)
    if quick:
        return ("quick", hits)
    return None


def _bare_no_verify_runtime_hits(project_root: str) -> list[str]:
    """`--no-verify` 没写理由时，本次改动里碰到的运行时文件。

    2026-12-04 量的漏检：skill 仓库 40 条 `--no-verify` 里 9 条是空理由，
    而 SKILL.md 明写「Every --no-verify usage must carry a reason」——
    声明了但没牙（commit.py:3586 明确写着 bare form remains valid）。

    只拦运行时代码；docs / config / 测试文件保持向后兼容（快道已经覆盖了
    docs-only 的省时需求，没必要让历史自动化脚本为文档改动补理由）。
    判定复用 `_runtime_files_by_extension`，不在这里另写扩展名表 ——
    两份表漂移正是这类门禁反复失效的根因。
    """
    return _runtime_files_by_extension(
        _gate_changed_files(project_root), project_root=project_root
    )


def _check_rule53b_runtime_bypass(project_root: str, quick: bool, no_verify: bool, no_verify_reason: str) -> None:
    """Rule 53b advisory: --quick / --no-verify should not be used for runtime code.

    20/81 commits with Vibe-Commit: quick were business code changes (fix/feat),
    not docs-only. This advisory reminds the agent that bypass flags are for
    docs-only changes, not runtime code.

    Advisory only (no hard gate) — agent may have legitimate emergency scenarios.
    Retro should trace the bypass reason.
    """
    if not (quick or no_verify):
        return

    # Check if staged files contain runtime code
    rc, out, _ = _run(["git", "diff", "--cached", "--name-only"], project_root)
    if rc != 0 or not out.strip():
        # Fallback: check all dirty files
        rc, out, _ = _run(["git", "diff", "--name-only", "HEAD"], project_root)
    if rc != 0 or not out.strip():
        return

    runtime_extensions = {
        ".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java",
        ".rb", ".php", ".c", ".cpp", ".h", ".hpp", ".swift", ".kt",
        ".scala", ".sh", ".bash", ".sql",
    }
    test_dirs = {"tests/", "test/", "__tests__/", "spec/", "_test/"}

    runtime_files = []
    test_files = []
    for f in out.strip().splitlines():
        ext = os.path.splitext(f)[1]
        is_test = any(d in f for d in test_dirs)
        if is_test:
            test_files.append(f)
        elif ext in runtime_extensions:
            runtime_files.append(f)

    if not runtime_files:
        # Only docs / test changes — quick is fine
        return

    flag = "--quick" if quick else "--no-verify"
    print("⚠️  Rule 53b advisory: " + flag + " 不应用于 runtime 代码")
    print(f"   staged 含 {len(runtime_files)} 个 runtime 文件: {', '.join(runtime_files[:5])}")
    if test_files:
        print(f"   ({len(test_files)} 个测试文件: --quick 允许, 但 runtime 部分仍需完整 review)")
    if quick:
        print("   --quick 仅限 docs-only 改动。runtime 代码请用完整 vibe commit 两步流程。")
        print("   如果确实紧急: 用 --no-verify '<reason>' 并在 retro 中追溯")
    if no_verify:
        if not no_verify_reason:
            print("   --no-verify 跳过测试 + runtime 代码 = 极高风险")
            print("   建议: vibe commit --no-verify '<具体原因>' (如 'P1 热修: XX 服务 500')")
        else:
            print(f"   --no-verify reason: {no_verify_reason}")
            print("   请确保 retro 追溯此 bypass 原因 (Rule 54)")
    print("<!-- vibe:commit_rule53b_advisory: runtime_bypass -->")
    print()


def _check_frontend_cache_bump(changed_files: list[str]) -> None:
    """2026-08-09: frontend source changes need index/sw cache bump."""
    frontend_source = [
        f for f in changed_files
        if f.startswith("frontend/") and f.endswith((".js", ".css"))
    ]
    cache_manifest = [
        f for f in changed_files
        if f.endswith(("index.html", "sw.js"))
    ]
    if frontend_source and not cache_manifest:
        print("⚠️  前端 JS/CSS 改动未同时 bump 缓存版本（advisory, Rule frontend-cache-bump）:")
        print("   - index.html 资源版本号（app.js?v=YYYYMMDD / styles.css?v=YYYYMMDD）")
        print("   - sw.js CACHE_NAME 递增，否则浏览器/service worker 继续加载旧前端")
        print("<!-- vibe:commit_frontend_cache_bump: advisory -->")
        print()


def _check_commit_claims_code_anchor(
    project_root: str,
    commit_message: str,
    changed_files: list[str],
) -> None:
    """2026-08-11: backticked symbols in the message must exist in code."""
    if not commit_message or not changed_files:
        return
    symbols = sorted(set(
        re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", commit_message)
    ))
    if not symbols:
        return
    missing = []
    for symbol in symbols:
        found = False
        for filepath in changed_files:
            full = os.path.join(project_root, filepath)
            if not os.path.isfile(full):
                continue
            try:
                with open(full, encoding="utf-8", errors="ignore") as handle:
                    if symbol in handle.read():
                        found = True
                        break
            except OSError:
                continue
        if not found:
            missing.append(symbol)
    if missing:
        print("⚠️  commit message 声称的技术符号未在本次改动代码中找到（advisory, commit-claims-code-anchor）:")
        print("   " + ", ".join(missing))
        print("   自检: grep -n '<symbol>' 本次改动文件；找不到 = 先补代码或改 message，不许带病提交。")
        print("<!-- vibe:commit_claims_code_anchor: missing=" + ",".join(missing) + " -->")
        print()


# Rule 53d: pending review marker for gate bypass tracking.
# When --quick or --no-verify commits succeed, a marker is written so
# vibe next/status can remind the agent to run vibe review later.

def _pending_reviews_path(project_root: str) -> str:
    """Path to the JSON file tracking commits that bypassed review."""
    return os.path.join(project_root, ".agents", ".vibe-pending-reviews.json")


def _write_pending_review_marker(
    project_root: str, commit_hash: str, bypass_type: str, reason: str,
    files: list[str],
) -> None:
    """Append a pending review entry after a --quick / --no-verify commit.

    Also ensures .gitignore covers the marker file.
    """
    import json as _json
    import time as _time
    path = _pending_reviews_path(project_root)
    os.makedirs(os.path.dirname(path), exist_ok=True)

    # Read existing entries
    entries = []
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                entries = _json.load(handle)
        except (OSError, _json.JSONDecodeError):
            entries = []

    entries.append({
        "commit": commit_hash,
        "bypass_type": bypass_type,
        "reason": reason or None,
        "timestamp": _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
        "files": files[:10],  # cap at 10 for brevity
    })

    with open(path, "w", encoding="utf-8") as handle:
        handle.write(_json.dumps(entries, ensure_ascii=False, indent=2))

    # Ensure .gitignore covers the marker
    gitignore = os.path.join(project_root, ".gitignore")
    marker_relpath = ".agents/.vibe-pending-reviews.json"
    existing = ""
    if os.path.exists(gitignore):
        with open(gitignore, "r", encoding="utf-8") as gi:
            existing = gi.read()
    if marker_relpath not in existing.splitlines():
        with open(gitignore, "a", encoding="utf-8") as gi:
            if existing and not existing.endswith("\n"):
                gi.write("\n")
            gi.write(marker_relpath + "\n")


def _get_commit_short_hash(project_root: str) -> str:
    """Get the short hash of the most recent commit."""
    rc, out, _ = _run(["git", "rev-parse", "--short", "HEAD"], project_root)
    if rc == 0 and out.strip():
        return out.strip()
    return "unknown"



def _check_rule28b_mock_only_tests(project_root: str, diff_text: str) -> None:
    """Rule 28b advisory: network behavior changes with only mock tests.

    Complements Rule 28 ("unit tests alone are not sufficient"):
    Rule 28 says "unit tests aren't enough", Rule 28b says "mock tests
    don't prove real behavior". When the diff modifies network request
    code and the corresponding test files only contain mocks, print an
    advisory suggesting at least 1 real network test.
    """
    if not diff_text or diff_text == "(no tracked changes)":
        return
    import re
    # Detect network request code changes
    network_patterns = re.compile(
        r"httpx|requests|aiohttp|urllib|fetch\(|\.get\(|\.post\(|"
        r"_safe_request|session\.|client\.",
        re.IGNORECASE,
    )
    if not network_patterns.search(diff_text):
        return

    # Find test files in the diff
    test_file_re = re.compile(r"^\+\+\+ b/(.*test.*\.py)", re.MULTILINE)
    test_files = test_file_re.findall(diff_text)
    if not test_files:
        return

    # Check if test files contain mock patterns
    mock_re = re.compile(
        r"patch\(|MagicMock|AsyncMock|Mock\(|monkeypatch|mock\.|"
        r"return_value|side_effect",
        re.IGNORECASE,
    )
    has_mock = mock_re.search(diff_text)

    # Check for real network test markers
    real_network_re = re.compile(
        r"integration|real_network|no_mock|live_test|@pytest\.mark\.integration"
        r"|skipif.*network|requests\.get\(|httpx\.Client\(",
        re.IGNORECASE,
    )
    has_real = real_network_re.search(diff_text)

    if has_mock and not has_real:
        print("⚠️  Rule 28b advisory: 网络行为修改但测试全部 mock，"
              "建议补充至少 1 个真实网络测试")
        print("   mock 测试验证的是 mock 数据，不是真实 API 行为")
        print("   标记方式: @pytest.mark.integration 或 skipif 无网络")
        print("<!-- vibe:commit_rule28b_advisory: mock_only_network_tests -->")
        print()


# Rule 53e: context-sensitive advisories triggered by staged file paths.
# Soft constraints become hard constraints when they meet the agent on
# the path the agent must walk (commit gate). Project rules can extend
# these via .agents/rules/ with <!-- vibe:commit-advisory: pattern="..." --> markers.

_RULE53E_DEFAULTS = [
    {
        "name": "runtime-restart",
        "pattern": r"(?:app|src|lib|backend)/.*\.(py|js|ts|jsx|tsx|go|rs|java|rb)$",
        "message": (
            "⚠️  Rule 53e advisory: 修改了 runtime 代码，commit 前请确认:\n"
            "   1. 服务已重启（用守护脚本或手动重启）\n"
            "   2. Smoke test 通过（首页/管理后台/API 入口可达）\n"
            "   跳过可能导致'改完代码但服务跑旧版本'的问题"
        ),
        "marker": "runtime_restart",
    },
    {
        "name": "security-nonmock",
        "pattern": r"(?:safe|auth|security|middleware|ssl|tls|crypt|csrf|xss|sanitize).*\.(py|js|ts)$",
        "message": (
            "⚠️  Rule 53e advisory: 修改了安全相关代码，建议补充至少 1 个非 mock 测试 (Rule 28b)\n"
            "   Mock 测试通过 ≠ 真实行为正确\n"
            "   标记方式: @pytest.mark.integration 或 skipif 无网络"
        ),
        "marker": "security_nonmock",
    },
]


_AC_TOKEN_RE = re.compile(r"\bAC\s?\d+")
_AC_CHECKBOX_RE = re.compile(r"^\s*-\s*\[[ xX]\]\s*\S")
_SPEC_PATH_RE = re.compile(r"^\.agents/specs/([^/]+)\.md$")


def _specs_with_ac_changes(full_diff: str) -> list[str]:
    r"""Spec names whose diff touches an acceptance criterion.

    2026-12-04: measured on 233 spec-touching commits — 139 (59%) changed only
    prose/formatting, yet every one invalidated the evidence and review digests
    (both hash the whole spec). So this must fire on AC lines ONLY: warning on
    every spec edit would send 59% of them through a pointless re-verify.

    Detection strips the diff marker before matching: a REMOVED checkbox line
    arrives as `-- [ ] …` (the file's own `-` plus the diff's `-`), which a
    naive `^[+-]\s*-` pattern misses.
    """
    names: set[str] = set()
    current: str | None = None
    for line in full_diff.splitlines():
        if line.startswith("diff --git "):
            header = line.split(" a/", 1)[-1].split(" b/", 1)[0]
            match = _SPEC_PATH_RE.match(header)
            current = match.group(1) if match else None
            continue
        if not current or not line or line[0] not in "+-":
            continue
        if line.startswith(("+++", "---")):
            continue
        payload = line[1:]
        if _AC_TOKEN_RE.search(payload) or _AC_CHECKBOX_RE.match(payload):
            names.add(current)
    return sorted(names)


def _warn_spec_ac_changes(
    project_root: str, full_diff: str, files: list[str] | None = None
) -> None:
    r"""一次说清改 AC 的代价，并指出「你是不是把标准改低了」。

    2026-12-04 首版：只从 diff 文本判断「AC 行变了」，提示 evidence/review 会失效。
    2026-12-05 合并：gate-kit 复盘（POSTMORTEM-20261205-toothless-checks 的 D 类）
    显示真实失败模式是「判据过不了 → 改判据描述 → 报告变绿」，而首版对此只说成本、
    不说性质。同时首版的文本检测有两处不准：

      · 漏：AC 写法不带 `AC\d` 也不是 checkbox 时，改了也检测不到；
      · 多：正文里顺带提到 `AC3` 的散文行也会命中。

    所以名字来源改成两路并集 —— diff 文本（覆盖「还没有 evidence」的情形）
    ∪ 真实摘要失配（`_spec_ac_drift_candidates`，覆盖「改了但写法不像 AC」）。
    输出仍是一段，按 spec 分三种情形，避免同一件事打两遍：

      drifted   → 判据改了、evidence 还是旧的：要人回答 a 需求变了 / b 标准改低了
      declared  → 随同提交 `<spec>-amendments.md`：这是显式声明，只提醒重记 evidence
      其余      → 沿用首版：告知 evidence/review 会失效及补救动作
    """
    names = set(_specs_with_ac_changes(full_diff))
    staged = files if files is not None else _staged_files(project_root)
    drifted = dict(_spec_ac_drift_candidates(project_root, staged))
    names |= set(drifted)
    if not names:
        return
    ordered = sorted(names)
    print()
    print("⚠️  本次改动了验收标准（AC 行）：" + "、".join(ordered))
    for name in ordered:
        stale = drifted.get(name)
        if stale:
            print(f"   · spec {name}: evidence 仍是旧的，摘要与当前 spec 对不上")
            for line in _spec_ac_drift_lines(project_root, name, stale):
                print(f"     {line}")
            print(f"     <!-- vibe:spec_ac_drift: {name} -->")
        elif f".agents/specs/{name}-amendments.md" in {
            (f[2:] if f.startswith("./") else f) for f in staged
        }:
            print(f"   · spec {name}: 已随同提交 amendment 记录（相当于声明需求变更）")
            print("     记得重记 evidence —— 否则推进到 review 仍会要求重跑 verify。")
        else:
            print("   evidence 与 review 都绑定判据摘要，改了 AC 它们就失效：")
            print("   · 提交本身可以通过（这里只查 review-summary）")
            print("   · 但推进到 review 时会要求按当前规格重跑 verify，并重做评审")
            print("   若这是有意改判据：提交后先 `vibe verify` 补证据，再推进；只改措辞请避免动 AC 行。")
    print("<!-- vibe:commit_spec_ac_changed: " + ",".join(ordered) + " -->")
    print()


def _check_rule53e_path_advisories(project_root: str) -> None:
    """Rule 53e: trigger context-sensitive advisories based on staged file paths.

    Built-in rules: runtime code -> restart reminder, security code ->
    non-mock test reminder. Projects can extend via .agents/rules/ files
    with <!-- vibe:commit-advisory: pattern="glob" message="..." --> markers.
    """
    import re as _re

    # Get staged files
    rc, out, _ = _run(["git", "diff", "--cached", "--name-only"], project_root)
    if rc != 0 or not out.strip():
        return
    staged_files = [f.strip() for f in out.strip().splitlines() if f.strip()]
    if not staged_files:
        return

    # Load project-level commit-advisory rules from .agents/rules/
    project_rules = _load_project_commit_advisories(project_root)
    all_rules = _RULE53E_DEFAULTS + project_rules

    fired = set()
    for rule in all_rules:
        pattern = rule.get("pattern", "")
        if not pattern:
            continue
        try:
            regex = _re.compile(pattern, _re.IGNORECASE)
        except _re.error:
            continue
        matching = [f for f in staged_files if regex.search(f)]
        if matching:
            marker = rule.get("marker", rule.get("name", ""))
            if marker in fired:
                continue  # Already fired this advisory
            fired.add(marker)
            print(rule.get("message", ""))
            print(f"   匹配文件: {', '.join(matching[:3])}" +
                  (f" +{len(matching)-3}" if len(matching) > 3 else ""))
            print(f"<!-- vibe:commit_rule53e_advisory: {marker} -->")
            print()


def _load_project_commit_advisories(project_root: str) -> list[dict]:
    """Load project-level commit advisory rules from .agents/rules/ files.

    Format: <!-- vibe:commit-advisory: pattern="regex" message="text" -->
    """
    import re as _re
    rules_dir = os.path.join(project_root, ".agents", "rules")
    if not os.path.isdir(rules_dir):
        return []

    advisory_re = _re.compile(
        r'<!--\s*vibe:commit-advisory:\s*pattern="([^"]+)"\s+message="([^"]+)"\s*-->',
        _re.DOTALL,
    )
    project_rules = []
    for root_dir, _, files in os.walk(rules_dir):
        if "archive" in root_dir:
            continue
        for f in files:
            if not f.endswith(".md"):
                continue
            fpath = os.path.join(root_dir, f)
            try:
                with open(fpath, encoding="utf-8") as handle:
                    text = handle.read()
            except OSError:
                continue
            for m in advisory_re.finditer(text):
                project_rules.append({
                    "name": f"project-{f}-{len(project_rules)}",
                    "pattern": m.group(1),
                    "message": m.group(2).replace("\\n", "\n"),
                    "marker": f"project-{f}-{len(project_rules)}",
                })
    return project_rules

def _run(
    argv: list[str],
    cwd: str,
    timeout: float | None = None,
) -> tuple[int, str, str]:
    """Run argv in cwd; return (exit_code, stdout, stderr).

    When `timeout` is set the child runs in its own process group so a
    hang can be reaped *with its descendants*. Without the group kill, a
    timed-out pytest/sh leaves children behind that keep holding ports,
    temp dirs and CPU — the orphan cascade that makes every later commit
    hang too.

    On timeout this raises `subprocess.TimeoutExpired` rather than
    returning an exit code, so callers must handle it *before* any
    generic `except Exception` fail-open path. (TimeoutExpired is an
    Exception subclass: a bare `except Exception` would silently turn a
    hang into a pass, which is worse than hanging.)
    """
    # `timeout=inf` is the documented opt-out (verify_timeout_seconds: 0).
    # select/poll cannot take an infinite float, so route it to the
    # unbounded path instead of letting OverflowError escape.
    if timeout is None or timeout == float("inf"):
        completed = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
        )
        return completed.returncode, completed.stdout, completed.stderr

    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,  # own process group → killpg reaches children
    )
    try:
        # 心跳（2026-11-27，spec feat-unified-runner-tool-layer）：
        # verify 子进程在 `communicate()` 期间**零输出**，长跑时界面看着像卡死
        # （用户两次质问「退出了为什么还在跑」）。这里只**增加可见性**，
        # 不改返回值、不改超时语义、不改判据 —— 心跳写 stderr，30s 一行。
        import threading as _threading
        _beat_stop = _threading.Event()
        _beat_start = _time_mod.monotonic()

        def _beat() -> None:
            while not _beat_stop.wait(_verify_heartbeat_seconds()):
                _elapsed = int(_time_mod.monotonic() - _beat_start)
                try:
                    print(
                        f"    … verify 仍在运行 {_elapsed}s（{argv[0] if argv else ''}）",
                        file=sys.stderr,
                        flush=True,
                    )
                except Exception:
                    return

        _beat_thread = _threading.Thread(target=_beat, daemon=True)
        _beat_thread.start()
        try:
            out, err = proc.communicate(timeout=timeout)
        finally:
            _beat_stop.set()
    except subprocess.TimeoutExpired as exc:
        _kill_process_group(proc)
        try:
            partial_out, partial_err = proc.communicate(timeout=5)
        except Exception:
            partial_out, partial_err = "", ""
        exc.stdout = partial_out or exc.output
        exc.stderr = partial_err
        raise
    return proc.returncode, out, err


def _run_git_commit(
    argv: list[str],
    cwd: str,
    env: dict[str, str],
    *,
    editmsg_path: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the final `git commit` and never hide a hook's refusal reason.

    2026-10-15: a failing project pre-commit hook previously surfaced only
    as a bare non-zero exit code in some wrappers. Capture the child output,
    echo it back, and leave a one-line reproduction command on failure.

    2026-10-22: the skill's own failure diagnostic used to go to stderr only.
    A real project (391-file merge, pre-commit hook that exits non-zero with
    no output) read the captured output as a *silent* failure: every gate
    line printed ✅ and the last visible line was "转交 git commit", yet the
    command returned 1 and nothing landed. Two mechanisms conspired:
      - tools that capture stdout only never saw the stderr diagnostic;
      - with merged streams, Python's block-buffered stdout put every gate
        line AFTER the unbuffered stderr, so the failure reason landed at
        the *top* of an 800-line dump — the one place nobody re-reads.
    Flush stdout before the child runs so the gate lines stay ahead of any
    hook output, and print the skill's own diagnostic to stdout so it is
    always captured and always in order. Also say explicitly when `git
    commit` produced no output at all — a silent non-zero hook is itself a
    smell, not a normal refusal.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    completed = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    if completed.stderr:
        print(
            completed.stderr,
            end="" if completed.stderr.endswith("\n") else "\n",
            file=sys.stderr,
        )
    if completed.returncode != 0:
        hint_path = editmsg_path or _resolve_commit_editmsg_path(cwd)
        had_output = bool(completed.stdout.strip() or completed.stderr.strip())
        print(
            f"🔴 git commit 被 hook / 环境拒绝 (exit {completed.returncode})。",
        )
        print(f"   argv: {' '.join(argv)}")
        if had_output:
            print("   hook 原始输出已在上方。若未看到原因，直接复跑：")
        else:
            print(
                "   ⚠️  git commit 没有任何输出 —— hook 静默退出非 0，或被信号终止。"
            )
            print("       正常 hook 会打印原因；静默失败本身就是异常。直接复跑看原始行为：")
        print(f"   git commit -F {hint_path}")
        if _read_review_marker(cwd) is not None:
            print(
                "   step-1 marker 已保留：修好 hook / review-summary 后直接重跑 step 2，"
                "不需要再跑 step 1。"
            )
        sys.stdout.flush()
    return completed


def _kill_process_group(proc: subprocess.Popen) -> None:
    """SIGTERM then SIGKILL the child's whole process group."""
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pgid = None
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if pgid is not None:
            try:
                os.killpg(pgid, sig)
            except OSError:
                pass
        else:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            continue


# Default ceiling for a single verify command. Chosen to sit well above
# any healthy suite while still failing long before a human gives up and
# kills the terminal (which is what leaves orphans behind).
DEFAULT_VERIFY_TIMEOUT_SECONDS = 900


def _verify_heartbeat_seconds() -> float:
    """心跳间隔（秒）。默认 30；`VIBE_VERIFY_HEARTBEAT_SECONDS` 可覆盖（测试/排障用）。"""
    raw = os.environ.get("VIBE_VERIFY_HEARTBEAT_SECONDS")
    try:
        v = float(raw) if raw is not None else 30.0
    except (TypeError, ValueError):
        return 30.0
    return v if v > 0 else 30.0


def _resolve_verify_timeout(workflow: dict) -> float:
    """Resolve the per-command verify timeout from workflow.json.

    Precedence: `commands.verify_timeout_seconds` (int/float) ->
    `commands.verify_timeout_seconds: 0` disables the bound ->
    DEFAULT_VERIFY_TIMEOUT_SECONDS.
    """
    cmds = workflow.get("commands") or {}
    raw = cmds.get("verify_timeout_seconds")
    if raw is None:
        return float(DEFAULT_VERIFY_TIMEOUT_SECONDS)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return float(DEFAULT_VERIFY_TIMEOUT_SECONDS)
    if value <= 0:
        # Explicit opt-out (documented escape hatch for genuinely long suites).
        return float("inf")
    return value


def _extract_changed_files_from_stat(stat: str) -> list[str]:
    """Extract file paths from git diff --stat output.

    Git truncates long paths in --stat output (default terminal-width,
    typically 80 columns), inserting a leading `...` or `.../`. The
    truncated form breaks basename matching in the Rule 53 review gate
    because `os.path.basename('...path/to/file.md')` returns the literal
    string with `...` still attached — the review-summary entry won't
    match and the gate reports false-missing files.

    2026-07-12b retro: 27 untracked reports (paths >60 chars) tripped
    this gate and forced the agent to use --no-verify.

    Detection: any line whose first column starts with `...` is a
    truncation marker. In that case the function returns the raw
    `git diff --numstat` form (which never truncates) so the gate can
    match real full paths against the review-summary entries.

    Short-path commits keep the existing basename-friendly behaviour.
    """
    files = []
    truncated = False
    for line in stat.splitlines():
        line = line.strip()
        if not line or '|' not in line:
            continue
        parts = line.rsplit('|', 1)
        if len(parts) == 2:
            filepath = parts[0].strip()
            if filepath:
                files.append(_decode_git_path(filepath))
                # Truncated paths: leading `...` or `.../` after stripping.
                # os.path.basename on e.g. "...reports/foo.md" still
                # returns "...reports/foo.md" because git inlines parent
                # directories into the basename.
                first_token = filepath.split(" ", 1)[0]
                if first_token.startswith("..."):
                    truncated = True
    if truncated:
        return []  # signal to caller: re-run via _numstat path
    return files


def _decode_git_path(path: str) -> str:
    """Decode git's C-style quoted path escapes (\\NNN octal bytes).

    git prints non-ASCII paths as e.g. "docs/\\344\\270\\273...md"
    (surrounding quotes + octal UTF-8 byte escapes). Decode them so
    review-summary matching sees the real Unicode filename.
    """
    if not (path.startswith('"') and path.endswith('"')):
        return path
    raw = path[1:-1]
    decoded = re.sub(
        r"\\(\d{3})",
        lambda m: chr(int(m.group(1), 8)),
        raw,
    )
    try:
        return decoded.encode("latin-1").decode("utf-8")
    except (UnicodeDecodeError, UnicodeEncodeError):
        return path


# 2026-12-03: measured over 300 commits on a mature project — median diff 244
# lines, but 22% exceed 1,000 and the tail reaches 20,130. Printing is the right
# thing for the median; for the tail it is ~40-120 KB of stdout per commit.
# Never truncate silently: above the limit we print a per-file summary and say
# where the full text lives (the review material still carries all of it).
_DIFF_PRINT_LIMIT = 400


def _summarize_diff(full_diff: str) -> tuple[list[tuple[str, int, int]], int]:
    """(path, added, removed) per file, plus total printed lines."""
    rows: list[tuple[str, int, int]] = []
    current = None
    added = removed = 0
    for line in full_diff.splitlines():
        if line.startswith("diff --git "):
            if current is not None:
                rows.append((current, added, removed))
            parts = line.split(" b/", 1)
            current = parts[1] if len(parts) == 2 else line
            added = removed = 0
        elif line.startswith("+++") or line.startswith("---"):
            continue
        elif line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    if current is not None:
        rows.append((current, added, removed))
    return rows, len(full_diff.splitlines())


def _print_diff_for_review(full_diff: str, show_all: bool = False) -> bool:
    """Print the diff, folding above the limit. Returns True when folded.

    The marker that follows must tell the truth: `diff_shown` means the agent
    saw everything; a folded render must not claim that.
    """
    rows, total = _summarize_diff(full_diff)
    if show_all or total <= _DIFF_PRINT_LIMIT:
        print("📝 完整 diff:")
        print(full_diff)
        print()
        return False
    print(f"📝 diff 摘要（{total} 行 > {_DIFF_PRINT_LIMIT}，已折叠）:")
    for path, added, removed in rows:
        print(f"   {path}  +{added} -{removed}")
    print("   ⚠️  上面不是完整内容：完整 diff 用 `vibe commit --full-diff` 或 `git diff --cached`。")
    print("      独立评审那一轮读的是材料文件，那里包含全文。")
    print()
    return True


def _git_diff_full(project_root: str, staged_only: bool = False) -> str:
    """Return full `git diff` so the Agent can review actual code
    changes, not just file names and line counts.

    staged_only=True returns `git diff --cached` — only what is
    staged for this commit. Used when --paths or --staged mode
    scopes the commit to a subset of dirty files, so the review
    only shows what will actually land (not every dirty file).

    staged_only=False returns `git diff HEAD` — the working-tree-
    wide view (legacy default for the simple single-commit case).

    Rule 53 requires the Agent to inspect diff content for
    unintended modifications, scope creep, or regressions.
    """
    if staged_only:
        rc, out, err = _run(
            ["git", "diff", "--cached"], project_root
        )
    else:
        rc, out, err = _run(
            ["git", "diff", "HEAD"], project_root
        )
    if rc != 0:
        # No commits yet — root-commit case. Fall back to diff of
        # the index so staged content is visible to review (Rule 53)
        # and to the Rule 64 async-session gate.
        rc, out, err = _run(["git", "diff", "--cached"], project_root)
    if rc != 0:
        # Last resort: working tree diff (will miss staged content).
        rc, out, err = _run(["git", "diff"], project_root)
    if rc != 0:
        return f"(git diff failed: {err.strip()})"
    return out.rstrip() or "(no tracked changes)"


def _git_diff_stat(project_root: str, staged_only: bool = False) -> str:
    """Return `git diff --stat` summary for quick overview.

    staged_only=True returns `git diff --stat --cached` — the
    commit-scoped view, what would actually land in the next
    commit. Used by the R53 missing_file_review gate so the
    review-summary only has to mention files in THIS commit, not
    every dirty file in the working tree (otherwise
    "vibe commit --paths" / "--staged" granularity flow breaks:
    the gate would force the agent to list untracked dirty
    files that are NOT part of this commit).

    staged_only=False returns `git diff --stat HEAD` — the
    working-tree-wide view, useful as a "what's dirty" overview
    before the commit lands.
    """
    if staged_only:
        rc, out, err = _run(
            ["git", "diff", "--stat", "--cached"], project_root
        )
        if rc != 0:
            rc, out, err = _run(["git", "diff", "--stat"], project_root)
    else:
        rc, out, err = _run(
            ["git", "diff", "--stat", "HEAD"], project_root
        )
        if rc != 0:
            rc, out, err = _run(["git", "diff", "--stat"], project_root)
    if rc != 0:
        return f"(git diff failed: {err.strip()})"
    return out.rstrip() or "(no tracked changes)"


def _has_staged_changes(project_root: str) -> bool:
    """True when there is at least one staged change in the index.

    Used by commit() to decide whether to skip `git add -A` so the
    agent's explicit `git add <paths>` choices are respected (the
    one-commit-per-logical-unit workflow). When something is staged,
    `vibe commit` only commits what is staged; otherwise it falls back
    to the legacy `git add -A` behaviour.
    """
    rc, out, _ = _run(["git", "diff", "--cached", "--name-only"], project_root)
    if rc != 0:
        return False
    return bool(out.strip())


def _staged_files(project_root: str) -> list[str]:
    """Return list of file paths that are currently staged in the index.

    Used by commit() to auto-detect which files are about to be
    committed so the verify command can be scoped to only those
    files (the commit-scoped verify pattern) instead of running
    the full test suite.
    """
    rc, out, _ = _run(["git", "diff", "--cached", "--name-only"], project_root)
    if rc != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


_SPEC_FILE_RE = re.compile(r"^(?:\./)?\.agents/specs/([^/]+)\.md$")


def _spec_ac_drift_candidates(project_root: str, files: list[str]) -> list[tuple[str, list[str]]]:
    """判据段被改、evidence 却还是旧的 —— 返回 [(spec_name, [stale evidence 文件名])]。

    2026-12-05，来自 gate-kit 复盘 `POSTMORTEM-20261205-toothless-checks` 的 D 类形态：
    r3 / r6 两次都是同一个动作 —— 判据过不了，就去改判据描述，于是报告变绿。

    `common.spec_ac_digest` + `common.stale_evidence_files` 早就能算出这个变化，
    但全仓唯一调用点是 `spec_amend.py`（只挂在 `vibe amend` 上）。直接编辑
    `.agents/specs/<name>.md` 不经过它 —— 算得出来，没人调用，静默通过。

    这里没有新建任何判定逻辑：摘要算法、过期判断、`<name>-amendments.md` 的
    文件约定都是现成的，只是换了个触发点（提交时）。两个条件同时成立才报：

      1. 本次提交动了该 spec 的**判据段**（否则 stale 为空）；
      2. 该 spec 没有随同提交 amendment 记录。

    advisory，不阻断。需求真变了是合法的，只有人知道是哪一种。

    **覆盖边界（写在代码里，免得以后被当成全能门禁）**：只看 spec 侧。
    只改判据脚本（`ac_checks.sh` 里的标题、断言）而不动 spec 不会触发 ——
    摘要只哈希 spec 的目标/验收标准/涉及范围三段。要覆盖那一侧得把脚本也纳入
    摘要，会让全部历史 evidence 一次性失效，代价不成比例。
    """
    staged = {(f[2:] if f.startswith("./") else f) for f in files}
    found: list[tuple[str, list[str]]] = []
    for rel in sorted(staged):
        match = _SPEC_FILE_RE.match(rel)
        if not match:
            continue
        spec_name = match.group(1)
        if spec_name.endswith("-amendments"):
            continue
        # 有随同的 amendment 记录 = 明确声明「需求变了」，不再提示
        if f".agents/specs/{spec_name}-amendments.md" in staged:
            continue
        try:
            stale = stale_evidence_files(project_root, spec_name)
        except Exception:  # noqa: BLE001 - advisory 绝不能因为读文件失败挡住提交
            continue
        if stale:
            found.append((spec_name, stale))
    return found


def _spec_ac_drift_lines(project_root: str, spec_name: str, stale: list[str]) -> list[str]:
    """把一条漂移候选格式化成给人看的几行（commit 与 preflight 共用）。"""
    return (
        [f"· 过期 evidence: .agents/evidence/{spec_name}/{fn}" for fn in stale[:5]]
        + (["· … 还有 %d 个" % (len(stale) - 5)] if len(stale) > 5 else [])
        + [
            "只有你知道属于哪种情况：",
            f"  a) 需求真变了 → `vibe amend {project_root} {spec_name} "
            "-m \"<变更理由>\"` 留变更记录，再重记 evidence",
            "  b) 判据过不了、把标准改低了 → 这不是修复：改回判据，或补实现",
            "覆盖边界：只看 spec 侧；只改 ac_checks.sh 不改 spec 不会触发"
            "（摘要只哈希 目标/验收标准/涉及范围 三段）。",
        ]
    )


def _all_changed_are_governance(project_root: str, changed_files: list[str]) -> bool:
    """True when every changed file is a governance file.

    Used by commit gate to decide whether to skip the per-file
    line-ref requirement (missing_line_refs gate). Production code
    commits (.py/.sh/.js etc.) still get full gate treatment.
    """
    if not changed_files:
        return False
    return all(_is_governance_file(f) for f in changed_files)



def _has_staged_or_unstaged_changes(project_root: str) -> bool:
    """True when there is something to commit (staged, unstaged, or new)."""
    rc, out, _ = _run(["git", "status", "--porcelain"], project_root)
    if rc != 0:
        return False
    return bool(out.strip())


def _list_untracked(project_root: str) -> list[str]:
    rc, out, _ = _run(
        ["git", "ls-files", "--others", "--exclude-standard"], project_root
    )
    if rc != 0:
        return []
    return [line for line in out.splitlines() if line.strip()]


def _print_expected_file_list(project_root: str) -> None:
    """Pre-print the file list that the next commit will include.

    Acts as a prevention signal for R53 missing_file_review gate: the
    existing gate catches omission AFTER commit (exit 8 retry). Printing
    the list before review-summary writing lets the agent cover all files
    in one shot. Only emits when there ARE untracked files about to be
    auto-staged; otherwise stays silent (no noise for the common case).
    2026-07-11 candidate 1 (commit expected-file-list pre-print).
    """
    untracked = _list_untracked(project_root)
    if not untracked:
        return
    staged = _staged_files(project_root)
    print()
    print("📋 本次 commit 预期文件清单 (Step 1 锚点 — 写 review-summary 时覆盖):")
    if staged:
        print(f"   已 stage ({len(staged)}):")
        for path in staged[:15]:
            print(f"     - {path}")
        if len(staged) > 15:
            print(f"     ... 还有 {len(staged) - 15} 个")
    print(f"   待自动 stage (untracked, {len(untracked)}):")
    for path in untracked[:15]:
        print(f"     - {path}")
    if len(untracked) > 15:
        print(f"     ... 还有 {len(untracked) - 15} 个")
    print("   (Review 时确认无意外文件; 用 `vibe commit --paths <csv>` 可精细拆分)")
    print("<!-- vibe:commit_expected_files: staged="
          f"{len(staged)} untracked={len(untracked)} -->")


def _print_review_summary_template(project_root: str) -> None:
    """Print a copy-pasteable review-summary template at step 1.

    2026-09-21: previously only the untracked-file pre-print existed, and
    only when no --paths/--staged was used. The missing_file_review gate
    (exit 8) then fired at step 2, forcing the agent to rewrite the whole
    summary. Printing the exact required shape (one part per staged file,
    each carrying a line reference) at step 1 lets the agent write it
    correctly the first time.
    """
    staged = _staged_files(project_root)
    if not staged:
        return
    # Rule 53: governance files are exempt from the per-file gate.
    reviewable = [f for f in staged if not _is_governance_file(f)]
    if not reviewable:
        return
    print()
    print("\U0001f4cb Step 2 review-summary 模板 (逐文件审查结论 — 复制后填入实际观察):")
    print(f"   必须覆盖全部 {len(reviewable)} 个非治理变更文件；每个 part 用换行分隔，")
    print("   格式为 `<文件名>: L<行号> <你在 diff 里实际观察到的内容>`。")
    for path in reviewable[:20]:
        print(f"     {os.path.basename(path)}: L<n> <conclusion>")
    if len(reviewable) > 20:
        print(f"     ... 还有 {len(reviewable) - 20} 个文件")
    print("<!-- vibe:commit_review_template: "
          f"files={len(reviewable)} -->")


def _changed_files_for_plan_refresh(project_root: str, staged_only: bool, paths: list[str] | None) -> list[str]:
    """Detect changed .agents/specs/*.md files and return spec names.

    Used by commit() step 2.6 to auto-refresh plan digests before the
    commit lands. Returns a list of spec names (stems) whose spec
    files are in the current change set.
    """
    # Determine which files are about to be committed
    if paths:
        candidate_files = paths
    elif staged_only:
        rc, out, _ = _run(["git", "diff", "--cached", "--name-only"], project_root)
        candidate_files = out.splitlines() if rc == 0 else []
    else:
        rc, out, _ = _run(["git", "status", "--porcelain"], project_root)
        candidate_files = []
        if rc == 0:
            for line in out.splitlines():
                if len(line) > 3 and line[2] == " ":
                    candidate_files.append(line[3:].strip())
    # Filter to spec files
    spec_names = []
    for fpath in candidate_files:
        if fpath.startswith(".agents/specs/") and fpath.endswith(".md"):
            # Skip amendment log files (e.g., spec-name-amendments.md)
            basename = os.path.basename(fpath)
            if not basename.endswith("-amendments.md"):
                spec_names.append(os.path.splitext(basename)[0])
    return spec_names

def _changed_file_paths(project_root: str, staged_only: bool, paths: list[str] | None) -> list[str]:
    """Return raw file paths in the current change set (unfiltered).

    Used by commit() step 2.7 to detect project guidance file changes.
    Unlike _changed_files_for_plan_refresh which returns spec names,
    this returns the original file paths."""
    if paths:
        return list(paths)
    if staged_only:
        rc, out, _ = _run(["git", "diff", "--cached", "--name-only"], project_root)
        return out.splitlines() if rc == 0 else []
    rc, out, _ = _run(["git", "status", "--porcelain"], project_root)
    if rc != 0:
        return []
    result = []
    for line in out.splitlines():
        if len(line) > 3 and line[2] == " ":
            result.append(line[3:].strip())
    return result


def _is_git_repo(project_root: str) -> bool:
    rc, _, _ = _run(["git", "rev-parse", "--git-dir"], project_root)
    return rc == 0


def _resolve_commit_editmsg_path(project_root: str) -> str:
    """Resolve COMMIT_EDITMSG through git for subdir/worktree repos.

    Hard-coding project_root/.git/COMMIT_EDITMSG breaks when project_root
    is a subdirectory of the git repo (the real .git lives in a parent).
    """
    try:
        import subprocess as _sp
        result = _sp.run(
            ["git", "-C", project_root, "rev-parse", "--git-path", "COMMIT_EDITMSG"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            git_path = result.stdout.strip()
            if os.path.isabs(git_path):
                return git_path
            return os.path.normpath(os.path.join(project_root, git_path))
    except (OSError, subprocess.TimeoutExpired):
        pass
    return os.path.join(project_root, ".git", "COMMIT_EDITMSG")


def _reset_stale_editmsg(project_root: str) -> None:
    """2026-11-17 (S5): clear a leftover COMMIT_EDITMSG at the start of a run.

    Why: when step 2 is rejected (e.g. review-summary format), COMMIT_EDITMSG
    still holds the PREVIOUS commit's message. The documented recovery path
    ``git commit -F .git/COMMIT_EDITMSG`` then silently commits that stale
    message — gate-kit ended up with two commits sharing one message
    (``137ae16`` / ``a325259``) while their contents differed, which breaks
    ``git log --grep`` and audit trails.

    An EMPTY message file makes git abort with "Aborting commit due to empty
    commit message." (verified 2026-11-17). A comment-only placeholder does
    NOT work — git commits it as a normal message. So truncate to empty and
    keep the old content in ``<editmsg>.prev`` for one-level recovery.

    Non-critical: step 2 rewrites the file with the full message before
    calling ``git commit -F``.
    """
    path = _resolve_commit_editmsg_path(project_root)
    try:
        if not os.path.exists(path):
            return
        with open(path, "rb") as handle:
            existing = handle.read()
        if not existing.strip():
            return
        with open(path + ".prev", "wb") as handle:
            handle.write(existing)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("")
    except OSError:
        pass


def _force_add_ignored_agents_files(project_root: str) -> None:
    """Auto git-add -f any .agents/ files that are modified but gitignored.

    Prevents the failure mode where agent modifies .agents/ files
    (retro status, candidate archives, etc.) but git add -A silently
    skips them because .gitignore blocks the directory.
    """
    # Find .agents/ files that are modified/created but ignored
    rc, out, _ = _run(["git", "status", "--porcelain"], project_root)
    if rc != 0:
        return
    ignored_agents = []
    for line in out.splitlines():
        if not line.strip() or len(line) < 4:
            continue
        fpath = line[3:].strip()
        if not fpath.startswith(".agents/"):
            continue
        # Check if this file is gitignored
        rc2, _, _ = _run(["git", "check-ignore", fpath], project_root)
        if rc2 == 0:  # Exit 0 = IS ignored
            ignored_agents.append(fpath)
    if ignored_agents:
        _run(["git", "add", "-f", "--"] + ignored_agents, project_root)
        print(f"   📦 自动 force-add {len(ignored_agents)} 个被 gitignore 的 .agents/ 文件")

def commit(
    project_root: str,
    commit_argv: list[str],
    staged_only: bool = False,
    paths: list[str] | None = None,
    full_verify: bool = False,
    reviewed: bool = False,
    no_verify: bool = False,
    quick: bool = False,
    trivial_kind: str = "",
    review_summary: str = "",
    no_async_gate: bool = False,
    no_spec_reason: str = "",
    print_full_diff: bool = False,
) -> int:
    """Run Rule 53 gate, then hand off to `git commit` if all clear.

    Returns the exit code of `git commit` on success, or a non-zero
    code on any gate failure (1 for missing git, 2 for no changes,
    3 for verify failure, 4 for no verify command configured).
    """
    project_root = os.path.abspath(project_root)

    if not _is_git_repo(project_root):
        print("❌ 当前项目不是 git 仓库（Rule 34 要求先初始化 git）")
        print("   运行 `git init` 初始化后再使用 `vibe commit`。")
        return 1

    if not _has_staged_or_unstaged_changes(project_root):
        print("❌ 没有可提交的改动（git status 干净）")
        return 2

    # Rule 66: Session-state check at mutating command entry.
    # Advisory only — does not block commit, but ensures the agent
    # sees the hint even when it skips `vibe next`.
    from project_status import _check_session_state
    _check_session_state(project_root, threshold_minutes=5)

    # Stage selection logic (priority order):
    # 1. --paths <csv>: stage only those paths, then commit. Most
    #    explicit; useful when the agent knows exactly which files
    #    belong to this logical unit.
    # 2. --staged: do not auto-stage anything; commit only what is
    #    already staged. The agent pre-stages via `git add <paths>`.
    # 3. Auto: if anything is already staged, respect it (the agent
    #    is signalling granularity intent); otherwise `git add -A`
    #    as the legacy default for the simple single-commit case.
    #
    # 2026-10-08 (S4): capture whether the commit's file set was
    # declared by the agent BEFORE step 0 stages anything. When it was
    # (--paths / --staged / pre-existing index), the auto-refresh steps
    # below must not widen the commit beyond that declaration; otherwise
    # a 3-file commit silently becomes a 200-file commit and the review
    # gate no longer covers what actually lands. This flag must be read
    # here, not later, because the auto branch turns the whole worktree
    # into staged changes and would then look "scoped" too.
    _marker_scope = _read_marker_scope(project_root)
    if paths or staged_only:
        _scope_declared = True
    elif _marker_scope == "declared":
        _scope_declared = True
    elif _marker_scope == "full":
        _scope_declared = False
    else:
        _scope_declared = _has_staged_changes(project_root)
    if paths:
        # Reset any prior staging so the explicit paths list is the
        # sole thing in the index. Without this, prior `git add -A`
        # from a previous vibe commit would bleed into this one.
        _run(["git", "reset", "HEAD"], project_root)
        _run(["git", "add", "--"] + paths, project_root)
        _force_add_ignored_agents_files(project_root)
        print(f"ℹ️  --paths: 只 stage 了 {len(paths)} 个路径。")
    elif staged_only:
        # Honour whatever the agent already staged; do NOT auto-add.
        print("ℹ️  --staged: 只 commit 已 staged 改动，不自动 add。")
    else:
        staged = _has_staged_changes(project_root)
        if not staged:
            _run(["git", "add", "-A"], project_root)
            _force_add_ignored_agents_files(project_root)
        else:
            print("ℹ️  worktree 已有 staged 改动；只 commit 已 staged 内容（精细拆分模式）。")
            print("   如要 commit 全部 dirty 改动，先 `git reset HEAD` 撤回 staged，再用 `vibe commit`。")

    # 2026-12-04 (G-14): `$var` 紧跟非 ASCII 字符会被 bash 解析成 `var\xEF`
    # 这类非法变量名（实测 bash 3.2.57），脚本于是输出非法 UTF-8。危害不在
    # 脚本本身，而在下游：evidence 录制解码抛 UnicodeDecodeError → verify 被
    # 记成 failed → 评审判证据假绿（第 4 组复盘里多花了一整轮）。
    # 位置在 staging 之后、diff 展示之前：既能看到本次改的文件，又不让注定
    # 失败的提交跑完整个评审。
    try:
        import check_shell_var_brace as _g14

        # 棘轮：只拦本次新增/修改行。实测真实项目里已有 72 处历史写法散在
        # 32 个文件，全量阻塞会迫使「改一行注释也得重写整个文件」。
        _g14_added = _g14.added_lines_in_diff(project_root)
        _g14_hits = _g14.scan_files(
            [os.path.join(project_root, f) for f in _gate_changed_files(project_root)],
            only_lines={os.path.join(project_root, k): v for k, v in _g14_added.items()},
        )
    except Exception:  # noqa: BLE001 — 检查器自身出错不得阻断提交
        _g14_hits = []
    if _g14_hits:
        print(_g14.format_findings(_g14_hits))
        print("<!-- vibe:commit_shell_var_brace: blocked -->")
        return 14

    # 2026-11-14: no-spec commit gate (Rule 53 extension). Every commit
    # passes through vibe commit (R53 blocks raw git commit), so this is
    # the one choke point a flow-bypassing agent cannot skip. Business
    # code with no in-progress spec means spec-ready validation, plan and
    # Rule 71 eval never ran — the workflow was bypassed entirely. The
    # old trailer check for this was advisory (ℹ️) and proven ignorable;
    # this blocks, with an explicit auditable exemption (--no-spec-reason
    # → No-Spec-Reason trailer). Positioned BEFORE the diff display so a
    # doomed commit fails fast instead of after a full review round.
    # 2026-12-03 (S1 trivial lane) — both bypass flags now carry a HARD runtime
    # check instead of an advisory. Two measured reasons:
    #   · 20/81 commits using `--quick` were business code (see the docstring of
    #     _check_rule53b_runtime_bypass) — the advisory was simply ignored;
    #   · no lane existed for genuinely trivial work, so a 5-line config change
    #     produced 10 ACs + 571 lines of verification scripts + 9 review rounds
    #     (RETRO-swap-overhead 2026-12-03).
    # The test is by EXTENSION so it holds in any project layout. Test files are
    # exempt: they are not shipped, and `--quick` was always meant to allow them.
    # Positioned BEFORE the diff display so a doomed commit fails fast.
    _lane_violation = _bypass_lane_violation(project_root, trivial_kind, quick)
    if _lane_violation:
        _lane, _hits = _lane_violation
        _shown = _hits[:5]
        if _lane == "trivial":
            print(f"🔒 --trivial-kind {trivial_kind} 不能用于运行时代码：")
            for _f in _shown:
                print(f"   · {_f}")
            if len(_hits) > 5:
                print(f"   · … 还有 {len(_hits) - 5} 个")
            print("   快道只给 docs / config / agents-md。改了可执行文件就得走 spec 流程")
            print("   （spec → plan → 验证 → 独立评审），这是 R-D-63 的底线。")
            print("<!-- vibe:commit_trivial_runtime_reject -->")
            return 12
        print("🔒 --quick 不能用于运行时代码（2026-12-03 起为硬拦，不再只是提示）：")
        for _f in _shown:
            print(f"   · {_f}")
        if len(_hits) > 5:
            print(f"   · … 还有 {len(_hits) - 5} 个")
        print("   两条出路：① 完整流程（spec → plan → 验证 → 独立评审）；")
        print("            ② 若确实是 docs/config/agents-md 级改动，用 --trivial-kind <kind>。")
        print("   逃生舱：--no-verify --no-verify-reason '<理由>'（会留痕）。")
        print("<!-- vibe:commit_quick_runtime_reject -->")
        return 12

    # 2026-12-03: the trivial lane is useless in a project whose own hook does
    # not accept the trailer. Say it BEFORE git runs the hook, so the agent gets
    # an actionable line instead of the hook's own error.
    if trivial_kind:
        from common import trivial_lane_hook_mismatch

        if trivial_lane_hook_mismatch(project_root):
            # 2026-12-03 (feedback D3): the old text said "the hook WILL reject
            # this". Measured on two real repos it was wrong twice: gate-kit has
            # no "spec required" L1 at all, and gemkeep's hook requires a spec
            # only for BUSINESS code — docs/config already passed. The trivial
            # lane only allows docs/config/agents-md, so those two sets don't
            # intersect. What actually collides is an over-broad gate that
            # demands a spec for non-runtime files too. Saying "will be
            # rejected" made people add Trivial-Kind exceptions to the gate
            # instead of narrowing it — the opposite of the fix.
            print("⚠️  本项目 pre-commit hook 提到 spec，且不认 Trivial-Kind:。")
            print("   若该门禁只拦业务代码，docs/config/agents-md 改动本来就放行，可忽略此行。")
            print("   若该门禁连非运行时文件都要求 spec，本次快道会被拒 —— 先确认它是不是过宽；")
            print("   过宽应把门禁改窄，而不是给它加 Trivial-Kind 特例。")
            print("<!-- vibe:commit_trivial_hook_mismatch -->")

    _commit_msg_for_gate = _resolve_gate_message(project_root, commit_argv)
    # 2026-12-04: --no-spec-reason 原来只看「非空」，单字符就能绕过硬门。
    # 与 --no-verify 的修法对齐：运行时代码要求理由有实质内容。
    # 实测 `--no-spec-reason "x"` 会让「spec 已 done + 改业务代码」通过，
    # trailer 只留 `No-Spec-Reason: x` —— 有形式、没信息，事后无法审计。
    if no_spec_reason.strip() and not _reason_is_substantive(no_spec_reason):
        _runtime_hits = _runtime_files_by_extension(
            _gate_changed_files(project_root), project_root=project_root
        )
        if _runtime_hits:
            print("🔒 --no-spec-reason 的理由没有实质内容（2026-12-04 起硬拦）：")
            print(f"   收到: {no_spec_reason.strip()!r}")
            print("   该参数会跳过「业务代码必须有进行中 spec」这道门，理由要能让")
            print("   后来的人看懂为什么绕过，例如：")
            print('     --no-spec-reason "hotfix: 线上 500，先修 playbook 再补 spec"')
            for _f in _runtime_hits[:3]:
                print(f"   涉及运行时代码: {_f}")
            print("<!-- vibe:commit_no_spec_reason_weak -->")
            return 16

    if (
        not no_spec_reason.strip()
        and not trivial_kind
        and _no_spec_in_progress_block(project_root, _commit_msg_for_gate)
    ):
        # 2026-11-30: 文案要说清「到底缺什么」——
        #   · trailer 指认的 spec 存在但状态不对 → 说清是哪个 spec、什么状态
        #   · 没有 trailer / spec 不存在 → 才是「没有进行中的 spec」
        # 旧文案只说「没有 in-progress 的 spec」，agent 看了不知道该 advance
        # 哪个 spec，也看不出「我的 trailer 指向的 spec 已经是 done 了」。
        _gate_spec = _commit_spec_status(project_root, _commit_msg_for_gate)
        _gate_trailer = re.search(
            r"^spec:\s*([A-Za-z0-9._-]+)[ \t]*$", _commit_msg_for_gate, re.MULTILINE
        )
        print("🔒 提交门禁 — 业务代码提交但没有对应的进行中 spec (Rule 53 扩展):")
        if _gate_trailer:
            _gate_name = _gate_trailer.group(1)
            _gate_state = _gate_spec or "（spec 文件不存在）"
            print(f"   本次提交声明的 spec 是「{_gate_name}」，它当前的状态是 {_gate_state} ——")
            if _gate_spec in ("done", "cancelled", "superseded"):
                print("   该 spec 已经收尾，它的工作已完成；此时再改业务代码说明：")
                print("   ① 改动属于新工作 → 请新建 spec 并 advance 到 in-progress;")
                # 2026-12-08: 原文案写的是 `vibe advance <name> in-progress`，
                # 但 done/cancelled/superseded 是终态，那条命令必然失败
                # （实测: ❌ 不允许的状态流转 / 当前可流转到: 无）。agent 照做被拒，
                # 只能退回 --no-spec-reason —— 实测 gemkeep 85 条绕过里 29 条是这个场景。
                # 这里给能真正跑通的那条（--force + override_approver，会留痕）。
                print("   ② 属于该 spec 的返工 → 重开它（终态 spec 需显式重开）:")
                print(f"        vibe advance . {_gate_name} in-progress \\")
                print("          --force --actor <你的身份> --role override_approver \\")
                print('          --reason "<为什么返工>"')
                print("      重开写进 .agents/activity.md (actor/role) 与 .agents/audit.md (理由)。")
                print("      改代码后旧评审的 git 快照会失配，通常要重新评审再收尾。")
            elif _gate_spec is None:
                print("   该 spec 文件不存在 —— trailer 写错了，或 spec 还没创建。")
                print("   修复: 确认名字（vibe status . 看 spec 列表）或新建 spec 后再提交。")
            else:
                print("   业务代码的 spec-ready 校验、实施计划/方案评估 (Rule 71) 需要在")
                print("   in-progress 阶段执行 —— 请先 vibe advance <name> in-progress。")
        else:
            print("   本次提交包含业务代码，但既没有 `spec:` trailer，也没有 in-progress 的 spec ——")
            print("   spec-ready 校验、实施计划/方案评估 (Rule 71) 全部未执行，流程被整体跳过。")
            print("   修复: vibe spec <name> 创建规格 → vibe advance <name> in-progress 后再提交;")
            print("        或在 message 里写 `spec: <name>` trailer 指明本次提交属于哪个 spec。")
        print("   推进前可跑 vibe preflight . <name> in-progress 一次看清全部硬门。")
        print("   豁免: 确实不走 spec 流程的改动 (基建/chore/依赖升级), 用")
        print("        vibe commit --no-spec-reason '<原因>' —— 原因写入 commit trailer 可审计。")
        print("<!-- vibe:commit_no_spec_gate: blocked -->")
        return 11

    # 2026-11-15: remaining-gate preview at the commit choke point.
    # The no-spec gate above handles "no spec at all"; this covers the
    # complement — a commit WITH an in-progress spec used to pass
    # silently, so the agent only learned what's still missing by
    # hitting advance rejections (each one polluting gate_stats).
    # Read-only multi-hop preview (in-progress -> ... -> done), <=8
    # lines, opt-out via VIBE_SKIP_GATE_PREVIEW=1. Explicitly exempted
    # commits (--no-spec-reason) skip the preview: the agent already
    # declared this commit out of the spec workflow.
    if not no_spec_reason.strip():
        # 2026-11-30: 用 active（含 review）—— review 态的 spec 也该预览
        # 「还缺哪些门禁」，否则返工时 agent 看不到 guidance。
        _inprog = _get_active_specs(project_root)
        if len(_inprog) == 1:
            try:
                import preflight as _preflight
                _preflight.print_remaining_gates(project_root, _inprog[0])
            except Exception:
                pass  # preview must never block the commit
        elif len(_inprog) > 1:
            print(
                f"  ℹ️ {len(_inprog)} 个 in-progress spec，跳过剩余硬门预览 "
                "(用 `vibe preflight . <spec>` 指定)"
            )

    # 1. Review — show full diff + stat summary
    # Rule 53: Agent must inspect diff content for unintended
    # modifications, scope creep, or regressions. Showing only
    # --stat is insufficient — the Agent needs to see actual
    # code changes to catch problems.
    #
    # When --paths / --staged / granularity mode is active, only
    # show staged content (not every dirty file in the worktree).
    # This prevents review noise: the agent should only review what
    # will actually land in this commit.
    use_scoped_diff = bool(paths) or staged_only or _has_staged_changes(project_root)
    if use_scoped_diff:
        print("📋 提交前 Review — 检查 diff 内容 (Rule 53) [scoped: 只展示本次 commit 的改动]:")
    else:
        print("📋 提交前 Review — 检查 diff 内容 (Rule 53):")
    print("   ⚠️  审查以下改动：发现意外修改、范围蔓延、或回归问题必须修复后再 commit。")
    print()
    stat = _git_diff_stat(project_root, staged_only=use_scoped_diff)
    if stat and stat != "(no tracked changes)":
        print("📊 改动概览:")
        print(stat)
        # Commit granularity advisory: if too many files changed in
        # one commit, suggest splitting into logical units. This is
        # the most common failure mode when "vibe upgrade" or bulk
        # edits dump everything into a single commit — 112 files in
        # one "chore: vibe upgrade" commit makes rollback impossible.
        file_count = len([line for line in stat.splitlines() if line.strip() and "|" in line])
        if file_count > 20:
            print()
            print(f"⚠️  {file_count} 个文件变更 — 建议拆分为多个逻辑 commit (Rule 53):")
            print("   拆分方式: `git add <本逻辑单元涉及的文件> && vibe commit --staged -m '...'`")
            print("   或: `vibe commit --paths a.py,b.py -m '...'`")
            print("   好处: 回滚精确、review 清晰、每个 commit 对应一个意图")
            print("<!-- vibe:commit_granularity: large_diff -->")
        print()
    full_diff = _git_diff_full(project_root, staged_only=use_scoped_diff)
    _diff_folded = False
    if full_diff and full_diff != "(no tracked changes)":
        _diff_folded = _print_diff_for_review(full_diff, show_all=print_full_diff)
    _warn_spec_ac_changes(project_root, full_diff or "", _staged_files(project_root))
    # Rule 53e: path-based context-sensitive advisories
    _check_rule53e_path_advisories(project_root)
    # Rule 53 review declaration gate: Agent must confirm it
    # inspected the diff content. This is a structural forcing
    # function — the Agent must output a review summary before
    # the commit can proceed. Without this, the Agent sees the
    # diff but skips reading it (observed failure mode: 112 files
    # committed without review because "diff was shown but not
    # inspected").
    #
    # The --reviewed flag is the Agent's explicit declaration:
    # "I read the diff, here is what I found." Without it, the
    # commit is blocked at the review gate.
    # Rule 53 review declaration gate + evidence grep.
    # After showing the full diff, grep for sensitive patterns
    # that commonly hide "data semantic mismatch" bugs:
    # emit/write/INSERT/DELETE/fetch POST that change data shapes.
    # This is the lowest-cost, highest-value enhancement — it
    # doesn't block the commit, just highlights risk areas.
    _print_evidence_grep(project_root, full_diff)
    # Rule 28b: network behavior changes with only mock tests
    _check_rule28b_mock_only_tests(project_root, full_diff)
    # 2026-07-19 候选 3: evidence-sufficiency advisory.
    # When --review-summary is provided, check if it claims verification
    # without citing concrete methods. Advisory only.
    if review_summary:
        _print_evidence_sufficiency_hint(review_summary)
    # Pre-print expected file list (Rule 53 prevention layer):
    # when this commit will auto-include untracked files, surface
    # them BEFORE the review gate so the agent's review-summary
    # covers all of them in one shot. Without this, the existing
    # "missing_file_review" gate (exit 8) only catches the omission
    # AFTER commit lands, costing the agent a full retry.
    # 2026-07-11 candidate 1.
    if not paths and not staged_only:
        _print_expected_file_list(project_root)
    # Always print the exact step-2 review-summary shape, even with
    # --paths/--staged. This is the step where the agent sees the diff;
    # giving the template now prevents a downstream format retry.
    _print_review_summary_template(project_root)
    # Rule 64 advisory runs at diff_shown so the agent sees the
    # anti-pattern alongside the diff. Position rationale: if the
    # advisory only fires after the review gate, the agent is already
    # writing --review-summary and has nothing concrete to cite.
    # Surfacing it here lets the agent either (a) write the
    # anti-pattern into the review-summary as an observation, or
    # (b) fix the code and re-stage before --reviewed.
    if not no_async_gate:
        hints = code_pattern_gate.scan_changed_python_files(
            project_root, diff_text=full_diff,
        )
        code_pattern_gate.print_code_pattern_hints(hints, suppress=no_async_gate)
    print(f"<!-- vibe:commit_review: {'diff_folded' if _diff_folded else 'diff_shown'} -->")
    # Step 2 enforcement: --reviewed must come after a prior step 1
    # (vibe commit without --reviewed) that wrote the marker.
    if reviewed and not quick and not no_verify:
        marker_content = _read_review_marker(project_root)
        _marker_commit_message = ""
        if marker_content is not None:
            try:
                import json as _json2
                _payload = _json2.loads(marker_content)
                _marker_commit_message = _payload.get("commit_message", "")
            except (ValueError, TypeError):
                pass
        if marker_content is None:
            print("🔒 Review 门禁 — 没有有效的 step-1 marker (Rule 53):")
            print("   `--reviewed` 必须跟在一次 `vibe commit`（不传 --reviewed）之后。")
            print("   step 1 和 step 2 可以在**不同**的 shell 调用里跑 —— marker 是")
            print("   `.agents/.vibe-review-pending` 文件，不是进程内状态。它只在")
            print("   下面三种情况失效：")
            print("     1. 超过 30 分钟（TTL）→ 重跑 step 1")
            print("     2. 上一次 step 2 **成功**提交了 → marker 已消费，重跑 step 1")
            print("     3. step 1 是在**另一个项目**跑的 → 回到本项目重跑 step 1")
            print("   ⚠️ 如果上一次 step 2 是被 git / pre-commit hook 拒绝的：旧版本")
            print("      会先消费 marker 再报这一条（误报）。现在失败不再消费 marker，")
            print("      直接重试 step 2 即可；先读上面 hook 的原始输出定位真因。")
            print("   如果要跳过 review gate: 用 `--quick`（docs-only）或 `--no-verify`（需说明理由）。")
            print("   注意: 不要手动改 .agents/.vibe-review-pending 或绕 hook 提交。回到 step1 修复问题。")
            print("<!-- vibe:commit_review_gate: skipped_step1 -->")
            return 6
        else:
            print("<!-- vibe:commit_review_gate: step1_verified -->")
    # Step 2 enhancement: require an actual review summary, not just
    # the bare `--reviewed` flag. Without this, the Agent could mark
    # step 1 as reviewed without ever reading the diff. An empty
    # summary is rejected (exit 7) so the gate cannot be rubber-stamped.
    if reviewed and not quick and not no_verify:
        summary = review_summary.strip()
        if not summary:
            print("🔒 Review 门禁升级 — 缺 review summary (Rule 53):")
            print("   `--reviewed` 必须配 `--review-summary '<text>'`，描述你读 diff 时实际发现了什么。")
            print("   例: --review-summary '确认只改了 commit.py + tests；无意外文件'")
            print("   如果只是文档/chore 改动: 用 `--quick` 跳过 review gate 但保留 verify。")
            print("   如果必须跳过 review + verify: 用 `--no-verify`（会同时跳过 verify，需在 retro 中说明理由）。")
            print("<!-- vibe:commit_review_gate: missing_summary -->")
            return 7
        snippet = summary[:60] + ("..." if len(summary) > 60 else "")
        print(f"<!-- vibe:commit_review_summary: {snippet} -->")

        # R70: bug fix requires sibling-bug scan (hard gate).
        # Fixing one location while the same root cause exists elsewhere
        # is the most common recurring bug pattern. Only bug fixes block;
        # features and docs are unaffected.
        commit_message_arg = _extract_commit_message(commit_argv)
        # Step 2 often omits -m; the marker carries the step-1 message.
        if not commit_message_arg and _marker_commit_message:
            commit_message_arg = _marker_commit_message
        if _is_bug_fix_commit(project_root, commit_message_arg, commit_argv):
            if not re.search(
                r"Sibling-Bug-Scan|同类问题|同根因|同类位置|sibling",
                summary,
                re.IGNORECASE,
            ):
                print("🔒 Bug fix 需要同类问题排查证据 (R70):")
                print("   修复 bug 不能只修一个位置。必须排查同根因/同类模式的其他位置。")
                print("   在 --review-summary 中加入类似:")
                print("   Sibling-Bug-Scan: grep -rn '<模式>' src/ → N 处，已排查/无同类")
                print("   (新功能/文档不需要此检查)")
                print("<!-- vibe:commit_review_gate: missing_sibling_scan -->")
                return 9

        # Per-file review-summary validation (Rule 53 hard gate):
        # The review-summary must reference every changed file from the
        # diff. Without this, the Agent can write a generic summary
        # like "confirmed no issues" without actually reading each
        # file diff. This is the most common failure mode observed
        # across multiple projects.
        stat_text = _git_diff_stat(project_root, staged_only=True)
        changed_files = []
        if stat_text and stat_text != "(no tracked changes)":
            changed_files = _extract_changed_files_from_stat(stat_text)
            if changed_files == []:
                # 2026-07-12b: --stat truncated at least one path, fall
                # back to --numstat which never truncates. We re-derive
                # numstat and parse it ad-hoc (3-column format: add	del	path).
                numstat_rc, numstat_out, _ = _run(
                    ["git", "diff", "--numstat", "--cached"], project_root
                )
                if numstat_rc == 0:
                    changed_files = []
                    for nl in numstat_out.splitlines():
                        cols = nl.split("\t")
                        if len(cols) >= 3 and cols[2].strip():
                            path = cols[2].strip()
                            # Edge case (2026-07-25f): git rename uses
                            # "{old => new}" form in numstat output. Extract
                            # the new path so review-summary can match it.
                            if "=>" in path:
                                new_part = path.split("=>")[-1].strip().rstrip("}")
                                path = new_part
                            changed_files.append(_decode_git_path(path))
            _check_frontend_cache_bump(changed_files)
            _check_commit_claims_code_anchor(
                project_root, commit_message_arg or "", changed_files,
            )
            missing_files = []
            for filepath in changed_files:
                # 2026-07-29: skip governance files (.agents/ specs/plans/
                # evidence/retros/rules + docs/) - they have no code to
                # review, requiring a review-summary entry just adds noise.
                if _is_governance_file(filepath):
                    continue
                basename = os.path.basename(filepath)
                if filepath not in summary and basename not in summary:
                    missing_files.append(filepath)
            if missing_files:
                print()
                print("\U0001f512 Review \u95e8\u7981\u5347\u7ea7 \u2014 review-summary \u7f3a\u5c11\u6587\u4ef6\u5ba1\u67e5\u7ed3\u8bba (Rule 53):")
                print(f"   \u4ee5\u4e0b {len(missing_files)} \u4e2a\u6587\u4ef6 diff \u4e2d\u4f46\u672a review-summary \u4e2d\u63d0\u53ca:")
                for mf in missing_files[:10]:
                    print(f"     - {mf}")
                if len(missing_files) > 10:
                    print(f"     ... \u8fd8\u6709 {len(missing_files) - 10} \u4e2a")
                print()
                print("   review-summary \u5fc5\u987b\u5305\u542b\u5bf9\u6bcf\u4e2a\u53d8\u66f4\u6587\u4ef6\u7684\u5ba1\u67e5\u7ed3\u8bba\u3002")
                print("   \u683c\u5f0f: <\u6587\u4ef6\u540d>: <\u5ba1\u67e5\u7ed3\u8bba>; <\u6587\u4ef6\u540d>: <\u5ba1\u67e5\u7ed3\u8bba>")
                # Example with backtick for readability
                print("   \u4f8b: app.py: \u52203\u884c+\u52a02\u884c, \u8bed\u4e49\u7b49\u4ef7; utils.py: \u65b0\u589ehelper, \u65e0\u526f\u4f5c\u7528")
                # 2026-07-29: generate copy-paste template from actual missing files
                _template_parts = []
                for mf in missing_files[:10]:
                    _bn = os.path.basename(mf)
                    _template_parts.append(f"{_bn}: L<n> <conclusion>")
                if _template_parts:
                    print()
                    print("\U0001f4cb Template (copy & edit):")
                    print(f"   --review-summary '{'; '.join(_template_parts)}'")
                print("<!-- vibe:commit_review_gate: missing_file_review -->")
                # R53 active inspection reminder (2026-07-13)
                print()
                print("💡 拦截提醒 — 你被拦了，但门禁只检查格式")
                print("   请确认你真的重读了 diff 内容，不是只补文件名引用。")
                print("   review-summary 必须包含对 diff 的实际观察（如行号、代码片段），")
                print("   不能只是列出文件名。")
                print("<!-- vibe:commit_review_gate: active_inspection_advisory -->")
                print()
                print("🛑 补救方式: 修好 review-summary 后重跑 Step 1，不要直接")
                print("   `git commit -F .git/COMMIT_EDITMSG` —— 该文件在每次")
                print("   vibe commit 开始时就已被清空；git 会直接以空 message 中止。")
                print("<!-- vibe:commit_stale_editmsg_hint: surfaced -->")
                return 8

        # Per-file-summary 行号引用 hard gate (Rule 53 + Rule 55)
        # 提案: 2026-07-08-review-summary-must-cite-diff (方案 B, 强制)
        # 上面的 hard gate 只检查"每个变更文件被提及"。但 Agent 可以
        # 在 review-summary 里写"+12 行 — 加了 helper"这类写代码时的
        # 记忆性描述, 而不是真正读 diff 后的观察。本 hard gate 检测
        # 每条文件结论是否含至少一个行号或代码片段信号, 防止"看起来
        # 审查了, 实际只是凭记忆写"。Bypass: --quick (整段跳过 review)
        # 或 --no-verify (整段跳过), 与现有 per-file gate 一致。
        line_ref_pattern = re.compile(
            r"(?:L[0-9]+(?:-[0-9]+)?|line\s+[0-9]+|:[0-9]+|`[^`]+`)", re.IGNORECASE
        )
        # 2026-07-22 / 2026-07-08 / 2026-07-25e / 2026-10-21: fenced-block
        # stripping, newline/";" splitting, meta-line whitelist and bullet
        # tolerance now live in the shared module-level helper
        # _split_review_summary_file_parts (extracted 2026-11-04, audit B2)
        # so this gate and the B2 substance gate parse entries identically.
        file_parts = _split_review_summary_file_parts(review_summary)
        # 2026-07-08g: substantive-review soft advisory.
        # Lance retro: passing line-ref gate with content like
        # "app.py: L25 重命名变量，语义等价"
        # still means "I typed L25 but did not actually verify each call-site
        # keeps compiling". Pure placeholder language satisfies the form
        # gate but evades the substance. As an advisory (NOT a block), we
        # flag conclusions that lean on these soft claims so the agent
        # gets a second-look signal before commit lands. The commit
        # proceeds regardless to avoid the gate becoming a ritual
        # checkbox (同样的 R53 形式合规倒转问题).
        soft_claim_pattern = re.compile(
            r"(语义等价|无副作用|无回归|类似"
            r"|no\s+side\s+effects?|no\s+regression|equivalent|no-op"
            r"|safe|trivial|minor|cleanup|polish|refactor\s+only|\bnothing\s+changed\b"
            r"|难看出区别|差不多|几乎一样)",
            re.IGNORECASE,
        )
        soft_claim_parts = [
            part for part in file_parts
            if ":" in part and soft_claim_pattern.search(
                part.partition(":")[2]
            )
        ]
        if soft_claim_parts:
            print()
            print("⚠️  Substantive-review advisory (不阻塞, Rule 53 补强):")
            print(f"   以下 {len(soft_claim_parts)} 个 review-summary 出现柔性结论词（如")
            print("   “语义等价”/“无副作用”/“无回归”/“equivalent”/...")
            print("   。这些词正常使用场景也可能是 placeholder —")
            print("   建议重新看一遍 diff 后补上 call-site 验证、表面探索")
            print("   检查等具体证据。")
            for p in soft_claim_parts[:5]:
                print(f"     - {p[:80]}{'...' if len(p) > 80 else ''}")
            if len(soft_claim_parts) > 5:
                print(f"     ... 还有 {len(soft_claim_parts) - 5} 个")
            print()
            print("   补强例: app.py: L25 重命名 handle 变量，你可以述")
            print("                “call-site grep 验证无未引用老 handle”")
            print("   Bypass: 指定 --quick 跳过整个 review gate (保留 verify)")
            print("<!-- vibe:commit_review_gate: soft_claims -->")
        no_line_ref_parts = []
        for part in file_parts:
            # 跳过纯文件名前缀 (eg "app.py:" 无结论部分) — 这些在 missing
            # file gate 已经处理过了; 这里只关心有结论描述的部分。
            if ":" not in part:
                continue
            # 提取 filepath 和 ":" 后面的结论文字
            # Edge case (2026-07-25f): strip leading "- " (markdown list bullet)
            # so filepath ".agents/...md" starts cleanly for auto-generated check.
            filepath, _, conclusion = part.partition(":")
            filepath = re.sub(r"^[-\s]+", "", filepath).strip()
            # Rule 55 exclusion (2026-07-10): vibe 自动生成文件
            # (evidence/plans/reviews/changelogs/activity.md) 没有"行号"
            # 概念, 跳过 line-ref 检查。这些文件由 vibe scripts 写入,
            # agent 不需要"审查行号", 写结论就行 (eg "重新生成 plan,
            # digest 已更新")。missing_file gate 仍然要求每个文件被提到。
            if _is_auto_generated_path(filepath):
                continue
            # 2026-07-29: also skip governance files in mixed commits
            # (spec/plan/evidence/retro/rules + docs/) - no code logic
            # to cite line numbers for.
            if _is_governance_file(filepath):
                continue
            if not line_ref_pattern.search(conclusion):
                no_line_ref_parts.append(part)
        # Governance-only commit: skip per-file line-ref requirement
        # (2026-07-13: candidate 2, R-Lighter-Governance-Gate).
        # When all changed files are governance/docs/config, require only
        # that every file is mentioned in review-summary (missing_file
        # gate above), not per-file line refs. This eliminates --quick
        # friction for retro write, rule update, AGENTS.md housekeeping.
        # Production code commits (.py/.sh etc.) still get full gate.
        if _all_changed_are_governance(project_root, changed_files):
            print()
            print("ℹ️  Governance-only commit: 跳过 per-file 行号引用要求 (Rule 53)")
            print("   所有变更文件均为治理类文档 (.md/.txt/.json/.yml等),")
            print("   review-summary 已覆盖全部文件即可, 不要求行号引用。")
            print("<!-- vibe:commit_review_gate: governance_lighter_path -->")
        elif no_line_ref_parts:
            print()
            print("🔒 Review 门禁升级 — review-summary 缺行号引用 (Rule 53 + Rule 55):")
            if ";" in review_summary:
                # 2026-10-08 (S2): a `;` inside a conclusion gets treated as
                # the file-entry separator, so "app.py: L1 观察; L2 观察"
                # becomes two entries and the broken tail is reported as a
                # missing line ref. The user sees a confusing "缺行号" for a
                # fragment that was never an entry at all. The error itself
                # was reproduced twice before this hint existed.
                print("   ⚠️  原 review-summary 含 `;`: 它被当成分隔符，结论文字里的分号")
                print("      也会把一条拆成多条。后面无冒号的部分会被静默丢弃，")
                print("      所以下面报的“缺行号”可能指向被拆碎的片段，不是真缺引用。")
                print("      建议每条结论独占一行，结论内部不用 `;`。")
                print()
            print(f"   以下 {len(no_line_ref_parts)} 个条目缺少行号/L标识/代码片段引用:")
            for i, p in enumerate(no_line_ref_parts[:5], 1):
                preview = p[:120] + ("..." if len(p) > 120 else "")
                print(f"     第 {i} 条缺少行号: {preview}")
            if len(no_line_ref_parts) > 5:
                print(f"     ... 还有 {len(no_line_ref_parts) - 5} 条")
            print()
            print("   行号引用格式: L<行号> / line <行号> / :<行号>")
            print("   代码片段格式: ` (反引号) 包住任意 identifier 或代码片段")
            print("   例: app.py: L25 fast-path 增加 closed 检查, 无锁开销")
            print("        utils.py: 新增 `process_helper` 包装, 调用点 grep 已确认")
            print("   · 纯版本串/机械替换文件也必须写 L 号, 例:")
            print("     index.html: L30-34 等全部资源引用行——整个 diff 都是 ?v= 版本串替换")
            print()
            print("   Bypass: --quick (跳过整个 review gate, 保留 verify) 或")
            print("           --no-verify (跳过 review + verify)")
            print("<!-- vibe:commit_review_gate: missing_line_refs -->")
            # R53 active inspection reminder (2026-07-13)
            print()
            print("💡 拦截提醒 — 你被拦了，但门禁只检查行号引用格式")
            print("   请确认你真的重读了 diff 内容，不是只补行号/反引号。")
            print("   review-summary 必须包含基于 diff 观察的业务结论，")
            print("   不能只是形式合规（如 'L25 重命名，语义等价' 但没有真的看每个调用点）")
            # 2026-10-21: repeat the offending entries at the very END of the
            # output. The list above is printed mid-message, so agents that
            # tail the command output never see which line was judged a file
            # entry — the project burned 6 commit rounds guessing at it.
            print()
            print("👉 被判为「文件条目」的行（补行号，或改成不带 `:` 的元信息行）:")
            for i, p in enumerate(no_line_ref_parts[:3], 1):
                preview = p[:100] + ("..." if len(p) > 100 else "")
                print(f"   {i}) {preview}")
            if len(no_line_ref_parts) > 3:
                print(f"   ... 还有 {len(no_line_ref_parts) - 3} 条")
            print("   (元信息行如 Sibling-Bug-Scan/业务结论/变更文件 要顶格单独一行，")
            print("    别加 `-`/`*` 列表符号，否则会被当文件条目要求行号)")
            print("<!-- vibe:commit_review_gate: active_inspection_advisory -->")
            return 9

        # B2 substance gate (audit G1-1, proposal-governance-gate-audit
        # 2026-11-04): the format gates above only verify SHAPE — every
        # changed file mentioned + a line-ref signal present. An agent can
        # rubber-stamp with "app.py: L9999 检查完毕" when the diff spans
        # L1-L40, or backtick a fragment that exists nowhere in the diff.
        # This check verifies cited line numbers fall inside the file's
        # diff hunks and backtick fragments appear verbatim in the hunk
        # body. ADVISORY first (proposal §6: run ~2 weeks to collect the
        # false-positive rate, then flip to block). Escapes:
        #   VIBE_REVIEW_SUBSTANCE=off    silence the advisory entirely
        #   VIBE_REVIEW_SUBSTANCE=block  exit 10 on violations (future
        #                                default once FP rate is known)
        _substance_mode = os.environ.get("VIBE_REVIEW_SUBSTANCE", "").strip().lower()
        if _substance_mode != "off" and full_diff and full_diff != "(no tracked changes)":
            _substance_violations = _verify_review_summary_substance(
                review_summary, full_diff
            )
            if _substance_violations:
                print()
                if _substance_mode == "block":
                    print("🔒 Review-summary 实质门禁 — 引用与 diff 不符 (B2):")
                else:
                    print("⚠️  Review-summary 实质 advisory — 部分引用在 diff 中无法验证 (B2, 暂不阻塞):")
                print(f"   以下 {len(_substance_violations)} 条结论的引用与当前 diff 对不上:")
                for i, v in enumerate(_substance_violations[:5], 1):
                    print(f"     {i}) {v}")
                if len(_substance_violations) > 5:
                    print(f"     ... 还有 {len(_substance_violations) - 5} 条")
                print()
                print("   判据: 行号必须落在该文件 diff hunk 范围内; 反引号片段必须")
                print("   在 diff 正文中逐字出现。请修正引用或重读 diff 后重写结论。")
                print("   人工核实的跨文件引用可用 VIBE_REVIEW_SUBSTANCE=off 本次跳过。")
                print("<!-- vibe:commit_review_gate: summary_substance -->")
                if _substance_mode == "block":
                    return 10

    # Rule 53b: --quick advisory for runtime code
    if quick:
        _check_rule53b_runtime_bypass(project_root, quick=True, no_verify=False, no_verify_reason="")
    print("🔒 Review 声明门禁 (Rule 53):")
    print("   Agent 必须确认已逐文件审查 diff 内容。")
    print("   加 --reviewed 标志声明审查完成，否则 commit 被阻止。")
    print("   审查要点: 意外修改 / 范围蔓延 / 回归 / 空文件 / 配置泄露 / 数据语义错位")
    print("<!-- vibe:commit_review_gate: pending -->")
    if not reviewed and not quick and not no_verify:
        print()
        print("🔒 Review 门禁 — diff 已展示，请审查后重新提交 (Rule 53)。")
        print("   这是强制两步操作：")
        print("     第 1 步: vibe commit（你现在在这步 — 看完 diff 后退出）")
        print("     第 2 步: vibe commit --reviewed（确认审查完成，跑 verify + 提交）")
        print("   审查要点: 意外修改 / 范围蔓延 / 回归 / 空文件 / 配置泄露")
        print("   如果发现问题: 先修复，再从第 1 步重新开始。")
        # R70 proactive hint: bug fixes require sibling-scan evidence in
        # step 2. Surface it NOW so the agent greps before writing the
        # review-summary, instead of discovering the gate after retry.
        _step1_msg = _extract_commit_message(commit_argv)
        if _is_bug_fix_commit(project_root, _step1_msg, commit_argv):
            print()
            print("ℹ️  R70: 这是 bug fix，step 2 需要同类问题排查证据。")
            print("   修复 bug 不能只修一个位置。先 grep 排查同根因/同类模式的其他位置：")
            print("   Sibling-Bug-Scan: grep -rn '<模式>' src/ → N 处，已排查/无同类")
            print("   ⚠️ 这一行必须写进 **--review-summary**（step 2 的参数）；")
            print("      写进 `-m` 的 commit message 不算，门禁会报 missing_sibling_scan。")
            print("   (新功能/文档不需要此项)")
        # Write the step-1 marker so a subsequent --reviewed can verify step 1 happened.
        _write_review_marker(
            project_root,
            commit_message=_step1_msg,
            scope="declared" if _scope_declared else "full",
        )
        # 2026-07-22: also write enforcer-log so R53b can verify step 1 happened
        # (previously only marker file was written, enforcer checked enforcer-log
        # and found nothing → false block → agent injected fake records)
        _append_enforcer_log_step1(project_root)
        print("<!-- vibe:commit_review: marker_written -->")
        print("<!-- vibe:commit_review: blocked_pending_review -->")
        return 5
    print()

    # 2. Verify — select verify tier based on flags and config.
    # Note: Rule 64 advisory already ran above at diff_shown, so the
    # agent has had a chance to fix or acknowledge the anti-pattern
    # before this point. We do not re-run the scan here.
    #
    # Three tiers (fastest → slowest):
    #   verify_scope  — fast, scoped to changed files. Ideal for
    #     intermediate commits in a batch (8 commits × 30s = 4min
    #     instead of 8 × 5min = 40min).
    #   verify        — default full suite. Used when no scope
    #     commands are configured (backward-compatible).
    #   verify_full   — explicit full suite via --full-verify.
    #     Used for the final commit in a batch to confirm the
    #     complete integration. Falls back to verify if verify_full
    #     is not configured separately.
    #
    # Selection logic:
    #   --full-verify → verify_full (fallback verify)
    #   default       → verify_scope (fallback verify)
    workflow, _ = ensure_workflow(project_root)
    if full_verify:
        full_commands = configured_commands(workflow, "verify_full")
        fallback_commands = configured_commands(workflow, "verify")
        if full_commands:
            print(f"🔍 跑 {len(full_commands)} 条 verify_full 命令 (Rule 53, 全量验证):")
            commands_to_run = full_commands
        elif fallback_commands:
            print(f"🔍 跑 {len(fallback_commands)} 条 verify 命令 (Rule 53, 全量验证, 无独立 verify_full):")
            commands_to_run = fallback_commands
        else:
            print(
                "❌ 项目未配置 verify / verify_full 命令（Rule 53）。\n"
                "   在 .agents/workflow.json 的 commands.verify 中添加验证命令。\n"
                "   临时绕过: `vibe commit --no-verify`"
            )
            return 4
    else:
        scope_commands = configured_commands(workflow, "verify_scope")
        verify_commands = configured_commands(workflow, "verify")
        if scope_commands:
            print(f"🔍 跑 {len(scope_commands)} 条 verify_scope 命令 (Rule 53, scoped):")
            commands_to_run = scope_commands
        elif verify_commands:
            print(f"🔍 跑 {len(verify_commands)} 条 verify 命令 (Rule 53, full suite):")
            commands_to_run = verify_commands
        else:
            print(
                "❌ 项目未配置 verify 或 verify_scope 命令（Rule 53）。\n"
                "   在 .agents/workflow.json 的 commands.verify_scope 中添加快速验证命令，\n"
                "   或在 commands.verify 中添加完整验证命令。\n"
                "   例子: {\"commands\": {\"verify_scope\": [[\"pytest\", \"-x\", \"-k\", \"scope\"]]}}\n"
                "   临时绕过: `vibe commit --no-verify`"
            )
            return 4
    # Wrap verify in try/except to catch unexpected exceptions
    # (e.g. regex bugs in verify commands) and fail-open with warning.
    verify_exception = None
    verify_timed_out = False
    # Verify is the one subprocess that runs *project* code, so it is the
    # one that can hang forever (deadlocking fixtures, waiting on a DB,
    # interactive prompt). Bound it. Configurable per project; the default
    # is generous enough for a real suite but far below "hangs until the
    # user notices".
    verify_timeout = _resolve_verify_timeout(workflow)
    try:
        all_passed = True
        for idx, argv in enumerate(commands_to_run, 1):
            print(f"   [{idx}/{len(commands_to_run)}] {' '.join(argv)}")
            rc, out, err = _run(argv, project_root, timeout=verify_timeout)
            if rc != 0:
                all_passed = False
                print(f"   ❌ 失败 (exit {rc})")
                if out.strip():
                    print("   --- stdout ---")
                    print(out.rstrip())
                if err.strip():
                    print("   --- stderr ---")
                    print(err.rstrip())
                break
            print(f"   ✅ 通过")
        print()
    except subprocess.TimeoutExpired as e:
        # A hung verify command is a FAILURE, not a crash. This branch must
        # come before the generic `except Exception` fail-open below:
        # TimeoutExpired is an Exception subclass, so the generic handler
        # would otherwise mark a hang as "passed" — silently worse than
        # hanging. Child process group already reaped in _run().
        all_passed = False
        verify_timed_out = True
        _tv = "∞" if verify_timeout == float("inf") else f"{int(verify_timeout)}s"
        print(f"   ❌ 超时 (>{_tv}) — 命令未在限定时间内退出")
        print("   ℹ️  已终止该命令的整个进程组（含子进程），避免孤儿进程拖累后续提交。")
        print("   ℹ️  常见原因：测试 fixture 死锁、等待数据库/网络、交互式提示。")
        print("   ℹ️  调整上限：.agents/workflow.json 的 commands.verify_timeout_seconds")
        out = e.stdout if isinstance(e.stdout, str) else ""
        err = e.stderr if isinstance(e.stderr, str) else ""
        if out.strip():
            print("   --- stdout (超时前) ---")
            print(out.rstrip())
        if err.strip():
            print("   --- stderr (超时前) ---")
            print(err.rstrip())
        print()
    except re.error as e:
        # Regex bug in verify — fail-open with warning
        print(f"⚠️  verify 阶段 regex 解析失败，自动 fail-open (Rule 53):")
        print(f"   {type(e).__name__}: {e}")
        print(f"   请检查 verify 命令中的正则表达式。")
        print()
        all_passed = True
        verify_exception = e
    except Exception as e:
        # Unknown exception — fail-open with warning
        print(f"⚠️  verify 阶段异常，自动 fail-open (Rule 53):")
        print(f"   {type(e).__name__}: {e}")
        print(f"   请检查 verify 命令配置。")
        print()
        all_passed = True
        verify_exception = e

    if not all_passed:
        print("❌ Verify 失败 — 取消本次 commit (Rule 53)。")
        if verify_timed_out:
            print("   失败原因：verify 命令超时（很可能是测试死锁，不是断言失败）。")
            print("   先确认没有残留进程：pgrep -fl pytest")
            print("   修好死锁后重跑；确认是慢而非挂死再调 verify_timeout_seconds。")
        print("   本次 commit 的代码没有被写入 git history，可以安全修复后重跑。")
        print("   之前已经成功的 commit 不会被回滚——它们已经落地在 git log 里。")
        print("   修复失败后重跑 `vibe commit`；或临时绕过：`vibe commit --no-verify`")
        return 3

    # 2.5 Optional call-site check (Rule 62)
    # If the project has configured `commands.call_site_check` in
    # workflow.json, run it after verify but before commit. This lets
    # projects enforce "all call sites of modified symbols have been
    # adapted" as a gate — without forcing every project to configure it.
    call_site_commands = configured_commands(workflow, "call_site_check")
    if call_site_commands and not no_verify:
        print(f"🔍 跑 {len(call_site_commands)} 条 call_site_check 命令 (Rule 62, 调用点覆盖检查):")
        cs_passed = True
        for idx, argv in enumerate(call_site_commands, 1):
            print(f"   [{idx}/{len(call_site_commands)}] {' '.join(argv)}")
            rc, out, err = _run(argv, project_root)
            if rc != 0:
                cs_passed = False
                print(f"   ❌ 调用点检查失败 (exit {rc})")
                if out.strip():
                    print("   --- stdout ---")
                    print(out.rstrip())
                if err.strip():
                    print("   --- stderr ---")
                    print(err.rstrip())
                break
            print(f"   ✅ 调用点覆盖通过")
        if not cs_passed:
            print("❌ Call-site check 失败 — 取消本次 commit (Rule 62)。")
            print("   说明: verify 测试通过，但有调用点未被覆盖。")
            print("   修复: grep 受影响符号的全项目调用点，确保每个都已适配。")
            print("   临时绕过: `vibe commit --no-verify`")
            return 8
        print()

    # 2.6 Auto-refresh plan digest for changed specs (2026-07-13g: R-plan-auto-refresh).
    # When a commit includes spec file changes, the plan digest headers
    # become stale immediately. Refresh them silently before the commit
    # lands so that doctor/next do not report false-positive stale-plan issues.
    # This is best-effort: if a plan doesn't exist or refresh fails, we
    # log a warning and continue — we never block the commit.
    _changed_specs_for_commit = _changed_files_for_plan_refresh(project_root, staged_only, paths)
    if _changed_specs_for_commit:
        print()
        print(f"🔄 自动刷新 plan digest ({len(_changed_specs_for_commit)} specs, 2026-07-13g):")
        for _cs in _changed_specs_for_commit:
            _pf = os.path.join(project_root, ".agents", "plans", f"{_cs}.md")
            _sf = os.path.join(project_root, ".agents", "specs", f"{_cs}.md")
            # 2026-10-17: same invariant as step 2.7 — a terminal spec's
            # plan is a historical snapshot, so commit-time tooling must
            # not rewrite it even when that spec file is part of the
            # commit. Without this, a bulk edit across done specs would
            # reproduce the 273-plan noise through a different door.
            if os.path.exists(_pf):
                try:
                    if os.path.exists(_sf):
                        with open(_sf, encoding="utf-8") as _sfh:
                            if spec_is_terminal(_sfh.read()):
                                print(f"   ⏭️  {_cs}: 终态 spec, 跳过 plan digest 刷新")
                                continue
                    import subprocess as _sp2
                    _vibe_py = os.path.join(os.path.dirname(__file__), "vibe.py")
                    _r = _sp2.run(
                        ["python3", _vibe_py, "plan", project_root, _cs, "--refresh-digest-only"],
                        capture_output=True, text=True, timeout=30,
                    )
                    if _r.returncode == 0:
                        print(f"   ✅ {_cs}")
                    else:
                        _err = _r.stderr.strip()[:120] if _r.stderr else "unknown"
                        print(f"   ⚠️  {_cs}: {_err}")
                except Exception as _e:
                    print(f"   ⚠️  {_cs}: {_e}")
            else:
                print(f"   ℹ️  {_cs}: 无 plan 文件, 跳过")
        print()

    # 2.7 Auto-refresh plan digest for project guidance changes (2026-07-14c).
    # When .agents/rules/, AGENTS.md, or workflow.json change, all plan
    # digests become stale. Refresh them silently before commit lands.
    # This is best-effort: if refresh fails, log warning and continue.
    def _has_project_guidance_changes() -> bool:
        """Detect if commit includes project guidance files."""
        guidance_prefixes = (
            ".agents/rules/",
            ".agents/checklists/",
            "AGENTS.md",
            ".agents/workflow.json",
        )
        for fpath in _changed_file_paths(project_root, staged_only, paths):
            for prefix in guidance_prefixes:
                if fpath.startswith(prefix) or fpath == prefix:
                    return True
        return False

    if _has_project_guidance_changes():
        print()
        print("🔄 project guidance 变化 — 自动刷新所有 plan digest (2026-07-14c):")
        plans_dir = os.path.join(project_root, ".agents", "plans")
        specs_dir = os.path.join(project_root, ".agents", "specs")
        refreshed = 0
        changed_plans: list[str] = []
        if os.path.exists(plans_dir):
            for plan_file in os.listdir(plans_dir):
                if not plan_file.endswith(".md"):
                    continue
                spec_name = plan_file[:-3]
                spec_file = os.path.join(specs_dir, f"{spec_name}.md")
                if not os.path.exists(spec_file):
                    continue
                # 2026-10-17: terminal specs are historical snapshots.
                # Rewriting their plan headers on every guidance edit is
                # pure noise — a real incident turned an AGENTS.md edit
                # into a 273-file commit (261 of them already-done specs).
                # Only live specs keep tracking the current digest.
                try:
                    with open(spec_file, encoding="utf-8") as _sh:
                        if spec_is_terminal(_sh.read()):
                            continue
                except OSError:
                    continue
                try:
                    import subprocess as _sp3
                    _vibe_py = os.path.join(os.path.dirname(__file__), "vibe.py")
                    _r = _sp3.run(
                        ["python3", _vibe_py, "plan", project_root, spec_name, "--refresh-digest-only"],
                        capture_output=True, text=True, timeout=30,
                    )
                    if _r.returncode == 0:
                        refreshed += 1
                        # 2026-10-08 (S4): only a refresh that actually wrote
                        # something may enter this commit. A digest that was
                        # already current prints "未修改" and leaves the file
                        # alone, so it must not be staged even when the file
                        # happens to be dirty for unrelated reasons.
                        if "未修改" not in (_r.stdout or ""):
                            changed_plans.append(
                                os.path.join(".agents", "plans", plan_file)
                            )
                        print(f"   ✅ {spec_name}")
                    else:
                        _err = _r.stderr.strip()[:120] if _r.stderr else "unknown"
                        print(f"   ⚠️  {spec_name}: {_err}")
                except Exception as _e:
                    print(f"   ⚠️  {spec_name}: {_e}")
        if refreshed == 0:
            print("   ℹ️  无 plan 文件需要刷新")
        else:
            print(f"   共刷新 {refreshed} 个 plan digest")
            # 20260714h: refreshed plans must enter this commit, otherwise
            # they stay dirty forever. 2026-10-08 (S4): stage ONLY the files
            # this refresh wrote, never the whole plans/ directory. Sweeping
            # the dir turned any commit that touched AGENTS.md /
            # .agents/rules/ / workflow.json into a bulk commit: a real
            # incident had 18 selected files expand to 213 because 195
            # unrelated plans were dragged in, which also violated R8.46
            # (no batch .agents/ commits) from inside the tool itself.
            if not changed_plans:
                print("   ℹ️  本次刷新没有写入任何 plan, 不 stage")
            elif _scope_declared:
                # 2026-10-08 (S4): the agent declared the file set
                # (--paths / --staged / pre-existing index). Refreshed
                # plans are outside that declaration, so adding them here
                # is the exact scope-widening bug (18 selected files ->
                # 213 committed). Leave them dirty and say so; the agent
                # can stage them explicitly or pick them up in a later
                # full commit.
                print(
                    f"   ℹ️  本次是 scoped commit (--paths/--staged/已 staged); "
                    f"{len(changed_plans)} 个 plan digest 已刷新但不在本次范围, 不自动 stage:"
                )
                for _cp in changed_plans:
                    print(f"      - {_cp}")
                print("      如需一并提交: 显式 `git add <plan>`; 或之后跑一次全量 commit")
            else:
                try:
                    import subprocess as _sp4
                    _r2 = _sp4.run(
                        ["git", "add", "--"] + changed_plans,
                        cwd=project_root, capture_output=True, text=True, timeout=10,
                    )
                    if _r2.returncode == 0:
                        print(
                            f"   📦 已 stage {len(changed_plans)} 个本次改写的 plan "
                            f"(未扩大提交范围)"
                        )
                except Exception as _e:
                    print(f"   ⚠️  stage refreshed plans 失败: {_e}")
        print()


    # 2.8 Auto-sync bug ledger when .agents/bugs/ files change (2026-07-14g).
    # If workflow.json bugs.ledger is enabled, any change to bug ledger
    # files triggers an automatic sync to keep INDEX consistent.
    def _has_bug_ledger_changes() -> bool:
        if not workflow.get("bugs", {}).get("ledger"):
            return False
        ledger_prefixes = (
            ".agents/bugs/",
        )
        for fpath in _changed_file_paths(project_root, staged_only, paths):
            for prefix in ledger_prefixes:
                if fpath.startswith(prefix):
                    return True
        return False

    if _has_bug_ledger_changes():
        print()
        print("🔄 bug ledger 变化 — 自动同步 BUG_INDEX (2026-07-14g):")
        bugs_dir = os.path.join(project_root, ".agents", "bugs")
        sync_script = os.path.join(bugs_dir, "sync_ledger.py")
        if os.path.exists(sync_script):
            try:
                import subprocess as _sp3
                _r = _sp3.run(
                    ["python3", sync_script, "--apply"],
                    capture_output=True, text=True, timeout=30,
                )
                if _r.returncode == 0:
                    print(_r.stdout[-500:])
                else:
                    _err = _r.stderr.strip()[:200] if _r.stderr else "unknown"
                    print(f"   ⚠️  sync failed: {_err}")
            except Exception as _e:
                print(f"   ⚠️  sync failed: {_e}")
        else:
            print("   ℹ️  sync_ledger.py 不在项目 (skip)")
        # Auto-stage synced bug ledger files (20260714h: same pattern as 2.7).
        # 2026-10-08 (S4): same scope rule as 2.7 — a declared-scope commit
        # must not widen to the whole .agents/bugs/ directory. Sibling
        # instance of the plan-directory sweep.
        if _scope_declared:
            print(
                "   ℹ️  本次是 scoped commit; bug ledger 已同步但不在本次范围, 不自动 stage"
            )
            print("      如需一并提交: 显式 `git add .agents/bugs/`; 或之后跑一次全量 commit")
        else:
            try:
                import subprocess as _sp5
                _r3 = _sp5.run(
                    ["git", "add", bugs_dir],
                    cwd=project_root, capture_output=True, text=True, timeout=10,
                )
                if _r3.returncode == 0:
                    print("   📦 已 stage synced bug ledger 进本次 commit")
            except Exception as _e:
                print(f"   ⚠️  stage bug ledger 失败: {_e}")
        print()

    # 3. Commit — hand off to git, with Rule 53 trailer
    # Adding a git trailer so doctor can detect commits that bypassed
    # vibe commit (raw `git commit` won't have this trailer).
    print("✅ Verify 全通过" + (" + 调用点覆盖通过" if call_site_commands else "") + "，转交 git commit")
    trailer_key = "quick" if quick else "yes"

    # 2026-07-22 (Improvement A+B): write COMMIT_EDITMSG with full message
    # so project-level pre-commit hooks (R8.43, R-D-63) can read it.
    # Previously used git commit -m which doesn't populate COMMIT_EDITMSG.
    commit_message = _extract_commit_message(commit_argv)
    # 2026-07-29: fallback to marker message if step 2 didn't repeat -m
    if not commit_message and _marker_commit_message:
        commit_message = _marker_commit_message

    # 2026-07-22 (Improvement B): auto-add spec: <name> trailer
    # 2026-11-30: 用 active（含 review）而非仅 in-progress —— review 态的
    # spec 返工时也该被自动标记，否则 agent 得手写 trailer（容易漏）。
    if not re.search(r"spec[:\s]+[a-z0-9-]+", commit_message, re.IGNORECASE):
        in_progress_specs = _get_active_specs(project_root)
        if len(in_progress_specs) == 1:
            spec_name = in_progress_specs[0]
            spec_type = _spec_type(project_root, spec_name)
            _subject_line = (commit_message.split("\n", 1)[0] or "").strip()
            if spec_type in ("bug-fix", "bug"):
                if re.match(r"^(?:fix|bug)[:(]", _subject_line, re.IGNORECASE) or re.match(
                    r"^(?:fix|bug)-[a-z0-9]", _subject_line, re.IGNORECASE,
                ):
                    commit_message = commit_message + "\n\nspec: " + spec_name
            elif spec_type in ("feature", "feat"):
                if re.match(r"^feat[:(]", _subject_line, re.IGNORECASE):
                    commit_message = commit_message + "\n\nspec: " + spec_name
            else:
                # Generic specs: keep legacy auto-add behavior.
                commit_message = commit_message + "\n\nspec: " + spec_name
        elif len(in_progress_specs) > 1:
            prefix_match = re.match(r"\w+\(([\w-]+)\)", commit_message)
            if prefix_match:
                prefix = prefix_match.group(1)
                matched = [s for s in in_progress_specs if s.startswith(prefix)]
                if len(matched) == 1:
                    commit_message = commit_message + "\n\nspec: " + matched[0]

    # Build full commit message with trailers
    full_message = commit_message + "\n\n"
    if reviewed and not quick and not no_verify and review_summary.strip():
        full_message += "Review-Summary: " + review_summary.strip() + "\n"
        _sibling_match = re.search(
            r"(?:Sibling-Bug-Scan|同类问题|同根因|同类位置)\s*[:：]\s*([^\n]+)",
            review_summary,
            re.IGNORECASE,
        )
        if _sibling_match:
            full_message += "Sibling-Bug-Scan: " + _sibling_match.group(1).strip() + "\n"
    full_message += "Vibe-Commit: " + trailer_key
    if verify_exception:
        full_message += "\nVerify-Crash: " + type(verify_exception).__name__
    if no_spec_reason.strip():
        # 2026-11-14: auditable exemption for the no-spec commit gate.
        # `git log | grep No-Spec-Reason` exposes every bypass, mirroring
        # the Vibe-Commit=no-verify audit pattern.
        full_message += "\nNo-Spec-Reason: " + no_spec_reason.strip()
    if trivial_kind:
        # 2026-12-03: the sanctioned trivial lane is itself auditable — the kind
        # is in the message, so `git log --grep 'Trivial-Kind:'` lists every
        # commit that skipped the spec flow, and reviewers can spot an
        # over-broad use (e.g. Trivial-Kind: config on a 300-line diff).
        full_message += "\nTrivial-Kind: " + trivial_kind

    # 2026-12-04: 空 message 会一路走到「Generic specs 自动补 spec: <name>」分支，
    # 而那一刻 commit_message 是空串 → 结果是 "\n\nspec: <name>"，git 去掉前导
    # 空行后**整条提交信息的 subject 就是 `spec: <name>`**。实测（第 4 组复盘
    # §5）这类「垃圾 commit」真的发生过：作者以为 -F 的文件生效了，实际没有。
    # 这里在写 COMMIT_EDITMSG 之前拦下：subject 只有自动补的那句 = 没有主题。
    _probe_subject = next(
        (ln.strip() for ln in (commit_message or "").splitlines() if ln.strip()), ""
    )
    if not _probe_subject or re.fullmatch(
        r"spec:\s*[A-Za-z0-9._-]+", _probe_subject
    ):
        print("🔒 提交信息没有主题（只有自动补的 `spec: <name>`）。")
        print("   常见原因：`-F <file>` 指向的文件不存在/不可读，或 `-m` 传了空串。")
        print("   修法：给一条真实主题，例如")
        print('     vibe commit <project> -m "fix(hook): 补齐 .ledger 断言"')
        print("   （不自动替你编一个主题：那样的提交在 git log 里无法回溯）")
        print("<!-- vibe:commit_empty_subject: blocked -->")
        return 15

    # Write COMMIT_EDITMSG (lets pre-commit hooks read the full message)
    commit_editmsg_path = _resolve_commit_editmsg_path(project_root)
    try:
        with open(commit_editmsg_path, "w", encoding="utf-8") as f:
            f.write(full_message + "\n")
    except OSError:
        pass  # Non-critical; commit will still work via -m fallback

    # Use -F to commit (reads from COMMIT_EDITMSG, hooks can access it)
    # Strip -m from commit_argv (we use -F instead), keep other flags
    filtered_argv = []
    _skip_next = False
    for _i, _arg in enumerate(commit_argv):
        if _skip_next:
            _skip_next = False
            continue
        if _arg == "-m":
            _skip_next = True
            continue
        filtered_argv.append(_arg)
    # Consume the step-1 marker only after `git commit` actually lands.
    # History of this ordering:
    #   - v1 deleted the marker on read, so ANY step-2 failure forced a
    #     step-1 rerun.
    #   - v2 moved the consumption here ("every gate passed"), but that is
    #     still before the commit itself runs. A project pre-commit hook
    #     rejecting the commit therefore consumed the marker, and the
    #     natural retry (step 2 with a fixed --review-summary) was then
    #     reported as `skipped_step1` — a misattribution that cost one
    #     project 10+ rounds of rewriting the summary (2026-10-20).
    #   - v3 (this) clears on success only. A hook refusal keeps the marker
    #     valid, so the retry is a plain step 2 and the hook's own message
    #     stays the headline. TTL (30 min) + project_root binding still
    #     bound the marker's lifetime.
    trailer_argv = ["git", "commit", *filtered_argv, "-F", commit_editmsg_path]
    commit_env = {**os.environ, "VIBE_INTERNAL_COMMIT": "1"}
    completed = _run_git_commit(
        trailer_argv,
        project_root,
        commit_env,
        editmsg_path=commit_editmsg_path,
    )
    if completed.returncode == 0:
        _clear_review_marker(project_root)
    # Rule 53c: --quick skips agent self-review AND vibe review won't auto-trigger.
    # Rule 53d: write pending review marker so vibe next/status can remind later.
    if completed.returncode == 0 and (quick or no_verify):
        short_hash = _get_commit_short_hash(project_root)
        bypass_type = "quick" if quick else "no-verify"
        # Get staged file list for the marker
        rc_f, files_out, _ = _run(["git", "diff", "--cached", "--name-only"], project_root)
        staged_files = files_out.strip().splitlines() if rc_f == 0 else []
        _write_pending_review_marker(
            project_root, short_hash, bypass_type,
            reason="", files=staged_files,
        )
        print()
        if quick:
            print("⚠️  Rule 53c: --quick 跳过了 agent 自审，且 vibe review 不会自动触发。")
            print("   两道审查防线同时失效: 自审 (step 1 diff 审查) + 独立审查 (sub-agent)。")
            print("   业务代码建议补跑: vibe review <project_root> <spec_name>")
            print("<!-- vibe:commit_rule53c_advisory: quick_both_defenses_down -->")
        print("⚠️  Rule 53d: 此 commit 跳过了 review gate，已记录到 pending review marker。")
        print("   下次 vibe next / vibe status 会提醒补跑 vibe review。")
        print("<!-- vibe:commit_rule53d_marker: written -->")
    if completed.returncode == 0:
        _advise_version_bump_if_needed(project_root)
        _advise_impl_trace_hygiene(project_root)
    return completed.returncode


# S2 (SKILL-PROPOSAL-20261103-DONE-BUT-NOT-CLOSED): 2/7 "done but not
# closed" commits had no spec: trailer at all, so git-based implementation
# ownership search (R8.43 / impl-trace probing) can never find them.
_IMPL_HYGIENE_BUSINESS_PREFIXES = (
    "app/", "backend/", "frontend/", "scripts/", "android/",
)
_IMPL_HYGIENE_TRAIL_RE = re.compile(r"^spec:\s*\S+", re.MULTILINE)


def _advise_impl_trace_hygiene(project_root: str) -> None:
    """Post-commit advisory: business code without a spec: trailer, or a
    trailer pointing at a spec that never entered in-progress.

    Non-blocking by design — it reminds, it does not gate (the commit is
    already made; blocking belongs to the pre-commit spec-matching gate).
    """
    try:
        rc_msg, msg_out, _ = _run(["git", "log", "-1", "--format=%B"], project_root)
        rc_files, files_out, _ = _run(
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"],
            project_root,
        )
        if rc_msg != 0 or rc_files != 0:
            return
        message = msg_out
        files = [f.strip() for f in files_out.splitlines() if f.strip()]
    except Exception:  # noqa: BLE001 — advisory must never fail the commit
        return
    business_touched = any(
        f.startswith(p) for f in files for p in _IMPL_HYGIENE_BUSINESS_PREFIXES
    )
    trailer = _IMPL_HYGIENE_TRAIL_RE.search(message)
    if business_touched and not trailer:
        print("ℹ️  本次提交触碰了业务代码但未写 `spec: <name>` trailer —— 后续无法用 git "
              "检索实现归属（R8.43），也进不了「做完没关」探测。建议下不为例。")
        print("<!-- vibe:commit_impl_hygiene: missing_spec_trailer -->")
        return
    if not trailer:
        return
    match = re.search(r"^spec:\s*([A-Za-z0-9._-]+)[ \t]*$", message, re.MULTILINE)
    if not match:
        return
    spec_name = match.group(1)
    spec_file = os.path.join(project_root, ".agents", "specs", spec_name + ".md")
    if not os.path.isfile(spec_file):
        return
    try:
        with open(spec_file, encoding="utf-8") as handle:
            status_match = re.search(
                r"^>\s*状态:\s*(\S+)",
                strip_html_comments(handle.read()),
                re.MULTILINE,
            )
    except OSError:
        return
    status = status_match.group(1) if status_match else "unknown"
    if status in {"draft", "spec-ready"}:
        print(f"ℹ️  trailer 指向的 spec `{spec_name}` 状态仍是 {status} —— 实现应发生在 "
              f"in-progress。请补推进（vibe advance {spec_name} in-progress）或说明原因，"
              "否则它会以「做完没关」姿态挂在队列里。")
        print("<!-- vibe:commit_impl_hygiene: spec_never_entered_in_progress -->")


def _advise_version_bump_if_needed(project_root: str) -> None:
    """Skill-repo only: if HEAD is not a VERSION bump commit, advise.

    2026-09-21 (candidate E): landing a feature commit in the Skill repo
    without bumping VERSION makes every consumer's `vibe upgrade` report
    a false 'up to date' (drift). This used to surface only after
    SkillVersionDrift tests went red or doctor warned. Surfacing it right
    after a successful commit turns a delayed diagnosis into a one-line
    action (`vibe version-bump`).
    """
    # Only the Skill repo owns the VERSION-drift contract. A consumer
    # project may keep an unrelated VERSION file; advising it to run
    # `vibe version-bump` there would be misleading. Require the Skill
    # layout: SKILL.md + a scripts/vibe.py sibling.
    if not os.path.isfile(os.path.join(project_root, "SKILL.md")):
        return
    if not os.path.isfile(os.path.join(project_root, "scripts", "vibe.py")):
        return
    version_file = os.path.join(project_root, "VERSION")
    if not os.path.isfile(version_file):
        return
    tag = _get_commit_short_hash(project_root)
    if not tag:
        return
    try:
        with open(version_file, encoding="utf-8") as handle:
            current = handle.read().strip()
    except OSError:
        return
    if current.startswith(tag):
        return  # this commit IS the bump
    print()
    print("\U0001f4a1 Skill VERSION 未随本次 commit bump (Rule 52 / 2026-09-21 candidate E):")
    print(f"   HEAD={tag} 但 VERSION='{current}'")
    print("   消费者 `vibe upgrade` 会误报 'up to date'，直到下一次 bump。")
    print("   修复: 跑 `vibe version-bump`（会写入 <HEAD>-<slug> 并单独提交）。")
    print("<!-- vibe:version_bump_reminder: head=" + tag + " -->")



def _audit_paths_logical_unit(paths):
    """2026-07-10 advisory #5: commit --paths 含多个独立逻辑单元文件时 WARN.

    motive: Rule 53 要求"每批改动应该是一个逻辑单元", 但 --paths
    接受任意路径列表, agent 容易把 spec fix + 无关 candidate 文档
    混在同一 commit。

    识别规则: 路径含 ≥2 个 `.agents/specs/<spec>.md` 或 ≥2 个
    `.agents/skill-upgrade-candidate*.md` 文件 → WARN。混合 spec +
    candidate 也 WARN。
    """
    import re as _re
    spec_re = _re.compile(r"\.agents/specs/[^/]+\.md$")
    cand_re = _re.compile(r"\.agents/skill-upgrade-candidate[^/]*\.md$")
    specs = [p for p in paths if spec_re.search(p)]
    cands = [p for p in paths if cand_re.search(p)]
    warnings = []
    if len(specs) >= 2:
        warnings.append(
            f"--paths 含 {len(specs)} 个 spec 文件: 这是 {len(specs)} 个独立逻辑单元, "
            "建议按 spec 拆分 commit (vibe commit --paths <spec 相关路径>): "
            + ", ".join(specs)
        )
    if len(cands) >= 2:
        warnings.append(
            f"--paths 含 {len(cands)} 个 skill 升级候选文档: 这是 {len(cands)} 个独立逻辑单元, "
            "建议按候选文档拆分 commit: " + ", ".join(cands)
        )
    elif specs and cands:
        warnings.append(
            f"--paths 含 spec 改动与 candidate 文档 ({len(cands)}), 可能是两个逻辑单元: "
            "spec 相关: " + ", ".join(specs) +
            "; candidate: " + ", ".join(cands)
        )
    return warnings


def _spec_is_bug_fix(project_root: str, spec_name: str) -> bool:
    """True when the spec declares bug-fix / bug type."""
    spec_path = os.path.join(
        project_root, ".agents", "specs", spec_name + ".md"
    )
    try:
        with open(spec_path, encoding="utf-8") as handle:
            text = handle.read()
        return bool(re.search(
            r">\s*类型:\s*(bug-fix|bug)\b", text, re.IGNORECASE,
        ))
    except OSError:
        return False


def _spec_type(project_root: str, spec_name: str) -> str:
    """Return the spec's `> 类型:` value (lowercase) or empty string."""
    spec_path = os.path.join(
        project_root, ".agents", "specs", spec_name + ".md"
    )
    try:
        with open(spec_path, encoding="utf-8") as handle:
            text = handle.read()
        # 单一解析入口（2026-11-23）—— 旧写法无行首锚点，与 workflow_state 口径不一致
        return parse_spec_type(text)
    except OSError:
        return ""


def _is_bug_fix_commit(
    project_root: str, commit_message: str, commit_argv: list[str],
) -> bool:
    """True only when this commit is clearly for a bug fix.

    Deliberately narrow to avoid blocking unrelated commits while a
    bug-fix spec is in progress. A feature/docs commit that merely
    mentions "fix-" in a path or runs during a bug-fix spec must NOT
    be swept in.

    Detection:
    1. Commit subject starts with fix(...) / fix: / fix-<name> / bug(...)
    2. The message references an in-progress bug-fix spec by name
       (catches relabeling a bug fix as feat while keeping its spec)
    """
    subject = (commit_message.split("\n", 1)[0].strip() or " ".join(commit_argv))
    if re.match(r"^(?:fix|bug)[:(]", subject, re.IGNORECASE):
        return True
    if re.match(r"^(?:fix|bug)-[a-z0-9]", subject, re.IGNORECASE):
        return True
    # 2026-11-30: 用 active（含 review）—— bug-fix spec 在 review 态返工时
    # 仍应被识别为 bug-fix commit（否则跳过 bug-fix 的额外 verify 门禁）。
    in_progress = _get_active_specs(project_root)
    for spec_name in in_progress:
        if not _spec_is_bug_fix(project_root, spec_name):
            continue
        if f"spec: {spec_name}" in commit_message:
            return True
        # Exact token match, not substring: "fix-version" must not match
        # "fix-versioned" or "chore: bump fix-version-notes".
        if re.search(
            rf"(?<![a-zA-Z0-9-]){re.escape(spec_name)}(?![a-zA-Z0-9-])",
            commit_message,
        ):
            return True
    return False



def _extract_commit_message(commit_argv: list[str]) -> str:
    """Extract commit message from git commit argv.

    Handles `-m "msg"`, `-m"msg"`, `--message=msg`, `--message msg`.
    Returns empty string if no message flag found (agent will be prompted
    by git itself for an editor-based message — drift advisory silently
    skips in that case).
    """
    msg_parts: list[str] = []
    i = 0
    while i < len(commit_argv):
        arg = commit_argv[i]
        if arg in ("-m", "--message") and i + 1 < len(commit_argv):
            msg_parts.append(commit_argv[i + 1])
            i += 2
        elif arg.startswith("-m") and len(arg) > 2:
            # -m"msg" or -mmsg
            msg_parts.append(arg[2:])
            i += 1
        elif arg.startswith("--message="):
            msg_parts.append(arg[len("--message="):])
            i += 1
        else:
            i += 1
    return " ".join(msg_parts)


def _check_inbox_drift_advisory(commit_argv: list[str], project_root: str) -> list[str]:
    """Detect commit message references fix-<name> but inbox row still [ ].

    Returns list of fix names that have unclosed inbox rows. Empty list
    means no drift (or feature disabled, or no inbox file).

    Rule 65 opt-in: only fires when workflow.json.bugs.inbox = True.
    """
    workflow_path = os.path.join(project_root, ".agents", "workflow.json")
    if not os.path.exists(workflow_path):
        return []
    try:
        import json as _json
        with open(workflow_path, encoding="utf-8") as f:
            workflow = _json.load(f)
    except (OSError, _json.JSONDecodeError):
        return []
    bugs = (workflow or {}).get("bugs", {})
    if not bugs.get("inbox", False):
        return []

    message = _extract_commit_message(commit_argv)
    if not message:
        return []
    # Find fix-<name> tokens in the commit message.
    # Three forms recognised (all map to inbox rows that say "fix-<name>"):
    #   - explicit: fix-clipboard-catch / fix_clipboard_catch
    #   - conventional commits: fix(clipboard-catch) / fix[clipboard-catch]
    #   - conventional commits underscore: fix(clipboard_catch)
    # The conventional-commits form is reconstructed as "fix-<name>" so it
    # matches the inbox row format.
    fix_names: list[str] = []
    for raw_match in re.finditer(
        r"fix[-_]([A-Za-z][\w-]+)|fix\(([A-Za-z][\w-]+)\)",
        message,
        re.IGNORECASE,
    ):
        # Two capture groups: alt-1 captures fix-X / fix_X, alt-2 captures fix(X).
        captured = raw_match.group(1) or raw_match.group(2)
        if captured:
            # Reconstruct canonical fix-<name> form (dash separator).
            fix_names.append("fix-" + captured.replace("_", "-"))
        else:
            # Already in fix-<name> form (alt-2 path that consumed only one char).
            fix_names.append(raw_match.group(0).replace("_", "-"))
    if not fix_names:
        return []

    inbox_path = os.path.join(project_root, ".agents", "bug-inbox.md")
    if not os.path.exists(inbox_path):
        return []

    try:
        with open(inbox_path, encoding="utf-8") as f:
            inbox_content = f.read()
    except OSError:
        return []

    unclosed: list[str] = []
    for fix_name in fix_names:
        # Normalize: fix_clipboard_catch → fix-clipboard-catch (matches inbox rows).
        # Keep both forms to handle agent that mixes separators.
        candidates = {fix_name, fix_name.replace("_", "-"), fix_name.replace("-", "_")}
        for cand in candidates:
            # Find a - [ ] (open) row mentioning this fix name.
            pattern = r"^-\s*\[\s*\]\s*[^\n]*?" + re.escape(cand) + r"[^\n]*$"
            if re.search(pattern, inbox_content, re.MULTILINE | re.IGNORECASE):
                unclosed.append(fix_name)
                break
    return unclosed


def _print_paths_logical_unit_warnings(paths):
    warnings = _audit_paths_logical_unit(paths)
    if not warnings:
        return
    print()
    print("⚠️  --paths 逻辑单元 advisory (Rule 53 + 2026-07-10 #5 commit-logical-unit):")
    for w in warnings:
        print(f"   - {w}")
    print("<!-- vibe:commit_logical_unit_advisory: surfaced -->")


def _parse_manual_argv(argv: list[str]) -> tuple[list[str], dict]:
    """Pull vibe-specific flags out of the argv list.

    Manual argv parsing: argparse.REMAINDER swallows --no-verify into
    git_args, so we cannot rely on argparse for the flag. Same applies
    to --staged and --paths.

    Returns (cleaned_argv, state_dict). Tests exercise this directly.
    """
    no_verify = False
    no_verify_reason = ""
    no_async_gate = False
    staged_only = False
    full_verify = False
    print_full_diff = False
    reviewed = False
    quick = False
    trivial_kind = ""
    paths: list[str] = []
    review_summary = ""
    no_spec_reason = ""
    preflight = False
    cleaned: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--no-verify":
            no_verify = True
            i += 1
            # 2026-07-12b: optional inline reason for audit trail. Bare
            # `--no-verify` (no reason) remains valid for backward compat
            # but emits an advisory hint pointing to the audit-friendly
            # `--no-verify "<reason>"` form below. Consume the next
            # token only if it doesn't look like a flag.
            if i < len(argv) and not argv[i].startswith("-"):
                no_verify_reason = argv[i]
                i += 1
            continue
        if a == "--preflight":
            preflight = True
            i += 1
            continue
        if a == "--no-spec-reason":
            # 2026-11-14: exemption for the no-spec commit gate. The
            # reason is mandatory in spirit — a bare flag is allowed but
            # useless (nothing to audit), so consume the next token when
            # it doesn't look like a flag, mirroring --no-verify.
            i += 1
            if i < len(argv) and not argv[i].startswith("-"):
                no_spec_reason = argv[i]
                i += 1
            continue
        if a == "--no-async-gate":
            no_async_gate = True
            i += 1
            continue
        if a == "--staged":
            staged_only = True
            i += 1
            continue
        if a == "--full-diff":
            print_full_diff = True
            i += 1
            continue
        if a == "--reviewed":
            reviewed = True
            i += 1
            continue
        if a == "--quick":
            quick = True
            i += 1
            continue
        if a == "--trivial-kind":
            i += 1
            if i >= len(argv):
                print("❌ --trivial-kind 需要取值: " + " | ".join(TRIVIAL_KINDS))
                return cleaned, {"fatal": "--trivial-kind 缺少取值"}
            trivial_kind = argv[i].strip().lower()
            i += 1
            continue
        if a == "--full-verify":
            full_verify = True
            i += 1
            continue
        if a == "--review-summary":
            # The next token is the literal summary text (do NOT split
            # on spaces — the summary may contain spaces). Empty string
            # is allowed here so the enforcement block can reject it
            # with a clear error.
            i += 1
            if i < len(argv):
                review_summary = argv[i]
                i += 1
            continue
        if a == "--review-summary-file":
            # C1: Read review summary from file to avoid shell escaping
            # issues (backticks, $(), ${}, etc.)
            i += 1
            if i < len(argv):
                rsf_path = argv[i]
                i += 1
                try:
                    with open(rsf_path, encoding="utf-8") as rsf:
                        review_summary = rsf.read().strip()
                except OSError as e:
                    # 2026-11-15 contract fix: this function returns
                    # (cleaned, state); the old bare `return 1` broke the
                    # tuple contract and run()'s unpack raised TypeError,
                    # burying the real message in a traceback. Report via
                    # state["fatal"]; run() turns it into exit 2 (usage
                    # error). Absolute path included because a relative
                    # path from a subdirectory is hard to locate.
                    print(f"❌ --review-summary-file: cannot read {rsf_path}: {e}")
                    print(f"   (绝对路径: {os.path.abspath(rsf_path)})")
                    return cleaned, {
                        "fatal": f"--review-summary-file 无法读取: {rsf_path}",
                    }
            continue
        if a == "--paths":
            # Collect subsequent comma-separated tokens until the next
            # flag (anything starting with "-" — both long "--staged"
            # and short "-m"). Path lists can be passed as one CSV
            # string or as repeated tokens; both work.
            i += 1
            while i < len(argv) and not argv[i].startswith("-"):
                paths.extend(p for p in argv[i].split(",") if p)
                i += 1
            continue
        cleaned.append(a)
        i += 1
    if trivial_kind and trivial_kind not in TRIVIAL_KINDS:
        print(
            f"❌ --trivial-kind 取值无效: {trivial_kind}"
            f"（只接受 {' | '.join(TRIVIAL_KINDS)}）"
        )
        return cleaned, {"fatal": f"invalid --trivial-kind: {trivial_kind}"}
    state = {
        "no_verify": no_verify,
        "no_verify_reason": no_verify_reason,
        "no_async_gate": no_async_gate,
        "staged_only": staged_only,
        "full_verify": full_verify,
        "reviewed": reviewed,
        "quick": quick,
        "print_full_diff": print_full_diff,
        "trivial_kind": trivial_kind,
        "paths": paths,
        "review_summary": review_summary,
        "no_spec_reason": no_spec_reason,
        "preflight": preflight,
    }
    return cleaned, state


def _reason_is_substantive(reason: str, min_chars: int = 4) -> bool:
    """豁免理由是否含有可审计的实质内容。

    判据故意宽松——不是审查措辞，而是拦住纯占位符（`x`、`1`、`.`、`xxxx`）：
      · 去空白后至少 min_chars 个字符；
      · 至少含一个字母/数字/汉字；
      · 不能是同一个字符重复（`xxxx`、`....` 这类撑长度的写法）。

    阈值为什么是 4 而不是 8：中英文信息密度不同。`线上故障先修` 只有 6 个字符
    却是一个完整理由，`hotfix` 也只有 6。2026-12-04 首版用 8 字符，实测把
    `紧急修复`(4)、`修线上`(3)、`hotfix`(6) 全部误拦 —— 比漏拦更糟，因为它
    逼人写废话凑长度，trailer 反而更没信息。

    为什么需要这道判定：`--no-spec-reason` 会跳过「业务代码必须有进行中 spec」
    这道硬门，理由只写进 `No-Spec-Reason` trailer 供人事后审计。单字符理由
    让 trailer 变成形式，`git log | grep No-Spec-Reason` 看不出任何东西。
    """
    text = (reason or "").strip()
    if len(text) < min_chars:
        return False
    if not re.search(r"[0-9A-Za-z\u4e00-\u9fff]", text):
        return False
    # 同一字符重复（xxxx / .... / ----）不算内容
    return len(set(text)) > 1


def _unreadable_message_file(argv: list[str]) -> str:
    """返回 `-F/--file` 指向但读不到的文件路径（没有则空串）。

    2026-12-04：`_extract_commit_message` 只认 `-m`，`-F` 从来没被解析，所以
    `vibe commit . -F /tmp/typo.txt` 静默通过 step 1（marker 里 message 为空），
    step 2 于是把「自动补的 spec: <name>」当成整条提交信息提交。实测复现。
    git 本身对缺失的 -F 会 fatal，但我们的 argv 会先经过自己组装，不能指望它。
    """
    i = 0
    while i < len(argv):
        arg = argv[i]
        path = ""
        if arg in ("-F", "--file") and i + 1 < len(argv):
            path = argv[i + 1]
            i += 2
        elif arg.startswith("--file="):
            path = arg[len("--file="):]
            i += 1
        elif arg.startswith("-F") and len(arg) > 2:
            path = arg[2:]
            i += 1
        else:
            i += 1
            continue
        # `-F -` 表示从 stdin 读，合法
        if path and path != "-" and not os.path.isfile(path):
            return path
    return ""


def run(argv: list[str]) -> int:
    """Entry point used by both the CLI and the vibe.py dispatcher.

    Thin wrapper: extract flag state via _parse_manual_argv() and hand
    off to commit(). Keeping parser isolated lets tests exercise argv
    handling without spinning up a full commit flow.
    """
    argv, state = _parse_manual_argv(argv)
    if len(argv) > 1:
        _bad_msg_file = _unreadable_message_file(argv[1:])
        if _bad_msg_file:
            print(f"❌ 提交信息文件不存在或不可读: {_bad_msg_file}")
            print("   `-F <file>` 指向的文件必须已存在——否则本次提交会没有主题，")
            print("   而工具只会补一句 `spec: <name>`，在 git log 里无法回溯。")
            print("   修法：先写出该文件，或直接用 `-m \"<主题>\"`。")
            return 2
    if state.get("fatal"):
        # Parser already printed the reason (e.g. --review-summary-file
        # unreadable). Usage-error exit, consistent with missing argv.
        return 2
    no_verify = state["no_verify"]
    no_verify_reason = state["no_verify_reason"]
    no_async_gate = state["no_async_gate"]
    staged_only = state["staged_only"]
    full_verify = state["full_verify"]
    reviewed = state["reviewed"]
    quick = state["quick"]
    print_full_diff = state["print_full_diff"]
    trivial_kind = state.get("trivial_kind", "")
    paths = state["paths"]
    review_summary = state["review_summary"]
    no_spec_reason = state["no_spec_reason"]


    if state.get("preflight"):
        # 只读预检：报出所有会拦的东西，不暂存、不跑 verify、不写 marker。
        import commit_preflight
        return commit_preflight.run_preflight(
            argv[0] if argv else ".",
            staged_only=staged_only,
            paths=paths or None,
            commit_message=_extract_commit_message(argv),
            no_verify=no_verify,
            no_verify_reason=no_verify_reason,
            quick=quick,
            trivial_kind=trivial_kind,
            no_spec_reason=no_spec_reason,
            full_verify=full_verify,
        )

    if not argv:
        print("Usage: vibe commit <project_root> [--staged | --paths p1,p2] "
              "[--no-verify] [--no-async-gate] [--full-verify] "
              "[--reviewed --review-summary '<text>'] [--quick] "
              "[--trivial-kind docs|config|agents-md] [git commit args...]")
        print()
        print("提示: review-summary 模板见 `vibe commit --help` (epilog 段)")
        print("      --trivial-kind: docs/config/agents-md 级改动的快道（免 spec/plan/独立评审；")
        print("      不免 commit 两步与 review-summary；碰可执行文件即被硬拒）")
        return 2
    if paths:
        _print_paths_logical_unit_warnings(paths)
    project_root = argv[0]
    git_args = argv[1:]

    # 2026-11-17 (S5): drop a stale COMMIT_EDITMSG before any gate can fail.
    # Otherwise a manual `git commit -F .git/COMMIT_EDITMSG` on the recovery
    # path reuses the previous commit's message (git aborts only on an EMPTY
    # message, which is exactly what we now leave behind).
    _reset_stale_editmsg(project_root)

    if no_verify:
        # 2026-12-04: bare `--no-verify` on runtime code is now BLOCKING.
        # Measured: 9/40 bypass commits had no reason at all, while SKILL.md
        # requires one — an escape hatch with no audit trail. Docs/config/tests
        # stay backward-compatible; runtime code must say why it skipped verify.
        if not no_verify_reason.strip():
            _hits = _bare_no_verify_runtime_hits(project_root)
            if _hits:
                print("🔒 --no-verify 必须带理由才能提交运行时代码（2026-12-04 起硬拦）：")
                for _f in _hits[:5]:
                    print(f"   · {_f}")
                if len(_hits) > 5:
                    print(f"   · … 还有 {len(_hits) - 5} 个")
                print("   用法: vibe commit --no-verify '<具体原因>' <git commit args...>")
                print("   理由会写进 Vibe-Commit trailer，doctor / retro 可追溯。")
                print("<!-- vibe:commit_no_verify_reason_reject -->")
                return 13
        # Rule 53b advisory: check if runtime code is being committed with --no-verify
        _check_rule53b_runtime_bypass(project_root, quick=False, no_verify=True, no_verify_reason=no_verify_reason)
        # Direct hand-off, no gate. Documented escape hatch. Stage
        # selection is also skipped: the user opted out of the full
        # vibe commit flow.
        #
        # Even when bypassing verify, we still inject a Review-Summary
        # trailer if --reviewed + --review-summary were passed — without
        # this the audit trail is broken (Agent "reviewed" but the claim
        # is invisible in git history). Vibe-Commit=no-verify distinguishes
        # this from a normal commit so doctor can detect the bypass.
        #
        # 2026-07-12b: --no-verify "<reason>" carries the reason into
        # the trailer so `git log | grep Vibe-Commit` exposes why each
        # bypass was used (audit completeness). Bare `--no-verify` is
        # still allowed (backward compat) but the gate below emits an
        # advisory hint to nudge toward the reason form.
        project_root = os.path.abspath(project_root)
        if not _is_git_repo(project_root):
            print("❌ 当前项目不是 git 仓库")
            return 1
        if paths:
            _run(["git", "reset", "HEAD"], project_root)
            _run(["git", "add", "--"] + paths, project_root)
        if no_verify_reason:
            trailer_value = f"Vibe-Commit=no-verify: {no_verify_reason}"
        else:
            trailer_value = "Vibe-Commit=no-verify"
            print(
                "⚠️  --no-verify used without reason: `git log | grep Vibe-Commit` "
                "won't show why this commit skipped review. Pass reason: "
                "`vibe commit --no-verify 'R53 bug short-name' ...` (advisory, "
                "不阻塞 commit)."
            )
        augmented_argv = [*git_args, "--trailer", trailer_value]
        if reviewed and review_summary.strip():
            augmented_argv.extend([
                "--trailer", f"Review-Summary={review_summary.strip()}",
            ])
        commit_env = {**os.environ, "VIBE_INTERNAL_COMMIT": "1"}
        completed = _run_git_commit(
            ["git", "commit", *augmented_argv],
            project_root,
            commit_env,
        )
        # Rule 53d: write pending review marker for --no-verify bypass
        if completed.returncode == 0:
            short_hash = _get_commit_short_hash(project_root)
            rc_f, files_out, _ = _run(["git", "diff", "--cached", "--name-only"], project_root)
            staged_files = files_out.strip().splitlines() if rc_f == 0 else []
            _write_pending_review_marker(
                project_root, short_hash, "no-verify",
                reason=no_verify_reason, files=staged_files,
            )
            print("⚠️  Rule 53d: 此 commit 跳过了 review + verify gate，已记录到 pending review marker。")
            print("   下次 vibe next / vibe status 会提醒补跑 vibe review。")
            print("<!-- vibe:commit_rule53d_marker: written -->")
        return completed.returncode

    return commit(
        project_root,
        git_args,
        staged_only=staged_only,
        paths=paths,
        full_verify=full_verify,
        reviewed=reviewed,
        no_verify=no_verify,
        quick=quick,
        trivial_kind=trivial_kind,
        review_summary=review_summary,
        no_async_gate=no_async_gate,
        no_spec_reason=no_spec_reason,
        print_full_diff=print_full_diff,
    )


def main() -> None:
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
