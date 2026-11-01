#!/usr/bin/env python3
"""Install the official global `vibe` CLI wrapper.

Root cause this closes (SKILL-PROPOSAL-20261101-OFFICIAL-WRAPPER-INSTALL):
the Skill documents `python3 scripts/vibe.py ...` as the canonical call form,
while governance gates (R66 et al.) require the bare `vibe resume|status|next`
form. With no official installer, every agent that hits that gap hand-writes
its own wrapper — and the natural hand-written form is a whitelist `case`
shim at a shared path (`~/.local/bin/vibe`), which silently breaks every
subcommand not on the list (2026-11-01 incident: `advance/evidence/commit`
all died while the 12-spec batch reported ✓).

The generated wrapper:
- forwards ALL arguments (`exec python3 .../vibe.py "$@"`) — no whitelist;
- resolves the skill copy at RUNTIME via a candidate chain
  (VIBE_SKILL_DIR → ~/.pi → ~/.trae-cn → ~/.codex → Codex source repo),
  so skill upgrades are followed automatically — the symlink requirement's
  "never stale" intent, plus survival of copy relocation;
- is never overwritten blindly: identical → idempotent no-op, different →
  diff + explicit --force with timestamped backup first.

Usage:
    python3 install_wrapper.py                  # install to ~/.local/bin/vibe
    python3 install_wrapper.py --target DIR     # install to DIR/vibe (DIR = dir)
    python3 install_wrapper.py --force          # overwrite differing target
    python3 install_wrapper.py --uninstall      # remove the wrapper
    python3 install_wrapper.py --print-only     # print wrapper, write nothing
"""

from __future__ import annotations

import argparse
import datetime
import difflib
import os
import stat as stat_mod
import sys

DEFAULT_TARGET = "~/.local/bin/vibe"

# Runtime candidate chain baked into the wrapper. First existing
# <copy>/scripts/vibe.py wins. VIBE_SKILL_DIR overrides everything.
CANDIDATE_CHAIN = [
    "${VIBE_SKILL_DIR:-}/scripts/vibe.py",
    "$HOME/.pi/agent/skills/vibe-coding/scripts/vibe.py",
    "$HOME/.trae-cn/skills/vibe-coding/scripts/vibe.py",
    "$HOME/.codex/skills/vibe-coding/scripts/vibe.py",
    "$HOME/Documents/Codex/2026-06-12-vibe-coding-10-vibe-coding-agent-2/vibe-coding-skill/scripts/vibe.py",
]

WRAPPER_TEMPLATE = """#!/usr/bin/env bash
# vibe CLI wrapper —— 由 `vibe install-wrapper` 生成（请勿手改；重装会先备份再覆盖）。
# 原则：只转发、不裁剪子命令 —— 白名单 case 一定会漏
#（2026-11-01 事故根因：3 行 shim 覆盖完整 wrapper，advance/evidence/commit 全废）。
# 运行时候选链解析 skill 副本 → skill 升级自动跟随；VIBE_SKILL_DIR 可显式覆盖。
set -euo pipefail

CANDIDATES=(
{candidates}
)

for p in "${{CANDIDATES[@]}}"; do
  [ -n "$p" ] && [ -f "$p" ] || continue
  exec python3 "$p" "$@"
done

echo "vibe: 找不到 vibe.py（尝试过：${{CANDIDATES[*]}}）。请设置 VIBE_SKILL_DIR 指向 vibe-coding skill 目录。" >&2
exit 127
"""


def build_wrapper_content() -> str:
    lines = "\n".join(f'  "{c}"' for c in CANDIDATE_CHAIN)
    return WRAPPER_TEMPLATE.format(candidates=lines)


def _print_candidates_status() -> None:
    print("   候选链现状:")
    for c in CANDIDATE_CHAIN:
        expanded = os.path.expandvars(os.path.expanduser(c.replace("${VIBE_SKILL_DIR:-}", os.environ.get("VIBE_SKILL_DIR", "") or "/nonexistent-unset")))
        exists = os.path.isfile(expanded)
        print(f"     {'✅' if exists else '· '} {c}")


def install(target: str, force: bool, print_only: bool) -> int:
    content = build_wrapper_content()
    if print_only:
        print(content, end="")
        return 0

    parent = os.path.dirname(target)
    if os.path.isdir(target):
        print(f"❌ --target 指向的是目录，请给目录或直接路径: {target}", file=sys.stderr)
        return 2

    if os.path.exists(target):
        with open(target, encoding="utf-8") as f:
            existing = f.read()
        if existing == content:
            print(f"✅ 已正确安装: {target}（内容一致，幂等跳过）")
            _print_candidates_status()
            return 0
        if not force:
            print(f"⚠️  目标已存在且内容不同: {target}")
            diff = difflib.unified_diff(
                existing.splitlines(), content.splitlines(),
                "existing", "official", lineterm="", n=1,
            )
            for line in list(diff)[:24]:
                print(f"   {line}")
            if len(list(diff)) > 24:
                print("   ...（差异截断）")
            print("   确认覆盖请加 --force（会先自动备份）")
            return 1
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = f"{target}.bak-{stamp}"
        with open(target, encoding="utf-8") as f:
            old = f.read()
        with open(backup, "w", encoding="utf-8") as f:
            f.write(old)
        os.chmod(backup, stat_mod.S_IMODE(os.stat(target).st_mode) | 0o755)
        print(f"💾 已备份原文件: {backup}")
        with open(target, "w", encoding="utf-8") as f:
            f.write(content)
    else:
        os.makedirs(parent, exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            f.write(content)

    os.chmod(target, 0o755)
    print(f"✅ 已安装: {target}")
    print("   子命令全部转发（无白名单）；升级自动跟随（运行时候选链）。")
    print(f"   卸载：python3 {os.path.abspath(__file__)} --uninstall（或 rm {target}）")
    _print_candidates_status()
    missing = [c for c in CANDIDATE_CHAIN
               if not os.path.isfile(os.path.expandvars(os.path.expanduser(c.replace("${VIBE_SKILL_DIR:-}", os.environ.get("VIBE_SKILL_DIR", "") or "/nonexistent-unset"))))]
    if all_missing := (len(missing) == len(CANDIDATE_CHAIN)):
        print("⚠️  候选链上没有任何副本存在 —— wrapper 会装上但运行时报 127。请检查安装环境。", file=sys.stderr)
    return 0


def uninstall(target: str, force: bool) -> int:
    if not os.path.exists(target):
        print(f"ℹ️  未安装（文件不存在）: {target}")
        return 0
    if os.path.islink(target) or os.path.isfile(target):
        with open(target, encoding="utf-8") as f:
            existing = f.read()
        if existing != build_wrapper_content() and not force:
            print(f"⚠️  {target} 不是本安装器生成的官方 wrapper（或已被手改）。")
            print("   确认删除请加 --force。")
            return 1
        os.remove(target)
        print(f"✅ 已卸载: {target}")
        return 0
    print(f"❌ 目标既不是文件也不是符号链接，拒绝删除: {target}", file=sys.stderr)
    return 2


def main() -> None:
    parser = argparse.ArgumentParser(description="Install the official vibe CLI wrapper")
    parser.add_argument("--target", default=None,
                        help="安装目录（wrapper 写入 <dir>/vibe；默认 ~/.local/bin）")
    parser.add_argument("--force", action="store_true",
                        help="目标已存在且内容不同时，先备份再覆盖")
    parser.add_argument("--uninstall", action="store_true", help="卸载 wrapper")
    parser.add_argument("--print-only", action="store_true",
                        help="只打印将写入的 wrapper 内容，不落盘")
    args = parser.parse_args()

    # --target 语义恒为目录（S5 规格：--target DIR）；缺省写 ~/.local/bin/vibe。
    if args.target:
        target = os.path.join(os.path.expanduser(args.target), "vibe")
    else:
        target = os.path.expanduser(DEFAULT_TARGET)

    if args.uninstall:
        raise SystemExit(uninstall(target, args.force))
    raise SystemExit(install(target, args.force, args.print_only))


if __name__ == "__main__":
    main()
