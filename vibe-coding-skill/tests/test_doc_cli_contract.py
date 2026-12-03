#!/usr/bin/env python3
"""文档里写出来的 CLI 调用，必须真的能被解析。

2026-12-04 一天里四次同类事故：`specs --all`、`archive-stale --all` 挂错了 parser，
`review --since-last` 只加在函数上没挂到 CLI，`probe` 把扁平 argv 当成裸解释器。
每一次的测试都是「直接调函数」，所以全绿；而用户走的**入口**一直是坏的。
「验了函数没验入口」不是手滑，是测试选错了被测对象。

这里只用入口验：`python scripts/vibe.py <cmd> [<sub>] --help`。
"""
from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
VIBE = SKILL_ROOT / "scripts" / "vibe.py"
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

# 文档里 `vibe xxx` 的 xxx 也可能是产品名（"vibe coding"），不是子命令。
_PROSE_TOKENS = {"coding", "coding-skill", "skill", "xxx"}

_SPAN_RE = re.compile(r"`([^`\n]+)`")
_CALL_RE = re.compile(r"\bvibe(?:\.py)?\s+([a-z][a-z0-9-]*)")
_FLAG_RE = re.compile(r"--[a-z][a-z0-9-]+")
_BARE_TOKEN_RE = re.compile(r"[a-z][a-z0-9-]+")


def _doc_files() -> list[Path]:
    return [SKILL_ROOT / "SKILL.md"] + sorted((SKILL_ROOT / "references").glob("*.md"))


_help_cache: dict[tuple[str, ...], set[str] | None] = {}


def _help_flags(args: tuple[str, ...]) -> set[str] | None:
    """跑真实入口拿 flags；命令不存在时返回 None。"""
    if args in _help_cache:
        return _help_cache[args]
    proc = subprocess.run(
        [sys.executable, str(VIBE), *args, "--help"],
        capture_output=True, text=True, timeout=120,
    )
    flags = None
    if proc.returncode == 0:
        flags = set(_FLAG_RE.findall(proc.stdout + proc.stderr))
    _help_cache[args] = flags
    return flags


def _call_sites() -> list[tuple[str, int, str, tuple[str, ...], set[str]]]:
    """(文件, 行号, 原文, 入口参数, 文档里用到的 flags)。"""
    out = []
    for path in _doc_files():
        text = path.read_text(encoding="utf-8")
        for span in _SPAN_RE.findall(text):
            m = _CALL_RE.search(span)
            if not m:
                continue
            cmd = m.group(1)
            if cmd in _PROSE_TOKENS:
                continue
            rest = span[m.end():]
            args: list[str] = [cmd]
            # `vibe long-run run ...` —— 二级子命令，flag 属于它
            head = rest.strip().split(" ")[0] if rest.strip() else ""
            if head and _BARE_TOKEN_RE.fullmatch(head) and head in {"run", "validate", "aggregate", "split"}:
                args.append(head)
            flags = set(_FLAG_RE.findall(rest)) - {"--help"}
            line = text[: m.start()].count("\n") + 1
            out.append((path.name, line, span, tuple(args), flags))
    return out


class DocumentedCliContractTest(unittest.TestCase):
    def test_documented_subcommands_exist(self) -> None:
        broken = []
        for name, line, span, args, _flags in _call_sites():
            if _help_flags(args) is None:
                broken.append(f"{name}:{line}  `{span}`  →  vibe {' '.join(args)}")
        self.assertEqual(
            [], broken,
            "文档写了不存在的子命令（agent 会照抄并报 unrecognized arguments）：\n"
            + "\n".join(broken),
        )

    def test_documented_flags_are_accepted(self) -> None:
        broken = []
        for name, line, span, args, flags in _call_sites():
            available = _help_flags(args)
            if available is None:
                continue  # 上一条测试负责报
            missing = flags - available
            if missing:
                broken.append(
                    f"{name}:{line}  `{span}`  →  vibe {' '.join(args)} 不接受 "
                    f"{sorted(missing)}"
                )
        self.assertEqual(
            [], broken,
            "文档承诺了 CLI 上不存在的 flag（正是 `--since-last` 那次事故）：\n"
            + "\n".join(broken),
        )


class EnforceDeclarationContractTest(unittest.TestCase):
    """ENFORCE 是「声明」，扩展里必须有对应的执行分支。"""

    def test_match_regex_targets_real_subcommands(self) -> None:
        from enforce_consistency_check import parse_enforce_rules

        proc = subprocess.run(
            [sys.executable, str(VIBE), "--help"], capture_output=True, text=True, timeout=120
        )
        choices = set(re.search(r"\{([a-z0-9,\-]+)\}", proc.stdout).group(1).split(","))
        broken = []
        for rule in parse_enforce_rules(SKILL_ROOT / "SKILL.md"):
            pattern = rule.get("match", "")
            if "vibe" not in pattern:
                continue
            for token in re.findall(
                r"vibe(?:\\?\.py)?\\s\+(?:\(([a-z|]+)\)|([a-z][a-z-]+))", pattern
            ):
                for name in (token[0].split("|") if token[0] else [token[1]]):
                    if name and name not in choices:
                        broken.append(
                            f"SKILL.md:{rule.get('_line')} {rule['id']} match 指向 "
                            f"不存在的命令 `vibe {name}` → 这条门禁永远不会触发"
                        )
        self.assertEqual([], broken, "\n".join(broken))

    def test_declared_actions_have_handlers(self) -> None:
        from enforce_consistency_check import (
            ACTION_PARITY_BASELINE,
            _DRIFT_EXPLAINED,
            check_action_parity,
        )

        parity = check_action_parity(SKILL_ROOT / "SKILL.md")
        total = len(parity["missing"]) + len(parity["drift"])
        self.assertLessEqual(
            total, ACTION_PARITY_BASELINE,
            "又新增了「声明了但扩展没有分支」的门禁（= 静默失效）。"
            f"当前 {total}，基线 {ACTION_PARITY_BASELINE}：\n"
            + "\n".join(parity["drift"] + parity["missing"]),
        )
        new_drift = [
            d for d in parity["drift"]
            if not any(f" {rid}:" in d for rid in _DRIFT_EXPLAINED)
        ]
        self.assertEqual(
            [], new_drift,
            "ENFORCE 的 action 名与扩展里的分支名不一致（分支永不进入）：\n"
            + "\n".join(new_drift),
        )


if __name__ == "__main__":
    unittest.main()
