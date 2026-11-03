#!/usr/bin/env python3
"""Sync the Skill source repo to the deployed copies — and PROVE it.

Closes audit gap 2026-11-03 (P1): deployment to the three harness copies
(~/.pi, ~/.trae-cn, ~/.codex) was pure manual discipline. Nothing detected
drift, which is how the 2026-09-26 enforcer fix could survive 5 weeks
"deployed but not committed", and how a missed copy would silently fork
harness behavior while VERSION strings still match.

Modes:
    python3 sync_copies.py              # mirror source → all copies, then
                                        # re-verify drift == 0 (assert)
    python3 sync_copies.py --check      # verify only; exit 1 on drift
    python3 sync_copies.py --check --quiet  # for gates: no output unless drift

Mirror semantics: files equal → untouched; missing/differing → copied;
extra files inside a copy (not in source) → REMOVED, except excludes.
Excludes are source-only artifacts (feedback docs are intentionally not
deployed) and local noise (caches, .git, .DS_Store).
"""
from __future__ import annotations

import argparse
import filecmp
import os
import shutil
import subprocess
import sys

SOURCE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

COPIES = [
    os.path.expanduser("~/.pi/agent/skills/vibe-coding"),
    os.path.expanduser("~/.trae-cn/skills/vibe-coding"),
    os.path.expanduser("~/.codex/skills/vibe-coding"),
]

# Relative-path excludes (fnmatch against the relpath, and each path part).
# NOTE: .agents is NOT excluded — .agents/workflow.json is git-tracked and
# must reach the copies (Rule 53 verify gate reads it there).
EXCLUDE_PARTS = {".git", "__pycache__", ".pytest_cache"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".DS_Store")
EXCLUDE_PREFIXES = ("FEEDBACK-",)


def _excluded(relpath: str) -> bool:
    parts = relpath.split(os.sep)
    if any(p in EXCLUDE_PARTS for p in parts):
        return True
    if relpath.endswith(EXCLUDE_SUFFIXES):
        return True
    return any(os.path.basename(relpath).startswith(p) for p in EXCLUDE_PREFIXES)


def _walk(root: str) -> dict[str, str]:
    """relpath → absolute path for every non-excluded file under root."""
    out: dict[str, str] = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            abs_path = os.path.join(dirpath, fn)
            rel = os.path.relpath(abs_path, root)
            if not _excluded(rel):
                out[rel] = abs_path
    return out


def compute_drift(source: str = SOURCE_DIR, copies: list[str] | None = None) -> dict[str, dict]:
    """Per-copy drift report: {"missing": [...], "differing": [...], "extra": [...]}.

    missing/differing = in source but not in the copy / content mismatch;
    extra = in the copy but not in the source (would be deleted by sync).
    """
    src_files = _walk(source)
    report: dict[str, dict] = {}
    for copy_root in (copies or COPIES):
        if not os.path.isdir(copy_root):
            report[copy_root] = {
                "missing": sorted(src_files),
                "differing": [],
                "extra": [],
                "absent": True,
            }
            continue
        copy_files = _walk(copy_root)
        missing = sorted(set(src_files) - set(copy_files))
        differing = sorted(
            rel for rel in set(src_files) & set(copy_files)
            if not filecmp.cmp(src_files[rel], copy_files[rel], shallow=False)
        )
        extra = sorted(set(copy_files) - set(src_files))
        report[copy_root] = {"missing": missing, "differing": differing,
                             "extra": extra, "absent": False}
    return report


def _print_report(report: dict[str, dict]) -> bool:
    clean = True
    for copy_root, d in report.items():
        if d.get("absent"):
            print(f"❌ 副本不存在: {copy_root}", file=sys.stderr)
            clean = False
            continue
        n = len(d["missing"]) + len(d["differing"]) + len(d["extra"])
        if n == 0:
            print(f"✅ 0 漂移: {copy_root}")
            continue
        clean = False
        print(f"⚠️  漂移 {n} 个文件: {copy_root}", file=sys.stderr)
        for label in ("missing", "differing", "extra"):
            for rel in d[label][:10]:
                print(f"   [{label}] {rel}", file=sys.stderr)
            if len(d[label]) > 10:
                print(f"   [{label}] ...（共 {len(d[label])} 个）", file=sys.stderr)
    return clean


def _git_dirty(source: str) -> list[str] | None:
    """Uncommitted changes under `source` (porcelain lines), or None when
    git is unavailable / source is not inside a git repo.

    Why the gate needs this (2026-11-03): an active file-watcher on this
    machine mirrors the source WORKING TREE to the copies in near-real
    time. Without a clean-tree check, uncommitted edits get deployed and
    the drift gate stays green while git history lags behind — exactly
    how the 2026-09-26 enforcer fix survived 5 weeks deployed-but-
    uncommitted.

    NOTE: the git repo root may be a PARENT of the skill dir (it is:
    the skill lives at <repo>/vibe-coding-skill/), so never probe for
    <source>/.git — use pathspec "-- ." to scope the status to the
    skill subtree only.
    """
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain", "--", "."], cwd=source,
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return [ln for ln in proc.stdout.splitlines() if ln.strip()]


def sync(source: str = SOURCE_DIR, copies: list[str] | None = None) -> int:
    src_files = _walk(source)
    for copy_root in (copies or COPIES):
        os.makedirs(copy_root, exist_ok=True)
        copy_files = _walk(copy_root)
        removed = 0
        for rel in sorted(set(copy_files) - set(src_files)):
            os.remove(copy_files[rel])
            removed += 1
        copied = 0
        for rel, src_path in sorted(src_files.items()):
            dst = os.path.join(copy_root, rel)
            if rel in copy_files and filecmp.cmp(src_path, copy_files[rel], shallow=False):
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src_path, dst)
            copied += 1
        print(f"✅ 已同步 {copy_root}（复制 {copied}，清除 {removed}）")
    # The gate: sync must end provably clean, not "probably clean".
    if _print_report(compute_drift(source, copies)):
        return 0
    return 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync skill source to deployed copies")
    parser.add_argument("--check", action="store_true",
                        help="只校验不写入；有漂移时退出码 1（可作门禁）")
    parser.add_argument("--quiet", action="store_true",
                        help="干净时不输出（门禁用）；漂移仍输出到 stderr")
    parser.add_argument("--source", default=None,
                        help="覆盖源目录（测试/演练用；默认为本脚本所在 skill 根）")
    parser.add_argument("--copy", action="append", default=None,
                        help="覆盖目标副本目录，可重复（测试/演练用）")
    args = parser.parse_args()

    source = args.source or SOURCE_DIR
    copies = args.copy or COPIES

    if args.check:
        clean = _print_report(compute_drift(source, copies))
        dirty = _git_dirty(source)
        if dirty:
            clean = False
            print(f"⚠️  源仓库有 {len(dirty)} 个未提交改动 —— 部署态可能领先 git 态:", file=sys.stderr)
            for ln in dirty[:10]:
                print(f"   {ln}", file=sys.stderr)
            print("   提交后再复查；未提交的改动会被实时镜像到副本但不进版本库。", file=sys.stderr)
        raise SystemExit(0 if clean else 1)
    dirty = _git_dirty(source)
    if dirty:
        print(f"⚠️  注意：源仓库有 {len(dirty)} 个未提交改动，即将按工作树镜像（不进 git）。", file=sys.stderr)
    rc = sync(source, copies)
    raise SystemExit(rc)


if __name__ == "__main__":
    main()
