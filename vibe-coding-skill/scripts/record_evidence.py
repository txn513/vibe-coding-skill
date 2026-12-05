#!/usr/bin/env python3
from __future__ import annotations
"""Record typed verification, release, or observation evidence for a spec."""

import argparse
import os
import re
import shlex
import subprocess
import sys
from datetime import datetime, timezone

from common import (
    atomic_write,
    backup_file,
    command_digest,
    git_snapshot,
    project_context_digest,
    spec_ac_digest,
    spec_digest,
    validate_artifact_name,
)
from set_status import _acceptance_criteria_ids, _missing_acceptance_criteria_references
from workflow_state import configured_commands, ensure_workflow, spec_metadata
import retro_gap_scan

PHASES = {"verify", "release", "observe"}
RESULTS = {"passed", "failed", "not-applicable"}
PURPOSES = {"standard", "reproduction", "fix-regression"}
VIBE_OPTIONS_AFTER_COMMAND = {
    "--actor", "--role", "--configured", "--execute", "--no-execute",
    "--purpose", "--append", "--force-overwrite",
}


def _check_trigger_path_coverage(spec_content: str, evidence: str) -> None:
    """S2: If spec ACs contain trigger/degradation verbs but evidence only
    shows pytest pass, warn that the real path may not be tested."""
    # Detect trigger verbs OR degradation-path keywords in AC section
    trigger_match = re.search(
        r"(?:触发|调用|事件|trigger|invoke|回调|入口|hook|"
        r"when.*then|on.*event|after.*call)",
        spec_content, re.IGNORECASE
    )
    degradation_match = re.search(
        r"(?:降级|fallback|超时|timeout|缓存失效|过期|失效|"
        r"retry|重试|限流|rate.?limit|错误处理|error.?handler|"
        r"degrad|fail.?over|circuit.?break)",
        spec_content, re.IGNORECASE
    )

    if trigger_match:
        # Check if evidence is pytest-only with pass/exit=0
        has_pytest = bool(re.search(r"pytest", evidence, re.IGNORECASE))
        has_pass = bool(re.search(r"passed|exit\s*=?\s*0|PASS|全过|通过", evidence, re.IGNORECASE))
        has_real_path = bool(re.search(
            r"curl|http|request|client|integration|集成|e2e|"
            r"process_|handle_|on_|dispatch|endpoint",
            evidence, re.IGNORECASE
        ))
        if has_pytest and has_pass and not has_real_path:
            print("⚠️  AC 含触发类动词，但 evidence 仅跑 pytest 全过。")
            print("   建议: 确认测试覆盖了真实触发入口（如 process_* / handle_* / endpoint），")
            print("          而非仅测被触发函数本身。pytest 全过 ≠ 触发链路通。")
            print()

    if degradation_match:
        # Check if evidence mentions degradation/failure testing
        has_degradation_test = bool(re.search(
            r"timeout|超时|fallback|降级|fail|error|500|429|"
            r"retry|重试|mock.*error|patch.*fail|expired|过期",
            evidence, re.IGNORECASE
        ))
        if not has_degradation_test:
            print("⚠️  AC 含降级/fallback/超时类关键词，但 evidence 未提及降级路径测试。")
            print("   建议: 补充 degradation-path 测试（模拟超时/错误/限流场景），")
            print("          happy-path 全过 ≠ 降级路径正确。")
            print()

    # S3: detect "code existence" language in evidence (not behavior verification)
    existence_words = re.search(
        r"(?:代码存在|函数已加|文件已创建|已实现|grep.*found|"
        r"function.*exists|file.*exists|已添加|已定义|defined)",
        evidence, re.IGNORECASE
    )
    if existence_words:
        print("⚠️  evidence 使用了'代码存在'类结论，不等于行为验证。")
        print("   建议: 补充用户可感知的行为证据（curl 输出 / UI 截图 / 真实请求结果）。")
        print()


def _check_ghost_test_refs(project_root: str, evidence: str) -> None:
    """2026-08-06: backticked `test_*` refs in evidence must exist."""
    names = sorted({
        m.strip("`")
        for m in re.findall(r"`test_[A-Za-z0-9_]+`", evidence)
    })
    if not names:
        return
    skip_dirs = {
        ".git", ".venv", "venv", "node_modules", "__pycache__",
        "dist", "build", ".tox",
    }
    py_files = []
    for dirpath, dirnames, filenames in os.walk(project_root):
        dirnames[:] = [
            d for d in dirnames
            if d not in skip_dirs and not d.startswith(".")
        ]
        py_files.extend(
            os.path.join(dirpath, f)
            for f in filenames
            if f.endswith(".py")
        )
    if not py_files:
        return
    defined = set()
    for path in py_files:
        try:
            with open(path, encoding="utf-8", errors="ignore") as handle:
                defined.update(
                    re.findall(
                        r"^def\s+(test_[A-Za-z0-9_]+)",
                        handle.read(),
                        re.MULTILINE,
                    )
                )
        except OSError:
            continue
    missing = [name for name in names if name not in defined]
    if missing:
        print("⚠️  evidence 引用了不存在的测试名（幽灵证据防护，2026-08-06）:")
        for name in missing:
            print(f"   - `{name}` 未在项目 .py 文件中找到 `def {name}`")
        print("   建议: grep 验证测试名真实存在；如果测试已改名/删除，请同步修正 evidence 引用。")
        print(f"<!-- vibe:evidence_ghost_test_refs: missing={','.join(missing)} -->")
        print()


def _check_ui_evidence_mismatch(spec_content: str, evidence: str) -> None:
    """2026-08-06: UI ACs need user-visible evidence, not backend-only output."""
    ac_match = re.search(
        r"##\s*(?:验收标准|Acceptance Criteria)[\s\S]*?(?=\n##\s|\Z)",
        spec_content,
        re.IGNORECASE,
    )
    if not ac_match:
        return
    ac_text = ac_match.group(0)
    ui_ac = re.search(
        r"UI|界面|页面|前端|点击|显示|渲染|交互|弹窗|表单|按钮|"
        r"列表|视图|screenshot|playwright|browser",
        ac_text,
        re.IGNORECASE,
    )
    if not ui_ac:
        return
    ui_evidence = re.search(
        r"截图|screenshot|playwright|browser|浏览器|页面|DOM|window|"
        r"viewport|element|locator|click|cy\.|page\.|渲染|显示|UI",
        evidence,
        re.IGNORECASE,
    )
    if ui_evidence:
        return
    print("⚠️  AC 声明 UI/前端行为，但 evidence 未出现 UI 证据信号（截图/playwright/浏览器/页面/DOM 等）:")
    print("   建议: 补充用户可感知的 UI 证据，不要用后端 curl/pytest 输出代替 UI 行为验证。")
    print("<!-- vibe:evidence_ui_mismatch: advisory -->")
    print()


def _check_evidence_authenticity(purpose: str, evidence: str) -> None:
    """2026-08-09: evidence must show real output, not placeholders."""
    if not evidence:
        return
    placeholder = re.search(
        r"占位|placeholder|TODO|待补充|未运行|未记录|"
        r"待填|\.\.\.|\bN/A\b",
        evidence,
        re.IGNORECASE,
    )
    runtime_signal = re.search(
        r"\$\s|Exit\s*[:：]|PASSED|FAILED|AssertionError|Traceback|"
        r"HTTP/\d|curl|pytest|returncode|status\s*[:：]",
        evidence,
        re.IGNORECASE,
    )
    if placeholder:
        print("⚠️  evidence 包含占位符/未运行标记，不能作为真实验证证据：")
        print("   请补充真实命令输出或删除占位内容。")
        print("<!-- vibe:evidence_authenticity: placeholder -->")
        print()
        return
    if purpose in ("reproduction", "fix-regression") and not runtime_signal:
        print("⚠️  reproduction/fix-regression evidence 缺少真实运行输出（exit code / 异常 / HTTP 状态 / pytest 结果）:")
        print("   静态描述或“已记录”不证明行为真实发生，请补实际命令输出。")
        print("<!-- vibe:evidence_authenticity: missing_runtime -->")
        print()


def _check_observe_effectiveness(evidence: str) -> None:
    """2026-08-09: observe evidence must prove the new code is live."""
    if not evidence:
        return
    effect_signal = re.search(
        r"重启|restart|启动时间|start time|lstart|commit|git log|"
        r"缓存|cache|clear|清缓存|新代码|new code|解析|行为|生效",
        evidence,
        re.IGNORECASE,
    )
    health_only = re.search(
        r"HTTP/\d|200|OK|curl|健康|health",
        evidence,
        re.IGNORECASE,
    )
    if health_only and not effect_signal:
        print("⚠️  observe evidence 看起来只有健康检查，未证明服务运行新代码：")
        print("   请记录重启/启动时间对比/依赖新代码的请求/缓存清理等生效证据。")
        print("<!-- vibe:observe_effectiveness: health_check_only -->")
        print()


# 2026-12-03 (R4): verification-script bloat brake.
# Only shell/mjs count as "verification scripts" — .py/.js are product code and
# counting them would fire on every normal change.
_VERIFY_SCRIPT_EXTS = {".sh", ".bash", ".mjs"}
_BLOAT_MIN_SCRIPT_LINES = 50
_BLOAT_RATIO = 10


def _verification_script_bloat(project_root: str) -> str | None:
    """Advisory text when changed verify scripts dwarf the code change.

    Ratio = lines in CHANGED verify scripts / changed lines in non-.md, non-smoke
    files (`.agents/` excluded — governance artifacts are not the thing being
    verified). A docs/config-only change has ~0 code lines, so any 50+ line
    script trips it — which is the case that cost 3.5 hours.
    """
    import subprocess

    try:
        proc = subprocess.run(
            ["git", "diff", "HEAD", "--numstat"],
            cwd=project_root, capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None

    code_changed = 0
    script_files: list[str] = []
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        added, deleted, path = parts
        ext = os.path.splitext(path)[1].lower()
        # Verify scripts count wherever they live — the 2026-12-03 case had them
        # under .agents/.local/ and the evidence dir, so excluding .agents/ here
        # would have missed exactly the scripts that cost 3.5 hours.
        if ext in _VERIFY_SCRIPT_EXTS:
            script_files.append(path)
            continue
        # Governance artifacts and prose are not "the thing being verified".
        if path.startswith(".agents/") or path.endswith(".md"):
            continue
        try:
            code_changed += int(added) + int(deleted)
        except ValueError:      # binary files report "-"
            continue

    if not script_files:
        return None
    script_lines = 0
    for rel in script_files:
        try:
            with open(os.path.join(project_root, rel), encoding="utf-8") as fh:
                script_lines += sum(1 for _ in fh)
        except OSError:
            continue
    if script_lines < _BLOAT_MIN_SCRIPT_LINES:
        return None
    # A docs/config-only change is the case that hurts: code_changed == 0 makes
    # the ratio infinite, so compare against 1 rather than skipping.
    if script_lines < _BLOAT_RATIO * max(code_changed, 1):
        return None
    ratio = f"{script_lines // max(code_changed, 1)}x" if code_changed else "∞（本次无代码改动）"
    return (
        f"验证脚本相对改动过大：{len(script_files)} 个脚本共 {script_lines} 行，"
        f"而被验证的代码改动 {code_changed} 行（{ratio}）。"
    )


def record_evidence(
    project_root: str,
    spec_name: str,
    phase: str,
    result: str,
    evidence: str,
    actor: str = "",
    role: str = "",
    command: list[str] | None = None,
    configured: bool = False,
    purpose: str = "standard",
    execute: bool | None = None,
    append_mode: bool = False,
    force_overwrite: bool = False,
) -> str | None:
    spec_name = validate_artifact_name(spec_name, "规格名称")
    if phase not in PHASES:
        raise ValueError(f"无效阶段: {phase}")
    if result not in RESULTS and not command and not configured:
        raise ValueError(f"无效结果: {result}")
    if purpose not in PURPOSES:
        raise ValueError(f"无效证据用途: {purpose}")
    if phase != "verify" and purpose != "standard":
        raise ValueError("只有 verify 阶段支持证据用途")
    misplaced = misplaced_vibe_options(command or [])
    if misplaced:
        raise ValueError(
            "Vibe evidence options must appear before --command: "
            + ", ".join(misplaced)
        )
    evidence = " ".join(evidence.split())
    if not evidence and not command and not configured:
        raise ValueError("证据说明不能为空")

    # Skill-R-D-87 evidence discipline: advisory checks
    if evidence:
        # Check 1: does evidence reference an AC?
        has_ac_ref = bool(re.search(
            r"AC\d+|验收标准|成功标准|acceptance|criterion|behavio(u)?r",
            evidence, re.IGNORECASE
        ))
        # Check 2: does evidence contain execution output markers?
        has_execution_output = bool(re.search(
            r"exit code|stdout|stderr|passed|failed|PASS|FAIL|"
            r"pytest|curl|测试通过|测试结果|assert"
            r"|exit:\s*[0-9]|returncode|Exit:\s*[0-9]",
            evidence, re.IGNORECASE
        ))
        if not has_ac_ref:
            print("⚠️  evidence 描述未引用 AC 编号 (AC1/AC2/验收标准)。")
            print("   建议: 在描述中注明该证据证明了哪个验收标准。")
            print()
        if not has_execution_output and not command and not configured:
            print("⚠️  evidence 描述缺少执行输出标记 (exit code/测试结果)。")
            print("   建议: 包含实际执行输出而非仅代码逻辑推断。")
            print()
        _check_ghost_test_refs(project_root, evidence)
        _check_evidence_authenticity(purpose, evidence)
        if phase == "observe":
            _check_observe_effectiveness(evidence)

    spec_file = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
    if not os.path.exists(spec_file):
        print(f"❌ 规格不存在: {spec_name}")
        return None
    with open(spec_file, encoding="utf-8") as handle:
        spec_content = handle.read()
    spec_fields = spec_metadata(spec_content)

    # S2: trigger-verb AC check - if AC contains trigger verbs but evidence
    # only shows pytest pass, remind agent to test the real trigger path
    if evidence and phase == "verify":
        _check_trigger_path_coverage(spec_content, evidence)
    if evidence:
        _check_ui_evidence_mismatch(spec_content, evidence)

    status_match = re.search(r">\s*状态:\s*(\S+)", spec_content)
    status = status_match.group(1) if status_match else "draft"
    workflow, _ = ensure_workflow(project_root)
    commands = configured_commands(workflow, phase) if configured else []
    if configured and not commands:
        # 2026-12-04: 原来只说「项目未配置 release 命令」。复盘里这条被记成
        # 「治理缺口」而不是「一条命令能解决的事」——因为报错没给修法，也没说
        # 「其实不配置也能录」。两种补法都必须写出来。
        raise ValueError(
            f"项目未配置 {phase} 命令（--configured 要求 workflow.json 里有它）\n"
            f'   补法一（推荐，标准路径）: 在 .agents/workflow.json 的 '
            f'commands.{phase} 里加命令，例如\n'
            f'     {{"commands": {{"{phase}": [["bash", "-c", "make {phase}"]]}}}}\n'
            f"   补法二（无需配置）: 去掉 --configured，手写说明直接录——\n"
            f'     vibe evidence <project> <spec> {phase} <result> "<做了什么、结果如何>"\n'
            f"   两条都能产生同一份 .agents/evidence/<spec>/{phase}.md。"
        )
    # 2026-07-21g: show expected commands so agent knows what to run
    if configured and commands:
        for cmd in commands:
            print(f"📋 期望验证命令: {' '.join(cmd)}")

    # 2026-07-22: auto-execute for verify phase (Improvement B)
    # When execute is None (not explicitly set), default to True for verify phase
    # Use --no-execute to disable auto-execute
    if execute is None:
        execute = (phase == "verify")

    # execute_outputs feeds the "## 自动执行输出" evidence section. It is
    # captured exclusively by the main execution block below (`if commands:`),
    # which is the ONLY place commands are executed. 2026-11-11: removed the
    # independent configured-commands execution block added 2026-07-22 04:32
    # (Skill-R-D-69) — a same-day follow-up (12:03) gave the main block its own
    # `if execute: execute_outputs.append(...)`, leaving this block as a pure
    # duplicate: every configured command ran twice per verify record
    # (double runtime + duplicated evidence, see
    # skill-upgrade-candidate-20261111-proj review).
    execute_outputs: list[str] = []
    if command:
        # Merge, don't overwrite: --configured captures workflow.json
        # verify commands while --command captures an additional real
        # output. Overwriting silently drops configured digests and
        # causes advance gate "Missing Command-Digests" failures.
        commands = list(commands) + [command]

    # Auto-default actor/role from workflow.json roles (Single-Actor
    # Convenience). Most projects have a single named operator per role
    # (e.g. roles.builder = "lance"); forcing the agent to type
    # `--actor lance --role builder` on every evidence call is pure noise.
    # For multi-actor projects (roles.<expected_role> == ""), this is a
    # no-op and the existing advisory still fires so the agent must
    # specify identity explicitly. 2026-07-10 candidate 1.
    _phase_to_role_default = {
        "verify": "builder",
        "release": "releaser",
        "observe": "observer",
    }
    _expected_role = _phase_to_role_default.get(phase, "builder")
    if not actor or not role:
        _configured_actor = (
            (workflow.get("roles") or {}).get(_expected_role, "") or ""
        ).strip()
        if _configured_actor:
            if not actor:
                actor = _configured_actor
            if not role:
                role = _expected_role

    # Advisory A: suggest filling actor/role (Record-Side Identity Hint)
    # If user did not pass --actor or --role, suggest filling them.
    # Auto-default above already filled from workflow.json roles when the
    # project has a single named operator; this advisory only fires for
    # multi-actor / fresh projects where the recorded identity must be
    # specified explicitly. The phase_to_role table here is the same
    # fallback used to pick --role hint text.
    if not actor or not role:
        suggested_role = _phase_to_role_default.get(phase)
        missing = []
        if not actor:
            missing.append("--actor")
        if not role and suggested_role:
            missing.append(f"--role {suggested_role}")
        if missing:
            hint = (
                f"\u26a0\ufe0f  证据未记录执行者身份: 建议补充 {' '.join(missing)}"
            )
            if suggested_role:
                hint += (
                    f" (项目级默认可在 .agents/workflow.json 的 "
                    f"roles.{suggested_role} 配置)"
                )
            print(hint)
            print(
                "<!-- vibe:evidence_identity_hint: missing="
                + ",".join(
                    name
                    for name, present in (("actor", actor), ("role", role))
                    if not present
                )
                + " -->"
            )

    # Advisory B: suggest --configured when project has commands but
    # user did not use it (Command-Digests Auto-Capture Hint)
    if not configured and not command:
        all_commands = (
            configured_commands(workflow, phase)
            or configured_commands(workflow, "verify")
            or []
        )
        if all_commands:
            print(
                f"\u26a0\ufe0f  项目已配置 {len(all_commands)} 条 {phase} 命令，"
                f"建议加 --configured 自动捕获 Command-Digests 与执行结果，"
                f"否则 verify gate 可能报 evidence exists but digest mismatch。"
            )
            print(
                f"<!-- vibe:evidence_configured_hint: phase={phase} "
                f"commands={len(all_commands)} -->"
            )

    # Advisory C: reproduction evidence must contain runtime traces.
    # "grep 函数存在" or "ls 文件存在" does not prove the bug is
    # reproducible — only a real command execution provides that.
    if purpose in ("reproduction", "fix-regression") and not command and not configured:
        print(
            "⚠️  reproduction 证据缺少运行时痕迹: "
            "静态检查（grep/ls/代码分析）不证明 bug 可复现。"
        )
        print(
            "   建议: 加 `--command '<实际运行命令>'` 或 "
            "`--configured` 捕获真实命令输出。"
        )
        print(
            "   例: `vibe evidence <project> <spec> verify passed"
        )
        print(
            "        --purpose reproduction --command 'pytest ...'`"
        )
        print(
            "<!-- vibe:evidence_reproduction_hint: purpose="
            + purpose + " -->"
        )

    command_output = ""
    exit_codes: list[str] = []
    command_digests: list[str] = []
    if commands:
        outputs = []
        passed = True
        for raw_argv in commands:
            # Normalize: --command argparse.REMAINDER may pass the
            # command as a single string instead of an argv list.
            # command_digest() expects list[str]; without normalization
            # the digest differs from the one computed during advance
            # gate checks, causing "evidence exists but digest mismatch".
            if isinstance(raw_argv, str):
                argv = shlex.split(raw_argv)
            else:
                argv = list(raw_argv)
            command_digests.append(command_digest(argv))
            try:
                completed = subprocess.run(
                    argv,
                    cwd=project_root,
                    capture_output=True,
                    text=True,
                    timeout=1800,
                )
                exit_codes.append(str(completed.returncode))
                passed = passed and completed.returncode == 0
                output = _redact_output(
                    (completed.stdout + completed.stderr).strip()
                )[:20000]
            except subprocess.TimeoutExpired as error:
                exit_codes.append("timeout")
                passed = False
                output = f"command timed out after {error.timeout} seconds"
            except FileNotFoundError as error:
                # 2026-11-16 (EVIDENCE-COMMAND-ATOMIC, revised): an un-runnable
                # command used to raise a bare traceback. The common cause is
                # a shell compound (`--command "cd x && pytest"`) — argv goes
                # to subprocess.run(shell=False) as ONE token, so no
                # executable by that name exists. Record as a truthful
                # "not-run" failure (same shape as timeout / non-zero exit),
                # never a false passed, and give an actionable fix inline.
                # Do NOT dry-run (would re-execute commands — see 1edcd76).
                exit_codes.append("not-run")
                passed = False
                output = (
                    f"命令无法执行: {error}\n"
                    "shell 操作符 (&& ; | > 等) 不会被 subprocess 解释。"
                    "复合命令请用 --command bash -c '<完整命令>' 包装，"
                    "或写入脚本文件后 --command bash <脚本>。"
                    "描述文字必须放在 --command 之前 (R-D-294)。"
                )
                print(
                    "\u2139\ufe0f  --command 命令无法执行 (记录为 failed, 非假绿): "
                    f"{error}"
                )
                print(
                    "   复合命令用 --command bash -c 'cd backend && pytest -q' 包装；"
                    "描述文字放 --command 之前。"
                )
            # 2026-11-11: always append an explicit exit marker so the
            # captured output is re-computable at review time (R-D-166
            # spirit). "timeout" is the sentinel stored by the handler above.
            outputs.append(
                f"$ {_redact_output(shlex.join(argv))}\n{output}"
                f"\n[exit={exit_codes[-1]}]"
            )
            # 2026-07-22: also capture into execute_outputs when --execute is on
            if execute:
                execute_outputs.append(f"$ {_redact_output(shlex.join(argv))}\n{output}")
        declared = result
        result = "passed" if passed else "failed"
        if result != declared:
            # 2026-09-21 (candidate D): the configured command's exit code
            # overrides the declared passed/failed. Previously this was
            # silent, so an agent that wrote `passed` was confused when
            # the gate later rejected the evidence as `failed`. Make the
            # override explicit and point at the fix.
            bad = [
                code
                for code in exit_codes
                if code not in ("0",)
            ]
            print(
                f"\u2139\ufe0f  证据结果被配置命令覆盖: 声明={declared}, "
                f"实际={result} (Exit: {','.join(exit_codes) or 'N/A'})"
            )
            print(
                "   配置的 verify 命令退出码非 0 时，evidence 结果会强制为 failed，"
                "advance/release gate 会拒绝。"
            )
            if any(code == "timeout" for code in bad):
                print("   超时: 缩短命令或提高超时（--configured 上限 1800s）。")
            print("<!-- vibe:evidence_result_override: "
                  f"declared={declared} actual={result} -->")
        command_output = "\n\n".join(outputs)
        evidence = evidence or f"执行 {len(commands)} 个项目命令"

    # 2026-07-22: append --execute outputs to evidence description
    if execute_outputs:
        evidence += "\n\n## 自动执行输出 (\u2014\u2014execute)\n\n" + "\n\n---\n\n".join(execute_outputs)

    # 2026-12-03 (R4): verification scripts must not dwarf what they verify.
    # Measured: a 5-line config change grew 571 lines of verify scripts
    # (verify.sh / verify_ac4.sh / verify_ac6.sh / verify_model_chain.mjs /
    # locale_guard.sh) plus 9 review rounds, because the only way to satisfy
    # "evidence needs a real command" for a config change was to manufacture a
    # script — and then the scripts themselves needed verifying (RETRO-swap-
    # overhead 2026-12-03 §2 阶段 1/3). Advisory, never blocks: a genuinely
    # test-heavy change can legitimately exceed the ratio.
    _bloat = _verification_script_bloat(project_root)
    if _bloat:
        print(f"⚠️  {_bloat}")
        print("   一条手工命令通常就够（例：grep 目标行 / 跑一次真实请求）。")
        print("<!-- vibe:evidence_script_bloat -->")
        print()


    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    digest = spec_digest(spec_content)
    ac_digest = spec_ac_digest(spec_content)
    context_digest = project_context_digest(project_root)
    git = git_snapshot(project_root)
    evidence_name = phase if purpose == "standard" else f"{phase}-{purpose}"
    evidence_file = os.path.join(
        project_root, ".agents", "evidence", spec_name, f"{evidence_name}.md"
    )
    backup_file(
        evidence_file,
        os.path.join(
            project_root, ".agents", "archive", spec_name, "evidence", evidence_name
        ),
    )
    content = f"""# {spec_name} — {phase}

> 规格: {spec_name} | 规格摘要: {digest} | AC摘要: {ac_digest} | 上下文摘要: {context_digest} | 阶段: {phase} | 结果: {result}
> 用途: {purpose}
> Commit: {git['commit']} | Snapshot: {git.get('snapshot', 'N/A')} | 工作区: {git['worktree']} | Actor: {actor or '未记录'} | Role: {role or '未记录'}
> 记录: {now} | 规格状态: {status} | Exit: {','.join(exit_codes) or 'N/A'}
> Command-Digests: {','.join(command_digests) or 'N/A'}
> Created-At: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}

## 证据

{evidence}
"""
    if commands:
        content += f"""

## 执行

```text
{command_output}
```
"""
    # 2026-07-27b: protect manually-written content from --configured overwrite.
    # 2026-08-05 (#2): upgrade warning-only to a hard block. Silent overwrite
    # loses manual AC references and causes review-gate churn, so the agent
    # must explicitly choose --append (preserve) or --force-overwrite.
    if configured and os.path.exists(evidence_file) and not force_overwrite and not append_mode:
        existing_size = os.path.getsize(evidence_file)
        if existing_size > 500:  # heuristic: substantial manual content
            raise ValueError(
                "evidence 文件已存在且包含手动内容 "
                f"({existing_size} bytes): {evidence_file}\n"
                "   为防覆盖丢失 AC 引用，--configured 已阻止写入。\n"
                "   请显式选择:\n"
                "     - --append 保留旧内容追加新记录\n"
                "     - --force-overwrite 确认覆盖"
            )

    if os.path.exists(evidence_file) and append_mode and not force_overwrite:
        # Append mode: keep existing body, prepend new frontmatter + digest
        try:
            with open(evidence_file, encoding="utf-8") as ef:
                existing_body = ef.read()
        except OSError:
            existing_body = ""
        content = content + "\n\n---\n\n## Previous Content (preserved by --append)\n\n" + existing_body

    atomic_write(evidence_file, content)
    # C2 advisory (2026-07-11): bug spec fix-regression gate requires
    # Command-Digests line to include ALL configured verify digests
    # (subset check). If the agent recorded custom --command instead
    # of --configured, the gate silently fails. Surface the gap right
    # after recording so the agent fixes Command-Digests or re-records
    # with --configured. Skipped when not bug-fix-regression (no gate
    # to misalign with).
    if (
        phase == "verify"
        and purpose == "fix-regression"
        and command
        and not configured
    ):
        _emit_fix_regression_digest_advisory(
            project_root, command_digests, workflow
        )
    if phase == "verify" and purpose == "standard" and spec_fields.get("risk") != "low":
        missing_ac = _missing_acceptance_criteria_references(
            spec_content, content, spec_fields.get("risk", "medium")
        )
        if missing_ac:
            expected = ", ".join(f"AC{index}" for index in _acceptance_criteria_ids(spec_content))
            print(f"⚠️  verify 证据缺少验收标准引用: {', '.join(missing_ac)}")
            if expected:
                print(f"   建议在证据中标注覆盖: {expected}")
    # 2026-07-21: degradation-path advisory — if spec has happy-path ACs
    # but no failure/degradation evidence, remind the agent.
    if phase == "verify" and result == "passed" and spec_fields.get("risk") in {"high", "medium"}:
        _check_degradation_path_coverage(spec_content, evidence, spec_name)
        _check_evidence_quality(evidence, spec_name)
    print(f"✅ 已记录 {phase} 证据: {evidence_file}")
    if _evidence_missing_rerun_command(content, command):
        _emit_rerun_advisory(content)
    _maybe_prompt_retro_gap_closure(project_root, spec_name, evidence, phase)
    return evidence_file


def _redact_output(output: str) -> str:
    """Redact common credential-shaped values before evidence is persisted."""
    output = re.sub(
        r"(?i)\b(password|passwd|token|secret|api[_-]?key)"
        r"(\s*[:=]\s*)([^\s,;]+)",
        r"\1\2[REDACTED]",
        output,
    )
    return re.sub(
        r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]+",
        r"\1 [REDACTED]",
        output,
    )


def _emit_fix_regression_digest_advisory(
    project_root: str, actual_digests: list[str], workflow: dict
) -> None:
    """Surface configured digest subset gap before advance gate hits it.

    The bug-spec fix-regression evidence advance gate requires
    `Command-Digests` ⊇ configured verify digests (subset check, see
    set_status.py:_has_current_evidence purpose=fix-regression). When
    agent records evidence with a custom `--command` instead of
    `--configured`, the digests only contain the custom commands and
    the gate silently fails on next `vibe advance review`.

    2026-07-11 candidate 2 advisory — discover the gap at record
    time, not advance time, by listing configured vs actual digests.
    """
    from workflow_state import configured_commands
    from common import command_digest as _cd

    configured = configured_commands(workflow, "verify")
    if not configured:
        return
    expected = {_cd(c) for c in configured}
    actual = set(actual_digests or [])
    missing = expected - actual
    if not missing:
        return
    print()
    print("⚠️  Evidence Command-Digests 子集提示 (Rule 10 + 53b2afc):")
    print("   bug spec fix-regression 推进 review 时 gate 要求")
    print("   Command-Digests ⊇ configured verify digests。")
    print(f"   当前实际 ({len(actual)}):")
    for d in sorted(actual):
        print(f"     - {d}")
    print(f"   configured ({len(expected)}) — missing {len(missing)}:")
    for d in sorted(missing):
        print(f"     - {d}")
    print("   修复方法 A: 用 `--configured` 重新跑 evidence，自动捕获所有 configured 命令 digest")
    print("   修复方法 B: 在 evidence 文本里额外跑一次 configured verify 命令并把 digest 加进 Command-Digests")
    print("   (advisory 不阻塞; advance 时 gate 会 reject, 看到这条提示可预先对齐)")
    print("<!-- vibe:fix_regression_digest_subset: missing="
          f"{','.join(sorted(missing))} -->")


def misplaced_vibe_options(command: list[str] | None) -> list[str]:
    """Return Vibe-owned options accidentally captured by --command."""
    if not command:
        return []
    return [token for token in command if token in VIBE_OPTIONS_AFTER_COMMAND]


_SHELL_METACHAR_TOKENS = frozenset({
    "&&", "||", ";", "|", "&", ">", ">>", "<", "<<",
    "2>", "2>>", "&>", "2>&1",
})


def shell_metachar_tokens(command: list[str] | None) -> list[str]:
    """Return argv tokens that are BARE shell metacharacters (2026-11-17, S3).

    ``--command`` is executed with ``shell=False``, so a bare ``&&`` becomes
    an ordinary argument of the preceding executable. Two failure modes:

    * quoted whole string ``"cd x && pytest"`` → one token → loud
      FileNotFoundError (already handled since 2026-11-16);
    * token list ``rm -rf out && pytest`` → ``rm`` receives ``&&`` and
      ``pytest`` as extra arguments, may exit 0 with no output, and the
      evidence records a fake pass.

    Only EXACT matches are flagged: ``bash -c 'a && b'`` keeps the metachars
    inside the third token and stays legitimate.
    """
    if not command:
        return []
    return [token for token in command if token in _SHELL_METACHAR_TOKENS]




_RUN_KEYWORDS = (
    "ran pytest", "ran the test", "ran tests", "running pytest",
    "ran the suite", "ran unit tests",
    "\u8dd1\u4e86 pytest", "\u8dd1\u6d4b\u8bd5", "\u8dd1\u4e86\u6d4b\u8bd5", "\u8dd1\u901a\u4e86\u6d4b\u8bd5",
    "\u6d4b\u8bd5\u901a\u8fc7", "tests pass", "tests passed",
    "executed the test", "\u6267\u884c\u4e86\u6d4b\u8bd5",
)
_CAPTURED_COMMAND_HINT = (
    "## \u6267\u884c", "command:", "cmd:", "$ ", "```bash", "```sh",
    "py.test ", "pytest -", "pytest.", "pnpm test", "pnpm exec", "npm test", "npm run",
    "cargo test", "go test",
    "make ", "just ",)


def _evidence_missing_rerun_command(evidence_text, captured_command):
    """Rule 28.3 advisory.

    Returns True when free-text evidence contains a 'ran X' claim AND
    the agent did NOT pass --command AND the evidence text does not
    contain a recognisable command fragment for the reviewer to re-run.
    """
    if captured_command:
        return False
    lowered = evidence_text.lower()
    for kw in _RUN_KEYWORDS:
        if kw.lower() in lowered:
            for hint in _CAPTURED_COMMAND_HINT:
                if hint.lower() in lowered:
                    return False
            return True
    return False


def _emit_rerun_advisory(evidence_text):
    print("\u26a0\ufe0f  Evidence 包含 'ran X' 描述但未捕获可重跑命令 (Rule 28.3)")
    print("   建议: 用 --command 参数跑实际命令, 或在 evidence 文本里包含完整命令行")
    print("   (advisory, 不阻塞; reviewer 需要可重跑来验证结果)")


def _maybe_prompt_retro_gap_closure(
    project_root, spec_name, evidence_text, phase
):
    if phase != "verify":
        return
    try:
        candidates = retro_gap_scan.scan_retro_gaps(
            project_root, spec_name, evidence_text
        )
    except Exception:
        return
    if not candidates:
        return
    print()
    print(retro_gap_scan.format_candidates(candidates))
    # 2026-12-05 (PROPOSAL-20261205-tty-guard): 非交互环境不要等输入。
    # `except EOFError` 只挡「stdin 已关闭」，挡不住第三种情况 —— stdin 是
    # 一个已打开但永远不会产出的管道（pre-commit hook / 父进程持有管道）。
    # 那时 input() 永久阻塞且无任何提示，实测挂到外层 1800s 超时才被杀。
    # isatty() 只读不阻塞，语义精确；环境变量开关不行（调用方不知道要设它，
    # 正是本 bug 的成因）。
    if not sys.stdin.isatty():
        print("   （非交互环境：跳过交互确认。上面的 gap 候选供你手动处理。）")
        return
    try:
        answer = input("   选择 (Y/n/skip-all): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if answer in {"y", "yes", ""}:
        for c in candidates:
            print()
            print("---" + " 建议追加到 " + c.retro_name + " 的 mini 段（手动粘贴）---")
            print(retro_gap_scan.suggested_mini_paragraph(c, spec_name))
        print("⚠️  Skill 不会自动写入 retro；请你 review 后手动粘贴。")
    elif answer == "skip-all":
        _record_retro_skip_all(project_root)
        print("   本项目 retro gap 提示已永久关闭（写入 workflow.json）。")
    else:
        print("   跳过本次提示。")


def _record_retro_skip_all(project_root):
    import workflow_state
    workflow, _ = workflow_state.ensure_workflow(project_root)
    workflow.setdefault("retro_gap_scan", {})["enabled"] = False
    from common import atomic_write_json
    atomic_write_json(
        os.path.join(project_root, ".agents", "workflow.json"),
        workflow,
    )


def _check_degradation_path_coverage(spec_content: str, evidence_content: str, spec_name: str) -> None:
    """Advisory: if spec has happy-path ACs but no failure/degradation evidence,
    remind the agent to verify the degradation path too.

    This is advisory-only — it does not block advance. The goal is to
    surface the "only happy path verified" anti-pattern (2026-07-21e candidate).
    """
    # Count ACs that are happy-path vs degradation-path
    happy_count = len(re.findall(r"\[happy-path\]", spec_content))
    degrad_count = len(re.findall(r"\[degradation-path\]", spec_content))
    # If spec has no explicit tags, check for implicit happy-path ACs
    # (ACs without degradation-path tag)
    ac_ids = re.findall(r"\*\*AC\d+\*\*", spec_content)
    if not ac_ids:
        return
    # Check if evidence mentions degradation / failure / error handling
    has_degradation_evidence = bool(
        re.search(
            r"(degradation|失败|降级|fallback|error.handle|failure.mode|异常处理|边界条件|错误恢复)",
            evidence_content,
            re.IGNORECASE,
        )
    )
    # Case 1: spec has ACs, but no degradation-path ACs AND no degradation evidence
    if degrad_count == 0 and not has_degradation_evidence and len(ac_ids) >= 2:
        print()
        print(f"💡 [可选] spec `{spec_name}` 有 {len(ac_ids)} 个验收标准但无 degradation-path 验证。")
        print("   建议补充: 异常/降级路径的 verify 证据（如: 网络超时、依赖不可用、边界输入）。")
        print("   标记方式: 在 spec AC 后加 `[degradation-path]`，或直接在证据中描述异常场景。")
        print("<!-- vibe:degradation_path_advisory -->")

    # Case 2 (Skill-R-D-72): spec HAS degradation-path ACs but evidence doesn't mention any
    if degrad_count > 0 and not has_degradation_evidence:
        print()
        print(f"⚠️  spec `{spec_name}` 有 {degrad_count} 个 [degradation-path] AC 但 evidence 未覆盖。")
        print("   每条 degradation-path AC 必须有对应的失败/降级/边界验证证据。")
        print("   关键词: 失败/降级/fallback/timeout/边界/错误恢复/异常处理")
        print("<!-- vibe:degradation_path_missing -->")

def _check_evidence_quality(evidence_content: str, spec_name: str) -> None:
    """Skill-R-D-71 advisory: check if evidence contains real command output
    vs pure inference/estimation.

    Detects evidence that passes form-compliance but doesn't actually
    prove the claimed behavior (ghost evidence).
    """
    # Signals of real verification: command prompts, exit codes, file paths
    has_real_command = bool(
        re.search(r"\$\s|exit=|pytest|grep\s|curl\s|rg\s|python3?\s",
                  evidence_content, re.IGNORECASE)
    )
    # Signals of pure inference: no commands, only narrative text
    has_inference_only = bool(
        re.search(r"推断|推断出|应该|理论上|逻辑上|根据.*推断",
                  evidence_content)
    )
    if has_inference_only and not has_real_command:
        print()
        print(f"⚠️  evidence `{spec_name}` 含纯推断无真实命令输出。")
        print("   证据必须包含实际执行的命令及其输出，不能只写逻辑推断。")
        print("   关键词: pytest/grep/curl/rg + exit code + 实际输出")
        print("<!-- vibe:evidence_quality_advisory -->")


def _check_evidence_digest(
    project_root: str, spec_name: str, phase: str, purpose: str = "standard"
) -> int:
    """只校验 evidence 的规格摘要，不写文件（--check 的实现）。

    2026-11-26: 提案 SKILL-PROPOSAL-20261021-EVIDENCE-DIGEST-MISMATCH 的建议 3。
    没有这个命令时，agent 只能靠"再跑一次 advance"来验证 evidence 录对了没，
    失败后又要重录 —— 实测有项目重录 4 次仍不匹配（真正原因是录错了 purpose）。
    """
    import re as _re

    spec_file = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
    if not os.path.exists(spec_file):
        print(f"❌ 规格不存在: {spec_file}")
        return 2
    with open(spec_file, encoding="utf-8") as fh:
        spec_content = fh.read()
    expected = spec_digest(spec_content)

    evidence_name = phase if purpose == "standard" else f"{phase}-{purpose}"
    evidence_file = os.path.join(
        project_root, ".agents", "evidence", spec_name, f"{evidence_name}.md"
    )

    print(f"规格: {spec_name}")
    print(f"当前 digest: {expected}")
    print()

    if not os.path.exists(evidence_file):
        print(f"❌ 证据文件不存在: {os.path.relpath(evidence_file, project_root)}")
        evidence_dir = os.path.dirname(evidence_file)
        if os.path.isdir(evidence_dir):
            siblings = sorted(
                n for n in os.listdir(evidence_dir)
                if n.startswith(phase) and n.endswith(".md")
            )
            if siblings:
                print(f"   该 spec 现有的 {phase} 证据: {', '.join(siblings)}")
                print("   ⚠️ 用途不匹配不会顶替：非 bug spec 需要 standard，"
                      "reproduction/fix-regression 只对 bug spec 生效")
        print()
        print(f"   录证据: vibe evidence {project_root} {spec_name} {phase} "
              f"<passed|failed> '<说明>'")
        return 1

    with open(evidence_file, encoding="utf-8") as fh:
        evidence = fh.read()

    m = _re.search(r"^>.*规格摘要:\s*([0-9a-f]{16})", evidence, _re.MULTILINE)
    recorded = m.group(1) if m else None
    # 2026-12-04: a prose-only spec edit must not invalidate this evidence.
    # Accept when the record's AC摘要 still matches the current spec.
    _ac = _re.search(r"^>.*AC摘要:\s*([0-9a-f]{16})", evidence, _re.MULTILINE)
    prose_only = bool(_ac) and _ac.group(1) == spec_ac_digest(spec_content)
    print(f"证据里的 digest: {recorded or '（缺失）'}")
    print()

    ok = True
    if recorded != expected and prose_only:
        print("ℹ️  规格摘要已变，但 AC摘要 一致 —— 只改了散文/格式，证据继续有效。")
        print()
    elif recorded != expected:
        print("❌ 规格摘要不匹配")
        print(f"   当前 spec = {expected}")
        print(f"   证据     = {recorded or '缺失'}")
        print()
        print("   原因通常是 spec 在录证据后被改过（含 Fix Scope / AC 等任何正文）。")
        print("   修复: 重录这条证据（内容仍有效就直接重录）")
        print(f"     vibe evidence {project_root} {spec_name} {phase} "
              f"<passed|failed> '<原说明>'")
        ok = False

    if f"规格: {spec_name}" not in evidence:
        print(f"❌ 证据里的 spec 名不是 {spec_name}")
        ok = False

    if ok:
        print("✅ 规格摘要匹配，可以 advance")
        return 0
    return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Record verification or release evidence")
    parser.add_argument("project_root", help="Project root directory")
    parser.add_argument("spec_name", help="Spec name")
    parser.add_argument("phase", choices=sorted(PHASES), help="Evidence phase")
    parser.add_argument("result", choices=sorted(RESULTS), help="Evidence result")
    parser.add_argument("evidence", nargs="?", default="", help="Concrete evidence or reason")
    parser.add_argument("--actor", default="", help="Person or agent identity")
    parser.add_argument("--role", default="", help="Workflow role")
    parser.add_argument(
        "--command", nargs=argparse.REMAINDER,
        help="Run and capture a real command. Takes separate argv tokens, "
             "NOT one quoted string: use `--command bash -c 'cd backend && pytest -q'` "
             "(a quoted whole string like `--command \"cd backend && pytest -q\"` is "
             "treated as a single executable and fails with FileNotFoundError)",
    )
    parser.add_argument("--configured", action="store_true", help="Run all configured commands for the phase")
    parser.add_argument("--no-configured", action="store_true", help="Disable auto-inferred --configured")
    parser.add_argument("--execute", action="store_true", default=None, help="Actually execute configured commands and capture output (default: auto for verify phase)")
    parser.add_argument("--no-execute", action="store_true", help="Disable auto-execute for verify phase")
    parser.add_argument("--append", action="store_true",
                        help="When the evidence file already exists, preserve old content and append the new record (mutually exclusive with --force-overwrite)")
    parser.add_argument("--force-overwrite", action="store_true",
                        help="When the evidence file already exists, overwrite it (mutually exclusive with --append)")
    parser.add_argument("--purpose", choices=sorted(PURPOSES), default="standard")
    parser.add_argument(
        "--check", action="store_true",
        help="只校验现有 evidence 的规格摘要是否匹配当前 spec（不写文件）。"
             "录完后立刻验，避免 advance 失败才发现。",
    )
    args = parser.parse_args()
    misplaced = misplaced_vibe_options(args.command)
    if misplaced:
        parser.error(
            "Vibe evidence options must appear before --command: "
            + ", ".join(misplaced)
        )
    metachars = shell_metachar_tokens(args.command)
    if metachars:
        parser.error(
            "--command 不接受 shell 复合命令（检测到裸 token: "
            + ", ".join(metachars)
            + "）\n"
            "  原因: argv 不经 shell 解释，`&&` 会被当成普通参数传给前一个可执行文件\n"
            "        → 可能零输出但 Exit 0，形成假绿\n"
            "  正确做法（任选其一）:\n"
            "    --command bash -c 'cd backend && pytest -q'\n"
            "    --command bash .agents/evidence/<spec>/probe.sh"
        )
    # 2026-08-05: auto-infer --configured when the project has commands.
    # Explicit --no-configured remains the escape hatch. This removes the
    # most common evidence gate failure (Command-Digests: N/A).
    if not args.configured and not args.no_configured:
        _auto_wf, _ = ensure_workflow(os.path.abspath(args.project_root))
        _auto_cmds = (
            configured_commands(_auto_wf, args.phase)
            or configured_commands(_auto_wf, "verify")
            or []
        )
        if _auto_cmds:
            print(
                f"ℹ️  自动启用 --configured: 项目配置了 {len(_auto_cmds)} 条 "
                f"{args.phase} 命令 (显式 --no-configured 可关闭)"
            )
            args.configured = True
    if args.append and args.force_overwrite:
        parser.error("--append and --force-overwrite are mutually exclusive")
    if args.check:
        sys.exit(_check_evidence_digest(
            os.path.abspath(args.project_root), args.spec_name,
            args.phase, args.purpose,
        ))

    record_evidence(
        os.path.abspath(args.project_root),
        args.spec_name,
        args.phase,
        args.result,
        args.evidence,
        args.actor,
        args.role,
        args.command,
        args.configured,
        args.purpose,
        execute=(True if args.execute else (False if args.no_execute else None)),
        append_mode=args.append,
        force_overwrite=args.force_overwrite,
    )
