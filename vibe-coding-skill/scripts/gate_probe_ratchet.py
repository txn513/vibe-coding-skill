#!/usr/bin/env python3
from __future__ import annotations
"""Gate honesty ratchet (audit D1, 2026-11-04).

R-D-190's two questions — 「它拦住什么？它漏掉什么？」 — were answered in
prose for every gate shipped in the 2026-11-04 audit wave. Prose rots;
probes don't. This module machine-checks that each registered gate
ACTUALLY flags a constructed violation:

  every probe builds a minimal fixture, feeds a deliberate violation to
  the gate's entry point, and asserts the gate goes RED. A gate whose
  probe passes silently (gate rots, signature drifts, refactor drops a
  call site) turns the ratchet red via `vibe check-gate-honesty` /
  `python3 -m pytest` (a test runs --all).

The ratchet is REGISTRY-driven: `GATE_PROBES` is the manifest of gates
covered by honesty probes. SKILL.md rule (D2 exit criterion) requires
every NEW gate to register a probe here — a gate absent from the
registry is not probed, which is exactly why the manifest is explicit
and reviewed like code.

Honest scope (R-D-190): the ratchet proves gates catch what they CLAIM
to catch. It cannot prove gates catch everything they SHOULD — that
remains the reviewer's two questions at design time.
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from common import spec_digest  # noqa: E402


def _probe_b2_substance_gate() -> tuple[bool, str]:
    """Rubber-stamp citation (L9999, diff spans L1-L5) must be flagged."""
    import commit

    diff = (
        "diff --git a/app.py b/app.py\n"
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -1,4 +1,5 @@\n"
        " import os\n"
        "+print('hello')\n"
        " import sys\n"
        " def main():\n"
        "     pass\n"
    )
    summary = "app.py: L9999 检查完毕"
    violations = commit._verify_review_summary_substance(summary, diff)
    if not violations:
        return False, "fake citation L9999 passed the substance gate"
    return True, f"flagged: {violations[0][:60]}"


def _probe_c2_plan_autocheck() -> tuple[bool, str]:
    """Terminal advance must flip unchecked plan boxes."""
    import set_status

    tmp = tempfile.mkdtemp(prefix="honesty-c2-")
    try:
        plans = Path(tmp) / ".agents" / "plans"
        plans.mkdir(parents=True)
        plan = plans / "demo.md"
        plan.write_text(
            "# plan\n\n- [ ] 实现\n- [ ] 验证\n- [x] 已完成项\n",
            encoding="utf-8",
        )
        count = set_status.autocheck_plan_tasks(tmp, "demo", "done")
        text = plan.read_text(encoding="utf-8")
        if count != 2 or "- [ ]" in text:
            return False, f"autocheck count={count} or unchecked boxes remain"
        if "vibe:plan_autochecked" not in text:
            return False, "autocheck marker missing"
        return True, "2 boxes flipped + marker"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _probe_b3_evidence_replay() -> tuple[bool, str]:
    """A passed evidence whose command now fails must be REPLAY_DRIFT."""
    import evidence_replay

    tmp = tempfile.mkdtemp(prefix="honesty-b3-")
    try:
        flag = Path(tmp) / "flag"
        flag.write_text("on", encoding="utf-8")
        content = (
            "# demo — verify\n\n"
            "> 规格: demo | 规格摘要: abc | 阶段: verify | 结果: passed\n"
            "> 记录: t | 规格状态: in-progress | Exit: 0\n"
            f"> Command-Digests: {evidence_replay.command_digest(['sh', '-c', f'test -f {flag}'])}\n\n"
            "## 执行\n\n```text\n$ sh -c 'test -f "
            + str(flag) + "'\n```\n"
        )
        flag.unlink()  # the world changed after recording
        result = evidence_replay.replay_evidence(tmp, content)
        if result["verdict"] != "REPLAY_DRIFT":
            return False, f"drift not detected: {result['verdict']}"
        return True, "passing evidence after code change → REPLAY_DRIFT"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _probe_b4_provenance() -> tuple[bool, str]:
    """A provenance line edited after write must classify as invalid."""
    from common import build_review_provenance, review_provenance_status

    good = build_review_provenance(123, "2026-11-04T00:00:00Z", "none", "none", "none")
    if review_provenance_status(good) != "valid":
        return False, "intact provenance not recognized as valid"
    tampered = good.replace("tokens=none", "tokens=99999")
    if review_provenance_status(tampered) != "invalid":
        return False, "tampered provenance not detected"
    return True, "tamper detected, intact accepted"


def _probe_b1_record_review_selfcheck() -> tuple[bool, str]:
    """A review file missing its Decision-Record line must fail validation."""
    from set_status import _review_decision_valid

    broken = (
        "# review\n\n"
        "> 规格: demo | 规格摘要: abc | 上下文摘要: x | 结论: approved | 分支: main\n"
        "> Commit: HEAD | Snapshot: N/A | Created-At: t | 工作区: clean | Reviewer: r | Role: reviewer\n"
    )
    if _review_decision_valid(broken):
        return False, "review without Decision-Record passed validation"
    return True, "missing Decision-Record flagged"


def _probe_s4_long_run_fake_green() -> tuple[bool, str]:
    """A run killed at 16% (no summary, zero FAILED lines) must NOT judge
    as evidence — 'grep FAILED → 0' must never equal 'all passed'."""
    import long_run_batch
    import tempfile
    import shutil

    killed = "........[8%] ........[16%] ......"  # no summary, no FAILED
    tmp = tempfile.mkdtemp(prefix="honesty-s4-")
    try:
        p = long_run_batch.batch_paths(tmp, "batch-1")
        Path(p["log"]).write_text(killed, encoding="utf-8")
        Path(p["exit"]).write_text("1\n", encoding="utf-8")
        Path(p["files"]).write_text("a.py\n", encoding="utf-8")
        v = long_run_batch.judge_batch(p, long_run_batch.DEFAULT_SUMMARY_RE)
        if v["valid"]:
            return False, "killed-at-16% run judged as valid evidence"
        # and a genuine run must stay valid (probe must catch rot, not
        # reject everything)
        Path(p["log"]).write_text("2 passed in 0.1s\n", encoding="utf-8")
        v2 = long_run_batch.judge_batch(p, long_run_batch.DEFAULT_SUMMARY_RE)
        if not v2["valid"]:
            return False, f"valid run rejected: {v2['reason']}"
        return True, "killed run flagged invalid, genuine run accepted"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _probe_rd76_session_binding() -> tuple[bool, str]:
    """Skill-R-D-76: log noise / a foreign spec artifact must stay RED; a real
    artifact bound to this spec must be GREEN. Guards against the gate
    rotting back into a log grep (self-pollution hole, 2026-11-09)."""
    import review_session
    from record_review import _enforce_independent_session

    tmp = tempfile.mkdtemp(prefix="honesty-rd76-")
    saved = os.environ.pop(review_session.BYPASS_ENV, None)
    try:
        spec = "probe-spec"
        os.makedirs(review_session.sessions_dir(tmp), exist_ok=True)
        # Poison: the old gate's three passing holes, all in enforcer-log.
        log = os.path.join(tmp, ".agents", "enforcer-log.md")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        Path(log).write_text(
            "- `2026-07-01T00:00:00Z` `R10` `action=pass` "
            "message=`之前用 subagent 查过`\n"
            "- `2026-11-09T00:00:00Z` `Skill-R-D-59` `action=block` "
            "cmd=`pi --print --no-session` message=`独立 subagent/session`\n",
            encoding="utf-8")
        # Plus an artifact belonging to a DIFFERENT spec.
        foreign = os.path.join(review_session.sessions_dir(tmp),
                               "other-spec-20261109T000000Z.md")
        Path(foreign).write_text(
            "# foreign\n> spec: other-spec\n> recorded_at: 20261109T000000Z\n"
            "> verdict: APPROVED\n\n```text\nVERDICT: APPROVED\n```\n",
            encoding="utf-8")
        try:
            _enforce_independent_session(tmp, "independent-reviewer", spec)
            return False, "log noise + foreign artifact judged as valid evidence"
        except ValueError:
            pass
        review_session.write_artifact(
            tmp, spec, "VERDICT: APPROVED\nchecked api.py:42")
        try:
            _enforce_independent_session(tmp, "independent-reviewer", spec)
        except ValueError as exc:
            return False, f"valid artifact rejected: {exc}"
        return True, "log noise and foreign spec stay red; bound artifact is green"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if saved is not None:
            os.environ[review_session.BYPASS_ENV] = saved


# The manifest: gate name → probe. New gates MUST register here
# (SKILL.md, D-stage exit criterion). Order = report order.
GATE_PROBES = {
    "b1_record_review_selfcheck": _probe_b1_record_review_selfcheck,
    "b2_review_summary_substance": _probe_b2_substance_gate,
    "b3_evidence_replay": _probe_b3_evidence_replay,
    "b4_review_provenance": _probe_b4_provenance,
    "c2_plan_checkbox_authority": _probe_c2_plan_autocheck,
    "s4_long_run_fake_green": _probe_s4_long_run_fake_green,
    "rd76_session_binding": _probe_rd76_session_binding,
}


def run_all() -> dict:
    """Run every registered probe; return {"name": (ok, detail)}."""
    results = {}
    for name, probe in GATE_PROBES.items():
        try:
            ok, detail = probe()
        except Exception as error:  # noqa: BLE001 — a crashing probe is a red
            ok, detail = False, f"probe crashed: {error!r}"
        results[name] = (ok, detail)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify every registered gate flags its constructed violation (D1)")
    parser.add_argument("--all", action="store_true", help="运行全部注册探针")
    parser.add_argument("--list", action="store_true", help="列出注册的门禁探针")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    if args.list:
        for name in GATE_PROBES:
            print(name)
        return 0

    results = run_all()
    failed = {n: r for n, r in results.items() if not r[0]}
    if args.json:
        print(json.dumps(
            {n: {"ok": ok, "detail": d} for n, (ok, d) in results.items()},
            ensure_ascii=False, indent=2))
        return 0 if not failed else 1

    print(f"🪤 门禁诚实性探针 ({len(results)} 个注册):")
    for name, (ok, detail) in results.items():
        print(f"   {'✅' if ok else '❌'} {name}: {detail}")
    if failed:
        print(f"\n❌ {len(failed)} 个门禁探针失败——门禁已腐烂或签名漂移")
        return 1
    print(f"\n✅ 全部 {len(results)} 个门禁探针通过（违规构造 → 红全部命中）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
