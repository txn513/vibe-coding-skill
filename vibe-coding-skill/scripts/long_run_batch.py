#!/usr/bin/env python3
from __future__ import annotations
"""Long-run batch protocol (S4, 2026-11-04).

Distilled from SKILL-PROPOSAL-20261104-LONG-TEST-BATCH-RUN: a full-suite
run that outlives the tool timeout dies with NO summary, NO failure list
— the whole run wasted (measured: killed at 16% after 30 minutes). The
protocol fixes the three failure modes seen in practice:

  1. WHOLE-RUN KILL  → bounded batches; each batch persists its own
     (log, exit, files) triple, so a kill costs one batch, not the run.
  2. FAKE GREEN      → "grep FAILED → 0" is not evidence. `no tests ran`
     / INTERNALERROR / a missing exit file all look identical to "all
     passed" through a grep. The judge validates a batch RAN (numeric
     exit + summary line present + no invalid marker) BEFORE any
     failure comparison.
  3. JUDGE DRIFT     → every project hand-rolling its aggregate script
     drifts (the B2/B4 single-parser lesson). One language-agnostic
     judge here: the command is a TEMPLATE with a {files} placeholder,
     the success shape is a configurable summary regex — pytest, jest,
     go test are all just template + regex instances.

Boundaries (honest scope):
  - LOCAL batches run SERIALLY, by design. CI matrices may parallelize
    because runners are isolated; local batches share DB/ports/tmp.
  - Batch results are for READING FAILURE LISTS only. Characterizing a
    failure requires a single-file rerun — batch splitting can mask
    cross-batch pollution.
  - `run` writes exit files; a hard-killed `run` writes none — a
    missing exit file IS the kill signal, and `validate` reports it.

rc: 0 clean, 1 any batch invalid (fake green / killed / missing), 2 usage.
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

DEFAULT_SUMMARY_RE = r"^\d+ (passed|failed)"
DEFAULT_FAILURES_RE = r"^FAILED"
# Output shapes that mean "this run never really executed" — they must
# NEVER be counted as evidence of anything (R-D-116: 事实断言必须实测).
INVALID_MARKERS = (
    "no tests ran",
    "INTERNALERROR",
    "Traceback (most recent call last)",
)
RUN_TIMEOUT_S = 3600


# -- split -------------------------------------------------------------------

def split_list(lines: list[str], size: int) -> list[list[str]]:
    """Split a non-empty file list into deterministic chunks of ≤size."""
    entries = [l.strip() for l in lines if l.strip()]
    if not entries:
        raise ValueError("empty input list")
    if size < 1:
        raise ValueError("batch size must be >= 1")
    return [entries[i:i + size] for i in range(0, len(entries), size)]


def cmd_split(list_file: str, out_prefix: str, size: int) -> list[str]:
    """Write manifest-NN.txt files; return their paths. Explicit lists,
    never globs — the baseline-intersection bug came from globs."""
    with open(list_file, encoding="utf-8") as fh:
        chunks = split_list(fh.readlines(), size)
    written = []
    for idx, chunk in enumerate(chunks, 1):
        path = f"{out_prefix}-{idx:02d}.txt"
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(chunk) + "\n")
        written.append(path)
    return written


# -- run ---------------------------------------------------------------------

def batch_paths(logs_dir: str, batch_name: str) -> dict[str, str]:
    """The mandatory triple — missing any member invalidates the batch."""
    return {
        "log": os.path.join(logs_dir, f"{batch_name}.log"),
        "exit": os.path.join(logs_dir, f"{batch_name}.exit"),
        "files": os.path.join(logs_dir, f"{batch_name}.files"),
    }


def cmd_run(command_template: str, manifest: str, logs_dir: str,
            timeout_s: int = RUN_TIMEOUT_S) -> int:
    """Execute ONE batch serially, persisting the triple.

    The template must contain {files} (space-joined list). Output goes
    straight to the log file (no shell redirect, no tee — the $? -through-
    pipe trap is exactly what killed the audited run). A timeout writes
    `timeout` into the exit file; a hard kill writes nothing, which
    validate() reads as "killed" — both are invalid, neither is green.
    """
    os.makedirs(logs_dir, exist_ok=True)
    batch_name = Path(manifest).stem
    paths = batch_paths(logs_dir, batch_name)
    with open(manifest, encoding="utf-8") as fh:
        files = [l.strip() for l in fh if l.strip()]
    if "{files}" not in command_template:
        print("❌ 命令模板必须包含 {files} 占位符", file=sys.stderr)
        return 2
    argv = shlex.split(command_template.replace("{files}", " ".join(files)))
    with open(manifest, encoding="utf-8") as fh:
        Path(paths["files"]).write_text(fh.read(), encoding="utf-8")
    with open(paths["log"], "wb") as log_fh:
        try:
            proc = subprocess.run(  # noqa: S603 — user-specified harness cmd
                argv, stdout=log_fh, stderr=subprocess.STDOUT,
                timeout=timeout_s,
            )
            rc = str(proc.returncode)
        except subprocess.TimeoutExpired:
            rc = "timeout"
    Path(paths["exit"]).write_text(rc + "\n", encoding="utf-8")
    print(f"✅ {batch_name}: exit={rc}  log={paths['log']}")
    return 0


# -- judge -------------------------------------------------------------------

def judge_batch(paths: dict[str, str], summary_re: str) -> dict:
    """Validate one batch RAN before its output may be used as evidence.

    Order matters: exit file first (numeric = process ended cleanly;
    missing = killed; timeout = killed later), then summary line, then
    invalid markers. ANY failure → invalid, regardless of grep FAILED.
    """
    name = Path(paths["log"]).stem
    base = {"batch": name, "valid": False, "reason": "",
            "summary_matches": 0, "failures": []}
    if not os.path.exists(paths["exit"]):
        base["reason"] = "exit 文件缺失（run 被硬杀或从未落盘）"
        return base
    exit_raw = Path(paths["exit"]).read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+", exit_raw):
        base["reason"] = f"exit 非数字: {exit_raw!r}"
        return base
    if not os.path.exists(paths["log"]):
        base["reason"] = "log 文件缺失"
        return base
    text = Path(paths["log"]).read_text(encoding="utf-8", errors="replace")
    for marker in INVALID_MARKERS:
        if marker in text:
            base["reason"] = f"输出含无效标记: {marker!r}"
            return base
    matches = re.findall(summary_re, text, flags=re.MULTILINE)
    if not matches:
        base["reason"] = f"无汇总行（summary 正则 {summary_re!r} 零命中）"
        return base
    base["valid"] = True
    base["summary_matches"] = len(matches)
    base["failures"] = sorted({
        m.group(0) for m in
        (re.finditer(DEFAULT_FAILURES_RE + r".*", text, re.MULTILINE))
    })
    return base


def cmd_validate(logs_dir: str, summary_re: str) -> tuple[int, dict]:
    """Judge every batch triple in logs_dir. rc 1 = any invalid."""
    if not os.path.isdir(logs_dir):
        print(f"❌ 日志目录不存在: {logs_dir}", file=sys.stderr)
        return 2, {}
    names = sorted({
        Path(f).stem for f in os.listdir(logs_dir) if f.endswith(".log")
    })
    if not names:
        print(f"❌ {logs_dir} 下没有 .log 文件", file=sys.stderr)
        return 2, {}
    results = [judge_batch(batch_paths(logs_dir, n), summary_re)
               for n in names]
    invalid = [r for r in results if not r["valid"]]
    report = {
        "schema": "long-run-batch-v1",
        "batches": results,
        "valid": len(results) - len(invalid),
        "invalid": len(invalid),
    }
    return (0 if not invalid else 1), report


def render_report(report: dict) -> str:
    lines = [f"🧪 批判器: {report['valid']} 有效 / {report['invalid']} 无效"]
    for r in report["batches"]:
        if r["valid"]:
            lines.append(
                f"   ✅ {r['batch']}: 汇总 {r['summary_matches']} 处"
                f"，识别失败行 {len(r['failures'])} 条")
        else:
            lines.append(f"   ❌ {r['batch']}: {r['reason']}")
    if report["invalid"]:
        lines.append(
            "\n❌ 存在无效批——无效批的输出不得作为任何结论的证据"
            "（先验『跑起来了』，再比失败清单）")
    else:
        failures = sorted({f for r in report["batches"] for f in r["failures"]})
        if failures:
            lines.append("\n失败清单（sort -u，^FAILED 风格）:")
            lines.extend(f"   {f}" for f in failures)
        else:
            lines.append(
                "\n✅ 全部批有效；未识别到 ^FAILED 风格失败行"
                "（非 pytest harness 的失败以自己的汇总行为准）")
    return "\n".join(lines)


# -- CLI ---------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="长跑批处理协议 (S4): bounded batch + 三件套 + 假绿门禁")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_split = sub.add_parser("split", help="把文件清单拆成 manifest-NN.txt")
    p_split.add_argument("list_file")
    p_split.add_argument("out_prefix")
    p_split.add_argument("--size", type=int, default=10,
                         help="每批文件数上限 (默认 10)")

    p_run = sub.add_parser("run", help="串行执行一批，落三件套")
    p_run.add_argument("command_template", help="含 {files} 占位符，如 "
                       "'pytest {files} -q --tb=no -p no:cacheprovider'")
    p_run.add_argument("manifest")
    p_run.add_argument("--logs-dir", required=True)
    p_run.add_argument("--timeout", type=int, default=RUN_TIMEOUT_S)

    p_val = sub.add_parser("validate", help="假绿门禁：先验跑起来了")
    p_val.add_argument("logs_dir")
    p_val.add_argument("--summary-re", default=DEFAULT_SUMMARY_RE,
                       help="汇总行正则 (默认 pytest 风格)")

    p_agg = sub.add_parser("aggregate", help="= validate（判据同一份，无第二套）")
    p_agg.add_argument("logs_dir")
    p_agg.add_argument("--summary-re", default=DEFAULT_SUMMARY_RE)
    p_agg.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)

    if args.cmd == "split":
        try:
            written = cmd_split(args.list_file, args.out_prefix, args.size)
        except (OSError, ValueError) as exc:
            print(f"❌ {exc}", file=sys.stderr)
            return 2
        print(f"✅ 拆成 {len(written)} 批:")
        for w in written:
            print(f"   {w}")
        return 0

    if args.cmd == "run":
        return cmd_run(args.command_template, args.manifest,
                       args.logs_dir, args.timeout)

    # validate == aggregate by design: two names, ONE judge — the whole
    # point is that no second, drifting judge ever gets written.
    rc, report = cmd_validate(args.logs_dir, args.summary_re)
    if rc == 2:
        return 2
    if getattr(args, "json", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_report(report))
    return rc


if __name__ == "__main__":
    sys.exit(main())
