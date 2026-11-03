#!/usr/bin/env python3
"""Implementation-trace scan for non-done specs.

S1 of SKILL-PROPOSAL-20261103-DONE-BUT-NOT-CLOSED: an implementation can
land in main while the spec stays spec-ready/in-progress ("done but not
closed") — nothing requires advancing the status and nothing reminds
afterwards. The 2026-11-03 session found 7 such specs (oldest 37 days,
one running in production for 35 days) and nearly re-implemented ~1500
lines because `vibe status` labeled spec-ready as 「待开发」.

Design notes (admin review decisions):
- ONE git pass (`--since` bounded, full message scan) instead of the
  proposal's per-spec `git log --grep` loop: with ~100 non-done specs the
  loop adds 6-12s to `vibe status` (0.12s per full-history walk measured);
  the single pass adds ~0.3s once. Same detection semantics.
- Trailer regex anchors at end-of-line and accepts both `spec: name` and
  `spec:name` — the two forms coexist in real history (192 no-space
  commits measured) and matching only one yields false negatives.
- Only names that exist under .agents/specs/ are kept, so foreign
  history / other projects' trailers cannot create phantom traces.
- A trace means "closing work is owed", NOT "implementation correct" —
  callers must present it as a prioritization signal only.
"""

from __future__ import annotations

import re
import subprocess
from datetime import datetime, timedelta, timezone

# `spec: name` / `spec:name`, anchored to end-of-line (prefix matching
# collides across specs sharing a name prefix — measured false positive).
_IMPL_TRAIL_RE = re.compile(r"^spec:\s*([A-Za-z0-9._-]+)[ \t]*$", re.MULTILINE)

_DEFAULT_SINCE_DAYS = 180


def _specs_dir(project_root: str) -> str:
    import os
    return os.path.join(project_root, ".agents", "specs")


def scan_impl_traces(project_root: str, since_days: int = _DEFAULT_SINCE_DAYS) -> dict[str, dict]:
    """Scan recent git history for `spec:` trailers.

    Returns:
        {spec_name: {"count": int, "last_date": "YYYY-MM-DD",
                     "last_hash": "abcdefgh"}}
        Empty dict when the project is not a git repo or git fails.
    """
    import os

    specs_dir = _specs_dir(project_root)
    if not os.path.isdir(specs_dir):
        return {}
    since = (datetime.now(timezone.utc) - timedelta(days=since_days)).strftime("%Y-%m-%d")
    try:
        proc = subprocess.run(
            ["git", "log", f"--since={since}", "--date=short",
             "--format=%x1e%H%x09%ad%x09%B"],
            cwd=project_root, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired, subprocess.CalledProcessError):
        return {}
    if proc.returncode != 0 or not proc.stdout:
        return {}

    traces: dict[str, dict] = {}
    for record in proc.stdout.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        head, _, body = record.partition("\n")
        parts = head.split("\t", 2)
        if len(parts) < 2:
            continue
        chash, cdate = parts[0][:8], parts[1]
        # %B starts on the same line as the date (separated by \t), so the
        # subject line lands in parts[2] — rejoin it before matching.
        message = (parts[2] + "\n" + body) if len(parts) == 3 else body
        for match in _IMPL_TRAIL_RE.finditer(message):
            name = match.group(1)
            if not os.path.isfile(os.path.join(specs_dir, name + ".md")):
                continue  # foreign/unknown name — not a trace for this project
            info = traces.setdefault(name, {"count": 0, "last_date": "", "last_hash": ""})
            info["count"] += 1
            if cdate > info["last_date"]:
                info["last_date"] = cdate
                info["last_hash"] = chash
    return traces


def non_done_specs_with_traces(project_root: str) -> list[tuple[str, str, dict]]:
    """Convenience: [(name, status, trace)] for "done but not closed" specs.

    Surfaced statuses = {"draft", "spec-ready", "blocked"} — the states
    where implementation traces indicate a real governance problem:
    - draft/spec-ready: implementation landed without the spec ever
      entering in-progress (the 2026-11-03 pathology);
    - blocked: work stalled while implementation already exists.
    in-progress/review/released specs legitimately carry implementation
    commits — flagging them would bury the signal in noise.
    Some spec files carry annotated status tokens (e.g. `done（🔴...`),
    so the closed check strips non-ASCII suffixes before comparing.
    """
    import os

    closed = {"done", "cancelled", "superseded"}
    surfaced = {"draft", "spec-ready", "blocked"}
    specs_dir = _specs_dir(project_root)
    traces = scan_impl_traces(project_root)
    if not traces:
        return []
    status_re = re.compile(r">\s*状态:\s*(\S+)")
    result: list[tuple[str, str, dict]] = []
    for name in sorted(traces):
        path = os.path.join(specs_dir, name + ".md")
        try:
            with open(path, encoding="utf-8") as handle:
                content = handle.read()
        except OSError:
            continue
        match = status_re.search(content)
        status = match.group(1) if match else "unknown"
        base_status = re.sub(r"[^\x00-\x7f].*$", "", status) or status
        if base_status in closed or base_status not in surfaced:
            continue
        result.append((name, status, traces[name]))
    return result
