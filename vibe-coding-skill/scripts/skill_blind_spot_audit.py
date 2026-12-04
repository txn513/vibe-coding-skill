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
    "enforce_dead": 13,
    "status_raw_parsers": 17,
    "untested_flags": 31,
}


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
    never = _untested_flag_names(root)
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


def _cli_entry_ratio(root: Path) -> list[str]:
    """有多少测试文件真的走 CLI 入口（2026-12-04 手动扫测得 16%）。"""
    tests = list((root / "tests").glob("*.py"))
    if not tests:
        return []
    cli = [
        p for p in tests
        if "vibe.py" in _read(p) and "subprocess" in _read(p)
    ]
    return [
        f"测试文件 {len(tests)} 个，走 CLI 入口的 {len(cli)} 个 "
        f"（{len(cli) * 100 // len(tests)}%）—— 函数测了、入口没测是反复出事的形态"
    ]


def _valueerror_exposure(root: Path) -> list[str]:
    """有多少脚本抛裸 ValueError，以及派发层是否已有统一转译。"""
    # 排除自身：本模块的注释里就会出现 `raise ValueError` 这个模式串，
    # 不排除会把自己算成一个样本（同类自污染已踩到第三次）。
    scripts = {
        p.name: len(re.findall(r"raise ValueError", _read(p)))
        for p in (root / "scripts").glob("*.py")
        if p.name != "skill_blind_spot_audit.py"
    }
    scripts = {k: v for k, v in scripts.items() if v}
    total = sum(scripts.values())
    vibe = _read(root / "scripts" / "vibe.py")
    # 统一转译可以是单类型 except，也可以是 tuple 捕获（_USER_FIXABLE 那类）
    unified = bool(
        re.search(r"except\s*\([^)]*ValueError", vibe)
        or "_USER_FIXABLE" in vibe
    )
    top = sorted(scripts.items(), key=lambda kv: -kv[1])[:4]
    where = (
        "派发层已统一转译（CLI 上不会有栈）"
        if unified else
        "派发层**没有**统一转译，这些异常会在 CLI 上留 traceback"
    )
    return [
        f"{len(scripts)} 个脚本共 {total} 处 `raise ValueError`；{where}；最多: "
        + ", ".join(f"{k}({v})" for k, v in top)
    ]


def _full_enumeration(root: Path) -> list[str]:
    """全量枚举：把手动多维度扫描的结论一次打全（含存量）。

    与 `collect()` 的分工：
      · collect() = 棘轮，只报**新增**，给 doctor 日常用（不唠叨）
      · 本函数 = 快照，把**存量也列出来**，用于定期复核/交接，
        一条命令复现 2026-12-04 那份手动枚举的量化部分。
    只收可机械算的项；判断类（observe 注释是否准确、覆盖比例是否够）
    不进这里 —— 那需要人读，做成数字只会给人假安全感。
    """
    out: list[str] = []
    # D1 声明-实现
    out.extend(_doc_reference_drift(root))
    try:
        import check_enforce_declarations as ced
        declared, implemented, generic = ced.collect(root)
        handled = implemented | {
            (rid, a) for rid, a in declared if a in generic
        }
        dead = sorted(declared - handled)
        out.append(
            f"ENFORCE 声明 {len(declared)} 条，扩展无分支存量 {len(dead)} 条"
            f"（基线 {BASELINE['enforce_dead']}）: "
            + ", ".join(f"{r}/{a}" for r, a in dead[:8])
            + ("…" if len(dead) > 8 else "")
        )
    except ImportError:
        pass
    # D2 测试盲区
    out.extend(_cli_entry_ratio(root))
    flags = _untested_flag_names(root)
    out.append(
        f"CLI flag 中从未被任何测试触碰: {len(flags)} 个"
        f"（基线 {BASELINE['untested_flags']}）: " + ", ".join(flags[:10])
        + ("…" if len(flags) > 10 else "")
    )
    # D4 语义分歧
    names = _raw_status_scripts(root)
    out.append(
        f"自己写状态正则的脚本 {len(names)} 个"
        f"（基线 {BASELINE['status_raw_parsers']}，集中解析器 common.spec_status）: "
        + ", ".join(names[:8]) + ("…" if len(names) > 8 else "")
    )
    # D6 错误信息
    out.extend(_valueerror_exposure(root))
    return [f"[skill-audit:full] {x}" for x in out]


def _untested_flag_names(root: Path) -> list[str]:
    flags = set(re.findall(
        r'add_argument\(\s*["\'](--[a-z0-9-]+)', _read(root / "scripts" / "vibe.py")
    ))
    flags |= set(re.findall(
        r'a\s*==\s*["\'](--[a-z0-9-]+)', _read(root / "scripts" / "commit.py")
    ))
    tests = "\n".join(_read(p) for p in (root / "tests").glob("*.py"))
    return sorted(f for f in flags if f not in tests)


def _raw_status_scripts(root: Path) -> list[str]:
    needle = "状态:" + chr(92) + "s*(" + chr(92) + "S+)"
    return sorted(
        p.name for p in (root / "scripts").glob("*.py")
        if p.name not in ("common.py", "skill_blind_spot_audit.py")
        and needle in _read(p)
    )


def collect(skill_root: str | Path, full: bool = False) -> list[str]:
    """返回 doctor 可直接追加到 warnings 的发现列表。

    full=False（默认）：棘轮，只报新增漂移 —— doctor 日常用。
    full=True：全量枚举（存量也列），用于定期复核 / 复现手动扫描。
    """
    root = Path(skill_root)
    if full:
        try:
            return _full_enumeration(root)
        except Exception as exc:  # noqa: BLE001
            return [f"[skill-audit:full] 枚举失败: {exc}"]
    findings: list[str] = []
    for check in (
        _doc_reference_drift,
        _enforce_new_dead,
        _status_parser_drift,
        _untested_flags,
    ):
        try:
            findings.extend(check(root))
        except Exception as exc:  # noqa: BLE001 — 自检失败不得影响 doctor
            findings.append(f"skill blind-spot 自检项 {check.__name__} 失败: {exc}")
    return [f"[skill-audit] {f}" for f in findings]


if __name__ == "__main__":
    import sys as _sys

    _target = Path(_sys.argv[1]) if len(_sys.argv) > 1 and not _sys.argv[1].startswith("-") \
        else Path(__file__).resolve().parent.parent
    _full = "--full" in _sys.argv
    _lines = collect(_target, full=_full)
    print(f"skill blind-spot 自检（{'全量枚举' if _full else '棘轮：只报新增'}）")
    if not _lines:
        print("  无发现")
    for _line in _lines:
        print(f"  {_line}")
