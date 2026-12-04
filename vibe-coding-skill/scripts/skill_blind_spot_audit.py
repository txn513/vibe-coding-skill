#!/usr/bin/env python3
from __future__ import annotations
"""Skill 自身的**结构性盲区**常驻检测（doctor advisory）。

2026-12-04：先做过一次人工枚举（`VIBE-SKILL-BLIND-SPOT-AUDIT-20261204.md`），
六个维度扫出的都是「一次性看能发现、下次改代码又会悄悄复发」的东西。
这里把那个枚举能力沉淀成常驻检测，由 `vibe doctor` 调用。

设计约束（沿用本仓一贯做法）：
  · **棘轮，不唠叨**：存量写进 BASELINE，只报新增。否则 doctor 每次都报同样的
    19/20/31 条，人会学会忽略——那正是由此产生的盲区本身。
  · **只读**：不修改任何文件，不跑 verify，不写 marker。
  · **快速**：全部静态解析，不启动子进程（doctor 有 advisory 预算）。
  · **单一来源**：ENFORCE 那项直接复用 `check_enforce_declarations.collect()`，
    不另写一份判据；判据分叉正是这类门禁反复失效的根因。
"""

import re
from pathlib import Path

# 当前存量（2026-12-04 实测）。只在确认「有意保留」时才增加，不是豁免通道。
BASELINE = {
    "enforce_dead": 19,
    "status_raw_parsers": 17,
    "untested_flags": 31,
}
# 已知处于薄弱状态、尚未修的逃生舱/配置（修好后自动消失，不需要改这里）
KNOWN_WEAK = {"no-spec-reason-strength"}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _doc_reference_drift(root: Path) -> list[str]:
    """文档提到的脚本/命令/exit code 是否还有实物（应恒为 0）。"""
    out: list[str] = []
    skill = _read(root / "SKILL.md")
    if not skill:
        return ["SKILL.md 读不到（doctor 不在 skill 仓库里？）"]

    scripts = {m for m in re.findall(r"scripts/([A-Za-z0-9_]+\.py)", skill)}
    missing = sorted(s for s in scripts if not (root / "scripts" / s).exists())
    if missing:
        out.append(f"文档引用了不存在的脚本: {', '.join(missing)}")

    vibe_src = _read(root / "scripts" / "vibe.py")
    commands = set(re.findall(r'add_parser\(\s*["\']([a-z][a-z0-9-]*)["\']', vibe_src))
    # `for name in ("status", "next", ...): sub.add_parser(name)` 也是注册路径，
    # 只匹配字面量会漏掉这批（doctor/next/plan/review/status 都在这里）。
    for loop in re.findall(r'for\s+\w+\s+in\s*\(([^)]*)\)', vibe_src):
        commands |= set(re.findall(r'["\']([a-z][a-z0-9-]*)["\']', loop))
    prose = {"coding", "skill", "xxx", "output", "projects", "records", "cli"}
    mentioned = {
        m.group(1) for m in re.finditer(r"\bvibe\s+([a-z][a-z0-9-]{1,24})", skill)
    }
    ghost = sorted(c for c in mentioned - commands if c not in prose)
    if ghost:
        out.append(f"文档写了不存在的 vibe 子命令: {', '.join(ghost)}")

    doc_exits = {int(x) for x in re.findall(r"\bexit\s+(\d{1,2})\b", skill, re.I)}
    code_exits: set[int] = set()
    for p in (root / "scripts").glob("*.py"):
        code_exits |= {
            int(x) for x in re.findall(
                r"\b(?:return|SystemExit)\s*\(?\s*(\d{1,2})\b", _read(p)
            )
        }
    absent = sorted(doc_exits - code_exits)
    if absent:
        out.append(f"文档承诺的 exit code 没有代码出口: {absent}")
    return out


def _enforce_new_dead(root: Path) -> list[str]:
    """ENFORCE 声明里**新增**的「扩展里没有分支」条目。"""
    try:
        import check_enforce_declarations as ced
    except ImportError:
        return []
    declared, implemented, generic = ced.collect(root)
    handled = implemented | {
        (rid, action) for rid, action in declared if action in generic
    }
    dead = sorted(declared - handled)
    new = [f"{rid}/{action}" for rid, action in dead
           if (rid, action) not in ced.KNOWN_DEAD]
    if len(dead) != BASELINE["enforce_dead"]:
        new.append(
            f"ENFORCE 存量数从 {BASELINE['enforce_dead']} 变为 {len(dead)}"
            "（若已修复，请同步降低 BASELINE）"
        )
    return new


def _status_parser_drift(root: Path) -> list[str]:
    """状态字段裸正则是否有新增脚本（集中解析器 common.spec_status 之外）。"""
    # 要匹配的是脚本源码里那个「状态 + 冒号 + 反斜杠 s 星号 + 括号」
    # 的字面串（用 chr(92) 拼，避免本模块自己的注释被当成样本扫进去 ——
    # 检测器扫到自己是最容易漏掉的一类自污染）。
    needle = "状态:" + chr(92) + "s*(" + chr(92) + "S+)"
    count = sum(
        1 for p in (root / "scripts").glob("*.py")
        if p.name not in ("common.py", "skill_blind_spot_audit.py") and needle in _read(p)
    )
    out = []
    if count > BASELINE["status_raw_parsers"]:
        out.append(
            f"{count} 个脚本自己写状态正则（基线 {BASELINE['status_raw_parsers']}）；"
            "改用 `common.spec_status()`，它会归一化括号注释/大小写"
        )
    elif count < BASELINE["status_raw_parsers"]:
        out.append(
            f"状态裸正则脚本从 {BASELINE['status_raw_parsers']} 降到 {count}"
            "——请同步降低 BASELINE（ratchet 不回涨）"
        )
    return out


def _untested_flags(root: Path) -> list[str]:
    """新增的「从未被任何测试触碰」的 CLI flag。"""
    flags = set(re.findall(
        r'add_argument\(\s*["\'](--[a-z0-9-]+)', _read(root / "scripts" / "vibe.py")
    ))
    commit_src = _read(root / "scripts" / "commit.py")
    flags |= set(re.findall(r'a\s*==\s*["\'](--[a-z0-9-]+)', commit_src))
    tests = "\n".join(_read(p) for p in (root / "tests").glob("*.py"))
    never = sorted(f for f in flags if f not in tests)
    out = []
    if len(never) > BASELINE["untested_flags"]:
        added = sorted(set(never) - set(_BASELINE_UNTESTED_FLAGS))
        out.append(
            f"{len(never)} 个 CLI flag 从未被测试触碰"
            f"（基线 {BASELINE['untested_flags']}）；新增: {', '.join(added[:6])}"
        )
    return out


# 枚举当时的 31 个，用于识别「新增」而不是数量变化就够了
_BASELINE_UNTESTED_FLAGS = {
    "--accept", "--base", "--conflicts", "--depends-on", "--description",
    "--filter", "--fix", "--keep", "--max-files", "--no-checklist",
    "--no-plan-refresh", "--no-run", "--output", "--owner", "--print-only",
    "--priority", "--quiet", "--reason-kind", "--record", "--regression-from",
    "--resolution", "--restore", "--risk", "--severity", "--skill-root",
    "--sources", "--strict", "--timeout", "--token-summary", "--topic",
    "--uninstall",
}


def _weak_escape_hatches(root: Path) -> list[str]:
    """逃生舱有没有最低理由强度（ `--no-verify` 已修，`--no-spec-reason` 未修）。"""
    out: list[str] = []
    commit_src = _read(root / "scripts" / "commit.py")
    if "--no-spec-reason" in commit_src:
        guarded = bool(re.search(
            r"len\(\s*no_spec_reason|MIN[_-]\w*REASON|no_spec_reason[^\n]{0,60}len\(",
            commit_src,
        ))
        if not guarded and "no-spec-reason-strength" not in KNOWN_WEAK:
            out.append("--no-spec-reason 没有最低理由长度（单字符即可绕过硬门）")
    return out


def collect(skill_root: str | Path) -> list[str]:
    """返回 doctor 可直接追加到 warnings 的发现列表。"""
    root = Path(skill_root)
    findings: list[str] = []
    for check in (
        _doc_reference_drift,
        _enforce_new_dead,
        _status_parser_drift,
        _untested_flags,
        _weak_escape_hatches,
    ):
        try:
            findings.extend(check(root))
        except Exception as exc:  # noqa: BLE001 — 自检失败不得影响 doctor
            findings.append(f"skill blind-spot 自检项 {check.__name__} 失败: {exc}")
    return [f"[skill-audit] {f}" for f in findings]
