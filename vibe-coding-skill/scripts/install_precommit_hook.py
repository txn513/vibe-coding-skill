#!/usr/bin/env python3
from __future__ import annotations
"""Install a commit-msg hook that blocks raw `git commit`.

The hook requires every commit to have a `Vibe-Commit:` trailer,
which is only written by `vibe commit` (Rule 53). This makes it
impossible to accidentally bypass the two-step review + verify gate
with `git commit`.

Usage:
    python install_precommit_hook.py <project_root>
"""

import os
import stat

HOOK_MARKER = "# vibe-coding-hook-v2"

HOOK_CONTENT = '''#!/bin/bash
# Vibe Coding commit-msg hook (Rule 53 enforcement) — v2 检出型
# Installed by `vibe install-precommit-hook`
#
# 判据只有一条：**这个提交是不是 vibe commit 产生的？**
#   → message 里有 `Vibe-Commit:` trailer（由 commit.py 写入）→ 是
#   → 没有 → 拒绝
#
# 为什么是「检出型」而不是「预测型」：
#   扩展层曾试图从 shell 命令文本推断「这次提交会不会被检查」，
#   独立评审连续 8 轮找出绕过（注释里的 flag / 进程替换 / 参数展开…）——
#   **从命令文本推断意图不可能完备**。hook 不解析 shell，只看已发生的提交。
#
# 豁免：
#   - merge commit（MERGE_HEAD 存在）—— 合并天然不是「作者提交」
#   - message 已带 trailer 的提交（cherry-pick / revert 复制原 message）
#   - 逃生舱：VIBE_SKIP_COMMIT_MSG_HOOK=1
#
# 挡不住什么：跳过校验的 flag（git 语义，会跳过所有 pre-commit 类 hook）→ 靠 CI + 部署门禁兜底。

# vibe-coding-hook-v2

# ── 逃生舱 ──
SKIP_VAR="VIBE_SKIP_COMMIT_MSG_HOOK"
if [ "${!SKIP_VAR:-0}" = "1" ]; then
    exit 0
fi

MSG_FILE="${1:-}"
GIT_DIR="$(git rev-parse --git-dir 2>/dev/null || echo .git)"

# ── 豁免 1：merge commit ──
if [ -f "$GIT_DIR/MERGE_HEAD" ]; then
    exit 0
fi

# ── 豁免 2：复制来的提交（cherry-pick / revert）—— 原 message 已带 trailer ──
if grep -q "^Vibe-Commit:" "$MSG_FILE" 2>/dev/null; then
    exit 0
fi

# ── 主体：不是 vibe commit 产生的提交 → 拒绝 ──
cat >&2 <<'EOF'

❌ 提交被拒：这次提交不是通过 vibe commit 产生的。

   原因：message 里缺少 Vibe-Commit trailer。
   影响：绕过了 review + verify gate —— 失败模式不可见、同样的错误会重复发生。

   修复步骤：
     1. 撤销本次提交（对象未生成，暂存区与文件都还在）：
          git reset --soft HEAD~1
     2. 用两步流程重新提交：
          vibe commit <项目根> -m "..." --review-summary-file <证据文件>
          （先看 diff → 再加 --reviewed 真正提交）
     3. 若确实要跳过（如纯文档）：
          vibe commit --quick

EOF
exit 1
'''


def _write_hook(hook_path: str) -> None:
    """Write HOOK_CONTENT to hook_path and make it executable."""
    with open(hook_path, "w", encoding="utf-8") as f:
        f.write(HOOK_CONTENT)
    os.chmod(hook_path, os.stat(hook_path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def install_hook(project_root: str) -> int:
    """Install the commit-msg hook. Returns exit code."""
    project_root = os.path.abspath(project_root)
    hook_dir = os.path.join(project_root, ".git", "hooks")
    hook_path = os.path.join(hook_dir, "commit-msg")

    if not os.path.isdir(hook_dir):
        print(f"❌ 不是 git 仓库或缺少 .git/hooks: {hook_dir}")
        return 1

    # Check if an existing hook exists.
    #
    # 2026-12-02 (spec: move-r70-out-of-extension, F15): the old code refused
    # to touch ANY existing hook unless it merely mentioned "Vibe-Commit:".
    # That made it impossible to ship a *new* version of our own template:
    # every project that had installed the old one kept the old one forever.
    # Since the extension layer no longer predicts "was this commit checked?"
    # (that direction was proven incomplete across 8 review rounds), the hook IS
    # the guard — so an outdated copy is a real hole, not a cosmetic issue.
    #
    # New policy:
    #   - hook carries our marker  → we installed it → upgrade it silently
    #   - hook mentions Vibe-Commit but no marker → an older template of ours
    #     (v1) → upgrade it too (that is exactly the case we must fix)
    #   - anything else            → user-authored hook → DO NOT touch
    if os.path.exists(hook_path):
        with open(hook_path, "r", encoding="utf-8") as f:
            existing = f.read()
        if HOOK_MARKER in existing:
            print(f"♻️  升级 Vibe Coding commit-msg hook: {hook_path}")
            _write_hook(hook_path)
            return 0
        if "Vibe-Commit:" in existing:
            print(f"♻️  升级旧版 Vibe Coding commit-msg hook (v1 → v2): {hook_path}")
            _write_hook(hook_path)
            return 0
        print(f"⚠️  已有其他 commit-msg hook: {hook_path}")
        print("   请手动合并以下代码到现有 hook 中：")
        print("   ---")
        print(HOOK_CONTENT.strip())
        print("   ---")
        return 1

    # Write the hook
    _write_hook(hook_path)

    print(f"✅ Vibe Coding commit-msg hook 已安装: {hook_path}")
    print("   现在任何没有 Vibe-Commit trailer 的 git commit 都会被阻止。")
    print("   卸载：rm .git/hooks/commit-msg")
    return 0


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Install Vibe Coding commit-msg hook")
    p.add_argument("project_root", help="Project root directory")
    args = p.parse_args()
    raise SystemExit(install_hook(args.project_root))
