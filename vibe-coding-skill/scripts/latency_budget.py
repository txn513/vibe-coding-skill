#!/usr/bin/env python3
from __future__ import annotations
"""Governance latency budget (audit D2, 2026-11-04).

A2 made `vibe next` fast via caching, but nothing OBSERVES latency —
a regression (bigger .agents tree, slower hook, changed audit) would
silently bring the 60-115s era back. This module records each governance
command's wall time into `.agents/.cache/latency.json` (already excluded
from the scan fingerprint) and renders a one-line summary:

    ⏱ 治理耗时: next=1.2s status=0.8s (预算 5s)

When the last recorded duration of an operation exceeds its budget, the
line becomes an explicit warning. Budgets (per audit D2: next > 5s
prompts; others proportional):

  next 5000ms, status 5000ms, commit 10000ms, evidence 10000ms,
  review 10000ms, default 15000ms.

Recording happens in vibe.main() around the whole dispatch (wall time
the agent actually waits, imports included). Failures are silent —
latency bookkeeping must never break the command it measures.
"""

import json
import os
import time
from datetime import datetime, timezone

CACHE_NAME = "latency.json"
BUDGETS_MS = {
    "next": 5000,
    "status": 5000,
    "commit": 10000,
    "evidence": 10000,
    "review": 10000,
    "review-decision": 10000,
}
DEFAULT_BUDGET_MS = 15000
_MAX_OPS = 20  # keep the file bounded


def _path(project_root: str) -> str:
    return os.path.join(project_root, ".agents", ".cache", CACHE_NAME)


def record(project_root: str, operation: str, elapsed_ms: float) -> None:
    """Record one measurement. Silent on any failure."""
    try:
        path = _path(project_root)
        data = {}
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:  # noqa: BLE001 — missing/corrupt: start fresh
            data = {}
        data[operation] = {
            "last_ms": round(elapsed_ms),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        # Bound the file: drop oldest entries beyond _MAX_OPS.
        if len(data) > _MAX_OPS:
            by_time = sorted(
                data.items(),
                key=lambda kv: kv[1].get("updated_at", ""),
                reverse=True,
            )
            data = dict(by_time[:_MAX_OPS])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
    except Exception:  # noqa: BLE001 — never break the measured command
        pass


def record_from_argv(argv: list[str], elapsed_ms: float) -> None:
    """Record latency for a CLI invocation, parsed from raw argv.

    Only governance ops bound to a project are recorded; anything else
    (cheatsheet, init, malformed argv) is skipped silently. Used by
    vibe.__main__ so the measurement covers imports + dispatch — the
    wall time an agent actually waits.
    """
    try:
        op = argv[0] if argv else ""
        if op not in BUDGETS_MS:
            return
        pr = None
        for a in argv[1:]:
            if not a.startswith("-"):
                pr = a
                break
        if not pr:
            return
        root = os.path.abspath(pr)
        if not os.path.isdir(os.path.join(root, ".agents")):
            return
        record(root, op, elapsed_ms)
    except Exception:  # noqa: BLE001 — bookkeeping must never break the CLI
        pass


def load(project_root: str) -> dict:
    try:
        with open(_path(project_root), encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {}


def summary_line(project_root: str) -> str | None:
    """One-line latency summary; None when no data or all consistent."""
    data = load(project_root)
    if not data:
        return None
    parts = []
    over = []
    for op in sorted(data):
        ms = data[op].get("last_ms", 0)
        budget = BUDGETS_MS.get(op, DEFAULT_BUDGET_MS)
        flag = ""
        if ms > budget:
            flag = " ⚠️"
            over.append(op)
        parts.append(f"{op}={ms / 1000:.1f}s{flag}")
    line = "⏱ 治理耗时: " + " ".join(parts) + f" (预算 {BUDGETS_MS['next'] // 1000}s+)"
    if over:
        line += (
            f"\n⚠️  治理命令超预算: {', '.join(over)} — "
            "检查 .agents 树增长或新门禁开销（vibe gc-archive 可瘦身 archive）"
        )
    return line


class _Timer:
    """Context manager measuring wall time in ms (for vibe.main)."""

    def __enter__(self):
        self.start = time.monotonic()
        return self

    def __exit__(self, *exc):
        self.elapsed_ms = (time.monotonic() - self.start) * 1000
        return False
