#!/usr/bin/env python3
from __future__ import annotations
"""Generate an independent code review context file."""

import argparse
import os
import re
import subprocess
from datetime import datetime, timezone

from common import (
    atomic_write,
    git_snapshot,
    inline_or_index,
    project_context_digest,
    spec_ac_digest,
    spec_digest,
    validate_artifact_name,
)


def _extract_blocking(text: str) -> tuple[list[str], str]:
    """上一轮材料的 blocking 条目 + 一句「我读到了几条、怎么读的」。

    2026-12-04 实测：旧实现只认 `BLK-N`，但真实材料把 blocking 写成
    `r1 两条 blocking：B1（…）、B2（…）`（gate-kit 8/8 份 BLK=0）。
    于是 `--since-last` 一律打印「（上一轮没有记录 blocking 条目）」——
    **把「有 3 条」说成「没有」**，复审者想核也没东西核，只能靠人写
    「只看 B3」这句话来补。假阴性比沉默更糟：它看起来像「已收敛」。

    三档命中，按可靠性排序：
      1. `BLK-1` / `BLK_1` 编号行（结构化写法，未来 reviewer skill 要求）
      2. `B1（…）` / `B1: …` 编号条目 —— 真实材料的主流写法
      3. 记录里的 `- Blocking: N` 计数（只有数字，没有内容）——
         用来和 1/2 对账，数字对不上就明说，绝不静默当 0。
    """
    items: list[str] = []

    def _scan(block: str) -> list[str]:
        found: list[str] = []
        for line in block.splitlines():
            stripped = line.strip()
            if len(stripped) <= 12:
                continue
            if re.search(r"\bBLK[-_ ]?\d+\b", stripped, re.I):
                found.append(stripped)
        if not found:
            for mm in re.finditer(
                r"^[ \t]*(?:[-*]\s*)?\*{0,2}B(\d+)\*{0,2}\s*[:：（(]\s*([^\n]{6,})",
                block,
                re.M,
            ):
                desc = mm.group(2).strip()
                # 续行会把后面几轮的叙述一起吞进来（"…）。r2 一条 blocking B3…"）。
                # 描述在第一个右括号/句号处收口，避免把历史回顾当成本条内容。
                desc = re.split(r"）。|\)。|。", desc)[0]
                found.append(f"B{mm.group(1)}: {desc}")
        return found

    # 先用「必须修复的问题」这一节：那是本轮的待办清单。
    section = ""
    m = re.search(
        r"^[-*]\s*必须修复的问题[^\n]*\n(.*?)(?=^[-*]\s*已核对的验证证据|^>|^##|\Z)",
        text, re.M | re.S,
    )
    if m:
        section = m.group(1)
    if section.strip() and not re.search(r"无\s*blocking|无\s*阻塞", section, re.I):
        items = _scan(section)

    # 退化：有些材料把 blocking 追加在文件末尾（BLK-1 …），不在任何小节里。
    # 全文扫时必须剔除「结论依据」那几行 —— 那里写的是**历史回顾**
    # （"r1 两条 blocking：B1…、B2…，r3 确认三条均真修"），条目早已闭环，
    # 当成待办就会让复审者去核一堆已经修好的东西。
    if not items:
        # 整段剔除「结论依据」：从该字段起，直到下一个**已知字段名**为止。
        # 用白名单而不是「下一个 - xxx:」——`- BLK-1 边界情况没处理` 没有冒号，
        # 泛匹配会把它一起吞掉（既有测试就靠这种写法）。
        body = re.sub(
            r"^[-*]\s*结论依据[^\n]*"
            r"(?:\n(?![-*]\s*(?:必须修复的问题|已核对的验证证据|Blocking:|结论依据))"
            r"[\s\S])*",
            "",
            text,
            flags=re.M,
        )
        items = _scan(body)
    declared = re.search(r"^-\s*Blocking:\s*(\d+)", text, re.M)
    declared_n = int(declared.group(1)) if declared else None
    if items:
        note = f"（从「必须修复的问题」提取到 {len(items)} 条）"
        if declared_n is not None and declared_n != len(items):
            note = (f"（材料自报 Blocking: {declared_n}，但提取到 "
                    f"{len(items)} 条 —— 按提取到的为准，差额需人工补看）")
        return items[:12], note
    if declared_n:  # 0 或 None 都不算「有」
        return [], (f"（材料自报 Blocking: {declared_n} 条，但「必须修复的问题」段"
                    f"没有可解析的 B<n>/BLK-n 编号 —— 逐条核对时请直接读上一轮材料）")
    return [], "（上一轮没有记录 blocking 条目）"


def _last_decision(project_root: str, spec_name: str | None) -> dict | None:
    """Latest decided review for this spec: {path, commit, blocking[], decision}.

    2026-12-04: the material already stamps `> Commit: <sha>`, so a delta round
    needs no schema change — the previous reviewed commit is on the record.
    """
    if not spec_name:
        return None
    reviews_dir = os.path.join(project_root, ".agents", "reviews")
    if not os.path.isdir(reviews_dir):
        return None
    best = None
    candidates: list[tuple[str, str]] = []
    for name in sorted(os.listdir(reviews_dir)):
        if not name.startswith("review-") or not name.endswith(".md"):
            continue
        path = os.path.join(reviews_dir, name)
        try:
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        head = text[:4000]
        if f"规格: {spec_name}" not in head:
            continue
        if "Decision-Record" not in text:
            continue
        # 待决材料的模板本身就带 `> Decision-Record: pending` —— 只查字段名会
        # 把刚生成、还没人评审的材料当「上一轮已决」，基线随即取到它的 Commit
        # （实测把基线指到了一个 pending 材料上）。必须要求真实值。
        deciding = re.search(r"^>\s*Decision-Record:\s*(\S+)", text, re.M)
        if not deciding or deciding.group(1).strip().lower() in {"pending", "none", "-"}:
            continue
        candidates.append((name, path))

    # 取「有时间戳里最新的那一份」。旧实现边遍历边覆盖，靠的是 listdir 顺序 +
    # 文件名恰好单调；`review-feat-xxx-code-r2.md` 这类无时间戳的名字会把它带偏，
    # 结果把 r1 当上一轮，复审就核错对象。
    def _stamp(path: str) -> tuple[int, str]:
        base = os.path.basename(path)
        m = re.match(r"review-(\d{8})-(\d{6})", base)
        if m:
            return (1, m.group(1) + m.group(2))
        try:
            return (1, f"{os.path.getmtime(path):020.0f}")
        except OSError:
            return (0, base)

    for name, path in sorted(candidates, key=lambda item: _stamp(item[1])):
        text = open(path, encoding="utf-8", errors="replace").read()
        commit = re.search(r"^>\s*Commit:\s*([0-9a-f]{7,40})", text, re.M)
        decision = re.search(r"^>\s*Decision-Record:\s*(\S+)", text, re.M)
        blocking, blocking_note = _extract_blocking(text)
        best = {
            "path": path,
            "commit": commit.group(1) if commit else "",
            "decision": decision.group(1) if decision else "",
            "blocking": blocking,
            "blocking_note": blocking_note,
        }
    return best


def _plan_reference(project_root: str, spec_name: str | None) -> str:
    """One line pointing at the approved plan review, if the project ran one.

    2026-12-04: there are two reviews — plan (design) and code (conformance).
    They are not redundant, but the code round used to re-litigate decisions the
    plan round already settled, which is where duplicate rounds came from.
    Deliberately a POINTER, not the plan's content: parsing decisions out of a
    prose review would be guessing.
    """
    if not spec_name:
        return ""
    try:
        import advance_checklist
        versions = advance_checklist._plan_eval_files(project_root, spec_name)
    except Exception:  # noqa: BLE001
        return ""
    if not versions:
        return ""
    latest = max(versions)
    return (
        f"本 spec 的 plan 已通过评审（`{versions[latest]}`，v{latest}）。"
        "实现与 plan 冲突时以 plan 为准；"
        "plan 层面已定的取舍不要在本轮重新当 blocking 提出（可记 nit 并说明）。"
    )


# Claims a re-review must verify against the DIFF, not the narrative.
# Measured root cause of 8 of 13 rounds in one incident (42 min): the author
# wrote "已删除/已刷新" and the artifact never changed. The review read the
# message, believed it, and the next round discovered the delta was zero.
_CLAIM_RE = re.compile(
    r"(已\s*(?:修复|修好|改正|删除|删掉|移除|刷新|改为|改成|补上|加上|落盘)"
    r"|修复了|补了|删了)"
)


def _claims_since(project_root: str, base_commit: str) -> tuple[list[dict], str]:
    """Collect 'I fixed X' claims from commits made since the reviewed commit.

    Returns (claims, note). Each claim keeps the short sha of the commit that
    made it, so the reviewer can jump to it.
    """
    if not base_commit:
        return [], "（上一轮没记录基线提交，无法枚举声明）"
    try:
        proc = subprocess.run(
            ["git", "log", f"{base_commit}..HEAD", "--no-merges",
             "--format=@@%h%n%B"],
            cwd=project_root, capture_output=True, text=True,
        )
    except OSError:
        return [], "（git 不可用，无法枚举声明）"
    if proc.returncode != 0:
        return [], f"（`git log {base_commit}..HEAD` 失败，无法枚举声明）"
    claims: list[dict] = []
    for block in proc.stdout.split("@@"):
        block = block.strip()
        if not block:
            continue
        lines = block.splitlines()
        sha = lines[0].strip()
        for line in lines[1:]:
            text = line.strip().lstrip("-*").strip()
            if not text or len(text) < 6:
                continue
            if _CLAIM_RE.search(text):
                claims.append({"sha": sha, "text": text[:160]})
    return claims[:12], ""


def _runtime_files_in_diff(diff: str) -> list[str]:
    """Runtime files touched by this diff (empty for docs-only work).

    Lazy import: `commit` owns the runtime-extension list, and duplicating it
    here is how two lists drift apart (measured once already: `.mjs/.cjs/.css`
    were missing from one of them).
    """
    paths = re.findall(r"^diff --git a/(\S+) b/", diff or "", re.MULTILINE)
    if not paths:
        return []
    try:
        from commit import _runtime_files_by_extension
    except Exception:  # noqa: BLE001 - never break review generation over this
        return []
    return _runtime_files_by_extension(list(dict.fromkeys(paths)))


def _prior_section(project_root: str, last: dict) -> tuple[str, str]:
    """Return (section markdown, instruction) for a re-review round.

    2026-12-04: the material's own diff is already "working tree vs the commit
    before this work", so recomputing `git diff <Commit>` duplicates it — the
    first draft of this did exactly that and produced a LARGER file than the
    full round. What a re-review actually lacks is context: the previous round's
    blocking findings and a narrowed mandate. Those are what this adds.
    """
    note = last.get("blocking_note", "")
    if last["blocking"]:
        blocking = "\n".join(f"- {b}" for b in last["blocking"])
        if note:
            blocking += f"\n\n> 提取口径{note}"
    else:
        blocking = f"- {note or '（上一轮没有记录 blocking 条目）'}"
    claims, claim_note = _claims_since(project_root, last["commit"])
    if claims:
        claim_lines = "\n".join(
            f"- [ ] `{c['sha']}` {c['text']}  → 待映射 hunk" for c in claims
        )
        claim_section = (
            "## 本轮作者声明（逐条映射到 hunk）\n\n"
            f"{claim_lines}\n\n"
            "**映射不到的声明 = 未落盘 = blocking。** 不要用 commit message 的文字当依据，只认 diff。\n"
        )
    else:
        claim_section = (
            "## 本轮作者声明\n\n"
            f"未从提交信息里识别到\"已修复/已删除/已刷新\"类声明{('：' + claim_note) if claim_note else ''}。\n"
            "如果作者在对话里声称修了什么，把它补进这里再核。\n"
        )
    section = f"""## 上一轮结论（必须先逐条核对）

- 上一轮材料: `{os.path.basename(last['path'])}`
- 上一轮基线提交: `{last['commit'] or '未记录'}`

{blocking}

{claim_section}
"""
    instruction = (
        "本轮是**复审**，只需做三件事：(1) 逐条核验上一轮每个 blocking 是否真的修好"
        "（指出对应的 diff 行）；(2) 把\"本轮作者声明\"逐条映射到 `file:line`，映射不到即 blocking；"
        "(3) 审查本次 diff。"
        "已批准的设计取舍不要重开——若你认为它仍然错，归为 nit 并说明理由，不要标 blocking。"
    )
    return section, instruction


def generate_review(
    project_root: str,
    spec_name: str | None = None,
    reviewer: str = "",
    session_file: str = "",
    token_summary: str = "",
    since_last: bool = False,
    full: bool = False,
) -> str | None:
    if spec_name:
        spec_name = validate_artifact_name(spec_name, "规格名称")
    reviews_dir = os.path.join(project_root, ".agents", "reviews")
    os.makedirs(reviews_dir, exist_ok=True)

    now = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    review_file = os.path.join(reviews_dir, f"review-{now}.md")

    # B4 provenance (audit G1-3): machine facts about the generation
    # process, stamped into the context file header. session/token come
    # from args or the host environment; anything not provided is
    # recorded as "none" — never fabricated.
    session_file = session_file or os.environ.get("VIBE_REVIEW_SESSION_FILE", "")
    token_summary = token_summary or os.environ.get("VIBE_REVIEW_TOKEN_SUMMARY", "")

    # 先定位上一轮 decided 材料：增量复审要用它的 Commit 当 diff 基线，
    # 否则「上一轮之后已提交的改动」根本不在材料里（HEAD..worktree 只看得见
    # 未提交部分），reviewer 只能核「说的修好」却看不到改动本身。
    last = _last_decision(project_root, spec_name) if spec_name else None
    # 2026-12-04: `--since-last` used to be opt-in, so whether a re-review got
    # the prior findings depended on the agent remembering a flag — the exact
    # "language constraint where a mechanism belongs" shape. Now the default is
    # AUTO: a decided prior round exists -> delta; none -> full. `--full` forces
    # a full round for the cases where the change outgrew "local patching"
    # (rewritten implementation, scope changed), and explicit `--since-last`
    # keeps its loud fallback warning.
    auto_delta = bool(last) and not full
    effective_delta = since_last or auto_delta
    scope_paths: list[str] = []
    if effective_delta and last:
        # 增量 = 「本 spec 在上一轮之后又改了什么」，两个维度缺一不可：
        # 基线（上一轮 Commit）+ 边界（本 spec 涉及范围）。
        #
        # 边界解析不出来（spec 没写 ## 涉及范围，或里面没有反引号路径）时
        # **必须不过滤**：只用「自带产物」当边界会把真正的代码改动全部排除，
        # 材料于是显示「边界内没有改动」——那是最坏的一种假阴性。
        declared = _spec_scope_paths(project_root, spec_name)
        if declared:
            scope_paths = declared + _spec_own_artifacts(spec_name)
        else:
            # 边界为空 = 无法界定「哪些改动属于本 spec」。宁可不筛（看多）
            # 也不能筛错（看漏）。但必须说出来——reviewer 与作者都要知道
            # 这份材料没过滤，且原因在 spec 缺 `## 涉及范围`。
            print("ℹ️  本 spec 未声明 `## 涉及范围`，复审 diff 不做边界过滤"
                  "（无法界定归属；补上范围可显著缩小后续轮次的材料）")
    diff, diff_report = _git_diff(
        project_root,
        base=(last["commit"] if effective_delta and last and last.get("commit") else ""),
        scope=scope_paths or None,
        scope_missing=bool(effective_delta and last and not scope_paths),
    )
    branch = _git_branch(project_root)
    agents_md = _read(os.path.join(project_root, "AGENTS.md"))
    # 2026-12-03: AGENTS.md used to be embedded verbatim here. Measured on a
    # real project: 175,558 chars — 90% of it unrelated to the current diff,
    # re-charged on every review round. Long files now render as a line-numbered
    # index + review-relevant excerpts + an explicit "not inlined" list, so the
    # material never silently omits a section the reviewer needed.
    agents_block = (
        inline_or_index(agents_md, path="AGENTS.md")
        if agents_md
        else "(AGENTS.md 未找到 — 请先运行 init_project.py)"
    )
    spec_content = ""
    if spec_name:
        spec_file = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
        spec_content = _read(spec_file) or ""
        if not spec_content:
            print(f"❌ 规格不存在: {spec_name}")
            return None
    spec_version = spec_digest(spec_content) if spec_content else "N/A"
    ac_version = spec_ac_digest(spec_content) if spec_content else "N/A"
    context_digest = project_context_digest(project_root)
    git = git_snapshot(project_root)

    # 2026-12-04: incremental round. A 5-line tweak used to force a full re-read
    # of spec + diff + the same four-dimension checklist, which is what made
    # "re-review after every small fix" slow. In delta mode the material carries
    # the prior findings and only the changes since the reviewed commit, and says
    # exactly what is NOT inlined.
    delta_section = ""
    delta_instruction = _plan_reference(project_root, spec_name)
    # Cheap (scans the reviews dir) and needed by BOTH the delta section and the
    # range fallbacks below: the previous round's `Commit:` is the only baseline
    # available when the work is already committed and no evidence was recorded.
    last = _last_decision(project_root, spec_name) if spec_name else None
    if effective_delta:
        if last:
            _section, _instruction = _prior_section(project_root, last)
            delta_section = _section
            delta_instruction = (_instruction + "\n\n" + delta_instruction).strip()
        elif since_last:
            # Never silently degrade to a normal round: say why.
            print("⚠️  --since-last: 没找到可用的上一轮记录（或缺 Commit），本轮按完整评审生成。")
            effective_delta = False
        else:
            effective_delta = False

    # 2026-12-04: B-class failures (47% of one 172-min incident) were criteria
    # that stayed green no matter what. `vibe probe` answers it mechanically, but
    # a mechanism nobody invokes at the decision point is indistinguishable from
    # no mechanism — so the material itself demands the verdict.
    runtime_files = _runtime_files_in_diff(diff)
    probed_range = "工作区改动"
    if diff_report.get("base"):
        probed_range = f"{diff_report['base'][:8]}..当前" + (
            "（已按 spec 边界过滤）" if diff_report.get("filtered") else ""
        )
    _base = ""
    _absence = ""
    if not runtime_files:
        # Work may already be committed (author reviewed late). Fall back to the
        # range the probe would use, so the nudge does not silently vanish — an
        # absent nudge looks exactly like "nothing to probe".
        try:
            from mutation_probe import _base_from_evidence

            _base, _ = _base_from_evidence(project_root, spec_name or "")
        except Exception:  # noqa: BLE001
            _base = ""
        _base = _base or (last or {}).get("commit", "")
        if _base:
            try:
                # 同一套边界必须用在这里：否则 probe 清单会把别的 spec 的
                # 运行时文件也算进来（基线一换就会发生），reviewer 被要求
                # 回滚一堆与本次无关的东西。
                _committed_args = ["git", "-C", project_root, "diff", "--binary",
                                   f"{_base}..HEAD", "--"]
                if scope_paths:
                    _committed_args += scope_paths
                _committed = subprocess.run(
                    _committed_args, capture_output=True, text=True, timeout=15,
                ).stdout
            except (OSError, subprocess.SubprocessError):
                _committed = ""
            runtime_files = _runtime_files_in_diff(_committed)
            if runtime_files:
                probed_range = f"{_base[:8]}..HEAD（改动已提交）"
            else:
                # A baseline with nothing after it is a DIFFERENT fact from
                # "no baseline" — say which one it is.
                _absence = f"自 {_base[:8]} 以来没有新的运行时改动"
        else:
            _absence = "工作区无改动，且找不到基线（无 evidence 的 Commit、也无上一轮评审记录）"

    if runtime_files:
        probe_section = (
            "## 变异探针（判据是否有牙）\n\n"
            f"本次改动触及 {len(runtime_files)} 个运行时文件（范围：{probed_range}）："
            + "、".join(f"`{f}`" for f in runtime_files[:6])
            + ("…" if len(runtime_files) > 6 else "")
            + "\n\n"
            "作者应已运行 `vibe probe <project> <spec>`，并在下方粘贴其结论"
            "（形如 `<!-- vibe:probe: verdict=PROBE_BITE ... -->`）。\n\n"
            "**若没有该结论：把「回滚这些改动后 verify 是否仍绿」列为第一条 blocking。**"
            "无牙的判据与没有判据等价——它让「实现错了」和「实现对了」在 verify 里长得一模一样。\n\n"
            "```text\n(等待作者粘贴 probe 结论)\n```\n\n"
        )
    else:
        probe_section = ""
        if spec_name and _absence:
            print(f"⚠️  未包含「变异探针」节：{_absence}。")
            if "找不到基线" in _absence:
                print("   要评审已提交的改动，先录 evidence，或单独跑 `vibe probe --base <sha>`。")

    # 2026-12-04: D-class (16% of one incident) was "a wrong approach patched
    # three times, then deleted". The reviewer cannot see it in a diff and the
    # builder cannot see it from inside the patch; the one mechanical trace is
    # rework — lines added earlier in this spec and deleted later.
    churn_section = ""
    try:
        import churn_scan

        _churn = churn_scan.scan(project_root, spec_name or "", base=_base)
    except Exception:  # noqa: BLE001 - never break review generation over this
        _churn = {"verdict": "CHURN_UNKNOWN"}
    # Literal, not the module attribute: the import above may have failed.
    if _churn.get("verdict") == "CHURN_HIGH":
        top_files = sorted(
            ((k, v) for k, v in (_churn.get("per_file") or {}).items() if v),
            key=lambda kv: -kv[1],
        )[:3]
        churn_section = (
            "## 返工信号（是不是在给错的做法打补丁）\n\n"
            f"自 `{_churn['base'][:8]}` 以来，运行时文件新增 {_churn['added']} 行，"
            f"其中 **{_churn['rework']} 行是「本 spec 内先加后删」**"
            f"（占 {_churn['ratio'] * 100:.0f}%）。\n"
            + ("".join(f"· `{path}` 返工 {count} 行\n" for path, count in top_files))
            + (
                f"\n单次删除最多的提交：`{_churn['commits'][0]['sha']}` "
                f"一次删掉自己先前写的 {_churn['commits'][0]['rework']} 行"
                f"（{_churn['commits'][0]['subject'][:60]}）。\n"
                if _churn.get("commits")
                else ""
            )
            + (
                "".join(
                    f"· 补丁链：`{path}` 本 spec 内被修了 {len(commits)} 次\n"
                    for path, commits in list(_churn.get("patch_chain", {}).items())[:3]
                )
            )
            + "\n若**本轮**又要加第 N+1 条规则 / 特例才能让判定成立，先停："
            "规则越来越多，通常说明输入不足以判定意图。\n"
            "那种情况下正确动作是改判据边界（例如三分法 + 无法判定就报红），"
            "而不是继续加规则——实测这类「推倒重来」的决定晚一轮就多花 2~4 轮。\n\n"
        )

    gen_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # 模式声明：reviewer 必须知道自己这轮的授权范围，否则「只审增量」和
    # 「审全量」在他眼里长得一样 —— 他可能放过增量外的旧问题，也可能重开
    # 已定的设计取舍。两种错都发生过。
    if effective_delta and last:
        mode_note = (
            f"> **本轮为增量复审**（上一轮材料 `{os.path.basename(last['path'])}`，"
            f"基线 `{(last.get('commit') or '')[:8] or '未记录'}`）。授权只看两件事："
            "上一轮 blocking 是否真修、本轮声明是否落到 hunk。\n"
            "> 若你认为本次改动已超出「局部修补」（重写了实现 / 范围变了），"
            "不要勉强按增量审——说明理由，让作者用 `vibe review --full` 重出全量材料。\n\n"
        )
    elif full:
        mode_note = (
            "> **本轮为全量评审**（`--full`）。需覆盖 spec 全部验收标准，"
            "不假定上一轮的任何结论仍然成立。\n\n"
        )
    else:
        mode_note = ""
    content = f"""# Code Review — {now}

> 规格: {spec_name or 'N/A'} | 规格摘要: {spec_version} | 上下文摘要: {context_digest} | 结论: pending | 分支: {branch}
> AC摘要: {ac_version}
> Commit: {git['commit']} | Snapshot: {git.get('snapshot', 'N/A')} | Created-At: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} | 工作区: {git['worktree']} | Reviewer: {reviewer or '未记录'} | Role: reviewer
> Decision-Record: pending
> Gen-Provenance: pid={os.getpid()} utc={gen_utc} session={session_file or 'none'} tokens={token_summary or 'none'}

将 `pending` 改为 `approved` 或 `changes-requested`，并在下方记录依据。

## 项目上下文

{agents_block}

## 功能规格

{spec_content if spec_content else '(未指定规格文件)'}

{delta_section}{probe_section}{churn_section}{_scope_note(diff_report)}## 变更内容 (git diff，全量参考)

```diff
{diff if diff else '(无变更)'}
```

## 审查要点

{mode_note}请独立审查以下方面（不要受实现 Agent 的上下文影响）。
动手查之前，先用一句话列出这份 diff 的风险点（最多 5 条），再逐项核查——先列后查比边读边找更容易发现跨文件影响。

{delta_instruction}

### 安全
- 是否符合项目定义的安全规则与风险边界？
- 输入、权限、数据与依赖边界是否经过验证？
- 是否引入项目未接受的安全风险？

### 逻辑
- 边界情况是否处理？
- 并发场景是否安全？
- 错误处理是否完整？

### 质量
- 命名是否清晰、符合项目规范？
- 是否有不必要的复杂度？
- 是否有遗漏的测试覆盖？

### 影响
- 对现有功能是否有破坏性变更？
- 性能是否有明显退化？
- 依赖是否合理？

## 审查纪律

以下五条约束的是**结论怎么下**，不是"还要查什么"。违反它们比漏查更糟：
漏查可能被下一轮发现，错误的结论会被当成已核实。

1. **有界搜索找不到 ≠ 不存在**。grep / 搜索只覆盖你查过的范围，没匹配到
   不能推出"没有"。要么扩大范围确认，要么写明"未找到，范围限于 X"。
2. **源码里有测试 ≠ 测试跑过**。看到 test 文件不代表它执行过；执行记录
   只对它记录的 revision 和环境有效。
3. **证据分层**。区分：代码支持的事实 / 作者声称 / 你的推断 / 实际观察到的
   执行结果 / 仍未解决。不要把"作者说修了"当成"已修复"。
4. **不要为每个维度都编一个结论**。没有发现就写"未发现"；用"无明显问题"
   逐项填充，会让"填满了"看起来像"覆盖了"。
5. **找不到缺陷 ≠ 覆盖完整**。通过只说明"在这份材料范围内没发现问题"，
   不等于代码正确。

## 审查结论与依据

> Rule 55: 审查必须检查内容，不能只确认存在。"看起来没问题"不是有效审查。
> 结论依据必须引用至少一个具体的 diff 观察、spec 条款或验收标准。

每条发现都要带**证据锚**，用一个标记开头：

- `[diff]` — 能指向 diff 里的具体行（最强，优先用这个）
- `[spec]` — 引用 spec 条款或 AC 编号
- `[推断]` — 以上都做不到，只是你的判断。**允许写，但必须标出来**

证据不足时请"标 `[推断]` 并写下"，不要"因为不确定就省略"——
被静默省略的真实问题，没有人会知道它被丢掉过。留一条错的代价只是几秒注意力，
丢一条对的代价是一个永远不会被发现的缺陷。

**保护主题**：diff 涉及以下任一项时，不能用"未见问题"结案，必须指出具体行，
或明确写"未核到，原因是 X"：内存安全 / 并发与锁 / 声明与定义一致性 /
行为或兼容性变更 / 参数接收但未使用。这些主题上"我觉得没问题"不算证据。

- 结论依据 (每条带 [diff]/[spec]/[推断] 标记):
- 必须修复的问题 (引用具体文件和行号，带标记):
- 已核对的验证证据 (引用 AC 编号和对应的测试/截图/交互记录):
"""
    atomic_write(review_file, content)

    print(f"✅ 审查上下文已生成: {review_file}")
    if _churn.get("verdict") == "CHURN_HIGH":
        print(
            f"♻️  本 spec 已有 {_churn['rework']} 行返工"
            f"（占新增 {_churn['ratio'] * 100:.0f}%）：若这轮又要加规则才能判定，"
            "先考虑改做法而不是继续打补丁。"
        )
    if _runtime_files_in_diff(diff):
        print("🔬 送审前建议先跑变异探针（回滚改动，看 verify 会不会红）：")
        vibepy = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vibe.py")
        print(f"     python3 {vibepy} probe {project_root} {spec_name or '<spec>'}")
        print("   判不出红的判据会被直接点名——那正是「假绿」的来源。")
    print(f"📤 将该文件路径粘贴到一个新的 Codex 会话中。")
    print(f"   新的会话会加载 \"Vibe Coding Reviewer\" Skill（与本核心 Skill 同一套件），")
    print(f"   独立审查本工作并通过 scripts/review_decision.py 记录结论。")
    print(f"   如尚未安装该辅助 Skill，请运行：")
    print(f"     python3 <vibe-coding-skill>/scripts/vibe.py install-auxiliary --all")
    return review_file


_PER_FILE_LIMIT = 4000
_TOTAL_LIMIT = 60000


def _truncate_diff_by_file(out: str) -> str:
    """按文件分块截断 diff，保留每块的轮廓而不是砍掉整个尾部。

    2026-11-26: 旧实现是 `out[:15000] + "(truncated)"`，实测 56000 字符的
    diff 只留 15016 —— reviewer 看不到后面 73% 的变更，而材料包头部的
    Snapshot 仍是完整的，看起来"材料齐全"。漏审由此发生且无任何信号。

    现在：
      - 每块（一个文件）超过 _PER_FILE_LIMIT 时保留头 60% + 尾 40%，
        中间插一行说明省略了多少字符；
      - 总量超过 _TOTAL_LIMIT 时才裁掉**后面整个文件**，并显式列出
        被裁掉的文件名（reviewer 知道还要去看哪些文件）；
      - 末尾永远附一份「文件清单 + 是否被裁剪」的索引。
    """
    if len(out) <= _PER_FILE_LIMIT:
        return out

    # 按 `diff --git` 切块；没有 diff 头（如未跟踪文件清单）就整体算一块
    chunks = re.split(r"(?m)^(?=diff --git )", out)
    chunks = [c for c in chunks if c.strip()]

    rendered: list[str] = []
    cut_files: list[str] = []
    total = 0

    for chunk in chunks:
        m = re.search(r"(?m)^diff --git a/(\S+) b/(\S+)", chunk)
        name = m.group(2) if m else "(非 diff 段)"

        if len(chunk) > _PER_FILE_LIMIT:
            head_len = int(_PER_FILE_LIMIT * 0.6)
            tail_len = _PER_FILE_LIMIT - head_len
            omitted = len(chunk) - head_len - tail_len
            chunk = (
                chunk[:head_len]
                + f"\n... (本文件省略 {omitted} 字符，共 {len(chunk)}；"
                  f"看全文: git diff HEAD -- {name}) ...\n"
                + chunk[-tail_len:]
            )

        if total + len(chunk) > _TOTAL_LIMIT:
            cut_files.append(name)
            continue

        rendered.append(chunk)
        total += len(chunk)

    index = ["", "---", "## diff 索引（本材料包覆盖范围）", ""]
    index.append(f"共 {len(chunks)} 个文件块；完整渲染 {len(rendered)} 个"
                 f"{f'，**裁剪 {len(cut_files)} 个**' if cut_files else ''}。")
    if cut_files:
        index.append("")
        index.append("🔴 以下文件**未包含**在本材料包里（reviewer 必须单独看）：")
        for n in cut_files:
            index.append(f"  - {n}  （`git diff HEAD -- {n}`）")
    index.append("")
    index.append("（单块超过 4000 字符的文件会保留头尾、省略中间，已标注省略字符数。）")

    return "\n\n".join(rendered) + "\n".join(index)


_SCOPE_INCLUDE_LABELS = ("新增文件", "修改文件", "删除文件", "提交既有修改")
# 这些段写的是「本 spec 不该碰的东西」，当成边界会把无关文件全收进来。
_SCOPE_EXCLUDE_HINTS = ("不动文件", "无影响", "跨仓", "不修改", "禁止修改")


def _spec_scope_paths(project_root: str, spec_name: str) -> list[str]:
    """spec 自述的改动边界：`## 涉及范围` 里声明过的文件路径。

    2026-12-04：评审材料原来给的是「工作区全部改动」，不分 spec。真实项目上
    一份 r3 材料 13 KB 的 diff 里混着两个 `docs/proposal-*.md` —— 那是**另一个
    spec** 的在途工作。reviewer 每次都在读别人的东西，这才是独立评审慢的
    具体来源（不是材料总大小）。

    只取「新增/修改/删除/提交既有修改」几条下的反引号路径；
    「不动文件 / 无影响 / 跨仓」写的是禁区，收进来会把边界撑成全集。

    返回 [] 表示解析不出边界 —— 调用方必须退回全量，不能悄悄过滤成空。
    """
    spec_path = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
    try:
        with open(spec_path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return []
    section = re.search(r"^##\s*涉及范围(.*?)(?=^##\s|\Z)", text, re.M | re.S)
    if not section:
        return []
    paths: list[str] = []
    active = False
    for line in section.group(1).splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        label_hit = re.match(r"^[-*]\s*\*{0,2}([^*:：（(]+)", stripped)
        if label_hit:
            label = label_hit.group(1)
            if any(h in label for h in _SCOPE_EXCLUDE_HINTS):
                active = False
                continue
            active = any(lbl in label for lbl in _SCOPE_INCLUDE_LABELS)
            if not active:
                continue
        elif not active:
            continue
        for token in re.findall(r"`([^`]+)`", stripped):
            # 只去掉明确的 `./` 前缀。`lstrip("./")` 会把 `.agents/...` 削成
            # `agents/...`（它删集合里能匹配的所有前导字符），边界随即失配。
            token = token.strip()
            while token.startswith("./"):
                token = token[2:]
            if not token or " " in token:
                continue
            # 只要看起来像路径的：带目录分隔，或带扩展名。
            # 误收无害（git 对不存在/无匹配的 pathspec 静默忽略），漏收才有害。
            if "/" in token or re.search(r"\.[A-Za-z0-9]{1,6}$", token):
                paths.append(token)
    seen: set[str] = set()
    return [p for p in paths if not (p in seen or seen.add(p))]


def _spec_own_artifacts(spec_name: str) -> list[str]:
    """本 spec 的治理产物：改了它们也算「本次改动」，必须留在边界内。

    用 `*<spec>*` 而不是 `<dir>/` 目录前缀 —— 实测后者会把
    `plans/feat-ledger-gate-generalize.md`（另一个 spec 的 plan）收进来。
    """
    return [
        f".agents/specs/{spec_name}.md",
        f".agents/intents/{spec_name}.md",
        f".agents/plans/*{spec_name}*",
        f".agents/evidence/{spec_name}/",
        f".agents/changelogs/*{spec_name}*",
    ]


def _pathspec_matches(path: str, specs: list[str]) -> bool:
    """单个文件是否落在 pathspec 集合内（含 git 的 glob 语义）。"""
    import fnmatch

    for spec in specs:
        if spec.endswith("/"):
            if path.startswith(spec):
                return True
            continue
        if any(ch in spec for ch in "*?["):
            if fnmatch.fnmatch(path, spec):
                return True
            continue
        if path == spec or path.startswith(spec.rstrip("/") + "/"):
            return True
    return False


def _scope_note(report: dict) -> str:
    """把「这份 diff 是怎么筛出来的」写进材料，绝不静默。

    过滤不告知 = reviewer 以为自己看到了全部，实际只看到一段 —— 那比不过滤
    更危险。这里必须同时说清三件事：基线是什么、边界是什么、哪些改动被排除。
    """
    lines: list[str] = []
    if report.get("filtered"):
        base = report.get("base") or ""
        lines.append("> **本次 diff 已按 spec 边界过滤**"
                     + (f"，基线为上一轮评审提交 `{base[:8]}`" if base else "") + "。")
        lines.append("> 边界取自 spec 的 `## 涉及范围` + 本 spec 自带产物"
                     "（spec/intent/plan/evidence/changelog）。")
        excluded = report.get("excluded") or []
        if excluded:
            # 受管产物（activity/changelog/别的 spec 的 evidence…）逐条列出来
            # 只是把省下的字节还回去，reviewer 也不可能逐个去看 —— 报数量即可。
            # 非 .agents/ 的文件才是「可能属于本 spec 却被排除」的候选，必须点名。
            managed = [n for n in excluded if n.startswith(".agents/")]
            outside = [n for n in excluded if not n.startswith(".agents/")]
            if outside:
                lines.append(f"> 边界外另有 {len(outside)} 个改动**未内联**（不属于本 spec）：")
                for name in outside[:8]:
                    lines.append(f">   - `{name}`")
                if len(outside) > 8:
                    lines.append(f">   - … 还有 {len(outside) - 8} 个")
            if managed:
                lines.append(
                    f"> 另有 {len(managed)} 个 `.agents/` 受管产物（activity / changelog / "
                    "其他 spec 的 evidence 等）未内联。"
                )
            if outside or managed:
                lines.append("> 如果你认为上面某个其实属于本 spec，说明理由并要求作者补进涉及范围，"
                             "不要默认它无害。")
        if report.get("base_note"):
            lines.append(f"> ⚠️ {report['base_note']}")
    elif (report.get("excluded") or []):
        lines.append("> 本次 diff 未过滤（首轮 / --full）。以下改动不在 spec 涉及范围内，"
                     "可能是别的 spec 的在途工作：")
        for name in report["excluded"][:12]:
            lines.append(f">   - `{name}`")
    if report.get("scope_missing"):
        lines.append("> ⚠️ 本 spec 没写 `## 涉及范围`，所以无法按边界过滤 —— "
                     "上面这些「不属于本 spec」的判定只是启发式。补上范围后，"
                     "后续复审会自动缩小到本 spec 的改动。")
    return ("\n".join(lines) + "\n\n") if lines else ""



# ── 2026-12-05: 敏感与无审查价值的路径不进 review 材料 ───────────────
# 起因：实测 `_git_diff` 会把误提交的私钥原文整段写进 review 文档
# （review 文档会入库、会被送给 LLM 审查）。这不是"省时间"问题，是泄露。
# 只排除两类确定不该看的：凭据、锁文件。
# 刻意不排除：测试文件（测试本身的假绿要靠 review 发现）、生成代码
# （可能被手改过）、二进制（去掉 --binary 后它只显示一行摘要，
# "这个文件变了"本身是有效信息）。
_SENSITIVE_BASENAMES = {
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
    ".netrc", "_netrc", ".npmrc", ".pypirc", ".dockercfg",
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "poetry.lock", "Cargo.lock", "go.sum", "uv.lock",
}
_SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks")
_SENSITIVE_DIRS = (".ssh", ".aws")
_SENSITIVE_PREFIXES = (".env",)   # .env / .env.local / .env.production

_SENSITIVE_EXCLUDES = (
    [f":(exclude,glob)**/{n}" for n in sorted(_SENSITIVE_BASENAMES)]
    + [f":(exclude,glob)**/*{sx}" for sx in _SENSITIVE_SUFFIXES]
    + [f":(exclude,glob)**/{d}/**" for d in _SENSITIVE_DIRS]
    + [f":(exclude,glob)**/{px}" for px in _SENSITIVE_PREFIXES]
    + [f":(exclude,glob)**/{px}*" for px in _SENSITIVE_PREFIXES]
)


def _is_sensitive_path(name: str) -> bool:
    """凭据 / 锁文件：不进材料，也不在材料里留原文。

    判定用 basename 精确匹配 + 后缀/前缀，不依赖 glob 的 `**` 语义
    （fnmatch 的 `**` 不是递归通配，和 git pathspec 不一致）。
    """
    base = name.rsplit("/", 1)[-1]
    if base in _SENSITIVE_BASENAMES:
        return True
    if base.endswith(_SENSITIVE_SUFFIXES):
        return True
    if any(seg in _SENSITIVE_DIRS for seg in name.split("/")[:-1]):
        return True
    if base.startswith(_SENSITIVE_PREFIXES):
        return True
    return False


def _git_diff(root: str, base: str = "", scope: list[str] | None = None,
              scope_missing: bool = False) -> tuple[str, dict]:
    """本次要审的 diff + 一份「边界报告」。

    2026-12-04：新增 `base` 与 `scope` 两个维度。
      · `base`：增量复审时用上一轮评审的 Commit，而不是 HEAD ——
        否则「上一轮之后已提交的改动」根本不在材料里（`HEAD..worktree` 只
        看得见未提交部分），reviewer 无从核验「说的修好」。
      · `scope`：本 spec 的改动边界。没有它，材料里会混进别的 spec 的在途工作，
        reviewer 花时间读无关内容，还会把别人的改动当成本次评审对象。

    两个维度都带兜底：base 解析不出来就退回 HEAD；scope 为空就不过滤。
    **绝不静默** —— 返回的 report 里写明用了哪个 base、排除了哪些文件。
    """
    report: dict = {"base": "", "scope": [], "excluded": [], "filtered": False,
                    "scope_missing": bool(scope_missing), "sensitive": []}
    pathspec = list(scope or [])
    # git 命令用的路径集：始终附上敏感排除。scope 的布尔判断仍用 pathspec，
    # 否则 `if pathspec:` 会恒真，破坏 untracked 过滤与边界报告。
    git_paths = (pathspec or ["."]) + _SENSITIVE_EXCLUDES
    try:
        inside = subprocess.run(
            ["git", "-C", root, "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if inside.returncode != 0:
            return "(当前目录不是 Git 工作区)", report

        def _rev_ok(sha: str) -> bool:
            if not sha:
                return False
            return subprocess.run(
                ["git", "-C", root, "cat-file", "-e", f"{sha}^{{commit}}"],
                capture_output=True, text=True, timeout=5,
            ).returncode == 0

        if base and not _rev_ok(base):
            report["base_note"] = f"基线 {base[:8]} 已不可解析，退回工作区对比"
            base = ""

        # ── 已跟踪改动 ────────────────────────────────
        if base:
            report["base"] = base
            tracked = subprocess.run(
                ["git", "-C", root, "diff", base, "--", *git_paths],
                capture_output=True, text=True, timeout=15,
            ).stdout.strip()
        elif _rev_ok("HEAD"):
            if pathspec:
                tracked = subprocess.run(
                    ["git", "-C", root, "diff", "HEAD", "--", *git_paths],
                    capture_output=True, text=True, timeout=15,
                ).stdout.strip()
            else:
                tracked = subprocess.run(
                    ["git", "-C", root, "diff", "HEAD", "--", *git_paths],
                    capture_output=True, text=True, timeout=15,
                ).stdout.strip()
        else:
            tracked = ""
            if pathspec:
                staged = subprocess.run(
                    ["git", "-C", root, "diff", "--cached", "--", *git_paths],
                    capture_output=True, text=True, timeout=15,
                ).stdout.strip()
                unstaged = subprocess.run(
                    ["git", "-C", root, "diff", "--", *git_paths],
                    capture_output=True, text=True, timeout=15,
                ).stdout.strip()
            else:
                staged = subprocess.run(
                    ["git", "-C", root, "diff", "--cached", "--", *git_paths],
                    capture_output=True, text=True, timeout=15,
                ).stdout.strip()
                unstaged = subprocess.run(
                    ["git", "-C", root, "diff", "--", *git_paths],
                    capture_output=True, text=True, timeout=15,
                ).stdout.strip()
            tracked = "\n\n".join(part for part in (staged, unstaged) if part)

        # ── 未跟踪文件（新增文件常在这里）────────────────
        untracked_result = subprocess.run(
            ["git", "-C", root, "ls-files", "--others", "--exclude-standard"],
            capture_output=True, text=True, timeout=10,
        )
        untracked_all = [line for line in untracked_result.stdout.splitlines() if line]
        # 敏感文件即便未跟踪也不列进材料（文件名本身可能暴露用途）
        _sens_untracked = [f for f in untracked_all if _is_sensitive_path(f)]
        if _sens_untracked:
            report["sensitive"].extend(_sens_untracked)
            untracked_all = [f for f in untracked_all if f not in _sens_untracked]
        if pathspec:
            untracked = [f for f in untracked_all if _pathspec_matches(f, pathspec)]
            report["excluded"].extend(
                f for f in untracked_all if f not in untracked
            )
        else:
            untracked = untracked_all

        # ── 边界报告：全量改动里哪些被排除了 ─────────────
        if pathspec:
            report["filtered"] = True
            report["scope"] = pathspec
            all_changed = subprocess.run(
                ["git", "-C", root, "diff", "--name-only", base or "HEAD", "--"],
                capture_output=True, text=True, timeout=10,
            ).stdout.splitlines()
            for f in all_changed:
                if f.strip() and not _pathspec_matches(f.strip(), pathspec):
                    if f.strip() not in report["excluded"]:
                        report["excluded"].append(f.strip())

        # 敏感文件（已从 diff 中排除）单独记录，便于 reviewer 知道"这里少看了什么"
        if not report["sensitive"]:
            _all_names = subprocess.run(
                ["git", "-C", root, "diff", "--name-only", base or "HEAD", "--"],
                capture_output=True, text=True, timeout=10,
            ).stdout.splitlines()
            report["sensitive"] = sorted(
                {n.strip() for n in _all_names if n.strip() and _is_sensitive_path(n.strip())}
            )

        parts = []
        if tracked:
            parts.append(tracked)
        if untracked:
            parts.append(
                "未跟踪文件（内容未自动嵌入，请在审查时逐一检查）:\n"
                + "\n".join(f"- {name}" for name in untracked)
            )
        if not parts and report["filtered"]:
            parts.append(
                "(本 spec 边界内没有改动 —— 上一轮之后它没有被再修改；"
                "边界外的改动见上方说明)"
            )
        out = "\n\n".join(parts) or "(无未提交的变更)"
        return _truncate_diff_by_file(out), report
    except Exception as e:
        return f"(git diff 失败: {e})", report


def _git_branch(root: str) -> str:
    try:
        r = subprocess.run(["git", "-C", root, "branch", "--show-current"],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def _read(path: str) -> str | None:
    if os.path.exists(path):
        with open(path) as f:
            return f.read()
    return None


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Generate review context")
    p.add_argument("project_root", help="Project root directory")
    p.add_argument("spec_name", nargs="?", default=None, help="Associated spec name")
    p.add_argument("--reviewer", default="", help="Reviewer identity")
    p.add_argument("--session-file", default="",
                   help="Reviewer session transcript path (B4 provenance; "
                        "fallback env VIBE_REVIEW_SESSION_FILE)")
    p.add_argument("--since-last", action="store_true",
                   help="增量评审：只审自上一轮以来的改动 + 核对上一轮 blocking"
                        "（默认在存在上一轮 decided 材料时自动启用）")
    p.add_argument("--full", action="store_true",
                   help="强制全量评审（改动超出「局部修补」时用）")
    p.add_argument("--token-summary", default="",
                   help="Token usage summary string (B4 provenance; "
                        "fallback env VIBE_REVIEW_TOKEN_SUMMARY)")
    args = p.parse_args()
    generate_review(
        os.path.abspath(args.project_root), args.spec_name, args.reviewer,
        session_file=args.session_file, token_summary=args.token_summary,
        since_last=args.since_last,
        full=getattr(args, "full", False),
    )
