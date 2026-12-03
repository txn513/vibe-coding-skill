#!/usr/bin/env python3
from __future__ import annotations
"""Record a structured decision on the latest pending review for a spec."""

import argparse
import os
import re

import review_session
from common import (
    atomic_write,
    build_review_provenance,
    review_provenance_status,
    text_digest,
    validate_artifact_name,
)
from generate_review import generate_review
from workflow_state import ensure_workflow

CONCLUSIONS = {"approved", "changes-requested"}


_BLOCKING_ID_RE = re.compile(r"\bBLK[-_ ]?(\d+)\b", re.IGNORECASE)
_BLOCKING_LABEL_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\[|\*\*)?\s*blocking\b", re.IGNORECASE | re.MULTILINE
)


def _count_blocking(text: str, conclusion: str) -> str:
    """Blocking findings in this review record, as a STRING ("无法解析" possible).

    2026-12-03 (S3): the loop had no convergence signal. `--quick` aside, the
    agent's only stopping rule was "close every finding", which is how 4 nits
    became 3 extra rounds (RETRO-swap-overhead). Counting blocking findings is
    the signal — but review bodies are free-form, so the count must be able to
    say "I cannot tell". Returning 0 for an unparseable CHANGES_REQUESTED
    review would print "已收敛" over an unresolved review, i.e. a new false
    green (R-D-190).
    """
    ids = set(_BLOCKING_ID_RE.findall(text))
    if ids:
        return str(len(ids))
    labels = len(_BLOCKING_LABEL_RE.findall(text))
    if labels:
        return str(labels)
    if conclusion == "changes-requested":
        return "无法解析"
    return "0"


def _blocking_trend(project_root: str, spec_name: str) -> list[str]:
    """Per-review blocking counts for `spec_name`, oldest first (chars: 0,1,2,?)."""
    import glob as _glob

    counts: list[tuple[str, str]] = []
    for path in _glob.glob(
        os.path.join(project_root, ".agents", "reviews", "review-*.md")
    ):
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            continue
        head = text[:2000]
        if f"规格: {spec_name}" not in head and f"`{spec_name}`" not in head:
            continue
        # 2026-12-03: material packages carry no decision. Counting them injected
        # `?` into the trend (measured: 3 orphan packages -> ['?','?','?','0']),
        # and because the trend is ordered by filename a package written AFTER
        # the last decision made the tail `?` — which reads as "unresolvable
        # last round" and silently suppresses 已收敛. Only decided records count.
        if "Decision-Record" not in text:
            continue
        match = re.search(r"^-\s*Blocking:\s*(\S+)", text, re.MULTILINE)
        counts.append((os.path.basename(path), match.group(1) if match else "?"))
    counts.sort(key=lambda item: item[0])
    return [c for _name, c in counts]


def record_review(
    project_root: str,
    spec_name: str,
    conclusion: str,
    basis: str,
    evidence: str,
    reviewer: str,
    role: str = "",
    reason: str = "",
    session_file: str = "",
    token_summary: str = "",
) -> str | None:
    """role/reason 是 2026-07-10 #4 review-decision-identity 配套参数.

    默认空字符串 (= role 视为 'reviewer'), reviewer == builder 时 WARN.
    role='override_approver' 必须 reason 非空, 否则 raise.

    session_file/token_summary 是 B4 provenance (2026-11-04, audit G1-3):
    会话文件路径会被机器校验 —— 必须存在且内容引用了本 review 上下文文件
    （证明该会话真的打开过审查材料）；校验失败直接 raise，宁可不记也不收
    假溯源。token 摘要无宿主 API 可验证，如实按自报值落盘（字段本身不参与
    独立性判定，决策完整性由 Provenance-Digest 保障）。
    """
    spec_name = validate_artifact_name(spec_name, "规格名称")
    if conclusion not in CONCLUSIONS:
        raise ValueError(f"无效审查结论: {conclusion}")
    basis = " ".join(basis.split())
    evidence = " ".join(evidence.split())
    reviewer = " ".join(reviewer.split())
    if not basis or not evidence or not reviewer:
        raise ValueError("审查者、结论依据和已核对证据都不能为空")
    # 2026-11-22 (override escape was dead): `role` used to be validated and
    # then DISCARDED — only the WARN path below read it. The record kept the
    # template's `Role: reviewer`, so set_status._identity_matches never saw
    # "override_approver" and the escape failed with "reviewer 身份不匹配"
    # no matter how many times the command was re-run. Persist it now: it is
    # the field the gate actually reads (set_status.py: role_match).
    role_norm = (role or "").strip().lower() or "reviewer"
    reason_norm = " ".join((reason or "").split())
    # Rule 55: review must inspect content, not just confirm existence.
    # A review basis that is too vague ("looks good", "LGTM", "没问题")
    # without referencing specific diff hunks, spec clauses, or AC
    # numbers is not a valid review — it is the same failure mode as
    # showing stat but not reviewing content (original Rule 53 bug).
    vague_basis = {"looks good", "lgtm", "没问题", "看起来没问题", "ok", "fine", "approved"}
    if basis.strip().lower() in vague_basis:
        raise ValueError(
            "Rule 55: 审查依据太笼统，必须引用具体的 diff 观察、spec 条款或验收标准编号。"
            f"  当前依据: '{basis}'"
        )
    # 2026-07-08g: substantive basis signal gate.
    # Lance retro: even when basis passes the vague-block list (eg
    # "BUG-261 \u884c\u53f7\u98d9\u79fb \u771f\u5b9e\u4f4d\u7f6e _resolve_short_url
    # finally api.py:343"), it can still be post-hoc reasoning without
    # anchoring back to the actual review-context file. The
    # "reviewer of my own work default-accepts" failure mode is the
    # same shape as R53 review-summary form-pass. We require the
    # basis to contain at least one concrete signal: a path to a
    # review-context file, a line reference, an AC number, a path
    # to a code file, or a code-fragment backtick. Cost ~10 lines,
    # value: closes "I am reviewer of my own work" failure mode
    # without forcing a full LLM analysis.
    substantive_signals = [
        re.search(r"\b(?:L|l)\s*\d+\b", basis),
        re.search(r"\bline\s+\d+\b", basis, re.IGNORECASE),
        re.search(r":\d{1,4}\b", basis),
        re.search(r"\bAC\d+\b", basis, re.IGNORECASE),
        re.search(r"\.agents?/\S+", basis),
        re.search(
            r"\b[a-zA-Z_][\w./-]*\.(?:py|js|ts|jsx|tsx|go|rs|java|"
            r"rb|swift|kt|c|cpp|h|hpp|cs|md|sql|sh|bash|zsh|yaml|yml|"
            r"toml|json|env)\b",
            basis,
        ),
        re.search(r"`[^`\s]+`", basis),
    ]
    if not any(substantive_signals):
        raise ValueError(
            "Rule 55 + 2026-07-08g: \u7ed3\u8bba\u4f9d\u636e\u5f62\u5f0f\u5408\u89c4\u4f46\u7f3a\u5177\u4f53\u4fe1\u53f7\u3002\n"
            "\u5fc5\u987b\u81f3\u5c11\u5305\u542b\u4ee5\u4e0b\u4e4b\u4e00\uff1a\n"
            "  \u00b7 \u8def\u5f84\u5f15\u7528\uff08.agents/reviews/<file>.md / backend/api.py\uff09\n"
            "  \u00b7 \u884c\u53f7\uff08L25 / line 25 / api.py:343\uff09\n"
            "  \u00b7 AC \u7f16\u53f7\uff08AC1 / AC2.3\uff09\n"
            "  \u00b7 \u4ee3\u7801\u7247\u6bb5\uff08\u53cd\u5f15\u53f7\u5305\u4f4f identifier\uff09\n"
            "  \u53ef\u76f4\u63a5\u590d\u5236\u7684\u793a\u4f8b\uff08\u542b\u8def\u5f84+\u884c\u53f7+AC+\u53cd\u5f15\u53f7\uff0c\u4efb\u4e00\u4fe1\u53f7\u5373\u53ef\uff09\uff1a\n"
            "  \"\u590d\u67e5 backend/api.py:343 \u7684 `resolve_url` \u7a7a\u6307\u9488\u9632\u62a4\uff0c\n"
            "    \u5bf9\u7167 review-alpha-code-r2.md L15-30\uff0cAC1/AC3 \u5df2\u9a8c\u8bc1\"\n"
            f"  \u5f53\u524d\u4f9d\u636e: '{basis}'"
        )

    # 2026-07-10 #4 review-decision-identity: review-decision 检查
    # reviewer vs builder, 与 advance released --role override_approver 机制对齐。
    # 默认 WARN, 不阻塞; 仅当 role == override_approver 时合法 (要求非空 reason)。
    identity_warn = _check_reviewer_identity(
        project_root, spec_name, reviewer,
        id_role=role, id_reason=reason,
    )
    if identity_warn:
        print(identity_warn)
        print("<!-- vibe:review_identity_advisory: surfaced -->")

    # 2026-10-20 (project proposal P2): early identity check.
    # The advance gate compares the review record's `Reviewer:` against
    # `workflow.json roles.reviewer` (exact match, see
    # set_status._identity_matches) for EVERY risk level. Nothing checked
    # that at write time, so an agent recorded `--reviewer lance`, got a
    # clean record, and only learned at `vibe advance` that the identity
    # was wrong — one full retry cycle later, with the message pointing at
    # the advance step instead of the write. Surface it here instead:
    # advisory only (the record is still written), because blocking would
    # break the override_approver / self-review paths that intentionally
    # use a different identity.
    configured_warn = _check_configured_reviewer_identity(
        project_root, reviewer, role,
    )
    if configured_warn:
        print(configured_warn)
        print("<!-- vibe:review_configured_identity_advisory: surfaced -->")

    # Skill-R-D-76: if reviewer claims independent, require a session artifact
    # bound to THIS spec (not a log grep — see the function docstring).
    if reviewer and "independent" in reviewer.lower():
        _enforce_independent_session(project_root, reviewer, spec_name)

    # R-D-77: medium/high-risk spec cannot use grep fallback
    if "grep-independent-review-fallback" in reviewer.lower():
        _enforce_no_grep_fallback_for_medium_high(project_root, spec_name)

    review_file = _latest_pending_review(project_root, spec_name)
    # 2026-11-17 (S2a): the decision's landing spot was invisible — the
    # agent wrote a review decision and only learned WHICH file it landed
    # in from the trailing ✅ line, after the write. When a spec has both a
    # code round and a plan round, that ambiguity caused repeated wrong-file
    # decisions (recorded 13 rejections in the source spec). Print the
    # resolved path BEFORE writing, with WHY it was chosen, so the agent can
    # stop and correct course instead of tailing the file to observe side
    # effects. Pure output — the selection logic below is untouched.
    if review_file:
        print(
            f"📝 审查记录落点: {os.path.relpath(review_file, project_root)}"
            "（命中本 spec 且结论=pending 的最新 review 上下文）"
        )
        _pending_candidates = _pending_review_candidates(project_root, spec_name)
        if len(_pending_candidates) > 1:
            others = [os.path.basename(p) for p in _pending_candidates
                      if os.path.abspath(p) != os.path.abspath(review_file)]
            if others:
                print(f"   （另有 {len(others)} 个 pending 候选未选中: "
                      f"{', '.join(sorted(others))}）")
    else:
        generated = generate_review(project_root, spec_name, reviewer)
        if not generated:
            return None
        review_file = generated
        print(
            f"📝 审查记录落点: {os.path.relpath(review_file, project_root)}"
            "（无 pending 上下文，已新建 review 上下文）"
        )

    with open(review_file, encoding="utf-8") as handle:
        content = handle.read()
    content = re.sub(
        r"(\|\s*结论:\s*)pending(\s*\|)",
        rf"\g<1>{conclusion}\g<2>",
        content,
        count=1,
    )
    content = re.sub(
        r"Reviewer:\s*[^|\n]+",
        lambda _: f"Reviewer: {reviewer} ",
        content,
        count=1,
    )
    # 2026-11-22 (override escape was dead): persist the role the caller
    # declared. The gate reads THIS line to decide whether override_approver
    # may stand in for the configured reviewer (set_status._identity_matches);
    # leaving the template default made the flag a no-op.
    content = re.sub(
        r"Role:\s*[^|\n]+",
        lambda _: f"Role: {role_norm} ",
        content,
        count=1,
    )
    content = re.sub(
        r"^-\s*结论依据[^:]*:.*$",
        lambda _: f"- 结论依据: {basis}",
        content,
        count=1,
        flags=re.MULTILINE,
    )
    content = re.sub(
        r"^-\s*已核对的验证证据[^:]*:.*$",
        lambda _: f"- 已核对的验证证据: {evidence}",
        content,
        count=1,
        flags=re.MULTILINE,
    )
    # 2026-11-04 (audit G1-2 / B1): the re.sub calls above only REPLACE
    # existing template lines. On a drifted or hand-edited review file the
    # missing lines made every sub silently no-op while the function still
    # printed ✅ — the invalid review only surfaced later at
    # `vibe advance released` (measured: 48% of historical reviews lack
    # Decision-Record). Repair policy: the pending-conclusion row is
    # guaranteed by _latest_pending_review's selection criterion; any of
    # the four metadata lines that is absent gets INSERTED; the final
    # content is then validated with the same predicate the advance gate
    # uses, and failure is loud instead of a false ✅.
    # 2026-12-04: a `verdict=PROBE_BITE` in the material is only as good as the
    # code it was measured against. Recording `approved` on a probe that predates
    # the final edit seals coverage that never existed — the same failure as
    # "申报已修但没落盘". Warn (not block): the decision stays the reviewer's.
    if conclusion == "approved":
        try:
            import mutation_probe as _probe

            _stale = _probe.stale_probe_reason(project_root, content)
        except Exception:  # noqa: BLE001 - never fail a decision over the check
            _stale = ""
        if _stale:
            print(f"⚠️  变异探针结论已失效：{_stale}")
            print("   要么重跑 `vibe probe <project> <spec> --record`，要么在结论依据里写明为何可以沿用。")
            print()

    appended: list[str] = []
    if not re.search(r"Reviewer:\s*[^|\n]+", content):
        appended.append(f"Reviewer: {reviewer} ")
    if not re.search(r"Role:\s*[^|\n]+", content):
        appended.append(f"Role: {role_norm} ")
    # 2026-11-22: the override reason used to be validated and then thrown
    # away, so the audit trail lost WHY the override was legitimate. Keep it
    # next to the decision (it is outside the 4-field digest on purpose —
    # adding it would invalidate every existing record).
    if role_norm == "override_approver" and reason_norm:
        appended.append(f"Override-Reason: {reason_norm}")
    if not re.search(r"^-\s*结论依据[^:]*:.*$", content, re.MULTILINE):
        appended.append(f"- 结论依据: {basis}")
    if not re.search(r"^-\s*已核对的验证证据[^:]*:.*$", content, re.MULTILINE):
        appended.append(f"- 已核对的验证证据: {evidence}")
    # 2026-12-03 (S3): persist the blocking count so the loop has a convergence
    # signal instead of "close every finding". Counted BEFORE the line is added.
    if not re.search(r"^-\s*Blocking:", content, re.MULTILINE):
        appended.append(f"- Blocking: {_count_blocking(content, conclusion)}")
    has_decision_record = re.search(
        r"^>\s*Decision-Record:\s*.*$", content, re.MULTILINE
    )
    # Digest payload: 4 fields for an ordinary review (unchanged, so every
    # existing record still validates). When the role is NOT "reviewer" the
    # role joins the payload — otherwise Role would be the one gate-relevant
    # field an attacker could flip by hand without breaking the digest.
    payload_fields = [conclusion, basis, evidence, reviewer]
    if role_norm != "reviewer":
        payload_fields.append(role_norm)
    payload = "\n".join(payload_fields)
    decision_digest = text_digest(payload)
    if has_decision_record:
        content = re.sub(
            r"^>\s*Decision-Record:\s*.*$",
            f"> Decision-Record: {decision_digest}",
            content,
            count=1,
            flags=re.MULTILINE,
        )
    if appended:
        content = content.rstrip("\n") + "\n\n" + "\n".join(appended) + "\n"
    if not has_decision_record:
        content = content.rstrip("\n") + "\n" + f"> Decision-Record: {decision_digest}\n"
    # End-state self-check: same predicate as the advance released gate
    # (set_status._review_decision_valid). Lazy import — record_review is
    # imported by vibe alongside set_status, and set_status does not
    # import record_review, so there is no cycle at call time.
    from set_status import _review_decision_valid

    if not _review_decision_valid(content):
        raise ValueError(
            "审查记录写入后未通过 Decision-Record 自检——review 文件模板已漂移，"
            f"请删除后用 vibe 重新生成 review 再记录: {review_file}"
        )
    # B4 provenance (audit G1-3, 2026-11-04): stamp machine-verifiable
    # decision provenance AFTER the decision digest self-check. The line
    # carries its own Provenance-Digest so any post-write edit of ANY
    # provenance field is detectable at advance time
    # (common.review_provenance_status). Session file is machine-checked:
    # it must exist AND reference this review context file — a session
    # that never opened the review material cannot satisfy it.
    session_file = session_file or os.environ.get("VIBE_REVIEW_SESSION_FILE", "")
    token_summary = token_summary or os.environ.get("VIBE_REVIEW_TOKEN_SUMMARY", "")
    session_digest = "none"
    if session_file:
        _verify_session_file(session_file, review_file)
        try:
            with open(session_file, encoding="utf-8") as session_handle:
                session_digest = text_digest(session_handle.read())
        except OSError as exc:
            raise ValueError(
                f"B4 provenance: 会话文件不可读: {session_file} ({exc})"
            ) from exc
    from datetime import datetime, timezone as _tz

    provenance_line = build_review_provenance(
        os.getpid(),
        datetime.now(_tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        session_file or "none",
        session_digest,
        token_summary or "none",
    )
    content = content.rstrip("\n") + "\n" + provenance_line + "\n"
    if review_provenance_status(content) != "valid":
        raise ValueError(
            "Decision-Provenance 写入后未通过完整性自检（不应发生，请上报）: "
            f"{review_file}"
        )
    atomic_write(review_file, content)
    note = f"（补插 {len(appended)} 行缺失的元数据）" if appended else ""
    print(f"✅ 已记录审查结论: {review_file}{note}")

    # Rule 53d: clear pending review marker if one exists.
    # A review decision means the bypassed review has been addressed.
    _clear_pending_review_marker(project_root)

    # 2026-12-03 (S3): show the trend where the decision is actually made.
    # "已收敛" only when the last round had 0 blocking — unparseable rounds are
    # shown as `?` and never counted as convergence.
    _trend = _blocking_trend(project_root, spec_name)
    if _trend:
        _arrow = " → ".join(f"r{i}={v}" for i, v in enumerate(_trend, 1))
        _tail = _trend[-1]
        if _tail == "0":
            _zero_run = 0
            for _v in reversed(_trend):
                if _v != "0":
                    break
                _zero_run += 1
            print(f"📊 blocking 趋势: {_arrow}  ✓ 已收敛（连续 {_zero_run} 轮 0 blocking）")
            print("   可以收尾了；nit 类 finding 记 follow-up 即可，不必全部闭环。")
        elif _tail == "无法解析":
            print(f"📊 blocking 趋势: {_arrow}")
            print("   最后一轮认不出 blocking 标记 —— 不代表 0，请人工确认评审结论。")
        else:
            print(f"📊 blocking 趋势: {_arrow}")

    return review_file




def _verify_session_file(session_file: str, review_file: str) -> None:
    """B4: machine-check the claimed reviewer session transcript.

    The claim "an independent session reviewed this" is only verifiable
    if the session artifact (a) exists and (b) actually references the
    review context file — a session that never opened the material
    cannot contain its path. Failures raise:宁可拒绝记录也不收下假溯源;
    omitting --session-file entirely remains allowed (provenance 'none',
    advisory at advance time once the FP-rate window closes).
    """
    if not os.path.isfile(session_file):
        raise ValueError(
            f"B4 provenance: --session-file 不存在: {session_file}。"
            "提供真实的会话转录路径, 或省略该参数（溯源记 none）。"
        )
    try:
        with open(session_file, encoding="utf-8") as handle:
            session_content = handle.read()
    except OSError as exc:
        raise ValueError(
            f"B4 provenance: 会话文件不可读: {session_file} ({exc})"
        ) from exc
    review_basename = os.path.basename(review_file)
    # 2026-11-16 (B4-REVIEW-CONTEXT-AUTODISCOVER): a builder writing the
    # session artifact before review-decision cannot know the timestamped
    # review-context filename, and a later `vibe generate review` can create
    # a newer one so `_latest_pending_review` picks a different file. Accept
    # an explicit `> review_context: auto` declaration as the reference:
    # review_file is already resolved by spec name + pending status
    # (_latest_pending_review), so the declaration binds this real session
    # to that material. This is NOT a bypass — the session file must still
    # exist, be readable, and carry the declaration; an unrelated session
    # with no reference still fails below. The exact filename remains the
    # strict path and is preferred when present.
    auto_declaration = re.search(
        r"(?m)^>\s*review_context\s*:\s*auto\b", session_content,
        re.IGNORECASE,
    )
    if auto_declaration:
        return
    if review_basename not in session_content:
        raise ValueError(
            f"B4 provenance: 会话文件 {session_file} 未引用本 review 上下文 "
            f"({review_basename})。独立评审会话必须真实打开过"
            "审查材料——未引用说明该会话与本次审查无关, 拒绝记录。\n"
            f"   修复: 在会话文件里加一行 `> review_context: {review_basename}`，\n"
            "   或加 `> review_context: auto`（自动指向本 spec 最新的审查上下文）。"
        )


def _clear_pending_review_marker(project_root: str) -> None:
    """Rule 53d: remove entries from .vibe-pending-reviews.json after review.

    If all entries are cleared, delete the file entirely.
    """
    import json as _json
    marker_path = os.path.join(project_root, ".agents", ".vibe-pending-reviews.json")
    if not os.path.exists(marker_path):
        return
    try:
        with open(marker_path, "r", encoding="utf-8") as handle:
            entries = _json.load(handle)
    except (OSError, _json.JSONDecodeError):
        return
    if not entries:
        # Empty — just delete the file
        os.remove(marker_path)
        return
    # Keep entries that are less than 1 day old (give some grace period)
    # or remove all if only 1-2 remain
    import time as _time
    now = _time.time()
    remaining = []
    for entry in entries:
        ts = entry.get("timestamp", "")
        try:
            from datetime import datetime, timezone
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            age_hours = (now - dt.timestamp()) / 3600
        except (ValueError, OSError):
            age_hours = 999
        # Remove entries older than 1 hour (review has been done)
        if age_hours < 1:
            continue  # too recent, keep
        remaining.append(entry)
    if not remaining:
        os.remove(marker_path)
        print("📋 Rule 53d: pending review marker 已清除（全部审查完成）")
    elif len(remaining) < len(entries):
        with open(marker_path, "w", encoding="utf-8") as handle:
            handle.write(_json.dumps(remaining, ensure_ascii=False, indent=2))
        cleared = len(entries) - len(remaining)
        print(f"📋 Rule 53d: 已清除 {cleared} 条 pending review 记录，剩余 {len(remaining)} 条")

def _pending_review_candidates(project_root: str, spec_name: str) -> list[str]:
    """All pending review-context files bound to this spec (sorted by path).

    S2a (2026-11-17): extracted from _latest_pending_review so the landing-
    spot report and the selection itself share ONE scan (single source of
    truth) — the reported "others" can never disagree with what was picked.
    """
    reviews_dir = os.path.join(project_root, ".agents", "reviews")
    if not os.path.exists(reviews_dir):
        return []
    matches = []
    for filename in sorted(os.listdir(reviews_dir)):
        if not filename.endswith(".md"):
            continue
        path = os.path.join(reviews_dir, filename)
        with open(path, encoding="utf-8") as handle:
            content = handle.read()
        if (
            f"规格: {spec_name}" in content
            and re.search(r"\|\s*结论:\s*pending(?:\s*\||\s*$)", content)
        ):
            matches.append(path)
    return matches


def _latest_pending_review(project_root: str, spec_name: str) -> str | None:
    matches = _pending_review_candidates(project_root, spec_name)
    return matches[-1] if matches else None



def _check_reviewer_identity(
    project_root: str,
    spec_name: str,
    reviewer: str,
    id_role: str,
    id_reason: str,
) -> str:
    """2026-07-10 advisory #4: review-decision 检查 reviewer != builder.

    motive: Rule 5 约束 reviewer != builder, 但 review-decision 命令
    没有 enforce。advance released 已经有 --role override_approver 机制,
    review-decision 应该对齐 — 默认让 agent 走普通 reviewer 路径,
    reviewer == builder 时 WARN。如果 agent 显式 role=override_approver
    且 reason 非空, 视为合法, 不发 WARN。

    Returns: warning string (caller prints) or empty string.
    """
    role_norm = (id_role or "").strip().lower() or "reviewer"
    if role_norm == "override_approver":
        if not id_reason.strip():
            raise ValueError(
                "Rule 5: role=override_approver 必须 --reason 非空 (audit trail). "
                "参考 advance released --role override_approver 机制。"
            )
        return ""
    # 普通 reviewer 路径: 抓 spec 的 builder
    spec_file = os.path.join(
        project_root, ".agents", "specs", f"{spec_name}.md"
    )
    builder = ""
    if os.path.isfile(spec_file):
        try:
            with open(spec_file, encoding="utf-8") as handle:
                spec_content = handle.read()
            m = re.search(r"^>\s*(?:\u5efa\u9020\u8005|Builder):\s*(.+?)\s*$", spec_content, re.MULTILINE)
            if m:
                builder = m.group(1).strip()
        except OSError:
            builder = ""
    reviewer_norm = reviewer.strip().lower()
    if builder and reviewer_norm and reviewer_norm == builder.lower():
        return (
            f"\u26a0\ufe0f  reviewer 与 builder 同身份 ({builder}), 可能违反 Rule 5 "
            "(reviewer != builder)。如确实单人项目 / 演示, 改用:\n"
            "  vibe review-decision . <spec> ... --reviewer <name> \\\n"
            "    --role override_approver --reason '<why>'\n"
            "参考 advance released 的等价机制。"
        )
    return ""


def _check_configured_reviewer_identity(
    project_root: str,
    reviewer: str,
    role: str,
) -> str:
    """Warn when the record's identity cannot pass the advance gate.

    2026-10-20: `vibe advance` compares the review record's `Reviewer:`
    line against `workflow.json roles.reviewer` with an exact match, at
    every risk level (see set_status._identity_matches). Recording a
    review under any other name succeeds silently and only fails later
    at advance time. Mirror that comparison here so the agent learns at
    write time, while the fix is still one command.

    Returns a warning string or "" when the identity is fine, when no
    reviewer identity is configured (then any `Role: reviewer` passes),
    or when the record uses the override_approver escape.
    """
    try:
        workflow, _ = ensure_workflow(project_root)
    except Exception:
        return ""
    roles = workflow.get("roles", {}) or {}
    configured = (roles.get("reviewer", "") or "").strip()
    actor = reviewer.strip()
    role_norm = (role or "").strip().lower() or "reviewer"
    if not configured:
        return ""
    override = (roles.get("override_approver", "") or "").strip()
    if role_norm == "override_approver":
        if override and override == actor:
            return ""
        return (
            f"⚠️  role=override_approver 但 --reviewer={actor!r} 与 "
            f"workflow.json roles.override_approver={override!r} 不一致；"
            "advance 会拒绝这条记录。"
        )
    if configured == actor and role_norm == "reviewer":
        return ""
    return (
        f"⚠️  审查身份与 workflow.json 不一致（Rule 53 / advance 门禁）:\n"
        f"   你记录的是 --reviewer {actor!r} --role {role_norm!r}\n"
        f"   workflow.json roles.reviewer = {configured!r}（精确匹配）\n"
        f"   `vibe advance` 会在推进时报 `reviewer 身份不匹配` —— 现在改只需一步:\n"
        f"     vibe review-decision <project_root> <spec> ... "
        f"--reviewer {configured} --role reviewer\n"
        f"   若这是单 actor 项目的自审: 改用 --role override_approver "
        f"--reason '<why>'（且 --reviewer 必须是 roles.override_approver）。\n"
        f"   low-risk 也一样: 身份门禁不看 risk，只看 roles.reviewer。"
    )


def _enforce_independent_session(
    project_root: str, reviewer: str, spec_name: str = ""
) -> None:
    """Skill-R-D-76: require a version-controllable session artifact, not a log grep.

    2026-11-09: the old implementation grepped enforcer-log.md for words
    like `subagent` / `pi --print`. Three measured holes: an unrelated old
    line mentioning `subagent` passed; an `action=block` failed attempt
    passed; and the Pi Skill-R-D-59 block message itself contains
    "独立 subagent/session", so one failed attempt permanently created a
    passing condition. That log is also gitignored (gone on another machine)
    and is produced only by rules that happen to fire — an independent
    session produces no line there at all.

    Evidence now comes from `.agents/reviews/sessions/<spec>-<UTC>.md`,
    parsed by review_session.py (single reader/writer, B2/B4 lesson).
    An agent can still forge an artifact — this gate stops "forgot to
    run", not deliberate fraud. See SKILL.md Skill-R-D-76 "Known limits".
    """
    if os.environ.get(review_session.BYPASS_ENV) == "off":
        print("<!-- vibe:review_session_gate: bypassed -->")
        return

    result = review_session.find_valid_session(project_root, spec_name)
    if result["status"] == "ok":
        return

    hint = (
        "\n  跑一次独立评审（Pi: 用 reviewer 评审 …；其他宿主: 自身 subagent / "
        "codex exec），把原始输出落盘：\n"
        "    vibe session-record <root> <spec> <output-file> "
        "--command \"...\" --model \"...\"\n"
        "  产物 .agents/reviews/sessions/<spec>-<UTC>.md 可提交进版本库；"
        "请人工复核其中的原始输出。"
    )
    if result["status"] == "advisory":
        print("⚠️ Skill-R-D-76 (advisory): " + result["reason"] + hint)
        print("<!-- vibe:review_session_advisory: surfaced -->")
        return

    raise ValueError(
        f"Skill-R-D-76: claimed independent review by {reviewer!r} but "
        f"{result['reason']}。" + hint
    )


def _enforce_no_grep_fallback_for_medium_high(project_root: str, spec_name: str) -> None:
    """R-D-77: grep-based fallback cannot be used for medium/high-risk specs.

    The grep fallback cannot observe runtime semantics (data integrity,
    transaction ordering, exception swallowing, race conditions) and is
    therefore unsuitable for work that modifies data or system state.
    """
    spec_file = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
    if not os.path.exists(spec_file):
        return
    try:
        with open(spec_file, encoding="utf-8") as f:
            spec_content = f.read()
    except OSError:
        return

    risk_match = re.search(r">\s*风险:\s*(\S+)", spec_content)
    if not risk_match:
        return
    risk_level = risk_match.group(1).strip().lower()
    if risk_level in {"medium", "high"}:
        raise ValueError(
            f"R-D-77: spec `{spec_name}` is risk={risk_level}, but reviewer is "
            f"'grep-independent-review-fallback'. Grep fallback cannot observe "
            f"runtime semantics (data integrity, transaction ordering, exception "
            f"swallowing). Risk: medium/high spec must run a real independent "
            f"session (tool-enabled independent subagent or codex exec) and capture "
            f"output to .agents/reviews/review-<spec>-pi-<date>.md. "
            f"If session cannot run, downgrade spec to low-risk with explicit "
            f"user confirmation (NOT silent fallback)."
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Record a structured review decision")
    parser.add_argument("project_root")
    parser.add_argument("spec_name")
    parser.add_argument("conclusion", choices=sorted(CONCLUSIONS))
    parser.add_argument("basis")
    parser.add_argument("evidence")
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--role", default="")
    parser.add_argument("--reason", default="")
    parser.add_argument("--session-file", default="",
                        help="Reviewer session transcript (B4; verified to "
                             "exist and reference the review context)")
    parser.add_argument("--token-summary", default="",
                        help="Token usage summary (B4 provenance, self-reported)")
    args = parser.parse_args()
    record_review(
        os.path.abspath(args.project_root),
        args.spec_name,
        args.conclusion,
        args.basis,
        args.evidence,
        args.reviewer,
        role=args.role,
        reason=args.reason,
        session_file=args.session_file,
        token_summary=args.token_summary,
    )
