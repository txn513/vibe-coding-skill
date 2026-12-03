#!/usr/bin/env python3
from __future__ import annotations
"""Mutation probe: does the verification actually DEPEND on the change?

Why this exists (measured incident, 172 min / 13 rounds): 47% of the time went
into B-class failures — criteria that stayed green no matter what. Three shapes
observed:

  · a fixture that already contained the expected string, so the assertion was
    true before and after the fix (`12 行 ✓ scripts/xxx`)
  · a bare `grep` whose exit code proved nothing
  · a test that exercised a neighbouring function while the change lived
    elsewhere

Every one of those is provable by a single question: **revert the change, does
the verification go red?** The author was answering that question by hand, 3-4
times per round, because nothing automated it.

`vibe probe <project> <spec>` answers it mechanically:

  1. take the implementation diff `base..HEAD` (base from evidence or --base)
  2. in a throwaway `git worktree` (the user's tree is never touched), run the
     project's verify command to establish a GREEN baseline
  3. for each changed runtime file: restore that file to its base version, run
     verify, expect RED, restore
  4. report the files whose change can be fully reverted while verification
     stays green — those changes are not covered by anything

Honest scope (R-D-190): this proves the verification depends on the change. It
does NOT prove the assertion inside the test is strong — a test that crashes
with ImportError when the file is reverted still "bites" structurally. Those
are reported as `weak` rather than silently counted as covered.

Reverse-diff is chosen deliberately over AST/random mutation: it needs no
knowledge of the language, cannot invent a state the code never had, and maps
1:1 onto the unit a reviewer argues about ("this file's change").
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from commit import _runtime_files_by_extension, _is_test_path  # noqa: E402  single source of truth
from common import text_digest, parse_spec_type  # noqa: E402
from workflow_state import configured_commands, ensure_workflow  # noqa: E402

VERDICT_BITE = "PROBE_BITE"
VERDICT_TOOTHLESS = "PROBE_TOOTHLESS"
VERDICT_BLOCKED = "PROBE_BLOCKED"
VERDICT_WEAK = "PROBE_WEAK"
VERDICT_NA_REFACTOR = "PROBE_NA_REFACTOR"

# A delta this large is not "this change" — it is history since some old
# baseline. Measured on a real project: one spec's evidence `Commit:` was 15,966
# files behind HEAD, and probing that would judge a state nobody remembers.
_MAX_DELTA_FILES = 200

# Failure modes that make a test red without its assertions ever running. Such a
# revert does prove the code is *referenced*, but not that any behaviour is
# checked — the exact gap that let the incident's fixtures stay green.
_STRUCTURAL_FAILURE_RE = re.compile(
    r"(ModuleNotFoundError|ImportError|SyntaxError|NameError|"
    r"AttributeError: module|IndentationError|ImportError while loading)"
)


def _git(args: list[str], cwd: str, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout
    )


def _git_root(project_root: str) -> str | None:
    try:
        proc = _git(["rev-parse", "--show-toplevel"], project_root)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def _base_from_evidence(project_root: str, spec_name: str) -> tuple[str, str]:
    """Latest recorded `> Commit:` for the spec — that is the pre-work commit."""
    evidence_dir = os.path.join(project_root, ".agents", "evidence", spec_name)
    if not os.path.isdir(evidence_dir):
        return "", "没有 evidence 目录"
    best = ""
    for name in sorted(os.listdir(evidence_dir)):
        if not name.endswith(".md"):
            continue
        try:
            with open(os.path.join(evidence_dir, name), encoding="utf-8", errors="replace") as fh:
                text = fh.read(4000)
        except OSError:
            continue
        match = re.search(r"^>\s*Commit:\s*([0-9a-f]{7,40})", text, re.MULTILINE)
        if match:
            best = match.group(1)
    return best, "" if best else "evidence 里没有 Commit 行"


def _changed_files(git_root: str, base: str) -> list[str]:
    """Everything that differs from `base`, COMMITTED OR NOT.

    The author normally fixes, reviews, then commits — so `base..HEAD` alone
    would report "no changes" for the most common case and the probe would be
    useless exactly when it is needed. Untracked files are included because a
    new module is part of the change.
    """
    files: list[str] = []
    proc = _git(["diff", "--name-only", base], git_root)
    if proc.returncode == 0:
        files.extend(line.strip() for line in proc.stdout.splitlines() if line.strip())
    status = _git(["status", "--porcelain"], git_root)
    if status.returncode == 0:
        for line in status.stdout.splitlines():
            if line.startswith("?? "):
                files.append(line[3:].strip())
    return list(dict.fromkeys(files))


def _sync_worktree(worktree: str, project_root: str) -> list[str]:
    """Copy uncommitted work into the throwaway worktree.

    Without this the baseline would be HEAD (committed code) while the author's
    claim is about the working tree — the probe would then judge a state nobody
    is asking about.
    """
    touched: list[str] = []
    status = _git(["status", "--porcelain"], project_root)
    if status.returncode != 0:
        return touched
    for line in status.stdout.splitlines():
        if not line.strip():
            continue
        path = line[3:].strip()
        if " -> " in path:  # rename: take the destination
            path = path.split(" -> ", 1)[1].strip().strip('"')
        path = path.strip('"')
        if not path or path.startswith(".agents/"):
            continue
        src = os.path.join(project_root, path)
        dst = os.path.join(worktree, path)
        if os.path.isdir(src):
            continue
        if os.path.exists(src):
            os.makedirs(os.path.dirname(dst) or worktree, exist_ok=True)
            with open(src, "rb") as fh:
                data = fh.read()
            with open(dst, "wb") as fh:
                fh.write(data)
            touched.append(path)
        elif os.path.exists(dst):
            os.remove(dst)
            touched.append(path)
    return touched


def _probe_targets(git_root: str, files: list[str]) -> list[str]:
    """Runtime files only: tests prove themselves, docs prove nothing.

    `.agents/` is excluded because reverting a spec or an evidence file mutates
    the very artifact being judged.
    """
    candidates = [
        f for f in files
        if not f.startswith(".agents/") and not f.startswith(".")
    ]
    return _runtime_files_by_extension(candidates, project_root=git_root)


# A verify command that is nothing but an interpreter reads stdin, exits 0 and
# proves nothing. Observed in rehearsal: a mis-shaped `["python3", "-m", ...]`
# (four separate commands) resolved to the bare `["python3"]`, the probe called
# the baseline green, called the mutation green, and reported PROBE_TOOTHLESS
# with full confidence. A wrong answer stated confidently is worse than no
# answer, so this is a refusal, not a warning.
# 裸解释器 = 一条命令只有一个解释器可执行文件，它读 stdin、什么都不证明。
# 必须包含**带版本号**的名字：`/usr/bin/python3.11` 在真实项目里比 `python3` 更常见，
# 而 `"verify": ["python3.11", "-m", "pytest"]` 被当成 4 条独立命令后，第一条
# 正是它 —— 漏判就会拿一个 exit 0 的空命令当判据，然后自信地报 TOOTHLESS
# （2026-12-04 本机 homebrew python3.10 下实测复现）。
_BARE_INTERPRETER_RE = re.compile(
    r"^(?:python|py|node|nodejs|ruby|perl)\d*(?:\.\d+)*$"
    r"|^(?:sh|bash|zsh|fish|dash|ksh)$",
    re.IGNORECASE,
)
# 保留成名字面量，方便别的模块做提示文案时引用。
_BARE_INTERPRETERS = {"python", "python3", "node", "sh", "bash", "zsh", "ruby", "perl"}


def _looks_bare_interpreter(argv: list[str]) -> bool:
    return len(argv) == 1 and bool(
        _BARE_INTERPRETER_RE.match(os.path.basename(argv[0]))
    )


def _is_behavior_preserving_refactor(
    project_root: str, spec_name: str, files: list[str]
) -> bool:
    """spec 自述为 refactor 时，回滚后 verify 仍绿是**预期**，不该判成「判据无牙」。

    没有这条出口，探针会逼作者为一次改名写一个"钉住改名"的测试 —— 零收益；
    而同一套体系里 churn 已经明确豁免重构（"legitimate refactors delete their
    own scaffolding", SKILL 46b-3），探针却不给同样的宽容。

    代价与边界（故意写清楚，别当成零成本）：
      · 只认 spec 的 `> 类型: refactor`，那是作者的自述；把它当挡箭牌改行为，
        与「声称已修复但没落盘」同类，属于声明造假，由评审的声明→hunk 映射去抓。
      · 跳过会留下 `verdict=PROBE_NA_REFACTOR` 标记（可审计、可统计滥用）。
      · diff 触及测试文件时，额外打一行提醒：断言可能被放宽，探针不再替你判。
    """
    spec_path = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
    try:
        with open(spec_path, encoding="utf-8") as handle:
            return parse_spec_type(handle.read()) == "refactor"
    except OSError:
        return False


def _verify_commands(project_root: str, run: list[str] | None) -> tuple[list[list[str]], str]:
    """ALL configured verify commands, not just the first.

    `commands.verify` is a list of commands; a project is green only when every
    one passes, so probing one of them proves less than the project claims.
    """
    if run:
        return [run], "命令行覆盖"
    workflow, _ = ensure_workflow(project_root)
    for phase in ("verify", "test"):
        commands = configured_commands(workflow, phase)
        if commands:
            return commands, f"workflow.json [commands.{phase}]"
    return [], "workflow.json 里没有 verify / test 命令"


def _run_verify(argv: list[str], cwd: str, timeout: int) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return 124, f"(超时 {timeout}s)"
    except OSError as exc:
        return 127, f"(无法执行: {exc})"
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _run_all(commands: list[list[str]], cwd: str, timeout: int) -> tuple[int, str]:
    """Red if ANY command fails; stop at the first failure to save the run."""
    for argv in commands:
        code, out = _run_verify(argv, cwd, timeout)
        if code != 0:
            return code, out
    return 0, ""


def _exists_at(git_root: str, rev: str, path: str) -> bool:
    return _git(["cat-file", "-e", f"{rev}:{path}"], git_root).returncode == 0


def _revert_file(worktree: str, base: str, path: str) -> None:
    if _exists_at(worktree, base, path):
        _git(["checkout", base, "--", path], worktree)
    else:
        # Added by this change: reverting means removing it.
        target = os.path.join(worktree, path)
        if os.path.exists(target):
            os.remove(target)


def _snapshot(worktree: str, paths: list[str]) -> dict[str, bytes | None]:
    """Remember the CURRENT content of each target (none if absent).

    `git checkout HEAD -- <path>` is wrong once uncommitted work has been synced
    into the worktree: it would restore the committed version, silently changing
    the baseline for every file probed after the first.
    """
    snap: dict[str, bytes | None] = {}
    for path in paths:
        target = os.path.join(worktree, path)
        if os.path.exists(target):
            with open(target, "rb") as fh:
                snap[path] = fh.read()
        else:
            snap[path] = None
    return snap


def _restore_file(worktree: str, path: str, snap: dict[str, bytes | None]) -> None:
    target = os.path.join(worktree, path)
    data = snap.get(path)
    if data is None:
        if os.path.exists(target):
            os.remove(target)
        return
    os.makedirs(os.path.dirname(target) or worktree, exist_ok=True)
    with open(target, "wb") as fh:
        fh.write(data)


def _classify(exit_code: int, output: str) -> tuple[str, str]:
    """('bite' | 'weak' | 'toothless', note)"""
    if exit_code == 0:
        return "toothless", "回滚后 verify 仍然通过"
    match = _STRUCTURAL_FAILURE_RE.search(output)
    if match:
        return "weak", f"失败于 {match.group(1)}（结构性失败，断言未执行）"
    return "bite", "回滚后 verify 失败"


def _add_worktree(git_root: str, rev: str) -> str | None:
    tmp = tempfile.mkdtemp(prefix="vibe-probe-")
    proc = _git(["worktree", "add", "--detach", tmp, rev], git_root, timeout=300)
    if proc.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        return None
    return tmp


def _remove_worktree(git_root: str, path: str) -> None:
    _git(["worktree", "remove", "--force", path], git_root, timeout=300)
    shutil.rmtree(path, ignore_errors=True)


PLACEHOLDER = "(等待作者粘贴 probe 结论)"


_MARKER_RE = re.compile(
    r"<!--\s*vibe:probe: verdict=(\w+);.*?base=([0-9a-f]{7,40});\s*diff=([0-9a-f]{12})"
)


def _probed_diff_digest(git_root: str, base: str) -> str:
    proc = _git(["diff", base, "--"], git_root, timeout=60)
    return text_digest(proc.stdout or "")[:12] if proc.returncode == 0 else ""


def stale_probe_reason(project_root: str, review_text: str) -> str:
    """'' when the recorded verdict still describes the current code.

    A `verdict=PROBE_BITE` with nothing binding it to a code state is a claim,
    not evidence — the author can probe, then change the code, and the material
    keeps asserting coverage it never had. Binding to (base, diff digest) makes
    the claim checkable at the moment a reviewer seals it.
    """
    match = _MARKER_RE.search(review_text or "")
    if not match:
        return ""
    base, recorded = match.group(2), match.group(3)
    git_root = _git_root(project_root) or project_root
    current = _probed_diff_digest(git_root, base)
    if not current:
        return f"探针记录的基线 {base[:8]} 已不可解析，无法复核"
    if current != recorded:
        return (
            f"探针结论对应的是旧代码（记录 diff={recorded}，当前 diff={current}）——"
            "代码在探针之后又改过，结论不能沿用"
        )
    return ""


def _record_into_material(project_root: str, spec_name: str, payload: str) -> str:
    """Write the verdict into the pending review material.

    Pasting by hand is the same failure this probe is meant to catch: the author
    says "probe says bite" and the artifact never changes (8 of 13 rounds in the
    incident were exactly that). So the write is mechanical.
    """
    reviews = os.path.join(project_root, ".agents", "reviews")
    if not os.path.isdir(reviews):
        return ""
    target = ""
    for name in sorted(os.listdir(reviews)):
        if not name.startswith("review-") or not name.endswith(".md"):
            continue
        path = os.path.join(reviews, name)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        if f"规格: {spec_name}" in text[:4000] and "结论: pending" in text:
            target = path
    if not target:
        return ""
    with open(target, encoding="utf-8") as fh:
        text = fh.read()
    block = f"```text\n{payload}\n```"
    if PLACEHOLDER in text:
        text = text.replace(f"```text\n{PLACEHOLDER}\n```", block, 1)
    else:
        text = text.rstrip("\n") + "\n\n" + block + "\n"
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(text)
    return target


def probe(
    project_root: str,
    spec_name: str,
    base: str = "",
    run: list[str] | None = None,
    mode: str = "files",
    max_files: int = 8,
    timeout: int = 600,
    as_json: bool = False,
    record: bool = False,
) -> int:
    git_root = _git_root(project_root)
    if not git_root:
        print("❌ 不是 git 仓库，无法建立基线版本。")
        return 4

    note = ""
    if not base:
        base, note = _base_from_evidence(project_root, spec_name)
    if not base:
        print(f"❌ 无法确定基线提交（{note or '未提供 --base'}）。")
        print("   用 --base <sha> 指定「改动开始前」的提交；探针要靠它回滚实现。")
        return 4
    if _git(["cat-file", "-e", f"{base}^{{commit}}"], git_root).returncode != 0:
        print(f"❌ 基线 {base} 不是有效提交。")
        return 4
    # Resolve to a sha: the marker must be resolvable later by the staleness
    # check, and `11f8b749f~1` satisfies git but not the marker's sha field.
    resolved = _git(["rev-parse", base], git_root).stdout.strip()
    base = resolved or base

    dirty = bool(_git(["status", "--porcelain"], git_root).stdout.strip())
    files = _changed_files(git_root, base)
    if not files:
        print(f"❌ {base} 之后没有任何改动，没有可回滚的东西。")
        return 4
    if len(files) > _MAX_DELTA_FILES:
        print(f"❌ 基线太旧：{base[:8]} 与当前状态差 {len(files)} 个文件。")
        print("   这不是「本次改动」，回滚它等于回滚一段历史，判出来的结论没有意义。")
        print("   用 --base <本次改动前的提交> 指定真正的起点。")
        return 4
    targets = _probe_targets(git_root, files)
    if not targets:
        print(f"ℹ️  {base}..HEAD 改了 {len(files)} 个文件，但没有可执行的运行时文件。")
        print("   纯文档/配置改动没有实现可回滚 —— 这类改动不需要变异探针。")
        return 4
    if len(targets) > max_files and mode == "files":
        print(f"ℹ️  运行时文件 {len(targets)} 个，只探前 {max_files} 个（--max-files 调整）。")
        targets = targets[:max_files]

    commands, source = _verify_commands(project_root, run)
    if not commands:
        print(f"❌ 没有可用的 verify 命令（{source}）。")
        return 4
    bare = [c for c in commands if _looks_bare_interpreter(c)]
    if bare:
        print(f"❌ verify 命令被解析成了裸解释器：`{' '.join(bare[0])}`")
        print("   它只会读 stdin 然后 exit 0 —— 拿它当判据，任何结论都是假的。")
        print("   检查 workflow.json：一条命令要写成 `[\"python3\", \"-m\", \"pytest\"]` 这样的 argv 列表，")
        print("   多条命令则是 `[[...], [...]]`；`[\"python3\", \"-m\", ...]` 会被当成 4 条独立命令。")
        return 4

    na_refactor = _is_behavior_preserving_refactor(project_root, spec_name, files)
    print(f"🔬 变异探针：{spec_name}  ({base[:8]}..当前)")
    for argv in commands:
        print(f"   verify: {' '.join(argv)}  ← {source}")
    runs = 1 if mode == "all" else len(targets)
    if na_refactor:
        touched_tests = [f for f in files if _is_test_path(f)]
        print("   类型=refactor → 行为不变：只跑基线，不做变异回滚。")
        if touched_tests:
            print(
                f"   ⚠️  diff 触及 {len(touched_tests)} 个测试文件：评审时确认断言没有被放宽"
                "—— 这一步探针不再替你判。"
            )
    else:
        print(
            f"   将运行 {runs + 1} 组 verify（1 组基线 + {runs} 组变异；"
            f"每组 {len(commands)} 条命令）；单次超时 {timeout}s"
        )
    if dirty:
        print("   包含未提交改动（已同步进临时 worktree，判定的是当前工作区状态）。")
    print()

    worktree = _add_worktree(git_root, "HEAD")
    if not worktree:
        print("❌ 无法创建临时 worktree（git worktree add 失败）。")
        return 4
    try:
        _sync_worktree(worktree, project_root)
        snapshot = _snapshot(worktree, targets)
        for index, argv in enumerate(commands, 1):
            base_code, base_out = _run_verify(argv, worktree, timeout)
            if base_code != 0:
                print(f"❌ 基线不绿（第 {index} 条命令 exit {base_code}）—— 改动本身就没通过 verify，探针无意义。")
                print("   先让 verify 在 HEAD 上通过，再来问「回滚它会不会红」。")
                for line in base_out.strip().splitlines()[-6:]:
                    print(f"     {line[:160]}")
                return 4
        print(f"   基线: {len(commands)} 条 verify 命令全部通过 ✓")

        if na_refactor:
            na_digest = _probed_diff_digest(git_root, base)
            print()
            print("结论: 行为不变的重构 —— 回滚后仍然全绿是**预期**，不是「判据无牙」。")
            print(f"      未做变异回滚（省下 {len(targets)} 组 verify）。")
            print("      若这条改动其实改了行为，把 spec 的 `> 类型:` 改回 feature/bug 再跑。")
            na_marker = (
                f"<!-- vibe:probe: verdict={VERDICT_NA_REFACTOR}; base={base[:12]}; "
                f"diff={na_digest}; toothless=-; weak=-; bite=- -->"
            )
            print(na_marker)
            if record:
                payload = (
                    f"$ vibe probe {spec_name} --base {base[:8]}\n"
                    f"verdict={VERDICT_NA_REFACTOR}\n"
                    "行为不变的重构：回滚后仍绿是预期，不构成「判据无牙」。\n\n"
                    + na_marker
                )
                written = _record_into_material(project_root, spec_name, payload)
                if written:
                    print(f"\n📝 结论已写入评审材料: {os.path.basename(written)}")
                else:
                    print("\n⚠️  没有找到待决的评审材料（结论: pending），未写入。")
            if as_json:
                print(json.dumps(
                    {
                        "spec": spec_name,
                        "base": base,
                        "verdict": VERDICT_NA_REFACTOR,
                        "skipped_mutations": len(targets),
                        "results": [],
                    },
                    ensure_ascii=False,
                    indent=2,
                ))
            return 0

        results: list[dict] = []
        if mode == "all":
            for path in targets:
                _revert_file(worktree, base, path)
            code, out = _run_all(commands, worktree, timeout)
            verdict, why = _classify(code, out)
            for path in targets:
                results.append({"file": path, "verdict": verdict, "note": why, "exit": code})
            for path in targets:
                _restore_file(worktree, path, snapshot)
        else:
            for index, path in enumerate(targets, 1):
                _revert_file(worktree, base, path)
                code, out = _run_all(commands, worktree, timeout)
                verdict, why = _classify(code, out)
                results.append({"file": path, "verdict": verdict, "note": why, "exit": code})
                _restore_file(worktree, path, snapshot)
                icon = {"bite": "✓", "weak": "⚠️", "toothless": "✗"}[verdict]
                print(f"   [{index}/{len(targets)}] {path:38s} {icon} {why}")
    finally:
        _remove_worktree(git_root, worktree)

    probed_digest = _probed_diff_digest(git_root, base)
    toothless = [r for r in results if r["verdict"] == "toothless"]
    weak = [r for r in results if r["verdict"] == "weak"]
    bitten = [r for r in results if r["verdict"] == "bite"]
    if toothless:
        verdict = VERDICT_TOOTHLESS
    elif weak and not bitten:
        # Everything "failed", but only structurally: no assertion ever ran.
        # Calling that PROBE_BITE would overstate what was proved.
        verdict = VERDICT_WEAK
    else:
        verdict = VERDICT_BITE

    print()
    if toothless:
        print(f"结论: {len(toothless)} 个文件的改动回滚后判据仍然全绿 —— 这些改动没有被任何验证覆盖。")
        print("      同一批改动不可能既「改了行为」又「verify 全过」；两者之一是假的。")
    elif weak:
        print(f"结论: 全部咬住，但 {len(weak)} 个是结构性失败（导入/语法），断言并未执行。")
        print("      这证明代码被引用，不证明行为被检查 —— 值得看一眼断言本身。")
    else:
        print(f"结论: {len(bitten)} 个文件的改动都能让 verify 变红 —— 判据有牙。")
    print(
        "<!-- vibe:probe: "
        + f"verdict={verdict}; base={base[:12]}; diff={probed_digest}; "
        + f"toothless={','.join(r['file'] for r in toothless) or '-'}; "
        + f"weak={','.join(r['file'] for r in weak) or '-'}; "
        + f"bite={','.join(r['file'] for r in bitten) or '-'} -->"
    )

    if record:
        payload = (
            f"$ vibe probe {spec_name} --base {base[:8]}\n"
            f"verdict={verdict}\n"
            + "\n".join(f"{r['file']}: {r['verdict']} ({r['note']})" for r in results)
            + f"\n\n<!-- vibe:probe: verdict={verdict}; base={base[:12]}; diff={probed_digest}; "
            f"toothless={','.join(r['file'] for r in toothless) or '-'}; "
            f"weak={','.join(r['file'] for r in weak) or '-'}; "
            f"bite={','.join(r['file'] for r in bitten) or '-'} -->"
        )
        written = _record_into_material(project_root, spec_name, payload)
        if written:
            print(f"\n📝 结论已写入评审材料: {os.path.basename(written)}")
        else:
            print("\n⚠️  没有找到待决的评审材料（结论: pending），未写入。")

    if as_json:
        print(json.dumps(
            {
                "spec": spec_name,
                "base": base,
                "verify": argv,
                "verdict": verdict,
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        ))
    return 2 if toothless else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vibe probe",
        description="变异探针：回滚改动，验证判据会不会变红（B 类「判据无牙」的机械检查）",
    )
    parser.add_argument("project_root")
    parser.add_argument("spec_name")
    parser.add_argument("--base", default="", help="改动开始前的提交（默认取 evidence 的 Commit）")
    parser.add_argument("--run", default="", help="覆盖 verify 命令（单个命令行字符串）")
    parser.add_argument("--mode", choices=("files", "all"), default="files",
                        help="files: 逐文件回滚（默认）；all: 一次全回滚，只跑一遍")
    parser.add_argument("--max-files", type=int, default=8)
    parser.add_argument("--timeout", type=int, default=600, help="单次 verify 超时秒数")
    parser.add_argument("--record", action="store_true",
                        help="把结论写进该 spec 待决的评审材料（替换占位块）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    import shlex

    run = shlex.split(args.run) if args.run else None
    return probe(
        args.project_root,
        args.spec_name,
        base=args.base,
        run=run,
        mode=args.mode,
        max_files=args.max_files,
        timeout=args.timeout,
        as_json=args.json,
        record=args.record,
    )


if __name__ == "__main__":
    raise SystemExit(main())
