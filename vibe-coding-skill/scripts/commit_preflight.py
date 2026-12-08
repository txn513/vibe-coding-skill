#!/usr/bin/env python3
from __future__ import annotations
"""vibe commit --preflight: 提交前一次性报出**所有**会拦的东西。

2026-12-04 起因：第 4 组耗时复盘里，代码十几分钟写完，提交环节被拦 6 次，
每次都要「读门禁输出 → 定位检查器 → 改 → 重跑两步」，占整体 35%。这 6 次
里没有一次需要新信息 —— 全部是**提交那一刻才告诉作者要求**。

与 `vibe preflight`（给 advance 用）同一个设计约束：
  · 单一判据来源 —— 直接调 commit.py 里门禁用的那几个函数，不另写一份
    （判据分叉正是这类门禁反复失效的根因）；
  · 严格只读 —— 不暂存、不改 message、不跑 verify、不写 marker；
  · 一次报全 —— 只在最后汇总，不在第一个 blocker 处返回；
  · rc 契约与其他命令一致：0=无阻塞，1=有阻塞，2=用法/IO 错误。

它**无法**预判项目侧 pre-commit hook 的规则（那是项目自己的脚本），
所以会把「接下来会运行哪些 hook」列出来，并说明被拒时该怎么读输出。
"""

import os
import re
import subprocess
import sys

import commit as _commit


def _git(root: str, *args: str) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", "-C", root, *args], capture_output=True, text=True, timeout=20
    )
    return proc.returncode, proc.stdout


def _files_in_scope(root: str, staged_only: bool, paths: list[str] | None) -> list[str]:
    """本次提交会包含哪些文件（只读，不改变索引）。"""
    if paths:
        return list(paths)
    args = ["diff", "--cached", "--name-only"] if staged_only else ["diff", "--name-only", "HEAD"]
    rc, out = _git(root, *args)
    if rc != 0 or not out.strip():
        rc, out = _git(root, "diff", "--name-only", "HEAD")
    files = [line.strip() for line in out.splitlines() if line.strip()]
    # 未跟踪文件也会被 `git add -A` 带进提交，必须算进来
    rc, out = _git(root, "ls-files", "--others", "--exclude-standard")
    if rc == 0:
        files += [line.strip() for line in out.splitlines() if line.strip()]
    seen: set[str] = set()
    return [f for f in files if not (f in seen or seen.add(f))]


def _line_ranges(root: str, path: str, staged_only: bool) -> str:
    """该文件在本次提交里的改动行范围，形如 `L12-L40, L88`。

    给 review-summary 用：门禁要求每个文件都带行号，而作者原来只能靠肉眼看
    diff 数行号 —— 复盘里「漏了 deliverables.sha256 就整份重写」就是这么来的。
    """
    args = ["diff", "-U0"]
    args += ["--cached"] if staged_only else ["HEAD"]
    args += ["--", path]
    rc, out = _git(root, *args)
    if rc != 0 or not out:
        # 未跟踪的新文件不在 git diff 里 —— 它是整份新增，直接报全文行数。
        # 这里若返回空，review-summary 骨架就会给出「无行号可解析」，
        # 而门禁 exit 9 要的是行号，等于把人重新推回手数行号。
        if _git(root, "ls-files", "--others", "--exclude-standard", "--", path)[1].strip():
            try:
                with open(os.path.join(root, path), encoding="utf-8", errors="replace") as fh:
                    total = sum(1 for _ in fh) or 1
            except OSError:
                return ""
            return f"L1-L{total}（新增文件全文）"
        return ""
    spans: list[str] = []
    for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", out, re.M):
        start = int(m.group(1))
        count = int(m.group(2)) if m.group(2) is not None else 1
        if count == 0:  # 纯删除：新文件里没有行，标出删除位置
            spans.append(f"L{start}(删除)")
            continue
        end = start + count - 1
        spans.append(f"L{start}" if end == start else f"L{start}-L{end}")
    return ", ".join(spans)


def _hooks_that_will_run(root: str) -> list[str]:
    """列出接下来会被 git 调用的 hook（skill 无法预判它们的要求）。"""
    hooks: list[str] = []
    rc, out = _git(root, "config", "--get", "core.hooksPath")
    hooks_dir = out.strip() if rc == 0 and out.strip() else ""
    if hooks_dir and not os.path.isabs(hooks_dir):
        hooks_dir = os.path.join(root, hooks_dir)
    hooks_dir = hooks_dir or os.path.join(root, ".git", "hooks")
    for name in ("pre-commit", "commit-msg"):
        path = os.path.join(hooks_dir, name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            hooks.append(path)
    return hooks


def run_preflight(
    project_root: str,
    *,
    staged_only: bool = False,
    paths: list[str] | None = None,
    commit_message: str = "",
    no_verify: bool = False,
    no_verify_reason: str = "",
    quick: bool = False,
    trivial_kind: str = "",
    no_spec_reason: str = "",
    full_verify: bool = False,
) -> int:
    root = os.path.abspath(project_root)
    blockers: list[tuple[str, list[str]]] = []
    advisories: list[tuple[str, list[str]]] = []

    # ── 硬前置 ──────────────────────────────────────
    if _git(root, "rev-parse", "--is-inside-work-tree")[0] != 0:
        print("❌ 提交预检 — 不是 git 仓库")
        print("   修法: git init")
        return 1

    files = _files_in_scope(root, staged_only, paths)
    if not files:
        print("❌ 提交预检 — 没有可提交的改动（git status 干净）")
        return 2

    runtime = _commit._runtime_files_by_extension(files, project_root=root)

    # ── 1. git index.lock 残留（提交会直接 fatal）──
    lock = os.path.join(root, ".git", "index.lock")
    if os.path.exists(lock):
        blockers.append((
            "git index.lock 残留：git 会直接拒绝任何写操作",
            [
                "先确认没有 git 进程在跑：pgrep -fl 'git (commit|add|status)'",
                "确认无进程后再删：rm .git/index.lock",
                "不要不看进程就直接删——可能删掉正在运行的 git 的锁",
            ],
        ))

    # ── 2. spec 门禁（exit 1 的来源）────────────────
    bypass_doc = quick or trivial_kind or no_spec_reason.strip() or no_verify
    if runtime and not bypass_doc and _commit._no_spec_in_progress_block(
        root, commit_message, files=files
    ):
        # 列出**真正触发该门禁**的文件（业务代码前缀内），而不是全部运行时文件：
        # 说 `tools.py` 触发了 spec 门禁是不准确的，那个前缀不在判定范围内。
        business = _commit._business_code_files(root, files) or runtime
        blockers.append((
            "业务代码提交但没有进行中的 spec（commit 会 exit 1）",
            [f"· {f}" for f in business[:8]]
            + (["· … 还有 %d 个" % (len(business) - 8)] if len(business) > 8 else [])
            + [
                "修法（三选一）：",
                "  a) 补流程：vibe intent → vibe spec → 推进到 in-progress",
                "  b) 已有 spec 但状态是 done：开新 spec，或重开它再提交 ——",
                "     vibe advance . <name> in-progress --force --actor <你的身份> \\",
                "       --role override_approver --reason \"<为什么返工>\"（会留痕）",
                "  c) 确认与代码无关：--no-spec-reason \"<原因>\"（会写进 trailer 供审计）",
            ],
        ))

    # ── 2. --no-verify 缺理由（exit 13 的来源）──────
    if no_verify and not no_verify_reason.strip() and runtime:
        blockers.append((
            "--no-verify 没写理由，但改了运行时代码（commit 会 exit 13）",
            [f"· {f}" for f in runtime[:5]]
            + ["修法: --no-verify \"<具体原因>\"；理由会写进 Vibe-Commit trailer"],
        ))

    # ── 3. 快道与运行时文件冲突（exit 12 的来源）────
    if trivial_kind and runtime:
        blockers.append((
            f"--trivial-kind {trivial_kind} 不能用于运行时代码（commit 会 exit 12）",
            [f"· {f}" for f in runtime[:5]]
            + ["修法: 走完整流程，或确认这些文件其实不是可执行代码"],
        ))

    # ── 4. G-14 变量紧跟非 ASCII（会产出非法 UTF-8）──
    import check_shell_var_brace as _g14
    shell_hits = _g14.scan_files([os.path.join(root, f) for f in files])
    if shell_hits:
        blockers.append((
            f"G-14：{len(shell_hits)} 处 `$var` 紧跟非 ASCII 字符（会输出非法 UTF-8）",
            [f"· {os.path.relpath(p, root)}:{n}  `${v}` → `${{{v}}}`"
             for p, n, v, _line in shell_hits[:8]]
            + ["bash 3.2 实测：`$x（` 把变量名解析成 `x\\xEF`；`${x}（` 才对。",
               "为什么必须修：非法 UTF-8 会让下游解码抛异常（证据录制失败 → ",
               "被判证据假绿），错误信息离现场很远。"],
        ))

    # ── 5. review-summary 覆盖清单（exit 8/9 的来源）──
    reviewable = [f for f in files if not _commit._is_governance_file(f)]
    if reviewable:
        skeleton: list[str] = []
        for f in reviewable:
            span = _line_ranges(root, f, staged_only)
            skeleton.append(f"  {f}: {span or '(无行号可解析)'} <业务结论>")
        advisories.append((
            f"review-summary 必须覆盖这 {len(reviewable)} 个非治理文件"
            "（漏一个 → exit 8；缺行号 → exit 9）",
            skeleton,
        ))

    # ── 6. 提交范围 vs spec 涉及范围（范围蔓延）──────
    # 复盘第 2 条：改了 scripts 下的 py 触发副本漂移检查，一次同步把提交
    # 从 12 个文件涨到 21 个。这些文件是**工具自动带进来的**，作者往往没意识到，
    # 而评审要点第一条就是「范围蔓延」。这里只报不拦——副本同步是合法行为。
    try:
        active = _commit._get_active_specs(root)
    except Exception:  # noqa: BLE001
        active = []
    if len(active) == 1:
        try:
            import generate_review as _gr
            declared = _gr._spec_scope_paths(root, active[0])
        except Exception:  # noqa: BLE001
            declared = []
        if declared:
            outside = [f for f in files if not _gr._pathspec_matches(f, declared)]
            if outside:
                advisories.append((
                    f"本次提交有 {len(outside)} 个文件不在 spec `{active[0]}` 的涉及范围内",
                    [f"· {f}" for f in outside[:10]]
                    + (["· … 还有 %d 个" % (len(outside) - 10)] if len(outside) > 10 else [])
                    + ["副本同步/工具自动带进来的文件属于这种情况，合法但要确认不是范围蔓延。"],
                ))

    # ── 6b. 判据段漂移（D 类，advisory）────────────
    # 2026-12-05：改判据描述去适配缩水的脚本，是复盘里 r3/r6 各犯一次的动作。
    # stale 判断早就存在，只是只挂在 `vibe amend` 上；这里把它提前暴露出来。
    # 预检永不因此失败：任何异常都吞掉，未装/未初始化时就是空列表。
    try:
        for spec_name, stale in _commit._spec_ac_drift_candidates(root, files):
            advisories.append((
                f"判据段被改，但 evidence 仍是旧的（spec: {spec_name}）",
                _commit._spec_ac_drift_lines(root, spec_name, stale),
            ))
    except Exception:  # noqa: BLE001
        pass

    # ── 7. 项目侧 hook（skill 无法预判）────────────
    hooks = _hooks_that_will_run(root)
    if hooks:
        advisories.append((
            "接下来还会运行项目自己的 hook，它们的要求 skill 侧无法预判",
            [f"· {h}" for h in hooks]
            + [
                "被 hook 拒绝时的正确处理：",
                "  1. 先读 hook 的原始输出定位真因（不要先怀疑 skill 门禁）",
                "  2. 修完直接重跑 step 2 —— step-1 marker 在失败时**不会**被消费",
                "     （只有成功提交、或超过 30 分钟 TTL、或换了项目目录才失效）",
                "  3. 只有 marker 真的过期（>30min）才需要重跑 step 1",
            ],
        ))

    # ── 6. verify 计划 ─────────────────────────────
    tier = "verify_full（--full-verify）" if full_verify else "verify（默认）"
    if no_verify:
        advisories.append(("verify 会被跳过（--no-verify）", ["确认这是有意为之"]))
    else:
        advisories.append((f"提交前会跑 {tier}", ["预检不执行 verify；实跑耗时才在 commit 里发生"]))

    # ── 输出 ───────────────────────────────────────
    print(f"提交预检 — {root}")
    print(f"  本次提交包含 {len(files)} 个文件（其中 {len(runtime)} 个运行时代码）")
    print()

    if blockers:
        print(f"🔴 会阻塞提交的 {len(blockers)} 项：")
        for title, lines in blockers:
            print(f"  ✗ {title}")
            for line in lines:
                print(f"      {line}")
        print()
    if advisories:
        print(f"🟡 需要准备/知晓的 {len(advisories)} 项（不阻塞，但漏了会在提交时被拒）：")
        for title, lines in advisories:
            print(f"  · {title}")
            for line in lines:
                print(f"      {line}")
        print()

    print("<!-- vibe:commit_preflight: "
          f"{'blocked' if blockers else 'clear'} "
          f"files={len(files)} runtime={len(runtime)} -->")
    if blockers:
        print("以上阻塞项修完后重跑本命令；全清再走 step 1 / step 2。")
        return 1
    print("没有阻塞项。可以走 `vibe commit`（step 1）→ `vibe commit --reviewed ...`（step 2）。")
    return 0
