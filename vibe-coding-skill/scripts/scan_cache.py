#!/usr/bin/env python3
from __future__ import annotations
"""Persistent scan cache for expensive per-call audits (audit A2, 2026-11-04).

`vibe next` / `vibe status` re-run the full doctor audit, self_analyze and
upgrade_signals on EVERY invocation — but each runs in a fresh process, so
the in-process 60s caches never help. Measured on the reference project
(1023 specs): a single `vibe next` costs 50-83s, and 96% of calls are
"just ran again right after" with nothing changed.

This module caches computed payloads under `<project>/.agents/.cache/`,
keyed by a fingerprint of the inputs that can change the result:

  - the `.agents/` tree (relpath, mtime_ns, size) — excludes .cache itself
  - git HEAD + dirty-state summary (`--untracked-files=no`, so writing
    cache files can never invalidate the fingerprint — untracked .cache
    entries would otherwise make every cache write poison the next read)
  - the Skill VERSION (a skill upgrade may change audit logic)
  - the cache schema version (invalidate old layouts on upgrade)

Safety valves:
  - hard TTL ceiling (default 10 min): even a stable fingerprint is only
    trusted for so long — a same-tree + same-HEAD + same-VERSION cache
    older than the ceiling is recomputed
  - `--no-cache` style escape via env VIBE_NO_CACHE=1
  - any failure in fingerprinting / reading / writing falls back to
    computing without cache (never breaks the caller)
"""

import hashlib
import json
import os
import time

from common import atomic_write

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)

CACHE_DIR_NAME = ".cache"
SCHEMA_VERSION = 1
DEFAULT_TTL_SECONDS = 600  # hard ceiling even on stable fingerprints


def _agents_tree_hash(project_root: str) -> str:
    """Hash (relpath, mtime_ns, size) for every file under .agents/.

    Two carve-outs, both fixing would-be cache poisoning loops:

    - `.cache/` is skipped entirely — cache writes must not invalidate
      the fingerprint they are stored under.
    - `.agents/reports/` contributes ONLY the filename set, not
      mtime/size: the aggregator rewrites self-analyze.md /
      upgrade-signals.md (timestamped content) on every fresh compute,
      which would otherwise invalidate the very cache entry it just
      wrote. Report file ADDITION/REMOVAL still changes the hash —
      doctor's reports/∩retros/ overlap check stays correct — while
      same-name rewrites don't (the aggregator inputs, retros/ and
      candidate files, live elsewhere in the tree).
    """
    agents_dir = os.path.join(project_root, ".agents")
    entries: list[str] = []
    report_names: list[str] = []
    reports_prefix = os.path.join("reports", "")
    for dirpath, dirnames, filenames in os.walk(agents_dir):
        dirnames[:] = [d for d in dirnames if d != CACHE_DIR_NAME]
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            rel = os.path.relpath(p, agents_dir)
            if rel.startswith(reports_prefix):
                report_names.append(rel)
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            entries.append(f"{rel}|{st.st_mtime_ns}|{st.st_size}")
    entries.sort()
    report_names.sort()
    h = hashlib.sha256()
    h.update("\n".join(entries).encode("utf-8", "surrogatepass"))
    h.update(b"#reports:")
    h.update(",".join(report_names).encode("utf-8", "surrogatepass"))
    return h.hexdigest()


def _git_state_hash(project_root: str) -> str:
    """Hash of HEAD + tracked-dirty summary; empty string when not a repo.

    Uses --untracked-files=no: untracked files include the cache we
    write, which would make the fingerprint self-invalidating.
    """
    import subprocess

    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=project_root,
            capture_output=True, text=True, timeout=10,
        )
        if head.returncode != 0:
            return ""
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=project_root, capture_output=True, text=True, timeout=10,
        )
        dirty_summary = (
            "".join(sorted(dirty.stdout.splitlines())) if dirty.returncode == 0 else ""
        )
        h = hashlib.sha256()
        h.update(head.stdout.strip().encode())
        h.update(b"|")
        h.update(dirty_summary.encode("utf-8", "surrogatepass"))
        return h.hexdigest()
    except Exception:  # noqa: BLE001 — git unavailable / timeout: degrade
        return ""


def _skill_version_token() -> str:
    try:
        with open(os.path.join(SKILL_DIR, "VERSION")) as fp:
            return fp.read().strip()
    except Exception:  # noqa: BLE001
        return ""


def fingerprint(project_root: str) -> str:
    """Stable fingerprint of everything the cached audits depend on."""
    parts = [
        f"schema={SCHEMA_VERSION}",
        f"tree={_agents_tree_hash(project_root)}",
        f"git={_git_state_hash(project_root)}",
        f"skill={_skill_version_token()}",
    ]
    h = hashlib.sha256()
    h.update("\n".join(parts).encode("utf-8", "surrogatepass"))
    return h.hexdigest()


def _cache_path(project_root: str, cache_name: str) -> str:
    return os.path.join(
        project_root, ".agents", CACHE_DIR_NAME, f"{cache_name}.json")


def load_or_compute(
    cache_name: str,
    project_root: str,
    compute_fn,
    *,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
):
    """Return (payload, from_cache: bool).

    Payload must be JSON-serializable. On any fingerprint/cache error the
    payload is recomputed (cache is an accelerator, never a dependency).
    """
    project_root = os.path.abspath(project_root)
    if os.environ.get("VIBE_NO_CACHE"):
        return compute_fn(), False

    fp = ""
    try:
        fp = fingerprint(project_root)
    except Exception:  # noqa: BLE001
        return compute_fn(), False

    path = _cache_path(project_root, cache_name)
    now = time.time()
    try:
        with open(path, encoding="utf-8") as fh:
            envelope = json.load(fh)
        if (
            envelope.get("fingerprint") == fp
            and now - float(envelope.get("created", 0)) < ttl_seconds
        ):
            return envelope["payload"], True
    except Exception:  # noqa: BLE001 — missing/corrupt: recompute
        pass

    payload = compute_fn()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write(path, json.dumps(
            {"fingerprint": fp, "created": now, "payload": payload},
            ensure_ascii=False,
        ))
    except Exception:  # noqa: BLE001 — write failure is not fatal
        pass
    return payload, False


def invalidate(project_root: str, cache_name: str) -> None:
    """Drop one cache entry (used by tests and explicit refresh paths)."""
    try:
        os.unlink(_cache_path(os.path.abspath(project_root), cache_name))
    except OSError:
        pass
