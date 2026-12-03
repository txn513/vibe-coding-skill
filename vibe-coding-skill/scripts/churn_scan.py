#!/usr/bin/env python3
from __future__ import annotations
"""Rework scan: how much of this spec was written and then thrown away?

Why this exists (measured incident, 172 min / 13 rounds): 16% of the time was
D-class — a wrong approach that got patched three times before being deleted.
Both instances ended the same way: the fix needed "one more rule" to tell cases
apart, the rules kept growing, and the resolution was to stop guessing. Choosing
that path at round 1 would have saved 2-4 rounds.

The reviewer cannot see that from a single diff, and the builder cannot see it
from inside the patch. The one mechanical trace it leaves is **self-reversal**:
lines added earlier in this spec, deleted later. That is work already paid for
and discarded — a directly measurable "we went the wrong way" signal.

Method: walk `git log -U0 -p --reverse <base>..HEAD` over runtime files only,
keep a per-file counter of added line texts, and count a deletion as rework
when the same text was added earlier inside the range. Text matching is an
approximation (a moved line counts as rework), which is why the verdict is
"look at this" and not a grade.

Honest scope (R-D-190): rework is not proof of a wrong approach — legitimate
refactors delete their own scaffolding. It is a prompt to ask the D question at
the moment another round is about to start, which is the only moment the answer
is still cheap.
"""

import argparse
import json
import os
import re
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from commit import _runtime_files_by_extension  # noqa: E402
from mutation_probe import _base_from_evidence, _git_root  # noqa: E402

VERDICT_HIGH = "CHURN_HIGH"
VERDICT_LOW = "CHURN_LOW"

# Calibrated on real history (see tests): below this, rework is ordinary
# drafting. Above it, the spec has thrown away a feature-sized amount of work.
_MIN_REWORK_LINES = 20
_MIN_REWORK_RATIO = 0.30
# One commit deleting a block it added earlier is the clearest "we changed our
# mind" event (measured incident: "删掉 ~40 行自动改写", "verify.sh 整份重写").
_MIN_REVERSAL_LINES = 40
# The other D shape adds rules instead of deleting code: measured incident
# "为修 r1/r2 的『猜哪行算接线』不断加规则" — rework stayed 0, so the rework metric
# alone was blind to it. A file repaired three times inside one spec is the
# trace it does leave.
_MIN_PATCH_CHAIN = 3
_FIXISH_RE = re.compile(
    r"(\bfix\b|\bfix\(|修复|采纳|闭环|补上|补一条|校验|r\d)", re.IGNORECASE
)

_COMMIT_RE = re.compile(r"^@@@([0-9a-f]{7,40})\s*(.*)$")
_FILE_RE = re.compile(r"^diff --git a/(\S+) b/")


def _git(args: list[str], cwd: str, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout
    )


def _resolve_base(project_root: str, spec_name: str, base: str) -> tuple[str, str]:
    note = ""
    if not base:
        base, note = _base_from_evidence(project_root, spec_name)
    return base, note


def _parse_rework(log_text: str, keep) -> dict:
    """Count lines added then deleted within the range.

    `keep` filters files (runtime only). Returns totals plus per-file and
    per-commit detail so the caller can name the commit that reverted its own
    work.
    """
    added: dict[str, dict[str, int]] = {}
    per_file = {"added": {}, "removed": {}, "rework": {}}
    commits: dict[str, dict] = {}
    current_file: str | None = None
    current_commit = ""
    current_subject = ""
    seen_any = False

    for raw in log_text.splitlines():
        header = _COMMIT_RE.match(raw)
        if header:
            current_commit = header.group(1)
            commits.setdefault(current_commit, {"sha": current_commit, "subject": header.group(2).strip(), "rework": 0})
            current_file = None
            continue
        diff = _FILE_RE.match(raw)
        if diff:
            path = diff.group(1)
            if keep(path):
                current_file = path
                seen_any = True
                added.setdefault(path, {})
                for bucket in per_file.values():
                    bucket.setdefault(path, 0)
            else:
                current_file = None
            continue
        if not current_file or not raw:
            continue
        if raw.startswith("+++") or raw.startswith("---"):
            continue
        if raw.startswith("+"):
            text = raw[1:]
            added[current_file][text] = added[current_file].get(text, 0) + 1
            per_file["added"][current_file] += 1
        elif raw.startswith("-"):
            text = raw[1:]
            per_file["removed"][current_file] += 1
            if added[current_file].get(text, 0) > 0:
                added[current_file][text] -= 1
                per_file["rework"][current_file] += 1
                if current_commit in commits:
                    commits[current_commit]["rework"] += 1

    # patch chain: fix-ish commits per file, within the same range
    chain: dict[str, list[dict]] = {}
    for raw in log_text.splitlines():
        header = _COMMIT_RE.match(raw)
        if header:
            current_commit, current_subject = header.group(1), header.group(2).strip()
            continue
        diff = _FILE_RE.match(raw)
        if diff and keep(diff.group(1)):
            if _FIXISH_RE.search(current_subject or ""):
                chain.setdefault(diff.group(1), []).append(
                    {"sha": current_commit, "subject": current_subject[:70]}
                )

    total_added = sum(per_file["added"].values())
    total_rework = sum(per_file["rework"].values())
    return {
        "added": total_added,
        "removed": sum(per_file["removed"].values()),
        "rework": total_rework,
        "per_file": per_file,
        "commits": [c for c in commits.values() if c["rework"] > 0],
        "patch_chain": {k: v for k, v in chain.items() if len(v) >= _MIN_PATCH_CHAIN},
        "saw_files": seen_any,
    }


def scan(project_root: str, spec_name: str, base: str = "") -> dict:
    git_root = _git_root(project_root)
    if not git_root:
        return {"verdict": "CHURN_UNKNOWN", "reason": "不是 git 仓库"}

    base, note = _resolve_base(project_root, spec_name, base)
    if not base:
        return {"verdict": "CHURN_UNKNOWN", "reason": note or "无法确定基线（用 --base 指定）"}
    if _git(["cat-file", "-e", f"{base}^{{commit}}"], git_root).returncode != 0:
        return {"verdict": "CHURN_UNKNOWN", "reason": f"基线 {base} 不是有效提交"}
    resolved = _git(["rev-parse", base], git_root).stdout.strip() or base

    proc = _git(
        ["log", "--no-merges", "--reverse", "-U0", "-p", "--format=@@@%h %s",
         f"{resolved}..HEAD", "--"],
        git_root, timeout=180,
    )
    if proc.returncode != 0:
        return {"verdict": "CHURN_UNKNOWN", "reason": "git log 失败"}

    def keep(path: str) -> bool:
        if path.startswith(".agents/") or path.startswith("."):
            return False
        return bool(_runtime_files_by_extension([path], project_root=git_root))

    data = _parse_rework(proc.stdout, keep)
    if not data["saw_files"]:
        return {
            "verdict": VERDICT_LOW,
            "reason": "范围内没有运行时文件的改动",
            "base": resolved,
            "added": 0,
            "removed": 0,
            "rework": 0,
            "ratio": 0.0,
            "max_commit_rework": 0,
            "patch_chain": {},
            "per_file": {},
            "commits": [],
        }

    ratio = data["rework"] / data["added"] if data["added"] else 0.0
    max_commit = max((c["rework"] for c in data["commits"]), default=0)
    high = (
        (data["rework"] >= _MIN_REWORK_LINES and ratio >= _MIN_REWORK_RATIO)
        or max_commit >= _MIN_REVERSAL_LINES
        or bool(data["patch_chain"])
    )
    result = {
        "verdict": VERDICT_HIGH if high else VERDICT_LOW,
        "base": resolved,
        "added": data["added"],
        "removed": data["removed"],
        "rework": data["rework"],
        "ratio": round(ratio, 3),
        "max_commit_rework": max_commit,
        "patch_chain": data["patch_chain"],
        "per_file": data["per_file"]["rework"],
        "commits": sorted(data["commits"], key=lambda c: -c["rework"])[:5],
    }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vibe churn",
        description="返工扫描：本 spec 有多少行是「写完又删掉」的",
    )
    parser.add_argument("project_root")
    parser.add_argument("spec_name")
    parser.add_argument("--base", default="", help="改动起点（默认取 evidence 的 Commit）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    result = scan(args.project_root, args.spec_name, base=args.base)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if result["verdict"] == VERDICT_HIGH else 0

    if result["verdict"] == "CHURN_UNKNOWN":
        print(f"❌ {result['reason']}")
        return 4

    print(f"♻️  返工扫描：{args.spec_name}  ({result['base'][:8]}..当前)")
    if not result["added"]:
        print(f"   {result.get('reason', '没有运行时改动')}")
        return 0
    print(
        f"   运行时文件：新增 {result['added']} 行 / 删除 {result['removed']} 行；"
        f"其中 **{result['rework']} 行是「本 spec 内先加后删」**（占新增 {result['ratio'] * 100:.0f}%）"
    )
    top = sorted(result["per_file"].items(), key=lambda kv: -kv[1])[:5]
    if top:
        print("   返工最重的文件：")
        for path, count in top:
            if count:
                print(f"     {path:44s} 返工 {count} 行")
    if result["commits"]:
        print("   删掉自己先前写的代码的提交：")
        for commit in result["commits"]:
            print(f"     {commit['sha']}  -{commit['rework']:3d} 行  {commit['subject'][:60]}")
    if result["patch_chain"]:
        print("   补丁链（同一文件被反复修，多为「不断加规则」的形状）：")
        for path, commits in sorted(result["patch_chain"].items(), key=lambda kv: -len(kv[1]))[:3]:
            print(f"     {path}  被修 {len(commits)} 次")
            for commit in commits[:3]:
                print(f"       {commit['sha']}  {commit['subject'][:60]}")

    print()
    if result["verdict"] == VERDICT_HIGH:
        if result["rework"] >= _MIN_REWORK_LINES:
            print(
                f"结论: 返工 {result['rework']} 行 —— 这部分是写完又扔掉的。"
                "值得问一句：是不是在给一个错的做法打补丁？"
            )
        else:
            print(
                "结论: 代码没删多少，但同一个文件被反复修 —— 这是「不断加规则让判定成立」的形状。"
            )
        print(
            "      若本轮又要加第 N+1 条规则/特例，先停：规则越来越多，通常说明输入不足以判定意图；"
            "改做法（或无法判定就报红）比继续加规则便宜。"
        )
    else:
        print(f"结论: 返工 {result['rework']} 行、无补丁链，在正常起草范围内。")
    print(
        "<!-- vibe:churn: "
        f"verdict={result['verdict']}; base={result['base'][:12]}; "
        f"rework={result['rework']}; added={result['added']}; "
        f"chain={','.join(list(result['patch_chain'])[:3]) or '-'} -->"
    )
    return 2 if result["verdict"] == VERDICT_HIGH else 0


if __name__ == "__main__":
    raise SystemExit(main())
