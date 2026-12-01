#!/usr/bin/env python3
from __future__ import annotations

"""Skill-R-D-76 review session artifacts: ONE writer, ONE reader, one format.

Why this module exists (2026-11-09 audit of rd76-session-recording.md):

The old gate grepped `.agents/enforcer-log.md` for words like `subagent` or
`pi --print`. That log is (a) produced only by rules that happen to fire,
(b) ignored by git, and (c) self-polluting — the Pi Skill-R-D-59 block message
itself contains "独立 subagent/session", so a single *failed* attempt
permanently manufactured a passing condition. Probes confirmed: an
unrelated 2026-07 line, an `action=block` failure, and the gate's own
block message all passed the check.

Evidence now lives in a version-controllable artifact instead:
`.agents/reviews/sessions/<spec>-<UTC>.md`. This module is the single
parser for both writing and validating them (B2/B4 lesson: never let a
second parser drift). It deliberately does NOT touch enforcer-log.

Format is compatible with the project-side `record_review_session.sh`
(spec: chore-review-session-artifact-gate), so existing artifacts are
recognised immediately after a skill upgrade.

Known limits (must be stated, never presented as strong proof):
  - an agent can hand-write an artifact; this gate stops "forgot to run",
    NOT deliberate forgery. Strong evidence = a human reading the raw
    output, or a different model/account running the review.
  - when the sessions dir does not exist at all, the gate is ADVISORY
    (ratchet: an old project with no artifacts must not turn RED on the
    day it upgrades). Once the dir exists, missing artifacts are a hard
    failure. `VIBE_REVIEW_SESSION=off` is the explicit escape hatch.
  - relative mtime vs the review file is only checked when the caller
    passes `review_file` (project-side pre-commit owns that judgement;
    record_review runs while the review is still pending).
"""

import argparse
import hashlib
import os
import re
import sys
from datetime import datetime, timezone

SESSIONS_REL = os.path.join(".agents", "reviews", "sessions")
BYPASS_ENV = "VIBE_REVIEW_SESSION"
VALID_VERDICTS = {"APPROVED", "CHANGES_REQUESTED"}

# Header lines look like: `> spec: demo-spec` (extra fields are tolerated).
_HEADER_RE = re.compile(r"^>\s*([a-z_]+):\s*(.*?)\s*$", re.MULTILINE)
# Raw output lives in a fenced block; tolerate ```text and bare ```.
_FENCE_RE = re.compile(r"```[a-zA-Z]*\s*\r?\n(.*?)\r?\n?```", re.DOTALL)
# Keep the key, drop the value — same rule as the project-side shell script.
_SECRET_RE = re.compile(
    r"((?:TOKEN|SECRET|PASSWORD|PASSWD|APIKEY|API_KEY|ACCESS_KEY)"
    r"[A-Z_]*\s*[:=]\s*)\S+",
    re.IGNORECASE,
)
_SPEC_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def sessions_dir(project_root: str) -> str:
    return os.path.join(project_root, SESSIONS_REL)


def _sanitize(text: str) -> str:
    return _SECRET_RE.sub(r"\1[REDACTED]", text)


def _parse_recorded_at(value: str) -> datetime | None:
    value = (value or "").strip()
    for fmt in ("%Y%m%dT%H%M%SZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _parse_artifact(path: str, spec: str) -> dict:
    """Validate one artifact. Returns {"valid", "reason", "path"}."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            content = handle.read()
    except OSError as exc:
        return {"valid": False, "reason": f"不可读 ({exc})", "path": path}

    basename = os.path.basename(path)
    if not basename.startswith(f"{spec}-"):
        return {"valid": False, "reason": "文件名未绑定当前 spec", "path": path}

    headers = {
        key: value for key, value in _HEADER_RE.findall(content)
    }
    if headers.get("spec", "") != spec:
        return {"valid": False, "reason": "spec 字段与当前规格不符", "path": path}

    verdict = headers.get("verdict", "").strip().upper()
    if verdict not in VALID_VERDICTS:
        return {"valid": False, "reason": "verdict 缺失或非有效结论", "path": path}

    recorded = _parse_recorded_at(headers.get("recorded_at", ""))
    if recorded is None:
        return {"valid": False, "reason": "recorded_at 缺失或格式非法", "path": path}
    now = datetime.now(timezone.utc)
    if recorded > now.replace(microsecond=0) and (
        recorded - now
    ).total_seconds() > 60:
        return {"valid": False, "reason": "recorded_at 是未来时间", "path": path}

    fence = _FENCE_RE.search(content)
    if not fence or not fence.group(1).strip():
        return {"valid": False, "reason": "原始输出块缺失或为空", "path": path}

    return {"valid": True, "reason": f"verdict={verdict}", "path": path}


def find_valid_session(
    project_root: str,
    spec: str,
    review_file: str = "",
) -> dict:
    """Locate a session artifact that proves this spec was reviewed.

    Returns {"status": "ok"|"advisory"|"invalid", "reason": str,
             "path": str|None, "checked": [per-artifact verdicts]}.
    """
    if not _SPEC_NAME_RE.match(spec or ""):
        return {"status": "invalid", "reason": "非法 spec 名称",
                "path": None, "checked": []}
    directory = sessions_dir(project_root)
    if not os.path.isdir(directory):
        return {
            "status": "advisory",
            "reason": "尚无 sessions 目录（棘轮：升级不即变红）",
            "path": None, "checked": [],
        }
    try:
        candidates = sorted(
            os.path.join(directory, name)
            for name in os.listdir(directory)
            if name.endswith(".md")
        )
    except OSError as exc:
        return {"status": "invalid", "reason": f"sessions 目录不可读 ({exc})",
                "path": None, "checked": []}

    checked = []
    review_mtime = None
    if review_file and os.path.isfile(review_file):
        try:
            review_mtime = os.path.getmtime(review_file)
        except OSError:
            review_mtime = None

    for path in candidates:
        result = _parse_artifact(path, spec)
        # Optional relative-time check, owned by whoever passes review_file.
        # Kept here (not in a second script) so the judgement never drifts.
        if result["valid"] and review_mtime is not None:
            try:
                if os.path.getmtime(path) > review_mtime + 1:
                    result = {"valid": False,
                              "reason": "产物晚于 review 决策，疑似事后补写",
                              "path": path}
            except OSError:
                pass
        checked.append(result)
        if result["valid"]:
            return {"status": "ok", "reason": result["reason"],
                    "path": path, "checked": checked}
    if not candidates:
        return {"status": "invalid",
                "reason": "sessions 目录已建立但无产物：独立评审没跑或没记录",
                "path": None, "checked": checked}
    return {"status": "invalid",
            "reason": "产物存在但无一有效：" + "; ".join(
                f"{os.path.basename(r['path'])}: {r['reason']}"
                for r in checked),
            "path": None, "checked": checked}


def write_artifact(
    project_root: str,
    spec: str,
    output_text: str,
    command: str = "",
    model: str = "",
    source_name: str = "",
) -> str:
    """Write one session artifact. Returns its path."""
    if not _SPEC_NAME_RE.match(spec or ""):
        raise ValueError(f"非法 spec 名称: {spec!r}")
    directory = sessions_dir(project_root)
    os.makedirs(directory, exist_ok=True)

    clean = _sanitize(output_text)
    verdict = "UNKNOWN"
    match = re.search(r"VERDICT:\s*(APPROVED|CHANGES_REQUESTED)",
                      clean, re.IGNORECASE)
    if match:
        verdict = match.group(1).upper()
    elif re.search(r"CHANGES_REQUESTED", clean, re.IGNORECASE):
        verdict = "CHANGES_REQUESTED"
    elif re.search(r"\bAPPROVED\b", clean, re.IGNORECASE):
        verdict = "APPROVED"

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    digest = hashlib.sha256(output_text.encode("utf-8")).hexdigest()[:12]
    body = (
        f"# Review Session Artifact — {spec}\n"
        f"> spec: {spec}\n"
        # 写方/校验方字段口径对齐（2026-12-01）：record_review.py 的 B4 provenance
        # 校验器只认 `^>\s*review_context\s*:\s*auto\b` 或 review 文件名，
        # 而本模板原先两者都不产出 → `vibe session-record` 的产物**必然**被
        # `vibe record-review` 拒绝（builder 必须手工补一行才能过）。
        # `auto` 分支是 record_review.py 2026-11-16 已实现的合法声明
        # （见该文件 :350-360 注释），此处只是让写方默认产出它。
        f"> review_context: auto\n"
        f"> recorded_at: {stamp}\n"
        f"> verdict: {verdict}\n"
        f"> command: {command or '未记录'}\n"
        f"> model: {model or '未记录'}\n"
        f"> output_sha256_12: {digest}\n"
        f"> source_file: {source_name or '未记录'}\n"
        "\n## 原始输出（已脱敏）\n\n"
        "```text\n"
        f"{clean.rstrip()}\n"
        "```\n"
    )
    path = os.path.join(directory, f"{spec}-{stamp}.md")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(body)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vibe session-record",
        description="落盘一次独立评审的原始输出（只记录，不发起会话）")
    parser.add_argument("project_root")
    parser.add_argument("spec")
    parser.add_argument("output_file", help="独立评审命令的原始输出文件")
    parser.add_argument("--command", default="", help="发起会话的命令（自报）")
    parser.add_argument("--model", default="", help="模型标识（自报）")
    args = parser.parse_args(argv)

    try:
        with open(args.output_file, encoding="utf-8", errors="replace") as fh:
            output_text = fh.read()
    except OSError as exc:
        print(f"输出文件不可读: {args.output_file} ({exc})", file=sys.stderr)
        return 2
    if not output_text.strip():
        print("原始输出为空，拒绝落盘空证据", file=sys.stderr)
        return 2
    try:
        path = write_artifact(
            os.path.abspath(args.project_root), args.spec, output_text,
            command=args.command, model=args.model,
            source_name=os.path.basename(args.output_file),
        )
    except (OSError, ValueError) as exc:
        print(f"落盘失败: {exc}", file=sys.stderr)
        return 2
    rel = os.path.relpath(path, os.path.abspath(args.project_root))
    print(f"已记录: {rel}")
    print(f"   spec={args.spec} 请人工复核原始输出；产物可提交进版本库")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
