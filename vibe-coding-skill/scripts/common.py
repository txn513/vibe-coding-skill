#!/usr/bin/env python3
"""Shared filesystem and validation helpers for workflow scripts."""

from __future__ import annotations

import os
import hashlib
import json
import shutil
import subprocess
import tempfile
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

RULE_STATUSES = {"proposed", "adopted", "deprecated"}
CONTEXT_STALE_AFTER = timedelta(days=7)

# Shared terminal-state semantics for skill-upgrade candidates.
# upgrade_signals and doctor_project must agree on which status lines
# mean "already decided" so closed docs stop being re-surfaced.
CANDIDATE_TERMINAL_WORDS = (
    "accepted",
    "rejected",
    "archived",
    "已归档",
    "batch closed",
    "已采纳",
    "已拒绝",
    "已实施",
    "已修复",
    "已闭环",
)
CANDIDATE_TERMINAL_STATUS_RE = re.compile(
    r"^>\s*\*{0,2}\s*状态\s*\*{0,2}\s*[:：][^\n]*?(?:"
    + "|".join(re.escape(word) for word in CANDIDATE_TERMINAL_WORDS)
    + r")",
    re.IGNORECASE | re.MULTILINE,
)


def candidate_terminal_status_search(text: str) -> bool:
    """True when a candidate doc's status line reached a terminal word.

    Fenced code examples are stripped first so quoted terminal words in
    illustrative snippets do not trigger archive/skip logic.
    """
    without_code = re.sub(r"`{3,}[^\n]*\n[\s\S]*?`{3,}", "", text)
    return bool(CANDIDATE_TERMINAL_STATUS_RE.search(without_code))


# Spec lifecycle states that mean the spec is finished. Once a spec
# reaches one of these, its plan is a historical execution snapshot: it
# records what was planned, not what is still live. Trailing
# `released` is intentionally NOT terminal — the chain is
# `released -> done`, so a released spec may still be closed out.
# Shared so commit/doctor/status agree on which plans keep tracking the
# current project-guidance digest (2026-10-17: guidance edit rewrote all
# 273 plans, 261 of them belonging to terminal specs).
SPEC_TERMINAL_STATUSES = frozenset({"done", "cancelled", "superseded"})

# ── spec 头部字段的单一解析入口（2026-11-23）────────────────────────────
# 背景：spec 头部的 `> 类型:` 曾有 6 处各自写正则（workflow_state / commit /
# validate_spec / generate_changelog / doctor_project / advance_checklist），
# 锚点口径不一致（3 处带行首锚点、3 处不带）→ 同一份 spec 在不同判据里
# 被解析成不同类型 → `type=bug` 的双向证据闸门（先复现后修复）从未生效。
# 本段把解析收敛到**一个函数**，调用方一律走它，禁止再各自写正则。

#: 会被当作 bug 的类型词。`fix` / `bugfix` / `defect` / `bug-fix` 是 bug 的
#: 语义别名 —— 项目侧实际在用（实测 20+ 种类型词），不认它们等于让
#: 「bug 必须先复现」纪律在绝大多数真实 spec 上失效。
SPEC_BUG_TYPES = frozenset({"bug", "fix", "bugfix", "bug-fix", "defect"})

#: 类型词表（create_spec.py 的 --type 合法值）。其它词不认 → 落默认。
SPEC_TYPE_WORDS = frozenset({"feature", "bug", "refactor"})

#: 类型未声明 / 声明了不认识的词时的默认值（fail-safe：走宽的那套证据形态）。
DEFAULT_SPEC_TYPE = "feature"


def _strip_field_annotation(value: str) -> str:
    """去掉字段值尾部的括号注释。

    `low（CSS 修复）` → `low`；`bug（门禁自检假绿）` → `bug`。

    ⚠️ 2026-11-23 实测修正：旧的 `field()` 用 `(\\S+)` 捕获，**并没有**剥离
    括号 —— `low（CSS 修复）` 实测得到 `low（CSS`（遇空格就停），而
    `bug（门禁自检假绿）` 得到整串。两处判据都因此失效：
    - `risk not in {low,medium,high}` → 直接放行（风险等级校验被跳过）
    - `risk_profile()` → 查不到 profile → 落默认（low 被当 medium）

    这里改为：先剥掉尾部成对括号注释，再取**首个空白前的 token**。
    ⚠️ 顺序不能反：`low（CSS 修复）` 若先用 `(\S+)` 取 token 会得到 `low（CSS`
    （遇空格就断），后面的括号就再也剥不掉了。
    """
    text = value.strip()
    # 反复剥尾部成对括号注释（可能嵌套）：'bug（a（b））' → 'bug'
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r"[（(][^（()）]*[)）]\s*$", "", text).strip()
    # 再取首个空白前的 token（'low（CSS 修复）' → 'low（CSS 修复）' → 'low'）
    return text.split()[0] if text else ""


def parse_spec_type(content: str) -> str:
    """解析 spec 头部的 `> 类型:` → 规范化类型词（feature / bug / refactor）。

    **唯一入口**（2026-11-23）。所有需要 spec 类型的判据必须调它。

    解析口径（与 `templates/spec.md` 模板一致 —— 独立一行、行首锚点）：
    - `^>\s*(?:类型|Type):\s*(\S+)` + `re.MULTILINE`
    - 值里的括号注释被剥离（`bug（说明）` → `bug`）
    - 读不到 → `""`（未声明，调用方自己兜底）；读到不认识的词 → **原样保留**（如 `feat`）

    ⚠️ 为什么坚持**行首锚点**：模板 `templates/spec.md` 生成的就是独立一行；
    同行写法（`> 风险: medium | 类型: bug`）是人手写时的历史习惯，
    统一按「读不到 → 默认 feature」处理 = fail-safe（不会因为一行写法
    把存量 spec 的证据闸门从「宽」收紧到「严」）。

    ⚠️ 为什么 `fix` 归一成 `bug` 而不是另立一套判据：`fix` 的证据规矩必须
    与 `bug` **完全一致**（双向证据），归一化才能复用同一道闸门。
    """
    text = strip_html_comments(content)
    match = re.search(
        r"^>\s*(?:类型|Type):\s*(.+?)\s*$", text, re.MULTILINE
    )
    if not match:
        # ⚠️ **没有类型行** ≠ **声明为 feature**。
        #   旧判据 `if spec_type_match and spec_type_match.group(1) == "feature"`
        #   在无类型行时**不触发**（`spec_type_match` 为 None → 短路）。
        #   若这里返回 "feature"，validate_spec 的「type=feature 缺知识产物段」
        #   会对**所有没写类型的 spec** 误报 —— skill 自己的测试
        #   test_workflow.py::ValidateSpecAbsoluteSuiteClaimTests 正是这个用例。
        #   ⇒ 无类型行返回空串（=「未声明」），由调用方决定怎么兜底。
        return ""
    token = _strip_field_annotation(match.group(1)).lower()
    if token in SPEC_TYPE_WORDS:
        return token
    if token in SPEC_BUG_TYPES:
        # bug 别名归一（fix/bugfix/defect/bug-fix → bug）：
        # 它们的证据规矩必须与 bug **完全一致**（双向证据），
        # 归一化才能复用同一道闸门，而不是各判据各写一套。
        return "bug"
    # ⚠️ 未知词（feat/ui/chore/...）**原样保留**，不落默认：
    #   - 落默认 feature 会让「`> 类型: feat`」被当成 feature 触发
    #     「知识产物」段建议（skill 自己的测试 test_workflow.py 断言
    #     spec_type == "feat"）；
    #   - 原样保留 = 各判据自己决定要不要认这个词，不越权改写语义。
    return token


def parse_spec_risk(content: str) -> str:
    """解析 spec 头部的 `> 风险:` → `low` / `medium` / `high`。

    **唯一入口**（2026-11-23）。同 `parse_spec_type` 的锚点与括号剥离口径。

    ⚠️ 为什么必须统一：旧代码有三套口径 ——
    - `workflow_state.field()`：带行首锚点 + `(\\S+)`（括号未剥离）
    - `advance_checklist.py`：`>\\s*风险:\\s*(low|medium|high)`（**无锚点** + 枚举）
    - `set_status.py`：`^>\\s*风险:\\s*(\\S+)`（带锚点，非法值直接放行）

    结果：`> 风险: medium（真钱）` 在三处得到三个不同结果
    （`medium（真钱` / `medium` / 放行），`> 风险: low（xxx）` 更糟 ——
    三处全落 **medium**，low spec 被当 medium 走独立评审门禁。
    """
    text = strip_html_comments(content)
    match = re.search(r"^>\s*风险:\s*(.+?)\s*$", text, re.MULTILINE)
    if not match:
        return ""
    token = _strip_field_annotation(match.group(1)).lower()
    if token in {"low", "medium", "high"}:
        return token
    # ⚠️ 不认识的词**原样保留**，不落 medium：
    #   `medium-high` / `low-medium` 是 skill 承认的 **legacy alias**
    #   （doctor_project.RISK_ALIASES）—— doctor 靠「拿到原值」才能报
    #   「legacy alias, 建议归一」这条 advisory。
    #   若这里落 medium，alias 信息就丢了（doctor 会误判成 unknown risk）。
    return token


def normalize_spec_status(raw: str) -> str:
    """Normalize a raw `> 状态:` token to its canonical lifecycle state.

    Real projects carry dirty values the strict writer never emits:
    strikethrough (`~~done~~`), trailing parentheticals (`done（🔴 ...`),
    and stray emphasis. Take the first ASCII status word so those still
    resolve to their real state instead of silently defaulting to draft.
    """
    value = raw.strip().strip("~*_` ")
    match = re.match(r"([A-Za-z][A-Za-z-]*)", value)
    if match:
        return match.group(1).lower()
    return value.lower()


def strip_html_comments(text: str) -> str:
    """Remove HTML comments from spec text (2026-11-15).

    Specs legitimately quote gate lines inside explanatory comments
    (e.g. "删第二行 `> 状态: in-progress`"). Any parser that reads
    status from the raw text must strip comments FIRST, or a quoted
    literal silently becomes a gate input (R-D-119 class: gate exists,
    misfires on quoted text).
    """
    return re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)


def spec_status(content: str) -> str:
    """Return the normalized lifecycle status of a spec body."""
    match = re.search(
        r"^>\s*状态:\s*(\S+)", strip_html_comments(content), re.MULTILINE
    )
    if not match:
        return "draft"
    return normalize_spec_status(match.group(1))


def spec_is_terminal(content: str) -> bool:
    """True when a spec already reached a terminal lifecycle state."""
    return spec_status(content) in SPEC_TERMINAL_STATUSES


# 2026-11-30 — 「spec 正在干活」的状态集合（单一真相源）。
#
# 背景：commit 期的「业务代码须有进行中 spec」门禁原本只认 in-progress，
# 于是 **review 态的 spec 改代码会被误伤** —— 而「评审提 blocking → 改代码 →
# 重审」是合法流程。实测某项目连续 2 个 spec 在 review 态修评审 blocking 时
# 被这条门禁拦了 4 次，每次都得写 --no-spec-reason 绕过（门禁日志被污染，
# 后人分不清「真绕过流程」和「评审返工」）。
#
# 语义分层（两层门禁各管各的，不重叠）：
#   · commit 期（本组）：本次提交属于的 spec 处于 in-progress 或 review → 放行
#   · deploy 期（gate-kit 的 spec-lifecycle 检查器）：review 态的代码上线 → 拦
#     （那是「未审代码上线」的真缺陷，与本组无关）
SPEC_ACTIVE_STATUSES = frozenset({"in-progress", "review"})


def spec_is_active(content: str) -> bool:
    """True when a spec is still being worked on (implementing or in review).

    「review」算 active 的理由：评审阶段的返工（改代码）仍是该 spec 的
    实现过程的一部分，此时它的代码不该被「没有进行中的 spec」门禁拦下。
    终态（done/cancelled/superseded）不算 active —— 那些 spec 的代码
    落到终态后再提交业务代码，仍然应该被拦。
    """
    return spec_status(content) in SPEC_ACTIVE_STATUSES


def validate_artifact_name(name: str, label: str = "名称") -> str:
    """Reject path traversal and names unsafe for generated filenames."""
    value = name.strip()
    if not value:
        raise ValueError(f"{label}不能为空")
    if value in {".", ".."} or Path(value).name != value:
        raise ValueError(f"{label}不能包含路径")
    if any(ord(char) < 32 for char in value):
        raise ValueError(f"{label}不能包含控制字符")
    if len(value) > 100:
        raise ValueError(f"{label}不能超过 100 个字符")
    return value


def read_text(path: str | Path) -> str | None:
    file_path = Path(path)
    if not file_path.exists():
        return None
    return file_path.read_text(encoding="utf-8")


def text_digest(content: str) -> str:
    """Return a short stable digest for artifact freshness checks."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]


# Sections whose content decides whether the work is still the same work.
# Deliberately includes 目标: an AC-only digest would let a silently rewritten
# goal pass with the old evidence intact.
_AC_SECTION_TITLES = ("目标", "验收标准", "涉及范围")


def spec_ac_digest(content: str) -> str:
    """Digest only the judgment-bearing sections (目标 / 验收标准 / 涉及范围).

    2026-12-04: `spec_digest` hashes the whole file, so fixing a typo or adding a
    note invalidated every evidence and review bound to the spec. Measured on 233
    spec-touching commits: 139 (59%) changed nothing but prose. Evidence is not
    granular enough to re-run per AC (median 5 ACs per file, 36% cite none), so
    the cheaper lever is to stop treating prose as a semantic change.

    Falls back to the whole-file digest when no section is recognisable, so a
    spec written in a different shape degrades to today's behaviour.
    """
    body: list[str] = []
    current = ""
    for line in content.splitlines():
        heading = re.match(r"^#{2,3}\s*(.+?)\s*$", line)
        if heading:
            current = heading.group(1)
            continue
        if current and any(current.startswith(t) for t in _AC_SECTION_TITLES):
            body.append(line.rstrip())
    text = "\n".join(body).strip()
    if not text:
        return spec_digest(content)
    return text_digest(re.sub(r"[ \t]+", " ", text))


def artifact_digest_matches(text: str, expected_whole: str, expected_ac: str) -> bool:
    """Does this artifact still apply to the current spec?

    Whole-file digest match = unchanged spec (the normal case).
    Otherwise accept only when the record carries an `AC摘要` that still matches:
    that means the edit was prose/formatting, which cannot change what the work
    had to prove. Records without `AC摘要` (legacy) stay strict.
    """
    if f"规格摘要: {expected_whole}" in text:
        return True
    ac = re.search(r"^>.*AC摘要:\s*([0-9a-f]{16})", text, re.MULTILINE)
    return bool(ac and ac.group(1) == expected_ac)


def spec_digest(content: str) -> str:
    """Digest requirement content while ignoring mutable workflow timestamps/status.

    The status line is matched without a trailing `$` so legacy specs whose
    line carries inline trailing metadata (`| 风险: high | 类型: feat`) are
    still normalized. With `$` anchored, those lines never matched and a
    plain status change mutated the digest, falsely invalidating every
    plan/evidence bound to the spec (same root cause as the duplicate
    status-line bug).
    """
    normalized = re.sub(
        r"^>\s*状态:\s*\S+.*$",
        "> 状态: <workflow-managed>",
        content,
        count=1,
        flags=re.MULTILINE,
    )
    return text_digest(normalized)


# ---------------------------------------------------------------------------
# Review provenance (audit B4 / G1-3, 2026-11-04)
#
# `Reviewer:` is a self-reported string; the advance gate compares it with
# string equality, which catches typos but not forged independence. B4 adds
# machine-verifiable provenance: the recording PID/UTC, the reviewer
# session file path, a digest OF the session file's content at record
# time, and a token-usage summary. The provenance line carries its own
# digest so post-hoc edits of ANY field (including Reviewer above — which
# already broke Decision-Record) are detectable.
#
# Parser lives here (single source) so record_review's writer and
# set_status's gate can never drift — the B2 lesson: two parsers let an
# entry pass one gate and fail the other for purely syntactic reasons.
# ---------------------------------------------------------------------------

_PROVENANCE_LINE_RE = re.compile(
    r"^>\s*Decision-Provenance:\s*"
    r"rec-pid=(\S*)\s+rec-utc=(\S*)\s+session=(\S*)\s+"
    r"session-digest=(\S*)\s+tokens=(.*?)\s*\|\s*"
    r"Provenance-Digest:\s*([0-9a-f]{16})\s*$",
    re.MULTILINE,
)


def build_review_provenance(
    rec_pid: int | str,
    rec_utc: str,
    session: str,
    session_digest: str,
    tokens: str,
) -> str:
    """Render the Decision-Provenance line (with integrity digest)."""
    payload = "|".join([str(rec_pid), rec_utc, session, session_digest, tokens])
    digest = text_digest(payload)
    return (
        f"> Decision-Provenance: rec-pid={rec_pid} rec-utc={rec_utc} "
        f"session={session} session-digest={session_digest} "
        f"tokens={tokens} | Provenance-Digest: {digest}"
    )


_HEADER_CONCLUSION_RE = re.compile(
    r"^\s*>\s[^\n]*?\|\s*结论:\s*([A-Za-z_-]+)", re.MULTILINE
)


def review_conclusion(review: str) -> str:
    """评审的**结构化**结论：approved / changes-requested / pending / superseded。

    2026-12-04：这是「同一份评审被四个解析器读出四个答案」的修法。
    `record_review` 把结论写进文件头那一行的 `| 结论: X |`，并让 Decision-Record
    的摘要覆盖它 —— 只有它是被写入方保证的。但 `plan_eval_approved` 当时是
    **扫正文里最后一个 APPROVED / CHANGES_REQUESTED token**，于是：

      · 头部 `结论: approved`、正文叙述里提「r1/r2/r3/r4 均 CHANGES_REQUESTED」
        → 被判未通过（真实误杀，gate-kit 的 review-20261203-080213-945857.md）
      · 反过来，把否决记录的末尾追加一句 VERDICT APPROVED 就能翻转判定
        （Provenance-Digest 只覆盖 provenance 字段，不覆盖结论）

    返回 "" 表示没有结构化字段（legacy 记录）——调用方必须走旧的正文扫描兜底，
    不能把「读不到」当成「没通过」。
    """
    match = _HEADER_CONCLUSION_RE.search(review)
    return match.group(1).strip().lower() if match else ""


def review_provenance_status(review: str) -> str:
    """Classify a review file's provenance line.

    Returns:
      "absent"  — no provenance line (legacy record; advisory, never
                  blocks — history is read-only per the audit's Out of
                  Scope)
      "valid"   — line present and Provenance-Digest matches its fields
      "invalid" — line present but the digest no longer matches: the
                  record was edited after it was written (tamper signal)
    """
    match = _PROVENANCE_LINE_RE.search(review)
    if not match:
        return "absent"
    rec_pid, rec_utc, session, session_digest, tokens, stamped = match.groups()
    payload = "|".join([rec_pid, rec_utc, session, session_digest, tokens])
    return "valid" if text_digest(payload) == stamped else "invalid"


def collapse_spec_status(content: str, status_line: str) -> str:
    """Replace every `> 状态: ...` frontmatter line with a single `status_line`.

    Prevents the duplicate status-line bug: older spec templates embedded
    风险/类型/风险确认 inline after the 创建 field ("| 风险: high | 类型: feat").
    The strict regex with a trailing `$` anchor failed to match those lines,
    so set_status/spec_amend prepended a NEW status line instead of replacing,
    leaving two (or more) status lines. This collapses every status line into
    one and re-emits any inline 风险/类型/风险确认 as dedicated frontmatter
    lines (when not already declared) so declared metadata is never dropped.
    """
    status_re = re.compile(r"^>\s*状态:\s*\S+")
    lines = content.splitlines(keepends=True)
    indices = [i for i, line in enumerate(lines) if status_re.match(line)]
    if not indices:
        return status_line + "\n\n" + content

    # Frontmatter fields already declared as dedicated lines (new format).
    declared = set()
    for line in lines:
        dm = re.match(r"^>\s*(风险|类型|风险确认):", line)
        if dm:
            declared.add(dm.group(1))

    # Inline metadata carried by the status lines being removed.
    preserved: list[tuple[str, str]] = []
    seen: set[str] = set()
    for i in indices:
        for field_name in ("类型", "风险", "风险确认"):
            fm = re.search(rf"\|\s*{field_name}:\s*(\S+)", lines[i])
            if fm and field_name not in declared and field_name not in seen:
                seen.add(field_name)
                preserved.append((field_name, fm.group(1)))

    for i in reversed(indices):
        del lines[i]

    insert_at = min(indices)
    lines[insert_at:insert_at] = [status_line + "\n"] + [
        f"> {name}: {value}\n" for name, value in preserved
    ]
    return "".join(lines)


def set_spec_status(content: str, new_status: str, now: str) -> str:
    """Rewrite the spec's status line to the canonical format.

    `now` is a formatted UTC timestamp string. The 创建 date is preserved
    from the existing (first) status line, falling back to `now`. Legacy
    inline metadata and duplicate status lines are handled by
    collapse_spec_status.
    """
    # Capture 创建 without crossing the line boundary: [^|\n]+ (not [^|]+,
    # which greedily swallows the newline and the following status line).
    first_match = re.search(
        r"^>\s*状态:\s*[^\s|]+(?:\s*\|\s*创建:\s*([^|\n]+))?",
        content,
        re.MULTILINE,
    )
    created_at = first_match.group(1).strip() if first_match and first_match.group(1) else now
    status_line = f"> 状态: {new_status} | 创建: {created_at} | 更新: {now}"
    return collapse_spec_status(content, status_line)


def command_digest(command: list[str]) -> str:
    """Return a stable digest for an argv-style command."""
    return text_digest(json.dumps(command, ensure_ascii=False, separators=(",", ":")))


def project_rule_status(content: str) -> str:
    """Return a project rule lifecycle state; legacy rules are adopted."""
    match = re.search(r"^>.*\b状态:\s*(\S+)", content, re.MULTILINE)
    if not match:
        return "adopted"
    status = match.group(1).strip()
    # Trim parenthetical annotations: "adopted（2026-06-26 升级）" → "adopted"
    m = re.match(r"^(\S+?)(?:[（(].*)?$", status)
    return m.group(1) if m else status


def adopted_project_rule_paths(project_root: str | Path) -> list[Path]:
    """List project rules that are active for execution and context freshness."""
    directory = Path(project_root) / ".agents" / "rules"
    if not directory.exists():
        return []
    adopted = []
    for path in sorted(directory.glob("*.md")):
        if project_rule_status(path.read_text(encoding="utf-8")) == "adopted":
            adopted.append(path)
    return adopted


# --- context embedding -------------------------------------------------
#
# 2026-12-03 实测（gemkeep）：AGENTS.md 175,558 字符 / 3,105 行，
# `.agents/rules/` 467,747 字符。旧实现把 AGENTS.md **原样**写进 review 材料包
# 和实现提示词，于是每一轮评审、每一个任务都要重新付一次这份成本，
# 而其中 90% 的章节与当前 diff 无关。
#
# 但直接截断是另一类事故：材料包看起来齐全，reviewer 却看不到后半部分
# （`_truncate_diff_by_file` 的 docstring 记着同一个教训）。所以这里不"砍"，
# 而是换成 **带行号的章节索引 + 命中关键词的章节摘录 + 显式列出未内联章节**，
# reviewer 拿索引就能按行号去读原文。

CONTEXT_INLINE_LIMIT = 12000        # 超过此长度才改走索引（小文件行为完全不变）
CONTEXT_SECTION_LIMIT = 2500        # 单个章节摘录上限
CONTEXT_SMALL_SECTION = 500         # 小章节即使不命中关键词也内联（索引里光秃秃更费解）
CONTEXT_MARKER = "<!-- vibe:context-index -->"

_H2_RE = re.compile(r"(?m)^##[ \t]+(.+?)[ \t]*$")
_ANY_HEADING_RE = re.compile(r"(?m)^(#{2,3})[ \t]+(.+?)[ \t]*$")
_CONTEXT_RELEVANT_RE = re.compile(
    "安全|权限|风险|禁止|不允许|不让|约束|架构|编码|约定|规范|测试|验收|标准|"
    "security|permission|risk|forbid|constraint|architecture|convention|test|standard",
    re.IGNORECASE,
)


def _heading_line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def inline_or_index(
    text: str,
    *,
    path: str = "AGENTS.md",
    inline_limit: int = CONTEXT_INLINE_LIMIT,
    section_limit: int = CONTEXT_SECTION_LIMIT,
) -> str:
    """Render a long guidance file as index + relevant excerpts.

    Short files are returned byte-for-byte (no behaviour change for the
    small test fixtures and for projects whose AGENTS.md is still lean).
    Long files are never silently truncated: the caller gets an explicit
    index with line numbers, the review-relevant sections inline, and a
    bullet list of everything that was NOT inlined, so a reviewer can
    still read it instead of assuming it is absent.
    """
    if not text or len(text) <= inline_limit:
        return text

    total_chars = len(text)
    total_lines = text.count("\n") + (0 if text.endswith("\n") else 1)

    # Split at `##` only; `###` children stay inside their parent block so an
    # inlined "## 安全要求" keeps its subsections together.
    h2 = list(_H2_RE.finditer(text))
    blocks: list[tuple[str, int, int, str]] = []      # heading, start, end, body
    if not h2:
        blocks = [("(无章节标题)", 0, len(text), text)]
    else:
        if h2[0].start() > 0:
            blocks.append(("(文件头)", 0, h2[0].start(), text[: h2[0].start()]))
        for i, m in enumerate(h2):
            end = h2[i + 1].start() if i + 1 < len(h2) else len(text)
            blocks.append((m.group(1), m.start(), end, text[m.start():end]))

    inlined: list[str] = []
    inlined_ids: set[int] = set()
    used = 0
    seen: dict[str, int] = {}                       # heading -> first line no.
    repeated: list[tuple[str, int, int]] = []       # (heading, first, again)

    for index, (heading, start, end, body) in enumerate(blocks):
        line_no = _heading_line(text, start)
        is_header = heading == "(文件头)"
        size = len(body.rstrip())

        if is_header and not body.strip():
            continue
        if not is_header:
            # `seen` 记录**所有**标题（不只是被内联的），否则没内联的那一节
            # 重复出现时检测不到 —— 实测漏掉过 `当前状态`。
            if heading in seen:
                repeated.append((heading, seen[heading], line_no))
                continue
            seen[heading] = line_no
        if not is_header and not (
            _CONTEXT_RELEVANT_RE.search(heading) or size <= CONTEXT_SMALL_SECTION
        ):
            continue

        budget = min(section_limit, inline_limit - used)
        if budget <= 200:
            continue
        snippet = body.rstrip()
        if len(snippet) > budget:
            omitted = len(snippet) - budget
            snippet = (
                snippet[:budget]
                + f"\n\n... （本节省略 {omitted:,} 字符，共 {size:,}；"
                  f"看全文: `Read {path}` L{line_no}） ..."
            )
        label = "文件头" if is_header else heading
        inlined.append(
            f"#### {label}（L{line_no}–L{_heading_line(text, max(start, end - 1))}，"
            f"原文 {size:,} 字符）\n\n{snippet}"
        )
        inlined_ids.add(index)
        used += len(snippet)

    index_rows = ["| 行 | 级别 | 章节 | 是否内联 |", "|---:|:---:|---|---|"]
    for m in _ANY_HEADING_RE.finditer(text):
        level = len(m.group(1))
        heading = m.group(2).replace("|", "\\|")
        covered = any(
            i in inlined_ids and blocks[i][1] <= m.start() < blocks[i][2]
            for i in range(len(blocks))
        )
        index_rows.append(
            f"| {_heading_line(text, m.start())} | {'##' if level == 2 else '###'} "
            f"| {heading} | {'✅' if covered else '—'} |"
        )

    not_inlined = [
        (heading, _heading_line(text, start), len(body.rstrip()))
        for index, (heading, start, end, body) in enumerate(blocks)
        if index not in inlined_ids and heading != "(文件头)"
    ]
    skipped_chars = sum(size for _, _, size in not_inlined)

    parts = [
        CONTEXT_MARKER,
        f"> ⚠️ **未全文内联**：`{path}` 原始 {total_chars:,} 字符 / {total_lines:,} 行，"
        f"超过内联上限 {inline_limit:,} 字符。",
        f"> 下面是**带行号的章节索引** + 命中审查关键词的章节摘录（{len(inlined)} 段）。"
        f"**未内联 ≠ 不存在** —— 需要时用 `Read {path}` 按索引行号读取原文。",
        "",
        "### 章节索引",
        "",
        *index_rows,
    ]

    if inlined:
        parts += ["", f"### 已内联摘录（{len(inlined)} 段 / {used:,} 字符）", "", *inlined]

    if not_inlined:
        parts += [
            "",
            f"🔴 **未内联的 {len(not_inlined)} 个章节**（共 {skipped_chars:,} 字符）："
            "规则可能在其中，审查时必须按需读取。",
            "",
            *[f"- L{line} `{heading}`（{size:,} 字符）" for heading, line, size in not_inlined],
        ]

    if repeated:
        parts += [
            "",
            f"⚠️ **{len(repeated)} 个标题在文件中重复出现**（只内联首次出现，"
            "重复的那份请先合并，否则每次评审都要为它付两遍）：",
            "",
            *[f"- `{h}`：首见 L{first}，又见 L{again}" for h, first, again in repeated],
        ]

    return "\n".join(parts)


def project_context_digest(project_root: str | Path) -> str:
    """Digest durable project guidance without importing business knowledge."""
    root = Path(project_root)
    paths = [root / "AGENTS.md", *adopted_project_rule_paths(root)]
    checklist_dir = root / ".agents" / "checklists"
    if checklist_dir.exists():
        paths.extend(sorted(checklist_dir.glob("*.md")))
    chunks = []
    for path in paths:
        if path.exists() and path.is_file():
            chunks.append(f"{path.relative_to(root)}\n{path.read_text(encoding='utf-8')}")
    workflow_path = root / ".agents" / "workflow.json"
    if workflow_path.exists():
        workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
        durable_policy = {
            "schema_version": workflow.get("schema_version"),
            "risk_profiles": workflow.get("risk_profiles", {}),
            "commands": workflow.get("commands", {}),
        }
        chunks.append(
            ".agents/workflow.json#durable-policy\n"
            + json.dumps(durable_policy, ensure_ascii=False, sort_keys=True)
        )
    return text_digest("\n\n".join(chunks))


def assess_context_freshness(
    project_root: str | Path,
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """Inspect AGENTS.md freshness and pending manual confirmation signals."""
    root = Path(project_root)
    agents_path = root / "AGENTS.md"
    context_refresh_path = root / ".agents" / "context-refresh.md"
    result: dict[str, object] = {
        "missing_agents": not agents_path.exists(),
        "missing_timestamp": False,
        "invalid_timestamp": False,
        "stale": False,
        "stale_days": None,
        "pending_manual_review": context_refresh_path.exists(),
        "warnings": [],
    }
    if not agents_path.exists():
        result["warnings"] = ["AGENTS.md 缺失，无法判断项目上下文是否新鲜"]
        return result

    content = agents_path.read_text(encoding="utf-8")
    match = re.search(r"(?m)^-\s*(?:\*\*)?最后更新(?:\*\*)?:\s*(.+)$", content)
    if not match:
        result["missing_timestamp"] = True
        result["warnings"] = ["AGENTS.md 缺少 `最后更新` 字段，建议先刷新项目上下文"]
        return result

    raw_value = match.group(1).strip()
    try:
        updated_at = datetime.strptime(raw_value, "%Y-%m-%d %H:%M UTC").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        result["invalid_timestamp"] = True
        result["warnings"] = [
            f"AGENTS.md 的 `最后更新` 格式无法解析: {raw_value}"
        ]
        return result

    current_time = now or datetime.now(timezone.utc)
    age = current_time - updated_at
    if age > CONTEXT_STALE_AFTER:
        stale_days = max(1, int(age.total_seconds() // 86400))
        result["stale"] = True
        result["stale_days"] = stale_days
        result["warnings"] = [
            f"AGENTS.md 已有 {stale_days} 天未刷新，建议先更新项目上下文"
        ]
    return result


def git_snapshot(project_root: str | Path) -> dict:
    """Return the current Git commit and worktree state."""
    root = str(project_root)
    inside = subprocess.run(
        ["git", "-C", root, "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
    )
    if inside.returncode != 0:
        return {"commit": "not-a-git-repo", "worktree": "unknown"}
    commit = subprocess.run(
        ["git", "-C", root, "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
    )
    status = subprocess.run(
        ["git", "-C", root, "status", "--porcelain", "--", ".", ":(exclude).agents/**"],
        capture_output=True,
        text=True,
    )
    diff = subprocess.run(
        ["git", "-C", root, "diff", "--binary", "HEAD", "--", ".", ":(exclude).agents/**"],
        capture_output=True,
        text=True,
    ) if commit.returncode == 0 else subprocess.run(
        ["git", "-C", root, "diff", "--binary", "--cached", "--", ".", ":(exclude).agents/**"],
        capture_output=True,
        text=True,
    )
    untracked_names = subprocess.run(
        ["git", "-C", root, "ls-files", "--others", "--exclude-standard", "--", ".", ":(exclude).agents/**"],
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    untracked_chunks = []
    for name in sorted(untracked_names):
        path = Path(root) / name
        if path.is_file() and path.stat().st_size <= 1_000_000:
            try:
                untracked_chunks.append(name + "\n" + path.read_text(encoding="utf-8"))
            except UnicodeDecodeError:
                untracked_chunks.append(name + "\n<binary>")
    snapshot_source = "\n".join(
        [commit.stdout.strip(), status.stdout, diff.stdout, *untracked_chunks]
    )
    return {
        "commit": commit.stdout.strip() if commit.returncode == 0 else "unborn",
        "worktree": "dirty" if status.stdout.strip() else "clean",
        "snapshot": text_digest(snapshot_source),
    }


def atomic_write_json(path: str | Path, value: object) -> None:
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def backup_file(path: str | Path, backup_dir: str | Path) -> Path | None:
    """Copy an existing file to a timestamped backup directory."""
    source = Path(path)
    if not source.exists():
        return None
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    destination_dir = Path(backup_dir) / timestamp
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / source.name
    shutil.copy2(source, destination)
    return destination


def atomic_write(path: str | Path, content: str) -> None:
    """Write text atomically so interrupted commands do not truncate files."""
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_path = tempfile.mkstemp(
        dir=file_path.parent,
        prefix=f".{file_path.name}.",
        suffix=".tmp",
        text=True,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, file_path)
    except Exception:
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass
        raise


def _walk_up_to_git_root(start: str) -> str | None:
    """Walk up from `start` until we find a directory containing .git.

    Returns the git root path, or None if no .git was found before
    hitting the filesystem root.

    `start` is normalised with abspath first: a relative path would make
    os.path.dirname() walk "a/b" -> "a" -> "" and then stay "" forever,
    spinning the CPU instead of returning None. Terminating on
    "parent == cur" also handles the filesystem root on any platform.
    """
    cur = os.path.abspath(start)
    while True:
        if os.path.isdir(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def trivial_lane_hook_mismatch(project_root: str) -> bool:
    """True when the project's pre-commit hook enforces a spec requirement but
    does not recognise the `Trivial-Kind:` trailer.

    2026-12-03: `vibe commit --trivial-kind` only bypasses the SKILL's spec gate.
    A project-owned hook keeps blocking it, and the only way anyone learns is by
    hitting it. Shared here so `doctor` can report it and `commit` can warn just
    before it would bite (single implementation — two copies would drift).
    """
    import subprocess as _sp
    from pathlib import Path as _P

    try:
        proc = _sp.run(
            ["git", "rev-parse", "--git-path", "hooks"],
            cwd=project_root, capture_output=True, text=True, timeout=10,
        )
        hooks_dir = _P(proc.stdout.strip()) if proc.returncode == 0 else None
    except (OSError, _sp.SubprocessError):
        hooks_dir = None
    if hooks_dir is None:
        hooks_dir = _P(project_root) / ".git" / "hooks"
    if not hooks_dir.is_absolute():
        hooks_dir = _P(project_root) / hooks_dir

    hook = hooks_dir / "pre-commit"
    if not hook.is_file():
        return False
    try:
        text = hook.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if "Trivial-Kind" in text:
        return False
    return bool(re.search(r"spec", text, re.IGNORECASE))


def check_skill_version_drift(skill_dir: str) -> str | None:
    """Detect if the Skill's VERSION is behind its git HEAD.

    Shared by `vibe doctor` and `vibe upgrade` so both paths report the
    same verdict on the same VERSION file. The check compares the git
    commit that last touched `VERSION` against the current Skill HEAD:

    - If they match, no drift (VERSION was bumped in HEAD itself).
    - If the working-tree VERSION already starts with HEAD's 7- or
      8-char short hash (e.g. the maintainer is mid-bump and hasn't
      committed yet), no drift (hybrid amend-safe shortcut).
    - Otherwise, return a warning string explaining how many commits
      have landed since the last VERSION bump.

    The check is amend-safe: `git log VERSION` always points to the
    most recent commit (including amends) that changed the file. So
    as long as the maintainer amends VERSION together with the rule
    change, no false positive fires.

    Returns None when no drift is detected, or when the input is
    malformed (missing VERSION file, no git history, etc.) — never
    false-positives.
    """
    version_path = os.path.join(skill_dir, "VERSION")
    if not os.path.exists(version_path):
        return None

    git_root = _walk_up_to_git_root(skill_dir)
    if not git_root:
        return None

    version_relpath = os.path.relpath(version_path, git_root)

    try:
        # Last commit that touched VERSION (in git history, not working tree).
        version_commit_result = subprocess.run(
            ["git", "log", "-1", "--format=%H", "--", version_relpath],
            cwd=git_root, capture_output=True, text=True, timeout=5,
        )
        head_result = subprocess.run(
            ["git", "log", "-1", "--format=%H"],
            cwd=git_root, capture_output=True, text=True, timeout=5,
        )
        if (version_commit_result.returncode != 0 or
                head_result.returncode != 0):
            return None
        version_sha = version_commit_result.stdout.strip()
        head_sha = head_result.stdout.strip()
        if not version_sha or not head_sha:
            return None
        if version_sha == head_sha:
            return None  # VERSION was bumped in HEAD itself.
        # Hybrid amend-safe shortcut: working-tree VERSION already
        # begins with HEAD short hash means the maintainer is staging
        # the next bump commit right now.
        try:
            head_short7 = head_sha[:7]
            head_short8 = head_sha[:8]
            with open(version_path, encoding="utf-8") as fp:
                wt_version = fp.read().strip()
            if (wt_version.startswith(head_short7 + "-") or wt_version == head_short7 or
                    wt_version.startswith(head_short8 + "-") or wt_version == head_short8):
                return None
        except OSError:
            pass
        count_result = subprocess.run(
            ["git", "rev-list", "--count", f"{version_sha}..{head_sha}"],
            cwd=git_root, capture_output=True, text=True, timeout=5,
        )
        commit_count = count_result.stdout.strip() or "?"
        return (
            f"Skill VERSION drift: {commit_count} commit(s) have landed "
            f"since the last VERSION bump (last bump in {version_sha[:8]}, "
            f"HEAD is {head_sha[:8]}). The Skill maintainer likely forgot to "
            f"bump VERSION in the last commit — `vibe upgrade` and "
            f"version drift checks will report false 'up to date' "
            f"until VERSION is bumped."
        )
    except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired):
        return None


def stale_evidence_files(project_root: str, spec_name: str, strict: bool = False) -> list[str]:
    """Return evidence file paths whose spec_digest no longer matches the current spec.

    Used by create_spec / spec_amend after spec modification to warn the
    agent that previously-recorded evidence needs re-recording.

    Governance upgrade candidate 2026-07-13: evidence digest auto-detection.

    `strict=True` ignores the AC-digest tolerance. `vibe amend` uses it: amend is
    an explicit "the requirement changed" declaration, so evidence recorded
    before it is stale by definition even when only prose moved (which is what
    amend itself does — it appends a change-log table).
    """
    import os
    import re

    spec_file = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
    if not os.path.exists(spec_file):
        return []
    with open(spec_file, encoding="utf-8") as f:
        spec_content = f.read()
    expected_digest = spec_digest(spec_content)
    expected_ac_digest = spec_ac_digest(spec_content)

    evidence_dir = os.path.join(project_root, ".agents", "evidence", spec_name)
    if not os.path.isdir(evidence_dir):
        return []

    stale: list[str] = []
    for filename in sorted(os.listdir(evidence_dir)):
        if not filename.endswith(".md"):
            continue
        path = os.path.join(evidence_dir, filename)
        with open(path, encoding="utf-8") as f:
            content = f.read()
        match = re.search(r"^>.*规格摘要:\s*([0-9a-f]{16})", content, re.MULTILINE)
        if not match:
            continue
        recorded_digest = match.group(1)
        if recorded_digest != expected_digest:
            # 2026-12-04: prose-only spec edits must not invalidate evidence.
            # Accept when the record carries an AC摘要 that still matches.
            ac_match = re.search(r"^>.*AC摘要:\s*([0-9a-f]{16})", content, re.MULTILINE)
            if strict or not (ac_match and ac_match.group(1) == expected_ac_digest):
                stale.append(filename)

    return stale


def print_evidence_digest_advisory(project_root: str, spec_name: str, strict: bool = False) -> None:
    """Print advisory when evidence digests are stale after spec modification."""
    stale = stale_evidence_files(project_root, spec_name, strict=strict)
    if not stale:
        return
    print()
    print(f"⚠️  spec '{spec_name}' 已修改，以下 evidence 的 spec digest 已过期:")
    for fn in stale:
        print(f"   - .agents/evidence/{spec_name}/{fn}")
    print("   如果 evidence 内容仍然有效，请重新记录以刷新 digest:")
    print(f"      vibe evidence {project_root} {spec_name} verify passed '...'")
    print("   如果 evidence 内容因 spec 修改已失效，请修正后重新记录。")
    print("<!-- vibe:evidence_digest_stale: " + ",".join(stale) + " -->")
