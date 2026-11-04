#!/usr/bin/env python3
from __future__ import annotations
"""Digest cascade: refresh downstream plan/evidence/review digests (audit C3).

H3: fixing a typo in a spec invalidates EVERY downstream digest (plan,
each evidence, each review), forcing re-record of all three. The plan
already auto-refreshes on amend (2026-07-13); direct spec edits and
evidence/review had no cascade at all.

`vibe digest-cascade <project> <spec>` rewrites the `规格摘要:` value in
every downstream artifact bound to the spec to the CURRENT spec digest,
appending a provenance marker:

  <!-- vibe:digest-cascade: <utc>; refreshed=<n> -->

What this does and does not do (honest scope, R-D-190):

  - DOES solve: metadata-only changes and typo fixes where the
    substantive body is unchanged — re-recording was pure ceremony.
  - DOES NOT decide semantics: if the amend CHANGED acceptance criteria,
    a refreshed evidence file now points at a spec version it never
    verified. The cascade marker makes this visible (every touched file
    is listed and marked), and destructive amends (status reset) still
    archive review/evidence per Rule 7 — cascade only ever touches
    artifacts that survived in place. The agent MUST review the touched
    list and re-record anything whose meaning actually changed.

Dry-run is the default; `--apply` writes. Files whose digest already
matches are left untouched (byte-level no-op). Reviews recorded via B4
keep their Decision-Provenance intact — only the 规格摘要 value changes,
which the provenance digest does not cover.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

from common import atomic_write, spec_digest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

_SUMMARY_RE = re.compile(r"(>\s*规格:\s*\S+\s*\|\s*规格摘要:\s*)([0-9a-f]{8,64})")
_MARKER = "<!-- vibe:digest-cascade: {utc}; refreshed={refreshed} -->"


def _iter_downstream(project_root: str, spec_name: str):
    """Yield (kind, path) for plan/evidence/review files bound to spec."""
    plan = os.path.join(project_root, ".agents", "plans", f"{spec_name}.md")
    if os.path.exists(plan):
        yield "plan", plan
    ev_dir = os.path.join(project_root, ".agents", "evidence", spec_name)
    if os.path.isdir(ev_dir):
        for fn in sorted(os.listdir(ev_dir)):
            if fn.endswith(".md"):
                yield "evidence", os.path.join(ev_dir, fn)
    rev_dir = os.path.join(project_root, ".agents", "reviews")
    if os.path.isdir(rev_dir):
        head_re = re.compile(rf"^>\s*规格:\s*{re.escape(spec_name)}\s*\|", re.MULTILINE)
        for fn in sorted(os.listdir(rev_dir)):
            path = os.path.join(rev_dir, fn)
            if not fn.endswith(".md") or not os.path.isfile(path):
                continue
            try:
                with open(path, encoding="utf-8") as fh:
                    if head_re.search(fh.read(2000)):
                        yield "review", path
            except OSError:
                continue


def cascade(project_root: str, spec_name: str, apply: bool = False) -> dict:
    """Refresh downstream 规格摘要 values to the current spec digest."""
    spec_file = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
    if not os.path.exists(spec_file):
        raise FileNotFoundError(f"规格不存在: {spec_name}")
    with open(spec_file, encoding="utf-8") as fh:
        current = spec_digest(fh.read())

    touched: list[dict] = []
    skipped = 0
    utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    marker = _MARKER.format(utc=utc, refreshed=0)

    for kind, path in _iter_downstream(project_root, spec_name):
        with open(path, encoding="utf-8") as fh:
            content = fh.read()
        m = _SUMMARY_RE.search(content)
        if not m:
            skipped += 1
            continue
        old = m.group(2)
        if old == current:
            skipped += 1
            continue
        new_content = _SUMMARY_RE.sub(lambda mm: mm.group(1) + current, content, count=1)
        if _MARKER_RE.search(new_content):
            new_content = _MARKER_RE.sub(marker, new_content, count=1)
        else:
            new_content = new_content.rstrip("\n") + "\n\n" + marker + "\n"
        touched.append({
            "kind": kind,
            "path": os.path.relpath(path, project_root),
            "old_digest": old[:12],
            "new_digest": current[:12],
        })
        if apply:
            atomic_write(path, new_content)

    if apply and touched:
        # Stamp the actual refreshed count into the marker of every file.
        final_marker = _MARKER.format(utc=utc, refreshed=len(touched))
        for info in touched:
            path = os.path.join(project_root, info["path"])
            with open(path, encoding="utf-8") as fh:
                content = fh.read()
            atomic_write(path, _MARKER_RE.sub(final_marker, content, count=1))

    return {
        "spec": spec_name,
        "current_digest": current[:12],
        "touched": touched,
        "skipped": skipped,
        "applied": apply,
    }


_MARKER_RE = re.compile(r"<!--\s*vibe:digest-cascade:[^>]*-->")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Refresh downstream plan/evidence/review digests (C3)")
    parser.add_argument("project_root")
    parser.add_argument("spec_name")
    parser.add_argument("--apply", action="store_true",
                        help="实际刷新；默认 dry-run")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    result = cascade(args.project_root, args.spec_name, apply=args.apply)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    print(
        f"🔗 digest 级联计划 ({result['spec']}): "
        f"当前规格摘要 {result['current_digest']}…"
    )
    for info in result["touched"]:
        print(
            f"   - [{info['kind']}] {info['path']}: "
            f"{info['old_digest']}… → {info['new_digest']}…"
        )
    print(f"   无需刷新: {result['skipped']} 个（已一致或无规格摘要行）")
    if not result["touched"]:
        print("✅ 下游摘要全部一致，无需级联")
        return 0
    if not args.apply:
        print("\nℹ️  这是 dry-run。要执行，运行: vibe digest-cascade <root> <spec> --apply")
        print("   ⚠️  若本次修改实质变更了验收标准，请重录 evidence 而不是级联——")
        print("   级联只修「摘要失配」，不证明旧证据对新内容仍然成立。")
        return 0
    print(f"\n✅ 已刷新 {len(result['touched'])} 个文件并追加 vibe:digest-cascade marker")
    return 0


if __name__ == "__main__":
    sys.exit(main())
