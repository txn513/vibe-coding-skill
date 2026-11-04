#!/usr/bin/env python3
from __future__ import annotations
"""Garbage-collect `.agents/archive/` itself (audit A3, 2026-11-04).

`archive-stale` moves cold files INTO `.agents/archive/<stamp>/...` but
nothing ever shrinks the archive: the reference project accumulated
27,774 files / 193MB across 683 entries. Three consumers pay for that
on every invocation:

  - doctor walks the whole archive and warns >100 files / >50MB
  - scan_cache stats every file under .agents/ for the fingerprint
  - every os.walk-based audit traverses the same 27k files

This script keeps the N most-recently-used spec archive directories and
packs the rest into ONE tarball plus a manifest. Nothing is destroyed:
the tar preserves every byte, the manifest maps spec → tar member, and
`--restore <spec>` unpacks a single spec directory back into place
(evidence replay / re-recording can recreate on demand anyway).

Safety model:
  - dry-run is the default; `--apply` is required to change anything
  - functional directories are NEVER packed (prune/, skill-upgrade-
    candidates/ — project_status does an existence check inside it —
    changelogs/, migration/, reports/, discovery/, gc/) and neither are
    archive-stale's timestamp dirs (YYYYMMDDTHHMMSSZ)
  - the original directory is removed ONLY after the tarball has been
    re-opened and verified member-by-member (count + size); any mismatch
    aborts with originals intact
  - a spec directory whose mtime falls inside the keep-window is kept
    even beyond N... actually: keep-N is the only rule; recency IS the
    keep-window (active specs get fresh mtimes when evidence re-records)
"""

import argparse
import json
import os
import re
import shutil
import sys
import tarfile
from datetime import datetime, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# Top-level archive entries that are functional, not per-spec history.
PROTECTED_DIRS = {
    "gc",                      # this script's own output
    "prune",                   # self_prune.py writes here
    "skill-upgrade-candidates",  # project_status.py existence-checks inside
    "changelogs",              # generate_changelog.py writes here
    "migration",               # migrate_project.py writes here
    "reports",                 # tidy.py moves reports here
    "discovery",               # tidy.py moves discovery here
}

_STAMP_RE = re.compile(r"^\d{8}T\d{6}Z$")  # archive-stale output dirs
DEFAULT_KEEP = 50


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _dir_mtime(path: str) -> float:
    """Newest mtime of any file inside the directory (recursive)."""
    newest = os.path.getmtime(path)
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [d for d in dirnames if d not in (".cache",)]
        for fn in filenames:
            try:
                m = os.path.getmtime(os.path.join(dirpath, fn))
            except OSError:
                continue
            if m > newest:
                newest = m
    return newest


def _dir_stats(path: str) -> tuple[int, int]:
    """Return (file_count, total_bytes) for a directory."""
    count = 0
    total = 0
    for dirpath, _, filenames in os.walk(path):
        for fn in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, fn))
                count += 1
            except OSError:
                continue
    return count, total


def scan_archive(project_root: str) -> dict:
    """Classify `.agents/archive/` top-level entries.

    Returns {"packable": [(name, mtime, files, bytes)], "protected": [...],
             "stamps": [...]}.
    """
    archive_dir = os.path.join(project_root, ".agents", "archive")
    result = {"packable": [], "protected": [], "stamps": []}
    if not os.path.isdir(archive_dir):
        return result
    for name in sorted(os.listdir(archive_dir)):
        full = os.path.join(archive_dir, name)
        if not os.path.isdir(full):
            result["protected"].append(name)  # stray files: never touch
            continue
        if name in PROTECTED_DIRS:
            result["protected"].append(name)
            continue
        if _STAMP_RE.match(name):
            result["stamps"].append(name)
            continue
        files, size = _dir_stats(full)
        result["packable"].append(
            {"name": name, "mtime": _dir_mtime(full), "files": files,
             "bytes": size})
    return result


def plan_gc(project_root: str, keep: int = DEFAULT_KEEP) -> dict:
    """Return the GC plan: which dirs to keep, which to pack, sizes."""
    scan = scan_archive(project_root)
    packable = sorted(scan["packable"], key=lambda e: e["mtime"], reverse=True)
    kept = packable[:keep]
    packed = packable[keep:]
    return {
        "keep": [e["name"] for e in kept],
        "pack": [e["name"] for e in packed],
        "pack_files": sum(e["files"] for e in packed),
        "pack_bytes": sum(e["bytes"] for e in packed),
        "protected": scan["protected"],
        "stamps": scan["stamps"],
    }


def _pick_compression() -> str:
    """Prefer zstd (py3.14+ tarfile), fall back to xz (stdlib everywhere)."""
    try:
        with tarfile.open("/dev/null", mode="w:zst"):
            pass
        return "zst"
    except Exception:  # noqa: BLE001 — zstd unavailable
        return "xz"


def gc_archive(project_root: str, keep: int = DEFAULT_KEEP) -> dict:
    """Pack cold spec archive dirs into one tarball + manifest, then remove.

    Removal happens ONLY after member-by-member verification of the
    written tarball. Returns a summary dict.
    """
    plan = plan_gc(project_root, keep=keep)
    if not plan["pack"]:
        return {**plan, "applied": True, "tar": None,
                "manifest": None, "removed": []}

    archive_dir = os.path.join(project_root, ".agents", "archive")
    gc_dir = os.path.join(archive_dir, "gc")
    os.makedirs(gc_dir, exist_ok=True)
    stamp = _now_stamp()
    comp = _pick_compression()
    tar_path = os.path.join(gc_dir, f"{stamp}-gc.tar.{comp}")

    expected = {}  # member name -> size
    with tarfile.open(tar_path, mode=f"w:{comp}") as tar:
        for name in plan["pack"]:
            full = os.path.join(archive_dir, name)
            for dirpath, dirnames, filenames in os.walk(full):
                dirnames.sort()
                for fn in sorted(filenames):
                    fpath = os.path.join(dirpath, fn)
                    member = os.path.relpath(fpath, archive_dir)
                    tar.add(fpath, arcname=member)
                    expected[member] = os.path.getsize(fpath)

    # Verify before touching originals.
    with tarfile.open(tar_path, mode=f"r:{comp}") as tar:
        actual = {
            m.name: m.size for m in tar.getmembers() if m.isfile()
        }
    if actual != expected:
        return {**plan, "applied": False, "error": (
            f"tar verification mismatch: expected {len(expected)} members, "
            f"got {len(actual)} — originals left intact")}

    manifest = {
        "created": datetime.now(timezone.utc).isoformat(),
        "tar": os.path.relpath(tar_path, project_root),
        "compression": comp,
        "member_count": len(expected),
        "packed": [
            {
                "spec": e["name"],
                "files": e["files"],
                "bytes": e["bytes"],
                "last_touched": datetime.fromtimestamp(
                    e["mtime"], tz=timezone.utc).isoformat(),
            }
            for e in sorted(
                (x for x in scan_archive(project_root)["packable"]
                 if x["name"] in set(plan["pack"])),
                key=lambda x: x["name"])
        ],
        "kept": plan["keep"],
    }
    import common
    manifest_path = os.path.join(gc_dir, f"{stamp}-gc-manifest.json")
    common.atomic_write(
        manifest_path,
        json.dumps(manifest, ensure_ascii=False, indent=2),
    )

    removed = []
    for name in plan["pack"]:
        full = os.path.join(archive_dir, name)
        if os.path.isdir(full):
            shutil.rmtree(full)
            removed.append(name)

    return {**plan, "applied": True, "tar": os.path.relpath(
        tar_path, project_root), "manifest": os.path.relpath(
            manifest_path, project_root), "removed": removed}


def restore_spec(project_root: str, spec_name: str) -> str | None:
    """Extract one spec's archive directory from the newest GC tarball.

    Returns the restored directory path, or None when not found / target
    already exists (refuse to clobber).
    """
    archive_dir = os.path.join(project_root, ".agents", "archive")
    gc_dir = os.path.join(archive_dir, "gc")
    target = os.path.join(archive_dir, spec_name)
    if os.path.exists(target):
        print(f"❌ 已存在 {spec_name}/，拒绝覆盖。先手动移走或确认后重试。")
        return None

    candidates = []
    if os.path.isdir(gc_dir):
        for fn in os.listdir(gc_dir):
            if fn.endswith("-gc-manifest.json"):
                candidates.append(os.path.join(gc_dir, fn))
    for manifest_path in sorted(candidates, reverse=True):
        with open(manifest_path, encoding="utf-8") as fh:
            manifest = json.load(fh)
        if not any(e["spec"] == spec_name for e in manifest.get("packed", [])):
            continue
        tar_path = os.path.join(project_root, manifest["tar"])
        prefix = spec_name + "/"
        with tarfile.open(tar_path, mode="r") as tar:
            members = [m for m in tar.getmembers()
                       if m.name == spec_name or m.name.startswith(prefix)]
            # filter= exists on 3.12+; earlier interpreters just extract
            # (trusted own tarball, members generated from our own manifest)
            import inspect
            if "filter" in inspect.signature(tar.extractall).parameters:
                tar.extractall(archive_dir, members=members, filter="data")
            else:
                tar.extractall(archive_dir, members=members)
        return target
    print(f"❌ 在 gc manifest 中找不到 {spec_name}")
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pack cold .agents/archive spec dirs into one tarball")
    parser.add_argument("project_root")
    parser.add_argument("--apply", action="store_true",
                        help="实际执行打包；默认 dry-run")
    parser.add_argument("--keep", type=int, default=DEFAULT_KEEP,
                        help=f"保留最近 N 个 spec 归档目录 (默认 {DEFAULT_KEEP})")
    parser.add_argument("--restore", metavar="SPEC",
                        help="从 gc tarball 恢复指定 spec 的归档目录")
    parser.add_argument("--json", action="store_true",
                        help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    if args.restore:
        result = restore_spec(args.project_root, args.restore)
        return 0 if result else 1

    plan = plan_gc(args.project_root, keep=args.keep)
    if args.json and not args.apply:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0

    print(
        f"📦 archive GC 计划: 打包 {len(plan['pack'])} 个目录 "
        f"({plan['pack_files']} 文件 / {plan['pack_bytes'] // 1024 // 1024}MB)，"
        f"保留最近 {len(plan['keep'])} 个"
    )
    print(f"   受保护目录(永不打包): {', '.join(plan['protected']) or '无'}")
    print(f"   时间戳目录(默认跳过): {', '.join(plan['stamps']) or '无'}")
    if plan["pack"]:
        sample = ", ".join(plan["pack"][:5])
        print(f"   最旧待打包: {sample}{' …' if len(plan['pack']) > 5 else ''}")
    if not plan["pack"]:
        print("✅ 没有可打包的冷目录")
        return 0
    if not args.apply:
        print("\nℹ️  这是 dry-run。要执行，运行: vibe gc-archive <project_root> --apply")
        return 0

    result = gc_archive(args.project_root, keep=args.keep)
    if not result.get("applied"):
        print(f"❌ {result.get('error')}")
        return 1
    print(
        f"\n✅ 已打包 {len(result['removed'])} 个目录 → {result['tar']}\n"
        f"   manifest: {result['manifest']}\n"
        f"   恢复单个 spec: vibe gc-archive <root> --restore <spec>"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
