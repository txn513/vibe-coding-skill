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

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

CACHE_NAME = "latency.json"
BASELINE_NAME = "latency-baseline.json"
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

# Audit (S2, 2026-11-04): the mandatory trio per Rule 66, plus the
# --brief variant (A1) because that is what per-turn agents SHOULD run.
AUDIT_COMMANDS: list[list[str]] = [
    ["resume"],
    ["status"],
    ["status", "--brief"],
    ["next"],
]
ARCHIVE_HINT_THRESHOLD_BYTES = 100 * 1024 * 1024  # 100 MB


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


# ---------------------------------------------------------------------------
# S2 (2026-11-04): `vibe latency-audit` — one command, full baseline.
#
# The cost audit (proposal-governance-cost-audit.md §1.2) proved latency
# claims need a fixed measurement protocol: per-command wall time as a
# min~max RANGE (never a single best run), output size in lines/bytes/
# longest-line, .agents tree composition, and a pure-I/O baseline that
# separates disk cost from Python-layer cost. This module encodes that
# protocol so BEFORE/AFTER re-measurement is `--save` once, `--compare`
# later — not a hand-typed shell script per audit.
#
# Honesty rule (audit §6): "变快必须同时证明没变瞎" — faster alone is
# not a pass; the reverse probes live in check_gate_honesty. This file
# only measures; it never edits anything.
# ---------------------------------------------------------------------------

_VIBE_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vibe.py")
_RUN_TIMEOUT_S = 600


def _baseline_path(project_root: str) -> str:
    return os.path.join(project_root, ".agents", ".cache", BASELINE_NAME)


def run_timed(
    cmd: list[str], project_root: str, timeout_s: int = _RUN_TIMEOUT_S,
    runner=None,
) -> tuple[float, bytes]:
    """Run one vibe command as a subprocess; return (elapsed_ms, merged output).

    Merges stdout+stderr (the audit protocol measures what the agent
    actually sees). `runner` is injectable for tests.
    """
    if runner is not None:
        return runner(cmd, project_root, timeout_s)
    full = [sys.executable, _VIBE_PY, *cmd, project_root]
    t0 = time.monotonic()
    proc = subprocess.run(  # noqa: S603 — fixed argv, no shell
        full, cwd=project_root, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, timeout=timeout_s,
    )
    elapsed_ms = (time.monotonic() - t0) * 1000
    return elapsed_ms, proc.stdout or b""


def measure_command(
    cmd: list[str], project_root: str, runs: int, runner=None,
) -> dict:
    """Measure one command `runs` times → timing range + output shape."""
    timings = []
    output = b""
    for _ in range(max(1, runs)):
        elapsed_ms, output = run_timed(cmd, project_root, runner=runner)
        timings.append(round(elapsed_ms))
    lines = output.decode("utf-8", errors="replace").splitlines()
    return {
        "argv": cmd,
        "runs_ms": timings,
        "min_ms": min(timings),
        "max_ms": max(timings),
        "output_bytes": len(output),
        "output_lines": len(lines),
        "longest_line": max((len(l) for l in lines), default=0),
        "over_budget": max(timings) > BUDGETS_MS.get(cmd[0], DEFAULT_BUDGET_MS),
    }


def tree_stats(project_root: str) -> dict:
    """.agents composition: per top-level dir, md count + total bytes."""
    agents = os.path.join(project_root, ".agents")
    dirs: dict[str, dict] = {}
    total_md = 0
    total_bytes = 0
    if os.path.isdir(agents):
        for base, _dirs, files in os.walk(agents):
            rel = os.path.relpath(base, agents)
            top = rel.split(os.sep)[0] if rel != "." else "(root)"
            slot = dirs.setdefault(top, {"md_files": 0, "bytes": 0})
            for name in files:
                try:
                    size = os.path.getsize(os.path.join(base, name))
                except OSError:
                    continue
                slot["bytes"] += size
                total_bytes += size
                if name.endswith(".md"):
                    slot["md_files"] += 1
                    total_md += 1
    return {
        "total_md": total_md,
        "total_bytes": total_bytes,
        "dirs": dict(sorted(dirs.items(), key=lambda kv: -kv[1]["bytes"])),
    }


def io_baseline(project_root: str, subdirs: list[str] | None = None) -> dict:
    """Pure-I/O baseline: read every byte of the heavy dirs (cat equivalent).

    Slow audit + fast cat ⇒ the cost is the Python layer, not the disk
    (audit §2.3's exclusion argument, encoded).
    """
    agents = os.path.join(project_root, ".agents")
    out: dict[str, int] = {}
    for sub in subdirs or ["reviews", "evidence"]:
        base = os.path.join(agents, sub)
        t0 = time.monotonic()
        n_bytes = 0
        if os.path.isdir(base):
            for _base, _dirs, files in os.walk(base):
                for name in files:
                    try:
                        with open(os.path.join(_base, name), "rb") as fh:
                            while True:
                                chunk = fh.read(1 << 20)
                                if not chunk:
                                    break
                                n_bytes += len(chunk)
                    except OSError:
                        continue
        out[sub] = {"ms": round((time.monotonic() - t0) * 1000), "bytes": n_bytes}
    return out


def run_audit(
    project_root: str, runs: int = 3, runner=None,
) -> dict:
    """Full audit report (machine shape; render separately)."""
    return {
        "schema": "latency-audit-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "project_root": os.path.abspath(project_root),
        "runs_per_command": runs,
        "commands": {
            " ".join(cmd): measure_command(cmd, project_root, runs, runner=runner)
            for cmd in AUDIT_COMMANDS
        },
        "tree": tree_stats(project_root),
        "io_baseline": io_baseline(project_root),
    }


def compare_reports(baseline: dict, current: dict) -> dict:
    """Diff two audit reports; flag latency/size regressions.

    Regression = clearly worse, not noise: >25% slower (plus a 250ms
    grace so a 400ms command doesn't flap on a 100ms hiccup) or >10%
    more output bytes.
    """
    regressions = []
    rows = []
    for key, cur in current.get("commands", {}).items():
        base = baseline.get("commands", {}).get(key)
        if not base:
            rows.append((key, None, cur["max_ms"], "new"))
            continue
        slower = cur["max_ms"] > base["max_ms"] * 1.25 + 250
        bigger = cur["output_bytes"] > base["output_bytes"] * 1.1 + 512
        delta_ms = cur["max_ms"] - base["max_ms"]
        rows.append((key, base["max_ms"], cur["max_ms"],
                     f"{delta_ms:+.0f}ms"))
        if slower:
            regressions.append(
                f"{key}: {base['max_ms']}ms → {cur['max_ms']}ms (慢 >25%)")
        if bigger:
            regressions.append(
                f"{key}: 输出 {base['output_bytes']}B → {cur['output_bytes']}B (>10%)")
    b_tree = baseline.get("tree", {})
    c_tree = current.get("tree", {})
    tree_delta = c_tree.get("total_bytes", 0) - b_tree.get("total_bytes", 0)
    return {
        "rows": rows,
        "regressions": regressions,
        "tree_bytes": {"baseline": b_tree.get("total_bytes", 0),
                       "current": c_tree.get("total_bytes", 0),
                       "delta": tree_delta},
    }


def _render_audit(report: dict) -> str:
    lines = [
        f"📏 治理性能审计 ({report['runs_per_command']} 次/命令, "
        f"{report['generated_at'][:19]}Z)",
        "⚠️  请在空载机器上解读：回归/构建期间的数字会整体抬高",
        "",
    ]
    for key, m in report["commands"].items():
        flag = " ⚠️ 超预算" if m["over_budget"] else ""
        lines.append(
            f"   {key:<16} {m['min_ms']}~{m['max_ms']}ms{flag}"
            f"   输出 {m['output_lines']} 行 / {m['output_bytes']}B"
            f" / 最长行 {m['longest_line']}")
    tree = report["tree"]
    lines.append("")
    lines.append(
        f"   .agents: {tree['total_md']} md / "
        f"{tree['total_bytes'] / 1048576:.0f}MB")
    for name, d in list(tree["dirs"].items())[:5]:
        lines.append(
            f"     - {name:<20} {d['md_files']:>6} md  {d['bytes'] / 1048576:>6.0f}MB")
    io = report["io_baseline"]
    lines.append("")
    for sub, d in io.items():
        lines.append(
            f"   纯 I/O {sub}: {d['ms']}ms ({d['bytes'] / 1048576:.0f}MB) "
            "—— 远慢于此 ⇒ 慢在 Python 层，不是磁盘")
    return "\n".join(lines)


def _render_compare(diff: dict, baseline_at: str) -> str:
    lines = [f"📊 基线对比 (基线 {baseline_at[:19]}Z):"]
    for key, base_ms, cur_ms, note in diff["rows"]:
        if base_ms is None:
            lines.append(f"   {key:<16} 新增 (max {cur_ms}ms)")
        else:
            lines.append(f"   {key:<16} {base_ms}ms → {cur_ms}ms ({note})")
    tb = diff["tree_bytes"]
    lines.append(
        f"   .agents 体积: {tb['baseline'] / 1048576:.0f}MB → "
        f"{tb['current'] / 1048576:.0f}MB ({tb['delta'] / 1048576:+.0f}MB)")
    if diff["regressions"]:
        lines.append("")
        lines.append("❌ 回归:")
        lines.extend(f"   - {r}" for r in diff["regressions"])
    else:
        lines.append("\n✅ 无回归（耗时/输出均未明显恶化）")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """CLI entry: `python3 latency_budget.py <root> [--runs N] [--save]
    [--compare [PATH]] [--json]`. rc 0 = clean, 1 = budget/regression hit."""
    parser = argparse.ArgumentParser(
        description="治理性能审计基线 (S2): 一条命令产出 §1.2 全套指标")
    parser.add_argument("project_root")
    parser.add_argument("--runs", type=int, default=3,
                        help="每条命令测量次数 (默认 3, 报告 min~max)")
    parser.add_argument("--save", action="store_true",
                        help="把本次报告存为基线 (.agents/.cache/latency-baseline.json)")
    parser.add_argument("--compare", nargs="?", const="__default__", default=None,
                        metavar="BASELINE",
                        help="与基线对比 (缺省路径: .agents/.cache/latency-baseline.json)")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    root = os.path.abspath(args.project_root)
    if not os.path.isdir(os.path.join(root, ".agents")):
        print(f"❌ {root} 下没有 .agents/ —— 先在项目根运行", file=sys.stderr)
        return 2

    report = run_audit(root, runs=max(1, args.runs))
    rc = 0

    if args.compare:
        path = (_baseline_path(root) if args.compare == "__default__"
                else os.path.abspath(args.compare))
        try:
            with open(path, encoding="utf-8") as fh:
                baseline = json.load(fh)
        except Exception as e:  # noqa: BLE001 — actionable error, not silent
            print(f"❌ 读不到基线 {path}: {e}", file=sys.stderr)
            return 2
        diff = compare_reports(baseline, report)
        if diff["regressions"]:
            rc = 1
        if args.json:
            print(json.dumps({"report": report, "diff": diff},
                             ensure_ascii=False, indent=2))
        else:
            print(_render_compare(
                diff, baseline.get("generated_at", "?")))
        return rc

    if args.save:
        path = _baseline_path(root)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        if not args.json:
            print(f"💾 基线已存: {path}\n")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_render_audit(report))
        over = [k for k, m in report["commands"].items() if m["over_budget"]]
        if over:
            print(f"\n⚠️ 超预算命令: {', '.join(over)}")
            rc = 1
    return rc


def archive_hint_line(project_root: str) -> str | None:
    """S3: one-line archive-bloat hint from the saved audit baseline.

    Zero-cost by design: reads ONE small cache file, never walks the
    tree (a du per status call would reintroduce the cost A2 removed).
    Returns None until `vibe latency-audit <root> --save` has run.
    """
    try:
        with open(_baseline_path(project_root), encoding="utf-8") as fh:
            tree = json.load(fh).get("tree", {})
        archive = tree.get("dirs", {}).get("archive", {})
        size = archive.get("bytes", 0)
        if size >= ARCHIVE_HINT_THRESHOLD_BYTES:
            return (
                f"📦 archive 约 {size / 1048576:.0f}MB —— "
                "考虑 `vibe gc-archive <root>` 瘦身 (dry-run 预览)")
    except Exception:  # noqa: BLE001 — hint must never break status
        return None
    return None
